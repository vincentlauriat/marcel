"""Run journal and state of a Marcel run: the single source of truth of the control room."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows: best effort, no lock
    fcntl = None

MARCEL_DIR = ".marcel"
JOURNAL = "journal.jsonl"
STATE = "state.json"
LOCK = "journal.lock"
KINDS = ("fact", "narration")
TEMPLATES = Path(__file__).resolve().parents[1] / "skills" / "marcel" / "templates.md"


def _now(timespec: str = "seconds") -> str:
    return datetime.now(timezone.utc).isoformat(timespec=timespec).replace("+00:00", "Z")


@contextmanager
def _locked(project: Path):
    """Exclusive lock over writes. Not reentrant: never nest it."""
    with open(project / MARCEL_DIR / LOCK, "a") as lock:
        if fcntl:
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield  # closing the file releases the lock


def load_state(project: Path) -> dict | None:
    """State whatever its status; None if missing or corrupt. Never raises."""
    try:
        state = json.loads((Path(project) / MARCEL_DIR / STATE).read_bytes())
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) else None


def active_state(project: Path) -> dict | None:
    state = load_state(project)
    return state if state and state.get("status") == "active" else None


def _require_state(project: Path) -> dict:
    state = load_state(project)
    if state is None:
        raise RuntimeError(f"no readable Marcel run in {project}")
    return state


def _replace(path: Path, content: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _write_state(project: Path, state: dict) -> None:
    _replace(project / MARCEL_DIR / STATE, json.dumps(state).encode("utf-8"))


def _copy_templates(run_dir: Path) -> None:
    """Put the templates in the project: Claude Code asks the user before reading the plugin's folder."""
    copy = run_dir / TEMPLATES.name
    try:
        _replace(copy, TEMPLATES.read_bytes())
    except OSError:  # no copy rather than an older one: Marcel then reads the plugin's own file
        try:
            copy.unlink()
        except OSError:
            pass


def _ignore_marcel_dir(project: Path) -> None:
    ignore = project / ".gitignore"
    if not ignore.exists() and not (project / ".git").exists():
        return
    content = ignore.read_bytes() if ignore.exists() else b""
    line = f"{MARCEL_DIR}/".encode()
    if line in content.splitlines():
        return
    separator = b"\n" if content and not content.endswith(b"\n") else b""
    with ignore.open("ab") as fh:
        fh.write(separator + line + b"\n")


def _ignore_run_dir(run_dir: Path) -> None:
    """Keep the run out of any repository, even one created after it (no .git at init)."""
    ignore = run_dir / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")


def _backup_run(run_dir: Path) -> None:
    """Set aside a run whose state is unusable, so that starting over loses nothing."""
    name = "backup-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup, n = run_dir / name, 1
    while backup.exists():
        n += 1
        backup = run_dir / f"{name}-{n}"
    backup.mkdir()
    for file in (JOURNAL, STATE):
        if (run_dir / file).exists():
            os.replace(run_dir / file, backup / file)
    # the lock is empty and currently held: moving it would let a second writer in
    (backup / LOCK).touch()


def init_run(project: Path, lang: str, mode: str, specs_dir: str = "docs/specs") -> dict:
    """Start a run or resume the existing one, whatever its status. Never empties a journal.

    Reactivating a stopped run opens a new one in the same journal: a `run` narration marks where it
    starts, so that nothing proven before it counts for it.

    The run is unbound afterwards: the hook binds it to the session of the next event, which is
    this very `init` command, so that other sessions in the same folder are never journaled.
    """
    project = Path(project)
    run_dir = project / MARCEL_DIR
    run_dir.mkdir(parents=True, exist_ok=True)
    with _locked(project):
        _ignore_run_dir(run_dir)
        _ignore_marcel_dir(project)
        _copy_templates(run_dir)
        state = load_state(project)
        if state:
            if state.get("status") != "active":  # first, so that no run is active without its mark
                _write_entry(project, "narration", "run", {"mode": mode})
            state = {**state, "status": "active", "session_id": None}
            _write_state(project, state)
            return state
        journal = run_dir / JOURNAL
        if (run_dir / STATE).exists() or (journal.exists() and journal.stat().st_size):
            _backup_run(run_dir)
        state = {
            "version": 1, "status": "active", "chapter": 1, "lang": lang, "mode": mode,
            "specs_dir": specs_dir, "test_command": None, "started_at": _now(), "server": None,
            "session_id": None,
        }
        journal.touch()
        _write_state(project, state)
    return state


def update_state(project: Path, **changes) -> dict:
    project = Path(project)
    _require_state(project)
    with _locked(project):
        state = {**_require_state(project), **changes}
        _write_state(project, state)
    return state


def adopt_session(project: Path, session_id: str) -> str | None:
    """Bind an unbound run to `session_id`; return the session the run is bound to (compare-and-set)."""
    project = Path(project)
    with _locked(project):
        state = _require_state(project)
        if state.get("session_id") is None:
            state = {**state, "session_id": session_id}
            _write_state(project, state)
        return state.get("session_id")


def _parse_entry(line: bytes) -> dict | None:
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    return entry if isinstance(entry, dict) and isinstance(entry.get("seq"), int) else None


def read(project: Path, since: int = 0) -> list[dict]:
    try:
        raw = (Path(project) / MARCEL_DIR / JOURNAL).read_bytes()
    except FileNotFoundError:
        return []
    entries = (_parse_entry(line) for line in raw.splitlines())
    return [entry for entry in entries if entry and entry["seq"] > since]


def _last_seq(journal) -> int:
    """Seq of the last valid line of an open journal, reading backwards from its end."""
    position = journal.seek(0, os.SEEK_END)
    pending = b""  # start of a line whose beginning is not read yet
    while position:
        step = min(position, max(4096, len(pending)))  # growing blocks for very long lines
        position -= step
        journal.seek(position)
        lines = (journal.read(step) + pending).split(b"\n")
        pending = lines.pop(0) if position else b""
        for line in reversed(lines):
            entry = _parse_entry(line)
            if entry:
                return entry["seq"]
    return 0


def _write_entry(project: Path, kind: str, type: str, data: dict) -> dict:
    """Append one line to the journal; the caller holds the lock."""
    with (project / MARCEL_DIR / JOURNAL).open("a+b", buffering=0) as fh:
        entry = {
            "seq": _last_seq(fh) + 1,
            "ts": _now("milliseconds"), "kind": kind, "type": type,
            "chapter": _require_state(project).get("chapter"), "data": data,
        }
        line = (json.dumps(entry) + "\n").encode()
        # isolate the leftover of a crashed write on its own line
        if fh.seek(0, os.SEEK_END):
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                line = b"\n" + line
        fh.write(line)
    return entry


def append(project: Path, kind: str, type: str, data: dict) -> dict:
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}, got {kind!r}")
    project = Path(project)
    _require_state(project)
    with _locked(project):
        return _write_entry(project, kind, type, data)


def append_once(project: Path, kind: str, type: str, data: dict, key: str) -> dict | None:
    """Like `append`, unless an entry of this kind and type already has the same `data[key]`.

    Looked up and written under one lock: concurrent hooks cannot both record it. None if skipped.
    """
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}, got {kind!r}")
    project = Path(project)
    _require_state(project)
    with _locked(project):
        for entry in read(project):
            known = entry.get("data")
            if ((entry.get("kind"), entry.get("type")) == (kind, type)
                    and isinstance(known, dict) and known.get(key) == data[key]):
                return None
        return _write_entry(project, kind, type, data)


_HIDDEN = "•••"
_QUOTED = r""""(?:\\.|[^"\\])*(?:"|$)|'[^']*(?:'|$)"""  # an unterminated quote runs to the end
_BARE = r"""[^\s"';&|\\]+|\\."""
# A whole shell word: abc"def" is one value. A quote followed by a separator does not open a new
# part, it closes the string around the assignment: -e "KEY=abc" "next".
_VALUE = (rf"""(?:{_QUOTED}|{_BARE})"""
          rf"""(?:{_BARE}|(?!["'](?:[\s;&|),\]}}>]|$))(?:{_QUOTED}))*""")
# Lazy scan up to a keyword inside a name. A lookahead is never re-entered, which avoids the
# quadratic backtracking of `name*KEYWORD name*` on runs such as "keykeykey...".
_SECRET_AHEAD = r"[A-Za-z0-9_\-]*?"
_MYSQL_PASSWORD = re.compile(rf"(?<!\S)(-p)(?=\S){_VALUE}")
_REDACTIONS = [
    # Bearer and Basic first, so that `Authorization=Bearer x` does not leave x behind.
    # Case-sensitive: "add basic auth" is prose.
    (re.compile(r"""\b((?:Bearer|Basic)\s+)(?:"[^"]*"|'[^']*'|[^\s"']+)"""), r"\1" + _HIDDEN),
    # quoted header: "X-Api-Key: value", keeping the authorization scheme if any
    (re.compile(
        rf"""(["'])(?={_SECRET_AHEAD}(?:KEY|TOKEN|SECRET|AUTH|PASSWORD))"""
        r"""([A-Za-z0-9_\-]+:[ \t]*(?:(?:Bearer|Basic|Token)[ \t]+)?)"""
        r"""(?!\1)\S(?:(?!\1)[^\r\n])*""", re.I), r"\1\2" + _HIDDEN),
    # password of a URL: scheme://user:password@host
    (re.compile(r"""(?<![A-Za-z0-9+.\-])([A-Za-z][A-Za-z0-9+.\-]*://[^\s/:@"']*:)[^\s/"']+(?=@)"""),
     r"\1" + _HIDDEN),
    # linear: one start per run (lookbehind), one scan for the keyword (lookahead), one for the name
    (re.compile(
        rf"(?<![A-Za-z0-9_\-])(?={_SECRET_AHEAD}(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|PWD|AUTH|CREDENTIAL))"
        rf"([A-Za-z0-9_\-]+=){_VALUE}", re.I), r"\1" + _HIDDEN),
    (re.compile(
        r"(--(?:password|token|secret|api-key|apikey|secret-key|access-token|auth-token)(?:=|\s+(?!--)))"
        + _VALUE, re.I), r"\1" + _HIDDEN),
    # unquoted secret header: -H apikey:value
    (re.compile(
        rf"(?<!\S)((?:-H|--header)(?:=|\s+))(?={_SECRET_AHEAD}(?:KEY|TOKEN|SECRET|AUTH|PASSWORD))"
        r"([A-Za-z0-9_\-]+:)[^\s\"';&|]+", re.I), r"\1\2" + _HIDDEN),
    # password of a user:password pair (curl -u, --user); a URL scheme (redis://) is not a user
    (re.compile(r"""(?<!\S)((?:-u|--user)(?:=|[ \t]*)(["'])[^\s:"'/]*:)(?!//)(?:(?!\2).)*"""),
     r"\1" + _HIDDEN),
    (re.compile(r"""(?<!\S)((?:-u|--user)(?:=|[ \t]*)[^\s:"'/]*:)(?!//)[^\s"';&|]+"""), r"\1" + _HIDDEN),
    # attached password of a MySQL client (-pVALUE), only within a mysql or mariadb command:
    # elsewhere -p is a port or a flag (ssh -p2222, cp -pR)
    (re.compile(r"""(?<![^\s;&|(/])(?:mysql\w*|mariadb\w*)(?=\s)(?:"[^"]*"|'[^']*'|[^;&|\n"'])*"""),
     lambda m: _MYSQL_PASSWORD.sub(r"\1" + _HIDDEN, m[0])),
    (re.compile(r"[A-Za-z0-9_\-]{32,}"), _HIDDEN),
]


def redact(command: str) -> str:
    """Hide secret-looking values of a shell command before it is journaled."""
    for pattern, replacement in _REDACTIONS:
        command = pattern.sub(replacement, command)
    return command


def _json_object(text: str) -> dict:
    value = json.loads(text)
    if not isinstance(value, dict):
        raise argparse.ArgumentTypeError("expected a JSON object")
    return value


def _assignment(text: str) -> tuple:
    key, separator, raw = text.partition("=")
    if not key or not separator:
        raise argparse.ArgumentTypeError(f"expected KEY=VALUE, got {text!r}")
    try:
        return key, json.loads(raw)
    except ValueError:
        return key, raw


def _printable(state: dict | None) -> dict | None:
    """State without the session key, which only the URL given by marcel_server.py carries."""
    if not state or not isinstance(state.get("server"), dict):
        return state
    server = {name: value for name, value in state["server"].items() if name != "key"}
    if isinstance(server.get("url"), str):
        server["url"] = server["url"].partition("?")[0]
    return {**state, "server": server}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="marcel_journal.py")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--project", required=True, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name):
        return commands.add_parser(name, parents=[common])

    init = command("init")
    init.add_argument("--lang", required=True)
    init.add_argument("--mode", required=True)
    init.add_argument("--specs-dir", default="docs/specs")
    narrate = command("narrate")
    narrate.add_argument("type")
    narrate.add_argument("--data", required=True, type=_json_object)
    command("chapter").add_argument("n", type=int)
    command("set").add_argument("changes", nargs="+", type=_assignment, metavar="KEY=VALUE")
    command("status")
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "init":
            result = _printable(init_run(args.project, args.lang, args.mode, args.specs_dir))
        elif args.command == "narrate":
            result = append(args.project, "narration", args.type, args.data)
        elif args.command == "chapter":
            update_state(args.project, chapter=args.n)
            result = append(args.project, "narration", "chapter", {"n": args.n})
        elif args.command == "set":
            result = _printable(update_state(args.project, **dict(args.changes)))
        else:
            result = _printable(load_state(args.project))
    except RuntimeError as error:
        parser.error(str(error))
    print(json.dumps(result))


if __name__ == "__main__":
    sys.exit(main())
