import json
import multiprocessing
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
sys.path.insert(0, str(RUNTIME))

import marcel_journal as mj  # noqa: E402

WRITERS, PER_WRITER = 8, 50
AGENTS, PREFILL = [f"a{n}" for n in range(20)], 2000


def _writer(project, barrier):
    barrier.wait(timeout=30)
    for i in range(PER_WRITER):
        mj.append(Path(project), "fact", "ping", {"i": i})


def _once_writer(project, barrier):
    barrier.wait(timeout=30)
    for agent_id in AGENTS:
        mj.append_once(Path(project), "fact", "review", {"agent_id": agent_id}, "agent_id")


class JournalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name)

    def journal(self):
        return self.p / ".marcel" / "journal.jsonl"

    def test_init_creates_state_and_journal(self):
        state = mj.init_run(self.p, "fr", "new")
        self.assertEqual(mj.active_state(self.p), state)
        self.assertEqual(state["status"], "active")
        self.assertEqual(state["chapter"], 1)
        self.assertEqual(state["specs_dir"], "docs/specs")
        self.assertIsNone(state["test_command"])
        self.assertIsNone(state["server"])
        self.assertEqual(self.journal().read_bytes(), b"")
        self.assertFalse((self.p / ".gitignore").exists())

    def test_init_is_resume_safe(self):
        first = mj.init_run(self.p, "fr", "new")
        mj.append(self.p, "fact", "ping", {})
        second = mj.init_run(self.p, "en", "existing")
        self.assertEqual(second["started_at"], first["started_at"])
        self.assertEqual(second["lang"], "fr")
        self.assertEqual(len(mj.read(self.p)), 1)

    def test_init_reactivates_stopped_run(self):
        first = mj.init_run(self.p, "fr", "new")
        mj.append(self.p, "fact", "ping", {})
        mj.update_state(self.p, status="stopped_after_specs", chapter=2)
        before = self.journal().read_bytes()
        state = mj.init_run(self.p, "en", "existing")
        self.assertEqual(state, {**first, "chapter": 2})
        self.assertEqual(mj.active_state(self.p), state)
        self.assertTrue(self.journal().read_bytes().startswith(before))

    def test_init_marks_a_new_run_only_after_a_stopped_one(self):
        def markers():
            return [(e["seq"], e["kind"], e["data"]) for e in mj.read(self.p) if e["type"] == "run"]

        mj.init_run(self.p, "fr", "new")
        mj.append(self.p, "fact", "ping", {})
        mj.init_run(self.p, "fr", "update")  # still active: the same run goes on
        self.assertEqual(markers(), [])
        for n, status in enumerate(("stopped_after_specs", "stopped_early"), start=2):
            mj.update_state(self.p, status=status)
            mj.init_run(self.p, "fr", "update")
            self.assertEqual(len(mj.read(self.p)), n)
            self.assertEqual(markers()[-1], (n, "narration", {"mode": "update"}))
            mj.init_run(self.p, "fr", "update")
            self.assertEqual(len(mj.read(self.p)), n)
        # a run set aside as unusable starts a new journal, not a second run of the old one
        (self.p / ".marcel" / "state.json").write_text("{not json")
        mj.init_run(self.p, "fr", "new")
        self.assertEqual(mj.read(self.p), [])

    def test_init_that_cannot_journal_the_new_run_leaves_the_old_one_stopped(self):
        mj.init_run(self.p, "fr", "new")
        mj.update_state(self.p, status="stopped_after_specs")
        with mock.patch.object(mj, "_write_entry", side_effect=OSError("disk full")):
            self.assertRaises(OSError, mj.init_run, self.p, "fr", "new")
        self.assertIsNone(mj.active_state(self.p))

    def test_init_backs_up_corrupt_state(self):
        run_dir = self.p / ".marcel"
        state_file = run_dir / "state.json"
        mj.init_run(self.p, "fr", "new")
        mj.append(self.p, "fact", "ping", {})
        old_journal = self.journal().read_bytes()
        state_file.write_text("{not json")

        state = mj.init_run(self.p, "en", "new")
        self.assertEqual((state["status"], state["lang"]), ("active", "en"))
        self.assertEqual(self.journal().read_bytes(), b"")
        [backup] = run_dir.glob("backup-*")
        self.assertRegex(backup.name, r"^backup-\d{8}T\d{6}Z$")
        self.assertEqual((backup / "journal.jsonl").read_bytes(), old_journal)
        self.assertEqual((backup / "state.json").read_text(), "{not json")
        self.assertTrue((backup / "journal.lock").exists())

        # a missing state must not cost the journal either; same-second backups do not collide
        mj.append(self.p, "fact", "ping", {})
        second_journal = self.journal().read_bytes()
        state_file.unlink()
        mj.init_run(self.p, "en", "new")
        kept = sorted((b / "journal.jsonl").read_bytes() for b in run_dir.glob("backup-*"))
        self.assertEqual(kept, sorted([old_journal, second_journal]))

    def test_init_gitignore(self):
        ignore = self.p / ".gitignore"
        ignore.write_text("node_modules/")  # no trailing newline
        mj.init_run(self.p, "fr", "new")
        mj.init_run(self.p, "fr", "new")
        self.assertEqual(ignore.read_text().splitlines(), ["node_modules/", ".marcel/"])

    def test_init_ignores_its_folder_without_git(self):
        import shutil
        import subprocess
        mj.init_run(self.p, "fr", "new")
        self.assertEqual((self.p / ".marcel" / ".gitignore").read_text(), "*\n")
        self.assertFalse((self.p / ".gitignore").exists())
        if shutil.which("git"):
            subprocess.run(["git", "init", "-q", str(self.p)], check=True)
            status = subprocess.run(["git", "-C", str(self.p), "status", "--porcelain", "--untracked-files=all"],
                                    capture_output=True, text=True, check=True).stdout
            self.assertEqual(status, "")
        # a resumed run gets it back
        (self.p / ".marcel" / ".gitignore").unlink()
        mj.init_run(self.p, "fr", "new")
        self.assertEqual((self.p / ".marcel" / ".gitignore").read_text(), "*\n")

    def test_init_puts_the_templates_in_the_project(self):
        source = (Path(mj.__file__).parents[1] / "skills" / "marcel" / "templates.md").read_bytes()
        copy = self.p / ".marcel" / "templates.md"
        mj.init_run(self.p, "fr", "new")
        self.assertEqual(copy.read_bytes(), source)
        copy.write_text("from an older version")  # a resumed run gets the current ones
        mj.init_run(self.p, "fr", "new")
        self.assertEqual(copy.read_bytes(), source)
        outside = self.p / "outside.md"
        outside.write_text("mine")
        copy.unlink()
        copy.symlink_to(outside)  # replaced, never written through
        mj.init_run(self.p, "fr", "new")
        self.assertEqual(outside.read_text(), "mine")
        self.assertEqual(copy.read_bytes(), source)

    def test_init_works_without_the_templates(self):
        original = mj.TEMPLATES
        self.addCleanup(setattr, mj, "TEMPLATES", original)
        mj.TEMPLATES = self.p / "missing" / "templates.md"
        self.assertEqual(mj.init_run(self.p, "fr", "new")["status"], "active")
        copy = self.p / ".marcel" / "templates.md"
        self.assertFalse(copy.exists())
        copy.write_text("from an older version")  # not left behind as if it were current
        mj.init_run(self.p, "fr", "new")
        self.assertFalse(copy.exists())

    def test_init_unbinds_the_session(self):
        state = mj.init_run(self.p, "fr", "new")
        self.assertIsNone(state["session_id"])
        self.assertEqual(mj.adopt_session(self.p, "s1"), "s1")
        self.assertEqual(mj.adopt_session(self.p, "s2"), "s1")  # first one wins
        self.assertEqual(mj.load_state(self.p)["session_id"], "s1")
        self.assertIsNone(mj.init_run(self.p, "fr", "new")["session_id"])  # active run resumed
        mj.adopt_session(self.p, "s1")
        mj.update_state(self.p, status="stopped_early")
        self.assertIsNone(mj.init_run(self.p, "fr", "new")["session_id"])  # stopped run resumed
        self.assertIsNone(mj.load_state(self.p)["session_id"])

    def test_append_sequences(self):
        mj.init_run(self.p, "fr", "new")
        seqs = [mj.append(self.p, "fact", "ping", {"i": i})["seq"] for i in range(3)]
        self.assertEqual(seqs, [1, 2, 3])
        self.assertEqual([e["seq"] for e in mj.read(self.p, since=1)], [2, 3])
        # a truncated line from a crashed writer is skipped and does not corrupt the next one
        with self.journal().open("ab") as fh:
            fh.write(b'{"seq": 4, "ki')
        # a stopped run still accepts entries
        mj.update_state(self.p, status="stopped_after_specs")
        self.assertEqual(mj.append(self.p, "narration", "stop", {})["seq"], 4)
        self.assertEqual([e["seq"] for e in mj.read(self.p)], [1, 2, 3, 4])

    def test_append_reads_only_the_journal_tail(self):
        mj.init_run(self.p, "fr", "new")
        mj.append(self.p, "fact", "ping", {})
        mj.append(self.p, "fact", "ping", {"big": "x " * 20_000})  # longer than one read block
        with self.journal().open("ab") as fh:
            fh.write(b'not json\n\n{"seq": 99, "ki')
        with mock.patch.object(mj, "read", side_effect=AssertionError("whole journal read")):
            self.assertEqual(mj.append(self.p, "fact", "ping", {})["seq"], 3)
            self.assertEqual(mj.append(self.p, "fact", "ping", {})["seq"], 4)

    def test_append_rejects_kind(self):
        mj.init_run(self.p, "fr", "new")
        with self.assertRaises(ValueError):
            mj.append(self.p, "other", "ping", {})
        self.assertEqual(mj.read(self.p), [])

    def test_active_state_none(self):
        self.assertIsNone(mj.active_state(self.p))
        self.assertEqual(mj.read(self.p), [])
        mj.init_run(self.p, "fr", "new")
        mj.update_state(self.p, status="stopped")
        self.assertIsNone(mj.active_state(self.p))
        (self.p / ".marcel" / "state.json").write_text("{not json")
        self.assertIsNone(mj.active_state(self.p))

    def test_load_state_any_status(self):
        self.assertIsNone(mj.load_state(self.p))
        mj.init_run(self.p, "fr", "new")
        mj.update_state(self.p, status="stopped")
        self.assertEqual(mj.load_state(self.p)["status"], "stopped")
        state_file = self.p / ".marcel" / "state.json"
        for bad in (b"{not json", b"[1, 2]", b"\xff\xfe"):
            state_file.write_bytes(bad)
            self.assertIsNone(mj.load_state(self.p))

    def test_concurrent_appends(self):
        mj.init_run(self.p, "fr", "new")
        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(WRITERS)
        procs = [ctx.Process(target=_writer, args=(str(self.p), barrier)) for _ in range(WRITERS)]
        for proc in procs:
            proc.start()
        for proc in procs:
            proc.join(timeout=60)
        self.assertEqual([proc.exitcode for proc in procs], [0] * WRITERS)
        entries = [json.loads(line) for line in self.journal().read_text().splitlines()]
        total = WRITERS * PER_WRITER
        self.assertEqual([e["seq"] for e in entries], list(range(1, total + 1)))

    def test_concurrent_append_once(self):
        mj.init_run(self.p, "fr", "new")
        # a long journal widens the gap between the lookup and the write of an unlocked version
        self.journal().write_text("".join(
            json.dumps({"seq": n, "kind": "fact", "type": "command", "data": {}}) + "\n"
            for n in range(1, PREFILL + 1)))
        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(WRITERS)
        procs = [ctx.Process(target=_once_writer, args=(str(self.p), barrier)) for _ in range(WRITERS)]
        for proc in procs:
            proc.start()
        for proc in procs:
            proc.join(timeout=60)
        self.assertEqual([proc.exitcode for proc in procs], [0] * WRITERS)
        added = mj.read(self.p, since=PREFILL)
        self.assertEqual(sorted(e["data"]["agent_id"] for e in added), sorted(AGENTS))
        self.assertEqual([e["seq"] for e in added],
                         list(range(PREFILL + 1, PREFILL + len(AGENTS) + 1)))

    def test_redact_cases(self):
        cases = [
            ("export SUPABASE_KEY=abc123", "export SUPABASE_KEY=•••"),
            ('API_TOKEN="x y" npm run deploy', "API_TOKEN=••• npm run deploy"),
            ('curl -H "Authorization: Bearer eyJhbGciOi.xyz"', 'curl -H "Authorization: Bearer •••"'),
            ("psql --password hunter2", "psql --password •••"),
            ("echo ghp_0123456789abcdef0123456789abcdef0123", "echo •••"),
            ("npm test", "npm test"),
            ('git commit -m "add key rotation"', 'git commit -m "add key rotation"'),
            ("db_password='a b' run", "db_password=••• run"),
            ("cli --token=abc --secret 'x y'", "cli --token=••• --secret •••"),
            ("PWD_X=a;echo ok", "PWD_X=•••;echo ok"),
            ("API_KEY= npm test", "API_KEY= npm test"),
            ('API_KEY="unterminated secret', "API_KEY=•••"),
            ('AUTH="Bearer abc" go', "AUTH=••• go"),
            ("docker login --password-stdin registry", "docker login --password-stdin registry"),
            ("cli --api-key abc --apikey=def", "cli --api-key ••• --apikey=•••"),
            ("cli --api-key=abc --apikey def", "cli --api-key=••• --apikey •••"),
            ("cli --access-token abc --auth-token=def", "cli --access-token ••• --auth-token=•••"),
            ('curl -H "Authorization: Basic dXNlcjpwYXNz"', 'curl -H "Authorization: Basic •••"'),
            ("git clone https://bob:s3cret@example.com/r.git", "git clone https://bob:•••@example.com/r.git"),
            ("psql postgres://bob:p@ss@db:5432/app", "psql postgres://bob:•••@db:5432/app"),
            ("redis-cli -u redis://:hunter2@host", "redis-cli -u redis://:•••@host"),
            ("curl http://localhost:8080/@scope/pkg", "curl http://localhost:8080/@scope/pkg"),
            ('KEY=abc"def" run', "KEY=••• run"),
            ("KEY=abc'd e f'gh run", "KEY=••• run"),
            ('KEY="abc"def run', "KEY=••• run"),
            (r"PASSWORD=a\ b run", "PASSWORD=••• run"),
            ('docker run -e "API_KEY=abc" "img"', 'docker run -e "API_KEY=•••" "img"'),
            ('curl -H "apikey: sb_abc123" -H "X-Api-Key: abc"', 'curl -H "apikey: •••" -H "X-Api-Key: •••"'),
            ("curl -H 'X-Auth-Token:abc def' u", "curl -H 'X-Auth-Token:•••' u"),
            ('curl -H "authorization: bearer abc"', 'curl -H "authorization: bearer •••"'),
            ('curl -H "Accept: application/json"', 'curl -H "Accept: application/json"'),
            ("cli --secret-key abc --secret-key=def", "cli --secret-key ••• --secret-key=•••"),
            ('git commit -m "add basic auth"', 'git commit -m "add basic auth"'),
            ("x" * 300 + "_KEY=abc", "•••=•••"),
            ("docker run --env=API_KEY=abc img", "docker run --env=API_KEY=••• img"),
            # password of a user:password pair
            ("curl -u admin:hunter2 https://h", "curl -u admin:••• https://h"),
            ("curl --user admin:hunter2 https://h", "curl --user admin:••• https://h"),
            ("curl --user=admin:hunter2 u", "curl --user=admin:••• u"),
            ('curl -u "admin:hunt er2" u', 'curl -u "admin:•••" u'),
            ("curl -uadmin:hunter2 u", "curl -uadmin:••• u"),
            ("sort -u file", "sort -u file"),
            # attached password of a MySQL client
            ("mysql -u root -pHunter2 db", "mysql -u root -p••• db"),
            ("mysqldump -h db -p'a b' app > a.sql", "mysqldump -h db -p••• app > a.sql"),
            ("cd x && /usr/bin/mariadb -pS3cret", "cd x && /usr/bin/mariadb -p•••"),
            ("mysql -u root -p db", "mysql -u root -p db"),
            ("find . -path ./x -print && cp -pR a b && ssh -p2222 h", "find . -path ./x -print && cp -pR a b && ssh -p2222 h"),
            ("mysql -e 'x' ; mkdir -pv d", "mysql -e 'x' ; mkdir -pv d"),
            # unquoted secret header
            ("curl -H apikey:short u", "curl -H apikey:••• u"),
            ("curl --header X-Api-Key:abc u", "curl --header X-Api-Key:••• u"),
            ("curl -H Accept:text/plain u", "curl -H Accept:text/plain u"),
        ]
        for command, expected in cases:
            with self.subTest(command=command):
                self.assertEqual(mj.redact(command), expected)
        # hooks run redact() on every command: a huge one must not stall the session
        for huge in ("a" * 50_000, "a." * 25_000, 'KEY=a"b" ' * 5_000,
                     "key" * 8_000, "key" * 20_000, '"' + "key" * 20_000,
                     "mysql " * 10_000, "mysql -x" * 10_000, " -u a" * 10_000, " -u a:" * 10_000,
                     "-H " * 15_000, "-H key" * 10_000, "curl -u " * 8_000):
            start = time.perf_counter()
            mj.redact(huge)
            self.assertLess(time.perf_counter() - start, 2, huge[:20])

    def test_cli_roundtrip(self):
        def cli(command, *args):
            return subprocess.run(
                [sys.executable, str(RUNTIME / "marcel_journal.py"), command,
                 "--project", str(self.p), *args],
                capture_output=True, text=True)

        def ok(command, *args):
            result = cli(command, *args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(result.stdout.splitlines()), 1)
            return json.loads(result.stdout)

        self.assertEqual(cli("narrate", "coach", "--data", "{}").returncode, 2)
        self.assertFalse((self.p / ".marcel").exists())
        self.assertEqual(ok("init", "--lang", "fr", "--mode", "new")["status"], "active")
        self.assertEqual(ok("narrate", "coach", "--data", '{"text":"hi"}')["kind"], "narration")
        self.assertEqual(ok("chapter", "2")["data"], {"n": 2})
        first, second = mj.read(self.p)
        self.assertEqual((first["type"], first["kind"], first["data"]), ("coach", "narration", {"text": "hi"}))
        self.assertEqual((second["type"], second["kind"], second["chapter"]), ("chapter", "narration", 2))

        state = ok("set", "status=stopped_after_specs", 'test_command="npm test"', "note=a=b")
        self.assertEqual(state["status"], "stopped_after_specs")
        self.assertEqual(state["test_command"], "npm test")
        self.assertEqual(state["note"], "a=b")
        self.assertEqual(ok("status"), state)

        for bad in (("set", "novalue"), ("narrate", "coach", "--data", "nope"),
                    ("narrate", "coach", "--data", "[1]"), ("chapter", "x")):
            with self.subTest(bad=bad):
                self.assertEqual(cli(*bad).returncode, 2)

    def test_cli_never_prints_the_server_key(self):
        def cli(command, *args):
            result = subprocess.run(
                [sys.executable, str(RUNTIME / "marcel_journal.py"), command,
                 "--project", str(self.p), *args],
                capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        cli("init", "--lang", "fr", "--mode", "new")
        server = {"port": 1234, "pid": 42, "key": "s3cretKEY", "url": "http://127.0.0.1:1234/?key=s3cretKEY"}
        mj.update_state(self.p, server=server)
        for command, args in (("init", ("--lang", "fr", "--mode", "new")),
                              ("set", ("lang=en",)), ("status", ())):
            with self.subTest(command=command):
                output = cli(command, *args)
                self.assertNotIn("s3cretKEY", output)
                self.assertEqual(json.loads(output)["server"],
                                 {"port": 1234, "pid": 42, "url": "http://127.0.0.1:1234/"})
                self.assertEqual(mj.load_state(self.p)["server"], server)


if __name__ == "__main__":
    unittest.main()
