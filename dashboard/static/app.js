/* Local AI Dashboard (llama-swap) — vanilla JS (v3)
 * Premium dark UI, bento telemetry, sparklines, presets, HF downloads,
 * OpenAI-compatible chat streaming, multi-tab terminal, ComfyUI controls.
 */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const SPARK_N = 60;
  const state = {
    status: null,
    models: [],
    auxiliary: [],
    auxSupported: {},
    strataFiles: [],
    activeTab: "overview",
    downloadTab: "hf",
    settingsTab: "general",
    presets: [],
    service: localStorage.getItem("arch-local-ai.service") || "comfyui",
    comfy: { data: null, t: 0 },
    idle: null,
    chat: {
      messages: [],
      history: [],
      currentId: null,
      attachments: [],
      lastResponseId: null,
      lastPayload: null,
      usage: null,
      timings: null,
      controller: null,
      busy: false,
      startTime: 0,
      promptStart: 0,
      promptEnd: 0,
      firstDelta: 0,
      lastDelta: 0,
      deltas: 0,
      tokens: 0,
      tokenTimes: [],
      lastPaint: 0,
      avgDecodeTps: null,
      currentBody: null,
      currentReasoning: null,
      currentReasoningDetails: null,
      currentReasoningSummary: null,
      currentText: "",
      pinned: true,
    },
    live: { tps: null, ttft: null, tokens: 0, source: "idle", phase: "idle", active: false, ts: 0 },
    spark: { gpu: [], vram: [], tps: [], ram: [], cpu: [] },
    api: {
      enabled: true,
      require_key: false,
      keys: [],
      range: "today",
      key: "all",
      openaiBase: "",
    },
    terminal: { tabs: [], activeId: null, seq: 0 },
    hf: {
      kind: localStorage.getItem("arch-local-ai.hf.kind") === "checkpoint" ? "checkpoint" : "model",
      results: [],
      repo: null,
      files: [],
      jobs: [],
      hidden: loadHfHidden(),
      loadingRepo: false,
      searching: false,
    },
    bench: { items: [], busy: false },
    images: {
      models: [], items: [], dir: "", busy: false, components: {}, dirs: {}, source: "", sourceUploading: false,
      library: { items: [], total: 0, offset: 0, limit: 24, q: "", model: "", loading: false, hasMore: false, stats: null, seq: 0 },
    },
    statusBusy: false,
    modelsBusy: false,
    logsBusy: false,
    logs: { category: "all", level: "", q: "", hidePolling: true, meta: null, last: null },
    power: { period: "day", seq: 0, busy: false, data: null, samples: null, points: [], error: null, config: null },
    health: { busy: false, data: null },
    systemOps: { busy: false, data: null, restarting: false },
    resetAi: { challenge: null, preview: null, busy: false, timer: null },
    deleteAi: { plan: null, busy: false },
    components: { loaded: false, busy: false, data: null, error: null, job: null, poll: null, updates: null, updatesBusy: false, updatesError: null, updatesCheckedAt: 0, cloudflareTokenBusy: false, cloudflareTokenVisible: false },
    tailscale: { loaded: false, busy: false, data: null, error: null, action: "" },
    mcp: { loaded: false, busy: false, saving: false, data: null, error: null, showToken: false },
    strataFlow: { data: null, busy: false, error: null, loadedAt: 0 },
    strataPrepare: { jobs: {}, polls: {}, busy: {} },
    strataCatalog: {
      loaded: false,
      busy: false,
      error: null,
      data: null,
      models: [],
      families: [],
      disk: null,
      job: null,
      poll: null,
      pollingJob: null,
      starting: false,
      strataInstalled: true,
      ok: false,
      notifiedJobKey: "",
    },
    apiBusy: false,
    usageBusy: false,
    estimateSeq: 0,
    estTimer: null,
    loadModelCtx: 8192,
    loadModal: null,
    msLoad: null,
    msBackend: null,
    signatures: {},
  };

  // ------------------------------------------------------------------ utils
  function loadHfHidden() {
    try {
      const arr = JSON.parse(localStorage.getItem("arch-local-ai.hf.hidden") || "[]");
      return new Set(Array.isArray(arr) ? arr : []);
    } catch {
      return new Set();
    }
  }

  const fmtBytes = (n) => {
    if (n == null || isNaN(n)) return "—";
    const u = ["B", "KB", "MB", "GB", "TB"];
    let i = 0, v = Number(n);
    while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return `${v.toFixed(v >= 100 || i === 0 ? 0 : v >= 10 ? 1 : 2)} ${u[i]}`;
  };
  const fmtNum = (n) => (n == null || isNaN(n)) ? "—" : Number(n).toLocaleString();
  const fmtSec = (n) => (n == null || isNaN(n)) ? "—" : `${Number(n).toFixed(2)} s`;
  const fmtSpeed = (n) => (n == null || isNaN(n)) ? "—" : `${Number(n).toFixed(2)} tok/s`;
  const fmtUptime = (s) => {
    s = Math.max(0, Math.floor(s || 0));
    const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
  };
  const fmtEta = (s) => {
    if (s == null || isNaN(s) || s < 0) return "—";
    if (s < 60) return `${Math.ceil(s)}s`;
    if (s < 3600) return `${Math.floor(s / 60)}m ${Math.ceil(s % 60)}s`;
    return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
  };
  const fmtCount = (n) => {
    n = Number(n) || 0;
    if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
    if (n >= 1e3) return `${(n / 1e3).toFixed(1)}k`;
    return String(n);
  };
  const esc = (s) => String(s ?? "");
  const clamp = (n, a, b) => Math.max(a, Math.min(b, n));

  let toastTimer = null;
  function toast(msg, bad = false) {
    const t = $("toast");
    if (!t) return;
    t.textContent = msg;
    t.classList.toggle("bad", !!bad);
    t.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.add("hidden"), 6500);
  }


  // ------------------------------------------------------------------ confirm modal
  let confirmResolver = null;
  let confirmPhraseExpected = "";

  function settleConfirm(value) {
    const resolve = confirmResolver;
    if (value && confirmPhraseExpected) {
      const input = $("confirmPhraseInput");
      if (!input || input.value.trim() !== confirmPhraseExpected) return;
    }
    confirmResolver = null;
    confirmPhraseExpected = "";
    const box = $("confirmPhraseBox");
    if (box) box.classList.add("hidden");
    const input = $("confirmPhraseInput");
    if (input) input.value = "";
    const ok = $("confirmOk");
    if (ok) ok.disabled = false;
    $("confirmModal")?.classList.add("hidden");
    if (resolve) resolve(value);
  }

  function updateConfirmPhraseState() {
    const ok = $("confirmOk");
    if (!ok) return;
    const input = $("confirmPhraseInput");
    if (!confirmPhraseExpected) {
      ok.disabled = false;
      return;
    }
    ok.disabled = !input || input.value.trim() !== confirmPhraseExpected;
  }

  function uiConfirm(opts = {}) {
    const modal = $("confirmModal");
    if (!modal) {
      const fallback = window.confirm(opts.message || "Confirm?");
      if (!fallback || !opts.phrase) return Promise.resolve(fallback);
      const typed = window.prompt(`Type ${opts.phrase} to confirm`, "");
      return Promise.resolve(String(typed || "").trim() === opts.phrase);
    }
    $("confirmTitle").textContent = opts.title || "ยืนยัน";
    $("confirmText").textContent = opts.message || "";
    const detail = $("confirmDetail");
    if (opts.detail) {
      detail.textContent = opts.detail;
      detail.classList.remove("hidden");
    } else {
      detail.textContent = "";
      detail.classList.add("hidden");
    }
    const phrase = String(opts.phrase || "");
    confirmPhraseExpected = phrase;
    const phraseBox = $("confirmPhraseBox");
    const phraseInput = $("confirmPhraseInput");
    const phraseLabel = $("confirmPhraseLabel");
    if (phraseBox && phraseInput && phraseLabel) {
      phraseBox.classList.toggle("hidden", !phrase);
      phraseInput.value = "";
      if (phrase) {
        phraseLabel.textContent = `พิมพ์ ${phrase} เพื่อยืนยัน`;
        phraseInput.placeholder = phrase;
      }
    }
    const ok = $("confirmOk");
    ok.textContent = opts.confirmText || "ยืนยัน";
    ok.className = `btn ${opts.danger === false ? "" : "danger"}`.trim();
    ok.disabled = !!phrase;
    const cancel = $("confirmCancel");
    cancel.textContent = opts.cancelText || "ยกเลิก";
    modal.classList.remove("hidden");
    setTimeout(() => (phrase ? phraseInput : cancel)?.focus(), 20);
    return new Promise((resolve) => { confirmResolver = resolve; });
  }

  // ---------------------------------------------------------- sudo password modal
  let sudoPwResolver = null;

  function settleSudoPrompt(submitted) {
    const resolve = sudoPwResolver;
    if (!resolve) return;
    sudoPwResolver = null;
    const input = $("sudoPwInput");
    const value = submitted ? String((input && input.value) || "") : null;
    if (input) input.value = "";
    $("sudoPwModal")?.classList.add("hidden");
    resolve(value);
  }

  function uiSudoPassword() {
    const modal = $("sudoPwModal");
    if (!modal) return Promise.resolve(null);
    const input = $("sudoPwInput");
    if (input) input.value = "";
    modal.classList.remove("hidden");
    setTimeout(() => input?.focus(), 20);
    return new Promise((resolve) => { sudoPwResolver = resolve; });
  }

  // ------------------------------------------------------------------ theme
  const THEME_LABELS = { sky: "Sky", "sky-light": "Sky Light", minimal: "Minimal", classic: "Classic" };
  const THEME_COLORS = { sky: "#161618", "sky-light": "#f3f5fc", minimal: "#08080a", classic: "#09090b" };
  const DEFAULT_THEME = "sky";

  function currentTheme() {
    const t = document.documentElement.getAttribute("data-theme");
    return THEME_LABELS[t] ? t : DEFAULT_THEME;
  }

  function applyTheme(name, persist = true) {
    const legacyTheme = { deepseek: "sky", "deepseek-light": "sky-light" };
    const wanted = legacyTheme[name] || name;
    const theme = THEME_LABELS[wanted] ? wanted : DEFAULT_THEME;
    document.documentElement.setAttribute("data-theme", theme);
    if (persist) {
      try { localStorage.setItem("arch-local-ai.theme", theme); } catch {}
    }
    const label = $("themeLabel");
    if (label) label.textContent = THEME_LABELS[theme];
    document.querySelectorAll("[data-theme-choice]").forEach((btn) => {
      const on = btn.dataset.themeChoice === theme;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-checked", on ? "true" : "false");
    });
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = THEME_COLORS[theme];
    if (typeof redrawSparks === "function" && state?.spark) redrawSparks();
    if (typeof drawPowerChart === "function") drawPowerChart();
  }

  function closeThemeMenu() {
    const pop = $("themePop");
    const btn = $("themeBtn");
    if (pop) pop.classList.add("hidden");
    if (btn) btn.setAttribute("aria-expanded", "false");
  }

  function toggleThemeMenu() {
    const pop = $("themePop");
    const btn = $("themeBtn");
    if (!pop || !btn) return;
    const nowHidden = pop.classList.toggle("hidden");
    btn.setAttribute("aria-expanded", nowHidden ? "false" : "true");
  }

  async function api(path, opts = {}) {    const res = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    let body = null;
    const text = await res.text();
    try { body = text ? JSON.parse(text) : {}; } catch { body = { raw: text }; }
    if (res.status === 401 && body && body.login) {
      location.replace("/login");
      throw new Error("ต้องเข้าสู่ระบบใหม่");
    }
    if (body && (body.first_run || body.setup) && (res.status === 409 || res.status === 428)) {
      location.replace("/setup");
      throw new Error("ต้องตั้งค่าครั้งแรกก่อน");
    }
    if (!res.ok) {
      const msg = body?.error?.message || body?.error || body?.detail || `HTTP ${res.status}`;
      const err = new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      err.status = res.status;
      err.body = body;
      throw err;
    }
    return body;
  }

  function setBadge(el, text, cls) {
    if (!el) return;
    el.textContent = text;
    el.classList.remove("up", "down", "warn");
    if (cls) el.classList.add(cls);
  }

  function setBar(barEl, pct, warnAt = 75, badAt = 90) {
    if (!barEl) return;
    const p = clamp(Number(pct) || 0, 0, 100);
    barEl.style.width = `${p}%`;
    const wrap = barEl.parentElement;
    if (wrap) {
      wrap.classList.toggle("warn", p >= warnAt && p < badAt);
      wrap.classList.toggle("bad", p >= badAt);
    }
  }

  function kv(label, value, cls = "") {
    const row = document.createElement("div");
    row.className = "kv";
    const a = document.createElement("span");
    a.textContent = label;
    const b = document.createElement("b");
    b.className = `mono ${cls}`.trim();
    b.textContent = value;
    row.append(a, b);
    return row;
  }

  // ------------------------------------------------------------------ tabs
  const TAB_TITLES = {
    overview: "ภาพรวม",
    models: "โมเดล",
    chat: "แชท / Generate",
    images: "รูปภาพ",
    downloads: "ดาวน์โหลด",
    api: "API และการใช้งาน",
    logs: "Log",
    terminal: "Terminal",
    tailscale: "Tailscale",
    mcp: "MCP",
    setup: "คอมโพเนนต์",
    settings: "ตั้งค่า",
  };

  const TAB_NAMES = Object.keys(TAB_TITLES);
  // page descriptions were removed for a cleaner UI
  const TAB_HINTS = {};
  // keyboard shortcut: press "g" then the letter (e.g. g m = Models)
  const TAB_KEYS = {
    overview: "o", models: "m", chat: "c", images: "i", downloads: "d",
    api: "a", logs: "l", terminal: "t", tailscale: "v", mcp: "p", setup: "u", settings: "s",
  };
  const SETTINGS_TAB_NAMES = ["general", "system", "security", "danger"];

  function tabFromHash() {
    const h = String(location.hash || "").replace(/^#/, "");
    return TAB_NAMES.includes(h) ? h : null;
  }

  function syncTabHash(name) {
    try {
      if (location.hash !== `#${name}`) history.pushState(null, "", `#${name}`);
    } catch {}
  }

  function setSidebarOpen(open) {
    const isOpen = !!open;
    document.body.classList.toggle("sidebar-open", isOpen);
    const toggle = $("sidebarToggle");
    if (toggle) toggle.setAttribute("aria-expanded", isOpen ? "true" : "false");
  }

  function setDownloadTab(name) {
    const tab = name === "strata" || name === "url" ? name : "hf";
    state.downloadTab = tab;
    try { localStorage.setItem("arch-local-ai.downloads.tab", tab); } catch {}
    document.querySelectorAll("#downloadTabs .seg-btn").forEach((b) => {
      const on = b.dataset.dlTab === tab;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    const paneId = { hf: "dlPaneHf", strata: "dlPaneStrata", url: "dlPaneUrl" }[tab];
    document.querySelectorAll("#tab-downloads .dl-pane").forEach((p) => {
      p.classList.toggle("hidden", p.id !== paneId);
    });
    if (tab === "strata") loadStrataCatalog();
    if (tab === "hf") ensureHfRecommended();
    loadHfJobs();
  }

  function setSettingsTab(name) {
    const tab = SETTINGS_TAB_NAMES.includes(name) ? name : "general";
    state.settingsTab = tab;
    try { localStorage.setItem("arch-local-ai.settings.tab", tab); } catch {}
    document.querySelectorAll("#settingsTabs .seg-btn").forEach((b) => {
      const on = b.dataset.settingsTab === tab;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    document.querySelectorAll("#tab-settings .settings-pane").forEach((pane) => {
      pane.classList.toggle("active", pane.dataset.settingsPane === tab);
    });
  }

  function setTab(name) {
    if (!name) return;
    state.activeTab = name;
    setSidebarOpen(false);
    document.body.classList.toggle("chat-active", name === "chat");
    let activeTab = null;
    // no scrollIntoView here: the menu is an off-canvas drawer on phones/iPad, and
    // scrolling to a button inside it shoves the whole page (chat composer jumps up)
    document.querySelectorAll(".tab").forEach((b) => {
      const on = b.dataset.tab === name;
      b.classList.toggle("active", on);
      if (on) activeTab = b;
    });
    const title = $("pageTitle");
    if (title && activeTab) {
      title.textContent = TAB_TITLES[name] || activeTab.textContent;
    }
    const hint = $("pageHint");
    if (hint) hint.textContent = TAB_HINTS[name] || "";
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${name}`);
    });
    try { localStorage.setItem("arch-local-ai.tab", name); } catch {}
    syncTabHash(name);
    if (name === "overview") { refreshStatus(); pollLiveState(); pollLiveFromUsage(); loadPower(); }
    if (name === "models" || name === "chat") refreshModels();
    if (name === "chat") {
      loadBenchmarks();
      requestAnimationFrame(() => {
        state.chat.pinned = true;
        scrollChatToEnd(true);
      });
    }
    if (name === "logs") { loadLogs(); loadLogsMeta(); }
    if (name === "tailscale") loadTailscaleStatus(true);
    if (name === "mcp") loadMcpStatus(true);
    if (name === "setup") {
      loadSetupStatus();
      loadComponents();
      if (!state.components.updates && !state.components.updatesBusy) loadComponentUpdates(false);
    }
    if (name === "settings") {
      setSettingsTab(state.settingsTab || "general");
      loadSettings();
      loadSecurity();
      checkOpenRgb();
      loadHealth();
      loadSystemOps(true);
      loadDeleteAiPlan();
    }
    if (name === "api") { loadApi(); loadUsage(); }
    if (name === "images") {
      loadImageModels();
      loadImageLibrary(true);
      loadImageLibraryStats();
    }
    if (name === "downloads") setDownloadTab(state.downloadTab || "hf");
    if (name === "terminal") initTerminal();
  }

  // ------------------------------------------------------------------ sparklines
  const sparkCtx = {};
  function hexToRgba(hex, alpha) {
    const h = hex.replace("#", "");
    const n = parseInt(h.length === 3 ? h.split("").map((c) => c + c).join("") : h, 16);
    const r = (n >> 16) & 255, g = (n >> 8) & 255, b = n & 255;
    return `rgba(${r},${g},${b},${alpha})`;
  }

  function drawSpark(id, values, color, maxOverride) {
    const canvas = $(id);
    if (!canvas) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = canvas.clientWidth || 220;
    const h = canvas.clientHeight || 46;
    if (!w || !h) return;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    sparkCtx[id] = { ctx, w, h, dpr };
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const max = Math.max(Number(maxOverride) || 0, ...values, 1);
    const padTop = 5, padBottom = 5;
    const usable = Math.max(1, h - padTop - padBottom);
    const stepX = w / (SPARK_N - 1);
    const len = values.length;

    // baseline
    ctx.strokeStyle = themeColor("--chart-grid", "rgba(255,255,255,.055)");
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, h - 0.5);
    ctx.lineTo(w, h - 0.5);
    ctx.stroke();

    if (!len) return;
    const pts = values.map((v, i) => {
      const x = w - (len - 1 - i) * stepX;
      const y = padTop + usable - clamp(Number(v) || 0, 0, max) / max * usable;
      return [x, y];
    });

    // area fill
    const fill = ctx.createLinearGradient(0, padTop, 0, h);
    fill.addColorStop(0, hexToRgba(color, 0.26));
    fill.addColorStop(1, hexToRgba(color, 0));
    ctx.beginPath();
    ctx.moveTo(pts[0][0], h);
    for (const [x, y] of pts) ctx.lineTo(x, y);
    ctx.lineTo(pts[pts.length - 1][0], h);
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();

    // line
    const stroke = ctx.createLinearGradient(0, 0, w, 0);
    stroke.addColorStop(0, hexToRgba(color, 0.35));
    stroke.addColorStop(0.65, color);
    stroke.addColorStop(1, color);
    ctx.beginPath();
    pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.strokeStyle = stroke;
    ctx.lineWidth = 1.9;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.stroke();

    // last point glow
    const [lx, ly] = pts[pts.length - 1];
    ctx.save();
    ctx.shadowColor = color;
    ctx.shadowBlur = 9;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(lx, ly, 2.7, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  function pushSpark(key, value, id, color, maxOverride) {
    const arr = state.spark[key];
    arr.push(Number(value) || 0);
    if (arr.length > SPARK_N) arr.shift();
    drawSpark(id, arr, color, maxOverride);
  }

  function themeColor(name, fallback) {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  }

  function redrawSparks() {
    drawSpark("gpuSpark", state.spark.gpu, themeColor("--accent-2", "#38bdf8"), 100);
    drawSpark("vramSpark", state.spark.vram, themeColor("--accent", "#2dd4bf"), 100);
    drawSpark("ramSpark", state.spark.ram, "#fbbf24", 100);
    drawSpark("cpuSpark", state.spark.cpu, "#fb7185", 100);
    const tmax = Math.max(10, ...state.spark.tps) * 1.15;
    drawSpark("tpsSpark", state.spark.tps, "#a78bfa", tmax);
  }

  // ------------------------------------------------------------------ live generation stats
  function updateLive({ tps, ttft, tokens, source, ts, phase, active } = {}) {
    const live = state.live;
    const phaseChangeToIdle = active === false && live.active;
    if (ts != null && ts < live.ts && !phaseChangeToIdle) return;
    if (tps !== undefined) live.tps = tps == null ? null : Number(tps) || 0;
    if (ttft !== undefined) live.ttft = ttft;
    if (tokens !== undefined) live.tokens = tokens == null ? 0 : Number(tokens) || 0;
    if (source) live.source = String(source);
    if (phase) live.phase = String(phase);
    if (active !== undefined) live.active = !!active;
    live.ts = ts != null ? Number(ts) : Date.now() / 1000;
    renderLive();
  }

  function renderLive() {
    const live = state.live;
    const now = Date.now() / 1000;
    const phase = live.phase || "idle";
    const stale = now - Number(live.ts || 0) > 180;
    const hasTps = live.tps != null && Number.isFinite(Number(live.tps)) && Number(live.tps) > 0;
    let tpsText = "—";
    if (phase !== "prefill" && hasTps) tpsText = Number(live.tps).toFixed(1);
    else if (phase === "idle" && stale) tpsText = "0.0";
    $("liveTps").textContent = tpsText;
    $("liveTtft").textContent = live.ttft == null ? "—" : fmtSec(live.ttft);
    $("liveTokens").textContent = live.tokens ? fmtNum(live.tokens) : "—";
    const src = $("liveSource");
    if (src) {
      src.textContent = phase;
      src.title = live.source ? `${phase} · ${live.source}` : phase;
      src.classList.toggle("up", phase === "generating" && hasTps);
      src.classList.toggle("warn", phase === "prefill" || (phase === "generating" && !hasTps));
    }
  }

  let liveUsageBusy = false;
  async function pollLiveFromUsage() {
    if (liveUsageBusy || state.chat.busy || document.hidden) return;
    if (state.live.active || ["prefill", "generating"].includes(state.live.phase)) return;
    liveUsageBusy = true;
    try {
      const d = await api("/api/usage?range=today");
      const r = (d.recent || [])[0];
      if (!r) return;
      const age = Date.now() / 1000 - Number(r.ts || 0);
      if (age > 300) {
        if (Date.now() / 1000 - state.live.ts > 300) updateLive({ tps: null, source: "idle", phase: "idle", active: false });
        return;
      }
      updateLive({
        tps: r.avg_decode_tok_s ?? r.tps ?? null,
        ttft: r.ttft == null ? null : r.ttft,
        tokens: r.output_tokens || 0,
        source: (r.model || "model").split("/").pop(),
        phase: "idle",
        active: false,
        ts: r.ts,
      });
    } catch {
      /* ignore */
    } finally {
      liveUsageBusy = false;
    }
  }

  let liveStateBusy = false;
  async function pollLiveState() {
    if (liveStateBusy || state.chat.busy || document.hidden || state.activeTab !== "overview") return;
    liveStateBusy = true;
    try {
      const d = await api("/api/live");
      if (!d || !d.ok) return;
      const source = String(d.model || d.source || "model").split("/").pop();
      if (d.active) {
        updateLive({
          tps: d.tps == null ? null : d.tps,
          ttft: d.ttft == null ? null : d.ttft,
          tokens: d.tokens || 0,
          source,
          phase: d.phase === "generating" ? "generating" : "prefill",
          active: true,
          ts: d.ts,
        });
      } else if (state.live.active) {
        updateLive({
          tps: d.tps == null ? null : d.tps,
          ttft: d.ttft == null ? null : d.ttft,
          tokens: d.tokens || 0,
          source,
          phase: "idle",
          active: false,
          ts: d.ts,
        });
        pollLiveFromUsage();
      }
    } catch {
      /* ignore */
    } finally {
      liveStateBusy = false;
    }
  }

  // ------------------------------------------------------------------ status
  async function refreshStatus() {
    if (state.statusBusy) return;
    state.statusBusy = true;
    try {
      const s = await api("/api/status");
      state.status = s;
      renderStatus(s);
    } catch (e) {
      setBadge($("serverBadge"), `dashboard: ${e.message}`, "down");
    } finally {
      state.statusBusy = false;
    }
  }

  const GPU_VENDOR_LABELS = { nvidia: "NVIDIA", amd: "AMD", intel: "Intel" };

  function gpuVendorLabel(vendor) {
    return GPU_VENDOR_LABELS[String(vendor || "").trim().toLowerCase()] || "GPU";
  }

  function gpuShortName(g) {
    const name = String((g && g.name) || "").trim() || "GPU";
    return name.replace(/^(NVIDIA|AMD|Intel)\s+/i, "");
  }

  function renderStatus(s) {
    const lm = s.llama_swap || {};
    setBadge($("serverBadge"), lm.ok ? "llama-swap: up" : "llama-swap: down", lm.ok ? "up" : "down");

    const g = (s.gpu || [])[0];
    if (g) {
      const vendor = gpuVendorLabel(g.vendor);
      const util = g.util == null || !Number.isFinite(Number(g.util)) ? null : Number(g.util);
      const temp = g.temp == null || !Number.isFinite(Number(g.temp)) ? null : Number(g.temp);
      const power = g.power == null || !Number.isFinite(Number(g.power)) ? null : Number(g.power);
      const powerLimit = g.power_limit == null || !Number.isFinite(Number(g.power_limit)) ? null : Number(g.power_limit);
      const memTotal = g.mem_total == null || !Number.isFinite(Number(g.mem_total)) ? 0 : Number(g.mem_total);
      const memUsed = g.mem_used == null || !Number.isFinite(Number(g.mem_used)) ? null : Number(g.mem_used);

      setBadge($("gpuBadge"), util == null ? vendor : `${vendor} ${Math.round(util)}%`, util == null ? "warn" : "up");
      $("gpuName").textContent = gpuShortName(g);
      $("gpuName").title = g.name || "";
      $("gpuUtil").textContent = util == null ? "—" : util.toFixed(0);
      $("gpuTemp").textContent = temp == null ? "—" : `${temp.toFixed(0)} °C`;
      $("gpuPower").textContent = power == null
        ? "—"
        : `${power.toFixed(0)}${powerLimit != null ? ` / ${powerLimit.toFixed(0)}` : ""} W`;

      if (memTotal > 0 && memUsed != null) {
        const memPct = Math.max(0, Math.min(100, (memUsed / memTotal) * 100));
        $("vramPct").textContent = memPct ? memPct.toFixed(0) : "0";
        setBar($("gpuVramBar"), memPct, 80, 93);
        $("vramUsed").textContent = `${(memUsed / 1024).toFixed(1)} GB`;
        $("vramFree").textContent = `${(Math.max(0, memTotal - memUsed) / 1024).toFixed(1)} GB`;
        pushSpark("vram", memPct, "vramSpark", themeColor("--accent", "#2dd4bf"), 100);
      } else {
        $("vramPct").textContent = "—";
        setBar($("gpuVramBar"), 0, 80, 93);
        $("vramUsed").textContent = "—";
        $("vramFree").textContent = "—";
        pushSpark("vram", 0, "vramSpark", themeColor("--accent", "#2dd4bf"), 100);
      }
      pushSpark("gpu", util == null ? 0 : util, "gpuSpark", themeColor("--accent-2", "#38bdf8"), 100);
    } else {
      setBadge($("gpuBadge"), "ไม่พบ GPU", "warn");
      $("gpuName").textContent = "ไม่พบ GPU · ใช้ CPU backend ได้";
      $("gpuName").title = "";
      $("gpuUtil").textContent = "—";
      $("gpuTemp").textContent = "—";
      $("gpuPower").textContent = "—";
      $("vramPct").textContent = "—";
      setBar($("gpuVramBar"), 0, 80, 93);
      $("vramUsed").textContent = "—";
      $("vramFree").textContent = "—";
    }

    // token/s sparkline follows the live tracker
    const tmax = Math.max(10, state.live.tps) * 1.15;
    pushSpark("tps", state.live.tps || 0, "tpsSpark", "#a78bfa", tmax);
    renderLive();

    const m = s.mem || {};
    $("ramPct").textContent = m.percent == null ? "—" : `${Number(m.percent).toFixed(0)}%`;
    $("ramUsed").textContent = `${fmtBytes(m.used)} / ${fmtBytes(m.total)}`;
    $("swapUsed").textContent = `${fmtBytes(m.swap_used)} / ${fmtBytes(m.swap_total)}`;
    setBar($("ramBar"), m.percent, 80, 93);
    pushSpark("ram", Number(m.percent) || 0, "ramSpark", "#fbbf24", 100);

    const c = s.cpu || {};
    $("cpuPct").textContent = c.percent == null ? "—" : `${Number(c.percent).toFixed(0)}%`;
    $("cpuLoad").textContent = (c.load || []).map((x) => Number(x).toFixed(2)).join(" / ") || "—";
    $("cpuCores").textContent = c.cores ?? "—";
    setBar($("cpuBar"), c.percent, 85, 95);
    pushSpark("cpu", Number(c.percent) || 0, "cpuSpark", "#fb7185", 100);

    const d = s.disk || {};
    $("diskPct").textContent = d.percent == null ? "—" : `${Number(d.percent).toFixed(0)}%`;
    $("diskUsed").textContent = `${fmtBytes(d.used)} / ${fmtBytes(d.total)}`;
    $("diskFree").textContent = fmtBytes(d.free);
    setBar($("diskBar"), d.percent, 85, 94);

    const activeEntries = buildActiveEntries(lm.loaded || [], s.strata || {});
    setBadge($("lmStatus"), lm.ok ? "up" : "down", lm.ok ? "up" : "down");
    $("lmModels").textContent = fmtNum(lm.models);
    $("lmLoaded").textContent = fmtNum(activeEntries.length);
    $("lmJit").textContent = s.config?.auto_load ? "auto (request แรก)" : "off";
    $("uptime").textContent = fmtUptime(s.uptime);

    renderLoaded(activeEntries);
    try { renderStatusStrip(s, lm, g, activeEntries); } catch { /* never block status rendering */ }
    renderService();

    const loadedSig = JSON.stringify([
      (lm.running || []).map((x) => x.model || x.id).filter(Boolean).sort(),
      s.strata?.running ? (s.strata.model || "strata") : "",
    ]);
    const prevLoadedSig = state.signatures.statusLoaded;
    state.signatures.statusLoaded = loadedSig;
    if (
      prevLoadedSig !== undefined &&
      prevLoadedSig !== loadedSig &&
      ["models", "chat"].includes(state.activeTab)
    ) {
      refreshModels();
    }
  }

  function strataActiveResourceFor(m) {
    const direct = m?.strata_resources;
    if (direct && direct.available) return direct;
    const s = state.status?.strata;
    if (!s?.running || !s.resources?.available || m?.backend !== "strata") return null;
    const mid = String(s.model || "");
    if (!mid) return s.resources;
    const ids = [m.id, m.key, m.model].filter(Boolean).map(String);
    if (ids.some((id) => id === mid || id === `strata-${mid}`)) return s.resources;
    return null;
  }

  function fmtStrataResources(res) {
    if (!res || !res.available) return "—";
    const ram = Number(res.ram_gb ?? (Number(res.ram_bytes || 0) / 1e9));
    const vram = Number(res.vram_gb ?? (Number(res.vram_bytes || 0) / 1e9));
    return `RAM ${Number.isFinite(ram) ? ram.toFixed(2) : "—"} GB · VRAM ${Number.isFinite(vram) ? vram.toFixed(2) : "—"} GB`;
  }

  function buildActiveEntries(llamaLoaded, strata) {
    const out = [];
    for (const inst of llamaLoaded || []) {
      if (!inst || typeof inst !== "object") continue;
      out.push({ ...inst, backend: inst.backend || "llama-swap" });
    }
    if (!strata || !strata.running) return out;
    const smodel = String(strata.model || "").trim();
    const candidates = (state.models || []).filter(
      (m) => m && m.backend === "strata" && (m.strata_running || m.strata_state === "running")
    );
    let match = null;
    if (smodel) {
      match = candidates.find((m) => {
        const ids = [m.id, m.key, m.model, m.strata_model].filter(Boolean).map(String);
        return ids.some((id) => id === smodel || id === `strata-${smodel}` || `strata-${id}` === smodel);
      }) || null;
    }
    if (!match && candidates.length) match = candidates[0];
    if (!match) {
      match = (state.models || []).find((m) => {
        if (!m || m.backend !== "strata") return false;
        const ids = [m.id, m.key, m.model].filter(Boolean).map(String);
        return smodel && ids.some((id) => id === smodel || id === `strata-${smodel}`);
      }) || null;
    }
    const runtimeId = smodel || (match && (match.model || match.id || match.key)) || "strata";
    const instId = (match && (match.key || match.id)) || runtimeId;
    const res = (strata.resources && strata.resources.available
      ? strata.resources
      : (match && match.strata_resources) || null);
    out.push({
      id: instId,
      model: runtimeId,
      display_name: (match && match.display_name) || runtimeId,
      type: "llm",
      state: strata.state || "running",
      backend: "strata",
      strata: true,
      resources: res,
      config: {
        context_length: strata.context_length ?? (match && (match.context_length ?? match.strata_context_length)),
        flags: "strata",
        backend: "strata",
        strata: true,
        port: strata.port ?? strata.configured_port,
        pid: strata.pid ?? (match && match.strata_pid),
        managed: !!strata.managed,
        external: !!strata.external,
        url: strata.url,
        resources: res,
      },
    });
    return out;
  }

  function renderLoaded(loaded) {
    const box = $("loadedList");
    if (!box) return;
    const active = $("overviewActiveModel");
    const activeId = $("overviewActiveModelId");
    const activeBackend = $("overviewActiveBackend");
    const strataRow = $("overviewStrataResRow");
    const strataResEl = $("overviewStrataRes");
    const copyBtn = $("overviewActiveModelCopy");
    const ids = loaded.map((x) => x.model || x.id).filter(Boolean).map(String);
    if (active) {
      const first = loaded[0];
      const label = first ? (first.display_name || first.model || first.id || "—") : "—";
      active.textContent = loaded.length > 1 ? `${label} +${loaded.length - 1}` : label;
      active.title = loaded.length > 1
        ? loaded.map((x) => x.display_name || x.model || x.id).filter(Boolean).join(", ")
        : label;
    }
    if (activeId) {
      activeId.textContent = ids.length ? ids.join("\n") : "—";
      activeId.title = ids.length ? ids.join(", ") : "Model ID";
    }
    if (copyBtn) copyBtn.disabled = !ids.length;
    if (activeBackend) {
      const backends = [...new Set(loaded.map((x) => x.backend || "llama-swap").filter(Boolean))];
      activeBackend.textContent = backends.join(" + ") || "—";
    }
    const strataEntry = loaded.find((x) => x.backend === "strata");
    const strataRes = strataEntry ? (strataEntry.resources || strataEntry.config?.resources) : null;
    if (strataRow && strataResEl) {
      strataRow.classList.toggle("hidden", !strataEntry);
      strataResEl.textContent = strataEntry ? fmtStrataResources(strataRes) : "—";
      if (strataRes && strataRes.available) {
        strataResEl.title = `${strataRes.processes?.length || 0} process(es) · ${fmtNum(strataRes.ram_bytes)} B RAM · ${fmtNum(strataRes.vram_bytes)} B VRAM`;
      } else {
        strataResEl.removeAttribute("title");
      }
    }
    const sig = JSON.stringify(loaded.map((x) => [
      x.id, x.type, x.model, x.display_name, x.backend, x.state,
      x.config?.context_length, x.resources?.ram_gb, x.resources?.vram_gb,
    ]));
    if (state.signatures.loaded === sig) return;
    state.signatures.loaded = sig;
    box.textContent = "";
    if (!loaded.length) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "ยังไม่มีโมเดลที่โหลดไว้";
      box.appendChild(p);
      return;
    }
    for (const inst of loaded) {
      const cfg = inst.config || {};
      const row = document.createElement("div");
      row.className = "loaded-item";
      const left = document.createElement("div");
      const name = document.createElement("div");
      name.className = "model-name";
      name.textContent = inst.display_name || inst.model || inst.id;
      const meta = document.createElement("div");
      meta.className = "meta";
      if (inst.backend === "strata") {
        const res = inst.resources || cfg.resources;
        const bits = ["Strata"];
        const port = cfg.port ?? cfg.strata_port;
        if (port != null) bits.push(`port ${port}`);
        const pid = cfg.pid ?? inst.pid;
        if (pid != null) bits.push(`PID ${pid}`);
        if (cfg.external) bits.push("external");
        else if (cfg.managed) bits.push("managed");
        if (cfg.context_length != null) bits.push(`ctx ${fmtNum(cfg.context_length)}`);
        if (res && res.available) bits.push(fmtStrataResources(res));
        meta.textContent = bits.join(" · ");
      } else {
        meta.textContent = [
          inst.type && inst.type !== "llm" ? inst.type : null,
          `ctx ${fmtNum(cfg.context_length)}`,
          cfg.flags || null,
          inst.state ? `state ${inst.state}` : null,
        ].filter(Boolean).join(" · ");
      }
      left.append(name, meta);
      const btn = document.createElement("button");
      btn.className = "btn danger small";
      btn.type = "button";
      btn.textContent = "Unload";
      btn.addEventListener("click", () => unloadModel(inst.id));
      row.append(left, btn);
      box.appendChild(row);
    }
  }

  // ------------------------------------------------------------------ service card (Ollama <-> ComfyUI)
  async function loadComfyStatus(force = false) {
    const now = Date.now();
    if (!force && state.comfy.data && now - state.comfy.t < 20000) return state.comfy.data;
    try {
      const [modelsRes, svcRes] = await Promise.allSettled([
        api("/api/images/models"),
        api("/api/service/comfyui/status"),
      ]);
      const data = modelsRes.status === "fulfilled" ? modelsRes.value : { models: [], ok: false, error: modelsRes.reason?.message };
      const svc = svcRes.status === "fulfilled" ? svcRes.value : {};
      data.active = !!svc.active;
      data.ready = !!svc.ready;
      data.service_enabled = !!svc.enabled;
      data.ok = !!data.ok || !!svc.ready;
      state.comfy = { data, t: now };
      return data;
    } catch (e) {
      state.comfy = { data: { ok: false, active: false, ready: false, error: e.message, models: [] }, t: now };
      return state.comfy.data;
    }
  }

  async function comfyAction(action) {
    if (!["start", "stop", "restart"].includes(action)) return;
    const label = action === "start" ? "Start" : action === "stop" ? "Stop" : "Restart";
    if (action === "stop" && !confirm("หยุด ComfyUI service? งานสร้างรูปที่กำลังทำจะหยุดตาม")) return;
    if (action === "restart" && !confirm("Restart ComfyUI?")) return;
    toast(`กำลัง ${label} ComfyUI…`);
    try {
      const res = await api(`/api/service/comfyui/${action}`, { method: "POST", body: "{}" });
      toast(res.ok ? `ComfyUI ${label} สำเร็จ${res.ready ? " · พร้อมใช้งาน" : ""}` : `ComfyUI ${label} ไม่สำเร็จ`, !res.ok);
      state.comfy.t = 0;
      state.signatures.service = "";
      await Promise.allSettled([loadComfyStatus(true), refreshStatus(), loadComfySettings(), loadImageModels()]);
      renderService();
    } catch (e) {
      state.comfy.t = 0;
      state.signatures.service = "";
      toast(`ComfyUI ${label} ไม่สำเร็จ: ${e.message}`, true);
      loadComfyStatus(true).then(renderService).catch(() => {});
    }
  }

  async function renderService() {
    const which = state.service;
    document.querySelectorAll("#serviceSwitch .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.service === which);
    });
    const title = $("serviceTitle");
    const body = $("serviceBody");
    if (!body) return;
    if (title) title.textContent = which === "comfyui" ? "ComfyUI" : "Ollama";

    if (state.components.loaded && !componentInstalled("ollama") && !componentInstalled("comfyui")) {
      setBadge($("serviceStatus"), "ไม่มี service", "warn");
      const sig = "missing|ollama|comfyui";
      if (state.signatures.service === sig) return;
      state.signatures.service = sig;
      body.textContent = "";
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "ยังไม่ได้ติดตั้ง Ollama หรือ ComfyUI";
      const q = document.createElement("div");
      q.className = "quick";
      const cta = document.createElement("button");
      cta.className = "btn ghost small";
      cta.type = "button";
      cta.dataset.openComponents = "";
      cta.textContent = "ติดตั้งคอมโพเนนต์";
      q.appendChild(cta);
      body.append(p, q);
      return;
    }

    if (which === "comfyui") {
      const c = await loadComfyStatus();
      const models = c.models || [];
      setBadge($("serviceStatus"), c.ok ? "online" : "offline", c.ok ? "up" : "down");
      const sig = `comfy|${c.ok}|${c.active}|${c.ready}|${models.length}|${c.comfyui_url}`;
      if (state.signatures.service === sig) return;
      state.signatures.service = sig;
      body.textContent = "";
      body.append(
        kv("Service", c.active ? (c.ready ? "active · ready" : "active · starting") : "stopped"),
        kv("URL", c.comfyui_url || "—"),
        kv("Models", `${models.length}`),
        kv("Checkpoints", c.checkpoints_dir ? "…/" + String(c.checkpoints_dir).split("/").slice(-2).join("/") : "—")
      );
      if (!c.ok) {
        const err = document.createElement("p");
        err.className = "hint";
        err.textContent = c.error || "ComfyUI ไม่ตอบสนอง — กด Start ComfyUI หรือตรวจสอบ service";
        body.append(err);
      }
      const q = document.createElement("div");
      q.className = "quick";
      const mkBtn = (label, cls, fn) => {
        const b = document.createElement("button");
        b.className = ["btn", cls, "small"].filter(Boolean).join(" ");
        b.type = "button";
        b.textContent = label;
        b.addEventListener("click", fn);
        return b;
      };
      const start = mkBtn("▶ Start", "", () => comfyAction("start"));
      start.disabled = !!c.active && !!c.ready;
      const stop = mkBtn("■ Stop", "danger-ghost", () => comfyAction("stop"));
      stop.disabled = !c.active && !c.ready;
      const go = mkBtn("ไปที่รูปภาพ", "ghost", () => setTab("images"));
      const refresh = mkBtn("Refresh", "ghost", async () => {
        state.signatures.service = "";
        await loadComfyStatus(true);
        renderService();
      });
      q.append(start, stop, go, refresh);
      body.append(q);
    } else {
      const o = state.status?.ollama || {};
      setBadge($("serviceStatus"), o.ok ? "up" : "down", o.ok ? "up" : "down");
      const loaded = o.loaded || [];
      const sig = `ollama|${o.ok}|${o.models}|${loaded.length}`;
      if (state.signatures.service === sig) return;
      state.signatures.service = sig;
      body.textContent = "";
      body.append(
        kv("Models", fmtNum(o.models)),
        kv("Loaded", fmtNum(loaded.length)),
        kv("Endpoint", "127.0.0.1:11434")
      );
      if (loaded.length) {
        const p = document.createElement("p");
        p.className = "hint";
        p.textContent = loaded.map((x) => x.name || x.model).join(", ");
        body.append(p);
      }
      const p2 = document.createElement("p");
      p2.className = "hint";
      p2.textContent = "Ollama ทำงานผ่าน socat bridge — ถ้าไม่ใช้สามารถข้ามได้";
      body.append(p2);
    }
  }

  // ------------------------------------------------------------------ unload / abort
  async function unloadAllModels(skipConfirm = false) {
    const loadedCount = (state.status?.llama_swap?.loaded || []).length;
    const strataRunning = !!(state.status?.strata?.running || state.models.some((m) => m.strata_running));
    if (!skipConfirm && (loadedCount || strataRunning) && !(await uiConfirm({
      title: strataRunning
        ? `Unload ${loadedCount} model${loadedCount === 1 ? "" : "s"} and stop Strata?`
        : `Unload ${loadedCount} model${loadedCount === 1 ? "" : "s"}?`,
      message: strataRunning
        ? "โมเดลที่โหลดอยู่จะถูก unload และคืน VRAM ให้ระบบ — รวมถึงหยุด Strata ที่ Dashboard ดูแลอยู่ (Strata ภายนอกจะไม่ถูกหยุด)"
        : "โมเดลที่โหลดอยู่จะถูก unload และคืน VRAM ให้ระบบ",
      confirmText: "Unload",
      danger: false,
    }))) return;
    toast("กำลัง unload โมเดลทั้งหมด…");
    try {
      const res = await api("/api/unload-all", { method: "POST", body: "{}" });
      const vr = res.gpu?.[0]?.mem_used;
      const strataStopped = !!(res.strata?.stopped || res.strata_stopped);
      toast(res.ok
        ? `คืน VRAM แล้ว · unload ${res.unloaded} โมเดล${strataStopped ? " · หยุด Strata แล้ว" : ""}${vr != null ? ` · GPU ${Number(vr).toFixed(0)} MiB` : ""}`
        : `Unload ไม่สำเร็จ: ${(res.errors || []).join(", ") || res.error || ""}`, !res.ok);
      state.signatures.loaded = "";
      await Promise.all([refreshStatus(), refreshModels()]);
    } catch (e) {
      toast(`Unload all ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function abortGeneration() {
    if (state.chat.controller) {
      try { state.chat.controller.abort(); } catch {}
    }
    try {
      const res = await api("/api/abort", { method: "POST", body: "{}" });
      toast(res.aborted ? `ยกเลิก ${res.aborted} stream แล้ว` : "ไม่มี generation ที่กำลังทำงาน");
      $("chatPhase").textContent = "stopped";
    } catch (e) {
      toast(`Abort ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  // ------------------------------------------------------------------ presets
  async function loadPresets(force = false) {
    try {
      const res = await api("/api/presets");
      state.presets = res.presets || [];
      renderPresets();
      renderPresetEditor();
    } catch (e) {
      const box = $("presetList");
      if (box) box.innerHTML = `<p class="muted">โหลด presets ไม่ได้: ${esc(e.message)}</p>`;
    }
  }

  function renderPresets() {
    const box = $("presetList");
    if (!box) return;
    box.textContent = "";
    if (!state.presets.length) {
      box.innerHTML = `<p class="muted">ยังไม่มี preset — กด “จัดการ presets” เพื่อสร้าง</p>`;
      return;
    }
    for (const p of state.presets) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "preset-card";
      btn.dataset.id = p.id;
      btn.innerHTML = `
        <div class="pe">${esc(p.emoji || "⚡")}</div>
        <div class="pn">${esc(p.name)}</div>
        <div class="pm">${esc(p.unload_all ? "unload all models" : (p.model || "—"))}</div>
        <div class="pmeta">
          ${p.unload_all ? '<span class="mini">free VRAM</span>' : `<span class="mini">ctx ${fmtNum(p.context_length)}</span>`}
          ${p.unload_all ? "" : `<span class="mini">t ${p.temperature}</span>`}
        </div>`;
      btn.addEventListener("click", () => applyPreset(p, btn));
      box.appendChild(btn);
    }
  }

  async function applyPreset(p, btn) {
    if (btn) btn.classList.add("loading");
    if (p.unload_all) {
      try {
        await unloadAllModels(true);
        if (p.goto_chat) setTab("chat");
      } finally {
        if (btn) btn.classList.remove("loading");
      }
      return;
    }
    if (!p.model) {
      toast("Preset นี้ยังไม่ได้เลือกโมเดล", true);
      if (btn) btn.classList.remove("loading");
      return;
    }
    // apply sampler / chat controls immediately
    $("chatTemp").value = p.temperature;
    $("chatTopP").value = p.top_p;
    $("chatContext").value = p.context_length || 8192;
    $("chatSystem").value = p.system_prompt || "";
    if (p.reasoning) $("chatReasoning").value = p.reasoning;
    state.chat.lastResponseId = null;
    const pm = modelByKey(p.model) || {};
    toast(pm.backend === "strata"
      ? `กำลังเริ่ม Strata สำหรับ ${p.model} — หยุดโมเดลใน llama-swap ก่อนแล้วเริ่มเซิร์ฟเวอร์แยกพอร์ต`
      : `กำลังโหลด ${p.model} ผ่าน llama-swap…`);
    try {
      const res = await api("/api/load", {
        method: "POST",
        body: JSON.stringify({ model: p.model }),
      });
      const secs = res.elapsed_seconds ?? res.load_time_seconds;
      const portBits = res.backend === "strata" && res.port != null ? ` · Strata port ${res.port}` : "";
      toast(`โหลด ${p.model} แล้ว${secs != null ? ` · ${Number(secs).toFixed(1)} s` : ""}${portBits}`);
      try { localStorage.setItem("arch-local-ai.model", p.model); } catch {}
      state.signatures.loaded = "";
      await Promise.all([refreshStatus(), refreshModels()]);
      setChatModelValue(p.model);
      if (p.goto_chat) setTab("chat");
    } catch (e) {
      toast(`โหลด preset ไม่สำเร็จ: ${e.message}`, true);
    } finally {
      if (btn) btn.classList.remove("loading");
    }
  }

  function renderPresetEditor() {
    const box = $("presetListEditor");
    if (!box) return;
    box.textContent = "";
    if (!state.presets.length) {
      box.innerHTML = `<p class="muted">ยังไม่มี preset</p>`;
      return;
    }
    for (const p of state.presets) {
      const row = document.createElement("div");
      row.className = "preset-editor-row";
      const label = document.createElement("div");
      label.innerHTML = `<b>${esc(p.emoji || "⚡")} ${esc(p.name)}</b> <span class="muted small mono">${esc(p.unload_all ? "unload all" : p.model || "—")}</span>`;
      const actions = document.createElement("div");
      actions.className = "actions";
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "btn ghost small";
      edit.textContent = "แก้ไข";
      edit.addEventListener("click", () => fillPresetForm(p));
      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn danger small";
      del.textContent = "ลบ";
      del.addEventListener("click", () => deletePreset(p));
      actions.append(edit, del);
      row.append(label, actions);
      box.appendChild(row);
    }
  }

  function fillPresetForm(p) {
    $("presetId").value = p.id || "";
    $("presetName").value = p.name || "";
    $("presetEmoji").value = p.emoji || "⚡";
    $("presetModel").value = p.model || "";
    $("presetContext").value = p.context_length ?? 8192;
    $("presetTemp").value = p.temperature ?? 0.7;
    $("presetTopP").value = p.top_p ?? 0.95;
    $("presetReasoning").value = p.reasoning || "";
    $("presetGotoChat").value = p.goto_chat ? "true" : "false";
    $("presetSystem").value = p.system_prompt || "";
    $("presetUnload").checked = !!p.unload_all;
    $("presetKeepEmbedding").checked = !!p.keep_embedding;
    document.querySelectorAll(".preset-card").forEach((c) => c.classList.toggle("editing", c.dataset.id === p.id));
  }

  function clearPresetForm() {
    $("presetId").value = "";
    $("presetForm").reset();
    $("presetEmoji").value = "⚡";
    $("presetContext").value = 8192;
    $("presetTemp").value = 0.7;
    $("presetTopP").value = 0.95;
    $("presetGotoChat").value = "true";
    document.querySelectorAll(".preset-card").forEach((c) => c.classList.remove("editing"));
  }

  async function savePreset(ev) {
    ev.preventDefault();
    const preset = {
      id: $("presetId").value || undefined,
      name: $("presetName").value.trim(),
      emoji: $("presetEmoji").value.trim() || "⚡",
      model: $("presetModel").value,
      context_length: Number($("presetContext").value) || 0,
      temperature: Number($("presetTemp").value),
      top_p: Number($("presetTopP").value),
      reasoning: $("presetReasoning").value,
      goto_chat: $("presetGotoChat").value === "true",
      system_prompt: $("presetSystem").value,
      unload_all: $("presetUnload").checked,
      keep_embedding: $("presetKeepEmbedding").checked,
    };
    if (!preset.name) { toast("ใส่ชื่อ preset ก่อน", true); return; }
    try {
      const res = await api("/api/presets", { method: "POST", body: JSON.stringify({ preset }) });
      state.presets = res.presets || state.presets;
      renderPresets();
      renderPresetEditor();
      fillPresetForm(res.preset || preset);
      toast(`บันทึก preset “${preset.name}” แล้ว`);
    } catch (e) {
      toast(`บันทึก preset ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function deletePreset(p) {
    if (!confirm(`ลบ preset “${p.name}”?`)) return;
    try {
      const res = await api("/api/presets/delete", { method: "POST", body: JSON.stringify({ id: p.id }) });
      state.presets = res.presets || [];
      renderPresets();
      renderPresetEditor();
      clearPresetForm();
      toast("ลบ preset แล้ว");
    } catch (e) {
      toast(`ลบ preset ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function resetPresets() {
    if (!confirm("คืน Quick Presets เป็นค่าเริ่มต้น? (preset ที่สร้างเองจะหาย)")) return;
    try {
      const res = await api("/api/presets/reset", { method: "POST", body: "{}" });
      state.presets = res.presets || [];
      renderPresets();
      renderPresetEditor();
      clearPresetForm();
      toast("คืนค่า presets เริ่มต้นแล้ว");
    } catch (e) {
      toast(`Reset ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function exportPresets() {
    try {
      const data = await api("/api/presets/export");
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-");
      a.href = url;
      a.download = `local-ai-presets-${stamp}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
      toast(`Export ${data.count ?? (data.presets || []).length} presets แล้ว`);
    } catch (e) {
      toast(`Export presets ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function importPresets(file) {
    if (!file) return;
    let parsed;
    try {
      parsed = JSON.parse(await file.text());
    } catch (e) {
      toast(`ไฟล์ preset JSON ไม่ถูกต้อง: ${e.message}`, true);
      return;
    }
    const count = Array.isArray(parsed)
      ? parsed.length
      : Array.isArray(parsed && parsed.presets)
        ? parsed.presets.length
        : parsed && parsed.preset ? 1 : 0;
    if (!count) { toast("ไม่พบ presets ในไฟล์ JSON นี้", true); return; }
    if (!confirm(`Import ${count} presets?\n\nระบบจะเพิ่มเป็นรายการใหม่ ไม่ทับ preset เดิม`)) return;
    try {
      const res = await api("/api/presets/import", { method: "POST", body: JSON.stringify(parsed) });
      state.presets = res.presets || state.presets;
      renderPresets();
      renderPresetEditor();
      toast(`Import ${res.imported} presets แล้ว${res.skipped ? ` · ข้าม ${res.skipped}` : ""}`);
    } catch (e) {
      toast(`Import presets ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  // ------------------------------------------------------------------ models
  function parseProxyPort(proxy) {
    if (!proxy) return null;
    try {
      const u = new URL(String(proxy), location.origin);
      return u.port || null;
    } catch {
      return null;
    }
  }

  function collectLoadedInstances() {
    const out = [];
    for (const m of state.models) {
      for (const inst of m.loaded_instances || []) {
        const cfg = inst.config || {};
        out.push({
          m,
          inst,
          cfg,
          isStrata: cfg.backend === "strata" || !!cfg.strata,
        });
      }
    }
    return out;
  }

  function renderModelsLoaded(loadedInstances) {
    const box = $("modelsLoadedList");
    const badge = $("modelsLoadedCount");
    if (badge) badge.textContent = String(loadedInstances.length);
    if (!box) return;
    box.textContent = "";
    if (!loadedInstances.length) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "ยังไม่มีโมเดลที่โหลดไว้";
      box.appendChild(p);
      return;
    }
    for (const { m, inst, cfg, isStrata } of loadedInstances) {
      const row = document.createElement("div");
      row.className = "loaded-item";
      const left = document.createElement("div");
      const name = document.createElement("div");
      name.className = "model-name";
      name.textContent = m.display_name || m.key;
      const meta = document.createElement("div");
      meta.className = "meta";
      const bits = [];
      if (isStrata) {
        bits.push("Strata");
        const port = cfg.port ?? m.strata_effective_port ?? m.strata_port;
        if (port != null) bits.push(`port ${port}`);
        const pid = cfg.pid ?? m.strata_pid;
        if (pid != null) bits.push(`PID ${pid}`);
        if (cfg.external ?? m.strata_external) bits.push("external");
        else if (cfg.managed ?? m.strata_managed) bits.push("managed");
      } else {
        bits.push(m.key);
        const port = cfg.port ?? parseProxyPort(cfg.proxy);
        if (port) bits.push(`port ${port}`);
        bits.push(cfg.state ? `state ${cfg.state}` : "llama-swap");
      }
      if (cfg.context_length != null) bits.push(`ctx ${fmtNum(cfg.context_length)}`);
      meta.textContent = bits.filter(Boolean).join(" · ");
      left.append(name, meta);
      const actions = document.createElement("div");
      actions.className = "actions";
      const b = document.createElement("button");
      b.type = "button";
      b.className = "btn danger small";
      b.textContent = "Unload";
      b.addEventListener("click", () => unloadModel(inst.id || m.key));
      actions.appendChild(b);
      row.append(left, actions);
      box.appendChild(row);
    }
  }

  async function refreshModels(options = {}) {
    if (state.modelsBusy) {
      state.modelsPending = true;
      state.modelsPendingRescan = !!(options && options.rescan) || !!state.modelsPendingRescan;
      return;
    }
    const rescan = !!(options && options.rescan);
    state.modelsBusy = true;
    try {
      const data = await api(`/api/models${rescan ? "?refresh=1" : ""}`);
      state.models = data.models || [];
      state.auxiliary = data.auxiliary || [];
      state.auxSupported = data.aux_supported || {};
      state.strataFiles = data.strata_files || [];
      for (const f of state.strataFiles) {
        const job = f && f.prepare_job;
        const key = f && (f.key || f.id);
        if (key && job && ["queued", "running"].includes(job.status) && !state.strataPrepare.polls[key]) {
          pollStrataPrepare(key, job.id);
        }
      }
      const nextSignature = JSON.stringify({
        models: state.models,
        auxiliary: state.auxiliary,
        aux_supported: state.auxSupported,
        strata_files: state.strataFiles,
      });
      const changed = nextSignature !== modelsListSignature;
      const forceRender = !!(options && options.forceRender);
      // Skip rebuilding the model list when polling returns identical data,
      // and defer rebuilds while the user is focused inside / has opened a
      // Companion panel.  The next poll after it closes will pick up changes.
      if (rescan || (changed && (forceRender || !isCompanionUiBusy()))) {
        modelsListSignature = nextSignature;
        renderModels();
        renderModelSelects();
        applyPendingChatModel();
      }
      if (rescan && data.resync && data.resync.ok === false) {
        const detail = data.resync.error || data.resync.sudo_error || data.resync.output || "unknown";
        toast(`สแกนโมเดลไม่สำเร็จ: ${detail}`, true);
      }
    } catch (e) {
      const body = $("modelsBody");
      if (body) body.innerHTML = `<tr><td colspan="8" class="muted">Cannot load models: ${esc(e.message)}</td></tr>`;
    } finally {
      state.modelsBusy = false;
      if (state.modelsPending) {
        const pendingRescan = !!state.modelsPendingRescan;
        state.modelsPending = false;
        state.modelsPendingRescan = false;
        setTimeout(() => { refreshModels({ rescan: pendingRescan }); }, 120);
      }
    }
  }

  function filteredModels() {
    const q = ($("modelSearch").value || "").trim().toLowerCase();
    const type = $("modelType").value;
    const loadedOnly = $("modelLoadedOnly").checked;
    const hiddenByStrata = new Set(
      filteredStrataFiles()
        .map((f) => (f && (f.model_key || f.linked_model)) || "")
        .filter(Boolean),
    );
    return state.models.filter((m) => {
      if (hiddenByStrata.has(m.key)) return false;
      if (type !== "all" && m.type !== type) return false;
      if (loadedOnly && !(m.loaded_instances || []).length) return false;
      if (q) {
        const hay = `${m.key} ${m.display_name || ""} ${m.publisher || ""} ${m.quantization?.name || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function filteredStrataFiles() {
    const q = ($("modelSearch").value || "").trim().toLowerCase();
    const type = $("modelType").value;
    const loadedOnly = $("modelLoadedOnly").checked;
    if (loadedOnly) return [];
    if (type !== "all" && type !== "strata") return [];
    return (state.strataFiles || []).filter((f) => {
      if (!f || typeof f !== "object") return false;
      if (!q) return true;
      const hay = `${f.key || ""} ${f.id || ""} ${f.display_name || ""} ${f.filename || ""} ${f.publisher || ""} ${f.rel_path || ""}`.toLowerCase();
      return hay.includes(q);
    });
  }

  function strataPrepareJobFor(f) {
    if (!f) return null;
    const key = f.key || f.id || "";
    const local = (state.strataPrepare.jobs || {})[key] || null;
    const server = f.prepare_job || null;
    if (local && server) {
      return (server.started || 0) > (local.started || 0) ? server : local;
    }
    return local || server;
  }

  async function pollStrataPrepare(fileKey, jobId) {
    if (!fileKey || !jobId) return;
    if (state.strataPrepare.polls[fileKey]) {
      clearTimeout(state.strataPrepare.polls[fileKey]);
      delete state.strataPrepare.polls[fileKey];
    }
    state.strataPrepare.polls[fileKey] = -1;
    const tick = async () => {
      try {
        const res = await api(`/api/strata-files/prepare/status?id=${encodeURIComponent(jobId)}`);
        const job = res && res.job;
        if (!job) throw new Error("ไม่พบงาน Prepare");
        state.strataPrepare.jobs[fileKey] = job;
        renderModels();
        if (["queued", "running"].includes(job.status)) {
          state.strataPrepare.polls[fileKey] = setTimeout(tick, 1000);
          return;
        }
        delete state.strataPrepare.polls[fileKey];
        await refreshModels();
        if (job.status === "done") {
          toast(`Prepare ${job.filename || fileKey} เสร็จแล้ว — พร้อมโหลดผ่าน llama-swap`);
        } else {
          toast(`Prepare ไม่สำเร็จ: ${job.error || job.latest_log || job.status}`, true);
        }
      } catch (e) {
        delete state.strataPrepare.polls[fileKey];
        renderModels();
        if (e && e.status !== 404) await refreshModels();
      }
    };
    tick();
  }

  async function startStrataPrepare(f) {
    if (!f) return;
    const key = f.key || f.id || "";
    if (!key) return;
    if (state.strataPrepare.busy[key]) return;
    state.strataPrepare.busy[key] = true;
    renderModels();
    try {
      const res = await api("/api/strata-files/prepare", {
        method: "POST",
        body: JSON.stringify({ file: key }),
      });
      if (res.already_prepared) {
        toast(`Prepare ไว้อยู่แล้ว (${res.model_key || key})`);
        await refreshModels();
        return;
      }
      const job = res && res.job;
      if (job) {
        state.strataPrepare.jobs[key] = job;
        toast(`เริ่ม Prepare ${f.filename || f.display_name || key}…`);
        renderModels();
        if (job.id) pollStrataPrepare(key, job.id);
      } else {
        await refreshModels();
      }
    } catch (e) {
      if (e && e.status === 409 && e.body && e.body.needs_install) {
        toast("ยังไม่ได้ติดตั้ง Strata — เริ่มขั้นตอนติดตั้ง Strata ก่อน", true);
        state.strataPrepare.busy[key] = false;
        renderModels();
        await startComponentInstall("strata");
        return;
      }
      toast(`เริ่ม Prepare ไม่สำเร็จ: ${e.message}`, true);
    } finally {
      state.strataPrepare.busy[key] = false;
      renderModels();
    }
  }

  function renderStrataFileRow(f) {
    const key = f.key || f.id || "";
    const tr = document.createElement("tr");
    tr.dataset.strataFile = key;
    const installed = !!f.strata_installed;
    const prepared = !!f.prepared;
    const ready = !!f.ready;
    const linked = ready && f.model_key ? modelByKey(f.model_key) : null;
    const job = strataPrepareJobFor(f);
    const active = !!(job && ["queued", "running"].includes(job.status)) || !!f.prepare_active;
    const failed = !!(job && job.status === "error");
    const busy = !!state.strataPrepare.busy[key];
    const loaded = !!(linked && (linked.loaded_instances || []).length);

    const tdName = document.createElement("td");
    const nm = document.createElement("div");
    nm.className = "model-name";
    nm.textContent = f.display_name || f.filename || key || "Strata";
    const sub = document.createElement("div");
    sub.className = "model-sub";
    const subBits = [key, "STRATA"];
    if (f.rel_path) subBits.push(f.rel_path);
    else if (f.filename) subBits.push(f.filename);
    if (f.model_key) subBits.push(`model ${f.model_key}`);
    sub.textContent = subBits.filter(Boolean).join(" · ");
    tdName.append(nm, sub);
    const hint = document.createElement("div");
    hint.className = "ctx";
    if (!installed) {
      hint.textContent = "ยังไม่ได้ติดตั้ง Strata backend — กด “ติดตั้ง Strata” เพื่อเริ่มติดตั้ง";
    } else if (!prepared) {
      hint.textContent = "ไฟล์แพ็ก Strata — กด Prepare เพื่อเตรียม run config ก่อนโหลดผ่าน llama-swap";
    } else if (!ready) {
      hint.textContent = "Prepare แล้ว — รอซิงก์ llama-swap หรือกด Prepare อีกครั้งเพื่อซิงก์";
    } else {
      hint.textContent = `พร้อมโหลดผ่าน llama-swap${f.run_config_name ? ` · ${f.run_config_name}` : ""}`;
    }
    tdName.appendChild(hint);

    if (job && (active || failed || !ready)) {
      const prep = document.createElement("div");
      prep.className = "strata-prepare";
      const pct = clamp(Number(job.percent ?? (job.progress && job.progress.percent)) || 0, 0, 100);
      const label = document.createElement("div");
      label.className = "strata-prepare-label";
      const titleBits = [];
      if (active) titleBits.push("กำลัง Prepare");
      else if (failed) titleBits.push("Prepare ไม่สำเร็จ");
      else titleBits.push(job.status === "done" ? "Prepare เสร็จแล้ว" : `Prepare (${job.status || "—"})`);
      if (job.mode && job.mode !== "prepare") titleBits.push(job.mode);
      titleBits.push(`${Math.round(pct)}%`);
      label.textContent = titleBits.join(" · ");
      const track = document.createElement("div");
      track.className = "strata-progress";
      const bar = document.createElement("div");
      bar.className = "strata-progress-bar";
      bar.style.width = `${pct}%`;
      track.appendChild(bar);
      const latest = document.createElement("div");
      latest.className = "ctx strata-prepare-latest";
      latest.textContent =
        job.error ||
        job.latest_log ||
        (job.progress && (job.progress.title || job.progress.message)) ||
        job.status ||
        "";
      prep.append(label, track, latest);
      const lines = Array.isArray(job.output) ? job.output.slice(-10) : [];
      if (lines.length) {
        const log = document.createElement("pre");
        log.className = "strata-prepare-log";
        log.textContent = lines.join("\n");
        prep.appendChild(log);
        requestAnimationFrame(() => { log.scrollTop = log.scrollHeight; });
      }
      tdName.appendChild(prep);
    }

    const tdType = document.createElement("td");
    const tp = document.createElement("span");
    tp.className = "pill strata";
    tp.textContent = "strata";
    tdType.appendChild(tp);

    const tdParams = document.createElement("td");
    tdParams.textContent = "—";

    const tdQuant = document.createElement("td");
    tdQuant.textContent = "STRATA";

    const tdSize = document.createElement("td");
    tdSize.className = "mono";
    tdSize.textContent = fmtBytes(f.size_bytes);
    tdSize.title = f.path || f.link_path || "";

    const tdCtx = document.createElement("td");
    tdCtx.className = "ctx";
    const effCtx = linked
      ? (linked.context_length ?? linked.default_context_length ?? linked.max_context_length)
      : null;
    tdCtx.textContent = effCtx != null ? fmtNum(effCtx) : "—";

    const tdState = document.createElement("td");
    const pill = document.createElement("span");
    pill.className = "pill";
    const detail = document.createElement("div");
    detail.className = "ctx";
    if (!installed) {
      pill.classList.add("warn");
      pill.textContent = "ยังไม่ได้ติดตั้ง Strata";
      detail.textContent = "ต้องติดตั้ง Strata backend ก่อน";
    } else if (active) {
      pill.classList.add("warn");
      pill.textContent = "กำลัง Prepare";
      detail.textContent = job && job.latest_log ? job.latest_log : "กำลังเตรียมโมเดล…";
    } else if (!prepared) {
      pill.classList.add("warn");
      pill.textContent = "strata pack";
      detail.textContent = "ยังไม่ Prepare";
    } else if (!ready) {
      pill.classList.add("warn");
      pill.textContent = "รอซิงก์ llama-swap";
      detail.textContent = f.model_key ? f.model_key : "Prepare แล้ว";
    } else if (loaded) {
      pill.classList.add("loaded");
      pill.textContent = "loaded";
      const inst = (linked.loaded_instances || [])[0] || {};
      const cfg = inst.config || {};
      const bits = [];
      if (cfg.context_length != null) bits.push(`ctx ${fmtNum(cfg.context_length)}`);
      const port = cfg.port ?? parseProxyPort(cfg.proxy);
      if (port) bits.push(`port ${port}`);
      bits.push(cfg.flags || "llama-swap");
      detail.textContent = bits.join(" · ");
    } else {
      pill.classList.add("good");
      pill.textContent = "พร้อมใช้งาน";
      detail.textContent = f.model_key ? `llama-swap · ${f.model_key}` : "llama-swap";
    }
    if (failed && job && job.error) {
      const err = document.createElement("div");
      err.className = "ctx error-text";
      err.textContent = String(job.error);
      tdState.append(pill, detail, err);
    } else {
      tdState.append(pill, detail);
    }

    const tdAct = document.createElement("td");
    const actions = document.createElement("div");
    actions.className = "actions";
    if (!installed) {
      const install = document.createElement("button");
      install.className = "btn small";
      install.type = "button";
      install.textContent = "ติดตั้ง Strata";
      install.title = "ติดตั้ง Strata Terminal (~/.local/bin/strata)";
      install.addEventListener("click", () => startComponentInstall("strata"));
      actions.appendChild(install);
    } else if (!ready) {
      const prepBtn = document.createElement("button");
      prepBtn.className = "btn small";
      prepBtn.type = "button";
      prepBtn.disabled = active || busy;
      prepBtn.textContent = active ? "กำลัง Prepare…" : (prepared ? "Prepare (ซิงก์)" : "Prepare");
      prepBtn.title = "Prepare ไฟล์ .strata และสร้าง run config สำหรับ llama-swap";
      prepBtn.addEventListener("click", () => startStrataPrepare(f));
      actions.appendChild(prepBtn);
    } else {
      if (linked && loaded) {
        for (const inst of linked.loaded_instances) {
          const b = document.createElement("button");
          b.className = "btn danger small";
          b.type = "button";
          b.textContent = "Unload";
          b.addEventListener("click", () => unloadModel(inst.id));
          actions.appendChild(b);
        }
      } else {
        const load = document.createElement("button");
        load.className = "btn small";
        load.type = "button";
        load.textContent = "Load";
        load.disabled = !linked;
        if (!linked) load.title = "ยังไม่พบโมเดลใน registry — กด Refresh";
        load.addEventListener("click", () => { if (linked) openLoadModal(linked); });
        actions.appendChild(load);
      }
      const gear = document.createElement("button");
      gear.className = "btn ghost small";
      gear.type = "button";
      gear.disabled = !linked;
      gear.innerHTML = '<svg class="ic" aria-hidden="true"><use href="#i-sliders"/></svg>';
      gear.title = "ตั้งค่าโมเดล (load: context/flags + thinking/sampling)";
      gear.addEventListener("click", () => { if (linked) openModelSettings(linked); });
      actions.appendChild(gear);
    }
    const del = document.createElement("button");
    del.className = "btn danger-ghost small";
    del.type = "button";
    del.innerHTML = '<svg class="ic" aria-hidden="true"><use href="#i-x"/></svg>';
    del.title = "ลบไฟล์ .strata ออกจากดิสก์";
    del.addEventListener("click", () => deleteStrataFile(f));
    actions.appendChild(del);
    tdAct.appendChild(actions);

    tr.append(tdName, tdType, tdParams, tdQuant, tdSize, tdCtx, tdState, tdAct);
    return tr;
  }

  const AUX_KINDS = ["draft", "vision", "ple", "mtp"];
  // Survive renderModels() rebuilds: keep the Companion <details> panel open
  // for each model the user expanded instead of letting polling close it.
  const expandedCompanions = new Set();
  let modelsListSignature = "";

  function companionCardKey(m) {
    return String((m && (m.key || m.id || m.display_name)) || "");
  }

  function isCompanionUiBusy() {
    if (state.activeTab !== "models") return false;
    const active = document.activeElement;
    if (
      active &&
      typeof active.closest === "function" &&
      active.closest("#modelsBody .aux-controls, #modelsBody .model-details-body")
    ) {
      return true;
    }
    return !!document.querySelector("#modelsBody details.model-details[open]");
  }

  function auxKindLabel(kind) {
    const map = { draft: "Draft", vision: "Vision", ple: "PLE", mtp: "MTP" };
    const k = String(kind || "").toLowerCase();
    return map[k] || String(kind || "").toUpperCase();
  }

  function auxBadgeLabel(kind, on) {
    if (kind === "draft") return on ? "Draft (ON)" : "Draft (OFF)";
    if (kind === "vision") return on ? "Vision (ON)" : "Vision (OFF)";
    return `${auxKindLabel(kind)} (${on ? "ON" : "OFF"})`;
  }

  function auxChoicesFor(m, kind) {
    const aux = (m && m.auxiliary) || {};
    const arr = Array.isArray(aux[kind]) ? aux[kind] : [];
    const out = [];
    const seen = new Set();
    for (const a of arr) {
      if (!a || !(a.path || a.link_path)) continue;
      const pth = String(a.path || a.link_path || "");
      if (seen.has(pth)) continue;
      seen.add(pth);
      out.push(a);
    }
    // Unmatched/orphan companion files can be manually paired from the same
    // multi-version dropdown on the main model card.
    for (const a of state.auxiliary || []) {
      if (!a || String(a.type || "") !== kind) continue;
      if (Array.isArray(a.model_ids) && a.model_ids.length) continue;
      const pth = String(a.path || a.link_path || "");
      if (!pth || seen.has(pth)) continue;
      seen.add(pth);
      out.push({ ...a, orphan: true });
    }
    return out;
  }

  function modelAuxState(m, kind) {
    const sel = (m && m.aux_selected && m.aux_selected[kind]) || null;
    const choices = auxChoicesFor(m, kind);
    const hasConfig = !!(m && m.aux_config && m.aux_config[kind] != null);
    const builtin = !!(kind === "mtp" && m && m.mtp_builtin);
    const present = !!(sel && (sel.path || sel.filename || sel.builtin || builtin)) || choices.length > 0 || hasConfig || builtin;
    const on = !!(sel && sel.enabled && (sel.path || (builtin && !sel.path) || sel.builtin));
    return { sel, choices, present, on, builtin };
  }

  async function saveModelAux(m, auxPayload) {
    try {
      const res = await api("/api/model-settings", {
        method: "POST",
        body: JSON.stringify({ model: m.key || m.id, aux: auxPayload, resync: true }),
      });
      const r = res && res.resync;
      if (r && r.ok === false) {
        const detail = r.error || (r.output ? String(r.output).slice(-180) : "") || "unknown";
        toast(`บันทึก Companion แล้ว แต่ resync/restart llama-swap ไม่สำเร็จ: ${detail}`, true);
      } else {
        toast("บันทึก Companion แล้ว — llama-swap reload/restart ทันที");
      }
      await refreshModels({ forceRender: true });
    } catch (e) {
      toast(`บันทึก Companion ไม่สำเร็จ: ${e.message}`, true);
      await refreshModels({ forceRender: true });
    }
  }

  function renderModelAuxControls(m) {
    const box = document.createElement("div");
    box.className = "aux-controls";
    const selectedMap = (m && m.aux_selected) || {};
    const appliedMap = (m && m.aux_flags_applied) || {};
    const supportedMap = (m && m.aux_supported) || {};
    for (const kind of AUX_KINDS) {
      const choices = auxChoicesFor(m, kind);
      const sel = selectedMap[kind] || null;
      const selPath = String((sel && sel.path) || "");
      const hasConfig = !!(m && m.aux_config && m.aux_config[kind] != null);
      const mtpBuiltin = !!(kind === "mtp" && m && m.mtp_builtin);
      if (!choices.length && !selPath && !hasConfig && !mtpBuiltin) continue;
      const row = document.createElement("div");
      row.className = "aux-control";
      row.dataset.kind = kind;
      const label = document.createElement("span");
      label.className = "aux-kind";
      label.textContent = auxKindLabel(kind);
      const select = document.createElement("select");
      select.className = "input aux-select";
      select.title = `เลือกรุ่น/ไฟล์ ${auxKindLabel(kind)} ที่จะส่งให้ llama-server`;
      const addOpt = (value, text) => {
        const o = document.createElement("option");
        o.value = value;
        o.textContent = text;
        select.appendChild(o);
      };
      const autoFirst = choices.find((a) => !auxFileLooksOld(a.filename || baseName(a.path))) || choices[0];
      const autoLabel = autoFirst
        ? (autoFirst.filename || baseName(autoFirst.path))
        : (mtpBuiltin ? "MTP ในตัวโมเดล" : "");
      addOpt("__auto__", `อัตโนมัติ${autoLabel ? ` (${autoLabel})` : ""}`);
      addOpt("__off__", "ปิด");
      if (mtpBuiltin) addOpt("__builtin__", "MTP ในตัวโมเดล");
      for (const a of choices) {
        const p = String(a.path || a.link_path || "");
        const suffix = a.orphan ? " · ยังไม่จับคู่" : "";
        addOpt(`file:${p}`, `${a.filename || baseName(p)}${suffix}`);
      }
      if (selPath && !choices.some((a) => String(a.path || a.link_path || "") === selPath)) {
        addOpt(`file:${selPath}`, `${sel.filename || baseName(selPath)}${sel.missing ? " (ไม่พบไฟล์)" : ""}`);
      }
      let val = "__auto__";
      if (sel && sel.auto === false) {
        if (!sel.enabled) val = "__off__";
        else if (selPath) val = `file:${selPath}`;
        else if (mtpBuiltin) val = "__builtin__";
        else val = "__auto__";
      }
      select.value = val;
      if (![...select.options].some((o) => o.value === val)) select.value = "__auto__";
      select.dataset.auxSelect = kind;
      const stopBubble = (ev) => ev.stopPropagation();
      select.addEventListener("click", stopBubble);
      select.addEventListener("mousedown", stopBubble);
      const toggle = document.createElement("label");
      toggle.className = "check aux-toggle";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = sel ? !!sel.enabled : true;
      cb.dataset.auxToggle = kind;
      const cbText = document.createElement("span");
      cbText.textContent = cb.checked ? "ON" : "OFF";
      toggle.append(cb, cbText);
      cb.addEventListener("click", stopBubble);
      cb.addEventListener("mousedown", stopBubble);
      toggle.addEventListener("click", stopBubble);
      cb.addEventListener("change", () => { cbText.textContent = cb.checked ? "ON" : "OFF"; });
      select.addEventListener("change", () => {
        const v = select.value;
        let payload;
        if (v === "__auto__") {
          payload = { [kind]: null };
        } else if (v === "__off__") {
          payload = { [kind]: { path: "", enabled: false } };
        } else if (v === "__builtin__") {
          payload = { [kind]: { path: "", enabled: true } };
        } else {
          payload = { [kind]: { path: v.slice(5), enabled: true } };
        }
        saveModelAux(m, payload);
      });
      cb.addEventListener("change", () => {
        const checked = cb.checked;
        let path = "";
        if (select.value.startsWith("file:")) path = select.value.slice(5);
        else if (selPath) path = selPath;
        else if (autoFirst) path = String(autoFirst.path || autoFirst.link_path || "");
        const canUseBuiltin = mtpBuiltin;
        if (checked && !path && !canUseBuiltin) {
          cb.checked = false;
          cbText.textContent = "OFF";
          toast(`ไม่พบไฟล์ ${auxKindLabel(kind)} สำหรับเปิดใช้`, true);
          return;
        }
        saveModelAux(m, { [kind]: { path, enabled: checked } });
      });
      row.addEventListener("click", stopBubble);
      row.addEventListener("mousedown", stopBubble);
      row.append(label, toggle, select);
      const applied = appliedMap[kind];
      const warnBits = [];
      const expectedFlag = kind === "draft" ? "-md" : (kind === "vision" ? "--mmproj" : (kind === "mtp" ? "--spec-type draft-mtp" : ""));
      if (sel && sel.enabled) {
        if (applied && applied.applied === false) {
          if (applied.reason === "flag_unsupported" || (!supportedMap[kind] && !expectedFlag)) {
            warnBits.push(`llama-server ไม่รองรับ flag ${auxKindLabel(kind)} — จะไม่ถูกส่ง`);
          } else if (applied.reason === "missing_file" || sel.missing) {
            warnBits.push("ไม่พบไฟล์ที่เลือก");
          } else {
            warnBits.push(applied.reason || "ไม่ได้ส่ง flag");
          }
        } else if (sel.missing) {
          warnBits.push("ไม่พบไฟล์ที่เลือก");
        } else if (expectedFlag && applied && applied.applied) {
          let flagText = "";
          if (kind === "draft") flagText = "-md … -ngld 99";
          else if (kind === "vision") flagText = "--mmproj …";
          else if (kind === "mtp") {
            if (applied.builtin) flagText = "--spec-type draft-mtp";
            else if (applied.spec_type === "draft-mtp" || applied.spec_type) flagText = "-md … -ngld 99 --spec-type draft-mtp";
            else flagText = applied.flag ? `${applied.flag} …` : "";
          }
          if (flagText) {
            const note = document.createElement("span");
            note.className = "aux-flag-note mono";
            note.textContent = flagText;
            row.appendChild(note);
          }
        }
      }
      if (warnBits.length) {
        const warn = document.createElement("div");
        warn.className = "aux-warn";
        warn.append("⚠ ");
        warnBits.forEach((bit, idx) => {
          if (idx) warn.append(" · ");
          const span = document.createElement("span");
          span.textContent = bit;
          warn.appendChild(span);
        });
        row.appendChild(warn);
      }
      box.appendChild(row);
    }
    return box;
  }

  function auxFileLooksOld(name) {
    return /(?:^|[-_.])(old|legacy|deprecated|backup)(?=[-_.]|$)/i.test(String(name || ""));
  }

  function baseName(p) {
    return String(p || "").replace(/\\/g, "/").split("/").pop() || "";
  }

  async function deleteAuxFile(a) {
    if (!a) return;
    const label = a.filename || baseName(a.path);
    if (!confirm(`ลบไฟล์ ${auxKindLabel(a.type)} “${label}” ออกจากดิสก์ถาวร?\n\nไม่สามารถกู้คืนได้`)) return;
    try {
      const res = await api("/api/auxiliary/delete", {
        method: "POST",
        body: JSON.stringify({ path: a.path, type: a.type, confirm: true }),
      });
      toast(`ลบ ${label} แล้ว · คืนพื้นที่ ${fmtBytes(res.freed_bytes || 0)}`);
      await refreshModels();
    } catch (e) {
      toast(`ลบไฟล์ companion ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function deleteStrataFile(f) {
    if (!f) return;
    const label = f.filename || f.display_name || f.key;
    if (!confirm(`ลบไฟล์ .strata “${label}” ออกจากดิสก์ถาวร?\n\nไม่สามารถกู้คืนได้`)) return;
    try {
      const res = await api("/api/models/delete", {
        method: "POST",
        body: JSON.stringify({ model: f.key || f.id, confirm: true }),
      });
      toast(`ลบ ${label} แล้ว · คืนพื้นที่ ${fmtBytes(res.freed_bytes || 0)}`);
      await refreshModels();
    } catch (e) {
      toast(`ลบไฟล์ .strata ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  function renderJoinedText(el, parts) {
    el.textContent = "";
    const items = (parts || []).filter(Boolean);
    items.forEach((part, idx) => {
      if (idx) el.append(" · ");
      const span = document.createElement("span");
      span.textContent = String(part);
      el.appendChild(span);
    });
  }

  function renderAuxiliaryPanels() {
    const auxBox = $("auxList");
    if (auxBox) {
      const aux = state.auxiliary || [];
      const orphans = aux.filter((a) => !(Array.isArray(a.model_ids) && a.model_ids.length));
      if ($("auxCount")) $("auxCount").textContent = String(orphans.length);
      const sup = state.auxSupported || {};
      const supBox = $("auxSupported");
      if (supBox) {
        supBox.textContent = "";
        AUX_KINDS.forEach((k, idx) => {
          const flag = sup[k] || (k === "draft" ? "-md" : (k === "vision" ? "--mmproj" : ""));
          if (idx) supBox.append(" · ");
          const bit = document.createElement("span");
          bit.textContent = `${auxKindLabel(k)}: ${flag || "ไม่รองรับ"}`;
          supBox.appendChild(bit);
        });
      }
      auxBox.textContent = "";
      if (!orphans.length) {
        auxBox.innerHTML = `<p class="muted">ไม่มีไฟล์ที่ต้องจับคู่</p>`;
      } else {
        const mainModels = (state.models || []).filter((m) => m && m.loadable !== false);
        for (const a of orphans) {
          const row = document.createElement("div");
          row.className = "hf-file";
          row.dataset.auxOrphan = a.type || "";
          const left = document.createElement("div");
          const name = document.createElement("div");
          name.className = "hf-name";
          name.textContent = a.filename || baseName(a.path);
          const sub = document.createElement("div");
          sub.className = "hf-sub";
          const matched = Array.isArray(a.model_ids) && a.model_ids.length
            ? `จับคู่: ${a.model_ids.join(", ")}`
            : "ยังไม่จับคู่กับโมเดลใด (missing / orphan)";
          renderJoinedText(sub, [
            auxKindLabel(a.type),
            fmtBytes(a.size_bytes),
            a.family_key ? `family ${a.family_key}` : null,
            matched,
          ]);
          left.append(name, sub);
          if (a.rel_path) {
            const rel = document.createElement("div");
            rel.className = "hf-sub mono";
            rel.textContent = a.rel_path;
            left.appendChild(rel);
          }
          const right = document.createElement("div");
          right.className = "hf-right";
          if (mainModels.length) {
            const pairSel = document.createElement("select");
            pairSel.className = "input aux-select orphan-pair-select";
            pairSel.title = "เลือกโมเดลหลักเพื่อจับคู่ companion นี้";
            for (const m of mainModels) {
              const o = document.createElement("option");
              o.value = m.key || m.id;
              o.textContent = m.display_name || m.key || m.id;
              pairSel.appendChild(o);
            }
            const pairBtn = document.createElement("button");
            pairBtn.type = "button";
            pairBtn.className = "btn small";
            pairBtn.textContent = "จับคู่";
            pairBtn.title = "จับคู่ companion นี้กับโมเดลที่เลือก";
            pairBtn.addEventListener("click", () => {
              const target = (state.models || []).find((m) => (m.key || m.id) === pairSel.value);
              if (!target) return;
              saveModelAux(target, {
                [a.type]: { path: a.path, enabled: true },
              });
            });
            right.append(pairSel, pairBtn);
          }
          const del = document.createElement("button");
          del.type = "button";
          del.className = "btn danger-ghost small";
          del.textContent = "ลบไฟล์";
          del.addEventListener("click", () => deleteAuxFile(a));
          right.appendChild(del);
          row.append(left, right);
          auxBox.appendChild(row);
        }
      }
    }
    const sfBox = $("strataFilesList");
    if (sfBox) {
      const files = state.strataFiles || [];
      if ($("strataFilesCount")) $("strataFilesCount").textContent = String(files.length);
      sfBox.textContent = "";
      if (!files.length) {
        sfBox.innerHTML = `<p class="muted">ยังไม่มีไฟล์ .strata</p>`;
      } else {
        for (const f of files) {
          const row = document.createElement("div");
          row.className = "hf-file";
          const left = document.createElement("div");
          const name = document.createElement("div");
          name.className = "hf-name";
          name.textContent = f.filename || f.display_name || f.key;
          const sub = document.createElement("div");
          sub.className = "hf-sub";
          renderJoinedText(sub, [
            "STRATA",
            fmtBytes(f.size_bytes),
            f.rel_path || f.path || null,
            f.loadable === false ? "ไม่โหลดผ่าน llama-swap โดยตรง" : null,
          ]);
          left.append(name, sub);
          const right = document.createElement("div");
          right.className = "hf-right";
          const pill = document.createElement("span");
          pill.className = "pill embedding";
          pill.textContent = "strata file";
          const del = document.createElement("button");
          del.type = "button";
          del.className = "btn danger-ghost small";
          del.textContent = "ลบไฟล์";
          del.addEventListener("click", () => deleteStrataFile(f));
          right.append(pill, del);
          row.append(left, right);
          sfBox.appendChild(row);
        }
      }
    }
  }

  function renderModels() {
    const body = $("modelsBody");
    if (!body) return;
    body.textContent = "";
    renderAuxiliaryPanels();
    const rows = filteredModels();
    const strataRows = filteredStrataFiles();
    renderModelsLoaded(collectLoadedInstances());
    const totalCount = (state.models || []).length + (state.strataFiles || []).length;
    $("modelsCount").textContent = `${rows.length + strataRows.length} / ${totalCount}`;

    if (!rows.length && !strataRows.length) {
      body.innerHTML = `<tr><td colspan="8" class="muted">ไม่พบโมเดล</td></tr>`;
      return;
    }

    for (const m of rows) {
      const tr = document.createElement("tr");
      tr.dataset.model = m.key || "";
      const loaded = (m.loaded_instances || []).length > 0;
      if (loaded) tr.classList.add("row-loaded");

      const tdName = document.createElement("td");
      const nm = document.createElement("div");
      nm.className = "model-name";
      nm.textContent = m.display_name || m.key;
      const sub = document.createElement("div");
      sub.className = "model-sub";
      const subBits = [m.key];
      if (m.strata_native) subBits.push("strata native");
      if (m.backend === "strata") {
        subBits.push("Strata backend");
        subBits.push(`port ${m.strata_effective_port ?? m.strata_port ?? "—"}`);
        if (m.strata_pid != null) subBits.push(`PID ${m.strata_pid}`);
        if (m.strata_external) subBits.push("external");
        else if (m.strata_managed) subBits.push("managed");
        if (m.strata_fallback_port != null) subBits.push(`fallback ${m.strata_fallback_port}`);
      }
      sub.textContent = subBits.join(" · ");
      tdName.append(nm, sub);

      // Collapsed card surface: only main model identity + small badges.
      const badgeRow = document.createElement("div");
      badgeRow.className = "model-badges";
      for (const kind of AUX_KINDS) {
        const st = modelAuxState(m, kind);
        if (!st.present) continue;
        const badge = document.createElement("span");
        badge.className = `badge aux-badge ${st.on ? "on" : "off"}`;
        badge.dataset.auxBadge = kind;
        badge.textContent = auxBadgeLabel(kind, st.on);
        badge.title = st.sel && st.sel.filename
          ? `${auxKindLabel(kind)}: ${st.sel.filename} · ${st.on ? "ON" : "OFF"}`
          : `${auxKindLabel(kind)} ${st.on ? "ON" : "OFF"}`;
        badgeRow.appendChild(badge);
      }
      if (m.sharded || Number(m.shard_count) > 1) {
        const partsCount = Number(m.shard_count) || (m.shard_parts || []).length || 1;
        const pBadge = document.createElement("span");
        pBadge.className = "badge parts-badge";
        pBadge.dataset.partsBadge = String(partsCount);
        pBadge.textContent = `${partsCount} Parts`;
        badgeRow.appendChild(pBadge);
      }
      if (m.sharded && m.shard_complete === false) {
        const inc = document.createElement("span");
        inc.className = "badge warn";
        inc.textContent = "incomplete";
        badgeRow.appendChild(inc);
      }
      if (badgeRow.childElementCount) tdName.appendChild(badgeRow);

      // Expanded details panel: companion toggles/version dropdowns and the
      // hidden split-part list (name + size + per-part delete).
      const shardParts = Array.isArray(m.shard_parts) ? m.shard_parts.filter(Boolean) : [];
      const hasAuxControls = AUX_KINDS.some((kind) => modelAuxState(m, kind).present);
      if (hasAuxControls || shardParts.length || (m.sharded && m.shard_complete === false)) {
        const modelKey = companionCardKey(m);
        const details = document.createElement("details");
        details.className = "model-details";
        details.dataset.modelKey = modelKey;
        details.open = expandedCompanions.has(modelKey);
        details.addEventListener("toggle", () => {
          if (details.open) expandedCompanions.add(modelKey);
          else expandedCompanions.delete(modelKey);
        });
        const summary = document.createElement("summary");
        summary.addEventListener("click", (ev) => ev.stopPropagation());
        const summaryBits = ["Companions"];
        if (shardParts.length) summaryBits.push(`${shardParts.length} parts`);
        summary.textContent = summaryBits.join(" · ");
        details.appendChild(summary);
        const detailsBody = document.createElement("div");
        detailsBody.className = "model-details-body";
        if (m.sharded && m.shard_complete === false) {
          const missing = (m.shard_missing || []).map((x) => baseName(x)).filter(Boolean);
          const warn = document.createElement("div");
          warn.className = "ctx error-text";
          warn.textContent = `⚠ ชุดไฟล์ไม่ครบ — ขาด ${missing.length || "?"} ส่วน${missing.length ? `: ${missing.join(", ")}` : ""}`;
          warn.title = (m.shard_missing || []).join("\n");
          detailsBody.appendChild(warn);
        }
        if (hasAuxControls) {
          const auxControls = renderModelAuxControls(m);
          if (auxControls.childElementCount) detailsBody.appendChild(auxControls);
        }
        if (shardParts.length) {
          const partsBox = document.createElement("div");
          partsBox.className = "shard-parts";
          const partsHead = document.createElement("div");
          partsHead.className = "shard-parts-head";
          partsHead.textContent = "Split GGUF parts (ซ่อนไว้ — อ้างอิง/ลบแต่ละส่วน)";
          partsBox.appendChild(partsHead);
          for (const part of shardParts) {
            const partName = part.name || baseName(part.path || part.link_path || "");
            const prow = document.createElement("div");
            prow.className = "shard-part-row";
            prow.dataset.part = partName;
            const pname = document.createElement("span");
            pname.className = "shard-part-name mono";
            pname.textContent = partName;
            pname.title = part.path || part.link_path || partName;
            const psize = document.createElement("span");
            psize.className = "shard-part-size mono";
            psize.textContent = part.exists === false ? "missing" : fmtBytes(Number(part.size_bytes) || 0);
            const pdel = document.createElement("button");
            pdel.type = "button";
            pdel.className = "btn danger-ghost small";
            pdel.textContent = "ลบส่วน";
            pdel.title = `ลบ ${partName} ออกจากดิสก์`;
            pdel.disabled = part.exists === false;
            pdel.addEventListener("click", () => deleteModelPart(m, part));
            prow.append(pname, psize, pdel);
            partsBox.appendChild(prow);
          }
          detailsBody.appendChild(partsBox);
        }
        details.appendChild(detailsBody);
        tdName.appendChild(details);
      }

      const tdType = document.createElement("td");
      const tp = document.createElement("span");
      tp.className = `pill ${m.type || ""}`;
      tp.textContent = m.type === "embedding" ? "embedding" : (m.type || "?");
      tdType.appendChild(tp);

      const tdParams = document.createElement("td");
      tdParams.textContent = m.params_string || "—";

      const tdQuant = document.createElement("td");
      tdQuant.textContent = m.quantization?.name || "—";

      const tdSize = document.createElement("td");
      tdSize.className = "mono";
      const liveRes = strataActiveResourceFor(m);
      if (liveRes) {
        tdSize.textContent = fmtStrataResources(liveRes);
        tdSize.title = `Strata live resource (${liveRes.processes?.length || 0} processes) · RAM ${fmtNum(liveRes.ram_bytes)} B · VRAM ${fmtNum(liveRes.vram_bytes)} B`;
      } else {
        tdSize.textContent = fmtBytes(m.size_bytes);
      }
      const tdCtx = document.createElement("td");
      tdCtx.className = "ctx";
      const effCtx = m.context_length ?? m.default_context_length ?? m.max_context_length;
      const maxCtx = m.max_context_length ?? effCtx;
      tdCtx.textContent = effCtx != null ? `${fmtNum(effCtx)} / ${fmtNum(maxCtx)}` : "—";
      tdCtx.title = `context ที่ใช้ ${fmtNum(effCtx)} · สูงสุด ${fmtNum(maxCtx)}${m.load_customized ? " · ตั้งค่าเอง" : ""}`;

      const tdState = document.createElement("td");
      if (loaded) {
        const inst = m.loaded_instances[0] || {};
        const cfg = inst.config || {};
        const isStrataLoaded = cfg.backend === "strata" || !!cfg.strata;
        const pill = document.createElement("span");
        pill.className = "pill loaded";
        pill.textContent = isStrataLoaded ? "Strata" : "loaded";
        const detail = document.createElement("div");
        detail.className = "ctx";
        if (isStrataLoaded) {
          const sPort = cfg.port ?? m.strata_effective_port ?? m.strata_port ?? "—";
          const sPid = cfg.pid ?? m.strata_pid;
          const parts = [
            `ctx ${fmtNum(cfg.context_length ?? m.strata_context_length)}`,
            `Strata port ${sPort}`,
          ];
          if (sPid != null) parts.push(`PID ${sPid}`);
          if (m.strata_external) parts.push("external");
          else if (m.strata_managed) parts.push("managed");
          if (m.strata_fallback_port != null) parts.push(`fallback ${m.strata_fallback_port}`);
          if (m.loaded_instances.length > 1) parts.push("llama-swap");
          detail.textContent = parts.join(" · ");
        } else {
          const port = cfg.port ?? parseProxyPort(cfg.proxy);
          const bits = [`ctx ${fmtNum(cfg.context_length)}`];
          if (port) bits.push(`port ${port}`);
          if (cfg.state && cfg.state !== "ready") bits.push(cfg.state);
          bits.push(cfg.flags || "llama-swap");
          detail.textContent = bits.join(" · ");
          detail.title = detail.textContent;
        }
        tdState.append(pill, detail);
      } else {
        const pill = document.createElement("span");
        pill.className = "pill";
        if (m.backend === "strata") {
          const st = strataStateLabel(m);
          const cls = st === "ผิดพลาด" ? "down" : (st === "กำลังทำงาน" ? "up" : "warn");
          pill.textContent = st;
          pill.classList.add(cls);
        } else {
          pill.textContent = "not loaded";
        }
        tdState.appendChild(pill);
        const detailBits = [];
        if (m.load_customized) detailBits.push(`ctx ${fmtNum(m.context_length)} · custom`);
        if (m.backend === "strata") {
          const p = m.strata_effective_port ?? m.strata_port;
          if (p != null) detailBits.push(`port ${p}`);
          if (m.strata_fallback_port != null) detailBits.push(`fallback ${m.strata_fallback_port}`);
        }
        if (detailBits.length) {
          const detail = document.createElement("div");
          detail.className = "ctx";
          detail.textContent = detailBits.join(" · ");
          tdState.appendChild(detail);
        }
        if (m.backend === "strata" && m.strata_error) {
          const err = document.createElement("div");
          err.className = "ctx error-text";
          err.textContent = String(m.strata_error);
          tdState.appendChild(err);
        }
      }

      const tdAct = document.createElement("td");
      const actions = document.createElement("div");
      actions.className = "actions";
      if (loaded) {
        for (const inst of m.loaded_instances) {
          const b = document.createElement("button");
          b.className = "btn danger small";
          b.type = "button";
          b.textContent = "Unload";
          b.addEventListener("click", () => unloadModel(inst.id));
          actions.appendChild(b);
        }
      } else {
        const b = document.createElement("button");
        b.className = "btn small";
        b.type = "button";
        b.textContent = "Load";
        if (m.sharded && m.shard_complete === false) {
          b.disabled = true;
          const missing = (m.shard_missing || []).map((x) => baseName(x)).filter(Boolean);
          b.title = `ชุดไฟล์ GGUF ยังไม่ครบ — ขาด: ${missing.join(", ") || "?"}`;
        }
        b.addEventListener("click", () => openLoadModal(m));
        actions.appendChild(b);
      }
      const gear = document.createElement("button");
      gear.className = "btn ghost small";
      gear.type = "button";
      gear.innerHTML = '<svg class="ic" aria-hidden="true"><use href="#i-sliders"/></svg>';
      gear.title = "ตั้งค่าโมเดล (load: context/flags + thinking/sampling)";
      gear.addEventListener("click", () => openModelSettings(m));
      actions.appendChild(gear);

      if (!m.strata_native) {
        const del = document.createElement("button");
        del.className = "btn danger-ghost small";
        del.type = "button";
        del.innerHTML = '<svg class="ic" aria-hidden="true"><use href="#i-x"/></svg>';
        del.title = "ลบโมเดลออกจากดิสก์";
        del.addEventListener("click", () => deleteModel(m));
        actions.appendChild(del);
      }

      tdAct.appendChild(actions);
      tr.append(tdName, tdType, tdParams, tdQuant, tdSize, tdCtx, tdState, tdAct);
      body.appendChild(tr);
    }
    for (const f of strataRows) {
      body.appendChild(renderStrataFileRow(f));
    }
  }

  function modelByKey(key) {
    return state.models.find((m) => m.key === key) || null;
  }

  function renderModelSelects() {
    const llms = state.models.filter((m) => m.type !== "embedding");
    const fill = (sel, { allowEmpty = false, emptyLabel = "— ไม่เลือก —" } = {}) => {
      if (!sel) return;
      const prev = sel.value;
      sel.textContent = "";
      if (allowEmpty) {
        const o = document.createElement("option");
        o.value = "";
        o.textContent = emptyLabel;
        sel.appendChild(o);
      }
      const loaded = llms.filter((m) => (m.loaded_instances || []).length);
      const rest = llms.filter((m) => !(m.loaded_instances || []).length);
      const add = (m, groupLabel) => {
        let group = sel.querySelector(`optgroup[data-label="${groupLabel}"]`);
        if (!group) {
          group = document.createElement("optgroup");
          group.dataset.label = groupLabel;
          group.label = groupLabel;
          sel.appendChild(group);
        }
        const opt = document.createElement("option");
        opt.value = m.key;
        opt.textContent = `${m.display_name || m.key}${m.quantization?.name ? ` · ${m.quantization.name}` : ""}`;
        group.appendChild(opt);
      };
      if (loaded.length) loaded.forEach((m) => add(m, "Loaded"));
      if (rest.length) rest.forEach((m) => add(m, "Available (JIT load)"));
      if (prev && [...sel.options].some((o) => o.value === prev)) sel.value = prev;
      else if (loaded.length) sel.value = loaded[0].key;
      else if (llms.length) sel.value = llms[0].key;
    };
    fill($("chatModel"));
    fill($("chatModelQuick"));
    fill($("presetModel"), { allowEmpty: true });
    renderStrataFlow();
    updateChatEmptyModel();
  }

  async function unloadModel(instanceId) {
    try {
      const res = await api("/api/unload", { method: "POST", body: JSON.stringify({ instance_id: instanceId }) });
      if (res && res.backend === "strata") {
        const portBits = res.port != null ? ` · port ${res.port}` : "";
        const msg = res.stopped
          ? `หยุด Strata แล้ว · ${res.model || instanceId}${portBits}`
          : (res.note || (res.external
              ? "Strata ที่รันอยู่เป็นโปรเซสภายนอก — Dashboard จะไม่หยุดให้"
              : (res.already_stopped || res.skipped ? "Strata หยุดอยู่แล้ว" : "ข้ามการหยุด Strata")));
        toast(msg, !res.ok);
      } else if (res && res.strata_stop && res.strata_stop.stopped) {
        toast(`Unloaded ${instanceId} · หยุด Strata แล้ว`);
      } else {
        toast(`Unloaded ${instanceId}`);
      }
      state.signatures.loaded = "";
      await Promise.all([refreshModels(), refreshStatus()]);
    } catch (e) {
      toast(`Unload failed: ${e.message}`, true);
    }
  }

  async function deleteModel(m) {
    if (m && m.strata_native) {
      toast("โมเดลนี้เป็นโมเดลของ Strata (strata-*.json) — ไม่สามารถลบผ่าน Dashboard ได้", true);
      return;
    }
    const name = m.display_name || m.key;
    const gb = m.size_bytes ? (m.size_bytes / (1024 ** 3)).toFixed(1) : null;
    const extra = gb ? `\n\nจะคืนพื้นที่ประมาณ ${gb} GB` : "";
    if (!confirm(`ลบโมเดล “${name}” ออกจากดิสก์ถาวร?${extra}\n\nไม่สามารถกู้คืนได้`)) return;
    try {
      const res = await api("/api/models/delete", {
        method: "POST",
        body: JSON.stringify({ model: m.key, confirm: true }),
      });
      toast(`ลบ ${name} แล้ว · คืนพื้นที่ ${res.freed_gb ?? "?"} GB`);
      await Promise.all([refreshModels(), refreshStatus()]);
      loadPresets();
    } catch (e) {
      toast(`ลบโมเดลไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function deleteModelPart(m, part) {
    if (!m || !part) return;
    const label = part.name || baseName(part.path || part.link_path || "");
    const size = fmtBytes(Number(part.size_bytes) || 0);
    if (!confirm(`ลบส่วน GGUF “${label}” (${size}) ออกจากดิสก์ถาวร?\n\nไม่สามารถกู้คืนได้`)) return;
    try {
      const res = await api("/api/models/delete", {
        method: "POST",
        body: JSON.stringify({ model: m.key, part: part.name || part.path, confirm: true }),
      });
      toast(`ลบส่วน ${label} แล้ว · คืนพื้นที่ ${fmtBytes(res.freed_bytes || 0)}`);
      await Promise.all([refreshModels(), refreshStatus()]);
    } catch (e) {
      toast(`ลบส่วน GGUF ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  // ------------------------------------------------------------------ strata catalog / downloads
  const STRATA_ACTIVE_STATUSES = ["queued", "running", "cancelling"];
  const STRATA_JOB_STATUS_CLASS = {
    done: "up",
    error: "down",
    cancelled: "",
    queued: "warn",
    running: "warn",
    cancelling: "warn",
  };

  function strataJobActive(job) {
    return !!job && STRATA_ACTIVE_STATUSES.includes(String(job.status || ""));
  }

  function fmtStrataGb(n) {
    const v = Number(n);
    if (n == null || !Number.isFinite(v)) return "—";
    return `${v.toFixed(2)} GB`;
  }

  function strataCatalogDiskInfo() {
    const cat = state.strataCatalog;
    const disk = (cat.data && cat.data.disk) || cat.disk || null;
    if (!disk) return null;
    const freeGb = disk.free_gb != null ? Number(disk.free_gb) : Number(disk.free_bytes || 0) / 1e9;
    return {
      freeGb: Number.isFinite(freeGb) ? freeGb : 0,
      freeBytes: Number(disk.free_bytes || 0),
      disk,
    };
  }

  function strataModelInsufficient(m) {
    const disk = strataCatalogDiskInfo();
    if (!disk || !m) return false;
    const need = Number(
      m.size_bytes != null ? m.size_bytes : (Number(m.download_gb ?? m.size_gb) * 1e9 || 0)
    );
    return need > 0 && disk.freeBytes > 0 && need > disk.freeBytes;
  }

  async function loadStrataCatalog(force = false) {
    const cat = state.strataCatalog;
    if (cat.busy) return cat.data;
    cat.busy = true;
    if (!cat.loaded) renderStrataCatalog();
    try {
      const res = await api(`/api/strata/catalog${force ? "?refresh=1" : ""}`);
      cat.data = res || {};
      cat.ok = !!(res && res.ok === true);
      cat.strataInstalled = !res || res.strata_installed !== false;
      cat.models = Array.isArray(res && res.models) ? res.models : [];
      cat.families = Array.isArray(res && res.families) ? res.families : [];
      cat.disk = res && res.disk ? res.disk : null;
      cat.error = cat.ok
        ? null
        : ((res && res.error) || "ไม่สามารถแสดงแคตตาล็อกโมเดล Strata ได้");
      cat.loaded = true;
      if (res && res.active_job) resumeStrataInstallJob(res.active_job);
      return cat.data;
    } catch (e) {
      cat.ok = false;
      cat.loaded = true;
      cat.error = e.message || "ไม่สามารถแสดงแคตตาล็อกโมเดล Strata ได้";
      cat.models = [];
      cat.families = [];
      return null;
    } finally {
      cat.busy = false;
      renderStrataCatalog();
    }
  }

  async function refreshStrataCatalogManual() {
    const res = await loadStrataCatalog(true);
    if (res && state.strataCatalog.ok) {
      toast("อัปเดตแคตตาล็อก Strata แล้ว");
    } else if (state.strataCatalog.error) {
      toast(`รีเฟรชแคตตาล็อก Strata ไม่สำเร็จ: ${state.strataCatalog.error}`, true);
    }
  }

  function renderStrataCatalog() {
    const body = $("strataCatalogBody");
    if (!body) return;
    const cat = state.strataCatalog;
    const countEl = $("strataCatalogCount");
    if (countEl) {
      const installed = Number((cat.data && cat.data.installed_count) || 0);
      countEl.textContent = cat.loaded && cat.ok
        ? `${cat.models.length} โมเดล · ติดตั้งแล้ว ${installed}`
        : "";
    }
    const diskEl = $("strataCatalogDisk");
    const diskInfo = strataCatalogDiskInfo();
    if (diskEl) {
      diskEl.textContent = diskInfo ? `พื้นที่ว่าง ${fmtStrataGb(diskInfo.freeGb)}` : "—";
      diskEl.title = diskInfo && diskInfo.disk && diskInfo.disk.path ? String(diskInfo.disk.path) : "";
    }
    const statusEl = $("strataCatalogStatus");
    if (statusEl) {
      if (!cat.loaded) statusEl.textContent = "กำลังโหลดแคตตาล็อกโมเดล Strata…";
      else if (!cat.strataInstalled) statusEl.textContent = "ต้องติดตั้ง Strata ก่อนจึงจะดาวน์โหลดโมเดลได้";
      else if (!cat.ok) statusEl.textContent = "ไม่สามารถแสดงแคตตาล็อกโมเดล Strata ได้";
      else statusEl.textContent = "เลือกโมเดล Strata เพื่อดาวน์โหลดและติดตั้งบนเครื่องนี้ — โมเดลที่ติดตั้งแล้วจะแสดงในตาราง Models ด้านบน";
    }
    const errEl = $("strataCatalogError");
    if (errEl) {
      if (cat.loaded && cat.error) {
        errEl.textContent = cat.error;
        errEl.classList.remove("hidden");
      } else {
        errEl.textContent = "";
        errEl.classList.add("hidden");
      }
    }
    body.textContent = "";
    if (!cat.loaded) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 5;
      td.className = "muted";
      td.textContent = "กำลังโหลด…";
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }
    if (!cat.models.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 5;
      td.className = "muted";
      td.textContent = cat.ok ? "ไม่พบโมเดลในแคตตาล็อก Strata" : "ไม่สามารถแสดงแคตตาล็อกโมเดลได้";
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }
    const activeJob = strataJobActive(cat.job) ? cat.job : null;
    const diskNow = strataCatalogDiskInfo();
    for (const m of cat.models) {
      const tr = document.createElement("tr");

      const tdName = document.createElement("td");
      const nm = document.createElement("div");
      nm.className = "model-name";
      nm.textContent = m.display_name || m.name || m.key;
      const sub = document.createElement("div");
      sub.className = "model-sub";
      const bits = [m.key];
      if (m.experimental) bits.push("experimental");
      if (m.images === false) bits.push("text-only");
      sub.textContent = bits.filter(Boolean).join(" · ");
      tdName.append(nm, sub);

      const tdQuant = document.createElement("td");
      const qp = document.createElement("span");
      qp.className = "pill llm";
      qp.textContent = m.quant || m.format || m.model || "—";
      tdQuant.appendChild(qp);

      const tdSize = document.createElement("td");
      tdSize.className = "mono";
      const sizeGb = m.download_gb ?? m.size_gb ?? (m.size_bytes ? m.size_bytes / 1e9 : null);
      tdSize.textContent = fmtStrataGb(sizeGb);

      const tdStatus = document.createElement("td");
      const badge = document.createElement("span");
      badge.className = `badge ${m.installed ? "up" : "warn"}`;
      badge.textContent = m.installed ? "ติดตั้งแล้ว" : "ยังไม่ได้ติดตั้ง";
      tdStatus.appendChild(badge);

      const tdAct = document.createElement("td");
      const act = document.createElement("div");
      act.className = "strata-act-cell";
      if (m.installed) {
        const dash = document.createElement("span");
        dash.className = "muted";
        dash.textContent = "—";
        act.appendChild(dash);
      } else {
        const insufficient = strataModelInsufficient(m);
        const btn = document.createElement("button");
        btn.className = "btn small";
        btn.type = "button";
        btn.textContent = "ดาวน์โหลดโมเดลนี้";
        let disabledTitle = "";
        if (!cat.strataInstalled || !cat.ok) {
          disabledTitle = "ต้องติดตั้ง Strata ก่อนจึงจะดาวน์โหลดโมเดลได้";
        } else if (activeJob) {
          disabledTitle = "มีงานดาวน์โหลด Strata กำลังทำงานอยู่ — รอให้เสร็จหรือยกเลิกก่อน";
        } else if (insufficient && diskNow) {
          disabledTitle = `พื้นที่ดิสก์ไม่พอ (ต้องใช้ ${fmtStrataGb(sizeGb)} · เหลือ ${fmtStrataGb(diskNow.freeGb)})`;
        }
        btn.disabled = !!disabledTitle || cat.starting;
        if (disabledTitle) btn.title = disabledTitle;
        btn.addEventListener("click", () => startStrataDownload(m.key));
        act.appendChild(btn);
        if (insufficient && diskNow) {
          const warn = document.createElement("span");
          warn.className = "strata-row-warn";
          warn.textContent = `พื้นที่ดิสก์ไม่พอ — ต้องใช้ ${fmtStrataGb(sizeGb)} แต่เหลือ ${fmtStrataGb(diskNow.freeGb)}`;
          act.appendChild(warn);
        }
      }
      tdAct.appendChild(act);
      tr.append(tdName, tdQuant, tdSize, tdStatus, tdAct);
      body.appendChild(tr);
    }
  }

  function stopStrataInstallPoll() {
    const cat = state.strataCatalog;
    if (cat.poll) {
      clearTimeout(cat.poll);
      cat.poll = null;
    }
    cat.pollingJob = null;
  }

  function resumeStrataInstallJob(job) {
    if (!job || !job.id) return;
    const cat = state.strataCatalog;
    if (cat.job && cat.job.id === job.id) {
      cat.job = { ...cat.job, ...job };
      renderStrataInstallJob();
      if (strataJobActive(cat.job)) pollStrataInstall(job.id);
      return;
    }
    if (strataJobActive(cat.job)) return;
    stopStrataInstallPoll();
    cat.job = { ...job };
    cat.notifiedJobKey = "";
    renderStrataInstallJob();
    renderStrataCatalog();
    if (strataJobActive(cat.job)) pollStrataInstall(job.id);
  }

  function pollStrataInstall(id) {
    const cat = state.strataCatalog;
    if (!id) return;
    if (cat.pollingJob === id) return;
    if (cat.poll) {
      clearTimeout(cat.poll);
      cat.poll = null;
    }
    cat.pollingJob = id;
    const schedule = (ms) => {
      cat.poll = setTimeout(() => {
        cat.poll = null;
        tick();
      }, ms);
    };
    const tick = async () => {
      if (cat.pollingJob !== id) return;
      if (!cat.job || cat.job.id !== id) {
        cat.pollingJob = null;
        return;
      }
      if (!strataJobActive(cat.job)) {
        cat.pollingJob = null;
        return;
      }
      try {
        const res = await api(`/api/strata/install/status?id=${encodeURIComponent(id)}`);
        if (cat.pollingJob !== id) return;
        const job = res.job || res;
        if (!job || String(job.id || job.job_id || "") !== id) return;
        cat.job = job;
        renderStrataInstallJob();
        if (strataJobActive(job)) {
          schedule(1000);
        } else {
          cat.pollingJob = null;
          handleStrataInstallFinished(job);
        }
      } catch (e) {
        if (cat.pollingJob !== id) return;
        if (e.status === 404) {
          cat.pollingJob = null;
          cat.job = null;
          renderStrataInstallJob();
          renderStrataCatalog();
          loadStrataCatalog(true);
          return;
        }
        const cur = cat.job && cat.job.id === id ? cat.job : null;
        if (cur && strataJobActive(cur)) schedule(2000);
        else cat.pollingJob = null;
      }
    };
    schedule(300);
  }

  function handleStrataInstallFinished(job) {
    if (!job || !job.id) return;
    const cat = state.strataCatalog;
    const nkey = `${job.id}:${job.status}`;
    if (cat.notifiedJobKey === nkey) {
      renderStrataCatalog();
      return;
    }
    cat.notifiedJobKey = nkey;
    const name = job.name || job.key || `${job.family || ""}/${job.model || ""}`;
    if (job.status === "done") {
      if (job.run_config) toast(`ติดตั้งโมเดล Strata เสร็จแล้ว: ${name}`);
      else toast("ติดตั้งเสร็จแล้ว แต่ไม่พบ run config ใหม่", true);
    } else if (job.status === "cancelled") {
      toast("ยกเลิกการดาวน์โหลดโมเดล Strata แล้ว");
    } else if (job.status === "error") {
      toast(`ดาวน์โหลดโมเดล Strata ไม่สำเร็จ: ${job.error || job.latest_log || "unknown"}`, true);
    }
    renderStrataCatalog();
    setTimeout(() => {
      Promise.allSettled([
        loadStrataCatalog(true),
        refreshModels(),
        loadComponents(true),
        loadStrataFlow(true),
      ]);
    }, 600);
  }

  async function startStrataDownload(key) {
    const cat = state.strataCatalog;
    const m = (cat.models || []).find((x) => x.key === key);
    if (!m) return;
    if (m.installed) {
      toast("โมเดล Strata นี้ติดตั้งอยู่แล้ว");
      await loadStrataCatalog(true);
      return;
    }
    if (cat.starting || strataJobActive(cat.job)) return;
    if (!cat.strataInstalled || !cat.ok) {
      toast("ต้องติดตั้ง Strata ก่อนจึงจะดาวน์โหลดโมเดลได้", true);
      return;
    }
    const diskInfo = strataCatalogDiskInfo();
    const sizeGb = m.download_gb ?? m.size_gb ?? (m.size_bytes ? m.size_bytes / 1e9 : null);
    const sizeTxt = fmtStrataGb(sizeGb);
    if (strataModelInsufficient(m)) {
      toast(`พื้นที่ดิสก์ไม่พอ — ต้องใช้ ${sizeTxt} แต่เหลือ ${fmtStrataGb(diskInfo ? diskInfo.freeGb : null)}`, true);
      return;
    }
    let detail;
    if (diskInfo) {
      const freeTxt = fmtStrataGb(diskInfo.freeGb);
      const afterGb = Math.max(0, diskInfo.freeGb - (Number(sizeGb) || 0));
      detail = `ว่าง ${freeTxt} · ต้องใช้ ${sizeTxt} · เหลือ ~${fmtStrataGb(afterGb)}\nติดตั้งผ่าน ~/.local/bin/strata (ไม่ใช้ sudo) — พร้อมใช้ใน Models ทันที`;
    } else {
      detail = `ต้องใช้ ${sizeTxt}\nติดตั้งผ่าน ~/.local/bin/strata (ไม่ใช้ sudo) — พร้อมใช้ใน Models ทันที`;
    }
    const ok = await uiConfirm({
      title: `ดาวน์โหลด ${m.display_name || m.name || m.key}?`,
      message: `จะดาวน์โหลดโมเดล Strata (${m.quant || m.model || "—"}) ขนาด ${sizeTxt} ไปยังเครื่องนี้`,
      detail,
      confirmText: "เริ่มดาวน์โหลด",
      danger: false,
    });
    if (!ok) return;
    cat.starting = true;
    renderStrataCatalog();
    try {
      const res = await api("/api/strata/install", {
        method: "POST",
        body: JSON.stringify({ confirm: true, family: m.family, model: m.model, key: m.key }),
      });
      const jobId = res.id || res.job_id || (res.job && res.job.id) || "";
      stopStrataInstallPoll();
      cat.job = res.job && res.job.id ? res.job : {
        id: jobId,
        family: m.family,
        model: m.model,
        key: m.key,
        name: m.display_name || m.name || m.key,
        quant: m.quant,
        size_bytes: m.size_bytes,
        download_gb: m.download_gb,
        status: "queued",
        percent: 0,
        latest_log: "เตรียมดาวน์โหลดโมเดล Strata…",
        output: [],
      };
      cat.notifiedJobKey = "";
      renderStrataInstallJob();
      toast("เริ่มดาวน์โหลดโมเดล Strata…");
      if (jobId) {
        cat.job.id = jobId;
        pollStrataInstall(jobId);
      }
    } catch (e) {
      const body = e.body || {};
      if (body.job && body.job.id) {
        cat.job = body.job;
        renderStrataInstallJob();
        if (strataJobActive(body.job)) pollStrataInstall(body.job.id);
      }
      if (["already_installed", "insufficient_disk", "model_not_found", "job_active"].includes(body.error_code)) {
        loadStrataCatalog(true);
      }
      toast(`เริ่มดาวน์โหลด Strata ไม่สำเร็จ: ${e.message}`, true);
    } finally {
      cat.starting = false;
      renderStrataCatalog();
    }
  }

  async function cancelStrataInstallJob() {
    const cat = state.strataCatalog;
    const job = cat.job;
    if (!job || !job.id || !strataJobActive(job)) return;
    const btn = $("strataInstallCancel");
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/strata/install/cancel", {
        method: "POST",
        body: JSON.stringify({ id: job.id }),
      });
      if (res && res.job) {
        cat.job = res.job;
        renderStrataInstallJob();
        renderStrataCatalog();
      }
      if (cat.job && strataJobActive(cat.job)) pollStrataInstall(cat.job.id);
      else if (cat.job) handleStrataInstallFinished(cat.job);
    } catch (e) {
      const body = e.body || {};
      if (body.job) {
        cat.job = body.job;
        renderStrataInstallJob();
        renderStrataCatalog();
      }
      if (e.status === 404 || body.error_code === "job_finished") {
        loadStrataCatalog(true);
      }
      toast(`ยกเลิกไม่สำเร็จ: ${e.message}`, true);
      if (strataJobActive(cat.job)) pollStrataInstall(cat.job.id);
    }
  }

  function renderStrataInstallJob() {
    const box = $("strataInstallBox");
    if (!box) return;
    const job = state.strataCatalog.job;
    if (!job) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    const name = job.name || job.key || `${job.family || ""}/${job.model || ""}`;
    if ($("strataInstallName")) $("strataInstallName").textContent = name;
    const status = String(job.status || "");
    const badge = $("strataInstallStatus");
    if (badge) {
      badge.textContent = status || "—";
      badge.className = `badge ${STRATA_JOB_STATUS_CLASS[status] || "warn"}`.trim();
    }
    const metaBits = [];
    if (job.family) metaBits.push(`${job.family} / ${job.model || ""}`);
    if (job.quant) metaBits.push(`quant ${job.quant}`);
    const gb = job.download_gb ?? (job.size_bytes ? job.size_bytes / 1e9 : null);
    if (gb != null && Number.isFinite(Number(gb))) metaBits.push(fmtStrataGb(gb));
    if (job.elapsed != null) metaBits.push(`${Number(job.elapsed).toFixed(0)}s`);
    if ($("strataInstallMeta")) $("strataInstallMeta").textContent = metaBits.join(" · ");
    const pct = clamp(Number(job.percent ?? (job.progress && job.progress.percent) ?? 0) || 0, 0, 100);
    setBar($("strataInstallBar"), pct, 101, 102);
    if ($("strataInstallPercent")) $("strataInstallPercent").textContent = `${Math.round(pct)}%`;
    if ($("strataInstallLatest")) $("strataInstallLatest").textContent = job.latest_log || "";
    const errEl = $("strataInstallError");
    if (errEl) {
      if (job.error) {
        errEl.textContent = job.error_hint ? `${job.error} — ${job.error_hint}` : job.error;
        errEl.classList.remove("hidden");
      } else {
        errEl.textContent = "";
        errEl.classList.add("hidden");
      }
    }
    const logEl = $("strataInstallLog");
    if (logEl) {
      const lines = Array.isArray(job.output) ? job.output : [];
      logEl.textContent = lines.join("\n");
      logEl.scrollTop = logEl.scrollHeight;
    }
    const cancelBtn = $("strataInstallCancel");
    if (cancelBtn) {
      const active = strataJobActive(job);
      const cancelling = status === "cancelling" || !!job.cancel_requested;
      cancelBtn.classList.toggle("hidden", !active);
      cancelBtn.disabled = !active || cancelling;
      cancelBtn.textContent = cancelling ? "กำลังยกเลิก…" : "ยกเลิก";
    }
  }

  // ------------------------------------------------------------------ load modal (llama-swap auto-load)
  const LOAD_ALL_KEYS = [
    "context_length", "gpu_layers", "flash_attention", "cache_type_k",
    "cache_type_v", "cache_reuse", "jinja", "batch_size", "ubatch_size",
    "threads", "threads_batch", "parallel", "n_cpu_moe", "mlock",
    "no_mmap", "extra_flags",
  ];
  const LOAD_QUICK_KEYS = [
    "context_length", "gpu_layers", "flash_attention",
    "cache_type_k", "cache_type_v", "cache_reuse",
    "n_cpu_moe", "extra_flags",
  ];
  const LOAD_FLASH_OPTIONS = ["on", "off", "auto"];
  const LOAD_CACHE_TYPE_OPTIONS = [
    "auto", "f32", "f16", "bf16", "q8_0", "q4_0", "q4_1",
    "q5_0", "q5_1", "iq4_nl",
  ];
  const DOT_LOOKALIKE_RE = /[•·∙⋅●○◦▪▫‣⁃･・。｡．․‥]/g;

  function normalizeExtraFlagsDots(raw) {
    const s = String(raw ?? "");
    const matches = s.match(DOT_LOOKALIKE_RE);
    if (!matches) return { value: s, changed: false, chars: [] };
    return {
      value: s.replace(DOT_LOOKALIKE_RE, "."),
      changed: true,
      chars: [...new Set(matches)],
    };
  }

  // `--n-cpu-moe` needs a number; remove duplicate/dangling copies from
  // Extra flags so the preview matches the config generated by the scanner.
  function stripNCpuMoeFlags(raw) {
    const s = String(raw ?? "");
    if (!s || !s.includes("n-cpu-moe")) return { value: s, n: null };
    let last = null;
    let out = s.replace(
      /(^|\s)--n-cpu-moe(?:=|\s+)([+-]?\d+)(?=\s|$)/g,
      (_m, pre, num) => {
        const n = Number(num);
        if (Number.isFinite(n)) last = n;
        return pre;
      }
    );
    out = out.replace(/(^|\s)--n-cpu-moe(?:=\S*)?(?=\s|$)/g, " ")
      .replace(/\s+/g, " ")
      .trim();
    return { value: out, n: last };
  }

  function extraFlagsIds(mode) {
    return mode === "ms"
      ? { input: "msExtraFlags", hint: "msExtraFlagsHint" }
      : { input: "loadExtraFlags", hint: "loadExtraFlagsHint" };
  }

  function updateExtraFlagsHint(mode, converted = false) {
    const { input, hint } = extraFlagsIds(mode);
    const el = $(input);
    const h = $(hint);
    if (!el || !h) return;
    const norm = normalizeExtraFlagsDots(el.value);
    if (!el.value.trim()) {
      h.classList.add("hidden");
      h.textContent = "";
      return;
    }
    if (norm.changed) {
      const chars = norm.chars.join(" ");
      h.textContent = converted
        ? `แปลงอักขระ ${chars} เป็น . (dot) อัตโนมัติแล้ว`
        : `⚠ พบอักขระหน้าตาคล้ายจุด (${chars}) ใน Extra flags — ระบบจะแปลงเป็น . อัตโนมัติเมื่อบันทึก`;
      h.classList.remove("hidden");
    } else {
      h.classList.add("hidden");
      h.textContent = "";
    }
  }

  function normalizeExtraFlagsField(mode) {
    const { input } = extraFlagsIds(mode);
    const el = $(input);
    if (!el) return false;
    const norm = normalizeExtraFlagsDots(el.value);
    if (norm.changed) {
      el.value = norm.value;
      updateExtraFlagsHint(mode, true);
      return true;
    }
    updateExtraFlagsHint(mode, false);
    return false;
  }

  function modelLoadDefaults(model) {
    const m = model || {};
    const d = {
      context_length: Number(m.default_context_length || m.context_length || m.max_context_length) || 16384,
      gpu_layers: 99,
      flash_attention: "on",
      cache_type_k: "q8_0",
      cache_type_v: "q8_0",
      cache_reuse: (m.size_class === "large" || Number(m.params_b) > 14) ? 256 : 0,
      jinja: true,
      batch_size: null,
      ubatch_size: null,
      threads: null,
      threads_batch: null,
      parallel: null,
      n_cpu_moe: null,
      mlock: false,
      no_mmap: false,
      extra_flags: "",
    };
    if (m.default_load && typeof m.default_load === "object") {
      for (const key of LOAD_ALL_KEYS) {
        if (key in m.default_load) d[key] = m.default_load[key];
      }
    }
    return d;
  }

  function loadFlagsPreview(eff) {
    const flags = [];
    flags.push(`-ngl ${Number(eff.gpu_layers ?? 99)}`);
    const fa = String(eff.flash_attention || "on").toLowerCase();
    if (LOAD_FLASH_OPTIONS.includes(fa)) flags.push(`-fa ${fa}`);
    const ctk = String(eff.cache_type_k || "auto").toLowerCase();
    if (LOAD_CACHE_TYPE_OPTIONS.includes(ctk) && ctk !== "auto") flags.push(`-ctk ${ctk}`);
    const ctv = String(eff.cache_type_v || "auto").toLowerCase();
    if (LOAD_CACHE_TYPE_OPTIONS.includes(ctv) && ctv !== "auto") flags.push(`-ctv ${ctv}`);
    flags.push(`-c ${Number(eff.context_length || 8192)}`);
    if (Number(eff.cache_reuse || 0) > 0) flags.push(`--cache-reuse ${Number(eff.cache_reuse)}`);
    if (eff.batch_size != null && eff.batch_size !== "") flags.push(`-b ${Number(eff.batch_size)}`);
    if (eff.ubatch_size != null && eff.ubatch_size !== "") flags.push(`-ub ${Number(eff.ubatch_size)}`);
    if (eff.threads != null && eff.threads !== "") flags.push(`-t ${Number(eff.threads)}`);
    if (eff.threads_batch != null && eff.threads_batch !== "") flags.push(`-tb ${Number(eff.threads_batch)}`);
    if (eff.parallel != null && eff.parallel !== "") flags.push(`-np ${Number(eff.parallel)}`);
    const extraInfo = stripNCpuMoeFlags(
      normalizeExtraFlagsDots(String(eff.extra_flags || "").trim()).value
    );
    const nCpuMoe = extraInfo.n != null
      ? extraInfo.n
      : (eff.n_cpu_moe != null && eff.n_cpu_moe !== "" ? Number(eff.n_cpu_moe) : null);
    if (nCpuMoe != null && Number.isFinite(nCpuMoe)) flags.push(`--n-cpu-moe ${nCpuMoe}`);
    if (eff.mlock) flags.push("--mlock");
    if (eff.no_mmap) flags.push("--no-mmap");
    flags.push(eff.jinja === false ? "--no-jinja" : "--jinja");
    if (extraInfo.value) flags.push(extraInfo.value);
    return flags.join(" ");
  }

  function parseLoadIntInRange(raw, label, min, max, { allowEmpty = false } = {}) {
    const s = String(raw ?? "").trim();
    if (s === "") {
      if (allowEmpty) return null;
      throw new Error(`${label} ต้องระบุตัวเลข`);
    }
    const n = Number(s);
    if (!Number.isFinite(n) || !Number.isInteger(n)) {
      throw new Error(`${label} ต้องเป็นจำนวนเต็ม`);
    }
    if (n < min || n > max) {
      throw new Error(`${label} ต้องอยู่ระหว่าง ${min.toLocaleString()}–${max.toLocaleString()}`);
    }
    return n;
  }

  function parseLoadIntOrDefault(id, label, min, max, fallback, strict) {
    const el = $(id);
    const raw = el ? el.value.trim() : "";
    if (raw === "") return fallback;
    try {
      return parseLoadIntInRange(raw, label, min, max);
    } catch (e) {
      if (strict) throw e;
      return fallback;
    }
  }

  function parseLoadIntOptional(id, label, min, max, strict) {
    const el = $(id);
    const raw = el ? el.value.trim() : "";
    if (raw === "") return null;
    try {
      return parseLoadIntInRange(raw, label, min, max);
    } catch (e) {
      if (strict) throw e;
      return null;
    }
  }

  function readLoadSelect(id, allowed, fallback, strict, label) {
    const el = $(id);
    const v = el ? String(el.value || "").toLowerCase() : "";
    if (allowed.includes(v)) return v;
    if (strict) throw new Error(`${label} ต้องเป็นหนึ่งใน ${allowed.join(" / ")}`);
    return fallback;
  }

  function syncPresetSelectValue(selectId, inputId) {
    const sel = $(selectId);
    const inp = $(inputId);
    if (!sel || !inp) return;
    const raw = inp.value.trim();
    const n = Number(raw);
    if (raw !== "" && Number.isFinite(n) && Number.isInteger(n) &&
        [...sel.options].some((o) => o.value === String(n))) {
      sel.value = String(n);
    } else {
      sel.value = "__custom__";
    }
  }

  function setPresetInputValue(selectId, inputId, value) {
    const inp = $(inputId);
    if (inp) inp.value = value === null || value === undefined ? "" : String(value);
    syncPresetSelectValue(selectId, inputId);
  }

  function setLoadSelectValue(id, value, fallback) {
    const el = $(id);
    if (!el) return;
    const wanted = String(value ?? "");
    if ([...el.options].some((o) => o.value === wanted)) el.value = wanted;
    else if ([...el.options].some((o) => o.value === String(fallback))) el.value = String(fallback);
  }

  function fillQuickLoadFields(prefix, effective, defaults) {
    const ctxPreset = prefix === "load" ? "loadCtxPreset" : "msCtxPreset";
    const gpuPreset = prefix === "load" ? "loadGpuPreset" : "msGpuPreset";
    setPresetInputValue(ctxPreset, `${prefix}Context`, effective.context_length ?? defaults.context_length);
    setPresetInputValue(gpuPreset, `${prefix}GpuLayers`, effective.gpu_layers ?? defaults.gpu_layers);
    setLoadSelectValue(`${prefix}Flash`, effective.flash_attention ?? defaults.flash_attention, "on");
    const cr = $(`${prefix}CacheReuse`);
    if (cr) cr.value = effective.cache_reuse == null ? "" : String(effective.cache_reuse ?? defaults.cache_reuse ?? 0);
    setLoadSelectValue(`${prefix}CacheK`, effective.cache_type_k ?? defaults.cache_type_k ?? "q8_0", "q8_0");
    setLoadSelectValue(`${prefix}CacheV`, effective.cache_type_v ?? defaults.cache_type_v ?? "q8_0", "q8_0");
    const nc = $(`${prefix}NCpuMoe`);
    if (nc) nc.value = effective.n_cpu_moe == null ? "" : String(effective.n_cpu_moe);
    const ef = $(`${prefix}ExtraFlags`);
    if (ef) ef.value = effective.extra_flags || "";
  }

  function loadValuesEqual(a, b) {
    const aEmpty = a === null || a === undefined || a === "";
    const bEmpty = b === null || b === undefined || b === "";
    if (aEmpty || bEmpty) return aEmpty && bEmpty;
    if (typeof a === "boolean" || typeof b === "boolean") return Boolean(a) === Boolean(b);
    if (typeof a === "number" || typeof b === "number") {
      const na = Number(a);
      const nb = Number(b);
      return Number.isFinite(na) && Number.isFinite(nb) && na === nb;
    }
    return String(a) === String(b);
  }

  function buildLoadOverridePayload(desired, defaults, stored, keys) {
    const payload = {};
    const storedObj = stored && typeof stored === "object" ? stored : {};
    const defaultsObj = defaults || {};
    for (const key of keys) {
      const des = desired ? desired[key] : undefined;
      const def = defaultsObj[key];
      const hasStored = Object.prototype.hasOwnProperty.call(storedObj, key) &&
        storedObj[key] !== null && storedObj[key] !== undefined;
      if (loadValuesEqual(des, def)) {
        if (hasStored) payload[key] = null;
      } else if (!hasStored || !loadValuesEqual(storedObj[key], des)) {
        payload[key] = des;
      }
    }
    return payload;
  }

  function readQuickLoadValues(strict = false) {
    const c = state.loadModal || {};
    const defaults = c.defaults || modelLoadDefaults(c.model || modelByKey($("loadModelKey").value) || {});
    const ctxDef = Number(defaults.context_length) || 16384;
    const gpuDef = Number.isFinite(Number(defaults.gpu_layers)) ? Number(defaults.gpu_layers) : 99;
    const reuseDef = Number.isFinite(Number(defaults.cache_reuse)) ? Number(defaults.cache_reuse) : 0;
    const extraEl = $("loadExtraFlags");
    const extraRaw = extraEl ? extraEl.value.trim() : "";
    if (strict && (extraRaw.length > 2000 || /[\x00-\x1f\x7f]/.test(extraRaw))) {
      throw new Error("Extra flags ต้องไม่เกิน 2,000 ตัวอักษร และห้ามมีอักขระควบคุม");
    }
    const extraNorm = normalizeExtraFlagsDots(extraRaw);
    if (strict && extraNorm.changed && extraEl) {
      extraEl.value = extraNorm.value;
      updateExtraFlagsHint("load", true);
    }
    return {
      context_length: parseLoadIntOrDefault("loadContext", "Context length", 128, 1048576, ctxDef, strict),
      gpu_layers: parseLoadIntOrDefault("loadGpuLayers", "GPU layers", 0, 999, gpuDef, strict),
      flash_attention: readLoadSelect("loadFlash", LOAD_FLASH_OPTIONS, defaults.flash_attention || "on", strict, "Flash attention"),
      cache_reuse: parseLoadIntOrDefault("loadCacheReuse", "Cache reuse", 0, 1048576, reuseDef, strict),
      cache_type_k: readLoadSelect("loadCacheK", LOAD_CACHE_TYPE_OPTIONS, defaults.cache_type_k || "q8_0", strict, "KV cache K"),
      cache_type_v: readLoadSelect("loadCacheV", LOAD_CACHE_TYPE_OPTIONS, defaults.cache_type_v || "q8_0", strict, "KV cache V"),
      n_cpu_moe: parseLoadIntOptional("loadNCpuMoe", "CPU MoE layers", 0, 1024, strict),
      extra_flags: extraNorm.value,
    };
  }

  function updateLoadQuickPreview() {
    const c = state.loadModal;
    if (!c) return;
    const defaults = c.defaults || modelLoadDefaults(c.model || {});
    const quick = readQuickLoadValues(false);
    state.loadModelCtx = Number(quick.context_length) || Number(defaults.context_length) || 8192;
    const eff = { ...defaults, ...(c.stored || {}), ...quick };
    const max = Number(c.model?.max_context_length) || 0;
    const defCtx = Number(defaults.context_length) || 0;
    const parts = [`ค่าเริ่มต้น ${fmtNum(defCtx)}`];
    if (max) parts.push(`สูงสุดของโมเดล ${fmtNum(max)}`);
    if (max && Number(quick.context_length) > max) parts.push("⚠ เกิน context สูงสุดของโมเดล — อาจโหลดไม่สำเร็จ");
    if (!loadValuesEqual(quick.context_length, defaults.context_length)) parts.push("แก้ไขจากค่าเริ่มต้น (ยังไม่บันทึก)");
    const ctxHint = $("loadCtxHint");
    if (ctxHint) ctxHint.textContent = parts.join(" · ");
    const flagsEl = $("loadFlagsPreview");
    if (flagsEl) flagsEl.textContent = `flags: ${loadFlagsPreview(eff)}`;
    scheduleEstimate("load");
  }

  function handleLoadQuickContextChange() {
    const c = state.loadModal;
    const defCtx = Number(c?.defaults?.context_length) || 16384;
    const raw = $("loadContext") ? $("loadContext").value.trim() : "";
    const n = Number(raw);
    state.loadModelCtx = raw !== "" && Number.isFinite(n) && n > 0 ? Math.trunc(n) : defCtx;
    updateLoadQuickPreview();
  }

  function bindLoadPresetPair(selectId, inputId, onChange) {
    const sel = $(selectId);
    const inp = $(inputId);
    if (!sel || !inp) return;
    sel.addEventListener("change", () => {
      if (sel.value === "__custom__") {
        inp.focus();
        try { inp.select(); } catch {}
      } else {
        inp.value = sel.value;
      }
      onChange();
    });
    inp.addEventListener("input", () => {
      syncPresetSelectValue(selectId, inputId);
      onChange();
    });
    inp.addEventListener("change", () => {
      syncPresetSelectValue(selectId, inputId);
      onChange();
    });
  }

  function setLoadBanner(stateName, text, badgeText) {
    const box = $("loadStatusBanner");
    const badge = $("loadStatusBadge");
    const txt = $("loadStatusText");
    if (!box || !badge || !txt) return;
    const table = {
      starting: { label: "กำลังเริ่ม...", cls: "warn" },
      running: { label: "กำลังทำงาน", cls: "up" },
      stopping: { label: "กำลังหยุด...", cls: "warn" },
      stopped: { label: "หยุดแล้ว", cls: "" },
      error: { label: "ผิดพลาด", cls: "down" },
    };
    const key = Object.prototype.hasOwnProperty.call(table, stateName) ? stateName : "stopped";
    const meta = table[key];
    box.classList.remove("hidden", "starting", "running", "stopping", "stopped", "error");
    box.classList.add(key);
    setBadge(badge, badgeText || meta.label, meta.cls);
    txt.textContent = text || "";
    box.classList.remove("hidden");
  }

  function setLoadResultLines(lines) {
    const out = $("loadResult");
    if (!out) return;
    out.textContent = "";
    const clean = (Array.isArray(lines) ? lines : [lines])
      .map((x) => String(x == null ? "" : x))
      .filter((x) => x.trim());
    for (const line of clean) {
      const row = document.createElement("div");
      row.className = "load-log-line";
      row.textContent = line;
      out.appendChild(row);
    }
    out.classList.toggle("hidden", !clean.length);
    out.scrollTop = out.scrollHeight;
  }

  function loadResultDetailLines(payload) {
    const p = payload && typeof payload === "object" ? payload : {};
    const lines = [];
    if (p.port != null) {
      let portLine = `Port: ${p.port}`;
      if (p.configured_port != null && String(p.configured_port) !== String(p.port)) {
        portLine += ` (configured ${p.configured_port})`;
      }
      if (p.fallback_port != null) portLine += ` · fallback ${p.fallback_port}`;
      lines.push(portLine);
    }
    if (p.url) lines.push(`URL: ${p.url}`);
    if (p.pid != null) lines.push(`PID: ${p.pid}`);
    if (p.profile) lines.push(`Profile: ${p.profile}`);
    if (p.context_length != null) lines.push(`Context: ${fmtNum(p.context_length)}`);
    if (p.external) lines.push("External Strata process — not managed by Dashboard");
    else if (p.managed) lines.push("Managed by Dashboard");
    if (p.note) lines.push(p.note);
    if (p.command) lines.push(`Command: ${p.command}`);
    const logs = Array.isArray(p.log_tail) ? p.log_tail : (p.runtime && Array.isArray(p.runtime.log_tail) ? p.runtime.log_tail : []);
    if (logs.length) {
      lines.push("Log:");
      for (const l of logs.slice(-20)) lines.push(String(l));
    }
    return lines;
  }

  function resetLoadResult() {
    const out = $("loadResult");
    out.classList.add("hidden");
    out.textContent = "";
    const box = $("loadStatusBanner");
    if (box) {
      box.classList.add("hidden");
      box.classList.remove("starting", "running", "stopping", "stopped", "error");
    }
    const badge = $("loadStatusBadge");
    if (badge) setBadge(badge, "—", "");
    const txt = $("loadStatusText");
    if (txt) txt.textContent = "";
  }

  function strataStateLabel(m) {
    if (!m) return "หยุดอยู่";
    if (!m.strata_installed) return "ยังไม่ได้ติดตั้ง";
    const st = String(m.strata_state || "").toLowerCase();
    if (st === "starting") return "กำลังเริ่ม...";
    if (st === "stopping") return "กำลังหยุด...";
    if (st === "error") return "ผิดพลาด";
    if (st === "running" || m.strata_running) return "กำลังทำงาน";
    if (st === "stopped") return "หยุดแล้ว";
    return "หยุดอยู่";
  }

  function openLoadModal(model) {
    if (!model) return;
    $("loadModelKey").value = model.key;
    $("loadModelName").textContent = `${model.display_name || model.key} · ${model.key}`;
    const defaults = modelLoadDefaults(model);
    const stored = model.load_overrides && typeof model.load_overrides === "object"
      ? { ...model.load_overrides }
      : {};
    const effective = { ...defaults, ...stored };
    state.loadModal = { key: model.key, model, defaults, stored, effective };
    state.loadModelCtx = Number(effective.context_length) || Number(defaults.context_length) || 8192;
    fillQuickLoadFields("load", effective, defaults);
    updateLoadQuickPreview();
    const box = $("loadInfo");
    box.textContent = "";
    const maxCtx = Number(model.max_context_length) || Number(effective.context_length) || 0;
    const customized = Object.keys(stored).length > 0;
    const backendLabel = model.backend === "strata" ? "Strata" : "llama-swap";
    const infoRows = [
      ["Model key", model.key],
      ["Backend", backendLabel],
      ["Params / quant", [model.params_string, model.quantization?.name].filter(Boolean).join(" · ") || "—"],
      ["Size on disk", fmtBytes(model.size_bytes)],
      ["Context (ใช้ / สูงสุด)", `${fmtNum(effective.context_length)} / ${fmtNum(maxCtx || effective.context_length)}`],
      ["Flags (llama-swap)", loadFlagsPreview(effective)],
      ["สถานะค่าโหลด", customized ? "ตั้งค่าเองบางค่า (override)" : "ค่าเริ่มต้นของระบบ"],
      ["Path", model.path || model.link_path || "—"],
    ];
    if (model.backend === "strata") {
      const effPort = model.strata_effective_port ?? model.strata_port ?? "—";
      infoRows.push(["Strata state", strataStateLabel(model)]);
      infoRows.push(["Strata port", `${effPort}${model.strata_fallback_port != null ? ` (fallback ${model.strata_fallback_port})` : ""}`]);
      if (model.strata_pid != null) infoRows.push(["Strata PID", String(model.strata_pid)]);
      if (model.strata_url) infoRows.push(["Strata URL", String(model.strata_url)]);
      if (model.strata_managed) infoRows.push(["Strata manager", "Dashboard"]);
      else if (model.strata_external) infoRows.push(["Strata manager", "external"]);
      if (model.strata_error) infoRows.push(["Strata error", String(model.strata_error)]);
    }
    for (const [label, value] of infoRows) {
      box.appendChild(kv(label, value));
    }
    resetLoadResult();
    $("loadSubmit").disabled = false;
    $("loadSubmit").textContent = "Load now";
    updateExtraFlagsHint("load");
    $("loadModal").classList.remove("hidden");
    estimateVram("load");
  }

  function renderEstimateSpec(el, parts) {
    if (!el) return;
    el.textContent = "";
    const list = (parts || []).filter((part) => part != null && part !== "");
    list.forEach((part, i) => {
      if (i) el.appendChild(document.createTextNode(" · "));
      const span = document.createElement("span");
      span.textContent = String(part);
      el.appendChild(span);
    });
  }

  function renderEstimateBreakdown(el, lines) {
    if (!el) return;
    el.textContent = "";
    for (const line of lines || []) {
      const row = document.createElement("div");
      row.className = "estimate-line";
      row.textContent = line;
      el.appendChild(row);
    }
  }

  function estimateIds(mode) {
    return mode === "ms"
      ? {
          box: "msVramEstimateBox",
          text: "msVramEstimateText",
          bar: "msVramEstimateBar",
          hint: "msVramEstimateHint",
          pct: "msVramEstimatePct",
          vramSpec: "msVramEstimateSpec",
          ramText: "msRamEstimateText",
          ramBar: "msRamEstimateBar",
          ramHint: "msRamEstimateHint",
          ramPct: "msRamEstimatePct",
          ramSpec: "msRamEstimateSpec",
          breakdown: "msEstimateBreakdown",
        }
      : {
          box: "vramEstimateBox",
          text: "vramEstimateText",
          bar: "vramEstimateBar",
          hint: "vramEstimateHint",
          pct: "vramEstimatePct",
          vramSpec: "vramEstimateSpec",
          ramText: "ramEstimateText",
          ramBar: "ramEstimateBar",
          ramHint: "ramEstimateHint",
          ramPct: "ramEstimatePct",
          ramSpec: "ramEstimateSpec",
          breakdown: "estimateBreakdown",
        };
  }

  function msStrataSelected() {
    const sel = $("msBackend");
    return !!sel && sel.value === "strata";
  }

  function scheduleEstimate(mode) {
    mode = mode === "ms" ? "ms" : "load";
    if (mode === "ms" && msStrataSelected()) return;
    const modal = $(mode === "ms" ? "modelSettingsModal" : "loadModal");
    if (!modal || modal.classList.contains("hidden")) return;
    clearTimeout(state.estTimer);
    state.estTimer = setTimeout(() => estimateVram(mode), 250);
  }

  function collectEstimateParams(mode) {
    if (mode === "ms") {
      const v = readMsLoadValues(false);
      return {
        context: Number(v.context_length) || 8192,
        gpu_layers: Number(v.gpu_layers) || 0,
        flash_attention: v.flash_attention || "on",
        cache_type_k: v.cache_type_k || "q8_0",
        cache_type_v: v.cache_type_v || "q8_0",
        n_cpu_moe: v.n_cpu_moe,
        extra_flags: v.extra_flags || "",
      };
    }
    const v = readQuickLoadValues(false);
    return {
      context: Number(v.context_length) || 8192,
      gpu_layers: Number(v.gpu_layers) || 0,
      flash_attention: v.flash_attention || "on",
      cache_type_k: v.cache_type_k || "q8_0",
      cache_type_v: v.cache_type_v || "q8_0",
      n_cpu_moe: v.n_cpu_moe,
      extra_flags: v.extra_flags || "",
    };
  }

  async function estimateVram(mode) {
    mode = mode === "ms"
      ? "ms"
      : (mode === "load" ? "load" : ($("modelSettingsModal") && !$("modelSettingsModal").classList.contains("hidden") ? "ms" : "load"));
    if (mode === "ms" && msStrataSelected()) {
      clearTimeout(state.estTimer);
      state.estTimer = null;
      const estBox = $("msVramEstimateBox");
      if (estBox) estBox.classList.add("hidden");
      return;
    }
    const model = mode === "ms" ? ($("msModelKey")?.value || "") : ($("loadModelKey")?.value || "");
    if (!model) return;
    clearTimeout(state.estTimer);
    state.estTimer = null;
    const params = collectEstimateParams(mode);
    const ids = estimateIds(mode);
    const seq = ++state.estimateSeq;
    const box = $(ids.box);
    const vramSpecEl = $(ids.vramSpec);
    const ramSpecEl = $(ids.ramSpec);
    if (box) box.classList.remove("hidden");
    $(ids.text).textContent = "กำลังคำนวณ…";
    $(ids.hint).textContent = "เทียบกับ VRAM ที่ใช้ได้";
    $(ids.pct).textContent = "—";
    renderEstimateSpec(vramSpecEl, ["กำลังอ่านความจุการ์ดและ RAM…"]);
    $(ids.ramText).textContent = "กำลังคำนวณ…";
    $(ids.ramHint).textContent = "ส่วนที่ย้ายไป CPU + KV cache";
    $(ids.ramPct).textContent = "—";
    renderEstimateSpec(ramSpecEl, []);
    renderEstimateBreakdown($(ids.breakdown), []);
    setBar($(ids.bar), 0);
    setBar($(ids.ramBar), 0);
    const q = new URLSearchParams({
      model,
      context: String(params.context),
      gpu_layers: String(params.gpu_layers),
      flash_attention: String(params.flash_attention),
      cache_type_k: String(params.cache_type_k),
      cache_type_v: String(params.cache_type_v),
      extra_flags: String(params.extra_flags || ""),
    });
    if (params.n_cpu_moe != null && params.n_cpu_moe !== "") {
      q.set("n_cpu_moe", String(params.n_cpu_moe));
    }
    try {
      const res = await api(`/api/estimate?${q.toString()}`);
      if (seq !== state.estimateSeq) return;
      const gpuGib = Number(res.gpu_gib ?? res.vram_gib);
      if (!Number.isFinite(gpuGib)) {
        $(ids.text).textContent = "ประเมินไม่ได้";
        $(ids.hint).textContent = res.error || "ลองกดคำนวณอีกครั้ง";
        $(ids.ramText).textContent = "—";
        $(ids.ramHint).textContent = res.error || "—";
        renderEstimateSpec(vramSpecEl, []);
        renderEstimateSpec(ramSpecEl, []);
        renderEstimateBreakdown($(ids.breakdown), []);
        setBar($(ids.bar), 0);
        setBar($(ids.ramBar), 0);
        return;
      }

      // Compare against usable free memory (minus a small system reserve),
      // and show the card/machine total + live free memory separately.
      const vramTotal = res.gpu_total_gib != null ? Number(res.gpu_total_gib) : null;
      const vramFree = res.gpu_free_gib != null ? Number(res.gpu_free_gib) : null;
      let vramCap = Number(res.vram_usable_gib);
      if (!Number.isFinite(vramCap) || vramCap <= 0) {
        vramCap = Number.isFinite(vramTotal) && vramTotal > 0
          ? vramTotal
          : (Number(res.vram_budget_gib) || 12);
      }
      const vramPct = vramCap > 0 ? (gpuGib / vramCap) * 100 : 0;
      const vramShortage = gpuGib - vramCap;
      const vramHeadroom = res.vram_headroom_gib != null
        ? Number(res.vram_headroom_gib)
        : Math.max(0, -vramShortage);
      $(ids.text).textContent = `${gpuGib.toFixed(2)} / ${vramCap.toFixed(1)} GB`;
      $(ids.pct).textContent = `${vramPct.toFixed(0)}%`;
      setBar($(ids.bar), vramPct, 82, 96);
      let vramHint;
      if (res.fits_vram === false || vramPct > 100) {
        vramHint = `ไม่พอ — ขาด ${Math.max(0, vramShortage).toFixed(2)} GB`;
      } else if (vramPct >= 90) {
        vramHint = `ใกล้เต็ม — เหลือ ${vramHeadroom.toFixed(2)} GB`;
      } else if (res.note) {
        vramHint = res.note;
      } else {
        vramHint = "พอดีกับ VRAM ที่ใช้ได้";
      }
      $(ids.hint).textContent = vramHint;
      const vramSpecParts = [];
      if (Number.isFinite(vramTotal) && vramTotal > 0) {
        vramSpecParts.push(`การ์ด ${vramTotal.toFixed(1)} GB`);
      }
      if (Number.isFinite(vramFree)) {
        vramSpecParts.push(`ว่าง ${vramFree.toFixed(1)} GB`);
      }
      const vramReserve = Number(res.vram_reserve_gib);
      if (Number.isFinite(vramReserve) && vramReserve > 0) {
        vramSpecParts.push(`เผื่อระบบ ${vramReserve.toFixed(1)} GB`);
      }
      vramSpecParts.push(`ใช้ได้ ${vramCap.toFixed(1)} GB`);
      vramSpecParts.push(
        vramShortage > 0
          ? `ขาด ${vramShortage.toFixed(2)} GB`
          : `เหลือหลังโหลด ${vramHeadroom.toFixed(2)} GB`
      );
      renderEstimateSpec(vramSpecEl, vramSpecParts);

      const ramGib = Number(res.ram_gib ?? res.estimated_ram_gib ?? 0);
      const ramTotal = Number(res.system_ram_gib || 0);
      const ramFree = res.system_ram_available_gib != null ? Number(res.system_ram_available_gib) : null;
      let ramCap = Number(res.ram_usable_gib);
      if (!Number.isFinite(ramCap) || ramCap < 0) {
        ramCap = Number.isFinite(ramFree) && ramFree > 0
          ? ramFree
          : (ramTotal || Math.max(ramGib, 1));
      }
      const ramShortage = ramGib - ramCap;
      const ramHeadroom = res.ram_headroom_gib != null
        ? Number(res.ram_headroom_gib)
        : Math.max(0, -ramShortage);
      const ramPct = ramCap > 0 ? (ramGib / ramCap) * 100 : 0;
      $(ids.ramText).textContent = ramCap > 0
        ? `${ramGib.toFixed(2)} / ${ramCap.toFixed(1)} GB`
        : `${ramGib.toFixed(2)} GB`;
      $(ids.ramPct).textContent = ramCap > 0 ? `${ramPct.toFixed(0)}%` : "—";
      setBar($(ids.ramBar), ramCap > 0 ? ramPct : 0, 82, 96);
      let ramHint;
      if (res.fits_ram === false || (ramCap > 0 && ramPct > 100)) {
        ramHint = `RAM ไม่พอ — ขาด ${Math.max(0, ramShortage).toFixed(2)} GB`;
      } else if (res.moe_cpu_offload) {
        ramHint = `MoE CPU offload: ~${Math.round((Number(res.moe_expert_fraction) || 0) * 100)}% routed experts ไป System RAM`;
      } else if (ramGib <= 0.005) {
        ramHint = "ไม่ได้ใช้ RAM เพิ่ม — น้ำหนักและ KV cache อยู่บน VRAM ทั้งหมด";
      } else {
        ramHint = "ส่วนที่ย้ายไป CPU + KV cache";
      }
      $(ids.ramHint).textContent = ramHint;
      const ramSpecParts = [];
      if (ramTotal > 0) ramSpecParts.push(`RAM ${ramTotal.toFixed(1)} GB`);
      if (Number.isFinite(ramFree)) ramSpecParts.push(`ว่าง ${ramFree.toFixed(1)} GB`);
      const ramReserve = Number(res.ram_reserve_gib);
      if (Number.isFinite(ramReserve) && ramReserve > 0) {
        ramSpecParts.push(`เผื่อระบบ ${ramReserve.toFixed(1)} GB`);
      }
      if (ramCap > 0) {
        ramSpecParts.push(`ใช้ได้ ${ramCap.toFixed(1)} GB`);
        ramSpecParts.push(
          ramShortage > 0
            ? `ขาด ${ramShortage.toFixed(2)} GB`
            : `เหลือหลังโหลด ${ramHeadroom.toFixed(2)} GB`
        );
      }
      renderEstimateSpec(ramSpecEl, ramSpecParts);

      const lines = [];
      lines.push(
        `Weights: ไฟล์ ${Number(res.size_gib || 0).toFixed(2)} GB → VRAM ${Number(res.weights_vram_gib || 0).toFixed(2)} GB · RAM ${Number(res.weights_ram_gib || 0).toFixed(2)} GB`
      );
      const kvLine = [`KV cache: ${Number(res.kv_gib || 0).toFixed(2)} GB`];
      if (res.kv_source === "gguf" && res.kv_layers) {
        kvLine.push(`${res.kv_layers} layers × ${res.kv_heads || "?"} KV heads × ${res.kv_head_dim || "?"} dim`);
        if (res.kv_bytes_per_token) kvLine.push(`${fmtNum(res.kv_bytes_per_token)} B/token`);
      } else if (res.kv_source === "fallback") {
        kvLine.push("fallback heuristic (ไม่พบ metadata)");
      }
      kvLine.push(`${res.cache_type_k || "?"}/${res.cache_type_v || "?"}`);
      if (Number(res.kv_vram_gib || 0) > 0 || Number(res.kv_ram_gib || 0) > 0) {
        kvLine.push(`VRAM ${Number(res.kv_vram_gib || 0).toFixed(2)} GB · RAM ${Number(res.kv_ram_gib || 0).toFixed(2)} GB`);
      }
      lines.push(kvLine.join(" · "));
      if (Number(res.aux_overhead_gib || 0) > 0) {
        const auxItems = Array.isArray(res.aux_overhead_items) ? res.aux_overhead_items : [];
        const auxText = auxItems.length
          ? auxItems.map((x) => `${String(x.kind || "").toUpperCase()} ${Number(x.overhead_gib || 0).toFixed(2)} GB`).join(" + ")
          : `+${Number(res.aux_overhead_gib || 0).toFixed(2)} GB`;
        lines.push(`Companion overhead (VRAM): ${auxText}`);
      }
      if (res.moe_cpu_offload) {
        const why = (res.moe_offload_reasons || []).join(", ");
        const layers = res.moe_cpu_layers != null && res.total_layers
          ? ` (${res.moe_cpu_layers}/${res.total_layers} layers)`
          : "";
        lines.push(
          `MoE CPU offload${layers}${why ? ` (${why})` : ""}: ~${Math.round((Number(res.moe_expert_fraction) || 0) * 100)}% routed experts อยู่บน RAM`
        );
      } else if (res.moe) {
        lines.push("MoE model — ยังไม่เปิด CPU offload (tensors ทั้งหมดอยู่บน VRAM)");
      }
      if (res.gpu_offload_fraction != null && Number(res.gpu_offload_fraction) < 1) {
        lines.push(`GPU layers ${res.gpu_layers}/${res.total_layers || "?"}: ${Math.round(Number(res.gpu_offload_fraction) * 100)}% ของ layers`);
      }
      if (Number(res.dot_lookalikes_fixed) > 0) {
        lines.push(`แปลงอักขระคล้ายจุดใน Extra flags ${res.dot_lookalikes_fixed} ตัวเป็น . แล้ว`);
      }
      if (res.flash_attention && res.flash_attention !== "on") {
        lines.push(`Flash attention: ${res.flash_attention} (ไม่มีผลต่อขนาด KV cache)`);
      }
      renderEstimateBreakdown($(ids.breakdown), lines);
    } catch (e) {
      if (seq !== state.estimateSeq) return;
      $(ids.text).textContent = "ประเมินไม่ได้";
      $(ids.hint).textContent = e.message;
      $(ids.ramText).textContent = "—";
      $(ids.ramHint).textContent = e.message;
      renderEstimateSpec(vramSpecEl, []);
      renderEstimateSpec(ramSpecEl, []);
      renderEstimateBreakdown($(ids.breakdown), []);
      setBar($(ids.bar), 0);
      setBar($(ids.ramBar), 0);
    }
  }

  function closeLoadModal() {
    clearTimeout(state.estTimer);
    state.estTimer = null;
    $("loadModal").classList.add("hidden");
  }

  function resetLoadQuickDefaults() {
    const c = state.loadModal;
    if (!c) return;
    const defaults = c.defaults || modelLoadDefaults(c.model || {});
    fillQuickLoadFields("load", defaults, defaults);
    handleLoadQuickContextChange();
    toast("คืนค่าโหลดเริ่มต้นในฟอร์มแล้ว — กด Load now เพื่อบันทึก (ค่าขั้นสูงที่ตั้งไว้ยังคงอยู่)");
  }

  function openModelSettingsFromLoad() {
    const key = $("loadModelKey").value;
    const m = modelByKey(key);
    if (!m) { toast("ไม่พบโมเดลนี้ในรายการ", true); return; }
    closeLoadModal();
    openModelSettings(m);
  }

  async function submitLoad(ev) {
    ev.preventDefault();
    const model = $("loadModelKey").value;
    if (!model) return;
    let quick;
    try {
      quick = readQuickLoadValues(true);
    } catch (e) {
      toast(e.message, true);
      return;
    }
    const modelMeta = modelByKey(model) || {};
    const isStrata = modelMeta.backend === "strata";
    resetLoadResult();
    setLoadBanner(
      "starting",
      isStrata
        ? `กำลังเริ่ม Strata สำหรับ ${model} — หยุดโมเดลใน llama-swap ก่อนแล้วเริ่มเซิร์ฟเวอร์แยกพอร์ต`
        : `กำลังเริ่มโหลด ${model} ผ่าน llama-swap`
    );
    $("loadSubmit").disabled = true;
    $("loadSubmit").textContent = "Saving…";
    let savedSettings = false;
    try {
      const c = state.loadModal;
      const defaults = c?.defaults || modelLoadDefaults(modelByKey(model) || {});
      const stored = c?.stored || {};
      const loadPayload = buildLoadOverridePayload(quick, defaults, stored, LOAD_QUICK_KEYS);
      if (Object.keys(loadPayload).length) {
        const saved = await api("/api/model-settings", {
          method: "POST",
          body: JSON.stringify({ model, load: loadPayload }),
        });
        if (saved.resync && saved.resync.ok === false) {
          const detail = saved.resync.error || String(saved.resync.output || "").slice(-180) || "unknown";
          throw new Error(`บันทึกค่าโหลดแล้ว แต่ resync llama-swap ไม่สำเร็จ: ${detail}`);
        }
        if (c) {
          c.stored = saved.load || {};
          if (saved.load_defaults) c.defaults = saved.load_defaults;
          if (saved.effective_load) c.effective = saved.effective_load;
          if (c.model) {
            if (saved.max_context_length != null) c.model.max_context_length = saved.max_context_length;
            if (saved.context_length != null) c.model.context_length = saved.context_length;
            if (saved.flags != null) c.model.flags = saved.flags;
            if (saved.default_flags != null) c.model.default_flags = saved.default_flags;
            c.model.load_customized = !!saved.load_customized;
            c.model.load_overrides = saved.load || {};
          }
        }
        savedSettings = true;
        await refreshModels();
        // Give llama-swap's -watch-config reload a moment before requesting load.
        await new Promise((resolve) => setTimeout(resolve, 500));
      }
      $("loadSubmit").textContent = "Loading…";
      const res = await api("/api/load", { method: "POST", body: JSON.stringify({ model }) });
      const secs = res.elapsed_seconds ?? res.load_time_seconds;
      if (res && res.ok === false) {
        const errMsg = res.error || "เริ่ม Strata ไม่สำเร็จ";
        setLoadBanner("error", errMsg);
        setLoadResultLines([errMsg, ...loadResultDetailLines(res)]);
        toast(errMsg, true);
        state.signatures.loaded = "";
        await Promise.all([refreshModels(), refreshStatus()]);
        return;
      }
      const msg = `Loaded ${model}${secs != null ? ` in ${Number(secs).toFixed(2)} s` : ""}${savedSettings ? " · บันทึกค่าโหลดใหม่แล้ว" : ""}`;
      const resultLines = [];
      if (res.backend === "strata") {
        const running = res.running !== false && res.state === "running";
        const port = res.port ?? res.configured_port ?? "—";
        const bits = [`Strata`, model, `port ${port}`];
        if (res.pid != null) bits.push(`PID ${res.pid}`);
        if (res.external) bits.push("external");
        else if (res.managed) bits.push("managed");
        if (res.fallback_port != null) bits.push(`fallback port ${res.fallback_port}`);
        if (res.started === false && res.already_running) bits.push("already running");
        const summary = bits.join(" · ");
        setLoadBanner(running ? "running" : "error", summary);
        resultLines.push(summary);
        resultLines.push(...loadResultDetailLines(res));
        if (res.context_length != null && !resultLines.some((x) => x.startsWith("Context:"))) {
          resultLines.push(`Context: ${fmtNum(res.context_length)}`);
        }
      } else {
        setLoadBanner("running", `llama-swap · ${model} · port ${res.port ?? "1234"}`);
        resultLines.push(`Loaded ${model}${secs != null ? ` in ${Number(secs).toFixed(2)} s` : ""}`);
        resultLines.push(`Method: ${res.method || "llama-swap-auto-load"}`);
        if (Array.isArray(res.running) && res.running.length) {
          resultLines.push(`Running instances: ${res.running.length}`);
        }
      }
      setLoadResultLines(resultLines);
      toast(msg, false);
      state.signatures.loaded = "";
      await Promise.all([refreshModels(), refreshStatus()]);
      try { localStorage.setItem("arch-local-ai.model", model); } catch {}
      closeLoadModal();
    } catch (e) {
      const body = e && e.body && typeof e.body === "object" ? e.body : {};
      const errMsg = body.error || e.message || "Load failed";
      setLoadBanner("error", errMsg);
      setLoadResultLines([errMsg, ...loadResultDetailLines(body)]);
      toast(`Load failed: ${errMsg}`, true);
      try {
        state.signatures.loaded = "";
        await Promise.all([refreshModels(), refreshStatus()]);
      } catch {}
    } finally {
      $("loadSubmit").disabled = false;
      $("loadSubmit").textContent = "Load now";
    }
  }

  // ------------------------------------------------------------------ model settings modal
  const MS_MANAGED = new Set([
    "llm.prediction.reasoning.enableThinking",
    "llm.prediction.reasoning.budgetTokens",
    "llm.prediction.systemPrompt",
    "llm.prediction.temperature",
    "llm.prediction.topPSampling",
    "llm.prediction.topKSampling",
    "llm.prediction.minPSampling",
    "llm.prediction.repeatPenalty",
    "llm.prediction.llama.presencePenalty",
    "llm.prediction.llama.frequencyPenalty",
    "llm.prediction.maxPredictedTokens",
    "llm.prediction.seed",
    "llm.prediction.contextOverflowPolicy",
    "llm.prediction.stopStrings",
    "llm.prediction.vision.userMaxImageDimensionPixels",
    "llm.prediction.vision.ignoreModelPreferredMaxImageDimension",
    "llm.prediction.promptTemplate",
  ]);

  const msCheckboxValue = (v) => {
    if (v && typeof v === "object" && "checked" in v) return v.checked ? v.value : "";
    return v ?? "";
  };
  let msThinkingKey = "llm.prediction.reasoning.enableThinking";
  const msNumText = (v) => (v === null || v === undefined || v === "" ? "" : String(v));

  function readMsLoadValues(strict = false) {
    const c = state.msLoad || {};
    const defaults = c.defaults || modelLoadDefaults(c.model || modelByKey($("msModelKey").value) || {});
    const ctxDef = Number(defaults.context_length) || 16384;
    const gpuDef = Number.isFinite(Number(defaults.gpu_layers)) ? Number(defaults.gpu_layers) : 99;
    const reuseDef = Number.isFinite(Number(defaults.cache_reuse)) ? Number(defaults.cache_reuse) : 0;
    const extraFlagsEl = $("msExtraFlags");
    const extraFlagsRaw = extraFlagsEl ? extraFlagsEl.value.trim() : "";
    if (strict && (extraFlagsRaw.length > 2000 || /[\x00-\x1f\x7f]/.test(extraFlagsRaw))) {
      throw new Error("Extra flags ต้องไม่เกิน 2,000 ตัวอักษร และห้ามมีอักขระควบคุม");
    }
    const extraFlagsNorm = normalizeExtraFlagsDots(extraFlagsRaw);
    if (strict && extraFlagsNorm.changed && extraFlagsEl) {
      extraFlagsEl.value = extraFlagsNorm.value;
      updateExtraFlagsHint("ms", true);
    }
    const extraFlags = extraFlagsNorm.value;
    return {
      context_length: parseLoadIntOrDefault("msContext", "Context length", 128, 1048576, ctxDef, strict),
      gpu_layers: parseLoadIntOrDefault("msGpuLayers", "GPU layers", 0, 999, gpuDef, strict),
      flash_attention: readLoadSelect("msFlash", LOAD_FLASH_OPTIONS, defaults.flash_attention || "on", strict, "Flash attention"),
      cache_type_k: readLoadSelect("msCacheK", LOAD_CACHE_TYPE_OPTIONS, defaults.cache_type_k || "q8_0", strict, "KV cache K"),
      cache_type_v: readLoadSelect("msCacheV", LOAD_CACHE_TYPE_OPTIONS, defaults.cache_type_v || "q8_0", strict, "KV cache V"),
      cache_reuse: parseLoadIntOrDefault("msCacheReuse", "Cache reuse", 0, 1048576, reuseDef, strict),
      batch_size: parseLoadIntOptional("msBatchSize", "Batch size", 1, 262144, strict),
      ubatch_size: parseLoadIntOptional("msUbatchSize", "Ubatch size", 1, 262144, strict),
      threads: parseLoadIntOptional("msThreads", "Threads", 1, 2048, strict),
      threads_batch: parseLoadIntOptional("msThreadsBatch", "Threads batch", 1, 2048, strict),
      parallel: parseLoadIntOptional("msParallel", "Parallel slots", 1, 64, strict),
      n_cpu_moe: parseLoadIntOptional("msNCpuMoe", "CPU MoE layers", 0, 1024, strict),
      jinja: !!($("msJinja") && $("msJinja").checked),
      mlock: !!($("msMlock") && $("msMlock").checked),
      no_mmap: !!($("msNoMmap") && $("msNoMmap").checked),
      extra_flags: extraFlags,
    };
  }

  function updateMsLoadPreview() {
    if (!$("msModelKey") || !$("msModelKey").value) return;
    const strataMode = msStrataSelected();
    const ggufSection = $("msGgufLoadSection");
    if (ggufSection) ggufSection.classList.toggle("hidden", strataMode);
    const estBox = $("msVramEstimateBox");
    if (estBox) estBox.classList.toggle("hidden", strataMode);
    const flagsPreviewEl = $("msFlagsPreview");
    if (flagsPreviewEl) flagsPreviewEl.classList.toggle("hidden", strataMode);
    if (strataMode) {
      clearTimeout(state.estTimer);
      state.estTimer = null;
      if (flagsPreviewEl) flagsPreviewEl.textContent = "";
      const ctxHintEl = $("msCtxHint");
      if (ctxHintEl) ctxHintEl.textContent = "";
      return;
    }
    const c = state.msLoad || {};
    const model = c.model || modelByKey($("msModelKey").value) || {};
    const defaults = c.defaults || modelLoadDefaults(model);
    let desired;
    try {
      desired = readMsLoadValues(false);
    } catch {
      desired = {};
    }
    const eff = { ...defaults, ...desired };
    const flags = loadFlagsPreview(eff);
    const ctx = Number(desired.context_length ?? defaults.context_length) || Number(defaults.context_length) || 0;
    const max = Number(model.max_context_length) || 0;
    const defCtx = Number(defaults.context_length) || 0;
    const parts = [`ค่าเริ่มต้น ${fmtNum(defCtx)}`];
    if (max) parts.push(`สูงสุดของโมเดล ${fmtNum(max)}`);
    if (max && ctx > max) parts.push("⚠ เกิน context สูงสุดของโมเดล");
    if (!loadValuesEqual(desired.context_length ?? defaults.context_length, defaults.context_length)) {
      parts.push("แก้ไขจากค่าเริ่มต้น (ยังไม่บันทึก)");
    }
    const hint = $("msCtxHint");
    if (hint) hint.textContent = `${parts.join(" · ")} · flags: ${flags}`;
    const flagsEl = $("msFlagsPreview");
    if (flagsEl) flagsEl.textContent = `flags: ${flags}`;
    scheduleEstimate("ms");
  }

  function notifyLoadResync(res, prefix) {
    const r = res && res.resync;
    if (r && r.ok === false) {
      const detail = r.error || (r.output ? String(r.output).slice(-180) : "") || "unknown";
      toast(`${prefix} แต่ resync llama-swap ไม่สำเร็จ: ${detail}`, true);
    } else if (r && r.ok) {
      if (res.load_customized) {
        toast(`${prefix} — resync config llama-swap แล้ว · ใช้ค่าใหม่เมื่อโหลดครั้งถัดไป (ถ้าโหลดอยู่ให้ Unload แล้ว Load ใหม่)`);
      } else {
        toast(`${prefix} — กลับเป็นค่าเริ่มต้นและ resync config llama-swap แล้ว`);
      }
    } else {
      toast(prefix);
    }
  }

  function primeMsBackendUi(model) {
    const sel = $("msBackend");
    if (!sel || !model) return;
    const supported = model.strata_supported === true;
    const installed = model.strata_installed === true;
    const available = model.strata_available === true;
    const backend = model.backend === "strata" ? "strata" : "llama-swap";
    const strataOpt = [...sel.options].find((o) => o.value === "strata");
    if (strataOpt) strataOpt.disabled = !(supported && installed && available);
    sel.value = backend === "strata" && strataOpt && strataOpt.disabled ? "llama-swap" : backend;
    const archEl = $("msBackendArch");
    if (archEl) {
      archEl.textContent = supported ? "Strata: Supported" : "Strata: Unsupported";
      archEl.dataset.supported = supported ? "true" : "false";
      archEl.classList.remove("hidden", "up", "warn");
      archEl.classList.add(supported ? "up" : "warn");
    }
    state.msBackend = {
      caps: {
        backend: model.backend,
        strata_supported: supported,
        strata_installed: installed,
        strata_available: available,
        strata_running: model.strata_running === true,
        strata_default_port: model.strata_port ?? 8080,
        allowed_backends: supported && installed && available
          ? (model.strata_native && model.backend === "strata" ? ["strata"] : ["llama-swap", "strata"])
          : ["llama-swap"],
        architecture: model.architecture,
        strata_assets: null,
        strata_resources: model.strata_resources || null,
      },
      assets: null,
      resources: model.strata_resources || null,
      original: {
        backend,
        port: Number(model.strata_port) || null,
        profile: "",
      },
    };
    const strataMode = sel.value === "strata";
    const ggufSection = $("msGgufLoadSection");
    if (ggufSection) ggufSection.classList.toggle("hidden", strataMode);
    const assetsBox = $("msStrataAssets");
    if (assetsBox) assetsBox.classList.toggle("hidden", !strataMode);
    const estBox = $("msVramEstimateBox");
    if (estBox) estBox.classList.toggle("hidden", strataMode);
    const flagsEl = $("msFlagsPreview");
    if (flagsEl) flagsEl.classList.toggle("hidden", strataMode);
    if (strataMode) renderMsStrataAssets(null, model.strata_resources || null);
  }

  function openModelSettings(model) {
    $("msModelKey").value = model.key;
    $("msModelName").textContent = `${model.display_name || model.key} · ${model.key}`;
    $("msResult").classList.add("hidden");
    $("msResult").textContent = "";
    primeMsBackendUi(model);
    $("modelSettingsModal").classList.remove("hidden");
    loadModelSettings();
  }

  function closeModelSettings() {
    clearTimeout(state.estTimer);
    state.estTimer = null;
    $("modelSettingsModal").classList.add("hidden");
  }

  function fillModelSettings(res) {
    const op = res.operation || {};
    msThinkingKey = "llm.prediction.reasoning.enableThinking";
    if (!(msThinkingKey in op)) {
      const custom = Object.keys(op).find((k) => /enableThinking$/i.test(k));
      if (custom) msThinkingKey = custom;
    }
    const thinking = op[msThinkingKey];
    $("msThinking").value = thinking === true ? "on" : thinking === false ? "off" : "";
    $("msBudget").value = msNumText(msCheckboxValue(op["llm.prediction.reasoning.budgetTokens"]));
    $("msSystem").value = op["llm.prediction.systemPrompt"] || "";
    $("msTemp").value = msNumText(op["llm.prediction.temperature"]);
    $("msTopP").value = msNumText(msCheckboxValue(op["llm.prediction.topPSampling"]));
    $("msTopK").value = msNumText(op["llm.prediction.topKSampling"]);
    $("msMinP").value = msNumText(msCheckboxValue(op["llm.prediction.minPSampling"]));
    $("msRepeat").value = msNumText(msCheckboxValue(op["llm.prediction.repeatPenalty"]));
    $("msPresence").value = msNumText(msCheckboxValue(op["llm.prediction.llama.presencePenalty"]));
    $("msFrequency").value = msNumText(msCheckboxValue(op["llm.prediction.llama.frequencyPenalty"]));
    $("msMaxTokens").value = msNumText(msCheckboxValue(op["llm.prediction.maxPredictedTokens"]));
    $("msSeed").value = msNumText(msCheckboxValue(op["llm.prediction.seed"]));
    $("msOverflow").value = op["llm.prediction.contextOverflowPolicy"] || "";
    const stops = op["llm.prediction.stopStrings"];
    $("msStopStrings").value = Array.isArray(stops) ? stops.join("\n") : "";
    $("msVisionMax").value = msNumText(msCheckboxValue(op["llm.prediction.vision.userMaxImageDimensionPixels"]));
    const ignore = op["llm.prediction.vision.ignoreModelPreferredMaxImageDimension"];
    $("msVisionIgnore").value = ignore === true ? "true" : ignore === false ? "false" : "";
    const pt = op["llm.prediction.promptTemplate"];
    $("msPromptTemplate").value = pt ? JSON.stringify(pt, null, 2) : "";
    const extras = {};
    for (const [k, v] of Object.entries(op)) {
      if (!MS_MANAGED.has(k)) extras[k] = v;
    }
    $("msRawOperation").value = JSON.stringify(extras, null, 2);
    const backendCaps = res.backend_capabilities || {};
    const backend = res.backend === "strata" || backendCaps.backend === "strata" ? "strata" : "llama-swap";
    const strataPort = res.strata_port ?? backendCaps.strata_port ?? backendCaps.strata_default_port ?? 8080;
    const strataProfile = res.strata_profile ?? backendCaps.strata_profile ?? "";
    const strataAssets = res.strata_assets
      || backendCaps.strata_assets
      || (backendCaps.strata_plan && backendCaps.strata_plan.strata_assets)
      || null;
    const strataResources = res.strata_resources
      || backendCaps.strata_resources
      || null;
    if ($("msBackend")) $("msBackend").value = backend;
    if ($("msStrataPort")) $("msStrataPort").value = strataPort ?? "";
    if ($("msStrataProfile")) $("msStrataProfile").value = strataProfile ?? "";
    state.msBackend = {
      caps: backendCaps,
      assets: strataAssets,
      resources: strataResources,
      original: {
        backend,
        port: Number(strataPort) || null,
        profile: String(strataProfile || "").trim(),
      },
    };
    state.msProvision = res.strata_provision && typeof res.strata_provision === "object"
      ? res.strata_provision
      : null;
    updateMsBackendUi();
    const modelKey = $("msModelKey").value;
    const cached = modelByKey(modelKey) || {};
    const modelMeta = {
      ...cached,
      context_length: res.context_length ?? cached.context_length,
      max_context_length: res.max_context_length ?? cached.max_context_length,
      default_context_length: res.default_context_length ?? cached.default_context_length,
      flags: res.flags ?? cached.flags,
      default_flags: res.default_flags ?? cached.default_flags,
      load_customized: res.load_customized ?? cached.load_customized,
    };
    const defaults = res.load_defaults || modelLoadDefaults(modelMeta);
    const stored = res.load && typeof res.load === "object" ? res.load : {};
    const effective = res.effective_load || { ...defaults, ...stored };
    state.msLoad = { defaults, stored, effective, model: modelMeta };
    fillQuickLoadFields("ms", effective, defaults);
    $("msBatchSize").value = msNumText(effective.batch_size);
    $("msUbatchSize").value = msNumText(effective.ubatch_size);
    $("msThreads").value = msNumText(effective.threads);
    $("msThreadsBatch").value = msNumText(effective.threads_batch);
    $("msParallel").value = msNumText(effective.parallel);
    $("msNCpuMoe").value = msNumText(effective.n_cpu_moe);
    $("msExtraFlags").value = effective.extra_flags || "";
    $("msJinja").checked = effective.jinja !== false;
    $("msMlock").checked = !!effective.mlock;
    $("msNoMmap").checked = !!effective.no_mmap;
    updateExtraFlagsHint("ms");
    $("msLoadJson").textContent = JSON.stringify({
      operation: op,
      load_overrides: stored,
      effective_load: effective,
      flags: res.flags || loadFlagsPreview(effective),
      default_flags: res.default_flags || loadFlagsPreview(defaults),
      load_customized: !!res.load_customized,
    }, null, 2);
    updateMsLoadPreview();
  }

  function shellArg(value) {
    const text = String(value ?? "");
    if (/^[A-Za-z0-9_@%+=:,./-]+$/.test(text)) return text;
    return `'${text.replace(/'/g, `'\\''`)}'`;
  }

  function updateMsBackendUi() {
    const sel = $("msBackend");
    if (!sel) return;
    const caps = (state.msBackend && state.msBackend.caps) || {};
    const supported = !!caps.strata_supported;
    const installed = !!caps.strata_installed;
    const available = !!caps.strata_available;
    const running = !!caps.strata_running;
    const allowedRaw = Array.isArray(caps.allowed_backends) ? caps.allowed_backends : null;
    const allowed = allowedRaw && allowedRaw.length
      ? allowedRaw
      : (available ? ["llama-swap", "strata"] : ["llama-swap"]);
    const allowLlama = allowed.includes("llama-swap");
    const allowStrata = allowed.includes("strata");
    const strataUsable = allowStrata && supported && installed && available;
    const llamaOpt = [...sel.options].find((o) => o.value === "llama-swap");
    if (llamaOpt) {
      llamaOpt.disabled = !allowLlama;
      llamaOpt.removeAttribute("title");
    }
    const strataOpt = [...sel.options].find((o) => o.value === "strata");
    if (strataOpt) {
      strataOpt.disabled = !strataUsable;
      strataOpt.title = !supported
        ? "Strata ไม่รองรับสถาปัตยกรรมนี้"
        : !installed
          ? "ยังไม่ได้ติดตั้ง Strata"
          : !available
            ? "Strata ไม่พร้อมใช้งาน"
            : "";
      if (!strataOpt.title) strataOpt.removeAttribute("title");
    }
    let backend = sel.value === "strata" ? "strata" : "llama-swap";
    if (backend === "strata" && !strataUsable) backend = "llama-swap";
    if (!allowed.includes(backend)) backend = allowLlama ? "llama-swap" : (strataUsable ? "strata" : "llama-swap");
    if (sel.value !== backend) sel.value = backend;
    const archEl = $("msBackendArch");
    if (archEl) {
      const archs = (caps.supported_architectures || []).join(", ") || "—";
      archEl.textContent = supported ? "Strata: Supported" : "Strata: Unsupported";
      archEl.dataset.supported = supported ? "true" : "false";
      archEl.title = `สถาปัตยกรรม: ${caps.architecture || "ไม่ทราบ"} · รองรับ: ${archs}`;
      archEl.classList.remove("hidden", "up", "warn");
      archEl.classList.add(supported ? "up" : "warn");
    }
    const portField = $("msStrataPortField");
    if (portField) portField.classList.toggle("hidden", backend !== "strata");
    const profileField = $("msStrataProfileField");
    if (profileField) profileField.classList.toggle("hidden", backend !== "strata");
    const profileInput = $("msStrataProfile");
    const profileRaw = profileInput ? profileInput.value.trim() : "";
    const origProfile = String(
      (state.msBackend && state.msBackend.original && state.msBackend.original.profile) || ""
    );
    const profileChanged = profileRaw !== origProfile;
    const portInput = $("msStrataPort");
    const portRaw = portInput ? portInput.value.trim() : "";
    const portForPlan = portRaw || String(caps.strata_default_port || caps.strata_port || 8080);
    const effectivePort = caps.strata_effective_port ?? portForPlan;
    const baseUrl = running && caps.strata_url
      ? String(caps.strata_url)
      : String(caps.strata_url || "http://127.0.0.1:8080").replace(/:\d+$/, `:${portForPlan}`);
    const plan = caps.strata_plan && typeof caps.strata_plan === "object" ? caps.strata_plan : {};
    const planProfileOk = plan.profile_ok !== false;
    const profileError = String(plan.profile_error || caps.strata_profile_error || "");
    const resolvedProfile = plan.strata_profile_resolved || caps.strata_profile_resolved || "";
    const resolvedPath = plan.profile_resolved_path || "";
    const profileKind = plan.profile_kind || "";
    let cmd = caps.strata_command || plan.command || "";
    if (!cmd && Array.isArray(plan.argv)) cmd = plan.argv.join(" ");
    if (plan.profile_ok === false) cmd = "";
    if (profileChanged && backend === "strata") {
      cmd = profileRaw
        ? `${shellArg(plan.binary || "strata")} serve --profile ${shellArg(profileRaw)} --port ${portForPlan}`
        : "";
    }
    if (cmd && !running && /^\d+$/.test(portForPlan) && !profileChanged) {
      cmd = cmd.replace(/--port\s+\d+/, `--port ${portForPlan}`);
    }
    const hintEl = $("msBackendHint");
    if (hintEl) {
      hintEl.classList.toggle("hidden", !supported);
      if (!supported) {
        hintEl.textContent = "";
      } else if (!installed) {
        hintEl.textContent = "ยังไม่ได้ติดตั้ง Strata — ติดตั้งได้จากแผง Components หรือ ./install.sh --with-strata";
      } else if (backend === "strata" && !running) {
        if (planProfileOk === false && !profileChanged) {
          hintEl.textContent = profileError || "ไม่พบ profile ของ Strata สำหรับโมเดลนี้";
        } else if (caps.strata_error) {
          hintEl.textContent = String(caps.strata_error);
        } else {
          hintEl.textContent = `Strata ยังไม่ทำงานที่ ${baseUrl || "?"} — เริ่มด้วยคำสั่งด้านล่าง (แยกพอร์ตจาก llama-swap)`;
        }
      } else if (backend === "strata") {
        const meta = [];
        if (caps.strata_external) meta.push("external");
        else if (caps.strata_managed) meta.push("managed");
        if (caps.strata_pid != null) meta.push(`PID ${caps.strata_pid}`);
        if (caps.strata_fallback_port != null) meta.push(`fallback port ${caps.strata_fallback_port}`);
        hintEl.textContent = `Strata ทำงานอยู่ที่ ${baseUrl || "?"} — แชทของโมเดลนี้จะส่งไป Strata โดยไม่โหลดผ่าน llama-swap${meta.length ? ` · ${meta.join(" · ")}` : ""}`;
      } else {
        hintEl.textContent = `Strata พร้อมใช้งาน (พอร์ตแยก ${effectivePort}) — เลือก Strata เพื่อใช้ backend นี้`;
      }
    }
    const profileHintEl = $("msStrataProfileHint");
    if (profileHintEl) {
      let ptext = "";
      if (backend === "strata" && installed) {
        if (profileChanged) {
          ptext = profileRaw
            ? "Profile ใหม่จะถูกตรวจสอบหลังกดบันทึก"
            : "เว้นว่างเพื่อค้นหา run config ของ Strata อัตโนมัติหลังกดบันทึก";
        } else if (planProfileOk === false && profileError) {
          const searched = Array.isArray(plan.profiles_searched) ? plan.profiles_searched : [];
          ptext = searched.length ? `ค้นหา run config ใน: ${searched.join(", ")}` : "";
        } else if (resolvedProfile) {
          const bits = [];
          if (resolvedPath) bits.push(resolvedPath);
          if (profileKind) bits.push(profileKind);
          ptext = `Profile: ${resolvedProfile}${bits.length ? ` · ${bits.join(" · ")}` : ""}`;
        }
      }
      profileHintEl.textContent = ptext;
      profileHintEl.classList.toggle("hidden", !ptext);
    }
    const provHintEl = $("msStrataProvisionHint");
    if (provHintEl) {
      provHintEl.textContent = "";
      const prov = state.msProvision;
      const pushProvLine = (text, className) => {
        if (!text) return;
        if (provHintEl.childNodes.length) provHintEl.appendChild(document.createElement("br"));
        const span = document.createElement("span");
        if (className) span.className = className;
        span.textContent = String(text);
        provHintEl.appendChild(span);
      };
      if (backend === "strata" && !profileChanged && prov && typeof prov === "object") {
        const status = String(prov.status || "");
        if (status === "provisioned") {
          pushProvLine("สร้าง Strata run config อัตโนมัติแล้ว");
          if (prov.profile) pushProvLine(`(${prov.profile})`, "mono");
          if (prov.recipe_saved) pushProvLine("บันทึกสูตร strata_provision แล้ว");
        } else if (status === "missing_files" || status === "unsupported" || status === "error") {
          pushProvLine(prov.error, "warn-text");
          pushProvLine(prov.guidance);
        } else if (status === "skipped" && prov.guidance) {
          pushProvLine(prov.guidance);
        }
      }
      provHintEl.dataset.status = prov && typeof prov === "object" ? String(prov.status || "") : "";
      provHintEl.classList.toggle("hidden", !provHintEl.childNodes.length);
    }
    const planEl = $("msBackendPlan");
    if (planEl) planEl.textContent = backend === "strata" ? cmd : "";
    const strataMode = backend === "strata";
    const ggufSection = $("msGgufLoadSection");
    if (ggufSection) ggufSection.classList.toggle("hidden", strataMode);
    const assetsBox = $("msStrataAssets");
    if (assetsBox) assetsBox.classList.toggle("hidden", !strataMode);
    const flagsEl = $("msFlagsPreview");
    if (flagsEl) flagsEl.classList.toggle("hidden", strataMode);
    const estBox = $("msVramEstimateBox");
    if (estBox) estBox.classList.toggle("hidden", strataMode);
    if (strataMode) {
      clearTimeout(state.estTimer);
      state.estTimer = null;
      renderMsStrataAssets(
        state.msBackend && state.msBackend.assets,
        state.msBackend && state.msBackend.resources
      );
    }
  }

  function renderMsStrataAssets(assets, resources) {
    const box = $("msStrataAssets");
    const body = $("msStrataAssetsBody");
    const totalEl = $("msStrataAssetsTotal");
    if (!box || !body) return;
    body.textContent = "";
    const addRow = (label, value, sub) => {
      const row = document.createElement("div");
      row.className = "strata-asset-row";
      const head = document.createElement("div");
      head.className = "strata-asset-head";
      const l = document.createElement("span");
      l.textContent = label;
      const v = document.createElement("b");
      v.textContent = value;
      head.append(l, v);
      row.append(head);
      if (sub) {
        const p = document.createElement("div");
        p.className = "strata-asset-path";
        p.textContent = sub;
        p.title = sub;
        row.append(p);
      }
      body.append(row);
    };
    const pack = assets && assets.pack;
    const ple = assets && assets.ple;
    const fmtAsset = (info) => {
      if (!info || !info.exists) return "—";
      const gb = Number(info.gb);
      return Number.isFinite(gb) ? `${gb.toFixed(2)} GB` : fmtBytes(info.bytes);
    };
    addRow("Pack", fmtAsset(pack), pack && pack.exists ? pack.path : "");
    addRow("PLE", fmtAsset(ple), ple && ple.exists ? ple.path : "");
    if (totalEl) {
      const totalGb = assets ? Number(assets.total_gb) : NaN;
      totalEl.textContent = assets && assets.ok && Number.isFinite(totalGb)
        ? `Total ${totalGb.toFixed(2)} GB`
        : "—";
    }
    if (assets && assets.error) {
      const err = document.createElement("div");
      err.className = "hint warn-text";
      err.textContent = assets.error;
      body.append(err);
    }
    if (resources && resources.available) {
      const ram = Number(resources.ram_gb ?? (Number(resources.ram_bytes || 0) / 1e9));
      const vram = Number(resources.vram_gb ?? (Number(resources.vram_bytes || 0) / 1e9));
      addRow(
        "RAM / VRAM",
        `RAM ${Number.isFinite(ram) ? ram.toFixed(2) : "—"} GB · VRAM ${Number.isFinite(vram) ? vram.toFixed(2) : "—"} GB`
      );
    }
  }

  async function loadModelSettings() {
    const model = $("msModelKey").value;
    if (!model) return;
    try {
      const res = await api(`/api/model-settings?model=${encodeURIComponent(model)}`);
      fillModelSettings(res);
    } catch (e) {
      toast(`โหลดค่าตั้งค่าโมเดลไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function saveModelSettings(ev) {
    ev.preventDefault();
    const model = $("msModelKey").value;
    if (!model) return;
    let extras = {};
    const rawText = $("msRawOperation").value.trim();
    if (rawText) {
      try {
        extras = JSON.parse(rawText);
        if (!extras || typeof extras !== "object" || Array.isArray(extras)) {
          throw new Error("ต้องเป็น JSON object");
        }
      } catch (e) {
        toast(`Operation JSON ไม่ถูกต้อง: ${e.message}`, true);
        return;
      }
    }
    let promptTemplate = null;
    const ptText = $("msPromptTemplate").value.trim();
    if (ptText) {
      try {
        promptTemplate = JSON.parse(ptText);
      } catch (e) {
        toast(`Prompt template JSON ไม่ถูกต้อง: ${e.message}`, true);
        return;
      }
    }
    const fields = { ...extras };
    let loadPayload = {};
    const num = (id) => {
      const v = $(id).value.trim();
      if (v === "") return null;
      const n = Number(v);
      if (!Number.isFinite(n)) throw new Error(`${id} ต้องเป็นตัวเลข`);
      return n;
    };
    const checkboxNum = (id) => {
      const n = num(id);
      return n === null ? null : { checked: true, value: n };
    };
    try {
      const thinking = $("msThinking").value;
      const thinkingValue = thinking === "" ? null : thinking === "on";
      fields["llm.prediction.reasoning.enableThinking"] = thinkingValue;
      if (msThinkingKey !== "llm.prediction.reasoning.enableThinking") {
        fields[msThinkingKey] = thinkingValue;
      }
      fields["llm.prediction.reasoning.budgetTokens"] = checkboxNum("msBudget");
      const sys = $("msSystem").value;
      fields["llm.prediction.systemPrompt"] = sys.trim() ? sys : null;
      fields["llm.prediction.temperature"] = num("msTemp");
      fields["llm.prediction.topPSampling"] = checkboxNum("msTopP");
      fields["llm.prediction.topKSampling"] = num("msTopK");
      fields["llm.prediction.minPSampling"] = checkboxNum("msMinP");
      fields["llm.prediction.repeatPenalty"] = checkboxNum("msRepeat");
      fields["llm.prediction.llama.presencePenalty"] = checkboxNum("msPresence");
      fields["llm.prediction.llama.frequencyPenalty"] = checkboxNum("msFrequency");
      fields["llm.prediction.maxPredictedTokens"] = checkboxNum("msMaxTokens");
      fields["llm.prediction.seed"] = checkboxNum("msSeed");
      const overflow = $("msOverflow").value;
      fields["llm.prediction.contextOverflowPolicy"] = overflow || null;
      const stops = $("msStopStrings").value
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean);
      fields["llm.prediction.stopStrings"] = stops.length ? stops : null;
      fields["llm.prediction.vision.userMaxImageDimensionPixels"] = checkboxNum("msVisionMax");
      const ignore = $("msVisionIgnore").value;
      fields["llm.prediction.vision.ignoreModelPreferredMaxImageDimension"] =
        ignore === "" ? null : ignore === "true";
      fields["llm.prediction.promptTemplate"] = promptTemplate;
      const c = state.msLoad || {};
      const modelMeta = c.model || modelByKey(model) || {};
      const defaults = c.defaults || modelLoadDefaults(modelMeta);
      const stored = c.stored || {};
      const desiredLoad = readMsLoadValues(true);
      loadPayload = buildLoadOverridePayload(desiredLoad, defaults, stored, LOAD_ALL_KEYS);
    } catch (e) {
      toast(e.message, true);
      return;
    }

    const backendSel = $("msBackend");
    const backend = backendSel && backendSel.value === "strata" ? "strata" : "llama-swap";
    const portRaw = $("msStrataPort") ? $("msStrataPort").value.trim() : "";
    let strataPort = null;
    if (backend === "strata") {
      if (portRaw !== "") {
        if (!/^\d+$/.test(portRaw)) {
          toast("Strata port ต้องเป็นจำนวนเต็ม 1–65535", true);
          return;
        }
        strataPort = Number(portRaw);
        if (!Number.isInteger(strataPort) || strataPort < 1 || strataPort > 65535) {
          toast("Strata port ต้องอยู่ระหว่าง 1–65535", true);
          return;
        }
      } else {
        toast("ระบุ Strata port (1–65535)", true);
        return;
      }
    }
    const backendOrig = (state.msBackend && state.msBackend.original) || {};
    const origBackend = backendOrig.backend || "llama-swap";
    const origPort = backendOrig.port == null ? null : Number(backendOrig.port);
    const portChanged = backend === "strata" && strataPort !== null && strataPort !== origPort;
    const backendChanged = backend !== origBackend || portChanged;
    const profileEl = $("msStrataProfile");
    const profileRaw = profileEl ? profileEl.value.trim() : "";
    const origProfile = String(backendOrig.profile || "");
    const profileChanged = profileRaw !== origProfile;

    $("msSave").disabled = true;
    $("msSave").textContent = "กำลังบันทึก…";
    try {
      const reqBody = { model, operation: fields };
      if (Object.keys(loadPayload).length) reqBody.load = loadPayload;
      if (backendChanged) {
        reqBody.backend = backend;
        if (backend === "strata" && strataPort !== null) reqBody.strata_port = strataPort;
      }
      if (profileChanged) reqBody.strata_profile = profileRaw;
      const res = await api("/api/model-settings", {
        method: "POST",
        body: JSON.stringify(reqBody),
      });
      fillModelSettings(res);
      const out = $("msResult");
      out.textContent = JSON.stringify({
        operation: res.operation || {},
        load_overrides: res.load || {},
        effective_load: res.effective_load || {},
        flags: res.flags || null,
        backend: res.backend || null,
        strata_port: res.strata_port ?? null,
        strata_profile: res.strata_profile ?? null,
        strata_profile_resolved: res.strata_profile_resolved ?? null,
        strata_profile_error: res.strata_profile_error ?? null,
        strata_provision: res.strata_provision ?? null,
        resync: res.resync || null,
      }, null, 2);
      out.classList.remove("hidden");
      const hasLoadChanges = Object.keys(loadPayload).length > 0;
      if (hasLoadChanges || backendChanged || profileChanged) await refreshModels();
      if (hasLoadChanges) {
        notifyLoadResync(res, "บันทึกค่าการโหลดโมเดลแล้ว");
      } else if (profileChanged) {
        if (res.strata_profile_error) {
          toast(`บันทึก Strata profile แล้ว แต่ยังใช้ไม่ได้: ${res.strata_profile_error}`, true);
        } else {
          toast(`บันทึก Strata profile แล้ว${res.strata_profile_resolved ? ` (${res.strata_profile_resolved})` : ""}`);
        }
      } else if (backendChanged) {
        if (backend === "strata") {
          toast(`บันทึก backend เป็น Strata (พอร์ต ${res.strata_port || strataPort}) แล้ว — แชทของโมเดลนี้จะส่งไป Strata โดยไม่โหลดผ่าน llama-swap`);
          if (res.strata_provision && res.strata_provision.status === "provisioned") {
            toast("สร้าง Strata run config อัตโนมัติแล้ว");
          }
          if (res.strata_profile_error) {
            toast(`Strata profile ยังใช้ไม่ได้: ${res.strata_profile_error}`, true);
          }
        } else {
          toast("บันทึก backend เป็น llama-swap แล้ว — llama-swap โหลดโมเดลนี้ตามปกติ");
        }
      } else {
        toast("บันทึกการตั้งค่าโมเดลแล้ว — llama-swap ใช้ operation fields กับแชทครั้งถัดไป (temperature/system/thinking ฯลฯ)");
      }
    } catch (e) {
      toast(`บันทึกไม่สำเร็จ: ${e.message}`, true);
    } finally {
      $("msSave").disabled = false;
      $("msSave").textContent = "บันทึก";
    }
  }

  async function resetModelLoad() {
    const model = $("msModelKey").value;
    if (!model) return;
    if (!confirm("คืนค่าการโหลดเริ่มต้นทั้งหมดของโมเดลนี้? (context / GPU layers / flash / KV cache / flags ขั้นสูง — ส่วน operation/chat ไม่ถูกลบ)")) return;
    const allNull = {};
    for (const key of LOAD_ALL_KEYS) allNull[key] = null;
    $("msResetLoad").disabled = true;
    try {
      const res = await api("/api/model-settings", {
        method: "POST",
        body: JSON.stringify({ model, load: allNull }),
      });
      fillModelSettings(res);
      await refreshModels();
      notifyLoadResync(res, "คืนค่าโหลดเริ่มต้นแล้ว");
    } catch (e) {
      toast(`คืนค่าโหลดไม่สำเร็จ: ${e.message}`, true);
    } finally {
      $("msResetLoad").disabled = false;
    }
  }

  async function resetModelOperation() {
    const model = $("msModelKey").value;
    if (!model) return;
    if (!confirm("ล้าง operation fields ทั้งหมดของโมเดลนี้? (ค่า load ยังอยู่)")) return;
    try {
      const res = await api("/api/model-settings", {
        method: "POST",
        body: JSON.stringify({ model, reset_operation: true }),
      });
      fillModelSettings(res);
      toast("ล้าง operation fields แล้ว");
    } catch (e) {
      toast(`ล้างไม่สำเร็จ: ${e.message}`, true);
    }
  }

  // ------------------------------------------------------------------ chat (OpenAI-compatible SSE via llama-swap)
  const CHAT_ROLE_LABEL = { user: "คุณ", assistant: "Assistant", system: "System" };

  function chatTimeLabel() {
    try {
      return new Date().toLocaleTimeString("th-TH", { hour: "2-digit", minute: "2-digit" });
    } catch {
      return "";
    }
  }

  function showChatEmpty() {
    const el = $("chatEmpty");
    if (el) el.classList.remove("hidden");
    document.querySelector(".chat-shell")?.classList.add("chat-empty-mode");
  }

  function hideChatEmpty() {
    const el = $("chatEmpty");
    if (el) el.classList.add("hidden");
    document.querySelector(".chat-shell")?.classList.remove("chat-empty-mode");
  }

  function chatNearBottom() {
    const log = $("chatLog");
    if (!log) return true;
    return log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  }

  function updateChatScrollBtn() {
    const btn = $("chatScrollBtn");
    if (!btn) return;
    btn.classList.toggle("hidden", !!state.chat.pinned);
  }

  function scrollChatToEnd(force = false) {
    const log = $("chatLog");
    if (!log) return;
    if (!force && !state.chat.pinned) return;
    log.scrollTop = log.scrollHeight;
    state.chat.pinned = true;
    updateChatScrollBtn();
  }

  function escapeHtml(s) {
    return String(s ?? "").replace(/[&<>"']/g, (ch) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
    ));
  }

  function inlineMarkdown(text) {
    let html = escapeHtml(text);
    html = html.replace(/`([^`\n]+)`/g, '<code class="inline-code">$1</code>');
    html = html.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    html = html.replace(/(^|[\s(])\*([^*\n]+)\*(?=$|[\s).,!?:;])/g, "$1<em>$2</em>");
    html = html.replace(/^### (.+)$/gm, '<span class="md-h3">$1</span>');
    html = html.replace(/^## (.+)$/gm, '<span class="md-h2">$1</span>');
    html = html.replace(/^# (.+)$/gm, '<span class="md-h1">$1</span>');
    html = html.replace(/^\s*[-*] (.+)$/gm, '<span class="md-li">• $1</span>');
    return html;
  }

  function buildCodeBlock(code, lang) {
    const block = document.createElement("div");
    block.className = "code-block";
    const head = document.createElement("div");
    head.className = "code-head";
    const langEl = document.createElement("span");
    langEl.textContent = lang || "code";
    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "code-copy";
    copy.textContent = "คัดลอก";
    copy.addEventListener("click", () => {
      copyText(code);
      toast("คัดลอกโค้ดแล้ว");
    });
    head.append(langEl, copy);
    const pre = document.createElement("code");
    pre.textContent = code;
    block.append(head, pre);
    return block;
  }

  // Progressive-friendly markdown: applied only after a reply finishes so
  // streaming stays a plain text append (cheap + cancellation safe).
  function renderMessageBody(body, text) {
    if (!body) return;
    const src = String(text ?? "");
    body.textContent = "";
    const parts = src.split("```");
    parts.forEach((part, i) => {
      if (i % 2 === 1) {
        let lang = "";
        let code = part;
        const nl = part.indexOf("\n");
        if (nl > 0 && nl <= 24) {
          lang = part.slice(0, nl).trim();
          code = part.slice(nl + 1);
        }
        body.appendChild(buildCodeBlock(code.replace(/\n$/, ""), lang));
      } else if (part) {
        const div = document.createElement("div");
        div.className = "md-text";
        div.innerHTML = inlineMarkdown(part.replace(/^\n+|\n+$/g, ""));
        body.appendChild(div);
      }
    });
  }

  // ------------------------------------------------------------------ chat history + attachments
  const CHAT_HISTORY_KEY = "arch-local-ai.chat.history";
  const CHAT_CURRENT_KEY = "arch-local-ai.chat.current";
  const CHAT_MAX_SESSIONS = 30;
  const CHAT_MAX_TEXT_BYTES = 200 * 1024;
  const CHAT_MAX_IMAGE_BYTES = 5 * 1024 * 1024;

  function cloneChatMessage(m) {
    const out = { role: m.role || "user", content: m.content || "" };
    if (Array.isArray(m.attachments) && m.attachments.length) {
      out.attachments = m.attachments.map((a) => ({ ...a }));
    }
    return out;
  }

  function chatSessionId() {
    return `c-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  }

  function currentChatSession() {
    return (state.chat.history || []).find((s) => s.id === state.chat.currentId) || null;
  }

  function createChatSession(persist = true) {
    const s = {
      id: chatSessionId(),
      title: "แชทใหม่",
      model: "",
      createdAt: Date.now(),
      updatedAt: Date.now(),
      messages: [],
      settings: {},
    };
    state.chat.history.unshift(s);
    state.chat.currentId = s.id;
    if (persist) saveChatSessions();
    return s;
  }

  function deriveChatTitle(messages) {
    const first = (messages || []).find((m) => m.role === "user" && String(m.content || "").trim());
    if (!first) return "แชทใหม่";
    const line = String(first.content).trim().split(/\r?\n/)[0].trim();
    return line.length > 44 ? `${line.slice(0, 44)}…` : line || "แชทใหม่";
  }

  function saveChatSessions() {
    const write = (sessions) => {
      state.chat.history.sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));
      state.chat.history = state.chat.history.slice(0, CHAT_MAX_SESSIONS);
      localStorage.setItem(CHAT_HISTORY_KEY, JSON.stringify(state.chat.history));
      localStorage.setItem(CHAT_CURRENT_KEY, state.chat.currentId || "");
    };
    try {
      write(state.chat.history);
    } catch {
      try {
        const strip = (imgs) => state.chat.history.map((s, i) => ({
          ...s,
          messages: (s.messages || []).map((m) => ({
            role: m.role,
            content: m.content || "",
            attachments: (m.attachments || [])
              .filter((a) => !imgs || i === 0 || a.type !== "image")
              .map((a) => (a.type === "image" ? { type: "text", name: a.name, size: a.size, text: "(รูปภาพถูกตัดออกจากประวัติเพื่อประหยัดพื้นที่)" } : a)),
          })),
        }));
        write(strip(false));
      } catch {
        try {
          write(state.chat.history.map((s) => ({
            id: s.id, title: s.title, model: s.model, createdAt: s.createdAt, updatedAt: s.updatedAt,
            settings: s.settings || {},
            messages: (s.messages || []).map((m) => ({ role: m.role, content: m.content || "" })),
          })));
        } catch {}
      }
    }
  }

  function saveCurrentChatSession() {
    let s = currentChatSession();
    if (!s) s = createChatSession(false);
    s.messages = (state.chat.messages || []).map(cloneChatMessage);
    s.updatedAt = Date.now();
    s.model = ($("chatModel") && $("chatModel").value) || s.model || "";
    s.title = deriveChatTitle(s.messages);
    s.settings = {
      system: $("chatSystem") ? $("chatSystem").value : "",
      temperature: $("chatTemp") ? $("chatTemp").value : "",
      top_p: $("chatTopP") ? $("chatTopP").value : "",
      maxTokens: $("chatMaxTokens") ? $("chatMaxTokens").value : "",
      reasoning: $("chatReasoning") ? $("chatReasoning").value : "",
    };
    saveChatSessions();
    renderChatHistory();
  }

  function setChatModelValue(value) {
    let found = false;
    for (const id of ["chatModel", "chatModelQuick"]) {
      const sel = $(id);
      if (sel && value && [...sel.options].some((o) => o.value === value)) {
        sel.value = value;
        found = true;
      }
    }
    state.chat.lastResponseId = null;
    state.chat.pendingModel = value && !found ? value : null;
    updateChatBackendSub();
    return found;
  }

  function updateChatEmptyModel() {
    const el = $("chatEmptyModel");
    if (!el) return;
    const key = ($("chatModel") && $("chatModel").value) || ($("chatModelQuick") && $("chatModelQuick").value) || "";
    const m = key ? modelByKey(key) : null;
    el.textContent = m ? (m.display_name || m.key) : (key || "");
  }

  function updateChatBackendSub() {
    const sub = $("chatBackendSub");
    const key = ($("chatModel") && $("chatModel").value) || ($("chatModelQuick") && $("chatModelQuick").value) || "";
    const m = modelByKey(key);
    const statusStrata = (state.status && state.status.strata) || null;
    if (sub) {
      if (m && m.backend === "strata") {
        const installed = m.strata_installed ?? (statusStrata ? statusStrata.installed : false);
        const running = m.strata_running ?? (statusStrata ? statusStrata.running : false);
        const port = m.strata_effective_port ?? m.strata_port ?? (statusStrata ? statusStrata.port : null) ?? "—";
        const stateName = m.strata_state ?? (statusStrata ? statusStrata.state : "");
        const synthetic = { strata_installed: installed, strata_running: running, strata_state: stateName };
        const status = strataStateLabel(synthetic);
        const extra = [];
        if (m.strata_pid != null) extra.push(`PID ${m.strata_pid}`);
        if (m.strata_external) extra.push("external");
        else if (m.strata_managed) extra.push("managed");
        if (m.strata_fallback_port != null) extra.push(`fallback ${m.strata_fallback_port}`);
        sub.textContent = `Strata · แยกพอร์ต ${port} · ${status}${extra.length ? ` · ${extra.join(" · ")}` : ""}`;
      } else {
        sub.textContent = "";
      }
    }
    updateChatEmptyModel();
  }

  function applyPendingChatModel() {
    const pending = state.chat.pendingModel;
    if (pending) {
      if (setChatModelValue(pending)) state.chat.pendingModel = null;
      updateChatBackendSub();
      return;
    }
    const cur = $("chatModel")?.value;
    const quick = $("chatModelQuick");
    if (cur && quick && [...quick.options].some((o) => o.value === cur)) quick.value = cur;
    updateChatBackendSub();
  }

  function syncChatModelFrom(src, dst) {
    if (!src) return;
    const val = src.value;
    if (dst && [...dst.options].some((o) => o.value === val)) dst.value = val;
    const m = modelByKey(val);
    if (m?.max_context_length) {
      $("chatContext").value = clamp(Math.min(Number(m.max_context_length), 8192), 128, 1048576);
    }
    state.chat.lastResponseId = null;
    updateChatBackendSub();
  }

  function applyChatSessionSettings(s) {
    if (!s) return;
    const st = s.settings || {};
    if (st.system != null && $("chatSystem")) $("chatSystem").value = st.system;
    if (st.temperature != null && $("chatTemp")) $("chatTemp").value = st.temperature;
    if (st.top_p != null && $("chatTopP")) $("chatTopP").value = st.top_p;
    if (st.maxTokens != null && $("chatMaxTokens")) $("chatMaxTokens").value = st.maxTokens;
    if (st.reasoning != null && $("chatReasoning")) $("chatReasoning").value = st.reasoning;
    if (s.model) setChatModelValue(s.model);
  }

  function loadChatSessions() {
    try {
      const raw = JSON.parse(localStorage.getItem(CHAT_HISTORY_KEY) || "[]");
      state.chat.history = Array.isArray(raw) ? raw.filter((s) => s && typeof s === "object" && s.id) : [];
    } catch {
      state.chat.history = [];
    }
    try { state.chat.currentId = localStorage.getItem(CHAT_CURRENT_KEY) || null; } catch { state.chat.currentId = null; }
    if (!state.chat.history.length) createChatSession(false);
    if (!state.chat.currentId || !state.chat.history.some((s) => s.id === state.chat.currentId)) {
      state.chat.currentId = state.chat.history[0].id;
    }
  }

  function renderChatHistory() {
    const box = $("chatHistoryList");
    if (!box) return;
    const sessions = state.chat.history || [];
    box.textContent = "";
    if (!sessions.length) {
      box.innerHTML = `<p class="muted small">ยังไม่มีประวัติ</p>`;
      return;
    }
    for (const s of sessions) {
      const item = document.createElement("div");
      item.className = `chat-history-item${s.id === state.chat.currentId ? " active" : ""}`;
      const main = document.createElement("button");
      main.type = "button";
      main.className = "chat-history-btn";
      main.title = s.title || "แชทใหม่";
      const title = document.createElement("b");
      title.textContent = s.title || "แชทใหม่";
      const meta = document.createElement("small");
      meta.className = "muted";
      const count = (s.messages || []).length;
      meta.textContent = `${count} ข้อความ${s.updatedAt ? ` · ${fmtAgo(s.updatedAt / 1000)}` : ""}`;
      main.append(title, meta);
      main.addEventListener("click", () => switchChatSession(s.id));
      const del = document.createElement("button");
      del.type = "button";
      del.className = "chat-history-del";
      del.title = "ลบแชทนี้";
      del.setAttribute("aria-label", "ลบแชทนี้");
      del.textContent = "✕";
      del.addEventListener("click", (ev) => {
        ev.stopPropagation();
        deleteChatSession(s.id);
      });
      item.append(main, del);
      box.appendChild(item);
    }
  }

  function switchChatSession(id) {
    if (id === state.chat.currentId) return;
    if (state.chat.busy) { toast("รอคำตอบเสร็จก่อนสลับแชท", true); return; }
    saveCurrentChatSession();
    const s = state.chat.history.find((x) => x.id === id);
    if (!s) return;
    state.chat.currentId = id;
    state.chat.messages = (s.messages || []).map(cloneChatMessage);
    state.chat.lastResponseId = null;
    state.chat.lastPayload = null;
    applyChatSessionSettings(s);
    try { localStorage.setItem(CHAT_CURRENT_KEY, id); } catch {}
    renderChatMessages();
    renderChatHistory();
  }

  function deleteChatSession(id) {
    if (state.chat.busy) { toast("รอคำตอบเสร็จก่อนลบแชท", true); return; }
    if (!confirm("ลบแชทนี้ออกจากประวัติ?")) return;
    const idx = state.chat.history.findIndex((s) => s.id === id);
    if (idx < 0) return;
    state.chat.history.splice(idx, 1);
    if (state.chat.currentId === id) {
      if (state.chat.history.length) {
        const next = state.chat.history[0];
        state.chat.currentId = next.id;
        state.chat.messages = (next.messages || []).map(cloneChatMessage);
        applyChatSessionSettings(next);
      } else {
        state.chat.messages = [];
        createChatSession(false);
      }
      renderChatMessages();
    }
    saveChatSessions();
    renderChatHistory();
  }

  function clearChatHistory() {
    if (state.chat.busy) { toast("รอคำตอบเสร็จก่อนล้างประวัติ", true); return; }
    if (!confirm("ล้างประวัติแชททั้งหมดในเบราว์เซอร์นี้?")) return;
    state.chat.history = [];
    state.chat.currentId = null;
    state.chat.messages = [];
    state.chat.lastResponseId = null;
    state.chat.lastPayload = null;
    createChatSession(false);
    saveChatSessions();
    renderChatMessages();
    renderChatHistory();
    toast("ล้างประวัติแชทแล้ว");
  }

  function renderChatAttachments() {
    const bar = $("chatAttachBar");
    if (!bar) return;
    const list = state.chat.attachments || [];
    bar.textContent = "";
    bar.classList.toggle("hidden", !list.length);
    list.forEach((a, idx) => {
      const chip = document.createElement("span");
      chip.className = "attach-chip";
      chip.title = a.name || "";
      if (a.type === "image") {
        const img = document.createElement("img");
        img.src = a.dataUrl;
        img.alt = a.name || "image";
        chip.appendChild(img);
      } else {
        const tag = document.createElement("span");
        tag.className = "attach-tag mono";
        tag.textContent = "TXT";
        chip.appendChild(tag);
      }
      const name = document.createElement("span");
      name.className = "attach-name";
      name.textContent = a.name || "file";
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "attach-rm";
      rm.title = "เอาไฟล์ออก";
      rm.setAttribute("aria-label", "เอาไฟล์ออก");
      rm.textContent = "✕";
      rm.addEventListener("click", () => {
        state.chat.attachments.splice(idx, 1);
        renderChatAttachments();
      });
      chip.append(name, rm);
      bar.appendChild(chip);
    });
  }

  function renderAttachmentDisplay(content, attachments) {
    if (!attachments || !attachments.length) return;
    const box = document.createElement("div");
    box.className = "msg-attachments";
    for (const a of attachments) {
      if (a.type === "image") {
        const fig = document.createElement("figure");
        fig.className = "msg-attach-img";
        const img = document.createElement("img");
        img.src = a.dataUrl;
        img.alt = a.name || "image";
        img.loading = "lazy";
        img.addEventListener("click", () => window.open(a.dataUrl, "_blank", "noopener"));
        const cap = document.createElement("figcaption");
        cap.textContent = a.name || "image";
        fig.append(img, cap);
        box.appendChild(fig);
      } else {
        const chip = document.createElement("span");
        chip.className = "attach-chip static";
        const tag = document.createElement("span");
        tag.className = "attach-tag mono";
        tag.textContent = "TXT";
        const name = document.createElement("span");
        name.className = "attach-name";
        name.textContent = a.name || "file";
        chip.append(tag, name);
        chip.title = String(a.text || "").slice(0, 400);
        box.appendChild(chip);
      }
    }
    content.appendChild(box);
  }

  function readFileAsDataUrl(file) {
    return new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(String(r.result || ""));
      r.onerror = () => reject(new Error("อ่านไฟล์ไม่สำเร็จ"));
      r.readAsDataURL(file);
    });
  }

  async function handleChatTextFiles(fileList) {
    for (const file of [...fileList]) {
      if (file.size > CHAT_MAX_TEXT_BYTES) {
        toast(`ไฟล์ ${file.name} ใหญ่เกิน 200 KB`, true);
        continue;
      }
      try {
        const text = await file.text();
        state.chat.attachments.push({ type: "text", name: file.name, size: file.size, text: String(text || "").slice(0, CHAT_MAX_TEXT_BYTES) });
      } catch (e) {
        toast(`อ่านไฟล์ ${file.name} ไม่สำเร็จ: ${e.message}`, true);
      }
    }
    renderChatAttachments();
  }

  async function handleChatImageFiles(fileList) {
    for (const file of [...fileList]) {
      if (!/^image\//.test(file.type)) { toast(`${file.name} ไม่ใช่ไฟล์รูปภาพ`, true); continue; }
      if (file.size > CHAT_MAX_IMAGE_BYTES) { toast(`รูป ${file.name} ใหญ่เกิน 5 MB`, true); continue; }
      try {
        const dataUrl = await readFileAsDataUrl(file);
        state.chat.attachments.push({ type: "image", name: file.name, size: file.size, dataUrl });
      } catch (e) {
        toast(`อ่านรูป ${file.name} ไม่สำเร็จ: ${e.message}`, true);
      }
    }
    renderChatAttachments();
  }

  function chatMessageToApi(m) {
    const role = m.role || "user";
    const content = String(m.content || "");
    if (role === "assistant" || !Array.isArray(m.attachments) || !m.attachments.length) {
      return { role, content };
    }
    let text = content;
    const images = [];
    for (const a of m.attachments) {
      if (a.type === "image" && a.dataUrl) {
        images.push({ type: "image_url", image_url: { url: a.dataUrl } });
      } else if (a.type === "text") {
        text += `\n\n[ไฟล์แนบ: ${a.name || "file"}]\n\`\`\`\n${a.text || ""}\n\`\`\``;
      }
    }
    if (!images.length) return { role, content: text };
    return { role, content: [{ type: "text", text }, ...images] };
  }

  function applyOpenWebuiVisibility() {
    const chk = $("hideOpenWebuiChk");
    let hide = false;
    try { hide = localStorage.getItem("arch-local-ai.hideOpenwebui") === "1"; } catch {}
    if (chk) chk.checked = hide;
    // Never assume "installed" before the real /api/components/status response
    // arrives: uninstalled optional components must not flash on page load.
    const installed = !!state.components.loaded && componentInstalled("openwebui");
    const hidden = hide || !installed;
    for (const id of ["openWebuiBtn", "heroOpenWebui"]) {
      const el = $(id);
      if (el) el.classList.toggle("hidden", hidden);
    }
    const panel = $("owuiPanel");
    if (panel) panel.classList.toggle("hidden", hidden);
    const sync = $("imgSync");
    if (sync) sync.classList.toggle("hidden", hidden);
    const toggle = chk ? chk.closest("label") : null;
    if (toggle) toggle.classList.toggle("hidden", !installed);
  }

  function applyChatSideCollapsed(collapsed, persist = true) {
    const layout = document.querySelector(".chat-layout");
    if (!layout) return;
    layout.classList.toggle("side-collapsed", !!collapsed);
    const btn = $("chatSideToggle");
    if (btn) {
      btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
      btn.textContent = collapsed ? "ตัวเลือก" : "ซ่อนตัวเลือก";
      btn.title = collapsed ? "แสดงแผง Playground" : "ซ่อนตัวเลือก";
    }
    if (persist) {
      try { localStorage.setItem("arch-local-ai.chatSideCollapsed", collapsed ? "1" : "0"); } catch {}
    }
  }

  function initChatSideToggle() {
    let stored = null;
    try { stored = localStorage.getItem("arch-local-ai.chatSideCollapsed"); } catch {}
    const collapsed = stored !== null
      ? stored === "1"
      : window.matchMedia("(max-width: 1100px)").matches;
    applyChatSideCollapsed(collapsed, false);
    $("chatSideToggle")?.addEventListener("click", () => {
      const layout = document.querySelector(".chat-layout");
      const nowCollapsed = !(layout && layout.classList.contains("side-collapsed"));
      applyChatSideCollapsed(nowCollapsed);
    });
    $("chatSideBackdrop")?.addEventListener("click", () => applyChatSideCollapsed(true));
  }

  function initChatHistory() {
    initChatSideToggle();
    loadChatSessions();
    const s = currentChatSession();
    state.chat.messages = (s && s.messages ? s.messages : []).map(cloneChatMessage);
    applyChatSessionSettings(s);
    state.chat.attachments = [];
    applyOpenWebuiVisibility();
    renderChatAttachments();
    renderChatHistory();
    renderChatMessages();
  }

  function appendMessage(role, text, opts = {}) {
    hideChatEmpty();
    const log = $("chatLog");
    const wrap = document.createElement("div");
    wrap.className = `msg ${role}`;
    if (opts.index != null) wrap.dataset.index = String(opts.index);

    const avatar = document.createElement("div");
    avatar.className = `msg-avatar ${role}`;
    avatar.setAttribute("aria-hidden", "true");
    avatar.textContent = role === "user" ? "YOU" : "AI";

    const content = document.createElement("div");
    content.className = "msg-content";

    const head = document.createElement("div");
    head.className = "msg-head";
    const name = document.createElement("span");
    name.className = "msg-role";
    name.textContent = CHAT_ROLE_LABEL[role] || role;
    const time = document.createElement("span");
    time.className = "msg-time";
    time.textContent = opts.time || chatTimeLabel();
    head.append(name, time);

    const body = document.createElement("div");
    body.className = "msg-body";
    body.textContent = text;

    content.append(head, body);
    renderAttachmentDisplay(content, opts.attachments);

    if (role === "assistant") {
      wrap.classList.add("streaming");
      if (opts.index != null) {
        attachChatActions(wrap, opts.index);
      } else {
        const actions = document.createElement("div");
        actions.className = "msg-actions";
        const copy = document.createElement("button");
        copy.type = "button";
        copy.className = "msg-action";
        copy.textContent = "คัดลอก";
        copy.addEventListener("click", () => {
          copyText(body.textContent || "");
          toast("คัดลอกข้อความแล้ว");
        });
        actions.appendChild(copy);
        content.appendChild(actions);
      }
    } else if (opts.index != null) {
      attachChatActions(wrap, opts.index);
    }

    wrap.append(avatar, content);
    log.appendChild(wrap);
    if (!opts.noScroll) scrollChatToEnd();
    return body;
  }

  function attachChatActions(wrap, index) {
    if (!wrap || wrap.querySelector(".msg-actions")) return;
    const msg = state.chat.messages[index];
    const content = wrap.querySelector(".msg-content");
    if (!msg || !content) return;
    const actions = document.createElement("div");
    actions.className = "msg-actions";
    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "msg-action";
    copy.textContent = "คัดลอก";
    copy.addEventListener("click", () => {
      copyText(msg.content || "");
      toast("คัดลอกข้อความแล้ว");
    });
    actions.appendChild(copy);
    if (msg.role === "user") {
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "msg-action";
      edit.textContent = "แก้ไข";
      edit.addEventListener("click", () => startEditMessage(index, wrap));
      actions.appendChild(edit);
      if (index === state.chat.messages.length - 1) {
        const regen = document.createElement("button");
        regen.type = "button";
        regen.className = "msg-action";
        regen.textContent = "สร้างใหม่";
        regen.addEventListener("click", () => regenerateFrom(index));
        actions.appendChild(regen);
      }
    } else if (msg.role === "assistant") {
      const regen = document.createElement("button");
      regen.type = "button";
      regen.className = "msg-action";
      regen.textContent = "สร้างใหม่";
      regen.addEventListener("click", () => regenerateFrom(index));
      actions.appendChild(regen);
    }
    content.appendChild(actions);
  }

  function startEditMessage(index, wrap) {
    if (state.chat.busy) { toast("รอคำตอบเสร็จก่อนแก้ข้อความ", true); return; }
    const msg = state.chat.messages[index];
    const body = wrap.querySelector(".msg-body");
    const content = wrap.querySelector(".msg-content");
    if (!msg || !body || !content) return;
    const editor = document.createElement("textarea");
    editor.className = "input msg-edit-input";
    editor.rows = Math.min(8, Math.max(2, String(msg.content || "").split("\n").length + 1));
    editor.value = msg.content || "";
    const bar = document.createElement("div");
    bar.className = "msg-edit-bar";
    const save = document.createElement("button");
    save.type = "button";
    save.className = "btn small";
    save.textContent = "บันทึกและส่งใหม่";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "btn ghost small";
    cancel.textContent = "ยกเลิก";
    const oldActions = content.querySelector(".msg-actions");
    if (oldActions) oldActions.classList.add("hidden");
    body.classList.add("hidden");
    cancel.addEventListener("click", () => {
      editor.remove();
      bar.remove();
      body.classList.remove("hidden");
      oldActions?.classList.remove("hidden");
    });
    save.addEventListener("click", async () => {
      const next = editor.value.trim();
      if (!next) { toast("ข้อความว่าง", true); return; }
      msg.content = next;
      state.chat.messages = state.chat.messages.slice(0, index + 1);
      editor.remove();
      bar.remove();
      renderChatMessages();
      saveCurrentChatSession();
      await runChatCompletion();
    });
    body.after(editor);
    editor.after(bar);
    editor.focus();
    editor.setSelectionRange(editor.value.length, editor.value.length);
  }

  function regenerateFrom(index) {
    if (state.chat.busy) { toast("รอคำตอบเสร็จก่อนสร้างใหม่", true); return; }
    const msg = state.chat.messages[index];
    if (!msg) return;
    state.chat.messages = state.chat.messages.slice(0, msg.role === "assistant" ? index : index + 1);
    while (state.chat.messages.length && state.chat.messages[state.chat.messages.length - 1].role !== "user") {
      state.chat.messages.pop();
    }
    if (!state.chat.messages.length) {
      toast("ไม่พบข้อความผู้ใช้ให้สร้างใหม่", true);
      renderChatMessages();
      return;
    }
    renderChatMessages();
    saveCurrentChatSession();
    runChatCompletion();
  }

  function renderChatMessages() {
    const log = $("chatLog");
    if (!log) return;
    log.textContent = "";
    state.chat.currentBody = null;
    state.chat.currentReasoning = null;
    state.chat.currentReasoningDetails = null;
    state.chat.currentReasoningSummary = null;
    state.chat.currentText = "";
    const messages = state.chat.messages || [];
    if (!messages.length) {
      showChatEmpty();
      updateChatScrollBtn();
      return;
    }
    hideChatEmpty();
    messages.forEach((m, idx) => {
      const body = appendMessage(m.role, m.content || "", {
        index: idx,
        attachments: m.attachments,
        noScroll: true,
        time: m.time || "",
      });
      if (m.role === "assistant") {
        try { renderMessageBody(body, m.content || ""); } catch {}
        const wrap = body.closest(".msg");
        if (wrap) wrap.classList.remove("streaming");
      }
    });
    scrollChatToEnd(true);
    updateChatScrollBtn();
  }

  function newChat() {
    if (state.chat.busy) {
      if (state.chat.controller) { try { state.chat.controller.abort(); } catch {} }
      toast("หยุดคำตอบแล้ว — กด New chat อีกครั้งเพื่อเริ่มแชทใหม่");
      return;
    }
    saveCurrentChatSession();
    state.chat.messages = [];
    state.chat.attachments = [];
    state.chat.lastResponseId = null;
    state.chat.lastPayload = null;
    state.chat.currentBody = null;
    state.chat.currentReasoning = null;
    state.chat.currentReasoningDetails = null;
    state.chat.currentReasoningSummary = null;
    state.chat.currentText = "";
    state.chat.usage = null;
    state.chat.timings = null;
    state.chat.pinned = true;
    const cur = currentChatSession();
    if (cur && !(cur.messages || []).length) {
      cur.title = "แชทใหม่";
      cur.settings = {};
      cur.updatedAt = Date.now();
    } else {
      createChatSession(false);
    }
    saveChatSessions();
    const log = $("chatLog");
    if (log) log.textContent = "";
    renderChatAttachments();
    showChatEmpty();
    updateChatScrollBtn();
    resetChatStats();
    updateChatRequestPreview({});
    renderChatHistory();
    if ($("chatInput")) $("chatInput").focus();
  }

  function resetChatStats() {
    for (const id of ["statLoad", "statPrompt", "statPromptTps", "statTtft", "statTps", "statIn", "statOut", "statTotal"]) {
      const el = $(id);
      if (el) el.textContent = "—";
    }
    $("loadProgressBar").style.width = "0%";
    $("promptProgressBar").style.width = "0%";
    $("chatPhase").textContent = "idle";
  }

  function ensureReasoningBody() {
    const chat = state.chat;
    if (chat.currentReasoning) return chat.currentReasoning;
    hideChatEmpty();
    const log = $("chatLog");

    const wrap = document.createElement("div");
    wrap.className = "msg assistant thinking-msg";
    const avatar = document.createElement("div");
    avatar.className = "msg-avatar assistant";
    avatar.setAttribute("aria-hidden", "true");
    avatar.textContent = "AI";

    const content = document.createElement("div");
    content.className = "msg-content";

    const details = document.createElement("details");
    details.className = "thinking";
    details.open = true;
    const summary = document.createElement("summary");
    summary.textContent = "กำลังคิด…";
    const body = document.createElement("div");
    body.className = "msg-body reasoning";
    details.append(summary, body);
    content.appendChild(details);
    wrap.append(avatar, content);
    log.appendChild(wrap);

    chat.currentReasoning = body;
    chat.currentReasoningDetails = details;
    chat.currentReasoningSummary = summary;
    scrollChatToEnd();
    return body;
  }

  const openAiText = (v) => {
    if (typeof v === "string") return v;
    if (Array.isArray(v)) {
      return v.map((part) => {
        if (typeof part === "string") return part;
        if (part && typeof part === "object") return part.text || part.content || "";
        return "";
      }).join("");
    }
    return "";
  };

  const LIVE_SPEED_WINDOW_MS = 1500;
  const LIVE_SPEED_MIN_INTERVAL_MS = 50;
  const LIVE_SPEED_PAINT_MS = 200;

  function chatRecordLiveToken(now, count) {
    const chat = state.chat;
    const n = Math.max(1, Number(count) || 1);
    if (!Array.isArray(chat.tokenTimes)) chat.tokenTimes = [];
    for (let i = 0; i < n; i++) chat.tokenTimes.push(now);
    chat.tokens += n;
    const cutoff = now - LIVE_SPEED_WINDOW_MS;
    while (chat.tokenTimes.length && chat.tokenTimes[0] < cutoff) chat.tokenTimes.shift();
    const since = now - (chat.firstDelta || now);
    if (chat.tokens < 2 || since < LIVE_SPEED_MIN_INTERVAL_MS) return null;
    if (since < LIVE_SPEED_WINDOW_MS) return ((chat.tokens - 1) / since) * 1000;
    return (chat.tokenTimes.length / LIVE_SPEED_WINDOW_MS) * 1000;
  }

  function handleOpenAIChunk(data) {
    const chat = state.chat;
    const phase = $("chatPhase");
    if (!data || typeof data !== "object") return;
    if (data.error) {
      const msg = typeof data.error === "string" ? data.error : (data.error.message || JSON.stringify(data.error));
      phase.textContent = "error";
      toast(`llama-swap error: ${msg}`, true);
      return;
    }
    if (typeof data.model === "string" && data.model) $("chatInstance").textContent = data.model;
    if (data.usage && typeof data.usage === "object") chat.usage = data.usage;
    if (data.timings && typeof data.timings === "object") chat.timings = data.timings;

    const choices = Array.isArray(data.choices) ? data.choices : [];
    for (const choice of choices) {
      if (!choice || typeof choice !== "object") continue;
      const delta = choice.delta || {};
      const reason = openAiText(delta.reasoning_content ?? delta.reasoning);
      const content = openAiText(delta.content);
      const toolCalls = Array.isArray(delta.tool_calls) ? delta.tool_calls : [];
      const now = performance.now();
      let gotDelta = false;
      if (reason) {
        const rb = ensureReasoningBody();
        rb.textContent += reason;
        gotDelta = true;
        if (chat.currentReasoningDetails) {
          chat.currentReasoningSummary.textContent = "กำลังคิด…";
        }
      }
      if (content) {
        if (!chat.currentBody) chat.currentBody = appendMessage("assistant", "");
        chat.currentText += content;
        chat.currentBody.textContent += content;
        gotDelta = true;
      }
      if (toolCalls.length) gotDelta = true;
      if (gotDelta) {
        const tokenUnits = (reason ? 1 : 0) + (content ? 1 : 0) + (toolCalls.length ? 1 : 0);
        const firstToken = !chat.firstDelta;
        if (firstToken) {
          chat.firstDelta = now;
          $("statTtft").textContent = fmtSec((chat.firstDelta - chat.startTime) / 1000);
        }
        chat.lastDelta = now;
        chat.deltas++;
        const tps = chatRecordLiveToken(now, tokenUnits || 1);
        const ttft = (chat.firstDelta - chat.startTime) / 1000;
        const source = ($("chatModel").value || "model").split("/").pop();
        if (firstToken || now - (chat.lastPaint || 0) >= LIVE_SPEED_PAINT_MS) {
          chat.lastPaint = now;
          $("statTps").textContent = tps == null ? "—" : fmtSpeed(tps);
          updateLive({
            tps,
            ttft,
            tokens: chat.tokens,
            source,
            phase: "generating",
            active: true,
          });
        }
        scrollChatToEnd();
      }
      if (reason) {
        phase.textContent = "thinking…";
      }
      if (content || (toolCalls.length && !reason)) {
        phase.textContent = "generating…";
      }
      if (choice.finish_reason) phase.textContent = `finish: ${choice.finish_reason}`;
    }
  }

  function finalizeChatStats(totalSeconds) {
    const chat = state.chat;
    const usage = chat.usage || {};
    const timings = chat.timings || {};
    const promptN = usage.prompt_tokens ?? timings.prompt_n;
    const streamN = chat.tokens || chat.deltas || 0;
    const outN = usage.completion_tokens ?? timings.predicted_n ?? (streamN || null);
    if (promptN != null) $("statIn").textContent = fmtNum(promptN);
    if (outN != null) $("statOut").textContent = fmtNum(outN);
    if (timings.prompt_per_second != null) {
      $("statPromptTps").textContent = `${Number(timings.prompt_per_second).toFixed(1)} tok/s`;
    }
    if (timings.prompt_ms != null) {
      $("statPrompt").textContent = fmtSec(Number(timings.prompt_ms) / 1000);
      $("promptProgressBar").style.width = "100%";
    }
    const ttft = chat.firstDelta
      ? (chat.firstDelta - chat.startTime) / 1000
      : (timings.prompt_ms != null ? Number(timings.prompt_ms) / 1000 : null);
    if (ttft != null) $("statTtft").textContent = fmtSec(ttft);
    let tps = null;
    if (timings.predicted_per_second != null && Number(timings.predicted_per_second) > 0) {
      tps = Number(timings.predicted_per_second);
    }
    if (tps == null && Number(timings.predicted_ms) > 0) {
      const pn = timings.predicted_n != null ? Number(timings.predicted_n) : Number(outN || 0);
      if (pn > 0) tps = pn / (Number(timings.predicted_ms) / 1000);
    }
    if (tps == null && outN != null && Number(outN) > 1) {
      const endPerf = chat.startTime + totalSeconds * 1000;
      let decodeSecs = null;
      if (chat.firstDelta) decodeSecs = (endPerf - chat.firstDelta) / 1000;
      else if (ttft != null) decodeSecs = totalSeconds - Number(ttft || 0);
      if (decodeSecs != null && decodeSecs > 0) tps = (Number(outN) - 1) / decodeSecs;
    }
    chat.avgDecodeTps = tps;
    $("statTps").textContent = tps == null ? "—" : fmtSpeed(tps);
    if (timings.prompt_ms != null || timings.predicted_ms != null) {
      const computeMs = Number(timings.prompt_ms || 0) + Number(timings.predicted_ms || 0);
      const loadMs = Math.max(0, totalSeconds * 1000 - computeMs);
      if (loadMs > 25) {
        $("statLoad").textContent = fmtSec(loadMs / 1000);
        $("loadProgressBar").style.width = "100%";
      }
    }
    $("statTotal").textContent = fmtSec(totalSeconds);
    updateLive({
      tps,
      ttft,
      tokens: outN || chat.tokens || 0,
      source: ($("chatModel").value || "model").split("/").pop(),
      phase: "idle",
      active: false,
    });
  }

  async function sendChat() {
    if (state.chat.busy) return;
    const model = $("chatModel").value;
    const input = $("chatInput").value.trim();
    const attachments = (state.chat.attachments || []).slice();
    if (!model) { toast("เลือกโมเดลก่อน", true); return; }
    if (!input && !attachments.length) return;
    const hasImage = attachments.some((a) => a.type === "image");
    const content = input || (hasImage ? "อธิบายรูปที่แนบให้หน่อย" : "สรุปเนื้อหาไฟล์แนบให้หน่อย");
    const userMsg = { role: "user", content, attachments };
    state.chat.messages.push(userMsg);
    state.chat.attachments = [];
    renderChatAttachments();
    $("chatInput").value = "";
    $("chatInput").style.height = "";
    renderChatMessages();
    saveCurrentChatSession();
    await runChatCompletion();
  }

  async function runChatCompletion() {
    if (state.chat.busy) return;
    const model = $("chatModel").value || ($("chatModelQuick") ? $("chatModelQuick").value : "");
    if (!model) { toast("เลือกโมเดลก่อน", true); return; }
    const history = (state.chat.messages || []).slice();
    if (!history.length || history[history.length - 1].role !== "user") {
      toast("ไม่มีข้อความผู้ใช้ให้ส่ง", true);
      return;
    }

    state.chat.busy = true;
    $("chatSend").disabled = true;
    $("chatSend2").disabled = true;
    $("chatStop").disabled = false;
    const chatModelMeta = modelByKey(model) || {};
    const chatBackend = chatModelMeta.backend === "strata" ? "strata" : "llama-swap";
    $("chatPhase").textContent = "starting…";
    $("chatInstance").textContent = model;
    resetChatStats();
    $("chatPhase").textContent = chatBackend === "strata"
      ? "starting (Strata backend)…"
      : "starting (llama-swap auto-load)…";
    const chatStrata = chatBackend === "strata"
      ? (state.status?.strata || {})
      : {};
    const chatStrataPort = chatModelMeta.strata_effective_port ?? chatModelMeta.strata_port ?? chatStrata.port ?? "—";
    $("statLoad").textContent = chatBackend === "strata"
      ? ((chatModelMeta.strata_state ?? chatStrata.state) === "error"
          ? "strata error"
          : ((chatModelMeta.strata_running ?? chatStrata.running)
              ? `strata · port ${chatStrataPort}`
              : "strata offline…"))
      : "auto-load…";
    updateChatBackendSub();

    state.chat.pinned = true;
    state.chat.currentBody = null;
    state.chat.currentReasoning = null;
    state.chat.currentReasoningDetails = null;
    state.chat.currentReasoningSummary = null;
    state.chat.currentText = "";
    state.chat.usage = null;
    state.chat.timings = null;
    state.chat.startTime = performance.now();
    state.chat.firstDelta = 0;
    state.chat.lastDelta = 0;
    state.chat.deltas = 0;
    state.chat.tokens = 0;
    state.chat.tokenTimes = [];
    state.chat.lastPaint = 0;
    state.chat.avgDecodeTps = null;
    state.chat.promptStart = 0;
    state.chat.promptEnd = 0;

    const payloadMessages = [];
    const sys = $("chatSystem").value.trim();
    if (sys) payloadMessages.push({ role: "system", content: sys });
    for (const m of history) payloadMessages.push(chatMessageToApi(m));

    const payload = {
      model,
      messages: payloadMessages,
      stream: true,
      stream_options: { include_usage: true },
      temperature: Number($("chatTemp").value) || 0,
      top_p: Number($("chatTopP").value) || 0.95,
      max_tokens: Number($("chatMaxTokens").value) || 1024,
    };
    const seedRaw = $("chatSeed").value.trim();
    if (seedRaw !== "") payload.seed = Number(seedRaw);
    const reasoning = $("chatReasoning").value;
    if (reasoning) payload.reasoning = reasoning;
    const setNum = (id, key) => {
      const v = $(id).value.trim();
      if (v !== "" && Number.isFinite(Number(v))) payload[key] = Number(v);
    };
    setNum("chatTopK", "top_k");
    setNum("chatMinP", "min_p");
    setNum("chatRepeat", "repeat_penalty");
    if (sys) payload.system_prompt = sys;
    state.chat.lastPayload = payload;
    updateChatRequestPreview(payload);
    $("chatPhase").textContent = "prefill (processing prompt)…";
    updateLive({
      tps: null,
      ttft: null,
      tokens: 0,
      source: model.split("/").pop(),
      phase: "prefill",
      active: true,
    });

    let errorPhase = false;
    let stopped = false;
    state.chat.controller = new AbortController();
    try {
      const res = await fetch("/api/chat?source=playground", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        signal: state.chat.controller.signal,
      });
      if (!res.ok) {
        let text = "";
        try { text = await res.text(); } catch {}
        let msg = text || `HTTP ${res.status}`;
        try {
          const obj = JSON.parse(text);
          msg = obj?.error?.message || obj?.error || msg;
        } catch {}
        throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        buffer = buffer.replace(/\r/g, "");
        let idx;
        while ((idx = buffer.indexOf("\n\n")) >= 0) {
          const raw = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);
          const dataLines = [];
          for (const line of raw.split("\n")) {
            if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
          }
          if (!dataLines.length) continue;
          const joined = dataLines.join("\n").trim();
          if (!joined || joined === "[DONE]") continue;
          let data;
          try { data = JSON.parse(joined); } catch { continue; }
          handleOpenAIChunk(data);
        }
      }
      if ($("chatPhase").textContent.startsWith("error")) errorPhase = true;
      else $("chatPhase").textContent = "done";
    } catch (e) {
      if (e.name === "AbortError") {
        stopped = true;
        $("chatPhase").textContent = "stopped";
        toast("หยุด generation แล้ว");
      } else {
        errorPhase = true;
        $("chatPhase").textContent = "error";
        toast(`Chat error: ${e.message}`, true);
      }
    } finally {
      const totalSeconds = (performance.now() - state.chat.startTime) / 1000;
      finalizeChatStats(totalSeconds);
      const assistantText = state.chat.currentText || state.chat.currentBody?.textContent || "";
      const reasoningText = state.chat.currentReasoning?.textContent || "";

      if (assistantText) {
        state.chat.messages.push({ role: "assistant", content: assistantText });
      } else if (reasoningText) {
        state.chat.messages.push({ role: "assistant", content: `(${reasoningText})` });
      }
      state.chat.busy = false;
      state.chat.controller = null;
      $("chatSend").disabled = false;
      $("chatSend2").disabled = false;
      $("chatStop").disabled = true;
      saveCurrentChatSession();
      renderChatMessages();
      renderChatHistory();
      scrollChatToEnd(true);
      refreshStatus();
      if (state.activeTab === "api") loadUsage();
      pollLiveFromUsage();
    }
  }

  function stopChat() {
    if (state.chat.controller) state.chat.controller.abort();
    else abortGeneration();
  }

  function updateChatRequestPreview(payload) {
    try {
      $("chatRequestPreview").textContent = JSON.stringify(payload, null, 2);
    } catch {
      $("chatRequestPreview").textContent = "—";
    }
  }

  function chatCurl() {
    const payload = state.chat.lastPayload;
    if (!payload) { toast("ยังไม่มี request", true); return; }
    const base = (state.api.openaiBase || `${location.origin}/v1`).replace(/\/$/, "");
    const auth = state.api.require_key ? `  -H "Authorization: Bearer lmsd_YOUR_KEY" \\\n` : "";
    const curl =
      `curl -N ${base}/chat/completions \\\n` +
      `  -H "Content-Type: application/json" \\\n` +
      auth +
      `  -d '${JSON.stringify(payload).replace(/'/g, "'\\''")}'`;
    copyText(curl);
  }

  // ------------------------------------------------------------------ benchmark
  async function loadBenchmarks() {
    try {
      const res = await api("/api/benchmark");
      state.bench.items = res.items || [];
      renderBenchmarks();
    } catch (e) {
      const body = $("benchBody");
      if (body) body.innerHTML = `<tr><td colspan="7" class="muted">โหลดผล benchmark ไม่ได้: ${esc(e.message)}</td></tr>`;
    }
  }

  function renderBenchmarks() {
    const body = $("benchBody");
    if (!body) return;
    const items = state.bench.items || [];
    $("benchCount").textContent = items.length ? `${items.length} ผล` : "";
    body.textContent = "";
    if (!items.length) {
      body.innerHTML = `<tr><td colspan="7" class="muted">ยังไม่มีผล benchmark — กด Run Benchmark ที่หน้าแชท</td></tr>`;
      return;
    }
    for (const it of items) {
      const tr = document.createElement("tr");
      const cells = [
        fmtTime(it.ts),
        it.model || "—",
        it.ttft == null ? "—" : `${Number(it.ttft).toFixed(3)}s`,
        it.tps == null ? "—" : Number(it.tps).toFixed(1),
        it.peak_vram_mib == null ? "—" : `${(Number(it.peak_vram_mib) / 1024).toFixed(2)} GB`,
        it.load_time == null ? "—" : `${Number(it.load_time).toFixed(2)}s`,
        it.output_tokens == null ? "—" : fmtNum(it.output_tokens),
      ];
      cells.forEach((v, i) => {
        const td = document.createElement("td");
        td.textContent = v;
        if (i === 1) td.className = "model-name";
        tr.appendChild(td);
      });
      tr.title = it.preview || "";
      body.appendChild(tr);
    }
  }

  async function runBenchmark() {
    if (state.bench.busy) return;
    const model = $("chatModel").value;
    if (!model) { toast("เลือกโมเดลก่อน", true); return; }
    state.bench.busy = true;
    $("chatBenchmark").disabled = true;
    $("chatBenchmark").textContent = "⏳ กำลัง benchmark…";
    toast(`เริ่ม benchmark ${model} — อาจใช้เวลาหลายนาที`);
    try {
      const res = await api("/api/benchmark", {
        method: "POST",
        body: JSON.stringify({ model }),
      });
      if (res.ok) {
        toast(`Benchmark: TTFT ${res.ttft == null ? "—" : Number(res.ttft).toFixed(3) + "s"} · ${res.tps == null ? "—" : Number(res.tps).toFixed(1) + " tok/s"} · Peak VRAM ${res.peak_vram_mib ? (Number(res.peak_vram_mib) / 1024).toFixed(2) + " GB" : "—"}`);
      } else {
        toast(`Benchmark ไม่สำเร็จ: ${res.error || "unknown"}`, true);
      }
      await Promise.all([loadBenchmarks(), refreshStatus()]);
    } catch (e) {
      toast(`Benchmark ไม่สำเร็จ: ${e.message}`, true);
    } finally {
      state.bench.busy = false;
      $("chatBenchmark").disabled = false;
      $("chatBenchmark").textContent = "▶ Run Benchmark";
    }
  }

  // ------------------------------------------------------------------ API gateway
  const fmtAgo = (ts) => {
    if (!ts) return "—";
    const s = Math.max(0, Date.now() / 1000 - Number(ts));
    if (s < 60) return "just now";
    if (s < 3600) return `${Math.floor(s / 60)}m ago`;
    if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
    return `${Math.floor(s / 86400)}d ago`;
  };
  const fmtTime = (ts) => {
    if (!ts) return "—";
    const d = new Date(Number(ts) * 1000);
    return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  };
  const fmtDur = (n) => (n == null || isNaN(n)) ? "—" : `${Number(n).toFixed(2)} s`;

  async function copyText(text) {
    const value = String(text ?? "");
    let ok = false;
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(value);
        ok = true;
      } catch {
        ok = false;
      }
    }
    if (!ok) {
      // http://LAN-IP is not a secure context — clipboard API is unavailable
      try {
        const ta = document.createElement("textarea");
        ta.value = value;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.top = "-1000px";
        ta.style.left = "-1000px";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        ta.setSelectionRange(0, value.length);
        ok = document.execCommand("copy");
        document.body.removeChild(ta);
      } catch {
        ok = false;
      }
    }
    if (ok) toast("คัดลอกแล้ว");
    else toast("คัดลอกไม่สำเร็จ — เลือกข้อความแล้วกด Ctrl+C", true);
    return ok;
  }

  async function loadApi() {
    if (state.apiBusy) return;
    state.apiBusy = true;
    try {
      const d = await api("/api/keys");
      state.api.enabled = !!d.api_enabled;
      state.api.require_key = !!d.require_key;
      state.api.keys = d.keys || [];
      state.api.openaiBase = d.openai_base || `${location.origin}/v1`;
      $("apiEnabled").checked = state.api.enabled;
      $("apiRequireKey").checked = state.api.require_key;
      $("apiOpenaiBase").textContent = state.api.openaiBase;
      setBadge(
        $("apiOverviewStatus"),
        state.api.enabled ? (state.api.require_key ? "locked" : "open") : "off",
        state.api.enabled ? (state.api.require_key ? "up" : "warn") : "down"
      );
      $("apiOverviewKeys").textContent = fmtNum(state.api.keys.length);
      renderKeys();
      updateApiExamples();
    } catch (e) {
      toast(`API settings: ${e.message}`, true);
    } finally {
      state.apiBusy = false;
    }
  }

  function renderKeys() {
    const body = $("keysBody");
    if (!body) return;
    body.textContent = "";
    const keys = state.api.keys || [];
    $("keysCount").textContent = `${keys.length} คีย์ · ${state.api.require_key ? "ต้องใช้คีย์" : "ไม่ต้องใช้คีย์"}`;
    if (!keys.length) {
      body.innerHTML = `<tr><td colspan="6" class="muted">ยังไม่มีคีย์ — สร้างด้านบนได้เลย</td></tr>`;
      return;
    }
    const cell = (label, text, cls) => {
      const td = document.createElement("td");
      if (cls) td.className = cls;
      td.dataset.label = label;
      td.textContent = text;
      return td;
    };
    for (const k of keys) {
      const tr = document.createElement("tr");
      const name = cell("Name", k.name, "model-name");
      const prefix = document.createElement("td");
      prefix.dataset.label = "Prefix";
      const pc = document.createElement("code");
      pc.textContent = k.prefix;
      prefix.appendChild(pc);
      const scope = document.createElement("td");
      scope.dataset.label = "Scope";
      const pill = document.createElement("span");
      pill.className = `pill ${k.scope === "full" ? "loaded" : "embedding"}`;
      pill.textContent = k.scope;
      scope.appendChild(pill);
      const reqs = cell("Requests", fmtNum(k.requests));
      const last = cell("Last used", fmtAgo(k.last_used), "ctx");
      const act = document.createElement("td");
      act.className = "key-actions-cell";
      const wrap = document.createElement("div");
      wrap.className = "key-actions";
      const rename = document.createElement("button");
      rename.className = "btn ghost small";
      rename.type = "button";
      rename.textContent = "เปลี่ยนชื่อ";
      rename.title = "เปลี่ยนชื่อคีย์ (คีย์เดิมใช้งานต่อได้)";
      rename.addEventListener("click", () => renameKey(k));
      wrap.appendChild(rename);
      const copyable = k.copyable !== undefined ? !!k.copyable : !!k.token;
      if (copyable) {
        const copy = document.createElement("button");
        copy.className = "btn ghost small key-copy-btn";
        copy.type = "button";
        copy.textContent = "คัดลอก";
        copy.title = "คัดลอก API key นี้";
        copy.addEventListener("click", () => copyApiKey(k, copy));
        wrap.appendChild(copy);
      } else {
        const legacyTip = "คีย์นี้เก็บแค่ hash (คีย์เก่าหรือ import จาก Backup .json) — ต้องกด “หมุนคีย์” สร้างคีย์ใหม่ก่อนจึงจะคัดลอกได้";
        const copy = document.createElement("button");
        copy.className = "btn ghost small key-copy-btn";
        copy.type = "button";
        copy.textContent = "คัดลอก";
        copy.title = legacyTip;
        copy.addEventListener("click", () => toast(legacyTip, true));
        wrap.appendChild(copy);
        tr.title = legacyTip;
        wrap.title = legacyTip;
        const rotate = document.createElement("button");
        rotate.className = "btn ghost small key-rotate-btn";
        rotate.type = "button";
        rotate.textContent = "หมุนคีย์";
        rotate.title = "Rotate เพื่อสร้างคีย์ใหม่และเปิดให้คัดลอกได้ (คีย์เดิมเก็บแค่ hash)";
        rotate.addEventListener("click", () => rotateKey(k));
        wrap.appendChild(rotate);
      }
      const del = document.createElement("button");
      del.className = "btn danger small";
      del.type = "button";
      del.textContent = "Delete";
      del.addEventListener("click", () => deleteKey(k));
      wrap.appendChild(del);
      act.appendChild(wrap);
      tr.append(name, prefix, scope, reqs, last, act);
      body.appendChild(tr);
    }
  }

  function openKeyRevealModal(name, token, copyFailed) {
    const modal = $("keyRevealModal");
    const input = $("keyRevealValue");
    if (!modal || !input) return;
    $("keyRevealName").textContent = name ? `ชื่อคีย์: ${name}` : "";
    input.value = token || "";
    $("keyRevealHint")?.classList.toggle("hidden", !copyFailed);
    modal.classList.remove("hidden");
    setTimeout(() => {
      input.focus();
      input.select();
      try { input.setSelectionRange(0, input.value.length); } catch {}
    }, 20);
  }

  function closeKeyRevealModal() {
    $("keyRevealModal")?.classList.add("hidden");
    const input = $("keyRevealValue");
    if (input) input.value = "";
  }

  async function copyRevealedKey(btn) {
    const input = $("keyRevealValue");
    const value = input ? input.value : "";
    if (!value) return;
    const ok = await copyText(value);
    if (!ok && input) {
      input.focus();
      input.select();
      try { input.setSelectionRange(0, value.length); } catch {}
      return;
    }
    if (ok && btn) {
      btn.textContent = "คัดลอกแล้ว";
      btn.disabled = true;
      clearTimeout(btn._copyTimer);
      btn._copyTimer = setTimeout(() => {
        btn.textContent = "คัดลอก";
        btn.disabled = false;
      }, 1500);
    }
  }

  async function copyApiKey(k, btn) {
    if (!k || !k.id) return;
    try {
      const res = await api("/api/keys/reveal", {
        method: "POST",
        body: JSON.stringify({ id: k.id }),
      });
      if (!res || !res.token) throw new Error("ไม่พบคีย์นี้");
      const copied = await copyText(res.token);
      if (!copied) {
        // Async clipboard access can be blocked after the network request
        // (e.g. non-HTTPS LAN access or stricter browsers). Show the revealed
        // key so the user can select/copy it manually or press copy again.
        openKeyRevealModal(k.name, res.token, true);
        return;
      }
      if (btn) {
        btn.textContent = "คัดลอกแล้ว";
        btn.disabled = true;
        clearTimeout(btn._copyTimer);
        btn._copyTimer = setTimeout(() => {
          btn.textContent = "คัดลอก";
          btn.disabled = false;
        }, 1500);
      }
    } catch (e) {
      toast(`คัดลอกคีย์ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function createKey() {
    const name = $("keyName").value.trim() || "default";
    const scope = $("keyScope").value;
    $("keyCreate").disabled = true;
    try {
      const res = await api("/api/keys", { method: "POST", body: JSON.stringify({ name, scope }) });
      $("newKeyValue").textContent = res.token;
      $("newKeyBox").classList.remove("hidden");
      $("keyName").value = "";
      toast(`สร้างคีย์ “${name}” แล้ว`);
      await loadApi();
    } catch (e) {
      toast(`Create key failed: ${e.message}`, true);
    } finally {
      $("keyCreate").disabled = false;
    }
  }

  async function renameKey(k) {
    if (!k || !k.id) return;
    const next = prompt(`ชื่อใหม่สำหรับคีย์ “${k.name}”`, k.name);
    if (next === null) return;
    const name = next.trim();
    if (!name) { toast("ใส่ชื่อคีย์ก่อน", true); return; }
    if (name === k.name) return;
    if (name.length > 60) { toast("ชื่อคีย์ยาวไม่เกิน 60 ตัวอักษร", true); return; }
    try {
      const res = await api("/api/keys/rename", {
        method: "POST",
        body: JSON.stringify({ id: k.id, name }),
      });
      toast(`เปลี่ยนชื่อคีย์เป็น “${(res.key && res.key.name) || name}” แล้ว`);
      await loadApi();
    } catch (e) {
      toast(`เปลี่ยนชื่อคีย์ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function deleteKey(k) {
    if (!confirm(`ลบคีย์ “${k.name}” ?`)) return;
    try {
      await api("/api/keys/delete", { method: "POST", body: JSON.stringify({ id: k.id }) });
      toast(`ลบคีย์ “${k.name}” แล้ว`);
      await loadApi();
    } catch (e) {
      toast(`Delete failed: ${e.message}`, true);
    }
  }

  async function rotateKey(k) {
    if (!k || !k.id) return;
    if (!confirm(`หมุนคีย์ “${k.name}” ?\n\nคีย์เดิมจะใช้ไม่ได้ทันที และระบบจะแสดงคีย์ใหม่ให้คัดลอก`)) return;
    try {
      const res = await api("/api/keys/rotate", {
        method: "POST",
        body: JSON.stringify({ id: k.id }),
      });
      $("newKeyValue").textContent = res.token || "";
      $("newKeyBox").classList.remove("hidden");
      toast(`หมุนคีย์ “${k.name}” แล้ว — คัดลอกคีย์ใหม่ก่อนปิด`);
      await loadApi();
    } catch (e) {
      toast(`หมุนคีย์ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  let keyExportAdminPw = "";
  let keyImportEnvelope = null;

  function setKeyModalError(id, msg) {
    const el = $(id);
    if (!el) return;
    el.textContent = msg || "";
    el.classList.toggle("hidden", !msg);
  }

  function downloadJsonFile(filename, obj) {
    const blob = new Blob([JSON.stringify(obj, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename || "api-keys.json";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function openKeyExportAdmin() {
    keyExportAdminPw = "";
    if ($("keyExportAdminPw")) $("keyExportAdminPw").value = "";
    setKeyModalError("keyExportAdminError", "");
    $("keyExportAdminModal")?.classList.remove("hidden");
    setTimeout(() => $("keyExportAdminPw")?.focus(), 20);
  }

  function closeKeyExportAdmin() {
    $("keyExportAdminModal")?.classList.add("hidden");
    if ($("keyExportAdminPw")) $("keyExportAdminPw").value = "";
    setKeyModalError("keyExportAdminError", "");
  }

  function openKeyExportFile() {
    if ($("keyExportFilePw")) $("keyExportFilePw").value = "";
    if ($("keyExportFilePw2")) $("keyExportFilePw2").value = "";
    setKeyModalError("keyExportFileError", "");
    $("keyExportFileModal")?.classList.remove("hidden");
    setTimeout(() => $("keyExportFilePw")?.focus(), 20);
  }

  function closeKeyExportFile() {
    $("keyExportFileModal")?.classList.add("hidden");
    if ($("keyExportFilePw")) $("keyExportFilePw").value = "";
    if ($("keyExportFilePw2")) $("keyExportFilePw2").value = "";
    setKeyModalError("keyExportFileError", "");
  }

  async function keyExportAdminNext() {
    const pw = $("keyExportAdminPw")?.value || "";
    if (!pw) {
      setKeyModalError("keyExportAdminError", "กรุณากรอกรหัสผ่านบัญชีผู้ดูแล");
      return;
    }
    const btn = $("keyExportAdminNext");
    if (btn) btn.disabled = true;
    setKeyModalError("keyExportAdminError", "");
    try {
      // Verify against the backend before advancing to the file-password step.
      await api("/api/keys/export/verify", {
        method: "POST",
        body: JSON.stringify({ password: pw }),
      });
      keyExportAdminPw = pw;
      if ($("keyExportAdminPw")) $("keyExportAdminPw").value = "";
      $("keyExportAdminModal")?.classList.add("hidden");
      openKeyExportFile();
    } catch (e) {
      setKeyModalError(
        "keyExportAdminError",
        e.status === 403
          ? "รหัสผ่านบัญชีผู้ดูแลไม่ถูกต้อง"
          : (e.message || "ตรวจสอบรหัสผ่านไม่สำเร็จ")
      );
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function submitKeyExport() {
    const pw = $("keyExportFilePw")?.value || "";
    const pw2 = $("keyExportFilePw2")?.value || "";
    if (!pw.trim()) {
      setKeyModalError("keyExportFileError", "ต้องตั้งรหัสผ่านไฟล์ก่อน");
      return;
    }
    if (pw !== pw2) {
      setKeyModalError("keyExportFileError", "รหัสผ่านไฟล์กับรหัสยืนยันไม่ตรงกัน");
      return;
    }
    const btn = $("keyExportFileSubmit");
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/keys/export", {
        method: "POST",
        body: JSON.stringify({ password: keyExportAdminPw, file_password: pw }),
      });
      const { ok, filename, ...envelope } = res || {};
      downloadJsonFile(filename || "api-keys-export.json", envelope);
      toast("Export API keys แล้ว — เก็บไฟล์และรหัสผ่านไฟล์ไว้ให้ปลอดภัย");
      keyExportAdminPw = "";
      closeKeyExportFile();
      closeKeyExportAdmin();
    } catch (e) {
      const code = e.body && e.body.code;
      if (code === "bad_admin_password" || e.status === 403) {
        closeKeyExportFile();
        openKeyExportAdmin();
        setKeyModalError("keyExportAdminError", e.message || "รหัสผ่านบัญชีผู้ดูแลไม่ถูกต้อง");
      } else {
        setKeyModalError("keyExportFileError", e.message || "Export API keys ไม่สำเร็จ");
      }
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function openKeyImportModal(filename, envelope) {
    keyImportEnvelope = envelope;
    const label = $("keyImportFileName");
    if (label) label.textContent = filename || "api-keys.json";
    if ($("keyImportPw")) $("keyImportPw").value = "";
    setKeyModalError("keyImportError", "");
    $("keyImportModal")?.classList.remove("hidden");
    setTimeout(() => $("keyImportPw")?.focus(), 20);
  }

  function closeKeyImportModal() {
    $("keyImportModal")?.classList.add("hidden");
    if ($("keyImportPw")) $("keyImportPw").value = "";
    setKeyModalError("keyImportError", "");
    keyImportEnvelope = null;
  }

  async function handleKeyImportFile(file) {
    if (!file) return;
    let envelope;
    try {
      const text = await file.text();
      envelope = JSON.parse(text);
      if (!envelope || typeof envelope !== "object" || !envelope.ciphertext) {
        throw new Error("ไฟล์สำรอง API keys ไม่ถูกต้อง");
      }
    } catch (e) {
      toast(`ไฟล์สำรอง API keys ไม่ถูกต้อง: ${e.message}`, true);
      return;
    }
    openKeyImportModal(file.name || "api-keys.json", envelope);
  }

  async function submitKeyImport() {
    const pw = $("keyImportPw")?.value || "";
    if (!pw.trim()) {
      setKeyModalError("keyImportError", "กรุณากรอกรหัสผ่านไฟล์");
      return;
    }
    if (!keyImportEnvelope) {
      setKeyModalError("keyImportError", "ไฟล์สำรอง API keys ไม่ถูกต้อง");
      return;
    }
    const btn = $("keyImportSubmit");
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/keys/import", {
        method: "POST",
        body: JSON.stringify({ envelope: keyImportEnvelope, file_password: pw }),
      });
      closeKeyImportModal();
      await loadApi();
      const summary = `Import API keys สำเร็จ: เพิ่ม ${res.imported || 0} คีย์ · คัดลอกได้ ${res.copyable || 0} · ข้าม ${res.skipped || 0}`;
      toast(summary);
      if (Array.isArray(res.warnings) && res.warnings.length) {
        const tr = (txt) => {
          const i18n = window.LMI18N;
          const fn = i18n && typeof i18n.t === "function" ? i18n.t : null;
          return fn ? fn(String(txt)) : String(txt);
        };
        await uiConfirm({
          title: "Import API keys",
          message: summary,
          detail: res.warnings.map(tr).join("\n"),
          confirmText: "ตกลง",
          cancelText: "ปิด",
          danger: false,
        });
      }
    } catch (e) {
      setKeyModalError("keyImportError", e.message || "Import API keys ไม่สำเร็จ");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function logout() {
    if (!confirm("ออกจากระบบบนอุปกรณ์นี้?")) return;
    try {
      await fetch("/api/logout", { method: "POST", headers: { "Content-Type": "application/json" } });
    } catch {
      /* ignore */
    }
    location.replace("/login");
  }

  async function loadAuthInfo() {
    const pre = $("authInfoPre");
    if (!pre) return;
    try {
      const d = await api("/api/auth/status");
      const lines = [
        `mode        : single admin password`,
        `password    : ${d.pin ? "PIN (numeric keypad)" : "text"}`,
        `remember    : ${d.remember_days} days`,
        `fallback    : ${d.remember_hours} hours (when "remember me" is off)`,
        `cookie      : HttpOnly · SameSite=Lax · Secure=${location.protocol === "https:" ? "true" : "false"}`,
        `source      : dashboard/.env`,
      ];
      pre.textContent = lines.join("\n");
    } catch (e) {
      pre.textContent = `โหลดข้อมูลความปลอดภัยไม่สำเร็จ: ${e.message}`;
    }
  }

  async function saveApiToggle() {
    try {
      const res = await api("/api/keys/toggle", {
        method: "POST",
        body: JSON.stringify({
          api_enabled: $("apiEnabled").checked,
          require_key: $("apiRequireKey").checked,
        }),
      });
      state.api.enabled = !!res.api_enabled;
      state.api.require_key = !!res.require_key;
      toast(`API ${state.api.enabled ? "enabled" : "disabled"} · key ${state.api.require_key ? "required" : "optional"}`);
      renderKeys();
      updateApiExamples();
    } catch (e) {
      toast(`Update failed: ${e.message}`, true);
      loadApi();
    }
  }

  async function loadUsage() {
    if (state.usageBusy) return;
    state.usageBusy = true;
    try {
      const params = new URLSearchParams({
        range: state.api.range,
        key: state.api.key || "all",
      });
      const d = await api(`/api/usage?${params.toString()}`);
      renderUsage(d);
    } catch (e) {
      toast(`Usage: ${e.message}`, true);
    } finally {
      state.usageBusy = false;
    }
  }

  function renderUsageKeyFilter(d) {
    const sel = $("usageKey");
    const keys = Array.isArray(d.keys) ? d.keys : [];
    const selected = d.key || "all";
    state.api.key = selected;
    if (sel) {
      const sig = keys.map((k) => `${k.id}:${k.requests}`).join("|");
      const focused = document.activeElement === sel;
      if (sel.dataset.sig !== sig && !focused) {
        sel.textContent = "";
        const allOpt = document.createElement("option");
        allOpt.value = "all";
        allOpt.textContent = "ทุก API / key (รวม)";
        sel.appendChild(allOpt);
        const labelCount = new Map();
        for (const k of keys) {
          const base = k.label || k.key_name || "key";
          labelCount.set(base, (labelCount.get(base) || 0) + 1);
        }
        for (const k of keys) {
          const opt = document.createElement("option");
          opt.value = k.id;
          const base = k.label || k.key_name || "key";
          const suffix = labelCount.get(base) > 1 && k.key_id
            ? ` #${String(k.key_id).replace(/^key_/, "").slice(-4)}`
            : "";
          opt.textContent = `${base}${suffix} · ${fmtNum(k.requests)} req`;
          sel.appendChild(opt);
        }
        sel.dataset.sig = sig;
      }
      sel.value = selected;
      if (sel.value !== selected) sel.value = "all";
    }

    const title = $("usageChartTitle");
    if (title) {
      const hit = keys.find((k) => k.id === selected);
      const scope = selected === "all"
        ? "ทุก API / key"
        : `เฉพาะ ${hit?.label || hit?.key_name || "key ที่เลือก"}`;
      title.textContent = `Daily requests (30 days) · ${scope}`;
    }
  }

  function renderUsage(d) {
    renderUsageKeyFilter(d);
    const t = d.totals || {};
    $("usageRequests").textContent = fmtNum(t.requests);
    $("usageIn").textContent = fmtNum(t.input_tokens);
    $("usageOut").textContent = fmtNum(t.output_tokens);
    $("usageTotal").textContent = fmtNum(t.total_tokens);
    $("usageTps").textContent = t.avg_tps == null ? "—" : `${Number(t.avg_tps).toFixed(1)} tok/s`;
    $("usageTtft").textContent = t.avg_ttft == null ? "—" : `${Number(t.avg_ttft).toFixed(3)} s`;
    $("usageGenTime").textContent = fmtDur(t.generation_seconds);
    $("usageLoadTime").textContent = fmtDur(t.load_seconds);
    $("usageFailed").textContent = fmtNum(t.failed);
    const ov = $("apiOverviewUsage");
    if (ov) ov.textContent = `${fmtNum(t.requests)} req · ${fmtNum(t.total_tokens)} tok`;

    const chart = $("usageChart");
    if (chart) {
      chart.textContent = "";
      const days = d.by_day || [];
      const maxReq = Math.max(1, ...days.map((x) => Number(x.requests) || 0));
      days.forEach((day, i) => {
        const col = document.createElement("div");
        col.className = "chart-col";
        col.title = `${day.date}: ${day.requests} req · ${fmtNum(day.input_tokens)} in / ${fmtNum(day.output_tokens)} out`;
        const bar = document.createElement("div");
        bar.className = "chart-bar";
        const h = (Number(day.requests) || 0) / maxReq * 100;
        bar.style.height = `${Math.max(2, h)}%`;
        bar.style.opacity = Number(day.requests) ? "1" : ".25";
        const label = document.createElement("div");
        label.className = "chart-label";
        label.textContent = i % 5 === 0 ? day.date.slice(5) : "";
        col.append(bar, label);
        chart.appendChild(col);
      });
    }

    const mb = $("usageModels");
    if (mb) {
      mb.textContent = "";
      const models = d.by_model || [];
      if (!models.length) {
        mb.innerHTML = `<tr><td colspan="7" class="muted">ยังไม่มีข้อมูลในช่วงนี้</td></tr>`;
      }
      for (const m of models) {
        const tr = document.createElement("tr");
        const cells = [
          m.model,
          fmtNum(m.requests),
          fmtNum(m.input_tokens),
          fmtNum(m.output_tokens),
          m.avg_tps == null ? "—" : `${Number(m.avg_tps).toFixed(1)}`,
          m.avg_ttft == null ? "—" : `${Number(m.avg_ttft).toFixed(3)}`,
          fmtNum(m.failed),
        ];
        cells.forEach((v, idx) => {
          const td = document.createElement("td");
          td.textContent = v;
          if (idx === 0) td.className = "model-name";
          tr.appendChild(td);
        });
        mb.appendChild(tr);
      }
    }

    const kb = $("usageKeys");
    if (kb) {
      kb.textContent = "";
      const keys = d.by_key || [];
      if (!keys.length) {
        kb.innerHTML = `<tr><td colspan="8" class="muted">ยังไม่มีข้อมูลในช่วงนี้</td></tr>`;
      }
      for (const k of keys) {
        const tr = document.createElement("tr");
        if (k.key_id) tr.title = k.key_id;
        tr.style.cursor = "pointer";
        tr.addEventListener("click", () => {
          const next = k.id || "all";
          state.api.key = next;
          const sel = $("usageKey");
          if (sel) sel.value = next;
          loadUsage();
          $("usageChart")?.scrollIntoView({ block: "center", behavior: "smooth" });
          toast(`กรองเฉพาะ ${k.label || k.key_name || "key"} แล้ว`);
        });
        const cells = [
          k.label || k.key_name || "—",
          k.scope || "—",
          fmtNum(k.requests),
          fmtNum(k.input_tokens),
          fmtNum(k.output_tokens),
          k.avg_tps == null ? "—" : `${Number(k.avg_tps).toFixed(1)}`,
          k.avg_ttft == null ? "—" : `${Number(k.avg_ttft).toFixed(3)}`,
          fmtNum(k.failed),
        ];
        cells.forEach((v, idx) => {
          const td = document.createElement("td");
          td.textContent = v;
          if (idx === 0) td.className = "model-name";
          tr.appendChild(td);
        });
        kb.appendChild(tr);
      }
    }

    const rb = $("usageRecent");
    if (rb) {
      rb.textContent = "";
      const recent = d.recent || [];
      if (!recent.length) {
        rb.innerHTML = `<tr><td colspan="10" class="muted">ยังไม่มี request</td></tr>`;
      }
      for (const r of recent) {
        const tr = document.createElement("tr");
        const keyLabel = r.key_label || r.key_name || (
          (r.key_scope === "dashboard" || r.source === "playground")
            ? "Playground (dashboard)"
            : "Anonymous / no key"
        );
        const vals = [
          fmtTime(r.ts),
          r.source || "—",
          r.model || "—",
          keyLabel,
          fmtNum(r.input_tokens),
          fmtNum(r.output_tokens),
          r.tps == null ? "—" : Number(r.tps).toFixed(1),
          r.ttft == null ? "—" : `${Number(r.ttft).toFixed(3)}s`,
          r.load_time == null ? "—" : `${Number(r.load_time).toFixed(2)}s`,
        ];
        vals.forEach((v, idx) => {
          const td = document.createElement("td");
          td.textContent = v;
          if (idx === 0) td.className = "ctx";
          if (idx === 2) td.className = "model-name";
          tr.appendChild(td);
        });
        const st = document.createElement("td");
        const pill = document.createElement("span");
        pill.className = `pill ${r.status === "ok" ? "loaded" : "bad"}`;
        pill.textContent = r.status || "ok";
        st.appendChild(pill);
        tr.appendChild(st);
        rb.appendChild(tr);
      }
    }
  }

  function updateApiExamples() {
    const open = state.api.openaiBase || `${location.origin}/v1`;
    const auth = state.api.require_key ? '  -H "Authorization: Bearer lmsd_YOUR_KEY" \\\n' : "";
    const el = $("apiExampleOpenai");
    if (!el) return;
    el.textContent =
      `curl -N ${open}/chat/completions \\\n` +
      `  -H "Content-Type: application/json" \\\n` +
      auth +
      `  -d '{"model":"gemma-4-e4b-it","messages":[{"role":"user","content":"Hello"}],"stream":true,"stream_options":{"include_usage":true}}'`;
  }

  // ------------------------------------------------------------------ Hugging Face downloads
  const HF_RECOMMENDED = {
    model: [
      "unsloth/gemma-4-26B-A4B-it-GGUF",
      "unsloth/Qwen3.5-9B-GGUF",
      "bartowski/Llama-3.3-70B-Instruct-GGUF",
      "unsloth/DeepSeek-R1-Distill-Qwen-14B-GGUF",
      "bartowski/Mistral-Nemo-Instruct-2407-GGUF",
    ],
    checkpoint: [
      "SG161222/RealVisXL_V5.0",
      "RunDiffusion/Juggernaut-XL-v9",
      "Lykon/dreamshaper-xl-v2-turbo",
      "stabilityai/stable-diffusion-xl-base-1.0",
      "Runware/Pony_Diffusion_V6_XL",
      "Laxhar/noobai-XL-1.1",
      "OnomaAIResearch/Illustrious-xl-early-release-v0",
      "Kandoo/Juggernaut-XL-Ragnarok",
    ],
  };

  function hfKindLabel() {
    return state.hf.kind === "checkpoint" ? "โมเดลภาพ" : "LLM";
  }

  function setHfKind(kind) {
    state.hf.kind = kind === "checkpoint" ? "checkpoint" : "model";
    try { localStorage.setItem("arch-local-ai.hf.kind", state.hf.kind); } catch {}
    document.querySelectorAll("#hfKind .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.kind === state.hf.kind);
    });
    const cp = state.hf.kind === "checkpoint";
    $("hfSearchTitle").textContent = cp ? "ค้นหาโมเดลภาพจาก Hugging Face" : "ค้นหาโมเดล LLM จาก Hugging Face";
    const hfHint = $("hfSearchHint");
    if (hfHint) hfHint.textContent = "";
    $("hfQuery").placeholder = cp
      ? "ค้นหา เช่น sdxl, pony, illustrious, juggernaut…"
      : "ค้นหา เช่น gemma, qwen, llama, deepseek…";
    $("hfManualUrl").placeholder = cp
      ? "https://huggingface.co/user/repo/resolve/main/model.safetensors"
      : "https://huggingface.co/user/repo/resolve/main/model-Q4_K_M.gguf หรือ .strata";
    state.hf.results = [];
    state.hf.repo = null;
    state.hf.files = [];
    $("hfResults").innerHTML = "";
    $("hfRepoTitle").textContent = cp ? "ไฟล์โมเดลภาพ" : "ไฟล์โมเดล";
    $("hfRepoHint").textContent = "";
    $("hfFiles").innerHTML = `<p class="muted">ยังไม่ได้เลือก repo</p>`;
    $("hfRepoLink").classList.add("hidden");
    $("hfRepoPanel")?.classList.add("hidden");
    ensureHfRecommended(true);
  }

  function ensureHfRecommended(force = false) {
    const box = $("hfRecommended");
    if (!box) return;
    if (!force && box.dataset.kind === state.hf.kind && box.childElementCount) return;
    box.dataset.kind = state.hf.kind;
    box.textContent = "";
    for (const repo of HF_RECOMMENDED[state.hf.kind] || []) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip";
      chip.textContent = repo.split("/")[1].replace(/-GGUF$/i, "");
      chip.title = repo;
      chip.addEventListener("click", () => openHfRepo(repo));
      box.appendChild(chip);
    }
  }

  async function hfSearch() {
    const q = $("hfQuery").value.trim();
    if (!q) { toast("พิมพ์คำค้นก่อน", true); return; }
    const parsed = parseHfUrl(q);
    if (parsed) { handleManualHf(q); return; }
    if (state.hf.searching) return;
    state.hf.searching = true;
    $("hfSearchBtn").disabled = true;
    $("hfSearchBtn").textContent = "กำลังค้นหา…";
    $("hfResults").innerHTML = `<p class="muted">กำลังค้นหา “${esc(q)}” บน Hugging Face…</p>`;
    try {
      const res = await api(`/api/hf/search?q=${encodeURIComponent(q)}&limit=24&kind=${state.hf.kind}`);
      state.hf.results = res.items || [];
      renderHfResults();
    } catch (e) {
      $("hfResults").innerHTML = `<p class="muted">ค้นหาไม่สำเร็จ: ${esc(e.message)}</p>`;
    } finally {
      state.hf.searching = false;
      $("hfSearchBtn").disabled = false;
      $("hfSearchBtn").textContent = "ค้นหา";
    }
  }

  function renderHfResults() {
    const box = $("hfResults");
    if (!box) return;
    box.textContent = "";
    const items = state.hf.results || [];
    if (!items.length) {
      box.innerHTML = `<p class="muted">ไม่พบโมเดล GGUF ที่ตรงกับคำค้น</p>`;
      return;
    }
    for (const it of items) {
      const card = document.createElement("div");
      card.className = "hf-card";
      const id = document.createElement("div");
      id.className = "hf-id";
      id.textContent = it.id;
      const meta = document.createElement("div");
      meta.className = "hf-meta";
      meta.textContent = `⬇ ${fmtCount(it.downloads)} · ♥ ${fmtCount(it.likes)}`;
      const tags = document.createElement("div");
      tags.className = "hf-tags";
      for (const t of (it.tags || []).slice(0, 5)) {
        const tag = document.createElement("span");
        tag.className = "tag";
        tag.textContent = t;
        tags.appendChild(tag);
      }
      const actions = document.createElement("div");
      actions.className = "actions";
      const view = document.createElement("button");
      view.type = "button";
      view.className = "btn small";
      view.textContent = "ดูไฟล์ .gguf / .strata";
      view.addEventListener("click", () => openHfRepo(it.id));
      const open = document.createElement("a");
      open.className = "btn ghost small";
      open.href = it.url;
      open.target = "_blank";
      open.rel = "noopener";
      open.textContent = "HF ↗";
      actions.append(view, open);
      card.append(id, meta, tags, actions);
      box.appendChild(card);
    }
  }

  async function openHfRepo(repo) {
    if (!repo || state.hf.loadingRepo) return;
    if (state.activeTab === "downloads") setDownloadTab("hf");
    state.hf.loadingRepo = true;
    state.hf.repo = repo;
    $("hfRepoPanel")?.classList.remove("hidden");
    $("hfRepoTitle").textContent = repo;
    $("hfRepoHint").textContent = "กำลังโหลดรายการไฟล์…";
    $("hfFiles").innerHTML = `<p class="muted">กำลังโหลด…</p>`;
    $("hfRepoLink").classList.add("hidden");
    try {
      const res = await api(`/api/hf/repo?repo=${encodeURIComponent(repo)}&kind=${state.hf.kind}`);
      state.hf.files = res.files || [];
      const cp = state.hf.kind === "checkpoint";
      $("hfRepoTitle").textContent = repo;
      $("hfRepoHint").textContent = cp
        ? `${state.hf.files.length} ไฟล์ .safetensors (ใช้ได้กับ ComfyUI) · เทียบ VRAM ${res.gpu_total_gib || 12} GB`
        : `${state.hf.files.length} รายการ .gguf / .strata (รวมชุดแบ่งส่วน) · เทียบ VRAM ${res.gpu_total_gib || 12} GB`;
      const link = $("hfRepoLink");
      link.href = res.url || `https://huggingface.co/${repo}`;
      link.classList.remove("hidden");
      renderHfFiles();
      $("hfFiles").scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (e) {
      state.hf.repo = null;
      state.hf.files = [];
      $("hfRepoHint").textContent = "โหลดรายการไฟล์ไม่สำเร็จ";
      $("hfFiles").innerHTML = `<p class="muted">ยังไม่ได้เลือก repo</p>`;
      $("hfRepoPanel")?.classList.add("hidden");
      toast(`โหลดรายการไฟล์ repo ไม่สำเร็จ: ${e.message}`, true);
    } finally {
      state.hf.loadingRepo = false;
    }
  }

  function renderHfFiles() {
    const box = $("hfFiles");
    if (!box) return;
    box.textContent = "";
    const files = state.hf.files || [];
    if (!files.length) {
      box.innerHTML = `<p class="muted">ไม่พบไฟล์ .gguf / .strata ใน repo นี้</p>`;
      return;
    }
    for (const f of files) {
      const row = document.createElement("div");
      row.className = `hf-file${f.recommended ? " recommended" : ""}`;
      const left = document.createElement("div");
      const name = document.createElement("div");
      name.className = "hf-name";
      name.textContent = f.path || f.name;
      const split = !!f.split || Number(f.shard_count || 1) > 1;
      const sub = document.createElement("div");
      sub.className = "hf-sub";
      sub.textContent = [
        f.quant || "gguf",
        split ? `sharded · ${f.shard_count || (f.shard_parts || []).length} ส่วน (ขนาดรวม)` : null,
      ].filter(Boolean).join(" · ");
      left.append(name, sub);
      if (split && Array.isArray(f.shard_missing) && f.shard_missing.length) {
        const warn = document.createElement("div");
        warn.className = "hf-sub error-text";
        warn.textContent = `⚠ repo ขาดส่วน: ${f.shard_missing.map((x) => baseName(x)).join(", ")}`;
        left.appendChild(warn);
      }
      if (f.recommended) {
        const star = document.createElement("span");
        star.className = "pill good";
        star.textContent = state.hf.kind === "checkpoint" ? "★ แนะนำ (SDXL fp16)" : "★ Q4_K_M แนะนำ";
        star.style.marginTop = "5px";
        left.appendChild(star);
      }

      const right = document.createElement("div");
      right.className = "hf-right";
      const size = document.createElement("span");
      size.className = "hf-size";
      size.textContent = f.size ? `${f.gb} GB` : "—";
      const fit = document.createElement("span");
      fit.className = `pill ${f.fit_class || "warn"}`;
      fit.textContent = f.fit_label || "—";
      fit.title = "เทียบกับการ์ด RTX 3060 12 GB";
      right.append(size, fit);

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn small";
      btn.textContent = split ? `ดาวน์โหลดทั้งชุด (${f.shard_count || (f.shard_parts || []).length} ส่วน)` : "ดาวน์โหลด";
      btn.disabled = split && Array.isArray(f.shard_missing) && f.shard_missing.length > 0;
      if (btn.disabled) btn.title = "repo ขาดไฟล์บางส่วน — ไม่สามารถดาวน์โหลดครบชุดได้";
      btn.addEventListener("click", () => downloadHf(state.hf.repo, f.path));
      right.appendChild(btn);
      row.append(left, right);
      box.appendChild(row);
    }
  }

  const HF_DEST_LABELS = {
    checkpoint: "ComfyUI/models/checkpoints",
    unet: "ComfyUI/models/diffusion_models",
    text_encoder: "ComfyUI/models/text_encoders",
    vae: "ComfyUI/models/vae",
    lora: "ComfyUI/models/loras",
    model: "~/.local/share/arch-local-ai/models",
  };

  async function downloadHf(repo, file, kind) {
    if (!repo || !file) return;
    const k = kind || state.hf.kind;
    try {
      const res = await api("/api/hf/download", {
        method: "POST",
        body: JSON.stringify({ repo, file, kind: k }),
      });
      const job = res.job || {};
      const dest = HF_DEST_LABELS[k] || "~/.local/share/arch-local-ai/models";
      const partsBit = job.part_count > 1 ? ` (${job.part_count} ส่วน)` : "";
      toast(`เริ่มดาวน์โหลด ${file.split("/").pop()}${partsBit} → ${dest}`);
      if (job.job_id) {
        state.hf.hidden.delete(job.job_id);
        saveHfHidden();
      }
      await loadHfJobs();
      setTab("downloads");
    } catch (e) {
      toast(`ดาวน์โหลดไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function resumeUrlJob(j) {
    try {
      const res = await api("/api/download/url", {
        method: "POST",
        body: JSON.stringify({ url: j.url, kind: j.kind || "checkpoint" }),
      });
      if (res.job?.job_id) { state.hf.hidden.delete(res.job.job_id); saveHfHidden(); }
      await loadHfJobs();
    } catch (e) {
      toast(`ทำต่อไม่สำเร็จ: ${e.message}`, true);
    }
  }

  function parseHfUrl(text) {
    let s = String(text || "").trim();
    if (!s) return null;
    if (/^[\w.\-]+\/[\w.\-]+$/.test(s)) return { repo: s, file: null };
    if (!/^https?:\/\//i.test(s)) s = "https://" + s;
    let u;
    try { u = new URL(s); } catch { return null; }
    const host = u.hostname.toLowerCase().replace(/^www\./, "");
    if (host !== "huggingface.co" && host !== "hf.co") return null;
    const parts = u.pathname.split("/").filter(Boolean).map((p) => decodeURIComponent(p));
    if (parts.length < 2) return null;
    const repo = `${parts[0]}/${parts[1]}`;
    const marker = parts.findIndex((p) => p === "resolve" || p === "blob" || p === "tree");
    let file = null;
    if (marker >= 0 && parts.length > marker + 2) {
      file = parts.slice(marker + 2).join("/");
    }
    return { repo, file };
  }

  async function handleManualHf(text) {
    const raw = String(text || "").trim();
    if (!raw) { toast("วาง URL ก่อน", true); return; }
    const kindSel = $("hfManualKind") ? $("hfManualKind").value : "auto";
    const parsed = parseHfUrl(raw);
    if (kindSel !== "auto") {
      if (parsed && parsed.file) {
        await downloadHf(parsed.repo, parsed.file, kindSel);
        return;
      }
      if (parsed && !parsed.file) {
        await openHfRepo(parsed.repo);
        toast("URL ไม่มีชื่อไฟล์ — เลือกไฟล์จากรายการใน repo นั้น");
        return;
      }
      try {
        const res = await api("/api/download/url", {
          method: "POST",
          body: JSON.stringify({ url: raw, kind: kindSel }),
        });
        toast(`เริ่มดาวน์โหลด ${res.job?.file || ""} → ${HF_DEST_LABELS[kindSel] || ""}`);
        if (res.job?.job_id) { state.hf.hidden.delete(res.job.job_id); saveHfHidden(); }
        await loadHfJobs();
      } catch (e) {
        toast(`ดาวน์โหลดไม่สำเร็จ: ${e.message}`, true);
      }
      return;
    }
    if (!parsed) {
      const k = state.hf.kind === "checkpoint" ? "checkpoint" : "model";
      try {
        const res = await api("/api/download/url", {
          method: "POST",
          body: JSON.stringify({ url: raw, kind: k }),
        });
        toast(`เริ่มดาวน์โหลด ${res.job?.file || ""} → ${HF_DEST_LABELS[k] || ""}`);
        if (res.job?.job_id) { state.hf.hidden.delete(res.job.job_id); saveHfHidden(); }
        await loadHfJobs();
      } catch (e) {
        toast(`ดาวน์โหลดไม่สำเร็จ: ${e.message}`, true);
      }
      return;
    }
    const cp = state.hf.kind === "checkpoint";
    if (parsed.file) {
      const okExt = cp
        ? /\.(safetensors|ckpt|pt|pth)$/i.test(parsed.file)
        : /\.(gguf|strata)$/i.test(parsed.file);
      if (!okExt) {
        toast(
          `โหมด ${hfKindLabel()} ต้องการไฟล์ ${cp ? ".safetensors / .ckpt" : ".gguf / .strata"} — สลับโหมดหรือแก้ URL`,
          true
        );
        return;
      }
      await downloadHf(parsed.repo, parsed.file);
      return;
    }
    await openHfRepo(parsed.repo);
    toast("ไม่มีชื่อไฟล์ใน URL — เลือกไฟล์ .gguf / .strata จากรายการ");
  }

  let lastCompletedCheckpoints = "";
  let lastCompletedModels = null;
  let modelsRefreshRetry = null;
  function refreshModelsAfterDownload(attempt = 0) {
    refreshModels();
    if (attempt >= 5) return;
    if (modelsRefreshRetry) clearTimeout(modelsRefreshRetry);
    modelsRefreshRetry = setTimeout(() => refreshModelsAfterDownload(attempt + 1), 2000);
  }
  async function loadHfJobs() {
    try {
      const res = await api("/api/hf/jobs");
      state.hf.jobs = res.jobs || [];
      renderHfJobs();
      const done = state.hf.jobs
        .filter((j) => ["checkpoint", "unet", "text_encoder", "vae", "lora"].includes(j.kind) && j.status === "completed")
        .map((j) => j.job_id)
        .sort()
        .join(",");
      if (done !== lastCompletedCheckpoints) {
        lastCompletedCheckpoints = done;
        if (state.activeTab === "images") loadImageModels();
      }
      // A finished GGUF download triggers an async resync on the server;
      // retry the Models list briefly so the new model shows up without a reload.
      const doneModels = state.hf.jobs
        .filter((j) => (j.kind || "model") === "model" && j.status === "completed")
        .map((j) => j.job_id || j.path || j.file)
        .sort()
        .join(",");
      if (lastCompletedModels === null) {
        lastCompletedModels = doneModels;
      } else if (doneModels !== lastCompletedModels) {
        lastCompletedModels = doneModels;
        refreshModelsAfterDownload();
      }
    } catch {
      /* ignore */
    }
  }

  const HF_STATUS = {
    queued: ["รอคิว", "warn"],
    downloading: ["กำลังดาวน์โหลด", "up"],
    paused: ["หยุดชั่วคราว", "warn"],
    completed: ["เสร็จสิ้น", "good"],
    failed: ["ล้มเหลว", "bad"],
    canceled: ["ยกเลิก", "bad"],
  };

  function renderHfJobs() {
    const box = $("hfJobs");
    if (!box) return;
    const jobs = (state.hf.jobs || []).filter((j) => !state.hf.hidden.has(j.job_id));
    $("hfJobsCount").textContent = jobs.length ? `${jobs.length} งาน` : "";
    box.textContent = "";
    if (!jobs.length) {
      box.innerHTML = `<p class="muted">ยังไม่มีงานดาวน์โหลด</p>`;
      return;
    }
    for (const j of jobs) {
      const status = j.status || "queued";
      const [label, cls] = HF_STATUS[status] || [status, ""];
      const item = document.createElement("div");
      item.className = "download-item";

      const head = document.createElement("div");
      head.className = "download-head";
      const name = document.createElement("span");
      name.className = "mono";
      name.textContent = (j.file || "").split("/").pop() || j.file || "file";
      name.title = `${j.repo}/${j.file}`;
      const pill = document.createElement("span");
      pill.className = `pill ${cls}`;
      pill.textContent = label;
      const kindPill = document.createElement("span");
      kindPill.className = `pill ${j.kind === "model" ? "loaded" : "embedding"}`;
      const partCount = Number(j.part_count || (Array.isArray(j.parts) ? j.parts.length : 1)) || 1;
      kindPill.textContent = ({ checkpoint: "ภาพ", unet: "UNET", text_encoder: "TextEnc", vae: "VAE", lora: "LoRA" }[j.kind] || "LLM")
        + (partCount > 1 ? ` · ${partCount} ส่วน` : "");
      head.append(name, kindPill, pill);

      const meta = document.createElement("div");
      meta.className = "download-meta";
      const total = Number(j.total_bytes || 0);
      const done = Number(j.downloaded_bytes || 0);
      const pct = total ? clamp((done / total) * 100, 0, 100) : 0;
      const speed = Number(j.speed_bps || 0);
      const partDone = Number(j.completed_parts || 0);
      const partInfo = partCount > 1
        ? `ส่วน ${partDone}/${partCount}${status === "downloading" && j.current_part ? ` · กำลังโหลดส่วน ${j.current_part}` : ""}`
        : null;
      meta.textContent = [
        j.repo,
        partInfo,
        `${fmtBytes(done)}${total ? ` / ${fmtBytes(total)}` : ""}`,
        speed > 0 ? `${(speed / (1024 * 1024)).toFixed(2)} MB/s` : null,
        status === "downloading" && j.eta != null ? `ETA ${fmtEta(j.eta)}` : null,
        status === "failed" && j.error ? `⚠ ${j.error}` : null,
      ].filter(Boolean).join(" · ");

      const bar = document.createElement("div");
      bar.className = "bar";
      const fill = document.createElement("i");
      fill.style.width = `${status === "completed" ? 100 : pct}%`;
      bar.appendChild(fill);

      const actions = document.createElement("div");
      actions.className = "quick";
      if (status === "queued" || status === "downloading") {
        const stop = document.createElement("button");
        stop.type = "button";
        stop.className = "btn danger-ghost small";
        stop.textContent = "หยุด";
        stop.addEventListener("click", () => cancelHf(j.job_id));
        actions.appendChild(stop);
      } else if (status === "paused") {
        const resume = document.createElement("button");
        resume.type = "button";
        resume.className = "btn small";
        resume.textContent = "ทำต่อ";
        resume.addEventListener("click", () => { if (j.url) resumeUrlJob(j); else downloadHf(j.repo, j.file, j.kind); });
        const hide = document.createElement("button");
        hide.type = "button";
        hide.className = "btn ghost small";
        hide.textContent = "ซ่อน";
        hide.addEventListener("click", () => hideHfJob(j.job_id));
        actions.append(resume, hide);
      } else if (status === "failed" || status === "canceled") {
        const retry = document.createElement("button");
        retry.type = "button";
        retry.className = "btn small";
        retry.textContent = "ลองใหม่";
        retry.addEventListener("click", () => { if (j.url) resumeUrlJob(j); else downloadHf(j.repo, j.file, j.kind); });
        const hide = document.createElement("button");
        hide.type = "button";
        hide.className = "btn ghost small";
        hide.textContent = "ซ่อน";
        hide.addEventListener("click", () => hideHfJob(j.job_id));
        actions.append(retry, hide);
      } else {
        if (["checkpoint", "unet", "text_encoder", "vae", "lora"].includes(j.kind) && status === "completed") {
          const go = document.createElement("button");
          go.type = "button";
          go.className = "btn small";
          go.textContent = "ไปที่รูปภาพ";
          go.addEventListener("click", () => setTab("images"));
          actions.appendChild(go);
        }
        const hide = document.createElement("button");
        hide.type = "button";
        hide.className = "btn ghost small";
        hide.textContent = "ซ่อน";
        hide.addEventListener("click", () => hideHfJob(j.job_id));
        actions.appendChild(hide);
      }

      item.append(head, meta, bar, actions);
      box.appendChild(item);
    }
  }

  function saveHfHidden() {
    try { localStorage.setItem("arch-local-ai.hf.hidden", JSON.stringify([...state.hf.hidden])); } catch {}
  }

  function hideHfJob(id) {
    state.hf.hidden.add(id);
    saveHfHidden();
    renderHfJobs();
  }

  async function cancelHf(jobId) {
    try {
      await api("/api/hf/cancel", { method: "POST", body: JSON.stringify({ job_id: jobId }) });
      toast("หยุดดาวน์โหลดแล้ว — กดทำต่อเพื่อ resume");
      await loadHfJobs();
    } catch (e) {
      toast(`หยุดไม่สำเร็จ: ${e.message}`, true);
    }
  }

  function clearHfFinished() {
    for (const j of state.hf.jobs || []) {
      if (["completed", "failed", "canceled"].includes(j.status)) state.hf.hidden.add(j.job_id);
    }
    saveHfHidden();
    renderHfJobs();
    toast("ล้างงานที่จบแล้ว");
  }

  // ------------------------------------------------------------------ images
  async function loadImageModels() {
    try {
      const res = await api("/api/images/models");
      state.images.models = res.models || [];
      state.images.dir = res.checkpoints_dir || "";
      populateImageLibModels();
      setBadge(
        $("imgStatus"),
        res.ok ? `ComfyUI: online · ${state.images.models.length} model(s)` : `ComfyUI: offline`,
        res.ok ? "up" : "down"
      );
      try {
        const cres = await api("/api/images/components");
        state.images.components = cres.components || {};
        state.images.dirs = cres.dirs || {};
      } catch {
        state.images.components = {};
      }
      renderImageModels();
      renderImageModelManager();
      renderComponentSelects();
      renderComponentManager();
      applyArch($("imgArch") ? $("imgArch").value : "sdxl", false);
    } catch (e) {
      setBadge($("imgStatus"), `ComfyUI: ${e.message}`, "down");
    }
  }

  function renderImageModelManager() {
    const box = $("imgModelsList");
    if (!box) return;
    const models = state.images.models || [];
    const count = $("imgModelsCount");
    if (count) count.textContent = models.length ? `${models.length} โมเดล` : "";
    const dir = $("imgModelsDir");
    if (dir) dir.textContent = state.images.dir || "ComfyUI/models/checkpoints";
    box.textContent = "";
    if (!models.length) {
      box.innerHTML = `<p class="muted">ยังไม่มีโมเดลภาพ — กด “ดาวน์โหลดโมเดลภาพ” เพื่อเพิ่ม</p>`;
      return;
    }
    for (const m of models) {
      const row = document.createElement("div");
      row.className = "hf-file";
      const left = document.createElement("div");
      const name = document.createElement("div");
      name.className = "hf-name";
      name.textContent = m.name || m.id;
      const sub = document.createElement("div");
      sub.className = "hf-sub";
      sub.textContent = `${fmtBytes(m.size)} · พร้อมใช้กับ CheckpointLoaderSimple`;
      left.append(name, sub);
      const right = document.createElement("div");
      right.className = "hf-right";
      const pill = document.createElement("span");
      pill.className = "pill good";
      pill.textContent = "พร้อมใช้";
      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn danger-ghost small";
      del.textContent = "ลบ";
      del.addEventListener("click", () => deleteImageModel(m.name || m.id));
      right.append(pill, del);
      row.append(left, right);
      box.appendChild(row);
    }
  }

  async function deleteImageModel(name) {
    if (!name) return;
    if (!confirm(`ลบโมเดลภาพ “${name}” ออกจากดิสก์ถาวร?\n\nไม่สามารถกู้คืนได้`)) return;
    try {
      const res = await api("/api/images/delete", {
        method: "POST",
        body: JSON.stringify({ name }),
      });
      toast(`ลบ ${name} แล้ว · คืนพื้นที่ ${res.freed_gb ?? "?"} GB`);
      await loadImageModels();
      loadComfySettings();
    } catch (e) {
      toast(`ลบโมเดลภาพไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function deleteGalleryImage(name) {
    if (!name) return;
    const ok = await uiConfirm({
      title: "ลบรูปภาพ",
      message: `ลบรูป “${name}” ออกจากแกลเลอรีและดิสก์ถาวร?`,
      detail: "ไม่สามารถกู้คืนได้",
      confirmText: "ลบรูป",
      danger: true,
    });
    if (!ok) return;
    try {
      const res = await api("/api/images/delete-file", {
        method: "POST",
        body: JSON.stringify({ name }),
      });
      toast(`ลบรูปแล้ว · คืนพื้นที่ ${fmtBytes(res.freed_bytes || 0)}`);
      await Promise.all([loadImages(), loadImageLibrary(true), loadImageLibraryStats()]);
    } catch (e) {
      toast(`ลบรูปไม่สำเร็จ: ${e.message}`, true);
    }
  }

  // ------------------------------------------------------------------ image library
  let imgLibSearchTimer = null;
  let imgLibObserver = null;

  async function loadImageLibraryStats() {
    const badge = $("imgLibStatsBadge");
    const meta = $("imgLibMeta");
    try {
      const s = await api("/api/images/library/stats");
      state.images.library.stats = s;
      const files = Number(s.files) || 0;
      setBadge(badge, `${files} ไฟล์`, "up");
      if (meta) {
        meta.textContent = `คลังรูปในเครื่อง · ${Number(s.entries) || 0} ชุด · ${fmtBytes(Number(s.total_bytes) || 0)}${s.dir ? ` · ${s.dir}` : ""}`;
      }
    } catch (e) {
      setBadge(badge, "โหลดไม่ได้", "down");
      if (meta) meta.textContent = `โหลดสถิติคลังรูปไม่สำเร็จ: ${e.message}`;
    }
  }

  function populateImageLibModels() {
    const sel = $("imgLibModel");
    if (!sel) return;
    const prev = sel.value;
    sel.textContent = "";
    const all = document.createElement("option");
    all.value = "";
    all.textContent = "ทุกโมเดล";
    sel.appendChild(all);
    for (const m of state.images.models || []) {
      const name = m.id || m.name || "";
      if (!name) continue;
      const o = document.createElement("option");
      o.value = name;
      o.textContent = m.name || name;
      sel.appendChild(o);
    }
    if (prev && [...sel.options].some((o) => o.value === prev)) sel.value = prev;
  }

  async function loadImageLibrary(reset = false) {
    const lib = state.images.library;
    const box = $("imgLibraryGrid");
    if (!box) return;
    if (reset) {
      if (lib.loading) {
        lib.pendingReset = true;
        return;
      }
      lib.offset = 0;
      lib.items = [];
      lib.hasMore = false;
      box.innerHTML = `<p class="muted">กำลังโหลด…</p>`;
    } else if (lib.loading) {
      return;
    }
    lib.loading = true;
    lib.q = ($("imgLibSearch")?.value || "").trim();
    lib.model = $("imgLibModel")?.value || "";
    lib.limit = Number($("imgLibLimit")?.value) || 24;
    const params = new URLSearchParams({
      limit: String(lib.limit),
      offset: String(reset ? 0 : lib.items.length),
    });
    if (lib.q) params.set("q", lib.q);
    if (lib.model) params.set("model", lib.model);
    updateImageLibraryFooter();
    try {
      const res = await api(`/api/images/library?${params.toString()}`);
      const items = Array.isArray(res.items) ? res.items : [];
      lib.total = Number(res.total) || 0;
      lib.items = reset ? items : lib.items.concat(items);
      lib.offset = lib.items.length;
      lib.hasMore = lib.items.length < lib.total && items.length > 0;
      renderImageLibrary();
    } catch (e) {
      if (reset) box.innerHTML = `<p class="muted">โหลดคลังรูปไม่สำเร็จ: ${esc(e.message)}</p>`;
      else toast(`โหลดคลังรูปเพิ่มไม่สำเร็จ: ${e.message}`, true);
    } finally {
      lib.loading = false;
      updateImageLibraryFooter();
      if (lib.pendingReset) {
        lib.pendingReset = false;
        loadImageLibrary(true);
      }
    }
  }

  function updateImageLibraryFooter() {
    const lib = state.images.library;
    const more = $("imgLibLoadMore");
    const loaded = $("imgLibLoaded");
    const sentinel = $("imgLibSentinel");
    const loadedFiles = (lib.items || []).reduce((n, it) => n + (it.files?.length || 0), 0);
    if (loaded) {
      loaded.textContent = lib.loading
        ? "กำลังโหลด…"
        : `${loadedFiles} รูป · ${(lib.items || []).length}/${lib.total || 0} ชุด`;
    }
    if (more) {
      more.disabled = lib.loading || !lib.hasMore;
      more.classList.toggle("hidden", !lib.hasMore);
    }
    if (sentinel) sentinel.classList.toggle("hidden", !lib.hasMore);
  }

  function renderImageLibrary() {
    const box = $("imgLibraryGrid");
    if (!box) return;
    const lib = state.images.library;
    const items = lib.items || [];
    updateImageLibraryFooter();
    if (!items.length) {
      box.innerHTML = lib.q || lib.model
        ? `<p class="muted">ไม่พบรูปที่ตรงกับตัวกรอง</p>`
        : `<p class="muted">ยังไม่มีรูปในคลัง — รูปที่สร้างจะแสดงที่นี่</p>`;
      return;
    }
    const frag = document.createDocumentFragment();
    for (const item of items) {
      for (const f of item.files || []) {
        const fig = document.createElement("figure");
        fig.className = "gallery-item library-item";
        const img = document.createElement("img");
        img.loading = "lazy";
        img.decoding = "async";
        img.src = f.url;
        img.alt = item.prompt || "generated image";
        img.addEventListener("click", () => window.open(f.url, "_blank", "noopener"));
        const cap = document.createElement("figcaption");
        const model = String(item.unet || item.model || "").replace(/\.(safetensors|ckpt|gguf)$/i, "") || "ไม่ทราบโมเดล";
        const badgeLine = document.createElement("span");
        badgeLine.className = "lib-badges";
        const arch = document.createElement("span");
        arch.className = "badge";
        arch.textContent = item.arch === "flux3" ? "FLUX.3" : "SDXL";
        badgeLine.appendChild(arch);
        if (item.lora) {
          const lora = document.createElement("span");
          lora.className = "badge";
          lora.textContent = `LoRA · ${String(item.lora).replace(/\.(safetensors|ckpt)$/i, "")}`;
          badgeLine.appendChild(lora);
        }
        if (item.source_image) {
          const edit = document.createElement("span");
          edit.className = "badge";
          edit.textContent = "img2img";
          badgeLine.appendChild(edit);
        }
        const meta = document.createElement("div");
        meta.className = "lib-meta-line";
        meta.textContent = `${model} · ${item.width || "?"}×${item.height || "?"} · ${item.steps ?? "?"} steps · seed ${item.seed ?? "?"}`;
        const prompt = document.createElement("div");
        prompt.className = "lib-prompt";
        prompt.textContent = item.prompt || "";
        prompt.title = item.prompt || "";
        const time = document.createElement("div");
        time.className = "lib-time muted";
        time.textContent = item.created ? fmtAgo(item.created) : "";
        const actions = document.createElement("div");
        actions.className = "lib-actions";
        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.className = "btn ghost small";
        copyBtn.textContent = "คัดลอก prompt";
        copyBtn.addEventListener("click", () => copyText(item.prompt || ""));
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn danger-ghost small";
        delBtn.textContent = "ลบรูป";
        delBtn.addEventListener("click", () => deleteGalleryImage(f.name));
        actions.append(copyBtn, delBtn);
        cap.append(badgeLine, meta, prompt, time, actions);
        fig.append(img, cap);
        frag.appendChild(fig);
      }
    }
    box.textContent = "";
    box.append(frag);
  }

  function observeLibSentinel() {
    const sentinel = $("imgLibSentinel");
    if (!sentinel || !("IntersectionObserver" in window)) return;
    if (imgLibObserver) imgLibObserver.disconnect();
    imgLibObserver = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      const lib = state.images.library;
      if (lib.hasMore && !lib.loading) loadImageLibrary(false);
    }, { rootMargin: "300px 0px" });
    imgLibObserver.observe(sentinel);
  }

  function openImageDownloads() {
    setHfKind("checkpoint");
    setDownloadTab("hf");
    setTab("downloads");
    toast("เลือก repo โมเดลภาพด้านล่าง แล้วกดดาวน์โหลด — ไฟล์จะลง ComfyUI ทันที");
  }

  function renderImageModels() {
    const sel = $("imgModel");
    const prev = sel.value;
    sel.textContent = "";
    if (!state.images.models.length) {
      const o = document.createElement("option");
      o.value = "";
      o.textContent = "— ยังไม่มีโมเดลภาพ —";
      sel.append(o);
      return;
    }
    for (const m of state.images.models) {
      const o = document.createElement("option");
      o.value = m.id;
      o.textContent = `${m.name} · ${fmtBytes(m.size)}`;
      sel.append(o);
    }
    if (prev && state.images.models.some((m) => m.id === prev)) sel.value = prev;
  }

  function applyArch(arch, setDefaults = true) {
    const flux = arch === "flux3";
    const ff = $("imgFluxFields");
    if (ff) ff.classList.toggle("hidden", !flux);
    const mf = $("imgModelField");
    if (mf) mf.classList.toggle("hidden", flux);
    if (setDefaults) {
      if (flux) {
        $("imgSteps").value = 8;
        $("imgCfg").value = 1;
        $("imgSampler").value = "er_sde";
        $("imgScheduler").value = "simple";
      } else {
        $("imgSteps").value = 28;
        $("imgCfg").value = 6;
        $("imgSampler").value = "dpmpp_2m";
        $("imgScheduler").value = "karras";
      }
    }
  }

  function fillComponentSelect(id, items, preferredName) {
    const sel = $(id);
    if (!sel) return;
    const prev = sel.value;
    sel.textContent = "";
    for (const m of items || []) {
      const o = document.createElement("option");
      o.value = m.name || m.id;
      o.textContent = `${m.name || m.id} · ${fmtBytes(m.size)}`;
      sel.append(o);
    }
    const names = [...sel.options].map((o) => o.value);
    if (prev && names.includes(prev)) sel.value = prev;
    else if (preferredName && names.includes(preferredName)) sel.value = preferredName;
  }

  function renderComponentSelects() {
    const c = state.images.components || {};
    fillComponentSelect(
      "imgUnet",
      c.unet,
      (c.unet || []).find((m) => /\.gguf$/i.test(m.name))?.name
    );
    fillComponentSelect(
      "imgTextEncoder",
      c.text_encoder,
      (c.text_encoder || []).find((m) => /\.safetensors$/i.test(m.name))?.name
    );
    fillComponentSelect(
      "imgVae",
      c.vae,
      (c.vae || []).find((m) => /^(ae\.|flux2-vae|flux-vae)/i.test(m.name))?.name
    );
    const loraSel = $("imgLora");
    if (loraSel) {
      const prev = loraSel.value;
      loraSel.textContent = "";
      const none = document.createElement("option");
      none.value = "";
      none.textContent = "— ไม่ใช้ LoRA —";
      loraSel.append(none);
      for (const m of c.lora || []) {
        const o = document.createElement("option");
        o.value = m.name || m.id;
        o.textContent = `${m.name || m.id} · ${fmtBytes(m.size)}`;
        loraSel.append(o);
      }
      if (prev && [...loraSel.options].some((o) => o.value === prev)) loraSel.value = prev;
      const sf = $("imgLoraStrengthField");
      if (sf) sf.classList.toggle("hidden", !loraSel.value);
    }
  }

  const COMP_KIND_LABELS = {
    unet: "UNET (FLUX.3)",
    text_encoder: "Text Encoder",
    vae: "VAE",
    lora: "LoRA",
  };

  function renderComponentManager() {
    const box = $("imgComponentsList");
    if (!box) return;
    const c = state.images.components || {};
    const dirs = state.images.dirs || {};
    box.textContent = "";
    let any = false;
    for (const kind of ["unet", "text_encoder", "vae", "lora"]) {
      const items = c[kind] || [];
      if (!items.length) continue;
      any = true;
      const title = document.createElement("div");
      title.className = "comp-group-title";
      title.textContent = `${COMP_KIND_LABELS[kind]} · ${dirs[kind] || ""}`;
      box.append(title);
      for (const m of items) {
        const row = document.createElement("div");
        row.className = "hf-file";
        const left = document.createElement("div");
        const name = document.createElement("div");
        name.className = "hf-name";
        name.textContent = m.name || m.id;
        const sub = document.createElement("div");
        sub.className = "hf-sub";
        sub.textContent = fmtBytes(m.size);
        left.append(name, sub);
        const right = document.createElement("div");
        right.className = "hf-right";
        const del = document.createElement("button");
        del.type = "button";
        del.className = "btn danger-ghost small";
        del.textContent = "ลบ";
        del.addEventListener("click", () => deleteComponent(kind, m.name || m.id));
        right.append(del);
        row.append(left, right);
        box.append(row);
      }
    }
    if (!any) box.innerHTML = `<p class="muted">ยังไม่มี UNET / Text Encoder / VAE / LoRA — อัปโหลดไฟล์หรือดาวน์โหลดด้วย URL ได้เลย</p>`;
  }

  async function deleteComponent(kind, name) {
    if (!name) return;
    if (!confirm(`ลบไฟล์ ${COMP_KIND_LABELS[kind] || kind} “${name}” ออกจากดิสก์ถาวร?\n\nไม่สามารถกู้คืนได้`)) return;
    try {
      const res = await api("/api/images/components/delete", {
        method: "POST",
        body: JSON.stringify({ kind, name }),
      });
      toast(`ลบ ${name} แล้ว · คืนพื้นที่ ${res.freed_gb ?? "?"} GB`);
      await loadImageModels();
    } catch (e) {
      toast(`ลบไฟล์ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  function uploadModelFile() {
    const input = $("imgUploadFile");
    const file = input && input.files ? input.files[0] : null;
    if (!file) { toast("เลือกไฟล์ก่อน", true); return; }
    const kind = $("imgUploadKind").value;
    const prog = $("imgUploadProg");
    const status = $("imgUploadStatus");
    const btn = $("imgUploadBtn");
    const url = `/api/images/upload?kind=${encodeURIComponent(kind)}&name=${encodeURIComponent(file.name)}`;
    const xhr = new XMLHttpRequest();
    prog.classList.remove("hidden");
    prog.value = 0;
    btn.disabled = true;
    status.textContent = `กำลังอัปโหลด ${file.name} (${fmtBytes(file.size)})…`;
    xhr.upload.addEventListener("progress", (e) => {
      if (e.lengthComputable) prog.value = Math.min(100, Math.round((e.loaded / e.total) * 100));
    });
    xhr.addEventListener("load", async () => {
      btn.disabled = false;
      let data = {};
      try { data = JSON.parse(xhr.responseText || "{}"); } catch {}
      if (xhr.status >= 200 && xhr.status < 300 && data.ok) {
        prog.value = 100;
        status.textContent = `เสร็จ: ${data.name} พร้อมใช้ทันที`;
        toast(`อัปโหลด ${data.name} แล้ว — พร้อมใช้เลย ไม่ต้องรีสตาร์ท`);
        input.value = "";
        await loadImageModels();
      } else {
        status.textContent = data.error || `อัปโหลดไม่สำเร็จ (HTTP ${xhr.status})`;
        toast(`อัปโหลดไม่สำเร็จ: ${status.textContent}`, true);
      }
    });
    xhr.addEventListener("error", () => {
      btn.disabled = false;
      status.textContent = "อัปโหลดไม่สำเร็จ — การเชื่อมต่อขัดข้อง";
      toast("อัปโหลดไม่สำเร็จ", true);
    });
    xhr.open("POST", url);
    xhr.send(file);
  }

  function clearSourceImage() {
    state.images.source = "";
    state.images.sourceUploading = false;
    const f = $("imgSourceFile");
    if (f) f.value = "";
    const w = $("imgSourcePreviewWrap");
    if (w) w.classList.add("hidden");
    const p = $("imgSourcePreview");
    if (p) p.removeAttribute("src");
    const n = $("imgSourceName");
    if (n) n.textContent = "";
  }

  function uploadInputImage(file) {
    if (!file) return;
    const nameEl = $("imgSourceName");
    const wrap = $("imgSourcePreviewWrap");
    const prev = $("imgSourcePreview");
    prev.src = URL.createObjectURL(file);
    wrap.classList.remove("hidden");
    nameEl.textContent = `กำลังอัปโหลด ${file.name}…`;
    state.images.sourceUploading = true;
    const xhr = new XMLHttpRequest();
    xhr.addEventListener("load", () => {
      state.images.sourceUploading = false;
      let data = {};
      try { data = JSON.parse(xhr.responseText || "{}"); } catch {}
      if (xhr.status >= 200 && xhr.status < 300 && data.ok) {
        state.images.source = data.name;
        nameEl.textContent = `แนบรูปแล้ว: ${file.name} — ใส่ prompt แล้วกดสร้างรูปได้เลย`;
      } else {
        state.images.source = "";
        nameEl.textContent = data.error || `อัปโหลดไม่สำเร็จ (HTTP ${xhr.status})`;
        toast(`แนบรูปไม่สำเร็จ: ${nameEl.textContent}`, true);
      }
    });
    xhr.addEventListener("error", () => {
      state.images.sourceUploading = false;
      state.images.source = "";
      nameEl.textContent = "อัปโหลดไม่สำเร็จ — เครือข่ายขัดข้อง";
    });
    xhr.open("POST", `/api/images/input?name=${encodeURIComponent(file.name)}`);
    xhr.send(file);
  }

  function applySizePreset() {
    const v = $("imgSizePreset").value;
    if (v === "custom") return;
    const [w, h] = v.split("x").map(Number);
    if (w && h) {
      $("imgWidth").value = w;
      $("imgHeight").value = h;
    }
  }

  async function generateImage() {
    if (state.images.busy) return;
    if (state.images.sourceUploading) {
      toast("รออัปโหลดรูปต้นฉบับให้เสร็จก่อน แล้วค่อยกดสร้างรูป", true);
      return;
    }
    const prompt = $("imgPrompt").value.trim();
    if (!prompt) { toast("ใส่ prompt ก่อน", true); return; }
    const arch = $("imgArch") ? $("imgArch").value : "sdxl";
    const flux = arch === "flux3";
    const body = {
      arch,
      model: $("imgModel").value,
      prompt,
      negative_prompt: $("imgNegative").value.trim(),
      width: Number($("imgWidth").value) || 1024,
      height: Number($("imgHeight").value) || 1024,
      steps: Number($("imgSteps").value) || (flux ? 8 : 28),
      cfg: Number($("imgCfg").value) || (flux ? 1 : 6),
      n: Number($("imgN").value) || 1,
      sampler: $("imgSampler").value,
      scheduler: $("imgScheduler").value,
    };
    if (flux) {
      body.unet = $("imgUnet").value;
      body.text_encoder = $("imgTextEncoder").value;
      body.vae = $("imgVae").value;
    }
    if ($("imgLora") && $("imgLora").value) {
      body.lora = $("imgLora").value;
      body.lora_strength = Number($("imgLoraStrength").value) || 1;
    }
    if (state.images.source) {
      body.source_image = state.images.source;
      body.denoise = Number($("imgDenoise").value) || 0.55;
    }
    const seedVal = $("imgSeed").value.trim();
    if (seedVal !== "") body.seed = Number(seedVal);

    state.images.busy = true;
    $("imgGenerate").disabled = true;
    $("imgGenerate").textContent = "กำลังสร้าง…";
    $("imgResult").classList.add("hidden");
    setBadge($("imgStatus"), "ComfyUI: กำลังสร้างรูป…", "warn");
    const showResult = (lines) => {
      const out = $("imgResult");
      if (!out) return;
      out.textContent = lines.join("\n");
      out.classList.remove("hidden");
    };
    const postGenerate = (payload) => api("/api/images/generate", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    try {
      let res;
      try {
        res = await postGenerate(body);
      } catch (e) {
        if (e.status === 409 && e.body?.can_swap) {
          const b = e.body || {};
          const detailParts = [b.hint, b.error].filter(Boolean);
          if (b.estimate?.peak_gb != null) detailParts.push(`ต้องใช้ VRAM เพิ่มประมาณ ${b.estimate.peak_gb} GB`);
          else if (b.estimate?.peak_bytes != null) detailParts.push(`ต้องใช้ประมาณ ${fmtBytes(Number(b.estimate.peak_bytes) || 0)}`);
          const ok = await uiConfirm({
            title: "ต้องสลับโมเดลก่อนสร้างรูป",
            message: "RAM/VRAM ไม่พอสำหรับโมเดลภาพพร้อมโมเดลที่โหลดอยู่",
            detail: detailParts.join("\n"),
            confirmText: "สลับและสร้างรูป",
          });
          if (!ok) {
            toast("ยกเลิกแล้ว");
            return;
          }
          res = await postGenerate({ ...body, auto_unload: true });
        } else if (e.status === 507) {
          throw new Error(`RAM/VRAM ไม่พอ: ${e.message}`);
        } else {
          throw e;
        }
      }
      toast(`สร้างรูปเสร็จ ${res.files?.length || 0} รูป`);
      const lines = [
        `โมเดล: ${res.model || body.model || "flux3"}`,
        `Seed: ${res.seed ?? body.seed ?? "random"}`,
        `Steps: ${res.steps ?? body.steps}`,
        `ไฟล์: ${(res.files || []).length} รูป`,
      ];
      showResult(lines);
      await loadImages();
      await Promise.all([loadImageLibrary(true), loadImageLibraryStats()]);
    } catch (e) {
      toast(`สร้างรูปไม่สำเร็จ: ${e.message}`, true);
      showResult([`ไม่สำเร็จ: ${e.message}`]);
    } finally {
      state.images.busy = false;
      $("imgGenerate").disabled = false;
      $("imgGenerate").textContent = "สร้างรูปภาพ";
      loadImageModels();
    }
  }

  async function loadImages() {
    try {
      const res = await api("/api/images");
      state.images.items = res.items || [];
      renderGallery();
    } catch (e) {
      $("imgGallery").innerHTML = `<p class="muted">โหลดรูปไม่สำเร็จ: ${esc(e.message)}</p>`;
    }
  }

  function renderGallery() {
    const box = $("imgGallery");
    const items = state.images.items || [];
    const count = items.reduce((n, it) => n + (it.files?.length || 0), 0);
    $("imgCount").textContent = count ? `${count} รูป` : "";
    if (!count) {
      box.innerHTML = `<p class="muted">ยังไม่มีรูป — สร้างรูปแรกได้เลย</p>`;
      return;
    }
    const frag = document.createDocumentFragment();
    for (const item of items) {
      for (const f of item.files || []) {
        const fig = document.createElement("figure");
        fig.className = "gallery-item";
        const img = document.createElement("img");
        img.loading = "lazy";
        img.src = f.url;
        img.alt = item.prompt || "generated image";
        img.addEventListener("click", () => window.open(f.url, "_blank", "noopener"));
        const cap = document.createElement("figcaption");
        const model = (item.model || "").replace(/\.(safetensors|ckpt|gguf)$/i, "");
        const archTag = item.arch === "flux3" ? "FLUX.3 · " : "";
        const loraTag = item.lora ? " + LoRA" : "";
        const editTag = item.source_image ? " · แก้จากรูปต้นฉบับ" : "";
        cap.innerHTML = `<b>${esc(archTag + model + loraTag + editTag)}</b><br>${item.width}×${item.height} · ${item.steps} steps · seed ${item.seed}`;
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn danger-ghost small gallery-del";
        delBtn.textContent = "ลบรูป";
        delBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          deleteGalleryImage(f.name);
        });
        fig.append(img, cap, delBtn);
        frag.append(fig);
      }
    }
    box.textContent = "";
    box.append(frag);
  }

  async function interruptImages() {
    try {
      await api("/api/images/interrupt", { method: "POST", body: "{}" });
      toast("ส่งคำสั่งหยุดไปที่ ComfyUI แล้ว");
    } catch (e) {
      toast(`หยุดไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function freeImageVram() {
    try {
      const res = await api("/api/images/free", { method: "POST", body: "{}" });
      const g = (res.gpu || [])[0];
      toast(g ? `คืน VRAM แล้ว · ใช้ ${Math.round(g.mem_used)} MiB` : "คืน VRAM แล้ว");
      refreshStatus();
    } catch (e) {
      toast(`คืน VRAM ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function syncOpenWebUI() {
    $("imgSync").disabled = true;
    $("imgSync").textContent = "กำลังซิงก์…";
    try {
      const res = await api("/api/images/sync-openwebui", { method: "POST", body: "{}" });
      if (res && res.stopped) {
        toast("Open WebUI หยุดอยู่ — กด Start Open WebUI ก่อน", true);
        loadOwImageSettings();
        return;
      }
      toast(`ซิงก์ Open WebUI แล้ว · ${res.models?.length || 0} โมเดล`);
    } catch (e) {
      if (e.body && e.body.stopped) {
        toast("Open WebUI หยุดอยู่ — กด Start Open WebUI ก่อน", true);
        loadOwImageSettings();
      } else {
        toast(`ซิงก์ไม่สำเร็จ: ${cleanOwuiError(e.message, e.body)}`, true);
      }
    } finally {
      $("imgSync").disabled = false;
      $("imgSync").textContent = "ซิงก์กับ Open WebUI";
    }
  }

  // ------------------------------------------------------------------ logs
  function logCatLabel(cat) {
    const labels = { all: "ทั้งหมด", system: "System", service: "Service", model: "Model", api: "API", error: "Error" };
    return labels[cat] || cat || "all";
  }

  async function loadLogsMeta() {
    try {
      const meta = await api("/api/logs/categories");
      state.logs.meta = meta;
      const rows = [];
      const cats = Array.isArray(meta.categories) ? meta.categories : [];
      for (const c of cats) {
        const size = Number(c.size) || 0;
        const rot = Number(c.rotated_bytes) || 0;
        const rotN = Array.isArray(c.rotated) ? c.rotated.length : 0;
        rows.push({
          label: `Log · ${String(c.category || "").toUpperCase()}`,
          value: `${fmtBytes(size + rot)}${rotN ? ` · ${rotN} rotated` : ""}`,
          cls: size + rot > 0 ? "up" : "",
          title: c.file || "",
        });
      }
      renderListBadges($("logStatsBadges"), rows);
      const summary = $("logsSummary");
      if (summary) {
        summary.textContent = `${cats.length || 5} หมวด · ${fmtBytes(Number(meta.total_bytes) || 0)} · เก็บย้อนหลัง ${meta.max_age_days ?? "?"} วัน · สูงสุด ${fmtBytes(meta.max_bytes)} / ไฟล์ · ${meta.backups ?? "?"} backups`;
      }
      const raw = $("logRawJson");
      if (raw) raw.textContent = JSON.stringify(meta, null, 2);
    } catch (e) {
      const summary = $("logsSummary");
      if (summary) summary.textContent = `โหลดข้อมูล log ไม่สำเร็จ: ${e.message}`;
    }
  }

  async function loadLogs() {
    if (state.logsBusy) return;
    state.logsBusy = true;
    const pre = $("logPre");
    const category = state.logs.category || "all";
    const lines = Number($("logLines")?.value) || 200;
    const level = $("logLevel")?.value || "";
    const q = ($("logSearch")?.value || "").trim();
    const hidePollingEl = $("logHidePolling");
    const hidePolling = hidePollingEl ? !!hidePollingEl.checked : true;
    state.logs.level = level;
    state.logs.q = q;
    state.logs.hidePolling = hidePolling;
    try {
      const params = new URLSearchParams({ category, lines: String(lines) });
      if (level) params.set("level", level);
      if (q) params.set("q", q);
      if (hidePolling) params.set("hide_polling", "1");
      const data = await api(`/api/logs/stream?${params.toString()}`);
      state.logs.last = data;
      const fileEl = $("logFile");
      if (fileEl) fileEl.textContent = data.file || "(no log file yet)";
      const items = Array.isArray(data.lines) ? data.lines : [];
      const countEl = $("logCount");
      if (countEl) {
        countEl.textContent = `${fmtNum(items.length)} บรรทัด · หมวด ${logCatLabel(data.category || category)}${level ? ` · ระดับ ${level}` : ""}${q ? ` · ค้นหา “${q}”` : ""}${hidePolling ? " · ซ่อน polling GET" : ""}`;
      }
      setBadge($("logsBadge"), `${fmtNum(items.length)} lines`, items.length ? "up" : "");
      const atBottom = pre ? pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 30 : true;
      if (pre) {
        pre.textContent = items.length ? items.join("\n") : "(ไม่มีรายการ log ตามตัวกรองนี้)";
        if (atBottom) pre.scrollTop = pre.scrollHeight;
      }
      const raw = $("logRawJson");
      if (raw) {
        const rawMeta = state.logs.meta || {};
        raw.textContent = JSON.stringify(
          {
            query: { category, lines, level: level || null, q: q || null, hide_polling: hidePolling },
            category: data.category,
            file: data.file,
            count: data.count ?? items.length,
            source: data.source,
            categories: rawMeta.categories || null,
            total_bytes: rawMeta.total_bytes,
          },
          null,
          2
        );
      }
    } catch (e) {
      if (pre) pre.textContent = `Cannot load logs: ${e.message}`;
      setBadge($("logsBadge"), "โหลดไม่ได้", "down");
      const countEl = $("logCount");
      if (countEl) countEl.textContent = e.message;
    } finally {
      state.logsBusy = false;
    }
  }

  async function pruneLogs() {
    const ok = await uiConfirm({
      title: "Prune / หมุนไฟล์ log?",
      message: "ลบไฟล์ log ที่เก่าเกินกำหนดและหมุนไฟล์ที่ใหญ่เกินขีดจำกัด — ไม่แตะ log ปัจจุบันที่ยังใช้งานอยู่",
      detail: "POST /api/logs/prune",
      confirmText: "Prune logs",
    });
    if (!ok) return;
    try {
      const res = await api("/api/logs/prune", { method: "POST", body: "{}" });
      toast(`Prune log แล้ว · ลบ ${fmtNum(res.removed || 0)} ไฟล์`);
      await Promise.all([loadLogsMeta(), loadLogs()]);
    } catch (e) {
      toast(`Prune log ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  // ------------------------------------------------------------------ power usage
  function powerPeriodLabel(period) {
    return { now: "Now", hour: "Hour", day: "Day", week: "Week", month: "Month", year: "Year" }[period] || period;
  }

  function fmtW(n) {
    if (n == null || isNaN(n)) return "—";
    return `${Number(n).toFixed(1)} W`;
  }

  function fmtWindow(sec) {
    const s = Number(sec) || 0;
    if (!s) return "—";
    if (s < 3600) return `${Math.max(1, Math.round(s / 60))}m`;
    return `${Math.round(s / 3600)}h`;
  }

  function currentPowerSeries(data, samples) {
    const period = state.power.period;
    const series = [];
    if (period === "now") {
      const items = Array.isArray(samples?.items) ? samples.items : [];
      for (const s of items) {
        series.push({
          ts: s.ts,
          total: Number(s.total_w) || 0,
          gpu: Number(s.gpu_w) || 0,
          cpu: Number(s.cpu_w) || 0,
        });
      }
      return series;
    }
    const raw = Array.isArray(data?.series) ? data.series : [];
    for (const b of raw) {
      series.push({
        ts: b.ts,
        total: Number(b.avg_w) || 0,
        gpu: Number(b.avg_gpu_w) || 0,
        cpu: Number(b.avg_cpu_w) || 0,
      });
    }
    return series;
  }

  function drawPowerChart() {
    const canvas = $("powerChart");
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const w = Math.floor(rect.width || canvas.parentElement?.clientWidth || 0);
    const h = Math.floor(rect.height || 220);
    const pts = state.power.points || [];
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    if (w > 0 && (canvas.width !== Math.floor(w * dpr) || canvas.height !== Math.floor(h * dpr))) {
      canvas.width = Math.floor(w * dpr);
      canvas.height = Math.floor(h * dpr);
    }
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const cw = canvas.width / dpr;
    const ch = canvas.height / dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cw, ch);
    const css = getComputedStyle(document.documentElement);
    const accent = (css.getPropertyValue("--accent") || "#e9e7f0").trim() || "#e9e7f0";
    const grid = (css.getPropertyValue("--chart-grid") || "").trim() || "rgba(255,255,255,.07)";
    const muted = (css.getPropertyValue("--muted-2") || "#70707a").trim() || "#70707a";
    if (!pts.length) {
      ctx.fillStyle = muted;
      ctx.font = '12px "JetBrains Mono", monospace';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText("ยังไม่มีข้อมูล power สำหรับช่วงนี้", cw / 2, ch / 2);
      return;
    }
    const padL = 46, padR = 12, padT = 12, padB = 24;
    const innerW = Math.max(1, cw - padL - padR);
    const innerH = Math.max(1, ch - padT - padB);
    let maxVal = 0;
    for (const p of pts) maxVal = Math.max(maxVal, p.total, p.gpu, p.cpu);
    maxVal = Math.max(50, maxVal * 1.15);
    const t0 = Number(pts[0].ts) || 0;
    const t1 = Number(pts[pts.length - 1].ts) || t0 + 1;
    const span = Math.max(1, t1 - t0);
    const xFor = (p, i) => padL + (pts.length > 1 ? ((Number(p.ts || t0) - t0) / span) * innerW : innerW / 2);
    const yFor = (v) => padT + innerH - (clamp(Number(v) || 0, 0, maxVal) / maxVal) * innerH;

    // horizontal grid + y labels
    ctx.lineWidth = 1;
    ctx.font = '10px "JetBrains Mono", monospace';
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (let i = 0; i <= 4; i++) {
      const y = padT + (innerH * i) / 4;
      ctx.strokeStyle = grid;
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(cw - padR, y);
      ctx.stroke();
      const val = maxVal * (1 - i / 4);
      ctx.fillStyle = muted;
      ctx.fillText(`${val.toFixed(0)}W`, padL - 7, y);
    }
    // x time labels (start/middle/end)
    ctx.textBaseline = "top";
    const labels = [pts[0], pts[Math.floor((pts.length - 1) / 2)], pts[pts.length - 1]];
    const xs = [padL, padL + innerW / 2, cw - padR];
    ctx.fillStyle = muted;
    for (let i = 0; i < labels.length; i++) {
      const ts = Number(labels[i]?.ts);
      if (!ts) continue;
      ctx.textAlign = i === 0 ? "left" : i === labels.length - 1 ? "right" : "center";
      const d = new Date(ts * 1000);
      const label = state.power.period === "year" || state.power.period === "month"
        ? d.toLocaleDateString(undefined, { month: "short", day: "numeric" })
        : d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
      ctx.fillText(label, xs[i], ch - padB + 7);
    }
    const lines = [
      { key: "total", color: accent },
      { key: "gpu", color: "#a78bfa" },
      { key: "cpu", color: "#fbbf24" },
    ];
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    for (const line of lines) {
      ctx.strokeStyle = line.color;
      ctx.lineWidth = line.key === "total" ? 2.1 : 1.5;
      ctx.beginPath();
      pts.forEach((p, i) => {
        const x = xFor(p, i);
        const y = yFor(p[line.key]);
        if (i) ctx.lineTo(x, y);
        else ctx.moveTo(x, y);
      });
      ctx.stroke();
      if (line.key === "total") {
        const last = pts[pts.length - 1];
        ctx.fillStyle = line.color;
        ctx.beginPath();
        ctx.arc(xFor(last, pts.length - 1), yFor(last.total), 3, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }

  function powerCurrencySymbol(cur) {
    return String(cur || "THB").trim().toUpperCase() === "USD" ? "$" : "฿";
  }

  function fmtPowerCost(n, currency) {
    const v = Number(n);
    if (!Number.isFinite(v)) return "—";
    const sym = powerCurrencySymbol(currency);
    const abs = Math.abs(v);
    const dec = abs >= 1 || abs === 0 ? 2 : 4;
    return `${sym}${v.toFixed(dec)}`;
  }

  function renderPower(data, samples) {
    const period = data.period || state.power.period;
    const latest = data.latest || null;
    const cur = data.current || {};
    const stats = data.stats || {};
    const cfg = data.config || {};
    const currency = cfg.currency || stats.currency || "THB";
    const rate = Number(cfg.rate_per_kwh ?? stats.rate_per_kwh ?? 4.5);
    const eff = Number(cfg.psu_efficiency ?? stats.psu_efficiency ?? 100);
    const isNow = period === "now";
    const total = isNow ? (cur.total_w ?? latest?.total_w ?? 0) : (latest?.total_w ?? stats.avg_w ?? 0);
    const gpu = isNow ? (cur.gpu_w ?? latest?.gpu_w ?? 0) : (latest?.gpu_w ?? stats.avg_gpu_w ?? 0);
    const cpu = isNow ? (cur.cpu_w ?? latest?.cpu_w ?? 0) : (latest?.cpu_w ?? stats.avg_cpu_w ?? 0);
    const base = isNow ? (cur.base_w ?? latest?.base_w ?? 0) : (latest?.base_w ?? stats.avg_base_w ?? 0);
    const energy = Number(stats.energy_kwh || 0);
    const cost = Number(stats.cost || 0);
    const idleKwh = Number(stats.idle_kwh || 0);
    const infKwh = Number(stats.inference_kwh || 0);
    const idleCost = Number(stats.idle_cost ?? idleKwh * rate);
    const infCost = Number(stats.inference_cost ?? infKwh * rate);
    const hourlyKwh = Number((isNow ? (cur.hourly_kwh ?? latest?.hourly_kwh) : stats.hourly_kwh) || 0);
    const costPerHour = Number((isNow ? (cur.cost_per_hour ?? cur.estimated_cost_per_hour) : stats.cost_per_hour) || 0);
    const gpuUtil = cur.gpu_util ?? latest?.gpu_util;
    const isInference = isNow
      ? !!(cur.is_inference ?? (gpuUtil != null && Number(gpuUtil) > 5))
      : false;
    const setText = (id, txt) => { const el = $(id); if (el) el.textContent = txt; };
    setText("powerTotal", fmtW(total));
    setText("powerGpu", fmtW(gpu));
    setText("powerCpu", fmtW(cpu));
    setText("powerBase", fmtW(base));
    setText("powerAvg", fmtW(stats.avg_w));
    setText("powerMax", fmtW(stats.max_w));
    if (isNow) {
      setText("powerEnergy", hourlyKwh > 0 ? `${hourlyKwh.toFixed(3)} kWh/h · ${fmtPowerCost(costPerHour, currency)}/h` : "—");
      setText("powerCost", `${fmtPowerCost(costPerHour, currency)}/h`);
      setText("powerIdleInference", `${isInference ? "Inference" : "Idle"}${gpuUtil != null ? ` · ${Number(gpuUtil).toFixed(0)}%` : ""}`);
    } else {
      setText("powerEnergy", `${energy.toFixed(3)} kWh · ${fmtPowerCost(cost, currency)}`);
      setText("powerCost", fmtPowerCost(cost, currency));
      setText("powerIdleInference", `Idle ${idleKwh.toFixed(3)} · Inf ${infKwh.toFixed(3)} kWh`);
    }
    setText("powerSamples", fmtNum(stats.samples ?? 0));
    const meta = $("powerMeta");
    if (meta) {
      const lastTs = latest?.ts || data.generated_at;
      meta.textContent = `${powerPeriodLabel(period)} · อัปเดต ${fmtAgo(lastTs)} · ตัวอย่างทุก ${data.sample_interval_sec ?? "?"} วิ · เก็บย้อนหลัง ${data.retention_days ?? "?"} วัน${stats.window_sec ? ` · ช่วง ${fmtNum(Math.round(stats.window_sec / 60))} นาที` : ""} · ${fmtPowerCost(rate, currency)}/kWh · PSU ${eff}%`;
    }
    const okLive = !!latest;
    setBadge($("powerStatus"), `${powerPeriodLabel(period)}${okLive ? "" : " · ไม่มีข้อมูล"}`, okLive ? "up" : "warn");
    const rows = [
      { label: "GPU avg / util", value: `${fmtW(stats.avg_gpu_w)} · ${stats.avg_gpu_util != null ? `${Number(stats.avg_gpu_util).toFixed(0)}%` : "—"}`, cls: "up" },
      { label: "CPU avg / util", value: `${fmtW(stats.avg_cpu_w)} · ${stats.avg_cpu_util != null ? `${Number(stats.avg_cpu_util).toFixed(0)}%` : "—"}`, cls: "warn" },
      { label: "Base / sensor", value: `${fmtW(stats.avg_base_w)} · ${latest?.cpu_source || cur.cpu_source || "—"}`, cls: "" },
    ];
    if (isNow) {
      rows.push({ label: "GPU util / CPU util", value: `${cur.gpu_util != null ? `${Number(cur.gpu_util).toFixed(0)}%` : "—"} / ${cur.cpu_util != null ? `${Number(cur.cpu_util).toFixed(0)}%` : "—"}`, cls: "" });
      rows.push({ label: "โหลดปัจจุบัน", value: isInference ? "Inference" : "Idle", cls: isInference ? "up" : "" });
      rows.push({ label: "ประมาณการต่อชั่วโมง", value: `${fmtPowerCost(costPerHour, currency)}/h · ${eff}% PSU`, cls: "" });
      rows.push({ label: "ตัวอย่างล่าสุด", value: latest?.time ? fmtTime(latest.ts) : "—", cls: "" });
    } else {
      rows.push({ label: "Idle", value: `${idleKwh.toFixed(3)} kWh · ${fmtPowerCost(idleCost, currency)}`, cls: "" });
      rows.push({ label: "Inference", value: `${infKwh.toFixed(3)} kWh · ${fmtPowerCost(infCost, currency)}`, cls: "up" });
      rows.push({ label: "PSU / rate", value: `${eff}% · ${fmtPowerCost(rate, currency)}/kWh`, cls: "warn" });
      rows.push({ label: "ช่วงเวลา / bucket", value: `${fmtWindow(stats.window_sec)} · ${stats.bucket_sec ? `${fmtNum(stats.bucket_sec)}s` : "—"}`, cls: "" });
      rows.push({ label: "ข้อมูลล่าสุด", value: latest?.time ? fmtTime(latest.ts) : "—", cls: "" });
    }
    renderListBadges($("powerBreakdown"), rows);
    const raw = $("powerRawJson");
    if (raw) {
      raw.textContent = JSON.stringify({
        summary: data,
        samples: isNow ? (samples?.items || []) : undefined,
      }, null, 2);
    }
  }

  async function loadPower() {
    const period = state.power.period || "day";
    const seq = ++state.power.seq;
    state.power.busy = true;
    try {
      const summaryUrl = `/api/power/summary?period=${encodeURIComponent(period)}`;
      let data;
      let samples = null;
      if (period === "now") {
        [data, samples] = await Promise.all([
          api(summaryUrl),
          api("/api/power/samples?seconds=300&limit=120"),
        ]);
      } else {
        data = await api(summaryUrl);
      }
      if (seq !== state.power.seq) return;
      state.power.data = data;
      state.power.samples = samples;
      state.power.error = null;
      state.power.points = currentPowerSeries(data, samples);
      renderPower(data, samples);
      drawPowerChart();
    } catch (e) {
      if (seq !== state.power.seq) return;
      state.power.error = e.message;
      state.power.points = [];
      setBadge($("powerStatus"), "โหลดไม่ได้", "down");
      const meta = $("powerMeta");
      if (meta) meta.textContent = `โหลดข้อมูลการใช้ไฟไม่สำเร็จ: ${e.message}`;
      renderListBadges($("powerBreakdown"), [
        { label: "สถานะ", value: e.message, cls: "down", title: String(e.message) },
      ]);
      const raw = $("powerRawJson");
      if (raw) raw.textContent = JSON.stringify({ error: e.message, period }, null, 2);
      drawPowerChart();
    } finally {
      if (seq === state.power.seq) state.power.busy = false;
    }
  }

  // ------------------------------------------------------------------ settings
  async function loadConfig() {
    try {
      const data = await api("/api/config");
      const base = data.llama_swap_url || "http://127.0.0.1:1234";
      $("apiBase").textContent = `${base}/v1`;
    } catch (e) {
      $("apiBase").textContent = `Cannot load config: ${e.message}`;
    }
  }

  async function loadLmSettings() {
    try {
      const res = await api("/api/settings/backend");
      const info = res.info || res.config || res || {};
      $("lmRawConfig").value = JSON.stringify(info, null, 2);
      const ver = info.version?.version || "?";
      $("lmConfigPath").textContent =
        `config: ${info.config_path || "—"} · registry: ${info.registry_path || "—"} · runtime: ${info.runtime || "—"}`;
      setBadge($("lmSettingsStatus"), `llama-swap ${ver} · ${info.models_count ?? "?"} models`, "up");
    } catch (e) {
      setBadge($("lmSettingsStatus"), `โหลดไม่ได้: ${e.message}`, "down");
    }
  }

  async function resyncLlamaSwap() {
    const btn = $("lmResyncBtn");
    if (btn) btn.disabled = true;
    toast("กำลังสแกน GGUF และอัปเดต config/registry ของ llama-swap…");
    try {
      const res = await api("/api/settings/backend", {
        method: "POST",
        body: JSON.stringify({ action: "resync" }),
      });
      toast(res.ok ? `Resync สำเร็จ (${res.method || "scan"})` : `Resync ไม่สำเร็จ: ${res.error || res.output || "unknown"}`, !res.ok);
      await Promise.allSettled([loadLmSettings(), refreshModels(), refreshStatus()]);
    } catch (e) {
      toast(`Resync ไม่สำเร็จ: ${e.message}`, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function loadIdle() {
    try {
      const res = await api("/api/settings/idle");
      state.idle = res;
      $("idleEnabled").value = res.enabled ? "on" : "off";
      const mins = String(res.minutes ?? 15);
      const sel = $("idleMinutes");
      if (![...sel.options].some((o) => o.value === mins)) {
        const o = document.createElement("option");
        o.value = mins;
        o.textContent = `${mins} นาที`;
        sel.append(o);
      }
      sel.value = mins;
      setBadge($("idleStatus"), res.enabled ? `เปิด · ${res.minutes} นาที` : "ปิดอยู่", res.enabled ? "up" : "");
    } catch (e) {
      setBadge($("idleStatus"), `โหลดไม่ได้`, "down");
    }
  }

  async function saveIdle() {
    try {
      const res = await api("/api/settings/idle", {
        method: "POST",
        body: JSON.stringify({
          enabled: $("idleEnabled").value === "on",
          minutes: Number($("idleMinutes").value) || 15,
        }),
      });
      state.idle = res;
      setBadge($("idleStatus"), res.enabled ? `เปิด · ${res.minutes} นาที` : "ปิดอยู่", res.enabled ? "up" : "");
      toast(res.enabled ? `เปิด auto-unload หลัง idle ${res.minutes} นาที` : "ปิด auto-unload แล้ว");
    } catch (e) {
      toast(`บันทึกไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function exportBackup() {
    try {
      const data = await api("/api/backup");
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-");
      a.href = url;
      a.download = `local-ai-backup-${stamp}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
      setBadge($("backupStatus"), "Export แล้ว", "up");
      toast("Export backup แล้ว — เก็บไฟล์ไว้ในที่ปลอดภัย");
    } catch (e) {
      toast(`Export ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function importBackup(file) {
    if (!file) return;
    let parsed;
    try {
      parsed = JSON.parse(await file.text());
    } catch (e) {
      toast(`ไฟล์ JSON ไม่ถูกต้อง: ${e.message}`, true);
      return;
    }
    if (!confirm("Import backup นี้? ค่า presets / API keys / model settings ที่มีอยู่จะถูกเขียนทับ")) return;
    try {
      const res = await api("/api/restore", {
        method: "POST",
        body: JSON.stringify({ backup: parsed }),
      });
      const s = res.summary || {};
      setBadge($("backupStatus"), "Import แล้ว", "up");
      toast(`Import สำเร็จ · presets ${s.presets ?? 0} · keys ${s.api_keys ?? 0} · model configs ${s.model_configs ?? 0}`);
      await Promise.allSettled([loadPresets(), loadApi(), loadIdle(), loadLmSettings(), loadBenchmarks()]);
    } catch (e) {
      toast(`Import ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function exportConfigZip() {
    const btn = $("configBackupExport");
    if (btn) btn.disabled = true;
    try {
      const res = await fetch("/api/config/backup");
      if (res.status === 401) { location.replace("/login"); return; }
      if (!res.ok) {
        let msg = `HTTP ${res.status}`;
        try { const j = await res.json(); if (j && j.error) msg = j.error; } catch {}
        throw new Error(msg);
      }
      const blob = await res.blob();
      const disp = res.headers.get("Content-Disposition") || "";
      const m = /filename="?([^";]+)"?/i.exec(disp);
      const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-");
      const name = m ? m[1] : `local-ai-config-${stamp}.zip`;
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
      setBadge($("configBackupStatus"), "Backup แล้ว", "up");
      toast("Backup config .zip แล้ว — เก็บไฟล์ไว้ในที่ปลอดภัย");
    } catch (e) {
      toast(`Backup config ไม่สำเร็จ: ${e.message}`, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function importConfigZip(file) {
    if (!file) return;
    if (!/\.zip$/i.test(file.name || "") && file.type !== "application/zip") {
      toast("เลือกไฟล์ .zip เท่านั้น", true);
      return;
    }
    if (!confirm("Restore config จากไฟล์ .zip นี้?\n\npresets, per-model configs, idle/benchmarks จะถูกเขียนทับ และชื่อ API key จะถูกคืนให้คีย์เดิมที่ id ตรงกัน (คีย์เดิมยังใช้งานได้)")) return;
    try {
      const buf = await file.arrayBuffer();
      const res = await fetch("/api/config/restore", {
        method: "POST",
        headers: { "Content-Type": "application/zip" },
        body: buf,
      });
      let body = {};
      try { body = await res.json(); } catch {}
      if (res.status === 401) { location.replace("/login"); return; }
      if (!res.ok || !body.ok) throw new Error(body.error || `HTTP ${res.status}`);
      const s = body.summary || {};
      setBadge($("configBackupStatus"), "Restore แล้ว", "up");
      toast(`Restore config สำเร็จ · presets ${s.presets ?? 0} · keys ${s.api_keys ?? 0} · model configs ${s.model_configs ?? 0}`);
      await Promise.allSettled([loadPresets(), loadApi(), loadIdle(), loadLmSettings(), loadBenchmarks()]);
    } catch (e) {
      toast(`Restore config ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  function cleanOwuiError(msg, body) {
    if (body && body.stopped) return body.error || "Open WebUI: stopped";
    const text = String(msg || "");
    if (/error response from daemon|is not running|no such container|cannot connect to the docker daemon|docker:/i.test(text)) {
      return "Open WebUI: stopped";
    }
    return text || "Open WebUI: unavailable";
  }

  function setOwuiRunningState(running, installed = true) {
    const startBtn = $("startOwuiBtn");
    const restartBtn = $("restartOwuiBtn");
    const saveBtn = $("saveOwImages");
    const syncBtn = $("syncOwImages");
    if (startBtn) startBtn.disabled = !installed || running;
    if (restartBtn) restartBtn.disabled = !installed;
    if (saveBtn) saveBtn.disabled = !running;
    if (syncBtn) syncBtn.disabled = !running;
  }

  async function loadOwImageSettings() {
    try {
      const res = await api("/api/settings/openwebui-images");
      if (res && (res.stopped || res.ok === false)) {
        const installed = res.installed !== false;
        setBadge(
          $("owImagesStatus"),
          installed ? "Open WebUI: stopped" : "Open WebUI: not installed",
          installed ? "warn" : "down",
        );
        setOwuiRunningState(false, installed);
        return;
      }
      const v = res.values || {};
      $("setOwEnable").checked = !!v.enable;
      $("setOwPromptEnable").checked = !!v.prompt_enable;
      $("setOwSteps").value = v.steps ?? 28;
      const sel = $("setOwDefaultModel");
      sel.textContent = "";
      const empty = document.createElement("option");
      empty.value = "";
      empty.textContent = "— ใช้ค่าเริ่มต้นของ connection —";
      sel.append(empty);
      for (const m of res.models || []) {
        const o = document.createElement("option");
        o.value = `comfyui-local:${m}`;
        o.textContent = m;
        sel.append(o);
      }
      sel.value = v.default_model || "";
      const size = $("setOwSize");
      if (size.querySelector(`option[value="${v.size}"]`)) {
        size.value = v.size;
      } else if (v.size) {
        const o = document.createElement("option");
        o.value = v.size;
        o.textContent = v.size;
        size.append(o);
        size.value = v.size;
      }
      setBadge($("owImagesStatus"), "โหลดแล้ว", "up");
      setOwuiRunningState(true, true);
    } catch (e) {
      const clean = cleanOwuiError(e.message, e.body);
      if (clean === "Open WebUI: stopped" || clean === "Open WebUI: not installed") {
        const installed = clean !== "Open WebUI: not installed";
        setBadge($("owImagesStatus"), clean, installed ? "warn" : "down");
        setOwuiRunningState(false, installed);
      } else {
        setBadge($("owImagesStatus"), `โหลดไม่ได้: ${clean}`, "down");
      }
    }
  }

  async function saveOwImageSettings() {
    try {
      await api("/api/settings/openwebui-images", {
        method: "POST",
        body: JSON.stringify({
          enable: $("setOwEnable").checked,
          prompt_enable: $("setOwPromptEnable").checked,
          default_model: $("setOwDefaultModel").value,
          size: $("setOwSize").value,
          steps: Number($("setOwSteps").value),
        }),
      });
      toast("บันทึกการตั้งค่ารูปภาพ Open WebUI แล้ว");
      loadOwImageSettings();
    } catch (e) {
      const clean = cleanOwuiError(e.message, e.body);
      if (e.body && e.body.stopped) {
        setBadge($("owImagesStatus"), e.body.installed === false ? "Open WebUI: not installed" : "Open WebUI: stopped", e.body.installed === false ? "down" : "warn");
        setOwuiRunningState(false, e.body.installed !== false);
      }
      toast(`บันทึกไม่สำเร็จ: ${clean}`, true);
    }
  }

  async function loadComfySettings() {
    try {
      const [res, svc] = await Promise.all([
        api("/api/images/models"),
        api("/api/service/comfyui/status").catch(() => ({})),
      ]);
      const svcEl = $("comfySvcState");
      if (svcEl) {
        svcEl.textContent = `${svc.active ? "active" : "stopped"} · ${svc.ready ? "ready" : "not ready"}${svc.enabled ? " · enabled" : ""}`;
      }
      $("comfyUrl").textContent = res.comfyui_url || "—";
      $("comfyDir").textContent = res.checkpoints_dir || "—";
      $("comfyModelCount").textContent = `${(res.models || []).length} model(s)`;
      const lines = (res.models || []).map(
        (m) => `${res.ok ? "●" : "○"} ${m.id}  (${fmtBytes(m.size)})`
      );
      $("comfyModelsPre").textContent = lines.join("\n") || "ไม่พบโมเดลภาพ";
      const st = $("imgStatus");
      if (st) {
        st.classList.remove("badge");
        st.classList.add("badge");
        setBadge(st, `ComfyUI: ${res.ok ? "online" : "offline"}`, res.ok ? "up" : "down");
      }
    } catch (e) {
      $("comfyModelsPre").textContent = `โหลดไม่ได้: ${e.message}`;
    }
  }

  // ------------------------------------------------------------------ setup / installation
  const OPENRGB_MISSING = /^error:/i;

  function rgbDevicesOk(devices) {
    return (Array.isArray(devices) ? devices : []).filter(
      (d) => typeof d === "string" && d.trim() && !OPENRGB_MISSING.test(d.trim())
    );
  }

  async function checkOpenRgb() {
    const panel = $("rgbPanel");
    try {
      const res = await api("/api/rgb");
      const devices = Array.isArray(res.devices) ? res.devices : [];
      const okList = rgbDevicesOk(devices);
      const componentOk = !state.components.loaded || componentInstalled("openrgb");
      const installed = componentOk && okList.length > 0;
      if (panel) panel.classList.toggle("hidden", !installed);
      return { installed, devices, okList, error: null };
    } catch (e) {
      if (panel) panel.classList.add("hidden");
      return { installed: false, devices: [], okList: [], error: e.message };
    }
  }

  // ------------------------------------------------------- optional components
  function componentInfo(id) {
    return (state.components.data && state.components.data[id]) || null;
  }

  function componentInstalled(id) {
    const info = componentInfo(id);
    return !!(info && info.installed);
  }

  function componentUpdateInfo(id) {
    return (state.components.updates && state.components.updates[id]) || null;
  }

  function setHiddenById(id, hidden) {
    const el = $(id);
    if (el) el.classList.toggle("hidden", !!hidden);
  }

  function applyComponentsVisibility() {
    const loaded = !!state.components.loaded;
    const ollama = loaded && componentInstalled("ollama");
    const comfyui = loaded && componentInstalled("comfyui");
    const openrgb = loaded && componentInstalled("openrgb");
    const openwebui = loaded && componentInstalled("openwebui");

    const ollamaBtn = document.querySelector('#serviceSwitch [data-service="ollama"]');
    if (ollamaBtn) ollamaBtn.classList.toggle("hidden", !ollama);
    const comfyBtn = document.querySelector('#serviceSwitch [data-service="comfyui"]');
    if (comfyBtn) comfyBtn.classList.toggle("hidden", !comfyui);

    // Dashboard hide/show points: service card + its tabs, hero quick links.
    // The Components page always lists every component.
    setHiddenById("serviceCard", !(ollama || comfyui));
    setHiddenById("heroImagesBtn", !comfyui);
    setHiddenById("comfyStatusBlock", !comfyui);
    setHiddenById("imgLegacyWrap", !comfyui);
    // Missing-component notices outside Settings are intentionally suppressed:
    // uninstalled components are listed only on the Components page.
    setHiddenById("imgMissingComfy", true);
    setHiddenById("imgMissingOwui", true);
    setHiddenById("mediaInstallPanel", true);
    for (const id of ["comfyStartBtn", "comfyStopBtn", "restartComfyBtn", "comfyFreeBtn", "imgComfyStartBtn", "imgComfyStopBtn"]) {
      setHiddenById(id, !comfyui);
    }

    const seg = $("serviceSwitch");
    if (seg) {
      const avail = [...seg.querySelectorAll("[data-service]")]
        .filter((b) => !b.classList.contains("hidden"))
        .map((b) => b.dataset.service);
      if (!avail.length) {
        seg.classList.add("hidden");
        if (loaded) {
          setBadge($("serviceStatus"), "ไม่มี service", "warn");
          state.signatures.service = "";
          renderService();
        }
      } else {
        seg.classList.remove("hidden");
        if (!avail.includes(state.service)) {
          state.service = avail[0];
          try { localStorage.setItem("arch-local-ai.service", state.service); } catch {}
          state.signatures.service = "";
          renderService();
        } else if (loaded) {
          // Refresh the card contents after a component was installed/removed.
          state.signatures.service = "";
          renderService();
        }
      }
    }

    if (openrgb) {
      // let the RGB device check decide (installed but no devices = hide);
      // re-check right away so a freshly installed OpenRGB appears immediately.
      checkOpenRgb();
    } else {
      setHiddenById("rgbPanel", true);
    }
    setHiddenById("rgbMissingHint", true);
    applyOpenWebuiVisibility();
  }

  async function loadComponents(force = false) {
    if (state.components.busy && !force) return state.components.data;
    state.components.busy = true;
    try {
      const res = await api(`/api/components/status${force ? "?refresh=1" : ""}`);
      state.components.data = res.components || {};
      state.components.loaded = true;
      state.components.error = null;
      applyComponentsVisibility();
      renderComponentsPanel();
      loadStrataFlow(false);
      return res;
    } catch (e) {
      state.components.error = e.message;
      state.components.loaded = false;
      // Status is unknown: keep optional components hidden rather than showing stale cards.
      applyComponentsVisibility();
      for (const cid of COMPONENT_IDS) {
        setBadge($(`componentBadge-${cid}`), "โหลดไม่ได้", "down");
        const meta = $(`componentMeta-${cid}`);
        if (meta) meta.textContent = e.message || "ตรวจสอบสถานะไม่ได้";
      }
      setBadge($("componentsStatusBadge"), "โหลดไม่ได้", "down");
      return null;
    } finally {
      state.components.busy = false;
    }
  }

  const COMPONENT_IDS = ["llama_swap", "ollama", "openwebui", "comfyui", "openrgb", "strata", "tailscale", "cloudflare"];

  function renderComponentsPanel() {
    if (!state.components.loaded) return;
    const data = state.components.data || {};
    const job = state.components.job;
    const updates = state.components.updates || null;
    const updatesBusy = !!state.components.updatesBusy;
    const jobActive = !!(job && ["queued", "running"].includes(job.status));
    let installedCount = 0;
    for (const cid of COMPONENT_IDS) {
      const info = data[cid] || {};
      const up = updates ? (updates[cid] || null) : null;
      const badge = $(`componentBadge-${cid}`);
      const updateBadge = $(`componentUpdateBadge-${cid}`);
      const meta = $(`componentMeta-${cid}`);
      const btn = $(`componentInstall-${cid}`);
      const updateBtn = $(`componentUpdate-${cid}`);
      const delBtn = $(`componentDelete-${cid}`);
      const jobForComp = !!(job && job.component === cid);
      const jobActiveForComp = jobForComp && ["queued", "running"].includes(job.status);
      const updating = jobActiveForComp && job.action === "update";
      const uninstalling = jobActiveForComp && job.action === "uninstall";
      const installing = jobActiveForComp && !updating && !uninstalling;
      const failed = jobForComp && job.status === "error";
      const busy = jobActive || updatesBusy;
      if (info.installed) installedCount++;
      if (uninstalling) setBadge(badge, "กำลังลบ…", "warn");
      else if (updating) setBadge(badge, "กำลังอัปเดต…", "warn");
      else if (installing) setBadge(badge, "กำลังติดตั้ง…", "warn");
      else if (failed && !info.installed) setBadge(badge, "ผิดพลาด", "down");
      else if (failed && job.action === "uninstall") setBadge(badge, "ลบไม่สำเร็จ", "down");
      else setBadge(badge, info.installed ? "ติดตั้งแล้ว" : "ยังไม่ได้ติดตั้ง", info.installed ? "up" : "warn");
      if (updateBadge) {
        let show = false;
        let label = "";
        let cls = "";
        if (up && info.installed && !jobActiveForComp) {
          if (up.status === "update_available") { show = true; label = "มีอัปเดต"; cls = "warn"; }
          else if (up.status === "up_to_date") { show = true; label = "ล่าสุดแล้ว"; cls = "up"; }
          else if (up.status === "unknown" || state.components.updatesError) { show = true; label = "ไม่ทราบเวอร์ชัน"; cls = "warn"; }
        }
        updateBadge.classList.toggle("hidden", !show);
        if (show) setBadge(updateBadge, label, cls);
      }
      if (meta) {
        const bits = [];
        const cur = (up && up.current) || info.version;
        if (cur) bits.push(String(cur));
        if (up && up.update_available && up.latest) bits.push(`→ ${up.latest}`);
        if (info.port) bits.push(`port ${info.port}`);
        if (cid === "strata") {
          if (info.fallback_port != null) bits.push(`fallback ${info.fallback_port}`);
          if (info.pid != null) bits.push(`PID ${info.pid}`);
          if (info.model) bits.push(String(info.model));
          if (info.external) bits.push("external");
          else if (info.managed) bits.push("managed");
        }
        if (cid === "tailscale") {
          if (info.backend_state) bits.push(String(info.backend_state));
          if (info.ip) bits.push(String(info.ip));
          if (info.hostname) bits.push(String(info.hostname));
        }
        if (cid === "cloudflare") {
          if (info.token_configured || info.config_exists) bits.push("ตั้งค่า tunnel แล้ว");
          else bits.push("ยังไม่ได้ตั้งค่า tunnel");
        }
        if (cid === "llama_swap") {
          bits.push("core");
          if (info.url) bits.push(String(info.url));
        }
        if (info.installed) {
          if (cid === "tailscale") {
            if (info.service_active === false) bits.push("service หยุดอยู่");
            else bits.push(info.running ? "เชื่อมต่อแล้ว" : "ยังไม่เชื่อมต่อ");
          } else if (cid === "cloudflare") {
            if (info.token_configured || info.config_exists) bits.push(info.running ? "tunnel ทำงานอยู่" : "tunnel หยุดอยู่");
          } else {
            bits.push(info.running ? "ทำงานอยู่" : "หยุดอยู่");
          }
        } else {
          bits.push("ยังไม่ได้ติดตั้ง");
        }
        meta.textContent = bits.join(" · ");
      }
      if (btn) {
        btn.classList.toggle("hidden", !!info.installed || jobActiveForComp);
        btn.disabled = busy;
      }
      if (updateBtn) {
        const hasUpdate = !!up && !!up.update_available;
        const canUpdate = !!info.installed && !jobActiveForComp && hasUpdate;
        updateBtn.classList.toggle("hidden", !info.installed);
        updateBtn.disabled = !canUpdate || busy;
        updateBtn.title = hasUpdate
          ? "อัปเดตคอมโพเนนต์นี้เป็นเวอร์ชันล่าสุด — ข้อมูล/การตั้งค่าเดิมถูกเก็บไว้"
          : (up && up.status === "up_to_date" ? "ล่าสุดแล้ว" : "ยังไม่ทราบเวอร์ชัน — กดเช็คอัปเดต");
      }
      if (delBtn) {
        delBtn.classList.toggle("hidden", !info.installed);
        delBtn.disabled = busy;
      }
    }
    const cfBusy = !!state.components.cloudflareTokenBusy;
    const cfInput = $("cloudflareTokenInput");
    if (cfInput) {
      cfInput.type = state.components.cloudflareTokenVisible ? "text" : "password";
      cfInput.disabled = cfBusy;
    }
    const cfToggle = $("cloudflareTokenToggleBtn");
    if (cfToggle) {
      cfToggle.disabled = cfBusy;
      cfToggle.textContent = state.components.cloudflareTokenVisible ? "ซ่อน" : "แสดง";
    }
    const cfSave = $("cloudflareTokenSaveBtn");
    if (cfSave) {
      cfSave.disabled = cfBusy;
      cfSave.textContent = cfBusy ? "กำลังบันทึก…" : "บันทึก token";
    }
    setBadge($("componentsStatusBadge"), `${installedCount}/${COMPONENT_IDS.length} ติดตั้งแล้ว`, installedCount === COMPONENT_IDS.length ? "up" : "warn");
    const checkBtn = $("componentsCheckUpdatesBtn");
    if (checkBtn) {
      checkBtn.disabled = updatesBusy || jobActive;
      checkBtn.textContent = updatesBusy ? "กำลังเช็คอัปเดต…" : "ตรวจอัปเดต";
    }
    renderStrataFlow();
  }

  async function loadComponentUpdates(refresh = false) {
    if (state.components.updatesBusy && !refresh) return state.components.updates;
    state.components.updatesBusy = true;
    renderComponentsPanel();
    try {
      const res = await api(`/api/components/updates${refresh ? "?refresh=1" : ""}`);
      state.components.updates = res.components || {};
      state.components.updatesCheckedAt = res.checked_at || 0;
      state.components.updatesError = null;
      const data = state.components.data || (state.components.data = {});
      for (const cid of COMPONENT_IDS) {
        const up = state.components.updates[cid];
        if (up) data[cid] = { ...(data[cid] || {}), ...up };
      }
      state.components.loaded = true;
      applyComponentsVisibility();
      return res;
    } catch (e) {
      state.components.updatesError = e.message;
      return null;
    } finally {
      state.components.updatesBusy = false;
      renderComponentsPanel();
    }
  }

  function renderComponentsJob(job) {
    const box = $("componentsJobBox");
    if (!box || !job) return;
    box.classList.remove("hidden");
    const actionTag = job.action === "update" ? " (update)" : job.action === "uninstall" ? " (uninstall)" : "";
    $("componentsJobName").textContent = `${job.name || job.component || "—"}${actionTag}`;
    const cls = job.status === "done" ? "up" : job.status === "error" ? "down" : "warn";
    setBadge($("componentsJobStatus"), `${job.status}${job.dry_run ? " · dry-run" : ""}`, cls);
    const pre = $("componentsJobLog");
    if (pre) {
      pre.textContent = (job.output || []).join("\n") || "…";
      pre.scrollTop = pre.scrollHeight;
    }
    if (state.activeTab === "tailscale") renderTailscaleStatus();
  }

  async function pollComponentJob(id) {
    if (state.components.poll) clearTimeout(state.components.poll);
    const tick = async () => {
      try {
        const res = await api(`/api/components/install/status?id=${encodeURIComponent(id)}`);
        const job = res.job;
        state.components.job = job;
        renderComponentsJob(job);
        renderComponentsPanel();
        if (["queued", "running"].includes(job.status)) {
          if (state.activeTab === "tailscale") loadTailscaleStatus(false);
          state.components.poll = setTimeout(tick, 1500);
          return;
        }
        const refreshers = [loadComponents(true), loadComponentUpdates(true), loadStrataFlow(true)];
        if (job.component === "strata") refreshers.push(refreshModels());
        if (job.component === "llama_swap") {
          refreshers.push(refreshStatus(), loadLmSettings());
        }
        if (state.activeTab === "tailscale" || job.component === "tailscale") refreshers.push(loadTailscaleStatus(true));
        await Promise.all(refreshers);
        const verb = job.action === "update" ? "อัปเดต" : job.action === "uninstall" ? "ลบ" : "ติดตั้ง";
        toast(
          job.status === "done"
            ? `${verb} ${job.name} เสร็จ${job.dry_run ? " (dry-run)" : ""}`
            : `${verb} ${job.name} ไม่สำเร็จ`,
          job.status !== "done",
        );
      } catch (e) {
        state.components.poll = setTimeout(tick, 3000);
      }
    };
    tick();
  }

  async function postApiWithSudo(path, payload) {
    try {
      return await api(path, {
        method: "POST",
        body: JSON.stringify(payload),
      });
    } catch (e) {
      if (!e || e.status !== 403 || !e.body || !e.body.needs_sudo_password) throw e;
      const pw = await uiSudoPassword();
      if (pw == null) return null;
      const input = $("sudoPwInput");
      if (input) input.value = "";
      if (!pw) {
        toast("กรุณากรอกรหัส sudo", true);
        return null;
      }
      return await api(path, {
        method: "POST",
        body: JSON.stringify({ ...payload, sudo_password: pw }),
      });
    }
  }

  async function componentApiWithSudo(path, payload) {
    return postApiWithSudo(path, payload);
  }

  // ------------------------------------------------------- Tailscale tab
  function tailscaleJobActive(job) {
    return !!(job && ["queued", "running", "cancelling"].includes(job.status));
  }

  async function loadTailscaleStatus(force = false) {
    if (state.tailscale.busy && !force) return state.tailscale.data;
    state.tailscale.busy = true;
    try {
      const res = await api("/api/tailscale/status");
      state.tailscale.data = res;
      state.tailscale.loaded = true;
      state.tailscale.error = null;
      renderTailscaleStatus();
      return res;
    } catch (e) {
      state.tailscale.error = e.message;
      state.tailscale.loaded = true;
      renderTailscaleStatus();
      return null;
    } finally {
      state.tailscale.busy = false;
    }
  }

  function renderTailscaleStatus() {
    const data = state.tailscale.data || {};
    const info = componentInfo("tailscale") || {};
    const job = data.job || null;
    const jobActive = tailscaleJobActive(job);
    const compJob = state.components.job && state.components.job.component === "tailscale" ? state.components.job : null;
    const compBusy = !!(compJob && ["queued", "running"].includes(compJob.status));
    const installed = !!(data.installed || info.installed);
    const backend = data.backend_state || info.backend_state || "";
    const action = state.tailscale.action || "";

    const badge = $("tailscaleBadge");
    if (!state.tailscale.loaded && !data.installed) {
      setBadge(badge, "—", "");
    } else if (compBusy) {
      setBadge(badge, "กำลังติดตั้ง…", "warn");
    } else if (!installed) {
      setBadge(badge, "ยังไม่ได้ติดตั้ง", "warn");
    } else if (action) {
      setBadge(badge, "กำลังดำเนินการ…", "warn");
    } else if (jobActive) {
      setBadge(badge, job.status === "cancelling" ? "กำลังยกเลิก…" : "กำลังล็อกอิน…", "warn");
    } else if (data.running) {
      setBadge(badge, "เชื่อมต่อแล้ว", "up");
    } else if (data.needs_login) {
      setBadge(badge, "ต้องล็อกอิน", "warn");
    } else if (backend) {
      setBadge(badge, backend, backend === "Stopped" ? "down" : "warn");
    } else if (data.error) {
      setBadge(badge, "อ่านสถานะไม่ได้", "down");
    } else {
      setBadge(badge, "ติดตั้งแล้ว", "warn");
    }

    const meta = $("tailscaleMeta");
    if (meta) {
      const bits = [];
      if (data.version) bits.push(`v${String(data.version).replace(/^v/i, "")}`);
      if (backend) bits.push(backend);
      if (data.hostname) bits.push(data.hostname);
      if (data.ip) bits.push(data.ip);
      bits.push(data.service_active ? "tailscaled active" : "tailscaled inactive");
      meta.textContent = installed ? bits.join(" · ") : (state.tailscale.error || "Tailscale ยังไม่ได้ติดตั้งบนเครื่องนี้");
    }

    const errEl = $("tailscaleError");
    if (errEl) {
      const errMsg = state.tailscale.error || data.error || "";
      errEl.textContent = errMsg;
      errEl.classList.toggle("hidden", !errMsg);
    }

    const installBox = $("tailscaleInstallBox");
    if (installBox) installBox.classList.toggle("hidden", installed);
    const mainBox = $("tailscaleMainBox");
    if (mainBox) mainBox.classList.toggle("hidden", !installed);
    const installBtn = $("tailscaleInstallBtn");
    if (installBtn) {
      installBtn.disabled = compBusy || !!state.tailscale.action;
      installBtn.textContent = compBusy ? "กำลังติดตั้ง…" : "ติดตั้ง Tailscale";
    }
    if (!installed) return;

    const setText = (id, value) => {
      const el = $(id);
      if (el) el.textContent = value == null || value === "" ? "—" : String(value);
    };
    let stateText = backend || "—";
    if (data.running) stateText = "เชื่อมต่อแล้ว (Running)";
    else if (data.needs_login) stateText = "ต้องล็อกอิน (NeedsLogin)";
    else if (jobActive) stateText = "กำลังล็อกอิน…";
    else if (backend === "Stopped") stateText = "ตัดการเชื่อมต่อ (Stopped)";
    setText("tailscaleState", stateText);
    setText("tailscaleBackend", backend || "—");
    const ips = Array.isArray(data.ips) ? data.ips : [];
    setText("tailscaleIp", data.ip || ips[0] || "—");
    setText("tailscaleHostnameValue", data.hostname || "—");
    setText("tailscaleDns", data.dns_name || "—");
    const tn = data.tailnet || {};
    const tailnetBits = [];
    if (tn.name) tailnetBits.push(tn.name);
    else if (tn.magic_dns_suffix) tailnetBits.push(tn.magic_dns_suffix);
    if (tn.name && tn.magic_dns_suffix && tn.magic_dns_suffix !== tn.name) tailnetBits.push(tn.magic_dns_suffix);
    setText("tailscaleTailnet", tailnetBits.join(" · ") || "—");
    const peersTotal = Number(data.peers_total) || 0;
    setText("tailscalePeers", peersTotal ? `${Number(data.peers_online) || 0}/${peersTotal} ออนไลน์` : "—");
    setText("tailscaleVersion", data.version ? `v${String(data.version).replace(/^v/i, "")}` : "—");
    const svcBits = [];
    svcBits.push(data.service_active ? "active" : "inactive");
    svcBits.push(data.service_enabled ? "enabled" : "disabled");
    setText("tailscaleService", `${svcBits[0]} · svc ${svcBits[1]}`);

    const loginUrl = jobActive && job && job.auth_url
      ? job.auth_url
      : (data.auth_url && (data.needs_login || jobActive) ? data.auth_url : "");
    const loginBox = $("tailscaleLoginBox");
    if (loginBox) loginBox.classList.toggle("hidden", !loginUrl);
    const link = $("tailscaleLoginLink");
    if (link) {
      if (loginUrl) {
        link.href = loginUrl;
        link.textContent = loginUrl;
      } else {
        link.href = "#";
        link.textContent = "—";
      }
    }

    const jobBox = $("tailscaleJobBox");
    if (jobBox) jobBox.classList.toggle("hidden", !job);
    if (job) {
      const jcls = job.status === "done" ? "up" : job.status === "error" ? "down" : "warn";
      setBadge($("tailscaleJobBadge"), `${job.status}${job.mode ? ` · ${job.mode}` : ""}`, jcls);
      const pre = $("tailscaleJobLog");
      if (pre) {
        pre.textContent = (job.log || job.output || []).join("\n") || "…";
        pre.scrollTop = pre.scrollHeight;
      }
    }

    const loginBtn = $("tailscaleLoginBtn");
    if (loginBtn) loginBtn.disabled = jobActive || !!action;
    const cancelBtn = $("tailscaleCancelBtn");
    if (cancelBtn) cancelBtn.classList.toggle("hidden", !jobActive);
    const downBtn = $("tailscaleDownBtn");
    if (downBtn) downBtn.disabled = !!action || jobActive || !backend || backend === "Stopped" || backend === "NoState";
    const logoutBtn = $("tailscaleLogoutBtn");
    if (logoutBtn) logoutBtn.disabled = !!action || jobActive || !backend || backend === "NoState";
  }

  async function tailscaleLoginSubmit(e) {
    if (e) e.preventDefault();
    if (state.tailscale.action) return;
    const authkey = (($("tailscaleAuthKey") && $("tailscaleAuthKey").value) || "").trim();
    const hostname = (($("tailscaleHostname") && $("tailscaleHostname").value) || "").trim();
    const ssh = !!($("tailscaleSsh") && $("tailscaleSsh").checked);
    const accept_routes = !!($("tailscaleAcceptRoutes") && $("tailscaleAcceptRoutes").checked);
    state.tailscale.action = "login";
    renderTailscaleStatus();
    try {
      const res = await postApiWithSudo("/api/tailscale/login", { authkey, hostname, ssh, accept_routes });
      if (!res) return;
      const keyEl = $("tailscaleAuthKey");
      if (keyEl) keyEl.value = "";
      if (res.status) {
        state.tailscale.data = res.status;
        if (res.job) state.tailscale.data.job = res.job;
        state.tailscale.loaded = true;
        state.tailscale.error = null;
      }
      toast("เริ่มล็อกอิน Tailscale แล้ว");
      await loadTailscaleStatus(true);
    } catch (err) {
      toast(`เริ่มล็อกอิน Tailscale ไม่สำเร็จ: ${err.message}`, true);
      await loadTailscaleStatus(true);
    } finally {
      state.tailscale.action = "";
      renderTailscaleStatus();
    }
  }

  async function tailscaleCancelLogin() {
    if (state.tailscale.action) return;
    state.tailscale.action = "cancel";
    renderTailscaleStatus();
    try {
      const res = await api("/api/tailscale/cancel", { method: "POST", body: JSON.stringify({}) });
      if (res && res.job && state.tailscale.data) state.tailscale.data.job = res.job;
      toast("ยกเลิกการล็อกอิน Tailscale แล้ว");
      await loadTailscaleStatus(true);
    } catch (e) {
      toast(`ยกเลิกการล็อกอินไม่สำเร็จ: ${e.message}`, true);
      await loadTailscaleStatus(true);
    } finally {
      state.tailscale.action = "";
      renderTailscaleStatus();
    }
  }

  async function tailscaleAction(action) {
    if (state.tailscale.action) return;
    const isLogout = action === "logout";
    const ok = await uiConfirm({
      title: isLogout ? "ออกจาก Tailscale (logout)?" : "ตัดการเชื่อมต่อ Tailscale?",
      message: isLogout
        ? "ออกจาก tailnet และยกเลิกการเชื่อมต่อของเครื่องนี้ — ต้องล็อกอินใหม่จึงจะเชื่อมต่ออีกครั้ง"
        : "ตัดการเชื่อมต่อจาก tailnet ชั่วคราว — การตั้งค่าและคีย์ของเครื่องยังอยู่",
      detail: "ระบบจะยกเลิกงานล็อกอินที่ค้างอยู่ก่อน (ถ้ามี)",
      confirmText: isLogout ? "ออกจากระบบ" : "ตัดการเชื่อมต่อ",
      danger: true,
    });
    if (!ok) return;
    state.tailscale.action = action;
    renderTailscaleStatus();
    try {
      const res = await postApiWithSudo(`/api/tailscale/${action}`, { confirm: true });
      if (!res) return;
      state.tailscale.data = res;
      state.tailscale.loaded = true;
      state.tailscale.error = null;
      toast(isLogout ? "ออกจาก Tailscale แล้ว" : "ตัดการเชื่อมต่อ Tailscale แล้ว");
      await Promise.allSettled([loadTailscaleStatus(true), loadComponents(true)]);
    } catch (e) {
      toast(`${isLogout ? "ออกจาก Tailscale" : "ตัดการเชื่อมต่อ"} ไม่สำเร็จ: ${e.message}`, true);
      await loadTailscaleStatus(true);
    } finally {
      state.tailscale.action = "";
      renderTailscaleStatus();
    }
  }

  function tailscaleCopyLoginUrl() {
    const link = $("tailscaleLoginLink");
    const url = link ? (link.textContent || "").trim() : "";
    if (!url || url === "—") return;
    copyText(url);
  }

  // ------------------------------------------------------- MCP tab
  async function loadMcpStatus(force = false) {
    if (state.mcp.busy && !force) return state.mcp.data;
    state.mcp.busy = true;
    try {
      const res = await api("/api/mcp/status");
      state.mcp.data = res;
      state.mcp.loaded = true;
      state.mcp.error = null;
      renderMcpStatus();
      return res;
    } catch (e) {
      state.mcp.error = e.message;
      state.mcp.loaded = true;
      renderMcpStatus();
      return null;
    } finally {
      state.mcp.busy = false;
    }
  }

  function renderMcpStatus() {
    const data = state.mcp.data || {};
    const busy = !!state.mcp.busy || !!state.mcp.saving;
    const enabled = !!data.enabled;
    const allowTailscale = !!data.allow_tailscale;
    const badge = $("mcpBadge");
    if (!state.mcp.loaded && !state.mcp.data) setBadge(badge, "—", "");
    else if (state.mcp.error) setBadge(badge, "โหลดไม่ได้", "down");
    else if (state.mcp.saving) setBadge(badge, "กำลังบันทึก…", "warn");
    else if (enabled) setBadge(badge, "เปิดใช้งาน", "up");
    else setBadge(badge, "ปิดใช้งาน", "warn");

    const meta = $("mcpMeta");
    if (meta) {
      if (state.mcp.error) meta.textContent = state.mcp.error;
      else if (!state.mcp.data) meta.textContent = "กำลังโหลดสถานะ MCP…";
      else {
        const bits = ["read-only", allowTailscale ? "localhost + Tailscale" : "localhost"];
        if (data.token_source) bits.push(`token: ${data.token_source}`);
        if (data.dashboard_url) bits.push(String(data.dashboard_url));
        meta.textContent = bits.join(" · ");
      }
    }
    const errEl = $("mcpError");
    if (errEl) {
      const msg = state.mcp.error || "";
      errEl.textContent = msg;
      errEl.classList.toggle("hidden", !msg);
    }

    const enabledToggle = $("mcpEnabledToggle");
    if (enabledToggle) {
      enabledToggle.checked = enabled;
      enabledToggle.disabled = busy;
    }
    const tsToggle = $("mcpTailscaleToggle");
    if (tsToggle) {
      tsToggle.checked = allowTailscale;
      tsToggle.disabled = busy;
    }
    const saveBtn = $("mcpSaveBtn");
    if (saveBtn) {
      saveBtn.disabled = busy;
      saveBtn.textContent = state.mcp.saving ? "กำลังบันทึก…" : "บันทึกการตั้งค่า MCP";
    }

    const setText = (id, value) => {
      const el = $(id);
      if (el) el.textContent = value == null || value === "" ? "—" : String(value);
    };
    setText("mcpState", data.enabled == null ? "—" : (enabled ? "เปิดใช้งาน" : "ปิดใช้งาน"));
    setText("mcpTokenSource", data.token_source || "—");
    setText("mcpTokenFile", data.token_file || "—");
    setText("mcpConfigFile", data.config_file || "—");
    setText("mcpServerScript", data.server_script || "—");

    const tokenInput = $("mcpTokenValue");
    if (tokenInput) {
      tokenInput.value = data.token || "";
      tokenInput.type = state.mcp.showToken ? "text" : "password";
    }
    const toggleTokenBtn = $("mcpToggleTokenBtn");
    if (toggleTokenBtn) toggleTokenBtn.textContent = state.mcp.showToken ? "ซ่อน" : "แสดง";
    const copyTokenBtn = $("mcpCopyTokenBtn");
    if (copyTokenBtn) copyTokenBtn.disabled = !data.token;

    const cfgPre = $("mcpClientConfig");
    if (cfgPre) {
      cfgPre.textContent =
        data.client_config_json ||
        (data.client_config ? JSON.stringify(data.client_config, null, 2) : "—");
    }
    const copyCfgBtn = $("mcpCopyConfigBtn");
    if (copyCfgBtn) copyCfgBtn.disabled = !data.client_config_json && !data.client_config;

    const fillList = (id, items) => {
      const list = $(id);
      if (!list) return;
      list.textContent = "";
      for (const item of (Array.isArray(items) ? items : [])) {
        const li = document.createElement("li");
        li.textContent = String(item);
        list.appendChild(li);
      }
      if (!list.children.length) {
        const li = document.createElement("li");
        li.textContent = "—";
        list.appendChild(li);
      }
    };
    fillList("mcpToolsList", data.tools);
    fillList("mcpReadPathsList", data.read_paths);
  }

  async function saveMcpConfig() {
    if (state.mcp.saving) return;
    const enabled = !!($("mcpEnabledToggle") && $("mcpEnabledToggle").checked);
    const allow_tailscale = !!($("mcpTailscaleToggle") && $("mcpTailscaleToggle").checked);
    state.mcp.saving = true;
    renderMcpStatus();
    try {
      const res = await api("/api/mcp/config", {
        method: "POST",
        body: JSON.stringify({ enabled, allow_tailscale }),
      });
      state.mcp.data = res;
      state.mcp.loaded = true;
      state.mcp.error = null;
      toast("บันทึกการตั้งค่า MCP แล้ว");
    } catch (e) {
      toast(`บันทึกการตั้งค่า MCP ไม่สำเร็จ: ${e.message}`, true);
    } finally {
      state.mcp.saving = false;
      renderMcpStatus();
    }
  }

  function mcpCopyToken() {
    const token = (state.mcp.data && state.mcp.data.token) || "";
    if (token) copyText(token);
  }

  function mcpCopyConfig() {
    const data = state.mcp.data || {};
    const text =
      data.client_config_json ||
      (data.client_config ? JSON.stringify(data.client_config, null, 2) : "");
    if (text) copyText(text);
  }

  async function startComponentInstall(cid) {
    const info = componentInfo(cid) || {};
    const isStrata = cid === "strata";
    const label = isStrata ? "Strata Terminal" : (info.name || cid);
    const dry = !!($("componentsDryRun") && $("componentsDryRun").checked);
    const ok = await uiConfirm({
      title: `ติดตั้ง ${label}?`,
      message: dry
        ? "โหมด dry-run: ตรวจสอบคำสั่งติดตั้งและแสดงผล โดยไม่เปลี่ยนเครื่อง"
        : (isStrata
            ? "ติดตั้งไปที่ ~/.local/bin/strata"
            : "ติดตั้งเฉพาะคอมโพเนนต์ที่เลือกบนเครื่องนี้"),
      detail: dry || isStrata
        ? undefined
        : "ต้องมีสิทธิ์ root — ระบบจะขอรหัส sudo ครั้งเดียวหากไม่ได้ตั้ง sudo แบบไม่ถามรหัสผ่าน",
      confirmText: dry ? "เริ่ม dry-run" : "ติดตั้ง",
      danger: false,
    });
    if (!ok) return;
    try {
      const res = await componentApiWithSudo("/api/components/install", {
        component: cid,
        confirm: true,
        dry_run: dry,
      });
      if (!res) return;
      state.components.job = res.job;
      renderComponentsJob(res.job);
      renderComponentsPanel();
      pollComponentJob(res.job.id);
      toast(`เริ่มติดตั้ง ${label}${dry ? " (dry-run)" : ""}…`);
    } catch (e) {
      toast(`เริ่มติดตั้งไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function startComponentUpdate(cid) {
    const info = componentInfo(cid) || {};
    const up = componentUpdateInfo(cid) || {};
    const isStrata = cid === "strata";
    const isLlamaSwap = cid === "llama_swap";
    const label = isStrata ? "Strata Terminal" : (info.name || cid);
    const dry = !!($("componentsDryRun") && $("componentsDryRun").checked);
    const from = up.current || info.version || "";
    const to = up.update_available ? (up.latest || "") : "";
    const verHint = from && to ? ` (${from} → ${to})` : "";
    const ok = await uiConfirm({
      title: `อัปเดต ${label}${verHint}?`,
      message: dry
        ? "โหมด dry-run: ตรวจสอบคำสั่งอัปเดตและแสดงผล โดยไม่เปลี่ยนเครื่อง"
        : (isStrata
            ? "อัปเดต Strata engine/components โดยไม่โหลดโมเดลอัตโนมัติ"
            : (isLlamaSwap
                ? "อัปเดต llama-swap binary เป็นเวอร์ชันล่าสุดแล้ว restart บริการ — โมเดลที่โหลดอยู่จะถูก restart"
                : "อัปเดตคอมโพเนนต์นี้เป็นเวอร์ชันล่าสุด — ข้อมูล/การตั้งค่าเดิมถูกเก็บไว้")),
      detail: dry
        ? (isStrata ? "ไม่มีการดาวน์โหลด/โหลดโมเดล" : undefined)
        : (isStrata
            ? undefined
            : (isLlamaSwap
                ? "ต้องมีสิทธิ์ root — ระบบจะดาวน์โหลด release ล่าสุด ตรวจ checksum และ rollback อัตโนมัติหากบริการไม่ตอบสนอง"
                : "ต้องมีสิทธิ์ root — ระบบจะขอรหัส sudo ครั้งเดียวหากไม่ได้ตั้ง sudo แบบไม่ถามรหัสผ่าน")),
      confirmText: dry ? "เริ่ม dry-run" : "อัปเดต",
      danger: false,
    });
    if (!ok) return;
    try {
      const res = await componentApiWithSudo("/api/components/update", {
        component: cid,
        confirm: true,
        dry_run: dry,
      });
      if (!res) return;
      state.components.job = res.job;
      renderComponentsJob(res.job);
      renderComponentsPanel();
      pollComponentJob(res.job.id);
      toast(`เริ่มอัปเดต ${label}${dry ? " (dry-run)" : ""}…`);
    } catch (e) {
      toast(`เริ่มอัปเดตไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function startComponentUninstall(cid) {
    const info = componentInfo(cid) || {};
    const isStrata = cid === "strata";
    const label = isStrata ? "Strata Terminal" : (info.name || cid);
    const dry = !!($("componentsDryRun") && $("componentsDryRun").checked);
    const describe = {
      ollama: "ปิด/ลบ service และแพ็กเกจ Ollama — ไฟล์โมเดลจะถูกเก็บไว้",
      openwebui: "ลบ container open-webui — volume ข้อมูล open-webui จะถูกเก็บไว้",
      comfyui: "ปิด service และลบโฟลเดอร์ ComfyUI (COMFYUI_DIR) รวมถึง unit ของผู้ใช้",
      openrgb: "ปิด service และลบแพ็กเกจ OpenRGB (การ์ด RGB จะถูกซ่อนในหน้าเว็บ)",
      strata: "ลบ Strata CLI และโฟลเดอร์ข้อมูล/config ของ Strata — หยุดเฉพาะโปรเซสที่ Dashboard ดูแล",
      tailscale: "ปิด service และลบแพ็กเกจ Tailscale — สถานะเครื่องใน /var/lib/tailscale จะถูกเก็บไว้",
      cloudflare: "ปิด service และลบแพ็กเกจ cloudflared — ไฟล์ตั้งค่า/โทเคนใน /etc/cloudflared จะถูกเก็บไว้",
    };
    const ok = await uiConfirm({
      title: `ลบ ${label}?`,
      message: dry
        ? "โหมด dry-run: ตรวจสอบคำสั่งลบและแสดงผล โดยไม่เปลี่ยนเครื่อง"
        : (describe[cid] || "ถอนการติดตั้งคอมโพเนนต์นี้ออกจากเครื่อง"),
      detail: dry || isStrata
        ? undefined
        : "ต้องมีสิทธิ์ root — ระบบจะขอรหัส sudo ครั้งเดียวหากไม่ได้ตั้ง sudo แบบไม่ถามรหัสผ่าน",
      confirmText: dry ? "เริ่ม dry-run" : "ลบ",
      danger: true,
    });
    if (!ok) return;
    try {
      const res = await componentApiWithSudo("/api/components/uninstall", {
        component: cid,
        confirm: true,
        dry_run: dry,
      });
      if (!res) return;
      state.components.job = res.job;
      renderComponentsJob(res.job);
      renderComponentsPanel();
      pollComponentJob(res.job.id);
      toast(`เริ่มลบ ${label}${dry ? " (dry-run)" : ""}…`);
    } catch (e) {
      toast(`เริ่มลบไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function saveCloudflareToken() {
    if (state.components.cloudflareTokenBusy) return;
    const input = $("cloudflareTokenInput");
    const token = (input ? input.value : "").trim();
    if (!token) {
      toast("กรุณาวาง Cloudflare tunnel token", true);
      return;
    }
    state.components.cloudflareTokenBusy = true;
    renderComponentsPanel();
    try {
      const res = await componentApiWithSudo("/api/components/cloudflare/token", { token });
      if (!res) return;
      if (input) input.value = "";
      if (res.component) {
        state.components.data = { ...(state.components.data || {}), cloudflare: res.component };
      }
      toast(res.message || "บันทึก Cloudflare tunnel token แล้ว");
      await loadComponents(true);
    } catch (e) {
      toast(`บันทึก Cloudflare tunnel token ไม่สำเร็จ: ${e.message}`, true);
      await loadComponents(true);
    } finally {
      state.components.cloudflareTokenBusy = false;
      renderComponentsPanel();
    }
  }

  // ------------------------------------------------------- Strata setup flow
  function strataFlowInfo() {
    const comp = componentInfo("strata");
    const live = state.strataFlow.data;
    if (!comp && !live) return {};
    return { ...(comp || {}), ...(live || {}) };
  }

  function renderStrataModelSelect(installed, jobActive) {
    const sel = $("strataModelSelect");
    if (!sel) return;
    const prev = sel.value;
    const llms = (state.models || []).filter((m) => m.type !== "embedding");
    sel.textContent = "";
    if (!llms.length) {
      const o = document.createElement("option");
      o.value = "";
      o.textContent = "ยังไม่มีโมเดลใน registry";
      sel.appendChild(o);
      sel.disabled = true;
      return;
    }
    const loaded = llms.filter((m) => (m.loaded_instances || []).length);
    const rest = llms.filter((m) => !(m.loaded_instances || []).length);
    const addGroup = (items, label) => {
      if (!items.length) return;
      const group = document.createElement("optgroup");
      group.label = label;
      for (const m of items) {
        const opt = document.createElement("option");
        opt.value = m.key;
        opt.textContent = `${m.display_name || m.key}${m.quantization?.name ? ` · ${m.quantization.name}` : ""}`;
        group.appendChild(opt);
      }
      sel.appendChild(group);
    };
    addGroup(loaded, "Loaded");
    addGroup(rest, "Available (JIT load)");
    const info = strataFlowInfo();
    if (prev && [...sel.options].some((o) => o.value === prev)) sel.value = prev;
    else if (info.model && [...sel.options].some((o) => o.value === info.model)) sel.value = info.model;
    else if (loaded.length) sel.value = loaded[0].key;
    else sel.value = rest[0].key;
    sel.disabled = !installed || jobActive;
  }

  function renderStrataFlow() {
    const badge = $("strataFlowBadge");
    if (!badge) return;
    const info = strataFlowInfo();
    const hasInfo = !!state.components.loaded || !!state.strataFlow.data;
    const meta = $("strataFlowMeta");
    const errorEl = $("strataFlowError");
    const installHint = $("strataInstallHint");
    const installBtn = $("strataInstallBtn");
    const loadHint = $("strataLoadHint");
    const loadBtn = $("strataLoadBtn");
    const stopBtn = $("strataStopBtn");
    const job = state.components.job;
    const jobForStrata = !!(job && job.component === "strata");
    const jobActive = jobForStrata && ["queued", "running"].includes(job.status);
    const jobFailed = jobForStrata && job.status === "error";
    const busy = jobActive || !!state.components.busy || !!state.strataFlow.busy;

    if (!hasInfo) {
      setBadge(badge, "กำลังโหลด…", "warn");
      if (meta) meta.textContent = "กำลังโหลดสถานะ Strata…";
      if (errorEl) { errorEl.textContent = ""; errorEl.classList.add("hidden"); }
      if (installHint) installHint.textContent = "กำลังตรวจสอบสถานะ Strata…";
      if (installBtn) installBtn.disabled = true;
      if (loadHint) loadHint.textContent = "";
      if (loadBtn) loadBtn.disabled = true;
      if (stopBtn) stopBtn.classList.add("hidden");
      renderStrataModelSelect(false, false);
      return;
    }

    const installed = !!info.installed;
    const running = !!info.running;
    const external = !!info.external;
    const managed = !!info.managed;

    if (jobActive) {
      const label = job.action === "uninstall" ? "กำลังลบ…" : job.action === "update" ? "กำลังอัปเดต…" : "กำลังติดตั้ง…";
      setBadge(badge, label, "warn");
    } else if (state.strataFlow.error) {
      setBadge(badge, "โหลดไม่ได้", "down");
    } else if (!installed) {
      setBadge(badge, "ยังไม่ได้ติดตั้ง", "warn");
    } else {
      setBadge(badge, running ? "ทำงานอยู่" : "หยุดอยู่", running ? "up" : "warn");
    }

    if (meta) {
      const bits = [];
      if (info.version) bits.push(String(info.version));
      if (info.state && !["stopped", "running"].includes(String(info.state))) bits.push(String(info.state));
      if (info.port != null) bits.push(`port ${info.port}`);
      if (info.url) bits.push(String(info.url));
      if (info.fallback_port != null) bits.push(`fallback ${info.fallback_port}`);
      if (info.pid != null) bits.push(`PID ${info.pid}`);
      if (info.model) bits.push(`model ${info.model}`);
      if (info.context_length != null) bits.push(`ctx ${fmtNum(info.context_length)}`);
      if (external) bits.push("external");
      else if (managed) bits.push("managed");
      if (jobActive) bits.push(`job ${job.action || "install"} · ${job.status}${job.dry_run ? " · dry-run" : ""}`);
      if (!bits.length) bits.push("~/.local/bin/strata");
      meta.textContent = bits.join(" · ");
    }

    if (errorEl) {
      const errBits = [];
      if (state.strataFlow.error) errBits.push(state.strataFlow.error);
      if (info.error) errBits.push(String(info.error));
      if (info.profile_error) errBits.push(String(info.profile_error));
      if (jobFailed) {
        const tail = (job.output || []).slice(-3).join(" · ");
        errBits.push(tail || "งานคอมโพเนนต์ไม่สำเร็จ");
      }
      const text = [...new Set(errBits.filter(Boolean))].join(" · ");
      errorEl.textContent = text;
      errorEl.classList.toggle("hidden", !text);
    }

    if (installHint) {
      if (jobActive) installHint.textContent = "กำลังดำเนินการกับคอมโพเนนต์ Strata…";
      else if (installed) installHint.textContent = "ติดตั้งแล้ว — เลือกโมเดลด้านล่างเพื่อโหลดผ่าน Strata";
      else installHint.textContent = "ยังไม่ได้ติดตั้ง Strata — ติดตั้งเพื่อใช้ backend แยกพอร์ต";
    }
    if (installBtn) {
      installBtn.classList.toggle("hidden", installed || jobActive);
      installBtn.disabled = busy;
    }
    if (loadHint) {
      if (!installed) loadHint.textContent = "ต้องติดตั้ง Strata ก่อนจึงจะโหลดโมเดลผ่าน Strata ได้";
      else if (running) loadHint.textContent = "Strata กำลังทำงานอยู่ — โมเดลพร้อมใช้งานผ่าน backend นี้";
      else if (external) loadHint.textContent = "ตรวจพบ Strata ภายนอก — Dashboard จะไม่หยุดหรือแก้ไขโปรเซสนี้";
      else loadHint.textContent = "พร้อมโหลด — ระบบตั้ง backend เป็น Strata ให้โมเดลที่เลือกแล้วเริ่มเซิร์ฟเวอร์แยกพอร์ต";
    }
    const hasModels = (state.models || []).some((m) => m.type !== "embedding");
    if (loadBtn) loadBtn.disabled = !installed || jobActive || !hasModels;
    if (stopBtn) {
      stopBtn.classList.toggle("hidden", !(installed && running && managed && !external));
      stopBtn.disabled = jobActive || !!state.strataFlow.busy;
    }
    renderStrataModelSelect(installed, jobActive);
  }

  async function loadStrataFlow(force = false) {
    const now = Date.now();
    if (!force && state.strataFlow.data && now - state.strataFlow.loadedAt < 5000) {
      renderStrataFlow();
      return state.strataFlow.data;
    }
    if (state.strataFlow.busy) return state.strataFlow.data;
    state.strataFlow.busy = true;
    try {
      const res = await api("/api/strata/status");
      state.strataFlow.data = res;
      state.strataFlow.error = null;
      state.strataFlow.loadedAt = Date.now();
      return res;
    } catch (e) {
      state.strataFlow.error = e.message;
      return null;
    } finally {
      state.strataFlow.busy = false;
      renderStrataFlow();
    }
  }

  async function loadModelViaStrata() {
    const sel = $("strataModelSelect");
    const model = sel ? sel.value : "";
    const info = strataFlowInfo();
    if (!info.installed) {
      toast("ยังไม่ได้ติดตั้ง Strata — กดติดตั้งก่อน", true);
      return;
    }
    if (!model) {
      toast("เลือกโมเดลก่อนโหลดผ่าน Strata", true);
      return;
    }
    const btn = $("strataLoadBtn");
    if (btn) btn.disabled = true;
    try {
      const saved = await api("/api/model-settings", {
        method: "POST",
        body: JSON.stringify({ model, backend: "strata" }),
      });
      if (saved && saved.backend && saved.backend !== "strata") {
        throw new Error("บันทึก backend เป็น Strata ไม่สำเร็จ");
      }
      const res = await api("/api/load", {
        method: "POST",
        body: JSON.stringify({ model }),
      });
      const portBits = res.port != null ? ` · port ${res.port}` : "";
      toast(`โหลด ${model} ผ่าน Strata แล้ว${portBits}`);
      await Promise.allSettled([refreshStatus(), refreshModels(), loadStrataFlow(true)]);
    } catch (e) {
      toast(`โหลดผ่าน Strata ไม่สำเร็จ: ${e.message}`, true);
      await loadStrataFlow(true);
    } finally {
      renderStrataFlow();
    }
  }

  async function stopStrataFromFlow() {
    const info = strataFlowInfo();
    if (!info.running) return;
    const ok = await uiConfirm({
      title: "หยุด Strata?",
      message: "หยุดเฉพาะ Strata ที่ Dashboard ดูแลอยู่ — โมเดลใน llama-swap และ Strata ภายนอกจะไม่ถูกแตะ",
      confirmText: "หยุด Strata",
      danger: true,
    });
    if (!ok) return;
    try {
      const res = await api("/api/strata/stop", {
        method: "POST",
        body: JSON.stringify({ all: true }),
      });
      const msg = res.stopped
        ? "หยุด Strata แล้ว"
        : (res.note || (res.already_stopped ? "Strata หยุดอยู่แล้ว" : "ข้ามการหยุด Strata"));
      toast(msg, !res.ok);
      await Promise.allSettled([refreshStatus(), refreshModels(), loadStrataFlow(true)]);
    } catch (e) {
      toast(`หยุด Strata ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  function renderListBadges(box, rows) {
    if (!box) return;
    box.textContent = "";
    for (const row of rows) {
      const item = document.createElement("div");
      item.className = "list-badge-row";
      const label = document.createElement("span");
      label.className = "list-badge-label";
      label.textContent = row.label || "—";
      if (row.title) label.title = row.title;
      const badge = document.createElement("span");
      badge.className = `badge ${row.cls || ""}`.trim();
      badge.textContent = row.value || "—";
      item.append(label, badge);
      box.appendChild(item);
    }
  }

  async function loadSetupStatus() {
    try {
      const [s, t] = await Promise.all([
        api("/api/setup/status"),
        api("/api/settings/2fa").catch(() => ({ ok: false, enabled: false })),
      ]);
      const required = !!s.required;
      const require2fa = !!s.require_2fa;
      const canSkip2fa = s.can_skip !== false;
      const wizardCard = $("setupWizardCard");
      if (wizardCard) wizardCard.classList.toggle("hidden", !required);
      const step = s.step || (required ? "account" : "done");
      const accountDone = !s.first_run;
      const setupDone = step === "done";
      const pending2fa = step === "totp";
      const totpEnabled = !!t.enabled;
      const totpChoiceMade = totpEnabled || setupDone;

      setBadge($("setupWizardBadge"), required ? "ยังตั้งค่าไม่ครบ" : "ตั้งค่าครบแล้ว", required ? "warn" : "up");
      setBadge($("setupAccountBadge"), accountDone ? "เสร็จ" : "ต้องทำ", accountDone ? "up" : "warn");
      const acc = $("setupAccountState");
      if (acc) acc.textContent = accountDone ? `ผู้ใช้ ${s.username || "admin"} พร้อมใช้งาน` : "ยังไม่ได้สร้างบัญชีแอดมิน";
      const totpBadge = totpEnabled
        ? "เปิดใช้งาน"
        : pending2fa
          ? "ค้างอยู่"
          : (require2fa && accountDone)
            ? "ยังไม่พร้อม"
            : setupDone
              ? "ไม่บังคับ"
              : "รอ";
      const totpBadgeCls = totpEnabled
        ? "up"
        : pending2fa
          ? "warn"
          : (require2fa && accountDone)
            ? "down"
            : "";
      setBadge($("setupTotpBadge"), totpBadge, totpBadgeCls);
      const totp = $("setupTotpState");
      if (totp) {
        totp.textContent = totpEnabled
          ? "ผูกแอป Authenticator แล้ว"
          : pending2fa
            ? (canSkip2fa ? "กำลังตั้งค่า 2FA — สแกน QR หรือข้ามได้" : "ต้องสแกน QR และยืนยันรหัส 6 หลัก")
            : setupDone
              ? "ไม่ได้เปิดใช้ (ไม่บังคับ) — เปิดภายหลังได้ที่หน้าตั้งค่าความปลอดภัย"
              : require2fa
                ? "ต้องตั้งค่าหลังสร้างบัญชี"
                : "ไม่บังคับ — จะเปิดตอนสร้างบัญชีหรือภายหลังก็ได้";
      }
      setBadge($("setupDoneBadge"), required ? "ยังไม่พร้อม" : "พร้อมใช้งาน", required ? "down" : "up");
      const done = $("setupDoneState");
      if (done) done.textContent = required ? "ตั้งค่าให้ครบก่อนเข้าแดชบอร์ด" : "เข้าใช้งานแดชบอร์ดได้";

      const link = $("setupWizardLink");
      if (link) link.textContent = required ? "เปิด Setup Wizard" : "เปิด Setup Wizard (ตั้งค่าแล้ว)";
      [["setupStep1", accountDone], ["setupStep2", totpChoiceMade], ["setupStep3", !required]].forEach(([id, ok]) => {
        const el = $(id);
        if (el) el.classList.toggle("done", ok);
      });
    } catch (e) {
      setBadge($("setupWizardBadge"), `โหลดไม่ได้: ${e.message}`, "down");
      setBadge($("setupAccountBadge"), "โหลดไม่ได้", "down");
      setBadge($("setupTotpBadge"), "โหลดไม่ได้", "down");
      setBadge($("setupDoneBadge"), "โหลดไม่ได้", "down");
      for (const id of ["setupAccountState", "setupTotpState", "setupDoneState"]) {
        const el = $(id);
        if (el) el.textContent = "ตรวจสอบสถานะไม่ได้";
      }
    }
  }

  async function loadSystemSettings() {
    try {
      const res = await api("/api/settings/system");
      setBadge($("bootTarget"), `boot: ${res.boot_target || "?"}`, "up");
      $("pathsPre").textContent = JSON.stringify(res.paths || {}, null, 2);
      const box = $("servicesList");
      box.textContent = "";
      for (const [name, s] of Object.entries(res.services || {})) {
        const row = document.createElement("div");
        row.className = "service-row";
        const label = document.createElement("span");
        label.textContent = name;
        const badges = document.createElement("span");
        badges.className = "badges";
        const act = document.createElement("span");
        act.className = `badge ${s.active ? "up" : "down"}`;
        act.textContent = s.active ? "active" : "inactive";
        const en = document.createElement("span");
        en.className = `badge ${s.enabled ? "up" : "warn"}`;
        en.textContent = s.enabled ? "enabled" : "disabled";
        badges.append(act, en);
        row.append(label, badges);
        box.append(row);
      }
      const rgbOff = (res.services || {})["rgb-off"];
      setBadge(
        $("rgbBootStatus"),
        rgbOff?.enabled ? "ปิดไฟอัตโนมัติตอนบูต: เปิด" : "ยังไม่ตั้งปิดตอนบูต",
        rgbOff?.enabled ? "up" : "warn"
      );
    } catch (e) {
      $("servicesList").textContent = `โหลดไม่ได้: ${e.message}`;
    }
  }

  // Multi-tab web terminal (up to 3 independent PTY sessions)
  let _termInit = false;

  function _termActive() {
    const st = state.terminal;
    return st.tabs.find((t) => t.id === st.activeId) || null;
  }

  function termMsg(text) {
    const m = $("termMsg");
    if (m) m.textContent = text || "";
  }

  function _termUpdateUi() {
    const st = state.terminal;
    const tab = _termActive();
    const badge = $("termStatus");
    if (!tab) {
      setBadge(badge, "ยังไม่เชื่อมต่อ", "down");
    } else if (tab.connected) {
      setBadge(badge, `${tab.label} · เชื่อมต่ออยู่`, "up");
    } else {
      setBadge(badge, `${tab.label} · ไม่ได้เชื่อมต่อ`, "down");
    }
    if ($("termConnect")) $("termConnect").disabled = !tab || !!tab.ws;
    if ($("termDisconnect")) $("termDisconnect").disabled = !tab || !tab.ws;
    if ($("termCloseTab")) $("termCloseTab").disabled = !tab;
    if ($("termNewTab")) $("termNewTab").disabled = st.tabs.length >= 3;
  }

  function _termRenderTabs() {
    const strip = $("termTabs");
    const st = state.terminal;
    if (!strip) return;
    strip.textContent = "";
    strip.classList.toggle("hidden", !st.tabs.length);
    for (const tab of st.tabs) {
      const wrap = document.createElement("div");
      wrap.className = `term-tab${tab.id === st.activeId ? " active" : ""}`;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "term-tab-btn";
      btn.dataset.id = tab.id;
      const dot = document.createElement("span");
      dot.className = `term-dot ${tab.connected ? "up" : "down"}`;
      const label = document.createElement("span");
      label.textContent = tab.label;
      btn.append(dot, label);
      btn.addEventListener("click", () => _termSelectTab(tab.id));
      const close = document.createElement("button");
      close.type = "button";
      close.className = "term-tab-close";
      close.textContent = "✕";
      close.title = "ปิด tab นี้";
      close.addEventListener("click", (ev) => {
        ev.stopPropagation();
        _termCloseTab(tab.id);
      });
      wrap.append(btn, close);
      strip.appendChild(wrap);
    }
    _termUpdateUi();
  }

  function _termSelectTab(id, skipFit = false) {
    const st = state.terminal;
    const tab = st.tabs.find((t) => t.id === id);
    if (!tab) return;
    st.activeId = id;
    for (const t of st.tabs) {
      if (t.pane) t.pane.classList.toggle("active", t.id === id);
    }
    _termRenderTabs();
    if (!skipFit) {
      setTimeout(() => {
        try { tab.fit?.fit(); tab.term?.focus(); } catch {}
      }, 50);
    }
    if (tab.connected) termMsg("เชื่อมต่อแล้ว — พิมพ์คำสั่งได้เลย (Ctrl+C หยุดโปรเซส, exit ออกจากเชลล์)");
    else if (tab.closedReason) termMsg(tab.closedReason);
    else termMsg("กด “เชื่อมต่อ” เพื่อเปิดเชลล์ใหม่ใน tab นี้ (เปิดได้สูงสุด 3 tab)");
  }

  function _termCreateTab(connectNow = false) {
    const st = state.terminal;
    if (typeof Terminal === "undefined") {
      termMsg("โหลดตัวแสดง Terminal ไม่สำเร็จ — ตรวจว่าไฟล์ /static/vendor/xterm.min.js โหลดได้");
      return null;
    }
    if (st.tabs.length >= 3) {
      toast("เปิด Terminal ได้สูงสุด 3 tab พร้อมกัน", true);
      return null;
    }
    st.seq += 1;
    const id = `term-${st.seq}`;
    const pane = document.createElement("div");
    pane.className = "term-pane";
    pane.dataset.tabId = id;
    $("terminalBox").appendChild(pane);
    const term = new Terminal({
      cursorBlink: true,
      fontSize: 14,
      fontFamily: "'JetBrains Mono', ui-monospace, monospace",
      theme: { background: "#0b0d10", foreground: "#e5e7eb", cursor: "#e5e7eb" },
      allowProposedApi: true,
    });
    const fit = typeof FitAddon !== "undefined" ? new FitAddon.FitAddon() : null;
    if (fit) term.loadAddon(fit);
    term.open(pane);
    const tab = {
      id,
      label: `Tab ${st.seq}`,
      sid: null,
      ws: null,
      term,
      fit,
      pane,
      connected: false,
      closing: false,
      closedReason: "",
    };
    term.onData((data) => {
      if (tab.ws && tab.ws.readyState === 1) tab.ws.send(data);
    });
    term.onResize(({ cols, rows }) => {
      if (tab.ws && tab.ws.readyState === 1) {
        tab.ws.send("\x01" + JSON.stringify({ type: "resize", cols, rows }));
      }
    });
    st.tabs.push(tab);
    _termSelectTab(id, true);
    setTimeout(() => {
      try {
        if (st.activeId === id) { tab.fit?.fit(); tab.term?.focus(); }
      } catch {}
    }, 80);
    if (connectNow) connectTerminal();
    return tab;
  }

  function initTerminal() {
    if (!_termInit) {
      _termInit = true;
      if (typeof Terminal === "undefined") {
        termMsg("โหลดตัวแสดง Terminal ไม่สำเร็จ — ตรวจว่าไฟล์ /static/vendor/xterm.min.js โหลดได้");
        return;
      }
      window.addEventListener("resize", () => {
        const tab = _termActive();
        if (state.activeTab === "terminal" && tab) {
          try { tab.fit?.fit(); } catch {}
        }
      });
    }
    if (!state.terminal.tabs.length) {
      _termCreateTab(false);
    } else {
      _termRenderTabs();
      const tab = _termActive();
      setTimeout(() => { try { tab?.fit?.fit(); } catch {} }, 60);
    }
  }

  async function connectTerminal() {
    initTerminal();
    const tab = _termActive();
    if (!tab) return;
    if (tab.ws && tab.ws.readyState <= 1) return;
    if ($("termConnect")) $("termConnect").disabled = true;
    tab.closedReason = "";
    try {
      const res = await api("/api/terminal/start", { method: "POST", body: "{}" });
      tab.sid = res.id;
      const proto = location.protocol === "https:" ? "wss:" : "ws:";
      const ws = new WebSocket(`${proto}//${location.host}/api/terminal/ws?id=${encodeURIComponent(tab.sid)}`);
      ws.binaryType = "arraybuffer";
      tab.ws = ws;
      ws.onopen = () => {
        tab.connected = true;
        _termRenderTabs();
        termMsg("เชื่อมต่อแล้ว — พิมพ์คำสั่งได้เลย (Ctrl+C หยุดโปรเซส, exit ออกจากเชลล์)");
        try { tab.fit?.fit(); tab.term?.focus(); } catch {}
      };
      ws.onmessage = (ev) => {
        if (ev.data instanceof ArrayBuffer) tab.term.write(new Uint8Array(ev.data));
        else tab.term.write(String(ev.data));
      };
      ws.onclose = () => {
        const sid = tab.sid;
        tab.ws = null;
        tab.sid = null;
        tab.connected = false;
        if (sid && !tab.closing) {
          api("/api/terminal/stop", { method: "POST", body: JSON.stringify({ id: sid }) }).catch(() => {});
        }
        tab.closedReason = "การเชื่อมต่อปิดลง — กดเชื่อมต่อเพื่อเปิดเชลล์ใหม่";
        _termRenderTabs();
        if (_termActive() === tab) termMsg(tab.closedReason);
      };
      ws.onerror = () => {
        if (_termActive() === tab) termMsg("เชื่อมต่อ WebSocket ไม่สำเร็จ");
      };
    } catch (e) {
      if ($("termConnect")) $("termConnect").disabled = false;
      termMsg(e.message);
      toast(`เปิด Terminal ไม่สำเร็จ: ${e.message}`, true);
      _termUpdateUi();
    }
  }

  function _termDisconnectTab(tab, remove = false) {
    if (!tab) return;
    tab.closing = true;
    const ws = tab.ws;
    const sid = tab.sid;
    tab.ws = null;
    tab.sid = null;
    tab.connected = false;
    if (ws) {
      try { ws.onclose = null; ws.close(); } catch {}
    }
    if (sid) {
      api("/api/terminal/stop", { method: "POST", body: JSON.stringify({ id: sid }) }).catch(() => {});
    }
    if (!remove) {
      tab.closedReason = "ตัดการเชื่อมต่อแล้ว — กดเชื่อมต่อเพื่อเปิดเชลล์ใหม่";
      _termRenderTabs();
      if (_termActive() === tab) termMsg(tab.closedReason);
    }
  }

  function disconnectTerminal() {
    const tab = _termActive();
    if (!tab) return;
    _termDisconnectTab(tab, false);
    if ($("termConnect")) $("termConnect").disabled = false;
  }

  function _termCloseTab(id) {
    const st = state.terminal;
    const tab = st.tabs.find((t) => t.id === id);
    if (!tab) return;
    _termDisconnectTab(tab, true);
    try { tab.term?.dispose(); } catch {}
    try { tab.pane?.remove(); } catch {}
    const idx = st.tabs.findIndex((t) => t.id === id);
    st.tabs = st.tabs.filter((t) => t.id !== id);
    if (st.activeId === id) {
      const next = st.tabs[Math.min(idx, st.tabs.length - 1)] || null;
      st.activeId = next ? next.id : null;
      if (next) _termSelectTab(next.id, true);
      else {
        _termRenderTabs();
        termMsg("ไม่มี tab ที่เปิดอยู่ — กด “＋ Tab ใหม่” เพื่อเปิดเชลล์");
      }
    } else {
      _termRenderTabs();
    }
    _termUpdateUi();
  }

  function secMsg(id, text, isErr) {
    const el = $(id);
    if (!el) return;
    el.textContent = text || "";
    el.style.color = isErr ? "var(--bad)" : "";
  }

  async function loadSecurity() {
    const badge = $("secStatus");
    try {
      const res = await api("/api/settings/2fa");
      const on = !!res.enabled;
      if (badge) setBadge(badge, on ? "2FA: เปิดอยู่" : "2FA: ปิดอยู่", on ? "up" : "warn");
      const st = $("totpState");
      if (st) st.textContent = on ? "เปิดอยู่" : "ปิดอยู่";
      $("totpOnBox")?.classList.toggle("hidden", !on);
      $("totpOffBox")?.classList.toggle("hidden", on);
      if (on) $("totpSetupBox")?.classList.add("hidden");
    } catch (e) {
      if (badge) badge.textContent = "โหลดสถานะไม่สำเร็จ";
    }
  }

  async function changePasswordFromUi() {
    const cur = $("secCurPw").value;
    const nw = $("secNewPw").value;
    const cf = $("secConfirmPw").value;
    if (!cur || !nw || !cf) { secMsg("secPwMsg", "กรอกให้ครบทั้ง 3 ช่อง", true); return; }
    if (nw !== cf) { secMsg("secPwMsg", "รหัสใหม่กับยืนยันไม่ตรงกัน", true); return; }
    $("secChangePwBtn").disabled = true;
    try {
      await api("/api/settings/password", {
        method: "POST",
        body: JSON.stringify({ current_password: cur, new_password: nw, confirm_password: cf }),
      });
      $("secCurPw").value = "";
      $("secNewPw").value = "";
      $("secConfirmPw").value = "";
      secMsg("secPwMsg", "เปลี่ยนรหัสเรียบร้อย — เซสชันอื่นถูกยกเลิกหมดแล้ว เครื่องนี้ยังเข้าใช้งานต่อได้ด้วยเซสชันใหม่");
      toast("เปลี่ยนรหัสผ่านเรียบร้อย");
    } catch (e) {
      secMsg("secPwMsg", e.message, true);
    } finally {
      $("secChangePwBtn").disabled = false;
    }
  }

  async function startTotpSetup() {
    const pw = $("totpSetupPw").value;
    if (!pw) { secMsg("totpMsg", "กรอกรหัสผ่านปัจจุบันก่อน", true); return; }
    try {
      const res = await api("/api/settings/2fa/setup", {
        method: "POST",
        body: JSON.stringify({ password: pw }),
      });
      $("totpSetupPw").value = "";
      $("totpSecret").value = res.secret || "";
      $("totpUri").value = res.otpauth_uri || "";
      $("totpSetupBox").classList.remove("hidden");
      secMsg("totpMsg", "เพิ่ม secret ในแอป Authenticator แล้วกรอกรหัส 6 หลักจากแอปที่ช่องด้านล่าง");
      $("totpEnableCode").focus();
    } catch (e) {
      secMsg("totpMsg", e.message, true);
    }
  }

  async function enableTotp() {
    const code = $("totpEnableCode").value.trim();
    if (!code) { secMsg("totpMsg", "กรอกรหัส 6 หลักจากแอปก่อน", true); return; }
    try {
      const res = await api("/api/settings/2fa/enable", {
        method: "POST",
        body: JSON.stringify({ code }),
      });
      $("totpEnableCode").value = "";
      $("totpSetupBox").classList.add("hidden");
      $("totpRecoveryCodes").value = (res.recovery_codes || []).join("\n");
      $("totpRecoveryBox").classList.remove("hidden");
      secMsg("totpMsg", "เปิด 2FA เรียบร้อย — ครั้งต่อไปตอนเข้าสู่ระบบต้องใช้รหัสจากแอปด้วย เก็บรหัสกู้คืนไว้ก่อนออกจากหน้านี้");
      toast("เปิด 2FA เรียบร้อย");
      await loadSecurity();
    } catch (e) {
      secMsg("totpMsg", e.message, true);
    }
  }

  async function disableTotp() {
    const pw = $("totpDisablePw").value;
    const code = $("totpDisableCode").value.trim();
    if (!pw || !code) { secMsg("totpMsg", "กรอกรหัสผ่านและรหัส 2FA/กู้คืนก่อนปิด", true); return; }
    if (!confirm("ปิด 2FA? การเข้าสู่ระบบครั้งต่อไปจะใช้แค่รหัสผ่าน")) return;
    try {
      await api("/api/settings/2fa/disable", {
        method: "POST",
        body: JSON.stringify({ password: pw, code }),
      });
      $("totpDisablePw").value = "";
      $("totpDisableCode").value = "";
      $("totpRecoveryBox").classList.add("hidden");
      secMsg("totpMsg", "ปิด 2FA แล้ว");
      toast("ปิด 2FA แล้ว");
      await loadSecurity();
    } catch (e) {
      secMsg("totpMsg", e.message, true);
    }
  }

  async function regenerateRecoveryCodes() {
    const pw = $("totpDisablePw").value;
    const code = $("totpDisableCode").value.trim();
    if (!pw || !code) { secMsg("totpMsg", "กรอกรหัสผ่านและรหัส 2FA/กู้คืนก่อนสร้างรหัสใหม่", true); return; }
    if (!confirm("สร้างรหัสกู้คืนใหม่? รหัสเก่าทั้งหมดจะใช้ไม่ได้ทันที")) return;
    $("totpRecoveryRegenBtn").disabled = true;
    try {
      const res = await api("/api/settings/2fa/recovery", {
        method: "POST",
        body: JSON.stringify({ password: pw, code }),
      });
      $("totpDisablePw").value = "";
      $("totpDisableCode").value = "";
      $("totpRecoveryCodes").value = (res.recovery_codes || []).join("\n");
      $("totpRecoveryBox").classList.remove("hidden");
      secMsg("totpMsg", "สร้างรหัสกู้คืนใหม่แล้ว — รหัสเก่าใช้ไม่ได้ เก็บรหัสใหม่ไว้ให้ปลอดภัย");
      toast("สร้างรหัสกู้คืนใหม่แล้ว");
    } catch (e) {
      secMsg("totpMsg", e.message, true);
    } finally {
      $("totpRecoveryRegenBtn").disabled = false;
    }
  }

  async function loadDiskOverview() {
    try {
      const d = await api("/api/disk/overview");
      state.diskOverview = d;
      const disk = d.disk || {};
      const b = d.breakdown || {};
      $("diskOverviewTotal").textContent = fmtBytes(disk.total);
      $("diskOverviewUsage").textContent = `${fmtBytes(disk.used)} / ${fmtBytes(disk.free)} (${Number(disk.percent || 0).toFixed(1)}%)`;
      $("diskOverviewModels").textContent = `${fmtBytes(b.models_bytes)} · ${fmtNum(b.models_files)} ไฟล์`;
      $("diskOverviewState").textContent = `${fmtBytes(b.state_bytes)} / ${fmtBytes(b.images_bytes)} / ${fmtBytes(b.model_configs_bytes)}`;
      $("diskOverviewCache").textContent = `${fmtBytes((b.cache_bytes || 0) + (b.temp_bytes || 0))} · ${fmtNum((b.cache_files || 0) + (b.temp_files || 0))} ไฟล์`;
      $("diskCacheHint").textContent = `แคช __pycache__ ${d.cache?.pycache_dirs ?? 0} โฟลเดอร์ · stale .part ${d.temp?.stale_parts ?? 0} ไฟล์ · state .tmp ${d.temp?.state_tmp_files ?? 0} ไฟล์ · เกณฑ์ .part ค้าง ${d.stale_minutes ?? 0} นาที · กำลังดาวน์โหลด ${d.temp?.active_download_parts ?? 0}`;
      const pct = Number(disk.percent || 0);
      setBadge($("diskCacheStatus"), `${pct.toFixed(0)}% used`, pct >= 94 ? "down" : pct >= 85 ? "warn" : "up");
    } catch (e) {
      setBadge($("diskCacheStatus"), "โหลดไม่ได้", "down");
      toast(`Disk overview: ${e.message}`, true);
    }
  }

  async function clearCacheTemp() {
    const info = state.diskOverview || {};
    const b = info.breakdown || {};
    const bytes = (b.cache_bytes || 0) + (b.temp_bytes || 0);
    const files = (b.cache_files || 0) + (b.temp_files || 0);
    if (!confirm(`เคลียร์แคช/ไฟล์ชั่วคราว?\n\nจะลบ ${files} ไฟล์ (~${fmtBytes(bytes)}) — เฉพาะ __pycache__, .part ที่ค้าง และ .tmp เก่า (ไม่แตะโมเดล/รูปภาพ/state)`)) return;
    const btn = $("clearCacheBtn");
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/disk/clear-cache", { method: "POST", body: "{}" });
      setBadge($("diskCacheStatus"), "เคลียร์แล้ว", "up");
      toast(`เคลียร์แคชแล้ว · ลบ ${fmtNum(res.removed_files)} ไฟล์ · คืน ${fmtBytes(res.freed_bytes)}`);
      await loadDiskOverview();
    } catch (e) {
      toast(`เคลียร์แคชไม่สำเร็จ: ${e.message}`, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function loadSettings() {
    await Promise.allSettled([
      loadConfig(),
      loadLmSettings(),
      loadIdle(),
      loadPowerSettings(),
      loadOwImageSettings(),
      loadComfySettings(),
      loadSystemSettings(),
      loadDiskOverview(),
    ]);
  }

  async function loadPowerSettings() {
    try {
      const res = await api("/api/settings/power");
      if ($("powerRate")) $("powerRate").value = res.rate_per_kwh ?? 4.5;
      if ($("powerCurrency")) $("powerCurrency").value = res.currency || "THB";
      if ($("powerBaseW")) $("powerBaseW").value = res.base_w ?? 35;
      if ($("powerPsuEff")) $("powerPsuEff").value = res.psu_efficiency ?? 100;
      state.power.config = res;
      setBadge(
        $("powerSettingsStatus"),
        `${res.rate_per_kwh ?? 4.5} ${res.currency || "THB"}/kWh · ${res.base_w ?? 35}W · PSU ${res.psu_efficiency ?? 100}%`,
        "up"
      );
    } catch (e) {
      setBadge($("powerSettingsStatus"), `โหลดไม่ได้: ${e.message}`, "down");
    }
  }

  async function savePowerSettings() {
    const btn = $("savePowerSettings");
    const payload = {
      rate_per_kwh: Number($("powerRate")?.value),
      currency: $("powerCurrency")?.value || "THB",
      base_w: Number($("powerBaseW")?.value),
      psu_efficiency: Number($("powerPsuEff")?.value),
    };
    if (!Number.isFinite(payload.rate_per_kwh) || !Number.isFinite(payload.base_w) || !Number.isFinite(payload.psu_efficiency)) {
      toast("กรุณากรอกตัวเลขให้ถูกต้อง", true);
      return;
    }
    if (payload.psu_efficiency <= 0 || payload.psu_efficiency > 100) {
      toast("PSU Efficiency ต้องอยู่ระหว่าง 1–100%", true);
      return;
    }
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/settings/power", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.power.config = res;
      setBadge(
        $("powerSettingsStatus"),
        `${res.rate_per_kwh} ${res.currency}/kWh · ${res.base_w}W · PSU ${res.psu_efficiency}%`,
        "up"
      );
      toast("บันทึกค่าค่าไฟฟ้าแล้ว");
      if ($("powerBaseW")) $("powerBaseW").value = res.base_w;
      loadPower();
    } catch (e) {
      toast(`บันทึกค่าค่าไฟฟ้าไม่สำเร็จ: ${e.message}`, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function restartLm() {
    const go = await uiConfirm({
      title: "Restart llama-swap?",
      message: "โมเดลที่โหลดอยู่จะถูก unload และ VRAM ถูกคืน — คำขอถัดไปจะโหลดโมเดลใหม่",
      detail: "systemctl restart llama-swap.service",
      confirmText: "Restart",
    });
    if (!go) return;
    $("restartLmBtn").disabled = true;
    toast("กำลัง restart llama-swap…");
    try {
      const res = await api("/api/service/restart", { method: "POST", body: "{}" });
      toast(res.ok ? `Restart llama-swap แล้ว${res.method ? ` (${res.method})` : ""}` : `Restart failed: ${res.error || res.output || "unknown"}`, !res.ok);
      setTimeout(() => { refreshStatus(); refreshModels(); loadLmSettings(); }, 1500);
    } catch (e) {
      toast(`Restart failed: ${e.message}`, true);
    } finally {
      $("restartLmBtn").disabled = false;
    }
  }

  async function rebootMachine() {
    const phrase = $("rebootPhrase").value.trim();
    const confirmed = $("rebootConfirm").checked;
    const msg = $("rebootMsg");
    if (!confirmed) {
      toast("กรุณาติ๊กยืนยันก่อนรีบูต", true);
      return;
    }
    if (phrase !== "REBOOT") {
      toast("ต้องพิมพ์ REBOOT (ตัวพิมพ์ใหญ่ทั้งหมด) เพื่อยืนยัน", true);
      if (msg) msg.textContent = "ยังไม่ได้ส่งคำสั่ง — พิมพ์ REBOOT ให้ตรง";
      return;
    }
    const go = await uiConfirm({
      title: "ยืนยันรีบูตเครื่อง?",
      message: "ทุกบริการและงานที่กำลังทำงานจะหยุดชั่วคราว และการเชื่อมต่อจะหลุด เครื่องจะกลับมาเองในไม่กี่นาที",
      detail: "systemctl reboot",
      confirmText: "รีบูตเลย",
    });
    if (!go) return;
    $("rebootBtn").disabled = true;
    try {
      const res = await api("/api/system/reboot", {
        method: "POST",
        body: JSON.stringify({ confirm: true, phrase }),
      });
      const text = res.message || "ส่งคำสั่งรีบูตแล้ว";
      toast(text);
      if (msg) msg.textContent = text;
    } catch (e) {
      toast(`รีบูตไม่สำเร็จ: ${e.message}`, true);
      if (msg) msg.textContent = e.message;
    } finally {
      $("rebootBtn").disabled = false;
    }
  }

  async function shutdownMachine() {
    const phrase = $("shutdownPhrase").value.trim();
    const confirmed = $("shutdownConfirm").checked;
    const msg = $("shutdownMsg");
    if (!confirmed) {
      toast("กรุณาติ๊กยืนยันก่อนปิดเครื่อง", true);
      return;
    }
    if (phrase !== "SHUTDOWN") {
      toast("ต้องพิมพ์ SHUTDOWN (ตัวพิมพ์ใหญ่ทั้งหมด) เพื่อยืนยัน", true);
      if (msg) msg.textContent = "ยังไม่ได้ส่งคำสั่ง — พิมพ์ SHUTDOWN ให้ตรง";
      return;
    }
    const go = await uiConfirm({
      title: "ยืนยันปิดเครื่อง?",
      message: "เครื่องจะปิดและไม่กลับมาเอง — ต้องมีคนกดเปิดเครื่องที่หน้าตู้/ปุ่มเครื่อง จึงจะเข้าใช้งานได้อีกครั้ง",
      detail: "systemctl poweroff",
      confirmText: "ปิดเครื่องเลย",
    });
    if (!go) return;
    $("shutdownBtn").disabled = true;
    try {
      const res = await api("/api/system/shutdown", {
        method: "POST",
        body: JSON.stringify({ confirm: true, phrase }),
      });
      const text = res.message || "ส่งคำสั่งปิดเครื่องแล้ว";
      toast(text);
      if (msg) msg.textContent = text;
    } catch (e) {
      toast(`ปิดเครื่องไม่สำเร็จ: ${e.message}`, true);
      if (msg) msg.textContent = e.message;
    } finally {
      $("shutdownBtn").disabled = false;
    }
  }

  async function openWebuiAction(action) {
    const verb = action === "start" ? "Start" : "Restart";
    if (!confirm(`${verb} Open WebUI?`)) return;
    const path = action === "start" ? "/api/service/start-openwebui" : "/api/service/restart-openwebui";
    toast(`กำลัง ${verb.toLowerCase()} Open WebUI…`);
    setOwuiRunningState(false, true);
    try {
      const res = await api(path, { method: "POST", body: "{}" });
      toast(res.ok ? `${verb} Open WebUI แล้ว` : `${verb} Open WebUI ไม่สำเร็จ`, !res.ok);
      setTimeout(() => {
        loadOwImageSettings();
        loadSystemSettings();
        refreshStatus();
      }, 3000);
    } catch (e) {
      const clean = cleanOwuiError(e.message, e.body);
      toast(`${verb} Open WebUI ไม่สำเร็จ: ${clean}`, true);
      loadOwImageSettings();
    }
  }

  async function restartService(name) {
    if (name === "open-webui") {
      await openWebuiAction("restart");
      return;
    }
    const label = "ComfyUI";
    if (!confirm(`Restart ${label}?`)) return;
    const path = "/api/service/restart-comfyui";
    toast(`กำลัง restart ${label}…`);
    try {
      const res = await api(path, { method: "POST", body: "{}" });
      toast(res.ok ? `Restart ${label} แล้ว` : `Restart ${label} ไม่สำเร็จ`, !res.ok);
      setTimeout(() => {
        loadComfySettings();
        loadComfyStatus(true);
        loadSystemSettings();
        refreshStatus();
      }, 3000);
    } catch (e) {
      toast(`Restart ${label} ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  function renderRgbRaw(raw) {
    const out = $("rgbStatus");
    const details = $("rgbRawDetails");
    if (out) out.textContent = typeof raw === "string" ? raw : JSON.stringify(raw, null, 2);
    if (details) details.classList.remove("hidden");
  }

  async function setRgb(on, color) {
    const hex = String(color || (on ? "FFF1D6" : "000000"))
      .replace("#", "")
      .toUpperCase();
    try {
      const res = await api("/api/rgb", {
        method: "POST",
        body: JSON.stringify({ on, color: hex }),
      });
      const results = res.results || [];
      const okCount = results.filter((r) => r.ok).length;
      toast(on ? `เปิดไฟ RGB แล้ว (${okCount} อุปกรณ์)` : `ปิดไฟ RGB แล้ว (${okCount} อุปกรณ์)`, !res.ok);
      const rows = results.map((r) => ({
        label: `อุปกรณ์ #${(Number(r.device) || 0) + 1}`,
        value: r.ok ? "OK" : "Failed",
        cls: r.ok ? "up" : "down",
        title: r.output || "",
      }));
      if (!rows.length) {
        rows.push({ label: "ผลลัพธ์", value: res.ok ? "OK" : "Failed", cls: res.ok ? "up" : "down" });
      }
      renderListBadges($("rgbDevicesList"), rows);
      renderRgbRaw({ on: res.on, color: res.color, results: res.results, devices: res.devices });
    } catch (e) {
      toast(`สั่งไฟ RGB ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  async function loadRgbDevices() {
    try {
      const res = await api("/api/rgb");
      const devices = Array.isArray(res.devices) ? res.devices : [];
      const rows = devices.map((d, i) => {
        const ok = typeof d === "string" && d.trim() && !OPENRGB_MISSING.test(d.trim());
        return {
          label: String(d || `อุปกรณ์ RGB #${i + 1}`),
          value: ok ? "ตรวจพบ" : "ไม่พร้อม",
          cls: ok ? "up" : "warn",
          title: String(d || ""),
        };
      });
      const list = $("rgbDevicesList");
      if (list) {
        if (!rows.length) list.innerHTML = `<p class="muted small">ไม่พบอุปกรณ์ RGB</p>`;
        else renderListBadges(list, rows);
      }
      renderRgbRaw(res);
    } catch (e) {
      renderListBadges($("rgbDevicesList"), [
        { label: "ตรวจอุปกรณ์ RGB", value: e.message, cls: "down" },
      ]);
      toast(`ตรวจ RGB ไม่สำเร็จ: ${e.message}`, true);
    }
  }

  // ------------------------------------------------------------------ bind / init
  // ------------------------------------------------------------------ health / system ops / danger zone
  function fillPlainList(container, items, emptyText = "—") {
    if (!container) return;
    container.textContent = "";
    const ul = document.createElement("ul");
    ul.className = "plain-list";
    const list = Array.isArray(items) && items.length ? items : [emptyText];
    for (const item of list) {
      const li = document.createElement("li");
      li.textContent = String(item);
      ul.appendChild(li);
    }
    container.appendChild(ul);
  }

  function renderResetPreview(preview = {}) {
    const box = $("resetAiPreview");
    if (!box) return;
    box.textContent = "";
    const sections = [
      { title: "จะล้าง / Resets", items: preview.resets, cls: "preview-resets" },
      { title: "เก็บไว้ / Kept", items: preview.kept, cls: "preview-kept" },
    ];
    for (const sec of sections) {
      const wrap = document.createElement("div");
      wrap.className = `preview-section ${sec.cls || ""}`.trim();
      const h = document.createElement("h3");
      h.textContent = sec.title;
      const list = document.createElement("div");
      fillPlainList(list, sec.items, "—");
      wrap.append(h, list);
      box.appendChild(wrap);
    }
  }

  async function loadHealth() {
    if (state.health.busy) return;
    state.health.busy = true;
    try {
      const data = await api("/api/health/status");
      state.health.data = data;
      const status = String(data.status || "unknown");
      const cls = status === "healthy" ? "up" : status === "degraded" ? "warn" : status === "unhealthy" ? "down" : "warn";
      setBadge($("healthStatusBadge"), status.toUpperCase(), cls);
      const cfg = data.config || {};
      const setText = (id, txt, title = "") => {
        const el = $(id);
        if (!el) return;
        el.textContent = txt;
        if (title !== undefined) el.title = title;
      };
      setText("healthState", status);
      setText("healthFailures", fmtNum(data.consecutive_failures ?? 0));
      setText("healthLastCheck", data.last_check ? fmtAgo(data.last_check) : "—", data.last_check_iso || "");
      setText("healthLastOk", data.last_ok ? fmtAgo(data.last_ok) : "—", data.last_ok_iso || "");
      setText("healthLatency", data.last_latency_ms != null ? `${fmtNum(Number(data.last_latency_ms).toFixed(1))} ms` : "—");
      setText("healthRestartCount", fmtNum(data.restart_count ?? 0));
      setText("healthLastRestart", data.last_restart ? fmtAgo(data.last_restart) : "—", data.last_restart_iso || "");
      setText("healthRestarting", data.restart_in_progress ? "กำลัง restart" : "ไม่ใช่");
      const meta = $("healthMeta");
      if (meta) meta.textContent = `บริการ ${data.service || "llama-swap"} · ${data.url || "—"} · ตรวจทุก ${cfg.interval_sec ?? "?"} วิ · เกณฑ์ ${cfg.fail_threshold ?? "?"} ครั้ง · cooldown ${cfg.restart_cooldown_sec ?? "?"} วิ`;
      const errEl = $("healthLastError");
      if (errEl) {
        errEl.textContent = data.last_error ? `ข้อผิดพลาดล่าสุด: ${data.last_error}` : "ไม่มีข้อผิดพลาดล่าสุด";
        errEl.classList.toggle("bad-text", !!data.last_error);
      }
      if ($("healthAutoRestart")) $("healthAutoRestart").checked = !!cfg.auto_restart;
      if ($("healthFailThreshold") && document.activeElement !== $("healthFailThreshold")) {
        $("healthFailThreshold").value = cfg.fail_threshold ?? 3;
      }
      if ($("healthInterval") && document.activeElement !== $("healthInterval")) {
        $("healthInterval").value = cfg.interval_sec ?? 30;
      }
      const incidents = Array.isArray(data.incidents) ? data.incidents.slice().reverse() : [];
      if (incidents.length) {
        renderListBadges(
          $("healthIncidents"),
          incidents.map((inc) => {
            const type = String(inc.type || "incident");
            const incCls = /fail|error|unhealthy/i.test(type) ? "down" : /recover|ok/i.test(type) ? "up" : "warn";
            const when = inc.ts ? fmtTime(inc.ts) : (inc.time || "");
            const msg = inc.message || inc.reason || "—";
            return {
              label: `${when} · ${msg}`,
              value: type,
              cls: incCls,
              title: JSON.stringify(inc),
            };
          })
        );
      } else {
        const box = $("healthIncidents");
        if (box) box.innerHTML = '<p class="muted small">ยังไม่มีเหตุการณ์</p>';
      }
      const raw = $("healthRawJson");
      if (raw) raw.textContent = JSON.stringify(data, null, 2);
    } catch (e) {
      setBadge($("healthStatusBadge"), "โหลดไม่ได้", "down");
      const meta = $("healthMeta");
      if (meta) meta.textContent = `โหลดสถานะ Health ไม่สำเร็จ: ${e.message}`;
      const raw = $("healthRawJson");
      if (raw) raw.textContent = JSON.stringify({ error: e.message }, null, 2);
    } finally {
      state.health.busy = false;
    }
  }

  async function saveHealthConfig() {
    const auto = !!$("healthAutoRestart")?.checked;
    const threshold = Number($("healthFailThreshold")?.value);
    const interval = Number($("healthInterval")?.value);
    if (!Number.isInteger(threshold) || threshold < 1 || threshold > 20) {
      toast("fail_threshold ต้องเป็นจำนวนเต็ม 1-20", true);
      return;
    }
    if (!Number.isFinite(interval) || interval < 2 || interval > 3600) {
      toast("interval_sec ต้องอยู่ระหว่าง 2-3600", true);
      return;
    }
    const btn = $("healthSaveCfg");
    if (btn) btn.disabled = true;
    try {
      await api("/api/health/config", {
        method: "POST",
        body: JSON.stringify({ auto_restart: auto, fail_threshold: threshold, interval_sec: interval }),
      });
      toast("บันทึกการตั้งค่า Health Monitor แล้ว");
      await loadHealth();
    } catch (e) {
      toast(`บันทึกการตั้งค่าไม่สำเร็จ: ${e.message}`, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function checkHealthNow() {
    const btn = $("healthCheckNow");
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/health/check", {
        method: "POST",
        body: JSON.stringify({ allow_auto_restart: false }),
      });
      toast(
        res.ok
          ? `ตรวจแล้ว: ปกติ · ${Number(res.latency_ms || 0).toFixed(1)} ms`
          : `ตรวจแล้ว: ผิดปกติ${res.error ? ` — ${res.error}` : ""}`,
        !res.ok
      );
      await loadHealth();
    } catch (e) {
      toast(`ตรวจสถานะไม่สำเร็จ: ${e.message}`, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function restartHealthService() {
    const ok = await uiConfirm({
      title: "Restart llama-swap?",
      message: "llama-swap และโมเดลที่โหลดอยู่จะถูก restart — คำขอที่กำลังทำงานอาจถูกตัด",
      detail: "POST /api/health/restart",
      confirmText: "Restart",
      danger: true,
    });
    if (!ok) return;
    const btn = $("healthRestartBtn");
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/health/restart", { method: "POST", body: "{}" });
      toast(res.ok ? `Restart llama-swap แล้ว${res.method ? ` (${res.method})` : ""}` : `Restart ไม่สำเร็จ: ${res.error || res.output || "unknown"}`, !res.ok);
      await Promise.allSettled([loadHealth(), refreshStatus(), refreshModels()]);
    } catch (e) {
      toast(`Restart llama-swap ไม่สำเร็จ: ${e.message}`, true);
      await loadHealth();
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function shortRef(v) {
    return v ? String(v).slice(0, 8) : "—";
  }

  function renderSysOpsInstallBanner(data) {
    const banner = $("sysOpsInstallBanner");
    if (!banner) return;
    const needed = !!(data && data.needs_install);
    if (!needed) {
      banner.classList.add("hidden");
      return;
    }
    const info = (data && data.needs_install_info) || null;
    const files = Array.isArray(info?.files)
      ? info.files
      : (Array.isArray(data.needs_install_files) ? data.needs_install_files : []);
    const cmd = (info && info.install_command)
      || data.install_command
      || `cd ${data.repo_dir || "."} && ./install.sh`;
    const cmdEl = $("sysOpsInstallCmd");
    if (cmdEl) cmdEl.textContent = cmd;
    const meta = $("sysOpsInstallMeta");
    if (meta) {
      const ref = shortRef((info && info.commit) || data.needs_install_commit);
      const reason = (info && info.reason) || data.needs_install_reason || "";
      const parts = [];
      if (ref !== "—") parts.push(`commit ${ref}`);
      if (reason) parts.push(reason === "rollback" ? "จาก rollback" : `จาก ${reason}`);
      meta.textContent = parts.join(" · ");
    }
    const list = $("sysOpsInstallFiles");
    if (list) {
      list.innerHTML = "";
      const shown = files.slice(0, 40);
      shown.forEach((f) => {
        const li = document.createElement("li");
        li.textContent = f;
        list.append(li);
      });
      if (files.length > shown.length) {
        const li = document.createElement("li");
        li.textContent = `… และอีก ${fmtNum(files.length - shown.length)} ไฟล์`;
        list.append(li);
      }
      if (!files.length) {
        const li = document.createElement("li");
        li.textContent = "system / service / scripts changed";
        list.append(li);
      }
    }
    banner.classList.remove("hidden");
  }

  function setDashboardRestartStatus(text, bad = false) {
    const el = $("sysOpsRestartDashboardStatus");
    if (!el) return;
    el.textContent = text || "";
    el.classList.toggle("hidden", !text);
    el.classList.toggle("bad", !!bad);
  }

  async function waitForDashboardRestart(oldPid = null) {
    if (state.systemOps.restarting) return;
    state.systemOps.restarting = true;
    setDashboardRestartStatus("กำลังรีสตาร์ตแดชบอร์ด...");
    const btn = $("sysOpsRestartDashboardBtn");
    if (btn) btn.disabled = true;
    const started = Date.now();
    const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
    await sleep(2000);
    while (Date.now() - started < 10000) {
      try {
        const res = await fetch("/api/auth/status", { cache: "no-store", credentials: "same-origin" });
        if (res && res.ok) {
          const body = await res.json().catch(() => ({}));
          const pid = body && body.pid ? Number(body.pid) : null;
          if (!oldPid || (pid && pid !== Number(oldPid))) {
            setDashboardRestartStatus("แดชบอร์ดกลับมาแล้ว — กำลังโหลดหน้าใหม่...");
            location.reload();
            return;
          }
        }
      } catch {}
      await sleep(500);
    }
    state.systemOps.restarting = false;
    if (btn) btn.disabled = false;
    setDashboardRestartStatus("รีสตาร์ตแดชบอร์ดใช้เวลานานกว่าปกติ — กดโหลดหน้าใหม่เมื่อพร้อม", true);
  }

  async function restartDashboardFromUi() {
    if (state.systemOps.restarting) { toast("กำลังรีสตาร์ตแดชบอร์ด...", true); return; }
    const ok = await uiConfirm({
      title: "รีสตาร์ตแดชบอร์ด?",
      message: "ระบบจะรีสตาร์ต arch-ai-dashboard.service หลัง 1 วินาที — หน้าเว็บจะตัดชั่วครู่แล้วโหลดใหม่อัตโนมัติ",
      confirmText: "รีสตาร์ตแดชบอร์ด",
      danger: true,
    });
    if (!ok) return;
    const btn = $("sysOpsRestartDashboardBtn");
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/system/restart-dashboard", {
        method: "POST",
        body: JSON.stringify({ confirm: true }),
      });
      if (!res || res.scheduled === false) {
        throw new Error((res && res.error) || "ไม่สามารถตั้งเวลารีสตาร์ตได้");
      }
      toast("กำลังรีสตาร์ตแดชบอร์ด...");
      waitForDashboardRestart(res.server_pid);
    } catch (e) {
      toast(`รีสตาร์ตแดชบอร์ดไม่สำเร็จ: ${e.message}`, true);
      setDashboardRestartStatus(`รีสตาร์ตแดชบอร์ดไม่สำเร็จ: ${e.message}`, true);
      if (btn) btn.disabled = false;
    }
  }

  async function markInstallAppliedFromUi() {
    if (state.systemOps.busy) return;
    const ok = await uiConfirm({
      title: "ทำเครื่องหมายว่าติดตั้งแล้ว?",
      message: "ซ่อนแบนเนอร์เตือน ./install.sh จนกว่าจะมีการอัปเดตที่เปลี่ยนไฟล์ระดับระบบครั้งถัดไป",
      confirmText: "ติดตั้งแล้ว",
      danger: false,
    });
    if (!ok) return;
    const btn = $("sysOpsInstallMarked");
    if (btn) btn.disabled = true;
    try {
      await api("/api/system/install-required/clear", {
        method: "POST",
        body: JSON.stringify({ confirm: true }),
      });
      toast("ทำเครื่องหมายว่าติดตั้งแล้ว");
      await loadSystemOps(false);
    } catch (e) {
      toast(`ล้างสถานะไม่สำเร็จ: ${e.message}`, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function loadSystemOps(fetch = false) {
    const seq = (state.systemOps.seq = (state.systemOps.seq || 0) + 1);
    state.systemOps.busy = true;
    const refreshBtn = $("sysOpsRefresh");
    if (refreshBtn) refreshBtn.disabled = true;
    try {
      const data = await api(`/api/system/update/status${fetch ? "?fetch=1" : ""}`);
      if (state.systemOps.seq !== seq) return;
      state.systemOps.data = data;
      const setText = (id, txt, title = "") => {
        const el = $(id);
        if (!el) return;
        el.textContent = txt;
        if (title !== undefined) el.title = title;
      };
      const dirty = Array.isArray(data.dirty) ? data.dirty : [];
      setText("sysOpsBranch", data.branch || "—", data.branch || "");
      setText("sysOpsCommit", shortRef(data.commit_short || data.commit), data.commit || "");
      setText("sysOpsUpstream", data.upstream || "—", data.upstream || "");
      setText("sysOpsAheadBehind", `${data.ahead ?? "—"} / ${data.behind ?? "—"}`);
      setText("sysOpsClean", data.clean ? "สะอาด" : `สกปรก · ${fmtNum(dirty.length)} ไฟล์`, dirty.join("\n"));
      setText("sysOpsRemote", data.remote || "—");
      setText("sysOpsRemoteCommit", shortRef(data.remote_commit), data.remote_commit || "");
      setText("sysOpsRestartHook", data.restart_hook ? "พร้อม" : "ปิด");
      renderSysOpsInstallBanner(data);
      const msg = $("sysOpsMessage");
      const badge = $("sysOpsStatus");
      const setMsg = (text) => {
        if (!msg) return;
        msg.textContent = text || "";
        msg.classList.toggle("hidden", !text);
      };
      setMsg("");
      const behindN = Number(data.behind ?? 0);
      const aheadN = Number(data.ahead ?? 0);
      const dirtyNote = data.clean ? "" : `มีไฟล์แก้ค้าง ${fmtNum(dirty.length)} ไฟล์`;
      if (!data.ok || data.is_git === false) {
        setBadge(badge, data.is_git === false ? "ไม่ใช่ git" : "โหลดไม่ได้", "down");
        setMsg(data.error || "ไม่สามารถอ่านสถานะ repo ได้");
      } else if (data.fetch_error) {
        setBadge(badge, "fetch ไม่สำเร็จ", "warn");
        setMsg(`git fetch ไม่สำเร็จ: ${data.fetch_error}`);
      } else if (!data.upstream) {
        setBadge(badge, "ไม่ทราบ", "warn");
        setMsg("ยังไม่ได้ตั้ง upstream ให้ branch นี้");
      } else if (behindN > 0) {
        setBadge(badge, "มีอัปเดต", "warn");
        setMsg(`มี commit ใหม่ที่ upstream ${fmtNum(behindN)} รายการ${dirtyNote ? ` · ${dirtyNote}` : ""}`);
      } else if (aheadN > 0) {
        setBadge(badge, "นำหน้า upstream", "up");
        setMsg(dirtyNote);
      } else if (data.up_to_date === true) {
        setBadge(badge, "ล่าสุดแล้ว", "up");
        setMsg(dirtyNote ? `${dirtyNote} — ต้อง commit/stash ก่อนอัปเดต` : "");
      } else {
        setBadge(badge, "ไม่ทราบ", "warn");
        setMsg("ไม่สามารถเทียบ commit กับ upstream ได้");
      }
      const backups = Array.isArray(data.backups) ? data.backups : [];
      if (backups.length) {
        renderListBadges(
          $("sysOpsBackups"),
          backups.map((b) => ({
            label: b.tag || "—",
            value: b.created ? fmtTime(b.created) : shortRef(b.commit),
            cls: "",
            title: b.commit || "",
          }))
        );
      } else {
        const box = $("sysOpsBackups");
        if (box) box.innerHTML = '<p class="muted small">ยังไม่มี backup tag</p>';
      }
      const history = Array.isArray(data.history) ? data.history.slice().reverse() : [];
      if (history.length) {
        renderListBadges(
          $("sysOpsHistory"),
          history.map((h) => {
            const type = String(h.type || "action");
            const fromTo = h.from || h.to ? `${shortRef(h.from)} → ${shortRef(h.to)}` : (h.target || h.tag || "");
            return {
              label: `${h.ts ? fmtTime(h.ts) : (h.time || "")} · ${type}${fromTo ? ` · ${fromTo}` : ""}`,
              value: h.ok === false ? "ไม่สำเร็จ" : "สำเร็จ",
              cls: h.ok === false ? "down" : "up",
              title: JSON.stringify(h),
            };
          })
        );
      } else {
        const box = $("sysOpsHistory");
        if (box) box.innerHTML = '<p class="muted small">ยังไม่มีประวัติการอัปเดต / rollback</p>';
      }
      const raw = $("sysOpsRawJson");
      if (raw) raw.textContent = JSON.stringify(data, null, 2);
    } catch (e) {
      if (state.systemOps.seq !== seq) return;
      setBadge($("sysOpsStatus"), "โหลดไม่ได้", "down");
      const msg = $("sysOpsMessage");
      if (msg) {
        msg.textContent = e.message;
        msg.classList.remove("hidden");
      }
      const raw = $("sysOpsRawJson");
      if (raw) raw.textContent = JSON.stringify({ error: e.message, status: e.status, body: e.body || null }, null, 2);
    } finally {
      if (state.systemOps.seq === seq) {
        state.systemOps.busy = false;
        if (refreshBtn) refreshBtn.disabled = false;
      }
    }
  }

  async function updateSystemFromUi() {
    if (state.systemOps.busy) { toast("รอการตรวจสอบสถานะเสร็จก่อน", true); return; }
    const restart = !!$("sysOpsRestart")?.checked;
    const restartDashboard = !!$("sysOpsRestartDashboard")?.checked;
    const ok = await uiConfirm({
      title: "อัปเดตโค้ดจาก upstream?",
      message: "ระบบจะ git fetch แล้ว merge --ff-only เข้า branch ปัจจุบัน พร้อมสร้าง backup tag และ snapshot ก่อนอัปเดต",
      detail: `ต้องมี repo สะอาดและ upstream เป็น fast-forward\nหลังอัปเดต: ${restart ? "restart llama-swap" : "ไม่ restart llama-swap"} · ${restartDashboard ? "restart Dashboard" : "ไม่ restart Dashboard"}`,
      phrase: "UPDATE",
      confirmText: "อัปเดต",
      danger: false,
    });
    if (!ok) return;
    const btn = $("sysOpsUpdateBtn");
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/system/update", {
        method: "POST",
        body: JSON.stringify({ confirm: true, phrase: "UPDATE", restart, restart_dashboard: restartDashboard }),
      });
      const extra = [
        res.restarted ? "restart llama-swap แล้ว" : "",
        res.needs_install ? "ต้องรัน ./install.sh" : "",
      ].filter(Boolean).join(" · ");
      const msg = res.updated
        ? `อัปเดตแล้ว ${shortRef(res.from)} → ${shortRef(res.to)}${extra ? ` · ${extra}` : ""}`
        : (res.message || "อัปเดตล่าสุดแล้ว");
      const dashRestart = !!(res.dashboard_restart && res.dashboard_restart.scheduled);
      if (dashRestart) {
        toast(`${msg} · กำลังรีสตาร์ตแดชบอร์ด...`);
        waitForDashboardRestart(res.dashboard_restart.server_pid);
      } else {
        toast(msg);
        await loadSystemOps(false);
      }
    } catch (e) {
      toast(`อัปเดตไม่สำเร็จ: ${e.message}`, true);
      await loadSystemOps(false);
      const box = $("sysOpsMessage");
      if (box) {
        box.classList.remove("hidden");
        box.textContent = `อัปเดตไม่สำเร็จ: ${e.message}`;
      }
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function rollbackSystemFromUi() {
    if (state.systemOps.busy) { toast("รอการตรวจสอบสถานะเสร็จก่อน", true); return; }
    const target = ($("rollbackTarget")?.value || "").trim();
    const restart = !!$("sysOpsRestart")?.checked;
    const restartDashboard = !!$("sysOpsRestartDashboard")?.checked;
    const restoreState = !!$("rollbackRestoreState")?.checked;
    const ok = await uiConfirm({
      title: "Rollback โค้ด?",
      message: `จะ git reset --hard ไปยัง ${target || "backup ล่าสุด"} — ระบบจะสร้าง safety backup tag ก่อนย้อนกลับ`,
      detail: `เป้าหมาย: ${target || "(backup ล่าสุดจากประวัติ)"}\nคืน state snapshot: ${restoreState ? "ใช่" : "ไม่"}\nหลัง rollback: ${restart ? "restart llama-swap" : "ไม่ restart llama-swap"} · ${restartDashboard ? "restart Dashboard" : "ไม่ restart Dashboard"}`,
      phrase: "ROLLBACK",
      confirmText: "Rollback",
      danger: true,
    });
    if (!ok) return;
    const btn = $("sysOpsRollbackBtn");
    if (btn) btn.disabled = true;
    try {
      const payload = { confirm: true, phrase: "ROLLBACK", restore_state: restoreState, restart, restart_dashboard: restartDashboard };
      if (target) payload.target = target;
      const res = await api("/api/system/rollback", { method: "POST", body: JSON.stringify(payload) });
      const extra = [
        res.restarted ? "restart llama-swap แล้ว" : "",
        res.needs_install ? "ต้องรัน ./install.sh" : "",
      ].filter(Boolean).join(" · ");
      const msg = `Rollback แล้ว ${shortRef(res.from)} → ${shortRef(res.to)} (${res.target || target || "backup"})${extra ? ` · ${extra}` : ""}`;
      const dashRestart = !!(res.dashboard_restart && res.dashboard_restart.scheduled);
      if (dashRestart) {
        toast(`${msg} · กำลังรีสตาร์ตแดชบอร์ด...`);
        waitForDashboardRestart(res.dashboard_restart.server_pid);
      } else {
        toast(msg);
        await loadSystemOps(false);
      }
    } catch (e) {
      toast(`Rollback ไม่สำเร็จ: ${e.message}`, true);
      await loadSystemOps(false);
      const box = $("sysOpsMessage");
      if (box) {
        box.classList.remove("hidden");
        box.textContent = `Rollback ไม่สำเร็จ: ${e.message}`;
      }
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function clearResetAiTimer() {
    if (state.resetAi.timer) {
      clearTimeout(state.resetAi.timer);
      state.resetAi.timer = null;
    }
  }

  function invalidateResetAi(msgText) {
    clearResetAiTimer();
    state.resetAi.challenge = null;
    state.resetAi.preview = null;
    const btn = $("resetAiConfirmBtn");
    if (btn) btn.disabled = true;
    setBadge($("resetAiBadge"), "ต้องเตรียมใหม่", "warn");
    if (msgText) {
      const msg = $("resetAiMsg");
      if (msg) msg.textContent = msgText;
    }
  }

  async function prepareResetAi() {
    if (state.resetAi.busy) return;
    state.resetAi.busy = true;
    const btn = $("resetAiPrepareBtn");
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/system/reset/confirm", { method: "POST", body: "{}" });
      clearResetAiTimer();
      state.resetAi.challenge = res.challenge || res.challenge_token || "";
      state.resetAi.preview = res.preview || {};
      renderResetPreview(state.resetAi.preview);
      setBadge($("resetAiBadge"), "พร้อมยืนยัน", "warn");
      const confirmBtn = $("resetAiConfirmBtn");
      if (confirmBtn) confirmBtn.disabled = !state.resetAi.challenge;
      const msg = $("resetAiMsg");
      const phrase = res.phrase || "RESET AI";
      if (msg) {
        msg.textContent = `พร้อมยืนยัน · ต้องพิมพ์ ${phrase} ในหน้าต่างยืนยัน · challenge หมดอายุใน ${fmtNum(res.expires_in || 120)} วินาที · backup: ${res.preview?.backup || "—"}`;
      }
      const ttl = Math.max(10, Number(res.expires_in) || 120) * 1000;
      state.resetAi.timer = setTimeout(() => invalidateResetAi("challenge หมดอายุแล้ว — กด “เตรียม Reset” ใหม่"), ttl);
    } catch (e) {
      toast(`เตรียม Reset ไม่สำเร็จ: ${e.message}`, true);
      invalidateResetAi(`เตรียม Reset ไม่สำเร็จ: ${e.message}`);
      setBadge($("resetAiBadge"), "โหลดไม่ได้", "down");
    } finally {
      state.resetAi.busy = false;
      if (btn) btn.disabled = false;
    }
  }

  async function confirmResetAi() {
    if (state.resetAi.busy) return;
    if (!state.resetAi.challenge) {
      toast("กด “เตรียม Reset” ก่อน", true);
      return;
    }
    const preview = state.resetAi.preview || {};
    const resets = Array.isArray(preview.resets) ? preview.resets : [];
    const ok = await uiConfirm({
      title: "ยืนยัน Reset AI?",
      message: "ล้าง presets / idle / benchmarks / per-model overrides กลับค่าเริ่มต้น แล้ว resync และ restart llama-swap",
      detail: `จะล้าง:\n${resets.map((x) => `• ${x}`).join("\n")}\n\nสำรองก่อนล้าง: ${preview.backup || "—"}`,
      phrase: "RESET AI",
      confirmText: "Reset AI",
      danger: true,
    });
    if (!ok) return;
    state.resetAi.busy = true;
    const btn = $("resetAiConfirmBtn");
    if (btn) btn.disabled = true;
    const msg = $("resetAiMsg");
    try {
      const res = await api("/api/system/reset", {
        method: "POST",
        body: JSON.stringify({ challenge: state.resetAi.challenge, confirm: true, phrase: "RESET AI" }),
      });
      clearResetAiTimer();
      state.resetAi.challenge = null;
      state.resetAi.preview = null;
      setBadge($("resetAiBadge"), "Reset แล้ว", "up");
      const r = res.reset || {};
      const backupText = res.backup?.tag ? res.backup.tag : res.backup?.skipped ? "ข้าม" : "—";
      if (msg) {
        msg.textContent = `Reset สำเร็จ · presets ${fmtNum(r.presets ?? 0)} · idle ${r.idle ? "อัปเดต" : "ปิด"} · benchmarks ${fmtNum(r.benchmarks ?? 0)} · model configs ที่ลบ ${fmtNum(r.model_configs_removed ?? 0)} · backup ${backupText}`;
      }
      toast("Reset AI เป็นค่าเริ่มต้นแล้ว");
      await Promise.allSettled([loadPresets(), loadIdle(), loadSystemOps(false), loadHealth(), refreshModels()]);
    } catch (e) {
      toast(`Reset AI ไม่สำเร็จ: ${e.message}`, true);
      if (msg) msg.textContent = `Reset ไม่สำเร็จ: ${e.message}`;
      if (e.status === 400) {
        invalidateResetAi("challenge ใช้ไม่ได้หรือหมดอายุ — กด “เตรียม Reset” ใหม่");
      } else if (btn) {
        btn.disabled = false;
      }
    } finally {
      state.resetAi.busy = false;
    }
  }

  async function loadDeleteAiPlan() {
    const btn = $("deleteAiPrepareBtn");
    if (btn) btn.disabled = true;
    try {
      const plan = await api("/api/system/delete-ai/plan");
      state.deleteAi.plan = plan;
      const setText = (id, txt, title = "") => {
        const el = $(id);
        if (!el) return;
        el.textContent = txt;
        if (title !== undefined) el.title = title;
      };
      setText("deleteAiRepo", plan.repo_dir || "—");
      setText("deleteAiState", plan.state_dir || "—");
      setText("deleteAiScript", plan.script || "—");
      setText("deleteAiScriptState", plan.script_installed ? "พร้อมใช้ (sudoers)" : "ยังไม่ติดตั้ง — ใช้คำสั่งมือ");
      fillPlainList($("deleteAiRemoves"), plan.removes, "—");
      fillPlainList($("deleteAiKeeps"), plan.keeps, "—");
      const allowed = new Set(Array.isArray(plan.options) ? plan.options : []);
      document.querySelectorAll("#deleteAiOptions input[data-delete-flag]").forEach((cb) => {
        const flag = cb.dataset.deleteFlag || "";
        const okFlag = allowed.has(flag);
        const wrap = cb.closest("label");
        if (wrap) wrap.classList.toggle("hidden", !okFlag);
        cb.disabled = !okFlag;
        if (!okFlag) cb.checked = false;
      });
      setText("deleteAiManualCmd", plan.manual_command || "—");
      setBadge($("deleteAiBadge"), plan.script_installed ? "พร้อมส่งคำสั่ง" : "ต้องใช้คำสั่งมือ", plan.script_installed ? "down" : "warn");
      const confirmBtn = $("deleteAiConfirmBtn");
      if (confirmBtn) confirmBtn.disabled = false;
      const msg = $("deleteAiMsg");
      if (msg) {
        msg.textContent = plan.script_installed
          ? "ตรวจสอบรายการและตัวเลือก แล้วกด “ลบ AI ออกจากเครื่อง…” (ต้องพิมพ์ DELETE AI)"
          : "ยังไม่พบ uninstall script/sudoers — ใช้คำสั่งรันด้วยมือด้านบน หรือกดยืนยันเพื่อให้เซิร์ฟเวอร์ตรวจอีกครั้ง";
      }
      const raw = $("deleteAiRawJson");
      if (raw) raw.textContent = JSON.stringify(plan, null, 2);
    } catch (e) {
      setBadge($("deleteAiBadge"), "โหลดไม่ได้", "down");
      const msg = $("deleteAiMsg");
      if (msg) msg.textContent = `โหลดแผนลบ AI ไม่สำเร็จ: ${e.message}`;
      const raw = $("deleteAiRawJson");
      if (raw) raw.textContent = JSON.stringify({ error: e.message }, null, 2);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function confirmDeleteAi() {
    if (state.deleteAi.busy) return;
    const plan = state.deleteAi.plan;
    if (!plan) {
      toast("กด “โหลดแผน / ตรวจสอบ” ก่อน", true);
      return;
    }
    const flags = [...document.querySelectorAll("#deleteAiOptions input[data-delete-flag]:checked")]
      .map((el) => el.dataset.deleteFlag)
      .filter(Boolean);
    const ok = await uiConfirm({
      title: "ยืนยันลบ AI ออกจากเครื่อง?",
      message: "ระบบจะส่งคำสั่งถอนการติดตั้ง llama-swap, dashboard และบริการเสริมตามตัวเลือก ภายใน 1.5 วินาที — การกระทำนี้ย้อนกลับยาก",
      detail: `ตัวเลือก: ${flags.length ? flags.join(" ") : "(ค่าเริ่มต้น)"}\nจะลบ: ${(plan.removes || []).join(" · ")}\nเก็บไว้: ${(plan.keeps || []).join(" · ")}`,
      phrase: "DELETE AI",
      confirmText: "ลบ AI",
      danger: true,
    });
    if (!ok) return;
    state.deleteAi.busy = true;
    let scheduled = false;
    const btn = $("deleteAiConfirmBtn");
    const msg = $("deleteAiMsg");
    if (btn) btn.disabled = true;
    try {
      if (msg) msg.textContent = "กำลังขอ challenge สำหรับลบ AI…";
      const chal = await api("/api/system/delete-ai/confirm", { method: "POST", body: "{}" });
      if (msg) msg.textContent = "กำลังส่งคำสั่งลบ AI…";
      const res = await api("/api/system/delete-ai", {
        method: "POST",
        body: JSON.stringify({
          challenge: chal.challenge || chal.challenge_token,
          confirm: true,
          phrase: "DELETE AI",
          flags,
        }),
      });
      scheduled = true;
      setBadge($("deleteAiBadge"), "กำลังลบ", "down");
      if (msg) {
        msg.textContent = `ส่งคำสั่งลบ AI แล้ว · เริ่มใน ${Number(res.delay_seconds ?? 1.5).toFixed(1)} วิ · ${res.command || ""}`;
      }
      toast("ส่งคำสั่งลบ AI แล้ว — ระบบจะเริ่มในไม่ช้า");
      const raw = $("deleteAiRawJson");
      if (raw) raw.textContent = JSON.stringify({ challenge: chal, result: res }, null, 2);
    } catch (e) {
      toast(`ลบ AI ไม่สำเร็จ: ${e.message}`, true);
      const raw = $("deleteAiRawJson");
      if (raw) raw.textContent = JSON.stringify({ error: e.message, status: e.status, body: e.body || null }, null, 2);
      if (e.status === 409) {
        await loadDeleteAiPlan();
        const msgNow = $("deleteAiMsg");
        if (msgNow) msgNow.textContent = `ลบ AI ถูกบล็อก: ${e.message} — ใช้คำสั่งรันด้วยมือด้านบน`;
      } else if (msg) {
        msg.textContent = `ลบ AI ไม่สำเร็จ: ${e.message}`;
      }
    } finally {
      state.deleteAi.busy = false;
      if (btn && !scheduled) btn.disabled = false;
    }
  }

  // ------------------------------------------------------------------ navigation extras
  // status strip on Overview, "go to" palette (Ctrl+K), g-key shortcuts, collapsible power panel
  let stripAction = null;

  function stripSet(el, text) {
    if (!el || el.dataset.v === text) return;
    el.dataset.v = text;
    el.textContent = text;
  }

  function renderStatusStrip(s, lm, g, entries) {
    const strip = $("statusStrip");
    if (!strip) return;
    const mem = s.mem || {};
    const disk = s.disk || {};
    const vramPct = g && g.mem_total ? (g.mem_used / g.mem_total) * 100 : null;
    const ramPct = mem.percent == null ? null : Number(mem.percent);
    const diskPct = disk.percent == null ? null : Number(disk.percent);
    const hotVram = vramPct != null && vramPct >= 93;
    const hotRam = ramPct != null && ramPct >= 93;
    const hotDisk = diskPct != null && diskPct >= 94;

    let level = "good";
    let title = "พร้อมใช้งาน";
    let model = "";
    let msg = "";
    let action = null;
    if (!lm.ok) {
      level = "bad";
      title = "ระบบ AI ยังไม่พร้อมใช้งาน";
      msg = "";
      action = { label: "ดู Log", tab: "logs" };
    } else if (hotVram || hotRam) {
      level = "warn";
      title = "ทรัพยากรใกล้เต็ม";
      msg = "";
      action = { label: "คืน VRAM", run: () => unloadAllModels() };
    } else if (hotDisk) {
      level = "warn";
      title = "ทรัพยากรใกล้เต็ม";
      msg = "พื้นที่ดิสก์เหลือน้อย";
      action = { label: "ไปที่ตั้งค่า", tab: "settings" };
    } else if (!entries.length) {
      if (lm.models != null && Number(lm.models) === 0) {
        level = "warn";
        title = "ยังไม่มีโมเดลในเครื่อง";
        msg = "";
        action = { label: "ดาวน์โหลดโมเดล", tab: "downloads" };
      } else {
        title = "พร้อมใช้งาน — ยังไม่มีโมเดลที่โหลด";
        msg = "";
        action = { label: "เลือกโมเดล", tab: "models" };
      }
    } else {
      const first = entries[0] || {};
      model = String(first.display_name || first.model || first.id || "");
      if (entries.length > 1) model += ` +${entries.length - 1}`;
      action = { label: "ไปที่แชท", tab: "chat" };
    }

    strip.classList.toggle("good", level === "good");
    strip.classList.toggle("warn", level === "warn");
    strip.classList.toggle("bad", level === "bad");
    stripSet($("statusStripTitle"), title);
    stripSet($("statusStripModel"), model);
    const msgEl = $("statusStripMsg");
    if (msgEl) {
      msgEl.classList.toggle("hidden", !msg);
      stripSet(msgEl, msg);
    }
    const chip = (id, val, hot) => {
      const el = $(id);
      if (!el) return;
      el.classList.toggle("hidden", val == null);
      el.classList.toggle("hot", !!hot);
      const b = el.querySelector("b");
      if (b && val != null) stripSet(b, val);
    };
    chip("stripVram", vramPct == null ? null : `${vramPct.toFixed(0)}%`, hotVram);
    chip("stripRam", ramPct == null ? null : `${ramPct.toFixed(0)}%`, hotRam);
    chip("stripDisk", disk.free == null ? null : fmtBytes(disk.free), hotDisk);
    stripAction = action;
    const btn = $("statusStripAction");
    if (btn) {
      btn.classList.toggle("hidden", !action);
      if (action) stripSet(btn, action.label);
    }
  }

  function isTypingTarget(el) {
    if (!el || !el.tagName) return false;
    const tag = el.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
    if (el.isContentEditable) return true;
    return !!(el.closest && el.closest(".xterm"));
  }

  // English search keywords so the palette also works when the UI language is EN
  const CMD_KW = {
    overview: "overview home dashboard status",
    models: "models load unload gguf context",
    chat: "chat generate playground",
    images: "images comfyui sdxl flux",
    downloads: "downloads huggingface hf gguf",
    api: "api keys usage gateway",
    logs: "logs log errors",
    terminal: "terminal shell ssh",
    tailscale: "tailscale vpn network",
    mcp: "mcp read-only api token tools claude cursor",
    setup: "setup install components",
    settings: "settings security update backup reboot shutdown password 2fa",
  };
  const cmd = { open: false, items: [], shown: [], sel: 0, prevFocus: null };

  function cmdBuildItems() {
    const pages = TAB_NAMES.map((name) => ({
      label: TAB_TITLES[name],
      hint: TAB_HINTS[name] || "",
      key: `g ${TAB_KEYS[name]}`,
      kw: `${name} ${CMD_KW[name] || ""}`,
      run: () => setTab(name),
    }));
    const actions = [
      {
        label: "รีเฟรชข้อมูล",
        hint: "",
        kw: "refresh reload update",
        run: () => { refreshStatus(); refreshModels(); },
      },
      {
        label: "คืน VRAM ทั้งหมด",
        hint: "",
        kw: "unload free vram eject",
        run: () => unloadAllModels(),
      },
      {
        label: "สลับธีม",
        hint: "",
        kw: "theme dark light sky classic minimal",
        run: () => {
          const order = Object.keys(THEME_LABELS);
          applyTheme(order[(order.indexOf(currentTheme()) + 1) % order.length]);
          toast(`ใช้ธีม ${THEME_LABELS[currentTheme()]} แล้ว`);
        },
      },
      {
        label: "สลับภาษา (TH/EN)",
        hint: "",
        kw: "language thai english",
        run: () => $("langBtn")?.click(),
      },
      {
        label: "เปิดคอมโพเนนต์",
        hint: "",
        kw: "components optional strata openwebui comfyui ollama",
        run: () => document.querySelector("[data-open-components]")?.click(),
      },
    ];
    return pages.concat(actions);
  }

  function cmdHighlight() {
    const list = $("cmdList");
    if (!list) return;
    list.querySelectorAll(".cmd-item").forEach((li, i) => {
      const on = i === cmd.sel;
      li.classList.toggle("active", on);
      li.setAttribute("aria-selected", on ? "true" : "false");
      if (on && li.scrollIntoView) li.scrollIntoView({ block: "nearest" });
    });
  }

  function cmdRender() {
    const list = $("cmdList");
    if (!list) return;
    const q = String($("cmdInput")?.value || "").trim().toLowerCase();
    const terms = q.split(/\s+/).filter(Boolean);
    cmd.shown = cmd.items.filter((it) => {
      if (!terms.length) return true;
      const hay = `${it.label} ${it.hint} ${it.kw || ""} ${it.key || ""}`.toLowerCase();
      return terms.every((t) => hay.includes(t));
    });
    if (cmd.sel >= cmd.shown.length) cmd.sel = Math.max(0, cmd.shown.length - 1);
    list.textContent = "";
    if (!cmd.shown.length) {
      const li = document.createElement("li");
      li.className = "cmd-empty";
      li.textContent = "ไม่พบรายการที่ตรงกัน";
      list.appendChild(li);
      return;
    }
    cmd.shown.forEach((it, i) => {
      const li = document.createElement("li");
      li.className = "cmd-item";
      li.setAttribute("role", "option");
      li.dataset.idx = String(i);
      const main = document.createElement("span");
      main.className = "cmd-main";
      const label = document.createElement("span");
      label.className = "cmd-label";
      label.textContent = it.label;
      main.appendChild(label);
      if (it.hint) {
        const hint = document.createElement("span");
        hint.className = "cmd-hint";
        hint.textContent = it.hint;
        main.appendChild(hint);
      }
      li.appendChild(main);
      if (it.key) {
        const k = document.createElement("kbd");
        k.textContent = it.key;
        li.appendChild(k);
      }
      list.appendChild(li);
    });
    cmdHighlight();
  }

  function cmdOpen() {
    const root = $("cmdPalette");
    if (!root || cmd.open) return;
    cmd.items = cmdBuildItems();
    cmd.sel = 0;
    cmd.prevFocus = document.activeElement;
    cmd.open = true;
    setSidebarOpen(false);
    root.classList.remove("hidden");
    const input = $("cmdInput");
    if (input) input.value = "";
    cmdRender();
    requestAnimationFrame(() => { if (input) input.focus(); });
  }

  function cmdClose(restoreFocus = true) {
    const root = $("cmdPalette");
    if (!root || !cmd.open) return;
    root.classList.add("hidden");
    cmd.open = false;
    const back = cmd.prevFocus;
    cmd.prevFocus = null;
    if (restoreFocus && back && back.focus) { try { back.focus(); } catch {} }
  }

  function cmdRun(idx) {
    const it = cmd.shown[idx];
    if (!it) return;
    cmdClose(false);
    try { it.run(); } catch (e) { toast(String((e && e.message) || e), true); }
  }

  function initPowerCollapse() {
    const btn = $("powerToggle");
    const body = $("powerBody");
    if (!btn || !body) return;
    let collapsed = false;
    try {
      const saved = localStorage.getItem("arch-local-ai.power.collapsed");
      collapsed = saved === null
        ? !!(window.matchMedia && window.matchMedia("(max-width: 820px)").matches)
        : saved === "1";
    } catch {}
    const apply = () => {
      body.classList.toggle("hidden", collapsed);
      $("powerPeriods")?.classList.toggle("hidden", collapsed);
      btn.textContent = collapsed ? "แสดงกราฟ" : "ซ่อนกราฟ";
      btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
    };
    apply();
    btn.addEventListener("click", () => {
      collapsed = !collapsed;
      try { localStorage.setItem("arch-local-ai.power.collapsed", collapsed ? "1" : "0"); } catch {}
      apply();
      if (!collapsed) requestAnimationFrame(() => { drawPowerChart(); });
    });
  }

  // keeps the chat glued to the visible area when the on-screen keyboard opens (iOS / iPadOS)
  function initMobileViewport() {
    const vv = window.visualViewport;
    if (!vv) return;
    const root = document.documentElement;
    let last = 0;
    const inChat = () => document.body.classList.contains("chat-active");
    const apply = () => {
      if (vv.scale > 1.01) return; // pinch-zoom shrinks the visual viewport — ignore it
      const h = Math.round(vv.height);
      if (!h || h === last) return;
      last = h;
      root.style.setProperty("--app-h", `${h}px`);
      if (inChat()) {
        if (window.scrollY || vv.offsetTop) window.scrollTo(0, 0);
        try { scrollChatToEnd(); } catch { /* chat not ready */ }
      }
    };
    vv.addEventListener("resize", apply);
    vv.addEventListener("scroll", () => {
      if (inChat() && vv.offsetTop > 0 && vv.scale <= 1.01) window.scrollTo(0, 0);
    });
    apply();
  }

  function initNavExtras() {
    // sidebar tooltips show the shortcut
    document.querySelectorAll(".sidebar .tab[data-tab]").forEach((b) => {
      const k = TAB_KEYS[b.dataset.tab];
      if (k) b.title = `${TAB_TITLES[b.dataset.tab] || b.textContent.trim()} (g ${k})`;
    });

    // browser Back/Forward and manual #hash edits switch tabs
    window.addEventListener("hashchange", () => {
      const t = tabFromHash();
      if (t && t !== state.activeTab) setTab(t);
    });

    // status strip action
    $("statusStripAction")?.addEventListener("click", () => {
      const a = stripAction;
      if (!a) return;
      if (a.tab) setTab(a.tab);
      else if (a.run) a.run();
    });

    // palette
    $("cmdOpenBtn")?.addEventListener("click", cmdOpen);
    document.querySelectorAll("[data-cmd-close]").forEach((el) => el.addEventListener("click", () => cmdClose()));
    const input = $("cmdInput");
    input?.addEventListener("input", () => { cmd.sel = 0; cmdRender(); });
    input?.addEventListener("keydown", (e) => {
      if (e.isComposing) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (!cmd.shown.length) return;
        const step = e.key === "ArrowDown" ? 1 : -1;
        cmd.sel = (cmd.sel + step + cmd.shown.length) % cmd.shown.length;
        cmdHighlight();
      } else if (e.key === "Enter") {
        e.preventDefault();
        cmdRun(cmd.sel);
      } else if (e.key === "Escape") {
        e.preventDefault();
        cmdClose();
      }
    });
    const list = $("cmdList");
    list?.addEventListener("click", (e) => {
      const li = e.target.closest && e.target.closest(".cmd-item");
      if (li) cmdRun(Number(li.dataset.idx));
    });
    list?.addEventListener("mousemove", (e) => {
      const li = e.target.closest && e.target.closest(".cmd-item");
      if (!li) return;
      const i = Number(li.dataset.idx);
      if (i !== cmd.sel) { cmd.sel = i; cmdHighlight(); }
    });

    // global shortcuts: Ctrl/Cmd+K or "/" = palette, "g" then a letter = go to tab
    let gAt = 0;
    document.addEventListener("keydown", (e) => {
      if (e.isComposing) return;
      if (cmd.open) {
        if (e.key === "Escape") { e.preventDefault(); cmdClose(); }
        else if (e.key === "Tab") { e.preventDefault(); $("cmdInput")?.focus(); }
        return;
      }
      const inTerminal = !!(e.target && e.target.closest && e.target.closest(".xterm"));
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && String(e.key).toLowerCase() === "k") {
        if (inTerminal) return; // Ctrl+K is "kill line" in a shell
        e.preventDefault();
        cmdOpen();
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
      if (isTypingTarget(e.target)) return;
      const key = String(e.key || "").toLowerCase();
      if (key === "/") { e.preventDefault(); cmdOpen(); return; }
      if (gAt && Date.now() - gAt < 1500) {
        gAt = 0;
        const name = TAB_NAMES.find((n) => TAB_KEYS[n] === key);
        if (name) { e.preventDefault(); setTab(name); }
        return;
      }
      if (key === "g") gAt = Date.now();
    });

    initPowerCollapse();
    initMobileViewport();
  }

  function bind() {
    applyTheme(currentTheme(), false);
    initNavExtras();
    if (window.LMI18N) window.LMI18N.init();
    $("langBtn")?.addEventListener("click", () => {
      const next = window.LMI18N && window.LMI18N.getLang() === "en" ? "th" : "en";
      if (window.LMI18N) window.LMI18N.setLang(next);
      toast(next === "en" ? "Language: English" : "Language: Thai");
    });
    $("confirmOk")?.addEventListener("click", () => settleConfirm(true));
    $("confirmCancel")?.addEventListener("click", () => settleConfirm(false));
    $("confirmPhraseInput")?.addEventListener("input", updateConfirmPhraseState);
    $("confirmPhraseInput")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        settleConfirm(true);
      }
    });
    $("confirmModal")?.addEventListener("click", (e) => {
      if (e.target === $("confirmModal")) settleConfirm(false);
    });
    $("sudoPwRun")?.addEventListener("click", () => settleSudoPrompt(true));
    $("sudoPwCancel")?.addEventListener("click", () => settleSudoPrompt(false));
    $("sudoPwInput")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        settleSudoPrompt(true);
      }
    });
    $("sudoPwModal")?.addEventListener("click", (e) => {
      if (e.target === $("sudoPwModal")) settleSudoPrompt(false);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && confirmResolver) settleConfirm(false);
      if (e.key === "Escape" && sudoPwResolver) settleSudoPrompt(false);
    });
    $("shutdownBtn")?.addEventListener("click", shutdownMachine);
    $("shutdownPhrase")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") shutdownMachine();
    });
    $("themeBtn").addEventListener("click", (e) => {
      e.stopPropagation();
      toggleThemeMenu();
    });
    document.querySelectorAll("[data-theme-choice]").forEach((btn) => {
      btn.addEventListener("click", () => {
        applyTheme(btn.dataset.themeChoice);
        closeThemeMenu();
        toast(`ใช้ธีม ${THEME_LABELS[currentTheme()]} แล้ว`);
      });
    });
    document.addEventListener("click", (e) => {
      const menu = $("themeMenu");
      if (menu && !menu.contains(e.target)) closeThemeMenu();
    });

    document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.tab)));
    document.querySelectorAll("[data-goto]").forEach((b) => b.addEventListener("click", (e) => {
      e.preventDefault();
      setTab(b.dataset.goto);
    }));
    $("sidebarToggle")?.addEventListener("click", () => {
      setSidebarOpen(!document.body.classList.contains("sidebar-open"));
    });
    $("sidebarBackdrop")?.addEventListener("click", () => setSidebarOpen(false));
    window.matchMedia?.("(min-width: 1101px)").addEventListener?.("change", (e) => {
      if (e.matches) setSidebarOpen(false);
    });

    $("refreshBtn").addEventListener("click", () => { refreshStatus(); refreshModels(); });
    $("overviewRefresh").addEventListener("click", () => { state.signatures.loaded = ""; refreshStatus(); refreshModels(); });
    $("unloadAllBtn").addEventListener("click", () => unloadAllModels());
    $("unloadAllBtn2").addEventListener("click", () => unloadAllModels());
    $("abortBtnOverview").addEventListener("click", abortGeneration);

    $("modelSearch").addEventListener("input", renderModels);
    $("modelType").addEventListener("change", renderModels);
    $("modelLoadedOnly").addEventListener("change", renderModels);
    $("modelsRefresh").addEventListener("click", () => refreshModels({ rescan: true }));
    $("modelsLoadedRefresh")?.addEventListener("click", () => refreshModels({ rescan: true }));
    $("strataCatalogRefresh")?.addEventListener("click", refreshStrataCatalogManual);
    $("strataInstallCancel")?.addEventListener("click", cancelStrataInstallJob);

    $("loadForm").addEventListener("submit", submitLoad);
    $("loadClose").addEventListener("click", closeLoadModal);
    $("loadCancel").addEventListener("click", closeLoadModal);
    $("loadModal").addEventListener("click", (e) => { if (e.target === $("loadModal")) closeLoadModal(); });
    $("vramEstimateBtn").addEventListener("click", () => estimateVram("load"));
    bindLoadPresetPair("loadCtxPreset", "loadContext", handleLoadQuickContextChange);
    bindLoadPresetPair("loadGpuPreset", "loadGpuLayers", updateLoadQuickPreview);
    for (const id of ["loadFlash", "loadCacheReuse", "loadCacheK", "loadCacheV", "loadNCpuMoe"]) {
      const el = $(id);
      if (!el) continue;
      el.addEventListener("input", updateLoadQuickPreview);
      el.addEventListener("change", updateLoadQuickPreview);
    }
    if ($("loadExtraFlags")) {
      $("loadExtraFlags").addEventListener("input", () => {
        updateExtraFlagsHint("load", false);
        updateLoadQuickPreview();
      });
      $("loadExtraFlags").addEventListener("change", () => {
        normalizeExtraFlagsField("load");
        updateLoadQuickPreview();
      });
    }
    $("loadOpenSettings")?.addEventListener("click", openModelSettingsFromLoad);
    $("loadResetDefaults")?.addEventListener("click", resetLoadQuickDefaults);

    $("msForm").addEventListener("submit", saveModelSettings);
    $("msBackend")?.addEventListener("change", () => {
      updateMsBackendUi();
      if ($("msModelKey")?.value && state.msLoad) updateMsLoadPreview();
    });
    $("msStrataPort")?.addEventListener("input", updateMsBackendUi);
    $("msStrataProfile")?.addEventListener("input", updateMsBackendUi);
    $("msClose").addEventListener("click", closeModelSettings);
    $("msCancel").addEventListener("click", closeModelSettings);
    $("msReload").addEventListener("click", loadModelSettings);
    $("msResetOperation").addEventListener("click", resetModelOperation);
    $("msResetLoad")?.addEventListener("click", resetModelLoad);
    bindLoadPresetPair("msCtxPreset", "msContext", updateMsLoadPreview);
    bindLoadPresetPair("msGpuPreset", "msGpuLayers", updateMsLoadPreview);
    for (const id of [
      "msFlash", "msCacheReuse", "msCacheK", "msCacheV",
      "msBatchSize", "msUbatchSize", "msThreads", "msThreadsBatch",
      "msParallel", "msNCpuMoe", "msJinja", "msMlock", "msNoMmap",
    ]) {
      const el = $(id);
      if (!el) continue;
      el.addEventListener("input", updateMsLoadPreview);
      el.addEventListener("change", updateMsLoadPreview);
    }
    if ($("msExtraFlags")) {
      $("msExtraFlags").addEventListener("input", () => {
        updateExtraFlagsHint("ms", false);
        updateMsLoadPreview();
      });
      $("msExtraFlags").addEventListener("change", () => {
        normalizeExtraFlagsField("ms");
        updateMsLoadPreview();
      });
    }
    $("msVramEstimateBtn")?.addEventListener("click", () => estimateVram("ms"));
    $("msOpenLoad").addEventListener("click", () => {
      const m = modelByKey($("msModelKey").value);
      closeModelSettings();
      if (m) openLoadModal(m);
    });
    $("modelSettingsModal").addEventListener("click", (e) => {
      if (e.target === $("modelSettingsModal")) closeModelSettings();
    });

    $("presetManageBtn").addEventListener("click", () => {
      $("presetModal").classList.remove("hidden");
      loadPresets();
    });
    $("presetClose").addEventListener("click", () => $("presetModal").classList.add("hidden"));
    $("presetCancel").addEventListener("click", () => $("presetModal").classList.add("hidden"));
    $("presetModal").addEventListener("click", (e) => {
      if (e.target === $("presetModal")) $("presetModal").classList.add("hidden");
    });
    $("presetForm").addEventListener("submit", savePreset);
    $("presetReset").addEventListener("click", resetPresets);
    $("presetExportBtn")?.addEventListener("click", exportPresets);
    $("presetImportInput")?.addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      e.target.value = "";
      await importPresets(file);
    });

    $("imgRefresh").addEventListener("click", () => { loadImageModels(); loadImages(); });
    if ($("imgArch")) $("imgArch").addEventListener("change", () => applyArch($("imgArch").value));
    if ($("imgLora")) $("imgLora").addEventListener("change", () => {
      const sf = $("imgLoraStrengthField");
      if (sf) sf.classList.toggle("hidden", !$("imgLora").value);
    });
    if ($("imgUploadBtn")) $("imgUploadBtn").addEventListener("click", uploadModelFile);
    if ($("imgSourceFile")) $("imgSourceFile").addEventListener("change", () => {
      const f = $("imgSourceFile").files[0];
      if (f) uploadInputImage(f);
    });
    if ($("imgSourceClear")) $("imgSourceClear").addEventListener("click", clearSourceImage);
    $("imgSizePreset").addEventListener("change", applySizePreset);
    $("imgGenerate").addEventListener("click", generateImage);
    $("imgInterrupt").addEventListener("click", interruptImages);
    $("imgFree").addEventListener("click", freeImageVram);
    $("imgSync").addEventListener("click", syncOpenWebUI);

    $("imgLibRefresh")?.addEventListener("click", () => { loadImageLibrary(true); loadImageLibraryStats(); });
    $("imgLibSearch")?.addEventListener("input", () => {
      clearTimeout(imgLibSearchTimer);
      imgLibSearchTimer = setTimeout(() => loadImageLibrary(true), 300);
    });
    $("imgLibModel")?.addEventListener("change", () => loadImageLibrary(true));
    $("imgLibLimit")?.addEventListener("change", () => loadImageLibrary(true));
    $("imgLibClear")?.addEventListener("click", () => {
      if ($("imgLibSearch")) $("imgLibSearch").value = "";
      if ($("imgLibModel")) $("imgLibModel").value = "";
      loadImageLibrary(true);
    });
    $("imgLibLoadMore")?.addEventListener("click", () => loadImageLibrary(false));
    observeLibSentinel();

    $("chatSend").addEventListener("click", sendChat);
    $("chatSend2").addEventListener("click", sendChat);
    $("chatStop").addEventListener("click", stopChat);
    $("chatNew").addEventListener("click", newChat);
    $("chatBenchmark").addEventListener("click", runBenchmark);
    $("benchRefresh").addEventListener("click", loadBenchmarks);
    $("chatInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        sendChat();
      }
    });
    $("chatInput").addEventListener("input", () => {
      const el = $("chatInput");
      el.style.height = "auto";
      el.style.height = `${Math.min(220, el.scrollHeight)}px`;
    });
    $("chatLog")?.addEventListener("scroll", () => {
      state.chat.pinned = chatNearBottom();
      updateChatScrollBtn();
    });
    $("chatScrollBtn")?.addEventListener("click", () => scrollChatToEnd(true));
    document.querySelectorAll(".suggest").forEach((btn) => {
      btn.addEventListener("click", () => {
        const prompt = btn.dataset.prompt || "";
        if (!prompt) return;
        $("chatInput").value = prompt;
        $("chatInput").dispatchEvent(new Event("input"));
        sendChat();
      });
    });
    $("chatModel").addEventListener("change", () => syncChatModelFrom($("chatModel"), $("chatModelQuick")));
    $("chatModelQuick")?.addEventListener("change", () => syncChatModelFrom($("chatModelQuick"), $("chatModel")));
    const openChatModelSettings = () => {
      const key = $("chatModel")?.value || $("chatModelQuick")?.value || "";
      const m = modelByKey(key);
      if (m) openModelSettings(m);
    };
    $("chatModelSettings").addEventListener("click", openChatModelSettings);
    $("chatShortcutNew")?.addEventListener("click", newChat);
    $("chatShortcutSettings")?.addEventListener("click", openChatModelSettings);
    $("chatShortcutSwitch")?.addEventListener("click", () => {
      const sel = $("chatModelQuick");
      if (!sel) return;
      sel.focus();
      try {
        if (typeof sel.showPicker === "function") sel.showPicker();
        else sel.click();
      } catch { try { sel.click(); } catch {} }
    });
    $("chatCopyCurl").addEventListener("click", chatCurl);
    $("chatHistoryClear")?.addEventListener("click", clearChatHistory);
    $("hideOpenWebuiChk")?.addEventListener("change", () => {
      try { localStorage.setItem("arch-local-ai.hideOpenwebui", $("hideOpenWebuiChk").checked ? "1" : "0"); } catch {}
      applyOpenWebuiVisibility();
    });
    $("chatAttachTextBtn")?.addEventListener("click", () => $("chatTextFiles")?.click());
    $("chatAttachImageBtn")?.addEventListener("click", () => $("chatImageFiles")?.click());
    $("chatSystemPromptBtn")?.addEventListener("click", () => {
      const layout = document.querySelector(".chat-layout");
      if (layout && layout.classList.contains("side-collapsed")) applyChatSideCollapsed(false);
      const input = $("chatSystem");
      const field = input ? input.closest(".field") : null;
      if (field && field.scrollIntoView) {
        try { field.scrollIntoView({ block: "nearest", inline: "nearest" }); } catch {}
      }
      if (input) {
        try { input.focus({ preventScroll: true }); } catch { input.focus(); }
        if (typeof input.setSelectionRange === "function") {
          const end = input.value.length;
          try { input.setSelectionRange(end, end); } catch {}
        }
      }
      if (field) {
        field.classList.add("flash-focus");
        setTimeout(() => field.classList.remove("flash-focus"), 1400);
      }
    });
    $("chatTextFiles")?.addEventListener("change", async () => {
      const input = $("chatTextFiles");
      const files = input.files ? [...input.files] : [];
      input.value = "";
      if (files.length) await handleChatTextFiles(files);
    });
    $("chatImageFiles")?.addEventListener("change", async () => {
      const input = $("chatImageFiles");
      const files = input.files ? [...input.files] : [];
      input.value = "";
      if (files.length) await handleChatImageFiles(files);
    });

    document.querySelectorAll("#downloadTabs .seg-btn").forEach((b) => {
      b.addEventListener("click", () => setDownloadTab(b.dataset.dlTab || "hf"));
    });
    document.querySelectorAll("#settingsTabs .seg-btn").forEach((b) => {
      b.addEventListener("click", () => setSettingsTab(b.dataset.settingsTab || "general"));
    });
    $("hfSearchBtn").addEventListener("click", hfSearch);
    document.querySelectorAll("#hfKind .seg-btn").forEach((b) => {
      b.addEventListener("click", () => setHfKind(b.dataset.kind || "model"));
    });
    $("imgModelsRefresh").addEventListener("click", loadImageModels);
    $("imgModelsDownload").addEventListener("click", openImageDownloads);
    $("hfQuery").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); hfSearch(); } });
    $("hfManualBtn").addEventListener("click", () => handleManualHf($("hfManualUrl").value));
    $("hfManualUrl").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); handleManualHf($("hfManualUrl").value); } });
    $("hfJobsRefresh").addEventListener("click", loadHfJobs);
    $("hfJobsClear").addEventListener("click", clearHfFinished);

    $("keyCreate").addEventListener("click", createKey);
    $("newKeyCopy").addEventListener("click", async () => {
      const el = $("newKeyValue");
      const ok = await copyText(el.textContent);
      if (!ok && el) {
        const range = document.createRange();
        range.selectNodeContents(el);
        const sel = window.getSelection();
        if (sel) {
          sel.removeAllRanges();
          sel.addRange(range);
        }
      }
    });
    $("keyRevealClose")?.addEventListener("click", closeKeyRevealModal);
    $("keyRevealCopy")?.addEventListener("click", (e) => copyRevealedKey(e.currentTarget));
    $("keyRevealValue")?.addEventListener("focus", (e) => {
      try { e.currentTarget.select(); } catch {}
    });
    $("keyRevealModal")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); copyRevealedKey($("keyRevealCopy")); }
      if (e.key === "Escape") { e.preventDefault(); closeKeyRevealModal(); }
    });
    $("keysExportBtn")?.addEventListener("click", openKeyExportAdmin);
    $("keyExportAdminCancel")?.addEventListener("click", closeKeyExportAdmin);
    $("keyExportAdminNext")?.addEventListener("click", keyExportAdminNext);
    $("keyExportAdminPw")?.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); keyExportAdminNext(); } });
    $("keyExportFileBack")?.addEventListener("click", () => { closeKeyExportFile(); openKeyExportAdmin(); });
    $("keyExportFileSubmit")?.addEventListener("click", submitKeyExport);
    $("keyExportFileModal")?.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); submitKeyExport(); } });
    $("keysImportBtn")?.addEventListener("click", () => $("keysImportInput")?.click());
    $("keysImportInput")?.addEventListener("change", (e) => {
      const file = e.target.files && e.target.files[0];
      e.target.value = "";
      handleKeyImportFile(file);
    });
    $("keyImportCancel")?.addEventListener("click", closeKeyImportModal);
    $("keyImportSubmit")?.addEventListener("click", submitKeyImport);
    $("keyImportModal")?.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); submitKeyImport(); } });
    $("savePowerSettings")?.addEventListener("click", savePowerSettings);
    $("apiEnabled").addEventListener("change", saveApiToggle);
    $("apiRequireKey").addEventListener("change", saveApiToggle);
    document.querySelectorAll("[data-copy]").forEach((b) => {
      b.addEventListener("click", () => {
        const el = $(b.dataset.copy);
        if (el) copyText(el.textContent);
      });
    });
    document.querySelectorAll("#usageRange .seg-btn").forEach((b) => {
      b.addEventListener("click", () => {
        document.querySelectorAll("#usageRange .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
        state.api.range = b.dataset.range || "today";
        loadUsage();
      });
    });
    $("usageKey")?.addEventListener("change", () => {
      state.api.key = $("usageKey").value || "all";
      loadUsage();
    });
    $("usageRefresh").addEventListener("click", loadUsage);
    $("usageClear").addEventListener("click", async () => {
      if (!confirm("ล้าง usage ทั้งหมด?")) return;
      try {
        await api("/api/usage/clear", { method: "POST", body: "{}" });
        toast("ล้าง usage แล้ว");
        loadUsage();
      } catch (e) {
        toast(`Clear failed: ${e.message}`, true);
      }
    });

    $("logRefresh").addEventListener("click", () => { loadLogs(); loadLogsMeta(); });
    $("logLines").addEventListener("change", loadLogs);
    $("logAuto").addEventListener("change", () => { if ($("logAuto").checked) loadLogs(); });
    $("logHidePolling")?.addEventListener("change", loadLogs);
    $("logLevel")?.addEventListener("change", loadLogs);
    $("logPrune")?.addEventListener("click", pruneLogs);
    let logSearchTimer = null;
    $("logSearch")?.addEventListener("input", () => {
      clearTimeout(logSearchTimer);
      logSearchTimer = setTimeout(loadLogs, 280);
    });
    document.querySelectorAll("#logCategories .seg-btn").forEach((b) => {
      b.addEventListener("click", () => {
        state.logs.category = b.dataset.logCat || "all";
        document.querySelectorAll("#logCategories .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
        loadLogs();
      });
    });
    $("logAbort").addEventListener("click", abortGeneration);

    document.querySelectorAll("#powerPeriods .seg-btn").forEach((b) => {
      b.addEventListener("click", () => {
        state.power.period = b.dataset.powerPeriod || "day";
        document.querySelectorAll("#powerPeriods .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
        loadPower();
      });
    });

    $("healthRefresh")?.addEventListener("click", loadHealth);
    $("healthSaveCfg")?.addEventListener("click", saveHealthConfig);
    $("healthCheckNow")?.addEventListener("click", checkHealthNow);
    $("healthRestartBtn")?.addEventListener("click", restartHealthService);
    $("sysOpsRefresh")?.addEventListener("click", () => loadSystemOps(true));
    $("sysOpsUpdateBtn")?.addEventListener("click", updateSystemFromUi);
    $("sysOpsRollbackBtn")?.addEventListener("click", rollbackSystemFromUi);
    $("sysOpsRestartDashboardBtn")?.addEventListener("click", restartDashboardFromUi);
    $("sysOpsInstallCopy")?.addEventListener("click", () => copyText($("sysOpsInstallCmd")?.textContent || ""));
    $("sysOpsInstallMarked")?.addEventListener("click", markInstallAppliedFromUi);
    $("resetAiPrepareBtn")?.addEventListener("click", prepareResetAi);
    $("resetAiConfirmBtn")?.addEventListener("click", confirmResetAi);
    $("deleteAiRefresh")?.addEventListener("click", loadDeleteAiPlan);
    $("deleteAiPrepareBtn")?.addEventListener("click", loadDeleteAiPlan);
    $("deleteAiConfirmBtn")?.addEventListener("click", confirmDeleteAi);
    $("deleteAiCopyCmd")?.addEventListener("click", () => copyText($("deleteAiManualCmd")?.textContent || ""));

    $("copyApiBtn").addEventListener("click", () => copyText($("apiBase").textContent));
    for (const id of ["logoutBtn", "topLogoutBtn"]) {
      const el = $(id);
      if (el) el.addEventListener("click", logout);
    }
    document.querySelectorAll("[data-logout]").forEach((el) => el.addEventListener("click", logout));
    $("restartLmBtn").addEventListener("click", restartLm);
    $("lmResyncBtn")?.addEventListener("click", resyncLlamaSwap);
    $("termNewTab")?.addEventListener("click", () => {
      initTerminal();
      _termCreateTab(true);
    });
    $("termConnect")?.addEventListener("click", connectTerminal);
    $("termDisconnect")?.addEventListener("click", disconnectTerminal);
    $("termCloseTab")?.addEventListener("click", () => {
      const tab = _termActive();
      if (tab) _termCloseTab(tab.id);
    });
    $("secChangePwBtn")?.addEventListener("click", changePasswordFromUi);
    $("totpSetupBtn")?.addEventListener("click", startTotpSetup);
    $("totpEnableBtn")?.addEventListener("click", enableTotp);
    $("totpDisableBtn")?.addEventListener("click", disableTotp);
    $("totpRecoveryRegenBtn")?.addEventListener("click", regenerateRecoveryCodes);
    $("totpRecoveryCopy")?.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText($("totpRecoveryCodes").value);
        toast("คัดลอกรหัสกู้คืนแล้ว");
      } catch {
        toast("คัดลอกไม่สำเร็จ — เลือกข้อความแล้วกด Ctrl+C / ค้างเพื่อคัดลอก", true);
      }
    });
    $("reloadLmSettings")?.addEventListener("click", loadLmSettings);
    $("setupRefreshBtn")?.addEventListener("click", () => { loadSetupStatus(); loadComponents(true); });
    $("setupReloadBtn")?.addEventListener("click", () => { loadSetupStatus(); loadComponents(true); });
    $("saveIdle").addEventListener("click", saveIdle);
    $("idleUnloadNow").addEventListener("click", () => unloadAllModels(true));
    $("backupExport").addEventListener("click", exportBackup);
    $("backupImport").addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      e.target.value = "";
      await importBackup(file);
    });
    $("configBackupExport")?.addEventListener("click", exportConfigZip);
    $("configBackupImport")?.addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      e.target.value = "";
      await importConfigZip(file);
    });
    $("diskRefreshBtn")?.addEventListener("click", loadDiskOverview);
    $("clearCacheBtn")?.addEventListener("click", clearCacheTemp);
    $("componentsRefreshBtn")?.addEventListener("click", async () => {
      await loadComponents(true);
      toast("อัปเดตสถานะคอมโพเนนต์แล้ว");
    });
    $("componentsCheckUpdatesBtn")?.addEventListener("click", async () => {
      const res = await loadComponentUpdates(true);
      if (!res) {
        toast(`เช็คอัปเดตไม่สำเร็จ: ${state.components.updatesError || "?"}`, true);
        return;
      }
      const comps = Object.values(res.components || {});
      const avail = comps.filter((c) => c && c.update_available).length;
      toast(avail ? `พบอัปเดต ${avail} รายการ` : "ทุกคอมโพเนนต์เป็นเวอร์ชันล่าสุดแล้ว", false);
    });
    $("cloudflareTokenForm")?.addEventListener("submit", (e) => {
      e.preventDefault();
      saveCloudflareToken();
    });
    $("cloudflareTokenToggleBtn")?.addEventListener("click", () => {
      state.components.cloudflareTokenVisible = !state.components.cloudflareTokenVisible;
      renderComponentsPanel();
      const input = $("cloudflareTokenInput");
      if (input) input.focus();
    });
    $("componentsGrid")?.addEventListener("click", (e) => {
      const delBtn = e.target.closest("[data-component-delete]");
      if (delBtn) {
        startComponentUninstall(delBtn.dataset.componentDelete);
        return;
      }
      const updateBtn = e.target.closest("[data-component-update]");
      if (updateBtn) {
        startComponentUpdate(updateBtn.dataset.componentUpdate);
        return;
      }
      const btn = e.target.closest("[data-component-install]");
      if (btn) startComponentInstall(btn.dataset.componentInstall);
    });
    $("strataFlowRefresh")?.addEventListener("click", async () => {
      const res = await Promise.allSettled([
        api("/api/components/status?refresh=1").then((r) => {
          state.components.data = r.components || {};
          state.components.loaded = true;
          state.components.error = null;
          applyComponentsVisibility();
          renderComponentsPanel();
          return r;
        }),
        loadStrataFlow(true),
      ]);
      if (res[0].status === "rejected") toast(`รีเฟรชสถานะคอมโพเนนต์ไม่สำเร็จ: ${res[0].reason?.message || "?"}`, true);
      else toast("อัปเดตสถานะ Strata แล้ว");
    });
    $("strataInstallBtn")?.addEventListener("click", () => startComponentInstall("strata"));
    $("strataLoadBtn")?.addEventListener("click", loadModelViaStrata);
    $("strataStopBtn")?.addEventListener("click", stopStrataFromFlow);
    $("tailscaleRefreshBtn")?.addEventListener("click", async () => {
      await Promise.allSettled([loadTailscaleStatus(true), loadComponents(true)]);
      toast("อัปเดตสถานะ Tailscale แล้ว");
    });
    $("tailscaleInstallBtn")?.addEventListener("click", () => startComponentInstall("tailscale"));
    $("tailscaleLoginForm")?.addEventListener("submit", tailscaleLoginSubmit);
    $("tailscaleCancelBtn")?.addEventListener("click", tailscaleCancelLogin);
    $("tailscaleDownBtn")?.addEventListener("click", () => tailscaleAction("down"));
    $("tailscaleLogoutBtn")?.addEventListener("click", () => tailscaleAction("logout"));
    $("tailscaleCopyLogin")?.addEventListener("click", tailscaleCopyLoginUrl);
    $("mcpRefreshBtn")?.addEventListener("click", async () => {
      await loadMcpStatus(true);
      toast("อัปเดตสถานะ MCP แล้ว");
    });
    $("mcpSaveBtn")?.addEventListener("click", saveMcpConfig);
    $("mcpToggleTokenBtn")?.addEventListener("click", () => {
      state.mcp.showToken = !state.mcp.showToken;
      renderMcpStatus();
    });
    $("mcpCopyTokenBtn")?.addEventListener("click", mcpCopyToken);
    $("mcpCopyConfigBtn")?.addEventListener("click", mcpCopyConfig);
    document.addEventListener("click", (e) => {
      const openComp = e.target.closest("[data-open-components]");
      if (openComp) {
        e.preventDefault();
        setTab("setup");
        const panel = $("componentsPanel");
        if (panel) {
          panel.scrollIntoView({ behavior: "smooth", block: "start" });
          panel.classList.add("flash-focus");
          setTimeout(() => panel.classList.remove("flash-focus"), 1400);
        }
        return;
      }
      const openStrata = e.target.closest("[data-open-strata]");
      if (openStrata) {
        e.preventDefault();
        setTab("settings");
        setSettingsTab("general");
        const panel = $("strataPanel");
        if (panel) {
          panel.scrollIntoView({ behavior: "smooth", block: "start" });
          panel.classList.add("flash-focus");
          setTimeout(() => panel.classList.remove("flash-focus"), 1400);
        }
      }
    });
    $("componentsJobHide")?.addEventListener("click", () => $("componentsJobBox")?.classList.add("hidden"));
    $("saveOwImages").addEventListener("click", saveOwImageSettings);
    $("syncOwImages").addEventListener("click", async () => { await syncOpenWebUI(); loadOwImageSettings(); loadComfySettings(); });
    $("startOwuiBtn")?.addEventListener("click", () => openWebuiAction("start"));
    $("restartOwuiBtn").addEventListener("click", () => restartService("open-webui"));
    $("comfyRefreshBtn").addEventListener("click", () => { loadComfySettings(); loadImageModels(); loadComfyStatus(true); });
    $("comfyFreeBtn").addEventListener("click", async () => { await freeImageVram(); loadComfySettings(); });
    $("restartComfyBtn").addEventListener("click", () => comfyAction("restart"));
    for (const id of ["imgComfyStartBtn", "comfyStartBtn"]) {
      $(id)?.addEventListener("click", () => comfyAction("start"));
    }
    for (const id of ["imgComfyStopBtn", "comfyStopBtn"]) {
      $(id)?.addEventListener("click", () => comfyAction("stop"));
    }
    $("rebootBtn")?.addEventListener("click", rebootMachine);
    $("rgbOffBtn").addEventListener("click", () => setRgb(false));
    $("rgbOnBtn").addEventListener("click", () => setRgb(true));
    $("rgbApplyColor").addEventListener("click", () => setRgb(true, $("rgbColor").value));
    $("rgbStatusBtn").addEventListener("click", loadRgbDevices);

    document.querySelectorAll("#serviceSwitch .seg-btn").forEach((b) => {
      b.addEventListener("click", () => {
        state.service = b.dataset.service || "comfyui";
        try { localStorage.setItem("arch-local-ai.service", state.service); } catch {}
        state.signatures.service = "";
        renderService();
      });
    });

    window.addEventListener("resize", () => {
      clearTimeout(bind.resizeT);
      bind.resizeT = setTimeout(() => { redrawSparks(); drawPowerChart(); }, 160);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (document.body.classList.contains("sidebar-open")) {
        setSidebarOpen(false);
        $("sidebarToggle")?.focus?.();
      }
      closeThemeMenu();
      for (const id of ["loadModal", "modelSettingsModal", "presetModal"]) {
        const el = $(id);
        if (el && !el.classList.contains("hidden")) el.classList.add("hidden");
      }
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) return;
      refreshStatus();
      if (state.activeTab === "overview") pollLiveState();
      if (["models", "chat"].includes(state.activeTab)) refreshModels();
      redrawSparks();
      drawPowerChart();
    });
  }

  async function init() {
    bind();
    applyComponentsVisibility();
    const webuiUrl = `${location.protocol}//${location.hostname}:3000`;
    for (const id of ["openWebuiBtn", "heroOpenWebui"]) {
      const el = $(id);
      if (el) el.href = webuiUrl;
    }
    setHfKind(state.hf.kind);
    try {
      const savedDlTab = localStorage.getItem("arch-local-ai.downloads.tab");
      if (savedDlTab) state.downloadTab = savedDlTab;
    } catch {}
    setDownloadTab(state.downloadTab);
    try {
      const savedSettingsTab = localStorage.getItem("arch-local-ai.settings.tab");
      if (SETTINGS_TAB_NAMES.includes(savedSettingsTab)) state.settingsTab = savedSettingsTab;
    } catch {}
    setSettingsTab(state.settingsTab || "general");
    initChatHistory();
    let savedTab = null;
    try { savedTab = localStorage.getItem("arch-local-ai.tab"); } catch {}
    const initial = tabFromHash() || (TAB_NAMES.includes(savedTab) ? savedTab : "overview");
    try { history.replaceState(null, "", `#${initial}`); } catch {}
    setTab(initial);

    await Promise.allSettled([
      refreshStatus(),
      refreshModels(),
      loadConfig(),
      loadApi(),
      loadUsage(),
      loadPresets(),
      loadBenchmarks(),
      loadIdle(),
      loadPowerSettings(),
      loadAuthInfo(),
      loadSetupStatus(),
      loadComponents(),
      loadStrataFlow(),
      loadLogsMeta(),
      loadPower(),
      loadHealth(),
      loadSystemOps(false),
      loadDeleteAiPlan(),
    ]);
    renderLive();
    loadLogs();

    setInterval(refreshStatus, 1000);
    setInterval(() => {
      if (
        !document.hidden &&
        ["models", "chat"].includes(state.activeTab) &&
        !isCompanionUiBusy()
      ) {
        refreshModels();
      }
    }, 5000);
    setInterval(() => {
      if (!document.hidden && state.activeTab === "logs" && $("logAuto").checked) loadLogs();
    }, 2500);
    setInterval(() => {
      if (!document.hidden && state.activeTab === "api") loadUsage();
    }, 10000);
    setInterval(() => {
      if (!document.hidden && state.activeTab === "overview") pollLiveState();
    }, 250);
    setInterval(() => {
      if (!document.hidden && state.activeTab === "overview") pollLiveFromUsage();
    }, 5000);
    setInterval(() => {
      if (!document.hidden && state.activeTab === "overview") loadPower();
    }, 15000);
    setInterval(() => {
      if (!document.hidden && state.activeTab === "downloads") loadHfJobs();
    }, 2000);
    setInterval(() => {
      if (!document.hidden && state.activeTab === "images") loadHfJobs();
    }, 5000);
    setInterval(() => {
      if (!document.hidden && state.activeTab === "tailscale") loadTailscaleStatus(false);
    }, 3000);
    setInterval(() => {
      if (!document.hidden && state.activeTab === "overview") {
        loadComfyStatus().then(() => { state.signatures.service = ""; renderService(); });
      }
    }, 25000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
