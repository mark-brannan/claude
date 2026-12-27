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

`gh auth` and `gh api user` also use the user's login. They ask about it and
author nothing.

## Requirements

| # | In a session, given | An agent's call |
| -- | -- | -- |
| 1 | nothing unusual | runs as the App |
| 2 | a token of the user's in the environment | runs as the App |
| 3 | the App's token can't be obtained | fails |
| 4 | a new environment variable that `bin/gh` reads | is tested here before it ships |
| 5 | a tool in this repo that asks to run as the user | is listed under Exceptions |
| 6 | calls that ran as the user anyway | are counted, and the next session start says so |

`bin/gh.identity.test.py` proves 1 to 5 and
`hooks/session-start-github-limits.test.py` proves 6.

## Not built yet

In both cases the call still runs as the user, against the rule above. The test
holds them as known gaps.

- **No App secret on the machine:** the call should fail.
- **`AGENT_BOT_OFF=1` inherited by a whole session:** it should change nothing.

## What this does not see

- The tests cover `gh` through `bin/gh`. A call that goes round it (the real
  `gh` by its path, `curl` with the user's token) breaks the rule unseen.
- The count sees `gh` typed in a session, not `gh` run by a script there. It
  leaves out `gh api` REST calls, which the log can't tell from `gh api user`.
- The GitHub MCP server (`bin/github-mcp-headers`) is covered by neither the
  tests nor the count.
