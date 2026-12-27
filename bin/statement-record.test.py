#!/usr/bin/env python3
# Tests for statement-record. Run: python3 bin/statement-record.test.py
# A fake lake stands in for Lean, and every package, check and reading is
# invented here. LeanTest runs the real Lean, and is skipped without one.
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "statement-record"
spec = importlib.util.spec_from_loader("statement_record", importlib.machinery.SourceFileLoader("statement_record", str(ENGINE)))
sr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sr)

BOOK = '''/-! A made-up book. -/

-- How many legs.
def legs (n : Nat) : Nat := 4 * n

theorem legs_two : legs 2 = 8 := rfl

theorem legs_pos (n : Nat) (h : 0 < n) : 0 < legs n := by
  sorry

theorem legs_open : legs 3 = 12 := by
  sorry

theorem legs_cheat : legs 1 = 5 := cheat
'''

# Answers as Lake would: `build` by $FAKE_BUILD, `env` with the source path,
# `env lean` with $FAKE_THEOREMS written where the script asks. Each call is kept.
LAKE = r'''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_CALLS"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
if sys.argv[1] == "build":
    sys.exit(int(os.environ.get("FAKE_BUILD", "0")))
if sys.argv[2:] == []:
    print("LEAN_SRC_PATH=" + os.getcwd() + ":" + os.getcwd() + "/.lake/packages/mathlib")
    sys.exit(0)
open(os.environ["FAKE_SCRIPT"], "w").write(open(sys.argv[3]).read() + "\n--ENV " + os.environ["STATEMENT_RECORD_ROOTS"])
open(os.environ["STATEMENT_RECORD_OUT"], "w").write(json.dumps({"theorems": json.loads(os.environ["FAKE_THEOREMS"])}))
'''


def lines_of(text, start):
    """(first, last) line of the declaration that starts with `start` in text, up to the next blank line."""
    lines = text.splitlines()
    first = next(i for i, ln in enumerate(lines, 1) if ln.startswith(start))
    last = next((i - 1 for i in range(first + 1, len(lines) + 1) if not lines[i - 1].strip()), len(lines))
    return first, last


class Case(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.top = Path(os.path.realpath(d.name))
        self.state, self.repo = self.top / "state-repo", self.top / "book"
        (self.state / ".git").mkdir(parents=True)
        self.pkg = self.repo / "pkg"
        self.pkg.mkdir(parents=True)
        (self.pkg / "lakefile.toml").write_text('name = "pkg"\n[[lean_lib]]\nname = "Book"\n')
        (self.repo / "known-sorries.txt").write_text("# allowed\npkg legs_open\n")
        self.write(BOOK)
        self.git("init", "-q")
        self.git("remote", "add", "origin", "https://example.com/someone/book.git")
        self.git("add", ".")
        bin_ = self.top / "bin"
        bin_.mkdir()
        (bin_ / "lake").write_text(LAKE)
        (bin_ / "lake").chmod(0o755)
        self.runs, self.calls = self.top / "runs", self.top / "calls"
        self.axioms = {"legs_two": [], "legs_pos": ["sorryAx"], "legs_open": ["sorryAx"], "legs_cheat": ["cheat"]}
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(PATH=f"{bin_}:{os.environ['PATH']}", CLAUDE_STATE_REPO=str(self.state), FAKE_CALLS=str(self.calls),
                          FAKE_SCRIPT=str(self.top / "script"))
        os.environ.pop("FAKE_BUILD", None)
        self.cfg = {"records": {"book": {"repo": str(self.repo), "refuto_runs": str(self.runs), "prose": ["state/seeds"],
                                         "read": "state/read", "dir": "state/record"}}}
        patch = mock.patch.object(sr.config, "load", lambda *a: self.cfg)
        patch.start()
        self.addCleanup(patch.stop)

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def write(self, text):
        (self.pkg / "Book.lean").write_text(text)
        self.text = text

    def theorems(self, names=None, signatures=None):
        f, out = str(self.pkg / "Book.lean"), []
        legs = dict(zip(("first", "last"), lines_of(self.text, "def legs")), name="legs", file=f, plain="")
        for name in names or self.axioms:
            first, last = lines_of(self.text, f"theorem {name}")
            sig = (signatures or {}).get(name, self.text.splitlines()[first - 1].removeprefix("theorem ").split(" :=")[0])
            out.append({"name": name, "module": "Book", "signature": sig, "plain": sig, "file": f, "first": first, "last": last,
                        "axioms": self.axioms.get(name, []), "rests_on": [legs]})
        os.environ["FAKE_THEOREMS"] = json.dumps(out)

    def run_(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = sr.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def update(self):
        code, out, err = self.run_("update", "book", "--json")
        self.assertEqual(code, 0, err)
        return {r["name"]: r for r in json.loads(out)["statements"]}

    def refuto_run(self, name, started, where=None, bindings=(), opens=()):
        d = self.runs / name
        d.mkdir(parents=True)
        (d / "run-info.json").write_text(json.dumps({"parameters": {"directory": str(where or self.pkg)}, "started": started}))
        (d / "report.json").write_text(json.dumps({"bindings": list(bindings), "open_statements": list(opens)}))

    def read(self, name, text):
        d = self.state / "state/read"
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(text)
        os.utime(d / name, (946684800, 946684800))  # 2000: read before any update, so a change after counts


def binding(name, state="nothing-found", findings=()):
    return {"theorem": name, "steps": [{"step": "hypotheses", "state": state, "findings": list(findings)},
                                       {"step": "statement", "state": "not-run", "findings": []}]}


def opened(name, refute="nothing-found"):
    return {"subject": name, "constant": name, "refute": refute, "hypotheses": {"state": "nothing-found", "findings": []}}


class StateTest(Case):
    def test_each_statement_named_and_stated(self):
        self.theorems()
        got = self.update()
        self.assertEqual(got["legs_two"]["id"], "book:Book:legs_two")
        self.assertEqual({n: r["state"] for n, r in got.items()},
                         {"legs_two": "proved", "legs_pos": "sorry", "legs_open": "set aside", "legs_cheat": "proved"})
        self.assertEqual(got["legs_cheat"]["axioms"], ["cheat"])
        self.assertEqual(got["legs_cheat"]["risk"], "high")  # an axiom beyond the standard three
        self.assertEqual(got["legs_two"]["risk"], "unknown")  # no check ran
        self.assertEqual({r["read"] for r in got.values()}, {"no"})
        script = (self.top / "script").read_text()
        self.assertIn("import Book\n", script)
        self.assertTrue(script.endswith("--ENV Book"))
        kept = self.state / "state/record"
        self.assertEqual(json.loads((kept / "record.json").read_text())["repo"], "book")
        self.assertIn("| `book:Book:legs_cheat`", (kept / "record.md").read_text())

    def test_not_built_keeps_the_last_statements(self):
        self.theorems()
        self.update()
        os.environ["FAKE_BUILD"] = "1"
        code, out, err = self.run_("update", "book", "--json")
        self.assertEqual(code, 1)
        self.assertIn("not built as it stands", err)
        got = {r["name"]: r for r in json.loads(out)["statements"]}
        self.assertEqual({r["state"] for r in got.values()}, {"not built"})
        self.assertEqual(got["legs_cheat"]["risk"], "high")
        self.assertFalse(json.loads(out)["packages"][0]["built"])

    def test_a_missing_dependency_is_not_fetched(self):
        (self.pkg / "lake-manifest.json").write_text(json.dumps({"packages": [{"name": "mathlib"}]}))
        self.theorems()
        code, _, err = self.run_("update", "book")
        self.assertEqual(code, 1)
        self.assertIn("mathlib not fetched", err)
        self.assertFalse(self.calls.exists())  # lake was never asked, so it fetched nothing
        (self.pkg / ".lake/packages/mathlib").mkdir(parents=True)
        self.assertEqual(self.run_("update", "book")[0], 0)

    def test_show_needs_no_lean(self):
        self.assertEqual(self.run_("show", "book")[0], 1)
        self.theorems()
        self.update()
        self.calls.unlink()
        code, out, _ = self.run_("show", "book")
        self.assertEqual(code, 0)
        self.assertIn("4 statements, 4 not read", out)
        self.assertFalse(self.calls.exists())

    def test_usage(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
            sr.main(["update", "nope"])
        self.assertEqual(e.exception.code, 2)


class FingerprintTest(Case):
    def fps(self):
        self.theorems()
        return {n: r["fp"] for n, r in self.update().items()}

    def test_what_changes_it(self):
        first = self.fps()
        self.write(BOOK.replace("-- How many legs.", "-- How many legs, roughly."))
        self.assertEqual(self.fps(), first, "a comment says nothing")
        self.write(BOOK.replace("legs_two : legs 2 = 8 := rfl", "legs_two : legs 2 = 8 := by decide"))
        self.assertEqual(self.fps(), first, "a proof says nothing")
        self.write(BOOK.replace("4 * n", "n * 4"))
        self.assertTrue(all(first[n] != fp for n, fp in self.fps().items()), "the definition under each changed")

    def test_both_readers_print_a_signature_under_one_step_cap(self):
        """A back-translation is current only while its signature equals the record's, so neither may be cut short alone."""
        caps = [re.findall(r"maxSteps\.set · (\d+)", (sr.LEAN.parent / f).read_text(encoding="utf-8"))
                for f in (sr.LEAN.name, "back_translate.lean")]
        self.assertEqual(len(caps[0]), 1)
        self.assertEqual(caps[0], caps[1])


class ReadTest(Case):
    def test_a_reading_lapses_when_the_statement_changes(self):
        self.theorems()
        self.update()
        self.read("a.md", "I read book:Book:legs_two.\n")
        self.assertEqual(self.update()["legs_two"]["read"], "yes")
        self.write(BOOK.replace("4 * n", "n * 4"))
        self.theorems()
        got = self.update()
        self.assertEqual(got["legs_two"]["read"], "lapsed")
        self.read("b.md", f"book:Book:legs_two@{got['legs_two']['fp']}\n")
        self.assertEqual(self.update()["legs_two"]["read"], "yes")

    def test_a_named_fingerprint_must_be_this_one(self):
        self.theorems()
        fp = self.update()["legs_pos"]["fp"]
        self.read("a.md", f"- `book:Book:legs_pos@{fp[:8]}`\n- book:Book:legs_open@0123456789abcdef\n")
        got = self.update()
        self.assertEqual((got["legs_pos"]["read"], got["legs_open"]["read"]), ("yes", "lapsed"))

    def test_a_renamed_theorem_is_unread(self):
        self.theorems()
        self.update()
        self.read("a.md", "book:Book:legs_two\n")
        self.write(BOOK.replace("legs_two", "legs_of_two"))
        self.axioms["legs_of_two"] = self.axioms.pop("legs_two")
        self.theorems()
        self.assertEqual(self.update()["legs_of_two"]["read"], "no")

    def test_only_the_whole_name_counts(self):
        ids = ["r:M:a", "r:M:a.b"]
        self.assertEqual(sr.named("see r:M:a.b and (r:M:a).", ids), {"r:M:a": [""], "r:M:a.b": [""]})
        self.assertEqual(sr.named("r:M:a.b.c xr:M:a r:M:ab", ids), {})
        self.assertEqual(sr.named("r:M:a@0123456789abcdef0", ids), {})  # too long to be a fingerprint


class ChecksTest(Case):
    def test_refuto_newest_run_of_this_package(self):
        self.theorems()
        self.refuto_run("old", "2026-01-01T00:00:00Z", bindings=[binding("legs_two", findings=[{"verdict": "old"}])])
        self.refuto_run("elsewhere", "2026-03-01T00:00:00Z", where=self.top, bindings=[binding("legs_two", findings=[{"verdict": "x"}])])
        self.refuto_run("new", "2026-02-01T00:00:00Z", bindings=[binding("legs_two")],
                        opens=[opened("legs_pos", "refuted"), opened("legs_open", "incomplete")])
        got = self.update()
        c = got["legs_two"]["checks"][0]
        self.assertEqual((c["check"], c["result"], c["ran"], c["ts"]), ("refuto", "nothing found", ["hypotheses"], "2026-02-01T00:00:00Z"))
        self.assertEqual((got["legs_two"]["risk"], got["legs_pos"]["risk"], got["legs_open"]["risk"]), ("low", "high", "medium"))
        self.assertEqual(got["legs_pos"]["checks"][0]["flags"][0]["kind"], "refuted")
        self.assertEqual(got["legs_open"]["checks"][0]["result"], "ran out of time")

    def test_a_check_of_an_earlier_version_drives_no_risk(self):
        self.theorems()
        self.update()
        self.refuto_run("r", "2000-01-01T00:00:00Z", bindings=[binding("legs_two", findings=[{"verdict": "contradiction"}])])
        self.assertEqual(self.update()["legs_two"]["risk"], "high")  # no earlier version known: it counts
        self.write(BOOK.replace("4 * n", "n * 4"))
        self.theorems()
        got = self.update()["legs_two"]
        self.assertFalse(got["checks"][0]["current"])
        self.assertEqual(got["risk"], "unknown")
        self.assertIn("on an earlier version", sr.table({"repo": "b", "ts": "", "packages": [], "statements": [got]}))

    def test_back_translation_counts_for_the_same_statement(self):
        self.theorems()
        sig = self.text.splitlines()[lines_of(self.text, "theorem legs_two")[0] - 1].removeprefix("theorem ").split(" :=")[0]
        f = self.pkg / "back-translation/legs_two.jsonl"
        f.parent.mkdir()
        row = {"ts": "2026-01-01T00:00:00Z", "target": "Book:legs_two", "lean": sig, "by": "m high",
               "flags": [{"kind": "too_weak", "why": "a | b"}]}
        f.write_text(json.dumps(row) + "\nnot json\n")
        got = self.update()["legs_two"]
        self.assertEqual((got["checks"][0]["check"], got["checks"][0]["result"], got["risk"]), ("back-translate", "1 flagged", "high"))
        self.assertIn("too_weak: a \\| b", sr.table({"repo": "b", "ts": "", "packages": [], "statements": [got]}))
        self.theorems(signatures={"legs_two": "legs_two : legs (2 : Nat) = (8 : Nat)"})
        got = self.update()["legs_two"]
        self.assertFalse(got["checks"][0]["current"])  # it read another statement
        self.assertEqual(got["risk"], "unknown")
        kept = self.state / "state/bt"
        kept.mkdir()
        shutil.move(f, kept / f.name)
        self.assertEqual(self.update()["legs_two"]["checks"], [])
        self.cfg["records"]["book"]["back_translation"] = "state/bt"
        self.assertEqual(self.update()["legs_two"]["checks"][0]["check"], "back-translate")

    def test_flags_the_second_check_dropped_are_counted(self):
        self.theorems()
        f = self.pkg / "back-translation/legs_two.jsonl"
        f.parent.mkdir()
        gone = [{"kind": "false", "why": "at 3"}, {"kind": "trivial", "why": "at 5"}]
        for dropped, said in ((gone, "no flag stands, 2 dropped by the second check"), ([], "no flags")):
            f.write_text(json.dumps({"ts": "2026-01-01T00:00:00Z", "target": "Book:legs_two", "lean": "", "flags": [], "dropped": dropped}) + "\n")
            self.assertEqual(self.update()["legs_two"]["checks"][0]["result"], said)

    def test_prose_check_on_a_text_that_names_it(self):
        self.theorems()
        seeds = self.state / "state/seeds"
        (seeds / "prose-check").mkdir(parents=True)
        text = "# Legs\n\nThe claim is book:Book:legs_pos.\n"
        (seeds / "legs.md").write_text(text)
        (seeds / "other.md").write_text("# Other\n")
        finding = {"ts": "2026-01-01T00:00:00Z", "file": "legs.md", "title": "Legs", "seed_sha": sr.pc.digest(text), "sha": "s",
                   "by": "m", "risk": "high", "claim": "c", "note": "", "usd": 0.0, "cut": 0, "web": False,
                   "questions": {"small_case": "Does a small case contradict it?"},
                   "answers": {"small_case": {"answer": "yes", "why": "one leg", "sources": []}}}
        (seeds / "prose-check/legs.md.jsonl").write_text(json.dumps(finding) + "\n")
        (seeds / "prose-check/other.md.jsonl").write_text(json.dumps({**finding, "file": "other.md"}) + "\n")
        got = self.update()
        c = got["legs_pos"]["checks"][0]
        self.assertEqual((c["check"], c["result"], c["current"], got["legs_pos"]["risk"]), ("prose-check", "high", True, "high"))
        self.assertIn("Does a small case contradict it? one leg", c["flags"][0]["why"])
        self.assertEqual(got["legs_two"]["checks"], [])
        (seeds / "legs.md").write_text(text + "More.\n")
        got = self.update()["legs_pos"]
        self.assertFalse(got["checks"][0]["current"])

    def test_unread_and_risky_first(self):
        self.theorems()
        self.read("a.md", "book:Book:legs_cheat\n")
        self.refuto_run("r", "2026-01-01T00:00:00Z", bindings=[binding("legs_two")], opens=[opened("legs_open", "incomplete")])
        order = [r["name"] for r in json.loads(self.run_("update", "book", "--json")[1])["statements"]]
        self.assertEqual(order, ["legs_pos", "legs_open", "legs_two", "legs_cheat"])


def has_lean():
    try:
        return subprocess.run(["lake", "--version"], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


SAMPLE = '''namespace S

def double : Nat → Nat
  | 0 => 0
  | n + 1 => double n + 2

theorem double_two : double 2 = 4 := rfl

theorem double_open (n : Nat) : double n = n + n := by
  sorry

private theorem hidden : double 0 = 0 := rfl

end S
'''

# A notation the statement and a definition under it are written with.
NOTED = '''namespace S

notation "srel" => Nat.le

-- Lean puts a match into a helper of its own.
def Under (a b : Nat) : Prop := match a with
  | 0 => srel a b
  | _ + 1 => srel a b

theorem direct (a b : Nat) (h : a < b) : srel a b := by
  sorry

theorem through (a b : Nat) (h : a < b) : Under a b := by
  sorry

end S
'''


# Statements that read the same, printed short, after their meaning changes.
# Each pair is (before, after) for one line of ALIKE.
ALIKE = '''namespace S

notation "selfLe" => ∃ x, Nat.le x x
notation "noneLen" => List.length (List.nil : List Nat)

theorem receiver : selfLe := by
  sorry

theorem implicit : noneLen = 0 := rfl

theorem arm (n : Nat) : (match n with | 0 => True | _ => False) ∨ True := Or.inr trivial

end S
'''

CHANGES = {
    "S.receiver": ("∃ x, Nat.le x x", "∃ x, Int.le x x"),
    "S.implicit": ("List.nil : List Nat", "List.nil : List Int"),
    "S.arm": ("| 0 =>", "| 1 =>"),
}


# A definition the printer finds hard, under a short theorem. `wide 17` is 2^17
# small claims side by side, more than 200000 steps of printing.
HARD = '''set_option maxRecDepth 100000
set_option maxHeartbeats 0

macro "wide " k:num : term => do
  let rec go : Nat → Lean.MacroM Lean.Term
    | 0 => `(True)
    | k + 1 => do let x ← go k; `($x ∧ $x)
  go k.getNat

notation "tailClaim" => True
def Hard : Prop := wide 17 ∧ tailClaim

theorem hard (_ : Hard) : True := trivial
'''


@unittest.skipUnless(shutil.which("lake") and has_lean(), "no Lean here")
class LeanTest(unittest.TestCase):
    def test_what_lean_is_asked(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(os.path.realpath(d))
            (root / "lakefile.toml").write_text('name = "s"\n[[lean_lib]]\nname = "S"\n')
            (root / "S.lean").write_text(SAMPLE)
            with self.assertRaisesRegex(sr.Unread, "not built"):
                sr.read_lean(root, ["S"])
            subprocess.run(["lake", "build", "S"], cwd=root, capture_output=True, check=True, timeout=300)
            got = {t["name"]: t for t in sr.read_lean(root, ["S"])}
            self.assertEqual(set(got), {"S.double_two", "S.double_open", "S.hidden"})
            self.assertEqual(got["S.double_open"]["axioms"], ["sorryAx"])
            self.assertEqual(got["S.double_two"]["axioms"], [])
            self.assertEqual([r["name"] for r in got["S.double_two"]["rests_on"]], ["S.double"])
            self.assertEqual((got["S.double_open"]["first"], got["S.double_open"]["last"]), (9, 10))
            self.assertEqual(got["S.double_two"]["module"], "S")
            self.assertIn("(4 : Nat)", got["S.double_two"]["signature"])

    def reader(self):
        """A function of a source: {theorem: (signature, fingerprint)} of it, built and read by Lean."""
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(os.path.realpath(d.name))
        (root / "lakefile.toml").write_text('name = "s"\n[[lean_lib]]\nname = "S"\n')

        def read(src):
            (root / "S.lean").write_text(src)
            subprocess.run(["lake", "build", "S"], cwd=root, capture_output=True, check=True, timeout=300)
            got = sr.read_lean(root, ["S"])
            return {t["name"]: (t["signature"], sr.fingerprint(t, {})) for t in got}

        return read

    def test_a_long_statement_is_read_to_its_end(self):
        read = self.reader()
        self.assertNotEqual(read(HARD)["hard"][1], read(HARD.replace("=> True", "=> False"))["hard"][1])

    def test_a_statement_that_cannot_be_printed_is_not_read(self):
        with tempfile.TemporaryDirectory() as d:
            tight = Path(d) / "tight.lean"  # a tenth of the work Lean allows by default
            tight.write_text(sr.LEAN.read_text().replace("\nopen Lean Elab", "\nset_option maxHeartbeats 20000 in\nopen Lean Elab"))
            with mock.patch.object(sr, "LEAN", tight), self.assertRaisesRegex(sr.Unread, "Hard cannot be printed"):
                self.reader()(HARD)

    def test_a_notation_that_changes_meaning(self):
        read = self.reader()
        old = read(NOTED)
        other = "def other (n : Nat) : Nat := match n with\n  | 0 => 1\n  | _ + 1 => 2\n\n"
        self.assertEqual(read(NOTED.replace("def Under", other + "def Under").replace("-- Lean puts", "-- Lean puts,")), old,
                         "unrelated code changes nothing")
        new = read(NOTED.replace("=> Nat.le", "=> Nat.lt"))
        for name in ("S.direct", "S.through"):
            self.assertEqual(new[name][0], old[name][0], "it reads the same")
            self.assertNotEqual(new[name][1], old[name][1], name)

    def test_meanings_that_read_alike_differ(self):
        read = self.reader()
        old = read(ALIKE)
        for name, (before, now) in CHANGES.items():
            new = read(ALIKE.replace(before, now))
            self.assertNotEqual(new[name][1], old[name][1], name)
            self.assertEqual({n: f for n, f in new.items() if n != name}, {n: f for n, f in old.items() if n != name})


if __name__ == "__main__":
    unittest.main()
