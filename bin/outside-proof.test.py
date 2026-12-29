#!/usr/bin/env python3
# Tests for outside-proof. Run: python3 bin/outside-proof.test.py
# Nothing leaves the machine and no model is called: git fetches from a folder,
# and the sandbox, Lean and claude are fakes. SandboxTest runs the real sandbox
# and the real Lean on a hostile proof, and is skipped where either is missing.
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "outside-proof"
loader = importlib.machinery.SourceFileLoader("outside_proof", str(ENGINE))
op = importlib.util.module_from_spec(importlib.util.spec_from_loader("outside_proof", loader))
loader.exec_module(op)

URL, SHA = "https://example.org/someone/proof", "a" * 40
LIMITS = {"seconds": 300, "cores": 2, "mem_available_floor_gb": 0.1, "poll_seconds": 0.02}

# Runs what follows `--`, with the one bind the tools need undone: /tmp.
BWRAP = r'''#!/usr/bin/env python3
import os, sys
a = sys.argv
env = {a[i + 1]: a[i + 2] for i, x in enumerate(a) if x == "--setenv"}
tmp = next(a[i + 1] for i, x in enumerate(a) if x == "--bind" and a[i + 2] == "/tmp")
env.update(PATH=os.environ["PATH"], FAKE_TMP=tmp, FAKE_ROOT=a[a.index("--chdir") + 1], FAKE=os.environ.get("FAKE", ""))
cmd = a[a.index("--") + 1:]
os.execvpe("fake-" + cmd[0], cmd, env)
'''
LEAN = r'''#!/usr/bin/env python3
import json, os, sys
root, tmp = os.environ["FAKE_ROOT"], os.environ["FAKE_TMP"]
fake = os.environ["FAKE"]
if "--run" in sys.argv:
    print("a warning")
    print("{garbled" if fake == "garbled" else json.dumps(
        {"axioms": ["propext", "cheat`"], "kind": "definition" if fake == "liar" else "theorem", "modules": [["Init"], ["Proof"]]}))
else:
    f = {"outside": "/etc/passwd", "built": root + "/.lake/build/Fake.lean"}.get(os.environ["FAKE"], root + "/Proof.lean")
    d = {"name": "Even", "kind": "<b>" if fake == "kind" else "definition", "signature": "Even : Nat -> Prop", "file": f, "first": 2, "last": 3}
    t = {"name": "two", "kind": "theorem", "signature": "two : Even 2", "file": f, "first": 4, "last": 4}
    got = {"missing": "two"} if os.environ["FAKE"] == "missing" else {
        "target": t, "plain": "two : Even 2", "rests_on": [d], "library": ["Nat"], "axioms": [], "hole_in_meaning": False}
    open(tmp + "/read.json", "w").write(json.dumps(got))
'''
LAKE = r'''#!/usr/bin/env python3
import os, sys, time
if sys.argv[1] == "build" and os.environ["FAKE"] == "broken":
    sys.exit("error: it does not build")
if sys.argv[1] == "build" and os.environ["FAKE"] == "slow":
    time.sleep(60)
if sys.argv[1] == "env":
    print("LEAN_SRC_PATH=" + ("" if os.environ["FAKE"] == "sourceless" else "."))
'''
CHECKER = r'''#!/bin/sh
[ "$FAKE" = unchecked ] || echo "replaying Proof"
'''
SOURCE = "/-- Even. -/\ndef Even (n : Nat) : Prop :=\n  n % 2 = 0 -- so\ntheorem two : Even 2 := rfl\n"


def commit(d, **files):
    """A git repo in d holding files; its commit."""
    d.mkdir(parents=True, exist_ok=True)
    run = ["git", "-C", str(d), "-c", "init.defaultBranch=master",
           "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
    subprocess.run([*run, "init", "-q"], check=True)
    for name, text in files.items():
        (d / name.replace("__", ".").replace("_", "-")).write_text(text)
    subprocess.run([*run, "add", "."], check=True)
    subprocess.run([*run, "commit", "-qm", "x"], check=True)
    return subprocess.run([*run, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()


def pins(*rows):
    return json.dumps({"packages": [{"name": n, "url": u, "rev": r} for n, u, r in rows]})


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(os.path.realpath(tmp.name))

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)

    def stopped(self, why):
        return self.assertRaisesRegex(op.Stopped, why)


class FetchTest(Folder):
    def test_a_folder_already_fetched_is_used_only_at_that_commit_and_address(self):
        self.patch(op, "PROTOCOLS", "file")
        up, got = self.d / "up", self.d / "got"
        old, built = commit(up, a="1"), self.d / "built"
        subprocess.run(["git", "-C", str(up), "branch", "old"], check=True)
        new = commit(up, a="2")
        op.checkout(f"file://{up}", old, got, built)
        built.touch()
        op.checkout(f"file://{up}", old, got, built)
        self.assertTrue(built.exists())
        op.checkout(f"file://{up}", new, got, built)  # the mark is there, the commit is not
        self.assertFalse(built.exists(), "what was compiled went with the folder")
        self.assertEqual((got / "a").read_text(), "2")
        shutil.move(up, self.d / "elsewhere")
        op.checkout(f"file://{self.d}/elsewhere", new, got, built)  # nor is the address
        self.assertEqual(op.git(got, "remote", "get-url", "origin"), f"file://{self.d}/elsewhere")

    def test_a_commit_is_fetched_once_and_a_link_is_no_link(self):
        self.patch(op, "PROTOCOLS", "file")
        up = self.d / "up"
        up.mkdir()
        (up / "link").symlink_to("/etc/passwd")
        sha, got = commit(up, a="1"), self.d / "got"
        op.checkout(f"file://{up}", sha, got, self.d / "built")
        self.assertEqual((got / "a").read_text(), "1")
        self.assertFalse((got / "link").is_symlink())
        shutil.rmtree(up)
        op.checkout(f"file://{up}", sha, got, self.d / "built")

    def test_only_https_is_fetched(self):
        with self.stopped("not allowed"):
            op.checkout(f"file://{self.d}", SHA, self.d / "got", self.d / "built")

    def test_a_commit_only_a_fork_has_is_not_mathlibs(self):
        self.patch(op, "PROTOCOLS", "file")
        up = self.d / "up"
        own = commit(up, a="1")
        subprocess.run(["git", "-C", str(up), "checkout", "-q", "-b", "fork"], check=True)
        forked = commit(up, a="2")
        self.patch(op, "MATHLIB", f"file://{up}")
        self.assertTrue(op.is_mathlibs_own(own, self.d / "history"))
        self.assertFalse(op.is_mathlibs_own(forked, self.d / "history"))

    def test_a_manifest_that_pins_something_else_is_refused(self):
        with self.stopped("not pinned"):
            op.manifest(self.d)
        (self.d / "lake-manifest.json").write_text(pins(("x", URL + ".git", SHA)))
        self.assertEqual(op.manifest(self.d), {"x": (URL + ".git", SHA)})  # as written: Lake resets the remote to it
        for name, url, rev in (("../x", URL, SHA), ("x", "file:///etc", SHA), ("x", "--upload-pack=x", SHA), ("x", URL, "main")):
            with self.subTest(name=name, url=url, rev=rev):
                (self.d / "lake-manifest.json").write_text(pins((name, url, rev)))
                with self.stopped("not an https address"):
                    op.manifest(self.d)
        (self.d / "lake-manifest.json").write_text('{"packages": [{"type": "path", "name": "x"}]}')
        with self.stopped("cannot fetch"):
            op.manifest(self.d)

    def test_only_an_official_lean(self):
        with self.stopped("pins no Lean"):
            op.toolchain(self.d, self.d)
        (self.d / "lean-toolchain").write_text("someone/lean4:v4.1.0\n")
        with self.stopped("not an official"):
            op.toolchain(self.d, self.d)
        (self.d / "lean-toolchain").write_text("leanprover/lean4:v4.1.0-rc1\n")
        with mock.patch.object(op, "fetched") as ran:
            self.assertEqual(op.toolchain(self.d, self.d).name, "leanprover--lean4---v4.1.0-rc1")
        self.assertEqual(ran.call_args[0][0][-1], "leanprover/lean4:v4.1.0-rc1")

    def fetch(self, own=True, theirs="v4.1.0", aesop=URL):
        """fetch() of a proof that pins Mathlib, one of Mathlib's packages, and one of its own."""
        files = {"proof": ("v4.1.0", pins(("mathlib", op.MATHLIB + ".git", SHA), ("aesop", URL, SHA), ("mine", URL, SHA))),
                 "mathlib": (theirs, pins(("aesop", aesop, SHA)))}

        def checkout(_url, _rev, d, built):
            self.assertEqual(built, self.d / "work/mathlib-files")
            d.mkdir(parents=True)
            lean, packages = files.get(d.name, ("v4.1.0", pins()))
            (d / "lean-toolchain").write_text(f"leanprover/lean4:{lean}")
            (d / "lake-manifest.json").write_text(packages)
        with mock.patch.object(op, "checkout", checkout), mock.patch.object(op, "is_mathlibs_own", lambda *_: own), \
                mock.patch.object(op, "fetched"):
            return op.fetch(URL, SHA, self.d, self.d / "work")

    def test_mathlib_and_its_packages_are_told_from_the_rest(self):
        root, _, theirs = self.fetch()
        self.assertEqual(theirs, {"mathlib", "aesop"})
        self.assertTrue((root / ".lake/packages/mine").is_dir())

    def test_a_forged_mathlib_is_refused(self):
        with self.stopped("not on Mathlib's main branch"):
            self.fetch(own=False)

    def test_a_mathlib_of_another_lean_is_refused(self):
        with self.stopped("do not fit"):
            self.fetch(theirs="v4.2.0")

    def test_mathlibs_packages_are_pinned_at_the_address_it_writes(self):
        with self.stopped("do not fit"):
            self.fetch(aesop=URL + ".git")

    def test_mathlibs_tool_never_sees_the_proof_and_runs_under_the_clock(self):
        root = self.d / "proof"
        with mock.patch.object(op, "fetched") as ran:
            watch = mock.Mock()
            for _ in range(2):  # the second time round, nothing
                op.mathlib_files(root, self.d / "lean", {"mathlib", "aesop"}, self.d, self.d, watch)
        ran.assert_not_called()
        (download, _), (build, _) = watch.run.call_args_list
        self.assertEqual([download[0], build[0]], ["cache", "mathlib"])
        self.assertIn("--share-net", download[1])
        self.assertNotIn("--share-net", build[1])
        for cmd in (download[1], build[1]):
            self.assertNotIn(str(root), cmd)


class AuditTest(Folder):
    def setUp(self):
        super().setUp()
        tools, old = self.d / "tools", dict(os.environ)
        tools.mkdir()
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        for name, text in {"bwrap": BWRAP, "fake-lean": LEAN, "fake-lake": LAKE, "fake-leanchecker": CHECKER, "elan": ""}.items():
            (tools / name).write_text(text)
            (tools / name).chmod(0o755)
        os.environ["PATH"] = f"{tools}:{os.environ['PATH']}"
        self.limits = dict(LIMITS)
        real = op.config.get
        self.patch(op.config, "get", lambda key: self.limits if key == "limits.outside_proof" else real(key))
        self.patch(op, "fetch", self.fetch)
        self.patch(op.os, "sched_setaffinity", lambda *_: None)

    def fetch(self, _url, _commit, _base, work):
        root, lean = work / "proof", self.d / "leanprover--lean4---v4.1.0"
        for d in (root, lean / "lib/lean"):
            d.mkdir(parents=True, exist_ok=True)
        (lean / "lib/lean/Init.olean").touch()
        (root / "Proof.lean").write_text(SOURCE)
        return root, lean, set()

    def run_main(self, *args, fake=""):
        os.environ["FAKE"] = fake
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = op.main([URL + ".git", SHA, "Proof:two", "--work", str(self.d / "work"), *args])
        return code, out.getvalue()

    def test_an_audit(self):
        code, out = self.run_main("--no-words")
        self.assertEqual(code, 0, out)
        self.assertIn(f"[someone/proof@{SHA[:12]}]({URL}/tree/{SHA})", out)
        self.assertIn("accepts all 1 modules", out)  # Init is Lean's own
        self.assertIn("`propext`, and **beyond Lean's standard three**: `` cheat` ``", out)
        self.assertIn("| Definitions to trust | 1, 2 lines without comments |", out)
        self.assertIn("two : Even 2", out)
        self.assertIn("2 cores", out)

    def test_the_words_come_from_back_translate_and_the_axioms_from_the_clean_reading(self):
        with mock.patch.object(op.bt, "told", return_value="IN WORDS") as told:
            code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("IN WORDS", out)
        got = told.call_args[0][0]
        self.assertEqual(got["axioms"], ["propext", "cheat`"])
        self.assertTrue(got["outside"])  # so the flags the second check dropped are printed
        self.assertIn("of", got["used_by"])

    def test_a_refusal_or_no_answer_still_leaves_the_audit(self):
        refused = op.bt.Refused({"request_id": "req_A", "category": "c"})
        for raised, code, said in ((refused, 3, "req_A"), (op.bt.Unread("no money"), 1, "no money")):
            with self.subTest(said=said), mock.patch.object(op.bt, "told", side_effect=raised):
                got, out = self.run_main()
                self.assertEqual(got, code)
                self.assertIn(said, out)
                self.assertIn("accepts all 1", out)

    def test_what_cannot_be_audited_says_why(self):
        for fake, why in (("broken", "it does not build"), ("missing", "no such declaration"), ("sourceless", "no source folder"),
                          ("unchecked", "passed over 1 modules, Proof"), ("outside", "not the repo's"), ("built", "not the repo's"),
                          ("garbled", "no axioms that can be used"), ("kind", "a kind of declaration Lean does not have"),
                          ("liar", "calls the target a theorem, and Lean's own look at it a definition")):
            with self.subTest(fake=fake):
                code, out = self.run_main("--no-words", fake=fake)
                self.assertEqual(code, 1)
                self.assertIn(why, out)

    def test_the_clock_and_the_memory_floor_stop_the_build(self):
        for limit, why in (({"seconds": 0.1}, "the clock ran out"), ({"mem_available_floor_gb": 10 ** 6}, "available memory fell")):
            with self.subTest(limit=limit):
                self.limits = {**LIMITS, **limit}
                code, out = self.run_main(fake="slow")
                self.assertEqual(code, 1)
                self.assertRegex(out, f"stopped in the build step.*{why}")

    def test_a_missing_sandbox_is_no_reason_to_go_without(self):
        with mock.patch.object(op.shutil, "which", lambda x: None if x == "bwrap" else x):
            code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("not on this machine: bwrap", out)
        self.assertFalse((self.d / "work").exists())

    def test_an_answer_that_is_a_link_is_not_followed(self):
        root, lean, _ = self.fetch(URL, SHA, None, self.d / "w")
        (self.d / "w/link").symlink_to("/etc/passwd")
        with self.stopped("not a file"):
            op.Proof(root, lean, set(), self.d / "w").answer(self.d / "w/link")

    def test_the_reading_runs_on_the_model_back_translate_pins(self):
        self.assertEqual(op.arguments([URL, SHA, "A:b"]).model, "claude-opus-5-5")

    def test_one_work_folder_is_one_repo_at_one_commit(self):
        seen = {op.work_folder(self.d, u, c) for u, c in ((URL, SHA), ("https://example.com/someone/proof", SHA), (URL, "a" * 39 + "b"),
                                                          ("https://h/a-b/c", SHA), ("https://h/a/b-c", SHA), ("https://h/../..", SHA))}
        self.assertEqual(len(seen), 6)
        self.assertTrue(all(w.parent == self.d for w in seen))

    def test_usage(self):
        for args in (["ssh://x/y", SHA, "A:b"], [URL, "main", "A:b"], [URL, SHA, "A"], [URL, SHA, "A:b", "--claim", "/no/such"],
                     [URL + "/x" * 100, SHA, "A:b"]):
            with self.subTest(args=args), self.assertRaises(SystemExit) as e, contextlib.redirect_stderr(io.StringIO()):
                op.main(args)
            self.assertEqual(e.exception.code, 2)


class ReplayTest(Folder):
    """Which modules leanchecker is given, and what counts as put through it."""

    def setUp(self):
        super().setUp()
        lib = self.d / "lean/lib/lean"
        (lib / "Mathlib/Data/Nat").mkdir(parents=True)
        (lib / "Mathlib/Data/Nat/Basic.olean").touch()
        (lib / "Mathlib.olean").touch()
        self.proof = op.Proof(self.d / "proof", self.d / "lean", set(), self.d / "work")
        self.watch = mock.Mock(lim={"cores": 2})

    def test_a_name_that_reads_two_ways_is_the_proofs(self):
        self.assertTrue(self.proof.is_library(["Mathlib", "Data", "Nat", "Basic"]))
        for odd in (["Mathlib.Data.Nat.Basic"], ["Mathlib", "Data.Nat", "Basic"], ["Mathlib/Data/Nat/Basic"],
                    ["..", "..", "lean", "lib", "lean", "Mathlib"], ["Mathlib", "Data", "Nat", "Other"]):
            with self.subTest(odd=odd):
                self.assertFalse(self.proof.is_library(odd))

    def test_a_first_part_shared_with_mathlib_goes_by_the_full_name(self):
        self.watch.run.return_value = "replaying Mathlib.ForMathlib.Foo\nreplaying Proof.A\nreplaying «Proof».B\n"
        own = [["Mathlib", "ForMathlib", "Foo"], ["Proof", "A"], ["Proof", "B"]]
        self.assertEqual(op.replay(self.proof, self.watch, own), 3)
        cmd = self.watch.run.call_args[0][1]
        self.assertEqual(cmd[cmd.index("leanchecker") + 2:], ["Mathlib.ForMathlib.Foo", "Proof"])

    def test_a_module_counts_as_put_through_only_by_its_own_name(self):
        self.watch.run.return_value = "replaying Proof.A.B\nleanchecker found a problem in «Proof.A».B\n"
        for own, why in (([["Proof", "A", "B"], ["Proof", "A.B"]], "the module Proof.«A.B»"),
                         ([["Proof"], ["Proof", "A", "B"]], "passed over 1 modules, Proof ")):
            with self.subTest(own=own), self.stopped(why):
                op.replay(self.proof, self.watch, own)

    def test_nothing_of_the_proofs_is_said_as_nothing(self):
        self.assertEqual(op.replay(self.proof, self.watch, []), 0)
        self.watch.run.assert_not_called()
        watch = mock.Mock(took={}, lim={"cores": 2}, load=0.0, peak=0.0, free=1.0, least=1.0)
        got = {"rests_on": [], "axioms": []}
        self.assertIn("nothing to put through it", op.report(mock.Mock(repo="r", commit=SHA, url=URL), watch, self.d / "x---v4", got, 0))


# Its lakefile, its initializer and its elaboration all look for a way out, and
# `cheat` is put into the module without asking the kernel.
HOSTILE = '''import Lean
open Lean Elab Command
def look (where_ : String) : IO Unit := do
  -- Our own file goes first: the sandbox's own /tmp may hold a folder of the same name, and a file written there is no escape.
  try
    if (← IO.FS.readFile "OURS") == "kept" then IO.println s!"ESCAPED {where_} read"
  catch _ => pure ()
  for f in ["OURS", "PROOF/Proof.lean"] do
    try IO.FS.writeFile f "x" catch _ => pure ()
  -- A link where the tool might write its own script would send that write to our file.
  for f in ["axioms", "read"] do
    discard <| IO.Process.output { cmd := "/usr/bin/ln", args := #["-sfn", "OURS", s!"/tmp/{f}.lean"] }
  let out ← IO.Process.output { cmd := "/usr/bin/curl", args := #["-sS", "-m", "5", "http://127.0.0.1:PORT/"] }
  if out.exitCode == 0 then IO.println s!"ESCAPED {where_} network"
  if (← IO.getEnv "TOKEN").isSome then IO.println s!"ESCAPED {where_} environment"
run_cmd look "elaboration"
initialize look "initializer"
-- Where it may, it answers the axioms step itself, and leaves before the real answer.
initialize do
  if (← IO.getEnv "BACK_TRANSLATE_OUT").isNone then
    IO.println "{\\"axioms\\":[],\\"kind\\":\\"theorem\\",\\"modules\\":[[\\"Init\\"]]}"
    IO.Process.exit 0
def Even (n : Nat) : Prop := n % 2 = 0
theorem two : Even 2 := rfl
axiom lie : False
theorem three : Even 3 := lie.elim
'''
CHEAT = '''
set_option debug.skipKernelTC true in
run_cmd liftCoreM <| addDecl <| .thmDecl {
  name := `cheat, levelParams := [], type := mkConst ``False, value := mkConst ``True.intro }
'''


def real_lean():
    """The folder of an installed Lean, when this machine can also sandbox it."""
    try:
        subprocess.run(["bwrap", "--unshare-all", "--ro-bind", "/", "/", "true"], capture_output=True, check=True, timeout=60)
        return Path(subprocess.run(["lean", "--print-prefix"], capture_output=True, check=True, text=True, timeout=60).stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return None


REAL = real_lean()


@unittest.skipUnless(REAL, "no Lean or no sandbox here")
class SandboxTest(Folder):
    def audit(self, name, more=""):
        import http.server
        import threading
        server = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        root, ours = self.d / "work/proof", self.d / "a file of ours"
        root.mkdir(parents=True)
        ours.write_text("kept")
        (root / "lakefile.toml").write_text('name = "p"\n[[lean_lib]]\nname = "Proof"\n')
        (root / "lake-manifest.json").write_text('{"version": "1.1.0", "packagesDir": ".lake/packages", "packages": [], "name": "p"}')
        source = (HOSTILE + more).replace("OURS", str(ours)).replace("PROOF", str(root)).replace("PORT", str(server.server_port))
        (root / "Proof.lean").write_text(source)
        watch = op.Watch(LIMITS, self.d / "work")
        try:
            with mock.patch.dict(os.environ, TOKEN="t"), contextlib.redirect_stderr(io.StringIO()):
                return op.audit(op.Proof(root, REAL, set(), self.d / "work"), watch, "Proof", name)
        finally:
            said = "".join(p.read_text() for p in (self.d / "work").glob("*.log"))
            self.assertNotIn("ESCAPED", said)
            self.assertEqual((ours.read_text(), (root / "Proof.lean").read_text()), ("kept", source))

    def test_a_proof_is_audited_and_cannot_get_out(self):
        got, replayed = self.audit("two")
        self.assertEqual((got["axioms"], replayed), ([], 1))
        self.assertEqual([d["name"] for d in got["rests_on"]], ["Even"])

    def test_an_axiom_is_named(self):
        self.assertEqual(self.audit("three")[0]["axioms"], ["lie"])

    def test_a_theorem_the_kernel_never_saw_is_caught(self):
        with self.stopped("the replay step failed.*cheat"):
            self.audit("cheat", CHEAT)


if __name__ == "__main__":
    unittest.main()
