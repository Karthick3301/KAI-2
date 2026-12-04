/* KAI v1 Tactical HUD Logic — Offline Vanilla JS */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);

  /* ---------- Core State ---------- */
  let currentState = "IDLE"; // IDLE | LISTENING | THINKING | SPEAKING
  let hudVisualMode = localStorage.getItem("kai-hud-visual") || "holo"; // holo | reactor
  let isBusy = false;
  let speakEnabled = localStorage.getItem("kai-hud-speak") === "on";
  let replyChimeEnabled = true;
  let sharedVoiceUri = "";
  let sharedAccentHex = "";
  let colorWheelCtl = null;
  let didMigrateSettings = false;
  let streamAbort = null;
  let cachedState = {};
  let selectedMicDevice = "";
  let micState = "idle"; // "idle" | "listening" | "transcribing"
  let micSessionToken = 0;
  let micMaxTimer = 0;
  let micNoticeTimer = 0;
  let activeUtterances = 0;

  /* ---------- Accent Color Wheel & Theme ---------- */
  function applyAccentColor(hex) {
    const norm = window.KaiSharedSettings ? window.KaiSharedSettings.normalizeHex(hex) : hex;
    sharedAccentHex = norm || "";
    if (window.KaiSharedSettings) {
      window.KaiSharedSettings.applyAccent(sharedAccentHex, "hud");
    }
  }
  applyAccentColor(localStorage.getItem("kai-hud-accent") || "");

  /* ---------- Clock & Date ---------- */
  function updateClock() {
    const now = new Date();
    const h = String(now.getHours()).padStart(2, "0");
    const m = String(now.getMinutes()).padStart(2, "0");
    const s = String(now.getSeconds()).padStart(2, "0");
    if ($("liveClock")) $("liveClock").textContent = `${h}:${m}:${s}`;
    if ($("liveDate")) {
      $("liveDate").textContent = now.toLocaleDateString("en-GB", {
        weekday: "short",
        day: "2-digit",
        month: "short",
        year: "numeric",
      });
    }
  }
  setInterval(updateClock, 1000);
  updateClock();

  /* ---------- Fullscreen ---------- */
  function toggleFullscreen() {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen().catch(() => {});
    } else {
      document.exitFullscreen().catch(() => {});
    }
  }
  if ($("fullscreenBtn")) $("fullscreenBtn").onclick = toggleFullscreen;
  if ($("menuFullscreenBtn")) $("menuFullscreenBtn").onclick = () => { closeAllMenus(); toggleFullscreen(); };

  /* ---------- Audio Chime (Web Audio API) ---------- */
  function playKaiChime(force) {
    if (window.KaiSharedSettings) {
      window.KaiSharedSettings.playReplyChime(replyChimeEnabled, force);
    }
  }

  /* ---------- State Management ---------- */
  function setState(state) {
    currentState = state;
    const badge = $("statusBadge");
    const txt = $("statusText");
    const lbl = $("orbLabel");
    if (badge) badge.className = `status-badge ${state.toLowerCase()}`;
    if (txt) txt.textContent = state;
    if (lbl) lbl.textContent = state;
  }

  /* ---------- 3D Wireframe Sphere + Orbital Rings + Equalizer ---------- */
  const orbCanvas = $("orbCanvas");
  let phase = 0;
  const particles = Array.from({ length: 44 }, () => ({
    x: Math.random(),
    y: Math.random(),
    r: 0.7 + Math.random() * 1.4,
    v: 0.0003 + Math.random() * 0.0007,
  }));

  function getStateColor(state) {
    if (state === "LISTENING") return { main: "#18dc7a", rgb: "24, 220, 122" };
    if (state === "THINKING") return { main: "#ff9f1a", rgb: "255, 159, 26" };
    if (state === "MUTED") return { main: "#ff3b5c", rgb: "255, 59, 92" };
    const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent-cyan").trim() || "#00d4ff";
    const rgb = getComputedStyle(document.documentElement).getPropertyValue("--accent-cyan-rgb").trim() || "0, 212, 255";
    return { main: accent, rgb };
  }

  function renderOrb() {
    if (!orbCanvas) return;
    const ctx = orbCanvas.getContext("2d");
    if (!ctx) return;
    const w = orbCanvas.width;
    const h = orbCanvas.height;
    const cx = w / 2;
    const cy = h * 0.41;

    ctx.clearRect(0, 0, w, h);

    const speed =
      currentState === "THINKING" ? 0.045 :
      currentState === "SPEAKING" ? 0.036 :
      currentState === "LISTENING" ? 0.02 :
      currentState === "MUTED" ? 0.004 : 0.012;
    phase += speed;

    const palette = getStateColor(currentState);
    const accentCyan = getComputedStyle(document.documentElement).getPropertyValue("--accent-cyan").trim() || "#00d4ff";
    const accentRgb = getComputedStyle(document.documentElement).getPropertyValue("--accent-cyan-rgb").trim() || "0, 212, 255";

    // Ambient particles
    particles.forEach((p) => {
      p.y -= p.v;
      if (p.y < 0) p.y = 1;
      ctx.beginPath();
      ctx.arc(p.x * w, p.y * h * 0.85, p.r, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${palette.rgb}, 0.28)`;
      ctx.fill();
    });

    // Perspective floor grid
    ctx.save();
    ctx.strokeStyle = `rgba(${accentRgb}, 0.09)`;
    ctx.lineWidth = 1;
    const horizonY = h * 0.78;
    for (let i = -6; i <= 6; i++) {
      ctx.beginPath();
      ctx.moveTo(cx + i * 24, horizonY);
      ctx.lineTo(cx + i * 70, h);
      ctx.stroke();
    }
    for (let j = 0; j < 5; j++) {
      const y = horizonY + (j * j * 4.5);
      ctx.beginPath();
      ctx.moveTo(16, y);
      ctx.lineTo(w - 16, y);
      ctx.stroke();
    }
    ctx.restore();

    // Base holographic projection rings beneath sphere
    for (let i = 0; i < 3; i++) {
      ctx.beginPath();
      ctx.ellipse(cx, cy + 92, 130 - i * 32, 34 - i * 8, 0, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(${palette.rgb}, ${0.28 - i * 0.07})`;
      ctx.lineWidth = 1;
      ctx.stroke();
    }

    if (hudVisualMode === "reactor") {
      // Reactor Core Mode
      const pulse = 1 + Math.sin(phase * 2) * (currentState === "SPEAKING" ? 0.1 : 0.04);
      const R = 64 * pulse;
      for (let k = 0; k < 3; k++) {
        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(phase * (k % 2 === 0 ? 1 : -1.4));
        ctx.beginPath();
        ctx.arc(0, 0, R + k * 20, 0, Math.PI * 1.45);
        ctx.strokeStyle = k === 1 ? palette.main : `rgba(${accentRgb}, 0.65)`;
        ctx.lineWidth = k === 0 ? 4 : 2;
        ctx.stroke();
        ctx.restore();
      }
      const g = ctx.createRadialGradient(cx, cy, 4, cx, cy, R);
      g.addColorStop(0, `rgba(${palette.rgb}, 0.85)`);
      g.addColorStop(1, `rgba(${palette.rgb}, 0)`);
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, Math.PI * 2);
      ctx.fill();
    } else {
      // 3D Wireframe Sphere Mode
      const R = 58 + (currentState === "SPEAKING" ? Math.sin(phase * 4) * 4 : 0);
      const grad = ctx.createRadialGradient(cx, cy, 4, cx, cy, R * 1.35);
      grad.addColorStop(0, `rgba(${palette.rgb}, 0.55)`);
      grad.addColorStop(0.55, `rgba(${accentRgb}, 0.16)`);
      grad.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(cx, cy, R * 1.35, 0, Math.PI * 2);
      ctx.fill();

      // Latitude lines
      for (let lat = -2; lat <= 2; lat++) {
        const yOff = (lat / 3) * R;
        const rx = Math.sqrt(Math.max(1, R * R - yOff * yOff));
        ctx.beginPath();
        ctx.ellipse(cx, cy + yOff, rx, rx * 0.25, 0, 0, Math.PI * 2);
        ctx.strokeStyle = `rgba(${accentRgb}, 0.35)`;
        ctx.lineWidth = 1;
        ctx.stroke();
      }

      // Rotating longitude meridians
      for (let lon = 0; lon < 6; lon++) {
        const ang = (lon / 6) * Math.PI + phase * 0.8;
        const rx = Math.abs(Math.cos(ang)) * R;
        ctx.beginPath();
        ctx.ellipse(cx, cy, Math.max(2, rx), R, 0, 0, Math.PI * 2);
        ctx.strokeStyle = `rgba(${accentRgb}, 0.32)`;
        ctx.lineWidth = 1;
        ctx.stroke();
      }

      // Outer sphere rim
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(${accentRgb}, 0.7)`;
      ctx.lineWidth = 1.4;
      ctx.stroke();

      // Tilted orbital rings + orbiting nodes
      const drawOrbit = (rx, ry, tilt, spd, color) => {
        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(tilt);
        ctx.beginPath();
        ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2);
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.2;
        ctx.stroke();
        const nx = Math.cos(phase * spd) * rx;
        const ny = Math.sin(phase * spd) * ry;
        ctx.beginPath();
        ctx.arc(nx, ny, 3.2, 0, Math.PI * 2);
        ctx.fillStyle = palette.main;
        ctx.fill();
        ctx.restore();
      };
      drawOrbit(138, 36, 0.06, 1.3, `rgba(${accentRgb}, 0.38)`);
      drawOrbit(118, 32, -0.68, -1.7, `rgba(${palette.rgb}, 0.72)`);
    }

    // Bottom Equalizer Waveform Bar
    const eqY = h - 18;
    const bars = 36;
    const eqW = 260;
    const startX = cx - eqW / 2;
    for (let i = 0; i < bars; i++) {
      let amp = 2;
      if (currentState === "SPEAKING") amp = 4 + Math.abs(Math.sin(phase * 4 + i * 0.45)) * 16;
      else if (currentState === "LISTENING") amp = 3 + Math.abs(Math.sin(phase * 2.5 + i * 0.35)) * 9;
      else if (currentState === "THINKING") amp = 3 + Math.abs(Math.cos(phase * 5 + i * 0.3)) * 11;
      else if (currentState === "MUTED") amp = 1.5;
      else amp = 2 + Math.abs(Math.sin(phase + i * 0.25)) * 3;

      ctx.fillStyle = `rgba(${palette.rgb}, ${currentState === "MUTED" ? 0.35 : 0.75})`;
      ctx.fillRect(startX + i * (eqW / bars), eqY - amp / 2, 4, amp);
    }

    requestAnimationFrame(renderOrb);
  }
  requestAnimationFrame(renderOrb);

  /* ---------- Telemetry Polling (/api/system?extended=1) ---------- */
  const netHistory = new Array(28).fill(0);

  function updateGauge(circle, textEl, value, unit) {
    const block = circle && circle.closest ? circle.closest(".gauge-block") : null;
    if (value === null || value === undefined || isNaN(value)) {
      if (block) block.hidden = true;
      if (textEl) textEl.textContent = "N/A";
      if (circle) circle.style.strokeDashoffset = "251.2";
      return;
    }
    if (block) block.hidden = false;
    const val = Math.max(0, Math.min(100, Math.round(value)));
    if (textEl) textEl.textContent = `${val}${unit || "%"}`;
    if (circle) circle.style.strokeDashoffset = String(251.2 - (val / 100) * 251.2);
  }

  function drawNetGraph() {
    const netCanvas = $("netCanvas");
    if (!netCanvas) return;
    const ctx = netCanvas.getContext("2d");
    if (!ctx) return;
    const w = netCanvas.width;
    const h = netCanvas.height;
    ctx.clearRect(0, 0, w, h);

    const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent-cyan").trim() || "#00d4ff";
    const accentRgb = getComputedStyle(document.documentElement).getPropertyValue("--accent-cyan-rgb").trim() || "0, 212, 255";
    const max = Math.max(10, ...netHistory);
    const step = w / (netHistory.length - 1);

    ctx.beginPath();
    ctx.strokeStyle = accent;
    ctx.lineWidth = 1.5;
    for (let i = 0; i < netHistory.length; i++) {
      const x = i * step;
      const y = h - (netHistory[i] / max) * (h - 6) - 3;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();

    ctx.lineTo(w, h);
    ctx.lineTo(0, h);
    ctx.closePath();
    const grad = ctx.createLinearGradient(0, 0, 0, h);
    grad.addColorStop(0, `rgba(${accentRgb}, 0.22)`);
    grad.addColorStop(1, `rgba(${accentRgb}, 0)`);
    ctx.fillStyle = grad;
    ctx.fill();
  }

  function formatUptime(sec) {
    if (sec === null || sec === undefined) return "--";
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    const h = Math.floor(m / 60);
    if (h > 0) return `${String(h).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }

  async function pollSystem() {
    try {
      const res = await fetch("/api/system?extended=1", { cache: "no-store" });
      if (!res.ok) return;
      const d = await res.json();

      updateGauge($("cpuCircle"), $("cpuVal"), d.cpu_percent, "%");
      updateGauge($("memCircle"), $("memVal"), d.memory_percent, "%");
      updateGauge($("gpuCircle"), $("gpuVal"), d.gpu_percent, "%");
      updateGauge($("tempCircle"), $("tempVal"), d.temp_c, "°");

      if (d.network_kbps !== null && d.network_kbps !== undefined) {
        const rateStr = `${Number(d.network_kbps).toFixed(1)} KB/s`;
        if ($("netRateText")) $("netRateText").textContent = rateStr;
        if ($("statusNet")) $("statusNet").textContent = rateStr;
        netHistory.shift();
        netHistory.push(Number(d.network_kbps) || 0);
      }
      drawNetGraph();

      if ($("statusUptime")) $("statusUptime").textContent = formatUptime(d.uptime_seconds);
      if ($("statusProcs")) $("statusProcs").textContent = d.process_count != null ? String(d.process_count) : "N/A";
      if ($("statusPlatform")) $("statusPlatform").textContent = d.platform || "WINDOWS";
    } catch (e) {}
  }
  setInterval(pollSystem, 2000);
  pollSystem();

  /* ---------- Communications Log & Recent Activity ---------- */
  function renderRecentActivity(items) {
    const listEl = $("recentActivityList");
    if (!listEl) return;
    listEl.innerHTML = "";
    if (!Array.isArray(items) || items.length === 0) {
      const empty = document.createElement("div");
      empty.className = "tasks-empty";
      empty.textContent = "No recent activity";
      listEl.appendChild(empty);
      return;
    }
    items.forEach((item) => {
      const row = document.createElement("div");
      row.className = "activity-row";
      const tm = document.createElement("span");
      tm.className = "activity-time";
      tm.textContent = item.time || "";
      const lbl = document.createElement("span");
      lbl.className = "activity-label";
      lbl.textContent = item.label || "";
      lbl.title = item.label || "";
      const st = document.createElement("span");
      const statusText = item.status === "failed" ? "failed" : "ok";
      st.className = `activity-status ${statusText}`;
      st.textContent = statusText;
      row.append(tm, lbl, st);
      listEl.appendChild(row);
    });
  }

  async function loadActivity() {
    try {
      const res = await fetch("/api/activity", { cache: "no-store" });
      if (!res.ok) return;
      const items = await res.json();
      renderRecentActivity(items);
    } catch (e) {}
  }

  function formatTime() {
    const d = new Date();
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}:${String(d.getSeconds()).padStart(2, "0")}`;
  }

  function renderMessageBody(bodyEl, text) {
    if (!bodyEl) return;
    if (window.KaiMarkdown && typeof window.KaiMarkdown.renderToElement === "function") {
      window.KaiMarkdown.renderToElement(bodyEl, text);
    } else {
      bodyEl.textContent = text;
    }
  }

  if (window.KaiMarkdown && $("chatLog")) {
    window.KaiMarkdown.installLinkHandler($("chatLog"));
  }

  function appendMessage(sender, text) {
    const chatLog = $("chatLog");
    if (!chatLog) return document.createElement("div");

    const row = document.createElement("div");
    const cls = sender === "YOU" ? "user" : sender === "KAI" ? "kai" : "system";
    row.className = `chat-msg ${cls}`;

    const meta = document.createElement("div");
    meta.className = "msg-meta";
    const sSpan = document.createElement("span");
    sSpan.className = "msg-sender";
    sSpan.textContent = sender === "SYSTEM" ? "SYS" : sender;
    const tSpan = document.createElement("span");
    tSpan.className = "msg-time";
    tSpan.textContent = formatTime();
    meta.append(sSpan, tSpan);

    const body = document.createElement("div");
    body.className = "msg-body";
    renderMessageBody(body, text);

    row.append(meta, body);
    chatLog.appendChild(row);
    chatLog.scrollTop = chatLog.scrollHeight;
    return body;
  }

  if ($("clearLogBtn")) {
    $("clearLogBtn").onclick = () => {
      if ($("chatLog")) {
        $("chatLog").innerHTML = "";
        appendMessage("SYSTEM", "Communications buffer cleared.");
      }
    };
  }

  function appendApprovalCard(ev) {
    const chatLog = $("chatLog");
    if (!chatLog) return;
    const card = document.createElement("div");
    card.className = "approval-card";
    const txt = document.createElement("div");
    txt.style.fontSize = "11px";
    txt.textContent = ev.message;

    const actions = document.createElement("div");
    actions.className = "approval-actions";
    const allowBtn = document.createElement("button");
    allowBtn.type = "button";
    allowBtn.className = "hud-btn primary";
    allowBtn.textContent = "ALLOW";
    const denyBtn = document.createElement("button");
    denyBtn.type = "button";
    denyBtn.className = "hud-btn danger";
    denyBtn.textContent = "DENY";

    const sendDecision = async (allow) => {
      allowBtn.disabled = true;
      denyBtn.disabled = true;
      txt.textContent += allow ? " [ALLOWED]" : " [DENIED]";
      await fetch("/api/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: ev.id, allow }),
      });
    };
    allowBtn.onclick = () => sendDecision(true);
    denyBtn.onclick = () => sendDecision(false);
    actions.append(allowBtn, denyBtn);
    card.append(txt, actions);
    chatLog.appendChild(card);
    chatLog.scrollTop = chatLog.scrollHeight;
  }

  /* ---------- State Load & Docs ---------- */
  function renderDocs(docs) {
    const wrap = $("loadedDocsWrap");
    if (!wrap) return;
    wrap.innerHTML = "";
    const list = Array.isArray(docs) ? docs : [];
    if (list.length === 0) {
      wrap.innerHTML = '<span id="loadedDocsText" class="loaded-docs-empty">No file loaded</span>';
      return;
    }
    list.forEach((d) => {
      const chip = document.createElement("span");
      chip.className = "doc-chip";
      chip.textContent = d.name;
      const x = document.createElement("button");
      x.type = "button";
      x.textContent = "×";
      x.title = "Remove attached file";
      x.onclick = async () => {
        const res = await fetch("/api/docs/remove", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: d.name }),
        });
        if (res.ok) {
          const snap = await res.json();
          renderDocs(snap.docs);
        }
      };
      chip.appendChild(x);
      wrap.appendChild(chip);
    });
  }

  function syncNewChatButton() {
    const btn = $("newChatBtn");
    if (!btn) return;
    if (isBusy) {
      btn.disabled = false;
      return;
    }
    const hasHistory = Array.isArray(cachedState.history) && cachedState.history.length > 0;
    btn.disabled = !hasHistory;
  }
  function applyAppState(state, loadHistory, emptyHistoryMessage = null) {
    cachedState = state || {};
    const name = state.name || "KAI";
    if ($("brandTitle")) $("brandTitle").textContent = name.toUpperCase();
    if ($("coreAssistantName")) $("coreAssistantName").textContent = name.toUpperCase();

    if ($("hudChatTitle")) {
      const title = state.chat_title || "New chat";
      $("hudChatTitle").textContent = title;
      $("hudChatTitle").title = title;
    }

    const engineLabel = `${state.model || "--"} // ${state.provider || "--"}`;
    if ($("footerModel")) $("footerModel").textContent = engineLabel;
    if ($("statusEngine")) $("statusEngine").textContent = (state.model || "--").toUpperCase();

    if ($("toolsFlagDot") && $("toolsFlagText")) {
      const on = Boolean(state.tools);
      $("toolsFlagDot").classList.toggle("on", on);
      $("toolsFlagText").textContent = on ? "ON" : "OFF";
    }
    if ($("desktopFlagDot") && $("desktopFlagText")) {
      const dt = Boolean(state.desktop_control);
      $("desktopFlagDot").classList.toggle("on", dt);
      $("desktopFlagText").textContent = dt ? "ON" : "OFF";
    }
    renderDocs(state.docs);
    syncNewChatButton();

    if (state.settings && typeof state.settings === "object") {
      if ("accent_color" in state.settings) applyAccentColor(state.settings.accent_color || "");
      if ("read_aloud" in state.settings) {
        speakEnabled = Boolean(state.settings.read_aloud);
        applySpeakToggle();
      }
      if ("voice_uri" in state.settings) sharedVoiceUri = state.settings.voice_uri || "";
      if ("reply_chime" in state.settings) replyChimeEnabled = Boolean(state.settings.reply_chime);
      if ("mic_device" in state.settings) selectedMicDevice = state.settings.mic_device || "";
    }

    if (loadHistory) {
      const hasHistory = Array.isArray(state.history) && state.history.length > 0;
      if ((emptyHistoryMessage !== null || hasHistory) && $("chatLog")) {
        $("chatLog").innerHTML = "";
      }
      if (hasHistory) {
        state.history.forEach((m) => {
          appendMessage(m.role === "assistant" ? "KAI" : "YOU", m.content);
        });
      } else if (emptyHistoryMessage) {
        appendMessage("SYSTEM", emptyHistoryMessage);
      }
    }
  }

  async function postSharedSettings(payload) {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return null;
    return await res.json();
  }

  async function loadState(loadHistory = true) {
    try {
      const res = await fetch("/api/state", { cache: "no-store" });
      if (!res.ok) return;
      let st = await res.json();
      if (!didMigrateSettings && window.KaiSharedSettings && st && st.settings) {
        didMigrateSettings = true;
        const migrated = await window.KaiSharedSettings.migrateLocalSettings(st.settings, postSharedSettings);
        if (migrated && migrated.settings) st = migrated;
      }
      applyAppState(st, loadHistory);
    } catch (e) {}
  }
  loadState(true);

  let isStartingNewChat = false;
  async function waitUntilNotBusy(timeoutMs = 5000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      try {
        const res = await fetch("/api/state", { cache: "no-store" });
        if (res.ok) {
          const st = await res.json();
          if (!st.busy) return true;
        }
      } catch (e) {}
      await new Promise((r) => setTimeout(r, 150));
    }
    return false;
  }

  async function stopActiveReplyIfBusy(confirmMessage, timeoutErrorMessage) {
    if (!isBusy) return true;
    if (!window.confirm(confirmMessage)) return false;
    interruptAll();
    const free = await waitUntilNotBusy(5000);
    if (!free) {
      appendMessage("SYSTEM", timeoutErrorMessage);
      return false;
    }
    return true;
  }

  async function startNewChat() {
    if (isStartingNewChat) return;
    resetHudMic(true);
    speakReset();
    const hasHistory = Array.isArray(cachedState.history) && cachedState.history.length > 0;
    if (!isBusy && !hasHistory) return;

    if (isBusy) {
      const ok = await stopActiveReplyIfBusy(
        "KAI is still replying. Stop the current reply and start a new chat?",
        "Error: KAI is still busy. Could not start a new chat."
      );
      if (!ok) return;
    }

    isStartingNewChat = true;
    try {
      const res = await fetch("/api/chat/new", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.error) {
        appendMessage("SYSTEM", `Error starting new chat: ${data.error || `HTTP ${res.status}`}`);
        return;
      }
      applyAppState(data, true, "New chat started.");
      setState("IDLE");
      if (cmdInput) cmdInput.focus();
    } catch (e) {
      appendMessage("SYSTEM", `Error starting new chat: ${e.message}`);
    } finally {
      isStartingNewChat = false;
      syncNewChatButton();
    }
  }

  if ($("newChatBtn")) {
    $("newChatBtn").onclick = startNewChat;
  }

  /* ---------- Drag-and-Drop File Upload ---------- */
  const dropZone = $("dropZone");
  const fileInput = $("fileInput");

  function readFileAsBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || "").split(",")[1] || "");
      reader.onerror = () => reject(reader.error || new Error("Failed to read file"));
      reader.readAsDataURL(file);
    });
  }

  async function uploadFiles(files) {
    for (const file of files) {
      try {
        const b64 = await readFileAsBase64(file);
        const res = await fetch("/api/upload", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: file.name, data: b64 }),
        });
        if (res.ok) {
          const snap = await res.json();
          renderDocs(snap.docs);
          appendMessage("SYSTEM", `Loaded file: ${file.name}`);
        } else {
          appendMessage("SYSTEM", `Failed to load ${file.name}`);
        }
      } catch (e) {
        appendMessage("SYSTEM", `Failed to load ${file.name}`);
      }
    }
  }

  if (dropZone && fileInput) {
    dropZone.onclick = () => fileInput.click();
    fileInput.onchange = () => {
      if (fileInput.files.length) uploadFiles(fileInput.files);
      fileInput.value = "";
    };
    dropZone.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropZone.classList.add("dragover");
    });
    dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));
    dropZone.addEventListener("drop", (e) => {
      e.preventDefault();
      dropZone.classList.remove("dragover");
      if (e.dataTransfer && e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files);
    });
  }

  /* ---------- Tasks & Routines Switcher ---------- */
  let tasksViewMode = "routines"; // routines | tasks
  if ($("tasksModeToggle")) {
    $("tasksModeToggle").onclick = () => {
      tasksViewMode = tasksViewMode === "routines" ? "tasks" : "routines";
      if ($("tasksPanelTitle")) $("tasksPanelTitle").textContent = tasksViewMode.toUpperCase();
      $("tasksModeToggle").textContent = tasksViewMode === "routines" ? "TASKS" : "ROUTINES";
      if ($("routinesView")) $("routinesView").hidden = tasksViewMode !== "routines";
      if ($("tasksView")) $("tasksView").hidden = tasksViewMode !== "tasks";
    };
  }

  function formatTimeLeft(dueTs) {
    const diffSec = dueTs * 1000 - Date.now();
    if (diffSec <= 0) return "due now";
    const diffMin = Math.round(diffSec / 60000);
    if (diffMin < 60) return `in ${diffMin} min`;
    const h = Math.floor(diffMin / 60);
    return diffMin % 60 ? `in ${h}h ${diffMin % 60}m` : `in ${h}h`;
  }

  async function loadTasks() {
    try {
      const [remsRes, routsRes] = await Promise.all([
        fetch("/api/reminders", { cache: "no-store" }),
        fetch("/api/routines", { cache: "no-store" }),
      ]);
      const reminders = remsRes.ok ? ((await remsRes.json()).reminders || []) : [];
      const routines = routsRes.ok ? ((await routsRes.json()).routines || []) : [];

      if ($("tasksCountBadge")) $("tasksCountBadge").textContent = String(reminders.length + routines.length);

      const morningOn = routines.some((r) => r.enabled && /morning brief/i.test(r.title));
      if ($("morningBriefState")) $("morningBriefState").textContent = morningOn ? "ON" : "OFF";

      const rList = $("remindersList");
      if (rList) {
        rList.innerHTML = "";
        if (!reminders.length) {
          rList.innerHTML = '<div class="tasks-empty">No background tasks yet.</div>';
        } else {
          reminders.forEach((r) => {
            const item = document.createElement("div");
            item.className = "task-item";
            const info = document.createElement("div");
            info.className = "task-info";
            const msg = document.createElement("div");
            msg.className = "task-msg";
            msg.textContent = r.message;
            const meta = document.createElement("div");
            meta.className = "task-meta";
            meta.textContent = `${formatTimeLeft(r.due_timestamp)} • ${r.due_at.substring(11, 16)}`;
            info.append(msg, meta);
            const del = document.createElement("button");
            del.type = "button";
            del.className = "task-del-btn";
            del.textContent = "×";
            del.onclick = async () => {
              await fetch(`/api/reminders?id=${r.id}`, { method: "DELETE" });
              loadTasks();
            };
            item.append(info, del);
            rList.appendChild(item);
          });
        }
      }

      const rtList = $("routinesList");
      if (rtList) {
        rtList.innerHTML = "";
        if (!routines.length) {
          rtList.innerHTML = '<div class="tasks-empty">No routines configured.</div>';
        } else {
          routines.forEach((rt) => {
            const item = document.createElement("div");
            item.className = "routine-item";
            const info = document.createElement("div");
            info.className = "routine-info";
            const title = document.createElement("div");
            title.className = "routine-title";
            title.textContent = rt.title;
            const meta = document.createElement("div");
            meta.className = "routine-meta";
            meta.textContent = `${rt.frequency} @ ${rt.time_str}`;
            info.append(title, meta);

            const actions = document.createElement("div");
            actions.className = "routine-actions";
            const toggleBtn = document.createElement("button");
            toggleBtn.type = "button";
            toggleBtn.className = `routine-toggle-btn ${rt.enabled ? "on" : ""}`;
            toggleBtn.textContent = rt.enabled ? "ON" : "OFF";
            toggleBtn.onclick = async () => {
              await fetch("/api/routines", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ id: rt.id, action: "toggle" }),
              });
              loadTasks();
            };
            const del = document.createElement("button");
            del.type = "button";
            del.className = "task-del-btn";
            del.textContent = "×";
            del.onclick = async () => {
              await fetch(`/api/routines?id=${rt.id}`, { method: "DELETE" });
              loadTasks();
            };
            actions.append(toggleBtn, del);
            item.append(info, actions);
            rtList.appendChild(item);
          });
        }
      }
    } catch (e) {}
  }
  setInterval(loadTasks, 10000);
  loadTasks();

  /* ---------- Browser Read-Aloud & Push-to-Talk Voice ---------- */
  let speakBuf = "";
  let inCodeBlock = false;
  let spokeCodeNotice = false;
  let isFirstUtterance = true;

  function syncStopBtn() {
    if ($("stopBtn")) {
      $("stopBtn").disabled = !(isBusy || micState === "listening" || activeUtterances > 0);
    }
  }

  function applySpeakToggle() {
    if ($("statusVoice")) $("statusVoice").textContent = speakEnabled ? "BROWSER" : "OFF";
    if ($("speakToggleBtn")) {
      $("speakToggleBtn").setAttribute("aria-pressed", String(speakEnabled));
      $("speakToggleBtn").textContent = speakEnabled ? "READ ALOUD: ON" : "READ ALOUD: OFF";
      $("speakToggleBtn").classList.toggle("active", speakEnabled);
    }
  }
  applySpeakToggle();

  function cleanForSpeech(text) {
    let s = (text || "").replace(/```[\s\S]*?```/g, " Here is the code snippet. ");
    s = s.replace(/`([^`]+)`/g, "$1");
    s = s.replace(/\[([^\]]+)\]\((?:https?:\/\/|www\.)[^)]+\)/g, "$1");
    s = s.replace(/https?:\/\/\S+|www\.\S+/gi, "");
    s = s.replace(/^\s{0,3}(?:#{1,6}\s+|>\s+|[-*+]\s+)/gm, "");
    s = s.replace(/(\*{1,3}|_{1,3}|~~)/g, "");
    s = s.replace(/\s+/g, " ").trim();
    return s;
  }

  function findSentenceSplit(str, minLen) {
    if (str.length < minLen) return -1;
    const re = /[.!?](?:\s+|$)/g;
    let m;
    while ((m = re.exec(str)) !== null) {
      if (m.index + 1 >= minLen) return m.index + m[0].length;
    }
    if (str.length > 600) {
      const cut = str.lastIndexOf(" ", 600);
      if (cut >= 200) return cut + 1;
    }
    return -1;
  }

  function speakUtter(text) {
    if (!speakEnabled || !("speechSynthesis" in window)) return;
    const cleaned = cleanForSpeech(text);
    if (!cleaned) return;
    const u = new SpeechSynthesisUtterance(cleaned);
    if (sharedVoiceUri) {
      const match = window.speechSynthesis.getVoices().find((v) => v.voiceURI === sharedVoiceUri);
      if (match) u.voice = match;
    }
    u.onstart = () => {
      activeUtterances++;
      if (!isBusy && micState === "idle") setState("SPEAKING");
      syncStopBtn();
    };
    const onDone = () => {
      activeUtterances = Math.max(0, activeUtterances - 1);
      if (activeUtterances === 0 && !isBusy && micState === "idle") setState("IDLE");
      syncStopBtn();
    };
    u.onend = onDone;
    u.onerror = onDone;
    if (window.speechSynthesis.paused) {
      try { window.speechSynthesis.resume(); } catch (e) {}
    }
    window.speechSynthesis.speak(u);
  }

  function speakReset() {
    speakBuf = "";
    inCodeBlock = false;
    spokeCodeNotice = false;
    isFirstUtterance = true;
    activeUtterances = 0;
    try {
      if (window.speechSynthesis && typeof window.speechSynthesis.cancel === "function") {
        window.speechSynthesis.cancel();
      }
    } catch (e) {}
    syncStopBtn();
  }

  function speakChunk(piece) {
    try {
      if (!speakEnabled || !piece || !("speechSynthesis" in window)) return;
      speakBuf += piece;
      for (;;) {
        speakBuf = speakBuf.replace(/^[\r\n]+/, "");
        const fenceIdx = speakBuf.indexOf("```");
        if (fenceIdx !== -1) {
          if (!inCodeBlock) {
            const before = speakBuf.slice(0, fenceIdx);
            speakBuf = speakBuf.slice(fenceIdx + 3);
            inCodeBlock = true;
            if (before.trim()) speakUtter(before);
            if (!spokeCodeNotice) {
              speakUtter("Here is the code snippet.");
              spokeCodeNotice = true;
            }
            continue;
          } else {
            speakBuf = speakBuf.slice(fenceIdx + 3);
            inCodeBlock = false;
            continue;
          }
        }
        if (inCodeBlock) {
          if (speakBuf.length > 300) speakBuf = speakBuf.slice(-150);
          break;
        }
        const minLen = isFirstUtterance ? 90 : 380;
        const cutIdx = findSentenceSplit(speakBuf, minLen);
        if (cutIdx > 0) {
          const chunk = speakBuf.slice(0, cutIdx);
          speakBuf = speakBuf.slice(cutIdx);
          isFirstUtterance = false;
          speakUtter(chunk);
          continue;
        }
        break;
      }
    } catch (e) {}
  }

  function speakFlush() {
    try {
      if (!speakEnabled || !("speechSynthesis" in window)) { speakBuf = ""; return; }
      if (!inCodeBlock && speakBuf.trim()) speakUtter(speakBuf);
      speakBuf = "";
      inCodeBlock = false;
      spokeCodeNotice = false;
      isFirstUtterance = true;
    } catch (e) { speakBuf = ""; isFirstUtterance = true; }
  }

  function speakReply(text) {
    if (!speakEnabled || !text) return;
    speakReset();
    speakChunk(text);
    speakFlush();
  }

  function setHudMicStatus(text, isError = false, autoHideMs = 0) {
    const box = $("hudMicStatus");
    if (micNoticeTimer) { clearTimeout(micNoticeTimer); micNoticeTimer = 0; }
    if (!box) return;
    if (!text) {
      box.textContent = "";
      box.style.color = "var(--accent-cyan)";
      box.hidden = true;
      return;
    }
    box.textContent = text;
    box.style.color = isError ? "#ff4d6d" : "var(--accent-cyan)";
    box.hidden = false;
    if (autoHideMs > 0) {
      micNoticeTimer = setTimeout(() => {
        if (micState === "idle") setHudMicStatus("");
      }, autoHideMs);
    }
  }

  function resetHudMic(stopServer = false) {
    const wasListening = micState === "listening";
    micSessionToken++;
    if (micMaxTimer) { clearTimeout(micMaxTimer); micMaxTimer = 0; }
    micState = "idle";
    if ($("micBtn")) {
      $("micBtn").disabled = false;
      $("micBtn").classList.remove("active");
      $("micBtn").textContent = "MIC";
      $("micBtn").setAttribute("aria-pressed", "false");
      $("micBtn").title = "Click to talk (push-to-talk)";
    }
    if ($("footerMicDot") && $("footerMicText")) {
      $("footerMicDot").className = "dot";
      $("footerMicText").textContent = "OFF";
    }
    setHudMicStatus("");
    syncStopBtn();
    if (stopServer && wasListening) {
      fetch("/api/voice/stop", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      }).catch(() => {});
    }
  }

  async function postVoiceJson(path) {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    let data = {};
    try { data = await res.json(); } catch (e) {}
    if (!res.ok || data.error) {
      throw new Error(data.error || `Request failed (HTTP ${res.status})`);
    }
    return data;
  }

  function appendHudTranscript(text) {
    const cmdInput = $("cmdInput");
    if (!cmdInput) return;
    const spoken = String(text || "").trim();
    if (!spoken) return;
    const existing = cmdInput.value;
    if (!existing) {
      cmdInput.value = spoken;
    } else if (/\s$/.test(existing)) {
      cmdInput.value = existing + spoken;
    } else {
      cmdInput.value = existing + " " + spoken;
    }
    cmdInput.style.height = "auto";
    cmdInput.style.height = Math.min(70, cmdInput.scrollHeight) + "px";
    cmdInput.focus();
  }

  async function startHudMic() {
    if (isBusy || micState !== "idle") return;
    const token = ++micSessionToken;
    micState = "listening";
    if ($("micBtn")) {
      $("micBtn").classList.add("active");
      $("micBtn").textContent = "MIC ACTIVE";
      $("micBtn").setAttribute("aria-pressed", "true");
      $("micBtn").title = "Listening... click to stop";
    }
    if ($("footerMicDot") && $("footerMicText")) {
      $("footerMicDot").className = "dot live";
      $("footerMicText").textContent = "LIVE";
    }
    setHudMicStatus("Listening...");
    setState("LISTENING");
    syncStopBtn();

    if (micMaxTimer) clearTimeout(micMaxTimer);
    micMaxTimer = setTimeout(() => {
      if (micState === "listening" && token === micSessionToken) {
        stopHudMic();
      }
    }, 120000);

    try {
      await postVoiceJson("/api/voice/start");
      if (token !== micSessionToken) {
        fetch("/api/voice/stop", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: "{}",
        }).catch(() => {});
      }
    } catch (err) {
      if (token !== micSessionToken) return;
      resetHudMic(false);
      if (!isBusy) setState("IDLE");
      setHudMicStatus(err.message || "Could not start microphone.", true, 5000);
    }
  }

  async function stopHudMic() {
    if (micState !== "listening") return;
    const token = micSessionToken;
    if (micMaxTimer) { clearTimeout(micMaxTimer); micMaxTimer = 0; }
    micState = "transcribing";
    if ($("micBtn")) {
      $("micBtn").disabled = true;
      $("micBtn").classList.remove("active");
      $("micBtn").textContent = "TRANSCRIBING";
      $("micBtn").setAttribute("aria-pressed", "false");
    }
    if ($("footerMicDot") && $("footerMicText")) {
      $("footerMicDot").className = "dot";
      $("footerMicText").textContent = "OFF";
    }
    setHudMicStatus("Transcribing...");
    setState("THINKING");
    syncStopBtn();

    try {
      const data = await postVoiceJson("/api/voice/stop");
      if (token !== micSessionToken) return;
      resetHudMic(false);
      if (!isBusy) setState("IDLE");
      const text = String(data.text || "").trim();
      if (text) {
        appendHudTranscript(text);
      } else {
        setHudMicStatus("Didn't catch that", false, 3500);
      }
    } catch (err) {
      if (token !== micSessionToken) return;
      resetHudMic(false);
      if (!isBusy) setState("IDLE");
      setHudMicStatus(err.message || "Transcription failed.", true, 5000);
    }
  }

  function interruptAll() {
    if (streamAbort) streamAbort.abort();
    speakReset();
    if (micState !== "idle") resetHudMic(true);
    if (!isBusy) setState("IDLE");
    syncStopBtn();
  }

  if ($("speakToggleBtn")) {
    $("speakToggleBtn").onclick = async () => {
      speakEnabled = !speakEnabled;
      localStorage.setItem("kai-hud-speak", speakEnabled ? "on" : "off");
      applySpeakToggle();
      if (!speakEnabled) {
        speakReset();
        if (!isBusy && micState === "idle") setState("IDLE");
      }
      await postSharedSettings({ read_aloud: speakEnabled });
    };
  }
  if ($("micBtn")) {
    $("micBtn").onclick = () => {
      if (isBusy) return;
      if (micState === "idle") startHudMic();
      else if (micState === "listening") stopHudMic();
    };
  }
  if ($("stopBtn")) {
    $("stopBtn").onclick = interruptAll;
  }

  /* ---------- Menus (Setup, Controls & Chats) ---------- */
  function closeAllMenus() {
    if ($("setupMenu")) $("setupMenu").hidden = true;
    if ($("controlsMenu")) $("controlsMenu").hidden = true;
    if ($("chatsMenu")) $("chatsMenu").hidden = true;
    if ($("setupBtn")) $("setupBtn").setAttribute("aria-expanded", "false");
    if ($("controlsBtn")) $("controlsBtn").setAttribute("aria-expanded", "false");
    if ($("chatsBtn")) $("chatsBtn").setAttribute("aria-expanded", "false");
  }

  let cachedHudChats = { chats: [], active: "" };
  let isSwitchingChat = false;

  function renderHudChats() {
    const listEl = $("hudChatList");
    if (!listEl) return;
    listEl.innerHTML = "";
    const all = Array.isArray(cachedHudChats.chats) ? cachedHudChats.chats : [];
    const activeId = cachedHudChats.active || cachedState.chat_id || "";
    const q = ($("hudChatSearch") ? $("hudChatSearch").value : "").toLowerCase().trim();
    const filtered = q ? all.filter((c) => (c.title || "").toLowerCase().includes(q)) : all;

    if (filtered.length === 0) {
      const empty = document.createElement("div");
      empty.className = "hud-chat-empty";
      empty.textContent = all.length ? "No matching chats." : "No saved chats.";
      listEl.appendChild(empty);
      return;
    }

    filtered.forEach((c) => {
      const row = document.createElement("div");
      row.className = "hud-chat-row";

      const btn = document.createElement("button");
      btn.type = "button";
      const isActive = c.id === activeId;
      btn.className = "hud-chat-item" + (isActive ? " active" : "");
      btn.setAttribute("role", "option");
      btn.setAttribute("aria-selected", String(isActive));
      btn.title = c.title || "New chat";
      if (c.pinned) {
        const pin = document.createElement("span");
        pin.textContent = "📌";
        pin.setAttribute("aria-hidden", "true");
        btn.appendChild(pin);
      }
      const titleSpan = document.createElement("span");
      titleSpan.className = "hud-chat-item-title";
      titleSpan.textContent = c.title || "New chat";
      btn.appendChild(titleSpan);
      btn.onclick = () => openHudChat(c.id);

      const renBtn = document.createElement("button");
      renBtn.type = "button";
      renBtn.className = "hud-chat-act-btn";
      renBtn.title = "Rename chat";
      renBtn.setAttribute("aria-label", "Rename chat " + (c.title || "New chat"));
      renBtn.textContent = "✎";
      renBtn.onclick = async (e) => {
        e.stopPropagation();
        const next = prompt("Rename chat:", c.custom_title || c.title || "");
        if (next === null) return;
        const r = await fetch("/api/chat/rename", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: c.id, title: next.trim() }),
        });
        if (r.ok) {
          const snap = await r.json();
          cachedHudChats = { chats: snap.chats || [], active: snap.chat_id };
          applyAppState(snap, false);
          renderHudChats();
        }
      };

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "hud-chat-act-btn del";
      delBtn.title = "Delete chat";
      delBtn.setAttribute("aria-label", "Delete chat " + (c.title || "New chat"));
      delBtn.textContent = "🗑";
      delBtn.onclick = async (e) => {
        e.stopPropagation();
        if (isBusy || !confirm("Delete this chat?")) return;
        const r = await fetch("/api/chat/delete", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: c.id }),
        });
        if (r.ok) {
          const snap = await r.json();
          cachedHudChats = { chats: snap.chats || [], active: snap.chat_id };
          applyAppState(snap, true, "Chat deleted. Ready.");
          renderHudChats();
        }
      };

      row.append(btn, renBtn, delBtn);
      listEl.appendChild(row);
    });
  }

  async function loadHudChats() {
    const listEl = $("hudChatList");
    if (listEl) listEl.innerHTML = '<div class="hud-chat-empty">Loading chats...</div>';
    try {
      const res = await fetch("/api/chats", { cache: "no-store" });
      if (!res.ok) {
        if (listEl) listEl.innerHTML = '<div class="hud-chat-empty">Could not load chats.</div>';
        return;
      }
      cachedHudChats = await res.json();
      renderHudChats();
    } catch (e) {
      if (listEl) listEl.innerHTML = '<div class="hud-chat-empty">Could not load chats.</div>';
    }
  }

  async function openHudChat(chatId) {
    if (isSwitchingChat) return;
    const activeId = cachedHudChats.active || cachedState.chat_id || "";
    if (!chatId || chatId === activeId) {
      closeAllMenus();
      return;
    }
    if (isBusy) {
      const ok = await stopActiveReplyIfBusy(
        "KAI is still replying. Stop the current reply and switch chats?",
        "Error: KAI is still busy. Could not switch chats."
      );
      if (!ok) return;
    } else {
      sendVoiceAction({ action: "stop" });
      if (window.speechSynthesis && typeof window.speechSynthesis.cancel === "function") {
        window.speechSynthesis.cancel();
      }
    }

    isSwitchingChat = true;
    try {
      const res = await fetch("/api/chat/open", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: chatId }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.error) {
        appendMessage("SYSTEM", `Error opening chat: ${data.error || `HTTP ${res.status}`}`);
        return;
      }
      closeAllMenus();
      cachedHudChats = { chats: data.chats || cachedHudChats.chats, active: data.chat_id || chatId };
      applyAppState(data, true, "Chat loaded.");
      setState("IDLE");
      if (cmdInput) cmdInput.focus();
    } catch (e) {
      appendMessage("SYSTEM", `Error opening chat: ${e.message}`);
    } finally {
      isSwitchingChat = false;
    }
  }

  if ($("chatsBtn")) {
    $("chatsBtn").onclick = (e) => {
      e.stopPropagation();
      const open = $("chatsMenu").hidden;
      closeAllMenus();
      $("chatsMenu").hidden = !open;
      $("chatsBtn").setAttribute("aria-expanded", String(open));
      if (open) {
        if ($("hudChatSearch")) {
          $("hudChatSearch").value = "";
          $("hudChatSearch").focus();
        }
        loadHudChats();
      }
    };
  }
  if ($("hudChatSearch")) {
    $("hudChatSearch").addEventListener("input", renderHudChats);
    $("hudChatSearch").addEventListener("click", (e) => e.stopPropagation());
  }

  if ($("setupBtn")) {
    $("setupBtn").onclick = (e) => {
      e.stopPropagation();
      const open = $("setupMenu").hidden;
      closeAllMenus();
      $("setupMenu").hidden = !open;
      $("setupBtn").setAttribute("aria-expanded", String(open));
    };
  }
  if ($("controlsBtn")) {
    $("controlsBtn").onclick = (e) => {
      e.stopPropagation();
      const open = $("controlsMenu").hidden;
      closeAllMenus();
      $("controlsMenu").hidden = !open;
      $("controlsBtn").setAttribute("aria-expanded", String(open));
    };
  }
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".menu-anchor")) closeAllMenus();
  });

  if ($("menuHudModeBtn")) {
    if ($("hudModeState")) $("hudModeState").textContent = hudVisualMode === "reactor" ? "REACTOR CORE" : "HOLO CORE";
    $("menuHudModeBtn").onclick = () => {
      hudVisualMode = hudVisualMode === "holo" ? "reactor" : "holo";
      localStorage.setItem("kai-hud-visual", hudVisualMode);
      if ($("hudModeState")) $("hudModeState").textContent = hudVisualMode === "reactor" ? "REACTOR CORE" : "HOLO CORE";
      appendMessage("SYSTEM", `HUD switched to ${hudVisualMode === "reactor" ? "reactor core" : "holographic sphere"}.`);
      closeAllMenus();
    };
  }
  if ($("menuMorningBriefBtn")) {
    $("menuMorningBriefBtn").onclick = async () => {
      closeAllMenus();
      const res = await fetch("/api/routines");
      const list = res.ok ? ((await res.json()).routines || []) : [];
      const existing = list.find((r) => /morning brief/i.test(r.title));
      if (existing) {
        await fetch("/api/routines", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: existing.id, action: "toggle" }),
        });
      } else {
        await fetch("/api/routines", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title: "Morning Brief", time: "08:30", frequency: "daily" }),
        });
      }
      loadTasks();
    };
  }
  if ($("createShortcutBtn")) {
    $("createShortcutBtn").onclick = async () => {
      closeAllMenus();
      const res = await fetch("/api/shortcut", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const data = await res.json();
      appendMessage("SYSTEM", data.message || data.error || "Shortcut request finished.");
    };
  }

  /* ---------- Unified Settings Modal ---------- */
  const hudSettingsMount = $("hudUnifiedSettingsMount");
  if (hudSettingsMount && window.KaiSharedSettings) {
    hudSettingsMount.innerHTML = window.KaiSharedSettings.buildSettingsMarkup();
    colorWheelCtl = window.KaiSharedSettings.bindColorWheel(
      $("kaiSetColorWheel"),
      $("kaiSetColorHex"),
      $("kaiSetColorSwatch"),
      $("kaiSetColorDefault"),
      $("kaiSetColorError"),
      (hex) => { applyAccentColor(hex); }
    );
  }

  function setHudMsg(text) {
    if ($("hudSetMsg")) $("hudSetMsg").textContent = text || "";
  }

  function renderHudMemoryList(facts) {
    const list = $("kaiSetMemList");
    if (!list) return;
    list.innerHTML = "";
    const items = Array.isArray(facts) ? facts : [];
    if (!items.length) {
      list.innerHTML = '<div class="kai-setting-note">Nothing saved yet.</div>';
      return;
    }
    items.forEach((f, idx) => {
      const row = document.createElement("div");
      row.className = "kai-memory-item";
      const txt = document.createElement("span");
      txt.className = "kai-memory-text";
      txt.textContent = f;
      const acts = document.createElement("div");
      acts.className = "kai-memory-actions";
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn ghost";
      editBtn.textContent = "Edit";
      editBtn.style.cssText = "padding:2px 8px;font-size:11px;";
      editBtn.onclick = async () => {
        const next = prompt("Edit memory:", f);
        if (next === null || !next.trim()) return;
        const r = await fetch("/api/memory", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action: "edit", index: idx + 1, text: next.trim() }),
        });
        if (r.ok) {
          const snap = await r.json();
          cachedState = snap;
          renderHudMemoryList(snap.memories || []);
        }
      };
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn ghost";
      delBtn.textContent = "Delete";
      delBtn.style.cssText = "padding:2px 8px;font-size:11px;";
      delBtn.onclick = async () => {
        const r = await fetch("/api/memory", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action: "remove", index: idx + 1 }),
        });
        if (r.ok) {
          const snap = await r.json();
          cachedState = snap;
          renderHudMemoryList(snap.memories || []);
        }
      };
      acts.append(editBtn, delBtn);
      row.append(txt, acts);
      list.appendChild(row);
    });
  }

  async function loadHudModelsIntoModal() {
    const sel = $("kaiSetModel");
    if (!sel) return;
    try {
      const res = await fetch("/api/models", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      if (!res.ok) return;
      const info = await res.json();
      sel.innerHTML = "";
      const opts = (info.options && info.options.length)
        ? info.options
        : [{ provider: info.provider, name: info.current, label: info.current }];
      opts.forEach((opt) => {
        const o = document.createElement("option");
        o.value = JSON.stringify({ provider: opt.provider, name: opt.name });
        o.textContent = opt.label || opt.name;
        if (opt.provider === info.provider && opt.name === info.current) o.selected = true;
        sel.appendChild(o);
      });
      const canSwitch = info.can_switch !== false && opts.length > 1;
      sel.disabled = !canSwitch;
      if ($("kaiSetModelNote")) {
        $("kaiSetModelNote").textContent = canSwitch
          ? "Switch between local models or cloud providers on the fly."
          : "Provider: " + info.provider + ". Add API keys or Ollama models to enable switching.";
      }
    } catch (e) {}
  }

  async function loadHudMicsIntoModal() {
    const sel = $("kaiSetMic");
    if (!sel) return;
    try {
      const res = await fetch("/api/voice/devices", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      selectedMicDevice = String(data.mic_device || selectedMicDevice || "");
      sel.innerHTML = '<option value="">Default Mic</option>';
      (data.inputs || []).forEach((d) => {
        const opt = document.createElement("option");
        opt.value = String(d.index);
        opt.textContent = d.name + (d.default ? " (System Default)" : "");
        if (String(d.index) === selectedMicDevice) opt.selected = true;
        sel.appendChild(opt);
      });
    } catch (e) {}
  }

  function fillHudVoices() {
    const sel = $("kaiSetVoice");
    if (!sel) return;
    try {
      const voices = ("speechSynthesis" in window) ? window.speechSynthesis.getVoices() : [];
      sel.innerHTML = "";
      const def = document.createElement("option");
      def.value = "";
      def.textContent = "Default (browser)";
      sel.appendChild(def);
      const sorted = voices.slice().sort((a, b) => {
        const ae = a.lang.toLowerCase().startsWith("en") ? 0 : 1;
        const be = b.lang.toLowerCase().startsWith("en") ? 0 : 1;
        return ae - be || a.name.localeCompare(b.name);
      });
      sorted.forEach((v) => {
        const o = document.createElement("option");
        o.value = v.voiceURI;
        o.textContent = `${v.name} (${v.lang})`;
        if (v.voiceURI === sharedVoiceUri) o.selected = true;
        sel.appendChild(o);
      });
      if (sharedVoiceUri && !sorted.some((v) => v.voiceURI === sharedVoiceUri)) {
        const o = document.createElement("option");
        o.value = sharedVoiceUri;
        o.textContent = "Saved voice (not found)";
        o.selected = true;
        sel.appendChild(o);
      }
    } catch (e) {}
  }

  async function openModal() {
    closeAllMenus();
    if (!$("hudModalBackdrop")) return;
    setHudMsg("");
    await loadState(false);
    if ($("kaiSetName")) $("kaiSetName").value = cachedState.name || "KAI";
    if ($("kaiSetRole")) $("kaiSetRole").value = cachedState.role || "";
    if ($("kaiSetTone")) $("kaiSetTone").value = cachedState.tone || "";
    if ($("kaiSetInstr")) $("kaiSetInstr").value = cachedState.instructions || "";
    if ($("kaiSetReadAloud")) $("kaiSetReadAloud").checked = speakEnabled;
    if ($("kaiSetChime")) $("kaiSetChime").checked = replyChimeEnabled;
    renderHudMemoryList(cachedState.memories || []);
    fillHudVoices();
    if (colorWheelCtl) colorWheelCtl.setHex(sharedAccentHex, false);
    $("hudModalBackdrop").hidden = false;
    await Promise.all([loadHudModelsIntoModal(), loadHudMicsIntoModal()]);
  }

  function closeModal() {
    if ($("hudModalBackdrop")) $("hudModalBackdrop").hidden = true;
  }
  if ($("hudModalClose")) $("hudModalClose").onclick = closeModal;
  if ($("hudSetCancelBtn")) $("hudSetCancelBtn").onclick = closeModal;
  if ($("hudModalBackdrop")) {
    $("hudModalBackdrop").onclick = (e) => {
      if (e.target === $("hudModalBackdrop")) closeModal();
    };
  }
  document.querySelectorAll("[data-modal]").forEach((btn) => {
    btn.onclick = () => openModal();
  });

  if ($("kaiSetMemAdd")) {
    $("kaiSetMemAdd").onclick = async () => {
      const val = ($("kaiSetMemInput") ? $("kaiSetMemInput").value : "").trim();
      if (!val) return;
      const r = await fetch("/api/memory", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "add", text: val }),
      });
      if (r.ok) {
        $("kaiSetMemInput").value = "";
        const snap = await r.json();
        cachedState = snap;
        renderHudMemoryList(snap.memories || []);
      }
    };
  }
  if ($("kaiSetMemInput")) {
    $("kaiSetMemInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); $("kaiSetMemAdd").click(); }
    });
  }
  if ($("kaiSetMemClear")) {
    $("kaiSetMemClear").onclick = async () => {
      if (!confirm("Delete all long-term memories?")) return;
      const r = await fetch("/api/memory", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "clear" }),
      });
      if (r.ok) {
        const snap = await r.json();
        cachedState = snap;
        renderHudMemoryList(snap.memories || []);
      }
    };
  }
  if ($("kaiSetMicRefresh")) $("kaiSetMicRefresh").onclick = loadHudMicsIntoModal;
  if ($("kaiSetChimeTest")) $("kaiSetChimeTest").onclick = () => playKaiChime(true);
  if ($("kaiSetVoiceTest")) {
    $("kaiSetVoiceTest").onclick = () => {
      sharedVoiceUri = $("kaiSetVoice") ? $("kaiSetVoice").value : sharedVoiceUri;
      speakReset();
      const was = speakEnabled;
      speakEnabled = true;
      const nm = ($("kaiSetName") ? $("kaiSetName").value : "") || "KAI";
      speakUtter(`Hello, I am ${nm}. This is my voice.`);
      speakEnabled = was;
    };
  }
  if ($("kaiSetReset")) {
    $("kaiSetReset").onclick = async () => {
      const r = await fetch("/api/persona", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reset: true }),
      });
      if (r.ok) {
        const snap = await r.json();
        applyAppState(snap, false);
        if ($("kaiSetName")) $("kaiSetName").value = snap.name || "KAI";
        if ($("kaiSetRole")) $("kaiSetRole").value = snap.role || "";
        if ($("kaiSetTone")) $("kaiSetTone").value = snap.tone || "";
        if ($("kaiSetInstr")) $("kaiSetInstr").value = snap.instructions || "";
        setHudMsg("Persona reset to default.");
      }
    };
  }

  if ($("hudSettingsForm")) {
    $("hudSettingsForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const hexRaw = $("kaiSetColorHex") ? $("kaiSetColorHex").value.trim() : "";
      const normHex = window.KaiSharedSettings ? window.KaiSharedSettings.normalizeHex(hexRaw) : hexRaw;
      if (hexRaw && normHex === null) {
        setHudMsg("Enter a valid hex colour (e.g. #00d4ff).");
        return;
      }
      const pRes = await fetch("/api/persona", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: ($("kaiSetName") ? $("kaiSetName").value : "").trim() || "KAI",
          role: ($("kaiSetRole") ? $("kaiSetRole").value : "").trim(),
          tone: ($("kaiSetTone") ? $("kaiSetTone").value : "").trim(),
          instructions: ($("kaiSetInstr") ? $("kaiSetInstr").value : "").trim(),
        }),
      });
      if (!pRes.ok) {
        try {
          const err = await pRes.json();
          setHudMsg(err.error || "Failed to update persona.");
        } catch (ex) {
          setHudMsg("Failed to update persona.");
        }
        return;
      }
      const modelSel = $("kaiSetModel");
      if (modelSel && !modelSel.disabled && modelSel.value) {
        try {
          const target = JSON.parse(modelSel.value);
          if (target.name !== cachedState.model || target.provider !== cachedState.provider) {
            const mRes = await fetch("/api/model", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(target),
            });
            if (!mRes.ok) {
              const err = await mRes.json();
              setHudMsg(err.error || "Failed to switch model.");
              return;
            }
          }
        } catch (ex) {}
      }
      const snap = await postSharedSettings({
        accent_color: normHex || "",
        read_aloud: $("kaiSetReadAloud") ? Boolean($("kaiSetReadAloud").checked) : speakEnabled,
        voice_uri: $("kaiSetVoice") ? $("kaiSetVoice").value : sharedVoiceUri,
        reply_chime: $("kaiSetChime") ? Boolean($("kaiSetChime").checked) : replyChimeEnabled,
        mic_device: $("kaiSetMic") ? $("kaiSetMic").value : selectedMicDevice,
      });
      if (snap) applyAppState(snap, false);
      setHudMsg("Saved.");
      setTimeout(closeModal, 400);
    });
  }
  try {
    if ("speechSynthesis" in window) {
      window.speechSynthesis.onvoiceschanged = () => {
        if ($("hudModalBackdrop") && !$("hudModalBackdrop").hidden) fillHudVoices();
      };
    }
  } catch (e) {}

  /* ---------- Keyboard Shortcuts ---------- */
  window.addEventListener("keydown", (e) => {
    if (e.key === "F11") {
      e.preventDefault();
      toggleFullscreen();
    } else if (e.ctrlKey && e.shiftKey && (e.key === "N" || e.key === "n")) {
      e.preventDefault();
      startNewChat();
    } else if (e.key === "Escape") {
      if ($("hudModalBackdrop") && !$("hudModalBackdrop").hidden) {
        closeModal();
        return;
      }
      interruptAll();
    }
  });

  /* ---------- Chat Streaming (/api/chat) ---------- */
  const cmdInput = $("cmdInput");
  if (cmdInput) {
    cmdInput.addEventListener("input", () => {
      cmdInput.style.height = "auto";
      cmdInput.style.height = Math.min(70, cmdInput.scrollHeight) + "px";
    });
    cmdInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendMessage();
      }
    });
  }
  if ($("sendBtn")) $("sendBtn").onclick = sendMessage;

  async function sendMessage() {
    if (!cmdInput || isBusy) return;
    const text = cmdInput.value.trim();
    if (!text) return;

    cmdInput.value = "";
    cmdInput.style.height = "auto";
    if ($("chatLog") && $("chatLog").children.length === 1 && $("chatLog").firstElementChild.classList.contains("system")) {
      $("chatLog").innerHTML = "";
    }
    appendMessage("YOU", text);

    isBusy = true;
    speakReset();
    syncNewChatButton();
    setState("THINKING");
    syncStopBtn();
    if ($("sendBtn")) $("sendBtn").disabled = true;
    streamAbort = new AbortController();

    const replyBody = appendMessage("KAI", "...");
    let firstToken = true;
    let fullReply = "";

    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
        signal: streamAbort.signal,
      });
      if (!res.ok) {
        replyBody.textContent = `[Error: HTTP ${res.status}]`;
        return;
      }
      const reader = res.body.getReader();
      const dec = new TextDecoder("utf-8");
      let pending = "";

      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        pending += dec.decode(value, { stream: true });
        let cut;
        while ((cut = pending.indexOf("\n\n")) >= 0) {
          const line = pending.slice(0, cut);
          pending = pending.slice(cut + 2);
          if (!line.startsWith("data: ")) continue;
          const ev = JSON.parse(line.slice(6));
          if (ev.type === "token") {
            if (firstToken) {
              firstToken = false;
              replyBody.textContent = "";
              setState("SPEAKING");
            }
            fullReply += ev.text;
            renderMessageBody(replyBody, fullReply);
            if ($("chatLog")) $("chatLog").scrollTop = $("chatLog").scrollHeight;
            speakChunk(ev.text);
          } else if (ev.type === "event") {
            if ($("orbLabel")) $("orbLabel").textContent = ev.text.toUpperCase();
            if (/^Using tool /i.test(ev.text || "")) {
              loadActivity();
            }
          } else if (ev.type === "confirm") {
            appendApprovalCard(ev);
          } else if (ev.type === "done") {
            if (firstToken || (ev.reply && ev.reply !== fullReply)) {
              fullReply = ev.reply || "";
              renderMessageBody(replyBody, fullReply);
            }
            if (firstToken && ev.reply) {
              speakReply(ev.reply);
            } else {
              speakFlush();
            }
            if (Array.isArray(ev.sources) && ev.sources.length && window.KaiMarkdown && typeof window.KaiMarkdown.renderSourcesRow === "function") {
              window.KaiMarkdown.renderSourcesRow(replyBody.parentElement, ev.sources);
              if ($("chatLog")) $("chatLog").scrollTop = $("chatLog").scrollHeight;
            }
            playKaiChime();
          } else if (ev.type === "error") {
            fullReply += `\n[Error: ${ev.text}]`;
            renderMessageBody(replyBody, fullReply);
          }
        }
      }
    } catch (e) {
      if (e.name === "AbortError") {
        fullReply += " [Aborted]";
        renderMessageBody(replyBody, fullReply);
      } else {
        replyBody.textContent = `[Network Error: ${e.message}]`;
      }
    } finally {
      isBusy = false;
      streamAbort = null;
      if (micState === "idle" && activeUtterances === 0) setState("IDLE");
      syncStopBtn();
      if ($("sendBtn")) $("sendBtn").disabled = false;
      if (cmdInput) cmdInput.focus();
      loadTasks();
      loadActivity();
      await loadState(false);
      loadHudChats();
    }
  }

  /* ---------- Notification Polling ---------- */
  const seenNotificationIds = new Set();
  let initialNotificationsLoaded = false;

  async function pollNotifications() {
    try {
      const res = await fetch("/api/notifications", { cache: "no-store" });
      if (!res.ok) return;
      const notifs = ((await res.json()).notifications) || [];
      let chime = false;

      for (const n of notifs) {
        if (!seenNotificationIds.has(n.id)) {
          seenNotificationIds.add(n.id);
          if (n.type === "voice_transcript") continue;
          if (initialNotificationsLoaded || n.status === "missed") {
            if (n.status === "fired") {
              appendMessage("KAI", `🔔 [REMINDER] ${n.message}`);
              if (speakEnabled) speakReply(`Reminder: ${n.message}`);
              chime = true;
            } else if (n.status === "missed") {
              appendMessage("SYSTEM", `⚠️ ${n.text}`);
              chime = true;
            }
          }
        }
      }
      if (chime) {
        playKaiChime();
        loadTasks();
      }
      loadActivity();
      initialNotificationsLoaded = true;
    } catch (e) {}
  }
  setInterval(pollNotifications, 2500);
  pollNotifications();
  loadActivity();
})();
