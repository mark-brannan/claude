"""Load a script as a module, for a tool that reads through another's code:
bin/ names are hyphenated and have no .py, so `import` cannot name them.
Imported, never run directly; stdlib only.
"""
import importlib.machinery
import importlib.util
import os


def load(path, name=None):
    """The script at path as a new module, left out of sys.modules; named
    after the file (hyphens as underscores) unless name is given."""
    name = name or os.path.basename(path).removesuffix(".py").replace("-", "_")
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return mod
