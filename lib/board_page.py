"""The board page: one local web page of the user's open cards, curia and
recent agent reports, served by a long-lived server on 127.0.0.1.

A board read (`work-item list`) takes seconds, so it never runs per request:
a snapshot is built in a background thread and kept in memory, rebuilt when
the items directory changes or the snapshot passes MAX_AGE, and every request
gets the last snapshot at once (stale while revalidate) with its built_at.

Routes: `/` the page, `/api/board.json` the snapshot, `/api/card?id=` one
decision card in full, `/doc?path=` one markdown file from DOC_DIRS under the
state repo's state/global, HEALTH for `ensure`, `/attention` the PR attention
audit (lib/pr_attention.py). Two writes, each taken only from the page's own
origin: POST /agora/mark, the user's answer to a card (lib/agora_page.py), and
POST /attention/mark, the user's mark on a score. Requests whose Host is
not localhost or 127.0.0.1 are refused, so a page on another site cannot
reach the server through a rebound DNS name.

Card parsing keeps the semantics of lib/backlog.py so the two pages
agree; fold the two into one module once both have landed.
"""
import datetime as dt
import http.server
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import agora_page
import pr_attention

PORT = int(os.environ.get("BOARD_PAGE_PORT") or 8741)
HEALTH = "/__board_page__"
SIGNATURE = b"board page server\n"
LOG_DIR = Path(os.environ.get("BOARD_PAGE_STATE") or Path.home() / ".local/state/board-page")
MAX_AGE = 180  # seconds before a snapshot is rebuilt even with no new item files
OWNERS = {"human-ruling": "decisions", "human-click": "hands"}
DOC_DIRS = ("curia", "research", "digests", "agora/briefs")
NEVER = ("private", "security")
REPORTS = 12
BODY_MAX = 65536  # bytes of one POST

_TITLE = re.compile(r"\*\*(.+?)\*\*")
_LINK = re.compile(r"\]\((https?://[^)\s]+)\)")
_EST = re.compile(r"\best:\s*(~?[0-9.]+\s*(?:min|h|hr|hours?)\b)")
_DEFAULT = re.compile(r"(?i)\*{0,2}\bdefault\*{0,2}:\*{0,2}\s*")
_FIELD_END = re.compile(r"(?i)[\s(;,.*]+\*{0,2}(undo|until|risk|judgment|settle|repos?|kind|why you|why this|id|est"
                        r"|instead|evidence|brief)\*{0,2}:")
_MDLINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def group(repo):
    """A repo's last path segment, so `symphony` and `o/symphony` are one group."""
    return (repo or "").rsplit("/", 1)[-1] or "global"


def default_of(brief, cap=280):
    """The text after a card's `default:` up to its next field, or ""."""
    m = _DEFAULT.search(brief)
    if not m:
        return ""
    v = brief[m.end():]
    end = _FIELD_END.search(v)
    v = _MDLINK.sub(r"\1", v[:end.start()] if end else v).replace("**", "")
    v = re.sub(r"[\s;,.]+$", "", v.strip())
    return v if len(v) <= cap else v[:cap - 1].rstrip() + "…"


def parse(rows):
    """work-item list rows (split on tabs) -> the user's cards as dicts."""
    out = []
    for f in rows:
        if len(f) < 7 or f[1] not in OWNERS:
            continue
        brief = f[6]
        title = _TITLE.search(brief)
        link = _LINK.search(brief)
        est = _EST.search(brief)
        repo = f[5] if f[5] not in ("", "-") else ""
        out.append({"id": f[0], "owner": f[1], "status": f[2], "updated": f[4], "repo": repo,
                    "group": group(repo), "blocked": f[2] == "blocked",
                    "title": (title.group(1) if title else brief[:100]).rstrip(":"),
                    "link": link.group(1) if link else "", "est": est.group(1) if est else "",
                    "default": default_of(brief) if f[1] == "human-ruling" else ""})
    return out


def ordered(cards):
    """Not blocked first, newest first."""
    return sorted(sorted(cards, key=lambda c: c["updated"], reverse=True), key=lambda c: c["blocked"])


def agent_counts(rows):
    """Agent-owned items counted by status; never listed."""
    n = {}
    for f in rows:
        if len(f) > 2 and f[1] not in OWNERS:
            n[f[2]] = n.get(f[2], 0) + 1
    return dict(sorted(n.items(), key=lambda kv: -kv[1]))


def _visible(parts):
    return not any(p.startswith(".") or p in NEVER for p in parts)


def _files(d):
    for root, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if _visible([x])]
        for f in files:
            if _visible([f]):
                yield Path(root, f)


def _mtime(p):
    """A file's mtime, or 0 for one that cannot be read: a broken symlink or a
    file a pull removed mid-walk leaves the rest of the board standing."""
    try:
        return p.stat().st_mtime
    except OSError:
        return 0


def _iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def curia(root):
    """Each curia folder holding decided.md, newest first."""
    out = []
    base = Path(root, "curia")
    if not base.is_dir():
        return out
    for d in base.iterdir():
        decided = d / "decided.md"
        if not (d.is_dir() and _visible([d.name]) and decided.is_file()):
            continue
        try:
            lines = decided.read_text(encoding="utf-8", errors="replace").count("\n")
        except OSError:
            continue
        touched = max((_mtime(f) for f in _files(d)), default=0)
        out.append({"name": d.name, "touched": _iso(touched), "decided_lines": lines,
                    "decided": f"curia/{d.name}/decided.md",
                    "digest": f"curia/{d.name}/digest.md" if (d / "digest.md").is_file() else ""})
    return sorted(out, key=lambda c: c["touched"], reverse=True)


def _heading(p):
    try:
        with open(p, encoding="utf-8", errors="replace") as fh:
            for i, ln in enumerate(fh):
                if ln.startswith("#"):
                    return ln.lstrip("#").strip()
                if i > 40:
                    break
    except OSError:
        pass
    return p.stem


def reports(root, n=REPORTS):
    """The newest n markdown files across research/ and digests/."""
    found = []
    for top in ("research", "digests"):
        for f in _files(Path(root, top)):
            if f.suffix == ".md":
                found.append((_mtime(f), f))
    found.sort(key=lambda x: x[0], reverse=True)
    return [{"title": _heading(f), "date": _iso(t)[:10], "path": f.relative_to(root).as_posix()}
            for t, f in found[:n]]


def security_count(root):
    d = Path(root, "security")
    return sum(1 for f in _files(d) if f.suffix == ".md") if d.is_dir() else 0


def doc_path(root, rel):
    """The file /doc may serve for rel, or None: a .md found by walking
    DOC_DIRS (never a NEVER or dot segment) and still inside its folder once
    resolved. The request only picks from the walk; no path is built from it."""
    if not root or not rel:
        return None
    for top in DOC_DIRS:
        base = Path(root, top)
        for f in _files(base):
            if f.suffix != ".md" or f.relative_to(root).as_posix() != rel:
                continue
            try:
                real, real_top = f.resolve(), base.resolve()
            except OSError:
                return None
            if real.is_relative_to(real_top) and _visible(real.relative_to(real_top).parts) and real.is_file():
                return real
            return None
    return None


def build(state_mod=None):
    """One snapshot of everything the page shows."""
    import state  # noqa: PLC0415 -- lib/state.py, on sys.path beside this file
    state = state_mod or state
    t0 = time.time()
    root = state.state_dir_or_none()
    snap = {"built_at": _iso(t0), "built_epoch": t0, "state": bool(root), "error": None,
            "decisions": [], "hands": [], "agent": {}, "curia": [], "reports": [], "security": 0}
    rows, err = state.item_rows()
    snap["error"] = err
    cards = ordered(parse(rows))
    snap["decisions"] = [c for c in cards if c["owner"] == "human-ruling"]
    snap["hands"] = [c for c in cards if c["owner"] == "human-click"]
    snap["agent"] = agent_counts(rows)
    if root:
        snap["curia"] = curia(root)
        snap["reports"] = reports(root)
        snap["security"] = security_count(root)
    snap["build_secs"] = round(time.time() - t0, 2)
    return snap


def _items_mtime():
    try:
        import state  # noqa: PLC0415
        return os.stat(state.items_dir()).st_mtime
    except (OSError, ImportError):
        return None


class Store:
    """The last snapshot, rebuilt in the background when stale; get() never waits."""

    def __init__(self, builder=build, mtime=_items_mtime, max_age=MAX_AGE, clock=time.time):
        self._build, self._mtime, self.max_age, self._clock = builder, mtime, max_age, clock
        self._lock = threading.Lock()
        self.snap, self._seen, self.building, self._touched = None, None, False, False

    def touch(self):
        """The board just changed in a way the items directory's mtime does not
        show (a line added to a card), even while a build is running."""
        with self._lock:
            self._touched = True
        self.refresh()

    def _stale(self):
        return (self.snap is None or self._touched or self._clock() - self.snap.get("built_epoch", 0) > self.max_age
                or self._mtime() != self._seen)

    def get(self):
        with self._lock:
            snap, stale = self.snap, self._stale()
        if stale:
            self.refresh()
        return snap

    def refresh(self):
        with self._lock:
            if self.building:
                return None
            self.building, self._touched = True, False
        t = threading.Thread(target=self._run, daemon=True)
        t.start()
        return t

    def _run(self):
        seen = self._mtime()
        try:
            snap = self._build()
        except Exception as e:  # a failed read keeps the last good snapshot and says why
            snap = dict(self.snap or {"built_epoch": self._clock(), "built_at": _iso(self._clock())})
            snap["error"] = f"build failed: {e}"
        with self._lock:
            self.snap, self._seen, self.building = snap, seen, False


def host_ok(header):
    host = (header or "").rsplit(":", 1)[0] if not (header or "").startswith("[") else ""
    return host in ("localhost", "127.0.0.1")


CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
       "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'")


def make_handler(store, root_fn, marks):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # quiet: the log holds only what went wrong
            pass

        def do_GET(self):  # noqa: N802
            if not host_ok(self.headers.get("Host")):
                return self._send(403, b"localhost only\n", "text/plain")
            u = urlsplit(self.path)
            if u.path == HEALTH:
                return self._send(200, SIGNATURE, "text/plain")
            if u.path == "/":
                return self._send(200, PAGE.encode(), "text/html; charset=utf-8")
            if u.path == "/api/board.json":
                snap = store.get()
                body = dict(snap) if snap else {"building": True}
                body["building"] = store.building or not snap
                body["unsaved"] = marks.unsaved
                marks.retry()
                return self._send(200, json.dumps(body).encode(), "application/json")
            if u.path == "/api/card":
                try:
                    card = marks.card(parse_qs(u.query).get("id", [""])[0])
                except agora_page.Refused as e:
                    return self._send(404, f"{e}\n".encode(), "text/plain; charset=utf-8")
                return self._send(200, json.dumps(card).encode(), "application/json")
            if u.path == "/attention":
                return self._send(200, pr_attention.page().encode(), "text/html; charset=utf-8")
            if u.path == "/doc":
                p = doc_path(root_fn(), parse_qs(u.query).get("path", [""])[0])
                if p is None:
                    return self._send(404, b"not a document this page shows\n", "text/plain")
                return self._send(200, p.read_bytes(), "text/plain; charset=utf-8")
            return self._send(404, b"not found\n", "text/plain")

        def do_POST(self):  # noqa: N802
            """The owner's marks. Only this page may send one: JSON from another
            site needs a preflight nothing answers."""
            host = self.headers.get("Host")
            if not host_ok(host) or self.headers.get("Origin") != f"http://{host}" \
                    or self.headers.get("Content-Type") != "application/json":
                return self._send(403, b"only this page may write\n", "text/plain")
            write = {"/attention/mark": self._attention, "/agora/mark": self._agora}.get(urlsplit(self.path).path)
            if not write:
                return self._send(404, b"not found\n", "text/plain")
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 <= size <= BODY_MAX:
                    raise ValueError("too long; nothing was saved")
                said, kind = write(json.loads(self.rfile.read(size)))
            except (ValueError, KeyError, TypeError, OSError) as e:
                return self._send(409, f"{e}\n".encode(), "text/plain; charset=utf-8")
            return self._send(200, said.encode(), kind)

        def _attention(self, got):
            row = pr_attention.mark(str(got["ref"]), str(got["mark"]), str(got["scored_at"]))
            return (pr_attention.note(row, pr_attention.marks(pr_attention.rows_of()), pr_attention.limits()),
                    "text/plain; charset=utf-8")

        def _agora(self, got):
            try:
                done = marks.mark(str(got["id"]), str(got["outcome"]), str(got.get("words") or ""), str(got["seen"]))
            finally:  # a refused mark may have written part of itself
                store.touch()
                threading.Thread(target=marks.push, daemon=True).start()
            return json.dumps(done), "application/json"

        def _send(self, code, body, kind):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", CSP)
            self.end_headers()
            self.wfile.write(body)
    return Handler


def _state_root():
    import state  # noqa: PLC0415
    return state.state_dir_or_none()


def make_server(port=PORT, store=None, root_fn=_state_root, marks=None):
    store = store or Store()
    marks = marks or agora_page.Marks(default_of, group)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), make_handler(store, root_fn, marks))
    srv.daemon_threads = True
    srv.store = store
    return srv


def url(port=PORT):
    return f"http://localhost:{port}/"


def serve(port=PORT):
    with make_server(port) as srv:
        srv.store.refresh()
        srv.serve_forever()


def running(port=PORT):
    """True: ours is answering. False: nothing listens. None: something else holds the port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{HEALTH}", timeout=2) as r:
            return r.read() == SIGNATURE or None
    except urllib.error.HTTPError:
        return None
    except OSError:
        with socket.socket() as s:
            s.settimeout(1)
            return None if s.connect_ex(("127.0.0.1", port)) == 0 else False


def ensure(port=PORT, tool=None):
    """Make sure our server answers on port, starting it detached if not. Raises RuntimeError."""
    state = running(port)
    if state:
        return
    if state is None:
        raise RuntimeError(f"port {port} is held by something other than the board page (set BOARD_PAGE_PORT)")
    tool = tool or str(Path(__file__).resolve().parent.parent / "bin" / "board-page")
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOG_DIR / "server.log", "ab") as log:
        p = subprocess.Popen([sys.executable, tool, "serve", str(port)], cwd="/", stdin=subprocess.DEVNULL,
                             stdout=log, stderr=log, start_new_session=True)
    (LOG_DIR / "server.pid").write_text(f"{p.pid}\n")
    for _ in range(50):  # up to 5 s
        if running(port):
            return
        if p.poll() is not None:
            break
        time.sleep(0.1)
    if not running(port):  # a racing session may have won the port with its own copy; that is ours too
        raise RuntimeError(f"the board page did not start on port {port}; see {LOG_DIR / 'server.log'}")


def stop(port=PORT):
    """Stop the server `ensure` started, by its pid file, so the next `ensure`
    serves the code now on disk. Nothing recorded or nothing running: no-op.
    Returns True when a server was stopped. Raises RuntimeError if it will not go."""
    pid_file = LOG_DIR / "server.pid"
    try:
        pid = int(pid_file.read_text().strip())
    except (OSError, ValueError):
        return False
    if not running(port):  # nothing of ours answers, so the pid may be someone else's by now
        pid_file.unlink(missing_ok=True)
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pid_file.unlink(missing_ok=True)
        return False
    for _ in range(50):  # up to 5 s
        if not running(port):
            break
        time.sleep(0.1)
    else:
        raise RuntimeError(f"pid {pid} got SIGTERM and port {port} still answers")
    pid_file.unlink(missing_ok=True)
    return True


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Board</title>
<style>
:root{--bg:#fbfbfa;--fg:#1d1f22;--mute:#6b7078;--line:#e4e4e0;--card:#fff;--tint:#eef4ec;--tintfg:#2f5a33;
 --acc:#2f6fc0;--warn:#b26a00;--seg1:#2f6fc0;--seg2:#3d9a5b;--seg3:#c08a2f;--seg4:#9b59b6;--seg5:#888}
@media (prefers-color-scheme:dark){:root{--bg:#15171a;--fg:#e2e4e8;--mute:#8b9099;--line:#2a2e34;--card:#1c1f23;
 --tint:#1f2e22;--tintfg:#9fd3a7;--acc:#7cb7ff;--warn:#e0a050;--seg1:#7cb7ff;--seg2:#6cc48a;--seg3:#e0b060;--seg4:#c18de0}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif}
header{display:flex;flex-wrap:wrap;gap:1rem 1.5rem;align-items:baseline;padding:1.6rem 2rem 0.6rem}
h1{font-size:22px;font-weight:600;margin:0}
.age{color:var(--mute);font-size:13px}
#q{margin-left:auto;padding:.35rem .7rem;border:1px solid var(--line);border-radius:6px;background:var(--card);
 color:var(--fg);font:inherit;min-width:14rem}
nav{display:flex;gap:.2rem;padding:0 2rem;border-bottom:1px solid var(--line);flex-wrap:wrap}
nav a{padding:.5rem .9rem;color:var(--mute);text-decoration:none;border-bottom:2px solid transparent}
nav a.on{color:var(--fg);border-color:var(--acc)}
nav a.ext{margin-left:auto}
main{padding:1.5rem 2rem 4rem;max-width:90rem}
.cols{display:grid;grid-template-columns:3fr 2fr;gap:2.5rem}
@media (max-width:900px){.cols{grid-template-columns:1fr}}
h2{font-size:17px;font-weight:600;margin:0 0 .8rem}
.n{color:var(--mute);font-weight:400}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:.8rem 1rem;margin:0 0 .7rem}
.card.blk{opacity:.55}
.card b{display:block;font-weight:600}
.def{background:var(--tint);color:var(--tintfg);border-radius:5px;padding:.35rem .6rem;margin:.45rem 0;font-size:14px}
.meta{display:flex;flex-wrap:wrap;gap:.3rem 1rem;color:var(--mute);font-size:13px;align-items:center;margin-top:.3rem}
.meta a{color:var(--acc);text-decoration:none}
button{font:inherit;font-size:12px;border:1px solid var(--line);background:transparent;color:var(--fg);
 border-radius:5px;padding:.1rem .55rem;cursor:pointer}
button:hover{border-color:var(--acc)}
.chips{display:flex;flex-wrap:wrap;gap:.35rem;margin:.6rem 0 1rem}
.chips button.on{background:var(--acc);border-color:var(--acc);color:var(--bg)}
.months{display:flex;align-items:flex-end;gap:3px;height:44px;margin:.2rem 0 .1rem}
.months div{background:var(--seg1);opacity:.7;width:22px;border-radius:2px 2px 0 0;min-height:2px}
.mlab{display:flex;gap:3px;font-size:10px;color:var(--mute)}.mlab span{width:22px;text-align:center}
details{margin:0 0 .6rem}summary{cursor:pointer;font-weight:600}
ul{margin:.3rem 0 .6rem;padding-left:1.2rem}li{margin:.2rem 0}
.est{color:var(--mute);font-size:13px;margin-left:.4rem;white-space:nowrap}
table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:.45rem 1.2rem .45rem 0;border-bottom:1px solid var(--line)}
th{font-weight:500;color:var(--mute);font-size:13px}
td a,.rep a{color:var(--acc);text-decoration:none;margin-right:.8rem;cursor:pointer}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:.5rem}
.d0{background:var(--seg2)}.d1{background:var(--seg3)}.d2{background:var(--seg5)}
.bar{display:flex;height:22px;border-radius:5px;overflow:hidden;margin:1rem 0;max-width:50rem}
.legend span{margin-right:1.4rem;font-size:14px}.sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:.4rem}
.rep{margin:0 0 .7rem}.rep .d{color:var(--mute);font-size:13px;margin-right:.8rem}
.note{color:var(--warn)}
.muted{color:var(--mute)}
#doc{max-width:52rem}#doc pre{background:var(--card);border:1px solid var(--line);padding:.7rem;overflow:auto;border-radius:6px}
#doc code{font-size:13px}#doc a{color:var(--acc)}
#doc h1,#doc h2,#doc h3{margin:1.4rem 0 .5rem}
.hide{display:none}
.card b.t{cursor:pointer}.card b.t:hover{color:var(--acc)}
.story{border-top:1px solid var(--line);margin-top:.7rem;padding-top:.3rem;max-width:46rem}
.story h1,.story h2,.story h3,.story h4{font-size:15px;margin:1rem 0 .3rem}.story p{margin:.5rem 0}
.story table{margin:.6rem 0}.story tr:first-child td{color:var(--mute);font-size:13px}.story a{color:var(--acc)}.story pre{overflow:auto;font-size:13px}
.story textarea{display:block;width:100%;min-height:4.5rem;margin:.9rem 0 .6rem;padding:.5rem .7rem;font:inherit;
 color:var(--fg);background:var(--bg);border:1px solid var(--line);border-radius:6px;resize:vertical}
.acts{display:flex;flex-wrap:wrap;gap:.5rem;align-items:center}.acts button{font-size:14px;padding:.3rem .9rem}
.acts button.go{background:var(--acc);border-color:var(--acc);color:var(--bg)}
button:disabled{opacity:.5;cursor:default}
.done{border-left:3px solid var(--seg2)}
</style></head><body>
<header><h1>Board</h1><span class="age" id="age">loading…</span><input id="q" type="search" placeholder="Filter" aria-label="Filter"></header>
<nav id="tabs"><a href="#you" data-t="you">For you</a><a href="#curia" data-t="curia">Curia</a>
<a href="#reports" data-t="reports">Reports</a><a href="#queue" data-t="queue">Claude's queue</a>
<a class="ext" href="/attention">PR attention</a><a href="http://localhost:8740/" target="_blank" rel="noopener">Workshop ↗</a></nav>
<main>
<div id="note"></div>
<section id="t-you" class="cols"><div><h2>Decide <span class="n" id="dn"></span></h2>
<div id="answered"></div><div id="months"></div><div class="chips" id="chips"></div><div id="dlist"></div></div>
<div><h2>Your hands <span class="n" id="hn"></span></h2><div id="hlist"></div></div></section>
<section id="t-curia" class="hide"><table><thead><tr><th>Curia</th><th>Last touched</th><th>Decided lines</th><th></th></tr></thead>
<tbody id="clist"></tbody></table></section>
<section id="t-reports" class="hide"><div id="rlist"></div><p class="muted" id="sec"></p></section>
<section id="t-queue" class="hide"><h2>Claude's queue <span class="n" id="qn"></span></h2><div class="bar" id="qbar"></div><div class="legend" id="qleg"></div></section>
<section id="docpane" class="hide"><p><button id="back">← Back</button> <span class="muted" id="docpath"></span></p><article id="doc"></article></section>
</main>
<script>
"use strict";
let S=null, repo="", showAll=false, tab="you";
const OPEN=new Map(), DONE=new Map();
const $=id=>document.getElementById(id);
function el(tag,attrs,...kids){const e=document.createElement(tag);
 for(const[k,v]of Object.entries(attrs||{})){if(k==="cls")e.className=v;else if(k==="text")e.textContent=v;else e.setAttribute(k,v)}
 for(const k of kids){if(k!=null)e.append(k)}return e}
function days(iso){const t=Date.parse(iso);return isNaN(t)?null:Math.floor((Date.now()-t)/864e5)}
function ago(iso){const d=days(iso);if(d==null)return"";return d<1?"today":d<14?d+" d":d<60?Math.floor(d/7)+" w":Math.floor(d/30)+" mo"}
function q(){return $("q").value.trim().toLowerCase()}
function hit(c){const s=q();return !s||[c.title,c.default,c.repo,c.id].join(" ").toLowerCase().includes(s)}
function safeUrl(u){return /^https?:\/\//i.test(u)?u:""}
function copy(text,btn){const done=()=>{btn.textContent="copied";setTimeout(()=>btn.textContent="copy answer",1200)};
 if(navigator.clipboard)navigator.clipboard.writeText(text).then(done,()=>fallback(text,done));else fallback(text,done)}
function fallback(text,done){const t=el("textarea");t.value=text;document.body.append(t);t.select();
 try{document.execCommand("copy");done()}finally{t.remove()}}
async function post(body){const r=await fetch("/agora/mark",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})
  .catch(()=>null);
 if(!r)throw new Error("the board page server is not answering");
 if(!r.ok)throw new Error((await r.text()).trim());return r.json()}
async function toggle(c){if(OPEN.has(c.id)){OPEN.delete(c.id);return renderYou()}
 const box=el("div",{cls:"story"},el("p",{cls:"muted",text:"reading the card…"}));OPEN.set(c.id,box);renderYou();
 try{const r=await fetch("/api/card?id="+encodeURIComponent(c.id));if(!r.ok)throw new Error((await r.text()).trim());
  const d=await r.json();let story="";
  if(d.story){const s=await fetch("/doc?path="+encodeURIComponent(d.story));if(s.ok)story=await s.text()}
  fill(box,c,d,story)}catch(e){box.replaceChildren(el("p",{cls:"note",text:"Not read: "+e.message}))}}
function fill(box,c,d,story){
 const html=t=>{const e=el("div");e.innerHTML=md(t);return e};
 const kids=[],read=(story.match(/read_at:\s*(\S+)/)||[])[1];
 if(story){story=story.replace(/^\s*#[^\n]*\n/,"").replace(/^\W*read_at:.*$/m,"");
  kids.push(html(story),el("details",{},el("summary",{text:"The card itself"}),html(d.brief)));
  if(read&&ago(read))kids.splice(1,0,el("p",{cls:"muted",text:"Its links were last read: "+ago(read)+(days(read)<1?"":" ago")}))}
 else kids.push(html(d.brief));
 for(const p of d.pencil)kids.push(el("div",{cls:"def",text:(p.kind==="built"?"Built on it: ":"Answered in pencil: ")+p.text}));
 if(d.default&&!d.pencil.length)kids.push(el("div",{cls:"def",text:"Default: "+d.default}));
 const words=el("textarea",{"aria-label":"Your words",placeholder:"Your words: an answer, why it can wait, or what opens a confer"});
 const err=el("p",{cls:"note"}),acts=el("div",{cls:"acts"});
 const act=(outcome,label,tip,go)=>{const b=el("button",{type:"button",cls:go?"go":"",text:label,title:tip});
  b.onclick=async()=>{for(const x of acts.children)x.disabled=true;err.textContent=outcome==="confer"?"Starting a session…":"";
   try{const got=await post({id:c.id,outcome,words:words.value,seen:d.seen});OPEN.delete(c.id);DONE.set(c.id,{title:c.title,...got});renderYou()}
   catch(e){err.textContent="Not done: "+e.message;for(const x of acts.children)x.disabled=false;sync()}};acts.append(b);return b};
 let take=null;
 if(d.pencil.length)act("confirm","Confirm","The pencil answer stands",true);
 else if(d.default)take=act("default","Take the default","The default above is your answer",true);
 const mine=act("words","Answer in my words","Recorded word for word; an agent then acts on it",!d.default&&!d.pencil.length);
 act("defer","Defer","An agent looks at the question again; your words say why");
 act("confer","Confer","Starts a Claude session on this card now; your words open it");
 const sync=()=>{const t=!!words.value.trim();mine.disabled=!t;if(take){take.disabled=t;take.classList.toggle("go",!t);mine.classList.toggle("go",t)}};words.oninput=sync;sync();
 if(d.open)kids.push(words,acts,err);else kids.push(el("p",{cls:"note",text:"Not waiting on you: "+d.why_not}));
 box.replaceChildren(...kids)}
function renderAnswered(){const a=$("answered");a.replaceChildren();
 for(const[id,x]of[...DONE].reverse()){const err=el("span",{cls:"note"}),row=el("div",{cls:"meta"},el("span",{text:x.said}));
  const u=safeUrl(x.link);if(u)row.append(el("a",{href:u,target:"_blank",rel:"noopener noreferrer",text:"open ↗"}));
  if(x.undo){const b=el("button",{type:"button",text:"undo"});b.onclick=async()=>{b.disabled=true;
   try{await post({id,outcome:"undo",seen:x.undo});DONE.delete(id);load(true)}catch(e){b.disabled=false;err.textContent="Not undone: "+e.message}};row.append(b)}
  row.append(err);a.append(el("div",{cls:"card done"},el("b",{text:x.title}),row))}}
function card(c){
 const meta=el("div",{cls:"meta"},el("span",{text:c.group}));
 const u=safeUrl(c.link);if(u)meta.append(el("a",{href:u,target:"_blank",rel:"noopener noreferrer",text:"link ↗"}));
 meta.append(el("span",{text:ago(c.updated)}));
 if(c.blocked)meta.append(el("span",{text:"blocked"}));
 const b=el("button",{type:"button",text:"copy answer",title:c.id});
 b.onclick=()=>copy(c.default?c.id+": take the default":c.id+": ",b);meta.append(b);
 const open=OPEN.get(c.id),t=el("b",{cls:"t",role:"button",tabindex:"0","aria-expanded":String(!!open),text:c.title});
 t.onclick=()=>toggle(c);t.onkeydown=e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();toggle(c)}};
 return el("div",{cls:"card"+(c.blocked?" blk":"")},t,c.default&&!open?el("div",{cls:"def",text:c.default}):null,meta,open)}
function months(cs){const m={};for(const c of cs){const k=(c.updated||"").slice(0,7);if(k)m[k]=(m[k]||0)+1}
 const ks=Object.keys(m).sort(),max=Math.max(1,...Object.values(m)),bars=el("div",{cls:"months"}),lab=el("div",{cls:"mlab"});
 for(const k of ks){bars.append(el("div",{style:"height:"+Math.round(44*m[k]/max)+"px",title:k+": "+m[k]}));lab.append(el("span",{text:k.slice(5)}))}
 return el("div",{},bars,lab)}
function renderYou(){
 renderAnswered();const all=(S.decisions||[]).filter(c=>!DONE.has(c.id)||c.updated>DONE.get(c.id).at), dec=all.filter(hit);
 $("dn").textContent="· "+all.length;$("months").replaceChildren(months(all));
 const counts={};for(const c of dec)counts[c.group]=(counts[c.group]||0)+1;
 const chips=$("chips");chips.replaceChildren();
 const chip=(g,label)=>{const b=el("button",{type:"button",cls:repo===g?"on":"",text:label});b.onclick=()=>{repo=g;renderYou()};chips.append(b)};
 chip("","all "+dec.length);
 for(const[g,n]of Object.entries(counts).sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0])))chip(g,g+" "+n);
 const shown=dec.filter(c=>!repo||c.group===repo),list=$("dlist");list.replaceChildren();
 for(const c of(showAll?shown:shown.slice(0,15)))list.append(card(c));
 if(shown.length>15){const b=el("button",{type:"button",text:showAll?"show fewer":"show all "+shown.length});b.onclick=()=>{showAll=!showAll;renderYou()};list.append(b)}
 if(!shown.length)list.append(el("p",{cls:"muted",text:"Nothing to decide."}));
 const hands=(S.hands||[]).filter(hit),groups={};$("hn").textContent="· "+(S.hands||[]).length;
 for(const c of hands)(groups[c.group]=groups[c.group]||[]).push(c);
 const hl=$("hlist");hl.replaceChildren();
 Object.entries(groups).sort((a,b)=>b[1].length-a[1].length||a[0].localeCompare(b[0])).forEach(([g,cs],i)=>{
  const ul=el("ul");for(const c of cs){const u=safeUrl(c.link);
   const t=u?el("a",{href:u,target:"_blank",rel:"noopener noreferrer",text:c.title}):el("span",{text:c.title});
   ul.append(el("li",{cls:c.blocked?"muted":""},t,el("span",{cls:"est",text:c.est||ago(c.updated)})))}
  const d=el("details",{},el("summary",{},g+" ",el("span",{cls:"n",text:String(cs.length)})),ul);if(i<3)d.open=true;hl.append(d)});
 if(!hands.length)hl.append(el("p",{cls:"muted",text:"Nothing in your hands."}))}
function docLink(path,label){const a=el("a",{href:"#",text:label});a.onclick=e=>{e.preventDefault();openDoc(path)};return a}
function renderCuria(){const tb=$("clist");tb.replaceChildren();const s=q();
 for(const c of(S.curia||[]).filter(c=>!s||c.name.toLowerCase().includes(s))){const d=days(c.touched);
  const links=el("td",{},docLink(c.decided,"decided"));if(c.digest)links.append(docLink(c.digest,"digest"));
  tb.append(el("tr",{},el("td",{},el("span",{cls:"dot "+(d<7?"d0":d<30?"d1":"d2")}),c.name),el("td",{text:ago(c.touched)}),el("td",{text:String(c.decided_lines)}),links))}}
function renderReports(){const r=$("rlist");r.replaceChildren();const s=q();
 for(const x of(S.reports||[]).filter(x=>!s||x.title.toLowerCase().includes(s)))r.append(el("div",{cls:"rep"},el("span",{cls:"d",text:x.date}),docLink(x.path,x.title)));
 if(!(S.reports||[]).length)r.append(el("p",{cls:"muted",text:"No reports."}));
 $("sec").textContent=S.security?S.security+" security notes, not listed here.":""}
function renderQueue(){const a=S.agent||{},tot=Object.values(a).reduce((x,y)=>x+y,0),bar=$("qbar"),leg=$("qleg");
 $("qn").textContent="· "+tot;bar.replaceChildren();leg.replaceChildren();
 Object.entries(a).forEach(([k,n],i)=>{const col="var(--seg"+(i%5+1)+")";
  bar.append(el("div",{style:"flex:"+n+";background:"+col,title:k+": "+n}));
  leg.append(el("span",{},el("i",{cls:"sw",style:"background:"+col}),k+" "+n))})}
function md(src){const esc=s=>s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;");
 const inline=s=>esc(s).replace(/`([^`]+)`/g,"<code>$1</code>").replace(/\*\*([^*]+)\*\*/g,"<strong>$1</strong>")
  .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,(m,t,u)=>'<a href="'+u+'" target="_blank" rel="noopener noreferrer">'+t+"</a>");
 const out=[];let code=false,list=false;
 for(const ln of src.split("\n")){
  if(ln.startsWith("```")){if(list){out.push("</ul>");list=false}out.push(code?"</code></pre>":"<pre><code>");code=!code;continue}
  if(code){out.push(esc(ln)+"\n");continue}
  if(/^\s*\|.*\|\s*$/.test(ln)){if(list){out.push("</ul>");list=false}
   if(/^[\s|:-]+$/.test(ln))continue;
   const cells="<tr>"+ln.trim().slice(1,-1).split(/(?<!\\)\|/).map(x=>"<td>"+inline(x.trim())+"</td>").join("")+"</tr>";
   if(out[out.length-1]==="</table>"){out.pop();out.push(cells,"</table>")}else out.push("<table>",cells,"</table>");continue}
  const h=ln.match(/^(#{1,6})\s+(.*)/),li=ln.match(/^\s*(?:[-*]|\d+\.)\s+(.*)/);
  if(li){if(!list){out.push("<ul>");list=true}out.push("<li>"+inline(li[1])+"</li>");continue}
  if(list){out.push("</ul>");list=false}
  if(h)out.push("<h"+Math.min(h[1].length+1,6)+">"+inline(h[2])+"</h"+Math.min(h[1].length+1,6)+">");
  else if(ln.trim())out.push("<p>"+inline(ln)+"</p>")}
 if(code)out.push("</code></pre>");if(list)out.push("</ul>");return out.join("")}
async function openDoc(path){
 const r=await fetch("/doc?path="+encodeURIComponent(path));const text=await r.text();
 $("docpath").textContent=path;$("doc").innerHTML=r.ok?md(text):"";if(!r.ok)$("doc").textContent=text;
 for(const s of document.querySelectorAll("main>section"))s.classList.add("hide");$("docpane").classList.remove("hide");window.scrollTo(0,0)}
$("back").onclick=()=>show(tab);
function show(t){tab=["you","curia","reports","queue"].includes(t)?t:"you";
 for(const s of document.querySelectorAll("main>section"))s.classList.toggle("hide",s.id!=="t-"+tab);
 for(const a of document.querySelectorAll("#tabs a[data-t]"))a.classList.toggle("on",a.dataset.t===tab)}
function renderNote(){const note=$("note");note.replaceChildren();
 if(!S.state&&!S.building)note.append(el("p",{cls:"note",text:"No state repo on this machine, so there are no curia or reports to show."}));
 if(S.error)note.append(el("p",{cls:"note",text:"Board not fully read: "+S.error}));
 if(S.unsaved)note.append(el("p",{cls:"note",text:"Your answers are written on this machine and not pushed yet; the page keeps trying: "+S.unsaved}))}
function render(){if(!S)return;renderNote();renderYou();renderCuria();renderReports();renderQueue()}
function tickAge(){if(!S||!S.built_at){$("age").textContent="reading the board…";return}
 const s=Math.max(0,Math.round((Date.now()-Date.parse(S.built_at))/1000));
 $("age").textContent="as of "+(s<60?s+" s":Math.round(s/60)+" min")+" ago"+(S.building?" · refreshing":"")}
let timer=0;
async function load(force){clearTimeout(timer);
 // An open card holds words being typed: the list waits until it is closed.
 try{const r=await fetch("/api/board.json");S=await r.json();if(force===true||!OPEN.size)render();else renderNote();tickAge()}catch(e){$("age").textContent="server not answering"}
 timer=setTimeout(load,S&&S.built_at&&!S.building?60000:3000)}
$("q").oninput=()=>{showAll=false;render()};
window.onhashchange=()=>show(location.hash.slice(1));
show(location.hash.slice(1));setInterval(tickAge,10000);load();
</script></body></html>
"""
