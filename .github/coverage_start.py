"""Start coverage in a python that runs this repo's own code, and in no other.

CI's tool-tests imports this at the start of every python, through a .pth file.
Coverage's own .pth starts it in each test's stand-in commands too: with it,
one suite of many small commands went from 16 to 21 s on GitHub to 88 to 202 s.
COVERAGE_ROOT is the checkout; a test that times a tool empties it.
Some suites run their tool in an environment built from scratch: with no
COVERAGE_ROOT at all, the paths come from the .json CI writes beside this file.
"""
import json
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


def paths():
    """The COVERAGE_* paths: the environment's, else the installed file's."""
    if "COVERAGE_ROOT" in os.environ:  # empty turns coverage off
        return os.environ
    try:
        with open(os.path.splitext(__file__)[0] + ".json") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


found = paths()
root = found.get("COVERAGE_ROOT")
if root and ours(root, sys.orig_argv[1:]):
    import coverage
    before = dict(os.environ)
    os.environ.update({k: v for k, v in found.items() if k.startswith("COVERAGE_")})
    os.environ["COVERAGE_PROCESS_START"] = os.environ["COVERAGE_RCFILE"]
    try:
        coverage.process_startup()
    finally:
        # The tool sees the environment its test gave it; and a child left with
        # COVERAGE_PROCESS_START would start through coverage's own .pth.
        os.environ.clear()
        os.environ.update(before)
