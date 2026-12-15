#!/usr/bin/env bash
# Tests for session-metrics.jq: the cost derivation (dotfiles#363) and
# context_peak (dotfiles#294).
# Run: bash hooks/session-metrics.test.sh
#
# Cost: every model this corpus actually uses has a price entry, and the
# entry is the list price. The bug this half of the suite exists to stop
# recurring is silent: a model with no entry fell through to a *cheaper*
# fallback, so the record read as a real dollar figure while being half the
# true one. Nothing in the record said so. So the assertions below are exact
# hand-computable dollars per model, not "greater than zero".
#
# context_peak: the one number in that file that claims to say how full the
# model's context window got. Four properties, all of them things #294 found
# wrong or unproven:
#   resident      a request's occupancy is its whole prompt (uncached input,
#                 cache reads, cache writes) plus the response it produced
#   main chain    a Task agent's requests carry isSidechain and are its window,
#                 not this session's, so they never set the peak
#   peak          the largest request wins, not the last one -- a window that
#                 was reset mid-session still reports how full it had been
#   no usage      a transcript with no assistant usage reports 0, not null
#
# The rest of the jq -- decisions, friction, verdict, timing -- is not covered
# here.
set -uo pipefail

HOOKS="$(cd "$(dirname "$0")" && pwd)"
JQF="$HOOKS/session-metrics.jq"
JQPROG="$JQF"
pass=0; fail=0
S=$(mktemp -d); trap 'rm -rf "$S"' EXIT
SCRATCH="$S"

eq() { # eq <what> <expected> <got>
  if [ "$2" = "$3" ]; then pass=$((pass + 1))
  else fail=$((fail + 1)); printf 'FAIL: %s\n  want [%s]\n  got  [%s]\n' "$1" "$2" "$3"; fi
}

# One assistant message on $1, with 1M tokens in every usage bucket, so the
# cost this script reports IS the per-MTok price sheet, readable by eye.
mtok_msg() {
  jq -cn --arg m "$1" --arg u "$2" '{
    type: "assistant", uuid: $u, timestamp: "2026-09-22T00:00:00.000Z",
    message: {model: $m, role: "assistant",
              content: [{type: "text", text: "x"}],
              usage: {input_tokens: 1000000, output_tokens: 1000000,
                      cache_read_input_tokens: 1000000,
                      cache_creation: {ephemeral_1h_input_tokens: 1000000}}}}'
}

# The cost this transcript derives, per model.
costs() { # costs <transcript>
  jq -s --arg sid s --arg repo r --arg branch b --arg cwd / --arg now n \
     -f "$JQF" "$1" | jq -c '.session.cost_usd_by_model'
}

# --- the price sheet, one model at a time -------------------------------------
# input 1x + 1h cache creation 2x + cache read (the model's rate) + output 1x,
# all at 1 MTok each. Fable 5.1 and Mythos 5.1 price cache reads at a flat
# $0.25/MTok; everything else is 0.1x base input.
#   fable-5-1   10 + 20 + 0.25 + 50 = 80.25
#   fable-5     10 + 20 + 1.00 + 50 = 81
#   opus-5       5 + 10 + 0.50 + 25 = 40.5
#   sonnet-5     2 +  4 + 0.20 + 10 = 16.2
#   sonnet-4-6   3 +  6 + 0.30 + 15 = 24.3
#   haiku-4-5    1 +  2 + 0.10 +  5 = 8.1
while read -r model expected; do
  mtok_msg "$model" one > "$S/one.jsonl"
  eq "$model is priced at list" "{\"$model\":$expected}" "$(costs "$S/one.jsonl")"
done <<'SHEET'
claude-fable-5-1 80.25
claude-fable-5 81
claude-opus-5 40.5
claude-sonnet-5 16.2
claude-sonnet-4-6 24.3
claude-haiku-4-5-20251001 8.1
SHEET

# --- an unknown model reads as expensive, never as free -----------------------
# The fallback has to be the top of the price sheet. When it was Opus, every
# fable session in the corpus was reported at half price with no signal.
mtok_msg claude-notyetreleased-9 one > "$S/new.jsonl"
eq 'an unrecognised model falls back to the most expensive tier' \
   '{"claude-notyetreleased-9":81}' "$(costs "$S/new.jsonl")"

# --- more than one model in a session is priced per model and summed ----------
mtok_msg claude-fable-5-1 a  > "$S/two.jsonl"
mtok_msg claude-sonnet-5  b >> "$S/two.jsonl"
eq 'each model is priced at its own rate' \
   '{"claude-fable-5-1":80.25,"claude-sonnet-5":16.2}' "$(costs "$S/two.jsonl")"
eq 'the session total is their sum' '96.45' \
   "$(jq -s --arg sid s --arg repo r --arg branch b --arg cwd / --arg now n \
        -f "$JQF" "$S/two.jsonl" | jq -c '.session.cost_usd')"

# --- a session with no assistant turn costs nothing ---------------------------
printf '%s\n' '{"type":"queue-operation","operation":"enqueue","timestamp":"2026-09-22T00:00:00.000Z","content":"hi"}' > "$S/none.jsonl"
eq 'no assistant turns, no cost' '0' \
   "$(jq -s --arg sid s --arg repo r --arg branch b --arg cwd / --arg now n \
        -f "$JQF" "$S/none.jsonl" | jq -c '.session.cost_usd')"

# amsg <file> <input> <cache_read> <cache_creation> <output> [sidechain]
amsg() {
  jq -nc --arg ts "2026-09-09T10:00:00.000Z" \
    --argjson i "$2" --argjson r "$3" --argjson c "$4" --argjson o "$5" \
    --argjson sc "${6:-false}" --arg u "req-$(wc -l < "$1" | tr -d ' ')" \
    '{type:"assistant", timestamp:$ts, requestId:$u, isSidechain:$sc,
      message:{model:"claude-opus-5", role:"assistant",
               content:[{type:"text", text:"ok"}],
               usage:{input_tokens:$i, cache_read_input_tokens:$r,
                      cache_creation_input_tokens:$c, output_tokens:$o}}}' >> "$1"
}

peak() {  # peak <transcript>
  jq -s --arg sid t --arg repo r --arg branch b --arg cwd . \
    --arg now "2026-09-09T11:00:00Z" --arg slug s \
    -f "$JQPROG" "$1" | jq -r '.session.context_peak'
}

# --- resident: every part of the prompt, and the response -------------------
tp="$SCRATCH/resident.jsonl"; : > "$tp"
amsg "$tp" 100 5000 400 60
eq "prompt parts and response all count" 5560 "$(peak "$tp")"

# --- main chain: a subagent's window is not this session's ------------------
tp="$SCRATCH/sidechain.jsonl"; : > "$tp"
amsg "$tp" 0 20000 0 0
amsg "$tp" 0 900000 0 0 true
eq "a sidechain request never sets the peak" 20000 "$(peak "$tp")"

# --- peak: the fullest request, not the last -------------------------------
tp="$SCRATCH/peak.jsonl"; : > "$tp"
amsg "$tp" 0 150000 0 0
amsg "$tp" 0 12000 0 0
eq "a reset window still reports its peak" 150000 "$(peak "$tp")"

# --- no usage: 0, never null ----------------------------------------------
tp="$SCRATCH/empty.jsonl"
jq -nc '{type:"queue-operation", operation:"enqueue",
         timestamp:"2026-09-09T10:00:00.000Z", sessionId:"t", content:"go on"}' > "$tp"
eq "no assistant usage reads 0" 0 "$(peak "$tp")"

# --- curia_refs: prompts name a curia; tool calls only read one -------------
# The Stop hook stamps the floor on every curia this list names. A
# `cat`/`ls`/Read of a curia's file is not a sitting on it, so tool commands
# and file paths never count (PR #388, design pass).
refs() {  # refs <transcript>
  jq -s --arg sid t --arg repo r --arg branch b --arg cwd . \
    --arg now "2026-09-09T11:00:00Z" --arg slug s \
    -f "$JQPROG" "$1" | jq -c '.session.curia_refs'
}
prompt() {  # prompt <transcript> <text>
  jq -nc --arg c "$2" '{type:"queue-operation", operation:"enqueue",
    timestamp:"2026-09-09T10:00:00.000Z", sessionId:"t", content:$c}' >> "$1"
}
tool() {  # tool <transcript> <name> <input-json>
  jq -nc --arg n "$2" --argjson i "$3" '{type:"assistant", uuid:("u" + $n),
    timestamp:"2026-09-09T10:00:01.000Z",
    message:{model:"claude-opus-5", role:"assistant",
             content:[{type:"tool_use", id:"t", name:$n, input:$i}]}}' >> "$1"
}
tp="$SCRATCH/curia-named.jsonl"; : > "$tp"
prompt "$tp" "confer one-question, then /curia two-question"
prompt "$tp" "see state/global/curia/one-question/roll.md again"
eq "a prompt names a curia, once each, in first-named order" \
  '["one-question","two-question"]' "$(refs "$tp")"

tp="$SCRATCH/curia-read.jsonl"; : > "$tp"
prompt "$tp" "what is open on the board?"
tool "$tp" Bash '{"command":"cat state/global/curia/one-question/roll.md; ls state/global/curia/"}'
tool "$tp" Read '{"file_path":"/x/state/global/curia/two-question/roll.md"}'
eq "a cat, ls or Read of a roll names nothing" '[]' "$(refs "$tp")"

# prompt_span_seconds: first human prompt to last, the denominator of
# decisions per session-hour. One prompt has no span; agent work after the
# last prompt does not extend it.
enq() {  # enq <transcript> <timestamp>
  jq -nc --arg ts "$2" '{type:"queue-operation", operation:"enqueue",
    timestamp:$ts, sessionId:"t", content:"go"}' >> "$1"
}
span() {
  jq -s --arg sid t --arg repo r --arg branch b --arg cwd . --arg now n \
     -f "$JQF" "$1" | jq -c '.session.prompt_span_seconds'
}
tp="$SCRATCH/span.jsonl"; : > "$tp"
enq "$tp" "2026-09-09T10:00:00.000Z"
eq "one prompt has no span" '0' "$(span "$tp")"
enq "$tp" "2026-09-09T11:10:00.000Z"
jq -nc '{type:"assistant", timestamp:"2026-09-09T12:00:00.000Z", requestId:"late",
  message:{model:"claude-opus-5", role:"assistant", content:[],
           usage:{input_tokens:1, output_tokens:1}}}' >> "$tp"
eq "first prompt to last, not to the agent's last event" '4200' "$(span "$tp")"

# Friction counts only the user's own prompts. Sub-agent hand-backs and
# injected system content are enqueued like prompts but are not the user
# speaking (card 17910117682e4cdfd8: 16 agora "rebukes" were all hand-backs).
fq() { jq -nc --arg c "$1" '{type:"queue-operation", operation:"enqueue",
  timestamp:"2026-09-22T00:00:01.000Z", content:$c}'; }
fa() { jq -nc '{type:"assistant", uuid:"a", timestamp:"2026-09-22T00:00:00.000Z",
  message:{model:"m", role:"assistant", content:[{type:"text", text:"Done."}]}}'; }
fric() { # fric <enqueued content> -> friction total
  { fq "please fix the thing"; fa; fq "$1"; fa; } \
    | jq -s --arg sid t --arg repo r --arg branch b --arg cwd . --arg now n \
        -f "$JQF" | jq -c '.session.friction.total'
}
# claude#200: a rebuke with no assistant reply after it still scores.
fric_tail() { # fric_tail <final human turn> -> friction total, no reply after it
  { fq "please fix the thing"; fa; fq "$1"; } \
    | jq -s --arg sid t --arg repo r --arg branch b --arg cwd . --arg now n \
        -f "$JQF" | jq -c '.session.friction.total'
}
eq "rebuke followed by a reply (#200 row 1)" '1' "$(fric "you idiot")"
eq "rebuke with no reply after it (#200 row 2)" '1' "$(fric_tail "you idiot")"
eq "calm last turn with no reply is not friction" '0' "$(fric_tail "thanks, looks good")"
eq "a real rebuke counts" '1' "$(fric "no, that's not what I asked for")"
eq "a task-notification is not a rebuke" '0' "$(fric "<task-notification>no, that's not what I asked for</task-notification>")"
eq "an agent-message is not a rebuke" '0' "$(fric "<agent-message from=x>no, that's not what I asked for</agent-message>")"
eq "a system-reminder is not a rebuke" '0' "$(fric "<system-reminder>no, that's not what I asked for</system-reminder>")"
eq "a cross-session-message is not a rebuke" '0' "$(fric '<cross-session-message from="x">no, that is NOT what I asked for, you idiot</cross-session-message>')"
eq "another session's message is not a rebuke" '0' "$(fric $'Another Claude session sent a message:\nno, that is NOT what I asked for, you idiot')"
eq "a skill body is not a rebuke" '0' "$(fric $'Base directory for this skill: /x\nNEVER MUST ALWAYS, no, that is not what I asked for')"
eq "a sub-agent hand-back is not a rebuke" '0' "$(fric $'[Subagent hand-back] you idiot, NEVER MUST ALWAYS')"
eq "a task-notification then a reminder is not a rebuke" '0' "$(fric $'<task-notification>\nsummary\n</task-notification>\n<system-reminder>\nHIGH SSRF IDOR\n</system-reminder>')"
eq "a rebuke that mentions a hand-back mid-text still counts" '1' "$(fric "no, that is not what I asked for, the [Subagent hand-back] was wrong")"

# Rebukes the 2026-10 sample showed going uncounted. Each is a real phrasing
# (shortened) and must count; the calm lines beside them must not.
for r in "ugh...that's a bit of a toil change for me." \
         "Don't fucking create labels without having a design conversation with me!  That's ad hoc changing loop 2!!!" \
         "don't undi it either!" "wtf" "WTF, this PR is huge." "DAMMIT.  That is wrong." \
         "I hate that!  Do an assessment and don't just hedge." "*Sigh*  Please check the comments." \
         "this isn't quite what I asked." "I asked a question" "why didn't you resolve the thread?" \
         "I've asked for this twice already and it's still wrong." "arg!  Please try again." \
         "I'm so pissed" "that's too much shit that doesn't matter"; do
  eq "rebuke counts: $r" '1' "$(fric "$r")"
done
for c in "Don't worry about the npm deprecation." "I asked for it because we had a gap." \
         "The issue is NOT in the parser, it is in the lexer." "hello, can you continue?" \
         "Make it so, yes!" "Don't forget to rerun it, thanks!" "Stop there for now, great work!" \
         "why did you pick the second option?" "Never mind!" "Don't worry!" \
         "the mistake in the lexer is a missing escape" "the archive said that before"; do
  eq "calm stays calm: $c" '0' "$(fric "$c")"
done

# Prompts a script or the harness wrote are not the user speaking, however
# loud their capitals.
for c in "Review this change for security vulnerabilities. CRITICAL HIGH MEDIUM" \
         "## Why  NEVER MUST SHOULD"; do
  eq "automated prompt is not a rebuke: $c" '0' "$(fric "$c")"
done
# A paste is not the user speaking; the words typed after it are.
eq "a pasted block is not a rebuke" '0' "$(fric $'<pasted_content id="a">\nNEVER, you idiot\n</pasted_content>')"
eq "words after a paste still count" '1' "$(fric $'<pasted_content id="a">\nlog\n</pasted_content>\nyou idiot, I said revert it')"

# A script-driven session (`claude -p`, the SDK) holds only prompts a program
# wrote. The prompt record says so: promptSource "sdk" and no origin object. A
# person's prompt in the desktop app carries origin.kind "human", a
# notification its own origin.
pu() { # pu <text> [origin json] -> a user prompt record the way the SDK writes it
  jq -nc --arg c "$1" --argjson o "${2:-null}" '{type:"user", uuid:"p", isSidechain:false,
    timestamp:"2026-09-22T00:00:01.000Z", promptSource:"sdk", turnOrigin:"sdk",
    message:{role:"user", content:$c}} | if $o != null then . + {origin:$o} else . end'
}
sdk_fric() { # sdk_fric <prompt> [origin json] -> friction total, the prompt record written after its enqueue
  { fq "$1"; pu "$1" "${2:-null}"; fa; } \
    | jq -s --arg sid t --arg repo r --arg branch b --arg cwd . --arg now n \
        -f "$JQF" | jq -c '.session.friction.total'
}
grader=$'You grade one answer. Read the situation and the agent\'s answer, then reply with JSON.\nANSWER, SITUATION, JSON'
eq "a script-driven prompt is not a rebuke" '0' "$(sdk_fric "$grader")"
eq "the same text from a person at the desktop is" '1' "$(sdk_fric "$grader" '{"kind":"human"}')"
eq "a script-driven prompt that is plainly angry is still not the user" '0' "$(sdk_fric "you idiot, no, that is not what I asked for")"
eq "a person's rebuke in a desktop session counts" '1' "$(sdk_fric "you idiot, no, that is not what I asked for" '{"kind":"human"}')"
# One human prompt among the sdk ones, and the session is a person's: both
# prompts are read as before (the grader's capitals and the rebuke).
eq "a session with one human prompt is read as before" '2' \
   "$({ fq "$grader"; pu "$grader"; fa; fq "you idiot"; pu "you idiot" '{"kind":"human"}'; fa; } \
      | jq -s --arg sid t --arg repo r --arg branch b --arg cwd . --arg now n -f "$JQF" | jq -c '.session.friction.total')"
# A prompt record with no promptSource (an older or resumed transcript) among
# sdk ones keeps the session a person's: both prompts are read as before.
eq "a prompt record without promptSource among sdk ones keeps the session a person's" '2' \
   "$({ fq "$grader"; pu "$grader"; fa; fq "you idiot"; pu "you idiot" | jq -c 'del(.promptSource, .turnOrigin)'; fa; } \
      | jq -s --arg sid t --arg repo r --arg branch b --arg cwd . --arg now n -f "$JQF" | jq -c '.session.friction.total')"
# A harness that types a person's words as "sdk" with no origin, but marks the
# turn human, is still the user speaking.
eq "an sdk prompt whose turnOrigin is human still counts" '1' \
   "$({ fq "you idiot, revert it"; pu "you idiot, revert it" | jq -c '.turnOrigin="human"'; fa; } \
      | jq -s --arg sid t --arg repo r --arg branch b --arg cwd . --arg now n -f "$JQF" | jq -c '.session.friction.total')"
# The skip covers events no text produced too: an assistant reply that opens
# "Fair, ..." counts as a correction in a person's session, not in a
# script-driven one.
fa_text() { jq -nc --arg t "$1" '{type:"assistant", uuid:"a", timestamp:"2026-09-22T00:00:00.000Z",
  message:{model:"m", role:"assistant", content:[{type:"text", text:$t}]}}'; }
fa_right() { jq -nc '{type:"assistant", uuid:"a", timestamp:"2026-09-22T00:00:00.000Z",
  message:{model:"m", role:"assistant", content:[{type:"text", text:"Fair, I missed the rollback step."}]}}'; }
retract_total() { # retract_total <origin json or null> -> friction total
  { fq "now do the rollback step"; pu "now do the rollback step" "$1"; fa_right; } \
    | jq -s --arg sid t --arg repo r --arg branch b --arg cwd . --arg now n -f "$JQF" | jq -c '.session.friction.total'
}
eq "a reply opening 'Fair' in a script-driven session is no event" '0' "$(retract_total null)"
eq "the same reply in a person's session is an event" '1' "$(retract_total '{"kind":"human"}')"
# The agent's own "my mistake" is no self-report in a script-driven session either.
self_total() { # self_total <origin json or null> -> friction.self_report
  { fq "now do the rollback step"; pu "now do the rollback step" "$1"; fa_text "My mistake, the answer is B."; } \
    | jq -s --arg sid t --arg repo r --arg branch b --arg cwd . --arg now n -f "$JQF" | jq -c '.session.friction.self_report'
}
eq "a self-report in a script-driven session is not recorded" '0' "$(self_total null)"
eq "the same self-report in a person's session is" '1' "$(self_total '{"kind":"human"}')"
# A notification has an origin object, so it is not a script-driven prompt.
eq "a notification among sdk prompts keeps the session a person's" '1' \
   "$({ fq "$grader"; pu "$grader"; fa; pu "done" '{"kind":"task-notification"}'; } \
      | jq -s --arg sid t --arg repo r --arg branch b --arg cwd . --arg now n -f "$JQF" | jq -c '.session.friction.total')"

# A tool that prints the user's words back AFTER the turn (a hand-off note, a
# log) must not erase the turn; a tool result printed BEFORE it still strips a
# pasted line.
tool_out() { jq -nc --arg t "$1" '{type:"user", uuid:"t", timestamp:"2026-09-22T00:00:01.000Z",
  message:{role:"user", content:[{type:"tool_result", tool_use_id:"x", content:$t}]}}'; }
eq "words echoed by a later tool result still count" '1' \
   "$({ fq "please fix the thing"; fa; fq "I'm so fucking pissed"; fa; tool_out "I'm so fucking pissed"; } \
      | jq -s --arg sid t --arg repo r --arg branch b --arg cwd . --arg now n -f "$JQF" | jq -c '.session.friction.total')"
eq "a line pasted from earlier tool output is still stripped" '0' \
   "$({ fq "please fix the thing"; tool_out "I'm so fucking pissed"; fa; fq "I'm so fucking pissed"; fa; } \
      | jq -s --arg sid t --arg repo r --arg branch b --arg cwd . --arg now n -f "$JQF" | jq -c '.session.friction.total')"

# --- sub-agent transcripts price into cost and tokens -------------------------
# A sub-agent's requests live in their own file, never in the session's. The
# callers hand them over as --slurpfile subs; a request id seen in both is
# counted once.
main="$S/sub-main.jsonl"; sub="$S/sub-agent.jsonl"
mtok_msg claude-opus-4-8 m1 | jq -c '. + {requestId:"r1"}' > "$main"
{ mtok_msg claude-opus-4-8 s1 | jq -c '. + {requestId:"r2", isSidechain:true}'
  mtok_msg claude-opus-4-8 m1 | jq -c '. + {requestId:"r1", isSidechain:true}'; } > "$sub"
sess() { jq -s "$@" --arg sid s --arg repo r --arg branch b --arg cwd / --arg now n -f "$JQF" "$main"; }
alone=$(sess | jq -c '.session|[.cost_usd,.subagent_turns,.assistant_turns]')
with=$(sess --slurpfile subs "$sub" | jq -c '.session|[.cost_usd,.subagent_turns,.assistant_turns]')
one=$(echo "$alone" | jq '.[0]')
eq "no sub-agent file: cost as before, no sub-agent turns" "[$one,0,1]" "$alone"
eq "sub-agent request is added, a duplicate id is not; main turns unchanged" \
   "[$(jq -n "$one * 2"),1,1]" "$with"

# --- a sub-agent's refused tool call is counted (claude#363) ------------------
# The denial record and its tool_use live only in the sub-agent's file; the
# main transcript never sees them, so the count read from it alone was low.
deny_main="$S/deny-main.jsonl"; deny_sub="$S/deny-sub.jsonl"
mtok_msg claude-opus-4-8 m1 | jq -c '. + {requestId:"r1"}' > "$deny_main"
{ jq -nc '{type:"assistant", uuid:"s1", requestId:"r2", isSidechain:true, timestamp:"2026-09-22T00:00:02.000Z",
           message:{role:"assistant", content:[{type:"tool_use", id:"tu1", name:"Bash", input:{command:"rm -rf x"}}]}}'
  jq -nc '{type:"user", uuid:"s2", isSidechain:true, timestamp:"2026-09-22T00:00:03.000Z", toolDenialKind:"permission-rule",
           message:{role:"user", content:[{type:"tool_result", tool_use_id:"tu1", content:"no-rm-tree fired"}]}}'; } > "$deny_sub"
dsess() { jq -s "$@" --arg sid s --arg repo r --arg branch b --arg cwd / --arg now n -f "$JQF" "$deny_main"; }
eq "no sub-agent file: no denial" '[0,0]' "$(dsess | jq -c '.session.blocked|[.total,.rule]')"
eq "a sub-agent denial counts under rule, with its tool named" '[1,1,"Bash","rm -rf x"]' \
   "$(dsess --slurpfile subs "$deny_sub" | jq -c '[.session.blocked.total,.session.blocked.rule,.blocked[0].tool,.blocked[0].target]')"

# --- a repeated record counts once ------------------------------------------
# A fork inherits its parent's context and a resumed agent may log its history
# again, so a sub file can carry records the main file already has, or carry
# its own twice. Each denial counts once, as the cost path dedupes requests.
rep_main="$S/rep-main.jsonl"; rep_sub="$S/rep-sub.jsonl"
{ jq -nc '{type:"assistant", uuid:"m1", requestId:"r1", timestamp:"2026-09-22T00:00:02.000Z",
           message:{role:"assistant", content:[{type:"tool_use", id:"tu9", name:"Bash", input:{command:"rm -rf y"}}]}}'
  jq -nc '{type:"user", uuid:"m2", timestamp:"2026-09-22T00:00:03.000Z", toolDenialKind:"permission-rule",
           message:{role:"user", content:[{type:"tool_result", tool_use_id:"tu9", content:"no-rm-tree fired"}]}}'; } > "$rep_main"
{ cat "$rep_main"; cat "$rep_main"; cat "$deny_sub"; cat "$deny_sub"; } > "$rep_sub"
rsess() { jq -s "$@" --arg sid s --arg repo r --arg branch b --arg cwd / --arg now n -f "$JQF" "$rep_main"; }
eq "main file alone: one denial" '1' "$(rsess | jq -c '.session.blocked.total')"
eq "a sub file repeating the main denial twice, and its own twice, adds one" '[2,2]' \
   "$(rsess --slurpfile subs "$rep_sub" | jq -c '[.session.blocked.total,.session.blocked.rule]')"

# --- a denial languette's record shows is labelled guard (claude#363) --------
# One object, call id -> guard names. tu1 is languette's; tu9 is not in it, so
# it stays a settings rule. The guard count is a relabel, never an addition.
guards="$S/guards.json"; echo '{"tu1":["no-rm-tree"]}' > "$guards"
eq "a denial in the languette record counts under guard, named; total unchanged" '[2,1,1,{"no-rm-tree":1}]' \
   "$(rsess --slurpfile subs "$rep_sub" --slurpfile guards "$guards" | jq -c '.session.blocked|[.total,.guard,.rule,.guards]')"
eq "no record: nothing is labelled guard" '[2,0,2,{}]' \
   "$(rsess --slurpfile subs "$rep_sub" | jq -c '.session.blocked|[.total,.guard,.rule,.guards]')"

printf '\n%d passed, %d failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
