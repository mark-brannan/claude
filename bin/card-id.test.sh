#!/usr/bin/env bash
# Tests for card-id. Run: bash bin/card-id.test.sh
# What matters: an id is epoch seconds, this session's eight hex, then four
# random hex, and none is made without a session; show resolves an item's id
# from any section and nothing else.
set -uo pipefail
CID="$(cd "$(dirname "$0")" && pwd)/card-id"
pass=0; fail=0
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
export CLAUDE_CODE_SESSION_ID=67be3625-1111-4222-8333-444455556666
export WORK_ITEM_DIR="$T/items"
ok() { if [ "$2" = "$3" ]; then pass=$((pass+1)); else fail=$((fail+1)); printf 'FAIL: %s\n  want [%s]\n  got  [%s]\n' "$1" "$2" "$3"; fi; }

now=$(date -u +%s)
a=$(sh "$CID" new); ok 'epoch seconds, the session, four hex' 1 "$(printf '%s' "$a" | grep -cE "^(${now}|$((now + 1)))67be3625[0-9a-f]{4}$")"
out=$(env -u CLAUDE_CODE_SESSION_ID sh "$CID" new 2>/dev/null); ok 'no session, no id' '2 []' "$? [$out]"
out=$(CLAUDE_CODE_SESSION_ID=nothex sh "$CID" new 2>/dev/null); ok 'a session id that is not hex, no id' '2 []' "$? [$out]"
ok 'no store is needed to make one' 1 "$([ -e "$T/items" ] && echo 0 || echo 1)"
ok 'two back-to-back calls differ' 1 "$([ "$(sh "$CID" new)" != "$(sh "$CID" new)" ] && echo 1)"
sh "$CID" new 077c62eb >/dev/null 2>&1; ok 'new takes no argument' 2 $?

ok 'roll-stamp of a given second' 20261002t060107z "$(sh "$CID" roll-stamp 1790920867)"
ok 'roll-stamp of now has the stamp shape' 1 "$(sh "$CID" roll-stamp | grep -cE '^[0-9]{8}t[0-9]{6}z$')"
sh "$CID" roll-stamp abc >/dev/null 2>&1; ok 'a non-epoch roll-stamp argument refuses' 2 $?

mkdir -p "$T/items"
witem() { # id owner title brief
  printf '# %s\n\n## Brief\n%s\n\n## Log\n2026-10-03T05:00:00Z 1d68120b status=open owner=%s repo=o/global parent=- model=- effort=-\n2026-10-03T05:00:00Z 1d68120b status=ready\n' \
    "$3" "$4" "$2" > "$T/items/$1.md"
}
witem 1790000000aaaaaaaa agent Do 'Do it.'
witem 1790000000077c62eb human-ruling Q 'Ask.'
witem 1790000001aaaaaaaa human-click Stored 'Do it.'
ok 'show finds an agent item in its section' "Claude's" "$(sh "$CID" show 1790000000aaaaaaaa | cut -f1)"
ok 'show finds a ruling with its repo as the group' "global" "$(sh "$CID" show 1790000000077c62eb | cut -f2)"
ok 'show finds a click item in its owner'"'"'s section' "Human's" "$(sh "$CID" show 1790000001aaaaaaaa | cut -f1)"
ok 'show prints the item as a card' '- [ ] **Stored**: Do it. repo: o/global id: 1790000001aaaaaaaa' "$(sh "$CID" show 1790000001aaaaaaaa | cut -f3)"
sh "$CID" show 1790000000aaaaaaab >/dev/null 2>&1; ok 'an unknown id is not found' 1 $?
sh "$CID" show 179000000 >/dev/null 2>&1; ok 'a malformed id is refused' 2 $?
rm -rf "$T/items"
sh "$CID" show 1790000000aaaaaaaa >/dev/null 2>&1; ok 'no store, no item' 1 $?
printf '## Claude'"'"'s\n- [ ] **Old** id: 1790000000aaaaaaaa\n' > "$T/kanban.md"
sh "$CID" show 1790000000aaaaaaaa >/dev/null 2>&1; ok 'a kanban.md is not read' 1 $?

printf '%d passed, %d failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
