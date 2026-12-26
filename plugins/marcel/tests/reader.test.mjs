// Run with `node --test`. The renderer is checked with the vendored markdown-it, as the page uses it.
import { test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { headingSlug, toHtml, toInlineHtml, toPlainText } from "../room/reader.js";

const markdownit = createRequire(import.meta.url)("../room/markdown-it.min.js");
const html = (md) => toHtml(md, markdownit);
const inline = (md) => toInlineHtml(md, markdownit);
const count = (text, part) => text.split(part).length - 1;

test("test_reader_escapes_html", () => {
  for (const render of [html, inline]) {
    const out = render('<script>alert(1)</script> and <img src=x onerror="alert(1)">');
    assert.ok(!/<script|<img/i.test(out), out);
    assert.ok(out.includes("&lt;script&gt;alert(1)&lt;/script&gt;"), out);
    assert.ok(out.includes("&lt;img src=x onerror="), out);
  }
  assert.ok(!/<b>/.test(html("a\n\n<b>block</b>\n\n<div onclick=x>\n")));
});

test("test_reader_blocks_images_and_schemes", () => {
  const image = html("![the *logo* <b>](https://x/y.png \"t\")");
  assert.ok(!/<img/i.test(image) && !image.includes("https://x"), image);
  assert.ok(image.includes("the logo &lt;b&gt;"), image);
  assert.ok(!html("![ref][r]\n\n[r]: https://x/y.png").includes("https://x"));
  // an image inside a link keeps the link and loses the image
  assert.match(html("[![alt](https://x/y.png)](https://z/)"), /<a href="https:\/\/z\/"[^>]*>alt<\/a>/);

  assert.ok(!/href="javascript/i.test(html("[a](javascript:alert(1))")));
  for (const target of ["mailto:a@b.c", "tel:123", "ftp://x/y", "JaVaScRiPt:alert(1)", "//evil.example/x",
    "/api/snapshot", "README.md", "../01-prd.md", "docs/01-prd.md", "07-other.md", "01-prd.md.exe", "01-PRD.md",
    "https:evil", "data:text/html,x", "vbscript:x", "file:///etc/passwd", "&#106;avascript:alert(1)"]) {
    for (const render of [html, inline]) {
      const out = render(`before [the **label**](${target}) after`);
      assert.ok(!/<a\b|<\/a>|href=/i.test(out), `${target}: ${out}`);
      assert.ok(out.includes("<strong>label</strong>"), out);
    }
  }
  // only the refused link of a paragraph loses its tags
  const mixed = html("[no](mailto:a@b.c) [yes](https://x.example/) [no](ftp://x)");
  assert.equal(count(mixed, "<a "), 1);
  assert.equal(count(mixed, "</a>"), 1);
  assert.ok(html("[a](https://x.example/ \"\\\" onclick=alert(1) x=\\\"\")").includes("&quot; onclick"));
});

test("test_reader_internal_links", () => {
  const out = html("[PRD](01-prd.md#goal)");
  assert.ok(out.includes('data-doc="01-prd.md"') && out.includes('data-anchor="goal"'), out);
  assert.ok(!/href="[^#]/.test(out) && !out.includes("target="), out);
  assert.ok(html("[Plan](./06-implementation-plan.md)").includes('data-doc="06-implementation-plan.md"'));
  const here = html("[below](#main-features)");
  assert.ok(here.includes('data-anchor="main-features"') && !here.includes("data-doc"), here);
  assert.ok(inline("see [Data](05-data-model.md)").includes('data-doc="05-data-model.md"'));
});

test("test_reader_external_links", () => {
  for (const url of ["https://example.com/a?b=1&c=2", "http://example.com/"]) {
    const out = html(`[site](${url})`);
    assert.ok(out.includes('target="_blank"') && out.includes('rel="noopener noreferrer"'), out);
    assert.ok(out.includes(`href="${url.replace("&", "&amp;")}"`), out);
  }
  // a bare address stays text: nothing becomes a link by itself
  assert.ok(!html("https://example.com").includes("<a"));
});

test("test_reader_mermaid_fence", () => {
  const source = 'flowchart LR\n  A["<img src=x onerror=alert(1)>"] --> B\n';
  const out = html(`\`\`\`mermaid\n${source}\`\`\``);
  assert.equal(count(out, '<div class="diagram" data-src="'), 1);
  assert.ok(!out.includes("<pre") && !out.includes("<img"), out);
  assert.ok(out.includes("A[&quot;&lt;img src=x onerror=alert(1)&gt;&quot;] --&gt; B"), out);
  // any other fence is code
  const code = html("```sh\nnpm install && <x>\n```");
  assert.ok(code.includes("<pre>") && code.includes("&amp;&amp; &lt;x&gt;") && !code.includes("diagram"), code);
});

test("test_reader_tables", () => {
  const out = html("| Feature | ID |\n|---|---|\n| **List** | F1 |\n");
  assert.equal(count(out, "<table>"), 1);
  assert.ok(out.includes("<th>Feature</th>") && out.includes("<td><strong>List</strong></td>"), out);
  assert.match(out, /<div class="table-wrap"><table>[\s\S]*<\/table>\s*<\/div>/);
});

test("headings can be reached by an anchor, without an id that could shadow the page's own", () => {
  assert.equal(headingSlug("Étape 1, l'écran « Liste »"), "étape-1-lécran--liste-");
  const out = html("## Main *features*\n");
  assert.ok(out.includes('<h2 data-slug="main-features">'), out);
  assert.ok(!/ id=/.test(out), out);
});

test("inline text of the index is rendered, never shown with its marks", () => {
  assert.equal(inline("a **bold** `x_y` and *it*"), "a <strong>bold</strong> <code>x_y</code> and <em>it</em>");
  assert.equal(inline(undefined), "");
  assert.equal(toPlainText("**Shared** [list](01-prd.md) `x` & ![pic](https://x/y.png)", markdownit), "Shared list x & pic");
});
