#!/usr/bin/env python3
"""Core backend services for the Local AI Dashboard (stdlib only).

Kept separate from server.py so each subsystem can be unit-tested without
starting the HTTP server:

  * LogStore      — categorized logs (system/service/model/api/error) with
                    size + age rotation and bounded tail reads.
  * hardware      — accurate RAM snapshot (/proc/meminfo, cross-checked with
                    `free -b`) and helpers for GPU values (NVIDIA, AMD, Intel).
  * PowerStore    — SQLite power sampling (WAL, tiny cache) + aggregated
                    summaries for now / hour / day / week / month / year.
  * downloads     — free-space guard + retry/backoff classification.
  * image memory  — VRAM/RAM feasibility check before image generation.
  * HealthMonitor — service health probe + auto-restart with cooldown.
  * SystemOps     — git-based update / rollback with pre-update backup tags
                    and state snapshots, plus the uninstall plan/trigger.

Nothing in this module keeps unbounded data in RAM: logs live on disk, power
samples live in SQLite, incidents/preset history are capped lists.
"""
from __future__ import annotations

import datetime as _dt
import errno
from collections import deque
import glob
import http.client
import ipaddress
import json
import math
import os
import re
import secrets
import shlex
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.error

# ---------------------------------------------------------------------------
# small shared helpers
# ---------------------------------------------------------------------------


def _iso_now(ts: float | None = None) -> str:
    return _dt.datetime.fromtimestamp(ts or time.time()).astimezone().isoformat(
        timespec="seconds"
    )


def _atomic_write_json(path: str, obj, mode: int | None = None) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    data = json.dumps(obj, ensure_ascii=False, indent=1)
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(data)
    if mode is not None:
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
    os.replace(tmp, path)


def _read_json(path: str, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _sanitize_url(url: str) -> str:
    """Strip credentials from URLs before showing them in API responses."""
    return re.sub(r"(://)[^/@\s]+@", r"\1***@", str(url or ""))


# ---------------------------------------------------------------------------
# 1. categorized logs with size/age rotation
# ---------------------------------------------------------------------------

LOG_CATEGORIES = ("system", "service", "model", "api", "error")
_LOG_LINE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T[0-9:.+\-]+) \[(\w+)\]")
_POLLING_GET_RE = re.compile(r"\bGET\s+/(?:api/|health|readyz?|livez?|ping)\S*", re.I)
_ERROR_STATUS_RE = re.compile(r"(?:->|status[=: ])\s*(?:4\d\d|5\d\d)\b", re.I)


def is_polling_log_line(line) -> bool:
    """True for successful background GET polling log lines.

    Old dashboard versions logged every successful GET /api/... refresh
    (usage, image models, service status, health ...).  Error responses and
    non-GET requests are intentionally kept visible.
    """
    text = str(line or "")
    if not _POLLING_GET_RE.search(text):
        return False
    if _ERROR_STATUS_RE.search(text):
        return False
    if re.search(r"\[(?:ERROR|WARNING|CRITICAL|FATAL)\]", text):
        return False
    return True


class LogStore:
    def __init__(
        self,
        base_dir: str,
        max_bytes: int = 5 * 1024 * 1024,
        max_age_days: float = 14.0,
        backups: int = 5,
    ):
        self.base_dir = base_dir
        self.max_bytes = max(64 * 1024, int(max_bytes))
        self.max_age_sec = max(60.0, float(max_age_days) * 86400.0)
        self.backups = max(1, min(20, int(backups)))
        self._locks = {c: threading.Lock() for c in LOG_CATEGORIES}
        os.makedirs(self.base_dir, exist_ok=True)
        self.prune()

    # -- paths ---------------------------------------------------------
    def path_for(self, category: str) -> str:
        if category not in LOG_CATEGORIES:
            category = "system"
        return os.path.join(self.base_dir, f"{category}.log")

    def _all_names(self, category: str) -> list[str]:
        base = self.path_for(category)
        out = [base]
        for i in range(1, self.backups + 1):
            out.append(f"{base}.{i}")
        return out

    # -- writing -------------------------------------------------------
    def log(self, category: str, message, level: str = "INFO") -> None:
        level = str(level or "INFO").upper()
        if category not in LOG_CATEGORIES:
            category = "system"
        text = str(message)
        lines = text.splitlines() or [""]
        ts = _iso_now()
        entry = "".join(f"{ts} [{level}] {line}\n" for line in lines)
        self._write(category, entry)
        if level in ("ERROR", "CRITICAL", "FATAL") and category != "error":
            err_entry = "".join(
                f"{ts} [ERROR] [{category}] {line}\n" for line in lines
            )
            self._write("error", err_entry)

    def _write(self, category: str, entry: str) -> None:
        raw = entry.encode("utf-8")
        with self._locks[category]:
            path = self.path_for(category)
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
            if size and size + len(raw) > self.max_bytes:
                self._rotate(category, reason="size")
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.write(entry)
            except OSError:
                pass

    def _rotate(self, category: str, reason: str = "size") -> None:
        base = self.path_for(category)
        # drop the oldest backup, then shift .N -> .N+1 ... .1 -> .2, base -> .1
        oldest = f"{base}.{self.backups}"
        if os.path.exists(oldest):
            try:
                os.remove(oldest)
            except OSError:
                pass
        for i in range(self.backups - 1, 0, -1):
            src = f"{base}.{i}"
            if os.path.exists(src):
                try:
                    os.replace(src, f"{base}.{i + 1}")
                except OSError:
                    pass
        if os.path.exists(base):
            try:
                os.replace(base, f"{base}.1")
            except OSError:
                pass
        # new empty base file records why it rotated
        try:
            with open(base, "w", encoding="utf-8") as f:
                f.write(f"{_iso_now()} [INFO] log rotated ({reason})\n")
        except OSError:
            pass

    # -- maintenance ---------------------------------------------------
    def prune(self, now: float | None = None) -> dict:
        """Rotate oversized/stale current files and delete expired backups."""
        now = now if now is not None else time.time()
        removed = 0
        for category in LOG_CATEGORIES:
            with self._locks[category]:
                base = self.path_for(category)
                try:
                    st = os.stat(base)
                except OSError:
                    st = None
                if st is not None and st.st_size > 0:
                    stale = (now - st.st_mtime) > self.max_age_sec
                    if stale or st.st_size > self.max_bytes:
                        self._rotate(category, reason="age" if stale else "size")
                for i in range(1, self.backups + 1):
                    p = f"{base}.{i}"
                    try:
                        mt = os.path.getmtime(p)
                    except OSError:
                        continue
                    if now - mt > self.max_age_sec:
                        try:
                            os.remove(p)
                            removed += 1
                        except OSError:
                            pass
        return {"removed": removed}

    # -- reading -------------------------------------------------------
    @staticmethod
    def _tail_file(path: str, n: int) -> list[str]:
        if n <= 0 or not os.path.isfile(path):
            return []
        try:
            size = os.path.getsize(path)
            if size <= 0:
                return []
            block = 64 * 1024
            pos = size
            data = b""
            # bounded read: never pull more than 4 MiB into memory per file
            while pos > 0 and data.count(b"\n") <= n and len(data) < 4 * 1024 * 1024:
                step = min(block, pos)
                pos -= step
                with open(path, "rb") as f:
                    f.seek(pos)
                    data = f.read(step) + data
            lines = data.decode("utf-8", "replace").splitlines()
            return lines[-n:]
        except OSError:
            return []

    def tail(
        self,
        category: str = "all",
        lines: int = 200,
        level: str | None = None,
        q: str | None = None,
        hide_polling: bool = False,
    ) -> dict:
        lines = max(1, min(2000, int(lines or 200)))
        level = (level or "").strip().upper()
        needle = (q or "").strip().lower()
        filtered = bool(level or needle or hide_polling)

        def filt(items: list[str]) -> list[str]:
            out = []
            for ln in items:
                if level and f"[{level}]" not in ln:
                    continue
                if needle and needle not in ln.lower():
                    continue
                if hide_polling and is_polling_log_line(ln):
                    continue
                out.append(ln)
            return out

        def read_cat(cat: str, want: int) -> list[str]:
            # take from current log, and if needed from the newest rotated file
            base = self.path_for(cat)
            cur = self._tail_file(base, want * 4 if filtered else want)
            out = cur
            if len(out) < want and os.path.exists(base + ".1"):
                more = self._tail_file(base + ".1", want)
                out = more + out
            return out

        if category in LOG_CATEGORIES:
            raw = read_cat(category, lines * 4 if filtered else lines)
            picked = filt(raw)[-lines:]
            return {
                "ok": True,
                "category": category,
                "file": self.path_for(category),
                "lines": picked,
                "count": len(picked),
                "hide_polling": bool(hide_polling),
            }

        # "all": merge the tail of every category in timestamp order
        merged: list[tuple[str, int, str]] = []
        for cat in LOG_CATEGORIES:
            want = lines * 2 if filtered else lines
            src = read_cat(cat, want)
            for i, ln in enumerate(filt(src)):
                m = _LOG_LINE_RE.match(ln)
                key = m.group(1) if m else ""
                merged.append((key, i, ln))
        merged.sort(key=lambda x: (x[0], x[1]))
        picked = [x[2] for x in merged][-lines:]
        return {
            "ok": True,
            "category": "all",
            "file": self.base_dir,
            "lines": picked,
            "count": len(picked),
            "hide_polling": bool(hide_polling),
        }

    def stream(self, category: str, lines: int = 200, level=None, q=None, hide_polling=False) -> list[str]:
        return self.tail(category, lines, level, q, hide_polling=hide_polling)["lines"]

    def categories_info(self) -> list[dict]:
        out = []
        for cat in LOG_CATEGORIES:
            base = self.path_for(cat)
            try:
                st = os.stat(base)
                size, mtime = st.st_size, st.st_mtime
            except OSError:
                size, mtime = 0, 0
            rotated = []
            for i in range(1, self.backups + 1):
                p = f"{base}.{i}"
                try:
                    st2 = os.stat(p)
                    rotated.append({"name": os.path.basename(p), "size": st2.st_size, "mtime": st2.st_mtime})
                except OSError:
                    pass
            out.append(
                {
                    "category": cat,
                    "file": base,
                    "size": size,
                    "mtime": mtime,
                    "rotated": rotated,
                    "rotated_bytes": sum(r["size"] for r in rotated),
                }
            )
        return out

    def stats(self) -> dict:
        cats = self.categories_info()
        return {
            "base_dir": self.base_dir,
            "max_bytes": self.max_bytes,
            "max_age_days": round(self.max_age_sec / 86400.0, 2),
            "backups": self.backups,
            "total_bytes": sum(c["size"] + c["rotated_bytes"] for c in cats),
            "categories": cats,
        }


# ---------------------------------------------------------------------------
# 2. accurate hardware metrics (RAM via /proc/meminfo + free -b, GPU VRAM)
# ---------------------------------------------------------------------------


def read_meminfo() -> dict:
    """Raw /proc/meminfo values in bytes."""
    info: dict[str, int] = {}
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                key, _, rest = line.partition(":")
                try:
                    info[key] = int(rest.strip().split()[0]) * 1024
                except Exception:
                    continue
    except OSError:
        pass
    return info


def meminfo_snapshot() -> dict:
    """Accurate RAM snapshot matching `free -b` (bytes)."""
    info = read_meminfo()
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", info.get("MemFree", 0))
    free = info.get("MemFree", 0)
    swap_total = info.get("SwapTotal", 0)
    swap_free = info.get("SwapFree", 0)
    used = max(0, total - avail)
    return {
        "total": total,
        "used": used,
        "free": free,
        "available": avail,
        "buffers": info.get("Buffers", 0),
        "cached": info.get("Cached", 0),
        "sreclaimable": info.get("SReclaimable", 0),
        "shared": info.get("Shmem", 0),
        "percent": round(used / total * 100, 1) if total else 0,
        "swap_total": swap_total,
        "swap_used": max(0, swap_total - swap_free),
        "swap_free": swap_free,
        "source": "proc-meminfo",
    }


def parse_free_b(output: str) -> dict:
    """Parse `free -b` output (Mem: and Swap: rows) into bytes."""
    out: dict[str, float] = {}
    for line in (output or "").splitlines():
        parts = line.split()
        if not parts:
            continue
        tag = parts[0].lower()
        vals = []
        for p in parts[1:]:
            try:
                vals.append(int(p))
            except ValueError:
                break
        if tag == "mem:" and len(vals) >= 6:
            out.update(
                total=vals[0], used=vals[1], free=vals[2],
                shared=vals[3], buff_cache=vals[4], available=vals[5],
            )
        elif tag == "swap:" and len(vals) >= 3:
            out.update(swap_total=vals[0], swap_used=vals[1], swap_free=vals[2])
        elif len(vals) == 7 and tag != "swap:" and not out:
            # some locales drop the "Mem:" label; keep positional fallback
            out.update(
                total=vals[0], used=vals[1], free=vals[2],
                shared=vals[3], buff_cache=vals[4], available=vals[5],
            )
    return out


def read_free_b(timeout: float = 3.0) -> dict | None:
    """Run `free -b` for a cross-check of the /proc/meminfo calculation."""
    try:
        p = subprocess.run(
            ["free", "-b"], capture_output=True, text=True, timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
        if p.returncode != 0:
            return None
        parsed = parse_free_b(p.stdout or "")
        return parsed or None
    except Exception:
        return None


def free_space_bytes(path: str) -> int:
    """Free bytes on the filesystem that will hold `path` (walks up to parent)."""
    probe = os.path.abspath(path or ".")
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    try:
        return int(shutil.disk_usage(probe or "/").free)
    except OSError:
        return 0


def gib(n_bytes) -> float:
    try:
        return round(float(n_bytes) / (1024 ** 3), 2)
    except Exception:
        return 0.0


# ---------------------------------------------------------------------------
# 2b. realtime token speed (decode-only, TTFT kept separate)
# ---------------------------------------------------------------------------

LIVE_SPEED_WINDOW_SEC = 1.5
LIVE_SPEED_MIN_INTERVAL = 0.05
LIVE_SPEED_MIN_TOKENS = 2


def final_generation_tps(
    output_tokens=0,
    predicted_per_second=0,
    predicted_n=0,
    predicted_ms=0,
    first_token_ts=None,
    end_ts=None,
    ttft=None,
    total_time=None,
):
    """Return decode-only generation speed (tokens/s), never total_time/tokens.

    Priority:
      1. llama-server ``timings.predicted_per_second`` (authoritative).
      2. ``predicted_n / predicted_ms`` from llama-server timings.
      3. ``(output_tokens - 1) / (end_ts - first_token_ts)`` — the first token
         is TTFT, so it is excluded from the decode interval.
      4. Non-stream fallback with a known TTFT: decode span is
         ``total_time - ttft`` (never the full request wall time).
    """
    try:
        pps = float(predicted_per_second or 0)
    except Exception:
        pps = 0.0
    if pps > 0:
        return pps
    try:
        pn = float(predicted_n or 0)
        pms = float(predicted_ms or 0)
    except Exception:
        pn, pms = 0.0, 0.0
    if pn > 0 and pms > 0:
        return pn / (pms / 1000.0)
    try:
        out_n = int(output_tokens or 0)
    except Exception:
        out_n = 0
    if out_n > 1:
        if first_token_ts is not None and end_ts is not None:
            try:
                span = float(end_ts) - float(first_token_ts)
            except Exception:
                span = 0.0
            if span > 0:
                return (out_n - 1) / span
        if total_time is not None and ttft is not None:
            try:
                span = float(total_time) - float(ttft)
            except Exception:
                span = 0.0
            if span > 0:
                return (out_n - 1) / span
    return None


class TokenSpeedTracker:
    """Sliding-window realtime decode-speed tracker for one generation.

    Before the first token the phase is ``prefill`` and no speed is reported.
    During the first window the fallback is ``(tokens - 1) / since_first`` so
    TTFT never drags the speed down; afterwards the trailing window reports
    ``tokens_in_window / window_seconds``.  ``finish()`` computes the
    authoritative final speed and keeps ``ttft`` separate.
    """

    def __init__(
        self,
        window_sec: float = LIVE_SPEED_WINDOW_SEC,
        min_interval: float = LIVE_SPEED_MIN_INTERVAL,
        min_tokens: int = LIVE_SPEED_MIN_TOKENS,
    ):
        self.window_sec = max(0.1, float(window_sec))
        self.min_interval = max(0.0, float(min_interval))
        self.min_tokens = max(2, int(min_tokens))
        self.request_start_ts = None
        self.first_token_ts = None
        self.last_token_ts = None
        self.tokens = 0
        self._token_times = deque()

    def start(self, ts=None):
        self.request_start_ts = float(time.time() if ts is None else ts)
        self.first_token_ts = None
        self.last_token_ts = None
        self.tokens = 0
        self._token_times.clear()
        return self

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_sec
        while self._token_times and self._token_times[0] < cutoff:
            self._token_times.popleft()

    def add_tokens(self, count: int = 1, ts=None):
        now = float(time.time() if ts is None else ts)
        if self.request_start_ts is None:
            self.start(now)
        try:
            n = max(0, int(count))
        except Exception:
            n = 0
        if n <= 0:
            return self.snapshot(now)
        if self.first_token_ts is None:
            self.first_token_ts = now
        self.last_token_ts = now
        self.tokens += n
        for _ in range(n):
            self._token_times.append(now)
        self._prune(now)
        return self.snapshot(now)

    def snapshot(self, now=None) -> dict:
        now = float(time.time() if now is None else now)
        started = self.request_start_ts
        if started is None:
            started = now
        since_first = None
        ttft = None
        if self.first_token_ts is not None:
            ttft = round(max(0.0, self.first_token_ts - started), 3)
            since_first = max(0.0, now - self.first_token_ts)
        phase = "prefill" if self.first_token_ts is None else "generating"
        live_tps = None
        if self.first_token_ts is not None:
            if self.tokens >= self.min_tokens and since_first >= self.min_interval:
                if since_first < self.window_sec:
                    if since_first > 0:
                        live_tps = (self.tokens - 1) / since_first
                else:
                    self._prune(now)
                    live_tps = len(self._token_times) / self.window_sec
        if live_tps is not None:
            live_tps = round(max(0.0, float(live_tps)), 2)
        return {
            "phase": phase,
            "tokens": self.tokens,
            "live_tps": live_tps,
            "ttft": ttft,
            "since_first": round(since_first, 3) if since_first is not None else None,
            "elapsed": round(max(0.0, now - started), 3),
            "first_token_ts": self.first_token_ts,
            "last_token_ts": self.last_token_ts,
            "window_sec": self.window_sec,
        }

    def finish(
        self,
        now=None,
        *,
        output_tokens=None,
        predicted_per_second=None,
        predicted_n=None,
        predicted_ms=None,
        ttft=None,
    ) -> dict:
        now = float(time.time() if now is None else now)
        snap = self.snapshot(now)
        started = self.request_start_ts if self.request_start_ts is not None else now
        if ttft is None:
            ttft = snap.get("ttft")
        if ttft is None and (predicted_ms or 0):
            try:
                ttft = float(predicted_ms) / 1000.0
            except Exception:
                ttft = None
        try:
            out_n = int(output_tokens) if output_tokens is not None else self.tokens
        except Exception:
            out_n = self.tokens
        tps = final_generation_tps(
            out_n,
            predicted_per_second=predicted_per_second,
            predicted_n=predicted_n,
            predicted_ms=predicted_ms,
            first_token_ts=self.first_token_ts,
            end_ts=now,
            ttft=ttft,
            total_time=max(0.0, now - started),
        )
        tps = round(max(0.0, float(tps)), 2) if tps is not None and tps > 0 else None
        return {
            **snap,
            "phase": "idle",
            "tps": tps,
            "avg_decode_tok_s": tps,
            "ttft": ttft,
            "output_tokens": out_n,
            "end_ts": now,
            "elapsed": round(max(0.0, now - started), 3),
        }


class LiveSpeedRegistry:
    """Thread-safe view of active/recent generations for /api/live."""

    def __init__(self, window_sec: float = LIVE_SPEED_WINDOW_SEC):
        self.window_sec = float(window_sec)
        self._lock = threading.Lock()
        self._active = {}
        self._last = None

    def begin(self, sid: str, model: str = "", source: str = "", started=None) -> float:
        started = float(time.time() if started is None else started)
        tracker = TokenSpeedTracker(window_sec=self.window_sec)
        tracker.start(started)
        with self._lock:
            self._active[str(sid)] = {
                "tracker": tracker,
                "model": str(model or ""),
                "source": str(source or ""),
                "started": started,
                "updated": started,
            }
        return started

    def touch(self, sid: str, tokens: int = 1, now=None) -> None:
        now = float(time.time() if now is None else now)
        with self._lock:
            item = self._active.get(str(sid))
        if not item:
            return
        item["tracker"].add_tokens(tokens, now)
        with self._lock:
            if str(sid) in self._active:
                self._active[str(sid)]["updated"] = now

    def _active_payload(self, sid: str, item: dict, now: float) -> dict:
        snap = item["tracker"].snapshot(now)
        return {
            "active": True,
            "sid": sid,
            "phase": snap["phase"],
            "tps": snap["live_tps"],
            "ttft": snap["ttft"],
            "tokens": snap["tokens"],
            "model": item.get("model") or None,
            "source": item.get("source") or None,
            "elapsed": snap["elapsed"],
            "window_sec": snap["window_sec"],
            "ts": now,
        }

    def snapshot(self, now=None) -> dict:
        now = float(time.time() if now is None else now)
        with self._lock:
            items = list(self._active.items())
            last = dict(self._last) if isinstance(self._last, dict) else None
        if items:
            sid, item = max(items, key=lambda pair: pair[1].get("updated") or 0)
            return self._active_payload(sid, item, now)
        if last:
            return last
        return {
            "active": False,
            "phase": "idle",
            "tps": None,
            "ttft": None,
            "tokens": 0,
            "model": None,
            "source": None,
            "elapsed": 0.0,
            "window_sec": self.window_sec,
            "ts": now,
        }

    def finish(
        self,
        sid: str,
        now=None,
        *,
        output_tokens=None,
        predicted_per_second=None,
        predicted_n=None,
        predicted_ms=None,
        ttft=None,
    ) -> dict:
        now = float(time.time() if now is None else now)
        with self._lock:
            item = self._active.pop(str(sid), None)
        if not item:
            return self.snapshot(now)
        snap = item["tracker"].finish(
            now,
            output_tokens=output_tokens,
            predicted_per_second=predicted_per_second,
            predicted_n=predicted_n,
            predicted_ms=predicted_ms,
            ttft=ttft,
        )
        final = {
            "active": False,
            "sid": str(sid),
            "phase": "idle",
            "tps": snap.get("tps"),
            "avg_decode_tok_s": snap.get("avg_decode_tok_s"),
            "ttft": snap.get("ttft"),
            "tokens": snap.get("output_tokens"),
            "output_tokens": snap.get("output_tokens"),
            "model": item.get("model") or None,
            "source": item.get("source") or None,
            "elapsed": snap.get("elapsed"),
            "window_sec": self.window_sec,
            "ts": now,
        }
        with self._lock:
            self._last = final
        return final

    def discard(self, sid: str) -> None:
        with self._lock:
            self._active.pop(str(sid), None)

    def reset(self) -> None:
        with self._lock:
            self._active.clear()
            self._last = None


# ---------------------------------------------------------------------------
# 3. power usage store (SQLite, WAL, bounded RAM)
# ---------------------------------------------------------------------------

POWER_PERIODS = {
    # period: (window_seconds, bucket_seconds)
    "now": (0, 0),
    "hour": (3600, 60),
    "day": (86400, 1800),
    "week": (7 * 86400, 6 * 3600),
    "month": (30 * 86400, 86400),
    "year": (365 * 86400, 30 * 86400),
}


class PowerStore:
    def __init__(
        self,
        db_path: str,
        *,
        sample_interval: float = 15.0,
        retention_days: float = 400.0,
        cpu_idle_w: float = 10.0,
        cpu_max_w: float = 58.0,
        base_w: float = 35.0,
        rate_per_kwh: float = 4.5,
        currency: str = "THB",
        psu_efficiency: float = 100.0,
    ):
        self.db_path = db_path
        self.sample_interval = max(1.0, float(sample_interval))
        self.retention_days = max(7.0, float(retention_days))
        self.cpu_idle_w = float(cpu_idle_w)
        self.cpu_max_w = float(cpu_max_w)
        self.base_w = self._norm_base_w(base_w)
        self.rate_per_kwh = self._norm_rate(rate_per_kwh)
        self.currency = self._norm_currency(currency)
        self.psu_efficiency = self._norm_efficiency(psu_efficiency)
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._init_db()

    @staticmethod
    def _norm_base_w(v) -> float:
        try:
            n = float(v)
            if not math.isfinite(n):
                return 35.0
            return max(0.0, min(10_000.0, n))
        except Exception:
            return 35.0

    @staticmethod
    def _norm_rate(v) -> float:
        try:
            n = float(v)
            if not math.isfinite(n):
                return 4.5
            return max(0.0, min(100_000.0, n))
        except Exception:
            return 4.5

    @staticmethod
    def _norm_currency(v) -> str:
        cur = str(v or "THB").strip().upper()
        return cur if cur in ("THB", "USD") else "THB"

    @staticmethod
    def _norm_efficiency(v) -> float:
        try:
            n = float(v)
            if not math.isfinite(n) or n <= 0:
                return 100.0
            return max(1.0, min(100.0, n))
        except Exception:
            return 100.0

    def configure(
        self,
        *,
        base_w=None,
        rate_per_kwh=None,
        currency=None,
        psu_efficiency=None,
    ) -> dict:
        if base_w is not None:
            self.base_w = self._norm_base_w(base_w)
        if rate_per_kwh is not None:
            self.rate_per_kwh = self._norm_rate(rate_per_kwh)
        if currency is not None:
            self.currency = self._norm_currency(currency)
        if psu_efficiency is not None:
            self.psu_efficiency = self._norm_efficiency(psu_efficiency)
        return {
            "base_w": self.base_w,
            "rate_per_kwh": self.rate_per_kwh,
            "currency": self.currency,
            "psu_efficiency": self.psu_efficiency,
        }

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=8.0)
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA cache_size=-1024")   # ~1 MiB page cache
        conn.execute("PRAGMA temp_store=MEMORY")
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS power_samples (
                    ts INTEGER PRIMARY KEY,
                    gpu_w REAL NOT NULL DEFAULT 0,
                    cpu_w REAL NOT NULL DEFAULT 0,
                    base_w REAL NOT NULL DEFAULT 0,
                    total_w REAL NOT NULL DEFAULT 0,
                    gpu_util REAL,
                    cpu_util REAL,
                    gpu_mem_used_mb REAL,
                    gpu_mem_total_mb REAL,
                    cpu_source TEXT
                )
                """
            )
            # Add columns that may be missing in databases created by older
            # dashboard versions so old samples never crash summary().
            cols = {
                str(r[1]) for r in conn.execute("PRAGMA table_info(power_samples)")
            }
            for col, decl in (
                ("gpu_util", "REAL"),
                ("cpu_util", "REAL"),
                ("gpu_mem_used_mb", "REAL"),
                ("gpu_mem_total_mb", "REAL"),
                ("cpu_source", "TEXT"),
            ):
                if col not in cols:
                    conn.execute(
                        f"ALTER TABLE power_samples ADD COLUMN {col} {decl}"
                    )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_power_samples_ts ON power_samples(ts)"
            )
            conn.commit()
        finally:
            conn.close()

    # -- writes --------------------------------------------------------
    def insert(
        self,
        ts: float,
        gpu_w: float,
        cpu_w: float,
        base_w: float,
        *,
        gpu_util=None,
        cpu_util=None,
        gpu_mem_used_mb=None,
        gpu_mem_total_mb=None,
        cpu_source: str | None = None,
    ) -> dict:
        gpu_w = round(max(0.0, float(gpu_w or 0)), 2)
        cpu_w = round(max(0.0, float(cpu_w or 0)), 2)
        base_w = round(max(0.0, float(base_w or 0)), 2)
        total_w = round(gpu_w + cpu_w + base_w, 2)
        ts_ms = int(round(ts * 1000))
        conn = self._connect()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO power_samples"
                "(ts, gpu_w, cpu_w, base_w, total_w, gpu_util, cpu_util,"
                " gpu_mem_used_mb, gpu_mem_total_mb, cpu_source)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    ts_ms, gpu_w, cpu_w, base_w, total_w,
                    None if gpu_util is None else round(float(gpu_util), 1),
                    None if cpu_util is None else round(float(cpu_util), 1),
                    None if gpu_mem_used_mb is None else round(float(gpu_mem_used_mb), 1),
                    None if gpu_mem_total_mb is None else round(float(gpu_mem_total_mb), 1),
                    cpu_source,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return {
            "ts": ts_ms / 1000.0,
            "gpu_w": gpu_w,
            "cpu_w": cpu_w,
            "base_w": base_w,
            "total_w": total_w,
            "cpu_source": cpu_source,
        }

    def prune(self, now: float | None = None) -> int:
        now = now if now is not None else time.time()
        cutoff_ms = int((now - self.retention_days * 86400) * 1000)
        conn = self._connect()
        try:
            cur = conn.execute("DELETE FROM power_samples WHERE ts < ?", (cutoff_ms,))
            conn.commit()
            return cur.rowcount or 0
        finally:
            conn.close()

    # -- reads ---------------------------------------------------------
    @staticmethod
    def _row_dict(row) -> dict:
        if not row:
            return None
        keys = (
            "ts", "gpu_w", "cpu_w", "base_w", "total_w", "gpu_util", "cpu_util",
            "gpu_mem_used_mb", "gpu_mem_total_mb", "cpu_source",
        )
        d = dict(zip(keys, row))
        d["ts"] = d["ts"] / 1000.0
        d["time"] = _iso_now(d["ts"])
        return d

    def latest(self) -> dict | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT ts, gpu_w, cpu_w, base_w, total_w, gpu_util, cpu_util,"
                " gpu_mem_used_mb, gpu_mem_total_mb, cpu_source"
                " FROM power_samples ORDER BY ts DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        return self._row_dict(row)

    def samples(self, seconds: float = 3600, limit: int = 500) -> list[dict]:
        since_ms = int((time.time() - max(1.0, seconds)) * 1000)
        limit = max(1, min(5000, int(limit)))
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT ts, gpu_w, cpu_w, base_w, total_w, gpu_util, cpu_util,"
                " gpu_mem_used_mb, gpu_mem_total_mb, cpu_source"
                " FROM power_samples WHERE ts >= ? ORDER BY ts DESC LIMIT ?",
                (since_ms, limit),
            ).fetchall()
        finally:
            conn.close()
        out = [self._row_dict(r) for r in rows]
        out.reverse()
        return out

    def summary(self, period: str = "day") -> dict:
        period = (period or "day").strip().lower()
        if period not in POWER_PERIODS:
            period = "day"
        now = time.time()
        latest = self.latest()
        eff = self.psu_efficiency / 100.0
        if eff <= 0:
            eff = 1.0
        rate = self.rate_per_kwh
        currency = self.currency
        config = {
            "base_w": self.base_w,
            "rate_per_kwh": rate,
            "currency": currency,
            "psu_efficiency": self.psu_efficiency,
        }
        result = {
            "ok": True,
            "period": period,
            "generated_at": now,
            "sample_interval_sec": self.sample_interval,
            "retention_days": self.retention_days,
            "config": dict(config),
            "model": {
                "cpu_idle_w": self.cpu_idle_w,
                "cpu_max_w": self.cpu_max_w,
                "base_w": self.base_w,
                "rate_per_kwh": rate,
                "currency": currency,
                "psu_efficiency": self.psu_efficiency,
                "inference_gpu_util_pct": 5.0,
                "note": "total = GPU power draw + CPU package estimate/RAPL + system base; wall = total / PSU efficiency",
            },
        }
        if latest:
            result["latest"] = latest
            result["latest_age_sec"] = round(max(0.0, now - latest["ts"]), 1)
        else:
            result["latest"] = None
            result["latest_age_sec"] = None

        if period == "now":
            cur = latest or {}
            total_w = float(cur.get("total_w", 0) or 0)
            wall_w = total_w / eff
            hourly_kwh = wall_w / 1000.0
            cost_per_hour = hourly_kwh * rate
            gpu_util = cur.get("gpu_util")
            try:
                is_inference = gpu_util is not None and float(gpu_util) > 5.0
            except Exception:
                is_inference = False
            result.update(
                {
                    "current": {
                        "ts": cur.get("ts"),
                        "time": cur.get("time"),
                        "total_w": total_w,
                        "wall_w": round(wall_w, 2),
                        "gpu_w": cur.get("gpu_w", 0) or 0,
                        "cpu_w": cur.get("cpu_w", 0) or 0,
                        "base_w": cur.get("base_w", 0) or 0,
                        "gpu_util": gpu_util,
                        "cpu_util": cur.get("cpu_util"),
                        "cpu_source": cur.get("cpu_source"),
                        "is_inference": is_inference,
                        "hourly_kwh": round(hourly_kwh, 6),
                        "cost_per_hour": round(cost_per_hour, 4),
                        "estimated_cost_per_hour": round(cost_per_hour, 4),
                    },
                    "stats": {
                        "samples": 1 if latest else 0,
                        "avg_w": total_w,
                        "min_w": total_w,
                        "max_w": total_w,
                        "avg_wall_w": round(wall_w, 2),
                        "min_wall_w": round(wall_w, 2),
                        "max_wall_w": round(wall_w, 2),
                        "energy_kwh": 0.0,
                        "idle_kwh": 0.0,
                        "inference_kwh": 0.0,
                        "cost": 0.0,
                        "idle_cost": 0.0,
                        "inference_cost": 0.0,
                        "hourly_kwh": round(hourly_kwh, 6),
                        "cost_per_hour": round(cost_per_hour, 4),
                        "idle_samples": 1 if latest and not is_inference else 0,
                        "inference_samples": 1 if latest and is_inference else 0,
                        "unknown_util_samples": 1
                        if latest and gpu_util is None
                        else 0,
                        "rate_per_kwh": rate,
                        "currency": currency,
                        "psu_efficiency": self.psu_efficiency,
                    },
                    "series": [],
                    "bucket_sec": 0,
                    "window_sec": 0,
                }
            )
            return result

        window_sec, bucket_sec = POWER_PERIODS[period]
        since = now - window_sec
        since_ms = int(since * 1000)
        conn = self._connect()
        try:
            agg = conn.execute(
                "SELECT COUNT(*), AVG(total_w), MIN(total_w), MAX(total_w),"
                " AVG(gpu_w), AVG(cpu_w), AVG(base_w),"
                " AVG(gpu_util), AVG(cpu_util), MIN(ts), MAX(ts),"
                " COALESCE(SUM(CASE WHEN gpu_util IS NOT NULL AND gpu_util > 5.0 THEN total_w ELSE 0 END), 0),"
                " COALESCE(SUM(CASE WHEN gpu_util IS NOT NULL AND gpu_util > 5.0 THEN 1 ELSE 0 END), 0),"
                " COALESCE(SUM(total_w), 0),"
                " COALESCE(SUM(CASE WHEN gpu_util IS NULL THEN 1 ELSE 0 END), 0)"
                " FROM power_samples WHERE ts >= ?",
                (since_ms,),
            ).fetchone()
            rows = conn.execute(
                "SELECT (? - ts) / ? AS b, COUNT(*), AVG(total_w), MAX(total_w),"
                " MIN(total_w), AVG(gpu_w), AVG(cpu_w), MIN(ts), MAX(ts),"
                " COALESCE(SUM(CASE WHEN gpu_util IS NOT NULL AND gpu_util > 5.0 THEN total_w ELSE 0 END), 0),"
                " COALESCE(SUM(CASE WHEN gpu_util IS NOT NULL AND gpu_util > 5.0 THEN 1 ELSE 0 END), 0),"
                " COALESCE(SUM(total_w), 0)"
                " FROM power_samples WHERE ts >= ?"
                " GROUP BY b ORDER BY b DESC",
                (int((since + window_sec) * 1000), int(bucket_sec * 1000), since_ms),
            ).fetchall()
        finally:
            conn.close()

        count = int(agg[0] or 0) if agg else 0
        inf_count = int(agg[12] or 0) if count and agg else 0
        unknown_util_count = int(agg[14] or 0) if count and agg else 0
        sum_w = float(agg[13] or 0) if count and agg else 0.0
        inf_sum_w = float(agg[11] or 0) if count and agg else 0.0
        # Each stored sample represents `sample_interval` seconds of usage.
        energy_kwh = (sum_w * self.sample_interval / 3_600_000.0) / eff
        inference_kwh = (inf_sum_w * self.sample_interval / 3_600_000.0) / eff
        idle_kwh = max(0.0, energy_kwh - inference_kwh)
        avg_w = float(agg[1] or 0) if count else 0.0
        min_w = float(agg[2] or 0) if count else 0.0
        max_w = float(agg[3] or 0) if count else 0.0
        cost = energy_kwh * rate
        idle_cost = idle_kwh * rate
        inference_cost = inference_kwh * rate
        result["stats"] = {
            "samples": count,
            "avg_w": round(avg_w, 2) if count else 0,
            "min_w": round(min_w, 2) if count else 0,
            "max_w": round(max_w, 2) if count else 0,
            "avg_wall_w": round(avg_w / eff, 2) if count else 0,
            "min_wall_w": round(min_w / eff, 2) if count else 0,
            "max_wall_w": round(max_w / eff, 2) if count else 0,
            "avg_gpu_w": round(float(agg[4] or 0), 2) if count else 0,
            "avg_cpu_w": round(float(agg[5] or 0), 2) if count else 0,
            "avg_base_w": round(float(agg[6] or 0), 2) if count else 0,
            "avg_gpu_util": round(float(agg[7]), 1) if agg and agg[7] is not None else None,
            "avg_cpu_util": round(float(agg[8]), 1) if agg and agg[8] is not None else None,
            "energy_kwh": round(energy_kwh, 4),
            "idle_kwh": round(idle_kwh, 4),
            "inference_kwh": round(inference_kwh, 4),
            "cost": round(cost, 4),
            "idle_cost": round(idle_cost, 4),
            "inference_cost": round(inference_cost, 4),
            "idle_samples": max(0, count - inf_count),
            "inference_samples": inf_count,
            "unknown_util_samples": unknown_util_count,
            "rate_per_kwh": rate,
            "currency": currency,
            "psu_efficiency": self.psu_efficiency,
            "window_sec": window_sec,
            "bucket_sec": bucket_sec,
            "first_ts": (agg[9] / 1000.0) if count and agg[9] is not None else None,
            "last_ts": (agg[10] / 1000.0) if count and agg[10] is not None else None,
        }
        series = []
        for r in rows or []:
            b = int(r[0])
            n = int(r[1] or 0)
            bucket_start = max(since, since + window_sec - (b + 1) * bucket_sec)
            bucket_sum_w = float(r[11] or 0)
            bucket_inf_w = float(r[9] or 0)
            bucket_energy = (bucket_sum_w * self.sample_interval / 3_600_000.0) / eff
            bucket_inf_kwh = (bucket_inf_w * self.sample_interval / 3_600_000.0) / eff
            series.append(
                {
                    "ts": round(bucket_start, 3),
                    "time": _iso_now(bucket_start),
                    "samples": n,
                    "avg_w": round(float(r[2] or 0), 2),
                    "max_w": round(float(r[3] or 0), 2),
                    "min_w": round(float(r[4] or 0), 2),
                    "avg_wall_w": round(float(r[2] or 0) / eff, 2),
                    "avg_gpu_w": round(float(r[5] or 0), 2),
                    "avg_cpu_w": round(float(r[6] or 0), 2),
                    "energy_kwh": round(bucket_energy, 5),
                    "idle_kwh": round(max(0.0, bucket_energy - bucket_inf_kwh), 5),
                    "inference_kwh": round(bucket_inf_kwh, 5),
                    "cost": round(bucket_energy * rate, 5),
                    "inference_samples": int(r[10] or 0),
                }
            )
        result["series"] = series
        result["bucket_sec"] = bucket_sec
        result["window_sec"] = window_sec
        result["current"] = result["stats"]
        return result


class PowerSampler:
    """Background sampler: writes one SQLite row per interval, prunes hourly."""

    def __init__(
        self,
        store: PowerStore,
        collect_fn,
        log_fn=None,
        rapl_fn=None,
    ):
        self.store = store
        self.collect_fn = collect_fn  # returns dict(gpu_w, cpu_w, gpu_util, cpu_util, gpu_mem_used_mb, gpu_mem_total_mb, cpu_source)
        self.log_fn = log_fn
        self.rapl_fn = rapl_fn
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_prune = 0.0
        self._last_error_log = 0.0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="power-sampler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def sample_once(self) -> dict | None:
        try:
            data = self.collect_fn() or {}
            sample = self.store.insert(
                time.time(),
                data.get("gpu_w", 0),
                data.get("cpu_w", 0),
                self.store.base_w,
                gpu_util=data.get("gpu_util"),
                cpu_util=data.get("cpu_util"),
                gpu_mem_used_mb=data.get("gpu_mem_used_mb"),
                gpu_mem_total_mb=data.get("gpu_mem_total_mb"),
                cpu_source=data.get("cpu_source"),
            )
            now = time.time()
            if now - self._last_prune > 3600:
                self._last_prune = now
                self.store.prune(now)
            return sample
        except Exception as e:
            now = time.time()
            if self.log_fn and now - self._last_error_log > 300:
                self._last_error_log = now
                try:
                    self.log_fn("power", f"sample failed: {e}", "ERROR")
                except Exception:
                    pass
            return None

    def _loop(self) -> None:
        # small initial delay so server startup is not slowed by GPU probing
        self._stop.wait(1.0)
        while not self._stop.is_set():
            self.sample_once()
            self._stop.wait(self.store.sample_interval)


class _RaplReader:
    """Intel RAPL package energy counter -> watts (best-effort, optional)."""

    def __init__(self, path: str = "/sys/class/powercap/intel-rapl:0/energy_uj"):
        self.path = path
        self._prev = None
        self._prev_t = None

    def read(self) -> float | None:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                val = int((f.read() or "0").strip())
        except Exception:
            return None
        root = os.path.dirname(self.path)
        max_range = None
        try:
            with open(os.path.join(root, "max_energy_range_uj"), "r", encoding="utf-8") as f:
                max_range = int((f.read() or "0").strip())
        except Exception:
            pass
        now = time.monotonic()
        watts = None
        if self._prev is not None and self._prev_t is not None:
            dt = now - self._prev_t
            delta = val - self._prev
            if delta < 0 and max_range:
                delta += max_range
            if dt > 0.2 and delta >= 0:
                watts = (delta / 1_000_000.0) / dt  # uJ/s -> W
        self._prev = val
        self._prev_t = now
        return watts


# ---------------------------------------------------------------------------
# 4. download helpers (free space, retry classification)
# ---------------------------------------------------------------------------


class DownloadSpaceError(RuntimeError):
    pass


DOWNLOAD_RETRY_ERRORS = (
    urllib.error.URLError,
    TimeoutError,
    socket.timeout,
    ConnectionError,
    http.client.HTTPException,
    OSError,
)


def is_retryable_error(exc: BaseException) -> bool:
    """True when a failed transfer is worth retrying with resume."""
    if isinstance(exc, DownloadSpaceError):
        return False
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in (408, 425, 429, 500, 502, 503, 504)
    if isinstance(exc, DOWNLOAD_RETRY_ERRORS):
        if isinstance(exc, OSError) and not isinstance(exc, (TimeoutError, ConnectionError, socket.timeout)):
            # local filesystem errors (ENOSPC, EACCES, EROFS...) are not network blips
            if exc.errno in (errno.ENOSPC, errno.EACCES, errno.EROFS, errno.EDQUOT, errno.ENOENT):
                return False
        return True
    return False


def download_space_check(
    dest_path: str,
    *,
    needed_bytes: int = 0,
    part_bytes: int = 0,
    margin_bytes: int = 256 * 1024 * 1024,
) -> dict:
    """Raise DownloadSpaceError when the destination cannot hold the file.

    needed_bytes == 0 means the final size is unknown; in that case only the
    safety margin is required and the caller re-checks once Content-Length is
    known.
    """
    free = free_space_bytes(os.path.dirname(dest_path) or dest_path)
    remaining = max(0, int(needed_bytes) - max(0, int(part_bytes))) if needed_bytes else 0
    required = remaining + margin_bytes
    if free < required:
        raise DownloadSpaceError(
            "พื้นที่ว่างไม่พอสำหรับดาวน์โหลด — ต้องใช้ประมาณ "
            f"{gib(required)} GB (เหลือ {gib(free)} GB ที่ปลายทาง)"
            if needed_bytes
            else f"พื้นที่ว่างไม่พอ — เหลือ {gib(free)} GB (ต้องมีอย่างน้อย {gib(margin_bytes)} GB)"
        )
    return {"free_bytes": free, "needed_bytes": needed_bytes, "remaining_bytes": remaining, "margin_bytes": margin_bytes}


# ---------------------------------------------------------------------------
# 5. in-app image generation memory guard
# ---------------------------------------------------------------------------


class MemoryInsufficient(Exception):
    def __init__(self, payload: dict):
        super().__init__(payload.get("error") or "memory insufficient")
        self.payload = payload


def image_memory_estimate_bytes(arch: str, file_sizes: list[int], n: int = 1) -> dict:
    """Estimate peak VRAM needed by ComfyUI for one image (or n batch)."""
    arch = "flux3" if str(arch or "").lower() in ("flux3", "flux", "flux-3") else "sdxl"
    weights = sum(int(x or 0) for x in file_sizes)
    if arch == "flux3":
        overhead = int(2.2 * 1024 ** 3)   # text encoder + latent + torch/cuda context
        factor = 1.12
    else:
        overhead = int(1.6 * 1024 ** 3)   # VAE decode + torch/cuda context
        factor = 1.15
    peak = int(weights * factor) + overhead
    # extra images in the same batch reuse weights; only latents/decoding grow
    if n > 1:
        peak += int((n - 1) * 0.35 * 1024 ** 3)
    return {"arch": arch, "weights_bytes": weights, "peak_bytes": peak}


def evaluate_image_memory(
    *,
    needed_bytes: int,
    gpu_list: list[dict],
    mem: dict,
    loaded_models: list[str],
    auto_unload: bool = False,
    unload_fn=None,
    reread_fn=None,
    poll_attempts: int = 8,
    poll_sleep: float = 0.7,
) -> dict:
    """Decide whether an image model can load next to the current models.

    Returns a report dict with ok=True when there is room. When there is not,
    either swaps (unloads main models when auto_unload and unload_fn given) or
    raises MemoryInsufficient with an actionable payload.
    """
    def snapshot():
        gpus = gpu_list() if callable(gpu_list) else (gpu_list or [])
        m = mem() if callable(mem) else (mem or {})
        g = gpus[0] if gpus else {}
        total_mb = float(g.get("mem_total") or 0)
        used_mb = float(g.get("mem_used") or 0)
        free_mb = max(0.0, total_mb - used_mb) if total_mb else 0.0
        return {
            "gpu": g,
            "gpu_total_mb": round(total_mb, 1),
            "gpu_used_mb": round(used_mb, 1),
            "gpu_free_mb": round(free_mb, 1),
            "ram_total": int(m.get("total") or 0),
            "ram_available": int(m.get("available") or 0),
            "swap_free": int(m.get("swap_free") or 0),
        }

    needed_mb = int(math.ceil(max(0, needed_bytes) / (1024.0 ** 2)))
    snap = snapshot()
    gpu_free_mb = snap["gpu_free_mb"]
    gpu_known = snap["gpu_total_mb"] > 0
    ram_free = snap["ram_available"] + snap["swap_free"]
    loaded = [str(x) for x in (loaded_models or []) if x]
    ram_ok = True

    report = {
        "needed_mb": needed_mb,
        "needed_gib": gib(needed_bytes),
        "gpu_total_mb": snap["gpu_total_mb"],
        "gpu_used_mb": snap["gpu_used_mb"],
        "gpu_free_mb_before": gpu_free_mb,
        "gpu_free_mb_after": gpu_free_mb,
        "ram_available_bytes": snap["ram_available"],
        "swap_free_bytes": snap["swap_free"],
        "loaded_models_before": loaded,
        "swapped": False,
        "auto_unload": bool(auto_unload),
        "ok": True,
        "action": "none",
    }

    def fits(free_mb: float) -> bool:
        if not gpu_known:
            # No GPU telemetry (CPU-only / VM): only check system RAM.
            return False
        return free_mb + 64.0 >= needed_mb  # 64 MiB driver headroom

    if gpu_known and fits(gpu_free_mb):
        report["ok"] = True
        report["action"] = "none"
        return report

    # VRAM is tight: can the image model spill into system RAM?
    shortfall = max(0, needed_bytes - int(gpu_free_mb * 1024 * 1024)) if gpu_known else needed_bytes
    if ram_free + int(gpu_free_mb * 1024 * 1024) < int(needed_bytes * 0.9):
        ram_ok = False
    report["ram_ok"] = ram_ok

    if loaded and auto_unload and unload_fn is not None:
        try:
            unload_fn()
        except Exception as e:
            report["unload_error"] = str(e)[:300]
        for _ in range(max(1, int(poll_attempts))):
            time.sleep(max(0.05, float(poll_sleep)))
            fresh = snapshot()
            if reread_fn is not None:
                try:
                    reread_fn()
                except Exception:
                    pass
            snap = fresh
            gpu_free_mb = fresh["gpu_free_mb"]
            if fits(gpu_free_mb):
                report.update(
                    {
                        "ok": True,
                        "action": "swapped",
                        "swapped": True,
                        "gpu_free_mb_after": gpu_free_mb,
                        "gpu_used_mb": fresh["gpu_used_mb"],
                        "ram_available_bytes": fresh["ram_available"],
                    }
                )
                return report
            if not gpu_known:
                break
        report["gpu_free_mb_after"] = gpu_free_mb

    # still no room
    report["ok"] = False
    if not gpu_known:
        report["action"] = "error"
        report["error"] = (
            "ตรวจไม่พบ GPU/VRAM — ไม่สามารถยืนยันหน่วยความจำสำหรับสร้างรูปได้ "
            f"(ต้องใช้ประมาณ {report['needed_gib']} GB)"
        )
        report["can_swap"] = False
        raise MemoryInsufficient(report)

    can_swap = bool(loaded) and not report["swapped"]
    if not ram_ok:
        report["action"] = "error"
        report["error"] = (
            f"VRAM ไม่พอและ RAM สำรองไม่พอ — ต้องใช้ประมาณ {report['needed_gib']} GB "
            f"(VRAM ว่าง {round(gpu_free_mb / 1024.0, 2)} GB · RAM+swap ว่าง {gib(ram_free)} GB)"
        )
        report["can_swap"] = False
    elif can_swap:
        report["action"] = "need_swap"
        report["can_swap"] = True
        report["error"] = (
            f"VRAM ไม่พอ — ต้องใช้ประมาณ {report['needed_gib']} GB "
            f"แต่เหลือ {round(gpu_free_mb / 1024.0, 2)} GB และมีโมเดลโหลดอยู่ "
            f"({', '.join(loaded[:3])}{'…' if len(loaded) > 3 else ''}) — "
            "ส่ง auto_unload=true เพื่อสลับโหลดอัตโนมัติ"
        )
    else:
        report["action"] = "error"
        report["can_swap"] = False
        report["error"] = (
            f"VRAM ไม่พอสำหรับสร้างรูป — ต้องใช้ประมาณ {report['needed_gib']} GB "
            f"แต่เหลือ {round(gpu_free_mb / 1024.0, 2)} GB"
        )
    raise MemoryInsufficient(report)


# ---------------------------------------------------------------------------
# 6. health monitor + auto-restart
# ---------------------------------------------------------------------------


class HealthMonitor:
    def __init__(
        self,
        state_path: str,
        check_fn,
        restart_fn,
        log_fn=None,
        *,
        interval: float = 30.0,
        fail_threshold: int = 3,
        auto_restart: bool = True,
        restart_cooldown: float = 180.0,
        check_timeout: float = 8.0,
    ):
        self.state_path = state_path
        self.check_fn = check_fn
        self.restart_fn = restart_fn
        self.log_fn = log_fn
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._restart_in_progress = False

        saved = _read_json(state_path, {}) or {}
        self.interval = max(2.0, float(saved.get("interval_sec") or interval))
        self.fail_threshold = max(1, min(20, int(saved.get("fail_threshold") or fail_threshold)))
        self.auto_restart = bool(saved.get("auto_restart", auto_restart))
        self.restart_cooldown = max(10.0, float(restart_cooldown))
        self.check_timeout = float(check_timeout)
        self.consecutive_failures = 0
        self.status = "unknown"
        self.last_check: float | None = None
        self.last_ok: float | None = None
        self.last_latency_ms: float | None = None
        self.last_error: str | None = None
        self.last_restart: float | None = None
        self.restart_count = int(saved.get("restart_count") or 0)
        self.incidents: list[dict] = list(saved.get("incidents") or [])[-50:]

    def _log(self, msg: str, level: str = "INFO") -> None:
        if self.log_fn:
            try:
                self.log_fn("service", msg, level)
            except Exception:
                pass

    def _persist(self) -> None:
        with self._lock:
            data = {
                "status": self.status,
                "consecutive_failures": self.consecutive_failures,
                "last_check": self.last_check,
                "last_ok": self.last_ok,
                "last_latency_ms": self.last_latency_ms,
                "last_error": self.last_error,
                "last_restart": self.last_restart,
                "restart_count": self.restart_count,
                "auto_restart": self.auto_restart,
                "fail_threshold": self.fail_threshold,
                "interval_sec": self.interval,
                "incidents": self.incidents[-50:],
            }
        try:
            _atomic_write_json(self.state_path, data)
        except Exception:
            pass

    def _incident(self, kind: str, message: str, **extra) -> None:
        with self._lock:
            self.incidents.append(
                {"ts": time.time(), "time": _iso_now(), "type": kind, "message": message, **extra}
            )
            self.incidents = self.incidents[-50:]

    def config(self) -> dict:
        return {
            "auto_restart": self.auto_restart,
            "fail_threshold": self.fail_threshold,
            "interval_sec": self.interval,
            "restart_cooldown_sec": self.restart_cooldown,
        }

    def configure(self, body: dict) -> dict:
        if "auto_restart" in body:
            self.auto_restart = bool(body.get("auto_restart"))
        if "fail_threshold" in body:
            try:
                self.fail_threshold = max(1, min(20, int(body.get("fail_threshold"))))
            except Exception:
                raise ValueError("fail_threshold must be an integer (1-20)")
        if "interval_sec" in body:
            try:
                self.interval = max(2.0, min(3600.0, float(body.get("interval_sec"))))
            except Exception:
                raise ValueError("interval_sec must be a number (2-3600)")
        self._persist()
        return self.config()

    def status_dict(self) -> dict:
        return {
            "ok": True,
            "status": self.status,
            "consecutive_failures": self.consecutive_failures,
            "last_check": self.last_check,
            "last_check_iso": _iso_now(self.last_check) if self.last_check else None,
            "last_ok": self.last_ok,
            "last_ok_iso": _iso_now(self.last_ok) if self.last_ok else None,
            "last_latency_ms": self.last_latency_ms,
            "last_error": self.last_error,
            "last_restart": self.last_restart,
            "last_restart_iso": _iso_now(self.last_restart) if self.last_restart else None,
            "restart_count": self.restart_count,
            "restart_in_progress": self._restart_in_progress,
            "config": self.config(),
            "incidents": list(self.incidents[-20:]),
        }

    def _spawn_restart(self, reason: str) -> bool:
        with self._lock:
            if self._restart_in_progress:
                return False
            now = time.time()
            if self.last_restart and (now - self.last_restart) < self.restart_cooldown:
                return False
            self._restart_in_progress = True

        def worker():
            nonlocal_self = self
            started = time.time()
            info = {"ok": False, "error": None}
            try:
                info = nonlocal_self.restart_fn(reason) or {}
            except Exception as e:
                info = {"ok": False, "error": str(e)[:300]}
            with nonlocal_self._lock:
                nonlocal_self._restart_in_progress = False
                nonlocal_self.last_restart = started
                nonlocal_self.restart_count += 1
            ok = bool(info.get("ok"))
            nonlocal_self._incident(
                "auto_restart" if ok else "auto_restart_failed",
                ("restarted automatically" if ok else "auto-restart failed"),
                reason=reason,
                detail=str(info.get("error") or info.get("output") or "")[:400],
            )
            nonlocal_self._log(
                f"auto-restart {'ok' if ok else 'failed'} (reason={reason}) {info.get('error') or ''}",
                "INFO" if ok else "ERROR",
            )
            nonlocal_self._persist()

        threading.Thread(target=worker, name="health-restart", daemon=True).start()
        return True

    def run_check(self, allow_auto_restart: bool = True) -> dict:
        started = time.time()
        result = {"ok": False, "error": "check failed"}
        try:
            result = self.check_fn() or {}
        except Exception as e:
            result = {"ok": False, "error": str(e)[:300]}
        latency_ms = round((time.time() - started) * 1000.0, 1)
        now = time.time()
        ok = bool(result.get("ok"))
        schedule = False
        reason = ""
        with self._lock:
            self.last_check = now
            self.last_latency_ms = latency_ms
            if ok:
                was_failing = self.status in ("degraded", "unhealthy")
                self.consecutive_failures = 0
                self.status = "healthy"
                self.last_ok = now
                self.last_error = None
                if was_failing:
                    self._incident("recovered", "service recovered", latency_ms=latency_ms)
            else:
                self.consecutive_failures += 1
                self.last_error = str(result.get("error") or "no response")[:300]
                if self.consecutive_failures >= self.fail_threshold:
                    self.status = "unhealthy"
                else:
                    self.status = "degraded"
                if self.consecutive_failures in (1, self.fail_threshold) or (
                    self.consecutive_failures > self.fail_threshold
                    and self.consecutive_failures % max(1, self.fail_threshold) == 0
                ):
                    self._incident(
                        "health_failure",
                        f"health check failed ({self.consecutive_failures}x): {self.last_error}",
                        latency_ms=latency_ms,
                    )
                if (
                    allow_auto_restart
                    and self.auto_restart
                    and self.consecutive_failures >= self.fail_threshold
                ):
                    can = (
                        not self._restart_in_progress
                        and not (
                            self.last_restart
                            and (now - self.last_restart) < self.restart_cooldown
                        )
                    )
                    if can:
                        schedule = True
                        reason = f"unhealthy x{self.consecutive_failures}: {self.last_error}"
        # log transitions / failures (avoid spamming on every cycle)
        if not ok and (self.consecutive_failures == 1 or self.consecutive_failures == self.fail_threshold):
            self._log(
                f"health check failed ({self.consecutive_failures}/{self.fail_threshold}): {self.last_error}",
                "WARNING" if self.consecutive_failures < self.fail_threshold else "ERROR",
            )
        if ok and self.consecutive_failures == 0:
            pass
        self._persist()
        restarted = False
        if schedule:
            restarted = self._spawn_restart(reason)
        return {
            "ok": ok,
            "status": self.status,
            "latency_ms": latency_ms,
            "consecutive_failures": self.consecutive_failures,
            "error": self.last_error,
            "detail": result,
            "auto_restart_triggered": restarted,
        }

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self.status = "unknown"
        self._thread = threading.Thread(target=self._loop, name="health-monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        self._stop.wait(2.0)
        while not self._stop.is_set():
            try:
                self.run_check()
            except Exception:
                pass
            self._stop.wait(self.interval)


# ---------------------------------------------------------------------------
# 7. system ops: git update / rollback + uninstall plan/trigger
# ---------------------------------------------------------------------------

BACKUP_PREFIX = "backup-before-"
PACMAN_DB_LOCK_DEFAULT = "/var/lib/pacman/db.lck"
_SAFE_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/\-]{0,79}$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


def pacman_lock_info(path: str | None = None) -> dict:
    """Read-only check for a leftover/active pacman transaction lock."""
    lock_path = str(path or os.environ.get("PACMAN_DB_LOCK") or PACMAN_DB_LOCK_DEFAULT)
    return {"path": lock_path, "locked": os.path.exists(lock_path)}


def pacman_lock_error(lock: dict) -> str:
    return (
        f"พบไฟล์ lock ของ pacman ค้างอยู่: {lock.get('path') or PACMAN_DB_LOCK_DEFAULT} — "
        "ห้ามเริ่มอัปเดต/ติดตั้งซ้อนกัน ตรวจสอบก่อน: pgrep -a pacman || true; "
        "pgrep -a yay || true; pgrep -a paru || true — ถ้าแน่ใจว่าไม่มี pacman ทำงาน "
        f"ให้ลบ lock: sudo rm -f {lock.get('path') or PACMAN_DB_LOCK_DEFAULT} แล้วลองใหม่"
    )


class SystemOps:
    def __init__(
        self,
        repo_dir: str,
        state_dir: str,
        *,
        backup_dir: str | None = None,
        log_fn=None,
        restart_fn=None,
        uninstall_script: str = "/usr/local/bin/ai-stack-uninstall",
        timeout: float = 90.0,
        pacman_lock_path: str | None = None,
    ):
        self.repo_dir = os.path.abspath(repo_dir)
        self.state_dir = os.path.abspath(state_dir)
        self.backup_dir = backup_dir or os.path.join(self.state_dir, "backups")
        self.history_file = os.path.join(self.state_dir, "updates.json")
        self.install_required_file = os.path.join(self.state_dir, "install-required.json")
        self.install_applied_file = os.path.join(self.state_dir, "install-applied.json")
        self.log_fn = log_fn
        self.restart_fn = restart_fn
        self.uninstall_script = uninstall_script
        self.timeout = float(timeout)
        self.pacman_lock_path = (
            pacman_lock_path or os.environ.get("PACMAN_DB_LOCK") or PACMAN_DB_LOCK_DEFAULT
        )
        self._lock = threading.Lock()

    def pacman_lock(self) -> dict:
        return pacman_lock_info(self.pacman_lock_path)

    # -- utilities -----------------------------------------------------
    def _log(self, msg: str, level: str = "INFO") -> None:
        if self.log_fn:
            try:
                self.log_fn("system", msg, level)
            except Exception:
                pass

    def _run(self, args: list[str], timeout: float | None = None, cwd: str | None = None):
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
        try:
            p = subprocess.run(
                args,
                cwd=cwd or self.repo_dir,
                capture_output=True,
                text=True,
                timeout=timeout or self.timeout,
                env=env,
                stdin=subprocess.DEVNULL,
            )
            return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
        except subprocess.TimeoutExpired:
            return 124, "", f"timeout after {timeout or self.timeout}s"
        except Exception as e:
            return 127, "", str(e)

    def _git(self, *args: str, timeout: float | None = None):
        return self._run(["git", "-C", self.repo_dir, *args], timeout=timeout)

    def _history(self) -> list[dict]:
        data = _read_json(self.history_file, []) or []
        return data if isinstance(data, list) else []

    def _save_history(self, history: list[dict]) -> None:
        _atomic_write_json(self.history_file, history[-50:])

    def _record(self, entry: dict) -> None:
        hist = self._history()
        hist.append(entry)
        self._save_history(hist)

    def _is_git_repo(self) -> bool:
        if not os.path.isdir(self.repo_dir):
            return False
        rc, out, _ = self._git("rev-parse", "--is-inside-work-tree", timeout=10)
        return rc == 0 and out.strip() == "true"

    def _commit(self, ref: str = "HEAD") -> str | None:
        rc, out, _ = self._git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", timeout=10)
        return out.strip() if rc == 0 and out.strip() else None

    def _short(self, ref: str) -> str:
        rc, out, _ = self._git("rev-parse", "--short", ref, timeout=10)
        return out.strip() if rc == 0 else str(ref)[:8]

    def _dirty(self) -> list[str]:
        rc, out, _ = self._git("status", "--porcelain", "--untracked-files=no", timeout=15)
        if rc != 0 or not out:
            return []
        return [ln for ln in out.splitlines() if ln.strip()]

    def _branch(self) -> str | None:
        rc, out, _ = self._git("symbolic-ref", "--short", "-q", "HEAD", timeout=10)
        return out.strip() if rc == 0 and out.strip() else None

    def _remote_url(self) -> str:
        rc, out, _ = self._git("remote", "get-url", "origin", timeout=10)
        return _sanitize_url(out.strip()) if rc == 0 else ""

    def _tags(self, prefix: str = BACKUP_PREFIX, limit: int = 20) -> list[dict]:
        rc, out, _ = self._git(
            "for-each-ref", "--sort=-creatordate",
            "--format=%(refname:short)\t%(objectname:short)\t%(creatordate:unix)",
            "refs/tags",
            timeout=15,
        )
        tags = []
        if rc == 0:
            for ln in out.splitlines():
                parts = ln.split("\t")
                if len(parts) < 3 or not parts[0].startswith(prefix):
                    continue
                try:
                    created = int(parts[2])
                except Exception:
                    created = 0
                tags.append({"tag": parts[0], "commit": parts[1], "created": created})
        return tags[:limit]

    def _state_snapshot_files(self) -> list[str]:
        """Small config/auth files worth snapshotting before an update."""
        candidates = [
            "admin.json", "totp.json", "api-keys.json", "presets.json", "idle.json",
            "benchmarks.json", "hf-jobs.json", "images.json", "mcp-token",
            "session-secret", "updates.json", "health.json",
        ]
        out = []
        for name in candidates:
            p = os.path.join(self.state_dir, name)
            try:
                if os.path.isfile(p) and os.path.getsize(p) < 20 * 1024 * 1024:
                    out.append(name)
            except OSError:
                pass
        mc = os.path.join(self.state_dir, "model-configs")
        if os.path.isdir(mc):
            for name in sorted(os.listdir(mc)):
                p = os.path.join(mc, name)
                if os.path.isfile(p) and os.path.getsize(p) < 5 * 1024 * 1024:
                    out.append(os.path.join("model-configs", name))
        return out

    def create_backup(self, label: str = "update") -> dict:
        """Create a git backup tag + a state snapshot directory (0600)."""
        if not self._is_git_repo():
            raise ValueError("ไม่พบ git repository ที่ " + self.repo_dir)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        tag = f"{BACKUP_PREFIX}{label}-{stamp}"
        suffix = 1
        while True:
            rc, _o, _e = self._git("rev-parse", "--verify", "--quiet", f"refs/tags/{tag}", timeout=10)
            if rc != 0:
                break
            suffix += 1
            tag = f"{BACKUP_PREFIX}{label}-{stamp}-{suffix}"
        commit = self._commit("HEAD")
        rc, out, err = self._git("tag", tag, commit, timeout=15)
        if rc != 0:
            raise ValueError(f"สร้าง git tag ไม่สำเร็จ: {err or out}")
        os.makedirs(self.backup_dir, mode=0o700, exist_ok=True)
        snap_dir = os.path.join(self.backup_dir, tag)
        os.makedirs(snap_dir, mode=0o700, exist_ok=True)
        copied = []
        for rel in self._state_snapshot_files():
            src = os.path.join(self.state_dir, rel)
            dst = os.path.join(snap_dir, rel)
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
                copied.append(rel)
            except OSError:
                continue
        manifest = {
            "tag": tag,
            "commit": commit,
            "label": label,
            "created": time.time(),
            "created_iso": _iso_now(),
            "files": copied,
        }
        try:
            with open(os.path.join(snap_dir, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump(manifest, f, ensure_ascii=False, indent=1)
            os.chmod(snap_dir, 0o700)
        except OSError:
            pass
        return {"tag": tag, "commit": commit, "snapshot_dir": snap_dir, "files": copied}

    def _restore_snapshot(self, snap_dir: str) -> list[str]:
        manifest = _read_json(os.path.join(snap_dir, "manifest.json"), {}) or {}
        restored = []
        for rel in manifest.get("files") or []:
            src = os.path.join(snap_dir, rel)
            dst = os.path.join(self.state_dir, rel)
            if not os.path.isfile(src):
                continue
            # never let a manifest escape the state dir
            root = os.path.realpath(self.state_dir)
            real_dst = os.path.realpath(dst)
            if not (real_dst == root or real_dst.startswith(root + os.sep)):
                continue
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
                restored.append(rel)
            except OSError:
                continue
        return restored

    def _schedule_restart(self) -> bool:
        if not self.restart_fn:
            return False
        try:
            self.restart_fn()
            return True
        except Exception:
            return False

    # -- system-level change detection + persistent install reminder ---
    _SYSTEM_CHANGE_FILES = {
        "install.sh",
        "install-root.sh",
        "install-user.sh",
        "install-llama-swap-root.sh",
        "llama-swap-sync",
        "llama-swap-sync.sh",
        "llama-swap-scan.py",
        "llama-swap-user.service",
        "setup-systemd-modes.sh",
        "revert-root.sh",
        "ollama-docker-bridge.sh",
        "arch-ai-dashboard.service",
        "comfyui.service",
        "ollama-docker-bridge.service",
        "rgb-off.service",
    }
    _SYSTEM_CHANGE_PREFIXES = ("scripts/",)

    def _is_system_change(self, path: str) -> bool:
        rel = str(path or "").strip().replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        if not rel:
            return False
        if any(rel.startswith(p) for p in self._SYSTEM_CHANGE_PREFIXES):
            return True
        base = os.path.basename(rel)
        if base in self._SYSTEM_CHANGE_FILES or base.endswith(".service"):
            return True
        if rel in ("dashboard/requirements.txt", "dashboard/.env.example"):
            return True
        return False

    def system_change_files(self, files) -> list[str]:
        if not isinstance(files, (list, tuple, set)):
            return []
        out = []
        for item in files:
            rel = str(item or "").strip()
            if rel and self._is_system_change(rel) and rel not in out:
                out.append(rel)
        return out

    def _install_command(self) -> str:
        return f"cd {shlex.quote(self.repo_dir)} && ./install.sh"

    def _install_required_payload(self, data: dict) -> dict:
        commit = str(data.get("commit") or "").strip()
        files = data.get("files")
        files = [str(x) for x in files if str(x).strip()] if isinstance(files, list) else []
        return {
            "needs_install": True,
            "commit": commit,
            "commit_short": commit[:8] if commit else "",
            "files": files,
            "reason": str(data.get("reason") or "update"),
            "detected_at": data.get("detected_at"),
            "detected_at_iso": data.get("detected_at_iso"),
            "from": data.get("from"),
            "to": data.get("to"),
            "install_command": self._install_command(),
        }

    def _write_install_required(self, files, reason: str, old_commit=None, new_commit=None) -> dict:
        commit = str(new_commit or self._commit("HEAD") or "").strip()
        clean_files = self.system_change_files(files)
        prev = _read_json(self.install_required_file, {}) or {}
        if (
            isinstance(prev, dict)
            and prev.get("needs_install")
            and reason == "update"
            and isinstance(prev.get("files"), list)
        ):
            merged = [str(x) for x in prev.get("files") if str(x).strip()]
            for rel in clean_files:
                if rel not in merged:
                    merged.append(rel)
            clean_files = merged
        info = {
            "needs_install": True,
            "commit": commit,
            "short_commit": commit[:8] if commit else "",
            "files": clean_files,
            "reason": reason,
            "from": old_commit,
            "to": new_commit or commit,
            "detected_at": time.time(),
            "detected_at_iso": _iso_now(),
        }
        try:
            _atomic_write_json(self.install_required_file, info, mode=0o600)
        except Exception as e:
            self._log(f"failed to persist install-required state: {e}", "WARNING")
        return info

    def _read_install_applied(self) -> dict:
        data = _read_json(self.install_applied_file, {}) or {}
        return data if isinstance(data, dict) else {}

    def clear_install_required(self, by: str = "manual", commit: str | None = None) -> dict:
        current = str(commit or self._commit("HEAD") or "").strip()
        cleared_at = time.time()
        if current:
            try:
                _atomic_write_json(
                    self.install_applied_file,
                    {
                        "commit": current,
                        "applied_at": cleared_at,
                        "applied_at_iso": _iso_now(cleared_at),
                        "by": by,
                    },
                    mode=0o600,
                )
            except Exception as e:
                self._log(f"failed to write install-applied marker: {e}", "WARNING")
        try:
            _atomic_write_json(
                self.install_required_file,
                {
                    "needs_install": False,
                    "commit": None,
                    "cleared_at": cleared_at,
                    "cleared_at_iso": _iso_now(cleared_at),
                    "cleared_by": by,
                    "applied_commit": current,
                },
                mode=0o600,
            )
        except Exception as e:
            self._log(f"failed to clear install-required state: {e}", "WARNING")
        return {
            "ok": True,
            "needs_install": False,
            "cleared": True,
            "cleared_by": by,
            "commit": current or None,
            "commit_short": current[:8] if current else None,
        }

    def install_requirement(self) -> dict | None:
        """Return the persisted pending ./install.sh reminder, if any.

        Automatically clears the reminder when install.sh/install-applied.json
        records the current HEAD (or the commit that triggered the reminder).
        """
        data = _read_json(self.install_required_file, {}) or {}
        if not isinstance(data, dict) or not data.get("needs_install"):
            return None
        req_commit = str(data.get("commit") or "").strip()
        cur = self._commit("HEAD")
        applied = str(self._read_install_applied().get("commit") or "").strip()
        if applied and cur and (applied == cur or (req_commit and applied == req_commit)):
            self.clear_install_required(by="install.sh", commit=cur)
            return None
        return self._install_required_payload(data)

    def _install_status_fields(self, pending: dict | None = None) -> dict:
        pending = pending if isinstance(pending, dict) else None
        fields = {
            "needs_install": bool(pending),
            "needs_install_files": pending["files"] if pending else [],
            "needs_install_commit": pending["commit"] if pending else None,
            "needs_install_commit_short": pending["commit_short"] if pending else None,
            "needs_install_reason": pending["reason"] if pending else None,
            "needs_install_detected_at": pending["detected_at"] if pending else None,
            "needs_install_info": pending,
            "install_command": (
                pending["install_command"] if pending else self._install_command()
            ),
        }
        return fields

    # -- public: status ------------------------------------------------
    def status(self, fetch: bool = False) -> dict:
        lock = self.pacman_lock()
        base = {
            "ok": True,
            "repo_dir": self.repo_dir,
            "is_git": self._is_git_repo(),
            "backup_dir": self.backup_dir,
            "history": self._history()[-10:],
            "pacman_locked": bool(lock["locked"]),
            "pacman_lock_path": lock["path"],
            **self._install_status_fields(None),
        }
        if not base["is_git"]:
            base.update(
                {
                    "ok": False,
                    "error": "repo นี้ไม่ได้อยู่ใน git repository",
                    "branch": None,
                    "commit": None,
                    "dirty": [],
                    "backups": [],
                }
            )
            return base
        branch = self._branch()
        commit = self._commit("HEAD")
        dirty = self._dirty()
        remote_url = self._remote_url()
        upstream = None
        ahead = behind = None
        rc, out, _ = self._git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", timeout=10)
        if rc == 0 and out.strip():
            upstream = out.strip()
        fetch_error = None
        if fetch:
            rc, _o, err = self._git("fetch", "--prune", "origin", timeout=45)
            if rc != 0:
                fetch_error = (err or "fetch failed")[:300]
        if upstream:
            rc, out, _ = self._git(
                "rev-list", "--left-right", "--count", f"HEAD...{upstream}", timeout=15
            )
            if rc == 0 and out:
                parts = out.split()
                if len(parts) == 2:
                    ahead, behind = int(parts[0]), int(parts[1])
        to_commit = None
        if upstream:
            to_commit = self._commit(upstream)
        base.update(
            {
                "branch": branch,
                "commit": commit,
                "commit_short": self._short("HEAD") if commit else None,
                "dirty": dirty,
                "clean": not dirty,
                "remote": remote_url,
                "upstream": upstream,
                "ahead": ahead,
                "behind": behind,
                "up_to_date": (ahead == 0 if ahead is not None else None),
                "remote_commit": to_commit,
                "fetch_error": fetch_error,
                "backups": self._tags(BACKUP_PREFIX, 20),
                "restart_hook": bool(self.restart_fn),
                **self._install_status_fields(self.install_requirement()),
            }
        )
        return base

    # -- public: update ------------------------------------------------
    def update(self, restart: bool = False, fetch_only: bool = False) -> dict:
        with self._lock:
            lock = self.pacman_lock()
            if lock.get("locked"):
                self._log(
                    f"update rejected: pacman db lock present ({lock.get('path')})",
                    "WARNING",
                )
                raise ValueError(pacman_lock_error(lock))
            if not self._is_git_repo():
                raise ValueError("repo นี้ไม่ได้อยู่ใน git repository")
            dirty = self._dirty()
            if dirty:
                raise ValueError(
                    "มีไฟล์ที่แก้ค้างอยู่ใน repo (" + f"{len(dirty)} ไฟล์" + ") — commit หรือ stash ก่อนอัปเดต"
                )
            rc, out, err = self._git("remote", "get-url", "origin", timeout=10)
            if rc != 0 or not out.strip():
                raise ValueError("ไม่พบ git remote 'origin'")
            rc, out, err = self._git("fetch", "--prune", "origin", timeout=60)
            if rc != 0:
                raise ValueError(f"git fetch ไม่สำเร็จ: {(err or out)[:300]}")
            rc, up, _ = self._git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", timeout=10)
            if rc != 0 or not up.strip():
                raise ValueError("branch นี้ยังไม่ได้ track remote — ตั้ง upstream ก่อน")
            upstream = up.strip()
            old = self._commit("HEAD")
            new = self._commit(upstream)
            if not old or not new:
                raise ValueError("ไม่สามารถอ่าน commit ปัจจุบันได้")
            if old == new and not fetch_only:
                return {
                    "ok": True,
                    "updated": False,
                    "message": "อัปเดตล่าสุดแล้ว",
                    "from": old,
                    "to": new,
                    **self._install_status_fields(self.install_requirement()),
                }
            rc, _o, _e = self._git("merge-base", "--is-ancestor", old, new, timeout=15)
            can_ff = rc == 0
            result = {
                "ok": True,
                "updated": False,
                "from": old,
                "to": new,
                "branch": self._branch(),
                "upstream": upstream,
                "can_fast_forward": can_ff,
            }
            if fetch_only:
                result["fetched"] = True
                return result
            if not can_ff:
                raise ValueError(
                    "branch กับ upstream แยกทางกัน (ไม่ใช่ fast-forward) — ต้องแก้ไขด้วยมือก่อน"
                )
            backup = self.create_backup("update")
            rc, out, err = self._git("merge", "--ff-only", upstream, timeout=60)
            if rc != 0:
                raise ValueError(f"git merge --ff-only ไม่สำเร็จ: {(err or out)[:300]}")
            files = []
            rc, out, _ = self._git("diff", "--name-only", old, new, timeout=15)
            if rc == 0 and out:
                files = out.splitlines()
            system_files = self.system_change_files(files)
            if system_files:
                self._write_install_required(system_files, "update", old, new)
            result.update(
                {
                    "updated": True,
                    "message": "อัปเดตแล้ว",
                    "changed_files": files,
                    "system_change_files": system_files,
                    "backup": backup,
                    "restarted": False,
                    **self._install_status_fields(self.install_requirement()),
                }
            )
            self._record(
                {
                    "ts": time.time(),
                    "time": _iso_now(),
                    "type": "update",
                    "ok": True,
                    "from": old,
                    "to": new,
                    "tag": backup["tag"],
                    "snapshot_dir": backup["snapshot_dir"],
                    "files": files[:50],
                }
            )
            self._log(f"updated {old[:8]} -> {new[:8]} (backup tag {backup['tag']})")
            if restart:
                result["restarted"] = self._schedule_restart()
            return result

    # -- public: rollback ----------------------------------------------
    def rollback(
        self,
        target: str | None = None,
        *,
        restart: bool = False,
        restore_state: bool = True,
    ) -> dict:
        with self._lock:
            if not self._is_git_repo():
                raise ValueError("repo นี้ไม่ได้อยู่ใน git repository")
            dirty = self._dirty()
            if dirty:
                raise ValueError(
                    "มีไฟล์ที่แก้ค้างอยู่ใน repo (" + f"{len(dirty)} ไฟล์" + ") — commit หรือ stash ก่อน rollback"
                )
            hist = self._history()
            snap_dir = None
            target_ref = (target or "").strip()
            if not target_ref:
                for entry in reversed(hist):
                    if entry.get("type") == "update" and entry.get("tag"):
                        target_ref = entry["tag"]
                        snap_dir = entry.get("snapshot_dir")
                        break
                if not target_ref:
                    tags = self._tags(BACKUP_PREFIX, 1)
                    if tags:
                        target_ref = tags[0]["tag"]
            if not target_ref:
                raise ValueError("ไม่พบ backup tag สำหรับ rollback")
            if not (_SAFE_REF_RE.match(target_ref) or _SHA_RE.match(target_ref)) or ".." in target_ref:
                raise ValueError("target ไม่ถูกต้อง")
            if target_ref.startswith("-"):
                raise ValueError("target ไม่ถูกต้อง")
            target_commit = self._commit(target_ref)
            if not target_commit:
                raise ValueError("ไม่พบ commit/tag ที่ระบุ: " + target_ref)
            if snap_dir is None:
                for entry in reversed(hist):
                    if entry.get("tag") == target_ref and entry.get("snapshot_dir"):
                        snap_dir = entry.get("snapshot_dir")
                        break
                if snap_dir is None:
                    cand = os.path.join(self.backup_dir, target_ref)
                    if os.path.isdir(cand):
                        snap_dir = cand
            current = self._commit("HEAD")
            changed_files = []
            rc, out, _ = self._git("diff", "--name-only", current, target_commit, timeout=15)
            if rc == 0 and out:
                changed_files = out.splitlines()
            safety = self.create_backup("rollback")
            rc, out, err = self._git("reset", "--hard", target_commit, timeout=60)
            if rc != 0:
                raise ValueError(f"git reset --hard ไม่สำเร็จ: {(err or out)[:300]}")
            restored_files = []
            if restore_state and snap_dir and os.path.isdir(snap_dir):
                restored_files = self._restore_snapshot(snap_dir)
            system_files = self.system_change_files(changed_files)
            if system_files:
                self._write_install_required(system_files, "rollback", current, target_commit)
            result = {
                "ok": True,
                "rolled_back": True,
                "from": current,
                "to": target_commit,
                "target": target_ref,
                "changed_files": changed_files,
                "system_change_files": system_files,
                "safety_backup": safety,
                "restored_state_files": restored_files,
                "restarted": False,
                **self._install_status_fields(self.install_requirement()),
            }
            self._record(
                {
                    "ts": time.time(),
                    "time": _iso_now(),
                    "type": "rollback",
                    "ok": True,
                    "from": current,
                    "to": target_commit,
                    "target": target_ref,
                    "safety_tag": safety["tag"],
                    "restored_state_files": restored_files,
                }
            )
            self._log(
                f"rolled back {str(current)[:8]} -> {str(target_commit)[:8]} (target {target_ref}, safety tag {safety['tag']})"
            )
            if restart:
                result["restarted"] = self._schedule_restart()
            return result

    # -- public: uninstall (delete AI system from this machine) --------
    def uninstall_plan(self) -> dict:
        script = self.uninstall_script if os.path.isfile(self.uninstall_script) else os.path.join(
            self.repo_dir, "scripts", "uninstall_ai_stack.sh"
        )
        return {
            "ok": True,
            "repo_dir": self.repo_dir,
            "state_dir": self.state_dir,
            "script": script,
            "script_installed": os.path.isfile(self.uninstall_script),
            "requires": {
                "confirm": True,
                "phrase": "DELETE AI",
                "challenge": "POST /api/system/delete-ai/confirm before running",
            },
            "removes": [
                "llama-swap.service (stop + disable + unit + /etc/llama-swap config/registry)",
                "limited sudoers (/etc/sudoers.d/arch-ai-dashboard) + polkit rule",
                "/usr/local/bin/llama-swap, llama-swap-scan, llama-swap-sync, ai-stack-uninstall",
                "llama.cpp build directory",
                "dashboard user service + dashboard state (keys, presets, power DB, logs)",
                "optional: Open WebUI docker container/image, ComfyUI user unit",
            ],
            "keeps": [
                "model files (~/.local/share/arch-local-ai/models, ComfyUI models) unless --purge-models is passed",
                "repository directory unless --purge-repo is passed",
                "ComfyUI files unless --purge-comfyui is passed",
                "Open WebUI docker named volume",
                "the Arch system, SSH, Tailscale and other installed packages",
            ],
            "options": ["--keep-dashboard", "--purge-models", "--purge-comfyui", "--purge-repo"],
            "manual_command": f"sudo bash {shlex_quote(script)} --yes",
        }

    def trigger_uninstall(self, extra_args: list[str] | None = None) -> dict:
        """Run the root uninstall script after a short delay (response first)."""
        extra = [
            a
            for a in (extra_args or [])
            if a in ("--purge-models", "--purge-repo", "--keep-dashboard", "--purge-comfyui")
        ]
        if os.path.isfile(self.uninstall_script) and os.access(self.uninstall_script, os.X_OK):
            cmd = ["sudo", "-n", self.uninstall_script, "--yes", *extra]
        elif os.geteuid() == 0:
            script = os.path.join(self.repo_dir, "scripts", "uninstall_ai_stack.sh")
            if not os.path.isfile(script):
                raise ValueError("ไม่พบสคริปต์ uninstall")
            cmd = ["bash", script, "--yes", *extra]
        else:
            raise ValueError(
                "ยังไม่ได้ติดตั้ง /usr/local/bin/ai-stack-uninstall (sudoers) — "
                f"รันด้วยมือ: sudo bash {shlex_quote(os.path.join(self.repo_dir, 'scripts', 'uninstall_ai_stack.sh'))} --yes"
            )

        def worker():
            time.sleep(1.5)
            rc, out, err = self._run(cmd, timeout=300, cwd=self.repo_dir)
            self._log(
                f"uninstall ran rc={rc} cmd={' '.join(cmd)} out={(out or '')[-500:]} err={(err or '')[-500:]}",
                "INFO" if rc == 0 else "ERROR",
            )
            self._record(
                {
                    "ts": time.time(),
                    "time": _iso_now(),
                    "type": "uninstall",
                    "ok": rc == 0,
                    "rc": rc,
                    "command": " ".join(cmd),
                }
            )

        threading.Thread(target=worker, name="uninstall-ai", daemon=True).start()
        return {"ok": True, "scheduled": True, "delay_seconds": 1.5, "command": " ".join(cmd)}


def shlex_quote(s: str) -> str:
    import shlex

    return shlex.quote(s)


# ---------------------------------------------------------------------------
# 8. image library helpers (metadata only; files stay on disk)
# ---------------------------------------------------------------------------


def library_items(index: list, image_dir: str, *, limit: int = 24, offset: int = 0, q: str = "", model: str = "") -> dict:
    """Return a page of the on-disk gallery (never reads image bytes)."""
    limit = max(1, min(100, int(limit or 24)))
    offset = max(0, int(offset or 0))
    q = (q or "").strip().lower()
    model = (model or "").strip()
    entries = index if isinstance(index, list) else []
    filtered = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        files = []
        for fname in entry.get("files") or []:
            if (
                isinstance(fname, str)
                and fname == os.path.basename(fname)
                and ".." not in fname
                and os.path.isfile(os.path.join(image_dir, fname))
            ):
                files.append(fname)
        if not files:
            continue
        if model and str(entry.get("model") or entry.get("unet") or "") != model:
            continue
        if q:
            hay = " ".join(
                str(entry.get(k) or "") for k in ("prompt", "negative_prompt", "model", "unet", "lora")
            ).lower()
            if q not in hay:
                continue
        filtered.append({**entry, "files": files})
    total = len(filtered)
    page = filtered[offset : offset + limit]
    items = []
    for entry in page:
        files = [
            {"name": f, "url": "/api/images/file/" + f}
            for f in entry["files"]
        ]
        items.append({**entry, "files": files, "urls": [f["url"] for f in files]})
    return {"ok": True, "total": total, "offset": offset, "limit": limit, "count": len(items), "items": items}


def library_stats(index: list, image_dir: str) -> dict:
    entries = index if isinstance(index, list) else []
    files = 0
    total_bytes = 0
    try:
        names = os.listdir(image_dir)
    except OSError:
        names = []
    for name in names:
        p = os.path.join(image_dir, name)
        if os.path.isfile(p):
            files += 1
            try:
                total_bytes += os.path.getsize(p)
            except OSError:
                pass
    return {
        "ok": True,
        "entries": len([e for e in entries if isinstance(e, dict)]),
        "files": files,
        "total_bytes": total_bytes,
        "total_gib": gib(total_bytes),
        "dir": image_dir,
    }


# ---------------------------------------------------------------------------
# 11. MCP access control helpers
# ---------------------------------------------------------------------------

_TAILSCALE_V4 = ipaddress.ip_network("100.64.0.0/10")
_TAILSCALE_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")


def mcp_ip_allowed(ip: str, allow_tailscale: bool = True) -> bool:
    """MCP token access is limited to localhost and (optionally) Tailscale."""
    try:
        addr = ipaddress.ip_address(str(ip or "").strip())
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if addr.is_loopback:
        return True
    if allow_tailscale and (
        (addr.version == 4 and addr in _TAILSCALE_V4)
        or (addr.version == 6 and addr in _TAILSCALE_V6)
    ):
        return True
    return False
