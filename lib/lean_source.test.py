#!/usr/bin/env python3
# Tests for lean_source.py. Run: python3 lib/lean_source.test.py
# The proof here is made up. RealTest reads the real one, and is skipped unless
# bin/back-translate or bin/next-statement has fetched it on this machine.
import gzip
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import lean_source as ls  # noqa: E402

BASE = '''/-! A file. -/
noncomputable section
open Nat Set in
namespace A

variable {α : Type} -- a type
local notation "‖" x "‖" => size x

/-- Boxes. -/
@[ext]
structure Box where
  /-- how big -/
  size : Nat
  ok : size < 10

variable (b : Box)

/-- Small ones. -/
def Box.Small : Prop :=
  b.size ≤ 1

section Inner
variable (h : b.Small)
def Unused : Nat := 3
end Inner

instance : Inhabited Box := ⟨⟨0, by decide⟩⟩

end A

def A.Tall (b : A.Box) : Prop :=
  ¬ b.Small ∧ A.Unused = 3
'''
TOP = '''import Base

namespace A.B
open A
variable (b : Box) [Inhabited Box]

/-- Says `:= by` in a comment. -/
@[simp, foo (bar := 1)]
theorem tall (c : Box := default) : let n := 1; b.size = n → A.Tall c := by
  exact Unused

omit [Inhabited Box] in
-- why
private lemma cases : ∀ n : Nat, |n| = n
  | 0 => rfl
  | n + 1 => rfl

theorem _root_.C.up : ∃ x, x := A.Tall in_proof
end A.B
'''
INDEX = {
    "A.Box": ("Base", 9, []), "A.Box.mk": ("Base", 11, []), "A.Box.size": ("Base", 13, []), "A.Box.Small": ("Base", 18, ["A.Box", "A.Box.size"]),
    "A.Unused": ("Base", 23, []), "A.instInhabitedBox": ("Base", 26, ["A.Box.mk", "A.Box"]), "A.Tall": ("Base", 30, ["A.Box", "A.Box.Small", "A.Unused"]),
    "A.B.tall": ("Top", 7, ["A.Box", "A.Tall", "A.Unused", "A.instInhabitedBox", "A.Box.size"]), "A.B.cases": ("Top", None, []),
    "C.up": ("Top", 18, ["A.Tall"]), "A.B.tall._simp_1": ("Top", None, [])}


def made(d, reviews=(), out=("Base", "Top"), index=INDEX):
    """A Proof over the files above."""
    src, atlas = Path(d) / "lean", Path(d) / "atlas"
    (src / "src").mkdir(parents=True)
    (atlas / "data").mkdir(parents=True)
    (atlas / "reviews").mkdir()
    (src / "src/Base.lean").write_text(BASE)
    (src / "src/Top.lean").write_text(TOP)
    with gzip.open(atlas / ls.DECLARATIONS, "wt") as f:
        json.dump({k: {"module": m, "line": n, "step": m.lower(), "uses": u} for k, (m, n, u) in index.items()}, f)
    (atlas / ls.OUT).write_text(json.dumps({"reviewers": {m: 1 for m in out}}))
    for i, r in enumerate(reviews):
        (atlas / f"reviews/{i}.json").write_text(json.dumps(r))
    at = {"repo": "o/lean", "commit": "c" * 40, "src": "src", "index_repo": "o/atlas", "index_commit": "d" * 40, "skip": ["Skipped"]}
    with mock.patch.object(ls.config, "get", lambda key: at), mock.patch.object(ls, "fetched", lambda repo, _: src if repo == "o/lean" else atlas):
        return ls.Proof("made")


class TextTest(unittest.TestCase):
    def test_blanked_comments_keep_every_offset(self):
        src = 'a /- b\n /- c -/ -/ d -- e\n«--» "/-" f\' -- g'
        got = ls._bare(src, True)
        self.assertEqual((len(got), got.count("\n")), (len(src), 2))
        self.assertEqual(got.split(), ["a", "d", "«--»", '"/-"', "f'"])

    def test_a_comment_never_closed_hides_the_rest(self):
        self.assertEqual(ls.uncommented("a\n/- b /- c -/\nd"), "a")

    def test_a_statement_ends_where_its_proof_begins(self):
        for text, said in (("theorem a (x : N := 1) : p := by q", "theorem a (x : N := 1) : p"),
                           ("theorem a : let x := 1; p x := q", "theorem a : let x := 1; p x"),
                           ("theorem a : have y : r := s\n  p := q", "theorem a : have y : r := s\n  p"),
                           ("theorem a (h : r.let) : p := q", "theorem a (h : r.let) : p"),
                           ("theorem a : N → p\n  | 0 => q\n  | _ => r", "theorem a : N → p"),
                           ("theorem a : p ↔\n    |x| ≤ 1 := q", "theorem a : p ↔\n    |x| ≤ 1"),
                           ("axiom a : p", "axiom a : p")):
            with self.subTest(text=text):
                self.assertEqual(ls.statement(text), said)


class GitTest(unittest.TestCase):
    def test_git_keeps_the_way_to_the_network_and_nothing_else_of_ours(self):
        ours = {"PATH": "/bin", "HTTPS_PROXY": "http://proxy:1", "SSL_CERT_FILE": "/ca.pem", "GITHUB_TOKEN": "t", "GIT_ASKPASS": "a"}
        with mock.patch.dict(os.environ, ours, clear=True), mock.patch.object(ls.subprocess, "run") as run:
            run.return_value.returncode = 0
            ls.git(".", "init")
        env = run.call_args.kwargs["env"]
        self.assertEqual((env["HTTPS_PROXY"], env["SSL_CERT_FILE"], env["HOME"]), ("http://proxy:1", "/ca.pem", "/nonexistent"))
        self.assertFalse({"GITHUB_TOKEN", "GIT_ASKPASS"} & set(env))


class ProofTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.proof = made(self.dir)

    def test_every_declaration_has_its_name_in_full(self):
        self.assertEqual([d["name"] for d in self.proof.file("Base").declared],
                         ["A.Box", "A.Box.Small", "A.Unused", None, "A.Tall"])
        self.assertEqual([d["name"] for d in self.proof.file("Top").declared], ["A.B.tall", "A.B.cases", "C.up"])

    def test_a_statement_comes_with_what_it_is_read_under(self):
        got = self.proof.read("Top", "A.B.tall", 10000)
        self.assertEqual(got["target"]["signature"], "open A\nvariable (b : Box) [Inhabited Box]\n@[simp, foo (bar := 1)]\n"
                         "theorem tall (c : Box := default) : let n := 1; b.size = n → A.Tall c")
        self.assertEqual(got["target"]["kind"], "theorem")
        self.assertEqual(got["from_source"]["url"], f"https://github.com/o/lean/blob/{'c' * 40}/src/Top.lean#L8")

    def test_it_rests_on_what_its_statement_names_and_what_those_use(self):
        got = self.proof.read("Top", "A.B.tall", 10000)
        # A field stands for its structure. Tall is a definition, so all it uses counts; a proof's own use is only named.
        self.assertEqual([d["name"] for d in got["rests_on"]], ["A.Box", "A.Tall", "A.Box.Small", "A.Unused"])
        small = got["rests_on"][2]
        self.assertIn("variable (b : Box)", small["signature"])
        self.assertIn('local notation "‖" x "‖" => size x', small["signature"])
        self.assertNotIn("a type", small["signature"])

    def test_what_uses_it_comes_from_the_index(self):
        def shown(name, most=5):
            got = self.proof.users(name, most, 10000)
            return [u["name"] for u in got["shown"]], got["of"]
        self.assertEqual(shown("A.Unused"), (["A.B.tall", "A.Tall"], 2))  # another file's first
        self.assertEqual(shown("A.Unused", 1), (["A.B.tall"], 2))
        self.assertEqual(shown("A.Box"), (["A.B.tall", "A.Box.Small", "A.instInhabitedBox", "A.Tall"], 4))  # its field and constructor count, once
        self.assertEqual(shown("C.up"), ([], 0))
        self.proof.at["skip"] = ["Top"]
        self.assertEqual(shown("A.Unused"), (["A.Tall"], 2))  # counted, not shown

    def test_a_long_use_is_cut_to_its_statement_and_the_lines_around(self):
        text = "-- why\ntheorem long (n : Nat) :\n    n = n := by\n" + "  skip\n" * 40 + "  exact A.three n\n" + "  skip\n" * 40
        (Path(self.dir) / "Long.lean").write_text(text)
        (d,) = ls.File(Path(self.dir) / "Long.lean").declared
        got = ls.excerpt(Path(self.dir) / "Long.lean", d, ["A.three"], 300)
        self.assertEqual(got.split("\n"), ["-- why", "theorem long (n : Nat) :", "    n = n := by", "  …",
                                           "  skip", "  skip", "  exact A.three n", "  skip", "  skip", "  …"])
        self.assertLess(len(ls.excerpt(Path(self.dir) / "Long.lean", d, ["skip"], 100)), 110)

    def test_on_disk_what_uses_it_is_found_by_name_in_the_files_that_import_it(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as away:
            for f, text in {"A.lean": "theorem N.a : p := q\ntheorem same : p := N.a\n", "B/C.lean": "import A\nopen N\ntheorem c : p := a -- a\n",
                            "D.lean": "import B.C\ntheorem d : p := by\n  exact h.a\n-- N.a\ntheorem Other.a : p := M.a\n",
                            "Apart.lean": "theorem e : p := N.a\n", ".lake/F.lean": "import A\ntheorem f : p := N.a\n"}.items():
                (Path(d) / f).parent.mkdir(exist_ok=True)
                (Path(d) / f).write_text(text)
            (Path(away) / "G.lean").write_text("import A\ntheorem g : p := N.a\n")
            (Path(d) / "G.lean").symlink_to(Path(away) / "G.lean")
            got = ls.users_in([d], "A", "N.a", 5, 1000)
        self.assertEqual([(u["module"], u["name"]) for u in got["shown"]], [("B.C", "c"), ("D", "d"), ("A", "same")])
        self.assertTrue(got["by_name"])

    def test_a_name_only_the_proof_has_is_told_apart(self):
        got = self.proof.read("Top", "C.up", 10000)
        self.assertEqual((got["target"]["signature"].splitlines()[-1], got["rests_on"]), ("theorem _root_.C.up : ∃ x, x", []))
        self.assertEqual(got["from_source"]["unnamed"], ["A.Tall"])

    def test_a_command_ending_in_in_goes_with_the_next(self):
        got = self.proof.read("Top", "A.B.cases", 10000)["target"]
        self.assertIn("omit [Inhabited Box] in\nprivate lemma cases : ∀ n : Nat, |n| = n", got["signature"])
        self.assertNotIn("rfl", got["signature"])

    def test_a_section_takes_its_variables_with_it(self):
        self.assertNotIn("h : b.Small", self.proof.read("Base", "A.instInhabitedBox", 9999)["target"]["signature"])
        self.assertIn("h : b.Small", self.proof.read("Base", "A.Unused", 9999)["target"]["signature"])

    def test_past_the_cap_the_furthest_are_named(self):
        got = self.proof.read("Top", "A.B.tall", 120)
        self.assertEqual([d["name"] for d in got["rests_on"]], ["A.Box"])
        self.assertEqual(got["from_source"]["left"], ["A.Tall", "A.Box.Small", "A.Unused"])

    def test_what_has_no_statement_of_its_own_is_not_read(self):
        for module, name, why in (("Top", "A.B.tall._simp_1", "no declaration"), ("Base", "A.B.tall", "no declaration"),
                                  ("Base", "A.Box.size", "from A.Box"), ("../x", "x", "no declaration")):
            with self.subTest(name=name), self.assertRaisesRegex(ls.Missing, why):
                self.proof.read(module, name, 9999)

    def test_a_module_leads_nowhere_else(self):
        for module in ("../../etc", "A/B", "Nope", ""):
            with self.subTest(module=module), self.assertRaises(ls.Missing):
                self.proof.path(module)

    def test_definitions_come_first_then_the_fewest_beneath(self):
        self.assertEqual([(r[0], r[3]) for r in self.proof.queue()], [
            ("A.Box", 0), ("A.Unused", 0), ("A.Box.Small", 1), ("A.Tall", 3), ("A.B.cases", 0), ("C.up", 0), ("A.B.tall", 4)])

    def test_what_is_read_or_in_another_step_is_passed_over(self):
        self.assertEqual([r[0] for r in self.proof.queue(["top"], lambda m, n: n == "C.up")], ["A.B.cases", "A.B.tall"])

    def test_two_approvals_by_two_people_take_a_file_out(self):
        def by(who, target="Base", kind="approve", behalf=None):
            return {"target": target, "kind": kind, "reviewer": who, "onBehalfOf": behalf}
        for reviews, left in (([by("a"), by("b")], ["Top"]), ([by("a"), by("A")], ["Base", "Top"]), ([by("a"), by("b", kind="gap")], ["Base", "Top"]),
                              ([by("a", behalf="J. Doe, X"), by("a", behalf="K Roe, X")], ["Top"]),
                              ([by("a", behalf="J. Doe, X"), by("b", behalf="J Doe, Y")], ["Base", "Top"])):
            with self.subTest(reviews=reviews), tempfile.TemporaryDirectory() as d:
                self.assertEqual(sorted({r[1] for r in made(d, reviews).queue()}), left)

    def test_a_skipped_module_is_passed_over(self):
        self.proof.at["skip"] = ["Base"]
        self.assertEqual({r[1] for r in self.proof.queue()}, {"Top"})


# The seven theorems of Lib.Analytic.Landau: the first 12 hex of the SHA-256 of
# each statement as it stands in the file, every run of blanks as one space.
LANDAU = {
    "New.mem_integrableExpSet_of_summable_taylor": "e46679301565",
    "New.exists_mul_exp_le": "c34701d15c95",
    "New.exists_measure_laplace_eq": "95dbc6f644b4",
    "New.eventuallyEq_of_eq_far_right": "f6890d7e9c0c",
    "New.exists_Ioi_subset_integrableExpSet_of_analyticAt": "5b9adf00f5c8",
    "New.exists_Ioi_subset_integrableExpSet": "34068cd6cc4d",
    "New.IsPolar.landau": "a84d70053da5",
}


def cached():
    at = ls.config.get("proofs.grh-lean")
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "lean-source"
    return all((base / f"{at[r].replace('/', '--')}@{at[c]}").is_dir() for r, c in (("repo", "commit"), ("index_repo", "index_commit")))


@unittest.skipUnless(cached(), "the real proof is not fetched here")
class RealTest(unittest.TestCase):
    def test_landaus_seven_statements_come_out_whole(self):
        proof = ls.Proof("grh-lean")
        self.assertEqual({n for n in proof.modules["Lib.Analytic.Landau"]}, set(LANDAU))
        for name, sha in LANDAU.items():
            with self.subTest(name=name):
                said = " ".join(ls.statement(proof.declared(name)[1]["text"]).split())
                self.assertEqual(hashlib.sha256(said.encode()).hexdigest()[:12], sha)
        self.assertEqual([d["name"] for d in proof.read("Lib.Analytic.Landau", "New.IsPolar.landau", 40000)["rests_on"]], ["New.IsPolar"])


if __name__ == "__main__":
    unittest.main()
