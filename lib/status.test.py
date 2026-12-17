#!/usr/bin/env python3
# Tests for lib/status.py. Run: python3 lib/status.test.py
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import status  # noqa: E402
from status import FAIL, OK, WARN  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

# A status word of a tool's own, where a row's status is made: a tuple that
# opens with one, or one chosen by a conditional, or a line printed starting
# with a lowercase ok. Ends a line with `# not a status` where the word is no
# check status (a CSS class, a log field another schema owns).
WORD = r"""["'](?:ok|warn|warning|bad|good|fail|failed|pass|passed|over|error|PASS|BAD)["']"""
AD_HOC = re.compile("|".join([
    r"(?:return|\[|=)\s*\(\s*" + WORD + r"\s*,",       # return ("bad", value)
    WORD + r"\s+if\b",                                 # "ok" if x else ...
    r"\belse\s+" + WORD,                               # ... else "bad"
    r"\belse\s+[\"']FAIL[\"']|[\"']OK[\"']\s+if\b",     # a bare literal where status.FAIL / OK belongs
    r"(?:print|printf|append)\W+[\"']ok[ :]",          # print("ok: ...")
    r"[\"']ok (?=\w+[ :])",                            # "ok quota graphql: ..."
]))
OPT_OUT = "# not a status"


def scanned():
    for top in ("bin", "lib", "hooks"):
        for dirpath, _, files in os.walk(os.path.join(ROOT, top)):
            for f in files:
                path = os.path.join(dirpath, f)
                rel = os.path.relpath(path, ROOT)
                if ".test." in f or f.endswith((".md", ".jsonl", ".txt", ".pyc")) or rel == os.path.join("lib", "status.py"):
                    continue
                try:
                    with open(path, encoding="utf-8") as fh:
                        yield rel, fh.read().splitlines()
                except (UnicodeDecodeError, OSError):
                    continue


class Vocabulary(unittest.TestCase):
    def test_worst_orders_ok_warn_fail(self):
        self.assertEqual(status.worst([]), OK)
        self.assertEqual(status.worst([OK, WARN, OK]), WARN)
        self.assertEqual(status.worst([WARN, FAIL, OK]), FAIL)

    def test_only_fail_fails_the_run(self):
        self.assertEqual([status.exit_code(s) for s in ([], [OK], [OK, WARN], [WARN, FAIL])], [0, 0, 0, 1])

    def test_a_word_of_its_own_is_refused(self):
        for bad in ("bad", "ok", "over", "Fail", None):
            with self.assertRaises(ValueError, msg=bad):
                status.worst([OK, bad])
        with self.assertRaises(ValueError):
            status.line("bad", "x")

    def test_cells_line_up(self):
        self.assertEqual({len(status.cell(s)) for s in status.ALL}, {status.WIDTH})
        self.assertEqual(status.line(OK, "clean").split(None, 1), [OK, "clean"])


class NoAdHocStatus(unittest.TestCase):
    def test_the_scan_sees_each_shape(self):
        for src in ('return ("bad", "x")', 'rows = [("warn", v)]', 'print("ok" if ok else "FAIL")',
                    'return "over" if x else y', "printf 'ok: %s\\n'", 'f"ok quota {n}: left"'):
            self.assertRegex(src, AD_HOC)
        for src in ('return (status.FAIL, "x")', 'd.get("error", "")', 'print(status.line(OK, t))',
                    'print("ok, it is late")'):
            self.assertNotRegex(src, AD_HOC)

    def test_bin_lib_hooks_use_lib_status(self):
        hits = ["%s:%d: %s" % (rel, n, l.strip())
                for rel, lines in scanned() for n, l in enumerate(lines, 1)
                if AD_HOC.search(l) and OPT_OUT not in l]
        self.assertEqual(hits, [], "a check status of a tool's own; use lib/status.py's OK, WARN, FAIL "
                                   "(or end the line `%s` where the word is no check status)" % OPT_OUT)


if __name__ == "__main__":
    unittest.main()
