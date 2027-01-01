#!/usr/bin/env python3
# Tests for metrics-live.py, the crossing engine and the event block.
# Run: python3 hooks/metrics-live.test.py
#
# Black-box: every case runs the hook as Claude Code does, a subprocess fed a
# payload on stdin, in a scratch HOME with a fake gh first on PATH. A straight
# translation of the bash suite it replaced (metrics-live.test.sh, 241 cases):
# every assertion is kept, under the same description, in the same order
# within each section.
#
# What matters is that the nag is edge-triggered: a line fires once when its
# counter first crosses, and then not again until the next line. The context
# rungs are counted, never spoken; a gap between prompts starts a new sitting;
# prompts own the sitting clock outright; a Stop on an archivable session past
# the line blocks once with one instruction; and a session with sub-agent
# transcripts beside its own still prints its block (#206).
#
# The transcripts are built here rather than committed: each one exists to
# hold a single usage number, and a fixture file would say less than the
# generator. Every section checks that the hook traced no error.
#
# Cost per push: about ten seconds, a step in CI's existing tool-tests job, so
# no new job and nothing drawn from the account's concurrent-job cap. The
# sections share nothing -- each builds its own scratch world -- so they run
# side by side, one thread each; a section stops at its first failed
# assertion and the others carry on.
import calendar
import concurrent.futures
import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HOOKS = Path(__file__).resolve().parent
HOOK = HOOKS / "metrics-live.py"
FIX = HOOKS / "fixtures" / "friction-contentious.jsonl"
HARNESS = HOOKS / "lib-metrics-test-harness.sh"
ORDERS = HOOKS.parent / "CLAUDE.md"
# 2026-10-01 20:58:09Z, the instant the bedtime case was last red in CI under
# the shell hook, two minutes short of the hour. BED_PIN probes another.
PIN = int(os.environ.get("BED_PIN", "1790888289"))
GH_ONE = "#!/bin/sh\necho 1\n"


def utc(ts, fmt):
    return time.strftime(fmt, time.gmtime(ts))


def tzfmt(ts, tz, fmt):
    import zoneinfo
    return datetime.datetime.fromtimestamp(ts, zoneinfo.ZoneInfo(tz)).strftime(fmt)


HAND_OFF = "next: x\nlink: https://github.com/o/r/pull/7\nmodel: sonnet\neffort: medium\n"


class World:
    """One section's scratch HOME, state dir and helpers, as the bash
    suite's preamble and lib-metrics-test-harness.sh built them."""

    def __init__(self, root):
        self.scratch = Path(root)
        self.home = self.scratch / "home"
        self.bin = self.scratch / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("METRICS_", "STOP_VERDICT", "CLAUDE_STATE", "GIT_",
                                    "HA_", "HOME_ASSISTANT", "PRESENCE_"))}
        self.env = dict(env, HOME=str(self.home), CLAUDE_STATE_REPO="",
                        METRICS_CONTEXT_LINES="100000 150000 200000", METRICS_CONTEXT_STEP="50000",
                        # Daylight, whatever the wall clock says; the night cases set their own hours.
                        METRICS_STOP_HOUR="24", METRICS_NIGHT_END_HOUR="0",
                        # A headless worker runs this under claude -p; its inherited sdk-cli
                        # would skip every blocking-Stop case.
                        CLAUDE_CODE_ENTRYPOINT="cli",
                        GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
                        PATH=f"{self.bin}:{os.environ.get('PATH', '')}")
        self.state = self.home / ".claude" / "state" / "global"
        self.sitf = self.state / "metrics" / "sitting.json"
        self.checks = 0

    # -- assertions, as the bash suite's t/has/hasnt -------------------------
    def t(self, desc, want, got):
        self.checks += 1
        if str(want) != str(got):
            raise AssertionError(f"{desc}\n  want [{want}]\n  got  [{got}]")

    def has(self, desc, pat, text):
        self.checks += 1
        if not any(re.search(pat, ln) for ln in text.split("\n")):
            raise AssertionError(f"(no /{pat}/) {desc}\n  in [{text}]")

    def hasnt(self, desc, pat, text):
        self.checks += 1
        if any(re.search(pat, ln) for ln in text.split("\n")):
            raise AssertionError(f"(has /{pat}/) {desc}\n  in [{text}]")

    # -- transcripts and payloads ------------------------------------------------
    def turn(self, path, n):
        """One human turn plus one assistant turn carrying the context number,
        from lib-metrics-test-harness.sh: the one home for the transcript shape."""
        subprocess.run(["bash", "-c", '. "$1"; turn "$2" "$3"', "_", str(HARNESS), str(path), str(n)],
                       check=True)
        return str(path)

    def askturn(self, path):
        """turn(), with the assistant text an ask: a decision pushed to the user."""
        self.asks = getattr(self, "asks", 0) + 1
        with open(path, "a") as fh:
            fh.write(json.dumps({"type": "assistant", "timestamp": "2026-09-09T10:00:00.000Z",
                                 "requestId": f"q-{time.time()}-{self.asks}",
                                 "message": {"model": "claude-opus-5", "role": "assistant",
                                             "content": [{"type": "text", "text": "Which way should this go?"}],
                                             "usage": {"input_tokens": 40000, "output_tokens": 10,
                                                       "cache_read_input_tokens": 0,
                                                       "cache_creation_input_tokens": 0}}}) + "\n")
            fh.write(json.dumps({"type": "queue-operation", "operation": "enqueue",
                                 "timestamp": "2026-09-09T10:00:00.000Z", "sessionId": "t",
                                 "content": "the first one"}) + "\n")

    @staticmethod
    def payload(tp, sid, cwd, hook="", prompt="", **extra):
        p = {"transcript_path": str(tp), "session_id": sid, "cwd": str(cwd)}
        if hook:
            p["hook_event_name"] = hook
        if prompt:
            p["prompt"] = prompt
        p.update(extra)
        return p

    def run(self, payload, event, show=False, env=None):
        """The hook's (stdout, returncode). stderr must stay empty: a failure
        is the trace file's to hold, never the terminal's."""
        args = [sys.executable, str(HOOK), event, "0"] + (["show"] if show else [])
        p = subprocess.run(args, input=json.dumps(payload), env=dict(self.env, **(env or {})),
                           capture_output=True, text=True, timeout=120)
        if p.stderr:
            raise AssertionError(f"the hook wrote to stderr: {p.stderr}")
        return p.stdout, p.returncode

    def hook(self, payload, event, show=False, env=None):
        return self.run(payload, event, show, env)[0]

    def start(self, payload, event, show=False, env=None):
        args = [sys.executable, str(HOOK), event, "0"] + (["show"] if show else [])
        p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env=dict(self.env, **(env or {})), text=True)
        p.stdin.write(json.dumps(payload))
        p.stdin.close()
        # Detached, so communicate() leaves it alone: Python 3.12's flushes
        # a stdin it still holds, closed or not, and raises.
        p.stdin = None
        return p

    @staticmethod
    def field(out, *keys):
        try:
            v = json.loads(out) if out.strip() else {}
        except ValueError:
            return ""
        for k in keys:
            v = v.get(k) if isinstance(v, dict) else None
        return "" if v is None else v

    def msg(self, out):
        return self.field(out, "systemMessage")

    def ctx(self, out):
        return self.field(out, "hookSpecificOutput", "additionalContext")

    def decision(self, out):
        return self.field(out, "decision")

    def reason(self, out):
        return self.field(out, "reason")

    # -- hand-offs ----------------------------------------------------------------
    def tool(self, script, sid, *args, text=None):
        """Run a repo tool as session sid, on this world's items; its stdout."""
        return subprocess.run([sys.executable, str(HOOK.parent.parent / script), *args], input=text,
                              env=dict(self.env, CLAUDE_CODE_SESSION_ID=sid, WORK_ITEM_DIR=str(self.state / "items")),
                              cwd=self.scratch, check=True, capture_output=True, text=True).stdout.strip()

    def hand_off(self, sid, *args, text=HAND_OFF):
        """Write a hand-off by command, as the session does; its item id."""
        return self.tool("lib/handoff.py", sid, "write", *args, text=text)

    def saved(self, item, tz):
        """When the item's newest hand-off was written, as the notice shows it."""
        at = [ln.split()[0] for ln in (self.state / "items" / f"{item}.md").read_text().split("\n")
              if " handoff" in ln][-1]
        return tzfmt(datetime.datetime.fromisoformat(at).timestamp(), tz, "%H:%M")

    # -- state --------------------------------------------------------------------
    def shard(self, d, sid, suffix):
        return self.state / "metrics" / d / sid[:2] / f"{sid}{suffix}"

    def read(self, path):
        return json.loads(Path(path).read_text())

    def write(self, path, value):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value) + "\n")

    def update(self, path, **fields):
        v = self.read(path)
        v.update(fields)
        self.write(path, v)

    def clock(self, since_start, since_prompt):
        """The machine-wide sitting clock, minutes since it started and since
        the last prompt."""
        now = int(time.time())
        self.write(self.sitf, {"sitting_start": now - since_start * 60, "last_prompt": now - since_prompt * 60})

    def clock_clear(self):
        if self.sitf.exists():
            self.sitf.unlink()

    def sitting(self, sid, since_start, since_prompt):
        """A session's own state, with the context line out of the way, on a
        shared clock that far in."""
        self.write(self.shard("live", sid, ".nag.json"),
                   {"context_line": 200000, "time_line": 0, "time_line_sitting": 0,
                    "friction_tripped": False, "since_nag": False, "nag_pending": False})
        self.clock(since_start, since_prompt)

    def sit_start(self):
        return self.read(self.sitf).get("sitting_start") or 0 if self.sitf.exists() else 0

    def nag_field(self, sid, key):
        return self.read(self.shard("live", sid, ".nag.json")).get(key)

    def rows(self, sid, kind=None):
        f = self.shard("crossings", sid, ".jsonl")
        if not f.exists():
            return []
        rows = [json.loads(ln) for ln in f.read_text().splitlines() if ln.strip()]
        return [r for r in rows if kind is None or r.get("kind") == kind]

    def plant(self, sid, verdict="archivable", at=None):
        """stop-continuity.py's verdict, flat as a record from before the shard split."""
        self.write(self.state / "metrics" / "sessions" / f"{sid}.json",
                   {"verdict": verdict, "verdict_at": int(time.time()) if at is None else at})

    def gh(self, script):
        g = self.bin / "gh"
        g.write_text(script)
        g.chmod(0o755)

    def git(self, cwd, *args):
        subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t",
                        "-c", "commit.gpgsign=false", *args],
                       env=self.env, check=True, capture_output=True)

    def repo(self, name, branch, origin=False):
        """A repo with one empty commit; pushed to a bare origin when asked."""
        r = self.scratch / name
        r.mkdir()
        self.git(r, "init", "-q", "-b", branch)
        self.git(r, "commit", "-q", "--allow-empty", "-m", "init")
        if origin:
            bare = self.scratch / f"{name}.git"
            self.git(self.scratch, "init", "-q", "--bare", str(bare))
            self.git(r, "remote", "add", "origin", str(bare))
            self.git(r, "push", "-q", "-u", "origin", branch)
        return r

    def errors(self):
        return [ln for f in glob.glob(f"{self.state}/metrics/hook-errors/*/*.jsonl")
                for ln in Path(f).read_text().splitlines()]


class MetricsLiveTest(unittest.TestCase):
    def world(self):
        tmp = tempfile.mkdtemp(prefix="metrics-live-test-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        return World(tmp)

    def done(self, w):
        """A section ran clean: no error traced anywhere."""
        if w.errors():
            raise AssertionError(f"the hook traced errors: {w.errors()}")
        return w.checks

    # --- 1. context rungs are counted, never spoken ------------------------------
    # dotfiles#137: one notice per event, and that notice is the block. A
    # context crossing moves the block's ⛁ cluster and prints no line of its own.
    def section_context_rungs(self):
        w = self.world()
        S = w.scratch
        tp = w.turn(S / "ctx.jsonl", 103000)
        out1 = w.hook(w.payload(tp, "ctx1", S), "prompt")
        w.turn(tp, 152000)
        w.hook(w.payload(tp, "ctx1", S), "prompt")
        out2 = w.hook(w.payload(tp, "ctx1", S), "posttooluse", show=True)
        w.t("a crossing on a prompt says nothing at all", "", w.msg(out1))
        w.has("the block counts both rungs", "(?m)^💸💸$", w.msg(out2))
        w.hasnt("and never names the rung it crossed", "/(100|150)k", w.msg(out2))
        w.hasnt("no threshold line rides in front of it", "still room", w.msg(out2))
        w.has("the stop rung still reaches the front context slot", "^💸", w.msg(out2))
        w.hasnt("and the tail carries no words", "propose|stopping", w.msg(out2))

        # A tool hook inside a sub-agent carries agent_id but reads the PARENT's
        # transcript: it must say nothing, and must not consume the crossing.
        tpa = w.turn(S / "agent.jsonl", 152000)
        outa = w.hook(w.payload(tpa, "agent1", S, "PostToolUse", agent_id="a1b2c3", agent_type="Explore"),
                      "posttooluse", show=True)
        w.t("a tool hook inside a sub-agent is silent", "", outa)
        outp = w.hook(w.payload(tpa, "agent1", S, "PostToolUse"), "posttooluse", show=True)
        w.has("and the parent still gets its block afterwards", "(?m)^💸💸$", w.msg(outp))

        # #206: once a sub-agent transcript sits beside the parent's, the
        # parent's block must keep coming, not go silent for the session.
        tps = w.turn(S / "withsubs.jsonl", 152000)
        (S / "withsubs" / "subagents").mkdir(parents=True)
        w.turn(S / "withsubs" / "subagents" / "agent-a1b2c3.jsonl", 5000)
        outs = w.hook(w.payload(tps, "subs1", S, "PostToolUse"), "posttooluse", show=True)
        w.has("a session with sub-agent transcripts still gets its block", "(?m)^💸💸$", w.msg(outs))
        # claude#363: a Workflow run's workers sit one level down, under
        # subagents/workflows/<run>/, and are read too. The harness numbers a
        # request id by line, so a one-turn file repeats the main file's id and
        # dedupes to nothing; the worker gets its own.
        wf = S / "withsubs" / "subagents" / "workflows" / "wf_x" / "agent-w1.jsonl"
        wf.parent.mkdir(parents=True)
        w.turn(wf, 7000)
        wf.write_text(wf.read_text().replace('"req-1"', '"req-wf1"'))
        w.hook(w.payload(tps, "subs1", S, "PostToolUse"), "posttooluse", show=True)
        w.t("a workflow worker's transcript counts as a sub-agent turn", 1,
            w.read(w.shard("live", "subs1", ".json")).get("subagent_turns"))

        w.t("both crossings are recorded, in order", "100000\n150000",
            "\n".join(str(r["at"]) for r in w.rows("ctx1", "context")))
        return self.done(w)

    # --- 2. a 40-minute gap starts a new sitting ---------------------------------
    def section_gap(self):
        w = self.world()
        S = w.scratch
        tp2 = w.turn(S / "sit.jsonl", 1000)
        w.sitting("gap", 61, 40)
        out = w.hook(w.payload(tp2, "gap", S), "prompt")
        w.hasnt("a 40 min gap resets the clock: no 60 min line", "⏱", w.msg(out))
        w.sitting("nogap", 61, 10)
        out = w.hook(w.payload(tp2, "nogap", S), "prompt")
        w.has("a 10 min gap leaves the clock running", "⏱ 1h0[0-9]", w.msg(out))
        w.hasnt("the hour line gives no instruction", "stand up|stop here|/wrapup|offer", w.msg(out))
        out = w.hook(w.payload(tp2, "nogap", S), "prompt")
        w.t("the 60 min line does not repeat", "", w.msg(out))
        w.sitting("twohours", 121, 10)
        out = w.hook(w.payload(tp2, "twohours", S), "prompt")
        w.has("two hours names the elapsed time", "⏱ 2h01", w.msg(out))
        w.hasnt("and gives no instruction either", "stop here|/wrapup", w.msg(out))
        return self.done(w)

    # --- 2a. with the desk radar, five empty minutes end it ----------------------
    def section_radar(self):
        w = self.world()
        tp = w.turn(w.scratch / "radar.jsonl", 1000)

        def prompt(sid, since_start, since_prompt, there, known=1):
            """A prompt now, the radar having seen you in each (first, last) of
            there, minutes ago, and knowing every minute up to known ago."""
            now = int(time.time())
            for f in glob.glob(f"{w.state}/metrics/presence/desk/*"):
                os.remove(f)
            for ago in range(200, known - 1, -1):
                m = now // 60 - ago
                f = w.state / "metrics" / "presence" / "desk" / f"{utc(m * 60, '%Y-%m-%d')}.jsonl"
                f.parent.mkdir(parents=True, exist_ok=True)
                with open(f, "a") as fh:
                    fh.write(json.dumps({"minute": m, "seen": 60,
                                         "present": 60 if any(a >= ago >= b for a, b in there) else 0}) + "\n")
            w.sitting(sid, since_start, since_prompt)
            out = w.msg(w.hook(w.payload(tp, sid, w.scratch), "prompt"))
            return out, round((now - w.sit_start()) / 60)

        out, mins = prompt("r-stay", 61, 40, [(130, 1)])
        w.has("40 min without a prompt, in the chair all along: still sitting", "⏱ 2h1[01]", out)
        w.t("and the sitting began when the radar first saw you", True, 129 <= mins <= 131)
        out, mins = prompt("r-five", 61, 10, [(70, 7), (1, 1)])
        w.has("five empty minutes do not end it", "⏱ 1h(09|1[01])", out)
        out, mins = prompt("r-six", 61, 10, [(70, 8), (1, 1)])
        w.hasnt("six do, though the prompts are 10 min apart", "⏱", out)
        w.t("and the new one began when you sat back down", True, mins <= 2)
        out, mins = prompt("r-away", 61, 10, [(70, 8)])
        w.t("a prompt with nobody at the desk starts from now", 0, mins)
        out, mins = prompt("r-silent", 61, 10, [(70, 30)], known=30)
        w.has("a silent radar ends nothing: 10 min between prompts is still a sitting", "⏱ 1h0[0-9]", out)
        out, mins = prompt("r-silent2", 61, 40, [(70, 30)], known=30)
        w.t("and 40 min between prompts still ends one", 0, mins)

        # The radar comes back and finds an earlier start for the same sitting.
        out, mins = prompt("r-other", 65, 10, [(70, 30)], known=30)
        w.has("one session says the hour while the radar is silent", "⏱ 1h0[56]", out)
        out, mins = prompt("r-back", 65, 10, [(85, 1)])
        w.t("another's prompt moves the start earlier", True, 84 <= mins <= 86)
        w.t("and the first does not say the hour again", "",
            w.msg(w.hook(w.payload(tp, "r-other", w.scratch), "prompt")))
        return self.done(w)

    # --- 2b. the clock belongs to the prompt -------------------------------------
    # No verdict is planted, so the Stop nag stays out of the way.
    def section_clock_is_the_prompts(self):
        w = self.world()
        S = w.scratch
        tps = w.turn(S / "stopfirst.jsonl", 1000)
        w.hook(w.payload(tps, "sfirst", S, "Stop"), "stop", show=True)
        w.t("a Stop before any prompt does not start the clock", 0, w.sit_start())
        w.hook(w.payload(tps, "sfirst", S, "SubagentStop"), "subagentstop", show=True)
        w.t("nor does a SubagentStop", 0, w.sit_start())
        out = w.hook(w.payload(tps, "sfirst", S), "prompt")
        w.hasnt("so the first prompt after them is minute zero", "⏱", w.msg(out))
        w.t("and it is the prompt that starts the clock", "yes", "yes" if w.sit_start() > 0 else "no")

        w.sitting("quiet", 61, 10)
        before = w.sit_start()
        out = w.hook(w.payload(tps, "quiet", S, "Stop"), "stop", show=True)
        w.hasnt("a Stop past the line says nothing about sitting", "⏱ sitting", w.msg(out))
        w.t("and leaves the clock exactly where it found it", before, w.sit_start())
        out = w.hook(w.payload(tps, "quiet", S), "prompt")
        w.has("the next prompt is what reports it", "⏱ 1h0[0-9]", w.msg(out))
        return self.done(w)

    # --- 2c. one clock for the machine, one report per session -------------------
    def section_one_clock(self):
        w = self.world()
        S = w.scratch
        tpm = w.turn(S / "multi.jsonl", 1000)

        def P(sid):
            return w.hook(w.payload(tpm, sid, S), "prompt")

        P("mA")
        started = w.sit_start()
        w.t("the first prompt anywhere starts the one clock", "yes", "yes" if started > 0 else "no")
        P("mB")
        w.t("a second session id does not start a second clock", started, w.sit_start())
        w.t("and no session keeps a clock of its own", "",
            "".join(str(w.nag_field(s, "sitting_start") or "") for s in ("mA", "mB")))

        w.clock(61, 10)
        outA = P("mA")
        w.has("a prompt in one session reports the shared hour", "⏱ 1h0[0-9]", w.msg(outA))
        kept = w.sit_start()
        outB = P("mB")
        w.has("and the other session reports the same hour, not zero", "⏱ 1h0[0-9]", w.msg(outB))
        w.t("neither prompt restarted the sitting", kept, w.sit_start())
        w.t("the second prompt advanced the shared last_prompt", "yes",
            "yes" if w.read(w.sitf)["last_prompt"] >= int(time.time()) - 5 else "no")
        w.t("the line does not repeat in the session that said it", "", w.msg(P("mA")))
        w.t("nor in the other one", "", w.msg(P("mB")))

        # A session opened partway into someone else's sitting inherits it.
        w.clock(50, 5)
        outF1 = P("mF")
        w.hasnt("a session opened 50 minutes in says nothing at 50", "⏱", w.msg(outF1))
        w.t("and does not restart the clock it walked in on", 0, w.nag_field("mF", "time_line"))
        w.clock(61, 5)
        outF2 = P("mF")
        w.has("and reports 1h00 at its next prompt", "⏱ 1h0[0-9]", w.msg(outF2))

        # A nag file from before the clock moved out of it: its time_line has
        # no sitting to belong to, so it is spent rather than trusted.
        w.clock(61, 10)
        ss = int(time.time()) - 900
        w.write(w.state / "metrics" / "live" / "mO" / "mOld.nag.json",
                {"context_line": 200000, "time_line": 60, "friction_tripped": False,
                 "sitting_start": ss, "last_prompt": ss, "since_nag": False,
                 "resume_ts": 0, "nag_pending": False})
        w.has("a pre-move nag file does not suppress the new hour", "⏱ 1h0[0-9]", w.msg(P("mOld")))

        # A live cache still at the flat path must not stop the nag file
        # landing in its own shard.
        w.write(w.state / "metrics" / "live" / "flatLive.json", {})
        P("flatLive")
        w.t("a flat live cache: the nag file is still written, in its shard", "yes",
            "yes" if (w.state / "metrics" / "live" / "fl" / "flatLive.nag.json").is_file() else "no")

        # A restarted clock frees every session to speak again, not only the
        # one whose prompt restarted it.
        w.clock(62, 10)
        P("mI")
        w.t("the hour is spent in that session", "", w.msg(P("mI")))
        before_break = w.read(w.sitf)["sitting_start"]
        w.clock(61, 10)  # a new sitting starts later, never earlier
        w.t("which is a different sitting", "no",
            "yes" if before_break == w.read(w.sitf)["sitting_start"] else "no")
        w.has("a restarted clock frees the other session to speak again", "⏱ 1h0[0-9]", w.msg(P("mI")))
        return self.done(w)

    # --- 3. Stop, archivable, past the line --------------------------------------
    def section_stop(self):
        w = self.world()
        S = w.scratch
        repo = w.repo("repo", "feat/nags", origin=True)
        w.gh(GH_ONE)
        tp3 = w.turn(S / "stop.jsonl", 1000)

        # 3b. only the two-hour sitting crossing arms the Stop block.
        def arm(sid, minutes):
            w.clock(minutes, 10)
            w.hook(w.payload(tp3, sid, repo), "prompt")
            w.plant(sid)
            return w.hook(w.payload(tp3, sid, repo, "Stop"), "stop", show=True, env={"METRICS_STOP_HOUR": "24"})

        o = arm("arm1", 61)
        w.clock(61, 10)
        w.has("the one-hour crossing is still reported", "⏱ 1h0[0-9]",
              w.msg(w.hook(w.payload(tp3, "armX", repo), "prompt")))
        w.t("but it does not arm the Stop block", "", w.decision(o))
        o = arm("arm2", 121)
        w.t("the two-hour crossing does", "block", w.decision(o))

        def stop(sid, env=None):
            w.plant(sid)
            return w.hook(w.payload(tp3, sid, repo, "Stop"), "stop", show=True,
                          env={"METRICS_STOP_HOUR": "0", **(env or {})})

        o = stop("stop1h", {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"})
        w.t("a headless Stop is not asked for a hand-off", "", w.decision(o))

        S0, S1, SN, SM = "aaaa0000-stop", "aaaa0001-stop", "aaaa000a-stop", "aaaa000b-stop"
        o1 = stop(S1)
        w.t("the first Stop blocks", "block", w.decision(o1))
        w.has("naming the command and what it takes",
              "^Write the hand-off: .*pickup-list handoff.* next step, then link:, model:, effort: and title: lines",
              w.reason(o1))
        w.hasnt("without leaning on a skill", "/wrapup", w.reason(o1))
        w.hasnt("and nothing about the session ending", "last of the session", w.reason(o1))

        # An item the session holds, with no hand-off of its own, is no hand-off.
        CARD = w.tool("bin/work-item", "99990000-x", "create", "--id", "178557840199990000",
                      "--brief", "see https://example.invalid/1", "a card")
        w.tool("bin/work-item", "99990000-x", "log", CARD, "status=ready")
        w.tool("bin/work-item", SN, "claim", CARD)
        o = stop(SN)
        w.t("a claimed item with no hand-off still blocks", "block", w.decision(o))
        w.has("the notice says there is no hand-off", "^📄 no hand-off from aaaa000a$", w.msg(o))
        w.has("the notice still carries the metrics block", "^🪙", w.msg(o))
        w.hasnt("and no item lines in the reason", "📄", w.reason(o))
        w.has("and keeps the last word the user's", r"no summary, no question, nothing new\.$", w.reason(o))
        w.has("a session with no item at all has none either", "^📄 no hand-off from aaaa0001$", w.msg(o1))

        # Two hand-offs from one session: the newest is the one named.
        w.hand_off(SM, text="next: x\nlink: https://github.com/o/r/pull/9\n")
        time.sleep(1.1)  # the log is stamped to the second
        newest = w.hand_off(SM, "--new", text="next: y\n")
        o = stop(SM)
        w.t("the newest hand-off is listed, a ? for each line it lacks", f"📄 {newest} (saved HH:MM: ? · ? · ?)",
            "|".join(re.sub(r"saved [0-9]{2}:[0-9]{2}", "saved HH:MM", ln)
                     for ln in w.msg(o).split("\n") if ln.startswith("📄")))

        # A wrap-up that already wrote its hand-off is never blocked (dotfiles#391).
        w.env["TZ"] = "America/New_York"
        item = w.hand_off(S0)

        def line(when):
            return rf"^📄 {item} \(saved {when}: o/r/pull/7 · sonnet · medium\)$"
        o = stop(S0)
        w.t("an armed Stop with the hand-off on disk does not block", "", w.decision(o))
        w.has("and lists the item with its saved time, link, model and effort",
              line(w.saved(item, "America/New_York")), w.msg(o))
        w.hasnt("and no longer says the hand-off was found", "Hand-off already written|Next time", w.msg(o))
        # The saved time is when the hand-off was written, not when a Stop saw it.
        itemf = w.state / "items" / f"{item}.md"
        itemf.write_text(re.sub(r"(?m)^\d{4}-\S+Z(?= aaaa0000 )", "2026-09-09T10:00:00Z", itemf.read_text()))
        o = stop(S0)
        w.t("the next Stop does not block either", "", w.decision(o))
        w.hasnt("and carries no age line", "Hand-off .* old", w.msg(o))
        w.has("and the saved time is the hand-off's own", line("06:00"), w.msg(o))
        w.t("a new hand-off goes to the same item", item, w.hand_off(S0))
        w.has("and restamps its saved time", line(w.saved(item, "America/New_York")), w.msg(stop(S0)))

        # The model answers the block by writing its hand-off; the hook must
        # find it on disk, not assume it from having asked.
        item1 = w.hand_off(S1)
        o2 = stop(S1)
        w.t("the second Stop does not block", "", w.decision(o2))
        w.has("and lists the item as saved", rf"^📄 {item1} \(saved [0-9]{{2}}:[0-9]{{2}}: ", w.msg(o2))
        o3 = stop(S1)
        w.t("a later Stop does not block", "", w.decision(o3))
        w.hasnt("and carries no age line", "Hand-off .* old|Next time", w.msg(o3))

        # The block was ignored: say so, never claim one, never block again.
        o = stop("stop3")
        w.t("blocks once", "block", w.decision(o))
        o = stop("stop3")
        w.t("an unanswered block does not re-block", "", w.decision(o))
        w.has("and the item line says there is none", "^📄 no hand-off from stop3$", w.msg(o))
        w.hasnt("never claims it was saved", "saved ", w.msg(o))
        o = stop("stop3")
        w.t("and stays quiet after", "", w.decision(o))

        # A context crossing still arms the Stop, and says nothing on the way.
        tp4 = w.turn(S / "cross.jsonl", 103000)
        w.plant("stop4")
        o = w.hook(w.payload(tp4, "stop4", repo, "Stop"), "stop", show=True, env={"METRICS_STOP_HOUR": "24"})
        w.t("a context crossing at Stop blocks", "block", w.decision(o))
        w.hasnt("and the reason carries no threshold line", "⛁", w.reason(o))

        # A dirty tree is not archivable, so nothing blocks however late it is.
        (repo / "dirty").touch()
        w.plant("stop2", "not archivable: worktree dirty")
        o4 = w.hook(w.payload(tp3, "stop2", repo, "Stop"), "stop", show=True, env={"METRICS_STOP_HOUR": "0"})
        w.t("a dirty tree is never archivable", "", w.decision(o4))
        return self.done(w)

    # --- 3c. order: the block first, the archival verdict after it ---------------
    def section_order(self):
        w = self.world()
        S = w.scratch
        repoo = w.repo("repoo", "feat/order", origin=True)
        w.gh(GH_ONE)
        tpo = w.turn(S / "order.jsonl", 103000)
        sid = "0bde0000-order"
        w.plant(sid)
        oO1 = w.hook(w.payload(tpo, sid, repoo, "Stop"), "stop", show=True, env={"METRICS_STOP_HOUR": "24"})
        w.t("order setup: the first Stop blocks", "block", w.decision(oO1))
        w.hand_off(sid)
        # The second Stop also crosses 150k while confirming the hand-off.
        w.turn(tpo, 152000)
        w.plant(sid)
        oO2 = w.hook(w.payload(tpo, sid, repoo, "Stop"), "stop", show=True, env={"METRICS_STOP_HOUR": "24"})
        w.t("order: the confirming Stop does not re-block", "", w.decision(oO2))
        lines = w.msg(oO2).split("\n")

        def first(mark):
            return next((i + 1 for i, ln in enumerate(lines) if mark in ln), 0)

        status_at, block_at, arch_at = first(" ⛁ "), first("turn "), first("📦")
        w.t("both sections are present", "yes", "yes" if status_at and block_at and arch_at else "no")
        w.t("the block opens the message, no line in front of it", 1, status_at)
        w.t("the archival verdict renders after the block", "yes", "yes" if block_at < arch_at else "no")
        w.has("and reports the hand-off it found", r"^📄 .*\(saved ", w.msg(oO2))
        return self.done(w)

    # --- 4. the friction counter is the one line addressed to the model ----------
    # The committed contentious fixture, since the classifier that types a turn
    # as a correction or a rebuke is what is relied on here.
    def section_friction(self):
        if not FIX.is_file():
            self.skipTest(f"{FIX} is missing")
        w = self.world()
        S = w.scratch
        fric_env = {"METRICS_FRICTION_TURNS": "200", "METRICS_SIT_EVERY_MIN": "0"}
        ctx = w.ctx(w.hook(w.payload(FIX, "fric", S), "prompt", env=fric_env))
        w.has("the friction line reaches the model", "corrections or rebukes", ctx)
        w.has("and names the capacity rule", "capacity rule", ctx)
        ctx2 = w.ctx(w.hook(w.payload(FIX, "fric", S), "prompt", env=fric_env))
        w.t("and fires once, not every turn", "0", str(ctx2.count("corrections or rebukes")))
        scr = w.msg(w.hook(w.payload(FIX, "fric2", S), "posttooluse", show=True))
        w.has("friction shows its run with the count", r"⚡+\(x[0-9]+\)", scr)

        # --- 4b. with work in flight: land it, then the capacity rule (dotfiles#194).
        fwt = S / "fricflight"
        fwt.mkdir()
        w.git(fwt, "init", "-q")
        w.git(fwt, "checkout", "-q", "-b", "feature")
        (fwt / "dirty.txt").touch()
        fctx1 = w.ctx(w.hook(w.payload(FIX, "fricflight", fwt), "prompt", env=fric_env))
        w.has("with work in flight the friction line says land it, not apply the rule",
              "with work in flight.*Do not raise capacity or offer a stopping point yet", fctx1)
        w.hasnt("and does not carry the ordinary capacity-rule wording yet",
                "Apply the capacity rule from the standing orders, once", fctx1)
        fctx2 = w.ctx(w.hook(w.payload(FIX, "fricflight", fwt), "prompt", env=fric_env))
        w.has("and a second call still says it -- unspent, not fired-once", "with work in flight", fctx2)
        w.git(fwt, "commit", "-q", "--allow-empty", "-m", "init")
        (fwt / "dirty.txt").unlink()
        fctx3 = w.ctx(w.hook(w.payload(FIX, "fricflight", fwt), "prompt", env=fric_env))
        w.has("and once the work lands the ordinary capacity-rule line fires",
              "Apply the capacity rule from the standing orders, once", fctx3)
        w.hasnt("with the in-flight wording gone", "with work in flight", fctx3)
        return self.done(w)

    # --- 5. the ladder extends past the configured lines, forever ----------------
    def section_ladder(self):
        w = self.world()
        S = w.scratch
        tp5 = w.turn(S / "ladder.jsonl", 350000)
        w.hook(w.payload(tp5, "ladder", S), "prompt")
        out5 = w.hook(w.payload(tp5, "ladder", S), "posttooluse", show=True)
        w.has("the ladder reaches past the last configured line", "/350k", w.msg(out5))
        w.has("and the glyph count is capped, with the total after it", r"💸💸💸💸💸\(x6\)", w.msg(out5))
        w.t("six rungs cross in one jump, in order", "100000\n150000\n200000\n250000\n300000\n350000",
            "\n".join(str(r["at"]) for r in w.rows("ladder", "context")))
        return self.done(w)

    # --- 6. model injection rides its own context ladder -------------------------
    def section_model_context(self):
        w = self.world()
        S = w.scratch
        quiet = {"METRICS_SIT_EVERY_MIN": "0"}
        tp6 = w.turn(S / "inject.jsonl", 103000)

        def C(tp, sid):
            return w.ctx(w.hook(w.payload(tp, sid, S), "prompt", env=quiet))

        w.t("below the first model rung, nothing reaches the model", "", C(tp6, "inject"))
        w.turn(tp6, 152000)
        w.has("the first crossing at/above the stop line offers to stop", "a stopping point", C(tp6, "inject"))
        w.turn(tp6, 210000)
        w.has("the rung at the ask line asks for the user's word", "ask the user once", C(tp6, "inject"))
        w.turn(tp6, 260000)
        ctx6c = C(tp6, "inject")
        w.has("a later crossing names the rung last offered", "last offered at 200k", ctx6c)
        w.hasnt("and does not ask again", "ask the user", ctx6c)
        w.hasnt("and does not repeat the stopping-point offer", "a stopping point", ctx6c)
        w.turn(tp6, 261000)
        w.t("and the next prompt over the same rung says nothing", "", C(tp6, "inject"))
        # One call crossing several rungs at once still sends one line.
        tp6b = w.turn(S / "inject2.jsonl", 300000)
        ctx6d = C(tp6b, "inject2")
        w.t("one jump across three stop-eligible rungs still sends one line", 1,
            sum(1 for ln in ctx6d.split("\n") if re.search("stopping point|last offered|ask the user", ln)))
        return self.done(w)

    # --- 6b. model injection: sitting clock, mirrors section 6 --------------------
    def section_model_sitting(self):
        w = self.world()
        S = w.scratch
        tp2 = w.turn(S / "sit.jsonl", 1000)
        sid = "sitmodel"

        def P():
            return w.ctx(w.hook(w.payload(tp2, sid, S), "prompt"))

        w.sitting(sid, 40, 10)
        w.t("below the first sitting rung, nothing reaches the model", "", P())
        w.clock(61, 10)
        w.t("up to the hot rung the clock only reads: nothing reaches the model", "", P())
        w.t("and the Stop hand-off stays unarmed below its own threshold", "false", json.dumps(w.nag_field(sid, "since_nag")))
        w.clock(91, 10)
        out6f = P()
        w.has("past the hot rung the stop is shaped: a landing, the hand-off and a pointer",
              r'^Sitting 1h31 at this machine, past 1h30\. Shape a good stop: reduce the stack .*pickup-list handoff.*'
              r'without showing it, and end the turn where leaving is easy\. Standing orders: "At a sitting rung"\.$',
              out6f)
        w.t("and the hot rung does not arm the Stop hand-off: it has its own 2h00 threshold", "false", json.dumps(w.nag_field(sid, "since_nag")))
        # The pointer is only as good as its target.
        anchor = re.search(r'Standing orders: "([^"]*)"', out6f).group(1)
        w.t("and the standing orders still carry that bold lead", 1,
            sum(1 for ln in ORDERS.read_text().split("\n") if f"**{anchor}" in ln))
        w.hasnt("and never offers a break or asks", r"offer a break|Offer one|\?", out6f)
        w.clock(121, 10)
        out6g = P()
        w.has("a later sitting crossing shapes the stop again at the new rung",
              r"Sitting 2h01 at this machine, past 2h00\. Shape a good stop", out6g)
        w.hasnt('with no "last offered" repeat line', "last offered", out6g)
        w.clock(125, 10)
        w.t("and the next prompt inside the same rung says nothing", "", P())
        w.clock(5, 2)
        w.t("a sitting-clock restart resets the model side too", "", P())
        w.clock(91, 10)
        w.has("so the next real crossing shapes a stop again", r"past 1h30\. Shape a good stop", P())

        # --- 6b2. with work in flight: land it; the rung stays unspent.
        wt = S / "inflight"
        wt.mkdir()
        w.git(wt, "init", "-q")
        w.git(wt, "checkout", "-q", "-b", "feature")
        (wt / "dirty.txt").touch()

        def F():
            return w.ctx(w.hook(w.payload(tp2, "sitflight", wt), "prompt"))

        w.sitting("sitflight", 91, 10)
        out6j = F()
        w.has("with work in flight the rung is held until it lands",
              r"with work in flight .*land this first, without asking.*comes back once it lands\. Standing orders",
              out6j)
        w.hasnt("and does not point at the stop yet", r"past 1h30\. Shape a good stop", out6j)
        w.clock(121, 10)
        out6k = F()
        w.has("two hours in flight still holds the rung", "comes back once it lands", out6k)
        w.hasnt("and still does not point at the stop", r"past 2h00\. Shape a good stop", out6k)
        w.clock(125, 10)
        w.t("the in-flight line does not repeat inside its rung", "", F())
        w.git(wt, "commit", "-q", "--allow-empty", "-m", "init")
        (wt / "dirty.txt").unlink()
        w.has("and once the work lands the unspent shaping fires", r"past 2h00\. Shape a good stop", F())
        return self.done(w)

    # --- 6b3. the sitting line's tail: clock first, list second ------------------
    # Every knob below forces one branch: a meal window spanning the whole day,
    # none at all, and the sunset hour gate at 0 (always) or 24 (never).
    def section_tail(self):
        w = self.world()
        S = w.scratch
        loc, outs = w.state / "location.json", w.state / "outside.txt"
        tpt = w.turn(S / "tail.jsonl", 1000)

        def tail_line(sid, **env):
            w.sitting(sid, 61, 10)
            return w.msg(w.hook(w.payload(tpt, sid, S), "prompt", env=env))

        def solar_lon(want):
            """The longitude whose local mean solar time is `want` hours now,
            on the equator, where the day is ~12h07 long all year."""
            utc_h = (int(time.time()) % 86400) / 3600
            lon = (want - utc_h) * 15
            while lon >= 180:
                lon -= 360
            while lon < -180:
                lon += 360
            return "%.3f" % lon

        nomeal = {"METRICS_MEAL_WINDOWS": "", "METRICS_SUN_AFTER_HOUR": "0"}
        w.has("a meal window asks what was eaten", r"^⏱ 1h01 · context [0-9]+k · what did you eat today\?$",
              tail_line("tail1", METRICS_MEAL_WINDOWS="0-24"))
        loc.write_text('{"lat": 0, "lon": %s}\n' % solar_lon(10))
        w.has("daylight left names the sunset in hours", r"^⏱ 1h01 · context [0-9]+k · sun sets in [0-9]+h [0-9]{2}$",
              tail_line("tail2", **nomeal))
        loc.write_text('{"lat": 0, "lon": %s}\n' % solar_lon(17.4))
        w.has("under an hour of daylight names it in minutes", r"^⏱ 1h01 · context [0-9]+k · sun sets in [0-9]+ min$",
              tail_line("tail3", **nomeal))
        w.has("the meal window outranks the sunset", "what did you eat today",
              tail_line("tail4", METRICS_MEAL_WINDOWS="0-24", METRICS_SUN_AFTER_HOUR="0"))
        w.has("before the sunset hour the sun is not mentioned", r"^⏱ 1h01 · context [0-9]+k$",
              tail_line("tail5", METRICS_MEAL_WINDOWS="", METRICS_SUN_AFTER_HOUR="24"))
        outs.write_text("look at the plum tree\n\n")
        loc.write_text('{"lat": 0, "lon": %s}\n' % solar_lon(22))
        w.has("after sunset the line comes from outside.txt", r"^⏱ 1h01 · context [0-9]+k · look at the plum tree$",
              tail_line("tail6", **nomeal))
        loc.write_text('{"lat": null, "lon": null}\n')
        w.has("a placeholder location skips the sunset", r"^⏱ 1h01 · context [0-9]+k · look at the plum tree$",
              tail_line("tail7", **nomeal))
        outs.unlink()
        loc.unlink()
        w.has("with no list and no clock tail the line is the time and context alone", r"^⏱ 1h01 · context [0-9]+k$",
              tail_line("tail8", **nomeal))
        return self.done(w)

    # --- 6b4. the stay valve ------------------------------------------------------
    def section_stay(self):
        w = self.world()
        S = w.scratch
        tps = w.turn(S / "stay.jsonl", 1000)

        def say(sid, prompt):
            return w.hook(w.payload(tps, sid, S, "UserPromptSubmit", prompt), "prompt")

        w.sitting("stay1", 89, 2)
        o = say("stay1", "stay 40")
        w.has("stay <n> answers on screen with the quiet window", "^⏱ 1h29 · staying 40, quiet until 2h09$", w.msg(o))
        w.t("and asks the model for a one-line acknowledgement",
            "The user said stay: acknowledge in one line, nothing else.", w.ctx(o))
        w.t("quiet_until lands in the machine-wide clock file", "yes",
            "yes" if abs(w.read(w.sitf)["quiet_until"] - int(time.time()) - 2400) <= 5 else "no")
        w.t("and the use is logged as a stay crossing", 40,
            "\n".join(str(r["at"]) for r in w.rows("stay1", "stay")))
        # Two hours passes inside the quiet window.
        w.update(w.sitf, sitting_start=int(time.time()) - 121 * 60)
        o = say("stay1", "go on")
        w.hasnt("a rung crossed while quiet prints no sitting line", "⏱", w.msg(o))
        w.t("and sends no sitting injection", "", w.ctx(o))
        # Once the quiet ends, the unspent rung is said on the next prompt.
        w.update(w.sitf, quiet_until=1)
        o = say("stay1", "go on")
        w.has("after the quiet the rung it covered is said", "^⏱ 2h01", w.msg(o))
        w.has("and the stop is shaped then", r"past 2h00\. Shape a good stop", w.ctx(o))

        w.sitting("stay2", 10, 2)
        w.has("bare stay quiets for the default 30", "staying 30, quiet until 40m$", w.msg(say("stay2", "stay")))
        w.sitting("stay3", 61, 2)
        o = say("stay3", "stay a while longer")
        w.hasnt("anything but stay [minutes] is an ordinary prompt", "staying", w.msg(o))
        w.has("and the rung fires as usual", "^⏱ 1h01", w.msg(o))
        return self.done(w)

    # --- 6b5. bedtime --------------------------------------------------------------
    # One question per evening, machine-wide, on the first prompt after the
    # night hour; a bare clock time is the reply; a warning before it, the hour
    # itself once, then silence. The clock is pinned (METRICS_NOW) so the case
    # cannot move under the minute and hour boundaries it rounds to.
    def section_bedtime(self):
        w = self.world()
        S = w.scratch
        tpb = w.turn(S / "bed.jsonl", 1000)
        loc = w.state / "location.json"
        w.write(loc, {"tz": "UTC"})
        night = {"METRICS_STOP_HOUR": "0", "METRICS_NIGHT_END_HOUR": "0", "METRICS_NOW": str(PIN)}

        def BP(sid, prompt, **env):
            return w.hook(w.payload(tpb, sid, S, "UserPromptSubmit", prompt), "prompt", env={**night, **env})

        def BT(sid):
            return w.hook(w.payload(tpb, sid, S, "PostToolUse"), "posttooluse", show=True, env=night)

        def BD(sid, prompt):
            return w.hook(w.payload(tpb, sid, S, "UserPromptSubmit", prompt), "prompt", env={"METRICS_NOW": str(PIN)})

        def set_bed(b):
            w.update(w.sitf, bed_at=b)

        def kinds(sid):
            return "".join(f"{r['kind']} " for r in w.rows(sid) if r["kind"].startswith("bed_"))

        o = BD("bed1", "go on")
        w.t("by day nothing is asked", "", w.msg(o))
        o = BP("bed1", "go on")
        w.t("the first prompt after the night hour asks", "what time would you like to go to bed?", w.msg(o))
        w.t("and nothing goes to the model for it", "", w.ctx(o))
        w.t("the ask is stamped on the evening, machine-wide", utc(PIN, "%Y-%m-%d"), w.read(w.sitf)["bed_asked_eve"])
        w.t("the next prompt does not ask again", "", w.msg(BP("bed1", "go on")))
        w.t("nor does another session the same evening", "", w.msg(BP("bed2", "go on")))
        w.t("a sentence with a number in it is an ordinary prompt", "", w.msg(BP("bed1", "11 is bedtime")))
        w.t("an hour past 23 is not a time", "", w.msg(BP("bed1", "25")))
        want = utc(PIN + 420, "%H:%M")
        o = BP("bed1", want)
        w.t("a bare HH:MM is the reply", f"bed at {want} noted", w.msg(o))
        w.t("and the model is told to acknowledge in one line",
            f"The user named a bedtime, {want}: acknowledge in one line, nothing else.", w.ctx(o))
        w.t("bed_at lands in the machine-wide clock file", "yes",
            "yes" if abs(w.read(w.sitf)["bed_at"] - PIN - 420) <= 60 else "no")
        hb = (int(utc(PIN, "%H")) + 1) % 24
        # In an hour's last minutes the next hour is inside the warning window.
        o = BP("bed1", str(hb), METRICS_BED_WARN_MIN="0")
        w.has("a bare hour is the next time the clock reads it", "^bed at [0-9][0-9]:00 noted$", w.msg(o))
        d = w.read(w.sitf)["bed_at"] - PIN
        w.t("and that is within the hour", "yes", "yes" if 0 < d <= 3600 else "no")

        set_bed(PIN + 240)
        o = BP("bed1", "go on")
        w.has("inside the warning window the minutes left are on screen", "^4 min to [0-9][0-9]:[0-9][0-9]$", w.msg(o))
        w.has("and the model gets the sitting rung's shaping instruction",
              r"Bedtime [0-9:]+ is 4 minutes away\. Shape a good stop.*Standing orders", w.ctx(o))
        w.hasnt("which never asks", r"\?", w.ctx(o))
        o = BP("bed1", "go on")
        w.t("the warning is said once", "", w.msg(o) + w.ctx(o))
        w.has("another open session says it once too, on a tool call", "^4 min to ", w.msg(BT("bed2")))

        set_bed(PIN - 60)
        o = BP("bed1", "go on")
        w.has("past the hour: the time now, and the time named", "^ok, it's [0-9:]+, you said [0-9:]+$", w.msg(o))
        w.has("the model says it once and shapes the stop",
              r"^It's [0-9:]+; the user said bed at [0-9:]+\. Say that once\. Shape a good stop.*Standing orders",
              w.ctx(o))
        o = BP("bed1", "go on")
        w.t("then silence", "", w.msg(o) + w.ctx(o))
        w.t("on tool calls too", "", w.ctx(BT("bed1")))
        w.t("every step is a crossing the measurement can read", "bed_ask bed_set bed_set bed_warn bed_past ",
            kinds("bed1"))

        want2 = utc(PIN + 600, "%H:%M")
        w.t("a new time can be named after the hour", f"bed at {want2} noted", w.msg(BP("bed1", want2)))
        set_bed(PIN + 170)
        w.has("and it re-arms the warning", "^3 min to ", w.msg(BP("bed1", "go on")))

        set_bed(PIN - 60)
        o = BD("bed3", "go on")
        w.t("a bedtime left from last night is not read out by day", "", w.msg(o) + w.ctx(o))

        loc.unlink()
        w.clock_clear()
        BP("bed4", "go on")
        wantp = tzfmt(PIN + 420, "America/Los_Angeles", "%H:%M")
        w.t("without a tz in location.json the clock is Pacific", f"bed at {wantp} noted", w.msg(BP("bed4", wantp)))
        w.clock_clear()

        # A METRICS_NOW that is not a plain integer is ignored: the hook stays
        # on the real clock and the value is never evaluated.
        pwned = S / "pwned"
        w.hook(w.payload(tpb, "bedx", S, "UserPromptSubmit", "go on"), "prompt",
               env={"METRICS_NOW": f"a[$(touch {pwned})]", "METRICS_STOP_HOUR": "24"})
        w.t("a non-integer METRICS_NOW runs nothing", "no", "yes" if pwned.exists() else "no")
        w.t("and the hook still records its session on the real clock", "yes",
            "yes" if w.read(w.shard("live", "bedx", ".json"))["updated_at"][:4] == utc(time.time(), "%Y") else "no")
        return self.done(w)

    # --- 6c. decision load never reaches the model ---------------------------------
    def section_decisions(self):
        w = self.world()
        S = w.scratch
        quiet = {"METRICS_SIT_EVERY_MIN": "0"}
        tp = w.turn(S / "decmodel.jsonl", 40000)
        ctx = w.ctx(w.hook(w.payload(tp, "decmodel", S), "prompt", env=quiet))
        w.t("below the first decision rung, nothing reaches the model", "", ctx)
        for _ in range(22):
            w.askturn(tp)
        ctx = w.ctx(w.hook(w.payload(tp, "decmodel", S), "prompt", env=quiet))
        w.hasnt("past every old decision rung, nothing about decisions reaches the model",
                "decisions pushed to the user", ctx)
        return self.done(w)

    # --- 7. the sitting line carries context and git state ----------------------
    def section_sitting_git(self):
        w = self.world()
        S = w.scratch
        repo7 = w.repo("repo7", "feat/nags")
        tp7 = w.turn(S / "sit7.jsonl", 41000)
        (repo7 / "scratch-file").touch()
        w.clock(61, 10)
        o7 = w.msg(w.hook(w.payload(tp7, "sit7", repo7), "prompt",
                          env={"METRICS_MEAL_WINDOWS": "", "METRICS_SUN_AFTER_HOUR": "24"}))
        w.has("the sitting line carries the context", "^⏱ 1h0[0-9] · context 41k", o7)
        w.has("and shows the dirty tree at its end", "^⏱ 1h0[0-9] · context 41k ⎇ 1~$", o7)
        return self.done(w)

    # --- 8. the 📦 line is stop-continuity.py's verdict, read back -------------
    def section_verdict(self):
        w = self.world()
        S = w.scratch
        repo8 = w.repo("repo8", "feat/ahead")
        tp8 = w.turn(S / "repo8.jsonl", 1000)

        def S8(sid, **env):
            return w.msg(w.hook(w.payload(tp8, sid, repo8, "Stop"), "stop", show=True,
                                env={"METRICS_STOP_HOUR": "24", **env}))

        def after_box(m):
            lines = m.split("\n")
            i = next(i for i, ln in enumerate(lines) if "📦" in ln)
            return lines[i + 1] if i + 1 < len(lines) else ""

        w.plant("stop8a", "not archivable: `feat/ahead` has no upstream (never pushed)")
        m8 = S8("stop8a")
        w.has("a planted reason is the 📦 line",
              r"^📦 not archivable: `feat/ahead` has no upstream \(never pushed\)\. \(feat/ahead stop8a\)$", m8)
        w.has("and the line under it explains it", "^→ never pushed: ", after_box(m8))
        w.plant("stop8b")
        m8b = S8("stop8b")
        w.has("a planted archivable verdict is the 📦 line", r"^📦 archivable\. \(feat/ahead stop8b\)$", m8b)
        w.hasnt("and nothing explains it", "^→ ", m8b)
        w.plant("stop8c", "not archivable: worktree dirty, 2 commit(s) unpushed")
        m8c = S8("stop8c")
        w.t("two reasons, one explanation line each", 2, sum(1 for ln in m8c.split("\n") if ln.startswith("→ ")))
        now8 = int(time.time())
        w.plant("stop8d", "archivable", now8 - 100)
        m8d = S8("stop8d", STOP_VERDICT_SINCE=str(now8))
        w.has("a verdict older than this Stop reads as did not finish",
              r"^📦 not archivable: the Stop hook did not finish\. ", m8d)
        w.has("and is explained as such", "^→ no verdict this turn: ", after_box(m8d))
        m8e = S8("stop8d", STOP_VERDICT_SINCE=str(now8 - 100))
        w.has("the same verdict at the boundary is current", r"^📦 archivable\. ", m8e)
        m8f = S8("stop8none")
        w.has("no verdict at all reads as did not finish", r"^📦 not archivable: the Stop hook did not finish\. ", m8f)
        w.plant("stop8g", "not archivable: something no explanation knows")
        w.has("an unknown reason is still shown", "something no explanation knows", S8("stop8g"))
        return self.done(w)

    # --- 9. the turns line survives a clean tree --------------------------------
    def section_turns_line(self):
        w = self.world()
        S = w.scratch
        repo9 = w.repo("repo9", "main")
        tp9 = w.turn(S / "repo9.jsonl", 1000)
        stop24 = {"METRICS_STOP_HOUR": "24"}
        o9 = w.msg(w.hook(w.payload(tp9, "show9", repo9, "Stop"), "stop", show=True, env=stop24))
        w.has("a clean tree still prints the turns line", "turn [0-9]+ · [0-9]+ sessions? this hour", o9)
        w.hasnt("and says nothing about git state", "⎇", o9)
        w.has("the session's dollars lead line 1's numbers", "^\\S+ (\\$\u2007*[0-9]+\\.[0-9]{2}|\u2007*<\\$0\\.01) ⛁ ", o9)
        (repo9 / "scratch-file").touch()
        o9b = w.msg(w.hook(w.payload(tp9, "show9b", repo9, "Stop"), "stop", show=True, env=stop24))
        w.has("a dirty tree appends git state to the same line", "turn [0-9]+ · [0-9]+ sessions? this hour ⎇ 1~", o9b)

        # --- 9b. the count: sessions typed in within the hour, agents' left out.
        def count(sid, tp, event="UserPromptSubmit", prompt="hello"):
            arg = "prompt" if event == "UserPromptSubmit" else "stop"
            w.hook(w.payload(tp, sid, repo9, event, **({"prompt": prompt} if arg == "prompt" else {})), arg, env=stop24)
            return sorted(w.read(w.sitf).get("recent") or {})

        now = int(time.time())
        w.write(w.sitf, {"sitting_start": now - 60, "last_prompt": now - 60, "recent": {"old": now - 3601, "near": now - 3000}})
        human = S / "human.jsonl"
        human.write_text(Path(tp9).read_text() + '{"type":"user","timestamp":"2026-10-05T10:00:00Z","origin":{"kind":"human"},"message":{"role":"user","content":"hi"}}\n')
        w.t("an hour-old session drops out, this one joins", ["me", "near"], count("me", human))
        w.t("a Stop keeps a session a person typed in", ["me", "near"], count("me", human, "Stop"))
        opener = S / "opener.jsonl"
        opener.write_text('{"type":"user","message":{"role":"user","content":"hello"}}\n')
        w.t("an agent's opener counts while nothing says who sent it", ["agent", "me", "near"], count("agent", opener))
        w.t("and leaves at its first Stop", ["me", "near"], count("agent", tp9, "Stop"))
        w.t("and its next prompt does not bring it back", ["me", "near"], count("agent", tp9))
        turn = w.nag_field("me", "turns")
        for tail in ("", "\n<side-sessions-event>\nIt finished.</side-sessions-event>"):
            notice = "<system-reminder>\nmerged</system-reminder>" + tail
            w.t("an app notice is not typing", ["me", "near"], count("note", human, prompt=notice))
            count("me", human, prompt=notice)
            w.t("nor is it a turn", turn, w.nag_field("me", "turns"))
        count("me", human, prompt=notice + "\nand this")
        w.t("typing beside a notice is", turn + 1, w.nag_field("me", "turns"))

        # --- 9c. a desktop chat's opener fires before its transcript exists.
        desk = S / "desk.jsonl"
        w.t("an opener with no transcript yet records nothing", ["me", "near"], count("desk", desk))

        def person(ago):
            return json.dumps({"type": "user", "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - ago)),
                               "origin": {"kind": "human"}, "message": {"role": "user", "content": "hi"}},
                              separators=(",", ":")) + "\n"

        desk.write_text(person(4000) + Path(tp9).read_text())
        w.t("a prompt over an hour old does not join at Stop", ["me", "near"], count("late", desk, "Stop"))
        desk.write_text(person(120) + Path(tp9).read_text())
        for ev, arg in (("PostToolUse", "posttooluse"), ("Stop", "stop")):
            m = w.msg(w.hook(w.payload(desk, f"desk{arg}", repo9, ev), arg, show=True, env=stop24))
            w.has(f"the first turn's {ev} counts the opener", "(?m)^turn 1 · [34] sessions this hour", m)
            w.t(f"{ev} joins at the prompt's time, not its own", now - 120, w.read(w.sitf)["recent"].get(f"desk{arg}"))
        bot = S / "bot.jsonl"
        bot.write_text(Path(tp9).read_text())
        w.hook(w.payload(bot, "bot", repo9, "PostToolUse"), "posttooluse", env=stop24)
        bot.write_text(person(60) + Path(tp9).read_text())
        w.hook(w.payload(bot, "bot", repo9, "PostToolUse"), "posttooluse", env=stop24)
        w.t("a settled agent session's transcript is not read again on a tool call", None, w.read(w.sitf)["recent"].get("bot"))
        w.hook(w.payload(bot, "bot", repo9, "Stop"), "stop", env=stop24)
        w.t("a person who types in it later joins at Stop", now - 60, w.read(w.sitf)["recent"].get("bot"))
        m = w.msg(w.hook(w.payload(desk, "deskstop", repo9, "UserPromptSubmit", prompt="/curia x"), "prompt", show=True, env=stop24))
        w.has("a curia's turn is numbered from the opener", "(?m)^🏛 turn 2$", m)
        w.has("and the last line gives the same number", "(?m)^turn 2 · ", m)
        return self.done(w)

    # --- 10. the block survives $OUT being deleted mid-run -----------------------
    # dotfiles#152: stop-continuity.py deletes the cache concurrently; the
    # display comes from memory, not a re-read of the cache file.
    def section_out_deleted(self):
        w = self.world()
        S = w.scratch
        origin = S / "origin10.git"
        w.git(S, "init", "-q", "--bare", str(origin))
        repo10 = w.repo("repo10", "main")
        w.git(repo10, "remote", "add", "origin", str(origin))
        w.git(repo10, "push", "-q", "-u", "origin", "main")
        w.git(repo10, "checkout", "-q", "-b", "feat/race")
        w.git(repo10, "commit", "-q", "--allow-empty", "-m", "work")
        w.git(repo10, "push", "-q", "-u", "origin", "feat/race")
        tp10 = w.turn(S / "race.jsonl", 1000)
        w.gh("#!/bin/sh\nsleep 0.3\necho 1\n")
        out10 = w.shard("live", "race", ".json")
        p = w.start(w.payload(tp10, "race", repo10, "Stop"), "stop", show=True, env={"METRICS_STOP_HOUR": "24"})
        deadline = time.time() + 60
        while not out10.exists() and time.time() < deadline:
            time.sleep(0.001)
        if out10.exists():
            out10.unlink()
        o10, err = p.communicate(timeout=120)
        w.has("the block still opens with $OUT removed mid-run", "^(🪙|💸)", w.msg(o10))
        w.t("$OUT was actually gone when the hook read it", "absent", "present" if out10.exists() else "absent")
        return self.done(w)

    # --- 11. calm states, and the time ladder -----------------------------------
    # DAY forces the night window shut, so a real Pacific hour past 22:00
    # cannot trip the night reason (#362, #347).
    def section_calm(self):
        w = self.world()
        S = w.scratch
        day = {"METRICS_STOP_HOUR": "24", "METRICS_NIGHT_END_HOUR": "0"}
        tp11 = w.turn(S / "calm.jsonl", 1000)

        def T(sid, **env):
            return w.msg(w.hook(w.payload(tp11, sid, S), "posttooluse", show=True, env=env))

        o11 = T("calm", **day)
        w.has("friction at zero shows its calm glyph", "^🪙⏳🌌", o11)
        w.has("decisions at zero show theirs", "🌌🧘✅ ", o11)
        w.has("and blocked shows its calm glyph", "🧘✅ \\$", o11)
        w.hasnt("a calm block carries no fourth glyph", "[🥀💀]", o11)
        tp11p = w.turn(S / "calm-prompt.jsonl", 1000)
        o11p = w.msg(w.hook(w.payload(tp11p, "calmprompt", S), "prompt", show=True))
        w.has("UserPromptSubmit renders the block too", "^(🪙|💸)", o11p)

        s = int(time.time()) - 9000
        w.write(w.sitf, {"sitting_start": s, "last_prompt": s})
        o11b = T("calm2", **day)
        w.has("2h30 earns five faces on the time ladder", "(?m)^⏱️🫩😩😫😵‍💫$", o11b)
        w.has("past the hot rung the clock turns ⏰", "(?m)⏰2h30 🧘🌌😵‍💫💀$", o11b)
        o11c = T("calm3", METRICS_SIT_HOT_RUNG="9", **day)
        w.has("and up to it the clock stays ⏱, faces unchanged", "(?m)⏱2h30 🧘🌌😵‍💫💀$", o11c)
        w.t("METRICS_SIT_HOT_RUNG moves only the clock glyph", o11b.replace("⏰", "⏱"), o11c)
        o11d = T("calm4", METRICS_SIT_HOT_RUNG="9", **day)
        w.hasnt("the old reason tail is gone", " — ", o11d)
        o11n = T("calm5", METRICS_STOP_HOUR="0", METRICS_NIGHT_END_HOUR="24", METRICS_SIT_HOT_RUNG="9")
        w.has("at night the time ladder leads with the moon", "(?m)^🌙🫩", o11n)
        s = int(time.time()) - 170 * 60
        w.write(w.sitf, {"sitting_start": s, "last_prompt": s})
        w.has("165 min earns the sixth face", "(?m)^⏱️🫩😩😫😵‍💫😵$", T("calm6", **day))
        w.sitting("calm7", 226, 5)
        w.has("a hot rung past the ladder grows it by sit_every_min", r"past 3h45\. Shape a good stop",
              w.ctx(w.hook(w.payload(tp11, "calm7", S, "UserPromptSubmit", "go"), "prompt",
                           env={"METRICS_SIT_HOT_RUNG": "6", **day})))
        w.has("and the clock glyph turns on that same rung", r"⏰3h46",
              T("calm7", METRICS_SIT_HOT_RUNG="6", **day))
        return self.done(w)

    # --- 12. PostToolUse drives the engine and may carry an injection ------------
    def section_posttooluse(self):
        w = self.world()
        S = w.scratch
        tp12 = w.turn(S / "ptu.jsonl", 40000)
        w.hook(w.payload(tp12, "ptu", S), "prompt")
        w.turn(tp12, 152000)
        o12 = w.hook(w.payload(tp12, "ptu", S), "posttooluse", show=True)
        w.has("a rung crossed by a tool call injects on that call", "Context at 152k", w.ctx(o12))
        w.t("and the injection names PostToolUse, not the prompt event", "PostToolUse",
            w.field(o12, "hookSpecificOutput", "hookEventName"))
        w.has("while the block still renders in the same object", "^💸", w.msg(o12))
        w.turn(tp12, 153000)
        o12b = w.hook(w.payload(tp12, "ptu", S), "posttooluse", show=True)
        w.t("the next tool call injects nothing -- no new rung", "", w.ctx(o12b))
        w.has("though the block is unaffected", "^💸", w.msg(o12b))
        # The repeat arm, at 3 rather than the shipped 20.
        for n in (2, 3):
            w.turn(tp12, 153000 + n)
            o12c = w.hook(w.payload(tp12, "ptu", S), "posttooluse", show=True,
                          env={"METRICS_MODEL_CONTEXT_REPEAT": "3"})
        w.has("a raised rung is said again after the repeat count",
              "for 3 tool calls: a stopping point is due", w.ctx(o12c))
        w.turn(tp12, 154000)
        o12d = w.hook(w.payload(tp12, "ptu", S), "posttooluse", show=True, env={"METRICS_MODEL_CONTEXT_REPEAT": "3"})
        w.t("and the counter resets, so it does not repeat every call", "", w.ctx(o12d))
        # A Stop takes no injection.
        tp12s = w.turn(S / "ptu-stop.jsonl", 152000)
        o12e = w.hook(w.payload(tp12s, "ptustop", S), "stop", show=True)
        w.t("a Stop never carries an additionalContext", "", w.ctx(o12e))
        # Prompts still own the counters wound by the user's rhythm.
        before = w.sit_start()
        w.hook(w.payload(tp12, "ptu", S), "posttooluse", show=True)
        w.t("a tool call leaves the sitting clock where it found it", before, w.sit_start())
        return self.done(w)

    # --- 12b. a sub-agent hand-back is a prompt event the user never typed ------
    def section_handback_prompt(self):
        w = self.world()
        S = w.scratch
        tp = w.turn(S / "hb.jsonl", 40000)
        handbacks = ('<agent-message from="a5c4cef9de807f9f4">\n[Subagent hand-back] done',
                     "\n<task-notification>\n<task-id>a1</task-id>\n</task-notification>",
                     'Another Claude session sent a message:\n<agent-message from="a1">\ndone')
        w.clock_clear()
        for hb in handbacks:
            w.hook(w.payload(tp, "hb", S, "UserPromptSubmit", prompt=hb), "prompt")
        w.t("a hand-back starts no sitting clock", "no", "yes" if w.sitf.exists() else "no")
        w.sitting("hb", 30, 5)
        before = w.read(w.sitf)
        for hb in handbacks:
            w.hook(w.payload(tp, "hb", S, "UserPromptSubmit", prompt=hb), "prompt")
        w.t("nor winds a running one", before, w.read(w.sitf))
        w.turn(tp, 152000)
        o = w.hook(w.payload(tp, "hb", S, "UserPromptSubmit", prompt=handbacks[0]), "prompt", show=True)
        w.has("though it still injects a context rung, as a tool call would", "Context at 152k", w.ctx(o))
        w.t("under the event Claude Code dispatched", "UserPromptSubmit",
            w.field(o, "hookSpecificOutput", "hookEventName"))
        typed = "<system-reminder>\nYou are operating in a git worktree.\n</system-reminder>\nwhat did it find?"
        w.hook(w.payload(tp, "hb", S, "UserPromptSubmit", prompt=typed), "prompt")
        w.t("a typed prompt winds the clock, the app's notice before it or not", "what did it find?",
            w.read(w.sitf).get("last_prompt_preview"))
        w.sitting("hb", 30, 5)
        o = w.hook(w.payload(tp, "hb", S, "UserPromptSubmit", prompt=typed.replace("what did it find?", "stay 30")),
                   "prompt", show=True)
        w.has("and `stay` behind the notice still quiets the clock", "staying 30", w.msg(o))
        return self.done(w)

    # --- 13. day decisions: counted machine-wide, never nagged (#301) -----------
    def section_day_decisions(self):
        w = self.world()
        S = w.scratch
        dayf = w.state / "metrics" / "day-decisions.json"
        tp = w.turn(S / "day-a.jsonl", 40000)
        for _ in range(22):
            w.askturn(tp)
        o13b = w.hook(w.payload(tp, "day-a", S), "prompt", show=True, env={"METRICS_SIT_EVERY_MIN": "0"})
        w.t("no day line on screen at any count", "", "".join(re.findall("☀.*", w.msg(o13b))))
        w.t("no gate line on screen at any count", "", "".join(re.findall("⚖ [0-9].*", w.msg(o13b))))
        w.t("and nothing about decisions reaches the model", "", "".join(re.findall("[0-9]* decisions.*", w.ctx(o13b))))
        w.t("but the day counter still counts", "22", w.read(dayf)["sessions"]["day-a"]["total"])
        # A gap past METRICS_DECISION_GAP_MIN anywhere starts a fresh day.
        w.update(dayf, last_prompt=int(time.time()) - 200 * 60)
        tpd = w.turn(S / "day-c.jsonl", 40000)
        w.hook(w.payload(tpd, "day-c", S), "prompt", show=True,
               env={"METRICS_DECISION_GAP_MIN": "180", "METRICS_SIT_EVERY_MIN": "0"})
        w.t("a gap past the limit clears the day, so the store holds only the new session", "day-c",
            next(iter(w.read(dayf)["sessions"]), ""))
        # A torn store (truncated, or git conflict markers) neither traces nor sticks.
        dayf.write_text('{"last_prompt": 1, "sessions": {"day-c": {"total": 1, "ju')
        for _ in range(2):
            w.hook(w.payload(tpd, "day-c", S), "prompt", show=True, env={"METRICS_SIT_EVERY_MIN": "0"})
        w.t("a truncated store is never traced", 0,
            sum(1 for ln in w.errors() if '"stage":"day_decisions"' in ln))
        w.t("and the next prompt rewrites it whole", ["day-c"], list(w.read(dayf)["sessions"]))
        return self.done(w)

    # --- 14. the nag lock never blocks the hook (dotfiles#161) -------------------
    def section_lock(self):
        w = self.world()
        S = w.scratch
        tp = w.turn(S / "lock.jsonl", 103000)
        lockdir = w.state / "metrics" / "live" / "lockcase.lock"
        lockdir.mkdir(parents=True)
        (lockdir / "meta").write_text(f"pid={os.getpid()}\nhostname={os.uname().nodename}\n")
        out14, rc14 = w.run(w.payload(tp, "lockcase", S), "posttooluse", show=True)
        w.t("a held lock never blocks the hook", 0, rc14)
        w.has("the block still renders normally", "⛁", w.msg(out14))
        nag = w.shard("live", "lockcase", ".nag.json")
        w.t("and the nag write is skipped while the lock is held", "no", "yes" if nag.is_file() else "no")
        w.t("and the wait that gave way is traced", 1,
            sum(1 for ln in w.errors() if '"stage":"nag_lock"' in ln))
        shutil.rmtree(lockdir)
        shutil.rmtree(w.state / "metrics" / "hook-errors")
        w.hook(w.payload(tp, "lockcase", S), "posttooluse", show=True)
        w.t("once the lock is free, the same session writes normally", "yes", "yes" if nag.is_file() else "no")
        w.t("and releases the lock dir behind it", "no", "yes" if lockdir.is_dir() else "no")
        return self.done(w)

    # --- 15. what followed a sitting rung ----------------------------------------
    # Each ⏱ crossing is stamped once, at the session's next prompt: minutes to
    # it, whether it was a `stay`, whether the gap ran past the sitting gap.
    def section_time_after(self):
        w = self.world()
        S = w.scratch
        tp = w.turn(S / "after.jsonl", 1000)

        def backdate(sid, minutes):
            f = w.shard("crossings", sid, ".jsonl")
            ts = utc(time.time() - minutes * 60, "%Y-%m-%dT%H:%M:%SZ")
            rows = [dict(r, ts=ts) if r["kind"] == "time" else r for r in w.rows(sid)]
            f.write_text("".join(json.dumps(r) + "\n" for r in rows))

        def after(sid):
            return "\n".join(json.dumps([r["at"], r["min"], r["stay"], r["quiet"]], separators=(",", ":"))
                             for r in w.rows(sid, "time_after"))

        def say(sid, prompt=""):
            w.hook(w.payload(tp, sid, S, "UserPromptSubmit" if prompt else "", prompt), "prompt")

        w.sitting("aft", 61, 5)
        say("aft")
        w.t("the crossing prompt stamps nothing", "", after("aft"))
        backdate("aft", 3)
        say("aft", "  Stay.")
        w.t("the next prompt stamps minutes, stay, not quiet", "[60,3,true,false]", after("aft"))
        say("aft")
        w.t("and a crossing is stamped once", 1, len(w.rows("aft", "time_after")))

        w.sitting("aft2", 61, 5)
        say("aft2")
        backdate("aft2", 40)
        say("aft2", "stay here and fix it")
        w.t("a gap past the sitting gap is quiet; a sentence is not a stay", "[60,40,false,true]", after("aft2"))

        w.sitting("aft3", 61, 5)
        say("aft3")
        backdate("aft3", 1)
        say("aft3", "/stay 30")
        w.t("`stay <minutes>` is a stay", "[60,1,true,false]", after("aft3"))
        return self.done(w)

    # --- 16. how a sitting rung's sitting ended -----------------------------------
    # A `stay <n>` keeps its minutes; each crossing gets minutes to the
    # sitting's final prompt, on Stop and at the next sitting start, and whether
    # a `stay <n>` deadline was overrun. A Stop that changes nothing appends nothing.
    def section_time_last(self):
        w = self.world()
        S = w.scratch
        tp = w.turn(S / "after.jsonl", 1000)

        def shift_ts(sid, kind, minutes):
            f = w.shard("crossings", sid, ".jsonl")
            rows = []
            for r in w.rows(sid):
                if r["kind"] == kind:
                    t0 = calendar.timegm(time.strptime(r["ts"], "%Y-%m-%dT%H:%M:%SZ"))
                    r = dict(r, ts=utc(t0 - minutes * 60, "%Y-%m-%dT%H:%M:%SZ"))
                rows.append(r)
            f.write_text("".join(json.dumps(r) + "\n" for r in rows))

        def said(sid, prompt):
            w.hook(w.payload(tp, sid, S, "UserPromptSubmit", prompt), "prompt")

        def stop(sid):
            w.hook(w.payload(tp, sid, S, "Stop"), "stop")

        def last(sid):
            return "\n".join(json.dumps([r["min_to_last"], r["overrun"]], separators=(",", ":"))
                             for r in w.rows(sid, "time_last"))

        w.sitting("end1", 61, 5)
        said("end1", "go")
        shift_ts("end1", "time", 10)
        said("end1", "stay 30")
        w.t("`stay <n>` keeps its minutes", 30, "\n".join(str(r["stay_min"]) for r in w.rows("end1", "time_after")))
        stop("end1")
        w.t("Stop stamps minutes to the last prompt, deadline not overrun", "[10,false]", last("end1"))
        stop("end1")
        w.t("and an unchanged reading is not stamped again", 1, len(w.rows("end1", "time_last")))

        w.sitting("end2", 61, 5)
        said("end2", "go")
        shift_ts("end2", "time", 15)
        said("end2", "stay 2")
        shift_ts("end2", "time_after", 5)
        stop("end2")
        w.t("a prompt past the `stay <n>` deadline is an overrun", "[15,true]", last("end2"))

        w.sitting("end3", 61, 5)
        said("end3", "go")
        shift_ts("end3", "time", 50)
        w.sitting("end4", 80, 40)
        said("end4", "back")
        w.t("the next sitting start stamps every chat, from the old last prompt", "[10,null]", last("end3"))
        return self.done(w)

    # --- 17. a live curia sitting silences the sitting nags -----------------------
    # A LIVE marker naming the session withholds the screen and model sitting
    # lines; a marker naming another session does not; counting carries on.
    def section_curia(self):
        w = self.world()
        S = w.scratch
        tp2 = w.turn(S / "sit.jsonl", 1000)
        cx = w.state / "curia" / "cx"
        cx.mkdir(parents=True)

        def iso(ago=0):
            return utc(time.time() - ago, "%Y-%m-%dT%H:%M:%SZ")

        def P(sid, tp=tp2):
            return w.hook(w.payload(tp, sid, S), "prompt")

        w.sitting("cur1", 61, 10)
        (cx / "LIVE").write_text(f"cur1 {iso()}\n")
        out17 = P("cur1")
        w.hasnt("a live curia names the session: no sitting line", "⏱ 1h0", w.msg(out17))
        w.t("and nothing reaches the model", "", w.ctx(out17))
        w.t("and the sitting is still counted", "yes", "yes" if w.sitf.is_file() else "no")
        w.sitting("cur2", 61, 10)
        w.has("a LIVE naming another session leaves this one nagging", "⏱ 1h0[0-9]", w.msg(P("cur2")))
        # Two hours must not arm the Stop hand-off block while the curia is live.
        w.sitting("cur3", 121, 10)
        (cx / "LIVE").write_text(f"cur3 {iso()}\n")
        P("cur3")
        w.t("a live curia past two hours does not arm the Stop nag", "false",
            json.dumps(w.nag_field("cur3", "since_nag")))
        w.sitting("cur4", 121, 10)
        P("cur4")
        w.t("and without one it does", "true", json.dumps(w.nag_field("cur4", "since_nag")))
        # A long pause in a live sitting stays silent; only a marker past the
        # 8-hour backstop stops silencing.
        idle = S / "idle.jsonl"
        shutil.copy(tp2, idle)
        os.utime(idle, (time.time() - 360, time.time() - 360))
        w.sitting("cur5", 61, 10)
        (cx / "LIVE").write_text(f"cur5 {iso(1800)}\n")
        w.hasnt("a sitting past 25 min with a 6 min pause stays silent", "⏱", w.msg(P("cur5", idle)))
        w.sitting("cur6", 61, 10)
        (cx / "LIVE").write_text(f"cur6 {iso(9 * 3600)}\n")
        w.has("a marker older than 8 hours no longer silences the session", "⏱ 1h0[0-9]", w.msg(P("cur6", idle)))
        # Gentle lines are held while the curia is live and said once when it is not.
        held = w.shard("live", "cur1", ".held")
        w.t("the sitting line was held, not dropped", "yes", "yes" if held.is_file() and held.stat().st_size else "no")
        time.sleep(1)
        (cx / "CLOSED").write_text(f"cur1 {iso()}\n")
        w.hook(w.payload(tp2, "cur1", S, "Stop"), "stop", show=True)
        w.t("a Stop after the close leaves the held line for the next prompt", "yes",
            "yes" if held.is_file() and held.stat().st_size else "no")
        w.has("at the close (CLOSED beside a fresh LIVE) the held sitting line is delivered",
              "⏱ 1h0[0-9]", w.msg(P("cur1")))
        w.hasnt("and not repeated on the prompt after", "⏱", w.msg(P("cur1")))
        time.sleep(1)
        (cx / "LIVE").write_text(f"cur1 {iso()}\n")
        w.sitting("cur1", 121, 10)
        w.hasnt("a newer LIVE supersedes the CLOSED: silent again", "⏱", w.msg(P("cur1")))

        # Bedtime: held, then delivered once.
        night = {"METRICS_STOP_HOUR": "0", "METRICS_NIGHT_END_HOUR": "0", "METRICS_NOW": str(PIN)}

        def BP(sid):
            return w.hook(w.payload(tp2, sid, S, "UserPromptSubmit", "go on"), "prompt", env=night)

        w.update(w.sitf, bed_at=PIN + 240, bed_asked_eve=utc(PIN, "%Y-%m-%d"))
        (cx / "LIVE").write_text(f"bed3 {iso()}\n")
        o = BP("bed3")
        w.t("a bedtime warning is silent during a live curia, which shows its turn alone", "🏛 turn 1",
            w.msg(o) + w.ctx(o))
        (cx / "LIVE").unlink()
        w.has("and delivered once at the close", "4 min to [0-9][0-9]:[0-9][0-9]", w.msg(BP("bed3")))
        w.t("and not again", "", w.msg(BP("bed3")))
        return self.done(w)

    # --- 18. a batch driver and a live curia sitting are hushed ----------------------
    # Nothing nags the model and the Stop block never asks for a hand-off; the
    # crossings are still counted and recorded.
    def section_hush(self):
        w = self.world()
        S = w.scratch
        repo = w.repo("repo", "feat/nags", origin=True)
        w.gh(GH_ONE)
        hi = w.turn(S / "hi.jsonl", 152000)
        lo = w.turn(S / "lo.jsonl", 1000)
        again = {"METRICS_MODEL_CONTEXT_REPEAT": "1"}
        items = w.state / "items"
        items.mkdir(parents=True)

        def claim(name, sid, driver=True):
            lines = ["# t", "", "## Log", "2026-11-01T09:00:00Z 1215bf76 status=open owner=agent"]
            if driver:
                lines.append("2026-11-01T09:00:01Z 1215bf76 driver=subagents")
            lines.append(f"2026-11-01T09:30:00Z {sid[:8]} status=claimed")
            (items / name).write_text("\n".join(lines) + "\n")

        def tool(sid, tp=hi):
            return w.hook(w.payload(tp, sid, repo, "PostToolUse"), "posttooluse", env=again)

        def stop(sid, tp=hi):
            w.plant(sid)
            return w.hook(w.payload(tp, sid, repo, "Stop"), "stop", show=True)

        plain = "aaaaaaaa-plain"
        w.has("a plain session past 150k is told a stopping point is due", "stopping point is due", w.ctx(tool(plain)))
        w.t("and its Stop is blocked after the crossing", "block", w.decision(stop(plain)))

        mid = w.turn(S / "mid.jsonl", 110000)
        top = w.turn(S / "top.jsonl", 205000)
        w.t("a plain session at 110k is told nothing", "", w.ctx(tool("abababab-mid", mid)))
        w.has("past 200k the agent is told to ask once about a hand-off", "ask the user once", w.ctx(tool(plain, top)))
        w.t("and the repeat is silent after that", "", w.ctx(tool(plain, top)))

        def headless(sid):
            return w.ctx(w.hook(w.payload(top, sid, repo, "PostToolUse"), "posttooluse",
                                env={**again, "CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}))

        w.hasnt("a headless session past 200k is not told to ask", "ask the user", headless("abababab-sdk"))
        w.has("and its repeat goes on, since nobody answered", "stopping point is due", headless("abababab-sdk"))

        early = "d6d6d6d6-driver"
        claim("batch6.md", early)
        w.has("a driver at 110k is still told to relay", "relay the driver now", w.ctx(tool(early, mid)))

        drv = "d0d0d0d0-driver"
        claim("batch.md", drv)
        w.has("a driver past 150k is told to relay, nothing else", "relay the driver now", w.ctx(tool(drv)))
        w.t("nor its repeat", "", w.ctx(tool(drv)))
        w.t("the driver's crossings are still recorded", "100000\n150000",
            "\n".join(str(r["at"]) for r in w.rows(drv, "context")))
        w.t("and the driver's Stop is not blocked after a crossing", "", w.decision(stop(drv)))

        drv2 = "d1d1d1d1-driver"
        claim("batch2.md", drv2)
        w.clock(121, 10)
        w.has("a driver two hours in still sees the sitting line",
              "⏱ 2h", w.msg(w.hook(w.payload(lo, drv2, repo), "prompt")))
        w.t("two hours does not arm its Stop nag", "false", json.dumps(w.nag_field(drv2, "since_nag")))
        w.t("and its Stop is not blocked", "", w.decision(stop(drv2, lo)))

        # A driver that relayed has released the item but is still hushed.
        drv4 = "d4d4d4d4-driver"
        claim("batch4.md", drv4)
        with open(items / "batch4.md", "a") as fh:
            fh.write(f"2026-11-01T09:31:00Z {drv4[:8]} driver_session=e5e5e5e5-next relayed_from={drv4[:8]}\n")
            fh.write(f"2026-11-01T10:00:00Z {drv4[:8]} status=ready\n")
        w.t("a driver that relayed away is not asked for a hand-off", "", w.decision(stop(drv4)))

        # A driver_session= line alone does not hush once the claim is closed.
        drv5 = "d5d5d5d5-driver"
        claim("batch5.md", drv5)
        with open(items / "batch5.md", "a") as fh:
            fh.write(f"2026-11-01T09:31:00Z {drv5[:8]} driver_session={drv5}\n")
            fh.write(f"2026-11-01T10:00:00Z {drv5[:8]} status=done evidence=x\n")
        w.has("a started driver that finished is nagged again", "stopping point is due", w.ctx(tool(drv5)))

        drv3 = "d2d2d2d2-driver"
        claim("batch3.md", drv3)
        with open(items / "batch3.md", "a") as fh:
            fh.write(f"2026-11-01T10:00:00Z {drv3[:8]} status=done evidence=x\n")
        w.has("a driver whose claim was closed is nagged again", "stopping point is due", w.ctx(tool(drv3)))

        # Only a claimed batch parent counts: neither half alone makes a driver.
        w.clock(121, 10)
        notparent = "e0e0e0e0-claimed"
        claim("worker.md", notparent, driver=False)
        w.has("a claimed item without a driver= line is no driver", "⏱ 2h",
              w.msg(w.hook(w.payload(lo, notparent, repo), "prompt")))
        w.has("and a driver= line claimed by another session leaves this one nagged", "stopping point is due",
              w.ctx(tool("f0f0f0f0-other")))

        cur = "c0c0c0c0-curia"
        cx = w.state / "curia" / "cx"
        cx.mkdir(parents=True)
        (cx / "LIVE").write_text(f"{cur} {utc(time.time(), '%Y-%m-%dT%H:%M:%SZ')}\n")
        w.hook(w.payload(hi, cur, repo), "prompt")
        w.t("a live curia crossing 150k is counted", "100000\n150000",
            "\n".join(str(r["at"]) for r in w.rows(cur, "context")))
        w.t("but its Stop is not blocked", "", w.decision(stop(cur)))
        w.t("a hushed curia prompt past 150k says nothing", "", w.ctx(w.hook(w.payload(hi, cur, repo), "prompt")))
        w.has("a live curia prompt shows its turn number", "(?m)^🏛 turn 3$",
              w.msg(w.hook(w.payload(hi, cur, repo), "prompt", show=True)))
        hand_back = w.payload(hi, cur, repo, "UserPromptSubmit", "<task-notification>x</task-notification>")
        w.hasnt("a hand-back is not a turn", "🏛", w.msg(w.hook(hand_back, "prompt", show=True)))
        w.has("and the next prompt is the next number", "(?m)^🏛 turn 4$",
              w.msg(w.hook(w.payload(hi, cur, repo), "prompt", show=True)))
        w.has("the prompt that opens a curia is numbered before LIVE exists", "(?m)^🏛 turn 1$",
              w.msg(w.hook(w.payload(lo, "c1c1c1c1-open", repo, "UserPromptSubmit", "/curia cx"), "prompt", show=True)))
        w.hasnt("a plain session shows no turn line", "🏛",
                w.msg(w.hook(w.payload(lo, "c2c2c2c2-plain", repo), "prompt", show=True)))
        (cx / "LIVE").unlink()
        w.has("and once the curia is gone the next prompt gets its line", "stopping point is due",
              w.ctx(w.hook(w.payload(hi, cur, repo), "prompt")))
        return self.done(w)

    # --- beyond the bash suite: what the port added ---------------------------------
    def section_failure_is_traced(self):
        """A failure never blocks the tool call and never vanishes: the hook
        exits 0, prints nothing, and leaves one line in metrics/hook-errors/."""
        w = self.world()
        S = w.scratch
        bad = S / "bad.jsonl"
        bad.write_text("not json\n")
        out, rc = w.run(w.payload(bad, "badjson", S, "PostToolUse"), "posttooluse", show=True)
        w.t("a transcript jq cannot read exits 0", 0, rc)
        w.t("and prints nothing", "", out)
        rows = [json.loads(ln) for ln in w.errors()]
        w.t("and leaves one line in the session's trace file", 1, len(rows))
        w.t("naming the hook, the event and the session", "metrics-live posttooluse badjson",
            f"{rows[0]['hook']} {rows[0]['event']} {rows[0]['session_id']}")
        w.has("and what failed", "jq exited", rows[0]["error"])
        w.t("in the session's shard", "yes",
            "yes" if (w.state / "metrics" / "hook-errors" / "ba" / "badjson.jsonl").is_file() else "no")
        return w.checks

    def section_one_part_fails(self):
        """A part that fails is traced under its own stage, and the rest of
        the run still happens: the block prints and the nag file is saved."""
        w = self.world()
        S = w.scratch
        tp = w.turn(S / "part.jsonl", 120000)
        nomeal = {"METRICS_SUN_AFTER_HOUR": "24"}
        (w.state / "outside.txt").mkdir(parents=True)  # sit_tail's open() raises
        w.sitting("part1", 61, 10)
        w.write(w.shard("live", "part1", ".nag.json"), {"time_line_sitting": w.sit_start()})
        out, rc = w.run(w.payload(tp, "part1", S, "UserPromptSubmit", "hi"), "prompt", show=True,
                        env=dict(nomeal, METRICS_MEAL_WINDOWS=""))
        stages = [json.loads(ln)["stage"] for ln in w.errors()]
        w.t("a part that raises exits 0", 0, rc)
        w.t("and is traced under its own stage", ["sitting_line"], stages)
        w.has("and the block still prints", "^(🪙|💸)", w.msg(out))
        w.t("and the nag file is still saved", 100000, w.nag_field("part1", "context_line"))
        (w.state / "outside.txt").rmdir()

        w.sitting("part2", 61, 10)
        out = w.hook(w.payload(tp, "part2", S, "UserPromptSubmit", "hi"), "prompt", show=True,
                     env=dict(nomeal, METRICS_MEAL_WINDOWS="12 0-24"))
        w.has("a malformed meal window is skipped, the good one kept", "what did you eat today", w.msg(out))
        w.t("and traced once, as a knob", 1,
            sum(1 for ln in w.errors() if '"stage":"knobs"' in ln and '"part2"' in ln))

        (w.state / "location.json").write_text('{"tz": "Not/AZone"}\n')
        out = w.hook(w.payload(tp, "part3", S, "UserPromptSubmit", "hi"), "prompt", show=True)
        w.has("a time zone that does not exist still prints the block", "^(🪙|💸)", w.msg(out))
        w.t("and is traced once", 1, sum(1 for ln in w.errors() if '"stage":"zone"' in ln))
        return w.checks

    def section_git_filter(self):
        """The git event recomputes only on a call that changed git state."""
        w = self.world()
        S = w.scratch
        tp = w.turn(S / "git.jsonl", 1000)
        cache = w.shard("live", "gitev", ".json")
        w.hook(w.payload(tp, "gitev", S, tool_input={"command": "ls -la"}), "git")
        w.t("a read-only command is filtered out", "no", "yes" if cache.exists() else "no")
        w.hook(w.payload(tp, "gitev", S, tool_input={"command": "git commit -m x"}), "git")
        w.t("a commit recomputes the cache", "yes", "yes" if cache.exists() else "no")
        return self.done(w)

    # --- concurrency (dotfiles#161) ---------------------------------------------
    # Finding 1: one lock spans the nag file's read, change and write, so a run
    # in flight beside another reads what that one wrote, never a stale copy.
    def section_nag_lock(self):
        w = self.world()
        S = w.scratch
        tp = w.turn(S / "lock.jsonl", 1000)
        sid = "lock1"
        nagf = w.shard("live", sid, ".nag.json")
        lock = w.state / "metrics" / "live" / f"{sid}.lock"
        lock.mkdir(parents=True)
        (lock / "meta").write_text(f"pid={os.getpid()}\nhostname={os.uname().nodename}\n")
        p = w.start(w.payload(tp, sid, S, "SubagentStop"), "subagentstop",
                    env={"METRICS_NAG_LOCK_WAIT_MS": "60000"})
        time.sleep(1.5)
        w.t("a run waits while another holds the session's nag lock", "None", p.poll())
        w.t("and has written no nag file yet", "no", "yes" if nagf.exists() else "no")
        planted = {"context_line": 200000, "context_rungs": 3, "nag_pending": True}
        w.write(nagf, planted)
        shutil.rmtree(lock)
        _, err = p.communicate(timeout=60)
        w.t("the waiting run wrote nothing to stderr", "", err)
        w.t("its read came after the other run's write", "3", w.nag_field(sid, "context_rungs"))
        w.t("so a pending nag stays pending", "True", w.nag_field(sid, "nag_pending"))
        w.t("and the spent rung stays spent", "200000", w.nag_field(sid, "context_line"))
        w.t("the run releases the lock", "no", "yes" if lock.exists() else "no")

        # Past the bounded wait the run goes on as before: it never hangs the
        # session, and skips the write rather than clobber the holder's.
        lock.mkdir()
        (lock / "meta").write_text(f"pid={os.getpid()}\nhostname={os.uname().nodename}\n")
        w.write(nagf, dict(planted, marker=1))
        t0 = time.monotonic()
        w.hook(w.payload(tp, sid, S, "SubagentStop"), "subagentstop", env={"METRICS_NAG_LOCK_WAIT_MS": "200"})
        w.t("a run that waited out the lock still finishes", "yes", "yes" if time.monotonic() - t0 < 30 else "no")
        w.t("and leaves the holder's nag file alone", "1", w.nag_field(sid, "marker"))
        w.t("and the holder's lock in place", "yes", "yes" if lock.exists() else "no")
        w.t("and traces the wait that gave way", 1,
            sum(1 for ln in w.errors() if '"stage":"nag_lock"' in ln))
        shutil.rmtree(lock)
        shutil.rmtree(w.state / "metrics" / "hook-errors")

        # A prompt takes the day counter's lock too: never inside the nag lock,
        # since state.py holds one lock at a time, so neither is left behind.
        w.hook(w.payload(tp, sid, S, "UserPromptSubmit", prompt="go on"), "prompt")
        w.t("a prompt leaves no nag lock behind", "no", "yes" if lock.exists() else "no")
        w.t("nor the day counter's", "no",
            "yes" if (w.state / "metrics" / "day-decisions.json.lock").exists() else "no")
        w.t("and still counts the day", "yes",
            "yes" if (w.state / "metrics" / "day-decisions.json").exists() else "no")
        return self.done(w)

    # Under load the nag lock must hold (claude batch 2026-12-12 item 4): a Stop
    # in the state repo runs git status there, seconds on a loaded machine, and
    # with that inside the lock every run of the session queued behind it gave
    # up and skipped its save. git is made slow here, and the runs behind the
    # Stop wait a shorter bound than it takes: none may give way.
    def section_nag_lock_load(self):
        w = self.world()
        S = w.scratch
        repo = S / "staterepo"
        (repo / "state" / "global").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(repo)], check=True,
                       env=dict(w.env, PATH=os.environ.get("PATH", "")))
        mark = S / "git-status-started"
        real_git = shutil.which("git")
        slow = w.bin / "git"
        slow.write_text("#!/bin/sh\n"
                        'case " $* " in *" status "*) : > "$SLOW_GIT_MARK"; sleep 3;; esac\n'
                        f'exec "{real_git}" "$@"\n')
        slow.chmod(0o755)
        env = {"CLAUDE_STATE_REPO": str(repo), "SLOW_GIT_MARK": str(mark),
               "METRICS_NAG_LOCK_WAIT_MS": "1000"}
        sid = "load1"
        tp = w.turn(S / "load.jsonl", 1000)
        stop = w.start(w.payload(tp, sid, repo, "Stop"), "stop", env=env)
        deadline = time.monotonic() + 60
        while not mark.exists() and stop.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        w.t("the Stop reached its git status", "yes", "yes" if mark.exists() else "no")
        runs = [w.start(w.payload(tp, sid, repo, hook), ev, env=env)
                for ev, hook in [("subagentstop", "SubagentStop"), ("posttooluse", "PostToolUse")] * 3]
        for p in [stop] + runs:
            _, err = p.communicate(timeout=120)
            w.t("each run wrote nothing to stderr", "", err)
            w.t("and exited clean", 0, p.returncode)
        traced = [ln for f in glob.glob(f"{repo}/state/global/metrics/hook-errors/*/*.jsonl")
                  for ln in Path(f).read_text().splitlines()]
        w.t("no run behind the Stop gave up the lock and skipped its save", 0,
            sum(1 for ln in traced if '"stage":"nag_lock"' in ln))
        w.t("nor traced any other error", "[]", str(traced))
        w.t("the session's nag file is saved", "yes",
            "yes" if (repo / "state" / "global" / "metrics" / "live" / sid[:2] / f"{sid}.nag.json").is_file()
            else "no")
        return self.done(w)

    # Finding 3: the transcript is appended while hooks run; a last line caught
    # mid-write must not drop the event.
    def section_torn_transcript(self):
        w = self.world()
        S = w.scratch
        tp = w.turn(S / "torn.jsonl", 1000)
        with open(tp, "a") as fh:
            fh.write('{"type":"user","message":{"role":"us')
        sub = S / "torn" / "subagents" / "agent-a1.jsonl"
        sub.parent.mkdir(parents=True)
        w.turn(sub, 500)
        with open(sub, "a") as fh:
            fh.write('{"type":"assist')
        w.clock_clear()
        w.hook(w.payload(tp, "torn1", S, "UserPromptSubmit", prompt="go on"), "prompt")
        cache = w.shard("live", "torn1", ".json")
        w.t("a torn last line still writes the cache", "yes", "yes" if cache.exists() else "no")
        w.t("from this event", "prompt", w.read(cache).get("last_event") if cache.exists() else "")
        w.t("and the prompt still winds the sitting clock", "yes", "yes" if w.sit_start() else "no")
        w.t("the transcript itself is untouched", "yes",
            "yes" if Path(tp).read_text().endswith('"role":"us') else "no")

        return self.done(w)

    def test_git_state_failure_keeps_the_start_sha(self):
        """git_state raises partway (traced by soft() in the run): the cached
        start SHA still reaches write_cache, so `commits` keeps counting from
        where the session began rather than from the current HEAD."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("metrics_live_under_test", HOOK)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        tmp = tempfile.mkdtemp(prefix="metrics-live-test-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        cache = Path(tmp) / "cache.json"
        cache.write_text(json.dumps({"start_sha": "abc123"}) + "\n")
        h = mod.Hook.__new__(mod.Hook)
        h.out, h.work_root, h.work_branch = str(cache), tmp, "main"

        def boom(_root):
            raise RuntimeError("dirty_paths failed")
        real = mod.state.dirty_paths
        mod.state.dirty_paths = boom
        self.addCleanup(setattr, mod.state, "dirty_paths", real)
        with self.assertRaises(RuntimeError):
            h.git_state()
        self.assertEqual("abc123", h.start_sha)

    def test_a_hand_off_module_that_will_not_load_does_not_end_the_stop(self):
        """lib/handoff.py missing on a partial install: the Stop's other reads
        stand, the failure is traced, and no hand-off is asked for."""
        import importlib.util
        from unittest import mock
        spec = importlib.util.spec_from_file_location("metrics_live_under_test", HOOK)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        tmp = tempfile.mkdtemp(prefix="metrics-live-test-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        h = mod.Hook.__new__(mod.Hook)
        h.sid, h.sdir, h.work_root, h.work_branch, h.reasons, h.arch_lines = "aaaa0001-stop", tmp, tmp, "main", "", []
        h.archivable = lambda: True
        with mock.patch.dict(sys.modules, {"handoff": None}), mock.patch.object(mod, "trace") as traced:
            written, line = h.stop_read()
        self.assertTrue(written, "read as written, so the nag does not block")
        self.assertIn("unreadable", line)
        self.assertEqual("handed", traced.call_args[0][0])

    def test_compute_raises_on_a_vanished_transcript(self):
        """A transcript gone between run()'s check and compute() is no torn
        line: compute raises, so the event drops and the cache stays, rather
        than parse an empty file as a session with no turns."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("metrics_live_under_test", HOOK)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        tmp = tempfile.mkdtemp(prefix="metrics-live-test-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        h = mod.Hook.__new__(mod.Hook)
        h.tp, h.sid, h.now = f"{tmp}/gone.jsonl", "gone1", "2026-01-01T00:00:00Z"
        h.work_repo = h.work_branch = h.cwd = ""
        real = mod.time.sleep
        mod.time.sleep = lambda _s: None
        self.addCleanup(setattr, mod.time, "sleep", real)
        with self.assertRaises(mod.Failed):
            h.compute()

    def test_guard_denials_read_languette_record_from_its_state_dir(self):
        """claude#363: call id -> denying guards, from the record under
        $XDG_STATE_HOME/languette (the file and its .1); silent and ask
        verdicts, torn lines and a missing record add nothing."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("metrics_live_under_test", HOOK)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        tmp = tempfile.mkdtemp(prefix="metrics-live-test-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        from unittest import mock
        patch = mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp})
        patch.start()
        self.addCleanup(patch.stop)
        self.assertEqual({}, mod.guard_denials("s1"))
        d = Path(tmp) / "languette"
        d.mkdir()

        def rec(call, verdict, *guards, session="s1"):
            return json.dumps({"session": session, "call": call, "verdict": verdict, "findings": [
                {"guard": g, "decision": "deny"} for g in guards] + [{"guard": "other", "decision": "none"}]},
                separators=(",", ":")) + "\n"
        (d / "decisions.jsonl.1").write_text(rec("old", "deny", "guard-a"))
        (d / "decisions.jsonl").write_text(rec("c1", "deny", "guard-b", "guard-c") + rec("c2", "silent")
                                          + rec("c3", "ask", "guard-d") + '{"verdict":"deny", torn\n'
                                          + rec("c4", "deny", "guard-e", session="other")
                                          + rec("c1", "deny", "guard-f", "guard-b"))
        self.assertEqual({"old": ["guard-a"], "c1": ["guard-b", "guard-c", "guard-f"]},
                         mod.guard_denials("s1"))

    SECTIONS = [n for n in list(locals()) if n.startswith("section_")]

    def test_sections(self):
        with concurrent.futures.ThreadPoolExecutor(len(self.SECTIONS)) as ex:
            futures = {name: ex.submit(getattr(self, name)) for name in self.SECTIONS}
        for name, fut in futures.items():
            with self.subTest(section=name):
                fut.result()


if __name__ == "__main__":
    unittest.main()
