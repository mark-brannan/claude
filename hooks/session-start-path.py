#!/usr/bin/env python3
"""SessionStart: give the Bash tool the PATH a login shell has, with the gh wrapper.

In WSL the desktop app starts its server without a login shell, so its sessions
miss what the shell's startup files add (~/.local/bin, ~/.claude/bin, on a Mac
Homebrew's): `uv` is not found, and a bare `gh` posts as the user. This asks
the login shell for its PATH and writes the directories this session lacks to
CLAUDE_ENV_FILE, which Claude Code runs before each Bash command. The startup
files stay the one list of directories, but for one: whatever they say, `gh`
is the wrapper where it is installed (docs/agent-identity-spec.md).

Hooks do not read that file; lib_state gives them the wrapper itself. The PATH
the Bash tool ends up with is kept per session, for log-gh-writes.py to judge by.

Silent, unless the session's gh would still act as the user, or fail for want
of the App's secret: then one line says so. A cloud session has no wrapper to
find and is not told.

CONVENIENCE: never blocks a session, always exits 0; a crash is traced to
the state repo's metrics/hook-errors/ (lib/hooktrace.py).
"""
import os
import shlex
import subprocess
import sys

sys.dont_write_bytecode = True

MARK = "session-start-path:"  # a profile may print lines of its own


def login_path(home):
    shell = os.environ.get("SHELL") or ""
    if os.path.basename(shell) not in ("bash", "zsh"):  # both take -lc and this printf
        shell = "bash"
    env = {"HOME": home, "USER": os.environ.get("USER", ""), "SHELL": shell, "PATH": "/usr/bin:/bin"}
    try:
        out = subprocess.run([shell, "-lc", f'printf "\\n%s%s\\n" {MARK} "$PATH"'], env=env, timeout=3,
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace").stdout
        line = next((ln for ln in out.splitlines() if ln.startswith(MARK)), None)
        if line is None:  # the profile exec'd another shell or died before printf
            raise RuntimeError(f"{shell} -l printed no PATH")
    except (OSError, RuntimeError, subprocess.SubprocessError) as e:
        import lib_state
        lib_state.trace_failure("session-start-path", "SessionStart", e, stage="login-path")
        return []  # traced; a broken profile must not cost the session its gh
    return line[len(MARK):].split(":")


def missing(login, have):
    """The login shell's directories that `have` lacks, as (first, last): those it
    puts ahead of every directory the two share, and the rest, each in its order.
    A directory between two shared ones joins `last`, so it lands after every
    shared directory rather than between them."""
    login = list(dict.fromkeys(login))
    shared = next((i for i, d in enumerate(login) if d in have), len(login))
    first, last = ([d for d in part if d and d not in have and os.path.isdir(d)]
                   for part in (login[:shared], login[shared:]))
    return first, last


def env_lines(path):
    """(lines for CLAUDE_ENV_FILE, the PATH they make of `path`)."""
    import ghwho  # lib/, on sys.path once lib_state is in
    first, last = missing(login_path(os.path.expanduser("~")), path.split(":"))
    # Each line tests PATH first: the hook runs again on resume and compact.
    # Reversed, so the login shell's order survives prepending.
    lines = [f'case ":$PATH:" in *:{d}:*) ;; *) export PATH={d}:"$PATH" ;; esac'
             for d in map(shlex.quote, reversed(first))]
    lines += [f'case ":$PATH:" in *:{d}:*) ;; *) export PATH="$PATH":{d} ;; esac'
              for d in map(shlex.quote, last)]
    made = ":".join([*first, path, *last])
    routed = ghwho.with_wrapper(made)
    if routed != made:
        d = shlex.quote(ghwho.wrapper_dir())
        lines.append(f'case "$PATH" in {d}:*) ;; *) export PATH={d}:"$PATH" ;; esac')
    return lines, routed


def main():
    import lib_state
    import ghwho
    from status import OK
    path = ghwho.HANDED
    env_file = os.environ.get("CLAUDE_ENV_FILE")
    if env_file:
        lines, path = env_lines(path)
        if lines:
            with open(env_file, "a", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
    sid = lib_state.event().get("session_id")
    if sid:
        ghwho.record_bash_path(str(sid), path)  # for log-gh-writes.py
    if os.environ.get("CLAUDE_CODE_REMOTE") == "true":
        return
    status, why = ghwho.gh_row({**os.environ, "PATH": path})
    if status != OK:
        import hookio
        text = f"GitHub identity: in this session {why}"
        hookio.emit(hookio.context("SessionStart", text, system=text), ascii=False)


if __name__ == "__main__":
    import lib_state  # beside this file
    lib_state.run_hook("session-start-path", "SessionStart", main)
