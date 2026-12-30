import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import try_it  # noqa: E402

CFG = "checkout: ~/portolani   # clone\ninstall: npm ci\nserve: 'npm run dev -- --port {port}'\n"
LINE = ("git -C ~/portolani fetch origin +pull/42/head:refs/pr/42 && "
        "{ [ -d ~/portolani/.claude/worktrees/pr-42 ] || git -C ~/portolani worktree add --detach "
        "~/portolani/.claude/worktrees/pr-42 refs/pr/42; } && "
        "git -C ~/portolani/.claude/worktrees/pr-42 checkout -q --detach refs/pr/42 && "
        "cd ~/portolani/.claude/worktrees/pr-42 && npm ci && npm run dev -- --port 10042")


def block(head="abcdef1234"):
    c = try_it.parse_config(CFG)
    return try_it.try_it_block(42, head, c["checkout"], c["install"], c["serve"])


class TryIt(unittest.TestCase):
    def test_line_is_the_checks_exact_line(self):
        c = try_it.parse_config(CFG)
        self.assertEqual(try_it.try_it_line(42, c["checkout"], c["install"], c["serve"]), LINE)

    def test_block_carries_the_line_under_try_it(self):
        b = block()
        self.assertTrue(b.startswith("## Try it\n"))
        self.assertIn("\n" + LINE + "\n", b)
        self.assertIn("http://localhost:10042", b)

    def test_added_before_the_attribution(self):
        body = "Summary.\n\nHead: abc\n\n\U0001f916 Generated with Claude Code\n"
        out = try_it.set_section(body, block())
        self.assertLess(out.index("Head: abc"), out.index("## Try it"))
        self.assertLess(out.index(LINE), out.index("\U0001f916"))
        self.assertEqual(try_it.set_section(out, block()), out)

    def test_replaces_a_stale_section_and_keeps_what_follows(self):
        body = ("Summary.\n\n## Try it\n\n```bash\nold line\n## not a heading in a fence\n```\n\n"
                "## Pencil: none\n")
        out = try_it.set_section(body, block())
        self.assertNotIn("old line", out)
        self.assertEqual(out.count("## Try it"), 1)
        self.assertIn(LINE, out)
        self.assertTrue(out.rstrip().endswith("## Pencil: none"))

    def test_the_block_stays_inside_the_fold(self):
        fold = "<details>\n<summary>For agents</summary>\n\n## Pencil: none\n\n{}Head: abc\n\n</details>\n"
        sign = "\n\U0001f916 Generated with Claude Code\n"
        for body in ("Nothing needed.\n\n" + fold.format("") + sign,
                     "Nothing needed.\n\n" + fold.format("") ,
                     "Nothing.\n\n<details>\n<summary>a</summary>\n\nx\n\n</details>\n\n" + fold.format("") + sign,
                     "Nothing.\n\n" + fold.format("```html\n</details>\n```\n\n") + sign,
                     "Nothing.\n\n" + fold.format("") .replace("Head: abc", "## Try it\n\nold line") + sign,
                     "Nothing.\n\n" + fold.format("## Try it\n\nold line\n\n") + sign):
            out = try_it.set_section(body, block())
            self.assertEqual(out.count("Head: abc"), body.count("Head: abc"), out)
            self.assertNotIn("old line", out)
            self.assertEqual(out.count("</details>"), body.count("</details>"), out)
            self.assertLess(out.index("For agents"), out.index(LINE))
            self.assertLess(out.index(LINE), out.rindex("</details>"), out)
            self.assertEqual(out.count("Generated with"), body.count("Generated with"))
            self.assertEqual(try_it.set_section(out, block()), out)

    def test_idempotent(self):
        once = try_it.set_section("Summary.\n", block())
        self.assertEqual(try_it.set_section(once, block()), once)


if __name__ == "__main__":
    unittest.main()
