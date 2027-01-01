#!/usr/bin/env python3
"""UserPromptSubmit: tell the agent which of its questions the user could have
seen when they sent this message, and which came too late.

Why: a chat reply does not say which question it answers, so the agent takes
it for its newest one. On 2027-01-01 that went wrong twice in five minutes: a
"Yes" typed before a new question was shown was taken as its answer, and
"these look accurate enough", about six cards, was taken as agreement with a
later message that had asked nothing.

What it reads: the transcript since the user's previous message. A question is
a sentence ending in "?" in the agent's chat text, or the `ask` of the app's
next-step box (wrap_up), which is drawn only when the turn ends. Each has the
time it was shown. The user's message has the time it was sent: a message typed
while the agent works waits in a queue, so its enqueue row is read, not the
clock. A question shown less than MIN_READ_S before that was not read.

It speaks only when a reply could be matched to the wrong thing: two or more
questions, one that came too late, or a message since the question. With one
question in the last message it prints nothing. It states what was on screen
and when; it gives no order.

CONVENIENCE: adds context, never blocks a prompt, always exits 0; a crash is
traced (lib/hooktrace.py). No sub-agent or transcript: silent.

Known limits: a question asked before the user's previous message is not
listed; one phrased without "?" is not seen; being on screen is not being read.
"""
import re
import sys
import time

sys.dont_write_bytecode = True

import lib_state  # noqa: E402  (puts lib/ on sys.path; reads the event)
import curia_words  # noqa: E402
import jsonl  # noqa: E402
import when  # noqa: E402

# how a text the user did not type begins
NOT_TYPED = ("<",) + curia_words.AGENT_TEXT
MIN_READ_S = 5  # a guess: nobody reads a question and sends an answer faster
TAIL_BYTES = 4 << 20  # keeps the cost flat as a session grows; in a longer turn the earliest questions are missed
MAX_LISTED = 8
MAX_CHARS = 160
MAX_TEXT = 1900  # bytes: under the 2.3 KB preview Claude Code keeps of a long hook text (docs/token-budget.md)

FENCE = re.compile(r"```.*?(```|\Z)", re.S)
LINK = re.compile(r"\[([^\[\]\n]*)\]\([^)\s]*\)")
URL = re.compile(r"https?://\S+")
QUOTED = re.compile(r"`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”")
LEAD = re.compile(r"^\s*(?:>\s*)*(?:#+\s+|[-*+]\s+)?")
NUMBER = re.compile(r"^\**(\d{1,2}|[A-Za-z]\d{1,2})[.):]\**\s+")
SENTENCE = re.compile(r"(?:[^.!?]|[.!?](?=[^\s*_)\]|]))*[.!?]?")


REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)


def flat(text):
    """text without reminder blocks, whitespace collapsed, for comparing."""
    return " ".join(REMINDER.sub("", text).split())


def text_of(content):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(b["text"] for b in content
                     if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))


def questions(text):
    """The sentences of text that end in "?", in order, each with the number
    its line opens with. Code blocks, tables and quoted questions are skipped."""
    found = []
    for line in LINK.sub(r"\1", FENCE.sub("", text)).splitlines():
        line = URL.sub("", LEAD.sub("", line, count=1))
        if line.startswith("|"):
            continue
        number = NUMBER.match(line)
        if number:
            line = line[number.end():]
        # a "?" inside quotes ends no sentence of the agent's own; same length, so offsets hold
        masked = QUOTED.sub(lambda m: re.sub(r"[.!?]", "_", m.group(0)), line)
        for m in SENTENCE.finditer(masked):
            if m.group(0).endswith("?"):
                q = line[m.start():m.end()].replace("**", "").strip(" *_")
                found.append(f"{number.group(1)}. {q}" if number else q)
    return found


def is_user(row):
    """A message the user typed: not a hook's feedback, a finished job, a
    command's output or a tool result."""
    if row.get("type") != "user" or row.get("isMeta") or row.get("isSidechain") or row.get("isCompactSummary"):
        return False
    origin = row.get("origin")
    if isinstance(origin, dict):
        return origin.get("kind") == "human"
    text = REMINDER.sub("", text_of((row.get("message") or {}).get("content"))).lstrip()
    return bool(text) and not text.startswith(NOT_TYPED + ("[Request interrupted",))


def is_queued_user(row):
    """A message typed while the agent worked, as the agent received it."""
    a = row.get("attachment")
    if row.get("type") != "attachment" or not isinstance(a, dict) or a.get("type") != "queued_command" or a.get("isMeta"):
        return False
    origin = a.get("origin")
    if isinstance(origin, dict):
        return origin.get("kind") == "human"
    return isinstance(a.get("prompt"), str) and not a["prompt"].lstrip().startswith(NOT_TYPED)


def said_in(row):
    """What the user typed in this row, or None when it is not their message."""
    if is_user(row):
        return text_of((row.get("message") or {}).get("content"))
    return text_of(row["attachment"].get("prompt")) if is_queued_user(row) else None


def sent_at(rows, start, prompt, now):
    """When the user sent prompt: its newest enqueue row, else now. One from
    before rows[start], while an earlier message waited too, counts only when
    no earlier message with the same words accounts for it."""
    want = flat(prompt)
    queued = [i for i, row in enumerate(rows)
              if row.get("type") == "queue-operation" and row.get("operation") == "enqueue"
              and isinstance(row.get("content"), str) and flat(row["content"]) == want]
    earlier = sum(flat(said) == want for said in map(said_in, rows[:start]) if said is not None)
    if not queued or (queued[-1] < start and len(queued) <= earlier):
        return now
    return when.epoch_or_none(rows[queued[-1]].get("timestamp")) or now


def window(rows, prompt):
    """(the rows after the user's previous message, where they start). This
    message's own row, when Claude Code has written it already, is the last
    user row with nothing of the agent's after it."""
    end, replied = len(rows), False
    for i in range(len(rows) - 1, -1, -1):
        row = rows[i]
        if row.get("type") == "assistant":
            replied = True
        said = said_in(row)
        if said is None:
            continue
        if not replied and end == len(rows) and flat(said) == flat(prompt):
            end = i
            continue
        return rows[i + 1:end], i + 1
    return rows[:end], 0


def shown(rows):
    """([(time, question)], [(time, first words, asked anything)]): every
    question with the time it was shown, and every finished message. A
    next-step box is shown when its turn ends: time None until then."""
    asked, messages, box = [], [], None
    for row in rows:
        if row.get("type") != "assistant" or row.get("isSidechain"):
            continue
        msg = row.get("message") or {}
        at = when.epoch_or_none(row.get("timestamp"))
        for b in msg.get("content") if isinstance(msg.get("content"), list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_use" and str(b.get("name")).endswith("__wrap_up"):
                ask = (b.get("input") or {}).get("ask")
                box = " ".join(ask.split()) if isinstance(ask, str) and ask.strip() else None
        text = text_of(msg.get("content"))
        found = questions(text) if text.strip() and at is not None else []
        asked += [(at, q) for q in found]
        if msg.get("stop_reason") == "end_turn" and at is not None:
            if box and box not in found:
                asked.append((at, box))
                found.append(box)
            box = None
            if text.strip():
                messages.append((at, " ".join(LINK.sub(r"\1", text).replace("**", "").split()), bool(found)))
    if box:
        asked.append((None, box))
    newest = {}
    for at, q in asked:  # asked again word for word: one question, as first shown
        newest.setdefault(q, at)
    return [(at, q) for q, at in newest.items()], messages


def clip(s, n=MAX_CHARS):
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def clock(at):
    return time.strftime("%H:%M:%S", time.gmtime(at)) if at is not None else "not shown yet"


def note(asked, messages, sent):
    """What to tell the agent, or "" when one question stands in the last message."""
    def read(at):
        return at is not None and at <= sent - MIN_READ_S
    seen = [(at, q) for at, q in asked if read(at)]
    late = [(at, q) for at, q in asked if not read(at)]
    last_q = max((at for at, _ in seen), default=None)
    after = [(at, t) for at, t, had in messages if last_q is not None and read(at) and at > last_q and not had]
    if not asked or (len(seen) <= 1 and not late and not after):
        return ""
    out = [f"seen-questions: the user sent this message at {clock(sent)} UTC. "
           f"Your questions since their previous message, by whether they could have seen them:"]

    def listing(title, items):
        if items:
            out.append(title)
            out.extend(f"  {clock(at)}  {clip(q)}" for at, q in items[:MAX_LISTED])
            if len(items) > MAX_LISTED:
                out.append(f"  and {len(items) - MAX_LISTED} more")
    if seen:
        listing(f"On screen ({len(seen)}):", seen)
    else:
        out.append("On screen: none.")
    listing(f"Shown less than {MIN_READ_S} s before this message was sent, or after it ({len(late)}):", late)
    listing("Later messages on screen that asked nothing:", after[-3:])
    text = "\n".join(out)
    raw = text.encode("utf-8", "replace")
    return text if len(raw) <= MAX_TEXT else raw[: MAX_TEXT - 3].decode("utf-8", "ignore") + "…"


def tail(path):
    with open(path, "rb") as f:
        size = f.seek(0, 2)
        f.seek(max(0, size - TAIL_BYTES))
        lines = f.read().decode("utf-8", "replace").split("\n")
    return [r for r in jsonl.rows(lines) if isinstance(r, dict)]  # a cut first line is not JSON: skipped


def main():
    ev = lib_state.event()
    path, prompt = ev.get("transcript_path"), ev.get("prompt")
    if ev.get("agent_id") or not isinstance(path, str) or not isinstance(prompt, str):
        return
    if not prompt.strip() or prompt.lstrip().startswith(NOT_TYPED):
        return  # a finished job, a hand-back or another session, not the user
    try:
        rows = tail(path)
    except OSError:
        return  # no transcript yet: the session's first message
    turn, start = window(rows, prompt)
    text = note(*shown(turn), sent_at(rows, start, prompt, time.time()))
    if text:
        lib_state.hookio.emit(lib_state.hookio.context("UserPromptSubmit", text))


if __name__ == "__main__":
    lib_state.run_hook("seen-questions", "UserPromptSubmit", main)
