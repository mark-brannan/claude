"""The one home for making identifiers, for every entity (work items,
roll stamps, and the rest). Imported, never run directly; stdlib only.

Holds the roll stamp and the work item's id. bin/card-id (shell) is the
command line over both and makes no id of its own; the other entities' id
code follows here, so no tool formats an id of its own. Name functions with
get / create / new, never mint (a concept for prose, not an identifier).
Card 17910884757abba648.

An id has one job: to identify one thing, uniquely. It is opaque: readers
check its shape and draw nothing from it. A work item's id is epoch seconds,
the creating session's eight hex, then four random hex, no separator
(179083684267be36257a62); docs/work-item-id.md is the spec. Nothing is
consulted: no counter, no lock, no look at the store. Two ids one session
makes in the same second collide with probability 2^-16 per pair, and the
store's exclusive create refuses the second.
"""
import re

# Every item id ever issued, to embed in a longer pattern: seconds, eight
# hex, and four more on the longer form (docs/work-item-id.md). bin/worklist
# holds a copy for jq.
ITEM_ID = r"[0-9]{10}[0-9a-f]{8}(?:[0-9a-f]{4})?"


def get_roll_stamp(now):
    """The curia roll's entry stamp for a datetime: UTC to the second, as
    `20261002t054107z`. The caller passes an aware UTC time."""
    return now.strftime("%Y%m%dt%H%M%Sz")


def is_item_id(s):
    """True when s, the whole of it, has the shape of a work item's id."""
    return re.fullmatch(ITEM_ID, s or "") is not None


def new_item_id(now, session):
    """A fresh work item id at epoch second `now`, made by `session` (its id,
    whole or the first eight hex). ValueError when that names no session."""
    import secrets  # here, not above: state.py loads this module on every call and makes no id
    hex8 = (session or "").replace("-", "")[:8].lower()
    if not re.fullmatch(r"[0-9a-f]{8}", hex8):
        raise ValueError(f"session id {session} does not start with eight hex" if session
                         else "no session id (run inside a session)")
    return f"{int(now)}{hex8}{secrets.token_hex(2)}"
