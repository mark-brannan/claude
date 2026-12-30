#!/usr/bin/env python3
"""PreToolUse on Bash: before a `git commit`, wrap the Markdown that commit
takes, with bin/md-format, in a repo that has .mdformat.toml. Where that repo
also has bin/settings-order, a settings.json at its root that the commit takes
is put in the one key order the same way.

At commit and not after each edit: a rewrap moves line breaks, so the agent's
next Edit, quoting what it just wrote, no longer matches the file.

Which files: the staged .md, plus those a `git add` or `commit -a` in the same
command is about to stage. A staged file is staged again once wrapped; one that
also holds unstaged changes is left alone and named, since staging it would
take them too. The state repo is never touched.

Never denies or allows: it says what it wrapped, or why it could not, as
additionalContext. A command it cannot follow (a "$DIR", a quote left open) is
said too. Fails open. A commit made some other way, or a file the same command
is yet to write, is the CI job's.
MD_FORMAT names another formatter (the tests').
"""
import hashlib
import importlib.util
import os
import re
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
# A heredoc from its opener to its delimiter line; group 3 is the rest of the opener's line.
HEREDOC = re.compile(r"""(?<!<)<<-?[ \t]*(['"]?)(\w+)\1([^\n]*)\n(?:.*?\n)??[ \t]*\2(?=\n|$)""", re.S)
GIT_COMMIT = re.compile(r"\bgit\b[^\n;&|]*\bcommit\b")


def segments(command):
    """The command's simple commands as words, by the shell reader
    dispatch-room-gate.py has; None when it will not tokenise. Heredoc bodies
    go first: an apostrophe in a commit message would read as an open quote."""
    spec = importlib.util.spec_from_file_location("dispatch_room_gate", os.path.join(HERE, "dispatch-room-gate.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.segments(HEREDOC.sub(r"\3", command))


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


def takes(path):
    """Is this file, relative to its repo's root, one a formatter here writes?"""
    return path.endswith(".md") or path == "settings.json"


def names(top, *args):
    """git's -z file list, as paths relative to top."""
    return {p for p in gitrun.out("-C", top, *args, "-z").split("\0") if takes(p)}


def about_to_stage(cwd, sub, args):
    """The files to format (absolute) this `add` or `commit` stages beyond the index;
    None when a path is a shell variable and there is a changed one it could name."""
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
    unknown = any("$" in p for p in paths)
    where = paths if paths and not unknown else [":/"]
    listed = gitrun.out("-C", cwd, "ls-files", *kinds, "--full-name", "-z", "--", *where)
    top = gitrun.out("-C", cwd, "rev-parse", "--show-toplevel")
    opted = os.path.isfile(os.path.join(top, "bin", "settings-order"))
    files = {os.path.join(top, p) for p in listed.split("\0") if takes(p) and (opted or p != "settings.json")}
    return None if unknown and files else files


def opted_in(where):
    """The root of the repo at where if its Markdown is to be wrapped, else ""."""
    top = gitrun.out("-C", where, "rev-parse", "--show-toplevel")
    return top if top and os.path.isfile(os.path.join(top, ".mdformat.toml")) and not is_state_repo(top) else ""


def targets(command, cwd):
    """({repo root: the files this command's git add and commit will stage} for
    each opted-in repo it commits in, whether some of it could not be followed).
    With the directory unknown, the repo at the event's cwd stands for it."""
    adding, committing, vague, lost, start = {}, set(), set(), False, cwd
    parsed = segments(command)
    if parsed is None:
        return {}, bool(GIT_COMMIT.search(command) and opted_in(start))
    for words in parsed:
        if words[:1] == ["cd"] and len(words) == 2:
            cwd = os.path.join(cwd, os.path.expanduser(words[1]))
            continue
        call = git_call(words, cwd)
        if not call or call[1] not in ("add", "commit"):
            continue
        where, sub, args = call
        if not os.path.isdir(where):  # "$DIR", or a folder this command is yet to make
            lost = lost or (sub == "commit" and bool(opted_in(start)))
            continue
        top = opted_in(where)
        if not top:
            continue
        files = about_to_stage(where, sub, args)
        if files is None:
            vague.add(top)
        adding.setdefault(top, set()).update(files or ())
        if sub == "commit":
            committing.add(top)
    return {top: adding[top] for top in committing}, lost or bool(vague & committing)


def is_state_repo(top):
    try:
        name = config.state_repo_name()
    except config.ConfigError:
        return False
    return name in gitrun.out("-C", top, "remote", "get-url", "origin")


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).digest()


def formatter(tool, top, files):
    """Run a formatter on files; what went wrong, else None."""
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
    settings = os.path.join(top, "settings.json")
    if not os.path.isfile(os.path.join(top, "bin", "settings-order")):
        staged, dirty, adding = staged - {settings}, dirty - {settings}, adding - {settings}
    partly = sorted((staged & dirty) - adding)
    files = sorted(f for f in (staged | adding) - set(partly) if os.path.isfile(f) and not os.path.islink(f))
    said = [f"settings-order: {f} is partly staged, so it was not reordered." if f == settings
            else f"md-format: {f} is partly staged, so it was not wrapped." for f in partly]
    if not files:
        return said
    before = {f: digest(f) for f in files}
    markdown = [f for f in files if f != settings]
    md_tool = os.environ.get("MD_FORMAT") or os.path.join(HERE, "..", "bin", "md-format")
    for name, tool, mine in (("md-format", md_tool, markdown),
                             ("settings-order", os.path.join(HERE, "..", "bin", "settings-order"),
                              [f for f in files if f == settings])):
        wrong = formatter(tool, top, mine) if mine else None
        if wrong:
            said.append(f"{name}: not {'wrapped' if name == 'md-format' else 'reordered'}, and CI will say so: {wrong}")
    changed = [f for f in files if digest(f) != before[f]]
    restage = [f for f in changed if f in staged and f not in dirty]
    if restage:
        added = gitrun.run("-C", top, "add", "--", *restage)
        if added.returncode:
            said.append("md-format: could not stage the formatted files, so the commit takes them as they were: "
                        + added.stderr.strip()[-600:])
    rewrapped = [os.path.relpath(f, top) for f in changed if f != settings]
    if rewrapped:
        said.append("md-format rewrapped " + ", ".join(rewrapped) + f" in {top}; read a file again before editing it.")
    if settings in changed:
        said.append(f"settings-order reordered settings.json in {top}; read it again before editing it.")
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
    commits, unclear = targets(command, cwd)
    for top, adding in commits.items():
        said += wrap(top, adding)
    if unclear:
        said.append("md-format: could not tell from the command all that this commit takes. Markdown not named "
                    "here was not wrapped, and CI will say so: run ~/.claude/bin/md-format <files> on it.")
    if said:
        hookio.emit(hookio.specific("PreToolUse", additionalContext="\n".join(said)))


if __name__ == "__main__":
    lib_state.run_hook("md-format", "PreToolUse", main)
