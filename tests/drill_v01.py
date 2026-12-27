#!/usr/bin/env python3
"""v0.1 drill: prove the two directions, the block, and the lost acknowledgement.

Cases:
  A  effect landed, then crash  -> APPLIED, replay not required
  B  crash before effect        -> NOT_APPLIED, replay safe
  C  effect landed, no verifier -> UNKNOWN, replay blocked
  D  payment applied, client killed before response -> UNKNOWN -> verify -> APPLIED
  D2 replay with the same key after D -> refused
  E  clean exit, no verifier    -> APPLIED, confidence MEDIUM (claim only)
  F  command never starts       -> NOT_APPLIED, confidence HIGH

Run: python tests/drill_v01.py
Exit code 0 only if every check passes.
"""

import argparse
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
PY = sys.executable
WRAPPER = ROOT / "open_recovery.py"
STAMP = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())

checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok), detail))
    line = ("PASS  " if ok else "FAIL  ") + name
    if detail and not ok:
        line += "\n      " + str(detail)[:600]
    print(line, flush=True)


def wait_for(predicate, timeout=25.0, interval=0.1):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(interval)
    return False


def kill_tree(pid):
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, text=True
        )
    else:
        subprocess.run(["pkill", "-9", "-P", str(pid)], capture_output=True)
        subprocess.run(["kill", "-9", str(pid)], capture_output=True)


def spawn(args):
    return subprocess.Popen(
        [PY, str(WRAPPER), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def op_dirs(journal: Path):
    root = journal / "ops"
    if not root.is_dir():
        return []
    return sorted(child for child in root.iterdir() if child.is_dir())


def only_op(journal: Path):
    dirs = op_dirs(journal)
    if len(dirs) != 1:
        raise AssertionError(f"expected 1 record in {journal}, found {len(dirs)}")
    return dirs[0]


def read_json(path: Path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def rows(path: Path):
    if not path.exists():
        return []
    return [
        line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def recover(journal: Path, extra=()):
    return subprocess.run(
        [PY, str(WRAPPER), "recover", "--journal", str(journal), *extra],
        capture_output=True,
        text=True,
        timeout=180,
    )


def result_of(journal: Path):
    return read_json(only_op(journal) / "result.json")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="keep the work directory")
    args = parser.parse_args()

    work = TESTS / ".work" / STAMP
    work.mkdir(parents=True, exist_ok=True)
    print(f"work: {work}")
    print(f"wrapper: {WRAPPER}")
    print()

    effect = TESTS / "effect.py"
    verify_ledger = TESTS / "verify_ledger.py"
    live = []

    # ---------------------------------------------------------------- A
    journal_a = work / "A" / "journal"
    ledger_a = work / "A" / "ledger.jsonl"
    key_a = "drill_a"
    verify_a = f'"{PY}" "{verify_ledger}" --file "{ledger_a}" --key {key_a}'
    proc = spawn(
        [
            "run",
            "--operation",
            "write ledger entry",
            "--verify",
            verify_a,
            "--journal",
            str(journal_a),
            "--no-echo",
            "--",
            PY,
            str(effect),
            "--mode",
            "write-then-sleep",
            "--file",
            str(ledger_a),
            "--key",
            key_a,
        ]
    )
    live.append(proc)
    applied = wait_for(
        lambda: (
            key_a in ledger_a.read_text(encoding="utf-8")
            if ledger_a.exists()
            else False
        )
    )
    check("A: effect applied before the crash", applied)
    kill_tree(proc.pid)
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        pass
    check(
        "A: the wrapper died without writing a result",
        not (only_op(journal_a) / "result.json").exists(),
    )

    rec = recover(journal_a)
    res = result_of(journal_a)
    check("A: recovered state is APPLIED", res.get("state") == "applied", res)
    check(
        "A: confidence HIGH (independent evidence)",
        res.get("confidence") == "high",
        res,
    )
    check("A: replay NOT REQUIRED", res.get("replay") == "not_required", res)
    check("A: effect happened exactly once", len(rows(ledger_a)) == 1, rows(ledger_a))
    check("A: recover exit 0", rec.returncode == 0, rec.stderr[-400:])
    print(f"      {res.get('reasons')}")

    # ---------------------------------------------------------------- B
    journal_b = work / "B" / "journal"
    ledger_b = work / "B" / "ledger.jsonl"
    key_b = "drill_b"
    verify_b = f'"{PY}" "{verify_ledger}" --file "{ledger_b}" --key {key_b}'
    proc = spawn(
        [
            "run",
            "--operation",
            "write ledger entry after sleep",
            "--verify",
            verify_b,
            "--journal",
            str(journal_b),
            "--no-echo",
            "--",
            PY,
            str(effect),
            "--mode",
            "sleep-then-write",
            "--file",
            str(ledger_b),
            "--key",
            key_b,
        ]
    )
    live.append(proc)
    time.sleep(2.0)
    check(
        "B: crash happened before the effect",
        not ledger_b.exists() or not rows(ledger_b),
    )
    kill_tree(proc.pid)
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        pass

    rec = recover(journal_b)
    res = result_of(journal_b)
    check("B: recovered state is NOT_APPLIED", res.get("state") == "not_applied", res)
    check("B: confidence HIGH", res.get("confidence") == "high", res)
    check("B: replay SAFE TO RETRY", res.get("replay") == "safe", res)
    check("B: recover exit 3", rec.returncode == 3, rec.returncode)

    # ---------------------------------------------------------------- C
    journal_c = work / "C" / "journal"
    ledger_c = work / "C" / "ledger.jsonl"
    proc = spawn(
        [
            "run",
            "--operation",
            "unverifiable write",
            "--journal",
            str(journal_c),
            "--no-echo",
            "--",
            PY,
            str(effect),
            "--mode",
            "write-then-sleep",
            "--file",
            str(ledger_c),
            "--key",
            "drill_c",
        ]
    )
    live.append(proc)
    wait_for(lambda: ledger_c.exists() and rows(ledger_c))
    kill_tree(proc.pid)
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        pass

    rec = recover(journal_c)
    res = result_of(journal_c)
    check("C: recovered state is UNKNOWN", res.get("state") == "unknown", res)
    check("C: replay BLOCKED", res.get("replay") == "blocked", res)
    check(
        "C: no verifier was silently assumed",
        any("no verifier" in reason for reason in res.get("reasons", [])),
        res,
    )
    check("C: recover exit 2", rec.returncode == 2, rec.returncode)

    # ---------------------------------------------------------------- D
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    journal_d = work / "D" / "journal"
    pay_ledger = work / "D" / "payments.jsonl"
    client_record = work / "D" / "client-received.json"
    key_d = "pay_drill_001"
    server = subprocess.Popen(
        [
            PY,
            str(TESTS / "payment_server.py"),
            "--port",
            str(port),
            "--ledger",
            str(pay_ledger),
            "--delay",
            "4",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    live.append(server)
    import urllib.request

    up = wait_for(lambda: _healthy(port), timeout=15)
    check("D: payment stub is up", up)

    verify_d = (
        f'"{PY}" "{TESTS / "payment_verify.py"}" --ledger "{pay_ledger}" --key {key_d}'
    )
    proc = spawn(
        [
            "run",
            "--operation",
            "charge customer",
            "--idempotency-key",
            key_d,
            "--verify",
            verify_d,
            "--journal",
            str(journal_d),
            "--no-echo",
            "--",
            PY,
            str(TESTS / "payment_client.py"),
            "--url",
            f"http://127.0.0.1:{port}/pay",
            "--key",
            key_d,
            "--record",
            str(client_record),
        ]
    )
    live.append(proc)
    wait_for(
        lambda: pay_ledger.exists() and key_d in pay_ledger.read_text(encoding="utf-8")
    )
    time.sleep(0.4)
    check(
        "D: server applied the charge",
        pay_ledger.exists() and len(rows(pay_ledger)) == 1,
    )
    check("D: client never received the response", not client_record.exists())

    kill_tree(proc.pid)
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        pass

    res_before = (only_op(journal_d) / "result.json").exists()
    rec = recover(journal_d)
    res = result_of(journal_d)
    check("D: no result existed before recovery", not res_before)
    check("D: recovered state is APPLIED", res.get("state") == "applied", res)
    check("D: confidence HIGH", res.get("confidence") == "high", res)
    check("D: replay NOT REQUIRED", res.get("replay") == "not_required", res)
    check("D: exactly one charge", len(rows(pay_ledger)) == 1, rows(pay_ledger))
    print(f"      {res.get('evidence')}")

    # ---------------------------------------------------------------- D2
    replay = subprocess.run(
        [
            PY,
            str(WRAPPER),
            "run",
            "--operation",
            "charge customer",
            "--idempotency-key",
            key_d,
            "--verify",
            verify_d,
            "--journal",
            str(journal_d),
            "--no-echo",
            "--",
            PY,
            str(TESTS / "payment_client.py"),
            "--url",
            f"http://127.0.0.1:{port}/pay",
            "--key",
            key_d,
            "--record",
            str(client_record),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    check(
        "D2: replay with the same key is refused",
        replay.returncode == 4,
        replay.returncode,
    )
    check(
        "D2: refusal names the applied record",
        "already APPLIED" in replay.stdout,
        replay.stdout[-400:],
    )
    check("D2: no second charge", len(rows(pay_ledger)) == 1, rows(pay_ledger))

    server.terminate()

    # ---------------------------------------------------------------- E
    journal_e = work / "E" / "journal"
    ledger_e = work / "E" / "ledger.jsonl"
    run_e = subprocess.run(
        [
            PY,
            str(WRAPPER),
            "run",
            "--operation",
            "clean write",
            "--journal",
            str(journal_e),
            "--no-echo",
            "--",
            PY,
            str(effect),
            "--mode",
            "write",
            "--file",
            str(ledger_e),
            "--key",
            "drill_e",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    res = result_of(journal_e)
    check("E: clean exit is APPLIED", res.get("state") == "applied", res)
    check(
        "E: confidence is MEDIUM (claim only)", res.get("confidence") == "medium", res
    )
    check("E: run exit 0", run_e.returncode == 0, run_e.returncode)

    # ---------------------------------------------------------------- F
    journal_f = work / "F" / "journal"
    run_f = subprocess.run(
        [
            PY,
            str(WRAPPER),
            "run",
            "--operation",
            "missing binary",
            "--journal",
            str(journal_f),
            "--no-echo",
            "--",
            str(work / "definitely-not-a-real-binary"),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    res = result_of(journal_f)
    check("F: spawn error is NOT_APPLIED", res.get("state") == "not_applied", res)
    check("F: confidence HIGH", res.get("confidence") == "high", res)
    check("F: replay SAFE", res.get("replay") == "safe", res)
    check("F: run exit 3", run_f.returncode == 3, run_f.returncode)

    # ---------------------------------------------------------------- summary
    for proc in live:
        if proc.poll() is None:
            try:
                kill_tree(proc.pid)
            except Exception:
                pass

    failures = [row for row in checks if not row[1]]
    print()
    print(f"{len(checks) - len(failures)}/{len(checks)} checks passed")
    if failures:
        print("FAILED:")
        for name, _, detail in failures:
            print(f"  - {name}")
        return 1

    if not args.keep:
        import shutil

        shutil.rmtree(work, ignore_errors=True)
    print("DRILL: PASS")
    return 0


def _healthy(port: int) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/health", timeout=1
        ) as response:
            return response.status == 200
    except Exception:
        return False


if __name__ == "__main__":
    raise SystemExit(main())
