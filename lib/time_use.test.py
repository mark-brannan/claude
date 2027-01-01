#!/usr/bin/env python3
# Tests for lib/time_use.py. Run: python3 lib/time_use.test.py
#
# What matters: the labels the loader holds are the ones docs/time-use-spec.md
# defines, and every source lands on a label the spec has. The loading itself is
# tested through bin/metrics-db.test.py.
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import time_use  # noqa: E402


def spec_table(heading):
    """{first cell's `name`, or the cell: [the second cell's comma list]} of the table under heading."""
    with open(os.path.join(HERE, "..", "docs", "time-use-spec.md"), encoding="utf-8") as f:
        section = f.read().split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]
    rows = [[c.strip() for c in line.strip("|").split("|")] for line in section.splitlines() if line.startswith("| ")]
    return {(re.search(r"`(\w+)`", r[0]) or re.match(r"(.*)", r[0])).group(1): [x.strip() for x in r[1].split(",")]
            for r in rows[2:]}


class Spec(unittest.TestCase):
    def test_the_loader_holds_the_specs_labels(self):
        self.assertEqual({a: list(v) for a, v in time_use.LABELS.items()}, spec_table("Labels"))

    def test_the_loader_holds_the_specs_details_and_classes(self):
        details = spec_table("Details")
        self.assertEqual({a: list(v) for a, v in time_use.DETAILS.items()}, {a: details[a] for a in time_use.DETAILS})
        self.assertEqual(list(time_use.CLASSES), list(spec_table("Place classes")))

    def test_every_source_lands_on_an_axis_and_label_the_spec_has(self):
        for name, s in time_use.SOURCES.items():
            self.assertIn(s.axis, time_use.LABELS, name)
            if s.label:
                self.assertIn(s.label, time_use.LABELS[s.axis], name)


if __name__ == "__main__":
    unittest.main()
