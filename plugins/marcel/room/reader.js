// Specification documents, from Markdown to safe HTML, and their diagrams.
// The text of a document is not trusted: no HTML of its own, no image, and only two kinds of links,
// to the other documents of the book and to http(s) pages. toHtml is pure: it runs in Node too.
import { t } from "./i18n.js";

const INTERNAL = /^(?:\.\/)?(00-overview|01-prd|02-trd|03-user-flows|04-design-brief|05-data-model|06-implementation-plan)\.md(?:#(.*))?$/;
const MERMAID_URL = "/room/mermaid.min.js";
const MIN_SCALE = 0.7; // a wide diagram scrolls rather than shrink below this

// ---------- Markdown ----------

/** The anchor of a heading, as Markdown links write it. */
export const headingSlug = (title) => title.trim().toLowerCase().replace(/[^\p{L}\p{N}\s_-]/gu, "").replace(/\s/g, "-");

const decoded = (anchor) => {
  try {
    return decodeURIComponent(anchor);
  } catch {
    return anchor;
  }
};

/** The attributes of an allowed link, or null for one that must stay plain text. */
function linkAttrs(href) {
  if (/^https?:\/\//i.test(href)) return { href, target: "_blank", rel: "noopener noreferrer" };
  // inside the book: the click is handled by book.js, "#" only makes the link reachable by keyboard
  if (href.startsWith("#")) return { href: "#", "data-anchor": decoded(href.slice(1)) };
  const [, name, anchor] = INTERNAL.exec(href) ?? [];
  if (!name) return null;
  return { href: "#", "data-doc": `${name}.md`, ...(anchor ? { "data-anchor": decoded(anchor) } : {}) };
}

const configured = new WeakMap(); // markdown-it factory -> instance with our rules

function renderer(markdownit) {
  if (configured.has(markdownit)) return configured.get(markdownit);
  const md = markdownit({ html: false, linkify: false });
  const { rules } = md.renderer;
  const { escapeHtml } = md.utils;

  rules.image = (tokens, i, options, env, self) =>
    escapeHtml(self.renderInlineAsText(tokens[i].children ?? [], options, env));

  rules.link_open = (tokens, i, options, env, self) => {
    const token = tokens[i];
    const attrs = linkAttrs(token.attrGet("href") ?? "");
    // links do not nest: the next closing token is this link's
    const close = tokens.slice(i).find((other) => other.type === "link_close");
    if (close) close.meta = { refused: !attrs };
    if (!attrs) return "";
    for (const [name, value] of Object.entries(attrs)) token.attrSet(name, value);
    return self.renderToken(tokens, i, options);
  };
  rules.link_close = (tokens, i) => (tokens[i].meta?.refused ? "" : "</a>");

  const code = rules.fence;
  rules.fence = (tokens, i, options, env, self) => {
    const token = tokens[i];
    if (token.info.trim().split(/\s+/)[0].toLowerCase() !== "mermaid") return code(tokens, i, options, env, self);
    return `<div class="diagram" data-src="${escapeHtml(token.content)}"></div>\n`;
  };

  // data-slug, not id: a heading must never be found in place of an element of the page
  rules.heading_open = (tokens, i, options, env, self) => {
    const title = self.renderInlineAsText(tokens[i + 1]?.children ?? [], options, env);
    tokens[i].attrSet("data-slug", headingSlug(title));
    return self.renderToken(tokens, i, options);
  };
  rules.table_open = () => '<div class="table-wrap"><table>';
  rules.table_close = () => "</table></div>\n";

  configured.set(markdownit, md);
  return md;
}

const string = (value) => (typeof value === "string" ? value : "");

/** A whole document. `md_it` is the markdown-it factory (`window.markdownit`). */
export const toHtml = (md, md_it) => renderer(md_it).render(string(md));

/** One line of Markdown (a story, a purpose), under the same rules. */
export const toInlineHtml = (md, md_it) => renderer(md_it).renderInline(string(md));

/** One line of Markdown without its marks, for places that take text only. */
export function toPlainText(md, md_it) {
  const instance = renderer(md_it);
  const [line] = instance.parseInline(string(md), {});
  return instance.renderer.renderInlineAsText(line?.children ?? [], instance.options, {});
}

// ---------- diagrams ----------

const DRAW_MS = 10_000;

let library = null; // the promise of window.mermaid
let queue = Promise.resolve(); // mermaid has one global configuration: one drawing at a time
let drawings = 0;
const stuck = new Set(); // sources whose drawing never ended: not tried again

function loadMermaid() {
  library ??= new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = MERMAID_URL;
    script.onload = () => (window.mermaid ? resolve(window.mermaid) : reject(new Error("mermaid is missing")));
    script.onerror = () => reject(new Error("mermaid did not load"));
    document.head.append(script);
  }).catch((error) => {
    library = null; // the next diagram tries again
    throw error;
  });
  return library;
}

/** The answer of mermaid.render, or an error after DRAW_MS: a later answer goes nowhere. */
async function renderInTime(mermaid, source, host) {
  let timer;
  const tooLate = new Promise((_, reject) => {
    timer = setTimeout(() => {
      stuck.add(source);
      // mermaid draws one diagram at a time: this copy would never get to the next one
      library = null;
      delete window.mermaid;
      reject(new Error("the drawing did not end"));
    }, DRAW_MS);
  });
  try {
    return await Promise.race([mermaid.render(`marcel-diagram-${++drawings}`, source, host), tooLate]);
  } finally {
    clearTimeout(timer);
  }
}

/** Mermaid's SVG without anything that leaves the page: links, remote pictures. */
function safeSvg(svg) {
  const template = document.createElement("template"); // inert: nothing in it is loaded
  template.innerHTML = svg;
  const { content } = template;
  // in a label, an id could be found in place of an element of the page
  for (const node of content.querySelectorAll("foreignObject [id]")) node.removeAttribute("id");
  for (const node of content.querySelectorAll("img, image, feImage")) {
    const sources = [...node.attributes].filter(({ name }) => /(^|:)(href|src|srcset)$/i.test(name));
    if (sources.some(({ value }) => !/^data:image\//i.test(value.trim()))) node.remove();
  }
  for (const node of content.querySelectorAll("*")) {
    // the <a> itself stays: mermaid places the linked shape with it. room.css draws it as plain text
    const link = node.localName.toLowerCase() === "a";
    for (const { name, value } of [...node.attributes]) {
      if (!/(^|:)href$/i.test(name) || /image$/i.test(node.localName)) continue;
      // a reference inside the drawing (#marker) is not a link
      if (link || !value.trim().startsWith("#")) node.removeAttribute(name);
    }
  }
  return content;
}

function showSource(diagram) {
  const said = document.createElement("p");
  said.className = "diagram-error";
  said.dataset.i18n = "book.diagram.error"; // room.js follows a change of language
  said.textContent = t(document.documentElement.lang, "book.diagram.error");
  const pre = document.createElement("pre");
  const code = document.createElement("code");
  code.textContent = diagram.dataset.src;
  pre.append(code);
  diagram.replaceChildren(said, pre);
}

async function draw(diagram, theme) {
  const source = diagram.dataset.src;
  if (stuck.has(source)) return showSource(diagram);
  const host = document.createElement("div"); // mermaid measures its text in the page
  host.className = "diagram-host";
  host.setAttribute("aria-hidden", "true");
  document.body.append(host);
  try {
    const mermaid = await loadMermaid();
    mermaid.initialize({
      startOnLoad: false, securityLevel: "strict", theme, suppressErrorRendering: true,
      fontFamily: getComputedStyle(document.body).fontFamily,
    });
    const { svg } = await renderInTime(mermaid, source, host);
    const drawing = safeSvg(svg);
    const root = drawing.querySelector("svg");
    const width = Number.parseFloat(root?.style.maxWidth);
    if (width > 0) root.style.minWidth = `${Math.round(width * MIN_SCALE)}px`;
    diagram.replaceChildren(drawing);
    diagram.dataset.theme = theme;
  } catch {
    delete diagram.dataset.theme;
    showSource(diagram);
  } finally {
    host.remove();
  }
}

/**
 * Draws every diagram of `container` that is not already drawn in `theme` ("dark" or "neutral").
 * One that cannot be drawn shows its source, and the others go on. `container` may be detached:
 * a drawing only ever goes into the element that holds its source.
 */
export function renderDiagrams(container, theme) {
  const diagrams = [...container.querySelectorAll(".diagram")];
  if (!diagrams.length) return Promise.resolve();
  queue = queue.then(async () => {
    for (const diagram of diagrams) {
      if (diagram.dataset.theme !== theme) await draw(diagram, theme);
    }
  });
  return queue;
}
