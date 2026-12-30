"""Wording check: run the Vale rules of config.json's `wording.rules` over a
text an agent wrote for the user, and log what they matched. A report only:
no function here refuses a write or raises for a failure of Vale.

A PR body gets pr_body() instead, which reads its shape and runs no Vale (why:
the `cnl` curia, question 15). hooks/pr-head-line.py prints its report; its
rows have `kind` "pr".

Imported, never run directly; stdlib only. Vale is the pinned binary that
bin/vale-install puts on ~/.local/bin. A rule in config.json is Vale's own
definition (`vale`, https://docs.vale.sh) with the reason and the rewrite a
report prints; `"on": false` leaves it out.

One row per checked text goes to the state dir's metrics/wording/, sharded by
session as the other metrics are, a text with no match included:

  {"ts":"2026-12-26T07:00:00Z","session_id":"...","kind":"request",
   "ref":"<item id>","before":null,"after":"This replaces the plan.",
   "matches":[{"rule":"ThisFollowedByVerb","text":"This replaces"}]}

`before` is the text this one replaced, null for a first version. A run that
checked nothing has no matches and an `error`: "vale is not installed". It
prints nothing; the error is traced once a session (lib/hooktrace.py), where
self-check and needs-a-hand show it.

A chat reply's row keeps none of the reply but the words its matches quote:
`matches`, `words` (split_text's first count) and `ref`, the transcript on
the machine that wrote it. The reply
is the last assistant text there whose time, cut to the second, is not after
`ts`. `sent_back` says hooks/reply-wording.py asked for a rewrite, and `again`
that this Stop followed a block, so the row after a `sent_back` one is its
rewrite:

  {"ts":"2026-12-29T07:00:00Z","session_id":"...","kind":"reply",
   "ref":"/home/me/.claude/projects/p/s.jsonl","words":412,"again":false,
   "curia":false,"sent_back":true,"matches":[...]}
"""
import json
import os
import re
import shutil
import subprocess
import tempfile

import config
import hooktrace
import redaction
import state
import when

STYLE = "Wording"
# A request's fields, `default: ...`. Vale reads lines with no blank line
# between them as one paragraph, so each field would lengthen one sentence.
FIELD = re.compile(r"\s+(?=(?:default|undo|until|risk|evidence|judgment|est|kind|link"
                   r"|repo|model|effort|read_at):\s)")
SHOWN = 8  # words of a long sentence that a report quotes

# pr_body()'s reading of a PR body. Quoted text is no part of its shape.
QUOTED = re.compile(r"^[ \t]*(```+|~~~+).*?^[ \t]*\1[`~]*[ \t]*$|`[^`\n]+`|<!--.*?-->", re.M | re.S)
PENCIL = re.compile(r"^##+ Pencil\b", re.M)
# A first line that says whether the user is needed: it opens with a reason a PR
# waits (rules/code.md, PR ownership), or holds one of these words. Loose on
# purpose: a miss costs less than a report that is wrong.
ASKS = re.compile(r"^\W*(Serious|Hidden|Surprising|Drifted|Unknown|People|Rule):"
                  r"|\b(nothing|need(s|ed)?|you|your|a yes|waits? (for|on)|label)\b", re.I)
PR_RULES = {
    "FirstLineSilent": "the first line does not say what is needed from the user, or that nothing is",
    "NoPencilList": "no `## Pencil:` list; write `## Pencil: none` if you took no default",
    "PencilNotFolded": "`## Pencil:` is outside <details>; what agents need sits folded",
}


class Unchecked(Exception):
    """Vale could not be run, or did not answer."""


def binary():
    """The installed Vale; Unchecked when there is none."""
    own = os.path.expanduser("~/.local/bin/vale")
    found = own if os.access(own, os.X_OK) else shutil.which("vale")
    if not found:
        raise Unchecked("vale is not installed")
    return found


def rules():
    """The rules that are on, name -> {vale, why, rewrite}."""
    return {n: r for n, r in config.get("wording.rules").items() if r.get("on", True)}


def run(text, on):
    """Vale's alerts for text under the rules `on`, in reading order."""
    vale = binary()
    with tempfile.TemporaryDirectory(prefix="wording-") as d:
        style = os.path.join(d, "styles", STYLE)
        os.makedirs(style)
        for name, rule in on.items():
            # JSON is YAML; the message "%s" is the match, or a count
            with open(os.path.join(style, f"{name}.yml"), "w", encoding="utf-8") as f:
                json.dump({"message": "%s", "level": "suggestion", **rule["vale"]}, f)
        ini = os.path.join(d, "vale.ini")
        with open(ini, "w", encoding="utf-8") as f:
            f.write(f"StylesPath = {d}/styles\nMinAlertLevel = suggestion\n\n[*]\nBasedOnStyles = {STYLE}\n")
        try:
            p = subprocess.run([vale, f"--config={ini}", "--no-global", "--no-exit", "--ext=.md", "--output=JSON"],
                               input=text, capture_output=True, encoding="utf-8", errors="replace",
                               timeout=config.get("wording.timeout_seconds"))
        except subprocess.TimeoutExpired as e:
            raise Unchecked(f"vale took over {e.timeout} s") from None
        except OSError as e:
            raise Unchecked(f"vale did not run: {e}") from None
    if p.returncode:
        raise Unchecked(f"vale exited {p.returncode}: {(p.stderr or p.stdout).strip()[:300]}")
    try:
        alerts = [a for file in json.loads(p.stdout).values() for a in file]
        return sorted(alerts, key=lambda a: (a["Line"], a["Span"][0]))
    except (ValueError, AttributeError, KeyError, TypeError) as e:
        raise Unchecked(f"vale's answer was not readable: {type(e).__name__}: {e}") from None


def check(text):
    """The matches in text, in reading order: [{rule, text}], and `words`, the
    count, for a sentence over the limit. Unchecked when Vale gave no answer."""
    on = rules()
    text = FIELD.sub("\n\n", text)
    lines = text.split("\n")
    out, last = [], {}  # rule -> (line, end, its match)
    for a in run(text, on) if on else []:
        rule, n, (start, end) = a["Check"].split(".")[-1], a["Line"], a["Span"]
        line = lines[n - 1]
        if on[rule]["vale"]["extends"] == "occurrence":
            # Vale names the sentence's first word and how many it counted
            words = " ".join([line[start - 1:], *lines[n:]]).split()
            out.append({"rule": rule, "text": " ".join(words[:SHOWN]) + " …", "words": int(a["Message"])})
            continue
        was = last.get(rule)
        if was and was[0] == n and start <= was[2]:
            # a run of five nouns is two overlapping runs of four
            was[3]["text"] = line[was[1] - 1:end]
            last[rule] = (n, was[1], end, was[3])
            continue
        m = {"rule": rule, "text": a["Match"]}
        out.append(m)
        last[rule] = (n, start, end, m)
    return out


def report(matches):
    """One line a match: the words, the reason, one way to rewrite."""
    on = rules()
    return [f'"{m["text"]}"' + (f' ({m["words"]} words)' if "words" in m else "")
            + f': {on[m["rule"]]["why"]}; {on[m["rule"]]["rewrite"]}' for m in matches]


def words(text):
    return len(re.findall(r"[A-Za-z0-9][\w'’./#:-]*", text))


def split_text(text):
    """Return (prose_words, table_words, code_words); a bullet is prose."""
    prose, table, code = [], [], []
    inblock = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            inblock = not inblock
        elif inblock:
            code.append(line)
        elif line.lstrip().startswith("|"):
            table.append(line)
        else:
            prose.append(line)
    return words("\n".join(prose)), words("\n".join(table)), words("\n".join(code))


def pr_body(body):
    """What a script can see missing from a PR body (rules/code.md, PR
    ownership), as [{rule, text}]. No Vale: these read the body's shape."""
    bare = QUOTED.sub("", body.replace("\r\n", "\n"))
    first = next((ln.strip() for ln in bare.split("\n") if ln.strip()), "")
    out = []
    if not ASKS.search(first):
        out.append({"rule": "FirstLineSilent", "text": first[:120]})
    pencil = PENCIL.search(bare)
    if not pencil:
        out.append({"rule": "NoPencilList", "text": ""})
    else:
        above = bare[:pencil.start()]
        if above.count("<details") <= above.count("</details>"):
            out.append({"rule": "PencilNotFolded", "text": ""})
    return out


def pr_report(matches):
    """One line a match of pr_body()."""
    return [PR_RULES[m["rule"]] + (f': "{m["text"]}"' if m["text"] else "") for m in matches]


def pr_body_and_log(state_dir, sid, url, body):
    """pr_body(), with its row beside the Vale ones: `kind` "pr", `after` the
    first line only, since GitHub keeps the body and its edits."""
    matches = pr_body(body)
    row = {"ts": when.stamp(), "session_id": sid, "kind": "pr", "ref": url, "before": None,
           "after": body.strip().split("\n")[0].strip(), "matches": matches}
    state.append_row(os.path.join(str(state_dir), "metrics", "wording"), sid, row)
    return matches


def check_and_log(state_dir, sid, kind, ref, before, after):
    """Check `after`, write its row under state_dir, and return the matches.
    Vale missing or failing is an `error` in the row and no matches."""
    row = {"ts": when.stamp(), "session_id": sid, "kind": kind, "ref": ref,
           "before": before, "after": after, "matches": []}
    check_into(row, state_dir, after)
    state.append_row(os.path.join(str(state_dir), "metrics", "wording"), sid, row)
    return row["matches"]


def check_into(row, state_dir, text):
    """Put check()'s matches in row, or its failure as `error`, traced."""
    try:
        row["matches"] = check(text)
    except Exception as e:  # noqa: BLE001 -- any failure is a row, never the caller's
        row["error"] = str(e) if isinstance(e, Unchecked) else f"{type(e).__name__}: {e}"
        hooktrace.trace("wording", "check", e, session_id=row["session_id"], once=True, state_dir=str(state_dir))


def reply_and_log(state_dir, sid, transcript, text, again=False, curia=False):
    """Check a chat reply and write its row, which holds none of its text but
    the matches, secret-shaped values taken out. Returns the row when the reply
    is to be written again, else None: never on `again`, and in a curia sitting
    never for its length."""
    row = {"ts": when.stamp(), "session_id": sid, "kind": "reply", "ref": transcript,
           "words": split_text(text)[0], "again": again, "curia": curia, "sent_back": False, "matches": []}
    try:
        safe = redaction.redact(text)
    except redaction.Unavailable:
        safe = None
    check_into(row, state_dir, text if safe is None else safe)
    long = row["words"] > config.get("wording.reply_over_words") and not curia
    row["sent_back"] = not again and (long or len(row["matches"]) >= config.get("wording.reply_matches"))
    kept = row if safe is not None else {**row, "matches": [{"rule": m["rule"]} for m in row["matches"]]}
    state.append_row(os.path.join(str(state_dir), "metrics", "wording"), sid, kept)
    return row if row["sent_back"] else None
