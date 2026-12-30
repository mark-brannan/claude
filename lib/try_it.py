"""The Try it block: the one paste that serves a PR's head on the user's
machine, for any repo whose .github/show-dont-tell.yml sets `serve:`.

The shared show-dont-tell check (mark-brannan/.github,
.github/scripts/show-dont-tell.mjs) is green only on this exact line under a
"Try it" heading, so line and block here are copies of its tryItLine and
tryItBlock. Each side's test pins its own literal; a drift shows as a red
check whose comment quotes the wanted block. Used by bin/try-it, which writes
the block, and hooks/demo-line-gate.py, which refuses any other demo line in
chat. Stdlib only.
"""
import re
import subprocess
from pathlib import Path

CONFIG = ".github/show-dont-tell.yml"


def parse_config(text):
    """checkout:, install:, serve: as show-dont-tell.mjs's parseConfig reads
    them: comments and one layer of quotes stripped, nothing else YAML."""
    out = {}
    for raw in text.splitlines():
        line = re.sub(r"(^|\s)#.*$", "", raw).rstrip()
        m = re.match(r"^(checkout|install|serve):\s*(.*)$", line)
        if m:
            out[m.group(1)] = re.sub(r"^([\"'])(.*)\1$", r"\2", m.group(2).strip())
    return out


def _git(cwd, *args):
    try:
        return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True,
                              text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def origin_name(cwd):
    """The GitHub repository's name, as the CI check reads it from REPO; the
    clone's directory name can differ (~/.claude is mark-brannan/claude)."""
    url = _git(cwd, "remote", "get-url", "origin").rstrip("/")
    name = re.sub(r"\.git$", "", re.split(r"[/:]", url)[-1]) if url else ""
    return name or Path(_git(cwd, "rev-parse", "--show-toplevel") or cwd).name


def checkout_of(cfg, cwd):
    """checkout: as set, else ~/<origin repo name>, as the CI check defaults it."""
    return cfg.get("checkout") or f"~/{origin_name(cwd)}"


def port(pr):
    return 10000 + int(pr)


def worktree(pr, checkout):
    return f"{checkout}/.claude/worktrees/pr-{pr}"


def try_it_line(pr, checkout, install, serve):
    """Fetch the PR head onto refs/pr/N (never a branch, so a second paste
    cannot hit a checked-out branch), add or move a detached worktree,
    install, serve on 10000 + N; one line, so a client that runs one line
    runs all of it."""
    wt = worktree(pr, checkout)
    parts = [
        f"git -C {checkout} fetch origin +pull/{pr}/head:refs/pr/{pr}",
        f"{{ [ -d {wt} ] || git -C {checkout} worktree add --detach {wt} refs/pr/{pr}; }}",
        f"git -C {wt} checkout -q --detach refs/pr/{pr}",
        f"cd {wt}",
        install,
        serve.replace("{port}", str(port(pr))),
    ]
    return " && ".join(p for p in parts if p)


def try_it_block(pr, head, checkout, install, serve):
    """The markdown section the PR body carries, ending in a newline."""
    wt = worktree(pr, checkout)
    return "\n".join([
        "## Try it",
        "",
        "```bash",
        try_it_line(pr, checkout, install, serve),
        "```",
        "",
        f"Serves PR #{pr} (head {str(head)[:7]} when this was written) on http://localhost:{port(pr)} from",
        "its own worktree. Paste again after a push to the PR: it fetches and moves the",
        f"worktree. Remove: `git -C {checkout} worktree remove --force {wt}`",
        "",
    ])


_HEADING = re.compile(r"^(#{1,6})\s*Try it\b.*$", re.M)


_FOLD_END = re.compile(r"^\s*</details>\s*$", re.I)


def fold_end(lines):
    """The line of the body's last `</details>` that closes a fold, or None;
    one inside a code fence is text."""
    end, fence = None, False
    for k, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fence = not fence
        elif not fence and _FOLD_END.match(line):
            end = k
    return end


def set_section(body, block):
    """body with its Try it section replaced by block, or block added: at the
    end of the body's last `<details>`, where what agents need sits folded
    (rules/code.md, "PR ownership"), else before a trailing attribution line
    (one opening with the robot emoji) or at the end. A section runs to the
    next heading of its level or higher, to the end of its fold, or to a
    `Head:` or attribution line; a fence inside it does not end it."""
    body = (body or "").replace("\r\n", "\n")
    m = _HEADING.search(body)
    if m:
        level, end, fence = len(m.group(1)), len(body), False
        pos = m.end() + 1
        for line in body[pos:].split("\n"):
            if line.lstrip().startswith("```"):
                fence = not fence
            h = re.match(r"^(#{1,6})\s", line)
            if not fence and (line.startswith("\U0001f916") or line.startswith("Head: ") or _FOLD_END.match(line)
                              or (h and len(h.group(1)) <= level)):
                end = pos
                break
            pos += len(line) + 1
        rest = body[end:] if end < len(body) else ""
        return body[:m.start()] + block + ("\n" + rest if rest else "")
    lines = body.rstrip("\n").split("\n")
    end = fold_end(lines)
    if end is not None:
        return ("\n".join(lines[:end]).rstrip("\n") + "\n\n" + block + "\n"
                + "\n".join(lines[end:]) + "\n")
    tail = []
    if lines and lines[-1].startswith("\U0001f916"):
        tail = [lines.pop()]
    head = "\n".join(lines).rstrip("\n")
    out = (head + "\n\n" if head else "") + block
    return out + ("\n" + tail[0] + "\n" if tail else "")
