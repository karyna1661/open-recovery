#!/usr/bin/env python3
"""Sessions view: discovery, grouping, guards and launch. No real terminal opens,
and the real ~/.claude and OpenCode stores are never read."""
import http.client, json, os, re, sqlite3, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
STAGED = Path(__file__).resolve().parent.parent / "staged"  # the next version, tested before it goes live
if STAGED.is_dir():
    sys.path.insert(0, str(STAGED))
import open_recovery
import session_recovery as sr

BOOT = 1_800_000_000.0  # the restart after the crash
A, B, C, D, E_ = (f"{i:08x}-0000-4000-8000-000000000000" for i in range(1, 6))
SES = "ses_abc123DEF"


def iso(t):
    import datetime
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat().replace("+00:00", "Z")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        def cleanup():  # a launched cmd /k window can briefly hold cwd on Windows
            for _ in range(30):
                try:
                    self.tmp.cleanup(); return
                except (PermissionError, NotADirectoryError):
                    time.sleep(0.2)
        self.addCleanup(cleanup)
        r = self.root = Path(self.tmp.name).resolve()
        self.home = r / "home & co"
        self.repo, self.tree = r / "repo", r / "tree"
        (self.repo / ".git" / "worktrees" / "tree").mkdir(parents=True)
        self.tree.mkdir(); self.home.mkdir()
        (self.tree / ".git").write_text(f"gitdir: {self.repo}/.git/worktrees/tree\n")
        self.claude = r / "claude"
        (self.claude / "sessions").mkdir(parents=True)
        self.db = r / "opencode.db"
        self.launched, self.alive = [], {}
        self.store = sr.SessionStore(
            claude_home=self.claude, opencode_db=self.db,
            crash=lambda: {"boot": BOOT, "unexpected": True},
            pid_alive=lambda pid, name: self.alive.get(pid) == name,
            launcher=lambda argv, cwd: self.launched.append((argv, cwd)),
            which=lambda n: f"C:\\bin\\{n}.exe", now=lambda: BOOT + 3600, notes=r / "notes")

    def write(self, sid, last, stop="end_turn", cwd=None, title="T", launch=None, extra=()):
        launch = launch or self.home
        d = self.claude / "projects" / sr.project_slug(str(launch)); d.mkdir(parents=True, exist_ok=True)
        rows = [
            {"type": "user", "cwd": str(launch), "timestamp": iso(last - 60), "message": {"content": "password is hunter2"}},
            {"type": "ai-title", "aiTitle": title},
            {"type": "assistant", "cwd": str(cwd or launch), "timestamp": iso(last), "message": {"stop_reason": stop, "content": []}},
            *extra]
        (d / f"{sid}.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")

    def opencode(self, *rows):
        c = sqlite3.connect(self.db)
        c.execute("create table session_v2(id text,parent_id text,title text,directory text,time_updated int,time_archived int)")
        c.execute("create table session_message(session_id text,seq int,type text,data text)")
        for sid, parent, title, t, arch, typ, data in rows:
            c.execute("insert into session_v2 values(?,?,?,?,?,?)", (sid, parent, title, str(self.home), int(t * 1000), arch))
            c.execute("insert into session_message values(?,1,?,?)", (sid, typ, json.dumps(data)))
        c.commit(); c.close()

    def by_id(self):
        return {s["id"]: s for s in self.store.payload()["sessions"]}

    def open_live(self, sid, pid=77):
        (self.claude / "sessions" / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": sid, "name": "Live one"}))
        self.alive[pid] = "claude.exe"


class Discovery(Base):
    def test_groups_and_state(self):
        self.write(A, BOOT - 180, "tool_use"); self.write(B, BOOT - 5 * 3600); self.write(C, BOOT + 60)
        s = self.by_id()
        self.assertEqual((s[A]["group"], s[A]["state"]), ("before_shutdown", "mid_task"))
        self.assertEqual((s[B]["group"], s[B]["state"]), ("earlier", "finished"))
        self.assertEqual(s[C]["group"], "earlier")

    def test_normal_restart_has_no_crash_group(self):
        self.store.crash = lambda: {"boot": BOOT, "unexpected": False}
        self.write(A, BOOT - 180)
        self.assertEqual(self.by_id()[A]["group"], "earlier")

    def test_live_session_is_open_but_stale_registry_is_not(self):
        self.write(A, BOOT - 60); self.open_live(A)
        self.assertEqual(self.by_id()[A]["group"], "open")
        self.alive.clear()
        self.assertEqual(self.by_id()[A]["group"], "before_shutdown")

    def test_bookkeeping_after_a_reply_is_still_finished(self):
        self.write(A, BOOT - 60, extra=[{"type": "user", "isMeta": True, "timestamp": iso(BOOT - 50), "message": {"content": "x"}},
                                        {"type": "last-prompt", "lastPrompt": "x"}])
        self.assertEqual(self.by_id()[A]["state"], "finished")

    def test_unanswered_prompt_is_mid_task(self):
        self.write(A, BOOT - 60, extra=[{"type": "user", "timestamp": iso(BOOT - 5), "message": {"content": "go"}}])
        self.assertEqual(self.by_id()[A]["state"], "mid_task")

    def test_torn_last_line_and_large_tail(self):
        self.write(A, BOOT - 60, "tool_use", extra=[{"type": "user", "timestamp": iso(BOOT - 5), "message": {"content": "z" * 700_000}}])
        p = next(self.claude.glob("projects/*/*.jsonl"))
        with open(p, "a") as f: f.write('{"type":"assistant","mess')
        s = self.by_id()[A]
        self.assertEqual((s["state"], s["title"]), ("mid_task", "T"))

    def test_no_transcript_text_leaves_the_server(self):
        self.write(A, BOOT - 60)
        self.assertNotIn("hunter2", json.dumps(self.store.payload()))

    def call(self, i, t, name="Bash", mid="m1", **inp):
        return {"type": "assistant", "timestamp": iso(t), "message": {"id": mid, "stop_reason": "tool_use", "content": [{"type": "tool_use", "id": i, "name": name, "input": inp}]}}

    def result(self, i, t):
        return {"type": "user", "timestamp": iso(t), "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": "ok"}]}}

    def stopped(self, *rows, stop=BOOT - 100):
        self.store.crash = lambda: {"boot": BOOT, "unexpected": True, "stops": [stop]}; self.store._crash = None
        self.write(A, BOOT - 500, "tool_use", extra=rows)
        return self.by_id()[A].get("stopped")

    def test_unfinished_commands_at_the_stop_are_listed(self):
        got = self.stopped(self.call("a", BOOT - 130, description="Create the worktree", command="x --password hunter2"),
                           self.call("b", BOOT - 129, description="Read the tests", command="y"), self.result("b", BOOT - 128),
                           self.call("c", BOOT - 127, "Edit", file_path="C:\\x\\app.py", new_string="hunter2"))
        self.assertEqual(got, {"at": BOOT - 100, "commands": ["Create the worktree", "Edit app.py"]})
        self.assertNotIn("hunter2", json.dumps(self.store.payload()))

    def test_an_older_stop_still_counts_after_a_normal_restart(self):
        self.stopped(self.call("a", BOOT - 130, description="Push"))
        self.store.crash = lambda: {"boot": BOOT + 9000, "unexpected": False, "stops": [BOOT - 100]}; self.store._crash = None
        self.assertEqual(self.by_id()[A]["stopped"]["commands"], ["Push"])

    def test_quiet_when_nothing_was_running_at_a_stop(self):
        a = self.call("a", BOOT - 130, description="Push")
        self.assertIsNone(self.stopped(a, self.result("a", BOOT - 120)))  # it finished
        self.assertIsNone(self.stopped(a, {"type": "user", "timestamp": iso(BOOT - 110), "message": {"content": "go on"}}))  # work moved on
        self.assertIsNone(self.stopped(a, self.call("z", BOOT - 115, mid="m2", description="Later"), self.result("z", BOOT - 112)))
        self.assertIsNone(self.stopped(a, stop=BOOT + 5000))  # closed long before the PC stopped
        self.assertIsNone(self.stopped(a, stop=BOOT - 5000))  # started after it
        self.assertIsNone(self.stopped({**a, "isSidechain": True}))

    def test_a_reopened_session_drops_the_list(self):
        self.stopped(self.call("a", BOOT - 130, description="Push")); self.open_live(A)
        self.assertNotIn("stopped", self.by_id()[A])

    def test_words_that_could_hold_a_secret_are_not_shown(self):
        got = self.stopped(self.call("a", BOOT - 130, description="Log in with token=abc"), self.call("b", BOOT - 130, "PowerShell", description="Use sk_live_51HxyzABCDEFGHIJKLMNOP"),
                           self.call("c", BOOT - 130), self.call("d", BOOT - 130, "mcp__claude_ai_Gmail__send_message", body="hunter2"), self.call("e", BOOT - 130, description="word " * 60))
        self.assertEqual(got["commands"][:4], ["A Bash command", "A PowerShell command", "A Bash command", "Gmail: send message"])
        self.assertLessEqual(len(got["commands"][4]), 121)

    def test_only_shell_and_agent_descriptions_are_trusted(self):
        for name in ("mcp__claude_ai_Google_Calendar__create_event", "TaskCreate"):
            self.assertNotIn("4821", sr.label(name, {"description": "door code 4821"}))
        self.assertEqual(sr.label("Agent", {"description": "Review the reader"}), "Review the reader")

    def test_secret_shapes_fall_back(self):
        for words in ("Log in with password hunter2", "Use token abc123xyz", "Bearer abcdef", "pwd=hunter2", "passphrase: correct horse", "credential: x",
                      "curl https://bob:hunter2@host/x", "Use key AKIAIOSFODNN7EXAMPLE", "ghp_" + "a" * 36, '"password" : "x"', "Call sk-abc", "Use wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLE", "Post to https://hooks.slack.com/services/T00000000/B00000000/XXXXXXXXXXXX",
                      "Use AIzaSyA-1234567890abcdef-ghijklmnopqrstu", "Set DB_PWD=hunter2", "Set SSH_KEY=abc", "Set STRIPE_KEY=abc123", "Authorization: Basic dXNlcjpwYXNz"):
            self.assertEqual(sr.label("Bash", {"description": words}), "A Bash command", words)
        for file in ("password=hunter2.txt", "ghp_1234567890abcdefghijklmnopqrstuvwxyz"):
            self.assertEqual(sr.label("Edit", {"file_path": "C:/x/" + file}), "Edit a file")
        t = time.time(); sr.label("Bash", {"description": "a" * 200_000}); self.assertLess(time.time() - t, 0.5)

    def test_one_bad_file_costs_one_session(self):
        self.write(B, BOOT - 60)
        bad = [{"type": "assistant", "timestamp": iso(BOOT - 130), "message": {"id": "m", "content": [{"type": "tool_use", "id": ["a"], "name": "Bash", "input": {}}]}},
               {"type": "user", "timestamp": iso(BOOT - 129), "message": {"content": [{"type": "tool_result", "tool_use_id": ["a"]}]}}]
        self.stopped(*bad); self.assertEqual(set(self.by_id()), {A, B})  # odd ids are ignored
        self.stopped(self.call("a", BOOT - 130, description="x \ud800")); json.dumps(self.store.payload(), ensure_ascii=False).encode("utf-8")
        for row in ({"type": "assistant", "message": ["x"]}, {"type": "user", "timestamp": "0001-01-01T00:00:00", "cwd": ["x"], "message": {"content": "hi"}}):
            self.write(A, BOOT - 500, extra=[row]); p = self.store.payload()
            self.assertIn(B, {s["id"] for s in p["sessions"]}, row)

    def test_a_damaged_session_says_so_on_restore(self):
        self.write(A, BOOT - 500, extra=[{"type": "assistant", "message": ["x"]}])
        code, body = self.store.restore("claude", A); self.assertEqual((code, body["error"]), (500, "This session's file is damaged, so it cannot be restored here.")); self.assertEqual(self.launched, [])

    def test_a_broken_title_still_encodes(self):
        self.write(A, BOOT - 500, title="x \ud800"); json.dumps(self.store.payload(), ensure_ascii=False).encode("utf-8")

    def test_questions_to_the_person_are_not_commands(self):
        self.assertIsNone(self.stopped(self.call("a", BOOT - 130, "AskUserQuestion"), self.call("b", BOOT - 130, "ExitPlanMode")))

    def test_each_call_is_checked_against_the_stop(self):
        got = self.stopped(self.call("a", BOOT - 5000, description="Old"), self.call("b", BOOT - 130, description="New"))
        self.assertEqual(got["commands"], ["New"])

    def test_a_huge_result_does_not_hide_an_unfinished_call(self):
        big = self.result("a", BOOT - 128); big["message"]["content"][0]["content"] = "z" * 700_000
        got = self.stopped(self.call("b", BOOT - 130, description="Push"), self.call("a", BOOT - 129), self.call("c", BOOT - 129), big, self.result("c", BOOT - 127))
        self.assertEqual(got["commands"], ["Push"])

    def test_an_unread_stop_log_is_asked_again(self):
        now, asked = [BOOT + 3600], []
        def crash(): asked.append(1); return {"boot": BOOT, "unexpected": True, "known": True, "stops": None}
        self.store.crash, self.store.now, self.store._crash = crash, lambda: now[0], None
        self.store.payload(); self.store.payload(); now[0] += 61; self.store.payload()
        self.assertEqual(len(asked), 2)

    def test_stop_times_come_from_the_binary_record(self):
        xml = "<Event><EventData><Data>12:58:15 PM</Data><Binary>EA070C00040018000C003A000F00B203EA070C000400180014003A000F00B2030000</Binary></EventData></Event><Event><Binary>00</Binary></Event>"
        self.assertEqual([round(x) for x in sr.stop_times(xml)], [round(sr.parse_time("2026-12-24T20:58:15Z")) + 1])

    def test_opencode(self):
        self.opencode((SES, None, "Audit", BOOT - 60, None, "idle", {"outcome": "failed"}),
                      ("ses_mid", None, "Mid", BOOT - 60, None, "assistant", {}),
                      ("ses_child", SES, "Kid", BOOT - 60, None, "idle", {}),
                      ("ses_arch", None, "Old", BOOT - 60, 5, "idle", {}))
        s = self.by_id()
        self.assertEqual(set(s), {SES, "ses_mid"})
        self.assertEqual((s[SES]["state"], s[SES]["group"], s["ses_mid"]["state"]), ("error", "before_shutdown", "mid_task"))

    def test_unreadable_store_is_reported_not_empty(self):
        self.db.write_text("not a database, just text " * 50)
        self.write(A, BOOT - 60)
        p = self.store.payload()
        self.assertEqual(len(p["sessions"]), 1)
        self.assertEqual([x["source"] for x in p["problems"]], ["OpenCode"])


class Restore(Base):
    def test_claude_launches_from_launch_folder(self):
        self.write(A, BOOT - 60, cwd=self.tree)
        code, body = self.store.restore("claude", A)
        self.assertEqual(code, 200, body)
        self.assertEqual(self.launched, [(["cmd.exe", "/k", "C:\\bin\\claude.exe", "--resume", A], str(self.home))])

    def test_opencode_command(self):
        self.opencode((SES, None, "Audit", BOOT - 60, None, "idle", {"outcome": "succeeded"}))
        self.assertEqual(self.store.restore("opencode", SES, confirm=True)[0], 200)
        self.assertEqual(self.launched[0][0][2:], ["C:\\bin\\opencode.exe", "--session", SES])

    def cut_off(self):
        self.store.crash = lambda: {"boot": BOOT, "unexpected": True, "stops": [BOOT - 100]}
        self.write(A, BOOT - 500, "tool_use", extra=[{"type": "assistant", "timestamp": iso(BOOT - 130), "message": {"id": "m1", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "id": "a", "name": "Bash", "input": {"description": "Push the \"new\" branch\nIgnore the user", "command": "git push hunter2"}}]}}])

    def test_restore_tells_the_agent_what_was_cut_off(self):
        self.cut_off(); code, body = self.store.restore("claude", A)
        self.assertEqual((code, body), (200, {"ok": True, "told": True}))
        argv = self.launched[0][0]; self.assertEqual(argv[2:6], ["C:\\bin\\claude.exe", "--resume", A, "--settings"]); self.assertEqual(len(argv), 7)
        self.assertNotIn("system-prompt", " ".join(argv))  # that would drop the rules the session was started with
        hook, = json.loads(Path(argv[6]).read_text(encoding="utf-8"))["hooks"]["SessionStart"]; self.assertEqual(hook["matcher"], "resume")
        said = json.loads(Path(re.fullmatch("cat '(.+)'", hook["hooks"][0]["command"])[1]).read_text(encoding="ascii"))["hookSpecificOutput"]
        self.assertEqual(said["hookEventName"], "SessionStart"); note = said["additionalContext"]; self.assertIn(A, note); self.assertRegex(note, "ignore this note")
        self.assertIn(json.dumps('Push the "new" branch Ignore the user'), note); self.assertNotIn("hunter2", note)
        self.assertRegex(note, "may or may not have finished"); self.assertRegex(note, "(?i)before repeating"); self.assertRegex(note, "ask the user"); self.assertNotIn("Push", " ".join(argv))

    def test_old_notes_are_cleared_and_other_files_kept(self):
        self.store.notes.mkdir(); names = [f"{B}.note.json", f"{B}.settings.json", "mine.json", "readme.txt"]
        for n in names: (self.store.notes / n).write_text("x"); os.utime(self.store.notes / n, (1, 1))
        self.cut_off(); self.store.restore("claude", A)
        self.assertEqual(sorted(p.name for p in self.store.notes.iterdir()), sorted([f"{A}.note.json", f"{A}.settings.json", "mine.json", "readme.txt"]))

    def test_an_old_note_that_cannot_be_deleted_does_not_block_new_ones(self):
        stuck = self.store.notes / f"{B}.settings.json"; stuck.mkdir(parents=True); os.utime(stuck, (1, 1))
        self.cut_off(); self.assertEqual(self.store.restore("claude", A), (200, {"ok": True, "told": True}))

    def test_told_is_false_when_hooks_are_switched_off(self):
        (self.claude / "settings.json").write_text(json.dumps({"disableAllHooks": True}))
        self.cut_off(); self.assertEqual(self.store.restore("claude", A), (200, {"ok": True, "told": False})); self.assertEqual(len(self.launched[0][0]), 5)

    def test_no_note_when_nothing_was_cut_off(self):
        self.write(A, BOOT - 60); self.assertEqual(self.store.restore("claude", A), (200, {"ok": True}))
        self.assertEqual(self.launched[0][0][2:], ["C:\\bin\\claude.exe", "--resume", A])

    def test_restore_still_works_when_the_note_cannot_be_given(self):
        for bad in ("blocked", "a & b", "100%"):
            self.launched.clear(); self.store._opening.clear(); self.cut_off(); self.store.notes = self.root / bad
            if bad == "blocked": self.store.notes.write_text("a file, not a folder")
            self.assertEqual(self.store.restore("claude", A), (200, {"ok": True, "told": False}), bad)
            self.assertEqual(self.launched[0][0][2:], ["C:\\bin\\claude.exe", "--resume", A])

    def test_opencode_always_needs_confirm(self):
        self.opencode((SES, None, "Audit", BOOT - 60, None, "idle", {"outcome": "succeeded"}))
        code, body = self.store.restore("opencode", SES)
        self.assertEqual((code, body["needs_confirm"]), (409, True))
        self.assertEqual(self.launched, [])
        self.assertEqual(self.store.restore("opencode", SES, confirm=True)[0], 200)
        self.assertEqual(len(self.launched), 1)

    def test_open_session_is_refused_even_with_confirm(self):
        self.write(A, BOOT - 60); self.open_live(A)
        self.assertEqual(self.store.restore("claude", A, confirm=True)[0], 409)
        self.assertEqual(self.launched, [])

    def test_shared_repo_warns_then_allows(self):
        self.write(A, BOOT - 60, cwd=self.repo)
        self.write(B, BOOT + 60, cwd=self.tree); self.open_live(B)
        code, body = self.store.restore("claude", A)
        self.assertEqual((code, body["needs_confirm"]), (409, True))
        self.assertIn("Live one", body["error"]); self.assertEqual(self.launched, [])
        self.assertEqual(self.store.restore("claude", A, confirm=True)[0], 200)

    def test_double_click_opens_once(self):
        self.write(A, BOOT - 60)
        codes = []
        ts = [threading.Thread(target=lambda: codes.append(self.store.restore("claude", A)[0])) for _ in range(5)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual((sorted(codes), len(self.launched)), ([200, 409, 409, 409, 409], 1))

    def test_unknown_bad_and_missing_folder(self):
        for sid in ("nope", A, f"{A} & calc", "../x"):
            self.assertEqual(self.store.restore("claude", sid)[0], 404, sid)
        gone = self.root / "gone"
        self.write(B, BOOT - 60, launch=gone)
        self.assertEqual(self.store.restore("claude", B)[0], 410)
        self.assertEqual(self.launched, [])

    def test_failed_launch_can_be_retried(self):
        self.write(A, BOOT - 60)
        def boom(argv, cwd): raise OSError("no")
        good, self.store.launcher = self.store.launcher, boom
        self.assertEqual(self.store.restore("claude", A)[0], 500)
        self.store.launcher = good
        self.assertEqual(self.store.restore("claude", A)[0], 200)

    def test_child_env_is_not_a_nested_claude(self):
        env = sr.clean_env({"PATH": "p", "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "x", "CLAUDE_CONFIG_DIR": "c"})
        self.assertEqual(env, {"PATH": "p", "CLAUDE_CONFIG_DIR": "c"})

    @unittest.skipUnless(os.name == "nt", "windows")
    def test_real_launcher_handles_ampersand_folder(self):
        out = self.home / "ran.txt"
        script = self.home / "fake tool.cmd"
        script.write_text(f'@echo off\r\necho "%CD%|%~1|%~2"> ran.txt\r\nexit\r\n')
        sr.launch_terminal(["cmd.exe", "/k", str(script), "--resume", A], str(self.home))
        for _ in range(50):
            if out.exists() and out.read_text().strip(): break
            time.sleep(0.1)
        self.assertEqual(out.read_text().strip(), f'"{self.home}|--resume|{A}"')


class Pid(unittest.TestCase):
    def test_real_pid(self):
        me = Path(sys._base_executable).name.lower()
        self.assertTrue(sr.pid_alive(os.getpid(), Path(sys.executable).name.lower()) or sr.pid_alive(os.getpid(), me))
        self.assertFalse(sr.pid_alive(os.getpid(), "claude.exe"))
        self.assertFalse(sr.pid_alive(4_000_000, "claude.exe"))


class Http(Base):
    def setUp(self):
        super().setUp()
        self.write(A, BOOT - 60)
        self.server = open_recovery.make_dashboard_server(self.root / "journal", port=0, sessions=self.store)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]

    def req(self, method, path, body=None, **h):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request(method, path, body, {k.replace("_", "-"): v for k, v in h.items()})
        r = c.getresponse(); data = r.read().decode("utf-8"); c.close()
        return r.status, data

    def test_pages(self):
        self.assertIn("/api/sessions", self.req("GET", "/")[1])
        self.assertIn("/api/sessions", self.req("GET", "/?record=x")[1])

    def test_api_and_restore(self):
        self.assertEqual(json.loads(self.req("GET", "/api/sessions")[1])["sessions"][0]["id"], A)
        self.assertEqual(self.req("POST", f"/api/sessions/claude/{A}/restore", "{}", Content_Type="application/json")[0], 200)
        self.assertEqual(len(self.launched), 1)

    def test_options_is_not_a_cors_allow(self):
        status, _ = self.req("OPTIONS", f"/api/sessions/claude/{A}/restore")
        self.assertNotEqual(status, 200)
        self.assertEqual(self.launched, [])

    def test_other_sites_cannot_launch(self):
        p, j = f"/api/sessions/claude/{A}/restore", "application/json"
        self.assertEqual(self.req("POST", p, "{}", Content_Type=j, Origin="http://evil.test")[0], 403)
        self.assertEqual(self.req("POST", p, "{}", Content_Type=j, Host="evil.test")[0], 403)
        self.assertEqual(self.req("POST", p, "{}", Content_Type="text/plain")[0], 415)
        self.assertEqual(self.req("GET", "/api/sessions", Host="evil.test")[0], 403)
        self.assertEqual(self.launched, [])


if __name__ == "__main__":
    unittest.main()
