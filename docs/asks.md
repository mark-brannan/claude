# Asks: done is seen

A first-pass design, not yet built. It keeps one kind of record: something
the user asked for whose result no session could witness before it ended.
The record stays open, in the user's words, until someone sees it met.

It comes from one failure read back to its causes. A change answered a
complaint, was checked as a template render, and was never run in the state
the complaint named. Eleven days later the complaint was still true, and
three rules that already covered it had not held:

| What went wrong | Why the rule did not hold |
|---|---|
| Done meant installed, not observed | "check" named no test, so a render passed |
| The ask shrank to its noun | the complaint was never written down, only the thing built for it |
| Config was read as behaviour | reading a config feels like verifying |

## One record

One file per ask (the words in this example are invented):

```text
# The finished part is in camera view

ask:    "After a print the bed drops and I can't see the part."
        the user, 2026-11-22
then:   Given a print has finished
        When I open the camera
        Then the part is in view, and I touched nothing
repo:   workshop
by:     bed_view.cfg (e8fe99a)
seen:   never
```

- **`ask:` is the user's words, the complaint included,** never a summary
  of what was built for it.
- **`then:` is what the user will see when it is met,** as Given, When,
  Then. The agent writes it and shows the record in the turn it is written.
- **`by:` names each change that claims to answer it,** one line per change.
- **Observations are dated lines, appended, the last one deciding:**

```text
seen:   2026-12-06  frame at job end; the user: yes, in view
unmet:  2026-12-09  bed at Z 172 after a faulted job (printer log)
```

A `seen:` line is the user's word, or a witness of the `then:` in the state
its `Given` names: a camera frame, a log line, a run on the device. A
render, a config read or a passing test is none of those.

## Which asks get a record

Only an ask whose result the session cannot witness before it ends. What a
session can see now, it checks now, and writes nothing. That keeps the list
short enough to read.

## Where it lives

In the private state repo, one file per ask, written only through `asks`.
Not a file in the work's own repo, for two reasons:

- **The record is the user's words,** and most repos this layer serves are
  public.
- **An observation is state, not source.** Where `main` takes pull requests,
  a file in the repo would cost one pull request per dated line.

An ask is not a work item. It outlives the items that serve it: one ask may
see several changes come and go before it is seen once.

## The tool

`asks`, in this layer, the same for every repo:

```text
$ asks
workshop   The finished part is in camera view   unseen 11 days   bed_view.cfg
1 unseen

$ asks add --repo workshop --file <record>
$ asks by "<title>" <change>
$ asks seen "<title>" --evidence "frame at job end; the user: yes, in view"
$ asks unmet "<title>" --evidence "bed at Z 172 after a faulted job"
$ asks --repo workshop --unseen          # one line each, for another tool
```

It reports. It never blocks a job, a push or a merge.

## Where an unseen ask shows up

| Place | What appears |
|---|---|
| A session opening in a repo with unseen asks | one line in the session-start brief, none otherwise |
| A repo's own preflight, where it has one | a warning line per unseen ask |
| A repo tool that can witness the `then:` | it writes the `seen:` line itself |

The workshop's print preflight is the first caller:

```text
$ shop watch preflight ...
WARN   ask unseen 11 days: the finished part is in camera view
```

Its end-of-job check writes `seen:` when a frame shows what the `then:`
describes. A machine without this layer has no `asks`; the preflight then
prints nothing and passes.

A check can hold a record open. It cannot make one exist: writing the
record rests on the agent, and on the line below.

## The standing-orders line

Drafted here, added with the tool so it never names a command that is
missing:

```diff
+- **Done is seen.** An ask whose result the session can't witness goes on
+  record with `asks`, in my words, with what I'll see when it is met. A
+  render, a config read or a passing test is not seeing.
```

## Open

- **Acceptance of a work item.** The work-item spec leaves open what counts
  as acceptance. A dated `seen:` on the ask an item served may be the
  answer for such items; nothing here assumes it.
- **Who may write `seen:` unattended.** A tool that reads a frame can be
  wrong. Whether its line needs the user's word beside it before the ask
  stops being listed.
- **How long `seen` lasts.** One observation may not be enough for an ask
  about something that fails some of the time.
- **Asks older than this record.** Whether past complaints are read back
  out of transcripts, or the list starts empty.
- **Cost of the session-start line:** one read of the asks directory per
  session start; not measured.
