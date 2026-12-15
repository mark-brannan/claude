#!/usr/bin/env python3
"""PreToolUse standing allow for creating a ruleset and setting code-scanning
default setup on mark-brannan repos, without a prompt. Updating a ruleset is
left out: it can disable main's protection, whose bypass is the owner's.

A permission rule cannot carry this: its `*` matches any text, slashes and
spaces included, so `Bash(gh api --method PUT repos/mark-brannan/*/rulesets*)`
also matched a PR merge or a collaborator add whose field value held the word
`/rulesets`, and a text match cannot see a second method flag spelled `-iX`.
This hook reads argv the way gh will: one simple command, `gh api`, exactly
one method flag, only the flags listed below, and one endpoint that is the
ruleset or default-setup path itself.

It only ever allows; anything else, or a crash, falls through to the normal
permission flow (the classifier in auto mode, a prompt otherwise).
"""
import re
import shlex
import sys

sys.dont_write_bytecode = True

import lib_state  # noqa: E402  (puts lib/ on sys.path)
import hookio  # noqa: E402

REPO = r"repos/mark-brannan/[A-Za-z0-9._-]+"
# (method, endpoint) pairs allowed without a prompt.
ALLOWED = [
    ("POST", re.compile(REPO + r"/rulesets")),
    ("PUT", re.compile(REPO + r"/code-scanning/default-setup")),
    ("PATCH", re.compile(REPO + r"/code-scanning/default-setup")),
]
METHOD_FLAGS = {"-X", "--method"}
VALUE_FLAGS = {"--input", "-f", "--raw-field", "-F", "--field", "-q", "--jq"}
# -F/--field key=@path puts a local file's text into a field (a ruleset's
# name, say), where it is stored and readable; that falls through to the
# prompt. --input stays: GitHub refuses a body that is not a ruleset.
FILE_READING_FIELDS = {"-F", "--field"}
BOOL_FLAGS = {"--silent"}
# Anything that could chain, substitute, redirect or glob ends the allow.
SHELL_META = re.compile(r"[;&|$`<>()\\\n\r*?\[\]{}~!#]")


def decide(command):
    """The allow reason, or None to fall through."""
    if not isinstance(command, str) or SHELL_META.search(command):
        return None
    try:
        argv = shlex.split(command)
    except ValueError:
        return None
    if argv[:2] != ["gh", "api"]:
        return None
    methods, endpoints = [], []
    args = argv[2:]
    i = 0
    while i < len(args):
        a = args[i]
        if a.startswith("-"):
            flag, eq, val = a.partition("=") if a.startswith("--") else (a, "", "")
            if flag in METHOD_FLAGS or flag in VALUE_FLAGS:
                if not eq:
                    i += 1
                    if i >= len(args):
                        return None
                    val = args[i]
                if flag in METHOD_FLAGS:
                    methods.append(val)
                if flag in FILE_READING_FIELDS and val.partition("=")[2].startswith("@"):
                    return None
            elif flag in BOOL_FLAGS and not eq:
                pass
            else:
                return None  # grouped shorthand (-iX), --hostname, -H, ...
        else:
            endpoints.append(a)
        i += 1
    if len(methods) != 1 or len(endpoints) != 1:
        return None
    for method, path in ALLOWED:
        if methods[0] == method and path.fullmatch(endpoints[0]):
            return f"gh api {method} on a ruleset or code-scanning default setup -- standing allow"
    return None


def main():
    ti = hookio.read().get("tool_input")
    if not isinstance(ti, dict):
        return
    reason = decide(ti.get("command"))
    if reason:
        hookio.emit(hookio.specific(
            "PreToolUse", permissionDecision="allow", permissionDecisionReason=reason))


if __name__ == "__main__":
    lib_state.run_hook("gh-api-ruleset-allow", "PreToolUse", main)
