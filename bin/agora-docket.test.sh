#!/usr/bin/env bash
# Tests for agora-docket. Run: bash bin/agora-docket.test.sh
# work-item is a stub: `dir` names a temporary items folder, `list` prints
# $S/list.
set -uo pipefail

BIN="$(cd "$(dirname "$0")" && pwd)"
DOCKET="$BIN/agora-docket"
SKILL="$BIN/../skills/agora/SKILL.md"
pass=0; fail=0
S=$(mktemp -d); trap 'rm -rf "$S"' EXIT
mkdir "$S/items"

cat > "$S/work-item" <<EOF
#!/usr/bin/env bash
case "\$1" in dir) echo "$S/items" ;; list) cat "$S/list" ;; *) exit 2 ;; esac
EOF
chmod +x "$S/work-item"
export WORK_ITEM="$S/work-item"

is() { if [ "$2" = "$3" ]; then pass=$((pass+1)); else fail=$((fail+1)); echo "FAIL: $1"; printf 'want:\n%s\ngot:\n%s\n' "$2" "$3"; fi; }

row() { printf '%s\t%s\t%s\tcard %s\n' "$1" "$2" "$3" "$1"; }
{ row aa human-ruling ready; row bb human-ruling open; row cc human-ruling blocked
  row dd agent ready; row ee human-click ready; } > "$S/list"

out=$("$DOCKET"); rc=$?
is "docket: exit" 0 "$rc"
is "docket: human-ruling, ready or open" "$(row aa human-ruling ready; row bb human-ruling open)" "$out"

is "pencil: none prints nothing" "" "$(for i in aa bb cc dd ee; do : > "$S/items/$i.md"; done; "$DOCKET" pencil)"

t=2026-01-01T00:00
printf '%s\n' "${t}:00Z 0000aaaa answered=no" "${t}:01Z 0000aaaa answered=yes" "${t}:02Z 0000aaaa built=pr1" > "$S/items/aa.md"
printf '%s\n' "${t}:00Z 0000bbbb answered=yes" "${t}:01Z 0000bbbb built=pr2" "${t}:02Z 0000bbbb answered=-" > "$S/items/bb.md"
out=$("$DOCKET" pencil)
is "pencil: latest answer and its builds, a withdrawn one dropped" \
  "$(printf '%s\n' "aa.md:${t}:01Z 0000aaaa answered=yes" "aa.md:${t}:02Z 0000aaaa built=pr1")" "$out"

: > "$S/list"
is "pencil: no items prints nothing" "" "$("$DOCKET" pencil </dev/null)"

rm "$S/list"
"$DOCKET" >/dev/null 2>&1; is "docket: a failed list fails" 1 "$?"
"$DOCKET" pencil >/dev/null 2>&1; is "pencil: a failed list fails" 1 "$?"

"$DOCKET" bogus 2>/dev/null; is "usage: exit" 2 "$?"

# The fault this script exists for: no dollar-digit in the skill's text.
is "agora SKILL.md has nothing the loader would overwrite" "" "$(grep -nE '(^|[^\\])\$[0-9]' "$SKILL")"

echo "agora-docket: $pass passed, $fail failed"
[ "$fail" = 0 ]
