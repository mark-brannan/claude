#!/usr/bin/env python3
# Tests for sigfix. Run: python3 lib/sigfix.test.py
#
# What matters: only an unsigned commit is sent to branch_brief, which counts
# signature headers; every reason for a signed commit GitHub will not verify
# says what to change instead, and an unknown reason still says to re-sign.
import os
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sigfix  # noqa: E402


class FixTest(unittest.TestCase):
    def test_unsigned_goes_to_branch_brief_with_the_branch_quoted(self):
        for reason in ("unsigned", "UNSIGNED", None, ""):
            self.assertIn("state.py branch_brief <repo-root> 'a b'", sigfix.fix(reason, "a b"))

    def test_each_signed_reason_names_its_own_remedy(self):
        for reason, want in (("unknown_key", "as a Signing Key"),
                             ("not_signing_key", "only for authentication"),
                             ("expired_key", "expired key"),
                             ("no_user", "--reset-author"),
                             ("bad_email", "--show-origin user.email"),
                             ("unverified_email", "settings/emails"),
                             ("gpgverify_error", "re-run this later"),
                             ("ocsp_pending", "re-run this later"),
                             ("malformed_signature", "cannot read the signature (malformed_signature)")):
            text = sigfix.fix(reason.upper(), "feature")
            self.assertIn(want, text, reason)
            self.assertNotIn("branch_brief <repo-root>", text, reason)

    def test_a_newly_added_key_is_rechecked_before_any_rewrite(self):
        for reason in ("unknown_key", "not_signing_key"):
            text = sigfix.fix(reason, "feature")
            self.assertLess(text.index("re-run this"), text.index("git rebase -S"), reason)


if __name__ == "__main__":
    unittest.main()
