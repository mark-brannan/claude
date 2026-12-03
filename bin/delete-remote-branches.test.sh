#!/usr/bin/env bash
# Tests for delete-remote-branches. Run: bash bin/delete-remote-branches.test.sh
# gh is a stub on PATH: `repo view` names o/r, `pr list --head|--base B`
# answers 1 for a branch listed in $S/open-prs, else 0; $S/gh-fails makes
# every call fail. Each keep rule is failed alone by one branch; the rest go
# in one push, and the printed undo restores a branch.
set -uo pipefail

DRB="$(cd "$(dirname "$0")" && pwd)/delete-remote-branches"
pass=0; fail=0
S=$(mktemp -d); trap 'rm -rf "$S"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

mkdir -p "$S/bin"
cat > "$S/bin/gh" <<EOF
#!/usr/bin/env bash
[ -e "$S/gh-fails" ] && exit 1
case "\$1 \$2" in
  "repo view") echo o/r; exit 0 ;;
  "pr list") ;;
  *) exit 1 ;;
esac
b=''; while [ \$# -gt 0 ]; do case "\$1" in --head|--base) b=\$2; shift ;; esac; shift; done
grep -qxF -- "\$b" "$S/open-prs" 2>/dev/null && echo 1 || echo 0
EOF
chmod +x "$S/bin/gh"
export PATH="$S/bin:$PATH"

gitq() { git -C "$1" -c user.name=t -c user.email=t@example.invalid -c commit.gpgsign=false "${@:2}" >/dev/null 2>&1; }
ok()   { pass=$((pass+1)); }
bad()  { fail=$((fail+1)); echo "FAIL: $1"; [ -n "${2:-}" ] && printf '%s\n' "$2" | sed 's/^/    /'; }
has()  { grep -q -- "$1" <<<"$2" && ok || bad "expected /$1/ in: $3" "$2"; }
on_remote() { git --git-dir="$REMOTE" rev-parse -q --verify "refs/heads/$1" >/dev/null; }

REMOTE="$S/remote.git"; git init -q --bare -b main "$REMOTE"
R="$S/work"; git init -q -b main "$R"; gitq "$R" remote add origin "$REMOTE"
gitq "$R" commit -q --allow-empty -m base; gitq "$R" push -u origin main
gitq "$R" remote set-head origin main

mk() { gitq "$R" checkout -q -b "$1" main; }
put() { echo "$2" > "$R/$1"; gitq "$R" add "$1"; gitq "$R" commit -q -m "$1"; }

mk claude/contained;   put c c
mk claude/squashed;    put s1 1; put s2 2
mk claude/unmerged;    put u u
mk claude/open-pr;     put o o
mk not-claude;         put n n
gitq "$R" checkout -q main
gitq "$R" merge -q --ff-only claude/contained
echo 1 > "$R/s1"; echo 2 > "$R/s2"; gitq "$R" add s1 s2; gitq "$R" commit -q -m "squash"
gitq "$R" merge -q --no-edit claude/open-pr
for b in main claude/contained claude/squashed claude/unmerged claude/open-pr not-claude; do gitq "$R" push origin "$b"; done
echo claude/open-pr > "$S/open-prs"

ALL=(claude/contained claude/squashed claude/unmerged claude/open-pr not-claude claude/absent)

# --- dry run deletes nothing ---------------------------------------------------
out=$("$DRB" --dry-run -C "$R" "${ALL[@]}" 2>&1); rc=$?
[ "$rc" = 1 ] && ok || bad "dry run with keeps should exit 1, got $rc" "$out"
has 'would delete claude/contained (contained in origin/main)' "$out" dry
has 'would delete claude/squashed (squash-merged into origin/main)' "$out" dry
on_remote claude/contained && ok || bad "dry run deleted claude/contained"

# --- gh failing keeps everything --------------------------------------------------
touch "$S/gh-fails"
out=$("$DRB" -C "$R" claude/contained 2>&1); rc=$?
[ "$rc" = 1 ] && ok || bad "gh failure should exit 1, got $rc" "$out"
has 'keep claude/contained -- could not name' "$out" gh-fails
on_remote claude/contained && ok || bad "gh failure still deleted claude/contained"
rm "$S/gh-fails"

# --- the real run ------------------------------------------------------------------
out=$("$DRB" -C "$R" "${ALL[@]}" 2>&1); rc=$?
[ "$rc" = 1 ] && ok || bad "run with keeps should exit 1, got $rc" "$out"
has 'keep claude/unmerged -- 1 commit(s) not merged' "$out" run
has 'keep claude/open-pr -- 2 open PR' "$out" run   # the stub answers on both sides
has 'keep not-claude -- not a claude/ branch' "$out" run
has 'keep claude/absent -- not on origin' "$out" run
has 'deleted 2, kept 4' "$out" run
for b in claude/contained claude/squashed; do on_remote "$b" && bad "$b still on origin" || ok; done
for b in claude/unmerged claude/open-pr not-claude; do on_remote "$b" && ok || bad "$b was deleted"; done

# --- the printed undo restores, from any cwd ---------------------------------------
u=$(sed -n 's/^deleted claude\/contained .*undo: //p' <<<"$out")
(cd / && eval "$u") >/dev/null 2>&1
on_remote claude/contained && ok || bad "undo did not restore claude/contained" "$u"

# --- all deleted exits 0 -----------------------------------------------------------
out=$("$DRB" -C "$R" claude/contained 2>&1); rc=$?
[ "$rc" = 0 ] && ok || bad "a clean run should exit 0, got $rc" "$out"

# --- usage ---------------------------------------------------------------------------
"$DRB" claude/x >/dev/null 2>&1; [ $? = 2 ] && ok || bad "missing -C should exit 2"
"$DRB" -C "$R" >/dev/null 2>&1; [ $? = 2 ] && ok || bad "no branch should exit 2"

echo "delete-remote-branches: $pass passed, $fail failed"
[ "$fail" = 0 ]
