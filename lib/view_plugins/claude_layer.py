"""view-server plugin shipped with this layer: the files sessions link to, served on localhost.

Allowed: the state repo, any repo's session worktrees (``<repo>/.claude/worktrees/``) and the session
scratch folders. Never ``.git`` or a ``.env`` file. Everything else in $HOME stays unserved.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import state  # noqa: E402

HOME = Path.home().resolve()


def roots() -> list[Path]:
    found = [Path(os.environ.get("CLAUDE_CODE_TMPDIR") or HOME / ".local/state/claude-tmpdir")]
    repo = state.state_repo()
    if repo:
        found.append(Path(repo))
    return [r.resolve() for r in found]


def _in_worktree(path: Path) -> bool:
    parts = path.parts
    return any(parts[i:i + 2] == (".claude", "worktrees") and len(parts) > i + 2 for i in range(len(parts)))


def allows(path: Path) -> bool:
    if any(p.lower() == ".git" for p in path.parts) or path.name.lower().startswith(".env"):  # Mac disks ignore case
        return False
    if HOME not in path.parents:
        return False
    return _in_worktree(path) or any(path == r or r in path.parents for r in roots())


def page(path: Path) -> bytes | None:
    return None


def home() -> Path | None:
    repo = state.state_repo()
    return Path(repo) if repo else None
