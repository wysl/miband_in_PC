"""小米手环 11 · 蓝牙经典 SPP 客户端。

带 V1 版本探测 → V2 会话配置 → 鉴权 → 读取/控制。
用法:
  python spp_band.py info [variant]     # 设备信息 + 电量（默认 nonce）
  python spp_band.py time               # 同步 PC 当前时间与时区到手环
  python spp_band.py hr [秒数]           # 开启实时心率/步数推送并打印
  python spp_band.py all [秒数]          # info + 时间同步 + 实时心率
  加 --repair：直接连接失败时才解除经典配对并重新配对（默认不自动重配）
  python spp_band.py <nonce|id|auto>    # 兼容旧用法：只做鉴权+info
"""
from __future__ import annotations
import asyncio, datetime as dt, json, logging, pathlib, sys, time
from band import (Band, log, STATE, DEFAULT_ADDR, AUTH, SYS, encode_v2, crc16arc,
                  cmd_system, decode_cmd, pb_parse, _one, _fv, _fb, _vi)
from cryptography.hazmat.primitives.ciphers.aead import AESCCM
import hmac, hashlib

V1_VERSION_REQ = bytes.fromhex("badcfe00c00300000000ef")  # 见 miband-hack v1VersionRequest()
HEALTH = 8
HR_SERVICE_UUID = "0000180d-0000-1000-8000-00805f9b34fb"
HR_MEASUREMENT_UUID = "00002a37-0000-1000-8000-00805f9b34fb"
BATTERY_LEVEL_UUID = "00002a19-0000-1000-8000-00805f9b34fb"


def parse_hr_measurement(data: bytes | bytearray) -> int | None:
    """解析标准 BLE Heart Rate Measurement (0x2A37) 特征值。"""
    if len(data) < 2:
        return None
    flags = data[0]
    if flags & 0x01:
        if len(data) < 3:
            return None
        bpm = int.from_bytes(data[1:3], "little")
    else:
        bpm = data[1]
    return bpm if 25 <= bpm <= 240 else None


# ---------------------------------------------------------------- 命令构造
def _field_sint32(num: int, value: int) -> bytes:
    """protobuf sint32：ZigZag 编码。"""
    zz = ((value << 1) ^ (value >> 31)) & 0xFFFFFFFF
    return _fv(num, zz)


def cmd_clock(now: dt.datetime | None = None) -> bytes:
    """Command{type=2, subtype=3, system.clock}  —— 字段号来自 Gadgetbridge wear_system.proto。"""
    local = (now or dt.datetime.now()).astimezone()
    date = _fv(1, local.year) + _fv(2, local.month) + _fv(3, local.day)
    tm = (_fv(1, local.hour) + _fv(2, local.minute) + _fv(3, local.second) + _fv(4, local.microsecond // 1000))
    offset = local.utcoffset() or dt.timedelta(0)
    dst = local.dst() or dt.timedelta(0)
    # 时区名用 IANA 名称（Windows 上通常无法直接拿到 IANA 名；中国大陆默认 Asia/Shanghai）
    zone_name = "Asia/Shanghai" if offset == dt.timedelta(hours=8) else "UTC"
    tz = (_field_sint32(1, int(offset.total_seconds() // 900)) + _field_sint32(2, int(dst.total_seconds() // 900)) + _fb(3, zone_name.encode()))
    clock = _fb(1, date) + _fb(2, tm) + _fb(3, tz) + _fv(4, 0)  # isNot24hour = false → 24 小时制
    system = _fb(4, clock)
    return _fv(1, SYS) + _fv(2, 3) + _fb(4, system)


def cmd_realtime(enable: bool) -> bytes:
    """Command{type=8, subtype=45 开启 / 46 停止}；事件为 type=8 subtype=47 health.realTimeStats(39)。"""
    return _fv(1, HEALTH) + _fv(2, 45 if enable else 46)


def cmd_find_watch(start: bool = True) -> bytes:
    """Command{type=2, subtype=18, system(4){findDevice(5)=0(start)|1(stop)}}（Gadgetbridge wear_system.proto）。"""
    return _fv(1, SYS) + _fv(2, 18) + _fb(4, _fv(5, 0 if start else 1))


def parse_realtime(cmd: dict) -> dict | None:
    """解析 type=8 subtype=47 的 RealTimeStats 或标准 BLE 心率广播事件。"""
    if cmd.get("hr_broadcast"):
        hr = cmd.get("heartRate")
        return {"heartRate": hr} if hr else None
    if cmd.get("type") != HEALTH or cmd.get("subtype") != 47:
        return None
    h = _one(cmd.get("fields", {}), 10)
    if h is None: return None
    health = pb_parse(h); r = _one(health, 39)
    if r is None: return None
    rts = pb_parse(r)
    return {"steps": _one(rts, 1), "calories": _one(rts, 2), "unknown3": _one(rts, 3),
            "heartRate": _one(rts, 4), "unknown5": _one(rts, 5), "standingHours": _one(rts, 6),
            "raw": r.hex()}


# ---------------------------------------------------------------- SPP 链路
class SppBand(Band):
    def __init__(self, sock, reader, writer, auth_key: bytes, phone_id: str = "", companion: str = "auto", on_disconnect=None):
        super().__init__(None, auth_key, phone_id, companion)  # type: ignore[arg-type]
        self.sock = sock; self.reader = reader; self.writer = writer
        self.mode = "detect"
        self._read_task = None; self._closed = False
        self._on_disconnect = on_disconnect
        self._disconnect_notified = False

    def _notify_disconnect(self):
        if self._disconnect_notified:
            return
        self._disconnect_notified = True
        cb = self._on_disconnect
        if cb is not None:
            try:
                cb(self)
            except Exception:
                pass

    async def start(self):
        self._read_task = asyncio.create_task(self._read_loop())
        log.info("→ SPP V1 version request")
        await self._raw_write(V1_VERSION_REQ)

    async def _raw_write(self, data: bytes):
        self.writer.write_bytes(data)
        await self.writer.store_async()

    async def _write(self, data: bytes):
        async with self.write_lock:
            await self._raw_write(data)

    async def _read_loop(self):
        unexpected = False
        try:
            while not self._closed:
                n = await self.reader.load_async(4096)
                if not n:
                    log.info("SPP stream closed by band"); self._closed = True; unexpected = True; break
                data = bytes(self.reader.read_buffer(n))
                if self.mode == "detect":
                    await self._on_detect_bytes(data)
                else:
                    self._on_notify(None, bytearray(data))
        except asyncio.CancelledError:
            pass
        except Exception as e:
            self._closed = True; unexpected = True
            log.warning("SPP reader stopped: %s %s", type(e).__name__, str(e)[:120])
        finally:
            if unexpected:
                self._notify_disconnect()

    async def _on_detect_bytes(self, data: bytes):
        self.rx.extend(data)
        while True:
            buf = self.rx
            if len(buf) < 11: return
            if buf[0:3] != b"\xba\xdc\xfe":
                nxt = buf.find(b"\xba\xdc\xfe", 1)
                del buf[: nxt if nxt > 0 else len(buf)]; continue
            size = int.from_bytes(buf[5:7], "little") + 8
            if len(buf) < size: return
            frame = bytes(buf[:size]); del buf[:size]
            if frame[-1] != 0xEF:
                log.warning("bad V1 epilogue"); continue
            payload = frame[10:size - 1]
            log.info("← SPP version reply payload=%s", payload.hex())
            if payload and payload[0] >= 2:
                self.mode = "v2"; self.rx.clear()
                log.info("→ SPP V2 session config")
                await self._send_session(ios=False)
            else:
                log.warning("band speaks SPP V1 only; not implemented"); self._closed = True
            return

    async def close(self):
        self._closed = True
        if self._read_task: self._read_task.cancel()
        try: self.sock.close()
        except Exception: pass


async def open_spp(addr_hex: str, attempts: int = 3, delay: float = 1.5, timeout: float = 10.0):
    """带重试地打开 RFCOMM 连接。返回 (sock, reader, writer)。
    优先用 UNCACHED 刷新 SDP/RFCOMM 服务记录，避免 Windows 缓存句柄过期；若射频无响应则快速给出明确提示。
    """
    from winrt.windows.devices.bluetooth import BluetoothDevice, BluetoothCacheMode
    from winrt.windows.networking.sockets import StreamSocket
    from winrt.windows.storage.streams import DataWriter, DataReader, InputStreamOptions
    addr = int(addr_hex.replace(":", "").replace("-", ""), 16)
    last = None
    for i in range(attempts):
        d = None
        try:
            d = await BluetoothDevice.from_bluetooth_address_async(addr)
            if d is None:
                raise OSError("classic device not found")
            # 第 1 次尝试优先 UNCACHED 实时探测，确认手环经典蓝牙在监听；超时则回退 CACHED 试连一次
            r = None
            if i == 0:
                try:
                    r = await asyncio.wait_for(d.get_rfcomm_services_async(BluetoothCacheMode.UNCACHED), min(timeout, 8.0))
                except asyncio.TimeoutError:
                    log.warning("RFCOMM 实时发现超时（手环可能已回连手机，或经典蓝牙已休眠），尝试缓存通道直连…")
            if r is None or not r.services:
                r = await d.get_rfcomm_services_async(BluetoothCacheMode.CACHED)
            if not r.services:
                raise OSError(f"no RFCOMM service (err={r.error})")
            svc = r.services[0]
            sock = StreamSocket()
            await asyncio.wait_for(sock.connect_async(svc.connection_host_name, svc.connection_service_name), timeout)
            log.info("SPP RFCOMM connected (attempt %s/%s)", i + 1, attempts)
            reader = DataReader(sock.input_stream); reader.input_stream_options = InputStreamOptions.PARTIAL
            writer = DataWriter(sock.output_stream)
            return sock, reader, writer
        except Exception as e:
            last = e
            log.warning("SPP connect attempt %s/%s failed: %s %s", i + 1, attempts, type(e).__name__, str(e)[:90])
            if i + 1 < attempts:
                await asyncio.sleep(delay)
        finally:
            if d is not None:
                try:
                    d.close()
                except Exception:
                    pass
    if isinstance(last, asyncio.TimeoutError):
        raise TimeoutError(
            "手环蓝牙无响应（超时）：请确认①手机蓝牙已关闭（离开范围时手环常自动回连手机）；"
            "②若仍无响应，说明手环已休眠经典蓝牙，请在手环端唤醒/进入配对模式后重试或使用「新连接 / 重新匹配」"
        ) from last
    raise last  # type: ignore[misc]


def _auth_key_record():
    from crypto_store import read_secret_json
    recs = read_secret_json(STATE / "band_key.json") or []
    rec = next((r for r in recs if r.get("key") and str(r.get("model", "")).startswith("miwear")), None)
    if rec is None:
        rec = next((r for r in recs if r.get("key") and len(str(r.get("key")).strip()) == 32), None)
    return rec


class HrBroadcastBand:
    """标准 BLE 心率广播 (0x180D / 0x2A37) 轻会话：无需 Auth Key、无需断开手机连接。"""
    is_hr_broadcast = True

    def __init__(self, client, name: str = "BLE 心率广播", address: str = "", on_disconnect=None):
        self.client = client
        self.name = name or "BLE 心率广播"
        self.address = address
        self.realtime_q: asyncio.Queue = asyncio.Queue()
        self._closed = False
        self._on_disconnect = on_disconnect
        self._disconnect_notified = False

    def _notify_disconnect(self):
        if self._disconnect_notified:
            return
        self._disconnect_notified = True
        self._closed = True
        cb = self._on_disconnect
        if cb is not None:
            try:
                cb(self)
            except Exception:
                pass

    def _on_hr_notify(self, _sender, data: bytearray):
        bpm = parse_hr_measurement(data)
        if bpm is not None:
            self.realtime_q.put_nowait({
                "type": HEALTH,
                "subtype": 47,
                "hr_broadcast": True,
                "heartRate": bpm,
            })

    async def start(self):
        await self.client.start_notify(HR_MEASUREMENT_UUID, self._on_hr_notify)
        log.info("← 已订阅标准 BLE 心率广播 (0x180D / 0x2A37)")

    async def _send_data(self, channel: int, body: bytes, encrypted: bool = False):
        return None

    async def get_battery_level(self) -> int | None:
        try:
            raw = await self.client.read_gatt_char(BATTERY_LEVEL_UUID)
            if raw:
                return int(raw[0])
        except Exception:
            pass
        return None

    async def get_info(self) -> dict:
        res: dict = {"device": {"model": self.name, "firmware": "BLE 心率广播", "serial": ""}}
        lvl = await self.get_battery_level()
        if lvl is not None:
            res["battery"] = {"level": lvl, "state": 0}
        return res

    async def close(self):
        self._closed = True
        if self.client is not None:
            try:
                await self.client.stop_notify(HR_MEASUREMENT_UUID)
            except Exception:
                pass
            try:
                if getattr(self.client, "is_connected", False):
                    await self.client.disconnect()
            except Exception:
                pass


class Session:
    """一次已鉴权的 SPP / BLE V2 / BLE 心率广播会话。"""
    def __init__(self, band, sock):
        self.band = band; self.sock = sock

    async def close(self):
        await self.band.close()

    async def get_info(self):
        return await self.band.get_info()

    async def get_battery(self) -> dict | None:
        if getattr(self.band, "is_hr_broadcast", False):
            lvl = await self.band.get_battery_level()
            return {"level": lvl, "state": 0} if lvl is not None else None
        await self.band._send_data(1, cmd_system(1), encrypted=True)
        cmd = await self.band._wait_cmd(10.0, lambda c: c.get("type") == SYS and c.get("subtype") == 1)
        if cmd and cmd.get("system"):
            power = pb_parse(_one(cmd["system"], 2, b"")); batt = pb_parse(_one(power, 1, b""))
            return {"level": _one(batt, 1), "state": _one(batt, 2)}
        return None

    async def find_band(self, start: bool = True):
        if getattr(self.band, "is_hr_broadcast", False):
            log.info("心率广播模式不支持查找手环指令")
            return
        await self.band._send_data(1, cmd_find_watch(start), encrypted=True)
        log.info("→ find watch: %s", "START" if start else "STOP")

    async def sync_health(self, days: int = 7):
        if getattr(self.band, "is_hr_broadcast", False):
            return {"files": 0, "sleep": 0, "daily": 0}
        from health import sync_health
        return await sync_health(self.band, days=days, log_fn=log.info)

    async def sync_time(self, now: dt.datetime | None = None):
        if getattr(self.band, "is_hr_broadcast", False):
            return
        cmd = cmd_clock(now)
        log.info("→ set clock: %s", (now or dt.datetime.now().astimezone()).isoformat(timespec="seconds"))
        await self.band._send_data(1, cmd, encrypted=True)
        # 手环对 set clock 不一定回复；等 1.0 秒看有没有异常命令
        await asyncio.sleep(1.0)

    async def heartbeat(self, seconds: float = 15.0, until_hr: bool = True, on_sample=None):
        """开启实时统计，收集事件后停止。返回 samples 列表。"""
        samples = []
        while not self.band.realtime_q.empty():
            self.band.realtime_q.get_nowait()
        await self.band._send_data(1, cmd_realtime(True), encrypted=True)
        log.info("→ realtime stats START (collect %.0fs)", seconds)
        end = time.monotonic() + seconds
        try:
            while time.monotonic() < end and not self.band._closed:
                left = max(0.1, end - time.monotonic())
                try:
                    cmd = await asyncio.wait_for(self.band.realtime_q.get(), left)
                except asyncio.TimeoutError:
                    break
                s = parse_realtime(cmd)
                if s is None: continue
                samples.append(s)
                log.info("← realtime: heartRate=%s steps=%s calories=%s standingHours=%s", s.get("heartRate"), s.get("steps"), s.get("calories"), s.get("standingHours"))
                if on_sample is not None:
                    try:
                        on_sample(s)
                    except Exception:
                        pass
                if until_hr and s.get("heartRate") and s["heartRate"] > 10:
                    break
        finally:
            try:
                await self.band._send_data(1, cmd_realtime(False), encrypted=True)
                log.info("→ realtime stats STOP")
            except Exception as e:
                log.warning("stop realtime failed: %s", type(e).__name__)
        return samples


async def open_session(addr_hex: str = DEFAULT_ADDR, variant: str = "auto", attempts: int = 3,
                       auto_repair: bool = False, connect_timeout: float = 15.0, on_disconnect=None) -> Session:
    rec = _auth_key_record()
    if not rec or not rec.get("key"):
        raise RuntimeError("no auth key in state/band_key.json")
    log.info("using auth key for %r (%s), phone_id=%s", rec.get("name"), rec.get("model"), "present" if rec.get("phone_id") else "absent")
    try:
        # 已配对时直接连接（不解除配对、不重新走配对）。给足超时：待机后的经典链路建立可能超过 10 秒。
        sock, reader, writer = await open_spp(addr_hex, attempts=attempts, delay=1.5, timeout=connect_timeout)
    except Exception as first_err:
        if not auto_repair:
            raise
        log.warning("SPP connect failed (%s). Windows 经典配对记录可能已失效 → 解除配对并重新配对", type(first_err).__name__)
        from classic_pair import unpair_classic, pair_classic
        await unpair_classic(addr_hex, quiet=True)
        await asyncio.sleep(0.5)
        print(">>> 需要重新配对：请确认手环已进入配对/可连接模式，并在手环屏幕上点“允许/确认配对” <<<", flush=True)
        if not await pair_classic(addr_hex):
            raise RuntimeError("classic re-pair failed：手环未确认配对或未处于配对模式")
        sock, reader, writer = await open_spp(addr_hex, attempts=attempts, delay=1.0, timeout=connect_timeout)
    band = SppBand(sock, reader, writer, bytes.fromhex(rec["key"]), rec.get("phone_id") or "", "auto", on_disconnect=on_disconnect)
    await band.start()
    try:
        await asyncio.wait_for(band.config_evt.wait(), 10.0)
    except asyncio.TimeoutError:
        log.warning("no session config reply (mode=%s)", band.mode)
    ok = await band.authenticate(variant)
    if not ok:
        await band.close()
        raise RuntimeError("AUTH_FAILED")
    return Session(band, sock)


async def open_ble_session(addr_hex: str = DEFAULT_ADDR, variant: str = "auto", attempts: int = 2,
                           pair: bool = False, connect_timeout: float = 18.0, on_disconnect=None) -> Session:
    """打开 BLE V2 (fe95 / 005e, 005f) 会话，用于小米手环 9 Active 等仅支持 BLE V2 的设备。"""
    from bleak import BleakClient
    rec = _auth_key_record()
    if not rec or not rec.get("key"):
        raise RuntimeError("no auth key in state/band_key.json")
    log.info("BLE V2: using auth key for %r (%s), phone_id=%s",
             rec.get("name"), rec.get("model"), "present" if rec.get("phone_id") else "absent")
    addr_int = int(addr_hex.replace(":", "").replace("-", ""), 16)
    holder: dict[str, Band | None] = {"band": None}

    def _on_ble_disc(_client):
        b = holder["band"]
        if b is not None and not b._closed:
            log.info("BLE V2 link disconnected by band")
            b._notify_disconnect()

    client = None
    last_err = None
    for i in range(max(1, attempts)):
        try:
            c = BleakClient(addr_hex, timeout=connect_timeout, disconnected_callback=_on_ble_disc)
            try:
                await c.connect()
            except Exception:
                # 已配对未广播时，直接把 BLE 地址传给 WinRT 后端跳过扫描
                c = BleakClient(addr_hex, timeout=connect_timeout, disconnected_callback=_on_ble_disc)
                try:
                    c._backend._device_info = addr_int
                except Exception:
                    pass
                await c.connect()
            client = c
            log.info("BLE V2 connected %s (attempt %s/%s, mtu=%s)", addr_hex, i + 1, attempts, getattr(c, "mtu_size", "?"))
            break
        except Exception as e:
            last_err = e
            log.warning("BLE V2 connect attempt %s/%s failed: %s %s", i + 1, attempts, type(e).__name__, str(e)[:100])
            if i + 1 < attempts:
                await asyncio.sleep(1.5)
    if client is None:
        raise last_err or OSError("BLE V2 connect failed")

    if pair:
        try:
            log.info("BLE V2: requesting OS BLE pair (手环屏幕如弹出确认请点允许)…")
            await asyncio.wait_for(client.pair(), 40.0)
        except Exception as e:
            log.warning("BLE V2 OS pair warning: %s %s", type(e).__name__, str(e)[:100])
        if not client.is_connected:
            await client.connect()

    band = Band(client, bytes.fromhex(rec["key"]), rec.get("phone_id") or "", "auto", on_disconnect=on_disconnect)
    holder["band"] = band
    await band.start()
    try:
        await asyncio.wait_for(band.config_evt.wait(), 10.0)
    except asyncio.TimeoutError:
        log.warning("BLE V2: no session config reply within 10s; continuing anyway")
    ok = await band.authenticate(variant)
    if not ok:
        await band.close()
        raise RuntimeError("BLE_V2_AUTH_FAILED")
    return Session(band, client)


async def open_hr_broadcast_session(
    addr_hex: str = "",
    scan_timeout: float = 6.0,
    connect_timeout: float = 15.0,
    on_disconnect=None,
) -> Session:
    """打开标准 BLE 心率广播 (0x180D / 0x2A37) 会话。
    无需 Auth Key、无需断开手机连接：先扫描广播 0x180D 的设备，优先匹配指定 MAC。
    """
    from bleak import BleakClient, BleakScanner

    target_norm = addr_hex.strip().replace("-", ":").upper() if addr_hex else ""
    found_dev = None
    found_name = ""

    log.info("BLE 心率广播：正在扫描 0x180D 设备（%.0fs）…", scan_timeout)
    try:
        discovered = await BleakScanner.discover(timeout=scan_timeout, return_adv=True)
        hr_candidates = []
        for dev, adv in discovered.values():
            uuids = [u.lower() for u in (adv.service_uuids or [])]
            has_hr = any(u == HR_SERVICE_UUID or u.startswith("0000180d") for u in uuids)
            if has_hr:
                hr_candidates.append((dev, adv))
        if hr_candidates:
            # 优先匹配目标 MAC，其次信号最强的 0x180D 广播设备
            hr_candidates.sort(
                key=lambda item: (
                    0 if target_norm and item[0].address.upper() == target_norm else 1,
                    -(item[1].rssi if item[1].rssi is not None else -999),
                )
            )
            found_dev, adv = hr_candidates[0]
            found_name = adv.local_name or found_dev.name or found_dev.address
            log.info("BLE 心率广播：命中 %r [%s] (rssi=%s)", found_name, found_dev.address, adv.rssi)
    except Exception as e:
        log.warning("BLE 心率广播扫描异常：%s %s", type(e).__name__, str(e)[:100])

    target = found_dev or (target_norm if target_norm else None)
    if target is None:
        raise RuntimeError("未扫描到开启心率广播 (0x180D) 的手环：请确认手环已开启「心率广播」")

    holder: dict[str, HrBroadcastBand | None] = {"band": None}

    def _on_disc(_client):
        b = holder["band"]
        if b is not None and not b._closed:
            log.info("BLE 心率广播连接已断开")
            b._notify_disconnect()

    client = BleakClient(target, timeout=connect_timeout, disconnected_callback=_on_disc)
    await client.connect()
    try:
        hr_char = client.services.get_characteristic(HR_MEASUREMENT_UUID)
        if hr_char is None:
            raise RuntimeError("设备未提供标准心率特征 (0x2A37)，请确认手环已开启「心率广播」")
        addr_str = getattr(found_dev, "address", None) or target_norm
        band = HrBroadcastBand(client, name=found_name or "BLE 心率广播", address=addr_str, on_disconnect=on_disconnect)
        holder["band"] = band
        await band.start()
        return Session(band, client)
    except Exception:
        try:
            await client.disconnect()
        except Exception:
            pass
        raise


async def run_action(action: str = "info", variant: str = "nonce", seconds: float = 15.0, repair: bool = False, days: int = 7):
    sess = await open_session(DEFAULT_ADDR, variant, auto_repair=repair)
    try:
        result = {}
        if action in ("info", "all"):
            result["info"] = await sess.get_info()
        if action in ("time", "all"):
            await sess.sync_time()
            result["time_synced"] = True
        if action in ("hr", "all"):
            result["realtime"] = await sess.heartbeat(seconds)
        if action == "sync":
            result["health"] = await sess.sync_health(days)
        (STATE / "last_info.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        print("RESULT", json.dumps(result, ensure_ascii=False))
        return 0
    finally:
        await sess.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S", stream=sys.stdout)
    STATE.mkdir(exist_ok=True)
    fh = logging.FileHandler(STATE / "spp_auth.log", mode="w", encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    logging.getLogger().addHandler(fh)
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    repair = "--repair" in sys.argv[1:] or "--auto-repair" in sys.argv[1:]
    known_actions = ("info", "time", "hr", "all", "sync")
    if args and args[0] in known_actions:
        action = args[0]; variant = "nonce"; seconds = 15.0
        if action == "hr":
            seconds = float(args[1]) if len(args) > 1 else 15.0
        elif action == "all":
            seconds = float(args[2]) if len(args) > 2 else 15.0
        elif action == "info" and len(args) > 1:
            variant = args[1]
        days = int(args[1]) if action == "sync" and len(args) > 1 else 7
        rc = asyncio.run(run_action(action, variant, seconds, repair, days))
    else:
        # 兼容旧用法: spp_band.py [nonce|id|auto]
        rc = asyncio.run(run_action("info", args[0] if args else "nonce", repair=repair))
    raise SystemExit(rc)
