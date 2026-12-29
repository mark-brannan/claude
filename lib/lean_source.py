"""Lean read as text, with no Lean: its comments, its declarations, and one
declaration's statement with the definitions it rests on, out of a published
proof that has an index of its declarations. Imported by bin/back-translate and
bin/next-statement; stdlib only.

A proof is a key of config.json `proofs`: a GitHub repo of Lean at a commit, and
a repo, at a commit too, that holds the index in the Riemann Proof Atlas's
layout (DECLARATIONS, OUT, REVIEWS below). A row of the index is a name's module,
the line its declaration or the docstring above it starts on, and what it uses.
Both are fetched with git and only ever read: nothing in them is run.

What this cannot see, since Lean never runs: implicit arguments, conversions and
instances Lean fills in, and what a macro expands to. It reads commands that
start in the first column, as Mathlib's style has them.
"""
import bisect
import functools
import gzip
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

import config
import state

DECLARATIONS, OUT, REVIEWS = "data/declarations.json.gz", "data/out-for-review.json", "reviews"
FETCH_SECONDS = 1800  # a network that hangs, not a budget
# how this machine reaches the network: without them a fetch behind a proxy or its own CA fails
NETWORK_ENV = ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy",
               "SSL_CERT_FILE", "SSL_CERT_DIR", "GIT_SSL_CAINFO", "GIT_SSL_CAPATH")

# Lean's letters for a name (Lean.isLetterLike): Python's \w is wider, and
# takes λ, Π and Σ, which Lean reads as symbols. A name goes on with digits,
# _, ', ! and ? and Lean's subscripts (Lean.isIdRest).
LETTER = "A-Za-z_\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u017f\u03b1-\u03ba\u03bc-\u03c9\u0391-\u039f\u03a1\u03a2\u03a4-\u03a9\u03ca-\u03fb\u1f00-\u1ffe\u2100-\u214f\U0001d49c-\U0001d59f"
REST = LETTER + "0-9'!?\u2080-\u2089\u2090-\u209c\u1d62-\u1d6a\u2c7c"
# What Lean lexes as one piece, so a `--` or `/-` inside it opens no comment:
# a quoted name, a raw string, a string, a whole name (so the `'` that may end
# one opens no character), a character.
LEXEME = re.compile(rf'''«[^»]*»|(?<![{REST}»])r(?P<hash>#*)".*?"(?P=hash)|"(?:\\.|[^"\\])*"|[{LETTER}][{REST}]*|'(?:\\.|[^'\\])\'''', re.S)
PIECE = re.compile(rf"(?P<gone>/-|--[^\n]*)|{LEXEME.pattern}", re.S)
EDGE = re.compile("/-|-/")
NAME = rf"(?:«[^»]*»|[{LETTER}][{REST}]*)(?:\.(?:«[^»]*»|[{LETTER}][{REST}]*))*"

PART = re.compile(r"«([^»]+)»|([^.«»\s]+)")

PROVED = ("theorem", "lemma")
KINDS = {"lemma": "theorem", "def": "definition", "abbrev": "definition", "irreducible_def": "definition",
         "class abbrev": "class", "class inductive": "class"}
DECL = r"theorem|lemma|def|abbrev|irreducible_def|instance|structure|class(?:\s+(?:abbrev|inductive))?|inductive|opaque|axiom"
MODIFIER = r"private|protected|public|noncomputable|unsafe|partial|nonrec|scoped|local"
SCOPE = "namespace|section|end|mutual"
CONTEXT = "variable|universe|open|include|omit"  # what a later declaration is read under
SYNTAX = r"notation3?|infix[lr]?|prefix|postfix|macro|macro_rules|syntax|elab|elab_rules"
OTHER = "import|module|attribute|set_option|seal|unseal|example|alias|initialize|deriving|export|add_decl_doc|run_cmd|assert_not_exists|suppress_compilation|library_note|simproc|declare_[a-z_]+"
START = re.compile(rf"(?:@\[|#|(?:{MODIFIER}|{DECL}|{SCOPE}|{CONTEXT}|{SYNTAX}|{OTHER})(?![{REST}.]))")
HEAD = re.compile(rf"\s*(?:(?:{MODIFIER})\s+)*({DECL}|{SCOPE}|{CONTEXT}|{SYNTAX}|attribute)(?![{REST}])\s*({NAME})?")
IN = re.compile(r"\sin\s*$")
IN_THEN = re.compile(rf"\sin\s+(?=(?:@\[|(?:{MODIFIER}|{DECL})\s))")
BOUND = re.compile(rf"(?<![{REST}.])(?:let|letI|have|haveI)(?![{REST}])")
CASE = re.compile(r"\n[ \t]*\|[^\n]*(?:=>|↦)")


class Missing(Exception):
    """What was asked for is not in the source; the text says why."""


# ---------------------------------------------------------------------- names
def parts(name):
    """The components of a Lean name: "A.«1.2».b" -> ["A", "1.2", "b"]."""
    return [a or b for a, b in PART.findall(name)]


def reading(keep, name):
    """The file in keep that holds a declaration's readings."""
    return Path(keep) / (re.sub(r"[^\w.'-]", "_", ".".join(parts(name))) + ".jsonl")


# ------------------------------------------------------------------- one file
def _bare(src, blank):
    """src with its comments and docstrings gone, or, if blank, as spaces: every offset and line then stays."""
    out, i = [], 0
    while m := PIECE.search(src, i):
        out.append(src[i:m.start()])
        i = m.end()
        if not m["gone"]:
            out.append(m[0])
            continue
        deep = m["gone"] == "/-"
        while deep and (edge := EDGE.search(src, i)):
            deep, i = deep + (1 if edge[0] == "/-" else -1), edge.end()
        if deep:  # never closed
            i = len(src)
        if blank:
            out.append(re.sub(r"[^\n]", " ", src[m.start():i]))
    return "".join([*out, src[i:]])


def uncommented(src):
    """Lean source without its comments and docstrings; a `--` in a string stays."""
    return "\n".join(ln.rstrip() for ln in _bare(src, False).splitlines() if ln.strip())


def closed(text, i):
    """The offset after the bracket that closes the one at i."""
    deep = 0
    for j in range(i, len(text)):
        deep += (text[j] in "([{⟨") - (text[j] in ")]}⟩")
        if not deep:
            return j + 1
    return len(text)


def unmarked(text):
    """A command's bare text without the attributes it opens with."""
    text = text.lstrip()
    while text.startswith("@["):
        text = text[closed(text, 1):].lstrip()
    return text


def above(lines, first):
    """The comment that touches a declaration from above: `--` lines, or one `/- -/` block."""
    i = first - 1
    if i and lines[i - 1].rstrip().endswith("-/"):
        start = next((j for j in range(i - 1, -1, -1) if lines[j].lstrip().startswith("/-")), i)
        return lines[start:i]
    while i and lines[i - 1].lstrip().startswith("--"):
        i -= 1
    return lines[i:first - 1]


def statement(text):
    """A theorem's bare text up to its proof: to the `:=` outside every bracket that is no `let`'s, or its first case."""
    deep, bound, i = 0, 0, 0
    while i < len(text):
        if m := LEXEME.match(text, i):
            bound += bool(not deep and BOUND.fullmatch(m[0]) and text[i - 1:i] != ".")
            i += len(m[0])
            continue
        if text[i] in "([{⟨⟦":
            deep += 1
        elif text[i] in ")]}⟩⟧":
            deep -= 1
        elif not deep and text.startswith(":=", i):
            if not bound:
                return text[:i].rstrip()
            bound, i = bound - 1, i + 1
        elif not deep and CASE.match(text, i):
            return text[:i].rstrip()
        i += 1
    return text.rstrip()


def _commands(bare):
    """(first line, text) of each command: from a first-column keyword to the
    next one, a lone attribute joined to the command under it, a trailing blank off."""
    lines, starts, held = bare.split("\n"), [], False
    for n, ln in enumerate(lines):
        if START.match(ln):
            if not held:
                starts.append(n)
            held = ln.startswith("@[") and not unmarked("\n".join(lines[starts[-1]:n + 1]))
        elif held:  # an attribute that runs over lines, or a blank under it
            held = not unmarked("\n".join(lines[starts[-1]:n + 1]))
    for a, b in zip(starts, [*starts[1:], len(lines)]):
        yield a + 1, "\n".join(lines[a:b]).rstrip()


class File:
    """A Lean file's declarations in order, each {kind, name, first, last, text, context}:
    lines from 1, the name in full (None for an instance Lean names), and the
    commands it is read under, in order, as (keyword, text)."""

    def __init__(self, path):
        self.declared, self.scopes = [], [("", [])]
        prefix = []
        for first, text in _commands(_bare(Path(path).read_text(encoding="utf-8", errors="replace"), True)):
            head, body = HEAD.match(unmarked(text)), text
            while (cut := IN_THEN.search(body)) and re.match(rf"(?:{CONTEXT}|set_option)\s", unmarked(body)):
                prefix.append((head[1] if head else "", body[:cut.end()].strip()))  # `open X in theorem ...`, on one line
                body = body[cut.end():]
                head = HEAD.match(unmarked(body))
            if IN.search(body) and (not head or not re.fullmatch(DECL, head[1])):
                prefix.append((head[1] if head else "", body))
                continue
            if head:
                self._take(head, first, first + text.count("\n"), body, prefix)
            prefix = []
        self.lasts = [d["last"] for d in self.declared]

    def _take(self, head, first, last, text, prefix):
        word, name = " ".join(head[1].split()), head[2] or ""
        if word in ("namespace", "section", "mutual"):
            self.scopes.append((name if word == "namespace" else "", []))
        elif word == "end":
            if len(self.scopes) > 1:
                self.scopes.pop()
        elif re.fullmatch(DECL, word):
            spaces = [ns for ns, _ in self.scopes if ns]
            full = name.removeprefix("_root_.") if name.startswith("_root_.") else ".".join([*spaces, name])
            self.declared.append({
                "kind": word, "name": full if name else None, "first": first, "last": last, "text": text,
                "context": [c for _, held in self.scopes for c in held] + [p for p in prefix if p[0] in CONTEXT.split("|")]})
        elif word != "attribute" or re.search(r"\[\s*local\b", text):
            self.scopes[-1][1].append((word, text))

    def at(self, line):
        """The declaration that holds a line, or the first one under it: an index may name its docstring's line."""
        n = bisect.bisect_left(self.lasts, line)
        return self.declared[n] if n < len(self.declared) else None


# ------------------------------------------------------------- what uses a name
def uses_at(text, names):
    """The lines, from 0, of a bare text that use one of the names in full, with its first parts left
    off, or behind a term, as in `h.landau`. A bound variable of the same name counts too."""
    by, out = {parts(n)[-1]: parts(n) for n in names}, []
    for n, ln in enumerate(text.split("\n")):
        for said in map(parts, re.findall(NAME, ln)):
            full = by.get(said[-1]) if said else None
            if full and (said == full[-len(said):] or len(said) > 1 and said[0][:1].islower()):
                out.append(n)
                break
    return out


def excerpt(path, d, names, chars):
    """A declaration that uses one of the names, comments and all: the comment above it and its text, or past
    chars its statement and the lines around each use, a `…` for what is left out."""
    lines = Path(path).read_text(encoding="utf-8", errors="replace").split("\n")
    own, bare = lines[d["first"] - 1:d["last"]], _bare("\n".join(lines[d["first"] - 1:d["last"]]), True)
    whole = "\n".join([*above(lines, d["first"]), *own])
    if len(whole) <= chars:
        return whole
    keep = {n + k for n in uses_at(bare, names) for k in range(-2, 3)} | set(range(statement(bare).count("\n") + 1))
    out = above(lines, d["first"])
    for n, ln in enumerate(own):
        if n in keep:
            out.append(ln)
        elif out[-1:] != ["  …"]:
            out.append("  …")
    cut = "\n".join(out)
    return cut if len(cut) <= chars else cut[:chars] + "\n  …"


def used_by(found, module, names, most, chars):
    """What bin/back-translate shows of the declarations that use one: at most `most` of found, (name, module, path,
    declaration) each, one a file in turn, the other files before its own, and how many there are."""
    turn, order = defaultdict(int), []
    for n, m, path, d in sorted(found, key=lambda x: (x[1], x[3]["first"])):
        order.append((turn[m], m == module, m, n, path, d))
        turn[m] += 1
    return {"of": len(order), "shown": [
        {"name": n, "module": m, "kind": KINDS.get(d["kind"], d["kind"]), "text": excerpt(path, d, names, chars // most)}
        for _, _, m, n, path, d in sorted(order, key=lambda x: x[:4])[:most]]}


IMPORT = re.compile(rf"^(?:public\s+)?(?:meta\s+)?import\s+(?:all\s+)?({NAME})", re.M)


def users_in(folders, module, name, most, chars):
    """used_by for a declaration of a project on disk, by its name in the source text of the module it is in and of
    those that import that. A file a link leads out of its folder to is not read."""
    texts = {}
    for folder in map(os.path.realpath, folders):
        for d, inside, files in os.walk(folder):
            inside[:] = [x for x in inside if not x.startswith(".")]
            for f in files:
                p = os.path.join(d, f)
                if f.endswith(".lean") and os.path.realpath(p).startswith(folder + os.sep) and os.path.isfile(p):
                    m = tuple(os.path.relpath(p, folder)[:-5].split(os.sep))
                    texts.setdefault(m, (p, Path(p).read_text(encoding="utf-8", errors="replace")))
    over = defaultdict(set)
    for m, (_, text) in texts.items():
        for n in IMPORT.findall(text) if "import" in text else ():
            over[tuple(parts(n))].add(m)
    seen, todo = set(), [tuple(parts(module))]
    while todo:
        if (m := todo.pop()) not in seen:
            seen.add(m)
            todo += over[m]
    found, last = [], parts(name)[-1]
    for m in seen & set(texts):
        path, text = texts[m]
        for d in File(path).declared if last in text else ():
            body = unmarked(d["text"])
            if d["name"] != name and uses_at(body[HEAD.match(body).end():], [name]):  # past its own name, which may end the same
                found.append((d["name"] or "(an instance with no name)", ".".join(m), path, d))
    return {**used_by(found, module, [name], most, chars), "by_name": True}


# ------------------------------------------------------------ a published proof
def git(d, *args):
    """git with none of this machine's git settings or credentials, https only, no hook; its proxy and CAs are kept."""
    env = {"PATH": os.environ["PATH"], "HOME": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "https"}
    env |= {k: os.environ[k] for k in NETWORK_ENV if k in os.environ}
    try:
        p = subprocess.run(["git", "-C", str(d), "-c", "core.hooksPath=/dev/null", *args], capture_output=True, text=True,
                           timeout=FETCH_SECONDS, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Missing(f"git {args[0]}: {e}") from e
    if p.returncode:
        raise Missing(f"git {args[0]}: " + " ".join(p.stderr.split())[-300:])


def fetched(repo, commit):
    """The folder a GitHub repo's files at a commit are in, fetched the first time."""
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "lean-source"
    d = base / f"{repo.replace('/', '--')}@{commit}"
    if not d.exists():
        base.mkdir(parents=True, exist_ok=True)
        new = Path(tempfile.mkdtemp(prefix=".new-", dir=base))
        try:
            git(new, "init", "-q")
            git(new, "config", "core.symlinks", "false")  # a link in the repo could name a file of ours
            git(new, "fetch", "-q", "--depth", "1", f"https://github.com/{repo}", commit)
            git(new, "checkout", "-q", "--detach", commit)
            try:
                new.rename(d)
            except OSError:  # another run got there first
                if not d.exists():
                    raise
        finally:
            shutil.rmtree(new, ignore_errors=True)
    return d


def names():
    """The proofs config.json has."""
    try:
        return [k for k, v in config.get("proofs").items() if isinstance(v, dict)]
    except config.ConfigError:
        return []


def kept_in(proof):
    """The state-repo folder a proof's readings are kept in."""
    if not (repo := state.state_repo()):
        raise Missing("the state repo is not here to keep readings in; name a folder with --keep")
    return Path(repo) / config.get(f"proofs.{proof}.keep")


class Proof:
    """One of config.json `proofs`, its files and its index."""

    def __init__(self, name):
        self.name, self.at = name, config.get(f"proofs.{name}")
        self.src = fetched(self.at["repo"], self.at["commit"]) / self.at["src"]
        self.atlas = fetched(self.at["index_repo"], self.at["index_commit"])
        with gzip.open(self.atlas / DECLARATIONS, "rt", encoding="utf-8") as f:
            self.index = json.load(f)
        self.modules = defaultdict(list)
        for n, row in self.index.items():
            self.modules[row["module"]].append(n)
        self.over = defaultdict(set)  # name: what the index has using it
        for n, row in self.index.items():
            for u in row["uses"]:
                self.over[u].add(n)
        self.file = functools.cache(self._file)
        self.beneath = functools.cache(self._beneath)

    def path(self, module):
        """A module's file; its name is the index's, so it may not lead out of the folder."""
        if not re.fullmatch(NAME, module) or not (p := self.src / (module.replace(".", "/") + ".lean")).is_file():
            raise Missing(f"no module {module} in {self.at['repo']}")
        return p

    def _file(self, module):
        return File(self.path(module))

    def declared(self, name):
        """(module, the declaration in its file that gives name), or None: a field's is its structure."""
        row = self.index.get(name)
        if not row:
            return None
        try:
            file = self.file(row["module"])
        except Missing:
            return None
        d = file.at(row["line"]) if row.get("line") else next((d for d in file.declared if d["name"] == name), None)
        return d and (row["module"], d)

    def direct(self, name, d):
        """(the definitions a declaration's meaning uses, those the index has it use and its statement does not name).
        The index mixes a theorem's statement with its proof, so there a definition counts when the statement
        has its last name; a definition has no such split, and all it uses counts."""
        used = [u for u in self.index[name]["uses"] if u in self.index]
        found = {u: at for u in used if (at := self.declared(u)) and at[1]["kind"] not in PROVED and at[1] is not d}
        if d["kind"] not in PROVED:
            return found, []
        said = {part for n in re.findall(NAME, statement(d["text"])) for part in n.split(".")}
        named = {u: at for u, at in found.items() if u.rpartition(".")[2] in said}
        shown = {id(at[1]) for at in named.values()}
        return named, [u for u, at in found.items() if u not in named and id(at[1]) not in shown and at[1]["name"] == u]

    def inside(self, m, d):
        """A type's constructors and fields, which have rows of their own."""
        return [k for k in self.modules[m] if d["name"] and k.startswith(d["name"] + ".") and
                self.index[k].get("line") and self.file(m).at(self.index[k]["line"]) is d]

    def users(self, name, most, chars):
        """used_by for a statement, from the index. One in a module the config skips is counted and not shown."""
        module, d = self.declared(name)
        names, found = {name, *self.inside(module, d)}, {}
        for n in sorted(set().union(*(self.over[k] for k in names))):
            if (at := self.declared(n)) and at[1] is not d:
                found.setdefault(id(at[1]), (at[1]["name"] or n, at[0], self.path(at[0]), at[1]))
        shown = [x for x in found.values() if x[1] not in self.at.get("skip", ())]
        return {**used_by(shown, module, names, most, chars), "of": len(found)}

    def _beneath(self, name):
        """[(name, module, declaration)] of every definition under a declaration's meaning, nearest first."""
        module, d = self.declared(name)
        seen, out, todo = {id(d)}, [], list(self.direct(name, d)[0].items())
        while todo:
            later = []
            for n, (m, under) in todo:
                if id(under) in seen:
                    continue
                seen.add(id(under))
                own = under["name"] if under["name"] in self.index else n
                out.append((own, m, under))
                for k in {own, n, *self.inside(m, under)}:
                    later += self.direct(k, under)[0].items()
            todo = later
        return out

    def row(self, name, module, d, opens):
        """A declaration as bin/back-translate takes one. Its signature is the commands it is read under, then a theorem's statement."""
        under = [text for word, text in d["context"] if opens or word != "open"]
        told = "\n".join(uncommented(t) for t in [*under, *([statement(d["text"])] if d["kind"] in PROVED else [])])
        return {"name": name, "kind": KINDS.get(d["kind"], d["kind"]), "signature": told,
                "file": str(self.path(module)), "first": d["first"], "last": d["last"]}

    def read(self, module, name, most):
        """What bin/back-translate's read_lean gives, from the source. Definitions
        past `most` characters in all, the furthest beneath, are named and not shown."""
        if self.index.get(name, {}).get("module") != module or not (at := self.declared(name)):
            raise Missing(f"no declaration {name} in {module}")
        d = at[1]
        if d["name"] and d["name"] != name:
            raise Missing(f"Lean generates {name} from {d['name']}: read that")
        rests, left, size = [], [], 0
        for n, m, under in self.beneath(name):
            size += len(under["text"])
            if size > most:
                left.append(n)
            else:
                rests.append(self.row(n, m, under, opens=False))
        where = f"{self.at['src']}/{module.replace('.', '/')}.lean"
        return {"target": self.row(name, module, d, opens=True), "rests_on": rests, "library": [], "axioms": [],
                "hole_in_meaning": any(re.search(r"\bsorry\b", x["text"]) for x in [
                    {"text": statement(d["text"]) if d["kind"] in PROVED else d["text"]}, *(u for _, _, u in self.beneath(name))]),
                "outside": True,
                "from_source": {"commit": self.at["commit"], "module": module, "atlas": self.at["index_repo"], "left": left, "unnamed": sorted(self.direct(name, d)[1]),
                                "url": f"https://github.com/{self.at['repo']}/blob/{self.at['commit']}/{where}#L{d['first']}"}}

    # ------------------------------------------------------- what to read next
    def approvals(self):
        """{module: how many people approved it}. A review filed on someone's behalf is that person's.
        Only who and what is read of a review, never its notes."""
        by = defaultdict(set)
        for f in (self.atlas / REVIEWS).glob("*.json"):
            r = json.loads(f.read_text(encoding="utf-8"))
            if r.get("kind") == "approve":
                name = str(r.get("onBehalfOf") or "").split(",")[0]
                by[r["target"]].add(" ".join(name.replace(".", " ").split()).casefold() or f"@{str(r.get('reviewer')).lower()}")
        return {k: len(v) for k, v in by.items()}

    def queue(self, steps=(), read=lambda module, name: False):
        """[(name, module, kind, definitions beneath, approvals)] still to read, the next one first: of the files out for review
        with under two approvals, definitions before theorems, then the fewest definitions beneath."""
        got, out = self.approvals(), []
        for m in json.loads((self.atlas / OUT).read_text(encoding="utf-8"))["reviewers"]:
            if got.get(m, 0) >= 2 or m in self.at.get("skip", ()):
                continue
            for n in self.modules.get(m, ()):
                at = self.declared(n) if not steps or self.index[n]["step"] in steps else None
                if at and at[1]["name"] == n and not read(m, n):
                    kind = KINDS.get(at[1]["kind"], at[1]["kind"])
                    out.append(((kind == "theorem", len(self.beneath(n)), m, at[1]["first"]), (n, m, kind, len(self.beneath(n)), got.get(m, 0))))
        return [row for _, row in sorted(out)]
