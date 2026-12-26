#!/usr/bin/env python3
# Tests for view_server.py. Run: python3 lib/view_server.test.py
import http.client
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import view_server as vs  # noqa: E402

PLUGIN = '''
from pathlib import Path
ROOT = Path({root!r}).resolve()
def allows(path):
    return path == ROOT / "out" or ROOT / "out" in path.parents
def page(path):
    return b"<h1>home page</h1>" if path == ROOT else None
def home():
    return ROOT
'''


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Served(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        (self.tmp / "out").mkdir()
        (self.tmp / "out/view.html").write_text("<html>view</html>")
        (self.tmp / "secret.txt").write_text("no")
        self.plugins = self.tmp / "plugins"
        src = self.tmp / "plug.py"
        src.write_text(PLUGIN.format(root=str(self.tmp)))
        vs.register("demo", src, self.plugins)
        self.port = free_port()
        self.srv = vs.make_server(self.port, self.plugins)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def get(self, path, host="localhost"):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", headers={"Host": f"{host}:{self.port}"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, b""

    def test_health_answers_the_signature_running_recognises(self):
        self.assertEqual(self.get(vs.HEALTH), (200, vs.SIGNATURE))
        self.assertIs(vs.running(self.port), True)

    def test_a_plugin_allowed_file_is_sent_at_its_url(self):
        path = vs.url(self.tmp / "out/view.html", self.port).split(str(self.port), 1)[1]
        self.assertEqual(self.get(path), (200, b"<html>view</html>"))

    def test_what_no_plugin_allows_is_refused(self):
        self.assertEqual(self.get(vs.url(self.tmp / "secret.txt").split(str(vs.PORT), 1)[1])[0], 404)
        self.assertEqual(self.get("/etc/passwd")[0], 404)

    def test_another_host_name_is_refused(self):
        self.assertEqual(self.get(vs.HEALTH, host="evil.example")[0], 403)

    def test_root_opens_the_one_plugins_home_page(self):
        self.assertEqual(self.get("/"), (200, b"<h1>home page</h1>"))

    def test_root_lists_links_when_the_one_home_has_no_page(self):
        src = self.tmp / "plug.py"
        src.write_text(PLUGIN.format(root=str(self.tmp)).replace("if path == ROOT else None", "if False else None"))
        os.utime(src, (time.time() + 5, time.time() + 5))
        status, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(f'href="{self.tmp}/"'.encode(), body)

    def test_an_edited_plugin_is_reloaded_without_a_restart(self):
        src = self.tmp / "plug.py"
        src.write_text(PLUGIN.format(root=str(self.tmp)).replace(b"home page".decode(), "second page"))
        os.utime(src, (time.time() + 5, time.time() + 5))
        self.assertEqual(self.get("/"), (200, b"<h1>second page</h1>"))

    def test_a_broken_plugin_is_skipped_not_fatal(self):
        bad = self.tmp / "bad.py"
        bad.write_text("raise SystemError('boom')\n")
        vs.register("bad", bad, self.plugins)
        self.assertEqual(self.get(vs.HEALTH), (200, vs.SIGNATURE))
        self.assertEqual(self.get("/")[0], 200)

    def test_backlog_passes_the_repo_on_and_refuse_a_bad_one(self):
        tool = self.tmp / "backlog"
        tool.write_text("import sys\nprint('<p>' + ' '.join(sys.argv[1:]) + '</p>')\n")
        vs._backlog_cache.clear()
        with mock.patch.dict(os.environ, {"VIEW_SERVER_BACKLOG": str(tool)}):
            status, body = self.get("/backlog?repo=mark-brannan/workshop&embed=1")
        self.assertEqual(status, 200)
        self.assertIn(b"page --repo mark-brannan/workshop --fragment", body)
        for bad in ("../x", "x;rm%20-rf"):
            self.assertEqual(self.get(f"/backlog?repo={bad}")[0], 400)

    def test_the_old_address_redirects_with_its_query(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/cards?repo=o/r&embed=1", headers={"Host": "localhost"})
        r = c.getresponse()
        self.assertEqual((r.status, r.headers["Location"]), (301, "/backlog?repo=o/r&embed=1"))
        c.close()

    def test_backlog_without_the_tool_say_so_instead_of_failing(self):
        vs._backlog_cache.clear()
        with mock.patch.dict(os.environ, {"VIEW_SERVER_BACKLOG": str(self.tmp / "absent")}):
            status, body = self.get("/cards")
        self.assertEqual(status, 200)
        self.assertIn(b"did not answer", body)

    def test_a_rebuilt_file_is_revalidated_not_served_from_the_browser_cache(self):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{self.tmp}/out/view.html",
                                     headers={"Host": "localhost"})
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.headers["Cache-Control"], "no-cache")

    def test_every_answer_forbids_content_sniffing(self):
        for path, host in ((f"{self.tmp}/out/view.html", "localhost"), (vs.HEALTH, "localhost"),
                           ("/etc/passwd", "localhost"), (vs.HEALTH, "evil.example")):
            req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", headers={"Host": host})
            try:
                r = urllib.request.urlopen(req, timeout=5)
            except urllib.error.HTTPError as e:
                r = e
            with r:
                self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff", path)

    def test_a_credential_shaped_file_is_refused_though_a_plugin_allows_it(self):
        out = self.tmp / "out"
        for name in ("credentials.json", "ID_RSA", "server.pem", ".netrc", "secrets/a.txt", ".aws/config"):
            (out / name).parent.mkdir(exist_ok=True)
            (out / name).write_text("no")
            self.assertEqual(self.get(f"{out}/{name}")[0], 404, name)
        self.assertEqual(self.get(f"{out}/secrets/")[0], 404)
        (out / "notes.txt").symlink_to(out / "server.pem")
        self.assertEqual(self.get(f"{out}/notes.txt")[0], 404)
        (out / "site").mkdir()
        (out / "site/index.html").symlink_to(out / "server.pem")
        for end in ("/", "%2f"):
            self.assertEqual(self.get(f"{out}/site{end}")[0], 404, end)
        (out / "id_ed25519.pub").write_text("public")
        self.assertEqual(self.get(f"{out}/id_ed25519.pub"), (200, b"public"))


class Keeping(unittest.TestCase):
    def test_register_is_idempotent_and_repoints(self):
        tmp = Path(tempfile.mkdtemp())
        a, b = tmp / "a.py", tmp / "b.py"
        a.write_text(""); b.write_text("")
        link = vs.register("x", a, tmp / "p")
        self.assertEqual(vs.register("x", a, tmp / "p"), link)
        vs.register("x", b, tmp / "p")
        self.assertEqual(link.resolve(), b.resolve())
        with self.assertRaises(ValueError):
            vs.register("../x", a, tmp / "p")

    def test_unit_restarts_always_and_starts_at_login(self):
        text = vs.unit_text(Path("/c/bin/view-server"), "/usr/bin/python3", 8740)
        for want in ("ExecStart=/usr/bin/python3 /c/bin/view-server serve 8740", "Restart=always",
                     "WantedBy=default.target"):
            self.assertIn(want, text)

    def test_launchd_agent_keeps_alive(self):
        import plistlib
        d = plistlib.loads(vs.agent_plist(Path("/c/bin/view-server"), "/usr/bin/python3", 8740))
        self.assertTrue(d["KeepAlive"] and d["RunAtLoad"])
        self.assertEqual(d["ProgramArguments"][-2:], ["serve", "8740"])

    def test_ensure_goes_through_systemd_when_the_unit_is_installed(self):
        calls = []
        with mock.patch.object(vs, "running", side_effect=[False, True]), \
             mock.patch.object(vs, "supervisor", return_value="systemd"), \
             mock.patch.object(vs.subprocess, "run", side_effect=lambda a, **k: calls.append(a)), \
             mock.patch.object(vs.subprocess, "Popen") as popen:
            vs.ensure()
        self.assertEqual(calls, [["systemctl", "--user", "start", "view-server.service"]])
        popen.assert_not_called()

    def test_ensure_starts_it_detached_without_a_supervisor_and_reuses_it(self):
        port = free_port()
        with tempfile.TemporaryDirectory() as state, mock.patch.object(vs, "STATE", Path(state)), \
             mock.patch.object(vs, "supervisor", return_value=None):
            self.assertIs(vs.running(port), False)
            vs.ensure(port)
            pid = int((Path(state) / "server.pid").read_text())
            try:
                self.assertIs(vs.running(port), True)
                vs.ensure(port)
                self.assertEqual(int((Path(state) / "server.pid").read_text()), pid)
            finally:
                os.kill(pid, 15)

    def install(self, state, home):
        """``install`` on a faked systemd box whose manager answers ``state``; returns the unit written."""
        done = lambda a, **k: subprocess.CompletedProcess(a, 1, stdout=f"{state}\n")
        with mock.patch.object(vs, "HOME", home), mock.patch.object(vs, "UNIT", home / "unit"), \
             mock.patch.object(vs, "STATE", home), mock.patch.object(vs, "_wait", return_value=True), \
             mock.patch.object(vs.shutil, "which", side_effect=lambda n: n if n == "systemctl" else None), \
             mock.patch.object(vs.subprocess, "run", side_effect=done), \
             mock.patch.object(vs.sys, "platform", "linux"):
            vs.install()
        return (home / "unit").read_text()

    def test_install_names_the_live_copy_when_there_is_one(self):
        home = Path(tempfile.mkdtemp())
        self.assertIn(f" {vs.CLI} serve ", self.install("degraded", home))
        live = home / ".claude/bin/view-server"
        live.parent.mkdir(parents=True)
        live.write_text("")
        self.assertIn(f" {live} serve ", self.install("running", home))

    def test_install_without_a_user_manager_says_so(self):
        with self.assertRaisesRegex(RuntimeError, "no systemd user manager"):
            self.install("offline", Path(tempfile.mkdtemp()))

    def test_a_stale_pid_file_kills_nothing(self):
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            with tempfile.TemporaryDirectory() as state, mock.patch.object(vs, "STATE", Path(state)):
                (Path(state) / "server.pid").write_text(f"{other.pid}\n")
                vs._stop_detached()
                self.assertIsNone(other.poll())
                self.assertFalse((Path(state) / "server.pid").exists())
        finally:
            other.kill()
            other.wait()

    def test_stop_detached_stops_our_own_server(self):
        port = free_port()
        with tempfile.TemporaryDirectory() as state, mock.patch.object(vs, "STATE", Path(state)), \
             mock.patch.object(vs, "supervisor", return_value=None):
            vs.ensure(port)
            pid = int((Path(state) / "server.pid").read_text())
            threading.Thread(target=os.waitpid, args=(pid, 0), daemon=True).start()  # reap our own child
            vs._stop_detached()
            self.assertIs(vs.running(port), False)

    def test_ensure_refuses_a_port_held_by_something_else(self):
        with mock.patch.object(vs, "running", return_value=None), self.assertRaises(RuntimeError):
            vs.ensure()


if __name__ == "__main__":
    unittest.main()
