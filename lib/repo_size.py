"""How big each standard repo is, by kind of line, and how much of it is copied,
read from the clones on this machine. Imported by bin/metrics-db, never run
directly; stdlib only. What each figure means: docs/metrics-dashboard-spec.md.

A commit never changes, so its figures are kept in repo_snap and measured once;
a change to this file forgets them all. The other tables are rewritten each run.
The tables are in bin/metrics-db's SCHEMA.
"""
import datetime as dt
import hashlib
import io
import json
import os
import re
import time
import tokenize
from collections import Counter
from subprocess import CalledProcessError

import gitrun

REPO_LIST = ".local/share/vended-repos.txt"  # under $HOME
RUN = 6          # lines in a row that make a copy
BIGGEST = 10     # files named
DAY = 86400
AGO = (0, 7, 14, 28)  # days back from now that the tiles and tables compare
TIMEOUT = 120    # seconds for one git call; the slowest measured is under one

# Comment markers by extension: (to the end of the line, opening, closing).
C_LIKE = ("//", "/*", "*/")
HASH = ("#", None, None)
PYTHON = "python"
LANGUAGES = {
    ".py": PYTHON, ".sql": ("--", "/*", "*/"), ".lua": ("--", "--[[", "]]"), ".lean": ("--", "/-", "-/"),
    ".tla": ("\\*", "(*", "*)"), ".v": (None, "(*", "*)"),
    **dict.fromkeys((".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx", ".css", ".scss", ".less", ".go",
                     ".rs", ".c", ".h", ".cc", ".cpp", ".hpp", ".ino", ".java", ".kt", ".swift", ".cs", ".scad"), C_LIKE),
    **dict.fromkeys((".sh", ".bash", ".zsh", ".awk", ".jq", ".rb", ".pl", ".r", ".ps1", ".feature"), HASH),
}
TEST = re.compile(r"(^|/)(tests?|__tests__)/|\.(test|spec)\.|(^|/)test_|_test\.|\.feature$")
GENERATED_DIR = re.compile(r"(^|/)(generated|dist|build|vendor)/")
GENERATED_HEAD = re.compile(r"@generated\b"
                            r"|\bgenerated\b.*\b(do not|don't) (hand-?)?edit\b"
                            r"|\b(do not|don't) (hand-?)?edit\b.*\bgenerated\b"
                            r"|\bgenerated\b.*\bnot this file\b", re.I | re.S)
RECORD = re.compile(r"(^|/)(changelog|(\w+_)?decisions)\.md$|(^|/)adr/", re.I)  # kept as written, never trimmed
CAPS = ("docs/budgets.json", ".prose-budgets.json")  # a repo's line caps, bin/prose-budget's CONFIG_NAMES
ONE_LINE = 110   # characters of a list item that fit one rendered line (rules/writing.md)
ITEM = re.compile(r"( *)(?:[-*+]|\d+[.)]) +(.*)")
MARKUP = re.compile(r"!?\[([^\]]*)\]\([^)]*\)|[*`]")
LAYOUT = (tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER)

COUNTS = ("code", "comment", "test", "markdown", "blank", "generated")


def language(path, text):
    """A program file's comment markers, by extension, or by its #! line when it has none; else None."""
    ext = os.path.splitext(path)[1].lower()
    if ext or not text.startswith("#!"):
        return LANGUAGES.get(ext)
    first = text.split("\n", 1)[0]
    return PYTHON if "python" in first else C_LIKE if re.search(r"\b(node|deno|bun)\b", first) else HASH


def is_generated(path, text):
    return bool(GENERATED_DIR.search(path) or GENERATED_HEAD.search("\n".join(text.split("\n", 5)[:5])))


def lines_of(text):
    lines = text.split("\n")
    return lines[:-1] if not lines[-1] else lines


def python_comments(text, lines):
    """How many lines hold only a comment or a docstring."""
    note, code, held, fresh = set(), set(), set(), True
    try:
        for t in tokenize.generate_tokens(io.StringIO(text).readline):
            if t.type in LAYOUT:
                if t.type in (tokenize.NEWLINE, tokenize.ENDMARKER):
                    note |= held
                    held, fresh = set(), True
                continue
            span = range(t.start[0], t.end[0] + 1)
            if t.type == tokenize.COMMENT:
                note.update(span)
                continue
            code |= held  # the string went on into an expression: not a docstring
            held = set(span) if t.type == tokenize.STRING and fresh else set()
            if not held:
                code.update(span)
            fresh = False
    except (tokenize.TokenError, SyntaxError):  # not Python this version reads: count what is plainly a comment
        return sum(s.strip().startswith("#") for s in lines)
    return sum(1 for i in note - code if lines[i - 1].strip())


def marked_comments(markers, lines):
    """The same for a language with comment markers. A comment opened after code on its line is not seen."""
    to_end, opens, closes = markers
    n, inside = 0, False
    for s in filter(None, map(str.strip, lines)):
        while True:
            if inside:
                _, inside, s = s.partition(closes)
                inside = not inside
                s = s.strip()
                if inside or s in ("", "}"):  # "}" closes a JSX {/* comment */}
                    n += 1
                    break
            elif opens and s.lstrip("{ ").startswith(opens):
                inside, s = True, s.partition(opens)[2]
            elif to_end and s.startswith(to_end):
                n += 1
                break
            else:
                break
    return n


def paste_share(files):
    """Percent of these files' non-blank lines in a run of RUN lines seen more than once. files:
    a hash of each non-blank line, spaces collapsed. None when there is no line to share."""
    runs = [[hash(r) for r in zip(*(lines[i:] for i in range(RUN)))] for lines in files]
    seen = Counter(h for r in runs for h in r)
    copied = 0
    for r in runs:
        end = 0  # lines before this one are counted
        for i, h in enumerate(r):
            if seen[h] > 1:
                copied += i + RUN - max(i, end)
                end = i + RUN
    total = sum(map(len, files))
    return 100 * copied / total if total else None


def long_items(text):
    """[(line, characters over)] of the list items longer than both one rendered line and the shortest
    item beside them, as a reader sees them: links and emphasis stripped, code blocks skipped."""
    lists, open_lists, fence, after_blank = [], {}, None, False
    for i, s in enumerate(lines_of(text), 1):
        bare = s.strip()
        if fence or bare.startswith(("```", "~~~")):
            fence = re.match(r"`{3,}|~{3,}", bare)[0] if not fence else None if bare.startswith(fence) else fence
            after_blank = False
            continue
        item = ITEM.match(s)
        if item:
            depth = len(item[1])
            open_lists = {d: x for d, x in open_lists.items() if d <= depth}
            if depth not in open_lists:
                open_lists[depth] = []
                lists.append(open_lists[depth])
            open_lists[depth].append([i, item[2]])
        elif bare and (s.startswith("#") or after_blank and not s.startswith(" ")):
            open_lists = {}
        elif bare and open_lists:
            open_lists[max(open_lists)][-1][1] += " " + bare
        after_blank = not bare
    out = []
    for found in lists:
        sizes = [len(" ".join(MARKUP.sub(r"\1", words).split())) for _, words in found]
        most = max(ONE_LINE, min(sizes))
        out += [(line, size - most) for (line, _), size in zip(found, sizes) if size > most and len(found) > 1]
    return sorted(out)


class Clone:
    """One repo's clone, and what its files hold, read once however many commits share them."""

    def __init__(self, path):
        self.path, self.files = path, {}

    def git(self, *args, **kw):
        return gitrun.run("-C", self.path, *args, timeout=TIMEOUT, check=True, binary=True, **kw).stdout

    def main(self):
        """[(commit, time)] of main, newest first: as last fetched, else the local branch; [] with neither."""
        for ref in ("refs/remotes/origin/main", "refs/heads/main"):
            log = gitrun.run("-C", self.path, "log", "--first-parent", "--format=%H %ct", ref, "--", timeout=TIMEOUT)
            if log.returncode == 0:
                return [(sha, int(at)) for sha, at in map(str.split, log.stdout.splitlines())]
            if log.returncode != 128:  # 128: no such branch, or one it cannot read
                log.check_returncode()
        return []

    def shallow(self):
        own = os.path.join(self.path, ".git")
        if os.path.isdir(own):  # not a worktree: one less process for every clone on every build
            return os.path.exists(os.path.join(own, "shallow"))
        return self.git("rev-parse", "--is-shallow-repository").strip() == b"true"

    def read(self, names):
        """{name: text} for blob ids or commit:path names; one that is missing or binary is left out."""
        if not names:
            return {}
        raw, out, at = self.git("cat-file", "--batch", input="\n".join(names).encode()), {}, 0
        for name in names:
            end = raw.index(b"\n", at)
            head, at = raw[at:end], end + 1
            if head.endswith(b" missing"):
                continue
            size = int(head.split()[-1])
            if b"\0" not in raw[at:at + size]:
                out[name] = raw[at:at + size].decode("utf-8", "replace")
            at += size + 1
        return out

    def measure(self, path, text):
        """(kind, comment lines, blank lines, all lines, a hash of each non-blank line), or None when not counted."""
        markers = language(path, text)
        if not markers and not path.lower().endswith(".md"):
            return None
        lines = lines_of(text)
        if is_generated(path, text):
            return "generated", 0, 0, len(lines), []
        kept = [hash(" ".join(s.split())) for s in lines if s.strip()]
        kind = "markdown" if not markers else "test" if TEST.search(path) else "code"
        notes = 0 if kind != "code" else python_comments(text, lines) if markers == PYTHON else marked_comments(markers, lines)
        return kind, notes, len(lines) - len(kept), len(lines), kept

    def snap(self, commit):
        """One commit's figures, a dict of repo_snap's columns."""
        entries = []
        for e in filter(None, self.git("ls-tree", "-r", "-z", commit).split(b"\0")):
            meta, path = e.split(b"\t", 1)
            mode, _, sha = meta.decode().split()
            path = path.decode("utf-8", "replace")
            ext = os.path.splitext(path)[1].lower()
            if mode.startswith("100") and (not ext or ext == ".md" or ext in LANGUAGES):
                entries.append((path, sha))
        need = [e for e in entries if e not in self.files]
        texts = self.read(list({sha for _, sha in need}))
        for path, sha in need:
            self.files[path, sha] = self.measure(path, texts[sha]) if sha in texts else None
        got = [(path, self.files[path, sha]) for path, sha in entries if self.files[path, sha]]
        n = Counter()
        for _, (kind, notes, blank, total, _) in got:
            n["blank"] += blank
            n["comment"] += notes
            n[kind] += total - blank - notes
        share = {k: paste_share([m[4] for _, m in got if m[0] == k]) for k in ("code", "test")}
        largest = sorted(((m[3], path) for path, m in got if m[0] == "code"), key=lambda f: (-f[0], f[1]))[:BIGGEST]
        return {**{k: n[k] for k in COUNTS}, "paste_code": share["code"], "paste_test": share["test"],
                "largest": json.dumps(largest)}

    def trim(self, commit):
        """[[path, line of the longest item, long items, characters over, lines over the file's cap]] of one
        commit's markdown files with anything to cut."""
        listed = self.git("ls-tree", "-r", "-z", "--name-only", commit).decode("utf-8", "replace").split("\0")
        paths = [p for p in listed if p.lower().endswith(".md") and "\n" not in p and not RECORD.search(p)]
        caps_at = next((c for c in CAPS if c in listed), None)
        texts = self.read([f"{commit}:{p}" for p in paths + [caps_at] * bool(caps_at)])
        try:
            caps = json.loads(texts.get(f"{commit}:{caps_at}", "{}")).get("lines", {})
        except (ValueError, AttributeError):
            caps = {}
        out = []
        for path in paths:
            text = texts.get(f"{commit}:{path}")
            if text is None or is_generated(path, text):
                continue
            items, cap = long_items(text), caps.get(path) if isinstance(caps, dict) else None
            past = max(len(lines_of(text)) - cap, 0) if type(cap) is int else 0
            if items or past:
                worst = max(items, key=lambda x: x[1])[0] if items else 1
                out.append([path, worst, len(items), sum(over for _, over in items), past])
        return out


def when(history, now):
    """{label: the time main is read at}: "0" to "28" days ago, and each week's Monday for that
    week's end, from the week before the first commit."""
    out = {str(d): now - d * DAY for d in AGO}
    day = dt.datetime.fromtimestamp(history[-1][1], dt.timezone.utc).date()
    monday = day - dt.timedelta(days=day.weekday() + 7)
    while (start := dt.datetime.combine(monday, dt.time(), dt.timezone.utc).timestamp()) <= now:
        out[monday.isoformat()] = min(start + 7 * DAY - 1, now)
        monday += dt.timedelta(days=7)
    return out


def load_repo(cx, repo, path, now):
    """Fill repo_at and repo_snap for one clone. Returns why it could not be read, or None."""
    clone = Clone(path)
    history = clone.main()
    if not history:
        return "no readable main here"
    before = None if clone.shallow() else ""  # no commit yet: nothing there, or a past this clone does not hold
    at = {label: next((sha for sha, t in history if t <= then), before) for label, then in when(history, now).items()}
    at["0"] = history[0][0]
    known = {r[0] for r in cx.execute("select commit_sha from repo_snap where repo = ?", (repo,))}
    for sha in dict.fromkeys(at.values()):
        if sha and sha not in known:
            row = {"repo": repo, "commit_sha": sha, **clone.snap(sha)}
            cx.execute(f"insert into repo_snap({','.join(row)}) values ({','.join('?' * len(row))})", list(row.values()))
    head = at["0"]
    if not cx.execute("select 1 from repo_trim where repo = ? and commit_sha = ?", (repo, head)).fetchone():
        files = json.dumps(clone.trim(head))
        cx.execute("delete from repo_trim where repo = ?", (repo,))
        cx.execute("insert into repo_trim values (?,?,?)", (repo, head, files))
    cx.executemany("insert into repo_at values (?,?,?)", [(repo, label, sha) for label, sha in at.items()])
    return None


def load_largest(cx, paths):
    """The biggest code files of all these repos, with their size 28 days ago."""
    biggest = sorted((-lines, repo, path) for repo, largest in cx.execute(
        "select a.repo, s.largest from repo_at a join repo_snap s using (repo, commit_sha) where a.at = '0'")
        for lines, path in json.loads(largest))[:BIGGEST]
    past = dict(cx.execute("select repo, commit_sha from repo_at where at = '28'"))
    for repo in {r for _, r, _ in biggest}:
        names = {f"{past[repo]}:{p}": (n, p) for n, r, p in biggest if r == repo}
        try:
            texts = Clone(paths[repo]).read(list(names)) if past[repo] else {}
        except CalledProcessError:  # the files keep their row, with no earlier size
            texts = {}
        cx.executemany("insert into repo_largest values (?,?,?,?)", [
            (repo, p, -n, len(lines_of(texts[name])) if name in texts else None) for name, (n, p) in names.items()])


def load(cx, home, roots, now=None):
    """Read every standard repo's clone, found by name under roots. Returns (repos read, repos listed)."""
    now = now or time.time()
    with open(__file__, "rb") as f:
        rules = hashlib.sha256(f.read()).hexdigest()
    if cx.execute("select value from meta where key = 'repo_rules'").fetchone() != (rules,):
        cx.execute("delete from repo_snap")
        cx.execute("delete from repo_trim")
        cx.execute("insert or replace into meta values ('repo_rules', ?)", (rules,))
    for t in ("repo_at", "repo_listed", "repo_largest"):
        cx.execute(f"delete from {t}")
    try:
        with open(os.path.join(home, REPO_LIST), encoding="utf-8") as f:
            repos = list(dict.fromkeys(filter(None, (line.split("#")[0].strip() for line in f))))
    except FileNotFoundError:
        repos = []
    paths = {}
    for repo in repos:
        path = next((p for p in (os.path.join(r, repo) for r in roots) if os.path.exists(os.path.join(p, ".git"))), None)
        try:
            unread = load_repo(cx, repo, path, now) if path else "no clone here"
        except CalledProcessError as e:
            unread = f"git {e.cmd[3]} failed"
        if not unread:
            paths[repo] = path
        cx.execute("insert into repo_listed values (?,?)", (repo, unread))
        cx.commit()  # a first run is long; the next one starts from what this one measured
    load_largest(cx, paths)
    return len(paths), len(repos)
