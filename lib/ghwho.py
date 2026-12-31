"""Whose gh runs: the layer's wrapper (bin/gh, which acts as the agent App) or a
bare gh (the user's own login). docs/agent-identity-spec.md is the intent.
Hooks call route() through lib_state, or directly where they do without it.
Stdlib only.
"""
import os
import re
import shutil
import time

from status import FAIL, OK

HANDED = os.environ.get("PATH", "")  # the PATH this process was given, before route()
KEEP_SECS = 30 * 86400  # a session's record; resuming the session writes it again


def wrapper_dir():
    return os.path.join(os.path.expanduser("~"), ".claude", "bin")


def is_wrapper(exe, exists=os.path.exists):
    """True when exe, links followed, sits beside gh-agent, as the wrapper does."""
    return bool(exe) and exists(os.path.join(os.path.dirname(os.path.realpath(exe)), "gh-agent"))


def first_gh(path):
    found = (os.path.join(d, "gh") for d in path.split(os.pathsep) if d)
    return next((c for c in found if os.path.isfile(c) and os.access(c, os.X_OK)), None)


def with_wrapper(path):
    """path, with the wrapper's directory put first when its first gh is another
    one. Unchanged where the wrapper is not installed (a cloud session)."""
    d = wrapper_dir()
    if is_wrapper(first_gh(path)) or not is_wrapper(first_gh(d)):
        return path
    return os.pathsep.join([d, path]) if path else d


def route():
    """In a session, make this process's gh, and that of whatever it starts, the
    wrapper. A hook runs with the PATH the app was started with, which may lack it."""
    if os.environ.get("CLAUDECODE") == "1":
        os.environ["PATH"] = with_wrapper(os.environ.get("PATH", ""))


def _record(sid):
    return os.path.join(os.path.expanduser("~"), ".cache", "claude-session-path", re.sub(r"[^\w-]", "_", sid))


def record_bash_path(sid, path):
    """Keep the PATH the session's Bash tool has, which no later hook is handed."""
    dst = _record(sid)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "w", encoding="utf-8") as f:
        f.write(path)
    for e in os.scandir(os.path.dirname(dst)):
        try:
            if e.stat().st_mtime < time.time() - KEEP_SECS:
                os.unlink(e.path)
        except OSError:
            pass  # another session start removed it first


def bash_path(sid):
    """The recorded PATH of the session's Bash tool, else the one hooks are handed."""
    try:
        with open(_record(sid), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return HANDED


def gh_row(env=None, which=shutil.which, exists=os.path.exists):
    """Whose gh an agent runs, as a (status, text) row. RUNBOOK "Act on GitHub as the agent App".
    Judged only in a session, whose PATH is the one agents get; elsewhere (cron, a terminal)
    the PATH differs and says nothing about them."""
    env = os.environ if env is None else env
    if env.get("CLAUDECODE") != "1":
        return (OK, "not in a session; run inside one to judge")
    found = which("gh", path=env.get("PATH", ""))
    if not found:
        return (FAIL, "no gh on PATH")
    if not is_wrapper(found, exists):
        return (FAIL, "%s is the first gh on PATH, not ~/.claude/bin/gh: agents post as you; put ~/.claude/bin first on PATH, relaunch the app" % found)
    secrets = env.get("AGENT_BOT_SECRETS") or os.path.expanduser("~/.config/secrets/agent-bot.env")
    if not exists(secrets):
        return (FAIL, "router first, but no App secret at %s: agents' gh calls fail" % secrets)
    return (OK, "router first: agents post as the App")
