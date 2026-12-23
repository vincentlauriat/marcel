// View model of the control room: a pure function of the snapshot state and the journal entries.
// Truth rule: facts come from hooks, narrations from Marcel. A narration never makes a document
// written and never creates a proof.

export const CHAPTERS = [1, 2, 3, 4, 5, 6];
export const UNLOCKED_MAX = 2; // part 1

const SPEC_FILES = [
  "00-overview.md", "01-prd.md", "02-trd.md", "03-user-flows.md",
  "04-design-brief.md", "05-data-model.md", "06-implementation-plan.md",
];

const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const text = (value) => (typeof value === "string" ? value : null);
const isCount = (value) => Number.isInteger(value) && value >= 0;
// the checker's self-test proves the checker, not the documents
export const isSelfTest = (command) => /--self-test\b/.test(command ?? "");

function railState(n, chapter) {
  if (n < chapter) return "past";
  if (n === chapter) return "current";
  return n <= UNLOCKED_MAX ? "next" : "locked";
}

function proof(seq, data) {
  const { passed, failed } = isObject(data.counts) ? data.counts : {};
  const counts = Number.isInteger(passed) && Number.isInteger(failed) ? { passed, failed } : null;
  // the counts of a check are not test counts: show its command
  const ratio = data.tag === "test" && counts
    ? `${passed}/${passed + failed}`
    : null;
  return {
    seq, label: data.command, ok: data.ok === true, detail: ratio ?? data.command,
    kind: data.tag, counts,
  };
}

export function reduce(snapshotState, events) {
  const state = snapshotState ?? {}; // the snapshot sends null without a readable state.json
  const status = text(state.status) ?? "active";
  let chapter = Number.isInteger(state.chapter) ? state.chapter : 1;
  let coach = null;
  let decision = null;
  // a run is resumed when Marcel narrates again after a stop
  let stopSeq = -Infinity;
  let resumeSeq = -Infinity;
  const resumed = (seq) => { resumeSeq = Math.max(resumeSeq, seq); };
  const agents = new Map(); // agent_id -> {role, active}
  const doing = new Map(); // agent_id (null is Marcel) -> last command or written path
  const rounds = new Map(); // n -> round
  const proofs = [];
  const starts = new Map(); // agent_id -> seq of its first start
  const reviews = new Map(); // agent_id -> {seq, data} of its first well-formed review fact
  let checkRun = { seq: -Infinity, ok: false }; // last run of the checker on the documents
  // toldSeq and writtenSeq: last doc narration and last file_write of each document
  const docs = SPEC_FILES.map((file) => ({ file, title: null, toldSeq: -Infinity, writtenSeq: -Infinity }));
  // only an explicit "." means the project root
  const specsDir = (text(state.specs_dir) || "docs/specs").replace(/^(\.\/)+/, "").replace(/\/+$/, "");
  const prefix = specsDir && specsDir !== "." ? `${specsDir}/` : "";

  const facts = {
    agent_start({ agent_id, agent_type }, seq) {
      if (!text(agent_id)) return;
      starts.set(agent_id, Math.min(seq, starts.get(agent_id) ?? Infinity));
      agents.set(agent_id, { role: text(agent_type) ?? "agent", active: true });
      doing.delete(agent_id);
    },
    agent_stop({ agent_id }) {
      const agent = agents.get(agent_id);
      if (agent) agent.active = false;
    },
    command(data, seq) {
      if (!text(data.command)) return;
      doing.set(data.agent_id ?? null, data.command);
      if (data.tag === "check" || data.tag === "test") proofs.push(proof(seq, data));
      if (data.tag === "check" && !isSelfTest(data.command) && seq > checkRun.seq) {
        checkRun = { seq, ok: data.ok === true };
      }
    },
    review(data, seq) {
      const { agent_id, blocking, minor } = data;
      if (!text(agent_id) || !isCount(blocking) || !isCount(minor)) return;
      if (!(reviews.get(agent_id)?.seq < seq)) reviews.set(agent_id, { seq, data });
    },
    file_write({ path, agent_id }, seq) {
      if (!text(path)) return;
      doing.set(agent_id ?? null, path);
      const written = docs.find((doc) => prefix + doc.file === path);
      if (written) written.writtenSeq = Math.max(written.writtenSeq, seq);
    },
  };

  const narrations = {
    chapter({ n }, seq) {
      if (!Number.isInteger(n)) return;
      resumed(seq);
      chapter = n;
      decision = null;
    },
    round({ n, title, summary }, seq) {
      if (!Number.isInteger(n)) return;
      resumed(seq);
      const lines = Array.isArray(summary) ? summary.filter(text) : [];
      rounds.set(n, { n, title: text(title) ?? "", summary: lines });
      decision = null;
    },
    doc({ file, title }, seq) {
      const told = docs.find((doc) => doc.file === file);
      if (!told) return;
      resumed(seq);
      told.title = text(title) ?? told.title;
      told.toldSeq = Math.max(told.toldSeq, seq);
      decision = null;
    },
    coach(data) {
      coach = text(data.text) ?? coach;
    },
    decision({ question }) {
      decision = text(question) ?? decision;
    },
    stop(_, seq) {
      stopSeq = Math.max(stopSeq, seq);
    },
  };

  const handlers = { fact: facts, narration: narrations };
  const seen = new Set(); // the stream can repeat what the snapshot already holds
  for (const event of events) {
    if (!isObject(event) || !isObject(event.data)) continue;
    if (!Number.isInteger(event.seq) || seen.has(event.seq)) continue;
    seen.add(event.seq);
    if (!Object.hasOwn(handlers, event.kind)) continue;
    const byType = handlers[event.kind];
    if (Object.hasOwn(byType, event.type)) byType[event.type](event.data, event.seq);
  }

  // the latest reviewer decides. It saw the documents as they were when it started: the earliest
  // of its start and its verdict, so that a reviewer resumed afterwards covers no later write
  let reviewSeq = -Infinity;
  let reviewedSince = -Infinity;
  for (const [agentId, { seq, data }] of reviews) {
    const { agent_type, blocking, minor } = data;
    proofs.push({ seq, ok: blocking === 0, kind: "review", blocking, minor, label: text(agent_type) ?? "agent" });
    if (seq > reviewSeq) {
      reviewSeq = seq;
      reviewedSince = Math.min(seq, starts.get(agentId) ?? Infinity);
    }
  }
  // a document never written during the run has not been written since
  const reviewState = ({ writtenSeq }) => {
    if (!reviews.size) return "none";
    return writtenSeq < reviewedSince ? "reviewed" : "revised";
  };
  // the checker judges the set as a whole: its last run decides for every document
  const isChecked = ({ writtenSeq }) => checkRun.ok && checkRun.seq > writtenSeq;

  // any status but "active" ends the run (stopped_after_specs, stopped_early…), and so does a
  // stop narration not followed by a resuming one
  const stopped = status !== "active" || stopSeq > resumeSeq;
  // a stopped run has nobody at work, whatever its last agent event said
  const member = (id, key, role, running) => {
    const active = running && !stopped;
    return { id, role, active, doing: active ? doing.get(key) ?? null : null };
  };

  // only a fact makes a document written; a later narration means it is being rewritten
  const docState = ({ toldSeq, writtenSeq }) => {
    if (toldSeq > writtenSeq) return "writing";
    return writtenSeq > -Infinity ? "written" : "pending";
  };

  return {
    chapter,
    lang: text(state.lang) ?? "en",
    status,
    rail: CHAPTERS.map((n) => ({ n, state: railState(n, chapter) })),
    team: [
      member("marcel", null, "marcel", true),
      ...[...agents].map(([id, { role, active }]) => member(id, id, role, active)),
    ],
    rounds: [...rounds.values()].sort((a, b) => a.n - b.n),
    docs: docs.map((doc) => ({
      file: doc.file, title: doc.title, state: docState(doc), review: reviewState(doc), checked: isChecked(doc),
    })),
    reviewed: reviews.size > 0,
    proofs: proofs.sort((a, b) => b.seq - a.seq), // newest first
    coach,
    decision,
    stopped,
    // stopped before the end, as opposed to the pause after the specifications
    stoppedEarly: status !== "active" && status !== "stopped_after_specs",
    // seq of the last file_write of a spec file: a check older than it did not see the current text
    specsWrittenSeq: docs.reduce((last, doc) => (doc.writtenSeq > (last ?? -Infinity) ? doc.writtenSeq : last), null),
    // the document Marcel announced last, and the last write of each one: what the book follows
    lastTold: docs.reduce((last, doc) => (doc.toldSeq > (last?.toldSeq ?? -Infinity) ? doc : last), null)?.file ?? null,
    docWrites: Object.fromEntries(docs.map(({ file, writtenSeq }) => [file, writtenSeq > -Infinity ? writtenSeq : null])),
  };
}

/**
 * The documents as the book shows them: what the journal says, corrected by what is on disk
 * (`index` is /api/book, or null when unknown). A document that is not there never looks reviewed
 * or checked; one that is there but was not written during the run is "existing", not "pending".
 */
export function docStatus(docs, index) {
  const onDisk = new Set((index?.docs ?? []).filter((doc) => doc.exists === true).map((doc) => doc.file));
  return docs.map(({ file, state, review, checked }) => {
    const exists = onDisk.has(file);
    return {
      file,
      state: exists && state === "pending" ? "existing" : state,
      there: exists || state === "written",
      review: exists ? review : "none",
      checked: exists && checked,
    };
  });
}

/**
 * The events to hold after a snapshot refetch. `atRequest` is the last seq held when the fetch
 * was sent. The snapshot is the journal as it is now and wins for every seq it holds; entries
 * streamed while it was fetched (seq above both) are kept. A snapshot that ends below
 * `atRequest` means the journal was started over: then only the snapshot counts.
 */
export function mergeSnapshot(held, snapshotEvents, atRequest) {
  const valid = (entry) => isObject(entry) && Number.isInteger(entry.seq);
  const events = new Map();
  for (const entry of Array.isArray(snapshotEvents) ? snapshotEvents : []) {
    if (valid(entry)) events.set(entry.seq, entry);
  }
  let top = 0; // a loop, not Math.max(...keys): a long journal would overflow the call stack
  for (const seq of events.keys()) top = Math.max(top, seq);
  const restarted = top < atRequest;
  if (!restarted) {
    for (const entry of held) if (valid(entry) && entry.seq > top) events.set(entry.seq, entry);
  }
  const merged = [...events.values()].sort((a, b) => a.seq - b.seq);
  return { events: merged, restarted, lastSeq: merged.length ? merged[merged.length - 1].seq : 0 };
}
