"""小米手环健康历史数据：活动文件同步 + 解析（移植自 Gadgetbridge）。

数据流（SPP V2，全部走已鉴权的加密会话）：
  1. 8/1 请求“今日活动文件列表” → 手环回 8/1，health.activityRequestFileIds(field 2) = N × 7 字节 fileId
  2. 8/2 请求“往日列表” → 手环回 8/2，同上
  3. 对每个 fileId：8/3 请求文件（health.activityRequestFileIds=该 7 字节）→ 手环在 channel 5 分片发送
     分片 = u16 total | u16 num(从 1 开始) | data；收齐后校验 CRC32，回 8/5 ACK
  4. 解析：睡眠(0/3, 0/8)、每日汇总(0/0/1)、每日明细(0/0/0)
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import pathlib
import struct
import sys
import time
import zlib
from band import STATE, _fb, _fv, pb_parse, _one

log = logging.getLogger("band.health")
try:
    from zoneinfo import ZoneInfo
    CN = ZoneInfo("Asia/Shanghai")
except Exception:  # Windows 可能缺少 tzdata
    CN = dt.timezone(dt.timedelta(hours=8), "CST")
RAW_DIR = STATE / "activity_raw"
HEALTH_PATH = STATE / "health.json"
HEALTH = 8
SLEEP_SUBTYPES = {0x03, 0x08}
DAILY_SUBTYPE = 0x00


# ──────────────────────────────────────────────── file id / commands
def parse_file_id(b: bytes) -> dict | None:
    if len(b) != 7:
        return None
    ts = struct.unpack_from("<I", b, 0)[0]
    flags = b[6]
    return {"ts": ts, "tz": b[4], "version": b[5], "type": (flags >> 7) & 1,
            "subtype": (flags & 0x7F) >> 2, "detail": flags & 3, "bytes": b.hex()}


def build_file_id(meta: dict) -> bytes:
    return bytes.fromhex(meta["bytes"])


def cmd_activity_today() -> bytes:
    # Health.activitySyncRequestToday(field 5) { unknown1(field 1) = 0 }
    return _fv(1, HEALTH) + _fv(2, 1) + _fb(10, _fb(5, _fv(1, 0)))


def cmd_activity_past() -> bytes:
    return _fv(1, HEALTH) + _fv(2, 2)


def cmd_file_request(file_id: bytes) -> bytes:
    return _fv(1, HEALTH) + _fv(2, 3) + _fb(10, _fb(2, file_id))


def cmd_file_ack(file_id: bytes) -> bytes:
    return _fv(1, HEALTH) + _fv(2, 5) + _fb(10, _fb(3, file_id))


# ──────────────────────────────────────────────── byte cursor
class Cursor:
    def __init__(self, data: bytes | bytearray):
        self.d = bytes(data); self.i = 0

    def take(self, n: int):
        if self.i + n > len(self.d):
            return None
        v = self.d[self.i:self.i + n]; self.i += n
        return v

    def u8(self):
        v = self.take(1); return v[0] if v else None

    def u16(self):
        v = self.take(2); return int.from_bytes(v, "little") if v else None

    def u32(self):
        v = self.take(4); return int.from_bytes(v, "little") if v else None

    def rest(self):
        v = self.d[self.i:]; self.i = len(self.d); return v


def _date(ts: int | None) -> str | None:
    if not ts: return None
    return dt.datetime.fromtimestamp(ts, CN).strftime("%Y-%m-%d")


def _time_str(ts: int | None) -> str | None:
    if not ts: return None
    return dt.datetime.fromtimestamp(ts, CN).strftime("%H:%M")


# ──────────────────────────────────────────────── sleep parsers
_STAGE_FROM_DETAILS = {0: "awake", 1: "light", 2: "deep", 3: "rem", 4: "not_sleep"}


def parse_sleep_stages(version: int, data: bytes) -> dict | None:
    """Activity 0/3 DETAILS v2 —— 简单的睡眠分期汇总 + 阶段变更列表。"""
    if version != 2:
        return None
    c = Cursor(data[:-4]); c.take(7); c.u8()
    c.take(7)
    sleep_duration = c.u16(); bed = c.u32(); wake = c.u32()
    c.take(3)
    deep = c.u16(); light = c.u16(); rem = c.u16(); awake = c.u16()
    c.u8()
    if not bed or not wake or not sleep_duration:
        return None
    stages = []
    while c.i + 5 <= len(c.d):
        t = c.u32(); st = c.u8()
        if t is None or st is None: break
        stages.append([t, st])
    return {"start": bed, "end": wake, "total": sleep_duration, "deep": deep, "light": light,
            "rem": rem, "awake": awake, "quality": None, "stages": stages, "stage_source": "stages-v2", "file_version": version}


def parse_sleep_details(version: int, data: bytes) -> dict | None:
    """Activity 0/8 —— 睡眠详情（v1..v5）。提取 header + 包 type16(汇总) / type17(分期)。"""
    if version not in (1, 2, 3, 4, 5):
        return None
    c = Cursor(data[:-4]); c.take(7); c.u8()
    header = c.take(1 if version <= 4 else 2)
    is_awake = c.u8(); bed = c.u32(); wake = c.u32()
    if not bed or not wake:
        return None
    quality = None
    if version >= 4 and header and (header[0] & (1 << (7 - 3))):
        quality = c.u8()
    into_bed = None
    if version >= 5:
        c.take(9); bed2 = c.u32(); wake2 = c.u32(); into_bed = bed2
    rem = c.rest()
    magic = b"\xfb\xfa\xfc\xff"
    pos = 0; stages = []; summary = None
    while True:
        idx = rem.find(magic, pos)
        if idx < 0: break
        try:
            p = idx + 4
            header_len = rem[p]; p += 1
            ts = int.from_bytes(rem[p:p + 8], "little"); p += 8
            parity = rem[p]; p += 1
            typ = rem[p]; p += 1
            dlen = int.from_bytes(rem[p:p + 2], "big"); p += 2
            if typ in (0x2, 0x3, 0x9, 0xc, 0xd, 0xe, 0xf, 0x12):
                pos = p; continue
            dp = rem[p:p + dlen]; p += dlen; pos = p
            if len(dp) < dlen: break
            if typ == 16 and len(dp) >= 12:
                sleep_index = dp[0] >> 4; wake_count = dp[0] & 0x0F
                summary = {
                    "total": int.from_bytes(dp[1:3], "big"), "awake": int.from_bytes(dp[3:5], "big"),
                    "light": int.from_bytes(dp[5:7], "big"), "rem": int.from_bytes(dp[7:9], "big"),
                    "deep": int.from_bytes(dp[9:11], "big"), "sleep_index": sleep_index, "wake_count": wake_count,
                }
            elif typ == 17:
                cur = ts * 1000
                for i in range(0, dlen - 1, 2):
                    val = (dp[i] << 8) | dp[i + 1]
                    raw_stage = val >> 12; off_min = val & 0x0FFF
                    stages.append([cur // 1000, _STAGE_FROM_DETAILS.get(raw_stage, "unknown")])
                    cur += off_min * 60000
        except Exception:
            break
    entry = {"start": bed, "end": wake, "into_bed": into_bed, "quality": quality, "stages": stages,
             "stage_source": "details", "file_version": version, "is_awake": is_awake == 1}
    if summary:
        entry.update(summary)
    elif stages:
        # 没有 type16 汇总时，用分期时间段累计各阶段时长（分钟）
        totals = {"awake": 0, "light": 0, "deep": 0, "rem": 0}
        for i, (t, st) in enumerate(stages):
            end = stages[i + 1][0] if i + 1 < len(stages) else wake
            if st in totals: totals[st] += max(0, end - t) // 60
        entry.update({"total": totals["light"] + totals["deep"] + totals["rem"], **totals})
    return entry


# ──────────────────────────────────────────────── daily parsers
_SUMMARY_SLOTS = [
    ("steps", 4), ("activeCalories", 2), ("_", 1), ("hrResting", 1), ("hrMax", 1), ("_", 4),
    ("hrMin", 1), ("_", 4), ("hrAvg", 1), ("stressAvg", 1), ("stressMax", 1), ("stressMin", 1),
    ("standingBits", 3), ("calories", 2), ("recoveryHours", 2), ("_", 1), ("spo2Max", 1), ("_", 4),
    ("spo2Min", 1), ("_", 4), ("spo2Avg", 1), ("trainingLoadDay", 2), ("trainingLoadWeek", 2),
    ("trainingLoadLevel", 1), ("vitalityLight", 1), ("vitalityModerate", 1), ("vitalityHigh", 1),
    ("vitalityCurrent", 2), ("_", 1), ("_", 1), ("_", 2), ("_", 2),
]


def parse_daily_summary(version: int, data: bytes) -> dict | None:
    header_size = {2: 2, 3: 3, 4: 3, 5: 4}.get(version)
    if not header_size or len(data) < 8 + header_size:
        return None
    slot_count = 15 if version == 2 else 32 if version == 5 else 21
    c = Cursor(data); c.take(7); c.u8(); header = c.take(header_size)
    out = {"version": version}
    for i in range(slot_count):
        name, size = _SUMMARY_SLOTS[i]
        raw = c.take(size)
        if raw is None: break
        valid = bool(header[i // 8] & (1 << (7 - (i % 8)))) if i // 8 < len(header) else False
        if not valid or name == "_":
            continue
        val = int.from_bytes(raw, "little")
        if name == "standingBits":
            out["standHours"] = bin(val & 0xFFFFFF).count("1")
        else:
            out[name] = val
    return out if len(out) > 1 else None


class _Complex:
    def __init__(self, header: bytes, cur: Cursor):
        self.h = header; self.c = cur; self.g = -1; self.bits = 0; self.val = 0

    def reset(self):
        self.g = -1; self.bits = 0; self.val = 0

    def _nibble(self) -> int:
        b = self.h[self.g // 2]
        return (b >> 4) if self.g % 2 == 0 else (b & 0x0F)

    def next_group(self, nbits: int) -> bool:
        self.g += 1
        if self.g >= len(self.h) * 2:
            raise EOFError("header too small")
        if (self._nibble() & 8) == 0:
            return False
        self.bits = nbits
        if nbits == 8:
            self.val = self.c.u8()
        elif nbits == 16:
            self.val = self.c.u16()
        elif nbits == 32:
            self.val = self.c.u32()
        else:
            raise ValueError(f"unsupported bits {nbits}")
        if self.val is None:
            raise EOFError("buffer underflow")
        return True

    def has(self, idx: int) -> bool:
        return bool(self._nibble() & (1 << (2 - idx)))

    def get(self, idx: int, nbits: int) -> int:
        shift = self.bits - idx - nbits
        return (self.val & (((1 << nbits) - 1) << shift)) >> shift


def parse_daily_details(version: int, data: bytes, ts: int) -> dict | None:
    """Activity 0/0 DETAILS v1..v4 —— 每分钟一条的活动明细（步数/心率/热量/血氧/压力）。"""
    header_size = {1: 4, 2: 4, 3: 5, 4: 6}.get(version)
    if not header_size:
        return None
    c = Cursor(data[:-4]); c.take(7); c.u8(); header = c.take(header_size)
    if header is None:
        return None
    cp = _Complex(header, c)
    samples = []; minute = 0
    while c.i < len(c.d) and minute < 2000:
        cp.reset(); s = {}
        extra = 0
        try:
            if cp.next_group(16):
                if cp.has(1): extra = cp.get(1, 1)
                if cp.has(2): s["steps"] = cp.get(2, 14)
            if cp.next_group(8):
                if cp.has(1): s["activeCalories"] = cp.get(2, 6)
            cp.next_group(8)
            if cp.next_group(16):
                if cp.has(0): s["distanceCm"] = cp.get(0, 16) * 100
            if cp.next_group(8):
                if cp.has(0): s["heartRate"] = cp.get(0, 8)
            if cp.next_group(8):
                if cp.has(0): s["energy"] = cp.get(0, 8)
            cp.next_group(16)
            if version >= 3:
                if cp.next_group(8):
                    if cp.has(0): s["spo2"] = cp.get(0, 8)
                if cp.next_group(8):
                    if cp.has(0):
                        stress = cp.get(0, 8)
                        if stress != 255: s["stress"] = stress
            if extra == 1:
                c.u8()
            if version >= 4:
                cp.next_group(16); cp.next_group(16)
        except (EOFError, ValueError):
            break
        s["t"] = ts + minute * 60
        samples.append(s); minute += 1
    return {"samples": samples}


def _aggregate_hourly(samples: list[dict]) -> dict[str, list[dict]]:
    """把每分钟明细聚合成按本地日期/小时分桶（UI 图表用），原始明细不丢失（raw 已落盘）。"""
    buckets: dict[str, dict[int, dict]] = {}
    acc: dict[tuple[str, int], dict] = {}
    for s in samples:
        t = s.get("t")
        if not t: continue
        local = dt.datetime.fromtimestamp(t, CN)
        date = local.strftime("%Y-%m-%d"); hour = local.hour
        b = buckets.setdefault(date, {}).setdefault(hour, {"h": hour, "steps": 0, "calories": 0, "_hr": [], "_spo2": [], "_stress": []})
        b["steps"] += s.get("steps") or 0
        b["calories"] += s.get("activeCalories") or 0
        hr = s.get("heartRate")
        if hr and 25 <= hr <= 250: b["_hr"].append(hr)
        spo2 = s.get("spo2")
        if spo2 and 70 <= spo2 <= 100: b["_spo2"].append(spo2)
        st = s.get("stress")
        if st is not None: b["_stress"].append(st)
    out = {}
    for date, hours in buckets.items():
        rows = []
        for h in range(24):
            b = hours.get(h)
            if not b:
                rows.append({"h": h, "steps": 0, "calories": 0, "hr": None, "hrMin": None, "hrMax": None, "spo2": None, "stress": None}); continue
            hr = b["_hr"]; rows.append({"h": h, "steps": b["steps"], "calories": b["calories"],
                                         "hr": round(sum(hr) / len(hr)) if hr else None,
                                         "hrMin": min(hr) if hr else None, "hrMax": max(hr) if hr else None,
                                         "spo2": round(sum(b["_spo2"]) / len(b["_spo2"])) if b["_spo2"] else None,
                                         "stress": round(sum(b["_stress"]) / len(b["_stress"])) if b["_stress"] else None})
        out[date] = rows
    return out


# ──────────────────────────────────────────────── store
def load_health() -> dict:
    try:
        if HEALTH_PATH.exists():
            return json.loads(HEALTH_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"sleep": [], "daily": {}, "hourly": {}, "files": []}


def save_health(h: dict):
    HEALTH_PATH.write_text(json.dumps(h, ensure_ascii=False), encoding="utf-8")


def _merge(h: dict, sleep: list[dict], daily: dict, hourly: dict, files: list[dict]) -> dict:
    by_start = {int(e["start"]): e for e in h.get("sleep", []) if e.get("start")}
    for e in sleep:
        if e.get("start"):
            old = by_start.get(int(e["start"]))
            # 同一段睡眠：手环直传的原始文件优先于云端摘要
            if old and old.get("origin") != "cloud" and e.get("origin") == "cloud":
                continue
            by_start[int(e["start"])] = e
    h["sleep"] = sorted(by_start.values(), key=lambda e: e.get("end") or e.get("start") or 0, reverse=True)[:60]
    daily_store = h.setdefault("daily", {})
    for date, rec in daily.items():
        if not isinstance(rec, dict):
            continue
        old = daily_store.get(date)
        if isinstance(old, dict):
            merged = dict(old)
            for k, v in rec.items():
                if v is None:
                    continue
                # 同一天云端数据不要把已有的手环直传更高步数/有效字段覆盖成 0
                if rec.get("origin") == "cloud" and old.get("origin") != "cloud":
                    if k in ("steps", "calories", "activeCalories") and (old.get(k) or 0) > (v or 0):
                        continue
                    if k == "origin":
                        continue
                merged[k] = v
            daily_store[date] = merged
        else:
            daily_store[date] = dict(rec)
    for date, rows in hourly.items():
        old_rows = h.setdefault("hourly", {}).get(date)
        if isinstance(old_rows, list) and len(old_rows) == 24 and len(rows) == 24:
            merged_rows = []
            for old_r, new_r in zip(old_rows, rows):
                m = dict(old_r)
                if (new_r.get("steps") or 0) >= (old_r.get("steps") or 0):
                    m["steps"] = new_r.get("steps") or 0
                if (new_r.get("calories") or 0) >= (old_r.get("calories") or 0):
                    m["calories"] = new_r.get("calories") or 0
                for k in ("hr", "hrMin", "hrMax", "spo2", "stress"):
                    if new_r.get(k) is not None:
                        m[k] = new_r[k]
                merged_rows.append(m)
            h["hourly"][date] = merged_rows
        else:
            h["hourly"][date] = rows
    known = {f.get("bytes") for f in h.get("files", [])}
    for f in files:
        if f.get("bytes") not in known:
            h.setdefault("files", []).append(f)
    h["updatedAt"] = dt.datetime.now(CN).isoformat(timespec="seconds")
    return h


# ──────────────────────────────────────────────── sync
async def _collect_lists(band, log_fn=log.info, wait_past=8.0) -> list[dict]:
    """8/1 + 8/2 取全部活动 fileId。"""
    await band._send_data(1, cmd_activity_today(), encrypted=True)
    log_fn("→ 请求今日活动文件列表 (8/1)")
    lists = {}
    deadline = time.monotonic() + 12.0
    while "today" not in lists and time.monotonic() < deadline:
        cmd = await band._wait_cmd(max(0.1, deadline - time.monotonic()), lambda c: c.get("type") == HEALTH and c.get("subtype") == 1)
        if cmd is None: break
        h = _one(cmd.get("fields", {}), 10); health = pb_parse(h) if h else {}
        lists["today"] = _one(health, 2) or b""
    if "today" in lists:
        await band._send_data(1, cmd_activity_past(), encrypted=True)
        log_fn("→ 请求往日活动文件列表 (8/2)")
        deadline = time.monotonic() + wait_past
        while "past" not in lists and time.monotonic() < deadline:
            cmd = await band._wait_cmd(max(0.1, deadline - time.monotonic()), lambda c: c.get("type") == HEALTH and c.get("subtype") == 2)
            if cmd is None: break
            h = _one(cmd.get("fields", {}), 10); health = pb_parse(h) if h else {}
            lists["past"] = _one(health, 2) or b""
    seen = set(); out = []
    for key in ("today", "past"):
        raw = lists.get(key, b"")
        log_fn(f"← 活动文件列表[{key}]: {len(raw)} 字节 = {len(raw)//7} 个")
        if len(raw) % 7:
            log.warning("fileId 列表长度不是 7 的倍数，忽略余数"); raw = raw[: len(raw) // 7 * 7]
        for i in range(0, len(raw), 7):
            meta = parse_file_id(raw[i:i + 7])
            if not meta or (meta["ts"] == 0 and meta["version"] == 0): continue
            if meta["bytes"] in seen: continue
            seen.add(meta["bytes"]); meta["list"] = key; out.append(meta)
    return out


async def _receive_file(band, timeout: float = 18.0) -> bytes | None:
    """接收一个文件的 channel5 分片并返回 CRC 校验后的原始字节。"""
    buf = bytearray(); total = None; end = time.monotonic() + timeout
    while True:
        left = end - time.monotonic()
        if left <= 0: return None
        try:
            chunk = await asyncio.wait_for(band.activity_q.get(), left)
        except asyncio.TimeoutError:
            return None
        if len(chunk) < 4: continue
        t = int.from_bytes(chunk[0:2], "little"); n = int.from_bytes(chunk[2:4], "little")
        if n == 1:
            buf.clear(); total = t
        buf.extend(chunk[4:])
        if n == t:
            data = bytes(buf)
            if len(data) < 13: log.warning("活动文件太短: %s", len(data)); return data
            crc = zlib.crc32(data[:-4]) & 0xFFFFFFFF; exp = int.from_bytes(data[-4:], "little")
            if crc != exp: log.warning("活动文件 CRC 不匹配 got=%08X exp=%08X", crc, exp); return b""
            return data


async def sync_health(band, days: int = 7, log_fn=log.info, max_files: int = 60, ack_files: bool = False) -> dict:
    """拉取并解析近 days 天的睡眠/每日汇总/明细（默认只读，不向手环发送 ACK，避免删除手环文件导致回连手机后丢失明细）。"""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    metas = await _collect_lists(band, log_fn)
    if not metas:
        log_fn("手环没有返回任何活动文件")
        return {"files": 0, "sleep": 0, "daily": 0}
    for m in sorted(metas, key=lambda x: x["ts"], reverse=True):
        log_fn(f"  · 文件 {_date(m['ts'])} {_time_str(m['ts'])} type={m['type']} subtype=0x{m['subtype']:02X} detail={m['detail']} v{m['version']}")
    cutoff = int(time.time()) - days * 86400
    # 只处理活动类（type=0）：睡眠分期/详情、每日汇总/明细
    cand = []
    for m in metas:
        if m["type"] != 0: continue
        if m["ts"] < cutoff: continue
        if m["subtype"] in SLEEP_SUBTYPES or m["subtype"] == DAILY_SUBTYPE:
            cand.append(m)
        elif m["subtype"] == 0x06:  # 手动测量，暂不解析
            continue
    # 睡眠优先（且新→旧），随后每日汇总(1)在明细(0)之前
    cand.sort(key=lambda m: (0 if m["subtype"] in SLEEP_SUBTYPES else 1, -(m["ts"]), 0 if m["detail"] == 1 else 1))
    cand = cand[:max_files]
    log_fn(f"待同步文件 {len(cand)} 个（{days} 天内；共收到 {len(metas)} 个）")

    sleep_list = []; daily = {}; hourly = {}; done_files = []
    for idx, m in enumerate(cand, 1):
        fid = build_file_id(m)
        while not band.activity_q.empty():
            band.activity_q.get_nowait()
        label = f"type={m['subtype']}/detail={m['detail']}/v{m['version']}"
        local = dt.datetime.fromtimestamp(m["ts"], CN).strftime("%m-%d %H:%M")
        log_fn(f"[{idx}/{len(cand)}] 请求活动文件 {local} {label} (8/3)")
        await band._send_data(1, cmd_file_request(fid), encrypted=True)
        data = await _receive_file(band, timeout=20.0)
        if data is None:
            log.warning("  ✗ 等待活动文件超时 (%s)，跳过", label); continue
        if len(data) < 13:
            log.warning("  ✗ 文件无效 (%s bytes)，跳过", len(data))
            continue
        if not data:
            continue
        # 校验文件头 fileId 一致
        if data[:7] != fid:
            log.warning("  ! 活动文件头与请求的 fileId 不一致 (%s vs %s)", data[:7].hex(), fid.hex())
        name = f"{m['ts']}_{m['subtype']:02X}_{m['detail']:02X}_v{m['version']}.bin"
        (RAW_DIR / name).write_bytes(data)
        m["file"] = name; m["size"] = len(data); done_files.append(m)
        parsed_ok = False
        try:
            if m["subtype"] == 0x03 and m["detail"] == 0:
                e = parse_sleep_stages(m["version"], data)
                if e: e["source"] = "sleep_stages"; e["origin"] = "band"; sleep_list.append(e); parsed_ok = True
            elif m["subtype"] == 0x08:
                e = parse_sleep_details(m["version"], data)
                if e: e["source"] = "sleep_details"; e["origin"] = "band"; sleep_list.append(e); parsed_ok = True
            elif m["subtype"] == DAILY_SUBTYPE and m["detail"] == 1:
                e = parse_daily_summary(m["version"], data)
                if e:
                    date = _date(m["ts"]); e["date"] = date; daily[date] = e; parsed_ok = True
            elif m["subtype"] == DAILY_SUBTYPE and m["detail"] == 0:
                e = parse_daily_details(m["version"], data, m["ts"])
                if e is not None:
                    h = _aggregate_hourly(e["samples"]); hourly.update(h); parsed_ok = True
        except Exception as ex:
            log.warning("  ! 解析失败 %s: %s: %s", label, type(ex).__name__, ex)
        # 默认只读不发 ACK：保留手环内的活动与睡眠文件，确保断开 PC 回连手机后全部步数与明细完整同步到小米运动健康
        if ack_files:
            try:
                await band._send_data(1, cmd_file_ack(fid), encrypted=True)
            except Exception as ex:
                log.warning("  ! ACK 发送失败: %s", type(ex).__name__)
        if parsed_ok:
            if m["subtype"] in SLEEP_SUBTYPES:
                e = sleep_list[-1]
                log_fn(f"  ✓ 解析睡眠: {_time_str(e.get('start'))}–{_time_str(e.get('end'))}，总 {e.get('total')} 分钟（深 {e.get('deep')}/浅 {e.get('light')}/REM {e.get('rem')}/醒 {e.get('awake')}）")
            else:
                log_fn(f"  ✓ 解析活动文件 {label} ({len(data)} B)")
        else:
            log.warning("  ! 未解析出数据 %s（版本可能尚未支持）", label)

    h = load_health()
    h = _merge(h, sleep_list, daily, hourly, done_files)
    save_health(h)
    log_fn(f"同步完成：文件 {len(done_files)} 个，睡眠记录 {len(sleep_list)} 条，每日汇总 {len(daily)} 天")
    return {"files": len(done_files), "sleep": len(sleep_list), "daily": len(daily)}


async def _fetch_own_fitness_pages(client, key: str, start_ts: int, end_ts: int, max_pages: int = 25) -> list[dict]:
    """分页拉取当前登录账号本人的 /app/v1/data/get_fitness_data_by_time 数据。"""
    items: list[dict] = []
    next_key = ""
    for _ in range(max_pages):
        params = {"start_time": start_ts, "end_time": end_ts, "key": key, "limit": 2000}
        if next_key:
            params["next_key"] = next_key
        r = await client._request("POST", "/app/v1/data/get_fitness_data_by_time", params=params)
        if r.get("code") not in (0, None):
            break
        res = r.get("result") or {}
        batch = res.get("data_list") or []
        if not batch:
            break
        items.extend(batch)
        if not res.get("has_more") or not res.get("next_key"):
            break
        next_key = str(res["next_key"])
    return items


async def _sync_own_cloud_health(client, days: int, sleep_days: int, log_fn=log.info) -> tuple[list[dict], dict[str, dict], dict[str, list[dict]], list[dict]]:
    """直接拉取当前登录账号本人的云端健康数据（不走亲友接口，绝不会读到其他亲友的数据）。"""
    now_local = dt.datetime.now(CN)
    today = now_local.date()
    span_days = max(7, min(35, int(days)))
    start_ts = int(dt.datetime.combine(today - dt.timedelta(days=span_days - 1), dt.time.min, CN).timestamp())
    end_ts = int(now_local.timestamp()) + 3600
    sleep_start_ts = int(dt.datetime.combine(today - dt.timedelta(days=max(1, min(14, int(sleep_days)))), dt.time.min, CN).timestamp())
    hr_start_ts = int(dt.datetime.combine(today - dt.timedelta(days=7), dt.time.min, CN).timestamp())
    h24_start_ts = int((now_local.replace(minute=0, second=0, microsecond=0) - dt.timedelta(hours=23)).timestamp())
    weight_start_ts = int(dt.datetime.combine(today - dt.timedelta(days=60), dt.time.min, CN).timestamp())

    # 1) 本人睡眠（近 sleep_days 天）
    sleep_entries: list[dict] = []
    try:
        raw_sleep = await _fetch_own_fitness_pages(client, "sleep", sleep_start_ts, end_ts, max_pages=5)
        for it in raw_sleep:
            try:
                v = json.loads(it.get("value") or "{}")
            except Exception:
                continue
            bed = int(v.get("bedtime") or 0)
            wake = int(v.get("wake_up_time") or it.get("time") or 0)
            dur = int(v.get("duration") or v.get("total_duration") or 0)
            deep = v.get("sleep_deep_duration")
            light = v.get("sleep_light_duration")
            rem = v.get("sleep_rem_duration")
            awake = v.get("sleep_awake_duration")
            if not dur and any(x for x in (deep, light, rem)):
                dur = int(deep or 0) + int(light or 0) + int(rem or 0)
            if dur <= 0:
                continue
            sleep_entries.append({
                "start": bed or (wake - dur * 60),
                "end": wake or (bed + dur * 60),
                "total": dur,
                "deep": int(deep) if deep is not None else None,
                "light": int(light) if light is not None else None,
                "rem": int(rem) if rem is not None else None,
                "awake": int(awake) if awake is not None else None,
                "quality": int(v["sleep_score"]) if v.get("sleep_score") is not None else None,
                "avg_hr": int(v["avg_hr"]) if v.get("avg_hr") is not None else None,
                "max_hr": int(v["max_hr"]) if v.get("max_hr") is not None else None,
                "min_hr": int(v["min_hr"]) if v.get("min_hr") is not None else None,
                "avg_spo2": int(v["avg_spo2"]) if v.get("avg_spo2") is not None else None,
                "origin": "cloud",
                "source": "cloud_own_sleep",
                "stages": [],
            })
    except Exception as e:
        log.warning("云端本人睡眠读取失败：%s: %s", type(e).__name__, str(e)[:120])

    daily_cloud: dict[str, dict] = {}
    h24_samples: list[dict] = []

    # 2) 静息心率（近 30 天）
    try:
        for it in await _fetch_own_fitness_pages(client, "resting_heart_rate", start_ts, end_ts, max_pages=3):
            try:
                v = json.loads(it.get("value") or "{}")
            except Exception:
                continue
            t_sec = int(v.get("date_time") or it.get("time") or 0)
            bpm = v.get("bpm")
            d_str = _date(t_sec)
            if d_str and bpm:
                daily_cloud.setdefault(d_str, {"date": d_str, "origin": "cloud"})["hrResting"] = int(bpm)
    except Exception as e:
        log.warning("云端静息心率读取失败：%s", type(e).__name__)

    # 3) 步数 & 步行距离（近 30 天，同时填充近 24 小时明细）
    try:
        raw_steps = await _fetch_own_fitness_pages(client, "steps", start_ts, end_ts, max_pages=25)
        for it in raw_steps:
            try:
                v = json.loads(it.get("value") or "{}")
            except Exception:
                continue
            t_sec = int(v.get("time") or it.get("time") or 0)
            d_str = _date(t_sec)
            if not d_str:
                continue
            st = int(v.get("steps") or 0)
            dist = int(v.get("distance") or 0)
            cal = int(v.get("calories") or 0)
            row = daily_cloud.setdefault(d_str, {"date": d_str, "origin": "cloud"})
            row["steps"] = int(row.get("steps") or 0) + st
            row["distance"] = int(row.get("distance") or 0) + dist
            row["activeCalories"] = int(row.get("activeCalories") or 0) + cal
            if t_sec >= h24_start_ts:
                h24_samples.append({"t": t_sec, "steps": st, "activeCalories": cal})
    except Exception as e:
        log.warning("云端步数读取失败：%s", type(e).__name__)

    # 4) 日消耗卡路里（近 30 天）
    try:
        raw_cal = await _fetch_own_fitness_pages(client, "calories", start_ts, end_ts, max_pages=30)
        cal_by_day: dict[str, int] = {}
        for it in raw_cal:
            try:
                v = json.loads(it.get("value") or "{}")
            except Exception:
                continue
            t_sec = int(v.get("time") or it.get("time") or 0)
            d_str = _date(t_sec)
            if d_str:
                cal_by_day[d_str] = cal_by_day.get(d_str, 0) + int(v.get("calories") or 0)
        for d_str, cval in cal_by_day.items():
            row = daily_cloud.setdefault(d_str, {"date": d_str, "origin": "cloud"})
            row["calories"] = cval
            if cval > int(row.get("activeCalories") or 0):
                row["activeCalories"] = cval
    except Exception as e:
        log.warning("云端卡路里读取失败：%s", type(e).__name__)

    # 5) 血氧 SpO2（近 30 天，真实本地时间戳）
    try:
        raw_spo2 = await _fetch_own_fitness_pages(client, "spo2", start_ts, end_ts, max_pages=15)
        spo2_by_day: dict[str, list[tuple[int, int]]] = {}
        for it in raw_spo2:
            try:
                v = json.loads(it.get("value") or "{}")
            except Exception:
                continue
            t_sec = int(v.get("time") or it.get("time") or 0)
            val = v.get("spo2")
            d_str = _date(t_sec)
            if d_str and val is not None and 70 <= int(val) <= 100:
                spo2_by_day.setdefault(d_str, []).append((t_sec, int(val)))
        for d_str, pairs in spo2_by_day.items():
            pairs.sort(key=lambda x: x[0])
            vals = [p[1] for p in pairs]
            last_t, last_v = pairs[-1]
            row = daily_cloud.setdefault(d_str, {"date": d_str, "origin": "cloud"})
            row["spo2Avg"] = round(sum(vals) / len(vals))
            row["spo2Min"] = min(vals)
            row["spo2Max"] = max(vals)
            row["spo2Latest"] = last_v
            row["spo2LatestTime"] = _time_str(last_t)
    except Exception as e:
        log.warning("云端血氧读取失败：%s", type(e).__name__)

    # 6) 中高强度运动（近 30 天）
    try:
        raw_int = await _fetch_own_fitness_pages(client, "intensity", start_ts, end_ts, max_pages=10)
        int_by_day: dict[str, int] = {}
        for it in raw_int:
            t_sec = int(it.get("time") or 0)
            d_str = _date(t_sec)
            if d_str:
                int_by_day[d_str] = int_by_day.get(d_str, 0) + 1
        for d_str, mins in int_by_day.items():
            daily_cloud.setdefault(d_str, {"date": d_str, "origin": "cloud"})["intensityMin"] = mins
    except Exception as e:
        log.warning("云端中高强度读取失败：%s", type(e).__name__)

    # 7) 心率（近 7 天日区间/心率区间 + 近 24 小时明细 + 今日近期心率序列）
    today_hr_pairs: list[tuple[int, int]] = []
    today_str = now_local.strftime("%Y-%m-%d")
    try:
        raw_hr = await _fetch_own_fitness_pages(client, "heart_rate", hr_start_ts, end_ts, max_pages=15)
        hr_by_day: dict[str, list[int]] = {}
        for it in raw_hr:
            try:
                v = json.loads(it.get("value") or "{}")
            except Exception:
                continue
            t_sec = int(v.get("time") or it.get("time") or 0)
            bpm = v.get("bpm") or v.get("heart_rate")
            d_str = _date(t_sec)
            if d_str and bpm is not None and 25 <= int(bpm) <= 240:
                b = int(bpm)
                hr_by_day.setdefault(d_str, []).append(b)
                if t_sec >= h24_start_ts:
                    h24_samples.append({"t": t_sec, "heartRate": b})
                if d_str == today_str:
                    today_hr_pairs.append((t_sec, b))
        for d_str, vals in hr_by_day.items():
            row = daily_cloud.setdefault(d_str, {"date": d_str, "origin": "cloud"})
            row["hrAvg"] = round(sum(vals) / len(vals))
            row["hrMin"] = min(vals)
            row["hrMax"] = max(vals)
            zones = {"warmUp": 0, "fatBurn": 0, "aerobic": 0, "anaerobic": 0, "extreme": 0}
            for b in vals:
                if b >= 170:
                    zones["extreme"] += 1
                elif b >= 152:
                    zones["anaerobic"] += 1
                elif b >= 133:
                    zones["aerobic"] += 1
                elif b >= 114:
                    zones["fatBurn"] += 1
                elif b >= 95:
                    zones["warmUp"] += 1
            if any(zones.values()):
                row["hrZones"] = zones
    except Exception as e:
        log.warning("云端心率读取失败：%s", type(e).__name__)
    today_hr_pairs.sort(key=lambda x: x[0])
    today_hr_series = [{"t": _time_str(ts), "v": b, "ts": ts} for ts, b in today_hr_pairs[-60:]]

    # 8) 体重（近 60 天）
    weight_list: list[dict] = []
    try:
        by_day_w: dict[str, dict] = {}
        for it in await _fetch_own_fitness_pages(client, "weight", weight_start_ts, end_ts, max_pages=3):
            try:
                v = json.loads(it.get("value") or "{}")
            except Exception:
                continue
            t_sec = int(v.get("time") or it.get("time") or 0)
            w_val = v.get("weight")
            d_str = _date(t_sec)
            if d_str and w_val is not None:
                bmi = v.get("bmi")
                prev = by_day_w.get(d_str)
                if prev is None or t_sec >= prev["t"]:
                    by_day_w[d_str] = {
                        "t": t_sec,
                        "date": d_str,
                        "weight": round(float(w_val), 2),
                        "bmi": round(float(bmi), 1) if bmi is not None else None,
                    }
        weight_list = [by_day_w[k] for k in sorted(by_day_w.keys())]
    except Exception as e:
        log.warning("云端体重读取失败：%s", type(e).__name__)

    # 9) 训练负荷 & 活力值（近 30 天）
    try:
        for it in await _fetch_own_fitness_pages(client, "training_load", start_ts, end_ts, max_pages=3):
            try:
                v = json.loads(it.get("value") or "{}")
            except Exception:
                continue
            t_sec = int(v.get("date_time") or it.get("time") or 0)
            d_str = _date(t_sec)
            if d_str:
                row = daily_cloud.setdefault(d_str, {"date": d_str, "origin": "cloud"})
                if v.get("current_day_train_load") is not None:
                    row["trainingLoadDay"] = int(v["current_day_train_load"])
                if v.get("wtl_sum") is not None:
                    row["trainingLoadWeek"] = int(v["wtl_sum"])
    except Exception as e:
        log.warning("云端训练负荷读取失败：%s", type(e).__name__)

    try:
        for it in await _fetch_own_fitness_pages(client, "vitality", start_ts, end_ts, max_pages=3):
            try:
                v = json.loads(it.get("value") or "{}")
            except Exception:
                continue
            t_sec = int(v.get("date_time") or it.get("time") or 0)
            d_str = _date(t_sec)
            if d_str and v.get("latest_accumulated_vitality") is not None:
                daily_cloud.setdefault(d_str, {"date": d_str, "origin": "cloud"})["vitalityCurrent"] = int(v["latest_accumulated_vitality"])
    except Exception as e:
        log.warning("云端活力值读取失败：%s", type(e).__name__)

    # 10) 单次运动 / 训练记录（常规自动同步仅拉近 30 天 = 1 次请求，增量合并绝不覆盖往年缓存）
    workouts: list[dict] = []
    try:
        workouts = await _fetch_own_sport_records(client, start_ts=start_ts, end_ts=end_ts, delay_sec=0.0)
    except Exception as e:
        log.warning("云端运动记录读取失败：%s", type(e).__name__)

    hourly_cloud = _aggregate_hourly(h24_samples) if h24_samples else {}
    return sleep_entries, daily_cloud, hourly_cloud, weight_list, today_hr_series, workouts


def _merge_workouts(existing: list[dict], incoming: list[dict]) -> list[dict]:
    """按 id（startTime_key）增量合并运动记录，按时间倒序排列，绝不丢失已缓存的往年数据。"""
    by_id: dict[str, dict] = {}
    for w in existing or []:
        if isinstance(w, dict) and w.get("id"):
            by_id[str(w["id"])] = w
    for w in incoming or []:
        if isinstance(w, dict) and w.get("id"):
            by_id[str(w["id"])] = w
    merged = list(by_id.values())
    merged.sort(key=lambda x: int(x.get("startTime") or 0), reverse=True)
    return merged


async def _fetch_own_sport_records(
    client,
    start_ts: int,
    end_ts: int,
    delay_sec: float = 0.0,
    log_fn=None,
) -> list[dict]:
    """按 90 天分段串行拉取 /app/v1/data/get_sport_records_by_time（limit=50，支持节流防风控）。"""
    import asyncio as _asyncio
    seen: set[tuple[int, str]] = set()
    out: list[dict] = []
    chunk_span = 90 * 86400
    cur_end = int(end_ts)
    req_idx = 0
    while cur_end > start_ts:
        cur_start = max(int(start_ts), cur_end - chunk_span)
        next_key = ""
        for _ in range(8):
            if req_idx > 0 and delay_sec > 0:
                await _asyncio.sleep(delay_sec)
            req_idx += 1
            params: dict = {"start_time": cur_start, "end_time": cur_end, "limit": 50}
            if next_key:
                params["next_key"] = next_key
            try:
                res = await client._request("POST", "/app/v1/data/get_sport_records_by_time", params=params)
            except Exception as e:
                if log_fn:
                    log_fn(f"运动记录分段拉取提前中止（已保留 {len(out)} 条）：{type(e).__name__}", "warn")
                out.sort(key=lambda x: x["startTime"], reverse=True)
                return out
            data = res.get("result") or res.get("data") or {}
            recs = data.get("sport_records") or []
            for rec in recs:
                try:
                    v = json.loads(rec.get("value") or "{}")
                except Exception:
                    v = {}
                st = int(v.get("start_time") or rec.get("time") or 0)
                if st <= 0 or st < start_ts or st > end_ts:
                    continue
                key = str(rec.get("key") or v.get("sport_type") or "sport")
                cat = str(rec.get("category") or key)
                uid_k = (st, key)
                if uid_k in seen:
                    continue
                seen.add(uid_k)
                dur = int(v.get("duration") or 0)
                et = int(v.get("end_time") or (st + dur))
                d_str = _date(st)
                if not d_str:
                    continue
                zones = {
                    "warmUp": int(v.get("hrm_warm_up_duration") or 0),
                    "fatBurn": int(v.get("hrm_fat_burning_duration") or 0),
                    "aerobic": int(v.get("hrm_aerobic_duration") or 0),
                    "anaerobic": int(v.get("hrm_anaerobic_duration") or 0),
                    "extreme": int(v.get("hrm_extreme_duration") or 0),
                }
                item: dict = {
                    "id": f"{st}_{key}",
                    "key": key,
                    "category": cat,
                    "startTime": st,
                    "endTime": et,
                    "date": d_str,
                    "month": d_str[:7],
                    "startStr": _time_str(st),
                    "endStr": _time_str(et),
                    "duration": dur,
                    "calories": int(v.get("calories") or 0),
                    "totalCalories": int(v.get("total_cal") or v.get("calories") or 0),
                    "distance": int(v.get("distance") or 0),
                    "steps": int(v.get("steps") or 0),
                    "avgHr": int(v.get("avg_hrm") or 0) or None,
                    "maxHr": int(v.get("max_hrm") or 0) or None,
                    "minHr": int(v.get("min_hrm") or 0) or None,
                    "avgPace": int(v.get("avg_pace") or 0) or None,
                    "avgSpeed": round(float(v["avg_speed"]), 2) if v.get("avg_speed") else None,
                    "avgCadence": int(v.get("avg_cadence") or 0) or None,
                    "avgStride": int(v.get("avg_stride") or 0) or None,
                    "riseHeight": int(v.get("rise_height") or 0) or None,
                    "skipCount": int(v.get("skip_count") or 0) or None,
                    "avgSkipFreq": int(v.get("avg_skip_freq") or 0) or None,
                    "bestSkipFreq": int(v.get("best_skip_freq") or 0) or None,
                    "stumbleTimes": int(v.get("stumble_times") or 0) if v.get("stumble_times") is not None else None,
                    "trainLoad": int(v.get("train_load") or 0) or None,
                    "trainLoadLevel": int(v.get("train_load_level") or 0) or None,
                    "trainEffect": round(float(v["train_effect"]), 1) if v.get("train_effect") else None,
                    "recoverTime": int(v.get("recover_time") or 0) or None,
                    "vitality": int(v.get("vitality") or 0) or None,
                }
                if any(zones.values()):
                    item["hrZones"] = zones
                out.append(item)
            if not data.get("has_more") or not data.get("next_key"):
                break
            next_key = str(data.get("next_key") or "")
        cur_end = cur_start
    out.sort(key=lambda x: x["startTime"], reverse=True)
    return out


async def sync_cloud_workouts(scope: str = "month", log_fn=log.info) -> dict:
    """按范围增量同步云端运动记录：
    - month: 仅同步本月（1 次请求，极速无风控）
    - year:  同步当年度 1 月至今（按 90 天分段，间隔 0.35s）
    - past:  同步 2020-01-01 至去年底（按 90 天分段，间隔 0.6s 温和防风控）
    """
    root = STATE.parent.parent
    src = root / "mi-fitness" / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    from mi_fitness import MiHealthClient

    token_path = (STATE.parent / "token.json") if (STATE.parent / "token.json").exists() else (root / "token.json")
    client = MiHealthClient.from_token(token_path)

    now_local = dt.datetime.now(CN)
    now_ts = int(now_local.timestamp()) + 3600
    year_start = int(dt.datetime(now_local.year, 1, 1, tzinfo=CN).timestamp())
    month_start = int(dt.datetime(now_local.year, now_local.month, 1, tzinfo=CN).timestamp())
    past_start = int(dt.datetime(2020, 1, 1, tzinfo=CN).timestamp())

    if scope == "year":
        s_ts, e_ts, delay, label = year_start, now_ts, 0.35, f"{now_local.year}年全年"
    elif scope == "past":
        s_ts, e_ts, delay, label = past_start, year_start - 1, 0.60, f"往年（2020–{now_local.year - 1}年）"
    else:
        scope = "month"
        s_ts, e_ts, delay, label = month_start, now_ts, 0.0, f"{now_local.year}年{now_local.month}月"

    incoming = await _fetch_own_sport_records(client, start_ts=s_ts, end_ts=e_ts, delay_sec=delay, log_fn=log_fn)
    h = load_health()
    merged = _merge_workouts(h.get("workouts") or [], incoming)
    h["workouts"] = merged
    h["updatedAt"] = int(time.time())
    save_health(h)
    log_fn(f"运动记录同步完成（{label}）：本次拉取 {len(incoming)} 条，本地累计 {len(merged)} 条")
    return {"scope": scope, "label": label, "fetched": len(incoming), "total": len(merged)}


async def sync_cloud_relatives(days: int = 7, log_fn=log.info) -> dict:
    """同步小米账号下全部亲友的当日状态与近 7 天趋势（步数/热量/距离/中高强度/心率/血氧/睡眠/目标）。"""
    root = STATE.parent.parent
    src = root / "mi-fitness" / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    from mi_fitness import MiHealthClient

    token_path = (STATE.parent / "token.json") if (STATE.parent / "token.json").exists() else (root / "token.json")
    client = MiHealthClient.from_token(token_path)
    rels = await client.get_relatives()
    if not rels:
        log_fn("当前小米账号下暂无亲友记录", "warn")
        return {"count": 0}

    now_local = dt.datetime.now(CN)
    today = now_local.date()
    today_str = today.strftime("%Y-%m-%d")
    span_days = max(7, min(14, int(days)))
    start_day = today - dt.timedelta(days=span_days - 1)
    start_ts = int(dt.datetime.combine(start_day, dt.time.min, CN).timestamp())
    end_ts = int(dt.datetime.combine(today + dt.timedelta(days=1), dt.time.min, CN).timestamp()) - 1

    out_list: list[dict] = []
    for rel in rels:
        d_rel = rel.model_dump() if hasattr(rel, "model_dump") else {}
        uid = int(d_rel.get("relative_uid") or getattr(rel, "relative_uid", 0) or 0)
        if not uid:
            continue
        note = str(d_rel.get("relative_note") or getattr(rel, "relative_note", "") or "").strip()
        name = note or f"亲友 {str(uid)[-4:]}"

        # 1) 每日目标
        step_goal = 8000
        try:
            g = await client.get_goal(uid)
            if g and getattr(g, "items", None):
                for gi in g.items:
                    if int(getattr(gi, "field", 0) or 0) == 1 and getattr(gi, "target_value", 0):
                        step_goal = int(gi.target_value)
                        break
        except Exception:
            pass

        # 2) 近 7 天聚合指标
        daily: dict[str, dict] = {}
        for metric in ("steps", "calories", "spo2", "heart_rate", "intensity"):
            try:
                agg = await client.get_aggregated_data(uid, metric, start_ts, end_ts, limit=span_days + 5)
            except Exception:
                continue
            for it in getattr(agg, "data_items", None) or []:
                raw = getattr(it, "value", None)
                if not raw:
                    continue
                try:
                    v = json.loads(raw) if isinstance(raw, str) else raw
                except Exception:
                    continue
                ts = int(getattr(it, "time", 0) or v.get("time") or 0)
                if not ts:
                    continue
                d_str = _date(ts)
                row = daily.setdefault(d_str, {"date": d_str, "origin": "cloud"})
                if metric == "steps":
                    if v.get("steps") is not None:
                        row["steps"] = int(v["steps"])
                    if v.get("distance") is not None:
                        row["distance"] = int(v["distance"])
                        row["distanceKm"] = round(int(v["distance"]) / 1000.0, 2)
                    if v.get("calories") is not None and row.get("activeCalories") is None:
                        row["activeCalories"] = int(v["calories"])
                elif metric == "calories":
                    if v.get("calories") is not None:
                        row["activeCalories"] = int(v["calories"])
                elif metric == "intensity":
                    if v.get("duration") is not None:
                        row["intensityMin"] = int(v["duration"])
                    elif v.get("intensity") is not None:
                        row["intensityMin"] = int(v["intensity"])
                elif metric == "spo2":
                    if v.get("avg_spo2") is not None:
                        row["spo2Avg"] = int(v["avg_spo2"])
                    if v.get("min_spo2") is not None:
                        row["spo2Min"] = int(v["min_spo2"])
                    if v.get("max_spo2") is not None:
                        row["spo2Max"] = int(v["max_spo2"])
                    ls = v.get("latest_spo2")
                    if isinstance(ls, dict) and ls.get("spo2") is not None:
                        row["spo2Latest"] = int(ls["spo2"])
                        if ls.get("time"):
                            row["spo2LatestTime"] = dt.datetime.fromtimestamp(int(ls["time"]), dt.timezone.utc).strftime("%H:%M")
                elif metric == "heart_rate":
                    if v.get("avg_hr") is not None:
                        row["hrAvg"] = int(v["avg_hr"])
                    if v.get("min_hr") is not None:
                        row["hrMin"] = int(v["min_hr"])
                    if v.get("max_hr") is not None:
                        row["hrMax"] = int(v["max_hr"])
                    if v.get("resting_hr") is not None:
                        row["hrResting"] = int(v["resting_hr"])
                    lhr = v.get("latest_hr")
                    if isinstance(lhr, dict) and lhr.get("bpm") is not None:
                        row["hrLatest"] = int(lhr["bpm"])
                        if lhr.get("time"):
                            row["hrLatestTime"] = dt.datetime.fromtimestamp(int(lhr["time"]), dt.timezone.utc).strftime("%H:%M")

        # 3) 最新实时心率兜底
        latest_hr = (daily.get(today_str) or {}).get("hrLatest")
        latest_hr_time = (daily.get(today_str) or {}).get("hrLatestTime") or ""
        try:
            hr_obj = await client.get_heart_rate(uid)
            if hr_obj and getattr(hr_obj, "bpm", None):
                latest_hr = int(hr_obj.bpm)
                ht = getattr(hr_obj, "time", None)
                if ht:
                    latest_hr_time = _time_str(int(ht))
        except Exception:
            pass

        # 4) 近 7 晚睡眠
        sleep_list: list[dict] = []
        for i in range(7):
            day = today - dt.timedelta(days=i)
            try:
                items = await client.get_sleep(uid, day)
            except Exception:
                continue
            for it in items:
                segs = getattr(it, "segment_details", None) or []
                starts = [int(s.bedtime) for s in segs if getattr(s, "bedtime", None)]
                ends = [int(s.wake_up_time) for s in segs if getattr(s, "wake_up_time", None)]
                start = min(starts) if starts else int(getattr(it, "time", 0) or 0)
                end = max(ends) if ends else None
                if not end and segs:
                    end = start + int(getattr(segs[0], "duration", 0) or 0) * 60
                tot = int(getattr(it, "total_duration", None) or 0)
                deep = int(getattr(it, "sleep_deep_duration", None) or 0)
                light = int(getattr(it, "sleep_light_duration", None) or 0)
                rem = int(getattr(it, "sleep_rem_duration", None) or 0)
                awake = int(getattr(it, "sleep_awake_duration", None) or 0)
                if tot or (deep + light + rem) > 0:
                    sleep_list.append({
                        "start": start, "end": end,
                        "dateStr": _date(end or start),
                        "startStr": _time_str(start),
                        "endStr": _time_str(end),
                        "total": tot or (deep + light + rem),
                        "deep": deep, "light": light, "rem": rem, "awake": awake,
                        "quality": getattr(it, "sleep_score", None),
                        "avg_hr": getattr(it, "avg_hr", None),
                        "avg_spo2": getattr(it, "avg_spo2", None),
                        "origin": "cloud",
                    })
        sleep_list.sort(key=lambda e: int(e.get("end") or e.get("start") or 0), reverse=True)
        # 按日期去重保留主睡眠
        dedup_slp: list[dict] = []
        seen_d: set[str] = set()
        for e in sleep_list:
            ds = e.get("dateStr") or ""
            if ds and ds not in seen_d:
                seen_d.add(ds)
                dedup_slp.append(e)

        out_list.append({
            "id": f"r_{str(uid)[-6:]}",
            "name": name,
            "stepGoal": step_goal,
            "todayKey": today_str,
            "today": daily.get(today_str) or {},
            "latestHr": latest_hr,
            "latestHrTime": latest_hr_time,
            "sleep": dedup_slp[0] if dedup_slp else None,
            "sleepHistory": dedup_slp[:7],
            "daily": daily,
            "updatedAt": int(time.time()),
        })

    h = load_health()
    h["relatives"] = out_list
    save_health(h)
    log_fn(f"亲友健康同步完成：共 {len(out_list)} 位亲友（当日 + 近 7 天趋势）")
    return {"count": len(out_list), "names": [x["name"] for x in out_list]}


async def sync_cloud_today() -> dict:
    """轻量云端今日刷新（仅拉今日 5 项并发，耗时约 0.3~0.7 秒）：
    用于手环未连 PC（连接在手机）时每分钟保持心率、血氧、步数、卡路里、中高强度实时更新。
    """
    import asyncio as _asyncio
    root = STATE.parent.parent
    src = root / "mi-fitness" / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    from mi_fitness import MiHealthClient

    token_path = (STATE.parent / "token.json") if (STATE.parent / "token.json").exists() else (root / "token.json")
    client = MiHealthClient.from_token(token_path)

    now_local = dt.datetime.now(CN)
    today_str = now_local.strftime("%Y-%m-%d")
    today0 = int(now_local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    end_ts = int(now_local.timestamp()) + 3600

    raw_hr, raw_spo2, raw_steps, raw_cal, raw_int = await _asyncio.gather(
        _fetch_own_fitness_pages(client, "heart_rate", today0, end_ts, max_pages=2),
        _fetch_own_fitness_pages(client, "spo2", today0, end_ts, max_pages=2),
        _fetch_own_fitness_pages(client, "steps", today0, end_ts, max_pages=2),
        _fetch_own_fitness_pages(client, "calories", today0, end_ts, max_pages=2),
        _fetch_own_fitness_pages(client, "intensity", today0, end_ts, max_pages=2),
    )

    row: dict = {"date": today_str, "origin": "cloud"}
    h24_samples: list[dict] = []

    # 步数 / 距离 / 步数自带热量
    tot_steps = 0
    tot_dist = 0
    tot_step_cal = 0
    for it in raw_steps:
        try:
            v = json.loads(it.get("value") or "{}")
        except Exception:
            continue
        t_sec = int(v.get("time") or it.get("time") or 0)
        if _date(t_sec) != today_str:
            continue
        st = int(v.get("steps") or 0)
        dist = int(v.get("distance") or 0)
        cal = int(v.get("calories") or 0)
        tot_steps += st
        tot_dist += dist
        tot_step_cal += cal
        if st > 0 or cal > 0:
            h24_samples.append({"t": t_sec, "steps": st, "calories": cal})
    if tot_steps > 0:
        row["steps"] = tot_steps
    if tot_dist > 0:
        row["distance"] = tot_dist
        row["distanceKm"] = round(tot_dist / 1000.0, 2)

    # 活动热量
    tot_cal = 0
    for it in raw_cal:
        try:
            v = json.loads(it.get("value") or "{}")
        except Exception:
            continue
        t_sec = int(v.get("time") or it.get("time") or 0)
        if _date(t_sec) != today_str:
            continue
        tot_cal += int(v.get("calories") or 0)
    if tot_cal > 0:
        row["activeCalories"] = tot_cal
    elif tot_step_cal > 0:
        row["activeCalories"] = tot_step_cal

    # 血氧
    spo2_pairs: list[tuple[int, int]] = []
    for it in raw_spo2:
        try:
            v = json.loads(it.get("value") or "{}")
        except Exception:
            continue
        t_sec = int(v.get("time") or it.get("time") or 0)
        val = v.get("spo2")
        if _date(t_sec) == today_str and val is not None and 70 <= int(val) <= 100:
            spo2_pairs.append((t_sec, int(val)))
    if spo2_pairs:
        spo2_pairs.sort(key=lambda x: x[0])
        vals = [p[1] for p in spo2_pairs]
        row["spo2Avg"] = round(sum(vals) / len(vals))
        row["spo2Min"] = min(vals)
        row["spo2Max"] = max(vals)
        row["spo2Latest"] = spo2_pairs[-1][1]
        row["spo2LatestTime"] = _time_str(spo2_pairs[-1][0])

    # 中高强度
    int_mins = sum(1 for it in raw_int if _date(int(it.get("time") or 0)) == today_str)
    if int_mins > 0:
        row["intensityMin"] = int_mins

    # 心率
    hr_pairs: list[tuple[int, int]] = []
    for it in raw_hr:
        try:
            v = json.loads(it.get("value") or "{}")
        except Exception:
            continue
        t_sec = int(v.get("time") or it.get("time") or 0)
        bpm = v.get("bpm") or v.get("heart_rate")
        if _date(t_sec) == today_str and bpm is not None and 25 <= int(bpm) <= 240:
            b = int(bpm)
            hr_pairs.append((t_sec, b))
            h24_samples.append({"t": t_sec, "heartRate": b})
    hr_pairs.sort(key=lambda x: x[0])
    if hr_pairs:
        vals = [p[1] for p in hr_pairs]
        row["hrAvg"] = round(sum(vals) / len(vals))
        row["hrMin"] = min(vals)
        row["hrMax"] = max(vals)
    today_hr_series = [{"t": _time_str(ts), "v": b, "ts": ts} for ts, b in hr_pairs[-60:]]

    if len(row) <= 2 and not today_hr_series:
        return {"ok": False, "empty": True}

    h = load_health()
    hourly_cloud = _aggregate_hourly(h24_samples) if h24_samples else {}
    h = _merge(h, [], {today_str: row}, hourly_cloud, [])
    if today_hr_series:
        h["cloudHrSeries"] = today_hr_series
    save_health(h)
    return {
        "ok": True,
        "steps": row.get("steps"),
        "activeCalories": row.get("activeCalories"),
        "spo2Latest": row.get("spo2Latest"),
        "spo2LatestTime": row.get("spo2LatestTime"),
        "hrLatest": today_hr_series[-1]["v"] if today_hr_series else None,
        "hrLatestTime": today_hr_series[-1]["t"] if today_hr_series else None,
    }


async def sync_cloud_health(days: int = 30, sleep_days: int = 7, log_fn=log.info) -> dict:
    """从小米云端同步历史健康数据：
    - 优先直接拉取当前登录账号本人的数据（/app/v1/data/get_fitness_data_by_time），绝不误读亲友数据；
    - 仅当当前账号本身无数据时（如使用亲友观察账号），才回退读取亲友接口。
    """
    root = STATE.parent.parent
    src = root / "mi-fitness" / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    result = {"sleep": 0, "daily": 0}
    try:
        from mi_fitness import MiHealthClient
    except Exception as e:
        log.warning("云端健康同步：无法导入 mi_fitness：%s", e)
        return result
    import re as _re
    try:
        token_path = (STATE.parent / "token.json") if (STATE.parent / "token.json").exists() else (root / "token.json")
        client = MiHealthClient.from_token(token_path)
    except Exception as e:
        log.warning("云端健康同步：登录态不可用：%s: %s", type(e).__name__, str(e)[:120])
        return result

    # 优先：直接读取当前登录账号本人的数据
    own_sleep, own_daily, own_hourly, own_weight, own_hr_series, own_workouts = await _sync_own_cloud_health(client, days=days, sleep_days=sleep_days, log_fn=log_fn)
    if own_sleep or own_daily or own_workouts:
        h = load_health()
        # 清理旧云端睡眠与纯云端每日记录（避免切换账号后残留其他亲友的历史数据）
        h["sleep"] = [e for e in h.get("sleep", []) if e.get("origin") != "cloud"]
        h["daily"] = {d: r for d, r in (h.get("daily") or {}).items() if isinstance(r, dict) and r.get("origin") != "cloud"}
        if own_weight:
            h["weight"] = own_weight
        if own_hr_series:
            h["cloudHrSeries"] = own_hr_series
        if own_workouts:
            h["workouts"] = _merge_workouts(h.get("workouts") or [], own_workouts)
        h = _merge(h, own_sleep, own_daily, own_hourly, [])
        save_health(h)
        result["sleep"] = len(own_sleep)
        result["daily"] = len(own_daily)
        result["weight"] = len(own_weight)
        result["workouts"] = len(own_workouts)
        log_fn(
            f"云端本人数据同步完成：每日健康 {len(own_daily)} 天，睡眠 {len(own_sleep)} 晚，运动记录 {len(own_workouts)} 条"
        )
        return result

    # 回退：当前登录账号本身没有数据（如使用亲友观察账号 token），走亲友列表读取
    try:
        relatives = await client.get_relatives()
    except Exception as e:
        log.warning("云端健康同步：亲友列表不可用：%s: %s", type(e).__name__, str(e)[:120])
        return result
    uids = []
    for m in relatives:
        mm = _re.search(r"UID:\s*(\d+)", str(m))
        if mm:
            uids.append(int(mm.group(1)))
    try:
        owner = json.loads((STATE / "owner_token.json").read_text(encoding="utf-8"))
        owner_uid = int(owner.get("user_id") or 0)
        if owner_uid and owner_uid in uids:
            uids = [owner_uid]
    except Exception:
        pass
    if not uids:
        log.warning("云端健康同步：账号下没有可读取的数据")
        return result

    today = dt.datetime.now(CN).date()
    span_days = max(7, min(60, int(days)))
    start_day = today - dt.timedelta(days=span_days - 1)
    start_ts = int(dt.datetime.combine(start_day, dt.time.min, CN).timestamp())
    end_ts = int(dt.datetime.combine(today + dt.timedelta(days=1), dt.time.min, CN).timestamp()) - 1

    # 1) 睡眠（近 sleep_days 天）
    entries: list[dict] = []
    selected_uid = uids[0]
    groups: list[tuple[int, list[dict]]] = []
    for uid in uids:
        group: list[dict] = []
        for i in range(max(1, min(14, int(sleep_days)))):
            day = today - dt.timedelta(days=i)
            try:
                items = await client.get_sleep(uid, day)
            except Exception as e:
                log.warning("云端睡眠 %s 读取失败：%s: %s", day, type(e).__name__, str(e)[:100])
                continue
            for it in items:
                segs = getattr(it, "segment_details", None) or []
                starts = [int(s.bedtime) for s in segs if getattr(s, "bedtime", None)]
                ends = [int(s.wake_up_time) for s in segs if getattr(s, "wake_up_time", None)]
                start = min(starts) if starts else int(getattr(it, "time", 0) or 0)
                end = max(ends) if ends else None
                if not end and segs:
                    end = start + int(getattr(segs[0], "duration", 0) or 0) * 60
                e = {
                    "start": start, "end": end, "total": getattr(it, "total_duration", None) or 0,
                    "deep": getattr(it, "sleep_deep_duration", None), "light": getattr(it, "sleep_light_duration", None),
                    "rem": getattr(it, "sleep_rem_duration", None), "awake": getattr(it, "sleep_awake_duration", None),
                    "quality": getattr(it, "sleep_score", None), "avg_hr": getattr(it, "avg_hr", None),
                    "max_hr": getattr(it, "max_hr", None), "min_hr": getattr(it, "min_hr", None),
                    "avg_spo2": getattr(it, "avg_spo2", None), "origin": "cloud", "source": "cloud_sleep",
                    "stages": [],
                }
                if e["total"] or (e["deep"] or 0) + (e["light"] or 0) + (e["rem"] or 0) > 0:
                    group.append(e)
        if group:
            groups.append((uid, group))
    if groups:
        selected_uid, entries = max(groups, key=lambda g: (max(e.get("end") or 0 for e in g[1]), len(g[1])))

    # 2) 近 span_days 天聚合数据：步数 / 日消耗卡路里 / 血氧 / 心率 / 中高强度
    daily_cloud: dict[str, dict] = {}
    for metric in ("steps", "calories", "spo2", "heart_rate", "intensity"):
        try:
            agg = await client.get_aggregated_data(selected_uid, metric, start_ts, end_ts, limit=span_days + 5)
        except Exception as e:
            log.warning("云端 %s 读取失败：%s: %s", metric, type(e).__name__, str(e)[:120])
            continue
        for it in getattr(agg, "data_items", None) or []:
            raw = getattr(it, "value", None)
            if not raw:
                continue
            try:
                v = json.loads(raw) if isinstance(raw, str) else raw
            except Exception:
                continue
            if not isinstance(v, dict):
                continue
            d_str = _date(int(getattr(it, "time", 0) or 0))
            if not d_str:
                continue
            row = daily_cloud.setdefault(d_str, {"date": d_str, "origin": "cloud"})
            if metric == "steps":
                if v.get("steps") is not None:
                    row["steps"] = int(v["steps"])
                if v.get("distance") is not None:
                    row["distance"] = int(v["distance"])
                if v.get("calories") is not None and row.get("activeCalories") is None:
                    row["activeCalories"] = int(v["calories"])
            elif metric == "calories":
                if v.get("calories") is not None:
                    row["calories"] = int(v["calories"])
                    row["activeCalories"] = int(v["calories"])
            elif metric == "spo2":
                if v.get("avg_spo2") is not None:
                    row["spo2Avg"] = int(v["avg_spo2"])
                if v.get("min_spo2") is not None:
                    row["spo2Min"] = int(v["min_spo2"])
                if v.get("max_spo2") is not None:
                    row["spo2Max"] = int(v["max_spo2"])
                latest = v.get("latest_spo2")
                if isinstance(latest, dict) and latest.get("spo2") is not None:
                    row["spo2Latest"] = int(latest["spo2"])
                    if latest.get("time"):
                        # 小米云端 latest_spo2.time 是把本地墙钟时间按 UTC 打包的时间戳，按 UTC 解析才得到真实本地 HH:MM
                        row["spo2LatestTime"] = dt.datetime.fromtimestamp(int(latest["time"]), dt.timezone.utc).strftime("%H:%M")
            elif metric == "heart_rate":
                if v.get("avg_rhr") is not None:
                    row["hrResting"] = int(v["avg_rhr"])
                if v.get("avg_hr") is not None:
                    row["hrAvg"] = int(v["avg_hr"])
                if v.get("min_hr") is not None:
                    row["hrMin"] = int(v["min_hr"])
                if v.get("max_hr") is not None:
                    row["hrMax"] = int(v["max_hr"])
                zones = {
                    "warmUp": int(v.get("warm_up_hr_zone_duration") or 0),
                    "fatBurn": int(v.get("fat_burning_hr_zone_duration") or 0),
                    "aerobic": int(v.get("aerobic_hr_zone_duration") or 0),
                    "anaerobic": int(v.get("anaerobic_hr_zone_duration") or 0),
                    "extreme": int(v.get("extreme_hr_zone_duration") or 0),
                }
                if any(zones.values()):
                    row["hrZones"] = zones
            elif metric == "intensity":
                if v.get("duration") is not None:
                    row["intensityMin"] = int(v["duration"])

    # 3) 近 24 小时明细（步数 + 心率）—— 跨昨日与今日，补齐手环已被手机取走的分时数据
    hourly_cloud: dict[str, list[dict]] = {}
    now_local = dt.datetime.now(CN)
    h24_start_ts = int((now_local.replace(minute=0, second=0, microsecond=0) - dt.timedelta(hours=23)).timestamp())
    h24_end_ts = int(now_local.timestamp())
    today_samples: list[dict] = []
    for raw_key in ("steps", "heart_rate"):
        try:
            raw_res = await client.get_fitness_data(selected_uid, raw_key, h24_start_ts, h24_end_ts)
            raw_items = getattr(raw_res, "data_items", None) or (raw_res if isinstance(raw_res, list) else [])
        except Exception as e:
            log.warning("云端近24小时明细 %s 读取失败：%s: %s", raw_key, type(e).__name__, str(e)[:120])
            continue
        for it in raw_items:
            val_raw = getattr(it, "value", None)
            if not val_raw:
                continue
            try:
                v = json.loads(val_raw) if isinstance(val_raw, str) else val_raw
            except Exception:
                continue
            if not isinstance(v, dict):
                continue
            t_sec = int(v.get("time") or getattr(it, "time", 0) or 0)
            if not t_sec:
                continue
            if raw_key == "steps":
                today_samples.append({
                    "t": t_sec,
                    "steps": int(v.get("steps") or 0),
                    "activeCalories": int(v.get("calories") or 0),
                })
            elif raw_key == "heart_rate":
                bpm = v.get("bpm") or v.get("heart_rate")
                if bpm is not None:
                    today_samples.append({"t": t_sec, "heartRate": int(bpm)})
    if today_samples:
        hourly_cloud = _aggregate_hourly(today_samples)

    # 4) 体重历史（近 60 天，无记录则跳过）
    weight_list: list[dict] = []
    try:
        wh = await client.get_weight_history(selected_uid, today, days=60)
        by_day_w: dict[str, dict] = {}
        for item in wh or []:
            t_sec = int(getattr(item, "time", 0) or 0)
            w_val = getattr(item, "weight", None)
            if not t_sec or w_val is None:
                continue
            d_str = _date(t_sec)
            if not d_str:
                continue
            bmi = getattr(item, "bmi", None)
            prev = by_day_w.get(d_str)
            if prev is None or t_sec >= prev["t"]:
                by_day_w[d_str] = {
                    "t": t_sec,
                    "date": d_str,
                    "weight": round(float(w_val), 2),
                    "bmi": round(float(bmi), 1) if bmi is not None else None,
                }
        weight_list = [by_day_w[k] for k in sorted(by_day_w.keys())]
    except Exception as e:
        log.warning("云端体重历史读取失败：%s: %s", type(e).__name__, str(e)[:120])

    if entries or daily_cloud or hourly_cloud or weight_list:
        h = load_health()
        if entries:
            h["sleep"] = [e for e in h.get("sleep", []) if e.get("origin") != "cloud"]
        if weight_list:
            h["weight"] = weight_list
        h = _merge(h, entries, daily_cloud, hourly_cloud, [])
        save_health(h)
        result["sleep"] = len(entries)
        result["daily"] = len(daily_cloud)
        result["hourly_samples"] = len(today_samples)
        result["weight"] = len(weight_list)
        log_fn(
            f"云端同步完成：每日健康 {len(daily_cloud)} 天（步数/卡路里/血氧/心率/运动强度），"
            f"睡眠 {len(entries)} 晚，体重 {len(weight_list)} 条，近24h分时 {len(today_samples)} 条"
        )
    else:
        log_fn(f"云端同步：最近 {span_days} 天没有云端记录")
    return result


async def sync_cloud_sleep(days: int = 7, log_fn=log.info) -> list[dict]:
    """兼容旧接口：内部调用 sync_cloud_health 拉取完整云端历史数据。"""
    await sync_cloud_health(days=max(30, int(days)), sleep_days=min(7, int(days)), log_fn=log_fn)
    return [e for e in load_health().get("sleep", []) if e.get("origin") == "cloud"]


def summary_for_ui() -> dict:
    """供 UI 使用的健康摘要：最近睡眠 + 最近每日数据 + 小时趋势。"""
    h = load_health()
    sleep = sorted(h.get("sleep", []), key=lambda e: e.get("end") or 0, reverse=True)
    latest_sleep = None
    for e in sleep:
        if e.get("total") or e.get("stages"):
            latest_sleep = dict(e)
            break
    if latest_sleep is None and sleep:
        latest_sleep = dict(sleep[0])
    if latest_sleep:
        # 限制送给前端的阶段点数量，并补上中文标签/格式化时间
        latest_sleep["startStr"] = _time_str(latest_sleep.get("start"))
        latest_sleep["endStr"] = _time_str(latest_sleep.get("end"))
        latest_sleep["dateStr"] = _date(latest_sleep.get("end") or latest_sleep.get("start"))
        latest_sleep["originLabel"] = "手环直传" if latest_sleep.get("origin") != "cloud" else "小米云端 · 手机已同步"
        latest_sleep["stages"] = [[int(t), str(s)] for t, s in (latest_sleep.get("stages") or [])][:400]
    sleep_recent = []
    for e in sleep[:14]:
        if e.get("total") or e.get("stages"):
            sleep_recent.append({
                "date": _date(e.get("end") or e.get("start")),
                "startStr": _time_str(e.get("start")),
                "endStr": _time_str(e.get("end")),
                "total": e.get("total") or 0,
                "deep": e.get("deep") or 0,
                "light": e.get("light") or 0,
                "rem": e.get("rem") or 0,
                "awake": e.get("awake") or 0,
                "quality": e.get("quality"),
                "avg_hr": e.get("avg_hr"),
                "avg_spo2": e.get("avg_spo2"),
                "origin": e.get("origin") or "band",
            })
    daily = h.get("daily", {})
    dates = sorted(daily.keys(), reverse=True)
    now_local = dt.datetime.now(CN)
    today_key = now_local.strftime("%Y-%m-%d")
    hourly_map = h.get("hourly", {})
    # 组装滚动「近 24 小时」序列（从 23 小时前到当前小时）
    base_hour = now_local.replace(minute=0, second=0, microsecond=0) - dt.timedelta(hours=23)
    hourly24 = []
    for i in range(24):
        slot = base_hour + dt.timedelta(hours=i)
        d_key = slot.strftime("%Y-%m-%d")
        hr_idx = slot.hour
        day_rows = hourly_map.get(d_key)
        src = day_rows[hr_idx] if isinstance(day_rows, list) and len(day_rows) == 24 else None
        if src:
            item = dict(src)
            item["date"] = d_key
            item["h"] = hr_idx
        else:
            item = {"date": d_key, "h": hr_idx, "steps": 0, "calories": 0, "hr": None, "hrMin": None, "hrMax": None, "spo2": None, "stress": None}
        hourly24.append(item)
    return {
        "sleep": latest_sleep,
        "sleepHistory": sleep_recent,
        "daily": daily,
        "today": daily.get(today_key),
        "todayKey": today_key,
        "hourly": hourly_map,
        "hourly24": hourly24,
        "weight": h.get("weight", []),
        "workouts": h.get("workouts", []),
        "relatives": h.get("relatives", []),
        "cloudHrSeries": h.get("cloudHrSeries", []),
        "dates": dates[:35],
        "updatedAt": h.get("updatedAt"),
        "files": len(h.get("files", [])),
    }


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S", stream=sys.stdout)
    if len(sys.argv) >= 2 and sys.argv[1] == "show":
        print(json.dumps(summary_for_ui(), ensure_ascii=False, indent=1))
    elif len(sys.argv) >= 2 and sys.argv[1] == "parse":
        data = pathlib.Path(sys.argv[2]).read_bytes()
        import re as _re
        mm = _re.match(r"(\d+)_([0-9A-F]{2})_([0-9A-F]{2})_v(\d+)\.bin", pathlib.Path(sys.argv[2]).name)
        if not mm: raise SystemExit("filename must be <ts>_<subtype>_<detail>_v<version>.bin")
        ts, sub, det, ver = int(mm.group(1)), int(mm.group(2), 16), int(mm.group(3), 16), int(mm.group(4))
        if sub == 0x03: print(json.dumps(parse_sleep_stages(ver, data), ensure_ascii=False)[:2000])
        elif sub == 0x08: print(json.dumps(parse_sleep_details(ver, data), ensure_ascii=False)[:3000])
        elif sub == 0 and det == 1: print(json.dumps(parse_daily_summary(ver, data), ensure_ascii=False))
        elif sub == 0 and det == 0:
            r = parse_daily_details(ver, data, ts); print("samples", len(r["samples"]) if r else None, r["samples"][:5] if r else "")
