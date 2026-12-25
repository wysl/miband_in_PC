/* 小米手环 PC 伴侣前端：纯原生 JS，无外部依赖 */
(() => {
  "use strict";
  const GOAL = 8000;
  const $ = (id) => document.getElementById(id);
  const fmt = (n) => Number(n ?? 0).toLocaleString("en-US");

  // 仅当以 file:// 打开或后端不可用时使用（设计预览/离线查看）
  const FALLBACK_STATE = {
    connected: false, busy: false, busyLabel: "", streaming: false, source: "cache", lastSync: "--:--", timeSynced: false,
    device: { name: "Xiaomi Smart Band 11", model: "—", firmware: "—", serial: "—", battery: 0, batteryState: 0 },
    realtime: { steps: 0, calories: 0, standingHours: 0, heartRate: null, hrTime: "" },
    hrHistory: [],
    log: [
      { t: "预览模式：未连接后端，显示本地缓存", level: "warn" },
    ],
  };

  let state = FALLBACK_STATE;
  let lastLogCount = -1;
  let logPinnedBottom = true;
  let toastTimer = 0;
  let pollTimer = 0;
  let statusMenuOpen = false;
  let lastSparkKey = "";
  let lastHrSeen = null;
  let lastHrChangeAt = null;

  function fmtClock(d) {
    const p = (n) => String(n).padStart(2, "0");
    return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  }

  // ────────────────────────── helpers
  function toast(msg, ms = 2600) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), ms);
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
    const smalls = document.querySelectorAll(".band .screen small");
    smalls.forEach((s) => (s.textContent = `${weeks[now.getDay()].slice(2)} ${now.getDate()}`));
  }

  function sparkline(history) {
    const key = JSON.stringify(history || []);
    if (key === lastSparkKey) return;
    lastSparkKey = key;
    const line = $("hrLine");
    const area = $("hrArea");
    if (!line) return;
    const rawCount = (history || []).length;
    if (rawCount <= 1) {
      // 只有一个样本时画一条淡淡的待补全虚线，不伪造曲线
      line.setAttribute("d", "M 4 24 L 176 24");
      line.style.strokeDasharray = "2 7";
      line.style.opacity = ".5";
      area.setAttribute("d", "");
      return;
    }
    line.style.strokeDasharray = "";
    line.style.opacity = "";
    let vals = history.map((v) => Number(v)).filter((v) => Number.isFinite(v));
    if (!vals.length) vals = [0, 0];
    const W = 180, H = 38, padX = 2, padY = 7;
    const min = Math.min(...vals), max = Math.max(...vals);
    const span = Math.max(1, max - min);
    const pts = vals.map((v, i) => {
      const x = padX + (i * (W - padX * 2)) / (vals.length - 1);
      const y = max === min ? H * 0.55 : padY + (1 - (v - min) / span) * (H - padY * 2);
      return [x, y];
    });
    // 简单的平滑曲线（Catmull-Rom 风格二次贝塞尔近似）
    let d = `M ${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
    for (let i = 1; i < pts.length; i++) {
      const p0 = pts[i - 1], p1 = pts[i];
      const cx = (p0[0] + p1[0]) / 2;
      d += ` C ${cx.toFixed(1)} ${p0[1].toFixed(1)}, ${cx.toFixed(1)} ${p1[1].toFixed(1)}, ${p1[0].toFixed(1)} ${p1[1].toFixed(1)}`;
    }
    line.setAttribute("d", d);
    area.setAttribute("d", `${d} L ${W - padX} ${H} L ${padX} ${H} Z`);
  }

  function renderLog(log, force) {
    const box = $("logBox");
    if (!box) return;
    const arr = log || [];
    const stamp = arr.length + ":" + (arr.length ? arr[arr.length - 1].t : "");
    if (!force && stamp === box.dataset.stamp) return;
    box.dataset.stamp = stamp;
    if (!arr.length) {
      box.innerHTML = '<div class="log-empty">暂无运行日志。点击「连接手环」后，这里会实时显示协议流程。</div>';
      lastLogCount = 0;
      return;
    }
    box.innerHTML = arr.map((l) => {
      const esc = String(l.t ?? "").replace(/[<>&]/g, (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;" }[c]));
      return `<div class="log-line ${l.level || "info"}">${esc}</div>`;
    }).join("");
    lastLogCount = arr.length;
    if (logPinnedBottom) box.scrollTop = box.scrollHeight;
  }

  // ────────────────────────── sleep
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

  function renderSleep(slp) {
    const card = $("sleepCard");
    if (!card) return;
    const connected = !!state.connected;
    const has = !!slp && (Number(slp.total) > 0 || (Array.isArray(slp.stages) && slp.stages.length > 0) || Number(slp.light) > 0 || Number(slp.deep) > 0 || Number(slp.rem) > 0);
    card.dataset.state = has ? "has" : "empty";
    if (!has) {
      $("sleepSub").textContent = connected ? "尚未同步 · 点击下方「同步健康数据」读取手环里的睡眠" : "连接手环后可同步夜间数据";
      $("sleepTag").textContent = "待同步";
      return;
    }
    $("sleepSub").textContent = `${slp.dateStr ? slp.dateStr + " · " : ""}${slp.originLabel || "手环记录"}${slp.quality != null && slp.quality >= 0 ? " · 睡眠质量 " + slp.quality : ""}`;
    $("sleepTag").textContent = slp.origin === "cloud" ? "云端" : "手环";
    $("sleepTotal").textContent = fmtMinutes(slp.total);
    $("sleepTimes").textContent = `${slp.startStr || "--:--"} – ${slp.endStr || "--:--"}`;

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
    const legendParts = ["deep", "light", "rem", "awake"]
      .filter((k) => Number(dur[k]) > 0)
      .map((k) => `<span><i class="sd" style="background:${SLEEP_COLORS[k]}"></i>${SLEEP_NAMES[k]} <b>${fmtMinutesShort(dur[k])}</b></span>`);
    if (slp.avg_hr) legendParts.push(`<span><i class="sd" style="background:#ff8f8f"></i>平均心率 <b>${slp.avg_hr} bpm</b></span>`);
    if (slp.avg_spo2) legendParts.push(`<span><i class="sd" style="background:#59b6ff"></i>平均血氧 <b>${slp.avg_spo2}%</b></span>`);
    $("sleepLegend").innerHTML = legendParts.join("");
  }

  // ────────────────────────── render
  function render(s) {
    state = s;
    const dev = s.device || {}, rt = s.realtime || {};
    const connected = !!s.connected, busy = !!s.busy;

    // header status
    const pill = $("statusPill");
    const pstate = busy ? "busy" : connected ? "live" : "cache";
    pill.dataset.state = pstate;
    $("statusText").textContent = busy ? (s.busyLabel || "处理中…") : connected ? "已连接" : "缓存数据";
    const stDisc = $("stDisconnect"), stConn = $("stConnect"), stPairM = $("stPair");
    if (stDisc) stDisc.hidden = !connected;
    if (stConn) stConn.hidden = connected;
    if (stPairM) stPairM.hidden = connected;
    const statusMenuEl = $("statusMenu");
    if (statusMenuEl) statusMenuEl.dataset.mode = connected ? "online" : "offline";
    const stHeadTitle = $("stHeadTitle"), stHeadSub = $("stHeadSub");
    if (stHeadTitle) stHeadTitle.textContent = connected ? "手环已连接" : "手环未连接";
    if (stHeadSub) stHeadSub.textContent = connected ? (s.streaming ? "实时流正在推送" : "已连接 · 可开启实时流") : "当前显示的是缓存数据";
    if (busy && statusMenuOpen) setStatusMenu(false);

    // home numbers
    const steps = Number(rt.steps || 0);
    const p = Math.max(0, Math.min(1, steps / GOAL));
    $("stepsRing").style.setProperty("--p", p.toFixed(4));
    $("stepsNum").textContent = fmt(steps);
    $("heroBar").style.width = (p * 100).toFixed(1) + "%";
    $("stepsLeft").textContent = steps >= GOAL ? "今日目标已达成 ✓" : `还差 ${fmt(Math.max(0, GOAL - steps))} 步`;
    $("caloriesNum").textContent = fmt(rt.calories);
    $("batteryNum").textContent = fmt(dev.battery ?? 0);
    $("standNum").textContent = fmt(rt.standingHours);

    const hr = rt.heartRate;
    const hasHr = typeof hr === "number" && hr > 10;
    $("hrNum").textContent = hasHr ? String(hr) : "--";
    const streaming = !!s.streaming;
    const hrBusy = busy && /心率|实时流/.test(s.busyLabel || "");
    // 心率变化很快时，记录界面最近一次看到新值的时间（秒级），让刷新感跟手环一致
    if (streaming && hasHr && !busy) {
      const key = String(hr) + "|" + String(rt.hrTime || "");
      if (key !== lastHrSeen) { lastHrSeen = key; lastHrChangeAt = new Date(); }
    } else if (!streaming) {
      lastHrSeen = null; lastHrChangeAt = null;
    }
    const hrWhenEl = $("hrWhen");
    hrWhenEl.textContent = streaming ? "实时流" : (connected ? (hrBusy ? "开启中…" : "已连接") : "缓存");
    hrWhenEl.classList.toggle("live", streaming);
    const hrNote = $("hrNote");
    if (hrBusy) hrNote.textContent = "正在开启实时统计流…";
    else if (streaming) hrNote.textContent = hasHr ? `实时流推送中 · 最近心率 ${lastHrChangeAt ? fmtClock(lastHrChangeAt) : (rt.hrTime || "刚刚")}` : "实时流运行中，等待手环推送心率（约 15 秒）";
    else if (connected) hrNote.textContent = hasHr ? `最近测量 ${rt.hrTime || "--:--"} · 点「开启实时流」持续更新` : "点「开启实时流」开始持续测量";
    else hrNote.textContent = hasHr ? `最近一次实时测量（${rt.hrTime || s.lastSync}）` : "连接后测量实时心率";
    sparkline(s.hrHistory || (hasHr ? [hr] : []));

    $("heroSync").textContent = `${connected ? "实时" : "缓存"} · ${s.lastSync || "--:--"}`;

    // buttons
    const setBtn = (id, text) => { const b = $(id); if (b) b.textContent = text; };
    const connectLabel = connected ? "断开连接" : (busy ? "连接中…" : "连接手环");
    for (const id of ["btnConnect", "btnConnect2"]) {
      const b = $(id); if (!b) continue;
      b.textContent = connectLabel;
      b.classList.toggle("is-live", connected);
      if (!connected) b.disabled = busy;
    }
    // 首页底部只保留实时流/同步时间；连接相关操作已移到右上角状态下拉菜单
    const homeActions = $("homeActions");
    if (homeActions) homeActions.style.display = connected ? "" : "none";
    for (const id of ["btnHr", "btnTime"]) { const b = $(id); if (b) b.style.display = connected ? "" : "none"; }
    const hrLabel = hrBusy ? "处理中…" : streaming ? "停止实时流" : "开启实时流";
    for (const id of ["btnHr", "btnHr2"]) { const b = $(id); if (!b) continue; b.textContent = hrLabel; b.disabled = !connected || busy; }
    for (const id of ["btnTime", "btnTime2"]) { const b = $(id); if (!b) continue; b.disabled = !connected || busy; }
    const healthBusy = busy && /健康|睡眠/.test(s.busyLabel || "");
    const healthLabel = healthBusy ? (s.busyLabel || "正在同步健康数据…") : connected ? "同步健康数据（睡眠 / 步数 / 心率）" : "同步睡眠数据（来自小米云端）";
    for (const id of ["btnHealth", "btnHealth2"]) { const b = $(id); if (!b) continue; b.textContent = healthLabel; b.disabled = busy; }

    renderSleep((s.health && s.health.sleep) || s.sleep || null);

    // device view
    $("specName").textContent = dev.name || "Xiaomi Smart Band 11";
    $("specModel").textContent = dev.model || "—";
    $("specFw").textContent = dev.firmware || "—";
    $("specSn").textContent = dev.serial || "—";
    $("specBatt").textContent = `${fmt(dev.battery ?? 0)}%`;
    $("specSync").textContent = `${s.lastSync || "--:--"}${s.timeSynced ? " · 时间已同步" : ""}`;
    const addrEl = document.querySelector(".device-addr");
    if (addrEl) addrEl.textContent = dev.address || "--:--:--:--:--:--";
    const ds = $("deviceState");
    ds.dataset.state = pstate;
    $("deviceStateText").textContent = busy ? (s.busyLabel || "处理中…") : connected ? (streaming ? "已连接 · 实时流运行中" : "已连接 · 实时读取") : "未连接 · 显示缓存数据";

    // log
    renderLog(s.log || [], false);
  }

  // ────────────────────────── networking
  async function poll() {
    try {
      const r = await fetch("/api/state", { cache: "no-store" });
      if (!r.ok) throw new Error("bad status " + r.status);
      const s = await r.json();
      render(s);
    } catch (e) {
      // 保留上一份状态；首次失败切到 fallback
      if (!pollTimer) render(FALLBACK_STATE);
    }
  }

  async function post(path, okMsg) {
    try {
      const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || j.ok === false) throw new Error(j.error || ("HTTP " + r.status));
      if (okMsg) toast(okMsg);
      poll();
    } catch (e) {
      toast(`操作失败：${e.message || e}`);
    }
  }

  function bindActions() {
    const connect = () => {
      if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); return; }
      if (state.connected) post("/api/disconnect", "正在断开…");
      else { toast("正在直接重连（不会删除配对）；首次配对请点「新连接 / 重新匹配」", 3600); post("/api/connect"); }
    };
    for (const id of ["btnConnect", "btnConnect2"]) { const b = $(id); if (b) b.addEventListener("click", connect); }
    for (const id of ["btnHr", "btnHr2"]) {
      const b = $(id);
      if (b) b.addEventListener("click", () => {
        if (state.busy) { toast(state.busyLabel || "正在处理中"); return; }
        if (state.streaming) { toast("已停止实时流", 1800); post("/api/stop-stream"); return; }
        toast("已开启持续实时流：约 15 秒出心率，之后持续推送…", 3200);
        post("/api/heartbeat");
      });
    }
    for (const id of ["btnTime", "btnTime2"]) {
      const b = $(id);
      if (b) b.addEventListener("click", () => post("/api/sync-time", "已发送时间同步命令"));
    }
    for (const id of ["btnHealth", "btnHealth2"]) {
      const b = $(id);
      if (b) b.addEventListener("click", () => {
        if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); return; }
        toast("开始同步健康数据：先取文件列表，再逐个下载并解析睡眠/每日活动…", 3600);
        post("/api/sync-health");
      });
    }
    for (const id of ["btnPair", "btnRepair"]) {
      const b = $(id);
      if (!b) continue;
      b.addEventListener("click", () => {
        if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); return; }
        toast("新连接 / 重新匹配：删除旧配对 → 手环配对模式确认 → 连接（手环屏幕点“允许”）", 4000);
        post("/api/repair");
      });
    }
    const mini = $("miniCard");
    if (mini) {
      const openDevice = () => switchTab("device");
      mini.addEventListener("click", openDevice);
      mini.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openDevice(); } });
    }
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
    const stDisc = $("stDisconnect");
    if (stDisc) stDisc.addEventListener("click", () => {
      setStatusMenu(false);
      if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); return; }
      toast("正在断开连接…", 1800); post("/api/disconnect");
    });
    const stConn = $("stConnect");
    if (stConn) stConn.addEventListener("click", () => {
      setStatusMenu(false);
      if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); return; }
      toast("开始连接：直接重连已配对的手环（不会删除配对）", 3600); post("/api/connect");
    });
    const stPair = $("stPair");
    if (stPair) stPair.addEventListener("click", () => {
      setStatusMenu(false);
      if (state.busy) { toast(state.busyLabel || "正在处理中，请稍候"); return; }
      toast("新连接 / 重新匹配：删除旧配对 → 手环配对模式确认 → 连接（手环屏幕点“允许”）", 4000); post("/api/repair");
    });
    document.addEventListener("click", (e) => { if (statusMenuOpen && !wrap.contains(e.target)) setStatusMenu(false); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && statusMenuOpen) setStatusMenu(false); });
  }

  function switchTab(name) {
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.dataset.view === name));
    if (name === "log") { logPinnedBottom = true; const box = $("logBox"); if (box) box.scrollTop = box.scrollHeight; }
  }

  function bindTabs() {
    document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => switchTab(t.dataset.tab)));
    const box = $("logBox");
    if (box) box.addEventListener("scroll", () => {
      logPinnedBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 28;
    });
    const b = $("btnLogBottom");
    if (b) b.addEventListener("click", () => { logPinnedBottom = true; box.scrollTop = box.scrollHeight; });
  }

  // ────────────────────────── boot
  renderClock();
  setInterval(renderClock, 20000);
  render(FALLBACK_STATE);
  bindActions();
  bindTabs();
  bindStatusMenu();

  const isFile = location.protocol === "file:";
  if (!isFile) {
    poll(); // 首次快照兜底，之后完全由 SSE 推送
    if (window.EventSource) {
      const es = new EventSource("/api/events");
      es.onmessage = (ev) => {
        try { render(JSON.parse(ev.data)); } catch (e) { /* 忽略坏帧 */ }
      };
      // 断线时浏览器会自动重连 EventSource；不再用 setInterval 轮询
    } else {
      pollTimer = setInterval(poll, 1000);
    }
  } else {
    toast("预览模式：未连接本地服务，显示缓存数据", 3600);
  }
})();
