#!/usr/bin/env python3
"""PreToolUse: put the "PR ownership" section of ~/.claude/rules/code.md in
front of an agent the first time it does work on a pull request.

Why: code.md is a path-globbed rule. It loads when a session reads or edits
a source file, and not otherwise -- so a session that reads the review
comments and starts answering them has never seen the section that says
answer *and resolve* the threads and never hand over red. The one-line
pointer in ~/.claude/CLAUDE.md was the stopgap; it relies on the model
noticing it, which is the failure it was meant to fix. This hook is the
mechanical version: the text arrives because a PR-shaped tool call happened,
not because anyone remembered.

Also, on every matching Bash call, records the checkout the agent works in
(see below) so pr-threads-gate.py can check that agent's PR at its finish.

Matches a PR-shaped call:
  - Bash: `gh pr ...`, or `gh api ...` naming pulls / graphql / reviewThreads; `gh-agent` the same
  - Bash: `mergify queue ...` or `mergify merge ...` -- the mergify CLI
    plugin creates and merges PRs without ever calling gh.
  - Bash: `git push` or `yadm push`, global options such as `-C <dir>`
    allowed before `push` -- a session that only pushes a PR branch never
    reads a source file, so code.md never loaded for it.
  - MCP:  any GitHub tool whose name mentions a pull request or a review
The text goes in once per agent (the session's own, and each sub-agent's), on
its first matching call that does PR work. A read is not work: `gh pr view`,
`list`, `diff`, `checks` and `status`, a `gh api` GET or graphql query, `mergify
queue status` and `show`, any of them with `--help`, an MCP get, list, search or
read. Any other verb is work, one this file has never heard of included. Being
PreToolUse, the text arrives with that first call's result, not before the
call is written.
The section is read live from code.md, so there is one source of truth and
nothing here to keep in sync. If the file or the heading is missing, say so
in the injected note rather than exit quietly -- a convenience hook that
does nothing looks identical to one that never ran.

CONVENIENCE: never denies, always exits 0. A crash or an odd payload must
not stop a `gh` command; a crash is traced to the state repo's
metrics/hook-errors/ (lib/hooktrace.py).

Which commands count: only what runs. languette's scanner (the plugin's, at
its user-scope install in installed_plugins.json -- a settings.json hook gets
no CLAUDE_PLUGIN_ROOT) keeps one line per segment whose command word is gh,
gh-agent, gh-resolve-thread, mergify, git or yadm, from that word on; git and yadm
only when they push. A heredoc, a quoted message or `echo gh pr` names the
command without running it, and used to arm the Stop gate. No plugin, a
plugin too old to have `scan`, or a command the scanner refuses: fall back
to the raw command (over-match, never silence).

The record: an agent owns the PR whose branch it holds or pushed; naming a
PR (a read, a comment, a resolve) is not ownership. So each matching call
appends "cwd<TAB>dir" -- the dir a `git -C <dir> push` pushed from, else the
call's cwd -- and the gate asks gh, at the agent's finish, which PR the
branch there belongs to. One record per agent (lib/pr_record.py), so a
parent never gates on a sub-agent's PR. A sub-agent's payload carries the
parent's cwd unless the Agent tool gave it a worktree of its own, so its
calls count only when they push, or run in its own agent-<agent_id>
worktree: a reviewer reading the parent's PR from the parent's checkout
holds nothing. MCP calls inject the text and record
nothing: none of them holds or pushes a branch. Design:
easy-grind/inputs/2026-10-22-confer-sub-agent-stop-gate.md.
"""
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True

SP = r"[ \t\r\f\v]"  # [[:space:]] in a line: the old grep saw one line at a time
NOT_WORD = r"[^A-Za-z0-9_./-]"
SCAN_WORDS = r"(^|/)(gh|gh-agent|gh-resolve-thread|mergify|git|yadm)$"
# Every name in SCAN_WORDS holds one of these; without one the scanner, a Python start, is skipped.
SCAN_HINT = re.compile(r"gh|git|yadm|mergify")
SCAN_TIMEOUT = 10
# git's global options that take the next word as their value.
GIT_VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--attr-source"}

# What makes a Bash call PR-shaped. MULTILINE and no DOTALL: each line alone.
BASH_MATCH = re.compile(
    rf"(^|{NOT_WORD}|/)gh(-agent)?{SP}+(pr({SP}|$)|api{SP}.*(pulls|graphql|reviewThreads))"
    rf"|(^|{NOT_WORD})gh-resolve-thread({SP}|$)"
    rf"|(^|[;&|(`]){SP}*mergify{SP}+(queue|merge)({SP}|$)"
    rf"|(^|[;&|(`]){SP}*(git|yadm)({SP}+-[Cc]{SP}*[^ \t;&|]+)*{SP}+push({SP}|$)", re.M)
# A call that pushes a branch: what a sub-agent sharing its parent's checkout still owns.
PUSH = re.compile(rf"(^|[;&|(`]){SP}*(git|yadm)({SP}+-[Cc]{SP}*[^ \t;&|]+)*{SP}+push({SP}|$)", re.M)
# What a matching call may do and still be only a read.
PR_READ = re.compile(
    rf"gh(-agent)?{SP}+pr({SP}+(-R|--repo)[ =]\S+)*{SP}+(view|list|diff|checks|status|([\w-]+{SP}+)?--help)(?={SP}|$)"
    rf"|mergify{SP}+queue{SP}+(status|show|([\w-]+{SP}+)?--help)(?={SP}|$)", re.M)
API_CALL = re.compile(rf"gh(-agent)?{SP}+api{SP}.*?(?P<what>pulls|graphql|reviewThreads)", re.M)
API_METHOD = re.compile(r"\s(?:-X|--method)[\s=]?['\"]?(\w+)")
API_FIELDS = re.compile(r"\s(-[fF]|--field|--raw-field|--input)")  # fields make gh api a POST
# A query in a file, on stdin, in a shell variable or behind a `#` comment cannot be seen, so it counts as a mutation.
MUTATION = re.compile(r"query=['\"]?\s*(mutation\b|[@$#])|\s--input")
MCP_READ = re.compile(r"^(get|list|search)_|_read$")
MCP_TOOL = re.compile(r"^mcp__.*github.*__", re.S)
MCP_PR = re.compile(r"pull_request|review", re.I)
# The raw command's `git -C <dir> push`, for the no-scanner fallback.
RAW_GIT_C = re.compile(rf"(?:^|[;&|(`]){SP}*(?:git|yadm)((?:{SP}+-[Cc]{SP}*[^ \t;&|]+)+){SP}+push(?:{SP}|$)", re.M)
RAW_C_DIR = re.compile(rf"-C{SP}*([^ \t;&|]+)")


def api_reads(args, what):
    """True when a `gh api` call, given as its text, changes nothing."""
    if what == "graphql":
        return not MUTATION.search(args)
    method = API_METHOD.search(args)
    return method[1].upper() == "GET" if method else not API_FIELDS.search(args)


def does_work(line):
    """True when something PR-shaped is left of a matching line once its reads
    are taken out. A line is one command, or in the no-scanner fallback the
    whole raw command, where a read may stand beside work."""
    line = PR_READ.sub(" ", line)
    api = API_CALL.search(line)
    if api and api_reads(line[api.start():], api["what"]):
        line = line[:api.start()] + " " + line[api.end():]
    return bool(BASH_MATCH.search(line))


def jq_str(v):
    """A value as `jq -r` prints it, "" for null or false (`// empty`)."""
    if v is None or v is False:
        return ""
    return v if isinstance(v, str) else json.dumps(v, separators=(",", ":"))


def note(text):
    """Allow the call and attach text for the session."""
    import hookio  # lib/, on sys.path once lib_state is in
    hookio.emit(hookio.allow(text), ascii=False, compact=True, errors="replace")


def git_push(words):
    """(True, [-C dirs]) when a git/yadm segment's subcommand is push, else
    (False, []). Global options before the subcommand are skipped."""
    dirs, i = [], 1
    while i < len(words):
        w = words[i]
        text = w.get("text", "")
        if text in GIT_VALUE_OPTS:
            if text == "-C" and i + 1 < len(words):
                dirs.append(words[i + 1].get("text", ""))
            i += 2
        elif text.startswith("-C") and len(text) > 2 and not w.get("quoted"):
            dirs.append(text[2:])
            i += 1
        elif text.startswith("-") and not w.get("quoted"):
            i += 1
        else:
            return (text == "push" and not w.get("quoted")), dirs
    return False, []


def scanned(cmd):
    """The command reduced to what runs: one (line, [-C dirs]) per segment,
    or None when there is no scanner to ask (the caller then over-matches on
    the raw command)."""
    import lib_state
    root = lib_state.languette_root()
    main = os.path.join(root, "languette", "__main__.py") if root else ""
    if not main or not os.path.isfile(main):
        return None
    try:
        p = subprocess.run([sys.executable, "-I", main, "scan", "--command", SCAN_WORDS],
                           input=cmd, capture_output=True, text=True, timeout=SCAN_TIMEOUT)
        if p.returncode:
            return None
        out = []
        for seg in json.loads(p.stdout)["segments"]:
            words = seg["words"]
            c = re.sub(r".*/", "", words[0]["text"], count=1)
            dirs = []
            if c in ("git", "yadm"):  # only a push counts
                push, dirs = git_push(words)
                if not push:
                    continue
                words = [words[0]] + [w for w in words[1:] if w.get("text") == "push"][:1]
            out.append((re.sub(r"\n", " ", " ".join([c] + [w["text"] for w in words[1:]])), dirs))
        return out
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None


def raw_calls(cmd):
    """The fallback: the raw command as one call, carrying every -C dir a
    `git -C <dir> push` in it names, and the cwd too (over-match)."""
    return [(cmd, RAW_C_DIR.findall(m.group(1))) for m in RAW_GIT_C.finditer(cmd)] + [(cmd, [])]


def checkout(cwd, dirs):
    """The dir a call worked in: git applies each -C in turn, relative to the last."""
    path = cwd
    for d in dirs:
        d = os.path.expanduser(d)
        path = os.path.join(path, d) if path else d
    return os.path.normpath(path) if path else ""


def append(record, line):
    """Best-effort: a full disk or a race on the tmp file must not fail the
    command that triggered this."""
    try:
        with open(record, "a", encoding="utf-8", errors="replace") as f:
            f.write(line + "\n")
    except OSError:
        pass


def own_worktree(path, agent):
    """True when path is in the worktree the Agent tool made for this sub-agent."""
    parts = os.path.normpath(path).split(os.sep)
    return any(parts[i:i + 3] == [".claude", "worktrees", f"agent-{agent}"] for i in range(len(parts)))


def rules_section(rules):
    """The PR ownership section: from its heading to the next `## ` heading.
    Split on \\n only, so a stray \\r or form feed stays in the text."""
    with open(rules, "rb") as f:
        lines = f.read().decode("utf-8", "replace").split("\n")
    out, inside = [], False
    for line in lines:
        if line.startswith("## PR ownership"):
            inside = True
        elif inside and line.startswith("## "):
            break
        if inside:
            out.append(line)
    return "\n".join(out).rstrip("\n")


def main():
    import lib_state  # beside this file; it puts lib/ on sys.path
    ev = lib_state.event()
    tool = jq_str(ev.get("tool_name"))
    if not tool:
        return
    calls = []
    if tool == "Bash":
        ti = ev.get("tool_input")
        raw = jq_str(ti.get("command")) if isinstance(ti, dict) else ""
        if not SCAN_HINT.search(re.sub(r"['\"\\\n]", "", raw)):
            return
        seen = scanned(raw)
        calls = [c for c in (raw_calls(raw) if seen is None else seen) if BASH_MATCH.search(c[0])]
        if not calls:
            return
        work = any(does_work(line) for line, _ in calls)
    elif MCP_TOOL.match(tool):
        if not MCP_PR.search(tool):
            return
        work = not MCP_READ.search(tool.rsplit("__", 1)[-1])
    else:
        return

    # The record is what the gate runs on at this agent's finish, and a read counts
    # there; the text below goes in once, for work.
    sid = jq_str(ev.get("session_id"))
    if sid:
        import pr_record  # lib/, on sys.path once lib_state is in
        tag = pr_record.safe(sid)
        tmp = os.environ.get("TMPDIR") or "/tmp"
        agent = jq_str(ev.get("agent_id"))
        record = pr_record.path(sid, agent)
        cwd = jq_str(ev.get("cwd"))
        owned = {}
        for line, dirs in calls:
            path = checkout(cwd, dirs)
            if dirs and path and not os.path.isdir(path):
                if agent and not own_worktree(cwd, agent):
                    continue  # the parent's Stop covers the parent's checkout
                path = cwd  # an unexpanded $VAR in -C: the scanner sees the word, not the shell's value
            if path and (not agent or PUSH.search(line) or own_worktree(path, agent)):
                owned[path] = True
        for path in owned:
            append(record, f"cwd\t{path}")
        if not work:
            return
        # The marker lives in tmp on purpose: it dies with the machine (cloud
        # VM) or the reboot, and must never land in a state repo.
        # Keyed on the agent too: a sub-agent's context starts empty, so the
        # parent's text does not reach it.
        marker = os.path.join(tmp, f"claude-pr-ownership-context.{tag}" + (f".{pr_record.safe(agent)}" if agent else ""))
        if os.path.exists(marker):
            return
        try:
            open(marker, "w").close()
        except OSError:
            pass
    elif not work:
        return

    rules = os.path.join(os.path.expanduser("~"), ".claude", "rules", "code.md")
    if not os.path.isfile(rules):
        return note(f"pr-ownership-context: {rules} is missing, so the PR ownership rules could not be injected. "
                    "Run dotsync (or cloud-session-setup.sh); until then, treat review threads as yours to reply to "
                    "AND resolve, and never hand over red.")
    section = rules_section(rules)
    if not section:
        return note(f"pr-ownership-context: no '## PR ownership' heading in {rules}, so the rules could not be injected. "
                    "Until that is fixed: review threads are yours to reply to AND resolve, and never hand over red.")
    note(f"PR work detected. These are the PR ownership rules from {rules}, injected once per agent by "
         "pr-ownership-context.py because path-globbed rules do not load on a gh call. They apply to this PR from "
         f"here on.\n\n{section}")


if __name__ == "__main__":
    import lib_state
    lib_state.run_hook("pr-ownership-context", "PreToolUse", main)
