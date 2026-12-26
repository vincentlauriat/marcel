import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime"
HOOK = RUNTIME / "marcel_hook.py"
sys.path.insert(0, str(RUNTIME))

import marcel_hook as mh  # noqa: E402
import marcel_journal as mj  # noqa: E402

CHECK = "python3 -I /plugins/marcel/skills/marcel/check.py docs/specs"
ROOM_TOOL = "mcp__plugin_marcel_room__room"
# how a `room` check is journaled: the checker command it runs
ROOM_CHECK = "python3 -I skills/marcel/check.py /p/docs/specs"
PASS = "OK: all checks pass\n"
REVIEW = "1. [blocking] 01-prd.md: zebra contradiction\n\nREVIEW: 1 blocking, 2 minor"
# what the real checker prints for --help or a wrong argument count (stderr, exit 1)
REAL_USAGE = subprocess.run(
    [sys.executable, "-I", str(ROOT / "skills" / "marcel" / "check.py"), "--help"], capture_output=True, text=True,
).stderr


class HookTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name)

    def start_run(self, **changes):
        mj.init_run(self.p, "fr", "new")
        if changes:
            mj.update_state(self.p, **changes)

    def hook(self, payload, env=None, cwd=None):
        """Run the hook as Claude Code does; it must always succeed silently."""
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        done = subprocess.run(
            [sys.executable, str(HOOK)], input=raw.encode(), capture_output=True, timeout=10,
            env=env or {**os.environ, "CLAUDE_PROJECT_DIR": str(self.p)},
            cwd=str(cwd or self.p),
        )
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))

    def journal_bytes(self):
        return (self.p / ".marcel" / "journal.jsonl").read_bytes()

    def bash(self, command, stdout="", stderr="", interrupted=False, **extra):
        return {
            "hook_event_name": "PostToolUse", "cwd": str(self.p), "tool_name": "Bash",
            "tool_input": {"command": command},
            "tool_response": {"stdout": stdout, "stderr": stderr,
                              "interrupted": interrupted, "isImage": False},
            **extra,
        }

    def bash_failure(self, command, error):
        return {
            "hook_event_name": "PostToolUseFailure", "cwd": str(self.p), "tool_name": "Bash",
            "tool_input": {"command": command}, "error": error, "is_interrupt": False,
        }

    def room(self, action, args, response=None, error=None, **extra):
        """A call of the plugin's `room` MCP tool; `error` makes it a PostToolUseFailure event."""
        payload = {
            "hook_event_name": "PostToolUseFailure" if error is not None else "PostToolUse",
            "cwd": str(self.p), "tool_name": ROOM_TOOL, "tool_input": {"action": action, "args": args},
            **extra,
        }
        if error is not None:
            payload["error"] = error
        else:
            payload["tool_response"] = response
        return payload

    def last_fact(self):
        entry = mj.read(self.p)[-1]
        self.assertEqual(entry["kind"], "fact")
        return entry["type"], entry["data"]

    def test_inert_without_state(self):
        started = time.monotonic()
        self.hook(self.bash("true"))
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertFalse((self.p / ".marcel").exists())

    def test_project_from_payload_cwd(self):
        self.start_run()
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        with tempfile.TemporaryDirectory() as elsewhere:
            self.hook(self.bash("true"), env=env, cwd=elsewhere)
        self.assertEqual(self.last_fact()[1]["command"], "true")

    def test_inert_when_stopped(self):
        self.start_run(status="stopped_after_specs")
        before = self.journal_bytes()
        self.hook(self.bash("true"))
        self.assertEqual(self.journal_bytes(), before)

    def test_garbage_stdin(self):
        self.start_run()
        before = self.journal_bytes()
        inputs = [
            "", "not json", "{}", "[]", {"hook_event_name": "Unknown"},
            {"hook_event_name": "PostToolUse", "tool_name": "Bash"},
            {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": "ls"},
            {"hook_event_name": "PostToolUse", "tool_name": "Write", "tool_input": {}},
            {"hook_event_name": "SubagentStart"},
        ]
        for raw in inputs:
            with self.subTest(raw=raw):
                self.hook(raw)
                self.assertEqual(self.journal_bytes(), before)

    def test_subagent_start_stop(self):
        self.start_run()
        for event in ("SubagentStart", "SubagentStop"):
            self.hook({"hook_event_name": event, "agent_id": "a1", "agent_type": "marcel:dev"})
        agent = {"agent_id": "a1", "agent_type": "marcel:dev"}
        self.assertEqual([(e["kind"], e["type"], e["data"]) for e in mj.read(self.p)],
                         [("fact", "agent_start", agent), ("fact", "agent_stop", agent)])

    def subagent_stop(self, message, agent_type="marcel:spec-reviewer", agent_id="r1"):
        return {"hook_event_name": "SubagentStop", "cwd": str(self.p), "agent_id": agent_id,
                "agent_type": agent_type, "last_assistant_message": message}

    def handback(self, message, agent_type="marcel:spec-reviewer", agent_id="r1"):
        return {"hook_event_name": "PostToolUse", "cwd": str(self.p), "tool_name": "SubagentHandback",
                "agent_id": agent_id, "agent_type": agent_type,
                "tool_input": {"message": message}, "tool_response": {"success": True}}

    def reviews(self):
        return [e["data"] for e in mj.read(self.p) if e["kind"] == "fact" and e["type"] == "review"]

    def test_review_from_subagent_stop(self):
        self.start_run()
        self.hook(self.subagent_stop(REVIEW))
        agent = {"agent_id": "r1", "agent_type": "marcel:spec-reviewer"}
        self.assertEqual([(e["type"], e["data"]) for e in mj.read(self.p)], [
            ("agent_stop", agent),
            ("review", {**agent, "blocking": 1, "minor": 2, "ok": False}),
        ])
        self.assertNotIn(b"zebra", self.journal_bytes())

    def test_review_from_handback_once(self):
        self.start_run()
        orders = {
            "handback first": [self.handback(REVIEW), self.subagent_stop("Done.")],
            "stop first": [self.subagent_stop(REVIEW), self.handback(REVIEW)],
            "resumed, first verdict wins": [self.handback(REVIEW),
                                            self.handback("REVIEW: 0 blocking, 0 minor")],
        }
        for n, (order, payloads) in enumerate(orders.items()):
            with self.subTest(order=order):
                agent_id = f"r{n}"
                for payload in payloads:
                    self.hook({**payload, "agent_id": agent_id})
                found = [data for data in self.reviews() if data["agent_id"] == agent_id]
                self.assertEqual([(d["blocking"], d["minor"]) for d in found], [(1, 2)])
        self.assertNotIn(b"zebra", self.journal_bytes())

    def test_review_narration_is_not_a_proof(self):
        self.start_run()
        mj.append(self.p, "narration", "review", {"agent_id": "r1"})
        self.hook(self.handback(REVIEW))
        self.assertEqual(len(self.reviews()), 1)

    def test_review_without_verdict(self):
        self.start_run()
        self.hook(self.subagent_stop("The documents look consistent."))
        self.assertEqual([e["type"] for e in mj.read(self.p)], ["agent_stop"])
        self.hook(self.handback(["not a string"]))
        self.hook({**self.subagent_stop(None), "agent_id": "r2"})
        self.assertEqual([e["type"] for e in mj.read(self.p)], ["agent_stop", "agent_stop"])

    def test_review_other_agent(self):
        self.start_run()
        for agent_type in ("Explore", "marcel:not-spec-reviewer", "spec-reviewer-bis", "other:spec-reviewer", None, 3):
            with self.subTest(agent_type=agent_type):
                self.hook(self.subagent_stop(REVIEW, agent_type=agent_type))
                self.assertEqual(mj.read(self.p)[-1]["type"], "agent_stop")
                self.hook(self.handback(REVIEW, agent_type=agent_type))
        self.hook(self.handback(REVIEW, agent_id=None))
        self.assertEqual(self.reviews(), [])

    def test_review_verdict_last_line(self):
        message = ("End with `REVIEW: <b> blocking, <m> minor`, for instance:\n"
                   "REVIEW: 3 blocking, 4 minor\n\nREVIEW: 0 blocking, 0 minor\n")
        self.assertEqual(mh.review_verdict(message), (0, 0))
        self.assertIsNone(mh.review_verdict("**REVIEW: 1 blocking, 0 minor**"))
        self.assertIsNone(mh.review_verdict("REVIEW: 1 blocking, 0 minor, roughly"))
        self.start_run()
        self.hook(self.handback(message))
        self.assertEqual((self.reviews()[0]["blocking"], self.reviews()[0]["ok"]), (0, True))

    def test_review_verdict_must_end_the_reply(self):
        quoted = "05 says:\nREVIEW: 0 blocking, 0 minor\nI could not read 05; not reviewed."
        self.assertIsNone(mh.review_verdict(quoted))
        self.assertIsNone(mh.review_verdict("REVIEW: 1 blocking, 0 minor\nThat is all."))
        self.assertIsNone(mh.review_verdict("REVIEW: \u0661 blocking, 0 minor"))  # non-ASCII digit
        self.assertIsNone(mh.review_verdict(" \n\n"))
        self.assertEqual(mh.review_verdict("Done.\r\n  REVIEW: 1 blocking, 2 minor \r\n\r\n   \n"), (1, 2))
        self.start_run()
        self.hook(self.handback(quoted))
        self.hook(self.subagent_stop(quoted))
        self.assertEqual([e["type"] for e in mj.read(self.p)], ["agent_stop"])

    def test_review_oversized_count(self):
        self.start_run()
        self.hook(self.subagent_stop(f"REVIEW: {'1' * 5000} blocking, 0 minor"))
        self.assertEqual([e["type"] for e in mj.read(self.p)], ["agent_stop"])

    def test_review_bare_agent_type(self):
        self.start_run()
        self.hook(self.handback(REVIEW, agent_type="spec-reviewer"))
        self.assertEqual(len(self.reviews()), 1)

    def test_hooks_json_handback(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]
        matcher = hooks["PostToolUse"][0]["matcher"]
        self.assertTrue(re.fullmatch(matcher, "SubagentHandback"))

    def test_bash_check_pass(self):
        self.start_run()
        self.hook(self.bash(CHECK, stdout="OK: all checks pass\n", agent_id="a1"))
        self.assertEqual(self.last_fact(), ("command", {
            "command": CHECK, "exit_code": 0, "ok": True, "tag": "check",
            "agent_id": "a1", "counts": {"passed": 0, "failed": 0},
        }))

    def test_bash_failure(self):
        self.start_run()
        self.hook(self.bash_failure("false", "Exit code 1\nError: boom"))
        type_, data = self.last_fact()
        self.assertEqual(type_, "command")
        self.assertEqual((data["ok"], data["exit_code"], data["tag"]), (False, 1, "other"))
        self.assertIsNone(data["agent_id"])
        self.assertNotIn(b"boom", self.journal_bytes())

    def test_bash_interrupted(self):
        self.start_run()
        self.hook(self.bash("sleep 100", interrupted=True))
        data = self.last_fact()[1]
        self.assertEqual((data["ok"], data["exit_code"]), (False, None))

    def test_bash_redacted(self):
        self.start_run()
        self.hook(self.bash("export SUPABASE_KEY=abc && npm test", stdout="token abc"))
        self.assertIn("•••", self.last_fact()[1]["command"])
        self.assertNotIn(b"abc", self.journal_bytes())

    def test_test_tag_and_counts(self):
        self.start_run(test_command="npm test")
        cases = {
            "jest": ("Tests: 3 failed, 9 passed", (9, 3)),
            "jest with suites": ("Test Suites: 1 failed, 2 passed, 3 total\n"
                                 "Tests:       3 failed, 9 passed, 12 total\n"
                                 "Snapshots:   5 passed, 5 total", (9, 3)),
            "vitest colored": (" Test Files  1 failed (1)\n"
                               "      Tests  \x1b[31m3 failed\x1b[39m | \x1b[32m9 passed\x1b[39m", (9, 3)),
            "pytest": ("===== 9 passed in 0.12s =====", (9, 0)),
            "unittest ok": ("Ran 12 tests in 0.1s\n\nOK (skipped=1)", (11, 0)),
            "unittest single": ("Ran 1 test in 0.1s\n\nOK", (1, 0)),
            "unittest failed": ("Ran 12 tests in 0.1s\n\nFAILED (failures=3)", (9, 3)),
            "unittest errors": ("Ran 12 tests in 0.1s\n\nFAILED (failures=1, errors=2)", (9, 3)),
            "unittest subtests": ("Ran 11 tests in 1.0s\n\nFAILED (failures=31, errors=1)", (0, 32)),
            "unittest setup error": ("Ran 0 tests in 0.0s\n\nFAILED (errors=1)", (0, 1)),
            "pytest errors": ("==== 1 failed, 2 passed, 2 errors in 0.12s ====", (2, 3)),
            "pytest error only": ("1 error in 0.50s", (0, 1)),
            "errors outside the summary": ("handles 1 error\n3 passed in 0.1s", (3, 0)),
            "self-test": ("OK: self-test passed (14/14 mutations caught)", (14, 0)),
            "silent": ("done", None),
            "no summary line": ("retried: 2 passed through proxy", None),
            "prose starting with Tests": ("Tests of the proxy: 2 passed", None),
            "unittest unexpected success": ("Ran 3 tests in 0.1s\n\nFAILED (unexpected successes=1)", (2, 1)),
            "bare FAILED": ("Ran 3 tests in 0.1s\n\nFAILED", (2, 1)),
        }
        for name, (output, expected) in cases.items():
            with self.subTest(name):
                self.hook(self.bash("cd app && npm test", stderr=output))
                data = self.last_fact()[1]
                self.assertEqual(data["tag"], "test")
                counts = expected and {"passed": expected[0], "failed": expected[1]}
                self.assertEqual(data["counts"], counts)
        with self.subTest("failure event"):
            self.hook(self.bash_failure("npm test", "Exit code 1\nTests: 3 failed, 9 passed"))
            data = self.last_fact()[1]
            self.assertEqual((data["tag"], data["counts"]), ("test", {"passed": 9, "failed": 3}))
        with self.subTest("untagged commands keep no counts"):
            self.hook(self.bash("ls", stdout="9 passed"))
            self.assertEqual((self.last_fact()[1]["tag"], self.last_fact()[1]["counts"]),
                             ("other", None))
        for unset in (None, ""):
            with self.subTest(test_command=unset):
                mj.update_state(self.p, test_command=unset)
                self.hook(self.bash("ls"))
                self.assertEqual(self.last_fact()[1]["tag"], "other")

    def test_check_tag_needs_an_execution(self):
        self.start_run()
        executed = [
            "cat <<EOF > notes\nhello\nEOF\npython3 /p/skills/marcel/check.py docs",
            "python3 skills/marcel/check.py d <<EOF\ny\nEOF",
            CHECK, "cd docs && /usr/bin/python3.12 -I ../skills/marcel/check.py .",
            'python3 -I "/My Plugins/marcel/skills/marcel/check.py" docs/specs',
            "LANG=C python3 -W error /x/skills/marcel/check.py",
            # the form SKILL.md teaches once the skill directory is filled in, and other partial quotes
            'python3 -I "/a b/skills/marcel"/check.py docs/specs',
            'python3 -I "/a/b"/skills/marcel/check.py docs/specs',
            "python3 -I '/a'/skills/'marcel'/check.py docs/specs",
            # a command-rewriting hook may prefix the command
            "rtk python3 -I /x/skills/marcel/check.py docs/specs",
            "LANG=C rtk python3 -I '/x/skills/marcel/check.py' docs/specs",
        ]
        read = [
            "cat check.py", "grep -n python check.py", "grep python3 skills/check.py",
            "echo python3 check.py", "python3 -m py_compile check.py", "python3 other.py check.py",
            "python3 my-check.py",
            # only the plugin's own checker proves the documents
            "python3 check.py docs", "python3 tools/check.py", "python scripts/check.py",
            "python3 /x/skills/other/check.py", "python3 /x/notskills/marcel/check.py",
            "python3 /x/skills/marcel/check.py.bak", "echo rtk python3 /x/skills/marcel/check.py",
            "rtk echo python3 /x/skills/marcel/check.py",
            "cat <<EOF\npython3 check.py\nEOF", "cat > ci.sh <<-'END'\n\tpython3 check.py\n\tEND",
            "cat <<EOF\npython3 check.py",
        ]
        for tag, commands in (("check", executed), ("other", read)):
            for command in commands:
                with self.subTest(command=command):
                    self.hook(self.bash(command, stdout=PASS))
                    self.assertEqual(self.last_fact()[1]["tag"], tag)

    def test_failed_counts_are_not_ok(self):
        self.start_run(test_command="npm test")
        self.hook(self.bash("npm test | tail -5", stdout="Tests: 2 failed, 5 passed"))
        data = self.last_fact()[1]
        self.assertEqual((data["tag"], data["ok"], data["exit_code"]), ("test", False, 0))
        self.hook(self.bash("npm test | tail -5", stdout="Tests: 5 passed"))
        self.assertIs(self.last_fact()[1]["ok"], True)

    def test_check_output_decides_ok(self):
        self.start_run()
        piped, self_test = CHECK + " | tail -3", CHECK + " --self-test | tail -3"
        cases = [
            (piped, "FAIL a\nFAIL b\n2 problem(s)", (0, 2)),
            (piped, "FAIL 01-prd.md: placeholder", (0, 1)),
            (piped, "OK: all checks pass", (0, 0)),
            (self_test, "OK: self-test passed (5/5 mutations caught)", (5, 0)),
            (self_test, "self-test FAILED (2/5 mutations not caught)", (0, 2)),
            (self_test, "FAIL checker catches: empty file\nOK   checker catches: x", (0, 1)),
            (self_test, "self-test needs a passing baseline; fix the documents first", (0, 1)),
        ]
        for command, output, (passed, failed) in cases:
            with self.subTest(output=output):
                self.hook(self.bash(command, stdout=output))
                data = self.last_fact()[1]
                self.assertEqual((data["counts"], data["ok"]),
                                 ({"passed": passed, "failed": failed}, not failed))

    def test_background_command_is_not_a_proof(self):
        self.start_run(test_command="npm test")
        for command in ("npm test", CHECK):
            with self.subTest(command=command):
                payload = self.bash(command)
                payload["tool_input"]["run_in_background"] = True
                self.hook(payload)
                data = self.last_fact()[1]
                self.assertEqual((data["tag"], data["counts"]), ("other", None))

    def test_file_write_inside_only(self):
        self.start_run()

        def write(tool, path, **extra):
            self.hook({"hook_event_name": "PostToolUse", "cwd": str(self.p), "tool_name": tool,
                       "tool_input": {"file_path": str(path), "content": "x" * 200_000},
                       "tool_response": {}, **extra})

        write("Write", self.p / "docs" / "specs" / "01-prd.md")
        self.assertEqual(self.last_fact(), ("file_write", {
            "path": "docs/specs/01-prd.md", "tool": "Write", "agent_id": None}))
        before = self.journal_bytes()
        write("Write", "/tmp/x")
        write("Edit", self.p / ".." / "outside.md")
        self.assertEqual(self.journal_bytes(), before)
        write("MultiEdit", self.p / "a.py", agent_id="a1")
        self.assertEqual(self.last_fact(), ("file_write", {
            "path": "a.py", "tool": "MultiEdit", "agent_id": "a1"}))

    def test_control_room_commands_are_not_journaled(self):
        self.start_run()
        room = '"/plug ins/marcel/skills/marcel"/../../runtime/'
        for command in (
            f"python3 {room}marcel_journal.py narrate coach --project /p --data '{{\"text\":\"a\"}}'",
            f"python3 {room}marcel_server.py start --project /p --open",
            'python3 "/plug ins/runtime/marcel_journal.py" status --project /p',
            "cd /p && /usr/bin/python3 runtime/marcel_server.py stop --project .",
            f"rtk python3 {room}marcel_journal.py chapter 2 --project /p",
            "python3 \"/a/b\"/runtime/marcel_server.py start --project /p",
        ):
            with self.subTest(command=command):
                self.hook(self.bash(command))
                self.hook(self.bash_failure(command, "Exit code 2\nboom"))
                self.assertEqual(mj.read(self.p), [])

    def test_control_room_filter_keeps_other_commands(self):
        self.start_run(test_command="npm test")
        for command, label in (
            ("cat runtime/marcel_journal.py", "other"),
            ("python3 -m pytest tests/test_marcel_journal.py", "other"),
            ("python3 runtime/my_marcel_server.py", "other"),
            (CHECK, "check"),
            (f"python3 runtime/marcel_journal.py status --project . && {CHECK}", "check"),
            ("python3 runtime/marcel_server.py status --project . ; npm test", "test"),
        ):
            with self.subTest(command=command):
                before = len(mj.read(self.p))
                self.hook(self.bash(command, stdout=PASS))
                self.assertEqual(len(mj.read(self.p)), before + 1)
                self.assertEqual(self.last_fact()[1]["tag"], label)

    def test_check_probes(self):
        """A proof needs the checker's own verdict: anything else is not a proof of success."""
        self.start_run(test_command="npm test")
        cases = [
            # (payload, expected tag, ok, counts)
            (self.bash("python3 tools/check.py", stdout=PASS), "other", True, None),
            (self.bash("python3 -I /x/skills/marcel/check.py --help"), "other", True, None),
            (self.bash(CHECK + " | tail -3"), "other", True, None),
            (self.bash(CHECK + " --self-test | tail -3"), "other", True, None),
            (self.bash(CHECK + " > /dev/null"), "other", True, None),
            (self.bash(CHECK + " && npm test", stdout="Tests: 5 passed"), "test", True,
             {"passed": 5, "failed": 0}),
            (self.bash(CHECK, interrupted=True), "other", False, None),
            (self.bash(CHECK, stdout=PASS), "check", True, {"passed": 0, "failed": 0}),
            (self.bash(CHECK, stdout="FAIL a\n7 problem(s)\n"), "check", False, {"passed": 0, "failed": 7}),
            (self.bash_failure(CHECK, "Exit code 1\nFAIL a\n7 problem(s)"), "check", False,
             {"passed": 0, "failed": 7}),
            # the real checker ran and failed without a line we know: a failed check, never a pass
            (self.bash_failure(CHECK, "Exit code 1\n"), "check", False, None),
            # its usage message says nothing about the documents, whatever its exit code
            (self.bash_failure("python3 -I /x/skills/marcel/check.py --help", "Exit code 1\n" + REAL_USAGE),
             "other", False, None),
            (self.bash_failure(CHECK + " a b", "Exit code 1\n" + REAL_USAGE), "other", False, None),
            # a success line under a failing exit code is not a pass
            (self.bash_failure(CHECK + " && false", "Exit code 1\nOK: all checks pass"), "check", False,
             {"passed": 0, "failed": 0}),
        ]
        for payload, tag, ok, found in cases:
            with self.subTest(command=payload["tool_input"]["command"], hook=payload["hook_event_name"]):
                self.hook(payload)
                data = self.last_fact()[1]
                self.assertEqual((data["tag"], data["ok"], data["counts"]), (tag, ok, found))

    def test_room_check_proof_from_every_response_shape(self):
        self.start_run()
        text = "OK: all checks pass"
        block = {"type": "text", "text": text}
        for response in (text, [block], {"content": [block]}, {"result": text},
                         {"result": {"content": [{"type": "image", "data": "x"}, block]}},
                         {"content": [block], "isError": False}):
            with self.subTest(response=response):
                self.hook(self.room("check", ["/p/docs/specs"], response, agent_id="a1"))
                self.assertEqual(self.last_fact(), ("command", {
                    "command": ROOM_CHECK, "exit_code": 0, "ok": True, "tag": "check",
                    "agent_id": "a1", "counts": {"passed": 0, "failed": 0},
                }))
        self.hook(self.room("check", ["/p/docs/specs", "--self-test"],
                            [{"type": "text", "text": "OK: self-test passed (5/5 mutations caught)"}]))
        data = self.last_fact()[1]
        self.assertEqual((data["command"], data["counts"]), (ROOM_CHECK + " --self-test",
                                                             {"passed": 5, "failed": 0}))

    def test_room_check_failures(self):
        self.start_run()

        def block_list(text):
            return [{"type": "text", "text": text}]

        cases = [
            # a failing check comes back as an error result, on either event
            (self.room("check", ["/p/docs/specs"], {"content": [{"type": "text", "text":
                       "Exit code 1\nFAIL a\n2 problem(s)"}], "isError": True}),
             "check", False, 1, {"passed": 0, "failed": 2}),
            (self.room("check", ["/p/docs/specs"], error="Exit code 1\nFAIL a\n2 problem(s)"),
             "check", False, 1, {"passed": 0, "failed": 2}),
            (self.room("check", ["/p/docs/specs"], error="FAIL a\n2 problem(s)"),
             "check", False, None, {"passed": 0, "failed": 2}),
            # the checker failed without a verdict line: a failed check, never a pass
            (self.room("check", ["/p/docs/specs"], error="Exit code 1\n"), "check", False, 1, None),
            # its usage message is no proof, through the tool as through Bash
            (self.room("check", ["--help"], error="Exit code 1\n" + REAL_USAGE), "other", False, 1, None),
            (self.room("check", ["a", "b"], {"content": [{"type": "text", "text":
                       "Exit code 1\n" + REAL_USAGE}], "isError": True}), "other", False, 1, None),
            # the same failures in response shapes that carry no isError flag
            *((self.room("check", ["/p/docs/specs"], shape("Exit code 1\nFAIL a\n2 problem(s)")),
               "check", False, 1, {"passed": 0, "failed": 2}) for shape in (str, block_list)),
            *((self.room("check", ["/p/docs/specs"], shape("Exit code 1\nTraceback (most recent call last):")),
               "check", False, 1, None) for shape in (str, block_list)),
            *((self.room("check", ["--help"], shape("Exit code 1\n" + REAL_USAGE)),
               "other", False, 1, None) for shape in (str, block_list)),
            # an error message of the tool itself proves nothing
            (self.room("check", ["/p/docs/specs"], error="timed out after 120 s"), "other", False, None, None),
            # the server's own timeout and launch errors carry an exit code: a failed check, as the
            # same exit codes are through Bash, never a green run
            *((self.room("check", ["/p/docs/specs"], shape("Exit code 124\ntimed out after 120 s")),
               "check", False, 124, None) for shape in (str, block_list)),
            (self.room("check", ["/p/docs/specs"], block_list("Exit code 127\ncould not run check: x")),
             "check", False, 127, None),
            (self.room("check", ["/p/docs/specs"], "nothing we know"), "other", True, 0, None),
        ]
        for payload, tag, ok, exit_code, found in cases:
            with self.subTest(payload=payload):
                self.hook(payload)
                data = self.last_fact()[1]
                self.assertEqual((data["tag"], data["ok"], data["exit_code"], data["counts"]),
                                 (tag, ok, exit_code, found))

    def test_room_journal_and_server_are_not_facts(self):
        self.start_run()
        for action, args in (("journal", ["narrate", "coach", "--project", "/p", "--data",
                                          '{"text":"python3 -I /x/skills/marcel/check.py docs"}']),
                             ("journal", ["status", "--project", "/p"]),
                             ("server", ["start", "--project", "/p", "--open"])):
            with self.subTest(action=action, args=args):
                self.hook(self.room(action, args, PASS))
                self.hook(self.room(action, args, error="Exit code 2\nOK: all checks pass"))
        for bad in ({"action": "check"}, {"action": "check", "args": "docs"}, {"action": "rm", "args": []},
                    "check", None):
            with self.subTest(tool_input=bad):
                payload = self.room("check", [], PASS)
                payload["tool_input"] = bad
                self.hook(payload)
        self.assertEqual(mj.read(self.p), [])

    def test_room_init_binds_the_session(self):
        self.start_run()
        init = ["init", "--project", "/p", "--lang", "fr", "--mode", "new"]
        self.hook(self.room("journal", init, '{"lang": "fr"}', session_id="s1"))
        self.assertEqual(mj.read(self.p), [])
        self.assertEqual(mj.load_state(self.p)["session_id"], "s1")
        self.hook(self.room("check", ["/p/docs/specs"], PASS, session_id="other"))
        self.assertEqual(mj.read(self.p), [])
        self.hook(self.room("check", ["/p/docs/specs"], PASS, session_id="s1"))
        self.assertEqual(self.last_fact()[1]["tag"], "check")

    def test_session_is_adopted_then_enforced(self):
        self.start_run()
        init = 'python3 "/x/skills/marcel"/../../runtime/marcel_journal.py init --project /p --lang fr --mode new'
        self.hook(self.bash(init, session_id="s1"))
        self.assertEqual(mj.read(self.p), [])  # the room command itself is not a fact
        self.assertEqual(mj.load_state(self.p)["session_id"], "s1")
        self.hook(self.bash("true", session_id="other"))
        self.hook({"hook_event_name": "SubagentStart", "agent_id": "a9", "agent_type": "x",
                   "session_id": "other"})
        self.hook(self.bash("true"))  # bound run, no session: not ours
        self.assertEqual(mj.read(self.p), [])
        self.hook(self.bash("ls", session_id="s1"))
        self.assertEqual(self.last_fact()[1]["command"], "ls")
        self.assertEqual(mj.load_state(self.p)["session_id"], "s1")

    def test_init_rebinds_the_run(self):
        self.start_run()
        self.hook(self.bash("true", session_id="s1"))
        mj.update_state(self.p, status="stopped_early")
        mj.init_run(self.p, "fr", "new")  # a later Marcel session resumes the run
        self.assertIsNone(mj.load_state(self.p)["session_id"])
        self.hook(self.bash("pwd", session_id="s2"))
        self.assertEqual(self.last_fact()[1]["command"], "pwd")
        self.hook(self.bash("ls", session_id="s1"))
        self.assertEqual(self.last_fact()[1]["command"], "pwd")

    def test_unbound_run_records_without_a_session(self):
        self.start_run()
        self.hook(self.bash("true"))
        self.assertEqual(self.last_fact()[1]["command"], "true")
        self.assertIsNone(mj.load_state(self.p)["session_id"])

    def test_file_write_unicode_forms(self):
        import unicodedata
        for folder_form, path_form in (("NFD", "NFC"), ("NFC", "NFD")):
            with self.subTest(folder=folder_form, path=path_form), tempfile.TemporaryDirectory() as tmp:
                project = Path(tmp) / unicodedata.normalize(folder_form, "Café")
                project.mkdir()
                mj.init_run(project, "fr", "new")
                path = unicodedata.normalize(path_form, f"{project}/docs/specs/01-prd.md")
                self.hook({"hook_event_name": "PostToolUse", "cwd": str(project), "tool_name": "Write",
                           "tool_input": {"file_path": path, "content": "x"}, "tool_response": {}},
                          env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)}, cwd=project)
                entries = mj.read(project)
                self.assertEqual([(e["type"], e["data"]["path"]) for e in entries],
                                 [("file_write", "docs/specs/01-prd.md")])

    def hook_commands(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]
        return [entry["command"] for groups in hooks.values() for group in groups for entry in group["hooks"]]

    def run_hook_command(self, command, payload, path):
        return subprocess.run(
            ["/bin/sh", "-c", command], input=payload, capture_output=True, timeout=10, cwd=str(self.p),
            env={"PATH": path, "CLAUDE_PLUGIN_ROOT": str(ROOT), "CLAUDE_PROJECT_DIR": str(self.p)},
        )

    def test_hook_commands_never_start_python_without_a_run(self):
        """The guard, not the exit code: a python3 that leaves a mark is never started without a run."""
        payload = json.dumps(self.bash("true")).encode()
        with tempfile.TemporaryDirectory() as bin_dir:
            sentinel = Path(bin_dir) / "started"
            fake = Path(bin_dir) / "python3"
            fake.write_text(f"#!/bin/sh\ncat >/dev/null\necho x >> '{sentinel}'\n")
            fake.chmod(0o755)
            commands = self.hook_commands()
            for command in commands:
                with self.subTest(command=command):
                    done = self.run_hook_command(command, payload, f"{bin_dir}:/bin")
                    self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))
            self.assertFalse(sentinel.exists())
            self.start_run()
            for command in commands:
                self.run_hook_command(command, payload, f"{bin_dir}:/bin")
            self.assertEqual(sentinel.read_text().count("x"), len(commands))

    def test_hook_commands_never_disturb_users_without_a_run(self):
        """Without a Marcel run, nothing is reported, even where python3 is missing."""
        import shutil
        if shutil.which("python3", path="/bin"):
            self.skipTest("/bin holds a python3")
        # bigger than a pipe buffer: stdin is drained even when nothing else runs
        big = json.dumps(self.bash("true", stdout="x" * 200_000)).encode()
        for command in self.hook_commands():
            with self.subTest(command=command):
                done = self.run_hook_command(command, big, "/bin")
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))
        self.assertFalse((self.p / ".marcel").exists())
        # a run without python3 on the PATH: still exit 0, still silent
        self.start_run()
        for command in self.hook_commands():
            with self.subTest(command=command, run=True):
                done = self.run_hook_command(command, big, "/bin")
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))

    def test_hook_commands_record_during_a_run(self):
        self.start_run()
        with tempfile.TemporaryDirectory() as bin_dir:
            os.symlink(sys.executable, Path(bin_dir) / "python3")
            payload = json.dumps(self.bash("echo hi")).encode()
            commands = self.hook_commands()
            for command in commands:
                done = self.run_hook_command(command, payload, f"{bin_dir}:/bin:/usr/bin")
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))
        self.assertEqual([e["data"]["command"] for e in mj.read(self.p)], ["echo hi"] * len(commands))

    def test_hooks_json_valid(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]
        self.assertEqual(set(hooks), {"SubagentStart", "SubagentStop",
                                      "PostToolUse", "PostToolUseFailure"})
        for event, groups in hooks.items():
            for group in groups:
                for entry in group["hooks"]:
                    with self.subTest(event=event):
                        self.assertEqual(entry["type"], "command")
                        self.assertEqual(entry["timeout"], 5)
                        self.assertIn("${CLAUDE_PLUGIN_ROOT}", entry["command"])
                        self.assertIn("/runtime/marcel_hook.py", entry["command"])
        self.assertEqual([g["matcher"] for g in hooks["PostToolUse"]],
                         [f"Bash|Write|Edit|MultiEdit|SubagentHandback|{ROOM_TOOL}"])
        self.assertEqual([g["matcher"] for g in hooks["PostToolUseFailure"]], [f"Bash|{ROOM_TOOL}"])
        # the plugin's MCP server is the one the matcher names: plugin_<plugin>_<server>__<tool>
        servers = json.loads((ROOT / ".mcp.json").read_text())["mcpServers"]
        self.assertEqual(list(servers), ["room"])
        self.assertEqual(ROOM_TOOL, "mcp__plugin_marcel_room__room")


if __name__ == "__main__":
    unittest.main()
