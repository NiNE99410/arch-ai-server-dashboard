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
import math
import os
import re
import shutil
import struct
import subprocess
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
    explicit = (
        os.environ.get("LLAMA_SWAP_MODELS_DIR")
        or os.environ.get("MODELS_DIR")
        or os.environ.get("LLAMA_SWAP_MODELS_ROOT")
        or os.environ.get("MODELS_ROOT")
    )
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    for base in (_BASE, _SCRIPT_DIR, os.path.dirname(_SCRIPT_DIR)):
        env_file = os.path.join(base, "dashboard", ".env")
        for key in ("MODELS_DIR", "MODELS_ROOT"):
            value = _read_env_key(env_file, key)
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
    return os.path.join(home, ".local", "share", "arch-local-ai", "models")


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


def _is_moe_profile(expert_count, architecture, model_name=None) -> bool:
    try:
        if int(expert_count or 0) > 0:
            return True
    except Exception:
        pass
    arch = str(architecture or "").lower()
    if re.search(
        r"(moe|mixtral|deepseek2|jamba|granitemoe|phimoe|gpt-oss|qwen\w*exp)",
        arch,
    ):
        return True
    # Some tiny/reduced GGUFs omit expert metadata; fall back to common MoE
    # naming such as Qwen3-30B-A3B or Mixtral/MoE in the filename.
    low = str(model_name or "").lower()
    return bool(
        re.search(
            r"(?:^|[-_./])(?:moe|mixtral|deepseek[-_]?v[23]|qwen\d*[-_]?moe)(?:$|[-_./])",
            low,
        )
        or re.search(r"(?:^|[-_./])a\d+(?:\.\d+)?b(?:$|[-_./])", low)
    )


# GGML KV-cache bytes per element for the cache types the dashboard supports.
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


def _scan_meta_int(meta: dict | None, key: str) -> int:
    if not isinstance(meta, dict):
        return 0
    value = meta.get(key)
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, (list, tuple)):
        vals = [
            float(v)
            for v in value
            if not isinstance(v, bool) and isinstance(v, (int, float))
        ]
        if not vals:
            return 0
        return max(0, int(round(sum(vals) / len(vals))))
    try:
        return max(0, int(float(value)))
    except Exception:
        return 0


def estimate_kv_cache_gib(
    context: int,
    meta: dict | None,
    cache_type_k: str = "q8_0",
    cache_type_v: str = "q8_0",
) -> float:
    """KV cache size from GGUF geometry (n_layer, n_head_kv, head_dim)."""
    ctx = max(128, int(context or 8192))
    bpe_k = KV_CACHE_BYTES_PER_ELEM.get(str(cache_type_k or "q8_0").lower(), 2.0)
    bpe_v = KV_CACHE_BYTES_PER_ELEM.get(str(cache_type_v or "q8_0").lower(), 2.0)
    layers = _scan_meta_int(meta, "block_count")
    embd = _scan_meta_int(meta, "embedding_length")
    heads = _scan_meta_int(meta, "head_count")
    kv_heads = _scan_meta_int(meta, "head_count_kv") or heads
    key_len = _scan_meta_int(meta, "key_length")
    val_len = _scan_meta_int(meta, "value_length")
    rope_dim = _scan_meta_int(meta, "rope_dimension_count")
    if not key_len:
        if rope_dim > 0:
            key_len = rope_dim
        elif embd > 0 and heads > 0:
            key_len = max(1, int(round(embd / float(heads))))
    if not val_len and key_len:
        val_len = key_len
    if layers > 0 and kv_heads > 0 and key_len > 0 and val_len > 0:
        bytes_per_token = layers * kv_heads * (key_len * bpe_k + val_len * bpe_v)
        return bytes_per_token * ctx / (1024 ** 3)
    legacy_factor = ((bpe_k + bpe_v) / 2.0) / KV_CACHE_BYTES_PER_ELEM["q8_0"]
    return ctx * KV_FALLBACK_GIB_PER_TOKEN_Q8 * legacy_factor


def plan_memory_offload(
    size_bytes,
    params_b=None,
    block_count=None,
    expert_count=None,
    architecture=None,
    context=8192,
    aux_overhead_gib=0.0,
    vram_budget_gib: float | None = None,
    ram_budget_gib: float | None = None,
    model_name=None,
    embedding_length=None,
    head_count=None,
    head_count_kv=None,
    key_length=None,
    value_length=None,
    rope_dimension_count=None,
    cache_type_k: str = "q8_0",
    cache_type_v: str = "q8_0",
) -> dict:
    """Pick ``-ngl`` / ``--n-cpu-moe`` defaults for 12 GB VRAM + 16 GB RAM.

    The math mirrors the dashboard's estimate: weights are scaled by 1.06,
    KV cache is computed from GGUF geometry (layers, KV heads, head dims) when
    available and falls back to ~0.00013 GiB per token for q8_0, and MoE CPU
    offload moves ~80% of the file (routed experts) to system RAM while keeping
    the resident ~20% on the GPU.  Enabled Draft/Vision companions use their
    actual file sizes when present, falling back to ~0.6 GiB each on the GPU.
    """
    try:
        size = max(0, int(size_bytes or 0))
    except Exception:
        size = 0
    size_gib = size / (1024 ** 3)
    ctx = max(128, int(context or 8192))
    if vram_budget_gib is None:
        vram_budget_gib = VRAM_BUDGET_GIB
    if ram_budget_gib is None:
        ram_budget_gib = RAM_HELPER_GIB
    aux = max(0.0, float(aux_overhead_gib or 0.0))
    try:
        blocks = int(block_count or 0)
    except Exception:
        blocks = 0
    if blocks <= 0:
        try:
            p = float(params_b or 0.0)
        except Exception:
            p = 0.0
        blocks = max(1, int(round((p if p > 0 else 7.0) * 3)))
    total_layers = blocks
    usable_vram = max(0.0, float(vram_budget_gib) - VRAM_RESERVE_GIB)
    usable_ram = max(0.0, float(ram_budget_gib) - RAM_RESERVE_GIB)
    weights_factor = 1.06
    kv_total = estimate_kv_cache_gib(
        ctx,
        {
            "block_count": blocks,
            "embedding_length": embedding_length,
            "head_count": head_count,
            "head_count_kv": head_count_kv,
            "key_length": key_length,
            "value_length": value_length,
            "rope_dimension_count": rope_dimension_count,
        },
        cache_type_k,
        cache_type_v,
    )
    result = {
        "gpu_layers": 99,
        "n_cpu_moe": None,
        "aux_overhead_gib": round(aux, 3),
        "vram_budget_gib": float(vram_budget_gib),
        "ram_budget_gib": float(ram_budget_gib),
        "moe": _is_moe_profile(expert_count, architecture, model_name),
        "offloaded": False,
        "total_layers": total_layers,
        "size_gib": round(size_gib, 3),
    }
    if size_gib <= 0:
        return result
    # Full GPU placement.
    if size_gib * weights_factor + kv_total + aux <= usable_vram:
        return result
    moe = result["moe"]
    if moe:
        resident_vram = size_gib * 0.20 * weights_factor
        experts_ram = size_gib * 0.80
        n_cpu_moe = max(1, total_layers)
        if resident_vram + kv_total + aux <= usable_vram and experts_ram <= usable_ram:
            result.update(
                {
                    "gpu_layers": 99,
                    "n_cpu_moe": n_cpu_moe,
                    "offloaded": True,
                    "mode": "cpu-moe",
                }
            )
            return result
        # Partial GPU layers alongside MoE expert offload.  Because lower
        # gpu_layers increases RAM use, fitting VRAM is the active constraint;
        # choose the maximum gpu_fraction the 12 GB card allows.
        denom = resident_vram + kv_total
        max_gf_vram = (usable_vram - aux) / denom if denom > 0 else 0.0
        gf = max(0.0, min(1.0, max_gf_vram))
        ngl = (
            99
            if gf >= 1.0
            else max(0, min(total_layers - 1, int(math.floor(gf * total_layers))))
        )
        result.update(
            {
                "gpu_layers": ngl,
                "n_cpu_moe": n_cpu_moe,
                "offloaded": True,
                "mode": "cpu-moe+ngl",
                "gpu_fraction": round(gf, 3),
            }
        )
        return result
    # Dense model: spill whole layers to system RAM until the GPU side fits.
    denom = size_gib * weights_factor + kv_total
    max_gf_vram = (usable_vram - aux) / denom if denom > 0 else 0.0
    gf = max(0.0, min(1.0, max_gf_vram))
    ngl = (
        99
        if gf >= 1.0
        else max(0, min(total_layers - 1, int(math.floor(gf * total_layers))))
    )
    result.update(
        {
            "gpu_layers": ngl,
            "n_cpu_moe": None,
            "offloaded": ngl != 99,
            "mode": "layer-offload",
            "gpu_fraction": round(gf, 3),
        }
    )
    return result


def default_load_settings(
    size_class: str,
    default_context: int,
    params_b,
    *,
    size_bytes=None,
    block_count=None,
    expert_count=None,
    architecture=None,
    aux_overhead_gib=0.0,
    model_name=None,
    embedding_length=None,
    head_count=None,
    head_count_kv=None,
    key_length=None,
    value_length=None,
    rope_dimension_count=None,
) -> dict:
    large = size_class == "large" or (
        isinstance(params_b, (int, float)) and params_b > 14.0
    )
    plan = plan_memory_offload(
        size_bytes,
        params_b=params_b,
        block_count=block_count,
        expert_count=expert_count,
        architecture=architecture,
        context=default_context,
        aux_overhead_gib=aux_overhead_gib,
        model_name=model_name,
        embedding_length=embedding_length,
        head_count=head_count,
        head_count_kv=head_count_kv,
        key_length=key_length,
        value_length=value_length,
        rope_dimension_count=rope_dimension_count,
    )
    return {
        "context_length": int(default_context),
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
    ".expert_shared_count",
    ".attention.head_count",
    ".attention.head_count_kv",
    ".attention.key_length",
    ".attention.value_length",
    ".rope.dimension_count",
    ".nextn_predict_layers",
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
                if t == 9:
                    et = struct.unpack("<I", f.read(4))[0]
                    n = struct.unpack("<Q", f.read(8))[0]
                    if et in fmt and n <= 4096:
                        code_, size = fmt[et]
                        return [struct.unpack(code_, f.read(size))[0] for _ in range(n)]
                    if et in FIXED_SIZES:
                        f.seek(FIXED_SIZES[et] * n, 1)
                    else:
                        for _ in range(n):
                            skip_val(et)
                    return None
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
    stem = os.path.splitext(strip_shard_suffix(filename))[0]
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


SHARD_NAME_RE = re.compile(
    r"^(?P<prefix>.+)-(?P<part>\d{5})-of-(?P<count>\d{5})(?P<ext>\.[A-Za-z0-9._-]+)$",
    re.I,
)
AUX_KINDS = ("ple", "mtp", "draft", "vision")


def _env_rule_list(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return tuple(default)
    value = str(raw).strip().lower()
    if value in ("none", "off", "-"):
        return ()
    return tuple(
        item.strip().lower()
        for item in re.split(r"[,;\s]+", value)
        if item.strip()
    )


# Defaults can be overridden with environment variables or scan CLI flags.
# Prefixes are matched at the start of a filename; keywords are matched as
# filename tokens (separated by - _ or .).
DEFAULT_DRAFT_PREFIXES = ("dspark-", "draft-", "eagle-", "dflash-")
DEFAULT_DRAFT_KEYWORDS = ("dspark", "draft", "eagle", "dflash")
DEFAULT_VISION_KEYWORDS = ("mmproj", "projector", "vision", "audio")
DEFAULT_OLD_MARKERS = ("old", "legacy", "deprecated", "backup")
DRAFT_PREFIXES = _env_rule_list("LLAMA_SWAP_DRAFT_PREFIXES", DEFAULT_DRAFT_PREFIXES)
DRAFT_KEYWORDS = _env_rule_list("LLAMA_SWAP_DRAFT_KEYWORDS", DEFAULT_DRAFT_KEYWORDS)
VISION_KEYWORDS = _env_rule_list("LLAMA_SWAP_VISION_KEYWORDS", DEFAULT_VISION_KEYWORDS)
OLD_MARKERS = _env_rule_list("LLAMA_SWAP_OLD_MARKERS", DEFAULT_OLD_MARKERS)
AUX_TOKEN_RE = re.compile(r"(?:^|[-_.])(ple|mtp)(?=[-_.]|$)", re.I)
AUX_QUANT_RANK = {
    "BF16": 100,
    "F16": 95,
    "FP16": 95,
    "F32": 90,
    "Q8_0": 80,
    "Q6_K": 70,
    "Q5_K_M": 62,
    "Q5_K_S": 60,
    "Q5_1": 58,
    "Q5_0": 56,
    "Q4_K_M": 52,
    "Q4_K_S": 50,
    "Q4_1": 48,
    "Q4_0": 46,
    "IQ4_XS": 45,
    "IQ4_NL": 44,
    "Q3_K_L": 40,
    "Q3_K_M": 38,
    "Q3_K_S": 36,
    "Q2_K": 28,
    "TERNARY": 20,
}
# Runtime budget used for automatic load defaults.  The dashboard targets a
# 12 GB card with up to 16 GB of system RAM assisting via layer/MoE offload.
VRAM_BUDGET_GIB = 12.0
RAM_HELPER_GIB = 16.0
VRAM_RESERVE_GIB = 0.6
RAM_RESERVE_GIB = 0.6
AUX_VRAM_OVERHEAD_GIB = 0.6
KV_CACHE_FACTORS = {
    "auto": 2.0,
    "f32": 4.0,
    "f16": 2.0,
    "bf16": 2.0,
    "q8_0": 1.0,
    "q5_1": 0.6875,
    "q5_0": 0.6875,
    "q4_1": 0.5625,
    "q4_0": 0.5625,
    "iq4_nl": 0.5625,
}
FLASH_KV_FACTORS = {"on": 1.0, "auto": 1.05, "off": 1.15}


def _normalize_rule_items(items) -> tuple[str, ...]:
    if items is None:
        return ()
    if isinstance(items, str):
        raw_items = re.split(r"[,;\s]+", items)
    else:
        raw_items = list(items)
    out: list[str] = []
    seen: set[str] = set()
    for raw in raw_items:
        value = str(raw or "").strip().lower()
        if not value:
            continue
        if value not in seen:
            seen.add(value)
            out.append(value)
    return tuple(out)


def configure_companion_rules(
    draft_prefixes=None,
    draft_keywords=None,
    vision_keywords=None,
    old_markers=None,
) -> None:
    """Update companion detection rules at runtime (used by CLI/env config)."""
    global DRAFT_PREFIXES, DRAFT_KEYWORDS, VISION_KEYWORDS, OLD_MARKERS
    if draft_prefixes is not None:
        DRAFT_PREFIXES = _normalize_rule_items(draft_prefixes)
    if draft_keywords is not None:
        DRAFT_KEYWORDS = _normalize_rule_items(draft_keywords)
    if vision_keywords is not None:
        VISION_KEYWORDS = _normalize_rule_items(vision_keywords)
    if old_markers is not None:
        OLD_MARKERS = _normalize_rule_items(old_markers)


def _token_regex(words) -> re.Pattern | None:
    cleaned = [str(w).strip().lower() for w in (words or ()) if str(w).strip()]
    if not cleaned:
        return None
    return re.compile(
        r"(?:^|[-_.])(?:" + "|".join(re.escape(w) for w in cleaned) + r")(?=[-_.]|$)",
        re.I,
    )


def _starts_with_rule(stem: str, prefixes) -> bool:
    low = str(stem or "").lower()
    for raw in prefixes or ():
        pref = str(raw or "").strip().lower()
        if not pref:
            continue
        if not low.startswith(pref):
            continue
        if pref.endswith(("-", "_", ".")) or len(low) == len(pref):
            return True
        if low[len(pref)] in "-_.":
            return True
    return False


def _old_marker_regex() -> re.Pattern | None:
    return _token_regex(OLD_MARKERS)


QUANT_SUFFIX_STRIP_RE = re.compile(
    r"[-_.](?:IQ[0-9][A-Z0-9_]*(?:[-_][A-Z0-9]+)*|Q[0-9](?:[_-][A-Z0-9]+)*|"
    r"MXFP4|NVFP4|BF16|F16|FP16|F32|Q8_0|TERNARY)$",
    re.I,
)
AUX_FLAG_CANDIDATES = {
    "ple": (
        "--ple-gguf",
        "--ple-model",
        "--ple-file",
        "--ple-path",
        "--ple",
        "--model-ple",
        "--ple-model-path",
    ),
    "mtp": (
        "--mtp-gguf",
        "--mtp-model",
        "--mtp-file",
        "--mtp-path",
        "--mtp",
        "--model-mtp",
        "--mtp-model-path",
    ),
}
_AUX_FLAG_CACHE: dict[tuple[str, float | None], dict] = {}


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


def strip_shard_suffix(filename: str) -> str:
    info = parse_shard_name(filename)
    if not info:
        return filename
    return info["prefix"] + info["ext"]


def aux_kind(filename: str):
    stem = os.path.splitext(strip_shard_suffix(os.path.basename(str(filename or ""))))[0]
    low = stem.lower()
    vision_re = _token_regex(VISION_KEYWORDS)
    if vision_re is not None and vision_re.search(stem):
        return "vision"
    if _starts_with_rule(stem, VISION_KEYWORDS):
        return "vision"
    if _starts_with_rule(stem, DRAFT_PREFIXES):
        return "draft"
    draft_re = _token_regex(DRAFT_KEYWORDS)
    if draft_re is not None and draft_re.search(stem):
        return "draft"
    m = AUX_TOKEN_RE.search(stem)
    return m.group(1).lower() if m else None


def _strip_aux_markers(stem: str, kind: str | None = None) -> str:
    out = str(stem or "")
    prefix_rules: list[str] = []
    for pref in list(DRAFT_PREFIXES) + list(VISION_KEYWORDS) + ["ple-", "mtp-"]:
        p = str(pref or "").strip().lower()
        if not p:
            continue
        if not p.endswith(("-", "_", ".")):
            p += "-"
        if p not in prefix_rules:
            prefix_rules.append(p)
    for _ in range(4):
        low = out.lower()
        cut = None
        for pref in prefix_rules:
            if low.startswith(pref):
                cut = len(pref)
                break
            # Also allow _ / . separators for keyword-style prefixes.
            base = pref[:-1]
            for sep in ("_", "."):
                alt = base + sep
                if low.startswith(alt):
                    cut = len(alt)
                    break
            if cut is not None:
                break
        if cut is None:
            break
        out = out[cut:]
    marker_words = list(DRAFT_KEYWORDS) + list(VISION_KEYWORDS)
    marker_re = _token_regex(marker_words)
    if marker_re is not None:
        out = marker_re.sub("", out)
    m = AUX_TOKEN_RE.search(out)
    if m:
        out = out[: m.start()]
    out = re.sub(r"[-_.]{2,}", lambda mm: mm.group(0)[0], out)
    return out.strip("-_. ")


def aux_family_key(filename: str) -> str:
    name = strip_shard_suffix(os.path.basename(str(filename or "")))
    stem = os.path.splitext(name)[0]
    stem = _strip_quant_suffix(stem)
    stem = _strip_aux_markers(stem, aux_kind(filename))
    old_re = _old_marker_regex()
    if old_re is not None:
        for _ in range(4):
            new = old_re.sub("", stem)
            if new == stem:
                break
            stem = new
    stem = _strip_quant_suffix(stem)
    stem = re.sub(r"[-_.]{2,}", lambda mm: mm.group(0)[0], stem).strip("-_. ")
    return slugify(stem)


def aux_file_old(filename: str) -> bool:
    stem = os.path.splitext(strip_shard_suffix(os.path.basename(str(filename or ""))))[0]
    old_re = _old_marker_regex()
    return bool(old_re and old_re.search(stem))


def aux_quant_rank(filename: str) -> int:
    q = parse_quant(filename, {}).upper()
    if q in AUX_QUANT_RANK:
        return AUX_QUANT_RANK[q]
    if q.startswith("IQ"):
        return 42
    if q.startswith("Q8"):
        return 78
    if q.startswith("Q6"):
        return 68
    if q.startswith("Q5"):
        return 58
    if q.startswith("Q4"):
        return 48
    if q.startswith("Q3"):
        return 38
    if q.startswith("Q2"):
        return 28
    return 0


def _aux_detail_score(filename: str) -> tuple:
    stem = os.path.splitext(strip_shard_suffix(os.path.basename(str(filename or ""))))[0]
    low = stem.lower()
    # Version markers such as v2 / rev3 / 2026-01 and extra descriptive tokens
    # are preferred over bare files when quant/size are equal.
    versions = re.findall(r"(?:^|[-_.])(?:v|ver|rev|r)(\d+(?:[._]\d+)*)", low)
    version_num = 0.0
    for raw in versions:
        try:
            version_num = max(version_num, float(raw.replace("_", ".")))
        except ValueError:
            pass
    tokens = [t for t in re.split(r"[-_.]+", low) if t]
    detail = version_num * 1000.0 + len(tokens) * 10.0 + len(low)
    return (detail, version_num, len(tokens), len(low))


def aux_preference_key(aux: dict) -> tuple:
    """Higher tuple means a more desirable default companion."""
    filename = str(aux.get("filename") or "")
    detail = _aux_detail_score(filename)
    return (
        0 if aux_file_old(filename) else 1,
        aux_quant_rank(filename),
        detail,
        float(aux.get("mtime") or 0.0),
        filename.lower(),
    )


def aux_sort_key(aux: dict) -> tuple:
    """Ascending sort key (least preferred first)."""
    return aux_preference_key(aux)


def _pick_default_aux(matches: list[dict]) -> dict | None:
    usable = [
        a
        for a in matches or []
        if isinstance(a, dict)
        and (a.get("path") or a.get("link_path"))
        and not aux_file_old(str(a.get("filename") or ""))
    ]
    if not usable:
        return None
    return max(usable, key=aux_preference_key)


def _strip_quant_suffix(stem: str) -> str:
    out = str(stem or "")
    for _ in range(4):
        new = QUANT_SUFFIX_STRIP_RE.sub("", out)
        if new == out:
            break
        out = new
    return out


def model_family_key(filename: str) -> str:
    name = strip_shard_suffix(os.path.basename(str(filename or "")))
    stem = os.path.splitext(name)[0]
    stem = _strip_quant_suffix(stem)
    return slugify(stem)


def _runtime_spec_types_help(text: str) -> list[str]:
    """Return speculative decoding types advertised by llama-server --help."""
    if not re.search(r"(?<![\w-])--spec-type(?![\w-])", text):
        return []
    out: list[str] = []
    match = re.search(r"--spec-type\s*\[([^\]]+)\]", text)
    if match:
        raw = re.split(r"[|,\s]+", match.group(1))
        out = [token.strip() for token in raw if token.strip()]
    if not out:
        # Help layouts without the bracketed list still mention the type names.
        out = re.findall(
            r"(?<![\w-])(none|draft-[a-z0-9-]+|ngram-[a-z0-9-]+)(?![\w-])",
            text,
        )
    return out


def detect_aux_flags(runtime: str) -> dict:
    """Return which companion flags are available for llama-server.

    Modern llama.cpp enables MTP through ``--spec-type draft-mtp`` (with an
    optional detached head loaded via ``-md``) instead of a legacy
    ``--mtp-*`` companion flag.  Report the modern mechanism when available,
    while keeping legacy flag detection for older builds/forks.
    """
    base = {"draft": "-md", "vision": "--mmproj"}
    if not runtime:
        return dict(base)
    try:
        key = (os.path.realpath(runtime), os.path.getmtime(runtime))
    except OSError:
        key = (str(runtime), None)
    cached = _AUX_FLAG_CACHE.get(key)
    if cached is not None:
        return dict(cached)
    text = ""
    try:
        p = subprocess.run(
            [runtime, "--help"],
            capture_output=True,
            text=True,
            timeout=12,
            env=os.environ.copy(),
            stdin=subprocess.DEVNULL,
        )
        text = (p.stdout or "") + "\n" + (p.stderr or "")
    except Exception:
        text = ""
    supported: dict[str, str] = dict(base)
    if "draft-mtp" in _runtime_spec_types_help(text):
        supported["mtp"] = "--spec-type draft-mtp"
    for kind, candidates in AUX_FLAG_CANDIDATES.items():
        if kind == "mtp" and kind in supported:
            # Prefer the modern spec-type mechanism over legacy download-only
            # aliases such as --mtp that may appear in some help builds.
            continue
        for flag in candidates:
            if re.search(r"(?<![\w-])" + re.escape(flag) + r"(?![\w-])", text):
                supported[kind] = flag
                break
    _AUX_FLAG_CACHE[key] = dict(supported)
    return supported


def read_aux_config(model_id: str, overrides_dir: str | None) -> dict:
    if not overrides_dir:
        return {}
    path = os.path.join(
        os.path.abspath(os.path.expanduser(overrides_dir)), f"{model_id}.json"
    )
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    aux = data.get("aux")
    if not isinstance(aux, dict):
        return {}
    out = {}
    for kind in AUX_KINDS:
        if kind not in aux:
            continue
        val = aux[kind]
        if isinstance(val, dict):
            ref = val.get("path") or val.get("file") or ""
            enabled = val.get("enabled", True)
        elif isinstance(val, str):
            ref = val
            enabled = True
        else:
            continue
        out[kind] = {
            "path": str(ref or "").strip(),
            "enabled": bool(enabled),
        }
    return out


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
    models_root: str,
    runtime: str,
    overrides_dir: str | None = None,
    return_extra: bool = False,
):
    root = os.path.abspath(os.path.expanduser(models_root))
    found = []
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
            found.append((link_path, real, st, filename))

    found.sort(key=lambda x: os.path.relpath(x[0], root).lower())
    skipped = []
    aux_entries: list[dict] = []
    aux_shard_groups: dict[tuple, dict] = {}
    shard_groups: dict[tuple, dict] = {}
    singles: list[tuple] = []

    for link_path, real, st, filename in found:
        rel_link = os.path.relpath(link_path, root).replace("\\", "/")
        low_name = filename.lower()
        if low_name.startswith("ggml-vocab-") and low_name.endswith(".gguf"):
            skipped.append({"path": link_path, "reason": "vocab (ggml-vocab)"})
            continue
        kind = aux_kind(filename)
        if kind:
            shard = parse_shard_name(filename)
            if shard and shard["ext"].lower() == ".gguf":
                gkey = (
                    os.path.dirname(link_path),
                    shard["prefix"],
                    shard["count"],
                    shard["ext"],
                    kind,
                )
                g = aux_shard_groups.setdefault(
                    gkey,
                    {
                        "dir": os.path.dirname(link_path),
                        "prefix": shard["prefix"],
                        "count": shard["count"],
                        "ext": shard["ext"],
                        "kind": kind,
                        "parts": {},
                    },
                )
                g["parts"][shard["part"]] = (link_path, real, st, filename)
                continue
            aux_entries.append(
                {
                    "type": kind,
                    "path": real,
                    "link_path": link_path,
                    "rel_path": rel_link,
                    "filename": filename,
                    "display_name": filename,
                    "size_bytes": int(st.st_size),
                    "mtime": float(st.st_mtime),
                    "is_symlink": os.path.islink(link_path),
                    "family_key": aux_family_key(filename),
                    "sharded": False,
                    "shard_count": 1,
                    "shard_parts": [],
                    "model_ids": [],
                    "selected": False,
                    "selected_for": [],
                }
            )
            continue
        if is_projector(rel_link, filename):
            skipped.append({"path": link_path, "reason": "projector (mmproj)"})
            continue
        shard = parse_shard_name(filename)
        if shard and shard["ext"].lower() == ".gguf":
            gkey = (
                os.path.dirname(link_path),
                shard["prefix"],
                shard["count"],
                shard["ext"],
            )
            g = shard_groups.setdefault(
                gkey,
                {
                    "dir": os.path.dirname(link_path),
                    "prefix": shard["prefix"],
                    "count": shard["count"],
                    "ext": shard["ext"],
                    "parts": {},
                },
            )
            g["parts"][shard["part"]] = (link_path, real, st, filename)
            continue
        singles.append((link_path, real, st, filename))

    for g in aux_shard_groups.values():
        count = int(g["count"])
        parts_by_idx: dict[int, dict] = {}
        for idx in range(1, count + 1):
            name = f"{g['prefix']}-{idx:05d}-of-{count:05d}{g['ext']}"
            if idx in g["parts"]:
                lp, rp, st, _fn = g["parts"][idx]
                parts_by_idx[idx] = {
                    "part": idx,
                    "name": name,
                    "path": rp,
                    "link_path": lp,
                    "size_bytes": int(st.st_size),
                    "exists": True,
                    "is_symlink": os.path.islink(lp),
                }
            else:
                exp = os.path.join(g["dir"], name)
                parts_by_idx[idx] = {
                    "part": idx,
                    "name": name,
                    "path": exp,
                    "link_path": exp,
                    "size_bytes": 0,
                    "exists": False,
                    "is_symlink": False,
                }
        parts = [parts_by_idx[i] for i in range(1, count + 1)]
        present = [p for p in parts if p["exists"]]
        if not present:
            continue
        first = present[0]
        synthetic = f"{g['prefix']}{g['ext']}"
        dir_rel = os.path.relpath(g["dir"], root).replace("\\", "/")
        rel_link = synthetic if dir_rel in ("", ".") else f"{dir_rel}/{synthetic}"
        aux_entries.append(
            {
                "type": g["kind"],
                "path": first["path"],
                "link_path": first["link_path"],
                "rel_path": rel_link,
                "filename": synthetic,
                "display_name": synthetic,
                "size_bytes": sum(p["size_bytes"] for p in present),
                "mtime": max(float(g["parts"][i][2].st_mtime) for i in g["parts"]),
                "is_symlink": any(p["is_symlink"] for p in present),
                "family_key": aux_family_key(synthetic),
                "sharded": True,
                "shard_count": count,
                "shard_parts": parts,
                "shard_complete": all(p["exists"] for p in parts),
                "shard_missing": [p["name"] for p in parts if not p["exists"]],
                "model_ids": [],
                "selected": False,
                "selected_for": [],
            }
        )

    work_items: list[dict] = []

    def _single_item(link_path, real, st, filename):
        rel_link = os.path.relpath(link_path, root).replace("\\", "/")
        return {
            "path": real,
            "link_path": link_path,
            "rel_path": rel_link,
            "rel_link": rel_link,
            "filename": filename,
            "filename_for_id": filename,
            "rel_for_id": rel_link,
            "size_bytes": int(st.st_size),
            "is_symlink": os.path.islink(link_path),
            "sharded": False,
            "shard_count": 1,
            "shard_parts": [],
            "shard_missing": [],
            "shard_complete": True,
        }

    for link_path, real, st, filename in singles:
        work_items.append(_single_item(link_path, real, st, filename))

    for g in shard_groups.values():
        count = int(g["count"])
        ext = g["ext"]
        prefix = g["prefix"]
        dir_abs = g["dir"]
        parts_by_idx: dict[int, dict] = {}
        for idx in range(1, count + 1):
            name = f"{prefix}-{idx:05d}-of-{count:05d}{ext}"
            if idx in g["parts"]:
                lp, rp, st, _fn = g["parts"][idx]
                parts_by_idx[idx] = {
                    "part": idx,
                    "name": name,
                    "path": rp,
                    "link_path": lp,
                    "size_bytes": int(st.st_size),
                    "exists": True,
                    "is_symlink": os.path.islink(lp),
                }
            else:
                exp = os.path.join(dir_abs, name)
                parts_by_idx[idx] = {
                    "part": idx,
                    "name": name,
                    "path": exp,
                    "link_path": exp,
                    "size_bytes": 0,
                    "exists": False,
                    "is_symlink": False,
                }
        shard_parts = [parts_by_idx[i] for i in range(1, count + 1)]
        missing = [p["name"] for p in shard_parts if not p["exists"]]
        first = shard_parts[0]
        meta_part = first if first["exists"] else next(
            (p for p in shard_parts if p["exists"]), first
        )
        synthetic = f"{prefix}{ext}"
        dir_rel = os.path.relpath(dir_abs, root).replace("\\", "/")
        rel_for_id = synthetic if dir_rel in ("", ".") else f"{dir_rel}/{synthetic}"
        rel_path = os.path.relpath(first["link_path"], root).replace("\\", "/")
        rel_link = rel_path
        work_items.append(
            {
                "path": first["path"],
                "meta_real": meta_part["path"],
                "link_path": first["link_path"],
                "rel_path": rel_path,
                "rel_link": rel_link,
                "filename": synthetic,
                "filename_for_id": synthetic,
                "rel_for_id": rel_for_id,
                "size_bytes": sum(p["size_bytes"] for p in shard_parts if p["exists"]),
                "is_symlink": any(p["is_symlink"] for p in shard_parts if p["exists"]),
                "sharded": True,
                "shard_count": count,
                "shard_parts": shard_parts,
                "shard_missing": missing,
                "shard_complete": not missing,
            }
        )

    raw_entries = []
    for item in work_items:
        rel_link = item["rel_link"]
        filename = item["filename"]
        low_name = filename.lower()
        if low_name.startswith("ggml-vocab-") and low_name.endswith(".gguf"):
            skipped.append({"path": item["link_path"], "reason": "vocab (ggml-vocab)"})
            continue
        meta_real = item.get("meta_real") or item["path"]
        if not os.path.isfile(meta_real) and item.get("sharded"):
            meta_real = next(
                (p["path"] for p in item.get("shard_parts") or [] if p.get("exists")),
                meta_real,
            )
        meta = read_gguf_metadata(meta_real) if os.path.isfile(meta_real) else {"error": "missing"}
        if is_projector(rel_link, filename):
            skipped.append({"path": item["link_path"], "reason": "projector (mmproj)"})
            continue
        if is_image_diffusion(rel_link, filename, meta):
            skipped.append({"path": item["link_path"], "reason": "image diffusion model"})
            continue
        if meta.get("error") == "bad magic":
            skipped.append({"path": item["link_path"], "reason": "not a GGUF file"})
            continue
        rel = item["rel_path"]
        parts = rel_link.split("/")
        publisher = parts[0] if len(parts) > 1 and parts[0].lower() != "local" else "local"
        if parts and parts[0].lower() == "url":
            publisher = "url"
        arch = str(meta.get("general.architecture") or "")
        folder = parts[-2] if len(parts) >= 2 else ""
        filename_for_id = item["filename_for_id"]
        base_id = build_id(item["rel_for_id"], filename_for_id, arch)
        params_b, params_string = parse_params(filename_for_id + " " + folder, meta)
        if params_string == "?" and publisher == "local":
            params_b, params_string = parse_params(folder, meta)
        quant = parse_quant(filename_for_id, meta)
        max_ctx = parse_context(meta)
        context = 12288 if params_b > 14.0 else 16384
        if max_ctx and context > max_ctx:
            context = max_ctx
        size_class = "small" if (params_b > 0 and params_b <= 14.0) else "large"

        def _meta_suffix(suffix: str):
            return next((v for k, v in meta.items() if k.endswith(suffix)), None)

        block_count = _meta_suffix(".block_count")
        expert_count = _meta_suffix(".expert_count")
        expert_used_count = _meta_suffix(".expert_used_count")
        expert_shared_count = _meta_suffix(".expert_shared_count")
        embedding_length = _meta_suffix(".embedding_length")
        head_count = _meta_suffix(".attention.head_count")
        head_count_kv = _meta_suffix(".attention.head_count_kv")
        key_length = _meta_suffix(".attention.key_length")
        value_length = _meta_suffix(".attention.value_length")
        rope_dimension_count = _meta_suffix(".rope.dimension_count")
        nextn_predict_layers = _meta_suffix(".nextn_predict_layers")
        try:
            mtp_builtin = int(nextn_predict_layers or 0) > 0
        except (TypeError, ValueError):
            mtp_builtin = False
        default_load = default_load_settings(
            size_class,
            context,
            params_b,
            size_bytes=item["size_bytes"],
            block_count=block_count,
            expert_count=expert_count,
            architecture=arch or None,
            model_name=filename,
            embedding_length=embedding_length,
            head_count=head_count,
            head_count_kv=head_count_kv,
            key_length=key_length,
            value_length=value_length,
            rope_dimension_count=rope_dimension_count,
        )
        default_flags, _eff, _parts = build_load_flags(default_load, {})
        flags = default_flags
        display_name = pretty_name(
            folder
            if publisher == "local" and folder
            else os.path.splitext(filename_for_id)[0]
        )
        entry = {
            "id": base_id,
            "display_name": display_name,
            "publisher": publisher or "local",
            "path": item["path"],
            "link_path": item["link_path"],
            "rel_path": rel,
            "is_symlink": item["is_symlink"],
            "size_bytes": int(item["size_bytes"]),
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
            "block_count": block_count,
            "embedding_length": embedding_length,
            "head_count": head_count,
            "head_count_kv": head_count_kv,
            "key_length": key_length,
            "value_length": value_length,
            "rope_dimension_count": rope_dimension_count,
            "expert_count": expert_count,
            "expert_used_count": expert_used_count,
            "expert_shared_count": expert_shared_count,
            "nextn_predict_layers": nextn_predict_layers,
            "mtp_builtin": mtp_builtin,
            "general_name": meta.get("general.name"),
            "file_type": meta.get("general.file_type"),
            "size_label": meta.get("general.size_label"),
            "family_key": model_family_key(filename_for_id),
            "sharded": bool(item["sharded"]),
            "shard_count": int(item.get("shard_count") or 1),
            "shard_parts": item.get("shard_parts") or [],
            "shard_missing": item.get("shard_missing") or [],
            "shard_complete": bool(item.get("shard_complete", True)),
        }
        raw_entries.append(entry)

    # de-dupe model IDs deterministically
    used: dict[str, int] = {}
    for entry in raw_entries:
        base = entry["id"]
        count = used.get(base, 0) + 1
        used[base] = count
        if count > 1:
            entry["id"] = f"{base}-{count}"
        entry["key"] = entry["id"]

    # Match hidden companions (PLE/MTP/Draft/Vision) to the closest main model
    # family.  Companion files never become standalone model entries.  Each
    # companion is owned by the best matching main model: an exact family key
    # always wins; otherwise the closest prefix-compatible family (for example
    # draft-Model-v2 -> Model) receives it.  Unmatched files stay orphaned so
    # the UI can offer manual pairing.
    def _family_match_key(value) -> str:
        text = str(value or "").strip().lower()
        text = re.sub(r"[._]+", "-", text)
        text = re.sub(r"-{2,}", "-", text)
        return text.strip("-")

    by_family: dict[str, list[dict]] = {}
    for entry in raw_entries:
        efk = _family_match_key(entry.get("family_key"))
        if efk:
            by_family.setdefault(efk, []).append(entry)
        entry["auxiliary"] = {k: [] for k in AUX_KINDS}

    for aux in aux_entries:
        afk = _family_match_key(aux.get("family_key"))
        owners: list[dict] = []
        if afk:
            owners = list(by_family.get(afk) or [])
            if not owners and len(afk) >= 3:
                candidates: list[tuple[int, dict]] = []
                for entry in raw_entries:
                    efk = _family_match_key(entry.get("family_key"))
                    if not efk or len(efk) < 3:
                        continue
                    if efk.startswith(afk):
                        diff = len(efk) - len(afk)
                    elif afk.startswith(efk):
                        diff = len(afk) - len(efk)
                    else:
                        continue
                    candidates.append((diff, entry))
                if candidates:
                    best = min(diff for diff, _e in candidates)
                    owners = [
                        entry for diff, entry in candidates if diff == best
                    ]
        if not owners:
            continue
        kind = str(aux.get("type") or "")
        if kind not in AUX_KINDS:
            continue
        for entry in owners:
            entry["auxiliary"][kind].append(aux)
            if entry["id"] not in aux["model_ids"]:
                aux["model_ids"].append(entry["id"])

    for entry in raw_entries:
        for kind in AUX_KINDS:
            # Preferred (non-old, highest quant/detail) versions first so both
            # the default selection and the UI dropdown are deterministic.
            entry["auxiliary"][kind] = sorted(
                entry["auxiliary"][kind],
                key=aux_preference_key,
                reverse=True,
            )

    supported_flags = detect_aux_flags(runtime)
    for entry in raw_entries:
        entry["runtime"] = runtime
        entry["key"] = entry["id"]
        ov = read_load_overrides(entry["id"], overrides_dir)
        aux_cfg = read_aux_config(entry["id"], overrides_dir)
        aux_selected: dict[str, dict] = {}
        aux_applied: dict[str, dict] = {}
        aux_flags: list[str] = []

        def _find_aux(cands, ref):
            ref_base = os.path.basename(ref.replace("\\", "/"))
            for a in cands:
                if ref in (a.get("path"), a.get("link_path"), a.get("rel_path")):
                    return a
            by_name = [a for a in cands if ref_base == a.get("filename")]
            return by_name[0] if len(by_name) == 1 else None

        modern_mtp = str(supported_flags.get("mtp") or "").startswith("--spec-type")
        mtp_builtin = bool(entry.get("mtp_builtin"))
        for kind in AUX_KINDS:
            matches = entry["auxiliary"].get(kind) or []
            cfg_choice = aux_cfg.get(kind)
            selected = None
            auto = True
            enabled = False
            ref = ""
            if cfg_choice is not None:
                auto = False
                enabled = bool(cfg_choice.get("enabled", True))
                ref = str(cfg_choice.get("path") or "").strip()
                if ref:
                    selected = _find_aux(matches, ref)
                    if selected is None:
                        # Manual pairing can point at a companion that was not
                        # auto-matched (for example an orphan mmproj file).
                        pool = [
                            a
                            for a in aux_entries
                            if a.get("type") == kind
                            and os.path.isfile(str(a.get("path") or ""))
                        ]
                        selected = _find_aux(pool, ref)
            else:
                selected = _pick_default_aux(matches)
                if selected is not None:
                    enabled = True

            if selected is not None:
                spath = str(selected.get("path") or "")
                aux_selected[kind] = {
                    "path": spath,
                    "filename": selected.get("filename")
                    or os.path.basename(spath),
                    "enabled": bool(enabled),
                    "auto": bool(auto),
                }
            elif (
                kind == "mtp"
                and mtp_builtin
                and ((cfg_choice is not None and not ref) or (cfg_choice is None and not matches))
            ):
                # MTP layers embedded in the main GGUF: no companion file is
                # required; --spec-type draft-mtp enables them directly.
                if cfg_choice is not None:
                    auto = False
                    enabled = bool(cfg_choice.get("enabled", True))
                else:
                    auto = True
                    # Only auto-enable when the runtime can actually use it.
                    enabled = bool(modern_mtp)
                aux_selected[kind] = {
                    "path": "",
                    "filename": "",
                    "enabled": bool(enabled),
                    "auto": bool(auto),
                    "builtin": True,
                }
            elif cfg_choice is not None and ref:
                aux_selected[kind] = {
                    "path": ref,
                    "filename": os.path.basename(ref.replace("\\", "/")),
                    "enabled": bool(enabled),
                    "auto": False,
                    "missing": True,
                }
            elif cfg_choice is not None:
                aux_selected[kind] = {
                    "path": "",
                    "filename": "",
                    "enabled": False,
                    "auto": False,
                }
            else:
                aux_selected[kind] = {
                    "path": "",
                    "filename": "",
                    "enabled": False,
                    "auto": True,
                }

        # Companion memory overhead only applies while the toggle is ON and a
        # real file is selected. Use the actual companion file size when it
        # exists; fall back to the conservative estimate otherwise.
        aux_overhead = 0.0
        for kind in ("draft", "mtp", "vision"):
            sel = aux_selected.get(kind) or {}
            if not (sel.get("enabled") and sel.get("path")):
                continue
            apath = str(sel.get("path") or "")
            item_overhead = 0.0
            if apath and os.path.isfile(apath):
                try:
                    apath_gib = os.path.getsize(apath) / (1024 ** 3)
                except OSError:
                    apath_gib = 0.0
                if apath_gib > 0:
                    item_overhead = (
                        max(0.2, apath_gib * 1.06)
                        if kind in ("draft", "mtp")
                        else max(0.05, apath_gib * 1.02)
                    )
            if item_overhead <= 0:
                item_overhead = AUX_VRAM_OVERHEAD_GIB
            aux_overhead += item_overhead

        defaults = default_load_settings(
            entry.get("size_class") or "small",
            int(
                entry.get("default_context_length")
                or entry.get("context_length")
                or 8192
            ),
            entry.get("params_b"),
            size_bytes=entry.get("size_bytes"),
            block_count=entry.get("block_count"),
            expert_count=entry.get("expert_count"),
            architecture=entry.get("architecture"),
            aux_overhead_gib=aux_overhead,
            model_name=" ".join(
                str(x or "")
                for x in (
                    entry.get("id"),
                    entry.get("family_key"),
                    entry.get("path"),
                )
            ),
            embedding_length=entry.get("embedding_length"),
            head_count=entry.get("head_count"),
            head_count_kv=entry.get("head_count_kv"),
            key_length=entry.get("key_length"),
            value_length=entry.get("value_length"),
            rope_dimension_count=entry.get("rope_dimension_count"),
        )
        eff_flags, eff_load, _parts = build_load_flags(defaults, ov)

        for kind in AUX_KINDS:
            sel = aux_selected.get(kind) or {}
            if not sel.get("enabled"):
                continue
            spath = str(sel.get("path") or "").strip()
            source = "auto" if sel.get("auto") else "config"
            if kind == "draft":
                if spath and os.path.isfile(spath):
                    aux_flags.append(f"-md {shlex_quote(spath)} -ngld 99")
                    aux_applied[kind] = {
                        "flag": "-md",
                        "flags": ["-md", "-ngld", "99"],
                        "path": spath,
                        "applied": True,
                        "source": source,
                    }
                else:
                    aux_applied[kind] = {
                        "flag": "-md",
                        "path": spath,
                        "applied": False,
                        "reason": "missing_file",
                    }
            elif kind == "vision":
                if spath and os.path.isfile(spath):
                    aux_flags.append(f"--mmproj {shlex_quote(spath)}")
                    aux_applied[kind] = {
                        "flag": "--mmproj",
                        "path": spath,
                        "applied": True,
                        "source": source,
                    }
                else:
                    aux_applied[kind] = {
                        "flag": "--mmproj",
                        "path": spath,
                        "applied": False,
                        "reason": "missing_file",
                    }
            elif kind == "mtp" and str(supported_flags.get("mtp") or "").startswith("--spec-type"):
                builtin_sel = bool(sel.get("builtin")) and not spath
                if spath and os.path.isfile(spath):
                    # Detached MTP head GGUF: load it as the draft model and
                    # explicitly select the MTP speculative implementation.
                    aux_flags.append(
                        f"-md {shlex_quote(spath)} -ngld 99 --spec-type draft-mtp"
                    )
                    aux_applied[kind] = {
                        "flag": "--spec-type",
                        "flags": ["-md", "-ngld", "99", "--spec-type", "draft-mtp"],
                        "spec_type": "draft-mtp",
                        "builtin": False,
                        "path": spath,
                        "applied": True,
                        "source": source,
                    }
                elif builtin_sel:
                    aux_flags.append("--spec-type draft-mtp")
                    aux_applied[kind] = {
                        "flag": "--spec-type",
                        "flags": ["--spec-type", "draft-mtp"],
                        "spec_type": "draft-mtp",
                        "builtin": True,
                        "path": "",
                        "applied": True,
                        "source": source,
                    }
                else:
                    aux_applied[kind] = {
                        "flag": "--spec-type",
                        "path": spath,
                        "applied": False,
                        "reason": "missing_file",
                    }
            else:
                flag = supported_flags.get(kind)
                builtin_unsupported = (
                    kind == "mtp" and bool(sel.get("builtin")) and not spath
                )
                if flag and spath and os.path.isfile(spath):
                    aux_flags.append(f"{flag} {shlex_quote(spath)}")
                    aux_applied[kind] = {
                        "flag": flag,
                        "path": spath,
                        "applied": True,
                        "source": source,
                    }
                else:
                    aux_applied[kind] = {
                        "flag": flag or "",
                        "path": spath,
                        "applied": False,
                        "reason": "flag_unsupported"
                        if builtin_unsupported
                        else (
                            "missing_file"
                            if not (spath and os.path.isfile(spath))
                            else "flag_unsupported"
                        ),
                    }

        entry["aux_selected"] = aux_selected
        entry["aux_supported"] = supported_flags
        entry["aux_flags_applied"] = aux_applied
        entry["aux_overhead_gib"] = round(aux_overhead, 3)
        entry["vram_budget_gib"] = VRAM_BUDGET_GIB
        entry["ram_budget_gib"] = RAM_HELPER_GIB
        for kind, sel in aux_selected.items():
            if sel.get("enabled") and sel.get("path"):
                for a in aux_entries:
                    if a.get("path") == sel["path"]:
                        a["selected"] = True
                        if entry["id"] not in a["selected_for"]:
                            a["selected_for"].append(entry["id"])
                        if entry["id"] not in a["model_ids"]:
                            a["model_ids"].append(entry["id"])
        full_flags = eff_flags
        if aux_flags:
            full_flags = (full_flags + " " + " ".join(aux_flags)).strip()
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
        entry["context_length"] = int(
            eff_load.get("context_length") or entry["default_context_length"]
        )
        entry["flags"] = full_flags

    for a in aux_entries:
        a["orphan"] = not bool(a.get("model_ids"))
        a["matched"] = bool(a.get("model_ids"))
    if return_extra:
        return raw_entries, skipped, aux_entries
    return raw_entries, skipped


def scan_strata_files(models_root: str) -> list[dict]:
    """List direct-download .strata files on disk for display/management."""
    root = os.path.abspath(os.path.expanduser(models_root))
    found = []
    seen_real: set[str] = set()
    for dirpath, _dirnames, filenames in os.walk(root):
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
        base = "stratafile-" + slugify(stem_rel.replace("/", "-"))
        count = used.get(base, 0) + 1
        used[base] = count
        mid = base if count == 1 else f"{base}-{count}"
        out.append(
            {
                "id": mid,
                "key": mid,
                "display_name": pretty_name(os.path.splitext(filename)[0]),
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


def _strata_expand_path(raw: str) -> str:
    value = str(raw or "").strip()
    if not value:
        return ""
    if value == "~":
        return os.path.expanduser("~")
    if value.startswith("~/"):
        return os.path.join(os.path.expanduser("~"), value[2:])
    return value


def detect_strata_bin(explicit: str | None = None) -> str:
    """Find the installed Strata CLI without requiring it to be on PATH."""
    candidates = [
        explicit or "",
        os.environ.get("STRATA_BIN") or "",
        os.path.join(os.path.expanduser("~"), ".local", "bin", "strata"),
        shutil.which("strata") or "",
    ]
    seen = set()
    for cand in candidates:
        cand = _strata_expand_path(cand)
        if not cand or cand in seen:
            continue
        seen.add(cand)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return os.path.abspath(cand)
    return ""


def _strata_install_dirs(strata_bin: str = "") -> list[str]:
    dirs: list[str] = []
    seen: set[str] = set()

    def add(path: str) -> None:
        if not path:
            return
        norm = os.path.normpath(os.path.abspath(_strata_expand_path(path)))
        key = os.path.normcase(norm)
        if key in seen:
            return
        seen.add(key)
        dirs.append(norm)

    add(os.environ.get("STRATA_INSTALL_DIR") or "")
    data_root = _strata_expand_path(os.environ.get("STRATA_DATA_DIR") or "")
    if data_root:
        add(os.path.join(data_root, "install"))
    xdg_data = _strata_expand_path(os.environ.get("XDG_DATA_HOME") or "")
    data_base = xdg_data or os.path.join(os.path.expanduser("~"), ".local", "share")
    add(os.path.join(data_base, "strata", "install"))
    if strata_bin:
        try:
            real = os.path.realpath(strata_bin)
        except OSError:
            real = strata_bin
        root = os.path.dirname(os.path.dirname(real))
        if root and root != os.path.dirname(root):
            add(root)
    return dirs


def _valid_strata_run_config(path: str) -> dict | None:
    if not path or not os.path.isfile(path):
        return None
    try:
        if os.path.getsize(path) > 1024 * 1024:
            return None
        with open(path, "r", encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except Exception:
        return None
    if not isinstance(cfg, dict):
        return None
    if not isinstance(cfg.get("args"), list) or not all(
        isinstance(arg, str) for arg in cfg.get("args") or []
    ):
        return None
    for key in ("exe", "tokenizer"):
        if not isinstance(cfg.get(key), str) or not cfg.get(key):
            return None
    return cfg


def _strata_run_config_context(cfg: dict | None) -> int | None:
    if not isinstance(cfg, dict):
        return None

    def number(raw):
        if isinstance(raw, bool) or raw is None:
            return None
        try:
            value = int(float(str(raw).strip()))
        except Exception:
            return None
        return value if 128 <= value <= 10_000_000 else None

    for field in ("context_length", "max_context_length", "max_context", "context", "ctx"):
        value = number(cfg.get(field))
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
                    value = number(args[idx + 1])
                    if value:
                        return value
                elif arg.startswith(flag + "="):
                    value = number(arg[len(flag) + 1:])
                    if value:
                        return value
    return None


def _resolve_strata_link_run_config(
    link: dict, recipe: dict | None, strata_bin: str
) -> tuple[str | None, dict | None]:
    candidates: list[str] = []
    seen: set[str] = set()

    def add(raw) -> None:
        if not isinstance(raw, str) or not raw.strip():
            return
        path = _strata_expand_path(raw.strip())
        if not path:
            return
        if not os.path.isabs(path):
            path = os.path.join(os.path.expanduser("~"), path)
        norm = os.path.normpath(os.path.abspath(path))
        key = os.path.normcase(norm)
        if key in seen:
            return
        seen.add(key)
        candidates.append(norm)

    add(link.get("run_config_path"))
    add(link.get("run_config"))
    names: list[str] = []
    for source in (link, recipe or {}):
        if not isinstance(source, dict):
            continue
        raw_name = source.get("run_config")
        if isinstance(raw_name, str) and raw_name.strip():
            names.append(os.path.basename(raw_name.strip()))
    for name in names:
        if not (
            name.startswith("strata-")
            and name.endswith(".json")
            and not name.endswith(".shared-settings.json")
            and len(name) > len("strata-.json")
        ):
            continue
        for directory in _strata_install_dirs(strata_bin):
            add(os.path.join(directory, name))
    for path in candidates:
        cfg = _valid_strata_run_config(path)
        if cfg is not None:
            return path, cfg
    return None, None


def read_strata_file_links(overrides_dir: str | None, strata_bin: str = "") -> dict[str, dict]:
    """Read prepared .strata → llama-swap model links from model configs."""
    if not overrides_dir:
        return {}
    base = os.path.abspath(os.path.expanduser(overrides_dir))
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return {}
    out: dict[str, dict] = {}
    for name in names:
        if not name.endswith(".json"):
            continue
        model_key = name[:-5]
        if not model_key.startswith("strata-") or not re.fullmatch(
            r"[A-Za-z0-9._@\-]+", model_key
        ):
            continue
        try:
            with open(os.path.join(base, name), "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            continue
        if not isinstance(cfg, dict):
            continue
        link = cfg.get("strata_file")
        if not isinstance(link, dict):
            continue
        source = link.get("path")
        if not isinstance(source, str) or not source.strip():
            continue
        source_path = _strata_expand_path(source)
        if not os.path.isabs(source_path):
            source_path = os.path.join(os.path.expanduser("~"), source_path)
        try:
            real_key = os.path.normcase(os.path.realpath(source_path))
        except OSError:
            real_key = os.path.normcase(os.path.abspath(source_path))
        if not real_key:
            continue
        recipe = cfg.get("strata_provision")
        run_config_path, run_cfg = _resolve_strata_link_run_config(
            link, recipe if isinstance(recipe, dict) else None, strata_bin
        )
        out[real_key] = {
            "model_key": model_key,
            "source_path": source_path,
            "link": link,
            "run_config_path": run_config_path,
            "run_config": run_cfg,
        }
    return out


def scan_strata_prepared(
    strata_files: list[dict],
    overrides_dir: str | None,
    strata_bin: str = "",
    allowed_hosts: str = "*",
) -> list[dict]:
    """Attach readiness to .strata rows and build llama-swap model entries."""
    links = read_strata_file_links(overrides_dir, strata_bin)
    models: list[dict] = []
    for item in strata_files:
        if not isinstance(item, dict):
            continue
        try:
            real_key = os.path.normcase(os.path.realpath(str(item.get("path") or "")))
        except OSError:
            real_key = os.path.normcase(os.path.abspath(str(item.get("path") or "")))
        link = links.get(real_key)
        prepared = bool(link and link.get("run_config_path"))
        installed = bool(strata_bin)
        item["strata_installed"] = installed
        item["prepared"] = prepared
        item["model_key"] = (link or {}).get("model_key") if prepared else None
        item["linked_model"] = item.get("model_key")
        item["run_config"] = (link or {}).get("run_config_path") if prepared else None
        item["run_config_name"] = (
            os.path.basename(item["run_config"]) if item.get("run_config") else None
        )
        item["ready"] = bool(prepared and installed)
        item["loadable"] = bool(prepared and installed)
        if not prepared or not installed or not link:
            continue
        run_config_path = link["run_config_path"]
        run_cfg = link.get("run_config") or {}
        model_key = link["model_key"]
        ctx = _strata_run_config_context(run_cfg) or 16384
        display_name = (
            str(item.get("display_name") or "").strip()
            or str(run_cfg.get("model_name") or run_cfg.get("name") or "").strip()
            or model_key
        )
        models.append(
            {
                "id": model_key,
                "key": model_key,
                "display_name": display_name,
                "type": "llm",
                "publisher": item.get("publisher") or "Strata",
                "quant": "STRATA",
                "quantization": {"name": "STRATA", "level": "STRATA"},
                "params_string": "?",
                "params_b": None,
                "size_bytes": item.get("size_bytes"),
                "max_context_length": ctx,
                "context_length": ctx,
                "default_context_length": ctx,
                "size_class": "large",
                "flags": "strata serve",
                "default_flags": "strata serve",
                "load_overrides": {},
                "load_customized": False,
                "architecture": "strata-file",
                "path": item.get("path"),
                "link_path": item.get("link_path"),
                "rel_path": item.get("rel_path"),
                "is_symlink": bool(item.get("is_symlink")),
                "family_key": None,
                "sharded": False,
                "shard_count": 1,
                "shard_parts": [],
                "shard_missing": [],
                "shard_complete": True,
                "auxiliary": {
                    "ple": [],
                    "mtp": [],
                    "draft": [],
                    "vision": [],
                },
                "aux_selected": {},
                "aux_supported": {},
                "aux_flags_applied": {},
                "source": "strata-file",
                "strata_file": True,
                "strata_file_key": item.get("key") or item.get("id"),
                "strata_source": item.get("path"),
                "strata_run_config": run_config_path,
                "strata_bin": strata_bin,
                "strata_allowed_hosts": allowed_hosts or "*",
                "runtime": strata_bin,
            }
        )
    return models


def render_yaml(models: list[dict], registry_path: str, models_root: str) -> str:
    loadable = [
        m
        for m in models
        if not (m.get("sharded") and not m.get("shard_complete", True))
    ]
    has_strata = any(
        isinstance(m, dict)
        and (m.get("source") == "strata-file" or m.get("strata_run_config"))
        for m in loadable
    )
    lines = [
        "# Generated by llama-swap-scan.py — do not edit by hand.",
        f"# Source models root: {models_root}",
        f"# Registry: {registry_path}",
        f"# Models: {len(loadable)} (one at a time; VRAM is reclaimed on swap/unload)",
    ]
    if has_strata:
        lines.append("healthCheckTimeout: 300")
    lines.append("models:")
    for m in models:
        if m.get("sharded") and not m.get("shard_complete", True):
            missing = ", ".join(m.get("shard_missing") or [])
            lines.append(
                f"  # skipped incomplete shard set: {m.get('id')} (missing: {missing})"
            )
            continue
        if m.get("source") == "strata-file" or m.get("strata_run_config"):
            strata_bin = str(m.get("strata_bin") or m.get("runtime") or "").strip()
            run_config = str(m.get("strata_run_config") or "").strip()
            if not strata_bin or not run_config:
                lines.append(f"  # skipped unprepared .strata model: {m.get('id')}")
                continue
            cmd_parts = [
                strata_bin,
                "serve",
                "--profile",
                run_config,
                "--host",
                "127.0.0.1",
                "--port",
                "${PORT}",
            ]
            cmd = " ".join(shlex_quote(p) for p in cmd_parts)
            allowed = str(m.get("strata_allowed_hosts") or "*").strip() or "*"
            lines.append(f"  {yaml_quote(m['id'])}:")
            lines.append(f"    cmd: {yaml_quote(cmd)}")
            lines.append(
                f"    env: [{yaml_quote('STRATA_ALLOWED_HOSTS=' + allowed)}]"
            )
            lines.append("    checkEndpoint: /health")
            lines.append("    ttl: 1800")
            continue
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
    if not loadable:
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
    ap.add_argument("--strata-bin", default=os.environ.get("STRATA_BIN", ""))
    ap.add_argument(
        "--strata-allowed-hosts",
        default=os.environ.get("LLAMA_SWAP_STRATA_ALLOWED_HOSTS", "*"),
    )
    ap.add_argument("--draft-prefixes", default=None)
    ap.add_argument("--draft-keywords", default=None)
    ap.add_argument("--vision-keywords", default=None)
    ap.add_argument("--old-markers", default=None)
    ap.add_argument("--print-json", action="store_true")
    args = ap.parse_args(argv)

    if any(
        value is not None
        for value in (
            args.draft_prefixes,
            args.draft_keywords,
            args.vision_keywords,
            args.old_markers,
        )
    ):
        configure_companion_rules(
            draft_prefixes=args.draft_prefixes,
            draft_keywords=args.draft_keywords,
            vision_keywords=args.vision_keywords,
            old_markers=args.old_markers,
        )

    root = os.path.abspath(os.path.expanduser(args.models_root))
    if not os.path.isdir(root):
        print(f"models root not found: {root}", file=sys.stderr)
        return 1
    gguf_models, skipped, auxiliary = scan_models(
        root, args.runtime, args.overrides_dir, return_extra=True
    )
    strata_files = scan_strata_files(root)
    strata_bin = detect_strata_bin(args.strata_bin)
    strata_models = scan_strata_prepared(
        strata_files,
        args.overrides_dir,
        strata_bin,
        str(args.strata_allowed_hosts or "*"),
    )
    models = list(gguf_models) + list(strata_models)
    registry = {
        "generated_at": time.time(),
        "models_root": root,
        "runtime": args.runtime,
        "strata_bin": strata_bin or None,
        "strata_allowed_hosts": str(args.strata_allowed_hosts or "*"),
        "overrides_dir": os.path.abspath(os.path.expanduser(args.overrides_dir)) if args.overrides_dir else None,
        "config_path": args.config,
        "models": models,
        "strata_models": strata_models,
        "skipped": skipped,
        "auxiliary": auxiliary,
        "strata_files": strata_files,
        "aux_supported": detect_aux_flags(args.runtime),
        "companion_rules": {
            "draft_prefixes": list(DRAFT_PREFIXES),
            "draft_keywords": list(DRAFT_KEYWORDS),
            "vision_keywords": list(VISION_KEYWORDS),
            "old_markers": list(OLD_MARKERS),
        },
        "vram_budget_gib": VRAM_BUDGET_GIB,
        "ram_budget_gib": RAM_HELPER_GIB,
    }
    yaml_text = render_yaml(models, args.registry, root)
    write_atomic(args.config, yaml_text)
    write_atomic(args.registry, json.dumps(registry, ensure_ascii=False, indent=2) + "\n")
    os.chmod(args.registry, 0o644)
    os.chmod(args.config, 0o644)
    if args.print_json:
        print(json.dumps(registry, ensure_ascii=False, indent=2))
    else:
        print(
            f"scanned {len(gguf_models)} LLM GGUF model(s), "
            f"{len(strata_models)} prepared .strata model(s), "
            f"skipped {len(skipped)} non-LLM file(s)"
        )
        for m in gguf_models:
            print(
                f"  {m['id']:<52} {m['params_string']:>6} {m['quant']:<8} "
                f"{m['size_bytes'] / 1e9:6.2f} GB  ctx={m['context_length']} ({m['size_class']})"
            )
        for m in strata_models:
            print(
                f"  {m['id']:<52} {'STRATA':>6} {'STRATA':<8} "
                f"{(m.get('size_bytes') or 0) / 1e9:6.2f} GB  ctx={m['context_length']} (strata-file)"
            )
        print(f"config:   {args.config}")
        print(f"registry: {args.registry}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
