"""Spending a weekly budget evenly up to the plan's reset: the grind's pace and
drain (skills/grind §1) and the bands a batch's own dollars stand in (§3). The
one home for this arithmetic; bin/grind-watch and bin/paced-run import it.
Imported, never run directly; stdlib only.

Times are epoch seconds. A week runs from one reset to the next; plan.resets in
config.json names the reset as "<weekday> HH:MM UTC".
"""
import re

DAY = 86400
WEEK = 7 * DAY
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
RESETS = re.compile(r"\s*([A-Za-z]+)\s+(\d{1,2}):(\d\d)\s+UTC\s*")


def week(resets, now):
    """(start, end) of the week now is in: the last reset at or before now, and
    the next. ValueError when resets is not "<weekday> HH:MM UTC"."""
    m = RESETS.fullmatch(str(resets or ""))
    if not m or m[1].lower() not in DAYS or int(m[2]) > 23 or int(m[3]) > 59:
        raise ValueError(f"not a weekday and a UTC time: {resets!r}")
    monday = now - (now % DAY) - ((int(now // DAY) + 3) % 7) * DAY  # 1970-01-01 was a Thursday
    start = monday + DAYS.index(m[1].lower()) * DAY + int(m[2]) * 3600 + int(m[3]) * 60
    while start > now:
        start -= WEEK
    while start + WEEK <= now:
        start += WEEK
    return start, start + WEEK


def window_start(resets_at, resets, now):
    """(start, moved): the later of resets_at less seven days and the newest reset
    inside this week and not after now; moved when a reset is the start."""
    first = resets_at - WEEK
    later = [r for r in resets if first < r <= now]
    return (max(later), True) if later else (first, False)


def spare(budget, start, end, at, spent):
    """What is left to spend by `at` of a budget spent evenly from start to end,
    less what is spent: pace when `at` is before end, drain at end or after,
    when the whole budget is due. Zero or less is on pace."""
    share = min(max((at - start) / (end - start), 0.0), 1.0) if end > start else 1.0
    return budget * share - spent


def band(mine, target, margin):
    """The band the batch's own dollars stand in, against its target and margin in
    dollars. A drain's margin is 0: run, then hard at its target."""
    for name, line in (("run", target - margin), ("taper", target), ("target", target + margin / 2),
                       ("wrap", target + margin)):
        if mine < line:
            return name
    return "hard"
