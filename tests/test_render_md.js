const assert = require("node:assert/strict");
const { renderMarkdown } = require("../ui/render-md.js");

// 1. HTML escaping
{
  const out = renderMarkdown('<script>alert("xss")</script> & <img src=x onerror=alert(1)>');
  assert.ok(!out.includes("<script>"));
  assert.ok(!out.includes("<img"));
  assert.ok(out.includes("&lt;script&gt;"));
  assert.ok(out.includes("&amp;"));
}

// 2. Markdown link & bare URL conversion
{
  const out = renderMarkdown("See [Wikipedia](https://en.wikipedia.org/wiki/Dhanush) and http://example.com/docs.");
  assert.ok(out.includes('<a href="https://en.wikipedia.org/wiki/Dhanush" target="_blank" rel="noopener noreferrer">Wikipedia</a>'));
  assert.ok(out.includes('<a href="http://example.com/docs" target="_blank" rel="noopener noreferrer">http://example.com/docs</a>.'));
}

// 3. Unsafe schemes stay as plain text
{
  for (const url of ["javascript:alert(1)", "data:text/html,hi", "file:///etc/passwd"]) {
    const out = renderMarkdown(`[bad](${url})`);
    assert.ok(!out.includes("<a "), `Should not create <a> for ${url}`);
    assert.ok(out.includes(`[bad](${url})`));
  }
}

// 4. Half-received link and code block during streaming
{
  const halfLink = renderMarkdown("Check [Wikipedia](https://en.wik");
  assert.ok(!halfLink.includes("undefined"));
  assert.ok(halfLink.includes("[Wikipedia]("));

  const halfCode = renderMarkdown("Code:\n```js\nconst x = 1;");
  assert.ok(halfCode.includes('<pre class="md-code-block"><code>const x = 1;</code></pre>'));
}

// 5. Bold, italic, inline code, bullet list
{
  const out = renderMarkdown("**bold** and *italic* and `code`\n- item 1\n- item 2");
  assert.ok(out.includes("<strong>bold</strong>"));
  assert.ok(out.includes("<em>italic</em>"));
  assert.ok(out.includes("<code>code</code>"));
  assert.ok(out.includes('<ul class="md-list"><li>item 1</li><li>item 2</li></ul>'));
}

// 6. Code block language label and Copy code button
{
  const out = renderMarkdown("```python\nprint(1)\n```");
  assert.ok(out.includes('class="code-box"'));
  assert.ok(out.includes('class="code-head"'));
  assert.ok(out.includes('<span class="code-lang">python</span>'));
  assert.ok(out.includes('class="code-copy-btn"'));
  assert.ok(out.includes('<pre class="md-code-block"><code>print(1)</code></pre>'));

  const noLang = renderMarkdown("```\nplain\n```");
  assert.ok(noLang.includes('<span class="code-lang">code</span>'));
}

// 7. Headings and numbered lists
{
  const out = renderMarkdown("### Heading **One**\n1. First\n2. Second");
  assert.ok(out.includes("<h4>Heading <strong>One</strong></h4>"));
  assert.ok(out.includes('<ol class="md-list">'));
  assert.ok(out.includes('<li value="1">First</li>'));
  assert.ok(out.includes('<li value="2">Second</li>'));
}

// 8. Inline and block math
{
  const out = renderMarkdown("Energy \\(E = mc^2\\)\n\\[\n\\frac{a}{b} + \\alpha_i\n\\]");
  assert.ok(out.includes('class="math-inline"'));
  assert.ok(out.includes("<sup>2</sup>"));
  assert.ok(out.includes('class="math-block"'));
  assert.ok(out.includes("(a / b)"));
  assert.ok(out.includes("α<sub>i</sub>"));
}

// 9. Malicious HTML stays escaped across headings, lists, code, math, and links
{
  const malicious = [
    '# <svg onload=alert(1)>',
    '1. <img src=x onerror=alert(1)>',
    '```html"><script>alert(1)</script>',
    '<iframe src="javascript:alert(1)"></iframe>',
    '```',
    '\\(<img src=x onerror=alert(1)>\\)',
    '[click](javascript:alert(1))',
  ].join("\n");
  const out = renderMarkdown(malicious);
  assert.ok(!out.includes("<script"));
  assert.ok(!out.includes("<img"));
  assert.ok(!out.includes("<svg"));
  assert.ok(!out.includes("<iframe"));
  assert.ok(!out.includes('href="javascript:'));
  assert.ok(out.includes("&lt;svg onload=alert(1)&gt;"));
  assert.ok(out.includes("&lt;img src=x onerror=alert(1)&gt;"));
  assert.ok(out.includes("&lt;iframe src=&quot;javascript:alert(1)&quot;&gt;"));
}

console.log("test_render_md.js: all assertions passed");
