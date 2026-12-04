(function (root) {
  "use strict";

  function escapeHtml(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function isSafeHttpUrl(url) {
    if (typeof url !== "string") return false;
    const trimmed = url.trim();
    if (!trimmed || /\s/.test(trimmed)) return false;
    return /^https?:\/\/[^\s<>"']+$/i.test(trimmed);
  }

  const LATEX_MAP = {
    "\\approx": "≈", "\\times": "×", "\\cdot": "·", "\\pm": "±", "\\mp": "∓",
    "\\leq": "≤", "\\le": "≤", "\\geq": "≥", "\\ge": "≥", "\\neq": "≠",
    "\\equiv": "≡", "\\sim": "∼", "\\propto": "∝", "\\infty": "∞",
    "\\rightarrow": "→", "\\leftarrow": "←", "\\leftrightarrow": "↔", "\\to": "→",
    "\\partial": "∂", "\\nabla": "∇", "\\hbar": "ℏ",
    "\\alpha": "α", "\\beta": "β", "\\gamma": "γ", "\\delta": "δ",
    "\\epsilon": "ε", "\\zeta": "ζ", "\\eta": "η", "\\theta": "θ",
    "\\iota": "ι", "\\kappa": "κ", "\\lambda": "λ", "\\mu": "μ",
    "\\nu": "ν", "\\xi": "ξ", "\\pi": "π", "\\rho": "ρ",
    "\\sigma": "σ", "\\tau": "τ", "\\upsilon": "υ", "\\phi": "φ",
    "\\chi": "χ", "\\psi": "ψ", "\\omega": "ω",
    "\\Gamma": "Γ", "\\Delta": "Δ", "\\Theta": "Θ", "\\Lambda": "Λ",
    "\\Xi": "Ξ", "\\Pi": "Π", "\\Sigma": "Σ", "\\Phi": "Φ",
    "\\Psi": "Ψ", "\\Omega": "Ω",
    "\\quad": "  ", "\\qquad": "    ", "\\,": " ", "\\;": " "
  };

  function formatMathHtml(escapedExpr) {
    let s = String(escapedExpr || "").trim();
    s = s.replace(/\\(?:text|mathrm|mathbf)\{([^}]+)\}/g, "$1");
    s = s.replace(/\\hat\{([^}]+)\}/g, "$1\u0302");
    s = s.replace(/\\frac\{([^}]+)\}\{([^}]+)\}/g, "($1 / $2)");
    s = s.replace(/\\sqrt\{([^}]+)\}/g, "√($1)");
    s = s.replace(/\\(?:left|right)(?=[(\[|\]).|\s]|$)/g, "");
    for (const [k, v] of Object.entries(LATEX_MAP)) {
      if (s.includes(k)) s = s.split(k).join(v);
    }
    return s.replace(/(\^\{([^}]+)\}|\^([A-Za-z0-9+-]))|(_\{([^}]+)\}|_([A-Za-z0-9+-]))/g, function (_, sup, supBr, supCh, sub, subBr, subCh) {
      if (sup) return "<sup>" + (supBr !== undefined ? supBr : supCh) + "</sup>";
      return "<sub>" + (subBr !== undefined ? subBr : subCh) + "</sub>";
    });
  }

  function formatInlineNoLinks(escapedText) {
    return escapedText
      .replace(/\*\*([^*\n]+?)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*\n]+?)\*/g, "<em>$1</em>");
  }

  // Single-pass inline tokenizer on already-HTML-escaped text.
  // Precedence: inline code > inline math > markdown link > bare http(s) URL > **bold** > *italic*
  const INLINE_RE = /(`[^`\n]+`)|(\\\([^\n]*?\\\))|(\[[^\]\n]+\]\([^)\s]+\))|(https?:\/\/[^\s<>"')\]]+)|(\*\*[^*\n]+?\*\*)|(\*[^*\n]+?\*)/g;

  function renderInline(escapedLine) {
    let out = "";
    let last = 0;
    INLINE_RE.lastIndex = 0;
    let m;
    while ((m = INLINE_RE.exec(escapedLine)) !== null) {
      if (m.index > last) {
        out += escapedLine.slice(last, m.index);
      }
      if (m[1]) {
        // Inline code
        out += "<code>" + m[1].slice(1, -1) + "</code>";
      } else if (m[2]) {
        // Inline math \(...\)
        out += '<span class="math-inline">' + formatMathHtml(m[2].slice(2, -2)) + "</span>";
      } else if (m[3]) {
        // Markdown link [label](url)
        const tok = m[3];
        const sep = tok.indexOf("](");
        const label = tok.slice(1, sep);
        const url = tok.slice(sep + 2, -1);
        if (isSafeHttpUrl(url)) {
          out += `<a href="${url}" target="_blank" rel="noopener noreferrer">${formatInlineNoLinks(label)}</a>`;
        } else {
          // Unsafe scheme (e.g. javascript:, data:, file:) stays plain text
          out += tok;
        }
      } else if (m[4]) {
        // Bare http/https URL
        let url = m[4];
        let trail = "";
        // Strip trailing HTML-escaped angle/quote entities or punctuation
        const entMatch = url.match(/(&(lt|gt|quot|#39);)+$/);
        if (entMatch) {
          trail = entMatch[0] + trail;
          url = url.slice(0, -entMatch[0].length);
        }
        const punctMatch = url.match(/[.,:!?)]+$/);
        if (punctMatch) {
          trail = punctMatch[0] + trail;
          url = url.slice(0, -punctMatch[0].length);
        }
        if (isSafeHttpUrl(url)) {
          out += `<a href="${url}" target="_blank" rel="noopener noreferrer">${url}</a>${trail}`;
        } else {
          out += m[4];
        }
      } else if (m[5]) {
        // **bold**
        out += "<strong>" + m[5].slice(2, -2) + "</strong>";
      } else if (m[6]) {
        // *italic*
        out += "<em>" + m[6].slice(1, -1) + "</em>";
      }
      last = m.index + m[0].length;
    }
    if (last < escapedLine.length) {
      out += escapedLine.slice(last);
    }
    return out;
  }

  function renderCodeBox(lang, codeLines) {
    const label = lang || "code";
    return (
      '<div class="code-box">' +
      '<div class="code-head"><span class="code-lang">' + label + '</span>' +
      '<button type="button" class="code-copy-btn">Copy code</button></div>' +
      '<pre class="md-code-block"><code>' + codeLines.join("\n") + "</code></pre>" +
      "</div>"
    );
  }

  function renderMarkdown(text) {
    const escaped = escapeHtml(text).replace(/\r\n?/g, "\n");
    if (!escaped) return "";

    const lines = escaped.split("\n");
    const parts = [];
    let inCode = false;
    let codeLang = "code";
    let codeLines = [];
    let listTag = null;
    let paraLines = [];
    let mathBlock = null;

    function flushPara() {
      if (paraLines.length) {
        parts.push("<p>" + paraLines.join("<br>") + "</p>");
        paraLines = [];
      }
    }

    function flushList() {
      if (listTag) {
        parts.push("</" + listTag + ">");
        listTag = null;
      }
    }

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const trimmed = line.trim();

      if (inCode) {
        if (trimmed.startsWith("```")) {
          parts.push(renderCodeBox(codeLang, codeLines));
          inCode = false;
          codeLang = "code";
          codeLines = [];
        } else {
          codeLines.push(line);
        }
        continue;
      }

      if (trimmed.startsWith("```")) {
        flushPara();
        flushList();
        inCode = true;
        codeLang = trimmed.slice(3).trim() || "code";
        codeLines = [];
        continue;
      }

      if (mathBlock !== null) {
        if (trimmed.endsWith("\\]") || trimmed.endsWith("$$")) {
          const part = trimmed.replace(/(\\\]|\$\$)$/, "").trim();
          if (part) mathBlock.push(part);
          flushPara();
          flushList();
          parts.push('<div class="math-block">' + formatMathHtml(mathBlock.join(" ")) + "</div>");
          mathBlock = null;
        } else {
          mathBlock.push(trimmed);
        }
        continue;
      }

      if (trimmed.startsWith("\\[") || trimmed.startsWith("$$")) {
        const closeTag = trimmed.startsWith("\\[") ? "\\]" : "$$";
        flushPara();
        flushList();
        if (trimmed.length > 2 && trimmed.endsWith(closeTag)) {
          const expr = trimmed.slice(2, -closeTag.length).trim();
          parts.push('<div class="math-block">' + formatMathHtml(expr) + "</div>");
          continue;
        }
        const first = trimmed.slice(2).trim();
        mathBlock = first ? [first] : [];
        continue;
      }

      const headingMatch = line.match(/^\s{0,3}#{1,4}\s+(.*)$/);
      if (headingMatch) {
        flushPara();
        flushList();
        parts.push("<h4>" + renderInline(headingMatch[1]) + "</h4>");
        continue;
      }

      const listMatch = line.match(/^(\s*)(?:([-*•])|(\d+)[.)])\s+(.*)$/);
      if (listMatch) {
        flushPara();
        const ordered = Boolean(listMatch[3]);
        const wantTag = ordered ? "ol" : "ul";
        if (listTag !== wantTag) {
          flushList();
          parts.push('<' + wantTag + ' class="md-list">');
          listTag = wantTag;
        }
        const liAttr = ordered ? ' value="' + parseInt(listMatch[3], 10) + '"' : "";
        parts.push("<li" + liAttr + ">" + renderInline(listMatch[4]) + "</li>");
        continue;
      }

      flushList();

      if (!trimmed) {
        flushPara();
        continue;
      }

      paraLines.push(renderInline(line));
    }

    // Handle unclosed code block, math block, or list (important for streaming)
    if (inCode) {
      parts.push(renderCodeBox(codeLang, codeLines));
    }
    if (mathBlock !== null && mathBlock.length > 0) {
      parts.push('<div class="math-block">' + formatMathHtml(mathBlock.join(" ")) + "</div>");
    }
    flushList();
    flushPara();

    return parts.join("");
  }

  function installCopyHandler(el) {
    if (!el || el.dataset.kaiCopyHandlerInstalled) return;
    el.dataset.kaiCopyHandlerInstalled = "1";
    el.addEventListener("click", async function (e) {
      const btn = e.target && e.target.closest ? e.target.closest(".code-copy-btn") : null;
      if (!btn) return;
      const box = btn.closest(".code-box");
      const codeEl = box ? box.querySelector("pre code") : null;
      const codeText = codeEl ? (codeEl.textContent || "") : "";
      try {
        await navigator.clipboard.writeText(codeText);
      } catch (err) {
        const t = document.createElement("textarea");
        t.value = codeText;
        document.body.appendChild(t);
        t.select();
        try { document.execCommand("copy"); } catch (e2) {}
        t.remove();
      }
      btn.textContent = "Copied!";
      setTimeout(function () {
        if (btn.isConnected) btn.textContent = "Copy code";
      }, 1800);
    });
  }

  function renderToElement(el, text) {
    if (!el) return;
    installCopyHandler(el);
    el.innerHTML = renderMarkdown(text);
  }

  function isNativeWindow() {
    return typeof window !== "undefined" && Boolean(window.pywebview);
  }

  function openExternalUrl(url) {
    if (!isSafeHttpUrl(url)) return;
    fetch("/api/open-url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: url }),
    }).catch(function () {});
  }

  function installLinkHandler(container) {
    if (!container || container.dataset.kaiLinkHandlerInstalled) return;
    container.dataset.kaiLinkHandlerInstalled = "1";
    container.addEventListener("click", function (e) {
      const a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
      if (!a) return;
      const href = a.getAttribute("href") || "";
      if (!isSafeHttpUrl(href)) {
        e.preventDefault();
        return;
      }
      if (isNativeWindow()) {
        e.preventDefault();
        openExternalUrl(href);
      }
    });
  }

  function renderSourcesRow(container, sources) {
    if (!container) return;
    const existing = container.querySelector(".sources-row");
    if (existing) existing.remove();
    if (!Array.isArray(sources) || sources.length === 0) return;

    const seen = new Set();
    const valid = [];
    for (let i = 0; i < sources.length; i++) {
      const s = sources[i];
      if (!s || typeof s !== "object") continue;
      const url = String(s.url || "").trim();
      if (!isSafeHttpUrl(url) || seen.has(url)) continue;
      seen.add(url);
      valid.push({
        url: url,
        title: String(s.title || "").replace(/\s+/g, " ").trim(),
      });
      if (valid.length >= 5) break;
    }
    if (valid.length === 0) return;

    const row = document.createElement("div");
    row.className = "sources-row";
    const label = document.createElement("span");
    label.className = "sources-label";
    label.textContent = "SOURCES";
    const chips = document.createElement("div");
    chips.className = "sources-chips";

    for (let i = 0; i < valid.length; i++) {
      const item = valid[i];
      let domain = "";
      try {
        domain = new URL(item.url).hostname.replace(/^www\./i, "");
      } catch (e) {
        domain = item.url;
      }
      let shortTitle = item.title;
      if (shortTitle.length > 34) {
        shortTitle = shortTitle.slice(0, 31).trimEnd() + "...";
      }

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "source-chip";
      btn.title = item.title ? item.title + " (" + item.url + ")" : item.url;

      const domSpan = document.createElement("span");
      domSpan.className = "source-domain";
      domSpan.textContent = domain;
      btn.appendChild(domSpan);

      if (shortTitle && shortTitle.toLowerCase() !== domain.toLowerCase()) {
        const titleSpan = document.createElement("span");
        titleSpan.className = "source-title";
        titleSpan.textContent = shortTitle;
        btn.appendChild(titleSpan);
      }

      btn.addEventListener("click", function () {
        openExternalUrl(item.url);
      });
      chips.appendChild(btn);
    }

    row.appendChild(label);
    row.appendChild(chips);
    container.appendChild(row);
  }

  const api = {
    escapeHtml,
    isSafeHttpUrl,
    renderInline,
    renderMarkdown,
    renderToElement,
    openExternalUrl,
    installLinkHandler,
    renderSourcesRow,
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.KaiMarkdown = api;
  }
})(typeof window !== "undefined" ? window : globalThis);
