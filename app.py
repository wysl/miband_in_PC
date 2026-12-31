"""小米手环 11 · PC 伴侣 —— 本地 UI 服务 + Edge 应用窗口启动器。

用法:
  python app.py                 # 启动 http://127.0.0.1:8765 并用 Edge --app 打开窗口
  python app.py --no-browser    # 只启动服务（便于调试/自动化）
  python app.py --port 8800     # 换端口

设计:
  - 后端复用 spp_band.py（经典蓝牙 SPP 连接/鉴权/读取/实时心率/查找手环）
  - 前端是 web/index.html + app.css + app.js；GET /api/events 用 SSE 推送状态，POST /api/* 触发操作
  - 手环会话跑在后台线程的 asyncio event loop 中；HTTP 线程通过 run_coroutine_threadsafe 提交任务
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import io
import json
import logging
import mimetypes
import os
import pathlib
import queue as queuelib
import re
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

SOURCE_ROOT = pathlib.Path(__file__).resolve().parent
if getattr(sys, "frozen", False):
    BUNDLE_ROOT = pathlib.Path(getattr(sys, "_MEIPASS", SOURCE_ROOT))
    ROOT = pathlib.Path(
        os.environ.get("MIBAND_DATA_DIR")
        or (pathlib.Path(os.environ.get("LOCALAPPDATA") or pathlib.Path.home()) / "MiBandPC")
    )
    WEB = BUNDLE_ROOT / "web"
else:
    ROOT = SOURCE_ROOT
    WEB = ROOT / "web"
STATE = ROOT / "state"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

from band import DEFAULT_ADDR  # noqa: E402
import crypto_store  # noqa: E402
import spp_band  # noqa: E402
import health as health_mod  # noqa: E402
from spp_band import cmd_realtime, parse_realtime, open_session, open_ble_session, open_hr_broadcast_session  # noqa: E402

BAND_LOGGER = logging.getLogger("band")
MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:\-]?){5}[0-9A-Fa-f]{2}$")

DEFAULT_SETTINGS = {
    "stepGoal": 8000,
    "autoSyncTime": True,
    "autoReconnect": False,
    "hrAlertMax": 0,
    "lowBatteryAlert": 20,
    "autoStart": False,
    "transport": "spp",  # spp | ble | hr_broadcast | auto
    "overlayEnabled": False,
    "overlayAlwaysOnTop": True,
    "overlayClickThrough": False,
    "overlayTheme": "dark",  # moon | dark
    "heroTheme": "gold",     # gold | spectrum
}


def _normalize_mac(raw: str) -> str:
    clean = raw.strip().replace("-", "").replace(":", "").upper()
    if len(clean) == 12 and all(c in "0123456789ABCDEF" for c in clean):
        return ":".join(clean[i:i + 2] for i in range(0, 12, 2))
    return raw.strip().upper()


def _read_config() -> dict:
    p = ROOT / "config.json"
    try:
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _write_config(cfg: dict):
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def _read_settings() -> dict:
    out = dict(DEFAULT_SETTINGS)
    p = STATE / "settings.json"
    try:
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k in DEFAULT_SETTINGS:
                    if k in data:
                        out[k] = data[k]
    except Exception:
        pass
    try:
        out["stepGoal"] = max(1000, min(100000, int(out["stepGoal"])))
    except Exception:
        out["stepGoal"] = 8000
    try:
        out["hrAlertMax"] = max(0, min(220, int(out["hrAlertMax"])))
    except Exception:
        out["hrAlertMax"] = 0
    out["autoSyncTime"] = bool(out["autoSyncTime"])
    out["autoReconnect"] = bool(out["autoReconnect"])
    try:
        out["lowBatteryAlert"] = max(0, min(50, int(out.get("lowBatteryAlert", 20))))
    except Exception:
        out["lowBatteryAlert"] = 20
    out["autoStart"] = bool(out.get("autoStart", False))
    if out.get("transport") not in ("spp", "ble", "hr_broadcast", "auto"):
        out["transport"] = "spp"
    out["overlayEnabled"] = bool(out.get("overlayEnabled", False))
    out["overlayAlwaysOnTop"] = bool(out.get("overlayAlwaysOnTop", True))
    out["overlayClickThrough"] = bool(out.get("overlayClickThrough", False))
    if out.get("overlayTheme") not in ("moon", "dark"):
        out["overlayTheme"] = "dark"
    return out


def _apply_windows_autostart(enable: bool) -> bool:
    """写入或移除 Windows 当前用户开机自启项（HKCU\\...\\Run\\MiBandPC，无需管理员权限）。"""
    if sys.platform != "win32":
        return False
    try:
        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enable:
                exe = os.environ.get("MIBAND_EXE_PATH", "").strip()
                if exe and pathlib.Path(exe).exists():
                    val = f'"{exe}" --minimized'
                else:
                    val = f'"{sys.executable}" "{pathlib.Path(__file__).resolve()}" --no-browser'
                winreg.SetValueEx(key, "MiBandPC", 0, winreg.REG_SZ, val)
            else:
                try:
                    winreg.DeleteValue(key, "MiBandPC")
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


def _write_settings(settings: dict):
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")


def _find_token_path() -> pathlib.Path | None:
    for p in (ROOT / "token.json", SOURCE_ROOT.parent / "token.json", STATE / "owner_token.json"):
        if p.exists():
            return p
    return None


def _read_cloud_meta() -> dict:
    """返回小米账号云端登录状态（脱敏，仅返回是否已登录与脱敏 UID）。"""
    tp = _find_token_path()
    meta = {"loggedIn": False, "uid": "", "qrState": "idle", "qrHint": "", "qrVer": 0}
    if tp is None:
        return meta
    try:
        data = crypto_store.read_secret_json(tp)
        if not isinstance(data, dict):
            return meta
        uid = str(data.get("user_id") or data.get("userId") or "")
        if uid:
            meta["loggedIn"] = True
            meta["uid"] = f"{uid[:3]}****{uid[-3:]}" if len(uid) > 6 else uid
    except Exception:
        pass
    return meta
def _read_key_meta() -> dict:
    """只返回脱敏后的密钥状态与设备元信息，绝不向前端暴露明文 auth key。"""
    meta = {"hasKey": False, "keyPreview": "", "hasPhoneId": False, "name": "", "mac": "", "model": ""}
    p = STATE / "band_key.json"
    try:
        if p.exists():
            recs = crypto_store.read_secret_json(p) or []
            rec = next((r for r in recs if isinstance(r, dict) and r.get("key") and str(r.get("model", "")).startswith("miwear")), None)
            if rec is None and recs:
                rec = next((r for r in recs if isinstance(r, dict) and r.get("key")), None)
            if rec:
                k = str(rec.get("key") or "").strip()
                meta["hasKey"] = len(k) == 32
                meta["keyPreview"] = f"{k[:4]}••••{k[-4:]}" if len(k) >= 8 else ""
                meta["hasPhoneId"] = bool(str(rec.get("phone_id") or "").strip())
                meta["name"] = str(rec.get("name") or "")
                meta["mac"] = str(rec.get("mac") or "")
                meta["model"] = str(rec.get("model") or "")
    except Exception:
        pass
    return meta


def resolve_band_address() -> str:
    env = os.environ.get("MIBAND_ADDR", "").strip()
    if env and env.upper() != "AA:BB:CC:DD:EE:FF":
        return _normalize_mac(env)
    cfg_addr = str(_read_config().get("address") or "").strip()
    if cfg_addr and cfg_addr.upper() != "AA:BB:CC:DD:EE:FF":
        return _normalize_mac(cfg_addr)
    key_mac = _read_key_meta().get("mac", "").strip()
    if key_mac and key_mac.upper() != "AA:BB:CC:DD:EE:FF":
        return _normalize_mac(key_mac)
    if DEFAULT_ADDR and DEFAULT_ADDR.upper() != "AA:BB:CC:DD:EE:FF":
        return _normalize_mac(DEFAULT_ADDR)
    return ""


def _normalize_hr_history(raw) -> list[dict]:
    out = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if isinstance(item, dict) and item.get("v") is not None:
            try:
                v = int(item["v"])
                if v > 10:
                    out.append({"t": str(item.get("t") or ""), "v": v})
            except Exception:
                pass
        elif isinstance(item, (int, float)) and item > 10:
            out.append({"t": "", "v": int(item)})
    return out[-60:]


class Service:
    def __init__(self):
        self.lock = threading.RLock()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.thread: threading.Thread | None = None
        self.ready = threading.Event()
        self.session = None
        self.stream_task: asyncio.Task | None = None
        self.battery_task: asyncio.Task | None = None
        self.auto_sync_task: asyncio.Task | None = None
        self.cloud_poll_task: asyncio.Task | None = None
        self.reconnect_task: asyncio.Task | None = None
        self.qr_task: asyncio.Task | None = None
        self._qr_png: bytes = b""
        self._manual_disconnect = False
        self._auto_syncing = False
        self._cloud_poll_sig: tuple | None = None
        self._last_live_hr_ts: int = 0
        self._realtime_date: str = time.strftime("%Y-%m-%d")
        self._last_cache_save = 0.0
        self.subscribers: set = set()
        self._cached_payload: bytes = b"{}"
        self.state = self._initial_state()
        self._cached_payload = self._encode_state()
        BAND_LOGGER.setLevel(logging.INFO)
        handler = _StateLogHandler(self)
        handler.setLevel(logging.INFO)
        BAND_LOGGER.addHandler(handler)

    # ------------------------------------------------------------ state
    @staticmethod
    def _initial_state() -> dict:
        settings = _read_settings()
        key_meta = _read_key_meta()
        addr = resolve_band_address()
        cloud_meta = _read_cloud_meta()
        st = {
            "connected": False,
            "busy": False,
            "busyLabel": "",
            "streaming": False,
            "reconnecting": False,
            "device": {
                "name": key_meta.get("name") or "Xiaomi Smart Band",
                "model": "—",
                "firmware": "—",
                "serial": "—",
                "address": addr,
                "battery": 0,
                "batteryState": 0,
            },
            "realtime": {"steps": 0, "calories": 0, "standingHours": 0, "heartRate": None, "hrTime": ""},
            "hrHistory": [],
            "lastSync": "--:--",
            "source": "cloud" if cloud_meta.get("loggedIn") else "cache",
            "timeSynced": False,
            "settings": settings,
            "tauriDesktop": bool(os.environ.get("MIBAND_TAURI_CTL")),
            "appVersion": os.environ.get("MIBAND_APP_VERSION", "0.1.10"),
            "config": {
                "address": addr,
                "hasKey": key_meta["hasKey"],
                "keyPreview": key_meta["keyPreview"],
                "hasPhoneId": key_meta["hasPhoneId"],
            },
            "cloud": cloud_meta,
            "log": [],
        }
        # 从上一次真实运行保存的缓存中恢复设备信息与实时测量值
        try:
            p = STATE / "last_info.json"
            if p.exists():
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    info_dev = (data.get("info") or {}).get("device") if isinstance(data.get("info"), dict) else None
                    dev = data.get("device") if isinstance(data.get("device"), dict) else info_dev
                    if isinstance(dev, dict):
                        for k in ("name", "model", "firmware", "serial", "battery", "batteryState"):
                            if dev.get(k) not in (None, "", "—"):
                                st["device"][k] = dev[k]
                    info_batt = (data.get("info") or {}).get("battery") if isinstance(data.get("info"), dict) else None
                    if isinstance(info_batt, dict):
                        if info_batt.get("level") is not None:
                            st["device"]["battery"] = info_batt["level"]
                        if info_batt.get("state") is not None:
                            st["device"]["batteryState"] = info_batt["state"]
                    if data.get("lastSync"):
                        st["lastSync"] = str(data["lastSync"])
                    today_str = time.strftime("%Y-%m-%d")
                    saved_date = str(data.get("date") or str(data.get("savedAt") or "")[:10])
                    same_day = (saved_date == today_str)
                    rt = data.get("realtime")
                    if same_day and isinstance(rt, dict):
                        for k in ("steps", "calories", "standingHours", "heartRate", "hrTime", "restingHr"):
                            if rt.get(k) is not None:
                                st["realtime"][k] = rt[k]
                    elif same_day and isinstance(rt, list):
                        last = {}
                        hist = []
                        for s in rt:
                            if not isinstance(s, dict):
                                continue
                            for k in ("steps", "calories", "standingHours"):
                                if s.get(k) is not None:
                                    last[k] = s[k]
                            hr = s.get("heartRate")
                            if hr and hr > 10:
                                last["heartRate"] = hr
                                hist.append({"t": "", "v": int(hr)})
                        st["realtime"].update(last)
                        if hist:
                            st["hrHistory"] = hist[-60:]
                    if same_day and data.get("hrHistory"):
                        st["hrHistory"] = _normalize_hr_history(data["hrHistory"])
        except Exception:
            pass
        try:
            st["health"] = health_mod.summary_for_ui()
            if st["health"].get("sleep"):
                st["sleep"] = st["health"]["sleep"]
            today = st["health"].get("today") or {}
            if today.get("steps") and today["steps"] > (st["realtime"].get("steps") or 0):
                st["realtime"]["steps"] = today["steps"]
            if today.get("activeCalories") is not None and (st["realtime"].get("calories") or 0) == 0:
                st["realtime"]["calories"] = today["activeCalories"]
            if today.get("standHours") is not None:
                st["realtime"]["standingHours"] = today["standHours"]
            if today.get("hrResting"):
                st["realtime"]["restingHr"] = today["hrResting"]
        except Exception:
            st["health"] = {"sleep": None, "sleepHistory": [], "daily": {}, "today": None, "hourly": {}}
        return st

    def _persist_cache(self, force: bool = False):
        now = time.monotonic()
        if not force and (now - self._last_cache_save) < 30.0:
            return
        self._last_cache_save = now
        try:
            STATE.mkdir(parents=True, exist_ok=True)
            with self.lock:
                payload = {
                    "device": dict(self.state["device"]),
                    "realtime": dict(self.state["realtime"]),
                    "hrHistory": list(self.state.get("hrHistory") or [])[-60:],
                    "lastSync": self.state.get("lastSync"),
                    "date": time.strftime("%Y-%m-%d"),
                    "savedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
            (STATE / "last_info.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass

    def _encode_state(self) -> bytes:
        with self.lock:
            return json.dumps(self.state, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    def snapshot_bytes(self) -> bytes:
        with self.lock:
            return self._cached_payload

    def snapshot(self) -> dict:
        return json.loads(self.snapshot_bytes().decode("utf-8"))

    def patch(self, **kw):
        with self.lock:
            self.state.update(kw)
        self._broadcast()

    def patch_device(self, **kw):
        with self.lock:
            self.state["device"].update(kw)
        self._broadcast()

    def patch_realtime(self, **kw):
        with self.lock:
            self.state["realtime"].update(kw)
        self._broadcast()

    def add_log(self, text: str, level: str = "info"):
        line = f"{time.strftime('%H:%M:%S')}  {text}"
        with self.lock:
            self.state["log"].append({"t": line, "level": level})
            if len(self.state["log"]) > 300:
                del self.state["log"][:-300]
        self._broadcast()

    def clear_log(self):
        with self.lock:
            self.state["log"] = []
        self._broadcast()

    # ------------------------------------------------------------ SSE pub/sub
    def _broadcast(self):
        """把最新状态序列化一次后推给所有 SSE 订阅者（队列满时丢弃旧快照，不阻塞业务线程）。"""
        try:
            payload = self._encode_state()
        except Exception:
            return
        with self.lock:
            self._cached_payload = payload
            subs = list(self.subscribers)
        for q in subs:
            try:
                while q.full():
                    q.get_nowait()
                q.put_nowait(payload)
            except Exception:
                pass

    def subscribe(self) -> queuelib.Queue:
        q: queuelib.Queue = queuelib.Queue(maxsize=8)
        with self.lock:
            self.subscribers.add(q)
            payload = self._cached_payload
        try:
            q.put_nowait(payload)
        except Exception:
            pass
        return q

    def unsubscribe(self, q):
        with self.lock:
            self.subscribers.discard(q)

    # ------------------------------------------------------------ worker
    def start(self):
        last_sync = self.state.get("lastSync") or "--:--"
        self.add_log(f"UI 服务已启动，已载入本地缓存（最近同步 {last_sync}）")
        self.thread = threading.Thread(target=self._thread_main, name="band-loop", daemon=True)
        self.thread.start()
        self.ready.wait(5)
        self.submit(self._start_auto_sync())

    def _thread_main(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.ready.set()
        self.loop.run_forever()

    def submit(self, coro):
        if self.loop is None:
            raise RuntimeError("worker loop not ready")
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    # ------------------------------------------------------------ settings & config
    def update_settings(self, data: dict) -> dict:
        with self.lock:
            cur = dict(self.state.get("settings") or DEFAULT_SETTINGS)
        if "stepGoal" in data:
            cur["stepGoal"] = max(1000, min(100000, int(data["stepGoal"])))
        if "autoSyncTime" in data:
            cur["autoSyncTime"] = bool(data["autoSyncTime"])
        if "autoReconnect" in data:
            cur["autoReconnect"] = bool(data["autoReconnect"])
        if "hrAlertMax" in data:
            cur["hrAlertMax"] = max(0, min(220, int(data["hrAlertMax"])))
        if "lowBatteryAlert" in data:
            cur["lowBatteryAlert"] = max(0, min(50, int(data["lowBatteryAlert"])))
        if "autoStart" in data:
            want_as = bool(data["autoStart"])
            if _apply_windows_autostart(want_as):
                cur["autoStart"] = want_as
        if "transport" in data and data["transport"] in ("spp", "ble", "hr_broadcast", "auto"):
            cur["transport"] = data["transport"]
        if "overlayEnabled" in data:
            cur["overlayEnabled"] = bool(data["overlayEnabled"])
        if "overlayAlwaysOnTop" in data:
            cur["overlayAlwaysOnTop"] = bool(data["overlayAlwaysOnTop"])
        if "overlayClickThrough" in data:
            cur["overlayClickThrough"] = bool(data["overlayClickThrough"])
        if "overlayTheme" in data and data["overlayTheme"] in ("moon", "dark"):
            cur["overlayTheme"] = data["overlayTheme"]
        if "heroTheme" in data and data["heroTheme"] in ("gold", "spectrum"):
            cur["heroTheme"] = data["heroTheme"]
        _write_settings(cur)
        self.patch(settings=cur)
        self.add_log(
            f"已保存设置：步数目标 {cur['stepGoal']}，通道={cur['transport'].upper()}，"
            f"自动对时={'开' if cur['autoSyncTime'] else '关'}，"
            f"断线自动重连={'开' if cur['autoReconnect'] else '关'}，"
            f"开机自启={'开' if cur['autoStart'] else '关'}",
            "ok",
        )
        return cur

    def _notify_tauri(self, path: str, payload: dict) -> bool:
        ctl = os.environ.get("MIBAND_TAURI_CTL", "").strip().rstrip("/")
        if not ctl:
            return False
        try:
            import urllib.request
            hdrs = {"Content-Type": "application/json"}
            ctl_tok = os.environ.get("MIBAND_TAURI_CTL_TOKEN", "").strip()
            if ctl_tok:
                hdrs["X-MiBand-Ctl-Token"] = ctl_tok
            req = urllib.request.Request(
                f"{ctl}{path}",
                data=json.dumps(payload).encode("utf-8"),
                headers=hdrs,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=2.0) as r:
                return r.status == 200
        except Exception as e:
            self.add_log(f"通知桌面外壳失败：{type(e).__name__}", "warn")
            return False

    def update_overlay(self, data: dict) -> dict:
        with self.lock:
            cur = dict(self.state.get("settings") or DEFAULT_SETTINGS)
        if "enabled" in data:
            cur["overlayEnabled"] = bool(data["enabled"])
        if "alwaysOnTop" in data:
            cur["overlayAlwaysOnTop"] = bool(data["alwaysOnTop"])
        if "clickThrough" in data:
            cur["overlayClickThrough"] = bool(data["clickThrough"])
        if "theme" in data and data["theme"] in ("moon", "dark"):
            cur["overlayTheme"] = data["theme"]
        _write_settings(cur)
        self.patch(settings=cur)
        native_ok = self._notify_tauri("/overlay", {
            "enabled": cur["overlayEnabled"],
            "alwaysOnTop": cur["overlayAlwaysOnTop"],
            "clickThrough": cur["overlayClickThrough"],
            "theme": cur["overlayTheme"],
        })
        return {"settings": cur, "native": native_ok}

    def start_overlay_drag(self) -> bool:
        return self._notify_tauri("/overlay/drag", {})

    def window_action(self, action: str) -> bool:
        if action not in ("drag", "minimize", "close"):
            return False
        return self._notify_tauri(f"/window/{action}", {})

    def update_config(self, data: dict) -> dict:
        addr = str(data.get("address") or "").strip()
        if addr:
            if not MAC_RE.match(addr):
                raise ValueError("蓝牙 MAC 地址格式不正确（示例：AA:BB:CC:DD:EE:FF）")
            addr = _normalize_mac(addr)
            cfg = _read_config()
            cfg["address"] = addr
            _write_config(cfg)

        auth_key = str(data.get("authKey") or "").strip().lower().removeprefix("0x")
        phone_id = str(data.get("phoneId") or "").strip()
        dev_name = str(data.get("name") or "").strip()
        if auth_key or phone_id or dev_name:
            if auth_key and (len(auth_key) != 32 or not all(c in "0123456789abcdef" for c in auth_key)):
                raise ValueError("Auth Key 必须是 32 位十六进制字符串")
            STATE.mkdir(parents=True, exist_ok=True)
            kp = STATE / "band_key.json"
            recs = []
            try:
                if kp.exists():
                    recs = crypto_store.read_secret_json(kp)
                    if not isinstance(recs, list):
                        recs = []
            except Exception:
                recs = []
            target = next((r for r in recs if isinstance(r, dict) and str(r.get("model", "")).startswith("miwear")), None)
            if target is None:
                target = {"name": dev_name or "Xiaomi Smart Band", "model": "miwear.watch.band"}
                recs.insert(0, target)
            if addr:
                target["mac"] = addr
            if auth_key:
                target["key"] = auth_key
            if phone_id:
                target["phone_id"] = phone_id
            if dev_name:
                target["name"] = dev_name
            crypto_store.write_secret_json(kp, recs)

        new_addr = resolve_band_address()
        km = _read_key_meta()
        new_cfg = {
            "address": new_addr,
            "hasKey": km["hasKey"],
            "keyPreview": km["keyPreview"],
            "hasPhoneId": km["hasPhoneId"],
        }
        self.patch_device(address=new_addr, name=km["name"] or self.state["device"]["name"])
        self.patch(config=new_cfg)
        self.add_log(f"设备配置已更新：MAC={new_addr or '未设置'}，密钥={'已配置' if km['hasKey'] else '未配置'}", "ok")
        return new_cfg

    async def _scan_ble(self, seconds: float = 5.0) -> list[dict]:
        from bleak import BleakScanner
        found = await BleakScanner.discover(timeout=max(2.0, min(12.0, seconds)), return_adv=True)
        rows = []
        for addr, (dev, adv) in found.items():
            name = (dev.name or "").strip()
            rssi = getattr(adv, "rssi", None)
            is_xiaomi = bool(
                any(k in name.lower() for k in ("xiaomi", "mi band", "smart band", "redmi"))
                or (0x038F in (getattr(adv, "manufacturer_data", None) or {}))
            )
            rows.append({
                "address": _normalize_mac(addr),
                "name": name or "(未命名设备)",
                "rssi": rssi if rssi is not None else -99,
                "isXiaomi": is_xiaomi,
            })
        rows.sort(key=lambda r: (0 if r["isXiaomi"] else 1, -(r["rssi"] or -99)))
        return rows[:30]

    def scan_ble_sync(self, seconds: float = 5.0) -> list[dict]:
        fut = self.submit(self._scan_ble(seconds))
        return fut.result(timeout=seconds + 8.0)

    # ------------------------------------------------------------ Xiaomi cloud QR login
    def _patch_cloud(self, **kw):
        with self.lock:
            self.state.setdefault("cloud", _read_cloud_meta()).update(kw)
        self._broadcast()

    def get_qr_png(self) -> bytes:
        with self.lock:
            return self._qr_png

    async def _qr_login_flow(self):
        """在后台执行小米账号扫码登录：下载二维码 → 等待手机扫码 → 保存 token → 自动拉取手环密钥与云端历史。"""
        root_parent = SOURCE_ROOT.parent
        mf_src = root_parent / "mi-fitness" / "src"
        if mf_src.exists() and str(mf_src) not in sys.path:
            sys.path.insert(0, str(mf_src))
        self._patch_cloud(qrState="loading", qrHint="正在获取小米登录二维码…")
        self.add_log("开始小米账号扫码登录：正在获取二维码…")
        try:
            import httpx
            from mi_fitness.auth import XiaomiAuth
            from mi_fitness import MiHealthClient
        except Exception as e:
            msg = f"当前环境缺少 mi_fitness 云端模块：{type(e).__name__}: {e}"
            self._patch_cloud(qrState="error", qrHint=msg)
            self.add_log(msg, "err")
            return

        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=True) as hc:
                async def on_qr(qr_image_url: str, login_url: str):
                    png = b""
                    try:
                        r = await hc.get(qr_image_url)
                        if r.status_code == 200 and r.content:
                            png = r.content
                    except Exception:
                        png = b""
                    if not png and login_url:
                        try:
                            import qrcode
                            img = qrcode.make(login_url)
                            buf = io.BytesIO()
                            img.save(buf, format="PNG")
                            png = buf.getvalue()
                        except Exception:
                            pass
                    if not png:
                        raise RuntimeError("无法获取登录二维码图片")
                    with self.lock:
                        self._qr_png = png
                        ver = int(self.state.get("cloud", {}).get("qrVer") or 0) + 1
                    self._patch_cloud(qrState="ready", qrHint="请用手机（微信 / 小米运动健康 / 浏览器）扫码并确认登录", qrVer=ver)
                    self.add_log("小米登录二维码已生成，请使用手机扫码确认", "ok")

                async with XiaomiAuth() as auth:
                    await auth.login_qr(qr_callback=on_qr, max_wait=240)
                    ROOT.mkdir(parents=True, exist_ok=True)
                    STATE.mkdir(parents=True, exist_ok=True)
                    token_dst = ROOT / "token.json"
                    tok_obj = json.loads(auth.token.model_dump_json())
                    crypto_store.write_secret_json(token_dst, tok_obj)
                    crypto_store.write_secret_json(STATE / "owner_token.json", tok_obj)
                    uid = str(getattr(auth.token, "user_id", "") or "")
                    self.add_log(f"小米账号登录成功（UID={uid[:3]}****{uid[-3:] if len(uid) > 6 else uid}）", "ok")

            # 自动拉取该账号下绑定的手环密钥与 MAC
            self._patch_cloud(qrState="syncing", qrHint="登录成功，正在自动读取手环密钥与云端历史…")
            try:
                client = crypto_store.open_mi_client(ROOT / "token.json")
                resp = await client._request("POST", "/app/v1/source/get_source_list", params={"page_size": 50, "status": 1})
                lst = ((resp.get("result") or {}).get("list")) or []
                saved = []
                first_mac = ""
                for src in lst:
                    detail = src.get("detail") or {}
                    if isinstance(detail, str):
                        try:
                            detail = json.loads(detail)
                        except Exception:
                            detail = {}
                    key = None
                    for f in ("encrypt_key", "encryptKey", "auth_key", "authKey", "token"):
                        v = detail.get(f)
                        if isinstance(v, str) and len(v.strip().lower().removeprefix("0x")) == 32:
                            key = v.strip().lower().removeprefix("0x")
                            break
                    mac = str(detail.get("mac") or src.get("mac") or "").strip()
                    if mac and key and not first_mac:
                        first_mac = _normalize_mac(mac)
                    saved.append({
                        "name": src.get("name"),
                        "model": src.get("model"),
                        "did": src.get("did") or src.get("identifier"),
                        "mac": _normalize_mac(mac) if mac else "",
                        "key": key,
                        "phone_id": detail.get("phone_id") or detail.get("virtualAppID") or "",
                    })
                if any(r.get("key") for r in saved):
                    crypto_store.write_secret_json(STATE / "band_key.json", saved)
                    if first_mac and not resolve_band_address():
                        cfg = _read_config()
                        cfg["address"] = first_mac
                        _write_config(cfg)
                    new_addr = resolve_band_address()
                    km = _read_key_meta()
                    self.patch_device(address=new_addr, name=km["name"] or self.state["device"]["name"])
                    self.patch(config={
                        "address": new_addr,
                        "hasKey": km["hasKey"],
                        "keyPreview": km["keyPreview"],
                        "hasPhoneId": km["hasPhoneId"],
                    })
                    self.add_log(f"已自动获取手环密钥（共 {len(saved)} 台设备）", "ok")
            except Exception as e:
                self.add_log(f"自动读取手环密钥失败（不影响云端同步）：{type(e).__name__}: {str(e)[:120]}", "warn")

            # 自动拉取一次近 30 天云端历史
            try:
                await health_mod.sync_cloud_health(days=30, sleep_days=7, log_fn=self.add_log)
                self._refresh_health_state()
            except Exception as e:
                self.add_log(f"登录后云端数据同步失败：{type(e).__name__}: {str(e)[:120]}", "warn")

            meta = _read_cloud_meta()
            meta["qrState"] = "done"
            meta["qrHint"] = "已登录小米账号并完成云端同步"
            with self.lock:
                self._qr_png = b""
                self.state["cloud"] = meta
            self._broadcast()
        except asyncio.CancelledError:
            with self.lock:
                self._qr_png = b""
            self._patch_cloud(qrState="idle", qrHint="已取消扫码登录")
        except Exception as e:  # noqa: BLE001
            with self.lock:
                self._qr_png = b""
            self._patch_cloud(qrState="error", qrHint=f"扫码登录失败：{type(e).__name__}: {str(e)[:120]}")
            self.add_log(f"小米账号扫码登录失败：{type(e).__name__}: {str(e)[:160]}", "err")

    async def _start_qr_login(self):
        if self.qr_task is not None and not self.qr_task.done():
            self.qr_task.cancel()
            try:
                await self.qr_task
            except Exception:
                pass
        self.qr_task = asyncio.create_task(self._qr_login_flow())

    async def _cancel_qr_login(self):
        if self.qr_task is not None and not self.qr_task.done():
            self.qr_task.cancel()
            try:
                await self.qr_task
            except Exception:
                pass
        self.qr_task = None
        with self.lock:
            self._qr_png = b""
        self._patch_cloud(qrState="idle", qrHint="")

    async def _cloud_logout(self):
        await self._cancel_qr_login()
        for p in (ROOT / "token.json", STATE / "owner_token.json"):
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        with self.lock:
            self.state["cloud"] = _read_cloud_meta()
        self._broadcast()
        self.add_log("已退出小米账号（已删除本地 token）", "warn")

    # ------------------------------------------------------------ actions (run on worker loop)
    def _cancel_reconnect_task(self):
        t = self.reconnect_task
        self.reconnect_task = None
        if t is not None and not t.done():
            t.cancel()
        if self.state.get("reconnecting"):
            self.patch(reconnecting=False)

    def _on_band_disconnect(self, band):
        """由 SppBand._read_loop 意外退出时触发（即使实时流已停止也能立刻感知断连）。"""
        if self.loop is None:
            return
        self.loop.call_soon_threadsafe(lambda: asyncio.create_task(self._handle_unexpected_disconnect(band)))

    async def _handle_unexpected_disconnect(self, band):
        sess = self.session
        if sess is None or sess.band is not band:
            return
        self.session = None
        for task_attr in ("stream_task", "battery_task"):
            t = getattr(self, task_attr, None)
            setattr(self, task_attr, None)
            if t is not None and not t.done():
                t.cancel()
        try:
            await sess.close()
        except Exception:
            pass
        self.patch(connected=False, streaming=False, busy=False, busyLabel="", source="cloud" if _find_token_path() is not None else "cache")
        self._persist_cache(force=True)
        self.add_log("手环蓝牙连接已断开", "warn")
        if not self._manual_disconnect and self.state.get("settings", {}).get("autoReconnect"):
            self._start_auto_reconnect()

    def _start_auto_reconnect(self):
        if self.reconnect_task is not None and not self.reconnect_task.done():
            return
        self.reconnect_task = asyncio.create_task(self._auto_reconnect_loop())

    async def _auto_reconnect_loop(self):
        """断线自动重连：仅做直接重连（不删除配对），指数退避 10s → 20s → 40s → 60s。"""
        delays = [10, 20, 40, 60]
        self.patch(reconnecting=True)
        try:
            for attempt, delay in enumerate(delays, 1):
                if self._manual_disconnect or self.session is not None:
                    return
                if not self.state.get("settings", {}).get("autoReconnect"):
                    return
                self.add_log(f"自动重连：{delay} 秒后尝试第 {attempt}/{len(delays)} 次直接重连…")
                await asyncio.sleep(delay)
                if self._manual_disconnect or self.session is not None or self.state.get("busy"):
                    return
                await self._connect(repair=False)
                if self.session is not None:
                    self.add_log("自动重连成功", "ok")
                    return
            self.add_log("自动重连未成功，请确认手环在身边后手动点「开始连接」", "warn")
        except asyncio.CancelledError:
            pass
        finally:
            self.patch(reconnecting=False)

    async def _start_auto_sync(self):
        if self.auto_sync_task is None or self.auto_sync_task.done():
            self.auto_sync_task = asyncio.create_task(self._auto_sync_loop())
        if self.cloud_poll_task is None or self.cloud_poll_task.done():
            self.cloud_poll_task = asyncio.create_task(self._cloud_live_loop())

    async def _cloud_live_loop(self):
        """未连接 PC（手环连手机）且已登录小米账号时，每 3 分钟轻量刷新今日云端数据（心率/血氧/步数/热量/强度）。
        启动后的首次同步由 _auto_sync_loop 负责，避免并发写 health.json；
        若遇到限流或网络异常，自动退避到 10 分钟，恢复后再回到 3 分钟。
        """
        backoff_sec = 180
        err_logged = False
        try:
            while True:
                await asyncio.sleep(backoff_sec)
                if (
                    self.session is None
                    and not self.state.get("busy")
                    and not self._auto_syncing
                    and _find_token_path() is not None
                ):
                    self._auto_syncing = True
                    try:
                        res = await health_mod.sync_cloud_today()
                        if res.get("ok"):
                            backoff_sec = 180
                            err_logged = False
                            self._refresh_health_state(source_if_offline="cloud")
                            sig = (res.get("steps"), res.get("hrLatest"), res.get("hrLatestTime"), res.get("spo2Latest"), res.get("spo2LatestTime"))
                            if sig != self._cloud_poll_sig:
                                self._cloud_poll_sig = sig
                                parts = []
                                if res.get("hrLatest"):
                                    parts.append(f"心率 {res['hrLatest']} bpm ({res.get('hrLatestTime') or '--:--'})")
                                if res.get("spo2Latest"):
                                    parts.append(f"血氧 {res['spo2Latest']}% ({res.get('spo2LatestTime') or '--:--'})")
                                if res.get("steps"):
                                    parts.append(f"步数 {res['steps']}")
                                if parts:
                                    self.add_log("云端定时同步：" + " · ".join(parts))
                    except Exception as e:
                        backoff_sec = 600
                        if not err_logged:
                            err_logged = True
                            self.add_log(f"云端轻量刷新暂遇异常，已退避至 10 分钟重试：{type(e).__name__}", "warn")
                    finally:
                        self._auto_syncing = False
        except asyncio.CancelledError:
            pass

    async def _silent_sync(self, reason: str = "每15分钟"):
        """静默后台同步（不阻塞实时流与 UI 操作）：已连接时同步今日手环活动，已登录小米账号时同步云端健康。"""
        if self._auto_syncing or self.state.get("busy"):
            return
        sess = self.session
        has_band = sess is not None and not getattr(sess.band, "_closed", False)
        has_cloud = _find_token_path() is not None
        if not has_band and not has_cloud:
            return
        self._auto_syncing = True
        updated = False
        try:
            if has_band and sess is not None:
                try:
                    await sess.sync_health(1)
                    updated = True
                except Exception as e:
                    self.add_log(f"后台同步手环活动跳过：{type(e).__name__}", "warn")
            if has_cloud:
                try:
                    await health_mod.sync_cloud_health(days=30, sleep_days=7)
                    updated = True
                except Exception as e:
                    self.add_log(f"后台同步云端健康跳过：{type(e).__name__}", "warn")
            if updated:
                self._refresh_health_state(source_if_offline="cloud" if has_cloud else None)
                self.add_log(f"后台自动同步完成（{reason}）：血氧 / 睡眠 / 趋势已刷新")
        finally:
            self._auto_syncing = False

    async def _auto_sync_loop(self):
        """启动后先静默拉取一次云端（若已登录），此后每 15 分钟静默自动同步一次。"""
        try:
            await asyncio.sleep(3)
            if _find_token_path() is not None and not self.state.get("busy"):
                await self._silent_sync("启动刷新")
            while True:
                await asyncio.sleep(900)
                await self._silent_sync("每15分钟")
        except asyncio.CancelledError:
            pass

    async def _post_connect_sync(self, sess):
        try:
            await asyncio.sleep(3)
            if self.session is sess and not getattr(sess.band, "_closed", False):
                await self._silent_sync("连接后刷新")
        except asyncio.CancelledError:
            pass

    async def _battery_loop(self, sess):
        """长连接期间每 15 分钟刷新一次电量，避免电量一直停留在连接那一刻。"""
        try:
            while self.session is sess and not getattr(sess.band, "_closed", False):
                await asyncio.sleep(900)
                if self.session is not sess or getattr(sess.band, "_closed", False):
                    break
                if self.state.get("busy"):
                    continue
                try:
                    batt = await sess.get_battery()
                    if batt and batt.get("level") is not None:
                        self.patch_device(
                            battery=batt["level"],
                            batteryState=batt.get("state", self.state["device"]["batteryState"]),
                        )
                        self._persist_cache(force=True)
                        self.add_log(f"定时刷新电量：{batt['level']}%")
                except Exception as e:
                    self.add_log(f"刷新电量失败：{type(e).__name__}", "warn")
        except asyncio.CancelledError:
            pass

    async def _after_connect(self, sess):
        """连接+鉴权成功后的收尾：读设备信息/电量、按设置自动对时、开启实时流与电量刷新。"""
        self._manual_disconnect = False
        self._cancel_reconnect_task()
        self.session = sess
        info = await sess.get_info()
        dev = info.get("device") or {}
        batt = info.get("battery") or {}
        addr = resolve_band_address()
        self.patch_device(
            model=dev.get("model") or self.state["device"]["model"],
            firmware=dev.get("firmware") or self.state["device"]["firmware"],
            serial=dev.get("serial") or self.state["device"]["serial"],
            address=addr or self.state["device"].get("address", ""),
            battery=batt.get("level", self.state["device"]["battery"]),
            batteryState=batt.get("state", self.state["device"]["batteryState"]),
        )
        is_hr_bcast = bool(getattr(sess.band, "is_hr_broadcast", False))
        time_synced = False
        if not is_hr_bcast and self.state.get("settings", {}).get("autoSyncTime"):
            try:
                await sess.sync_time()
                time_synced = True
                self.add_log("已自动同步时间到手环", "ok")
            except Exception as e:
                self.add_log(f"自动对时失败：{type(e).__name__}", "warn")
        self.patch(
            connected=True,
            busy=False,
            busyLabel="",
            lastSync=time.strftime("%H:%M"),
            source="live",
            timeSynced=time_synced,
        )
        self._persist_cache(force=True)
        if is_hr_bcast:
            self.add_log("BLE 心率广播已连接（无需断开手机，持续接收实时心率）", "ok")
        else:
            self.add_log("连接成功：设备信息与电量已更新", "ok")
        self._start_stream()
        if self.battery_task is not None and not self.battery_task.done():
            self.battery_task.cancel()
        self.battery_task = asyncio.create_task(self._battery_loop(sess))
        if not is_hr_bcast:
            asyncio.create_task(self._post_connect_sync(sess))

    async def _do_pair(self, addr: str, label: str, hint: str):
        """执行经典蓝牙配对（PC 侧自动确认，手环屏幕需点允许）。"""
        from classic_pair import pair_classic
        self.patch(busyLabel=label)
        self.add_log(hint, "warn")
        print(f">>> {hint} <<<", flush=True)
        if not await pair_classic(addr):
            raise RuntimeError("手环未确认配对或未处于配对/可连接模式")

    async def _direct_connect(self, addr: str, label: str = "正在直接连接手环…"):
        self.patch(busyLabel=label)
        return await open_session(
            addr, "auto", attempts=2, auto_repair=False, connect_timeout=8.0, on_disconnect=self._on_band_disconnect
        )

    async def _ble_connect(self, addr: str, pair: bool = False, label: str = "正在通过 BLE V2 连接手环…"):
        self.patch(busyLabel=label)
        return await open_ble_session(
            addr, "auto", attempts=2, pair=pair, connect_timeout=18.0, on_disconnect=self._on_band_disconnect
        )

    async def _hr_broadcast_connect(self, addr: str = "", label: str = "正在扫描并连接 BLE 心率广播 (0x180D)…"):
        self.patch(busyLabel=label)
        return await open_hr_broadcast_session(
            addr_hex=addr, scan_timeout=6.0, connect_timeout=15.0, on_disconnect=self._on_band_disconnect
        )

    async def _connect(self, repair: bool = False):
        """两个独立入口（支持 SPP V2 / BLE V2 / 自动选择）：
        - repair=False（开始连接）：只做直接重连；不会删除/修改经典配对；
        - repair=True（新连接 / 重新匹配）：SPP 模式下先删除旧配对再重新配对；BLE V2 模式下发起 BLE 绑定并连接。
        """
        with self.lock:
            if self.session is not None:
                already = True
                is_busy = False
            elif self.state.get("busy"):
                already = False
                is_busy = True
            else:
                already = False
                is_busy = False
                self.state["busy"] = True
                self.state["busyLabel"] = "正在新连接 / 重新匹配…" if repair else "正在重新连接手环…"
                self.state["source"] = "live"
        if already:
            self.add_log("已经连接，无需重复连接")
            return
        if is_busy:
            self.add_log("当前有操作在进行中，请稍候", "warn")
            return
        self._broadcast()
        self._manual_disconnect = False
        self._cancel_reconnect_task()

        transport = (self.state.get("settings") or {}).get("transport", "spp")
        addr = resolve_band_address()
        if transport == "hr_broadcast":
            try:
                self.add_log("BLE 心率广播通道 (0x180D)：无需断开手机，正在扫描并订阅实时心率…")
                sess = await self._hr_broadcast_connect(addr)
                await self._after_connect(sess)
                return
            except Exception as e:  # noqa: BLE001
                self.patch(busy=False, busyLabel="", source="cache")
                self.add_log(f"BLE 心率广播连接失败：{type(e).__name__}: {str(e)[:180]}", "err")
                return

        if not addr:
            self.patch(busy=False, busyLabel="", source="cache")
            self.add_log("尚未配置手环 MAC 地址，请先在「设备 → 设备配置与蓝牙扫描」中扫描或填写蓝牙地址（或切到「BLE 心率广播」通道直接扫描）", "err")
            return

        from classic_pair import is_classic_paired, unpair_classic
        try:
            if transport == "ble":
                self.add_log(f"BLE V2 通道（手环 9 Active 等）：{'发起 BLE 配对并连接' if repair else '直接连接'} {addr}")
                sess = await self._ble_connect(addr, pair=repair, label="正在通过 BLE V2 配对并连接…" if repair else "正在通过 BLE V2 连接手环…")
                await self._after_connect(sess)
                return

            paired = bool(await is_classic_paired(addr))
            if transport == "auto" and not repair:
                try:
                    self.add_log("自动通道：优先检测 BLE 心率广播 (0x180D)…")
                    sess = await self._hr_broadcast_connect(addr, label="自动通道：检测 BLE 心率广播…")
                    await self._after_connect(sess)
                    return
                except Exception:
                    pass
            if transport == "auto" and not paired and not repair:
                self.add_log("自动通道：未检测到经典蓝牙配对，尝试 BLE V2 直连（手环 9 Active 等）…")
                sess = await self._ble_connect(addr, pair=False)
                await self._after_connect(sess)
                return

            if repair:
                self.add_log("新连接 / 重新匹配：删除旧配对 → 手环配对模式确认 → 建立连接")
                if paired:
                    self.patch(busyLabel="正在删除旧配对…")
                    await unpair_classic(addr, quiet=True)
                    await asyncio.sleep(0.5)
                    self.add_log("旧配对已删除", "warn")
                try:
                    await self._do_pair(
                        addr,
                        "正在配对（手环屏幕点允许）…",
                        "新连接 / 重新匹配：请确认手环已进入配对/可连接模式，并在手环屏幕上点“允许”",
                    )
                    sess = await self._direct_connect(addr, "配对完成，正在建立连接…")
                except Exception as spp_err:
                    if transport != "auto":
                        raise
                    self.add_log(f"经典蓝牙配对/连接未成功（{type(spp_err).__name__}），自动回退 BLE V2…", "warn")
                    sess = await self._ble_connect(addr, pair=True, label="正在回退 BLE V2 配对并连接…")
            else:
                if not paired:
                    self.patch(busy=False, busyLabel="", source="cache")
                    self.add_log("尚未与手环配对，不能直接重连；请点击「新连接 / 重新匹配」完成首次配对（若为手环 9 Active，请在设备页将连接通道切换为 BLE V2）", "warn")
                    return
                self.add_log("已配对：只尝试直接重连，不会删除或修改配对")
                try:
                    sess = await self._direct_connect(addr, "已配对，正在直接重连…")
                except Exception as spp_err:
                    if transport != "auto":
                        raise
                    self.add_log(f"SPP 直连失败（{type(spp_err).__name__}），自动尝试 BLE V2…", "warn")
                    sess = await self._ble_connect(addr, pair=False, label="正在回退 BLE V2 连接…")
            await self._after_connect(sess)
        except Exception as e:  # noqa: BLE001
            self.patch(busy=False, busyLabel="")
            self.add_log(f"连接失败：{type(e).__name__}: {str(e)[:180]}", "err")
            self.patch(source="cache" if self.session is None else "live")
            if self.session is None:
                self.add_log(
                    "提示：手环离开范围/断线回来后，请确认它在身边、处于可连接状态且手机蓝牙已关闭，再点「开始连接」重试；"
                    "只有首次配对或需要重新匹配时，才点「新连接 / 重新匹配」",
                    "warn",
                )

    async def _repair(self):
        """用户点「新连接 / 重新匹配」：先断开当前会话（如有），再删除旧配对（如有）→ 配对 → 连接。"""
        if self.state.get("busy"):
            self.add_log("当前有操作在进行中，请稍候", "warn")
            return
        if self.session is not None:
            await self._disconnect(note="重新配对前已断开旧会话")
        await self._connect(repair=True)

    def _apply_realtime_sample(self, s: dict):
        """把一条 RealTimeStats 事件并入 state；实时流每次推送都会调用。"""
        upd = {}
        for k in ("steps", "calories"):
            if s.get(k) is not None:
                upd[k] = s[k]
        hr = s.get("heartRate")
        now_sec = time.strftime("%H:%M:%S")
        if hr and hr > 10:
            hr = int(hr)
            upd["heartRate"] = hr
            upd["hrTime"] = time.strftime("%H:%M")
            self._last_live_hr_ts = int(time.time())
            self._realtime_date = time.strftime("%Y-%m-%d")
            with self.lock:
                hist = self.state.setdefault("hrHistory", [])
                last_v = hist[-1]["v"] if hist and isinstance(hist[-1], dict) else (hist[-1] if hist else None)
                last_t = hist[-1]["t"] if hist and isinstance(hist[-1], dict) else ""
                if last_v != hr or last_t != now_sec:
                    hist.append({"t": now_sec, "v": hr})
                    del hist[:-60]
        if upd:
            upd["lastRealtimeAt"] = now_sec
            with self.lock:
                self.state["realtime"].update(upd)
                self.state["lastSync"] = time.strftime("%H:%M")
                self.state["source"] = "live"
            self._broadcast()
            self._persist_cache(force=False)

    def _start_stream(self):
        if self.session is None:
            return
        if self.stream_task is not None and not self.stream_task.done():
            return
        self.stream_task = asyncio.create_task(self._stream_loop())

    async def _stream_loop(self):
        """持续实时统计流：发一次 8/45 后，手环会持续推送 8/47，直到收到 8/46 或连接断开。"""
        sess = self.session
        if sess is None:
            return
        band = sess.band
        is_hr_bcast = bool(getattr(band, "is_hr_broadcast", False))
        try:
            if not is_hr_bcast:
                await band._send_data(1, cmd_realtime(True), encrypted=True)
            self.patch(streaming=True)
            if is_hr_bcast:
                self.add_log("→ BLE 心率广播已开启（0x180D / 0x2A37），持续接收秒级实时心率", "ok")
            else:
                self.add_log("→ 实时统计流已开启（8/45），持续接收心率/步数/热量推送", "ok")
            first_hr_logged = False
            while self.session is sess and not getattr(band, "_closed", False):
                try:
                    cmd = await asyncio.wait_for(band.realtime_q.get(), 15.0)
                except asyncio.TimeoutError:
                    if getattr(band, "_closed", False):
                        break
                    continue
                s = parse_realtime(cmd)
                if not s:
                    continue
                self._apply_realtime_sample(s)
                hr = s.get("heartRate")
                if hr and hr > 10 and not first_hr_logged:
                    first_hr_logged = True
                    self.add_log(f"实时心率已出值：{hr} bpm（后续持续推送）", "ok")
        except asyncio.CancelledError:
            pass
        except Exception as e:  # noqa: BLE001
            self.add_log(f"实时流中断：{type(e).__name__}: {str(e)[:120]}", "warn")
        finally:
            self.patch(streaming=False)
            if self.session is sess and getattr(band, "_closed", False):
                await self._handle_unexpected_disconnect(band)

    async def _stop_stream(self, send_stop: bool = True):
        task = self.stream_task
        self.stream_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        if send_stop and self.session is not None:
            try:
                await self.session.band._send_data(1, cmd_realtime(False), encrypted=True)
                self.add_log("→ 已停止实时统计流（8/46）")
            except Exception as e:  # noqa: BLE001
                self.add_log(f"停止实时流失败：{type(e).__name__}: {str(e)[:100]}", "warn")
        self.patch(streaming=False)

    async def _heartbeat(self):
        """开启（或重启）持续实时统计流。"""
        if self.session is None:
            self.add_log("未连接手环，先点击“开始连接”", "warn")
            return
        if self.state["busy"]:
            self.add_log("当前有操作在进行中，请稍候")
            return
        if self.stream_task is not None and not self.stream_task.done() and self.state.get("streaming"):
            self.add_log("实时统计流已在运行")
            return
        self.patch(busy=True, busyLabel="正在开启实时统计流…")
        try:
            self._start_stream()
            await asyncio.sleep(0.4)
            self.add_log("已请求开启实时统计流，心率通常约 15 秒内出值并持续更新", "ok")
        except Exception as e:  # noqa: BLE001
            self.add_log(f"开启实时流失败：{type(e).__name__}: {str(e)[:140]}", "err")
        finally:
            self.patch(busy=False, busyLabel="")

    async def _stop_stream_manual(self):
        if self.session is None:
            self.add_log("未连接手环")
            return
        if self.state["busy"]:
            self.add_log("当前有操作在进行中，请稍候")
            return
        await self._stop_stream(send_stop=True)
        self._persist_cache(force=True)
        self.add_log("实时流已手动停止", "ok")

    async def _find_band(self, start: bool = True):
        if self.session is None:
            self.add_log("未连接手环，无法查找手环", "warn")
            return
        try:
            await self.session.find_band(start)
            self.add_log("已发送查找手环指令（手环将震动提示）" if start else "已停止查找手环", "ok")
        except Exception as e:  # noqa: BLE001
            self.add_log(f"查找手环失败：{type(e).__name__}: {str(e)[:120]}", "err")

    def _refresh_health_state(self, source_if_offline: str | None = None):
        """把 health.json 的最新摘要同步进 UI state。
        优先级：蓝牙在线时以手环实时流为主；离线（手环连手机）时用云端今日心率/步数/热量/血氧实时更新首页，
        且同一天内不会用较旧的云端数值覆盖更新的蓝牙实时数值；跨午夜自动清零。
        """
        try:
            hum = health_mod.summary_for_ui()
            today = hum.get("today") or {}
            today_key = str(hum.get("todayKey") or time.strftime("%Y-%m-%d"))
            offline = self.session is None
            with self.lock:
                day_changed = today_key != self._realtime_date
                if day_changed:
                    self._realtime_date = today_key
                    self._last_live_hr_ts = 0
                    self.state["realtime"]["steps"] = 0
                    self.state["realtime"]["calories"] = 0
                    self.state["hrHistory"] = []
                self.state["health"] = hum
                self.state["sleep"] = hum.get("sleep")
                if today.get("steps") is not None:
                    cur_steps = self.state["realtime"].get("steps") or 0
                    if day_changed or today["steps"] > cur_steps:
                        self.state["realtime"]["steps"] = today["steps"]
                if today.get("activeCalories") is not None:
                    cur_cal = self.state["realtime"].get("calories") or 0
                    if day_changed or (offline and today["activeCalories"] > cur_cal) or cur_cal == 0:
                        self.state["realtime"]["calories"] = today["activeCalories"]
                if today.get("standHours") is not None:
                    self.state["realtime"]["standingHours"] = today["standHours"]
                if today.get("hrResting"):
                    self.state["realtime"]["restingHr"] = today["hrResting"]
                if offline:
                    cloud_hr = hum.get("cloudHrSeries") or []
                    if cloud_hr:
                        last_pt = cloud_hr[-1]
                        cloud_ts = int(last_pt.get("ts") or 0)
                        if day_changed or cloud_ts >= self._last_live_hr_ts or not self.state["realtime"].get("heartRate"):
                            if last_pt.get("v"):
                                self.state["realtime"]["heartRate"] = int(last_pt["v"])
                                self.state["realtime"]["hrTime"] = str(last_pt.get("t") or "")
                            self.state["hrHistory"] = [{"t": str(p.get("t") or ""), "v": int(p["v"])} for p in cloud_hr[-60:] if p.get("v")]
                    if source_if_offline:
                        self.state["source"] = source_if_offline
                self.state["lastSync"] = time.strftime("%H:%M")
            self._broadcast()
            self._persist_cache(force=True)
        except Exception as e:  # noqa: BLE001
            self.add_log(f"读取健康数据摘要失败：{type(e).__name__}: {str(e)[:120]}", "warn")

    async def _sync_health(self, days: int = 30):
        if self.state["busy"]:
            self.add_log("当前有操作在进行中，请稍候")
            return
        cloud_days = max(30, int(days))
        if self.session is None:
            self.patch(busy=True, busyLabel="正在同步小米云端历史数据…")
            try:
                res = await health_mod.sync_cloud_health(days=cloud_days, sleep_days=7, log_fn=self.add_log)
                self._refresh_health_state(source_if_offline="cloud")
                self.add_log(
                    f"云端同步完成：每日健康 {res.get('daily', 0)} 天（步数/卡路里/血氧），睡眠 {res.get('sleep', 0)} 晚",
                    "ok",
                )
            except Exception as e:  # noqa: BLE001
                self.add_log(f"云端健康同步失败：{type(e).__name__}: {str(e)[:160]}", "err")
            self.patch(busy=False, busyLabel="")
            return
        self.patch(busy=True, busyLabel="正在同步手环与云端健康数据…")
        try:
            res = await self.session.sync_health(min(7, int(days)))
            try:
                await health_mod.sync_cloud_health(days=cloud_days, sleep_days=7, log_fn=self.add_log)
            except Exception as e:  # noqa: BLE001
                self.add_log(f"云端历史补充失败（不影响手环同步）：{type(e).__name__}: {str(e)[:120]}", "warn")
            self._refresh_health_state()
            self.patch(busy=False, busyLabel="")
            self.add_log(
                f"健康数据同步完成：手环文件 {res.get('files', 0)} 个，已合并近 {cloud_days} 天云端历史",
                "ok",
            )
        except Exception as e:  # noqa: BLE001
            self.patch(busy=False, busyLabel="")
            self.add_log(f"健康数据同步失败：{type(e).__name__}: {str(e)[:160]}", "err")

    async def _sync_workouts(self, scope: str = "month"):
        if self.state["busy"]:
            self.add_log("当前有操作在进行中，请稍候")
            return
        if _find_token_path() is None:
            self.add_log("未登录小米账号，请先在「设备」页扫码登录", "warn")
            return
        labels = {"month": "正在同步本月运动记录…", "year": "正在同步今年运动记录…", "past": "正在温和慢速同步往年运动记录（2020–去年）…"}
        self.patch(busy=True, busyLabel=labels.get(scope, "正在同步运动记录…"))
        try:
            res = await health_mod.sync_cloud_workouts(scope=scope, log_fn=self.add_log)
            self._refresh_health_state(source_if_offline="cloud")
            self.add_log(f"同步完成（{res.get('label')}）：拉取 {res.get('fetched', 0)} 条，共缓存 {res.get('total', 0)} 条", "ok")
        except Exception as e:  # noqa: BLE001
            self.add_log(f"运动记录同步失败：{type(e).__name__}: {str(e)[:140]}", "err")
        finally:
            self.patch(busy=False, busyLabel="")

    async def _sync_relatives(self):
        if self.state["busy"]:
            self.add_log("当前有操作在进行中，请稍候")
            return
        if _find_token_path() is None:
            self.add_log("未登录小米账号，请先在「设备」页扫码登录", "warn")
            return
        self.patch(busy=True, busyLabel="正在同步亲友当日与近 7 天健康数据…")
        try:
            res = await health_mod.sync_cloud_relatives(days=7, log_fn=self.add_log)
            self._refresh_health_state(source_if_offline="cloud")
            self.add_log(f"亲友数据同步完成：共 {res.get('count', 0)} 位亲友", "ok")
        except Exception as e:  # noqa: BLE001
            self.add_log(f"亲友数据同步失败：{type(e).__name__}: {str(e)[:140]}", "err")
        finally:
            self.patch(busy=False, busyLabel="")

    async def _sync_time(self):
        if self.session is None:
            self.add_log("未连接手环，先点击“开始连接”", "warn")
            return
        if self.state["busy"]:
            self.add_log("当前有操作在进行中，请稍候")
            return
        self.patch(busy=True, busyLabel="正在同步时间…")
        try:
            await self.session.sync_time()
            self.patch(timeSynced=True, busy=False, busyLabel="", lastSync=time.strftime("%H:%M"))
            self.add_log("时间同步命令已发送（手环无显式回执）", "ok")
        except Exception as e:  # noqa: BLE001
            self.patch(busy=False, busyLabel="")
            self.add_log(f"时间同步失败：{type(e).__name__}: {str(e)[:160]}", "err")

    async def _disconnect(self, note: str = "已断开会话"):
        self._manual_disconnect = True
        self._cancel_reconnect_task()
        sess = self.session
        if self.battery_task is not None and not self.battery_task.done():
            self.battery_task.cancel()
            self.battery_task = None
        if sess is not None:
            await self._stop_stream(send_stop=True)
        self.session = None
        self.patch(busy=False, busyLabel="", connected=False, streaming=False, source="cloud" if _find_token_path() is not None else "cache")
        self._persist_cache(force=True)
        if sess is not None:
            try:
                await sess.close()
                self.add_log(note)
            except Exception as e:  # noqa: BLE001
                self.add_log(f"断开时出错：{type(e).__name__}: {str(e)[:120]}", "warn")

    # ------------------------------------------------------------ export
    @staticmethod
    def export_daily_csv() -> bytes:
        h = health_mod.load_health()
        daily = h.get("daily") or {}
        buf = io.StringIO()
        cols = [
            "date", "steps", "activeCalories", "calories", "standHours",
            "hrResting", "hrAvg", "hrMin", "hrMax",
            "spo2Avg", "spo2Min", "spo2Max",
            "stressAvg", "stressMin", "stressMax",
            "vitalityCurrent", "trainingLoadDay", "trainingLoadWeek",
        ]
        writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        for date in sorted(daily.keys(), reverse=True):
            row = dict(daily[date])
            row["date"] = date
            writer.writerow(row)
        # UTF-8 with BOM for Excel compatibility on Windows
        return ("\ufeff" + buf.getvalue()).encode("utf-8")

    # ------------------------------------------------------------ scheduling from HTTP threads
    def trigger_connect(self):
        self.submit(self._connect())

    def trigger_repair(self):
        self.submit(self._repair())

    def trigger_heartbeat(self):
        self.submit(self._heartbeat())

    def trigger_stop_stream(self):
        self.submit(self._stop_stream_manual())

    def trigger_find_band(self, start: bool = True):
        self.submit(self._find_band(start))

    def trigger_sync_time(self):
        self.submit(self._sync_time())

    def trigger_sync_health(self, days: int = 7):
        self.submit(self._sync_health(days))

    def trigger_sync_workouts(self, scope: str = "month"):
        self.submit(self._sync_workouts(scope))

    def trigger_sync_relatives(self):
        self.submit(self._sync_relatives())

    def trigger_disconnect(self):
        self.submit(self._disconnect())

    def trigger_qr_start(self):
        self.submit(self._start_qr_login())

    def trigger_qr_cancel(self):
        self.submit(self._cancel_qr_login())

    def trigger_cloud_logout(self):
        self.submit(self._cloud_logout())


class _StateLogHandler(logging.Handler):
    def __init__(self, svc: Service):
        super().__init__()
        self.svc = svc

    def emit(self, record: logging.LogRecord):
        try:
            msg = self.format(record)
            level = "err" if record.levelno >= logging.ERROR else ("warn" if record.levelno >= logging.WARNING else "info")
            self.svc.add_log(msg, level)
        except Exception:
            pass


class Handler(BaseHTTPRequestHandler):
    svc: Service = None  # set in main()
    api_token: str = ""  # set in main()
    server_port: int = 8765  # set in main()
    _update_cache: dict = {"ts": 0.0, "data": None}
    server_version = "MiBandPC/1.2"
    protocol_version = "HTTP/1.1"
    MAX_POST_BYTES = 1_048_576  # 1 MiB

    def log_message(self, fmt, *args):
        pass

    def _allowed_hosts(self) -> set[str]:
        p = self.server_port
        return {f"127.0.0.1:{p}", f"localhost:{p}", "127.0.0.1", "localhost"}

    def _check_host(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        return host in self._allowed_hosts()

    def _check_write_auth(self) -> bool:
        if not self._check_host():
            return False
        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin:
            p = self.server_port
            if origin not in {f"http://127.0.0.1:{p}", f"http://localhost:{p}"}:
                return False
        sfs = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sfs and sfs not in ("same-origin", "none"):
            return False
        if self.api_token:
            tok = (self.headers.get("X-MiBand-Token") or "").strip()
            if not tok or not secrets.compare_digest(tok, self.api_token):
                return False
        return True

    def _send_bytes(self, body: bytes, ctype: str, status: int = 200, extra_headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if ctype.startswith("text/html"):
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'",
            )
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status)

    @staticmethod
    def _parse_ver(v: str) -> tuple[int, ...]:
        nums = re.findall(r"\d+", str(v or ""))
        return tuple(int(x) for x in nums[:4]) if nums else (0,)

    def _check_update(self, force: bool = False) -> dict:
        now = time.time()
        cur = str(self.svc.state.get("appVersion") or os.environ.get("MIBAND_APP_VERSION") or "0.1.16").lstrip("vV")
        if not force and self._update_cache["data"] and (now - self._update_cache["ts"] < 1800):
            return self._update_cache["data"]
        import urllib.request
        req = urllib.request.Request(
            "https://api.github.com/repos/wysl/miband_in_PC/releases/latest",
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"MiBandPC/{cur}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=6.0) as r:
                raw = json.loads(r.read().decode("utf-8", errors="replace"))
            tag = str(raw.get("tag_name") or "").lstrip("vV")
            url = str(raw.get("html_url") or "https://github.com/wysl/miband_in_PC/releases")
            has_update = bool(tag) and self._parse_ver(tag) > self._parse_ver(cur)
            res = {
                "ok": True,
                "current": cur,
                "latest": tag or cur,
                "hasUpdate": has_update,
                "url": url,
                "name": str(raw.get("name") or f"v{tag}"),
                "publishedAt": str(raw.get("published_at") or ""),
            }
            self._update_cache["ts"] = now
            self._update_cache["data"] = res
            return res
        except Exception as e:
            return {"ok": False, "current": cur, "latest": cur, "hasUpdate": False, "error": f"{type(e).__name__}: {str(e)[:120]}"}

    def do_GET(self):
        if not self._check_host():
            return self._json({"error": "forbidden host"}, 403)
        parsed_url = urlparse(self.path)
        path = parsed_url.path
        if path == "/api/events":
            return self._sse()
        if path == "/api/state":
            return self._send_bytes(self.svc.snapshot_bytes(), "application/json; charset=utf-8")
        if path == "/api/check-update":
            force = "force=1" in (parsed_url.query or "")
            return self._json(self._check_update(force=force))
        if path == "/api/cloud/qr.png":
            png = self.svc.get_qr_png()
            if not png:
                return self._json({"error": "no qr"}, 404)
            return self._send_bytes(png, "image/png")
        if path == "/api/export/health.json":
            data = json.dumps(health_mod.load_health(), ensure_ascii=False, indent=2).encode("utf-8")
            return self._send_bytes(
                data,
                "application/json; charset=utf-8",
                extra_headers={"Content-Disposition": 'attachment; filename="miband-health.json"'},
            )
        if path == "/api/export/daily.csv":
            data = self.svc.export_daily_csv()
            return self._send_bytes(
                data,
                "text/csv; charset=utf-8",
                extra_headers={"Content-Disposition": 'attachment; filename="miband-daily.csv"'},
            )
        # static files
        rel = path.lstrip("/") or "index.html"
        fp = (WEB / rel).resolve()
        try:
            fp.relative_to(WEB.resolve())
        except ValueError:
            return self._json({"error": "forbidden"}, 403)
        if not fp.is_file():
            return self._json({"error": "not found"}, 404)
        ctype = mimetypes.guess_type(str(fp))[0] or "application/octet-stream"
        raw_bytes = fp.read_bytes()
        if fp.suffix == ".html":
            ctype = "text/html; charset=utf-8"
            if self.api_token:
                meta_tag = f'<meta name="miband-token" content="{self.api_token}">'.encode("utf-8")
                raw_bytes = raw_bytes.replace(b"<head>", b"<head>\n  " + meta_tag, 1)
        elif fp.suffix in (".js", ".css"):
            ctype += "; charset=utf-8"
        self._send_bytes(raw_bytes, ctype)

    def _sse(self):
        """Server-Sent Events：状态一有变化就推送预编码快照；15 秒无变化时发注释心跳保活。"""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            self.wfile.write(b"retry: 1000\n\n")
            self.wfile.flush()
        except Exception:
            return
        q = self.svc.subscribe()
        try:
            while True:
                try:
                    payload = q.get(timeout=15)
                except queuelib.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                self.wfile.write(b"data: " + payload + b"\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError, ValueError):
            pass
        finally:
            self.svc.unsubscribe(q)
            self.close_connection = True

    def do_POST(self):
        if not self._check_write_auth():
            return self._json({"ok": False, "error": "forbidden"}, 403)
        path = urlparse(self.path).path
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._json({"ok": False, "error": "invalid content-length"}, 400)
        if length < 0 or length > self.MAX_POST_BYTES:
            return self._json({"ok": False, "error": "payload too large"}, 413)
        raw_body = b""
        if length:
            try:
                raw_body = self.rfile.read(length)
            except Exception:
                raw_body = b""
        body = {}
        if raw_body:
            try:
                parsed = json.loads(raw_body)
                if isinstance(parsed, dict):
                    body = parsed
            except Exception:
                body = {}
        try:
            if path == "/api/connect":
                self.svc.trigger_connect()
            elif path == "/api/repair":
                self.svc.trigger_repair()
            elif path == "/api/heartbeat":
                self.svc.trigger_heartbeat()
            elif path == "/api/stop-stream":
                self.svc.trigger_stop_stream()
            elif path == "/api/find-band":
                self.svc.trigger_find_band(bool(body.get("start", True)))
            elif path == "/api/sync-time":
                self.svc.trigger_sync_time()
            elif path == "/api/sync-health":
                days = int(body.get("days", 30))
                self.svc.trigger_sync_health(days)
            elif path == "/api/sync-workouts":
                scope = str(body.get("scope") or "month")
                if scope not in ("month", "year", "past"):
                    scope = "month"
                self.svc.trigger_sync_workouts(scope)
            elif path == "/api/sync-relatives":
                self.svc.trigger_sync_relatives()
            elif path == "/api/disconnect":
                self.svc.trigger_disconnect()
            elif path == "/api/settings":
                res = self.svc.update_settings(body)
                return self._json({"ok": True, "settings": res})
            elif path == "/api/overlay":
                res = self.svc.update_overlay(body)
                return self._json({"ok": True, **res})
            elif path == "/api/overlay/drag":
                ok = self.svc.start_overlay_drag()
                return self._json({"ok": ok})
            elif path in ("/api/window/drag", "/api/window/minimize", "/api/window/close"):
                ok = self.svc.window_action(path.rsplit("/", 1)[-1])
                return self._json({"ok": ok})
            elif path == "/api/open-url":
                url = str(body.get("url") or "").strip()
                allowed = {
                    "https://github.com/wysl/miband_in_PC",
                    "https://github.com/wysl/miband_in_PC/releases",
                    "https://github.com/the-shop/mitnc",
                }
                if url not in allowed and not url.startswith("https://github.com/wysl/miband_in_PC/releases/"):
                    return self._json({"ok": False, "error": "url not allowed"}, 400)
                import webbrowser
                webbrowser.open(url)
                return self._json({"ok": True})
            elif path == "/api/log/clear":
                self.svc.clear_log()
                return self._json({"ok": True})
            elif path == "/api/config":
                res = self.svc.update_config(body)
                return self._json({"ok": True, "config": res})
            elif path == "/api/scan":
                secs = float(body.get("seconds", 5.0))
                devices = self.svc.scan_ble_sync(secs)
                return self._json({"ok": True, "devices": devices})
            elif path == "/api/cloud/qr-start":
                self.svc.trigger_qr_start()
            elif path == "/api/cloud/qr-cancel":
                self.svc.trigger_qr_cancel()
            elif path == "/api/cloud/logout":
                self.svc.trigger_cloud_logout()
            else:
                return self._json({"ok": False, "error": "unknown endpoint"}, 404)
            return self._json({"ok": True})
        except ValueError as e:
            return self._json({"ok": False, "error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001
            return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)


def find_edge() -> str | None:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for c in candidates:
        if pathlib.Path(c).exists():
            return c
    return None


def launch_window(url: str):
    edge = find_edge()
    if edge:
        profile = ROOT / ".edge-app-profile"
        try:
            subprocess.Popen(
                [
                    edge,
                    f"--app={url}",
                    "--window-size=470,940",
                    "--window-position=120,40",
                    f"--user-data-dir={profile}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-features=msEdgeSidebarV2,msEdgeTabPreloads",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except Exception:
            pass
    import webbrowser
    webbrowser.open(url)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S", stream=sys.stdout)

    svc = Service()
    svc.start()
    Handler.svc = svc
    Handler.server_port = args.port
    api_token = os.environ.get("MIBAND_API_TOKEN", "").strip() or secrets.token_hex(24)
    Handler.api_token = api_token
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        tok_file = STATE / "api_token.txt"
        tok_file.write_text(api_token, encoding="utf-8")
        try:
            os.chmod(tok_file, 0o600)
        except Exception:
            pass
    except Exception:
        pass
    url = f"http://127.0.0.1:{args.port}/"
    try:
        import urllib.request
        with urllib.request.urlopen(url + "api/state", timeout=0.8) as r:
            if r.status == 200:
                print(f"[miband-pc] 服务已在运行，直接打开窗口：{url}", flush=True)
                if not args.no_browser:
                    launch_window(url)
                return
    except Exception:
        pass

    class _Server(ThreadingHTTPServer):
        allow_reuse_address = False
        daemon_threads = True

    try:
        httpd = _Server(("127.0.0.1", args.port), Handler)
    except OSError:
        print(f"[miband-pc] 端口 {args.port} 已被其他程序占用，请用 --port 换一个端口", flush=True)
        return
    print(f"[miband-pc] UI: {url}", flush=True)
    if not args.no_browser:
        launch_window(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
