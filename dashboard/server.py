#!/usr/bin/env python3
"""Local AI Dashboard — dependency-free backend.

Serves a small web UI, manages llama-swap (OpenAI-compatible llama.cpp CUDA
router) models, streams OpenAI chat completions, and provides an authenticated
local API gateway with usage metering (tokens, tok/s, TTFT) plus a playground.

No third-party packages are required.
"""
from __future__ import annotations

import atexit
import base64
import concurrent.futures
import fcntl
import glob
import hashlib
import hmac
import io
import json
import math
import os
import pty
import pwd
import re
import secrets
import select
import socket
import shlex
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import threading
import time
import zipfile
from http.cookies import SimpleCookie
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse, urlunparse
from urllib.request import Request, urlopen

import backend_core as core
import crypto_box as cbox

# --------------------------------------------------------------------------
# .env configuration layer
# --------------------------------------------------------------------------
# Everything machine-specific or secret lives in dashboard/.env (never in git).
# Real environment variables always win over the .env file, which keeps the
# systemd unit / one-off `KEY=value python3 server.py` testing easy.
DASHBOARD_DIR = str(Path(__file__).resolve().parent)
PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
ENV_FILE = os.environ.get("DASHBOARD_ENV_FILE") or os.path.join(DASHBOARD_DIR, ".env")


def load_env_file(path: str) -> dict:
    data = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                if key.startswith("export "):
                    key = key[len("export "):].strip()
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                    val = val[1:-1]
                if key:
                    data[key] = val
    except OSError:
        pass
    return data


ENV = load_env_file(ENV_FILE)


def env(name: str, default=None):
    value = os.environ.get(name)
    if value is None or value == "":
        value = ENV.get(name)
    if value is None or value == "":
        return default
    return value


def env_bool(name: str, default: bool = False) -> bool:
    raw = str(env(name, "true" if default else "false")).strip().lower()
    return raw in ("1", "true", "yes", "on")


def env_int(name: str, default: int) -> int:
    try:
        return int(str(env(name, default)).strip())
    except Exception:
        return default


def env_float(name: str, default: float) -> float:
    try:
        return float(str(env(name, default)).strip())
    except Exception:
        return default


HOME = os.path.expanduser(str(env("DASHBOARD_HOME") or "~"))
# Repo checkout that holds install.sh / scripts/. The dashboard lives in
# <repo>/dashboard, so the parent is the installer root unless overridden.
INSTALL_ROOT = os.path.abspath(
    os.path.expanduser(str(env("DASHBOARD_INSTALL_DIR") or env("INSTALL_DIR") or PROJECT_ROOT))
)
LLAMA_SWAP = str(env("LLAMA_SWAP_URL", "http://127.0.0.1:1234")).rstrip("/")
LLAMA_SWAP_BASE = os.path.abspath(
    os.path.expanduser(str(env("LLAMA_SWAP_BASE") or INSTALL_ROOT))
)
LLAMA_SWAP_RUNTIME = str(
    env("LLAMA_SWAP_RUNTIME", os.path.join(LLAMA_SWAP_BASE, "llama.cpp", "llama-server"))
)
LLAMA_SWAP_CONFIG_ROOT = str(env("LLAMA_SWAP_CONFIG", "/etc/llama-swap/config.yaml"))
LLAMA_SWAP_REGISTRY_ROOT = str(env("LLAMA_SWAP_REGISTRY", "/etc/llama-swap/models.json"))
LLAMA_SWAP_CONFIG_STAGE = str(
    env("LLAMA_SWAP_CONFIG_STAGE", os.path.join(LLAMA_SWAP_BASE, "llama-swap-config.yaml"))
)
LLAMA_SWAP_REGISTRY_STAGE = str(
    env("LLAMA_SWAP_REGISTRY_STAGE", os.path.join(LLAMA_SWAP_BASE, "llama-swap-models.json"))
)
LLAMA_SWAP_SCAN_STAGE = str(
    env("LLAMA_SWAP_SCAN", os.path.join(LLAMA_SWAP_BASE, "llama-swap-scan.py"))
)
LLAMA_SWAP_SYNC_ROOT = str(env("LLAMA_SWAP_SYNC", "/usr/local/bin/llama-swap-sync"))
LLAMA_SWAP_FLAGS_SMALL = str(
    env("LLAMA_SWAP_FLAGS_SMALL", "-ngl 99 -fa on -ctk q8_0 -ctv q8_0 -c 16384 --jinja")
)
LLAMA_SWAP_FLAGS_LARGE = str(
    env(
        "LLAMA_SWAP_FLAGS_LARGE",
        "-ngl 99 -fa on -ctk q8_0 -ctv q8_0 -c 12288 --cache-reuse 256 --jinja",
    )
)
OLLAMA = str(env("OLLAMA_URL", "http://127.0.0.1:11434")).rstrip("/")
OPENWEBUI_URL = str(env("OPENWEBUI_URL", "http://127.0.0.1:3000")).rstrip("/")
BIND = str(env("DASHBOARD_BIND", "0.0.0.0"))
PORT = env_int("DASHBOARD_PORT", 3001)
STATIC = os.path.join(DASHBOARD_DIR, "static")
STATE_DIR = str(env("DASHBOARD_STATE", os.path.join(DASHBOARD_DIR, "state")))
KEYS_FILE = os.path.join(STATE_DIR, "api-keys.json")
API_KEY_SECRET_FILE = str(env("DASHBOARD_API_KEY_SECRET_FILE", "")).strip()
USAGE_FILE = os.path.join(STATE_DIR, "usage.jsonl")
MODELS_DIR = os.path.abspath(
    os.path.expanduser(
        str(
            env("MODELS_DIR")
            or env("MODELS_ROOT")
            or (Path.home() / ".local" / "share" / "arch-local-ai" / "models")
        )
    )
)
MODELS_ROOT = MODELS_DIR  # backward-compatible internal alias
COMFY = str(env("COMFYUI_URL", "http://127.0.0.1:8188")).rstrip("/")
COMFY_CHECKPOINTS = str(
    env(
        "COMFYUI_CHECKPOINTS",
        os.path.join(HOME, "model local ai", "ComfyUI", "models", "checkpoints"),
    )
)
IMAGE_DIR = os.path.join(STATE_DIR, "images")
OPENRGB = str(env("OPENRGB_BIN", "/usr/bin/openrgb"))
DOCKER = str(env("DOCKER_BIN", "docker"))
# Optional Strata backend (separate port from llama-swap :1234). Never loads
# models during detection/install; only routes chat when explicitly selected.
STRATA_BIN = os.path.expanduser(
    str(env("STRATA_BIN", os.path.join(HOME, ".local", "bin", "strata")))
)
STRATA_PORT = env_int("STRATA_PORT", 8080)
if not (1 <= STRATA_PORT <= 65535):
    STRATA_PORT = 8080
STRATA_URL = str(
    env("STRATA_URL", f"http://127.0.0.1:{STRATA_PORT}")
).rstrip("/")
STRATA_SUPPORTED_ARCHS = ("qwen4exp", "qwen35moe", "hy_v4_flash", "inkling2")
STRATA_ARCH_SET = frozenset(STRATA_SUPPORTED_ARCHS)
STRATA_START_TIMEOUT = max(0.5, env_float("STRATA_START_TIMEOUT_SEC", 120.0))
STRATA_STOP_TIMEOUT = max(0.5, env_float("STRATA_STOP_TIMEOUT_SEC", 8.0))
STRATA_UNLOAD_TIMEOUT = max(1.0, env_float("STRATA_UNLOAD_TIMEOUT_SEC", 120.0))
STRATA_HEALTH_INTERVAL = max(0.05, env_float("STRATA_HEALTH_INTERVAL_SEC", 0.4))
STRATA_LOG_LINES = max(10, min(500, env_int("STRATA_LOG_LINES", 120)))
STRATA_PORT_SCAN_LIMIT = max(1, min(512, env_int("STRATA_PORT_SCAN_LIMIT", 64)))
STRATA_PROVISION_SCAN_TIMEOUT = max(
    1.0, env_float("STRATA_PROVISION_SCAN_TIMEOUT_SEC", 30.0)
)
STRATA_PROVISION_INSTALL_TIMEOUT = max(
    5.0, env_float("STRATA_PROVISION_INSTALL_TIMEOUT_SEC", 1800.0)
)
STRATA_PROVISION_DISCOVERY_MAX_DEPTH = max(
    0, min(12, env_int("STRATA_PROVISION_DISCOVERY_MAX_DEPTH", 6))
)
STRATA_PROVISION_DISCOVERY_MAX_ENTRIES = max(
    50, min(20000, env_int("STRATA_PROVISION_DISCOVERY_MAX_ENTRIES", 4000))
)
STRATA_CATALOG_TTL = max(1.0, env_float("STRATA_CATALOG_TTL_SEC", 60.0))
STRATA_CATALOG_PROBE_TIMEOUT = max(
    2.0, env_float("STRATA_CATALOG_PROBE_TIMEOUT_SEC", 30.0)
)
STRATA_INSTALL_TIMEOUT = max(
    60.0, env_float("DASHBOARD_STRATA_INSTALL_TIMEOUT_SEC", 21600.0)
)
STRATA_INSTALL_JOBS_KEEP = 12
STRATA_NATIVE_CACHE_TTL = 5.0

# ---- categorized log store (on disk, size + age rotation) -------------------
LOG_DIR = str(env("DASHBOARD_LOG_DIR", os.path.join(DASHBOARD_DIR, "logs")))
LOG_MAX_BYTES = max(64 * 1024, env_int("DASHBOARD_LOG_MAX_BYTES", 5 * 1024 * 1024))
LOG_MAX_AGE_DAYS = max(1.0, env_float("DASHBOARD_LOG_MAX_AGE_DAYS", 14.0))
LOG_BACKUPS = max(1, min(20, env_int("DASHBOARD_LOG_BACKUPS", 5)))
LOG_STORE = core.LogStore(LOG_DIR, LOG_MAX_BYTES, LOG_MAX_AGE_DAYS, LOG_BACKUPS)

# ---- MCP read-only access (separate token, localhost/Tailscale only) -------
# The MCP server (dashboard/mcp_server.py) talks to the normal dashboard HTTP
# API with a dedicated token. Only whitelisted read-only GET endpoints accept
# it; browser session auth still protects everything else and all writes.
MCP_ENABLED = env_bool("DASHBOARD_MCP_ENABLED", True)
MCP_TOKEN = str(env("MCP_TOKEN", "")).strip()
MCP_TOKEN_FILE = str(env("MCP_TOKEN_FILE", os.path.join(STATE_DIR, "mcp-token")))
MCP_ALLOW_TAILSCALE = env_bool("DASHBOARD_MCP_ALLOW_TAILSCALE", True)
MCP_CONFIG_FILE = str(env("MCP_CONFIG_FILE", os.path.join(STATE_DIR, "mcp-config.json")))
_MCP_ENABLED_DEFAULT = MCP_ENABLED
_MCP_ALLOW_TAILSCALE_DEFAULT = MCP_ALLOW_TAILSCALE
MCP_TOOL_NAMES = (
    "get_system_stats",
    "get_power_usage",
    "get_service_status",
    "get_recent_logs",
    "list_models",
)
MCP_READ_PATHS = frozenset(
    {
        "/api/status",
        "/api/models",
        "/api/power/summary",
        "/api/power/samples",
        "/api/health/status",
        "/api/settings/system",
        "/api/logs/stream",
        "/api/logs/categories",
    }
)


def ensure_mcp_token() -> str:
    """Return the MCP token, creating state/mcp-token (0600) if needed."""
    global MCP_TOKEN
    if MCP_TOKEN:
        return MCP_TOKEN
    token = ""
    try:
        with open(MCP_TOKEN_FILE, "r", encoding="utf-8") as f:
            token = f.read().strip()
    except OSError:
        token = ""
    if len(token) < 16:
        token = secrets.token_urlsafe(32)
        parent = os.path.dirname(MCP_TOKEN_FILE)
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd = os.open(MCP_TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(token + "\n")
        try:
            os.chmod(MCP_TOKEN_FILE, 0o600)
        except OSError:
            pass
    MCP_TOKEN = token
    return token


def load_mcp_config() -> dict:
    """Load persisted MCP UI settings (falling back to .env defaults)."""
    global MCP_ENABLED, MCP_ALLOW_TAILSCALE
    MCP_ENABLED = bool(_MCP_ENABLED_DEFAULT)
    MCP_ALLOW_TAILSCALE = bool(_MCP_ALLOW_TAILSCALE_DEFAULT)
    cfg = read_json(MCP_CONFIG_FILE, None)
    if isinstance(cfg, dict):
        if isinstance(cfg.get("enabled"), bool):
            MCP_ENABLED = cfg["enabled"]
        if isinstance(cfg.get("allow_tailscale"), bool):
            MCP_ALLOW_TAILSCALE = cfg["allow_tailscale"]
    return {
        "enabled": bool(MCP_ENABLED),
        "allow_tailscale": bool(MCP_ALLOW_TAILSCALE),
    }


def save_mcp_config(enabled=None, allow_tailscale=None) -> dict:
    """Update and persist MCP runtime settings (0600 JSON state file)."""
    global MCP_ENABLED, MCP_ALLOW_TAILSCALE
    if isinstance(enabled, bool):
        MCP_ENABLED = enabled
    if isinstance(allow_tailscale, bool):
        MCP_ALLOW_TAILSCALE = allow_tailscale
    payload = {
        "enabled": bool(MCP_ENABLED),
        "allow_tailscale": bool(MCP_ALLOW_TAILSCALE),
    }
    write_json(MCP_CONFIG_FILE, payload)
    return payload


def mcp_status_payload() -> dict:
    """Authenticated dashboard payload for the MCP tab (includes token)."""
    token = ensure_mcp_token()
    token_from_env = bool(str(env("MCP_TOKEN", "")).strip())
    masked = (
        f"{token[:6]}…{token[-4:]}" if len(token) > 12 else "•" * max(4, len(token))
    )
    server_script = os.path.join(INSTALL_ROOT, "dashboard", "mcp_server.py")
    dashboard_url = f"http://127.0.0.1:{PORT}"
    client_config = {
        "mcpServers": {
            "arch-ai-dashboard": {
                "command": "python3",
                "args": [server_script],
                "env": {
                    "MCP_DASHBOARD_URL": dashboard_url,
                    "MCP_TOKEN": token,
                },
            }
        }
    }
    return {
        "ok": True,
        "enabled": bool(MCP_ENABLED),
        "allow_tailscale": bool(MCP_ALLOW_TAILSCALE),
        "token": token,
        "token_masked": masked,
        "token_source": "env" if token_from_env else "file",
        "token_file": MCP_TOKEN_FILE,
        "config_file": MCP_CONFIG_FILE,
        "server_script": server_script,
        "dashboard_url": dashboard_url,
        "read_paths": sorted(MCP_READ_PATHS),
        "tools": list(MCP_TOOL_NAMES),
        "client_config": client_config,
        "client_config_json": json.dumps(client_config, ensure_ascii=False, indent=2),
        "checked_at": time.time(),
    }


def mcp_config_update(body):
    """Validate + apply POST /api/mcp/config. Returns (http_status, payload)."""
    if not isinstance(body, dict):
        return 400, {"ok": False, "error": "invalid JSON body"}
    enabled = body.get("enabled", MCP_ENABLED)
    allow_tailscale = body.get("allow_tailscale", MCP_ALLOW_TAILSCALE)
    if not isinstance(enabled, bool):
        return 400, {"ok": False, "error": "enabled must be true or false"}
    if not isinstance(allow_tailscale, bool):
        return 400, {"ok": False, "error": "allow_tailscale must be true or false"}
    save_mcp_config(enabled=enabled, allow_tailscale=allow_tailscale)
    log_event(
        "system",
        f"MCP settings updated: enabled={enabled} allow_tailscale={allow_tailscale}",
    )
    return 200, mcp_status_payload()


def log_event(category: str, message: str, level: str = "INFO") -> None:
    """Best-effort categorized log write; never breaks request handling."""
    try:
        LOG_STORE.log(category, message, level)
    except Exception:
        pass


_API_LOG_SKIP = {
    "/api/status",
    "/api/auth/status",
    "/api/setup/status",
    "/api/hf/jobs",
    "/api/logs",
    "/api/logs/stream",
    "/api/logs/categories",
    "/api/power/summary",
    "/api/power/samples",
    "/api/health/status",
    "/api/components/status",
    "/api/components/install/status",
    "/api/components/updates",
    "/api/components/update-check",
    "/api/components/check-updates",
    "/api/tailscale/status",
    "/api/mcp/status",
    "/api/strata/status",
    "/api/strata/catalog",
    "/api/strata/install/status",
}


def api_log_request(method: str, path: str, status: int | None = None) -> None:
    """Log API requests without drowning the log in successful polling GETs.

    Successful GET requests (status < 400) are intentionally not logged.
    Failed GETs and any non-2xx POST/PUT/DELETE are logged at WARNING/ERROR.
    """
    if not path.startswith("/api/"):
        return
    method = str(method or "").upper()
    code = None
    if status is not None:
        try:
            code = int(status)
        except Exception:
            code = 0
    if method == "GET":
        # Successful polling GETs are intentionally silent; errors always log.
        if code is None or code < 400:
            return
        level = "ERROR" if code >= 500 else "WARNING"
        log_event("api", f"{method} {path} -> {code}", level)
        return
    if code is not None and code >= 400:
        level = "ERROR" if code >= 500 else "WARNING"
        log_event("api", f"{method} {path} -> {code}", level)
        return
    if path in _API_LOG_SKIP:
        return
    log_event("api", f"{method} {path}")


# ---- power usage SQLite store (never kept in RAM) ---------------------------
POWER_DB = str(env("DASHBOARD_POWER_DB", os.path.join(STATE_DIR, "power.db")))
POWER_SAMPLE_SEC = max(2.0, env_float("DASHBOARD_POWER_SAMPLE_SEC", 15.0))
POWER_RETENTION_DAYS = max(7.0, env_float("DASHBOARD_POWER_RETENTION_DAYS", 400.0))
POWER_CPU_IDLE_W = max(0.0, env_float("DASHBOARD_POWER_CPU_IDLE_W", 10.0))
POWER_CPU_MAX_W = max(POWER_CPU_IDLE_W, env_float("DASHBOARD_POWER_CPU_MAX_W", 58.0))
POWER_BASE_W = max(0.0, env_float("DASHBOARD_POWER_BASE_W", 35.0))
POWER_CONFIG_FILE = str(
    env("DASHBOARD_POWER_CONFIG_FILE", os.path.join(STATE_DIR, "power-config.json"))
)
POWER_STORE = core.PowerStore(
    POWER_DB,
    sample_interval=POWER_SAMPLE_SEC,
    retention_days=POWER_RETENTION_DAYS,
    cpu_idle_w=POWER_CPU_IDLE_W,
    cpu_max_w=POWER_CPU_MAX_W,
    base_w=POWER_BASE_W,
)
_power_rapl = core._RaplReader()


def power_config() -> dict:
    """Current electricity cost / PSU efficiency settings."""
    return {
        "base_w": POWER_STORE.base_w,
        "rate_per_kwh": POWER_STORE.rate_per_kwh,
        "currency": POWER_STORE.currency,
        "psu_efficiency": POWER_STORE.psu_efficiency,
    }


def load_power_config() -> dict:
    """Load persisted power settings (power-config.json) if present."""
    data = read_json(POWER_CONFIG_FILE, None)
    if isinstance(data, dict):
        POWER_STORE.configure(
            base_w=data.get("base_w"),
            rate_per_kwh=data.get("rate_per_kwh"),
            currency=data.get("currency"),
            psu_efficiency=data.get("psu_efficiency"),
        )
    return power_config()


def _power_num(value, name: str, lo: float, hi: float) -> float:
    try:
        n = float(value)
    except Exception as exc:
        raise ValueError(f"{name} ต้องเป็นตัวเลข") from exc
    if not math.isfinite(n):
        raise ValueError(f"{name} ต้องเป็นตัวเลข")
    if n < lo or n > hi:
        raise ValueError(f"{name} ต้องอยู่ระหว่าง {lo:g}–{hi:g}")
    return n


def save_power_config(patch: dict) -> dict:
    """Validate, persist and apply power settings."""
    patch = patch if isinstance(patch, dict) else {}
    cur = power_config()
    base_w = cur["base_w"]
    rate = cur["rate_per_kwh"]
    currency = cur["currency"]
    efficiency = cur["psu_efficiency"]
    if "base_w" in patch and patch.get("base_w") not in (None, ""):
        base_w = _power_num(patch.get("base_w"), "Base Power (W)", 0.0, 10_000.0)
    if "rate_per_kwh" in patch and patch.get("rate_per_kwh") not in (None, ""):
        rate = _power_num(patch.get("rate_per_kwh"), "อัตราค่าไฟ/kWh", 0.0, 100_000.0)
    if "currency" in patch and patch.get("currency") not in (None, ""):
        cur_code = str(patch.get("currency")).strip().upper()
        if cur_code not in ("THB", "USD"):
            raise ValueError("currency must be THB or USD")
        currency = cur_code
    if "psu_efficiency" in patch and patch.get("psu_efficiency") not in (None, ""):
        efficiency = _power_num(
            patch.get("psu_efficiency"), "PSU Efficiency (%)", 1.0, 100.0
        )
    POWER_STORE.configure(
        base_w=base_w,
        rate_per_kwh=rate,
        currency=currency,
        psu_efficiency=efficiency,
    )
    cfg = power_config()
    write_json(POWER_CONFIG_FILE, cfg)
    return cfg


def power_collect() -> dict:
    """Read current GPU + CPU power once for the sampler/compute estimate."""
    try:
        gpus = gpu_info()
    except Exception:
        gpus = []
    g = gpus[0] if gpus else {}
    gpu_w = float(g.get("power") or 0.0)
    try:
        cpu = cpu_info()
    except Exception:
        cpu = {}
    cpu_util = float(cpu.get("percent") or 0.0)
    rapl_w = None
    try:
        rapl_w = _power_rapl.read()
    except Exception:
        rapl_w = None
    if rapl_w is not None and rapl_w >= 0:
        cpu_w = min(POWER_CPU_MAX_W * 2.0, rapl_w)
        cpu_source = "rapl"
    else:
        cpu_w = POWER_CPU_IDLE_W + (POWER_CPU_MAX_W - POWER_CPU_IDLE_W) * (
            max(0.0, min(100.0, cpu_util)) / 100.0
        )
        cpu_source = "estimate"
    return {
        "gpu_w": gpu_w,
        "cpu_w": cpu_w,
        "gpu_util": g.get("util"),
        "cpu_util": cpu_util,
        "gpu_mem_used_mb": g.get("mem_used"),
        "gpu_mem_total_mb": g.get("mem_total"),
        "cpu_source": cpu_source,
    }


POWER_SAMPLER = core.PowerSampler(POWER_STORE, power_collect, log_fn=log_event)

# ---- system update / rollback / reset / delete-ai ---------------------------
REPO_DIR = os.path.abspath(
    os.path.expanduser(str(env("DASHBOARD_REPO_DIR") or PROJECT_ROOT))
)
SYSTEM_RESTART_ENABLED = env_bool("DASHBOARD_RESTART_ENABLED", True)
SYSTEM_OPS = core.SystemOps(
    REPO_DIR,
    STATE_DIR,
    backup_dir=os.path.join(STATE_DIR, "backups"),
    log_fn=log_event,
    restart_fn=(lambda: restart_llama_swap()[0] == 200) if SYSTEM_RESTART_ENABLED else None,
)
CHALLENGE_TTL = max(30, min(600, env_int("DASHBOARD_CHALLENGE_TTL_SEC", 120)))
_challenges: dict = {}
_challenge_lock = threading.Lock()


def _prune_challenges(now: float) -> None:
    for k, v in list(_challenges.items()):
        if v.get("expires", 0) <= now or v.get("used"):
            _challenges.pop(k, None)


def issue_challenge(action: str, phrase: str) -> dict:
    """Create a short-lived one-time confirmation challenge (in memory only)."""
    now = time.time()
    token = secrets.token_urlsafe(24)
    with _challenge_lock:
        _prune_challenges(now)
        if len(_challenges) > 32:
            # drop the oldest entries first (bounded RAM, no persistence needed)
            for k in sorted(_challenges, key=lambda x: _challenges[x]["expires"])[:16]:
                _challenges.pop(k, None)
        _challenges[token] = {
            "action": action,
            "phrase": phrase,
            "expires": now + CHALLENGE_TTL,
            "used": False,
        }
    return {
        "ok": True,
        "action": action,
        "challenge": token,
        "challenge_token": token,
        "phrase": phrase,
        "expires_in": CHALLENGE_TTL,
        "requires": {
            "confirm": True,
            "phrase": phrase,
            "challenge": token,
        },
    }


def verify_challenge(action: str, body: dict, phrase: str):
    """Validate confirm+phrase+challenge; return (ok, error_message)."""
    body = body if isinstance(body, dict) else {}
    if body.get("confirm") is not True:
        return False, "ต้องยืนยัน (confirm: true)"
    if str(body.get("phrase") or "") != phrase:
        return False, f"พิมพ์ {phrase} (ตัวพิมพ์ใหญ่ทั้งหมด) เพื่อยืนยัน"
    token = str(
        body.get("challenge") or body.get("challenge_token") or body.get("token") or ""
    ).strip()
    if not token:
        return False, "ต้องขอ challenge token ก่อน (confirm endpoint)"
    now = time.time()
    with _challenge_lock:
        _prune_challenges(now)
        entry = _challenges.get(token)
        if not entry or entry.get("action") != action or entry.get("phrase") != phrase:
            return False, "challenge ไม่ถูกต้องหรือหมดอายุ — ขอ challenge ใหม่"
        if entry.get("expires", 0) <= now:
            _challenges.pop(token, None)
            return False, "challenge หมดอายุ — ขอ challenge ใหม่"
        entry["used"] = True
        _challenges.pop(token, None)
    return True, ""


def _clear_model_configs() -> int:
    """Delete per-model override JSON files inside MODEL_CONFIG_DIR (no symlink escape)."""
    base = os.path.realpath(MODEL_CONFIG_DIR)
    if not os.path.isdir(base):
        return 0
    removed = 0
    for root, dirs, files in os.walk(base, topdown=False, followlinks=False):
        real_root = os.path.realpath(root)
        if not (real_root == base or real_root.startswith(base + os.sep)):
            continue
        for name in files:
            path = os.path.join(root, name)
            try:
                if os.path.islink(path) or os.path.realpath(path).startswith(base + os.sep):
                    os.unlink(path)
                    removed += 1
            except OSError:
                continue
        for name in dirs:
            path = os.path.join(root, name)
            if os.path.islink(path):
                continue
            try:
                os.rmdir(path)
            except OSError:
                pass
    return removed


def reset_ai_defaults() -> dict:
    """Reset AI settings/presets/per-model overrides to defaults (keeps auth/secrets)."""
    backup = None
    try:
        backup = SYSTEM_OPS.create_backup("reset")
    except Exception as e:
        backup = {"skipped": True, "error": str(e)[:200]}
    try:
        if os.path.isfile(PRESETS_FILE):
            os.remove(PRESETS_FILE)
    except OSError:
        pass
    presets = load_presets()
    idle = save_idle_settings(False, 15)
    write_json(BENCH_FILE, [])
    removed_configs = _clear_model_configs()
    try:
        strata_reset = strata_stop_managed(reason="reset-defaults")
    except Exception as e:
        strata_reset = {"ok": False, "error": str(e)[:200]}
    try:
        resync = resync_llama_swap(reason="reset-defaults")
    except Exception as e:
        resync = {"ok": False, "error": str(e)[:200]}
    if not SYSTEM_RESTART_ENABLED:
        restart = {"ok": False, "skipped": True, "reason": "restart disabled"}
    else:
        try:
            rc, payload = restart_llama_swap()
            restart = {
                "ok": bool(payload.get("ok")),
                "ready": bool(payload.get("ready")),
                "method": payload.get("method"),
                "http": rc,
            }
        except Exception as e:
            restart = {"ok": False, "error": str(e)[:200]}
    result = {
        "ok": True,
        "backup": backup,
        "reset": {
            "presets": len(presets),
            "idle": idle,
            "benchmarks": 0,
            "model_configs_removed": removed_configs,
        },
        "resync": resync,
        "restart": restart,
        "strata": strata_reset,
        "kept": [
            "login/2FA (admin.json, totp.json, session secret)",
            "API keys and gateway settings",
            "power history, logs, image library",
            "models, .env and repository files",
        ],
    }
    log_event(
        "system",
        f"reset AI defaults: presets={len(presets)} idle=off "
        f"model_configs_removed={removed_configs} restart_ok={restart.get('ok')}",
    )
    return result

# ---- new feature state files -------------------------------------------------
PRESETS_FILE = os.path.join(STATE_DIR, "presets.json")
IDLE_FILE = os.path.join(STATE_DIR, "idle.json")
BENCH_FILE = os.path.join(STATE_DIR, "benchmarks.json")
HF_JOBS_FILE = os.path.join(STATE_DIR, "hf-jobs.json")
MODEL_ROOTS = [
    p for p in (str(x).strip() for x in str(env("MODEL_ROOTS", "")).split(",")) if p
] or [MODELS_ROOT]
HF_API = "https://huggingface.co/api"
HF_HOST = "https://huggingface.co"
HF_UA = "arch-ai-dashboard/2.0 (+local headless control panel)"

# ---- single-admin auth -------------------------------------------------------
SESSION_SECRET_FILE = os.path.join(STATE_DIR, "session-secret")
TOTP_FILE = os.path.join(STATE_DIR, "totp.json")
ADMIN_FILE = os.path.join(STATE_DIR, "admin.json")
_totp_lock = threading.RLock()
AUTH_COOKIE = "lmsd_session"
DASHBOARD_PASSWORD = ""  # kept for compatibility; the PBKDF2 hash is authoritative
ADMIN_PW_HASH = ""
ADMIN_USERNAME = str(env("DASHBOARD_USERNAME", "admin"))
FIRST_RUN = False
SETUP_PENDING = False
SESSION_SECRET = ""
SESSION_DAYS = env_int("DASHBOARD_SESSION_DAYS", 30)
SESSION_HOURS = env_int("DASHBOARD_SESSION_HOURS", 12)
# Cookie policy: false (default, plain HTTP over LAN/Tailscale) | true | auto
COOKIE_SECURE = str(env("COOKIE_SECURE", "false")).strip().lower()
PBKDF2_ITERATIONS = max(100_000, env_int("PBKDF2_ITERATIONS", 210_000))
LOGIN_MAX_FAILS = max(3, env_int("LOGIN_MAX_FAILS", 6))
LOGIN_WINDOW = max(60, env_int("LOGIN_WINDOW", 300))
LOGIN_BLOCK = max(30, env_int("LOGIN_BLOCK", 300))
TOTP_MAX_FAILS = max(3, env_int("TOTP_MAX_FAILS", 5))
TOTP_WINDOW = max(60, env_int("TOTP_WINDOW", 300))
TOTP_BLOCK = max(60, env_int("TOTP_BLOCK", 900))
TOTP_ISSUER = str(env("TOTP_ISSUER", "Arch Local AI Dashboard"))
SETUP_REQUIRE_2FA = env_bool("SETUP_REQUIRE_2FA", False)
_login_guard = threading.Lock()
_login_state: dict = {}
_totp_guard = threading.Lock()
_totp_state: dict = {}

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
USAGE_MAX_BYTES = 12 * 1024 * 1024

_lock = threading.Lock()
_state_lock = threading.Lock()
_usage_lock = threading.Lock()
_last_cpu: tuple[int, int] | None = None
_status_cache: dict = {"t": 0.0, "data": None}
_status_gen = 0

_gateway_state: dict = {
    "api_enabled": True,
    "require_key": True,
    "keys": [],
}


def invalidate_status_cache() -> None:
    """Drop the short status cache after load/unload/config mutations."""
    global _status_gen
    with _lock:
        _status_gen += 1
        _status_cache["t"] = 0.0
        _status_cache["data"] = None


# --------------------------------------------------------------------------
# small file helpers
# --------------------------------------------------------------------------
def read_json(path: str, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path: str, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def write_private(path: str, text: str):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# llama-swap adapter (OpenAI-compatible llama.cpp CUDA router on port 1234)
# --------------------------------------------------------------------------
def llama_swap_config_path() -> str:
    if os.path.isfile(LLAMA_SWAP_CONFIG_ROOT):
        return LLAMA_SWAP_CONFIG_ROOT
    return LLAMA_SWAP_CONFIG_STAGE


def llama_swap_registry_path() -> str:
    if os.path.isfile(LLAMA_SWAP_REGISTRY_ROOT):
        return LLAMA_SWAP_REGISTRY_ROOT
    return LLAMA_SWAP_REGISTRY_STAGE


_registry_cache: dict = {"t": 0.0, "path": None, "data": None}
_registry_lock = threading.Lock()


def load_registry(force: bool = False) -> dict:
    """Load llama-swap-scan.py's generated registry (model metadata + paths)."""
    path = llama_swap_registry_path()
    now = time.time()
    if not force:
        with _registry_lock:
            if (
                _registry_cache["data"] is not None
                and _registry_cache["path"] == path
                and now - _registry_cache["t"] < 5.0
            ):
                return _registry_cache["data"]
    data = read_json(path, None)
    if not isinstance(data, dict):
        data = {"models": [], "skipped": []}
    models = [
        m
        for m in (data.get("models") or [])
        if isinstance(m, dict) and m.get("id")
    ]
    index = {str(m["id"]): m for m in models}
    out = {
        **data,
        "models": models,
        "index": index,
        "config_path": llama_swap_config_path(),
        "registry_path": path,
    }
    with _registry_lock:
        _registry_cache.update({"t": now, "path": path, "data": out})
    return out


def registry_model(model_id: str):
    model_id = str(model_id or "").strip()
    if not model_id:
        return None
    return load_registry()["index"].get(model_id)


def _strata_file_slugify(text: str) -> str:
    text = str(text or "").strip().lower()
    text = re.sub(r"\s+", "-", text)
    text = re.sub(r"[^a-z0-9._-]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-._")
    text = text.strip("-")
    return text or "model"


def _strata_file_pretty_name(text: str) -> str:
    return str(text or "").replace("_", " ").strip() or "Model"


def _scan_strata_files_disk(roots=None) -> list[dict]:
    """Discover .strata files under MODEL_ROOTS even when the registry is stale."""
    root_list = list(roots) if roots is not None else list(MODEL_ROOTS)
    found: list[tuple[str, str, str, os.stat_result, str, str]] = []
    seen_real: set[str] = set()
    for raw_root in root_list:
        if not isinstance(raw_root, str) or not raw_root.strip():
            continue
        root = os.path.abspath(os.path.expanduser(raw_root.strip()))
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            for filename in sorted(filenames):
                if not filename.lower().endswith(".strata"):
                    continue
                link_path = os.path.join(dirpath, filename)
                if os.path.islink(link_path) and not os.path.exists(link_path):
                    continue
                real = os.path.realpath(link_path)
                if not os.path.isfile(real) or real in seen_real:
                    continue
                seen_real.add(real)
                try:
                    st = os.stat(real)
                except OSError:
                    continue
                rel = os.path.relpath(link_path, root).replace("\\", "/")
                found.append((link_path, real, st, filename, rel))
    found.sort(key=lambda x: x[4].lower())
    out = []
    used: dict[str, int] = {}
    for link_path, real, st, filename, rel in found:
        parts = rel.split("/")
        publisher = parts[0] if len(parts) > 1 else "local"
        if parts and parts[0].lower() == "url":
            publisher = "url"
        if parts and parts[0].lower() == "local":
            publisher = "local"
        stem_rel = os.path.splitext(rel)[0]
        base = "stratafile-" + _strata_file_slugify(stem_rel.replace("/", "-"))
        count = used.get(base, 0) + 1
        used[base] = count
        mid = base if count == 1 else f"{base}-{count}"
        out.append(
            {
                "id": mid,
                "key": mid,
                "display_name": _strata_file_pretty_name(os.path.splitext(filename)[0]),
                "type": "strata-file",
                "publisher": publisher or "local",
                "path": real,
                "link_path": link_path,
                "rel_path": rel,
                "filename": filename,
                "size_bytes": int(st.st_size),
                "is_symlink": os.path.islink(link_path),
                "loadable": False,
            }
        )
    return out


def _strata_file_link_marker(cfg) -> dict | None:
    """Return the prepared-.strata link marker stored in a model config."""
    if not isinstance(cfg, dict):
        return None
    link = cfg.get("strata_file")
    if not isinstance(link, dict):
        return None
    path = link.get("path")
    if not isinstance(path, str) or not path.strip():
        return None
    return link


def _strata_file_link_for_model_key(model_key: str) -> dict | None:
    """Read a model config's strata-file marker without native coercion."""
    model_key = str(model_key or "").strip()
    if not model_key:
        return None
    try:
        cfg_path = model_config_path(model_key)
    except Exception:
        return None
    cfg = read_json(cfg_path, None)
    return _strata_file_link_marker(cfg)


def _strata_file_links_by_real() -> dict[str, dict]:
    """Map .strata real paths to their prepared llama-swap model configs."""
    out: dict[str, dict] = {}
    cfg_dir = MODEL_CONFIG_DIR
    try:
        names = sorted(os.listdir(cfg_dir))
    except OSError:
        return out
    for name in names:
        if not name.endswith(".json"):
            continue
        model_key = name[:-5]
        if not model_key or not re.fullmatch(r"[A-Za-z0-9._@\-]+", model_key):
            continue
        cfg = read_json(os.path.join(cfg_dir, name), None)
        if not isinstance(cfg, dict):
            continue
        link = _strata_file_link_marker(cfg)
        if not link:
            continue
        source = str(link.get("path") or "").strip()
        if not source:
            continue
        real_key = os.path.normcase(os.path.realpath(source))
        if not real_key:
            continue
        recipe = None
        if "strata_provision" in cfg:
            try:
                recipe, err = _strata_recipe_from_cfg(cfg)
                if err:
                    recipe = None
            except Exception:
                recipe = None
        out[real_key] = {
            "model_key": model_key,
            "link": link,
            "recipe": recipe,
            "source_path": source,
            "config_path": os.path.join(cfg_dir, name),
        }
    return out


def _strata_run_config_candidates_for_link(link: dict, recipe: dict | None = None) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()

    def add(raw) -> None:
        if not isinstance(raw, str) or not raw.strip():
            return
        path = _strata_expand_path(raw.strip())
        if not path or not os.path.isabs(path):
            return
        norm = os.path.normpath(path)
        key = os.path.normcase(norm)
        if key in seen:
            return
        seen.add(key)
        candidates.append(norm)

    if isinstance(link, dict):
        add(link.get("run_config_path"))
        add(link.get("run_config"))
    names: list[str] = []
    if isinstance(link, dict):
        raw_name = link.get("run_config")
        if isinstance(raw_name, str) and raw_name.strip():
            names.append(os.path.basename(raw_name.strip()))
    if isinstance(recipe, dict):
        raw_name = recipe.get("run_config")
        if isinstance(raw_name, str) and raw_name.strip():
            names.append(os.path.basename(raw_name.strip()))
    names = [n for n in names if _strata_provision_run_config_name_ok(n)]
    dirs = _strata_provision_install_dirs()
    for name in names:
        for directory in dirs:
            add(os.path.join(directory, name))
    return candidates


def _strata_resolve_link_run_config(link: dict, recipe: dict | None = None) -> str | None:
    for path in _strata_run_config_candidates_for_link(link, recipe):
        cfg, err = _strata_validate_run_config(path)
        if cfg is not None and err is None:
            return path
    return None


def _strata_backend_installed() -> bool:
    try:
        if strata_binary():
            return True
    except Exception:
        pass
    try:
        comp = components_status(False)["components"].get("strata", {})
        return bool(comp.get("installed"))
    except Exception:
        return False


def _merged_strata_files(reg: dict | None = None) -> list[dict]:
    """Merge registry .strata metadata with a live disk scan under MODEL_ROOTS."""
    if reg is None:
        reg = load_registry()
    disk = _scan_strata_files_disk()
    disk_by_real: dict[str, dict] = {}
    for item in disk:
        key = os.path.normcase(os.path.realpath(str(item.get("path") or "")))
        if key:
            disk_by_real[key] = item
    out: list[dict] = []
    seen: set[str] = set()
    for raw in (reg or {}).get("strata_files") or []:
        if not isinstance(raw, dict):
            continue
        raw_path = raw.get("path") or raw.get("link_path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        real = os.path.realpath(raw_path)
        if not os.path.isfile(real) or not real.lower().endswith(".strata"):
            continue
        key = os.path.normcase(real)
        if key in seen:
            continue
        disk_item = disk_by_real.get(key)
        if disk_item is not None:
            entry = dict(disk_item)
        else:
            try:
                st = os.stat(real)
            except OSError:
                continue
            link_path = raw.get("link_path") if isinstance(raw.get("link_path"), str) else raw_path
            filename = os.path.basename(real)
            rel = raw.get("rel_path")
            if not isinstance(rel, str) or not rel.strip():
                rel = filename
            entry = {
                "id": raw.get("id") or raw.get("key") or "stratafile-" + _strata_file_slugify(os.path.splitext(rel)[0].replace("/", "-")),
                "key": raw.get("key") or raw.get("id") or "stratafile-" + _strata_file_slugify(os.path.splitext(rel)[0].replace("/", "-")),
                "display_name": _strata_file_pretty_name(os.path.splitext(filename)[0]),
                "type": "strata-file",
                "publisher": raw.get("publisher") or "local",
                "path": real,
                "link_path": link_path,
                "rel_path": rel,
                "filename": raw.get("filename") or filename,
                "size_bytes": int(raw.get("size_bytes") or st.st_size),
                "is_symlink": os.path.islink(link_path),
                "loadable": False,
            }
        for field in ("id", "key", "display_name", "publisher"):
            val = raw.get(field)
            if val not in (None, ""):
                entry[field] = val
        entry["loadable"] = False
        seen.add(key)
        out.append(entry)
    for item in disk:
        key = os.path.normcase(os.path.realpath(str(item.get("path") or "")))
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
    if out:
        links = _strata_file_links_by_real()
        installed = _strata_backend_installed()
        raw_index = (reg or {}).get("index")
        if isinstance(raw_index, dict):
            reg_index = raw_index
        else:
            reg_index = {
                str(m.get("id")): m
                for m in ((reg or {}).get("models") or [])
                if isinstance(m, dict) and m.get("id")
            }
        for entry in out:
            real_key = os.path.normcase(os.path.realpath(str(entry.get("path") or "")))
            link_row = links.get(real_key)
            prepared = False
            run_config = None
            model_key = None
            if link_row:
                model_key = link_row.get("model_key")
                run_config = _strata_resolve_link_run_config(
                    link_row.get("link") or {}, link_row.get("recipe")
                )
                prepared = bool(model_key and run_config)
                if not prepared:
                    model_key = model_key or None
            registered = bool(model_key and model_key in reg_index)
            ready = bool(prepared and installed and registered)
            entry["strata_installed"] = bool(installed)
            entry["prepared"] = bool(prepared)
            entry["ready"] = ready
            entry["llama_swap_registered"] = registered
            entry["model_key"] = model_key
            entry["linked_model"] = model_key
            entry["run_config"] = run_config
            entry["run_config_name"] = os.path.basename(run_config) if run_config else None
            entry["loadable"] = bool(ready)
            try:
                job = _strata_prepare_latest_job_for_file(
                    entry.get("key") or entry.get("id"), entry.get("path")
                )
            except Exception:
                job = None
            if job:
                entry["prepare_job"] = job
                entry["prepare_active"] = job.get("status") in _STRATA_PREPARE_ACTIVE_STATUSES
            else:
                entry["prepare_job"] = None
                entry["prepare_active"] = False
    out.sort(key=lambda x: str(x.get("rel_path") or x.get("filename") or "").lower())
    return out


def llama_api(method: str, path: str, payload=None, timeout: float = 10.0):
    return http_json(method, LLAMA_SWAP + path, payload, timeout)


def llama_running(timeout: float = 5.0):
    code, data = llama_api("GET", "/running", timeout=timeout)
    if code != 200:
        return code, [], data
    items = data.get("running") if isinstance(data, dict) else data
    if not isinstance(items, list):
        items = []
    return code, items, data


def llama_version() -> dict:
    code, data = llama_api("GET", "/api/version", timeout=2)
    if code == 200 and isinstance(data, dict):
        return data
    return {}


def llama_swap_ready(timeout: float = 15.0) -> bool:
    deadline = time.time() + max(1.0, timeout)
    while time.time() < deadline:
        code, _data = llama_api("GET", "/api/version", timeout=2)
        if code == 200:
            return True
        time.sleep(0.5)
    return False


def fetch_text(url: str, timeout: float = 5.0):
    try:
        req = Request(url, headers={"Accept": "text/plain, */*"}, method="GET")
        with urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:
            raw = str(e)
        return e.code, raw
    except (URLError, TimeoutError, OSError) as e:
        return 0, str(e)


def _load_override_files_have_fields() -> bool:
    """True when any per-model config stores non-empty load or aux overrides."""
    overrides_dir = os.path.join(STATE_DIR, "model-configs")
    try:
        names = os.listdir(overrides_dir)
    except Exception:
        return False
    for name in names:
        if not name.endswith(".json"):
            continue
        try:
            data = read_json(os.path.join(overrides_dir, name), {}) or {}
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        aux = data.get("aux")
        if isinstance(aux, dict) and any(
            kind in aux and aux.get(kind) is not None
            for kind in ("ple", "mtp", "draft", "vision")
        ):
            return True
        load = data.get("load")
        fields = load.get("fields") if isinstance(load, dict) else load
        if isinstance(fields, dict) and any(
            v not in (None, "", [], {})
            for k, v in fields.items()
            if not str(k).startswith("_")
        ):
            return True
    return False


def _system_sync_supports_overrides() -> bool:
    """Check that installed root helper copies understand per-model overrides."""
    markers = (
        ("/usr/local/bin/llama-swap-sync", "OVERRIDES_DIR"),
        ("/usr/local/bin/llama-swap-sync", "strata-lib-path"),
        ("/usr/local/bin/llama-swap-scan", "read_load_overrides"),
        ("/usr/local/bin/llama-swap-scan", "read_aux_config"),
        ("/usr/local/bin/llama-swap-scan", "DRAFT_PREFIXES"),
        ("/usr/local/bin/llama-swap-scan", "dflash-"),
        ("/usr/local/bin/llama-swap-scan", "mtp_builtin"),
        ("/usr/local/bin/llama-swap-scan", "scan_strata_prepared"),
    )
    for path, marker in markers:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                if marker not in f.read():
                    return False
        except Exception:
            return False
    return True


def resync_llama_swap(reason: str = "") -> dict:
    """Rescan GGUFs + refresh llama-swap config, keeping disk files untouched."""
    started = time.time()
    sudo_err = None
    if (
        _load_override_files_have_fields()
        and os.path.isfile(LLAMA_SWAP_SYNC_ROOT)
        and os.access(LLAMA_SWAP_SYNC_ROOT, os.X_OK)
        and not _system_sync_supports_overrides()
    ):
        return {
            "ok": False,
            "method": "system",
            "reason": reason,
            "error": (
                "ตัวช่วยระบบ llama-swap-sync/scan ยังเป็นเวอร์ชันเก่าที่ยังไม่รองรับ "
                "per-model overrides และ .strata ผ่าน llama-swap — กรุณารัน: "
                f"sudo bash {os.path.join(LLAMA_SWAP_BASE, 'install-llama-swap-root.sh')}"
            ),
        }
    if os.path.isfile(LLAMA_SWAP_SYNC_ROOT) and os.access(
        LLAMA_SWAP_SYNC_ROOT, os.X_OK
    ):
        try:
            p = subprocess.run(
                ["sudo", "-n", LLAMA_SWAP_SYNC_ROOT],
                capture_output=True,
                text=True,
                timeout=120,
                env={**os.environ, "HOME": HOME},
                stdin=subprocess.DEVNULL,
            )
            if p.returncode == 0:
                load_registry(force=True)
                return {
                    "ok": True,
                    "method": "system",
                    "reason": reason,
                    "elapsed_seconds": round(time.time() - started, 3),
                    "output": ANSI.sub(
                        "", (p.stdout or "") + (p.stderr or "")
                    ).strip()[-800:],
                }
            sudo_err = ANSI.sub(
                "", (p.stdout or "") + (p.stderr or "")
            ).strip()[-400:]
        except Exception as e:
            sudo_err = str(e)
    # Fallback used before the root installer is run: user staging config.
    if os.path.isfile(LLAMA_SWAP_CONFIG_ROOT) or os.path.isfile(
        LLAMA_SWAP_REGISTRY_ROOT
    ):
        # Root config exists and wins over the staging files, so a staging
        # scan would look successful while the new model never appears.
        return {
            "ok": False,
            "method": "system",
            "reason": reason,
            "error": "llama-swap-sync ระดับระบบล้มเหลว — โมเดลใหม่อาจยังไม่ปรากฏใน Models",
            "sudo_error": sudo_err,
        }
    scanner = LLAMA_SWAP_SCAN_STAGE
    if not os.path.isfile(scanner):
        return {
            "ok": False,
            "method": "user-scan",
            "reason": reason,
            "error": "ไม่พบตัวสแกนโมเดล",
            "sudo_error": sudo_err,
        }
    try:
        scan_args = [
            scanner,
            "--models-root",
            MODELS_ROOT,
            "--runtime",
            LLAMA_SWAP_RUNTIME,
            "--overrides-dir",
            os.path.join(STATE_DIR, "model-configs"),
            "--config",
            LLAMA_SWAP_CONFIG_STAGE,
            "--registry",
            LLAMA_SWAP_REGISTRY_STAGE,
        ]
        try:
            strata_bin = strata_binary()
        except Exception:
            strata_bin = ""
        if strata_bin:
            scan_args.extend(["--strata-bin", strata_bin])
        allowed_hosts = str(env("LLAMA_SWAP_STRATA_ALLOWED_HOSTS") or "").strip()
        if allowed_hosts:
            scan_args.extend(["--strata-allowed-hosts", allowed_hosts])
        p = subprocess.run(
            scan_args,
            capture_output=True,
            text=True,
            timeout=120,
            env={**os.environ, "HOME": HOME},
            stdin=subprocess.DEVNULL,
        )
        ok = p.returncode == 0
        load_registry(force=True)
        return {
            "ok": ok,
            "method": "user-scan",
            "reason": reason,
            "elapsed_seconds": round(time.time() - started, 3),
            "sudo_error": sudo_err,
            "output": ANSI.sub(
                "", (p.stdout or "") + (p.stderr or "")
            ).strip()[-800:],
            **({"error": "model scan failed"} if not ok else {}),
        }
    except Exception as e:
        return {
            "ok": False,
            "method": "user-scan",
            "reason": reason,
            "error": str(e),
            "sudo_error": sudo_err,
        }


def _resync_after_download() -> None:
    """Rescan after a GGUF download and log failures instead of hiding them."""
    try:
        res = resync_llama_swap(reason="download")
        if not res.get("ok"):
            log_event(
                "model",
                f"post-download resync failed: {res.get('error') or res.get('sudo_error') or 'unknown'}"[:400],
                "ERROR",
            )
    except Exception as e:
        log_event("model", f"post-download resync failed: {str(e)[:300]}", "ERROR")


def llama_swap_info() -> dict:
    reg = load_registry()
    sync_helper = (
        LLAMA_SWAP_SYNC_ROOT
        if os.path.isfile(LLAMA_SWAP_SYNC_ROOT)
        else os.path.join(LLAMA_SWAP_BASE, "llama-swap-sync.sh")
    )
    return {
        "backend": "llama-swap",
        "url": LLAMA_SWAP,
        "config_path": llama_swap_config_path(),
        "registry_path": reg.get("registry_path") or llama_swap_registry_path(),
        "runtime": LLAMA_SWAP_RUNTIME,
        "sync_helper": sync_helper,
        "models_count": len(reg.get("models") or []),
        "watch_config": True,
        "version": llama_version(),
        "flags": {
            "small_le_14b": LLAMA_SWAP_FLAGS_SMALL,
            "large_gt_14b": LLAMA_SWAP_FLAGS_LARGE,
        },
    }


def _read_model_aux_config_safe(model: str) -> dict:
    try:
        cfg, _path = read_model_config(model)
        aux = cfg.get("aux") if isinstance(cfg, dict) else None
        return aux if isinstance(aux, dict) else {}
    except Exception:
        return {}


def list_llama_models() -> dict:
    """Merge /v1/models + /running + registry into dashboard model cards."""
    reg = load_registry()
    code, data = llama_api("GET", "/v1/models", timeout=10)
    server_ok = code == 200
    api_models = data.get("data") if isinstance(data, dict) else []
    if not isinstance(api_models, list):
        api_models = []
    rcode, running, _rraw = llama_running(timeout=5)
    # Match running instances by id, file path, cmd --alias/-m, case-insensitively
    # so a loaded model is never hidden by an id mismatch (or an alias).
    alias_ids = {}

    def _base_name(v):
        return str(v or "").strip().replace("\\", "/").rsplit("/", 1)[-1]

    def _add_alias(v, mid):
        if not isinstance(v, str) or not v.strip():
            return
        s = v.strip()
        base = _base_name(s)
        for cand in (s, s.lower(), base, base.lower()):
            if cand:
                alias_ids.setdefault(cand, mid)

    for mid, reg_m in reg["index"].items():
        _add_alias(mid, mid)
        for field in ("id", "path", "link_path", "rel_path"):
            _add_alias(reg_m.get(field), mid)
    for am in api_models:
        if isinstance(am, dict) and am.get("id"):
            _add_alias(str(am["id"]), str(am["id"]))

    running_by_id = {}
    for r in running:
        if not isinstance(r, dict):
            continue
        raw_id = str(r.get("model") or r.get("id") or r.get("name") or "").strip()
        cmd = str(r.get("cmd") or "")
        cands = [raw_id]
        for m in re.finditer(r"--alias\s+(\"[^\"]+\"|'[^']+'|\S+)", cmd):
            cands.append(m.group(1).strip("\"'"))
        for m in re.finditer(r"(?:^|\s)-m\s+(\"[^\"]+\"|'[^']+'|\S+)", cmd):
            cands.append(m.group(1).strip("\"'"))
        matched = None
        for cand in cands:
            if not cand:
                continue
            base = _base_name(cand)
            for key in (cand, cand.lower(), base, base.lower()):
                if key in alias_ids:
                    matched = alias_ids[key]
                    break
            if matched:
                break
        mid = str(matched or raw_id or "")
        if mid:
            running_by_id.setdefault(mid, []).append(r)

    status_by_id = {}
    for am in api_models:
        if isinstance(am, dict) and am.get("id"):
            raw = str(am["id"])
            canon = alias_ids.get(raw) or alias_ids.get(raw.lower()) or raw
            status_by_id[canon] = am.get("status") or {}
    merged = []
    seen = set()

    def _llama_instances(mid, ctx, flags, runs, status, fallback_status):
        out = []
        status_val = (
            str(status.get("value") or "").lower() if isinstance(status, dict) else ""
        )
        for run in runs:
            proxy = run.get("proxy")
            port = None
            if proxy:
                try:
                    port = urlparse(str(proxy)).port
                except Exception:
                    port = None
            out.append(
                {
                    "id": mid,
                    "config": {
                        "context_length": ctx,
                        "parallel": 1,
                        "flash_attention": True,
                        "flags": flags,
                        "state": run.get("state") or status_val or "ready",
                        "proxy": proxy,
                        "port": port,
                        "ttl": run.get("ttl"),
                        "cmd": run.get("cmd"),
                    },
                }
            )
        if not out:
            out.append(
                {
                    "id": mid,
                    "config": {
                        "context_length": ctx,
                        "parallel": 1,
                        "flash_attention": True,
                        "flags": flags,
                        "state": fallback_status,
                        "proxy": None,
                        "port": None,
                        "ttl": None,
                        "cmd": None,
                    },
                }
            )
        return out

    for mid, reg_m in reg["index"].items():
        seen.add(mid)
        runs = running_by_id.get(mid) or []
        status = status_by_id.get(mid, {})
        status_val = (
            str(status.get("value") or "").lower() if isinstance(status, dict) else ""
        )
        llama_loaded = bool(runs) or status_val in (
            "loaded",
            "loading",
            "starting",
            "ready",
        )
        ctx = reg_m.get("context_length") or reg_m.get("max_context_length")
        quant = reg_m.get("quantization") or {
            "name": reg_m.get("quant") or "GGUF",
            "level": reg_m.get("quant") or "GGUF",
        }
        try:
            cfg_m, _cfg_m_path = read_model_config(mid)
        except Exception:
            cfg_m = None
        backend_meta = model_backend_info(
            mid, cfg_m, reg_m, include_plan=False
        )
        strata_loaded = bool(backend_meta.get("strata_running"))
        loaded = bool(llama_loaded or strata_loaded)
        loaded_instances = []
        if llama_loaded:
            loaded_instances.extend(
                _llama_instances(
                    mid,
                    ctx,
                    reg_m.get("flags"),
                    runs,
                    status,
                    status_val or "loaded",
                )
            )
        if strata_loaded:
            s_ctx = backend_meta.get("strata_context_length") or ctx
            loaded_instances.append(
                {
                    "id": mid,
                    "config": {
                        "context_length": s_ctx,
                        "parallel": 1,
                        "flash_attention": True,
                        "flags": "strata",
                        "state": backend_meta.get("strata_state") or "running",
                        "proxy": backend_meta.get("strata_url"),
                        "ttl": None,
                        "cmd": backend_meta.get("strata_command"),
                        "backend": "strata",
                        "strata": True,
                        "managed": bool(backend_meta.get("strata_managed")),
                        "external": bool(backend_meta.get("strata_external")),
                        "pid": backend_meta.get("strata_pid"),
                        "port": backend_meta.get("strata_effective_port"),
                        "url": backend_meta.get("strata_url"),
                        "resources": backend_meta.get("strata_resources"),
                    },
                }
            )
        merged.append(
            {
                "key": mid,
                "id": mid,
                "display_name": reg_m.get("display_name") or mid,
                "type": "llm",
                "publisher": reg_m.get("publisher") or "local",
                "quantization": quant,
                "quant": reg_m.get("quant"),
                "params_string": reg_m.get("params_string") or "?",
                "params_b": reg_m.get("params_b"),
                "size_bytes": reg_m.get("size_bytes"),
                "max_context_length": reg_m.get("max_context_length") or ctx,
                "context_length": ctx,
                "default_context_length": reg_m.get("default_context_length") or ctx,
                "size_class": reg_m.get("size_class"),
                "flags": reg_m.get("flags"),
                "default_flags": reg_m.get("default_flags") or reg_m.get("flags"),
                "default_load": load_defaults_for_model(mid, reg_m),
                "load_overrides": reg_m.get("load_overrides")
                if isinstance(reg_m.get("load_overrides"), dict)
                else {},
                "load_customized": bool(reg_m.get("load_customized")),
                "architecture": reg_m.get("architecture"),
                "backend": backend_meta["backend"],
                "strata_port": backend_meta["strata_port"],
                "strata_supported": backend_meta["strata_supported"],
                "strata_installed": backend_meta["strata_installed"],
                "strata_running": backend_meta["strata_running"],
                "strata_available": backend_meta["strata_available"],
                "strata_url": backend_meta["strata_url"],
                "strata_state": backend_meta.get("strata_state"),
                "strata_pid": backend_meta.get("strata_pid"),
                "strata_effective_port": backend_meta.get("strata_effective_port"),
                "strata_managed": bool(backend_meta.get("strata_managed")),
                "strata_external": bool(backend_meta.get("strata_external")),
                "strata_fallback_port": backend_meta.get("strata_fallback_port"),
                "strata_error": backend_meta.get("strata_error"),
                "strata_context_length": backend_meta.get("strata_context_length"),
                "strata_command": backend_meta.get("strata_command"),
                "strata_resources": backend_meta.get("strata_resources"),
                "path": reg_m.get("path"),
                "link_path": reg_m.get("link_path"),
                "rel_path": reg_m.get("rel_path"),
                "is_symlink": bool(reg_m.get("is_symlink")),
                "family_key": reg_m.get("family_key"),
                "sharded": bool(reg_m.get("sharded")),
                "shard_count": int(reg_m.get("shard_count") or 1),
                "shard_parts": reg_m.get("shard_parts") or [],
                "shard_missing": reg_m.get("shard_missing") or [],
                "shard_complete": bool(reg_m.get("shard_complete", True)),
                "auxiliary": reg_m.get("auxiliary")
                if isinstance(reg_m.get("auxiliary"), dict)
                else {"ple": [], "mtp": [], "draft": [], "vision": []},
                "aux_selected": reg_m.get("aux_selected")
                if isinstance(reg_m.get("aux_selected"), dict)
                else {},
                "aux_supported": reg_m.get("aux_supported")
                if isinstance(reg_m.get("aux_supported"), dict)
                else {},
                "aux_flags_applied": reg_m.get("aux_flags_applied")
                if isinstance(reg_m.get("aux_flags_applied"), dict)
                else {},
                "aux_config": (
                    _read_model_aux_config_safe(mid)
                ),
                "aux_overhead_gib": reg_m.get("aux_overhead_gib"),
                "mtp_builtin": bool(reg_m.get("mtp_builtin")),
                "nextn_predict_layers": reg_m.get("nextn_predict_layers"),
                "vram_budget_gib": reg_m.get("vram_budget_gib"),
                "ram_budget_gib": reg_m.get("ram_budget_gib"),
                "state": "loaded" if loaded else "unloaded",
                "loaded": loaded,
                "status": status,
                "loaded_instances": loaded_instances,
                "source": "llama-swap",
            }
        )
    for am in api_models:
        if not isinstance(am, dict):
            continue
        mid = str(am.get("id") or "")
        if not mid or mid in seen:
            continue
        seen.add(mid)
        runs = running_by_id.get(mid) or []
        status = am.get("status") or {}
        status_val = (
            str(status.get("value") or "").lower() if isinstance(status, dict) else ""
        )
        llama_loaded = bool(runs) or status_val in (
            "loaded",
            "loading",
            "starting",
            "ready",
        )
        try:
            cfg_m, _cfg_m_path = read_model_config(mid)
            extra_backend = model_backend_info(
                mid, cfg_m, {}, include_plan=False
            )
        except Exception:
            extra_backend = {
                "backend": "llama-swap",
                "strata_port": STRATA_PORT,
                "strata_supported": False,
                "strata_installed": False,
                "strata_running": False,
                "strata_available": False,
                "strata_url": strata_url_for_port(STRATA_PORT),
            }
            try:
                extra_backend.update(_strata_model_runtime_fields(mid, {}))
            except Exception:
                extra_backend.update(
                    {
                        "strata_state": "stopped",
                        "strata_pid": None,
                        "strata_effective_port": STRATA_PORT,
                        "strata_managed": False,
                        "strata_external": False,
                        "strata_fallback_port": None,
                        "strata_error": None,
                        "strata_context_length": None,
                        "strata_command": None,
                        "strata_resources": None,
                    }
                )
        strata_loaded = bool(extra_backend.get("strata_running"))
        loaded = bool(llama_loaded or strata_loaded)
        loaded_instances = []
        if llama_loaded:
            loaded_instances.extend(
                _llama_instances(
                    mid, None, None, runs, status, status_val or "loaded"
                )
            )
        if strata_loaded:
            loaded_instances.append(
                {
                    "id": mid,
                    "config": {
                        "context_length": extra_backend.get("strata_context_length"),
                        "parallel": 1,
                        "flash_attention": True,
                        "flags": "strata",
                        "state": extra_backend.get("strata_state") or "running",
                        "proxy": extra_backend.get("strata_url"),
                        "ttl": None,
                        "cmd": extra_backend.get("strata_command"),
                        "backend": "strata",
                        "strata": True,
                        "managed": bool(extra_backend.get("strata_managed")),
                        "external": bool(extra_backend.get("strata_external")),
                        "pid": extra_backend.get("strata_pid"),
                        "port": extra_backend.get("strata_effective_port"),
                        "url": extra_backend.get("strata_url"),
                        "resources": extra_backend.get("strata_resources"),
                    },
                }
            )
        merged.append(
            {
                "key": mid,
                "id": mid,
                "display_name": mid,
                "type": "llm",
                "publisher": am.get("owned_by") or "llama-swap",
                "quantization": {"name": "GGUF", "level": "GGUF"},
                "params_string": "?",
                "size_bytes": None,
                "max_context_length": None,
                "context_length": None,
                "backend": extra_backend["backend"],
                "strata_port": extra_backend["strata_port"],
                "strata_supported": extra_backend["strata_supported"],
                "strata_installed": extra_backend["strata_installed"],
                "strata_running": extra_backend["strata_running"],
                "strata_available": extra_backend["strata_available"],
                "strata_url": extra_backend["strata_url"],
                "strata_state": extra_backend.get("strata_state"),
                "strata_pid": extra_backend.get("strata_pid"),
                "strata_effective_port": extra_backend.get("strata_effective_port"),
                "strata_managed": bool(extra_backend.get("strata_managed")),
                "strata_external": bool(extra_backend.get("strata_external")),
                "strata_fallback_port": extra_backend.get("strata_fallback_port"),
                "strata_error": extra_backend.get("strata_error"),
                "strata_context_length": extra_backend.get("strata_context_length"),
                "strata_command": extra_backend.get("strata_command"),
                "strata_resources": extra_backend.get("strata_resources"),
                "state": "loaded" if loaded else "unloaded",
                "loaded": loaded,
                "status": status,
                "loaded_instances": loaded_instances,
                "source": "llama-swap",
            }
        )
    reg_index = reg["index"]
    api_ids = [
        str(am.get("id") or "")
        for am in api_models
        if isinstance(am, dict) and am.get("id")
    ]
    for native_cand in _strata_native_models_raw():
        key = str(native_cand.get("key") or "")
        if not key or key in seen:
            continue
        if _strata_native_conflict(native_cand, reg_index, api_ids):
            continue
        meta = _strata_native_model_meta(native_cand)
        try:
            cfg_m, _cfg_m_path = read_model_config(key)
        except Exception:
            cfg_m = {
                "backend": "strata",
                "strata_port": STRATA_PORT,
                "strata_profile": native_cand.get("path"),
            }
        backend_meta = model_backend_info(key, cfg_m, meta, include_plan=False)
        strata_loaded = bool(backend_meta.get("strata_running"))
        loaded = strata_loaded
        loaded_instances = []
        if strata_loaded:
            loaded_instances.append(
                {
                    "id": key,
                    "config": {
                        "context_length": backend_meta.get("strata_context_length")
                        or meta.get("context_length"),
                        "parallel": 1,
                        "flash_attention": True,
                        "flags": "strata",
                        "state": backend_meta.get("strata_state") or "running",
                        "proxy": backend_meta.get("strata_url"),
                        "ttl": None,
                        "cmd": backend_meta.get("strata_command"),
                        "backend": "strata",
                        "strata": True,
                        "managed": bool(backend_meta.get("strata_managed")),
                        "external": bool(backend_meta.get("strata_external")),
                        "pid": backend_meta.get("strata_pid"),
                        "port": backend_meta.get("strata_effective_port"),
                        "url": backend_meta.get("strata_url"),
                        "resources": backend_meta.get("strata_resources"),
                    },
                }
            )
        seen.add(key)
        merged.append(
            {
                "key": key,
                "id": key,
                "display_name": meta.get("display_name") or key,
                "type": "llm",
                "publisher": "Strata",
                "quantization": meta.get("quantization")
                or {"name": meta.get("quant") or "STRATA", "level": meta.get("quant") or "STRATA"},
                "quant": meta.get("quant"),
                "params_string": meta.get("params_string") or "?",
                "params_b": meta.get("params_b"),
                "size_bytes": meta.get("size_bytes"),
                "max_context_length": meta.get("max_context_length"),
                "context_length": meta.get("context_length"),
                "default_context_length": meta.get("default_context_length")
                or meta.get("context_length"),
                "size_class": None,
                "flags": meta.get("flags"),
                "default_flags": meta.get("default_flags"),
                "default_load": load_defaults_for_model(key, meta),
                "load_overrides": {},
                "load_customized": False,
                "architecture": "strata-native",
                "backend": backend_meta["backend"],
                "strata_port": backend_meta["strata_port"],
                "strata_supported": backend_meta["strata_supported"],
                "strata_installed": backend_meta["strata_installed"],
                "strata_running": backend_meta["strata_running"],
                "strata_available": backend_meta["strata_available"],
                "strata_url": backend_meta["strata_url"],
                "strata_state": backend_meta.get("strata_state"),
                "strata_pid": backend_meta.get("strata_pid"),
                "strata_effective_port": backend_meta.get("strata_effective_port"),
                "strata_managed": bool(backend_meta.get("strata_managed")),
                "strata_external": bool(backend_meta.get("strata_external")),
                "strata_fallback_port": backend_meta.get("strata_fallback_port"),
                "strata_error": backend_meta.get("strata_error"),
                "strata_context_length": backend_meta.get("strata_context_length"),
                "strata_command": backend_meta.get("strata_command"),
                "strata_resources": backend_meta.get("strata_resources"),
                "strata_native": True,
                "strata_run_config": native_cand.get("path"),
                "strata_profile": native_cand.get("path"),
                "path": meta.get("path"),
                "link_path": None,
                "rel_path": None,
                "is_symlink": False,
                "state": "loaded" if loaded else "unloaded",
                "loaded": loaded,
                "status": {},
                "loaded_instances": loaded_instances,
                "source": "strata-native",
            }
        )
    # Running instances whose id is not in the registry or /v1/models still
    # belong on the Models page as loaded entries.
    for mid, runs in running_by_id.items():
        if mid in seen:
            continue
        seen.add(mid)
        loaded_instances = _llama_instances(
            mid, None, None, runs, {}, "loaded"
        )
        merged.append(
            {
                "key": mid,
                "id": mid,
                "display_name": mid,
                "type": "llm",
                "publisher": "llama-swap",
                "quantization": {"name": "GGUF", "level": "GGUF"},
                "params_string": "?",
                "size_bytes": None,
                "max_context_length": None,
                "context_length": None,
                "backend": "llama-swap",
                "state": "loaded",
                "loaded": True,
                "status": {},
                "loaded_instances": loaded_instances,
                "source": "llama-swap-running",
            }
        )
    loaded_summary = []
    for m in merged:
        for inst in m.get("loaded_instances") or []:
            cfg_i = inst.get("config") or {}
            is_strata = cfg_i.get("backend") == "strata" or bool(cfg_i.get("strata"))
            loaded_summary.append(
                {
                    "id": m.get("key"),
                    "model": m.get("key"),
                    "display_name": m.get("display_name") or m.get("key"),
                    "backend": "strata" if is_strata else "llama-swap",
                    "state": cfg_i.get("state") or ("running" if is_strata else "ready"),
                    "config": cfg_i,
                }
            )
    return {
        "ok": server_ok,
        "models": merged,
        "loaded": loaded_summary,
        "server": {
            "ok": server_ok,
            "url": LLAMA_SWAP,
            "version": llama_version(),
            "error": None
            if server_ok
            else (
                data.get("error")
                if isinstance(data, dict)
                else f"HTTP {code}"
            ),
        },
        "registry": reg.get("registry_path") or llama_swap_registry_path(),
        "config": llama_swap_config_path(),
        "auxiliary": [
            a for a in (reg.get("auxiliary") or []) if isinstance(a, dict)
        ],
        "strata_files": _merged_strata_files(reg),
        "aux_supported": _registry_aux_supported(reg),
    }


def _registry_aux_supported(reg: dict) -> dict:
    top = reg.get("aux_supported")
    if isinstance(top, dict):
        return dict(top)
    for m in reg.get("models") or []:
        if isinstance(m, dict) and isinstance(m.get("aux_supported"), dict):
            return dict(m["aux_supported"])
    return {}


def openai_models_payload() -> dict:
    """OpenAI-compatible /v1/models list merged across llama-swap + Strata."""
    merged = list_llama_models().get("models") or []
    rcode, raw_data = llama_api("GET", "/v1/models", timeout=5)
    raw_by_id = {}
    if rcode == 200 and isinstance(raw_data, dict):
        for item in raw_data.get("data") or []:
            if isinstance(item, dict) and item.get("id"):
                raw_by_id[str(item["id"])] = item
    now = int(time.time())
    out = []
    seen = set()
    for m in merged:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id") or m.get("key") or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        raw = raw_by_id.get(mid)
        if isinstance(raw, dict):
            item = dict(raw)
            item["id"] = mid
        else:
            created = now
            src_path = m.get("strata_run_config") or m.get("path")
            if isinstance(src_path, str) and src_path:
                try:
                    created = int(os.path.getmtime(src_path))
                except OSError:
                    created = now
            is_strata = m.get("backend") == "strata" or bool(m.get("strata_native"))
            item = {
                "id": mid,
                "object": "model",
                "created": created,
                "owned_by": "strata" if is_strata else (m.get("publisher") or "llama-swap"),
            }
        item.setdefault("object", "model")
        item.setdefault("created", now)
        item.setdefault(
            "owned_by",
            "strata"
            if (m.get("backend") == "strata" or m.get("strata_native"))
            else (m.get("publisher") or "llama-swap"),
        )
        item["status"] = {"value": "loaded" if m.get("loaded") else "unloaded"}
        ctx = (
            m.get("strata_context_length")
            or m.get("context_length")
            or m.get("max_context_length")
        )
        if ctx:
            item.setdefault("context_length", ctx)
            item.setdefault("max_model_len", ctx)
        item["backend"] = m.get("backend") or "llama-swap"
        if m.get("strata_native"):
            item["strata_native"] = True
        out.append(item)
    for mid, item in raw_by_id.items():
        if mid not in seen:
            seen.add(mid)
            out.append(item)
    return {"object": "list", "data": out}


# --------------------------------------------------------------------------
# admin store (PBKDF2 password hash + TOTP) — no plaintext secret on disk
# --------------------------------------------------------------------------
def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(txt: str) -> bytes:
    return base64.urlsafe_b64decode(txt + "=" * (-len(txt) % 4))


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Return pbkdf2_sha256$<iters>$<salt_b64>$<hash_b64>."""
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", str(password).encode("utf-8"), salt, PBKDF2_ITERATIONS
    )
    return "pbkdf2_sha256${}${}${}".format(
        PBKDF2_ITERATIONS, _b64e(salt), _b64e(digest)
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt_b64, hash_b64 = str(stored or "").split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        salt = _b64d(salt_b64)
        want = _b64d(hash_b64)
        got = hashlib.pbkdf2_hmac(
            "sha256", str(password).encode("utf-8"), salt, max(100_000, int(iters))
        )
        return hmac.compare_digest(got, want)
    except Exception:
        return False


def load_admin() -> dict:
    data = read_json(ADMIN_FILE, {}) or {}
    return data if isinstance(data, dict) else {}


def save_admin(data: dict) -> None:
    data = dict(data or {})
    data["version"] = 1
    data["updated_at"] = time.time()
    write_json(ADMIN_FILE, data)


def create_admin(
    username: str, password: str, totp_secret: str = "", setup_pending: bool = False
) -> dict:
    """Create/overwrite the single admin account (used by setup + reset tooling)."""
    global ADMIN_USERNAME, ADMIN_PW_HASH, DASHBOARD_PASSWORD, FIRST_RUN, SETUP_PENDING
    username = (username or "admin").strip() or "admin"
    record = {
        "username": username,
        "password_hash": hash_password(password),
        "totp": {
            "enabled": False,
            "secret": totp_secret or "",
            "pending_secret": "",
            "recovery_hashes": [],
        },
        "setup_pending": bool(setup_pending),
        "created_at": time.time(),
    }
    save_admin(record)
    ADMIN_USERNAME = username
    ADMIN_PW_HASH = record["password_hash"]
    DASHBOARD_PASSWORD = ""
    FIRST_RUN = False
    SETUP_PENDING = bool(setup_pending)
    return record


def setup_required() -> bool:
    return bool(FIRST_RUN or SETUP_PENDING)


def setup_system_summary() -> dict:
    """Read-only overview for the final onboarding step (no model loading)."""
    info = {}
    try:
        info = llama_swap_info()
    except Exception:
        info = {}
    version = info.get("version") if isinstance(info, dict) else None
    if isinstance(version, dict):
        version = version.get("version") or version.get("name") or None
    llama = {
        "available": bool(version),
        "running": bool(version),
        "version": str(version) if version else None,
        "url": LLAMA_SWAP,
        "models_count": int(info.get("models_count") or 0) if isinstance(info, dict) else 0,
    }
    try:
        strata = _component_strata()
    except Exception as e:
        strata = {
            "installed": bool(strata_binary()),
            "running": False,
            "version": None,
            "port": STRATA_PORT,
            "url": STRATA_URL,
            "error": str(e)[:200],
        }
    try:
        gpus = gpu_info() or []
    except Exception:
        gpus = []
    gpu_out = []
    for g in gpus:
        if not isinstance(g, dict):
            continue
        gpu_out.append(
            {
                "index": g.get("index"),
                "vendor": g.get("vendor"),
                "name": g.get("name") or "GPU",
                "mem_used_gib": g.get("mem_used_gib"),
                "mem_total_gib": g.get("mem_total_gib"),
                "util": g.get("util"),
            }
        )
    return {
        "ok": True,
        "llama_swap": llama,
        "strata": {
            "installed": bool(strata.get("installed")),
            "running": bool(strata.get("running")),
            "version": strata.get("version"),
            "port": int(strata.get("port") or STRATA_PORT),
            "url": strata.get("url") or strata_url_for_port(STRATA_PORT),
        },
        "gpu": gpu_out,
        "generated_at": time.time(),
    }


def init_auth():
    """Load the admin account, migrate legacy .env password, prepare sessions."""
    global SESSION_SECRET, SESSION_DAYS, SESSION_HOURS
    global ADMIN_USERNAME, ADMIN_PW_HASH, DASHBOARD_PASSWORD, FIRST_RUN

    secret = str(env("DASHBOARD_SESSION_SECRET") or "").strip()
    if not secret:
        try:
            with open(SESSION_SECRET_FILE, "r", encoding="utf-8") as f:
                secret = f.read().strip()
        except OSError:
            secret = ""
    if len(secret) < 16:
        secret = secrets.token_hex(32)
        try:
            write_private(SESSION_SECRET_FILE, secret + "\n")
        except OSError as e:
            print(f"[auth] could not write session secret: {e}", flush=True)
    SESSION_SECRET = secret

    SESSION_DAYS = max(1, min(365, env_int("DASHBOARD_SESSION_DAYS", 30)))
    SESSION_HOURS = max(1, min(720, env_int("DASHBOARD_SESSION_HOURS", 12)))

    admin = load_admin()
    if admin.get("password_hash"):
        ADMIN_USERNAME = str(admin.get("username") or "admin")
        ADMIN_PW_HASH = str(admin["password_hash"])
        FIRST_RUN = False
        globals()["SETUP_PENDING"] = bool(admin.get("setup_pending"))
    else:
        # One-time migration: hash the legacy plaintext .env password so the
        # existing installation keeps working, then drop the plaintext.
        legacy = str(env("DASHBOARD_PASSWORD") or "").strip()
        if legacy:
            create_admin(ADMIN_USERNAME, legacy)
            try:
                lines = []
                for raw in open(ENV_FILE, "r", encoding="utf-8"):
                    if raw.strip().startswith("DASHBOARD_PASSWORD="):
                        lines.append(
                            "# migrated to state/admin.json (PBKDF2) — value removed\n"
                        )
                    else:
                        lines.append(raw)
                write_private(ENV_FILE, "".join(lines))
            except OSError:
                pass
            print("[auth] migrated plaintext DASHBOARD_PASSWORD → state/admin.json", flush=True)
        else:
            FIRST_RUN = True
            print("[auth] no admin account yet — first-run setup required", flush=True)

    mode = "first-run setup pending" if FIRST_RUN else "login enabled"
    print(
        f"[auth] single-admin {mode} (user={ADMIN_USERNAME}, remember={SESSION_DAYS}d, "
        f"cookie_secure={COOKIE_SECURE})",
        flush=True,
    )
    return ADMIN_PW_HASH


def _password_fp() -> str:
    """Session fingerprint — changes whenever the password hash changes."""
    return hashlib.sha256(("admin:" + ADMIN_PW_HASH).encode("utf-8")).hexdigest()[:16]


def make_session(days: float):
    now = int(time.time())
    expires = now + max(60, int(days * 86400))
    payload = {"sub": "admin", "iat": now, "exp": expires, "fp": _password_fp()}
    msg = _b64e(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(SESSION_SECRET.encode("utf-8"), msg.encode("ascii"), hashlib.sha256).digest()
    return msg + "." + _b64e(sig), expires


def verify_session(token: str):
    if not token or "." not in token:
        return None
    try:
        msg, sig = token.split(".", 1)
        want = hmac.new(
            SESSION_SECRET.encode("utf-8"), msg.encode("ascii"), hashlib.sha256
        ).digest()
        if not hmac.compare_digest(_b64d(sig), want):
            return None
        payload = json.loads(_b64d(msg).decode("utf-8"))
        if not isinstance(payload, dict):
            return None
        if int(payload.get("exp") or 0) < time.time():
            return None
        if payload.get("fp") != _password_fp():
            return None
        return payload
    except Exception:
        return None


def login_block_seconds(ip: str) -> int:
    now = time.time()
    with _login_guard:
        st = _login_state.get(ip)
        if not st:
            return 0
        if st.get("block_until", 0) > now:
            return int(st["block_until"] - now) + 1
        if now - st.get("first", 0) > LOGIN_WINDOW:
            _login_state.pop(ip, None)
        return 0


def login_failed(ip: str):
    now = time.time()
    with _login_guard:
        st = _login_state.get(ip)
        if not st or now - st.get("first", 0) > LOGIN_WINDOW:
            st = {"count": 0, "first": now, "block_until": 0}
        st["count"] = int(st.get("count") or 0) + 1
        if st["count"] >= LOGIN_MAX_FAILS:
            st["block_until"] = now + LOGIN_BLOCK
            st["count"] = 0
            st["first"] = now
        _login_state[ip] = st


def login_ok(ip: str):
    with _login_guard:
        _login_state.pop(ip, None)


def _current_pw_ok(pw) -> bool:
    if not ADMIN_PW_HASH or not pw:
        return False
    return verify_password(str(pw), ADMIN_PW_HASH)


def _totp_guard_wait(ip: str) -> int:
    now = time.time()
    with _totp_guard:
        st = _totp_state.get(ip)
        if not st:
            return 0
        if st.get("block_until", 0) > now:
            return int(st["block_until"] - now) + 1
        if now - st.get("first", 0) > TOTP_WINDOW:
            _totp_state.pop(ip, None)
        return 0


def _totp_failed(ip: str) -> None:
    now = time.time()
    with _totp_guard:
        st = _totp_state.get(ip)
        if not st or now - st.get("first", 0) > TOTP_WINDOW:
            st = {"count": 0, "first": now, "block_until": 0}
        st["count"] = int(st.get("count") or 0) + 1
        if st["count"] >= TOTP_MAX_FAILS:
            st["block_until"] = now + TOTP_BLOCK
            st["count"] = 0
            st["first"] = now
        _totp_state[ip] = st


def _totp_ok(ip: str) -> None:
    with _totp_guard:
        _totp_state.pop(ip, None)


def _b32decode(text: str) -> bytes:
    s = re.sub(r"[^A-Z2-7]", "", (text or "").upper())
    return base64.b32decode(s + "=" * (-len(s) % 8))


def _totp_code(secret_b32: str, at=None) -> str:
    counter = int((time.time() if at is None else at) // 30)
    digest = hmac.new(
        _b32decode(secret_b32), counter.to_bytes(8, "big"), hashlib.sha1
    ).digest()
    off = digest[-1] & 0x0F
    val = struct.unpack(">I", digest[off : off + 4])[0] & 0x7FFFFFFF
    return str(val % 1000000).zfill(6)


def _load_totp() -> dict:
    data = read_json(TOTP_FILE, {}) or {}
    return data if isinstance(data, dict) else {}


def _save_totp(data: dict):
    write_private(TOTP_FILE, json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def _verify_totp(code, secret_b32: str) -> bool:
    digits = re.sub(r"\D", "", str(code or ""))
    if len(digits) != 6 or not secret_b32:
        return False
    now = time.time()
    return any(
        hmac.compare_digest(digits, _totp_code(secret_b32, now + delta))
        for delta in (-30, 0, 30)
    )


def _verify_recovery(code, data: dict) -> bool:
    norm = re.sub(r"[^A-Z0-9]", "", str(code or "").upper())
    if len(norm) < 8:
        return False
    h = hashlib.sha256(norm.encode("utf-8")).hexdigest()
    hashes = data.get("recovery_hashes") or []
    if not any(hmac.compare_digest(h, x) for x in hashes):
        return False
    data["recovery_hashes"] = [x for x in hashes if not hmac.compare_digest(h, x)]
    _save_totp(data)
    return True


def _gen_recovery_codes(count: int = 10):
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    codes = []
    for _ in range(count):
        raw = "".join(secrets.choice(alphabet) for _ in range(16))
        codes.append(raw[:8] + "-" + raw[8:])
    return codes


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def otpauth_uri(secret: str, account: str = "") -> str:
    label = quote(f"{TOTP_ISSUER}:{account or ADMIN_USERNAME}")
    query = urlencode(
        {
            "secret": secret,
            "issuer": TOTP_ISSUER,
            "algorithm": "SHA1",
            "digits": 6,
            "period": 30,
        }
    )
    return f"otpauth://totp/{label}?{query}"


def qr_svg(text: str, scale: int = 5) -> str:
    """Render a QR code as inline SVG (qrencode, no Python dependency)."""
    if not text:
        return ""
    exe = shutil.which("qrencode") or "/usr/bin/qrencode"
    try:
        proc = subprocess.run(
            [exe, "-t", "SVG", "-o", "-", "-m", "1", "-s", str(scale), "-l", "M", text],
            capture_output=True,
            timeout=8,
        )
        out = proc.stdout.decode("utf-8", "replace")
        if proc.returncode == 0 and "<svg" in out:
            return out.strip()
    except Exception:
        pass
    return ""


def _pw_policy(new_pw: str):
    if len(new_pw) < 8:
        return "รหัสผ่านใหม่ต้องยาวอย่างน้อย 8 ตัวอักษร"
    if len(new_pw) > 128:
        return "รหัสผ่านยาวเกินไป"
    if _current_pw_ok(new_pw):
        return "รหัสใหม่ต้องไม่ซ้ำกับรหัสเดิม"
    return None


def _write_env_password(new_pw: str):
    """Persist a new password as a PBKDF2 hash (never plaintext)."""
    global ADMIN_PW_HASH, DASHBOARD_PASSWORD
    admin = load_admin()
    admin["password_hash"] = hash_password(new_pw)
    admin.setdefault("username", ADMIN_USERNAME)
    save_admin(admin)
    ADMIN_PW_HASH = admin["password_hash"]
    DASHBOARD_PASSWORD = ""
    # TOTP lives in state/totp.json (0600) — no change needed here.


def _scrub_secrets(obj):
    """Defense in depth: never serialise passwords / tokens into backups."""
    blocked = {
        "password",
        "dashboard_password",
        "session_secret",
        "session-secret",
        "sessionsecret",
        "secret",
        "token",
        "api_token",
        "authorization",
    }
    if isinstance(obj, dict):
        return {k: _scrub_secrets(v) for k, v in obj.items() if str(k).lower() not in blocked}
    if isinstance(obj, list):
        return [_scrub_secrets(v) for v in obj]
    return obj


# --------------------------------------------------------------------------
# activity tracking / in-flight stream abort / idle auto-unload
# --------------------------------------------------------------------------
_activity = {"last": time.time()}
_activity_lock = threading.Lock()
_active_streams: dict = {}
_active_lock = threading.Lock()
# Realtime decode-speed registry read by GET /api/live (overview card).
_live_speed = core.LiveSpeedRegistry()


def touch_activity():
    with _activity_lock:
        _activity["last"] = time.time()


def register_stream(upstream=None):
    sid = "stream_" + secrets.token_hex(6)
    event = threading.Event()
    with _active_lock:
        _active_streams[sid] = {"event": event, "upstream": upstream}
    return sid, event


def unregister_stream(sid):
    with _active_lock:
        _active_streams.pop(sid, None)


def abort_all_streams():
    with _active_lock:
        items = list(_active_streams.values())
    for item in items:
        try:
            item["event"].set()
        except Exception:
            pass
        up = item.get("upstream")
        if up is not None:
            try:
                up.close()
            except Exception:
                pass
    return len(items)


def _active_stream_count():
    with _active_lock:
        return len(_active_streams)


def idle_settings():
    data = read_json(IDLE_FILE, {}) or {}
    try:
        minutes = int(data.get("minutes") or 15)
    except Exception:
        minutes = 15
    return {
        "enabled": bool(data.get("enabled", False)),
        "minutes": max(1, min(24 * 60, minutes)),
        "last_activity": _activity.get("last"),
    }


def save_idle_settings(enabled, minutes):
    try:
        minutes = int(minutes)
    except Exception:
        minutes = 15
    minutes = max(1, min(24 * 60, minutes))
    write_json(IDLE_FILE, {"enabled": bool(enabled), "minutes": minutes})
    return idle_settings()


def unload_all_models():
    """Unload every loaded model from llama-swap and reclaim GPU VRAM.

    The dashboard contract calls POST /unload first. llama-swap v283 responds
    405 to that method and documents POST /api/models/unload instead, so on
    404/405/501 we transparently retry the compatible endpoint.
    """
    try:
        strata_res = strata_stop_managed(reason="unload-all")
    except Exception as e:
        strata_res = {"ok": False, "error": str(e)[:240]}
    _rcode, before, _rraw = llama_running(timeout=10)
    count = len([r for r in before if isinstance(r, dict)])
    code, data = llama_api("POST", "/unload", {}, timeout=120)
    method = "POST /unload"
    if code in (404, 405, 501):
        code, data = llama_api("POST", "/api/models/unload", {}, timeout=120)
        method = "POST /api/models/unload"
    ok = code == 200
    _rcode2, after, _raw2 = llama_running(timeout=10)
    invalidate_status_cache()
    errors = []
    error = None
    if not ok:
        if isinstance(data, dict):
            error = str(data.get("error") or data.get("msg") or f"HTTP {code}")
        else:
            error = str(data or f"HTTP {code}")
        errors.append(error[:300])
    log_event(
        "model",
        f"unload-all method={method} status={code} "
        f"unloaded={count if ok else 0} remaining={len([r for r in after if isinstance(r, dict)])}"
        + (f" error={error[:200]}" if error else ""),
        "INFO" if ok else "ERROR",
    )
    return {
        "ok": ok,
        "unloaded": count if ok else 0,
        "remaining": len([r for r in after if isinstance(r, dict)]),
        "method": method,
        "status": code,
        "running": after,
        "errors": errors,
        **({"error": error} if error else {}),
        "strata": strata_res,
        "strata_stopped": bool(strata_res.get("stopped")),
        "gpu": gpu_info(),
    }


def idle_watchdog():
    """Background thread: unload models when nothing has used the LLM for N minutes."""
    while True:
        try:
            time.sleep(20)
            cfg = idle_settings()
            if not cfg.get("enabled"):
                continue
            if _active_stream_count():
                continue
            idle_for = time.time() - float(_activity.get("last") or time.time())
            if idle_for < cfg["minutes"] * 60:
                continue
            code, running, _raw = llama_running(timeout=10)
            loaded = any(isinstance(r, dict) for r in running)
            snap = strata_runtime_snapshot()
            strata_loaded = bool(snap.get("running") or snap.get("managed"))
            if code != 200 and not strata_loaded:
                continue
            if loaded or strata_loaded:
                res = unload_all_models()
                write_json(
                    os.path.join(STATE_DIR, "idle-last.json"),
                    {
                        "at": time.time(),
                        "idle_for": round(idle_for),
                        "minutes": cfg["minutes"],
                        "result": res,
                    },
                )
                touch_activity()
        except Exception:
            pass


# --------------------------------------------------------------------------
# quick presets
# --------------------------------------------------------------------------
DEFAULT_PRESETS = [
    {
        "id": "preset_chat",
        "name": "Chat ทั่วไป",
        "emoji": "💬",
        "model": "gemma-4-e4b-it",
        "context_length": 16384,
        "temperature": 0.7,
        "top_p": 0.95,
        "reasoning": "",
        "system_prompt": "",
        "unload_all": False,
        "keep_embedding": False,
        "goto_chat": True,
    },
    {
        "id": "preset_coding",
        "name": "Coding",
        "emoji": "⌨️",
        "model": "qwen2.5-coder-7b-instruct-q4-k-m",
        "context_length": 16384,
        "temperature": 0.2,
        "top_p": 0.9,
        "reasoning": "",
        "system_prompt": "You are a precise senior software engineer. Give correct, runnable code and concise explanations.",
        "unload_all": False,
        "keep_embedding": False,
        "goto_chat": True,
    },
    {
        "id": "preset_free",
        "name": "คืน VRAM ทั้งหมด",
        "emoji": "🧹",
        "model": "",
        "context_length": 0,
        "temperature": 0.7,
        "top_p": 0.95,
        "reasoning": "",
        "system_prompt": "",
        "unload_all": True,
        "keep_embedding": False,
        "goto_chat": False,
    },
]

# Legacy model keys from earlier dashboard presets -> llama-swap IDs.
LEGACY_PRESET_MODEL_MAP = {
    "google/gemma-4-e4b": "gemma-4-e4b-it",
    "google/gemma-4-26b-a4b-qat": "gemma-4-26b-a4b-it-qat",
}


def _clean_preset(p: dict) -> dict:
    out = {
        "id": str(p.get("id") or ("preset_" + secrets.token_hex(4)))[:80],
        "name": str(p.get("name") or "Preset")[:80],
        "emoji": str(p.get("emoji") or "⚡")[:8],
        "model": str(p.get("model") or "")[:200],
        "context_length": 0,
        "temperature": 0.7,
        "top_p": 0.95,
        "reasoning": str(p.get("reasoning") or "")[:20],
        "system_prompt": str(p.get("system_prompt") or "")[:8000],
        "unload_all": bool(p.get("unload_all")),
        "keep_embedding": bool(p.get("keep_embedding")),
        "goto_chat": bool(p.get("goto_chat", True)),
    }
    for key, default, lo, hi in (
        ("context_length", 8192, 0, 10_000_000),
        ("temperature", 0.7, 0.0, 5.0),
        ("top_p", 0.95, 0.0, 1.0),
    ):
        try:
            val = float(p.get(key, default))
        except Exception:
            val = default
        out[key] = max(lo, min(hi, val))
    out["context_length"] = int(out["context_length"])
    return out


def load_presets():
    data = read_json(PRESETS_FILE, None)
    if not isinstance(data, list) or not data:
        presets = [_clean_preset(p) for p in DEFAULT_PRESETS]
        write_json(PRESETS_FILE, presets)
        return presets
    presets = []
    changed = False
    for p in data:
        if not isinstance(p, dict):
            continue
        clean = _clean_preset(p)
        mapped = LEGACY_PRESET_MODEL_MAP.get(clean.get("model") or "")
        if mapped:
            clean["model"] = mapped
            changed = True
        presets.append(clean)
    if changed:
        write_json(PRESETS_FILE, presets)
    return presets


def save_presets(presets):
    write_json(PRESETS_FILE, [_clean_preset(p) for p in presets])


PRESET_IMPORT_MAX = 200
PRESET_TOTAL_MAX = 500
PRESET_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")


def export_presets(preset_id: str | None = None):
    """Return a shareable JSON payload of presets (never contains secrets)."""
    presets = load_presets()
    pid = str(preset_id or "").strip()
    if pid:
        presets = [p for p in presets if p.get("id") == pid]
        if not presets:
            raise LookupError("ไม่พบ preset นี้")
    return {
        "ok": True,
        "format": "local-ai-presets",
        "version": 1,
        "name": "Local AI Dashboard Quick Presets",
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "count": len(presets),
        "secrets_included": False,
        "presets": presets,
    }


def import_presets(data):
    """Merge presets from a shared JSON file; existing ids are never overwritten."""
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        if isinstance(data.get("presets"), list):
            items = data["presets"]
        elif isinstance(data.get("preset"), dict):
            items = [data["preset"]]
        else:
            raise ValueError("ไม่พบรายการ presets ในข้อมูลที่ import")
    else:
        raise ValueError("ข้อมูล import ต้องเป็น JSON object/array")
    if len(items) > PRESET_IMPORT_MAX:
        raise ValueError(f"import ได้ไม่เกิน {PRESET_IMPORT_MAX} presets ต่อครั้ง")
    existing = load_presets()
    used = {str(p.get("id")) for p in existing}
    imported = []
    skipped = 0
    for item in items:
        if not isinstance(item, dict):
            skipped += 1
            continue
        p = _clean_preset(item)
        pid = p.get("id") or ""
        if not PRESET_ID_RE.match(pid) or pid in used:
            while True:
                pid = "preset_" + secrets.token_hex(4)
                if pid not in used:
                    break
            p["id"] = pid
        used.add(pid)
        imported.append(p)
    if not imported:
        raise ValueError("ไม่พบ preset ที่ถูกต้องในไฟล์")
    if len(existing) + len(imported) > PRESET_TOTAL_MAX:
        raise ValueError(f"มี presets เกินกำหนด ({PRESET_TOTAL_MAX})")
    all_presets = existing + imported
    save_presets(all_presets)
    return {
        "ok": True,
        "imported": len(imported),
        "skipped": skipped,
        "presets": all_presets,
        "imported_ids": [p["id"] for p in imported],
    }


# --------------------------------------------------------------------------
# VRAM estimate (registry heuristic; no external CLI required)
# --------------------------------------------------------------------------
_estimate_cache: dict = {}
_estimate_lock = threading.Lock()

# Characters users sometimes type instead of an ASCII dot inside -ot regexes.
DOT_LOOKALIKE_CHARS = "•·∙⋅●○◦▪▫‣⁃･・。｡．․‥"
_DOT_LOOKALIKE_TABLE = str.maketrans({ch: "." for ch in DOT_LOOKALIKE_CHARS})

# Exact-ish GGML KV-cache bytes per element for each supported cache type.
# GGML quant blocks are 32 values (q8_0: 34 B, q5_1: 24 B, q5_0: 22 B,
# q4_1: 20 B, q4_0/iq4_nl: 18 B).
KV_CACHE_BYTES_PER_ELEM = {
    "auto": 2.0,
    "f32": 4.0,
    "f16": 2.0,
    "bf16": 2.0,
    "q8_0": 34.0 / 32.0,
    "q5_1": 24.0 / 32.0,
    "q5_0": 22.0 / 32.0,
    "q4_1": 20.0 / 32.0,
    "q4_0": 18.0 / 32.0,
    "iq4_nl": 18.0 / 32.0,
}
KV_FALLBACK_GIB_PER_TOKEN_Q8 = 0.00013
MOE_EXPERT_FRACTION = 0.80
VRAM_BUDGET_GIB = 12.0
RAM_HELPER_GIB = 16.0
VRAM_RESERVE_GIB = 0.6
RAM_RESERVE_GIB = 0.6
AUX_VRAM_OVERHEAD_GIB = 0.6

# GGUF metadata needed to estimate KV cache accurately from the model file.
_GGUF_ESTIMATE_SUFFIX_FIELDS = {
    ".block_count": "block_count",
    ".embedding_length": "embedding_length",
    ".attention.head_count": "head_count",
    ".attention.head_count_kv": "head_count_kv",
    ".attention.key_length": "key_length",
    ".attention.value_length": "value_length",
    ".rope.dimension_count": "rope_dimension_count",
    ".expert_count": "expert_count",
    ".expert_used_count": "expert_used_count",
    ".expert_shared_count": "expert_shared_count",
}
_GGUF_FIXED_SIZES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
_estimate_meta_cache: dict = {}
_estimate_meta_lock = threading.Lock()


def _meta_int(meta: dict | None, key: str) -> int:
    if not isinstance(meta, dict):
        return 0
    value = meta.get(key)
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, (list, tuple)):
        vals = []
        for item in value:
            if isinstance(item, bool) or not isinstance(item, (int, float)):
                continue
            vals.append(float(item))
        if not vals:
            return 0
        return max(0, int(round(sum(vals) / len(vals))))
    try:
        return max(0, int(float(value)))
    except Exception:
        return 0


def _gguf_estimate_path(reg_m: dict | None) -> str:
    if not isinstance(reg_m, dict):
        return ""
    for key in ("path", "link_path"):
        raw = str(reg_m.get(key) or "").strip()
        if raw and os.path.isfile(raw):
            return raw
    for part in reg_m.get("shard_parts") or []:
        if not isinstance(part, dict) or not part.get("exists", True):
            continue
        for key in ("path", "link_path"):
            raw = str(part.get(key) or "").strip()
            if raw and os.path.isfile(raw):
                return raw
    return ""


def read_gguf_estimate_metadata(path: str) -> dict:
    """Read only scalar/list metadata needed for KV cache sizing from GGUF."""
    if not path:
        return {}
    try:
        st = os.stat(path)
    except OSError:
        return {}
    now = time.time()
    cache_key = (path, st.st_mtime_ns, st.st_size)
    with _estimate_meta_lock:
        hit = _estimate_meta_cache.get(cache_key)
        if hit and now - hit["t"] < 300:
            return dict(hit["data"])
    out: dict = {}
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"GGUF":
                return {}
            version = struct.unpack("<I", f.read(4))[0]
            if version == 1:
                f.read(4)  # tensor count (u32)
                n_kv = struct.unpack("<I", f.read(4))[0]
            else:
                f.read(8)  # tensor count (u64)
                n_kv = struct.unpack("<Q", f.read(8))[0]
            if n_kv > 1_000_000:
                return {}

            def rstr() -> str:
                n = struct.unpack("<Q", f.read(8))[0]
                if n > 16 * 1024 * 1024:
                    raise ValueError("GGUF string too large")
                return f.read(n).decode("utf-8", "replace")

            def skip_val(t: int) -> None:
                if t in _GGUF_FIXED_SIZES:
                    f.seek(_GGUF_FIXED_SIZES[t], 1)
                elif t == 8:
                    f.seek(struct.unpack("<Q", f.read(8))[0], 1)
                elif t == 9:
                    et = struct.unpack("<I", f.read(4))[0]
                    n = struct.unpack("<Q", f.read(8))[0]
                    if et in _GGUF_FIXED_SIZES:
                        f.seek(_GGUF_FIXED_SIZES[et] * n, 1)
                    elif et == 8:
                        for _ in range(n):
                            f.seek(struct.unpack("<Q", f.read(8))[0], 1)
                    else:
                        for _ in range(n):
                            skip_val(et)
                else:
                    raise ValueError(f"unsupported GGUF type {t}")

            def rval(t: int):
                fmt = {
                    0: ("<B", 1),
                    1: ("<b", 1),
                    2: ("<H", 2),
                    3: ("<h", 2),
                    4: ("<I", 4),
                    5: ("<i", 4),
                    6: ("<f", 4),
                    7: ("<?", 1),
                    10: ("<Q", 8),
                    11: ("<q", 8),
                    12: ("<d", 8),
                }
                if t in fmt:
                    code_, size = fmt[t]
                    return struct.unpack(code_, f.read(size))[0]
                if t == 8:
                    return rstr()
                if t == 9:
                    et = struct.unpack("<I", f.read(4))[0]
                    n = struct.unpack("<Q", f.read(8))[0]
                    if et in fmt and n <= 4096:
                        code_, size = fmt[et]
                        return [struct.unpack(code_, f.read(size))[0] for _ in range(n)]
                    if et in _GGUF_FIXED_SIZES:
                        f.seek(_GGUF_FIXED_SIZES[et] * n, 1)
                    else:
                        for _ in range(n):
                            skip_val(et)
                    return None
                skip_val(t)
                return None

            raw: dict = {}
            for _ in range(n_kv):
                key = rstr()
                typ = struct.unpack("<I", f.read(4))[0]
                matched = None
                for suffix, field in _GGUF_ESTIMATE_SUFFIX_FIELDS.items():
                    if key.endswith(suffix):
                        matched = field
                        break
                if matched:
                    raw[matched] = rval(typ)
                else:
                    skip_val(typ)
            out = raw
    except Exception:
        out = {}
    with _estimate_meta_lock:
        if len(_estimate_meta_cache) > 256:
            _estimate_meta_cache.clear()
        _estimate_meta_cache[cache_key] = {"t": now, "data": dict(out)}
    return out


def _estimate_meta_for_reg(reg_m: dict | None) -> dict:
    fields = tuple(_GGUF_ESTIMATE_SUFFIX_FIELDS.values())
    out = {field: reg_m.get(field) for field in fields} if isinstance(reg_m, dict) else {field: None for field in fields}
    need_live = any(
        out.get(field) in (None, "")
        for field in ("block_count", "embedding_length", "head_count", "head_count_kv", "key_length")
    )
    if need_live and isinstance(reg_m, dict):
        live = read_gguf_estimate_metadata(_gguf_estimate_path(reg_m))
        for field in fields:
            if out.get(field) in (None, "") and live.get(field) not in (None, ""):
                out[field] = live[field]
    return out


def _kv_cache_estimate_gib(context: int, ctk: str, ctv: str, meta: dict | None) -> tuple[float, dict]:
    bpe_k = KV_CACHE_BYTES_PER_ELEM.get(ctk, 2.0)
    bpe_v = KV_CACHE_BYTES_PER_ELEM.get(ctv, 2.0)
    layers = _meta_int(meta, "block_count")
    embd = _meta_int(meta, "embedding_length")
    heads = _meta_int(meta, "head_count")
    kv_heads = _meta_int(meta, "head_count_kv") or heads
    key_len = _meta_int(meta, "key_length")
    val_len = _meta_int(meta, "value_length")
    rope_dim = _meta_int(meta, "rope_dimension_count")
    if not key_len:
        if rope_dim > 0:
            key_len = rope_dim
        elif embd > 0 and heads > 0:
            key_len = max(1, int(round(embd / float(heads))))
    if not val_len and key_len:
        val_len = key_len
    if layers > 0 and kv_heads > 0 and key_len > 0 and val_len > 0:
        bytes_per_token = layers * kv_heads * (key_len * bpe_k + val_len * bpe_v)
        total = bytes_per_token * context / (1024 ** 3)
        return total, {
            "kv_source": "gguf",
            "kv_layers": layers,
            "kv_heads": kv_heads,
            "kv_head_dim": key_len,
            "kv_bytes_per_token": int(round(bytes_per_token)),
        }
    legacy_factor = ((bpe_k + bpe_v) / 2.0) / KV_CACHE_BYTES_PER_ELEM["q8_0"]
    total = context * KV_FALLBACK_GIB_PER_TOKEN_Q8 * legacy_factor
    return total, {
        "kv_source": "fallback",
        "kv_layers": layers,
        "kv_heads": kv_heads,
        "kv_head_dim": key_len,
        "kv_bytes_per_token": None,
    }


def _aux_overhead_detail(reg_m: dict | None) -> tuple[float, list[dict]]:
    if not isinstance(reg_m, dict):
        return 0.0, []
    selected = reg_m.get("aux_selected")
    if not isinstance(selected, dict):
        return 0.0, []
    overhead = 0.0
    items: list[dict] = []
    for kind in ("draft", "mtp", "vision"):
        sel = selected.get(kind)
        if not (isinstance(sel, dict) and sel.get("enabled") and sel.get("path")):
            continue
        path = str(sel.get("path") or "")
        exists = bool(path and os.path.isfile(path))
        actual = 0.0
        if exists:
            try:
                size_gib = os.path.getsize(path) / (1024 ** 3)
            except OSError:
                size_gib = 0.0
            if size_gib > 0:
                if kind in ("draft", "mtp"):
                    # Draft/MTP companion runs fully on GPU (-ngld 99):
                    # weights + KV/buffers.
                    actual = max(0.2, size_gib * 1.06)
                else:
                    # Vision projector (mmproj) is loaded as-is on GPU.
                    actual = max(0.05, size_gib * 1.02)
        if actual <= 0:
            actual = AUX_VRAM_OVERHEAD_GIB
        overhead += actual
        items.append(
            {
                "kind": kind,
                "path": path,
                "exists": exists,
                "overhead_gib": round(actual, 3),
            }
        )
    return overhead, items


def _aux_overhead_gib(reg_m: dict | None) -> float:
    """Memory overhead of enabled Draft/MTP/Vision companions.

    Uses the actual companion file size when it exists, falling back to
    ~0.6 GiB each so unsaved/missing selections still reserve memory.
    """
    overhead, _items = _aux_overhead_detail(reg_m)
    return overhead


def plan_memory_offload(
    size_bytes,
    params_b=None,
    block_count=None,
    expert_count=None,
    architecture=None,
    context=8192,
    aux_overhead_gib=0.0,
    model_name=None,
    embedding_length=None,
    head_count=None,
    head_count_kv=None,
    key_length=None,
    value_length=None,
    rope_dimension_count=None,
    cache_type_k="q8_0",
    cache_type_v="q8_0",
) -> dict:
    """Pick GPT layers / MoE CPU offload for 12 GB VRAM + 16 GB RAM."""
    try:
        size = max(0, int(size_bytes or 0))
    except Exception:
        size = 0
    size_gib = size / (1024 ** 3)
    ctx = max(128, int(context or 8192))
    aux = max(0.0, float(aux_overhead_gib or 0.0))
    try:
        blocks = int(block_count or 0)
    except Exception:
        blocks = 0
    if blocks <= 0:
        try:
            pv = float(params_b or 0.0)
        except Exception:
            pv = 0.0
        blocks = max(1, int(round((pv if pv > 0 else 7.0) * 3)))
    total_layers = blocks
    usable_vram = max(0.0, VRAM_BUDGET_GIB - VRAM_RESERVE_GIB)
    usable_ram = max(0.0, RAM_HELPER_GIB - RAM_RESERVE_GIB)
    weights_factor = 1.06
    kv_total, _kv_meta = _kv_cache_estimate_gib(
        ctx,
        cache_type_k,
        cache_type_v,
        {
            "block_count": blocks,
            "embedding_length": embedding_length,
            "head_count": head_count,
            "head_count_kv": head_count_kv,
            "key_length": key_length,
            "value_length": value_length,
            "rope_dimension_count": rope_dimension_count,
        },
    )
    moe = _is_moe_model(
        {
            "expert_count": expert_count,
            "architecture": architecture,
            "id": model_name,
        }
    )
    result = {
        "gpu_layers": 99,
        "n_cpu_moe": None,
        "moe": bool(moe),
        "total_layers": total_layers,
        "aux_overhead_gib": round(aux, 3),
    }
    if size_gib <= 0:
        return result
    if size_gib * weights_factor + kv_total + aux <= usable_vram:
        return result
    if moe:
        resident_vram = size_gib * 0.20 * weights_factor
        experts_ram = size_gib * 0.80
        n_cpu_moe = max(1, total_layers)
        denom = resident_vram + kv_total
        if denom > 0 and (usable_vram - aux) / denom >= 1.0 and experts_ram <= usable_ram:
            result.update({"n_cpu_moe": n_cpu_moe})
            return result
        if denom > 0:
            max_gf_vram = (usable_vram - aux) / denom
            gf = max(0.0, min(1.0, max_gf_vram))
        else:
            gf = 0.0
        ngl = (
            99
            if gf >= 1.0
            else max(0, min(total_layers - 1, int(math.floor(gf * total_layers))))
        )
        result.update({"gpu_layers": ngl, "n_cpu_moe": n_cpu_moe})
        return result
    denom = size_gib * weights_factor + kv_total
    max_gf_vram = (usable_vram - aux) / denom if denom > 0 else 0.0
    gf = max(0.0, min(1.0, max_gf_vram))
    ngl = (
        99
        if gf >= 1.0
        else max(0, min(total_layers - 1, int(math.floor(gf * total_layers))))
    )
    result.update({"gpu_layers": ngl, "n_cpu_moe": None})
    return result


def normalize_extra_flags_dots(text) -> tuple[str, int]:
    """Replace bullet/middle-dot lookalikes with ASCII '.' in extra flags."""
    s = str(text or "")
    if not s:
        return "", 0
    count = sum(s.count(ch) for ch in DOT_LOOKALIKE_CHARS)
    if not count:
        return s, 0
    return s.translate(_DOT_LOOKALIKE_TABLE), count


# `--n-cpu-moe` requires a number. Legacy saved Extra flags could contain a
# bare/duplicate token, which produced a cmd ending in `--n-cpu-moe` with no
# value. Strip every occurrence and keep the last numeric value.
_N_CPU_MOE_VALUE_RE = re.compile(r"(?<!\S)--n-cpu-moe(?:=|\s+)([+-]?\d+)(?!\S)")
_N_CPU_MOE_LEFTOVER_RE = re.compile(r"(?<!\S)--n-cpu-moe(?:=\S*)?(?=\s|$)")


def strip_n_cpu_moe_flags(text) -> tuple[str, int | None]:
    """Remove --n-cpu-moe tokens from Extra flags, returning the last value."""
    s = str(text or "")
    if not s or "n-cpu-moe" not in s:
        return s, None
    last: int | None = None

    def _capture(match):
        nonlocal last
        try:
            last = int(match.group(1))
        except Exception:
            pass
        return " "

    s = _N_CPU_MOE_VALUE_RE.sub(_capture, s)
    s = _N_CPU_MOE_LEFTOVER_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s, last


def _split_extra_flags(text: str) -> list[str]:
    text = str(text or "").strip()
    if not text:
        return []
    try:
        return shlex.split(text)
    except Exception:
        return [
            m.group(0).strip("\"'")
            for m in re.finditer(r'"(?:\\.|[^"])*"|\'(?:\\.|[^\'])*\'|\S+', text)
        ]


def _is_moe_model(reg_m: dict) -> bool:
    if _i(reg_m.get("expert_count")) > 0:
        return True
    arch = str(reg_m.get("architecture") or "").lower()
    if re.search(r"(moe|mixtral|deepseek2|jamba|granitemoe|phimoe|gpt-oss|qwen\w*exp)", arch):
        return True
    name = " ".join(
        str(reg_m.get(k) or "")
        for k in ("id", "family_key", "path", "display_name")
    ).lower()
    return bool(
        re.search(
            r"(?:^|[-_./ ])(?:moe|mixtral|deepseek[-_]?v[23]|qwen\d*[-_]?moe)(?:$|[-_./ ])",
            name,
        )
        or re.search(r"(?:^|[-_./ ])a\d+(?:\.\d+)?b(?:$|[-_./ ])", name)
    )


def _system_ram_gib():
    try:
        snap = core.meminfo_snapshot()
        if snap.get("total"):
            return round(snap["total"] / (1024 ** 3), 2)
    except Exception:
        pass
    return None


def _system_ram_available_gib():
    try:
        snap = core.meminfo_snapshot()
        avail = snap.get("available")
        if avail is None:
            avail = snap.get("free")
        if avail is not None:
            return round(max(0, int(avail)) / (1024 ** 3), 2)
    except Exception:
        pass
    return None


def _parse_extra_load_flags(extra_flags: str, gpu_layers: int, n_cpu_moe: int, block_count: int = 0) -> dict:
    """Extract memory-relevant GPU/MoE CPU-offload flags from Extra Flags."""
    tokens = _split_extra_flags(extra_flags)
    out = {
        "gpu_layers": gpu_layers,
        "n_cpu_moe": n_cpu_moe,
        "cpu_moe_flag": False,
        "cpu_expert_override": False,
        "reasons": [],
    }

    def parse_override_tensor(value: str):
        val = str(value or "").strip()
        if "=" not in val:
            return
        pattern, target = val.rsplit("=", 1)
        target_clean = target.strip().upper()
        if not (
            target_clean == "CPU"
            or target_clean.startswith("CPU:")
            or target_clean.startswith("CPU,")
        ):
            return
        pat_l = pattern.strip().lower()
        # Only expert/MoE tensors trigger the MoE CPU-offload estimate; dense
        # ffn_up/ffn_down overrides are a different (non-MoE) memory pattern.
        if any(k in pat_l for k in ("exps", "expert", "moe")):
            out["cpu_expert_override"] = True
            out["reasons"].append(f"-ot {val}")

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("-ngl", "--n-gpu-layers", "--gpu-layers"):
            if i + 1 < len(tokens):
                try:
                    out["gpu_layers"] = max(0, min(999, int(float(tokens[i + 1]))))
                except Exception:
                    pass
            i += 2
            continue
        if tok.startswith("--n-gpu-layers=") or tok.startswith("--gpu-layers="):
            try:
                out["gpu_layers"] = max(
                    0, min(999, int(float(tok.split("=", 1)[1])))
                )
            except Exception:
                pass
            i += 1
            continue
        if tok == "--n-cpu-moe":
            if i + 1 < len(tokens):
                try:
                    n = max(0, min(1024, int(float(tokens[i + 1]))))
                    out["n_cpu_moe"] = n
                    if n > 0:
                        out["reasons"].append(f"--n-cpu-moe {n}")
                    i += 2
                    continue
                except Exception:
                    pass
            # Dangling/duplicate flag with no numeric value: ignore it without
            # swallowing the following flag (e.g. `--n-cpu-moe --jinja`).
            i += 1
            continue
        if tok.startswith("--n-cpu-moe="):
            try:
                n = max(0, min(1024, int(float(tok.split("=", 1)[1]))))
                out["n_cpu_moe"] = n
                if n > 0:
                    out["reasons"].append(f"--n-cpu-moe {n}")
            except Exception:
                pass
            i += 1
            continue
        if tok in ("--cpu-moe", "-cmoe"):
            out["cpu_moe_flag"] = True
            out["n_cpu_moe"] = max(out["n_cpu_moe"], block_count or 99)
            out["reasons"].append(tok)
            i += 1
            continue
        if tok in ("-ot", "--override-tensor", "--override-tensor-draft"):
            if i + 1 < len(tokens):
                parse_override_tensor(tokens[i + 1])
            i += 2
            continue
        if tok.startswith("--override-tensor=") or tok.startswith(
            "--override-tensor-draft="
        ):
            parse_override_tensor(tok.split("=", 1)[1])
            i += 1
            continue
        i += 1
    return out


def _hardware_mem_snapshot() -> dict:
    """Read fresh GPU/RAM capacity and free memory for estimate comparisons."""
    gpu = gpu_info()
    gpu_entry = gpu[0] if isinstance(gpu, list) and gpu and isinstance(gpu[0], dict) else {}
    try:
        gpu_total_mib = float(gpu_entry.get("mem_total") or 0)
    except Exception:
        gpu_total_mib = 0.0
    free_raw = gpu_entry.get("mem_free")
    try:
        gpu_free_mib = float(free_raw) if free_raw is not None else None
    except Exception:
        gpu_free_mib = None
    gpu_total_gib = round(gpu_total_mib / 1024, 2) if gpu_total_mib > 0 else None
    gpu_free_gib = (
        round(max(0.0, gpu_free_mib) / 1024, 2)
        if gpu_total_mib > 0 and gpu_free_mib is not None
        else None
    )
    gpu_used_gib = (
        round(max(0.0, gpu_total_gib - gpu_free_gib), 2)
        if gpu_total_gib is not None and gpu_free_gib is not None
        else None
    )
    system_ram_gib = _system_ram_gib()
    system_ram_available_gib = _system_ram_available_gib()
    if (
        system_ram_gib is not None
        and system_ram_available_gib is not None
        and system_ram_available_gib > system_ram_gib
    ):
        system_ram_available_gib = system_ram_gib

    if gpu_free_gib is not None:
        vram_usable_gib = max(0.0, gpu_free_gib - VRAM_RESERVE_GIB)
    elif gpu_total_gib is not None:
        vram_usable_gib = max(0.0, gpu_total_gib - VRAM_RESERVE_GIB)
    else:
        vram_usable_gib = max(0.0, VRAM_BUDGET_GIB - VRAM_RESERVE_GIB)

    if system_ram_available_gib is not None:
        ram_usable_gib = max(0.0, system_ram_available_gib - RAM_RESERVE_GIB)
    elif system_ram_gib is not None:
        ram_usable_gib = max(0.0, system_ram_gib - RAM_RESERVE_GIB)
    else:
        ram_usable_gib = max(0.0, RAM_HELPER_GIB - RAM_RESERVE_GIB)

    return {
        "gpu_total_gib": gpu_total_gib,
        "gpu_free_gib": gpu_free_gib,
        "gpu_used_gib": gpu_used_gib,
        "system_ram_gib": system_ram_gib,
        "system_ram_available_gib": system_ram_available_gib,
        "vram_usable_gib": round(vram_usable_gib, 2),
        "ram_usable_gib": round(ram_usable_gib, 2),
        "vram_reserve_gib": VRAM_RESERVE_GIB,
        "ram_reserve_gib": RAM_RESERVE_GIB,
    }


def _finalize_estimate(data: dict) -> dict:
    snap = _hardware_mem_snapshot()
    vram = data.get("vram_gib")
    ram = data.get("ram_gib")
    usable_vram = snap.get("vram_usable_gib")
    usable_ram = snap.get("ram_usable_gib")
    fits_vram = (
        bool(vram <= usable_vram + 1e-9)
        if vram is not None and usable_vram is not None
        else None
    )
    fits_ram = (
        bool(ram <= usable_ram + 1e-9)
        if ram is not None and usable_ram is not None
        else None
    )
    data.update(snap)
    data["fits_vram"] = fits_vram
    data["fits_ram"] = fits_ram
    data["vram_headroom_gib"] = (
        round(usable_vram - vram, 2)
        if vram is not None and usable_vram is not None
        else None
    )
    data["ram_headroom_gib"] = (
        round(usable_ram - ram, 2)
        if ram is not None and usable_ram is not None
        else None
    )
    if not data.get("error") and vram is not None:
        total_layers = _i(data.get("total_layers"))
        gpu_layers = _i(data.get("gpu_layers"))
        gpu_frac = _f(data.get("gpu_offload_fraction"))
        if data.get("moe_cpu_offload"):
            pct = int(round((_f(data.get("moe_expert_fraction")) * 100.0)))
            layers_note = (
                f" ({_i(data.get('moe_cpu_layers'))}/{total_layers} layers)"
                if data.get("moe_cpu_layers") is not None and total_layers
                else ""
            )
            data["note"] = (
                f"MoE CPU offload{layers_note}: ย้าย routed experts ~{pct}% "
                "ไป System RAM · เหลือ attention/shared/embeddings + KV cache บน VRAM"
            )
        elif fits_vram is False:
            data["note"] = (
                f"ค่าประมาณเกิน VRAM ที่ใช้ได้ ({usable_vram:.1f} GB) — "
                "ลองลด context, ลด GPU layers หรือเปิด CPU MoE offload"
            )
        elif gpu_frac < 1.0:
            data["note"] = (
                f"GPU layers {gpu_layers}/{total_layers} — ส่วนที่เหลือคำนวณไว้ใน System RAM"
            )
        elif data.get("kv_source") == "gguf":
            data["note"] = (
                "คำนวณจาก metadata ของ GGUF (layers/heads/KV) + ขนาดไฟล์จริง"
            )
        else:
            data["note"] = (
                "ค่าประมาณจากขนาดไฟล์ GGUF + KV cache (ไม่พบ metadata heads/layers)"
            )
    return data


def estimate_model_vram(model: str, context: int, params: dict | None = None):
    ctx = max(128, min(10_000_000, int(context or 8192)))
    p = params if isinstance(params, dict) else {}

    def clamp_int(key, default, lo, hi):
        v = p.get(key, default)
        if isinstance(v, bool) or v is None or v == "":
            return default
        try:
            return max(lo, min(hi, int(float(v))))
        except Exception:
            return default

    gpu_layers_in = clamp_int("gpu_layers", 99, 0, 999)
    n_cpu_moe_in = clamp_int("n_cpu_moe", 0, 0, 1024)
    flash = str(p.get("flash_attention") or "on").strip().lower()
    if flash not in LOAD_FLASH_VALUES:
        flash = "on"
    ctk = str(p.get("cache_type_k") or "q8_0").strip().lower()
    if ctk not in LOAD_CACHE_TYPES:
        ctk = "q8_0"
    ctv = str(p.get("cache_type_v") or "q8_0").strip().lower()
    if ctv not in LOAD_CACHE_TYPES:
        ctv = "q8_0"
    extra_raw = str(p.get("extra_flags") or "").strip()[:2000]
    extra_norm, dot_fixed = normalize_extra_flags_dots(extra_raw)
    reg_m = registry_model(model) or {}
    if not reg_m and str(model).startswith("strata-"):
        cand = _strata_native_registry_model(str(model))
        if cand:
            reg_m = _strata_native_model_meta(cand)
    meta = _estimate_meta_for_reg(reg_m)
    block_count = _meta_int(meta, "block_count") or _meta_int(reg_m, "block_count")
    aux_overhead, aux_items = _aux_overhead_detail(reg_m)
    selected_aux = reg_m.get("aux_selected") if isinstance(reg_m.get("aux_selected"), dict) else {}
    draft_enabled = bool(
        isinstance(selected_aux.get("draft"), dict)
        and selected_aux["draft"].get("enabled")
        and selected_aux["draft"].get("path")
    )
    vision_enabled = bool(
        isinstance(selected_aux.get("vision"), dict)
        and selected_aux["vision"].get("enabled")
        and selected_aux["vision"].get("path")
    )
    extra_info = _parse_extra_load_flags(
        extra_norm, gpu_layers_in, n_cpu_moe_in, block_count
    )
    gpu_layers = extra_info["gpu_layers"]
    n_cpu_moe = extra_info["n_cpu_moe"]

    key = json.dumps(
        {
            "model": model,
            "ctx": ctx,
            "gpu_layers": gpu_layers,
            "n_cpu_moe": n_cpu_moe,
            "flash": flash,
            "ctk": ctk,
            "ctv": ctv,
            "extra": extra_norm,
            "size": reg_m.get("size_bytes"),
            "blocks": block_count,
            "experts": meta.get("expert_count", reg_m.get("expert_count")),
            "meta": {k: meta.get(k) for k in sorted(_GGUF_ESTIMATE_SUFFIX_FIELDS.values())},
            "aux": [(i.get("kind"), i.get("path"), i.get("overhead_gib")) for i in aux_items],
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    now = time.time()
    with _estimate_lock:
        hit = _estimate_cache.get(key)
        if hit and now - hit["t"] < 900:
            return _finalize_estimate(dict(hit["data"]))

    data = {
        "model": model,
        "context_length": ctx,
        "gpu_gib": None,
        "vram_gib": None,
        "ram_gib": None,
        "estimated_ram_gib": None,
        "total_gib": None,
        "source": "heuristic",
        "gpu_layers": gpu_layers,
        "n_cpu_moe": n_cpu_moe,
        "flash_attention": flash,
        "cache_type_k": ctk,
        "cache_type_v": ctv,
        "extra_flags": extra_norm,
        "dot_lookalikes_fixed": dot_fixed,
        "draft_enabled": draft_enabled,
        "vision_enabled": vision_enabled,
        "aux_overhead_gib": round(aux_overhead, 3),
        "aux_overhead_items": aux_items,
        "vram_budget_gib": VRAM_BUDGET_GIB,
        "ram_budget_gib": RAM_HELPER_GIB,
    }
    if not reg_m:
        data["error"] = "ไม่พบโมเดลใน registry (ตรวจสอบชื่อหรือสแกน/resync)"
        return _finalize_estimate(data)

    size = int(reg_m.get("size_bytes") or 0)
    size_gib = size / (1024 ** 3)
    moe = _is_moe_model({**reg_m, "expert_count": meta.get("expert_count")})
    # Report the effective value after Extra Flags overrides, not just the
    # form field value.
    reasons = list(extra_info["reasons"])
    if (
        n_cpu_moe > 0
        and n_cpu_moe_in > 0
        and not any(r.startswith("--n-cpu-moe") for r in reasons)
    ):
        reasons.insert(0, f"--n-cpu-moe {n_cpu_moe}")
    cpu_moe_flag = bool(
        extra_info["cpu_moe_flag"] or extra_info["cpu_expert_override"]
    )
    cpu_moe_offload = bool(moe and (n_cpu_moe > 0 or cpu_moe_flag))
    total_layers = block_count or max(
        1, int(round((_f(reg_m.get("params_b")) or 7.0) * 3))
    )
    moe_cpu_layers = 0
    if cpu_moe_offload:
        moe_cpu_layers = (
            total_layers if cpu_moe_flag else max(0, min(total_layers, n_cpu_moe))
        )
        expert_fraction = MOE_EXPERT_FRACTION * (
            float(moe_cpu_layers) / float(max(1, total_layers))
        )
    else:
        expert_fraction = 0.0
    gpu_frac = (
        1.0
        if gpu_layers >= total_layers
        else max(0.0, min(1.0, gpu_layers / float(total_layers)))
    )
    resident_fraction = 1.0 - expert_fraction
    weights_vram = (
        size_gib * resident_fraction * gpu_frac * 1.06
    )
    weights_ram = (
        size_gib * resident_fraction * (1.0 - gpu_frac) * 1.06
        + size_gib * expert_fraction
    )
    kv_total, kv_meta = _kv_cache_estimate_gib(ctx, ctk, ctv, meta)
    kv_vram = kv_total * gpu_frac
    kv_ram = kv_total * (1.0 - gpu_frac)
    vram = weights_vram + kv_vram + aux_overhead
    ram = weights_ram + kv_ram
    total = vram + ram
    data.update(
        {
            "gpu_gib": round(vram, 2),
            "vram_gib": round(vram, 2),
            "ram_gib": round(ram, 2),
            "estimated_ram_gib": round(ram, 2),
            "total_gib": round(total, 2),
            "size_gib": round(size_gib, 2),
            "params_string": reg_m.get("params_string"),
            "quantization": (reg_m.get("quantization") or {}).get("name")
            or reg_m.get("quant"),
            "flags": reg_m.get("flags"),
            "config_context_length": reg_m.get("context_length"),
            "max_context_length": reg_m.get("max_context_length"),
            "moe": moe,
            "moe_cpu_offload": cpu_moe_offload,
            "moe_offload_reasons": reasons,
            "moe_expert_fraction": round(expert_fraction, 2) if moe else 0.0,
            "moe_cpu_layers": moe_cpu_layers if cpu_moe_offload else 0,
            "gpu_offload_fraction": round(gpu_frac, 3),
            "total_layers": total_layers,
            "weights_vram_gib": round(weights_vram, 2),
            "weights_ram_gib": round(weights_ram, 2),
            "kv_gib": round(kv_total, 2),
            "kv_vram_gib": round(kv_vram, 2),
            "kv_ram_gib": round(kv_ram, 2),
            **kv_meta,
        }
    )
    with _estimate_lock:
        if len(_estimate_cache) > 300:
            _estimate_cache.clear()
        _estimate_cache[key] = {"t": now, "data": dict(data)}
    return _finalize_estimate(data)


# --------------------------------------------------------------------------
# quick benchmark
# --------------------------------------------------------------------------
def read_benchmarks():
    data = read_json(BENCH_FILE, []) or []
    return data if isinstance(data, list) else []


def run_benchmark(model: str, prompt: str | None = None, max_tokens: int = 220):
    prompt = (
        prompt
        or "Explain in about 6 sentences why the sky is blue, then give one short summary sentence."
    )
    try:
        max_tokens = max(32, min(2048, int(max_tokens)))
    except Exception:
        max_tokens = 220
    route = model_backend_route(model)
    if not route.get("ok"):
        return {
            "ok": False,
            "error": str(route.get("error") or "backend unavailable")[:500],
            "model": model,
            "backend": route.get("backend") or "strata",
            "state": route.get("state") or "error",
            "port": route.get("port"),
            "url": route.get("url"),
            "elapsed_seconds": 0.0,
        }
    base = route.get("base") or LLAMA_SWAP
    route_model = str(route.get("model") or model)
    is_strata = route.get("backend") == "strata"
    peak = {"mib": 0.0}
    stop = threading.Event()

    def sampler():
        while not stop.is_set():
            try:
                g = gpu_info()
                used = float((g[0].get("mem_used") if g else 0) or 0)
                peak["mib"] = max(peak["mib"], used)
            except Exception:
                pass
            time.sleep(0.2)

    was_loaded = False
    if is_strata:
        was_loaded = bool(route.get("already_running"))
    else:
        try:
            _rcode, running_before, _rraw = llama_running(timeout=5)
            was_loaded = any(
                isinstance(r, dict)
                and (r.get("model") or r.get("id")) in (model, route_model)
                for r in running_before
            )
        except Exception:
            was_loaded = False
    request_body = {
        "model": route_model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.2,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    th = threading.Thread(target=sampler, daemon=True)
    th.start()
    started = time.time()
    usage = {}
    timings = {}
    first_token_at = None
    last_token_at = None
    stream_parts = 0
    preview_parts: list[str] = []
    error_text = None
    try:
        req = Request(
            base + "/v1/chat/completions",
            data=json.dumps(request_body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
            method="POST",
        )
        try:
            upstream = urlopen(req, timeout=900)
        except HTTPError as e:
            try:
                raw = e.read()
                obj = json.loads(raw) if raw else {}
            except Exception:
                obj = {}
            err = obj.get("error") if isinstance(obj, dict) else None
            if isinstance(err, dict):
                err = err.get("message") or json.dumps(err, ensure_ascii=False)
            error_text = str(err or f"HTTP {e.code}")[:500]
            upstream = None
        except Exception as e:
            error_text = str(e)[:500]
            upstream = None
        if upstream is not None:
            with upstream:
                while True:
                    raw_line = upstream.readline()
                    if not raw_line:
                        break
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(raw)
                    except Exception:
                        continue
                    if not isinstance(chunk, dict):
                        continue
                    if chunk.get("error"):
                        err = chunk.get("error")
                        error_text = str(
                            err.get("message") if isinstance(err, dict) else err
                        )[:500]
                        continue
                    if isinstance(chunk.get("usage"), dict):
                        usage = chunk["usage"] or {}
                    if isinstance(chunk.get("timings"), dict):
                        timings = chunk["timings"] or {}
                    choices = chunk.get("choices") or []
                    if not choices or not isinstance(choices[0], dict):
                        continue
                    choice = choices[0]
                    delta = choice.get("delta") or {}
                    if not isinstance(delta, dict):
                        delta = {}
                    text_bits = []
                    content = delta.get("content")
                    if isinstance(content, str) and content:
                        text_bits.append(content)
                    reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                    if isinstance(reasoning, str) and reasoning:
                        text_bits.append(reasoning)
                    content_txt = choice.get("text")
                    if isinstance(content_txt, str) and content_txt:
                        text_bits.append(content_txt)
                    parts = _openai_choice_token_parts(choice)
                    if parts:
                        stream_parts += parts
                        now_t = time.time()
                        if first_token_at is None:
                            first_token_at = now_t
                        last_token_at = now_t
                        if len(preview_parts) < 400:
                            preview = "".join(text_bits)
                            if preview:
                                preview_parts.append(preview[: 400 - sum(len(x) for x in preview_parts)])
    finally:
        stop.set()
    ended_at = time.time()
    elapsed = round(ended_at - started, 3)
    if error_text:
        return {
            "ok": False,
            "error": error_text[:500],
            "model": model,
            "backend": "strata" if is_strata else "llama-swap",
            "elapsed_seconds": elapsed,
        }
    preview = "".join(preview_parts)[:400]
    prompt_n = _i(usage.get("prompt_tokens")) or _i(timings.get("prompt_n"))
    out_n = (
        _i(usage.get("completion_tokens"))
        or _i(timings.get("predicted_n"))
        or stream_parts
    )
    prompt_ms = _f(timings.get("prompt_ms"))
    pred_ms = _f(timings.get("predicted_ms"))
    predicted_n = _i(timings.get("predicted_n")) or (
        out_n if pred_ms > 0 else 0
    )
    load_time = None
    if not was_loaded and (prompt_ms or pred_ms):
        load_time = round(
            max(0.0, elapsed - (prompt_ms + pred_ms) / 1000.0), 3
        )
    ttft = None
    if first_token_at is not None:
        ttft = round(max(0.0, first_token_at - started), 3)
    elif prompt_ms > 0:
        ttft = round((load_time or 0.0) + prompt_ms / 1000.0, 3)
    tps = core.final_generation_tps(
        out_n,
        predicted_per_second=timings.get("predicted_per_second"),
        predicted_n=timings.get("predicted_n"),
        predicted_ms=pred_ms,
        first_token_ts=first_token_at,
        end_ts=ended_at,
        ttft=ttft,
        total_time=elapsed,
    ) or 0.0
    comp_details = usage.get("completion_tokens_details") or {}
    record = {
        "ok": True,
        "model": model,
        "backend": "strata" if is_strata else "llama-swap",
        "ts": time.time(),
        "elapsed_seconds": elapsed,
        "ttft": ttft,
        "tps": round(tps, 2) if tps else None,
        "avg_decode_tok_s": round(tps, 2) if tps else None,
        "prompt_tps": round(_f(timings.get("prompt_per_second")), 2)
        if timings.get("prompt_per_second")
        else None,
        "input_tokens": prompt_n,
        "output_tokens": out_n,
        "reasoning_tokens": _i(comp_details.get("reasoning_tokens")) or None,
        "load_time": load_time,
        "peak_vram_mib": round(peak["mib"], 1) if peak["mib"] else None,
        "preview": preview,
    }
    items = read_benchmarks()
    items.insert(0, record)
    write_json(BENCH_FILE, items[:200])
    return record


# --------------------------------------------------------------------------
# model deletion
# --------------------------------------------------------------------------
def _dir_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def _safe_delete_file(path: str, allowed_exts: tuple[str, ...], label: str = "โมเดล") -> tuple[str, int]:
    """Validate one exact regular model file inside MODEL_ROOTS for deletion."""
    if not path:
        raise ValueError(f"ไม่พบพาธไฟล์{label}บนดิสก์")
    if os.path.islink(path):
        raise ValueError(
            f"{label}นี้เป็น symlink — ระบบลบอัตโนมัติเฉพาะไฟล์ปกติ (ไม่ลบ symlink หรือไฟล์เป้าหมาย)"
        )
    real = os.path.realpath(path)
    if not real or not os.path.isfile(real):
        raise ValueError(f"ไม่พบไฟล์{label}บนดิสก์")
    if os.path.isdir(real):
        raise ValueError("พาธเป็นโฟลเดอร์ — ไม่ลบโฟลเดอร์แบบ recursive")
    if not real.lower().endswith(allowed_exts):
        raise ValueError(
            f"ไฟล์{label}ไม่ใช่ {' / '.join(allowed_exts)} — ยกเลิก"
        )
    if real.startswith("/var/lib/ollama/") or "/ollama/" in real:
        raise ValueError(
            f"{label}นี้อยู่ใต้ /var/lib/ollama — ไม่ลบอัตโนมัติเพื่อความปลอดภัย"
        )
    allowed = False
    for root in MODEL_ROOTS:
        root_real = os.path.realpath(root)
        if real.startswith(root_real + os.sep):
            allowed = True
            break
    if not allowed:
        raise ValueError(f"พาธ{label}อยู่นอกโฟลเดอร์โมเดลที่อนุญาต")
    return real, int(os.path.getsize(real))


def delete_model(model_key: str, part: str | None = None):
    """Delete one exact registry GGUF / sharded set / .strata file.

    When ``part`` is given for a sharded GGUF set, only that one split part is
    removed (useful from the hidden split-part list).  Otherwise a sharded set
    is removed together as before.  Symlinked models are always refused.
    """
    model_key = str(model_key or "").strip()
    if not model_key:
        raise ValueError("model is required")
    if model_key.startswith("strata-") and _strata_native_registry_model(model_key):
        raise ValueError(
            "โมเดลนี้เป็นโมเดลของ Strata (strata-*.json) — ไม่สามารถลบผ่าน Dashboard ได้"
        )
    _rcode, running, _rraw = llama_running(timeout=10)
    if any(
        isinstance(r, dict) and (r.get("model") == model_key or r.get("id") == model_key)
        for r in running
    ):
        raise ValueError("โมเดลนี้กำลังโหลดอยู่ — กด Unload ก่อนลบ")
    entry = registry_model(model_key)
    if not entry:
        reg = load_registry()
        for sf in reg.get("strata_files") or []:
            if isinstance(sf, dict) and model_key in (
                sf.get("id"),
                sf.get("key"),
            ):
                entry = sf
                break
    if not entry:
        for sf in _merged_strata_files(load_registry()):
            if model_key in (sf.get("id"), sf.get("key")):
                entry = sf
                break
    if not entry:
        raise ValueError("ไม่พบโมเดลนี้ใน registry ของ llama-swap")
    link_path = str(entry.get("link_path") or "")
    if bool(entry.get("is_symlink")) or (bool(link_path) and os.path.islink(link_path)):
        raise ValueError(
            "โมเดลนี้เป็น symlink — ระบบลบอัตโนมัติเฉพาะไฟล์ปกติ "
            "(ไม่ลบ symlink หรือไฟล์เป้าหมาย)"
        )
    # Sharded GGUF set: optionally remove one exact part, otherwise all parts.
    if entry.get("sharded") and part:
        part_ref = str(part).strip()
        part_ref_base = os.path.basename(part_ref.replace("\\", "/"))
        target = None
        for p in entry.get("shard_parts") or []:
            if not isinstance(p, dict):
                continue
            candidates = {
                str(p.get("name") or ""),
                str(p.get("path") or ""),
                str(p.get("link_path") or ""),
                os.path.basename(str(p.get("path") or "")),
                os.path.basename(str(p.get("link_path") or "")),
            }
            if part_ref in candidates or part_ref_base in candidates:
                target = p
                break
        if not target:
            raise ValueError("ไม่พบส่วน GGUF ที่ระบุในชุดไฟล์นี้")
        if not target.get("exists"):
            raise ValueError("ไม่พบไฟล์ส่วนนี้บนดิสก์")
        if target.get("is_symlink"):
            raise ValueError("ไฟล์ส่วนนี้เป็น symlink — ไม่ลบอัตโนมัติ")
        link_p = str(target.get("link_path") or target.get("path") or "")
        if os.path.islink(link_p):
            raise ValueError("ไฟล์ส่วนนี้เป็น symlink — ไม่ลบอัตโนมัติ")
        real, size = _safe_delete_file(
            str(target.get("path") or link_p), (".gguf",), "โมเดล"
        )
        os.remove(real)
        sync = resync_llama_swap(reason=f"delete-part:{model_key}:{target.get('name')}")
        return {
            "ok": True,
            "model": model_key,
            "part": target.get("name"),
            "path": real,
            "parts_removed": 1,
            "freed_bytes": size,
            "freed_gb": round(size / (1024 ** 3), 2),
            "resync": sync,
        }
    if entry.get("sharded"):
        part_paths = [
            str(p.get("link_path") or p.get("path") or "")
            for p in (entry.get("shard_parts") or [])
            if isinstance(p, dict) and p.get("exists")
        ]
        if not part_paths:
            part_paths = [str(entry.get("path") or "")]
        verified = []
        for pp in part_paths:
            if os.path.islink(pp):
                raise ValueError("ชุดไฟล์แบบแบ่งส่วนมี symlink — ไม่ลบอัตโนมัติ")
            real, size = _safe_delete_file(pp, (".gguf",), "โมเดล")
            verified.append((real, size))
        freed = sum(size for _real, size in verified)
        removed = []
        for real, _size in verified:
            os.remove(real)
            removed.append(real)
        try:
            cfg_path = model_config_path(model_key)
            if os.path.isfile(cfg_path):
                os.remove(cfg_path)
        except Exception:
            pass
        sync = resync_llama_swap(reason=f"delete:{model_key}")
        return {
            "ok": True,
            "model": model_key,
            "path": removed[0] if removed else "",
            "paths": removed,
            "parts_removed": len(removed),
            "freed_bytes": freed,
            "freed_gb": round(freed / (1024 ** 3), 2),
            "resync": sync,
        }
    real_path = str(entry.get("path") or "")
    allowed_exts = (".strata",) if str(entry.get("type") or "") == "strata-file" else (".gguf",)
    linked_model_key = entry.get("model_key") or entry.get("linked_model")
    if str(entry.get("type") or "") == "strata-file":
        try:
            link_row = _strata_file_links_by_real().get(
                os.path.normcase(os.path.realpath(real_path))
            )
            if link_row and link_row.get("model_key"):
                linked_model_key = link_row["model_key"]
        except Exception:
            pass
    real, freed = _safe_delete_file(real_path, allowed_exts, "โมเดล")
    os.remove(real)
    try:
        cfg_path = model_config_path(model_key)
        if os.path.isfile(cfg_path):
            os.remove(cfg_path)
        if linked_model_key and linked_model_key != model_key:
            linked_cfg = read_json(model_config_path(linked_model_key), None)
            link = _strata_file_link_marker(linked_cfg)
            if link and os.path.normcase(os.path.realpath(str(link.get("path") or ""))) == os.path.normcase(os.path.realpath(real)):
                os.remove(model_config_path(linked_model_key))
    except Exception:
        pass
    sync = resync_llama_swap(reason=f"delete:{model_key}")
    return {
        "ok": True,
        "model": model_key,
        "path": real,
        "freed_bytes": freed,
        "freed_gb": round(freed / (1024 ** 3), 2),
        "resync": sync,
    }


def delete_auxiliary_file(body: dict):
    """Delete one hidden companion (Draft/Vision/PLE/MTP) file from the UI."""
    data = body if isinstance(body, dict) else {}
    ref = str(
        data.get("path")
        or data.get("link_path")
        or data.get("filename")
        or data.get("rel_path")
        or ""
    ).strip()
    kind_req = str(data.get("type") or "").strip().lower()
    if not ref:
        raise ValueError("path is required")
    reg = load_registry()
    ref_base = os.path.basename(ref.replace("\\", "/"))
    cands = []
    for a in reg.get("auxiliary") or []:
        if not isinstance(a, dict):
            continue
        if kind_req and str(a.get("type") or "") != kind_req:
            continue
        cands.append(a)
    # Prefer exact path/rel matches. Only fall back to a bare filename when
    # it uniquely identifies one registered companion file.
    match = None
    for a in cands:
        if ref in (a.get("path"), a.get("link_path"), a.get("rel_path")):
            match = a
            break
    if match is None:
        by_name = [a for a in cands if ref_base == a.get("filename")]
        if len(by_name) == 1:
            match = by_name[0]
    if not match:
        raise ValueError("ไม่พบไฟล์ companion นี้ใน registry — กด Resync ก่อน")
    if match.get("is_symlink") or os.path.islink(str(match.get("link_path") or "")):
        raise ValueError("ไฟล์ companion เป็น symlink — ไม่ลบอัตโนมัติ")
    if not is_auxiliary_filename(str(match.get("filename") or "")):
        raise ValueError("ไฟล์ไม่ใช่ companion — ยกเลิก")
    real, freed = _safe_delete_file(str(match.get("path") or ""), (".gguf",), "companion")
    os.remove(real)
    sync = resync_llama_swap(reason=f"delete-aux:{match.get('filename')}")
    return {
        "ok": True,
        "type": match.get("type"),
        "filename": match.get("filename"),
        "path": real,
        "freed_bytes": freed,
        "freed_gb": round(freed / (1024 ** 3), 2),
        "resync": sync,
    }


# --------------------------------------------------------------------------
# backup / restore
# --------------------------------------------------------------------------
def collect_backup():
    configs = {}
    try:
        for root, _dirs, files in os.walk(MODEL_CONFIG_DIR):
            for f in files:
                if not f.endswith(".json"):
                    continue
                full = os.path.join(root, f)
                rel = os.path.relpath(full, MODEL_CONFIG_DIR)
                configs[rel] = read_json(full, {})
    except Exception:
        pass
    backup_keys = []
    for k in _gateway_state["keys"]:
        # Hashes are needed to restore keys; plaintext tokens and secrets are not.
        backup_keys.append(
            {
                "id": k["id"],
                "name": k["name"],
                "prefix": k["prefix"],
                "hash": k["hash"],
                "scope": k["scope"],
                "created_at": k["created_at"],
                "last_used": k.get("last_used"),
                "requests": int(k.get("requests") or 0),
            }
        )
    keys_state = {
        "api_enabled": _gateway_state["api_enabled"],
        "require_key": _gateway_state["require_key"],
        "keys": backup_keys,
    }
    data = {
        "version": 3,
        "exported_at": time.time(),
        "secrets_included": False,
        "presets": load_presets(),
        "gateway": keys_state,
        "model_configs": configs,
        "llama_swap": {
            "backend": "llama-swap",
            "url": LLAMA_SWAP,
            "config_path": llama_swap_config_path(),
            "registry_path": llama_swap_registry_path(),
            "runtime": LLAMA_SWAP_RUNTIME,
        },
        "idle": idle_settings(),
        "benchmarks": read_json(BENCH_FILE, []) or [],
    }
    return _scrub_secrets(data)


def restore_backup(data: dict):
    if not isinstance(data, dict):
        raise ValueError("backup must be a JSON object")
    summary = {}
    if isinstance(data.get("presets"), list):
        save_presets(data["presets"])
        summary["presets"] = len(data["presets"])
    gw = data.get("gateway")
    if isinstance(gw, dict):
        keys = gw.get("keys")
        if isinstance(keys, list):
            with _state_lock:
                existing = {k["id"]: dict(k) for k in _gateway_state["keys"]}
            clean = []
            for k in keys:
                if not isinstance(k, dict) or not k.get("id") or not k.get("hash"):
                    continue
                entry = {
                    "id": str(k.get("id"))[:80],
                    "name": str(k.get("name") or "key")[:80],
                    "prefix": str(k.get("prefix") or "lmsd_…")[:24],
                    "hash": str(k.get("hash")),
                    "scope": "full" if k.get("scope") == "full" else "chat",
                    "created_at": float(k.get("created_at") or time.time()),
                    "last_used": k.get("last_used"),
                    "requests": int(k.get("requests") or 0),
                }
                prev = existing.get(entry["id"])
                if prev and prev.get("hash") == entry["hash"] and prev.get("token"):
                    entry["token"] = prev["token"]
                clean.append(entry)
            with _state_lock:
                _gateway_state["keys"] = clean
                if "api_enabled" in gw:
                    _gateway_state["api_enabled"] = bool(gw.get("api_enabled"))
                if "require_key" in gw:
                    _gateway_state["require_key"] = bool(gw.get("require_key"))
            save_gateway_state()
            summary["api_keys"] = len(clean)
    configs = data.get("model_configs")
    if isinstance(configs, dict):
        count = 0
        for rel, cfg in configs.items():
            rel = str(rel).replace("\\", "/")
            parts = [p for p in rel.split("/") if p]
            if not parts or ".." in parts or not rel.endswith(".json"):
                continue
            path = os.path.join(MODEL_CONFIG_DIR, *parts)
            real = os.path.realpath(path)
            base = os.path.realpath(MODEL_CONFIG_DIR)
            if not real.startswith(base + os.sep):
                continue
            write_json(path, cfg)
            count += 1
        summary["model_configs"] = count
        if count:
            try:
                summary["resync"] = resync_llama_swap(reason="restore-backup")
            except Exception as e:
                summary["resync"] = {"ok": False, "error": str(e)}
    # llama-swap config is generated by llama-swap-scan/resync; generated
    # backend config keys in legacy backups are intentionally ignored.
    if isinstance(data.get("llama_swap"), dict):
        summary["llama_swap"] = "skipped (generated config)"
    idle = data.get("idle")
    if isinstance(idle, dict):
        save_idle_settings(idle.get("enabled"), idle.get("minutes"))
        summary["idle"] = True
    bench = data.get("benchmarks")
    if isinstance(bench, list):
        write_json(BENCH_FILE, bench[:200])
        summary["benchmarks"] = len(bench[:200])
    return summary


# --------------------------------------------------------------------------
# config backup / restore (.zip bundle; never contains key hash/token)
# --------------------------------------------------------------------------
CONFIG_BACKUP_MAX_BYTES = max(
    256 * 1024, env_int("DASHBOARD_CONFIG_BACKUP_MAX_BYTES", 8 * 1024 * 1024)
)
CONFIG_ARCHIVE_MAX_ENTRIES = 1000
CONFIG_ARCHIVE_MAX_FILE_BYTES = 2 * 1024 * 1024
CONFIG_ARCHIVE_MAX_TOTAL_BYTES = 16 * 1024 * 1024
CONFIG_BACKUP_MAX_FILES = 500
CONFIG_RESTORE_MAX_PRESETS = 500


def _config_key_meta(k: dict) -> dict:
    return {
        "id": k["id"],
        "name": k["name"],
        "prefix": k.get("prefix") or "",
        "scope": k.get("scope") or "chat",
        "created_at": k.get("created_at"),
        "last_used": k.get("last_used"),
        "requests": int(k.get("requests") or 0),
    }


def _safe_zip_member_name(name: str) -> str:
    raw = str(name or "").replace("\\", "/")
    if raw.startswith("/") or re.search(r"[\x00-\x1f]", raw):
        raise ValueError("ชื่อไฟล์ใน zip ไม่ปลอดภัย")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise ValueError("ชื่อไฟล์ใน zip ไม่ปลอดภัย")
    return "/".join(parts)


def build_config_backup_zip():
    """Build a single .zip config backup (no secrets/hashes/tokens inside)."""
    entries = {}
    presets = load_presets()
    entries["presets.json"] = json.dumps(
        {"presets": presets}, ensure_ascii=False, indent=2
    )
    key_meta = [_config_key_meta(k) for k in _gateway_state["keys"]]
    entries["api-keys.json"] = json.dumps(
        {"keys": key_meta}, ensure_ascii=False, indent=2
    )
    settings_payload = {
        "idle": idle_settings(),
        "benchmarks": read_json(BENCH_FILE, []) or [],
        "gateway": {
            "api_enabled": bool(_gateway_state["api_enabled"]),
            "require_key": bool(_gateway_state["require_key"]),
        },
    }
    entries["settings.json"] = json.dumps(
        settings_payload, ensure_ascii=False, indent=2
    )
    cfg_count = 0
    cfg_total = 0
    try:
        for root, dirs, names in os.walk(MODEL_CONFIG_DIR, followlinks=False):
            dirs.sort()
            names.sort()
            for fname in names:
                if not fname.endswith(".json"):
                    continue
                if cfg_count >= CONFIG_BACKUP_MAX_FILES:
                    break
                full = os.path.join(root, fname)
                if os.path.islink(full) or not os.path.isfile(full):
                    continue
                rel = os.path.relpath(full, MODEL_CONFIG_DIR).replace(os.sep, "/")
                parts = [p for p in rel.split("/") if p]
                if not parts or ".." in parts:
                    continue
                try:
                    if os.path.getsize(full) > CONFIG_ARCHIVE_MAX_FILE_BYTES:
                        continue
                except OSError:
                    continue
                cfg = read_json(full, None)
                if not isinstance(cfg, dict):
                    continue
                text = json.dumps(cfg, ensure_ascii=False, indent=2)
                size = len(text.encode("utf-8"))
                if cfg_total + size > CONFIG_ARCHIVE_MAX_TOTAL_BYTES // 2:
                    continue
                member = "model-configs/" + "/".join(parts)
                entries[member] = text
                cfg_total += size
                cfg_count += 1
    except Exception:
        pass
    manifest = {
        "format": "local-ai-config-backup",
        "version": 1,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "secrets_included": False,
        "counts": {
            "presets": len(presets),
            "api_keys": len(key_meta),
            "model_configs": cfg_count,
        },
        "files": ["manifest.json"] + sorted(entries),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for name in sorted(entries):
            zf.writestr(name, entries[name])
    return buf.getvalue(), manifest


def restore_config_zip(raw: bytes):
    """Validate and apply a config backup .zip; key hashes/tokens never change."""
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        raise ValueError("ไม่มีไฟล์ zip")
    if len(raw) > CONFIG_BACKUP_MAX_BYTES:
        raise ValueError("ไฟล์ backup ใหญ่เกินกำหนด")
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw), "r")
    except zipfile.BadZipFile:
        raise ValueError("ไฟล์ .zip ไม่ถูกต้อง")
    except Exception as e:
        raise ValueError(f"อ่านไฟล์ .zip ไม่ได้: {e}")
    entries = {}
    total = 0
    allowed_names = {
        "manifest.json",
        "presets.json",
        "api-keys.json",
        "settings.json",
    }
    with zf:
        infos = zf.infolist()
        if len(infos) > CONFIG_ARCHIVE_MAX_ENTRIES:
            raise ValueError("ไฟล์ zip มีจำนวนไฟล์มากเกินกำหนด")
        for info in infos:
            if info.is_dir():
                continue
            rel = _safe_zip_member_name(info.filename)
            if rel not in allowed_names and not (
                rel.startswith("model-configs/") and rel.endswith(".json")
            ):
                continue
            if info.file_size > CONFIG_ARCHIVE_MAX_FILE_BYTES:
                raise ValueError(f"ไฟล์ใน zip ใหญ่เกินกำหนด: {rel}")
            total += int(info.file_size or 0)
            if total > CONFIG_ARCHIVE_MAX_TOTAL_BYTES:
                raise ValueError("ข้อมูลใน zip ใหญ่เกินกำหนด")
            try:
                entries[rel] = zf.read(info)
            except Exception:
                raise ValueError(f"อ่านไฟล์ใน zip ไม่สำเร็จ: {rel}")
    manifest_raw = entries.get("manifest.json")
    if not manifest_raw:
        raise ValueError("ไม่พบ manifest.json ในไฟล์ backup")
    try:
        manifest = json.loads(manifest_raw.decode("utf-8"))
    except Exception:
        raise ValueError("manifest.json ไม่ถูกต้อง")
    if not isinstance(manifest, dict) or manifest.get("format") != "local-ai-config-backup":
        raise ValueError("ไม่ใช่ไฟล์ Config Backup ของแดชบอร์ดนี้")
    try:
        version = int(manifest.get("version") or 0)
    except Exception:
        version = 0
    if version != 1:
        raise ValueError("ไม่รองรับเวอร์ชันไฟล์ backup นี้")

    # ---- validate everything before applying any changes ----
    parsed_presets = None
    if "presets.json" in entries:
        try:
            pdata = json.loads(entries["presets.json"].decode("utf-8"))
        except Exception:
            raise ValueError("presets.json ไม่ถูกต้อง")
        plist = pdata.get("presets") if isinstance(pdata, dict) else pdata
        if not isinstance(plist, list):
            raise ValueError("presets.json ต้องมีรายการ presets")
        if len(plist) > CONFIG_RESTORE_MAX_PRESETS:
            raise ValueError("presets ในไฟล์ backup มากเกินกำหนด")
        parsed_presets = []
        used = set()
        for item in plist:
            if not isinstance(item, dict):
                continue
            p = _clean_preset(item)
            pid = p.get("id") or ""
            if not PRESET_ID_RE.match(pid) or pid in used:
                while True:
                    pid = "preset_" + secrets.token_hex(4)
                    if pid not in used:
                        break
                p["id"] = pid
            used.add(pid)
            parsed_presets.append(p)

    base = os.path.realpath(MODEL_CONFIG_DIR)
    parsed_configs = []
    for rel in sorted(entries):
        if not rel.startswith("model-configs/"):
            continue
        sub = rel[len("model-configs/"):]
        parts = [p for p in sub.split("/") if p]
        if not parts or ".." in parts or not parts[-1].endswith(".json"):
            continue
        try:
            cfg = json.loads(entries[rel].decode("utf-8"))
        except Exception:
            raise ValueError(f"model-config ไม่ถูกต้อง: {rel}")
        if not isinstance(cfg, dict):
            raise ValueError(f"model-config ต้องเป็น object: {rel}")
        dest = os.path.realpath(os.path.join(MODEL_CONFIG_DIR, *parts))
        if not dest.startswith(base + os.sep):
            raise ValueError("path ใน zip ไม่ปลอดภัย")
        parsed_configs.append((dest, cfg))

    parsed_key_names = None
    if "api-keys.json" in entries:
        try:
            kdata = json.loads(entries["api-keys.json"].decode("utf-8"))
        except Exception:
            raise ValueError("api-keys.json ไม่ถูกต้อง")
        klist = kdata.get("keys") if isinstance(kdata, dict) else kdata
        if not isinstance(klist, list):
            raise ValueError("api-keys.json ต้องมีรายการ keys")
        parsed_key_names = {}
        for item in klist:
            if not isinstance(item, dict):
                continue
            kid = str(item.get("id") or "").strip()[:80]
            if not kid:
                continue
            nm = str(item.get("name") or "").strip()
            if nm and len(nm) <= 60 and not re.search(r"[\x00-\x1f\x7f]", nm):
                parsed_key_names[kid] = nm

    parsed_settings = {}
    if "settings.json" in entries:
        try:
            sdata = json.loads(entries["settings.json"].decode("utf-8"))
        except Exception:
            raise ValueError("settings.json ไม่ถูกต้อง")
        if not isinstance(sdata, dict):
            raise ValueError("settings.json ต้องเป็น object")
        idle = sdata.get("idle")
        if isinstance(idle, dict):
            parsed_settings["idle"] = idle
        bench = sdata.get("benchmarks")
        if isinstance(bench, list):
            parsed_settings["benchmarks"] = bench[:200]
        gw = sdata.get("gateway")
        if isinstance(gw, dict):
            gw_clean = {}
            if isinstance(gw.get("api_enabled"), bool):
                gw_clean["api_enabled"] = gw["api_enabled"]
            if isinstance(gw.get("require_key"), bool):
                gw_clean["require_key"] = gw["require_key"]
            if gw_clean:
                parsed_settings["gateway"] = gw_clean

    # ---- apply validated changes ----
    summary = {}
    if parsed_presets is not None:
        save_presets(parsed_presets)
        summary["presets"] = len(parsed_presets)
    if parsed_configs:
        for dest, cfg in parsed_configs:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            write_json(dest, cfg)
        summary["model_configs"] = len(parsed_configs)
        try:
            summary["resync"] = resync_llama_swap(reason="config-restore")
        except Exception as e:
            summary["resync"] = {"ok": False, "error": str(e)}
    else:
        summary["model_configs"] = 0

    gateway_changed = False
    if parsed_key_names is not None:
        matched = 0
        skipped = 0
        with _state_lock:
            by_id = {k["id"]: k for k in _gateway_state["keys"]}
            for kid, nm in parsed_key_names.items():
                k = by_id.get(kid)
                if k is None:
                    skipped += 1
                    continue
                matched += 1
                if k.get("name") != nm:
                    k["name"] = nm
                    gateway_changed = True
        summary["api_keys"] = matched
        summary["api_keys_skipped"] = skipped
    if "idle" in parsed_settings:
        idle = parsed_settings["idle"]
        save_idle_settings(idle.get("enabled"), idle.get("minutes"))
        summary["idle"] = True
    if "benchmarks" in parsed_settings:
        bench = parsed_settings["benchmarks"]
        write_json(BENCH_FILE, bench)
        summary["benchmarks"] = len(bench)
    if "gateway" in parsed_settings:
        gw = parsed_settings["gateway"]
        with _state_lock:
            for key in ("api_enabled", "require_key"):
                if key in gw:
                    _gateway_state[key] = gw[key]
                    gateway_changed = True
        summary["gateway"] = True
    if gateway_changed:
        save_gateway_state()
    return summary


# --------------------------------------------------------------------------
# Hugging Face search / download manager
# --------------------------------------------------------------------------
MODEL_DOWNLOAD_EXTS = (".gguf", ".strata")
SHARD_NAME_RE = re.compile(
    r"^(?P<prefix>.+)-(?P<part>\d{5})-of-(?P<count>\d{5})(?P<ext>\.[A-Za-z0-9._-]+)$",
    re.I,
)
AUX_TOKEN_RE = re.compile(r"(?:^|[-_.])(ple|mtp)(?=[-_.]|$)", re.I)
DRAFT_PREFIXES = ("dspark-", "draft-", "eagle-", "dflash-")
DRAFT_TOKEN_RE = re.compile(r"(?:^|[-_.])(?:dspark|draft|eagle|dflash)(?=[-_.]|$)", re.I)
VISION_TOKEN_RE = re.compile(
    r"(?:^|[-_.])(?:mmproj|projector|vision|audio)(?=[-_.]|$)", re.I
)


def is_auxiliary_filename(filename: str) -> bool:
    stem = os.path.splitext(os.path.basename(str(filename or "")))[0]
    low = stem.lower()
    if low.startswith(DRAFT_PREFIXES):
        return True
    return bool(
        AUX_TOKEN_RE.search(stem)
        or DRAFT_TOKEN_RE.search(stem)
        or VISION_TOKEN_RE.search(stem)
        or "mmproj" in low
    )


def parse_shard_name(filename: str):
    m = SHARD_NAME_RE.match(os.path.basename(str(filename or "")))
    if not m:
        return None
    try:
        part = int(m.group("part"))
        count = int(m.group("count"))
    except ValueError:
        return None
    if count < 2 or part < 1 or part > count:
        return None
    return {
        "prefix": m.group("prefix"),
        "part": part,
        "count": count,
        "ext": m.group("ext"),
    }


def shard_part_path(file_path: str, part: int, count: int, info: dict | None = None) -> str:
    info = info or parse_shard_name(file_path)
    if not info:
        return file_path
    dirname = os.path.dirname(file_path)
    name = f"{info['prefix']}-{int(part):05d}-of-{int(count):05d}{info['ext']}"
    return os.path.join(dirname, name) if dirname else name


def normalize_download_url(url: str) -> str:
    """Accept Hugging Face /blob/ URLs by normalizing them to /resolve/."""
    raw = str(url or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL ต้องขึ้นต้น http:// หรือ https://")
    host = (parsed.hostname or "").lower().replace("www.", "")
    path = parsed.path
    if host in ("huggingface.co", "hf.co"):
        segments = path.split("/")
        for i, seg in enumerate(segments):
            if seg == "blob":
                segments[i] = "resolve"
                path = "/".join(segments)
                break
    return urlunparse(parsed._replace(path=path))


def hf_get(path: str, params: dict | None = None, timeout: float = 30.0):
    url = HF_API + path
    if params:
        url += "?" + urlencode(params)
    req = Request(url, headers={"User-Agent": HF_UA, "Accept": "application/json"})
    try:
        with urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except HTTPError as e:
        try:
            body = json.loads(e.read() or b"{}")
        except Exception:
            body = {"error": str(e)}
        return e.code, body
    except (URLError, TimeoutError, OSError) as e:
        return 0, {"error": str(e)}


QUANT_RE = re.compile(
    r"(IQ[0-9][A-Z0-9_]*|Q[0-9][A-Z0-9_]*|BF16|F16|FP16|F32)",
    re.IGNORECASE,
)


def _hf_quant(path: str) -> str:
    m = QUANT_RE.search(path.rsplit("/", 1)[-1])
    return m.group(1).upper() if m else ""


def hf_fit(size_bytes: int, gpu: dict | None = None):
    """Fit label based on the real GPU's total/free VRAM (NVIDIA/AMD/Intel)."""
    gb = (size_bytes or 0) / (1024 ** 3)
    if gpu is None:
        gl = gpu_info()
        gpu = gl[0] if gl else {}
    total_mib = float(gpu.get("mem_total") or 0)
    free_mib = float(gpu.get("mem_free") or 0)
    if not free_mib and total_mib:
        free_mib = max(0.0, total_mib - float(gpu.get("mem_used") or 0))
    if total_mib > 0:
        total_gib = total_mib / 1024.0
        free_gib = free_mib / 1024.0
        headroom = 1.5  # KV cache / context / display headroom
        if gb <= max(0.0, free_gib - headroom):
            return "vram", f"พอดี VRAM (ว่าง {free_gib:.1f} GB)", "good"
        ram_gib = _system_ram_gib() or 0.0
        hybrid_max = total_gib + max(0.0, ram_gib - 4.0)
        if gb <= hybrid_max:
            return (
                "hybrid",
                f"ใช้ RAM ช่วย (VRAM ว่าง {free_gib:.1f}/{total_gib:.1f} GB)",
                "warn",
            )
        return "too_large", f"ใหญ่เกิน {total_gib:.1f} GB", "bad"
    # No GPU telemetry: conservative fallback (12 GB reference card)
    if gb <= 10.5:
        return "vram", "พอดี VRAM", "good"
    if gb <= 22:
        return "hybrid", "ใช้ RAM ช่วย", "warn"
    return "too_large", "ใหญ่เกิน 12GB", "bad"


def hf_search(query: str, limit: int = 20, kind: str = "model"):
    kind = "checkpoint" if kind == "checkpoint" else "model"
    params = {
        "search": query or "",
        "filter": "text-to-image" if kind == "checkpoint" else "gguf",
        "sort": "downloads",
        "direction": -1,
        "limit": max(1, min(50, int(limit))),
    }
    code, data = hf_get("/models", params, timeout=30)
    if code != 200 or not isinstance(data, list):
        raise RuntimeError((data or {}).get("error") or f"HF HTTP {code}")
    out = []
    for m in data:
        if not isinstance(m, dict):
            continue
        mid = m.get("id")
        if not mid:
            continue
        tags = [str(t) for t in (m.get("tags") or [])]
        if kind == "model" and (
            "gguf" not in [t.lower() for t in tags] and "gguf" not in mid.lower()
        ):
            continue
        if kind == "checkpoint" and "gguf" in mid.lower():
            continue
        out.append(
            {
                "id": mid,
                "downloads": m.get("downloads") or 0,
                "likes": m.get("likes") or 0,
                "last_modified": m.get("lastModified"),
                "tags": tags[:8],
                "url": f"{HF_HOST}/{mid}",
            }
        )
    return out[: max(1, min(50, int(limit)))]


def _hf_tree_files(repo: str, timeout: float = 40.0) -> list[dict]:
    repo = (repo or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+", repo):
        raise ValueError("repo ต้องอยู่ในรูป user/name")
    params = {"recursive": "true"}
    code, data = hf_get(
        "/models/" + quote(repo, safe="/") + "/tree/main", params, timeout=timeout
    )
    if code != 200 or not isinstance(data, list):
        raise RuntimeError((data or {}).get("error") or f"HF HTTP {code}")
    return [item for item in data if isinstance(item, dict) and item.get("type") == "file"]


def _hf_discover_shard_files(repo: str, file: str) -> list[dict]:
    """Return every sibling part for a sharded GGUF path (and metadata)."""
    info = parse_shard_name(file)
    if not info or info["ext"].lower() != ".gguf":
        return [{"path": file, "size": 0}]
    expected = {}
    for idx in range(1, info["count"] + 1):
        name = shard_part_path("", idx, info["count"], info)
        expected[name] = idx
    try:
        tree = _hf_tree_files(repo)
    except Exception:
        tree = []
    by_path = {str(item.get("path") or ""): item for item in tree}
    # Match by exact expected sibling path first.
    if by_path:
        found = {}
        for idx in range(1, info["count"] + 1):
            pth = shard_part_path(file, idx, info["count"], info)
            item = by_path.get(pth)
            if item is not None:
                found[idx] = {
                    "path": pth,
                    "size": int(item.get("size") or 0),
                }
        if info["part"] in found:
            return [found[i] for i in sorted(found)]
    # Fallback: construct the deterministic sibling names.
    return [
        {"path": shard_part_path(file, idx, info["count"], info), "size": 0}
        for idx in range(1, info["count"] + 1)
    ]


def hf_repo_files(repo: str, kind: str = "model"):
    kind = "checkpoint" if kind == "checkpoint" else "model"
    repo = (repo or "").strip()
    tree = _hf_tree_files(repo)
    files = []
    gpu_list = gpu_info()
    gpu = gpu_list[0] if gpu_list else {}
    shard_groups: dict[tuple, dict] = {}
    for item in tree:
        path = str(item.get("path") or "")
        name = path.rsplit("/", 1)[-1]
        size = int(item.get("size") or 0)
        low_name = name.lower()
        # Small real-world GGUF files are often metadata/tokenizers; still
        # keep .strata and sharded GGUF parts regardless of advertised size.
        if (
            size < 1_000_000
            and not (
                kind != "checkpoint"
                and (
                    low_name.endswith(".strata")
                    or (
                        low_name.endswith(".gguf")
                        and parse_shard_name(name) is not None
                    )
                )
            )
        ):
            continue
        if kind == "checkpoint":
            # ComfyUI CheckpointLoaderSimple needs one self-contained file at
            # the repo root (diffusers component/shards must be ignored).
            if "/" in path or not name.lower().endswith(IMAGE_EXTS):
                continue
            if re.search(r"-\d{5}-of-\d{5}\.", name, re.I):
                continue
            quant = "fp32" if "fp32" in name.lower() else (
                "fp8" if "fp8" in name.lower() else "fp16"
            )
            fit, fit_label, fit_class = hf_fit(size, gpu)
            recommended = size <= 8 * 1024 ** 3
            files.append(
                {
                    "path": path,
                    "name": name,
                    "size": size,
                    "gb": round(size / (1024 ** 3), 2),
                    "quant": quant,
                    "recommended": recommended,
                    "split": False,
                    "shard_count": 1,
                    "shard_parts": [path],
                    "shard_missing": [],
                    "shard_complete": True,
                    "fit": fit,
                    "fit_label": fit_label,
                    "fit_class": fit_class,
                }
            )
            continue
        low = path.lower()
        if not (low.endswith(".gguf") or low.endswith(".strata")):
            continue
        if low.endswith(".gguf"):
            sinfo = parse_shard_name(name)
            if sinfo and sinfo["ext"].lower() == ".gguf":
                dirname = path.rsplit("/", 1)[0] if "/" in path else ""
                gkey = (dirname, sinfo["prefix"], sinfo["count"], sinfo["ext"])
                g = shard_groups.setdefault(
                    gkey,
                    {
                        "dirname": dirname,
                        "prefix": sinfo["prefix"],
                        "count": sinfo["count"],
                        "ext": sinfo["ext"],
                        "parts": {},
                    },
                )
                g["parts"][sinfo["part"]] = {"path": path, "size": size}
                continue
        quant = _hf_quant(path) if low.endswith(".gguf") else "STRATA"
        if low.endswith(".gguf") and not quant:
            quant = "GGUF"
        fit, fit_label, fit_class = hf_fit(size, gpu)
        recommended = quant == "Q4_K_M"
        files.append(
            {
                "path": path,
                "name": name,
                "size": size,
                "gb": round(size / (1024 ** 3), 2),
                "quant": quant,
                "recommended": recommended,
                "split": False,
                "shard_count": 1,
                "shard_parts": [path],
                "shard_missing": [],
                "shard_complete": True,
                "fit": fit,
                "fit_label": fit_label,
                "fit_class": fit_class,
            }
        )
    for g in shard_groups.values():
        count = int(g["count"])
        dirname = g["dirname"]
        prefix = g["prefix"]
        ext = g["ext"]
        parts = []
        missing = []
        for idx in range(1, count + 1):
            pname = f"{prefix}-{idx:05d}-of-{count:05d}{ext}"
            ppath = f"{dirname}/{pname}" if dirname else pname
            part = g["parts"].get(idx)
            if part is not None:
                parts.append(part["path"])
            else:
                missing.append(ppath)
        if not parts:
            continue
        total = sum(int(g["parts"][i]["size"]) for i in g["parts"])
        first_path = parts[0]
        synth = f"{prefix}{ext}"
        quant = _hf_quant(synth) or "GGUF"
        fit, fit_label, fit_class = hf_fit(total, gpu)
        files.append(
            {
                "path": first_path,
                "name": first_path.rsplit("/", 1)[-1],
                "size": total,
                "gb": round(total / (1024 ** 3), 2),
                "quant": quant,
                "recommended": quant == "Q4_K_M",
                "split": True,
                "shard_count": count,
                "shard_parts": parts,
                "shard_missing": missing,
                "shard_complete": not missing,
                "fit": fit,
                "fit_label": fit_label,
                "fit_class": fit_class,
            }
        )
    files.sort(key=lambda x: (x["split"], x["size"]))
    return {
        "repo": repo,
        "url": f"{HF_HOST}/{repo}",
        "files": files,
        "gpu_total_gib": round(float(gpu.get("mem_total") or 0) / 1024, 2),
        "gpu_free_gib": round(
            float(
                gpu.get("mem_free")
                if gpu.get("mem_free") is not None
                else max(0.0, float(gpu.get("mem_total") or 0) - float(gpu.get("mem_used") or 0))
            ) / 1024,
            2,
        ),
    }


_hf_jobs: dict = {}
_hf_jobs_lock = threading.Lock()
_hf_cancel: dict = {}
_hf_gen: dict = {}
_hf_locks: dict = {}
_hf_sem = threading.Semaphore(2)

# Smart download settings (free-space guard + resume/retry with backoff)
DOWNLOAD_MAX_RETRIES = max(0, env_int("DASHBOARD_DOWNLOAD_MAX_RETRIES", 5))
DOWNLOAD_RETRY_BASE_SEC = max(0.2, env_float("DASHBOARD_DOWNLOAD_RETRY_BASE_SEC", 1.5))
DOWNLOAD_RETRY_MAX_SEC = max(1.0, env_float("DASHBOARD_DOWNLOAD_RETRY_MAX_SEC", 30.0))
DOWNLOAD_SPACE_MARGIN = max(
    16 * 1024 * 1024,
    env_int("DASHBOARD_DOWNLOAD_SPACE_MARGIN_MB", 256) * 1024 * 1024,
)


def _download_progress(pos: int, total: int) -> float | None:
    if not total or total <= 0:
        return None
    return round(min(100.0, max(0.0, pos) / float(total) * 100.0), 1)


def _hf_load_jobs():
    data = read_json(HF_JOBS_FILE, {}) or {}
    jobs = data.get("jobs") if isinstance(data, dict) else data
    if not isinstance(jobs, list):
        return
    for j in jobs:
        if not isinstance(j, dict) or not j.get("job_id"):
            continue
        if j.get("status") in ("downloading", "retrying"):
            j["status"] = "paused"
        _hf_jobs[j["job_id"]] = j


def _hf_save_jobs():
    with _hf_jobs_lock:
        jobs = sorted(
            _hf_jobs.values(), key=lambda j: j.get("started_at") or 0, reverse=True
        )[:40]
        snapshot = json.loads(json.dumps(jobs))
    write_json(HF_JOBS_FILE, {"jobs": snapshot})


def _hf_update(job_id, **fields):
    with _hf_jobs_lock:
        job = _hf_jobs.get(job_id)
        if not job:
            return
        job.update(fields)
        job["updated_at"] = time.time()
        snap = dict(job)
    return snap


def hf_jobs_list():
    with _hf_jobs_lock:
        jobs = [dict(j) for j in _hf_jobs.values()]
    jobs.sort(key=lambda j: j.get("started_at") or 0, reverse=True)
    return jobs


def hf_cancel_job(job_id: str):
    with _hf_jobs_lock:
        job = _hf_jobs.get(job_id)
    if not job:
        raise ValueError("ไม่พบงานดาวน์โหลด")
    if job.get("status") in ("completed", "failed", "canceled"):
        return {"ok": True, "job": job}
    event = _hf_cancel.get(job_id)
    if event:
        event.set()
    _hf_update(job_id, status="paused", error=None)
    return {"ok": True, "job": _hf_jobs.get(job_id)}


def _job_dest(kind, repo, file):
    if kind in COMPONENT_KINDS:
        dest_dir = _comp_primary(kind)
        return dest_dir, os.path.join(dest_dir, os.path.basename(file)), os.path.realpath(dest_dir)
    root_real = os.path.realpath(MODELS_ROOT)
    if repo:
        dest_dir = os.path.join(MODELS_ROOT, *repo.split("/"))
        return dest_dir, os.path.join(dest_dir, *file.split("/")), root_real
    dest_dir = os.path.join(MODELS_ROOT, "url", "downloads")
    return dest_dir, os.path.join(dest_dir, os.path.basename(file)), root_real


def _hf_download_worker(job_id: str, repo: str, file: str, gen: int = 0):
    event = _hf_cancel.get(job_id)
    with _hf_jobs_lock:
        lock = _hf_locks.setdefault(job_id, threading.Lock())
    _hf_sem.acquire()
    lock.acquire()
    try:
        with _hf_jobs_lock:
            job = dict(_hf_jobs.get(job_id) or {})
        if not job or job.get("status") in ("canceled", "completed"):
            return
        if _hf_gen.get(job_id) != gen:
            return
        if (event is not None and event.is_set()) or _hf_is_paused(job_id):
            if _hf_gen.get(job_id) == gen:
                _hf_update(job_id, status="paused")
                _hf_save_jobs()
            return
        kind = job.get("kind") or "model"
        raw_parts = job.get("parts")
        if not isinstance(raw_parts, list) or not raw_parts:
            raw_parts = [{"file": file, "url": job.get("url") or "", "size": 0}]
        parts = []
        for rp in raw_parts:
            if not isinstance(rp, dict):
                continue
            pfile = str(rp.get("file") or file)
            purl = str(rp.get("url") or "")
            if not purl:
                purl = job.get("url") or (
                    f"{HF_HOST}/{quote(repo, safe='/')}/resolve/main/"
                    f"{quote(pfile, safe='/')}?download=true"
                )
            parts.append(
                {
                    "file": pfile,
                    "url": purl,
                    "size": int(rp.get("size") or 0),
                }
            )
        if not parts:
            raise RuntimeError("download job has no files")
        part_ctx = []
        for p in parts:
            dest_dir, final_path, root_real = _job_dest(kind, repo, p["file"])
            if not os.path.realpath(final_path).startswith(root_real + os.sep):
                raise ValueError("unsafe destination path")
            part_ctx.append(
                {
                    "dest_dir": dest_dir,
                    "final_path": final_path,
                    "root_real": root_real,
                    "part_path": final_path + ".part",
                }
            )
        part_states = []
        for p, ctx in zip(parts, part_ctx):
            final_path = ctx["final_path"]
            exists = os.path.isfile(final_path) and os.path.getsize(final_path) > 0
            fsize = os.path.getsize(final_path) if exists else 0
            part_states.append(
                {
                    "file": p["file"],
                    "url": p["url"],
                    "size": p["size"] or fsize,
                    "downloaded_bytes": fsize,
                    "status": "completed" if exists else "pending",
                    "path": final_path if exists else None,
                }
            )
        total_parts = len(parts)
        base_done = 0
        base_total = 0
        completed_parts = 0
        first_final_path = None
        has_model_file = False
        attempts = 0
        for p, ctx, state in zip(parts, part_ctx, part_states):
            final_path = ctx["final_path"]
            if str(final_path).lower().endswith(MODEL_DOWNLOAD_EXTS):
                has_model_file = True
            if first_final_path is None:
                first_final_path = final_path
            if state["status"] == "completed":
                fsize = int(state["downloaded_bytes"] or 0)
                base_done += fsize
                base_total += fsize
                completed_parts += 1
                continue
            dest_dir = ctx["dest_dir"]
            part_path = ctx["part_path"]
            os.makedirs(dest_dir, exist_ok=True)
            os.makedirs(os.path.dirname(final_path), exist_ok=True)
            purl = p["url"]
            max_attempts = DOWNLOAD_MAX_RETRIES + 1
            attempts = 0
            part_done = False
            last_exc: Exception | None = None
            part_total_hint = int(p.get("size") or 0)

            def _check_stop() -> bool:
                """Return True when this worker must stop (paused/canceled/stale)."""
                if _hf_gen.get(job_id) != gen:
                    return True
                if (event is not None and event.is_set()) or _hf_is_paused(job_id):
                    if _hf_gen.get(job_id) == gen:
                        _hf_update(job_id, status="paused", speed_bps=0, eta=None)
                        _hf_save_jobs()
                    return True
                return False

            while attempts < max_attempts and not part_done:
                if _check_stop():
                    return
                attempts += 1
                _hf_update(
                    job_id,
                    status="downloading",
                    attempts=attempts,
                    retries=max(0, attempts - 1),
                    error=None,
                    current_part=completed_parts + 1,
                    part_count=total_parts,
                    completed_parts=completed_parts,
                    parts=part_states,
                )
                try:
                    pos = os.path.getsize(part_path) if os.path.isfile(part_path) else 0
                    headers = {"User-Agent": HF_UA, "Accept-Encoding": "identity"}
                    if pos > 0:
                        headers["Range"] = f"bytes={pos}-"
                    req = Request(purl, headers=headers)
                    resp = None
                    try:
                        resp = urlopen(req, timeout=120)
                    except HTTPError as he:
                        if he.code == 416 and pos > 0:
                            cr = (he.headers.get("Content-Range") if he.headers else "") or ""
                            m = re.search(r"/(\d+)\s*$", cr)
                            if m and int(m.group(1)) == pos:
                                total = pos
                                os.replace(part_path, final_path)
                                part_done = True
                            else:
                                try:
                                    os.remove(part_path)
                                except OSError:
                                    pass
                                raise ConnectionError(
                                    "HTTP 416 partial file reset; restarting from 0"
                                )
                        else:
                            raise
                    if part_done:
                        break
                    with resp:
                        status = resp.status
                        if status not in (200, 206):
                            raise RuntimeError(f"HTTP {status}")
                        clen = int(resp.headers.get("Content-Length") or 0) or 0
                        crange = resp.headers.get("Content-Range") or ""
                        total = 0
                        mode = "ab" if (pos > 0 and status == 206) else "wb"
                        if status == 206:
                            m = re.search(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", crange)
                            if m:
                                start = int(m.group(1))
                                if start != pos:
                                    if start == 0:
                                        pos = 0
                                        mode = "wb"
                                    else:
                                        raise RuntimeError(
                                            f"unexpected Content-Range start {start} (local {pos})"
                                        )
                                total = int(m.group(3)) if m.group(3) != "*" else pos + clen
                            else:
                                total = pos + clen
                        else:
                            if pos > 0:
                                log_event(
                                    "model",
                                    f"download {job_id}: server ignored Range (HTTP 200); restarting from 0",
                                )
                                pos = 0
                                mode = "wb"
                            total = clen
                        if total:
                            core.download_space_check(
                                part_path,
                                needed_bytes=total,
                                part_bytes=pos,
                                margin_bytes=DOWNLOAD_SPACE_MARGIN,
                            )
                        resumed = pos > 0
                        total_now = base_total + (total or part_total_hint or 0)
                        _hf_update(
                            job_id,
                            status="downloading",
                            total_bytes=total_now,
                            downloaded_bytes=base_done + pos,
                            progress_pct=_download_progress(base_done + pos, total_now),
                            path=first_final_path or final_path,
                            resumed=resumed,
                            current_part=completed_parts + 1,
                            part_count=total_parts,
                            completed_parts=completed_parts,
                            parts=part_states,
                        )
                        start_t = time.time()
                        last_save = 0.0
                        last_bytes = pos
                        last_t = start_t
                        speed = 0.0
                        with open(part_path, mode) as f:
                            while True:
                                if _check_stop():
                                    return
                                chunk = resp.read(1024 * 1024)
                                if not chunk:
                                    break
                                f.write(chunk)
                                pos += len(chunk)
                                now = time.time()
                                dt = now - last_t
                                if dt >= 0.4:
                                    inst = (pos - last_bytes) / dt
                                    speed = inst if speed == 0 else (speed * 0.7 + inst * 0.3)
                                    last_bytes = pos
                                    last_t = now
                                    total_now = base_total + (total or pos)
                                    eta = (
                                        int((total - pos) / speed)
                                        if speed > 1 and total > pos
                                        else (0 if total and pos >= total else None)
                                    )
                                    _hf_update(
                                        job_id,
                                        downloaded_bytes=base_done + pos,
                                        speed_bps=round(speed, 2),
                                        eta=eta,
                                        progress_pct=_download_progress(base_done + pos, total_now),
                                        total_bytes=total_now,
                                    )
                                    if now - last_save >= 2:
                                        _hf_save_jobs()
                                        last_save = now
                        if total and pos < total:
                            raise ConnectionError(
                                f"incomplete transfer: {pos}/{total} bytes"
                            )
                        if total and pos > total:
                            raise RuntimeError(
                                f"size mismatch: wrote {pos} bytes, expected {total}"
                            )
                        os.replace(part_path, final_path)
                        part_done = True
                except Exception as e:
                    if not core.is_retryable_error(e):
                        raise
                    last_exc = e
                    if attempts >= max_attempts:
                        raise
                    delay = min(
                        DOWNLOAD_RETRY_MAX_SEC,
                        DOWNLOAD_RETRY_BASE_SEC * (2 ** (attempts - 1)),
                    )
                    log_event(
                        "model",
                        f"download {job_id} part {completed_parts + 1}/{total_parts} "
                        f"attempt {attempts}/{max_attempts} failed: {str(e)[:200]}; retry in {delay:.1f}s",
                        "WARNING",
                    )
                    _hf_update(
                        job_id,
                        status="retrying",
                        error=str(e)[:300],
                        retries=max(0, attempts - 1),
                        speed_bps=0,
                        eta=None,
                        current_part=completed_parts + 1,
                        part_count=total_parts,
                        completed_parts=completed_parts,
                        parts=part_states,
                        progress_pct=_download_progress(
                            base_done + (os.path.getsize(part_path) if os.path.isfile(part_path) else 0),
                            base_total + part_total_hint,
                        ),
                    )
                    _hf_save_jobs()
                    deadline = time.time() + delay
                    while time.time() < deadline:
                        if _check_stop():
                            return
                        time.sleep(0.2)
            if not part_done:
                raise RuntimeError(
                    f"download failed after {attempts} attempts: {last_exc}"
                )
            fsize = os.path.getsize(final_path)
            base_done += fsize
            base_total += fsize
            completed_parts += 1
            state["size"] = fsize
            state["downloaded_bytes"] = fsize
            state["status"] = "completed"
            state["path"] = final_path
            _hf_update(
                job_id,
                completed_parts=completed_parts,
                part_count=total_parts,
                parts=part_states,
                path=first_final_path or final_path,
                progress_pct=100.0 if completed_parts >= total_parts else _download_progress(base_done, base_total),
            )
            _hf_save_jobs()

        final_total = base_done
        _hf_update(
            job_id,
            status="completed",
            downloaded_bytes=final_total,
            total_bytes=final_total,
            progress_pct=100.0,
            speed_bps=0,
            eta=0,
            path=first_final_path,
            current_part=total_parts,
            part_count=total_parts,
            completed_parts=total_parts,
            parts=part_states,
            error=None,
            attempts=attempts if total_parts == 1 else int(job.get("attempts") or 0),
            retries=max(0, (attempts if total_parts == 1 else int(job.get("retries") or 0)) - 1),
            finished_at=time.time(),
        )
        _hf_save_jobs()
        log_event(
            "model",
            f"download completed job={job_id} file={file} parts={total_parts} bytes={final_total}",
        )
        if (job.get("kind") or "model") == "model" and has_model_file:
            threading.Thread(
                target=_resync_after_download,
                daemon=True,
            ).start()
    except Exception as e:
        _hf_update(job_id, status="failed", error=str(e)[:500], speed_bps=0, eta=None)
        _hf_save_jobs()
        log_event(
            "model",
            f"download failed job={job_id} file={file}: {str(e)[:300]}",
            "ERROR",
        )
    finally:
        if event is None or _hf_cancel.get(job_id) is event:
            _hf_cancel.pop(job_id, None)
        try:
            lock.release()
        except Exception:
            pass
        _hf_sem.release()


def _hf_is_paused(job_id: str) -> bool:
    with _hf_jobs_lock:
        job = _hf_jobs.get(job_id)
        return bool(job and job.get("status") in ("paused", "canceled"))


def _hf_part_url(repo: str, file: str) -> str:
    return (
        f"{HF_HOST}/{quote(repo, safe='/')}/resolve/main/"
        f"{quote(file, safe='/')}?download=true"
    )


def _hf_job_parts_for(repo: str, file: str, kind: str) -> tuple[list[dict], bool]:
    if kind == "model" and parse_shard_name(file) and str(file).lower().endswith(".gguf"):
        discovered = _hf_discover_shard_files(repo, file)
        parts = [
            {
                "file": str(item.get("path") or ""),
                "url": _hf_part_url(repo, str(item.get("path") or "")),
                "size": int(item.get("size") or 0),
            }
            for item in discovered
            if item.get("path")
        ]
        return (parts or [{"file": file, "url": _hf_part_url(repo, file), "size": 0}]), True
    return [{"file": file, "url": _hf_part_url(repo, file), "size": 0}], False


def _prep_job_parts(kind: str, repo: str, parts: list[dict]) -> tuple[list[dict], int, int, bool]:
    states = []
    total = 0
    downloaded = 0
    resumed = False
    for p in parts:
        fname = str(p.get("file") or "")
        url = str(p.get("url") or "")
        size_hint = int(p.get("size") or 0)
        _dest_dir, final_path, _root_real = _job_dest(kind, repo, fname)
        state = {
            "file": fname,
            "url": url,
            "size": size_hint,
            "downloaded_bytes": 0,
            "status": "pending",
            "path": None,
        }
        if os.path.isfile(final_path) and os.path.getsize(final_path) > 0:
            fsize = os.path.getsize(final_path)
            state.update(
                {
                    "size": fsize,
                    "downloaded_bytes": fsize,
                    "status": "completed",
                    "path": final_path,
                }
            )
            downloaded += fsize
            total += fsize
        else:
            part_path = final_path + ".part"
            if os.path.isfile(part_path):
                psize = os.path.getsize(part_path)
                state["downloaded_bytes"] = psize
                downloaded += psize
                resumed = True
            total += size_hint
        states.append(state)
    return states, total, downloaded, resumed


def _job_files_present(kind: str, repo: str, job: dict) -> bool:
    parts = job.get("parts")
    if isinstance(parts, list) and parts:
        names = [str(p.get("file") or "") for p in parts if isinstance(p, dict)]
    else:
        names = [str(job.get("file") or "")]
    if not names:
        return False
    for fname in names:
        _dest_dir, final_path, _root_real = _job_dest(kind, repo, fname)
        if not (os.path.isfile(final_path) and os.path.getsize(final_path) > 0):
            return False
    return True


def _same_hf_shard_job(j: dict, repo: str, file: str, kind: str) -> bool:
    if j.get("repo") != repo or (j.get("kind") or "model") != kind:
        return False
    if j.get("file") == file:
        return True
    a = parse_shard_name(str(j.get("file") or ""))
    b = parse_shard_name(file)
    if not a or not b:
        return False
    return (
        a["prefix"] == b["prefix"]
        and a["count"] == b["count"]
        and a["ext"].lower() == b["ext"].lower()
        and os.path.dirname(str(j.get("file") or "")) == os.path.dirname(file)
    )


def _reset_job_for_restart(job: dict) -> None:
    job["status"] = "queued"
    job["downloaded_bytes"] = 0
    job["total_bytes"] = 0
    job["speed_bps"] = 0
    job["eta"] = None
    job["error"] = None
    job["path"] = None
    job["finished_at"] = None
    job["progress_pct"] = 0.0
    job["attempts"] = 0
    job["retries"] = 0
    job["resumed"] = False
    job["current_part"] = 0
    job["completed_parts"] = 0
    if isinstance(job.get("parts"), list):
        for p in job["parts"]:
            if isinstance(p, dict):
                p["downloaded_bytes"] = 0
                p["status"] = "pending"
                p["path"] = None
    job["updated_at"] = time.time()


def _start_hf_job_worker(job_id: str, repo: str, file: str):
    _hf_cancel[job_id] = threading.Event()
    gen = _hf_gen[job_id] = _hf_gen.get(job_id, 0) + 1
    _hf_save_jobs()
    threading.Thread(
        target=_hf_download_worker,
        args=(job_id, repo, file, gen),
        daemon=True,
    ).start()


def hf_start_download(repo: str, file: str, kind: str = "model"):
    kind = (kind or "model").strip().lower()
    if kind not in COMPONENT_KINDS and kind != "model":
        kind = "model"
    repo = (repo or "").strip()
    file = (file or "").strip().lstrip("/")
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+", repo):
        raise ValueError("repo ต้องอยู่ในรูป user/name")
    if ".." in file.split("/"):
        raise ValueError("path ไม่ปลอดภัย")
    if kind in COMPONENT_KINDS:
        name = os.path.basename(file)
        if not name.lower().endswith(_comp_exts(kind)):
            raise ValueError(
                "ไฟล์ต้องลงท้ายด้วย %s สำหรับชนิด %s"
                % (" / ".join(_comp_exts(kind)), kind)
            )
        if re.search(r"-\d{5}-of-\d{5}\.", name, re.I):
            raise ValueError("ไฟล์แบบแบ่งส่วน (sharded) ยังไม่รองรับ — เลือกไฟล์เดียว")
        file = name
    else:
        if not file.lower().endswith(MODEL_DOWNLOAD_EXTS):
            raise ValueError("ต้องเป็นไฟล์ .gguf หรือ .strata และ path ปลอดภัย")
    parts, sharded = _hf_job_parts_for(repo, file, kind)
    part_states, total_bytes, downloaded_bytes, resumed = _prep_job_parts(kind, repo, parts)
    existing = None
    with _hf_jobs_lock:
        for j in _hf_jobs.values():
            if _same_hf_shard_job(j, repo, file, kind):
                existing = j
                break
    if existing is not None:
        status = existing.get("status")
        if status in ("queued", "downloading", "retrying"):
            return existing
        if status == "paused":
            job_id = existing["job_id"]
            existing["status"] = "queued"
            existing["error"] = None
            existing["speed_bps"] = 0
            existing["eta"] = None
            existing["updated_at"] = time.time()
            item = dict(existing)
            _start_hf_job_worker(job_id, repo, existing.get("file") or file)
            return item
        if status == "completed":
            if _job_files_present(kind, repo, existing):
                return existing
            job_id = existing["job_id"]
            _reset_job_for_restart(existing)
            item = dict(existing)
            _start_hf_job_worker(job_id, repo, existing.get("file") or file)
            return item
        # failed/canceled -> fall through and restart as a new job below
    job_id = "hf_" + secrets.token_hex(6)
    job = {
        "job_id": job_id,
        "repo": repo,
        "file": file,
        "kind": kind,
        "status": "queued",
        "downloaded_bytes": downloaded_bytes,
        "total_bytes": total_bytes,
        "speed_bps": 0,
        "eta": None,
        "error": None,
        "started_at": time.time(),
        "updated_at": time.time(),
        "path": None,
        "progress_pct": _download_progress(downloaded_bytes, total_bytes),
        "attempts": 0,
        "retries": 0,
        "resumed": resumed,
        "parts": part_states,
        "part_count": len(part_states),
        "completed_parts": sum(1 for p in part_states if p.get("status") == "completed"),
        "current_part": 1,
        "sharded": sharded,
    }
    with _hf_jobs_lock:
        _hf_jobs[job_id] = job
    _start_hf_job_worker(job_id, repo, file)
    return job


def _probe_url(url: str) -> tuple[bool | None, int]:
    """Probe a sibling URL: (exists, size). None means unknown/network error."""
    for method, extra_headers in (
        ("HEAD", {}),
        ("GET", {"Range": "bytes=0-0"}),
    ):
        try:
            headers = {"User-Agent": HF_UA, "Accept-Encoding": "identity"}
            headers.update(extra_headers)
            req = Request(url, method=method, headers=headers)
            with urlopen(req, timeout=8) as r:
                if r.status not in (200, 206):
                    return None, 0
                size = int(r.headers.get("Content-Length") or 0) or 0
                if method == "GET":
                    cr = r.headers.get("Content-Range") or ""
                    m = re.search(r"/(\d+)", cr)
                    if m:
                        size = int(m.group(1))
                    elif size <= 1:
                        size = 0
                return True, size
        except HTTPError as he:
            if he.code in (404, 410):
                return False, 0
            if he.code in (403, 405) and method == "HEAD":
                continue
            return None, 0
        except Exception:
            if method == "HEAD":
                continue
            return None, 0
    return None, 0


def _url_shard_parts(url: str) -> tuple[list[dict], bool]:
    parsed = urlparse(url)
    raw_name = os.path.basename(unquote(parsed.path))
    info = parse_shard_name(raw_name)
    if not info or info["ext"].lower() != ".gguf":
        return [{"file": raw_name.replace("/", "_"), "url": url, "size": 0}], False
    host = (parsed.hostname or "").lower().replace("www.", "")
    segments = [unquote(x) for x in parsed.path.split("/") if x]
    dir_path = parsed.path.rsplit("/", 1)[0] if "/" in parsed.path else ""
    hf_repo = ""
    hf_file = ""
    if host in ("huggingface.co", "hf.co") and len(segments) >= 5 and segments[2] in ("resolve", "blob"):
        hf_repo = f"{segments[0]}/{segments[1]}"
        hf_file = "/".join(segments[4:])
    if hf_repo and hf_file:
        discovered = _hf_discover_shard_files(hf_repo, hf_file)
        parts = []
        for item in discovered:
            pfile = str(item.get("path") or "")
            if not pfile:
                continue
            pname = pfile.rsplit("/", 1)[-1]
            sibling_path = f"{dir_path}/{quote(pname)}" if dir_path else f"/{quote(pname)}"
            sibling_url = urlunparse(parsed._replace(path=sibling_path))
            parts.append(
                {
                    "file": pname.replace("/", "_"),
                    "url": sibling_url,
                    "size": int(item.get("size") or 0),
                }
            )
        if parts:
            return parts, True
    # Generic HTTP: probe deterministic sibling names.
    parts = []
    count = int(info["count"])
    for idx in range(1, count + 1):
        name = shard_part_path(raw_name, idx, count, info)
        sibling_path = f"{dir_path}/{quote(name)}" if dir_path else f"/{quote(name)}"
        sibling_url = urlunparse(parsed._replace(path=sibling_path))
        exists, size = _probe_url(sibling_url)
        if exists is False:
            continue
        if idx == info["part"] and exists is None:
            parts.append({"file": name, "url": sibling_url, "size": size})
        elif exists is True:
            parts.append({"file": name, "url": sibling_url, "size": size})
    if not parts:
        parts = [
            {
                "file": raw_name.replace("/", "_"),
                "url": url,
                "size": 0,
            }
        ]
    return parts, True


def _same_url_job(j: dict, url: str, kind: str) -> bool:
    if (j.get("kind") or "model") != kind:
        return False
    if j.get("url") == url:
        return True
    a = urlparse(str(j.get("url") or ""))
    b = urlparse(url)
    an = parse_shard_name(os.path.basename(unquote(a.path)))
    bn = parse_shard_name(os.path.basename(unquote(b.path)))
    if not an or not bn:
        return False
    return (
        (a.hostname or "") == (b.hostname or "")
        and os.path.dirname(a.path) == os.path.dirname(b.path)
        and an["prefix"] == bn["prefix"]
        and an["count"] == bn["count"]
    )


def url_start_download(url: str, kind: str = "checkpoint"):
    url = normalize_download_url(url)
    kind = (kind or "").strip().lower()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL ต้องขึ้นต้น http:// หรือ https://")
    if kind not in COMPONENT_KINDS and kind != "model":
        raise ValueError("kind ไม่ถูกต้อง")
    raw_name = os.path.basename(unquote(parsed.path))
    if not raw_name:
        raise ValueError("URL ต้องชี้ไปที่ไฟล์โดยตรง (ลงท้ายด้วยชื่อไฟล์)")
    exts = _comp_exts(kind) if kind in COMPONENT_KINDS else MODEL_DOWNLOAD_EXTS
    if not raw_name.lower().endswith(exts):
        raise ValueError("ไฟล์ต้องลงท้ายด้วย %s" % " / ".join(exts))
    if kind in COMPONENT_KINDS and re.search(r"-\d{5}-of-\d{5}\.", raw_name, re.I):
        raise ValueError("ไฟล์แบบแบ่งส่วน (sharded) ยังไม่รองรับ — เลือกไฟล์เดียว")
    file = raw_name.replace("/", "_")
    if kind == "model":
        parts, sharded = _url_shard_parts(url)
    else:
        parts, sharded = [{"file": file, "url": url, "size": 0}], False
    part_states, total_bytes, downloaded_bytes, resumed = _prep_job_parts(kind, "", parts)
    with _hf_jobs_lock:
        for j in _hf_jobs.values():
            if _same_url_job(j, url, kind):
                if j.get("status") in ("queued", "downloading", "retrying"):
                    return j
                if j.get("status") == "paused":
                    job_id = j["job_id"]
                    j["status"] = "queued"
                    j["error"] = None
                    j["speed_bps"] = 0
                    j["updated_at"] = time.time()
                    item = dict(j)
                    _start_hf_job_worker(job_id, j.get("repo") or "", j.get("file") or file)
                    return item
                if j.get("status") == "completed" and _job_files_present(
                    kind, j.get("repo") or "", j
                ):
                    return j
                break
    job_id = "hf_" + secrets.token_hex(6)
    job = {
        "job_id": job_id,
        "repo": "",
        "file": file,
        "kind": kind,
        "url": url,
        "status": "queued",
        "downloaded_bytes": downloaded_bytes,
        "total_bytes": total_bytes,
        "speed_bps": 0,
        "eta": None,
        "error": None,
        "started_at": time.time(),
        "updated_at": time.time(),
        "path": None,
        "progress_pct": _download_progress(downloaded_bytes, total_bytes),
        "attempts": 0,
        "retries": 0,
        "resumed": resumed,
        "parts": part_states,
        "part_count": len(part_states),
        "completed_parts": sum(1 for p in part_states if p.get("status") == "completed"),
        "current_part": 1,
        "sharded": sharded,
    }
    with _hf_jobs_lock:
        _hf_jobs[job_id] = job
    _start_hf_job_worker(job_id, "", file)
    return job


MODEL_CONFIG_DIR = os.path.join(STATE_DIR, "model-configs")


OWUI_IMAGE_FIELDS = {
    "enable": "image_generation.enable",
    "prompt_enable": "image_generation.prompt.enable",
    "default_model": "image_generation.default_model",
    "size": "image_generation.size",
    "steps": "image_generation.steps",
    "connections": "images.connections",
}


class OwuiNotRunningError(RuntimeError):
    """Open WebUI container is missing or stopped (clean, user-facing error)."""


def owui_container_state():
    try:
        p = subprocess.run(
            [
                DOCKER,
                "inspect",
                "-f",
                "{{.State.Status}}|{{.State.Running}}|{{.State.Health.Status}}",
                "open-webui",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            env={**os.environ, "HOME": HOME},
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"installed": False, "running": False, "status": "unavailable", "health": None}
    if p.returncode != 0 or not (p.stdout or "").strip():
        return {"installed": False, "running": False, "status": "not_installed", "health": None}
    parts = ((p.stdout or "").strip().splitlines()[0]).split("|")
    status = (parts[0] or "unknown").strip()
    running = len(parts) > 1 and (parts[1] or "").strip().lower() == "true"
    health = (parts[2] or "").strip() if len(parts) > 2 else ""
    if health == "<nil>":
        health = ""
    return {
        "installed": True,
        "running": running,
        "status": "running" if running else ("stopped" if status in ("exited", "created", "dead", "paused") else status),
        "health": health or None,
        "docker_status": status,
    }


def _owui_stopped_payload(state=None):
    st = state if isinstance(state, dict) else owui_container_state()
    installed = bool(st.get("installed"))
    running = bool(st.get("running"))
    if installed and running:
        return None
    return {
        "ok": False,
        "stopped": True,
        "installed": installed,
        "running": False,
        "status": "stopped" if installed else "not_installed",
        "error": "Open WebUI: stopped" if installed else "Open WebUI: not installed",
    }


def _clean_owui_error(exc):
    text = str(exc or "")
    low = text.lower()
    if isinstance(exc, OwuiNotRunningError) or any(
        needle in low
        for needle in (
            "is not running",
            "no such container",
            "cannot connect to the docker daemon",
            "error response from daemon",
            "open-webui: stopped",
            "open-webui: not installed",
        )
    ):
        return "Open WebUI: stopped"
    return "Open WebUI: request failed"


def docker_exec_python(code, args=None, timeout=30):
    state = owui_container_state()
    stopped = _owui_stopped_payload(state)
    if stopped:
        raise OwuiNotRunningError(stopped["error"])
    cmd = ["docker", "exec", "open-webui", "python", "-c", code]
    if args:
        cmd += [str(a) for a in args]
    p = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**os.environ, "HOME": HOME},
    )
    if p.returncode != 0:
        raw = ((p.stdout or "") + (p.stderr or "")).strip()[-2000:]
        low = raw.lower()
        if "is not running" in low or "no such container" in low:
            raise OwuiNotRunningError("Open WebUI: stopped")
        raise RuntimeError(_clean_owui_error(raw))
    return (p.stdout or "").strip()


def owui_read_image_settings():
    keys = list(OWUI_IMAGE_FIELDS.values())
    placeholders = ",".join(["?"] * len(keys))
    code = (
        "import json,sqlite3\n"
        f"keys={keys!r}\n"
        "con=sqlite3.connect('/app/backend/data/webui.db')\n"
        f"rows=dict(con.execute('select key,value from config where key in ({placeholders})', keys).fetchall())\n"
        "def dec(v):\n"
        "    if isinstance(v,str):\n"
        "        try: return json.loads(v)\n"
        "        except Exception: return v\n"
        "    return v\n"
        "print(json.dumps({k:dec(v) for k,v in rows.items()}, ensure_ascii=False))\n"
    )
    raw = docker_exec_python(code)
    parsed = json.loads(raw or "{}")
    return {
        short: parsed.get(storage)
        for short, storage in OWUI_IMAGE_FIELDS.items()
    }


def owui_write_image_settings(updates):
    code = (
        "import json,sqlite3,sys,time\n"
        "data=json.loads(sys.argv[1])\n"
        "con=sqlite3.connect('/app/backend/data/webui.db')\n"
        "now=int(time.time())\n"
        "for k,v in data.items():\n"
        "    con.execute('INSERT INTO config (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at', "
        "(k, json.dumps(v), now))\n"
        "con.commit()\n"
        "print('updated', len(data), 'keys')\n"
    )
    docker_exec_python(code, [json.dumps(updates, ensure_ascii=False)])


def model_config_path(model: str) -> str:
    model = str(model or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._@\-]+", model) or ".." in model:
        raise ValueError(f"invalid model key: {model}")
    return os.path.join(MODEL_CONFIG_DIR, model + ".json")


def read_model_config(model: str):
    cfg_path = model_config_path(model)
    existing = read_json(cfg_path, {}) or {}
    if not isinstance(existing, dict):
        existing = {}
    existing.setdefault("preset", "")
    if existing.get("backend") not in ("llama-swap", "strata"):
        existing["backend"] = "llama-swap"
    try:
        port = int(existing.get("strata_port") or STRATA_PORT)
    except Exception:
        port = STRATA_PORT
    existing["strata_port"] = port if 1 <= port <= 65535 else STRATA_PORT
    if not isinstance(existing.get("operation"), dict):
        existing["operation"] = {"fields": []}
    if not isinstance(existing.get("load"), dict):
        existing["load"] = {"fields": []}
    if str(model).startswith("strata-") and not existing.get("strata_file"):
        native = _strata_native_registry_model(model)
        if native:
            existing["backend"] = "strata"
            if not existing.get("strata_profile"):
                existing["strata_profile"] = native["path"]
    return existing, cfg_path


def _fields_to_dict(section):
    out = {}
    for f in (section or {}).get("fields") or []:
        if isinstance(f, dict) and f.get("key"):
            out[str(f["key"])] = f.get("value")
    return out


def write_model_operation_config(model: str, fields: dict) -> str:
    """Merge/delete per-model prediction (operation) fields."""
    existing, cfg_path = read_model_config(model)
    merged = _fields_to_dict(existing.get("operation"))
    for key, value in fields.items():
        key = str(key).strip()
        if not key:
            continue
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    existing["operation"] = {
        "fields": [{"key": k, "value": v} for k, v in merged.items()]
    }
    write_json(cfg_path, existing)
    return cfg_path


LOAD_ALLOWED_KEYS = {
    "context_length",
    "gpu_layers",
    "flash_attention",
    "cache_type_k",
    "cache_type_v",
    "cache_reuse",
    "jinja",
    "batch_size",
    "ubatch_size",
    "threads",
    "threads_batch",
    "parallel",
    "n_cpu_moe",
    "mlock",
    "no_mmap",
    "extra_flags",
}
LOAD_INT_RANGES = {
    "context_length": (128, 1_048_576),
    "gpu_layers": (0, 999),
    "cache_reuse": (0, 1_048_576),
    "batch_size": (1, 262_144),
    "ubatch_size": (1, 262_144),
    "threads": (1, 2048),
    "threads_batch": (1, 2048),
    "parallel": (1, 64),
    "n_cpu_moe": (0, 1024),
}
LOAD_CACHE_TYPES = {
    "auto", "f32", "f16", "bf16", "q8_0", "q4_0", "q4_1", "q5_0", "q5_1", "iq4_nl"
}
LOAD_FLASH_VALUES = {"on", "off", "auto"}
LOAD_BOOL_KEYS = ("jinja", "mlock", "no_mmap")


def validate_load_fields(fields: dict) -> dict:
    """Validate/clean per-model load overrides sent by the dashboard UI.

    None or "" means 'delete this override' (fall back to scanner default).
    """
    if not isinstance(fields, dict):
        raise ValueError("load must be an object")
    cleaned = {}
    extra_n_cpu_moe: int | None = None
    for raw_key, value in fields.items():
        key = str(raw_key).strip()
        if key not in LOAD_ALLOWED_KEYS:
            raise ValueError(f"ไม่รองรับค่าตั้งค่า load: {key}")
        if value is None or value == "":
            cleaned[key] = None
            continue
        if key in LOAD_INT_RANGES:
            lo, hi = LOAD_INT_RANGES[key]
            if isinstance(value, bool):
                raise ValueError(f"{key} ต้องเป็นตัวเลข")
            try:
                n = int(value)
            except Exception:
                raise ValueError(f"{key} ต้องเป็นตัวเลข")
            if n < lo or n > hi:
                raise ValueError(f"{key} ต้องอยู่ระหว่าง {lo:,}–{hi:,}")
            cleaned[key] = n
        elif key in LOAD_BOOL_KEYS:
            if not isinstance(value, bool):
                raise ValueError(f"{key} ต้องเป็น true/false")
            cleaned[key] = value
        elif key == "flash_attention":
            v = str(value).strip().lower()
            if v not in LOAD_FLASH_VALUES:
                raise ValueError("flash_attention ต้องเป็น on / off / auto")
            cleaned[key] = v
        elif key in ("cache_type_k", "cache_type_v"):
            v = str(value).strip().lower()
            if v not in LOAD_CACHE_TYPES:
                raise ValueError(f"{key} ต้องเป็นหนึ่งใน {', '.join(sorted(LOAD_CACHE_TYPES))}")
            cleaned[key] = v
        elif key == "extra_flags":
            v = str(value).strip()
            if len(v) > 2000 or re.search(r"[\x00-\x1f\x7f]", v):
                raise ValueError("extra_flags ยาวเกินไปหรือมีอักขระควบคุม")
            v, _fixed = normalize_extra_flags_dots(v)
            v, extra_n_cpu_moe = strip_n_cpu_moe_flags(v)
            cleaned[key] = v
    # An explicit --n-cpu-moe in Extra flags wins over the form field; the
    # generated config always contains it exactly once (with a number).
    if extra_n_cpu_moe is not None:
        cleaned["n_cpu_moe"] = max(0, min(1024, extra_n_cpu_moe))
    return cleaned


def load_defaults_for_model(model: str, reg_m: dict | None = None) -> dict:
    """Default llama-server load settings for a model (scanner defaults)."""
    reg_m = reg_m if isinstance(reg_m, dict) else (registry_model(model) or {})
    if not reg_m and str(model).startswith("strata-"):
        cand = _strata_native_registry_model(str(model))
        if cand:
            reg_m = _strata_native_model_meta(cand)
    params_b = reg_m.get("params_b")
    size_class = reg_m.get("size_class")
    large = size_class == "large" or (
        isinstance(params_b, (int, float)) and params_b > 14.0
    )
    ctx = (
        reg_m.get("default_context_length")
        or reg_m.get("context_length")
        or reg_m.get("max_context_length")
        or 16384
    )
    meta = _estimate_meta_for_reg(reg_m)
    plan = plan_memory_offload(
        reg_m.get("size_bytes"),
        params_b=params_b,
        block_count=meta.get("block_count") or reg_m.get("block_count"),
        expert_count=meta.get("expert_count") or reg_m.get("expert_count"),
        architecture=reg_m.get("architecture"),
        context=int(ctx),
        aux_overhead_gib=_aux_overhead_gib(reg_m),
        model_name=" ".join(
            str(reg_m.get(k) or "") for k in ("id", "family_key", "path")
        ),
        embedding_length=meta.get("embedding_length"),
        head_count=meta.get("head_count"),
        head_count_kv=meta.get("head_count_kv"),
        key_length=meta.get("key_length"),
        value_length=meta.get("value_length"),
        rope_dimension_count=meta.get("rope_dimension_count"),
    )
    out = {
        "context_length": int(ctx),
        "gpu_layers": int(plan.get("gpu_layers", 99)),
        "flash_attention": "on",
        "cache_type_k": "q8_0",
        "cache_type_v": "q8_0",
        "cache_reuse": 256 if large else 0,
        "jinja": True,
        "batch_size": None,
        "ubatch_size": None,
        "threads": None,
        "threads_batch": None,
        "parallel": None,
        "n_cpu_moe": plan.get("n_cpu_moe"),
        "mlock": False,
        "no_mmap": False,
        "extra_flags": "",
    }
    defaults = reg_m.get("default_load")
    if isinstance(defaults, dict):
        for k in LOAD_ALLOWED_KEYS:
            if k in defaults and k != "context_length":
                out[k] = defaults[k]
        if defaults.get("context_length"):
            out["context_length"] = int(defaults["context_length"])
    return out


def write_model_load_config(model: str, fields: dict) -> str:
    """Merge/delete per-model llama-server load overrides (None deletes)."""
    existing, cfg_path = read_model_config(model)
    load = existing["load"]
    merged = _fields_to_dict(load)
    for key, value in fields.items():
        key = str(key).strip()
        if not key:
            continue
        if value is None or value == "":
            merged.pop(key, None)
        else:
            merged[key] = value
    load["fields"] = [{"key": k, "value": v} for k, v in merged.items()]
    existing["load"] = load
    write_json(cfg_path, existing)
    return cfg_path


AUX_KINDS = ("ple", "mtp", "draft", "vision")


def _clean_model_aux_payload(aux: dict) -> dict:
    """Validate per-model companion (PLE/MTP/Draft/Vision) selection payload.

    A kind set to None removes the override (fall back to auto pairing).
    Otherwise value is {path, enabled}; path may be "" when disabled.
    """
    if not isinstance(aux, dict):
        raise ValueError("aux must be an object")
    cleaned = {}
    for raw_kind, value in aux.items():
        kind = str(raw_kind).strip().lower()
        if kind not in AUX_KINDS:
            raise ValueError(f"ไม่รองรับชนิด auxiliary: {raw_kind}")
        if value is None:
            cleaned[kind] = None
            continue
        if isinstance(value, str):
            value = {"path": value, "enabled": True}
        if not isinstance(value, dict):
            raise ValueError(f"aux.{kind} ต้องเป็น object หรือ null")
        path = str(value.get("path") or value.get("file") or "").strip()
        enabled = bool(value.get("enabled", True))
        if len(path) > 2000 or re.search(r"[\x00-\x1f\x7f]", path):
            raise ValueError(f"aux.{kind}.path ไม่ถูกต้อง")
        if path and not path.lower().endswith(".gguf"):
            raise ValueError("ไฟล์ companion ต้องเป็น .gguf")
        cleaned[kind] = {"path": path, "enabled": enabled}
    return cleaned


def write_model_aux_config(model: str, aux: dict) -> str:
    """Merge/delete per-model companion (Draft/Vision/PLE/MTP) selections."""
    cleaned = _clean_model_aux_payload(aux or {})
    existing, cfg_path = read_model_config(model)
    current = existing.get("aux") if isinstance(existing.get("aux"), dict) else {}
    merged = dict(current)
    for kind, value in cleaned.items():
        if value is None:
            merged.pop(kind, None)
        else:
            merged[kind] = value
    if merged:
        existing["aux"] = merged
    else:
        existing.pop("aux", None)
    write_json(cfg_path, existing)
    return cfg_path


def _aux_response_fields(model: str, reg_m: dict | None = None) -> dict:
    entry = reg_m if isinstance(reg_m, dict) else (registry_model(model) or {})
    try:
        cfg, _cfg_path = read_model_config(model)
    except Exception:
        cfg = {}
    return {
        "auxiliary": entry.get("auxiliary")
        if isinstance(entry.get("auxiliary"), dict)
        else {"ple": [], "mtp": [], "draft": [], "vision": []},
        "aux_selected": entry.get("aux_selected")
        if isinstance(entry.get("aux_selected"), dict)
        else {},
        "aux_supported": entry.get("aux_supported")
        if isinstance(entry.get("aux_supported"), dict)
        else {},
        "aux_flags_applied": entry.get("aux_flags_applied")
        if isinstance(entry.get("aux_flags_applied"), dict)
        else {},
        "aux_config": cfg.get("aux") if isinstance(cfg.get("aux"), dict) else {},
        "aux_overhead_gib": entry.get("aux_overhead_gib"),
        "mtp_builtin": bool(entry.get("mtp_builtin")),
        "vram_budget_gib": entry.get("vram_budget_gib"),
        "ram_budget_gib": entry.get("ram_budget_gib"),
    }


def _url_port(url: str, default: int) -> int:
    try:
        port = urlparse(str(url or "")).port
        return int(port) if port else int(default)
    except Exception:
        return int(default)


STRATA_PROFILE_NAME_RE = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")
STRATA_OVERRIDE_KEYS = frozenset(
    {
        "host",
        "port",
        "parallel",
        "batch_groups",
        "max_queue",
        "queue_timeout",
        "offline",
        "batch_telemetry",
    }
)


def _strata_expand_path(raw) -> str:
    """Expand ~ against the Dashboard HOME (not the process user's HOME)."""
    s = str(raw or "").strip()
    if not s:
        return ""
    if s == "~":
        return os.path.normpath(HOME)
    if s.startswith("~/") or s.startswith("~\\"):
        return os.path.normpath(os.path.join(HOME, s[2:]))
    if os.path.isabs(s):
        return os.path.normpath(s)
    return os.path.normpath(os.path.join(HOME, s))


def _strata_config_base() -> str:
    xdg = str(env("XDG_CONFIG_HOME") or "").strip()
    if xdg:
        return _strata_expand_path(xdg)
    return os.path.join(HOME, ".config")


def _strata_path_like(ref: str) -> bool:
    s = str(ref or "").strip()
    return bool(
        s
        and (
            s.lower().endswith(".json")
            or s.startswith("/")
            or s.startswith("~")
            or "/" in s
            or "\\" in s
        )
    )


def _strata_load_json_bounded(path: str):
    try:
        with open(path, "rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
    except OSError:
        return None, "unreadable"
    if len(raw) > 1024 * 1024:
        return None, "too_large"
    try:
        if raw.startswith(b"\xef\xbb\xbf"):
            raw = raw[3:]
        return json.loads(raw.decode("utf-8")), None
    except (UnicodeError, ValueError):
        return None, "invalid"


def _strata_validate_run_config(path: str):
    if not path or not os.path.exists(path):
        return None, "missing"
    if not os.path.isfile(path):
        return None, "invalid"
    cfg, err = _strata_load_json_bounded(path)
    if err or not isinstance(cfg, dict):
        return None, "invalid"
    if not isinstance(cfg.get("args"), list) or not all(
        isinstance(arg, str) for arg in cfg.get("args") or []
    ):
        return None, "invalid"
    for key in ("exe", "tokenizer"):
        if not isinstance(cfg.get(key), str) or not cfg.get(key):
            return None, "invalid"
    return cfg, None


def _strata_validate_saved_profile(name: str, path: str):
    if not os.path.isfile(path):
        return None, "missing"
    value, err = _strata_load_json_bounded(path)
    if err or not isinstance(value, dict):
        return None, "invalid"
    allowed = {"schema_version", "id", "source_config", "overrides", "hand_set"}
    if not {"schema_version", "id", "source_config", "overrides"} <= set(value):
        return None, "invalid"
    if set(value) - allowed:
        return None, "invalid"
    if type(value.get("schema_version")) is not int or value.get("schema_version") != 1:
        return None, "invalid"
    if not isinstance(value.get("id"), str) or value.get("id") != name:
        return None, "invalid"
    if not STRATA_PROFILE_NAME_RE.fullmatch(value.get("id") or ""):
        return None, "invalid"
    source = value.get("source_config")
    if not isinstance(source, str) or not os.path.isabs(source):
        return None, "invalid"
    overrides = value.get("overrides")
    if not isinstance(overrides, dict) or (set(overrides) - STRATA_OVERRIDE_KEYS):
        return None, "invalid"
    for key, item in overrides.items():
        if key == "host":
            if not isinstance(item, str) or not item or any(c.isspace() for c in item):
                return None, "invalid"
        elif key == "port":
            if type(item) is not int or not (0 <= item <= 65535):
                return None, "invalid"
        elif key == "parallel":
            if type(item) is not int or not (1 <= item <= 1024):
                return None, "invalid"
        elif key == "max_queue":
            if type(item) is not int or not (0 <= item <= 4096):
                return None, "invalid"
        elif key == "queue_timeout":
            if isinstance(item, bool) or not isinstance(item, (int, float)):
                return None, "invalid"
            fv = float(item)
            if fv != fv or abs(fv) == float("inf") or not (0.1 <= fv <= 600):
                return None, "invalid"
        elif key == "batch_groups":
            if item != "auto" and (type(item) is not int or not (1 <= item <= 1024)):
                return None, "invalid"
        elif key in ("offline", "batch_telemetry"):
            if type(item) is not bool:
                return None, "invalid"
    if "hand_set" in value:
        marked = value.get("hand_set")
        if not isinstance(marked, list) or any(
            not isinstance(k, str) or k not in STRATA_OVERRIDE_KEYS for k in marked
        ) or len(set(marked)) != len(marked):
            return None, "invalid"
    return value, None


def _strata_in_trash(path: str) -> bool:
    parts = [part.lower() for part in str(path or "").replace("\\", "/").split("/") if part]
    for i, part in enumerate(parts):
        if part in (".trash", "$recycle.bin", "recycler", "$recycle.bin.old") or part.startswith(".trash-"):
            return True
        if part == "trash" and i + 1 < len(parts) and parts[i + 1] in ("files", "info", "expunged"):
            return True
    return False


def _strata_install_dir_candidates() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(path: str, source: str) -> None:
        if not path:
            return
        norm = os.path.normpath(os.path.abspath(path))
        key = os.path.normcase(norm)
        if key in seen:
            return
        seen.add(key)
        out.append((norm, source))

    explicit = str(env("STRATA_INSTALL_DIR") or "").strip()
    if explicit:
        add(_strata_expand_path(explicit), "explicit")
        return out
    data_root = str(env("STRATA_DATA_DIR") or "").strip()
    if data_root:
        add(os.path.join(_strata_expand_path(data_root), "install"), "data")
    binary = strata_binary()
    if binary:
        real = os.path.realpath(binary)
        root = os.path.dirname(os.path.dirname(real))
        if root and root != os.path.dirname(root):
            add(root, "terminal")
    config_base = _strata_config_base()
    settings_file = str(env("STRATA_SETTINGS_FILE") or "").strip()
    settings_path = (
        _strata_expand_path(settings_file)
        if settings_file
        else os.path.join(config_base, "strata", "settings.json")
    )
    xdg_data = str(env("XDG_DATA_HOME") or "").strip()
    data_base = (
        _strata_expand_path(xdg_data)
        if xdg_data
        else os.path.join(HOME, ".local", "share")
    )
    components_env = str(env("STRATA_COMPONENTS_DIR") or "").strip()
    components_dir = (
        _strata_expand_path(components_env)
        if components_env
        else os.path.join(data_base, "strata", "components")
    )
    app_settings_path = os.path.join(
        os.path.dirname(components_dir.rstrip("/\\")), "app-settings.json"
    )

    def add_remembered(path: str) -> None:
        data, err = _strata_load_json_bounded(path)
        if err or not isinstance(data, dict):
            return
        installs = data.get("installs")
        if not isinstance(installs, list):
            return
        count = 0
        for raw in installs:
            if count >= 20:
                break
            if not isinstance(raw, str) or not raw.strip():
                continue
            folder = _strata_expand_path(raw)
            if not folder or not os.path.isabs(folder) or _strata_in_trash(folder):
                continue
            add(folder, "remembered")
            count += 1

    add_remembered(settings_path)
    add(os.path.join(data_base, "strata", "install"), "app")
    add_remembered(app_settings_path)
    return out


def _strata_profile_dirs() -> list[str]:
    explicit = str(env("STRATA_PROFILE_DIR") or "").strip()
    if explicit:
        return [_strata_expand_path(explicit)]
    return [os.path.join(_strata_config_base(), "strata", "profiles")]


def _strata_norm_key(value) -> str:
    s = str(value or "").strip().lower().replace("\\", "/")
    s = s.rsplit("/", 1)[-1]
    if s.endswith(".json"):
        s = s[:-5]
    if s.startswith("strata-"):
        s = s[len("strata-"):]
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s


def _strata_candidate_keys(entry: dict) -> set[str]:
    keys: set[str] = set()

    def add(value) -> None:
        if isinstance(value, str):
            key = _strata_norm_key(value)
            if key:
                keys.add(key)

    add(entry.get("tag"))
    add(entry.get("path"))
    cfg = entry.get("config") if isinstance(entry.get("config"), dict) else {}
    for field_name in ("model_name", "name", "display_name", "alias", "aliases", "id"):
        value = cfg.get(field_name)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    add(item)
        elif isinstance(value, str):
            add(value)
    return keys


def _strata_cfg_args_match(cfg: dict | None, reg_m: dict | None) -> bool:
    if not isinstance(cfg, dict) or not isinstance(reg_m, dict):
        return False
    targets = []
    for key in ("path", "link_path"):
        value = reg_m.get(key)
        if isinstance(value, str) and value.strip():
            targets.append(value.strip())
    if not targets:
        return False
    target_norms: set[str] = set()
    for target in targets:
        raw = target if os.path.isabs(target) else os.path.join(HOME, target)
        target_norms.add(os.path.normcase(os.path.abspath(raw)))
        try:
            target_norms.add(os.path.normcase(os.path.realpath(raw)))
        except OSError:
            pass
    args = cfg.get("args")
    if not isinstance(args, list):
        return False
    for arg in args:
        if not isinstance(arg, str):
            continue
        text = arg.strip()
        if not text or text.startswith("-"):
            continue
        if not (
            os.path.isabs(text)
            or "/" in text
            or "\\" in text
            or text.lower().endswith(".gguf")
        ):
            continue
        raw = text if os.path.isabs(text) else os.path.join(HOME, text)
        norms = {os.path.normcase(os.path.abspath(raw))}
        try:
            norms.add(os.path.normcase(os.path.realpath(raw)))
        except OSError:
            pass
        if norms & target_norms:
            return True
    return False


def _strata_scan_run_configs(install_dirs: list[tuple[str, str]]) -> list[dict]:
    entries: list[dict] = []
    seen_tags: set[str] = set()
    for directory, source in install_dirs:
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            continue
        count = 0
        for name in names:
            if not (name.startswith("strata-") and name.endswith(".json")):
                continue
            if name.endswith(".shared-settings.json"):
                continue
            if len(name) <= len("strata-.json"):
                continue
            tag = name[len("strata-"):-len(".json")]
            if not tag or tag.lower() in seen_tags:
                continue
            path = os.path.join(directory, name)
            if not os.path.isfile(path):
                continue
            count += 1
            if count > 128:
                break
            seen_tags.add(tag.lower())
            cfg, err = _strata_validate_run_config(path)
            entries.append(
                {
                    "tag": tag,
                    "path": os.path.abspath(path),
                    "config": cfg,
                    "valid": cfg is not None,
                    "source": source,
                }
            )
    return entries


STRATA_PROVISION_FAMILIES = frozenset(
    {
        "qwen",
        "swift",
        "coder",
        "unsloth",
        "gyro",
        "nvfp4",
        "qwen36",
        "ornith",
        "hy4-flash",
        "inkling-2-mini",
        "ling-3.2-air",
        "qwen4-35b-a3b",
    }
)
STRATA_PROVISION_RECIPE_KEYS = frozenset(
    {"schema_version", "family", "model", "basename", "dir_name", "run_config"}
)
STRATA_PROVISION_RECIPE_ALIASES = {
    "schema": "schema_version",
    "version": "schema_version",
    "family_name": "family",
    "strata_family": "family",
    "model_name": "model",
    "modelName": "model",
    "strata_model": "model",
    "file": "basename",
    "filename": "basename",
    "file_name": "basename",
    "model_file": "basename",
    "gguf": "basename",
    "gguf_basename": "basename",
    "dir": "dir_name",
    "dirname": "dir_name",
    "directory": "dir_name",
    "folder": "dir_name",
    "config": "run_config",
    "runConfig": "run_config",
    "run_config_name": "run_config",
    "config_basename": "run_config",
}
STRATA_PROVISION_FAMILY_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")
STRATA_PROVISION_MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+@-]{0,127}\Z")


def _strata_provision_safe_name(value, limit: int = 255) -> bool:
    if not isinstance(value, str) or not value or len(value) > limit:
        return False
    if value != os.path.basename(value) or "/" in value or "\\" in value:
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return False
    return True


def _strata_provision_recipe_normalize(raw):
    if not isinstance(raw, dict):
        return None, "invalid"
    mapped: dict = {}
    for key, value in raw.items():
        if not isinstance(key, str):
            return None, "invalid"
        canon = STRATA_PROVISION_RECIPE_ALIASES.get(key, key)
        if canon in mapped:
            if mapped[canon] != value:
                return None, "invalid"
            continue
        mapped[canon] = value
    if set(mapped) - STRATA_PROVISION_RECIPE_KEYS:
        return None, "invalid"
    version = mapped.get("schema_version")
    if type(version) is not int or version != 1:
        return None, "invalid"
    family = mapped.get("family")
    if (
        not isinstance(family, str)
        or not STRATA_PROVISION_FAMILY_RE.fullmatch(family)
        or family not in STRATA_PROVISION_FAMILIES
    ):
        return None, "invalid"
    model = mapped.get("model")
    if not isinstance(model, str) or not STRATA_PROVISION_MODEL_RE.fullmatch(model):
        return None, "invalid"
    basename = mapped.get("basename")
    basename_low = basename.lower() if isinstance(basename, str) else ""
    if basename_low.endswith(".strata"):
        basename_ext = ".strata"
    elif basename_low.endswith(".gguf"):
        basename_ext = ".gguf"
    else:
        basename_ext = ""
    if (
        not basename_ext
        or not _strata_provision_safe_name(basename)
        or len(basename) <= len(basename_ext)
        or basename.startswith(".")
    ):
        return None, "invalid"
    recipe = {
        "schema_version": 1,
        "family": family,
        "model": model,
        "basename": basename,
    }
    if "dir_name" in mapped:
        dir_name = mapped.get("dir_name")
        if (
            not _strata_provision_safe_name(dir_name, 128)
            or dir_name in (".", "..")
            or dir_name.strip() != dir_name
        ):
            return None, "invalid"
        recipe["dir_name"] = dir_name
    if "run_config" in mapped:
        run_config = mapped.get("run_config")
        if (
            not _strata_provision_safe_name(run_config)
            or not run_config.startswith("strata-")
            or not run_config.endswith(".json")
            or run_config.endswith(".shared-settings.json")
            or len(run_config) <= len("strata-.json")
        ):
            return None, "invalid"
        recipe["run_config"] = run_config
    return recipe, None


def _strata_recipe_from_cfg(cfg: dict | None):
    if not isinstance(cfg, dict) or "strata_provision" not in cfg:
        return None, None
    recipe, err = _strata_provision_recipe_normalize(cfg.get("strata_provision"))
    if err or recipe is None:
        return None, "invalid"
    return recipe, None


def _strata_profile_payload(res: dict) -> dict:
    return {
        "profile_ok": bool(res.get("ok")),
        "profile_error": res.get("error"),
        "profile_source": res.get("source"),
        "profile_kind": res.get("kind"),
        "profile_resolved_path": res.get("path"),
        "profiles_searched": list(res.get("searched") or []),
        "strata_profile_resolved": res.get("profile") if res.get("ok") else None,
        "strata_profile_error": res.get("error"),
    }


def _strata_resolve_profile(
    model: str, cfg: dict | None = None, reg_m: dict | None = None
) -> dict:
    """Resolve a Strata run config / saved profile before touching any process."""
    cfg = cfg if isinstance(cfg, dict) else {}
    if reg_m is None:
        reg_m = registry_model(model) or {}
    install_dirs = _strata_install_dir_candidates()
    searched = [path for path, _src in install_dirs]
    env_ref = str(env("STRATA_PROFILE") or "").strip()
    cfg_ref = (
        str(cfg.get("strata_profile")).strip()
        if isinstance(cfg.get("strata_profile"), str)
        else ""
    )
    requested = env_ref or cfg_ref
    source = "env" if env_ref else ("model_config" if cfg_ref else "auto")
    out = {
        "ok": False,
        "profile": None,
        "requested": requested,
        "kind": None,
        "source": source,
        "path": None,
        "error": None,
        "searched": searched,
    }

    def invalid_run_config(path: str) -> dict:
        out["error"] = (
            f"run config ของ Strata ไม่ถูกต้อง: {path} — "
            "ต้องมี exe, tokenizer และ args เป็นรายการข้อความ"
        )
        return out

    def missing_run_config_path(path: str, ref: str = "") -> dict:
        out["error"] = (
            f"ไม่พบไฟล์ run config ของ Strata: {path} — "
            "ตรวจสอบ path หรือสร้างด้วย Strata Setup/strata launch"
        )
        return out

    def success(profile_value: str, kind: str, path: str, config: dict, profile_path: str | None = None) -> dict:
        out.update(
            {
                "ok": True,
                "profile": profile_value,
                "kind": kind,
                "path": path,
                "config": config,
            }
        )
        if profile_path:
            out["profile_file"] = profile_path
        return out

    if requested:
        if _strata_path_like(requested):
            expanded = _strata_expand_path(requested)
            candidate = expanded
            was_relative = not (requested.startswith("/") or requested.startswith("~"))
            if not os.path.isfile(candidate) and was_relative:
                base = os.path.basename(requested.replace("\\", "/"))
                if base:
                    for directory, _src in install_dirs:
                        alt = os.path.join(directory, base)
                        if os.path.isfile(alt):
                            candidate = os.path.abspath(alt)
                            break
            if not os.path.exists(candidate):
                return missing_run_config_path(expanded, requested)
            if not os.path.isfile(candidate):
                return invalid_run_config(os.path.abspath(candidate))
            cfg_data, err = _strata_validate_run_config(candidate)
            if err or cfg_data is None:
                return invalid_run_config(os.path.abspath(candidate))
            return success(os.path.abspath(candidate), "run_config", os.path.abspath(candidate), cfg_data)
        if STRATA_PROFILE_NAME_RE.fullmatch(requested):
            for profile_dir in _strata_profile_dirs():
                profile_path = os.path.join(profile_dir, requested + ".json")
                if not os.path.isfile(profile_path):
                    continue
                pdata, perr = _strata_validate_saved_profile(requested, profile_path)
                if perr or not isinstance(pdata, dict):
                    out["error"] = (
                        f"profile Strata ไม่ถูกต้อง: {requested} — "
                        "ตรวจสอบ schema_version, id, source_config และ overrides แล้วลองใหม่"
                    )
                    return out
                source_cfg = pdata["source_config"]
                cfg_data, cerr = _strata_validate_run_config(source_cfg)
                if cerr or cfg_data is None:
                    if cerr == "missing" or not os.path.exists(source_cfg):
                        return missing_run_config_path(source_cfg, requested)
                    return invalid_run_config(source_cfg)
                return success(
                    requested,
                    "saved_profile",
                    os.path.abspath(profile_path),
                    cfg_data,
                    profile_path=os.path.abspath(profile_path),
                )
        entries = _strata_scan_run_configs(install_dirs)
        req_key = _strata_norm_key(requested)
        exact: list[dict] = []
        prefix: list[dict] = []
        for entry in entries:
            keys = _strata_candidate_keys(entry)
            if req_key and req_key in keys:
                exact.append(entry)
            elif req_key and len(req_key) >= 8 and any(
                key.startswith(req_key)
                or (req_key.startswith(key) and len(key) >= 8)
                for key in keys
            ):
                prefix.append(entry)

        def ambiguous(matches: list[dict]) -> dict:
            names = ", ".join(sorted(str(e.get("tag") or e.get("path")) for e in matches))
            out["error"] = (
                f"พบ run config ของ Strata หลายรายการที่ตรงกับ {requested}: {names} — "
                "ระบุ strata_profile ให้ชัดเจน"
            )
            return out

        def finish_entry(entry: dict) -> dict:
            if not entry.get("valid") or not isinstance(entry.get("config"), dict):
                return invalid_run_config(entry.get("path") or requested)
            return success(entry["path"], "run_config", entry["path"], entry["config"])

        if len(exact) > 1:
            return ambiguous(exact)
        if len(exact) == 1:
            return finish_entry(exact[0])
        if len(prefix) > 1:
            return ambiguous(prefix)
        if len(prefix) == 1:
            return finish_entry(prefix[0])
        out["error"] = (
            f"ไม่พบ profile หรือ run config ของ Strata ชื่อ {requested} — "
            "ตรวจสอบชื่อหรือระบุ path ของ strata-*.json"
        )
        return out

    entries = _strata_scan_run_configs(install_dirs)
    target_key = _strata_norm_key(model)
    exact_valid: list[dict] = []
    exact_invalid: list[dict] = []
    prefix_valid: list[dict] = []
    prefix_invalid: list[dict] = []
    for entry in entries:
        keys = _strata_candidate_keys(entry)
        path_match = bool(entry.get("valid") and _strata_cfg_args_match(entry.get("config"), reg_m))
        matched_exact = bool(target_key and target_key in keys) or path_match
        matched_prefix = bool(
            target_key
            and len(target_key) >= 8
            and any(
                key.startswith(target_key)
                or (target_key.startswith(key) and len(key) >= 8)
                for key in keys
            )
        )
        if matched_exact:
            if entry.get("valid"):
                exact_valid.append(entry)
            else:
                exact_invalid.append(entry)
        elif matched_prefix:
            if entry.get("valid"):
                prefix_valid.append(entry)
            else:
                prefix_invalid.append(entry)

    def ambiguous(matches: list[dict]) -> dict:
        names = ", ".join(sorted(str(e.get("tag") or e.get("path")) for e in matches))
        out["error"] = (
            f"พบ run config ของ Strata หลายรายการที่ตรงกับ {model}: {names} — "
            "ระบุ strata_profile ให้ชัดเจน"
        )
        return out

    if len(exact_valid) > 1:
        return ambiguous(exact_valid)
    if len(exact_valid) == 1:
        entry = exact_valid[0]
        return success(entry["path"], "run_config", entry["path"], entry["config"])
    if exact_invalid:
        if len(exact_invalid) > 1:
            return ambiguous(exact_invalid)
        return invalid_run_config(exact_invalid[0].get("path") or model)
    if len(prefix_valid) > 1:
        return ambiguous(prefix_valid)
    if len(prefix_valid) == 1:
        entry = prefix_valid[0]
        return success(entry["path"], "run_config", entry["path"], entry["config"])
    recipe, _recipe_err = _strata_recipe_from_cfg(cfg)
    if recipe and recipe.get("run_config"):
        for directory, _src in install_dirs:
            candidate = os.path.join(directory, recipe["run_config"])
            if not os.path.isfile(candidate):
                continue
            cfg_data, err = _strata_validate_run_config(candidate)
            if not err and cfg_data is not None:
                return success(
                    os.path.abspath(candidate),
                    "run_config",
                    os.path.abspath(candidate),
                    cfg_data,
                )
    if prefix_invalid:
        if len(prefix_invalid) > 1:
            return ambiguous(prefix_invalid)
        return invalid_run_config(prefix_invalid[0].get("path") or model)
    searched_text = ", ".join(searched) if searched else "—"
    out["error"] = (
        f"ไม่พบ run config ของ Strata (strata-*.json) สำหรับโมเดล {model} — "
        f"ค้นหาใน: {searched_text}; เปิด Strata Setup/strata launch เพื่อสร้าง profile "
        "หรือระบุ strata_profile"
    )
    return out


_STRATA_ASSETS_LOCK = threading.Lock()
_STRATA_ASSETS_CACHE = {"ts": 0.0, "key": None, "data": None}
_STRATA_ASSETS_TTL = 15.0


def _strata_size_info(path, kind: str) -> dict:
    raw = str(path or "").strip()
    expanded = _strata_expand_path(raw) if raw else ""
    exists = bool(expanded and os.path.exists(expanded))
    is_dir = bool(exists and os.path.isdir(expanded))
    size_bytes, files_n = _path_size(expanded) if exists else (0, 0)
    return {
        "kind": kind,
        "path": expanded or None,
        "exists": exists,
        "is_dir": is_dir,
        "bytes": int(size_bytes),
        "gb": round(int(size_bytes) / 1e9, 2),
        "files": int(files_n),
    }


def _strata_assets_from_config(config, model=None, profile_path=None) -> dict:
    """Real on-disk Strata Pack + PLE sizes parsed from a resolved run config."""
    cfg = config if isinstance(config, dict) else {}
    args = cfg.get("args") if isinstance(cfg.get("args"), list) else []

    def arg_value(flag: str):
        for i, item in enumerate(args):
            if not isinstance(item, str):
                continue
            if item == flag and i + 1 < len(args) and isinstance(args[i + 1], str):
                return args[i + 1]
            if item.startswith(flag + "="):
                return item.split("=", 1)[1]
        return None

    pack_ref = arg_value("--pack")
    ple_ref = arg_value("--ple-gguf")
    profile_ref = str(profile_path or "")
    key = (pack_ref or "", ple_ref or "", profile_ref)
    now = time.time()
    with _STRATA_ASSETS_LOCK:
        cached = _STRATA_ASSETS_CACHE.get("data")
        if (
            cached is not None
            and _STRATA_ASSETS_CACHE.get("key") == key
            and now - float(_STRATA_ASSETS_CACHE.get("ts") or 0.0) < _STRATA_ASSETS_TTL
        ):
            out = dict(cached)
            out["model"] = model
            out["updated_at"] = _STRATA_ASSETS_CACHE.get("ts") or now
            return out
    pack = _strata_size_info(pack_ref, "pack")
    ple = _strata_size_info(ple_ref, "ple")
    total = int(pack["bytes"]) + int(ple["bytes"])
    out = {
        "ok": bool(pack["exists"] or ple["exists"]),
        "model": model,
        "profile": profile_ref or None,
        "pack": pack,
        "ple": ple,
        "total_bytes": total,
        "total_gb": round(total / 1e9, 2),
        "updated_at": now,
    }
    if not pack_ref and not ple_ref:
        out["error"] = "run config does not declare --pack or --ple-gguf"
    elif not out["ok"]:
        out["error"] = "Strata Pack/PLE files not found on disk"
    with _STRATA_ASSETS_LOCK:
        _STRATA_ASSETS_CACHE.update({"ts": now, "key": key, "data": dict(out)})
    return out


def strata_serve_plan(model: str, cfg: dict | None = None) -> dict:
    """Human-readable separate-port launch plan for a Strata model (no load)."""
    if cfg is None:
        cfg, _cfg_path = read_model_config(model)
    try:
        port = int(cfg.get("strata_port") or STRATA_PORT)
    except Exception:
        port = STRATA_PORT
    if not (1 <= port <= 65535):
        port = STRATA_PORT
    resolution = _strata_resolve_profile(model, cfg)
    binary = strata_binary() or "strata"
    profile = str(resolution.get("profile") or "") if resolution.get("ok") else str(resolution.get("requested") or "")
    argv = []
    command = ""
    if resolution.get("ok") and profile:
        argv = [binary, "serve", "--profile", profile, "--port", str(port)]
        command = " ".join(shlex.quote(a) for a in argv)
    assets = _strata_assets_from_config(
        resolution.get("config") if resolution.get("ok") else None,
        model=model,
        profile_path=resolution.get("path") if resolution.get("ok") else None,
    )
    return {
        "backend": "strata",
        "model": model,
        "port": port,
        "url": strata_url_for_port(port),
        "profile": profile or None,
        "binary": binary,
        "argv": argv,
        "command": command,
        "note": (
            "Strata ใช้ profile ของตัวเองและรันแยกพอร์ต — "
            "Dashboard ไม่โหลดโมเดลผ่าน llama-swap"
        ),
        "strata_assets": assets,
        **_strata_profile_payload(resolution),
    }


STRATA_PROVISION_PAYLOAD_KEYS = (
    "ok",
    "status",
    "error",
    "guidance",
    "family",
    "model",
    "basename",
    "source_basename",
    "setup_ran",
    "recipe_saved",
    "profile",
    "download_gb",
)
_strata_provision_lock = threading.Lock()


def _strata_provision_payload(status: str, ok: bool, **fields) -> dict:
    out = {
        "ok": bool(ok),
        "status": str(status),
        "error": None,
        "guidance": None,
        "family": None,
        "model": None,
        "basename": None,
        "source_basename": None,
        "setup_ran": False,
        "recipe_saved": False,
        "profile": None,
        "download_gb": None,
    }
    for key in STRATA_PROVISION_PAYLOAD_KEYS:
        if key in fields:
            out[key] = fields[key]
    return out


def _strata_provision_run_config_name_ok(name) -> bool:
    return bool(
        _strata_provision_safe_name(name)
        and name.startswith("strata-")
        and name.endswith(".json")
        and not name.endswith(".shared-settings.json")
        and len(name) > len("strata-.json")
    )


def _strata_provision_target_dir() -> str:
    explicit = str(env("STRATA_INSTALL_DIR") or "").strip()
    if explicit:
        return _strata_expand_path(explicit)
    data_root = str(env("STRATA_DATA_DIR") or "").strip()
    if data_root:
        return os.path.join(_strata_expand_path(data_root), "install")
    xdg_data = str(env("XDG_DATA_HOME") or "").strip()
    data_base = (
        _strata_expand_path(xdg_data)
        if xdg_data
        else os.path.join(HOME, ".local", "share")
    )
    return os.path.normpath(os.path.join(data_base, "strata", "install"))


def _strata_provision_install_dirs() -> list[str]:
    out: list[str] = []
    seen: set[str] = set()

    def add(path: str) -> None:
        if not path:
            return
        norm = os.path.normpath(os.path.abspath(path))
        key = os.path.normcase(norm)
        if key in seen:
            return
        seen.add(key)
        out.append(norm)

    add(_strata_provision_target_dir())
    for path, _source in _strata_install_dir_candidates():
        add(path)
    return out


def _strata_provision_roots() -> list[str]:
    out: list[str] = []
    seen: set[str] = set()

    def add(raw) -> None:
        if not raw:
            return
        path = _strata_expand_path(str(raw))
        if not path:
            return
        norm = os.path.normpath(os.path.abspath(path))
        key = os.path.normcase(norm)
        if key in seen:
            return
        seen.add(key)
        out.append(norm)

    add(env("STRATA_MODELS_DIR"))
    data_root = str(env("STRATA_DATA_DIR") or "").strip()
    if data_root:
        add(os.path.join(_strata_expand_path(data_root), "models"))
    xdg_data = str(env("XDG_DATA_HOME") or "").strip()
    if xdg_data:
        add(os.path.join(_strata_expand_path(xdg_data), "strata", "models"))
    add(os.path.join(HOME, ".local", "share", "strata", "models"))
    add(env("MODELS_DIR"))
    add(env("MODELS_ROOT"))
    add(os.path.join(HOME, ".local", "share", "arch-local-ai", "models"))
    add(os.path.join(HOME, "models"))
    return out


def _strata_discover_model_files(
    model: str, reg_m: dict | None, recipe: dict | None
) -> list[str]:
    roots = _strata_provision_roots()
    out: list[str] = []
    seen: set[str] = set()
    max_files = 6

    def add(raw) -> None:
        if len(out) >= max_files or not isinstance(raw, str) or not raw.strip():
            return
        text = raw.strip()
        if text.startswith("~") or not os.path.isabs(text):
            if text.startswith("~") or os.path.isabs(text):
                path = _strata_expand_path(text)
            else:
                path = os.path.normpath(os.path.join(HOME, text))
        else:
            path = os.path.normpath(text)
        low = path.lower()
        if not low.endswith((".gguf", ".strata")) or low.endswith((".part", ".bad")):
            return
        base = os.path.basename(low)
        if low.endswith(".strata") and re.search(
            r"(^|[-_.])(mtp|vision|engram|mmproj)([-_.]|$)", base
        ):
            return
        if not os.path.isfile(path):
            return
        real = os.path.realpath(path)
        key = os.path.normcase(real)
        if key in seen:
            return
        seen.add(key)
        out.append(os.path.abspath(path))

    reg_m = reg_m if isinstance(reg_m, dict) else {}
    for key in ("path", "link_path"):
        value = reg_m.get(key)
        if isinstance(value, str) and value.strip():
            raw = value.strip()
            path = raw if os.path.isabs(raw) else os.path.join(HOME, raw)
            if os.path.isfile(path):
                add(path)
            elif os.path.isdir(path):
                if recipe:
                    add(os.path.join(path, recipe["basename"]))
                add(os.path.join(path, model + ".gguf"))
                add(os.path.join(path, model + ".strata"))

    recipe_basename = recipe["basename"] if recipe else ""
    recipe_dir = recipe.get("dir_name") if recipe else None
    if recipe:
        for root in roots:
            if recipe_dir:
                add(os.path.join(root, recipe_dir, recipe_basename))
            add(os.path.join(root, recipe_basename))
    else:
        for root in roots:
            add(os.path.join(root, model + ".gguf"))
            add(os.path.join(root, model + ".strata"))

    budget = STRATA_PROVISION_DISCOVERY_MAX_ENTRIES
    target_key = _strata_norm_key(model)
    for root in roots:
        if len(out) >= max_files or budget <= 0:
            break
        if not os.path.isdir(root):
            continue
        root_abs = os.path.abspath(root)
        base_depth = root_abs.rstrip(os.sep).count(os.sep)
        for cur, dirs, files in os.walk(root_abs, topdown=True, followlinks=False):
            if len(out) >= max_files or budget <= 0:
                break
            depth = os.path.normpath(cur).count(os.sep) - base_depth
            if depth >= STRATA_PROVISION_DISCOVERY_MAX_DEPTH:
                dirs[:] = []
            else:
                dirs[:] = sorted(
                    d
                    for d in dirs
                    if not d.startswith(".")
                    and not os.path.islink(os.path.join(cur, d))
                )
            budget -= 1 + len(dirs)
            for fname in sorted(files):
                budget -= 1
                if budget < 0 or len(out) >= max_files:
                    break
                low = fname.lower()
                if (
                    fname.startswith(".")
                    or not low.endswith((".gguf", ".strata"))
                    or low.endswith((".part", ".bad"))
                ):
                    continue
                if low.endswith(".strata") and re.search(
                    r"(^|[-_.])(mtp|vision|engram|mmproj)([-_.]|$)", low
                ):
                    continue
                if recipe:
                    matched = fname.casefold() == recipe_basename.casefold()
                else:
                    file_key = _strata_norm_key(os.path.splitext(fname)[0])
                    matched = bool(
                        target_key
                        and len(target_key) >= 4
                        and (target_key in file_key or file_key.startswith(target_key))
                    )
                if matched:
                    add(os.path.join(cur, fname))
            if len(out) >= max_files:
                break
    return out


def _strata_provision_run_env(binary: str) -> dict:
    envp = os.environ.copy()
    for key in (
        "STRATA_INSTALL_DIR",
        "STRATA_DATA_DIR",
        "STRATA_MODELS_DIR",
        "STRATA_COMPONENTS_DIR",
        "STRATA_SETTINGS_FILE",
        "STRATA_PROFILE_DIR",
        "XDG_DATA_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DOCUMENTS_DIR",
        "MODELS_DIR",
        "MODELS_ROOT",
    ):
        value = env(key)
        if value:
            envp[key] = _strata_expand_path(str(value))
    envp["HOME"] = HOME
    envp["PYTHONUNBUFFERED"] = "1"
    parts = [p for p in str(envp.get("PATH") or "").split(os.pathsep) if p]
    for extra in (os.path.dirname(binary), os.path.join(HOME, ".local", "bin")):
        if extra and extra not in parts:
            parts.insert(0, extra)
    envp["PATH"] = os.pathsep.join(parts)
    return envp


def _strata_provision_scan(binary: str, candidate: str):
    envp = _strata_provision_run_env(binary)
    attempts = (
        [binary, "scan", candidate, "--output", "json", "--no-pictures", "--no-draft"],
        [binary, "scan", candidate, "--output", "json"],
    )
    last_err = "invalid"
    for argv in attempts:
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=STRATA_PROVISION_SCAN_TIMEOUT,
                env=envp,
                stdin=subprocess.DEVNULL,
                cwd=HOME,
            )
        except subprocess.TimeoutExpired:
            log_event("service", f"strata scan timeout file={os.path.basename(candidate)}", "WARNING")
            return None, "timeout"
        except Exception as e:
            log_event("service", f"strata scan error: {str(e)[:200]}", "WARNING")
            return None, "error"
        stdout = proc.stdout or ""
        if len(stdout) > 8 * 1024 * 1024:
            return None, "too_large"
        try:
            data = json.loads(stdout)
        except Exception:
            last_err = "invalid"
            # Older Strata releases may not know --no-pictures/--no-draft.
            if proc.returncode != 0 and len(argv) > 5:
                continue
            return None, last_err
        if (
            not isinstance(data, dict)
            or type(data.get("schema_version")) is not int
            or data.get("schema_version") != 1
            or not isinstance(data.get("ok"), bool)
        ):
            last_err = "invalid"
            if proc.returncode != 0 and len(argv) > 5:
                continue
            return None, last_err
        return data, None
    return None, last_err


_STRATA_QWEN4_TOKENIZER_NAMES = (
    "tokenizer.json",
    "tokenizer_config.json",
    "chat_template.jinja",
    "generation_config.json",
)
# Pins from upstream qwen4_family.TOKENIZER_FILES.  Only files that match their
# published size and SHA-256 are staged; the three small files may also be
# supplied by Strata's own shipped copies if they are missing locally, while
# tokenizer.json must be present and exact.
_STRATA_QWEN4_TOKENIZER_PINS = {
    "tokenizer.json": (
        13_305_274,
        "acfb8b5f1aefe5b6705cb33f4bd82e0525efcd6c26658f26a15397696983262e",
    ),
    "tokenizer_config.json": (
        8_645,
        "316eca8075beddb07a7b31357de252d0a208b9e550d44ec723459e46c8dafda9",
    ),
    "chat_template.jinja": (
        11_897,
        "33d8fe1cbc49b3320af4afe54b00b9cb14dbf26745e2284fa601bbf46eb958e0",
    ),
    "generation_config.json": (
        201,
        "fd7aeda4b1c5c23c80381ab32a06bde66a1da9a0266a3ae75eff7395c83a09fc",
    ),
}


def _strata_file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _strata_qwen4_tokenizer_valid(name: str, path: str) -> bool:
    pin = _STRATA_QWEN4_TOKENIZER_PINS.get(name)
    try:
        if not os.path.isfile(path):
            return False
        if pin is None:
            return True
        size, sha = pin
        if os.path.getsize(path) != size:
            return False
        if sha and _strata_file_sha256(path) != sha:
            return False
        return True
    except OSError:
        return False


def _strata_qwen4_tokenizer_entries(gguf_dir: str) -> list[tuple[str, str]]:
    """Find the Qwen4 tokenizer files that match their published pins."""
    folder = os.path.abspath(gguf_dir)
    dirs: list[str] = [
        os.path.join(folder, "tokenizer"),
        folder,
    ]
    for root in _strata_provision_roots():
        dirs.append(os.path.join(root, "qwen4-35b-a3b", "tokenizer"))
        dirs.append(os.path.join(root, "qwen4-35b-a3b"))
    dirs.extend(
        [
            os.path.join(HOME, "Strata-data", "models", "qwen4-35b-a3b", "tokenizer"),
            os.path.join(HOME, "Strata-data", "models", "qwen4-35b-a3b"),
            os.path.join(HOME, ".local", "share", "strata", "models", "qwen4-35b-a3b", "tokenizer"),
            os.path.join(HOME, ".local", "share", "strata", "models", "qwen4-35b-a3b"),
        ]
    )
    data_root = str(env("STRATA_DATA_DIR") or "").strip()
    if data_root:
        expanded = _strata_expand_path(data_root)
        dirs.extend(
            [
                os.path.join(expanded, "models", "qwen4-35b-a3b", "tokenizer"),
                os.path.join(expanded, "models", "qwen4-35b-a3b"),
            ]
        )
    glob_roots = [os.path.join(HOME, "Strata-data"), os.path.join(HOME, ".local", "share", "strata", "install")]
    if data_root:
        glob_roots.append(_strata_expand_path(data_root))
    for base in glob_roots:
        try:
            dirs.extend(sorted(glob.glob(os.path.join(base, "packs", "*", "tokenizer-hf"))))
        except Exception:
            pass
    out: list[tuple[str, str]] = []
    for name in _STRATA_QWEN4_TOKENIZER_NAMES:
        for directory in dirs:
            if not directory:
                continue
            path = os.path.join(directory, name)
            if _strata_qwen4_tokenizer_valid(name, path):
                out.append((name, os.path.abspath(path)))
                break
    return out


def _strata_prepare_staging_dir(
    model: str,
    entries: list[dict],
    tokenizer_entries: list[tuple[str, str]] | None = None,
) -> str:
    """Make a private staging folder of symlinks named as Strata expects.

    Downloaded Hugging Face files use remote names (for example
    Qwen4-35B-A3B-Balanced-v3.strata or PLE-Q4.gguf) while `strata install`
    looks up the local pinned names in --gguf-dir.  Symlinking avoids copying
    or renaming the user's files.
    """
    base = os.path.join(STATE_DIR, "strata-provision")
    os.makedirs(base, exist_ok=True)
    base_real = os.path.realpath(base)
    primary_dir = os.path.dirname(str(entries[0]["path"])) if entries else ""
    seed_bits = [
        os.path.normcase(os.path.realpath(primary_dir)),
        str(model),
    ] + sorted(
        f"{item.get('expected')}:{os.path.basename(str(item.get('path') or ''))}"
        for item in entries
    )
    digest = hashlib.sha256("|".join(seed_bits).encode("utf-8")).hexdigest()[:12]
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(model)).strip(".-")[:60] or "model"
    staging = os.path.join(base, f"{slug}-{digest}")
    os.makedirs(staging, mode=0o700, exist_ok=True)
    stage_real = os.path.realpath(staging)
    if os.path.commonpath([base_real, stage_real]) != base_real:
        raise ValueError("invalid staging path")

    def link_one(directory: str, name: str, source: str) -> None:
        if not _strata_provision_safe_name(name):
            raise ValueError("unsafe staging filename")
        if not isinstance(source, str) or not os.path.isfile(source):
            raise ValueError("staging source missing")
        directory_abs = os.path.abspath(directory)
        dest = os.path.abspath(os.path.join(directory_abs, name))
        if os.path.dirname(dest) != directory_abs:
            raise ValueError("unsafe staging destination")
        if os.path.islink(dest):
            try:
                if os.path.realpath(dest) == os.path.realpath(source):
                    return
            except OSError:
                pass
            os.unlink(dest)
        elif os.path.exists(dest):
            raise ValueError("unexpected file in staging directory")
        os.symlink(os.path.abspath(source), dest)

    wanted: set[str] = set()
    for item in entries:
        expected = str(item.get("expected") or "")
        source = str(item.get("path") or "")
        link_one(staging, expected, source)
        wanted.add(expected)
    try:
        for name in os.listdir(stage_real):
            if name in wanted or name == "tokenizer" or name.endswith(".done"):
                continue
            path = os.path.join(stage_real, name)
            if os.path.islink(path):
                os.unlink(path)
    except OSError:
        pass
    tok_entries = list(tokenizer_entries or [])
    if tok_entries:
        tok_dir = os.path.join(stage_real, "tokenizer")
        if os.path.islink(tok_dir):
            raise ValueError("unexpected symlink in staging directory")
        os.makedirs(tok_dir, mode=0o700, exist_ok=True)
        if os.path.realpath(tok_dir) != os.path.abspath(tok_dir):
            raise ValueError("invalid staging tokenizer path")
        wanted_tok: set[str] = set()
        for name, source in tok_entries:
            link_one(tok_dir, name, source)
            wanted_tok.add(name)
        try:
            for name in os.listdir(tok_dir):
                if name in wanted_tok or name.endswith(".done"):
                    continue
                path = os.path.join(tok_dir, name)
                if os.path.islink(path):
                    os.unlink(path)
        except OSError:
            pass
    return staging


def _strata_provision_accept_build(scan_data: dict, candidate: str):
    if not isinstance(scan_data, dict) or scan_data.get("ok") is not True:
        return None
    problems = scan_data.get("problems")
    if problems:
        return None
    files = scan_data.get("files")
    if not isinstance(files, list):
        return None
    top_by_real: dict[str, dict] = {}
    for row in files:
        if not isinstance(row, dict):
            continue
        if row.get("verified") == "mismatch":
            return None
        raw_path = row.get("path")
        if isinstance(raw_path, str) and raw_path:
            top_by_real[os.path.normcase(os.path.realpath(raw_path))] = row
    builds = scan_data.get("builds")
    if not isinstance(builds, list):
        return None
    cand_real = os.path.normcase(os.path.realpath(candidate))
    for build in builds:
        if not isinstance(build, dict):
            continue
        if build.get("custom", False) is not False:
            continue
        family = build.get("family")
        model = build.get("model")
        if (
            not isinstance(family, str)
            or not STRATA_PROVISION_FAMILY_RE.fullmatch(family)
            or family not in STRATA_PROVISION_FAMILIES
        ):
            continue
        if not isinstance(model, str) or not STRATA_PROVISION_MODEL_RE.fullmatch(model):
            continue
        if build.get("can_start") is not True:
            continue
        missing = build.get("missing")
        if not isinstance(missing, list):
            continue
        required_missing = False
        for item in missing:
            if not isinstance(item, dict):
                required_missing = True
                break
            if item.get("optional") is True:
                continue
            required_missing = True
            break
        if required_missing:
            continue
        optional_missing = build.get("optional_missing")
        if optional_missing is None:
            optional_missing = []
        if not isinstance(optional_missing, list):
            continue
        if any(not isinstance(item, dict) for item in optional_missing):
            continue
        build_files = build.get("files")
        if not isinstance(build_files, list) or not build_files:
            continue
        paths: list[str] = []
        entries: list[dict] = []
        bad = False
        candidate_in_build = False
        primary_path = None
        for item in build_files:
            if not isinstance(item, dict):
                bad = True
                break
            if item.get("verified") not in ("yes", "size"):
                bad = True
                break
            raw_path = item.get("path")
            if not isinstance(raw_path, str) or not raw_path or not os.path.isabs(raw_path):
                bad = True
                break
            if not os.path.isfile(raw_path):
                bad = True
                break
            real_key = os.path.normcase(os.path.realpath(raw_path))
            if real_key == cand_real:
                candidate_in_build = True
            actual = os.path.abspath(raw_path)
            top = top_by_real.get(real_key) or {}
            pinned = top.get("pinned_name")
            expected = (
                os.path.basename(pinned)
                if isinstance(pinned, str) and pinned.strip()
                else os.path.basename(actual)
            )
            if not _strata_provision_safe_name(expected):
                bad = True
                break
            role = str(item.get("role") or "").lower()
            paths.append(actual)
            entries.append({"expected": expected, "path": actual, "role": role})
            if primary_path is None and role in ("model", "shard1"):
                primary_path = actual
        if bad or not paths or not candidate_in_build:
            continue
        if primary_path is None:
            primary_path = paths[0]
        dirs = {os.path.normcase(os.path.dirname(p)) for p in paths}
        if len(dirs) != 1:
            continue
        gguf_dir = os.path.dirname(paths[0])
        if not os.path.isdir(gguf_dir):
            continue
        basename = os.path.basename(primary_path)
        ext = os.path.splitext(basename)[1].lower()
        if (
            ext not in (".gguf", ".strata")
            or not _strata_provision_safe_name(basename)
            or len(basename) <= len(ext)
        ):
            continue
        dir_name = os.path.basename(gguf_dir.rstrip(os.sep))
        if (
            not _strata_provision_safe_name(dir_name, 128)
            or dir_name in (".", "..")
            or dir_name.strip() != dir_name
        ):
            continue
        tokenizer_entries: list[tuple[str, str]] = []
        if family == "qwen4-35b-a3b":
            tokenizer_entries = _strata_qwen4_tokenizer_entries(gguf_dir)
            has_tokenizer_json = any(name == "tokenizer.json" for name, _src in tokenizer_entries)
            if not has_tokenizer_json:
                continue
        renamed = any(
            item["expected"] != os.path.basename(item["path"]) for item in entries
        )
        install_dir = gguf_dir
        if ext == ".strata" or renamed or tokenizer_entries:
            try:
                install_dir = _strata_prepare_staging_dir(
                    model, entries, tokenizer_entries
                )
            except Exception as e:
                log_event(
                    "service",
                    f"strata provision staging failed: {str(e)[:200]}",
                    "ERROR",
                )
                continue
        return {
            "family": family,
            "model": model,
            "gguf_dir": install_dir,
            "basename": basename,
            "source_basename": basename,
            "dir_name": dir_name,
            "download_gb": 0.0,
        }
    return None


def _strata_provision_run_config_snapshot(dirs: list[str]) -> dict:
    snapshot: dict = {}
    for directory in dirs:
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for name in names:
            if not _strata_provision_run_config_name_ok(name):
                continue
            path = os.path.abspath(os.path.join(directory, name))
            try:
                st = os.stat(path)
            except OSError:
                continue
            if not os.path.isfile(path):
                continue
            snapshot[path] = (st.st_mtime_ns, st.st_size)
    return snapshot


def _strata_provision_find_new_run_config(
    done_run, dirs: list[str], snapshot: dict
) -> str | None:
    allowed = {os.path.normcase(os.path.abspath(d)) for d in dirs}

    def consider(raw) -> str | None:
        if not isinstance(raw, str) or not raw.strip():
            return None
        path = raw.strip()
        if path.startswith("~") or not os.path.isabs(path):
            path = _strata_expand_path(path) if path.startswith("~") else os.path.join(HOME, path)
        path = os.path.abspath(path)
        if os.path.normcase(os.path.dirname(path)) not in allowed:
            return None
        if not _strata_provision_run_config_name_ok(os.path.basename(path)):
            return None
        try:
            st = os.stat(path)
        except OSError:
            return None
        if snapshot.get(path) == (st.st_mtime_ns, st.st_size):
            return None
        cfg, err = _strata_validate_run_config(path)
        if err or cfg is None:
            return None
        return path

    if done_run:
        path = consider(done_run)
        if path:
            return path
    changed: list[tuple[int, str]] = []
    for directory in dirs:
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for name in names:
            if not _strata_provision_run_config_name_ok(name):
                continue
            path = os.path.abspath(os.path.join(directory, name))
            try:
                st = os.stat(path)
            except OSError:
                continue
            if not os.path.isfile(path) or snapshot.get(path) == (st.st_mtime_ns, st.st_size):
                continue
            cfg, err = _strata_validate_run_config(path)
            if err or cfg is None:
                continue
            changed.append((int(st.st_mtime_ns), path))
    if changed:
        changed.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return changed[0][1]
    return None


# ---- Strata model catalog, downloads and native run-config models ----------
_STRATA_CATALOG_LOCK = threading.Lock()
_STRATA_CATALOG_CACHE = {"ts": 0.0, "data": None}
_STRATA_NATIVE_LOCK = threading.Lock()
_STRATA_NATIVE_CACHE = {"ts": 0.0, "data": None}
_STRATA_INSTALL_LOCK = threading.RLock()
_STRATA_INSTALL_JOBS: dict = {}
_STRATA_PREPARE_LOCK = threading.RLock()
_STRATA_PREPARE_JOBS: dict = {}
_STRATA_PREPARE_KEEP = 40
_STRATA_PREPARE_ACTIVE_STATUSES = ("queued", "running")

_STRATA_CATALOG_PROBE_SCRIPT = r"""
import importlib.util
import json
import os
import sys

SENTINEL = "__STRATA_CATALOG__"
try:
    root = sys.argv[1]
    install_dir = sys.argv[2]
    ram = float(sys.argv[3])
    if root not in sys.path:
        sys.path.insert(0, root)
    spec = importlib.util.spec_from_file_location(
        "strata_mcp_catalog_probe", os.path.join(root, "tools", "strata_mcp.py")
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load tools/strata_mcp.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    strata = mod.Strata(install_dir, root)
    rows = strata.model_table({"ram_gb": ram, "gpus": [], "engine_vendor": None})
    print(SENTINEL + json.dumps({"ok": True, "rows": rows}, ensure_ascii=False), flush=True)
except BaseException as exc:
    print(
        SENTINEL
        + json.dumps({"ok": False, "error": str(exc)[:500]}, ensure_ascii=False),
        flush=True,
    )
"""


def _strata_exact_binary() -> str:
    """The fixed user-installed Strata launcher used by catalog/download APIs."""
    path = os.path.join(HOME, ".local", "bin", "strata")
    if os.path.isfile(path) and os.access(path, os.X_OK):
        return path
    return ""


def _strata_disk_usage(target: str | None = None) -> dict:
    """Fresh free-space reading for the Strata install target (decimal GB)."""
    target_path = os.path.normpath(
        os.path.abspath(target or _strata_provision_target_dir())
    )
    probe = target_path
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    if not probe:
        probe = HOME or "/"
    if os.path.isfile(probe):
        probe = os.path.dirname(probe) or "/"
    try:
        usage = shutil.disk_usage(probe)
    except OSError:
        usage = shutil.disk_usage(HOME or "/")
    total = int(usage.total)
    used = int(usage.used)
    free = int(usage.free)
    return {
        "path": target_path,
        "probe_path": probe,
        "total_bytes": total,
        "used_bytes": used,
        "free_bytes": free,
        "total_gb": round(total / 1e9, 2),
        "used_gb": round(used / 1e9, 2),
        "free_gb": round(free / 1e9, 2),
        "percent": round((used / total * 100.0), 1) if total else 0.0,
    }


def _strata_installed_tags() -> set[str]:
    dirs = [(path, "install") for path in _strata_provision_install_dirs()]
    tags: set[str] = set()
    for entry in _strata_scan_run_configs(dirs):
        if not entry.get("valid"):
            continue
        tag = str(entry.get("tag") or "").strip().lower()
        if tag:
            tags.add(tag)
    return tags


def _strata_catalog_build(rows: list, installed_tags: set[str]) -> tuple[list, list]:
    families: list[dict] = []
    models: list[dict] = []
    seen_keys: set[str] = set()
    for fam_row in rows:
        if not isinstance(fam_row, dict):
            continue
        family = str(fam_row.get("family") or "").strip()
        if not family:
            continue
        title = str(fam_row.get("title") or family).strip() or family
        fam_models: list[dict] = []
        for size in fam_row.get("sizes") or []:
            if not isinstance(size, dict):
                continue
            if size.get("offered") is False:
                continue
            model = str(size.get("model") or "").strip()
            if not model:
                continue
            key = f"{family}:{model}"
            if key in seen_keys:
                continue
            seen_keys.add(key)
            model_id = str(size.get("id") or "").strip() or f"{family}-{model.lower()}"
            raw_gb = size.get("download_gb")
            try:
                download_gb = float(raw_gb)
            except (TypeError, ValueError):
                download_gb = None
            if download_gb is not None and (
                download_gb != download_gb or download_gb < 0
            ):
                download_gb = None
            size_bytes = (
                int(round(download_gb * 1e9)) if download_gb is not None else 0
            )
            quant = str(size.get("format") or model).strip() or model
            installed = bool(
                size.get("installed")
                or model_id.lower() in installed_tags
                or key.lower() in installed_tags
            )
            item = {
                "key": key,
                "family": family,
                "family_title": title,
                "model": model,
                "id": model_id,
                "tag": model_id,
                "name": f"{title} · {model}",
                "display_name": f"{title} · {model}",
                "quant": quant,
                "format": size.get("format"),
                "download_gb": round(download_gb, 2) if download_gb is not None else None,
                "size_gb": round(download_gb, 2) if download_gb is not None else None,
                "size_bytes": size_bytes,
                "installed": installed,
                "experimental": bool(size.get("experimental")),
                "images": bool(size.get("images", True)),
                "images_reader": size.get("images_reader"),
                "ram_needed_gb": size.get("ram_needed_gb"),
                "fit_gb": size.get("fit_gb"),
                "memory_gb": size.get("memory_gb"),
                "on_this_pc": size.get("on_this_pc"),
                "engine_min": size.get("engine_min"),
                "about": size.get("about"),
                "run_config": f"strata-{model_id.lower()}.json",
            }
            fam_models.append(item)
            models.append(item)
        families.append(
            {
                "family": family,
                "title": title,
                "about": fam_row.get("about"),
                "experimental": bool(fam_row.get("experimental")),
                "images": fam_row.get("images"),
                "count": len(fam_models),
                "installed_count": sum(1 for m in fam_models if m.get("installed")),
                "models": fam_models,
            }
        )
    return families, models


def _strata_catalog_probe(binary: str):
    root = os.path.dirname(os.path.dirname(os.path.realpath(binary)))
    python = os.path.join(root, "python", "bin", "python3.12")
    if not (os.path.isfile(python) and os.access(python, os.X_OK)):
        return None, "missing bundle python"
    ram = _system_ram_gib()
    if not isinstance(ram, (int, float)) or isinstance(ram, bool) or ram <= 0:
        ram = 16.0
    else:
        ram = float(ram)
    install_dir = _strata_provision_target_dir()
    envp = _strata_provision_run_env(binary)
    envp["PYTHONNOUSERSITE"] = "1"
    envp["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(
            [
                python,
                "-B",
                "-c",
                _STRATA_CATALOG_PROBE_SCRIPT,
                root,
                install_dir,
                f"{ram:g}",
            ],
            capture_output=True,
            text=True,
            timeout=STRATA_CATALOG_PROBE_TIMEOUT,
            env=envp,
            stdin=subprocess.DEVNULL,
            cwd=HOME,
        )
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except Exception as exc:
        return None, str(exc)[:300]
    stdout = proc.stdout or ""
    if len(stdout) > 24 * 1024 * 1024:
        return None, "catalog output too large"
    data = None
    sentinel = "__STRATA_CATALOG__"
    for line in stdout.splitlines():
        if not line.startswith(sentinel):
            continue
        try:
            data = json.loads(line[len(sentinel):])
        except Exception:
            data = None
    if not isinstance(data, dict):
        tail = ""
        lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
        if lines:
            tail = ": " + lines[-1][:240]
        return None, f"probe failed (exit {proc.returncode}){tail}"
    if data.get("ok") is not True:
        return None, str(data.get("error") or "probe error")[:500]
    rows = data.get("rows")
    if not isinstance(rows, list):
        return None, "invalid catalog payload"
    return rows, None


def _strata_catalog_error_payload(code: str, error: str, installed: bool) -> dict:
    now = time.time()
    return {
        "ok": False,
        "strata_installed": bool(installed),
        "strata_binary": _strata_exact_binary() or None,
        "checked_at": now,
        "cached": False,
        "error": error,
        "error_code": code,
        "ram_gb": _system_ram_gib() or 16,
        "disk": _strata_disk_usage(),
        "families": [],
        "models": [],
        "count": 0,
        "installed_count": 0,
        "active_job": _strata_install_active_public(),
    }


def strata_catalog(refresh: bool = False) -> dict:
    """Read-only Strata model catalog (bundle probe cached briefly, disk fresh)."""
    now = time.time()
    binary = _strata_exact_binary()
    if not binary:
        return _strata_catalog_error_payload(
            "strata_not_installed",
            "ยังไม่ได้ติดตั้ง Strata — ติดตั้งในแผง Components หรือรัน ./install.sh --with-strata",
            False,
        )
    with _STRATA_CATALOG_LOCK:
        cached = _STRATA_CATALOG_CACHE.get("data")
        cached_ts = float(_STRATA_CATALOG_CACHE.get("ts") or 0.0)
        if not refresh and isinstance(cached, dict) and now - cached_ts < STRATA_CATALOG_TTL:
            out = dict(cached)
            out["checked_at"] = now
            out["cached"] = True
            out["disk"] = _strata_disk_usage()
            out["active_job"] = _strata_install_active_public()
            return out
    rows, err = _strata_catalog_probe(binary)
    if err:
        msg = f"อ่านแคตตาล็อกโมเดล Strata ไม่สำเร็จ: {err}"
        return _strata_catalog_error_payload("catalog_probe_failed", msg, True)
    installed_tags = _strata_installed_tags()
    families, models = _strata_catalog_build(rows, installed_tags)
    ram = _system_ram_gib()
    if not isinstance(ram, (int, float)) or isinstance(ram, bool) or ram <= 0:
        ram = 16.0
    base = {
        "ok": True,
        "strata_installed": True,
        "strata_binary": binary,
        "cached": False,
        "ram_gb": round(float(ram), 2),
        "disk": _strata_disk_usage(),
        "families": families,
        "models": models,
        "count": len(models),
        "installed_count": sum(1 for m in models if m.get("installed")),
    }
    with _STRATA_CATALOG_LOCK:
        _STRATA_CATALOG_CACHE["ts"] = time.time()
        _STRATA_CATALOG_CACHE["data"] = base
    out = dict(base)
    out["checked_at"] = time.time()
    out["active_job"] = _strata_install_active_public()
    return out


def _strata_cached_catalog_rows() -> list:
    now = time.time()
    with _STRATA_CATALOG_LOCK:
        data = _STRATA_CATALOG_CACHE.get("data")
        ts = float(_STRATA_CATALOG_CACHE.get("ts") or 0.0)
        if not isinstance(data, dict) or now - ts >= STRATA_CATALOG_TTL:
            return []
        rows = data.get("models")
        return rows if isinstance(rows, list) else []


def _strata_invalidate_catalog_cache() -> None:
    try:
        with _STRATA_CATALOG_LOCK:
            _STRATA_CATALOG_CACHE["ts"] = 0.0
            _STRATA_CATALOG_CACHE["data"] = None
    except Exception:
        pass


def _strata_native_models_raw(refresh: bool = False) -> list[dict]:
    now = time.time()
    with _STRATA_NATIVE_LOCK:
        cached = _STRATA_NATIVE_CACHE.get("data")
        cached_ts = float(_STRATA_NATIVE_CACHE.get("ts") or 0.0)
        if not refresh and isinstance(cached, list) and now - cached_ts < STRATA_NATIVE_CACHE_TTL:
            return [dict(item) for item in cached]
    dirs = [(path, "strata-native") for path in _strata_provision_install_dirs()]
    entries = _strata_scan_run_configs(dirs)
    out: list[dict] = []
    seen: set[str] = set()
    for entry in entries:
        if not entry.get("valid") or not isinstance(entry.get("config"), dict):
            continue
        tag = str(entry.get("tag") or "").strip()
        if not tag:
            continue
        key = "strata-" + tag
        if ".." in key or not re.fullmatch(r"[A-Za-z0-9._@\-]+", key):
            continue
        if _strata_file_link_for_model_key(key):
            # This run config is driven through llama-swap as a prepared .strata model.
            continue
        low_key = key.lower()
        if low_key in seen:
            continue
        seen.add(low_key)
        keys = set(_strata_candidate_keys(entry))
        norm_key = _strata_norm_key(key)
        if norm_key:
            keys.add(norm_key)
        out.append(
            {
                "key": key,
                "tag": tag,
                "path": os.path.abspath(str(entry.get("path") or "")),
                "config": entry.get("config"),
                "keys": keys,
            }
        )
    with _STRATA_NATIVE_LOCK:
        _STRATA_NATIVE_CACHE["ts"] = time.time()
        _STRATA_NATIVE_CACHE["data"] = out
    return [dict(item) for item in out]


def _strata_invalidate_native_cache() -> None:
    try:
        with _STRATA_NATIVE_LOCK:
            _STRATA_NATIVE_CACHE["ts"] = 0.0
            _STRATA_NATIVE_CACHE["data"] = None
    except Exception:
        pass


def _invalidate_strata_model_caches() -> None:
    _strata_invalidate_catalog_cache()
    _strata_invalidate_native_cache()
    try:
        _invalidate_components_cache()
    except Exception:
        pass
    try:
        invalidate_status_cache()
    except Exception:
        pass


def _strata_native_catalog_row(candidate: dict) -> dict | None:
    rows = _strata_cached_catalog_rows()
    if not rows:
        return None
    tag_l = str(candidate.get("tag") or "").strip().lower()
    tag_n = _strata_norm_key(tag_l)
    ckeys = candidate.get("keys") if isinstance(candidate.get("keys"), set) else set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id") or "").strip().lower()
        if not rid:
            continue
        rid_n = _strata_norm_key(rid)
        if rid == tag_l or (tag_n and rid_n == tag_n) or (rid_n and rid_n in ckeys):
            return row
    return None


def _strata_cfg_context(cfg: dict | None) -> int | None:
    if not isinstance(cfg, dict):
        return None

    def parse_num(raw) -> int | None:
        if isinstance(raw, bool) or raw is None:
            return None
        try:
            value = int(float(str(raw).strip()))
        except Exception:
            return None
        if 128 <= value <= 10_000_000:
            return value
        return None

    for field in ("context_length", "max_context_length", "max_context", "context", "ctx"):
        if field in cfg:
            value = parse_num(cfg.get(field))
            if value:
                return value
    args = cfg.get("args")
    if isinstance(args, list):
        flags = ("--ctx", "--max-context", "--context", "--ctx-size", "--max-ctx", "-c")
        for idx, arg in enumerate(args):
            if not isinstance(arg, str):
                continue
            for flag in flags:
                if arg == flag and idx + 1 < len(args):
                    value = parse_num(args[idx + 1])
                    if value:
                        return value
                elif arg.startswith(flag + "="):
                    value = parse_num(arg[len(flag) + 1:])
                    if value:
                        return value
    return None


def _strata_native_model_meta(candidate: dict) -> dict:
    cand = candidate if isinstance(candidate, dict) else {}
    row = cand.get("row")
    if not isinstance(row, dict):
        row = _strata_native_catalog_row(cand) or {}
    cfg = cand.get("config") if isinstance(cand.get("config"), dict) else {}
    tag = str(cand.get("tag") or "")
    key = str(cand.get("key") or (("strata-" + tag) if tag else ""))
    path = str(cand.get("path") or "")
    model_name = str(
        cfg.get("model_name")
        or cfg.get("name")
        or cfg.get("display_name")
        or row.get("display_name")
        or row.get("name")
        or tag
        or key
    ).strip()
    display_name = str(
        row.get("display_name") or row.get("name") or model_name or key
    ).strip()
    quant = str(
        row.get("quant")
        or row.get("format")
        or cfg.get("quant")
        or cfg.get("format")
        or "STRATA"
    ).strip() or "STRATA"
    ctx = _strata_cfg_context(cfg) or 16384
    raw_size = row.get("size_bytes")
    size_bytes = None
    if isinstance(raw_size, (int, float)) and not isinstance(raw_size, bool):
        size_bytes = int(raw_size)
    return {
        "id": key,
        "key": key,
        "tag": tag,
        "display_name": display_name,
        "model_name": model_name,
        "architecture": "strata-native",
        "run_config_arch": cfg.get("arch"),
        "quant": quant,
        "quantization": {"name": quant, "level": quant},
        "params_string": "?",
        "size_bytes": size_bytes,
        "max_context_length": ctx,
        "context_length": ctx,
        "default_context_length": ctx,
        "flags": None,
        "default_flags": None,
        "path": path or None,
        "link_path": None,
        "rel_path": None,
        "is_symlink": False,
        "strata_native": True,
        "source": "strata-native",
        "strata_run_config": path,
        "strata_profile": path,
    }


def _strata_native_conflict(
    candidate: dict, reg_index: dict, api_ids: list[str] | None = None
) -> bool:
    key = str(candidate.get("key") or "")
    if key and key in reg_index:
        return True
    keys = set(candidate.get("keys") or set())
    if not keys:
        nk = _strata_norm_key(candidate.get("tag"))
        if nk:
            keys.add(nk)
    for mid, reg_m in reg_index.items():
        mid_keys = set()
        nk = _strata_norm_key(mid)
        if nk:
            mid_keys.add(nk)
        if isinstance(reg_m, dict):
            for field in ("display_name", "name", "path", "link_path"):
                value = reg_m.get(field)
                if isinstance(value, str) and value.strip():
                    k = _strata_norm_key(value)
                    if k:
                        mid_keys.add(k)
        if keys & mid_keys:
            return True
        if _strata_cfg_args_match(candidate.get("config"), reg_m):
            return True
    for mid in api_ids or []:
        if mid == key:
            return True
        nk = _strata_norm_key(mid)
        if nk and nk in keys:
            return True
    return False


def _strata_native_registry_model(model: str) -> dict | None:
    key = str(model or "").strip()
    if not key.startswith("strata-") or ".." in key:
        return None
    if not re.fullmatch(r"[A-Za-z0-9._@\-]+", key):
        return None
    reg_index = load_registry().get("index") or {}
    if key in reg_index:
        return None
    if _strata_file_link_for_model_key(key):
        return None
    for cand in _strata_native_models_raw():
        if cand.get("key") != key:
            continue
        if _strata_native_conflict(cand, reg_index, None):
            return None
        out = dict(cand)
        out["keys"] = set(cand.get("keys") or set())
        out["row"] = _strata_native_catalog_row(out)
        return out
    return None


def _strata_is_native(model: str, reg_m: dict | None = None) -> bool:
    key = str(model or "").strip()
    if not key.startswith("strata-"):
        return False
    if isinstance(reg_m, dict) and (
        reg_m.get("source") == "strata-file"
        or reg_m.get("strata_file") is True
    ):
        return False
    if isinstance(reg_m, dict) and (
        reg_m.get("strata_native") is True
        or reg_m.get("architecture") == "strata-native"
    ):
        return True
    return _strata_native_registry_model(key) is not None


def _strata_native_alias_key(model: str) -> str:
    """Map a Strata runtime model name (e.g. qwen4-...) to its native dashboard key.

    llama-swap registry IDs always win, so a name that exists in llama-swap is
    never silently redirected to Strata.
    """
    key = str(model or "").strip()
    if not key or key.startswith("strata-"):
        return ""
    try:
        if key in load_registry().get("index", {}):
            return ""
    except Exception:
        pass
    target_norm = _strata_norm_key(key)
    if not target_norm:
        return ""
    for cand in _strata_native_models_raw():
        cfg = cand.get("config") if isinstance(cand.get("config"), dict) else {}
        names = [
            cand.get("key"),
            cand.get("tag"),
            cfg.get("model_name"),
            cfg.get("name"),
            cfg.get("display_name"),
        ]
        for raw in names:
            if not isinstance(raw, str) or not raw.strip():
                continue
            if raw.strip() == key or (
                _strata_norm_key(raw) == target_norm
                and raw.strip().lower() in (key.lower(), "strata-" + key.lower())
            ):
                alias_key = str(cand.get("key") or "").strip()
                if alias_key and _strata_native_registry_model(alias_key):
                    return alias_key
    return ""


def _strata_model_registry_meta(model: str) -> dict:
    reg_m = registry_model(model) or {}
    if reg_m:
        return reg_m
    key = str(model or "").strip()
    if key.startswith("strata-"):
        cand = _strata_native_registry_model(key)
        if cand:
            meta = _strata_native_model_meta(cand)
            meta["strata_native"] = True
            return meta
    alias = _strata_native_alias_key(key)
    if alias:
        cand = _strata_native_registry_model(alias)
        if cand:
            meta = _strata_native_model_meta(cand)
            meta["strata_native"] = True
            return meta
    return {}


# ---- Strata catalog download jobs -----------------------------------------
_STRATA_INSTALL_ACTIVE_STATUSES = ("queued", "running", "cancelling")


def _strata_install_prune_locked() -> None:
    finished = [
        j
        for j in _STRATA_INSTALL_JOBS.values()
        if j.get("status") not in _STRATA_INSTALL_ACTIVE_STATUSES
    ]
    excess = len(finished) - STRATA_INSTALL_JOBS_KEEP
    if excess <= 0:
        return
    finished.sort(key=lambda j: j.get("finished") or j.get("started") or 0.0)
    for old in finished[:excess]:
        _STRATA_INSTALL_JOBS.pop(old.get("id"), None)


def _strata_install_job_public(job: dict) -> dict:
    with _STRATA_INSTALL_LOCK:
        out = list(job.get("output") or [])
        progress = dict(job.get("progress") or {})
        started = job.get("started")
        finished = job.get("finished")
        percent = progress.get("percent")
        if percent is None:
            percent = job.get("percent") or 0
        latest = job.get("latest_log")
        if not latest and out:
            latest = out[-1]
        return {
            "id": job.get("id"),
            "job_id": job.get("id"),
            "job": "strata-install",
            "family": job.get("family"),
            "model": job.get("model"),
            "key": job.get("key"),
            "model_id": job.get("model_id"),
            "name": job.get("name"),
            "quant": job.get("quant"),
            "size_bytes": job.get("size_bytes"),
            "download_gb": job.get("download_gb"),
            "status": job.get("status"),
            "cancel_requested": bool(job.get("cancel_requested")),
            "timed_out": bool(job.get("timed_out")),
            "exit_code": job.get("exit_code"),
            "started": started,
            "finished": finished,
            "elapsed": round((finished or time.time()) - started, 1)
            if started
            else 0,
            "progress": progress,
            "percent": percent,
            "latest_log": latest,
            "lines": len(out),
            "output": out[-200:],
            "run_config": job.get("run_config"),
            "error": job.get("error"),
            "error_hint": job.get("error_hint"),
            "error_code": job.get("error_code"),
            "error_kind": job.get("error_kind"),
        }


def _strata_install_log(
    job: dict, line, update_latest: bool = False, max_len: int = 2000
) -> None:
    clean = ANSI.sub("", str(line)).rstrip("\r\n")
    if not clean.strip():
        return
    with _STRATA_INSTALL_LOCK:
        job["output"].append(clean[:max_len])
        job["lines"] = len(job["output"])
        if update_latest:
            job["latest_log"] = clean[:max_len]


def _strata_install_handle_stderr(job: dict, line) -> None:
    clean = ANSI.sub("", str(line)).rstrip("\r\n")
    if not clean.strip():
        return
    with _STRATA_INSTALL_LOCK:
        job["output"].append(clean[:2000])
        job["lines"] = len(job["output"])
        tail = job.get("stderr_tail")
        if tail is not None:
            tail.append(clean[:1000])
        job["latest_log"] = clean[:2000]


def _strata_install_handle_event(job: dict, evt: dict) -> None:
    name = str(evt.get("event") or "").strip().lower()
    if not name:
        return
    if name == "step":
        try:
            n = int(evt.get("n"))
        except Exception:
            n = evt.get("n")
        title = str(evt.get("title") or "").strip()
        with _STRATA_INSTALL_LOCK:
            progress = job.setdefault("progress", {})
            progress["step"] = n
            progress["title"] = title
            job["latest_log"] = f"Step {n}: {title}".strip()
        _strata_install_log(job, f"[step {n}] {title}")
    elif name == "progress":
        label = str(evt.get("label") or "").strip()
        try:
            done = int(evt.get("done_bytes") or 0)
        except Exception:
            done = 0
        try:
            total = int(evt.get("total_bytes") or 0)
        except Exception:
            total = 0
        done = max(0, done)
        total = max(0, total)
        percent = 100 if total > 0 and done >= total else (
            int(done * 100 / total) if total > 0 else 0
        )
        percent = max(0, min(100, percent))
        with _STRATA_INSTALL_LOCK:
            progress = job.setdefault("progress", {})
            progress.update(
                {
                    "label": label,
                    "done_bytes": done,
                    "total_bytes": total,
                    "percent": percent,
                }
            )
            job["percent"] = percent
            job["latest_log"] = (
                f"{label}: {percent}% "
                f"({done / 1e9:.2f} / {total / 1e9:.2f} GB)"
            )[:2000]
    elif name == "ok":
        msg = str(evt.get("message") or "").strip()
        with _STRATA_INSTALL_LOCK:
            job["latest_log"] = msg[:2000]
        _strata_install_log(job, f"[ok] {msg}")
    elif name == "warning":
        msg = str(evt.get("message") or "").strip()
        with _STRATA_INSTALL_LOCK:
            job["latest_log"] = msg[:2000]
        _strata_install_log(job, f"[warning] {msg}")
    elif name == "error":
        msg = str(evt.get("message") or "").strip()
        hint = str(evt.get("hint") or "").strip()
        kind = str(evt.get("kind") or "").strip() or None
        with _STRATA_INSTALL_LOCK:
            if msg:
                job["error"] = msg[:1000]
            if hint:
                job["error_hint"] = hint[:1000]
            job["error_code"] = kind or "install_failed"
            job["error_kind"] = kind
            if msg:
                job["latest_log"] = msg[:2000]
            try:
                if evt.get("exit_code") is not None:
                    job["exit_code"] = int(evt.get("exit_code"))
            except Exception:
                pass
        _strata_install_log(job, f"[error] {msg}" + (f" — {hint}" if hint else ""))
    elif name == "done":
        with _STRATA_INSTALL_LOCK:
            job["done_event"] = dict(evt)
            try:
                job["exit_code"] = int(evt.get("exit_code") or 0)
            except Exception:
                pass
            rc = evt.get("exit_code")
            try:
                rc_int = int(rc or 0)
            except Exception:
                rc_int = 0
            if rc_int == 0 and not job.get("error"):
                job["latest_log"] = "Installed"
        _strata_install_log(
            job,
            f"[done] exit_code={evt.get('exit_code')} run_config={evt.get('run_config')}",
        )


def _strata_install_signal(proc, sig) -> None:
    if proc is None:
        return
    try:
        os.killpg(int(proc.pid), sig)
        return
    except ProcessLookupError:
        return
    except Exception:
        pass
    try:
        if sig == signal.SIGKILL:
            proc.kill()
        else:
            proc.terminate()
    except Exception:
        pass


def _strata_install_kill_later(proc, grace: float) -> None:
    deadline = time.time() + max(0.5, grace)
    while time.time() < deadline:
        try:
            if proc.poll() is not None:
                return
        except Exception:
            return
        time.sleep(0.2)
    try:
        if proc.poll() is None:
            _strata_install_signal(proc, signal.SIGKILL)
    except Exception:
        pass


def _strata_install_resolve_run_config(
    done_event, dirs: list[str], snapshot: dict, job: dict
) -> str | None:
    done_run = None
    if isinstance(done_event, dict):
        raw = done_event.get("run_config")
        if isinstance(raw, str) and raw.strip():
            done_run = raw.strip()
    try:
        found = _strata_provision_find_new_run_config(done_run, dirs, snapshot)
    except Exception:
        found = None
    if found:
        return found
    allowed = {os.path.normcase(os.path.abspath(d)) for d in dirs}

    def consider_existing(raw) -> str | None:
        if not isinstance(raw, str) or not raw.strip():
            return None
        path = raw.strip()
        if path.startswith("~") or not os.path.isabs(path):
            path = (
                _strata_expand_path(path)
                if path.startswith("~")
                else os.path.join(HOME, path)
            )
        path = os.path.abspath(path)
        if os.path.normcase(os.path.dirname(path)) not in allowed:
            return None
        if not _strata_provision_run_config_name_ok(os.path.basename(path)):
            return None
        if not os.path.isfile(path):
            return None
        cfg, err = _strata_validate_run_config(path)
        if err or cfg is None:
            return None
        return path

    found = consider_existing(done_run)
    if found:
        return found
    tags: list[str] = []
    for raw in (job.get("model_id"), job.get("model"), job.get("family")):
        value = str(raw or "").strip().lower()
        if value and value not in tags:
            tags.append(value)
    for tag in tags[:4]:
        for directory in dirs:
            found = consider_existing(os.path.join(directory, f"strata-{tag}.json"))
            if found:
                return found
    return None


def _strata_install_worker(
    job: dict, argv: list, envp: dict, dirs: list[str], snapshot: dict
) -> None:
    stop = threading.Event()
    proc = None
    stderr_thread = None
    try:
        with _STRATA_INSTALL_LOCK:
            if job.get("cancel_requested"):
                job["status"] = "cancelled"
                job["finished"] = time.time()
                job["latest_log"] = "ยกเลิกแล้ว"
                return
            job["status"] = "running"
        try:
            proc = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                env=envp,
                cwd=HOME,
                start_new_session=True,
            )
        except Exception as exc:
            with _STRATA_INSTALL_LOCK:
                job["status"] = "error"
                job["error"] = f"เริ่มดาวน์โหลด Strata ไม่สำเร็จ: {str(exc)[:300]}"
                job["error_code"] = "spawn_failed"
                job["finished"] = time.time()
                job["latest_log"] = job["error"]
            _strata_install_log(job, f"[error] {exc}")
            return
        with _STRATA_INSTALL_LOCK:
            job["pid"] = proc.pid
            job["proc"] = proc
            canceled_now = bool(job.get("cancel_requested"))
        if canceled_now:
            _strata_install_signal(proc, signal.SIGTERM)
            threading.Thread(
                target=_strata_install_kill_later,
                args=(proc, max(1.0, STRATA_STOP_TIMEOUT)),
                daemon=True,
            ).start()

        def _drain_stderr():
            try:
                for line in proc.stderr:
                    _strata_install_handle_stderr(job, line)
            except Exception:
                pass

        stderr_thread = threading.Thread(
            target=_drain_stderr, daemon=True, name="strata-install-stderr"
        )
        stderr_thread.start()

        def _watch_timeout():
            if stop.wait(STRATA_INSTALL_TIMEOUT):
                return
            try:
                if proc.poll() is None:
                    with _STRATA_INSTALL_LOCK:
                        job["timed_out"] = True
                        job["status"] = "cancelling"
                    _strata_install_log(
                        job,
                        f"[timeout] job exceeded {STRATA_INSTALL_TIMEOUT:.0f}s",
                        update_latest=True,
                    )
                    _strata_install_signal(proc, signal.SIGTERM)
                    deadline = time.time() + max(1.0, STRATA_STOP_TIMEOUT)
                    while time.time() < deadline:
                        if proc.poll() is not None:
                            return
                        time.sleep(0.2)
                    if proc.poll() is None:
                        _strata_install_signal(proc, signal.SIGKILL)
            except Exception:
                pass

        threading.Thread(
            target=_watch_timeout, daemon=True, name="strata-install-timeout"
        ).start()

        try:
            for raw_line in proc.stdout:
                line = str(raw_line or "").strip()
                if not line:
                    continue
                handled = False
                if line.startswith("{"):
                    try:
                        evt = json.loads(line)
                    except Exception:
                        evt = None
                    if isinstance(evt, dict) and isinstance(evt.get("event"), str):
                        _strata_install_handle_event(job, evt)
                        handled = True
                if not handled:
                    _strata_install_handle_stderr(job, line)
        except Exception as exc:
            _strata_install_log(job, f"[error] stdout reader failed: {exc}", update_latest=True)
        rc = proc.wait()
        if stderr_thread is not None:
            stderr_thread.join(timeout=2.0)
        with _STRATA_INSTALL_LOCK:
            job["exit_code"] = rc
            job["proc"] = None
            done_event = job.get("done_event")
            timed_out = bool(job.get("timed_out"))
            cancel_req = bool(job.get("cancel_requested"))
        if timed_out:
            err = f"ดาวน์โหลดโมเดล Strata เกินเวลาที่กำหนด ({STRATA_INSTALL_TIMEOUT:.0f} วินาที)"
            with _STRATA_INSTALL_LOCK:
                job["status"] = "error"
                job["error"] = err
                job["error_code"] = "timeout"
                job["finished"] = time.time()
                job["latest_log"] = err
            _strata_install_log(job, f"[error] {err}")
        elif cancel_req:
            with _STRATA_INSTALL_LOCK:
                job["status"] = "cancelled"
                job["finished"] = time.time()
                job["latest_log"] = "ยกเลิกแล้ว"
                job["error"] = None
                job["error_code"] = None
                job["error_hint"] = None
                job["error_kind"] = None
            _strata_install_log(job, "[cancelled]")
        elif rc == 0:
            run_config = _strata_install_resolve_run_config(
                done_event, dirs, snapshot, job
            )
            with _STRATA_INSTALL_LOCK:
                job["status"] = "done"
                job["finished"] = time.time()
                job["run_config"] = run_config
                job["error"] = None
                job["error_code"] = None
                job["error_hint"] = None
                job["error_kind"] = None
                if run_config:
                    job["latest_log"] = "ติดตั้งโมเดล Strata เสร็จแล้ว"
                else:
                    job["latest_log"] = "ติดตั้งเสร็จแล้ว แต่ไม่พบ run config ใหม่"
            if run_config:
                _strata_install_log(job, f"[done] run_config={run_config}")
            else:
                _strata_install_log(
                    job,
                    "[warning] install finished but no new Strata run config was found",
                    update_latest=True,
                )
        else:
            with _STRATA_INSTALL_LOCK:
                err = job.get("error")
                hint = job.get("error_hint")
                code = job.get("error_code")
                kind = job.get("error_kind")
                if not err:
                    tail = list(job.get("stderr_tail") or [])
                    if tail:
                        err = tail[-1][:1000]
                    else:
                        err = f"ติดตั้งโมเดล Strata ไม่สำเร็จ (exit {rc})"
                    kind = kind or "install_failed"
                    code = code or kind
                job["status"] = "error"
                job["error"] = err
                job["error_hint"] = hint
                job["error_code"] = code
                job["error_kind"] = kind
                job["finished"] = time.time()
                job["latest_log"] = err
            _strata_install_log(job, f"[error] {err}")
    except Exception as exc:
        with _STRATA_INSTALL_LOCK:
            job["status"] = "error"
            job["error"] = f"งานดาวน์โหลด Strata ล้มเหลว: {str(exc)[:300]}"
            job["error_code"] = "worker_failed"
            job["finished"] = time.time()
            job["proc"] = None
            job["latest_log"] = job["error"]
        _strata_install_log(job, f"[error] {exc}")
    finally:
        stop.set()
        with _STRATA_INSTALL_LOCK:
            job["proc"] = None
            if job.get("finished") is None:
                job["finished"] = time.time()
        _invalidate_strata_model_caches()
        try:
            components_status(refresh=True)
        except Exception:
            pass


def strata_install_start(body):
    body = body if isinstance(body, dict) else {}
    if body.get("confirm") is not True:
        return 400, {
            "ok": False,
            "error": "ต้องยืนยันก่อนดาวน์โหลดโมเดล Strata (confirm: true)",
            "error_code": "confirm_required",
        }
    raw_family = body.get("family")
    raw_model = body.get("model")
    raw_key = body.get("key") or body.get("id")
    family = str(raw_family or "").strip()
    model = str(raw_model or "").strip()
    if not family and raw_key:
        key_text = str(raw_key).strip()
        if ":" in key_text:
            family, model = [part.strip() for part in key_text.split(":", 1)]
    elif not family and model and ":" in model:
        family, model = [part.strip() for part in model.split(":", 1)]
    if not family or not model:
        return 400, {
            "ok": False,
            "error": "ต้องระบุ family และ model ของ Strata",
            "error_code": "invalid_model",
        }
    if (
        not STRATA_PROVISION_FAMILY_RE.fullmatch(family)
        or not STRATA_PROVISION_MODEL_RE.fullmatch(model)
    ):
        return 400, {
            "ok": False,
            "error": "family หรือ model ของ Strata ไม่ถูกต้อง",
            "error_code": "invalid_model",
        }
    binary = _strata_exact_binary()
    if not binary:
        return 409, {
            "ok": False,
            "error": "ยังไม่ได้ติดตั้ง Strata — ติดตั้งในแผง Components หรือรัน ./install.sh --with-strata",
            "error_code": "strata_not_installed",
        }
    catalog = strata_catalog(refresh=False)
    if not catalog.get("ok"):
        return 503, {
            "ok": False,
            "error": catalog.get("error") or "อ่านแคตตาล็อกโมเดล Strata ไม่สำเร็จ",
            "error_code": catalog.get("error_code") or "catalog_unavailable",
        }
    models = catalog.get("models") if isinstance(catalog.get("models"), list) else []
    row = None
    for item in models:
        if not isinstance(item, dict):
            continue
        if item.get("family") == family and item.get("model") == model:
            row = item
            break
    if row is None:
        for item in models:
            if not isinstance(item, dict):
                continue
            if (
                str(item.get("family") or "").lower() == family.lower()
                and str(item.get("model") or "").casefold() == model.casefold()
            ):
                row = item
                break
    if row is None:
        return 400, {
            "ok": False,
            "error": f"ไม่พบโมเดลในแคตตาล็อก Strata: {family} / {model}",
            "error_code": "model_not_found",
        }
    family = str(row.get("family") or family)
    model = str(row.get("model") or model)
    if row.get("installed"):
        return 409, {
            "ok": False,
            "error": "โมเดล Strata นี้ติดตั้งอยู่แล้ว",
            "error_code": "already_installed",
            "model": row,
        }
    size_bytes = int(row.get("size_bytes") or 0)
    disk = _strata_disk_usage()
    free_bytes = int(disk.get("free_bytes") or 0)
    if size_bytes > 0 and free_bytes < size_bytes:
        return 409, {
            "ok": False,
            "error": (
                "พื้นที่ดิสก์ไม่พอสำหรับดาวน์โหลดโมเดลนี้ — "
                f"ต้องใช้ {size_bytes / 1e9:.1f} GB แต่เหลือ {free_bytes / 1e9:.1f} GB"
            ),
            "error_code": "insufficient_disk",
            "required_bytes": size_bytes,
            "required_gb": round(size_bytes / 1e9, 2),
            "free_bytes": free_bytes,
            "free_gb": round(free_bytes / 1e9, 2),
            "disk": disk,
            "model": row,
        }
    dirs = _strata_provision_install_dirs()
    snapshot = _strata_provision_run_config_snapshot(dirs)
    with _STRATA_INSTALL_LOCK:
        active = None
        for existing in _STRATA_INSTALL_JOBS.values():
            if existing.get("status") in _STRATA_INSTALL_ACTIVE_STATUSES:
                active = existing
                break
        if active is not None:
            return 409, {
                "ok": False,
                "error": "มีงานดาวน์โหลด Strata กำลังทำงานอยู่ — รอให้เสร็จหรือยกเลิกก่อน",
                "error_code": "job_active",
                "job": _strata_install_job_public(active),
            }
        job = {
            "id": secrets.token_urlsafe(9),
            "family": family,
            "model": model,
            "key": row.get("key"),
            "model_id": row.get("id") or row.get("tag"),
            "name": row.get("display_name") or row.get("name"),
            "quant": row.get("quant"),
            "size_bytes": size_bytes,
            "download_gb": row.get("download_gb"),
            "status": "queued",
            "started": time.time(),
            "finished": None,
            "exit_code": None,
            "run_config": None,
            "error": None,
            "error_hint": None,
            "error_code": None,
            "error_kind": None,
            "latest_log": "เตรียมดาวน์โหลดโมเดล Strata…",
            "progress": {
                "step": None,
                "title": None,
                "label": None,
                "done_bytes": 0,
                "total_bytes": size_bytes,
                "percent": 0,
            },
            "percent": 0,
            "output": deque(maxlen=600),
            "stderr_tail": deque(maxlen=20),
            "lines": 0,
            "cancel_requested": False,
            "timed_out": False,
            "proc": None,
            "pid": None,
            "dirs": dirs,
            "snapshot": snapshot,
        }
        _strata_install_prune_locked()
        _STRATA_INSTALL_JOBS[job["id"]] = job
        public = _strata_install_job_public(job)
    argv = [
        binary,
        "install",
        "--family",
        family,
        "--model",
        model,
        "--yes",
        "--no-start",
        "--output",
        "jsonl",
    ]
    envp = _strata_provision_run_env(binary)
    log_event(
        "system",
        f"strata catalog install start family={family} model={model} job={job['id']}",
    )
    threading.Thread(
        target=_strata_install_worker,
        args=(job, argv, envp, dirs, snapshot),
        daemon=True,
        name="strata-install",
    ).start()
    return 202, {
        "ok": True,
        "id": job["id"],
        "job_id": job["id"],
        "job": public,
    }


def _strata_install_active_public() -> dict | None:
    with _STRATA_INSTALL_LOCK:
        for job in _STRATA_INSTALL_JOBS.values():
            if job.get("status") in _STRATA_INSTALL_ACTIVE_STATUSES:
                return _strata_install_job_public(job)
    return None


def strata_install_status(job_id: str = ""):
    job_id = str(job_id or "").strip()
    with _STRATA_INSTALL_LOCK:
        if job_id:
            job = _STRATA_INSTALL_JOBS.get(job_id)
            if not job:
                return 404, {"ok": False, "error": "ไม่พบงานดาวน์โหลด Strata นี้"}
            public = _strata_install_job_public(job)
            return 200, {"ok": True, "job": public, "id": public["id"], "job_id": public["id"]}
        jobs = sorted(
            _STRATA_INSTALL_JOBS.values(),
            key=lambda j: j.get("started") or 0,
            reverse=True,
        )
        active = next(
            (j for j in jobs if j.get("status") in _STRATA_INSTALL_ACTIVE_STATUSES),
            None,
        )
        chosen = active or (jobs[0] if jobs else None)
        public = _strata_install_job_public(chosen) if chosen else None
        return 200, {
            "ok": True,
            "job": public,
            "jobs": [_strata_install_job_public(j) for j in jobs],
        }


def strata_install_cancel(job_id: str = ""):
    job_id = str(job_id or "").strip()
    proc = None
    with _STRATA_INSTALL_LOCK:
        job = None
        if job_id:
            job = _STRATA_INSTALL_JOBS.get(job_id)
        else:
            for candidate in _STRATA_INSTALL_JOBS.values():
                if candidate.get("status") in _STRATA_INSTALL_ACTIVE_STATUSES:
                    job = candidate
                    break
        if not job:
            return 404, {"ok": False, "error": "ไม่พบงานดาวน์โหลด Strata ที่กำลังทำงาน"}
        if job.get("status") not in _STRATA_INSTALL_ACTIVE_STATUSES:
            return 409, {
                "ok": False,
                "error": "งานดาวน์โหลด Strata นี้จบแล้ว",
                "error_code": "job_finished",
                "job": _strata_install_job_public(job),
            }
        job["cancel_requested"] = True
        job["status"] = "cancelling"
        job["latest_log"] = "กำลังยกเลิก…"
        proc = job.get("proc")
        public = _strata_install_job_public(job)
    if proc is not None:
        _strata_install_signal(proc, signal.SIGTERM)
        threading.Thread(
            target=_strata_install_kill_later,
            args=(proc, max(1.0, STRATA_STOP_TIMEOUT)),
            daemon=True,
        ).start()
    log_event("system", f"strata catalog install cancel job={job.get('id')}")
    return 200, {"ok": True, "cancelled": True, "job": public, "id": public["id"], "job_id": public["id"]}


def _strata_provision_install(binary: str, accepted: dict, on_event=None) -> dict:
    target = _strata_provision_target_dir()
    try:
        os.makedirs(target, exist_ok=True)
    except OSError as e:
        log_event("service", f"strata provision target mkdir failed: {str(e)[:200]}", "ERROR")
        return {"ok": False, "error": "mkdir", "setup_ran": False}
    dirs = _strata_provision_install_dirs()
    snapshot = _strata_provision_run_config_snapshot(dirs)
    argv = [
        binary,
        "install",
        "--family",
        accepted["family"],
        "--model",
        accepted["model"],
        "--gguf-dir",
        accepted["gguf_dir"],
        "--yes",
        "--no-start",
        "--output",
        "jsonl",
        "--vision",
        "no",
        "--mtp",
        "off",
        "--loop",
        "off",
    ]
    envp = _strata_provision_run_env(binary)
    done = None
    errors: list[dict] = []
    returncode = None
    if on_event is None:
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=STRATA_PROVISION_INSTALL_TIMEOUT,
                env=envp,
                stdin=subprocess.DEVNULL,
                cwd=HOME,
            )
        except subprocess.TimeoutExpired:
            log_event("service", "strata provision install timeout", "ERROR")
            return {"ok": False, "error": "timeout", "setup_ran": True}
        except Exception as e:
            log_event("service", f"strata provision install error: {str(e)[:200]}", "ERROR")
            return {"ok": False, "error": "exit", "exit_code": 1, "setup_ran": True}
        stdout = proc.stdout or ""
        returncode = proc.returncode
        if len(stdout) > 8 * 1024 * 1024:
            return {"ok": False, "error": "exit", "exit_code": 1, "setup_ran": True}
        lines = stdout.splitlines()[:5000]
    else:
        try:
            proc = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                env=envp,
                cwd=HOME,
            )
        except Exception as e:
            log_event("service", f"strata provision install error: {str(e)[:200]}", "ERROR")
            return {"ok": False, "error": "exit", "exit_code": 1, "setup_ran": True}
        timed_out = {"value": False}

        def _watch_install():
            try:
                proc.wait(timeout=STRATA_PROVISION_INSTALL_TIMEOUT)
            except subprocess.TimeoutExpired:
                timed_out["value"] = True
                try:
                    proc.kill()
                except Exception:
                    pass

        threading.Thread(target=_watch_install, daemon=True).start()
        lines = []
        total_chars = 0
        try:
            for line in proc.stdout:
                total_chars += len(line)
                if len(lines) < 8000:
                    lines.append(line)
                if total_chars > 8 * 1024 * 1024:
                    continue
                text = line.strip()
                if not text.startswith("{"):
                    if text:
                        try:
                            on_event({"event": "log", "message": text[:500]})
                        except Exception:
                            pass
                    continue
                try:
                    event_obj = json.loads(text)
                except Exception:
                    try:
                        on_event({"event": "log", "message": text[:500]})
                    except Exception:
                        pass
                    continue
                if isinstance(event_obj, dict):
                    try:
                        on_event(event_obj)
                    except Exception:
                        pass
        finally:
            try:
                proc.stdout.close()
            except Exception:
                pass
        returncode = proc.wait()
        if timed_out["value"]:
            log_event("service", "strata provision install timeout", "ERROR")
            return {"ok": False, "error": "timeout", "setup_ran": True}
        if total_chars > 8 * 1024 * 1024:
            return {"ok": False, "error": "exit", "exit_code": 1, "setup_ran": True}
    for line in lines:
        text = line.strip()
        if not text.startswith("{"):
            continue
        try:
            event_obj = json.loads(text)
        except Exception:
            continue
        if not isinstance(event_obj, dict):
            continue
        name = event_obj.get("event")
        if name == "error":
            errors.append(event_obj)
        elif name == "done":
            done = event_obj
    done_exit = None
    if isinstance(done, dict):
        raw_exit = done.get("exit_code")
        if type(raw_exit) is int:
            done_exit = raw_exit
    code = returncode if returncode else done_exit
    if code is None:
        code = 0
    if errors or code != 0:
        detail = ""
        if errors:
            detail = str(errors[-1].get("message") or errors[-1].get("hint") or "")[:300]
        log_event(
            "service",
            f"strata provision install failed code={code} detail={detail}",
            "ERROR",
        )
        return {
            "ok": False,
            "error": "exit",
            "exit_code": int(code or 1),
            "setup_ran": True,
            "detail": detail,
        }
    done_run = done.get("run_config") if isinstance(done, dict) else None
    run_config = _strata_provision_find_new_run_config(done_run, dirs, snapshot)
    if not run_config:
        log_event("service", "strata provision found no new run config", "ERROR")
        return {"ok": False, "error": "no_config", "setup_ran": True}
    return {
        "ok": True,
        "run_config": run_config,
        "setup_ran": True,
    }


def _strata_provision_save_recipe(model: str, recipe: dict) -> None:
    cfg, cfg_path = read_model_config(model)
    allowed = ("schema_version", "family", "model", "basename", "dir_name", "run_config")
    cfg["strata_provision"] = {
        key: recipe[key] for key in allowed if key in recipe and recipe[key] is not None
    }
    write_json(cfg_path, cfg)


def _strata_file_save_link(
    model_key: str,
    recipe: dict,
    file_entry: dict,
    run_config_path: str,
) -> dict:
    """Persist a prepared .strata file as a llama-swap model config."""
    model_key = str(model_key or "").strip()
    cfg_path = model_config_path(model_key)
    existing = read_json(cfg_path, {})
    cfg = dict(existing) if isinstance(existing, dict) else {}
    cfg.setdefault("preset", "")
    if not isinstance(cfg.get("operation"), dict):
        cfg["operation"] = {"fields": []}
    if not isinstance(cfg.get("load"), dict):
        cfg["load"] = {"fields": []}
    cfg["backend"] = "llama-swap"
    cfg.pop("strata_profile", None)
    allowed = ("schema_version", "family", "model", "basename", "dir_name", "run_config")
    cfg["strata_provision"] = {
        key: recipe[key]
        for key in allowed
        if key in recipe and recipe[key] is not None
    }
    source_path = os.path.realpath(str(file_entry.get("path") or ""))
    link = {
        "schema_version": 1,
        "key": file_entry.get("key") or file_entry.get("id"),
        "id": file_entry.get("id") or file_entry.get("key"),
        "path": source_path,
        "link_path": file_entry.get("link_path"),
        "filename": file_entry.get("filename"),
        "display_name": file_entry.get("display_name"),
        "run_config": os.path.basename(run_config_path),
        "run_config_path": os.path.abspath(run_config_path),
        "model_key": model_key,
    }
    cfg["strata_file"] = link
    write_json(cfg_path, cfg)
    return cfg_path


def _strata_prepare_log(job: dict, line, max_len: int = 2000) -> None:
    clean = ANSI.sub("", str(line)).rstrip("\r\n")
    if not clean.strip():
        return
    with _STRATA_PREPARE_LOCK:
        job["output"].append(clean[:max_len])
        job["lines"] = len(job["output"])
        job["latest_log"] = clean[:max_len]


def _strata_prepare_handle_event(job: dict, evt: dict) -> None:
    if not isinstance(evt, dict):
        return
    name = str(evt.get("event") or "").strip().lower()
    if not name:
        return
    if name == "step":
        try:
            n = int(evt.get("n"))
        except Exception:
            n = evt.get("n")
        title = str(evt.get("title") or "").strip()
        with _STRATA_PREPARE_LOCK:
            progress = job.setdefault("progress", {})
            progress["step"] = n
            progress["title"] = title
            job["latest_log"] = f"Step {n}: {title}".strip()
        _strata_prepare_log(job, f"[step {n}] {title}")
    elif name == "progress":
        label = str(evt.get("label") or "").strip()
        try:
            done = int(evt.get("done_bytes") or 0)
        except Exception:
            done = 0
        try:
            total = int(evt.get("total_bytes") or 0)
        except Exception:
            total = 0
        done = max(0, done)
        total = max(0, total)
        percent = 100 if total > 0 and done >= total else (
            int(done * 100 / total) if total > 0 else 0
        )
        percent = max(0, min(100, percent))
        line = (
            f"{label}: {percent}% ({done / 1e9:.2f} / {total / 1e9:.2f} GB)"
            if label
            else f"{percent}% ({done / 1e9:.2f} / {total / 1e9:.2f} GB)"
        )
        with _STRATA_PREPARE_LOCK:
            progress = job.setdefault("progress", {})
            progress.update(
                {
                    "label": label,
                    "done_bytes": done,
                    "total_bytes": total,
                    "percent": percent,
                }
            )
            job["percent"] = percent
            job["latest_log"] = line[:2000]
        _strata_prepare_log(job, line)
    elif name == "ok":
        msg = str(evt.get("message") or "").strip()
        _strata_prepare_log(job, f"[ok] {msg}")
    elif name == "warning":
        msg = str(evt.get("message") or "").strip()
        _strata_prepare_log(job, f"[warning] {msg}")
    elif name == "error":
        msg = str(evt.get("message") or "").strip()
        hint = str(evt.get("hint") or "").strip()
        _strata_prepare_log(job, f"[error] {msg}" + (f" — {hint}" if hint else ""))
    elif name == "done":
        if evt.get("exit_code") not in (None, 0):
            _strata_prepare_log(job, f"[done] exit_code={evt.get('exit_code')}")
        elif evt.get("run_config"):
            _strata_prepare_log(job, f"[done] run_config={evt.get('run_config')}")
    elif name == "log":
        msg = str(evt.get("message") or "").strip()
        if msg:
            _strata_prepare_log(job, msg)


def _strata_prepare_prune_locked() -> None:
    finished = [
        j
        for j in _STRATA_PREPARE_JOBS.values()
        if j.get("status") not in _STRATA_PREPARE_ACTIVE_STATUSES
    ]
    excess = len(finished) - _STRATA_PREPARE_KEEP
    if excess <= 0:
        return
    finished.sort(key=lambda j: j.get("finished") or j.get("started") or 0.0)
    for old in finished[:excess]:
        _STRATA_PREPARE_JOBS.pop(old.get("id"), None)


def _strata_prepare_job_public(job: dict, tail: int = 80) -> dict:
    with _STRATA_PREPARE_LOCK:
        out = list(job.get("output") or [])
        progress = dict(job.get("progress") or {})
        started = job.get("started")
        finished = job.get("finished")
        percent = progress.get("percent")
        if percent is None:
            percent = job.get("percent") or 0
        latest = job.get("latest_log")
        if not latest and out:
            latest = out[-1]
        return {
            "id": job.get("id"),
            "job_id": job.get("id"),
            "job": "strata-prepare",
            "file_key": job.get("file_key"),
            "file_id": job.get("file_id"),
            "filename": job.get("filename"),
            "path": job.get("path"),
            "mode": job.get("mode") or "prepare",
            "status": job.get("status"),
            "started": started,
            "finished": finished,
            "elapsed": round((finished or time.time()) - started, 1)
            if started
            else 0,
            "progress": progress,
            "percent": percent,
            "latest_log": latest,
            "lines": job.get("lines") or len(out),
            "output": out[-max(1, int(tail)):],
            "model_key": job.get("model_key"),
            "run_config": job.get("run_config"),
            "error": job.get("error"),
            "error_code": job.get("error_code"),
            "error_hint": job.get("error_hint"),
        }


def _strata_prepare_matches_file(job: dict, file_key: str, path: str) -> bool:
    fk = str(file_key or "").strip()
    if fk and fk in (job.get("file_key"), job.get("file_id")):
        return True
    if path:
        try:
            p_real = os.path.normcase(os.path.realpath(path))
        except OSError:
            p_real = os.path.normcase(os.path.abspath(path))
        j_path = str(job.get("path") or "")
        if j_path:
            try:
                j_real = os.path.normcase(os.path.realpath(j_path))
            except OSError:
                j_real = os.path.normcase(os.path.abspath(j_path))
            if p_real and p_real == j_real:
                return True
    return False


def _strata_prepare_latest_job_for_file(file_key, path) -> dict | None:
    file_key = str(file_key or "").strip()
    path = str(path or "").strip()
    with _STRATA_PREPARE_LOCK:
        matches = [
            j
            for j in _STRATA_PREPARE_JOBS.values()
            if _strata_prepare_matches_file(j, file_key, path)
        ]
        if not matches:
            return None
        matches.sort(
            key=lambda j: (
                1 if j.get("status") in _STRATA_PREPARE_ACTIVE_STATUSES else 0,
                j.get("started") or 0.0,
            ),
            reverse=True,
        )
        return _strata_prepare_job_public(matches[0], tail=60)


def strata_prepare_status(job_id: str = "", file_ref: str = ""):
    job_id = str(job_id or "").strip()
    file_ref = str(file_ref or "").strip()
    with _STRATA_PREPARE_LOCK:
        if job_id:
            job = _STRATA_PREPARE_JOBS.get(job_id)
            if not job:
                return 404, {"ok": False, "error": "ไม่พบงาน Prepare นี้"}
            return 200, {"ok": True, "job": _strata_prepare_job_public(job)}
        if file_ref:
            for job in sorted(
                _STRATA_PREPARE_JOBS.values(),
                key=lambda j: j.get("started") or 0.0,
                reverse=True,
            ):
                if _strata_prepare_matches_file(job, file_ref, file_ref):
                    return 200, {"ok": True, "job": _strata_prepare_job_public(job)}
        return 404, {"ok": False, "error": "ไม่พบงาน Prepare"}


def _strata_prepare_worker(job: dict, entry: dict, binary: str) -> None:
    mode = job.get("mode") or "prepare"
    file_key = str(entry.get("key") or entry.get("id") or "")
    source_path = os.path.realpath(str(entry.get("path") or ""))
    job["status"] = "running"

    def fail(code: str, message: str, hint: str = "") -> None:
        job["status"] = "error"
        job["error_code"] = code
        job["error"] = message
        if hint:
            job["error_hint"] = hint
        _strata_prepare_log(job, f"[error] {message}" + (f" — {hint}" if hint else ""))
        log_event(
            "service",
            f"strata file prepare failed file={file_key} code={code} error={message[:200]}",
            "ERROR",
        )

    try:
        if mode == "resync":
            link_row = None
            links = _strata_file_links_by_real()
            link_row = links.get(os.path.normcase(source_path))
            model_key = (link_row or {}).get("model_key")
            if not model_key:
                fail(
                    "link_missing",
                    "ไม่พบข้อมูลโมเดลที่ผูกกับไฟล์ .strata นี้ — กด Prepare ใหม่",
                )
                return
            job["model_key"] = model_key
            _strata_prepare_log(job, f"กำลังซิงก์ llama-swap สำหรับ {model_key}…")
            sync = resync_llama_swap(reason=f"strata-file-prepare:{model_key}")
            load_registry(force=True)
            if not sync.get("ok"):
                detail = sync.get("error") or sync.get("sudo_error") or sync.get("output") or ""
                fail(
                    "resync_failed",
                    "ซิงก์ llama-swap ไม่สำเร็จ",
                    str(detail)[:300],
                )
                return
            reg_m = registry_model(model_key)
            if not reg_m:
                fail(
                    "resync_missing",
                    "ซิงก์ llama-swap แล้วแต่ไม่พบโมเดลนี้ใน registry",
                )
                return
            job["status"] = "done"
            job["percent"] = 100
            job["run_config"] = link_row.get("link", {}).get("run_config_path")
            _strata_prepare_log(job, f"[done] {model_key} พร้อมใช้งานผ่าน llama-swap")
            return

        binary = binary or strata_binary()
        if not binary:
            fail(
                "strata_not_installed",
                "ยังไม่ได้ติดตั้ง Strata — ติดตั้งก่อนแล้วลองใหม่",
            )
            return
        job["progress"] = {"step": 1, "title": "สแกนไฟล์ .strata", "percent": 5}
        job["percent"] = 5
        _strata_prepare_log(
            job,
            f"[step 1/4] สแกนไฟล์ {entry.get('filename') or os.path.basename(source_path)} ด้วย Strata…",
        )
        scan_data, scan_err = _strata_provision_scan(binary, source_path)
        if scan_err:
            fail(
                "scan_failed",
                "ตรวจสอบไฟล์ .strata ด้วย Strata scan ไม่สำเร็จ",
                "ลองใหม่ภายหลัง หรือตรวจสอบว่า Strata ทำงานได้",
            )
            return
        accepted = _strata_provision_accept_build(scan_data, source_path)
        if not accepted:
            fail(
                "unsupported",
                "ไฟล์ .strata นี้ไม่ใช่ build ที่ Strata รองรับครบถ้วน",
                "ตรวจสอบว่ามีไฟล์ companion (PLE/tokenizer) ครบ หรือติดตั้งผ่าน Strata Setup ด้วยตัวเอง",
            )
            return
        _strata_prepare_log(
            job,
            f"[step 1/4] พบ build: family={accepted.get('family')} model={accepted.get('model')}",
        )
        job["progress"] = {
            "step": 2,
            "title": "ติดตั้ง run config ด้วย Strata",
            "percent": 15,
        }
        job["percent"] = 15
        _strata_prepare_log(
            job,
            f"[step 2/4] สร้าง run config สำหรับ {accepted.get('family')}/{accepted.get('model')}…",
        )

        def on_event(evt):
            _strata_prepare_handle_event(job, evt)

        installed = _strata_provision_install(binary, accepted, on_event=on_event)
        if not installed.get("ok"):
            kind = installed.get("error")
            if kind == "timeout":
                fail(
                    "timeout",
                    "ติดตั้ง Strata ไม่ทันเวลา — ลองใหม่ภายหลัง",
                    "ตรวจสอบ log ของ Strata Setup หรือรัน strata install ด้วยตัวเอง",
                )
            elif kind == "no_config":
                fail(
                    "no_config",
                    "ติดตั้ง Strata แล้วแต่ไม่พบ run config ที่สร้างใหม่",
                    "ตรวจสอบโฟลเดอร์ติดตั้งของ Strata",
                )
            elif kind == "mkdir":
                fail(
                    "mkdir",
                    "สร้างโฟลเดอร์ติดตั้ง Strata ไม่สำเร็จ",
                    "ตรวจสอบสิทธิ์การเขียนโฟลเดอร์ข้อมูลผู้ใช้",
                )
            else:
                code = int(installed.get("exit_code") or 1)
                fail(
                    "install_failed",
                    f"ติดตั้ง Strata ไม่สำเร็จ (exit {code})",
                    str(installed.get("detail") or "ตรวจสอบ log ด้านบนหรือรัน strata install ด้วยตัวเอง"),
                )
            return
        run_config = str(installed.get("run_config") or "")
        if not run_config or not os.path.isfile(run_config):
            fail("no_config", "ไม่พบไฟล์ run config หลังติดตั้ง")
            return
        run_config_name = os.path.basename(run_config)
        if not _strata_provision_run_config_name_ok(run_config_name):
            fail("invalid_config", "ชื่อ run config ที่สร้างไม่ถูกต้อง")
            return
        model_key = run_config_name[:-5]
        if (
            not model_key.startswith("strata-")
            or ".." in model_key
            or not re.fullmatch(r"[A-Za-z0-9._@\-]+", model_key)
        ):
            fail("invalid_model_key", "ชื่อโมเดลที่ได้จาก run config ไม่ถูกต้อง")
            return
        job["model_key"] = model_key
        job["run_config"] = os.path.abspath(run_config)
        job["progress"] = {
            "step": 3,
            "title": "บันทึกสูตรและผูกไฟล์ .strata",
            "percent": 85,
        }
        job["percent"] = max(int(job.get("percent") or 0), 85)
        _strata_prepare_log(job, f"[step 3/4] บันทึก config โมเดล {model_key}…")
        recipe = {
            "schema_version": 1,
            "family": accepted["family"],
            "model": accepted["model"],
            "basename": accepted["basename"],
            "dir_name": accepted["dir_name"],
            "run_config": run_config_name,
        }
        try:
            _strata_file_save_link(model_key, recipe, entry, run_config)
        except Exception as e:
            fail(
                "save_failed",
                "บันทึกข้อมูลโมเดลที่ผูกกับ .strata ไม่สำเร็จ",
                str(e)[:200],
            )
            return
        _invalidate_strata_model_caches()
        load_registry(force=True)
        job["progress"] = {
            "step": 4,
            "title": "ซิงก์ llama-swap",
            "percent": 92,
        }
        job["percent"] = 92
        _strata_prepare_log(job, "[step 4/4] ซิงก์ config llama-swap…")
        sync = resync_llama_swap(reason=f"strata-file-prepare:{model_key}")
        load_registry(force=True)
        if not sync.get("ok"):
            detail = sync.get("error") or sync.get("sudo_error") or sync.get("output") or ""
            fail(
                "resync_failed",
                "เตรียมไฟล์เสร็จแล้วแต่ซิงก์ llama-swap ไม่สำเร็จ",
                str(detail)[:300],
            )
            return
        if not registry_model(model_key):
            fail(
                "resync_missing",
                "ซิงก์ llama-swap แล้วแต่ไม่พบโมเดลนี้ใน registry",
                "ลองกด Prepare/Resync อีกครั้ง",
            )
            return
        job["status"] = "done"
        job["percent"] = 100
        job["progress"] = {
            "step": 4,
            "title": "พร้อมใช้งาน",
            "percent": 100,
        }
        _strata_prepare_log(
            job,
            f"[done] {model_key} พร้อมใช้งานผ่าน llama-swap (run config: {run_config_name})",
        )
        log_event(
            "service",
            f"strata file prepared file={file_key} model={model_key} config={run_config_name}",
        )
    except Exception as e:
        fail("exception", f"Prepare ไม่สำเร็จ: {str(e)[:200]}")
    finally:
        job["finished"] = time.time()
        try:
            _invalidate_strata_model_caches()
        except Exception:
            pass


def strata_prepare_start(body):
    data = body if isinstance(body, dict) else {"file": str(body or "")}
    raw_ref = (
        data.get("file")
        or data.get("key")
        or data.get("id")
        or data.get("path")
        or ""
    )
    ref = str(raw_ref or "").strip()
    if not ref:
        return 400, {"ok": False, "error": "file is required"}
    files = _merged_strata_files()
    entry = None
    for item in files:
        if ref in (
            str(item.get("key") or ""),
            str(item.get("id") or ""),
            str(item.get("path") or ""),
            str(item.get("link_path") or ""),
        ):
            entry = item
            break
    if entry is None and os.path.isabs(ref):
        real = os.path.realpath(ref)
        for item in files:
            try:
                if os.path.realpath(str(item.get("path") or "")) == real:
                    entry = item
                    break
            except OSError:
                continue
    if entry is None:
        return 404, {
            "ok": False,
            "error": "ไม่พบไฟล์ .strata นี้ — กด Refresh แล้วลองใหม่",
        }
    if not entry.get("strata_installed"):
        return 409, {
            "ok": False,
            "error": "ยังไม่ได้ติดตั้ง Strata — ติดตั้ง Strata ก่อนจึงจะ Prepare ได้",
            "error_code": "strata_not_installed",
            "needs_install": True,
            "component": "strata",
            "file_key": entry.get("key") or entry.get("id"),
        }
    if entry.get("ready"):
        with _STRATA_PREPARE_LOCK:
            latest = None
            for job in sorted(
                _STRATA_PREPARE_JOBS.values(),
                key=lambda j: j.get("started") or 0.0,
                reverse=True,
            ):
                if _strata_prepare_matches_file(
                    job, entry.get("key") or entry.get("id"), entry.get("path")
                ):
                    latest = _strata_prepare_job_public(job, tail=40)
                    break
        return 200, {
            "ok": True,
            "already_prepared": True,
            "model_key": entry.get("model_key"),
            "run_config": entry.get("run_config"),
            **({"job": latest} if latest else {}),
        }
    file_key = str(entry.get("key") or entry.get("id") or "")
    source_path = str(entry.get("path") or "")
    with _STRATA_PREPARE_LOCK:
        for existing in _STRATA_PREPARE_JOBS.values():
            if existing.get("status") not in _STRATA_PREPARE_ACTIVE_STATUSES:
                continue
            if _strata_prepare_matches_file(existing, file_key, source_path):
                return 202, {
                    "ok": True,
                    "existing": True,
                    "job": _strata_prepare_job_public(existing),
                }
        mode = "resync" if entry.get("prepared") else "prepare"
        job = {
            "id": secrets.token_urlsafe(9),
            "job": "strata-prepare",
            "mode": mode,
            "file_key": file_key,
            "file_id": entry.get("id") or file_key,
            "filename": entry.get("filename") or os.path.basename(source_path),
            "path": source_path,
            "status": "queued",
            "started": time.time(),
            "finished": None,
            "progress": {
                "step": 0,
                "title": "รอเริ่ม Prepare" if mode == "prepare" else "รอซิงก์ llama-swap",
                "percent": 0,
            },
            "percent": 0,
            "latest_log": "",
            "output": deque(maxlen=400),
            "lines": 0,
            "model_key": entry.get("model_key"),
            "run_config": entry.get("run_config"),
            "error": None,
            "error_code": None,
            "error_hint": None,
        }
        _STRATA_PREPARE_JOBS[job["id"]] = job
        _strata_prepare_prune_locked()
        public = _strata_prepare_job_public(job, tail=40)
    log_event(
        "service",
        f"strata file prepare start file={file_key} mode={mode} job={job['id']}",
    )
    threading.Thread(
        target=_strata_prepare_worker,
        args=(job, dict(entry), strata_binary() if mode != "resync" else ""),
        daemon=True,
    ).start()
    return 202, {"ok": True, "job": public}


def _strata_auto_provision(
    model: str, cfg: dict | None = None, reg_m: dict | None = None, trigger: str = "settings"
) -> dict:
    model = str(model or "").strip()
    if not model:
        return _strata_provision_payload("not_needed", True)
    if not isinstance(cfg, dict):
        try:
            cfg, _cfg_path = read_model_config(model)
        except Exception:
            cfg = {}
    if cfg.get("backend") != "strata":
        return _strata_provision_payload("not_needed", True)
    with _strata_provision_lock:
        return _strata_auto_provision_locked(model, cfg, reg_m, trigger)


def _strata_auto_provision_locked(
    model: str, cfg: dict, reg_m: dict | None, trigger: str
) -> dict:
    env_ref = str(env("STRATA_PROFILE") or "").strip()
    cfg_ref = (
        str(cfg.get("strata_profile")).strip()
        if isinstance(cfg.get("strata_profile"), str)
        else ""
    )
    if env_ref or cfg_ref:
        return _strata_provision_payload(
            "skipped",
            True,
            guidance="ระบุ strata_profile ไว้แล้ว — ข้ามการสร้าง run config อัตโนมัติ",
        )
    recipe, recipe_err = _strata_recipe_from_cfg(cfg)
    if recipe_err:
        return _strata_provision_payload(
            "error",
            False,
            error="ข้อมูล strata_provision ใน config ไม่ถูกต้อง — แก้ไขหรือลบออกแล้วลองใหม่",
        )
    resolution = _strata_resolve_profile(model, cfg, reg_m)
    if resolution.get("ok"):
        fields = {"profile": resolution.get("profile")}
        if recipe:
            fields.update(
                {
                    "family": recipe["family"],
                    "model": recipe["model"],
                    "basename": recipe["basename"],
                }
            )
        return _strata_provision_payload("ready", True, **fields)
    if trigger == "settings_get" and not recipe:
        return _strata_provision_payload("not_needed", True)
    binary = strata_binary()
    recipe_fields = {}
    if recipe:
        recipe_fields = {
            "family": recipe["family"],
            "model": recipe["model"],
            "basename": recipe["basename"],
        }
    if not binary:
        return _strata_provision_payload(
            "skipped",
            True,
            guidance="ยังไม่ได้ติดตั้ง Strata — ติดตั้งในแผง Components หรือรัน ./install.sh --with-strata",
            **recipe_fields,
        )
    reg = reg_m if isinstance(reg_m, dict) and reg_m else (registry_model(model) or {})
    candidates = _strata_discover_model_files(model, reg, recipe)
    if not candidates:
        return _strata_provision_payload(
            "missing_files",
            False,
            error="ไม่พบไฟล์โมเดล GGUF หรือ .strata ในเครื่องสำหรับสร้าง Strata run config",
            guidance="วางไฟล์โมเดล (GGUF หรือ .strata พร้อมไฟล์ companion/tokenizer) ไว้ในโฟลเดอร์โมเดล หรือติดตั้งผ่าน Strata Setup/strata launch แล้วลองใหม่",
            **recipe_fields,
        )
    chosen = None
    scan_failed = False
    source_basename = None
    unsupported_download_gb = None
    for candidate in candidates[:3]:
        source_basename = os.path.basename(candidate)
        scan_data, scan_err = _strata_provision_scan(binary, candidate)
        if scan_err:
            scan_failed = True
            break
        if isinstance(scan_data, dict):
            builds = scan_data.get("builds")
            if isinstance(builds, list):
                for build in builds:
                    if not isinstance(build, dict):
                        continue
                    gb = build.get("download_gb")
                    if isinstance(gb, (int, float)) and not isinstance(gb, bool):
                        unsupported_download_gb = float(gb)
                        break
        accepted = _strata_provision_accept_build(scan_data, candidate)
        if accepted:
            chosen = accepted
            break
    if scan_failed or chosen is None:
        if scan_failed:
            return _strata_provision_payload(
                "error",
                False,
                error="ตรวจสอบไฟล์โมเดลด้วย Strata scan ไม่สำเร็จ — ลองใหม่ภายหลัง",
                source_basename=source_basename,
                **recipe_fields,
            )
        return _strata_provision_payload(
            "unsupported",
            False,
            error="ไฟล์โมเดลนี้ไม่ใช่ build ที่ Strata รองรับครบถ้วน — ไม่ดาวน์โหลดหรือติดตั้งอัตโนมัติ",
            guidance="ใช้ไฟล์ GGUF หรือ .strata ที่ตรงกับ build ที่ Strata เผยแพร่ พร้อมไฟล์ PLE/tokenizer ที่ครบ หรือติดตั้งผ่าน Strata Setup/strata launch ด้วยตัวเอง",
            source_basename=source_basename,
            download_gb=unsupported_download_gb,
            **recipe_fields,
        )
    if recipe and (
        recipe["family"] != chosen["family"] or recipe["model"] != chosen["model"]
    ):
        return _strata_provision_payload(
            "error",
            False,
            error="ไฟล์โมเดลที่พบไม่ตรงกับ strata_provision ที่บันทึกไว้ — ตรวจสอบไฟล์หรือลบสูตรเดิม",
            family=chosen["family"],
            model=chosen["model"],
            basename=chosen["basename"],
            source_basename=chosen["source_basename"],
            download_gb=chosen["download_gb"],
        )
    common = {
        "family": chosen["family"],
        "model": chosen["model"],
        "basename": chosen["basename"],
        "source_basename": chosen["source_basename"],
        "download_gb": chosen["download_gb"],
    }
    installed = _strata_provision_install(binary, chosen)
    if not installed.get("ok"):
        kind = installed.get("error")
        setup_ran = bool(installed.get("setup_ran"))
        if kind == "mkdir":
            return _strata_provision_payload(
                "error",
                False,
                error="สร้างโฟลเดอร์ติดตั้ง Strata ไม่สำเร็จ — ตรวจสอบสิทธิ์การเขียน",
                setup_ran=setup_ran,
                **common,
            )
        if kind == "timeout":
            return _strata_provision_payload(
                "error",
                False,
                error="ติดตั้ง Strata ไม่ทันเวลา — ลองใหม่ภายหลัง",
                guidance="ตรวจสอบ log ของ Strata Setup หรือรัน strata install ด้วยตัวเองแล้วลองใหม่",
                setup_ran=setup_ran,
                **common,
            )
        if kind == "no_config":
            return _strata_provision_payload(
                "error",
                False,
                error="ติดตั้ง Strata แล้วแต่ไม่พบ run config ที่สร้างใหม่ — ตรวจสอบโฟลเดอร์ติดตั้งของ Strata",
                setup_ran=setup_ran,
                **common,
            )
        code = int(installed.get("exit_code") or 1)
        return _strata_provision_payload(
            "error",
            False,
            error=f"ติดตั้ง Strata ไม่สำเร็จ (exit {code})",
            guidance="ตรวจสอบ log ของ Strata Setup หรือรัน strata install ด้วยตัวเองแล้วลองใหม่",
            setup_ran=setup_ran,
            **common,
        )
    run_config = installed["run_config"]
    new_recipe = {
        "schema_version": 1,
        "family": chosen["family"],
        "model": chosen["model"],
        "basename": chosen["basename"],
        "dir_name": chosen["dir_name"],
        "run_config": os.path.basename(run_config),
    }
    try:
        _strata_provision_save_recipe(model, new_recipe)
    except Exception as e:
        log_event("service", f"strata provisioning recipe save failed: {str(e)[:200]}", "ERROR")
        return _strata_provision_payload(
            "error",
            False,
            error="บันทึกข้อมูล strata_provision ไม่สำเร็จ — ตรวจสอบสิทธิ์โฟลเดอร์ state",
            setup_ran=True,
            profile=run_config,
            **common,
        )
    log_event(
        "service",
        f"strata provisioned model={model} family={chosen['family']} "
        f"strata_model={chosen['model']} config={os.path.basename(run_config)}",
    )
    return _strata_provision_payload(
        "provisioned",
        True,
        setup_ran=True,
        recipe_saved=True,
        profile=run_config,
        **common,
    )


def model_backend_info(
    model: str, cfg: dict | None = None, reg_m: dict | None = None, include_plan: bool = True
) -> dict:
    """Backend selection + Strata capability metadata for one model."""
    if cfg is None:
        cfg, _cfg_path = read_model_config(model)
    if reg_m is None:
        reg_m = registry_model(model) or {}
    native = _strata_is_native(model, reg_m)
    if native and not (
        isinstance(reg_m, dict) and reg_m.get("strata_native") is True
    ):
        cand = _strata_native_registry_model(str(model or "").strip())
        if cand:
            reg_m = _strata_native_model_meta(cand)
    arch = "strata-native" if native else reg_m.get("architecture")
    try:
        strata = components_status(False)["components"].get("strata", {})
    except Exception:
        strata = {}
    installed = bool(strata.get("installed"))
    supported = True if native else bool(arch and arch in STRATA_ARCH_SET)
    available = bool(installed and supported)
    try:
        port = int(cfg.get("strata_port") or STRATA_PORT)
    except Exception:
        port = STRATA_PORT
    backend = cfg.get("backend")
    if native:
        backend = "strata"
    elif backend not in ("llama-swap", "strata"):
        backend = "llama-swap"
    allowed_backends = (
        ["strata"]
        if native
        else (["llama-swap", "strata"] if available else ["llama-swap"])
    )
    info = {
        "backend": backend,
        "strata_port": port,
        "architecture": arch,
        "supported_architectures": list(STRATA_SUPPORTED_ARCHS),
        "allowed_backends": allowed_backends,
        "strata_supported": supported,
        "strata_installed": installed,
        "strata_available": available,
        "strata_native": native,
        "strata_default_port": STRATA_PORT,
        "strata_profile": (
            str(cfg.get("strata_profile")).strip()
            if isinstance(cfg.get("strata_profile"), str)
            else ""
        ),
        "strata_profile_resolved": None,
        "strata_profile_error": None,
        "strata_resources": None,
        "strata_assets": None,
    }
    try:
        info.update(
            _strata_model_runtime_fields(
                model, cfg, probe_external=(backend == "strata")
            )
        )
    except Exception:
        info.update(
            {
                "strata_state": "stopped",
                "strata_pid": None,
                "strata_effective_port": port,
                "strata_url": strata_url_for_port(port),
                "strata_managed": False,
                "strata_external": False,
                "strata_fallback_port": None,
                "strata_error": None,
                "strata_context_length": None,
                "strata_command": None,
                "strata_running": False,
                "strata_resources": None,
                "strata_assets": None,
            }
        )
    if include_plan:
        plan = strata_serve_plan(model, cfg)
        info["strata_plan"] = plan
        info["strata_profile_resolved"] = plan.get("strata_profile_resolved")
        info["strata_profile_error"] = plan.get("strata_profile_error")
        info["strata_assets"] = plan.get("strata_assets")
    return info


def _strata_stop_for_llama_route(reason: str = "route-llama-swap") -> dict | None:
    snap = strata_runtime_snapshot()
    if snap.get("managed") or (
        snap.get("state") == "error" and not snap.get("external")
    ):
        return strata_stop_managed(reason=reason, only_model=None)
    return None


def model_backend_route(model: str) -> dict:
    """Resolve the effective chat backend for a model (auto-start/stop Strata)."""
    requested = str(model or "").strip()
    route_model = requested
    try:
        if requested and requested not in load_registry().get("index", {}):
            alias = _strata_native_alias_key(requested)
            if alias:
                route_model = alias
    except Exception:
        pass
    try:
        cfg, _cfg_path = read_model_config(route_model)
    except Exception:
        return {"ok": True, "backend": "llama-swap", "base": LLAMA_SWAP}
    if cfg.get("backend") != "strata":
        stop_res = _strata_stop_for_llama_route()
        out = {
            "ok": True,
            "backend": "llama-swap",
            "base": LLAMA_SWAP,
            "model": route_model,
        }
        if requested and requested != route_model:
            out["requested_model"] = requested
        if stop_res is not None:
            out["strata_stop"] = stop_res
        return out
    model = route_model
    plan = strata_serve_plan(model, cfg)
    reg_m = registry_model(model) or {}
    native = _strata_is_native(model, cfg)
    arch = "strata-native" if native else reg_m.get("architecture")
    if not native and arch not in STRATA_ARCH_SET:
        return {
            "ok": False,
            "status": 409,
            "backend": "strata",
            "port": plan["port"],
            "url": plan["url"],
            "error": (
                "Strata ไม่รองรับสถาปัตยกรรมของโมเดลนี้"
                f" ({arch or 'unknown'}) — รองรับเฉพาะ "
                + ", ".join(STRATA_SUPPORTED_ARCHS)
            ),
        }
    if not strata_binary():
        return {
            "ok": False,
            "status": 503,
            "backend": "strata",
            "port": plan["port"],
            "url": plan["url"],
            "error": "ยังไม่ได้ติดตั้ง Strata — ติดตั้งในแผง Components หรือรัน ./install.sh --with-strata",
        }
    res = strata_start_managed(model, cfg, plan, unload_llama=True)
    if not res.get("ok"):
        return {
            "ok": False,
            "status": int(res.get("status") or 503),
            "backend": "strata",
            "model": model,
            "port": res.get("port") or plan["port"],
            "url": res.get("url") or plan["url"],
            "state": res.get("state") or "error",
            "pid": res.get("pid"),
            "managed": bool(res.get("managed")),
            "external": bool(res.get("external")),
            "error": res.get("error") or "เริ่ม Strata ไม่สำเร็จ",
            "profile": res.get("profile") or plan.get("profile"),
            "profile_ok": res.get("profile_ok", plan.get("profile_ok")),
            "profile_error": res.get("profile_error", plan.get("profile_error")),
            "profile_source": res.get("profile_source", plan.get("profile_source")),
            "profile_kind": res.get("profile_kind", plan.get("profile_kind")),
            "profile_resolved_path": res.get(
                "profile_resolved_path", plan.get("profile_resolved_path")
            ),
            "profiles_searched": res.get(
                "profiles_searched", plan.get("profiles_searched") or []
            ),
            "log_tail": res.get("log_tail")
            or (res.get("runtime") or {}).get("log_tail")
            or [],
            **(
                {"strata_provision": res.get("strata_provision")}
                if res.get("strata_provision") is not None
                else {}
            ),
        }
    return {
        "ok": True,
        "backend": "strata",
        "base": res["url"],
        "port": res.get("port"),
        "configured_port": res.get("configured_port"),
        "fallback_port": res.get("fallback_port"),
        "url": res["url"],
        "model": model,
        **({"requested_model": requested} if requested and requested != model else {}),
        "state": res.get("state"),
        "running": res.get("running"),
        "managed": res.get("managed"),
        "external": res.get("external"),
        "already_running": bool(res.get("already_running")),
        "pid": res.get("pid"),
        "note": res.get("note"),
        "strata": res,
        **(
            {"strata_provision": res.get("strata_provision")}
            if res.get("strata_provision") is not None
            else {}
        ),
    }


def model_route_error_payload(route: dict) -> dict:
    route = route if isinstance(route, dict) else {}
    err_obj = {
        "ok": False,
        "backend": route.get("backend") or "strata",
        "error": route.get("error") or "Strata backend unavailable",
        "state": route.get("state") or "error",
        "port": route.get("port"),
        "url": route.get("url"),
    }
    if route.get("model"):
        err_obj["model"] = route.get("model")
    if route.get("log_tail"):
        err_obj["log_tail"] = route.get("log_tail")
    for key in (
        "profile",
        "profile_ok",
        "profile_error",
        "profile_source",
        "profile_kind",
        "profile_resolved_path",
        "profiles_searched",
        "strata_provision",
    ):
        if key in route:
            err_obj[key] = route.get(key)
    return err_obj


def update_model_backend_config(
    model: str, backend=None, strata_port=None, strata_profile=None
) -> str:
    """Persist per-model backend (llama-swap|strata) + separate Strata port/profile."""
    existing, cfg_path = read_model_config(model)
    native = _strata_is_native(model, existing)
    if backend is not None:
        b = str(backend).strip().lower()
        if b not in ("llama-swap", "strata"):
            raise ValueError("backend ต้องเป็น llama-swap หรือ strata")
        if native and b != "strata":
            raise ValueError("โมเดลนี้มาจาก Strata โดยตรง — ใช้ backend strata เท่านั้น")
        if b == "strata":
            if not native:
                reg_m = registry_model(model) or {}
                arch = reg_m.get("architecture")
                if arch not in STRATA_ARCH_SET:
                    raise ValueError(
                        "Strata ไม่รองรับสถาปัตยกรรมของโมเดลนี้"
                        f" ({arch or 'unknown'}) — รองรับเฉพาะ "
                        + ", ".join(STRATA_SUPPORTED_ARCHS)
                    )
            strata = _component_strata()
            if not strata.get("installed"):
                raise ValueError(
                    "ยังไม่ได้ติดตั้ง Strata — ติดตั้งในแผง Components หรือรัน ./install.sh --with-strata"
                )
        existing["backend"] = b
    if strata_port is not None:
        if isinstance(strata_port, bool):
            raise ValueError("strata_port ต้องเป็นตัวเลข")
        try:
            p = int(strata_port)
        except Exception:
            raise ValueError("strata_port ต้องเป็นตัวเลข")
        if not (1 <= p <= 65535):
            raise ValueError("strata_port ต้องอยู่ระหว่าง 1–65535")
        blocked = {_url_port(LLAMA_SWAP, 1234), int(PORT)}
        if p in blocked:
            raise ValueError(
                f"strata_port {p} ต้องแยกจากพอร์ต llama-swap/dashboard — เลือกพอร์ตอื่น (เช่น {STRATA_PORT})"
            )
        existing["strata_port"] = p
    if strata_profile is not None:
        if not isinstance(strata_profile, str):
            raise ValueError("strata_profile ต้องเป็นข้อความ")
        prof = strata_profile.strip()
        if len(prof) > 1024:
            raise ValueError("strata_profile ต้องยาวไม่เกิน 1024 ตัวอักษร")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in prof) or "\n" in prof or "\r" in prof:
            raise ValueError("strata_profile ต้องไม่มีอักขระควบคุมหรือขึ้นบรรทัดใหม่")
        if prof:
            existing["strata_profile"] = prof
        else:
            existing.pop("strata_profile", None)
    write_json(cfg_path, existing)
    return cfg_path


def http_json(method: str, url: str, payload=None, timeout: float = 10.0):
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=timeout) as r:
            raw = r.read()
            try:
                return r.status, (json.loads(raw) if raw else {})
            except Exception:
                return r.status, {"raw": raw.decode("utf-8", "replace")[:4000]}
    except HTTPError as e:
        try:
            raw = e.read()
            try:
                body = json.loads(raw) if raw else {}
            except Exception:
                body = {"error": raw.decode("utf-8", "replace")[:1000] or str(e)}
        except Exception:
            body = {"error": str(e)}
        return e.code, body
    except (URLError, TimeoutError, OSError) as e:
        return 0, {"error": str(e)}


IMAGE_EXTS = (".safetensors", ".ckpt", ".pt", ".pth")
IMAGE_INDEX = os.path.join(STATE_DIR, "images.json")
_image_lock = threading.Lock()

COMFY_MODELS_DIR = os.path.dirname(COMFY_CHECKPOINTS)
COMPONENT_KINDS = ("checkpoint", "unet", "text_encoder", "vae", "lora")
COMFY_INPUT_DIR = os.path.join(os.path.dirname(COMFY_MODELS_DIR), "input")
IMAGE_INPUT_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")


def _comp_dirs(kind):
    base = COMFY_MODELS_DIR
    return {
        "checkpoint": [COMFY_CHECKPOINTS],
        "unet": [os.path.join(base, "diffusion_models"), os.path.join(base, "unet")],
        "text_encoder": [os.path.join(base, "text_encoders"), os.path.join(base, "clip")],
        "vae": [os.path.join(base, "vae")],
        "lora": [os.path.join(base, "loras")],
    }.get(kind, [])


def _comp_exts(kind):
    if kind == "checkpoint":
        return IMAGE_EXTS
    if kind in ("vae", "lora"):
        return (".safetensors", ".gguf")
    return (".gguf", ".safetensors")


def _comp_primary(kind):
    dirs = _comp_dirs(kind)
    return dirs[0] if dirs else COMFY_CHECKPOINTS


def list_components():
    out = {}
    for kind in COMPONENT_KINDS:
        seen = set()
        items = []
        for d in _comp_dirs(kind):
            try:
                names = sorted(os.listdir(d))
            except OSError:
                continue
            for name in names:
                if name in seen or not name.lower().endswith(_comp_exts(kind)):
                    continue
                path = os.path.join(d, name)
                if not os.path.isfile(path):
                    continue
                try:
                    size = os.path.getsize(path)
                except OSError:
                    continue
                if size < 1024:
                    continue
                seen.add(name)
                items.append({"id": name, "name": name, "size": size, "kind": kind})
        out[kind] = items
    return out


def _find_component(kind, name):
    name = (name or "").strip()
    if kind not in COMPONENT_KINDS:
        raise ValueError("kind ไม่ถูกต้อง")
    if not name or name != os.path.basename(name) or ".." in name:
        raise ValueError("ชื่อไฟล์ไม่ถูกต้อง")
    if not name.lower().endswith(_comp_exts(kind)):
        raise ValueError("นามสกุลไฟล์ไม่รองรับสำหรับชนิดนี้")
    for d in _comp_dirs(kind):
        root = os.path.realpath(d)
        path = os.path.realpath(os.path.join(root, name))
        if path.startswith(root + os.sep) and os.path.isfile(path):
            return path
    raise ValueError("ไม่พบไฟล์นี้")


def list_image_models():
    models = []
    try:
        names = sorted(os.listdir(COMFY_CHECKPOINTS))
    except OSError:
        return models
    for name in names:
        if not name.lower().endswith(IMAGE_EXTS):
            continue
        path = os.path.join(COMFY_CHECKPOINTS, name)
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        if size < 1_000_000:
            continue
        models.append({"id": name, "name": name, "size": size})
    return models


def delete_component(kind: str, name: str):
    path = _find_component(kind, name)
    name = os.path.basename(path)
    code, queue = http_json("GET", COMFY + "/queue", timeout=3)
    if code == 200 and isinstance(queue, dict):
        if (queue.get("queue_running") or []) or (queue.get("queue_pending") or []):
            raise ValueError("ComfyUI กำลังสร้างรูปอยู่ — รอให้เสร็จก่อนลบ")
    size = os.path.getsize(path)
    os.remove(path)
    return {
        "ok": True,
        "kind": kind,
        "model": name,
        "name": name,
        "freed_bytes": size,
        "freed_gb": round(size / (1024 ** 3), 2),
    }


def delete_image_model(name: str):
    return delete_component("checkpoint", name)


def delete_gallery_image(name: str):
    name = (name or "").strip()
    if not name or name != os.path.basename(name) or ".." in name:
        raise ValueError("ชื่อไฟล์ไม่ถูกต้อง")
    root = os.path.realpath(IMAGE_DIR)
    path = os.path.realpath(os.path.join(root, name))
    if not path.startswith(root + os.sep) or not os.path.isfile(path):
        raise ValueError("ไม่พบรูปนี้ในแกลเลอรี")
    size = os.path.getsize(path)
    os.remove(path)
    with _image_lock:
        index = read_json(IMAGE_INDEX, []) or []
        changed = False
        for e in index:
            if name in (e.get("files") or []):
                e["files"] = [f for f in e["files"] if f != name]
                changed = True
        index = [e for e in index if e.get("files")]
        if changed:
            write_json(IMAGE_INDEX, index)
    return {
        "ok": True,
        "name": name,
        "freed_bytes": size,
        "freed_gb": round(size / (1024 ** 3), 3),
    }


def build_comfy_workflow(opts):
    model = opts["model"]
    wf = {
        "3": {
            "inputs": {
                "seed": opts["seed"],
                "steps": opts["steps"],
                "cfg": opts["cfg"],
                "sampler_name": opts["sampler"],
                "scheduler": opts["scheduler"],
                "denoise": opts.get("denoise") or 1,
                "model": ["10", 0] if opts.get("lora") else ["4", 0],
                "positive": ["6", 0],
                "negative": ["7", 0],
                "latent_image": ["13", 0] if opts.get("source_image") else ["5", 0],
            },
            "class_type": "KSampler",
            "_meta": {"title": "KSampler"},
        },
        "4": {
            "inputs": {"ckpt_name": model},
            "class_type": "CheckpointLoaderSimple",
            "_meta": {"title": "Load Checkpoint"},
        },
        "5": {
            "inputs": {
                "width": opts["width"],
                "height": opts["height"],
                "batch_size": opts["n"],
            },
            "class_type": "EmptyLatentImage",
            "_meta": {"title": "Empty Latent Image"},
        },
        "6": {
            "inputs": {"text": opts["prompt"], "clip": ["10", 1] if opts.get("lora") else ["4", 1]},
            "class_type": "CLIPTextEncode",
            "_meta": {"title": "CLIP Text Encode (Positive)"},
        },
        "7": {
            "inputs": {"text": opts["negative_prompt"], "clip": ["10", 1] if opts.get("lora") else ["4", 1]},
            "class_type": "CLIPTextEncode",
            "_meta": {"title": "CLIP Text Encode (Negative)"},
        },
        "8": {
            "inputs": {"samples": ["3", 0], "vae": ["4", 2]},
            "class_type": "VAEDecode",
            "_meta": {"title": "VAE Decode"},
        },
        "9": {
            "inputs": {"filename_prefix": "dashboard", "images": ["8", 0]},
            "class_type": "SaveImage",
            "_meta": {"title": "Save Image"},
        },
    }
    if opts.get("lora"):
        strength = float(opts.get("lora_strength") or 1)
        wf["10"] = {
            "inputs": {
                "model": ["4", 0],
                "clip": ["4", 1],
                "lora_name": opts["lora"],
                "strength_model": strength,
                "strength_clip": strength,
            },
            "class_type": "LoraLoader",
            "_meta": {"title": "Load LoRA"},
        }
    if opts.get("source_image"):
        wf["11"] = {
            "inputs": {"image": opts["source_image"]},
            "class_type": "LoadImage",
            "_meta": {"title": "Load Source Image"},
        }
        if opts.get("no_scale"):
            pixels = ["11", 0]
        else:
            wf["12"] = {
                "inputs": {
                    "image": ["11", 0],
                    "upscale_method": "lanczos",
                    "megapixels": round(
                        max(0.05, opts["width"] * opts["height"] / 1048576), 2
                    ),
                    "resolution_steps": 8,
                },
                "class_type": "ImageScaleToTotalPixels",
                "_meta": {"title": "Scale Source Image"},
            }
            pixels = ["12", 0]
        wf["13"] = {
            "inputs": {"pixels": pixels, "vae": ["4", 2]},
            "class_type": "VAEEncode",
            "_meta": {"title": "Encode Source Image"},
        }
    return wf


def build_flux3_workflow(opts):
    unet = opts["unet"]
    text_encoder = opts["text_encoder"]
    if unet.lower().endswith(".gguf"):
        unet_node = {
            "inputs": {"unet_name": unet},
            "class_type": "UnetLoaderGGUF",
            "_meta": {"title": "Load UNET (GGUF)"},
        }
    else:
        unet_node = {
            "inputs": {"unet_name": unet, "weight_dtype": "default"},
            "class_type": "UNETLoader",
            "_meta": {"title": "Load UNET"},
        }
    if text_encoder.lower().endswith(".gguf"):
        clip_node = {
            "inputs": {"clip_name": text_encoder, "type": "flux3"},
            "class_type": "CLIPLoaderGGUF",
            "_meta": {"title": "Load Text Encoder (GGUF)"},
        }
    else:
        clip_node = {
            "inputs": {"clip_name": text_encoder, "type": "flux3", "device": "default"},
            "class_type": "CLIPLoader",
            "_meta": {"title": "Load Text Encoder"},
        }
    clip_ref = ["10", 1] if opts.get("lora") else ["2", 0]
    wf = {
        "1": unet_node,
        "2": clip_node,
        "3": {
            "inputs": {"vae_name": opts["vae"]},
            "class_type": "VAELoader",
            "_meta": {"title": "Load VAE"},
        },
        "4": {
            "inputs": {"text": opts["prompt"], "clip": clip_ref},
            "class_type": "CLIPTextEncode",
            "_meta": {"title": "CLIP Text Encode (Positive)"},
        },
        "5": {
            "inputs": {"text": opts["negative_prompt"], "clip": clip_ref},
            "class_type": "CLIPTextEncode",
            "_meta": {"title": "CLIP Text Encode (Negative)"},
        },
        "6": {
            "inputs": {
                "width": opts["width"],
                "height": opts["height"],
                "batch_size": opts["n"],
            },
            "class_type": "EmptyFlux2LatentImage",
            "_meta": {"title": "Empty Flux Latent Image"},
        },
        "7": {
            "inputs": {
                "seed": opts["seed"],
                "steps": opts["steps"],
                "cfg": opts["cfg"],
                "sampler_name": opts["sampler"],
                "scheduler": opts["scheduler"],
                "denoise": opts.get("denoise") or 1,
                "model": ["10", 0] if opts.get("lora") else ["1", 0],
                "positive": ["4", 0],
                "negative": ["5", 0],
                "latent_image": ["13", 0] if opts.get("source_image") else ["6", 0],
            },
            "class_type": "KSampler",
            "_meta": {"title": "KSampler"},
        },
        "8": {
            "inputs": {"samples": ["7", 0], "vae": ["3", 0]},
            "class_type": "VAEDecode",
            "_meta": {"title": "VAE Decode"},
        },
        "9": {
            "inputs": {"filename_prefix": "dashboard", "images": ["8", 0]},
            "class_type": "SaveImage",
            "_meta": {"title": "Save Image"},
        },
    }
    if opts.get("lora"):
        wf["10"] = {
            "inputs": {
                "model": ["1", 0],
                "clip": ["2", 0],
                "lora_name": opts["lora"],
                "strength_model": float(opts.get("lora_strength") or 1),
                "strength_clip": 0,
            },
            "class_type": "LoraLoader",
            "_meta": {"title": "Load LoRA"},
        }
    if opts.get("source_image"):
        wf["11"] = {
            "inputs": {"image": opts["source_image"]},
            "class_type": "LoadImage",
            "_meta": {"title": "Load Source Image"},
        }
        if opts.get("no_scale"):
            img_ref = ["11", 0]
        else:
            wf["12"] = {
                "inputs": {
                    "image": ["11", 0],
                    "upscale_method": "lanczos",
                    "megapixels": round(
                        max(0.05, opts["width"] * opts["height"] / 1048576), 2
                    ),
                    "resolution_steps": 8,
                },
                "class_type": "ImageScaleToTotalPixels",
                "_meta": {"title": "Scale Source Image"},
            }
            img_ref = ["12", 0]
        wf["13"] = {
            "inputs": {"pixels": img_ref, "vae": ["3", 0]},
            "class_type": "VAEEncode",
            "_meta": {"title": "Encode Source Image"},
        }
    return wf


def loaded_model_ids():
    """IDs of models currently loaded in llama-swap (for memory swaps)."""
    try:
        _code, items, _raw = llama_running(timeout=2)
    except Exception:
        return []
    out = []
    for r in items if isinstance(items, list) else []:
        if not isinstance(r, dict):
            continue
        mid = str(r.get("model") or r.get("id") or "")
        if mid and mid not in out:
            out.append(mid)
    return out


def comfy_generate(opts):
    client_id = secrets.token_hex(16)
    builder = build_flux3_workflow if opts.get("arch") == "flux3" else build_comfy_workflow
    payload = {"prompt": builder(opts), "client_id": client_id}
    code, data = http_json("POST", COMFY + "/prompt", payload, timeout=60)
    if code != 200:
        raise RuntimeError(f"ComfyUI queue error: {data}")
    prompt_id = data.get("prompt_id")
    if not prompt_id:
        raise RuntimeError(f"ComfyUI did not return a prompt_id: {data}")
    deadline = time.time() + 900
    history = None
    while time.time() < deadline:
        c, h = http_json("GET", f"{COMFY}/history/{quote(prompt_id)}", timeout=20)
        if c == 200 and isinstance(h, dict) and prompt_id in h:
            history = h[prompt_id]
            break
        time.sleep(0.8)
    if history is None:
        raise TimeoutError("image generation timed out")
    status = history.get("status") or {}
    if status.get("status_str") == "error":
        msg = ""
        for kind, item in status.get("messages") or []:
            if kind == "execution_error":
                msg = f"{item.get('node_type', 'workflow')}: {item.get('exception_message', '')}"
        raise RuntimeError(f"ComfyUI failed: {msg or 'execution error'}")

    os.makedirs(IMAGE_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    files = []
    for node_output in (history.get("outputs") or {}).values():
        for image in node_output.get("images") or []:
            if not isinstance(image, dict):
                continue
            qs = urlencode(
                {
                    "filename": image.get("filename", ""),
                    "subfolder": image.get("subfolder", ""),
                    "type": image.get("type", "output"),
                }
            )
            try:
                with urlopen(f"{COMFY}/view?{qs}", timeout=120) as r:
                    raw = r.read()
            except Exception as e:
                raise RuntimeError(f"download image failed: {e}")
            ext = os.path.splitext(image.get("filename", ""))[1].lower() or ".png"
            fname = f"img-{stamp}-{secrets.token_hex(4)}{ext}"
            with open(os.path.join(IMAGE_DIR, fname), "wb") as f:
                f.write(raw)
            files.append(fname)
    if not files:
        raise RuntimeError("ComfyUI finished but returned no images")

    entry = {
        "created": time.time(),
        "prompt": opts["prompt"],
        "negative_prompt": opts["negative_prompt"],
        "model": opts.get("model") or opts.get("unet") or "",
        "arch": opts.get("arch") or "sdxl",
        "unet": opts.get("unet") or "",
        "text_encoder": opts.get("text_encoder") or "",
        "vae": opts.get("vae") or "",
        "lora": opts.get("lora") or "",
        "lora_strength": opts.get("lora_strength"),
        "source_image": opts.get("source_image") or "",
        "denoise": opts.get("denoise"),
        "width": opts["width"],
        "height": opts["height"],
        "steps": opts["steps"],
        "cfg": opts["cfg"],
        "seed": opts["seed"],
        "sampler": opts["sampler"],
        "scheduler": opts["scheduler"],
        "files": files,
    }
    with _image_lock:
        index = read_json(IMAGE_INDEX, []) or []
        index.insert(0, entry)
        write_json(IMAGE_INDEX, index[:500])
    return entry


def openrgb_binary() -> str:
    if os.path.isfile(OPENRGB) and os.access(OPENRGB, os.X_OK):
        return OPENRGB
    return shutil.which("openrgb") or OPENRGB


def run_openrgb(args, timeout: float = 25.0):
    """Run OpenRGB directly; fall back to sudo -n when i2c access is denied.

    The installer adds the dashboard user to the i2c group, but membership only
    applies to new login sessions. The limited sudoers rule for /usr/bin/openrgb
    keeps RGB control working immediately after install without a re-login.
    """
    binary = openrgb_binary()
    env = {**os.environ, "HOME": HOME}

    def invoke(cmd):
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            stdin=subprocess.DEVNULL,
        )

    try:
        p = invoke([binary] + list(args))
    except Exception:
        p = None
    if os.geteuid() != 0:
        out = ""
        if p is not None:
            out = (p.stdout or "") + (p.stderr or "")
        denied = p is None or p.returncode != 0 or bool(
            re.search(r"permission denied|access denied|insufficient permission", out, re.I)
        )
        if denied:
            try:
                sp = invoke(["sudo", "-n", binary] + list(args))
                if sp.returncode == 0:
                    return sp
                if p is None or ((sp.stdout or "").strip() and not (p.stdout or "").strip()):
                    return sp
            except Exception:
                pass
    if p is None:
        raise RuntimeError("openrgb command failed")
    return p


def rgb_devices(timeout: float = 25):
    try:
        p = run_openrgb(["--list-devices"], timeout=timeout)
        lines = [ln.strip() for ln in (p.stdout or "").splitlines() if ln.strip()]
        if p.returncode != 0 and not lines:
            err = (p.stderr or "").strip()
            return [f"error: {err or 'openrgb failed'}"]
        return lines
    except Exception as e:
        return [f"error: {e}"]


# ---- optional components (Ollama / Open WebUI / ComfyUI / OpenRGB / Strata / Tailscale) --
# Single source of truth for "what is actually installed on this box". The UI
# hides menu entries and cards for components that are not present, and the
# settings tab can start a whitelisted installer job.
COMPONENT_IDS = (
    "llama_swap",
    "ollama",
    "openwebui",
    "comfyui",
    "openrgb",
    "strata",
    "tailscale",
    "cloudflare",
)
COMPONENT_LABELS = {
    "llama_swap": "llama-swap",
    "ollama": "Ollama",
    "openwebui": "Open WebUI",
    "comfyui": "ComfyUI",
    "openrgb": "OpenRGB",
    "strata": "Strata",
    "tailscale": "Tailscale",
    "cloudflare": "Cloudflare",
}
_COMPONENT_INSTALL_FLAGS = {
    "ollama": "INSTALL_OLLAMA",
    "openwebui": "INSTALL_OPENWEBUI",
    "comfyui": "INSTALL_COMFYUI",
    "openrgb": "INSTALL_OPENRGB",
    "strata": "INSTALL_STRATA",
    "tailscale": "INSTALL_TAILSCALE",
    "cloudflare": "INSTALL_CLOUDFLARE",
}
_components_cache = {"ts": 0.0, "data": None}
_components_lock = threading.Lock()
_COMPONENTS_CACHE_TTL = 10.0


def _cmd_out(args, timeout: float = 4.0, extra_env=None):
    """Run a short read-only helper command; never raises."""
    try:
        p = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, "HOME": HOME, **(extra_env or {})},
            stdin=subprocess.DEVNULL,
        )
        return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()
    except FileNotFoundError:
        return 127, "not found"
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except Exception as e:  # pragma: no cover - defensive
        return 1, str(e)


def _llama_swap_binary_path() -> str:
    """Best known path to the installed llama-swap binary."""
    candidates = [
        str(env("LLAMA_SWAP_BIN") or "").strip(),
        "/usr/local/bin/llama-swap",
        os.path.join(LLAMA_SWAP_BASE, "bin", "llama-swap"),
        os.path.join(INSTALL_ROOT, "bin", "llama-swap"),
        shutil.which("llama-swap") or "",
    ]
    seen = set()
    for cand in candidates:
        cand = os.path.expanduser(str(cand or ""))
        if not cand or cand in seen:
            continue
        seen.add(cand)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return ""


def _clean_llama_swap_version(value):
    text = str(value or "").strip()
    if not text:
        return None
    first = text.splitlines()[0].strip()
    m = re.search(r"v?\d+(?:\.\d+){0,3}\b", first)
    return (m.group(0) if m else first)[:120]


def _component_llama_swap():
    """Detect the core llama-swap binary/service and its version."""
    binary = _llama_swap_binary_path()
    running = False
    version = None
    code, data = http_json("GET", LLAMA_SWAP + "/api/version", timeout=2)
    if code == 200 and isinstance(data, dict):
        running = True
        version = _clean_llama_swap_version(
            data.get("version") or data.get("tag") or data.get("name")
        )
    if not version and binary:
        rc, out = _cmd_out([binary, "-version"], timeout=3)
        if rc == 0 and out:
            version = _clean_llama_swap_version(out)
    return {
        "installed": bool(binary) or running,
        "running": running,
        "version": version,
        "path": binary or None,
        "core": True,
        "url": LLAMA_SWAP,
    }


def _component_ollama():
    binary = shutil.which("ollama") or ""
    if not binary:
        for cand in ("/usr/bin/ollama", "/usr/local/bin/ollama"):
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                binary = cand
                break
    running = False
    version = None
    code, data = http_json("GET", OLLAMA + "/api/version", timeout=2)
    if code == 200 and isinstance(data, dict):
        running = True
        version = data.get("version")
    if not version and binary:
        rc, out = _cmd_out([binary, "--version"], timeout=3)
        if rc == 0 and out:
            version = out.splitlines()[0][:120]
    return {
        "installed": bool(binary) or running,
        "running": running,
        "version": version,
        "path": binary or None,
    }


def _component_openwebui():
    installed = running = False
    version = None
    container = None
    rc, out = _cmd_out(
        [DOCKER, "inspect", "-f", "{{.State.Running}}|{{.Config.Image}}", "open-webui"],
        timeout=4,
    )
    if rc == 0 and out:
        head, _, image = out.partition("|")
        installed = True
        running = head.strip() == "true"
        container = image.strip() or None
        if container:
            version = container.rsplit(":", 1)[-1] if ":" in container else container
    code, _data = http_json("GET", OPENWEBUI_URL + "/health", timeout=2)
    if code:  # any HTTP answer means the service is up (401/403 included)
        installed = True
        running = True
    def _looks_version(v):
        return bool(v and re.search(r"\d+\.\d+", str(v)))

    if not _looks_version(version):
        for probe in ("/api/version", "/api/config"):
            pcode, pdata = http_json("GET", OPENWEBUI_URL + probe, timeout=2)
            if pcode == 200 and isinstance(pdata, dict):
                cand = pdata.get("version")
                if not cand and isinstance(pdata.get("data"), dict):
                    cand = pdata["data"].get("version")
                if _looks_version(cand):
                    version = str(cand).strip()[:120]
                    break
    if installed and not _looks_version(version):
        lrc, lout = _cmd_out(
            [
                DOCKER,
                "inspect",
                "-f",
                '{{index .Config.Labels "org.opencontainers.image.version"}}',
                "open-webui",
            ],
            timeout=3,
        )
        if lrc == 0 and _looks_version(lout) and "<no value>" not in lout:
            version = lout.splitlines()[0].strip()[:120]
    return {
        "installed": installed,
        "running": running,
        "version": version,
        "path": container,
        "url": OPENWEBUI_URL,
    }


def _comfyui_dir():
    return str(env("COMFYUI_DIR", os.path.dirname(os.path.dirname(COMFY_CHECKPOINTS))))


def _component_comfyui():
    directory = _comfyui_dir()
    has_main = os.path.isfile(os.path.join(directory, "main.py"))
    unit = os.path.join(HOME, ".config", "systemd", "user", "comfyui.service")
    has_unit = os.path.isfile(unit)
    _rc, active_out = _cmd_out(
        ["systemctl", "--user", "is-active", "comfyui.service"], timeout=3
    )
    active = active_out.strip() == "active"
    ready = False
    version = None
    code, data = http_json("GET", COMFY + "/system_stats", timeout=2)
    if code == 200:
        ready = True
        system = data.get("system") if isinstance(data, dict) else None
        if isinstance(system, dict):
            version = system.get("comfyui_version") or system.get("python_version")
    if not version and has_main:
        try:
            vf = os.path.join(directory, "comfyui_version.py")
            with open(vf, "r", encoding="utf-8", errors="ignore") as f:
                m = re.search(r"__version__\s*=\s*[\"']([^\"']+)[\"']", f.read())
            if m:
                version = m.group(1).strip()[:120]
        except Exception:
            pass
    return {
        "installed": bool(has_main or has_unit or active or ready),
        "running": bool(ready or active),
        "version": version,
        "path": directory if has_main else None,
        "service_active": active,
        "ready": ready,
    }


def _component_openrgb():
    binary = ""
    if os.path.isfile(OPENRGB) and os.access(OPENRGB, os.X_OK):
        binary = OPENRGB
    if not binary:
        binary = shutil.which("openrgb") or ""
    installed = bool(binary)
    running = False
    device_count = 0
    version = None
    if installed:
        devices = [
            d for d in rgb_devices(timeout=6)
            if d and not d.strip().lower().startswith("error")
        ]
        device_count = len(devices)
        running = device_count > 0
        rc, out = _cmd_out([binary, "--version"], timeout=3)
        if rc == 0 and out:
            version = out.splitlines()[0][:120]
    return {
        "installed": installed,
        "running": running,
        "version": version,
        "path": binary or None,
        "devices": device_count,
    }


def strata_binary() -> str:
    """Return an executable Strata CLI path, or "" when not installed."""
    candidates = [
        STRATA_BIN,
        os.path.join(HOME, ".local", "bin", "strata"),
        os.path.expanduser(os.path.join("~", ".local", "bin", "strata")),
        shutil.which("strata") or "",
    ]
    try:
        target_home = pwd.getpwnam(_install_target_user()).pw_dir
        if target_home:
            candidates.append(os.path.join(target_home, ".local", "bin", "strata"))
    except Exception:
        pass
    seen = set()
    for cand in candidates:
        cand = os.path.expanduser(str(cand or ""))
        if not cand or cand in seen:
            continue
        seen.add(cand)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return ""


def strata_url_for_port(port=None) -> str:
    """Build the Strata HTTP root for a port, preserving STRATA_URL's host."""
    try:
        p = int(port if port not in (None, "") else STRATA_PORT)
    except Exception:
        p = STRATA_PORT
    if not (1 <= p <= 65535):
        p = STRATA_PORT
    parsed = urlparse(STRATA_URL or f"http://127.0.0.1:{STRATA_PORT}")
    scheme = parsed.scheme or "http"
    host = parsed.hostname or "127.0.0.1"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{scheme}://{host}:{p}"


def strata_reachable(url: str = None, timeout: float = 1.5) -> bool:
    """Read-only reachability probe (any HTTP answer means the server is up)."""
    base = (url or STRATA_URL).rstrip("/")
    for probe in ("/health", "/v1/models"):
        code, _data = http_json("GET", base + probe, timeout=timeout)
        if code:
            return True
    return False


_strata_lock = threading.RLock()
_strata_op_lock = threading.RLock()
_strata_shutdown_event = threading.Event()
_strata_runtime: dict = {
    "proc": None,
    "pid": None,
    "port": None,
    "configured_port": None,
    "url": None,
    "model": None,
    "profile": None,
    "binary": None,
    "argv": None,
    "command": None,
    "state": "stopped",
    "error": None,
    "started_at": None,
    "ready_at": None,
    "exited_at": None,
    "returncode": None,
    "fallback_port": None,
    "context_length": None,
    "log": deque(maxlen=STRATA_LOG_LINES),
    "log_proc": None,
    "note": None,
    "external": False,
}


def _invalidate_components_cache() -> None:
    try:
        with _components_lock:
            _components_cache["ts"] = 0.0
            _components_cache["data"] = None
    except Exception:
        pass
    try:
        invalidate_status_cache()
    except Exception:
        pass


def _strata_clear_active_locked(rt: dict) -> None:
    rt["proc"] = None
    rt["pid"] = None
    rt["port"] = None
    rt["configured_port"] = None
    rt["url"] = None
    rt["model"] = None
    rt["profile"] = None
    rt["binary"] = None
    rt["argv"] = None
    rt["command"] = None
    rt["fallback_port"] = None
    rt["context_length"] = None
    rt["started_at"] = None
    rt["ready_at"] = None
    rt["note"] = None
    rt["external"] = False


def _strata_refresh_locked(now: float | None = None) -> bool:
    rt = _strata_runtime
    proc = rt.get("proc")
    if proc is None:
        return False
    rc = proc.poll()
    if rc is None:
        return False
    prev_state = rt.get("state")
    rt["returncode"] = rc
    rt["exited_at"] = now if now is not None else time.time()
    rt["proc"] = None
    rt["pid"] = None
    if prev_state == "stopping":
        rt["state"] = "stopped"
    elif prev_state in ("starting", "running"):
        rt["state"] = "error"
        if not rt.get("error"):
            if prev_state == "starting":
                rt["error"] = f"Strata ออกก่อนพร้อมใช้งาน (code {rc})"
            else:
                rt["error"] = f"Strata หยุดทำงานกะทันหัน (code {rc})"
    return True


def _strata_snapshot_payload_locked() -> dict:
    rt = _strata_runtime
    proc = rt.get("proc")
    state = rt.get("state") or "stopped"
    external = bool(rt.get("external"))
    alive = bool(proc is not None and proc.poll() is None)
    running = bool((alive or external) and state == "running")
    managed = bool(
        alive
        or state in ("starting", "stopping")
        or (state == "running" and not external)
    )
    log_lines = list(rt.get("log") or [])
    started = rt.get("started_at")
    ready = rt.get("ready_at")
    now = time.time()
    return {
        "state": state,
        "running": running,
        "managed": managed,
        "alive": alive,
        "external": external,
        "pid": rt.get("pid"),
        "port": rt.get("port"),
        "configured_port": rt.get("configured_port"),
        "fallback_port": rt.get("fallback_port"),
        "url": rt.get("url"),
        "model": rt.get("model"),
        "profile": rt.get("profile"),
        "binary": rt.get("binary"),
        "argv": list(rt.get("argv") or []) if rt.get("argv") else None,
        "command": rt.get("command"),
        "error": rt.get("error"),
        "note": rt.get("note"),
        "context_length": rt.get("context_length"),
        "started_at": started,
        "ready_at": ready,
        "exited_at": rt.get("exited_at"),
        "returncode": rt.get("returncode"),
        "elapsed_seconds": round(now - started, 3) if started else None,
        "startup_seconds": round(ready - started, 3) if (started and ready) else None,
        "log": log_lines,
        "log_tail": log_lines[-20:],
    }


def strata_runtime_snapshot() -> dict:
    changed = False
    with _strata_lock:
        changed = _strata_refresh_locked()
        snap = _strata_snapshot_payload_locked()
    if changed:
        _invalidate_components_cache()
    return snap


def _strata_forget_external() -> None:
    with _strata_lock:
        rt = _strata_runtime
        if rt.get("external"):
            _strata_clear_active_locked(rt)
            rt["state"] = "stopped"
            rt["error"] = None
    _invalidate_components_cache()


def strata_probe(url: str, timeout: float = 1.5) -> dict:
    """Read-only Strata health probe; distinguishes Strata from other HTTP services."""
    base = str(url or STRATA_URL).rstrip("/")
    code, data = http_json("GET", base + "/health", timeout=timeout)
    if code == 0 or not isinstance(data, dict):
        return {
            "ok": False,
            "reachable": bool(code),
            "strata": False,
            "healthy": False,
            "status_code": code,
            "data": data if isinstance(data, dict) else {},
            "error": str(data.get("error") if isinstance(data, dict) else data or "unreachable")[:300],
        }
    keys = set(data.keys())
    svc = str(data.get("service") or "").lower()
    is_strata = bool(
        "strata" in svc
        or ("max_context" in keys and ("model" in keys or "status" in keys))
        or ("family" in keys and "status" in keys)
        or ("loaded" in keys and "status" in keys and "service" not in keys and "strata" in str(data).lower())
    )
    status = str(data.get("status") or data.get("state") or "").strip().lower()
    healthy = bool(
        is_strata
        and code == 200
        and (status in ("", "ok", "ready", "healthy", "running", "up"))
        and data.get("loaded") is not False
    )
    err = None
    if not is_strata:
        err = f"HTTP {code} at {base} is not Strata"
    elif not healthy:
        err = str(
            data.get("error")
            or (f"status={status}" if status else "Strata health is not ready")
        )[:300]
    return {
        "ok": bool(code == 200),
        "reachable": True,
        "strata": is_strata,
        "healthy": healthy,
        "status_code": code,
        "data": data,
        "error": err,
    }


def _strata_model_match(expected: str, data: dict | None) -> bool:
    exp = str(expected or "").strip().lower()
    if not exp:
        return True
    data = data if isinstance(data, dict) else {}
    actual = str(
        data.get("model")
        or data.get("model_name")
        or data.get("profile")
        or ""
    ).strip().lower()
    if not actual:
        return True
    def norm(v: str) -> str:
        v = v.replace("\\", "/").rsplit("/", 1)[-1]
        if v.endswith(".json"):
            v = v[:-5]
        return v
    exp_n, actual_n = norm(exp), norm(actual)
    if (
        exp == actual
        or exp_n == actual_n
        or exp_n in actual_n
        or actual_n in exp_n
    ):
        return True
    if exp.startswith("strata-"):
        try:
            cand = _strata_native_registry_model(exp)
        except Exception:
            cand = None
        if cand:
            cfg = cand.get("config") if isinstance(cand.get("config"), dict) else {}
            row = cand.get("row") if isinstance(cand.get("row"), dict) else {}
            names = [
                cand.get("key"),
                cand.get("tag"),
                cand.get("path"),
                cfg.get("model_name"),
                cfg.get("name"),
                cfg.get("display_name"),
                row.get("id"),
                row.get("name"),
                row.get("display_name"),
                row.get("family_title"),
                row.get("model"),
            ]
            actual_norm = _strata_norm_key(actual)
            for raw_name in names:
                if not isinstance(raw_name, str) or not raw_name.strip():
                    continue
                cand_n = norm(raw_name)
                cand_k = _strata_norm_key(raw_name)
                if (
                    cand_n
                    and (
                        cand_n == actual_n
                        or cand_n in actual_n
                        or actual_n in cand_n
                    )
                ):
                    return True
                if cand_k and actual_norm and (
                    cand_k == actual_norm
                    or cand_k in actual_norm
                    or actual_norm in cand_k
                ):
                    return True
            for cand_k in cand.get("keys") or set():
                if cand_k and actual_norm and (
                    cand_k == actual_norm
                    or cand_k in actual_norm
                    or actual_norm in cand_k
                ):
                    return True
    return False


def _strata_port_in_use(port: int) -> bool:
    try:
        port = int(port)
    except Exception:
        return True
    if not (1 <= port <= 65535):
        return True
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            s = socket.socket(family, socket.SOCK_STREAM)
            s.settimeout(0.2)
            try:
                if s.connect_ex((host, port)) == 0:
                    return True
            finally:
                s.close()
        except Exception:
            pass
    for family, host in ((socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::")):
        try:
            s = socket.socket(family, socket.SOCK_STREAM)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind((host, port))
            except OSError:
                return True
            finally:
                s.close()
        except OSError:
            continue
        except Exception:
            pass
    return False


def _strata_pick_port(desired) -> dict:
    try:
        desired = int(desired)
    except Exception:
        desired = STRATA_PORT
    if not (1 <= desired <= 65535):
        desired = STRATA_PORT
    reserved = {int(PORT), _url_port(LLAMA_SWAP, 1234)}
    try:
        for p in str(os.environ.get("STRATA_RESERVED_PORTS", "")).split(","):
            if p.strip():
                reserved.add(int(p.strip()))
    except Exception:
        pass
    candidates = []
    for step in range(STRATA_PORT_SCAN_LIMIT):
        p = desired + step
        if p > 65535:
            break
        candidates.append(p)
    if STRATA_PORT not in candidates and STRATA_PORT not in reserved:
        candidates.append(STRATA_PORT)
    for p in candidates:
        if p in reserved:
            continue
        if _strata_port_in_use(p):
            continue
        fallback = p if p != desired else None
        note = None
        if p != desired:
            note = f"พอร์ต {desired} ถูกใช้อยู่ — ใช้พอร์ต {p} แทน"
        return {
            "ok": True,
            "port": p,
            "configured_port": desired,
            "fallback_port": fallback,
            "note": note,
            "error": None,
        }
    return {
        "ok": False,
        "port": None,
        "configured_port": desired,
        "fallback_port": None,
        "note": None,
        "error": (
            f"ไม่พบพอร์ตว่างสำหรับ Strata ตั้งแต่ {desired} "
            f"(สแกน {STRATA_PORT_SCAN_LIMIT} พอร์ต) — ปิดโปรแกรมที่ใช้พอร์ตหรือตั้ง strata_port ใหม่"
        ),
    }


def _strata_unload_llama_swap(timeout: float | None = None) -> dict:
    timeout = STRATA_UNLOAD_TIMEOUT if timeout is None else timeout
    started = time.time()
    code, data = llama_api("POST", "/unload", {}, timeout=timeout)
    method = "POST /unload"
    if code in (404, 405, 501):
        code, data = llama_api("POST", "/api/models/unload", {}, timeout=timeout)
        method = "POST /api/models/unload"
    elapsed = round(time.time() - started, 3)
    if code == 0:
        log_event(
            "service",
            f"strata pre-start llama-swap unload skipped: unreachable ({elapsed}s)",
        )
        return {
            "ok": True,
            "skipped": True,
            "reachable": False,
            "status": 0,
            "method": method,
            "elapsed_seconds": elapsed,
            "error": None,
        }
    if 200 <= code < 300:
        log_event(
            "service",
            f"strata pre-start llama-swap unloaded method={method} status={code} ({elapsed}s)",
        )
        return {
            "ok": True,
            "skipped": False,
            "reachable": True,
            "status": code,
            "method": method,
            "elapsed_seconds": elapsed,
            "error": None,
        }
    detail = ""
    if isinstance(data, dict):
        detail = str(
            data.get("error")
            or data.get("msg")
            or data.get("message")
            or data.get("raw")
            or ""
        ).strip()[:240]
    elif data:
        detail = str(data).strip()[:240]
    suffix = f" — {detail}" if detail else ""
    err = (
        "หยุดโมเดลใน llama-swap ก่อนเริ่ม Strata ไม่สำเร็จ "
        f"(HTTP {code}){suffix}"
    )
    log_event(
        "service",
        f"strata pre-start llama-swap unload failed method={method} status={code} detail={detail[:160]}",
        "ERROR",
    )
    return {
        "ok": False,
        "skipped": False,
        "reachable": True,
        "status": code,
        "method": method,
        "elapsed_seconds": elapsed,
        "error": err,
    }


def _strata_terminate_proc(proc, timeout: float | None = None):
    if proc is None:
        return None
    timeout = STRATA_STOP_TIMEOUT if timeout is None else timeout
    try:
        if proc.poll() is not None:
            return proc.returncode
    except Exception:
        return None
    use_group = False
    try:
        pgid = os.getpgid(proc.pid)
        own = os.getpgid(0)
        use_group = bool(pgid == proc.pid and pgid != own)
    except Exception:
        use_group = False

    def _send(sig):
        sent = False
        if use_group:
            try:
                os.killpg(proc.pid, sig)
                sent = True
            except Exception:
                sent = False
        if not sent:
            try:
                if hasattr(proc, "send_signal"):
                    proc.send_signal(sig)
                else:
                    os.kill(proc.pid, sig)
            except Exception:
                pass

    _send(signal.SIGTERM)
    deadline = time.time() + max(0.1, timeout)
    while time.time() < deadline:
        try:
            rc = proc.poll()
        except Exception:
            rc = None
        if rc is not None:
            return rc
        time.sleep(0.1)
    _send(signal.SIGKILL)
    try:
        return proc.wait(timeout=3)
    except Exception:
        try:
            return proc.poll()
        except Exception:
            return None


def _strata_reader_loop(proc) -> None:
    try:
        stdout = getattr(proc, "stdout", None)
        if stdout is None:
            return
        for raw in stdout:
            line = ANSI.sub("", str(raw)).rstrip("\r\n")
            if not line:
                continue
            with _strata_lock:
                rt = _strata_runtime
                if rt.get("log_proc") is not proc:
                    break
                rt["log"].append(line[:1000])
            try:
                log_event("service", f"strata[{proc.pid}] {line[:300]}")
            except Exception:
                pass
    except Exception:
        pass


def strata_stop_managed(reason: str = "", only_model: str | None = None) -> dict:
    """Stop only the Dashboard-managed Strata process; never external processes."""
    only_model = str(only_model).strip() if only_model not in (None, "") else None
    with _strata_op_lock:
        with _strata_lock:
            _strata_refresh_locked()
            rt = _strata_runtime
            proc = rt.get("proc")
            state = rt.get("state") or "stopped"
            model = rt.get("model")
            external = bool(rt.get("external"))
            if only_model and model and str(model) != only_model and (
                proc is not None or external or state in ("starting", "running", "stopping", "error")
            ):
                snap = _strata_snapshot_payload_locked()
                return {
                    "ok": True,
                    "backend": "strata",
                    "model": only_model,
                    "running_model": model,
                    "stopped": False,
                    "skipped": True,
                    "already_stopped": False,
                    "reason": reason,
                    "state": snap.get("state") or state,
                    "running": bool(snap.get("running")),
                    "pid": snap.get("pid"),
                    "port": snap.get("port"),
                    "configured_port": snap.get("configured_port"),
                    "fallback_port": snap.get("fallback_port"),
                    "url": snap.get("url"),
                    "note": "ข้ามการหยุด Strata — กำลังรันโมเดลอื่นอยู่",
                    "runtime": snap,
                }
            if proc is None and external:
                snap = _strata_snapshot_payload_locked()
                return {
                    "ok": True,
                    "backend": "strata",
                    "model": only_model or model,
                    "stopped": False,
                    "skipped": True,
                    "already_stopped": False,
                    "external": True,
                    "reason": reason,
                    "state": "running",
                    "running": True,
                    "pid": None,
                    "port": snap.get("port"),
                    "configured_port": snap.get("configured_port"),
                    "fallback_port": snap.get("fallback_port"),
                    "url": snap.get("url"),
                    "note": "Strata ที่รันอยู่เป็นโปรเซสภายนอก — Dashboard จะไม่หยุดให้",
                    "runtime": snap,
                }
            if proc is None:
                had_error = state == "error"
                prev_error = rt.get("error")
                _strata_clear_active_locked(rt)
                rt["state"] = "stopped"
                rt["error"] = None
                rt["log_proc"] = None
                snap = _strata_snapshot_payload_locked()
                _invalidate_components_cache()
                return {
                    "ok": True,
                    "backend": "strata",
                    "model": only_model,
                    "stopped": False,
                    "skipped": False,
                    "already_stopped": True,
                    "had_error": bool(had_error),
                    "previous_error": prev_error,
                    "reason": reason,
                    "state": "stopped",
                    "running": False,
                    "pid": None,
                    "port": None,
                    "configured_port": None,
                    "fallback_port": None,
                    "url": None,
                    "note": None,
                    "runtime": snap,
                }
            old_pid = rt.get("pid") or getattr(proc, "pid", None)
            old_model = model
            old_port = rt.get("port")
            old_configured = rt.get("configured_port")
            old_fallback = rt.get("fallback_port")
            old_url = rt.get("url")
            rt["state"] = "stopping"
            rt["error"] = None
            log_event(
                "service",
                f"strata stopping pid={old_pid} model={old_model} port={old_port} reason={reason or 'manual'}",
            )
        rc = _strata_terminate_proc(proc, STRATA_STOP_TIMEOUT)
        with _strata_lock:
            rt = _strata_runtime
            if rt.get("proc") is proc:
                rt["proc"] = None
                rt["pid"] = None
            _strata_clear_active_locked(rt)
            rt["state"] = "stopped"
            rt["error"] = None
            rt["exited_at"] = time.time()
            rt["returncode"] = rc
            snap = _strata_snapshot_payload_locked()
        _invalidate_components_cache()
        log_event(
            "service",
            f"strata stopped pid={old_pid} model={old_model} port={old_port} reason={reason or 'manual'}",
        )
        return {
            "ok": True,
            "backend": "strata",
            "model": only_model or old_model,
            "stopped": True,
            "skipped": False,
            "already_stopped": False,
            "reason": reason,
            "state": "stopped",
            "running": False,
            "pid": old_pid,
            "port": old_port,
            "configured_port": old_configured,
            "fallback_port": old_fallback,
            "url": old_url,
            "returncode": rc,
            "note": "หยุด Strata ที่ Dashboard เริ่มไว้แล้ว — llama-swap ไม่ถูกแตะต้อง",
            "runtime": snap,
        }


def strata_start_managed(
    model: str,
    cfg: dict | None = None,
    plan: dict | None = None,
    unload_llama: bool = True,
) -> dict:
    """Start (or reuse) a managed Strata server for one model on a separate port."""
    model = str(model or "").strip()
    if cfg is None:
        try:
            cfg, _cfg_path = read_model_config(model)
        except Exception:
            cfg = {}
    if plan is None:
        plan = strata_serve_plan(model, cfg)
    desired = int(plan.get("port") or STRATA_PORT)
    started = time.time()
    profile = ""
    profile_meta = {}
    profile_res = {"ok": False, "error": None, "requested": "", "searched": []}
    prov = None

    def _fail(status: int, error: str, **extra) -> dict:
        payload = {
            "ok": False,
            "status": status,
            "backend": "strata",
            "model": model,
            "state": "error",
            "running": False,
            "managed": False,
            "external": False,
            "started": False,
            "already_running": False,
            "configured_port": desired,
            "port": extra.pop("port", None) or desired,
            "url": extra.pop("url", None) or strata_url_for_port(desired),
            "profile": profile or None,
            "error": error,
            "note": extra.pop("note", None),
            "elapsed_seconds": round(time.time() - started, 3),
            "runtime": strata_runtime_snapshot(),
        }
        payload.update(profile_meta)
        payload.update(extra)
        return payload

    with _strata_op_lock:
        if _strata_shutdown_event.is_set():
            return _fail(503, "Dashboard กำลังปิด — ยกเลิกการเริ่ม Strata")
        binary = strata_binary()
        if not binary:
            return _fail(
                503,
                "ยังไม่ได้ติดตั้ง Strata — ติดตั้งในแผง Components หรือรัน ./install.sh --with-strata",
            )
        snap = strata_runtime_snapshot()
        if (
            snap.get("running")
            and snap.get("state") == "running"
            and snap.get("model") == model
            and int(snap.get("configured_port") or 0) == desired
        ):
            if snap.get("external"):
                verify = strata_probe(snap.get("url") or strata_url_for_port(desired), timeout=1.0)
                if not (verify.get("strata") and verify.get("healthy")):
                    _strata_forget_external()
                    snap = strata_runtime_snapshot()
                else:
                    data = verify.get("data") or {}
                    ctx = data.get("max_context") or data.get("context_length") or snap.get("context_length")
                    snap.update({
                        "context_length": ctx,
                        "state": "running",
                        "running": True,
                        "external": True,
                        "managed": False,
                    })
            if snap.get("running"):
                is_ext = bool(snap.get("external"))
                return {
                    "ok": True,
                    "status": 200,
                    "backend": "strata",
                    "method": "strata-serve",
                    "model": model,
                    "state": "running",
                    "running": True,
                    "managed": not is_ext,
                    "external": is_ext,
                    "started": False,
                    "already_running": True,
                    "pid": snap.get("pid"),
                    "port": snap.get("port"),
                    "configured_port": desired,
                    "fallback_port": snap.get("fallback_port"),
                    "url": snap.get("url"),
                    "profile": snap.get("profile") or plan.get("profile") or None,
                    "binary": snap.get("binary") or binary,
                    "command": snap.get("command"),
                    "context_length": snap.get("context_length"),
                    "note": snap.get("note"),
                    "error": None,
                    "elapsed_seconds": round(time.time() - started, 3),
                    "runtime": snap,
                }
        profile_res = _strata_resolve_profile(model, cfg)
        profile = (
            str(profile_res.get("profile") or "")
            if profile_res.get("ok")
            else str(profile_res.get("requested") or "")
        )
        profile_meta = _strata_profile_payload(profile_res)
        desired_url = strata_url_for_port(desired)
        probe = None
        if not profile_res.get("ok"):
            # A healthy external Strata serving this model can be reused even
            # when no local run config/profile exists; never spawn or stop it.
            probe = strata_probe(desired_url, timeout=1.2)
            external_ready = bool(
                probe.get("strata")
                and probe.get("healthy")
                and _strata_model_match(model, probe.get("data"))
            )
            if not external_ready:
                prov = _strata_auto_provision(model, cfg, None, trigger="load")
                if prov.get("status") in ("provisioned", "ready") or prov.get("profile"):
                    try:
                        cfg_new, _cfg_new_path = read_model_config(model)
                    except Exception:
                        cfg_new = None
                    if isinstance(cfg_new, dict):
                        cfg = cfg_new
                        profile_res = _strata_resolve_profile(model, cfg)
                        profile = (
                            str(profile_res.get("profile") or "")
                            if profile_res.get("ok")
                            else str(profile_res.get("requested") or "")
                        )
                        profile_meta = _strata_profile_payload(profile_res)
                if not profile_res.get("ok"):
                    # Fail fast before stopping an existing managed Strata,
                    # unloading llama-swap, or spawning anything.
                    err_text = (
                        profile_res.get("error")
                        or "ไม่พบ profile ของ Strata สำหรับโมเดลนี้"
                    )
                    if (
                        prov
                        and prov.get("status")
                        not in ("missing_files", "not_needed", "skipped", "ready")
                        and prov.get("error")
                    ):
                        err_text = prov["error"]
                    return _fail(
                        409,
                        err_text,
                        **({"strata_provision": prov} if prov else {}),
                    )
        stopped_previous = None
        if snap.get("managed"):
            stopped_previous = strata_stop_managed(reason="switch-model")
            if not stopped_previous.get("ok"):
                return _fail(
                    502,
                    stopped_previous.get("error")
                    or "หยุด Strata เดิมไม่สำเร็จ",
                    stopped_previous=stopped_previous,
                )
        if probe is None:
            # Reuse a healthy external Strata already serving this model on the
            # configured port (never spawn a duplicate and never stop it).
            probe = strata_probe(desired_url, timeout=1.2)
        if (
            probe.get("strata")
            and probe.get("healthy")
            and _strata_model_match(model, probe.get("data"))
        ):
            health = probe.get("data") or {}
            ctx = health.get("max_context") or health.get("context_length")
            with _strata_lock:
                rt = _strata_runtime
                _strata_clear_active_locked(rt)
                rt["state"] = "running"
                rt["external"] = True
                rt["error"] = None
                rt["model"] = model
                rt["profile"] = profile or None
                rt["port"] = desired
                rt["configured_port"] = desired
                rt["fallback_port"] = None
                rt["url"] = desired_url
                rt["context_length"] = ctx
                rt["ready_at"] = time.time()
            _invalidate_components_cache()
            ext_snap = strata_runtime_snapshot()
            log_event(
                "service",
                f"strata external reused model={model} port={desired}",
            )
            return {
                "ok": True,
                "status": 200,
                "backend": "strata",
                "method": "strata-serve",
                "model": model,
                "state": "running",
                "running": True,
                "managed": False,
                "external": True,
                "started": False,
                "already_running": True,
                "pid": None,
                "port": desired,
                "configured_port": desired,
                "fallback_port": None,
                "url": desired_url,
                "profile": profile or None,
                "binary": binary,
                "command": None,
                "context_length": ctx,
                "note": None,
                "error": None,
                "elapsed_seconds": round(time.time() - started, 3),
                "runtime": ext_snap,
                **profile_meta,
            }
        picked = _strata_pick_port(desired)
        if not picked.get("ok"):
            return _fail(503, picked.get("error") or "ไม่พบพอร์ตว่างสำหรับ Strata")
        port = int(picked["port"])
        fallback_port = picked.get("fallback_port")
        note = picked.get("note")
        url = strata_url_for_port(port)
        if port != desired:
            probe2 = strata_probe(url, timeout=0.8)
            if (
                probe2.get("strata")
                and probe2.get("healthy")
                and _strata_model_match(model, probe2.get("data"))
            ):
                health = probe2.get("data") or {}
                ctx = health.get("max_context") or health.get("context_length")
                with _strata_lock:
                    rt = _strata_runtime
                    _strata_clear_active_locked(rt)
                    rt["state"] = "running"
                    rt["external"] = True
                    rt["error"] = None
                    rt["model"] = model
                    rt["profile"] = profile or None
                    rt["port"] = port
                    rt["configured_port"] = desired
                    rt["fallback_port"] = fallback_port
                    rt["url"] = url
                    rt["note"] = note
                    rt["context_length"] = ctx
                    rt["ready_at"] = time.time()
                _invalidate_components_cache()
                ext_snap = strata_runtime_snapshot()
                log_event(
                    "service",
                    f"strata external reused model={model} configured={desired} port={port}",
                )
                return {
                    "ok": True,
                    "status": 200,
                    "backend": "strata",
                    "method": "strata-serve",
                    "model": model,
                    "state": "running",
                    "running": True,
                    "managed": False,
                    "external": True,
                    "started": False,
                    "already_running": True,
                    "pid": None,
                    "port": port,
                    "configured_port": desired,
                    "fallback_port": fallback_port,
                    "url": url,
                    "profile": profile or None,
                    "binary": binary,
                    "command": None,
                    "context_length": ctx,
                    "note": note,
                    "error": None,
                    "elapsed_seconds": round(time.time() - started, 3),
                    "runtime": ext_snap,
                    **profile_meta,
                }
        if not profile_res.get("ok") or not profile:
            return _fail(
                409,
                profile_res.get("error")
                or "ไม่พบ profile ของ Strata สำหรับโมเดลนี้",
            )
        unload_res = (
            _strata_unload_llama_swap()
            if unload_llama
            else {"ok": True, "skipped": True, "disabled": True}
        )
        if not unload_res.get("ok"):
            err = str(
                unload_res.get("error")
                or "หยุดโมเดลใน llama-swap ก่อนเริ่ม Strata ไม่สำเร็จ"
            )
            with _strata_lock:
                rt = _strata_runtime
                rt["proc"] = None
                rt["pid"] = None
                rt["state"] = "error"
                rt["error"] = err
                rt["model"] = model
                rt["profile"] = profile or None
                rt["port"] = port
                rt["configured_port"] = desired
                rt["fallback_port"] = fallback_port
                rt["url"] = url
                rt["note"] = note
                rt["command"] = None
                rt["argv"] = None
                rt["binary"] = binary
                rt["context_length"] = None
            _invalidate_components_cache()
            return _fail(
                502,
                err,
                port=port,
                url=url,
                note=note,
                fallback_port=fallback_port,
                llama_swap_unload=unload_res,
                stopped_previous=stopped_previous,
            )
        argv = [binary, "serve", "--profile", profile, "--port", str(port)]
        command = " ".join(shlex.quote(a) for a in argv)
        envp = os.environ.copy()
        envp["HOME"] = HOME
        envp["PYTHONUNBUFFERED"] = "1"
        cur_path = envp.get("PATH") or "/usr/local/bin:/usr/bin:/bin"
        parts = [p for p in cur_path.split(os.pathsep) if p]
        for extra in (os.path.join(HOME, ".local", "bin"), os.path.dirname(binary)):
            if extra and extra not in parts:
                parts.insert(0, extra)
        envp["PATH"] = os.pathsep.join(parts)
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=True,
                cwd=HOME,
                env=envp,
            )
        except Exception as e:
            err = f"เริ่ม Strata ไม่สำเร็จ: {str(e)[:300]}"
            with _strata_lock:
                rt = _strata_runtime
                rt["proc"] = None
                rt["pid"] = None
                rt["state"] = "error"
                rt["error"] = err
                rt["model"] = model
                rt["profile"] = profile or None
                rt["port"] = port
                rt["configured_port"] = desired
                rt["fallback_port"] = fallback_port
                rt["url"] = url
                rt["note"] = note
                rt["command"] = command
                rt["argv"] = argv
                rt["binary"] = binary
                rt["context_length"] = None
                rt["log_proc"] = None
            _invalidate_components_cache()
            return _fail(
                500,
                err,
                port=port,
                url=url,
                note=note,
                fallback_port=fallback_port,
                command=command,
                llama_swap_unload=unload_res,
                stopped_previous=stopped_previous,
            )
        with _strata_lock:
            rt = _strata_runtime
            rt["log"].clear()
            rt["proc"] = proc
            rt["pid"] = proc.pid
            rt["port"] = port
            rt["configured_port"] = desired
            rt["fallback_port"] = fallback_port
            rt["url"] = url
            rt["model"] = model
            rt["profile"] = profile or None
            rt["binary"] = binary
            rt["argv"] = argv
            rt["command"] = command
            rt["state"] = "starting"
            rt["error"] = None
            rt["started_at"] = started
            rt["ready_at"] = None
            rt["exited_at"] = None
            rt["returncode"] = None
            rt["context_length"] = None
            rt["note"] = note
            rt["log_proc"] = proc
        threading.Thread(
            target=_strata_reader_loop,
            args=(proc,),
            daemon=True,
            name="strata-log",
        ).start()
        _invalidate_components_cache()
        log_event(
            "service",
            f"strata starting model={model} pid={proc.pid} port={port} "
            f"configured={desired} fallback={fallback_port}",
        )
        deadline = time.time() + STRATA_START_TIMEOUT
        health = None
        timed_out = False
        canceled = False
        exited_rc = None
        while time.time() < deadline:
            if _strata_shutdown_event.is_set():
                canceled = True
                break
            rc = proc.poll()
            if rc is not None:
                exited_rc = rc
                break
            probe = strata_probe(
                url,
                timeout=min(1.0, max(0.2, STRATA_HEALTH_INTERVAL)),
            )
            if (
                probe.get("strata")
                and probe.get("healthy")
                and _strata_model_match(model, probe.get("data"))
            ):
                health = probe.get("data") or {}
                break
            time.sleep(STRATA_HEALTH_INTERVAL)
        if health is not None and _strata_shutdown_event.is_set():
            canceled = True
            health = None
        if health is None and not canceled and exited_rc is None:
            timed_out = True
        if health is None:
            term_rc = exited_rc
            if exited_rc is None:
                term_rc = _strata_terminate_proc(proc, STRATA_STOP_TIMEOUT)
            else:
                try:
                    proc.wait(timeout=1)
                except Exception:
                    pass
            if canceled:
                err = "Dashboard กำลังปิด — ยกเลิกการเริ่ม Strata"
            elif exited_rc is not None:
                err = f"Strata ออกก่อนพร้อมใช้งาน (code {exited_rc})"
            else:
                err = f"Strata เริ่มไม่ทันเวลา ({STRATA_START_TIMEOUT:.1f} วิ)"
            with _strata_lock:
                rt = _strata_runtime
                rt["proc"] = None
                rt["pid"] = None
                rt["state"] = "error"
                rt["error"] = err
                rt["external"] = False
                rt["exited_at"] = time.time()
                rt["returncode"] = term_rc
                rt["context_length"] = None
            _invalidate_components_cache()
            snap = strata_runtime_snapshot()
            log_event(
                "service",
                f"strata start failed model={model} port={port} error={err[:200]}",
                "ERROR",
            )
            code = 504 if timed_out else (503 if canceled else 502)
            return _fail(
                code,
                err,
                port=port,
                url=url,
                note=note,
                fallback_port=fallback_port,
                command=command,
                llama_swap_unload=unload_res,
                stopped_previous=stopped_previous,
                runtime=snap,
                log_tail=snap.get("log_tail") or [],
            )
        ctx = health.get("max_context") or health.get("context_length")
        if ctx is not None:
            try:
                ctx = int(ctx)
            except Exception:
                ctx = None
        ready_at = time.time()
        with _strata_lock:
            rt = _strata_runtime
            rt["state"] = "running"
            rt["ready_at"] = ready_at
            rt["context_length"] = ctx
            race_rc = proc.poll()
            if (rt.get("proc") is not proc) or race_rc is not None:
                rt["state"] = "error"
                rt["error"] = f"Strata หยุดทำงานกะทันหัน (code {race_rc if race_rc is not None else 0})"
                rt["proc"] = None
                rt["pid"] = None
                rt["exited_at"] = ready_at
            snap = _strata_snapshot_payload_locked()
        _invalidate_components_cache()
        if snap.get("state") != "running":
            return _fail(
                502,
                snap.get("error") or "เริ่ม Strata ไม่สำเร็จ",
                port=port,
                url=url,
                note=note,
                fallback_port=fallback_port,
                command=command,
                llama_swap_unload=unload_res,
                stopped_previous=stopped_previous,
                runtime=snap,
                log_tail=snap.get("log_tail") or [],
            )
        log_event(
            "service",
            f"strata ready model={model} pid={proc.pid} port={port} "
            f"configured={desired} elapsed={round(time.time() - started, 3)}s",
        )
        return {
            "ok": True,
            "status": 200,
            "backend": "strata",
            "method": "strata-serve",
            "model": model,
            "state": "running",
            "running": True,
            "managed": True,
            "external": False,
            "started": True,
            "already_running": False,
            "pid": proc.pid,
            "port": port,
            "configured_port": desired,
            "fallback_port": fallback_port,
            "url": url,
            "profile": profile,
            "binary": binary,
            "argv": argv,
            "command": command,
            "context_length": ctx,
            "note": note,
            "error": None,
            "elapsed_seconds": round(time.time() - started, 3),
            "startup_seconds": round(ready_at - started, 3),
            "llama_swap_unload": unload_res,
            "stopped_previous": stopped_previous,
            "log_tail": snap.get("log_tail") or [],
            "runtime": snap,
            **profile_meta,
            **({"strata_provision": prov} if prov else {}),
        }


def cleanup_strata_on_exit(reason: str = "dashboard-shutdown") -> dict:
    _strata_shutdown_event.set()
    try:
        return strata_stop_managed(reason=reason, only_model=None)
    except Exception as e:
        return {
            "ok": False,
            "backend": "strata",
            "stopped": False,
            "error": str(e)[:240],
        }


def strata_status_payload() -> dict:
    info = _component_strata(include_version=True)
    snap = strata_runtime_snapshot()
    info["runtime"] = snap
    info["state"] = info.get("state") or snap.get("state")
    return {
        "ok": True,
        "checked_at": time.time(),
        **info,
    }


_STRATA_RES_LOCK = threading.Lock()
_STRATA_RES_CACHE = {"ts": 0.0, "key": None, "data": None}
_STRATA_RES_TTL = 1.0


def _strata_empty_resources(pid=None) -> dict:
    return {
        "ok": False,
        "available": False,
        "root_pid": pid,
        "pids": [],
        "processes": [],
        "ram_bytes": 0,
        "ram_mib": 0.0,
        "ram_gb": 0.0,
        "vram_mib": 0.0,
        "vram_bytes": 0,
        "vram_gb": 0.0,
        "updated_at": time.time(),
    }


def _proc_stat_ppid(pid: int):
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8", errors="ignore") as f:
            raw = f.read()
    except OSError:
        return None
    tail = raw.rsplit(")", 1)[-1].strip().split()
    if len(tail) < 2:
        return None
    try:
        return int(tail[1])
    except ValueError:
        return None


def _proc_cmdline(pid: int) -> list[str]:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            raw = f.read(65536)
    except OSError:
        return []
    return [part.decode("utf-8", "replace") for part in raw.split(b"\x00") if part]


def _proc_rss_bytes(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/status", "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return int(parts[1]) * 1024
    except (OSError, ValueError):
        pass
    try:
        with open(f"/proc/{pid}/statm", "r", encoding="utf-8", errors="ignore") as f:
            parts = f.read().split()
        if len(parts) >= 2:
            return int(parts[1]) * int(os.sysconf("SC_PAGE_SIZE"))
    except Exception:
        pass
    return 0


def _nvidia_vram_by_pid() -> dict[int, float]:
    smi = shutil.which("nvidia-smi") or "/usr/bin/nvidia-smi"
    if not smi or not os.path.isfile(smi):
        return {}
    try:
        proc = subprocess.run(
            [
                smi,
                "--query-compute-apps=pid,used_memory",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
    except Exception:
        return {}
    out = {}
    for line in (proc.stdout or "").splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            pid = int(parts[0])
            mib = float(parts[1])
        except ValueError:
            continue
        out[pid] = out.get(pid, 0.0) + mib
    return out


def _strata_find_root_pid(port=None, hint_pid=None) -> tuple[int | None, dict[int, list[str]]]:
    procs: dict[int, list[str]] = {}
    ppid_of: dict[int, int] = {}
    try:
        entries = os.listdir("/proc")
    except OSError:
        return (int(hint_pid) if hint_pid else None), procs
    for name in entries:
        if not name.isdigit():
            continue
        pid = int(name)
        cmd = _proc_cmdline(pid)
        if not cmd:
            continue
        procs[pid] = cmd
        ppid = _proc_stat_ppid(pid)
        if ppid is not None:
            ppid_of[pid] = ppid
    if hint_pid:
        try:
            hp = int(hint_pid)
        except Exception:
            hp = 0
        if hp and hp in procs:
            return hp, procs
    want_port = None
    if port not in (None, ""):
        try:
            want_port = int(port)
        except Exception:
            want_port = None
    me = os.getpid()
    port_matches = []
    fallback = []
    for pid, cmd in procs.items():
        if pid == me:
            continue
        low_base = [os.path.basename(str(a)).lower() for a in cmd[:2]]
        if not any(
            b in ("strata", "strata.py") or b.startswith("strata.") for b in low_base
        ):
            continue
        if "serve" not in cmd:
            continue
        joined = " ".join(cmd)
        if "dashboard/server.py" in joined:
            continue
        candidate_port = None
        for i, arg in enumerate(cmd):
            if arg == "--port" and i + 1 < len(cmd):
                try:
                    candidate_port = int(cmd[i + 1])
                except ValueError:
                    pass
            elif arg.startswith("--port="):
                try:
                    candidate_port = int(arg.split("=", 1)[1])
                except ValueError:
                    pass
        if want_port is not None and candidate_port == want_port:
            port_matches.append(pid)
        else:
            fallback.append(pid)
    if len(port_matches) == 1:
        return port_matches[0], procs
    if port_matches:
        return sorted(port_matches)[0], procs
    if len(fallback) == 1:
        return fallback[0], procs
    return None, procs


def _strata_process_resources(pid=None, port=None, model=None, refresh=False) -> dict:
    """Real RAM (/proc RSS) + VRAM (nvidia-smi) for the Strata process tree."""
    key = (str(pid or ""), str(port or ""), str(model or ""))
    now = time.time()
    with _STRATA_RES_LOCK:
        cached = _STRATA_RES_CACHE.get("data")
        if (
            not refresh
            and cached is not None
            and _STRATA_RES_CACHE.get("key") == key
            and now - float(_STRATA_RES_CACHE.get("ts") or 0.0) < _STRATA_RES_TTL
        ):
            return dict(cached)
    root_pid, procs = _strata_find_root_pid(port=port, hint_pid=pid)
    if not root_pid:
        data = _strata_empty_resources(pid)
        with _STRATA_RES_LOCK:
            _STRATA_RES_CACHE.update({"ts": now, "key": key, "data": dict(data)})
        return data
    children: dict[int, list[int]] = {}
    for p, cmd in procs.items():
        pp = _proc_stat_ppid(p)
        if pp is not None:
            children.setdefault(pp, []).append(p)
    tree = []
    stack = [root_pid]
    seen = set()
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        tree.append(cur)
        for kid in children.get(cur, []):
            if kid not in seen:
                stack.append(kid)
    vram_by_pid = _nvidia_vram_by_pid()
    items = []
    total_rss = 0
    total_vram = 0.0
    for p in sorted(tree, key=lambda x: (x != root_pid, x)):
        cmd = procs.get(p) or _proc_cmdline(p)
        name = os.path.basename(cmd[0]) if cmd else f"pid-{p}"
        if name.lower().startswith("python") and len(cmd) > 1:
            name = os.path.basename(cmd[1]) or name
        rss = _proc_rss_bytes(p)
        vram = float(vram_by_pid.get(p, 0.0) or 0.0)
        total_rss += rss
        total_vram += vram
        items.append(
            {
                "pid": p,
                "name": name,
                "rss_bytes": rss,
                "ram_mib": round(rss / (1024 * 1024), 1),
                "ram_gb": round(rss / 1e9, 2),
                "vram_mib": round(vram, 1),
                "vram_gb": round(vram * 1024 * 1024 / 1e9, 2),
                "is_root": p == root_pid,
            }
        )
    vram_bytes = int(round(total_vram * 1024 * 1024))
    data = {
        "ok": bool(items),
        "available": bool(items),
        "root_pid": root_pid,
        "pids": tree,
        "processes": items,
        "ram_bytes": total_rss,
        "ram_mib": round(total_rss / (1024 * 1024), 1),
        "ram_gb": round(total_rss / 1e9, 2),
        "vram_mib": round(total_vram, 1),
        "vram_bytes": vram_bytes,
        "vram_gb": round(vram_bytes / 1e9, 2),
        "updated_at": time.time(),
    }
    with _STRATA_RES_LOCK:
        _STRATA_RES_CACHE.update({"ts": now, "key": key, "data": dict(data)})
    return data


def _strata_model_runtime_fields(
    model: str, cfg: dict | None = None, probe_external: bool = False
) -> dict:
    cfg = cfg or {}
    try:
        configured = int(cfg.get("strata_port") or STRATA_PORT)
    except Exception:
        configured = STRATA_PORT
    if not (1 <= configured <= 65535):
        configured = STRATA_PORT
    snap = strata_runtime_snapshot()
    model_key = str(model or "")
    same_model = bool(model_key and snap.get("model") == model_key)
    managed = bool(same_model and snap.get("running") and snap.get("managed"))
    fields = {
        "strata_state": "stopped",
        "strata_pid": None,
        "strata_effective_port": configured,
        "strata_url": strata_url_for_port(configured),
        "strata_managed": managed,
        "strata_external": False,
        "strata_fallback_port": None,
        "strata_error": None,
        "strata_context_length": None,
        "strata_command": None,
        "strata_running": bool(managed),
        "strata_resources": None,
    }
    if same_model:
        fields.update(
            {
                "strata_state": snap.get("state") or "stopped",
                "strata_pid": snap.get("pid") if managed else None,
                "strata_effective_port": snap.get("port") or configured,
                "strata_url": snap.get("url") or strata_url_for_port(configured),
                "strata_fallback_port": snap.get("fallback_port"),
                "strata_error": snap.get("error"),
                "strata_context_length": snap.get("context_length"),
                "strata_command": snap.get("command"),
            }
        )
        if managed:
            fields["strata_resources"] = _strata_process_resources(
                pid=snap.get("pid"),
                port=fields.get("strata_effective_port"),
                model=model,
            )
        if snap.get("external"):
            verify_url = snap.get("url") or strata_url_for_port(configured)
            vprobe = strata_probe(verify_url, timeout=1.0)
            if (
                vprobe.get("strata")
                and vprobe.get("healthy")
                and _strata_model_match(model, vprobe.get("data"))
            ):
                vdata = vprobe.get("data") or {}
                vctx = vdata.get("max_context") or vdata.get("context_length")
                fields.update(
                    {
                        "strata_state": "running",
                        "strata_running": True,
                        "strata_external": True,
                        "strata_managed": False,
                        "strata_pid": None,
                        "strata_effective_port": snap.get("port") or configured,
                        "strata_url": verify_url,
                        "strata_fallback_port": snap.get("fallback_port"),
                        "strata_error": None,
                        "strata_context_length": vctx or snap.get("context_length"),
                        "strata_command": None,
                        "strata_resources": _strata_process_resources(
                            pid=None,
                            port=fields.get("strata_effective_port") or configured,
                            model=model,
                        ),
                    }
                )
                return fields
            _strata_forget_external()
            fields.update(
                {
                    "strata_state": "stopped",
                    "strata_running": False,
                    "strata_external": False,
                    "strata_managed": False,
                    "strata_pid": None,
                    "strata_error": None,
                    "strata_fallback_port": None,
                    "strata_context_length": None,
                    "strata_command": None,
                    "strata_effective_port": configured,
                    "strata_url": strata_url_for_port(configured),
                    "strata_resources": None,
                }
            )
            snap = strata_runtime_snapshot()
    if not managed and probe_external and snap.get("state") not in ("starting", "stopping"):
        configured_url = strata_url_for_port(configured)
        probe = strata_probe(configured_url, timeout=1.0)
        if (
            probe.get("strata")
            and probe.get("healthy")
            and _strata_model_match(model, probe.get("data"))
        ):
            data = probe.get("data") or {}
            ctx = data.get("max_context") or data.get("context_length")
            fields.update(
                {
                    "strata_state": "running",
                    "strata_running": True,
                    "strata_external": True,
                    "strata_managed": False,
                    "strata_pid": None,
                    "strata_effective_port": configured,
                    "strata_url": configured_url,
                    "strata_fallback_port": None,
                    "strata_error": None,
                    "strata_context_length": ctx,
                    "strata_command": None,
                    "strata_resources": _strata_process_resources(
                        pid=None, port=configured, model=model
                    ),
                }
            )
    return fields


def _component_strata(include_version: bool = True):
    binary = strata_binary()
    installed = bool(binary)
    version = None
    if binary and include_version:
        rc, out = _cmd_out([binary, "--version"], timeout=5)
        if rc == 0 and out:
            first = out.splitlines()[0].strip()
            m = re.search(r"\bstrata\s+([0-9A-Za-z._+-]+)", first)
            version = m.group(1) if m else first[:120]
    snap = strata_runtime_snapshot()
    effective_port = snap.get("port") or STRATA_PORT
    configured_port = snap.get("configured_port") or STRATA_PORT
    url = snap.get("url") or strata_url_for_port(effective_port)
    managed = bool(snap.get("managed"))
    running = bool(snap.get("running"))
    external = bool(snap.get("external"))
    state = snap.get("state") or "stopped"
    model = snap.get("model")
    error = snap.get("error")
    pid = snap.get("pid")
    context = snap.get("context_length")
    command = snap.get("command")
    note = snap.get("note")
    if external:
        verify = strata_probe(
            snap.get("url") or strata_url_for_port(effective_port),
            timeout=1.0,
        )
        if (
            verify.get("strata")
            and verify.get("healthy")
            and _strata_model_match(snap.get("model") or "", verify.get("data"))
        ):
            data = verify.get("data") or {}
            context = (
                data.get("max_context")
                or data.get("context_length")
                or context
            )
            model = data.get("model") or data.get("model_name") or model
        else:
            _strata_forget_external()
            snap = strata_runtime_snapshot()
            effective_port = STRATA_PORT
            configured_port = STRATA_PORT
            url = strata_url_for_port(STRATA_PORT)
            managed = False
            running = False
            external = False
            state = "stopped"
            model = None
            error = None
            pid = None
            context = None
            command = None
            note = None
    if not running and state not in ("starting", "stopping"):
        probe_ports = [STRATA_PORT]
        if effective_port != STRATA_PORT:
            probe_ports.append(effective_port)
        for pp in probe_ports:
            if pp == PORT or pp == _url_port(LLAMA_SWAP, 1234):
                continue
            purl = strata_url_for_port(pp)
            probe = strata_probe(purl, timeout=1.0)
            if probe.get("strata") and probe.get("healthy"):
                running = True
                external = True
                managed = False
                state = "running"
                effective_port = pp
                configured_port = snap.get("configured_port") or pp
                url = purl
                pid = None
                data = probe.get("data") or {}
                model = data.get("model") or data.get("model_name") or model
                context = data.get("max_context") or data.get("context_length") or context
                error = None
                break
        if not running and state not in ("starting", "stopping", "error"):
            state = "stopped"
    log_lines = list(snap.get("log") or [])
    resources = (
        _strata_process_resources(pid=pid if managed else None, port=effective_port, model=model)
        if running
        else _strata_empty_resources(pid)
    )
    return {
        "installed": installed,
        "running": running,
        "version": version,
        "path": binary or None,
        "port": effective_port,
        "configured_port": configured_port,
        "fallback_port": snap.get("fallback_port"),
        "url": url,
        "state": "running" if running and state == "running" else state,
        "pid": pid,
        "model": model,
        "managed": bool(managed),
        "external": bool(external),
        "error": error,
        "note": note,
        "context_length": context,
        "command": command,
        "log_tail": log_lines[-20:],
        "supported_architectures": list(STRATA_SUPPORTED_ARCHS),
        "resources": resources,
    }


def components_status(refresh: bool = False) -> dict:
    """Detect installed/running optional components (cached briefly)."""
    now = time.time()
    with _components_lock:
        cached = _components_cache["data"]
        if (
            not refresh
            and cached is not None
            and now - _components_cache["ts"] < _COMPONENTS_CACHE_TTL
        ):
            return cached
    detectors = {
        "llama_swap": _component_llama_swap,
        "ollama": _component_ollama,
        "openwebui": _component_openwebui,
        "comfyui": _component_comfyui,
        "openrgb": _component_openrgb,
        "strata": _component_strata,
        "tailscale": _component_tailscale,
        "cloudflare": _component_cloudflare,
    }
    components = {}
    for cid in COMPONENT_IDS:
        try:
            info = detectors[cid]()
        except Exception as e:  # pragma: no cover - defensive
            info = {"installed": False, "running": False, "version": None, "error": str(e)[:200]}
        info["id"] = cid
        info["name"] = COMPONENT_LABELS[cid]
        components[cid] = info
    data = {"ok": True, "checked_at": now, "components": components}
    with _components_lock:
        _components_cache["ts"] = now
        _components_cache["data"] = data
    return data


# ---- optional component update checks (GitHub / GitLab releases, cached) ----
_COMPONENT_UPDATE_SOURCES = {
    "llama_swap": ("github", "mostlygeek/llama-swap"),
    "ollama": ("github", "ollama/ollama"),
    "openwebui": ("github", "open-webui/open-webui"),
    "comfyui": ("github", "comfyanonymous/ComfyUI"),
    "openrgb": ("gitlab", "CalcProgrammer1%2FOpenRGB"),
    "strata": ("github", "Niko1221/Strata"),
    "tailscale": ("github", "tailscale/tailscale"),
    "cloudflare": ("github", "cloudflare/cloudflared"),
}
_COMPONENT_UPDATE_FLAGS = {
    "llama_swap": "UPDATE_LLAMA_SWAP",
    "ollama": "UPDATE_OLLAMA",
    "openwebui": "UPDATE_OPENWEBUI",
    "comfyui": "UPDATE_COMFYUI",
    "openrgb": "UPDATE_OPENRGB",
    "strata": "STRATA_UPDATE",
    "tailscale": "UPDATE_TAILSCALE",
    "cloudflare": "UPDATE_CLOUDFLARE",
}
_COMPONENT_UNINSTALL_FLAGS = {
    "ollama": "UNINSTALL_OLLAMA",
    "openwebui": "UNINSTALL_OPENWEBUI",
    "comfyui": "UNINSTALL_COMFYUI",
    "openrgb": "UNINSTALL_OPENRGB",
    "strata": "UNINSTALL_STRATA",
    "tailscale": "UNINSTALL_TAILSCALE",
    "cloudflare": "UNINSTALL_CLOUDFLARE",
}
_updates_cache = {"ts": 0.0, "latest": {}, "errors": {}}
_updates_lock = threading.Lock()
_COMPONENT_UPDATE_TTL = max(
    30.0, env_float("DASHBOARD_UPDATE_CHECK_TTL_SEC", 300.0)
)
_COMPONENT_UPDATE_TIMEOUT = max(
    1.0, env_float("DASHBOARD_UPDATE_CHECK_TIMEOUT_SEC", 5.0)
)


def _normalize_version(raw) -> str:
    """Extract a dotted version (e.g. v0.2.34 -> 0.2.34, release_0.9 -> 0.9)."""
    text = str(raw or "").strip()
    if not text:
        return ""
    m = re.search(r"(\d+(?:\.\d+){1,3})(?:[-+_]([0-9A-Za-z.-]+))?", text)
    if not m:
        m2 = re.search(r"(\d+)", text)
        return m2.group(1) if m2 else ""
    return m.group(0).lstrip("vV")


def _version_tuple(raw):
    norm = _normalize_version(raw)
    if not norm:
        return None
    core = re.split(r"[-+_]", norm, maxsplit=1)[0]
    parts = [int(x) for x in core.split(".") if x.isdigit()]
    if not parts:
        return None
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])


def _version_newer(latest, current) -> bool:
    lt = _version_tuple(latest)
    ct = _version_tuple(current)
    if lt is None or ct is None:
        return False
    return lt > ct


def _update_fetch_json(url: str):
    try:
        req = Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "local-ai-dashboard/update-check",
            },
            method="GET",
        )
        with urlopen(req, timeout=_COMPONENT_UPDATE_TIMEOUT) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except Exception:
        return None


def _update_extract_version(data):
    if isinstance(data, dict):
        for key in ("tag_name", "name", "version", "tag"):
            val = data.get(key)
            if isinstance(val, str) and _normalize_version(val):
                return val.strip()
        return ""
    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict):
            for key in ("tag_name", "name", "version", "tag"):
                val = first.get(key)
                if isinstance(val, str) and _normalize_version(val):
                    return val.strip()
        elif isinstance(first, str) and _normalize_version(first):
            return first.strip()
    return ""


def _component_latest_version(cid: str):
    """Return (latest_version_or_None, error_or_None) for one component."""
    source = _COMPONENT_UPDATE_SOURCES.get(cid)
    if not source:
        return None, "unknown component"
    kind, repo = source
    if kind == "github":
        base = str(env("COMPONENT_UPDATE_GITHUB_API", "https://api.github.com")).rstrip("/")
        override = str(env("COMPONENT_UPDATE_URL_" + cid.upper(), "") or "").strip()
        urls = [override] if override else [
            f"{base}/repos/{repo}/releases/latest",
            f"{base}/repos/{repo}/tags?per_page=1",
        ]
    else:
        base = str(
            env("COMPONENT_UPDATE_GITLAB_API", "https://gitlab.com/api/v4")
        ).rstrip("/")
        override = str(env("COMPONENT_UPDATE_URL_" + cid.upper(), "") or "").strip()
        urls = [override] if override else [
            f"{base}/projects/{repo}/releases?per_page=1",
            f"{base}/projects/{repo}/repository/tags?per_page=1",
        ]
    last_err = "latest version unavailable"
    for url in urls:
        data = _update_fetch_json(url)
        if data is None:
            last_err = "request failed"
            continue
        ver = _update_extract_version(data)
        if ver:
            return ver, None
        last_err = "no version in response"
    return None, last_err


def _component_latest_versions(refresh: bool = False):
    now = time.time()
    with _updates_lock:
        fresh = (
            not refresh
            and _updates_cache["latest"]
            and now - _updates_cache["ts"] < _COMPONENT_UPDATE_TTL
        )
        if fresh:
            return dict(_updates_cache["latest"]), dict(_updates_cache["errors"]), _updates_cache["ts"], True
    latest = {}
    errors = {}
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=len(COMPONENT_IDS)
    ) as pool:
        futures = {
            pool.submit(_component_latest_version, cid): cid for cid in COMPONENT_IDS
        }
        for fut in concurrent.futures.as_completed(futures):
            cid = futures[fut]
            try:
                ver, err = fut.result()
            except Exception as e:  # pragma: no cover - defensive
                ver, err = None, str(e)[:200]
            if ver:
                latest[cid] = ver
            elif err:
                errors[cid] = err
    fetched_at = time.time()
    with _updates_lock:
        _updates_cache["ts"] = fetched_at
        _updates_cache["latest"] = latest
        _updates_cache["errors"] = errors
    return dict(latest), dict(errors), fetched_at, False


def components_updates(refresh: bool = False) -> dict:
    """Installed vs latest versions for all optional components."""
    status = components_status(refresh=refresh)
    latest, errors, fetched_at, cached = _component_latest_versions(refresh=refresh)
    now = time.time()
    out = {}
    for cid in COMPONENT_IDS:
        info = dict(status["components"].get(cid) or {})
        installed = bool(info.get("installed"))
        cur_raw = info.get("version")
        cur_norm = _normalize_version(cur_raw)
        latest_raw = latest.get(cid)
        latest_norm = _normalize_version(latest_raw)
        err = errors.get(cid)
        update_available = False
        if not installed:
            state = "not_installed"
        elif not cur_norm or not latest_norm:
            state = "unknown"
        elif _version_newer(latest_norm, cur_norm):
            state = "update_available"
            update_available = True
        else:
            state = "up_to_date"
        info.update(
            {
                "id": cid,
                "name": COMPONENT_LABELS[cid],
                "installed": installed,
                "running": bool(info.get("running")),
                "installed_version": cur_raw,
                "current": cur_norm or (str(cur_raw) if cur_raw else None),
                "latest": latest_norm or (str(latest_raw) if latest_raw else None),
                "latest_version": latest_norm or (str(latest_raw) if latest_raw else None),
                "latest_tag": latest_raw,
                "update_available": update_available,
                "status": state,
                "error": err,
            }
        )
        out[cid] = info
    return {
        "ok": True,
        "checked_at": now,
        "fetched_at": fetched_at,
        "cached": cached,
        "components": out,
    }


# ---- whitelisted component installer jobs (async) --------------------------
_COMPONENT_JOBS: dict = {}
_COMPONENT_JOBS_LOCK = threading.Lock()
_COMPONENT_JOBS_KEEP = 12
_COMPONENT_JOB_TIMEOUT = max(60, env_int("DASHBOARD_COMPONENT_JOB_TIMEOUT_SEC", 1800))


def _install_target_user() -> str:
    for candidate in (
        env("DASHBOARD_USER"),
        os.environ.get("SUDO_USER"),
        os.environ.get("USER"),
    ):
        name = str(candidate or "").strip()
        if name:
            return name
    try:
        name = pwd.getpwuid(os.geteuid()).pw_name
        if name:
            return name
    except Exception:
        pass
    return "root"


def _component_job_env(component: str, dry_run: bool, action: str = "install") -> dict:
    """Minimal, explicit environment for the installer stage script."""
    base_path = os.environ.get("PATH") or "/usr/local/bin:/usr/bin:/bin"
    local_bin = os.path.join(HOME, ".local", "bin")
    if local_bin not in base_path.split(os.pathsep):
        base_path = local_bin + os.pathsep + base_path
    job_env = {
        "PATH": base_path,
        "HOME": HOME,
        "LANG": os.environ.get("LANG") or "C.UTF-8",
        "NO_COLOR": "1",
        "INSTALL_DIR": INSTALL_ROOT,
        "STATE_FILE": os.path.join(INSTALL_ROOT, ".install-state"),
        "ENV_FILE": ENV_FILE,
        "DASHBOARD_USER": _install_target_user(),
        "DRY_RUN": "1" if dry_run else "0",
        "COMPONENTS_ONLY": "1",
        "INSTALL_OLLAMA": "0",
        "INSTALL_OPENWEBUI": "0",
        "INSTALL_COMFYUI": "0",
        "INSTALL_OPENRGB": "0",
        "INSTALL_STRATA": "0",
        "INSTALL_TAILSCALE": "0",
        "INSTALL_CLOUDFLARE": "0",
        "STRATA_UPDATE": "0",
        "UPDATE_LLAMA_SWAP": "0",
        "UPDATE_OLLAMA": "0",
        "UPDATE_OPENWEBUI": "0",
        "UPDATE_COMFYUI": "0",
        "UPDATE_OPENRGB": "0",
        "UPDATE_TAILSCALE": "0",
        "UPDATE_CLOUDFLARE": "0",
        "UNINSTALL_OLLAMA": "0",
        "UNINSTALL_OPENWEBUI": "0",
        "UNINSTALL_COMFYUI": "0",
        "UNINSTALL_OPENRGB": "0",
        "UNINSTALL_STRATA": "0",
        "UNINSTALL_TAILSCALE": "0",
        "UNINSTALL_CLOUDFLARE": "0",
    }
    if action == "uninstall":
        job_env[_COMPONENT_UNINSTALL_FLAGS[component]] = "1"
    else:
        install_flag = _COMPONENT_INSTALL_FLAGS.get(component)
        if install_flag:
            job_env[install_flag] = "1"
        if action == "update":
            update_flag = _COMPONENT_UPDATE_FLAGS.get(component)
            if update_flag:
                job_env[update_flag] = "1"
            if component == "strata":
                job_env["STRATA_UPDATE"] = "1"
    for key in (
        "OPENWEBUI_PORT",
        "OPENWEBUI_IMAGE",
        "COMFYUI_DIR",
        "STRATA_PORT",
        "STRATA_BIN",
        "STRATA_URL",
        "STRATA_PROFILE",
        "LLAMA_SWAP_BIN",
        "LLAMA_SWAP_URL",
        "LLAMA_SWAP_RELEASE_API",
        "LLAMA_SWAP_REPO",
        "CLOUDFLARE_TUNNEL_TOKEN",
        "CLOUDFLARE_CONFIG_FILE",
        "CLOUDFLARED_BIN",
    ):
        value = str(env(key) or "").strip()
        if value:
            job_env[key] = value
    job_env.setdefault("STRATA_PORT", str(STRATA_PORT))
    job_env.setdefault("STRATA_BIN", STRATA_BIN)
    job_env.setdefault("LLAMA_SWAP_URL", LLAMA_SWAP)
    return job_env


def _append_job_line(job: dict, line: str) -> None:
    line = ANSI.sub("", str(line)).rstrip("\r\n")
    if not line:
        return
    with _COMPONENT_JOBS_LOCK:
        job["output"].append(line[:2000])
        job["lines"] = len(job["output"])


def _job_public(job: dict) -> dict:
    with _COMPONENT_JOBS_LOCK:
        out = list(job.get("output") or [])
        started = job.get("started")
        finished = job.get("finished")
        return {
            "id": job["id"],
            "component": job["component"],
            "name": COMPONENT_LABELS.get(job["component"], job["component"]),
            "action": job.get("action") or "install",
            "status": job["status"],
            "dry_run": job["dry_run"],
            "exit_code": job.get("exit_code"),
            "timed_out": bool(job.get("timed_out")),
            "started": started,
            "finished": finished,
            "elapsed": round((finished or time.time()) - started, 1) if started else 0,
            "lines": len(out),
            "output": out[-200:],
        }


def _component_job_worker(job: dict, argv: list, child_env: dict, sudo_password=None) -> None:
    proc = None
    stop = threading.Event()
    try:
        job["status"] = "running"
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.PIPE if sudo_password else subprocess.DEVNULL,
            text=True,
            bufsize=1,
            env=child_env,
            cwd=INSTALL_ROOT,
            start_new_session=True,
        )
        job["pid"] = proc.pid
        if sudo_password:
            try:
                proc.stdin.write(sudo_password + "\n")
                proc.stdin.flush()
            except Exception:
                pass
            finally:
                sudo_password = None
                try:
                    proc.stdin.close()
                except Exception:
                    pass

        def _watch():
            if stop.wait(_COMPONENT_JOB_TIMEOUT):
                return
            if proc.poll() is None:
                job["timed_out"] = True
                _append_job_line(job, f"[timeout] job exceeded {_COMPONENT_JOB_TIMEOUT}s")
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except Exception:
                    pass

        threading.Thread(target=_watch, daemon=True).start()
        for line in proc.stdout:
            _append_job_line(job, line)
        rc = proc.wait()
        job["exit_code"] = rc
        job["status"] = "done" if rc == 0 else "error"
    except Exception as e:
        job["status"] = "error"
        job["exit_code"] = None
        _append_job_line(job, f"[error] {e}")
    finally:
        sudo_password = None
        stop.set()
        try:
            if proc is not None and proc.stdout is not None:
                proc.stdout.close()
        except Exception:
            pass
        job["finished"] = time.time()
        if job.get("timed_out"):
            job["status"] = "error"
        if job.get("component") == "llama_swap":
            try:
                invalidate_status_cache()
            except Exception:
                pass
        if job.get("component") == "strata":
            try:
                _invalidate_strata_model_caches()
            except Exception:
                pass
            try:
                sync = resync_llama_swap(
                    reason=f"component-{job.get('action') or 'install'}:strata"
                )
                if not sync.get("ok"):
                    _append_job_line(
                        job,
                        "[warn] llama-swap resync: "
                        + str(sync.get("error") or sync.get("sudo_error") or "unknown")[:200],
                    )
            except Exception as e:
                _append_job_line(job, f"[warn] llama-swap resync failed: {str(e)[:200]}")
        components_status(refresh=True)


def component_install_start(
    component: str,
    dry_run: bool = False,
    action: str = "install",
    sudo_password=None,
):
    """Validate + launch an installer/update job. Returns (http_status, payload)."""
    component = str(component or "").strip().lower()
    sudo_password = sudo_password if isinstance(sudo_password, str) and sudo_password else None
    if component not in COMPONENT_IDS:
        return 400, {
            "ok": False,
            "error": "component must be one of: " + ", ".join(COMPONENT_IDS),
            "allowed": list(COMPONENT_IDS),
        }
    if action not in ("install", "update", "uninstall"):
        return 400, {"ok": False, "error": "action must be install, update or uninstall"}
    lock = core.pacman_lock_info()
    if not dry_run and lock.get("locked"):
        return 409, {
            "ok": False,
            "error": core.pacman_lock_error(lock),
            "pacman_locked": True,
            "pacman_lock_path": lock.get("path"),
        }
    if component == "llama_swap" and action != "update":
        return 400, {
            "ok": False,
            "error": "llama-swap เป็นคอมโพเนนต์หลักที่ติดตั้งพร้อมชุดติดตั้ง — รองรับเฉพาะการอัปเดต",
            "allowed_actions": ["update"],
        }
    script_name = "update-llama-swap.sh" if component == "llama_swap" else "03_ai_backends.sh"
    script = os.path.join(INSTALL_ROOT, "scripts", script_name)
    if not os.path.isfile(script):
        return 500, {"ok": False, "error": f"ไม่พบสคริปต์: {script}"}
    status = components_status(refresh=True)["components"][component]
    if action == "install" and status.get("installed") and not dry_run:
        return 409, {
            "ok": False,
            "error": f"{COMPONENT_LABELS[component]} ติดตั้งแล้ว",
            "component": status,
        }
    if action in ("update", "uninstall") and not status.get("installed") and not dry_run:
        return 409, {
            "ok": False,
            "error": f"{COMPONENT_LABELS[component]} ยังไม่ได้ติดตั้ง",
            "component": status,
        }
    conflict = None
    with _COMPONENT_JOBS_LOCK:
        for existing in _COMPONENT_JOBS.values():
            if existing["component"] == component and existing["status"] in ("queued", "running"):
                conflict = existing
                break
        if conflict is not None:
            job = None
        else:
            job = {
                "id": secrets.token_urlsafe(9),
                "component": component,
                "action": action,
                "status": "queued",
                "dry_run": bool(dry_run),
                "started": time.time(),
                "finished": None,
                "exit_code": None,
                "output": deque(maxlen=600),
                "lines": 0,
                "timed_out": False,
            }
            finished = [
                j for j in _COMPONENT_JOBS.values()
                if j["status"] not in ("queued", "running")
            ]
            for old in sorted(finished, key=lambda j: j.get("finished") or 0)[
                : max(0, len(finished) - _COMPONENT_JOBS_KEEP + 1)
            ]:
                _COMPONENT_JOBS.pop(old["id"], None)
            _COMPONENT_JOBS[job["id"]] = job
    if conflict is not None:
        verb = {"update": "อัปเดต", "uninstall": "ลบ"}.get(action, "ติดตั้ง")
        return 409, {
            "ok": False,
            "error": f"{COMPONENT_LABELS[component]} กำลัง{verb}อยู่",
            "job": _job_public(conflict),
        }
    if action == "uninstall" and component == "strata" and not dry_run:
        # Only stop the Dashboard-managed process; external Strata is untouched.
        stopped = strata_stop_managed(reason="component-uninstall")
        log_event(
            "system",
            f"component uninstall pre-stop strata job={job['id']} "
            f"stopped={bool(stopped.get('stopped'))} external={bool(stopped.get('external'))}",
        )

    job_env = _component_job_env(component, dry_run, action=action)
    sudo_stdin = None
    if dry_run or os.geteuid() == 0 or component == "strata":
        argv = ["bash", script]
        child_env = job_env
    else:
        sudo_rc, _sudo_out = _cmd_out(["sudo", "-n", "true"], timeout=3)
        if sudo_rc == 0:
            argv = ["sudo", "-n", "env"] + [
                f"{k}={v}" for k, v in job_env.items()
            ] + ["bash", script]
        elif sudo_password:
            argv = ["sudo", "-S", "-p", "", "env"] + [
                f"{k}={v}" for k, v in job_env.items()
            ] + ["bash", script]
            sudo_stdin = sudo_password
            sudo_password = None
        else:
            with _COMPONENT_JOBS_LOCK:
                _COMPONENT_JOBS.pop(job["id"], None)
            return 403, {
                "ok": False,
                "error": (
                    "ต้องสิทธิ์ root สำหรับจัดการคอมโพเนนต์จริง — กรุณากรอกรหัส sudo "
                    "หรือใช้โหมด dry-run"
                ),
                "needs_sudo_password": True,
            }
        child_env = {
            "PATH": job_env["PATH"],
            "HOME": HOME,
            "LANG": job_env["LANG"],
        }
    log_event(
        "system",
        f"component {action} {'dry-run' if dry_run else 'start'}: {component} job={job['id']}",
    )
    threading.Thread(
        target=_component_job_worker,
        args=(job, argv, child_env, sudo_stdin),
        daemon=True,
    ).start()
    sudo_stdin = None
    return 202, {"ok": True, "job": _job_public(job)}


def component_update_start(component: str, dry_run: bool = False, sudo_password=None):
    """Update an installed component (llama-swap/Ollama/Open WebUI/ComfyUI/OpenRGB/Strata/Tailscale)."""
    return component_install_start(
        component, dry_run=dry_run, action="update", sudo_password=sudo_password
    )


def component_uninstall_start(component: str, dry_run: bool = False, sudo_password=None):
    """Uninstall an installed optional component; data volumes are preserved."""
    return component_install_start(
        component, dry_run=dry_run, action="uninstall", sudo_password=sudo_password
    )


def component_install_status(job_id: str = ""):
    """Return one job or the recent job list."""
    with _COMPONENT_JOBS_LOCK:
        jobs = list(_COMPONENT_JOBS.values())
    if job_id:
        job = next((j for j in jobs if j["id"] == job_id), None)
        if not job:
            return 404, {"ok": False, "error": "job not found"}
        return 200, {"ok": True, "job": _job_public(job)}
    return 200, {
        "ok": True,
        "jobs": sorted(
            (_job_public(j) for j in jobs),
            key=lambda j: j.get("started") or 0,
            reverse=True,
        ),
    }


# ---- Tailscale: status, interactive login job, disconnect/logout ----------
# Tailscale is an optional component. When the dashboard user is configured as
# the Tailscale operator (`tailscale set --operator=$USER` by the installer),
# `tailscale status/up/down/logout` work directly without sudo. Otherwise we
# fall back to sudo (NOPASSWD or the sudo password prompt, same as components).
_TAILSCALE_JOB: dict | None = None
_TAILSCALE_JOB_LOCK = threading.RLock()
_TAILSCALE_LOGIN_TIMEOUT = max(
    30.0, env_float("DASHBOARD_TAILSCALE_LOGIN_TIMEOUT_SEC", 600.0)
)
_TAILSCALE_LOG_LINES = 200
_TAILSCALE_LOGIN_URL_RE = re.compile(
    r"https://login\.tailscale\.com/[A-Za-z0-9_/?=&.%+~-]+"
)
_TAILSCALE_SECRET_RE = re.compile(r"tskey-[A-Za-z0-9_-]+")
_TAILSCALE_AUTHKEY_FLAG_RE = re.compile(
    r"(--?auth[_-]?key[= ]+)[^\s\"']+", re.IGNORECASE
)


def _tailscale_bin() -> str:
    for cand in ("/usr/bin/tailscale", "/usr/local/bin/tailscale"):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return shutil.which("tailscale") or ""


def _tailscale_bool(value, default: bool = False) -> bool:
    if value is None:
        return bool(default)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _tailscale_redact(text, extra_secrets=()) -> str:
    out = str(text or "")
    for secret in extra_secrets or ():
        secret = str(secret or "")
        if len(secret) >= 6 and secret in out:
            out = out.replace(secret, "***")
    out = _TAILSCALE_SECRET_RE.sub("tskey-***", out)
    out = _TAILSCALE_AUTHKEY_FLAG_RE.sub(r"\1***", out)
    return out


def _tailscale_read_status(binary: str):
    """Read `tailscale status --json`; returns (data_or_None, rc, error)."""
    try:
        p = subprocess.run(
            [binary, "status", "--json"],
            capture_output=True,
            text=True,
            timeout=5,
            env={**os.environ, "HOME": HOME},
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return None, 127, "tailscale binary not found"
    except subprocess.TimeoutExpired:
        return None, 124, "tailscale status timed out"
    except Exception as e:  # pragma: no cover - defensive
        return None, 1, str(e)[:300]
    stdout = (p.stdout or "").strip()
    if p.returncode == 0 and stdout:
        try:
            data = json.loads(stdout)
            if isinstance(data, dict):
                return data, 0, None
            return None, 1, "unexpected tailscale status payload"
        except Exception as e:
            return None, 1, f"invalid tailscale status JSON: {str(e)[:160]}"
    err = (p.stderr or "").strip() or stdout
    return None, p.returncode or 1, (err or "tailscale status unavailable")[:300]


def _tailscale_job_public(job=None) -> dict | None:
    with _TAILSCALE_JOB_LOCK:
        if job is None:
            job = _TAILSCALE_JOB
        if not job:
            return None
        out = list(job.get("output") or [])
        started = job.get("started")
        finished = job.get("finished")
        return {
            "id": job["id"],
            "status": job.get("status") or "queued",
            "mode": job.get("mode") or "interactive",
            "started": started,
            "finished": finished,
            "elapsed": round((finished or time.time()) - started, 1) if started else 0,
            "exit_code": job.get("exit_code"),
            "timed_out": bool(job.get("timed_out")),
            "cancelled": bool(job.get("cancel_requested")),
            "auth_url": job.get("auth_url"),
            "hostname": job.get("hostname"),
            "ssh": bool(job.get("ssh")),
            "accept_routes": bool(job.get("accept_routes")),
            "lines": len(out),
            "log": out[-_TAILSCALE_LOG_LINES:],
            "output": out[-_TAILSCALE_LOG_LINES:],
            "error": job.get("error"),
        }


def _tailscale_job_log(job: dict, line, secrets=()) -> str:
    text = ANSI.sub("", str(line or "")).rstrip("\r\n")
    if not text.strip():
        return ""
    text = _tailscale_redact(text, secrets)[:2000]
    with _TAILSCALE_JOB_LOCK:
        job["output"].append(text)
        job["lines"] = len(job["output"])
        if not job.get("auth_url"):
            m = _TAILSCALE_LOGIN_URL_RE.search(text)
            if m:
                url = m.group(0).rstrip(".,);]'\"")
                if url:
                    job["auth_url"] = url[:500]
    return text


def _tailscale_kill_later(proc, delay: float = 5.0) -> None:
    def _kill():
        try:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            pass

    threading.Thread(target=_kill, daemon=True, name="tailscale-kill-later").start()


def _tailscale_command_plan(args, sudo_password=None):
    """Resolve argv for a tailscale command via operator (direct) or sudo.

    Returns (argv, sudo_stdin, http_code, error_payload).
    """
    binary = _tailscale_bin()
    if not binary:
        return None, None, 409, {
            "ok": False,
            "error": "ยังไม่ได้ติดตั้ง Tailscale — ติดตั้งก่อนในแท็บ Tailscale หรือรัน ./install.sh --with-tailscale",
            "error_code": "tailscale_not_installed",
        }
    rc, _out = _cmd_out([binary, "status", "--json"], timeout=5)
    if rc == 0:
        return [binary] + list(args), None, 0, None
    sudo_rc, _sudo_out = _cmd_out(["sudo", "-n", "true"], timeout=3)
    if sudo_rc == 0:
        return ["sudo", "-n", binary] + list(args), None, 0, None
    if isinstance(sudo_password, str) and sudo_password:
        return ["sudo", "-S", "-p", "", binary] + list(args), sudo_password, 0, None
    return None, None, 403, {
        "ok": False,
        "error": (
            "ต้องสิทธิ์ root สำหรับสั่ง Tailscale — กรุณากรอกรหัส sudo "
            "หรือตั้ง operator ด้วย: sudo tailscale set --operator=$USER"
        ),
        "error_code": "sudo_required",
        "needs_sudo_password": True,
    }


_TAILSCALE_DEFAULT_CONTROL_URL = "https://controlplane.tailscale.com"
_TAILSCALE_DEFAULT_NETFILTER_MODE = 2


def _tailscale_dashboard_user() -> str:
    try:
        name = pwd.getpwuid(os.geteuid()).pw_name
        if name:
            return name
    except Exception:
        pass
    return str(os.environ.get("USER") or os.environ.get("LOGNAME") or "").strip()


def _tailscale_read_prefs(sudo_password=None) -> dict:
    """Read `tailscale debug prefs` JSON (best effort)."""
    argv, sudo_stdin, code, _payload = _tailscale_command_plan(
        ["debug", "prefs"], sudo_password
    )
    if code or not argv:
        return {}
    kwargs = {
        "capture_output": True,
        "text": True,
        "timeout": 5,
        "env": {
            "PATH": os.environ.get("PATH") or "/usr/local/bin:/usr/bin:/bin",
            "HOME": HOME,
            "LANG": os.environ.get("LANG") or "C.UTF-8",
            "NO_COLOR": "1",
        },
        "cwd": HOME,
    }
    if sudo_stdin:
        kwargs["input"] = sudo_stdin + "\n"
    else:
        kwargs["stdin"] = subprocess.DEVNULL
    try:
        p = subprocess.run(argv, **kwargs)
    except Exception:
        return {}
    if p.returncode != 0:
        return {}
    stdout = (p.stdout or "").strip()
    if not stdout:
        return {}
    try:
        data = json.loads(stdout)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _tailscale_up_pref_flags(prefs: dict) -> dict[str, str]:
    """Translate non-default `debug prefs` settings to `tailscale up` flags.

    `tailscale up` requires every non-default preference to be mentioned
    explicitly, otherwise it aborts with "requires mentioning all non-default
    flags". Preserving them here keeps routes/SSH/exit-node/operator intact.
    """
    prefs = prefs if isinstance(prefs, dict) else {}
    flags: dict[str, str] = {}

    def _add(flag: str, enabled: bool, *, default: bool = False) -> None:
        if bool(enabled) != bool(default):
            flags[flag] = flag if enabled else f"{flag}=false"

    control = str(prefs.get("ControlURL") or "").strip()
    if control and control.rstrip("/") != _TAILSCALE_DEFAULT_CONTROL_URL:
        flags["--login-server"] = f"--login-server={control}"
    _add("--accept-routes", _tailscale_bool(prefs.get("RouteAll"), False))
    exit_ip = str(prefs.get("ExitNodeIP") or "").strip()
    exit_id = str(prefs.get("ExitNodeID") or "").strip()
    exit_node = exit_ip or exit_id
    if exit_node:
        flags["--exit-node"] = f"--exit-node={exit_node}"
    _add(
        "--exit-node-allow-lan-access",
        _tailscale_bool(prefs.get("ExitNodeAllowLANAccess"), False),
    )
    _add("--accept-dns", _tailscale_bool(prefs.get("CorpDNS"), True), default=True)
    _add("--ssh", _tailscale_bool(prefs.get("RunSSH"), False))
    _add("--shields-up", _tailscale_bool(prefs.get("ShieldsUp"), False))
    tags = prefs.get("AdvertiseTags")
    if isinstance(tags, list):
        clean_tags = [str(t).strip() for t in tags if str(t).strip()]
        if clean_tags:
            flags["--advertise-tags"] = "--advertise-tags=" + ",".join(clean_tags)
    host = str(prefs.get("Hostname") or "").strip()
    if host:
        flags["--hostname"] = f"--hostname={host}"
    raw_routes = prefs.get("AdvertiseRoutes")
    if isinstance(raw_routes, list):
        routes = [str(r).strip() for r in raw_routes if str(r).strip()]
        has_exit = any(r in ("0.0.0.0/0", "::/0") for r in routes)
        other = [r for r in routes if r not in ("0.0.0.0/0", "::/0")]
        if has_exit:
            flags["--advertise-exit-node"] = "--advertise-exit-node"
        if other:
            flags["--advertise-routes"] = "--advertise-routes=" + ",".join(other)
    _add(
        "--snat-subnet-routes",
        not _tailscale_bool(prefs.get("NoSNAT"), False),
        default=True,
    )
    _add(
        "--stateful-filtering",
        not _tailscale_bool(prefs.get("NoStatefulFiltering"), True),
    )
    nfm = prefs.get("NetfilterMode")
    try:
        if nfm is not None and int(nfm) != _TAILSCALE_DEFAULT_NETFILTER_MODE:
            mode = {0: "off", 1: "nodivert", 2: "on"}.get(int(nfm))
            if mode:
                flags["--netfilter-mode"] = f"--netfilter-mode={mode}"
    except (TypeError, ValueError):
        pass
    app_connector = prefs.get("AppConnector")
    if isinstance(app_connector, dict) and _tailscale_bool(
        app_connector.get("Advertise"), False
    ):
        flags["--advertise-connector"] = "--advertise-connector"
    _add("--report-posture", _tailscale_bool(prefs.get("PostureChecking"), False))
    operator = str(prefs.get("OperatorUser") or "").strip()
    if operator:
        flags["--operator"] = f"--operator={operator}"
    return flags


def _tailscale_operator_for_dashboard(prefs: dict) -> str:
    user = _tailscale_dashboard_user()
    if user and user != "root":
        return user
    return str((prefs or {}).get("OperatorUser") or "").strip()


def _tailscale_build_up_args(
    prefs: dict,
    *,
    hostname: str = "",
    ssh: bool = True,
    accept_routes: bool = True,
    authkey: str = "",
    operator: str = "",
) -> list[str]:
    prefs = prefs if isinstance(prefs, dict) else {}
    flags = _tailscale_up_pref_flags(prefs)
    hostname = str(hostname or "").strip()
    if hostname:
        flags["--hostname"] = f"--hostname={hostname}"
    if ssh:
        flags["--ssh"] = "--ssh"
    elif "--ssh" in flags:
        flags["--ssh"] = "--ssh=false"
    if accept_routes:
        flags["--accept-routes"] = "--accept-routes"
    elif "--accept-routes" in flags:
        flags["--accept-routes"] = "--accept-routes=false"
    operator = str(operator or "").strip() or str(prefs.get("OperatorUser") or "").strip()
    if operator:
        flags["--operator"] = f"--operator={operator}"
    args = ["up"]
    args.extend(flags.values())
    if authkey:
        args.append(f"--authkey={authkey}")
    return args


def _tailscale_login_worker(job: dict, argv: list, sudo_stdin=None, authkey=None) -> None:
    proc = None
    stop = threading.Event()
    secrets = [authkey] if authkey else []
    try:
        with _TAILSCALE_JOB_LOCK:
            if job.get("cancel_requested"):
                job["status"] = "cancelled"
                job["finished"] = time.time()
                job["error"] = None
                return
            job["status"] = "running"
        envp = {
            "PATH": os.environ.get("PATH") or "/usr/local/bin:/usr/bin:/bin",
            "HOME": HOME,
            "LANG": os.environ.get("LANG") or "C.UTF-8",
            "NO_COLOR": "1",
        }
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.PIPE if sudo_stdin else subprocess.DEVNULL,
            text=True,
            bufsize=1,
            env=envp,
            cwd=HOME,
            start_new_session=True,
        )
        with _TAILSCALE_JOB_LOCK:
            job["proc"] = proc
            job["pid"] = proc.pid
            if job.get("cancel_requested"):
                # Cancel raced with process start.
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except Exception:
                    pass
        if sudo_stdin:
            try:
                proc.stdin.write(sudo_stdin + "\n")
                proc.stdin.flush()
            except Exception:
                pass
            finally:
                sudo_stdin = None
                try:
                    proc.stdin.close()
                except Exception:
                    pass

        def _watch():
            if stop.wait(_TAILSCALE_LOGIN_TIMEOUT):
                return
            if proc.poll() is None:
                with _TAILSCALE_JOB_LOCK:
                    job["timed_out"] = True
                _tailscale_job_log(
                    job,
                    f"[timeout] tailscale login exceeded {_TAILSCALE_LOGIN_TIMEOUT:.0f}s",
                    secrets,
                )
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except Exception:
                    pass
                time.sleep(5.0)
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except Exception:
                        pass

        threading.Thread(target=_watch, daemon=True, name="tailscale-login-timeout").start()
        for raw_line in proc.stdout:
            _tailscale_job_log(job, raw_line, secrets)
        rc = proc.wait()
        with _TAILSCALE_JOB_LOCK:
            job["exit_code"] = rc
            timed_out = bool(job.get("timed_out"))
            cancel_req = bool(job.get("cancel_requested"))
        if timed_out:
            status = "error"
            error = f"Tailscale login เกินเวลา {_TAILSCALE_LOGIN_TIMEOUT:.0f} วินาที"
        elif cancel_req:
            status = "cancelled"
            error = None
        elif rc == 0:
            status = "done"
            error = None
        else:
            status = "error"
            error = f"tailscale up ออกด้วยรหัส {rc}"
        with _TAILSCALE_JOB_LOCK:
            job["status"] = status
            job["error"] = error
            job["finished"] = time.time()
            job["proc"] = None
        if error:
            _tailscale_job_log(job, f"[error] {error}", secrets)
        else:
            _tailscale_job_log(job, f"[{status}]", secrets)
    except Exception as e:
        with _TAILSCALE_JOB_LOCK:
            job["status"] = "error"
            job["error"] = _tailscale_redact(str(e)[:300], secrets)
            job["finished"] = time.time()
            job["proc"] = None
        _tailscale_job_log(job, f"[error] {e}", secrets)
    finally:
        stop.set()
        sudo_stdin = None
        with _TAILSCALE_JOB_LOCK:
            if job.get("finished") is None:
                job["finished"] = time.time()
            if job.get("status") in ("queued", "running", "cancelling"):
                job["status"] = "error"
                job["error"] = job.get("error") or "tailscale login worker stopped"
        log_event(
            "system",
            f"tailscale login {job.get('status')} job={job.get('id')} exit={job.get('exit_code')}",
        )
        _invalidate_components_cache()


def tailscale_login_start(body, sudo_password=None):
    """Start interactive (or authkey) `tailscale up` as a background job."""
    body = body if isinstance(body, dict) else {}
    sudo_password = sudo_password if isinstance(sudo_password, str) and sudo_password else None
    if not _tailscale_bin():
        return 409, {
            "ok": False,
            "error": "ยังไม่ได้ติดตั้ง Tailscale — ติดตั้งก่อนในแท็บ Tailscale หรือรัน ./install.sh --with-tailscale",
            "error_code": "tailscale_not_installed",
        }
    authkey = str(body.get("authkey") or body.get("auth_key") or "").strip()
    if authkey and (
        len(authkey) > 512 or re.search(r"[\s\x00-\x1f\x7f]", authkey)
    ):
        return 400, {
            "ok": False,
            "error": "auth key ไม่ถูกต้อง (ต้องไม่เกิน 512 ตัวอักษรและห้ามมีช่องว่าง)",
            "error_code": "invalid_authkey",
        }
    hostname = str(body.get("hostname") or env("TAILSCALE_HOSTNAME") or "").strip()
    if hostname and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,62}", hostname):
        return 400, {
            "ok": False,
            "error": "ชื่อโฮสต์ต้องเป็น a-z, 0-9, - ยาว 1-63 ตัว และเริ่มด้วยตัวอักษรหรือตัวเลข",
            "error_code": "invalid_hostname",
        }
    ssh = _tailscale_bool(body.get("ssh"), True)
    accept_routes = _tailscale_bool(body.get("accept_routes"), True)
    with _TAILSCALE_JOB_LOCK:
        cur = _TAILSCALE_JOB
        if cur and cur.get("status") in ("queued", "running", "cancelling"):
            return 409, {
                "ok": False,
                "error": "มีการล็อกอิน Tailscale กำลังทำงานอยู่ — รอให้เสร็จหรือยกเลิกก่อน",
                "error_code": "job_active",
                "job": _tailscale_job_public(cur),
            }
    prefs = _tailscale_read_prefs(sudo_password)
    operator = _tailscale_operator_for_dashboard(prefs)
    args = _tailscale_build_up_args(
        prefs,
        hostname=hostname,
        ssh=ssh,
        accept_routes=accept_routes,
        authkey=authkey,
        operator=operator,
    )
    argv, sudo_stdin, code, payload = _tailscale_command_plan(args, sudo_password)
    if code:
        return code, payload
    job = {
        "id": secrets.token_urlsafe(9),
        "status": "queued",
        "mode": "authkey" if authkey else "interactive",
        "started": time.time(),
        "finished": None,
        "exit_code": None,
        "timed_out": False,
        "cancel_requested": False,
        "auth_url": None,
        "hostname": hostname or None,
        "ssh": bool(ssh),
        "accept_routes": bool(accept_routes),
        "error": None,
        "output": deque(maxlen=_TAILSCALE_LOG_LINES),
        "lines": 0,
        "proc": None,
        "pid": None,
    }
    with _TAILSCALE_JOB_LOCK:
        # Re-check active in case of a concurrent start.
        prev = _TAILSCALE_JOB
        if prev and prev.get("status") in ("queued", "running", "cancelling"):
            return 409, {
                "ok": False,
                "error": "มีการล็อกอิน Tailscale กำลังทำงานอยู่ — รอให้เสร็จหรือยกเลิกก่อน",
                "error_code": "job_active",
                "job": _tailscale_job_public(prev),
            }
        globals()["_TAILSCALE_JOB"] = job
        public = _tailscale_job_public(job)
    log_event(
        "system",
        "tailscale login start "
        f"job={job['id']} mode={job['mode']} hostname={job['hostname'] or '-'} "
        f"ssh={int(ssh)} accept_routes={int(accept_routes)}",
    )
    threading.Thread(
        target=_tailscale_login_worker,
        args=(job, argv, sudo_stdin, authkey or None),
        daemon=True,
        name="tailscale-login",
    ).start()
    sudo_stdin = None
    return 202, {"ok": True, "job": public, "status": tailscale_status_payload()}


def _tailscale_cancel_active(wait_seconds: float = 5.0) -> dict | None:
    """Cancel an active login job (used before down/logout). Returns job public."""
    proc = None
    with _TAILSCALE_JOB_LOCK:
        job = _TAILSCALE_JOB
        if not job or job.get("status") not in ("queued", "running", "cancelling"):
            return None
        if job.get("status") != "cancelling":
            job["cancel_requested"] = True
            job["status"] = "cancelling"
        proc = job.get("proc")
    if proc is not None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except Exception:
            pass
        deadline = time.time() + max(0.0, wait_seconds)
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                pass
            try:
                proc.wait(timeout=2)
            except Exception:
                pass
    # Let the worker finalize the cancelled state briefly.
    deadline = time.time() + 1.5
    while time.time() < deadline:
        with _TAILSCALE_JOB_LOCK:
            if job.get("status") not in ("queued", "running", "cancelling"):
                break
        time.sleep(0.05)
    return _tailscale_job_public(job)


def tailscale_cancel_start():
    with _TAILSCALE_JOB_LOCK:
        job = _TAILSCALE_JOB
        if not job:
            return 404, {
                "ok": False,
                "error": "ไม่มีงานล็อกอิน Tailscale",
                "error_code": "job_not_found",
            }
        if job.get("status") not in ("queued", "running", "cancelling"):
            return 409, {
                "ok": False,
                "error": "งานล็อกอิน Tailscale นี้จบแล้ว",
                "error_code": "job_finished",
                "job": _tailscale_job_public(job),
            }
        if job.get("status") != "cancelling":
            job["cancel_requested"] = True
            job["status"] = "cancelling"
        proc = job.get("proc")
    _tailscale_job_log(job, "[cancel] กำลังยกเลิกการล็อกอิน…")
    if proc is not None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except Exception:
            pass
        _tailscale_kill_later(proc, 5.0)
    elif job.get("pid"):
        try:
            os.killpg(int(job["pid"]), signal.SIGTERM)
        except Exception:
            pass
    log_event("system", f"tailscale login cancel job={job.get('id')}")
    return 200, {"ok": True, "cancelled": True, "job": _tailscale_job_public(job)}


def _tailscale_run_sync(args, sudo_password=None, timeout: float = 25.0):
    """Run a short non-interactive tailscale action (down/logout)."""
    sudo_password = sudo_password if isinstance(sudo_password, str) and sudo_password else None
    argv, sudo_stdin, code, payload = _tailscale_command_plan(args, sudo_password)
    if code:
        return code, payload
    kwargs = {
        "capture_output": True,
        "text": True,
        "timeout": timeout,
        "env": {
            "PATH": os.environ.get("PATH") or "/usr/local/bin:/usr/bin:/bin",
            "HOME": HOME,
            "LANG": os.environ.get("LANG") or "C.UTF-8",
            "NO_COLOR": "1",
        },
        "cwd": HOME,
    }
    if sudo_stdin:
        kwargs["input"] = sudo_stdin + "\n"
    else:
        kwargs["stdin"] = subprocess.DEVNULL
    try:
        proc = subprocess.run(argv, **kwargs)
    except subprocess.TimeoutExpired:
        return 504, {
            "ok": False,
            "error": f"tailscale {args[0]} ใช้เวลาเกิน {timeout:.0f} วินาที",
            "error_code": "timeout",
        }
    except Exception as e:
        return 500, {
            "ok": False,
            "error": _tailscale_redact(str(e)[:300], [sudo_stdin] if sudo_stdin else ()),
            "error_code": "command_failed",
        }
    out = _tailscale_redact(
        ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip(),
        [sudo_stdin] if sudo_stdin else (),
    )
    if proc.returncode != 0:
        return 502, {
            "ok": False,
            "error": (out[-500:] or f"tailscale {args[0]} ออกด้วยรหัส {proc.returncode}"),
            "error_code": "command_failed",
            "exit_code": proc.returncode,
            "output": out[-2000:],
        }
    return 200, {"ok": True, "exit_code": 0, "output": out[-2000:]}


def _tailscale_action_start(action: str, body, sudo_password=None):
    body = body if isinstance(body, dict) else {}
    if body.get("confirm") is not True:
        return 400, {
            "ok": False,
            "error": f"ต้องยืนยันก่อนดำเนินการ Tailscale ({action}) (confirm: true)",
            "error_code": "confirm_required",
        }
    cancelled = _tailscale_cancel_active()
    code, res = _tailscale_run_sync([action], sudo_password)
    log_event(
        "system",
        f"tailscale {action} rc={code}"
        + (f" cancelled_login_job={cancelled.get('id')}" if cancelled else ""),
    )
    _invalidate_components_cache()
    payload = tailscale_status_payload()
    payload.update(res)
    payload["ok"] = code == 200
    payload["action"] = action
    if cancelled:
        payload["cancelled_login_job"] = cancelled.get("id")
    return code, payload


def tailscale_down_start(body, sudo_password=None):
    return _tailscale_action_start("down", body, sudo_password=sudo_password)


def tailscale_logout_start(body, sudo_password=None):
    return _tailscale_action_start("logout", body, sudo_password=sudo_password)


def tailscale_status_payload(include_job: bool = True) -> dict:
    """Read-only Tailscale/tailscaled state for the Dashboard tab."""
    binary = _tailscale_bin()
    installed = bool(binary)
    rc_a, out_a = _cmd_out(["systemctl", "is-active", "tailscaled.service"], timeout=3)
    active = out_a.strip() == "active"
    rc_e, out_e = _cmd_out(["systemctl", "is-enabled", "tailscaled.service"], timeout=3)
    enabled = out_e.strip() in ("enabled", "enabled-runtime", "static", "indirect")
    data = None
    status_error = None
    status_rc = 0
    version = None
    if binary:
        data, status_rc, status_error = _tailscale_read_status(binary)
        if isinstance(data, dict):
            version = str(data.get("Version") or "").strip()[:80] or None
        if not version:
            rc_v, out_v = _cmd_out([binary, "version"], timeout=3)
            if rc_v == 0 and out_v:
                first = out_v.splitlines()[0].strip()
                version = (first.split()[0] if first else "")[:80] or None
    backend_state = ""
    auth_url = ""
    ips: list[str] = []
    hostname = ""
    dns_name = ""
    online = False
    tailnet = {}
    peers_total = 0
    peers_online = 0
    health: list[str] = []
    if isinstance(data, dict):
        backend_state = str(data.get("BackendState") or "").strip()[:40]
        auth_url = str(data.get("AuthURL") or "").strip()[:500]
        raw_ips = data.get("TailscaleIPs")
        if isinstance(raw_ips, list):
            ips = [str(x).strip() for x in raw_ips if str(x).strip()][:8]
        self_info = data.get("Self") if isinstance(data.get("Self"), dict) else {}
        hostname = str(self_info.get("HostName") or "").strip()[:128]
        dns_name = str(self_info.get("DNSName") or "").strip().rstrip(".")[:256]
        online = bool(self_info.get("Online"))
        ct = data.get("CurrentTailnet") if isinstance(data.get("CurrentTailnet"), dict) else {}
        tailnet = {
            "name": str(ct.get("Name") or "").strip()[:256],
            "magic_dns_suffix": str(ct.get("MagicDNSSuffix") or "").strip()[:256],
            "magic_dns_enabled": bool(ct.get("MagicDNSEnabled")),
        }
        peers = data.get("Peer") if isinstance(data.get("Peer"), dict) else {}
        peers_total = len(peers)
        for peer in peers.values():
            if isinstance(peer, dict) and peer.get("Online") is True:
                peers_online += 1
        raw_health = data.get("Health")
        if isinstance(raw_health, list):
            health = [str(x)[:300] for x in raw_health if str(x).strip()][:10]
    running = backend_state == "Running"
    needs_login = backend_state in ("NeedsLogin", "NeedsMachineAuth")
    error = None
    if installed and data is None:
        error = status_error or "อ่านสถานะ Tailscale ไม่ได้"
    payload = {
        "ok": True,
        "installed": installed,
        "running": running,
        "version": version,
        "path": binary or None,
        "backend_state": backend_state or None,
        "needs_login": bool(needs_login),
        "auth_url": auth_url or None,
        "online": online,
        "ip": ips[0] if ips else None,
        "ips": ips,
        "hostname": hostname or None,
        "dns_name": dns_name or None,
        "tailnet": tailnet,
        "peers_total": peers_total,
        "peers_online": peers_online,
        "health": health,
        "service_active": bool(active),
        "service_enabled": bool(enabled),
        "error": error,
        "checked_at": time.time(),
    }
    if include_job:
        payload["job"] = _tailscale_job_public()
    return payload


def tailscale_api_status() -> dict:
    """API payload for GET /api/tailscale/status (always includes job)."""
    return tailscale_status_payload(include_job=True)


def _component_tailscale():
    st = tailscale_status_payload(include_job=False)
    return {
        "installed": bool(st.get("installed")),
        "running": bool(st.get("running")),
        "version": st.get("version"),
        "path": st.get("path"),
        "backend_state": st.get("backend_state"),
        "needs_login": bool(st.get("needs_login")),
        "ip": st.get("ip"),
        "hostname": st.get("hostname"),
        "dns_name": st.get("dns_name"),
        "tailnet": st.get("tailnet"),
        "service_active": bool(st.get("service_active")),
        "service_enabled": bool(st.get("service_enabled")),
        "error": st.get("error"),
    }


CLOUDFLARE_CONFIG_FILE = str(
    env("CLOUDFLARE_CONFIG_FILE", "/etc/cloudflared/config.yml")
)
CLOUDFLARE_TOKEN_FILE = str(env("CLOUDFLARE_TOKEN_FILE", "/etc/cloudflared/token"))


def _cloudflared_bin() -> str:
    for cand in (
        str(env("CLOUDFLARED_BIN") or "").strip(),
        "/usr/bin/cloudflared",
        "/usr/local/bin/cloudflared",
    ):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return shutil.which("cloudflared") or ""


def _component_cloudflare():
    binary = _cloudflared_bin()
    installed = bool(binary)
    version = None
    if binary:
        rc_v, out_v = _cmd_out([binary, "--version"], timeout=4)
        if rc_v == 0 and out_v:
            first = out_v.splitlines()[0].strip()
            m = re.search(r"(\d+(?:\.\d+){1,3})", first)
            version = (m.group(1) if m else first[:80]) or None
    active = False
    enabled = False
    if installed:
        rc_a, out_a = _cmd_out(["systemctl", "is-active", "cloudflared.service"], timeout=3)
        active = out_a.strip() == "active"
        rc_e, out_e = _cmd_out(["systemctl", "is-enabled", "cloudflared.service"], timeout=3)
        enabled = out_e.strip() in ("enabled", "enabled-runtime", "static", "indirect")
    token_configured = False
    try:
        token_configured = (
            os.path.isfile(CLOUDFLARE_TOKEN_FILE)
            and os.path.getsize(CLOUDFLARE_TOKEN_FILE) > 0
        )
    except OSError:
        token_configured = False
    return {
        "installed": installed,
        "running": bool(active),
        "version": version,
        "path": binary or None,
        "service_active": bool(active),
        "service_enabled": bool(enabled),
        "config_exists": os.path.isfile(CLOUDFLARE_CONFIG_FILE),
        "token_configured": bool(token_configured),
        "error": None,
    }


def _redact_cloudflare_token(text: str, token: str) -> str:
    """Keep the tunnel token out of API responses, logs and job output."""
    out = str(text or "")
    if token:
        out = out.replace(token, "***")
    return out


def cloudflare_token_update(body):
    """Validate + save the Cloudflare Tunnel token via the root helper.

    The token travels through a 0600 temp file (never argv/env), then the
    helper writes /etc/cloudflared/token (0600), creates cloudflared.service
    if missing and restarts the service. Returns (http_status, payload).
    """
    if not isinstance(body, dict):
        return 400, {"ok": False, "error": "invalid JSON body"}
    token = body.get("token")
    if not isinstance(token, str):
        return 400, {"ok": False, "error": "token must be a string"}
    token = token.strip()
    if len(token) < 16:
        return 400, {
            "ok": False,
            "error": "Cloudflare tunnel token สั้นเกินไปหรือว่าง",
        }
    if len(token) > 4096:
        return 400, {"ok": False, "error": "Cloudflare tunnel token ยาวเกินไป"}
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in token):
        return 400, {
            "ok": False,
            "error": "Cloudflare tunnel token ต้องไม่มีช่องว่างหรืออักขระควบคุม",
        }
    helper = os.path.join(INSTALL_ROOT, "scripts", "set-cloudflare-token.sh")
    if not os.path.isfile(helper):
        return 500, {"ok": False, "error": f"ไม่พบสคริปต์: {helper}"}

    token_path = ""
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        fd, token_path = tempfile.mkstemp(prefix=".cloudflare-token-", dir=STATE_DIR)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(token + "\n")

        base_argv = ["bash", helper, token_path, CLOUDFLARE_TOKEN_FILE]
        sudo_stdin = None
        if os.geteuid() == 0:
            argv = base_argv
        else:
            sudo_password = (
                body.get("sudo_password")
                if isinstance(body.get("sudo_password"), str)
                and body.get("sudo_password")
                else None
            )
            sudo_rc, _sudo_out = _cmd_out(["sudo", "-n", "true"], timeout=3)
            if sudo_rc == 0:
                argv = ["sudo", "-n"] + base_argv
            elif sudo_password:
                argv = ["sudo", "-S", "-p", ""] + base_argv
                sudo_stdin = sudo_password
                sudo_password = None
            else:
                return 403, {
                    "ok": False,
                    "error": (
                        "ต้องสิทธิ์ root สำหรับบันทึก Cloudflare tunnel token — "
                        "กรุณากรอกรหัส sudo"
                    ),
                    "needs_sudo_password": True,
                }

        kwargs = {"capture_output": True, "text": True, "timeout": 45}
        if sudo_stdin is not None:
            kwargs["input"] = sudo_stdin + "\n"
        else:
            kwargs["stdin"] = subprocess.DEVNULL
        try:
            proc = subprocess.run(argv, **kwargs)
        except subprocess.TimeoutExpired:
            log_event("system", "Cloudflare tunnel token update timed out", "ERROR")
            return 500, {
                "ok": False,
                "error": "บันทึก Cloudflare tunnel token ไม่สำเร็จ: หมดเวลารอ",
            }
        except Exception as e:
            log_event("system", "Cloudflare tunnel token update failed", "ERROR")
            return 500, {
                "ok": False,
                "error": _redact_cloudflare_token(
                    f"บันทึก Cloudflare tunnel token ไม่สำเร็จ: {e}", token
                )[:300],
            }
        raw = ((proc.stdout or "") + (proc.stderr or "")).strip()
        out = _redact_cloudflare_token(raw, token)[-2000:]
        try:
            info = (
                components_status(refresh=True)["components"].get("cloudflare") or {}
            )
        except Exception:
            info = {}
        if proc.returncode != 0:
            log_event(
                "system",
                f"Cloudflare tunnel token update failed rc={proc.returncode}",
                "WARNING",
            )
            return 500, {
                "ok": False,
                "error": "บันทึก Cloudflare tunnel token แล้วแต่เริ่ม cloudflared.service ไม่สำเร็จ"
                if "token saved" in raw
                else "บันทึก Cloudflare tunnel token ไม่สำเร็จ",
                "output": out,
                "component": info,
            }
        log_event("system", "Cloudflare tunnel token updated")
        return 200, {
            "ok": True,
            "message": "บันทึก Cloudflare tunnel token แล้ว",
            "output": out,
            "component": info,
        }
    finally:
        if token_path:
            try:
                os.unlink(token_path)
            except OSError:
                pass


def system_settings():
    def run(args, timeout=10):
        try:
            p = subprocess.run(
                args, capture_output=True, text=True, timeout=timeout,
                env={**os.environ, "HOME": HOME}, stdin=subprocess.DEVNULL,
            )
            return (p.stdout or "").strip()
        except Exception as e:
            return f"error: {e}"

    services = {}
    sys_llama_active = run(["/usr/bin/systemctl", "is-active", "llama-swap.service"])
    sys_llama_enabled = run(["/usr/bin/systemctl", "is-enabled", "llama-swap.service"])
    user_llama_active = run(["systemctl", "--user", "is-active", "llama-swap-user.service"])
    user_llama_enabled = run(["systemctl", "--user", "is-enabled", "llama-swap-user.service"])
    services["llama-swap"] = {
        "active": sys_llama_active == "active" or user_llama_active == "active",
        "enabled": sys_llama_enabled == "enabled" or user_llama_enabled == "enabled",
        "scope": "system" if sys_llama_active == "active" else (
            "user-fallback" if user_llama_active == "active" else "system"
        ),
        "system_active": sys_llama_active == "active",
        "user_fallback_active": user_llama_active == "active",
    }
    for name in (
        "arch-ai-dashboard",
        "comfyui",
        "ollama-docker-bridge",
        "rgb-off",
    ):
        services[name] = {
            "active": run(["systemctl", "--user", "is-active", name]) == "active",
            "enabled": run(["systemctl", "--user", "is-enabled", name]) == "enabled",
            "scope": "user",
        }
    host = f"127.0.0.1:{PORT}"
    return {
        "ok": True,
        "boot_target": run(["/usr/bin/systemctl", "get-default"]),
        "user": HOME,
        "services": services,
        "paths": {
            "models": MODELS_ROOT,
            "state": STATE_DIR,
            "llama_swap_config": llama_swap_config_path(),
            "llama_swap_registry": llama_swap_registry_path(),
            "llama_swap_runtime": LLAMA_SWAP_RUNTIME,
            "llama_swap_sync": (
                LLAMA_SWAP_SYNC_ROOT
                if os.path.isfile(LLAMA_SWAP_SYNC_ROOT)
                else os.path.join(LLAMA_SWAP_BASE, "llama-swap-sync.sh")
            ),
            "comfy_checkpoints": COMFY_CHECKPOINTS,
        },
        "llama_swap_url": LLAMA_SWAP,
        "llama_swap": llama_swap_info(),
        "api_base": gateway_base_url(host) + "/v1",
        "comfyui_url": COMFY,
        "dashboard_port": PORT,
    }


def disk_info():
    d = shutil.disk_usage("/")
    return {
        "total": d.total,
        "used": d.used,
        "free": d.free,
        "percent": round(d.used / d.total * 100, 1) if d.total else 0,
    }


# --------------------------------------------------------------------------
# disk overview + safe cache/temp clearing
# --------------------------------------------------------------------------
CACHE_STALE_MINUTES = max(0, env_int("DASHBOARD_CACHE_STALE_MINUTES", 60))
DISK_WALK_MAX_ENTRIES = max(1000, env_int("DASHBOARD_DISK_WALK_MAX_ENTRIES", 50000))


def _path_size(path: str, max_entries: int = DISK_WALK_MAX_ENTRIES) -> tuple[int, int]:
    """Return (bytes, files) without following symlinks (bounded walk)."""
    try:
        st = os.lstat(path)
    except OSError:
        return 0, 0
    if os.path.islink(path):
        return 0, 0
    if os.path.isfile(path):
        return int(st.st_size), 1
    if not os.path.isdir(path):
        return 0, 0
    total = 0
    count = 0
    entries = 0
    for root, dirs, files in os.walk(
        path, followlinks=False, onerror=lambda e: None
    ):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for fname in files:
            full = os.path.join(root, fname)
            try:
                if os.path.islink(full):
                    continue
                sz = os.lstat(full).st_size
            except OSError:
                continue
            total += int(sz)
            count += 1
            entries += 1
            if entries >= max_entries:
                return total, count
    return total, count


def _pycache_roots() -> list[str]:
    roots = []
    seen = set()
    for path in (REPO_DIR, DASHBOARD_DIR):
        try:
            real = os.path.realpath(path)
        except Exception:
            continue
        if real and real not in seen and os.path.isdir(real):
            seen.add(real)
            roots.append(real)
    return roots


def _cache_part_roots() -> list[str]:
    roots = []
    seen = set()

    def add(path):
        if not path:
            return
        try:
            real = os.path.realpath(path)
        except Exception:
            return
        if real and real not in seen:
            seen.add(real)
            roots.append(real)

    add(MODELS_ROOT)
    for kind in COMPONENT_KINDS:
        add(_comp_primary(kind))
    add(COMFY_INPUT_DIR)
    add(IMAGE_DIR)
    return roots


def _active_download_parts() -> set[str]:
    out = set()
    try:
        with _hf_jobs_lock:
            jobs = [dict(j) for j in _hf_jobs.values() if isinstance(j, dict)]
    except Exception:
        jobs = []
    for j in jobs:
        if j.get("status") not in ("queued", "downloading", "retrying", "paused"):
            continue
        try:
            _dest_dir, final_path, _root = _job_dest(
                j.get("kind") or "model",
                j.get("repo") or "",
                j.get("file") or "",
            )
            out.add(os.path.realpath(final_path + ".part"))
        except Exception:
            pass
    return out


def collect_cache_candidates() -> dict:
    """Find only safe cache/temp targets: __pycache__, stale .part, old state .tmp."""
    now = time.time()
    age_limit = max(0, int(CACHE_STALE_MINUTES)) * 60
    pycache = []
    parts = []
    state_tmp = []
    seen = set()
    active_parts = _active_download_parts()

    for root in _pycache_roots():
        base = os.path.realpath(root)
        try:
            for cur, dirs, _files in os.walk(
                base, topdown=True, followlinks=False, onerror=lambda e: None
            ):
                if "__pycache__" in dirs:
                    cand_raw = os.path.join(cur, "__pycache__")
                    dirs.remove("__pycache__")
                    if os.path.islink(cand_raw) or not os.path.isdir(cand_raw):
                        pass
                    else:
                        real = os.path.realpath(cand_raw)
                        if (
                            real.startswith(base + os.sep)
                            and os.path.basename(real) == "__pycache__"
                            and real not in seen
                        ):
                            seen.add(real)
                            size, cnt = _path_size(real)
                            pycache.append(
                                {"path": real, "bytes": size, "files": cnt, "root": base}
                            )
                dirs[:] = [
                    d for d in dirs if not os.path.islink(os.path.join(cur, d))
                ]
        except Exception:
            continue

    for base in _cache_part_roots():
        if not os.path.isdir(base):
            continue
        try:
            for cur, dirs, files in os.walk(
                base, topdown=True, followlinks=False, onerror=lambda e: None
            ):
                dirs[:] = [
                    d for d in dirs if not os.path.islink(os.path.join(cur, d))
                ]
                for fname in files:
                    if not fname.endswith(".part"):
                        continue
                    full = os.path.join(cur, fname)
                    if os.path.islink(full) or not os.path.isfile(full):
                        continue
                    try:
                        st = os.lstat(full)
                    except OSError:
                        continue
                    if age_limit and (now - st.st_mtime) < age_limit:
                        continue
                    real = os.path.realpath(full)
                    if (
                        not real.startswith(base + os.sep)
                        or real in active_parts
                        or real in seen
                    ):
                        continue
                    seen.add(real)
                    parts.append({"path": real, "bytes": int(st.st_size)})
        except Exception:
            continue

    try:
        state_base = os.path.realpath(STATE_DIR)
        for fname in os.listdir(state_base):
            if not (fname.endswith(".tmp") or ".tmp." in fname):
                continue
            full = os.path.join(state_base, fname)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            try:
                st = os.lstat(full)
            except OSError:
                continue
            if age_limit and (now - st.st_mtime) < age_limit:
                continue
            real = os.path.realpath(full)
            if (
                os.path.dirname(real) != state_base
                or not real.startswith(state_base + os.sep)
                or real in seen
            ):
                continue
            seen.add(real)
            state_tmp.append({"path": real, "bytes": int(st.st_size)})
    except Exception:
        pass

    cache_bytes = sum(p["bytes"] for p in pycache)
    cache_files = sum(p["files"] for p in pycache)
    temp_bytes = sum(p["bytes"] for p in parts) + sum(
        p["bytes"] for p in state_tmp
    )
    return {
        "pycache": pycache,
        "parts": parts,
        "state_tmp": state_tmp,
        "cache_bytes": cache_bytes,
        "cache_files": cache_files,
        "temp_bytes": temp_bytes,
        "temp_files": len(parts) + len(state_tmp),
        "active_parts": len(active_parts),
    }


def disk_overview():
    disk = disk_info()
    state_bytes, state_files = _path_size(STATE_DIR)
    images_bytes, images_files = _path_size(IMAGE_DIR)
    cfg_bytes, cfg_files = _path_size(MODEL_CONFIG_DIR)
    models_bytes, models_files = _path_size(MODELS_ROOT)
    comfy_bytes, comfy_files = _path_size(COMFY_CHECKPOINTS)
    cands = collect_cache_candidates()
    return {
        "ok": True,
        "disk": disk,
        "breakdown": {
            "state_bytes": state_bytes,
            "state_files": state_files,
            "images_bytes": images_bytes,
            "images_files": images_files,
            "model_configs_bytes": cfg_bytes,
            "model_configs_files": cfg_files,
            "models_bytes": models_bytes,
            "models_files": models_files,
            "comfy_checkpoints_bytes": comfy_bytes,
            "comfy_checkpoints_files": comfy_files,
            "cache_bytes": cands["cache_bytes"],
            "cache_files": cands["cache_files"],
            "temp_bytes": cands["temp_bytes"],
            "temp_files": cands["temp_files"],
        },
        "cache": {
            "pycache_dirs": len(cands["pycache"]),
            "files": cands["cache_files"],
            "bytes": cands["cache_bytes"],
        },
        "temp": {
            "stale_parts": len(cands["parts"]),
            "state_tmp_files": len(cands["state_tmp"]),
            "files": cands["temp_files"],
            "bytes": cands["temp_bytes"],
            "active_download_parts": cands["active_parts"],
        },
        "stale_minutes": CACHE_STALE_MINUTES,
    }


def _delete_pycache_dir(real_dir: str) -> tuple[int, int]:
    freed = 0
    removed = 0
    for cur, dirs, files in os.walk(
        real_dir, topdown=False, followlinks=False, onerror=lambda e: None
    ):
        for fname in files:
            full = os.path.join(cur, fname)
            if os.path.islink(full):
                try:
                    os.unlink(full)
                except OSError:
                    pass
                continue
            try:
                real = os.path.realpath(full)
                if not real.startswith(real_dir + os.sep):
                    continue
                if not os.path.isfile(full):
                    continue
                st = os.lstat(full)
                os.remove(full)
                freed += int(st.st_size)
                removed += 1
            except OSError:
                pass
        for dname in dirs:
            dpath = os.path.join(cur, dname)
            if os.path.islink(dpath):
                try:
                    os.unlink(dpath)
                except OSError:
                    pass
                continue
            try:
                if os.path.realpath(dpath).startswith(real_dir + os.sep):
                    os.rmdir(dpath)
            except OSError:
                pass
    try:
        os.rmdir(real_dir)
    except OSError:
        pass
    return freed, removed


def clear_cache_temp():
    """Remove only allowlisted cache/temp files; never models, images or state."""
    cands = collect_cache_candidates()
    now = time.time()
    age_limit = max(0, int(CACHE_STALE_MINUTES)) * 60
    active_parts = _active_download_parts()
    freed = 0
    removed_files = 0
    removed_dirs = 0

    for item in cands["pycache"]:
        path = item["path"]
        base = item["root"]
        try:
            real = os.path.realpath(path)
            if (
                os.path.islink(path)
                or not os.path.isdir(real)
                or os.path.basename(real) != "__pycache__"
                or not real.startswith(base + os.sep)
            ):
                continue
            f, n = _delete_pycache_dir(real)
            freed += f
            removed_files += n
            if not os.path.exists(real):
                removed_dirs += 1
        except Exception:
            continue

    part_roots = _cache_part_roots()
    for item in cands["parts"]:
        path = item["path"]
        if not path.endswith(".part") or os.path.islink(path):
            continue
        try:
            real = os.path.realpath(path)
            if not os.path.isfile(real):
                continue
            if not any(real.startswith(r + os.sep) for r in part_roots):
                continue
            if real in active_parts:
                continue
            st = os.lstat(real)
            if age_limit and (now - st.st_mtime) < age_limit:
                continue
            os.remove(real)
            freed += int(st.st_size)
            removed_files += 1
        except OSError:
            pass

    state_base = os.path.realpath(STATE_DIR)
    for item in cands["state_tmp"]:
        path = item["path"]
        if os.path.islink(path):
            continue
        try:
            real = os.path.realpath(path)
            if os.path.dirname(real) != state_base or not os.path.isfile(real):
                continue
            fname = os.path.basename(real)
            if not (fname.endswith(".tmp") or ".tmp." in fname):
                continue
            st = os.lstat(real)
            if age_limit and (now - st.st_mtime) < age_limit:
                continue
            os.remove(real)
            freed += int(st.st_size)
            removed_files += 1
        except OSError:
            pass

    return {
        "ok": True,
        "freed_bytes": freed,
        "removed_files": removed_files,
        "removed_dirs": removed_dirs,
        "active_download_parts_skipped": len(active_parts),
    }


def mem_info():
    """Accurate RAM from /proc/meminfo (same numbers as `free -b`).

    Extra bytes/GiB fields are additive so older UI code keeps working.
    """
    snap = core.meminfo_snapshot()
    if not snap.get("total"):
        return {}
    total = snap["total"]
    avail = snap["available"]
    swap_total = snap["swap_total"]
    swap_free = snap["swap_free"]
    return {
        **snap,
        "total_gib": round(total / (1024 ** 3), 2),
        "used_gib": round(max(0, total - avail) / (1024 ** 3), 2),
        "available_gib": round(avail / (1024 ** 3), 2),
        "free_gib": round(snap["free"] / (1024 ** 3), 2),
        "swap_total_gib": round(swap_total / (1024 ** 3), 2),
        "swap_used_gib": round(snap["swap_used"] / (1024 ** 3), 2),
        "swap_free_gib": round(swap_free / (1024 ** 3), 2),
    }


def cpu_info():
    global _last_cpu
    percent = 0.0
    try:
        with open("/proc/stat", "r", encoding="utf-8") as f:
            parts = [int(x) for x in f.readline().split()[1:]]
        idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
        total = sum(parts)
        with _lock:
            if _last_cpu is not None:
                dt = total - _last_cpu[0]
                di = idle - _last_cpu[1]
                if dt > 0:
                    percent = max(0.0, min(100.0, 100.0 * (1.0 - di / dt)))
            _last_cpu = (total, idle)
    except Exception:
        pass
    try:
        load = list(os.getloadavg())
    except Exception:
        load = [0.0, 0.0, 0.0]
    return {
        "percent": round(percent, 1),
        "load": [round(x, 2) for x in load],
        "cores": os.cpu_count() or 0,
    }


GPU_SYSFS_DRM_ROOT = "/sys/class/drm"
_GPU_VENDOR_LABELS = {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel"}
_GPU_VENDOR_BY_PCI = {"0x1002": "amd", "0x8086": "intel", "0x10de": "nvidia"}
_GPU_CARD_RE = re.compile(r"^card(\d+)$")


def _gpu_num(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            out = float(value)
        except Exception:
            return None
        return out if math.isfinite(out) else None
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        out = float(match.group(0))
    except Exception:
        return None
    return out if math.isfinite(out) else None


def _gpu_read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read().strip()
    except OSError:
        return ""


def _gpu_uevent(dev):
    data = {}
    for line in _gpu_read_text(Path(dev) / "uevent").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            key = key.strip()
            if key:
                data[key] = value.strip()
    return data


def _gpu_sysfs_vendor(dev, uevent=None):
    raw = _gpu_read_text(Path(dev) / "vendor").strip().lower()
    if not raw:
        uevent = uevent if uevent is not None else _gpu_uevent(dev)
        pci_id = str(uevent.get("PCI_ID") or "").strip().lower()
        if ":" in pci_id:
            raw = "0x" + pci_id.split(":", 1)[0]
    if raw and not raw.startswith("0x"):
        raw = "0x" + raw
    return _GPU_VENDOR_BY_PCI.get(raw)


def _gpu_display_name(vendor, raw):
    label = _GPU_VENDOR_LABELS.get(vendor, "GPU")
    name = " ".join(str(raw or "").split())
    if not name:
        name = f"{label} GPU"
    if not re.match(
        r"^(?:nvidia|amd|ati|advanced micro devices|radeon|intel)\b", name, re.I
    ):
        name = f"{label} {name}"
    return name[:160]


def _gpu_make_entry(
    vendor,
    name,
    *,
    index=0,
    source="",
    util=None,
    mem_used=None,
    mem_total=None,
    mem_free=None,
    temp=None,
    power=None,
    power_limit=None,
    fan=None,
):
    vendor = str(vendor or "").strip().lower()
    if vendor not in _GPU_VENDOR_LABELS:
        return None
    try:
        index = int(_gpu_num(index) or 0)
    except Exception:
        index = 0
    mem_used = _gpu_num(mem_used)
    mem_total = _gpu_num(mem_total)
    mem_free = _gpu_num(mem_free)
    if mem_total is not None and mem_total <= 0:
        mem_total = None
    if mem_used is not None and mem_used < 0:
        mem_used = None
    if mem_free is not None and mem_free < 0:
        mem_free = None
    if mem_free is None and mem_used is not None and mem_total is not None:
        mem_free = max(0.0, mem_total - mem_used)
    if mem_used is not None:
        mem_used = round(mem_used, 2)
    if mem_total is not None:
        mem_total = round(mem_total, 2)
    if mem_free is not None:
        mem_free = round(mem_free, 2)
    util = _gpu_num(util)
    temp = _gpu_num(temp)
    power = _gpu_num(power)
    power_limit = _gpu_num(power_limit)
    fan = _gpu_num(fan)
    return {
        "index": index,
        "vendor": vendor,
        "name": _gpu_display_name(vendor, name),
        "source": str(source or ""),
        "util": round(util, 1) if util is not None else None,
        "mem_used": mem_used,
        "mem_total": mem_total,
        "mem_free": mem_free,
        "mem_used_gib": round(mem_used / 1024, 2) if mem_used is not None else None,
        "mem_total_gib": round(mem_total / 1024, 2) if mem_total is not None else None,
        "mem_free_gib": round(mem_free / 1024, 2) if mem_free is not None else None,
        "temp": round(temp, 1) if temp is not None else None,
        "power": round(power, 1) if power is not None else None,
        "power_limit": round(power_limit, 1) if power_limit is not None else None,
        "fan": round(fan, 1) if fan is not None else None,
    }


def _gpu_nvidia_info():
    fields = [
        "index",
        "name",
        "utilization.gpu",
        "memory.used",
        "memory.total",
        "memory.free",
        "temperature.gpu",
        "power.draw",
        "power.limit",
        "fan.speed",
    ]
    cmd = [
        "nvidia-smi",
        "--query-gpu=" + ",".join(fields),
        "--format=csv,noheader,nounits",
    ]
    try:
        out = subprocess.check_output(
            cmd, text=True, timeout=3, stderr=subprocess.DEVNULL
        )
    except Exception:
        return []
    gpus = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < len(fields):
            continue
        entry = _gpu_make_entry(
            "nvidia",
            parts[1] or "NVIDIA GPU",
            index=parts[0],
            source="nvidia-smi",
            util=parts[2],
            mem_used=parts[3],
            mem_total=parts[4],
            mem_free=parts[5],
            temp=parts[6],
            power=parts[7],
            power_limit=parts[8],
            fan=parts[9],
        )
        if entry is not None:
            gpus.append(entry)
    return gpus


def _gpu_pci_name(dev, vendor, uevent=None):
    uevent = uevent if uevent is not None else _gpu_uevent(dev)
    slot = str(uevent.get("PCI_SLOT_NAME") or "").strip()
    raw = ""
    lspci = shutil.which("lspci")
    if slot and lspci:
        try:
            proc = subprocess.run(
                [lspci, "-s", slot, "-mm"],
                capture_output=True,
                text=True,
                timeout=2.0,
                stdin=subprocess.DEVNULL,
                check=False,
            )
            lines = str(getattr(proc, "stdout", "") or "").strip().splitlines()
            if getattr(proc, "returncode", 0) == 0 and lines:
                parts = shlex.split(lines[0])
                if len(parts) >= 4 and parts[3].strip():
                    raw = parts[3].strip()
                elif len(parts) >= 3 and parts[2].strip():
                    raw = parts[2].strip()
                elif len(parts) >= 2 and parts[1].strip():
                    raw = parts[1].strip()
        except Exception:
            raw = ""
    if not raw:
        label = _GPU_VENDOR_LABELS.get(vendor, "GPU")
        pci_id = str(uevent.get("PCI_ID") or "").strip()
        raw = f"{label} GPU" + (f" ({pci_id})" if pci_id else "")
    return _gpu_display_name(vendor, raw)


def _gpu_hwmon_paths(dev, patterns):
    paths = []
    seen = set()
    base = Path(dev) / "hwmon"
    try:
        hwmons = sorted(p for p in base.glob("hwmon*") if p.is_dir())
    except OSError:
        return paths
    for hw in hwmons:
        for pattern in patterns:
            try:
                matches = sorted(hw.glob(pattern))
            except OSError:
                continue
            for path in matches:
                key = str(path)
                if key in seen:
                    continue
                try:
                    if path.is_file():
                        seen.add(key)
                        paths.append(path)
                except OSError:
                    continue
    return paths


def _gpu_sysfs_temp(dev):
    for path in _gpu_hwmon_paths(dev, ("temp1_input", "temp2_input", "temp*_input")):
        value = _gpu_num(_gpu_read_text(path))
        if value is None or value <= 0:
            continue
        if value >= 1000:
            value /= 1000.0
        return round(value, 1)
    return None


def _gpu_sysfs_power(dev, limit=False):
    patterns = (
        ("power1_cap", "power1_limit", "power1_max")
        if limit
        else ("power1_average", "power1_input", "power1_avg")
    )
    for path in _gpu_hwmon_paths(dev, patterns):
        value = _gpu_num(_gpu_read_text(path))
        if value is None or value <= 0:
            continue
        if value >= 1000:
            value /= 1000000.0
        return round(value, 1)
    return None


def _gpu_sysfs_vram_mib(dev):
    def read_mib(name):
        value = _gpu_num(_gpu_read_text(Path(dev) / name))
        if value is None or value < 0:
            return None
        return value / (1024.0 * 1024.0)

    total = read_mib("mem_info_vram_total")
    used = read_mib("mem_info_vram_used")
    if total is not None and total <= 0:
        total = None
    return used, total


def _gpu_sysfs_entry(card_dir, card_index):
    dev = Path(card_dir) / "device"
    uevent = _gpu_uevent(dev)
    vendor = _gpu_sysfs_vendor(dev, uevent)
    if vendor not in ("amd", "intel"):
        return None
    util = _gpu_num(_gpu_read_text(dev / "gpu_busy_percent"))
    if util is not None:
        util = max(0.0, min(100.0, util))
    mem_used, mem_total = _gpu_sysfs_vram_mib(dev)
    return _gpu_make_entry(
        vendor,
        _gpu_pci_name(dev, vendor, uevent),
        index=card_index,
        source="sysfs",
        util=util,
        mem_used=mem_used,
        mem_total=mem_total,
        temp=_gpu_sysfs_temp(dev),
        power=_gpu_sysfs_power(dev),
        power_limit=_gpu_sysfs_power(dev, limit=True),
    )


def _gpu_sysfs_gpus(vendor_filter=None):
    root = Path(str(GPU_SYSFS_DRM_ROOT))
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    gpus = []
    for card_dir in entries:
        match = _GPU_CARD_RE.match(card_dir.name)
        if not match:
            continue
        try:
            if not (card_dir / "device").is_dir():
                continue
        except OSError:
            continue
        entry = _gpu_sysfs_entry(card_dir, int(match.group(1)))
        if entry is None:
            continue
        if vendor_filter and entry.get("vendor") != vendor_filter:
            continue
        gpus.append(entry)
    gpus.sort(key=lambda g: int(g.get("index") or 0))
    return gpus


def _gpu_json_from_text(text):
    raw = str(text or "").strip()
    if not raw:
        return None
    candidates = [raw]
    for start, end in (("{", "}"), ("[", "]")):
        first = raw.find(start)
        last = raw.rfind(end)
        if first >= 0 and last > first:
            candidates.append(raw[first:last + 1])
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except Exception:
            continue
    return None


def _gpu_run_json(args):
    try:
        proc = subprocess.run(
            [str(a) for a in args],
            capture_output=True,
            text=True,
            timeout=2.5,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except Exception:
        return None
    return _gpu_json_from_text(getattr(proc, "stdout", "") or "")


def _gpu_norm_key(key):
    return re.sub(r"[^a-z0-9%]+", " ", str(key or "").lower()).strip()


def _gpu_flat_items(obj, prefix=""):
    items = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            clean = _gpu_norm_key(key)
            full = (prefix + " " + clean).strip()
            if isinstance(value, dict):
                items.extend(_gpu_flat_items(value, full))
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, dict):
                        items.extend(_gpu_flat_items(item, full))
                    elif not isinstance(item, (list, dict)):
                        items.append((full, item))
            else:
                items.append((full, value))
    elif isinstance(obj, list):
        for item in obj:
            items.extend(_gpu_flat_items(item, prefix))
    return items


def _gpu_tool_records(data):
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if not isinstance(data, dict):
        return []
    norm = {_gpu_norm_key(k): (k, v) for k, v in data.items()}
    for key in ("gpu data", "gpus", "cards", "devices", "devices data"):
        if key not in norm:
            continue
        value = norm[key][1]
        if isinstance(value, list):
            records = [item for item in value if isinstance(item, dict)]
            if records:
                return records
        elif isinstance(value, dict):
            records = _gpu_tool_records(value)
            if records:
                return records
    if "data" in norm and isinstance(norm["data"][1], (dict, list)):
        records = _gpu_tool_records(norm["data"][1])
        if records:
            return records
    mapped = []
    for raw_key, value in data.items():
        nk = _gpu_norm_key(raw_key)
        match = re.fullmatch(r"(?:card|gpu|device)\s*(\d+)", nk)
        if match and isinstance(value, dict):
            mapped.append((int(match.group(1)), value))
    if mapped:
        return [value for _, value in sorted(mapped, key=lambda x: x[0])]
    keys = set(norm)
    if any(
        any(token in key for token in ("vram", "card series", "market name", "gpu use", "temperature", "power"))
        for key in keys
    ):
        return [data]
    return []


def _gpu_tool_mib(value, key):
    num = _gpu_num(value)
    if num is None or num < 0:
        return None
    key = _gpu_norm_key(key)
    if "byte" in key or re.search(r"(?:^| )b(?:$| )", key):
        return num / (1024.0 * 1024.0)
    if "gib" in key or re.search(r"(?:^| )gb(?:$| )", key):
        return num * 1024.0
    if "kib" in key or re.search(r"(?:^| )kb(?:$| )", key):
        return num / 1024.0
    if "mib" in key or re.search(r"(?:^| )mb(?:$| )", key):
        return num
    if num >= 1024 * 1024:
        return num / (1024.0 * 1024.0)
    return num


def _gpu_tool_card_entry(obj, vendor, source, fallback_index):
    if not isinstance(obj, dict):
        return None
    items = _gpu_flat_items(obj)

    def pick_pair(pred, prefer=()):
        for wanted in prefer:
            for key, value in items:
                if wanted in key and pred(key):
                    num = _gpu_num(value)
                    if num is not None:
                        return num, key
        for key, value in items:
            if pred(key):
                num = _gpu_num(value)
                if num is not None:
                    return num, key
        return None, None

    def pick_num(pred, prefer=()):
        return pick_pair(pred, prefer)[0]

    name = ""
    for wanted in (
        "market name",
        "card series",
        "card model",
        "product name",
        "device name",
        "gpu name",
        "name",
    ):
        for key, value in items:
            if wanted not in key:
                continue
            if any(bad in key for bad in ("driver", "vbios", "vendor", "subsystem", "firmware", "codename")):
                continue
            if isinstance(value, str) and value.strip():
                name = value.strip()
                break
        if name:
            break

    mem_total_pair = pick_pair(
        lambda k: ("total" in k or "size" in k)
        and ("mem" in k or "vram" in k)
        and not any(bad in k for bad in ("used", "free", "cache", "available", "percent", "usage", "%")),
        prefer=("vram total", "memory total", "vram size", "mem total"),
    )
    mem_used_pair = pick_pair(
        lambda k: ("mem" in k or "vram" in k)
        and ("used" in k or ("usage" in k and "%" not in k and "percent" not in k))
        and not any(bad in k for bad in ("free", "available", "cache percent")),
        prefer=("vram total used", "vram used", "memory used", "vram usage"),
    )
    util = pick_num(
        lambda k: "gpu" in k
        and any(good in k for good in ("use", "util", "busy"))
        and not any(bad in k for bad in ("mem", "vram", "clock", "power", "temp", "fan")),
        prefer=("gpu use", "gpu utilization", "gpu busy"),
    )
    if util is None:
        util = pick_num(
            lambda k: "gfx" in k and any(good in k for good in ("activity", "usage")),
            prefer=("gfx activity", "gfx usage"),
        )
    temp = pick_num(
        lambda k: "temp" in k and not any(bad in k for bad in ("limit", "crit", "max", "min", "shutdown", "throttle")),
        prefer=("edge", "hotspot", "junction", "gpu", "temperature", "temp"),
    )
    power = pick_num(
        lambda k: "power" in k and not any(bad in k for bad in ("limit", "cap", "max", "min", "default", "state")),
        prefer=("average", "socket", "package", "gfx", "draw", "power"),
    )
    power_limit = pick_num(
        lambda k: "power" in k and any(good in k for good in ("limit", "cap", "max")),
        prefer=("limit", "cap", "max"),
    )
    fan = pick_num(
        lambda k: "fan" in k and not any(bad in k for bad in ("control", "mode")),
        prefer=("speed", "rpm", "percent", "pwm"),
    )
    mem_total = _gpu_tool_mib(*mem_total_pair) if mem_total_pair[0] is not None else None
    mem_used = _gpu_tool_mib(*mem_used_pair) if mem_used_pair[0] is not None else None
    if not name and all(v is None for v in (mem_total, mem_used, util, temp, power, power_limit, fan)):
        return None

    index = fallback_index
    found_index = False
    for key in ("gpu", "gpu id", "gpu index", "index", "card index", "device id"):
        if found_index:
            break
        for raw_key, value in obj.items():
            if _gpu_norm_key(raw_key) == key:
                num = _gpu_num(value)
                if num is not None and num >= 0:
                    index = int(num)
                    found_index = True
                    break
    return _gpu_make_entry(
        vendor,
        name,
        index=index,
        source=source,
        util=util,
        mem_used=mem_used,
        mem_total=mem_total,
        temp=temp,
        power=power,
        power_limit=power_limit,
        fan=fan,
    )


def _gpu_parse_tool_cards(data, vendor, source):
    gpus = []
    for idx, record in enumerate(_gpu_tool_records(data)):
        entry = _gpu_tool_card_entry(record, vendor, source, idx)
        if entry is not None:
            gpus.append(entry)
    return gpus


def _gpu_name_is_generic(name):
    return bool(
        re.fullmatch(
            r"(?:nvidia|amd|intel)\s+gpu(?:\s*\([0-9a-fx:]+\))?",
            str(name or "").strip(),
            re.I,
        )
    )


def _gpu_merge_entries(primary, extra):
    primary = [g for g in (primary or []) if isinstance(g, dict)]
    extra = [g for g in (extra or []) if isinstance(g, dict)]
    if not primary:
        return [dict(g) for g in extra]
    if not extra:
        return [dict(g) for g in primary]
    by_index = {}
    for g in extra:
        try:
            by_index[int(g.get("index"))] = g
        except Exception:
            continue
    merged_list = []
    same_len = len(primary) == len(extra)
    for idx, base in enumerate(primary):
        other = by_index.get(base.get("index")) if not same_len else extra[idx]
        if other is None and idx < len(extra):
            other = extra[idx]
        merged = dict(base)
        if other:
            for key, value in other.items():
                if key in ("vendor", "source", "index"):
                    continue
                if key == "name" and _gpu_name_is_generic(merged.get("name")) and value:
                    merged[key] = value
                elif merged.get(key) is None and value is not None:
                    merged[key] = value
            if merged.get("mem_used") is not None and merged.get("mem_total") is not None:
                if merged.get("mem_free") is None:
                    merged["mem_free"] = max(0.0, merged["mem_total"] - merged["mem_used"])
                merged["mem_used_gib"] = round(merged["mem_used"] / 1024, 2)
                merged["mem_total_gib"] = round(merged["mem_total"] / 1024, 2)
                merged["mem_free_gib"] = round(merged["mem_free"] / 1024, 2)
        merged_list.append(merged)
    return merged_list


def _gpu_amd_tool_gpus():
    rocm_smi = shutil.which("rocm-smi")
    if rocm_smi:
        for args in (
            [rocm_smi, "--json"],
            [rocm_smi, "--showallinfo", "--json"],
        ):
            data = _gpu_run_json(args)
            gpus = _gpu_parse_tool_cards(data, "amd", "rocm-smi")
            if gpus:
                return gpus
    amd_smi = shutil.which("amd-smi")
    if amd_smi:
        static_gpus = _gpu_parse_tool_cards(
            _gpu_run_json([amd_smi, "static", "--json"]), "amd", "amd-smi"
        )
        metric_gpus = _gpu_parse_tool_cards(
            _gpu_run_json([amd_smi, "metric", "--json"]), "amd", "amd-smi"
        )
        if static_gpus or metric_gpus:
            return _gpu_merge_entries(static_gpus, metric_gpus)
    return []


def gpu_info():
    """Detect NVIDIA, AMD and Intel GPUs with safe fallbacks.

    NVIDIA uses nvidia-smi; AMD prefers rocm-smi/amd-smi then sysfs; Intel uses
    basic sysfs info. Virtual/unknown GPUs and missing tools yield an empty list
    so CPU-only hosts continue to work.
    """
    nvidia = _gpu_nvidia_info()
    if nvidia:
        return nvidia
    sysfs_all = _gpu_sysfs_gpus()
    sysfs_amd = [g for g in sysfs_all if g.get("vendor") == "amd"]
    sysfs_intel = [g for g in sysfs_all if g.get("vendor") == "intel"]
    amd_tool = _gpu_amd_tool_gpus()
    amd = _gpu_merge_entries(amd_tool, sysfs_amd) if amd_tool else sysfs_amd
    gpus = list(amd) + list(sysfs_intel)
    for idx, gpu in enumerate(gpus):
        gpu["index"] = idx
    return gpus


def uptime_seconds():
    try:
        with open("/proc/uptime", "r", encoding="utf-8") as f:
            return float(f.read().split()[0])
    except Exception:
        return 0.0


def tail_logs(lines: int = 200):
    code, text = fetch_text(LLAMA_SWAP + "/logs", timeout=5)
    if code != 200:
        return {
            "file": LLAMA_SWAP + "/logs",
            "lines": [f"cannot read llama-swap logs: {str(text or code).strip()[:400]}\n"],
            "source": "llama-swap",
        }
    if not text:
        return {"file": LLAMA_SWAP + "/logs", "lines": [], "source": "llama-swap"}
    all_lines = list(deque(text.splitlines(keepends=True), maxlen=lines))
    return {
        "file": LLAMA_SWAP + "/logs",
        "lines": all_lines,
        "source": "llama-swap",
    }


def log_store_query(qs: dict) -> dict:
    """Shared query parser for /api/logs/stream, /api/logs?category=..."""
    cat = str((qs.get("category", ["system"])[0] or "system")).strip().lower()
    if cat != "all" and cat not in core.LOG_CATEGORIES:
        cat = "system"
    try:
        lines = int(qs.get("lines", ["200"])[0])
    except Exception:
        lines = 200
    lines = max(1, min(2000, lines))
    level = str(qs.get("level", [""])[0] or "").strip().upper()[:16] or None
    q = str(qs.get("q", [""])[0] or "").strip()[:200] or None
    hide_raw = str(qs.get("hide_polling", [""])[0] or "").strip().lower()
    hide_polling = hide_raw in ("1", "true", "yes", "on")
    out = LOG_STORE.tail(cat, lines, level, q, hide_polling=hide_polling)
    out["source"] = "dashboard-log-store"
    out["categories"] = list(core.LOG_CATEGORIES)
    return out


def build_status():
    now = time.time()
    with _lock:
        if _status_cache["data"] is not None and now - _status_cache["t"] < 1.0:
            return _status_cache["data"]
        gen = _status_gen

    code, model_data = llama_api("GET", "/v1/models", timeout=3)
    server_ok = code == 200
    models = []
    if server_ok and isinstance(model_data, dict):
        models = model_data.get("data") or []
        if not isinstance(models, list):
            models = []
    rcode, running, _rraw = llama_running(timeout=2) if server_ok else (0, [], {})
    reg = load_registry()
    loaded = []
    seen_loaded = set()
    for r in running:
        if not isinstance(r, dict):
            continue
        mid = str(r.get("model") or r.get("id") or "")
        if not mid:
            continue
        reg_m = reg["index"].get(mid) or {}
        seen_loaded.add(mid)
        ctx = reg_m.get("context_length") or reg_m.get("max_context_length")
        loaded.append(
            {
                "id": mid,
                "model": mid,
                "display_name": reg_m.get("display_name") or mid,
                "type": "llm",
                "state": r.get("state"),
                "proxy": r.get("proxy"),
                "ttl": r.get("ttl"),
                "cmd": r.get("cmd"),
                "size_bytes": reg_m.get("size_bytes"),
                "config": {
                    "context_length": ctx,
                    "parallel": 1,
                    "flash_attention": True,
                    "flags": reg_m.get("flags"),
                },
            }
        )
    # Fallback if /running is unavailable: derive loaded state from /v1/models.
    for am in models:
        if not isinstance(am, dict):
            continue
        mid = str(am.get("id") or "")
        status = am.get("status") or {}
        if (
            mid
            and mid not in seen_loaded
            and isinstance(status, dict)
            and status.get("value") == "loaded"
        ):
            reg_m = reg["index"].get(mid) or {}
            seen_loaded.add(mid)
            ctx = reg_m.get("context_length") or reg_m.get("max_context_length")
            loaded.append(
                {
                    "id": mid,
                    "model": mid,
                    "display_name": reg_m.get("display_name") or mid,
                    "type": "llm",
                    "state": "ready",
                    "size_bytes": reg_m.get("size_bytes"),
                    "config": {
                        "context_length": ctx,
                        "parallel": 1,
                        "flash_attention": True,
                        "flags": reg_m.get("flags"),
                    },
                }
            )

    ocode, otags = http_json("GET", OLLAMA + "/api/tags", timeout=2)
    opcode, ops = http_json("GET", OLLAMA + "/api/ps", timeout=2)
    ollama = {
        "ok": ocode == 200,
        "models": len(otags.get("models", [])) if ocode == 200 else 0,
        "loaded": ops.get("models", []) if opcode == 200 else [],
    }

    version = llama_version() if server_ok else {}
    err = None
    if not server_ok:
        err = (
            model_data.get("error")
            if isinstance(model_data, dict)
            else f"HTTP {code}"
        ) or f"HTTP {code}"
    try:
        strata_info = _component_strata(include_version=False)
    except Exception as e:
        strata_info = {
            "installed": bool(strata_binary()),
            "running": False,
            "version": None,
            "path": strata_binary() or None,
            "port": STRATA_PORT,
            "configured_port": STRATA_PORT,
            "fallback_port": None,
            "url": STRATA_URL,
            "state": "stopped",
            "pid": None,
            "model": None,
            "managed": False,
            "external": False,
            "error": str(e)[:200],
            "note": None,
            "context_length": None,
            "command": None,
            "log_tail": [],
            "resources": _strata_empty_resources(),
        }
    try:
        with _components_lock:
            cached_comps = _components_cache.get("data")
        cached_ver = (
            ((cached_comps.get("components") or {}).get("strata") or {}).get("version")
            if isinstance(cached_comps, dict)
            else None
        )
        if cached_ver and not strata_info.get("version"):
            strata_info["version"] = cached_ver
    except Exception:
        pass
    data = {
        "time": now,
        "llama_swap": {
            "ok": server_ok,
            "url": LLAMA_SWAP,
            "models": len(models) or len(reg.get("models") or []),
            "loaded": loaded,
            "running": running,
            "version": version,
            "config_path": llama_swap_config_path(),
            "registry_path": reg.get("registry_path") or llama_swap_registry_path(),
            "error": err,
        },
        "ollama": ollama,
        "strata": strata_info,
        "gpu": gpu_info(),
        "mem": mem_info(),
        "cpu": cpu_info(),
        "disk": disk_info(),
        "uptime": round(uptime_seconds()),
        "config": {
            "llama_swap_url": LLAMA_SWAP,
            "config_path": llama_swap_config_path(),
            "registry_path": reg.get("registry_path") or llama_swap_registry_path(),
            "auto_load": True,
        },
    }
    with _lock:
        # An unload/load/config mutation may have happened while this snapshot
        # was being collected; never overwrite the cache with a stale state.
        if gen == _status_gen:
            _status_cache["t"] = now
            _status_cache["data"] = data
    return data


# --------------------------------------------------------------------------
# API gateway state: keys + usage
# --------------------------------------------------------------------------
def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ---- encrypted API-key storage (encrypted at rest, 0600 key file) ----------
_API_KEY_TOKEN_AAD = b"arch-ai-api-key-token:v1"
API_KEYS_EXPORT_FORMAT = "arch-ai-api-keys"
API_KEYS_EXPORT_VERSION = 1
API_KEYS_EXPORT_KDF = "pbkdf2-sha256"
API_KEYS_EXPORT_KDF_ITERATIONS = max(
    100_000, env_int("DASHBOARD_API_KEYS_EXPORT_ITERATIONS", 210_000)
)


class ApiKeysFileError(ValueError):
    def __init__(self, message: str, code: str = "invalid_file"):
        super().__init__(message)
        self.code = code


def _api_key_secret_path() -> str:
    if API_KEY_SECRET_FILE:
        return API_KEY_SECRET_FILE
    return os.path.join(os.path.dirname(KEYS_FILE) or STATE_DIR, "api-key-secret")


def _get_api_keys_master_key() -> bytes:
    """Derive the at-rest encryption key from env or a 0600 key file."""
    env_secret = str(env("DASHBOARD_API_KEY_SECRET", "") or "").strip()
    if env_secret:
        return hashlib.sha256(
            ("arch-ai-api-keys-v1:" + env_secret).encode("utf-8")
        ).digest()
    path = _api_key_secret_path()
    raw = ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read().strip()
    except OSError:
        raw = ""
    key = None
    if raw:
        try:
            b = bytes.fromhex(raw)
            if len(b) >= 32:
                key = b[:32]
        except ValueError:
            pass
        if key is None:
            try:
                b = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
                if len(b) >= 32:
                    key = b[:32]
            except Exception:
                pass
    if key is None:
        key = secrets.token_bytes(32)
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(key.hex() + "\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return key


def _encrypt_api_token(token: str) -> str:
    key = _get_api_keys_master_key()
    nonce = secrets.token_bytes(12)
    ct = cbox.aes_gcm_encrypt(
        key, nonce, str(token).encode("utf-8"), _API_KEY_TOKEN_AAD
    )
    return "v1:" + cbox.b64e(nonce + ct)


def _decrypt_api_token(blob) -> str | None:
    if not blob:
        return None
    text = str(blob)
    if text.startswith("v1:"):
        text = text[3:]
    try:
        raw = cbox.b64d(text)
        if len(raw) < 12 + 16:
            return None
        key = _get_api_keys_master_key()
        plain = cbox.aes_gcm_decrypt(
            key, raw[:12], raw[12:], _API_KEY_TOKEN_AAD
        )
        return plain.decode("utf-8")
    except Exception:
        return None


def _api_key_for_disk(k: dict) -> dict:
    entry = {
        "id": k["id"],
        "name": k["name"],
        "prefix": k["prefix"],
        "hash": k["hash"],
        "scope": k.get("scope") if k.get("scope") == "full" else "chat",
        "created_at": float(k.get("created_at") or time.time()),
        "last_used": k.get("last_used"),
        "requests": int(k.get("requests") or 0),
    }
    token = k.get("token")
    if token:
        entry["token_enc"] = _encrypt_api_token(str(token))
    elif k.get("_token_enc"):
        # Decryption failed (e.g. master key temporarily unavailable): keep
        # the original ciphertext intact so restoring the key recovers it.
        entry["token_enc"] = str(k["_token_enc"])
    return entry


def load_gateway_state():
    global _gateway_state
    data = read_json(KEYS_FILE, None)
    if not isinstance(data, dict):
        data = {}
    keys = data.get("keys")
    if not isinstance(keys, list):
        keys = []
    clean = []
    migrated = False
    for k in keys:
        if not isinstance(k, dict):
            continue
        if not k.get("id") or not k.get("hash"):
            continue
        token = None
        enc = k.get("token_enc")
        if enc:
            token = _decrypt_api_token(enc)
        elif k.get("token"):
            # Legacy plaintext token: read it and flag the file for migration.
            token = str(k["token"])
            migrated = True
        item = {
            "id": str(k.get("id"))[:80],
            "name": str(k.get("name") or "key")[:80],
            "prefix": str(k.get("prefix") or "lmsd_…")[:24],
            "hash": str(k.get("hash")),
            "scope": "full" if k.get("scope") == "full" else "chat",
            "created_at": float(k.get("created_at") or time.time()),
            "last_used": k.get("last_used"),
            "requests": int(k.get("requests") or 0),
            "token": token,
        }
        if enc and token is None:
            item["_token_enc"] = str(enc)
        clean.append(item)
    _gateway_state = {
        "api_enabled": bool(data.get("api_enabled", True)),
        "require_key": bool(data.get("require_key", True)),
        "keys": clean,
    }
    if migrated:
        try:
            save_gateway_state()
        except Exception:
            pass
    return _gateway_state


def save_gateway_state():
    with _state_lock:
        write_json(
            KEYS_FILE,
            {
                "api_enabled": _gateway_state["api_enabled"],
                "require_key": _gateway_state["require_key"],
                "keys": [_api_key_for_disk(k) for k in _gateway_state["keys"]],
            },
        )


def public_key(k: dict) -> dict:
    copyable = bool(k.get("token"))
    return {
        "id": k["id"],
        "name": k["name"],
        "prefix": k["prefix"],
        "scope": k["scope"],
        "created_at": k["created_at"],
        "last_used": k.get("last_used"),
        "requests": k.get("requests", 0),
        "copyable": copyable,
        "legacy": not copyable,
    }


def reveal_api_key(kid: str):
    """Return (full_token, public_info) for an existing copyable key."""
    kid = (kid or "").strip()
    if not kid:
        raise ValueError("ต้องระบุ id ของคีย์")
    with _state_lock:
        for k in _gateway_state["keys"]:
            if k["id"] == kid:
                token = k.get("token")
                if not token:
                    raise LookupError(
                        "คีย์นี้เก็บแค่ hash (คีย์เก่า) — ต้อง Rotate สร้างคีย์ใหม่ก่อนจึงจะคัดลอกได้"
                    )
                return str(token), public_key(k)
    raise LookupError("ไม่พบคีย์นี้")


def create_api_key(name: str, scope: str):
    token = "lmsd_" + secrets.token_urlsafe(30)
    key = {
        "id": "key_" + secrets.token_hex(8),
        "name": (name or "default").strip()[:60] or "default",
        "prefix": token[:12] + "…",
        "hash": _hash_token(token),
        "scope": "full" if scope == "full" else "chat",
        "created_at": time.time(),
        "last_used": None,
        "requests": 0,
        "token": token,
    }
    with _state_lock:
        _gateway_state["keys"].append(key)
    save_gateway_state()
    return token, public_key(key)


def rotate_api_key(kid: str):
    kid = (kid or "").strip()
    if not kid:
        raise ValueError("ต้องระบุ id ของคีย์")
    token = "lmsd_" + secrets.token_urlsafe(30)
    found = None
    with _state_lock:
        for k in _gateway_state["keys"]:
            if k["id"] == kid:
                k["hash"] = _hash_token(token)
                k["prefix"] = token[:12] + "…"
                k["token"] = token
                found = k
                break
    if found is None:
        raise ValueError("ไม่พบคีย์นี้")
    save_gateway_state()
    return token, public_key(found)


def _api_keys_export_aad(meta: dict) -> bytes:
    return (
        f"{API_KEYS_EXPORT_FORMAT}|{meta.get('version')}|{meta.get('kdf')}|"
        f"{meta.get('iterations')}|{meta.get('salt')}|{meta.get('nonce')}"
    ).encode("utf-8")


def build_api_keys_export_payload() -> dict:
    keys = []
    for k in _gateway_state["keys"]:
        keys.append(
            {
                "id": k["id"],
                "name": k["name"],
                "prefix": k["prefix"],
                "hash": k["hash"],
                "scope": k["scope"],
                "created_at": k.get("created_at"),
                "last_used": k.get("last_used"),
                "requests": int(k.get("requests") or 0),
                "token": k.get("token") or None,
            }
        )
    return {
        "version": API_KEYS_EXPORT_VERSION,
        "format": API_KEYS_EXPORT_FORMAT,
        "exported_at": time.time(),
        "gateway": {
            "api_enabled": bool(_gateway_state["api_enabled"]),
            "require_key": bool(_gateway_state["require_key"]),
        },
        "keys": keys,
    }


def export_api_keys(file_password: str, iterations: int | None = None) -> dict:
    """Build an encrypted API-key export envelope (PBKDF2-SHA256 + AES-GCM)."""
    password = str(file_password or "")
    if not password.strip():
        raise ApiKeysFileError("ต้องตั้งรหัสผ่านไฟล์ก่อน", "file_password_required")
    if iterations is None:
        iters = API_KEYS_EXPORT_KDF_ITERATIONS
    else:
        try:
            iters = int(iterations)
        except Exception as exc:
            raise ApiKeysFileError("ค่า iterations ไม่ถูกต้อง", "invalid_iterations") from exc
    if iters < 1_000 or iters > 10_000_000:
        raise ApiKeysFileError("ค่า iterations ไม่ถูกต้อง", "invalid_iterations")
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    meta = {
        "version": API_KEYS_EXPORT_VERSION,
        "format": API_KEYS_EXPORT_FORMAT,
        "kdf": API_KEYS_EXPORT_KDF,
        "iterations": iters,
        "salt": cbox.b64e(salt),
        "nonce": cbox.b64e(nonce),
    }
    payload = build_api_keys_export_payload()
    plaintext = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    key = cbox.pbkdf2_key(password, salt, iters, 32)
    ciphertext = cbox.aes_gcm_encrypt(
        key, nonce, plaintext, _api_keys_export_aad(meta)
    )
    return {
        **meta,
        "cipher": "aes-256-gcm",
        "ciphertext": cbox.b64e(ciphertext),
        "exported_at": payload["exported_at"],
        "key_count": len(payload["keys"]),
    }


def import_api_keys(envelope, file_password: str) -> dict:
    """Decrypt and merge an API-key export. Never mutates state on error."""
    raw = envelope
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode("utf-8")
        except Exception as exc:
            raise ApiKeysFileError("ไฟล์สำรอง API keys ไม่ถูกต้อง", "invalid_file") from exc
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception as exc:
            raise ApiKeysFileError("ไฟล์สำรอง API keys ไม่ถูกต้อง", "invalid_file") from exc
    if not isinstance(raw, dict) or not raw.get("ciphertext"):
        raise ApiKeysFileError("ไฟล์สำรอง API keys ไม่ถูกต้อง", "invalid_file")
    password = str(file_password or "")
    if not password:
        raise ApiKeysFileError("กรุณากรอกรหัสผ่านไฟล์", "file_password_required")
    version = raw.get("version")
    try:
        version_int = int(version)
    except Exception:
        version_int = 0
    kdf = str(raw.get("kdf") or "").strip().lower()
    if version_int != API_KEYS_EXPORT_VERSION or kdf not in (
        "pbkdf2-sha256",
        "pbkdf2_hmac_sha256",
    ):
        raise ApiKeysFileError("ไฟล์สำรอง API keys ไม่ถูกต้อง", "invalid_file")
    try:
        iterations = int(raw.get("iterations") or 0)
    except Exception:
        iterations = 0
    if iterations < 1_000 or iterations > 10_000_000:
        raise ApiKeysFileError("ไฟล์สำรอง API keys ไม่ถูกต้อง", "invalid_file")
    salt_b64 = str(raw.get("salt") or "")
    nonce_b64 = str(raw.get("nonce") or "")
    ct_b64 = str(raw.get("ciphertext") or "")
    try:
        salt = cbox.b64d(salt_b64)
        nonce = cbox.b64d(nonce_b64)
        ciphertext = cbox.b64d(ct_b64)
    except Exception as exc:
        raise ApiKeysFileError("ไฟล์สำรอง API keys ไม่ถูกต้อง", "invalid_file") from exc
    if len(salt) < 8 or len(nonce) < 12 or len(ciphertext) < 16:
        raise ApiKeysFileError("ไฟล์สำรอง API keys ไม่ถูกต้อง", "invalid_file")
    meta = {
        "version": version_int,
        "kdf": kdf,
        "iterations": iterations,
        "salt": salt_b64,
        "nonce": nonce_b64,
    }
    key = cbox.pbkdf2_key(password, salt, iterations, 32)
    try:
        plaintext = cbox.aes_gcm_decrypt(
            key, nonce, ciphertext, _api_keys_export_aad(meta)
        )
    except Exception as exc:
        raise ApiKeysFileError(
            "รหัสผ่านไฟล์ไม่ถูกต้องหรือไฟล์เสียหาย", "invalid_file_password"
        ) from exc
    try:
        payload = json.loads(plaintext.decode("utf-8"))
    except Exception as exc:
        raise ApiKeysFileError("ไฟล์สำรอง API keys ไม่ถูกต้อง", "invalid_file") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("keys"), list):
        raise ApiKeysFileError("ไฟล์สำรอง API keys ไม่ถูกต้อง", "invalid_file")
    if payload.get("format") not in (None, API_KEYS_EXPORT_FORMAT):
        raise ApiKeysFileError("ไฟล์สำรอง API keys ไม่ถูกต้อง", "invalid_file")

    candidates = []
    for item in payload.get("keys") or []:
        if not isinstance(item, dict):
            continue
        kid = str(item.get("id") or "").strip()[:80]
        khash = str(item.get("hash") or "").strip()
        if not kid or not khash:
            continue
        token = item.get("token")
        token = str(token) if token else None
        prefix = str(item.get("prefix") or (token[:12] + "…" if token else "lmsd_…"))[:24]
        candidates.append(
            {
                "id": kid,
                "name": str(item.get("name") or "key")[:80],
                "prefix": prefix,
                "hash": khash,
                "scope": "full" if item.get("scope") == "full" else "chat",
                "created_at": float(item.get("created_at") or time.time()),
                "last_used": item.get("last_used"),
                "requests": int(item.get("requests") or 0),
                "token": token,
            }
        )

    with _state_lock:
        existing = list(_gateway_state["keys"])
        ids = {k["id"] for k in existing}
        hashes = {k["hash"] for k in existing}
        prefixes = {k["prefix"] for k in existing}
        names = {k["name"] for k in existing}
        old_keys = list(_gateway_state["keys"])
        old_enabled = _gateway_state["api_enabled"]
        old_require = _gateway_state["require_key"]
        added = []
        warnings = []
        skipped = 0
        for cand in candidates:
            name = cand["name"]
            if cand["id"] in ids:
                warnings.append(f"ข้ามคีย์ “{name}” (id ซ้ำ)")
                skipped += 1
                continue
            if cand["hash"] in hashes:
                warnings.append(f"ข้ามคีย์ “{name}” (คีย์ซ้ำ)")
                skipped += 1
                continue
            if cand["prefix"] in prefixes:
                warnings.append(f"ข้ามคีย์ “{name}” (prefix ซ้ำ)")
                skipped += 1
                continue
            if name in names:
                warnings.append(f"ข้ามคีย์ “{name}” (ชื่อซ้ำ)")
                skipped += 1
                continue
            ids.add(cand["id"])
            hashes.add(cand["hash"])
            prefixes.add(cand["prefix"])
            names.add(name)
            added.append(cand)
            if not cand.get("token"):
                warnings.append(
                    f"คีย์ “{name}” ไม่มี token ในไฟล์ (คีย์เก่า/Backup .json) — "
                    "นำเข้าแล้วแต่ต้องกด “หมุนคีย์” ก่อนจึงจะคัดลอกได้"
                )
        # Keep the local gateway switches untouched; import only adds keys.
        _gateway_state["keys"] = old_keys + added
        _gateway_state["api_enabled"] = old_enabled
        _gateway_state["require_key"] = old_require

    try:
        save_gateway_state()
    except Exception:
        with _state_lock:
            _gateway_state["keys"] = old_keys
            _gateway_state["api_enabled"] = old_enabled
            _gateway_state["require_key"] = old_require
        raise
    return {
        "ok": True,
        "imported": len(added),
        "skipped": skipped,
        "warnings": warnings,
        "copyable": sum(1 for k in added if k.get("token")),
        "keys": [public_key(k) for k in added],
    }


def rename_api_key(kid: str, name: str):
    """Rename a key in place; id, hash, token and prefix stay untouched."""
    kid = str(kid or "").strip()
    if not kid:
        raise ValueError("ต้องระบุ id ของคีย์")
    name = str(name or "").strip()
    if not name:
        raise ValueError("ต้องระบุชื่อคีย์ใหม่")
    if len(name) > 60:
        raise ValueError("ชื่อคีย์ยาวไม่เกิน 60 ตัวอักษร")
    if re.search(r"[\x00-\x1f\x7f]", name):
        raise ValueError("ชื่อคีย์มีอักขระต้องห้าม")
    found = None
    with _state_lock:
        for k in _gateway_state["keys"]:
            if k["id"] == kid:
                k["name"] = name
                found = k
                break
    if found is None:
        raise LookupError("ไม่พบคีย์นี้")
    save_gateway_state()
    return public_key(found)


def find_api_key(token: str):
    digest = _hash_token(token)
    for k in _gateway_state["keys"]:
        if hmac.compare_digest(digest, k["hash"]):
            return k
    return None


def touch_api_key(key: dict | None):
    if not key:
        return
    with _state_lock:
        key["last_used"] = time.time()
        key["requests"] = int(key.get("requests") or 0) + 1
    save_gateway_state()


def log_usage(record: dict):
    record = dict(record)
    record.setdefault("ts", time.time())
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with _usage_lock:
            try:
                if os.path.getsize(USAGE_FILE) > USAGE_MAX_BYTES:
                    os.replace(USAGE_FILE, USAGE_FILE + ".1")
            except OSError:
                pass
            with open(USAGE_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"usage log failed: {e}", flush=True)


def read_usage():
    recs = []
    try:
        with open(USAGE_FILE, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if isinstance(r, dict):
                    recs.append(r)
    except FileNotFoundError:
        pass
    except Exception:
        pass
    return recs


def _f(v):
    try:
        return float(v)
    except Exception:
        return 0.0


def _i(v):
    try:
        return int(v)
    except Exception:
        return 0


def _usage_key_fields(key_info) -> dict:
    ki = key_info if isinstance(key_info, dict) else {}
    return {
        "key_id": ki.get("id"),
        "key_name": ki.get("name"),
        "key_scope": ki.get("scope"),
    }


def _openai_delta_has_text(v) -> bool:
    if isinstance(v, str):
        return bool(v)
    if isinstance(v, list):
        for part in v:
            if isinstance(part, str) and part:
                return True
            if isinstance(part, dict) and str(part.get("text") or ""):
                return True
    return False


def _openai_delta_has_tool_calls(delta) -> bool:
    if not isinstance(delta, dict):
        return False
    tc = delta.get("tool_calls")
    if isinstance(tc, list) and any(isinstance(x, dict) for x in tc):
        return True
    if isinstance(tc, dict) and bool(tc):
        return True
    fc = delta.get("function_call")
    return isinstance(fc, dict) and bool(fc)


def _openai_choice_token_parts(choice) -> int:
    """Count observable streamed token deltas: content, reasoning and tool_calls.

    Always reports the first token immediately for TTFT even when the model
    only emits reasoning_content or a tool_call chunk (no visible content).
    """
    if not isinstance(choice, dict):
        return 0
    delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
    parts = 0
    if _openai_delta_has_text(delta.get("content")) or _openai_delta_has_text(
        choice.get("text")
    ):
        parts += 1
    if _openai_delta_has_text(
        delta.get("reasoning_content")
    ) or _openai_delta_has_text(delta.get("reasoning")):
        parts += 1
    if _openai_delta_has_tool_calls(delta):
        parts += 1
    return parts


def _extract_openai_metrics(
    usage,
    timings,
    fallback_output: int = 0,
    *,
    first_token_ts=None,
    end_ts=None,
    ttft=None,
    total_time=None,
) -> dict:
    """Extract real llama-server token/timing metrics (reasoning included).

    Generation speed is decode-only and never ``total_time / output_tokens``.
    """
    usage = usage if isinstance(usage, dict) else {}
    timings = timings if isinstance(timings, dict) else {}
    prompt_ms = _f(timings.get("prompt_ms"))
    pred_ms = _f(timings.get("predicted_ms"))
    input_tokens = _i(usage.get("prompt_tokens")) or _i(timings.get("prompt_n"))
    output_tokens = (
        _i(usage.get("completion_tokens"))
        or _i(timings.get("predicted_n"))
        or _i(fallback_output)
    )
    predicted_n = _i(timings.get("predicted_n")) or (
        output_tokens if pred_ms > 0 else 0
    )
    tps = _f(timings.get("predicted_per_second"))
    if tps <= 0 and predicted_n > 0 and pred_ms > 0:
        tps = predicted_n / (pred_ms / 1000.0)
    if tps <= 0:
        tps = core.final_generation_tps(
            output_tokens,
            predicted_n=predicted_n,
            predicted_ms=pred_ms,
            first_token_ts=first_token_ts,
            end_ts=end_ts,
            ttft=ttft,
            total_time=total_time,
        ) or 0.0
    comp_details = usage.get("completion_tokens_details") or {}
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "predicted_n": predicted_n or None,
        "predicted_ms": round(pred_ms, 3) if pred_ms > 0 else None,
        "prompt_ms": prompt_ms,
        "pred_ms": pred_ms,
        "tps": tps if tps > 0 else None,
        "reasoning_tokens": _i(comp_details.get("reasoning_tokens")) or None,
    }


def _usage_gen_metrics(rec: dict) -> tuple[int, float, float]:
    """Return decode-only (tokens, decode_seconds, tok/s) for aggregation."""
    out_n = _i(rec.get("output_tokens"))
    pred_n = _i(rec.get("predicted_n"))
    pred_ms = _f(rec.get("predicted_ms"))
    decode_tps = _f(rec.get("avg_decode_tok_s")) or _f(rec.get("tps"))
    n = pred_n if pred_n > 0 else out_n
    if pred_ms > 0 and n > 0:
        secs = pred_ms / 1000.0
        return n, secs, n / secs if secs > 0 else 0.0
    if decode_tps > 0:
        # First token is TTFT, not decode time: decode interval covers n - 1.
        decode_n = max(0, (out_n if out_n > 0 else pred_n) - 1)
        if decode_n > 0:
            return decode_n, decode_n / decode_tps, decode_tps
    return 0, 0.0, 0.0


def _new_usage_bucket(**extra) -> dict:
    return {
        **extra,
        "requests": 0,
        "failed": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "generation_seconds": 0.0,
        "_tps_tokens": 0,
        "_tps_secs": 0.0,
        "_ttft_sum": 0.0,
        "_ttft_n": 0,
    }


def _accumulate_usage_bucket(bucket: dict, rec: dict) -> None:
    bucket["requests"] += 1
    if rec.get("status", "ok") != "ok":
        bucket["failed"] += 1
        return
    bucket["input_tokens"] += _i(rec.get("input_tokens"))
    bucket["output_tokens"] += _i(rec.get("output_tokens"))
    n, secs, _tps = _usage_gen_metrics(rec)
    bucket["_tps_tokens"] += n
    bucket["_tps_secs"] += secs
    bucket["generation_seconds"] += secs
    ttft = _f(rec.get("ttft"))
    if ttft > 0:
        bucket["_ttft_sum"] += ttft
        bucket["_ttft_n"] += 1


def _finish_usage_bucket(bucket: dict) -> dict:
    tps_tokens = bucket.pop("_tps_tokens", 0)
    tps_secs = bucket.pop("_tps_secs", 0.0)
    ttft_sum = bucket.pop("_ttft_sum", 0.0)
    ttft_n = bucket.pop("_ttft_n", 0)
    bucket["avg_tps"] = (
        round(tps_tokens / tps_secs, 2) if tps_secs > 0 and tps_tokens > 0 else None
    )
    bucket["avg_ttft"] = round(ttft_sum / ttft_n, 3) if ttft_n else None
    bucket["generation_seconds"] = round(
        _f(bucket.get("generation_seconds")), 2
    )
    return bucket


def _usage_key_identity(rec: dict) -> tuple[str, dict]:
    kid = str(rec.get("key_id") or "").strip()
    name = rec.get("key_name")
    scope = rec.get("key_scope")
    if not scope and rec.get("source") == "playground":
        scope = "dashboard"
    if name:
        label = str(name)
    elif scope == "dashboard" or rec.get("source") == "playground":
        label = "Playground (dashboard)"
        scope = scope or "dashboard"
    elif scope == "anonymous":
        label = "Anonymous"
    else:
        label = "Anonymous / no key"
    identity = kid or f"name:{label}|scope:{scope or ''}"
    return identity, {
        "key_id": kid or None,
        "key_name": rec.get("key_name"),
        "label": label,
        "scope": scope or None,
    }


def aggregate_usage(range_key: str, key_filter: str | None = None):
    now = time.time()
    if range_key == "today":
        t = time.localtime(now)
        since = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))
    elif range_key == "7d":
        since = now - 7 * 86400
    elif range_key == "30d":
        since = now - 30 * 86400
    else:
        range_key = "all"
        since = 0.0

    all_recs = [r for r in read_usage() if _f(r.get("ts")) >= since]
    internal_count = sum(1 for r in all_recs if r.get("internal"))
    # Internal load/health probes are kept in the log with internal=true but
    # never counted in user-facing requests/tokens/tok-s statistics.
    recs_all = [r for r in all_recs if not r.get("internal")]
    recs_all.sort(key=lambda r: _f(r.get("ts")))

    # Key catalog is always built from every record in range so the graph
    # selector keeps every option even while one key is being inspected.
    key_catalog = {}
    for r in recs_all:
        identity, key_meta = _usage_key_identity(r)
        entry = key_catalog.get(identity)
        if entry is None:
            entry = {
                **key_meta,
                "id": identity,
                "requests": 0,
                "input_tokens": 0,
                "output_tokens": 0,
            }
            key_catalog[identity] = entry
        entry["requests"] += 1
        if r.get("status", "ok") == "ok":
            entry["input_tokens"] += _i(r.get("input_tokens"))
            entry["output_tokens"] += _i(r.get("output_tokens"))

    key_options = sorted(
        key_catalog.values(),
        key=lambda x: (-x["requests"], str(x.get("label") or ""), x["id"]),
    )

    selected_key = (key_filter or "all").strip() or "all"
    if selected_key != "all" and selected_key not in key_catalog:
        selected_key = "all"
    if selected_key == "all":
        recs = recs_all
    else:
        recs = [r for r in recs_all if _usage_key_identity(r)[0] == selected_key]

    totals_b = _new_usage_bucket()
    by_model = {}
    by_key = {}
    for r in recs:
        _accumulate_usage_bucket(totals_b, r)
        m = str(r.get("model") or "unknown")
        if m not in by_model:
            by_model[m] = _new_usage_bucket(model=m)
        _accumulate_usage_bucket(by_model[m], r)
    for r in recs_all:
        identity, key_meta = _usage_key_identity(r)
        if identity not in by_key:
            by_key[identity] = _new_usage_bucket(**key_meta, id=identity)
        _accumulate_usage_bucket(by_key[identity], r)

    by_model_list = [_finish_usage_bucket(b) for b in by_model.values()]
    by_model_list.sort(key=lambda x: (-x["requests"], x["model"]))
    by_key_list = [_finish_usage_bucket(b) for b in by_key.values()]
    by_key_list.sort(
        key=lambda x: (-x["requests"], str(x.get("label") or ""), str(x.get("key_id") or ""))
    )

    total = _finish_usage_bucket(totals_b)
    total["ok"] = total["requests"] - total["failed"]
    total["total_tokens"] = total["input_tokens"] + total["output_tokens"]
    total["load_seconds"] = round(
        sum(_f(r.get("load_time")) for r in recs if r.get("status", "ok") == "ok"), 2
    )

    days = {}
    for i in range(30):
        d = time.strftime("%Y-%m-%d", time.localtime(now - i * 86400))
        days[d] = {"date": d, "requests": 0, "input_tokens": 0, "output_tokens": 0}
    for r in recs:
        d = time.strftime("%Y-%m-%d", time.localtime(_f(r.get("ts"))))
        if d in days:
            days[d]["requests"] += 1
            if r.get("status", "ok") == "ok":
                days[d]["input_tokens"] += _i(r.get("input_tokens"))
                days[d]["output_tokens"] += _i(r.get("output_tokens"))
    by_day = [days[d] for d in sorted(days)]

    recent = []
    for r in reversed(recs[-100:]):
        _identity, key_meta = _usage_key_identity(r)
        recent.append(
            {
                "ts": _f(r.get("ts")),
                "model": r.get("model"),
                "source": r.get("source"),
                "endpoint": r.get("endpoint"),
                "input_tokens": _i(r.get("input_tokens")),
                "output_tokens": _i(r.get("output_tokens")),
                "reasoning_tokens": _i(r.get("reasoning_tokens")) or None,
                "tps": round(_f(r.get("tps")), 2) if _f(r.get("tps")) else None,
                "avg_decode_tok_s": round(
                    _f(r.get("avg_decode_tok_s") or r.get("tps")), 2
                )
                if _f(r.get("avg_decode_tok_s") or r.get("tps"))
                else None,
                "ttft": round(_f(r.get("ttft")), 3) if _f(r.get("ttft")) else None,
                "load_time": round(_f(r.get("load_time")), 3)
                if _f(r.get("load_time"))
                else None,
                "total_time": round(_f(r.get("total_time")), 3)
                if _f(r.get("total_time"))
                else None,
                "predicted_n": _i(r.get("predicted_n")) or None,
                "predicted_ms": round(_f(r.get("predicted_ms")), 3)
                if _f(r.get("predicted_ms"))
                else None,
                "status": r.get("status", "ok"),
                "key_id": r.get("key_id"),
                "key_name": r.get("key_name"),
                "key_scope": r.get("key_scope"),
                "key_label": key_meta.get("label"),
                "stream": bool(r.get("stream")),
            }
        )

    return {
        "range": range_key,
        "key": selected_key,
        "keys": key_options,
        "internal_excluded": internal_count,
        "totals": total,
        "by_model": by_model_list,
        "by_key": by_key_list,
        "by_day": by_day,
        "recent": recent,
    }


def gateway_base_url(host: str) -> str:
    h = host or f"127.0.0.1:{PORT}"
    if h.startswith("["):
        return f"http://{h}"
    return f"http://{h}"


# --------------------------------------------------------------------------
# HTTP handler
# --------------------------------------------------------------------------
# --------------------------------------------------------------------------
# web terminal (PTY over WebSocket, session-authenticated only)
# --------------------------------------------------------------------------
_term_sessions = {}
_term_lock = threading.Lock()


def _term_resize(master, cols, rows):
    try:
        cols = max(10, min(500, int(cols or 120)))
        rows = max(5, min(300, int(rows or 35)))
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    except (OSError, ValueError):
        pass


def _term_start() -> str:
    with _term_lock:
        if len(_term_sessions) >= 3:
            raise ValueError("เปิด Terminal ได้สูงสุด 3 เซสชันพร้อมกัน")
    master, slave = pty.openpty()
    _term_resize(slave, 120, 35)
    env = {
        **os.environ,
        "TERM": "xterm-256color",
        "HOME": HOME,
        "ARCH_AI_WEB_TERMINAL": "1",
    }
    proc = subprocess.Popen(
        ["/bin/bash", "--login", "-i"],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        cwd=HOME,
        env=env,
        start_new_session=True,
        close_fds=True,
    )
    os.close(slave)
    sid = secrets.token_hex(8)
    with _term_lock:
        _term_sessions[sid] = {"id": sid, "proc": proc, "master": master}
    return sid


def _term_kill(sid):
    with _term_lock:
        sess = _term_sessions.pop(sid, None)
    if not sess:
        return
    proc = sess["proc"]
    try:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.wait(timeout=2)
    except Exception:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            pass
    try:
        os.close(sess["master"])
    except OSError:
        pass


def _ws_send(sock, opcode, payload: bytes):
    header = bytearray([0x80 | opcode])
    n = len(payload)
    if n < 126:
        header.append(n)
    elif n < 65536:
        header.append(126)
        header += struct.pack(">H", n)
    else:
        header.append(127)
        header += struct.pack(">Q", n)
    sock.sendall(bytes(header) + payload)


def _ws_parse(buf: bytearray):
    frames = []
    while True:
        if len(buf) < 2:
            break
        b0, b1 = buf[0], buf[1]
        op = b0 & 0x0F
        masked = b1 >> 7
        ln = b1 & 0x7F
        idx = 2
        if ln == 126:
            if len(buf) < idx + 2:
                break
            ln = struct.unpack(">H", bytes(buf[idx : idx + 2]))[0]
            idx += 2
        elif ln == 127:
            if len(buf) < idx + 8:
                break
            ln = struct.unpack(">Q", bytes(buf[idx : idx + 8]))[0]
            idx += 8
        mask = None
        if masked:
            if len(buf) < idx + 4:
                break
            mask = bytes(buf[idx : idx + 4])
            idx += 4
        if len(buf) < idx + ln:
            break
        payload = bytes(buf[idx : idx + ln])
        del buf[: idx + ln]
        if mask:
            payload = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
        frames.append((op, payload))
    return frames


def sudo_power_allowed(action: str = "reboot", env=None) -> bool:
    """Return True only when sudo can run `systemctl <action>` without a password.

    `sudo -n -l /usr/bin/systemctl reboot` alone is not sufficient on a host
    where the user has `(ALL) ALL` (password required): sudo -l lists the
    command with rc=0 even though `sudo -n` later fails. So also parse the full
    `sudo -n -l` output and require an explicit NOPASSWD clause covering
    `/usr/bin/systemctl reboot` (or NOPASSWD: ALL).
    """
    try:
        chk = subprocess.run(
            ["sudo", "-n", "-l", "/usr/bin/systemctl", action],
            capture_output=True,
            text=True,
            timeout=10,
            env=env or {**os.environ, "HOME": HOME},
            stdin=subprocess.DEVNULL,
        )
        if chk.returncode != 0:
            return False
        lst = subprocess.run(
            ["sudo", "-n", "-l"],
            capture_output=True,
            text=True,
            timeout=10,
            env=env or {**os.environ, "HOME": HOME},
            stdin=subprocess.DEVNULL,
        )
        if lst.returncode != 0:
            return False
        text = (lst.stdout or "") + "\n" + (lst.stderr or "")
        clauses = []
        cur = None
        for raw_line in text.splitlines():
            line = raw_line.rstrip()
            if not line.strip():
                continue
            m = re.search(r"\)\s*NOPASSWD\s*:\s*(.*)$", line)
            if m:
                if cur is not None:
                    clauses.append(cur)
                cur = m.group(1)
                continue
            if cur is not None:
                stripped = line.strip()
                if line.lstrip().startswith("(") or re.match(
                    r"^(User|Runas|Matching|Defaults)\b", stripped
                ):
                    clauses.append(cur)
                    cur = None
                else:
                    cur += " " + stripped
        if cur is not None:
            clauses.append(cur)
        allowed_text = "\n".join(clauses)
        if re.search(r"(?<![\w/])ALL(?![\w])", allowed_text):
            return True
        return bool(
            re.search(
                r"/(?:usr/)?bin/systemctl\s+" + re.escape(action) + r"(?:\s|$|,|\*)",
                allowed_text,
            )
        )
    except Exception:
        return False


def sudo_reboot_allowed(env=None) -> bool:
    """Backwards-compatible wrapper for the reboot power action."""
    return sudo_power_allowed("reboot", env)


def restart_llama_swap():
    """Restart llama-swap (system service via sudoers, else user fallback).

    Returns (http_status, payload). Shared by /api/service/restart, the health
    monitor auto-restart hook and SystemOps update/rollback/reset.
    """
    env = {**os.environ, "HOME": HOME}
    attempts = []
    ok = False
    method = None
    restart_out = ""
    # 1) Preferred: system llama-swap.service with the limited sudoers rule.
    if os.path.isfile("/usr/local/bin/llama-swap-sync") or os.path.exists(
        "/etc/systemd/system/llama-swap.service"
    ):
        try:
            p = subprocess.run(
                ["sudo", "-n", "/usr/bin/systemctl", "restart", "llama-swap.service"],
                capture_output=True,
                text=True,
                timeout=120,
                env=env,
                stdin=subprocess.DEVNULL,
            )
            out = ANSI.sub("", (p.stdout or "") + (p.stderr or "")).strip()
            attempts.append({"method": "system", "rc": p.returncode, "output": out[-800:]})
            if p.returncode == 0:
                ok = True
                method = "system"
                restart_out = out
        except Exception as e:
            attempts.append({"method": "system", "error": str(e)})
    # 2) Temporary user-level fallback before the root installer is run.
    if not ok:
        try:
            st = subprocess.run(
                ["systemctl", "--user", "is-active", "llama-swap-user.service"],
                capture_output=True,
                text=True,
                timeout=10,
                env=env,
                stdin=subprocess.DEVNULL,
            )
            if (st.stdout or "").strip() == "active":
                p = subprocess.run(
                    ["systemctl", "--user", "restart", "llama-swap-user.service"],
                    capture_output=True,
                    text=True,
                    timeout=90,
                    env=env,
                    stdin=subprocess.DEVNULL,
                )
                out = ANSI.sub("", (p.stdout or "") + (p.stderr or "")).strip()
                attempts.append(
                    {"method": "user-fallback", "rc": p.returncode, "output": out[-800:]}
                )
                if p.returncode == 0:
                    ok = True
                    method = "user-fallback"
                    restart_out = out
        except Exception as e:
            attempts.append({"method": "user-fallback", "error": str(e)})
    ready = llama_swap_ready(timeout=20) if ok else False
    payload = {
        "ok": ok and ready,
        "ready": ready,
        "method": method,
        "version": llama_version() if ready else {},
        "output": restart_out[-2000:],
        "attempts": attempts,
    }
    if not ok:
        payload["error"] = (
            "ไม่สามารถรีสตาร์ต llama-swap ได้ — รัน sudo bash "
            f"{os.path.join(INSTALL_ROOT, 'install-llama-swap-root.sh')} "
            "เพื่อติดตั้ง system service + sudoers"
        )
    log_event(
        "service",
        f"llama-swap restart method={method} ok={ok} ready={ready}",
        "INFO" if (ok and ready) else "ERROR",
    )
    return (200 if (ok and ready) else 500), payload


DASHBOARD_SERVICE_NAME = "arch-ai-dashboard.service"
_DASHBOARD_RESTART_SCRIPT = r"""
sleep "$1"
svc="$2"
if command -v systemctl >/dev/null 2>&1; then
  # Prefer whichever unit is currently active (user unit in the normal
  # installer layout, system unit if the dashboard was installed that way).
  if systemctl --user is-active --quiet "$svc" 2>/dev/null; then
    systemctl --user --no-block restart "$svc" && exit 0
  fi
  if systemctl is-active --quiet "$svc" 2>/dev/null; then
    if [ "$(id -u)" -eq 0 ]; then
      systemctl --no-block restart "$svc" && exit 0
    elif command -v sudo >/dev/null 2>&1 && sudo -n /usr/bin/systemctl --no-block restart "$svc"; then
      exit 0
    fi
  fi
  if systemctl --user cat "$svc" >/dev/null 2>&1; then
    systemctl --user --no-block restart "$svc" && exit 0
  fi
  if systemctl cat "$svc" >/dev/null 2>&1; then
    if [ "$(id -u)" -eq 0 ]; then
      systemctl --no-block restart "$svc" && exit 0
    elif command -v sudo >/dev/null 2>&1 && sudo -n /usr/bin/systemctl --no-block restart "$svc"; then
      exit 0
    fi
  fi
fi
exit 1
"""


def schedule_dashboard_restart(delay: float = 1.0, reason: str = "manual") -> dict:
    """Schedule a detached, delayed restart of arch-ai-dashboard.service.

    Spawns a new session so the HTTP response can be flushed before systemd
    stops the current process. The shell helper auto-detects user vs system
    units and never hardcodes a username.
    """
    try:
        delay = max(0.1, min(10.0, float(delay)))
    except (TypeError, ValueError):
        delay = 1.0
    uid = os.geteuid()
    env = {
        **os.environ,
        "HOME": HOME,
        "PATH": os.environ.get("PATH") or "/usr/local/bin:/usr/bin:/bin",
    }
    runtime_dir = env.get("XDG_RUNTIME_DIR") or f"/run/user/{uid}"
    env["XDG_RUNTIME_DIR"] = runtime_dir
    bus = env.get("DBUS_SESSION_BUS_ADDRESS") or ""
    if not bus and os.path.exists(os.path.join(runtime_dir, "bus")):
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime_dir}/bus"
    base = {
        "service": DASHBOARD_SERVICE_NAME,
        "delay_sec": delay,
        "reason": reason,
        "server_pid": os.getpid(),
    }
    try:
        proc = subprocess.Popen(
            [
                "bash",
                "-c",
                _DASHBOARD_RESTART_SCRIPT,
                "dashboard-restart",
                f"{delay:.2f}",
                DASHBOARD_SERVICE_NAME,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            cwd=HOME,
            env=env,
        )
        return {**base, "ok": True, "scheduled": True, "pid": proc.pid}
    except Exception as e:
        return {**base, "ok": False, "scheduled": False, "error": str(e)}


def health_check_llama_swap() -> dict:
    """Probe llama-swap; detect dead/hung service via HTTP timeout."""
    started = time.time()
    timeout = HEALTH_CHECK_TIMEOUT
    code, data = llama_api("GET", "/health", timeout=timeout)
    via = "/health"
    if code in (404, 405):
        code, data = llama_api("GET", "/api/version", timeout=timeout)
        via = "/api/version"
    latency = round((time.time() - started) * 1000.0, 1)
    if code == 200:
        return {"ok": True, "http": code, "via": via, "latency_ms": latency}
    err = None
    if isinstance(data, dict):
        err = data.get("error") or data.get("msg") or data.get("raw")
    if not err:
        err = f"llama-swap HTTP {code}" if code else "llama-swap no response (timeout/refused)"
    return {
        "ok": False,
        "http": code,
        "via": via,
        "latency_ms": latency,
        "error": str(err)[:300],
    }


def health_log(category: str, message: str, level: str = "INFO") -> None:
    log_event(category, message, level)
    if level == "ERROR":
        log_event("error", f"[health] {message}", "ERROR")


def health_restart_llama_swap(reason: str = "unhealthy") -> dict:
    """Auto-restart hook used by HealthMonitor (gated by DASHBOARD_RESTART_ENABLED)."""
    if not SYSTEM_RESTART_ENABLED:
        return {"ok": False, "error": "restart disabled by DASHBOARD_RESTART_ENABLED=false"}
    log_event("service", f"auto-restart llama-swap: {reason}", "WARNING")
    rc, payload = restart_llama_swap()
    invalidate_status_cache()
    return {
        "ok": rc == 200 and bool(payload.get("ok")),
        "http": rc,
        "method": payload.get("method"),
        "ready": payload.get("ready"),
        "error": payload.get("error"),
        "output": payload.get("output"),
    }


HEALTH_FILE = os.path.join(STATE_DIR, "health.json")
HEALTH_CHECK_TIMEOUT = max(1.0, min(20.0, env_float("DASHBOARD_HEALTH_CHECK_TIMEOUT_SEC", 5.0)))
HEALTH_MONITOR = core.HealthMonitor(
    HEALTH_FILE,
    health_check_llama_swap,
    health_restart_llama_swap,
    log_fn=health_log,
    interval=max(2.0, env_float("DASHBOARD_HEALTH_INTERVAL_SEC", 30.0)),
    fail_threshold=max(1, min(20, env_int("DASHBOARD_HEALTH_FAIL_THRESHOLD", 3))),
    auto_restart=env_bool("DASHBOARD_HEALTH_AUTO_RESTART", True),
    restart_cooldown=max(
        10.0, env_float("DASHBOARD_HEALTH_RESTART_COOLDOWN_SEC", 180.0)
    ),
    check_timeout=HEALTH_CHECK_TIMEOUT,
)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LocalAIDashboard/3.0"

    # ---- low level ----
    def _begin_api_log(self, method: str, path: str) -> None:
        self._api_log = (
            {"method": method, "path": path, "done": False}
            if path.startswith("/api/")
            else None
        )

    def _finish_api_log(self, code: int) -> None:
        ctx = getattr(self, "_api_log", None)
        if not ctx or ctx.get("done"):
            return
        ctx["done"] = True
        try:
            api_log_request(ctx.get("method", "GET"), ctx.get("path", ""), code)
        except Exception:
            pass

    def send_json(self, code: int, obj, extra_headers=None):
        self._finish_api_log(code)
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_bytes(self, code: int, raw: bytes, ctype: str, extra_headers=None):
        self._finish_api_log(code)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_text(self, code: int, text: str, ctype="text/plain; charset=utf-8"):
        self._finish_api_log(code)
        raw = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---- auth helpers ----
    def cookie_value(self, name: str):
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            return None
        morsel = jar.get(name)
        return morsel.value if morsel is not None else None

    def mcp_check(self, path: str):
        """Validate MCP token access for a read-only GET path."""
        if not MCP_ENABLED:
            return False, 403, "MCP disabled (DASHBOARD_MCP_ENABLED=false)"
        ip = self.client_address[0] if self.client_address else ""
        if not core.mcp_ip_allowed(ip, allow_tailscale=MCP_ALLOW_TAILSCALE):
            return False, 403, "MCP access allowed only from localhost/Tailscale"
        if path not in MCP_READ_PATHS:
            return False, 403, "MCP token is read-only and limited to whitelisted GET paths"
        supplied = str(self.headers.get("X-MCP-Token") or "").strip()
        expected = ensure_mcp_token()
        if not supplied or not hmac.compare_digest(
            supplied.encode("utf-8"), expected.encode("utf-8")
        ):
            log_event("error", f"MCP auth rejected ip={ip} path={path}", "WARNING")
            return False, 401, "invalid MCP token"
        return True, 200, ""

    def is_authed(self) -> bool:
        return bool(verify_session(self.cookie_value(AUTH_COOKIE)))

    def is_https(self) -> bool:
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        if proto == "https":
            return True
        host = (self.headers.get("Host") or "").lower()
        return host.endswith(":443") or bool(self.headers.get("X-Forwarded-Ssl"))

    def cookie_secure(self) -> bool:
        """COOKIE_SECURE=false (default) keeps HTTP LAN/Tailscale logins working."""
        if COOKIE_SECURE in ("1", "true", "yes", "on"):
            return True
        if COOKIE_SECURE == "auto":
            return self.is_https()
        return False

    def session_cookie(self, token: str, max_age: int) -> str:
        bits = [
            f"{AUTH_COOKIE}={token}",
            "Path=/",
            "HttpOnly",
            "SameSite=Lax",
            f"Max-Age={max(60, int(max_age))}",
        ]
        if self.cookie_secure():
            bits.append("Secure")
        return "; ".join(bits)

    def clear_cookie(self) -> str:
        bits = [f"{AUTH_COOKIE}=", "Path=/", "HttpOnly", "SameSite=Lax", "Max-Age=0"]
        if self.cookie_secure():
            bits.append("Secure")
        return "; ".join(bits)

    def redirect(self, location: str, extra_headers=None):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def handle_login(self):
        ip = self.client_address[0] if self.client_address else "?"
        if FIRST_RUN:
            self.send_json(
                409,
                {
                    "ok": False,
                    "first_run": True,
                    "error": "ยังไม่มีบัญชีแอดมิน — ต้องตั้งค่าครั้งแรกก่อน",
                },
            )
            return
        wait = login_block_seconds(ip)
        if wait > 0:
            self.send_json(
                429,
                {
                    "ok": False,
                    "error": f"ลองผิดหลายครั้งเกินไป — รออีก {wait} วินาที",
                    "retry_after": wait,
                },
            )
            return
        body = self.read_body()
        password = str(body.get("password") or "")
        remember = body.get("remember")
        if remember is None:
            remember = True
        if not _current_pw_ok(password):
            login_failed(ip)
            self.send_json(401, {"ok": False, "error": "รหัสผ่านไม่ถูกต้อง"})
            return
        totp_data = _load_totp()
        if totp_data.get("enabled") and totp_data.get("secret"):
            twait = _totp_guard_wait(ip)
            if twait > 0:
                self.send_json(
                    429,
                    {
                        "ok": False,
                        "error": f"รหัส 2FA ผิดหลายครั้ง — รออีก {twait} วินาที",
                        "retry_after": twait,
                    },
                )
                return
            code = str(body.get("totp") or body.get("code") or "")
            if not code.strip():
                self.send_json(200, {"ok": False, "totp_required": True})
                return
            with _totp_lock:
                ok2fa = _verify_totp(code, totp_data["secret"]) or _verify_recovery(
                    code, totp_data
                )
            if not ok2fa:
                _totp_failed(ip)
                login_failed(ip)
                self.send_json(401, {"ok": False, "error": "รหัส 2FA ไม่ถูกต้อง"})
                return
            _totp_ok(ip)
        login_ok(ip)
        days = SESSION_DAYS if remember else (SESSION_HOURS / 24.0)
        token, expires = make_session(days)
        max_age = int(expires - time.time())
        self.send_json(
            200,
            {
                "ok": True,
                "expires_at": expires,
                "remember": bool(remember),
                "remember_days": SESSION_DAYS,
            },
            {"Set-Cookie": self.session_cookie(token, max_age)},
        )

    # ---- first-run setup wizard -----------------------------------------
    def setup_state(self) -> dict:
        totp_data = _load_totp()
        pending_secret = str(totp_data.get("pending_secret") or "") or (
            str(totp_data.get("secret") or "") if not totp_data.get("enabled") else ""
        )
        return {
            "ok": True,
            "first_run": bool(FIRST_RUN),
            "setup_pending": bool(SETUP_PENDING),
            "required": setup_required(),
            "step": "account" if FIRST_RUN else ("totp" if SETUP_PENDING else "done"),
            "require_2fa": bool(SETUP_REQUIRE_2FA),
            "can_skip": not bool(SETUP_REQUIRE_2FA),
            "username": ADMIN_USERNAME,
            "issuer": TOTP_ISSUER,
            "pending_secret": pending_secret,
        }

    def handle_setup_status(self):
        self.send_json(200, self.setup_state())

    def handle_setup_account(self):
        if not FIRST_RUN:
            self.send_json(
                409,
                {
                    "ok": False,
                    "error": "บัญชีแอดมินถูกสร้างแล้ว",
                    "setup_pending": bool(SETUP_PENDING),
                    "login": True,
                },
            )
            return
        ip = self.client_address[0] if self.client_address else "?"
        body = self.read_body()
        username = str(body.get("username") or ADMIN_USERNAME or "admin").strip() or "admin"
        password = str(body.get("password") or "")
        confirm = str(body.get("confirm") or body.get("confirm_password") or password)
        if not re.fullmatch(r"[A-Za-z0-9_.@-]{2,48}", username):
            self.send_json(400, {"ok": False, "error": "ชื่อผู้ใช้ต้องเป็น a-z, 0-9, _ . @ - ยาว 2-48 ตัว"})
            return
        if len(password) < 10:
            self.send_json(400, {"ok": False, "error": "รหัสผ่านต้องยาวอย่างน้อย 10 ตัวอักษร"})
            return
        if len(password) > 128:
            self.send_json(400, {"ok": False, "error": "รหัสผ่านยาวเกินไป"})
            return
        if password != confirm:
            self.send_json(400, {"ok": False, "error": "รหัสผ่านกับรหัสยืนยันไม่ตรงกัน"})
            return
        # 2FA is opt-in by default. Managed installs can still force it with
        # SETUP_REQUIRE_2FA=true, and the user can opt in from the setup form.
        enable_2fa = bool(SETUP_REQUIRE_2FA) or str(
            body.get("enable_2fa") or ""
        ).strip().lower() in ("1", "true", "yes", "on")
        if not enable_2fa:
            create_admin(username, password, totp_secret="", setup_pending=False)
            with _totp_lock:
                _save_totp(
                    {
                        "enabled": False,
                        "secret": "",
                        "pending_secret": "",
                        "recovery_hashes": [],
                        "created_at": time.time(),
                    }
                )
            login_ok(ip)
            token, expires = make_session(SESSION_DAYS)
            print(
                f"[setup] admin account created for {username!r} from {ip} — "
                "2FA left disabled (optional), setup complete",
                flush=True,
            )
            self.send_json(
                200,
                {
                    "ok": True,
                    "step": "done",
                    "username": username,
                    "require_2fa": False,
                    "can_skip": True,
                    "totp_enabled": False,
                    "totp_skipped": True,
                    "recovery_codes": [],
                },
                {"Set-Cookie": self.session_cookie(token, int(expires - time.time()))},
            )
            return
        secret = new_totp_secret()
        # Enter the 2FA step only when the user opted in (or policy requires it).
        create_admin(username, password, totp_secret=secret, setup_pending=True)
        with _totp_lock:
            _save_totp(
                {
                    "enabled": False,
                    "secret": secret,
                    "pending_secret": secret,
                    "recovery_hashes": [],
                    "created_at": time.time(),
                }
            )
        uri = otpauth_uri(secret, username)
        print(f"[setup] admin account created for {username!r} from {ip}", flush=True)
        self.send_json(
            200,
            {
                "ok": True,
                "step": "totp",
                "username": username,
                "require_2fa": bool(SETUP_REQUIRE_2FA),
                "can_skip": not bool(SETUP_REQUIRE_2FA),
                "secret": secret,
                "otpauth_uri": uri,
                "qr_svg": qr_svg(uri),
                "recovery_hint": "เก็บ QR/secret นี้ให้ดี ระบบจะไม่แสดงซ้ำ",
            },
        )

    def handle_setup_qr(self):
        if not SETUP_PENDING:
            self.send_json(409, {"ok": False, "error": "ไม่ได้อยู่ในขั้นตอนตั้งค่า 2FA"})
            return
        body = self.read_body()
        if not _current_pw_ok(str(body.get("password") or "")):
            self.send_json(401, {"ok": False, "error": "รหัสผ่านไม่ถูกต้อง"})
            return
        data = _load_totp()
        secret = str(data.get("pending_secret") or data.get("secret") or "")
        if not secret:
            self.send_json(409, {"ok": False, "error": "ไม่มี secret ค้างอยู่ — เริ่มตั้งค่าใหม่"})
            return
        uri = otpauth_uri(secret, ADMIN_USERNAME)
        self.send_json(
            200,
            {"ok": True, "secret": secret, "otpauth_uri": uri, "qr_svg": qr_svg(uri)},
        )

    def handle_setup_2fa(self):
        global SETUP_PENDING
        if not SETUP_PENDING:
            self.send_json(409, {"ok": False, "error": "ขั้นตอนนี้ปิดแล้ว", "login": True})
            return
        ip = self.client_address[0] if self.client_address else "?"
        wait = _totp_guard_wait(ip)
        if wait > 0:
            self.send_json(429, {"ok": False, "error": f"ลองผิดหลายครั้งเกินไป — รออีก {wait} วินาที", "retry_after": wait})
            return
        body = self.read_body()
        # The user can verify the code and still choose not to enable 2FA yet.
        # SETUP_REQUIRE_2FA forces it on for managed installs.
        enable = body.get("enable")
        enable = True if enable is None else bool(enable)
        if SETUP_REQUIRE_2FA:
            enable = True
        codes = []
        with _totp_lock:
            data = _load_totp()
            secret = str(data.get("pending_secret") or data.get("secret") or "")
            ok = _verify_totp(body.get("code") or body.get("totp"), secret)
            if ok:
                if enable:
                    codes = _gen_recovery_codes()
                    hashes = [hashlib.sha256(re.sub(r"[^A-Z0-9]", "", c.upper()).encode()).hexdigest() for c in codes]
                    data.update(
                        {
                            "enabled": True,
                            "secret": secret,
                            "pending_secret": "",
                            "recovery_hashes": hashes,
                            "enabled_at": time.time(),
                        }
                    )
                else:
                    data.update(
                        {
                            "enabled": False,
                            "secret": "",
                            "pending_secret": "",
                            "recovery_hashes": [],
                        }
                    )
                _save_totp(data)
        if not ok:
            _totp_failed(ip)
            self.send_json(401, {"ok": False, "error": "รหัส 2FA ไม่ถูกต้อง — ลองใหม่"})
            return
        admin = load_admin()
        admin["setup_pending"] = False
        admin.setdefault("totp", {})["enabled"] = bool(enable)
        save_admin(admin)
        SETUP_PENDING = False
        _totp_ok(ip)
        login_ok(ip)
        token, expires = make_session(SESSION_DAYS)
        print("[setup] 2FA " + ("enabled" if enable else "verified then left disabled") + " — setup complete", flush=True)
        self.send_json(
            200,
            {
                "ok": True,
                "step": "done",
                "totp_enabled": bool(enable),
                "totp_skipped": not enable,
                "recovery_codes": codes,
            },
            {"Set-Cookie": self.session_cookie(token, int(expires - time.time()))},
        )

    def handle_setup_skip(self):
        global SETUP_PENDING
        if not SETUP_PENDING:
            self.send_json(409, {"ok": False, "error": "ขั้นตอนนี้ปิดแล้ว"})
            return
        if SETUP_REQUIRE_2FA:
            self.send_json(
                403,
                {"ok": False, "error": "ระบบบังคับเปิด 2FA (SETUP_REQUIRE_2FA=true) — ตั้งค่าไม่ครบไม่ได้"},
            )
            return
        with _totp_lock:
            data = _load_totp()
            data.update(
                {
                    "enabled": False,
                    "secret": "",
                    "pending_secret": "",
                    "recovery_hashes": [],
                }
            )
            _save_totp(data)
        admin = load_admin()
        admin["setup_pending"] = False
        admin.setdefault("totp", {})["enabled"] = False
        save_admin(admin)
        SETUP_PENDING = False
        token, expires = make_session(SESSION_DAYS)
        print("[setup] 2FA skipped (optional) — setup complete", flush=True)
        self.send_json(
            200,
            {"ok": True, "step": "done", "totp_enabled": False, "can_skip": True},
            {"Set-Cookie": self.session_cookie(token, int(expires - time.time()))},
        )

    def handle_logout(self):
        self.send_json(200, {"ok": True}, {"Set-Cookie": self.clear_cookie()})

    def handle_change_password(self, body):
        if not _current_pw_ok(body.get("current_password") or body.get("password")):
            self.send_json(400, {"ok": False, "error": "รหัสผ่านปัจจุบันไม่ถูกต้อง"})
            return
        new_pw = str(body.get("new_password") or "")
        confirm = str(body.get("confirm_password") or body.get("confirm") or "")
        if new_pw != confirm:
            self.send_json(400, {"ok": False, "error": "รหัสใหม่กับรหัสยืนยันไม่ตรงกัน"})
            return
        err = _pw_policy(new_pw)
        if err:
            self.send_json(400, {"ok": False, "error": err})
            return
        _write_env_password(new_pw)
        print("[auth] admin password changed via web UI (old sessions revoked)", flush=True)
        token, expires = make_session(SESSION_DAYS)
        self.send_json(
            200,
            {"ok": True, "sessions_revoked": True},
            {"Set-Cookie": self.session_cookie(token, int(expires - time.time()))},
        )

    def handle_2fa_status(self):
        self.send_json(200, {"ok": True, "enabled": bool(_load_totp().get("enabled"))})

    def handle_2fa_setup(self, body):
        if not _current_pw_ok(body.get("password") or body.get("current_password")):
            self.send_json(400, {"ok": False, "error": "รหัสผ่านไม่ถูกต้อง"})
            return
        with _totp_lock:
            data = _load_totp()
            if data.get("enabled"):
                self.send_json(
                    400, {"ok": False, "error": "เปิด 2FA อยู่แล้ว — ปิดก่อนเพื่อตั้งค่าใหม่"}
                )
                return
            secret = new_totp_secret()
            _save_totp(
                {
                    "enabled": False,
                    "pending_secret": secret,
                    "recovery_hashes": [],
                    "created_at": time.time(),
                }
            )
        uri = otpauth_uri(secret, ADMIN_USERNAME)
        self.send_json(
            200,
            {"ok": True, "secret": secret, "otpauth_uri": uri, "qr_svg": qr_svg(uri)},
        )

    def handle_2fa_enable(self, body):
        ip = self.client_address[0] if self.client_address else "?"
        wait = _totp_guard_wait(ip)
        if wait > 0:
            self.send_json(429, {"ok": False, "error": f"ลองผิดหลายครั้งเกินไป — รออีก {wait} วินาที", "retry_after": wait})
            return
        with _totp_lock:
            data = _load_totp()
            pending = str(data.get("pending_secret") or "")
            if not pending:
                self.send_json(400, {"ok": False, "error": "ยังไม่ได้เริ่มตั้งค่า 2FA"})
                return
            if not _verify_totp(body.get("code"), pending):
                _totp_failed(ip)
                self.send_json(400, {"ok": False, "error": "รหัสจากแอปไม่ถูกต้อง"})
                return
            codes = _gen_recovery_codes()
            hashes = [
                hashlib.sha256(
                    re.sub(r"[^A-Z0-9]", "", c.upper()).encode("utf-8")
                ).hexdigest()
                for c in codes
            ]
            _save_totp(
                {
                    "enabled": True,
                    "secret": pending,
                    "pending_secret": "",
                    "recovery_hashes": hashes,
                    "created_at": time.time(),
                }
            )
        admin = load_admin()
        if admin:
            admin.setdefault("totp", {})["enabled"] = True
            save_admin(admin)
        _totp_ok(ip)
        print("[auth] 2FA enabled", flush=True)
        self.send_json(200, {"ok": True, "enabled": True, "recovery_codes": codes})

    def handle_2fa_recovery(self, body):
        ip = self.client_address[0] if self.client_address else "?"
        wait = _totp_guard_wait(ip)
        if wait > 0:
            self.send_json(429, {"ok": False, "error": f"ลองผิดหลายครั้งเกินไป — รออีก {wait} วินาที", "retry_after": wait})
            return
        if not _current_pw_ok(body.get("password") or body.get("current_password")):
            login_failed(ip)
            self.send_json(400, {"ok": False, "error": "รหัสผ่านไม่ถูกต้อง"})
            return
        with _totp_lock:
            data = _load_totp()
            if not data.get("enabled"):
                self.send_json(400, {"ok": False, "error": "2FA ยังไม่ได้เปิด"})
                return
            code = body.get("code") or body.get("totp")
            if not _verify_totp(code, str(data.get("secret") or "")) and not _verify_recovery(
                code, data
            ):
                _totp_failed(ip)
                self.send_json(400, {"ok": False, "error": "รหัส 2FA ไม่ถูกต้อง"})
                return
            codes = _gen_recovery_codes()
            hashes = [
                hashlib.sha256(
                    re.sub(r"[^A-Z0-9]", "", c.upper()).encode("utf-8")
                ).hexdigest()
                for c in codes
            ]
            data["recovery_hashes"] = hashes
            _save_totp(data)
        _totp_ok(ip)
        print("[auth] 2FA recovery codes regenerated", flush=True)
        self.send_json(200, {"ok": True, "recovery_codes": codes})

    def handle_2fa_disable(self, body):
        ip = self.client_address[0] if self.client_address else "?"
        wait = _totp_guard_wait(ip)
        if wait > 0:
            self.send_json(429, {"ok": False, "error": f"ลองผิดหลายครั้งเกินไป — รออีก {wait} วินาที", "retry_after": wait})
            return
        if not _current_pw_ok(body.get("password") or body.get("current_password")):
            login_failed(ip)
            self.send_json(400, {"ok": False, "error": "รหัสผ่านไม่ถูกต้อง"})
            return
        with _totp_lock:
            data = _load_totp()
            if not data.get("enabled"):
                self.send_json(400, {"ok": False, "error": "2FA ยังไม่ได้เปิด"})
                return
            code = body.get("code") or body.get("totp")
            if not _verify_totp(code, str(data.get("secret") or "")) and not _verify_recovery(
                code, data
            ):
                _totp_failed(ip)
                self.send_json(400, {"ok": False, "error": "รหัส 2FA ไม่ถูกต้อง"})
                return
            _save_totp({"enabled": False, "pending_secret": "", "recovery_hashes": []})
        admin = load_admin()
        if admin:
            admin.setdefault("totp", {})["enabled"] = False
            save_admin(admin)
        _totp_ok(ip)
        print("[auth] 2FA disabled", flush=True)
        self.send_json(200, {"ok": True, "enabled": False})

    def handle_terminal_start(self, body):
        try:
            sid = _term_start()
        except ValueError as e:
            self.send_json(429, {"ok": False, "error": str(e)})
            return
        except Exception as e:
            self.send_json(500, {"ok": False, "error": str(e)})
            return
        self.send_json(200, {"ok": True, "id": sid})

    def handle_terminal_stop(self, body):
        _term_kill(str(body.get("id") or ""))
        self.send_json(200, {"ok": True})

    def handle_terminal_ws(self, qs):
        sid = (qs.get("id", [""])[0] or "")
        with _term_lock:
            sess = _term_sessions.get(sid)
        if not sess:
            self.send_json(404, {"ok": False, "error": "ไม่พบ Terminal session"})
            return
        key = self.headers.get("Sec-WebSocket-Key") or ""
        if not key or (self.headers.get("Upgrade", "").lower() != "websocket"):
            self.send_json(400, {"ok": False, "error": "ต้องการ WebSocket"})
            return
        origin = self.headers.get("Origin") or ""
        host = self.headers.get("Host") or ""
        if origin:
            oh = urlparse(origin).netloc
            if oh and host and oh != host:
                self.send_json(403, {"ok": False, "error": "Origin ไม่ตรงกับ Host"})
                return
        accept = base64.b64encode(
            hashlib.sha1(
                (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")
            ).digest()
        ).decode("ascii")
        resp = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        )
        sock = self.connection
        try:
            sock.sendall(resp.encode("ascii"))
        except OSError:
            return
        self.close_connection = True
        master = sess["master"]
        proc = sess["proc"]
        buf = bytearray()
        try:
            while True:
                if proc.poll() is not None:
                    try:
                        r, _, _ = select.select([master], [], [], 0.2)
                        if master in r:
                            data = os.read(master, 65536)
                            if data:
                                _ws_send(sock, 2, data)
                                continue
                    except (OSError, ValueError):
                        pass
                    break
                r, _, _ = select.select([sock, master], [], [], 1.0)
                if master in r:
                    try:
                        data = os.read(master, 65536)
                    except OSError:
                        break
                    if not data:
                        break
                    _ws_send(sock, 2, data)
                if sock in r:
                    try:
                        chunk = sock.recv(65536)
                    except OSError:
                        break
                    if not chunk:
                        break
                    buf += chunk
                    for op, payload in _ws_parse(buf):
                        if op == 8:
                            raise ConnectionAbortedError
                        if op == 9:
                            _ws_send(sock, 10, payload)
                            continue
                        if op in (1, 2):
                            if payload[:1] == b"\x01":
                                try:
                                    ctl = json.loads(
                                        payload[1:].decode("utf-8", "replace")
                                    )
                                    if ctl.get("type") == "resize":
                                        _term_resize(
                                            master, ctl.get("cols"), ctl.get("rows")
                                        )
                                except Exception:
                                    pass
                            else:
                                try:
                                    os.write(master, payload)
                                except OSError:
                                    raise ConnectionAbortedError
        except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            _term_kill(sid)

    def read_body(self):
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = 0
        raw = self.rfile.read(n) if n > 0 else b""
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except Exception:
            return {}

    def serve_file(self, rel: str):
        path = os.path.realpath(os.path.join(STATIC, rel))
        if not path.startswith(os.path.realpath(STATIC) + os.sep):
            self.send_text(403, "forbidden")
            return
        if not os.path.isfile(path):
            self.send_text(404, "not found")
            return
        ext = os.path.splitext(path)[1].lower()
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".ico": "image/x-icon",
        }.get(ext, "application/octet-stream")
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except Exception:
            self.send_text(500, "read error")
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def serve_image_file(self, name: str):
        name = os.path.basename(name)
        path = os.path.realpath(os.path.join(IMAGE_DIR, name))
        if not path.startswith(os.path.realpath(IMAGE_DIR) + os.sep):
            self.send_text(403, "forbidden")
            return
        if not os.path.isfile(path):
            self.send_text(404, "not found")
            return
        ext = os.path.splitext(path)[1].lower()
        ctype = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".gif": "image/gif",
        }.get(ext, "application/octet-stream")
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except Exception:
            self.send_text(500, "read error")
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def handle_config_restore(self):
        try:
            total = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            total = 0
        if total <= 0:
            self.send_json(411, {"ok": False, "error": "ต้องการ Content-Length"})
            return
        if total > CONFIG_BACKUP_MAX_BYTES:
            self.close_connection = True
            self.send_json(413, {"ok": False, "error": "ไฟล์ backup ใหญ่เกินกำหนด"})
            return
        buf = bytearray()
        remaining = total
        while remaining > 0:
            chunk = self.rfile.read(min(256 * 1024, remaining))
            if not chunk:
                break
            buf.extend(chunk)
            remaining -= len(chunk)
        if remaining > 0:
            self.close_connection = True
            self.send_json(400, {"ok": False, "error": "อัปโหลดไม่สมบูรณ์"})
            return
        try:
            summary = restore_config_zip(bytes(buf))
            log_event(
                "api",
                "config zip restore applied: "
                + json.dumps(summary, ensure_ascii=False)[:400],
            )
            self.send_json(200, {"ok": True, "summary": summary})
        except ValueError as e:
            self.send_json(400, {"ok": False, "error": str(e)})
        except Exception as e:
            self.send_json(500, {"ok": False, "error": str(e)})

    def handle_input_upload(self, qs):
        try:
            orig = unquote((qs.get("name") or [self.headers.get("X-Filename", "")])[0] or "")
            ext = os.path.splitext(os.path.basename(orig))[1].lower()
            if ext not in IMAGE_INPUT_EXTS:
                self.send_json(
                    400,
                    {"ok": False, "error": "รองรับเฉพาะไฟล์รูป .png/.jpg/.jpeg/.webp/.gif"},
                )
                return
            try:
                total = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                total = 0
            if total <= 0:
                self.send_json(411, {"ok": False, "error": "ต้องการ Content-Length"})
                return
            os.makedirs(COMFY_INPUT_DIR, exist_ok=True)
            root = os.path.realpath(COMFY_INPUT_DIR)
            stored = f"dash-{int(time.time())}-{secrets.token_hex(4)}{ext}"
            final = os.path.realpath(os.path.join(root, stored))
            if not final.startswith(root + os.sep):
                self.send_json(400, {"ok": False, "error": "path ไม่ปลอดภัย"})
                return
            part = final + ".part"
            remaining = total
            with open(part, "wb") as f:
                while remaining > 0:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    f.write(chunk)
                    remaining -= len(chunk)
            if remaining > 0:
                try:
                    os.remove(part)
                except OSError:
                    pass
                self.send_json(400, {"ok": False, "error": "อัปโหลดไม่สมบูรณ์"})
                return
            os.replace(part, final)
            self.send_json(200, {"ok": True, "name": stored, "size": total})
        except Exception as e:
            self.send_json(500, {"ok": False, "error": str(e)})

    def handle_upload(self, qs):
        try:
            kind = ((qs.get("kind") or [self.headers.get("X-Kind", "")])[0] or "").strip().lower()
            name = unquote((qs.get("name") or [self.headers.get("X-Filename", "")])[0] or "")
            name = os.path.basename(name.strip())
            if kind not in COMPONENT_KINDS:
                self.send_json(400, {"ok": False, "error": "kind ไม่ถูกต้อง"})
                return
            if not name or not name.lower().endswith(_comp_exts(kind)):
                self.send_json(
                    400,
                    {"ok": False, "error": "นามสกุลไฟล์ไม่รองรับสำหรับชนิดนี้"},
                )
                return
            try:
                total = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                total = 0
            if total <= 0:
                self.send_json(411, {"ok": False, "error": "ต้องการ Content-Length"})
                return
            dest_dir = _comp_primary(kind)
            os.makedirs(dest_dir, exist_ok=True)
            root = os.path.realpath(dest_dir)
            final = os.path.realpath(os.path.join(root, name))
            if not final.startswith(root + os.sep):
                self.send_json(400, {"ok": False, "error": "path ไม่ปลอดภัย"})
                return
            part = final + ".part"
            remaining = total
            with open(part, "wb") as f:
                while remaining > 0:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    f.write(chunk)
                    remaining -= len(chunk)
            if remaining > 0:
                try:
                    os.remove(part)
                except OSError:
                    pass
                self.send_json(400, {"ok": False, "error": "อัปโหลดไม่สมบูรณ์"})
                return
            os.replace(part, final)
            self.send_json(
                200,
                {"ok": True, "kind": kind, "name": name, "size": total, "path": final},
            )
        except Exception as e:
            self.send_json(500, {"ok": False, "error": str(e)})

    def handle_image_generate(self, body):
        try:
            arch_raw = (body.get("arch") or "").strip().lower()
            arch = "flux3" if arch_raw in ("flux3", "flux", "flux-3") else "sdxl"
            comps = list_components()
            model = ""
            unet = text_encoder = vae = ""
            if arch == "flux3":
                def pick(kind, wanted, prefer_ext=None):
                    items = comps.get(kind) or []
                    names = [i["name"] for i in items]
                    wanted = (wanted or "").strip()
                    if wanted:
                        if wanted not in names:
                            raise ValueError(f"ไม่พบไฟล์ {kind}: {wanted}")
                        return wanted
                    if not items:
                        raise ValueError(
                            f"ยังไม่มีไฟล์ {kind} — ดาวน์โหลดหรืออัปโหลดไปที่ {_comp_primary(kind)}"
                        )
                    if prefer_ext:
                        for i in items:
                            if i["name"].lower().endswith(prefer_ext):
                                return i["name"]
                    return items[0]["name"]

                unet = pick("unet", body.get("unet"), ".gguf")
                text_encoder = pick("text_encoder", body.get("text_encoder"), ".safetensors")
                # prefer the Flux VAE names when auto-picking
                vae_wanted = (body.get("vae") or "").strip()
                if not vae_wanted:
                    for i in comps.get("vae") or []:
                        if i["name"].lower().startswith(("ae.", "flux2-vae", "flux-vae")):
                            vae_wanted = i["name"]
                            break
                vae = pick("vae", vae_wanted)
            else:
                models = list_image_models()
                ids = [m["id"] for m in models]
                if not ids:
                    raise ValueError(
                        "ยังไม่มีโมเดลภาพ — ดาวน์โหลด checkpoint ไปที่ "
                        + COMFY_CHECKPOINTS
                    )
                model = (body.get("model") or "").strip() or ids[0]
                if model not in ids:
                    raise ValueError(f"ไม่พบโมเดลภาพ: {model}")
            lora = (body.get("lora") or "").strip()
            if lora and lora not in [i["name"] for i in comps.get("lora") or []]:
                raise ValueError(f"ไม่พบ LoRA: {lora}")
            prompt = (body.get("prompt") or "").strip()
            if not prompt:
                raise ValueError("prompt is required")

            def intval(name, default, lo, hi):
                v = body.get(name)
                if v in (None, ""):
                    return default
                try:
                    n = int(v)
                except Exception:
                    raise ValueError(f"{name} must be an integer")
                if n < lo or n > hi:
                    raise ValueError(f"{name} out of range ({lo}-{hi})")
                return n

            def floatval(name, default, lo, hi):
                v = body.get(name)
                if v in (None, ""):
                    return default
                try:
                    n = float(v)
                except Exception:
                    raise ValueError(f"{name} must be a number")
                if n < lo or n > hi:
                    raise ValueError(f"{name} out of range ({lo}-{hi})")
                return n

            source_image = (body.get("source_image") or "").strip()
            if source_image:
                if (
                    source_image != os.path.basename(source_image)
                    or not source_image.lower().endswith(IMAGE_INPUT_EXTS)
                    or not os.path.isfile(os.path.join(COMFY_INPUT_DIR, source_image))
                ):
                    raise ValueError("ไม่พบรูปต้นฉบับที่อัปโหลด — แนบรูปใหม่อีกครั้ง")
            denoise = floatval("denoise", 0.55, 0.0, 1.0) if source_image else 1
            width = intval("width", 1024, 64, 2048)
            height = intval("height", 1024, 64, 2048)
            width -= width % 8
            height -= height % 8
            steps = intval("steps", 8 if arch == "flux3" else 28, 1, 150)
            n = intval("n", 1, 1, 4)
            seed = body.get("seed")
            try:
                seed = int(seed) if seed not in (None, "") else secrets.randbelow(2**31)
            except Exception:
                seed = secrets.randbelow(2**31)
            cfg = floatval("cfg", 1.0 if arch == "flux3" else 6.0, 0.0, 30.0)
            sampler = (body.get("sampler") or ("er_sde" if arch == "flux3" else "dpmpp_2m")).strip()[:40]
            scheduler = (body.get("scheduler") or ("simple" if arch == "flux3" else "karras")).strip()[:40]
            negative = (body.get("negative_prompt") or "").strip()
            lora_strength = floatval("lora_strength", 1.0, 0.0, 2.0) if lora else None
            opts = {
                "arch": arch,
                "model": model or unet,
                "unet": unet,
                "text_encoder": text_encoder,
                "vae": vae,
                "lora": lora or None,
                "lora_strength": lora_strength,
                "source_image": source_image or None,
                "denoise": denoise,
                "prompt": prompt,
                "negative_prompt": negative,
                "width": width,
                "height": height,
                "steps": steps,
                "cfg": cfg,
                "seed": seed,
                "n": n,
                "sampler": sampler,
                "scheduler": scheduler,
            }
            # memory guard: check VRAM/RAM before loading the image model
            # alongside any currently loaded chat model (swap-load or warn).
            file_sizes = []
            for kind, name in (
                ("checkpoint", model),
                ("unet", unet),
                ("text_encoder", text_encoder),
                ("vae", vae),
                ("lora", lora),
            ):
                if not name:
                    continue
                try:
                    file_sizes.append(os.path.getsize(_find_component(kind, name)))
                except (OSError, ValueError):
                    pass
            est = core.image_memory_estimate_bytes(arch, file_sizes, n)
            try:
                memory = core.evaluate_image_memory(
                    needed_bytes=est["peak_bytes"],
                    gpu_list=gpu_info,
                    mem=mem_info,
                    loaded_models=loaded_model_ids(),
                    auto_unload=bool(body.get("auto_unload")),
                    unload_fn=unload_all_models,
                    reread_fn=invalidate_status_cache,
                )
            except core.MemoryInsufficient as e:
                report = e.payload if isinstance(e.payload, dict) else {}
                can_swap = bool(report.get("can_swap"))
                log_event(
                    "model",
                    f"image generation blocked: {report.get('error') or e}",
                    "WARNING",
                )
                payload = {
                    "ok": False,
                    "error": str(report.get("error") or e),
                    "action": report.get("action") or ("need_swap" if can_swap else "error"),
                    "can_swap": can_swap,
                    "needs_confirmation": can_swap,
                    "estimate": est,
                    "memory": report,
                }
                if can_swap:
                    payload["hint"] = (
                        "มีโมเดลแชตโหลดอยู่ — ส่ง auto_unload=true "
                        "เพื่อสลับโหลด (unload) ก่อนสร้างรูป"
                    )
                self.send_json(409 if can_swap else 507, payload)
                return
            entry = comfy_generate(opts)
            log_event(
                "model",
                f"image generated arch={arch} model={opts.get('model')} "
                f"{width}x{height} n={n} files={len(entry.get('files') or [])}",
            )
            self.send_json(
                200,
                {
                    "ok": True,
                    **entry,
                    "urls": ["/api/images/file/" + quote(f) for f in entry["files"]],
                    "estimate": est,
                    "memory": memory,
                },
            )
        except (ValueError, RuntimeError, TimeoutError) as e:
            self.send_json(400, {"ok": False, "error": str(e)})
        except Exception as e:
            self.send_json(500, {"ok": False, "error": str(e)})

    def handle_sync_openwebui_images(self):
        stopped = _owui_stopped_payload()
        if stopped:
            self.send_json(409, stopped)
            return
        models = list_image_models()
        if not models:
            self.send_json(400, {"ok": False, "error": "no image models found"})
            return
        ids = [m["id"] for m in models]
        workflow = build_comfy_workflow(
            {
                "model": ids[0],
                "prompt": "Prompt",
                "negative_prompt": "",
                "width": 1024,
                "height": 1024,
                "steps": 28,
                "cfg": 6.0,
                "seed": 0,
                "n": 1,
                "sampler": "dpmpp_2m",
                "scheduler": "karras",
            }
        )
        edit_workflow = build_comfy_workflow(
            {
                "model": ids[0],
                "prompt": "Prompt",
                "negative_prompt": "",
                "width": 1024,
                "height": 1024,
                "steps": 20,
                "cfg": 6.0,
                "seed": 0,
                "n": 1,
                "sampler": "dpmpp_2m",
                "scheduler": "karras",
                "source_image": "input-image.png",
                "denoise": 0.55,
            }
        )
        connection = {
            "id": "comfyui-local",
            "name": "ComfyUI (Local)",
            "type": "comfyui",
            "url": "http://host.docker.internal:8188",
            "key": "",
            "config": {
                "enable": True,
                "capabilities": {"image_generation": True, "image_edit": True},
                "model_ids": ids,
                "access_grants": [
                    {
                        "principal_type": "user",
                        "principal_id": "*",
                        "permission": "read",
                    }
                ],
                "auth_type": "none",
                "headers": {},
                "size": "1024x1024",
                "edit_size": "",
                "steps": 28,
                "api_version": "",
                "params": {},
                "endpoint_method": "",
                "workflow": json.dumps(workflow, ensure_ascii=False),
                "nodes": [
                    {"type": "prompt", "key": "text", "node_ids": ["6"]},
                    {"type": "negative_prompt", "key": "text", "node_ids": ["7"]},
                    {"type": "model", "key": "ckpt_name", "node_ids": ["4"]},
                    {"type": "width", "key": "width", "node_ids": ["5"]},
                    {"type": "height", "key": "height", "node_ids": ["5"]},
                    {"type": "n", "key": "batch_size", "node_ids": ["5"]},
                    {"type": "steps", "key": "steps", "node_ids": ["3"]},
                    {"type": "seed", "key": "seed", "node_ids": ["3"]},
                ],
                "edit_workflow": json.dumps(edit_workflow, ensure_ascii=False),
                "edit_nodes": [
                    {"type": "prompt", "key": "text", "node_ids": ["6"]},
                    {"type": "negative_prompt", "key": "text", "node_ids": ["7"]},
                    {"type": "image", "key": "image", "node_ids": ["11"]},
                    {"type": "model", "key": "ckpt_name", "node_ids": ["4"]},
                    {"type": "steps", "key": "steps", "node_ids": ["3"]},
                    {"type": "seed", "key": "seed", "node_ids": ["3"]},
                ],
            },
        }
        connections = [connection]
        edit_default = f"comfyui-local:{ids[0]}"
        comps = list_components()

        def _pick(kind, prefer):
            items = comps.get(kind) or []
            for i in items:
                if prefer(i["name"]):
                    return i["name"]
            return items[0]["name"] if items else ""

        flux_unet = _pick("unet", lambda n: n.lower().endswith(".gguf"))
        flux_te = _pick("text_encoder", lambda n: n.lower().endswith(".safetensors"))
        flux_vae = _pick(
            "vae", lambda n: n.lower().startswith(("ae.", "flux2-vae", "flux-vae"))
        )
        if flux_unet and flux_te and flux_vae:
            flux_base = {
                "unet": flux_unet,
                "text_encoder": flux_te,
                "vae": flux_vae,
                "prompt": "Prompt",
                "negative_prompt": "",
                "width": 1024,
                "height": 1024,
                "steps": 8,
                "cfg": 1.0,
                "seed": 0,
                "n": 1,
                "sampler": "er_sde",
                "scheduler": "simple",
            }
            flux_gen = build_flux3_workflow(flux_base)
            flux_edit = build_flux3_workflow(
                {
                    **flux_base,
                    "steps": 16,
                    "sampler": "euler",
                    "source_image": "input-image.png",
                    "denoise": 0.55,
                }
            )
            connections.append(
                {
                    "id": "comfyui-flux3",
                    "name": "ComfyUI FLUX.3 (Local)",
                    "type": "comfyui",
                    "url": "http://host.docker.internal:8188",
                    "key": "",
                    "config": {
                        "enable": True,
                        "capabilities": {"image_generation": True, "image_edit": True},
                        "model_ids": [flux_unet],
                        "access_grants": [
                            {
                                "principal_type": "user",
                                "principal_id": "*",
                                "permission": "read",
                            }
                        ],
                        "auth_type": "none",
                        "headers": {},
                        "size": "1024x1024",
                        "edit_size": "",
                        "steps": 8,
                        "api_version": "",
                        "params": {},
                        "endpoint_method": "",
                        "workflow": json.dumps(flux_gen, ensure_ascii=False),
                        "nodes": [
                            {"type": "prompt", "key": "text", "node_ids": ["4"]},
                            {"type": "negative_prompt", "key": "text", "node_ids": ["5"]},
                            {"type": "model", "key": "unet_name", "node_ids": ["1"]},
                            {"type": "width", "key": "width", "node_ids": ["6"]},
                            {"type": "height", "key": "height", "node_ids": ["6"]},
                            {"type": "n", "key": "batch_size", "node_ids": ["6"]},
                            {"type": "steps", "key": "steps", "node_ids": ["7"]},
                            {"type": "seed", "key": "seed", "node_ids": ["7"]},
                        ],
                        "edit_workflow": json.dumps(flux_edit, ensure_ascii=False),
                        "edit_nodes": [
                            {"type": "prompt", "key": "text", "node_ids": ["4"]},
                            {"type": "image", "key": "image", "node_ids": ["11"]},
                            {"type": "model", "key": "unet_name", "node_ids": ["1"]},
                            {"type": "steps", "key": "steps", "node_ids": ["7"]},
                            {"type": "seed", "key": "seed", "node_ids": ["7"]},
                        ],
                    },
                }
            )
            edit_default = f"comfyui-flux3:{flux_unet}"
        updates = {
            "images.connections": connections,
            "image_generation.enable": True,
            "image_generation.default_model": f"comfyui-local:{ids[0]}",
            "image_generation.steps": 28,
            "image_generation.prompt.enable": True,
            "images.edit.enable": True,
            "images.edit.default_model": edit_default,
        }
        script2 = (
            "import json, sqlite3, sys, time\n"
            "data = json.loads(sys.argv[1])\n"
            "con = sqlite3.connect('/app/backend/data/webui.db')\n"
            "now = int(time.time())\n"
            "for k, v in data.items():\n"
            "    con.execute('INSERT INTO config (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at', "
            "(k, json.dumps(v), now))\n"
            "con.commit()\n"
            "print('updated', len(data), 'keys')\n"
        )
        try:
            p = subprocess.run(
                [
                    "docker",
                    "exec",
                    "open-webui",
                    "python",
                    "-c",
                    script2,
                    json.dumps(updates, ensure_ascii=False),
                ],
                capture_output=True,
                text=True,
                timeout=60,
                env={**os.environ, "HOME": HOME},
            )
            if p.returncode != 0:
                raw = (p.stdout or "") + (p.stderr or "")
                if "is not running" in raw.lower() or "no such container" in raw.lower():
                    raise OwuiNotRunningError("Open WebUI: stopped")
                raise RuntimeError(_clean_owui_error(raw))
            subprocess.run(
                ["docker", "restart", "open-webui"],
                capture_output=True,
                text=True,
                timeout=120,
                env={**os.environ, "HOME": HOME},
            )
            self.send_json(
                200,
                {
                    "ok": True,
                    "models": ids,
                    "connections": [c["id"] for c in connections],
                    "image_edit": True,
                    "output": (p.stdout or "").strip(),
                    "note": "Open WebUI restarted to apply image settings",
                },
            )
        except OwuiNotRunningError as e:
            self.send_json(409, {**_owui_stopped_payload(), "error": _clean_owui_error(e)})
        except Exception as e:
            self.send_json(503, {"ok": False, "error": _clean_owui_error(e)})
    def gateway_auth(self, need_scope="chat"):
        if not _gateway_state["api_enabled"]:
            self.send_json(503, {"error": "API gateway is disabled in the dashboard"})
            return False, None

        auth = self.headers.get("Authorization", "")
        token = ""
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()

        key = None
        if token:
            key = find_api_key(token)
            if key is None and _gateway_state["require_key"]:
                self.send_json(
                    401,
                    {"error": "invalid API key"},
                    {"WWW-Authenticate": "Bearer"},
                )
                return False, None
        elif _gateway_state["require_key"]:
            self.send_json(
                401,
                {"error": "API key required"},
                {"WWW-Authenticate": "Bearer"},
            )
            return False, None

        if need_scope == "full" and key is not None and key.get("scope") != "full":
            self.send_json(403, {"error": "this API key has chat-only scope"})
            return False, None

        key_info = (
            {"id": key["id"], "name": key["name"], "scope": key["scope"]}
            if key
            else {"id": None, "name": None, "scope": "anonymous"}
        )
        touch_api_key(key)
        return True, key_info

    # ---- upstream helpers ----
    def open_upstream(
        self, path: str, payload, stream: bool, timeout: float = 1800, base: str = None
    ):
        data = None
        headers = {
            "Accept": "text/event-stream" if stream else "application/json",
        }
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = Request((base or LLAMA_SWAP) + path, data=data, headers=headers, method="POST")
        return urlopen(req, timeout=timeout)

    def proxy_stream(
        self, path, payload, source, endpoint, key_info, extra_usage=None, base=None
    ):
        started = time.time()
        extra_usage = extra_usage if isinstance(extra_usage, dict) else {}
        key_fields = _usage_key_fields(key_info)
        live_model = str((payload or {}).get("model") or "")
        live_id = "live_" + secrets.token_hex(6)
        _live_speed.begin(live_id, live_model, source, started=started)
        try:
            upstream = self.open_upstream(path, payload, stream=True, base=base)
        except HTTPError as e:
            try:
                raw = e.read()
                obj = json.loads(raw) if raw else {"error": str(e)}
            except Exception:
                obj = {"error": str(e)}
            _live_speed.discard(live_id)
            self.send_json(e.code, obj)
            log_usage(
                {
                    "model": (payload or {}).get("model"),
                    "source": source,
                    "endpoint": endpoint,
                    "status": "error",
                    "error": str(obj.get("error"))[:300],
                    "total_time": round(time.time() - started, 3),
                    **key_fields,
                    "stream": True,
                    **extra_usage,
                }
            )
            return
        except Exception as e:
            _live_speed.discard(live_id)
            self.send_json(502, {"error": str(e)})
            return

        ctype = upstream.headers.get("Content-Type", "text/event-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        stream_id, stream_event = register_stream(upstream)
        touch_activity()

        native_stats = {}
        openai_usage = {}
        timings = {}
        load_time = None
        first_token_at = None
        last_token_at = None
        stream_delta_tokens = 0
        error_text = None
        event_name = None

        try:
            while True:
                if stream_event.is_set():
                    break
                chunk = upstream.readline()
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
                line = chunk.decode("utf-8", "replace").rstrip("\r\n")

                if source == "api-native" or endpoint == "/api/v1/chat":
                    if line.startswith("event:"):
                        event_name = line[6:].strip()
                    elif line.startswith("data:"):
                        raw = line[5:].strip()
                        if event_name == "model_load.end":
                            try:
                                d = json.loads(raw)
                                load_time = d.get("load_time_seconds") or load_time
                            except Exception:
                                pass
                        elif event_name == "chat.end":
                            try:
                                d = json.loads(raw)
                                native_stats = (
                                    (d.get("result") or {}).get("stats") or {}
                                )
                            except Exception:
                                pass
                        elif event_name == "error":
                            try:
                                d = json.loads(raw)
                                error_text = str(
                                    (d.get("error") or {}).get("message")
                                    or d.get("error")
                                    or "error"
                                )[:300]
                            except Exception:
                                error_text = "error"
                else:
                    if line.startswith("data:"):
                        raw = line[5:].strip()
                        if raw and raw != "[DONE]":
                            try:
                                d = json.loads(raw)
                            except Exception:
                                d = None
                            if isinstance(d, dict):
                                if isinstance(d.get("usage"), dict):
                                    openai_usage = d["usage"] or {}
                                if isinstance(d.get("timings"), dict):
                                    timings = d["timings"] or {}
                                choices = d.get("choices") or []
                                if choices and isinstance(choices[0], dict):
                                    parts = _openai_choice_token_parts(choices[0])
                                    if parts:
                                        stream_delta_tokens += parts
                                        now_t = time.time()
                                        if first_token_at is None:
                                            first_token_at = now_t
                                        last_token_at = now_t
                                        _live_speed.touch(live_id, parts, now_t)
                                if d.get("error"):
                                    error_text = str(d.get("error"))[:300]
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            pass
        finally:
            unregister_stream(stream_id)
            try:
                upstream.close()
            except Exception:
                pass

        finished_at = time.time()
        total_time = finished_at - started
        predicted_n = None
        predicted_ms = None
        reasoning_tokens = None
        if endpoint == "/api/v1/chat":
            input_tokens = _i(native_stats.get("input_tokens"))
            output_tokens = _i(native_stats.get("total_output_tokens"))
            tps = _f(native_stats.get("tokens_per_second")) or None
            ttft = _f(native_stats.get("time_to_first_token_seconds")) or None
            load_time = _f(native_stats.get("model_load_time_seconds")) or load_time
        else:
            metrics = _extract_openai_metrics(
                openai_usage,
                timings,
                stream_delta_tokens,
                first_token_ts=first_token_at,
                end_ts=finished_at,
            )
            input_tokens = metrics["input_tokens"]
            output_tokens = metrics["output_tokens"]
            predicted_n = metrics["predicted_n"]
            predicted_ms = metrics["predicted_ms"]
            tps = metrics["tps"]
            reasoning_tokens = metrics["reasoning_tokens"]
            prompt_ms = metrics["prompt_ms"]
            pred_ms = metrics["pred_ms"]
            ttft = (
                round(first_token_at - started, 3)
                if first_token_at is not None
                else None
            )
            if ttft is None and prompt_ms > 0:
                ttft = round(prompt_ms / 1000.0, 3)
            if tps is None:
                # Decode-only fallback: exclude first token/TTFT and never
                # divide the full request wall time by output tokens.
                tps = core.final_generation_tps(
                    output_tokens,
                    first_token_ts=first_token_at,
                    end_ts=finished_at,
                    ttft=ttft,
                    total_time=total_time,
                )
            if load_time is None and (prompt_ms or pred_ms):
                load_time = round(
                    max(0.0, total_time - (prompt_ms + pred_ms) / 1000.0), 3
                )
        tps_final = round(tps, 2) if tps and tps > 0 else None
        _live_speed.finish(
            live_id,
            now=finished_at,
            output_tokens=output_tokens,
            predicted_per_second=tps,
            predicted_n=predicted_n,
            predicted_ms=predicted_ms,
            ttft=ttft,
        )
        log_usage(
            {
                "model": (payload or {}).get("model"),
                "source": source,
                "endpoint": endpoint,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "predicted_n": predicted_n,
                "predicted_ms": predicted_ms,
                "reasoning_tokens": reasoning_tokens,
                "tps": tps_final,
                "avg_decode_tok_s": tps_final,
                "ttft": ttft,
                "load_time": load_time,
                "total_time": round(total_time, 3),
                "status": "error" if error_text else "ok",
                "error": error_text,
                **key_fields,
                "stream": True,
                **extra_usage,
            }
        )

    def proxy_json_request(
        self, method, path, payload, source, endpoint, key_info, extra_usage=None, base=None
    ):
        started = time.time()
        extra_usage = extra_usage if isinstance(extra_usage, dict) else {}
        key_fields = _usage_key_fields(key_info)
        touch_activity()
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = Request((base or LLAMA_SWAP) + path, data=data, headers=headers, method=method)
        try:
            upstream = urlopen(req, timeout=900)
        except HTTPError as e:
            try:
                raw = e.read()
                obj = json.loads(raw) if raw else {"error": str(e)}
            except Exception:
                obj = {"error": str(e)}
            self.send_json(e.code, obj)
            if endpoint.startswith("/api/v1/chat") or endpoint.startswith(
                "/v1/chat"
            ) or endpoint.startswith("/v1/completions") or endpoint.startswith(
                "/v1/embeddings"
            ):
                log_usage(
                    {
                        "model": (payload or {}).get("model"),
                        "source": source,
                        "endpoint": endpoint,
                        "status": "error",
                        "error": str(obj.get("error"))[:300],
                        "total_time": round(time.time() - started, 3),
                        **key_fields,
                        "stream": False,
                        **extra_usage,
                    }
                )
            return
        except Exception as e:
            self.send_json(502, {"error": str(e)})
            return

        raw = upstream.read()
        ctype = upstream.headers.get("Content-Type", "application/json")
        self.send_response(upstream.status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

        total_time = time.time() - started
        obj = {}
        try:
            obj = json.loads(raw) if raw else {}
        except Exception:
            obj = {}
        usage = obj.get("usage") if isinstance(obj, dict) else None
        timings = (obj.get("timings") or {}) if isinstance(obj, dict) else {}
        if not isinstance(timings, dict):
            timings = {}
        stats = (
            ((obj.get("result") or obj).get("stats") or {})
            if isinstance(obj, dict)
            else {}
        )
        predicted_n = None
        predicted_ms = None
        reasoning_tokens = None
        if endpoint.startswith("/api/v1/chat") and stats:
            input_tokens = _i(stats.get("input_tokens"))
            output_tokens = _i(stats.get("total_output_tokens"))
            tps = _f(stats.get("tokens_per_second")) or None
            ttft = _f(stats.get("time_to_first_token_seconds")) or None
            load_time = _f(stats.get("model_load_time_seconds")) or None
        else:
            metrics = _extract_openai_metrics(usage, timings)
            input_tokens = metrics["input_tokens"]
            output_tokens = metrics["output_tokens"]
            predicted_n = metrics["predicted_n"]
            predicted_ms = metrics["predicted_ms"]
            tps = metrics["tps"]
            reasoning_tokens = metrics["reasoning_tokens"]
            prompt_ms = metrics["prompt_ms"]
            pred_ms = metrics["pred_ms"]
            ttft = round(prompt_ms / 1000.0, 3) if prompt_ms > 0 else None
            load_time = None
            if prompt_ms or pred_ms:
                load_time = round(
                    max(0.0, total_time - (prompt_ms + pred_ms) / 1000.0), 3
                )
            if not tps:
                tps = core.final_generation_tps(
                    output_tokens,
                    ttft=ttft,
                    total_time=total_time,
                )
        if endpoint.startswith("/api/v1/chat") or endpoint.startswith(
            "/v1/chat"
        ) or endpoint.startswith("/v1/completions") or endpoint.startswith(
            "/v1/embeddings"
        ):
            tps_final = round(tps, 2) if tps and tps > 0 else None
            log_usage(
                {
                    "model": (payload or {}).get("model"),
                    "source": source,
                    "endpoint": endpoint,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "predicted_n": predicted_n,
                    "predicted_ms": predicted_ms,
                    "reasoning_tokens": reasoning_tokens,
                    "tps": tps_final,
                    "avg_decode_tok_s": tps_final,
                    "ttft": ttft,
                    "load_time": load_time,
                    "total_time": round(total_time, 3),
                    "status": "ok",
                    **key_fields,
                    "stream": False,
                    **extra_usage,
                }
            )

    # ---- GET ----
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        self._mcp_ok = False
        self._begin_api_log("GET", path)

        # ---- first-run / incomplete-setup gate --------------------------
        if setup_required():
            if path in ("/setup", "/setup.html", "/", "/index.html"):
                self.serve_file("setup.html")
                return
            if path == "/api/setup/status":
                self.handle_setup_status()
                return
            if path == "/api/setup/summary":
                self.send_json(200, setup_system_summary())
                return
            if path == "/api/auth/status":
                self.send_json(
                    200,
                    {
                        "ok": True,
                        "authenticated": False,
                        "first_run": bool(FIRST_RUN),
                        "setup_pending": bool(SETUP_PENDING),
                        "setup_required": True,
                        "pin": False,
                        "totp_enabled": bool(_load_totp().get("enabled")),
                        "remember_days": SESSION_DAYS,
                        "remember_hours": SESSION_HOURS,
                    },
                )
                return
            if path.startswith("/static/"):
                self.serve_file(path[len("/static/"):])
                return
            if path.startswith("/v1/") or path.startswith("/api/v1/"):
                pass  # gateway keeps its own API-key auth
            elif path.startswith("/api/"):
                self.send_json(
                    409,
                    {"ok": False, "first_run": bool(FIRST_RUN), "setup": True,
                     "error": "ต้องตั้งค่าครั้งแรกก่อน"},
                )
                return
            else:
                self.redirect("/setup")
                return

        # ---- MCP dedicated-token access (read-only whitelist) --------------
        if self.headers.get("X-MCP-Token"):
            mok, mcode, merr = self.mcp_check(path)
            if not mok:
                self.send_json(mcode, {"ok": False, "error": merr})
                return
            self._mcp_ok = True

        if path in ("/login", "/login.html"):
            if self.is_authed():
                self.redirect("/")
            else:
                self.serve_file("login.html")
            return
        if path in ("/setup", "/setup.html"):
            if self.is_authed():
                self.redirect("/")
            else:
                self.redirect("/login")
            return
        if path == "/logout":
            self.redirect("/login", {"Set-Cookie": self.clear_cookie()})
            return
        if path == "/api/auth/status":
            self.send_json(
                200,
                {
                    "ok": True,
                    "authenticated": bool(self.is_authed()),
                    "first_run": False,
                    "setup_pending": bool(SETUP_PENDING),
                    "setup_required": False,
                    "pin": False,
                    "totp_enabled": bool(_load_totp().get("enabled")),
                    "remember_days": SESSION_DAYS,
                    "remember_hours": SESSION_HOURS,
                    "cookie_secure": bool(self.cookie_secure()),
                    "pid": os.getpid(),
                },
            )
            return
        public = (
            path.startswith("/static/")
            or path.startswith("/v1/")
            or path.startswith("/api/v1/")
        )
        if not public and not self._mcp_ok and not self.is_authed():
            if path.startswith("/api/"):
                self.send_json(
                    401,
                    {"ok": False, "error": "ต้องเข้าสู่ระบบก่อน", "login": True},
                )
            else:
                self.redirect("/login")
            return

        if path == "/api/setup/status":
            # Available in both states: before setup (first-run gate above)
            # and after setup (authenticated Setup tab refresh).
            self.handle_setup_status()
            return
        if path == "/api/setup/summary":
            self.send_json(200, setup_system_summary())
            return
        if path == "/api/terminal/ws":
            self.handle_terminal_ws(qs)
            return
        if path in ("/", "/index.html"):
            self.serve_file("index.html")
        elif path.startswith("/static/"):
            self.serve_file(path[len("/static/"):])
        elif path == "/api/status":
            self.send_json(200, build_status())
        elif path == "/api/live":
            self.send_json(200, {"ok": True, **_live_speed.snapshot()})
        elif path == "/api/models":
            refresh = str(
                qs.get("refresh", qs.get("rescan", [""]))[0] or ""
            ).strip().lower() in ("1", "true", "yes", "on")
            resync = None
            if refresh:
                resync = resync_llama_swap(reason="models-refresh")
            payload = list_llama_models()
            if resync is not None:
                payload["resync"] = resync
            self.send_json(200, payload)
        elif path == "/api/presets":
            self.send_json(200, {"ok": True, "presets": load_presets()})
        elif path == "/api/presets/export":
            try:
                pid = (qs.get("id", [""])[0] or "").strip()
                self.send_json(200, export_presets(pid or None))
            except LookupError as e:
                self.send_json(404, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/settings/idle":
            self.send_json(200, {"ok": True, **idle_settings()})
        elif path == "/api/settings/power":
            self.send_json(200, {"ok": True, **power_config()})
        elif path == "/api/benchmark":
            self.send_json(200, {"ok": True, "items": read_benchmarks()})
        elif path == "/api/estimate":
            model = (qs.get("model", [""])[0] or "").strip()
            if not model:
                self.send_json(400, {"ok": False, "error": "model is required"})
                return
            try:
                cfg, _cfg_path = read_model_config(model)
                stored_load = _fields_to_dict(cfg.get("load"))
            except Exception:
                stored_load = {}
            est_params = {
                **load_defaults_for_model(model),
                **stored_load,
            }
            if "context" in qs:
                try:
                    context = int(qs.get("context", ["8192"])[0])
                except Exception:
                    context = 8192
            else:
                try:
                    context = int(est_params.get("context_length") or 8192)
                except Exception:
                    context = 8192
            context = max(128, min(10_000_000, context))
            for qkey, pkey in (
                ("gpu_layers", "gpu_layers"),
                ("n_cpu_moe", "n_cpu_moe"),
                ("flash_attention", "flash_attention"),
                ("cache_type_k", "cache_type_k"),
                ("cache_type_v", "cache_type_v"),
            ):
                if qkey in qs:
                    est_params[pkey] = qs.get(qkey, [""])[0]
            if "extra_flags" in qs:
                raw_extra = qs.get("extra_flags", [""])[0]
                if len(raw_extra) > 2000 or re.search(r"[\x00-\x1f\x7f]", raw_extra):
                    self.send_json(400, {"ok": False, "error": "extra_flags ไม่ถูกต้อง"})
                    return
                est_params["extra_flags"] = raw_extra
            self.send_json(
                200,
                {
                    "ok": True,
                    **estimate_model_vram(model, context, est_params),
                },
            )
        elif path == "/api/backup":
            self.send_json(200, collect_backup())
        elif path == "/api/config/backup":
            try:
                raw, _manifest = build_config_backup_zip()
                fname = (
                    "local-ai-config-"
                    + time.strftime("%Y%m%d-%H%M%S", time.localtime())
                    + ".zip"
                )
                self.send_bytes(
                    200,
                    raw,
                    "application/zip",
                    {"Content-Disposition": f'attachment; filename="{fname}"'},
                )
                log_event("api", "config backup zip exported")
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/hf/search":
            q = (qs.get("q", [""])[0] or "").strip()
            try:
                limit = int(qs.get("limit", ["20"])[0])
            except Exception:
                limit = 20
            kind = qs.get("kind", ["model"])[0]
            try:
                items = hf_search(q, limit, kind)
                self.send_json(
                    200,
                    {"ok": True, "query": q, "items": items, "count": len(items)},
                )
            except Exception as e:
                self.send_json(502, {"ok": False, "error": str(e)})
        elif path == "/api/hf/repo":
            repo = (qs.get("repo", [""])[0] or "").strip()
            kind = qs.get("kind", ["model"])[0]
            try:
                self.send_json(200, {"ok": True, **hf_repo_files(repo, kind)})
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(502, {"ok": False, "error": str(e)})
        elif path == "/api/hf/jobs":
            self.send_json(200, {"ok": True, "jobs": hf_jobs_list()})
        elif path == "/api/model-settings":
            model = (qs.get("model", [""])[0] or "").strip()
            if not model:
                self.send_json(400, {"ok": False, "error": "model is required"})
                return
            try:
                cfg, cfg_path = read_model_config(model)
                stored_load = _fields_to_dict(cfg.get("load"))
                defaults = load_defaults_for_model(model)
                effective_load = {**defaults, **stored_load}
                reg_m = _strata_model_registry_meta(model)
                prov = _strata_auto_provision(model, cfg, reg_m, trigger="settings_get")
                if prov.get("status") == "provisioned":
                    cfg, cfg_path = read_model_config(model)
                    stored_load = _fields_to_dict(cfg.get("load"))
                    effective_load = {**defaults, **stored_load}
                backend_info = model_backend_info(model, cfg, reg_m)
                self.send_json(
                    200,
                    {
                        "ok": True,
                        "model": model,
                        "path": cfg_path,
                        "config": cfg,
                        "operation": _fields_to_dict(cfg.get("operation")),
                        "load": stored_load,
                        "load_defaults": defaults,
                        "effective_load": effective_load,
                        "context_length": reg_m.get("context_length"),
                        "max_context_length": reg_m.get("max_context_length"),
                        "default_context_length": reg_m.get("default_context_length")
                        or defaults.get("context_length"),
                        "flags": reg_m.get("flags"),
                        "default_flags": reg_m.get("default_flags") or reg_m.get("flags"),
                        "load_customized": (
                            bool(reg_m.get("load_customized"))
                            if "load_customized" in reg_m
                            else bool(stored_load)
                        ),
                        "backend": backend_info["backend"],
                        "strata_port": backend_info["strata_port"],
                        "strata_profile": backend_info.get("strata_profile") or "",
                        "strata_profile_resolved": backend_info.get("strata_profile_resolved"),
                        "strata_profile_error": backend_info.get("strata_profile_error"),
                        "strata_resources": backend_info.get("strata_resources"),
                        "strata_assets": backend_info.get("strata_assets"),
                        "backend_capabilities": backend_info,
                        "strata_provision": prov,
                        **_aux_response_fields(model, reg_m),
                    },
                )
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/auxiliary":
            reg = load_registry()
            self.send_json(
                200,
                {
                    "ok": True,
                    "auxiliary": [
                        a for a in (reg.get("auxiliary") or []) if isinstance(a, dict)
                    ],
                    "supported": _registry_aux_supported(reg),
                },
            )
        elif path == "/api/images/models":
            models = list_image_models()
            code, _ = http_json("GET", COMFY + "/system_stats", timeout=3)
            self.send_json(
                200,
                {
                    "ok": code == 200,
                    "comfyui_url": COMFY,
                    "checkpoints_dir": COMFY_CHECKPOINTS,
                    "models": models,
                },
            )
        elif path == "/api/settings/2fa":
            self.handle_2fa_status()
        elif path == "/api/images/components":
            self.send_json(
                200,
                {
                    "ok": True,
                    "components": list_components(),
                    "dirs": {k: _comp_primary(k) for k in COMPONENT_KINDS},
                },
            )
        elif path == "/api/images":
            index = read_json(IMAGE_INDEX, []) or []
            items = []
            for entry in index[:80]:
                files = []
                for fname in entry.get("files") or []:
                    if os.path.isfile(os.path.join(IMAGE_DIR, fname)):
                        files.append({"name": fname, "url": "/api/images/file/" + quote(fname)})
                if files:
                    items.append({**entry, "files": files})
            self.send_json(200, {"items": items})
        elif path == "/api/images/library/stats":
            self.send_json(
                200,
                core.library_stats(read_json(IMAGE_INDEX, []) or [], IMAGE_DIR),
            )
        elif path == "/api/images/library":
            def qint(name, default, lo, hi):
                try:
                    v = int(qs.get(name, [str(default)])[0])
                except Exception:
                    v = default
                return max(lo, min(hi, v))

            self.send_json(
                200,
                core.library_items(
                    read_json(IMAGE_INDEX, []) or [],
                    IMAGE_DIR,
                    limit=qint("limit", 24, 1, 100),
                    offset=qint("offset", 0, 0, 1_000_000),
                    q=(qs.get("q", [""])[0] or "")[:200],
                    model=(qs.get("model", [""])[0] or "")[:200],
                ),
            )
        elif path.startswith("/api/images/file/"):
            self.serve_image_file(path[len("/api/images/file/"):])
        elif path == "/api/rgb":
            self.send_json(200, {"ok": True, "devices": rgb_devices()})
        elif path == "/api/components/status":
            refresh = str(qs.get("refresh", ["0"])[0]).lower() in ("1", "true", "yes", "on")
            self.send_json(200, components_status(refresh=refresh))
        elif path == "/api/tailscale/status":
            self.send_json(200, tailscale_api_status())
        elif path == "/api/mcp/status":
            self.send_json(200, mcp_status_payload())
        elif path == "/api/strata/status":
            self.send_json(200, strata_status_payload())
        elif path == "/api/strata/catalog":
            refresh = str(qs.get("refresh", ["0"])[0]).lower() in ("1", "true", "yes", "on")
            try:
                self.send_json(200, strata_catalog(refresh=refresh))
            except Exception as e:
                self.send_json(
                    200,
                    {
                        "ok": False,
                        "strata_installed": bool(_strata_exact_binary()),
                        "error": f"อ่านแคตตาล็อกโมเดล Strata ไม่สำเร็จ: {str(e)[:300]}",
                        "error_code": "catalog_probe_failed",
                        "families": [],
                        "models": [],
                        "count": 0,
                        "installed_count": 0,
                    },
                )
        elif path == "/api/strata/install/status":
            job_id = str(
                qs.get("id", [""])[0] or qs.get("job_id", [""])[0] or ""
            ).strip()
            code, payload = strata_install_status(job_id)
            self.send_json(code, payload)
        elif path == "/api/strata-files/prepare/status":
            job_id = str(
                qs.get("id", [""])[0] or qs.get("job_id", [""])[0] or ""
            ).strip()
            file_ref = str(
                qs.get("file", [""])[0]
                or qs.get("key", [""])[0]
                or qs.get("path", [""])[0]
                or ""
            ).strip()
            code, payload = strata_prepare_status(job_id, file_ref)
            self.send_json(code, payload)
        elif path in (
            "/api/components/updates",
            "/api/components/update-check",
            "/api/components/check-updates",
        ):
            refresh = str(qs.get("refresh", ["0"])[0]).lower() in ("1", "true", "yes", "on")
            self.send_json(200, components_updates(refresh=refresh))
        elif path == "/api/components/install/status":
            job_id = str(qs.get("id", [""])[0] or "").strip()
            code, payload = component_install_status(job_id)
            self.send_json(code, payload)
        elif path == "/api/config":
            info = llama_swap_info()
            host = self.headers.get("Host") or f"127.0.0.1:{PORT}"
            base = gateway_base_url(host)
            self.send_json(
                200,
                {
                    "llama_swap_url": LLAMA_SWAP,
                    "ollama_url": OLLAMA,
                    "dashboard_port": PORT,
                    "config_file": info["config_path"],
                    "registry_file": info["registry_path"],
                    "llama_swap": info,
                    "config": info,
                    "gateway": {
                        "enabled": _gateway_state["api_enabled"],
                        "require_key": _gateway_state["require_key"],
                        "openai_base": base + "/v1",
                    },
                    "paths": {
                        "models": MODELS_ROOT,
                        "state": STATE_DIR,
                        "llama_swap_config": info["config_path"],
                        "llama_swap_registry": info["registry_path"],
                        "llama_swap_runtime": info["runtime"],
                    },
                },
            )
        elif path == "/api/disk/overview":
            try:
                self.send_json(200, disk_overview())
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/settings/backend":
            info = llama_swap_info()
            self.send_json(
                200,
                {
                    "ok": True,
                    "read_only": True,
                    "backend": "llama-swap",
                    "path": info["config_path"],
                    "config": info,
                    **info,
                },
            )
        elif path == "/api/service/comfyui/status":
            self.send_json(200, self.comfy_service_status())
        elif path == "/api/settings/openwebui-images":
            state = owui_container_state()
            stopped = _owui_stopped_payload(state)
            if stopped:
                self.send_json(200, {**stopped, "values": {}, "models": []})
            else:
                try:
                    values = owui_read_image_settings()
                    self.send_json(
                        200,
                        {
                            "ok": True,
                            "installed": True,
                            "running": True,
                            "status": "running",
                            "models": [m["id"] for m in list_image_models()],
                            "connection_id": "comfyui-local",
                            "values": values,
                        },
                    )
                except OwuiNotRunningError as e:
                    self.send_json(200, {**_owui_stopped_payload(), "error": _clean_owui_error(e), "values": {}, "models": []})
                except Exception as e:
                    self.send_json(
                        503,
                        {
                            "ok": False,
                            "stopped": False,
                            "installed": True,
                            "running": False,
                            "status": "unavailable",
                            "error": _clean_owui_error(e),
                            "values": {},
                            "models": [],
                        },
                    )
        elif path == "/api/settings/system":
            self.send_json(200, system_settings())
        elif path == "/api/system/update/status":
            fetch_flag = str(qs.get("fetch", ["0"])[0]).lower() in ("1", "true", "yes", "on")
            self.send_json(200, SYSTEM_OPS.status(fetch=fetch_flag))
        elif path == "/api/system/delete-ai/plan":
            self.send_json(200, SYSTEM_OPS.uninstall_plan())
        elif path == "/api/health/status":
            self.send_json(
                200,
                {
                    **HEALTH_MONITOR.status_dict(),
                    "service": "llama-swap",
                    "url": LLAMA_SWAP,
                },
            )
        elif path == "/api/logs/categories":
            self.send_json(200, {**LOG_STORE.stats(), "categories_list": list(core.LOG_CATEGORIES)})
        elif path == "/api/power/summary":
            period = str(qs.get("period", ["day"])[0] or "day").strip().lower()
            if period not in core.POWER_PERIODS:
                self.send_json(400, {"ok": False, "error": "period must be one of: " + ", ".join(core.POWER_PERIODS)})
                return
            self.send_json(200, POWER_STORE.summary(period))
        elif path == "/api/power/samples":
            try:
                seconds = float(qs.get("seconds", ["3600"])[0])
            except Exception:
                seconds = 3600.0
            try:
                limit = int(qs.get("limit", ["500"])[0])
            except Exception:
                limit = 500
            seconds = max(1.0, min(seconds, POWER_RETENTION_DAYS * 86400.0))
            limit = max(1, min(5000, limit))
            self.send_json(
                200,
                {
                    "ok": True,
                    "seconds": seconds,
                    "limit": limit,
                    "latest": POWER_STORE.latest(),
                    "items": POWER_STORE.samples(seconds, limit),
                },
            )
        elif path in ("/api/logs/stream", "/api/logs/tail"):
            self.send_json(200, log_store_query(qs))
        elif path == "/api/logs":
            if "category" in qs:
                self.send_json(200, log_store_query(qs))
                return
            try:
                lines = int(qs.get("lines", ["200"])[0])
            except ValueError:
                lines = 200
            lines = max(20, min(2000, lines))
            self.send_json(200, tail_logs(lines))
        elif path == "/api/download/status":
            self.send_json(
                410,
                {
                    "ok": False,
                    "error": "API ดาวน์โหลดโมเดลเดิมถูกยกเลิกแล้ว — ใช้ Downloads (Hugging Face/URL) แทน",
                },
            )
        elif path == "/api/ollama":
            code, tags = http_json("GET", OLLAMA + "/api/tags", timeout=5)
            pcode, ps = http_json("GET", OLLAMA + "/api/ps", timeout=5)
            self.send_json(
                200 if code == 200 else 502,
                {
                    "ok": code == 200,
                    "models": tags.get("models", []) if code == 200 else [],
                    "loaded": ps.get("models", []) if pcode == 200 else [],
                    "error": None if code == 200 else tags.get("error"),
                },
            )
        elif path == "/api/keys":
            host = self.headers.get("Host") or f"127.0.0.1:{PORT}"
            base = gateway_base_url(host)
            self.send_json(
                200,
                {
                    "api_enabled": _gateway_state["api_enabled"],
                    "require_key": _gateway_state["require_key"],
                    "keys": [public_key(k) for k in _gateway_state["keys"]],
                    "openai_base": base + "/v1",
                },
            )
        elif path == "/api/usage":
            range_key = (qs.get("range", ["today"])[0] or "today").lower()
            if range_key not in ("today", "7d", "30d", "all"):
                range_key = "today"
            key_filter = qs.get("key", [""])[0] or "all"
            self.send_json(200, aggregate_usage(range_key, key_filter))
        elif path == "/v1/models":
            ok, _key_info = self.gateway_auth("chat")
            if not ok:
                return
            self.send_json(200, openai_models_payload())
        elif path.startswith("/v1/models/"):
            ok, _key_info = self.gateway_auth("chat")
            if not ok:
                return
            mid = unquote(path[len("/v1/models/"):]).strip().strip("/")
            models = openai_models_payload().get("data") or []
            found = None
            for item in models:
                if str(item.get("id") or "") == mid:
                    found = item
                    break
            if found is None:
                # Allow a Strata runtime model_name alias to resolve too.
                alias = _strata_native_alias_key(mid)
                if alias:
                    for item in models:
                        if str(item.get("id") or "") == alias:
                            found = item
                            break
            if found is None:
                self.send_json(
                    404,
                    {
                        "error": {
                            "message": f"The model '{mid}' does not exist",
                            "type": "invalid_request_error",
                            "param": "model",
                            "code": "model_not_found",
                        }
                    },
                )
                return
            self.send_json(200, found)
        elif path == "/api/v1/models":
            # Legacy OpenAI-compatible alias for old clients; format is /v1/models.
            ok, _key_info = self.gateway_auth("chat")
            if not ok:
                return
            self.send_json(200, openai_models_payload())
        else:
            self.send_text(404, "not found")

    # ---- POST ----
    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        self._begin_api_log("POST", path)

        if path == "/api/setup/status":
            self.handle_setup_status()
            return
        if path == "/api/setup":
            self.handle_setup_account()
            return
        if path in ("/api/setup/qr", "/api/setup/reissue"):
            self.handle_setup_qr()
            return
        if path in ("/api/setup/2fa", "/api/setup/verify"):
            self.handle_setup_2fa()
            return
        if path == "/api/setup/skip":
            self.handle_setup_skip()
            return
        if setup_required() and path != "/api/login":
            try:
                self.read_body()
            except Exception:
                pass
            self.send_json(
                409,
                {"ok": False, "first_run": bool(FIRST_RUN), "setup": True,
                 "error": "ต้องตั้งค่าครั้งแรกก่อน"},
            )
            return
        if path == "/api/login":
            self.handle_login()
            return
        if path == "/api/logout":
            self.handle_logout()
            return
        # Gateway endpoints keep their own API-key auth; everything else needs
        # the dashboard session (settings, model load/delete, API key mgmt, ...).
        if not (path.startswith("/v1/") or path.startswith("/api/v1/")):
            if not self.is_authed():
                # Drain the request body so keep-alive connections stay in sync.
                try:
                    self.read_body()
                except Exception:
                    pass
                self.send_json(
                    401,
                    {"ok": False, "error": "ต้องเข้าสู่ระบบก่อน", "login": True},
                )
                return

        # dashboard UI endpoints (session-authenticated)
        if path == "/api/chat":
            self.handle_chat(qs)
            return
        if path == "/api/images/upload":
            self.handle_upload(qs)
            return
        if path == "/api/images/input":
            self.handle_input_upload(qs)
            return
        if path == "/api/config/restore":
            self.handle_config_restore()
            return
        body = self.read_body()
        if path == "/api/tailscale/login":
            b = body if isinstance(body, dict) else {}
            code, payload = tailscale_login_start(
                b, sudo_password=b.get("sudo_password")
            )
            self.send_json(code, payload)
        elif path == "/api/tailscale/down":
            b = body if isinstance(body, dict) else {}
            code, payload = tailscale_down_start(
                b, sudo_password=b.get("sudo_password")
            )
            self.send_json(code, payload)
        elif path == "/api/tailscale/logout":
            b = body if isinstance(body, dict) else {}
            code, payload = tailscale_logout_start(
                b, sudo_password=b.get("sudo_password")
            )
            self.send_json(code, payload)
        elif path == "/api/tailscale/cancel":
            code, payload = tailscale_cancel_start()
            self.send_json(code, payload)
        elif path == "/api/mcp/config":
            code, payload = mcp_config_update(body)
            self.send_json(code, payload)
        elif path == "/api/strata/stop":
            self.handle_strata_stop(body)
        elif path == "/api/strata/install":
            code, payload = strata_install_start(body)
            self.send_json(code, payload)
        elif path == "/api/strata-files/prepare":
            code, payload = strata_prepare_start(body)
            self.send_json(code, payload)
        elif path == "/api/strata/install/cancel":
            body = body if isinstance(body, dict) else {}
            raw_job = body.get("id") or body.get("job_id") or body.get("job")
            if isinstance(raw_job, dict):
                raw_job = raw_job.get("id") or raw_job.get("job_id")
            code, payload = strata_install_cancel(str(raw_job or ""))
            self.send_json(code, payload)
        elif path == "/api/load":
            self.handle_load(body)
        elif path == "/api/model-settings":
            self.handle_model_settings(body)
        elif path == "/api/unload-all":
            self.send_json(200, unload_all_models())
        elif path == "/api/abort":
            self.send_json(200, {"ok": True, "aborted": abort_all_streams()})
        elif path == "/api/auxiliary/delete":
            if body.get("confirm") is not True:
                self.send_json(400, {"ok": False, "error": "confirm=true is required"})
                return
            try:
                self.send_json(200, delete_auxiliary_file(body))
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path in ("/api/models/delete", "/api/models/delete-part"):
            model_key = ((body.get("model") or body.get("key") or "")).strip()
            if not model_key:
                self.send_json(400, {"ok": False, "error": "model is required"})
                return
            if body.get("confirm") is not True:
                self.send_json(400, {"ok": False, "error": "confirm=true is required"})
                return
            part_ref = body.get("part")
            if path == "/api/models/delete-part" and part_ref in (None, ""):
                self.send_json(400, {"ok": False, "error": "part is required"})
                return
            try:
                self.send_json(
                    200,
                    delete_model(
                        model_key,
                        str(part_ref).strip()
                        if part_ref not in (None, "")
                        else None,
                    ),
                )
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/presets":
            preset = body.get("preset") if isinstance(body.get("preset"), dict) else body
            preset = _clean_preset(preset)
            presets = load_presets()
            replaced = False
            for i, p in enumerate(presets):
                if p["id"] == preset["id"]:
                    presets[i] = preset
                    replaced = True
                    break
            if not replaced:
                presets.append(preset)
            save_presets(presets)
            self.send_json(200, {"ok": True, "preset": preset, "presets": presets})
        elif path == "/api/presets/delete":
            pid = (body.get("id") or "").strip()
            presets = [p for p in load_presets() if p["id"] != pid]
            save_presets(presets)
            self.send_json(200, {"ok": True, "presets": presets})
        elif path == "/api/presets/import":
            try:
                res = import_presets(body)
                log_event("api", f"imported {res['imported']} presets")
                self.send_json(200, res)
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/presets/reset":
            save_presets([_clean_preset(p) for p in DEFAULT_PRESETS])
            self.send_json(200, {"ok": True, "presets": load_presets()})
        elif path == "/api/terminal/start":
            self.handle_terminal_start(body)
        elif path == "/api/terminal/stop":
            self.handle_terminal_stop(body)
        elif path == "/api/settings/password":
            self.handle_change_password(body)
        elif path == "/api/settings/2fa/setup":
            self.handle_2fa_setup(body)
        elif path == "/api/settings/2fa/enable":
            self.handle_2fa_enable(body)
        elif path == "/api/settings/2fa/disable":
            self.handle_2fa_disable(body)
        elif path == "/api/settings/2fa/recovery":
            self.handle_2fa_recovery(body)
        elif path == "/api/settings/idle":
            cfg = save_idle_settings(body.get("enabled"), body.get("minutes"))
            self.send_json(200, {"ok": True, **cfg})
        elif path == "/api/settings/power":
            try:
                cfg = save_power_config(body if isinstance(body, dict) else {})
                log_event(
                    "system",
                    "power settings updated: "
                    f"base_w={cfg['base_w']} rate={cfg['rate_per_kwh']} "
                    f"{cfg['currency']} efficiency={cfg['psu_efficiency']}%",
                )
                self.send_json(200, {"ok": True, **cfg})
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/benchmark":
            model = (body.get("model") or "").strip()
            if not model:
                self.send_json(400, {"ok": False, "error": "model is required"})
                return
            try:
                record = run_benchmark(
                    model,
                    body.get("prompt"),
                    body.get("max_output_tokens") or 220,
                )
                self.send_json(200 if record.get("ok") else 502, record)
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/restore":
            data = body.get("backup") if isinstance(body.get("backup"), dict) else body
            try:
                summary = restore_backup(data)
                load_gateway_state()
                self.send_json(200, {"ok": True, "summary": summary})
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/hf/download":
            repo = (body.get("repo") or "").strip()
            file = (body.get("file") or "").strip()
            kind = body.get("kind") or "model"
            try:
                job = hf_start_download(repo, file, kind)
                self.send_json(200, {"ok": True, "job": job})
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/download/url":
            try:
                job = url_start_download(
                    body.get("url") or "", body.get("kind") or "checkpoint"
                )
                self.send_json(200, {"ok": True, "job": job})
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/hf/cancel":
            job_id = (body.get("job_id") or "").strip()
            try:
                self.send_json(200, hf_cancel_job(job_id))
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
        elif path == "/api/unload":
            self.handle_unload(body)
        elif path == "/api/download":
            self.handle_download(body)
        elif path == "/api/service/restart":
            self.handle_service_restart()
        elif path == "/api/service/restart-comfyui":
            self.handle_comfy_service("restart")
        elif path == "/api/service/comfyui/start":
            self.handle_comfy_service("start")
        elif path == "/api/service/comfyui/stop":
            self.handle_comfy_service("stop")
        elif path == "/api/service/comfyui/restart":
            self.handle_comfy_service("restart")
        elif path == "/api/service/restart-openwebui":
            self.handle_service_restart_named("open-webui", action="restart")
        elif path == "/api/service/start-openwebui":
            self.handle_service_restart_named("open-webui", action="start")
        elif path == "/api/components/cloudflare/token":
            code, payload = cloudflare_token_update(body)
            self.send_json(code, payload)
        elif path == "/api/components/install":
            component = str(body.get("component") or "").strip().lower()
            if body.get("confirm") is not True:
                self.send_json(
                    400,
                    {"ok": False, "error": "ต้องยืนยันก่อนติดตั้ง (confirm: true)"},
                )
                return
            code, payload = component_install_start(
                component,
                dry_run=body.get("dry_run") is True,
                sudo_password=body.get("sudo_password"),
            )
            self.send_json(code, payload)
        elif path == "/api/components/update":
            component = str(body.get("component") or "").strip().lower()
            if body.get("confirm") is not True:
                self.send_json(
                    400,
                    {"ok": False, "error": "ต้องยืนยันก่อนอัปเดต (confirm: true)"},
                )
                return
            code, payload = component_update_start(
                component,
                dry_run=body.get("dry_run") is True,
                sudo_password=body.get("sudo_password"),
            )
            self.send_json(code, payload)
        elif path in ("/api/components/uninstall", "/api/components/delete"):
            component = str(body.get("component") or "").strip().lower()
            if body.get("confirm") is not True:
                self.send_json(
                    400,
                    {"ok": False, "error": "ต้องยืนยันก่อนลบ (confirm: true)"},
                )
                return
            code, payload = component_uninstall_start(
                component,
                dry_run=body.get("dry_run") is True,
                sudo_password=body.get("sudo_password"),
            )
            self.send_json(code, payload)
        elif path == "/api/system/reboot":
            self.handle_system_reboot(body)
        elif path == "/api/system/shutdown":
            self.handle_system_shutdown(body)
        elif path == "/api/system/update":
            self.handle_system_update(body)
        elif path == "/api/system/rollback":
            self.handle_system_rollback(body)
        elif path == "/api/system/restart-dashboard":
            self.handle_system_restart_dashboard(body)
        elif path == "/api/system/install-required/clear":
            self.handle_system_install_required_clear(body)
        elif path == "/api/system/reset/confirm":
            self.handle_system_reset_confirm(body)
        elif path == "/api/system/reset":
            self.handle_system_reset(body)
        elif path == "/api/system/delete-ai/confirm":
            self.handle_system_delete_ai_confirm(body)
        elif path == "/api/system/delete-ai/plan":
            self.send_json(200, SYSTEM_OPS.uninstall_plan())
        elif path == "/api/system/delete-ai":
            self.handle_system_delete_ai(body)
        elif path == "/api/health/check":
            allow = body.get("allow_auto_restart", True) is not False
            res = HEALTH_MONITOR.run_check(allow_auto_restart=bool(allow))
            self.send_json(200, {**res, "check": "llama-swap"})
        elif path == "/api/health/config":
            try:
                cfg = HEALTH_MONITOR.configure(body if isinstance(body, dict) else {})
                log_event(
                    "service",
                    f"health config updated auto_restart={cfg['auto_restart']} "
                    f"threshold={cfg['fail_threshold']} interval={cfg['interval_sec']}",
                )
                self.send_json(200, {"ok": True, **cfg})
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
        elif path == "/api/health/restart":
            if not SYSTEM_RESTART_ENABLED:
                self.send_json(
                    503,
                    {"ok": False, "error": "restart disabled by DASHBOARD_RESTART_ENABLED=false"},
                )
                return
            code, payload = restart_llama_swap()
            self.send_json(code, payload)
        elif path == "/api/settings/backend":
            self.handle_settings_backend(body)
        elif path == "/api/settings/openwebui-images":
            self.handle_settings_openwebui_images(body)
        elif path == "/api/images/generate":
            self.handle_image_generate(body)
        elif path == "/api/images/interrupt":
            code, data = http_json("POST", COMFY + "/interrupt", {}, timeout=10)
            self.send_json(200 if code == 200 else 502, {"ok": code == 200, "response": data})
        elif path == "/api/images/delete":
            name = str(body.get("name") or "").strip()
            try:
                self.send_json(200, delete_image_model(name))
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/images/delete-file":
            name = str(body.get("name") or "").strip()
            try:
                self.send_json(200, delete_gallery_image(name))
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/images/components/delete":
            kind = (body.get("kind") or "").strip()
            name = str(body.get("name") or "").strip()
            try:
                self.send_json(200, delete_component(kind, name))
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/images/free":
            code, data = http_json(
                "POST",
                COMFY + "/free",
                {"unload_models": True, "free_memory": True},
                timeout=30,
            )
            self.send_json(
                200 if code == 200 else 502,
                {"ok": code == 200, "response": data, "gpu": gpu_info()},
            )
        elif path == "/api/images/sync-openwebui":
            self.handle_sync_openwebui_images()
        elif path == "/api/logs/prune":
            res = LOG_STORE.prune()
            log_event("system", f"logs pruned: removed={res.get('removed', 0)}")
            self.send_json(200, {"ok": True, **res, **LOG_STORE.stats()})
        elif path == "/api/power/sample":
            sample = POWER_SAMPLER.sample_once()
            self.send_json(200 if sample else 500, {"ok": bool(sample), "sample": sample})
        elif path == "/api/rgb":
            self.handle_rgb(body)
        elif path == "/api/keys":
            name = str(body.get("name") or "default")
            scope = "full" if body.get("scope") == "full" else "chat"
            token, info = create_api_key(name, scope)
            self.send_json(200, {"ok": True, "token": token, "key": info})
        elif path == "/api/keys/reveal":
            kid = str(body.get("id") or "").strip()
            try:
                token, info = reveal_api_key(kid)
                self.send_json(200, {"ok": True, "token": token, "key": info})
            except LookupError as e:
                self.send_json(404, {"ok": False, "error": str(e)})
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/keys/export/verify":
            if not _current_pw_ok(
                body.get("password") or body.get("admin_password") or body.get("current_password")
            ):
                log_event("api", "API keys export rejected: invalid admin password", "WARNING")
                self.send_json(
                    403,
                    {
                        "ok": False,
                        "code": "bad_admin_password",
                        "error": "รหัสผ่านบัญชีผู้ดูแลไม่ถูกต้อง",
                    },
                )
                return
            self.send_json(200, {"ok": True})
        elif path == "/api/keys/export":
            if not _current_pw_ok(
                body.get("password") or body.get("admin_password") or body.get("current_password")
            ):
                log_event("api", "API keys export rejected: invalid admin password", "WARNING")
                self.send_json(
                    403,
                    {
                        "ok": False,
                        "code": "bad_admin_password",
                        "error": "รหัสผ่านบัญชีผู้ดูแลไม่ถูกต้อง",
                    },
                )
                return
            try:
                envelope = export_api_keys(
                    body.get("file_password") or body.get("filePassword") or "",
                    body.get("iterations"),
                )
            except ApiKeysFileError as e:
                self.send_json(400, {"ok": False, "code": e.code, "error": str(e)})
                return
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
                return
            filename = "api-keys-" + time.strftime("%Y%m%d-%H%M%S") + ".json"
            log_event("api", f"exported encrypted API keys ({envelope.get('key_count', 0)} keys)")
            self.send_json(200, {"ok": True, "filename": filename, **envelope})
        elif path == "/api/keys/import":
            envelope = body.get("envelope")
            if envelope is None:
                envelope = body.get("file")
            if envelope is None:
                envelope = body.get("data")
            if envelope is None and body.get("ciphertext"):
                envelope = body
            try:
                res = import_api_keys(
                    envelope,
                    body.get("file_password")
                    or body.get("filePassword")
                    or body.get("password")
                    or "",
                )
                log_event(
                    "api",
                    f"imported API keys: added={res.get('imported', 0)} "
                    f"skipped={res.get('skipped', 0)}",
                )
                self.send_json(200, res)
            except ApiKeysFileError as e:
                self.send_json(400, {"ok": False, "code": e.code, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/keys/rotate":
            kid = str(body.get("id") or "").strip()
            try:
                token, info = rotate_api_key(kid)
                self.send_json(200, {"ok": True, "token": token, "key": info})
            except ValueError as e:
                self.send_json(404, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/keys/rename":
            kid = str(body.get("id") or "").strip()
            try:
                info = rename_api_key(kid, body.get("name"))
                log_event("api", f"renamed API key id={kid}")
                self.send_json(200, {"ok": True, "key": info})
            except LookupError as e:
                self.send_json(404, {"ok": False, "error": str(e)})
            except ValueError as e:
                self.send_json(400, {"ok": False, "error": str(e)})
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        elif path == "/api/keys/delete":
            kid = str(body.get("id") or "").strip()
            found = False
            with _state_lock:
                before = len(_gateway_state["keys"])
                _gateway_state["keys"] = [
                    k for k in _gateway_state["keys"] if k["id"] != kid
                ]
                found = len(_gateway_state["keys"]) < before
            if found:
                save_gateway_state()
            self.send_json(200 if found else 404, {"ok": found})
        elif path == "/api/keys/toggle":
            with _state_lock:
                if "api_enabled" in body:
                    _gateway_state["api_enabled"] = bool(body.get("api_enabled"))
                if "require_key" in body:
                    _gateway_state["require_key"] = bool(body.get("require_key"))
            save_gateway_state()
            self.send_json(
                200,
                {
                    "ok": True,
                    "api_enabled": _gateway_state["api_enabled"],
                    "require_key": _gateway_state["require_key"],
                },
            )
        elif path == "/api/usage/clear":
            try:
                with _usage_lock:
                    open(USAGE_FILE, "w", encoding="utf-8").close()
                self.send_json(200, {"ok": True})
            except Exception as e:
                self.send_json(500, {"error": str(e)})
        elif path == "/api/disk/clear-cache":
            try:
                res = clear_cache_temp()
                log_event(
                    "api",
                    "cleared cache/temp: "
                    f"{res['removed_files']} files, freed {res['freed_bytes']} bytes",
                )
                self.send_json(200, res)
            except Exception as e:
                self.send_json(500, {"ok": False, "error": str(e)})
        # ---- API gateway endpoints ----
        elif path == "/v1/chat/completions":
            ok, key_info = self.gateway_auth("chat")
            if not ok:
                return
            payload = body if isinstance(body, dict) else {}
            payload.setdefault("stream", False)
            route = model_backend_route(str(payload.get("model") or "").strip())
            if not route.get("ok"):
                self.send_json(
                    int(route.get("status") or 503),
                    model_route_error_payload(route),
                )
                return
            # Keep the OpenAI-compatible upstream model id aligned with any
            # Strata native alias that resolved this request.
            if route.get("model") and str(payload.get("model") or "").strip() != route.get("model"):
                payload["model"] = route.get("model")
            if payload.get("stream"):
                payload.setdefault("stream_options", {})
                payload["stream_options"]["include_usage"] = True
                self.proxy_stream(
                    "/v1/chat/completions",
                    payload,
                    "api-openai",
                    "/v1/chat/completions",
                    key_info,
                    base=route.get("base"),
                )
            else:
                self.proxy_json_request(
                    "POST",
                    "/v1/chat/completions",
                    payload,
                    "api-openai",
                    "/v1/chat/completions",
                    key_info,
                    base=route.get("base"),
                )
        elif path == "/v1/completions":
            ok, key_info = self.gateway_auth("chat")
            if not ok:
                return
            payload = body if isinstance(body, dict) else {}
            payload.setdefault("stream", False)
            route = model_backend_route(str(payload.get("model") or "").strip())
            if not route.get("ok"):
                self.send_json(
                    int(route.get("status") or 503),
                    model_route_error_payload(route),
                )
                return
            if route.get("model") and str(payload.get("model") or "").strip() != route.get("model"):
                payload["model"] = route.get("model")
            if payload.get("stream"):
                payload.setdefault("stream_options", {})
                payload["stream_options"]["include_usage"] = True
                self.proxy_stream(
                    "/v1/completions",
                    payload,
                    "api-openai",
                    path,
                    key_info,
                    base=route.get("base"),
                )
            else:
                self.proxy_json_request(
                    "POST",
                    "/v1/completions",
                    payload,
                    "api-openai",
                    path,
                    key_info,
                    base=route.get("base"),
                )
        elif path == "/v1/embeddings":
            ok, key_info = self.gateway_auth("chat")
            if not ok:
                return
            payload = body if isinstance(body, dict) else {}
            route = model_backend_route(str(payload.get("model") or "").strip())
            if not route.get("ok"):
                self.send_json(
                    int(route.get("status") or 503),
                    model_route_error_payload(route),
                )
                return
            if route.get("model") and str(payload.get("model") or "").strip() != route.get("model"):
                payload["model"] = route.get("model")
            self.proxy_json_request(
                "POST",
                "/v1/embeddings",
                payload,
                "api-openai",
                path,
                key_info,
                base=route.get("base"),
            )
        elif path == "/api/v1/chat":
            ok, _key_info = self.gateway_auth("chat")
            if not ok:
                return
            self.send_json(
                410,
                {
                    "error": "API แชท /api/v1/chat แบบเดิมถูกยกเลิกแล้ว — ใช้ POST /v1/chat/completions (OpenAI-compatible) แทน"
                },
            )
        elif path in (
            "/api/v1/models/load",
            "/api/v1/models/unload",
            "/api/v1/models/download",
        ) or path.startswith("/api/v1/models/download/status/"):
            ok, _key_info = self.gateway_auth("full")
            if not ok:
                return
            self.send_json(
                410,
                {
                    "error": "API โมเดลแบบเดิมถูกยกเลิกแล้ว — llama-swap โหลด/unload โมเดลอัตโนมัติผ่าน /v1/chat/completions"
                },
            )
        else:
            self.send_json(404, {"error": "not found"})

    def handle_model_settings(self, body):
        model = (body.get("model") or "").strip()
        if not model:
            self.send_json(400, {"ok": False, "error": "model is required"})
            return
        try:
            operation = body.get("operation")
            load = body.get("load")
            aux = body.get("aux")
            has_aux = "aux" in body
            backend = body.get("backend")
            strata_port = body.get("strata_port")
            has_profile = "strata_profile" in body
            strata_profile = body.get("strata_profile") if has_profile else None
            if has_profile and strata_profile is None:
                strata_profile = ""
            has_backend = (
                backend is not None or strata_port is not None or has_profile
            )
            if body.get("reset_operation") is True:
                cfg0, cfg_path0 = read_model_config(model)
                cfg0["operation"] = {"fields": []}
                write_json(cfg_path0, cfg0)
            if operation is not None and not isinstance(operation, dict):
                raise ValueError("operation must be an object")
            if load is not None and not isinstance(load, dict):
                raise ValueError("load must be an object")
            if has_aux and aux is not None and not isinstance(aux, dict):
                raise ValueError("aux must be an object")
            if (
                body.get("reset_operation") is not True
                and operation is None
                and load is None
                and not has_aux
                and not has_backend
            ):
                raise ValueError(
                    "operation, load, aux, backend, strata_port or strata_profile is required"
                )
            if operation is not None:
                write_model_operation_config(model, operation)
            resync_result = None
            if has_aux:
                write_model_aux_config(model, aux or {})
                if body.get("resync", True) is not False:
                    resync_result = resync_llama_swap(
                        reason=f"model-settings-aux:{model}"
                    )
            if load is not None:
                cleaned_load = validate_load_fields(load)
                write_model_load_config(model, cleaned_load)
                if body.get("resync", True) is not False:
                    resync_result = resync_llama_swap(
                        reason=f"model-settings:{model}"
                    )
            if has_backend:
                # Backend selection is stored per model and never resyncs/restarts
                # llama-swap; Strata runs separately on its own --port.
                update_model_backend_config(
                    model,
                    backend=backend,
                    strata_port=strata_port,
                    strata_profile=strata_profile if has_profile else None,
                )
            cfg, cfg_path = read_model_config(model)
            reg_m = _strata_model_registry_meta(model)
            prov = _strata_auto_provision(model, cfg, reg_m, trigger="settings_post")
            if prov.get("status") == "provisioned":
                cfg, cfg_path = read_model_config(model)
            stored_load = _fields_to_dict(cfg.get("load"))
            defaults = load_defaults_for_model(model)
            effective_load = {**defaults, **stored_load}
            backend_info = model_backend_info(model, cfg, reg_m)
            resp = {
                "ok": True,
                "model": model,
                "path": cfg_path,
                "config": cfg,
                "operation": _fields_to_dict(cfg.get("operation")),
                "load": stored_load,
                "load_defaults": defaults,
                "effective_load": effective_load,
                "context_length": reg_m.get("context_length"),
                "max_context_length": reg_m.get("max_context_length"),
                "default_context_length": reg_m.get("default_context_length")
                or defaults.get("context_length"),
                "flags": reg_m.get("flags"),
                "default_flags": reg_m.get("default_flags") or reg_m.get("flags"),
                "load_customized": (
                    bool(reg_m.get("load_customized"))
                    if "load_customized" in reg_m
                    else bool(stored_load)
                ),
                "backend": backend_info["backend"],
                "strata_port": backend_info["strata_port"],
                "strata_profile": backend_info.get("strata_profile") or "",
                "strata_profile_resolved": backend_info.get("strata_profile_resolved"),
                "strata_profile_error": backend_info.get("strata_profile_error"),
                "strata_resources": backend_info.get("strata_resources"),
                "strata_assets": backend_info.get("strata_assets"),
                "backend_capabilities": backend_info,
                "strata_provision": prov,
                **_aux_response_fields(model, reg_m),
            }
            if resync_result is not None:
                resp["resync"] = resync_result
            self.send_json(200, resp)
        except ValueError as e:
            self.send_json(400, {"ok": False, "error": str(e)})
        except Exception as e:
            self.send_json(500, {"ok": False, "error": str(e)})

    def handle_strata_stop(self, body):
        body = body if isinstance(body, dict) else {}
        only_model = None
        if body.get("all") is not True:
            only_model = str(body.get("model") or "").strip() or None
        res = strata_stop_managed(reason="api-stop", only_model=only_model)
        code = 200 if res.get("ok") else 502
        self.send_json(code, res)

    def handle_load(self, body):
        """Load a model: llama-swap auto-load probe or managed Strata start."""
        model = str((body or {}).get("model") or "").strip()
        if not model:
            self.send_json(400, {"ok": False, "error": "model is required"})
            return
        reg_m = registry_model(model)
        if not reg_m and str(model).startswith("strata-"):
            native_cand = _strata_native_registry_model(model)
            if native_cand:
                reg_m = _strata_native_model_meta(native_cand)
        if not reg_m:
            self.send_json(
                404,
                {
                    "ok": False,
                    "model": model,
                    "error": "ไม่พบโมเดลนี้ใน registry ของ llama-swap — กด Resync หรือตรวจสอบชื่อโมเดล",
                },
            )
            return
        if reg_m.get("sharded") and not reg_m.get("shard_complete", True):
            missing = reg_m.get("shard_missing") or []
            self.send_json(
                409,
                {
                    "ok": False,
                    "model": model,
                    "backend": "llama-swap",
                    "method": "llama-swap-auto-load",
                    "error": (
                        f"ชุดไฟล์ GGUF แบบแบ่งส่วนยังไม่ครบ (ขาด {len(missing)} ส่วน: "
                        + ", ".join(str(x) for x in missing)
                        + ") — ดาวน์โหลดส่วนที่ขาดให้ครบก่อนโหลด"
                    ),
                    "sharded": True,
                    "shard_count": reg_m.get("shard_count"),
                    "shard_missing": missing,
                    "shard_complete": False,
                },
            )
            return
        try:
            cfg_m, _cfg_m_path = read_model_config(model)
        except Exception:
            cfg_m = {"backend": "llama-swap", "strata_port": STRATA_PORT}
        native_model = _strata_is_native(model, reg_m) or _strata_is_native(model, cfg_m)
        if cfg_m.get("backend") == "strata":
            started = time.time()
            plan = strata_serve_plan(model, cfg_m)
            arch = "strata-native" if native_model else reg_m.get("architecture")
            if not native_model and arch not in STRATA_ARCH_SET:
                self.send_json(
                    409,
                    {
                        "ok": False,
                        "backend": "strata",
                        "method": "strata-serve",
                        "model": model,
                        "status": 409,
                        "port": plan["port"],
                        "url": plan["url"],
                        "state": "error",
                        "error": (
                            "Strata ไม่รองรับสถาปัตยกรรมของโมเดลนี้"
                            f" ({arch or 'unknown'}) — รองรับเฉพาะ "
                            + ", ".join(STRATA_SUPPORTED_ARCHS)
                        ),
                    },
                )
                return
            res = strata_start_managed(model, cfg_m, plan, unload_llama=True)
            elapsed = round(time.time() - started, 3)
            if not res.get("ok"):
                status = int(res.get("status") or 502)
                err = res.get("error") or "เริ่ม Strata ไม่สำเร็จ"
                log_event(
                    "model",
                    f"strata load failed model={model} status={status} error={err[:200]}",
                    "ERROR",
                )
                self.send_json(
                    status,
                    {
                        "ok": False,
                        "backend": "strata",
                        "method": "strata-serve",
                        "model": model,
                        "status": status,
                        "state": res.get("state") or "error",
                        "running": False,
                        "managed": bool(res.get("managed")),
                        "external": bool(res.get("external")),
                        "pid": res.get("pid"),
                        "port": res.get("port") or plan["port"],
                        "configured_port": res.get("configured_port") or plan["port"],
                        "fallback_port": res.get("fallback_port"),
                        "url": res.get("url") or plan["url"],
                        "profile": res.get("profile") or plan.get("profile"),
                        "profile_ok": res.get("profile_ok", plan.get("profile_ok")),
                        "profile_error": res.get("profile_error", plan.get("profile_error")),
                        "profile_source": res.get("profile_source", plan.get("profile_source")),
                        "profile_kind": res.get("profile_kind", plan.get("profile_kind")),
                        "profile_resolved_path": res.get(
                            "profile_resolved_path", plan.get("profile_resolved_path")
                        ),
                        "profiles_searched": res.get(
                            "profiles_searched", plan.get("profiles_searched") or []
                        ),
                        "command": res.get("command") or plan.get("command"),
                        "note": res.get("note"),
                        "error": err,
                        "elapsed_seconds": elapsed,
                        "llama_swap_unload": res.get("llama_swap_unload"),
                        "stopped_previous": res.get("stopped_previous"),
                        "log_tail": res.get("log_tail")
                        or (res.get("runtime") or {}).get("log_tail")
                        or [],
                        "runtime": res.get("runtime"),
                        **(
                            {"strata_provision": res.get("strata_provision")}
                            if res.get("strata_provision") is not None
                            else {}
                        ),
                    },
                )
                return
            invalidate_status_cache()
            log_event(
                "model",
                f"strata loaded model={model} port={res.get('port')} "
                f"pid={res.get('pid')} managed={res.get('managed')} elapsed={elapsed}s",
            )
            self.send_json(
                200,
                {
                    "ok": True,
                    "backend": "strata",
                    "method": "strata-serve",
                    "model": model,
                    "display_name": reg_m.get("display_name") or model,
                    "architecture": arch,
                    "state": "running",
                    "running": True,
                    "managed": bool(res.get("managed")),
                    "external": bool(res.get("external")),
                    "started": bool(res.get("started")),
                    "already_running": bool(res.get("already_running")),
                    "pid": res.get("pid"),
                    "port": res.get("port"),
                    "configured_port": res.get("configured_port") or plan["port"],
                    "fallback_port": res.get("fallback_port"),
                    "url": res.get("url") or plan["url"],
                    "profile": res.get("profile") or plan.get("profile"),
                    "profile_ok": res.get("profile_ok", plan.get("profile_ok")),
                    "profile_error": res.get(
                        "profile_error", plan.get("profile_error")
                    ),
                    "profile_source": res.get(
                        "profile_source", plan.get("profile_source")
                    ),
                    "profile_kind": res.get(
                        "profile_kind", plan.get("profile_kind")
                    ),
                    "profile_resolved_path": res.get(
                        "profile_resolved_path", plan.get("profile_resolved_path")
                    ),
                    "profiles_searched": res.get(
                        "profiles_searched", plan.get("profiles_searched") or []
                    ),
                    "command": res.get("command") or plan.get("command"),
                    "context_length": res.get("context_length"),
                    "note": res.get("note"),
                    "elapsed_seconds": elapsed,
                    "startup_seconds": res.get("startup_seconds"),
                    "llama_swap_unload": res.get("llama_swap_unload"),
                    "stopped_previous": res.get("stopped_previous"),
                    "log_tail": res.get("log_tail") or [],
                    "runtime": res.get("runtime"),
                    **(
                        {"strata_provision": res.get("strata_provision")}
                        if res.get("strata_provision") is not None
                        else {}
                    ),
                },
            )
            return
        strata_stop = _strata_stop_for_llama_route(reason="load-llama-swap")
        strata_extra = {"strata_stop": strata_stop} if strata_stop is not None else {}
        started = time.time()
        code, data = llama_api(
            "POST",
            "/v1/chat/completions",
            {
                "model": model,
                "messages": [{"role": "user", "content": "Reply with OK."}],
                "max_tokens": 1,
                "temperature": 0,
                "stream": False,
            },
            timeout=900,
        )
        elapsed = round(time.time() - started, 3)
        ok = code == 200 and isinstance(data, dict) and not data.get("error")
        if not ok:
            err = None
            if isinstance(data, dict):
                e = data.get("error")
                if isinstance(e, dict):
                    err = e.get("message") or json.dumps(e, ensure_ascii=False)
                elif e:
                    err = str(e)
                elif data.get("raw"):
                    err = str(data.get("raw"))[:500]
            err = (err or f"llama-swap HTTP {code}")[:500]
            log_event("model", f"load failed model={model} status={code} error={err[:200]}", "ERROR")
            self.send_json(
                502,
                {
                    "ok": False,
                    "method": "llama-swap-auto-load",
                    "model": model,
                    "error": err,
                    "status": code,
                    "elapsed_seconds": elapsed,
                    **strata_extra,
                },
            )
            return
        _rcode, running, _raw = llama_running(timeout=5)
        invalidate_status_cache()
        log_event("model", f"loaded model={model} elapsed={elapsed}s")
        # Record the automatic load probe with internal=true; aggregate_usage
        # excludes it from Requests/Tokens/tok-s/Usage UI.
        try:
            vm = _extract_openai_metrics(
                data.get("usage") if isinstance(data, dict) else None,
                data.get("timings") if isinstance(data, dict) else None,
            )
            log_usage(
                {
                    "model": model,
                    "source": "internal-load-probe",
                    "endpoint": "/v1/chat/completions",
                    "input_tokens": vm["input_tokens"],
                    "output_tokens": vm["output_tokens"],
                    "predicted_n": vm["predicted_n"],
                    "predicted_ms": vm["predicted_ms"],
                    "tps": round(vm["tps"], 2) if vm["tps"] else None,
                    "ttft": round(vm["prompt_ms"] / 1000.0, 3)
                    if vm["prompt_ms"] > 0
                    else None,
                    "load_time": None,
                    "total_time": elapsed,
                    "status": "ok",
                    "key_id": None,
                    "key_name": "load-probe",
                    "key_scope": "internal",
                    "stream": False,
                    "internal": True,
                }
            )
        except Exception:
            pass
        self.send_json(
            200,
            {
                "ok": True,
                "method": "llama-swap-auto-load",
                "model": model,
                "display_name": reg_m.get("display_name") or model,
                "context_length": reg_m.get("context_length"),
                "max_context_length": reg_m.get("max_context_length"),
                "flags": reg_m.get("flags"),
                "params_string": reg_m.get("params_string"),
                "quantization": (reg_m.get("quantization") or {}).get("name")
                or reg_m.get("quant"),
                "elapsed_seconds": elapsed,
                "running": running,
                "gpu": gpu_info(),
                **strata_extra,
            },
        )

    def handle_unload(self, body):
        inst = str(
            (body or {}).get("instance_id")
            or (body or {}).get("model")
            or (body or {}).get("id")
            or ""
        ).strip()
        if not inst:
            self.send_json(400, {"ok": False, "error": "instance_id or model is required"})
            return
        try:
            cfg_u, _cfg_u_path = read_model_config(inst)
        except Exception:
            cfg_u = {}
        snap = strata_runtime_snapshot()
        cfg_strata = cfg_u.get("backend") == "strata"
        managed_holds = bool(
            snap.get("managed") and str(snap.get("model") or "") == inst
        )
        if cfg_strata or managed_holds:
            stop_res = strata_stop_managed(reason="unload", only_model=inst)
            try:
                cfg_port = int(cfg_u.get("strata_port") or STRATA_PORT)
            except Exception:
                cfg_port = STRATA_PORT
            if not (1 <= cfg_port <= 65535):
                cfg_port = STRATA_PORT
            probe_external = False
            ext_port = stop_res.get("port") or cfg_port
            if (
                cfg_strata
                and not stop_res.get("stopped")
                and not stop_res.get("external")
            ):
                purl = strata_url_for_port(cfg_port)
                probe = strata_probe(purl, timeout=0.8)
                if (
                    probe.get("strata")
                    and probe.get("healthy")
                    and _strata_model_match(inst, probe.get("data"))
                ):
                    probe_external = True
                    ext_port = cfg_port
            note = stop_res.get("note")
            if probe_external:
                note = "Strata ที่รันอยู่เป็นโปรเซสภายนอก — Dashboard จะไม่หยุดให้"
            stopped = bool(stop_res.get("stopped"))
            external = bool(stop_res.get("external") or probe_external)
            state = (
                "running"
                if external
                else (stop_res.get("state") or "stopped")
            )
            log_event(
                "model",
                f"unload strata model={inst} stopped={stopped} external={external} "
                f"state={state} skipped={bool(stop_res.get('skipped'))}",
            )
            self.send_json(
                200,
                {
                    "ok": True,
                    "backend": "strata",
                    "model": inst,
                    "stopped": stopped,
                    "skipped": bool(stop_res.get("skipped")) and not stopped,
                    "already_stopped": bool(stop_res.get("already_stopped")) and not stopped,
                    "external": external,
                    "state": state,
                    "pid": stop_res.get("pid") if stopped else None,
                    "port": int(ext_port) if ext_port else cfg_port,
                    "configured_port": stop_res.get("configured_port") or cfg_port,
                    "fallback_port": stop_res.get("fallback_port"),
                    "url": strata_url_for_port(ext_port or cfg_port),
                    "running": [],
                    "note": note,
                    "strata": stop_res,
                },
            )
            return
        strata_stop = None
        if snap.get("managed") and str(snap.get("model") or "") == inst:
            strata_stop = strata_stop_managed(reason="unload", only_model=inst)
        strata_extra = {"strata_stop": strata_stop} if strata_stop is not None else {}
        started = time.time()
        code, data = llama_api(
            "POST",
            "/api/models/unload/" + quote(inst, safe=""),
            {},
            timeout=120,
        )
        ok = code in (200, 204)
        if not ok:
            err = data.get("error") if isinstance(data, dict) else None
            if not err and isinstance(data, dict):
                err = data.get("msg") or data.get("raw")
            self.send_json(
                502,
                {
                    "ok": False,
                    "model": inst,
                    "status": code,
                    "error": str(err or f"llama-swap HTTP {code}")[:400],
                    "elapsed_seconds": round(time.time() - started, 3),
                    **strata_extra,
                },
            )
            return
        _rcode, running, _raw = llama_running(timeout=5)
        invalidate_status_cache()
        self.send_json(
            200,
            {
                "ok": True,
                "model": inst,
                "status": code,
                "response": data,
                "elapsed_seconds": round(time.time() - started, 3),
                "running": running,
                "gpu": gpu_info(),
                **strata_extra,
            },
        )

    def handle_rgb(self, body):
        on = bool(body.get("on"))
        color = (body.get("color") or ("FFF1D6" if on else "000000")).strip().lstrip("#").upper()
        if not re.fullmatch(r"[0-9A-F]{6}", color):
            self.send_json(400, {"ok": False, "error": "color must be 6 hex digits"})
            return
        results = []
        for idx, mode in ((0, "Direct"), (1, "Direct"), (2, "Static")):
            try:
                p = run_openrgb(
                    ["-d", str(idx), "-m", mode, "-c", color], timeout=30
                )
                results.append(
                    {
                        "device": idx,
                        "ok": p.returncode == 0,
                        "output": ANSI.sub(
                            "", (p.stdout or "") + (p.stderr or "")
                        ).strip()[-400:],
                    }
                )
            except Exception as e:
                results.append({"device": idx, "ok": False, "output": str(e)})
        self.send_json(
            200,
            {
                "ok": any(r["ok"] for r in results),
                "on": on,
                "color": color,
                "results": results,
                "devices": rgb_devices(),
            },
        )

    def handle_download(self, body):
        self.send_json(
            410,
            {
                "ok": False,
                "error": "API ดาวน์โหลดโมเดลเดิมถูกยกเลิกแล้ว — ใช้ Downloads (Hugging Face/URL) หรือวางไฟล์ .gguf ใน ~/.local/share/arch-local-ai/models แล้วกด Resync",
            },
        )

    def handle_service_restart(self):
        """Restart llama-swap (system service via sudoers, else user fallback)."""
        code, payload = restart_llama_swap()
        self.send_json(code, payload)

    def comfy_service_status(self):
        env = {**os.environ, "HOME": HOME}

        def run(args, timeout=8):
            try:
                p = subprocess.run(
                    args,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    env=env,
                    stdin=subprocess.DEVNULL,
                )
                return (p.stdout or "").strip()
            except Exception as e:
                return f"error: {e}"

        active = run(["systemctl", "--user", "is-active", "comfyui.service"])
        enabled = run(["systemctl", "--user", "is-enabled", "comfyui.service"])
        code, stats = http_json("GET", COMFY + "/system_stats", timeout=3)
        ready = code == 200
        return {
            "ok": True,
            "service": "comfyui",
            "active": active == "active",
            "enabled": enabled == "enabled",
            "ready": ready,
            "http_status": code,
            "url": COMFY,
            "system_stats": stats if ready and isinstance(stats, dict) else None,
        }

    def handle_comfy_service(self, action):
        action = str(action or "").strip().lower()
        if action not in ("start", "stop", "restart"):
            self.send_json(400, {"ok": False, "error": "action must be start/stop/restart"})
            return
        env = {**os.environ, "HOME": HOME}
        try:
            p = subprocess.run(
                ["systemctl", "--user", action, "comfyui.service"],
                capture_output=True,
                text=True,
                timeout=90,
                env=env,
                stdin=subprocess.DEVNULL,
            )
            out = ANSI.sub("", (p.stdout or "") + (p.stderr or "")).strip()
            cmd_ok = p.returncode == 0
            ready = False
            active = False
            if cmd_ok and action in ("start", "restart"):
                deadline = time.time() + 75
                while time.time() < deadline:
                    c, _d = http_json("GET", COMFY + "/system_stats", timeout=3)
                    if c == 200:
                        ready = True
                        active = True
                        break
                    st = subprocess.run(
                        ["systemctl", "--user", "is-active", "comfyui.service"],
                        capture_output=True,
                        text=True,
                        timeout=8,
                        env=env,
                        stdin=subprocess.DEVNULL,
                    )
                    if (st.stdout or "").strip() in ("failed", "inactive"):
                        # One more HTTP check in case the unit is Type=simple.
                        c2, _d2 = http_json("GET", COMFY + "/system_stats", timeout=2)
                        if c2 == 200:
                            ready = True
                            active = True
                        break
                    time.sleep(1.5)
            elif cmd_ok and action == "stop":
                deadline = time.time() + 20
                while time.time() < deadline:
                    st = subprocess.run(
                        ["systemctl", "--user", "is-active", "comfyui.service"],
                        capture_output=True,
                        text=True,
                        timeout=8,
                        env=env,
                        stdin=subprocess.DEVNULL,
                    )
                    c, _d = http_json("GET", COMFY + "/system_stats", timeout=2)
                    if (st.stdout or "").strip() != "active" and c != 200:
                        active = False
                        ready = False
                        break
                    time.sleep(1)
            status = self.comfy_service_status()
            active = bool(status.get("active"))
            ready = bool(status.get("ready"))
            ok = cmd_ok and (
                (action == "stop" and not ready) or (action in ("start", "restart") and ready)
            )
            payload = {
                "ok": ok,
                "action": action,
                "service": "comfyui",
                "ready": ready,
                "active": active,
                "url": COMFY,
                "output": out[-2000:],
                "status": status,
            }
            if not ok:
                payload["error"] = (
                    f"ComfyUI {action} ไม่สำเร็จหรือยังไม่พร้อม (ready={ready}, active={active})"
                )
            self.send_json(200 if ok else 500, payload)
        except subprocess.TimeoutExpired:
            self.send_json(504, {"ok": False, "action": action, "error": "ComfyUI operation timed out"})
        except Exception as e:
            self.send_json(500, {"ok": False, "action": action, "error": str(e)})

    def handle_system_update(self, body):
        body = body if isinstance(body, dict) else {}
        if body.get("confirm") is not True or str(body.get("phrase") or "") != "UPDATE":
            self.send_json(
                400,
                {
                    "ok": False,
                    "error": "ต้องยืนยันการอัปเดตด้วย confirm: true และพิมพ์ UPDATE",
                    "requires": {"confirm": True, "phrase": "UPDATE"},
                },
            )
            return
        restart_dashboard = body.get("restart_dashboard", True) is not False
        lock = core.pacman_lock_info()
        if lock.get("locked"):
            log_event("error", "system update rejected: pacman db lock present", "ERROR")
            self.send_json(
                409,
                {
                    "ok": False,
                    "error": core.pacman_lock_error(lock),
                    "pacman_locked": True,
                    "pacman_lock_path": lock.get("path"),
                },
            )
            return
        try:
            res = SYSTEM_OPS.update(restart=bool(body.get("restart", True)))
            if res.get("updated"):
                if restart_dashboard:
                    # Dashboard restart is the final detached step, after git
                    # update/backup/optional service restart all completed.
                    res["dashboard_restart"] = schedule_dashboard_restart(
                        delay=1.0, reason="update"
                    )
                else:
                    res["dashboard_restart"] = {
                        "ok": True,
                        "scheduled": False,
                        "reason": "disabled",
                        "service": DASHBOARD_SERVICE_NAME,
                        "server_pid": os.getpid(),
                    }
                if res.get("needs_install"):
                    log_event(
                        "system",
                        "system-level files changed; ./install.sh recommended: "
                        + ", ".join(res.get("needs_install_files") or []),
                        "WARNING",
                    )
            self.send_json(200, res)
        except ValueError as e:
            log_event("error", f"system update rejected: {e}", "ERROR")
            self.send_json(400, {"ok": False, "error": str(e)})
        except Exception as e:
            log_event("error", f"system update failed: {e}", "ERROR")
            self.send_json(500, {"ok": False, "error": str(e)})

    def handle_system_rollback(self, body):
        body = body if isinstance(body, dict) else {}
        if body.get("confirm") is not True or str(body.get("phrase") or "") != "ROLLBACK":
            self.send_json(
                400,
                {
                    "ok": False,
                    "error": "ต้องยืนยันการ rollback ด้วย confirm: true และพิมพ์ ROLLBACK",
                    "requires": {"confirm": True, "phrase": "ROLLBACK"},
                },
            )
            return
        target = body.get("target") or body.get("tag") or body.get("commit")
        restore_state = body.get("restore_state", True) is not False
        restart_dashboard = body.get("restart_dashboard", True) is not False
        try:
            res = SYSTEM_OPS.rollback(
                str(target) if target else None,
                restart=bool(body.get("restart", True)),
                restore_state=restore_state,
            )
            if res.get("rolled_back"):
                if restart_dashboard:
                    res["dashboard_restart"] = schedule_dashboard_restart(
                        delay=1.0, reason="rollback"
                    )
                else:
                    res["dashboard_restart"] = {
                        "ok": True,
                        "scheduled": False,
                        "reason": "disabled",
                        "service": DASHBOARD_SERVICE_NAME,
                        "server_pid": os.getpid(),
                    }
                if res.get("needs_install"):
                    log_event(
                        "system",
                        "rollback changed system-level files; ./install.sh recommended: "
                        + ", ".join(res.get("needs_install_files") or []),
                        "WARNING",
                    )
            self.send_json(200, res)
        except ValueError as e:
            log_event("error", f"system rollback rejected: {e}", "ERROR")
            self.send_json(400, {"ok": False, "error": str(e)})
        except Exception as e:
            log_event("error", f"system rollback failed: {e}", "ERROR")
            self.send_json(500, {"ok": False, "error": str(e)})

    def handle_system_restart_dashboard(self, body):
        info = schedule_dashboard_restart(delay=1.0, reason="manual")
        log_event(
            "system",
            f"dashboard restart requested (manual scheduled={info.get('scheduled')})",
        )
        self.send_json(200 if info.get("scheduled") else 500, info)

    def handle_system_install_required_clear(self, body):
        try:
            res = SYSTEM_OPS.clear_install_required(by="manual")
            log_event(
                "system",
                f"install-required reminder cleared manually (commit {res.get('commit_short') or '-'})",
            )
            self.send_json(200, res)
        except Exception as e:
            log_event("error", f"clear install-required failed: {e}", "ERROR")
            self.send_json(500, {"ok": False, "error": str(e)})

    def handle_system_reset_confirm(self, body):
        chal = issue_challenge("reset", "RESET AI")
        log_event("system", "reset-to-defaults challenge issued")
        self.send_json(
            200,
            {
                **chal,
                "preview": {
                    "resets": [
                        "Quick Presets -> built-in defaults",
                        "Idle auto-unload -> disabled (15 min default)",
                        "Benchmarks history -> empty",
                        "Per-model load overrides -> cleared",
                        "llama-swap config -> regenerated from defaults (resync) + restart",
                    ],
                    "kept": [
                        "login/2FA, API keys, .env, models, logs, power history, images",
                    ],
                    "backup": "state snapshot + git tag before reset",
                },
            },
        )

    def handle_system_reset(self, body):
        body = body if isinstance(body, dict) else {}
        ok, err = verify_challenge("reset", body, "RESET AI")
        if not ok:
            self.send_json(
                400,
                {
                    "ok": False,
                    "error": err,
                    "requires": {
                        "confirm": True,
                        "phrase": "RESET AI",
                        "challenge": "POST /api/system/reset/confirm first",
                    },
                },
            )
            return
        try:
            res = reset_ai_defaults()
            self.send_json(200, res)
        except Exception as e:
            log_event("error", f"reset AI defaults failed: {e}", "ERROR")
            self.send_json(500, {"ok": False, "error": str(e)})

    def handle_system_delete_ai_confirm(self, body):
        plan = SYSTEM_OPS.uninstall_plan()
        chal = issue_challenge("delete-ai", "DELETE AI")
        log_event("system", "delete-AI-system challenge issued")
        self.send_json(200, {**chal, "plan": plan})

    def handle_system_delete_ai(self, body):
        body = body if isinstance(body, dict) else {}
        ok, err = verify_challenge("delete-ai", body, "DELETE AI")
        if not ok:
            self.send_json(
                400,
                {
                    "ok": False,
                    "error": err,
                    "requires": {
                        "confirm": True,
                        "phrase": "DELETE AI",
                        "challenge": "POST /api/system/delete-ai/confirm first",
                    },
                },
            )
            return
        raw_flags = body.get("flags", body.get("options", []))
        if isinstance(raw_flags, str):
            raw_flags = [raw_flags]
        if not isinstance(raw_flags, list):
            raw_flags = []
        allowed = ("--purge-models", "--purge-repo", "--keep-dashboard", "--purge-comfyui")
        flags = []
        for f in raw_flags:
            f = str(f or "").strip()
            if not f:
                continue
            if f not in allowed:
                self.send_json(
                    400,
                    {"ok": False, "error": f"ไม่รู้จักตัวเลือก: {f}", "allowed": list(allowed)},
                )
                return
            if f not in flags:
                flags.append(f)
        try:
            res = SYSTEM_OPS.trigger_uninstall(flags)
            log_event(
                "system",
                f"delete-AI-system scheduled flags={' '.join(flags) or 'default'}",
            )
            self.send_json(202, {**res, "plan": SYSTEM_OPS.uninstall_plan()})
        except ValueError as e:
            log_event("error", f"delete-AI-system blocked: {e}", "ERROR")
            self.send_json(
                409,
                {
                    "ok": False,
                    "scheduled": False,
                    "error": str(e),
                    "plan": SYSTEM_OPS.uninstall_plan(),
                },
            )
        except Exception as e:
            log_event("error", f"delete-AI-system failed: {e}", "ERROR")
            self.send_json(500, {"ok": False, "error": str(e)})

    def handle_system_reboot(self, body):
        body = body if isinstance(body, dict) else {}
        if body.get("confirm") is not True:
            self.send_json(
                400,
                {
                    "ok": False,
                    "error": "ต้องยืนยันการรีบูต (confirm: true)",
                    "requires": {"confirm": True, "phrase": "REBOOT"},
                },
            )
            return
        if str(body.get("phrase") or "") != "REBOOT":
            self.send_json(
                400,
                {
                    "ok": False,
                    "error": "พิมพ์ REBOOT (ตัวพิมพ์ใหญ่ทั้งหมด) เพื่อยืนยันการรีบูตเครื่อง",
                    "requires": {"confirm": True, "phrase": "REBOOT"},
                },
            )
            return
        env = {**os.environ, "HOME": HOME}
        allowed = sudo_reboot_allowed(env)
        if not allowed:
            self.send_json(
                403,
                {
                    "ok": False,
                    "scheduled": False,
                    "error": (
                        "ยังไม่มีสิทธิ์สั่งรีบูตแบบไม่ต้องรหัสผ่าน — รัน "
                        f"sudo bash {os.path.join(INSTALL_ROOT, 'install-llama-swap-root.sh')} "
                        "เพื่อติดตั้ง /etc/sudoers.d/arch-ai-dashboard (อนุญาตเฉพาะ "
                        "/usr/bin/systemctl reboot, restart llama-swap.service, llama-swap-sync)"
                    ),
                    "sudoers_file": "/etc/sudoers.d/arch-ai-dashboard",
                },
            )
            return
        delay = 2.0

        def do_reboot():
            try:
                subprocess.run(
                    ["sudo", "-n", "/usr/bin/systemctl", "reboot"],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    env=env,
                    stdin=subprocess.DEVNULL,
                )
            except Exception:
                pass

        threading.Timer(delay, do_reboot).start()
        self.send_json(
            200,
            {
                "ok": True,
                "scheduled": True,
                "delay_seconds": delay,
                "message": "เครื่องจะรีบูตใน 2 วินาที",
            },
        )

    def handle_system_shutdown(self, body):
        body = body if isinstance(body, dict) else {}
        requires = {"confirm": True, "phrase": "SHUTDOWN"}
        if body.get("confirm") is not True:
            self.send_json(
                400,
                {
                    "ok": False,
                    "error": "ต้องยืนยันการปิดเครื่อง (confirm: true)",
                    "requires": requires,
                },
            )
            return
        if str(body.get("phrase") or "") != "SHUTDOWN":
            self.send_json(
                400,
                {
                    "ok": False,
                    "error": "พิมพ์ SHUTDOWN (ตัวพิมพ์ใหญ่ทั้งหมด) เพื่อยืนยันการปิดเครื่อง",
                    "requires": requires,
                },
            )
            return
        env = {**os.environ, "HOME": HOME}
        if not sudo_power_allowed("poweroff", env):
            self.send_json(
                403,
                {
                    "ok": False,
                    "scheduled": False,
                    "error": (
                        "ยังไม่มีสิทธิ์สั่งปิดเครื่องแบบไม่ต้องรหัสผ่าน — รัน "
                        "installer (stage 05) หรือเพิ่ม /usr/bin/systemctl poweroff "
                        "ใน /etc/sudoers.d/arch-ai-dashboard"
                    ),
                    "sudoers_file": "/etc/sudoers.d/arch-ai-dashboard",
                },
            )
            return
        delay = 2.0

        def do_poweroff():
            try:
                subprocess.run(
                    ["sudo", "-n", "/usr/bin/systemctl", "poweroff"],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    env=env,
                    stdin=subprocess.DEVNULL,
                )
            except Exception:
                pass

        threading.Timer(delay, do_poweroff).start()
        self.send_json(
            200,
            {
                "ok": True,
                "scheduled": True,
                "delay_seconds": delay,
                "message": "เครื่องจะปิดใน 2 วินาที",
            },
        )

    def handle_service_restart_named(self, name, action="restart"):
        env = {**os.environ, "HOME": HOME}
        try:
            if name == "open-webui":
                state = owui_container_state()
                if not state.get("installed"):
                    self.send_json(
                        404,
                        {
                            "ok": False,
                            "installed": False,
                            "running": False,
                            "status": "not_installed",
                            "error": "Open WebUI: not installed",
                        },
                    )
                    return
                act = "start" if action == "start" else "restart"
                if act == "start" and state.get("running"):
                    self.send_json(
                        200,
                        {
                            "ok": True,
                            "action": act,
                            "installed": True,
                            "running": True,
                            "healthy": True,
                            "already_running": True,
                            "status": "running",
                        },
                    )
                    return
                p = subprocess.run(
                    ["docker", act, "open-webui"],
                    capture_output=True,
                    text=True,
                    timeout=120,
                    env=env,
                )
                if p.returncode != 0:
                    self.send_json(
                        500,
                        {
                            "ok": False,
                            "action": act,
                            "installed": True,
                            "running": False,
                            "healthy": False,
                            "status": "stopped",
                            "error": f"Open WebUI: {act} failed",
                        },
                    )
                    return
                # wait for container running/healthy
                healthy = False
                running = False
                for _ in range(40):
                    st = owui_container_state()
                    running = bool(st.get("running"))
                    if running and st.get("health") == "healthy":
                        healthy = True
                        break
                    if running and not st.get("health"):
                        # Container without a healthcheck: confirm HTTP is up.
                        code, _data = http_json("GET", OPENWEBUI_URL + "/health", timeout=2)
                        if code:
                            healthy = True
                            break
                    time.sleep(2)
                ok = bool(running)
                self.send_json(
                    200 if ok else 500,
                    {
                        "ok": ok,
                        "action": act,
                        "installed": True,
                        "running": running,
                        "healthy": healthy,
                        "status": "running" if running else "stopped",
                        "error": None if ok else "Open WebUI: still stopped",
                    },
                )
                return
            p = subprocess.run(
                ["systemctl", "--user", "restart", f"{name}.service"],
                capture_output=True,
                text=True,
                timeout=90,
                env=env,
            )
            ok = p.returncode == 0
            ready = False
            if ok and name == "comfyui":
                for _ in range(30):
                    c, _d = http_json("GET", COMFY + "/system_stats", timeout=3)
                    if c == 200:
                        ready = True
                        break
                    time.sleep(1)
            self.send_json(
                200 if ok else 500,
                {
                    "ok": ok,
                    "ready": ready,
                    "output": ANSI.sub(
                        "", (p.stdout or "") + (p.stderr or "")
                    ).strip()[-2000:],
                },
            )
        except Exception as e:
            self.send_json(500, {"error": str(e)})

    def handle_settings_backend(self, body):
        """llama-swap config is generated. Allow resync; reject manual edits."""
        body = body if isinstance(body, dict) else {}
        action = str(body.get("action") or "").strip().lower()
        if action == "resync":
            res = resync_llama_swap(reason="dashboard-settings")
            if res.get("ok"):
                res["info"] = llama_swap_info()
            self.send_json(200 if res.get("ok") else 500, res)
            return
        info = llama_swap_info()
        self.send_json(
            400,
            {
                "ok": False,
                "read_only": True,
                "backend": "llama-swap",
                "error": "การตั้งค่า llama-swap ถูกสร้างจากตัวสแกนโมเดลโดยอัตโนมัติ — ใช้ action=resync เพื่อสแกน/รีโหลด config หรือ /api/service/restart เพื่อรีสตาร์ตบริการ",
                "path": info.get("config_path"),
                "actions": ["resync"],
                "info": info,
            },
        )

    def handle_settings_openwebui_images(self, body):
        stopped = _owui_stopped_payload()
        if stopped:
            self.send_json(409, stopped)
            return
        try:
            models = [m["id"] for m in list_image_models()]
            updates = {}
            if "enable" in body:
                updates[OWUI_IMAGE_FIELDS["enable"]] = bool(body.get("enable"))
            if "prompt_enable" in body:
                updates[OWUI_IMAGE_FIELDS["prompt_enable"]] = bool(
                    body.get("prompt_enable")
                )
            if "steps" in body and body.get("steps") not in (None, ""):
                try:
                    steps = int(body.get("steps"))
                except Exception:
                    raise ValueError("steps ต้องเป็นตัวเลข")
                if not 1 <= steps <= 150:
                    raise ValueError("steps ต้องอยู่ระหว่าง 1-150")
                updates[OWUI_IMAGE_FIELDS["steps"]] = steps
            else:
                steps = None
            if "size" in body and body.get("size"):
                size = str(body.get("size")).strip()
                if not re.fullmatch(r"\d{2,4}x\d{2,4}", size):
                    raise ValueError("size ต้องอยู่ในรูปแบบ 1024x1024")
                w, h = (int(x) for x in size.split("x"))
                if not (64 <= w <= 2048 and 64 <= h <= 2048):
                    raise ValueError("size ต้องอยู่ระหว่าง 64-2048")
                updates[OWUI_IMAGE_FIELDS["size"]] = size
            else:
                size = None
            if "default_model" in body:
                model = str(body.get("default_model") or "").strip()
                if model:
                    if model.startswith("comfyui-local:"):
                        model = model.split(":", 1)[1]
                    if model not in models:
                        raise ValueError(f"ไม่พบโมเดลภาพ: {model}")
                    model = f"comfyui-local:{model}"
                updates[OWUI_IMAGE_FIELDS["default_model"]] = model

            current = owui_read_image_settings()
            conns = current.get("connections") or []
            changed = False
            for conn in conns:
                if conn.get("type") != "comfyui":
                    continue
                cfg = conn.setdefault("config", {})
                if steps is not None:
                    cfg["steps"] = steps
                    changed = True
                if size:
                    cfg["size"] = size
                    changed = True
            if changed:
                updates[OWUI_IMAGE_FIELDS["connections"]] = conns

            if updates:
                owui_write_image_settings(updates)
            self.send_json(
                200,
                {
                    "ok": True,
                    "values": owui_read_image_settings(),
                    "models": models,
                    "updated_keys": len(updates),
                },
            )
        except ValueError as e:
            self.send_json(400, {"ok": False, "error": str(e)})
        except OwuiNotRunningError as e:
            self.send_json(
                409,
                {
                    **_owui_stopped_payload(),
                    "error": _clean_owui_error(e),
                },
            )
        except Exception as e:
            self.send_json(503, {"ok": False, "error": _clean_owui_error(e)})

    def handle_chat(self, qs=None):
        body = self.read_body()
        touch_activity()
        if not isinstance(body, dict):
            self.send_json(400, {"error": "JSON object body is required"})
            return
        model = str(body.get("model") or "").strip()
        if not model:
            self.send_json(400, {"error": "model is required"})
            return
        source = (qs or {}).get("source", ["playground"])[0]
        if source not in ("playground", "api-native", "api-openai"):
            source = "playground"

        # Dashboard per-model defaults (saved by the model settings modal) are
        # translated from legacy dashboard field names into OpenAI-compatible
        # sampling params, and only fill values the request did not set.
        op_defaults = {}
        try:
            cfg, _cfg_path = read_model_config(model)
            raw_op = _fields_to_dict(cfg.get("operation"))
        except Exception:
            cfg = {}
            raw_op = {}
        try:
            mapping = {
                "llm.prediction.temperature": "temperature",
                "llm.prediction.topPSampling": "top_p",
                "llm.prediction.topKSampling": "top_k",
                "llm.prediction.minPSampling": "min_p",
                "llm.prediction.repeatPenalty": "repeat_penalty",
                "llm.prediction.llama.presencePenalty": "presence_penalty",
                "llm.prediction.llama.frequencyPenalty": "frequency_penalty",
                "llm.prediction.maxPredictedTokens": "max_tokens",
                "llm.prediction.seed": "seed",
                "llm.prediction.stopStrings": "stop",
            }
            for old_key, new_key in mapping.items():
                if old_key in raw_op and raw_op[old_key] not in (None, ""):
                    op_defaults[new_key] = raw_op[old_key]
            if "llm.prediction.reasoning.enableThinking" in raw_op:
                op_defaults["_enable_thinking"] = bool(
                    raw_op["llm.prediction.reasoning.enableThinking"]
                )
            if raw_op.get("llm.prediction.systemPrompt"):
                op_defaults["_system_prompt"] = str(
                    raw_op["llm.prediction.systemPrompt"]
                )
        except Exception:
            op_defaults = {}

        messages = body.get("messages")
        clean_messages = []
        if isinstance(messages, list):
            for m in messages:
                if not isinstance(m, dict):
                    continue
                role = str(m.get("role") or "").strip()
                if role not in ("system", "user", "assistant", "tool"):
                    continue
                content = m.get("content")
                if content is None:
                    content = ""
                if not isinstance(content, (str, list)):
                    content = str(content)
                item = {"role": role, "content": content}
                if role == "assistant" and m.get("tool_calls"):
                    item["tool_calls"] = m.get("tool_calls")
                if role == "tool" and m.get("tool_call_id"):
                    item["tool_call_id"] = m.get("tool_call_id")
                clean_messages.append(item)
        elif isinstance(body.get("input"), str):
            clean_messages.append({"role": "user", "content": body["input"]})
        if not clean_messages:
            self.send_json(400, {"error": "messages (non-empty array) is required"})
            return
        system_prompt = str(
            body.get("system_prompt") or op_defaults.get("_system_prompt") or ""
        ).strip()
        if system_prompt and not any(m.get("role") == "system" for m in clean_messages):
            clean_messages.insert(0, {"role": "system", "content": system_prompt})

        payload = {
            "model": model,
            "messages": clean_messages,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        for key in (
            "temperature",
            "top_p",
            "top_k",
            "min_p",
            "repeat_penalty",
            "presence_penalty",
            "frequency_penalty",
            "seed",
            "stop",
            "max_tokens",
            "n",
            "chat_template_kwargs",
        ):
            val = body.get(key)
            if val is None or val == "":
                val = op_defaults.get(key)
            if val is not None and val != "":
                payload[key] = val
        if "max_tokens" not in payload:
            legacy_max = body.get("max_output_tokens") or body.get("max_completion_tokens")
            if legacy_max not in (None, ""):
                payload["max_tokens"] = legacy_max
        # Legacy "reasoning": "on"/"off" hint -> chat_template_kwargs.enable_thinking
        if "chat_template_kwargs" not in payload:
            reasoning = str(body.get("reasoning") or "").strip().lower()
            enable = None
            if reasoning in ("on", "true", "1", "yes"):
                enable = True
            elif reasoning in ("off", "false", "0", "no"):
                enable = False
            elif "_enable_thinking" in op_defaults:
                enable = op_defaults["_enable_thinking"]
            if enable is not None:
                payload["chat_template_kwargs"] = {"enable_thinking": enable}

        route = model_backend_route(model)
        if not route.get("ok"):
            err_obj = {
                "ok": False,
                "backend": "strata",
                "error": route.get("error") or "Strata backend unavailable",
                "state": route.get("state") or "error",
                "port": route.get("port"),
                "url": route.get("url"),
            }
            if route.get("log_tail"):
                err_obj["log_tail"] = route.get("log_tail")
            for key in (
                "profile",
                "profile_ok",
                "profile_error",
                "profile_source",
                "profile_kind",
                "profile_resolved_path",
                "profiles_searched",
                "strata_provision",
            ):
                if key in route:
                    err_obj[key] = route.get(key)
            self.send_json(
                int(route.get("status") or 503),
                err_obj,
            )
            return
        self.proxy_stream(
            "/v1/chat/completions",
            payload,
            source,
            "/v1/chat/completions",
            {"id": None, "name": None, "scope": "dashboard"},
            base=route.get("base"),
        )

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args), flush=True)


def _dashboard_sigterm_handler(signum, frame):
    try:
        cleanup_strata_on_exit(f"signal-{signum}")
    finally:
        raise SystemExit(0)


def main():
    os.makedirs(STATE_DIR, exist_ok=True)
    init_auth()
    load_gateway_state()
    load_mcp_config()
    load_power_config()
    load_presets()
    _hf_load_jobs()
    log_event("system", f"dashboard starting on {BIND}:{PORT} (log_dir={LOG_DIR})")
    if MCP_ENABLED:
        ensure_mcp_token()
        log_event(
            "system",
            "MCP read-only API enabled "
            f"(token_file={MCP_TOKEN_FILE}, source="
            f"{'env' if str(env('MCP_TOKEN', '')).strip() else 'file'})",
        )
    try:
        signal.signal(signal.SIGTERM, _dashboard_sigterm_handler)
    except Exception:
        pass
    atexit.register(cleanup_strata_on_exit)
    threading.Thread(target=idle_watchdog, daemon=True).start()
    POWER_SAMPLER.start()
    HEALTH_MONITOR.start()
    log_event("system", f"dashboard listening on http://{BIND}:{PORT}")
    os.chdir(STATIC)
    httpd = ThreadingHTTPServer((BIND, PORT), Handler)
    httpd.daemon_threads = True
    print(f"Local AI Dashboard (llama-swap) on http://{BIND}:{PORT}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            cleanup_strata_on_exit("dashboard-exit")
        except Exception:
            pass
        try:
            httpd.server_close()
        except Exception:
            pass
        POWER_SAMPLER.stop()
        HEALTH_MONITOR.stop()


if __name__ == "__main__":
    main()
