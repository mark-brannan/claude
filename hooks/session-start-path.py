#!/usr/bin/env python3
"""SessionStart: give the Bash tool the PATH a login shell has.

In WSL the desktop app starts its server without a login shell, so sessions under it
miss what the shell's startup files add (~/.local/bin, ~/.claude/bin, on a Mac
Homebrew's): `uv` is not found, and a bare `gh` skips the wrapper. This asks
the user's login shell for its PATH and writes the directories this session
lacks to CLAUDE_ENV_FILE, which Claude Code runs before each Bash command. The
startup files stay the one list of directories.

Hooks do not read that file: theirs is still the app's PATH. It is kept in
CLAUDE_APP_PATH, for `self-check` to judge the gh that hooks run.

Silent. Writes nothing when none is missing, or with no CLAUDE_ENV_FILE.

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
    out = subprocess.run([shell, "-lc", f'printf "\\n%s%s\\n" {MARK} "$PATH"'], env=env, timeout=4,
                         stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout
    line = next((ln for ln in out.splitlines() if ln.startswith(MARK)), None)
    if line is None:  # the profile exec'd another shell or died before printf: traced, not silent
        raise RuntimeError(f"{shell} -l printed no PATH")
    return line[len(MARK):].split(":")


def missing(login, have):
    """The login shell's directories that `have` lacks, as (first, last): those it
    puts ahead of every directory the two share, and the rest, each in its order.
    A directory between two shared ones joins `last`, so it lands after every
    shared directory rather than between them."""
    login = list(dict.fromkeys(login))
    shared = next((i for i, d in enumerate(login) if d in have), len(login))
    first, last = ([d for d in part if d not in have and os.path.isdir(d)]
                   for part in (login[:shared], login[shared:]))
    return first, last


def main():
    env_file = os.environ.get("CLAUDE_ENV_FILE")
    if not env_file:
        return
    path = os.environ.get("PATH", "")
    first, last = missing(login_path(os.path.expanduser("~")), path.split(":"))
    if not first and not last:
        return
    # Each line tests PATH first: the hook runs again on resume and compact.
    # Reversed, so the login shell's order survives prepending.
    lines = [f"export CLAUDE_APP_PATH={shlex.quote(path)}"]
    lines += [f'case ":$PATH:" in *:{d}:*) ;; *) export PATH={d}:"$PATH" ;; esac'
              for d in map(shlex.quote, reversed(first))]
    lines += [f'case ":$PATH:" in *:{d}:*) ;; *) export PATH="$PATH":{d} ;; esac'
              for d in map(shlex.quote, last)]
    with open(env_file, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    import lib_state  # beside this file
    lib_state.run_hook("session-start-path", "SessionStart", main)
