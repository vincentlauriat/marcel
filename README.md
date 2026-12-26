# Marcel

**Frame an app before you code it.** A Claude Code plugin that interviews you about an app idea, writes the specs, and shows the whole run live on a local page.

[![CI](https://github.com/vincentlauriat/marcel/actions/workflows/ci.yml/badge.svg)](https://github.com/vincentlauriat/marcel/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/vincentlauriat/marcel)](https://github.com/vincentlauriat/marcel/releases)
[![License: MIT](https://img.shields.io/github/license/vincentlauriat/marcel)](LICENSE)

[User guide](https://vincentlauriat.github.io/marcel/) · [Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

## Install

Marcel is distributed through the [toolkit](https://github.com/vincentlauriat/toolkit) marketplace:

```shell
/plugin marketplace add vincentlauriat/toolkit
/plugin install marcel@vincentlauriat-toolkit
```

*Formerly `app-specs`. If you installed it, run `/plugin uninstall app-specs@vincentlauriat-toolkit`, then install `marcel`.*

## What it does

Marcel speaks as a coach: he explains why each question matters and what each term means, in plain words. He speaks French, English, Brazilian Portuguese and European Portuguese, and writes the documents in any of them.

Frame an app — a new idea (greenfield) or an existing codebase (brownfield) — as a one-page overview plus six consistent documents written in `docs/specs/`.

- **Greenfield**: a short interview (four rounds, multiple-choice where possible), then the seven documents.
- **Brownfield**: reads the code first and asks only what the code cannot tell (goal, audience, out of scope, planned features). Every fact cites the file it was observed in, every feature is marked shipped or planned, contradictions with existing docs are listed (the code wins by default), and the implementation plan covers only the gap.
- **Update**: once specs exist, edits them in place — add a feature, record a technical change, resync with the code — and logs the revision.

```shell
/marcel "an app that suggests recipes from what's left in the fridge"   # greenfield
/marcel                                                                # brownfield, inside an existing repo
```

Produces `00-overview.md` (project presentation and document map, written last), `01-prd.md`, `02-trd.md`, `03-user-flows.md`, `04-design-brief.md`, `05-data-model.md` and `06-implementation-plan.md`. Unknown answers become flagged assumptions collected in the PRD's open questions; a traceability table links every priority feature to its screens, entities and tasks, and is checked before the skill reports done by a shipped script (`check.py`, with a self-test that proves it catches failures). A second agent then reads the documents (see *The review*).

In new spec sets, every feature has a **thread id** (`F1`, `F2`…) in the second column of the PRD features table, the other documents cite it in parentheses (`(F2)`), and each document opens with a paragraph saying what it is for. Specs written by earlier versions have no ids and stay valid, with one exception: a task id of the traceability table that starts the first cell of no task row in the plan is now reported.

No terminal? Marcel can also be installed from Cowork in Claude Desktop, then used from the claude.ai chat or the iPhone app (with no control room there): see *Which device?* in the guide.

**User guide**: https://vincentlauriat.github.io/marcel/ — what to prepare, a walkthrough of a session (new idea and existing codebase), how to read the result, building from the specs and keeping them up to date.

**Python 3** is needed for the checker and the control room; without it Marcel still interviews, writes the documents and has them reviewed, and says that they were not checked. On a Mac without the Command Line Tools, `python3` is a stub that offers to install them: the plugin's tool looks for it before starting and does not run it, its hooks start Python only in a folder that already holds a Marcel run, and Marcel is told not to try his Python commands once Claude Code reports that the tool could not start. The checker checks Mermaid diagrams statically and the control room draws them in its page; use `mmdc` ([mermaid-cli](https://github.com/mermaid-js/mermaid-cli)) if you want image files.

## The control room

From the first interview question, Marcel opens a local web page that follows the run live: interview rounds, documents as they are written, agents at work, commands, and the results of the checker and of the review. It speaks the same four languages as Marcel. The chapters after the specs are shown as upcoming: Marcel still stops after the specs.

- **Where it opens**: in Claude Desktop, in the app's browser panel, beside the conversation; in the terminal, or if the panel is not available, in your default browser. Marcel says where to look and gives the address.
- **The book**: once there is a document to read, the second chapter shows the specs as a book: contents, a reader that follows the document Marcel is writing until you start reading, and the thread of one feature (user stories, screens, data, tasks, code, proof). Code and proof belong to the build, which Marcel does not do yet: for a feature already shipped, the thread only quotes the path the plan gives, *according to the plan*. Specs without ids get a thread too, without its user stories.
- **Three marks per document**: written (*to come*, *being written*, *written*, or *already there* for a file the run did not write), review (*not reviewed*, *reviewed*, *changed since review*) and check (*not checked*, *checked*, *check failed*, *changed since check*). *Reviewed* means the reviewer has seen the current text, not that it approved it: the number of its findings is in the proofs. The checker judges the seven files as a set. A review or a check covers only the text it saw: a document written since by the run, or whose file has a later modification time (an edit by hand, or after the run ended), shows as *changed since…*, and the check and review cards say it too. The page looks at the files after each recorded write, review or check, and when it gets the focus back.
- **Fact or narration**: agents, commands, written files, the checker's results and the review's verdict are recorded by the plugin's hooks, while what Marcel tells you is shown as narration, visibly apart.
- **Hooks stay out of the way**: the hooks start Python only in a folder holding a Marcel run, and always exit quietly. A run belongs to the Claude session that started it: other sessions in the same folder are not recorded. Only Marcel's own checker, with its own verdict line, shows as a check result, and only the plugin's reviewer (or an agent of yours named exactly `spec-reviewer`), with a verdict as its last line, shows as a review.
- **Permissions, asked once**: the control room and the checker run through `room`, a small tool the plugin ships as a local MCP server (Python, standard library only). Claude Code starts it with every session, in any folder, but only when a usable Python 3 is there; it then stays idle (one small Python process) until Marcel calls it. Without a usable Python 3 it does not start, and Claude Code lists it as a failed server, with no other effect. Claude Code asks once per project to let Marcel update its control room: choose the option that says not to ask again, and it never asks again in that project. Marcel tells you just before his first call. Launching the reviewer asked nothing in our terminal run. Claude Code also asks before it writes the documents, as for any file, unless you let it accept edits for the session. Where the tool is not available, he falls back to his journal, server and checker commands, pre-approved only during the turn Marcel is invoked in (`allowed-tools`).
- **Requirements**: Claude Code on your computer (terminal, or a local session of the Desktop app's Code tab) and Python 3. Nothing else to install, and no Node at runtime (the page ships its two JavaScript libraries, see below). The claude.ai chat and the iPhone app have no control room. The book and the review have been tried in complete live runs, in the terminal and in a local session of the Desktop app.
- **Privacy**: the server listens on `127.0.0.1` only and rejects requests without the run's random key, apart from a bare `/health` probe that only answers `ok`; the control room sends nothing off your machine. Its journal and a copy of the document templates (so that reading them asks you nothing) stay in `.marcel/` in your project, which ignores itself for git (and is also added to `.gitignore` if the folder you opened Claude in has a `.git` or a `.gitignore`), with secret-looking values masked in commands.
- **Stopping it**: the closing report gives the stop command with the paths filled in (you can also ask Marcel to stop it). It has this form, and the server also stops by itself after 4 hours with no page open:

  ```shell
  python3 "<plugin-dir>/runtime/marcel_server.py" stop --project "<project>"
  ```

- **Optional**: Marcel works without it. If `python3` is missing (the `room` server then shows as failed in Claude Code's MCP list) or the page cannot start, he says so in one line and the interview carries on.

## The review

After the first passing check (or without one when the checker cannot run), Marcel launches `marcel:spec-reviewer`, an agent with `Read`, `Glob` and `Grep` only (`model: sonnet`, `maxTurns: 40`), because the writer should not be the reviewer. It reads `templates.md` and the seven documents and returns numbered findings, `blocking` (contradiction between documents, P0 feature without acceptance criterion, copied secret or personal data, impossible claim, placeholder left) or `minor`, then a last line `REVIEW: <b> blocking, <m> minor`, in English in every language.

- **One review per run.** Marcel fixes the blocking findings in one round, runs both checks again, and lists the minor findings left open in his closing report. The edited files then show as *changed since review*, and the review proof keeps the counts it had.
- **It never pretends.** If the agent cannot be launched, or its reply has no verdict line, the documents stay *not reviewed* and Marcel says so. That holds for a later run too: a run started after a stopped one starts afresh, its documents *already there*, *not reviewed* and *not checked*. Only a run that was never stopped is resumed with the proofs it had. Marcel does not review his own documents and call it a review.
- **The journal keeps counts and the agent id only**, never the text of a finding.

## Checks

`check.py <specs-dir>` (standard library only) checks that:

- the seven files exist and are non-empty, and `00-overview.md` links the other six by file name;
- no `{{` is left;
- each P0/P1 feature of the PRD has one traceability row, with the same priority, non-empty Screens and Tasks cells, and screens and entities that exist in the user flows and the data model;
- every task id of a traceability row (`E2.1`) is defined in a task table of the plan, at the start of the first cell of its row;
- every entity is named in an authorization section (all of them count, sub-headings included);
- Mermaid blocks start with a known diagram type and have balanced brackets (static, and not inside `erDiagram`);
- only when the PRD declares thread ids: every feature has one, none is duplicated, each P0/P1 id is cited by a user story, no unknown id is cited, heading levels are not skipped, and each document has one H1 on its first line followed by a purpose paragraph.

`--self-test` needs a passing set, then breaks copies of the documents and requires every break to be caught: 10 mutations on new documents, 6 on documents in the older format. The checker proves structure, not truth.

## Inside the plugin

```
plugins/marcel/
  .claude-plugin/plugin.json
  .mcp.json                 room MCP server, started only with a usable Python 3
  agents/spec-reviewer.md   read-only reviewer
  hooks/hooks.json          SubagentStart/Stop, PostToolUse, PostToolUseFailure
  runtime/
    marcel_hook.py          turns hook events into journal facts
    marcel_journal.py       run state, append-only journal, secret masking
    marcel_mcp.py           the `room` tool: runs the journal, server and checker scripts
    marcel_server.py        local read-only HTTP server
  room/                     the page: plain ES modules, no build step
    index.html  room.css
    room.js                 snapshot, live stream, rendering
    model.js                pure view model: journal in, statuses and threads out
    book.js                 contents, reader, feature thread
    reader.js               Markdown to safe HTML, Mermaid diagrams
    i18n.js  format.js      fr, en, pt-BR, pt-PT; display helpers
    markdown-it.min.js  mermaid.min.js  THIRD_PARTY.md
  skills/marcel/            SKILL.md, templates.md, check.py
  tests/                    unittest and node:test suites, fixtures
```

**Data flow.** Hooks record facts (agents, commands, written files, check and review results) and Marcel's `room` calls record narration, both in `.marcel/journal.jsonl`, next to `.marcel/state.json`. The server sends a snapshot (`/api/snapshot`), then streams new entries (`/api/stream`, server-sent events). `model.js` reduces them to the view; a narration never marks a document written and never creates a proof. Starting a run after a stopped one adds a `run` entry to the same journal, and the view counts only what follows the last one. For the book, `/api/book` returns what `check.py` reads in the specs folder (which documents exist, when each file last changed, and what each feature is made of), and `/specs/<file>` returns one of the seven documents.

**Tests**, from `plugins/marcel` (Node is needed for development only):

```shell
python3 -m unittest discover -s tests
node --test
```

## Security of the control room

The documents and the diagrams are treated as untrusted text.

- **Loopback and key.** The server binds `127.0.0.1` on a free port. Every route but `/health` needs the run's random key, given once in the URL, then held in an `HttpOnly`, `SameSite=Strict` cookie named after the port; the page removes the key from the address bar. Request lines are never logged.
- **Read-only, closed file list.** Only `GET`. It serves the direct children of `room/` and the seven spec file names, symlinks resolved, from a specs folder that must be inside the project.
- **Content security policy**, on every response: `default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src data:; font-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`. The server's own answers also carry `nosniff`, `no-referrer` and `no-store`; the error pages of Python's `http.server` (a method other than `GET`, a malformed request) carry the policy only.
- **Rendering.** markdown-it runs with `html: false`, so raw HTML shows as text. Images are replaced by their alt text and never fetched. Links to the seven files open in the book, `#anchor` links go to that heading, `http(s)` links open in a new tab with `rel="noopener noreferrer"`, any other link is plain text. Mermaid runs with `securityLevel: "strict"`, and links and remote pictures are removed from its SVG. These two outputs are the only `innerHTML` writes; journal data reaches the page through `textContent`.

## Vendored libraries

Copied unchanged from their npm tarballs and served by the local server, never from a CDN. [`room/THIRD_PARTY.md`](plugins/marcel/room/THIRD_PARTY.md) records source URL, SHA-256, licence texts and every inlined package.

| Library | Version | Licence | Used for | Inlines |
|---|---|---|---|---|
| [markdown-it](https://github.com/markdown-it/markdown-it) | 15.1.0 | MIT | documents to HTML | entities (BSD-2-Clause), linkify-it, mdurl, punycode.js, uc.micro (MIT) |
| [Mermaid](https://github.com/mermaid-js/mermaid) | 11.17.2 | MIT | diagrams, loaded only when a document has one | packages under MIT, ISC, BSD and Apache-2.0 terms, among them DOMPurify (used under Apache-2.0) |

## The project

- **What is planned**: the [roadmap](ROADMAP.md) and the [issues](https://github.com/vincentlauriat/marcel/issues), in French; English is welcome.
- **Reporting a problem**: [open an issue](https://github.com/vincentlauriat/marcel/issues/new/choose). For a security problem, see [SECURITY.md](SECURITY.md).
- **Changing the code**: [CONTRIBUTING.md](CONTRIBUTING.md) gives the layout, the tests and the release steps.
- **History**: Marcel lived in the toolkit repository until version 1.5.0. Its history was moved here, so commits up to that point refer to pull requests of `vincentlauriat/toolkit`.

[MIT](LICENSE) © Vincent Lauriat
