import json
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / "skills" / "marcel"
SKILL = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
sys.path.insert(0, str(ROOT / "runtime"))
sys.path.insert(0, str(SKILL_DIR))
TEMPLATES = (SKILL_DIR / "templates.md").read_text(encoding="utf-8")

import check  # noqa: E402
import marcel_hook  # noqa: E402
import marcel_journal  # noqa: E402
import marcel_mcp  # noqa: E402
import marcel_server  # noqa: E402

PARSERS = {"marcel_journal.py": marcel_journal.build_parser, "marcel_server.py": marcel_server.build_parser}
SCRIPT_OF = {"journal": "marcel_journal.py", "server": "marcel_server.py"}
ROOM_TOOL = "mcp__plugin_marcel_room__room"
# Claude Desktop's own tools: open a page in its browser panel, bring that panel forward
PANEL_TOOLS = ["mcp__Claude_Browser__preview_start", "mcp__ccd_view__show_pane"]
# the data keys of each narration (room/model.js; `reason` is only journaled)
DATA_KEYS = {
    "round": {"n", "title", "summary"}, "coach": {"text"}, "decision": {"question"},
    "doc": {"file", "title"}, "stop": {"reason"},
}


SKILL_VAR = "${CLAUDE_SKILL_DIR}"  # substituted by Claude Code in the body and in allowed-tools alike


def allowed_tools():
    """The allowed-tools rules of the frontmatter, a YAML list of single-quoted strings."""
    front = SKILL.split("---\n")[1]
    block = re.search(r"(?m)^allowed-tools:\n((?:  - .*\n)+)", front)
    assert block, "allowed-tools must be a YAML list"
    return [re.fullmatch(r"  - '(.*)'", line)[1] for line in block[1].splitlines()]


def rule_matches(rule: str, command: str) -> bool:
    """Bash(...) rule semantics of Claude Code: `*` matches any text; a trailing ` *` also the bare command."""
    bash = re.fullmatch(r"Bash\((.*)\)", rule)
    if not bash:
        return False  # a tool rule (the MCP tool) never allows a Bash command
    pattern = bash[1]
    regex = re.escape(pattern).replace(r"\*", ".*")
    if pattern.endswith(" *"):
        regex = regex[: -len(r"\ .*")] + r"(?: .*)?"
    return re.fullmatch(regex, command, re.S) is not None


def section(title):
    """Body of an H2 section of SKILL.md."""
    return SKILL.split(f"\n## {title}\n")[1].split("\n## ")[0]


def room_calls(text=SKILL):
    """(action, args) of every `room` tool call of the json code blocks, one call per line."""
    blocks = re.findall(r"^```json\n(.*?)^```", text, re.M | re.S)
    calls = [json.loads(line) for line in "".join(blocks).splitlines()]
    for call in calls:
        assert set(call) == {"action", "args"}, call
    return [(call["action"], call["args"]) for call in calls]


def fallback_commands():
    """The Bash command of each action, from the fallback table of the Control room section."""
    return dict(re.findall(r"(?m)^\| `(\w+)` \| `(python3 [^`]*)` \|$", SKILL))


def prescribed_commands():
    """Every Bash command SKILL.md may have Claude run with the skill's scripts: the fallback of each
    `room` call, as the table builds it, and the commands written out in full."""
    fallback = fallback_commands()
    derived = [f"{fallback[action]} {shlex.join(args)}" for action, args in room_calls()]
    inline = re.findall(r"`(python3 [^`]*" + re.escape(SKILL_VAR) + r"[^`]*)`", SKILL)
    return derived + [command for command in inline if command not in fallback.values()]


def control_room_commands():
    """(script, argv) of every runtime call of the Control room code blocks, placeholders filled."""
    section = SKILL.split("\n## Control room\n")[1].split("\n## ")[0]
    return [(SCRIPT_OF[action], [a.replace("<project>", "/tmp/a project") for a in args])
            for action, args in room_calls(section)]


class SkillWiringTest(unittest.TestCase):
    def test_control_room_section(self):
        self.assertRegex(SKILL, r"(?m)^## Control room$")

    def test_mentions_the_calls(self):
        made = {(script, " ".join(argv[:2])) for script, argv in control_room_commands()}
        for script, needle in (("marcel_journal.py", "init --project"), ("marcel_server.py", "start --project"),
                               ("marcel_journal.py", "narrate round"), ("marcel_journal.py", "narrate doc"),
                               ("marcel_journal.py", "chapter 2"),
                               ("marcel_journal.py", "set status=stopped_after_specs")):
            with self.subTest(needle=needle):
                self.assertIn((script, needle), made)

    def test_room_calls_match_the_tool(self):
        """Every call SKILL.md prescribes is one the server accepts, under the name the hook watches."""
        actions = set(marcel_mcp.TOOL["inputSchema"]["properties"]["action"]["enum"])
        calls = room_calls()
        self.assertEqual({action for action, _ in calls}, actions)
        for action, args in calls:
            with self.subTest(action=action, args=args):
                self.assertTrue(all(isinstance(a, str) for a in args))
        self.assertEqual(set(fallback_commands()), actions)
        self.assertEqual(marcel_hook.ROOM_TOOL, ROOM_TOOL)
        self.assertEqual(f"mcp__plugin_marcel_{next(iter(json.loads((ROOT / '.mcp.json').read_text())['mcpServers']))}"
                         f"__{marcel_mcp.TOOL['name']}", ROOM_TOOL)
        self.assertIn(f"select:{ROOM_TOOL}", SKILL)  # a deferred tool is loaded, not taken as absent

    def test_checks_go_through_the_tool(self):
        checks = [args for action, args in room_calls() if action == "check"]
        self.assertEqual(checks, [["<output-folder>"], ["<output-folder>", "--self-test"]])

    def test_runtime_paths_exist(self):
        paths = set(re.findall(r"(?:\.\./)*runtime/\w+\.py", SKILL))
        self.assertEqual(len(paths), 2, paths)
        for path in paths:
            with self.subTest(path=path):
                self.assertTrue((SKILL_DIR / path).is_file(), path)

    def test_commands_parse_with_the_real_parsers(self):
        narrated = set()
        for script, argv in control_room_commands():
            with self.subTest(script=script, argv=argv):
                args = PARSERS[script]().parse_args(argv)  # exits on an unknown flag or command
                if args.command == "narrate":
                    narrated.add(args.type)
                    self.assertIsInstance(args.data, dict)
                    self.assertEqual(set(args.data), DATA_KEYS[args.type])
        self.assertEqual(narrated, set(DATA_KEYS))

    def test_start_always_refreshes_the_settings(self):
        first = [argv for _, argv in control_room_commands()[:4]]
        self.assertEqual([argv[0] for argv in first], ["init", "set", "chapter", "start"])
        self.assertEqual({a.partition("=")[0] for a in first[1] if "=" in a}, {"lang", "mode", "specs_dir"})

    def test_the_page_opens_in_the_desktop_panel_or_else_in_the_browser(self):
        # the first start opens nothing: the page must not land unseen in a browser behind the Desktop app
        starts = [argv for _, argv in control_room_commands() if argv[0] == "start"]
        self.assertEqual(["--open" in argv for argv in starts], [False, True, False])
        room = section("Control room")
        show = room[room.index("**Show the page**"):room.index("**Narrate**")]
        for needle in (*(f"`{tool}`" for tool in PANEL_TOOLS), '{"url": "<url>"}', '{"pane": "preview"}', '"--open"',
                       "Never both"):
            with self.subTest(needle=needle):
                self.assertIn(needle, show)
        only = next(line for line in SKILL.splitlines() if line.startswith("**Only these commands.**"))
        self.assertIn("*Show the page*", only)

    def test_allowed_tools_cover_every_prescribed_command(self):
        rules, commands = allowed_tools(), prescribed_commands()
        self.assertGreaterEqual(len(commands), 16)
        self.assertNotIn("<skill-dir>", SKILL)
        for command in commands:
            with self.subTest(command=command):
                self.assertTrue(any(rule_matches(rule, command) for rule in rules))
        for needle in ("set status=stopped_early", "--self-test", "marcel_server.py stop"):
            self.assertTrue(any(needle in command for command in commands), needle)

    def test_allowed_tools_stay_narrow(self):
        rules = allowed_tools()
        self.assertEqual(rules, [
            ROOM_TOOL,
            *PANEL_TOOLS,
            f'Bash(python3 "{SKILL_VAR}"/../../runtime/marcel_journal.py *)',
            f'Bash(python3 "{SKILL_VAR}"/../../runtime/marcel_server.py *)',
            f'Bash(python3 -I "{SKILL_VAR}"/check.py *)',
        ])
        for rule in rules[1 + len(PANEL_TOOLS):]:
            self.assertEqual(rule.count("*"), 1, rule)  # only the trailing wildcard
            self.assertTrue(rule.endswith(" *)"), rule)
        for command in ("python3 -c 'import os'", "python3 /tmp/marcel_journal.py init",
                        f'python3 "{SKILL_VAR}"/../../runtime/other.py x', "rm -rf /",
                        f'python3 "{SKILL_VAR}"/check.py docs', f'python3 -I "{SKILL_VAR}"/check.pyx'):
            with self.subTest(command=command):
                self.assertFalse(any(rule_matches(rule, command) for rule in rules))

    def test_review_step(self):
        self.assertEqual(re.findall(r'subagent_type: "([^"]+)"', SKILL), ["marcel:spec-reviewer"])
        review = section("Review")
        for needle in ('subagent_type: "marcel:spec-reviewer"', "one review per run", "cannot be launched",
                       "never review your own documents", "templates.md", "REVIEW:"):
            with self.subTest(needle=needle):
                self.assertIn(needle, review)
        order = [SKILL.index(f"\n## {t}\n") for t in ("Verification (before announcing done)", "Review", "Closing report")]
        self.assertEqual(order, sorted(order))

    def test_the_templates_are_read_inside_the_project(self):
        # reading the plugin's own folder makes Claude Code ask the user; the project's copy does not
        for text in (section("Overview"), section("Review")):
            self.assertIn("`<project>/.marcel/templates.md`", text)
        self.assertIn("only when that copy is missing", section("Overview"))

    def test_the_run_ends_without_python(self):
        room = section("Control room")
        self.assertIn("known to be missing", room)
        self.assertIn("installer", room)
        verification = section("Verification (before announcing done)")
        for needle in ("cannot run", "were not checked", "*Review*", "*Closing report*"):
            with self.subTest(needle=needle):
                self.assertIn(needle, verification)
        self.assertNotIn("never optional", SKILL)

    def test_update_mode_ends_with_the_closing_report(self):
        step = next(line for line in section("Update mode").splitlines() if line.startswith("5. "))
        self.assertIn("*Closing report*", step)

    def test_the_skill_names_the_marks_as_the_page_does(self):
        strings = (ROOT / "room" / "i18n.js").read_text(encoding="utf-8")
        label = re.search(r'"doc\.review\.revised": "([^"]+)"', strings)[1]
        self.assertIn(f'"{label}"', section("Review"))

    def test_feature_ids_are_never_reused_nor_confused(self):
        removed = next(line for line in SKILL.splitlines() if "**Removed feature**" in line)
        self.assertRegex(removed, r"\*Out of scope\* line .*without parentheses")
        self.assertIn("`F5 key`", TEMPLATES)

    def test_only_commands_allows_reviewer(self):
        paragraph = next(line for line in SKILL.splitlines() if line.startswith("**Only these commands.**"))
        self.assertIn("one exception", paragraph)
        self.assertIn("marcel:spec-reviewer", paragraph)
        self.assertIn("exploration subagent", paragraph)

    def test_checker_list_matches(self):
        run = subprocess.run([sys.executable, "-I", str(SKILL_DIR / "check.py"),
                              str(ROOT / "tests" / "fixtures" / "specs_book"), "--self-test"],
                             capture_output=True, text=True, check=True)
        labels = re.findall(r"checker catches: (.+)", run.stdout)
        self.assertEqual(len(labels), 10)
        verification = section("Verification (before announcing done)")
        for label in labels:
            with self.subTest(label=label):
                self.assertIn(label, verification)

    def test_templates_book(self):
        for needle in ("| feature | ID | user benefit | priority |",
                       "| feature | ID | user benefit | status | priority |",
                       "(F2)", "(F2, F5)", "purpose paragraph", "plain word"):
            with self.subTest(needle=needle):
                self.assertIn(needle, TEMPLATES)
        headings = re.findall(r"(?<!\*)\*(User stories|Récits utilisateurs|Histórias de [^*]+)\*", TEMPLATES)
        self.assertEqual(len(headings), 4, headings)
        for heading in headings:
            with self.subTest(heading=heading):
                self.assertRegex(heading, check.STORY_HEADING)

    def test_no_framework_name(self):
        self.assertNotIn("bmad", SKILL.lower())


if __name__ == "__main__":
    unittest.main()
