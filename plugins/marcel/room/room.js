// The control room page: snapshot, then live stream, rendered region by region.
// Truth rule on screen: facts (agents, documents, proofs) are factual marks; narrations
// (round summaries, coach line, decision) are drawn in Marcel's voice and never as a proof.
// Journal data only ever reaches the DOM through textContent.
import { mountBook, updateBook } from "./book.js";
import { isSelfTest, mergeSnapshot, reduce, UNLOCKED_MAX } from "./model.js";
import { STRINGS, resolveLang, t } from "./i18n.js";
import { oneLine, shortCommand } from "./format.js";

const RETRY_MS = 2000;
const REFETCH_MS = 150;
const ROUNDS = [1, 2, 3, 4];
const AVATAR_COLORS = ["#8944ab", "#b25000", "#0e7490", "#5856d6", "#a2337a", "#4a6a8a"];

const events = new Map(); // seq -> journal entry, snapshot and stream merged
let snapshotState = null;
let lastSeq = 0;
let view = null;
let lang = "en";
let selected = null; // chapter picked on the rail; null follows the live chapter
let source = null;
let refetchTimer = null;
let restarts = 0; // times the journal was started over under this page
let dropped = false; // the stream was lost: state may have changed meanwhile
const rendered = new Map(); // region -> key of its last render
const seenItems = new Map(); // region -> item keys already shown (new ones fade in)

const $ = (id) => document.getElementById(id);
// writes only a changed text: live regions would announce every rewrite
const setText = (node, text) => {
  if (node.textContent !== text) node.textContent = text;
};
const tr = (key, vars) => t(lang, key, vars);

// ---------- DOM helpers ----------

function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (name === "class") node.className = value;
    else if (name === "text") node.textContent = value;
    else node.setAttribute(name, value === true ? "" : String(value));
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/** Re-render a region only when its slice of the view changed. */
function region(name, key, build) {
  const serial = JSON.stringify(key);
  if (rendered.get(name) === serial) return;
  const first = !rendered.has(name);
  rendered.set(name, serial);
  const before = seenItems.get(name) ?? new Set();
  const now = new Set();
  // mark(node, itemKey): fades in an item that was not on screen before
  const mark = (node, itemKey) => {
    now.add(itemKey);
    if (!first && !before.has(itemKey)) node.classList.add("fresh");
    return node;
  };
  build(mark);
  seenItems.set(name, now);
}

/** Keep focus on the same control when a region is rebuilt. */
function keepFocus(container, rebuild) {
  const active = document.activeElement;
  const focusKey = container.contains(active) ? active?.dataset?.focusKey : null;
  rebuild();
  // compared, not selected: a key may hold a feature name, quotes included
  if (focusKey) [...container.querySelectorAll("[data-focus-key]")].find((node) => node.dataset.focusKey === focusKey)?.focus({ preventScroll: true });
}

const avatarColor = (role) => {
  let hash = 0;
  for (const char of role) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return AVATAR_COLORS[hash % AVATAR_COLORS.length];
};

function roleName(role) {
  const bare = String(role).split(":").pop();
  const key = `role.${bare}`;
  return Object.hasOwn(STRINGS.en, key) ? { name: tr(key), known: true, bare } : { name: tr("role.unknown"), known: false, bare };
}

/** A translated sentence whose {placeholders} are DOM nodes. */
function trNodes(key, nodes) {
  const marker = "\u0000";
  const names = Object.keys(nodes);
  const text = tr(key, Object.fromEntries(names.map((name) => [name, `${marker}${name}${marker}`])));
  return text.split(marker).map((part, i) => (i % 2 ? nodes[part] ?? part : part)).filter((part) => part !== "");
}

function clock(seq) {
  const ts = events.get(seq)?.ts;
  const date = ts ? new Date(ts) : null;
  if (!date || Number.isNaN(date.getTime())) return null;
  return { text: date.toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit" }), iso: ts };
}

// ---------- regions ----------

function renderStatic() {
  document.documentElement.lang = lang;
  document.title = `Marcel · ${tr("app.title")}`;
  for (const node of document.querySelectorAll("[data-i18n]")) setText(node, tr(node.dataset.i18n));
}

function renderRail() {
  const shown = selected ?? view.chapter;
  // a run stopped after the specs pauses its current chapter, as the stage banner says
  const rail = view.rail.map((r) => (view.stopped && r.state === "current" ? { ...r, state: "paused" } : r));
  region("rail", [lang, rail, shown], (mark) => {
    const list = $("rail");
    keepFocus(list, () => {
      list.replaceChildren(...rail.map(({ n, state }) => {
        const locked = n > UNLOCKED_MAX;
        const stateText = locked ? tr("locked") : tr(`chapter.state.${state}`);
        const body = [
          h("span", { class: "ch-n" }, tr("chapter.n", { n }),
            h("span", { class: `ch-state ch-state-${locked ? "locked" : state}` }, stateText)),
          h("span", { class: "ch-title" }, tr(`ch${n}.title`)),
          h("span", { class: "ch-desc" }, tr(`ch${n}.desc`)),
          h("span", { class: "ch-learn" }, tr("chapter.learn", { notion: tr(`ch${n}.notion`) })),
        ];
        const classes = `ch ch-${locked ? "locked" : state}${!locked && n === shown ? " ch-shown" : ""}`;
        const card = locked
          ? h("div", { class: classes, "aria-disabled": "true" }, body)
          : h("button", {
            class: classes, type: "button", "data-focus-key": `ch${n}`,
            "aria-current": state === "current" || state === "paused" ? "step" : null,
            "aria-pressed": n === shown ? "true" : "false",
          }, body);
        if (!locked) card.addEventListener("click", () => {
          selected = n === view.chapter ? null : n;
          render();
        });
        return mark(h("li", {}, card), `${n}:${state}`);
      }));
    });
  });
}

function renderTeam() {
  const team = view.team; // a stopped run already has nobody at work (model.js)
  region("team", [lang, team], (mark) => {
    $("members").replaceChildren(...team.map((member) => {
      const marcel = member.id === "marcel";
      const role = marcel ? { name: tr("role.marcel"), known: true } : roleName(member.role);
      const status = marcel
        ? tr(member.active ? "role.marcel.does" : "agent.waiting")
        : tr(member.active ? "agent.working" : "agent.finished");
      const avatar = h("span", {
        class: `avatar${marcel ? " avatar-marcel" : ""}`, "aria-hidden": "true",
        style: marcel ? null : `background:${avatarColor(role.bare ?? member.role)}`,
      }, role.name.charAt(0).toUpperCase());
      const who = h("div", { class: "who" },
        h("span", { class: "who-name" }, role.name),
        !role.known ? h("span", { class: "who-type fact-inline" }, role.bare) : null,
        h("span", { class: "who-status" }, status));
      const dot = h("span", { class: member.active ? "pulse" : "idle", "aria-hidden": "true" });
      const doing = member.doing
        ? h("p", { class: "doing" }, h("span", { class: "doing-label" }, tr("agent.last")),
          h("code", { class: "fact", title: member.doing }, oneLine(shortCommand(member.doing), 64)))
        : null;
      return mark(h("li", { class: `member${member.active ? " is-active" : ""}` },
        h("div", { class: "member-row" }, avatar, who, dot), doing), `${member.id}:${member.active}`);
    }));
  });
}

function legend() {
  return h("p", { class: "legend" },
    h("span", { class: "legend-fact" }, h("span", { class: "fact-dot", "aria-hidden": "true" }), tr("legend.fact")),
    h("span", { class: "legend-said" }, tr("legend.narration")));
}

function stageHeader(n) {
  return h("header", { class: "stage-head" },
    h("p", { class: "eyebrow" }, `${tr("chapter.n", { n })} · ${tr("chapter.learn", { notion: tr(`ch${n}.notion`) })}`),
    h("h2", { id: "stage-title" }, tr(`ch${n}.title`)),
    h("p", { class: "explain" }, tr(`ch${n}.explain`)),
    legend());
}

const kindOf = (p) => (p.kind === "check" && isSelfTest(p.label) ? "self-test" : p.kind);

/** The latest proof of a kind. "check" is the checker run on the documents: its self-test proves the checker. */
const latest = (kind) => view.proofs.find((p) => kindOf(p) === kind) ?? null;

/** What the last check says about the documents as they are now. */
function checkWording(check) {
  if (!check) return "stopped.unverified";
  // a check run before the last write did not see the current text
  if (view.specsWrittenSeq !== null && check.seq < view.specsWrittenSeq) return "stopped.stale";
  return check.ok ? "stopped.verified" : "stopped.failed";
}

function stoppedPanel(specsDir, documents) {
  const written = documents.filter((d) => d.state === "written" || d.state === "existing").length;
  const check = latest("check");
  const early = view.stoppedEarly;
  // with nothing written, there is nothing a check could say
  const wording = early && !written ? null : tr(checkWording(check));
  return h("div", { class: "stopped", role: "note" },
    h("span", { class: "stopped-icon", "aria-hidden": "true" }, h("i"), h("i")),
    h("div", {},
      h("h3", {}, tr(early ? "stopped.early" : "stopped")),
      h("p", {}, tr("stopped.produced", { n: written }), ...(wording ? [" ", wording] : [])),
      // the folder is drawn as a fact: it is where the files were really written
      written ? h("p", {}, ...trNodes("stopped.where", { dir: h("code", { class: "fact" }, `${specsDir}/`) })) : null,
      early ? null : h("p", { class: "stopped-next" }, tr("stopped.next"))));
}

function interview(mark) {
  const told = new Map(view.rounds.map((r) => [r.n, r]));
  const current = view.chapter === 1 && !view.stopped ? ROUNDS.find((n) => !told.has(n)) : null;
  return h("div", { class: "block" },
    h("div", { class: "block-head" }, h("h3", {}, tr("interview.title")), h("p", {}, tr("interview.lede"))),
    h("ol", { class: "rounds" }, ROUNDS.map((n) => {
      const round = told.get(n);
      const state = round ? "done" : n === current ? "current" : "pending";
      const title = round?.title || tr(`round${n}.title`);
      return mark(h("li", { class: `round round-${state}` },
        h("p", { class: "round-n" }, tr("round.n", { n }),
          h("span", { class: `pill pill-${state}` }, tr(`round.${state}`))),
        h("h4", {}, title),
        round && round.summary.length
          ? h("ul", { class: "said said-list" }, round.summary.map((line) => h("li", {}, line)))
          : null), `${n}:${state}:${round ? JSON.stringify(round) : ""}`);
    })));
}

const VERDICTS = { test: "test", review: "review", check: "check", "self-test": "selftest" };

function proofCard(p, { compact = false } = {}) {
  const verdict = tr(`proof.${VERDICTS[kindOf(p)]}.${p.ok ? "ok" : "ko"}`);
  let detail = null;
  if (p.kind === "review") {
    detail = tr("proof.review.counts", { blocking: p.blocking, minor: p.minor });
  } else if (p.kind === "test" && p.counts) {
    detail = tr("proof.tests", { passed: p.counts.passed, total: p.counts.passed + p.counts.failed });
  } else if (!p.ok && p.kind === "check") {
    const failed = p.counts?.failed;
    detail = Number.isInteger(failed) && failed > 0
      ? (failed === 1 ? tr("proof.problems.one") : tr("proof.problems.many", { n: failed }))
      : tr("proof.problems.some");
  }
  const time = clock(p.seq);
  return h("article", { class: `proof ${p.ok ? "proof-ok" : "proof-ko"}${compact ? " proof-compact" : ""}` },
    h("span", { class: "mark", "aria-hidden": "true" }, p.ok ? "✓" : "✕"),
    h("div", { class: "proof-body" },
      h("p", { class: "verdict" }, verdict),
      detail ? h("p", { class: "proof-detail" }, detail) : null,
      h("p", { class: "proof-meta" },
        h("code", { class: "fact", title: p.label }, oneLine(shortCommand(p.label), compact ? 80 : 46)),
        time ? h("time", { datetime: time.iso }, time.text) : null)));
}

/** The list of documents to come, before there is one to read. */
function pendingBook(mark) {
  const written = view.docs.filter((d) => d.state === "written").length;
  const check = latest("check");
  return h("div", { class: "book" },
    h("div", { class: "block" },
      h("div", { class: "block-head row" }, h("h3", {}, tr("book.title")),
        h("span", { class: "count" }, tr("book.count", { n: written }))),
      h("ol", { class: "docs" }, view.docs.map((doc) => mark(
        h("li", { class: `doc doc-${doc.state}` },
          h("span", { class: "doc-num", "aria-hidden": "true" }, doc.file.slice(0, 2)),
          h("span", { class: "doc-name" },
            h("span", { class: "doc-title" }, tr(`doc.${doc.file.slice(0, 2)}`)),
            h("code", { class: "doc-file" }, doc.file)),
          h("span", { class: `doc-state state-${doc.state}` },
            h("span", { class: "state-mark", "aria-hidden": "true" }), tr(`doc.state.${doc.state}`))),
        `${doc.file}:${doc.state}`)))),
    h("div", { class: "block check" },
      h("div", { class: "block-head" }, h("h3", {}, tr("check.title"))),
      check ? mark(proofCard(check, { compact: true }), `check:${check.seq}`) : h("p", { class: "quiet" }, tr("check.none"))));
}

function upcoming() {
  return h("div", { class: "block quiet-block" }, h("p", { class: "quiet" }, tr("locked")));
}

function renderStage() {
  const n = selected ?? view.chapter;
  const live = n === view.chapter;
  const specsDir = snapshotState?.specs_dir || "docs/specs";
  const check = latest("check");
  // the book has its own place beside #stage-body: it is never rebuilt with the rest
  const { rows, open } = updateBook({
    view, check, review: latest("review"),
    checkNote: check && checkWording(check) === "stopped.stale" ? "stopped.stale" : null,
    run: [snapshotState?.started_at, specsDir, restarts].join(" "),
    wanted: n === 2,
  });
  $("shell").classList.toggle("is-reading", open);
  const slice = [lang, n, view.stopped, view.stoppedEarly, view.rounds, view.docs, rows, check, live, specsDir, open];
  region("stage", slice, (mark) => {
    const parts = [stageHeader(n)];
    if (view.stopped && live) parts.push(stoppedPanel(specsDir, rows));
    if (n === 1) parts.push(interview(mark));
    else if (n > UNLOCKED_MAX) parts.push(upcoming());
    else if (!open) parts.push(pendingBook(mark));
    $("stage-body").replaceChildren(...parts);
  });
}

function renderProofs() {
  region("proofs", [lang, view.proofs, view.proofs.map((p) => events.get(p.seq)?.ts)], (mark) => {
    const list = $("proof-list");
    if (!view.proofs.length) {
      list.replaceChildren(h("p", { class: "quiet" }, tr("proofs.empty")));
      return;
    }
    // proofs are newest first: a failure is fixed when a later proof of the same kind passed
    const fixed = view.proofs.some((p, i) => !p.ok && view.proofs.slice(0, i).some((q) => q.ok && kindOf(q) === kindOf(p)));
    const cards = view.proofs.map((p) => mark(proofCard(p), `proof:${p.seq}`));
    if (fixed) cards.push(h("p", { class: "quiet foot" }, tr("proofs.fixed")));
    list.replaceChildren(...cards);
  });
}

function renderCoach() {
  const coach = view.coach ?? tr("coach.empty");
  const text = $("coach-text");
  if (text.textContent !== coach) {
    text.textContent = coach;
    text.classList.toggle("coach-empty", !view.coach);
    text.classList.remove("fresh");
    void text.offsetWidth; // restart the fade
    text.classList.add("fresh");
  }
  // a stopped run asks nothing any more, even if its last question was never cleared
  const question = view.stopped ? "" : view.decision ?? "";
  $("decision").hidden = !question;
  setText($("decision-label"), tr("decision.label"));
  setText($("decision-text"), question);
}

function render() {
  view = reduce(snapshotState, [...events.values()].sort((a, b) => a.seq - b.seq));
  const nextLang = resolveLang(view.lang);
  if (nextLang !== lang) {
    lang = nextLang;
    rendered.clear(); // every region speaks the new language
  }
  if (selected !== null && selected > UNLOCKED_MAX) selected = null;
  renderStatic();
  renderRail();
  renderTeam();
  renderStage();
  renderProofs();
  renderCoach();
  setConn(connState);
}

// ---------- data ----------

let connState = "connecting";
function setConn(state) {
  connState = state;
  const conn = $("conn");
  if (conn.dataset.state !== state) conn.dataset.state = state;
  setText($("conn-text"), tr(`conn.${state}`));
}

function add(entry) {
  if (!entry || typeof entry !== "object" || !Number.isInteger(entry.seq)) return false;
  events.set(entry.seq, entry);
  lastSeq = Math.max(lastSeq, entry.seq);
  return true;
}

async function fetchSnapshot() {
  const atRequest = lastSeq; // what we held when the request left
  const response = await fetch("/api/snapshot", { cache: "no-store", credentials: "same-origin" });
  if (!response.ok) throw new Error(`snapshot ${response.status}`);
  const snapshot = await response.json();
  snapshotState = snapshot.state ?? null;
  // the snapshot replaces what we held; a journal started over (seq back to 1) is not hidden
  const merged = mergeSnapshot([...events.values()], snapshot.events, atRequest);
  events.clear();
  for (const entry of merged.events) events.set(entry.seq, entry);
  lastSeq = merged.lastSeq;
  if (merged.restarted) restarts += 1;
  return merged.restarted;
}

// the stream carries journal entries only: a chapter change or a stop also changes state.json
function scheduleRefetch(delay = REFETCH_MS) {
  clearTimeout(refetchTimer);
  refetchTimer = setTimeout(async () => {
    try {
      const restarted = await fetchSnapshot();
      render();
      // the open stream would only send seqs above the old ones: follow the new journal instead
      if (restarted) openStream();
    } catch {
      scheduleRefetch(RETRY_MS); // the connection pill is the stream's to tell
    }
  }, delay);
}

function openStream() {
  source?.close();
  source = new EventSource(`/api/stream?since=${lastSeq}`);
  source.onopen = () => {
    setConn("live");
    if (dropped) scheduleRefetch(); // what changed while away
    dropped = false;
  };
  source.onmessage = (message) => {
    let entry;
    try {
      entry = JSON.parse(message.data);
    } catch {
      return;
    }
    const wasStopped = view?.stopped;
    if (!add(entry)) return;
    render();
    // a resumed run sets its status back without a journal entry of its own
    if (entry.kind === "narration" && (entry.type === "chapter" || entry.type === "stop" || wasStopped)) {
      scheduleRefetch();
    }
  };
  source.onerror = () => {
    dropped = true;
    setConn("reconnecting");
    // the browser retries by itself, unless the stream was refused
    if (source.readyState === EventSource.CLOSED) setTimeout(openStream, RETRY_MS);
  };
}

// The coach bar stays at the bottom of the window: the page keeps that much room free under its content.
function keepClearOfBar() {
  const bar = $("coach");
  const measure = () => document.documentElement.style.setProperty("--bar-height", `${Math.ceil(bar.getBoundingClientRect().height)}px`);
  new ResizeObserver(measure).observe(bar);
  measure();
}

async function boot() {
  renderStatic();
  setConn("connecting");
  try {
    await fetchSnapshot();
  } catch {
    setConn("reconnecting");
    setTimeout(boot, RETRY_MS);
    return;
  }
  render();
  forgetKey();
  openStream();
}

// The key in the address bar would end up in the history and in shared screenshots. The snapshot
// request above carried no key: its success proves the cookie works, so a reload still does.
function forgetKey() {
  const url = new URL(location.href);
  if (!url.searchParams.has("key")) return;
  url.searchParams.delete("key");
  history.replaceState(history.state, "", url.pathname + url.search + url.hash);
}

mountBook($("book"), { h, tr, region, keepFocus, proofCard, onChange: () => view && render() });
keepClearOfBar();
boot();
