#!/usr/bin/env python3
"""SessionStart: give the Bash tool the PATH a login shell has.

The desktop app starts its server without a login shell, so sessions under it
miss the home directories the login shell's files add (~/.local/bin, ~/.claude/bin):
`uv` is not found, and a bare `gh` skips the wrapper. This asks a login shell
for its PATH and writes the home directories this session lacks to
CLAUDE_ENV_FILE, which Claude Code runs before each Bash command. The files
the login shell reads stay the one list of directories.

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
    shell = os.environ.get("SHELL") or "bash"
    env = {"HOME": home, "USER": os.environ.get("USER", ""), "SHELL": shell, "PATH": "/usr/bin:/bin"}
    out = subprocess.run([shell, "-lc", f'printf "\\n%s%s\\n" {MARK} "$PATH"'], env=env, timeout=4,
                         stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout
    return next((ln[len(MARK):] for ln in out.splitlines() if ln.startswith(MARK)), "").split(":")


def missing(login, have, home):
    """The login shell's directories under home that `have` lacks, in its order."""
    return [d for d in dict.fromkeys(login)
            if d.startswith(home + "/") and d not in have and os.path.isdir(d)]


def main():
    env_file = os.environ.get("CLAUDE_ENV_FILE")
    if not env_file:
        return
    home = os.path.expanduser("~")
    dirs = missing(login_path(home), os.environ.get("PATH", "").split(":"), home)
    if not dirs:
        return
    # Each line tests PATH first: the hook runs again on resume and compact.
    # Last directory first, so the login shell's order survives prepending.
    with open(env_file, "a", encoding="utf-8") as f:
        for d in map(shlex.quote, reversed(dirs)):
            f.write(f'case ":$PATH:" in *:{d}:*) ;; *) export PATH={d}:"$PATH" ;; esac\n')


if __name__ == "__main__":
    import lib_state  # beside this file
    lib_state.run_hook("session-start-path", "SessionStart", main)
