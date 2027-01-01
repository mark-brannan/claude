#!/usr/bin/env python3
# Tests for asks. Run: python3 bin/asks.test.py
#
# What matters: an open issue with a `## Seen when` block and no merged PR is
# open; with a merged cross-reference it is unseen, days counted from the latest
# merge; a last comment `Seen ...` hides it, `Unmet ...` makes it unseen again;
# a Seen older than the latest merge, or a card's latest done, hides nothing;
# an issue without the block is not an ask; --unseen prints only the tab form;
# `seen` comments and closes, `unmet` comments and reopens a closed issue; a
# card with the block is read from the work-item dir and observed via
# `work-item log`, never with an evidence word that log would read as a fact;
# an unreadable gh exits 2 with one stderr line.
# `gh` and `work-item` are stubs; no network.
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent / "asks"

GH = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
d = os.environ["ASKS_STUB"]
open(d + "/gh.log", "a").write(json.dumps(a) + "\n")
if os.path.exists(d + "/fail"):
    sys.stderr.write("gh: not logged in\n")
    sys.exit(1)
if a[:2] == ["api", "graphql"]:
    print(open(d + "/search.json").read())
elif a[:2] == ["issue", "view"]:
    print(json.dumps({"state": open(d + "/state").read().strip()}))
'''

WI = r'''#!/usr/bin/env python3
import os, sys
d = os.environ["ASKS_STUB"]
if sys.argv[1] == "dir":
    print(d + "/items")
else:
    open(d + "/wi.log", "a").write(" ".join(sys.argv[1:]) + "\n")
'''


def issue(n, title, body="## Seen when\n\nGiven a\nWhen b\nThen c", comments=(), merges=(), repo="mark-brannan/workshop"):
    return {"number": n, "title": title, "body": body, "state": "OPEN",
            "repository": {"nameWithOwner": repo},
            "comments": {"nodes": [{"body": c, "createdAt": at,
                                        "authorAssociation": "NONE" if c.startswith("!") else "OWNER"}
                                       for c, at in (x if isinstance(x, tuple) else (x, "2026-12-01T00:00:00Z")
                                                     for x in comments)]},
            "timelineItems": {"nodes": [{"source": {"merged": True, "mergedAt": m, "repository": {"owner": {"login": "mark-brannan"}}}} if m else {"source": {}}
                                        for m in merges]}}


class AsksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "items").mkdir()
        for name, src in (("gh", GH), ("work-item", WI)):
            p = self.d / name
            p.write_text(src)
            p.chmod(0o755)
        self.env = dict(os.environ, ASKS_STUB=str(self.d), ASKS_WORK_ITEM=str(self.d / "work-item"),
                        PATH=f"{self.d}:{os.environ['PATH']}")
        self.search([])

    def tearDown(self):
        self.tmp.cleanup()

    def search(self, issues):
        (self.d / "search.json").write_text(json.dumps(
            {"data": {"search": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": issues}}}))

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True, env=self.env)

    def gh_calls(self):
        f = self.d / "gh.log"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def test_open_unseen_and_seen(self):
        self.search([
            issue(1, "No merge yet"),
            issue(41, "The finished part is in camera view", merges=["2000-01-01T00:00:00Z", "2000-01-03T00:00:00Z"]),
            issue(7, "Was seen", merges=["2000-01-01T00:00:00Z"], comments=["Seen 2026-12-01: yes"]),
            issue(8, "Seen then unmet", merges=["2000-01-01T00:00:00Z"],
                  comments=["Seen 2026-12-01: yes", "chat", "Unmet 2026-12-02: no"]),
            issue(9, "Not an ask", body="plain"),
        ])
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[-1], "2 unseen")
        text = r.stdout
        self.assertIn("workshop#41", text)
        self.assertIn("unseen", text)
        self.assertIn("workshop#1 ", text)
        self.assertNotIn("Was seen", text)
        self.assertNotIn("Not an ask", text)
        self.assertIn("Seen then unmet", text)

    def test_stranger_comment_and_foreign_merge_ignored(self):
        foreign = issue(5, "Foreign merge")
        foreign["timelineItems"]["nodes"] = [{"source": {"merged": True, "mergedAt": "2000-01-01T00:00:00Z",
                                                         "repository": {"owner": {"login": "stranger"}}}}]
        self.search([issue(6, "Stranger Seen", merges=["2000-01-01T00:00:00Z"], comments=["!Seen 2026-12-01: fake"]),
                     foreign])
        r = self.run_tool("--unseen")
        self.assertEqual(r.stdout.splitlines()[0].split("\t")[0], "mark-brannan/workshop#6")
        self.assertEqual(len(r.stdout.splitlines()), 1)
        self.assertNotIn("Foreign", r.stdout)

    def test_machine_form(self):
        self.search([issue(1, "Open one"),
                     issue(41, "The finished part is in camera view", merges=["2000-01-01T00:00:00Z", None])])
        r = self.run_tool("--repo", "mark-brannan/workshop", "--unseen")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = [l.split("\t") for l in r.stdout.splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "mark-brannan/workshop#41")
        self.assertTrue(rows[0][1].isdigit() and int(rows[0][1]) > 1000)
        self.assertEqual(rows[0][2], "The finished part is in camera view")
        self.assertIn("repo:mark-brannan/workshop", json.dumps(self.gh_calls()))

    def test_machine_form_empty(self):
        r = self.run_tool("--unseen")
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_seen_comments_and_closes(self):
        r = self.run_tool("seen", "workshop#41", "--evidence", "frame at job end")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.gh_calls()
        self.assertEqual(calls[0][:2], ["issue", "comment"])
        self.assertIn("mark-brannan/workshop", calls[0])
        body = calls[0][calls[0].index("-b") + 1]
        self.assertRegex(body, r"^Seen \d{4}-\d{2}-\d{2}: frame at job end$")
        self.assertEqual(calls[1][:2], ["issue", "close"])
        self.assertIn("completed", calls[1])

    def test_unmet_reopens_closed_only(self):
        (self.d / "state").write_text("CLOSED")
        self.assertEqual(self.run_tool("unmet", "o/r#3", "--evidence", "bed at Z 172").returncode, 0)
        self.assertEqual([c[:2] for c in self.gh_calls()], [["issue", "comment"], ["issue", "view"], ["issue", "reopen"]])
        (self.d / "gh.log").unlink()
        (self.d / "state").write_text("OPEN")
        self.run_tool("unmet", "o/r#3", "--evidence", "x")
        self.assertNotIn(["issue", "reopen"], [c[:2] for c in self.gh_calls()])

    def test_card(self):
        card = ("# A card\n\n## Brief\nDo it\n\n## Seen when\nGiven a\nWhen b\nThen c\n\n## Log\n"
                "2026-12-01T00:00:00Z abcd1234 status=open owner=agent\n"
                "2026-12-02T00:00:00Z abcd1234 status=done evidence=https://x\n")
        (self.d / "items" / "cardid1").write_text(card)
        (self.d / "items" / "plain").write_text("# Plain\n\n## Brief\nnope\n\n## Log\n")
        r = self.run_tool("--unseen")
        row = r.stdout.splitlines()
        self.assertEqual(len(row), 1)
        self.assertTrue(row[0].startswith("cardid1\t"))
        self.assertTrue(row[0].endswith("\tA card"))
        # a Seen line hides it
        (self.d / "items" / "cardid1").write_text(card + "2026-12-03T00:00:00Z abcd1234 Seen 2026-12-03: yes\n")
        self.assertEqual(self.run_tool("--unseen").stdout, "")
        # observing a card goes through work-item log
        self.assertEqual(self.run_tool("seen", "cardid1", "--evidence", "yes").returncode, 0)
        self.assertRegex((self.d / "wi.log").read_text(), r"^log cardid1 Seen \d{4}-\d{2}-\d{2}: yes\n")

    def test_card_id_is_bare(self):
        (self.d / "items" / "cardid2.md").write_text(
            "# A card\n\n## Seen when\nGiven a\nWhen b\nThen c\n\n## Log\n"
            "2026-12-02T00:00:00Z abcd1234 status=done evidence=https://x\n")
        printed = self.run_tool("--unseen").stdout.split("\t")[0]
        self.assertEqual(printed, "cardid2")
        for given in (printed, "cardid2.md"):
            self.assertEqual(self.run_tool("seen", given, "--evidence", "yes").returncode, 0)
        logged = [line.split()[1] for line in (self.d / "wi.log").read_text().splitlines()]
        self.assertEqual(logged, ["cardid2", "cardid2"])

    def test_issue_seen_before_a_later_merge_does_not_count(self):
        merges = ["2026-11-02T00:00:00Z", "2026-11-20T00:00:00Z"]
        old = ("Seen 2026-11-03: yes", "2026-11-03T00:00:00Z")
        self.search([issue(9, "Merged again", merges=merges, comments=[old])])
        self.assertEqual(self.run_tool().stdout.splitlines()[-1], "1 unseen")
        self.search([issue(9, "Merged again", merges=merges,
                           comments=[old, ("Seen 2026-11-21: again", "2026-11-21T00:00:00Z")])])
        self.assertEqual(self.run_tool().stdout, "0 unseen\n")

    def test_card_seen_before_a_later_done_does_not_count(self):
        card = ("# Redone\n\n## Brief\nx\n\n## Seen when\nGiven a\nWhen b\nThen c\n\n## Log\n"
                "2026-11-01T00:00:00Z aaaa1111 status=open owner=agent\n"
                "2026-11-02T00:00:00Z aaaa1111 status=done evidence=https://x\n"
                "2026-11-03T00:00:00Z aaaa1111 Seen 2026-11-03: yes\n")
        (self.d / "items" / "card1").write_text(card)
        self.assertEqual(self.run_tool().stdout, "0 unseen\n")
        card += ("2026-11-10T00:00:00Z bbbb2222 status=claimed\n"
                 "2026-11-12T00:00:00Z bbbb2222 status=done evidence=https://y\n")
        (self.d / "items" / "card1").write_text(card)
        self.assertEqual(self.run_tool().stdout.splitlines()[-1], "1 unseen")
        (self.d / "items" / "card1").write_text(card + "2026-11-13T00:00:00Z bbbb2222 Seen 2026-11-13: again\n")
        self.assertEqual(self.run_tool().stdout, "0 unseen\n")

    def test_card_evidence_is_never_a_fact(self):
        for word in ("status=claimed", "owner=human-ruling", "evidence=x"):
            r = self.run_tool("unmet", "card1", "--evidence", f"printer log {word}")
            self.assertEqual(r.returncode, 2, word)
            self.assertEqual(len(r.stderr.strip().splitlines()), 1)
            self.assertIn(word, r.stderr)
        self.assertFalse((self.d / "wi.log").exists())  # work-item never ran, so nothing moved
        # a link's query is no fact, and an issue comment is text
        self.assertEqual(self.run_tool("unmet", "card1", "--evidence", "see https://x/?a=b").returncode, 0)
        self.assertRegex((self.d / "wi.log").read_text(), r"^log card1 Unmet \S+ see https://x/\?a=b\n$")
        self.assertEqual(self.run_tool("seen", "workshop#41", "--evidence", "log status=done").returncode, 0)
        self.assertTrue(self.gh_calls()[0][-1].endswith(": log status=done"))

    def test_unreadable_exits_2(self):
        (self.d / "fail").write_text("")
        r = self.run_tool()
        self.assertEqual(r.returncode, 2)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)
        self.assertEqual(r.stdout, "")

    def test_gh_missing_exits_2(self):
        env = dict(self.env, PATH="/nonexistent")
        r = subprocess.run([sys.executable, str(TOOL), "--unseen"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
