#!/usr/bin/env python3
# Tests for next-statement. Run: python3 bin/next-statement.test.py
# The order itself is lib/lean_source.test.py's.
import importlib.machinery
import importlib.util
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "next-statement"
spec = importlib.util.spec_from_loader("next_statement", importlib.machinery.SourceFileLoader("next_statement", str(ENGINE)))
ns = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ns)


class Proof:
    index = {"a": {"step": "one"}, "b": {"step": "two"}}

    def __init__(self, name):
        pass

    def queue(self, steps, read):
        rows = [("X.a", "M", "definition", 0, 1), ("X.b", "M", "theorem", 1, 0), ("X.c", "M", "theorem", 2, 0)]
        return [r for r in rows if not read(r[1], r[0]) and "two" not in steps]


class NextTest(unittest.TestCase):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as d, redirect_stdout(out), redirect_stderr(err), \
                mock.patch.multiple(ns.lean_source, Proof=Proof, names=lambda: ["book"]):
            (Path(d) / "M_X.a.jsonl").write_text("{}\n")  # where back-translate keeps book:M:X.a
            code = ns.main(["book", "--keep", d, *args])
        return code, out.getvalue(), err.getvalue()

    def test_the_first_unread_is_named_and_why_is_apart(self):
        self.assertEqual(self.run_main(), (0, "book:M:X.b\n", "next-statement: theorem, 1 project definition beneath, its file has 0 approvals\n"))

    def test_more_than_one(self):
        self.assertEqual(self.run_main("-n", "5")[1], "book:M:X.b\nbook:M:X.c\n")

    def test_none_left(self):
        self.assertEqual(self.run_main("--step", "two"), (1, "", "next-statement: nothing left to read\n"))

    def test_usage(self):
        for args in (["--step", "three"], ["-n", "0"]):
            with self.subTest(args=args), self.assertRaises(SystemExit) as e:
                self.run_main(*args)
            self.assertEqual(e.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
