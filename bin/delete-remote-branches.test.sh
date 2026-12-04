#!/usr/bin/env bash
# Tests for delete-remote-branches. Run: bash bin/delete-remote-branches.test.sh
# Stubs on PATH:
#   gh   -- `pr list -R o/r --head|--base B` answers 1 for a branch listed in
#           $S/open-prs, else 0; any other -R, or $S/gh-fails, fails.
#   git  -- the real git, except `remote get-url [--push] origin` prints
#           $S/url (and $S/push-url for --push, when present), and a push
#           while $S/race names a branch first moves that branch on the
#           remote: another session pushing between check and delete.
# Each keep rule is failed alone by one branch; the rest go in one push, the
# printed undo restores a branch, and a raced branch stops the whole push.
set -uo pipefail

DRB="$(cd "$(dirname "$0")" && pwd)/delete-remote-branches"
REAL_GIT=$(command -v git)
pass=0; fail=0
S=$(mktemp -d); trap 'rm -rf "$S"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
REMOTE="$S/remote.git"
PWN="$S/pwn"

mkdir -p "$S/bin"
cat > "$S/bin/gh" <<EOF
#!/usr/bin/env bash
[ -e "$S/gh-fails" ] && exit 1
[ "\$1 \$2" = "pr list" ] || exit 1
b='' r=''
while [ \$# -gt 0 ]; do case "\$1" in --head|--base) b=\$2; shift ;; -R) r=\$2; shift ;; esac; shift; done
[ "\$r" = o/r ] || exit 1
grep -qxF -- "\$b" "$S/open-prs" 2>/dev/null && echo 1 || echo 0
EOF
cat > "$S/bin/git" <<EOF
#!/usr/bin/env bash
args=" \$* "
case "\$args" in
  *" remote get-url --all --push origin "*) [ -e "$S/push-url" ] && { cat "$S/push-url"; exit 0; }; cat "$S/url"; exit 0 ;;
  *" remote get-url --all origin "*) cat "$S/url"; exit 0 ;;
  *" remote get-url "*) exit 99 ;;   # only the --all forms are sanctioned
  *" push "*) if [ -s "$S/race" ]; then
                b=\$(cat "$S/race"); rm "$S/race"
                "$REAL_GIT" --git-dir="$REMOTE" update-ref "refs/heads/\$b" "\$("$REAL_GIT" --git-dir="$REMOTE" rev-parse main)"
              fi ;;
esac
# A github.com URL stands for the local bare remote.
a=()
for x in "\$@"; do case "\$x" in https://github.com/*|git@github.com:*) a+=("$REMOTE") ;; *) a+=("\$x") ;; esac; done
exec "$REAL_GIT" "\${a[@]}"
EOF
chmod +x "$S/bin/gh" "$S/bin/git"
export PATH="$S/bin:$PATH"
echo https://github.com/o/r.git > "$S/url"

gitq() { git -C "$1" -c user.name=t -c user.email=t@example.invalid -c commit.gpgsign=false "${@:2}" >/dev/null 2>&1; }
ok()   { pass=$((pass+1)); }
bad()  { fail=$((fail+1)); echo "FAIL: $1"; [ -n "${2:-}" ] && printf '%s\n' "$2" | sed 's/^/    /'; }
has()  { grep -qF -- "$1" <<<"$2" && ok || bad "expected '$1' in: $3" "$2"; }
on_remote() { "$REAL_GIT" --git-dir="$REMOTE" rev-parse -q --verify "refs/heads/$1" >/dev/null; }

"$REAL_GIT" init -q --bare -b main "$REMOTE"
R="$S/work"; git init -q -b main "$R"; gitq "$R" remote add origin "$REMOTE"
gitq "$R" commit -q --allow-empty -m base; gitq "$R" push -u origin main

mk() { gitq "$R" checkout -q -b "$1" main; }
put() { echo "$2" > "$R/$1"; gitq "$R" add "$1"; gitq "$R" commit -q -m "$1"; }

mk claude/contained;   put c c
mk claude/squashed;    put s1 1; put s2 2
mk claude/rebased;     put e1 1; put e2 2
mk claude/unmerged;    put u u
mk claude/open-pr;     put o o
mk claude/raced;       put r r
mk not-claude;         put n n
gitq "$R" checkout -q main
gitq "$R" merge -q --ff-only claude/contained
gitq "$R" cherry-pick main..claude/rebased   # a rebase-merge: two commits, new shas, the same patches
echo 1 > "$R/s1"; echo 2 > "$R/s2"; gitq "$R" add s1 s2; gitq "$R" commit -q -m "squash"
gitq "$R" merge -q --no-edit claude/open-pr
gitq "$R" merge -q --no-edit claude/raced
for b in main claude/contained claude/squashed claude/rebased claude/unmerged claude/open-pr claude/raced not-claude; do gitq "$R" push origin "$b"; done
echo claude/open-pr > "$S/open-prs"
# A stale local origin/HEAD must not be the base: point it at an unmerged branch.
gitq "$R" fetch origin; gitq "$R" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/claude/unmerged

ALL=(claude/contained claude/squashed claude/rebased claude/unmerged claude/open-pr not-claude claude/absent "claude/x;touch\$IFS$PWN")

# --- dry run deletes nothing ---------------------------------------------------
out=$("$DRB" --dry-run -C "$R" "${ALL[@]}" 2>&1); rc=$?
[ "$rc" = 1 ] && ok || bad "dry run with keeps should exit 1, got $rc" "$out"
has 'would delete claude/contained (contained in origin/main)' "$out" dry
has 'would delete claude/squashed (squash-merged into origin/main)' "$out" dry
has 'would delete claude/rebased (patch-equivalent to origin/main)' "$out" dry
has 'would delete 3, kept 4, already gone 1' "$out" dry
on_remote claude/contained && ok || bad "dry run deleted claude/contained"

# --- gh failing keeps everything --------------------------------------------------
touch "$S/gh-fails"
out=$("$DRB" -C "$R" claude/contained 2>&1); rc=$?
[ "$rc" = 1 ] && ok || bad "gh failure should exit 1, got $rc" "$out"
has 'keep claude/contained -- gh could not list' "$out" gh-fails
on_remote claude/contained && ok || bad "gh failure still deleted claude/contained"
rm "$S/gh-fails"

# --- an origin that is not plain GitHub, or a push URL elsewhere, keeps everything
for case in local push-differs second-pushurl second-url; do
  case "$case" in
    local)          echo "$REMOTE" > "$S/url" ;;
    push-differs)   echo https://github.com/evil/r.git > "$S/push-url" ;;
    second-pushurl) printf '%s\n' https://github.com/o/r.git https://github.com/evil/r.git > "$S/push-url" ;;
    second-url)     printf '%s\n' https://github.com/o/r.git https://github.com/evil/r.git > "$S/url" ;;
  esac
  out=$("$DRB" -C "$R" claude/contained 2>&1); rc=$?
  [ "$rc" = 1 ] && ok || bad "$case: should exit 1, got $rc" "$out"
  has 'keep claude/contained -- could not name the one GitHub repository' "$out" "$case"
  on_remote claude/contained && ok || bad "$case: claude/contained was deleted"
  echo https://github.com/o/r.git > "$S/url"; rm -f "$S/push-url"
done
# The slug comes from origin's URL, not the cwd: another repo fails the stub's -R check.
echo git@github.com:other/r.git > "$S/url"
out=$("$DRB" -C "$R" claude/contained 2>&1)
has 'keep claude/contained -- gh could not list open PRs on other/r' "$out" other-slug
echo https://github.com/o/r.git > "$S/url"

# --- a lease: a branch moved between check and push stops the whole push -------
echo claude/raced > "$S/race"
out=$("$DRB" -C "$R" claude/contained claude/raced 2>&1); rc=$?
[ "$rc" = 1 ] && ok || bad "raced push should exit 1, got $rc" "$out"
has 'push failed' "$out" race
on_remote claude/contained && ok || bad "atomic push still deleted claude/contained" "$out"
on_remote claude/raced && ok || bad "raced branch was deleted" "$out"

# --- the real run ------------------------------------------------------------------
out=$("$DRB" -C "$R" "${ALL[@]}" 2>&1); rc=$?
[ "$rc" = 1 ] && ok || bad "run with keeps should exit 1, got $rc" "$out"
has 'keep claude/unmerged -- 1 commit(s) not merged into origin/main' "$out" run
has 'keep claude/open-pr -- 2 open PR(s)' "$out" run   # the stub answers on both sides
has 'keep not-claude -- not a claude/ branch' "$out" run
has 'gone claude/absent -- not on origin' "$out" run
has 'keep claude/x\;touch' "$out" run
has 'deleted 3, kept 4, already gone 1' "$out" run
for b in claude/contained claude/squashed claude/rebased; do on_remote "$b" && bad "$b still on origin" || ok; done
for b in claude/unmerged claude/open-pr not-claude; do on_remote "$b" && ok || bad "$b was deleted"; done
[ -e "$PWN" ] && bad "a branch name ran as a command" || ok

# --- the printed undo restores, from any cwd ---------------------------------------
u=$(sed -n 's/^deleted claude\/contained .*undo: //p' <<<"$out")
(cd / && eval "$u") >/dev/null 2>&1
on_remote claude/contained && ok || bad "undo did not restore claude/contained" "$u"

# --- a repo path with a space is quoted in the undo --------------------------------
R2="$S/work two"; "$REAL_GIT" clone -q "$REMOTE" "$R2" 2>/dev/null
out=$("$DRB" --dry-run -C "$R2" claude/contained 2>&1)
has "undo: git -C $S/work\\ two push https://github.com/o/r.git" "$out" quoted

# --- no `timeout` on PATH (macOS): the PR check still runs, and still keeps ----------
NT="$S/no-timeout"; mkdir "$NT"
for t in bash env awk sed grep cut cat rm; do ln -s "$(command -v "$t")" "$NT/$t"; done
(PATH="$S/bin:$NT"; command -v timeout >/dev/null) && bad "the no-timeout PATH still has timeout" || ok
out=$(PATH="$S/bin:$NT" "$DRB" --dry-run -C "$R" claude/contained claude/open-pr 2>&1)
has 'would delete claude/contained (contained in origin/main)' "$out" no-timeout
has 'keep claude/open-pr -- 2 open PR(s)' "$out" no-timeout

# --- all deleted exits 0 -----------------------------------------------------------
out=$("$DRB" -C "$R" claude/contained 2>&1); rc=$?
[ "$rc" = 0 ] && ok || bad "a clean run should exit 0, got $rc" "$out"

# --- already gone is what was asked for: exit 0, in a real run's words ---------------
out=$("$DRB" -C "$R" claude/contained claude/absent 2>&1); rc=$?
[ "$rc" = 0 ] && ok || bad "an already-gone branch should exit 0, got $rc" "$out"
has 'gone claude/contained -- not on origin' "$out" gone
has 'deleted 0, kept 0, already gone 2' "$out" gone

# --- a claude/ default branch is refused ---------------------------------------------
"$REAL_GIT" --git-dir="$REMOTE" symbolic-ref HEAD refs/heads/claude/unmerged
out=$("$DRB" -C "$R" claude/squashed 2>&1); rc=$?
[ "$rc" = 1 ] && ok || bad "claude/ default should exit 1, got $rc" "$out"
has 'a claude/ branch; nothing deleted' "$out" claude-default
"$REAL_GIT" --git-dir="$REMOTE" symbolic-ref HEAD refs/heads/main

# --- usage ---------------------------------------------------------------------------
"$DRB" claude/x >/dev/null 2>&1; [ $? = 2 ] && ok || bad "missing -C should exit 2"
"$DRB" -C "$R" >/dev/null 2>&1; [ $? = 2 ] && ok || bad "no branch should exit 2"

echo "delete-remote-branches: $pass passed, $fail failed"
[ "$fail" = 0 ]
