#!/usr/bin/env python3
"""MiBand PC — Model Context Protocol (MCP) Server (stdio, JSON-RPC 2.0).

Zero third-party dependencies (Python 3.10+ stdlib only).
Connects to a running MiBand PC local HTTP service (Tauri desktop app or `python app.py`),
and automatically falls back to reading local cached health JSON when the app is not running.

Configuration via environment variables (all optional):
  MIBAND_API_URL   Base URL of the running MiBand PC HTTP server (e.g. http://127.0.0.1:8765).
                   If unset, auto-discovers from %LOCALAPPDATA%\\MiBandPC\\logs\\launcher.log
                   or tries http://127.0.0.1:8765.
  MIBAND_DATA_DIR  Override MiBand PC data directory (defaults to %LOCALAPPDATA%\\MiBandPC).
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request
from typing import Any

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "miband-pc-mcp", "version": "0.1.0"}


# ---------------------------------------------------------------------------
# Discovery & HTTP / Cache helpers
# ---------------------------------------------------------------------------
def _data_dir() -> pathlib.Path:
    env = os.environ.get("MIBAND_DATA_DIR", "").strip()
    if env:
        return pathlib.Path(env)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return pathlib.Path(local) / "MiBandPC"
    return pathlib.Path.home() / "MiBandPC"


def _discover_api_urls() -> list[str]:
    urls: list[str] = []
    env_url = os.environ.get("MIBAND_API_URL", "").strip().rstrip("/")
    if env_url:
        urls.append(env_url)

    # Try discovering the latest active port from Tauri launcher.log
    log_path = _data_dir() / "logs" / "launcher.log"
    try:
        if log_path.is_file():
            tail = log_path.read_text(encoding="utf-8", errors="ignore")[-8192:]
            ports = re.findall(r"port=(\d{2,5})", tail)
            for p in reversed(ports[-4:]):
                u = f"http://127.0.0.1:{p}"
                if u not in urls:
                    urls.append(u)
    except Exception:
        pass

    default_url = "http://127.0.0.1:8765"
    if default_url not in urls:
        urls.append(default_url)
    return urls


def _read_api_token() -> str:
    env_tok = os.environ.get("MIBAND_API_TOKEN", "").strip()
    if env_tok:
        return env_tok
    try:
        p = _data_dir() / "state" / "api_token.txt"
        if p.is_file():
            return p.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    return ""


def _http_json(method: str, path: str, body: dict | None = None, timeout: float = 8.0) -> dict[str, Any]:
    last_err: Exception | None = None
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if method.upper() == "POST":
        tok = _read_api_token()
        if tok:
            headers["X-MiBand-Token"] = tok

    for base in _discover_api_urls():
        url = f"{base}{path}"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw.strip() else {}
                if isinstance(parsed, dict):
                    parsed.setdefault("_apiBase", base)
                    return parsed
                return {"data": parsed, "_apiBase": base}
        except urllib.error.HTTPError as e:
            try:
                err_body = e.read().decode("utf-8", errors="replace")
            except Exception:
                err_body = str(e)
            raise RuntimeError(f"HTTP {e.code} from {url}: {err_body[:300]}") from e
        except Exception as e:
            last_err = e
            continue
    raise ConnectionError(
        f"Unable to reach MiBand PC local service (tried {', '.join(_discover_api_urls())}): {last_err}"
    )


def _read_local_cache() -> dict[str, Any]:
    state_dir = _data_dir() / "state"
    out: dict[str, Any] = {"_source": "local_disk_cache", "dataDir": str(_data_dir())}
    for key, fname in (("lastInfo", "last_info.json"), ("health", "health.json"), ("settings", "settings.json")):
        p = state_dir / fname
        try:
            if p.is_file():
                out[key] = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return out


# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------
TOOLS: list[dict[str, Any]] = [
    {
        "name": "miband_get_status",
        "description": (
            "Get current Xiaomi Smart Band status from MiBand PC: connection state, data source "
            "(live/cloud/cache), device info & battery, realtime heart rate/steps/calories, "
            "recent HR history, and current settings. Falls back to local disk cache if app is closed."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "miband_get_health_summary",
        "description": (
            "Get today's health summary: steps, step goal & progress, active calories, walking distance, "
            "moderate-to-vigorous intensity minutes, SpO2 (avg/min/max/latest & timestamp), "
            "resting heart rate, and latest night's sleep duration & stages (deep/light/REM/awake)."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "miband_get_trends",
        "description": (
            "Get multi-day health trends from MiBand PC: daily steps, calories, resting HR, SpO2, "
            "training load, vitality, recent 7-day sleep history, rolling 24-hour hourly steps/HR, "
            "and recent weight records."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {
                    "type": "integer",
                    "description": "Number of recent days to return for daily metrics (1-30, default 7).",
                    "minimum": 1,
                    "maximum": 30,
                    "default": 7,
                },
                "includeHourly24": {
                    "type": "boolean",
                    "description": "Include rolling 24-hour hourly steps & heart rate slots (default true).",
                    "default": True,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "miband_get_workouts",
        "description": (
            "Get detailed workout and training records (up to 12 months): sport type/category, "
            "date & time window, duration, distance, pace, speed, steps, cadence, skip count/frequency, "
            "calories, avg/max HR, 5-zone HR duration breakdown, training load, training effect, "
            "and recovery time, plus monthly aggregates. Supports filtering by month (YYYY-MM), days, or category."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "month": {
                    "type": "string",
                    "description": "Optional month filter in YYYY-MM format (e.g. '2026-12').",
                },
                "days": {
                    "type": "integer",
                    "description": "Optional lookback window in days (1-365) when month is not set.",
                    "minimum": 1,
                    "maximum": 365,
                },
                "category": {
                    "type": "string",
                    "description": "Optional sport key or category filter (e.g. 'running', 'walking', 'rope_skipping', 'outdoor_hiking').",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max workout records to return (default 50, max 200).",
                    "minimum": 1,
                    "maximum": 200,
                    "default": 50,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "miband_get_relatives",
        "description": (
            "Get Xiaomi Cloud shared relatives' health data: each relative's today summary "
            "(steps, goal, calories, distance, intensity, heart rate, SpO2 avg/latest, last night's sleep) "
            "and 7-day daily/sleep trends. Optionally trigger a fresh cloud sync first."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Optional substring filter on relative name/nickname.",
                },
                "sync": {
                    "type": "boolean",
                    "description": "If true, trigger a fresh cloud relatives sync before reading (default false).",
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "miband_sync_health",
        "description": "Trigger an immediate health sync (connected band activity files + Xiaomi Cloud history).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {
                    "type": "integer",
                    "description": "Cloud history range in days (default 30).",
                    "minimum": 1,
                    "maximum": 60,
                    "default": 30,
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "miband_control_band",
        "description": (
            "Send a control action to the Xiaomi Smart Band via MiBand PC: "
            "connect, disconnect, start_hr_stream, stop_hr_stream, sync_time, find_band, stop_find_band."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "connect",
                        "disconnect",
                        "start_hr_stream",
                        "stop_hr_stream",
                        "sync_time",
                        "find_band",
                        "stop_find_band",
                    ],
                    "description": "Control command to execute.",
                }
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "miband_set_overlay",
        "description": "Configure the desktop transparent floating real-time heart rate overlay.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean", "description": "Show or hide the floating HR overlay."},
                "alwaysOnTop": {"type": "boolean", "description": "Keep overlay above all other windows."},
                "clickThrough": {"type": "boolean", "description": "Lock mouse click-through (for gaming)."},
                "theme": {
                    "type": "string",
                    "enum": ["dark", "moon"],
                    "description": "Overlay background theme: 'dark' or 'moon' (moonlight white).",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "miband_update_settings",
        "description": "Update MiBand PC preferences such as daily step goal, hero card theme, or alert thresholds.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "stepGoal": {"type": "integer", "minimum": 1000, "maximum": 100000},
                "heroTheme": {"type": "string", "enum": ["gold", "spectrum"]},
                "hrAlertMax": {"type": "integer", "minimum": 0, "maximum": 220},
                "lowBatteryAlert": {"type": "integer", "minimum": 0, "maximum": 50},
                "autoSyncTime": {"type": "boolean"},
                "autoReconnect": {"type": "boolean"},
            },
            "additionalProperties": False,
        },
    },
]


# ---------------------------------------------------------------------------
# Tool handlers
# ---------------------------------------------------------------------------
def _handle_tool(name: str, args: dict[str, Any]) -> Any:
    if name == "miband_get_status":
        try:
            st = _http_json("GET", "/api/state")
            return {
                "online": True,
                "apiBase": st.get("_apiBase"),
                "connected": st.get("connected"),
                "streaming": st.get("streaming"),
                "source": st.get("source"),
                "lastSync": st.get("lastSync"),
                "appVersion": st.get("appVersion"),
                "device": st.get("device"),
                "realtime": st.get("realtime"),
                "recentHr": (st.get("hrHistory") or [])[-15:],
                "cloud": st.get("cloud"),
                "settings": st.get("settings"),
            }
        except ConnectionError:
            cache = _read_local_cache()
            li = cache.get("lastInfo") or {}
            return {
                "online": False,
                "note": "MiBand PC app is not running; returning local cached state.",
                "device": li.get("device"),
                "realtime": li.get("realtime"),
                "lastSync": li.get("lastSync"),
                "savedAt": li.get("savedAt"),
                "settings": cache.get("settings"),
            }

    if name == "miband_get_health_summary":
        try:
            st = _http_json("GET", "/api/state")
            h = st.get("health") or {}
            rt = st.get("realtime") or {}
            goal = (st.get("settings") or {}).get("stepGoal", 8000)
            return {
                "online": True,
                "source": st.get("source"),
                "lastSync": st.get("lastSync"),
                "todayKey": h.get("todayKey"),
                "stepGoal": goal,
                "realtime": rt,
                "today": h.get("today"),
                "latestSleep": h.get("sleep") or st.get("sleep"),
            }
        except ConnectionError:
            cache = _read_local_cache()
            h = cache.get("health") or {}
            daily = h.get("daily") or {}
            latest_day = max(daily.keys()) if daily else None
            sleeps = h.get("sleep") or []
            return {
                "online": False,
                "note": "MiBand PC app is not running; returning local cached health.json.",
                "latestDate": latest_day,
                "today": daily.get(latest_day) if latest_day else None,
                "latestSleep": sleeps[0] if sleeps else None,
                "updatedAt": h.get("updatedAt"),
            }

    if name == "miband_get_trends":
        days = max(1, min(30, int(args.get("days", 7))))
        include_h24 = bool(args.get("includeHourly24", True))
        try:
            st = _http_json("GET", "/api/state")
            h = st.get("health") or {}
            online = True
        except ConnectionError:
            cache = _read_local_cache()
            h = cache.get("health") or {}
            online = False
        daily = h.get("daily") or {}
        dates = sorted(daily.keys())[-days:]
        res: dict[str, Any] = {
            "online": online,
            "days": len(dates),
            "daily": [daily[d] for d in dates],
            "sleepHistory": (h.get("sleepHistory") or h.get("sleep") or [])[:7],
            "weight": (h.get("weight") or [])[-15:],
            "updatedAt": h.get("updatedAt"),
        }
        if include_h24 and "hourly24" in h:
            res["hourly24"] = h["hourly24"]
        return res

    if name == "miband_get_workouts":
        import time as _time
        try:
            st = _http_json("GET", "/api/state")
            h = st.get("health") or {}
            online = True
        except ConnectionError:
            cache = _read_local_cache()
            h = cache.get("health") or {}
            online = False
        workouts = list(h.get("workouts") or [])
        month_f = str(args.get("month") or "").strip()
        cat_f = str(args.get("category") or "").strip().lower()
        days_f = args.get("days")
        limit = max(1, min(200, int(args.get("limit", 50))))
        if month_f:
            workouts = [w for w in workouts if str(w.get("month") or "").startswith(month_f)]
        elif days_f is not None:
            cutoff = int(_time.time()) - max(1, min(365, int(days_f))) * 86400
            workouts = [w for w in workouts if int(w.get("startTime") or 0) >= cutoff]
        if cat_f:
            workouts = [
                w for w in workouts
                if cat_f in str(w.get("key") or "").lower() or cat_f in str(w.get("category") or "").lower()
            ]
        # Build monthly summary across matched records
        by_month: dict[str, dict[str, Any]] = {}
        for w in workouts:
            ym = str(w.get("month") or "")
            if not ym:
                continue
            m = by_month.setdefault(ym, {"month": ym, "count": 0, "durationSec": 0, "calories": 0, "distanceM": 0})
            m["count"] += 1
            m["durationSec"] += int(w.get("duration") or 0)
            m["calories"] += int(w.get("calories") or 0)
            m["distanceM"] += int(w.get("distance") or 0)
        return {
            "online": online,
            "totalMatched": len(workouts),
            "months": [by_month[k] for k in sorted(by_month.keys(), reverse=True)],
            "workouts": workouts[:limit],
            "updatedAt": h.get("updatedAt"),
        }

    if name == "miband_get_relatives":
        sync_triggered = False
        if bool(args.get("sync", False)):
            try:
                _http_json("POST", "/api/sync-relatives", {})
                sync_triggered = True
            except Exception:
                pass
        try:
            st = _http_json("GET", "/api/state")
            h = st.get("health") or {}
            online = True
        except ConnectionError:
            cache = _read_local_cache()
            h = cache.get("health") or {}
            online = False
        rels = list(h.get("relatives") or [])
        name_f = str(args.get("name") or "").strip().lower()
        if name_f:
            rels = [r for r in rels if name_f in str(r.get("name") or "").lower()]
        return {
            "online": online,
            "syncTriggered": sync_triggered,
            "count": len(rels),
            "relatives": rels,
            "updatedAt": h.get("updatedAt"),
        }

    if name == "miband_sync_health":
        days = max(1, min(60, int(args.get("days", 30))))
        return _http_json("POST", "/api/sync-health", {"days": days})

    if name == "miband_control_band":
        action = str(args.get("action") or "")
        mapping = {
            "connect": ("/api/connect", {}),
            "disconnect": ("/api/disconnect", {}),
            "start_hr_stream": ("/api/heartbeat", {}),
            "stop_hr_stream": ("/api/stop-stream", {}),
            "sync_time": ("/api/sync-time", {}),
            "find_band": ("/api/find-band", {"start": True}),
            "stop_find_band": ("/api/find-band", {"start": False}),
        }
        if action not in mapping:
            raise ValueError(f"Unsupported action: {action}")
        ep, payload = mapping[action]
        return _http_json("POST", ep, payload)

    if name == "miband_set_overlay":
        payload = {k: args[k] for k in ("enabled", "alwaysOnTop", "clickThrough", "theme") if k in args}
        return _http_json("POST", "/api/overlay", payload)

    if name == "miband_update_settings":
        allowed = ("stepGoal", "heroTheme", "hrAlertMax", "lowBatteryAlert", "autoSyncTime", "autoReconnect")
        payload = {k: args[k] for k in allowed if k in args}
        return _http_json("POST", "/api/settings", payload)

    raise ValueError(f"Unknown tool: {name}")


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 stdio transport
# ---------------------------------------------------------------------------
def _send(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _handle_request(req: dict[str, Any]) -> None:
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    # Notifications have no id and require no response
    if req_id is None:
        return

    try:
        if method == "initialize":
            result = {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            tool_name = params.get("name", "")
            tool_args = params.get("arguments") or {}
            try:
                data = _handle_tool(tool_name, tool_args)
                result = {
                    "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}],
                    "isError": False,
                }
            except Exception as e:
                result = {
                    "content": [{"type": "text", "text": f"Error: {type(e).__name__}: {e}"}],
                    "isError": True,
                }
        else:
            _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})
            return

        _send({"jsonrpc": "2.0", "id": req_id, "result": result})
    except Exception as e:
        _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(e)}})


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(req, dict):
            _handle_request(req)


if __name__ == "__main__":
    main()
