"""One headless `claude -p` run, the parts its callers share: the environment,
refusal detection, the cost row and the streaming run. Imported, never run
directly; stdlib only.

A refusal is never retried or reworded: ENV turns off what Claude Code does by
itself after one, and stream() stops the session at the first sign of one.
"""
import os
import subprocess
import tempfile
import threading
import uuid

import jsonl
import refusals
import state
import when

# Turn off what Claude Code does by itself after a refusal: another model, another try.
NO_RETRY = {"CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK": "1", "CLAUDE_CODE_DISABLE_REFUSAL_RETRY": "1"}
ENV = {**NO_RETRY, "DISABLE_PROMPT_CACHING": "1"}  # one call, nothing to reread


def refusal(e):
    """What is logged of a refusal, from one event of the stream; None for any other event."""
    m = e.get("message") if isinstance(e.get("message"), dict) else {}
    delta = (e.get("event") or {}).get("delta") or {} if isinstance(e.get("event"), dict) else {}
    said = m if m.get("stop_reason") == "refusal" else delta if delta.get("stop_reason") == "refusal" else \
        e if e.get("stop_reason") == "refusal" or str(e.get("subtype") or "").startswith("model_refusal") else None
    if said is None:
        return None
    details = said.get("stop_details") or {}
    return {"form": "fallback" if e.get("subtype") == "model_refusal_fallback" else "stopped",
            "category": str(details.get("category") or e.get("api_refusal_category") or e.get("apiRefusalCategory") or "unknown"),
            "model": str(m.get("model") or e.get("original_model") or e.get("originalModel") or "")}


def row(what, end, model, outcome, **more):
    """A run's cost row. end is the CLI's result object, {} when none came; model is what was asked for."""
    return {"ts": when.stamp(), "what": what, "model": ",".join(end.get("modelUsage") or [model]),
            "total_cost_usd": end.get("total_cost_usd"), "usage": end.get("usage"), "duration_ms": end.get("duration_ms"),
            "outcome": outcome, **more}


def log(what, entry):
    """One row on the end of the state folder's metrics/headless-runs/<what>.jsonl."""
    jsonl.append(f"{state.state_dir()}/metrics/headless-runs/{what}.jsonl", entry)


def stream(system, text, target, *, claude, model, effort, lim, what, refused, failed,
           tools="", turns=1, usd=None, errors="replace", root="", on_event=None):
    """(the reply, its cost) from a fresh session, its events read as they come.
    refused(found) at the first sign of a refusal, with the session stopped;
    failed(why) for anything else that leaves no reply. lim is the caller's
    limits; usd replaces its usd_per_call; tools are allowed outright; on_event
    sees each event; errors decodes stdout; root is the cwd a refusal is
    recorded under."""
    session = str(uuid.uuid4())
    cmd = [claude, "-p", "--session-id", session, "--setting-sources", "",
           "--strict-mcp-config", "--no-session-persistence", "--tools", tools,
           *(["--allowedTools", tools] if tools else []), "--max-turns", str(turns), "--model", model, "--effort", effort,
           "--max-budget-usd", str(usd or lim["usd_per_call"]), "--output-format", "stream-json",
           "--include-partial-messages", "--verbose", "--system-prompt", system]
    end, seen, request = {}, None, ""
    with tempfile.TemporaryDirectory() as d, tempfile.TemporaryFile("w+", encoding="utf-8") as told, \
            tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as err:
        told.write(text)
        told.seek(0)
        try:
            p = subprocess.Popen(cmd, stdin=told, stdout=subprocess.PIPE, stderr=err, text=True, encoding="utf-8",
                                 errors=errors, cwd=d, env={**os.environ, **ENV})
        except OSError as e:
            raise failed(f"claude did not start: {e}") from e
        clock = threading.Timer(lim["seconds_per_call"], p.kill)
        clock.start()
        try:
            for e in jsonl.rows(p.stdout):
                if not isinstance(e, dict):
                    continue
                request = str(e.get("request_id") or e.get("requestId") or request)
                if e.get("type") == "result":
                    end = e
                # The id can come an event after the refusal; a second request never gets to start.
                again = seen and (e.get("event") or {}).get("type") == "message_start"
                seen = seen or refusal(e)
                if seen and (request or again or end):
                    p.kill()
                    break
                if on_event:
                    on_event(e)
        finally:
            timed_out = not clock.is_alive()
            clock.cancel()
            p.stdout.close()
            p.wait()
        err.seek(0)
        tail = " ".join(err.read().split())[-200:]
    entry = row(what, end, model, "refusal" if seen else end.get("subtype") or ("timeout" if timed_out else f"exit {p.returncode}"),
                target=target)
    if seen:
        seen = {**seen, "request_id": request or "unknown", "model": seen["model"] or model}
        entry.update(request_id=seen["request_id"], category=seen["category"])
    log(what, entry)
    if seen:
        # These sessions run no hooks and leave no transcript, so hooks/refusal-log.py never sees them.
        refusals.record(state.state_dir(), session, [{
            "ts": entry["ts"], **seen, "fallback_model": "", "branch": "", "cwd": root, "cut_off": "reply",
            "cost_usd": entry["total_cost_usd"], "agent_id": "", "mode": "headless", "title": f"{what} {target}", "item": ""}])
        raise refused(seen)
    reply = str(end.get("result") or "").strip()
    if end.get("is_error") or not reply:
        raise failed(f"no answer from the model: {reply or tail or entry['outcome']}"[:300])
    return reply, end.get("total_cost_usd") or 0.0
