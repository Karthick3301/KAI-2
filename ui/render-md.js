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

  function formatInlineNoLinks(escapedText) {
    return escapedText
      .replace(/\*\*([^*\n]+?)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*\n]+?)\*/g, "<em>$1</em>");
  }

  // Single-pass inline tokenizer on already-HTML-escaped text.
  // Precedence: inline code > markdown link > bare http(s) URL > **bold** > *italic*
  const INLINE_RE = /(`[^`\n]+`)|(\[[^\]\n]+\]\([^)\s]+\))|(https?:\/\/[^\s<>"')\]]+)|(\*\*[^*\n]+?\*\*)|(\*[^*\n]+?\*)/g;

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
        // Markdown link [label](url)
        const tok = m[2];
        const sep = tok.indexOf("](");
        const label = tok.slice(1, sep);
        const url = tok.slice(sep + 2, -1);
        if (isSafeHttpUrl(url)) {
          out += `<a href="${url}" target="_blank" rel="noopener noreferrer">${formatInlineNoLinks(label)}</a>`;
        } else {
          // Unsafe scheme (e.g. javascript:, data:, file:) stays plain text
          out += tok;
        }
      } else if (m[3]) {
        // Bare http/https URL
        let url = m[3];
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
          out += m[3];
        }
      } else if (m[4]) {
        // **bold**
        out += "<strong>" + m[4].slice(2, -2) + "</strong>";
      } else if (m[5]) {
        // *italic*
        out += "<em>" + m[5].slice(1, -1) + "</em>";
      }
      last = m.index + m[0].length;
    }
    if (last < escapedLine.length) {
      out += escapedLine.slice(last);
    }
    return out;
  }

  function renderMarkdown(text) {
    const escaped = escapeHtml(text).replace(/\r\n?/g, "\n");
    if (!escaped) return "";

    const lines = escaped.split("\n");
    const parts = [];
    let inCode = false;
    let codeLines = [];
    let inList = false;
    let paraLines = [];

    function flushPara() {
      if (paraLines.length) {
        parts.push("<p>" + paraLines.join("<br>") + "</p>");
        paraLines = [];
      }
    }

    function flushList() {
      if (inList) {
        parts.push("</ul>");
        inList = false;
      }
    }

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const trimmed = line.trim();

      if (inCode) {
        if (trimmed.startsWith("```")) {
          parts.push('<pre class="md-code-block"><code>' + codeLines.join("\n") + "</code></pre>");
          inCode = false;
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
        codeLines = [];
        continue;
      }

      const listMatch = line.match(/^\s*-\s+(.*)$/);
      if (listMatch) {
        flushPara();
        if (!inList) {
          parts.push('<ul class="md-list">');
          inList = true;
        }
        parts.push("<li>" + renderInline(listMatch[1]) + "</li>");
        continue;
      }

      flushList();

      if (!trimmed) {
        flushPara();
        continue;
      }

      paraLines.push(renderInline(line));
    }

    // Handle unclosed code block or list (important for streaming)
    if (inCode) {
      parts.push('<pre class="md-code-block"><code>' + codeLines.join("\n") + "</code></pre>");
    }
    flushList();
    flushPara();

    return parts.join("");
  }

  function renderToElement(el, text) {
    if (!el) return;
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
