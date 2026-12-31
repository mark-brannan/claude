#!/usr/bin/env python3
"""Derive a session's cost and decision record from its transcript.

Imported by metrics-live.py and stop-continuity.py:
  derive(main, subs, guards, sid=..., ...) -> {session, decisions, friction, blocked}
By hand, the same object as JSON, with sub-agents and guard names left out:
  session_metrics.py TRANSCRIPT

Everything here is read from records the harness already writes. Nothing
depends on the assistant emitting a marker: a metric the measured party has to
self-report is the first one to go quiet. Stdlib only.
"""
import datetime
import functools
import json
import math
import os
import re
import sys
from bisect import bisect_left, bisect_right
from collections import Counter

sys.path[:0] = [os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"),
                os.path.expanduser("~/.claude/lib")]  # lib/libpath.py
import claude_costing  # noqa: E402


class Unreadable(ValueError):
    """The transcript is not the JSON Lines this reads; there is no record."""


# ------------------------------------------------------------------ JSON values
def get(v, key):
    """v[key], null from null; TypeError from anything that is not an object."""
    if v is None:
        return None
    if not isinstance(v, dict):
        raise TypeError(f"cannot read {key!r} of {type(v).__name__}")
    return v.get(key)


def alt(v, default):
    return default if v is None or v is False else v


def join(sep, parts):
    return sep.join("" if p is None else p if isinstance(p, str) else json.dumps(p) for p in parts)


def rounded(x):
    """A non-negative number to the nearest whole one, halves up."""
    whole = math.floor(x)
    return whole + (x - whole >= 0.5)


def dollars(x):
    """x to four places, 81 rather than 81.0."""
    d = rounded(x * 10000) / 10000
    return int(d) if d == int(d) else d


SURROGATE = re.compile("[\ud800-\udfff]")


def mended(v):
    """v with each lone surrogate, half of a character cut in two, as U+FFFD:
    it cannot be written out as UTF-8."""
    if isinstance(v, str):
        return SURROGATE.sub("\ufffd", v)
    if isinstance(v, list):
        return [mended(x) for x in v]
    if isinstance(v, dict):
        return {mended(k): mended(x) for k, x in v.items()}
    return v


def load(data):
    """Every JSON value in a transcript's bytes, each with its own text."""
    text = data.decode("utf-8", "replace")
    dec = json.JSONDecoder(strict=False)
    out = []
    try:
        for line in text.split("\n"):
            if line.strip(" \t\r"):
                out.append((dec.decode(line), line))
    except ValueError:  # two values on one line, or one over several
        out, i = [], 0
        blank = re.compile(r"[ \t\r\n]*")
        while (i := blank.match(text, i).end()) < len(text):
            v, end = dec.raw_decode(text, i)
            out.append((v, text[i:end]))
            i = end
    return [(mended(v) if "\\ud" in raw or "\\uD" in raw else v, raw) for v, raw in out]


# --------------------------------------------------------------------- records
def blocks(rec, kind):
    """The blocks of one type in a message's content; a plain string has none."""
    content = get(get(rec, "message"), "content")
    if isinstance(content, dict):
        content = list(content.values())
    return [b for b in content if get(b, "type") == kind] if isinstance(content, list) else []


def result_text(block, sep):
    content = get(block, "content")
    if isinstance(content, list):
        texts = (x.get("text") for x in content if isinstance(x, dict))
        return join(sep, [t for t in texts if t is not None and t is not False])
    return content if isinstance(content, str) else ""


def requests(recs):
    """One record per API request, ordered by request id: a message's content
    blocks each arrive as a record carrying the same usage."""
    seen = {}
    for r in recs:
        seen.setdefault(alt(get(r, "requestId"), get(r, "uuid")), r)
    return [seen[k] for k in sorted(seen, key=lambda k: (k is not None, k or ""))]


STAMP = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}):([0-9]{2})(?:\.[0-9]+)?Z")


@functools.lru_cache(maxsize=None)
def minute(s):
    return int(datetime.datetime.fromisoformat(s + ":00+00:00").timestamp())


def epoch(stamp):
    m = STAMP.fullmatch(stamp)
    if not m:
        raise ValueError(f"timestamp {stamp!r}")
    return minute(m[1]) + int(m[2])


# An enqueue is the user's own prompt unless the harness queued it for them: a
# sub-agent hand-back, a message from another session, a skill body or injected
# system content. An enqueue carries no origin field, so the harness's own
# wrapper at the start of the text is the only signal there is; what the user
# pastes (<pasted_content>) is not one.
HARNESS = re.compile(r"\s*(<(task-notification|agent-message|cross-session-message|system-reminder)\b"
                     r"|Another Claude session sent a message:|Base directory for this skill:|\[Subagent hand-back\])")


def enqueued(rec):
    return (get(rec, "type") == "queue-operation" and get(rec, "operation") == "enqueue"
            and alt(get(rec, "content"), "") != "")


def user_prompt(rec):
    return enqueued(rec) and isinstance(rec["content"], str) and not HARNESS.match(rec["content"])


def typed_prompt(rec):
    """A prompt the user typed, from either record it leaves: an enqueue, or a
    user record the harness marks origin.kind "human". An opening prompt in the
    desktop app leaves only the second."""
    origin = get(rec, "origin")
    return user_prompt(rec) or (get(rec, "type") == "user" and isinstance(origin, dict)
                                and origin.get("kind") == "human" and not alt(get(rec, "isSidechain"), False))


REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
COMMAND_NAME = re.compile(r"<command-name>([^<]*)</command-name>")
COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)


def typed_text(rec):
    """Its text: the reminders the harness prepends dropped, a slash command as typed."""
    if get(rec, "type") == "queue-operation":
        text = rec["content"]
    else:
        content = get(get(rec, "message"), "content")
        text = content if isinstance(content, str) else join("\n", [
            b.get("text") for b in (content if isinstance(content, list) else ())
            if isinstance(b, dict) and b.get("type") == "text"])
    text = REMINDER.sub("", text)
    if "<command-name>" in text:
        found = (rx.search(text) for rx in (COMMAND_NAME, COMMAND_ARGS))
        return " ".join(m[1] for m in found if m and m[1])
    return text


# ------------------------------------------------------------------------ text
def first_line(text):
    return next((ln for ln in text.split("\n") if ln.strip()), "")


def last_line(text):
    return first_line("\n".join(reversed(text.split("\n"))))


FENCE = re.compile(r"\s*```")


def unfence(text):
    return "\n".join(ln for ln in text.split("\n") if not FENCE.match(ln))


# Persisted excerpts are written to metrics/ and pushed, so secret-shaped values
# come out of them first, and before any cut to length: a cut can land mid-token
# and leave a partial secret the pattern no longer matches. The key-name list is
# wide on purpose: a false positive here costs one unreadable line.
SECRETS = (
    (re.compile(r"(?i)(?P<k>(api|access|auth|oauth|bearer|client|secret|private|refresh|session)[_-]?(key|token|secret)"
                r"|_authtoken|passwo?r?d|passphrase|credential)(?P<s>\s*[:=]\s*)[^\s'\"]{6,}"), r"\g<k>\g<s>[redacted]"),
    (re.compile(r"(?i)\b(?P<b>bearer)\s+[A-Za-z0-9._~+/=-]{16,}"), r"\g<b> [redacted]"),
    (re.compile(r"""(?i)(?P<k>\bauthorization[\\"']*\s*[:=][\s\\"']*(?:basic|bearer|token)\s+)(?:\$\([^)]{0,500}\)|`[^`]*`|[^\s"'\\])+"""),
     r"\g<k>[redacted]"),
    (re.compile(r"""://[^\s/?#"'<>\\:]*:[^\s/?#"'<>\\]*@"""), "://[redacted]@"),
    (re.compile(r"npm_[A-Za-z0-9]{30,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
                r"|xox[baprs]-[A-Za-z0-9-]{10,}|sk-[A-Za-z0-9-]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}"
                r"|BEGIN [A-Z ]*PRIVATE KEY"), "[redacted]"),
)


def redact(text):
    for rx, to in SECRETS:
        text = rx.sub(to, text)
    return text


# --- what counts as an ask ----------------------------------------------------
# The last line ending in "?" misses a numbered escalation followed by a fenced
# block the user can paste back. Three forms are accepted:
#   trailing "?"          the turn stopped on a question
#   enumerated ask        "1." / "2." items, at least one of them a question
#   trailing fenced block stripped off, if what precedes it is either of the
#                         above: the fence is the answer form, not the ask
QUESTION_END = re.compile(r"\?\s*$")
ENUM_ITEM = re.compile(r"\s*\d+[.)]\s+\S")


def is_ask(text):
    if QUESTION_END.search(last_line(text)):
        return True
    items = [ln for ln in text.split("\n") if ENUM_ITEM.match(ln)]
    return len(items) >= 2 and any("?" in ln for ln in items)


def ask_text(text):
    """The ask inside an assistant message, or None."""
    if not text:
        return None
    if is_ask(text):
        return text
    text = text.rstrip()
    parts = text.split("```")
    before = "```".join(parts[:-2]) if text.endswith("```") and len(parts) >= 3 else ""
    return before if before and is_ask(before) else None


# --- a tool call that changes something ----------------------------------------
# Used to split "before work started" from "after", which is what separates a
# cheap scoping question from an expensive mid-flight one.
WRITE_TOOLS = ("Write", "Edit", "NotebookEdit")
MUTATING = (
    re.compile(r"\bgit\s+(commit|push|merge|rebase|cherry-pick)\b"),
    re.compile(r"\bsed\s+-i\b"),
    re.compile(r"\btee\b"),
    # a redirect to a real file: without the lookahead every read-only
    # `... 2>/dev/null` counts as work having started
    re.compile(r">>?\s*(?!/dev/null)[^>|&\s]"),
)
# Files a mutating Bash command writes to: a heredoc, a `tee` or a `sed -i`
# leaves no Write or Edit call.
TARGETS = (
    re.compile(r">>?\s*(?!/dev/null)([^>|&;()\s]+)"),
    re.compile(r"\btee\s+(?:-a\s+)?([^>|&;()\s]+)"),
    # sed -i [-e SCRIPT]... SCRIPT FILE
    re.compile(r"\bsed\s+-i\S*\s+(?:-e\s+\S+\s+)*(?:'[^']*'|\"[^\"]*\"|\S+)\s+([^>|&;()\s]+)"),
)


def mutating_bash(command):
    return any(rx.search(command) for rx in MUTATING)


def bash_targets(command):
    for rx in TARGETS:
        for m in rx.finditer(command):
            path = m[1].strip("\"'")
            # Scraping shell text is approximate: the token has to look like a
            # path, so `>= 2` inside a heredoc is not filed as a written file.
            if (path and not path.startswith(("-", "/dev/", "=")) and not path[0] in "0123456789"
                    and ("." in path or "/" in path)):
                yield path


# --- friction detectors ---------------------------------------------------------
# A friction event is a human turn that contradicts, corrects, overrides or
# rebukes the assistant turn before it. Spec: the state repo's
# state/global/log/2026-08-21-friction-metric-spec.md
FIRST = re.compile(r"(?i)^(no|nope|wrong|not)\b[?.,!:]?")
CONDUCT = re.compile(r"(?i)stop (hedging|arguing|speculating)|don'?t (want to hear|hedge)|you'?re not making|quantify")
# Each is anchored to the assistant's conduct: a bare "I asked" or "again" is
# the user explaining, not rebuking, and was measured at 1 true in 5.
ANY = re.compile(
    r"(?i)you'?re not|that'?s (wrong|not)|I (said|told you)|not (quite )?what I|(is|was)n'?t (quite )?what I|disagree"
    r"|stop (hedging|arguing|speculating)|don'?t (want to hear|hedge)|quantify|have to remind you|already happened"
    r"|you keep (saying|doing)|not the first time|I asked a question"
    r"|\bI'?(ve|d) (already )?(asked|said|told)[^.\n]{0,40}(twice|again|already|before)|why didn'?t you"
    r"|(this|that) is (so )?(silly|ridiculous|absurd)|I hate (that|this|it)|you'?re (mistaken|wrong)|your mistake"
    r"|you (were|are|was)[^.\n]{0,30}supposed to|your [a-z]+ (was|were) supposed to"
    r"|(response|answer|reply) is too long")
UNDO = re.compile(r"(?i)^(no[,.!]?\s*)?(take (it|that|this)? ?out|remove|revert|undo|put (it )?back|don'?t|stop)\b")
# "hell" is left out on purpose: it is mostly "hello".
HEAT = re.compile(
    r"(?i)fuck\w*|dumb|stupid|idiot|thick (silicon )?skull|\b(wtf|wth|ffs|jfc|ugh+|argh+)\b|\*sigh\*|\barg+h+\b|\barg+!"
    r"|\bsigh\b[.!,]|shit\w*|\bdamn\w*|dammit|goddam\w*|godam\w*|pissed|bullshit|\bcrap\b|\bno{3,}\b|!{3,}")
# A negative imperative that ends the thought with force. It needs the "!" or an
# "either/again/anymore" in the same clause, so "don't worry!", "never mind!" and
# "stop there, great work!" stay calm.
EMPHATIC = re.compile(r"(?i)^(no[,.!]?\s*)?(don'?t|do not|stop|never|quit)\b(?! ?(mind|worry))"
                      r"[^.,;?!\n]*(!|\b(either|again|anymore)\b)")
SHOUT = re.compile(r"[A-Z]{3,}")
WORD = re.compile(r"[A-Za-z]{3,}")
# Prompts a script wrote for a headless reviewer are not the user speaking.
AUTOMATED = re.compile(r"\s*(Review this change for security|You previously flagged these candidate"
                       r"|This item is a card from the agent|##\s|\(copy paste)")
RETRACTED = re.compile(r"(?i)(fair|you'?re right|that (claim|was) (was )?wrong|bad call|my mistake|I was wrong"
                       r"|I (hadn'?t|misread|assumed)|dropping it|scratch that)")
PUSHBACK = re.compile(r"(?i)I('d| would) still|I disagree|doesn'?t change the answer"
                      r"|recommend(ation)?:? (ignore|reject|don'?t)|that case stands")
# A paragraph of an assistant turn that opens by owning a mistake, with at most
# 30 characters of lead-in, so a mention deep in prose does not count.
OWNED = re.compile(r"(?i)[^\n]{0,30}?((mistake|correction|error) on my side|my mistake|I (misread|got that wrong))")
QUOTED = re.compile(r'"([^"]{20,})"')
SENTENCE = re.compile(r"[\s\S]{40,}?[.!?](?=\s|$)")
VETOED = re.compile(r"doesn'?t want to proceed|The user declined")
INTERRUPTED = "[Request interrupted by user"
PASTE = re.compile(r"<pasted_content[^>]*>.*?</pasted_content>", re.S)
FENCED = re.compile(r"```[^`]*```")
CURIA = re.compile(r"(?:state/global/curia/|[Cc]uria[/ ]+|[Cc]onfer +)([a-z0-9][a-z0-9-]*)")
NOT_TYPED = re.compile(r"\s*<(task-notification|agent-message|system-reminder|local-command-)")

NEVER = float("inf")
# A decision is junk when a non-retracted human friction record lands within
# this many transcript entries after it: the question cost the user a decision
# and then a correction. Self-reports do not count.
JUNK_WINDOW = 30
# Seconds of silence that count as active. Walking away stops the clock;
# thinking for a minute does not.
IDLE_CAP = 120


def phrases(rx, text):
    return [m[0] for m in rx.finditer(text) if m[0]]


class Session:
    """One transcript, indexed by record position: decisions, friction and
    human turns all share that timeline."""

    def __init__(self, main, subs, guards, stamp, slug):
        self.stamp, self.slug, self.guards = stamp, slug, guards
        loaded = load(main)
        self.recs = recs = [r for r, _ in loaded]
        self.subrecs = [r for r, _ in load(subs)]
        self.assistant = [(i, r) for i, r in enumerate(recs) if get(r, "type") == "assistant"]
        self.tools = [(i, get(b, "name"), get(b, "input")) for i, r in self.assistant for b in blocks(r, "tool_use")]
        self.mutations = [i for i, name, given in self.tools if name in WRITE_TOOLS
                          or name == "Bash" and mutating_bash(alt(get(given, "command"), ""))]
        self.humans = [i for i, r in enumerate(recs) if user_prompt(r)]
        # Assistant text, one entry per record that has any.
        said = ((i, join("\n", [get(b, "text") for b in blocks(r, "text")])) for i, r in self.assistant)
        self.said = [(i, t) for i, t in said if t]
        self.said_at = [i for i, _ in self.said]
        self.results = [(i, result_text(b, "\n")) for i, r in enumerate(recs) if get(r, "type") == "user"
                        for b in blocks(r, "tool_result")]
        # Each line a tool printed -> the first record that held it. A line seen
        # before a human turn is a paste in it; one printed after is not, or a
        # hand-off note quoting the prompt back would erase the user's own words.
        self.printed = {}
        for i, t in self.results:
            for ln in t.split("\n"):
                self.printed.setdefault(ln.strip(), i)
        self.vetoes = [i for i, (r, raw) in enumerate(loaded)
                       if any(VETOED.search(result_text(b, " ")) for b in blocks(r, "tool_result"))
                       or INTERRUPTED in raw]
        self.headless = self.is_headless()

    def is_headless(self):
        """A script-driven session (`claude -p`, the SDK) is not the user
        speaking: every prompt record has promptSource "sdk", no origin object
        and a turnOrigin other than "human"."""
        prompts = [r for r in self.recs if get(r, "type") == "user" and not alt(get(r, "isSidechain"), False)
                   and (isinstance(get(get(r, "message"), "content"), str) or blocks(r, "text"))]
        return bool(prompts) and all(
            r.get("promptSource") == "sdk" and not isinstance(r.get("origin"), dict)
            and r.get("turnOrigin") != "human" for r in prompts)

    def said_before(self, i):
        n = bisect_left(self.said_at, i)
        return self.said[n - 1][1] if n else ""

    def said_after(self, i):
        n = bisect_right(self.said_at, i)
        return self.said[n][1] if n < len(self.said) else ""

    def mutated_between(self, lo, hi):
        return bisect_right(self.mutations, lo) < bisect_left(self.mutations, hi)

    def turn(self, i):
        """The human turn a record falls in, 1-based: turn_index counts records,
        so it cannot answer "how many turns ago"."""
        return bisect_right(self.humans, i)

    def clean(self, text, before=NEVER):
        """The user's own words: pastes, fences, quotes and tool output dropped."""
        lines = (ln.strip() for ln in FENCED.sub("", PASTE.sub("", text)).split("\n"))
        return "\n".join(ln for ln in lines if not ln.startswith(("Stop says:", ">"))
                         and not (ln and self.printed.get(ln, NEVER) < before))

    # --- decisions --------------------------------------------------------------
    def decisions(self, friction):
        """Two mechanisms: AskUserQuestion, an explicit hand-off; and prose, the
        last assistant text before a human turn being an ask."""
        found = []
        for i, name, given in self.tools:
            if name == "AskUserQuestion":
                qs = alt(get(given, "questions"), [])
                found.append((i, "AskUserQuestion", len(qs), join(" | ", [get(q, "question") for q in qs])))
        texts = [(i, alt(get(b, "text"), "")) for i, r in self.assistant for b in blocks(r, "text")]
        at = [i for i, _ in texts]
        for h in self.humans:
            n = bisect_left(at, h)
            ask = ask_text(texts[n - 1][1]) if n else None
            if ask is not None:
                found.append((h, "prose", 1, last_line(ask)))
        found.sort(key=lambda d: d[0])

        first_write = self.mutations[0] if self.mutations else NEVER
        costly = [f["turn_index"] for f in friction if not f["retracted"]]
        out = []
        for seq, (i, mechanism, n, text) in enumerate(found, 1):
            # scoping  cheap: asked before any work exists to invalidate
            # inline   moderate: a bounded choice that blocks the current task
            # gate     expensive: open-ended or unstructured, mid-flight, and
            #          needs the user to reload context they have not been carrying
            kind = "scoping" if i < first_write else "gate" if mechanism == "prose" or n > 2 else "inline"
            out.append({**self.stamp, "seq": seq, "turn_index": i, "mechanism": mechanism, "questions": n,
                        "before_first_write": i < first_write, "type": kind, "question": redact(text)[:300],
                        "junk": any(i < f <= i + JUNK_WINDOW for f in costly)})
        return out

    # --- friction ---------------------------------------------------------------
    def first_said(self, words):
        """word -> the first record, Claude's or a tool's, that held it."""
        first = {}
        for i, t in self.said + self.results if words else ():
            for w in {w.lower() for w in WORD.findall(t)} & words:
                first[w] = min(i, first.get(w, i))
        return first

    def tagged(self):
        """The human turns that are friction events, each with what tripped it."""
        turns = []
        for h in self.humans:
            raw = self.recs[h]["content"]
            turns.append((h, "" if self.headless or AUTOMATED.match(raw) else self.clean(raw, h)))
        # A shouted identifier already on screen (EVENT_ARG, WSL) is not heat.
        # Prior records only: a word Claude first said after the shout must not
        # suppress it.
        first_said = self.first_said({w.lower() for _, clean in turns for w in SHOUT.findall(clean)})

        prev = -1
        for pos, (h, clean) in enumerate(turns):
            top = clean.split("\n")[0]
            before = self.said_before(h)
            is_answer = len(clean) < 40 and ask_text(before) is not None
            # A short reply to a question is "no" answering, not friction, unless
            # it is about conduct, which is never a bare answer.
            conduct = bool(CONDUCT.search(clean))
            lexicon = conduct or not is_answer and bool(FIRST.search(clean) or ANY.search(clean))
            quotes = QUOTED.findall(clean)
            quote = False
            if quotes:
                earlier = "\n".join(t for _, t in self.said[:bisect_left(self.said_at, h)])
                quote = any(q in earlier for q in quotes)
            undo = bool(UNDO.search(top)) and self.mutated_between(prev, h)
            shouts = [w for w in SHOUT.findall(clean) if first_said.get(w.lower(), NEVER) >= h]
            heat = len(shouts) >= 3 or bool(HEAT.search(clean) or EMPHATIC.search(top))
            veto = bisect_right(self.vetoes, prev) < bisect_right(self.vetoes, h)
            retracted = bool(RETRACTED.match(self.said_after(h)[:200]))
            tags = [t for t, on in (("lexicon", lexicon), ("quote", quote), ("undo", undo), ("heat", heat),
                                    ("veto", veto)) if on]
            prev = h
            if self.headless or not (tags or retracted):
                continue
            hits = []
            if lexicon:
                hits += phrases(FIRST, clean) + phrases(CONDUCT, clean) + phrases(ANY, clean)
            if undo:
                hits += phrases(UNDO, top)
            if heat:
                hits += phrases(HEAT, clean) + [redact(p)[:40] for p in phrases(EMPHATIC, top)] + shouts
            prior = redact(before)[:120]
            sentence = SENTENCE.match(prior)
            yield {"i": h, "pos": pos, "text": redact(clean), "tags": tags, "hits": sorted(set(hits)),
                   "prior": sentence[0] if sentence else prior, "conduct": conduct, "retracted": retracted}

    def friction(self):
        out, last = [], None
        for t in self.tagged():
            repeat = (last is not None and t["pos"] - last["pos"] <= 2
                      and not self.mutated_between(last["i"], t["i"]))
            if ("heat" in t["tags"] or "quote" in t["tags"] or t["conduct"] or repeat and not t["retracted"]):
                kind = "rebuke"
            else:
                kind = "correction" if t["retracted"] else "override"
            last = t
            out.append({**self.stamp, "seq": 0, "turn_index": t["i"], "turn_ordinal": self.turn(t["i"]),
                        "type": kind, "tags": t["tags"], "retracted": t["retracted"], "repeat": repeat,
                        "slug": self.slug, "hits": t["hits"], "excerpt": t["text"][:300], "prior": t["prior"]})
        return out

    def self_reports(self):
        """Claude owning a mistake, scored on its own, so one it caught itself
        still gets logged."""
        out = []
        for i, text in () if self.headless else self.said:
            line = next((ln for ln in text.split("\n") if OWNED.match(ln)), None)
            if line is not None:
                out.append({**self.stamp, "seq": 0, "turn_index": i, "turn_ordinal": self.turn(i),
                            "type": "self_report", "tags": ["self_report"], "retracted": False, "repeat": False,
                            "slug": self.slug, "hits": [OWNED.match(line)[1]], "excerpt": redact(line)[:300],
                            "prior": ""})
        return out

    def pushback(self, friction):
        """Turns where the assistant re-argues right after a tagged human turn."""
        argued = {f["turn_index"] for f in friction if {"lexicon", "undo", "heat"} & set(f["tags"])}
        n = 0
        for i, text in self.said:
            turn = bisect_left(self.humans, i)
            n += bool(turn and self.humans[turn - 1] in argued and PUSHBACK.search(text))
        return n

    # --- blocked: the harness refused a tool call ---------------------------------
    def blocked(self):
        """Not human friction, but it costs the user the same: a retry, a
        workaround, or a decision about their own settings.

        `toolDenialKind` is set by the harness on the denial record itself; an
        unrecognised value passes through under its own name. Sub-agent
        transcripts carry their own denials, which the main file never does; a
        record whose uuid the main file already carries, or that a sub file
        repeats, counts once. Matched by tool_use_id, not by position: one
        assistant turn can issue several calls at the same index."""
        main = {u for r in self.recs if (u := get(r, "uuid"))}
        once = {}
        for r in self.subrecs:
            u = alt(get(r, "uuid"), None)
            if u is None or u not in main:
                once.setdefault(json.dumps(r, ensure_ascii=False, separators=(",", ":")) if u is None else u, r)
        placed = [*enumerate(self.recs), *((None, once[k]) for k in sorted(once))]
        calls = {alt(get(b, "id"), ""): b for _, r in placed if get(r, "type") == "assistant"
                 for b in blocks(r, "tool_use")}
        out = []
        for i, r in placed:
            raw = get(r, "toolDenialKind")
            if raw is None:
                continue
            result = next(iter(blocks(r, "tool_result")), None)
            call = alt(get(result, "tool_use_id"), "")
            tool = calls.get(call)
            # The guards record only relabels a denial, never adds one.
            guards = alt(self.guards.get(call), []) if raw == "permission-rule" else []
            if raw.startswith("automode"):
                kind = "classifier"
            elif raw == "permission-rule":
                kind = "guard" if call in self.guards else "rule"
            else:
                kind = "user" if raw == "user-rejected" else raw
            given = get(tool, "input")
            target = alt(alt(get(given, "command"), get(given, "file_path")), "")
            # `reason` is the only way to tell one hook's refusal from another's.
            out.append({"i": i, "kind": kind, "raw": raw, "guards": guards, "tool": alt(get(tool, "name"), ""),
                        "target": redact(target if isinstance(target, str) else json.dumps(target))[:160],
                        "reason": redact(result_text(result, " "))[:160]})
        return out

    # --- the session record ---------------------------------------------------------
    def times(self):
        """elapsed: how long the chat has been open, which predicts cost. active:
        elapsed with every silence clamped to IDLE_CAP. human: the part of active
        that ends in the user typing; the rest is the agent's."""
        events = sorted(((epoch(t), enqueued(r)) for r in self.recs if (t := get(r, "timestamp")) is not None),
                        key=lambda e: e[0])
        gaps = [(min(b[0] - a[0], IDLE_CAP), b[1]) for a, b in zip(events, events[1:])]
        elapsed = events[-1][0] - events[0][0] if events else 0
        active = sum(d for d, _ in gaps)
        human = sum(d for d, typed in gaps if typed)
        return {"elapsed_seconds": elapsed, "active_seconds": active, "human_seconds": human,
                "agent_seconds": active - human, "idle_seconds": elapsed - active}

    def prompt_span(self):
        """First human prompt to last: what decisions per hour divides by."""
        at = [epoch(r["timestamp"]) for r in self.recs if enqueued(r) and r.get("timestamp") is not None]
        return max(at) - min(at) if at else 0

    def last_prompt(self, typed):
        """The first line of the last thing the user said. A prompt that is all
        fence or paste (a hand-off) keeps its first line."""
        text = next((t for t in reversed(typed) if t.strip() and not NOT_TYPED.match(t)), "")
        text = re.sub(r"</pasted_content[^>]*>", "</pasted_content>", text)
        line = (first_line(unfence(self.clean(text)))
                or first_line(self.clean(unfence(re.sub(r"</?pasted_content[^>]*>", "", text)))))
        return redact(line)[:200]

    def files_written(self):
        files = {alt(get(given, "file_path"), get(given, "notebook_path"))
                 for _, name, given in self.tools if name in WRITE_TOOLS}
        for _, name, given in self.tools:
            command = alt(get(given, "command"), "") if name == "Bash" else ""
            if mutating_bash(command):
                files.update(bash_targets(command))
        return len(files)


# --- cost -----------------------------------------------------------------------
def usage(rec, key):
    return alt(get(get(get(rec, "message"), "usage"), key), 0)


def prompt_tokens(rec):
    return (usage(rec, "input_tokens") + usage(rec, "cache_read_input_tokens")
            + usage(rec, "cache_creation_input_tokens"))


def cost_by_model(reqs):
    """A dollar estimate at list price: no transcript record carries the cost
    while the session runs, and neither hook payload does. Priced per model,
    since a session can use several; per request, since a rate can turn on its
    prompt size; and cache writes by TTL, since the two cost differently."""
    spent = {}
    for r in reqs:
        model = alt(get(get(r, "message"), "model"), "unknown")
        rate = claude_costing.rates(model, prompt_tokens(r))
        ttl = alt(get(get(get(r, "message"), "usage"), "cache_creation"), {})
        spent[model] = spent.get(model, 0) + (
            usage(r, "input_tokens") * rate["input"]
            + alt(get(ttl, "ephemeral_5m_input_tokens"), 0) * rate["cache_write_5m"]
            + alt(get(ttl, "ephemeral_1h_input_tokens"), 0) * rate["cache_write_1h"]
            + usage(r, "cache_read_input_tokens") * rate["cache_read"]
            + usage(r, "output_tokens") * rate["output"])
    return {m: dollars(spent[m] / 1000000) for m in sorted(spent)}


def total(costs):
    """Added one at a time: sum() rounds floats differently from Python 3.12 on."""
    return dollars(functools.reduce(lambda a, b: a + b, costs, 0))


def last(values):
    return next((v for v in reversed(values) if v is not None), None)


def record(s, cwd):
    recs, own = s.recs, requests([r for _, r in s.assistant])
    # A session's own transcript carries none of its sub-agents' requests, so
    # they are added for money and tokens; turns, tools, the clock and the
    # context window stay the main session's.
    every = requests(own + [r for r in s.subrecs if get(r, "type") == "assistant"])
    costs = cost_by_model(every)
    human, own_words = s.friction(), s.self_reports()
    friction = sorted(human + own_words, key=lambda f: f["turn_index"])
    friction = [{**f, "seq": n} for n, f in enumerate(friction, 1)]
    decisions, blocked = s.decisions(human), s.blocked()
    stamps = [t for r in recs if (t := get(r, "timestamp")) is not None]
    typed = [typed_text(r) for r in recs if typed_prompt(r)]
    created, read = (sum(usage(r, k) for r in every) for k in ("cache_creation_input_tokens", "cache_read_input_tokens"))
    asked, denied, tension = (Counter(x[k] for x in xs) for xs, k in (
        (decisions, "type"), (blocked, "kind"), (friction, "type")))
    names = Counter(name for _, name, _ in s.tools)
    guards = Counter(g for b in blocked if b["kind"] == "guard" for g in b["guards"])
    session = {
        **s.stamp, "cwd": cwd,
        "started_at": min(stamps, default=None), "ended_at": max(stamps, default=None),
        "version": last([get(r, "version") for r in recs]),
        **s.times(),
        "prompt_span_seconds": s.prompt_span(),
        "model": last([get(get(r, "message"), "model") for _, r in s.assistant]),
        "last_prompt": s.last_prompt(typed),
        # Every curia id the user named in a prompt, in first-named order. Prompts
        # only, never tool calls: a session that lists a curia has not sat on it.
        "curia_refs": list(dict.fromkeys(ref for t in typed for ref in CURIA.findall(t))),
        "user_turns": len(s.humans), "assistant_turns": len(own), "tool_calls": len(s.tools),
        "tools": {n: names[n] for n in sorted(names)},
        "output_tokens": sum(usage(r, "output_tokens") for r in every),
        "input_tokens": sum(usage(r, "input_tokens") for r in every),
        "cache_creation_tokens": created, "cache_read_tokens": read,
        "cost_usd": total(costs.values()), "cost_usd_by_model": costs,
        "subagent_turns": len(every) - len(own),
        # Sustained above ~30% means the prompt cache kept missing. Null with no
        # reads at all, so a one-turn session reads as neither healthy nor churning.
        "cache_churn_pct": rounded(created / read * 100) if read > 0 else None,
        # How full the window got, in tokens: one request's prompt and the
        # response that sits in the window from the next request on. A sidechain
        # request is a sub-agent's window, not this session's.
        "context_peak": max((prompt_tokens(r) + usage(r, "output_tokens") for r in own
                             if not alt(get(r, "isSidechain"), False)), default=0),
        "files_written": s.files_written(),
        "work_started": bool(s.mutations),
        "decisions": {"total": len(decisions), **{k: asked[k] for k in ("scoping", "inline", "gate")},
                      "junk": sum(d["junk"] for d in decisions)},
        "blocked": {"total": len(blocked), **{k: denied[k] for k in ("classifier", "rule", "guard")},
                    "guards": {g: guards[g] for g in sorted(guards)}, "user": denied["user"]},
        "friction": {"total": len(human), "self_report": len(own_words),
                     **{k: tension[k] for k in ("correction", "override", "rebuke")},
                     "repeat": sum(f["repeat"] for f in friction), "pushback": s.pushback(human)},
    }
    return {"session": session, "decisions": decisions, "friction": friction, "blocked": blocked}


def derive(main, subs=b"", guards=None, *, sid="", repo="", branch="", cwd="", now="", slug=""):
    """The record of one transcript, given as bytes. subs is its sub-agents'
    transcripts, concatenated; guards is languette's call id -> the guards that
    denied it. Unreadable when either transcript is not JSON Lines, or holds a
    record of a shape this does not know."""
    stamp = {"ts": now, "session_id": sid, "repo": repo, "branch": branch}
    try:
        return record(Session(main, subs, guards or {}, stamp, slug), cwd)
    except (AttributeError, TypeError, ValueError) as e:
        raise Unreadable(f"transcript not read: {e}") from e


def dumps(out):
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    with open(sys.argv[1], "rb") as fh:
        print(dumps(derive(fh.read(), cwd=os.getcwd())))
