#!/usr/bin/env bash
# Tests for gh-resolve-thread. Run: bash bin/gh-resolve-thread.test.sh
#
# What matters: one thread id, shaped like one; only the hard-coded mutations
# reach gh, with id and body as variables, never inside the query; a reply is
# refused unsigned; a bare resolve is refused unless the thread's last comment
# is a signed agent reply; a reply goes only to the PR this checkout is; and a
# result GitHub does not confirm is a failure. gh is faked: the read answers
# from gh.last (repo, head, number, first comment id, caller, last author,
# head commit, state, base, whether the head is in a fork, last body, as
# --jq would print them), every other call from gh.out; each call's argv is recorded.
set -uo pipefail

SCRIPT="$(cd "$(dirname "$0")" && pwd)/gh-resolve-thread"
pass=0; fail=0
T=$(mktemp -d); export T
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
export PATH="$T/bin:$PATH"
cat > "$T/bin/gh" <<'G'
#!/bin/sh
printf '%s\n' "$@" >> "$T/gh.argv"
rc=$(cat "$T/gh.rc" 2>/dev/null || echo 0)
case "$*" in *'comments(last:1)'*) [ -f "$T/gh.readrc" ] && rc=$(cat "$T/gh.readrc") ;; *mutation*) [ -f "$T/gh.mutrc" ] && rc=$(cat "$T/gh.mutrc") ;; esac
if [ "$rc" -ne 0 ]; then
  if [ -f "$T/gh.err" ]; then cat "$T/gh.err" >&2; else echo "gh: boom" >&2; fi
  [ -f "$T/gh.mutrc" ] && cat "$T/gh.out" 2>/dev/null
  exit "$rc"
fi
case "$*" in
  *'comments(last:1)'*) cat "$T/gh.last" 2>/dev/null ;;
  *) cat "$T/gh.out" 2>/dev/null ;;
esac
G
chmod +x "$T/bin/gh"
# The checkout the script runs in: o/r, on the PR's head branch.
git init -q -b feat "$T/repo" && git -C "$T/repo" remote add origin git@github.com:o/r.git
cd "$T/repo" || exit 1
thread() { printf 'o/r\n%s\n7\n99\nBot:agent\n%s\n%s\n%s\nmain\n%s\n%s\n' "${2:-feat}" "${3:-Bot:agent}" "${HEADOID:-}" "${PRSTATE:-OPEN}" "${CROSS:-false}" "$1" > "$T/gh.last"; }
commit() { git -C "$T/repo" -c user.name=t -c user.email=t@t commit -q --allow-empty -m "$1"; git -C "$T/repo" rev-parse HEAD; }

run() { rc=0; : > "$T/gh.argv"; out=$(sh "$SCRIPT" "$@" 2>&1) || rc=$?; }
ok()   { pass=$((pass+1)); }
bad()  { fail=$((fail+1)); echo "FAIL: $1"; echo "  rc=$rc out=$out"; }
expect_rc() { [ "$rc" -eq "$1" ] && ok || bad "$2 (want rc $1)"; }
expect_out() { case $out in *"$1"*) ok ;; *) bad "$2 (want output containing '$1')" ;; esac; }
no_mutation() { grep -q 'mutation' "$T/gh.argv" && bad "$1 must not send a mutation" || ok; }
id_not_in_query() { grep '^query=' "$T/gh.argv" | grep -q 'PRRT_kwDOabc123' && bad "id must not be interpolated into the query" || ok; }

SIGNED=$'🤖 Fixed in 96d9b1c.\n\n🤖 claude-opus-5-5 · high · a0e46df2'
RESOLVED='{"data":{"resolveReviewThread":{"thread":{"isResolved":true}}}}'
REPLIED='{"data":{"addPullRequestReviewThreadReply":{"comment":{"url":"https://github.com/o/r/pull/1#r9"}}'

# --- usage ------------------------------------------------------------------
run;                    expect_rc 1 "no args refused"; expect_out usage "no args prints usage"
[ -s "$T/gh.argv" ] && bad "no args must not call gh" || ok
run a b;                expect_rc 1 "two args refused"
run PRRT_x --resolve "$SIGNED"; expect_rc 1 "unknown flag refused"
run 12345;              expect_rc 1 "non-PRRT id refused"; expect_out "not a review-thread id" "non-PRRT id names the shape"
[ -s "$T/gh.argv" ] && bad "bad id must not call gh" || ok

# --- bare resolve: only after an agent's reply --------------------------------
printf '%s\n' "$RESOLVED" > "$T/gh.out"
thread $'🤖 Fixed in 96d9b1c.\n🤖 claude-opus-5-5 · - · a0e46df2'
run PRRT_kwDOabc123
expect_rc 0 "resolved thread exits 0"; expect_out "resolved PRRT_kwDOabc123" "reports the id"
grep -q 'resolveReviewThread(input:{threadId:$id})' "$T/gh.argv" && ok || bad "mutation is resolveReviewThread with a variable"
grep -qx 'id=PRRT_kwDOabc123' "$T/gh.argv" && ok || bad "id passed as -f id=<threadId>"
id_not_in_query
grep -qE 'deleteRef|closePullRequest|addPullRequestReviewThreadReply' "$T/gh.argv" && bad "bare resolve sends only the resolve" || ok

thread 'Please also handle the empty case.'
run PRRT_kwDOabc123;    expect_rc 1 "last comment not an agent's: refused"; expect_out "no signed reply of yours" "says why"
no_mutation "an unanswered thread"
thread $'🤖 Fixed.\n🤖 claude-fable-5-1 · - · 6181b536' feat Bot:claude
run PRRT_kwDOabc123;    expect_rc 1 "a review bot's signed finding: refused"; expect_out "no signed reply of yours" "says whose reply it wants"
no_mutation "a review bot's finding"
thread $'🤖 Fixed.\n🤖 claude-opus-5-5 · - · a0e46df2' feat User:agent
run PRRT_kwDOabc123;    expect_rc 1 "a user holding the bot's bare name: refused"
no_mutation "a same-named user"
thread $'🤖 Fixed.'
run PRRT_kwDOabc123;    expect_rc 1 "prefix-only last comment: refused"; expect_out "<8 hex>" "names the missing signature"
no_mutation "a prefix-only reply"
thread ''
run PRRT_kwDOabc123;    expect_rc 1 "no comments at all: refused"
no_mutation "an empty thread"
: > "$T/gh.last"
run PRRT_kwDOabc123;    expect_rc 1 "unknown thread: refused"; expect_out "no review thread" "says it is not found"
no_mutation "an unknown thread"
thread $'🤖 Fixed in 96d9b1c.\n🤖 claude-opus-5-5 · - · a0e46df2' other
printf '%s\n' "$RESOLVED" > "$T/gh.out"
run PRRT_kwDOabc123;    expect_rc 0 "bare resolve is not limited to this checkout's PR"

# --- a thread closes on a record (lib/thread_answer.py) -------------------------
thread $'🤖 Fixed.\n🤖 claude-opus-5-5 · - · a0e46df2'
run PRRT_kwDOabc123;    expect_rc 1 "bare resolve after a reply naming no record: refused"; expect_out "names no record" "says why"
no_mutation "a reply naming no record"
for body in $'🤖 Dropped: pedantic, no harm named.\n🤖 claude-opus-5-5 · - · a0e46df2' $'🤖 Per o/r#42.\n🤖 claude-opus-5-5 · - · a0e46df2'; do
  thread "$body"; printf '%s\n' "$RESOLVED" > "$T/gh.out"
  run PRRT_kwDOabc123; expect_rc 0 "bare resolve after: ${body%%$'\n'*}"
done
thread 'Please also handle the empty case.'
: > "$T/gh.argv"
run PRRT_kwDOabc123 --reply $'🤖 Fixed.\n\n🤖 claude-opus-5-5 · high · a0e46df2'; expect_rc 1 "--reply naming no record: refused"
[ -s "$T/gh.argv" ] && bad "a reply naming no record must not call gh" || ok
printf '%s\n' '{"data":{"addPullRequestReviewThreadReply":{"comment":{"url":"https://x"}}}}' > "$T/gh.out"
run PRRT_kwDOabc123 --reply-only $'🤖 Looking into it.\n\n🤖 claude-opus-5-5 · high · a0e46df2'; expect_rc 0 "--reply-only needs no record: it leaves the thread open"

# --- --reply: reply and resolve in one request ----------------------------------
thread 'Please also handle the empty case.'
printf '{"data":{"addPullRequestReviewThreadReply":{"comment":{"url":"https://github.com/o/r/pull/1#r9"}},"resolveReviewThread":{"thread":{"isResolved":true}}}}\n' > "$T/gh.out"
run PRRT_kwDOabc123 --reply "$SIGNED"
expect_rc 0 "reply and resolve exits 0"; expect_out "resolved PRRT_kwDOabc123" "reports the id"
[ "$(grep -c '^query=mutation' "$T/gh.argv")" -eq 1 ] && ok || bad "one mutation request"
grep -q 'addPullRequestReviewThreadReply(input:{pullRequestReviewThreadId:$id,body:$body})' "$T/gh.argv" && ok || bad "reply mutation uses variables"
grep -q 'resolveReviewThread' "$T/gh.argv" && ok || bad "same request resolves"
grep -qx 'body=🤖 Fixed in 96d9b1c.' "$T/gh.argv" && ok || bad "body passed as -f body="
id_not_in_query
printf '%s\n' "$REPLIED}" > "$T/gh.out"
run PRRT_kwDOabc123 --reply "$SIGNED"; expect_rc 1 "posted but not resolved is a failure"
printf '{"data":{"addPullRequestReviewThreadReply":{"comment":{"url":"https://github.com/o/r/pull/1#r9"}},"resolveReviewThread":null},"errors":[{"message":"no"}]}\n' > "$T/gh.out"
echo 1 > "$T/gh.mutrc"
run PRRT_kwDOabc123 --reply "$SIGNED"; expect_rc 1 "half-landed reply is a failure"
expect_out "finish with: gh-resolve-thread PRRT_kwDOabc123" "half-landed reply names the bare resolve"
rm -f "$T/gh.mutrc"

# --- reply modes: only on the PR this checkout is --------------------------------
for flag in --reply --reply-only; do
  thread 'Please also handle the empty case.' other
  run PRRT_kwDOabc123 $flag "$SIGNED"; expect_rc 1 "$flag on another branch's PR refused"
  expect_out "repos/o/r/pulls/7/comments/99/replies" "$flag refusal names the raw reply call"
  no_mutation "$flag on another PR"
done
thread 'Please also handle the empty case.'
git -C "$T/repo" remote set-url origin git@github.com:o/elsewhere.git
run PRRT_kwDOabc123 --reply "$SIGNED"; expect_rc 1 "--reply from another repo's checkout refused"
no_mutation "--reply from another repo"
git -C "$T/repo" remote set-url origin https://github.com/o/r.git

# --- reply modes: a detached HEAD at or past an open PR's head (a prt fixer) ------
REPLIED_RESOLVED='{"data":{"addPullRequestReviewThreadReply":{"comment":{"url":"https://github.com/o/r/pull/1#r9"}},"resolveReviewThread":{"thread":{"isResolved":true}}}}'
refused() { run PRRT_kwDOabc123 --reply "$SIGNED"; expect_rc 1 "--reply detached $1 refused"; no_mutation "--reply detached $1"; expect_out "$2" "--reply detached $1 says why"; }
base=$(commit base); git -C "$T/repo" update-ref refs/remotes/origin/main "$base"
HEADOID=$(commit 'pr head'); pr_head=$HEADOID
git -C "$T/repo" checkout -q --detach
printf '%s\n' "$REPLIED_RESOLVED" > "$T/gh.out"
thread 'Please also handle the empty case.'
run PRRT_kwDOabc123 --reply "$SIGNED"; expect_rc 0 "--reply detached at the PR's head"
commit fix >/dev/null
run PRRT_kwDOabc123 --reply "$SIGNED"; expect_rc 0 "--reply detached on a fix past the PR's head"
git -C "$T/repo" update-ref refs/remotes/origin/main "$pr_head"
refused "once the PR's head is on its base" "already on origin/main"
git -C "$T/repo" update-ref refs/remotes/origin/main "$(git -C "$T/repo" hash-object -t tree -w /dev/null)"
refused "with an origin/<base> that cannot be compared" "cannot compare with origin/main"
git -C "$T/repo" update-ref -d refs/remotes/origin/main
refused "with no origin/<base> to check against" "origin/main is missing"
git -C "$T/repo" update-ref refs/remotes/origin/main "$base"
PRSTATE=CLOSED thread 'Please also handle the empty case.'
refused "on a closed PR" "the PR is CLOSED"
# A fork PR whose head this checkout merely contains is not this checkout's PR.
CROSS=true thread 'Please also handle the empty case.'
refused "on a fork PR whose head is an ancestor of HEAD" "head is in a fork"
CROSS=null thread 'Please also handle the empty case.'
refused "when GitHub does not say whether the head is a fork" "head is in a fork"
thread 'Please also handle the empty case.'
git -C "$T/repo" checkout -q --detach "$base"
refused "behind the PR's head" "does not contain"
for HEADOID in '' 'not-a-sha'; do
  thread 'Please also handle the empty case.'
  refused "with head commit '$HEADOID'" "no head commit"
done
HEADOID=$(printf 'e%.0s' $(seq 40))
thread 'Please also handle the empty case.'
refused "with a head commit not fetched" "is not fetched"
unset HEADOID
git -C "$T/repo" checkout -q feat
printf '%s\n' "$RESOLVED" > "$T/gh.out"

# --- --reply-only: thread stays open --------------------------------------------
printf '%s}\n' "$REPLIED" > "$T/gh.out"
thread 'Please also handle the empty case.'
run PRRT_kwDOabc123 --reply-only "$SIGNED"
expect_rc 0 "reply-only exits 0"; expect_out "replied on PRRT_kwDOabc123" "reports the id"
grep -q 'resolveReviewThread' "$T/gh.argv" && bad "reply-only must not resolve" || ok
printf '{"errors":[{"message":"Could not resolve to a node"}]}\n' > "$T/gh.out"
run PRRT_kwDOabc123 --reply-only "$SIGNED"; expect_rc 1 "reply not posted is a failure"; expect_out "Could not resolve" "surfaces the error"

# a model name with a space still signs
thread 'Please also handle the empty case.'
printf '{"data":{"addPullRequestReviewThreadReply":{"comment":{"url":"https://github.com/o/r/pull/1#r9"}},"resolveReviewThread":{"thread":{"isResolved":true}}}}\n' > "$T/gh.out"
run PRRT_kwDOabc123 --reply $'🤖 Fixed in 96d9b1c.\n\n🤖 Opus 5.5 · medium · a0e46df2'; expect_rc 0 "a model name with a space is signed"
# --- a missing opening mark, or a missing hex beside model and effort, is filled in
for body in $'Fixed in 96d9b1c.\n🤖 claude-opus-5-5 · high · a0e46df2' $'🤖 Fixed in 96d9b1c.\n🤖 claude-opus-5-5 · high' \
            $'🤖 Fixed in 96d9b1c.\n🤖 Opus 5.5 · medium · $H'; do
  CLAUDE_CODE_SESSION_ID=a0e46df2-0000-0000-0000-000000000000 run PRRT_kwDOabc123 --reply "$body"
  expect_rc 0 "signature filled in: ${body//$'\n'/⏎}"
  grep -q '^body=🤖 Fixed in 96d9b1c.$' "$T/gh.argv" && ok || bad "the opening mark is on the posted body"
  grep -q ' · a0e46df2$' "$T/gh.argv" && ok || bad "the session hex is on the posted body"
done
# --- a reply with no signature line, or no session to take the hex from, never reaches gh
for body in "Fixed in 96d9b1c." $'🤖 Fixed in 96d9b1c.' $'🤖 Fixed in 96d9b1c.\n🤖 claude-opus-5-5 · high'; do
  CLAUDE_CODE_SESSION_ID='' run PRRT_kwDOabc123 --reply "$body"; expect_rc 1 "unsigned body refused: ${body//$'\n'/⏎}"
  expect_out "🤖 <model> ·" "the refusal names the line to add"
  [ -s "$T/gh.argv" ] && bad "unsigned body must not call gh" || ok
done

# --- failure paths ------------------------------------------------------------
thread $'🤖 x 96d9b1c\n🤖 m · - · a0e46df2'
printf '{"data":{"resolveReviewThread":{"thread":{"isResolved":false}}}}\n' > "$T/gh.out"
run PRRT_kwDOabc123;    expect_rc 1 "isResolved:false is a failure"; expect_out "not resolved" "says not resolved"
printf '{"errors":[{"message":"Could not resolve to a node"}]}\n' > "$T/gh.out"
run PRRT_kwDOnope;      expect_rc 1 "GraphQL error is a failure"; expect_out "Could not resolve" "surfaces the GraphQL error"
echo 4 > "$T/gh.rc"
run PRRT_kwDOabc123;    expect_rc 4 "gh's own exit status propagates"
run PRRT_kwDOabc123 --reply "$SIGNED"; expect_rc 4 "gh's status propagates on reply"
rm -f "$T/gh.rc"
printf 'HTTP 403: Forbidden (https://api.github.com/graphql)\n' > "$T/gh.err"; echo 1 > "$T/gh.readrc"
run PRRT_kwDOabc123;    expect_rc 1 "a 403 is a failure"; expect_out "owner/repo#n:<first comment id>" "a 403 names the REST handle"
no_mutation "a 403"
rm -f "$T/gh.err" "$T/gh.readrc"

echo "gh-resolve-thread: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
