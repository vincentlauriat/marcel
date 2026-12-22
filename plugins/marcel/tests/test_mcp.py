import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime"
SERVER = RUNTIME / "marcel_mcp.py"
sys.path.insert(0, str(RUNTIME))

import marcel_journal as mj  # noqa: E402
import marcel_mcp  # noqa: E402


class Server:
    """The MCP server as Claude Code runs it: one JSON message per line on stdin and stdout."""

    def __init__(self, env=None):
        self.proc = subprocess.Popen(
            [sys.executable, str(SERVER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env,
        )

    def send(self, msg):
        line = msg if isinstance(msg, (bytes, str)) else json.dumps(msg)
        line = line.encode() if isinstance(line, str) else line
        self.proc.stdin.write(line.rstrip(b"\n") + b"\n")
        self.proc.stdin.flush()

    def receive(self, timeout=30):
        """The next reply, or None if none came in time; the stdin pipe stays open meanwhile."""
        box = []
        reader = threading.Thread(target=lambda: box.append(self.proc.stdout.readline()), daemon=True)
        reader.start()
        reader.join(timeout)
        return json.loads(box[0]) if box and box[0] else None

    def request(self, id_, method, params=None):
        self.send({"jsonrpc": "2.0", "id": id_, "method": method, **({"params": params} if params else {})})
        return self.receive()

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(10)
        self.proc.stdout.close()
        self.proc.stderr.close()


def tool_call(action, args):
    return {"name": "room", "arguments": {"action": action, "args": args}}


def text(result):
    return "".join(block["text"] for block in result["content"])


class McpTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name)
        self.server = Server()
        self.addCleanup(self.server.close)

    def test_initialize(self):
        reply = self.server.request(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                      "clientInfo": {"name": "t", "version": "0"}})
        self.assertEqual(reply["id"], 1)
        self.assertEqual(reply["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", reply["result"]["capabilities"])

    def test_tools_list(self):
        tools = self.server.request(2, "tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["room"])
        tool = tools[0]
        self.assertEqual(tool["inputSchema"]["properties"]["action"]["enum"], ["check", "journal", "server"])
        self.assertEqual(tool["annotations"]["title"], "Marcel — control room")
        self.assertLess(len(tool["description"]), 100)

    def test_journal_status_through_the_tool(self):
        mj.init_run(self.p, "fr", "new")
        result = self.server.request(3, "tools/call", tool_call("journal", ["status", "--project", str(self.p)]))
        result = result["result"]
        self.assertIs(result["isError"], False)
        self.assertEqual(json.loads(text(result))["lang"], "fr")

    def test_server_start_returns_while_the_server_keeps_running(self):
        """The detached control room server must not hold the captured output open."""
        mj.init_run(self.p, "fr", "new")
        project = ["--project", str(self.p)]
        started = self.server.request(5, "tools/call", tool_call("server", ["start", *project]))
        self.addCleanup(marcel_mcp.call, tool_call("server", ["stop", *project]))
        self.assertIsNotNone(started, "start did not return")
        self.assertIs(started["result"]["isError"], False, text(started["result"]))
        self.assertIn("url", json.loads(text(started["result"])))
        stopped = self.server.request(6, "tools/call", tool_call("server", ["stop", *project]))
        self.assertIs(stopped["result"]["isError"], False, text(stopped["result"]))

    def test_failed_script_is_an_error_with_its_exit_code(self):
        result = self.server.request(4, "tools/call", tool_call("check", ["--help"]))["result"]
        self.assertIs(result["isError"], True)
        self.assertRegex(text(result), r"^Exit code [1-9]\d*\n")
        self.assertIn("Usage:", text(result))

    def test_bad_arguments_are_an_error_result(self):
        cases = [
            {"name": "room", "arguments": {"action": "rm", "args": []}},
            {"name": "room", "arguments": {"action": [], "args": []}},
            {"name": "room", "arguments": {"action": "journal", "args": "status"}},
            {"name": "room", "arguments": {"action": "journal", "args": [1]}},
            {"name": "room", "arguments": {"action": "journal"}},
            {"name": "room", "arguments": "journal"},
            {"name": "room"},
            {"name": "other", "arguments": {"action": "journal", "args": []}},
        ]
        for n, params in enumerate(cases):
            with self.subTest(params=params):
                reply = self.server.request(10 + n, "tools/call", params)
                self.assertEqual(reply["id"], 10 + n)
                self.assertIs(reply["result"]["isError"], True)

    def test_malformed_messages_never_stop_the_server(self):
        for line in ("not json", "[1, 2]", "42", "null", b"\xff\xfe{", '{"jsonrpc":"2.0","method":"x"}'):
            self.server.send(line)
        reply = self.server.request(20, "initialize", None)  # no params at all
        self.assertEqual(reply["id"], 20)
        self.assertIn("protocolVersion", reply["result"])
        self.server.send({"jsonrpc": "2.0", "id": 21, "method": "initialize", "params": None})
        self.assertEqual(self.server.receive()["id"], 21)
        self.server.send({"jsonrpc": "2.0", "id": 22, "method": "tools/call", "params": [1]})
        self.assertIs(self.server.receive()["result"]["isError"], True)

    def test_unknown_method_is_an_error(self):
        reply = self.server.request(30, "resources/list")
        self.assertEqual(reply["error"]["code"], -32601)

    def test_notification_gets_no_reply(self):
        self.server.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.server.send({"jsonrpc": "2.0", "method": "tools/call", "params": tool_call("journal", ["x"])})
        reply = self.server.request(40, "ping")
        self.assertEqual(reply, {"jsonrpc": "2.0", "id": 40, "result": {}})

    def test_child_cannot_consume_stdin(self):
        """A child that reads stdin gets nothing at once, while the server's own stdin stays open."""
        reader = [sys.executable, "-c", "import sys; print(repr(sys.stdin.read()))"]
        original = dict(marcel_mcp.SCRIPTS)
        self.addCleanup(marcel_mcp.SCRIPTS.update, original)
        marcel_mcp.SCRIPTS["journal"] = reader
        self.addCleanup(setattr, marcel_mcp, "TIMEOUT", marcel_mcp.TIMEOUT)
        marcel_mcp.TIMEOUT = 5  # a child left waiting on stdin times out instead of hanging the test
        # in-process, under a stdin that never ends: the child must not wait on it
        read, write = os.pipe()
        self.addCleanup(os.close, write)
        saved = os.dup(0)
        os.dup2(read, 0)
        os.close(read)
        try:
            result = marcel_mcp.call(tool_call("journal", []))
        finally:
            os.dup2(saved, 0)
            os.close(saved)
        self.assertEqual((text(result), result["isError"]), ("''", False))

    def test_timeout_is_an_error_result(self):
        original = (dict(marcel_mcp.SCRIPTS), marcel_mcp.TIMEOUT)
        self.addCleanup(lambda: (marcel_mcp.SCRIPTS.update(original[0]),
                                 setattr(marcel_mcp, "TIMEOUT", original[1])))
        marcel_mcp.SCRIPTS["journal"] = [sys.executable, "-c", "import time; time.sleep(5)"]
        marcel_mcp.TIMEOUT = 0.5
        result = marcel_mcp.call(tool_call("journal", []))
        self.assertIs(result["isError"], True)
        self.assertEqual(text(result), "Exit code 124\ntimed out after 0.5 s")

    def test_children_run_in_the_project_folder(self):
        mj.init_run(self.p, "fr", "new")
        self.server.close()
        self.server = Server(env={**os.environ, "CLAUDE_PROJECT_DIR": str(self.p)})
        self.addCleanup(self.server.close)
        result = self.server.request(50, "tools/call", tool_call("journal", ["status", "--project", "."]))
        self.assertIs(result["result"]["isError"], False)
        self.assertEqual(json.loads(text(result["result"]))["mode"], "new")


STUB = "/usr/bin/python3"  # on macOS without the Command Line Tools, a stub that opens an install dialog


class LauncherTest(unittest.TestCase):
    """The .mcp.json command starts the server only with a usable Python, never the macOS stub."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bin = Path(tmp.name)
        self.marker = self.bin / "started"
        server = json.loads((ROOT / ".mcp.json").read_text())["mcpServers"]["room"]
        self.assertEqual(server["command"], "sh")
        self.args = [a.replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT)) for a in server["args"]]

    def tool(self, name, body):
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)
        return path

    def launch(self, path, stub=STUB, stdin=b""):
        """Run the launcher with this PATH; `stub` stands for /usr/bin/python3 in its guard."""
        args = [a.replace(STUB, str(stub)) for a in self.args]
        return subprocess.run(["/bin/sh", *args], input=stdin, capture_output=True, timeout=20,
                              env={"PATH": path})

    def test_guard_names_the_stub(self):
        self.assertIn(STUB, self.args[1])
        self.assertIn("xcode-select -p", self.args[1])
        self.assertIn('exec "$p" "$1"', self.args[1])

    def test_no_python_exits_quietly(self):
        import shutil
        if shutil.which("python3", path="/bin"):
            self.skipTest("/bin holds a python3")
        done = self.launch(f"{self.bin}:/bin")
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))

    def test_stub_is_never_executed(self):
        stub = self.tool("python3", f"echo x >> '{self.marker}'")
        self.tool("xcode-select", "exit 2")  # no developer tools
        self.tool("uname", "echo Darwin")
        done = self.launch(f"{self.bin}:/bin", stub=stub)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))
        self.assertFalse(self.marker.exists())

    def test_usable_python_answers_initialize(self):
        os.symlink(sys.executable, self.bin / "python3")
        self.tool("xcode-select", "echo /Library/Developer/CommandLineTools")
        self.tool("uname", "echo Darwin")
        request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}).encode() + b"\n"
        # the macOS python3 with the developer tools installed, then any other python3
        for stub in (self.bin / "python3", STUB):
            with self.subTest(stub=str(stub)):
                done = self.launch(f"{self.bin}:/bin", stub=stub, stdin=request)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(json.loads(done.stdout)["id"], 1)


if __name__ == "__main__":
    unittest.main()
