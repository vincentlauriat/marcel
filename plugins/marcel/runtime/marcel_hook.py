"""Claude Code hook: record real tool and agent events of an active Marcel run as facts.

Installed for every user of the plugin: it stays silent, always exits 0 and never breaks a session.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
import unicodedata
from pathlib import Path

FILE_TOOLS = ("Write", "Edit", "MultiEdit")
# the plugin's MCP tool (.mcp.json server "room", tool "room"): runs the room's scripts and the checker
ROOM_TOOL = "mcp__plugin_marcel_room__room"
# how a subagent delivers its report to the session that launched it
HANDBACK_TOOL = "SubagentHandback"
# a `room` check is journaled as the checker command it runs
ROOM_CHECK = ("python3", "-I", "skills/marcel/check.py")

# a Python interpreter in command position, up to the script it runs
PYTHON_RUN = (
    r"(?:^|[;&|(\n])\s*(?:\w+=\S*\s+)*"  # start of a command, after its environment variables
    r"(?:rtk\s+)?"  # a command-rewriting hook may prefix the command with its own wrapper
    r"(?:[^\s;&|]*/)?python(?:\d(?:\.\d+)?)?\s+"
    r"(?:-[WX]\s+\S+\s+|-[bBdEhiIOPqsSuv]+\s+)*"  # interpreter options; -c and -m run something else
)
# the script, one shell word whose parts may be quoted: "dir"/../runtime/x.py, '/a'/b/'c'.py
SCRIPT_RUN = re.compile(PYTHON_RUN + r"""((?:"[^"]*"|'[^']*'|\\.|[^\s;&|"'\\<>()])+)""")
# the plugin's own checker; a user's tools/check.py proves nothing about the documents
CHECKER = re.compile(r"(?:^|/)skills/marcel/check\.py\Z")
# Marcel's own control room scripts
ROOM_SCRIPT = re.compile(r"(?:^|/)marcel_(?:journal|server)\.py\Z")
# the agent that reads the documents: this plugin's, or its bare name; another plugin's is not it
REVIEWER = re.compile(r"(?:marcel:)?spec-reviewer")
# the reviewer's verdict, which must be the whole last line of its reply; no such line, no review proof
VERDICT = re.compile(r"REVIEW: ([0-9]{1,4}) blocking, ([0-9]{1,4}) minor")
# a heredoc body is data, not commands (the opening line is kept)
HEREDOC = re.compile(r"""((?<!<)<<(?!<)-?[ \t]*\\?(["']?)([\w-]+)\2[^\n]*\n).*?(?:^\t*\3$|\Z)""",
                     re.M | re.S)


def _texts(value) -> str:
    """Every text of an MCP tool response: a string, a list of content blocks, or a dict holding
    `content` or `result`. Verified live with Claude Code 2.1.355; the other shapes stay accepted."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(_texts(item) for item in value)
    if isinstance(value, dict):
        if value.get("type") == "text":
            return str(value.get("text") or "")
        for key in ("content", "result"):
            if key in value:
                return _texts(value[key])
    return ""


def fields(payload: dict) -> dict:
    """The only place that knows the hook payload schema."""
    tool, tool_input = payload.get("tool_name"), payload.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    raw_response = payload.get("tool_response")
    response = raw_response if isinstance(raw_response, dict) else {}
    event = payload.get("hook_event_name")
    room = tool == ROOM_TOOL
    command = tool_input.get("command")
    room_action = tool_input.get("action") if room else None
    if room:
        args = tool_input.get("args")
        valid = isinstance(args, list) and all(isinstance(a, str) for a in args)
        command = shlex.join([*ROOM_CHECK, *args]) if room_action == "check" and valid else None

    exit_code, ok, output = None, False, ""
    if event == "PostToolUseFailure":
        output = str(payload.get("error") or "")
    elif event == "PostToolUse" and room:
        # the server marks a failed script as an error, its first line being "Exit code N"
        if response.get("isError") is not True:
            exit_code, ok = 0, True
        output = _texts(raw_response)
    elif event == "PostToolUse":
        # no exit code here: the event itself means success, unless the command was interrupted
        if not response.get("interrupted"):
            exit_code, ok = 0, True
        output = f"{response.get('stdout') or ''}\n{response.get('stderr') or ''}"
    # the room server starts its text with this line only when the script exited non-zero,
    # which a response shape without `isError` would otherwise hide
    first_line = (re.match(r"Exit code (\d+)[^\n]*\n?", output)
                  if event == "PostToolUseFailure" or room else None)
    if first_line:
        exit_code, ok, output = int(first_line[1]), False, output[first_line.end():]

    # an agent's reply: given when it stops, or handed back by a tool call just before or after
    message = None
    if event == "SubagentStop":
        message = payload.get("last_assistant_message")
    elif event == "PostToolUse" and tool == HANDBACK_TOOL:
        message = tool_input.get("message")

    return {
        "event": event, "tool": tool, "message": message if isinstance(message, str) else "",
        "agent_id": payload.get("agent_id"), "agent_type": payload.get("agent_type"),
        "command": command, "room_action": room_action,
        "background": bool(tool_input.get("run_in_background")), "file_path": tool_input.get("file_path"),
        "exit_code": exit_code, "ok": ok, "output": output,
    }


def _unquoted(word: str) -> str:
    return re.sub(r""""([^"]*)"|'([^']*)'|\\(.)""", lambda m: m[1] or m[2] or m[3] or "", word)


def scripts(command: str) -> list:
    """Paths of the scripts the command runs with Python; heredoc bodies are data, not commands."""
    return [_unquoted(m[1]) for m in SCRIPT_RUN.finditer(HEREDOC.sub(r"\1", command))]


def runs_room(command: str) -> bool:
    return any(ROOM_SCRIPT.search(path) for path in scripts(command))


def runs_checker(command: str) -> bool:
    return any(CHECKER.search(path) for path in scripts(command))


def tag(command: str, test_command: str | None) -> str:
    """What a command claims to be. A "check" still needs the checker's verdict (see `facts`)."""
    if runs_checker(command):
        return "check"
    return "test" if test_command and test_command in command else "other"


def runner_counts(output: str) -> tuple | None:
    """(passed, failed) of a unittest, pytest, Jest or Vitest summary line."""
    unittest = re.findall(r"^Ran (\d+) tests? in .*\n\s*(OK|FAILED)\b(?: \((.*)\))?", output, re.M)
    if unittest:
        total, status, details = unittest[-1]
        detail = {name: int(n) for name, n in re.findall(r"([a-z ]+)=(\d+)(?:, )?", details)}
        failed = detail.get("failures", 0) + detail.get("errors", 0)
        if status == "FAILED":
            failed = max(1, failed)
        passed = int(total) - failed - detail.get("skipped", 0)  # negative with failing subtests
        return max(0, passed), failed
    # pytest ends with "N failed, N passed, N errors in 0.1s"; Jest and Vitest also count suites
    # and snapshots: their "Tests" line is the one that matters
    lines = (re.findall(r"^(?:=+ )?\d+ (?:failed|passed|skipped|errors?)\b.* in \d[\d.]*s\b.*$",
                        output, re.M)
             or re.findall(r"^[ \t]*Tests:?[ \t]+\d+ (?:failed|passed|skipped|todo)\b.*$", output, re.M))
    if not lines:
        return None
    passed, failed, errors = (re.findall(rf"\b(\d+) {word}\b", lines[-1])
                              for word in ("passed", "failed", "errors?"))
    if not (passed or failed or errors):
        return None
    return (int(passed[-1]) if passed else 0,
            sum(int(found[-1]) for found in (failed, errors) if found))


def _plain(output: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", output)


def check_counts(output: str) -> tuple | None:
    """(passed, failed) of check.py, or None when its output holds none of its verdict lines."""
    output = _plain(output)
    self_passed = re.findall(r"^OK: self-test passed \((\d+)/\d+ mutations caught\)", output, re.M)
    failures = re.findall(r"^(\d+) problem\(s\)$|^self-test FAILED \((\d+)/", output, re.M)
    failed = (sum(int(problems or missed) for problems, missed in failures)
              or len(re.findall(r"^(?:FAIL |self-test needs )", output, re.M)))
    if not (failed or self_passed or re.search(r"^OK: all checks pass$", output, re.M)):
        return None
    return sum(map(int, self_passed)), failed


def counts(output: str) -> dict | None:
    """Passed and failed tests announced by summary lines; only these two integers are kept."""
    output = _plain(output)
    # both can be there, as in "check.py docs && npm test"
    found = [c for c in (runner_counts(output), check_counts(output)) if c]
    if not found:
        return None
    return {"passed": sum(p for p, _ in found), "failed": sum(f for _, f in found)}


def review_verdict(text: str) -> tuple | None:
    """(blocking, minor) of the verdict ending a reviewer's reply, or None without one."""
    # only the last non-blank line: a verdict quoted from a document, with prose after it, is not one
    found = VERDICT.fullmatch(text.rstrip().rpartition("\n")[2].strip())
    return (int(found[1]), int(found[2])) if found else None


def review_facts(event: dict) -> list:
    """The `review` fact of a reviewer's reply, if it has a verdict; only its counts are kept."""
    agent_type = event["agent_type"]
    if not (event["agent_id"] and isinstance(agent_type, str) and REVIEWER.fullmatch(agent_type)):
        return []
    verdict = review_verdict(event["message"])
    if not verdict:
        return []
    blocking, minor = verdict
    return [("review", {"agent_id": event["agent_id"], "agent_type": agent_type,
                        "blocking": blocking, "minor": minor, "ok": blocking == 0})]


def facts(event: dict, project: Path, state: dict, redact) -> list:
    """(type, data) of each fact to journal; empty if the event is not worth one."""
    name, tool, agent_id = event["event"], event["tool"], event["agent_id"]
    if name in ("SubagentStart", "SubagentStop"):
        if not agent_id:
            return []
        kind = "agent_start" if name == "SubagentStart" else "agent_stop"
        agent = (kind, {"agent_id": agent_id, "agent_type": event["agent_type"]})
        return [agent, *review_facts(event)] if name == "SubagentStop" else [agent]
    if name == "PostToolUse" and tool == HANDBACK_TOOL:
        return review_facts(event)
    if name not in ("PostToolUse", "PostToolUseFailure"):
        return []
    command, file_path = event["command"], event["file_path"]
    if tool == ROOM_TOOL and event["room_action"] != "check":
        return []  # the control room does not report on itself
    if tool in ("Bash", ROOM_TOOL) and isinstance(command, str):
        # from the raw command, before redaction; a background command has not finished yet
        test_command = state.get("test_command")
        label = "other" if event["background"] else tag(command, test_command)
        if label == "check" and check_counts(event["output"]) is None:
            # Truth rule. Only the checker's own verdict lines make a proof: a success line
            # (OK: all checks pass / OK: self-test passed) or a failure line (N problem(s), FAIL,
            # self-test FAILED / needs). Without one, a real run of the checker that exited
            # non-zero is a failed check (counts unknown). It proves nothing, and is not a check
            # at all (it may still be the test command), when it exited 0 or was interrupted
            # (output piped away or redirected), or when it only printed its usage (--help, wrong
            # arguments: exit 1, but nothing was said about the documents).
            exit_code = event["exit_code"]
            usage = re.search(r"^Usage:", event["output"], re.M)
            if exit_code is None or exit_code == 0 or usage:
                label = "test" if test_command and test_command in command else "other"
        if label == "other" and runs_room(command):
            return []  # the control room does not report on itself
        found = counts(event["output"]) if label != "other" else None
        return [("command", {
            "command": redact(command), "exit_code": event["exit_code"], "ok": event["ok"] and not (found and found["failed"]),
            "tag": label, "agent_id": agent_id,
            "counts": found,
        })]
    if name == "PostToolUse" and tool in FILE_TOOLS and isinstance(file_path, str):
        # one Unicode form on both sides: macOS may give the folder in NFD and the path in NFC
        root = Path(unicodedata.normalize("NFC", str(project.resolve())))
        target = Path(unicodedata.normalize("NFC", str((project.resolve() / file_path).resolve())))
        if root not in target.parents:
            return []
        return [("file_write", {
            "path": target.relative_to(root).as_posix(), "tool": tool, "agent_id": agent_id,
        })]
    return []


def record(raw: bytes) -> None:
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    payload = None
    if not project:
        # without the env var, only the payload says where to look: parse it before the fast path
        payload = json.loads(raw)
        project = payload.get("cwd") or os.getcwd()
    # fast path: nothing else is loaded or parsed outside a Marcel project
    if not os.path.isfile(os.path.join(project, ".marcel", "state.json")):
        return
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import marcel_journal

    project = Path(project)
    state = marcel_journal.active_state(project)
    if not state:
        return
    payload = payload or json.loads(raw)
    # A run belongs to one session: the first event after `init` (that command itself) binds it,
    # then events of any other session in the same folder are not Marcel's.
    session = payload.get("session_id")
    if isinstance(session, str) and session:
        if marcel_journal.adopt_session(project, session) != session:
            return
    elif state.get("session_id") is not None:
        return
    for type_, data in facts(fields(payload), project, state, marcel_journal.redact):
        if type_ == "review":  # one per reviewer, whichever of its two events comes first
            marcel_journal.append_once(project, "fact", type_, data, "agent_id")
        else:
            marcel_journal.append(project, "fact", type_, data)


def main() -> None:
    try:
        record(sys.stdin.buffer.read())  # always drain stdin, even when there is nothing to do
    except Exception:
        pass  # a hook must never disturb the session
    sys.exit(0)


if __name__ == "__main__":
    main()
