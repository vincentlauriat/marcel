#!/usr/bin/env python3
"""Verify the seven Marcel documents (overview + six).

Usage:
    python3 -I check.py <specs-dir>              check the documents
    python3 -I check.py <specs-dir> --self-test  prove the checker catches failures

Exit code 0 = all checks pass, 1 = at least one failure. Feature and traceability
tables are recognised by their content (P0/P1/P2 cells), not by their headings; the
screen list is the table of 03-user-flows.md whose first header cell is "Screen"
(or its translation, see SCREEN_HEADER).

Book format: when the PRD features table gives thread ids (F1, F2...) in its second
column, the ids, their citations, the heading levels and the purpose paragraph under
each H1 are checked too. Documents without ids are only checked as before.
"""
import re
import shutil
import sys
import tempfile
from pathlib import Path

FILES = ["00-overview.md", "01-prd.md", "02-trd.md", "03-user-flows.md", "04-design-brief.md",
         "05-data-model.md", "06-implementation-plan.md"]
ENCODING = "utf-8-sig"  # some editors start a file with a byte order mark
PRIO = re.compile(r"^P[0-2]$")
AUTH_HEADING = re.compile(r"authori[sz]ation|autorisation|autoriza[cç]|permiss|droits d|contro(lo|le) de acesso|regras de acesso", re.I)
MERMAID_START = re.compile(
    r"^(graph|flowchart|sequenceDiagram|classDiagram|stateDiagram(-v2)?|erDiagram|"
    r"journey|gantt|pie|mindmap|timeline|C4Context|quadrantChart|gitGraph)\b")
# Closed list: the first header cell of the UserFlows screen table, optionally followed
# by "list"/"liste" or a parenthesis, e.g. "Screen", "Screens (UserFlows)", "Écran".
SCREEN_HEADER = re.compile(
    r"^(screens?|écrans?|ecr[ãa]s?|pantallas?|telas?|schermat[ae]|schermi|bildschirme?|ansichte?n?|surfaces?|superf[ií]cies?)"
    r"(\s+(list|liste|lista))?(\s*\(.*\))?$", re.I)

THREAD_ID = re.compile(r"F\d+")
CITATION = re.compile(r"\((F\d+(?:,\s*F\d+)*)\)")
TASK_ID = re.compile(r"E\d+\.\d+")
# A task row starts with its id, possibly struck through or ticked: "~~E2.1~~ done".
TASK_ROW = re.compile(r"^\W*(?:\[[ xX]\]\W*)?(E\d+\.\d+)(?!\w|\.\d)")
# The marker word of an existing item, possibly emphasised or code-ticked.
EXISTING = re.compile(r"((?:\*|_|`)*)(existing|existant|existente)", re.I)
# Closed list: the PRD heading of the user stories section (en, fr, pt-BR, pt-PT),
# optionally numbered or followed by a parenthesis.
STORY_HEADING = re.compile(
    r"^(\d+(\.\d+)*[.)]?\s+)?"
    r"(user\s+stor(y|ies)"
    r"|(récits?|histoires?)\s+(d['’]\s*|des\s+)?utilisateurs?"
    r"|hist[óo]rias?\s+d[eo]s?\s+(usu[áa]rios?|utilizador(es)?))"
    r"(\s*\(.*\))?\s*:?$", re.I)
HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*))?$")
NOT_PROSE = re.compile(r"[#|\-*>]|\d+\.|```|~~~")
PURPOSE_MIN = 40
TASK_HEADER = re.compile(r"task|tâche|tarefa", re.I)
DONE_HEADER = re.compile(r"done|fini|termin|conclu|pronto|crit[eèé]r", re.I)


def plain(cell):
    """Strip markdown emphasis and code ticks so '**Name**' matches 'Name'.

    Underscores are removed only when they wrap a word ('_Name_'), never inside
    one, so snake_case names such as 'plant_day' survive.
    """
    cell = cell.replace("\\_", "_")
    cell = re.sub(r"[*`]+", "", cell)
    cell = re.sub(r"(?<!\w)(_+)(?=\S)(.+?)(?<=\S)\1(?!\w)", r"\2", cell)
    return cell.strip()


def tables(text):
    """Yield each markdown table as a list of rows (list of stripped cells), separator row removed."""
    block = []
    for line in text.splitlines() + [""]:
        if line.lstrip().startswith("|"):
            block.append(line.strip())
        elif block:
            rows = [[plain(c) for c in r.strip("|").split("|")] for r in block]
            yield [r for r in rows if not all(re.fullmatch(r":?-{2,}:?", c) for c in r)]
            block = []


def sections(text):
    """Return [(heading, body)] split on markdown headings."""
    parts = re.split(r"^(#{1,6} .*)$", text, flags=re.M)
    return [(parts[i].lstrip("# ").strip(), parts[i + 1]) for i in range(1, len(parts) - 1, 2)]


def items(cell):
    return [i.strip() for i in cell.split(",") if i.strip()]


def strip_fences(text):
    """Blank out fenced code blocks, keeping the number of lines."""
    out, fence = [], None
    for line in text.split("\n"):
        m = re.match(r"\s*(`{3,}|~{3,})(.*)$", line)
        if fence is None:
            if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
                fence = m.group(1)
                line = ""
        else:
            if m and m.group(1).startswith(fence) and not m.group(2).strip():
                fence = None
            line = ""
        out.append(line)
    return "\n".join(out)


def headings(text):
    """[(line index, level, title)] of the headings outside fenced code."""
    found = []
    for i, line in enumerate(strip_fences(text).split("\n")):
        m = HEADING.match(line)
        if m:
            found.append((i, len(m.group(1)), plain((m.group(2) or "").strip().rstrip("#"))))
    return found


def feature_rows(prd):
    """Rows of the PRD features table(s): at least 3 cells, the last one a priority."""
    return [r for t in tables(strip_fences(prd)) for r in t if len(r) >= 3 and PRIO.match(r[-1])]


def thread_ids(prd):
    """{feature: thread id}, from the second column of the PRD features table."""
    return {r[0]: r[1] for r in feature_rows(prd) if THREAD_ID.fullmatch(r[1])}


def citing_lines(prd):
    """[(line, cited ids)] of the PRD, leaving out headings, code and the features table."""
    found = []
    for line in strip_fences(prd).split("\n"):
        line = line.strip()
        ids = {i.strip() for group in CITATION.findall(line) for i in group.split(",")}
        if not ids or HEADING.match(line):
            continue
        if line.startswith("|"):
            cells = [plain(c) for c in line.strip("|").split("|")]
            if len(cells) >= 3 and PRIO.match(cells[-1]):
                continue
        found.append((plain(re.sub(r"^([-*+]|\d+[.)])\s+", "", line)), ids))
    return found


def section_text(text, heading):
    """Text under every heading that `heading` matches, sub-headings included; None if there is
    none. The title of the document only counts for the lines before the next heading: everything
    is under it."""
    lines = text.split("\n")
    found = headings(text)
    parts = None
    for n, (start, level, title) in enumerate(found):
        if heading.search(title):
            whole = n == 0 and level == 1
            end = next((i for i, other, _ in found[n + 1:] if whole or other <= level), len(lines))
            parts = (parts or []) + lines[start + 1:end]
    return None if parts is None else "\n".join(parts)


def existing_marker(item):
    """(marker, path) when a raw item starts with 'existing:', else None. Emphasis or ticks
    around the marker are dropped (closed before or after the colon, or around the whole
    item); those belonging to the path are left alone."""
    m = EXISTING.match(item)
    if not m:
        return None
    close = "".join(reversed(re.findall(r"\*\*|__|\*|_|`", m.group(1))))
    rest = item[m.end():]
    ticks = re.escape(close)
    colon = re.match(rf"(\s*){ticks}(\s*):", rest) or re.match(rf"(\s*)(\s*):{ticks}", rest)
    if colon:
        path = rest[colon.end():]
    else:
        colon = re.match(r"(\s*)(\s*):", rest)
        if not colon:
            return None
        path = rest[colon.end():]
        if close and path.endswith(close):
            path = path[:-len(close)]
    return f"{m.group(2)}{colon.group(1)}{colon.group(2)}:", path


def existing_items(cell):
    """'existing: path' items of a raw Tasks cell. Paths are kept as written, without
    wrapping backticks; after a marker, items that are not task ids are further paths."""
    found, marker = [], None
    for item in items(cell):
        marked = existing_marker(item)
        if marked:
            marker, path = marked
        elif marker and not TASK_ROW.match(plain(item)) and item not in ("—", "-"):
            path = item
        else:
            continue
        path = path.strip().strip("`")
        if path:
            found.append(f"{marker} {path}")
    return found


def task_rows(plan):
    """{task id: (header row, row)} for every table row whose first cell starts with a task id."""
    found = {}
    for t in tables(strip_fences(plan)):
        for r in t:
            m = TASK_ROW.match(r[0])
            if m and not (len(r) >= 5 and PRIO.match(r[1])):
                found.setdefault(m.group(1), (t[0], r))
    return found


def task_ids(plan):
    """Ids of the tasks defined in the plan's tables."""
    return set(task_rows(plan))


def entity_lines(data):
    """[(name, description)] of the first section of DataModel holding '- **Name** —' lines."""
    for _, body in sections(data):
        found = re.findall(r"^- \*\*(.+?)\*\*\s+—(.*)$", body, flags=re.M)
        if found:
            return [(plain(name), plain(text)) for name, text in found]
    return []


def book_errors(docs):
    """Rules that apply only when the PRD declares thread ids."""
    errors = []
    prd = docs["01-prd.md"]
    ids = []
    for r in feature_rows(prd):
        if THREAD_ID.fullmatch(r[1]):
            ids.append(r[1])
        else:
            errors.append(f"01-prd.md: feature '{r[0]}' has no thread id")
    for i in sorted({i for i in ids if ids.count(i) > 1}):
        errors.append(f"01-prd.md: duplicate thread id '{i}'")

    # A recognised stories section is the only place that counts; in other languages,
    # any citing line does, rather than reporting a false error.
    section = section_text(prd, STORY_HEADING)
    cited = {i for _, line_ids in citing_lines(prd if section is None else section) for i in line_ids}
    must = prd_must(prd)
    for name, i in thread_ids(prd).items():
        if name in must and i not in cited:
            errors.append(f"01-prd.md: feature '{name}' ({i}) is not cited by any user story")

    for name, text in docs.items():
        unknown = {i.strip() for group in CITATION.findall(strip_fences(text))
                   for i in group.split(",")} - set(ids)
        for i in sorted(unknown):
            errors.append(f"{name}: cites unknown thread id '{i}'")

        found = headings(text)
        for (_, above, _), (_, level, title) in zip(found, found[1:]):
            if level > above + 1:
                errors.append(f"{name}: heading level jumps from H{above} to H{level} at '{title}'")
        lines = text.split("\n")
        first = next((i for i, l in enumerate(lines) if l.strip()), 0)
        if [h[0] for h in found if h[1] == 1] != [first]:
            errors.append(f"{name}: needs exactly one H1 heading, as the first line")
            continue
        block = next((l.strip() for l in lines[first + 1:] if l.strip()), "")
        if len(block) < PURPOSE_MIN or NOT_PROSE.match(block):
            errors.append(f"{name}: no purpose paragraph under the H1 (a line of at least "
                          f"{PURPOSE_MIN} characters)")
    return errors


def check(d):
    errors = []
    docs = {}
    for name in FILES:
        p = d / name
        text = p.read_text(encoding=ENCODING) if p.is_file() else ""
        if not text.strip():
            errors.append(f"{name}: missing or empty")
        else:
            docs[name] = text
    if errors:
        return errors

    for name, text in docs.items():
        if "{{" in text:
            errors.append(f"{name}: unresolved placeholder '{{{{'")
        errors += mermaid_errors(name, text)

    for other in FILES[1:]:
        if other not in docs["00-overview.md"]:
            errors.append(f"00-overview.md: does not link {other}")

    must = prd_must(docs["01-prd.md"])
    if not must:
        errors.append("01-prd.md: no P0/P1 feature row found")

    # Screens from UserFlows: first-column cells of the table(s) headed "Screen".
    screens = {r[0] for t in tables(docs["03-user-flows.md"])
               if t and SCREEN_HEADER.match(t[0][0]) for r in t[1:] if r}
    if not screens:
        errors.append("03-user-flows.md: no screen table found (first header cell 'Screen')")

    entities = [name for name, _ in entity_lines(docs["05-data-model.md"])]
    if not entities:
        errors.append("05-data-model.md: no '- **Entity** — ...' line found")

    trace = traceability(docs["06-implementation-plan.md"])
    for f in sorted(must):
        row = trace.get(f)
        if row is None:
            errors.append(f"06-implementation-plan.md: traceability row missing for feature '{f}'")
            continue
        if row[1] != prd_features(docs["01-prd.md"])[f]:
            errors.append(f"06-implementation-plan.md: priority {row[1]} for '{f}' differs from the PRD")
        if not row[2] or not row[-1]:
            errors.append(f"06-implementation-plan.md: empty Screens or Tasks cell for '{f}'")
        for s in items(row[2]):
            if s not in screens:
                errors.append(f"06-implementation-plan.md: screen '{s}' (feature '{f}') not found in the "
                              "03-user-flows.md screen table(s) (first header cell 'Screen')")
        for e in items(row[3]):
            if e not in ("—", "-") and e not in entities:
                errors.append(f"06-implementation-plan.md: entity '{e}' (feature '{f}') not found in 05-data-model.md")
    rows = [r[0] for t in tables(docs["06-implementation-plan.md"]) for r in t
            if len(r) >= 5 and PRIO.match(r[1])]
    for f in sorted({f for f in rows if rows.count(f) > 1}):
        errors.append(f"06-implementation-plan.md: duplicate traceability row for '{f}'")

    defined = task_ids(docs["06-implementation-plan.md"])
    for f, row in trace.items():
        for t in items(row[-1]):
            if TASK_ID.fullmatch(t) and t not in defined:
                errors.append(f"06-implementation-plan.md: task '{t}' (feature '{f}') not found in the "
                              "plan's task tables: the id must start the first cell of the task's row")

    # The authorization section(s) name every entity.
    auth = section_text(docs["05-data-model.md"], AUTH_HEADING)
    if auth is None:
        errors.append("05-data-model.md: no authorization section found")
    else:
        for e in entities:
            if not re.search(rf"(?<![\w-]){re.escape(e)}(?![\w-])", auth.replace("\\_", "_")):
                errors.append(f"05-data-model.md: entity '{e}' not named in the authorization section")

    if thread_ids(docs["01-prd.md"]):
        errors += book_errors(docs)
    return errors


def task_entry(task_id, header, row):
    """{id, text, done} of a task row; columns are found from the header."""
    def column(regex):
        return next((i for i, h in enumerate(header) if i and regex.search(h)), None)

    def cell(i):
        return row[i] if i is not None and i < len(row) else ""

    text = row[0][TASK_ROW.match(row[0]).end():].replace("~~", "").lstrip(" :—–-.)").rstrip()
    if not text:
        i = column(TASK_HEADER)
        text = cell(i if i is not None else 1 if len(header) >= 7 else None)
    done = column(DONE_HEADER)
    if done is None and len(header) >= 6:
        done = len(header) - 2
    return {"id": task_id, "text": text, "done": cell(done)}


def read_doc(path):
    """Text of a document, or None when it cannot be read."""
    try:
        return path.read_text(encoding=ENCODING, errors="replace")
    except OSError:
        return None


def thread_index(d):
    """What each feature is made of, across the documents. Never raises on bad documents."""
    texts = {name: read_doc(d / name) for name in FILES}
    docs = [{"file": name, "exists": text is not None,
             "title": next((title for _, level, title in headings(text or "") if level == 1), None)}
            for name, text in texts.items()]
    prd, flows, data, plan = (texts[n] or "" for n in (
        "01-prd.md", "03-user-flows.md", "05-data-model.md", "06-implementation-plan.md"))

    screens = {r[0]: r[1] if len(r) > 1 else "" for t in tables(flows)
               if t and SCREEN_HEADER.match(t[0][0]) for r in t[1:]}
    entities = dict(entity_lines(data))
    tasks = task_rows(plan)
    trace = traceability(plan)
    book = bool(thread_ids(prd))
    stories = citing_lines(prd) if book else []
    benefit = 2 if book else 1  # the ID column shifts the benefit, for every row

    features = {}
    for r in feature_rows(prd):
        row = trace.get(r[0])
        cells = [items(row[2]), items(row[3]), items(row[-1])] if row else [[], [], []]
        # Paths are read from the raw line: plain() would eat '__' and '**' in them.
        raw_tasks = trace_line(plan, r[0]).strip().strip("|").split("|")[-1] if row else ""
        feature_id = r[1] if THREAD_ID.fullmatch(r[1]) else None
        features[r[0]] = {
            "id": feature_id,
            "name": r[0],
            "priority": r[-1],
            "benefit": r[benefit] if benefit < len(r) - 1 else "",
            "stories": [line for line, ids in stories if feature_id in ids],
            "screens": [{"name": s, "purpose": screens[s]} for s in cells[0] if s in screens],
            "entities": [{"name": e, "description": entities[e]} for e in cells[1] if e in entities],
            "tasks": [task_entry(t, *tasks[t]) for t in cells[2] if t in tasks],
            "existing": existing_items(raw_tasks.strip()),
        }
    return {"docs": docs, "features": list(features.values())}


def prd_features(prd):
    """{feature: priority} of the PRD: any table row whose last cell is a priority."""
    return {r[0]: r[-1] for t in tables(prd) for r in t if len(r) >= 3 and PRIO.match(r[-1])}


def prd_must(prd):
    """P0/P1 feature names of the PRD."""
    return {f for f, p in prd_features(prd).items() if p in ("P0", "P1")}


def traceability(plan):
    """Traceability rows of ImplementationPlan: >= 5 cells, 2nd cell P0/P1/P2."""
    return {r[0]: r for t in tables(plan) for r in t if len(r) >= 5 and PRIO.match(r[1])}


def drop_line(text, line):
    """Remove the first line equal to `line`, whatever its line ending (or none, at end of file)."""
    lines = text.splitlines(keepends=True)
    for i, l in enumerate(lines):
        if l.rstrip("\r\n") == line:
            return "".join(lines[:i] + lines[i + 1:])
    return text


def trace_line(plan, feature):
    """Raw markdown line of the traceability row for `feature`."""
    for line in plan.splitlines():
        cells = [plain(c) for c in line.strip().strip("|").split("|")]
        if line.lstrip().startswith("|") and len(cells) >= 5 and cells[0] == feature and PRIO.match(cells[1]):
            return line
    raise ValueError(feature)


def unused_task_id(plan):
    n = 999
    while f"E{n}.{n}" in task_ids(plan):
        n += 1
    return f"E{n}.{n}"


def blank_thread_id(prd):
    """A feature row loses its id; with a single id, a copy without id is added instead
    (blanking the only id would turn the book rules off)."""
    lines = prd.split("\n")
    found = []
    for i, line in enumerate(strip_fences(prd).split("\n")):
        cells = [plain(c) for c in line.strip().strip("|").split("|")]
        if (line.lstrip().startswith("|") and len(cells) >= 3 and PRIO.match(cells[-1])
                and THREAD_ID.fullmatch(cells[1])):
            found.append(i)
    cells = lines[found[0]].split("|")
    cells[2] = " "  # cells[0] is what precedes the first '|'
    blanked = "|".join(cells)
    if len(found) > 1:
        lines[found[0]] = blanked
    else:
        lines.insert(found[0] + 1, blanked)
    return "\n".join(lines)


def drop_purpose(text):
    """Remove everything between the H1 and the next heading."""
    lines = text.split("\n")
    at = [i for i, _, _ in headings(text)]
    end = at[1] if len(at) > 1 else len(lines)
    return "\n".join(lines[:at[0] + 1] + [""] + lines[end:])


def mermaid_errors(name, text):
    errs = []
    for m in re.finditer(r"```mermaid\n(.*?)```", text, flags=re.S):
        body = m.group(1).strip()
        if not MERMAID_START.match(body):
            errs.append(f"{name}: mermaid block does not start with a known diagram type")
        if body.startswith("erDiagram"):
            continue  # cardinality operators (||--o{) are legitimately unbalanced
        body = re.sub(r'"[^"]*"', "", body)  # ignore quoted labels
        for a, b in ("()", "[]", "{}"):
            if body.count(a) != body.count(b):
                errs.append(f"{name}: mermaid block has unbalanced '{a}{b}'")
    if text.count("```") % 2:
        errs.append(f"{name}: odd number of ``` fences")
    return errs


def self_test(d):
    """Mutate copies of the real documents; every mutation must make check() fail."""
    for raw, want in (("**Name**", "Name"), ("`plant_day`", "plant_day"), ("_Name_", "Name"),
                      ("**`plant_day`**", "plant_day"), ("plant\\_day", "plant_day"), ("_meta", "_meta"),
                      ("`_id`", "_id")):
        if plain(raw) != want:
            print(f"FAIL plain({raw!r}) = {plain(raw)!r}, expected {want!r}")
            return 1
    for regex, heading, want in ((SCREEN_HEADER, "Screen", True), (SCREEN_HEADER, "Écrans", True),
                                 (SCREEN_HEADER, "Tela", True), (SCREEN_HEADER, "Ecrã", True),
                                 (SCREEN_HEADER, "Ecrãs (UserFlows)", True), (SCREEN_HEADER, "Ação", False),
                                 (AUTH_HEADING, "Authorization rules", True), (AUTH_HEADING, "Droits d'accès", True),
                                 (AUTH_HEADING, "Regras de autorização", True), (AUTH_HEADING, "Permissões", True),
                                 (AUTH_HEADING, "Controlo de acessos", True), (AUTH_HEADING, "Controle de acesso", True),
                                 (AUTH_HEADING, "Fluxo de autenticação", False)):
        if bool(regex.search(heading)) != want:
            print(f"FAIL heading {heading!r}: expected match={want}")
            return 1
    errs = check(d)
    if errs:
        for e in errs:
            print("FAIL", e)
        print("self-test needs a passing baseline; fix the documents first")
        return 1
    plan = (d / "06-implementation-plan.md").read_text(encoding=ENCODING)
    must = prd_must((d / "01-prd.md").read_text(encoding=ENCODING))
    feature = next((f for f in sorted(must) if f in traceability(plan)), None)
    if feature is None:
        print("self-test needs a traceability row for a P0/P1 feature of the PRD")
        return 1
    row = trace_line(plan, feature)
    cells = row.split("|")
    cells[3] = " Nonexistent screen "  # cells[0] is the empty text before the first '|'
    bad_screen = "|".join(cells)
    mutations = {
        "placeholder inserted": ("02-trd.md", lambda t: t + "\n{{test}}\n"),
        "empty file": ("04-design-brief.md", lambda t: ""),
        "overview link removed": ("00-overview.md", lambda t: t.replace("06-implementation-plan.md", "")),
        "traceability row removed": ("06-implementation-plan.md", lambda t: drop_line(t, row)),
        "unknown screen in traceability": ("06-implementation-plan.md", lambda t: t.replace(row, bad_screen, 1)),
    }
    head = row.rstrip()
    head = head[:-1] if head.endswith("|") else head
    bad_task = f"{head.rsplit('|', 1)[0]}| {unused_task_id(plan)} |"
    mutations["task id in traceability not defined"] = (
        "06-implementation-plan.md", lambda t: t.replace(row, bad_task, 1))
    ids = thread_ids((d / "01-prd.md").read_text(encoding=ENCODING))
    if ids:
        unknown = f"F{max(int(i[1:]) for i in ids.values()) + 1}"
        mutations.update({
            "thread id removed": ("01-prd.md", blank_thread_id),
            "unknown thread id cited": ("03-user-flows.md", lambda t: t + f"\n({unknown})\n"),
            "heading level skipped": ("02-trd.md", lambda t: t + "\n## x\n\n#### y\n"),
            "purpose paragraph removed": ("02-trd.md", drop_purpose),
        })
    bad = 0
    for label, (fname, fn) in mutations.items():
        with tempfile.TemporaryDirectory() as tmp:
            cp = Path(tmp)
            for f in FILES:
                shutil.copy(d / f, cp / f)
            (cp / fname).write_text(fn((cp / fname).read_text(encoding=ENCODING)), encoding="utf-8")
            caught = bool(check(cp))
        print(f"{'OK  ' if caught else 'FAIL'} checker catches: {label}")
        bad += not caught
    n = len(mutations)
    print(f"OK: self-test passed ({n}/{n} mutations caught)" if not bad
          else f"self-test FAILED ({bad}/{n} mutations not caught)")
    return 1 if bad else 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        sys.exit(__doc__)
    root = Path(args[0])
    if "--self-test" in sys.argv:
        sys.exit(self_test(root))
    errs = check(root)
    for e in errs:
        print("FAIL", e)
    print("OK: all checks pass" if not errs else f"{len(errs)} problem(s)")
    sys.exit(1 if errs else 0)
