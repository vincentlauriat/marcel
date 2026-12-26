"""Two runs in one project, from the hook payloads to what the page receives.

The journal they give is also a fixture that model.test.mjs reduces: both ends see the same entries.
"""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

TESTS = Path(__file__).resolve().parent
RUNTIME = TESTS.parent / "runtime"
FIXTURE = TESTS / "fixtures" / "two_runs_journal.jsonl"
SPECS = ["00-overview.md", "01-prd.md", "02-trd.md", "03-user-flows.md",
         "04-design-brief.md", "05-data-model.md", "06-implementation-plan.md"]
REVIEWER = "marcel:spec-reviewer"


class TwoRunsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name)

    def script(self, name, *args):
        done = subprocess.run([sys.executable, str(RUNTIME / name), *args, "--project", str(self.p)],
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def journal(self, *args):
        self.script("marcel_journal.py", *args)
        # the call itself is the first event of the run: it binds the run to this session
        self.hook("PostToolUse", tool_name="mcp__plugin_marcel_room__room",
                  tool_input={"action": "journal", "args": list(args)}, tool_response=[])

    def hook(self, event, **payload):
        payload = {"hook_event_name": event, "session_id": self.session, "cwd": str(self.p), **payload}
        done = subprocess.run([sys.executable, str(RUNTIME / "marcel_hook.py")], timeout=10,
                              input=json.dumps(payload).encode(), capture_output=True,
                              env={**os.environ, "CLAUDE_PROJECT_DIR": str(self.p)})
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))

    def write(self, name, tool="Write"):
        self.hook("PostToolUse", tool_name=tool, tool_response={},
                  tool_input={"file_path": str(self.p / "docs" / "specs" / name)})

    def check(self, output):
        self.hook("PostToolUse", tool_name="mcp__plugin_marcel_room__room",
                  tool_input={"action": "check", "args": ["docs/specs"]},
                  tool_response=[{"type": "text", "text": output}])

    def reviewer(self, agent_id, reply):
        agent = {"agent_id": agent_id, "agent_type": REVIEWER}
        self.hook("SubagentStart", **agent)
        self.hook("PostToolUse", tool_name="SubagentHandback", tool_input={"message": reply},
                  tool_response={}, **agent)
        self.hook("SubagentStop", last_assistant_message=reply, **agent)

    def stop(self):
        self.journal("set", "status=stopped_after_specs")
        self.journal("narrate", "stop", "--data", '{"reason":"after_specs"}')

    def snapshot(self):
        url = urlsplit(self.script("marcel_server.py", "start")["url"])
        self.addCleanup(self.script, "marcel_server.py", "stop")
        conn = http.client.HTTPConnection("127.0.0.1", url.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("GET", f"/api/snapshot?{url.query}")
        return json.loads(conn.getresponse().read())

    def test_two_runs(self):
        self.session = "s1"
        self.journal("init", "--lang", "fr", "--mode", "new")
        self.journal("narrate", "round", "--data", '{"n":1,"title":"Idea","summary":["A shared list"]}')
        self.journal("chapter", "2")
        for name in SPECS:
            self.write(name)
        self.check("OK: all checks pass\n")
        self.reviewer("a1", "Nothing to say.\n\nREVIEW: 0 blocking, 1 minor")
        self.stop()
        self.write("02-trd.md", "Edit")  # after the end: nobody records it

        self.session = "s2"
        self.journal("init", "--lang", "fr", "--mode", "update")
        self.journal("set", "lang=fr", "mode=update", "specs_dir=docs/specs")
        self.journal("chapter", "2")
        self.write("01-prd.md", "Edit")
        self.check("FAIL 01-prd.md: x\n1 problem(s)\n")
        self.reviewer("a2", "I could not read 05-data-model.md.")

        snapshot = self.snapshot()
        self.assertEqual((snapshot["state"]["status"], snapshot["state"]["mode"]), ("active", "update"))
        events = snapshot["events"]
        self.assertEqual([e["data"] for e in events if e["type"] == "run"], [{"mode": "update"}])
        expected = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()]
        self.assertTrue(all(event.pop("ts") for event in events + expected))
        self.assertEqual(events, expected)


if __name__ == "__main__":
    unittest.main()
