import datetime, gzip, json, sqlite3, sys, tempfile, time, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT / "staged" if (ROOT / "staged").exists() else ROOT))
import insights as I
DAY = 86400; NOW = datetime.datetime(2026, 12, 27, 12).timestamp()
iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat().replace("+00:00", "Z")

class InsightTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.r = Path(t.name); self.db = self.r / "o.db"; self.store = self.again()
    def again(self): return I.InsightStore(self.r / "claude", self.db, self.r / "backup", self.r / "seen.json", self.r / "rules.json")
    def lines(self, rel, rows, gz=False):
        f = self.r / rel; f.parent.mkdir(parents=True, exist_ok=True); h = (gzip.open if gz else open)(f, "wt", encoding="utf-8"); h.write("".join((r if isinstance(r, str) else json.dumps(r, separators=(",", ":"))) + "\n" for r in rows)); h.close()
    def use(self, i, name="Edit", t=NOW): return {"type": "assistant", "timestamp": iso(t), "message": {"content": [{"type": "tool_use", "id": i, "name": name}]}}
    def res(self, i, text, bad=True, t=NOW): return {"type": "user", "uuid": "r" + i, "timestamp": iso(t), "message": {"content": [{"type": "tool_result", "tool_use_id": i, "is_error": bad, "content": text}]}}
    def say(self, i, text, sid="s", t=NOW, **k): return {"type": "user", "uuid": i, "sessionId": sid, "timestamp": iso(t), "message": {"content": text}, **k}
    def oc(self, rows):
        d = sqlite3.connect(self.db); d.execute("create table if not exists session_v2(id,parent_id)"); d.execute("create table if not exists session_message(id,session_id,type,time_created,time_updated,data)")
        d.executemany("insert into session_message values(?,?,?,?,?,?)", rows); d.commit(); d.close()
    def kinds(self): return {k["name"]: k["all"] for k in self.store.failures()["kinds"]}

    def test_failures_are_sorted_and_counted_once(self):
        rows = [self.use("1"), self.res("1", "String to replace not found in file"), self.use("2", "Bash"), self.res("2", "Exit code 1 boom"), self.use("3"), self.res("3", "fine", False), self.use("4", "X"), self.res("4", [{"type": "text", "text": "weird"}])]
        self.lines("claude/projects/p/a.jsonl", rows); self.lines("claude/projects/p/b.jsonl", rows)  # a continued session repeats them
        f = self.store.failures(); self.assertEqual(sum(f["calls"]), 4); self.assertEqual(self.kinds(), {"Text to replace not found": 1, "Command failed": 1, "Other tool failed": 1})
    def test_opencode_actions_and_changes(self):
        tool = lambda s, e=None: json.dumps({"content": [{"type": "text"}, {"type": "tool", "name": "webfetch", "state": {"status": s, "error": e}}]})
        ms = int(NOW * 1000); self.oc([("a", "s", "assistant", ms, 5, tool("running"))]); self.assertEqual(self.kinds(), {})
        d = sqlite3.connect(self.db); d.execute("update session_message set data=?, time_updated=6", (tool("error", {"message": "bad gateway"}),)); d.commit(); d.close(); self.assertEqual(self.kinds(), {"Web page did not load": 1}); self.assertEqual(sum(self.store.failures()["calls"]), 1)
    def test_quiet_months_have_a_place(self):
        self.lines("claude/projects/p/a.jsonl", [self.use("1", t=NOW - 62 * DAY), self.use("2")]); f = self.store.failures(); self.assertEqual((f["months"], f["calls"]), (["2026-10", "2026-11", "2026-12"], [1, 0, 1]))
    def said(self, text="Carry on", n=3, start=0, back=30):
        return [self.say(f"{len(text)}-{i}", text + "." * (i % 2), f"s{i}", NOW - (back - i) * DAY) for i in range(start, start + n)]
    def test_only_what_you_typed_in_several_sessions_counts(self):
        self.lines("claude/projects/p/a.jsonl", self.said() + [self.say(f"x{i}", "same session") for i in range(9)] + [self.say(f"m{i}", "meta", f"s{i}", isMeta=True) for i in range(5)] + [self.say(f"t{i}", "<command>x</command>", f"s{i}") for i in range(5)] + [self.say(f"l{i}", "long " * 50, f"s{i}") for i in range(5)])
        self.lines("claude/projects/p/s/subagents/a.jsonl", [self.say(f"h{i}", "helper", f"s{i}") for i in range(5)])
        p = self.store.patterns(NOW); self.assertEqual([(x["text"].rstrip("."), x["n"], x["sessions"]) for x in p["items"]], [("Carry on", 3, 3)]); self.assertEqual(p["messages"], 17)
    def test_opencode_helpers_do_not_count(self):
        self.oc([(f"m{i}", f"s{i}", "user", int(NOW * 1000), 5, json.dumps({"text": "go"})) for i in range(3)] + [(f"h{i}", f"h{i}", "user", int(NOW * 1000), 5, json.dumps({"text": "helper"})) for i in range(3)])
        d = sqlite3.connect(self.db); d.executemany("insert into session_v2 values(?,'s0')", [(f"h{i}",) for i in range(3)]); d.commit(); d.close(); self.assertEqual([x["text"] for x in self.store.patterns(NOW)["items"]], ["go"])
    def test_wording_is_never_written_down_but_found_again(self):
        self.lines("claude/projects/p/a.jsonl", self.said("Secret words")); self.oc([(f"m{i}", f"s{i}", "user", int(NOW * 1000), 5, json.dumps({"text": "other words"})) for i in range(3)])
        first = self.store.patterns(NOW); kept = (self.r / "seen.json").read_text(); self.assertNotIn("ecret", kept); self.assertNotIn("other words", kept)
        self.store = self.again(); again = self.store.patterns(NOW); self.assertEqual(sorted(x["text"].rstrip(".") for x in again["items"]), ["Secret words", "other words"]); self.assertEqual(first, again)
    def test_before_and_after_a_rule(self):
        self.lines("claude/projects/p/a.jsonl", self.said(n=14, back=28) + self.said(n=2, start=20, back=28)); i = self.store.patterns(NOW)["items"][0]; self.assertAlmostEqual(i["week"], 4); self.assertIsNone(i["rule"])
        self.assertEqual(self.store.set_rule(i["id"], "2026-12-13")[0], 200); i = self.again().patterns(NOW)["items"][0]; start = datetime.datetime(2026, 12, 13).timestamp()
        self.assertAlmostEqual(i["before"], 14 / ((start - (NOW - 28 * DAY)) / 7 / DAY)); self.assertAlmostEqual(i["after"], 2 / ((NOW - start) / 7 / DAY)); self.assertEqual(i["since"], 2)
        self.store.set_rule(i["id"], "2026-12-25"); self.assertIsNone(self.store.patterns(NOW)["items"][0]["after"])
        self.store.set_rule(i["id"], None); self.assertIsNone(self.store.patterns(NOW)["items"][0]["rule"])
    def test_bad_dates_and_a_damaged_rules_file(self):
        for d in ("2999-01-01", "x", "2026-13-01", 5, "1999-01-01", "20261213"): self.assertEqual(self.store.set_rule("a", d)[0], 400)
        for junk in ("torn{", "[]"):
            (self.r / "rules.json").write_text(junk); self.assertEqual(self.store.set_rule("a", "2026-12-01")[0], 500); self.assertEqual((self.r / "rules.json").read_text(), junk); self.assertEqual(self.store.patterns(NOW)["problems"][-1]["tool"], "rules")
    def test_damage_is_reported(self):
        self.lines("claude/projects/p/a.jsonl", ['{"type":"user","mess', self.use("1")]); f = self.r / "backup/files/p/gone.jsonl.gz"; self.lines("backup/files/p/gone.jsonl.gz", [self.use("2")] * 50, gz=True); f.write_bytes(f.read_bytes()[:-12])
        self.oc([("a", "s", "user", 1, 5, "{")]); f = self.store.failures(); self.assertEqual(sum(f["calls"]), 1); self.assertEqual([(p["tool"], p["unread"], p["skipped"]) for p in f["problems"]], [("claude", 1, 1), ("opencode", 0, 1)])
    def test_request_logs_are_not_conversation(self):
        self.lines("claude/projects/p/a.jsonl", [self.use("1"), {"type": "api-request-blob", "message": {"content": [{"type": "tool_use", "id": "9", "name": "X"}]}}]); f = self.store.failures(); self.assertEqual((sum(f["calls"]), f["problems"]), (1, []))
    # Found in review, 27 December 2026
    def old_tables(self, *parts):
        d = sqlite3.connect(self.db); d.execute("create table message(id,session_id,data)"); d.execute("create table part(id,message_id,session_id,time_created,data)"); d.execute("insert into message values('m','s','{\"role\":\"user\"}')"); d.executemany("insert into part values(?,'m','s',?,?)", [(i, int(NOW * 1000), x) for i, x in parts]); d.commit(); d.close()
    def test_damage_in_the_old_tables_stays_reported_until_it_is_repaired(self):
        self.oc([]); self.old_tables(("p1", "{"), ("p2", '{"type":"tool","tool":"x","state":{"status":"error","error":"?"}}')); skipped = lambda: [p["skipped"] for p in self.store.failures()["problems"]]
        self.assertEqual(skipped(), [1]); self.oc([("n", "s", "user", 1, 9_000_000, '{"text":"hi"}')]); self.assertEqual(skipped(), [1]); self.assertEqual(self.kinds(), {"Other tool failed": 1})
        d = sqlite3.connect(self.db); d.execute("update part set data='{\"type\":\"tool\",\"tool\":\"x\"}' where id='p1'"); d.commit(); d.close(); self.assertEqual(skipped(), []); self.assertEqual(sum(self.store.failures()["calls"]), 2)
    def test_late_and_repaired_records_are_counted(self):
        tool = '{"content":[{"type":"tool","name":"x"}]}'; ms = int(NOW * 1000); count = lambda: sum(self.store.failures()["calls"])
        self.oc([("a", "s", "assistant", ms, 9_000_000, tool), ("b", "s", "assistant", ms, 5, '{"tool"')]); self.assertEqual(count(), 1); self.oc([("c", "s", "assistant", ms, 8_999_000, tool)]); self.assertEqual(count(), 2)
        d = sqlite3.connect(self.db); d.execute("update session_message set data=? where id='b'", (tool,)); d.commit(); d.close(); self.assertEqual(count(), 3); self.assertEqual(self.store.failures()["problems"], [])
    def test_a_rules_file_with_one_bad_entry_is_not_written_over(self):
        for v in ("1 Dec 2026", "2026-13-01", 5):
            text = json.dumps({"a" * 16: "2026-12-01", "b" * 16: v}); (self.r / "rules.json").write_text(text); self.assertEqual(self.store.set_rule("c" * 16, "2026-12-02")[0], 500); self.assertEqual((self.r / "rules.json").read_text(), text)
            self.lines("claude/projects/p/a.jsonl", self.said()); p = self.store.patterns(NOW); self.assertEqual((len(p["items"]), p["problems"][-1]["tool"]), (1, "rules"))
    def test_rules_saved_at_the_same_time_are_all_kept(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(8) as pool: self.assertEqual({r[0] for r in pool.map(lambda i: self.store.set_rule(f"{i:016x}", "2026-12-01"), range(40))}, {200})
        self.assertEqual(len(self.store.read_rules()), 40)
    def test_side_chains_and_interruption_notes_are_not_yours(self):
        self.lines("claude/projects/p/a.jsonl", [self.say(f"c{i}", "side", f"s{i}", isSidechain=True) for i in range(4)] + [self.say(f"i{i}", x, f"s{i}") for i, x in enumerate(["[Request interrupted by user]"] * 4 + ["[Request interrupted by user for tool use]"] * 4)]); p = self.store.patterns(NOW); self.assertEqual((p["items"], p["messages"]), ([], 0))
    def test_a_wording_with_a_rule_stays_on_the_page(self):
        self.lines("claude/projects/p/a.jsonl", [self.say(f"{w}-{i}", f"wording {w}", f"s{i}") for w in range(25) for i in range(3 if w == 24 else 4)]); mark = I.mark_of("wording 24"); self.assertEqual(self.store.patterns(NOW)["more"], 5); self.store.set_rule(mark, "2026-12-01"); p = self.store.patterns(NOW); self.assertEqual((len(p["items"]), p["more"], p["items"][-1]["id"]), (21, 4, mark))
    def test_editing_an_unread_file_has_its_own_kind(self):
        self.lines("claude/projects/p/a.jsonl", [self.use("1"), self.res("1", "File has not been read yet. Read it first before writing to it.")]); self.assertEqual(self.kinds(), {"File not read first": 1})
    def test_every_kind_has_an_explanation(self):
        page = (Path(I.__file__).parent / "variants/insights.html").read_text(encoding="utf-8"); help_ = page[page.index("var HELP = {"):page.index("function failuresHtml")]
        for kind in {k for k, _ in I.KINDS if k not in I.VAGUE} | set(I.BY_TOOL.values()) | {"Other tool failed"}: self.assertIn(f'"{kind}": [', help_)
    def test_nothing_installed(self): self.assertEqual(self.store.failures()["kinds"], []); self.assertEqual(self.store.patterns()["items"], [])
if __name__ == "__main__": unittest.main()
