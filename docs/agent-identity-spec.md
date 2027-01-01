# Who an agent is on GitHub

**Nothing an agent does on GitHub is authored by the user, except what this page
lists. If the agent App can't be used, the call fails.** Only the user adds an
exception.

Before this page, agents' calls often ran as the user. An older PR, review or
comment under the user's login may be an agent's, so it is not by itself
evidence of what the user said or ruled.

This holds whatever started the session and whatever it inherited. How calls are
routed is in RUNBOOK "Act on GitHub as the agent App"; where that or the code
disagrees with this page, this page is the intent.

## Exceptions

| Runs as the user | Why |
| -- | -- |
| `gh pr merge` | a merge by hand is the user's |
| `git push` | the App can't write code |
| `@mergifyio` comments from `pr-label-audit` | Mergify refuses the App |
| one command the user approves when asked | the App can't do it |

`gh auth` and `gh api user` also use the user's login. They ask about it and
author nothing.

## Requirements

| # | In a session, given | An agent's call |
| -- | -- | -- |
| 1 | nothing unusual | runs as the App |
| 2 | a token of the user's, or `AGENT_BOT_OFF`, inherited from the environment | runs as the App |
| 3 | no App secret on the machine, or no token from it | fails |
| 4 | a new environment variable that `bin/gh` reads | is tested here before it ships |
| 5 | a tool in this repo that asks to run as the user | is listed under Exceptions |
| 6 | calls that ran as the user anyway | are counted, and the next session start says so |
| 7 | `AGENT_BOT_OFF=$$` on one command | asks the user first; with no yes, it doesn't run |

`bin/gh.identity.test.py` proves 1 to 5 and 7, and
`hooks/session-start-github-limits.test.py` proves 6.

## What this does not see

- The tests cover `gh` through `bin/gh`. The real `gh` by its path finds no
  login in a session and fails. Three calls still break the rule unseen: `curl`
  with the user's token, a program that reads the user's token file itself, and
  the real `gh` in a session that inherited the user's `GH_TOKEN`.
- The count sees `gh` typed in a session, not `gh` run by a script there. It
  leaves out `gh api` REST calls, which the log can't tell from `gh api user`,
  and includes a command the user approved.
- The question is asked of a command typed in a session. A script that sets
  `AGENT_BOT_OFF` itself isn't asked, which is why requirement 5 lists them.
- The count doesn't cover the GitHub MCP server.
  `bin/github-mcp-headers.test.sh` proves it gets only the App's token.
