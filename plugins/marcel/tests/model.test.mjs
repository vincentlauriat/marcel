// Run with `node --test`. Needs Node >= 22.7: model.js is loaded as ESM without a package.json.
import { test } from "node:test";
import assert from "node:assert/strict";
import { CHAPTERS, UNLOCKED_MAX, mergeSnapshot, reduce } from "../room/model.js";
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
  assert.deepEqual(doc(reduce(state(), [told]), "01-prd.md"), { file: "01-prd.md", title: "PRD", state: "writing" });
  const faked = narration("file_write", { path: "docs/specs/01-prd.md", tool: "Write", agent_id: null });
  assert.equal(doc(reduce(state(), [told, faked]), "01-prd.md").state, "writing");
  assert.equal(doc(reduce(state(), [told, write("docs/specs/01-prd.md")]), "01-prd.md").state, "written");
});

test("a doc narration after a write means the document is being rewritten", () => {
  const first = write("docs/specs/02-trd.md");
  const told = narration("doc", { file: "02-trd.md", title: "TRD" });
  const trd = (events) => doc(reduce(state(), events), "02-trd.md");
  assert.equal(trd([first]).state, "written");
  assert.deepEqual(trd([first, told]), { file: "02-trd.md", title: "TRD", state: "writing" });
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
  for (const file of ["index.html", "room.css", "room.js", "i18n.js", "model.js", "format.js"]) {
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
