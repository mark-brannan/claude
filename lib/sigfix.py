"""What to do about a commit GitHub will not verify, said by GitHub's reason.

A signed-commits ruleset refuses every commit GitHub does not call verified,
and GitHub names why (the `reason` of a commit's verification, lower-cased).
Only `unsigned` means the commit lacks a signature; branch_brief (lib/state.py)
counts signature headers, so for every other reason it calls the branch
signed and recommends nothing. A session told "run branch_brief" for a commit
signed with a key GitHub does not know got "nothing to re-sign" and stalled
(claude 47e9c40 and dotfiles#601, 2026-12; symphony#195's commit by "t", a
repo-local identity a test left behind). Each reason here gets its own remedy.

Used by bin/pr-blockers (the fix on its line) and bin/sign-commits (why it
stops when GitHub disagrees with the brief).
"""
import shlex

KEYS = "https://github.com/settings/ssh/new"
RESIGN = ("re-sign it where that key is (`git rebase -S --force-rebase <merge-base>`, "
          "then `git push --force-with-lease`); branch_brief counts it as signed, so it will not say this")
# A key added after the commit may be enough: re-check before rewriting history.
RECHECK = ("then re-run this: GitHub may now verify the commit against the keys it holds; "
           "only if it still does not, " + RESIGN)


def fix(reason, head):
    """The remedy for one unverified commit on branch `head`, by GitHub's reason."""
    r = (reason or "unsigned").lower()
    if r == "unsigned":
        return (f"run `python3 ~/.claude/lib/state.py branch_brief <repo-root> {shlex.quote(head)}` "
                "and do what its recommend line says")
    if r == "unknown_key":
        return ("it is signed, with a key GitHub does not hold for its author; add the public half of "
                f"`git config user.signingkey` on the machine that made it as a Signing Key at {KEYS}, {RECHECK}")
    if r == "not_signing_key":
        return (f"it is signed, with a key GitHub holds only for authentication; add the same public key "
                f"again, as a Signing Key, at {KEYS}, {RECHECK}")
    if r == "expired_key":
        return f"it is signed, with an expired key; renew or replace the key on GitHub, then {RESIGN}"
    if r in ("no_user", "bad_email"):
        return ("it is signed, but its author email is no GitHub account's; `git config --show-origin user.email` "
                "in that repo shows where the wrong identity comes from (often a repo-local one a test or tool "
                "left behind): unset or correct it, then rewrite the commit with `git commit --amend -S --no-edit "
                "--reset-author` (or a `git rebase -S --exec` of that for several) and `git push --force-with-lease`")
    if r == "unverified_email":
        return ("it is signed, but its author email is not verified on the GitHub account; verify it at "
                "https://github.com/settings/emails, then re-run this")
    if r in ("gpgverify_unavailable", "gpgverify_error", "ocsp_pending"):
        return "GitHub could not check the signature just now; re-run this later, and re-sign only if it stays"
    return f"GitHub cannot read the signature ({r}); {RESIGN}"
