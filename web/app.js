/* 小米手环 PC 伴侣前端：纯原生 JS，无外部依赖 */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const API_TOKEN = document.querySelector('meta[name="miband-token"]')?.content || "";
  const apiHeaders = (json = true) => {
    const h = {};
    if (json) h["Content-Type"] = "application/json";
    if (API_TOKEN) h["X-MiBand-Token"] = API_TOKEN;
    return h;
  };
  const fmt = (n) => Number(n ?? 0).toLocaleString("en-US");
  const escHtml = (s) => String(s ?? "").replace(/[<>&"]/g, (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;" }[c]));

  const FALLBACK_STATE = {
    connected: false, busy: false, busyLabel: "", streaming: false, reconnecting: false, source: "cache", lastSync: "--:--", timeSynced: false,
    device: { name: "Xiaomi Smart Band", model: "—", firmware: "—", serial: "—", address: "", battery: 0, batteryState: 0 },
    realtime: { steps: 0, calories: 0, standingHours: 0, heartRate: null, hrTime: "" },
    hrHistory: [],
    settings: { stepGoal: 8000, autoSyncTime: true, autoReconnect: false, hrAlertMax: 0, lowBatteryAlert: 20, autoStart: false, transport: "spp", overlayEnabled: false, overlayAlwaysOnTop: true, overlayClickThrough: false, overlayTheme: "dark", heroTheme: "gold" },
    config: { address: "", hasKey: false, keyPreview: "", hasPhoneId: false },
    health: { sleep: null, sleepHistory: [], daily: {}, today: null, hourly: {} },
    log: [{ t: "预览模式：未连接本地服务", level: "warn" }],
  };

  let state = FALLBACK_STATE;
  let logPinnedBottom = true;
  let toastTimer = 0;
  let pollTimer = 0;
  let statusMenuOpen = false;
  let lastSparkKey = "";
  let sparkPoints = [];
  let lastHrSeen = null;
  let lastHrChangeAt = null;
  let lastHrAlertAt = 0;
  let lastLowBattAlertAt = 0;
  let settingsHydrated = false;
  let configHydrated = false;
  let lastQrVerShown = 0;
  let lastTrendsKey = "";
  let stepsRangeDays = 7;
  let calRangeDays = 7;
  let rhrRangeDays = 7;
  let spo2RangeDays = 7;
  let zoneRangeDays = 7;
  let expandedWorkoutMonth = null;
  let workoutKindFilter = "all";
  let lastWorkoutsKey = "";
  let selectedRelId = "";
  let relViewMode = "today"; // today | trends
  let lastRelKey = "";
  let lastRelAutoSyncAt = 0;
  let latestUpdateInfo = null;
  let stickySyncToast = false;

  function fmtClock(d) {
    const p = (n) => String(n).padStart(2, "0");
    return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  }

  function toast(msg, ms = 2600) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    if (ms > 0) {
      stickySyncToast = false;
      toastTimer = setTimeout(() => el.classList.remove("show"), ms);
    } else {
      stickySyncToast = true;
    }
  }

  function computeGreeting(d) {
    const h = d.getHours();
    if (h < 5) return "夜深了";
    if (h < 9) return "早上好";
    if (h < 12) return "上午好";
    if (h < 14) return "中午好";
    if (h < 18) return "下午好";
    return "晚上好";
  }

  function renderClock() {
    const now = new Date();
    const weeks = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"];
    $("greeting").textContent = computeGreeting(now);
    $("dateLine").textContent = `${now.getMonth() + 1}月${now.getDate()}日 · ${weeks[now.getDay()]}`;
    const hhmm = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
    $("bandTime").textContent = hhmm;
    document.querySelectorAll(".band .screen small").forEach((s) => {
      s.textContent = `${weeks[now.getDay()].slice(2)} ${now.getDate()}`;
    });
  }

  function normalizeHrHistory(raw) {
    if (!Array.isArray(raw)) return [];
    return raw
      .map((item) => (typeof item === "object" && item !== null ? { t: item.t || "", v: Number(item.v) } : { t: "", v: Number(item) }))
      .filter((x) => Number.isFinite(x.v) && x.v > 10);
  }

  function sparkline(rawHistory) {
    const list = normalizeHrHistory(rawHistory);
    const key = JSON.stringify(list);
    if (key === lastSparkKey) return;
    lastSparkKey = key;
    const line = $("hrLine"), area = $("hrArea"), rangeEl = $("hrRange");
    if (!line) return;

    if (list.length <= 1) {
      sparkPoints = [];
      line.setAttribute("d", "M 4 24 L 176 24");
      line.style.strokeDasharray = "2 7";
      line.style.opacity = ".5";
      area.setAttribute("d", "");
      if (rangeEl) rangeEl.textContent = "";
      return;
    }
    line.style.strokeDasharray = "";
    line.style.opacity = "";
    const vals = list.map((x) => x.v);
    const min = Math.min(...vals), max = Math.max(...vals);
    if (rangeEl) rangeEl.textContent = `区间 ${min}–${max} bpm`;
    const W = 180, H = 42, padX = 3, padY = 7;
    const span = Math.max(1, max - min);
    const pts = list.map((item, i) => {
      const x = padX + (i * (W - padX * 2)) / (list.length - 1);
      const y = max === min ? H * 0.55 : padY + (1 - (item.v - min) / span) * (H - padY * 2);
      return { x, y, v: item.v, t: item.t };
    });
    sparkPoints = pts;
    let d = `M ${pts[0].x.toFixed(1)} ${pts[0].y.toFixed(1)}`;
    for (let i = 1; i < pts.length; i++) {
      const p0 = pts[i - 1], p1 = pts[i];
      const cx = (p0.x + p1.x) / 2;
      d += ` C ${cx.toFixed(1)} ${p0.y.toFixed(1)}, ${cx.toFixed(1)} ${p1.y.toFixed(1)}, ${p1.x.toFixed(1)} ${p1.y.toFixed(1)}`;
    }
    line.setAttribute("d", d);
    area.setAttribute("d", `${d} L ${W - padX} ${H} L ${padX} ${H} Z`);
  }

  function bindSparkHover() {
    const svg = $("hrSpark"), dot = $("hrHoverDot"), tip = $("hrTip");
    if (!svg || !dot || !tip) return;
    const hide = () => { dot.classList.remove("show"); tip.hidden = true; };
    svg.addEventListener("pointermove", (e) => {
      if (!sparkPoints.length) return;
      const rect = svg.getBoundingClientRect();
      const relX = ((e.clientX - rect.left) / Math.max(1, rect.width)) * 180;
      let best = sparkPoints[0], bestDist = Infinity;
      for (const p of sparkPoints) {
        const dist = Math.abs(p.x - relX);
        if (dist < bestDist) { bestDist = dist; best = p; }
      }
      dot.setAttribute("cx", best.x.toFixed(1));
      dot.setAttribute("cy", best.y.toFixed(1));
      dot.classList.add("show");
      tip.textContent = best.t ? `${best.t} · ${best.v} bpm` : `${best.v} bpm`;
      tip.hidden = false;
    });
    svg.addEventListener("pointerleave", hide);
  }

  function renderLog(log, force) {
    const box = $("logBox");
    if (!box) return;
    const arr = log || [];
    const stamp = arr.length + ":" + (arr.length ? arr[arr.length - 1].t : "");
    if (!force && stamp === box.dataset.stamp) return;
    box.dataset.stamp = stamp;
    if (!arr.length) {
      box.innerHTML = '<div class="log-empty">暂无运行日志。点击「开始连接」后，这里会实时显示协议流程。</div>';
      return;
    }
    box.innerHTML = arr.map((l) => `<div class="log-line ${l.level || "info"}">${escHtml(l.t)}</div>`).join("");
    if (logPinnedBottom) box.scrollTop = box.scrollHeight;
  }

  // ────────────────────────── sleep & vitals
  const SLEEP_COLORS = { deep: "#5b56d9", light: "#9a8ef2", rem: "#1fa99a", awake: "#ffb05c" };
  const SLEEP_NAMES = { deep: "深睡", light: "浅睡", rem: "REM", awake: "清醒" };

  function fmtMinutes(m) {
    m = Number(m);
    if (!Number.isFinite(m) || m <= 0) return "--";
    const h = Math.floor(m / 60), mm = Math.round(m % 60);
    return h ? `${h} 小时 ${mm} 分` : `${mm} 分钟`;
  }
  function fmtMinutesShort(m) {
    m = Math.round(Number(m) || 0);
    const h = Math.floor(m / 60), mm = m % 60;
    return h ? `${h}时${mm}分` : `${mm}分`;
  }

  function renderSpo2(today, slp) {
    const spo2 = today?.spo2Avg ?? slp?.avg_spo2 ?? null;
    const latest = today?.spo2Latest ?? null;
    $("vSpo2").textContent = spo2 != null ? String(spo2) : "--";
    const curPill = $("spo2CurPill");
    if (curPill) {
      if (latest != null) {
        $("vSpo2Cur").textContent = String(latest);
        curPill.hidden = false;
      } else {
        curPill.hidden = true;
      }
    }
    const pin = $("spo2Pin"), tag = $("spo2Tag");
    const displayVal = latest ?? spo2;
    if (displayVal != null) {
      // 85% -> 0%, 90% -> 33.3%, 95% -> 66.7%, 100% -> 100%
      const pct = Math.max(2, Math.min(98, ((displayVal - 85) / 15) * 100));
      if (pin) { pin.style.left = `${pct.toFixed(1)}%`; pin.hidden = false; }
      if (tag) {
        if (displayVal >= 95) { tag.textContent = "正常"; tag.dataset.level = "ok"; }
        else if (displayVal >= 90) { tag.textContent = "留意"; tag.dataset.level = "warn"; }
        else { tag.textContent = "偏低"; tag.dataset.level = "low"; }
      }
    } else {
      if (pin) pin.hidden = true;
      if (tag) { tag.textContent = "SpO2"; delete tag.dataset.level; }
    }
    const mn = today?.spo2Min, mx = today?.spo2Max;
    if (mn != null && mx != null) {
      $("vSpo2Range").textContent = `区间 ${mn}% – ${mx}%`;
    } else if (spo2 != null) {
      $("vSpo2Range").textContent = "夜间睡眠均值";
    } else {
      $("vSpo2Range").textContent = "待同步";
    }
    if (latest != null) {
      $("vSpo2Latest").textContent = `最近测量 ${latest}%${today.spo2LatestTime ? " (" + today.spo2LatestTime + ")" : ""}`;
    } else {
      $("vSpo2Latest").textContent = "";
    }
    $("spo2Sub").textContent = today?.origin === "cloud" ? "今日均值" : (today?.spo2Avg != null ? "今日均值" : "待同步");
  }

  function renderSleep(slp) {
    const card = $("sleepCard");
    if (!card) return;
    const has = !!slp && (Number(slp.total) > 0 || (Array.isArray(slp.stages) && slp.stages.length > 0) || Number(slp.light) > 0 || Number(slp.deep) > 0 || Number(slp.rem) > 0);
    card.dataset.state = has ? "has" : "empty";
    if (!has) {
      $("sleepSub").textContent = "待同步";
      $("sleepTag").textContent = "待同步";
      return;
    }
    const scorePart = slp.quality != null && slp.quality > 0 ? `评分 ${slp.quality}` : "夜间睡眠";
    $("sleepSub").textContent = scorePart;
    $("sleepTag").textContent = slp.origin === "cloud" ? "云端" : "手环";
    $("sleepTotal").textContent = fmtMinutesShort(slp.total);
    $("sleepTimes").textContent = `${slp.startStr || "--:--"}–${slp.endStr || "--:--"}`;

    let segs = [];
    const stages = (slp.stages || []).filter((x) => Array.isArray(x) && typeof x[1] === "string" && SLEEP_COLORS[x[1]]);
    if (stages.length >= 2) {
      for (let i = 0; i < stages.length; i++) {
        const t = stages[i][0] * 1000;
        const next = i + 1 < stages.length ? stages[i + 1][0] * 1000 : ((slp.end || 0) * 1000);
        const mins = Math.round((next - t) / 60000);
        if (mins > 0) segs.push({ key: stages[i][1], mins });
      }
    }
    if (!segs.length) {
      for (const k of ["deep", "light", "rem", "awake"]) {
        const m = Number(slp[k]);
        if (m > 0) segs.push({ key: k, mins: m });
      }
    }
    const merged = [];
    for (const sg of segs) {
      const last = merged[merged.length - 1];
      if (last && last.key === sg.key) last.mins += sg.mins; else merged.push({ ...sg });
    }
    const totalMin = merged.reduce((a, b) => a + b.mins, 0) || 1;
    $("sleepBar").innerHTML = merged.map((sg) => `<i style="width:${(sg.mins / totalMin * 100).toFixed(2)}%;background:${SLEEP_COLORS[sg.key]}"></i>`).join("");
    const dur = { deep: slp.deep, light: slp.light, rem: slp.rem, awake: slp.awake };
    if (!(Number(dur.deep) > 0) && !(Number(dur.light) > 0) && !(Number(dur.rem) > 0) && !(Number(dur.awake) > 0)) {
      for (const sg of merged) dur[sg.key] = sg.mins;
    }
    const legendParts = ["deep", "light", "rem"]
      .filter((k) => Number(dur[k]) > 0)
      .map((k) => `<span><i class="sd" style="background:${SLEEP_COLORS[k]}"></i>${SLEEP_NAMES[k]} <b>${fmtMinutesShort(dur[k])}</b></span>`);
    $("sleepLegend").innerHTML = legendParts.join("");
  }

  // ────────────────────────── trends line & bar helpers
  function renderLineChart(container, points, opts) {
    // points: [{date, val}]
    if (!points.length) {
      container.innerHTML = `<div class="chart-empty">${escHtml(opts.emptyText || "暂无数据")}</div>`;
      return;
    }
    const W = 380, H = 142, padL = 16, padR = 16, top = 22, bot = 114;
    const vals = points.map((p) => p.val);
    const maxVal = Math.max(...vals);
    const minVal = Math.min(...vals);
    const maxScale = Math.max(opts.goal || 0, maxVal, 10) * 1.08;
    const n = points.length;
    const coords = points.map((p, i) => {
      const x = n === 1 ? W / 2 : padL + (i * (W - padL - padR)) / (n - 1);
      const y = bot - (p.val / maxScale) * (bot - top);
      return { x, y, date: p.date, val: p.val };
    });

    // 平滑折线路径
    let pathD = `M ${coords[0].x.toFixed(1)} ${coords[0].y.toFixed(1)}`;
    for (let i = 1; i < coords.length; i++) {
      const p0 = coords[i - 1], p1 = coords[i];
      const cx = (p0.x + p1.x) / 2;
      pathD += ` C ${cx.toFixed(1)} ${p0.y.toFixed(1)}, ${cx.toFixed(1)} ${p1.y.toFixed(1)}, ${p1.x.toFixed(1)} ${p1.y.toFixed(1)}`;
    }
    const areaD = `${pathD} L ${coords[n - 1].x.toFixed(1)} ${bot} L ${coords[0].x.toFixed(1)} ${bot} Z`;

    let svg = "";
    // 基线
    svg += `<line x1="${padL}" y1="${bot}" x2="${W - padR}" y2="${bot}" stroke="#ebe3d9" stroke-width="1"/>`;
    // 目标虚线（标签放左侧，避免与最右端数据点数字重叠）
    if (opts.goal && opts.goal > 0) {
      const gy = bot - (opts.goal / maxScale) * (bot - top);
      svg += `<line x1="${padL}" y1="${gy.toFixed(1)}" x2="${W - padR}" y2="${gy.toFixed(1)}" stroke="${opts.color}" stroke-dasharray="3 4" stroke-opacity=".42"/>`;
      svg += `<text x="${padL}" y="${(gy - 4).toFixed(1)}" text-anchor="start" font-size="9" fill="#9a8d7f">目标 ${fmt(opts.goal)}</text>`;
    }
    svg += `<path d="${areaD}" fill="${opts.fill}"/>`;
    svg += `<path d="${pathD}" fill="none" stroke="${opts.color}" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>`;

    // 找最高值索引
    let maxIdx = 0;
    for (let i = 1; i < coords.length; i++) {
      if (coords[i].val > coords[maxIdx].val) maxIdx = i;
    }

    const compact = !!opts.onlyMaxLabel; // 30天模式：不显示每天数值，仅标注最高值
    coords.forEach((c, i) => {
      const isMax = i === maxIdx;
      const r = compact ? (isMax ? 3.8 : 2) : 3.2;
      svg += `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="${r}" fill="${isMax ? opts.color : '#fff'}" stroke="${opts.color}" stroke-width="${isMax ? 2 : 1.7}"><title>${c.date}: ${fmt(c.val)}${opts.unit || ""}</title></circle>`;
      if (!compact) {
        const label = opts.fmtVal ? opts.fmtVal(c.val) : fmt(c.val);
        svg += `<text x="${c.x.toFixed(1)}" y="${(c.y - 7).toFixed(1)}" text-anchor="middle" font-size="9.5" font-weight="${isMax ? 700 : 500}" fill="${isMax ? opts.color : '#6f655b'}">${label}</text>`;
      } else if (isMax) {
        const anchor = c.x < 65 ? "start" : c.x > W - 65 ? "end" : "middle";
        const label = `最高 ${fmt(c.val)}${opts.unit || ""}`;
        svg += `<text x="${c.x.toFixed(1)}" y="${Math.max(11, c.y - 8).toFixed(1)}" text-anchor="${anchor}" font-size="10" font-weight="700" fill="${opts.color}">${label}</text>`;
      }
    });

    // X 轴日期刻度（7天全显示，30天稀疏显示 5 个刻度）
    const tickIndices = !compact
      ? coords.map((_, i) => i)
      : Array.from(new Set([0, Math.floor((n - 1) * 0.25), Math.floor((n - 1) * 0.5), Math.floor((n - 1) * 0.75), n - 1]));
    tickIndices.forEach((idx) => {
      const c = coords[idx];
      if (!c) return;
      svg += `<text x="${c.x.toFixed(1)}" y="133" text-anchor="middle" font-size="9.5" fill="#7c7064">${c.date.slice(5)}</text>`;
    });

    container.innerHTML = `<svg viewBox="0 0 ${W} ${H}">${svg}</svg>`;
  }

  // ────────────────────────── trends charts
  function renderTrends(health, goal) {
    const key = JSON.stringify([
      health?.updatedAt, goal, stepsRangeDays, calRangeDays, rhrRangeDays, spo2RangeDays, zoneRangeDays,
      Object.keys(health?.daily || {}).length, (health?.sleepHistory || []).length, (health?.weight || []).length,
    ]);
    if (key === lastTrendsKey) return;
    lastTrendsKey = key;

    const daily = health?.daily || {};
    const allDates = Object.keys(daily).sort();

    // 0. 本周 vs 上周小结
    const last7 = allDates.slice(-7);
    const prev7 = allDates.slice(-14, -7);
    if (last7.length) {
      const reached = last7.filter((d) => Number(daily[d]?.steps || 0) >= goal).length;
      $("sumGoalDays").textContent = `${reached}/${last7.length} 天`;
      $("sumGoalSub").textContent = `目标 ${fmt(goal)} 步`;
      const avg7 = last7.reduce((a, d) => a + Number(daily[d]?.steps || 0), 0) / last7.length;
      const wowEl = $("sumWow");
      wowEl.classList.remove("up", "down");
      if (prev7.length) {
        const avgPrev = prev7.reduce((a, d) => a + Number(daily[d]?.steps || 0), 0) / prev7.length;
        if (avgPrev > 0) {
          const pct = Math.round(((avg7 - avgPrev) / avgPrev) * 100);
          wowEl.textContent = `${pct >= 0 ? "+" : ""}${pct}%`;
          wowEl.classList.add(pct >= 0 ? "up" : "down");
          $("sumWowSub").textContent = `${fmt(Math.round(avg7))} vs ${fmt(Math.round(avgPrev))}`;
        } else {
          wowEl.textContent = "--";
          $("sumWowSub").textContent = "上周无数据";
        }
      } else {
        wowEl.textContent = fmt(Math.round(avg7));
        $("sumWowSub").textContent = "近7天日均步数";
      }
    } else {
      $("sumGoalDays").textContent = "--";
      $("sumWow").textContent = "--";
    }
    const bedMins = (health?.sleepHistory || [])
      .slice(0, 7)
      .filter((s) => s.startStr && Number(s.total || 0) >= 120)
      .map((s) => {
        const [hh, mm] = s.startStr.split(":").map(Number);
        let m = hh * 60 + mm;
        if (m < 12 * 60) m += 24 * 60; // 跨午夜归一化到 12:00..36:00 区间求平均
        return m;
      });
    if (bedMins.length) {
      const avgM = Math.round(bedMins.reduce((a, b) => a + b, 0) / bedMins.length) % (24 * 60);
      $("sumBedtime").textContent = `${String(Math.floor(avgM / 60)).padStart(2, "0")}:${String(avgM % 60).padStart(2, "0")}`;
      $("sumBedSub").textContent = `近 ${bedMins.length} 晚主睡眠`;
    } else {
      $("sumBedtime").textContent = "--:--";
      $("sumBedSub").textContent = "近7晚";
    }

    // 1. 步数折线图（默认 7 天，可切 30 天；30 天仅标最高值）
    const stepDates = allDates.slice(-stepsRangeDays);
    const stepPts = stepDates
      .map((d) => ({ date: d, val: Number(daily[d]?.steps || 0) }))
      .filter((p) => p.val > 0);
    renderLineChart($("dailyStepsChart"), stepPts, {
      color: "#ff6b1a",
      fill: "rgba(255, 107, 26, .11)",
      goal,
      unit: " 步",
      onlyMaxLabel: stepsRangeDays > 7,
      fmtVal: (v) => (v >= 10000 ? (v / 1000).toFixed(1) + "k" : fmt(v)),
      emptyText: "暂无步数历史，点击上方「立即同步」拉取云端数据",
    });
    if (stepPts.length) {
      const avg = Math.round(stepPts.reduce((a, p) => a + p.val, 0) / stepPts.length);
      const maxP = stepPts.reduce((a, b) => (b.val > a.val ? b : a), stepPts[0]);
      $("dailyStepsFoot").textContent = `近 ${stepPts.length} 天 · 日均 ${fmt(avg)} 步 · 最高 ${fmt(maxP.val)} 步 (${maxP.date.slice(5)})`;
    } else {
      $("dailyStepsFoot").textContent = "点击上方「立即同步」拉取云端近 30 天步数";
    }

    // 2. 日消耗卡路里折线图（默认 7 天，可切 30 天；30 天仅标最高值）
    const calDates = allDates.slice(-calRangeDays);
    const calPts = calDates
      .map((d) => ({ date: d, val: Number(daily[d]?.calories ?? daily[d]?.activeCalories ?? 0) }))
      .filter((p) => p.val > 0);
    renderLineChart($("dailyCalChart"), calPts, {
      color: "#e67e22",
      fill: "rgba(230, 126, 34, .11)",
      unit: " 千卡",
      onlyMaxLabel: calRangeDays > 7,
      emptyText: "暂无卡路里历史，点击上方「立即同步」拉取云端数据",
    });
    if (calPts.length) {
      const avg = Math.round(calPts.reduce((a, p) => a + p.val, 0) / calPts.length);
      const maxP = calPts.reduce((a, b) => (b.val > a.val ? b : a), calPts[0]);
      $("dailyCalFoot").textContent = `近 ${calPts.length} 天 · 日均 ${fmt(avg)} 千卡 · 最高 ${fmt(maxP.val)} 千卡 (${maxP.date.slice(5)})`;
    } else {
      $("dailyCalFoot").textContent = "点击上方「立即同步」拉取云端近 30 天卡路里";
    }

    // 3. 近 7 天睡眠堆叠柱状图（单柱内深睡/浅睡/REM 分色）
    const slpEl = $("sleepHistChart");
    const sh = (health?.sleepHistory || []).slice(0, 7).reverse();
    if (!sh.length) {
      slpEl.innerHTML = '<div class="chart-empty">暂无近 7 天睡眠记录</div>';
      $("sleepHistFoot").textContent = "点击上方「立即同步」拉取近 7 晚睡眠结构";
    } else {
      const W = 380, H = 140, top = 18, bot = 114;
      const maxMin = Math.max(480, ...sh.map((s) => Number(s.total || 0)));
      const slot = W / Math.max(sh.length, 5);
      const offsetX = (W - slot * sh.length) / 2;
      let bars = `<line x1="8" y1="${bot}" x2="${W - 8}" y2="${bot}" stroke="#ebe3d9" stroke-width="1"/>`;
      sh.forEach((s, i) => {
        const bw = Math.min(32, slot - 16);
        const x = offsetX + i * slot + (slot - bw) / 2;
        const total = Number(s.total || 0);
        const deep = Number(s.deep || 0), light = Number(s.light || 0), rem = Number(s.rem || 0);
        const sumParts = deep + light + rem;
        const totalH = Math.max(6, (total / maxMin) * (bot - top));
        let curY = bot;
        if (sumParts > 0) {
          for (const [k, m] of [["deep", deep], ["light", light], ["rem", rem]]) {
            if (m <= 0) continue;
            const segH = (m / sumParts) * totalH;
            curY -= segH;
            bars += `<rect x="${x.toFixed(1)}" y="${curY.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1.5, segH).toFixed(1)}" fill="${SLEEP_COLORS[k]}"><title>${s.date || ''} 总 ${fmtMinutes(total)}（深睡 ${deep}分 / 浅睡 ${light}分 / REM ${rem}分）</title></rect>`;
          }
        } else {
          bars += `<rect x="${x.toFixed(1)}" y="${(bot - totalH).toFixed(1)}" width="${bw.toFixed(1)}" height="${totalH.toFixed(1)}" rx="4" fill="#9a8ef2"><title>${s.date || ''} 总 ${fmtMinutes(total)}</title></rect>`;
        }
        bars += `<text x="${(x + bw / 2).toFixed(1)}" y="${(bot - totalH - 5).toFixed(1)}" text-anchor="middle" font-size="9.5" fill="#6f655b">${(total / 60).toFixed(1)}h</text>`;
        bars += `<text x="${(x + bw / 2).toFixed(1)}" y="131" text-anchor="middle" font-size="9.5" fill="#6f655b">${(s.date || "").slice(5)}</text>`;
      });
      slpEl.innerHTML = `<svg viewBox="0 0 ${W} ${H}">${bars}</svg>`;
      const avgMin = Math.round(sh.reduce((a, s) => a + Number(s.total || 0), 0) / sh.length);
      $("sleepHistFoot").textContent = `近 ${sh.length} 晚平均睡眠 ${fmtMinutes(avgMin)}`;
    }

    // 4. 近 24 小时步数 + 心率（滚动 24 小时，末尾为当前小时）
    const hourlyEl = $("hourlyChart");
    let rows = Array.isArray(health?.hourly24) && health.hourly24.length === 24 ? health.hourly24 : [];
    if (!rows.length && health?.hourly) {
      const now = new Date();
      now.setMinutes(0, 0, 0);
      const start = new Date(now.getTime() - 23 * 3600000);
      rows = [];
      for (let i = 0; i < 24; i++) {
        const d = new Date(start.getTime() + i * 3600000);
        const dKey = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
        const hIdx = d.getHours();
        const dayArr = health.hourly[dKey];
        const src = Array.isArray(dayArr) && dayArr.length === 24 ? dayArr[hIdx] : null;
        rows.push(src ? { ...src, date: dKey, h: hIdx } : { date: dKey, h: hIdx, steps: 0, hr: null });
      }
    }
    const activeHours = rows.filter((r) => (r.steps || 0) > 0 || r.hr != null);
    if (!activeHours.length) {
      hourlyEl.innerHTML = '<div class="chart-empty">暂无近 24 小时分时明细，请点击「立即同步」拉取数据</div>';
      $("hourlyFoot").textContent = "同步后显示过去 24 小时每小时步数与心率";
    } else {
      const W = 380, H = 132, top = 12, bot = 108;
      const maxSteps = Math.max(200, ...rows.map((r) => r.steps || 0));
      const hrs = rows.map((r) => r.hr).filter((v) => v != null);
      const hrMin = hrs.length ? Math.min(...hrs) : 50;
      const hrMax = hrs.length ? Math.max(...hrs) : 110;
      const hrSpan = Math.max(10, hrMax - hrMin);
      const stepW = W / 24;
      let bars = "", linePts = [];
      rows.forEach((r, i) => {
        const x = i * stepW + 2;
        const bw = Math.max(4, stepW - 4);
        const bh = Math.max(r.steps ? 3 : 0, ((r.steps || 0) / maxSteps) * (bot - top));
        const y = bot - bh;
        const hStr = `${String(r.h ?? i).padStart(2, "0")}:00`;
        const dPrefix = r.date ? `${r.date.slice(5)} ` : "";
        bars += `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="3" fill="${r.steps ? '#ff8a3c' : '#efe7dd'}"><title>${dPrefix}${hStr}  ${fmt(r.steps)} 步${r.hr ? ' · ' + r.hr + ' bpm' : ''}</title></rect>`;
        if (r.hr != null) {
          const cx = x + bw / 2;
          const cy = top + (1 - (r.hr - hrMin) / hrSpan) * (bot - top - 14);
          linePts.push(`${cx.toFixed(1)},${cy.toFixed(1)}`);
        }
      });
      const ticks = [0, 6, 12, 18, 23].map((idx) => {
        const hLabel = String(rows[idx]?.h ?? idx).padStart(2, "0") + "时";
        return `<text x="${(idx * stepW + stepW / 2).toFixed(1)}" y="125" text-anchor="middle" font-size="9.5" fill="#8b7f73">${hLabel}</text>`;
      }).join("");
      const hrPoly = linePts.length >= 2 ? `<polyline fill="none" stroke="#ff554b" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" points="${linePts.join(" ")}"/>` : "";
      hourlyEl.innerHTML = `<svg viewBox="0 0 ${W} ${H}">${bars}${hrPoly}${ticks}</svg>`;
      const totalSt = rows.reduce((a, r) => a + (r.steps || 0), 0);
      $("hourlyFoot").textContent = `近 24 小时明细累计 ${fmt(totalSt)} 步 · 有记录 ${activeHours.length} 个小时`;
    }

    // 5. 静息心率 & 日心率区间（7天 / 30天）
    const rhrEl = $("rhrChart");
    const rhrPts = allDates.slice(-rhrRangeDays)
      .map((d) => ({
        date: d,
        rhr: daily[d]?.hrResting != null ? Number(daily[d].hrResting) : null,
        min: daily[d]?.hrMin != null ? Number(daily[d].hrMin) : null,
        max: daily[d]?.hrMax != null ? Number(daily[d].hrMax) : null,
      }))
      .filter((p) => p.rhr != null && p.rhr > 20);
    if (!rhrPts.length) {
      rhrEl.innerHTML = '<div class="chart-empty">暂无静息心率历史，点击上方「立即同步」拉取</div>';
      $("rhrFoot").textContent = "静息心率折线与每日最低–最高心率区间";
    } else {
      const W = 380, H = 142, padL = 18, padR = 16, top = 20, bot = 114;
      const allV = [];
      rhrPts.forEach((p) => { allV.push(p.rhr); if (p.min) allV.push(p.min); if (p.max) allV.push(p.max); });
      const lo = Math.max(35, Math.min(...allV) - 6);
      const hi = Math.max(lo + 20, Math.max(...allV) + 6);
      const mapY = (v) => bot - ((v - lo) / (hi - lo)) * (bot - top);
      const n = rhrPts.length;
      const coords = rhrPts.map((p, i) => ({
        x: n === 1 ? W / 2 : padL + (i * (W - padL - padR)) / (n - 1),
        y: mapY(p.rhr),
        yMin: p.min ? mapY(p.min) : null,
        yMax: p.max ? mapY(p.max) : null,
        ...p,
      }));
      let svg = `<line x1="${padL}" y1="${bot}" x2="${W - padR}" y2="${bot}" stroke="#ebe3d9" stroke-width="1"/>`;
      // 日心率区间竖线
      coords.forEach((c) => {
        if (c.yMin != null && c.yMax != null) {
          svg += `<line x1="${c.x.toFixed(1)}" y1="${c.yMax.toFixed(1)}" x2="${c.x.toFixed(1)}" y2="${c.yMin.toFixed(1)}" stroke="rgba(255, 85, 75, .24)" stroke-width="${n > 14 ? 4 : 7}" stroke-linecap="round"><title>${c.date}: 静息 ${c.rhr} bpm · 日区间 ${c.min}–${c.max} bpm</title></line>`;
        }
      });
      // 静息心率折线
      let pathD = `M ${coords[0].x.toFixed(1)} ${coords[0].y.toFixed(1)}`;
      for (let i = 1; i < coords.length; i++) {
        const p0 = coords[i - 1], p1 = coords[i], cx = (p0.x + p1.x) / 2;
        pathD += ` C ${cx.toFixed(1)} ${p0.y.toFixed(1)}, ${cx.toFixed(1)} ${p1.y.toFixed(1)}, ${p1.x.toFixed(1)} ${p1.y.toFixed(1)}`;
      }
      svg += `<path d="${pathD}" fill="none" stroke="#ff554b" stroke-width="2.1" stroke-linecap="round"/>`;
      let maxIdx = 0;
      for (let i = 1; i < coords.length; i++) if (coords[i].rhr > coords[maxIdx].rhr) maxIdx = i;
      const compact = rhrRangeDays > 7;
      coords.forEach((c, i) => {
        const isMax = i === maxIdx;
        svg += `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="${compact ? (isMax ? 3.5 : 2) : 3.1}" fill="${isMax ? '#ff554b' : '#fff'}" stroke="#ff554b" stroke-width="1.7"><title>${c.date}: 静息 ${c.rhr} bpm${c.min && c.max ? ' · 区间 ' + c.min + '–' + c.max : ''}</title></circle>`;
        if (!compact) {
          const labelY = Math.max(11, Math.min(c.y, c.yMax ?? c.y) - 6);
          svg += `<text x="${c.x.toFixed(1)}" y="${labelY.toFixed(1)}" text-anchor="middle" font-size="9.5" font-weight="${isMax ? 700 : 500}" fill="${isMax ? '#c2382d' : '#6f655b'}">${c.rhr}</text>`;
        } else if (isMax) {
          const anchor = c.x < 65 ? "start" : c.x > W - 65 ? "end" : "middle";
          svg += `<text x="${c.x.toFixed(1)}" y="${Math.max(11, c.y - 8).toFixed(1)}" text-anchor="${anchor}" font-size="10" font-weight="700" fill="#c2382d">最高静息 ${c.rhr}</text>`;
        }
      });
      const ticks = !compact ? coords.map((_, i) => i) : Array.from(new Set([0, Math.floor((n - 1) * 0.25), Math.floor((n - 1) * 0.5), Math.floor((n - 1) * 0.75), n - 1]));
      ticks.forEach((idx) => {
        const c = coords[idx];
        if (c) svg += `<text x="${c.x.toFixed(1)}" y="133" text-anchor="middle" font-size="9.5" fill="#7c7064">${c.date.slice(5)}</text>`;
      });
      rhrEl.innerHTML = `<svg viewBox="0 0 ${W} ${H}">${svg}</svg>`;
      const avgR = Math.round(rhrPts.reduce((a, p) => a + p.rhr, 0) / rhrPts.length);
      const minR = Math.min(...rhrPts.map((p) => p.rhr)), maxR = Math.max(...rhrPts.map((p) => p.rhr));
      $("rhrFoot").textContent = `近 ${rhrPts.length} 天静息均值 ${avgR} bpm · 波动 ${minR}–${maxR} bpm（淡柱为当日全天区间）`;
    }

    // 6. 血氧 SpO2 趋势（7天 / 30天）
    const spo2El = $("spo2TrendChart");
    const spo2Pts = allDates.slice(-spo2RangeDays)
      .map((d) => ({
        date: d,
        avg: daily[d]?.spo2Avg != null ? Number(daily[d].spo2Avg) : null,
        min: daily[d]?.spo2Min != null ? Number(daily[d].spo2Min) : null,
      }))
      .filter((p) => p.avg != null && p.avg >= 70);
    if (!spo2Pts.length) {
      spo2El.innerHTML = '<div class="chart-empty">暂无血氧趋势数据</div>';
      $("spo2TrendFoot").textContent = "每日血氧均值与最低值（虚线为 95% 参考线）";
    } else {
      const W = 380, H = 142, padL = 18, padR = 16, top = 20, bot = 114;
      const mins = spo2Pts.map((p) => p.min ?? p.avg);
      const lo = Math.min(90, Math.min(...mins) - 2);
      const hi = 100.5;
      const mapY = (v) => bot - ((v - lo) / (hi - lo)) * (bot - top);
      const n = spo2Pts.length;
      const coords = spo2Pts.map((p, i) => ({
        x: n === 1 ? W / 2 : padL + (i * (W - padL - padR)) / (n - 1),
        y: mapY(p.avg),
        yMin: p.min != null ? mapY(p.min) : null,
        ...p,
      }));
      const y95 = mapY(95);
      let svg = `<line x1="${padL}" y1="${bot}" x2="${W - padR}" y2="${bot}" stroke="#ebe3d9" stroke-width="1"/>`;
      svg += `<line x1="${padL}" y1="${y95.toFixed(1)}" x2="${W - padR}" y2="${y95.toFixed(1)}" stroke="#1976d2" stroke-dasharray="3 4" stroke-opacity=".42"/>`;
      svg += `<text x="${W - padR}" y="${(y95 - 3).toFixed(1)}" text-anchor="end" font-size="9" fill="#6f8ca6">95%</text>`;
      let pathD = `M ${coords[0].x.toFixed(1)} ${coords[0].y.toFixed(1)}`;
      for (let i = 1; i < coords.length; i++) {
        const p0 = coords[i - 1], p1 = coords[i], cx = (p0.x + p1.x) / 2;
        pathD += ` C ${cx.toFixed(1)} ${p0.y.toFixed(1)}, ${cx.toFixed(1)} ${p1.y.toFixed(1)}, ${p1.x.toFixed(1)} ${p1.y.toFixed(1)}`;
      }
      svg += `<path d="${pathD} L ${coords[n - 1].x.toFixed(1)} ${bot} L ${coords[0].x.toFixed(1)} ${bot} Z" fill="rgba(30, 136, 229, .09)"/>`;
      svg += `<path d="${pathD}" fill="none" stroke="#1e88e5" stroke-width="2.1" stroke-linecap="round"/>`;
      let minIdx = 0;
      for (let i = 1; i < coords.length; i++) if ((coords[i].min ?? coords[i].avg) < (coords[minIdx].min ?? coords[minIdx].avg)) minIdx = i;
      const compact = spo2RangeDays > 7;
      coords.forEach((c, i) => {
        if (c.yMin != null) {
          svg += `<circle cx="${c.x.toFixed(1)}" cy="${c.yMin.toFixed(1)}" r="2.2" fill="rgba(30, 136, 229, .38)"><title>${c.date}: 最低血氧 ${c.min}%</title></circle>`;
        }
        svg += `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="${compact ? 2.2 : 3}" fill="#fff" stroke="#1e88e5" stroke-width="1.7"><title>${c.date}: 均值 ${c.avg}%${c.min ? ' · 最低 ' + c.min + '%' : ''}</title></circle>`;
        if (!compact) {
          svg += `<text x="${c.x.toFixed(1)}" y="${(c.y - 7).toFixed(1)}" text-anchor="middle" font-size="9.5" fill="#4b647c">${c.avg}%</text>`;
        } else if (i === minIdx) {
          const lowVal = c.min ?? c.avg;
          const anchor = c.x < 65 ? "start" : c.x > W - 65 ? "end" : "middle";
          svg += `<text x="${c.x.toFixed(1)}" y="${Math.min(bot - 4, (c.yMin ?? c.y) + 12).toFixed(1)}" text-anchor="${anchor}" font-size="9.5" font-weight="700" fill="#1565c0">最低 ${lowVal}%</text>`;
        }
      });
      const ticks = !compact ? coords.map((_, i) => i) : Array.from(new Set([0, Math.floor((n - 1) * 0.25), Math.floor((n - 1) * 0.5), Math.floor((n - 1) * 0.75), n - 1]));
      ticks.forEach((idx) => {
        const c = coords[idx];
        if (c) svg += `<text x="${c.x.toFixed(1)}" y="133" text-anchor="middle" font-size="9.5" fill="#7c7064">${c.date.slice(5)}</text>`;
      });
      spo2El.innerHTML = `<svg viewBox="0 0 ${W} ${H}">${svg}</svg>`;
      const avgAll = (spo2Pts.reduce((a, p) => a + p.avg, 0) / spo2Pts.length).toFixed(1);
      const minAll = Math.min(...mins);
      $("spo2TrendFoot").textContent = `近 ${spo2Pts.length} 天均值 ${avgAll}% · 最低下探 ${minAll}%（淡蓝点为当日最低）`;
    }

    // 7. 中高强度运动 & 心率区间（7天 / 30天）
    const zoneEl = $("zoneChart");
    const zonePts = allDates.slice(-zoneRangeDays).map((d) => {
      const r = daily[d] || {};
      const z = r.hrZones || {};
      const warmUp = Number(z.warmUp || 0);
      const fatBurn = Number(z.fatBurn || 0);
      const aerobic = Number(z.aerobic || 0);
      const anaerobic = Number(z.anaerobic || 0) + Number(z.extreme || 0);
      const intensity = Number(r.intensityMin || 0);
      const totalZone = warmUp + fatBurn + aerobic + anaerobic;
      return { date: d, warmUp, fatBurn, aerobic, anaerobic, intensity, total: totalZone || intensity };
    }).filter((p) => p.total > 0);
    if (!zonePts.length) {
      zoneEl.innerHTML = '<div class="chart-empty">暂无心率区间与中高强度记录，点击上方「立即同步」拉取</div>';
      $("zoneFoot").textContent = "同步云端数据后展示每日心率区间分布与中高强度分钟数";
    } else {
      const W = 380, H = 140, top = 18, bot = 114;
      const maxM = Math.max(30, ...zonePts.map((p) => p.total));
      const n = zonePts.length;
      const slot = W / Math.max(n, 5);
      const offsetX = (W - slot * n) / 2;
      const compact = zoneRangeDays > 7;
      let maxIdx = 0;
      for (let i = 1; i < n; i++) if (zonePts[i].total > zonePts[maxIdx].total) maxIdx = i;
      let bars = `<line x1="8" y1="${bot}" x2="${W - 8}" y2="${bot}" stroke="#ebe3d9" stroke-width="1"/>`;
      zonePts.forEach((p, i) => {
        const bw = compact ? Math.max(5, slot - 3) : Math.min(30, slot - 16);
        const x = offsetX + i * slot + (slot - bw) / 2;
        const totalH = Math.max(4, (p.total / maxM) * (bot - top));
        let curY = bot;
        const sumZ = p.warmUp + p.fatBurn + p.aerobic + p.anaerobic;
        const tip = `${p.date}: 热身 ${p.warmUp}分 · 燃脂 ${p.fatBurn}分 · 有氧 ${p.aerobic}分 · 无氧 ${p.anaerobic}分${p.intensity ? ' · 中高强度 ' + p.intensity + '分' : ''}`;
        if (sumZ > 0) {
          for (const [col, val] of [["#59b6ff", p.warmUp], ["#1fa99a", p.fatBurn], ["#ff8a3c", p.aerobic], ["#e5484d", p.anaerobic]]) {
            if (val <= 0) continue;
            const sh = (val / sumZ) * totalH;
            curY -= sh;
            bars += `<rect x="${x.toFixed(1)}" y="${curY.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1.2, sh).toFixed(1)}" fill="${col}"><title>${tip}</title></rect>`;
          }
        } else {
          bars += `<rect x="${x.toFixed(1)}" y="${(bot - totalH).toFixed(1)}" width="${bw.toFixed(1)}" height="${totalH.toFixed(1)}" rx="3" fill="#ff8a3c"><title>${tip}</title></rect>`;
        }
        if (!compact) {
          bars += `<text x="${(x + bw / 2).toFixed(1)}" y="${(bot - totalH - 4).toFixed(1)}" text-anchor="middle" font-size="9.5" fill="#6f655b">${p.total}m</text>`;
        } else if (i === maxIdx) {
          const cx = x + bw / 2;
          const anchor = cx < 65 ? "start" : cx > W - 65 ? "end" : "middle";
          bars += `<text x="${cx.toFixed(1)}" y="${Math.max(11, bot - totalH - 5).toFixed(1)}" text-anchor="${anchor}" font-size="9.5" font-weight="700" fill="#b54f08">最高 ${p.total}分</text>`;
        }
      });
      const ticks = !compact ? zonePts.map((_, i) => i) : Array.from(new Set([0, Math.floor((n - 1) * 0.25), Math.floor((n - 1) * 0.5), Math.floor((n - 1) * 0.75), n - 1]));
      ticks.forEach((idx) => {
        const cx = offsetX + idx * slot + slot / 2;
        if (zonePts[idx]) bars += `<text x="${cx.toFixed(1)}" y="131" text-anchor="middle" font-size="9.5" fill="#7c7064">${zonePts[idx].date.slice(5)}</text>`;
      });
      zoneEl.innerHTML = `<svg viewBox="0 0 ${W} ${H}">${bars}</svg>`;
      const sumIntensity = zonePts.reduce((a, p) => a + p.intensity, 0);
      const sumFat = zonePts.reduce((a, p) => a + p.fatBurn + p.aerobic + p.anaerobic, 0);
      $("zoneFoot").textContent = `近 ${zonePts.length} 天累计中高强度 ${fmt(sumIntensity)} 分钟 · 燃脂及以上 ${fmt(sumFat)} 分钟`;
    }

    // 8. 体重变化曲线（近 60 天，无数据时自动隐藏）
    const wCard = $("weightCard");
    const wList = Array.isArray(health?.weight) ? health.weight.filter((w) => Number(w.weight) > 20) : [];
    if (!wList.length) {
      if (wCard) wCard.hidden = true;
    } else {
      if (wCard) wCard.hidden = false;
      const wEl = $("weightChart");
      const W = 380, H = 142, padL = 18, padR = 16, top = 22, bot = 114;
      const vals = wList.map((w) => Number(w.weight));
      const lo = Math.min(...vals) - 1.2;
      const hi = Math.max(lo + 2.4, Math.max(...vals) + 1.2);
      const n = wList.length;
      const coords = wList.map((w, i) => ({
        x: n === 1 ? W / 2 : padL + (i * (W - padL - padR)) / (n - 1),
        y: bot - ((Number(w.weight) - lo) / (hi - lo)) * (bot - top),
        ...w,
      }));
      let svg = `<line x1="${padL}" y1="${bot}" x2="${W - padR}" y2="${bot}" stroke="#ebe3d9" stroke-width="1"/>`;
      let pathD = `M ${coords[0].x.toFixed(1)} ${coords[0].y.toFixed(1)}`;
      for (let i = 1; i < coords.length; i++) {
        const p0 = coords[i - 1], p1 = coords[i], cx = (p0.x + p1.x) / 2;
        pathD += ` C ${cx.toFixed(1)} ${p0.y.toFixed(1)}, ${cx.toFixed(1)} ${p1.y.toFixed(1)}, ${p1.x.toFixed(1)} ${p1.y.toFixed(1)}`;
      }
      svg += `<path d="${pathD} L ${coords[n - 1].x.toFixed(1)} ${bot} L ${coords[0].x.toFixed(1)} ${bot} Z" fill="rgba(14, 159, 141, .10)"/>`;
      svg += `<path d="${pathD}" fill="none" stroke="#0e9f8d" stroke-width="2.1" stroke-linecap="round"/>`;
      const compact = n > 8;
      coords.forEach((c, i) => {
        const isLast = i === n - 1;
        svg += `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="${isLast ? 3.8 : 2.6}" fill="${isLast ? '#0e9f8d' : '#fff'}" stroke="#0e9f8d" stroke-width="1.8"><title>${c.date}: ${c.weight} kg${c.bmi ? ' (BMI ' + c.bmi + ')' : ''}</title></circle>`;
        if (!compact || isLast) {
          const anchor = c.x < 55 ? "start" : c.x > W - 55 ? "end" : "middle";
          svg += `<text x="${c.x.toFixed(1)}" y="${Math.max(12, c.y - 8).toFixed(1)}" text-anchor="${anchor}" font-size="9.5" font-weight="${isLast ? 700 : 500}" fill="${isLast ? '#05685d' : '#6f655b'}">${c.weight}kg</text>`;
        }
      });
      const ticks = !compact ? coords.map((_, i) => i) : Array.from(new Set([0, Math.floor((n - 1) * 0.5), n - 1]));
      ticks.forEach((idx) => {
        const c = coords[idx];
        if (c) svg += `<text x="${c.x.toFixed(1)}" y="133" text-anchor="middle" font-size="9.5" fill="#7c7064">${c.date.slice(5)}</text>`;
      });
      wEl.innerHTML = `<svg viewBox="0 0 ${W} ${H}">${svg}</svg>`;
      const first = wList[0], last = wList[n - 1];
      const diff = (Number(last.weight) - Number(first.weight)).toFixed(1);
      $("weightMeta").textContent = `最新 ${last.weight} kg${last.bmi ? " · BMI " + last.bmi : ""}`;
      $("weightFoot").textContent = `近 60 天共 ${n} 次记录 · 较初期 ${Number(diff) >= 0 ? "+" : ""}${diff} kg`;
    }
  }

  function checkHrAlert(hr, threshold, streaming) {
    if (!streaming || !threshold || threshold <= 0 || typeof hr !== "number" || hr < threshold) return;
    const now = Date.now();
    if (now - lastHrAlertAt < 60000) return;
    lastHrAlertAt = now;
    toast(`高心率提醒：当前心率 ${hr} bpm（已达阈值 ${threshold}）`, 4200);
    if ("Notification" in window && Notification.permission === "granted") {
      try {
        new Notification("小米手环 · 高心率提醒", { body: `当前实时心率 ${hr} bpm，超过设定阈值 ${threshold} bpm` });
      } catch (_) {}
    }
  }

  // ────────────────────────── workouts (monthly 2-col grid + expandable full-width bar)
  const SPORT_META = {
    outdoor_running: { name: "户外跑步", color: "#ff6b1a", kind: "distance" },
    indoor_running: { name: "室内跑步", color: "#ff7f32", kind: "distance" },
    running: { name: "跑步", color: "#ff6b1a", kind: "distance" },
    outdoor_walking: { name: "户外健走", color: "#0e9f8d", kind: "distance" },
    indoor_walking: { name: "室内健走", color: "#14b8a6", kind: "distance" },
    walking: { name: "健走", color: "#0e9f8d", kind: "distance" },
    outdoor_hiking: { name: "户外徒步", color: "#16a34a", kind: "distance" },
    outdoor_riding: { name: "户外骑行", color: "#2563eb", kind: "riding" },
    indoor_riding: { name: "室内骑行", color: "#3b82f6", kind: "riding" },
    cycling: { name: "骑行", color: "#2563eb", kind: "riding" },
    rope_skipping: { name: "跳绳", color: "#8b5cf6", kind: "skip" },
    free_training: { name: "自由训练", color: "#ec4899", kind: "general" },
    strength_training: { name: "力量训练", color: "#db2777", kind: "general" },
    swimming: { name: "游泳", color: "#0284c7", kind: "distance" },
    badminton: { name: "羽毛球", color: "#d97706", kind: "general" },
    basketball: { name: "篮球", color: "#ea580c", kind: "general" },
    yoga: { name: "瑜伽", color: "#9333ea", kind: "general" },
  };
  const WEEKDAYS_CN = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

  function sportMeta(w) {
    return SPORT_META[w.key] || SPORT_META[w.category] || { name: w.key || "运动训练", color: "#ff6b1a", kind: "general" };
  }
  function fmtSecDur(sec) {
    sec = Math.round(Number(sec) || 0);
    if (sec <= 0) return "--";
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    if (h > 0) return `${h}时${m}分`;
    if (m > 0) return `${m}分${s ? s + "秒" : ""}`;
    return `${s}秒`;
  }
  function fmtPace(secPerKm) {
    const s = Math.round(Number(secPerKm) || 0);
    if (s <= 0 || s > 3600) return "--";
    return `${Math.floor(s / 60)}'${String(s % 60).padStart(2, "0")}"`;
  }
  function sportIconSvg(kind) {
    if (kind === "skip") {
      return `<svg viewBox="0 0 24 24" fill="none"><path d="M5 17c0-6 3-11 7-11s7 5 7 11" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><circle cx="12" cy="11" r="2" fill="currentColor"/><path d="M5 17v2M19 17v2" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>`;
    }
    if (kind === "riding") {
      return `<svg viewBox="0 0 24 24" fill="none"><circle cx="6.5" cy="16" r="3.2" stroke="currentColor" stroke-width="1.8"/><circle cx="17.5" cy="16" r="3.2" stroke="currentColor" stroke-width="1.8"/><path d="M6.5 16 10.5 9.5h4l3 6.5M10.5 9.5l2 6.5h-6" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
    }
    if (kind === "distance") {
      return `<svg viewBox="0 0 24 24" fill="none"><circle cx="14.5" cy="5" r="2" fill="currentColor"/><path d="M12 9 9.2 11.4l3 2.3-1.3 5.3M12 9l3.2 1.4 2.6-1M9.2 11.4 6 12.6M10.5 14.8 6.8 18.6" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
    }
    return `<svg viewBox="0 0 24 24" fill="none"><path d="M13 3 5.5 13h5.5l-1 8L18.5 11H13l0-8Z" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"/></svg>`;
  }

  function buildWorkoutMetrics(w, meta) {
    const ms = [];
    if (meta.kind === "distance") {
      if (w.distance > 0) ms.push(["距离", (w.distance / 1000).toFixed(2), "公里"]);
      if (w.avgPace) ms.push(["平均配速", fmtPace(w.avgPace), "/km"]);
      if (w.steps > 0) ms.push(["步数", fmt(w.steps), "步"]);
      if (w.calories > 0) ms.push(["活动消耗", fmt(w.calories), "千卡"]);
      if (w.avgHr) ms.push(["平均心率", `${w.avgHr}${w.maxHr ? "/" + w.maxHr : ""}`, "bpm"]);
      if (w.avgCadence) ms.push(["步频", fmt(w.avgCadence), "步/分"]);
      if (w.riseHeight > 0) ms.push(["累计爬升", fmt(w.riseHeight), "米"]);
    } else if (meta.kind === "riding") {
      if (w.distance > 0) ms.push(["骑行距离", (w.distance / 1000).toFixed(2), "公里"]);
      if (w.avgSpeed) ms.push(["平均速度", w.avgSpeed.toFixed(1), "km/h"]);
      if (w.calories > 0) ms.push(["活动消耗", fmt(w.calories), "千卡"]);
      if (w.avgHr) ms.push(["平均心率", `${w.avgHr}${w.maxHr ? "/" + w.maxHr : ""}`, "bpm"]);
      if (w.riseHeight > 0) ms.push(["累计爬升", fmt(w.riseHeight), "米"]);
    } else if (meta.kind === "skip") {
      if (w.skipCount) ms.push(["跳绳总数", fmt(w.skipCount), "次"]);
      if (w.avgSkipFreq) ms.push(["平均频次", fmt(w.avgSkipFreq), "次/分"]);
      if (w.bestSkipFreq) ms.push(["最高频次", fmt(w.bestSkipFreq), "次/分"]);
      if (w.calories > 0) ms.push(["活动消耗", fmt(w.calories), "千卡"]);
      if (w.avgHr) ms.push(["平均心率", `${w.avgHr}${w.maxHr ? "/" + w.maxHr : ""}`, "bpm"]);
      if (w.stumbleTimes != null) ms.push(["绊绳次数", fmt(w.stumbleTimes), "次"]);
    } else {
      if (w.calories > 0) ms.push(["活动消耗", fmt(w.calories), "千卡"]);
      if (w.avgHr) ms.push(["平均心率", `${w.avgHr}${w.maxHr ? "/" + w.maxHr : ""}`, "bpm"]);
      if (w.trainEffect) ms.push(["训练效果", w.trainEffect.toFixed(1), ""]);
    }
    if (w.trainLoad && ms.length < 6) ms.push(["训练负荷", fmt(w.trainLoad), ""]);
    if (w.recoverTime && ms.length < 6) ms.push(["恢复时间", fmt(w.recoverTime), "小时"]);
    return ms.slice(0, 6);
  }

  const WORKOUT_KIND_LABELS = {
    run: "跑步", walk: "健走", bike: "骑行", swim: "游泳",
    rope: "跳绳", gym: "健身", yoga: "瑜伽", ball: "球类",
    hike: "登山", dance: "舞蹈", other: "其他",
  };

  function renderWorkouts(health) {
    const grid = $("workoutMonthGrid"), fBar = $("woFilterBar"), sBar = $("woSummaryBar");
    if (!grid) return;
    const allList = Array.isArray(health?.workouts) ? health.workouts : [];
    const key = JSON.stringify([allList.length, allList[0]?.id, expandedWorkoutMonth, workoutKindFilter]);
    if (key === lastWorkoutsKey) return;
    lastWorkoutsKey = key;

    if (!allList.length) {
      if (fBar) fBar.hidden = true;
      if (sBar) sBar.hidden = true;
      $("workoutsSub").textContent = "按月份浏览运动与训练详情";
      grid.innerHTML = `<div class="m-empty">暂无云端运动记录<br>点击右上角「同步」拉取运动与训练数据</div>`;
      return;
    }

    // 运动类型筛选胶囊
    const kindCounts = new Map();
    for (const w of allList) {
      const k = sportMeta(w).kind || "other";
      kindCounts.set(k, (kindCounts.get(k) || 0) + 1);
    }
    if (workoutKindFilter !== "all" && !kindCounts.has(workoutKindFilter)) {
      workoutKindFilter = "all";
    }
    if (fBar) {
      const kinds = Array.from(kindCounts.entries()).sort((a, b) => b[1] - a[1]);
      if (kinds.length > 1) {
        fBar.hidden = false;
        fBar.innerHTML = [
          `<button class="wo-f-pill${workoutKindFilter === "all" ? " active" : ""}" data-kind="all" type="button">全部 (${allList.length})</button>`,
          ...kinds.map(([k, cnt]) =>
            `<button class="wo-f-pill${workoutKindFilter === k ? " active" : ""}" data-kind="${k}" type="button">${WORKOUT_KIND_LABELS[k] || "其他"} (${cnt})</button>`
          ),
        ].join("");
        fBar.querySelectorAll(".wo-f-pill").forEach((btn) => {
          btn.addEventListener("click", () => {
            workoutKindFilter = btn.dataset.kind || "all";
            lastWorkoutsKey = "";
            renderWorkouts(state.health || {});
          });
        });
      } else {
        fBar.hidden = true;
      }
    }

    const list = workoutKindFilter === "all" ? allList : allList.filter((w) => (sportMeta(w).kind || "other") === workoutKindFilter);

    const byMonth = new Map();
    for (const w of list) {
      const ym = w.month || (w.date ? w.date.slice(0, 7) : "");
      if (!ym) continue;
      if (!byMonth.has(ym)) byMonth.set(ym, []);
      byMonth.get(ym).push(w);
    }
    const months = Array.from(byMonth.keys()).sort((a, b) => b.localeCompare(a));
    if (expandedWorkoutMonth && !byMonth.has(expandedWorkoutMonth)) {
      expandedWorkoutMonth = null;
    }

    // 汇总条（展开某月时统计该月，否则统计当前筛选全部）
    const sumScope = expandedWorkoutMonth ? (byMonth.get(expandedWorkoutMonth) || []) : list;
    if (sBar) {
      const sumDur = sumScope.reduce((a, w) => a + Number(w.duration || 0), 0);
      const sumCal = sumScope.reduce((a, w) => a + Number(w.calories || 0), 0);
      const sumDistM = sumScope.reduce((a, w) => a + Number(w.distance || 0), 0);
      const scopeTag = expandedWorkoutMonth ? `${expandedWorkoutMonth.slice(5).replace(/^0/, "")}月` : "累计";
      sBar.hidden = false;
      sBar.innerHTML = `
        <div class="wo-sum-item"><small>${scopeTag}次数</small><b>${fmt(sumScope.length)}<em>次</em></b></div>
        <div class="wo-sum-item"><small>总时长</small><b>${(sumDur / 3600).toFixed(1)}<em>小时</em></b></div>
        <div class="wo-sum-item"><small>总消耗</small><b>${fmt(sumCal)}<em>千卡</em></b></div>
        <div class="wo-sum-item"><small>总里程</small><b>${(sumDistM / 1000).toFixed(1)}<em>公里</em></b></div>
      `;
    }

    $("workoutsSub").textContent = `共 ${months.length} 个有运动月份 · ${list.length} 次记录`;

    const renderTile = (ym, items, isExpanded) => {
      const [yy, mm] = ym.split("-");
      const mNum = Number(mm);
      const totDur = items.reduce((a, w) => a + Number(w.duration || 0), 0);
      const totCal = items.reduce((a, w) => a + Number(w.calories || 0), 0);
      const colors = Array.from(new Set(items.map((w) => sportMeta(w).color))).slice(0, 5);
      if (isExpanded) {
        return `
          <button class="m-tile expanded" data-ym="${ym}" type="button">
            <div class="m-exp-left">
              <span class="m-year">${yy}年</span>
              <span class="m-month">${mNum}月</span>
            </div>
            <div class="m-exp-mid">${items.length}次 · ${fmtSecDur(totDur)} · ${fmt(totCal)}千卡</div>
            <span class="m-exp-close">收起 ⌃</span>
          </button>`;
      }
      return `
        <button class="m-tile" data-ym="${ym}" type="button">
          <div class="m-tile-top">
            <div>
              <div class="m-year">${yy}年</div>
              <div class="m-month">${mNum}月</div>
            </div>
            <span class="m-count">${items.length} 次</span>
          </div>
          <div class="m-stats">
            <div class="m-stats-row"><span>总时长</span><b>${fmtSecDur(totDur)}</b></div>
            <div class="m-stats-row"><span>总消耗</span><b>${fmt(totCal)} 千卡</b></div>
            <div class="m-dots">${colors.map((c) => `<i style="background:${c}"></i>`).join("")}</div>
          </div>
        </button>`;
    };

    const renderDaysPanel = (items) => {
      const byDay = new Map();
      for (const w of items) {
        if (!w.date) continue;
        if (!byDay.has(w.date)) byDay.set(w.date, []);
        byDay.get(w.date).push(w);
      }
      const days = Array.from(byDay.keys()).sort((a, b) => b.localeCompare(a));
      const zCols = [
        ["warmUp", "热身", "#60a5fa"],
        ["fatBurn", "燃脂", "#10b981"],
        ["aerobic", "有氧", "#f59e0b"],
        ["anaerobic", "无氧", "#f97316"],
        ["extreme", "极限", "#ef4444"],
      ];
      return `<div class="m-days-panel">${days.map((dStr) => {
        const dItems = byDay.get(dStr);
        const dtObj = new Date(dStr + "T00:00:00");
        const wd = WEEKDAYS_CN[dtObj.getDay()] || "";
        const [, mm, dd] = dStr.split("-");
        const dayCal = dItems.reduce((a, w) => a + Number(w.calories || 0), 0);
        const cardsHtml = dItems.map((w) => {
          const meta = sportMeta(w);
          const metrics = buildWorkoutMetrics(w, meta);
          let zoneHtml = "";
          if (w.hrZones) {
            const zSum = zCols.reduce((a, [k]) => a + Number(w.hrZones[k] || 0), 0);
            if (zSum > 0) {
              const segs = zCols.filter(([k]) => Number(w.hrZones[k] || 0) > 0);
              zoneHtml = `
                <div class="wo-zones">
                  <div class="wo-z-bar">${segs.map(([k, , col]) => `<span style="width:${(w.hrZones[k] / zSum * 100).toFixed(1)}%;background:${col}"></span>`).join("")}</div>
                  <div class="wo-z-leg">${segs.map(([k, lab, col]) => `<span><i style="background:${col}"></i>${lab} ${Math.max(1, Math.round(w.hrZones[k] / 60))}分</span>`).join("")}</div>
                </div>`;
            }
          }
          return `
            <article class="wo-card">
              <div class="wo-head">
                <span class="wo-ico" style="background:${meta.color}">${sportIconSvg(meta.kind)}</span>
                <div class="wo-title">
                  <b>${meta.name}</b>
                  <span>${w.startStr || "--:--"} – ${w.endStr || "--:--"}</span>
                </div>
                <span class="wo-dur">${fmtSecDur(w.duration)}</span>
              </div>
              <div class="wo-metrics">
                ${metrics.map(([lab, val, unit]) => `<div class="wo-m"><small>${lab}</small><b>${val}${unit ? `<em>${unit}</em>` : ""}</b></div>`).join("")}
              </div>
              ${zoneHtml}
            </article>`;
        }).join("");
        return `
          <div class="wo-day">
            <div class="wo-day-head">
              <span>${Number(mm)}月${Number(dd)}日 · ${wd}</span>
              <small>${dItems.length} 项 · ${fmt(dayCal)} 千卡</small>
            </div>
            ${cardsHtml}
          </div>`;
      }).join("")}</div>`;
    };

    let html = "";
    if (expandedWorkoutMonth) {
      html += renderTile(expandedWorkoutMonth, byMonth.get(expandedWorkoutMonth), true);
      html += renderDaysPanel(byMonth.get(expandedWorkoutMonth));
      const others = months.filter((m) => m !== expandedWorkoutMonth);
      if (others.length) {
        html += `<div class="m-other-sep">其他月份</div>`;
        html += others.map((ym) => renderTile(ym, byMonth.get(ym), false)).join("");
      }
    } else {
      html = months.map((ym) => renderTile(ym, byMonth.get(ym), false)).join("");
    }
    grid.innerHTML = html;
    grid.querySelectorAll(".m-tile").forEach((el) => {
      el.addEventListener("click", () => {
        const ym = el.dataset.ym;
        expandedWorkoutMonth = expandedWorkoutMonth === ym ? null : ym;
        lastWorkoutsKey = "";
        renderWorkouts(state.health || {});
        if (expandedWorkoutMonth) window.scrollTo({ top: 0, behavior: "smooth" });
      });
    });
  }

  // ────────────────────────── relatives (Today view + 7-day Trends view)
  function renderRelatives(health) {
    const list = Array.isArray(health?.relatives) ? health.relatives : [];
    const key = JSON.stringify([list.length, list.map((r) => [r.id, r.updatedAt]), selectedRelId, relViewMode]);
    if (key === lastRelKey) return;
    lastRelKey = key;

    const toolbar = $("relToolbar"), emptyBox = $("relEmptyBox"), todayBox = $("relTodayBox"), trendsBox = $("relTrendsBox");
    if (!toolbar || !emptyBox || !todayBox || !trendsBox) return;
    if (!list.length) {
      $("relSub").textContent = "查看亲友今日状态与近 7 天趋势";
      toolbar.hidden = true;
      emptyBox.hidden = false;
      todayBox.hidden = true;
      trendsBox.hidden = true;
      return;
    }

    if (!selectedRelId || !list.some((r) => r.id === selectedRelId)) {
      selectedRelId = list[0].id;
    }
    const rel = list.find((r) => r.id === selectedRelId) || list[0];
    $("relSub").textContent = `共 ${list.length} 位亲友 · 当前查看：${rel.name}`;
    toolbar.hidden = false;
    emptyBox.hidden = true;

    const picker = $("relPicker");
    picker.innerHTML = list.map((r) =>
      `<button class="rel-chip${r.id === rel.id ? " active" : ""}" data-rel-id="${escHtml(r.id)}" type="button">${escHtml(r.name)}</button>`
    ).join("");
    picker.querySelectorAll(".rel-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectedRelId = btn.dataset.relId || "";
        lastRelKey = "";
        renderRelatives(state.health || {});
      });
    });

    const isTrends = relViewMode === "trends";
    todayBox.hidden = isTrends;
    trendsBox.hidden = !isTrends;
    const goal = Number(rel.stepGoal || 8000);
    const today = rel.today || {};

    if (!isTrends) {
      // 1) Hero card
      const steps = Number(today.steps || 0);
      const p = Math.max(0, Math.min(1, steps / Math.max(1, goal)));
      $("relHeroTitle").textContent = `${rel.name} · 今日活动`;
      $("relHeroSync").textContent = `云端 · ${rel.todayKey ? rel.todayKey.slice(5) : ""}`;
      const rRing = $("relStepsRing");
      rRing.style.setProperty("--ring-base", "rgba(255, 255, 255, .09)");
      rRing.style.setProperty("--ring-grad", "conic-gradient(from 0deg, #ffd180 0deg, #ffb15c 145deg, #ff7223 360deg)");
      rRing.style.setProperty("--p", p.toFixed(4));
      $("relStepsNum").textContent = fmt(steps);
      $("relGoalNum").textContent = fmt(goal);
      $("relStepsLeft").textContent = steps >= goal ? "今日目标已达成 ✓" : `还差 ${fmt(Math.max(0, goal - steps))} 步`;
      const rBar = $("relHeroBar");
      rBar.style.setProperty("--bar-grad", "linear-gradient(90deg, #ffd180 0%, #ff9f4a 45%, #ff6b1a 100%)");
      rBar.style.width = `${(p * 100).toFixed(2)}%`;
      $("relCalNum").textContent = fmt(today.activeCalories || 0);
      const distM = Number(today.distance || (steps > 0 ? Math.round(steps * 0.68) : 0));
      $("relDistNum").textContent = (distM / 1000).toFixed(1);
      $("relIntNum").textContent = today.intensityMin != null ? fmt(today.intensityMin) : "--";

      // 2) Heart Rate
      const hr = rel.latestHr ?? today.hrAvg ?? null;
      $("relHrNum").textContent = hr != null ? String(hr) : "--";
      $("relHrRange").textContent = (today.hrMin && today.hrMax) ? `区间 ${today.hrMin}–${today.hrMax} bpm` : "今日心率";
      const extraParts = [];
      if (today.hrAvg) extraParts.push(`均值 ${today.hrAvg}`);
      if (today.hrResting) extraParts.push(`静息 ${today.hrResting}`);
      $("relHrExtra").textContent = extraParts.join(" · ");
      $("relHrNote").textContent = hr != null
        ? `云端记录${rel.latestHrTime ? ` · 最近测量 ${rel.latestHrTime}` : ""}`
        : "今日暂无心率记录";

      // 3) SpO2
      const spo2 = today.spo2Avg ?? rel.sleep?.avg_spo2 ?? null;
      const latestSpo2 = today.spo2Latest ?? null;
      $("relSpo2").textContent = spo2 != null ? String(spo2) : "--";
      if (latestSpo2 != null) {
        $("relSpo2Cur").textContent = String(latestSpo2);
        $("relSpo2CurPill").hidden = false;
      } else {
        $("relSpo2CurPill").hidden = true;
      }
      const dispS = latestSpo2 ?? spo2;
      const sPin = $("relSpo2Pin"), sTag = $("relSpo2Tag");
      if (dispS != null) {
        const pct = Math.max(2, Math.min(98, ((dispS - 85) / 15) * 100));
        sPin.style.left = `${pct.toFixed(1)}%`; sPin.hidden = false;
        if (dispS >= 95) { sTag.textContent = "正常"; sTag.dataset.level = "ok"; }
        else if (dispS >= 90) { sTag.textContent = "留意"; sTag.dataset.level = "warn"; }
        else { sTag.textContent = "偏低"; sTag.dataset.level = "low"; }
      } else {
        sPin.hidden = true; sTag.textContent = "SpO2"; delete sTag.dataset.level;
      }
      $("relSpo2Range").textContent = (today.spo2Min != null && today.spo2Max != null) ? `区间 ${today.spo2Min}% – ${today.spo2Max}%` : (spo2 != null ? "夜间睡眠均值" : "暂无数据");
      $("relSpo2Latest").textContent = latestSpo2 != null ? `最近测量 ${latestSpo2}%${today.spo2LatestTime ? " (" + today.spo2LatestTime + ")" : ""}` : "";

      // 4) Sleep
      const slp = rel.sleep;
      const hasSlp = !!slp && Number(slp.total) > 0;
      $("relSleepCard").dataset.state = hasSlp ? "has" : "empty";
      if (!hasSlp) {
        $("relSleepSub").textContent = "暂无记录";
        $("relSleepTotal").textContent = "--";
        $("relSleepTimes").textContent = "--:--–--:--";
        $("relSleepBar").innerHTML = "";
        $("relSleepLegend").innerHTML = "";
      } else {
        $("relSleepSub").textContent = slp.quality > 0 ? `评分 ${slp.quality}` : "夜间睡眠";
        $("relSleepTotal").textContent = fmtMinutesShort(slp.total);
        $("relSleepTimes").textContent = `${slp.startStr || "--:--"}–${slp.endStr || "--:--"}`;
        const segs = ["deep", "light", "rem", "awake"].map((k) => ({ key: k, mins: Number(slp[k] || 0) })).filter((x) => x.mins > 0);
        const totM = segs.reduce((a, b) => a + b.mins, 0) || 1;
        $("relSleepBar").innerHTML = segs.map((x) => `<span style="width:${(x.mins / totM * 100).toFixed(2)}%;background:${SLEEP_COLORS[x.key]}"></span>`).join("");
        $("relSleepLegend").innerHTML = ["deep", "light", "rem"].filter((k) => Number(slp[k] || 0) > 0).map((k) =>
          `<span><i style="background:${SLEEP_COLORS[k]}"></i>${SLEEP_NAMES[k]} <b>${fmtMinutesShort(slp[k])}</b></span>`
        ).join("");
      }
    } else {
      // 7-day Trends
      const daily = rel.daily || {};
      const dates7 = Object.keys(daily).sort().slice(-7);
      const reached = dates7.filter((d) => Number(daily[d]?.steps || 0) >= goal).length;
      $("relSumGoalDays").textContent = dates7.length ? `${reached}/${dates7.length} 天` : "--";
      $("relSumGoalSub").textContent = `目标 ${fmt(goal)} 步`;
      const stepPts = dates7.map((d) => ({ date: d, val: Number(daily[d]?.steps || 0) })).filter((p) => p.val > 0);
      const calPts = dates7.map((d) => ({ date: d, val: Number(daily[d]?.activeCalories || 0) })).filter((p) => p.val > 0);
      $("relSumAvgSteps").textContent = stepPts.length ? fmt(Math.round(stepPts.reduce((a, p) => a + p.val, 0) / stepPts.length)) : "--";
      $("relSumAvgCal").textContent = calPts.length ? `日均 ${fmt(Math.round(calPts.reduce((a, p) => a + p.val, 0) / calPts.length))} 千卡` : "近7天";
      const slpList = (rel.sleepHistory || []).slice(0, 7);
      const bedMins = slpList.filter((s) => s.startStr && Number(s.total || 0) >= 120).map((s) => {
        const [hh, mm] = s.startStr.split(":").map(Number);
        let m = hh * 60 + mm; if (m < 720) m += 1440; return m;
      });
      if (bedMins.length) {
        const avgM = Math.round(bedMins.reduce((a, b) => a + b, 0) / bedMins.length) % 1440;
        $("relSumBedtime").textContent = `${String(Math.floor(avgM / 60)).padStart(2, "0")}:${String(avgM % 60).padStart(2, "0")}`;
        $("relSumBedSub").textContent = `近 ${bedMins.length} 晚主睡眠`;
      } else {
        $("relSumBedtime").textContent = "--:--";
        $("relSumBedSub").textContent = "近7晚";
      }

      renderLineChart($("relStepsChart"), stepPts, { color: "#ff6b1a", fill: "rgba(255,107,26,.11)", goal, unit: " 步", fmtVal: (v) => (v >= 10000 ? (v / 1000).toFixed(1) + "k" : fmt(v)), emptyText: "近 7 天暂无步数数据" });
      $("relStepsFoot").textContent = stepPts.length ? `最高 ${fmt(Math.max(...stepPts.map((p) => p.val)))} 步` : "";

      renderLineChart($("relCalChart"), calPts, { color: "#e58a2e", fill: "rgba(229,138,46,.12)", unit: " 千卡", emptyText: "近 7 天暂无消耗数据" });
      $("relCalFoot").textContent = calPts.length ? `最高 ${fmt(Math.max(...calPts.map((p) => p.val)))} 千卡` : "";

      // Stacked 7d Sleep bars
      const slpEl = $("relSleepChart");
      const slpAsc = [...slpList].reverse();
      if (!slpAsc.length) {
        slpEl.innerHTML = `<div class="chart-empty">近 7 天暂无睡眠数据</div>`;
        $("relSleepFoot").textContent = "";
      } else {
        const W = 360, H = 148, padL = 14, padR = 14, padT = 22, padB = 26;
        const maxM = Math.max(480, ...slpAsc.map((s) => Number(s.total || 0)));
        const slot = (W - padL - padR) / slpAsc.length;
        const bw = Math.min(26, slot * 0.56);
        let svg = "";
        slpAsc.forEach((s, i) => {
          const cx = padL + slot * (i + 0.5);
          let y = H - padB;
          const drawSeg = (mins, col) => {
            if (!mins) return;
            const h = (mins / maxM) * (H - padT - padB);
            y -= h;
            svg += `<rect x="${(cx - bw / 2).toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="2" fill="${col}"/>`;
          };
          drawSeg(Number(s.deep || 0), SLEEP_COLORS.deep);
          drawSeg(Number(s.light || 0), SLEEP_COLORS.light);
          drawSeg(Number(s.rem || 0), SLEEP_COLORS.rem);
          svg += `<text x="${cx.toFixed(1)}" y="${Math.max(12, y - 5).toFixed(1)}" text-anchor="middle" font-size="9.5" font-weight="600" fill="#4b443d">${(Number(s.total || 0) / 60).toFixed(1)}h</text>`;
          svg += `<text x="${cx.toFixed(1)}" y="${H - 9}" text-anchor="middle" font-size="9.5" fill="#7c7064">${(s.dateStr || "").slice(5)}</text>`;
        });
        slpEl.innerHTML = `<svg viewBox="0 0 ${W} ${H}">${svg}</svg>`;
        const avgS = Math.round(slpAsc.reduce((a, s) => a + Number(s.total || 0), 0) / slpAsc.length);
        $("relSleepFoot").textContent = `近 ${slpAsc.length} 晚平均睡眠 ${fmtMinutesShort(avgS)}`;
      }

      const spo2Pts = dates7.map((d) => ({ date: d, val: Number(daily[d]?.spo2Avg || 0) })).filter((p) => p.val > 0);
      renderLineChart($("relSpo2Chart"), spo2Pts, { color: "#0e9f8d", fill: "rgba(14,159,141,.11)", minFloor: 88, unit: "%", fmtVal: (v) => v + "%", emptyText: "近 7 天暂无血氧数据" });
      $("relSpo2Foot").textContent = spo2Pts.length ? `7天均值 ${Math.round(spo2Pts.reduce((a, p) => a + p.val, 0) / spo2Pts.length)}%` : "";
    }
  }

  // ────────────────────────── render
  function render(s) {
    state = s;
    const dev = s.device || {}, rt = s.realtime || {}, sets = s.settings || FALLBACK_STATE.settings;
    const cfg = s.config || FALLBACK_STATE.config;
    const goal = Number(sets.stepGoal || 8000);
    const connected = !!s.connected, busy = !!s.busy;

    // header status
    const isCloud = !connected && s.source === "cloud";
    const pill = $("statusPill");
    const pstate = busy ? "busy" : connected ? "live" : isCloud ? "cloud" : "cache";
    pill.dataset.state = pstate;
    const batt = Number(dev.battery || 0);
    const battSuffix = batt > 0 ? ` · ${batt}%` : "";
    $("statusText").textContent = busy ? (s.busyLabel || "处理中…") : connected ? `已连接${battSuffix}` : (s.reconnecting ? "重连中…" : isCloud ? "云端" : "缓存数据");
    const stDisc = $("stDisconnect"), stConn = $("stConnect"), stPairM = $("stPair");
    if (stDisc) stDisc.hidden = !connected;
    if (stConn) stConn.hidden = connected;
    if (stPairM) stPairM.hidden = connected;
    const statusMenuEl = $("statusMenu");
    if (statusMenuEl) statusMenuEl.dataset.mode = connected ? "online" : "offline";
    $("stHeadTitle").textContent = connected ? `手环已连接${battSuffix}` : (isCloud ? "云端同步模式" : "手环未连接");
    $("stHeadSub").textContent = connected ? (s.streaming ? "实时流正在推送" : "已连接 · 可开启实时流") : (s.reconnecting ? "正在后台尝试自动重连…" : isCloud ? "每 3 分钟从小米云端同步今日数据" : "当前显示的是缓存数据");
    if (busy && statusMenuOpen) setStatusMenu(false);
    // 同步类耗时操作期间保持底部 toast 常驻，直到同步彻底完成再提示完成并自动消失
    if (busy && /同步/.test(s.busyLabel || "")) {
      toast(s.busyLabel, 0);
    } else if (!busy && stickySyncToast) {
      toast("同步完成 ✓", 2200);
    }

    // home numbers：支持「暖金（默认）」与「色环（三圈青→蓝→紫→红）」两套活动卡片主题
    const steps = Number(rt.steps || 0);
    const todayH = s.health?.today || null;
    const ratio = Math.max(0, steps / Math.max(1, goal));
    const heroTheme = sets.heroTheme === "spectrum" ? "spectrum" : "gold";
    document.querySelectorAll("#themeMenu .theme-opt").forEach((b) => {
      b.classList.toggle("active", b.dataset.heroTheme === heroTheme);
    });
    const heroCard = document.querySelector(".hero");
    if (heroCard) heroCard.dataset.theme = heroTheme;
    const ringEl = $("stepsRing");
    const barEl = $("heroBar");

    if (heroTheme === "gold") {
      const pGold = Math.max(0, Math.min(1, ratio));
      if (heroCard) {
        heroCard.style.setProperty("--glow-rgb", "255, 130, 45");
        heroCard.style.setProperty("--glow-sec-rgb", "255, 176, 96");
      }
      ringEl.style.setProperty("--ring-base", "rgba(255, 255, 255, .09)");
      ringEl.style.setProperty("--ring-grad", "conic-gradient(from 0deg, #ffd180 0deg, #ffb15c 145deg, #ff7223 360deg)");
      ringEl.style.setProperty("--p", pGold.toFixed(4));
      barEl.parentElement?.style.setProperty("--bar-base", "rgba(255, 255, 255, .10)");
      barEl.style.setProperty("--bar-grad", "linear-gradient(90deg, #ffd180 0%, #ff9f4a 45%, #ff6b1a 100%)");
      barEl.style.setProperty("--p", pGold.toFixed(4));
      barEl.style.width = `${(pGold * 100).toFixed(2)}%`;
      $("stepsLeft").textContent = steps >= goal ? "今日目标已达成 ✓" : `还差 ${fmt(Math.max(0, goal - steps))} 步`;
    } else {
      const lap = ratio <= 1 ? 1 : ratio <= 2 ? 2 : 3;
      const lapP = lap === 1 ? ratio : lap === 2 ? (ratio - 1) : Math.min(1, ratio - 2);
      const lap1Ring = "conic-gradient(from 0deg, #00e5ff 0deg, #00c4ff 165deg, #2979ff 360deg)";
      const lap2Ring = "conic-gradient(from 0deg, #2979ff 0deg, #5b5cf6 180deg, #7c3aed 360deg)";
      const lap3Ring = "conic-gradient(from 0deg, #7c3aed 0deg, #e11d48 200deg, #ff1744 360deg)";
      const ringBase = lap === 1 ? "rgba(255, 255, 255, .09)" : lap === 2 ? lap1Ring : lap2Ring;
      const ringGrad = lap === 1 ? lap1Ring : lap === 2 ? lap2Ring : lap3Ring;
      const barBase = lap === 1 ? "rgba(255, 255, 255, .10)"
        : lap === 2 ? "linear-gradient(90deg, rgba(0,229,255,.45), rgba(41,121,255,.48))"
        : "linear-gradient(90deg, rgba(41,121,255,.45), rgba(124,58,237,.50))";

      const specStops = [
        [0.000, [0, 229, 255]],
        [0.333, [41, 121, 255]],
        [0.667, [124, 58, 237]],
        [1.000, [255, 23, 68]],
      ];
      const sampleSpec = (t) => {
        const x = Math.max(0, Math.min(1, t));
        for (let i = 1; i < specStops.length; i++) {
          const [p0, c0] = specStops[i - 1], [p1, c1] = specStops[i];
          if (x <= p1) {
            const k = (x - p0) / Math.max(1e-6, p1 - p0);
            return [
              Math.round(c0[0] + (c1[0] - c0[0]) * k),
              Math.round(c0[1] + (c1[1] - c0[1]) * k),
              Math.round(c0[2] + (c1[2] - c0[2]) * k),
            ].join(", ");
          }
        }
        return "255, 23, 68";
      };
      const totalT = Math.min(1, ratio / 3);
      const curRgb = sampleSpec(totalT);
      const barStart = lap === 1 ? "#00e5ff" : lap === 2 ? "#2979ff" : "#7c3aed";
      const barGrad = `linear-gradient(90deg, ${barStart} 0%, rgb(${curRgb}) 100%)`;
      if (heroCard) {
        heroCard.style.setProperty("--glow-rgb", curRgb);
        heroCard.style.setProperty("--glow-sec-rgb", sampleSpec(Math.max(0, totalT - 0.22)));
      }
      ringEl.style.setProperty("--ring-base", ringBase);
      ringEl.style.setProperty("--ring-grad", ringGrad);
      ringEl.style.setProperty("--p", lapP.toFixed(4));
      barEl.parentElement?.style.setProperty("--bar-base", barBase);
      barEl.style.setProperty("--bar-grad", barGrad);
      barEl.style.setProperty("--p", lapP.toFixed(4));
      barEl.style.width = `${(lapP * 100).toFixed(2)}%`;
      if (ratio >= 3) {
        $("stepsLeft").textContent = "达成 3 倍目标 · 满环 ✓";
      } else if (ratio >= 2) {
        $("stepsLeft").textContent = `已达 2 倍目标 · 第3圈 ${Math.round(lapP * 100)}%`;
      } else if (ratio >= 1) {
        $("stepsLeft").textContent = lapP > 0.02 && ratio > 1 ? `已达成 · 第2圈 ${Math.round(lapP * 100)}%` : "今日目标已达成 ✓";
      } else {
        $("stepsLeft").textContent = `还差 ${fmt(Math.max(0, goal - steps))} 步`;
      }
    }
    $("stepsNum").textContent = fmt(steps);
    $("goalNum").textContent = fmt(goal);
    $("caloriesNum").textContent = fmt(rt.calories);
    // 步行距离：校验步幅合理性（0.55–1.0m/步），避免云端旧 distance 与实时新步数错位
    let distM = Number(todayH?.distance || 0);
    const refSteps = Number(todayH?.steps || 0);
    if (steps > 0) {
      const stride = (distM > 0 && refSteps > 0) ? (distM / refSteps) : 0;
      if (stride >= 0.55 && stride <= 1.0) {
        distM = steps > refSteps ? Math.round(steps * stride) : distM;
      } else {
        distM = Math.round(steps * 0.68);
      }
    }
    $("distanceNum").textContent = (distM / 1000).toFixed(1);
    const intensityMin = todayH?.intensityMin;
    $("intensityNum").textContent = intensityMin != null ? fmt(intensityMin) : "--";
    // 低电量系统提醒（30 分钟冷却）
    const lowBattTh = Number(sets.lowBatteryAlert || 0);
    if (connected && batt > 0 && lowBattTh > 0 && batt <= lowBattTh) {
      const nowMs = Date.now();
      if (nowMs - lastLowBattAlertAt > 1800000) {
        lastLowBattAlertAt = nowMs;
        toast(`手环电量偏低：当前 ${batt}%，请及时充电`, 4200);
        if ("Notification" in window && Notification.permission === "granted") {
          try { new Notification("小米手环 · 低电量提醒", { body: `当前手环电量仅剩 ${batt}%，请及时充电` }); } catch (_) {}
        }
      }
    }

    const hr = rt.heartRate;
    const hasHr = typeof hr === "number" && hr > 10;
    $("hrNum").textContent = hasHr ? String(hr) : "--";
    const streaming = !!s.streaming;
    const hrBusy = busy && /心率|实时流/.test(s.busyLabel || "");
    if (streaming && hasHr && !busy) {
      const key = String(hr) + "|" + String(rt.lastRealtimeAt || rt.hrTime || "");
      if (key !== lastHrSeen) { lastHrSeen = key; lastHrChangeAt = new Date(); }
      checkHrAlert(hr, Number(sets.hrAlertMax || 0), streaming);
    } else if (!streaming) {
      lastHrSeen = null; lastHrChangeAt = null;
    }
    const hrWhenEl = $("hrWhen");
    hrWhenEl.textContent = streaming ? "实时流" : (connected ? (hrBusy ? "开启中…" : "已连接") : (isCloud ? "云端" : "缓存"));
    hrWhenEl.classList.toggle("live", streaming);
    const hrNote = $("hrNote");
    if (hrBusy) hrNote.textContent = "正在开启实时统计流…";
    else if (streaming) hrNote.textContent = hasHr ? `实时流推送中 · 最近心率 ${lastHrChangeAt ? fmtClock(lastHrChangeAt) : (rt.hrTime || "刚刚")}` : "实时流运行中，等待手环推送心率（约 15 秒）";
    else if (connected) hrNote.textContent = hasHr ? `最近测量 ${rt.hrTime || "--:--"} · 点「开启实时流」持续更新` : "点「开启实时流」开始持续测量";
    else if (isCloud) hrNote.textContent = hasHr ? `云端同步 · 最近心率 ${rt.hrTime || s.lastSync}（每3分钟刷新）` : "云端同步中，等待今日心率数据";
    else hrNote.textContent = hasHr ? `最近一次实时测量（${rt.hrTime || s.lastSync}）` : "连接后测量实时心率";
    sparkline(s.hrHistory || (hasHr ? [{ t: rt.hrTime || "", v: hr }] : []));

    $("heroSync").textContent = `${connected ? "实时" : isCloud ? "云端" : "缓存"} · ${s.lastSync || "--:--"}`;

    // spo2 & sleep & trends
    const latestSlp = (s.health && s.health.sleep) || s.sleep || null;
    renderSpo2(s.health?.today || null, latestSlp);
    renderSleep(latestSlp);
    renderTrends(s.health || {}, goal);
    renderWorkouts(s.health || {});
    renderRelatives(s.health || {});

    // buttons
    const c2 = $("btnConnect2");
    if (c2) {
      c2.textContent = connected ? "断开连接" : (busy ? "连接中…" : "连接手环");
      c2.classList.toggle("is-live", connected);
      c2.disabled = !connected && busy;
    }
    const homeActions = $("homeActions");
    if (homeActions) homeActions.style.display = connected ? "" : "none";
    const hrLabel = hrBusy ? "处理中…" : streaming ? "停止实时流" : "开启实时流";
    for (const id of ["btnHr", "btnHr2"]) { const b = $(id); if (!b) continue; b.textContent = hrLabel; b.disabled = !connected || busy; }
    for (const id of ["btnTime2", "btnFindBand"]) { const b = $(id); if (!b) continue; b.disabled = !connected || busy; }
    const healthBusy = busy && /健康|睡眠/.test(s.busyLabel || "");
    const btnHHome = $("btnHealthHome");
    if (btnHHome) { btnHHome.textContent = healthBusy ? "同步中…" : "同步健康数据"; btnHHome.disabled = busy; }
    const btnH2 = $("btnHealth2");
    if (btnH2) {
      btnH2.textContent = healthBusy ? (s.busyLabel || "正在同步健康数据…") : connected ? "同步健康数据（睡眠 / 步数 / 心率）" : "同步睡眠数据（来自小米云端）";
      btnH2.disabled = busy;
    }
    const btnSleepRef = $("btnSleepRefresh");
    if (btnSleepRef) btnSleepRef.disabled = busy;

    // device view
    const devName = dev.name || "Xiaomi Smart Band";
    $("deviceHeroName").textContent = devName;
    $("deviceAddr").textContent = dev.address || cfg.address || "未配置 MAC 地址（请在下方配置）";
    $("specName").textContent = devName;
    $("specModel").textContent = dev.model || "—";
    $("specFw").textContent = dev.firmware || "—";
    $("specSn").textContent = dev.serial || "—";
    $("specBatt").textContent = `${fmt(dev.battery ?? 0)}%`;
    $("specSync").textContent = `${s.lastSync || "--:--"}${s.timeSynced ? " · 时间已同步" : ""}`;
    const ds = $("deviceState");
    ds.dataset.state = pstate;
    $("deviceStateText").textContent = busy ? (s.busyLabel || "处理中…") : connected ? (streaming ? "已连接 · 实时流运行中" : "已连接 · 实时读取") : (s.reconnecting ? "断开 · 自动重连中…" : "未连接 · 显示缓存数据");

    // Xiaomi cloud login card & trends banner
    const cloud = s.cloud || { loggedIn: false, uid: "", qrState: "idle", qrHint: "", qrVer: 0 };
    const cloudCard = $("cloudCard");
    if (cloudCard) {
      cloudCard.dataset.logged = cloud.loggedIn ? "true" : "false";
      $("cloudTag").textContent = cloud.loggedIn ? "已登录" : "未登录";
      const qrActive = cloud.qrState === "loading" || cloud.qrState === "ready" || cloud.qrState === "syncing";
      if (cloud.qrHint && (qrActive || cloud.qrState === "error")) {
        $("cloudSub").textContent = cloud.qrHint;
      } else if (cloud.loggedIn) {
        $("cloudSub").textContent = `已登录小米账号（UID ${cloud.uid || "已绑定"}）· 可同步 30 天云端历史`;
      } else {
        $("cloudSub").textContent = "未登录 · 扫码登录后可同步 30 天历史并自动获取手环密钥";
      }
      const qrBox = $("qrBox");
      if (cloud.qrState === "ready" && cloud.qrVer > 0) {
        qrBox.hidden = false;
        if (cloud.qrVer !== lastQrVerShown) {
          lastQrVerShown = cloud.qrVer;
          $("qrImg").src = `/api/cloud/qr.png?v=${cloud.qrVer}&t=${Date.now()}`;
        }
        $("qrHint").textContent = cloud.qrHint || "请用手机扫码并确认登录";
      } else {
        qrBox.hidden = true;
      }
      $("btnQrLogin").textContent = qrActive ? (cloud.qrState === "ready" ? "刷新二维码" : "正在处理…") : (cloud.loggedIn ? "重新扫码登录" : "扫码登录小米账号");
      $("btnQrLogin").disabled = cloud.qrState === "loading" || cloud.qrState === "syncing";
      $("btnQrCancel").hidden = !qrActive;
      $("btnCloudLogout").hidden = !cloud.loggedIn || qrActive;
    }
    const trendsBanner = $("trendsCloudBanner");
    if (trendsBanner) trendsBanner.hidden = !!cloud.loggedIn;

    // Tauri 桌面无边框窗口控制栏（浏览器访问时自动隐藏）
    const isDesktop = !!s.tauriDesktop;
    document.body.classList.toggle("tauri-desktop", isDesktop);
    const winBar = $("winBar");
    if (winBar) winBar.hidden = !isDesktop;
    const appVerEl = $("appVer");
    if (appVerEl && s.appVersion) {
      appVerEl.textContent = "v" + String(s.appVersion).replace(/^v/i, "");
    }

    // 桌面心率浮窗控件同步
    const ovOn = !!sets.overlayEnabled;
    const ovTop = sets.overlayAlwaysOnTop !== false;
    const ovCt = !!sets.overlayClickThrough;
    const ovTheme = sets.overlayTheme === "moon" ? "moon" : "dark";
    const qBtn = $("btnOverlayQuick");
    if (qBtn) {
      qBtn.classList.toggle("active", ovOn);
      qBtn.textContent = ovOn ? "浮窗已开" : "浮窗";
    }
    if ($("setOverlayEnabled")) $("setOverlayEnabled").checked = ovOn;
    if ($("setOverlayTop")) $("setOverlayTop").checked = ovTop;
    if ($("setOverlayClickThrough")) $("setOverlayClickThrough").checked = ovCt;
    const ovSeg = $("overlayThemeSeg");
    if (ovSeg) {
      ovSeg.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.theme === ovTheme));
    }

    // hydrate settings & config inputs once so we don't clobber typing
    if (!settingsHydrated && s.settings) {
      settingsHydrated = true;
      if ($("setTransport")) $("setTransport").value = sets.transport || "spp";
      $("setStepGoal").value = String(goal);
      if ($("setAutoStart")) $("setAutoStart").checked = !!sets.autoStart;
      $("setAutoSyncTime").checked = !!sets.autoSyncTime;
      $("setAutoReconnect").checked = !!sets.autoReconnect;
      $("setHrAlert").value = String(sets.hrAlertMax || 0);
      if ($("setLowBatt")) $("setLowBatt").value = String(sets.lowBatteryAlert ?? 20);
    }
    $("cfgBadge").textContent = cfg.hasKey && cfg.address ? "已配置" : "需配置";
    if (!configHydrated && s.config) {
      configHydrated = true;
      $("cfgAddr").value = cfg.address || "";
      if (cfg.keyPreview) $("cfgKey").placeholder = `已配置 (${cfg.keyPreview})，留空不修改`;
    }

    renderLog(s.log || [], false);
  }

  // ────────────────────────── networking
  async function poll() {
    try {
      const r = await fetch("/api/state", { cache: "no-store" });
      if (!r.ok) throw new Error("bad status " + r.status);
      render(await r.json());
    } catch (_) {
      if (!pollTimer) render(FALLBACK_STATE);
    }
  }

  async function post(path, okMsg, bodyObj = {}) {
    try {
      const r = await fetch(path, { method: "POST", headers: apiHeaders(true), body: JSON.stringify(bodyObj) });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || j.ok === false) throw new Error(j.error || ("HTTP " + r.status));
      if (okMsg) toast(okMsg);
      poll();
      return j;
    } catch (e) {
      toast(`操作失败：${e.message || e}`, 3200);
      return null;
    }
  }

  function openExternalUrl(url) {
    if (!url) return;
    if (state.tauriDesktop) {
      fetch("/api/open-url", { method: "POST", headers: apiHeaders(true), body: JSON.stringify({ url }) }).catch(() => {});
    } else {
      window.open(url, "_blank", "noopener,noreferrer");
    }
  }

  async function checkAppUpdate(interactive = false) {
    const badge = $("updBadge"), sub = $("updSub"), dot = $("verUpdDot");
    if (interactive && badge) badge.textContent = "检查中…";
    try {
      const r = await fetch(`/api/check-update${interactive ? "?force=1" : ""}`, { cache: "no-store" });
      const j = await r.json();
      latestUpdateInfo = j;
      if (!j.ok) {
        if (interactive) {
          if (badge) badge.textContent = "检查失败";
          toast("检查更新失败，请稍后重试");
        }
        return;
      }
      if (j.hasUpdate) {
        if (dot) dot.hidden = false;
        if (badge) { badge.textContent = `新版本 v${j.latest}`; badge.classList.add("has-new"); }
        if (sub) sub.textContent = `当前 v${j.current} → 可更新至 v${j.latest}（点击前往下载）`;
        const verEl = $("appVer");
        if (verEl && j.url) { verEl.href = j.url; verEl.title = `发现新版本 v${j.latest}，点击前往下载`; }
        if (interactive) {
          toast(`发现新版本 v${j.latest}，正在打开发布页…`, 3000);
          openExternalUrl(j.url || "https://github.com/wysl/miband_in_PC/releases");
        }
      } else {
        if (dot) dot.hidden = true;
        if (badge) { badge.textContent = `v${j.current} 最新`; badge.classList.remove("has-new"); }
        if (sub) sub.textContent = `已是最新版本（v${j.current}）`;
        if (interactive) toast(`当前已是最新版本 v${j.current}`);
      }
    } catch (_) {
      if (interactive) {
        if (badge) badge.textContent = "重试";
        toast("检查更新失败，请检查网络连接");
      }
    }
  }

  function bindActions() {
    const syncHealth = () => {
      if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); return; }
      toast(state.connected ? "正在同步手环与云端近 30 天健康数据…" : "正在同步小米云端近 30 天历史数据…", 3000);
      post("/api/sync-health", null, { days: 30 });
    };
    const bindSeg = (id, setter) => {
      const seg = $(id);
      if (!seg) return;
      seg.querySelectorAll(".seg-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          const days = Number(btn.dataset.days || 7);
          setter(days);
          seg.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
          lastTrendsKey = "";
          renderTrends(state.health || {}, Number(state.settings?.stepGoal || 8000));
        });
      });
    };
    bindSeg("stepsRangeSeg", (d) => { stepsRangeDays = d; });
    bindSeg("calRangeSeg", (d) => { calRangeDays = d; });
    bindSeg("rhrRangeSeg", (d) => { rhrRangeDays = d; });
    bindSeg("spo2RangeSeg", (d) => { spo2RangeDays = d; });
    bindSeg("zoneRangeSeg", (d) => { zoneRangeDays = d; });
    const connect = () => {
      if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); return; }
      if (state.connected) post("/api/disconnect", "正在断开…");
      else { toast("正在直接重连（不会删除配对）", 3200); post("/api/connect"); }
    };
    $("btnConnect2")?.addEventListener("click", connect);
    for (const id of ["btnHr", "btnHr2"]) {
      $(id)?.addEventListener("click", () => {
        if (state.busy) { toast(state.busyLabel || "正在处理中"); return; }
        if (state.streaming) { toast("已停止实时流", 1800); post("/api/stop-stream"); return; }
        toast("已开启持续实时流：约 15 秒出心率，之后持续推送…", 3200);
        post("/api/heartbeat");
      });
    }
    $("btnTime2")?.addEventListener("click", () => post("/api/sync-time", "已发送时间同步命令"));
    $("btnFindBand")?.addEventListener("click", () => post("/api/find-band", "已发送查找手环指令（手环将震动）", { start: true }));
    for (const id of ["btnHealthHome", "btnHealth2", "btnSleepRefresh", "btnTrendsSync"]) {
      $(id)?.addEventListener("click", syncHealth);
    }
    $("btnSyncRelatives")?.addEventListener("click", () => {
      if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); return; }
      toast("正在同步亲友当日与近 7 天健康数据…", 0);
      post("/api/sync-relatives");
    });
    const relSeg = $("relModeSeg");
    if (relSeg) {
      relSeg.querySelectorAll(".seg-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          relViewMode = btn.dataset.relMode === "trends" ? "trends" : "today";
          relSeg.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
          lastRelKey = "";
          renderRelatives(state.health || {});
        });
      });
    }
    const woBtn = $("woSyncBtn"), woWrap = $("woSyncWrap"), woMenu = $("woSyncMenu");
    if (woBtn && woWrap && woMenu) {
      const setWoOpen = (open) => {
        woMenu.hidden = !open;
        woWrap.classList.toggle("open", open);
        woBtn.setAttribute("aria-expanded", open ? "true" : "false");
      };
      woBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); setWoOpen(false); return; }
        setWoOpen(woMenu.hidden);
      });
      woMenu.addEventListener("click", (e) => e.stopPropagation());
      woMenu.querySelectorAll(".wo-sync-opt").forEach((opt) => {
        opt.addEventListener("click", () => {
          const scope = opt.dataset.woScope || "month";
          setWoOpen(false);
          if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); return; }
          const hints = {
            month: "正在同步本月运动记录…",
            year: "正在同步今年运动记录…",
            past: "正在慢速节流同步往年运动记录（2020–去年），请稍候约 15 秒…",
          };
          toast(hints[scope] || "正在同步运动记录…", 0);
          post("/api/sync-workouts", null, { scope });
        });
      });
      document.addEventListener("click", (e) => { if (!woMenu.hidden && !woWrap.contains(e.target)) setWoOpen(false); });
      document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !woMenu.hidden) setWoOpen(false); });
    }
    $("trendsCloudBanner")?.addEventListener("click", () => {
      switchTab("device");
      $("cloudCard")?.scrollIntoView({ behavior: "smooth", block: "center" });
    });
    $("btnQrLogin")?.addEventListener("click", () => {
      toast("正在向小米服务器申请登录二维码…", 2600);
      post("/api/cloud/qr-start");
    });
    $("btnQrCancel")?.addEventListener("click", () => post("/api/cloud/qr-cancel", "已取消扫码登录"));
    $("btnCloudLogout")?.addEventListener("click", () => {
      if (!confirm("确定退出小米账号吗？退出后将删除本地 token.json，无法同步云端历史。")) return;
      post("/api/cloud/logout", "已退出小米账号");
    });
    $("btnRepair")?.addEventListener("click", () => {
      if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); return; }
      toast("新连接 / 重新匹配：删除旧配对 → 手环屏幕点“允许” → 连接", 4000);
      post("/api/repair");
    });

    // 目标步数快捷修改
    $("btnGoalEdit")?.addEventListener("click", async () => {
      const cur = state.settings?.stepGoal || 8000;
      const val = prompt("请输入每日步数目标（1,000 – 100,000）：", String(cur));
      if (val == null) return;
      const n = Number(val.trim());
      if (!Number.isFinite(n) || n < 1000 || n > 100000) { toast("请输入 1,000 到 100,000 之间的数字"); return; }
      const res = await post("/api/settings", `每日步数目标已更新为 ${fmt(Math.round(n))} 步`, { stepGoal: Math.round(n) });
      if (res) $("setStepGoal").value = String(Math.round(n));
    });

    // 桌面心率浮窗控制
    let popupWin = null;
    const applyOverlay = async (patch, msg) => {
      const res = await post("/api/overlay", msg, patch);
      if (res && !res.native && "enabled" in patch) {
        if (patch.enabled) {
          popupWin = window.open("/overlay.html", "miband-overlay", "width=216,height=92,popup=yes");
        } else if (popupWin && !popupWin.closed) {
          popupWin.close();
          popupWin = null;
        }
      }
    };
    $("btnOverlayQuick")?.addEventListener("click", () => {
      const next = !state.settings?.overlayEnabled;
      applyOverlay({ enabled: next }, next ? "已开启桌面心率浮窗（可鼠标拖拽位置）" : "已关闭桌面心率浮窗");
    });
    $("setOverlayEnabled")?.addEventListener("change", (e) => {
      const next = !!e.target.checked;
      applyOverlay({ enabled: next }, next ? "已开启桌面心率浮窗" : "已关闭桌面心率浮窗");
    });
    $("setOverlayTop")?.addEventListener("change", (e) => {
      const next = !!e.target.checked;
      applyOverlay({ alwaysOnTop: next }, next ? "浮窗已设为总在其他窗口之前" : "已取消浮窗置顶");
    });
    $("setOverlayClickThrough")?.addEventListener("change", (e) => {
      const next = !!e.target.checked;
      applyOverlay({ clickThrough: next }, next ? "浮窗已锁定鼠标穿透（游戏防误触）" : "已解锁浮窗鼠标交互（可拖拽）");
    });
    $("overlayThemeSeg")?.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const theme = btn.dataset.theme === "moon" ? "moon" : "dark";
        applyOverlay({ theme }, theme === "moon" ? "浮窗底色已切换为月白色（5% 透明）" : "浮窗底色已切换为黑底色（5% 透明）");
      });
    });

    // 趋势分类筛选
    $("trendsCatPills")?.querySelectorAll(".cat-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        const cat = btn.dataset.cat || "all";
        $("trendsCatPills").querySelectorAll(".cat-pill").forEach((b) => b.classList.toggle("active", b === btn));
        document.querySelectorAll("#view-trends .chart-card").forEach((card) => {
          const match = cat === "all" || card.dataset.cat === cat;
          card.classList.toggle("cat-hidden", !match);
        });
      });
    });

    // 偏好设置：全部改为修改即自动保存
    const saveInstantSetting = async (patch, msg) => {
      if ((patch.hrAlertMax > 0 || patch.lowBatteryAlert > 0) && "Notification" in window && Notification.permission === "default") {
        try { await Notification.requestPermission(); } catch (_) {}
      }
      await post("/api/settings", msg, patch);
    };
    $("setTransport")?.addEventListener("change", (e) => saveInstantSetting({ transport: e.target.value }, "连接通道已更新"));
    $("setAutoStart")?.addEventListener("change", (e) => saveInstantSetting({ autoStart: e.target.checked }, e.target.checked ? "已开启开机静默自启" : "已关闭开机自启"));
    $("setAutoSyncTime")?.addEventListener("change", (e) => saveInstantSetting({ autoSyncTime: e.target.checked }, e.target.checked ? "已开启连接后自动对时" : "已关闭自动对时"));
    $("setAutoReconnect")?.addEventListener("change", (e) => saveInstantSetting({ autoReconnect: e.target.checked }, e.target.checked ? "已开启断线自动重连" : "已关闭断线自动重连"));
    $("setStepGoal")?.addEventListener("change", (e) => {
      const n = Number(e.target.value || 8000);
      if (n >= 1000 && n <= 100000) saveInstantSetting({ stepGoal: Math.round(n) }, `每日步数目标已设为 ${fmt(Math.round(n))} 步`);
    });
    $("setHrAlert")?.addEventListener("change", (e) => {
      const n = Math.max(0, Math.min(220, Number(e.target.value || 0)));
      saveInstantSetting({ hrAlertMax: Math.round(n) }, n > 0 ? `高心率提醒已设为 ${Math.round(n)} bpm` : "已关闭高心率提醒");
    });
    $("setLowBatt")?.addEventListener("change", (e) => {
      const n = Math.max(0, Math.min(50, Number(e.target.value || 0)));
      saveInstantSetting({ lowBatteryAlert: Math.round(n) }, n > 0 ? `低电量提醒已设为 ${Math.round(n)}%` : "已关闭低电量提醒");
    });

    // BLE 扫描
    $("btnScanBle")?.addEventListener("click", async () => {
      const btn = $("btnScanBle"), st = $("scanStatus"), list = $("scanList");
      btn.disabled = true; st.textContent = "扫描中…"; list.hidden = true;
      const res = await post("/api/scan", null, { seconds: 5 });
      btn.disabled = false;
      if (!res || !Array.isArray(res.devices)) { st.textContent = "扫描失败"; return; }
      st.textContent = `发现 ${res.devices.length} 台`;
      list.innerHTML = res.devices.map((d) =>
        `<button class="scan-item" type="button" data-addr="${escHtml(d.address)}" data-name="${escHtml(d.name)}">
          <span><b>${escHtml(d.name)}${d.isXiaomi ? " · 小米" : ""}</b><small>${escHtml(d.address)}</small></span>
          <span class="mini">${d.rssi} dBm</span>
        </button>`
      ).join("") || '<div class="mini">未发现蓝牙设备</div>';
      list.hidden = false;
      list.querySelectorAll(".scan-item").forEach((el) => {
        el.addEventListener("click", () => {
          $("cfgAddr").value = el.dataset.addr || "";
          toast(`已填入地址 ${el.dataset.addr}`);
        });
      });
    });

    // 保存设备配置
    $("btnSaveConfig")?.addEventListener("click", async () => {
      const address = $("cfgAddr").value.trim();
      const authKey = $("cfgKey").value.trim();
      const phoneId = $("cfgPhoneId").value.trim();
      const res = await post("/api/config", "设备配置已保存", { address, authKey, phoneId });
      if (res) {
        $("cfgKey").value = "";
        if (res.config?.keyPreview) $("cfgKey").placeholder = `已配置 (${res.config.keyPreview})，留空不修改`;
      }
    });
  }

  function setStatusMenu(open) {
    statusMenuOpen = !!open;
    const menu = $("statusMenu"), wrap = $("statusWrap"), pill = $("statusPill");
    if (menu) menu.hidden = !statusMenuOpen;
    if (wrap) wrap.classList.toggle("open", statusMenuOpen);
    if (pill) pill.setAttribute("aria-expanded", statusMenuOpen ? "true" : "false");
  }

  function bindStatusMenu() {
    const pill = $("statusPill"), wrap = $("statusWrap"), menu = $("statusMenu");
    if (!pill || !wrap || !menu) return;
    pill.addEventListener("click", (e) => {
      e.stopPropagation();
      if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); setStatusMenu(false); return; }
      setStatusMenu(!statusMenuOpen);
    });
    menu.addEventListener("click", (e) => e.stopPropagation());
    $("stDisconnect")?.addEventListener("click", () => {
      setStatusMenu(false);
      if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); return; }
      toast("正在断开连接…", 1800); post("/api/disconnect");
    });
    $("stConnect")?.addEventListener("click", () => {
      setStatusMenu(false);
      if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); return; }
      toast("开始连接：直接重连已配对的手环（不会删除配对）", 3400); post("/api/connect");
    });
    $("stPair")?.addEventListener("click", () => {
      setStatusMenu(false);
      if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); return; }
      toast("新连接 / 重新匹配：删除旧配对 → 手环屏幕点“允许” → 连接", 4000); post("/api/repair");
    });
    document.addEventListener("click", (e) => { if (statusMenuOpen && !wrap.contains(e.target)) setStatusMenu(false); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && statusMenuOpen) setStatusMenu(false); });
  }

  function switchTab(name) {
    document.body.dataset.tab = name;
    const activeTab = name === "log" ? "device" : name;
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === activeTab));
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.dataset.view === name));
    window.scrollTo({ top: 0, behavior: "instant" });
    if (name === "log") { logPinnedBottom = true; const box = $("logBox"); if (box) box.scrollTop = box.scrollHeight; }
    if (name === "relatives" && state.cloud?.loggedIn && !state.busy) {
      const rels = Array.isArray(state.health?.relatives) ? state.health.relatives : [];
      const newestTs = rels.reduce((m, r) => Math.max(m, Number(r.updatedAt || 0)), 0);
      const nowSec = Math.floor(Date.now() / 1000);
      if ((newestTs === 0 || nowSec - newestTs > 600) && (nowSec - lastRelAutoSyncAt > 60)) {
        lastRelAutoSyncAt = nowSec;
        post("/api/sync-relatives");
      }
    }
  }

  function bindTabs() {
    document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => switchTab(t.dataset.tab)));
    $("btnOpenLog")?.addEventListener("click", () => switchTab("log"));
    $("btnLogBack")?.addEventListener("click", () => switchTab("device"));
    $("btnCheckUpdate")?.addEventListener("click", () => {
      if (latestUpdateInfo?.hasUpdate && latestUpdateInfo.url) {
        openExternalUrl(latestUpdateInfo.url);
      } else {
        checkAppUpdate(true);
      }
    });
    const box = $("logBox");
    if (box) box.addEventListener("scroll", () => {
      logPinnedBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 28;
    });
    $("btnLogBottom")?.addEventListener("click", () => { logPinnedBottom = true; box.scrollTop = box.scrollHeight; });
    $("btnLogCopy")?.addEventListener("click", async () => {
      const text = (state.log || []).map((l) => l.t || "").join("\n");
      if (!text) { toast("暂无日志可复制"); return; }
      try {
        await navigator.clipboard.writeText(text);
        toast("已复制全部运行日志到剪贴板");
      } catch (_) {
        toast("复制失败，请手动选中复制");
      }
    });
    $("btnLogClear")?.addEventListener("click", () => post("/api/log/clear", "运行日志已清空"));
  }

  function bindThemeMenu() {
    const btn = $("greetBtn"), wrap = $("greetWrap"), menu = $("themeMenu");
    if (!btn || !wrap || !menu) return;
    const setOpen = (open) => {
      menu.hidden = !open;
      wrap.classList.toggle("open", open);
      btn.setAttribute("aria-expanded", open ? "true" : "false");
    };
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      setOpen(menu.hidden);
    });
    menu.addEventListener("click", (e) => e.stopPropagation());
    menu.querySelectorAll(".theme-opt").forEach((opt) => {
      opt.addEventListener("click", () => {
        const heroTheme = opt.dataset.heroTheme === "spectrum" ? "spectrum" : "gold";
        setOpen(false);
        post("/api/settings", `已切换主题：${heroTheme === "gold" ? "暖金" : "色环"}`, { heroTheme });
      });
    });
    document.addEventListener("click", (e) => { if (!menu.hidden && !wrap.contains(e.target)) setOpen(false); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !menu.hidden) setOpen(false); });
  }

  function bindWindowControls() {
    const startDrag = (e) => {
      if (e.button !== 0 || !state.tauriDesktop) return;
      if (e.target.closest("button, a, input, select, textarea, [role='button'], .status-wrap, .greet-wrap, .wo-sync-wrap")) return;
      e.preventDefault();
      fetch("/api/window/drag", { method: "POST", headers: apiHeaders(false) }).catch(() => {});
    };
    $("winDrag")?.addEventListener("mousedown", startDrag);
    document.querySelectorAll(".hello").forEach((el) => el.addEventListener("mousedown", startDrag));
    $("winMin")?.addEventListener("click", () => {
      fetch("/api/window/minimize", { method: "POST", headers: apiHeaders(false) }).catch(() => {});
    });
    $("winClose")?.addEventListener("click", () => {
      fetch("/api/window/close", { method: "POST", headers: apiHeaders(false) }).catch(() => {});
    });
    document.querySelectorAll("#appFooterMeta a").forEach((a) => {
      a.addEventListener("click", (e) => {
        if (!state.tauriDesktop) return;
        e.preventDefault();
        openExternalUrl(a.href);
      });
    });
  }

  // ────────────────────────── boot
  document.body.dataset.tab = "home";
  renderClock();
  setInterval(renderClock, 20000);
  render(FALLBACK_STATE);
  bindActions();
  bindTabs();
  bindStatusMenu();
  bindThemeMenu();
  bindSparkHover();
  bindWindowControls();

  const isFile = location.protocol === "file:";
  if (!isFile) {
    poll();
    setTimeout(() => checkAppUpdate(false), 4500);
    if (window.EventSource) {
      const es = new EventSource("/api/events");
      es.onmessage = (ev) => {
        try { render(JSON.parse(ev.data)); } catch (_) {}
      };
    } else {
      pollTimer = setInterval(poll, 1000);
    }
  } else {
    toast("预览模式：未连接本地服务，显示缓存数据", 3600);
  }
})();
