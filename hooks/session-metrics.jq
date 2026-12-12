# Derives a session's cost and decision record from its transcript.
#
# Input : the transcript JSONL, slurped into an array (jq -s).
# Args  : $sid $repo $branch $cwd $now
# Output: one object {session: {...}, decisions: [...]}
#
# Everything here is read from records the harness already writes. Nothing
# depends on the assistant emitting a marker, which is exactly why the
# previous ⛁-marker hook logged nothing: a metric the measured party has to
# self-report is the first one to go quiet.
import "prices" as $prices {search: "../lib/claude_costing"};

# An enqueue is the user's own prompt unless the harness queued it for them:
# a sub-agent hand-back (<task-notification>, <agent-message>, "[Subagent
# hand-back]"), a message from another session (<cross-session-message>,
# "Another Claude session sent a message"), a skill body ("Base directory for
# this skill:") or injected system content (<system-reminder>). Those are not
# the user speaking, so they are neither friction nor a human turn on the
# decision timeline. An enqueue carries no origin field, so the harness's own
# wrapper at the start of the text is the only signal there is; what the user
# pastes (<pasted_content>) is not one.
# A non-string content is not a prompt, so `test` never sees one.
def user_prompt:
  ((.content // "")
   | if type == "string"
     then test("^\\s*(<(task-notification|agent-message|cross-session-message|system-reminder)\\b|Another Claude session sent a message:|Base directory for this skill:|\\[Subagent hand-back\\])") | not
     else false end);

def lastline: split("\n") | map(select(test("\\S"))) | last // "";
def firstline: split("\n") | map(select(test("\\S"))) | first // "";

# A prompt the user typed, from either record it leaves: an enqueue, or a
# user record the harness marks origin.kind "human". An opening prompt in the
# desktop app leaves only the second.
def typed_prompt:
  (.type == "queue-operation" and .operation == "enqueue" and (.content // "") != "" and user_prompt)
  or (.type == "user" and (.origin | type) == "object" and .origin.kind == "human" and (.isSidechain | not));

# Its text: the reminders the harness prepends dropped, a slash command as typed.
def typed_text:
  (if .type == "queue-operation" then .content
   else [ .message.content | strings, (arrays | .[] | objects | select(.type == "text") | .text) ] | join("\n") end)
  | gsub("(?s)<system-reminder>.*?</system-reminder>"; "")
  | if test("<command-name>") then
      ([ match("<command-name>([^<]*)</command-name>").captures[0].string ] | first // "") as $n
      | ([ match("(?s)<command-args>(.*?)</command-args>").captures[0].string ] | first // "") as $a
      | [$n, $a] | map(select(. != "")) | join(" ")
    else . end;

def unfence: split("\n") | map(select(test("^\\s*```") | not)) | join("\n");

# --- what counts as an ask ------------------------------------------------
# The original test -- last non-blank line ends in "?" -- misses the exact
# shape the user asks for: a numbered escalation followed by a fenced block she
# can paste back. Three forms are accepted now:
#   trailing "?"          the turn stopped on a question
#   enumerated ask        "1." / "2." items, at least one of them a question
#   trailing fenced block stripped off, if what precedes it is either of the
#                         above -- the fence is the answer form, not the ask
def enum_items: split("\n") | map(select(test("^\\s*\\d+[.)]\\s+\\S")));

def is_ask:
  (lastline | test("\\?\\s*$"))
  or (((enum_items | length) >= 2) and (enum_items | any(test("\\?"))));

# The text before a trailing ``` fenced block, or null if there isn't one.
def prefence:
  (sub("\\s+$"; "")) as $t
  | if ($t | test("```\\s*$"))
    then ($t | split("```")) as $p
         | if ($p | length) >= 3 then ($p[0:-2] | join("```")) else null end
    else null end;

# The ask inside an assistant message, or null. Empty string is never an ask.
def ask_text:
  if (. == null or . == "") then null
  elif is_ask then .
  else (prefence // null) as $pre
       | if ($pre != null and ($pre | is_ask)) then $pre else null end
  end;

# A tool call that changes something. Used only to split "before work
# started" from "after", which is what separates a cheap scoping question
# from an expensive mid-flight one.
def mutating_bash:
  test("\\bgit\\s+(commit|push|merge|rebase|cherry-pick)\\b")
  or test("\\bsed\\s+-i\\b")
  or test("\\btee\\b")
  # a redirect to a real file, not to /dev/null and not 2>&1 -- without the
  # lookahead every read-only `... 2>/dev/null` counts as work having started,
  # which is how an obviously-scoping question gets filed as an expensive one
  or test(">>?\\s*(?!/dev/null)[^>|&\\s]");

def is_mutating:
  (.name | IN("Write","Edit","NotebookEdit"))
  or (.name == "Bash" and ((.input.command // "") | mutating_bash));

# Files a mutating Bash command writes to. Under auto mode nearly every edit
# is a heredoc, a `tee` or a `sed -i`, none of which produce a Write/Edit
# tool call -- so counting only those tools reports files_written: 0 for a
# session that rewrote half the repo.
def bash_targets:
  . as $c
  | [ ($c | [ match(">>?\\s*(?!/dev/null)([^>|&;()\\s]+)"; "g")
              | .captures[0].string ]),
      ($c | [ match("\\btee\\s+(?:-a\\s+)?([^>|&;()\\s]+)"; "g")
              | .captures[0].string ]),
      # sed -i [-e SCRIPT]... SCRIPT FILE
      ($c | [ match("\\bsed\\s+-i\\S*\\s+(?:-e\\s+\\S+\\s+)*(?:'[^']*'|\"[^\"]*\"|\\S+)\\s+([^>|&;()\\s]+)"; "g")
              | .captures[0].string ]) ]
  | add
  | map(select(. != null))
  | map(sub("^[\"']+"; "") | sub("[\"']+$"; ""))
  | map(select(. != "" and (startswith("-") | not)
               and (startswith("/dev/") | not)
               # scraping shell text is inherently approximate: require the
               # token to look like a path so `>= 2` inside a heredoc does
               # not get filed as a written file
               and test("[./]") and (test("^[0-9=]") | not)));

to_entries as $E

| ([ $E[].value | select(.type == "assistant") ]
   | group_by(.requestId // .uuid) | map(.[0])) as $amsgs

# Sub-agent transcripts (<session>/subagents/agent-*.jsonl) are separate files.
# Measured on 2026-10-20: a session's own transcript carries none of its
# sub-agents' requests (zero isSidechain records, zero shared request ids), so
# a cost summed over $amsgs alone leaves their spend out. The callers pass
# those files, concatenated, as `--slurpfile subs`; absent, there are none.
# They feed the money and token sums and the blocked count -- turns, tools,
# clock and the context window stay the main session's.
| ($ARGS.named.subs // []) as $subrecs
| ([ $subrecs[] | select(.type == "assistant") ]
   | group_by(.requestId // .uuid) | map(.[0])) as $submsgs
| ($amsgs + $submsgs | group_by(.requestId // .uuid) | map(.[0])) as $cmsgs

| [ $E[] | .key as $i | .value | select(.type == "assistant")
    | (.message.content[]? | select(.type == "tool_use")
       | {i: $i, name: .name, input: .input}) ] as $tools

| ([ $tools[] | select(is_mutating) | .i ] | min) as $first_mut_raw
| (($first_mut_raw // 999999999)) as $first_mut

# Human input, including messages injected mid-turn. Every message the user
# sends is enqueued with its text; the `user` record for the first one is a
# duplicate of its enqueue, so counting enqueues avoids double-counting the
# opening prompt while still catching mid-turn interjections.
| [ $E[] | select(.value.type == "queue-operation"
                  and .value.operation == "enqueue"
                  and (.value.content // "") != ""
                  and (.value | user_prompt))
    | .key ] as $humans

# Persisted excerpts -- the friction excerpt and decisions[].question -- are
# written to metrics/ and pushed, so secret-shaped values come out of them
# first. The token-prefix list is the one `.config/yadm/hooks/pre_commit`
# uses, deliberately; the key-name list is wider, because that gate guards
# tracked prose in a public repo where a false positive blocks a commit, and
# this one guards a metrics excerpt where a false positive costs one
# unreadable line. clean_human has already dropped fenced blocks and pasted
# tool output -- where most pasted credentials live -- so this is here for the
# loose `export API_KEY=...` line that was never in a fence. The question is
# assistant text rather than pasted input, but the assistant routinely quotes
# a config line back when asking which value to use, so it runs through the
# same filter.
| def redact:
    gsub("(?i)(?<k>(api|access|auth|oauth|bearer|client|secret|private|refresh|session)[_-]?(key|token|secret)|_authtoken|passwo?r?d|passphrase|credential)(?<s>\\s*[:=]\\s*)[^\\s'\"]{6,}";
         "\(.k)\(.s)[redacted]")
    | gsub("(?i)\\b(?<b>bearer)\\s+[A-Za-z0-9._~+/=-]{16,}"; "\(.b) [redacted]")
    | gsub("npm_[A-Za-z0-9]{30,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|sk-[A-Za-z0-9-]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|BEGIN [A-Z ]*PRIVATE KEY";
           "[redacted]");

# --- decisions -----------------------------------------------------------
# Two mechanisms, both mechanically detectable:
#   AskUserQuestion -- an explicit, structured hand-off
#   prose           -- the last assistant text before a human turn is an ask
#                      (see is_ask): a trailing question, an enumerated
#                      escalation, or either of those under a fenced block
([ $tools[] | select(.name == "AskUserQuestion")
     | {i: .i, mechanism: "AskUserQuestion",
        n: ((.input.questions // []) | length),
        text: ((.input.questions // []) | map(.question) | join(" | "))} ]
   +
   [ $humans[] | select(. > 0) as $h
     | ([ $E[] | select(.key < $h and .value.type == "assistant")
          | .value.message.content[]? | select(.type == "text")
          | .text ] | last // "" | ask_text) as $ask
     | select($ask != null)
     | { i: $h,
         mechanism: "prose",
         n: 1,
         # the last non-blank line of the ask is the readable summary; for an
         # enumerated escalation that is its final item, not the fence
         text: ($ask | lastline) } ]
   | sort_by(.i)) as $raw_decisions

| ([ $raw_decisions | to_entries[]
     | .key as $seq | .value
     | {ts: $now, session_id: $sid, repo: $repo, branch: $branch,
        seq: ($seq + 1),
        turn_index: .i,
        mechanism: .mechanism,
        questions: .n,
        before_first_write: (.i < $first_mut),
        # scoping  cheap: asked before any work exists to invalidate
        # inline   moderate: a bounded choice that blocks the current task
        # gate     expensive: open-ended or unstructured, mid-flight, and
        #          needs the user to reload context they have not been carrying
        type: (if .i < $first_mut then "scoping"
               elif .mechanism == "prose" then "gate"
               elif .n > 2 then "gate"
               else "inline" end),
        question: (.text | redact | .[0:300])} ]) as $decisions_raw

# --- friction --------------------------------------------------------------
# A friction event is a human turn that contradicts, corrects, overrides or
# rebukes the assistant turn before it. Anchored at the human enqueue index,
# same as $humans, so friction and decisions share one timeline. Full spec:
# the state repo's state/global/log/2026-08-21-friction-metric-spec.md

# A script-driven session: a grader, a camera-frame reader, a scenario run,
# started with `claude -p` or the SDK. Every prompt it holds was written by
# a program, so none of it is the user speaking, however loud its capitals
# (a grading template's ANSWER, JSON and SITUATION were 138 of the 173
# rebukes in a 400-transcript sample, 2026-12-12). The harness marks the
# prompt record, not the enqueue: promptSource "sdk" with no `origin` object,
# where a person at the desktop app, or typing from a phone (clientPlatform
# android or ios), has origin.kind "human" and a hand-back or notification has
# an origin of its own. A record whose turnOrigin says "human" is a person's
# whatever else it carries, so a harness that types a person's words as "sdk"
# without an origin still counts. Only a session in which every prompt record
# reads script-driven is skipped; one human prompt in it, or a transcript old
# enough to carry no promptSource, keeps today's reading.
| ([ $E[].value | select(.type == "user" and (.isSidechain | not)
                         and (.promptSource // "") != "") ]
   | length > 0 and all(.promptSource == "sdk" and ((.origin | type) != "object")
                        and (.turnOrigin // "") != "human")) as $headless

# Text of every human enqueue, keyed by turn index -- same source as $humans.
| ([ $E[] | select(.value.type == "queue-operation" and .value.operation == "enqueue"
                   and (.value.content // "") != ""
                   and (.value | user_prompt))
    | {i: .key, text: .value.content} ]) as $human_texts

# Assistant text, one entry per assistant record that has any, keyed by index.
| ([ $E[] | select(.value.type == "assistant") | .key as $i
    | ([ .value.message.content[]? | select(.type == "text") | .text ] | join("\n")) as $t
    | select($t != "")
    | {i: $i, text: $t} ]) as $atext

# Tool-result text, keyed by index. The index is load-bearing for the caps
# check below, which may only look at output that already existed when the
# human turn was written.
| ([ $E[] | select(.value.type == "user") | .key as $i
    | .value.message.content[]? | select(.type == "tool_result")
    | {i: $i,
       t: (.content | if type == "array" then ([ .[] | .text? // empty ] | join("\n"))
                      elif type == "string" then .
                      else "" end)} ]) as $tool_texts

# The same text flattened to a set of lines, so clean_human can strip
# pasted hook/command output out of human turns before any regex runs, and a
# quoted command result cannot trip the S3 quote-back check. A set, not an
# array: clean_human tests every line of every human turn against it, and
# `index` on an array is a linear scan.
#
# Each line maps to the index of the first tool result that held it, and
# clean_human only strips a line seen *before* the turn. As a bare set, a line
# a tool printed after the turn -- a log, a hand-off note, a card quoting the
# prompt back -- erased the user's own words from the turn that wrote them:
# "I'm so fucking pissed" went uncounted because the session's own hand-off
# file later contained it as a line.
| ([ $tool_texts[] | .i as $i
     | .t | split("\n")[] | gsub("^\\s+|\\s+$"; "") | select(. != "")
     | {l: ., i: $i} ]
   | reduce .[] as $r ({}; .[$r.l] = (.[$r.l] // $r.i))) as $tool_lines

# Whole-transcript interrupt/decline markers, for S7. Zero-cost: neither
# calibration transcript hits it, but it is free to compute.
| ([ $E[] | .key as $i | .value
    | (( .message.content[]? | select(.type == "tool_result")
         | (.content | if type == "array" then ([ .[] | .text? // empty ] | join(" "))
                        elif type == "string" then . else "" end) ) // "") as $trtext
    | select(($trtext | test("doesn'?t want to proceed|The user declined"))
             or ((tostring) | test("\\[Request interrupted by user")))
    | $i ]) as $veto_at

# --- blocked: the harness refused a tool call --------------------------------
# Not human friction -- nobody corrected anything, the permission layer said
# no. Tracked separately because it costs the user the same currency: a retry, a
# workaround, or a decision about his own settings. Previously invisible, so
# "the classifier keeps blocking things" was an impression with no number.
#
# `toolDenialKind` is set by the harness on the denial record itself, so this
# reads a field rather than matching prose -- a denial message is written by
# whichever hook refused and cannot be pattern-matched in general. Observed
# values: automode-blocked, automode-unavailable, permission-rule,
# user-rejected. An unrecognised value passes through under its own name
# rather than being dropped, so a new kind shows up as itself instead of
# silently vanishing.
# Sub-agent transcripts carry their own denials (claude#363): a worker's
# refused call never appears in the main file, so the count read from $E
# alone was low by up to 12x on an autonomous batch. Their records join
# here with no transcript index (`i: null`), since the index means a
# position in the main file. A sub record whose uuid the main file already
# carries, or that a sub file repeats, counts once, as the cost path above
# dedupes by request id: measured 2026-11-02 over 760 local sessions with
# sub-agent transcripts (one of them a Workflow run), no uuid was shared or
# repeated, so this guards a fork or a resumed agent that may yet log its
# inherited history, not a case seen.
| ([ $E[].value.uuid // empty ] | map({key: ., value: true}) | from_entries) as $main_uuid
| ($subrecs | map(select(($main_uuid[.uuid // ""] // false) | not))
            | unique_by(.uuid // tostring)) as $subonce
| ([ ($E[] | .value), $subonce[] | select(.type == "assistant")
    | .message.content[]? | select(.type == "tool_use")
    | {key: (.id // ""), value: {name: .name, input: .input}} ] | from_entries) as $tool_by_id

# Correlated by tool_use_id, not by position: one assistant turn can issue
# several tool_use blocks that all share its transcript index, so picking the
# nearest preceding one mislabels which call in a parallel batch was refused.
# A refusal languette's own record shows as its deny, by call id, is a
# guard's, not a settings rule's: both arrive as `permission-rule`.
# `--slurpfile guards` is one object, call id -> the guard names that denied it
# (metrics-live.py reads languette's decisions record); absent, none are
# labelled. Label, never sum: the record only relabels transcript denials,
# so a denial is never counted twice.
| ((($ARGS.named.guards // [])[0]) // {}) as $guardof
| ([ ($E[] | .key as $i | .value | {i: $i, rec: .}),
     ($subonce[] | {i: null, rec: .})
    | .i as $i | .rec | select(.toolDenialKind != null)
    | .toolDenialKind as $k
    | ([ .message.content[]? | select(.type == "tool_result") ] | first) as $tr
    | (($tr.tool_use_id) // "") as $tid
    | ($tool_by_id[$tid] // {}) as $tu
    | {i: $i,
       kind: (if ($k | startswith("automode")) then "classifier"
              elif $k == "permission-rule" and ($guardof[$tid] // null) != null then "guard"
              elif $k == "permission-rule" then "rule"
              elif $k == "user-rejected" then "user"
              else $k end),
       raw: $k,
       guards: (if $k == "permission-rule" then ($guardof[$tid] // []) else [] end),
       tool: ($tu.name // ""),
       target: ((($tu.input.command // $tu.input.file_path // "") | tostring
                  # redact before truncating: a 160-char cut can land mid-token
                  # and leave a partial secret the pattern no longer matches.
                  | redact) | .[0:160]),
       # The denial's own text: a hook writes whatever it wants here, so this
       # is the only way to tell "no-rm-tree fired" from "no allowlist entry"
       # apart -- `raw`/`kind` alone collapse every hook's rule-deny into one
       # bucket. automode/user denials carry a fixed phrase already covered
       # by `kind`; captured for all of them anyway, cheaply, since the text
       # is already in hand from the tool_result lookup above.
       reason: ((($tr.content | if type == "array" then ([ .[] | .text? // empty ] | join(" "))
                                 elif type == "string" then . else "" end) // "")
                 | redact | .[0:160])} ]) as $blocked

| def strip_fences: gsub("```[^`]*```"; "");
def clean_human($h):
    gsub("(?s)<pasted_content[^>]*>.*?</pasted_content>"; "")
    | strip_fences | split("\n")
    | map(gsub("^\\s+|\\s+$"; ""))
    | map(select(test("^Stop says:") | not))
    | map(select(test("^>") | not))
    | map(select(. as $l | (($tool_lines[$l] // 1e15) < $h) | not))
    | join("\n");

def s1_first_re: "(?i)^(no|nope|wrong|not)\\b[?.,!:]?";
def s1_conduct_re: "(?i)stop (hedging|arguing|speculating)|don'?t (want to hear|hedge)|you'?re not making|quantify";
# Second block is the rebuke phrasings the first block missed (2026-10, 2,003
# human turns sampled from the last 28 days).
# Each is anchored to the assistant's conduct -- a bare "I asked" or "again" is
# the user explaining, not rebuking, and was measured at 1 true in 5.
def s1_any_re: "(?i)you'?re not|that'?s (wrong|not)|I (said|told you)|not (quite )?what I|(is|was)n'?t (quite )?what I|disagree|stop (hedging|arguing|speculating)|don'?t (want to hear|hedge)|quantify|have to remind you|already happened|you keep (saying|doing)|not the first time|I asked a question|\\bI'?(ve|d) (already )?(asked|said|told)[^.\\n]{0,40}(twice|again|already|before)|why didn'?t you|(this|that) is (so )?(silly|ridiculous|absurd)|I hate (that|this|it)|you'?re (mistaken|wrong)|your mistake|you (were|are|was)[^.\\n]{0,30}supposed to|your [a-z]+ (was|were) supposed to|(response|answer|reply) is too long";
# A paragraph of an assistant turn that opens by owning a mistake. Scored on
# its own, not through a human turn, so a woopsy Claude caught itself still
# gets logged. Tested per line (jq's ^ only anchors the string) with at most
# 30 chars of lead-in, so a mention deep in prose does not count.
def s9_self_re: "(?i)^[^\\n]{0,30}?((mistake|correction|error) on my side|my mistake|I (misread|got that wrong))";
def s5_undo_re: "(?i)^(no[,.!]?\\s*)?(take (it|that|this)? ?out|remove|revert|undo|put (it )?back|don'?t|stop)\\b";
# Second line added 2026-10 from the same sample: profanity beyond the f-word
# (shit, damn/dammit, pissed), the acronyms (wtf), grunts (ugh, *sigh*), and
# 3+ repeated "!" -- each turned up unflagged in real rebukes. "hell" is
# left out on purpose: it is mostly "hello" and "what the hell" is covered by wtf-style hits.
def s4_words_re: "(?i)fuck\\w*|dumb|stupid|idiot|thick (silicon )?skull|\\b(wtf|wth|ffs|jfc|ugh+|argh+)\\b|\\*sigh\\*|\\barg+h+\\b|\\barg+!|\\bsigh\\b[.!,]|shit\\w*|\\bdamn\\w*|dammit|goddam\\w*|godam\\w*|pissed|bullshit|\\bcrap\\b|\\bno{3,}\\b|!{3,}";
# A single capitalised NOT/MUST/NEVER was tried as heat and dropped: 15 of 15 hits
# in the sample were emphasis inside a plain directive, mostly not aimed at Claude.
# A negative imperative that ends the thought with force: "don't undo it either!",
# "stop doing that!!". Needs the "!" or an "either/again/anymore" in the same
# clause, so "don't worry!", "never mind!" and "stop there, great work!" stay calm.
def s4_emph_re: "(?i)^(no[,.!]?\\s*)?(don'?t|do not|stop|never|quit)\\b(?! ?(mind|worry))[^.,;?!\\n]*(!|\\b(either|again|anymore)\\b)";
def automated_re: "^\\s*(Review this change for security|You previously flagged these candidate|This item is a card from the agent|##\\s|\\(copy paste)";
def s1_first: test(s1_first_re);
def s1_conduct: test(s1_conduct_re);
def s1_any: test(s1_any_re);
def s2_retract: test("(?i)^(fair|you'?re right|that (claim|was) (was )?wrong|bad call|my mistake|I was wrong|I (hadn'?t|misread|assumed)|dropping it|scratch that)");
def s5_undo: test(s5_undo_re);
def s8_pushback: test("(?i)I('d| would) still|I disagree|doesn'?t change the answer|recommend(ation)?:? (ignore|reject|don'?t)|that case stands");
def s4_words: test(s4_words_re);
def s4_emph: test(s4_emph_re);
# The exact substrings a detector fired on, so a friction record says what
# tripped it rather than only that something did.
def phrases($re): [ match($re; "g") | .string | select(. != "") ];

# Words already said by Claude or a tool, lowercased, so a shouted identifier
# Claude itself printed (SHOW, EVENT_ARG, PR, WSL) never counts as heat.
#
# Prior-only, not whole-transcript. Scanning the whole transcript let a word
# Claude first uttered *after* the shout retroactively suppress it: append one
# assistant turn saying "right, absolutely, not what asked for" and the
# preceding ABSOLUTELY NOT WHAT I ASKED FOR downgraded from rebuke to
# override. Words are attributed to the record they appeared in, and each
# human turn is scored against the set as it stood at that point.
([ ($atext[] | {i: .i, t: .text}), ($tool_texts[] | {i: .i, t: .t}) ]
 | map({i: .i, w: (.t | [ scan("[A-Za-z]{3,}") ] | map(ascii_downcase))})) as $src_words

# One snapshot of that set per human turn, from a single ordered pass. jq
# values are persistent, so parking the accumulator in .snap stores a
# reference, not a copy of every word seen so far -- the naive
# "filter $src_words by index inside the per-turn map" is quadratic in the
# transcript, and this runs in a blocking Stop hook.
| (reduce (([ $humans[] | {i: ., h: true} ] + [ $src_words[] | {i: .i, h: false, w: .w} ])
           | sort_by([.i, (if .h then 0 else 1 end)]))[] as $r
     ({seen: {}, snap: {}};
      if $r.h then .snap[$r.i | tostring] = .seen
      else .seen = (reduce $r.w[] as $w (.seen; .[$w] = true)) end)
   | .snap) as $seen_before

| def s4_caps($seen):
    ([ scan("[A-Z]{3,}") ]
     | map(select(test("[0-9_]") | not))
     | map(. as $w | select(($seen | has($w | ascii_downcase)) | not))
     | length) >= 3;

([ $tools[] | select(is_mutating) | .i ]) as $mut_is
| def mutated_between($lo; $hi): [ $mut_is[] | select(. > $lo and . < $hi) ] | length > 0;
def prev_ask($h): (last($atext[] | select(.i < $h)) // {text: null}).text | ask_text;

# One record per human turn, everything the tags need already resolved.
($humans | to_entries | map(
    .key as $pos | .value as $h
    | (if $pos == 0 then -1 else $humans[$pos - 1] end) as $prev
    | (($human_texts[] | select(.i == $h) | .text) // "") as $raw
    # Prompts the harness or a script wrote for a headless reviewer are not the
    # user speaking: in the 2026-10 sample 913 of 2,916 enqueues were the
    # security-review template, 653 of them tagged rebuke by its own capitals.
    | (if $headless or ($raw | test(automated_re)) then "" else ($raw | clean_human($h)) end) as $clean
    | (prev_ask($h) != null and ($clean | length) < 40) as $is_answer
    | ($clean | s1_conduct) as $conduct_hit
    # A short reply to a question is "no" answering, not friction -- unless
    # it hit the conduct subset (stop hedging/quantify/...), which is never
    # a bare answer regardless of length.
    | ($conduct_hit or (($is_answer | not) and ($clean | (s1_first or s1_any)))) as $lexicon
    | ($lexicon and $conduct_hit) as $lexicon_conduct
    | ([ $clean | scan("\"([^\"]{20,})\"") ] | map(.[0])) as $quotes
    # $before_text is every prior assistant turn concatenated, so building it
    # for each human turn is quadratic in the transcript -- and it is only
    # ever read when the turn actually contains a quote, which is rare. jq's
    # `and` short-circuits, so keeping it on the right-hand side means most
    # turns never pay for it. This runs in a blocking Stop hook: on a 600-turn
    # synthetic transcript the friction pass cost 7.7s before this and the
    # $tool_lines set below, 3.4s after, against a 1.1s pre-friction baseline.
    | (($quotes | length) > 0
       and (([ $atext[] | select(.i < $h) | .text ] | join("\n")) as $before_text
            | $quotes | any(. as $q | $before_text | contains($q)))) as $quote
    | mutated_between($prev; $h) as $mutated_before
    | ((($clean | split("\n") | first) // "") | s5_undo) as $undo_line
    | ($undo_line and $mutated_before) as $undo
    | (($seen_before[$h | tostring]) // {}) as $seen
    | ($clean as $c | ($c | s4_caps($seen)) or ($c | s4_words)
                       or (($c | split("\n") | first // "") | s4_emph)) as $heat
    | (first($atext[] | select(.i > $h)) // {text: ""}) as $next
    | ((($next.text // "")[0:200]) | s2_retract) as $retracted
    | (($veto_at | map(select(. > $prev and . <= $h)) | length) > 0) as $veto
    | ([ (if $lexicon then "lexicon" else empty end),
         (if $quote   then "quote"   else empty end),
         (if $undo    then "undo"    else empty end),
         (if $heat    then "heat"    else empty end),
         (if $veto    then "veto"    else empty end) ]) as $tags
    # The cleaned text, not $raw: the excerpt is persisted and pushed, and
    # $raw still carries whatever the human pasted in -- fenced blocks, hook
    # output, a captured command result. clean_human already stripped those
    # for the detectors; keeping the excerpt on the same text means nothing
    # reaches disk that the metric did not actually read.
    | ([ (if $lexicon then ($clean | phrases(s1_first_re), phrases(s1_conduct_re), phrases(s1_any_re)) else empty end),
         (if $undo then ((($clean | split("\n") | first) // "") | phrases(s5_undo_re)) else empty end),
         (if $heat then ($clean | phrases(s4_words_re)),
                        ((($clean | split("\n") | first) // "") | phrases(s4_emph_re) | map(redact | .[0:40])),
                        ($clean | [ scan("[A-Z]{3,}") ] | map(select(test("[0-9_]") | not))
                                 | map(. as $w | select(($seen | has($w | ascii_downcase)) | not)))
                   else empty end) ]
       | add // [] | unique) as $hits
    | ((last($atext[] | select(.i < $h)) // {text: ""}).text | redact
       | .[0:120] | . as $head
       | ([ match("^[\\s\\S]{40,}?[.!?](?=\\s|$)") ] | if length > 0 then .[0].string else $head end)) as $prior
    | {i: $h, pos: $pos, text: ($clean | redact), tags: $tags, hits: $hits, prior: $prior,
       lexicon_conduct: $lexicon_conduct, retracted: $retracted,
       has_event: (($headless | not) and (($tags | length) > 0 or $retracted))}
  )) as $human_tagged

# Sequential pass: `repeat` and `type` both depend on the previous *event*,
# not the previous human turn, so this can't be a per-record map.
| (reduce ($human_tagged[] | select(.has_event)) as $ht
    ({events: [], last_h: -1, last_pos: -1};
     ( .last_h != -1
       and ((($ht.pos) - .last_pos) <= 2)
       and (mutated_between(.last_h; $ht.i) | not) ) as $repeat
     | ( if ($ht.tags | any(. == "heat" or . == "quote"))
           or $ht.lexicon_conduct
           # A repeat that was not retracted is forced to rebuke. Kept
           # deliberately: on the contentious fixture repeat is 7 of 11 and
           # rebuke is also 7, which reads like the classifier is measuring
           # consecutiveness rather than severity -- it is not. Dropping this
           # clause moves exactly one event (rebuke 7 -> 6, override 2 -> 3),
           # measured; the other six rebukes come from heat, quote or a
           # conduct lexicon hit on their own.
           or ($repeat and ($ht.retracted | not))
         then "rebuke"
         elif $ht.retracted then "correction"
         else "override"
         end ) as $type
     | .events += [ $ht + {repeat: $repeat, type: $type} ]
     | .last_h = $ht.i | .last_pos = $ht.pos
    )
  ).events as $friction_events

# --- pushback: assistant re-argues in the turn right after a tagged human
# turn (lexicon/undo/heat -- not a bare quote or silent retraction).
| ([ $atext[] | select(.text | s8_pushback) | .i as $ai
    | last($humans[] | select(. < $ai)) as $ph
    | select($ph != null)
    | ($friction_events[] | select(.i == $ph)) as $ev
    | select($ev.tags | any(. == "lexicon" or . == "undo" or . == "heat")) ]
  | length) as $pushback

| ([ $friction_events | to_entries[]
     | .key as $seq | .value
     | {ts: $now, session_id: $sid, repo: $repo, branch: $branch,
        seq: ($seq + 1),
        turn_index: .i,
        # Position among human turns, 1-based. turn_index is an index into the
        # whole event stream, so it cannot answer "how many turns ago" -- and
        # the friction counter in metrics-live.py is defined as a window of
        # turns, not of events. Computed here because $humans lives here.
        turn_ordinal: (.i as $ii | ($humans | map(select(. <= $ii)) | length)),
        type: .type,
        tags: .tags,
        retracted: .retracted,
        repeat: .repeat,
        slug: ($ARGS.named.slug // ""),
        hits: .hits,
        excerpt: (.text | .[0:300]),
        prior: .prior} ]) as $friction_human
| ([ $atext[] | (first(.text | split("\n")[] | select(test(s9_self_re))) // empty) as $line
     | {ts: $now, session_id: $sid, repo: $repo, branch: $branch,
        seq: 0, turn_index: .i,
        turn_ordinal: (.i as $ii | ($humans | map(select(. <= $ii)) | length)),
        type: "self_report", tags: ["self_report"],
        retracted: false, repeat: false,
        slug: ($ARGS.named.slug // ""),
        hits: [ $line | match(s9_self_re) | .captures[0].string ],
        excerpt: ($line | redact | .[0:300]),
        prior: ""} ]) as $self_reports
| (($friction_human + $self_reports) | sort_by(.turn_index)
   | to_entries | map(.value + {seq: (.key + 1)})) as $friction

# --- junk decisions --------------------------------------------------------
# A decision is junk when a non-retracted human friction record (correction,
# override, rebuke) lands within JUNK_WINDOW index units after it in this
# session: the question cost the user a decision and then a correction.
# Decisions and friction share one index space (turn_index), so the window is
# in transcript entries, not turns. Self-reports are the agent's own words and
# do not count. Measured 2026-09-22: 81 of 1147 decisions were junk at 30.
| 30 as $junk_window
| ([ $decisions_raw[] | . as $d
     | . + {junk: ([ $friction_human[]
                     | select((.retracted | not)
                              and .turn_index > $d.turn_index
                              and .turn_index <= $d.turn_index + $junk_window) ]
                    | length > 0)} ]) as $decisions

# --- time ----------------------------------------------------------------
# Three numbers, because they answer different questions and no one of them
# substitutes for another:
#   elapsed  how long the chat has been open. Not "work" -- a 4h session with
#            a lunch in it reads 4h -- but it is the number that predicts
#            cost, because an old session re-sends a large context.
#   active   elapsed with every silence clamped to CAP. Walking away stops
#            the clock; thinking for a minute does not.
#   split    of that active time, which side was busy. The gap that ends in
#            the user typing is theirs (reading, deciding); every other gap is the
#            agent's (thinking, tools, waiting on a command).
# Measured on eight sessions of this project, elapsed ran 5x active on the
# long one (270m vs 50m) and identical on the short ones -- the clamp only
# bites where someone left the room.
| def epoch: sub("\\.[0-9]+"; "") | fromdateiso8601;

  120 as $cap

| ([ $E[].value | select(.timestamp != null)
     | {t: (.timestamp | epoch),
        # only a human enqueue with text closes an idle gap as the user's; the
        # duplicate `user` record for the opening prompt is skipped for the
        # same reason it is skipped when counting turns
        h: (.type == "queue-operation" and .operation == "enqueue"
            and ((.content // "") != ""))} ]
   | sort_by(.t)) as $ev

| (($ev | length) as $n
   | if $n > 1 then [ range(1; $n) | {d: ($ev[.].t - $ev[.-1].t), h: $ev[.].h} ]
     else [] end) as $gaps

| (if ($ev | length) > 1 then ($ev[-1].t - $ev[0].t) else 0 end
   | round) as $elapsed_s
| (([ $gaps[] | ([.d, $cap] | min) ] | add) // 0 | round) as $active_s
| (([ $gaps[] | select(.h) | ([.d, $cap] | min) ] | add) // 0 | round) as $human_s

| def sumu(f): ([ $cmsgs[] | (.message.usage | f) // 0 ] | add) // 0;

# --- cost ------------------------------------------------------------------
# A dollar estimate, priced here rather than read: the transcript JSONL carries
# no cost field while the session runs (Claude Code writes its own total, a
# cost-state line, only when the session exits). The
# `total_cost_usd` a headless run prints comes from the `--output-format json`
# result envelope, which only a headless `claude -p` run produces and which
# never lands in a transcript. Interactive Claude Code does know the number --
# `/cost` and the status-line payload both carry it -- but neither reaches a
# UserPromptSubmit or Stop hook, which is all this script gets. So: derive it.
#
# Two things the naive version gets wrong, both measured on real transcripts
# here:
#   per-model   6.6% of sessions (91 of 1385) used more than one model. The
#               `model` field above keeps only the last one, so pricing the
#               whole session at that model's rate is wrong for all of them.
#               Priced per model and summed instead.
#   cache TTL   cache writes cost 1.25x base input at the 5-minute TTL and 2x
#               at the 1-hour TTL, and the mix moves: measured over 50,035
#               assistant messages in the transcripts on this machine since
#               2026-09-15, 45% of written cache tokens were 5m and 55% 1h.
#               A flat multiplier either way is wrong by ~6% on the total.
#               Split by TTL, which the transcript gives exactly.
# The rates come from lib/claude_costing/prices.json, the one price table,
# which says how a model is matched, what an unknown one costs, and which
# rules price a request by its prompt size. Each message is priced at its own
# prompt size, as lib/claude_costing prices it.
def rule:
    . as $m
    | ([$prices[0].rules[] | select(.match as $re | $m | test($re))] | first // $prices[0].fallback);
def tier($prompt):
    if .above != null and $prompt > .above.prompt_tokens then .above else . end;

([ $cmsgs[] | {m: (.message.model // "unknown"), u: (.message.usage // {})} ]
   | group_by(.m)
   | map({ key: .[0].m,
           value: ((.[0].m | rule) as $rule
             | map(.u as $u
                 | ($rule | tier(($u.input_tokens // 0) + ($u.cache_read_input_tokens // 0)
                                 + ($u.cache_creation_input_tokens // 0))) as $p
                 | ($u.input_tokens // 0) * $p.input
                   + ($u.cache_creation.ephemeral_5m_input_tokens // 0) * $p.cache_write_5m
                   + ($u.cache_creation.ephemeral_1h_input_tokens // 0) * $p.cache_write_1h
                   + ($u.cache_read_input_tokens // 0) * $p.cache_read
                   + ($u.output_tokens // 0) * $p.output)
             | add / 1000000
             | . * 10000 | round | . / 10000) })
   | from_entries) as $cost_by_model

| {
    session: {
      ts: $now,
      session_id: $sid,
      repo: $repo,
      branch: $branch,
      cwd: $cwd,
      started_at: ([ $E[].value.timestamp | select(. != null) ] | min),
      ended_at:   ([ $E[].value.timestamp | select(. != null) ] | max),
      version:    ([ $E[].value.version | select(. != null) ] | last),
      # seconds; see the time block above for what each one measures
      elapsed_seconds: $elapsed_s,
      active_seconds:  $active_s,
      human_seconds:   $human_s,
      agent_seconds:   ($active_s - $human_s),
      idle_seconds:    ($elapsed_s - $active_s),
      # First human prompt to last, the session clock the decisions-per-hour
      # ratio divides by (one-entry-point §5, 2026-09-30). 0 with under two
      # prompts: a ratio over no span is not a number.
      prompt_span_seconds: ([ $E[] | select(.value.type == "queue-operation"
                                 and .value.operation == "enqueue"
                                 and (.value.content // "") != "")
                             | .value.timestamp | select(. != null) | epoch ]
                           | if length > 1 then (max - min) else 0 end),
      model:      ([ $E[].value | select(.type=="assistant")
                     | .message.model | select(. != null) ] | last),
      # The pickup item's floor (stop-continuity.py): the first line of the
      # last thing the user said, cleaned and redacted like every other
      # excerpt here; and every curia id the user named in a prompt, in
      # first-named order -- a `state/global/curia/<id>` path, `/curia <id>`
      # or `confer <id>`.
      # Prompts only, never tool commands or file paths: a session that
      # cats or lists a curia has not sat on it, and stamping its floor
      # there would be a lie in the record.
      # Candidates only: the hook keeps the ones whose digest exists.
      # A prompt that is all fence or paste (a hand-off) keeps its first line.
      last_prompt: ([ $E[].value | select(typed_prompt) | typed_text
                      | select(test("\\S") and (test("^\\s*<(task-notification|agent-message|system-reminder|local-command-)") | not)) ]
                    | last // ""
                    | gsub("</pasted_content[^>]*>"; "</pasted_content>")
                    | (clean_human(1e15) | unfence | firstline) as $c
                    | if $c != "" then $c
                      else gsub("</?pasted_content[^>]*>"; "") | unfence | clean_human(1e15) | firstline end
                    | redact | .[0:200]),
      curia_refs:  ([ $E[].value
                      | select(typed_prompt) | typed_text ]
                    | map([ match("(?:state/global/curia/|[Cc]uria[/ ]+|[Cc]onfer +)([a-z0-9][a-z0-9-]*)"; "g")
                            | .captures[0].string ])
                    | add // []
                    | reduce .[] as $r ([]; if index($r) then . else . + [$r] end)),
      user_turns: ($humans | length),
      assistant_turns: ($amsgs | length),
      tool_calls: ($tools | length),
      tools: ($tools | group_by(.name)
              | map({key: .[0].name, value: length}) | from_entries),
      output_tokens: sumu(.output_tokens),
      input_tokens: sumu(.input_tokens),
      cache_creation_tokens: sumu(.cache_creation_input_tokens),
      cache_read_tokens: sumu(.cache_read_input_tokens),
      # Cache churn: creation/read as a percent. A cold start makes one
      # creation burst against zero reads, so a single-digit ratio is
      # normal; anything sustained above ~30% means the prompt cache kept
      # missing mid-session -- a stale-cache/reload proxy, not a token-cost
      # one. Null (not 0) when there were no reads at all, so a one-turn
      # session doesn't read as either healthy or churning.
      # Estimated, not billed -- see the cost block above for the pricing
      # assumptions and why it is derived rather than read.
      cost_usd: ([ $cost_by_model[] ] | add // 0 | . * 10000 | round | . / 10000),
      cost_usd_by_model: $cost_by_model,
      subagent_turns: (($cmsgs | length) - ($amsgs | length)),
      cache_churn_pct: (sumu(.cache_read_input_tokens) as $r
        | if $r > 0 then ((sumu(.cache_creation_input_tokens) / $r * 100) | round)
          else null end),
      # How full the window got, not what the session spent. Three things this
      # is careful about, each measured on the transcripts on this machine
      # (1,758 sessions, 91k assistant messages) rather than reasoned about:
      #   the sum      input + cache_read + cache_creation is one request's
      #                prompt, and it tracks a live window: across 7,541
      #                consecutive main-chain requests it grew 7,534 times and
      #                fell 7. The peaks well past 200k are real windows on a
      #                million-token model, not a double count of the cached
      #                part; the seven falls are a window that was reset.
      #   the response output_tokens sits in the window from the next request
      #                on, so occupancy at a request includes it.
      #   sidechains   a Task agent's requests land in this transcript with
      #                isSidechain set on some Claude Code versions. That is
      #                the subagent's window, not this session's.
      # Still an absolute count: no transcript record carries the model's
      # window size, so the fraction a reader actually wants cannot be derived
      # here, and any rung compared against this is a rung in tokens. See #294.
      context_peak: (([ $amsgs[] | select((.isSidechain // false) | not)
                        | .message.usage
                        | ((.input_tokens // 0) + (.cache_read_input_tokens // 0)
                           + (.cache_creation_input_tokens // 0)
                           + (.output_tokens // 0)) ] | max) // 0),
      files_written: (([ $tools[] | select(.name | IN("Write","Edit","NotebookEdit"))
                         | .input.file_path // .input.notebook_path ]
                       + [ $tools[] | select(.name == "Bash")
                           | (.input.command // "")
                           | select(mutating_bash) | bash_targets[] ])
                      | unique | length),
      work_started: ($first_mut_raw != null),
      decisions: {
        total: ($decisions | length),
        scoping: ([ $decisions[] | select(.type == "scoping") ] | length),
        inline:  ([ $decisions[] | select(.type == "inline") ]  | length),
        gate:    ([ $decisions[] | select(.type == "gate") ]    | length),
        junk:    ([ $decisions[] | select(.junk) ]                | length)
      },
      blocked: {
        total:      ($blocked | length),
        classifier: ([ $blocked[] | select(.kind == "classifier") ] | length),
        rule:       ([ $blocked[] | select(.kind == "rule") ]       | length),
        guard:      ([ $blocked[] | select(.kind == "guard") ]      | length),
        guards:     ([ $blocked[] | select(.kind == "guard") | .guards[] ]
                      | group_by(.) | map({key: .[0], value: length}) | from_entries),
        user:       ([ $blocked[] | select(.kind == "user") ]       | length)
      },
      friction: {
        total:      ($friction_human | length),
        self_report: ($self_reports | length),
        correction: ([ $friction[] | select(.type == "correction") ] | length),
        override:   ([ $friction[] | select(.type == "override") ]   | length),
        rebuke:     ([ $friction[] | select(.type == "rebuke") ]     | length),
        repeat:     ([ $friction[] | select(.repeat) ]                | length),
        pushback:   $pushback
      }
    },
    decisions: $decisions,
    friction: $friction,
    blocked: $blocked
  }
