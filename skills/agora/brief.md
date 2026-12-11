# The brief

Shared by `/agora` (a card's brief) and `/scoping` (a proposal's header):
anything the user rules on cold. Each skill says what it adds.

**The standard**, in the user's words: "My standard is not 'can an agent
read this card with all the context and act on it?' it is 'Can I read this
with zero context and understand it at a glance?'"

**The reader** is the user in a role: a senior engineer who has not
looked at this code base in a few years, or a CEO and CTO who is
technically savvy but won't recognize things unique to these repos. That
reader sets the words:

- **The field's technical terms are used,** the way the field uses them.
  A precise term beats a plain word stretched over a hidden meaning; one
  that may be new to the reader is kept, with a few words on what it
  means.
- **Local jargon is kept out:** a name that has its meaning only in this
  repo, this project or this session, above all one an agent made up.
  The brief says what the thing is, and where the name is needed too, it
  goes beside that.

**The brief** is framed on the user's hand on the thing, not the card or
the code:

- **What you do or see** — the moment this touches the user.
- **What happened** — verified by the brief's writer from the primary
  sources it read itself, never from another summary. The brief ends with
  a `read_at:` stamp and the links it read.
- **What you decide** — a judgment about that moment, never housekeeping.
- **Each mechanism named** — what it is, and what it means for the user.
- **Each answer's cost** — in the user's time and experience.

It is held in tension with the user's time, and that cost is measured, not
estimated: prose stays under ~120 words (pencil), counted with `wc -w`, table
rows (`^|`) left out, and the count said. Answers to such briefs have taken a
76-89 s median (measured), the deciding dominating the reading.
A table, chart or graph the user can scan without reading
all of it doesn't count against the cap and beats prose; the decision still leads in one sentence. A brief that
won't fit is a confer, not a longer brief.
