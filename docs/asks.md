# Asks: done is seen

A first-pass design, partly built: the `asks` tool and the workshop's preflight
warning exist; the standing-orders line does not, nor does a repo tool that puts
what it saw on the item. It covers one kind of request: something the user asked
for whose result no session could witness before it ended. Its work item stays
open until someone sees it met.

It comes from one failure read back to its causes. A change answered a
complaint, was checked as a template render, and was never run in the state the
complaint named. Eleven days later the complaint was still true, and three rules
that already covered it had not held:

| What went wrong | Why the rule did not hold |
| -- | -- |
| Done meant installed, not observed | "check" named no test, so a render passed |
| The ask shrank to its noun | the complaint was never written down, only the thing built for it |
| Config was read as behaviour | reading a config feels like verifying |

## An ask is written on its work item

An ask is a request, the same kind of thing as an issue. It has no store of its
own. It is written on the work item that carries the work, at that item's level:

| The work item | How the ask is written |
| -- | -- |
| A GitHub issue | for public reading, as any issue is, the complaint kept |
| A card | in the user's words |

The issue is the general case. An ask with no work item gets one when it is
made.

## What it adds to the item

One block, saying what the user will see when the ask is met:

```text
## Seen when

Given a print has finished
When I open the camera
Then the part is in view, and I touched nothing
```

The agent writes it and shows it in the turn it is written. It is the item's
test for final acceptance.

Naming the end before the start is preferred: an ask or a trial should say what
ends it, should as in RFC 2119. Deferring it is permitted, and the choice is the
user's, taken when the end is ambiguous or the measure of success looks wrong.

## Done, then seen

| Moment | The item |
| -- | -- |
| The change merges | done, and still open: the pull request refers to the issue and does not close it |
| Someone sees the `Then` | closed, with the observation on it |
| The `Then` is looked for and not there | open, with that on it, and the next change answers the same item |

An observation is dated and says what was seen:

```text
Seen 2026-12-06: frame at job end; the user: yes, in view
Unmet 2026-12-09: bed at Z 172 after a faulted job (printer log)
```

On an issue it is a comment; on a card, a line of its log. It is the user's
word, or a witness of the `Then` in the state its `Given` names: a camera frame,
a log line, a run on the device. A render, a config read or a passing test is
none of those.

## Which asks get the block

Only an ask whose result the session cannot witness before it ends. What a
session can see now, it checks now, and adds nothing.

## The tool

`asks`, in this layer, the same for every repo. It is a view over work items,
keyed by the item's own id (the numbers in this mockup are invented):

```text
$ asks
workshop#41   The finished part is in camera view   merged 11 days, unseen
1 unseen

$ asks seen workshop#41 --evidence "frame at job end; the user: yes, in view"
$ asks unmet workshop#41 --evidence "bed at Z 172 after a faulted job"
$ asks --repo mark-brannan/workshop --unseen     # one line each, for another tool
```

It reports. It never blocks a job, a push or a merge.

## Where an unseen ask shows up

| Place | What appears |
| -- | -- |
| A repo's own preflight, where it has one | a warning line per unseen ask |
| A repo tool that can witness the `Then` | it puts what it saw on the item as evidence |

The workshop's print preflight is the first caller:

```text
$ shop watch preflight ...
WARN   ask unseen 11 days: the finished part is in camera view
```

Where `asks` is missing or cannot read the items, the preflight says so and
passes:

```text
WARN   asks not available on this host; unseen asks not checked
```

A check can hold an item open. It cannot make the block exist: writing it rests
on the agent, and on the line below.

## The standing-orders line

Drafted here, added as its own change:

```diff
+- **Done is seen.** An ask whose result the session can't witness goes on
+  its work item with what I'll see when it is met, and the item stays open
+  until that is seen. A render, a config read or a passing test is not
+  seeing.
```

## Open

- **The work-item spec:** is an observation of the `Then` what closes an item
  with the block?
- **A tool's evidence:** does it close the item alone, or need the user's word
  beside it?
- **How long seen lasts:** is one observation enough for what fails some of the
  time?
- **Which asks stay private:** a card is right for some; which ones?
- **A session-start line:** is it worth a search of GitHub at every session
  start?
- **Older asks:** are past complaints read back from transcripts, or does the
  view start empty?
