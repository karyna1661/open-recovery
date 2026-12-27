"""Daily copy of the Claude Code sessions. Only made-up files in a temporary folder."""
import gzip, json, os, sys, tempfile, unittest, unittest.mock
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if (ROOT / "staged").is_dir(): sys.path.insert(0, str(ROOT / "staged"))
import session_backup as sb

class BackupTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.r = Path(t.name)
        self.src, self.dst = self.r / "projects", self.r / "copy"; self.put("p/a.jsonl", b"one\n"); self.put("p/s/tool-results/b.txt", b"two")
    def put(self, rel, data):
        f = self.src / rel; f.parent.mkdir(parents=True, exist_ok=True); f.write_bytes(data); return f
    def run_(self, **k): return sb.backup(self.src, self.dst, **k)
    def saved(self, rel): return gzip.decompress((self.dst / "files" / (rel + ".gz")).read_bytes())

    def test_copies_everything_and_restores_it(self):
        s = self.run_(); self.assertEqual((s["result"], s["files"], s["copied"]), ("VERIFIED", 2, 2))
        out = self.r / "out"; self.assertEqual(sb.restore(self.dst, out), (2, []))
        self.assertEqual((out / "p/a.jsonl").read_bytes(), b"one\n"); self.assertEqual((out / "p/s/tool-results/b.txt").read_bytes(), b"two")
    def test_unchanged_files_are_not_copied_again(self):
        self.run_(); s = self.run_(); self.assertEqual((s["copied"], s["unchanged"]), (0, 2))
    def test_a_deleted_session_stays_in_the_copy(self):
        self.run_(); (self.src / "p/a.jsonl").unlink(); s = self.run_()
        self.assertEqual(s["result"], "VERIFIED"); self.assertEqual(self.saved("p/a.jsonl"), b"one\n"); self.assertEqual(s["only_in_backup"], 1)
    def test_a_longer_session_replaces_its_copy(self):
        self.run_(); self.put("p/a.jsonl", b"one\nmore\n"); self.run_()
        self.assertEqual(self.saved("p/a.jsonl"), b"one\nmore\n"); self.assertEqual(len(list((self.dst / "files/p").glob("a.jsonl*"))), 1)
    def test_a_shortened_or_rewritten_session_keeps_the_old_copy_too(self):
        for new in (b"o", b"", b"completely different\n"):
            self.put("p/a.jsonl", b"one\n"); self.run_(); self.put("p/a.jsonl", new); self.run_()
            self.assertEqual(self.saved("p/a.jsonl"), new)
            self.assertIn(b"one\n", [gzip.decompress(f.read_bytes()) for f in (self.dst / "older/p").glob("a.jsonl.*.gz")])
    def test_a_damaged_copy_is_made_again(self):
        self.run_(); (self.dst / "files/p/a.jsonl.gz").write_bytes(b"broken"); s = self.run_()
        self.assertEqual(s["copied"], 1); self.assertEqual(self.saved("p/a.jsonl"), b"one\n")
    def test_a_lost_or_broken_list_does_not_lose_a_copy(self):
        self.run_(); (self.dst / "list.json").write_text("{"); self.put("p/a.jsonl", b"new\n"); s = self.run_()
        self.assertEqual(s["result"], "VERIFIED"); self.assertIn(b"one\n", [gzip.decompress(f.read_bytes()) for f in (self.dst / "older/p").glob("a.jsonl.*.gz")])
    def test_one_unreadable_file_fails_the_run_but_not_the_others(self):
        def opener(p, *a):
            if str(p).endswith("a.jsonl"): raise PermissionError("in use")
            return open(p, *a)
        s = self.run_(opener=opener); self.assertEqual(s["result"], "FAILED"); self.assertEqual(s["copied"], 1); self.assertIn("a.jsonl", s["errors"][0])
    def test_missing_or_empty_source_is_a_failure(self):
        self.assertEqual(sb.backup(self.r / "nowhere", self.dst)["result"], "FAILED")
        (self.r / "empty").mkdir(); self.assertEqual(sb.backup(self.r / "empty", self.dst)["result"], "FAILED")
    def test_a_nearly_full_disk_stops_before_writing(self):
        s = self.run_(free=lambda p: 100); self.assertEqual(s["result"], "FAILED"); self.assertFalse(list(self.dst.rglob("*.gz")))
    def test_restore_never_writes_over_files(self):
        self.run_(); out = self.r / "out"; out.mkdir(); (out / "x").write_text("mine")
        with self.assertRaises(SystemExit): sb.restore(self.dst, out)
        self.assertEqual((out / "x").read_text(), "mine")
    def test_very_long_paths(self):
        rel = "p/" + "d" * 100 + "/" + "e" * 100 + "/" + "f" * 100 + ".txt"; f = Path(sb.long(self.src / rel)); f.parent.mkdir(parents=True); f.write_bytes(b"x")
        self.assertEqual(self.run_()["result"], "VERIFIED"); self.assertEqual(sb.restore(self.dst, self.r / "out"), (3, []))
        import shutil; shutil.rmtree(sb.long(self.src)); shutil.rmtree(sb.long(self.dst)); shutil.rmtree(sb.long(self.r / "out"))

    # Found in review, 27 December 2026
    def spoil(self, rel):  # same size, broken inside
        f = self.dst / "files" / (rel + ".gz"); d = bytearray(f.read_bytes()); d[len(d) // 2] ^= 255; d[-6] ^= 255; f.write_bytes(d)
    def test_same_size_damage_is_found_and_repaired(self):
        self.run_(); self.spoil("p/a.jsonl"); s = self.run_(); self.assertEqual((s["result"], s["copied"]), ("VERIFIED", 1)); self.assertEqual(self.saved("p/a.jsonl"), b"one\n")
    def test_a_lost_or_damaged_only_copy_is_never_verified(self):
        self.run_(); (self.src / "p/a.jsonl").unlink(); self.spoil("p/a.jsonl"); s = self.run_(); self.assertEqual(s["result"], "FAILED"); self.assertIn("a.jsonl", s["errors"][0])
        (self.dst / "files/p/a.jsonl.gz").unlink(); s = self.run_(); self.assertEqual(s["result"], "FAILED"); self.assertIn("a.jsonl", s["errors"][0])
    def test_file_names_that_look_like_ours_are_restored(self):
        names = ["p/notes.old", "p/a.jsonl.20261227-120000-000001", "p/x.gz", "p/x", "p/y.new", "p/z.damaged"]
        for n in names: self.put(n, n.encode())
        self.assertEqual(self.run_()["result"], "VERIFIED"); out = self.r / "out"; self.assertEqual(sb.restore(self.dst, out), (8, []))
        for n in names: self.assertEqual((out / n).read_bytes(), n.encode())
    def test_one_damaged_copy_does_not_stop_a_restore(self):
        self.put("p/c.txt", b"three"); self.run_(); f = self.dst / "files/p/a.jsonl.gz"; f.write_bytes(f.read_bytes()[:-9]); (self.dst / "files/p/c.txt.gz").unlink(); out = self.r / "out"
        n, bad = sb.restore(self.dst, out); self.assertEqual((n, len(bad)), (1, 2)); self.assertFalse((out / "p/a.jsonl").exists()); self.assertEqual([f for f in out.rglob("*") if f.is_file()], [out / "p/s/tool-results/b.txt"])
    def test_a_stop_at_any_rename_never_hides_a_session(self):
        real = os.replace
        for stop in range(1, 9):
            with self.subTest(stop=stop):
                import shutil; shutil.rmtree(self.dst, ignore_errors=True); self.put("p/a.jsonl", b"one\n"); self.run_(); self.put("p/a.jsonl", b"rewritten\n"); n = [0]
                def dies(a, b):
                    n[0] += 1
                    if n[0] == stop: raise KeyboardInterrupt
                    real(a, b)
                with unittest.mock.patch("os.replace", dies):
                    try: self.run_()
                    except KeyboardInterrupt: pass
                (self.src / "p/a.jsonl").unlink(); s = self.run_(); self.assertEqual(s["result"], "VERIFIED"); self.assertIn(self.saved("p/a.jsonl"), (b"one\n", b"rewritten\n"))

    # Found in review, round 2
    def test_an_only_copy_that_changed_is_failed_every_day_and_named_by_restore(self):
        for junk in (b"", gzip.compress(b"other"), b"\0" * 60):
            with self.subTest(junk=junk[:4]):
                self.put("p/a.jsonl", b"one\n"); self.run_(); (self.src / "p/a.jsonl").unlink(); (self.dst / "files/p/a.jsonl.gz").write_bytes(junk)
                for _ in range(2): s = self.run_(); self.assertEqual(s["result"], "FAILED"); self.assertIn("a.jsonl", s["errors"][0])
                import shutil; shutil.rmtree(self.r / "out", ignore_errors=True); n, bad = sb.restore(self.dst, self.r / "out"); self.assertEqual((n, len(bad)), (1, 1)); self.assertIn("a.jsonl", bad[0]); self.assertFalse((self.r / "out/p/a.jsonl").exists())
    def test_older_copies_are_checked_too(self):
        self.run_(); self.put("p/a.jsonl", b"rewritten"); self.run_(); old = next((self.dst / "older/p").glob("*.gz")); good = old.read_bytes()
        for spoil in (lambda: old.write_bytes(gzip.compress(b"x")), lambda: old.unlink()):
            spoil(); s = self.run_(); self.assertEqual(s["result"], "FAILED"); self.assertIn("older", s["errors"][0]); old.write_bytes(good); self.assertEqual(self.run_()["result"], "VERIFIED")
    def test_a_copy_written_wrong_is_not_saved_and_the_old_one_stays(self):
        self.run_(); self.put("p/a.jsonl", b"one\nmore\n"); real = gzip.GzipFile
        class Wrong(real):
            def write(self, d): return super().write(bytes(d).upper())
        with unittest.mock.patch.object(gzip, "GzipFile", Wrong): s = self.run_()
        self.assertEqual(s["result"], "FAILED"); self.assertIn("did not match", s["errors"][0]); self.assertEqual(self.saved("p/a.jsonl"), b"one\n")
    def test_new_capitals_in_a_name_are_the_same_file(self):
        self.run_(); os.rename(self.src / "p/a.jsonl", self.src / "p/A.jsonl"); s = self.run_(); self.assertEqual((s["result"], s["only_in_backup"]), ("VERIFIED", 0)); self.assertEqual(sb.restore(self.dst, self.r / "out"), (2, []))

if __name__ == "__main__": unittest.main()
