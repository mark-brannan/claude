#!/usr/bin/env python3
# Tests for prose-to-lean. Run: python3 bin/prose-to-lean.test.py
# A fake claude stands in for every model call, a fake lake for Lean and a fake
# Refuto for the search, so nothing leaves the machine and no Lean runs.
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "prose-to-lean"
spec = importlib.util.spec_from_loader("prose_to_lean", importlib.machinery.SourceFileLoader("prose_to_lean", str(ENGINE)))
pl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pl)

PROSE = "If n + 1 pigeons sit in n holes, some hole holds at least two pigeons."
ROOT_LEAN = "import Mathlib.Data.Fintype.Card\n\nnamespace Lib\n\ntheorem old : True := trivial\n\nend Lib\n"
COMPARATOR = '{\n  "challenge_module": "Lib",\n  "theorem_names": ["Lib.old"],\n  "permitted_axioms": []\n}\n'


def module(body="sorry", name="pigeon", extra=""):
    return ("import Mathlib.Data.Fintype.Card\n\n/-! # Pigeonhole\nFrom a textbook. -/\n\nnamespace Lib.Pigeon\n\n"
            f"{extra}/-- Some hole holds two. -/\ntheorem {name} (n : Nat) (f : Fin (n + 1) → Fin n) :\n"
            f"    ∃ i j, i ≠ j ∧ f i = f j := by\n  {body}\n\nend Lib.Pigeon\n")


def reply(code, name="Lib.Pigeon.pigeon"):
    return f"THEOREM {name}\n\n````lean\n{code}````\n"


# Answers `build`, `env` and `env lean` as Lake would. A build fails on BROKEN.
LAKE = r'''#!/usr/bin/env python3
import json, os, re, sys
root = os.getcwd()
open(os.environ["FAKE_DIR"] + "/lake.log", "a").write(" ".join(sys.argv[1:]) + "\n")
if sys.argv[1] == "build":
    if "--no-build" in sys.argv:
        sys.exit(int(os.environ.get("FAKE_UNBUILT", "0")))
    for dirpath, _, files in os.walk(root):
        for f in files:
            if f.endswith(".lean") and "BROKEN" in open(os.path.join(dirpath, f)).read():
                print(f"error: ./{f}:9:4: unknown identifier 'BROKEN'")
                sys.exit(1)
    print("✔ [3/3] Built Lib")
    sys.exit(0)
if sys.argv[2:] == []:
    print("LEAN_SRC_PATH=" + root)
    sys.exit(0)
name = os.environ["BACK_TRANSLATE_DECL"].split("\n")
cut = len(name) - 1
while cut > 1 and not os.path.exists(os.path.join(root, *name[:cut]) + ".lean"):
    cut -= 1
f = os.path.join(root, *name[:cut]) + ".lean"
lines = open(f).read().splitlines() if os.path.exists(f) else []
kinds = {"theorem": "theorem", "def": "definition", "instance": "theorem", name[-1]: "theorem"}  # the last: a field
def declares(words):
    return words[:1] == [name[-1]] or (words[1:2] == [name[-1]] and words[0] in kinds)
at = next((i for i, ln in enumerate(lines) if declares(ln.split())), None)
if at is None:
    got = {"missing": ".".join(name)}
else:
    text = "\n".join(lines)
    sig = ".".join(name) + " " + lines[at].split(" ", 2)[2] + " " + lines[at + 1].strip()
    got = {"target": {"name": ".".join(name), "kind": kinds[lines[at].split()[0]], "signature": sig, "file": f, "first": at + 1, "last": at + 3},
           "plain": sig, "rests_on": [], "library": ["Fin"],
           "axioms": (["sorryAx"] if "sorry" in lines[at + 2] else []) + (["Lib.cheat"] if "CHEAT" in text else []),
           "hole_in_meaning": "HOLE" in text}
if os.environ.get("FAKE_ELSEWHERE") and "target" in got:
    got["target"]["file"] = os.environ["FAKE_ELSEWHERE"]
out = os.environ["BACK_TRANSLATE_OUT"]
open(out + (".real" if os.environ.get("FAKE_LINK") else ""), "w").write(json.dumps(got))
if os.environ.get("FAKE_LINK"):
    os.symlink(out + ".real", out)
'''

# Keeps what it was handed. The writer's replies come from $FAKE_WRITES, the
# comparison's from $FAKE_VERDICTS, each a JSON list played in order; a refusal
# from $FAKE_REFUSE, on the call whose system prompt starts so.
CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys
d = os.environ["FAKE_DIR"]
system = sys.argv[sys.argv.index("--system-prompt") + 1]
said = sys.stdin.read()
n = len([f for f in os.listdir(d) if f.isdigit()])
open(f"{d}/{n:02}", "w").write(json.dumps({"argv": sys.argv, "in": said, "system": system[:40]}))
def count(prefix):
    return len([1 for f in os.listdir(d) if f.isdigit() and json.load(open(f"{d}/{f}"))["system"].startswith(prefix)]) - 1
if os.environ.get("FAKE_REFUSE") and system.startswith(os.environ["FAKE_REFUSE"]):
    print(json.dumps({"type": "assistant", "message": {"stop_reason": "refusal", "model": "m",
                                                       "stop_details": {"category": "bio"}}, "request_id": "req_9"}))
    sys.exit(0)
if system.startswith("You state"):
    out = json.loads(os.environ["FAKE_WRITES"])[count("You state")]
elif system.startswith("You compare"):
    out = json.loads(os.environ["FAKE_VERDICTS"])[count("You compare")] if os.environ.get("FAKE_VERDICTS") else "VERDICT same"
elif system.startswith("You turn"):
    out = "Some hole gets two pigeons, for every n and every map."
else:
    out = "It reads right.\nFLAGS 0"
print(json.dumps({"type": "result", "subtype": "success", "result": out, "total_cost_usd": 0.01, "modelUsage": {"m": {}}}))
'''

# Exits $FAKE_REFUTO; with a report naming a finding only when $FAKE_FOUND is set,
# so an exit 1 without one plays a crash.
REFUTO = r'''#!/usr/bin/env python3
import json, os, sys
open(os.environ["FAKE_DIR"] + "/refuto.log", "a").write(" ".join(sys.argv[1:]) + "\n")
run = sys.argv[sys.argv.index("--run-dir") + 1]
os.makedirs(run)
found = int(os.environ.get("FAKE_FOUND", "0"))
open(run + "/report.json", "w").write(json.dumps({"counts": {"findings": {"contradiction": 0, "degenerate": found, "mismatch": 0}}}))
print("searched 1 target")
print("Lib.Pigeon.pigeon (open)")
sys.exit(int(os.environ.get("FAKE_REFUTO", "0")))
'''

# Logs its options and runs the command after `--`, unsandboxed, with the
# variables it was told to set added to its own (PATH and HOME left as they are).
BWRAP = r'''#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
cut = args.index("--")
opts, cmd, env = args[:cut], args[cut + 1:], dict(os.environ)
for i, o in enumerate(opts):
    if o == "--setenv" and opts[i + 1] not in ("PATH", "HOME"):
        env[opts[i + 1]] = opts[i + 2]
open(os.environ["FAKE_DIR"] + "/bwrap.log", "a").write(" ".join(opts).replace("\n", "/") + " | " + " ".join(cmd[:2]) + "\n")
os.execvpe(cmd[0], cmd, env)
'''

GH = r'''#!/usr/bin/env python3
import os, sys
open(os.environ["FAKE_DIR"] + "/gh.log", "a").write(" ".join(sys.argv[1:]) + "\n" + open(sys.argv[sys.argv.index("--body-file") + 1]).read())
print("https://github.com/o/r/pull/1")
'''


class EntriesTest(unittest.TestCase):
    def test_an_entry_is_read_by_its_heading_or_a_part_of_it(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "terms.md"
            f.write_text("# Terms\n\nIntro.\n\n## Part\n\n### literal, clause, CNF\n\nCNF row.\n\n### `sorry`\n\nSorry row.\n\n"
                         "### s_k (the exponent of k-SAT)\n\nExponent row.\n\n## Next part\n\n### P\n\nP row.\n")
            got, missing = pl.entries(f, ["CNF", "sorry", "s_k", "NP"])
        self.assertEqual(got, ["### literal, clause, CNF\nCNF row.", "### `sorry`\nSorry row.",
                               "### s_k (the exponent of k-SAT)\nExponent row."])
        self.assertEqual(missing, ["NP"])


class ScreenTest(unittest.TestCase):
    def fault(self, code, name="Lib.Pigeon.pigeon"):
        with self.assertRaises(pl.Fault) as e:
            pl.screened(code, name, "Lib.Pigeon")
        return str(e.exception)

    def test_a_plain_statement_passes(self):
        pl.screened(module(), "Lib.Pigeon.pigeon", "Lib.Pigeon")

    def test_a_heading_in_a_docstring_is_no_command(self):
        pl.screened(module().replace("/-! # Pigeonhole", "/-! # Pigeonhole\n#eval in prose, elab too"), "Lib.Pigeon.pigeon", "Lib.Pigeon")

    def test_code_that_runs_while_it_builds_is_refused(self):
        for bad in ("#eval IO.println 1\n", "run_cmd pure ()\n", "@[implemented_by f] def g := 1\n", "elab \"x\" : term => pure default\n"):
            with self.subTest(bad=bad):
                self.assertIn("runs code", self.fault(module(extra=bad)))
        self.assertIn("native_decide", self.fault(module(body="native_decide")))

    def test_a_command_mid_line_or_a_late_elaborator_is_refused(self):
        for bad in ("def x := 1 #eval IO.println 1\n", "theorem t : True := by_elab pure ()\n", "simproc s (f _) := fun _ => pure none\n",
                    "notation \"⊤⊤\" => True\n"):
            with self.subTest(bad=bad):
                self.assertIn("runs code", self.fault(module(extra=bad)))
        pl.screened(module(extra="def xs : Array Nat := #[1, 2]\n"), "Lib.Pigeon.pigeon", "Lib.Pigeon")

    def test_a_name_ending_in_a_quote_hides_no_word(self):
        # Lean reads x' as a name and then a string; a lexer that took '"' for a character would see run_cmd inside a string.
        self.assertIn("runs code", self.fault(module(extra='def s := x\'"\' foo " run_cmd bar "\n')))

    def test_a_lambda_is_no_letter(self):
        # Lean reads λ as a symbol, '"' as a character and "/-" as a string, so run_cmd is code. A lexer that took
        # λ' for a name would read a string, then a comment opened by /- hiding run_cmd.
        self.assertIn("runs code", self.fault(module(extra='def s := λ\'"\' "/-" run_cmd "-/"\n')))

    def test_latin_letters_name_and_an_unknown_letter_is_refused(self):
        # é' is a name to Lean, so here run_cmd sits in a comment for Lean too.
        pl.screened(module(extra='def s := é\'"\' "/-" run_cmd "-/"\n'), "Lib.Pigeon.pigeon", "Lib.Pigeon")
        self.assertIn("after a plain letter", self.fault(module(extra="def s := ꙁ' + 1\n")))
        pl.screened(module(extra="def zé' := 1\n"), "Lib.Pigeon.pigeon", "Lib.Pigeon")

    def test_an_interpolated_string_hides_no_comment(self):
        # Lean reads s!"{"/-"}" as one string with a "/-" hole, so run_cmd is code; a lexer without holes reads a
        # string "{" and then a comment that hides it.
        self.fault(module(extra='def s := s!"{"/-"}"\nrun_cmd IO.println 1\n-- "-/"\n'))
        for bad in ('def s := s!"{s!"{"/-"}"}"\nrun_cmd IO.println 1\n-- "-/"\n',
                    'def s := m!"{"/-"}"\nrun_cmd IO.println 1\n-- "-/"\n',
                    'def s : MetaM Unit := throwError "{"/-"}"\nrun_cmd IO.println 1\n-- "-/"\n',
                    'def s := s!"{x -- "\n}"\nrun_cmd IO.println 1\n',
                    'def s := s!"{"\n'):
            with self.subTest(bad=bad):
                self.fault(module(extra=bad))

    def test_strings_both_readings_agree_on_pass(self):
        for good in ('def s := s!"{x} and {(y : Nat)} {\'}\'}"\n', 'def s := s!"\\{" /- run_cmd -/\n',
                     'def s := r"{" /- run_cmd -/\n', 'def s := "/-" ++ "{}"\n'):
            with self.subTest(good=good):
                pl.screened(module(extra=good), "Lib.Pigeon.pigeon", "Lib.Pigeon")
        self.assertIn("runs code", self.fault(module(extra='def s := r#"{"/-"}"#\nrun_cmd IO.println 1\n')))

    def test_only_listed_attributes_pass(self):
        for bad in ("@[tactic Lean.Parser.Tactic.tacticTrivial] def evil : Lean.Elab.Tactic.Tactic := fun _ => pure ()\n",
                    "@[init foo] def evil : IO Unit := pure ()\n", "@[simp, scoped term_elab x] def evil := 1\n",
                    "attribute [tactic Lean.Parser.Tactic.tacticTrivial] evil\n", "@[simp foo] def two := 2\n", "@[simp\n"):
            with self.subTest(bad=bad):
                self.assertIn("attribute", self.fault(module(extra=bad)))
        for good in ("@[simp, reducible] def two := 2\n", "@[instance 100, local simp ←] def two := 2\n",
                     "attribute [-simp] Nat.add_comm\n"):
            with self.subTest(good=good):
                pl.screened(module(extra=good), "Lib.Pigeon.pigeon", "Lib.Pigeon")

    def test_a_quoted_theorem_name_is_refused(self):
        self.assertIn("plain identifier", self.fault(module(), "Lib.Pigeon.«a -/ #eval»"))

    def test_one_theorem_and_no_axiom(self):
        self.assertIn("2 theorems", self.fault(module(extra="lemma helper : True := trivial\n\n")))
        self.assertIn("`axiom`", self.fault(module(extra="axiom cheat : False\n\n")))
        self.assertIn("namespace Lib.Pigeon", self.fault(module(), "Other.pigeon"))

    def test_a_reply_without_its_parts_is_a_fault(self):
        with self.assertRaises(pl.Fault):
            pl.written("Here you go:\n```lean\ntheorem x : True := trivial\n```")
        self.assertEqual(pl.written("THEOREM `A.b`\n```lean\nx\n```\n````lean\ny\n````"), ("A.b", "y\n"))


class RunTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        r = Path(os.path.realpath(tmp.name))
        self.root, self.calls, self.state, tools = r / "proj", r / "calls", r / "state-repo", r / "tools"
        for d in (self.root, self.calls, self.state / ".git", tools):
            d.mkdir(parents=True)
        (self.root / "lakefile.toml").write_text('name = "proj"\n')
        (self.root / "Lib.lean").write_text(ROOT_LEAN)
        (self.root / "comparator.json").write_text(COMPARATOR)
        (self.root / "known-sorries.txt").write_text("# allowed\nproj Lib.older\n")
        (self.root / "lean-toolchain").write_text("leanprover/lean4:v4.37.1\n")
        self.prose = r / "prose.txt"
        self.prose.write_text(PROSE)
        for name, text in (("lake", LAKE), ("fake-claude", CLAUDE), ("fake-refuto", REFUTO), ("fake-gh", GH), ("fake-bwrap", BWRAP)):
            (tools / name).write_text(text)
            (tools / name).chmod(0o755)
        env = {"PATH": f"{tools}:{os.environ['PATH']}", "BACK_TRANSLATE_CLAUDE": str(tools / "fake-claude"),
               "PROSE_TO_LEAN_REFUTO": json.dumps([str(tools / "fake-refuto")]), "PROSE_TO_LEAN_GH": str(tools / "fake-gh"), "PROSE_TO_LEAN_BWRAP": str(tools / "fake-bwrap"),
               "FAKE_DIR": str(self.calls), "CLAUDE_STATE_REPO": str(self.state), "XDG_CACHE_HOME": str(r / "cache"),
               "FAKE_WRITES": json.dumps([reply(module())])}
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(env)
        self.before = self.files()

    def files(self):
        return {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob("*") if p.is_file() and ".git" not in p.parts}

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = pl.main(["-C", str(self.root), "--module", "Lib.Pigeon", str(self.prose), *args])
        return code, out.getvalue(), err.getvalue()

    def handed(self, prefix=""):
        calls = [json.loads(p.read_text()) for p in sorted(self.calls.iterdir()) if p.name.isdigit()]
        return [c for c in calls if c["system"].startswith(prefix)]

    def log(self, name):
        f = self.calls / name
        return f.read_text() if f.exists() else ""

    def test_a_theorem_name_that_is_not_the_theorem_goes_back_to_the_writer(self):
        for extra, name, kind in (("def claim : Prop :=\n  True\n\n", "claim", "definition"),
                                  ("instance claim : Nonempty Nat :=\n  inferInstance\n\n", "claim", "theorem"),
                                  ("structure S : Type where\n  pf : True\n\n", "S.pf", "theorem")):
            with self.subTest(extra=extra):
                for p in self.calls.iterdir():
                    p.unlink()
                os.environ["FAKE_WRITES"] = json.dumps([reply(module(extra=extra), f"Lib.Pigeon.{name}")] * 4)
                code, out, _ = self.run_main()
                self.assertEqual(code, 1)
                self.assertIn(f"not the file's `theorem` (Lean calls it: {kind})", out)
                self.assertEqual(self.files(), self.before)

    def test_no_local_path_reaches_the_body(self):
        os.environ["FAKE_REFUTO"] = "1"
        said = f"run: /x/runs/1\nerror: {self.root}/Lib.lean and {Path.home()}/.elan"
        fake = Path(json.loads(os.environ["PROSE_TO_LEAN_REFUTO"])[0])
        fake.write_text(fake.read_text().replace('print("searched 1 target")', f"print({said!r})"))
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("error: ./Lib.lean and ~/.elan", out)
        self.assertNotIn("run: ", out)

    def test_a_faithful_statement_lands_marked_and_listed(self):
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        lean = (self.root / "Lib/Pigeon.lean").read_text()
        self.assertTrue(lean.startswith(module()))
        self.assertIn("/- prose-to-lean: `Lib.Pigeon.pigeon` is stated, not proved", lean)
        self.assertNotIn("FLAGGED", lean)
        self.assertIn("import Mathlib.Data.Fintype.Card\nimport Lib.Pigeon\n", (self.root / "Lib.lean").read_text())
        self.assertIn('"theorem_names": ["Lib.old", "Lib.Pigeon.pigeon"],', (self.root / "comparator.json").read_text())
        self.assertTrue((self.root / "known-sorries.txt").read_text().endswith("proj Lib.older\nproj Lib.Pigeon.pigeon\n"))
        self.assertTrue((self.root / "back-translation/Lib.Pigeon.pigeon.jsonl").exists())
        self.assertTrue(out.startswith("🤖 Nothing needed: `Lib.Pigeon.pigeon` is stated in Lean from the prose below, not proved yet"))
        self.assertIn("> " + PROSE, out)
        self.assertIn("| Refuto | nothing refuted, 60 s a search |", out)
        self.assertIn("--target Lib.Pigeon:Lib.Pigeon.pigeon", self.log("refuto.log"))
        self.assertIn("--compile-stale", self.log("refuto.log"))

    def test_every_lake_call_runs_sandboxed(self):
        self.run_main()
        calls = self.log("bwrap.log").splitlines()
        self.assertEqual(len(calls), len(self.log("lake.log").splitlines()))
        for c in calls:
            opts = c.split(" | ")[0]
            for want in ("--unshare-all", "--clearenv", f"--ro-bind {self.root} {self.root}",
                         f"/build {self.root}/.lake/build", "/tmp --ro-bind"):
                self.assertIn(want, opts)
            for unwanted in ("--ro-bind / /", "--bind /tmp /tmp", "--share-net", "/run", f"--bind {self.root} ",
                             f"--bind {self.root}/.lake/build "):
                self.assertNotIn(unwanted, opts)

    def test_no_bwrap_no_run(self):
        os.environ["PROSE_TO_LEAN_BWRAP"] = "no-such-bwrap"
        code, out, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("bubblewrap", out)
        self.assertEqual(self.handed(), [])

    def test_every_model_call_is_toolless_and_on_the_full_id(self):
        self.run_main()
        calls = self.handed()
        self.assertEqual([c["system"][:9] for c in calls], ["You state", "You turn ", "You are t", "You compa"])
        for c in calls:
            self.assertEqual(c["argv"][c["argv"].index("--model") + 1], "claude-opus-5-5")
            self.assertEqual(c["argv"][c["argv"].index("--tools") + 1], "")

    def test_the_reader_never_sees_the_prose_and_the_comparison_sees_both(self):
        self.run_main()
        words, = self.handed("You turn")
        self.assertNotIn("pigeons sit", words["in"])
        self.assertNotIn("Some hole holds two", words["in"])  # the docstring
        compared, = self.handed("You compare")
        self.assertIn(PROSE, compared["in"])
        self.assertIn("Some hole gets two pigeons", compared["in"])
        self.assertNotIn("theorem", compared["in"])

    def test_a_build_failure_goes_back_to_the_writer(self):
        os.environ["FAKE_WRITES"] = json.dumps([reply(module(body="exact BROKEN")), reply(module())])
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        first, second = self.handed("You state")
        self.assertIn("unknown identifier 'BROKEN'", second["in"])
        self.assertIn("exact BROKEN", second["in"])
        self.assertIn("Build faults the writer fixed", out)

    def test_a_screened_file_never_builds(self):
        os.environ["FAKE_WRITES"] = json.dumps([reply(module(extra="#eval 1\n")), reply(module())])
        self.assertEqual(self.run_main()[0], 0)
        self.assertIn("runs code", self.handed("You state")[1]["in"])
        self.assertEqual(self.log("lake.log").splitlines().count("build"), 2)  # the clean version, and once more with its mark

    def test_an_extra_axiom_or_a_hole_is_a_fault(self):
        os.environ["FAKE_WRITES"] = json.dumps([reply(module(extra="-- CHEAT\n")), reply(module(extra="-- HOLE\n")), reply(module())])
        self.assertEqual(self.run_main()[0], 0)
        _, second, third = self.handed("You state")
        self.assertIn("Lib.cheat", second["in"])
        self.assertIn("contains `sorry`", third["in"])

    def test_an_answer_naming_a_host_file_stops_the_run(self):
        os.environ["FAKE_ELSEWHERE"] = "/etc/hostname"
        code, out, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("outside the project's own sources", out)
        self.assertEqual(self.files(), self.before)

    def test_an_answer_that_is_a_link_is_not_read(self):
        os.environ["FAKE_LINK"] = "1"
        os.environ["FAKE_WRITES"] = json.dumps([reply(module())] * 4)
        code, out, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("not a plain file", out)

    def test_nothing_builds_and_every_file_is_put_back(self):
        os.environ["FAKE_WRITES"] = json.dumps([reply(module(body="exact BROKEN"))] * 4)
        code, out, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertEqual(len(self.handed("You state")), 4)
        self.assertIn("exact BROKEN", out)
        self.assertEqual(self.files(), self.before)
        self.assertFalse((self.root / "Lib").exists())

    def test_a_mismatch_is_repaired(self):
        os.environ["FAKE_WRITES"] = json.dumps([reply(module()), reply(module(body="sorry -- v2"))])
        os.environ["FAKE_VERDICTS"] = json.dumps(["DIFF: the reader's holds two pigeons at most\nVERDICT different", "VERDICT same"])
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        repair = self.handed("You state")[1]["in"]
        self.assertIn("Some hole gets two pigeons", repair)
        self.assertIn("- the reader's holds two pigeons at most", repair)
        self.assertNotIn("FLAGGED", (self.root / "Lib/Pigeon.lean").read_text())
        self.assertIn("| repairs | 1 of 2 |", out)
        self.assertIn("### Version 1: a different claim", out)

    def test_two_repairs_then_it_lands_flagged(self):
        os.environ["FAKE_WRITES"] = json.dumps([reply(module(body=f"sorry -- v{i}")) for i in range(3)])
        os.environ["FAKE_VERDICTS"] = json.dumps(["DIFF: weaker\nVERDICT different"] * 3)
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(len(self.handed("You state")), 3)
        self.assertIn("FLAGGED: after 2 repairs", (self.root / "Lib/Pigeon.lean").read_text())
        self.assertIn("lands flagged", out.splitlines()[0])
        self.assertIn("| back-translation | different: FLAGGED |", out)

    def test_no_verdict_is_no_match(self):
        os.environ["FAKE_WRITES"] = json.dumps([reply(module(body=f"sorry -- v{i}")) for i in range(3)])
        os.environ["FAKE_VERDICTS"] = json.dumps(["Looks fine to me."] * 3)
        self.assertEqual(self.run_main()[0], 0)
        self.assertIn("FLAGGED", (self.root / "Lib/Pigeon.lean").read_text())

    def test_a_crash_is_no_refutation(self):
        os.environ["FAKE_REFUTO"] = "1"
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(len(self.handed("You state")), 1)
        self.assertIn("| Refuto | could not run, 60 s a search |", out)
        self.assertNotIn("flagged", out.splitlines()[0])

    def test_a_refutation_is_a_mismatch(self):
        os.environ["FAKE_WRITES"] = json.dumps([reply(module(body=f"sorry -- v{i}")) for i in range(3)])
        os.environ["FAKE_REFUTO"] = "1"
        os.environ["FAKE_FOUND"] = "1"
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("Refuto refuted it", self.handed("You state")[1]["in"])
        self.assertIn("| Refuto | REFUTED, 60 s a search |", out)
        self.assertIn("lands flagged", out.splitlines()[0])

    def test_a_refusal_ends_the_run_and_puts_every_file_back(self):
        os.environ["FAKE_REFUSE"] = "You compare"
        code, out, err = self.run_main()
        self.assertEqual(code, 3)
        self.assertIn("req_9", out)
        self.assertIn("req_9", err)
        self.assertEqual(self.files(), self.before)
        self.assertEqual(len(self.handed("You compare")), 1)
        refused = [json.loads(ln) for f in (self.state / "state/global").rglob("*.jsonl") for ln in f.read_text().splitlines()]
        self.assertIn("req_9", [r.get("request_id") for r in refused])

    def test_glossary_entries_reach_the_writer_only(self):
        terms = self.root.parent / "terms.md"
        terms.write_text("### pigeonhole principle\n\nThe PIGEON row.\n\n### Boolean circuit\n\nThe CIRCUIT row.\n")
        code, out, _ = self.run_main("--terms", str(terms), "--term", "pigeonhole principle", "--term", "NP")
        self.assertEqual(code, 0)
        writer, = self.handed("You state")
        self.assertIn("The PIGEON row.", writer["in"])
        self.assertNotIn("CIRCUIT", writer["in"])
        self.assertNotIn("PIGEON row", out)
        self.assertIn("No entry for: `NP`", out)

    def test_usage(self):
        for args, said in ((["--model", "opus"], "full id"), (["--term", "P"], "needs --terms"), (["--pr"], "needs --branch")):
            with self.subTest(args=args), redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as e:
                pl.main(["-C", str(self.root), "--module", "Lib.Pigeon", str(self.prose), *args])
            self.assertEqual(e.exception.code, 2)
            self.assertIn(said, err.getvalue())
        (self.root / "Lib").mkdir()
        (self.root / "Lib/Pigeon.lean").write_text("x")
        with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            pl.main(["-C", str(self.root), "--module", "Lib.Pigeon", str(self.prose)])
        self.assertIn("exists already", err.getvalue())

    def test_an_unbuilt_project_is_not_touched(self):
        os.environ["FAKE_UNBUILT"] = "1"
        code, _, _ = self.run_main()
        self.assertEqual(code, 1)
        self.assertEqual(self.handed(), [])

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.root, check=True, capture_output=True, text=True).stdout

    def repo(self):
        bare = self.root.parent / "remote.git"
        self.git("init", "-q", "--bare", str(bare), cwd=self.root.parent)
        self.git("init", "-q", "-b", "main")
        for k, v in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
            self.git("config", k, v)
        self.git("add", ".")
        self.git("commit", "-q", "-m", "start")
        self.git("remote", "add", "origin", str(bare))
        self.git("push", "-q", "origin", "main")
        self.git("symbolic-ref", "HEAD", "refs/heads/main", cwd=bare)
        (self.root / "unrelated.txt").write_text("not mine")
        return bare

    def test_branch_commits_exactly_what_landed(self):
        self.repo()
        code, _, err = self.run_main("--branch", "statements/pigeon")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD").strip(), "statements/pigeon")
        self.assertEqual(sorted(self.git("show", "--name-only", "--format=", "HEAD").split()),
                         ["Lib.lean", "Lib/Pigeon.lean", "back-translation/Lib.Pigeon.pigeon.jsonl", "comparator.json", "known-sorries.txt"])
        self.assertIn("statements: pigeon, stated from prose", self.git("log", "-1", "--format=%s"))
        self.assertIn("?? unrelated.txt", self.git("status", "--porcelain"))
        self.assertEqual(self.log("gh.log"), "")

    def test_pr_pushes_and_opens_it(self):
        bare = self.repo()
        code, _, err = self.run_main("--branch", "statements/pigeon", "--pr")
        self.assertEqual(code, 0, err)
        self.assertIn("pull/1", err)
        self.assertIn("statements/pigeon", self.git("branch", "--list", cwd=bare))
        self.assertIn("--head statements/pigeon --title statements: pigeon, stated from prose", self.log("gh.log"))
        self.assertIn("🤖 Nothing needed", self.log("gh.log"))

    def test_pr_with_commits_the_remote_lacks_stops_before_any_call(self):
        bare = self.repo()
        self.git("commit", "-q", "--allow-empty", "-m", "local only")
        code, out, _ = self.run_main("--branch", "statements/pigeon", "--pr")
        self.assertEqual(code, 1)
        self.assertIn("HEAD holds 1 commit(s) that origin's main does not", out)
        self.assertEqual(self.handed(), [])
        self.assertNotIn("statements/pigeon", self.git("branch", "--list", cwd=bare))

    def test_an_existing_branch_stops_it_before_any_call(self):
        self.repo()
        self.git("branch", "statements/pigeon")
        self.assertEqual(self.run_main("--branch", "statements/pigeon")[0], 1)
        self.assertEqual(self.handed(), [])


if __name__ == "__main__":
    unittest.main()
