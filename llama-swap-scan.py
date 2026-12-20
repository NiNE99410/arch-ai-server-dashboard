#!/usr/bin/env python3
"""Scan GGUF model files and generate llama-swap config + dashboard registry.

Only reads model files (never deletes or moves them).  The resulting YAML is
consumed by llama-swap (one model loaded at a time) and the JSON registry is
read by the dashboard for display metadata.

Usage:
  llama-swap-scan.py [--models-root DIR] [--config OUT.yaml] [--registry OUT.json]
                     [--runtime /path/to/llama-server]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import struct
import sys
import time

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))


def _install_base() -> str:
    """Resolve the repo/install root without assuming a fixed folder name."""
    for key in ("LLAMA_SWAP_BASE_DIR", "LLAMA_SWAP_BASE"):
        val = os.environ.get(key)
        if val:
            return os.path.abspath(os.path.expanduser(val))
    try:
        with open("/etc/llama-swap/install-path", "r", encoding="utf-8") as f:
            val = f.readline().strip()
        if val:
            return os.path.abspath(os.path.expanduser(val))
    except OSError:
        pass
    return _SCRIPT_DIR


_BASE = _install_base()


def _read_env_key(path: str, key: str) -> str:
    """Read a single KEY=value from a dashboard .env-style file."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if k.startswith("export "):
                    k = k[len("export "):].strip()
                if k != key:
                    continue
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                return v
    except OSError:
        pass
    return ""


def _default_models_root() -> str:
    """Resolve models root: explicit env > dashboard/.env > installer record > default."""
    explicit = os.environ.get("LLAMA_SWAP_MODELS_ROOT") or os.environ.get("MODELS_ROOT")
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    for base in (_BASE, _SCRIPT_DIR, os.path.dirname(_SCRIPT_DIR)):
        env_file = os.path.join(base, "dashboard", ".env")
        value = _read_env_key(env_file, "MODELS_ROOT")
        if value:
            return os.path.abspath(os.path.expanduser(value))
    try:
        with open("/etc/llama-swap/models-root", "r", encoding="utf-8") as f:
            value = f.readline().strip()
        if value:
            return os.path.abspath(os.path.expanduser(value))
    except OSError:
        pass
    home = os.path.expanduser("~")
    if os.geteuid() == 0 and os.environ.get("SUDO_USER"):
        try:
            import pwd
            home = pwd.getpwnam(os.environ["SUDO_USER"]).pw_dir
        except Exception:
            pass
    return os.path.join(home, ".lmstudio", "models")


DEFAULT_ROOT = _default_models_root()
# Resolution order: explicit env > repo checkout next to this script > install
# root recorded by install-llama-swap-root.sh > system bin.
DEFAULT_RUNTIME = (
    os.environ.get("LLAMA_SWAP_RUNTIME")
    or next(
        (
            p
            for p in (
                os.path.join(_SCRIPT_DIR, "llama.cpp", "llama-server"),
                os.path.join(_BASE, "llama.cpp", "llama-server"),
                "/usr/local/bin/llama-server",
            )
            if os.path.exists(p)
        ),
        "/usr/local/bin/llama-server",
    )
)
DEFAULT_CONFIG = "/etc/llama-swap/config.yaml"
DEFAULT_REGISTRY = "/etc/llama-swap/models.json"
DEFAULT_OVERRIDES_DIR = os.environ.get("LLAMA_SWAP_OVERRIDES_DIR") or os.path.join(
    _BASE, "dashboard", "state", "model-configs"
)

FLAGS_SMALL = "-ngl 99 -fa on -ctk q8_0 -ctv q8_0 -c 16384 --jinja"
FLAGS_LARGE = "-ngl 99 -fa on -ctk q8_0 -ctv q8_0 -c 12288 --cache-reuse 256 --jinja"

# Per-model load overrides live in dashboard/state/model-configs/<model>.json
# under {"load": {"fields": [{"key": ..., "value": ...}, ...]}}.  Only values
# that differ from defaults are stored there; the scanner turns them into
# llama-server CLI flags for the generated llama-swap config.
LOAD_BOOL_KEYS = ("jinja", "mlock", "no_mmap")
LOAD_CACHE_TYPES = {
    "auto", "f32", "f16", "bf16", "q8_0", "q4_0", "q4_1", "q5_0", "q5_1", "iq4_nl"
}
LOAD_FLASH_VALUES = {"on", "off", "auto"}
DOT_LOOKALIKE_CHARS = "•·∙⋅●○◦▪▫‣⁃･・。｡．․‥"
_DOT_LOOKALIKE_TABLE = str.maketrans({ch: "." for ch in DOT_LOOKALIKE_CHARS})


def normalize_extra_flags_dots(text) -> str:
    """Replace bullet/middle-dot lookalikes with ASCII '.' in -ot regexes."""
    s = str(text or "")
    if not s or not any(ch in s for ch in DOT_LOOKALIKE_CHARS):
        return s
    return s.translate(_DOT_LOOKALIKE_TABLE)


# `--n-cpu-moe` takes a required number. Older dashboard builds could leave a
# bare flag in Extra flags, which made the generated cmd end with a duplicate
# (and value-less) `--n-cpu-moe`. Strip every occurrence and keep the last
# numeric value so build_load_flags can emit the flag exactly once.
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
    # Drop dangling / malformed tokens such as `--n-cpu-moe` or `--n-cpu-moe=`.
    s = _N_CPU_MOE_LEFTOVER_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s, last


def _coerce_int(value, lo, hi):
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        n = int(float(value)) if isinstance(value, float) and value.is_integer() else int(value)
    except Exception:
        return None
    if n < lo or n > hi:
        return None
    return n


def sanitize_load_overrides(fields: dict) -> dict:
    """Validate the dashboard's per-model load fields (invalid values ignored)."""
    clean = {}
    if not isinstance(fields, dict):
        return clean
    ranges = {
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
    for key, (lo, hi) in ranges.items():
        if key not in fields or fields[key] in (None, ""):
            continue
        n = _coerce_int(fields[key], lo, hi)
        if n is not None:
            clean[key] = n
    if "flash_attention" in fields and fields["flash_attention"] not in (None, ""):
        v = str(fields["flash_attention"]).strip().lower()
        if v in LOAD_FLASH_VALUES:
            clean["flash_attention"] = v
    for key in ("cache_type_k", "cache_type_v"):
        if key in fields and fields[key] not in (None, ""):
            v = str(fields[key]).strip().lower()
            if v in LOAD_CACHE_TYPES:
                clean[key] = v
    for key in LOAD_BOOL_KEYS:
        if key in fields and isinstance(fields[key], bool):
            clean[key] = fields[key]
    if "extra_flags" in fields and fields["extra_flags"] not in (None, ""):
        v = str(fields["extra_flags"]).strip()
        if v and len(v) <= 2000 and not re.search(r"[\x00-\x1f\x7f]", v):
            v = normalize_extra_flags_dots(v)
            v, extra_moe = strip_n_cpu_moe_flags(v)
            # An explicit value in Extra flags wins over the form field (the
            # scanner always emits it exactly once, never duplicated).
            if extra_moe is not None:
                clean["n_cpu_moe"] = max(0, min(1024, extra_moe))
            if v:
                clean["extra_flags"] = v
    return clean


def read_load_overrides(model_id: str, overrides_dir: str | None) -> dict:
    if not overrides_dir:
        return {}
    path = os.path.join(os.path.abspath(os.path.expanduser(overrides_dir)), f"{model_id}.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    load = data.get("load")
    if not isinstance(load, dict):
        return {}
    raw_fields = load.get("fields")
    fields = {}
    if isinstance(raw_fields, list):
        for item in raw_fields:
            if isinstance(item, dict) and item.get("key"):
                fields[str(item["key"])] = item.get("value")
    elif isinstance(raw_fields, dict):
        fields = dict(raw_fields)
    return sanitize_load_overrides(fields)


def default_load_settings(size_class: str, default_context: int, params_b) -> dict:
    large = size_class == "large" or (
        isinstance(params_b, (int, float)) and params_b > 14.0
    )
    return {
        "context_length": int(default_context),
        "gpu_layers": 99,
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
        "n_cpu_moe": None,
        "mlock": False,
        "no_mmap": False,
        "extra_flags": "",
    }


def build_load_flags(defaults: dict, overrides: dict) -> tuple[str, dict, dict]:
    eff = dict(defaults)
    eff.update(overrides or {})
    flags = [f"-ngl {int(eff.get('gpu_layers', 99))}"]
    fa = str(eff.get("flash_attention") or "on").strip().lower()
    if fa in LOAD_FLASH_VALUES:
        flags.append(f"-fa {fa}")
    ctk = str(eff.get("cache_type_k") or "auto").strip().lower()
    if ctk in LOAD_CACHE_TYPES and ctk != "auto":
        flags.append(f"-ctk {ctk}")
    ctv = str(eff.get("cache_type_v") or "auto").strip().lower()
    if ctv in LOAD_CACHE_TYPES and ctv != "auto":
        flags.append(f"-ctv {ctv}")
    flags.append(f"-c {int(eff.get('context_length') or 8192)}")
    cache_reuse = eff.get("cache_reuse")
    if isinstance(cache_reuse, int) and cache_reuse > 0:
        flags.append(f"--cache-reuse {cache_reuse}")
    if eff.get("batch_size") is not None:
        flags.append(f"-b {int(eff['batch_size'])}")
    if eff.get("ubatch_size") is not None:
        flags.append(f"-ub {int(eff['ubatch_size'])}")
    if eff.get("threads") is not None:
        flags.append(f"-t {int(eff['threads'])}")
    if eff.get("threads_batch") is not None:
        flags.append(f"-tb {int(eff['threads_batch'])}")
    if eff.get("parallel") is not None:
        flags.append(f"-np {int(eff['parallel'])}")
    # Extra flags may carry a (possibly duplicate/dangling) --n-cpu-moe from
    # older saved model configs. Pull it out first, then emit the effective
    # value exactly once.
    extra = str(eff.get("extra_flags") or "").strip()
    extra, extra_moe = strip_n_cpu_moe_flags(extra)
    n_cpu_moe = extra_moe if extra_moe is not None else eff.get("n_cpu_moe")
    if n_cpu_moe is not None and n_cpu_moe != "":
        try:
            flags.append(f"--n-cpu-moe {int(n_cpu_moe)}")
        except Exception:
            pass
    if eff.get("mlock"):
        flags.append("--mlock")
    if eff.get("no_mmap"):
        flags.append("--no-mmap")
    flags.append("--jinja" if eff.get("jinja", True) else "--no-jinja")
    if extra:
        flags.append(extra)
    return " ".join(flags), eff, flags

# Known parameter-count fallbacks when neither filename nor GGUF metadata
# exposes it cleanly.
PARAM_FALLBACKS = {
    "deepseek-coder-v2-lite": 16.0,
    "deepseek-coder-v2-lite-instruct": 16.0,
    "qwen2.5-sex": 3.0,
}

QUANT_RE = re.compile(
    r"(?:[._-](IQ[0-9][A-Z0-9_-]*|Q[0-9][A-Z0-9_-]*|MXFP4|NVFP4|BF16|F16|FP16|F32|Q8_0|TERNARY))$",
    re.I,
)
QUANT_ANY_RE = re.compile(
    r"(IQ[0-9][A-Z0-9_]*|Q[0-9](?:_[A-Z0-9]+)*|MXFP4|NVFP4|BF16|F16|FP16|F32|Q8_0)",
    re.I,
)

FIXED_SIZES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
META_KEYS = {
    "general.architecture",
    "general.name",
    "general.file_type",
    "general.type",
    "general.size_label",
    "general.parameter_count",
    "general.quantization_version",
}
META_SUFFIXES = (
    ".block_count",
    ".context_length",
    ".embedding_length",
    ".expert_count",
    ".expert_used_count",
    ".attention.head_count",
)

FILE_TYPE_QUANT = {
    0: "F32",
    1: "F16",
    2: "Q4_0",
    3: "Q4_1",
    7: "Q8_0",
    8: "Q5_0",
    9: "Q5_1",
    10: "Q2_K",
    11: "Q3_K_S",
    12: "Q3_K_M",
    13: "Q3_K_L",
    14: "Q4_K_S",
    15: "Q4_K_M",
    16: "Q5_K_S",
    17: "Q5_K_M",
    18: "Q6_K",
    32: "BF16",
    36: "TQ1_0",
    37: "TQ2_0",
    38: "MXFP4",
    39: "Q4_0_4_4",
}


def read_gguf_metadata(path: str) -> dict:
    """Read selected scalar metadata fields from the GGUF header safely."""
    meta: dict = {}
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"GGUF":
                return {"error": "bad magic"}
            f.read(4)  # version
            f.read(8)  # tensor count
            n_kv = struct.unpack("<Q", f.read(8))[0]

            def rstr() -> str:
                n = struct.unpack("<Q", f.read(8))[0]
                return f.read(n).decode("utf-8", "replace")

            def skip_val(t: int) -> None:
                if t in FIXED_SIZES:
                    f.seek(FIXED_SIZES[t], 1)
                elif t == 8:
                    f.seek(struct.unpack("<Q", f.read(8))[0], 1)
                elif t == 9:
                    et = struct.unpack("<I", f.read(4))[0]
                    n = struct.unpack("<Q", f.read(8))[0]
                    if et in FIXED_SIZES:
                        f.seek(FIXED_SIZES[et] * n, 1)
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
                skip_val(t)
                return None

            for _ in range(n_kv):
                key = rstr()
                typ = struct.unpack("<I", f.read(4))[0]
                if key in META_KEYS or key.endswith(META_SUFFIXES):
                    meta[key] = rval(typ)
                else:
                    skip_val(typ)
    except Exception as e:  # noqa: BLE001 - broken/huge headers should not abort scan
        meta.setdefault("error", str(e))
    return meta


def slugify(text: str) -> str:
    text = text.strip().lower()
    text = re.sub(r"[\s]+", "-", text)
    text = re.sub(r"[^a-z0-9._-]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-._")
    text = text.strip("-")
    return text or "model"


def pretty_name(text: str) -> str:
    text = text.replace("_", " ").strip()
    return text or "Model"


def is_projector(rel: str, filename: str) -> bool:
    low = (rel + "/" + filename).lower()
    return (
        "mmproj" in low
        or re.search(r"(^|[/._-])(projector|vision|audio)([/._-]|$)", low) is not None
    )


def is_image_diffusion(rel: str, filename: str, meta: dict) -> bool:
    low = (rel + "/" + filename).lower()
    if re.search(r"qwen[_-]?image|flux|sdxl|stable[-_]?diffusion|wan2|hunyuan", low):
        return True
    if meta.get("general.type") == "adapter":
        return True
    return False


def parse_params(name: str, meta: dict) -> tuple[float, str]:
    # Prefer the name/label from the filename; fall back to GGUF size_label.
    candidates = [name, str(meta.get("general.size_label") or "")]
    for cand in candidates:
        m = re.search(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*[bB](?=$|[-_.\s])", cand)
        if m:
            try:
                val = float(m.group(1))
                return val, f"{val:g}B"
            except ValueError:
                pass
        m = re.search(r"(?<![A-Za-z0-9.])([AE])(\d+(?:\.\d+)?)\s*[bB](?=$|[-_.\s])", cand)
        if m:
            try:
                val = float(m.group(2))
                return val, f"{m.group(1)}{val:g}B"
            except ValueError:
                pass
    low = name.lower()
    for key, val in PARAM_FALLBACKS.items():
        if key in low:
            return val, f"{val:g}B"
    # Fallback based on size hints (last resort).
    return 0.0, "?"


def parse_quant(filename: str, meta: dict) -> str:
    stem = os.path.splitext(filename)[0]
    m = QUANT_RE.search(stem)
    if m:
        q = m.group(1).upper().replace("-", "_")
        return q
    # look at the last quant marker anywhere in the filename
    found = QUANT_ANY_RE.findall(stem)
    if found:
        return found[-1].upper()
    ft = meta.get("general.file_type")
    if isinstance(ft, int) and ft in FILE_TYPE_QUANT:
        return FILE_TYPE_QUANT[ft]
    return "GGUF"


def parse_context(meta: dict) -> int:
    for k, v in meta.items():
        if k.endswith(".context_length") and isinstance(v, int) and v > 0:
            return v
    return 0


def build_id(rel: str, filename: str, arch_dir: str) -> str:
    """Create a short, readable, deterministic slug for each GGUF file."""
    parts = rel.replace("\\", "/").split("/")
    folder = parts[-2] if len(parts) >= 2 else ""
    stem = os.path.splitext(filename)[0]
    top = parts[0].lower() if parts else ""

    if top == "local" and folder:
        base = folder
        # "deepseek-ai.deepseek-r1-distill-qwen-7b.q4-k-m" -> keep model + quant
        if "." in base:
            first, rest = base.split(".", 1)
            if first.lower() in {
                "deepseek-ai",
                "google",
                "meta-llama",
                "microsoft",
                "qwen",
                "huihui-ai",
                "unsloth",
                "bartowski",
                "lmstudio-community",
            }:
                base = rest
    else:
        base = stem
        if re.match(r"^(ggml-)?model([-_.].*)?$", base, re.I) and folder:
            base = folder
        else:
            stripped = QUANT_RE.sub("", base)
            if stripped and stripped != base:
                base = stripped
            else:
                # e.g. "....Q4_K_S" with a dot
                stripped = re.sub(
                    r"[._-](IQ[0-9][A-Z0-9_]*|Q[0-9][A-Z0-9_]*|MXFP4|BF16|F16|FP16|F32)$",
                    "",
                    base,
                    flags=re.I,
                )
                if stripped:
                    base = stripped
    return slugify(base)


def yaml_quote(value: str) -> str:
    # JSON strings are valid YAML double-quoted scalars.
    return json.dumps(value, ensure_ascii=False)


def scan_models(
    models_root: str, runtime: str, overrides_dir: str | None = None
) -> tuple[list[dict], list[dict]]:
    root = os.path.abspath(os.path.expanduser(models_root))
    found: list[tuple[str, str, os.path.stat_result]] = []
    seen_real: set[str] = set()
    for dirpath, _dirnames, filenames in os.walk(root):
        for filename in sorted(filenames):
            if not filename.lower().endswith(".gguf"):
                continue
            link_path = os.path.join(dirpath, filename)
            if os.path.islink(link_path) and not os.path.exists(link_path):
                continue  # broken symlink
            real = os.path.realpath(link_path)
            if not os.path.isfile(real):
                continue
            if real in seen_real:
                continue
            seen_real.add(real)
            try:
                st = os.stat(real)
            except OSError:
                continue
            found.append((link_path, real, st))

    # collect valid LLM entries
    raw_entries = []
    skipped = []
    for link_path, real, st in sorted(found, key=lambda x: os.path.relpath(x[0], root).lower()):
        rel_link = os.path.relpath(link_path, root).replace("\\", "/")
        filename = os.path.basename(link_path)
        low_name = filename.lower()
        if low_name.startswith("ggml-vocab-") and low_name.endswith(".gguf"):
            skipped.append({"path": link_path, "reason": "vocab (ggml-vocab)"})
            continue
        meta = read_gguf_metadata(real)
        if is_projector(rel_link, filename):
            skipped.append({"path": link_path, "reason": "projector (mmproj)"})
            continue
        if is_image_diffusion(rel_link, filename, meta):
            skipped.append({"path": link_path, "reason": "image diffusion model"})
            continue
        if meta.get("error") == "bad magic":
            skipped.append({"path": link_path, "reason": "not a GGUF file"})
            continue
        rel = rel_link
        parts = rel.split("/")
        publisher = parts[0] if len(parts) > 1 and parts[0].lower() != "local" else (
            "local" if parts and parts[0].lower() == "local" else "local"
        )
        if parts and parts[0].lower() == "url":
            publisher = "url"
        arch = str(meta.get("general.architecture") or "")
        folder = parts[-2] if len(parts) >= 2 else ""
        base_id = build_id(rel, filename, arch)
        params_b, params_string = parse_params(filename + " " + folder, meta)
        if params_string == "?" and publisher == "local":
            params_b, params_string = parse_params(folder, meta)
        quant = parse_quant(filename, meta)
        max_ctx = parse_context(meta)
        context = 12288 if params_b > 14.0 else 16384
        if max_ctx and context > max_ctx:
            context = max_ctx
        size_class = "small" if (params_b > 0 and params_b <= 14.0) else "large"
        default_load = default_load_settings(size_class, context, params_b)
        default_flags, _eff, _parts = build_load_flags(default_load, {})
        flags = default_flags
        display_name = pretty_name(folder if publisher == "local" and folder else os.path.splitext(filename)[0])
        raw_entries.append(
            {
                "id": base_id,
                "display_name": display_name,
                "publisher": publisher or "local",
                "path": real,
                "link_path": link_path,
                "rel_path": rel,
                "is_symlink": os.path.islink(link_path),
                "size_bytes": int(st.st_size),
                "params_b": params_b,
                "params_string": params_string,
                "quant": quant,
                "quantization": {"name": quant, "level": quant},
                "max_context_length": max_ctx or context,
                "context_length": context,
                "default_context_length": context,
                "size_class": size_class,
                "flags": flags,
                "default_flags": default_flags,
                "default_load": default_load,
                "load_overrides": {},
                "load_customized": False,
                "architecture": arch or None,
                "block_count": next((v for k, v in meta.items() if k.endswith(".block_count")), None),
                "expert_count": next((v for k, v in meta.items() if k.endswith(".expert_count")), None),
                "expert_used_count": next((v for k, v in meta.items() if k.endswith(".expert_used_count")), None),
                "general_name": meta.get("general.name"),
                "file_type": meta.get("general.file_type"),
                "size_label": meta.get("general.size_label"),
            }
        )

    # de-dupe model IDs deterministically
    used: dict[str, int] = {}
    for entry in raw_entries:
        base = entry["id"]
        count = used.get(base, 0) + 1
        used[base] = count
        if count > 1:
            entry["id"] = f"{base}-{count}"
        entry["key"] = entry["id"]

    for entry in raw_entries:
        entry["runtime"] = runtime
        entry["key"] = entry["id"]
        ov = read_load_overrides(entry["id"], overrides_dir)
        defaults = entry.get("default_load") or default_load_settings(
            entry.get("size_class") or "small",
            int(entry.get("default_context_length") or entry.get("context_length") or 8192),
            entry.get("params_b"),
        )
        eff_flags, eff_load, _parts = build_load_flags(defaults, ov)
        entry["default_context_length"] = int(
            defaults.get("context_length")
            or entry.get("default_context_length")
            or entry.get("context_length")
            or 8192
        )
        entry["default_load"] = defaults
        entry["default_flags"] = build_load_flags(defaults, {})[0]
        entry["load_overrides"] = ov
        entry["load_customized"] = bool(ov)
        entry["context_length"] = int(eff_load.get("context_length") or entry["default_context_length"])
        entry["flags"] = eff_flags
    return raw_entries, skipped


def render_yaml(models: list[dict], registry_path: str, models_root: str) -> str:
    lines = [
        "# Generated by llama-swap-scan.py — do not edit by hand.",
        f"# Source models root: {models_root}",
        f"# Registry: {registry_path}",
        f"# Models: {len(models)} (one at a time; VRAM is reclaimed on swap/unload)",
        "models:",
    ]
    for m in models:
        cmd_parts = [
            m["runtime"],
            "-m",
            m["path"],
            "--alias",
            m["id"],
            "--host",
            "127.0.0.1",
            "--port",
            "${PORT}",
        ]
        cmd = " ".join(shlex_quote(p) for p in cmd_parts) + " " + m["flags"]
        lines.append(f"  {yaml_quote(m['id'])}:")
        lines.append(f"    cmd: {yaml_quote(cmd)}")
    if not models:
        lines.append("  {}")
    lines.append("")
    return "\n".join(lines)


def shlex_quote(s: str) -> str:
    import shlex

    return shlex.quote(str(s))


def write_atomic(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--models-root", default=DEFAULT_ROOT)
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--registry", default=DEFAULT_REGISTRY)
    ap.add_argument("--runtime", default=DEFAULT_RUNTIME)
    ap.add_argument("--overrides-dir", default=DEFAULT_OVERRIDES_DIR)
    ap.add_argument("--print-json", action="store_true")
    args = ap.parse_args(argv)

    root = os.path.abspath(os.path.expanduser(args.models_root))
    if not os.path.isdir(root):
        print(f"models root not found: {root}", file=sys.stderr)
        return 1
    models, skipped = scan_models(root, args.runtime, args.overrides_dir)
    registry = {
        "generated_at": time.time(),
        "models_root": root,
        "runtime": args.runtime,
        "overrides_dir": os.path.abspath(os.path.expanduser(args.overrides_dir)) if args.overrides_dir else None,
        "config_path": args.config,
        "models": models,
        "skipped": skipped,
    }
    yaml_text = render_yaml(models, args.registry, root)
    write_atomic(args.config, yaml_text)
    write_atomic(args.registry, json.dumps(registry, ensure_ascii=False, indent=2) + "\n")
    os.chmod(args.registry, 0o644)
    os.chmod(args.config, 0o644)
    if args.print_json:
        print(json.dumps(registry, ensure_ascii=False, indent=2))
    else:
        print(f"scanned {len(models)} LLM GGUF model(s), skipped {len(skipped)} non-LLM file(s)")
        for m in models:
            print(
                f"  {m['id']:<52} {m['params_string']:>6} {m['quant']:<8} "
                f"{m['size_bytes'] / 1e9:6.2f} GB  ctx={m['context_length']} ({m['size_class']})"
            )
        print(f"config:   {args.config}")
        print(f"registry: {args.registry}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
