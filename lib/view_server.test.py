#!/usr/bin/env python3
# Tests for view_server.py. Run: python3 lib/view_server.test.py
import os
import socket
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

    def test_cards_pass_the_repo_to_cards_page_and_refuse_a_bad_one(self):
        tool = self.tmp / "cards-page"
        tool.write_text("import sys\nprint('<p>cards ' + ' '.join(sys.argv[1:]) + '</p>')\n")
        vs._cards_cache.clear()
        with mock.patch.dict(os.environ, {"VIEW_SERVER_CARDS_PAGE": str(tool)}):
            status, body = self.get("/cards?repo=mark-brannan/workshop&embed=1")
        self.assertEqual(status, 200)
        self.assertIn(b"--repo mark-brannan/workshop --fragment", body)
        for bad in ("../x", "x;rm%20-rf"):
            self.assertEqual(self.get(f"/cards?repo={bad}")[0], 400)

    def test_cards_without_the_tool_say_so_instead_of_failing(self):
        vs._cards_cache.clear()
        with mock.patch.dict(os.environ, {"VIEW_SERVER_CARDS_PAGE": str(self.tmp / "absent")}):
            status, body = self.get("/cards")
        self.assertEqual(status, 200)
        self.assertIn(b"did not answer", body)

    def test_a_rebuilt_file_is_revalidated_not_served_from_the_browser_cache(self):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{self.tmp}/out/view.html",
                                     headers={"Host": "localhost"})
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.headers["Cache-Control"], "no-cache")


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

    def test_ensure_refuses_a_port_held_by_something_else(self):
        with mock.patch.object(vs, "running", return_value=None), self.assertRaises(RuntimeError):
            vs.ensure()


if __name__ == "__main__":
    unittest.main()
