"""API refusals: find them in a transcript, log them, read the log back.
Imported, never run directly; stdlib only (claude_costing beside it).

A refusal is the API's safety classifier stopping a response. It is not an
API error, so no hook event names it: Claude Code carries on with the turn,
retrying once or falling back to another model, and only the transcript
keeps it. This module records that it happened, so an unattended run that
keeps being refused is seen, and a refusal the user thinks wrong can be
reported. It never rewords, retries or routes around one.

Claude Code writes a refusal in one of two forms:

  stopped   assistant entries with message.stop_reason "refusal", one per
            content block of the refused request, sharing its requestId;
            message.stop_details carries category and explanation. The
            turn goes on: Claude Code tells the model it was stopped and
            retries once. A tool call in the refused response did not run.
  fallback  a system entry, subtype "model_refusal_fallback", with
            requestId, apiRefusalCategory, originalModel and fallbackModel.
            The refused reply is retracted from the transcript and the
            session switches model.

hooks/refusal-log.py appends one row per refused request to the state
repo's metrics/refusals/, a file per session sharded like hook-errors, at
every Stop, SubagentStop and StopFailure; a request already in the file is
skipped, so a hook that runs twice writes nothing twice. bin/needs-a-hand
and bin/grind-watch read it as a cause of its own; bin/refusal-digest turns
a week of it into one list to paste into a report.

Row: {"ts", "session_id", "agent_id", "request_id", "form", "category",
"model", "fallback_model", "cost_usd", "cut_off", "mode", "title", "item",
"branch", "cwd"}.
  cut_off  the tool call the refusal stopped, "<tool>: <command or path>",
           secret-shaped values redacted before it is cut (lib/redaction.py),
           the tool name alone where redaction cannot run,
           "reply" when it stopped prose only, "retracted reply" for a
           fallback, whose reply is gone
  mode     "sub-agent", "headless" (claude -p, the SDK) or "interactive":
           the first two had no one watching
  title    the session's title, or the sub-agent's description (its
           .meta.json)
  item     the work item a `worker-start --item <id>` call in the run named
  cost_usd the refused request at its model's rates; None for a fallback
"""
import glob
import json
import os
import re
import time

import hooktrace
import jsonl
import state
import when

SUBDIR = "metrics/refusals"
SENT = "sent"  # metrics/refusals/sent/<stamp>.json: request ids a digest reported
CUT = 100      # chars of a cut-off call kept
MARKERS = (b'"refusal"', b"model_refusal_fallback")
ITEM = re.compile(r"\bworker-start\b[^\n]*?--item[ =](\S+)")
UNATTENDED = ("sub-agent", "headless")


def _redact(text):
    """text with secret-shaped values taken out (lib/redaction.py), before any
    cut, so no half of a token survives; None when redaction cannot run, which
    is traced: the caller keeps less instead."""
    try:
        from redaction import redact
        return redact(text)
    except Exception as e:  # noqa: BLE001 -- the row is still worth keeping
        hooktrace.trace("refusal-log", "redact", e, once=True)
        return None


def _cut(text):
    return text if len(text) <= CUT else text[:CUT - 1] + "…"


def _call(part):
    """"<tool>: <what it was given>", redacted then cut; the tool name alone
    when redaction cannot run."""
    name = str(part.get("name") or "tool")
    inp = part.get("input") if isinstance(part.get("input"), dict) else {}
    what = next((str(inp[k]) for k in ("command", "file_path", "path", "pattern", "query", "url", "description", "prompt")
                 if inp.get(k)), "")
    safe = _redact(what)  # the raw text: a pattern may need the line breaks a collapse would remove
    return _cut(f"{name}: {' '.join(safe.split())}".rstrip(": ")) if safe is not None else name


def _agent_description(path):
    """A sub-agent's description, from the .meta.json Claude Code keeps beside its transcript."""
    try:
        with open(path[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as f:
            return str(json.load(f).get("description") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def _mode(meta, entrypoint, agent):
    if agent:
        return "sub-agent"
    if str(entrypoint or "").startswith("sdk"):
        return "headless"
    return "interactive"


def scan(path, agent_id=""):
    """Every refusal in the transcript at path, oldest first, one dict a
    request (the row above, less ts-of-logging and session_id). OSError when
    it cannot be read."""
    from claude_costing import add_usage, price  # beside this file; only a scan needs it

    found, order, usage = {}, [], {}
    meta = {"title": "", "item": "", "branch": "", "cwd": "", "entrypoint": ""}
    with open(path, "rb") as f:
        for raw in f:
            hit = any(m in raw for m in MARKERS)
            # The run's context is read off lines that are cheap to spot.
            ctx = (b'"custom-title"' in raw or b'"agent-name"' in raw or b"worker-start" in raw
                   or (not meta["entrypoint"] and b'"entrypoint"' in raw))
            if not hit and not ctx:
                continue
            try:
                e = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(e, dict):
                continue
            meta["entrypoint"] = meta["entrypoint"] or str(e.get("entrypoint") or "")
            if e.get("type") == "custom-title":
                meta["title"] = str(e.get("customTitle") or meta["title"])
            elif e.get("type") == "agent-name" and not meta["title"]:
                meta["title"] = str(e.get("agentName") or "")
            m = e.get("message") if isinstance(e.get("message"), dict) else {}
            if not meta["item"] and b"worker-start" in raw and e.get("type") == "assistant":
                for part in m.get("content") or []:
                    if isinstance(part, dict) and part.get("type") == "tool_use":
                        hit_item = ITEM.search(str((part.get("input") or {}).get("command") or ""))
                        if hit_item:
                            meta["item"] = hit_item.group(1)
                            break
            if not hit:
                continue
            if e.get("type") == "assistant" and m.get("stop_reason") == "refusal":
                req = str(e.get("requestId") or m.get("id") or e.get("uuid") or "")
                sd = m.get("stop_details") if isinstance(m.get("stop_details"), dict) else {}
                r = found.get(req)
                if r is None:
                    r = found[req] = {"ts": str(e.get("timestamp") or ""), "request_id": req, "form": "stopped",
                                      "category": str(sd.get("category") or "unknown"),
                                      "model": str(m.get("model") or ""), "fallback_model": "", "calls": [],
                                      "text": False, "branch": str(e.get("gitBranch") or ""),
                                      "cwd": str(e.get("cwd") or "")}
                    order.append(req)
                for part in m.get("content") or []:
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") == "tool_use":
                        r["calls"].append(_call(part))
                    elif part.get("type") == "text" and str(part.get("text") or "").strip():
                        r["text"] = True
                msgs = usage.setdefault(req, {})
                add_usage(e, msgs)
            elif e.get("type") == "system" and e.get("subtype") == "model_refusal_fallback":
                req = str(e.get("requestId") or e.get("uuid") or "")
                if req in found:
                    continue
                found[req] = {"ts": str(e.get("timestamp") or ""), "request_id": req, "form": "fallback",
                              "category": str(e.get("apiRefusalCategory") or "unknown"),
                              "model": str(e.get("originalModel") or ""),
                              "fallback_model": str(e.get("fallbackModel") or ""), "calls": [],
                              "text": False, "branch": str(e.get("gitBranch") or ""),
                              "cwd": str(e.get("cwd") or "")}
                order.append(req)
    if agent_id and not meta["title"]:
        meta["title"] = _agent_description(path)
    mode = _mode(meta, meta["entrypoint"], agent_id)
    out = []
    for req in order:
        r = found[req]
        calls, text = r.pop("calls"), r.pop("text")
        if r["form"] == "fallback":
            r["cut_off"], r["cost_usd"] = "retracted reply", None
        else:
            r["cut_off"] = "; ".join(calls) if calls else ("reply" if text else "nothing yet")
            msgs = usage.get(req) or {}
            r["cost_usd"] = round(price(msgs), 4) if msgs else None
        title = _redact(meta["title"])
        r.update(agent_id=agent_id, mode=mode, title=_cut(title) if title is not None else "", item=meta["item"])
        out.append(r)
    return out


def _dir(state_dir):
    return f"{state_dir}/{SUBDIR}"


def path_for(state_dir, session_id):
    sid = str(session_id or "unknown")
    return state.state_shard_path(_dir(state_dir), f"{sid}.jsonl", sid)


def logged(state_dir, session_id):
    """The rows logged for one session, oldest first; [] when none."""
    try:
        return [r for r in jsonl.read(path_for(state_dir, session_id)) if isinstance(r, dict)]
    except OSError:
        return []


def record(state_dir, session_id, rows):
    """Append the rows whose request the session's file does not hold yet;
    the rows written."""
    have = {r.get("request_id") for r in logged(state_dir, session_id)}
    path, new = path_for(state_dir, session_id), []
    for r in rows:
        if r.get("request_id") in have:
            continue
        have.add(r.get("request_id"))
        row = {"ts": r.get("ts") or when.stamp(), "session_id": str(session_id or ""), **r}
        jsonl.append(path, row)
        new.append(row)
    return new


def _epoch(ts):
    try:
        return when.epoch(ts)
    except (ValueError, AttributeError, TypeError):
        return None


def recent(state_dir, since_seconds=86400, now=None):
    """Every session's rows stamped in the last since_seconds, oldest first."""
    now = time.time() if now is None else now
    cutoff = now - since_seconds
    d, rows = _dir(state_dir), []
    for path in glob.glob(f"{glob.escape(d)}/*.jsonl") + glob.glob(f"{glob.escape(d)}/*/*.jsonl"):
        try:
            if os.path.getmtime(path) < cutoff:
                continue
            for r in jsonl.read(path):
                t = _epoch(r.get("ts")) if isinstance(r, dict) else None
                if t is not None and t >= cutoff:
                    rows.append(r)
        except OSError:
            continue
    return sorted(rows, key=lambda r: _epoch(r.get("ts")) or 0)


def sent_ids(state_dir):
    """Request ids a digest has been marked sent for."""
    ids = set()
    for path in glob.glob(f"{glob.escape(_dir(state_dir))}/{SENT}/*.json"):
        try:
            with open(path, encoding="utf-8") as f:
                ids.update(str(i) for i in json.load(f).get("request_ids") or [])
        except (OSError, ValueError, AttributeError):
            continue
    return ids


def mark_sent(state_dir, request_ids, now=None):
    """One file naming the ids a digest reported; a file per marking, so two
    machines never edit one file. The path written."""
    stamp = when.stamp(now)
    path = f"{_dir(state_dir)}/{SENT}/{stamp.replace(':', '')}.json"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"ts": stamp, "request_ids": sorted(request_ids)}, f, indent=1)
        f.write("\n")
    return path


def unsent(state_dir, since_seconds=30 * 86400, now=None):
    """The rows of the last since_seconds no digest has reported."""
    done = sent_ids(state_dir)
    return [r for r in recent(state_dir, since_seconds, now) if r.get("request_id") not in done]
