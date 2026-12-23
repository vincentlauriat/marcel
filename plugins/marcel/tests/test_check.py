"""Tests for skills/marcel/check.py: legacy and book formats, self-test, thread_index."""
import contextlib
import importlib.util
import io
import re
import shutil
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
_spec = importlib.util.spec_from_file_location("check", HERE.parent / "skills" / "marcel" / "check.py")
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

PLAN = "06-implementation-plan.md"
PRD = "01-prd.md"


class Base(unittest.TestCase):
    def specs(self, kind):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name) / kind
        shutil.copytree(FIXTURES / f"specs_{kind}", d)
        return d

    def edit(self, d, name, old, new, count=1):
        p = d / name
        text = p.read_text(encoding="utf-8")
        self.assertIn(old, text)
        p.write_text(text.replace(old, new) if count == 0 else text.replace(old, new, count), encoding="utf-8")

    def self_test(self, d):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = check.self_test(d)
        return code, out.getvalue().strip().splitlines()

    def assertError(self, errors, *parts):
        self.assertTrue(any(all(p in e for p in parts) for e in errors), f"no error with {parts}: {errors}")


class CheckTest(Base):
    def test_legacy_passes(self):
        d = self.specs("legacy")
        self.assertEqual(check.check(d), [])
        code, lines = self.self_test(d)
        self.assertEqual(code, 0, lines)
        self.assertEqual(lines[-1], "OK: self-test passed (6/6 mutations caught)")

    def test_book_passes(self):
        d = self.specs("book")
        self.assertEqual(check.check(d), [])
        code, lines = self.self_test(d)
        self.assertEqual(code, 0, lines)
        m = re.fullmatch(r"OK: self-test passed \((\d+)/\1 mutations caught\)", lines[-1])
        self.assertTrue(m, lines[-1])
        self.assertEqual(m.group(1), "10")

    def test_self_test_with_a_single_feature_id(self):
        d = self.specs("book")
        for fid in ("F2", "F3", "F4"):
            p = d / PRD
            text = re.sub(rf"^\|[^\n]*\| {fid} \|[^\n]*\n", "", p.read_text(encoding="utf-8"), flags=re.M)
            p.write_text(text, encoding="utf-8")
        for p in d.glob("*.md"):
            text = re.sub(r" \(F\d+(?:, F\d+)*\)", " (F1)", p.read_text(encoding="utf-8"))
            p.write_text(text, encoding="utf-8")
        plan = d / PLAN
        plan.write_text(re.sub(r"^\| (Live updates|Family invite) \|[^\n]*\n", "",
                               plan.read_text(encoding="utf-8"), flags=re.M), encoding="utf-8")
        self.assertEqual(check.check(d), [])
        code, lines = self.self_test(d)
        self.assertEqual((code, lines[-1]), (0, "OK: self-test passed (10/10 mutations caught)"), lines)

    def test_missing_id(self):
        d = self.specs("book")
        self.edit(d, PRD, "| Live updates | F2 |", "| Live updates |  |")
        self.assertError(check.check(d), "no thread id", "Live updates")

    def test_duplicate_id(self):
        d = self.specs("book")
        self.edit(d, PRD, "| Family invite | F3 |", "| Family invite | F2 |")
        self.assertError(check.check(d), "duplicate thread id 'F2'")

    def test_unknown_citation(self):
        d = self.specs("book")
        self.edit(d, "03-user-flows.md", "Copy the link (F3).", "Copy the link (F3, F9).")
        self.assertError(check.check(d), "'F9'", "03-user-flows.md")

    def test_citations_ignore_code(self):
        d = self.specs("book")
        self.edit(d, "03-user-flows.md", "## Entry points", "```\ncall (F9)\n```\n\n## Entry points")
        for p in d.glob("*.md"):
            p.write_text(p.read_text(encoding="utf-8").replace("Purchase history", "F1 sprint"), encoding="utf-8")
        self.assertEqual(check.check(d), [])

    def test_legacy_benefit_starting_with_an_id_is_not_an_id(self):
        d = self.specs("legacy")
        self.edit(d, PRD, "Everyone sees what to buy", "F1 sprint")
        self.assertEqual(check.thread_ids((d / PRD).read_text(encoding="utf-8")), {})
        self.assertEqual(check.check(d), [])

    STORY = "so that nobody forgets it (F1)."

    def test_uncited_must_feature(self):
        d = self.specs("book")
        self.edit(d, PRD, " (F1)", "", count=0)
        self.assertError(check.check(d), "F1", "user story")

    def test_story_line_alone_must_cite(self):
        d = self.specs("book")
        self.edit(d, PRD, self.STORY, "so that nobody forgets it.")  # the criterion still cites F1
        self.assertError(check.check(d), "F1", "user story")

    def test_revision_log_is_not_a_user_story(self):
        d = self.specs("book")
        self.edit(d, PRD, " (F1)", "", count=0)
        self.edit(d, PRD, "| Initial version |", "| Initial version (F1) |")
        self.assertError(check.check(d), "F1", "user story")

    def test_story_headings_in_each_language(self):
        for heading in ("User stories", "4. User Stories (v1)", "Récits utilisateur", "Histoires utilisateurs",
                        "Histórias de usuário", "Histórias do usuário", "Histórias de utilizador",
                        "Histórias do utilizador"):
            with self.subTest(heading=heading):
                d = self.specs("book")
                self.edit(d, PRD, "## User stories", f"## {heading}")
                self.edit(d, PRD, "- As a parent, I want to add", "### Parents first\n\n- As a parent, I want to add")
                self.assertEqual(check.check(d), [])  # sub-headings belong to the section
                self.edit(d, PRD, self.STORY, "so that nobody forgets it.")
                self.assertError(check.check(d), "F1", "user story")

    def test_unknown_story_heading_falls_back_to_any_citation(self):
        d = self.specs("book")
        self.edit(d, PRD, "## User stories", "## Historias de la familia")
        self.edit(d, PRD, self.STORY, "so that nobody forgets it.")
        self.assertEqual(check.check(d), [])

    def test_task_id_unresolved(self):
        for kind in ("legacy", "book"):
            with self.subTest(kind=kind):
                d = self.specs(kind)
                self.edit(d, PLAN, "| E3.2 |", "| E9.9 |")
                self.assertError(check.check(d), "E9.9", "must start the first cell of the task's row")
                previous = "E9.9"
                for item in ("existing: src/x.ts", "existant : src/x.ts", "existente: src/x.ts",
                             "existing: src/x.ts, E3.2"):
                    self.edit(d, PLAN, f"| {previous} |", f"| {item} |")
                    self.assertEqual(check.check(d), [], item)
                    previous = item

    def test_task_ids_accept_the_forms_real_plans_use(self):
        plan = ("| Task | Owner |\n|---|---|\n| E1.1 Align version | a |\n| **E1.2** | a |\n"
                "| ~~E2.1~~ done — E2.1 Decide | a |\n| E3.1: write | a |\n| See E4.4 | a |\n| [x] E5.1 done box | a |\n| [ ] E5.2 | a |\n")
        self.assertEqual(check.task_ids(plan), {"E1.1", "E1.2", "E2.1", "E3.1", "E5.1", "E5.2"})

    AUTH = "05-data-model.md"

    def authorization(self, d, section):
        """Replace the whole authorization section, up to the next H2."""
        p = d / self.AUTH
        text = p.read_text(encoding="utf-8")
        new = re.sub(r"^## Authorization rules\n.*?(?=^## |\Z)", lambda _: section + "\n\n", text, flags=re.M | re.S)
        self.assertNotEqual(new, text)
        p.write_text(new, encoding="utf-8")

    def test_authorization_under_sub_headings(self):
        for kind in ("legacy", "book"):
            with self.subTest(kind=kind):
                d = self.specs(kind)
                self.authorization(d, "## Authorization rules\n\nBy role.\n\n### Matrix\n\n"
                                      "Household and Item: every member.\n\n#### Members\n\nMember: the parents.")
                self.assertEqual(check.check(d), [])

    def test_every_authorization_section_counts(self):
        for kind in ("legacy", "book"):
            with self.subTest(kind=kind):
                d = self.specs(kind)
                self.authorization(d, "## Permissions overview\n\nParents decide.\n\n## Dates\n\nNone.\n\n"
                                      "## Authorization rules\n\nHousehold, Member and Item: every member.")
                self.assertEqual(check.check(d), [])
                # a matrix may be drawn in a code block
                self.authorization(d, "## Authorization rules\n\n```\nHousehold Member Item\n```")
                self.assertEqual(check.check(d), [])

    def test_an_entity_without_access_rule_is_still_found(self):
        for title in (None, "# Data model and permissions"):
            with self.subTest(title=title):
                d = self.specs("book")
                if title:  # the document's own title is not a section: it would hold every entity
                    p = d / self.AUTH
                    p.write_text(re.sub(r"\A# .*", title, p.read_text(encoding="utf-8")), encoding="utf-8")
                self.authorization(d, "## Permissions overview\n\nHousehold: parents.\n\n## Authorization rules\n\n"
                                      "### Matrix\n\nMember: parents.")
                self.assertEqual(check.check(d), ["05-data-model.md: entity 'Item' not named in the authorization section"])

    def test_byte_order_mark(self):
        for kind in ("legacy", "book"):
            with self.subTest(kind=kind):
                d = self.specs(kind)
                plain = check.thread_index(d)
                for p in d.glob("*.md"):
                    p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())
                self.assertEqual(check.check(d), [])
                code, lines = self.self_test(d)
                self.assertEqual(code, 0, lines)
                self.assertEqual(check.thread_index(d), plain)
        (d / PRD).write_bytes(b"\xef\xbb\xbf")
        self.assertEqual(check.check(d), ["01-prd.md: missing or empty"])

    def test_heading_skip(self):
        for kind in ("book", "legacy"):
            with self.subTest(kind=kind):
                d = self.specs(kind)
                self.edit(d, PRD, "### Parents", "#### Parents")
                if kind == "book":
                    self.assertError(check.check(d), "heading level", PRD)
                else:
                    self.assertEqual(check.check(d), [])

    def test_single_h1_first(self):
        d = self.specs("book")
        self.edit(d, PRD, "## Target users", "# Target users")
        self.assertError(check.check(d), "H1", PRD)

    def test_purpose_missing(self):
        d = self.specs("book")
        p = d / "02-trd.md"
        lines = p.read_text(encoding="utf-8").split("\n")
        del lines[2]
        p.write_text("\n".join(lines), encoding="utf-8")
        self.assertError(check.check(d), "purpose", "02-trd.md")


class ThreadIndexTest(Base):
    def features(self, kind):
        return {f["name"]: f for f in check.thread_index(self.specs(kind))["features"]}

    def test_thread_index_book(self):
        index = check.thread_index(self.specs("book"))
        self.assertEqual([d["file"] for d in index["docs"]], check.FILES)
        self.assertTrue(all(d["exists"] for d in index["docs"]))
        self.assertEqual(index["docs"][1]["title"], "Basket — product requirements")
        self.assertEqual([f["id"] for f in index["features"]], ["F1", "F2", "F3", "F4"])
        f1 = index["features"][0]
        self.assertEqual((f1["name"], f1["priority"], f1["benefit"]),
                         ("Shared list", "P0", "Everyone sees what to buy"))
        self.assertIn("As a parent, I want to add an item, so that nobody forgets it (F1).", f1["stories"])
        self.assertFalse(any("|" in s for s in f1["stories"]))
        self.assertEqual(f1["screens"], [{"name": "Sign-in", "purpose": "Enter the household by email link"},
                                         {"name": "List", "purpose": "See, add and tick items"}])
        self.assertEqual(f1["entities"], [{"name": "Household", "description": "a family sharing one list."},
                                          {"name": "Item", "description": "something to buy, open or ticked."}])
        self.assertEqual(f1["tasks"], [
            {"id": "E2.1", "text": "Create the database schema", "done": "migration runs"},
            {"id": "E3.1", "text": "Build the list screen (F1)", "done": "an item can be added and ticked"}])
        self.assertEqual(f1["existing"], [])
        p2 = index["features"][3]
        self.assertEqual((p2["screens"], p2["entities"], p2["tasks"]), ([], [], []))

    def test_thread_index_legacy(self):
        legacy, book = self.features("legacy"), self.features("book")
        self.assertEqual(list(legacy), list(book))
        for name, f in legacy.items():
            self.assertIsNone(f["id"])
            self.assertEqual(f["stories"], [])
            for key in ("benefit", "screens", "entities"):
                self.assertEqual(f[key], book[name][key], key)
            self.assertEqual([(t["id"], t["done"]) for t in f["tasks"]],
                             [(t["id"], t["done"]) for t in book[name]["tasks"]])

    def test_existing_items_and_separate_id_column(self):
        d = self.specs("book")
        self.edit(d, PLAN, "| E3.2 |", "| existant : src/live.ts, E3.2, E9.9 |")
        self.edit(d, PLAN, "| Task | Owner or agent |", "| ID | Task | Owner or agent |", count=0)
        self.edit(d, PLAN, "|---|---|---|---|---|---|\n", "|---|---|---|---|---|---|---|\n", count=0)
        p = d / PLAN
        p.write_text(re.sub(r"^\| (E\d\.\d) ", r"| \1 | ", p.read_text(encoding="utf-8"), flags=re.M),
                     encoding="utf-8")
        f2 = check.thread_index(d)["features"][1]
        self.assertEqual(f2["existing"], ["existant : src/live.ts"])
        self.assertEqual(f2["tasks"], [{"id": "E3.2", "text": "Push changes to open phones (F2)",
                                        "done": "second phone updates in 5 s"}])

    def test_existing_paths_are_kept_as_written(self):
        cases = {
            "existing: src/pkg/__init__.py": ["existing: src/pkg/__init__.py"],
            "existing: `src/__tests__/a.ts`": ["existing: src/__tests__/a.ts"],
            "existant : app/**/*.ts": ["existant : app/**/*.ts"],
            "existing: app/**/*.ts, util.ts": ["existing: app/**/*.ts", "existing: util.ts"],
            "`existente: a/_b_.py`, E3.2, `c.py`": ["existente: a/_b_.py", "existente: c.py"],
            "**existing:** src/a.ts": ["existing: src/a.ts"],
            "**existing**: src/a.ts": ["existing: src/a.ts"],
            "_existing:_ src/a.ts": ["existing: src/a.ts"],
            "**Existing:** a.ts, util.ts": ["Existing: a.ts", "Existing: util.ts"],
            "`existing:` src/a.ts": ["existing: src/a.ts"],
            "**existing: src/a.ts**": ["existing: src/a.ts"],
            "**existing:** **/*.ts": ["existing: **/*.ts"],
            "**existing**: **/*.ts": ["existing: **/*.ts"],
            "_existing:_ src/pkg/__init__.py": ["existing: src/pkg/__init__.py"],
            "**existant :** src/a.ts": ["existant : src/a.ts"],
            "**existant** : **/*.ts": ["existant : **/*.ts"],
            "_existente:_ a.ts, util.ts": ["existente: a.ts", "existente: util.ts"],
            "`existente`: src/__tests__/a.ts": ["existente: src/__tests__/a.ts"],
        }
        for cell, expected in cases.items():
            with self.subTest(cell=cell):
                d = self.specs("book")
                self.edit(d, PLAN, "| E3.2 |", f"| {cell} |")
                self.assertEqual(check.thread_index(d)["features"][1]["existing"], expected)

    def test_thread_index_partial(self):
        d = self.specs("book")
        (d / "05-data-model.md").unlink()
        plan = (d / PLAN).read_text(encoding="utf-8")
        (d / PLAN).write_text(plan[:plan.index("second phone") + 6], encoding="utf-8")
        index = check.thread_index(d)
        self.assertEqual([f["entities"] for f in index["features"]], [[], [], [], []])
        self.assertFalse(index["docs"][5]["exists"])
        self.assertIsNone(index["docs"][5]["title"])
        self.assertEqual(index["features"][1]["tasks"], [])

    def test_thread_index_truncated_task_row_invents_nothing(self):
        d = self.specs("book")
        self.edit(d, PLAN, "| live channel | second phone updates in 5 s | E3.1 |", "| live chan")
        f2 = check.thread_index(d)["features"][1]
        self.assertEqual([t["done"] for t in f2["tasks"]], [""])

    def test_thread_index_never_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            for d in (Path(tmp), Path(tmp) / "nowhere"):
                index = check.thread_index(d)
                self.assertEqual((len(index["docs"]), index["features"]), (7, []))
        d = self.specs("book")
        for name in check.FILES:
            (d / name).write_bytes(b"\xff\xfe| x | P0 |\n|")
        check.thread_index(d)
        (d / PRD).write_bytes(b"")
        (d / PLAN).unlink()
        (d / PLAN).mkdir()
        self.assertEqual(check.thread_index(d)["features"], [])


if __name__ == "__main__":
    unittest.main()
