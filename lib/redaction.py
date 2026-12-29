"""Take secret-shaped values out of text a hook is about to store or send.
Imported, stdlib only; run directly only by itself, as filter_elsewhere() says.

The patterns are gitleaks' own rule file, unmodified, in gitleaks/ beside
this. To update it, copy config/gitleaks.toml from a newer release over it,
set the version below, and run redaction.test.py.

The Python home for this filter; hooks/session-metrics.jq has its own for
what jq writes. Redact the whole text before cutting it to length: a cut can
drop the line a pattern knows a secret by and leave the secret.

Reading the rules takes Python 3.11. On an older one redact() has a newer
python3.x on the machine do it, and raises Unavailable when there is none:
the caller then keeps its record without the text.
"""
import contextlib
import functools
import glob
import json
import math
import os
import re
import select
import subprocess
import sys
from collections import Counter

try:
    import tomllib
except ModuleNotFoundError:
    tomllib = None

RULES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gitleaks", "gitleaks.toml")
RULES_VERSION = "v8.30.1"
# Go matches in linear time and Python backtracks: a few hundred carriage
# returns after "curl", as a progress bar prints, would hang these two.
SKIP = ("curl-auth-header", "curl-auth-user")
# Their groups hold a fragment, not the secret, so the whole match goes.
WHOLE = ("jwt-base64", "microsoft-teams-webhook")

# A curl command to the end of its line, continued lines and quoted line breaks
# included, then each user option in it with the shell word it takes. The command
# is found once and the options read inside it, and nothing follows either
# pattern's last part to make it back up: that keeps both linear. A quote opens a
# string wherever it stands, and JSON's \" is one too, so where the quoting is
# unclear more goes, never less. Only a quote known to close a string that opened
# right before curl ends a word.
_JSON = r"""\\"(?:\\\\\\"|\\\\(?!\\")|\\[^"\\]|[^\\"])*"""
CURL = re.compile(r"""(?:\\?["'])?\bcurl\b(?:\\\r\n|\\.|\$'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|'[^']*'|[^\n])*""", re.S)
CURL_QUOTED = re.compile(rf"""(?P<cmd>{_JSON}(?=\\")|"(?:\\.|[^"\\])*(?=")|'[^']*(?='))\\?["'](?=[\s,;)\]}}&|]|$)""", re.S)
CURL_USER = re.compile(r"""(?P<k>(?<![\w-])(?:-[0-9A-TV-Za-tv-z#:]*[uU]|--(?:proxy-)?user)(?:["'],|\\\r?\n|[\s=])*)"""
                       r"""(?!-|\\?["']?\+%)"""  # not another option, nor a date's +%H:%M
                       rf"""(?P<v>(?:{_JSON}(?:\\")?|\$'(?:\\.|[^'\\])*'?|"(?:\\.|[^"\\])*"?|'[^']*'?|\\.|[^\s"'\\])+)""", re.S)


def curl_user(m):
    """A curl command without its user:password; a user name alone stays."""
    quoted = CURL_QUOTED.match(m[0])
    end = quoted.end("cmd") if quoted else 0
    return "".join(CURL_USER.sub(lambda u: u["k"] + "[redacted]" if ":" in u["v"] else u[0], part)
                   for part in (m[0][:end], m[0][end:]))


# What gitleaks passes over and a chat holds: a key block cut off before its
# end, a password too short or plain for its entropy test, an Authorization
# header outside a curl command, a user and password in a URL or given to curl,
# and the sk- tokens it has no rule for, Claude's own OAuth token among them.
EXTRA = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", re.S), "[redacted]"),
    (re.compile(r"(?i)(?P<k>(api|access|auth|oauth|bearer|client|secret|private|refresh|session)[_-]?(key|token|secret)"
                r"|_authtoken|passwo?r?d|passphrase|credential)(?P<s>\s*[:=]\s*)[^\s'\"]{6,}"), r"\g<k>\g<s>[redacted]"),
    (re.compile(r"(?i)\b(?P<b>bearer)\s+[A-Za-z0-9._~+/=-]{16,}"), r"\g<b> [redacted]"),
    (re.compile(r"""(?i)(?P<k>\bauthorization[\\"']*\s*[:=][\s\\"']*(?:basic|bearer|token)\s+)(?:\$\([^)]{0,500}\)|`[^`]*`|[^\s"'\\])+"""), r"\g<k>[redacted]"),
    (re.compile(r"""://[^\s/?#"'<>\\:]*:[^\s/?#"'<>\\]*@"""), "://[redacted]@"),
    (CURL, curl_user),
    (re.compile(r"(?:\b|(?<=\\[nrt]))sk-[A-Za-z0-9_-]{20,}"), "[redacted]"),
)

# gitleaks reads code, where a token ends at a quote, a space or a semicolon.
# In prose it also ends at a comma, a bracket or a full stop. Where a rule takes
# base64, a / + or = is part of the value; elsewhere, what runs on after one goes
# too, since it may be the rest of a longer secret.
CODE_END, PROSE_END = r"""(?:[\x60'"\s;]|\\[nr]|$)""", r"(?![A-Za-z0-9_-])[A-Za-z0-9_+/=-]*"
BASE64_END = r"(?![A-Za-z0-9_+/=-])"


def to_python(rx):
    """A Go regular expression as Python reads it. Go lets (?i) start anywhere
    and run to the end of its group; Python wants that stretch wrapped."""
    rx = rx.replace(CODE_END, BASE64_END if "+/" in rx else PROSE_END).replace("[:alnum:]", "a-zA-Z0-9")
    out, opened, in_set = [], [0], False
    for tok in re.findall(r"\\.|\(\?i\)|\[\^?\]?|.", rx, re.S):
        if in_set:
            in_set = tok != "]"
        elif tok[0] == "[":
            in_set = True
        elif tok == "(?i)":
            opened[-1] += 1
            tok = "(?i:"
        elif tok == "(":
            opened.append(0)
        elif tok == ")":
            tok = ")" * opened.pop() + tok
        elif tok == "|":
            tok = ")" * opened[-1] + tok + "(?i:" * opened[-1]
        elif tok == r"\z":
            tok = r"\Z"
        out.append(tok)
    return "".join(out) + ")" * opened[0]


@functools.cache
def compiled(rx):
    return re.compile(to_python(rx), re.A)


@functools.cache
def load():
    """(rules that read text alone, the allowlist every rule shares)"""
    with open(RULES, "rb") as f:
        conf = tomllib.load(f)
    return [r for r in conf["rules"] if "regex" in r and "path" not in r and r["id"] not in SKIP], conf["allowlist"]


def entropy(s):
    return -sum(n / len(s) * math.log2(n / len(s)) for n in Counter(s).values())


def allowed(allow, secret, m):
    if "paths" in allow and allow.get("condition") == "AND":
        return False  # it also asks which file this is, and there is none
    start, end = m.string.rfind("\n", 0, m.start()) + 1, m.string.find("\n", m.end())
    target = {"match": m[0], "line": m.string[start:end if end >= 0 else None]}.get(allow.get("regexTarget"), secret)
    return (any(compiled(rx).search(target) for rx in allow.get("regexes", ()))
            or any(w in secret.lower() for w in allow.get("stopwords", ())))


class Unavailable(Exception):
    """No Python on this machine can read the rules, so the text is not safe to keep."""


# Where installers put a python3.x: cron and ssh have a PATH without these.
PYTHON_DIRS = ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin",
               "/Library/Frameworks/Python.framework/Versions/*/bin", "~/.local/share/uv/python/*/bin")
ANSWER_SECS = 30
_worker = None


def newer_pythons():
    """Every python3.x from 3.11 up on PATH and in PYTHON_DIRS, newest first.
    REDACTION_PYTHON_DIRS, for the tests, is looked in instead of both."""
    dirs = os.environ.get("REDACTION_PYTHON_DIRS")
    dirs = [*os.environ.get("PATH", "").split(os.pathsep), *PYTHON_DIRS] if dirs is None else dirs.split(os.pathsep)
    found = {}
    for d in filter(None, dirs):
        for path in glob.glob(os.path.join(os.path.expanduser(d), "python3.*")):
            m = re.fullmatch(r"python3\.(\d+)", os.path.basename(path))
            if m and int(m[1]) >= 11 and os.access(path, os.X_OK):
                found.setdefault(path, int(m[1]))
    return sorted(found, key=found.get, reverse=True)


def ask(worker, text):
    """The worker's answer for one text; None when it gave none."""
    try:
        worker.stdin.write(json.dumps(text).encode() + b"\n")
        worker.stdin.flush()
        if select.select([worker.stdout], [], [], ANSWER_SECS)[0]:
            return json.loads(worker.stdout.readline())
    except (OSError, ValueError):
        pass
    worker.kill()
    worker.wait()
    # A failed flush leaves the text buffered: left open, the finalizer flushes
    # it again and prints the broken pipe on stderr.
    with contextlib.suppress(OSError):
        worker.stdin.close()
    return None


def filter_elsewhere(text):
    """redact(text), done by this file running under a newer Python. That one is
    kept for the next text and ends when this process closes its stdin."""
    global _worker
    if _worker and _worker.poll() is None:
        got = ask(_worker, text)
        if got is not None:
            return got
    tried = []
    for python in newer_pythons():
        try:
            _worker = subprocess.Popen([python, "-IB", os.path.abspath(__file__)], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            continue
        tried.append(python)
        got = ask(_worker, text)
        if got is not None:
            return got
    raise Unavailable("text left out: taking secrets out of it needs Python 3.11 or later, this is "
                      f"{sys.version_info[0]}.{sys.version_info[1]}, and "
                      + (f"none of {', '.join(tried)} answered" if tried else "no newer python3.x was found"))


def redact(text):
    if tomllib is None:
        return filter_elsewhere(text)
    for rx, rep in EXTRA:
        text = rx.sub(rep, text)
    rules, shared = load()
    low = text.lower()
    for rule in rules:
        if not any(k in low for k in rule["keywords"]):
            continue

        def swap(m):
            group = 0 if rule["id"] in WHOLE else rule.get("secretGroup") or next((i for i, g in enumerate(m.groups(), 1) if g), 0)
            secret = m[group]
            if secret is None:
                return m[0]
            if entropy(secret) < rule.get("entropy", 0) or any(allowed(a, secret, m) for a in (shared, *rule.get("allowlists", ()))):
                return m[0]
            a, b = m.start(group) - m.start(), m.end(group) - m.start()
            return m[0][:a] + "[redacted]" + re.sub(r"^[+/=][A-Za-z0-9_+/=-]*", "", m[0][b:])

        text = compiled(rule["regex"]).sub(swap, text)
    return text


if __name__ == "__main__":
    if tomllib is None:  # never look for a third
        sys.exit("redaction: needs Python 3.11 or later")
    for line in sys.stdin.buffer:
        print(json.dumps(redact(json.loads(line))), flush=True)
