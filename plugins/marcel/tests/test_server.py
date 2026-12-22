import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
sys.path.insert(0, str(RUNTIME))

import marcel_journal as mj  # noqa: E402

SERVER = RUNTIME / "marcel_server.py"


def _gone(pid, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.02)
    return False


class ServerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name)
        mj.init_run(self.p, "fr", "new")
        self.pids = {}  # per project: cleaning one room up must not kill another
        self.addCleanup(self._kill_all, self.p)  # runs before tmp.cleanup, even on failure

    def _kill_all(self, project):
        server = (mj.load_state(project) or {}).get("server") or {}
        if server.get("key"):
            subprocess.run([sys.executable, str(SERVER), "stop", "--project", str(project)],
                           capture_output=True, timeout=20)
        for pid in self.pids.get(project, ()):
            if not _gone(pid, 0.5):
                os.kill(pid, signal.SIGKILL)

    def cli(self, command, *args, code=0, env=None, script=SERVER):
        run = subprocess.run(
            [sys.executable, str(script), command, "--project", str(self.p), *args],
            capture_output=True, text=True, timeout=20, env=env)
        self.assertEqual(run.returncode, code, run.stdout + run.stderr)
        self.assertEqual(len(run.stdout.splitlines()), 1, run.stdout + run.stderr)
        return json.loads(run.stdout)

    def start(self, *args, **kwargs):
        info = self.cli("start", *args, **kwargs)
        self.pids.setdefault(self.p, set()).add(info["pid"])
        self.port = info["port"]
        self.key = parse_qs(urlsplit(info["url"]).query)["key"][0]
        return info

    def get(self, path, key=False, headers=None):
        """Raw request: http.client sends `..` as is, without normalising it."""
        if key:
            path += ("&" if "?" in path else "?") + "key=" + self.key
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", path, headers=headers or {})
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def stream(self, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        self.addCleanup(conn.close)
        conn.request("GET", f"{path}&key={self.key}", headers=headers or {})
        response = conn.getresponse()
        self.addCleanup(response.close)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "text/event-stream")
        return response

    def next_event(self, response, timeout=5.0):
        fields, deadline = {}, time.monotonic() + timeout
        while True:
            self.assertLess(time.monotonic(), deadline, "no event before the deadline")
            raw = response.readline()
            self.assertTrue(raw, "the stream closed before delivering an event")
            line = raw.decode().rstrip("\n")
            if not line and "data" in fields:
                return int(fields["id"]), json.loads(fields["data"])
            name, _, value = line.partition(": ")
            fields[name] = value

    def test_start_is_idempotent(self):
        first = self.start()
        second = self.start()
        self.assertEqual((second["pid"], second["url"]), (first["pid"], first["url"]))
        self.assertEqual(mj.load_state(self.p)["server"], {**first, "key": self.key})
        self.assertEqual(first["url"], f"http://127.0.0.1:{self.port}/?key={self.key}")
        self.assertEqual(self.cli("status"), {"running": True, "url": first["url"]})

    def test_start_without_a_run_fails(self):
        (self.p / ".marcel" / "state.json").unlink()
        self.assertIn("error", self.cli("start", code=2))
        self.assertEqual(self.cli("status"), {"running": False, "url": None})
        self.assertEqual(self.cli("stop"), {"stopped": True})

    def test_serves_a_stopped_run(self):
        mj.update_state(self.p, status="stopped_after_specs")
        self.start()
        status, _, body = self.get("/api/snapshot", key=True)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["state"]["status"], "stopped_after_specs")

    def test_start_replaces_a_dead_server(self):
        first = self.start()
        os.kill(first["pid"], signal.SIGKILL)
        self.assertTrue(_gone(first["pid"]))
        self.assertEqual(self.cli("status"), {"running": False, "url": None})
        self.assertNotEqual(self.start()["pid"], first["pid"])

    def test_stop_never_signals_a_foreign_process(self):
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        mj.update_state(self.p, server={"port": port, "key": "k", "pid": other.pid, "url": "u"})
        self.assertEqual(self.cli("stop"), {"stopped": True})
        self.assertIsNone(other.poll())
        self.assertIsNone(mj.load_state(self.p)["server"])

    def test_rejects_without_key(self):
        self.start()
        mj.append(self.p, "narration", "note", {"text": "hi"})
        for path in ("/", "/room/room.css", "/specs/01-prd.md", "/api/snapshot",
                     "/api/stream?since=0", "/nope", "/api/snapshot?key=wrong",
                     "/api/snapshot?key=%C3%A9"):
            status, _, body = self.get(path)
            self.assertEqual(status, 403, path)
            self.assertNotIn(b"hi", body)
        status, headers, body = self.get("/health")
        self.assertEqual((status, body), (200, b"ok"))
        self.assertNotIn("Set-Cookie", headers)

        status, headers, body = self.get("/api/snapshot", key=True)
        self.assertEqual(status, 200)
        snapshot = json.loads(body)
        self.assertEqual(snapshot["state"]["status"], "active")
        self.assertEqual(snapshot["state"]["server"]["url"], f"http://127.0.0.1:{self.port}/")
        self.assertEqual(snapshot["events"], mj.read(self.p))
        self.assertNotIn(self.key.encode(), body)
        cookie = headers["Set-Cookie"]
        self.assertEqual(cookie, f"marcel_key_{self.port}={self.key}; Path=/; HttpOnly; SameSite=Strict")
        # the cookie alone is enough, even next to another local app's odd cookie
        status, _, _ = self.get("/", headers={"Cookie": f"a b=[1]; marcel_key_{self.port}={self.key}"})
        self.assertEqual(status, 200)
        self.assertEqual(self.get("/", headers={"Cookie": f"marcel_key_{self.port}=wrong"})[0], 403)
        self.assertNotIn(self.key, (self.p / ".marcel" / "server.log").read_text())

    def test_two_rooms_keep_their_own_cookie(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        mj.init_run(Path(other.name), "en", "new")
        first = self.start()
        cookie_a = self.get("/", key=True)[1]["Set-Cookie"].split(";")[0]
        project, self.p = self.p, Path(other.name)
        self.addCleanup(setattr, self, "p", project)
        self.addCleanup(self._kill_all, self.p)
        self.start()
        cookie_b = self.get("/", key=True)[1]["Set-Cookie"].split(";")[0]
        self.assertNotEqual(cookie_a.split("=")[0], cookie_b.split("=")[0])

        def status(port, cookie):
            self.port = port
            return self.get("/api/snapshot", headers={"Cookie": cookie})[0]

        port_a, port_b = first["port"], self.port
        jar = f"{cookie_a}; {cookie_b}"  # the browser sends both to both ports
        self.assertEqual((status(port_a, jar), status(port_b, jar)), (200, 200))
        self.assertEqual(status(port_b, cookie_a), 403)
        # the right key under the other room's name is not accepted either
        name_a, key_b = cookie_a.split("=")[0], cookie_b.split("=")[1]
        self.assertEqual(status(port_b, f"{name_a}={key_b}"), 403)
        # cleaning the second room up leaves the first one running, for its own clean stop
        self._kill_all(self.p)
        os.kill(first["pid"], 0)
        self.port = port_a
        self.assertEqual(self.get("/health")[0], 200)

    def test_next_event_fails_instead_of_looping(self):
        class Fake:
            def __init__(self, line):
                self.line, self.calls = line, 0

            def readline(self):
                self.calls += 1
                if self.calls > 100_000:
                    raise RuntimeError("next_event loops forever")
                return self.line

        with self.assertRaisesRegex(AssertionError, "stream closed"):
            self.next_event(Fake(b""))
        with self.assertRaisesRegex(AssertionError, "deadline"):
            self.next_event(Fake(b": heartbeat\n"), timeout=0.01)

    def test_ping_needs_the_key(self):
        self.start()
        self.assertEqual(self.get("/api/ping")[0], 403)
        self.assertEqual(self.get("/api/ping?key=wrong")[0], 403)
        self.assertEqual(self.get("/api/ping", key=True)[0], 200)

    def test_start_and_stop_do_not_need_the_page(self):
        copy = self.p / "plugin" / "runtime"
        shutil.copytree(RUNTIME, copy, ignore=shutil.ignore_patterns("__pycache__"))
        (self.p / "plugin" / "room").mkdir()
        script = copy / "marcel_server.py"
        first = self.start(script=script)
        self.assertEqual(self.start(script=script)["pid"], first["pid"])
        self.assertEqual(self.cli("stop", script=script), {"stopped": True})
        self.assertTrue(_gone(first["pid"]))

    def test_specs_dir_must_stay_in_the_project(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (Path(outside.name) / "01-prd.md").write_text("TOPSECRET")
        (self.p / "docs").mkdir()
        (self.p / "docs" / "link").symlink_to(outside.name)
        self.start()
        relative = os.path.relpath(outside.name, self.p)
        self.assertTrue(relative.startswith(".."))
        for specs_dir in (relative, outside.name, "docs/link"):
            mj.update_state(self.p, specs_dir=specs_dir)
            status, _, body = self.get("/specs/01-prd.md", key=True)
            self.assertEqual(status, 404, specs_dir)
            self.assertNotIn(b"TOPSECRET", body)

    def test_malformed_state_gives_a_json_error(self):
        state_file = self.p / ".marcel" / "state.json"
        state_file.write_text("{not json")
        self.assertIn("error", self.cli("start", code=2))
        # readable JSON, but a pid no system call accepts
        state_file.write_text(json.dumps(
            {"status": "active", "server": {"pid": 10**30, "port": 1, "key": "k"}}))
        for command in ("start", "status", "stop"):
            self.assertIn("error", self.cli(command, code=2), command)
        state_file.unlink()

    def test_unexpected_errors_are_quiet(self):
        self.start()
        journal = self.p / ".marcel" / "journal.jsonl"
        journal.unlink()
        journal.mkdir()  # reading it now raises
        status, _, body = self.get("/api/snapshot", key=True)
        self.assertEqual((status, body), (500, b"internal error"))
        response = self.stream("/api/stream?since=0")
        self.assertEqual(response.read(), b"")  # headers already sent: just closed
        self.assertEqual(self.get("/health")[0], 200)
        log = (self.p / ".marcel" / "server.log").read_text()
        self.assertNotIn("Traceback", log)
        self.assertNotIn(self.key, log)

    def test_static_room(self):
        self.start()
        status, headers, _ = self.get("/room/room.css", key=True)
        self.assertEqual((status, headers["Content-Type"]), (200, "text/css; charset=utf-8"))
        for path in ("/", "/room/index.html"):
            status, headers, body = self.get(path, key=True)
            self.assertEqual((status, headers["Content-Type"]), (200, "text/html; charset=utf-8"))
            self.assertIn(b"<title>Marcel</title>", body)
        for path in ("/room/../runtime/marcel_server.py", "/room/%2e%2e%2fruntime%2fmarcel_server.py",
                     "/room/..", "/room/", "/room/%00", "/runtime/marcel_server.py"):
            self.assertEqual(self.get(path, key=True)[0], 404, path)

    def test_specs_path_traversal(self):
        specs = self.p / "docs" / "specs"
        specs.mkdir(parents=True)
        (specs / "01-prd.md").write_text("# PRD é\n", encoding="utf-8")
        (specs / "secret.md").write_text("TOPSECRET")
        (self.p / ".env").write_text("TOPSECRET")
        (specs / "00-overview.md").symlink_to(self.p / ".env")
        self.start()
        status, headers, body = self.get("/specs/01-prd.md", key=True)
        self.assertEqual((status, body.decode()), (200, "# PRD é\n"))
        self.assertEqual(headers["Content-Type"], "text/markdown; charset=utf-8")
        for path in ("/specs/../../.env", "/specs/secret.md", "/specs/%2e%2e%2f.env",
                     "/specs/%2e%2e%2f%2e%2e%2f.env", "/specs/00-overview.md",
                     "/specs/02-trd.md", "/specs/"):
            status, _, body = self.get(path, key=True)
            self.assertEqual(status, 404, path)
            self.assertNotIn(b"TOPSECRET", body)

    def test_serves_the_seven_spec_files(self):
        # copied from the file list of skills/marcel/SKILL.md, not from the server
        names = ["00-overview.md", "01-prd.md", "02-trd.md", "03-user-flows.md",
                 "04-design-brief.md", "05-data-model.md", "06-implementation-plan.md"]
        specs = self.p / "docs" / "specs"
        specs.mkdir(parents=True)
        for name in names:
            (specs / name).write_text(f"# {name}\n")
        self.start()
        for name in names:
            status, _, body = self.get(f"/specs/{name}", key=True)
            self.assertEqual((status, body), (200, f"# {name}\n".encode()), name)

    def test_stream_delivers_new_entries(self):
        self.start()
        response = self.stream("/api/stream?since=0")
        started = time.monotonic()
        entry = mj.append(self.p, "narration", "note", {"text": "hello"})
        self.assertEqual(self.next_event(response), (entry["seq"], entry))
        self.assertLess(time.monotonic() - started, 2)

    def test_stream_resumes_after_last_event_id(self):
        entries = [mj.append(self.p, "fact", "ping", {"i": i}) for i in range(3)]
        self.start()
        response = self.stream("/api/stream?since=0", {"Last-Event-ID": "2"})
        self.assertEqual(self.next_event(response), (3, entries[2]))
        response = self.stream("/api/stream?since=1", {"Last-Event-ID": "junk"})
        self.assertEqual(self.next_event(response), (2, entries[1]))

    def test_stop(self):
        pid = self.start()["pid"]
        self.assertEqual(self.cli("stop"), {"stopped": True})
        self.assertTrue(_gone(pid))
        self.assertIsNone(mj.load_state(self.p)["server"])
        self.assertEqual(self.cli("status"), {"running": False, "url": None})

    @unittest.skipIf(sys.platform == "win32", "fake opener is a shell script")
    def test_open_opens_the_url(self):
        bin_dir, seen = self.p / "bin", self.p / "opened"
        bin_dir.mkdir()
        opener = bin_dir / ("open" if sys.platform == "darwin" else "xdg-open")
        opener.write_text(f'#!/bin/sh\necho "$1" >> "{seen}"\n')
        opener.chmod(0o755)
        env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
        urls = [self.start("--open", env=env)["url"] for _ in range(2)]
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if seen.exists() and len(seen.read_text().splitlines()) == 2:
                break
            time.sleep(0.02)
        self.assertEqual(seen.read_text().splitlines(), urls)


class InProcessTest(unittest.TestCase):
    def setUp(self):
        import marcel_server
        self.ms = marcel_server
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name)

    def test_binds_loopback(self):
        server = self.ms.make_server(self.p, "k", 0)
        self.addCleanup(server.server_close)
        self.assertEqual(server.socket.getsockname()[0], "127.0.0.1")

    def test_exits_when_idle(self):
        server = self.ms.make_server(self.p, "k", 0)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=self.ms.run, args=(server, 0.3), daemon=True)
        thread.start()
        thread.join(5)
        self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
