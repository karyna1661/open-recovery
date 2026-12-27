"""The app starts without a terminal, opens once per crash, and cleans up after itself.
Never opens a window, never restores a session, never touches the real Run key."""
import unittest.mock, urllib.error
import json, os, re, shutil, socket, subprocess, sys, tempfile, threading, time, unittest, urllib.request, winreg
from http.server import BaseHTTPRequestHandler
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
STAGED = Path(__file__).resolve().parents[1] / "staged"  # the next version, tested before it goes live
if STAGED.is_dir(): sys.path.insert(0, str(STAGED))
import app_window as app
from open_recovery import _dashboard_handler

class Sessions:
    def payload(self): return {"sessions": [], "problems": [], "boot": None, "unexpected": False}

class Other(BaseHTTPRequestHandler):
    def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(b'{"app":"something else"}')
    def log_message(self, *a): pass

def handler(): return _dashboard_handler(Path(tempfile.gettempdir()), app.ROOT, Sessions())
def serve(server): threading.Thread(target=server.serve_forever, daemon=True).start(); return server

class AppTest(unittest.TestCase):
    PORTS = range(20000 + os.getpid() % 9000 * 3, 20003 + os.getpid() % 9000 * 3)  # so two runs at once do not meet
    def close(self, server): server.shutdown(); server.server_close()

    def test_second_start_reuses_the_first(self):
        first, port = app.bind(handler(), self.PORTS); serve(first)
        try: self.assertEqual(app.bind(handler(), self.PORTS), (None, port))
        finally: self.close(first)

    def test_another_program_on_the_port_is_skipped(self):
        other = serve(app.AppServer(("127.0.0.1", self.PORTS[0]), Other))
        try:
            server, port = app.bind(handler(), self.PORTS); server.server_close()
            self.assertEqual(port, self.PORTS[1])
        finally: self.close(other)

    def test_usage_page_and_totals_only_answer_this_pc(self):
        class Usage:
            def payload(self): return {"months": [], "problems": []}
        server, port = app.bind(_dashboard_handler(Path(tempfile.gettempdir()), app.ROOT, Sessions(), Usage()), self.PORTS); serve(server)
        try:
            for page in ("usage", "failures", "patterns"): self.assertEqual(urllib.request.urlopen(f"http://127.0.0.1:{port}/{page}").read(), (app.ROOT / "variants/insights.html").read_bytes())
            self.assertEqual(json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/usage"))["months"], [])
            with self.assertRaises(urllib.error.HTTPError) as e: urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/usage", headers={"Host": "evil.example"}))
            self.assertEqual(e.exception.code, 403); e.exception.close()
        finally: self.close(server)

    def test_every_page_has_the_same_sidebar_code(self):
        part = lambda f: re.search(r"/\* shell:start.*?shell:end \*/", (app.ROOT / "variants" / f).read_text(encoding="utf-8"), re.S).group(0)
        self.assertEqual(part("linear-v2.html"), part("insights.html"))

    def test_only_this_app_can_save_a_rule_date(self):
        class Insights:
            saved = []
            def failures(self): return {"months": []}
            def patterns(self): return {"items": []}
            def set_rule(self, mark, date): self.saved.append((mark, date)); return 200, {}
        class Usage: pass
        server, port = app.bind(_dashboard_handler(Path(tempfile.gettempdir()), app.ROOT, Sessions(), Usage(), Insights()), self.PORTS); serve(server)
        def post(body=b'{"date": "2026-12-01"}', path="a" * 16, **h):
            q = urllib.request.Request(f"http://127.0.0.1:{port}/api/patterns/{path}/rule", body, {"Content-Type": "application/json", **{k.replace("_", "-"): v for k, v in h.items()}})
            try:
                with urllib.request.urlopen(q) as x: return x.status
            except urllib.error.HTTPError as e: e.close(); return e.code
        try:
            self.assertEqual([post(Host="evil.example"), post(Origin="http://evil.example"), post(Content_Type="text/plain"), post(b"{}"), post(b"[]"), post(b"{"), post(path="../x"), post(path="A" * 16)], [403, 403, 415, 400, 400, 400, 404, 404]); self.assertEqual(Insights.saved, [])
            self.assertEqual([post(), post(b'{"date": null}')], [200, 200]); self.assertEqual(Insights.saved, [("a" * 16, "2026-12-01"), ("a" * 16, None)])
            for page in ("failures", "patterns"):
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/{page}").close()
                with self.assertRaises(urllib.error.HTTPError) as e: urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/{page}", headers={"Host": "evil.example"}))
                self.assertEqual(e.exception.code, 403); e.exception.close()
        finally: self.close(server)

    def test_page_and_ping_answer(self):
        server, port = app.bind(handler(), self.PORTS); serve(server)
        try:
            page = urllib.request.urlopen(f"http://127.0.0.1:{port}{app.HOME}").read()
            self.assertEqual(app.HOME, "/"); self.assertEqual(page, (app.ROOT / "variants/linear-v2.html").read_bytes())
            with self.assertRaises(urllib.error.HTTPError) as e: urllib.request.urlopen(f"http://127.0.0.1:{port}/old")  # the first home page is gone
            self.assertEqual(e.exception.code, 404); e.exception.close()
            self.assertTrue(app.ours(port)); self.assertFalse(app.ours(port, Path("C:/elsewhere")))
        finally: self.close(server)

    def test_stops_when_idle_but_not_while_a_window_asks(self):
        server, port = app.bind(handler(), self.PORTS); serve(server)
        t = threading.Thread(target=app.stop_when_idle, args=(server, 0.6, 0.1)); t.start()
        for _ in range(8): app.ours(port); time.sleep(0.2)
        self.assertTrue(t.is_alive()); t.join(5); self.assertFalse(t.is_alive()); server.server_close()

    def test_opens_once_per_crash(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "x" / "s.json"; crash = {"boot": 1000000.0, "unexpected": True, "event": 1000020.0, "known": True}
            self.assertFalse(app.should_show({"boot": 1000000.0, "unexpected": False, "known": True}, state))
            self.assertTrue(app.should_show(crash, state)); app.remember(crash, state)
            self.assertFalse(app.should_show({"boot": 1000003.0, "unexpected": True, "event": 1000020.0, "known": True}, state))
            self.assertTrue(app.should_show({"boot": 1009000.0, "unexpected": True, "event": 1009020.0, "known": True}, state))
            state.write_text("torn{"); self.assertTrue(app.should_show(crash, state))

    def test_a_program_that_is_not_a_website_is_skipped(self):
        s = socket.create_server(("127.0.0.1", self.PORTS[0])); stop = False
        def talk():
            while True:
                try: c, _ = s.accept(); c.sendall(b"SSH-2.0-x\r\n"); c.close()
                except OSError: return
        threading.Thread(target=talk, daemon=True).start()
        try: server, port = app.bind(handler(), self.PORTS); server.server_close(); self.assertEqual(port, self.PORTS[1])
        finally: s.close()

    def test_finds_the_running_app_on_a_later_port(self):
        server = serve(app.AppServer(("127.0.0.1", self.PORTS[1]), handler()))
        try: self.assertEqual(app.bind(handler(), self.PORTS), (None, self.PORTS[1]))
        finally: self.close(server)

    def test_a_crash_before_a_clean_restart_does_not_count(self):
        from session_recovery import crash_from
        self.assertTrue(crash_from(1000000, 1000020)["unexpected"])
        self.assertFalse(crash_from(1000300, 1000020)["unexpected"])
        self.assertFalse(crash_from(1000000, None)["unexpected"])

    def go(self, answers, state, **extra):
        """run() with a pretend Windows log, no window and no waiting. Returns (exit code, addresses shown)."""
        shown, answers = [], list(answers)
        code = app.run(Path(tempfile.gettempdir()), after_crash=True, show=shown.append, state=state, ports=self.PORTS,
                       check=lambda: answers.pop(0) if len(answers) > 1 else answers[0], pause=lambda s: None,
                       idle=lambda server: server.shutdown(), tell=shown.append, **extra)
        return code, shown

    def test_a_slow_log_is_asked_again_for_the_stop_time(self):
        crash = {"boot": 5.0, "unexpected": True, "known": True, "event": 9.0, "stops": None}
        self.assertEqual(app.with_stops(crash, lambda: [4.0]), {**crash, "stops": [4.0]})
        self.assertEqual(app.with_stops(crash, lambda: None), crash)  # a second silence must not hide the crash
        full = {**crash, "stops": []}; self.assertEqual(app.with_stops(full, lambda: self.fail("asked again")), full)

    def test_every_file_reads_on_the_oldest_python_the_exe_accepts(self):
        import ast, re
        for name in ("open_recovery.py", "session_recovery.py", "app_window.py"):
            for node in ast.walk(ast.parse((app.ROOT / name).read_text(encoding="utf-8"))):
                if isinstance(node, ast.FormattedValue):
                    self.assertNotIn("\\", ast.get_source_segment((app.ROOT / name).read_text(encoding="utf-8"), node.value) or "", f"{name}:{node.lineno}")

    def test_after_crash_opens_once_and_survives_a_locked_note(self):
        yes = {"boot": 5.0, "unexpected": True, "known": True, "event": 9.0}
        no, unknown = {**yes, "unexpected": False, "event": None}, {**yes, "unexpected": False, "event": None, "known": False}
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "s.json"
            self.assertEqual(self.go([no], state), (0, []))
            self.assertEqual(len(self.go([unknown, unknown, yes], state)[1]), 1)
            self.assertEqual(self.go([yes], state), (0, []))
            self.assertEqual(len(self.go([{**yes, "event": 900.0}], state)[1]), 1)
            silent = Path(d) / "silent.json"  # a log that never answers opens the app once per start, not every time
            self.assertEqual(len(self.go([unknown], silent)[1]), 1); self.assertEqual(self.go([unknown], silent), (0, []))
            self.assertEqual(len(self.go([{**unknown, "boot": 9000.0}], silent)[1]), 1)
            blocked = Path(d) / "folder.json"; blocked.mkdir()  # cannot be written as a file
            code, shown = self.go([yes], blocked); self.assertEqual((code, len(shown)), (0, 1))

    def test_a_silent_log_is_not_asked_on_every_page_load(self):
        from session_recovery import SessionStore
        asked, clock = [], [1000.0]
        def crash(): asked.append(1); return {"boot": 5.0, "unexpected": False, "known": False, "event": None}
        with tempfile.TemporaryDirectory() as d:
            store = SessionStore(claude_home=d, opencode_db=Path(d) / "none.db", crash=crash, now=lambda: clock[0])
            store.payload(); store.payload(); self.assertEqual(len(asked), 1)
            clock[0] += 61; store.payload(); self.assertEqual(len(asked), 2)

    def test_the_app_has_its_own_address(self):
        """Browsers remember zoom per address, and 127.0.0.1 is shared with every other local page."""
        self.assertEqual(app.HOST, "open-recovery.localhost")
        server, port = app.bind(handler(), self.PORTS); serve(server)
        def ask(host):
            try: return urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/sessions", headers={"Host": f"{host}:{port}"})).status
            except urllib.error.HTTPError as e: return e.code
        try:
            self.assertEqual([ask(h) for h in (app.HOST, "127.0.0.1", "evil.test", "evil.localhost", "x." + app.HOST, app.HOST + ".evil.test")], [200, 200, 403, 403, 403, 403])
        finally: self.close(server)

    def test_a_port_taken_on_the_other_loopback_is_skipped(self):
        """The browser may try ::1 first, and would then show the other program."""
        s = socket.create_server(("::1", self.PORTS[0]), family=socket.AF_INET6)
        try: server, port = app.bind(handler(), self.PORTS); server.server_close(); self.assertEqual(port, self.PORTS[1])
        finally: s.close()

    def test_an_older_running_copy_is_not_reused(self):
        with unittest.mock.patch.object(app, "VERSION", app.VERSION - 1): old, first = app.bind(handler(), self.PORTS)
        old.RequestHandlerClass.app_version = app.VERSION - 1; serve(old)
        try: new, port = app.bind(handler(), self.PORTS); new.server_close(); self.assertNotEqual(port, first)
        finally: self.close(old)

    def test_a_web_page_cannot_keep_the_app_awake(self):
        server, port = app.bind(handler(), self.PORTS); serve(server)
        try:
            app.ours(port); before = server.requests_seen
            urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/ping", headers={"Sec-Fetch-Site": "cross-site"})).read()
            self.assertEqual(server.requests_seen, before)
        finally: self.close(server)

    @unittest.skipUnless(app.EXE.is_file(), "build the exe first: app\\build.cmd")
    def test_the_exe_runs_the_script_beside_it(self):
        with tempfile.TemporaryDirectory(prefix="open recovery ") as d:
            shutil.copy(app.EXE, d)
            Path(d, "open_recovery.py").write_text("import sys,pathlib;pathlib.Path(__file__).with_name('args.txt').write_text('|'.join(sys.argv[1:]))")
            for given, want in (([], "app"), (["--after-crash"], "app|--after-crash"), (["--at-sign-in", "on"], "app")):
                self.assertEqual(subprocess.run([str(Path(d, app.EXE.name)), *given], timeout=20).returncode, 0)
                self.assertEqual(Path(d, "args.txt").read_text(), want)

    def test_sign_in_switch(self):
        key = r"Software\OpenRecoveryTest"
        try:
            app.set_at_sign_in(True, key, Path(sys.executable))
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                self.assertEqual(winreg.QueryValueEx(k, "Open Recovery")[0], f'"{sys.executable}" --after-crash')
            app.set_at_sign_in(False, key); app.set_at_sign_in(False, key)
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k: self.assertRaises(FileNotFoundError, winreg.QueryValueEx, k, "Open Recovery")
        finally: winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)

if __name__ == "__main__": unittest.main()
