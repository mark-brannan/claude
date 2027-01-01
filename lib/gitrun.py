"""Run git from the Python tools and hooks. Imported, never run directly;
stdlib only.

The one home for this helper (dotfiles#517): every Python tool and hook
that runs git goes through it, bar the few that cannot: a runner that must
kill a process group on timeout, a deadline shared with gh calls, a test's
injected runner, and a script run where lib/ is not beside it (one piped to
`python3 -`, or a standalone start-up tool with no lib/ on its path).
Output is captured as UTF-8 text and never reaches the caller's terminal; a
byte that is not UTF-8 is replaced by default, or kept losslessly with
errors="surrogateescape" (for paths). Text mode also turns \\r\\n and a lone
\\r into \\n; exact() keeps every byte, for a caller that writes git's output
back out verbatim.
"""
import re
import subprocess

TIMEOUT = 124  # returncode when git ran past its timeout, as timeout(1) reports
MISSING = 127  # returncode when git could not be started, as a shell reports
# Git-dir markers of an operation stopped part-way, each with the git verb
# that owns it (`git <verb> --abort` clears it); a rebase first, as it can
# leave the others behind it.
IN_PROGRESS = (("rebase-merge", "rebase"), ("rebase-apply", "rebase"), ("MERGE_HEAD", "merge"),
               ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert"))


def run(*args, cwd=None, timeout=None, check=False, env=None, input=None, errors="replace",
        binary=False):
    """git with args, as a CompletedProcess. A timeout or a missing git comes
    back as returncode 124 or 127 rather than an exception. With check, any
    non-zero exit raises CalledProcessError instead. env replaces the child's
    environment, input is fed to its stdin (else stdin is /dev/null), errors is
    how undecodable bytes are handled ("replace" or "surrogateescape"). binary
    hands stdout and stderr back as bytes, untouched, and takes input as bytes."""
    text = {} if binary else {"encoding": "utf-8", "errors": errors}

    def said(msg):
        return msg.encode() if binary else msg
    try:
        # No input: stdin is /dev/null, so git never reads a hook's event pipe.
        stdin = {"stdin": subprocess.DEVNULL} if input is None else {"input": input}
        p = subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                           timeout=timeout, env=env, **stdin, **text)
    except subprocess.TimeoutExpired as e:
        p = subprocess.CompletedProcess(e.cmd, TIMEOUT, said(""), said(f"git timed out after {timeout}s"))
    except OSError as e:
        p = subprocess.CompletedProcess(["git", *args], MISSING, said(""), said(str(e)))
    if check and p.returncode:
        raise subprocess.CalledProcessError(p.returncode, p.args, p.stdout, p.stderr)
    return p


def ok(*args, **kw):
    """True when git exits 0."""
    return run(*args, **kw).returncode == 0


def out(*args, **kw):
    """git's stdout, stripped; whatever it printed, even on failure."""
    return run(*args, **kw).stdout.strip()


def slug(url, github=False):
    """owner/repo from a remote's URL, case kept, or "" when it names none;
    with github, only a github.com URL counts."""
    host = r"github\.com" if github else ""
    m = re.search(host + r"[:/]([^/:]+/[^/]+?)(?:\.git)?/?$", url.strip())
    return m[1] if m else ""


def exact(*args, **kw):
    """run, with stdout and stderr decoded byte for byte: UTF-8 with
    surrogateescape and no newline translation, so text written back out
    with errors="surrogateescape" is exactly what git printed."""
    p = run(*args, binary=True, **kw)
    p.stdout = p.stdout.decode("utf-8", "surrogateescape")
    p.stderr = p.stderr.decode("utf-8", "surrogateescape")
    return p
