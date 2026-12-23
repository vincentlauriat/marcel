// Run with `node --test`. Needs Node >= 22.7: model.js is loaded as ESM without a package.json.
import { test } from "node:test";
import assert from "node:assert/strict";
import { CHAPTERS, UNLOCKED_MAX, docStatus, isSelfTest, mergeSnapshot, reduce } from "../room/model.js";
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
  assert.deepEqual(doc(reduce(state(), [told]), "01-prd.md"), { file: "01-prd.md", title: "PRD", state: "writing", review: "none", checked: false });
  const faked = narration("file_write", { path: "docs/specs/01-prd.md", tool: "Write", agent_id: null });
  assert.equal(doc(reduce(state(), [told, faked]), "01-prd.md").state, "writing");
  assert.equal(doc(reduce(state(), [told, write("docs/specs/01-prd.md")]), "01-prd.md").state, "written");
});

test("a doc narration after a write means the document is being rewritten", () => {
  const first = write("docs/specs/02-trd.md");
  const told = narration("doc", { file: "02-trd.md", title: "TRD" });
  const trd = (events) => doc(reduce(state(), events), "02-trd.md");
  assert.equal(trd([first]).state, "written");
  assert.deepEqual(trd([first, told]), { file: "02-trd.md", title: "TRD", state: "writing", review: "none", checked: false });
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
    const start = performance.now();
    shortCommand(input);
    assert.ok(performance.now() - start < 50, `${input.length} chars took too long`);
  }
});

test("oneLine flattens and cuts", () => {
  assert.equal(oneLine("a\n  b"), "a b");
  assert.equal(oneLine("abcdef", 4), "abc…");
});

test("specsWrittenSeq is the last write of a spec file", () => {
  assert.equal(reduce(state(), []).specsWrittenSeq, null);
  const first = write("docs/specs/01-prd.md");
  const other = write("notes.md");
  assert.equal(reduce(state(), [first, other]).specsWrittenSeq, first.seq);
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
    "doc.state.existing", "doc.unchecked", "book.follow", "book.stale", "book.reader.error", "book.thread.none",
    "book.thread.error", "book.thread.nothing", "book.thread.done", "book.thread.close",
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

test("a document that is not on disk never looks reviewed or checked", () => {
  const view = reduce(state(), [reviewerStart(), review(), command("check")]);
  const there = (files) => ({ docs: SPECS.map((file) => ({ file, exists: files.includes(file), title: null })), features: [] });
  const rows = docStatus(view.docs, there(["01-prd.md"]));
  assert.deepEqual(rows.map((r) => r.file), SPECS);
  assert.deepEqual(rows[1], { file: "01-prd.md", state: "existing", there: true, review: "reviewed", checked: true });
  assert.deepEqual(rows[0], { file: "00-overview.md", state: "pending", there: false, review: "none", checked: false });
  // before the index is known, nothing is claimed about a file nobody saw being written
  for (const unknown of [null, { docs: [], features: [] }]) {
    assert.ok(docStatus(view.docs, unknown).every((r) => !r.there && r.review === "none" && !r.checked && r.state === "pending"));
  }
});

test("a written document can be opened before the index knows it, without marks", () => {
  const view = reduce(state(), [write("docs/specs/01-prd.md"), narration("doc", { file: "02-trd.md" }), review(), command("check")]);
  const rows = docStatus(view.docs, null);
  assert.deepEqual(rows[1], { file: "01-prd.md", state: "written", there: true, review: "none", checked: false });
  assert.deepEqual([rows[2].state, rows[2].there], ["writing", false]);
  // being rewritten: the file is there, its marks are the facts'
  const known = { docs: [{ file: "02-trd.md", exists: true }], features: [] };
  assert.deepEqual(docStatus(view.docs, known)[2],
    { file: "02-trd.md", state: "writing", there: true, review: "reviewed", checked: true });
});
