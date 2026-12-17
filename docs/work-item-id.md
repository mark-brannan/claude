# The work-item id: the spec

What a work item's identifier is, in the user's words. Every rule below cites
a prompt the user typed or a comment the user has confirmed as theirs; the
weight each carries is the weight the user gave it. What the user has not
ruled sits under "Open questions", undecided. The code follows this file; a
disagreement is the code's drift, listed under "Drift".

Sources: `roll.md#<stamp>` is the one-entry-point curia roll
(`claude_prompts_scratch`, `state/global/curia/one-entry-point/roll.md`), the
user's raw words only. `typed/<session>` is that session's human-typed prompts
in `state/global/transcript-archive/typed/`.

## Rules

| Rule | The user's words | Source |
|---|---|---|
| Opaque: nothing parses the id or assumes what it holds; a date the item needs lives in the item's file | "ID's should be treated as opaque. So we don't assume the ID actually contains a date stamp...it happens to but we do not \"know\" that it does." | roll.md#20261001t213901z |
| Epoch seconds first | "Or possibly the epoch sec number`$(date +%s)` -> 1790836782c6219b49" · "I think epoch seconds is my slight preference though." · "Yes, pen on the ID we talked about" | roll.md#20261001t064019z, #20261001t064414z, #20261001t064716z |
| No separator, alphanumeric only | "if we keep a shorter ID, that has no hyphens is that it is easier for copy paste … pure alpha numeric" | roll.md#20261001t064414z |
| The creating session's hex is the uniqueness source | "what is the eight hex? Is that not a sessions unique … ID?" · "can we have two sessions with the same session ID? No. Something else \"good enough:\" is already guaranteeing uniqueness." | roll.md#20261001t172309z; typed/c5c2301d 2026-10-01T07:20:43Z |
| Fire and forget: no lock, no serialization, no sleep, no look at the store before creating | "you don't even need to sleep. Fire and forget and coutn on the power of probability" · "mint and trust the probabalistic uniqueness of what you jsut got." | typed/c5c2301d 2026-10-01T07:21:14Z, 07:22:00Z |
| Never edited, never reused. Retiring an item's file after closure is allowed; git keeps it | "given that we must treat them as immutable and 'eternal'" · "We can certainly delete our old things when we're sure we dont' need them...and they'll still be in the git history." | roll.md#20261001t171953z, #20261002t004851z |
| Randomness is added to the session hex, not substituted for it | "Use IADA principles and consider adding randomness, or additionally, if we think agents are calling the card ID many times in the same second, then use the least significant bits from the clock" · "I specifically said \"adding randomness\" not replacing the session hex with (potentially insufficient) randomness" | [claude#256 review comment](https://github.com/mark-brannan/claude/pull/256#discussion_r4347279513), 2026-10-22T10:34Z; typed/0d3defc3 2026-12-17T02:01:56Z |

Out of scope: "FUCK the session ID. That was a bad idea." (roll.md#20261002t071042z)
is about the curia roll's stamp, not this id.

## Open questions

Each is the user's to decide. The pick is the drafting agent's, not a ruling.

1. **How the randomness is added.** The number this turns on is how many ids
   one session creates in one second. It is not measured yet; a grep of the
   item logs for creates per (session, second) would give it.
   - a. Random hex after the session hex. Four hex (16 bits) gives
     `1790836842077c62eb3f9a`, regex `[0-9]{10}[0-9a-f]{12}`.
   - b. The clock's sub-second digits, the user's own alternative in the
     same comment ("the least significant bits from the clock").
   - c. Both.

   Pick: a, four hex. The user asked for randomness first, and 16 bits only
   has to separate one session's ids within one second (computed, not
   measured: two in the same second collide about once in 65,536). Readers
   then accept both the 18-character and the 22-character shape, since old ids
   are never edited.
2. **What row 35 of `work-item-lifecycle.md` becomes.** The row currently reads "same
   session-second … idempotent", from "It is actually a beautiful and
   elegant *feature* … the session (and the larger system) can lean on that
   for idempotency" (roll.md#20261001t172704z). Added randomness gives
   two creates in one session-second two different ids, so idempotency there
   ends.
   - a. Keep it: the randomness only applies past the first id in a second.
   - b. Rewrite it: the session creates an id once and holds it. A second
     write of the same id is refused by the store and never retried with a
     fresh one.

   Pick: b. It keeps the refusal, which is the part that prevents doubles, without
   making the id depend on state.
3. **Whether claude#113's step-ahead returns.** claude#113 stepped to the next second when
   the store already held the id. claude#256 removed it.
   - a. It stays gone.
   - b. It is restored.

   Pick: a. It reads the store before creating, which "fire and forget" rules
   out.

## Drift

Where the code and docs depart from this spec today. Each is named here, not fixed:

- `lib/ids.py` `new_item_id` replaced the session hex with
  `secrets.token_hex(4)`, and its docstring credits "the user, claude#256"
  (claude#256 commit 70622ed, squash 3dfd7b5).
- `bin/card-id`'s header says "eight random hex" and "no session", from the same PR.
- PR [claude#639](https://github.com/mark-brannan/claude/pull/639), still open, writes the
  random eight hex into `docs/work-item-lifecycle.md`.
- Row 35 of `docs/work-item-lifecycle.md` (same-session-second
  idempotency) no longer holds in code: random hex gives each call a new id.
