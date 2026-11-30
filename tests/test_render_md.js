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

console.log("test_render_md.js: all assertions passed");
