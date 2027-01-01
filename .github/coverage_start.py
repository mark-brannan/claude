"""Start coverage in a python that runs this repo's own code, and in no other.

CI's tool-tests imports this at the start of every python, through a .pth file.
Coverage's own .pth starts it in each test's stand-in commands too: with it,
prose-to-lean's suite went from 16 to 21 s on GitHub to 88 to 202 s.
COVERAGE_ROOT is the checkout; a test that times a tool empties it.
"""
import os
import sys


def ours(root, args):
    """Whether this python runs a file under root, or code given by -c or -m."""
    for arg in args:
        if arg in ("-c", "-m"):
            return True
        if not arg.startswith("-"):
            return os.path.realpath(arg).startswith(os.path.realpath(root) + os.sep)
    return False


root = os.environ.get("COVERAGE_ROOT")
if root and ours(root, sys.orig_argv[1:]):
    import coverage
    os.environ["COVERAGE_PROCESS_START"] = os.environ["COVERAGE_RCFILE"]
    try:
        coverage.process_startup()
    finally:
        del os.environ["COVERAGE_PROCESS_START"]  # or the a1_coverage.pth that coverage installs would start it in every child
