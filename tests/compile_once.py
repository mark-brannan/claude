"""Compile a tool once per test run, not once per call.

A suite that runs a tool a few hundred times pays for Python compiling the
same source each time: the script always, and lib/ too, since the tools turn
bytecode writing off. Importing this compiles lib/ into its __pycache__, as
Python itself would, and stand_in(tool) returns a small script that runs the
tool's compiled code. Each call is still its own fresh interpreter, with the
tool as __main__ under its own path. Both are compiled from the source as it
is when the suite starts.
"""
import atexit
import compileall
import marshal
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRATCH = Path(tempfile.mkdtemp(prefix="compile-once-"))
atexit.register(shutil.rmtree, SCRATCH, True)

# What Python does for a script, less the compile.
RUN = """\
import marshal, os, sys
__file__ = sys.argv[0] = {tool!r}
sys.path[0] = os.path.dirname(__file__)
with open({code!r}, "rb") as fh:
    code = marshal.load(fh)
del fh, marshal, os, sys
exec(code)
"""


def stand_in(tool):
    """A script to run in place of tool, a Python script: the same run, compiled already."""
    tool = Path(tool)
    code, script = SCRATCH / f"{tool.name}.code", SCRATCH / tool.name
    code.write_bytes(marshal.dumps(compile(tool.read_bytes(), str(tool), "exec", dont_inherit=True)))
    script.write_text(RUN.format(tool=str(tool), code=str(code)))
    return script


for source in (ROOT / "lib").glob("*.py"):
    if not source.name.endswith(".test.py"):
        compileall.compile_file(source, quiet=2)  # skips one already up to date
