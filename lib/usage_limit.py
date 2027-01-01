"""Whether a `claude -p` stream says the account's usage limit is reached, the one
test for every unattended caller. Imported, never run directly; stdlib only.

Claude Code 2.1.358 marks such an answer `api_error: usage_limit_reached`, on
the synthetic assistant event and on the result. The fields beside it do not
tell it apart: a server's passing rate limit, which the next call may get past,
also has `error: rate_limit`, `is_api_error_message`, status 429 and a
`rate_limit_event` saying rejected. Nor is the message's wording a test.
"""

MARK = "usage_limit_reached"


def reached(events):
    """The line of the first answer that says the account's usage limit is reached; None for none."""
    for e in events:
        if not (isinstance(e, dict) and e.get("api_error") == MARK):
            continue
        m = e.get("message") if isinstance(e.get("message"), dict) else {}
        blocks = m.get("content") if isinstance(m.get("content"), list) else []
        text = " ".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict)) or str(e.get("result") or "")
        return " ".join(text.split()) or MARK
    return None
