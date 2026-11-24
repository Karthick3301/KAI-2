/* KAI Tactical HUD Frontend Script - Original Design (Offline, Zero External Dependencies) */

(function () {
  "use strict";

  // State
  let currentState = "IDLE"; // IDLE | LISTENING | THINKING | SPEAKING | MUTED
  let isBusy = false;
  let streamAbort = null;
  let speakEnabled = localStorage.getItem("kai-hud-speak") === "on";
  let netHistory = new Array(30).fill(0);
  let animFrameId = null;

  // DOM Elements
  const statusBadge = document.getElementById("statusBadge");
  const statusText = document.getElementById("statusText");
  const liveClock = document.getElementById("liveClock");
  const fullscreenBtn = document.getElementById("fullscreenBtn");
  const cpuVal = document.getElementById("cpuVal");
  const cpuCircle = document.getElementById("cpuCircle");
  const memVal = document.getElementById("memVal");
  const memCircle = document.getElementById("memCircle");
  const netRateText = document.getElementById("netRateText");
  const netCanvas = document.getElementById("netCanvas");
  const orbCanvas = document.getElementById("orbCanvas");
  const orbLabel = document.getElementById("orbLabel");
  const chatLog = document.getElementById("chatLog");
  const clearLogBtn = document.getElementById("clearLogBtn");
  const cmdInput = document.getElementById("cmdInput");
  const sendBtn = document.getElementById("sendBtn");
  const stopBtn = document.getElementById("stopBtn");
  const micBtn = document.getElementById("micBtn");
  const speakToggleBtn = document.getElementById("speakToggleBtn");
  const footerModel = document.getElementById("footerModel");
  const toolsFlagDot = document.getElementById("toolsFlagDot");
  const toolsFlagText = document.getElementById("toolsFlagText");
  const desktopFlagDot = document.getElementById("desktopFlagDot");
  const desktopFlagText = document.getElementById("desktopFlagText");

  /* ---------- Live Clock ---------- */
  function updateClock() {
    const now = new Date();
    const h = String(now.getHours()).padStart(2, "0");
    const m = String(now.getMinutes()).padStart(2, "0");
    const s = String(now.getSeconds()).padStart(2, "0");
    if (liveClock) {
      liveClock.textContent = `${h}:${m}:${s}`;
    }
  }
  setInterval(updateClock, 1000);
  updateClock();

  /* ---------- Fullscreen (F11 + Button) ---------- */
  function toggleFullscreen() {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen().catch(() => {});
    } else {
      document.exitFullscreen().catch(() => {});
    }
  }

  if (fullscreenBtn) {
    fullscreenBtn.onclick = toggleFullscreen;
  }

  window.addEventListener("keydown", (e) => {
    if (e.key === "F11") {
      e.preventDefault();
      toggleFullscreen();
    }
  });

  /* ---------- State Management ---------- */
  function setState(state) {
    currentState = state;
    if (!statusBadge || !statusText || !orbLabel) return;

    statusBadge.className = "status-badge";
    statusText.textContent = state;

    switch (state) {
      case "LISTENING":
        statusBadge.classList.add("listening");
        orbLabel.textContent = "CORE // AUDIO INPUT";
        break;
      case "THINKING":
        statusBadge.classList.add("thinking");
        orbLabel.textContent = "CORE // NEURAL PROCESSING";
        break;
      case "SPEAKING":
        statusBadge.classList.add("speaking");
        orbLabel.textContent = "CORE // SYNTHESIS ACTIVE";
        break;
      case "MUTED":
        statusBadge.classList.add("muted");
        orbLabel.textContent = "CORE // MUTED";
        break;
      case "IDLE":
      default:
        orbLabel.textContent = "CORE // IDLE";
        break;
    }
  }

  /* ---------- Telemetry Polling (/api/system) ---------- */
  function updateGauge(circle, textEl, value) {
    if (value === null || value === undefined || isNaN(value)) {
      if (textEl) textEl.textContent = "N/A";
      if (circle) circle.style.strokeDashoffset = "251.2";
      return;
    }
    const val = Math.max(0, Math.min(100, Math.round(value)));
    if (textEl) textEl.textContent = String(val);
    if (circle) {
      // 251.2 is circumference of r=40
      const offset = 251.2 - (val / 100) * 251.2;
      circle.style.strokeDashoffset = String(offset);
    }
  }

  function drawNetGraph() {
    if (!netCanvas) return;
    const ctx = netCanvas.getContext("2d");
    if (!ctx) return;
    const w = netCanvas.width;
    const h = netCanvas.height;

    ctx.clearRect(0, 0, w, h);

    const max = Math.max(10, ...netHistory);
    const step = w / (netHistory.length - 1);

    ctx.beginPath();
    ctx.strokeStyle = "#00f0ff";
    ctx.lineWidth = 1.5;

    for (let i = 0; i < netHistory.length; i++) {
      const x = i * step;
      const y = h - (netHistory[i] / max) * (h - 6) - 3;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();

    // Fill gradient under line
    ctx.lineTo(w, h);
    ctx.lineTo(0, h);
    ctx.closePath();
    const grad = ctx.createLinearGradient(0, 0, 0, h);
    grad.addColorStop(0, "rgba(0, 240, 255, 0.2)");
    grad.addColorStop(1, "rgba(0, 240, 255, 0.0)");
    ctx.fillStyle = grad;
    ctx.fill();
  }

  async function pollSystem() {
    try {
      const res = await fetch("/api/system", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();

      updateGauge(cpuCircle, cpuVal, data.cpu_percent);
      updateGauge(memCircle, memVal, data.memory_percent);

      if (data.network_kbps !== null && data.network_kbps !== undefined) {
        if (netRateText) netRateText.textContent = `${data.network_kbps.toFixed(1)} KB/s`;
        netHistory.shift();
        netHistory.push(Number(data.network_kbps) || 0);
      } else {
        if (netRateText) netRateText.textContent = "N/A";
        netHistory.shift();
        netHistory.push(0);
      }
      drawNetGraph();
    } catch (e) {
      updateGauge(cpuCircle, cpuVal, null);
      updateGauge(memCircle, memVal, null);
      if (netRateText) netRateText.textContent = "N/A";
    }
  }

  setInterval(pollSystem, 2000);
  pollSystem();

  /* ---------- Holographic Orb Visualizer (Canvas) ---------- */
  let orbPhase = 0;

  function renderOrb() {
    if (!orbCanvas) return;
    const ctx = orbCanvas.getContext("2d");
    if (!ctx) return;

    const w = orbCanvas.width;
    const h = orbCanvas.height;
    const cx = w / 2;
    const cy = h / 2;

    ctx.clearRect(0, 0, w, h);

    // Respect prefers-reduced-motion
    const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const speed = prefersReducedMotion ? 0 : 0.025;

    orbPhase += speed;

    // Determine colors and radius based on state
    let baseColor = "#00f0ff";
    let glowColor = "rgba(0, 240, 255, 0.3)";
    let waveAmplitude = 4;
    let waveFreq = 6;
    let radius = 60;

    switch (currentState) {
      case "LISTENING":
        baseColor = "#00f0ff";
        glowColor = "rgba(0, 240, 255, 0.5)";
        waveAmplitude = 10 + Math.sin(orbPhase * 3) * 6;
        waveFreq = 8;
        radius = 65;
        break;
      case "THINKING":
        baseColor = "#ffb800";
        glowColor = "rgba(255, 184, 0, 0.4)";
        waveAmplitude = 12;
        waveFreq = 12;
        radius = 62 + Math.sin(orbPhase * 5) * 4;
        break;
      case "SPEAKING":
        baseColor = "#2bf075";
        glowColor = "rgba(43, 240, 117, 0.5)";
        waveAmplitude = 16 * Math.abs(Math.sin(orbPhase * 4));
        waveFreq = 10;
        radius = 68;
        break;
      case "MUTED":
        baseColor = "#5e829d";
        glowColor = "rgba(94, 130, 157, 0.2)";
        waveAmplitude = 1;
        waveFreq = 4;
        radius = 55;
        break;
      case "IDLE":
      default:
        baseColor = "#00d2be";
        glowColor = "rgba(0, 210, 190, 0.25)";
        waveAmplitude = 4 + Math.sin(orbPhase) * 2;
        waveFreq = 6;
        radius = 60 + Math.sin(orbPhase * 1.5) * 3;
        break;
    }

    // Outer Glow Circle
    const grad = ctx.createRadialGradient(cx, cy, radius * 0.4, cx, cy, radius * 1.5);
    grad.addColorStop(0, glowColor);
    grad.addColorStop(1, "rgba(0, 0, 0, 0)");
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(cx, cy, radius * 1.5, 0, Math.PI * 2);
    ctx.fill();

    // Wavy Orb Contour
    ctx.beginPath();
    const points = 72;
    for (let i = 0; i <= points; i++) {
      const angle = (i / points) * Math.PI * 2;
      const offset = Math.sin(angle * waveFreq + orbPhase * 2) * waveAmplitude;
      const r = radius + offset;
      const x = cx + Math.cos(angle) * r;
      const y = cy + Math.sin(angle) * r;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.closePath();
    ctx.strokeStyle = baseColor;
    ctx.lineWidth = 2.5;
    ctx.stroke();

    // Inner Core Pulsing Ring
    ctx.beginPath();
    ctx.arc(cx, cy, radius * 0.5, 0, Math.PI * 2);
    ctx.strokeStyle = glowColor;
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // Particle nodes on perimeter
    for (let j = 0; j < 6; j++) {
      const pAngle = orbPhase + (j * Math.PI) / 3;
      const px = cx + Math.cos(pAngle) * (radius + 2);
      const py = cy + Math.sin(pAngle) * (radius + 2);
      ctx.beginPath();
      ctx.arc(px, py, 2.5, 0, Math.PI * 2);
      ctx.fillStyle = baseColor;
      ctx.fill();
    }

    if (!document.hidden) {
      animFrameId = requestAnimationFrame(renderOrb);
    }
  }

  // Animation lifecycle
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      if (!animFrameId) animFrameId = requestAnimationFrame(renderOrb);
    } else {
      if (animFrameId) {
        cancelAnimationFrame(animFrameId);
        animFrameId = null;
      }
    }
  });

  animFrameId = requestAnimationFrame(renderOrb);

  /* ---------- Initial State Load (/api/state) ---------- */
  async function loadState() {
    try {
      const res = await fetch("/api/state");
      if (!res.ok) return;
      const state = await res.json();

      if (footerModel) {
        footerModel.textContent = `${state.model || "UNKNOWN"} // ${state.provider || "LOCAL"}`;
      }

      if (toolsFlagDot && toolsFlagText) {
        const on = Boolean(state.tools);
        toolsFlagDot.classList.toggle("on", on);
        toolsFlagText.textContent = on ? "ON" : "OFF";
      }

      // Check desktop control if present in config
      if (desktopFlagDot && desktopFlagText) {
        const dt = Boolean(state.desktop_control);
        desktopFlagDot.classList.toggle("on", dt);
        desktopFlagText.textContent = dt ? "ON" : "OFF";
      }

      // Load recent history
      if (Array.isArray(state.history) && state.history.length > 0) {
        state.history.forEach((m) => {
          appendMessage(m.role === "assistant" ? "KAI" : "YOU", m.content);
        });
      }
    } catch (e) {
      console.warn("Could not fetch KAI state:", e);
    }
  }

  loadState();

  /* ---------- Chat Logging Helpers ---------- */
  function formatTime() {
    const d = new Date();
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}:${String(d.getSeconds()).padStart(2, "0")}`;
  }

  function appendMessage(sender, text) {
    if (!chatLog) return null;
    const msg = document.createElement("div");
    msg.className = `chat-msg ${sender.toLowerCase() === "kai" ? "kai" : sender.toLowerCase() === "you" ? "user" : "system"}`;

    const meta = document.createElement("div");
    meta.className = "msg-meta";

    const sSpan = document.createElement("span");
    sSpan.className = "msg-sender";
    sSpan.textContent = `[${sender.toUpperCase()}]`;

    const tSpan = document.createElement("span");
    tSpan.className = "msg-time";
    tSpan.textContent = formatTime();

    meta.append(sSpan, tSpan);

    const body = document.createElement("div");
    body.className = "msg-body";
    body.textContent = text;

    msg.append(meta, body);
    chatLog.appendChild(msg);
    chatLog.scrollTop = chatLog.scrollHeight;
    return body;
  }

  if (clearLogBtn) {
    clearLogBtn.onclick = () => {
      if (chatLog) {
        chatLog.innerHTML = "";
        appendMessage("SYSTEM", "Communications buffer cleared.");
      }
    };
  }

  // Voice toggle setup
  function updateSpeakBtn() {
    if (!speakToggleBtn) return;
    speakToggleBtn.setAttribute("aria-pressed", String(speakEnabled));
    speakToggleBtn.textContent = speakEnabled ? "VOICE: ON" : "VOICE: OFF";
    speakToggleBtn.classList.toggle("active", speakEnabled);
  }

  if (speakToggleBtn) {
    speakToggleBtn.onclick = () => {
      speakEnabled = !speakEnabled;
      localStorage.setItem("kai-hud-speak", speakEnabled ? "on" : "off");
      updateSpeakBtn();
    };
    updateSpeakBtn();
  }

  // Auto-resize input
  if (cmdInput) {
    cmdInput.addEventListener("input", () => {
      cmdInput.style.height = "auto";
      cmdInput.style.height = Math.min(90, cmdInput.scrollHeight) + "px";
    });

    cmdInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendMessage();
      }
    });
  }

  if (sendBtn) {
    sendBtn.onclick = sendMessage;
  }

  /* ---------- Transmit Message (/api/chat) ---------- */
  async function sendMessage() {
    if (!cmdInput || isBusy) return;
    const text = cmdInput.value.trim();
    if (!text) return;

    cmdInput.value = "";
    cmdInput.style.height = "auto";

    appendMessage("YOU", text);

    isBusy = true;
    setState("THINKING");
    if (stopBtn) stopBtn.disabled = false;
    if (sendBtn) sendBtn.disabled = true;

    streamAbort = new AbortController();

    // Create assistant reply bubble
    const replyBody = appendMessage("KAI", "");
    const dots = document.createElement("span");
    dots.className = "thinking-dots";
    dots.append(document.createElement("span"), document.createElement("span"), document.createElement("span"));
    replyBody.appendChild(dots);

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
            replyBody.textContent = fullReply;
            chatLog.scrollTop = chatLog.scrollHeight;
          } else if (ev.type === "done") {
            if (firstToken) {
              replyBody.textContent = ev.reply || "";
            }
          } else if (ev.type === "error") {
            replyBody.textContent += `\n[Error: ${ev.text}]`;
          }
        }
      }
    } catch (e) {
      if (e.name === "AbortError") {
        replyBody.textContent += " [Aborted]";
      } else {
        replyBody.textContent = `[Network Error: ${e.message}]`;
      }
    } finally {
      isBusy = false;
      streamAbort = null;
      setState("IDLE");
      if (stopBtn) stopBtn.disabled = true;
      if (sendBtn) sendBtn.disabled = false;
      if (cmdInput) cmdInput.focus();
    }
  }

  if (stopBtn) {
    stopBtn.onclick = () => {
      if (streamAbort) {
        streamAbort.abort();
      }
    };
  }
})();
