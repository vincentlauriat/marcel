"""Local server of the control room: loopback only, one session key, read-only over HTTP."""
from __future__ import annotations

import argparse
import functools
import hmac
import http.client
import importlib.util
import json
import os
import secrets
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote

import marcel_journal as mj

HOST = "127.0.0.1"
ROOM = Path(__file__).resolve().parents[1] / "room"
CHECKER = ROOM.parent / "skills" / "marcel" / "check.py"
MANIFEST = ROOM.parent / ".claude-plugin" / "plugin.json"
SPEC_NAMES = frozenset({
    "00-overview.md", "01-prd.md", "02-trd.md", "03-user-flows.md",
    "04-design-brief.md", "05-data-model.md", "06-implementation-plan.md",
})
# The page shows documents and diagrams whose text is not trusted: nothing from another origin.
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src data:; font-src 'self' data:; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
CONTENT_TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}
COOKIE = "marcel_key"  # suffixed with the port: cookies are not scoped by port
KEY_ENV = "MARCEL_KEY"
LOG = "server.log"
POLL_SECONDS = 0.25
HEARTBEAT_SECONDS = 15
IDLE_SECONDS = 4 * 3600
START_TIMEOUT = 5
STOP_TIMEOUT = 3


def _allowed_file(directory: Path, name: str, allowed) -> Path | None:
    """The file `name` of `directory`, only if allowed and really inside it (symlinks resolved)."""
    if name not in allowed:
        return None
    root = directory.resolve()
    path = (root / name).resolve()
    return path if path.parent == root and path.is_file() else None


def _specs_dir(project: Path) -> Path | None:
    """The run's specs folder, only if it is inside the project (symlinks resolved)."""
    specs_dir = (mj.load_state(project) or {}).get("specs_dir")
    if not isinstance(specs_dir, str):
        return None
    project = project.resolve()
    directory = (project / specs_dir).resolve()
    return directory if directory == project or project in directory.parents else None


@functools.lru_cache(maxsize=None)  # loaded once; a failure is not cached
def _checker():
    """The plugin's check.py as a module, loaded on first use and without writing bytecode."""
    spec = importlib.util.spec_from_file_location("marcel_check", CHECKER)
    module = importlib.util.module_from_spec(spec)
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def _mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _book(project: Path) -> dict:
    """What check.thread_index says of the specs folder, with the time each file last changed;
    the empty shape when it cannot."""
    empty = {"docs": [], "features": []}
    try:
        directory = _specs_dir(project)
        if directory is None:
            return empty
        # thread_index opens the documents itself: none may be one that /specs/ would refuse
        if any((directory / name).exists() and _allowed_file(directory, name, SPEC_NAMES) is None
               for name in SPEC_NAMES):
            return empty
        index = _checker().thread_index(directory)
        for doc in index["docs"]:
            doc["mtime"] = _mtime(directory / doc["file"]) if doc["exists"] else None
        return index
    except Exception as error:
        _report(error)
        return empty


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        _report(sys.exc_info()[1])

    def __init__(self, project: Path, key: str, port: int):
        self.project = project
        self.key = key
        self.last_activity = time.monotonic()
        self.stopping = threading.Event()
        super().__init__((HOST, port), Handler)

    def server_bind(self):
        # HTTPServer.server_bind resolves the host name, which can stall for seconds
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
        self.cookie_name = f"{COOKIE}_{self.server_port}"

    def touch(self):
        self.last_activity = time.monotonic()


def _report(error: BaseException) -> None:
    # the type only: a message or a traceback could carry the request and its key
    print(f"request failed: {type(error).__name__}", file=sys.stderr, flush=True)


class Handler(BaseHTTPRequestHandler):
    server: Server
    responded = False

    def log_message(self, format, *args):
        pass  # request lines carry the session key: never log them

    def end_headers(self):
        # here, so that the error pages of http.server carry it too
        self.send_header("Content-Security-Policy", CSP)
        super().end_headers()

    def do_GET(self):
        self.server.touch()
        raw_path, _, query = self.path.partition("?")
        path = unquote(raw_path)
        try:
            if path == "/health":
                return self._send(200, b"ok", "text/plain")
            self._route(path, parse_qs(query))
        except (BrokenPipeError, ConnectionResetError):
            pass  # the page was closed
        except Exception as error:
            _report(error)
            if not self.responded:  # a started response can only be cut short
                self._send(500, b"internal error", "text/plain")

    def _route(self, path: str, query: dict):
        given = query.get("key", [None])[0]
        by_query = self._is_key(given)
        if not (by_query or self._is_key(self._cookie())):
            return self._send(403, b"forbidden", "text/plain")
        self.new_cookie = by_query

        if path == "/":
            self._send_file(_allowed_file(ROOM, "index.html", os.listdir(ROOM)))
        elif path.startswith("/room/"):
            self._send_file(_allowed_file(ROOM, path[len("/room/"):], os.listdir(ROOM)))
        elif path.startswith("/specs/"):
            self._send_spec(path[len("/specs/"):])
        elif path == "/api/ping":
            self._send(200, b"ok", "text/plain")
        elif path == "/api/snapshot":
            self._send_snapshot()
        elif path == "/api/book":
            self._send(200, json.dumps(_book(self.server.project)).encode(), "application/json")
        elif path == "/api/stream":
            self._stream(query)
        else:
            self._not_found()

    def _is_key(self, given: str | None) -> bool:
        return given is not None and hmac.compare_digest(given.encode(), self.server.key.encode())

    def _cookie(self) -> str | None:
        # parsed by hand: SimpleCookie gives up on the odd cookies of other apps on 127.0.0.1
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == self.server.cookie_name:
                return value
        return None

    def _headers(self, status: int, content_type: str):
        self.responded = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")  # the URL carries the key
        if getattr(self, "new_cookie", False):
            self.send_header(
                "Set-Cookie", f"{self.server.cookie_name}={self.server.key}; Path=/; HttpOnly; SameSite=Strict")

    def _send(self, status: int, body: bytes, content_type: str):
        self._headers(status, content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _not_found(self):
        self._send(404, b"not found", "text/plain")

    def _send_file(self, path: Path | None, content_type: str | None = None):
        if path is None:
            return self._not_found()
        content_type = content_type or CONTENT_TYPES.get(path.suffix, "application/octet-stream")
        if content_type.startswith("text/"):
            content_type += "; charset=utf-8"
        self._send(200, path.read_bytes(), content_type)

    def _send_spec(self, name: str):
        directory = _specs_dir(self.server.project)
        self._send_file(directory and _allowed_file(directory, name, SPEC_NAMES), "text/markdown")

    def _send_snapshot(self):
        state = mj.load_state(self.server.project)
        if state and isinstance(state.get("server"), dict):
            server = {k: v for k, v in state["server"].items() if k != "key"}
            server["url"] = f"http://{HOST}:{self.server.server_port}/"
            state = {**state, "server": server}
        snapshot = {"state": state, "events": mj.read(self.server.project)}
        self._send(200, json.dumps(snapshot).encode(), "application/json")

    def _stream(self, query: dict):
        # Last-Event-ID is sent by the browser on reconnection: it is fresher than `since`
        since = 0
        for value in (self.headers.get("Last-Event-ID"), query.get("since", [None])[0]):
            try:
                since = int(value)
                break
            except (TypeError, ValueError):
                pass
        self._headers(200, "text/event-stream")
        self.end_headers()

        journal = self.server.project / mj.MARCEL_DIR / mj.JOURNAL
        seen_size = None
        next_beat = time.monotonic() + HEARTBEAT_SECONDS
        while not self.server.stopping.is_set():
            try:
                size = journal.stat().st_size  # before reading, so that no write is missed
            except FileNotFoundError:
                size = 0
            if size != seen_size:
                seen_size = size
                for entry in mj.read(self.server.project, since):
                    since = entry["seq"]
                    self.wfile.write(f"id: {since}\ndata: {json.dumps(entry)}\n\n".encode())
            if time.monotonic() >= next_beat:
                next_beat += HEARTBEAT_SECONDS
                self.wfile.write(b": heartbeat\n\n")
                self.server.touch()  # an open page keeps the server alive
            self.server.stopping.wait(POLL_SECONDS)


def make_server(project: Path, key: str, port: int) -> Server:
    return Server(Path(project), key, port)


def run(server: Server, idle_seconds: float = IDLE_SECONDS) -> None:
    """Serve until no request has been seen for `idle_seconds`."""
    def watch():
        while (left := server.last_activity + idle_seconds - time.monotonic()) > 0:
            time.sleep(min(left, 60))
        server.stopping.set()
        server.shutdown()

    threading.Thread(target=watch, daemon=True).start()
    server.serve_forever(poll_interval=0.1)


def _answers(port: int, path: str) -> bool:
    # http.client, not urllib: a proxy must never see the key
    conn = http.client.HTTPConnection(HOST, port, timeout=1)
    try:
        conn.request("GET", path)
        return conn.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        return True  # os.kill(pid, 0) is not a harmless probe there: HTTP decides
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _running(project: Path) -> dict | None:
    """The stored server, only if it is alive and is ours (it accepts the stored key)."""
    server = (mj.load_state(project) or {}).get("server")
    try:
        pid, port, key = int(server["pid"]), int(server["port"]), str(server["key"])
    except (TypeError, KeyError, ValueError):
        return None
    ours = (pid > 0 and _pid_alive(pid) and _answers(port, "/health")
            and _answers(port, f"/api/ping?key={key}"))
    return server if ours else None


def _served_code() -> dict:
    """What identifies the code a server runs, stored with it; an unreadable version is None."""
    try:
        version = json.loads(MANIFEST.read_bytes())["version"]
    except (OSError, ValueError, KeyError, TypeError):
        version = None
    return {"version": version if isinstance(version, str) else None, "room": str(ROOM)}


def _public(server: dict) -> dict:
    return {name: server[name] for name in ("url", "pid", "port")}


def _spawn(project: Path) -> dict:
    with socket.socket() as free:
        free.bind((HOST, 0))
        port = free.getsockname()[1]
    key = secrets.token_urlsafe(24)
    detach = {"start_new_session": True}
    if sys.platform == "win32":
        detach = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    with open(project / mj.MARCEL_DIR / LOG, "ab") as log:
        child = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "serve",
             "--project", str(project), "--port", str(port)],
            env={**os.environ, KEY_ENV: key},  # not in argv, where `ps` would show it
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, **detach)
    server = {"port": port, "key": key, "pid": child.pid,
              "url": f"http://{HOST}:{port}/?key={key}", **_served_code()}
    try:
        deadline = time.monotonic() + START_TIMEOUT
        # probing with the key proves that the answer comes from this child
        while not (_answers(port, "/health") and _answers(port, f"/api/ping?key={key}")):
            if child.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(f"server did not start, see {mj.MARCEL_DIR}/{LOG}")
            time.sleep(0.05)
        mj.update_state(project, server=server)
    except BaseException:
        child.kill()
        raise
    return server


def _open_url(url: str) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(url)
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen([opener, url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass  # the URL is printed anyway


def start(project: Path, open_page: bool) -> dict:
    if mj.load_state(project) is None:
        raise RuntimeError(f"no readable Marcel run in {project}")
    server = _running(project)
    # after an upgrade, the old server lacks the new routes and its folder may be deleted
    if server and not _served_code().items() <= server.items():
        stop(project)
        server = None
    server = server or _spawn(project)
    if open_page:
        _open_url(server["url"])
    return _public(server)


def _wait_gone(pid: int) -> bool:
    deadline = time.monotonic() + STOP_TIMEOUT
    while _pid_alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


def stop(project: Path) -> dict:
    server = _running(project)  # never signal a PID that may now belong to another process
    if server:
        pid = int(server["pid"])
        try:
            os.kill(pid, signal.SIGTERM)
            if sys.platform != "win32" and not _wait_gone(pid):
                os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if mj.load_state(project) is not None:
        mj.update_state(project, server=None)
    return {"stopped": True}


def status(project: Path) -> dict:
    server = _running(project)
    return {"running": server is not None, "url": server["url"] if server else None}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="marcel_server.py")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--project", required=True, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name):
        return commands.add_parser(name, parents=[common])

    command("start").add_argument("--open", action="store_true")
    command("stop")
    command("status")
    command("serve").add_argument("--port", required=True, type=int)  # internal: run by `start`
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        project = args.project.resolve()
        if args.command == "serve":
            key = os.environ.pop(KEY_ENV, None)
            if not key:
                parser.error(f"serve is run by start, which sets {KEY_ENV}")
            run(make_server(project, key, args.port))
            return 0
        if args.command == "start":
            result = start(project, args.open)
        elif args.command == "stop":
            result = stop(project)
        else:
            result = status(project)
    except Exception as error:  # the caller reads JSON, never a traceback
        print(json.dumps({"error": str(error) or type(error).__name__}))
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
