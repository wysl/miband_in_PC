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
    h.setdefault("daily", {}).update(daily)
    for date, rows in hourly.items():
        h.setdefault("hourly", {})[date] = rows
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


async def sync_health(band, days: int = 7, log_fn=log.info, max_files: int = 60) -> dict:
    """拉取并解析近 days 天的睡眠/每日汇总/明细。返回本次新增结果摘要，同时合并写入 health.json。"""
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
            try: await band._send_data(1, cmd_file_ack(fid), encrypted=True)
            except Exception: pass
            continue
        # CRC 错时 _receive_file 返回 b""；仍 ACK 防止卡住
        if not data:
            try: await band._send_data(1, cmd_file_ack(fid), encrypted=True)
            except Exception: pass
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
        # ACK（移出手环上的已同步文件）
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


async def sync_cloud_sleep(days: int = 7, log_fn=log.info) -> list[dict]:
    """补充睡眠数据：手环已把睡眠文件上传给 Mi Fitness 后，活动列表里可能不再提供它；
    这里用同一个小米账号从云端读回手机已同步的睡眠摘要（来源标记 origin=cloud）。"""
    # 源码运行：工作目录（包含 token.json / mi-fitness）；打包运行：%LOCALAPPDATA%\MiBandPC
    root = STATE.parent if getattr(sys, "frozen", False) else STATE.parent.parent
    src = root / "mi-fitness" / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    entries: list[dict] = []
    try:
        from mi_fitness import MiHealthClient
    except Exception as e:
        log.warning("云端睡眠：无法导入 mi_fitness：%s", e); return entries
    import re as _re
    try:
        # 小米健康云端按“亲友(relative_uid)”维度读取；使用工作目录已有的登录态 token.json，
        # 自动从亲友列表里选出最近有睡眠数据的那位（即手环佩戴者）。
        client = MiHealthClient.from_token(root / "token.json")
        relatives = await client.get_relatives()
    except Exception as e:
        log.warning("云端睡眠：登录态不可用：%s: %s", type(e).__name__, str(e)[:120]); return entries
    uids = []
    for m in relatives:
        mm = _re.search(r"UID:\s*(\d+)", str(m))
        if mm: uids.append(int(mm.group(1)))
    if not uids:
        log.warning("云端睡眠：账号下没有可读取的亲友数据"); return entries
    # 如果已知手环所属账号 UID（qr_login.py 保存的 owner_token.json），优先只读这一位的数据
    try:
        owner = json.loads((STATE / "owner_token.json").read_text(encoding="utf-8"))
        owner_uid = int(owner.get("user_id") or 0)
        if owner_uid and owner_uid in uids:
            uids = [owner_uid]
    except Exception:
        pass
    today = dt.datetime.now(CN).date()
    groups: list[list[dict]] = []
    for uid in uids:
        group: list[dict] = []
        for i in range(max(1, days)):
            day = today - dt.timedelta(days=i)
            try:
                items = await client.get_sleep(uid, day)
            except Exception as e:
                log.warning("云端睡眠 %s 读取失败：%s: %s", day, type(e).__name__, str(e)[:100]); continue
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
            groups.append(group)
    if groups:
        # 选最近有记录的那位；并列时取记录更多的那组
        entries = max(groups, key=lambda g: (max(e.get("end") or 0 for e in g), len(g)))
    if entries:
        h = load_health()
        # 云端睡眠每次整体替换（避免混入其他亲友/旧账号的记录）；手环直传的记录保留
        h["sleep"] = [e for e in h.get("sleep", []) if e.get("origin") != "cloud"]
        h = _merge(h, entries, {}, {}, []); save_health(h)
        log_fn(f"云端睡眠：读取到 {len(entries)} 条记录（来源：手机已同步到小米云端的睡眠摘要）")
    else:
        log_fn("云端睡眠：最近 %s 天没有云端记录" % days)
    return entries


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
    daily = h.get("daily", {})
    dates = sorted(daily.keys(), reverse=True)
    today_key = dt.datetime.now(CN).strftime("%Y-%m-%d")
    return {
        "sleep": latest_sleep,
        "daily": daily,
        "today": daily.get(today_key),
        "todayKey": today_key,
        "hourly": h.get("hourly", {}),
        "dates": dates[:14],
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
