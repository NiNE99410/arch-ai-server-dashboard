#!/usr/bin/env python3
"""Read-only MCP server for the Local AI Dashboard (stdlib only).

Speaks newline-delimited JSON-RPC 2.0 over stdin/stdout (MCP stdio transport)
and calls the dashboard's normal HTTP API with a dedicated read-only token
(`X-MCP-Token`). No shell access, no file paths, no write operations.

Configuration (environment):
  MCP_TOKEN          dedicated token (otherwise read from token file)
  MCP_TOKEN_FILE     token file (default: $DASHBOARD_STATE/mcp-token or
                     dashboard/state/mcp-token next to this script)
  MCP_DASHBOARD_URL  dashboard base URL (default: http://127.0.0.1:3001)
  MCP_HTTP_TIMEOUT_SEC  HTTP timeout seconds (default: 20)

Access control lives in dashboard/server.py: the token is only accepted from
localhost / Tailscale (100.64.0.0/10, fd7a:115c:a1e0::/48) and only for a
whitelist of read-only GET endpoints. All other routes still require the
browser session cookie.

Tools (read-only):
  get_system_stats   — CPU / RAM / GPU / loaded models / disk / llama-swap
  get_power_usage    — power summaries for now/hour/day/week/month/year
  get_service_status — llama-swap health + systemd services + config paths
  get_recent_logs    — categorized log tail (system/service/model/api/error)
  list_models        — installed models with load/running state
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

SERVER_NAME = "arch-ai-dashboard-mcp"
SERVER_VERSION = "1.0.0"
SUPPORTED_PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18")
DEFAULT_PROTOCOL = "2024-11-05"

POWER_PERIODS = ("now", "hour", "day", "week", "month", "year")
LOG_CATEGORIES = ("all", "system", "service", "model", "api", "error")
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")

TOOLS = [
    {
        "name": "get_system_stats",
        "description": (
            "Read live system statistics from the dashboard: CPU, RAM/swap, "
            "GPU/VRAM (NVIDIA, AMD, Intel), loaded models, disk and llama-swap status."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_power_usage",
        "description": (
            "Read persisted total power usage summaries (GPU + CPU + base). "
            "Periods: now, hour, day, week, month, year."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "period": {
                    "type": "string",
                    "enum": list(POWER_PERIODS),
                    "default": "day",
                    "description": "Aggregation period for the summary.",
                },
                "include_samples": {
                    "type": "boolean",
                    "default": False,
                    "description": "Also return recent stored power samples.",
                },
                "samples_limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "default": 20,
                    "description": "Number of recent samples when include_samples=true.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_service_status",
        "description": (
            "Read service health for llama-swap and core services (dashboard, "
            "Open WebUI, ComfyUI, Ollama bridge, RGB) plus configured paths."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_recent_logs",
        "description": (
            "Read recent dashboard logs from on-disk categorized log files "
            "(system, service, model, api, error)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "enum": list(LOG_CATEGORIES),
                    "default": "all",
                    "description": "Log category to read.",
                },
                "lines": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 500,
                    "default": 100,
                    "description": "Number of tail lines to return.",
                },
                "level": {
                    "type": "string",
                    "enum": list(LOG_LEVELS),
                    "description": "Optional minimum/exact level filter.",
                },
                "q": {
                    "type": "string",
                    "maxLength": 200,
                    "description": "Optional case-insensitive substring filter.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_models",
        "description": (
            "List installed models known to the dashboard with metadata and "
            "whether each model is currently loaded."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


class ToolError(Exception):
    """Invalid tool arguments (reported as JSON-RPC -32602)."""


def resolve_token(explicit_file: str | None = None) -> str:
    env_token = os.environ.get("MCP_TOKEN", "").strip()
    if env_token:
        return env_token
    token_file = explicit_file or os.environ.get("MCP_TOKEN_FILE", "").strip()
    if not token_file:
        state_dir = os.environ.get("DASHBOARD_STATE", "").strip()
        if state_dir:
            token_file = os.path.join(state_dir, "mcp-token")
        else:
            token_file = os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "state", "mcp-token"
            )
    try:
        with open(token_file, "r", encoding="utf-8") as f:
            token = f.read().strip()
    except OSError as e:
        raise SystemExit(
            f"{SERVER_NAME}: cannot read MCP token file {token_file!r}: {e}. "
            "Start the dashboard once (it creates state/mcp-token) or set MCP_TOKEN."
        )
    if not token:
        raise SystemExit(f"{SERVER_NAME}: MCP token file {token_file!r} is empty")
    return token


class DashboardClient:
    def __init__(self, base_url: str, token: str, timeout: float = 20.0):
        parsed = urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise SystemExit(f"{SERVER_NAME}: invalid dashboard URL {base_url!r}")
        self.base = base_url.rstrip("/")
        self.token = token
        self.timeout = max(1.0, min(120.0, float(timeout)))

    def get(self, path: str, params: dict | None = None):
        url = self.base + path
        clean = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        if clean:
            url += "?" + urlencode(clean)
        req = Request(
            url,
            headers={
                "X-MCP-Token": self.token,
                "Accept": "application/json",
                "User-Agent": f"{SERVER_NAME}/{SERVER_VERSION}",
            },
            method="GET",
        )
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read(8 * 1024 * 1024)
                status = getattr(resp, "status", 200)
            try:
                data = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                data = {"ok": False, "error": "non-JSON response from dashboard"}
            return status, data
        except HTTPError as e:
            raw = b""
            try:
                raw = e.read(64 * 1024)
            except Exception:
                pass
            try:
                data = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                data = {"ok": False, "error": raw.decode("utf-8", "replace")[:500]}
            return e.code, data
        except (URLError, TimeoutError, OSError) as e:
            return 0, {"ok": False, "error": f"dashboard unreachable: {e}"}


def _int_arg(args: dict, name: str, default: int, lo: int, hi: int) -> int:
    val = args.get(name, default)
    if val is None:
        return default
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ToolError(f"{name} must be an integer ({lo}-{hi})")
    if isinstance(val, float) and not val.is_integer():
        raise ToolError(f"{name} must be an integer ({lo}-{hi})")
    n = int(val)
    if n < lo or n > hi:
        raise ToolError(f"{name} out of range ({lo}-{hi})")
    return n


def run_tool(client: DashboardClient, name: str, args: dict) -> tuple[dict, bool]:
    """Execute one read-only tool. Returns (result_payload, is_error)."""
    if name == "get_system_stats":
        if args:
            raise ToolError("get_system_stats takes no arguments")
        status, data = client.get("/api/status")
        return data, status != 200

    if name == "get_power_usage":
        period = str(args.get("period", "day")).strip().lower()
        if period not in POWER_PERIODS:
            raise ToolError(f"period must be one of: {', '.join(POWER_PERIODS)}")
        include_samples = args.get("include_samples", False)
        if not isinstance(include_samples, bool):
            raise ToolError("include_samples must be a boolean")
        samples_limit = _int_arg(args, "samples_limit", 20, 1, 100)
        status, data = client.get("/api/power/summary", {"period": period})
        if status != 200:
            return data, True
        if include_samples:
            sstatus, sdata = client.get(
                "/api/power/samples", {"seconds": 3600, "limit": samples_limit}
            )
            data = {
                "ok": True,
                "summary": data,
                "samples": sdata if sstatus == 200 else None,
                **({"samples_error": sdata} if sstatus != 200 else {}),
            }
        return data, False

    if name == "get_service_status":
        if args:
            raise ToolError("get_service_status takes no arguments")
        hstatus, health = client.get("/api/health/status")
        sstatus, services = client.get("/api/settings/system")
        ok = hstatus == 200 and sstatus == 200
        return {
            "ok": ok,
            "health": health,
            "system": services,
            **(
                {}
                if ok
                else {
                    "errors": [
                        x
                        for x in (
                            health if hstatus != 200 else None,
                            services if sstatus != 200 else None,
                        )
                        if x is not None
                    ]
                }
            ),
        }, not ok

    if name == "get_recent_logs":
        category = str(args.get("category", "all")).strip().lower()
        if category not in LOG_CATEGORIES:
            raise ToolError(f"category must be one of: {', '.join(LOG_CATEGORIES)}")
        lines = _int_arg(args, "lines", 100, 1, 500)
        level = args.get("level")
        if level is not None:
            if not isinstance(level, str) or level.strip().upper() not in LOG_LEVELS:
                raise ToolError(f"level must be one of: {', '.join(LOG_LEVELS)}")
            level = level.strip().upper()
        q = args.get("q")
        if q is not None:
            if not isinstance(q, str) or len(q) > 200:
                raise ToolError("q must be a string up to 200 characters")
            q = q.strip()
        status, data = client.get(
            "/api/logs/stream",
            {"category": category, "lines": lines, "level": level, "q": q},
        )
        return data, status != 200

    if name == "list_models":
        if args:
            raise ToolError("list_models takes no arguments")
        status, data = client.get("/api/models")
        return data, status != 200

    raise ToolError(f"unknown tool: {name}")


def _tool_response(client: DashboardClient, name: str, args: dict) -> dict:
    try:
        payload, is_error = run_tool(client, name, args)
    except ToolError:
        raise
    except Exception as e:  # defensive: never crash the stdio loop
        payload, is_error = {"ok": False, "error": f"tool failed: {e}"}, True
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    result = {
        "content": [{"type": "text", "text": text}],
        "isError": bool(is_error),
    }
    if isinstance(payload, dict):
        result["structuredContent"] = payload
    elif isinstance(payload, list):
        result["structuredContent"] = {"items": payload}
    return result


def _rpc_result(req_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_message(client: DashboardClient, msg, session: dict):
    """Handle one JSON-RPC message; return response dict or None."""
    if not isinstance(msg, dict):
        return _rpc_error(None, -32600, "invalid request")
    has_id = "id" in msg
    req_id = msg.get("id")
    method = msg.get("method")
    if not isinstance(method, str) or not method:
        if not has_id:
            return None
        return _rpc_error(req_id, -32600, "invalid request: method required")
    params = msg.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        if not has_id:
            return None
        return _rpc_error(req_id, -32602, "params must be an object")

    # notifications (no id) never get a response
    if not has_id:
        if method == "notifications/initialized":
            session["initialized"] = True
        return None

    if method == "initialize":
        requested = params.get("protocolVersion")
        protocol = (
            requested if isinstance(requested, str) and requested in SUPPORTED_PROTOCOLS
            else DEFAULT_PROTOCOL
        )
        session["protocolVersion"] = protocol
        return _rpc_result(
            req_id,
            {
                "protocolVersion": protocol,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "instructions": (
                    "Read-only access to the Local AI Dashboard (system stats, "
                    "power usage, service health, logs, models)."
                ),
            },
        )

    if method == "ping":
        return _rpc_result(req_id, {})

    if method == "tools/list":
        return _rpc_result(req_id, {"tools": TOOLS})

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments", {})
        if not isinstance(name, str) or not name:
            return _rpc_error(req_id, -32602, "tool name is required")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return _rpc_error(req_id, -32602, "tool arguments must be an object")
        known = {t["name"] for t in TOOLS}
        if name not in known:
            return _rpc_error(req_id, -32602, f"unknown tool: {name}")
        try:
            result = _tool_response(client, name, args)
        except ToolError as e:
            return _rpc_error(req_id, -32602, str(e))
        return _rpc_result(req_id, result)

    return _rpc_error(req_id, -32601, f"method not found: {method}")


def _write_response(obj) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def process_line(client: DashboardClient, line: str, session: dict):
    line = line.strip()
    if not line:
        return None
    try:
        msg = json.loads(line)
    except Exception:
        return _rpc_error(None, -32700, "parse error")
    if isinstance(msg, list):
        if not msg:
            return _rpc_error(None, -32600, "invalid request: empty batch")
        out = []
        for item in msg:
            resp = handle_message(client, item, session)
            if resp is not None:
                out.append(resp)
        return out or None
    return handle_message(client, msg, session)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="mcp_server.py",
        description="Read-only MCP stdio server for the Local AI Dashboard",
    )
    ap.add_argument(
        "--url",
        default=(
            os.environ.get("MCP_DASHBOARD_URL")
            or os.environ.get("DASHBOARD_URL")
            or "http://127.0.0.1:3001"
        ),
        help="dashboard base URL (default: http://127.0.0.1:3001)",
    )
    ap.add_argument(
        "--token-file",
        default=None,
        help="file containing the MCP token (default: $MCP_TOKEN_FILE or state/mcp-token)",
    )
    ap.add_argument(
        "--timeout",
        type=float,
        default=float(os.environ.get("MCP_HTTP_TIMEOUT_SEC", "20") or 20),
        help="HTTP timeout in seconds (default: 20)",
    )
    args = ap.parse_args(argv)

    token = resolve_token(args.token_file)
    client = DashboardClient(args.url, token, timeout=args.timeout)
    session = {"initialized": False}

    for line in sys.stdin:
        try:
            resp = process_line(client, line, session)
        except Exception as e:  # pragma: no cover - defensive
            print(f"{SERVER_NAME}: internal error: {e}", file=sys.stderr, flush=True)
            resp = _rpc_error(None, -32603, "internal error")
        if resp is not None:
            _write_response(resp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
