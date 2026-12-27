"""Token totals from made-up records. The real stores are never read."""
import gzip, json, os, sqlite3, sys, tempfile, unittest, unittest.mock
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if (ROOT / "staged").is_dir(): sys.path.insert(0, str(ROOT / "staged"))
import usage_totals as ut
AT = "2026-12-10T12:00:00Z"; MS = 1796904000000  # the same moment

class UsageTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.r = Path(t.name)
        self.db = self.r / "oc.db"; self.store = ut.UsageStore(self.r / "claude", self.db, self.r / "codex", self.r / "cline", self.r / "backup", self.r / "seen.json")
    def lines(self, path, rows, gz=False):
        path.parent.mkdir(parents=True, exist_ok=True); data = "".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in rows).encode()
        path.write_bytes(gzip.compress(data) if gz else data)
    def reply(self, mid="m1", out=10, model="claude-opus-5-6", at=AT, **u):
        return {"type": "assistant", "timestamp": at, "requestId": "r" + mid, "cwd": "C:\\work\\shop", "message": {"id": mid, "model": model, "content": "secret words", "usage": {"input_tokens": 100, "output_tokens": out, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 30, "cache_creation": {"ephemeral_5m_input_tokens": 10, "ephemeral_1h_input_tokens": 20}, **u}}}
    def month(self, tool, m="2026-12"): return {x["m"]: x["t"] for x in self.store.payload()["months"]}[m][tool]

    def test_claude_tokens_and_price(self):
        self.lines(self.r / "claude/projects/p/a.jsonl", [self.reply()]); x = self.month("claude")
        self.assertEqual((x["in"], x["read"], x["out"]), (130, 1000, 10))
        self.assertAlmostEqual(x["cost"], (100*4 + 10*5 + 20*8 + 1000*.2 + 10*20) / 1e6); self.assertEqual(list(x["proj"]), ["shop"])
    def test_a_reply_saved_on_many_lines_or_in_two_sessions_counts_once_at_its_largest(self):
        self.lines(self.r / "claude/projects/p/a.jsonl", [self.reply(out=1), self.reply(out=10)]); self.lines(self.r / "claude/projects/p/b.jsonl", [self.reply(out=3)])
        self.assertEqual(self.month("claude")["out"], 10)
    def test_a_deleted_session_still_counts_from_the_backup_but_a_present_one_not_twice(self):
        self.lines(self.r / "claude/projects/p/a.jsonl", [self.reply()]); self.lines(self.r / "backup/files/p/a.jsonl.gz", [self.reply()], gz=True); self.lines(self.r / "backup/files/p/gone.jsonl.gz", [self.reply("m2")], gz=True)
        self.assertEqual(self.month("claude")["out"], 20)
    def test_fast_mode_search_and_haiku_long_prompts(self):
        p = lambda m, **k: ut.price(m, {"input_tokens": 1000000, "output_tokens": 0, **k})
        self.assertAlmostEqual(p("claude-opus-5-6", speed="fast"), 8); self.assertAlmostEqual(p("claude-opus-5-6", server_tool_use={"web_search_requests": 100}), 5)
        self.assertAlmostEqual(p("claude-haiku-5-5"), .5); self.assertAlmostEqual(ut.price("claude-haiku-5-5", {"input_tokens": 1000}), .0001); self.assertAlmostEqual(p("claude-haiku-4-5-20251001"), 1)
    def test_an_unknown_model_has_no_price_instead_of_zero(self):
        self.lines(self.r / "claude/projects/p/a.jsonl", [self.reply(model="claude-new-9")]); x = self.month("claude")
        self.assertIsNone(x["cost"]); self.assertEqual(x["unpriced"], 1140); self.assertIsNone(x["models"]["new-9"][1])
    def test_opencode_uses_both_tables_once(self):
        d = sqlite3.connect(self.db); d.executescript("create table session_v2(id,directory);create table session_message(id,session_id,type,time_created,data,time_updated default 5);create table message(id,session_id,time_created,data,time_updated default 5);insert into session_v2 values('s','C:\\work\\api')")
        row = lambda **k: json.dumps({"role": "assistant", "modelID": "gpt", "cost": .5, "tokens": {"input": 5, "output": 2, "reasoning": 1, "cache": {"read": 7, "write": 1}}, **k})
        d.execute("insert into session_message values('a','s','assistant',?,?,5)", (MS, row())); d.execute("insert into session_message values('u','s','user',?,'{}',5)", (MS,)); d.execute("insert into session_message values('bad','s','assistant',?,'{',5)", (MS,))
        d.execute("insert into message values('a','s',?,?,5)", (MS, row())); d.execute("insert into message values('old','x',?,?,5)", (MS, row(path={"cwd": "C:\\work\\older"}))); d.commit(); d.close()
        x = self.month("opencode"); self.assertEqual((x["in"], x["read"], x["out"], x["cost"]), (12, 14, 6, 1.0)); self.assertEqual(set(x["proj"]), {"api", "older"})
    def test_codex_repeats_and_copied_history_count_once(self):
        e = lambda total, inp, cached, out, at=AT: {"timestamp": at, "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": total}, "last_token_usage": {"input_tokens": inp, "cached_input_tokens": cached, "output_tokens": out}}}}
        ctx = {"timestamp": AT, "type": "turn_context", "payload": {"model": "gpt-5.4", "cwd": "C:\\work\\audio"}}; none = {"timestamp": AT, "type": "event_msg", "payload": {"type": "token_count", "info": None}}
        rows = [ctx, none, e(100, 100, 40, 5), e(100, 100, 40, 5), e(150, 50, 10, 2, "2026-12-10T12:01:00Z")]; self.lines(self.r / "codex/sessions/2026/a.jsonl", rows); self.lines(self.r / "codex/archived_sessions/b.jsonl", rows)
        x = self.month("codex"); self.assertEqual((x["in"], x["read"], x["out"]), (100, 50, 7)); self.assertIsNone(x["cost"]); self.assertEqual(list(x["proj"]), ["audio"])
    def test_cline(self):
        f = self.r / "cline/data/sessions/1/1.messages.json"; self.lines(f, [{"messages": [{"id": "q", "role": "user"}, {"id": "a", "role": "assistant", "ts": MS, "modelInfo": {"id": "glm"}, "metrics": {"inputTokens": 50, "cacheReadTokens": 40, "outputTokens": 3, "cacheWriteTokens": 0}}]}]); self.lines(f.with_name("1.json"), [{"cwd": "C:\\work\\bot", "metadata": {"totalCost": .25}}])
        x = self.month("cline"); self.assertEqual((x["in"], x["read"], x["out"], x["cost"]), (10, 40, 3, .25)); self.assertEqual(list(x["proj"]), ["bot"])
    def test_quiet_months_are_listed_and_damage_is_reported_not_hidden(self):
        self.lines(self.r / "claude/projects/p/a.jsonl", ["{broken", "[]", '{"type":"assistant","message":{"usage":5}}', self.reply(at="2026-10-01T12:00:00Z"), self.reply("m2")]); self.db.write_text("not a database" * 100)
        p = self.store.payload(); self.assertEqual([x["m"] for x in p["months"]], ["2026-10", "2026-11", "2026-12"]); self.assertEqual(p["months"][1]["t"], {}); self.assertEqual([x["tool"] for x in p["problems"]], ["claude", "opencode"])
    def again(self): return ut.UsageStore(self.r / "claude", self.db, self.r / "codex", self.r / "cline", self.r / "backup", self.r / "seen.json")
    def test_a_restarted_app_reads_only_what_is_new(self):
        f = self.r / "claude/projects/p/a.jsonl"; self.lines(f, [self.reply()]); self.lines(f.with_name("b.jsonl"), [self.reply("m2")]); first = self.store.payload()["months"]
        read, real = [], ut.read_claude
        def spy(p): read.append(Path(p).name); return real(p)
        with unittest.mock.patch.object(ut, "read_claude", spy):
            self.store = self.again(); self.assertEqual((self.store.payload()["months"], read), (first, []))
            self.lines(f, [self.reply(), self.reply("m3")]); self.store = self.again(); self.assertEqual(self.month("claude")["out"], 30); self.assertEqual(read, ["a.jsonl"])
    def test_a_damaged_memory_is_ignored(self):
        self.lines(self.r / "claude/projects/p/a.jsonl", [self.reply()]); first = self.store.payload()["months"]
        for junk in ("{", "[]", '{"code":"x"}', json.dumps({"code": ut.CODE, "files": {str(self.r / "claude/projects/p/a.jsonl"): [1, 2]}})):
            (self.r / "seen.json").write_text(junk); self.assertEqual(self.again().payload()["months"], first)
    def test_opencode_reads_only_new_and_changed_records(self):
        d = sqlite3.connect(self.db); d.execute("create table session_message(id,session_id,type,time_created,data,time_updated)"); row = lambda n: json.dumps({"modelID": "g", "cost": 0, "tokens": {"input": n}})
        put = lambda i, n, at: (d.execute("delete from session_message where id=?", (i,)), d.execute("insert into session_message values(?,'s','assistant',?,?,?)", (i, MS, row(n), at)), d.commit())
        put("a", 1, 10); put("b", 2, 20); self.assertEqual(self.month("opencode")["in"], 3)
        d.execute("update session_message set data='{' where id='a'"); put("b", 20, 20); put("c", 300, 30); d.close()
        self.store = self.again(); self.assertEqual(self.month("opencode")["in"], 321)
    def test_no_words_are_remembered(self):
        self.lines(self.r / "claude/projects/p/a.jsonl", [self.reply()]); self.store.payload(); self.assertNotIn("secret words", (self.r / "seen.json").read_text())
    # Found in review, 27 December 2026
    def test_a_damaged_backup_file_does_not_take_the_page_down(self):
        self.lines(self.r / "claude/projects/p/a.jsonl", [self.reply()]); f = self.r / "backup/files/p/gone.jsonl.gz"; self.lines(f, [self.reply("m2")] * 50, gz=True); d = bytearray(f.read_bytes()); d[20:60] = b"\xff" * 40; f.write_bytes(d)
        p = self.store.payload(); self.assertEqual(p["months"][0]["t"]["claude"]["out"], 10); self.assertEqual((p["problems"][0]["tool"], p["problems"][0]["unread"]), ("claude", 1))
    def test_damaged_lines_and_records_are_reported_but_an_unfinished_last_line_is_not(self):
        f = self.r / "claude/projects/p/a.jsonl"; whole = json.dumps(self.reply("m2")); self.lines(f, [self.reply()]); f.write_text(f.read_text() + whole[:-20]); self.assertEqual(self.store.payload()["problems"], [])
        f.write_text(whole[:-20] + "\n" + json.dumps(self.reply()) + "\n"); self.assertEqual(self.store.payload()["problems"], [{"tool": "claude", "unread": 0, "files": 1, "skipped": 1}]); self.assertEqual(self.again().payload()["problems"][0]["skipped"], 1)
        d = sqlite3.connect(self.db); d.execute("create table session_message(id,session_id,type,time_created,data,time_updated)"); d.execute("insert into session_message values('a','s','assistant',1,'{',5)"); d.commit(); d.close()
        self.assertEqual([(x["tool"], x["skipped"]) for x in self.store.payload()["problems"]], [("claude", 1), ("opencode", 1)])
    def test_an_opencode_record_that_arrives_late_is_counted(self):
        d = sqlite3.connect(self.db); d.execute("create table session_message(id,session_id,type,time_created,data,time_updated)"); put = lambda i, n, at: (d.execute("insert into session_message values(?,'s','assistant',?,?,?)", (i, MS, json.dumps({"modelID": "g", "tokens": {"input": n}}), at)), d.commit())
        put("a", 1, 9_000_000); self.month("opencode"); put("b", 100, 8_999_000); d.close(); self.assertEqual(self.month("opencode")["in"], 101)
    def test_an_opencode_record_that_was_repaired_or_deleted_is_no_longer_damaged(self):
        d = sqlite3.connect(self.db); d.execute("create table session_message(id,session_id,type,time_created,data,time_updated)"); d.executemany("insert into session_message values(?,'s','assistant',1,?,?)", [("a", "{", 5), ("b", "{", 5), ("c", "{}", 9_000_000)]); d.commit()
        self.assertEqual(self.store.payload()["problems"][0]["skipped"], 2); d.execute("update session_message set data='{}' where id='a'"); d.commit(); self.assertEqual(self.store.payload()["problems"][0]["skipped"], 1)
        d.execute("delete from session_message where id='b'"); d.commit(); d.close(); self.assertEqual(self.again().payload()["problems"], [])
    def test_a_cost_saved_as_text_does_not_take_the_page_down(self):
        f = self.r / "cline/data/sessions/1/1.messages.json"; self.lines(f, [{"messages": [{"id": "a", "ts": MS, "metrics": {"inputTokens": 5}}]}]); self.lines(f.with_name("1.json"), [{"metadata": {"totalCost": "0.5"}}]); self.assertIsNone(self.month("cline")["cost"])
    def test_a_line_cut_off_early_is_reported(self):
        self.lines(self.r / "claude/projects/p/a.jsonl", ['{"type":"assis', self.reply()]); self.assertEqual(self.store.payload()["problems"][0]["skipped"], 1)
    def test_replies_without_ids_are_separate(self):
        rows = [self.reply() for _ in range(3)]
        for x in rows: x["message"]["id"] = x["requestId"] = None
        self.lines(self.r / "claude/projects/p/a.jsonl", rows); self.assertEqual(self.month("claude")["out"], 30)
    def test_nothing_installed(self): self.assertEqual((self.store.payload()["months"], self.store.payload()["problems"]), ([], []))
    def test_no_words_from_a_session_leave(self):
        self.lines(self.r / "claude/projects/p/a.jsonl", [self.reply()]); self.assertNotIn("secret words", json.dumps(self.store.payload()))
    def test_new_lines_are_counted_on_the_next_read(self):
        f = self.r / "claude/projects/p/a.jsonl"; self.lines(f, [self.reply()]); self.month("claude"); self.lines(f, [self.reply(), self.reply("m2")]); self.assertEqual(self.month("claude")["out"], 20)

if __name__ == "__main__": unittest.main()
