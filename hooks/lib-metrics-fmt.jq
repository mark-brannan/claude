# The statusline row: what the event block pinned above it does not show
# (`statusline-metrics.py` prints both).
#
# The event block (`metrics-live.py`) has its own home: its text fields are in
# `metrics_format.py`, its order in `block()`. An edit here changes nothing in
# the block. Loaded with `jq -L "$HOOK_DIR" 'include "lib-metrics-fmt"; ...'`.
#
# Input: one live-metrics cache object (`metrics/live/<sid>.json`).

# other UTF-8 single width chars for consideration:
# § ¶ ◊ ⁂ ‽ ⸎ ❖ ⌖ ◎ ⊙ ⦾ ⎊ • · ✦  ‖ ⁄ ⁞ ┄ — . ¤ ✎ ⚙  ⚑ ⚠
#
# emoji from 2026-09-10's mockup session, all now wired into metrics-live.py's
# event block (#137): 🧘 decisions at zero, 🌌 friction at zero, ✅ blocked
# at zero, ⏰ the sitting cluster past its hot rung. Nothing is held in
# reserve here any more -- the next candidate goes on this list before it
# goes on screen.

# The branch is the one field with no upper bound -- `claude/*` names run to
# 36 characters and would push everything after it off the line on their own.
def env: " \(.repo)@\(.branch
           | if . == null or . == "" then "-"          # detached HEAD
             elif length > 20 then .[0:19] + "…"
             else . end)";

def dec: "⚖ \(.decisions.total)"
       + (if .last_event == "question" then "+1?" else "" end)
       + "[\(.decisions.scoping)/\(.decisions.inline)/\(.decisions.gate)]";

# ⚡ pairs with ⚖ (decisions) but is not a warning glyph -- friction is a
# measurement, not an alarm. Pushback is a weekly number, like `split`; it
# lives in the session JSON only, not this row. Null-guarded the same way as
# `time`: a cache written before this field existed drops the row instead of
# printing "null".
def fric:
  if .friction == null then empty
  else "⚡ \(.friction.total)[\(.friction.correction)/\(.friction.override)/\(.friction.rebuke)]"
  end;

def tools: "⚙ \(.tool_calls)";

# Seconds as a glanceable duration: "45s", "24m", "1h48".
def dur:
  (. // 0 | round) as $s
  | if   $s < 60   then "\($s)s"
    elif $s < 3600 then "\($s / 60 | floor)m"
    else "\($s / 3600 | floor)h"
         + ((($s % 3600) / 60 | floor | tostring)
            | if length < 2 then "0" + . else . end)
    end;

# The time row. Three numbers that do not substitute for one another:
#   active   silences clamped at 2 min, so walking away stops the clock but
#            thinking for a minute does not
#   split    of that active time, the gap ending in the user typing is hers, every
#            other gap is the agent's -- a message sent mid-turn is credited
#            to her too, the one place the split is generous to the machine
#   open     raw wall clock. Not work, but the number that predicts cost: an
#            old session re-sends a large context on every turn.
# Empty on a cache written before these fields existed, so an upgrade in
# flight drops the row rather than printing three zeros.
def time:
  if .elapsed_seconds == null then empty
  else " ⏱\(.active_seconds | dur)⟳"
     + " \(.elapsed_seconds | dur)"
  end;

# Who the active time went to, on its own. Not in either readout -- it is the
# interesting number once a week, not once a render, and `time` already
# carries the split inline.
def split: " ☺ \(.human_seconds | dur)/⚙ \(.agent_seconds | dur)";

# --- layout ---------------------------------------------------------------
# Two parts, printed on two lines: where, then the counts and the time.
# `statusline-metrics.py` joins them when the window is wide enough.
def row: "◆\(env)", ([dec, fric, time, tools] | join(" "));
