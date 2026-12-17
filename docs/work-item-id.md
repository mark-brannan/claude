# The work-item id: the spec

What a work item's identifier is, in the user's words. Every rule cites a
prompt the user typed or a comment the user has confirmed as theirs, at the
weight they gave it. What the user has not ruled is under "Open questions".
The code follows this file; where it departs, that is drift, listed below.

An identifier is a one-way door (`skills/iada/SKILL.md`): every choice about
its shape, length or source is the user's, never an agent's default.

Sources: `roll.md#<stamp>` is the one-entry-point curia roll
(`state/global/curia/one-entry-point/roll.md` in the state repo), the user's
raw words only. `typed/<session> <time>` is that session's human-typed prompt
in `state/global/transcript-archive/typed/`.

## The shape

```
1797473282 67be3625 7a62   →   179747328267be36257a62
└ seconds ┘└ session┘└rnd┘
```

```python
def new_item_id():
    seconds = int(time.time())
    session = SESSION_ID.replace("-", "")[:8].lower()
    return f"{seconds}{session}{secrets.token_hex(2)}"
```

Recognising an id accepts every id ever issued: `[0-9]{10}[0-9a-f]{8}([0-9a-f]{4})?`.
Every item issued before this spec is 18 characters (5,200 of 5,200 in the
store, measured 2026-12-17); every one issued after is 22.

## Rules

| Rule | The user's words | Source |
|---|---|---|
| Epoch seconds first | "Or possibly the epoch sec number`$(date +%s)` -> 1790836782c6219b49" · "I think epoch seconds is my slight preference though." · "Yes, pen on the ID we talked about" | roll.md#20261001t064019z, #20261001t064414z, #20261001t064716z |
| Then the creating session's eight hex, which separates sessions | "can we have two sessions with the same session ID? No. Something else \"good enough:\" is already guaranteeing uniqueness." | typed/c5c2301d 2026-10-01T07:20:43Z; roll.md#20261001t172309z |
| Then four random hex from `secrets`, added to the session hex, never in its place | "consider adding randomness" · "I specifically said \"adding randomness\" not replacing the session hex" · "I feel ok about seconds + session hex + random hex" · "4 is acceptable" · "secrets sounds ok" | [claude#256](https://github.com/mark-brannan/claude/pull/256#discussion_r4347279513) 2026-10-22; typed/0d3defc3 2026-12-17T02:01:56Z; typed/67be3625 2026-12-17 |
| No separator, letters and digits only | "if we keep a shorter ID, that has no hyphens … pure alpha numeric" | roll.md#20261001t064414z |
| Fire and forget: no lock, no sleep, no look at the store | "Fire and forget and coutn on the power of probability" · "mint and trust the probabalistic uniqueness of what you jsut got." | typed/c5c2301d 2026-10-01T07:21:14Z, 07:22:00Z |
| Never edited, never reused; a closed item's file may be deleted, git keeps it | "we must treat them as immutable and 'eternal'" · "We can certainly delete our old things when we're sure we dont' need them" | roll.md#20261001t171953z, #20261002t004851z |
| Opaque: recognising an id is allowed; drawing a meaning from it is never an invariant or business logic | "ID's should be treated as opaque. … it happens to but we do not \"know\" that it does." · "Confirming \"this is a valid ID\" is an acceptable form of 'parse'. … no \"business logic\" should ever depend on that form of parsing" | roll.md#20261001t213901z; typed/67be3625 2026-12-17 |

Why random hex and not the clock's sub-second digits: back-to-back creates can
share a clock tick, and on 2026-10-04, 2 of 38 sessions created two items in
one second (card 17910992778f7c48ec).

Out of scope: "FUCK the session ID. That was a bad idea." (roll.md#20261002t071042z)
is about the curia roll's stamp, not this id.

## Open questions

The user's to decide. Each pick is the drafting agent's.

1. **What row 35 of `work-item-lifecycle.md` becomes.** It reads "same
   session-second … idempotent", from "It is actually a beautiful and elegant
   *feature* … lean on that for idempotency" (roll.md#20261001t172704z).
   With random hex added, two creates in one session-second get two ids.
   Pick: rewrite it. A session creates an id once and holds it, and the store
   refuses a second write of the same id.
2. **Whether claude#113's step-ahead comes back.** It moved to the next second
   when the store already held the id, and claude#256 removed it. Pick: it
   stays gone, because it looks at the store, which "fire and forget" rules out.

## Drift

Where the code and docs depart from this spec. Each is named here, not fixed:

- `lib/ids.py` `new_item_id` replaced the session hex with
  `secrets.token_hex(4)` (claude#256, commit 70622ed, squash 3dfd7b5), and its
  docstring credits the user.
- `bin/card-id`'s header says "eight random hex" and "no session" (same PR).
- `lib/state.py` `is_card_id` and `bin/work-item` `is_item_id` recognise only
  18 characters, so they would refuse a 22-character id.
- PR [claude#639](https://github.com/mark-brannan/claude/pull/639) (open)
  writes random eight hex into `docs/work-item-lifecycle.md`.
- Rows 34 and 35 of `docs/work-item-lifecycle.md` give the old shape and the
  same-second idempotency.
