// Run with `node --test`. Needs Node >= 22.7: model.js is loaded as ESM without a package.json.
import { test } from "node:test";
import assert from "node:assert/strict";
import { CHAPTERS, UNLOCKED_MAX, docStatus, documentMarks, isSelfTest, mergeSnapshot, proofStanding, reduce, threadRows } from "../room/model.js";
import { STRINGS, t } from "../room/i18n.js";
import { oneLine, shortCommand } from "../room/format.js";
import { readFileSync } from "node:fs";

const state = (extra = {}) => ({
  status: "active", chapter: 1, lang: "fr", mode: "guided", specs_dir: "docs/specs",
  test_command: null, started_at: "2026-12-22T10:00:00Z", server: null, ...extra,
});
let seq = 0;
const entry = (kind, type, data) => ({ seq: ++seq, ts: "2026-12-22T10:00:00.000Z", kind, type, chapter: 1, data });
const fact = (type, data) => entry("fact", type, data);
const narration = (type, data) => entry("narration", type, data);
const write = (path, agent_id = null) => fact("file_write", { path, tool: "Write", agent_id });
const command = (tag, extra = {}) =>
  fact("command", { command: `run ${tag}`, exit_code: 0, ok: true, tag, agent_id: null, counts: null, ...extra });
const doc = (view, file) => view.docs.find((d) => d.file === file);

test("rail at chapter 2", () => {
  const view = reduce(state({ chapter: 2 }), []);
  assert.deepEqual(CHAPTERS, [1, 2, 3, 4, 5, 6]);
  assert.equal(UNLOCKED_MAX, 2);
  assert.deepEqual(view.rail.map((r) => r.n), CHAPTERS);
  assert.deepEqual(view.rail.map((r) => r.state), ["past", "current", "locked", "locked", "locked", "locked"]);
});

test("latest chapter narration overrides the snapshot chapter", () => {
  assert.deepEqual(reduce(state(), []).rail.slice(0, 2).map((r) => r.state), ["current", "next"]);
  const view = reduce(state(), [narration("chapter", { n: 2 }), fact("chapter", { n: 5 })]);
  assert.equal(view.chapter, 2);
  assert.equal(view.rail[1].state, "current");
});

test("agent lifecycle", () => {
  const view = reduce(state(), [
    fact("agent_start", { agent_id: "a1", agent_type: "writer" }),
    fact("agent_start", { agent_id: "a2", agent_type: "reviewer" }),
    command("other", { agent_id: "a2" }),
    write("notes.md"),
    fact("agent_stop", { agent_id: "a1", agent_type: "writer" }),
    fact("agent_stop", { agent_id: "ghost", agent_type: "writer" }),
  ]);
  assert.deepEqual(view.team, [
    { id: "marcel", role: "marcel", active: true, doing: "notes.md" },
    { id: "a1", role: "writer", active: false, doing: null },
    { id: "a2", role: "reviewer", active: true, doing: "run other" },
  ]);
});

test("doc needs a fact", () => {
  const told = narration("doc", { file: "01-prd.md", title: "PRD" });
  const empty = reduce(state(), []).docs;
  assert.deepEqual(empty.map((d) => d.file), [
    "00-overview.md", "01-prd.md", "02-trd.md", "03-user-flows.md",
    "04-design-brief.md", "05-data-model.md", "06-implementation-plan.md",
  ]);
  assert.ok(empty.every((d) => d.state === "pending" && d.title === null));
  assert.deepEqual(doc(reduce(state(), [told]), "01-prd.md"), { file: "01-prd.md", title: "PRD", state: "writing", review: "none", check: "none", checked: false });
  const faked = narration("file_write", { path: "docs/specs/01-prd.md", tool: "Write", agent_id: null });
  assert.equal(doc(reduce(state(), [told, faked]), "01-prd.md").state, "writing");
  assert.equal(doc(reduce(state(), [told, write("docs/specs/01-prd.md")]), "01-prd.md").state, "written");
});

test("a doc narration after a write means the document is being rewritten", () => {
  const first = write("docs/specs/02-trd.md");
  const told = narration("doc", { file: "02-trd.md", title: "TRD" });
  const trd = (events) => doc(reduce(state(), events), "02-trd.md");
  assert.equal(trd([first]).state, "written");
  assert.deepEqual(trd([first, told]), { file: "02-trd.md", title: "TRD", state: "writing", review: "none", check: "none", checked: false });
  // the seq decides, not the position in the array
  assert.equal(trd([told, first]).state, "writing");
  assert.equal(trd([first, told, write("docs/specs/02-trd.md")]).state, "written");
});

test("specs_dir is normalised, and only that directory counts", () => {
  const written = (specs_dir, path) => doc(reduce(state({ specs_dir }), [write(path)]), "01-prd.md").state;
  assert.equal(written("./docs/specs/", "docs/specs/01-prd.md"), "written");
  assert.equal(written(".", "01-prd.md"), "written");
  assert.equal(written("docs/specs", "other/01-prd.md"), "pending");
  assert.equal(written("docs/specs", "01-prd.md"), "pending");
});

test("proofs from facts only", () => {
  const view = reduce(state(), [
    command("check"),
    narration("command", { command: "npm test", tag: "test", ok: true }),
    command("other"),
  ]);
  assert.equal(view.proofs.length, 1);
  assert.equal(view.proofs[0].ok, true);
  assert.equal(view.proofs[0].kind, "check");
});

test("proofs are newest first; only test counts become a ratio", () => {
  const counts = { passed: 9, failed: 3 };
  const events = [
    command("check", { counts }),
    command("test", { counts, ok: false }),
    command("test"),
  ];
  const [bare, tests, check] = reduce(state(), events).proofs;
  assert.deepEqual(check, { seq: events[0].seq, label: "run check", ok: true, detail: "run check", kind: "check", counts });
  assert.deepEqual(tests, { seq: events[1].seq, label: "run test", ok: false, detail: "9/12", kind: "test", counts });
  assert.equal(bare.detail, "run test");
  assert.equal(bare.counts, null);
  const [broken] = reduce(state(), [command("test", { counts: {} })]).proofs;
  assert.deepEqual([broken.counts, broken.detail], [null, "run test"]);
});

test("rounds keep the last narration per number, and coach keeps the latest", () => {
  const view = reduce(state(), [
    narration("round", { n: 2, title: "second", summary: ["b"] }),
    narration("round", { n: 1, title: "draft", summary: [] }),
    narration("coach", { text: "one" }),
    narration("round", { n: 1, title: "first", summary: ["a"] }),
    narration("coach", { text: "two" }),
  ]);
  assert.deepEqual(view.rounds, [
    { n: 1, title: "first", summary: ["a"] },
    { n: 2, title: "second", summary: ["b"] },
  ]);
  assert.equal(view.coach, "two");
});

test("decision cleared", () => {
  const ask = narration("decision", { question: "Which one?" });
  assert.equal(reduce(state(), [ask]).decision, "Which one?");
  assert.equal(reduce(state(), [ask, narration("round", { n: 1, title: "t", summary: [] })]).decision, null);
  assert.equal(reduce(state(), [ask, narration("chapter", { n: 2 })]).decision, null);
  assert.equal(reduce(state(), [ask, narration("doc", { file: "01-prd.md", title: "PRD" })]).decision, null);
  // an unknown document is not a doc narration: the question stays
  assert.equal(reduce(state(), [ask, narration("doc", { file: "secret.md" })]).decision, "Which one?");
});

test("stopped", () => {
  assert.equal(reduce(state(), []).stopped, false);
  assert.equal(reduce(state(), [narration("stop", { reason: "specs done" })]).stopped, true);
  const view = reduce(state({ status: "stopped_after_specs" }), []);
  assert.equal(view.stopped, true);
  assert.equal(view.team[0].active, false);
});

test("any status other than active is a stopped run, early or after the specs", () => {
  for (const status of ["stopped_early", "stopped_after_specs", "something_else"]) {
    const view = reduce(state({ status }), []);
    assert.equal(view.stopped, true, status);
    assert.equal(view.stoppedEarly, status !== "stopped_after_specs", status);
  }
  assert.equal(reduce(state(), [narration("stop", { reason: "early" })]).stoppedEarly, false);
  assert.equal(reduce(null, []).stopped, false);
});

test("nobody shows as working once the run is stopped", () => {
  const running = [
    fact("agent_start", { agent_id: "a1", agent_type: "writer" }),
    command("other", { agent_id: "a1" }),
  ];
  for (const [label, view] of [
    ["status", reduce(state({ status: "stopped_early" }), running)],
    ["stop narration", reduce(state(), [...running, narration("stop", { reason: "pause" })])],
  ]) {
    assert.deepEqual(view.team.map((m) => [m.id, m.active, m.doing]),
      [["marcel", false, null], ["a1", false, null]], label);
  }
  assert.equal(reduce(state(), running).team[1].active, true);
});

test("unknown or malformed entries are ignored, and inputs are left untouched", () => {
  const junk = [
    null, 3, "x", {}, { kind: "fact" }, fact("command", null), fact("mystery", {}),
    fact("agent_start", {}), fact("file_write", { path: 4 }), narration("chapter", { n: "2" }),
    narration("round", { title: "no number" }), narration("doc", { file: "secret.md" }),
    narration("coach", { text: 1 }), narration("decision", []), entry("rumour", "stop", {}),
    fact("review", {}), fact("review", { agent_id: "r", blocking: -1, minor: 0 }),
  ];
  const input = state();
  const copy = structuredClone([input, junk]);
  assert.deepEqual(reduce(input, junk), reduce(state(), []));
  assert.deepEqual([input, junk], copy);
});

test("a later chapter, round or doc narration un-stops a resumed run", () => {
  const later = [
    ["chapter", { n: 2 }],
    ["round", { n: 1, title: "t", summary: [] }],
    ["doc", { file: "01-prd.md", title: "PRD" }],
  ];
  for (const [type, data] of later) {
    const stop = narration("stop", { reason: "pause" });
    const resume = narration(type, data);
    assert.equal(reduce(state(), [stop, resume]).stopped, false, type);
    // the seq decides, not the position in the array
    assert.equal(reduce(state(), [resume, stop]).stopped, false, type);
    assert.equal(reduce(state(), [resume, narration("stop", { reason: "again" })]).stopped, true, type);
    assert.equal(reduce(state({ status: "stopped_after_specs" }), [stop, resume]).stopped, true, type);
  }
  const stop = narration("stop", { reason: "pause" });
  const others = [fact("round", { n: 1 }), narration("coach", { text: "x" }), narration("chapter", { n: "2" })];
  assert.equal(reduce(state(), [stop, ...others]).stopped, true);
});

test("a missing state behaves as an empty one", () => {
  const events = [narration("coach", { text: "hi" }), command("check")];
  const empty = reduce({}, events);
  assert.equal(empty.chapter, 1);
  assert.deepEqual(reduce(null, events), empty);
  assert.deepEqual(reduce(undefined, events), empty);
});

test("an entry whose seq was already seen is ignored", () => {
  const events = [fact("agent_start", { agent_id: "a1", agent_type: "writer" }), command("check")];
  assert.deepEqual(reduce(state(), [...events, ...events]), reduce(state(), events));
  const clash = { ...command("test"), seq: events[1].seq };
  assert.deepEqual(reduce(state(), [...events, clash]).proofs.map((p) => p.kind), ["check"]);
});

test("a missing or empty specs_dir means docs/specs", () => {
  const events = [write("docs/specs/01-prd.md")];
  for (const given of [null, {}, { specs_dir: "" }, { specs_dir: null }]) {
    assert.equal(doc(reduce(given, events), "01-prd.md").state, "written", JSON.stringify(given));
  }
  assert.equal(doc(reduce(null, [write("01-prd.md")]), "01-prd.md").state, "pending");
});

test("a state without lang or status reads as an active english run", () => {
  const view = reduce(null, []);
  assert.deepEqual([view.lang, view.status, view.team[0].active], ["en", "active", true]);
});

test("an agent that starts again has nothing in hand yet", () => {
  const start = () => fact("agent_start", { agent_id: "a1", agent_type: "writer" });
  const view = reduce(state(), [start(), command("other", { agent_id: "a1" }), start()]);
  assert.equal(view.team[1].doing, null);
});

test("i18n complete", () => {
  const keys = Object.keys(STRINGS.en);
  assert.ok(keys.length > 0);
  for (const lang of ["fr", "en", "pt-BR", "pt-PT"]) {
    assert.ok(STRINGS[lang], lang);
    // both directions: no key missing, no key only in one language
    assert.deepEqual(Object.keys(STRINGS[lang]).sort(), [...keys].sort(), lang);
    for (const key of keys) {
      const value = STRINGS[lang][key];
      assert.ok(typeof value === "string" && value.trim() !== "", `${lang}.${key}`);
    }
  }
});

test("no framework is named in the room", () => {
  for (const file of ["index.html", "room.css", "room.js", "i18n.js", "model.js", "format.js", "reader.js", "book.js"]) {
    const source = readFileSync(new URL(`../room/${file}`, import.meta.url), "utf8");
    assert.ok(!/bmad/i.test(source), file);
  }
});

test("french punctuation takes a non-breaking space", () => {
  for (const [key, value] of Object.entries(STRINGS.fr)) {
    assert.ok(!/ [:;?!»]/.test(value) && !/« /.test(value), `fr.${key}: ${value}`);
    assert.ok(!/[^\s\u00a0\u202f][:;?!»]/.test(value.replace(/…/g, "")), `fr.${key} lacks a space: ${value}`);
  }
});

test("shortCommand keeps file names of long paths", () => {
  assert.equal(shortCommand("python3 -I /Users/demo/.claude/plugins/cache/marcel/skills/marcel/check.py docs/specs"),
    "python3 -I …/check.py docs/specs");
  assert.equal(shortCommand("docs/specs/01-prd.md"), "docs/specs/01-prd.md");
  assert.equal(shortCommand("ls -la docs"), "ls -la docs");
  assert.equal(shortCommand('cat "/a/very/long/path/to/some/where/file.txt"'), 'cat "…/file.txt"');
  assert.equal(shortCommand(null), "null");
});

test("shortCommand is linear on long runs of slashes", () => {
  for (const input of ["/".repeat(5000), `x${"/".repeat(5000)}`, `${"a/".repeat(5000)}`, `${"/".repeat(5000)} end`, "a".repeat(100000), `${"a ".repeat(50000)}`]) {
    // best of five: a busy machine slows one run, a quadratic scan slows them all
    let best = Infinity;
    for (let run = 0; run < 5 && best >= 50 && !(run && best > 1000); run += 1) {
      const start = performance.now();
      shortCommand(input);
      best = Math.min(best, performance.now() - start);
    }
    assert.ok(best < 50, `${input.length} chars took too long`);
  }
});

test("oneLine flattens and cuts", () => {
  assert.equal(oneLine("a\n  b"), "a b");
  assert.equal(oneLine("abcdef", 4), "abc…");
});

test("t falls back to english and fills variables", () => {
  const key = Object.keys(STRINGS.en)[0];
  assert.equal(t("xx", key), STRINGS.en[key]);
  assert.equal(t("", key), STRINGS.en[key]);
  assert.equal(t("fr", "no.such.key"), "no.such.key");
  assert.equal(t("fr", "round.n", { n: 3 }), STRINGS.fr["round.n"].replace("{n}", "3"));
});

test("a snapshot refetch keeps what was streamed during the fetch", () => {
  const e = (seq, tag) => ({ seq, tag });
  const held = [e(1, "a"), e(2, "b"), e(3, "c"), e(4, "streamed")]; // 4 arrived while fetching
  const { events, restarted, lastSeq } = mergeSnapshot(held, [e(1, "a"), e(2, "b"), e(3, "c")], 3);
  assert.equal(restarted, false);
  assert.equal(lastSeq, 4);
  assert.deepEqual(events.map((x) => x.tag), ["a", "b", "c", "streamed"]);
  // the snapshot wins for the seqs it holds
  const fresher = mergeSnapshot([e(1, "old")], [e(1, "new"), e(2, "x")], 1);
  assert.deepEqual(fresher.events.map((x) => x.tag), ["new", "x"]);
});

test("a restarted journal yields exactly the snapshot", () => {
  const held = [1, 2, 3, 4, 5, 6].map((seq) => ({ seq, tag: `old${seq}` }));
  const snapshot = [{ seq: 1, tag: "new1" }, { seq: 2, tag: "new2" }];
  const { events, restarted, lastSeq } = mergeSnapshot(held, snapshot, 6);
  assert.equal(restarted, true);
  assert.equal(lastSeq, 2);
  assert.deepEqual(events.map((x) => x.tag), ["new1", "new2"]);
  // an empty restarted journal too, and malformed entries are dropped
  assert.deepEqual(mergeSnapshot(held, [null, { seq: "x" }], 6), { events: [], restarted: true, lastSeq: 0 });
});

const SPECS = [
  "00-overview.md", "01-prd.md", "02-trd.md", "03-user-flows.md",
  "04-design-brief.md", "05-data-model.md", "06-implementation-plan.md",
];
const writeAll = () => SPECS.map((file) => write(`docs/specs/${file}`));
const reviewerStart = (agent_id = "r1") => fact("agent_start", { agent_id, agent_type: "marcel:spec-reviewer" });
const review = (extra = {}) => fact("review",
  { agent_id: "r1", agent_type: "marcel:spec-reviewer", blocking: 0, minor: 2, ok: true, ...extra });
const reviews = (events) => reduce(state(), events).docs.map((d) => d.review);
const checks = (events) => reduce(state(), events).docs.map((d) => d.checked);
const all = (value) => SPECS.map(() => value);
const allBut = (file, value, other) => SPECS.map((f) => (f === file ? other : value));

test("doc reviewed then revised", () => {
  const events = [...writeAll(), reviewerStart(), write("docs/specs/01-prd.md", "r0"), review(), write("docs/specs/02-trd.md")];
  // 01 and 02 were both written after the reviewer started
  assert.deepEqual(reviews(events), ["reviewed", "revised", "revised", "reviewed", "reviewed", "reviewed", "reviewed"]);
  const simple = [...writeAll(), reviewerStart(), review(), write("docs/specs/02-trd.md")];
  assert.deepEqual(reviews(simple), allBut("02-trd.md", "reviewed", "revised"));
  assert.equal(reduce(state(), simple).reviewed, true);
});

test("review without start uses the review fact's own seq", () => {
  const events = [...writeAll(), review(), write("docs/specs/02-trd.md")];
  assert.deepEqual(reviews(events), allBut("02-trd.md", "reviewed", "revised"));
});

test("no review fact means none", () => {
  const events = [...writeAll(), reviewerStart(), fact("agent_stop", { agent_id: "r1", agent_type: "marcel:spec-reviewer" }),
    narration("review", { agent_id: "r1", agent_type: "marcel:spec-reviewer", blocking: 0, minor: 0, ok: true })];
  const view = reduce(state(), events);
  assert.deepEqual(view.docs.map((d) => d.review), all("none"));
  assert.equal(view.reviewed, false);
  assert.deepEqual(view.proofs, []);
});

test("documents never written during the run count as reviewed and checked", () => {
  const events = [reviewerStart(), review(), command("check")];
  assert.deepEqual(reviews(events), all("reviewed"));
  assert.deepEqual(checks(events), all(true));
});

test("a reviewer restarted after its verdict does not cover later writes", () => {
  const events = [...writeAll(), reviewerStart(), review(), write("docs/specs/02-trd.md"), reviewerStart()];
  assert.deepEqual(reviews(events), allBut("02-trd.md", "reviewed", "revised"));
});

test("checked only after the last write", () => {
  const events = [...writeAll(), command("check"), write("docs/specs/02-trd.md")];
  assert.deepEqual(checks(events), allBut("02-trd.md", true, false));
  assert.deepEqual(checks([...events, command("check")]), all(true));
  assert.deepEqual(checks(writeAll()), all(false));
});

test("a later failing check un-checks every document", () => {
  const events = [...writeAll(), command("check"), command("check", { ok: false })];
  assert.deepEqual(checks(events), all(false));
  // a test run and a narration are not checks
  assert.deepEqual(checks([...writeAll(), command("test"), narration("command", { command: "check", tag: "check", ok: true })]), all(false));
});

test("self-test never checks a doc", () => {
  const selfTest = (ok) => command("check", { command: "python3 check.py --self-test", ok });
  assert.deepEqual(checks([...writeAll(), selfTest(true)]), all(false));
  // and a failing one does not undo a check of the documents
  assert.deepEqual(checks([...writeAll(), command("check"), selfTest(false)]), all(true));
});

test("review proof", () => {
  const first = command("check");
  const blocked = review({ blocking: 2, minor: 1, ok: true });
  const last = command("check");
  const view = reduce(state(), [first, blocked, last]);
  assert.deepEqual(view.proofs.map((p) => p.seq), [last.seq, blocked.seq, first.seq]);
  assert.deepEqual(view.proofs[1],
    { seq: blocked.seq, ok: false, kind: "review", blocking: 2, minor: 1, label: "marcel:spec-reviewer" });
  assert.equal(reduce(state(), [review({ ok: false })]).proofs[0].ok, true);
});

test("two review facts of one agent count once", () => {
  const events = [...writeAll(), review(), write("docs/specs/02-trd.md"), review({ blocking: 3 })];
  const view = reduce(state(), events);
  assert.equal(view.proofs.length, 1);
  assert.equal(view.proofs[0].blocking, 0);
  assert.equal(doc(view, "02-trd.md").review, "revised");
});

test("the latest review of several reviewers decides", () => {
  const early = [...writeAll(), reviewerStart("r1"), review(), write("docs/specs/02-trd.md")];
  const later = [...early, reviewerStart("r2"), review({ agent_id: "r2" })];
  assert.deepEqual(reviews(later), all("reviewed"));
  assert.equal(reduce(state(), later).proofs.length, 2);
  // a repeat of the first reviewer's fact does not make it the latest again
  assert.deepEqual(reviews([...later, review()]), all("reviewed"));
});

test("malformed review data is ignored and does not use up the agent's turn", () => {
  const bad = [
    { agent_id: undefined }, { agent_id: "" }, { agent_id: 4 }, { blocking: -1 }, { minor: -1 },
    { blocking: 1.5 }, { blocking: "0" }, { minor: null }, { minor: undefined },
  ].map((extra) => review(extra));
  const view = reduce(state(), bad);
  assert.deepEqual([view.reviewed, view.proofs], [false, []]);
  assert.equal(reduce(state(), [...bad, review({ blocking: 1 })]).proofs[0].blocking, 1);
});

test("review status does not depend on the order of the array", () => {
  const events = [...writeAll(), command("check"), reviewerStart(), review(), write("docs/specs/02-trd.md"),
    command("check", { ok: false }), review({ blocking: 5 }), reviewerStart("r2"), review({ agent_id: "r2" }),
    write("docs/specs/01-prd.md")];
  const shuffled = reduce(state(), [...events].reverse());
  const ordered = reduce(state(), events);
  assert.deepEqual(shuffled.docs, ordered.docs);
  assert.deepEqual(shuffled.proofs, ordered.proofs);
});

test("the review and book strings exist in every language", () => {
  const keys = [
    "role.spec-reviewer", "doc.review.none", "doc.review.reviewed", "doc.review.revised", "doc.checked",
    "proof.review.ok", "proof.review.ko", "proof.review.counts",
    "book.toc", "book.thread", "book.thread.pick", "book.thread.stories", "book.thread.screens",
    "book.thread.entities", "book.thread.tasks", "book.thread.code", "book.thread.proof",
    "book.later", "book.reader.loading", "book.diagram.error",
    "doc.state.existing", "doc.unchecked", "doc.check.failed", "doc.check.changed", "book.follow", "book.stale", "book.reader.error", "book.thread.none",
    "book.thread.error", "book.thread.nothing", "book.thread.done", "book.thread.close",
    "book.thread.built", "book.thread.source", "review.stale",
  ];
  for (const lang of ["fr", "en", "pt-BR", "pt-PT"]) {
    for (const key of keys) assert.ok(Object.hasOwn(STRINGS[lang], key), `${lang}.${key}`);
    const counts = t(lang, "proof.review.counts", { blocking: 7, minor: 9 });
    assert.ok(counts.includes("7") && counts.includes("9"), `${lang}: ${counts}`);
  }
});

test("the last narrated document and the writes are exposed", () => {
  const empty = reduce(state(), []);
  assert.equal(empty.lastTold, null);
  assert.deepEqual(Object.keys(empty.docWrites), SPECS);
  assert.ok(Object.values(empty.docWrites).every((seq) => seq === null));
  const told = (file) => narration("doc", { file, title: "t" });
  const first = write("docs/specs/02-trd.md");
  const view = reduce(state(), [told("02-trd.md"), first, told("01-prd.md"), told("nope.md")]);
  assert.equal(view.lastTold, "01-prd.md");
  assert.equal(view.docWrites["02-trd.md"], first.seq);
  const again = write("docs/specs/02-trd.md");
  assert.equal(reduce(state(), [again, first]).docWrites["02-trd.md"], again.seq);
});

test("isSelfTest reads the command of a check", () => {
  assert.equal(isSelfTest("python3 check.py docs/specs --self-test"), true);
  assert.equal(isSelfTest("python3 check.py docs/specs"), false);
  assert.equal(isSelfTest(undefined), false);
});

// `view` is what the journal said when the index was asked for
const indexOf = (files, view = null) => ({ writes: view?.docWrites, docs: SPECS.map((file) => ({ file, exists: files.includes(file), title: null })), features: [] });
const UNKNOWN = [null, undefined, {}, { docs: [], features: [] }]; // not loaded, down, refused
const row = (view, index, file) => docStatus(view, index).find((r) => r.file === file);

test("a document that is not on disk never looks reviewed or checked", () => {
  const view = reduce(state(), [write("docs/specs/02-trd.md"), reviewerStart(), review(), command("check")]);
  const index = indexOf(["01-prd.md"], view);
  assert.deepEqual(docStatus(view, index).map((r) => r.file), SPECS);
  assert.deepEqual(row(view, index, "01-prd.md"),
    { file: "01-prd.md", state: "existing", there: true, review: "reviewed", check: "passed" });
  assert.deepEqual(row(view, index, "00-overview.md"),
    { file: "00-overview.md", state: "pending", there: false, review: "none", check: "none" });
  // written, but a loaded index says that it is gone
  assert.deepEqual(row(view, index, "02-trd.md"),
    { file: "02-trd.md", state: "written", there: true, review: "none", check: "none" });
  // nothing is claimed about a file nobody saw being written
  for (const unknown of UNKNOWN) {
    assert.deepEqual(row(view, unknown, "01-prd.md"),
      { file: "01-prd.md", state: "pending", there: false, review: "none", check: "none" });
  }
});

test("a written document keeps the journal's marks while the index is unknown", () => {
  const events = [...writeAll(), reviewerStart(), review(), command("check"), write("docs/specs/02-trd.md")];
  const view = reduce(state(), events);
  for (const unknown of UNKNOWN) {
    assert.deepEqual(docStatus(view, unknown), docStatus(view, indexOf(SPECS)));
    assert.deepEqual(row(view, unknown, "01-prd.md"),
      { file: "01-prd.md", state: "written", there: true, review: "reviewed", check: "passed" });
    assert.deepEqual(row(view, unknown, "02-trd.md"),
      { file: "02-trd.md", state: "written", there: true, review: "revised", check: "changed" });
  }
  // announced again, it is still the document that was written
  const again = reduce(state(), [...events, narration("doc", { file: "01-prd.md" })]);
  assert.deepEqual(row(again, null, "01-prd.md"),
    { file: "01-prd.md", state: "writing", there: true, review: "reviewed", check: "passed" });
  // announced and never written: not there
  const told = reduce(state(), [narration("doc", { file: "01-prd.md" }), review(), command("check")]);
  assert.deepEqual(row(told, null, "01-prd.md"),
    { file: "01-prd.md", state: "writing", there: false, review: "none", check: "none" });
});

test("an index older than a write cannot say that the document is gone", () => {
  const early = [write("docs/specs/00-overview.md"), write("docs/specs/01-prd.md")];
  const old = indexOf(["00-overview.md", "01-prd.md"], reduce(state(), early));
  const events = [...early, ...SPECS.slice(2).map((file) => write(`docs/specs/${file}`)), reviewerStart(), review(), command("check")];
  const view = reduce(state(), events);
  for (const r of docStatus(view, old)) {
    assert.deepEqual(r, { file: r.file, state: "written", there: true, review: "reviewed", check: "passed" });
  }
  // asked for after the last write, it is believed
  const newer = indexOf(["00-overview.md", "01-prd.md"], view);
  assert.deepEqual(row(view, newer, "03-user-flows.md"),
    { file: "03-user-flows.md", state: "written", there: true, review: "none", check: "none" });
  assert.equal(row(view, newer, "01-prd.md").check, "passed");
  // and no longer once the document was written again
  const again = reduce(state(), [...events, write("docs/specs/03-user-flows.md")]);
  assert.deepEqual([row(again, newer, "03-user-flows.md").review, row(again, newer, "04-design-brief.md").review], ["revised", "none"]);
});

test("each document says what the last check said of it", () => {
  const of = (events, file = "02-trd.md") => doc(reduce(state(), events), file);
  const check = (ok = true) => command("check", { ok });
  const failedSelfTest = () => command("check", { command: "check.py --self-test", ok: false });
  assert.equal(of(writeAll()).check, "none");
  assert.equal(of([...writeAll(), failedSelfTest()]).check, "none");
  const passed = [...writeAll(), check()];
  assert.equal(of(passed).check, "passed");
  assert.equal(of([...passed, failedSelfTest()]).check, "passed");
  const edited = [...passed, write("docs/specs/02-trd.md")];
  assert.deepEqual([of(edited).check, of(edited, "01-prd.md").check], ["changed", "passed"]);
  const broken = [...writeAll(), check(), check(false)];
  assert.equal(of(broken).check, "failed");
  // the failed check never saw the text written since
  const repaired = [...broken, write("docs/specs/02-trd.md")];
  assert.deepEqual([of(repaired).check, of(repaired, "01-prd.md").check], ["changed", "failed"]);
  assert.equal(of([...writeAll(), check(false)]).check, "failed");
  for (const events of [writeAll(), passed, edited, broken, repaired]) {
    for (const d of reduce(state(), events).docs) assert.equal(d.checked, d.check === "passed");
  }
});

test("three marks per document, each with its own words and shape", () => {
  const marks = (extra) => documentMarks({ state: "written", review: "reviewed", check: "passed", ...extra });
  assert.deepEqual(marks({}), [["on", "doc.state.written"], ["on", "doc.review.reviewed"], ["ok", "doc.checked"]]);
  const checks = ["none", "passed", "failed", "changed"].map((check) => marks({ check })[2]);
  assert.deepEqual(checks, [["off", "doc.unchecked"], ["ok", "doc.checked"], ["ko", "doc.check.failed"], ["half", "doc.check.changed"]]);
  assert.deepEqual(marks({ state: "writing", review: "revised" }).slice(0, 2), [["told", "doc.state.writing"], ["half", "doc.review.revised"]]);
  assert.deepEqual(marks({ state: "existing", review: "none" }).slice(0, 2), [["on", "doc.state.existing"], ["off", "doc.review.none"]]);
  assert.deepEqual(marks({ state: "pending" })[0], ["off", "doc.state.pending"]);
  for (const lang of ["fr", "en", "pt-BR", "pt-PT"]) {
    assert.equal(new Set(checks.map(([, key]) => t(lang, key))).size, 4, lang);
  }
});

// ---------- text changed without a journal entry: only the file's own time tells ----------

const T0 = Date.parse("2026-12-22T10:00:00.000Z") / 1000; // the ts of every entry above
const at = (event, seconds) => ({ ...event, ts: new Date((T0 + seconds) * 1000).toISOString() });
/** /api/book with all seven files last changed at T0, except those of `times` (seconds after T0; null: gone). */
const dated = (view, times = {}) => ({
  writes: view.docWrites, features: [],
  docs: SPECS.map((file) => {
    const time = file in times ? times[file] : 0;
    return { file, title: null, exists: time !== null, mtime: time === null ? null : T0 + time };
  }),
});
const marksOf = (view, index, file) => {
  const { review, check } = row(view, index, file);
  return [review, check];
};
const standing = (view, index) => {
  const { review, check } = proofStanding(view, index);
  return [review, check];
};
const proven = () => [...writeAll(), at(reviewerStart(), 10), at(review(), 100), at(command("check"), 200)];

test("a file changed after a proof is no longer what the proof saw", () => {
  const view = reduce(state(), proven());
  const of = (seconds) => marksOf(view, dated(view, { "02-trd.md": seconds }), "02-trd.md");
  assert.deepEqual(of(0), ["reviewed", "passed"]);
  // the reviewer read the text as it was when it started, not when it answered
  assert.deepEqual(of(50), ["revised", "passed"]);
  assert.deepEqual(of(300), ["revised", "changed"]);
  // the others keep their marks
  assert.deepEqual(marksOf(view, dated(view, { "02-trd.md": 300 }), "01-prd.md"), ["reviewed", "passed"]);
});

test("two seconds of tolerance between a file's time and the journal's", () => {
  const view = reduce(state(), proven());
  for (const [seconds, expected] of [[12, "reviewed"], [12.5, "revised"], [202, "passed"], [202.5, "changed"]]) {
    const marks = marksOf(view, dated(view, { "02-trd.md": seconds }), "02-trd.md");
    assert.equal(marks[expected === "passed" || expected === "changed" ? 1 : 0], expected, String(seconds));
  }
});

test("a review without a start is dated by its own fact, and a failed check can be outdated too", () => {
  const view = reduce(state(), [...writeAll(), at(review(), 100), at(command("check", { ok: false }), 200)]);
  assert.deepEqual(marksOf(view, dated(view, { "02-trd.md": 50 }), "02-trd.md"), ["reviewed", "failed"]);
  assert.deepEqual(marksOf(view, dated(view, { "02-trd.md": 150 }), "02-trd.md"), ["revised", "failed"]);
  assert.deepEqual(marksOf(view, dated(view, { "02-trd.md": 250 }), "02-trd.md"), ["revised", "changed"]);
});

test("no file time, or no readable journal time, takes nothing away", () => {
  const view = reduce(state(), proven());
  const without = dated(view);
  for (const mtime of [null, undefined, "2030", NaN]) {
    for (const entry of without.docs) entry.mtime = mtime;
    assert.deepEqual(marksOf(view, without, "02-trd.md"), ["reviewed", "passed"], String(mtime));
  }
  for (const ts of [undefined, null, "yesterday"]) {
    const undated = reduce(state(), proven().map((event) => ({ ...event, ts })));
    assert.deepEqual(marksOf(undated, dated(undated, { "02-trd.md": 9999 }), "02-trd.md"), ["reviewed", "passed"], String(ts));
  }
});

test("a file's time never makes a document reviewed or checked", () => {
  // written by the journal after both proofs, whatever the file says
  const events = [...proven(), at(write("docs/specs/02-trd.md"), 300)];
  const view = reduce(state(), events);
  assert.deepEqual(marksOf(view, dated(view, { "02-trd.md": -500 }), "02-trd.md"), ["revised", "changed"]);
  const bare = reduce(state(), writeAll());
  assert.deepEqual(marksOf(bare, dated(bare, { "02-trd.md": -500 }), "02-trd.md"), ["none", "none"]);
});

test("an index older than a proof says nothing against it", () => {
  const before = reduce(state(), proven());
  const old = dated(before, { "02-trd.md": 300 });
  assert.deepEqual(marksOf(before, old, "02-trd.md"), ["revised", "changed"]);
  // checked again since: the time this index knows is before the new check
  const events = [...proven(), at(write("docs/specs/02-trd.md"), 300), at(command("check"), 400)];
  assert.deepEqual(marksOf(reduce(state(), events), old, "02-trd.md"), ["revised", "passed"]);
});

test("what the last check and the last review say of the documents as they are now", () => {
  assert.deepEqual(standing(reduce(state(), writeAll()), null), ["none", "none"]);
  const view = reduce(state(), proven());
  for (const index of [...UNKNOWN, dated(view)]) assert.deepEqual(standing(view, index), ["reviewed", "passed"]);
  // one document is enough, whether the journal or its file says so
  assert.deepEqual(standing(view, dated(view, { "05-data-model.md": 50 })), ["revised", "passed"]);
  assert.deepEqual(standing(view, dated(view, { "05-data-model.md": 300 })), ["revised", "changed"]);
  const edited = reduce(state(), [...proven(), write("docs/specs/05-data-model.md")]);
  for (const index of [...UNKNOWN, dated(edited)]) assert.deepEqual(standing(edited, index), ["revised", "changed"]);
  // a document deleted since is a change too, even one the run never wrote
  assert.deepEqual(standing(view, dated(view, { "05-data-model.md": null })), ["revised", "changed"]);
  const unwritten = reduce(state(), [reviewerStart(), review(), command("check")]);
  assert.deepEqual(standing(unwritten, null), ["reviewed", "passed"]);
  assert.deepEqual(standing(unwritten, dated(unwritten, { "05-data-model.md": null })), ["revised", "changed"]);
  // a missing document may be the very problem the check found
  const failed = reduce(state(), [...writeAll(), command("check", { ok: false })]);
  assert.deepEqual(standing(failed, dated(failed)), ["none", "failed"]);
  assert.deepEqual(standing(failed, dated(failed, { "05-data-model.md": null })), ["none", "failed"]);
});

// ---------- several runs in one journal ----------

const newRun = (mode = "update") => narration("run", { mode });

test("a new run starts afresh: nothing before it counts", () => {
  const first = [
    narration("chapter", { n: 2 }), narration("round", { n: 1, title: "t", summary: ["a"] }), narration("coach", { text: "old" }),
    fact("agent_start", { agent_id: "a1", agent_type: "Explore" }), command("other"), ...proven(), command("test"),
    narration("doc", { file: "01-prd.md", title: "PRD" }), narration("decision", { question: "Old?" }), narration("stop", { reason: "after_specs" }),
  ];
  const mark = newRun();
  const view = reduce(state(), [...first, mark]);
  assert.deepEqual({ ...view, runSeq: null }, reduce(state(), []));
  assert.equal(view.runSeq, mark.seq);
  // its documents are there, and nothing more is known of them
  for (const r of docStatus(view, dated(view))) {
    assert.deepEqual(r, { file: r.file, state: "existing", there: true, review: "none", check: "none" });
  }
  assert.deepEqual(standing(view, dated(view)), ["none", "none"]);
});

test("the second run's silent reviewer leaves the documents not reviewed, without a review card", () => {
  const first = [...proven(), narration("stop", { reason: "after_specs" })];
  const second = [newRun(), ...writeAll(), reviewerStart("r2"),
    fact("agent_stop", { agent_id: "r2", agent_type: "marcel:spec-reviewer" }), command("check")];
  const view = reduce(state(), [...first, ...second]);
  assert.deepEqual(view.docs.map((d) => d.review), all("none"));
  assert.deepEqual(view.proofs.map((p) => p.kind), ["check"]);
  assert.deepEqual([view.reviewed, view.stopped, standing(view, null)], [false, false, ["none", "passed"]]);
});

test("a run resumed while active has no mark and keeps everything", () => {
  const events = [narration("round", { n: 1, title: "t", summary: [] }), ...proven()];
  const view = reduce(state(), [...events, narration("chapter", { n: 2 })]);
  assert.deepEqual([view.runSeq, view.rounds.length, view.proofs.length], [null, 1, 2]);
  assert.deepEqual(view.docs.map((d) => d.review), all("reviewed"));
  // the same words as a fact, or as something else, are not the mark
  const odd = [fact("run", { mode: "new" }), entry("rumour", "run", {}), narration("run", null)];
  assert.equal(reduce(state(), [...events, ...odd]).runSeq, null);
});

test("the last mark decides, in whatever order the events come", () => {
  const one = [...proven(), narration("stop", { reason: "after_specs" })];
  const two = [newRun("new"), narration("round", { n: 1, title: "two", summary: [] }), ...writeAll(), command("check", { ok: false })];
  const three = [newRun(), narration("round", { n: 2, title: "three", summary: [] }), write("docs/specs/01-prd.md")];
  const ordered = [...one, ...two, ...three];
  const view = reduce(state(), ordered);
  assert.deepEqual([view.rounds.map((r) => r.title), view.proofs, view.runSeq], [["three"], [], three[0].seq]);
  assert.deepEqual([doc(view, "01-prd.md").state, doc(view, "02-trd.md").state], ["written", "pending"]);
  const shuffles = [[...ordered].reverse(), [...three, ...one, ...two], [...ordered].sort((a, b) => (a.seq % 7) - (b.seq % 7))];
  for (const events of shuffles) assert.deepEqual(reduce(state(), events), view);
});

test("a verdict of the previous run's reviewer that lands in the new run is not this run's review", () => {
  const late = [...writeAll(), reviewerStart(), narration("stop", { reason: "early" }), newRun(), write("docs/specs/01-prd.md"), review()];
  const view = reduce(state(), late);
  assert.deepEqual([view.reviewed, view.proofs, doc(view, "02-trd.md").review], [false, [], "none"]);
  // started again in this run, it did read these documents
  const again = reduce(state(), [...late.slice(0, -1), reviewerStart(), review()]);
  assert.deepEqual(again.docs.map((d) => d.review), all("reviewed"));
});

test("the journal two real runs give (written by test_two_runs.py)", () => {
  const events = readFileSync(new URL("./fixtures/two_runs_journal.jsonl", import.meta.url), "utf8").trim().split("\n").map((line) => JSON.parse(line));
  const mark = events.findIndex((e) => e.type === "run");
  const first = reduce(state({ status: "stopped_after_specs", chapter: 2 }), events.slice(0, mark));
  assert.deepEqual([first.docs.map((d) => d.review), first.docs.map((d) => d.check)], [all("reviewed"), all("passed")]);
  assert.deepEqual([first.rounds.length, first.proofs.map((p) => p.kind)], [1, ["review", "check"]]);

  const view = reduce(state({ chapter: 2 }), events);
  const index = { ...indexOf(SPECS, view), features: [] };
  assert.deepEqual(docStatus(view, index).map((r) => [r.state, r.review, r.check]),
    SPECS.map((file) => [file === "01-prd.md" ? "written" : "existing", "none", "failed"]));
  assert.deepEqual([view.stopped, view.rounds, view.reviewed, view.proofs.map((p) => p.kind)], [false, [], false, ["check"]]);
  assert.deepEqual(view.team.map((m) => [m.id, m.active]), [["marcel", true], ["a2", false]]);
});

const feature = (extra = {}) => ({
  id: "F1", name: "List", stories: ["As a parent (F1)."], screens: [{ name: "List", purpose: "see" }],
  entities: [{ name: "Item", description: "a thing" }], tasks: [{ id: "E1.1", text: "Build", done: "it runs" }], existing: [], ...extra,
});
const threadRow = (extra, key) => threadRows(feature(extra)).find((r) => r.key === key);

test("the thread of a planned feature: solid stops for what is written, open ones for what is to come", () => {
  const rows = threadRows(feature());
  assert.deepEqual(rows.map((r) => [r.key, r.file, r.solid, r.note]), [
    ["stories", "01-prd.md", true, null], ["screens", "03-user-flows.md", true, null],
    ["entities", "05-data-model.md", true, null], ["tasks", "06-implementation-plan.md", true, null],
    ["code", null, false, "book.later"], ["proof", null, false, "book.later"],
  ]);
  assert.deepEqual(rows[0].items, [{ text: "As a parent (F1)." }]);
  assert.deepEqual(rows[1].items, [{ name: "List", text: "see" }]);
  assert.deepEqual(rows[3].items, [{ id: "E1.1", name: "Build", done: "it runs" }]);
  // a task keeps its id even when its title could not be read
  assert.deepEqual(threadRow({ tasks: [{ id: "E2.1", text: "", done: "" }, { id: "E2.2" }] }, "tasks").items,
    [{ id: "E2.1", name: "", done: "" }, { id: "E2.2", name: "", done: "" }]);
  // a line taken from a table is not a story
  assert.deepEqual(threadRow({ stories: [" | a | (F1) |"] }, "stories").items, []);
});

test("the code of a shipped feature is what the plan says, never a proven part", () => {
  const existing = ["existing: src/a.ts", "existant : src/b.ts", "existant\u00a0: src/b2.ts", "existente: src/c.ts", "Existing: lib/existing: x.ts"];
  const code = threadRow({ tasks: [], existing }, "code");
  assert.deepEqual(code.items.map((i) => i.path), ["src/a.ts", "src/b.ts", "src/b2.ts", "src/c.ts", "lib/existing: x.ts"]);
  assert.deepEqual([code.file, code.solid, code.source, code.note], ["06-implementation-plan.md", false, "book.thread.source", null]);
  const tasks = threadRow({ tasks: [], existing }, "tasks");
  assert.deepEqual([tasks.items, tasks.solid, tasks.note], [[], false, "book.thread.built"]);
  assert.equal(threadRow({ tasks: [], existing }, "proof").note, "book.later");
  // reworked: "after the build" under a path would say that this file is still to come
  const reworked = threadRow({ existing: ["existing: src/a.ts"] }, "code");
  assert.deepEqual([reworked.items.length, reworked.solid, reworked.note], [1, false, null]);
});

test("empty, legacy and partial features", () => {
  const empty = threadRows({ id: "F4", name: "x" });
  assert.deepEqual(empty.map((r) => [r.key, r.solid, r.note]), [
    ...["stories", "screens", "entities", "tasks"].map((key) => [key, false, "book.thread.nothing"]),
    ["code", false, "book.later"], ["proof", false, "book.later"],
  ]);
  assert.ok(empty.every((r) => r.items.length === 0 && r.source === null));
  // without an id its stories cannot be traced: the row is left out rather than said empty
  assert.deepEqual(threadRows(feature({ id: null, stories: [] })).map((r) => r.key), ["screens", "entities", "tasks", "code", "proof"]);
});
