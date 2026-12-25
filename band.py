"""小米手环 Vela / BLE V2 (SPP V2 framing over fe95 005e/005f) 的最小 PC 客户端。
协议移植自 miband-hack (AGPL-3.0) / Gadgetbridge 的公开逆向成果。

用法:
  python band.py info [地址]
从 miband-pc/state/band_key.json 读取 auth key 与 phone_id（不回显密钥）。
"""
from __future__ import annotations
import asyncio, hashlib, hmac, json, logging, os, pathlib, struct, sys, time
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESCCM
from bleak import BleakClient

def _resolve_root() -> pathlib.Path:
    """源码运行：项目目录；PyInstaller 打包运行：持久化的用户数据目录。"""
    if getattr(sys, "frozen", False):
        p = os.environ.get("MIBAND_DATA_DIR")
        if p:
            return pathlib.Path(p)
        return pathlib.Path(os.environ.get("LOCALAPPDATA") or pathlib.Path.home()) / "MiBandPC"
    return pathlib.Path(__file__).resolve().parent


ROOT = _resolve_root()
STATE = ROOT / "state"
DEFAULT_ADDR = os.environ.get("MIBAND_ADDR", "AA:BB:CC:DD:EE:FF")
SERVICE = "0000fe95-0000-1000-8000-00805f9b34fb"
CH_NOTIFY = "0000005e-0000-1000-8000-00805f9b34fb"
CH_WRITE = "0000005f-0000-1000-8000-00805f9b34fb"

log = logging.getLogger("band")

# ------------------------------------------------------------------ protobuf (minimal wire helpers)
def _vi(n: int) -> bytes:
    if n < 0: n &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = n & 0x7F; n >>= 7
        if n: out.append(b | 0x80)
        else: out.append(b); return bytes(out)

def _fv(num, v): return _vi((num << 3) | 0) + _vi(v)
def _fb(num, b): return _vi((num << 3) | 2) + _vi(len(b)) + b
def _f32(num, raw): return _vi((num << 3) | 5) + raw

def _read_vi(d, i):
    res = 0; shift = 0
    while True:
        b = d[i]; i += 1
        res |= (b & 0x7F) << shift
        if b < 0x80: return res, i
        shift += 7

def pb_parse(data: bytes) -> dict:
    out = {}; i = 0; n = len(data)
    while i < n:
        try:
            tag, i = _read_vi(data, i)
        except IndexError:
            break
        f, wt = tag >> 3, tag & 7
        if f == 0: break
        if wt == 0: v, i = _read_vi(data, i)
        elif wt == 2:
            ln, i = _read_vi(data, i); v = data[i:i + ln]; i += ln
        elif wt == 5: v = data[i:i + 4]; i += 4
        elif wt == 1: v = data[i:i + 8]; i += 8
        else: break
        out.setdefault(f, []).append(v)
    return out

def _one(fields, k, default=None):
    v = fields.get(k); return v[0] if v else default

# ------------------------------------------------------------------ crypto (ported from miband-hack)
def derive_session_keys(auth_key: bytes, phone_nonce: bytes, watch_nonce: bytes):
    hk = hmac.new(phone_nonce + watch_nonce, auth_key, hashlib.sha256).digest()
    label = b"miwear-auth"; out = b""; prev = b""; b = 1
    while len(out) < 64:
        prev = hmac.new(hk, prev + label + bytes([b]), hashlib.sha256).digest(); out += prev; b += 1
    return out[:16], out[16:32], out[32:36], out[36:40]  # dec_key, enc_key, dec_nonce, enc_nonce

def companion_device(device_type: int, api_level: float, name: str, region: str) -> bytes:
    return (_fv(1, device_type) + _f32(2, struct.pack("<f", api_level)) + _fb(3, name.encode())
            + _fv(4, 224) + _fb(5, region.encode()))

# ------------------------------------------------------------------ framing (SPP V2 / BLE V2)
def crc16arc(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc & 0xFFFF

def encode_v2(typ: int, seq: int, payload: bytes) -> bytes:
    return (bytes([0xA5, 0xA5, typ & 0x0F, seq & 0xFF]) + struct.pack("<HH", len(payload), crc16arc(payload)) + payload)

def session_config_payload(device_type: int | None = None) -> bytes:
    b = bytearray([1])
    b += bytes([1, 3, 0, 1, 0, 0])
    b += bytes([2, 2, 0, 0x00, 0xFC])
    b += bytes([3, 2, 0, 0x20, 0x00])
    b += bytes([4, 2, 0, 0x10, 0x27])
    if device_type is not None: b += bytes([5, 1, 0, device_type & 0xFF])
    return bytes(b)

def session_config_payload_ios(name: str = "iPhone", os_ver=(18, 1, 0)) -> bytes:
    """iOS 形态的 session config（miband-hack 从 iPhone HCI 抓包整理），用于 auto 的第二轮尝试。"""
    nm = name.encode()[:64]
    return (bytes([1, 1, 3, 0, 1, 0, 0, 7, 3, 0, *os_ver, 2, 2, 0, 0xFF, 0xFF, 5, 1, 0, 1,
                   6, len(nm) & 0xFF, len(nm) >> 8]) + nm + bytes([3, 2, 0, 0x10, 0x00, 4, 2, 0, 0x98, 0x3A]))

def parse_session_config(p: bytes) -> dict:
    cfg = {"op": p[0] if p else -1}; off = 1
    while len(p) - off >= 3:
        key = p[off]; size = int.from_bytes(p[off + 1:off + 3], "little"); off += 3
        if len(p) - off < size: break
        if size == 2:
            v = int.from_bytes(p[off:off + 2], "little")
            if key == 2: cfg["max_frame"] = v
            if key == 3: cfg["tx_window"] = v
            if key == 4: cfg["timeout"] = v
        off += size
    return cfg

# ------------------------------------------------------------------ commands
AUTH = 1; SYS = 2
def cmd_auth_verify(nonce: bytes, device_id: str | None = None, check_dynamic_code: bool = False) -> bytes:
    av = _fb(1, nonce)
    if device_id: av += _fb(2, device_id.encode())
    if check_dynamic_code: av += _fv(3, 1)
    return _fv(1, AUTH) + _fv(2, 26) + _fb(3, _fb(30, av))

def cmd_app_confirm(enc_nonces: bytes, enc_device_info: bytes) -> bytes:
    acct = _fb(32, _fb(1, enc_nonces) + _fb(2, enc_device_info))
    return _fv(1, AUTH) + _fv(2, 27) + _fb(3, acct)

def cmd_bind_status() -> bytes:
    return _fv(1, AUTH) + _fv(2, 0)

def cmd_system(subtype: int) -> bytes:
    return _fv(1, SYS) + _fv(2, subtype)

def decode_cmd(raw: bytes) -> dict:
    f = pb_parse(raw)
    cmd = {"type": _one(f, 1), "subtype": _one(f, 2), "status": _one(f, 100), "raw": raw, "fields": f}
    if 3 in f: cmd["auth"] = pb_parse(f[3][0])
    if 4 in f: cmd["system"] = pb_parse(f[4][0])
    return cmd

ACCOUNT_ERRORS = {0: "NO_ERROR", 1: "HAVE_BOUND", 2: "INFO_MISSING", 3: "INVALID_PARAM", 4: "NO_BOUND", 5: "SERVER_ERROR",
                  6: "CANCEL", 7: "VERIFY_ERROR", 8: "STATE_NOT_MATCH", 9: "USER_CHANGED", 10: "CONNECTION_REACH_LIMIT", 100: "UNKNOWN"}

# ------------------------------------------------------------------ band session
class Band:
    def __init__(self, client: BleakClient, auth_key: bytes, phone_id: str = "", companion: str = "auto", on_disconnect=None):
        self.client = client
        self.auth_key = auth_key; self.phone_id = phone_id.strip()
        self.companion = companion
        self.rx = bytearray(); self.next_seq = 0; self.unacked: list[tuple[int, bytes]] = []
        self.cmds: asyncio.Queue = asyncio.Queue()
        self.activity_q: asyncio.Queue = asyncio.Queue()   # SPP V2 channel 5：活动文件分片（已解密）
        self.realtime_q: asyncio.Queue = asyncio.Queue()   # 8/47 实时统计事件（心率/步数/热量）
        self.config_evt = asyncio.Event(); self.tx_window = 32
        self.write_lock = asyncio.Lock()
        self.dec_key = self.enc_key = self.dec_nonce = self.enc_nonce = b""
        self.encrypted = False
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

    async def close(self):
        self._closed = True
        if self.client is not None:
            try:
                if getattr(self.client, "is_connected", False):
                    await self.client.disconnect()
            except Exception:
                pass

    # -------- low level
    async def start(self):
        await self.client.start_notify(CH_NOTIFY, self._on_notify)
        await self._send_session(None)

    def _on_notify(self, _sender, data: bytearray):
        self.rx.extend(data)
        while True:
            buf = self.rx
            if len(buf) < 8: return
            if buf[0] != 0xA5 or buf[1] != 0xA5:
                nxt = buf.find(b"\xA5\xA5", 1)
                del buf[: nxt if nxt > 0 else len(buf)]; continue
            ln = int.from_bytes(buf[4:6], "little"); size = 8 + ln
            if len(buf) < size: return
            frame = bytes(buf[:size]); del buf[:size]
            if crc16arc(frame[8:]) != int.from_bytes(frame[6:8], "little"):
                log.warning("frame crc mismatch, dropped"); continue
            self._handle_frame(frame)

    async def _write(self, data: bytes):
        mtu = getattr(self.client, "mtu_size", 23) or 23
        chunk = max(20, mtu - 3)
        async with self.write_lock:
            for off in range(0, len(data), chunk):
                await self.client.write_gatt_char(CH_WRITE, data[off:off + chunk], response=False)

    def _send_frame(self, frame: bytes):
        t = asyncio.create_task(self._safe_write(frame))
        return t

    async def _safe_write(self, frame: bytes):
        try:
            await self._write(frame)
        except Exception as e:
            log.debug("write failed: %s", type(e).__name__)

    def _handle_frame(self, f: bytes):
        typ = f[2] & 0x0F; seq = f[3]; payload = f[8:]
        if typ == 2:  # session config
            cfg = parse_session_config(payload)
            if cfg.get("tx_window"): self.tx_window = max(1, min(32, cfg["tx_window"]))
            log.info("← session config %s", cfg)
            self.config_evt.set()
        elif typ == 3:  # data
            self._send_frame(encode_v2(1, seq, b""))  # ACK
            if len(payload) < 2: return
            ch = payload[0] & 0x0F; op = payload[1]; body = payload[2:]
            if op == 2:
                if not self.enc_key: log.warning("encrypted frame before auth; ignored"); return
                body = self._aes_ctr(self.dec_key, self.dec_key, body)
            if ch == 1:
                try: cmd = decode_cmd(body)
                except Exception as e:
                    log.warning("command decode failed: %s", e); return
                if cmd.get("type") == 8 and cmd.get("subtype") == 47:
                    self.realtime_q.put_nowait(cmd)
                else:
                    self.cmds.put_nowait(cmd)
            elif ch == 5:
                self.activity_q.put_nowait(body)
            else:
                log.info("← channel %s op %s len %s", ch, op, len(body))
        elif typ == 1:  # ACK
            for i, (s, _) in enumerate(self.unacked):
                if s == seq:
                    del self.unacked[: i + 1]; break
        elif typ == 0:  # NACK: expected seq
            for s, fr in list(self.unacked):
                if s == seq: self._send_frame(fr)
            log.info("← NACK expected seq %s", seq)

    async def _send_data(self, channel: int, body: bytes, encrypted: bool = False):
        if encrypted: body = self._aes_ctr(self.enc_key, self.enc_key, body)
        payload = bytes([channel & 0x0F, 2 if encrypted else 1]) + body
        seq = self.next_seq; self.next_seq = (seq + 1) & 0xFF
        frame = encode_v2(3, seq, payload)
        self.unacked.append((seq, frame))
        await self._write(frame)

    async def _send_session(self, device_type: int | None = None, ios: bool = False):
        self.next_seq = 0; self.unacked.clear(); self.rx.clear(); self.cmds = asyncio.Queue()
        self.activity_q = asyncio.Queue()
        self.realtime_q = asyncio.Queue()
        self.config_evt.clear()
        payload = session_config_payload_ios() if ios else session_config_payload(device_type)
        await self._write(encode_v2(2, 0, payload))

    @staticmethod
    def _aes_ctr(key: bytes, iv: bytes, data: bytes) -> bytes:
        c = Cipher(algorithms.AES(key), modes.CTR(iv)).encryptor()
        return c.update(data) + c.finalize()

    # -------- helpers
    async def _wait_cmd(self, timeout: float, match=lambda c: True):
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0: return None
            try: cmd = await asyncio.wait_for(self.cmds.get(), left)
            except asyncio.TimeoutError: return None
            if match(cmd): return cmd
            log.info("  (not the awaited reply: type=%s subtype=%s raw=%s)", cmd.get("type"), cmd.get("subtype"), cmd.get("raw", b"")[:160].hex())

    @staticmethod
    def _auth_desc(auth: dict) -> str:
        return f"bindStatus={_one(auth,1)} errorCode={_one(auth,3)} appVerify={'yes' if 30 in auth else 'no'} deviceVerify={'yes' if 31 in auth else 'no'} appConfirm={'yes' if 32 in auth else 'no'} step4={'yes' if 33 in auth else 'no'}"

    # -------- auth
    def _attempts(self):
        out = [{"id": "nonce"}]
        pid = self.phone_id
        if pid: out.append({"id": "id", "device_id": pid})
        if pid and "_" in pid:
            head = pid.split("_")[0]
            if len(head) == 36 and head.count("-") == 4:
                for tag, val in (("uuid", head), ("uuid-upper", head.upper()), ("uuid-lower", head.lower())):
                    if all(val != a.get("device_id") for a in out): out.append({"id": tag, "device_id": val})
        out.append({"id": "code", "device_id": pid or None, "check": True})
        # 第二轮：按 iOS 手机的 session config 重启会话，再试同样的 shape（与 miband-hack auto 一致）
        first = list(out)
        for a in first:
            if a.get("check"): continue
            out.append({**a, "id": "ios+" + a["id"], "session": "ios"})
        return out

    async def authenticate(self, variant: str = "auto") -> bool:
        attempts = self._attempts() if variant == "auto" else [a for a in self._attempts() if a["id"] == variant]
        comp = self.companion
        if comp == "auto": comp = "ios" if self.phone_id else "android"
        cur_session = "default"
        for i, a in enumerate(attempts):
            desired = a.get("session", "default")
            if desired != cur_session:
                log.info("→ restarting session as %s", desired)
                try:
                    await self._send_session(ios=(desired == "ios"))
                    await asyncio.wait_for(self.config_evt.wait(), 8.0)
                except asyncio.TimeoutError:
                    log.warning("⚠ no reply to session restart")
                except Exception as e:
                    log.warning("⚠ session restart failed: %s", type(e).__name__); break
                cur_session = desired
            phone_nonce = os.urandom(16)
            msg = cmd_auth_verify(phone_nonce, a.get("device_id"), bool(a.get("check")))
            log.info("→ auth step 1 [%s/%s %s] device_id=%s", i + 1, len(attempts), a["id"], "sent" if a.get("device_id") else "not sent")
            try:
                await self._send_data(1, msg, encrypted=False)
            except Exception as e:
                log.warning("⚠ link lost before step 1 [%s]: %s", a["id"], type(e).__name__); break
            # 实测 id 变体要等 ~17s 才回（BOND_REPLY 之后紧跟 AUTH_VERIFY），所以每个变体至少等 28s
            # 首次 nonce 实测约 24s 才回（手环端要等用户在屏幕上确认配对），所以给 45s
            wait = 45.0 if i == 0 else (30.0 if a.get("check") else 28.0)
            cmd = await self._wait_cmd(wait, lambda c: c.get("type") == AUTH and c.get("subtype") in (26, 27))
            if cmd is None:
                log.warning("⚠ no reply to auth step 1 [%s] in %.0fs (connected=%s)", a["id"], wait, self.client.is_connected)
                if not self.client.is_connected: break
                continue
            st = cmd.get("subtype"); auth = cmd.get("auth") or {}
            log.info("← auth subtype=%s %s", st, self._auth_desc(auth))
            if st == 26:
                dv_raw = _one(auth, 31)
                if dv_raw is None:
                    err = _one(auth, 3); status = _one(auth, 8)
                    log.warning("← refused [%s]: errorCode=%s (%s) status=%s", a["id"], err, ACCOUNT_ERRORS.get(err, "n/a") if err is not None else "n/a", status)
                    if err == 4 and i + 1 < len(attempts):
                        try:
                            await self._send_data(1, cmd_bind_status(), encrypted=False)
                            bs = await self._wait_cmd(3.0, lambda c: c.get("type") == AUTH and c.get("subtype") == 0)
                            if bs: log.info("← bind status: %s", self._auth_desc(bs.get("auth") or {}))
                        except Exception as e:
                            log.warning("⚠ link lost after NO_BOUND: %s", type(e).__name__); break
                    continue
                dv = pb_parse(dv_raw); watch_nonce = _one(dv, 1); watch_hmac = _one(dv, 2)
                if not watch_nonce or not watch_hmac or len(watch_hmac) != 32:
                    log.warning("deviceVerify malformed"); continue
                self.dec_key, self.enc_key, self.dec_nonce, self.enc_nonce = derive_session_keys(self.auth_key, phone_nonce, watch_nonce)
                confirm = hmac.new(self.dec_key, watch_nonce + phone_nonce, hashlib.sha256).digest()
                if not hmac.compare_digest(confirm, watch_hmac):
                    log.error("✗ watch HMAC mismatch ＝ auth key 不对"); return False
                dev_type = 1 if comp == "ios" else 0
                devinfo = companion_device(dev_type, 18.0 if comp == "ios" else 34.0, "MiBand PC", "CN")
                enc_info = AESCCM(self.enc_key, tag_length=4).encrypt(self.enc_nonce + b"\0\0\0\0" + (0).to_bytes(4, "little"), devinfo, None)
                enc_nonces = hmac.new(self.enc_key, phone_nonce + watch_nonce, hashlib.sha256).digest()
                log.info("→ auth step 2 (companion %s)", comp)
                try:
                    await self._send_data(1, cmd_app_confirm(enc_nonces, enc_info), encrypted=False)
                except Exception as e:
                    log.warning("⚠ link lost before step 2: %s", type(e).__name__); break
                r = await self._wait_cmd(20.0, lambda c: c.get("type") == AUTH and c.get("subtype") == 27)
                if r is None:
                    log.warning("⚠ no reply to auth step 2 within 20s"); continue
                ra = r.get("auth") or {}; err = _one(ra, 3); s4_raw = _one(ra, 33)
                s4 = pb_parse(s4_raw) if s4_raw else {}
                ok = (err is None or err == 0) and (_one(s4, 1) is not False)
                log.info("← auth step 2 %s errorCode=%s step4=%s", "ACCEPTED" if ok else "REFUSED", err, {k: v for k, v in s4.items()})
                if ok:
                    self.encrypted = True; return True
                continue
            if st == 27:
                log.info("← auth accepted (direct)"); self.encrypted = True; return True
            log.info("← other auth subtype %s: raw=%s", st, cmd.get("raw", b"").hex())
        return False

    # -------- data queries
    async def get_info(self) -> dict:
        res = {}
        await self._send_data(1, cmd_system(2), encrypted=True)
        cmd = await self._wait_cmd(15.0, lambda c: c.get("type") == SYS and c.get("subtype") == 2)
        if cmd and cmd.get("system"):
            di = pb_parse(_one(cmd["system"], 3, b""))
            res["device"] = {"model": (_one(di, 4) or b"").decode("utf-8", "replace"), "firmware": (_one(di, 2) or b"").decode("utf-8", "replace"),
                             "serial": (_one(di, 1) or b"").decode("utf-8", "replace")}
            log.info("← device info: %s", res["device"])
        await self._send_data(1, cmd_system(1), encrypted=True)
        cmd = await self._wait_cmd(15.0, lambda c: c.get("type") == SYS and c.get("subtype") == 1)
        if cmd and cmd.get("system"):
            power = pb_parse(_one(cmd["system"], 2, b"")); batt = pb_parse(_one(power, 1, b""))
            res["battery"] = {"level": _one(batt, 1), "state": _one(batt, 2)}
            log.info("← battery: %s", res["battery"])
        return res


async def run_info(addr: str, variant: str = "auto", companion: str = "auto"):
    recs = json.loads((STATE / "band_key.json").read_text(encoding="utf-8")) if (STATE / "band_key.json").exists() else []
    rec = None
    for r in recs:
        if r.get("key") and (not r.get("mac") or r["mac"].upper().replace(":", "") in addr.upper().replace(":", "").replace("-", "")):
            rec = r; break
    if rec is None and recs:
        rec = next((r for r in recs if r.get("key")), None)
    if not rec or not rec.get("key"):
        print("state/band_key.json 里没有可用的 auth key，请先扫码登录小米账号"); return 2
    key = bytes.fromhex(rec["key"])
    log.info("using auth key for %r (%s), phone_id=%s", rec.get("name"), rec.get("model"), "present" if rec.get("phone_id") else "absent")
    client = BleakClient(addr, timeout=25.0)
    # Windows 已配对/保持连接时手环不再广播，Bleak 默认会先扫描而报 DeviceNotFound；
    # 直接告诉 WinRT 后端 BLE 地址，跳过扫描。
    addr_int = int(addr.replace(":", "").replace("-", ""), 16)
    try:
        client._backend._device_info = addr_int
    except Exception:
        pass
    await client.connect()
    try:
        log.info("connected %s (mtu=%s)", addr, getattr(client, "mtu_size", "?"))
        # 显式做系统级 BLE 配对（Gadgetbridge createBond 的 Windows 等价物）。bleak 会自动接受 PC 侧确认，
        # 手环屏幕会弹出配对确认，需要用户在 30 秒内点允许。
        try:
            await asyncio.wait_for(client.pair(), 45.0)
            log.info("OS pair() finished; connected=%s", client.is_connected)
        except Exception as e:
            log.warning("OS pair() failed: %s %s", type(e).__name__, str(e)[:120])
        if not client.is_connected:
            log.info("reconnecting after pair() ...")
            try:
                await client.connect()
                log.info("reconnected=%s mtu=%s", client.is_connected, getattr(client, "mtu_size", "?"))
            except Exception as e:
                log.warning("reconnect failed: %s %s", type(e).__name__, str(e)[:120])
        band = Band(client, key, rec.get("phone_id") or "", companion)
        await band.start()
        try:
            await asyncio.wait_for(band.config_evt.wait(), 10.0)
        except asyncio.TimeoutError:
            log.warning("no session config reply within 10s; continuing anyway")
        ok = await band.authenticate(variant)
        if not ok:
            print("AUTH_FAILED"); return 3
        info = await band.get_info()
        (STATE / "last_info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
        print("RESULT", json.dumps(info, ensure_ascii=False))
        return 0
    finally:
        try: await client.disconnect()
        except Exception: pass

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S", stream=sys.stdout)
    try:
        STATE.mkdir(exist_ok=True)
        fh = logging.FileHandler(STATE / "auth.log", mode="w", encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
        logging.getLogger().addHandler(fh)
    except Exception:
        pass
    cmd = sys.argv[1] if len(sys.argv) > 1 else "info"
    if cmd == "info":
        addr = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_ADDR
        variant = sys.argv[3] if len(sys.argv) > 3 else "auto"
        raise SystemExit(asyncio.run(run_info(addr, variant)))
    print(__doc__)
