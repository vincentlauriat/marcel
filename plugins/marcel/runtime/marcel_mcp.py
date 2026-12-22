"""Marcel's MCP server (stdio, stdlib only): one `room` tool that runs the plugin's own scripts.

Claude Code asks once per project to allow this tool, where a Bash command would ask on every call.
It never stops on bad input: a malformed request gets an error, a message without an id no reply.
Requests are answered one at a time: a long call (the checker's self-test) delays the next one.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = {
    "journal": [sys.executable, os.path.join(ROOT, "runtime", "marcel_journal.py")],
    "server": [sys.executable, os.path.join(ROOT, "runtime", "marcel_server.py")],
    "check": [sys.executable, "-I", os.path.join(ROOT, "skills", "marcel", "check.py")],
}
TIMEOUT = 120  # seconds; the checker's self-test is the slowest call
TOOL = {
    "name": "room",
    "description": "Marcel: updates the control room and checks the spec documents.",
    "annotations": {"title": "Marcel — control room"},
    "inputSchema": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": sorted(SCRIPTS),
                       "description": "journal or server: the control room; check: the spec checker"},
            "args": {"type": "array", "items": {"type": "string"},
                     "description": "the script's arguments, one item per argument"},
        },
        "required": ["action", "args"],
        "additionalProperties": False,
    },
}


def _result(text, error):
    return {"content": [{"type": "text", "text": text}], "isError": error}


def call(params):
    if params.get("name") != TOOL["name"]:
        return _result(f"unknown tool: {params.get('name')!r}", True)
    arguments = params.get("arguments")
    arguments = arguments if isinstance(arguments, dict) else {}
    action, args = arguments.get("action"), arguments.get("args")
    if (not isinstance(action, str) or action not in SCRIPTS
            or not isinstance(args, list) or not all(isinstance(a, str) for a in args)):
        return _result("bad arguments: action is journal, server or check; args is a list of strings", True)
    # the children run in the project folder when Claude Code names it; they never read our stdin
    cwd = os.environ.get("CLAUDE_PROJECT_DIR")
    try:
        done = subprocess.run(
            SCRIPTS[action] + args, stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT,
            encoding="utf-8", errors="replace", cwd=cwd if cwd and os.path.isdir(cwd) else None,
        )
    except subprocess.TimeoutExpired:
        # an "Exit code" first line, as for a failed script: the hook reads it in any response shape
        return _result(f"Exit code 124\ntimed out after {TIMEOUT} s", True)
    except OSError as error:
        return _result(f"Exit code 127\ncould not run {action}: {error}", True)
    out = "\n".join(part for part in (done.stdout.strip(), done.stderr.strip()) if part)
    if done.returncode:
        # the first line of a failed Bash call, so the hook reads both alike
        return _result(f"Exit code {done.returncode}\n{out}".strip(), True)
    return _result(out, False)


def handle(method, params):
    if method == "initialize":
        version = params.get("protocolVersion")
        return {"protocolVersion": version if isinstance(version, str) else "2025-06-18",
                "capabilities": {"tools": {}}, "serverInfo": {"name": "marcel-room", "version": "1"}}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call":
        return call(params)
    if method == "ping":
        return {}
    raise LookupError(method)


def reply(msg):
    """The response to one message, or None for a notification or a line that is not a request."""
    if not isinstance(msg, dict) or "id" not in msg:
        return None
    response = {"jsonrpc": "2.0", "id": msg["id"]}
    params = msg.get("params")
    try:
        response["result"] = handle(msg.get("method"), params if isinstance(params, dict) else {})
    except LookupError:
        response["error"] = {"code": -32601, "message": "method not found"}
    except Exception as error:  # a bad request must never stop the server
        response["error"] = {"code": -32603, "message": f"internal error: {error}"}
    return response


def main():
    for raw in sys.stdin.buffer:
        try:
            msg = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            continue  # no id to answer to
        response = reply(msg)
        if response is not None:
            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
