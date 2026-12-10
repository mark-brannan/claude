# The brief

Shared by `/agora` (a card's brief) and `/scoping` (a proposal's header):
anything the user rules on cold. Each skill says what it adds.

**The brief** is framed on the user's hand on the thing, not the card or
the code, in plain words, defining any term the user wouldn't use:

- **What you do or see** — the moment this touches the user.
- **What happened** — verified by the brief's writer from the primary
  sources it read itself, never from another summary. The brief ends with
  a `read_at:` stamp and the links it read.
- **What you decide** — a judgment about that moment, never housekeeping.
- **Each mechanism named** — what it is, and what it means for the user.
- **Each answer's cost** — in the user's time and experience.

It is held in tension with the user's time, and that cost is measured, not
estimated: prose stays under ~120 words (pencil); answers to such briefs took a
76-89 s median, the deciding dominating the reading ([measured](https://github.com/mark-brannan/claude_prompts_scratch/blob/main/state/global/research/2026-12-01-agora-brief-cap-latency.md)), counted with `wc -w`, table rows (`^|`) left out, and the
count said. A table, chart or graph the user can scan without reading
all of it doesn't count against the cap and beats prose; the decision still leads in one sentence. A brief that
won't fit is a confer, not a longer brief.
