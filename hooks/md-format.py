#!/usr/bin/env python3
"""PreToolUse on Bash: before a `git commit`, wrap the Markdown that commit
takes, with bin/md-format, in a repo that has .mdformat.toml.

At commit and not after each edit: a rewrap moves line breaks, so the agent's
next Edit, quoting what it just wrote, no longer matches the file.

Which files: the staged .md, plus those a `git add` or `commit -a` in the same
command is about to stage. A staged file is staged again once wrapped; one that
also holds unstaged changes is left alone and named, since staging it would
take them too. The state repo is never touched.

Never denies or allows: it says what it wrapped, or why it could not, as
additionalContext. Fails open. A commit made some other way is the CI job's.
MD_FORMAT names another formatter (the tests').
"""
import hashlib
import importlib.util
import os
import signal
import subprocess
import sys

sys.dont_write_bytecode = True

import lib_state  # noqa: E402  (puts lib/ on sys.path)
import config  # noqa: E402
import gitrun  # noqa: E402
import hookio  # noqa: E402

HERE = os.path.dirname(os.path.realpath(__file__))
VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
COMMIT_VALUE_OPTS = {"-m", "-F", "-C", "-c", "-t", "--message", "--file", "--author", "--date"}
TIMEOUT = 60


def segments(command):
    """The command's simple commands as words, by the shell reader dispatch-room-gate.py has."""
    spec = importlib.util.spec_from_file_location("dispatch_room_gate", os.path.join(HERE, "dispatch-room-gate.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.segments(command) or []


def git_call(words, cwd):
    """(directory, subcommand, its arguments) for a git segment, else None."""
    i = 0
    while i < len(words) and "=" in words[i] and not words[i].startswith("-"):
        i += 1
    if i >= len(words) or os.path.basename(words[i]) != "git":
        return None
    i += 1
    while i < len(words) and words[i].startswith("-"):
        if words[i] == "-C" and i + 1 < len(words):
            cwd = os.path.join(cwd, os.path.expanduser(words[i + 1]))
        i += 2 if words[i] in VALUE_OPTS else 1
    return (cwd, words[i], words[i + 1:]) if i < len(words) else None


def names(top, *args):
    """git's -z file list, as paths relative to top."""
    return {p for p in gitrun.out("-C", top, *args, "-z").split("\0") if p.endswith(".md")}


def about_to_stage(cwd, sub, args):
    """The .md files (absolute) this `add` or `commit` stages beyond the index."""
    paths, everything, tracked, skip, literal = [], False, False, False, False
    for a in args:
        if skip:
            skip = False
        elif literal or not a.startswith("-"):
            paths.append(a)
        elif a == "--":
            literal = True
        elif sub == "add":
            everything = everything or a in ("-A", "--all")
            tracked = tracked or a in ("-u", "--update")
        else:  # commit
            if a == "--all" or (not a.startswith("--") and "a" in a.split("m")[0]):
                tracked = True
            skip = a in COMMIT_VALUE_OPTS or (not a.startswith("--") and a[-1:] in ("m", "F"))
    kinds = ["-m"] if sub == "commit" or (tracked and not everything) else ["-m", "-o", "--exclude-standard"]
    if not paths and not everything and not tracked:
        return set()
    listed = gitrun.out("-C", cwd, "ls-files", *kinds, "--full-name", "-z", "--", *(paths or [":/"]))
    top = gitrun.out("-C", cwd, "rev-parse", "--show-toplevel")
    return {os.path.join(top, p) for p in listed.split("\0") if p.endswith(".md")}


def targets(command, cwd):
    """{repo root: the files this command's git add and commit will stage}, for
    each opted-in repo the command commits in."""
    adding, committing = {}, set()
    for words in segments(command):
        if words[:1] == ["cd"] and len(words) == 2:
            cwd = os.path.join(cwd, os.path.expanduser(words[1]))
            continue
        call = git_call(words, cwd)
        if not call or call[1] not in ("add", "commit") or not os.path.isdir(call[0]):
            continue
        where, sub, args = call
        top = gitrun.out("-C", where, "rev-parse", "--show-toplevel")
        if not top or not os.path.isfile(os.path.join(top, ".mdformat.toml")):
            continue
        adding.setdefault(top, set()).update(about_to_stage(where, sub, args))
        if sub == "commit":
            committing.add(top)
    return {top: adding[top] for top in committing}


def is_state_repo(top):
    try:
        name = config.state_repo_name()
    except config.ConfigError:
        return False
    return name in gitrun.out("-C", top, "remote", "get-url", "origin")


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).digest()


def formatter(top, files):
    """Run bin/md-format on files; what went wrong, else None."""
    tool = os.environ.get("MD_FORMAT") or os.path.join(HERE, "..", "bin", "md-format")
    p = subprocess.Popen([sys.executable, tool, *files], cwd=top, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        err = p.communicate(timeout=TIMEOUT)[1]
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)  # the whole group: uv's child would go on writing
        p.communicate()
        return f"timed out after {TIMEOUT} s"
    return (err.strip()[-600:] or f"exit {p.returncode}") if p.returncode else None


def wrap(top, adding):
    """Format one repo's files; the lines to tell the agent."""
    staged = {os.path.join(top, p) for p in names(top, "diff", "--cached", "--name-only", "--diff-filter=ACMR")}
    dirty = {os.path.join(top, p) for p in names(top, "diff", "--name-only")}
    partly = sorted((staged & dirty) - adding)
    files = sorted(f for f in (staged | adding) - set(partly) if os.path.isfile(f) and not os.path.islink(f))
    said = [f"md-format: {f} is partly staged, so it was not wrapped." for f in partly]
    if not files:
        return said
    before = {f: digest(f) for f in files}
    wrong = formatter(top, files)
    if wrong:
        said.append(f"md-format: not wrapped, and CI will say so: {wrong}")
    changed = [f for f in files if digest(f) != before[f]]
    restage = [f for f in changed if f in staged and f not in dirty]
    if restage:
        added = gitrun.run("-C", top, "add", "--", *restage)
        if added.returncode:
            said.append("md-format: could not stage the wrapped files, so the commit takes them unwrapped: "
                        + added.stderr.strip()[-600:])
    if changed:
        said.append("md-format rewrapped " + ", ".join(os.path.relpath(f, top) for f in changed)
                    + f" in {top}; read a file again before editing it.")
    return said


def main():
    ev = lib_state.event()
    if ev.get("tool_name") != "Bash":
        return
    command = str((ev.get("tool_input") or {}).get("command") or "")
    cwd = str(ev.get("cwd") or "")
    if "commit" not in command or not cwd:
        return
    said = []
    for top, adding in targets(command, cwd).items():
        if not is_state_repo(top):
            said += wrap(top, adding)
    if said:
        hookio.emit(hookio.specific("PreToolUse", additionalContext="\n".join(said)))


if __name__ == "__main__":
    lib_state.run_hook("md-format", "PreToolUse", main)
