"""小米手环 11 · PC 伴侣 —— 本地 UI 服务 + Edge 应用窗口启动器。

用法:
  python app.py                 # 启动 http://127.0.0.1:8765 并用 Edge --app 打开窗口
  python app.py --no-browser    # 只启动服务（便于调试/自动化）
  python app.py --port 8800     # 换端口

设计:
  - 后端复用 spp_band.py（经典蓝牙 SPP 连接/鉴权/读取/实时心率）
  - 前端是 web/index.html + app.css + app.js；GET /api/events 用 SSE 推送状态，POST /api/* 触发操作
  - 手环会话跑在后台线程的 asyncio event loop 中；HTTP 线程通过 run_coroutine_threadsafe 提交任务
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import mimetypes
import os
import pathlib
import queue as queuelib
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

SOURCE_ROOT = pathlib.Path(__file__).resolve().parent
if getattr(sys, "frozen", False):
    BUNDLE_ROOT = pathlib.Path(getattr(sys, "_MEIPASS", SOURCE_ROOT))
    ROOT = pathlib.Path(os.environ.get("MIBAND_DATA_DIR") or (pathlib.Path(os.environ.get("LOCALAPPDATA") or pathlib.Path.home()) / "MiBandPC"))
    WEB = BUNDLE_ROOT / "web"
else:
    ROOT = SOURCE_ROOT
    WEB = ROOT / "web"
STATE = ROOT / "state"
sys.path.insert(0, str(ROOT))

from band import DEFAULT_ADDR  # noqa: E402
import spp_band  # noqa: E402
import health as health_mod  # noqa: E402
from spp_band import cmd_realtime, parse_realtime, open_session  # noqa: E402

BAND_LOGGER = logging.getLogger("band")


class Service:
    def __init__(self):
        self.lock = threading.RLock()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.thread: threading.Thread | None = None
        self.ready = threading.Event()
        self.session = None
        self.stream_task = None
        self.subscribers: set = set()
        self.state = self._initial_state()
        BAND_LOGGER.setLevel(logging.INFO)
        handler = _StateLogHandler(self)
        handler.setLevel(logging.INFO)
        BAND_LOGGER.addHandler(handler)

    # ------------------------------------------------------------ state
    @staticmethod
    def _initial_state() -> dict:
        st = {
            "connected": False,
            "busy": False,
            "busyLabel": "",
            "streaming": False,
            "device": {
                "name": "Xiaomi Smart Band 11",
                "model": "—",
                "firmware": "—",
                "serial": "—",
                "address": "",
                "battery": 0,
                "batteryState": 0,
            },
            "realtime": {"steps": 0, "calories": 0, "standingHours": 0, "heartRate": None, "hrTime": ""},
            "hrHistory": [],
            "lastSync": "--:--",
            "source": "cache",
            "timeSynced": False,
            "log": [],
        }
        # 尽量从上一次真实运行保存的结果里恢复实时数据
        try:
            p = STATE / "last_info.json"
            if p.exists():
                data = json.loads(p.read_text(encoding="utf-8"))
                rt = data.get("realtime") if isinstance(data, dict) else None
                if isinstance(rt, list):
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
                            hist.append(hr)
                    st["realtime"].update(last)
                    if hist:
                        st["hrHistory"] = hist[-24:]
        except Exception:
            pass
        try:
            st["health"] = health_mod.summary_for_ui()
            if st["health"].get("sleep"):
                st["sleep"] = st["health"]["sleep"]
            today = st["health"].get("today") or {}
            if today.get("steps"):
                st["realtime"]["steps"] = today["steps"]
            if today.get("activeCalories") is not None:
                st["realtime"]["calories"] = today["activeCalories"]
            if today.get("standHours") is not None:
                st["realtime"]["standingHours"] = today["standHours"]
        except Exception:
            st["health"] = {"sleep": None, "daily": {}, "today": None, "hourly": {}}
        return st

    def snapshot(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.state, ensure_ascii=False))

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

    # ------------------------------------------------------------ SSE pub/sub
    def _broadcast(self):
        """把最新状态推给所有 SSE 订阅者（队列满时丢弃旧快照，不阻塞业务线程）。"""
        subs = list(self.subscribers)
        if not subs:
            return
        try:
            snap = self.snapshot()
        except Exception:
            return
        for q in subs:
            try:
                while q.full():
                    q.get_nowait()
                q.put_nowait(snap)
            except Exception:
                pass

    def subscribe(self) -> queuelib.Queue:
        q: queuelib.Queue = queuelib.Queue(maxsize=8)
        with self.lock:
            self.subscribers.add(q)
        try:
            q.put_nowait(self.snapshot())
        except Exception:
            pass
        return q

    def unsubscribe(self, q):
        with self.lock:
            self.subscribers.discard(q)

    # ------------------------------------------------------------ worker
    def start(self):
        self.add_log("UI 服务已启动")
        self.thread = threading.Thread(target=self._thread_main, name="band-loop", daemon=True)
        self.thread.start()
        self.ready.wait(5)

    def _thread_main(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.ready.set()
        self.loop.run_forever()

    def submit(self, coro):
        if self.loop is None:
            raise RuntimeError("worker loop not ready")
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    # ------------------------------------------------------------ actions (run on worker loop)
    async def _after_connect(self, sess):
        """连接+鉴权成功后的收尾：读设备信息/电量并更新 UI 状态。"""
        self.session = sess
        info = await sess.get_info()
        dev = info.get("device") or {}
        batt = info.get("battery") or {}
        self.patch_device(
            model=dev.get("model") or self.state["device"]["model"],
            firmware=dev.get("firmware") or self.state["device"]["firmware"],
            serial=dev.get("serial") or self.state["device"]["serial"],
            battery=batt.get("level", self.state["device"]["battery"]),
            batteryState=batt.get("state", self.state["device"]["batteryState"]),
            address=DEFAULT_ADDR,
        )
        self.patch(connected=True, busy=False, busyLabel="", lastSync=time.strftime("%H:%M"),
                   source="live", timeSynced=False)
        self.add_log("连接成功：设备信息与电量已更新", "ok")
        # 连接成功后自动开启持续实时统计流（心率/步数/热量）
        self._start_stream()

    async def _do_pair(self, label: str, hint: str):
        """执行经典蓝牙配对（PC 侧自动确认，手环屏幕需点允许）。"""
        from classic_pair import pair_classic
        self.patch(busyLabel=label)
        self.add_log(hint, "warn")
        print(f">>> {hint} <<<", flush=True)
        if not await pair_classic():
            raise RuntimeError("手环未确认配对或未处于配对/可连接模式")

    async def _direct_connect(self, label: str = "正在直接连接手环…"):
        self.patch(busyLabel=label)
        return await open_session(DEFAULT_ADDR, "nonce", attempts=3, auto_repair=False, connect_timeout=12.0)

    async def _connect(self, repair: bool = False):
        """连接状态机：
        ① Windows 蓝牙里已有且已配对 → 直接连接（不解除配对、不重走配对）
        ② 未配对 / 蓝牙里没有记录 → 走配对流程，再连接
        ③ 已配对但直连失败 → 重连配对：先删设备（解除配对）→ 重新配对 → 再连接
        ④ 调用方明确要求强制重配（repair=True）→ 直接走 ③
        """
        if self.session is not None:
            self.add_log("已经连接，无需重复连接")
            return
        from classic_pair import is_classic_paired, unpair_classic
        self.patch(busy=True, busyLabel="① 检查蓝牙配对状态…", source="live")
        try:
            paired = bool(await is_classic_paired())
            self.add_log(f"连接状态机：蓝牙设备{'已存在且已配对' if paired else '不存在或未配对'}")
            if repair:
                if paired:
                    self.patch(busyLabel="③ 正在删除旧配对…")
                    await unpair_classic(quiet=True); await asyncio.sleep(0.5)
                await self._do_pair("③ 正在重新配对（手环屏幕点允许）…",
                                    "重新配对：请确认手环已进入配对/可连接模式，并在手环屏幕上点“允许”")
                sess = await self._direct_connect("③ 配对完成，正在建立连接…")
            elif paired:
                # ① 已配对：直接连接（给足超时，不解除配对）
                try:
                    sess = await self._direct_connect("① 已配对，正在直接连接…")
                except Exception as direct_err:  # noqa: BLE001
                    self.add_log(f"直接连接失败（{type(direct_err).__name__}），进入重连配对流程", "warn")
                    # ③ 重连配对：先删设备（解除配对）→ 重新配对 → 连接
                    self.patch(busyLabel="③ 直接连接失败，正在删除旧配对…")
                    await unpair_classic(quiet=True); await asyncio.sleep(0.5)
                    await self._do_pair("③ 正在重新配对（手环屏幕点允许）…",
                                        "重连配对：旧配对已删除，请在已进入配对模式的手环屏幕上点“允许”")
                    sess = await self._direct_connect("③ 重新配对完成，正在建立连接…")
            else:
                # ② 不存在 / 未配对：走配对，然后连接
                await self._do_pair("② 未配对，正在配对（手环屏幕点允许）…",
                                    "首次配对：请确认手环已进入配对/可连接模式，并在手环屏幕上点“允许”")
                sess = await self._direct_connect("② 配对完成，正在建立连接…")
            await self._after_connect(sess)
        except Exception as e:  # noqa: BLE001
            self.patch(busy=False, busyLabel="")
            self.add_log(f"连接失败：{type(e).__name__}: {str(e)[:180]}", "err")
            self.patch(source="cache" if self.session is None else "live")
            if self.session is None:
                self.add_log("提示：请确认手环已进入配对/可连接模式、手机蓝牙已关闭；若仍失败可在「设备」页点“重新配对”再试", "warn")

    async def _repair(self):
        """用户明确要求重新配对：先断开会话（如有），再解配/配对/连接。"""
        if self.state.get("busy"):
            self.add_log("当前有操作在进行中，请稍候", "warn")
            return
        if self.session is not None:
            await self._disconnect(note="重新配对前已断开旧会话")
        await self._connect(repair=True)

    def _apply_realtime_sample(self, s: dict):
        """把一条 RealTimeStats 事件并入 state；实时流每次推送都会调用。"""
        upd = {}
        # 注意：RealTimeStats.standingHours 实测与每日汇总的 standHours 语义不一致（实时流里为 0），
        # 站立小时数以每日汇总/同步结果为准，不用实时流覆盖。
        for k in ("steps", "calories"):
            if s.get(k) is not None:
                upd[k] = s[k]
        hr = s.get("heartRate")
        if hr and hr > 10:
            upd["heartRate"] = hr
            upd["hrTime"] = time.strftime("%H:%M")
            with self.lock:
                hist = self.state.setdefault("hrHistory", [])
                if not hist or hist[-1] != hr:
                    hist.append(hr)
                    del hist[:-24]
        if upd:
            upd["lastRealtimeAt"] = time.strftime("%H:%M:%S")
            self.patch_realtime(**upd)
            self.patch(lastSync=time.strftime("%H:%M"), source="live")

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
        try:
            await band._send_data(1, cmd_realtime(True), encrypted=True)
            self.patch(streaming=True)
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
                self.session = None
                self.patch(connected=False, busy=False, busyLabel="")
                self.add_log("手环连接已断开（实时流停止）", "warn")
                try:
                    await sess.close()
                except Exception:
                    pass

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
            self.add_log("未连接手环，先点击“连接手环”", "warn")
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
            self.add_log("未连接手环"); return
        await self._stop_stream(send_stop=True)
        self.add_log("实时流已手动停止", "ok")

    def _refresh_health_state(self):
        """把 health.json 的最新摘要同步进 UI state（在 worker loop 里调用即可）。"""
        try:
            hum = health_mod.summary_for_ui()
            self.patch(health=hum, sleep=hum.get("sleep"))
            today = hum.get("today") or {}
            rt_upd = {}
            if today.get("steps"):
                rt_upd["steps"] = today["steps"]
            if today.get("activeCalories") is not None:
                rt_upd["calories"] = today["activeCalories"]
            if today.get("standHours") is not None:
                rt_upd["standingHours"] = today["standHours"]
            if today.get("hrResting"):
                rt_upd["restingHr"] = today["hrResting"]
            if rt_upd:
                self.patch_realtime(**rt_upd)
                self.patch(lastSync=time.strftime("%H:%M"))
        except Exception as e:  # noqa: BLE001
            self.add_log(f"读取健康数据摘要失败：{type(e).__name__}: {str(e)[:120]}", "warn")

    async def _sync_health(self, days: int = 7):
        if self.state["busy"]:
            self.add_log("当前有操作在进行中，请稍候")
            return
        if self.session is None:
            # 未连接手环也能同步：从云端读取手机已同步的睡眠摘要
            self.patch(busy=True, busyLabel="正在从云端获取睡眠数据…")
            try:
                await health_mod.sync_cloud_sleep(int(days), log_fn=self.add_log)
                self._refresh_health_state()
                self.add_log("云端睡眠同步完成（手环未连接，仅更新睡眠；步数等需连接手环）", "ok")
            except Exception as e:  # noqa: BLE001
                self.add_log(f"云端睡眠同步失败：{type(e).__name__}: {str(e)[:160]}", "err")
            self.patch(busy=False, busyLabel="")
            return
        self.patch(busy=True, busyLabel="正在同步健康数据…")
        try:
            res = await self.session.sync_health(int(days))
            try:
                await health_mod.sync_cloud_sleep(int(days), log_fn=self.add_log)
            except Exception as e:  # noqa: BLE001
                self.add_log(f"云端睡眠补充失败（不影响手环同步）：{type(e).__name__}: {str(e)[:120]}", "warn")
            self._refresh_health_state()
            self.patch(busy=False, busyLabel="")
            self.add_log(f"健康数据同步完成：文件 {res.get('files', 0)} 个，睡眠 {res.get('sleep', 0)} 条，每日汇总 {res.get('daily', 0)} 天", "ok")
        except Exception as e:  # noqa: BLE001
            self.patch(busy=False, busyLabel="")
            self.add_log(f"健康数据同步失败：{type(e).__name__}: {str(e)[:160]}", "err")

    async def _sync_time(self):
        if self.session is None:
            self.add_log("未连接手环，先点击“连接手环”", "warn")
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
        sess = self.session
        if sess is not None:
            await self._stop_stream(send_stop=True)
        self.session = None
        self.patch(busy=False, busyLabel="", connected=False, streaming=False)
        if sess is not None:
            try:
                await sess.close()
                self.add_log(note)
            except Exception as e:  # noqa: BLE001
                self.add_log(f"断开时出错：{type(e).__name__}: {str(e)[:120]}", "warn")

    # ------------------------------------------------------------ scheduling from HTTP threads
    def trigger_connect(self):
        self.submit(self._connect())

    def trigger_repair(self):
        self.submit(self._repair())

    def trigger_heartbeat(self):
        self.submit(self._heartbeat())

    def trigger_stop_stream(self):
        self.submit(self._stop_stream_manual())

    def trigger_sync_time(self):
        self.submit(self._sync_time())

    def trigger_sync_health(self, days: int = 7):
        self.submit(self._sync_health(days))

    def trigger_disconnect(self):
        self.submit(self._disconnect())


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
    server_version = "MiBandPC/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # silence access logs
        pass

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/events":
            return self._sse()
        if path == "/api/state":
            return self._json(self.svc.snapshot())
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
        if fp.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        elif fp.suffix in (".js", ".css"):
            ctype += "; charset=utf-8"
        data = fp.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _sse(self):
        """Server-Sent Events：状态一有变化就推送完整快照；15 秒无变化时发注释心跳保活。"""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            self.wfile.write(b"retry: 1000\n\n"); self.wfile.flush()
        except Exception:
            return
        q = self.svc.subscribe()
        try:
            while True:
                try:
                    snap = q.get(timeout=15)
                except queuelib.Empty:
                    self.wfile.write(b": ping\n\n"); self.wfile.flush()
                    continue
                payload = json.dumps(snap, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                self.wfile.write(b"data: " + payload + b"\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError, ValueError):
            pass
        finally:
            self.svc.unsubscribe(q)
            self.close_connection = True

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        raw_body = b""
        if length:
            try:
                raw_body = self.rfile.read(length)
            except Exception:
                raw_body = b""
        try:
            if path == "/api/connect":
                self.svc.trigger_connect()
            elif path == "/api/repair":
                self.svc.trigger_repair()
            elif path == "/api/heartbeat":
                self.svc.trigger_heartbeat()
            elif path == "/api/stop-stream":
                self.svc.trigger_stop_stream()
            elif path == "/api/sync-time":
                self.svc.trigger_sync_time()
            elif path == "/api/sync-health":
                days = 7
                try:
                    if raw_body:
                        days = int(json.loads(raw_body).get("days", 7))
                except Exception:
                    days = 7
                self.svc.trigger_sync_health(days)
            elif path == "/api/disconnect":
                self.svc.trigger_disconnect()
            else:
                return self._json({"ok": False, "error": "unknown endpoint"}, 404)
            return self._json({"ok": True})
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
            subprocess.Popen([
                edge, f"--app={url}", "--window-size=470,940", "--window-position=120,40",
                f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                "--disable-features=msEdgeSidebarV2,msEdgeTabPreloads",
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
    url = f"http://127.0.0.1:{args.port}/"
    # Windows 上 HTTPServer 默认 SO_REUSEADDR 会允许两个进程同时 bind 同一端口，这里显式探测是否已在运行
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
