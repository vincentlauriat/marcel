// Chapter 2: the documents as a book. Contents on the left, a reader, and the thread of one feature.
// The book owns its DOM: room.js calls updateBook() on every change, and only what changed is redrawn,
// so that reading position, focus and the open thread survive live updates.
// Two sources, both facts: the journal (what was written, and when) and /api/book (what is on disk).
import { docStatus } from "./model.js";
import { renderDiagrams, toHtml, toInlineHtml, toPlainText } from "./reader.js";

const SETTLE_MS = 300; // Marcel often writes a document in several steps
const RETRY_MS = 2000;
const OVERVIEW = "00-overview.md";
const READING_KEYS = new Set(["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " "]);

const wide = matchMedia("(min-width: 1200px)"); // same limit as room.css
const dark = matchMedia("(prefers-color-scheme: dark)");
const theme = () => (dark.matches ? "dark" : "neutral");
const number = (file) => file.slice(0, 2);

let ui = null; // helpers of room.js: h, tr, region, keepFocus, proofCard, onChange
let now = null; // what room.js last said: view, run, wanted, check, review, checkNote
let el = null; // the parts of the book
let rows = []; // docStatus of the seven documents

let index = null; // last good answer of /api/book
let indexFailed = false;
let indexKey = null; // the writes it was asked for
let indexTimer = null;
let indexTicket = 0;

let picked = null; // document chosen by the reader; null follows Marcel
let anchor = null; // heading to reach once the document is there
let shown = nothingShown();
let ticket = 0; // the latest document request: an older answer is dropped
let thread = null; // key of the feature whose thread is open

function nothingShown(file = null) {
  // status: waiting (announced, not on disk yet), loading, ready, error
  return { file, version: null, status: "loading", text: null, stale: false, article: null, timer: null };
}

// ---------- entry points ----------

/** Builds the book inside `container`, hidden until there is a document to read. */
export function mountBook(container, helpers) {
  ui = helpers;
  const { h } = ui;
  el = {
    root: container,
    count: h("span", { class: "count" }),
    docs: h("ol", { class: "toc-docs" }),
    cards: h("div", { class: "toc-cards" }),
    pick: h("h3", { class: "label", id: "features-label" }),
    features: h("div", { class: "features" }),
    kicker: h("p", { class: "reader-title", id: "reader-title" }),
    stale: h("p", { class: "reader-stale", role: "status" }),
    follow: h("button", { class: "follow", type: "button" }),
    reader: h("div", { class: "reader", tabindex: "0", role: "region", "aria-labelledby": "reader-title" }),
    scrim: h("div", { class: "scrim", hidden: true }),
    thread: h("aside", { class: "thread", id: "thread", "aria-labelledby": "thread-title", hidden: true }),
  };
  container.replaceChildren(
    h("nav", { class: "toc", "aria-labelledby": "toc-label" },
      h("div", { class: "toc-head" }, h("h3", { class: "label", id: "toc-label", "data-i18n": "book.toc" }), el.count),
      el.docs, el.cards),
    h("div", { class: "reading" },
      h("section", { class: "picker", "aria-labelledby": "features-label" }, el.pick, el.features),
      h("div", { class: "sheet" },
        el.thread,
        h("div", { class: "page" },
          h("div", { class: "reader-head" }, el.kicker, el.stale, el.follow),
          el.reader),
        el.scrim)));

  container.addEventListener("click", onClick);
  el.follow.addEventListener("click", () => {
    picked = null;
    draw();
    el.reader.focus({ preventScroll: true }); // the button is gone
  });
  el.scrim.addEventListener("click", () => closeThread());
  // reading the page holds it: a new narration must not take it away
  el.reader.addEventListener("wheel", hold, { passive: true });
  el.reader.addEventListener("touchmove", hold, { passive: true });
  el.reader.addEventListener("pointerdown", hold);
  el.reader.addEventListener("keydown", (event) => {
    if (READING_KEYS.has(event.key)) hold();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && thread !== null && !el.root.hidden) closeThread();
  });
  wide.addEventListener("change", coverReader);
  dark.addEventListener("change", () => {
    if (shown.article) renderDiagrams(shown.article, theme());
  });
}

/** Takes the latest view. Returns the documents as the book knows them, and whether it is open. */
export function updateBook(next) {
  if (next.run !== now?.run) forget();
  now = next;
  followIndex();
  rows = docStatus(now.view.docs, index);
  const open = now.wanted && rows.some((row) => row.there);
  el.root.hidden = !open;
  if (open) draw();
  return { rows, open };
}

function forget() {
  clearTimeout(indexTimer);
  clearTimeout(shown.timer);
  index = indexKey = picked = anchor = thread = null;
  indexFailed = false;
  indexTicket += 1;
  ticket += 1;
  shown = nothingShown();
}

// ---------- /api/book ----------

function followIndex() {
  const key = JSON.stringify(now.view.docWrites);
  if (key === indexKey) return;
  const first = indexKey === null;
  indexKey = key;
  clearTimeout(indexTimer);
  indexTimer = setTimeout(fetchIndex, first ? 0 : SETTLE_MS);
}

async function fetchIndex() {
  const mine = ++indexTicket;
  let answer = null;
  try {
    const response = await fetch("/api/book", { cache: "no-store", credentials: "same-origin" });
    if (response.ok) answer = await response.json();
  } catch {
    // no answer: told below
  }
  if (mine !== indexTicket) return;
  // a readable folder always lists its seven documents: an empty list is a refusal, not an empty book
  const good = Array.isArray(answer?.docs) && answer.docs.length > 0;
  if (good) index = answer;
  indexFailed = !good;
  if (answer === null) indexTimer = setTimeout(fetchIndex, RETRY_MS);
  ui.onChange();
}

// ---------- drawing ----------

function draw() {
  rows = docStatus(now.view.docs, index);
  const target = rows.find((row) => row.there && row.file === picked) ?? followed();
  if (target) show(target);
  drawContents();
  drawCards();
  drawFeatures();
  drawThread();
  drawReader();
}

/** The document to show when the reader has not chosen: Marcel's latest, then the overview. */
function followed() {
  const { view } = now;
  const overview = rows.find((row) => row.file === OVERVIEW);
  if (view.docs.every((doc) => doc.state === "written")) return overview;
  const told = rows.find((row) => row.file === view.lastTold);
  // a stopped run will not write the document it had announced
  if (told && (told.there || !view.stopped)) return told;
  return overview.there ? overview : rows.find((row) => row.there);
}

const REVIEW_MARKS = { none: "off", reviewed: "on", revised: "half" };

function drawContents() {
  const { h, tr } = ui;
  const written = rows.filter((row) => row.state === "written" || row.state === "existing").length;
  el.count.textContent = tr("book.count", { n: written });
  ui.region("book-contents", [rows, shown.file], (mark) => ui.keepFocus(el.docs, () => {
    const status = (kind, text, extra = "") => h("span", { class: `st st-${kind} ${extra}` },
      h("span", { class: "st-mark", "aria-hidden": "true" }), text);
    const written = { written: "on", existing: "on", writing: "told", pending: "off" };
    el.docs.replaceChildren(...rows.map((row) => {
      const body = [
        h("span", { class: "doc-num" }, number(row.file)),
        h("span", { class: "toc-names" },
          h("span", { class: "doc-title" }, tr(`doc.${number(row.file)}`)),
          h("code", { class: "doc-file" }, row.file)),
        h("span", { class: "sts" },
          status(written[row.state], tr(`doc.state.${row.state}`)),
          status(REVIEW_MARKS[row.review], tr(`doc.review.${row.review}`)),
          status(row.checked ? "ok" : "off", tr(row.checked ? "doc.checked" : "doc.unchecked"))),
      ];
      const classes = `toc-doc${row.there ? "" : " is-absent"}`;
      const item = row.there
        ? h("button", {
          class: classes, type: "button", "data-doc": row.file, "data-focus-key": row.file,
          "aria-current": row.file === shown.file ? "true" : null,
        }, body)
        : h("div", { class: `${classes}${row.file === shown.file ? " is-shown" : ""}` }, body);
      return mark(h("li", {}, item), `${row.file}:${row.state}:${row.review}:${row.checked}`);
    }));
  }));
}

function drawCards() {
  const { h, tr } = ui;
  const { check, review, checkNote } = now;
  ui.region("book-cards", [check, review, checkNote], (mark) => {
    el.cards.replaceChildren(
      h("h3", { class: "label" }, tr("check.title")),
      check ? mark(ui.proofCard(check, { compact: true }), `check:${check.seq}`) : h("p", { class: "quiet" }, tr("check.none")),
      checkNote ? h("p", { class: "quiet" }, tr(checkNote)) : "",
      review ? mark(ui.proofCard(review, { compact: true }), `review:${review.seq}`) : "");
  });
}

// ---------- features and their thread ----------

const list = (value) => (Array.isArray(value) ? value : []);
const featureKey = ({ id, name }) => `${id ?? ""}:${name}`;
const features = () => list(index?.features);

/** Text of a document: through the Markdown renderer, never with its marks showing. */
function inline(tag, className, md) {
  const node = ui.h(tag, { class: className });
  if (window.markdownit) node.innerHTML = toInlineHtml(md, window.markdownit);
  else node.textContent = md ?? "";
  return node;
}
const plainText = (md) => (window.markdownit ? toPlainText(md, window.markdownit) : md);

function drawFeatures() {
  const { h, tr } = ui;
  el.pick.textContent = tr(features().length ? "book.thread.pick" : "book.thread");
  ui.region("book-features", [features().map(featureKey), index === null, indexFailed, thread], (mark) =>
    ui.keepFocus(el.features, () => {
      if (!features().length) {
        const said = index ? "book.thread.none" : indexFailed ? "book.thread.error" : "book.reader.loading";
        el.features.replaceChildren(h("p", { class: "quiet" }, tr(said)));
        return;
      }
      const left = el.features.firstElementChild?.scrollLeft ?? 0;
      const chips = h("ul", { class: "chips" }, features().map((feature) => {
        const key = featureKey(feature);
        const chip = h("button", {
          class: "chip", type: "button", "data-feature": key, "data-focus-key": key,
          "aria-expanded": key === thread ? "true" : "false", "aria-controls": "thread",
        }, feature.id ? h("span", { class: "chip-id" }, feature.id) : null, plainText(feature.name));
        return mark(h("li", {}, chip), key);
      }));
      el.features.replaceChildren(chips);
      chips.scrollLeft = left;
    }));
}

function drawThread() {
  const feature = features().find((one) => featureKey(one) === thread);
  if (!feature) thread = null; // the feature left the documents
  el.thread.hidden = !feature;
  coverReader();
  const there = rows.filter((row) => row.there).map((row) => row.file);
  ui.region("book-thread", [feature ?? null, there], () => {
    if (feature) ui.keepFocus(el.thread, () => el.thread.replaceChildren(...threadParts(feature, there)));
    else el.thread.replaceChildren();
  });
}

function threadParts(feature, there) {
  const { h, tr } = ui;
  const station = (title, file, items, note) => h("li", { class: `station${items.length ? "" : " is-empty"}` },
    h("div", { class: "station-head" },
      h("h4", {}, tr(title)),
      file && there.includes(file)
        ? h("button", { class: "station-doc", type: "button", "data-doc": file, "data-focus-key": `to-${file}` },
          tr(`doc.${number(file)}`), h("span", { "aria-hidden": "true" }, " ›"))
        : null),
    items.length ? h("ul", { class: "station-items" }, items.map((item) => h("li", {}, item))) : null,
    note ? h("p", { class: "quiet" }, tr(note)) : null);
  const linked = (title, file, items) => station(title, file, items, items.length ? null : "book.thread.nothing");
  const named = (name, text) => [inline("span", "item-name", name), text ? inline("span", "item-text", text) : null];

  // a line taken from a table is not a story
  const stories = list(feature.stories).filter((story) => !story.trim().startsWith("|"));
  const tasks = list(feature.tasks).map(({ id, text, done }) => [
    h("span", { class: "item-name" }, h("span", { class: "task-id" }, id), " ", inline("span", "", text)),
    done ? h("span", { class: "item-text" }, h("span", { class: "done-label" }, tr("book.thread.done")), " ", inline("span", "", done)) : null,
  ]);
  // code the plan says already exists: quoted from the document, it is not a proof
  const existing = list(feature.existing).map((path) => h("code", { class: "item-path" }, path));

  return [
    h("header", { class: "thread-head" },
      h("p", { class: "eyebrow" }, tr("book.thread")),
      h("button", {
        class: "thread-close", type: "button", "data-close": true, "data-focus-key": "close", "aria-label": tr("book.thread.close"),
      }, h("span", { "aria-hidden": "true" }, "✕")),
      h("h3", { id: "thread-title" }, feature.id ? h("span", { class: "chip-id" }, feature.id) : null, plainText(feature.name)),
      feature.benefit ? inline("p", "thread-benefit", feature.benefit) : null),
    h("ol", { class: "stations" },
      // without an id, stories cannot be traced to their feature: say nothing rather than "nothing"
      feature.id ? linked("book.thread.stories", "01-prd.md", stories.map((story) => inline("span", "item-text", story))) : null,
      linked("book.thread.screens", "03-user-flows.md", list(feature.screens).map(({ name, purpose }) => named(name, purpose))),
      linked("book.thread.entities", "05-data-model.md", list(feature.entities).map(({ name, description }) => named(name, description))),
      linked("book.thread.tasks", "06-implementation-plan.md", tasks),
      station("book.thread.code", null, existing, existing.length && !tasks.length ? null : "book.later"),
      station("book.thread.proof", null, [], "book.later")),
  ];
}

/** Side by side, the open thread lies over the page: nothing under it may take the focus. */
function coverReader() {
  const covered = thread !== null && wide.matches;
  el.scrim.hidden = !covered;
  el.reader.parentElement.inert = covered;
}

function openThread(key) {
  thread = key;
  draw();
  el.thread.scrollTop = 0;
  el.thread.querySelector("[data-close]")?.focus({ preventScroll: true });
  if (!wide.matches) el.root.querySelector(".picker").scrollIntoView({ block: "start" });
}

function closeThread({ restoreFocus = true } = {}) {
  const key = thread;
  thread = null;
  draw();
  if (!restoreFocus) return;
  // found again by its key: the list may have been redrawn meanwhile
  [...el.features.querySelectorAll("[data-feature]")].find((chip) => chip.dataset.feature === key)?.focus();
}

// ---------- reader ----------

function hold() {
  if (picked === null && shown.status === "ready" && !now.view.stopped) {
    picked = shown.file;
    draw();
  }
}

function onClick(event) {
  const target = event.target.closest("[data-doc], [data-anchor], [data-feature], [data-close]");
  if (!target || !el.root.contains(target)) return;
  event.preventDefault();
  const { doc, feature } = target.dataset;
  if ("close" in target.dataset) return closeThread();
  if (feature !== undefined) return feature === thread ? closeThread() : openThread(feature);
  const file = doc ?? shown.file;
  if (!rows.some((row) => row.there && row.file === file)) return; // a link to a document to come
  picked = file;
  anchor = target.dataset.anchor ?? null;
  if (thread !== null) closeThread({ restoreFocus: false });
  else draw();
  // side by side, choosing in the contents keeps the focus there: the page is in view anyway
  if (!wide.matches || !el.docs.contains(target)) el.reader.focus({ preventScroll: true });
  if (!wide.matches) el.root.querySelector(".sheet").scrollIntoView({ block: "start" });
  if (shown.status === "ready") reachAnchor();
}

/** Scroll to the heading a link asked for. */
function reachAnchor() {
  const heading = anchor && [...shown.article.querySelectorAll("[data-slug]")].find((node) => node.dataset.slug === anchor);
  anchor = null;
  heading?.scrollIntoView({ block: "start" });
}

function show(row) {
  const version = now.view.docWrites[row.file];
  const arrived = row.there && shown.status === "waiting";
  if (row.file !== shown.file || arrived) {
    clearTimeout(shown.timer);
    ticket += 1; // whatever is still on its way was for another document
    shown = { ...nothingShown(row.file), version, status: row.there ? "loading" : "waiting" };
    if (row.there) load();
  } else if (version !== shown.version) {
    shown.version = version;
    clearTimeout(shown.timer);
    shown.timer = setTimeout(load, SETTLE_MS);
  }
}

async function load() {
  const mine = ++ticket;
  let text = null;
  let missing = false;
  try {
    const response = await fetch(`/specs/${shown.file}`, { cache: "no-store", credentials: "same-origin" });
    if (response.ok) text = await response.text();
    else missing = response.status === 404;
  } catch {
    // no answer: told below
  }
  if (mine !== ticket) return;
  if (text === null) {
    // the last good text stays, and says that it is the last one
    if (shown.article) shown.stale = true;
    else shown.status = "error";
    if (!missing) shown.timer = setTimeout(load, RETRY_MS);
    drawReader();
    return;
  }
  shown.stale = false;
  if (!shown.article || text !== shown.text) {
    const article = ui.h("article", { class: "prose" });
    if (window.markdownit) article.innerHTML = toHtml(text, window.markdownit);
    else article.append(ui.h("pre", {}, text));
    if (shown.article) {
      // drawn aside first: an empty diagram would shorten the page and lose the reading position
      await renderDiagrams(article, theme());
      if (mine !== ticket) return;
    } else {
      article.classList.add("fresh");
    }
    shown = { ...shown, text, article, status: "ready" };
  }
  drawReader();
  renderDiagrams(shown.article, theme()); // does nothing for those already drawn
}

function drawReader() {
  const { h, tr } = ui;
  const { file, status, stale, article } = shown;
  if (!file) return;
  ui.region("book-reader-head", [file, picked, now.view.stopped, stale], () => {
    el.kicker.replaceChildren(h("span", { class: "doc-num" }, number(file)), h("span", {}, tr(`doc.${number(file)}`)),
      h("code", { class: "doc-file" }, file));
    el.stale.textContent = stale ? tr("book.stale") : "";
    el.follow.textContent = tr("book.follow");
    el.follow.hidden = picked === null || now.view.stopped;
  });

  if (status === "ready") {
    const first = !el.reader.contains(article);
    if (first) {
      const focused = el.reader.contains(document.activeElement);
      const sameDocument = el.reader.dataset.file === file;
      const [top, pageTop] = [el.reader.scrollTop, window.scrollY];
      el.reader.replaceChildren(article);
      el.reader.dataset.file = file;
      el.reader.scrollTop = sameDocument ? top : 0;
      if (sameDocument) window.scrollTo({ top: pageTop, behavior: "instant" });
      if (focused) el.reader.focus({ preventScroll: true }); // a focused link went with the old text
      if (!sameDocument) reachAnchor();
    }
    markLinks(article);
    return;
  }
  delete el.reader.dataset.file;
  const noteKey = `${document.documentElement.lang} ${file} ${status}`;
  if (el.reader.firstElementChild?.dataset.note === noteKey) return;
  const said = { waiting: "doc.state.writing", loading: "book.reader.loading", error: "book.reader.error" }[status];
  el.reader.replaceChildren(h("div", { class: `reader-note reader-${status}`, "data-note": noteKey },
    h("p", { class: "reader-note-title" }, tr(`doc.${number(file)}`)), h("p", {}, tr(said))));
}

/** A link to a document that is not written yet says so. */
function markLinks(article) {
  for (const link of article.querySelectorAll("a[data-doc]")) {
    const there = rows.some((row) => row.there && row.file === link.dataset.doc);
    if (there) {
      link.removeAttribute("aria-disabled");
      link.removeAttribute("title");
    } else {
      link.setAttribute("aria-disabled", "true");
      link.title = ui.tr("doc.state.pending");
    }
  }
}
