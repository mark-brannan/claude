# Metrics dashboard: what each number means

Status: **skeleton, unruled.** The definitions below were lifted from what
`bin/metrics-db` and `bin/metrics-dashboard` compute on 2026-10-09; they
describe today's behaviour and are the starting text to rule on, not rulings.
The "Question" column is the drafter's guess at why each figure exists. Where
this doc and the code disagree once it is ruled, the doc is the intent and the
code is the work to do.

This is the one place the dashboard's metrics are defined. Code comments and
READMEs say where things are and how to view them; they do not define.

## Terms

| Term | Definition today |
| -- | -- |
| Typed prompt | A user record a human typed, not a tag, relay or headless opening. Slash commands count. |
| Pasted | Text inside `<pasted_content>` blocks. Counted apart; pasting is not typing. |
| Touch | One typed prompt. |
| Typed-prompt series | One row per typed prompt: transcript, session, time and counts; same scan as the typing totals. |
| Headless session | A session with zero typed prompts. |
| Sitting | Radar minutes you were there 30 s or more, joined across gaps up to 5 min. Under 5 min: counted, not drawn. |
| Desk day | 8am to 8am Pacific, so a late night stays whole. |
| Keys | Key presses ActivityWatch counted, in every app on every computer that exports them; none from session logs. |
| Incomplete keys | A sitting in which three or more prompts were sent and no computer recorded a key near them. Shown as +?. |
| Game time | Minutes with a game in front for 30 seconds or more. Counted in every total and drawn in its own colour. |
| Friction | Friction events in the session logs, less the retracted ones. |
| Keyboard hours | Sum of each session's `human_seconds` (Stop hook): the pause before each queued prompt, two minutes at most. |
| Agent hours | Sum of each session's `agent_seconds`, as recorded by the Stop hook. |
| Day of a session | The UTC date of its `started_at`. |
| Day of a typed prompt | The date of the first typed prompt in its transcript; a transcript is never split across days. |
| Week | Monday to Sunday, from the date part of the timestamp. |
| Project | The repo's `project-*` GitHub topic with the prefix removed; `other` if none. |
| Open card | A board card whose latest status is not `done` or `closed`. |
| API-equivalent $ | The Stop hook's estimate of a session's cost at API list price, pricing its four token counts per model. A weight for comparing sessions, models and weeks, not a bill. A sub-agent's spend lands on its own model. |
| Cold context | Context tokens written to the cache instead of re-read from it. A write is priced far above a re-read; a gap past the cache window makes the next turn cold for the whole context. |
| Context tokens | Cache-read + cache-creation + uncached input tokens. |
| Present | Seconds ActivityWatch's afk watcher did not call away, on any host that exports input. |
| At desk | Seconds the desk radar's Home Assistant sensor read "on". Unknown or unavailable is no data. |
| Fixer-answered thread | A review thread holding a reply signed `claude-fixer` from the fixer's own login. Counted once, by the last such reply, on that reply's UTC day. |
| Thread not finished | A fixer-answered thread whose last such reply opens `Left for the author:`, `Not taken by the fixer:` or `Not landed yet:`, or opens `Deferred:` on a thread still open when its pull request was last read. A fixer failure. |
| Thread deferred | A resolved one whose last such reply opens `Deferred:`. Never counted as finished or as a failure. |
| Standard repo | A repo on the vended-repos list, the one the shared files are sent to. |
| Program file | A tracked file in a programming, shell, query or style language, by extension, or by its `#!` line when it has none. Data, configuration, workflows and images are not counted. |
| Test file | A program file under a tests directory or named as a test, and every Gherkin `.feature` file. |
| Code file | A program file that is not a test file. |
| Generated file | A file under a `generated`, `dist`, `build` or `vendor` directory, or whose first five lines say it is generated and not to be edited. Left out of every count but its own. |
| Code lines | Lines of program files that are not test files, neither blank nor comment. |
| Comment lines | Lines of the same files holding only a comment or a docstring. |
| Test lines | Lines of test files that are not blank. |
| Markdown lines | Lines of `.md` files that are not blank. |
| Blank lines | Blank lines of all the files counted above. |
| Lines added | Lines at the end of the window minus lines at its start, so moved or rewritten lines count nothing and a cleanup goes below zero. |
| Copy-paste share | Percentage of non-blank lines in a run of six such lines seen more than once in the repo, spaces collapsed. |

## Windows

Daily series cover the last 56 days (`--days`, minimum 14). Weekly series cover
the whole record. Every tile compares the last 7 days with the 7 before; a
figure from the radar is compared only with a week the radar knew 80% of.
Open-work tiles compare today with 7 days ago. Repo figures read `main` as it
stood at the end of each week for weekly series, and as it stands now for the
current week. Tiles and tables count back from now: 7 and 28 days means `main`
as it stood exactly that long ago. "Code lines added" compares the last 7 days
with the 7 before, like other tiles; the copy-paste and largest-file tiles
compare today with 7 days ago.

## Overview

The page opens on one card per aim, each the last 7 days against the 7 before,
with twelve such windows as a trend line. Each card opens the tab that holds its
charts. A card with no wanted direction keeps its delta grey.

Beside the cards, the page answers what time at the desk costs, in three ranges
at once. Each range asks its own question, so each has its own shape; there is
no range to pick.

| Range | Question | Shape |
| -- | -- | -- |
| This sitting | How long have I been here, and what has it taken? | Three numbers: time, keys, friction |
| Today | What does each sitting cost? | Time, keys and friction overlaid, climbing from zero when you sit down, each scaled to its own highest today |
| Today, by session | How much am I hopping? | A row per session, a dot per prompt joined in the order sent, a red diamond for a rebuke |
| This week | Which sittings were the long ones? | The same three in separate lanes on one clock, a tooth per sitting |
| Four weeks | Better or worse? | A bar per desk day, with the average of each seven days |

Lines are overlaid over a short span and split over a long one, after Javed,
McDonnel and Elmqvist,
[Graphical Perception of Multiple Time Series](https://cs.au.dk/~elm/pdf/multilinevis.pdf)
(2010).

The radar is the only source for sitting. Where it was down the chart says so
and nothing is filled in. A game may run off the top of a keys chart, its value
labelled, so it does not flatten the typing.

Sessions running at once, by hour, have a chart of their own.

| Aim | Card | Formula | Wanted | Tab |
| -- | -- | -- | -- | -- |
| Sitting | hours at the desk, 7d | radar seconds / 3600; the part in games named | down | Your time |
| Typing | keys typed in every app, 7d | keys; the part in games named | down | Your time |
| Smoothness | friction per hour at the desk, 7d | friction while the radar knew where you were / desk hours outside games | down | Decisions & friction |
| Decision load | decisions per hour at the desk, 7d | same, for decisions | none | Decisions & friction |
| Waiting on you | ready board cards owned by you, today | cards owned `human-ruling` or `human-click` whose status is `ready` | down | Decisions & friction |
| What lands | PRs merged, 7d | PRs with `merged_at` in window | none | Work landed |
| CI fixer | review threads it did not finish, 7d | threads not finished | down | Work landed |
| Cost | API-equivalent $, 7d | sum of session `cost_usd` | down | Cost |
| GitHub API | highest share of an hourly budget, 7d | max over budgets of used / limit | down | GitHub API |

## Tiles

Each tab opens with the tiles for its charts.

Delta colour: green when the change moves in the wanted direction.

| Tile | Formula | Wanted | Question |
| -- | -- | -- | -- |
| sessions, 7d | count of sessions started in window | up | How much work is being started? |
| of them headless, 7d | sessions with zero typed prompts | up | How much runs without me? |
| hours writing to agents (session logs), 7d | sum `human_seconds` / 3600 | down | How much of my time does it cost? |
| agent hours, 7d | sum `agent_seconds` / 3600 | up | How much work happens unattended? |
| prompts typed, 7d | sum of typed prompts | down | How often must I intervene? |
| words typed, 7d | sum of whitespace-split words in typed text | down | How much must I say? |
| friction events, 7d | sum `fr_total` | down | How often does the agent get it wrong? |
| gate decisions, 7d | sum `dec_gate` | down | How often am I pulled mid-flight? |
| sessions at a permission dialog, at build | sessions the client's registry marks waiting on a permission | down | Is anything stuck right now? |
| dialogs answered by hand, 7d | permission dialogs a person settled, by the day answered | down | How often must I unblock an agent? |
| hours waited at them, 7d | sum of opening to result / 3600 | down | How long did work stand still? |
| open issues | issues created on or before the day and not closed by it | down | Is the backlog shrinking? |
| open PRs | same, for pull requests | down | Is review keeping up? |
| threads the CI fixer did not finish, 7d | threads not finished | down | How often does the fixer fail? |
| of those, on a [nit]; on any other finding | threads not finished, by the tags the finding opens with | down | Is it nits, or work that needs an author? |
| of the threads it answered, not finished, 7d | 100 x threads not finished / fixer-answered threads | down | Is it failing less, whatever the week's volume? |
| threads it deferred, 7d | threads deferred | none | Are failures falling, or only renamed? |
| nits waiting for the sweep, last count | nits `nit-sweep` would take up now | down | Is clean-up piling up? |
| nits deferred, 7d | nits first answered Deferred | down | How much do we put off? |
| nits fixed in their own pull request, 7d | nits answered with a fix | none | Against how much fixed at once? |
| rulings waiting | `ready` cards owned `human-ruling` | down | Is my decision queue draining? |
| API-equivalent $, 7d | sum of session `cost_usd`, rounded | down | What does the work cost? |
| cold context share, 7d | 100 x cache-creation / (cache-creation + cache-read) tokens | down | How much context is paid for at the write price? |
| context per turn, 7d | context tokens / assistant turns, in thousands | down | How heavy is each turn? |
| hours at desk (radar), 7d | at-desk seconds / 3600 | none | How long do I sit at the computer? |
| highest share of an hourly budget, 7d | max over budgets of used / limit | down | How near did we come to running out? |
| hours with a budget 80% gone, 7d | clock hours with any reading at 80% or more | down | How often was it close? |
| spent by something not seen on this machine, 7d | points in steps with no `gh` call here / all points | down | How much of the spend can't be traced? |
| days with radar data, 7d | days with any radar minute | up | How much of the window does the radar cover? |
| code lines added, 7d | code lines added, all standard repos | none | How fast is the code growing? |
| copy-paste share of code, claude | copy-paste share of its code files, today | down | Is code being copied instead of shared? |
| largest code file, lines | code, comment and blank lines of the largest code file in any standard repo, today | down | Is any one file getting too big to read? |

## Sections and charts

### Open work (tab: Work landed)

Issues and PRs are rebuilt from GitHub created and closed timestamps, so history
is complete. Board cards start when the item store did.

| Chart | Formula | Question |
| -- | -- | -- |
| Open issues, by project | open issues per day, grouped by project | Where is the backlog? |
| Open pull requests | open PRs per day, all repos | Is review keeping up? |
| PRs merged per week | merged PRs by week, split `claude/*` head branch vs other | How much lands from agent branches? |
| Board cards in the agent's queue | open cards per day owned `agent` | What is queued for the agent? |

### CI fixer (tab: Work landed)

Every live repo of the user's, from the fixer's first reply on 2026-10-30. A
reply in a wording not known here is drawn as "wording not recognised", never
dropped. The fixer's answers to a pull request's top-level comments are not
threads and are not counted.

| Chart | Formula | Question |
| -- | -- | -- |
| Threads the CI fixer did not finish, and those it deferred, per day | counts by day; target 0 | Is it reaching zero? |
| Share of the threads it answered, weekly | 100 x not finished, and deferred, / fixer-answered threads | Is it failing less often? |
| Threads it answered per week, by what became of them | not finished, deferred, fixed or rejected, handed to the owner | What does it do with what it takes up? |
| Threads not finished per week, by the finding's tag | `[nit]`, `[should]`, other | Is it nits that hold work up? |
| Threads not finished per week, by reason | the last 7 days' four commonest reasons, the rest `other` | What should be fixed first? |
| Why it did not finish them | reason by last 7 days (and tag), the 7 before, all | Same, in full |

A reason is one of the fixer's fixed wordings, or else a keyword reading of the
sentence its agent wrote. A sentence naming both another file and a judgment
counts as another file.

### Review nits (tab: Work landed)

Every live repo, from the first `[nit]`. A deferred `[should]` counts as one.
The count of nits waiting starts when the hourly job did.

| Chart | Formula | Question |
| -- | -- | -- |
| Review nits by how they ended, per day | fixed, declined, deferred, and fixed later by the sweep, each on its own day | Do we put off more than we settle? |
| Why they were deferred, per day | the fixer's fixed wordings; anything else is a stated reason | Was it a choice, or did the fixer run out? |
| Nits waiting for the sweep | last count of each day | Is the sweep keeping up? |

### At the desk (tab: Your time)

Desk days, 8am to 8am Pacific.

| Chart | Formula | Question |
| -- | -- | -- |
| When you were at the desk | sittings by the clock for 14 desk days, keys each half hour, friction | What are my habits? |

### Sessions (tab: Your time)

| Chart | Formula | Question |
| -- | -- | -- |
| Hours per day | keyboard hours and agent hours | Where does the time go? |
| Sessions per day | headless vs interactive | What is the mix of unattended and attended work? |

### Friction (tab: Decisions & friction)

| Chart | Formula | Question |
| -- | -- | -- |
| Friction per keyboard hour, weekly | friction events / keyboard hours | Is it getting smoother, whatever the week's volume? |
| Engaged sessions with no friction, weekly | 100 x sessions with `human_seconds` >= 60 and no friction / such sessions | How often does a session go clean? |
| Repeat share of friction, weekly | 100 x `fr_repeat` / `fr_total` | Are lessons being learned? |
| Friction per day, by type | correction, override, rebuke, pushback counts | What kind of friction? |
| Friction per 100 prompts, weekly | 100 x friction events / typed prompts | Is friction falling relative to effort? |
| Tool calls refused per week | `blk_classifier`, `blk_rule`, `blk_user` | Who stops the agent, and how often? |

### Stalled at a dialog (tab: Decisions & friction)

This machine's sessions only. Each chart starts on its record's first day.

| Chart | Formula | Question |
| -- | -- | -- |
| Permission dialogs answered by hand, per day | dialogs a person settled; the agent's own questions left out | How often is work waiting on a click? |
| Hours sessions waited at them | opening to result, by the day answered | How long did it stand still? |
| languette denials per day, by guard | guards that denied a call; four named, the rest other | Which guard refuses most? |
| languette asks per day, by guard | guards that asked a person | Which guard raises the dialogs? |
| At a dialog when this page was built | sessions waiting, since when, and what asked | What is stuck now? |

### Decisions (tab: Decisions & friction)

| Chart | Formula | Question |
| -- | -- | -- |
| Decisions per keyboard hour, weekly | decisions / keyboard hours | Is decision load falling relative to time? |
| Decisions pushed per day, by type | scoping, inline, gate counts | Which decisions reach me, and when? |
| Board cards waiting on the user | `ready` cards per day owned `human-ruling` and `human-click` | What do I owe the board? |

### Decision flow (tab: Decisions & friction)

The human's decisions against the machine's. A ruling is a board card owned
`human-ruling`: opened when it takes that owner, answered when it closes under
it, at an agora when a sitting log (`log/*-agora*.md`) within two days names it.
A pencil call is one entry on a repo's `decisions` branch (`agent-decision`).
The ratio has no wanted direction: a shift is a prompt to look, not a verdict.

| Chart | Formula | Question |
| -- | -- | -- |
| Rulings waiting, daily; dotted: agora sittings | `ready` `human-ruling` cards per day, a vertical per sitting | Is the backlog growing, and does a sitting step it down? |
| Rulings per week: answered vs opened | answered at an agora, answered elsewhere (bars); opened (line) | Am I keeping up? |
| Your decisions per week, by where they happen | session questions (`dec_total`), curia roll entries, rulings at an agora, rulings elsewhere | Where do I actually decide? |
| Pencil calls per week, by repo | pencil entries by stamp week; four biggest repos named | Where does the machine decide? |
| Pencil calls per decision of yours, weekly | pencil calls / the four channels above | Is the human/machine mix shifting? |
| By repo: last 28 days vs the 28 before | pencil calls, rulings opened and answered, pencil per answer | Where is it shifting? |

### Input (tab: Your time)

| Chart | Formula | Question |
| -- | -- | -- |
| Hours per day: writing to agents vs active input vs present vs at desk | keyboard hours; minutes at 20+ keys; present / 3600; at desk / 3600 | How much of my time at the desk is at the keyboard? |
| Keys per day, by the app in front | keys of each minute, given to the app longest in front that minute | What am I typing into? |
| Present hours per day, by foreground app | window seconds per category x present share of the minute / 3600; claude, terminal, github, browser, game, other | What is in front of me while I am there? |
| Clicks per day | mouse clicks | How much pointing? |

A day with no radar minute is a gap.

### Typing (tab: Your time)

| Chart | Formula | Question |
| -- | -- | -- |
| Prompts per day | typed prompts by first-prompt day | How much do I type? |
| Words per day | typed words by first-prompt day | Is the volume of my speech growing? |
| Words per prompt, weekly | words / prompts | Am I saying more per touch? |
| Characters per prompt, daily | chars / prompts, rounded | How long is a single touch? |

### Your estimates (tab: Your time)

| Chart | Formula | Question |
| -- | -- | -- |
| Overall bias | geometric mean of actual / est over timed cards | Do my estimates run low or high? |
| Estimate against actual | per done card with a timed `est:`; `took=` wins, else present minutes in its closing session | Which cards did I misjudge? |

### Agent estimates (tab: Your time)

| Chart | Formula | Question |
| -- | -- | -- |
| Bias, batches and children | geometric mean of actual / est over the last 30 days; raw, and scaled when any card carries `scaled=` | Do agent dollar estimates run low or high? |
| Typical miss | 2^median(\|log2(actual / est)\|), and the count within 2× | How far off is a typical estimate, either way? |
| Estimate against actual | per card: `allocation=`, else `estimate=`, else `Estimate $<n>` in the brief; actual is the larger of priced sessions and a logged `actual=` | Which cards were misjudged? |

### Agent work vs touches (tab: Work landed)

| Chart | Formula | Question |
| -- | -- | -- |
| Words you typed per merged PR, weekly | typed words / merged PRs, by week | How much must I say per landed change? |
| Sessions per week, by prompts typed | buckets 0, 1, 2-5, 6+ | Do sessions need fewer touches? |
| Merged PRs per week, by prompts on the branch | typed prompts on the head branch's sessions; buckets 0-1, 2-5, 6+, none | How few touches does landed work take? |
| Tool calls per prompt, weekly | tool calls / typed prompts | How much does one touch buy? |
| Agent hours per keyboard hour, weekly | agent hours / keyboard hours | Does agent time grow faster than my time? |
| Commits per prompt, weekly | commits / typed prompts | How much lands per touch? |

A session counts toward a branch when it committed on the head branch.

### Cost (tab: Cost)

| Chart | Formula | Question |
| -- | -- | -- |
| API-equivalent $ per week, by model | session cost by week and model; the three biggest spenders named, the rest as `other` when more than four | Which models carry the spend? |
| API-equivalent $ per merged PR, weekly mean | each merged PR's dollars are those of the sessions that committed on its branch, each session's figure split evenly across the branches it committed on; PRs with no session left out | What does landed work cost? |
| Cold context share, weekly | 100 x cache-creation / (cache-creation + cache-read) tokens | Is the cache doing its job? |
| Context per turn, weekly mean | context tokens / assistant turns, in thousands | Are turns getting heavier? |
| Turns per session, weekly mean | assistant turns / sessions | Are sessions getting longer? |
| Sessions per week, by length | elapsed under 5 min, 5 min to 1 h, over 1 h | What is the mix of short and long sessions? |

### GitHub API budgets (tab: GitHub API)

Two identities, the user and the agent App, each have an hourly REST budget and
an hourly GraphQL one, shared by every machine. Points are GitHub's price for a
call.

| Chart | Formula | Question |
| -- | -- | -- |
| Highest share of each hourly budget used, by hour and by day | max of used / limit among the readings in the hour or day | Are we likely to run out? |
| Who spent it | points between two readings, split evenly over the `gh` calls this machine made between them; summed by caller | Which tool is expensive, and per call or by volume? |
| Heaviest hours | the same points by clock hour, with the top callers | What was running when it spiked? |

### Repos (tab: Repos)

How big each standard repo is, and what it is growing in. Git keeps every past
state of `main`, so these figures are worked out from the clones on this machine
and cover each repo's whole history; nothing is collected on a schedule.
Copy-paste share is measured for code files, comments included, and apart for
test files. A repo with no clone here is listed as such, never as zero.

claude and languette have charts of their own. Every standard repo is in the
table.

| Chart | Formula | Question |
| -- | -- | -- |
| Lines added per week, by kind: claude | lines added, by week: code, comment, test, markdown | Is it growing, and in what? |
| Lines added per week, by kind: languette | same | Is it still holding steady? |
| Lines added per week, by kind: the other standard repos | same, summed | Is the growth somewhere I am not looking? |
| Copy-paste share, weekly | copy-paste share, claude and languette, code files and test files | Is copying creeping back? |
| Every standard repo, today | lines of each kind; code lines added, 7 and 28 days (sorted by 28); copy-paste share, code and tests | Which repo should I look at? |
| Ten largest code files | repo, file, its lines today and 28 days ago | Which file should be split? |

What these cannot show: the same job done twice in different words, the same
prose repeated in markdown, and code that nothing calls. Those take a reading of
the code, not a count.

## Colours

A colour added for a model or a session statistic is the same in every chart,
legend and key on the page: the series is coloured by what it is, never by its
position in the chart. Today: fable orange, opus blue, sonnet green, haiku
amber, other grey; max (p100) orange, p99.9 red, p99 purple, p95 green, p90
blue, avg dark grey, p25 teal, p10 grey; not finished red, deferred amber, fixed
or rejected green, handed to the owner grey, wording not recognised purple. The
table is `COLOR` in `bin/metrics-dashboard`.

## Open for ruling

- Are the "wanted" directions right? Two are debatable: headless sessions up,
  and prompts typed down, which could mean less steering as well as less toil.
- Which figures are the ones that matter, and which should go?
- Session day is UTC; the user's day is not.
- "Rulings waiting" counts `human-ruling` only; `human-click` appears only in
  the chart.
- Does merging a PR count as reading its `## Pencil:` list? Decision flow counts
  no pencil call as seen; no `read-from` mark exists yet.
- Are session questions decisions? They are what reaches the user, not what the
  user settled.
- Does repo size earn a card on the Overview, and which way is wanted? Growth is
  also what new features look like.
