#!/bin/sh
# Tests for vale-install. Run: sh bin/vale-install.test.sh
# `curl` is a stub, so nothing here reaches the network: what matters is that
# bytes off the pin never reach ~/.local/bin, and that a rerun does nothing.
# shellcheck disable=SC2034  # out and rc are read inside check's eval
set -u
VI="$(cd "$(dirname "$0")" && pwd)/vale-install"
S=$(mktemp -d); trap 'rm -rf "$S"' EXIT
export HOME="$S/home" PATH="$S/bin:$PATH"
mkdir -p "$S/bin" "$HOME/.local/bin"
fail=0
check() { if eval "$2"; then echo "ok - $1"; else echo "FAIL: $1"; fail=1; fi; }
curl_is() { printf '#!/bin/sh\necho called >>"%s/curls"\n%s\n' "$S" "$1" >"$S/bin/curl"; chmod +x "$S/bin/curl"; }
vale_is() { printf '#!/bin/sh\necho "vale version %s"\n' "$1" >"$HOME/.local/bin/vale"; chmod +x "$HOME/.local/bin/vale"; }

# shellcheck disable=SC2016  # expanded by the stub
curl_is 'while [ $# -gt 0 ]; do [ "$1" = -o ] && echo other >"$2"; shift; done'
out=$("$VI" 2>&1); rc=$?
check "a download off the pin is refused" '[ $rc -eq 1 ] && echo "$out" | grep -q "checksum mismatch"'
check "and installs nothing" '[ ! -e "$HOME/.local/bin/vale" ]'

vale_is 1.0.0
"$VI" >/dev/null 2>&1
check "a refused download leaves the Vale that was there" '[ "$("$HOME/.local/bin/vale")" = "vale version 1.0.0" ]'

curl_is 'exit 22'
out=$("$VI" 2>&1); rc=$?
check "a failed download exits 1 and names the URL" '[ $rc -eq 1 ] && echo "$out" | grep -q "could not download https://"'

vale_is "$(sed -n 's/^VERSION=//p' "$VI")"
rm "$S/curls"
"$VI"; rc=$?
check "the pinned version already there is left, with no download" '[ $rc -eq 0 ] && [ ! -e "$S/curls" ]'

exit $fail
