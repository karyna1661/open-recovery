#!/usr/bin/env python3
"""Dashboard API tests: real journal files in, JSON out.

Run: python tests/test_dashboard.py
Exit code 0 only if every test passes.
"""

import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if (ROOT / "staged").is_dir():  # the next version, tested before it goes live
    sys.path.insert(0, str(ROOT / "staged"))

import open_recovery as orec  # noqa: E402

MOCK_ID = "rec_20261130T090411_9d3e77"  # prototype-only record; must never appear


def make_intent(op_id, operation, started, **over):
    intent = {
        "schema": orec.SCHEMA,
        "operation_id": op_id,
        "operation": operation,
        "idempotency_key": over.pop("idempotency_key", "auto_test"),
        "idempotency_key_source": over.pop("idempotency_key_source", "auto"),
        "command": ["python", "-c", "pass"],
        "command_display": "python -c pass",
        "cwd": str(ROOT),
        "verify_command": None,
        "verify_cwd": str(ROOT),
        "verify_timeout": 120,
        "timeout": 0,
        "host": "TESTHOST",
        "pid": 4242,
        "started_at": started,
        "wrapper_version": orec.VERSION,
    }
    intent.update(over)
    return intent


def make_receipt(op_id, started, finished, **over):
    receipt = {
        "schema": orec.SCHEMA,
        "operation_id": op_id,
        "kind": "exit",
        "exit_code": 0,
        "duration_ms": 10,
        "stdout_tail": "",
        "stderr_tail": "",
        "truncated": False,
        "command": ["python", "-c", "pass"],
        "command_display": "python -c pass",
        "cwd": str(ROOT),
        "started_at": started,
        "finished_at": finished,
    }
    receipt.update(over)
    return receipt


def write_op(journal, intent, receipt=None, verify=None, with_result=True):
    directory = orec.op_dir(journal, intent["operation_id"])
    orec.write_json(directory / "intent.json", intent)
    if receipt is not None:
        orec.write_json(directory / "receipt.json", receipt)
    if verify is not None:
        orec.write_json(directory / "verify.json", verify)
    if with_result:
        result = orec.decide(intent, receipt, verify)
        result.update(
            {
                "schema": orec.SCHEMA,
                "operation_id": intent["operation_id"],
                "operation": intent.get("operation"),
            }
        )
        orec.write_json(directory / "result.json", result)
    return directory


class DashboardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.journal = Path(cls.tmp.name) / "journal"
        cls.journal.mkdir(parents=True)

        verifier = Path(cls.tmp.name) / "verify_ok.py"
        verifier.write_text("import sys; sys.exit(0)\n", encoding="utf-8")

        # 1. spawn_error -> NOT_APPLIED / high / safe
        write_op(
            cls.journal,
            make_intent("rec_spawn_1", "write", "2026-11-30T19:00:00.000Z"),
            make_receipt(
                "rec_spawn_1",
                "2026-11-30T19:00:00.000Z",
                "2026-11-30T19:00:00.005Z",
                kind="spawn_error",
                error="[WinError 5] Access is denied",
                exit_code=None,
                duration_ms=1,
            ),
        )
        # 2. failed exit, no verifier -> UNKNOWN / blocked
        write_op(
            cls.journal,
            make_intent("rec_blocked_1", "charge card", "2026-11-30T19:01:00.000Z"),
            make_receipt(
                "rec_blocked_1",
                "2026-11-30T19:01:00.000Z",
                "2026-11-30T19:01:00.010Z",
                kind="failed",
                exit_code=3,
            ),
        )
        # 3. clean exit + verifier applied -> APPLIED / high / not_required
        write_op(
            cls.journal,
            make_intent("rec_verified_1", "write ledger", "2026-11-30T19:02:00.000Z"),
            make_receipt(
                "rec_verified_1",
                "2026-11-30T19:02:00.000Z",
                "2026-11-30T19:02:00.020Z",
            ),
            verify={
                "schema": orec.SCHEMA,
                "operation_id": "rec_verified_1",
                "command": "python verify.py",
                "cwd": str(ROOT),
                "state": "applied",
                "exit_code": 0,
                "timed_out": False,
                "duration_ms": 42,
                "observed_at": "2026-11-30T19:02:00.100Z",
                "stdout": "",
                "stderr": "",
                "evidence": "ledger row 1",
                "journal": str(cls.journal),
            },
        )
        # 4. intent only (crash after intent) -> UNKNOWN / blocked, no receipt
        write_op(
            cls.journal,
            make_intent("rec_intent_only", "post webhook", "2026-11-30T19:03:00.000Z"),
            receipt=None,
            with_result=False,
        )
        # 5. blocked now, verifier (applied) recorded -> recover flips it
        write_op(
            cls.journal,
            make_intent(
                "rec_recoverable",
                "submit refund",
                "2026-11-30T19:04:00.000Z",
                verify_command=f'"{sys.executable}" "{verifier}"',
                verify_cwd=cls.tmp.name,
            ),
            make_receipt(
                "rec_recoverable",
                "2026-11-30T19:04:00.000Z",
                "2026-11-30T19:04:00.010Z",
                kind="failed",
                exit_code=3,
            ),
        )

        # 6. garbage enums in a stored result -> normalized at the API boundary
        xss_dir = write_op(
            cls.journal,
            make_intent("rec_xss_1", "post note", "2026-11-30T19:00:30.000Z"),
            make_receipt(
                "rec_xss_1",
                "2026-11-30T19:00:30.000Z",
                "2026-11-30T19:00:30.010Z",
            ),
        )
        orec.write_json(
            xss_dir / "result.json",
            {
                "schema": orec.SCHEMA,
                "operation_id": "rec_xss_1",
                "operation": "post note",
                "state": "<script>alert(1)</script>",
                "stage": "completed_unverified",
                "confidence": "<img src=x onerror=alert(1)>",
                "replay": "<b>safe</b>",
                "reasons": ["clean exit is a claim, not proof"],
                "evidence": [],
                "decided_at": "2026-11-30T19:00:30.020Z",
            },
        )

        cls.server = orec.make_dashboard_server(cls.journal, "127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=body)
        resp = conn.getresponse()
        data = resp.read()
        headers = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, headers, data

    def get_json(self, path):
        status, _headers, data = self.request("GET", path)
        return status, json.loads(data.decode("utf-8"))

    def test_records_newest_first_and_no_mock_ids(self):
        status, payload = self.get_json("/api/records")
        self.assertEqual(status, 200)
        records = payload["records"]
        ids = [r["id"] for r in records]
        self.assertNotIn(MOCK_ID, ids)
        self.assertEqual(ids[0], "rec_recoverable")
        self.assertEqual(ids[-1], "rec_spawn_1")

    def test_record_states(self):
        _status, payload = self.get_json("/api/records")
        by_id = {r["id"]: r for r in payload["records"]}

        spawn = by_id["rec_spawn_1"]
        self.assertEqual(spawn["state"], "not_applied")
        self.assertEqual(spawn["confidence"], "high")
        self.assertEqual(spawn["replay"], "safe")
        self.assertEqual(spawn["stage"], "spawn_failed")
        self.assertEqual(spawn["receiptKind"], "spawn_error")
        self.assertEqual(spawn["receiptNote"], "[WinError 5] Access is denied")

        blocked = by_id["rec_blocked_1"]
        self.assertEqual(blocked["state"], "unknown")
        self.assertEqual(blocked["confidence"], "low")
        self.assertEqual(blocked["replay"], "blocked")
        self.assertIn("verify: not recorded", blocked["evidence"])

        verified = by_id["rec_verified_1"]
        self.assertEqual(verified["state"], "applied")
        self.assertEqual(verified["replay"], "not_required")
        self.assertEqual(verified["verify"]["evidence"], "ledger row 1")

        intent_only = by_id["rec_intent_only"]
        self.assertEqual(intent_only["state"], "unknown")
        self.assertEqual(intent_only["replay"], "blocked")
        self.assertIsNone(intent_only["receiptKind"])
        self.assertTrue(intent_only["evidence"][0].startswith("receipt: missing"))

    def test_dashboard_page_and_fonts(self):
        # The records page was taken out on 27 December 2026. Its API and the command line stay.
        for path in ("/records", "/dashboard.html", "/variants/variant-d.html", "/variants/variant-e.html"):
            self.assertEqual(self.request("GET", path)[0], 404, path)
        status, _headers, data = self.request("GET", "/fonts/inter-latin-var.woff2")
        self.assertEqual((status, data[:4]), (200, b"wOF2"))

    def test_path_traversal_404(self):
        status, _headers, _data = self.request("GET", "/fonts/../open_recovery.py")
        self.assertEqual(status, 404)

    def test_variant_traversal_404(self):
        status, _headers, _data = self.request("GET", "/variants/../open_recovery.py")
        self.assertEqual(status, 404)

    def test_unknown_record_404(self):
        status, payload = self.get_json("/api/records/nope")
        self.assertEqual(status, 404)
        self.assertIn("error", payload)

    def test_full_record_has_intent(self):
        status, payload = self.get_json("/api/records/rec_spawn_1")
        self.assertEqual(status, 200)
        self.assertEqual(payload["intent"]["operation_id"], "rec_spawn_1")
        self.assertEqual(payload["result"]["state"], "not_applied")

    def test_recover_runs_recorded_verifier(self):
        _status, payload = self.get_json("/api/records/rec_recoverable")
        self.assertEqual(payload["result"]["state"], "unknown")
        self.assertEqual(payload["result"]["replay"], "blocked")

        conn_status, _h, data = self.request(
            "POST", "/api/records/rec_recoverable/recover"
        )
        self.assertEqual(conn_status, 200)
        record = json.loads(data.decode("utf-8"))["record"]
        self.assertEqual(record["state"], "applied")
        self.assertEqual(record["replay"], "not_required")

        result_path = orec.op_dir(self.journal, "rec_recoverable") / "result.json"
        saved = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["state"], "applied")

        status, _headers, _data = self.request("POST", "/api/records/nope/recover")
        self.assertEqual(status, 404)

    def test_recover_on_applied_is_409(self):
        status, _headers, data = self.request(
            "POST", "/api/records/rec_verified_1/recover"
        )
        self.assertEqual(status, 409)
        payload = json.loads(data.decode("utf-8"))
        self.assertIn("blocked", payload["error"])
        self.assertEqual(payload["record"]["state"], "applied")

    def test_enum_payloads_normalized(self):
        _status, payload = self.get_json("/api/records")
        by_id = {r["id"]: r for r in payload["records"]}
        xss = by_id["rec_xss_1"]
        self.assertEqual(xss["state"], "unknown")
        self.assertEqual(xss["confidence"], "low")
        self.assertEqual(xss["replay"], "blocked")

    def raw_post(self, path, headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("POST", path, skip_host=True)
        for name, value in headers:
            conn.putheader(name, value)
        conn.endheaders()
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def test_post_bad_host_403(self):
        status, data = self.raw_post(
            "/api/records/rec_blocked_1/recover",
            [("Host", "evil.example"), ("Content-Length", "0")],
        )
        self.assertEqual(status, 403)
        self.assertIn("error", json.loads(data.decode("utf-8")))

    def test_post_bad_content_length_400(self):
        status, data = self.raw_post(
            "/api/records/rec_blocked_1/recover",
            [
                ("Host", f"127.0.0.1:{self.port}"),
                ("Content-Length", "abc"),
            ],
        )
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(data.decode("utf-8")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
