/* KAI Tactical HUD Frontend Script - Original Design (Offline, Zero External Dependencies) */

(function () {
  "use strict";

  // State: IDLE | LISTENING | THINKING | SPEAKING | MUTED
  let currentState = "IDLE";
  let isBusy = false;
  let streamAbort = null;
  let speakEnabled = localStorage.getItem("kai-hud-speak") === "on";
  let netHistory = new Array(30).fill(0);
  let animFrameId = null;

  // Concentric ripples for LISTENING state
  let ripples = [];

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

  /* ---------- Audio Chime (Web Audio API) ---------- */
  function playJarvisChime() {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      if (ctx.state === "suspended") ctx.resume();
      const now = ctx.currentTime;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();

      osc.type = "sine";
      osc.frequency.setValueAtTime(587.33, now); // D5
      osc.frequency.exponentialRampToValueAtTime(880, now + 0.08); // A5

      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.exponentialRampToValueAtTime(0.12, now + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.18);

      osc.connect(gain);
      gain.connect(ctx.destination);

      osc.start(now);
      osc.stop(now + 0.19);
    } catch (e) {}
  }

  /* ---------- State Management ---------- */
  function setState(state) {
    currentState = state;
    if (!statusBadge || !statusText || !orbLabel) return;

    statusBadge.className = "status-badge";
    statusText.textContent = state;

    switch (state) {
      case "LISTENING":
        statusBadge.classList.add("listening");
        orbLabel.textContent = "CORE // AUDIO INPUT DETECTED";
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
        if (netRateText) netRateText.textContent = `${Number(data.network_kbps).toFixed(1)} KB/s`;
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

    const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const speed = prefersReducedMotion ? 0 : 0.025;

    orbPhase += speed;

    let baseColor = "#00d2be";
    let glowColor = "rgba(0, 210, 190, 0.25)";
    let waveAmplitude = 4;
    let waveFreq = 6;
    let radius = 60;

    switch (currentState) {
      case "LISTENING":
        baseColor = "#00f0ff";
        glowColor = "rgba(0, 240, 255, 0.4)";
        waveAmplitude = 7 + Math.sin(orbPhase * 3) * 4;
        waveFreq = 8;
        radius = 64;

        // Radiating soundwave ripples
        if (!prefersReducedMotion && Math.random() < 0.12) {
          ripples.push({ r: radius, opacity: 0.8 });
        }
        break;

      case "THINKING":
        baseColor = "#ffb800";
        glowColor = "rgba(255, 184, 0, 0.45)";
        waveAmplitude = 12 + Math.sin(orbPhase * 6) * 3;
        waveFreq = 14;
        radius = 60 + Math.sin(orbPhase * 5) * 4;
        break;

      case "SPEAKING":
        baseColor = "#2bf075";
        glowColor = "rgba(43, 240, 117, 0.5)";
        waveAmplitude = 15 * Math.abs(Math.sin(orbPhase * 4.5));
        waveFreq = 10;
        radius = 66 + Math.sin(orbPhase * 2) * 3;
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

    // Draw ripples (LISTENING mode)
    for (let i = ripples.length - 1; i >= 0; i--) {
      const rip = ripples[i];
      rip.r += 1.8;
      rip.opacity -= 0.015;
      if (rip.opacity <= 0) {
        ripples.splice(i, 1);
        continue;
      }
      ctx.beginPath();
      ctx.arc(cx, cy, rip.r, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(0, 240, 255, ${rip.opacity})`;
      ctx.lineWidth = 1.2;
      ctx.stroke();
    }

    // Outer Glow Radial Gradient
    const grad = ctx.createRadialGradient(cx, cy, radius * 0.4, cx, cy, radius * 1.55);
    grad.addColorStop(0, glowColor);
    grad.addColorStop(1, "rgba(0, 0, 0, 0)");
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(cx, cy, radius * 1.55, 0, Math.PI * 2);
    ctx.fill();

    // Fast Rotating Orbital Rings in THINKING mode
    if (currentState === "THINKING" && !prefersReducedMotion) {
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(orbPhase * 4);
      ctx.strokeStyle = "rgba(255, 184, 0, 0.5)";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(0, 0, radius * 1.25, 0, Math.PI * 1.2);
      ctx.stroke();
      ctx.restore();
    }

    // Wavy Contour Perimeter
    ctx.beginPath();
    const points = 72;
    for (let i = 0; i <= points; i++) {
      const angle = (i / points) * Math.PI * 2;
      const offset = Math.sin(angle * waveFreq + orbPhase * 2.2) * waveAmplitude;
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

    // Inner Concentric Ring
    ctx.beginPath();
    ctx.arc(cx, cy, radius * 0.48, 0, Math.PI * 2);
    ctx.strokeStyle = glowColor;
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // Perimeter Nodes
    const nodeCount = currentState === "THINKING" ? 8 : 6;
    for (let j = 0; j < nodeCount; j++) {
      const pAngle = orbPhase + (j * Math.PI * 2) / nodeCount;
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

  // Animation tab-visibility pausing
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

  /* ---------- Text-to-Speech (Speaker) ---------- */
  function speakText(text) {
    if (!speakEnabled || !("speechSynthesis" in window) || !text) return;
    try {
      window.speechSynthesis.cancel();
      const utt = new SpeechSynthesisUtterance(text);
      utt.rate = 1.05;
      utt.onstart = () => {
        if (currentState !== "LISTENING" && currentState !== "THINKING") {
          setState("SPEAKING");
        }
      };
      utt.onend = () => {
        if (!isBusy) setState("IDLE");
      };
      utt.onerror = () => {
        if (!isBusy) setState("IDLE");
      };
      window.speechSynthesis.speak(utt);
    } catch (e) {}
  }

  /* ---------- Server-Side Voice Controls & Device Selection ---------- */
  const muteBtn = document.getElementById("muteBtn");
  const audioCfgBtn = document.getElementById("audioCfgBtn");
  const audioDeviceDrawer = document.getElementById("audioDeviceDrawer");
  const micDeviceSelect = document.getElementById("micDeviceSelect");
  const speakerDeviceSelect = document.getElementById("speakerDeviceSelect");
  let serverVoiceState = { enabled: false, state: "idle", muted: false };

  function applyVoiceState(vs) {
    if (!vs) return;
    serverVoiceState = vs;
    speakEnabled = Boolean(vs.enabled);

    if (speakToggleBtn) {
      speakToggleBtn.setAttribute("aria-pressed", String(speakEnabled));
      speakToggleBtn.textContent = speakEnabled ? (vs.muted ? "VOICE: MUTED" : "VOICE: LIVE") : "VOICE: OFF";
      speakToggleBtn.classList.toggle("active", speakEnabled && !vs.muted);
    }
    if (muteBtn) {
      muteBtn.setAttribute("aria-pressed", String(Boolean(vs.muted)));
      muteBtn.textContent = vs.muted ? "MUTED" : "MUTE";
      muteBtn.classList.toggle("active", Boolean(vs.muted));
    }
    if (micBtn) {
      const listening = vs.state === "listening";
      micBtn.classList.toggle("active", listening);
      micBtn.setAttribute("aria-pressed", String(listening));
    }
    if (!isBusy) {
      const mapped = String(vs.state || "idle").toUpperCase();
      if (["IDLE", "LISTENING", "THINKING", "SPEAKING", "MUTED"].includes(mapped)) {
        setState(mapped);
      }
      if (stopBtn) {
        stopBtn.disabled = vs.state !== "speaking";
      }
    }
  }

  async function sendVoiceAction(payload) {
    try {
      const res = await fetch("/api/voice", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (res.ok) {
        applyVoiceState(await res.json());
      }
    } catch (e) {}
  }

  async function pollVoiceState() {
    try {
      const res = await fetch("/api/voice/state", { cache: "no-store" });
      if (res.ok) {
        applyVoiceState(await res.json());
      }
    } catch (e) {}
  }

  async function loadAudioDevices() {
    try {
      const res = await fetch("/api/voice/devices", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (micDeviceSelect) {
        micDeviceSelect.innerHTML = '<option value="">Default Mic</option>';
        (data.inputs || []).forEach((d) => {
          const opt = document.createElement("option");
          opt.value = String(d.index);
          opt.textContent = d.name + (d.default ? " (Default)" : "");
          if (String(d.index) === String(serverVoiceState.mic_device || "")) opt.selected = true;
          micDeviceSelect.appendChild(opt);
        });
      }
      if (speakerDeviceSelect) {
        speakerDeviceSelect.innerHTML = '<option value="">Default Speaker</option>';
        (data.outputs || []).forEach((d) => {
          const opt = document.createElement("option");
          opt.value = String(d.index);
          opt.textContent = d.name + (d.default ? " (Default)" : "");
          if (String(d.index) === String(serverVoiceState.speaker_device || "")) opt.selected = true;
          speakerDeviceSelect.appendChild(opt);
        });
      }
    } catch (e) {}
  }

  if (micBtn) {
    micBtn.onclick = () => sendVoiceAction({ action: "listen_once" });
  }
  if (muteBtn) {
    muteBtn.onclick = () => sendVoiceAction({ action: "toggle_mute" });
  }
  if (audioCfgBtn && audioDeviceDrawer) {
    audioCfgBtn.onclick = () => {
      const open = audioDeviceDrawer.hidden;
      audioDeviceDrawer.hidden = !open;
      audioCfgBtn.setAttribute("aria-expanded", String(open));
      if (open) loadAudioDevices();
    };
  }
  if (micDeviceSelect) {
    micDeviceSelect.onchange = () => sendVoiceAction({ action: "set_devices", mic_device: micDeviceSelect.value });
  }
  if (speakerDeviceSelect) {
    speakerDeviceSelect.onchange = () => sendVoiceAction({ action: "set_devices", speaker_device: speakerDeviceSelect.value });
  }

  window.addEventListener("keydown", (e) => {
    if (e.key === "F4") {
      e.preventDefault();
      sendVoiceAction({ action: "toggle_mute" });
    } else if (e.key === "Escape") {
      sendVoiceAction({ action: "stop" });
      if (streamAbort) streamAbort.abort();
    }
  });

  setInterval(pollVoiceState, 1000);
  pollVoiceState();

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

      if (desktopFlagDot && desktopFlagText) {
        const dt = Boolean(state.desktop_control);
        desktopFlagDot.classList.toggle("on", dt);
        desktopFlagText.textContent = dt ? "ON" : "OFF";
      }

      // Load initial chat history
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

  function appendApprovalCard(ev) {
    if (!chatLog) return;
    const card = document.createElement("div");
    card.className = "chat-msg system";
    card.style.borderColor = "var(--accent-warn)";

    const meta = document.createElement("div");
    meta.className = "msg-meta";
    meta.innerHTML = `<span class="msg-sender" style="color:var(--accent-warn)">[APPROVAL REQUIRED]</span><span class="msg-time">${formatTime()}</span>`;

    const body = document.createElement("div");
    body.className = "msg-body";
    body.textContent = ev.message;

    const btnRow = document.createElement("div");
    btnRow.style.display = "flex";
    btnRow.style.gap = "8px";
    btnRow.style.marginTop = "8px";

    const yesBtn = document.createElement("button");
    yesBtn.className = "hud-btn primary";
    yesBtn.textContent = "ALLOW";

    const noBtn = document.createElement("button");
    noBtn.className = "hud-btn danger";
    noBtn.textContent = "DENY";

    const answer = async (allow) => {
      yesBtn.disabled = noBtn.disabled = true;
      body.textContent += allow ? "\n[DECISION: ALLOWED]" : "\n[DECISION: DENIED]";
      try {
        await fetch("/api/confirm", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: ev.id, allow }),
        });
      } catch (e) {}
    };

    yesBtn.onclick = () => answer(true);
    noBtn.onclick = () => answer(false);

    btnRow.append(yesBtn, noBtn);
    card.append(meta, body, btnRow);
    chatLog.appendChild(card);
    chatLog.scrollTop = chatLog.scrollHeight;
  }

  if (clearLogBtn) {
    clearLogBtn.onclick = () => {
      if (chatLog) {
        chatLog.innerHTML = "";
        appendMessage("SYSTEM", "Communications buffer cleared.");
      }
    };
  }

  if (speakToggleBtn) {
    speakToggleBtn.onclick = () => sendVoiceAction({ action: "toggle" });
  }

  // Auto-resize input & Enter key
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
          } else if (ev.type === "event") {
            // Background tool progress event
            if (orbLabel) orbLabel.textContent = `CORE // ${ev.text.toUpperCase()}`;
          } else if (ev.type === "confirm") {
            appendApprovalCard(ev);
          } else if (ev.type === "done") {
            if (firstToken) {
              replyBody.textContent = ev.reply || "";
            }
            playJarvisChime();
            if (speakEnabled) {
              speakText(ev.reply || fullReply);
            }
          } else if (ev.type === "error") {
            replyBody.textContent += `\n[Error: ${ev.text}]`;
          }
        }
      }
    } catch (e) {
      if (e.name === "AbortError") {
        replyBody.textContent += " [Transmission Aborted]";
      } else {
        replyBody.textContent = `[Network Error: ${e.message}]`;
      }
    } finally {
      isBusy = false;
      streamAbort = null;
      if (!speakEnabled || !window.speechSynthesis || !window.speechSynthesis.speaking) {
        setState("IDLE");
      }
      if (stopBtn) stopBtn.disabled = true;
      if (sendBtn) sendBtn.disabled = false;
      if (cmdInput) cmdInput.focus();
      loadTasks();
    }
  }

  if (stopBtn) {
    stopBtn.onclick = () => {
      if (streamAbort) {
        streamAbort.abort();
      }
      sendVoiceAction({ action: "stop" });
      if ("speechSynthesis" in window) {
        window.speechSynthesis.cancel();
      }
      setState("IDLE");
    };
  }

  /* ---------- Tasks & Routines Manager ---------- */
  const remindersList = document.getElementById("remindersList");
  const routinesList = document.getElementById("routinesList");
  const tasksCountBadge = document.getElementById("tasksCountBadge");

  function formatTimeLeft(dueTimestamp) {
    const diffSec = (dueTimestamp * 1000) - Date.now();
    if (diffSec <= 0) return "due now";
    const diffMin = Math.round(diffSec / 60000);
    if (diffMin < 60) return `in ${diffMin} min`;
    const hours = Math.floor(diffMin / 60);
    const mins = diffMin % 60;
    if (hours < 24) return mins ? `in ${hours}h ${mins}m` : `in ${hours}h`;
    const days = Math.floor(hours / 24);
    return `in ${days}d`;
  }

  async function loadTasks() {
    try {
      const [remsRes, routsRes] = await Promise.all([
        fetch("/api/reminders", { cache: "no-store" }),
        fetch("/api/routines", { cache: "no-store" }),
      ]);
      const remsData = remsRes.ok ? await remsRes.json() : { reminders: [] };
      const routsData = routsRes.ok ? await routsRes.json() : { routines: [] };

      const reminders = remsData.reminders || [];
      const routines = routsData.routines || [];

      if (tasksCountBadge) {
        tasksCountBadge.textContent = String(reminders.length + routines.length);
      }

      // Render Reminders
      if (remindersList) {
        remindersList.innerHTML = "";
        if (reminders.length === 0) {
          remindersList.innerHTML = '<div class="tasks-empty">No active reminders</div>';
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

            info.appendChild(msg);
            info.appendChild(meta);

            const delBtn = document.createElement("button");
            delBtn.className = "task-del-btn";
            delBtn.textContent = "×";
            delBtn.title = "Delete reminder";
            delBtn.onclick = async (e) => {
              e.stopPropagation();
              await fetch(`/api/reminders?id=${r.id}`, { method: "DELETE" });
              loadTasks();
            };

            item.appendChild(info);
            item.appendChild(delBtn);
            remindersList.appendChild(item);
          });
        }
      }

      // Render Routines
      if (routinesList) {
        routinesList.innerHTML = "";
        if (routines.length === 0) {
          routinesList.innerHTML = '<div class="tasks-empty">No routines configured</div>';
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

            info.appendChild(title);
            info.appendChild(meta);

            const actions = document.createElement("div");
            actions.className = "routine-actions";

            const toggleBtn = document.createElement("button");
            toggleBtn.className = `routine-toggle-btn ${rt.enabled ? "on" : ""}`;
            toggleBtn.textContent = rt.enabled ? "ON" : "OFF";
            toggleBtn.title = rt.enabled ? "Disable routine" : "Enable routine";
            toggleBtn.onclick = async (e) => {
              e.stopPropagation();
              await fetch("/api/routines", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ id: rt.id, action: "toggle" }),
              });
              loadTasks();
            };

            const delBtn = document.createElement("button");
            delBtn.className = "task-del-btn";
            delBtn.textContent = "×";
            delBtn.title = "Delete routine";
            delBtn.onclick = async (e) => {
              e.stopPropagation();
              await fetch(`/api/routines?id=${rt.id}`, { method: "DELETE" });
              loadTasks();
            };

            actions.appendChild(toggleBtn);
            actions.appendChild(delBtn);

            item.appendChild(info);
            item.appendChild(actions);
            routinesList.appendChild(item);
          });
        }
      }
    } catch (e) {
      console.warn("Could not load tasks:", e);
    }
  }

  setInterval(loadTasks, 10000);
  loadTasks();

  /* ---------- Notification Delivery & Audio Chime ---------- */
  const seenNotificationIds = new Set();
  let initialNotificationsLoaded = false;

  async function pollNotifications() {
    try {
      const res = await fetch("/api/notifications", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      const notifs = data.notifications || [];

      let hasNewFired = false;

      for (const n of notifs) {
        if (!seenNotificationIds.has(n.id)) {
          seenNotificationIds.add(n.id);
          if (n.type === "voice_transcript") {
            if (initialNotificationsLoaded) {
              appendMessage(n.role === "user" ? "YOU" : "KAI", n.text);
            }
            continue;
          }
          if (initialNotificationsLoaded || n.status === "missed") {
            if (n.status === "fired") {
              appendMessage("KAI", `🔔 [REMINDER] ${n.message}`);
              hasNewFired = true;
            } else if (n.status === "missed") {
              appendMessage("SYSTEM", `⚠️ ${n.text}`);
              hasNewFired = true;
            }
          }
        }
      }

      if (hasNewFired) {
        playJarvisChime();
        loadTasks();
      }
      initialNotificationsLoaded = true;
    } catch (e) {
      console.warn("Error polling notifications:", e);
    }
  }

  setInterval(pollNotifications, 2500);
  pollNotifications();
})();
