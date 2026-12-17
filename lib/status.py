"""THE status vocabulary for any check, row or health status a tool in this
repo prints, returns or logs: OK, WARN, FAIL, and nothing else. Use these
names, never a word of a tool's own ("bad", "over", "pass", a mark), so every
table reads the same at a glance and every exit code means the same thing.

  OK    nothing to do
  WARN  works, but wants a hand; never fails the run
  FAIL  broken; the tool exits 1 (exit_code)

A tool imports this module (lib/libpath.py's bootstrap puts lib/ on sys.path);
a shell tool prints the same three words. lib/status.test.py fails on a new
ad-hoc status literal in bin/, lib/ or hooks/. Stdlib only.
"""

OK, WARN, FAIL = "OK", "WARN", "FAIL"
ALL = (OK, WARN, FAIL)  # best to worst
WIDTH = max(len(s) for s in ALL)


def check(s):
    """s, or ValueError when it is not one of ALL."""
    if s not in ALL:
        raise ValueError("not a status: %r (lib/status.py: %s)" % (s, ", ".join(ALL)))
    return s


def worst(statuses):
    """The worst of statuses; OK when there are none."""
    return max((check(s) for s in statuses), key=ALL.index, default=OK)


def exit_code(statuses):
    """1 when any status is FAIL, else 0: WARN never fails a run."""
    return 1 if worst(statuses) == FAIL else 0


def cell(s):
    """s padded to one column width, for a table's status column."""
    return check(s).ljust(WIDTH)


def line(s, text):
    """One status line: the padded status, two spaces, the text."""
    return "%s  %s" % (cell(s), text)
