"""The join between a hook's acceptance table and the tests that prove it.

hooks/<hook>-requirements.md ends in a table whose rows are numbered
`<job>.<n>`. Every live row's id is in the name of a test, one of:

  features/<hook>.feature   a scenario title starting `row <id>`
  a suite in SUITES         an assertion's label starting `<id>: `, or
                            `<id>, <id>: ` where one assertion proves both

A label counts only where the suite runs it: in a test_ method, or in a
section its SECTIONS names. A row nothing builds yet is in NOT_BUILT, with
what is missing, until a test names it. Both ways must hold: a name is of a
row that exists and is not struck through.
"""
import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FEATURES = sorted((ROOT / "features").glob("*.feature"))
ID = re.compile(r"\d+\.\d+")
STRUCK = re.compile(r"^\| ~~")
TITLE = re.compile(r"^\s*Scenario(?: Outline)?: row (\d+\.\d+)\b")
LABEL = re.compile(r"(\d+\.\d+(?:, \d+\.\d+)*): ")

# The suites whose labels name a hook's rows; a hook not here has its scenarios alone.
SUITES = {"stop-continuity": ("hooks/stop-continuity.test.py", "hooks/session-start-continuity.test.py",
                              "bin/pickup-list.test.py")}

NOT_BUILT = {"stop-continuity": {
    "10.3": "each Stop writes its own time into the floor block, so the digest's bytes change",
    "14.9": "the hook still writes the claim stamp, the floor block and the `## Resume` carry",
}}


def cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def table(hook):
    """The acceptance table's live row ids, in order, read by its header row
    so a column added or removed is loud, not a silently shorter table."""
    header, rows = None, []
    for line in (ROOT / "hooks" / f"{hook}-requirements.md").read_text().splitlines():
        if not line.startswith("|") or STRUCK.match(line):
            continue
        row = cells(line)
        if header is None:
            if row[0] == "#":
                header = row
            continue
        if all(re.fullmatch(r"-*", c) for c in row):
            continue
        assert len(row) == len(header), f"{len(row)} cells under a {len(header)}-column header: {line}"
        if ID.fullmatch(row[0]):
            rows.append(row[0])
    assert rows, f"no acceptance table for {hook}"
    assert len(set(rows)) == len(rows), f"a row id is used twice in {hook}'s table"
    return rows


def titles(feature):
    return [m.group(1) for m in map(TITLE.match, feature.read_text().splitlines()) if m]


def run_methods(cls):
    """The methods of a TestCase that a run reaches by name: test_ ones, and
    the sections its SECTIONS lists."""
    sections = {e.value for s in cls.body if isinstance(s, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "SECTIONS" for t in s.targets) for e in s.value.elts}
    return [f for f in cls.body if isinstance(f, ast.FunctionDef) and (f.name.startswith("test_") or f.name in sections)]


def labels(source):
    """The row ids that the labels of a suite's assertions start with."""
    ids = set()
    for cls in (n for n in ast.parse(source).body if isinstance(n, ast.ClassDef)):
        for call in (c for f in run_methods(cls) for c in ast.walk(f) if isinstance(c, ast.Call)):
            fn = call.func
            if not (isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id == "self"
                    and (fn.attr.startswith("assert") or fn.attr in ("has", "hasnt"))):
                continue
            for arg in call.args + [k.value for k in call.keywords]:
                head = arg.values[0] if isinstance(arg, ast.JoinedStr) and arg.values else arg
                if isinstance(head, ast.Constant) and isinstance(head.value, str) and (m := LABEL.match(head.value)):
                    ids.update(m.group(1).split(", "))
    return ids


def named(feature):
    ids = set(titles(feature))
    for suite in SUITES.get(feature.stem, ()):
        ids |= labels((ROOT / suite).read_text())
    return ids


@pytest.mark.parametrize("feature", FEATURES, ids=lambda p: p.stem)
def test_every_name_is_a_row(feature):
    rows, ids = table(feature.stem), titles(feature)
    assert sorted(set(ids)) == sorted(ids), "a row has two scenarios"
    assert sorted(named(feature) - set(rows)) == [], "tests naming no live row"


@pytest.mark.parametrize("feature", FEATURES, ids=lambda p: p.stem)
def test_every_row_is_named_by_a_test(feature):
    rows, ids, not_built = table(feature.stem), named(feature), NOT_BUILT.get(feature.stem, {})
    assert [i for i in rows if i not in ids and i not in not_built] == [], "rows no test names"
    assert [i for i in not_built if i in ids] == [], "rows listed as not built that a test names"
    assert [i for i in not_built if i not in rows] == [], "rows listed as not built that are not live rows"


def test_a_label_counts_only_where_it_runs():
    suite = ('class T:\n'
             '    SECTIONS = ("listed",)\n'
             '    def listed(self):\n        self.has("1.1: a", "x", p)\n        self.assertTrue(x, f"1.2, 1.3: {y}")\n'
             '    def unlisted(self):\n        self.assertTrue(x, "1.4: not run")\n'
             '    def test_it(self):\n        self.assertTrue(x, msg="1.5: b")\n        # 1.6: a comment\n'
             '        note("1.7: no assertion")\n        self.assertTrue(x, "see 1.8: not at the start")\n')
    assert labels(suite) == {"1.1", "1.2", "1.3", "1.5"}
