#!/usr/bin/env bash
# Tests for github-mcp-headers. Run: bash bin/github-mcp-headers.test.sh
# What matters: the output is the agent App's token as one line of valid JSON, or
# a clear error and no output; never the user's token (docs/agent-identity-spec.md).
set -uo pipefail
H="$(cd "$(dirname "$0")" && pwd)/github-mcp-headers"
pass=0; fail=0
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
ok() { if [ "$2" = "$3" ]; then pass=$((pass+1)); else fail=$((fail+1)); printf 'FAIL: %s\n  want [%s]\n  got  [%s]\n' "$1" "$2" "$3"; fi; }
mkdir -p "$T/.config/secrets" "$T/bin"; cp "$H" "$T/bin/github-mcp-headers"; A="$T/bin/github-mcp-headers"
printf 'GITHUB_PERSONAL_ACCESS_TOKEN=ghp_abc123\n' > "$T/.config/secrets/github-token.env"
printf '#!/bin/sh\n[ "$*" = "auth token" ] || exit 2\n[ -f "%s/create-fails" ] && { echo "gh-agent: missing secret" >&2; exit 1; }\necho ghs_app.tok-1\n' "$T" > "$T/bin/gh-agent"
chmod +x "$T/bin/gh-agent"
want='{"Authorization":"Bearer ghs_app.tok-1"}'
ok 'the App token' "$want" "$(HOME="$T" bash "$A" 2>/dev/null)"
ok 'the output is one line' 1 "$(HOME="$T" bash "$A" 2>/dev/null | wc -l | tr -d ' ')"
ok 'AGENT_BOT_OFF, which a session can only inherit here, changes nothing' "$want" "$(HOME="$T" AGENT_BOT_OFF=1 bash "$A" 2>/dev/null)"
: > "$T/create-fails"; HOME="$T" bash "$A" >"$T/out" 2>"$T/err"; rc=$?
ok 'no App secret or token fails' 1 "$rc"
ok 'it prints no header, not the user'"'"'s token' 0 "$(wc -c < "$T/out" | tr -d ' ')"
ok 'it says so' 1 "$(grep -c 'no token for the agent App' "$T/err")"

printf '%s passed, %s failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
