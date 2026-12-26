"""One local web server per box that turns files a repo builds into links the user can click.

The desktop app's chat makes ``http://`` links clickable but not ``file://`` ones, and WSL2 hands
``localhost`` through to the Windows browser. So a repo's outputs are served at
``http://localhost:<port>/<absolute path>`` by one long-lived server, kept up by the box's process
supervisor (a systemd user unit, a launchd agent; ``install``) or, on a box with neither, started
detached on first need (``ensure``).

The server knows no repo. A repo plugs in by registering a Python file (``register``), which the server
loads, and reloads when it changes, on each request. A plugin defines:

    allows(path: Path) -> bool          may the server send this file or folder (links already followed)
    page(path: Path) -> bytes | None    an HTML page for a folder request, or None for the plain listing
    home() -> Path                      optional: the folder ``/`` opens on

Built in: the health path (``HEALTH``, answering ``SIGNATURE``) and ``/backlog``, the board live
from ``backlog page`` (``/cards``, its old address, redirects there). Every request not addressed to ``localhost`` or ``127.0.0.1`` is refused, so a
page on another site cannot reach the server through a rebound DNS name. Which files are sent, dot files
included, is the plugin's rule, except that a credential-shaped name (``secret_names``) is never sent,
whatever a plugin allows.

Standard library only, so hooks can load it without a venv.
"""

from __future__ import annotations

import html
import http.server
import importlib.util
import io
import os
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

sys.path.append(str(Path(__file__).resolve().parent))  # a repo's plugin loads this file by its path
from secret_names import secret_shaped  # noqa: E402

PORT = int(os.environ.get("VIEW_SERVER_PORT") or os.environ.get("SHOP_VIEW_PORT") or "8740")
HEALTH = "/__shop_view__"          # the path and signature the first server (workshop's shop view) answered;
SIGNATURE = b"shop view server\n"  # kept so a running server and the hooks that check it agree through a switch
NAME = "view-server"
LABEL = "com.claude.view-server"   # launchd
HOME = Path.home()
STATE = Path(os.environ.get("VIEW_SERVER_STATE") or HOME / ".local/state/view-server")
PLUGINS = Path(os.environ.get("VIEW_SERVER_PLUGINS") or HOME / ".config/view-server/plugins")
BUILTIN = Path(__file__).resolve().parent / "view_plugins"
UNIT = HOME / ".config/systemd/user" / f"{NAME}.service"
AGENT = HOME / "Library/LaunchAgents" / f"{LABEL}.plist"
CLI = Path(__file__).resolve().parent.parent / "bin" / NAME
BACKLOG = "/backlog"
OLD_BACKLOG = "/cards"
BACKLOG_TTL = 60  # seconds a board read is reused; one read costs about 6 s
_backlog_cache: dict[tuple, tuple[float, bytes]] = {}
_loaded: dict[str, tuple[float, object]] = {}

STYLE = ("body{background:#14161a;color:#ddd;font:15px/1.7 system-ui;margin:2rem;max-width:72rem}"
         "a{color:#7cb7ff;text-decoration:none;margin-right:.8rem}.dim{color:#888}.small{font-size:13px}")


def url(path: Path, port: int = PORT) -> str:
    return f"http://localhost:{port}{quote(Path(path).resolve().as_posix())}"


# --- plugins ---------------------------------------------------------------------------------------

def register(name: str, file: Path, plugins: Path | None = None) -> Path:
    """Point plugin ``name`` at ``file`` (a symlink in the plugins folder). Idempotent; returns the link."""
    if not re.fullmatch(r"[\w.-]+", name):
        raise ValueError(f"plugin name {name!r}: letters, digits, dot, dash, underscore")
    file = Path(file).resolve()
    if not file.is_file():
        raise FileNotFoundError(file)
    folder = Path(plugins or PLUGINS)
    link = folder / f"{name}.py"
    if link.is_symlink() and Path(os.readlink(link)) == file:
        return link
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".{name}.tmp"
    tmp.unlink(missing_ok=True)
    tmp.symlink_to(file)
    tmp.replace(link)
    return link


def plugins(folder: Path | None = None) -> list[object]:
    """Each registered plugin's module, loaded from its file's real path; reloaded when that file changes.

    One that will not load, or lacks ``allows``, is left out; the log says why.
    """
    found = []
    links = sorted(Path(folder or PLUGINS).glob("*.py"))
    if folder is None:  # the layer's own plugins ship beside the server, so no box has to register them
        links += sorted(BUILTIN.glob("*.py"))
    for link in links:
        real = link.resolve()
        try:
            mtime = real.stat().st_mtime
        except OSError:
            continue
        hit = _loaded.get(str(real))
        if not hit or hit[0] != mtime:
            try:
                spec = importlib.util.spec_from_file_location(f"view_plugin_{link.stem}", real)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
            except Exception as e:  # a broken plugin must not take the server down
                print(f"{NAME}: plugin {link.name} did not load: {e!r}", file=sys.stderr)
                _loaded.pop(str(real), None)
                continue
            hit = _loaded[str(real)] = (mtime, mod)
        if callable(getattr(hit[1], "allows", None)):
            found.append(hit[1])
    return found


def _ask(mod, fn: str, *args):
    try:
        f = getattr(mod, fn, None)
        return f(*args) if callable(f) else None
    except Exception as e:
        print(f"{NAME}: {getattr(mod, '__name__', mod)}.{fn} failed: {e!r}", file=sys.stderr)
        return None


def owner(mods: list[object], target: Path):
    """The plugin that lets ``target`` (links already followed) be sent; None for a refusal."""
    if secret_shaped(target.as_posix() + ("/" if target.is_dir() else "")):  # the slash: a secrets folder too
        return None
    return next((m for m in mods if _ask(m, "allows", target)), None)


# --- built-in pages ----------------------------------------------------------------------------------

def backlog_page(repo: str = "", embed: bool = False) -> bytes:
    """The board, live from ``backlog page`` (it reads ``work-item list``).

    ``repo`` keeps one repo's cards; ``embed`` gives the bare block for another page's frame. A box
    without ``backlog`` gets a line saying so, never an error page.
    """
    key = (repo, embed)
    hit = _backlog_cache.get(key)
    if hit and time.time() - hit[0] < BACKLOG_TTL:
        return hit[1]
    tool = os.environ.get("VIEW_SERVER_BACKLOG") or str(HOME / ".claude/bin/backlog")
    args = [sys.executable, tool, "page"] + (["--repo", repo] if repo else []) + (["--fragment"] if embed else ["--refresh", "300"])
    try:
        out = subprocess.run(args, capture_output=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        out = b""
    if not out:
        out = f'<p class="dim small">No backlog: {html.escape(tool)} did not answer on this box.</p>'.encode()
    if embed:
        out = (f'<!doctype html><meta charset=utf-8><base target="_top"><meta http-equiv="refresh" content="300">'
               f'<style>{STYLE}body{{margin:0}}</style>').encode() + out
    _backlog_cache[key] = (time.time(), out)
    return out


def front(mods: list[object]) -> bytes | None:
    """``/``: the one plugin's home page; with several, a link to each home; with none, a line."""
    homes = [(m, h) for m in mods if (h := _ask(m, "home"))]
    if len(homes) == 1:
        mod, home = homes[0]
        body = _ask(mod, "page", Path(home).resolve())
        if body is not None:
            return body
    links = "".join(f'<li><a href="{quote(Path(h).resolve().as_posix())}/">{html.escape(Path(h).name)}</a>'
                    for _, h in homes) or '<li class="dim">no repo has registered a plugin</li>'
    return (f"<!doctype html><meta charset=utf-8><title>{NAME}</title><style>{STYLE}</style>"
            f'<h1>{NAME}</h1><ul>{links}</ul><p><a href="{BACKLOG}">the backlog</a></p>').encode()


# --- the server ------------------------------------------------------------------------------------

class Handler(http.server.SimpleHTTPRequestHandler):
    plugin_dir: Path | None = None  # tests point a server at their own plugins

    def __init__(self, *a, **kw):
        super().__init__(*a, directory="/", **kw)

    def log_message(self, fmt, *args):  # a quiet server: the log holds only what went wrong
        pass

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in ("localhost", "127.0.0.1")

    def send_head(self):
        if not self._host_ok():
            self.send_error(403, "localhost only")
            return None
        path = urlsplit(self.path).path
        if path == HEALTH:
            return self._page(SIGNATURE, "text/plain")
        if path == OLD_BACKLOG:
            query = urlsplit(self.path).query
            self.send_response(301)
            self.send_header("Location", BACKLOG + (f"?{query}" if query else ""))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        if path == BACKLOG:
            q = parse_qs(urlsplit(self.path).query)
            repo = q.get("repo", [""])[0]
            parts = repo.split("/")  # not one pattern across the slash: CodeQL reads that as backtracking
            if repo and not (len(parts) == 2 and all(re.fullmatch(r"[\w.-]+", s) and s[0] != "." for s in parts)):
                self.send_error(400, "repo is owner/name")
                return None
            return self._page(backlog_page(repo, "embed" in q))
        mods = plugins(self.plugin_dir)
        if path == "/":
            body = front(mods)
            if body is not None:
                return self._page(body)
        target = Path(self.translate_path(self.path)).resolve()  # the file that would be sent, links followed
        plugin = owner(mods, target)
        if plugin is None:
            self.send_error(404, "not served; the index is at /")
            return None
        if path.endswith("/") and target.is_dir():
            body = _ask(plugin, "page", target)
            if body is not None:
                return self._page(body)
        if target.is_dir() and any((target / n).is_file() and owner(mods, (target / n).resolve()) is None
                                   for n in ("index.html", "index.htm")):  # what a folder request sends
            self.send_error(404, "not served; the index is at /")
            return None
        return super().send_head()

    def end_headers(self):
        # A rebuilt file keeps its URL; without this a clicked link can show the browser's cached old copy.
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def _page(self, body: bytes, kind: str = "text/html; charset=utf-8"):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        return io.BytesIO(body)


def make_server(port: int = PORT, plugin_dir: Path | None = None) -> http.server.ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"plugin_dir": plugin_dir})
    return http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)


def serve(port: int = PORT) -> None:
    with make_server(port) as srv:
        srv.serve_forever()


# --- keeping it up -----------------------------------------------------------------------------------

def running(port: int = PORT) -> bool | None:
    """True: ours is answering. False: nothing is listening. None: something else holds the port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{HEALTH}", timeout=2) as r:
            return r.read() == SIGNATURE or None
    except urllib.error.HTTPError:
        return None
    except OSError:
        with socket.socket() as s:
            s.settimeout(1)
            return None if s.connect_ex(("127.0.0.1", port)) == 0 else False


def supervisor() -> str | None:
    """``systemd`` or ``launchd`` when this box's supervisor has our unit installed; else None."""
    if UNIT.is_file() and shutil.which("systemctl"):
        return "systemd"
    if AGENT.is_file() and shutil.which("launchctl"):
        return "launchd"
    return None


def _wait(port: int, proc: subprocess.Popen | None = None, seconds: float = 5) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if running(port):
            return True
        if proc is not None and proc.poll() is not None:
            break
        time.sleep(0.1)
    return bool(running(port))


def ensure(port: int = PORT) -> None:
    """Make sure our server is answering on port. Raises RuntimeError.

    Through the supervisor when the unit is installed (it restarts the server whenever it stops);
    otherwise started detached, the way a box with no supervisor keeps it.
    """
    state = running(port)
    if state:
        return
    if state is None:
        raise RuntimeError(f"port {port} is held by something other than the view server (set VIEW_SERVER_PORT)")
    how = supervisor() if port == PORT else None
    if how == "systemd":
        subprocess.run(["systemctl", "--user", "start", f"{NAME}.service"], capture_output=True, timeout=20)
        if _wait(port):
            return
        raise RuntimeError(f"the view server did not start on port {port}: systemctl --user status {NAME}")
    if how == "launchd":
        subprocess.run(["launchctl", "kickstart", f"gui/{os.getuid()}/{LABEL}"], capture_output=True, timeout=20)
        if _wait(port):
            return
        raise RuntimeError(f"the view server did not start on port {port}: launchctl print gui/{os.getuid()}/{LABEL}")
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "server.log", "ab") as log:  # stdlib only, so any python3 will do
        p = subprocess.Popen([sys.executable, str(CLI), "serve", str(port)], cwd="/",
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    (STATE / "server.pid").write_text(f"{p.pid}\n")
    if not _wait(port, p):  # a racing session may have won the port with its own copy; that is ours too
        raise RuntimeError(f"the view server did not start on port {port}; see {STATE / 'server.log'}")


def unit_text(cli: Path = CLI, python: str = sys.executable, port: int = PORT) -> str:
    return (f"[Unit]\nDescription=Local view server: repo outputs as http://localhost:{port} links\n"
            "StartLimitIntervalSec=0\n\n"
            f"[Service]\nExecStart={python} {cli} serve {port}\nWorkingDirectory=/\n"
            "Restart=always\nRestartSec=1\n\n"
            "[Install]\nWantedBy=default.target\n")


def agent_plist(cli: Path = CLI, python: str = sys.executable, port: int = PORT) -> bytes:
    log = str(STATE / "server.log")
    return plistlib.dumps({"Label": LABEL, "ProgramArguments": [python, str(cli), "serve", str(port)],
                           "WorkingDirectory": "/", "RunAtLoad": True, "KeepAlive": True,
                           "StandardOutPath": log, "StandardErrorPath": log})


def install(port: int = PORT) -> str:
    """Put the server under this box's supervisor, started now and at every login. Idempotent.

    A server already answering outside the supervisor (one ``ensure`` started detached) is stopped
    first, by the pid ``ensure`` wrote, so the supervised one can take the port.
    """
    python = os.path.realpath(sys.executable)
    live = HOME / ".claude/bin" / NAME  # outlives the checkout ``install`` happens to run from
    cli = live if live.is_file() else CLI
    # The word, not the exit code: it exits 1 both when degraded and with no user manager to ask.
    state = subprocess.run(["systemctl", "--user", "is-system-running"], capture_output=True, text=True,
                           timeout=20).stdout.strip() if shutil.which("systemctl") else ""
    if state in ("initializing", "starting", "running", "degraded"):
        UNIT.parent.mkdir(parents=True, exist_ok=True)
        UNIT.write_text(unit_text(cli, python, port))
        _stop_detached()
        for cmd in (["daemon-reload"], ["enable", f"{NAME}.service"], ["restart", f"{NAME}.service"]):
            subprocess.run(["systemctl", "--user", *cmd], check=True, capture_output=True, timeout=30)
        how = f"systemd user unit {UNIT}"
    elif sys.platform == "darwin" and shutil.which("launchctl"):
        STATE.mkdir(parents=True, exist_ok=True)
        AGENT.parent.mkdir(parents=True, exist_ok=True)
        domain = f"gui/{os.getuid()}"
        subprocess.run(["launchctl", "bootout", f"{domain}/{LABEL}"], capture_output=True)
        AGENT.write_bytes(agent_plist(cli, python, port))
        _stop_detached()
        subprocess.run(["launchctl", "bootstrap", domain, str(AGENT)], check=True, capture_output=True, timeout=30)
        how = f"launchd agent {AGENT}"
    else:
        raise RuntimeError("no systemd user manager or launchd here; ensure starts the server detached instead")
    if not _wait(port, seconds=10):
        raise RuntimeError(f"installed as {how}, but nothing answers on port {port}")
    return how


def _stop_detached() -> None:
    pidfile = STATE / "server.pid"
    try:
        pid = int(pidfile.read_text())
        # The file outlives its server (a reboot, say), and the pid may be anyone's by now.
        command = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "command="],
                                 capture_output=True, text=True, timeout=10).stdout
        if f"{NAME} serve " not in command:
            pidfile.unlink(missing_ok=True)
            return
        os.kill(pid, 15)
    except (OSError, ValueError, subprocess.SubprocessError):
        return
    pidfile.unlink(missing_ok=True)
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.1)
