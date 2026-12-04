(function (global) {
  "use strict";

  const HEX_RE = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/;
  const DEFAULT_HUD_HEX = "#00d4ff";

  function normalizeHex(value) {
    const raw = String(value || "").trim();
    if (!raw) return "";
    if (!HEX_RE.test(raw)) return null;
    if (raw.length === 4) {
      return ("#" + raw[1] + raw[1] + raw[2] + raw[2] + raw[3] + raw[3]).toLowerCase();
    }
    return raw.toLowerCase();
  }

  function hexToRgb(hex) {
    const clean = normalizeHex(hex) || DEFAULT_HUD_HEX;
    const n = parseInt(clean.slice(1), 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }

  function rgbToHex(r, g, b) {
    const clamp = (v) => Math.max(0, Math.min(255, Math.round(v)));
    return (
      "#" +
      [clamp(r), clamp(g), clamp(b)]
        .map((v) => v.toString(16).padStart(2, "0"))
        .join("")
    );
  }

  function linearChannel(c) {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  }

  function relativeLuminance(rgb) {
    return 0.2126 * linearChannel(rgb[0]) + 0.7152 * linearChannel(rgb[1]) + 0.0722 * linearChannel(rgb[2]);
  }

  function contrastRatio(lumA, lumB) {
    const hi = Math.max(lumA, lumB);
    const lo = Math.min(lumA, lumB);
    return (hi + 0.05) / (lo + 0.05);
  }

  function mixRgb(rgbA, rgbB, t) {
    return [
      rgbA[0] + (rgbB[0] - rgbA[0]) * t,
      rgbA[1] + (rgbB[1] - rgbA[1]) * t,
      rgbA[2] + (rgbB[2] - rgbA[2]) * t,
    ];
  }

  function ensureContrastHex(rgb, bgRgb, minRatio) {
    const bgLum = relativeLuminance(bgRgb);
    let cur = rgb.slice();
    if (contrastRatio(relativeLuminance(cur), bgLum) >= minRatio) {
      return rgbToHex(cur[0], cur[1], cur[2]);
    }
    const target = bgLum > 0.5 ? [0, 0, 0] : [255, 255, 255];
    for (let step = 1; step <= 20; step++) {
      const candidate = mixRgb(rgb, target, step / 20);
      if (contrastRatio(relativeLuminance(candidate), bgLum) >= minRatio) {
        return rgbToHex(candidate[0], candidate[1], candidate[2]);
      }
    }
    return rgbToHex(target[0], target[1], target[2]);
  }

  function isClassicDarkActive() {
    const t = document.documentElement.dataset.theme;
    if (t === "dark") return true;
    if (t === "light") return false;
    return Boolean(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
  }

  function applyAccent(hex, mode) {
    const norm = normalizeHex(hex);
    const root = document.documentElement;
    if (mode === "hud") {
      const effective = norm || DEFAULT_HUD_HEX;
      const rgb = hexToRgb(effective);
      root.style.setProperty("--accent-cyan", effective);
      root.style.setProperty("--accent-cyan-rgb", `${rgb[0]}, ${rgb[1]}, ${rgb[2]}`);
      root.style.setProperty("--kai-accent", effective);
      root.style.setProperty("--kai-accent-text", effective);
      return effective;
    }

    // Classic UI mode: keep text readable in both light and dark themes
    if (!norm) {
      root.style.removeProperty("--accent");
      root.style.removeProperty("--accent-ink");
      root.style.removeProperty("--accent-soft");
      root.style.removeProperty("--accent-text");
      root.style.removeProperty("--kai-accent");
      root.style.removeProperty("--kai-accent-text");
      return "";
    }
    const rgb = hexToRgb(norm);
    const dark = isClassicDarkActive();
    const surfaceRgb = dark ? [20, 30, 36] : [255, 255, 255];
    const readableText = ensureContrastHex(rgb, surfaceRgb, 4.5);
    const lum = relativeLuminance(rgb);
    const whiteContrast = contrastRatio(lum, 1.0);
    const darkInkContrast = contrastRatio(lum, relativeLuminance([13, 20, 24]));
    const accentInk = whiteContrast >= darkInkContrast ? "#ffffff" : "#0d1418";
    const softAlpha = dark ? 0.18 : 0.12;

    root.style.setProperty("--accent", norm);
    root.style.setProperty("--accent-ink", accentInk);
    root.style.setProperty("--accent-soft", `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${softAlpha})`);
    root.style.setProperty("--accent-text", readableText);
    root.style.setProperty("--kai-accent", norm);
    root.style.setProperty("--kai-accent-text", readableText);
    return norm;
  }

  let chimeCtx = null;
  function playReplyChime(enabled, force) {
    if (!enabled && !force) return;
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      if (!chimeCtx || chimeCtx.state === "closed") {
        chimeCtx = new AudioCtx();
      }
      if (chimeCtx.state === "suspended") chimeCtx.resume();
      const now = chimeCtx.currentTime;
      const osc = chimeCtx.createOscillator();
      const gain = chimeCtx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(587.33, now);
      osc.frequency.exponentialRampToValueAtTime(880, now + 0.08);
      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.exponentialRampToValueAtTime(0.11, now + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.18);
      osc.connect(gain);
      gain.connect(chimeCtx.destination);
      osc.start(now);
      osc.stop(now + 0.19);
    } catch (e) {}
  }

  function hslToHex(h) {
    const s = 1;
    const l = 0.5;
    const k = (n) => (n + h / 30) % 12;
    const a = s * Math.min(l, 1 - l);
    const f = (n) => l - a * Math.max(-1, Math.min(k(n) - 3, 9 - k(n), 1));
    return rgbToHex(f(0) * 255, f(8) * 255, f(4) * 255);
  }

  function hexToHue(hex) {
    const [r0, g0, b0] = hexToRgb(hex);
    const r = r0 / 255;
    const g = g0 / 255;
    const b = b0 / 255;
    const max = Math.max(r, g, b);
    const min = Math.min(r, g, b);
    const d = max - min;
    if (d === 0) return 195;
    let h = 0;
    if (max === r) h = ((g - b) / d) % 6;
    else if (max === g) h = (b - r) / d + 2;
    else h = (r - g) / d + 4;
    h = Math.round(h * 60);
    return h < 0 ? h + 360 : h;
  }

  function bindColorWheel(canvas, hexInput, swatchEl, defaultBtn, errorEl, onChange) {
    if (!canvas) return { setHex: function () {} };
    const ctx = canvas.getContext("2d");
    const cx = canvas.width / 2;
    const cy = canvas.height / 2;
    const outerR = Math.min(cx, cy) - 8;
    const innerR = outerR - 18;
    let currentHex = normalizeHex(hexInput ? hexInput.value : "") || DEFAULT_HUD_HEX;

    function draw() {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      for (let deg = 0; deg < 360; deg += 2) {
        const a0 = ((deg - 1) * Math.PI) / 180;
        const a1 = ((deg + 2) * Math.PI) / 180;
        ctx.beginPath();
        ctx.arc(cx, cy, (outerR + innerR) / 2, a0, a1);
        ctx.lineWidth = outerR - innerR;
        ctx.strokeStyle = `hsl(${deg}, 100%, 50%)`;
        ctx.stroke();
      }
      ctx.beginPath();
      ctx.arc(cx, cy, innerR - 6, 0, Math.PI * 2);
      ctx.fillStyle = currentHex;
      ctx.fill();

      const hue = hexToHue(currentHex);
      const rad = (hue * Math.PI) / 180;
      const hx = cx + Math.cos(rad) * ((outerR + innerR) / 2);
      const hy = cy + Math.sin(rad) * ((outerR + innerR) / 2);
      ctx.beginPath();
      ctx.arc(hx, hy, 7, 0, Math.PI * 2);
      ctx.fillStyle = "#ffffff";
      ctx.fill();
      ctx.lineWidth = 2;
      ctx.strokeStyle = "#020810";
      ctx.stroke();
    }

    function setHex(hex, notify) {
      const norm = normalizeHex(hex);
      if (norm === null) return;
      currentHex = norm || DEFAULT_HUD_HEX;
      if (hexInput) hexInput.value = norm || "";
      if (swatchEl) swatchEl.style.background = currentHex;
      if (errorEl) errorEl.textContent = "";
      draw();
      if (notify && typeof onChange === "function") onChange(norm);
    }

    function pickAt(clientX, clientY) {
      const rect = canvas.getBoundingClientRect();
      const dx = clientX - rect.left - cx;
      const dy = clientY - rect.top - cy;
      let deg = (Math.atan2(dy, dx) * 180) / Math.PI;
      if (deg < 0) deg += 360;
      setHex(hslToHex(deg), true);
    }

    let dragging = false;
    canvas.addEventListener("pointerdown", (e) => {
      dragging = true;
      canvas.setPointerCapture(e.pointerId);
      pickAt(e.clientX, e.clientY);
    });
    canvas.addEventListener("pointermove", (e) => {
      if (dragging) pickAt(e.clientX, e.clientY);
    });
    canvas.addEventListener("pointerup", () => {
      dragging = false;
    });
    canvas.addEventListener("pointercancel", () => {
      dragging = false;
    });

    if (hexInput) {
      hexInput.addEventListener("input", () => {
        const val = hexInput.value.trim();
        if (!val) {
          if (errorEl) errorEl.textContent = "";
          currentHex = DEFAULT_HUD_HEX;
          if (swatchEl) swatchEl.style.background = currentHex;
          draw();
          if (typeof onChange === "function") onChange("");
          return;
        }
        const norm = normalizeHex(val);
        if (norm === null) {
          if (errorEl) errorEl.textContent = "Enter a valid hex colour (e.g. #00d4ff).";
          return;
        }
        if (errorEl) errorEl.textContent = "";
        currentHex = norm;
        if (swatchEl) swatchEl.style.background = currentHex;
        draw();
        if (typeof onChange === "function") onChange(norm);
      });
    }

    if (defaultBtn) {
      defaultBtn.addEventListener("click", () => {
        setHex("", true);
      });
    }

    draw();
    return { setHex };
  }

  async function migrateLocalSettings(serverSettings, postFn) {
    const saved = new Set(Array.isArray(serverSettings && serverSettings.saved_keys) ? serverSettings.saved_keys : []);
    const payload = {};
    try {
      if (!saved.has("accent_color")) {
        const hudAccent = normalizeHex(localStorage.getItem("kai-hud-accent"));
        if (hudAccent) payload.accent_color = hudAccent;
      }
      if (!saved.has("read_aloud")) {
        const hudSpeak = localStorage.getItem("kai-hud-speak");
        const classicSpeak = localStorage.getItem("kai-speak");
        if (hudSpeak === "on" || classicSpeak === "on") payload.read_aloud = true;
      }
      if (!saved.has("voice_uri")) {
        const voice = localStorage.getItem("kai-voice");
        if (voice) payload.voice_uri = voice;
      }
      if (!saved.has("reply_chime")) {
        const sound = localStorage.getItem("kai-sound");
        if (sound === "off") payload.reply_chime = false;
      }
    } catch (e) {}

    if (Object.keys(payload).length > 0 && typeof postFn === "function") {
      return await postFn(payload);
    }
    return null;
  }

  function buildSettingsMarkup() {
    return `
      <div class="kai-settings-form">
        <div class="kai-settings-card">
          <div class="kai-settings-card-title">Identity &amp; Behaviour</div>
          <label class="kai-setting-label" for="kaiSetName">Assistant name</label>
          <input class="kai-field" id="kaiSetName" maxlength="40" required>

          <label class="kai-setting-label" for="kaiSetRole">Assistant role</label>
          <textarea class="kai-field kai-textarea-multi" id="kaiSetRole" rows="2" maxlength="200"></textarea>

          <label class="kai-setting-label" for="kaiSetTone">Tone</label>
          <textarea class="kai-field kai-textarea-multi" id="kaiSetTone" rows="2" maxlength="100"></textarea>

          <label class="kai-setting-label" for="kaiSetInstr">Extra instructions</label>
          <textarea class="kai-field kai-textarea-tall" id="kaiSetInstr" rows="4" maxlength="2000" placeholder="e.g. Address me by name, explain from first principles..."></textarea>

          <div style="display:flex; justify-content:flex-end; margin-top:8px;">
            <button type="button" class="btn ghost kai-reset-btn" id="kaiSetReset">Reset persona</button>
          </div>
        </div>

        <div class="kai-settings-card">
          <div class="kai-settings-card-title">Model &amp; Memory</div>
          <label class="kai-setting-label" for="kaiSetModel">Model</label>
          <select class="kai-field" id="kaiSetModel"></select>
          <p class="kai-setting-note" id="kaiSetModelNote"></p>

          <label class="kai-setting-label">Long-term memory</label>
          <div class="kai-memory-add-row">
            <input class="kai-field" id="kaiSetMemInput" maxlength="300" placeholder="Add a lasting fact...">
            <button type="button" class="btn primary" id="kaiSetMemAdd">Add</button>
          </div>
          <div id="kaiSetMemList" class="kai-memory-list"></div>
          <div style="display:flex; justify-content:flex-end; margin-top:6px;">
            <button type="button" class="btn ghost" id="kaiSetMemClear">Clear all memory</button>
          </div>
        </div>

        <div class="kai-settings-card">
          <div class="kai-settings-card-title">Audio &amp; Speech</div>
          <label class="kai-setting-label" for="kaiSetMic">Microphone</label>
          <div class="kai-setting-row-inline">
            <select class="kai-field" id="kaiSetMic" style="flex:1"></select>
            <button type="button" class="btn" id="kaiSetMicRefresh">Refresh</button>
          </div>

          <div class="kai-setting-row">
            <div>
              <label class="kai-setting-label" for="kaiSetReadAloud" style="margin:0">Read-aloud</label>
              <div class="kai-setting-note">Read assistant replies out loud</div>
            </div>
            <input type="checkbox" class="kai-checkbox" id="kaiSetReadAloud">
          </div>

          <label class="kai-setting-label" for="kaiSetVoice">Read-aloud voice</label>
          <div class="kai-setting-row-inline">
            <select class="kai-field" id="kaiSetVoice" style="flex:1"></select>
            <button type="button" class="btn" id="kaiSetVoiceTest">Test</button>
          </div>

          <div class="kai-setting-row">
            <div>
              <label class="kai-setting-label" for="kaiSetChime" style="margin:0">Reply chime</label>
              <div class="kai-setting-note">Audio chime on reply completion</div>
            </div>
            <div class="kai-setting-row-inline">
              <button type="button" class="btn ghost" id="kaiSetChimeTest">Test Chime</button>
              <input type="checkbox" class="kai-checkbox" id="kaiSetChime">
            </div>
          </div>
        </div>

        <div class="kai-settings-card">
          <div class="kai-settings-card-title">Appearance</div>
          <label class="kai-setting-label" for="kaiSetColorHex">Accent colour</label>
          <div class="kai-color-picker">
            <div class="kai-color-wheel-wrap">
              <canvas id="kaiSetColorWheel" class="kai-color-wheel-canvas" width="136" height="136"></canvas>
              <div class="kai-color-controls">
                <div class="kai-color-preview-row">
                  <span id="kaiSetColorSwatch" class="kai-color-swatch"></span>
                  <input class="kai-field" id="kaiSetColorHex" maxlength="7" placeholder="#00d4ff" aria-label="Accent colour hex">
                </div>
                <button type="button" class="btn" id="kaiSetColorDefault">Default</button>
                <div id="kaiSetColorError" class="kai-color-error" role="alert"></div>
              </div>
            </div>
          </div>
        </div>
      </div>
    `;
  }

  global.KaiSharedSettings = {
    DEFAULT_HUD_HEX,
    normalizeHex,
    hexToRgb,
    applyAccent,
    playReplyChime,
    bindColorWheel,
    migrateLocalSettings,
    buildSettingsMarkup,
  };
})(window);
