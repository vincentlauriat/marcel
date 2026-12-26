# Changelog

Versions of the plugin, newest first. Pull request numbers up to 1.5.0 refer to `vincentlauriat/toolkit`, where Marcel lived until then.

## 1.6.1 — unreleased

- In Claude Desktop, the control room opens in the app's browser panel, beside the conversation, instead of a browser window that could stay hidden behind the app. In the terminal, it still opens in the default browser.

## 1.6.0 — 2026-12-26

- The book: the control room shows the specs as a book, with contents, a reader, diagrams, and the thread of one feature across the documents.
- The review: a second, read-only agent reads the documents before the end; blocking findings are fixed, the others are listed.
- Three marks per document, written, reviewed and checked, which show when a document changed since.
- Thread ids (`F1`, `F2`…) link a feature across the documents; the checker verifies them, and specs without ids stay valid. A task named in the traceability table but absent from the plan is now reported, in older specs too.
- The document templates are copied into `.marcel/`, so that reading them asks for no approval.

## 1.5.0 — 2026-12-22

- A live control room: a local web page, opened at the first interview question, that follows the interview, the documents, the agents and the checks.
- A run journal in `.marcel/`, with facts recorded by hooks and kept apart from what Marcel narrates.
- One approval per project for the control room and the checker, through the plugin's own `room` tool.

(vincentlauriat/toolkit#16)

## 1.4.0 — 2026-11-07

- Marcel speaks and writes English, Brazilian Portuguese and European Portuguese, besides French (vincentlauriat/toolkit#14).

## 1.3.0 — 2026-11-05

- Marcel speaks as a coach, and explains why each question matters (vincentlauriat/toolkit#12).

## 1.2.0 — 2026-11-05

- The plugin `app-specs` is renamed `marcel` (vincentlauriat/toolkit#11).

## 1.1.3 — 2026-11-05

- Beginner path; the checker's self-test no longer reports a false failure (vincentlauriat/toolkit#10).

## 1.1.2 — 2026-11-04

- The evolution and redesign route is defined (vincentlauriat/toolkit#9).

## 1.1.1 — 2026-11-01

- Checker bugs and gaps in the instructions, found in an end-to-end run (vincentlauriat/toolkit#5).

## 1.1.0 — 2026-10-23

- A checker, `check.py`; numbered documents, with an overview, user flows and a data model; modes for an existing project and for updating specs (vincentlauriat/toolkit#4).

## 1.0.0 — 2026-10-12

- First version, named `app-specs` (vincentlauriat/toolkit#2).
