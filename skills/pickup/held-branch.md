# A branch another worktree holds

If git refuses because the branch is checked out in another worktree, that
worktree holds it — but a holder is not always alive. A finished sub-agent
keeps its worktree and branch; a desktop tab left open holds its branch for
hours doing nothing. Check without entering the worktree, from the holder's
worktree path. The verdict counts a running process in it that no session file
owns (a sub-agent has none), as live; `~/.claude/sessions/<pid>.json` whose
`cwd` is the worktree carries a session's `name`, and with no such file the
holder is a sub-agent: name it so, pid none. Read the verdict (grace 0 for an interactive
pickup; `branch_brief`'s `worktrees:` line gives the same) and the stamp, read
off the card by its link, since `read -C .` reads your own fork's branch:

```
python3 ~/.claude/lib/state.py liveness <holder worktree path>   # dead | live | parked | waiting
~/.claude/hooks/claim-stamp.py read <the PR or issue link the item names>
```

A stamp from another session means another machine holds it: **live**.

**Dead** or **parked** — the holder is free. Leave its worktree alone and work
on a local branch off the remote, pushing with
`git push --force-with-lease origin HEAD:<the branch>` (a plain `git push`
would create a remote branch named for the local one):

```
git checkout -B <short-name> origin/<the branch>
```

Check what the holder has not pushed, from outside its checkout:
`git -C <holder worktree> log origin/<the branch>..HEAD --oneline`. Absorb
it: cherry-pick those commits onto your own signed branch before you push,
and report it in the line below. A refused lease means someone
else pushed, possibly the holder waking up: §6's stop rule applies. A
cherry-pick that conflicts is a stop: abort it, push nothing, report.

Once the push lands, tell the holder, so its next prompt shows the takeover
(a dead holder is skipped; the link is the PR, and moves its card claim to
this session):

```
python3 ~/.claude/lib/sidlive.py tell <holder worktree path> "branch <the branch>" <the PR link>
```

**Live** — it is working, which narrows the work; it does not end it. Do
every step that needs no push, from the same local branch. Reply to and
resolve the threads that need no change, read the failing checks, merge the
base in locally if it conflicts and report it. Do not push. Re-check
before stopping: a holder gone idle meanwhile is parked,
and the push proceeds as above.

**Waiting** — the holder is at a permission prompt, not idle. Tell
the user at once, naming the session, and push nothing until it is answered.

The report names what was checked, never "another session":

```
Branch <branch> is held by your session "<name>" (worktree <path>).
Verdict <dead | live | parked | waiting> (<pid, or none>). Absorbed <n> unpushed commits.
```

