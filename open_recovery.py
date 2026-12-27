#!/usr/bin/env python3
"""open-recovery v0.1 - side-effect durability wrapper.

The primitive is one execution record:

    INTENT  ->  EXECUTE  ->  RECEIPT  ->  VERIFY  ->  RESULT

INTENT is fsynced before the child process starts. RECEIPT is written only if
this wrapper lives long enough to see the child end. VERIFY is an independent
probe (exit 0 = applied, exit 1 = not applied, anything else = inconclusive).

Rules the implementation keeps:

  * Never claim "safe to replay" without independent evidence.
  * An interrupted execution is UNKNOWN until a verifier decides.
  * A clean exit is still only a CLAIM (confidence MEDIUM) until verified.
  * A non-zero exit does not prove the effect is absent: it stays UNKNOWN
    unless a verifier says otherwise.
  * spawn_error is the one local proof of NOT_APPLIED: nothing ran.

Stdlib only. Never writes outside its journal directory.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from app_window import HOST as APP_HOST, VERSION as APP_VERSION
from session_recovery import SessionStore
from insights import InsightStore
from usage_totals import UsageStore

VERSION = "0.1.0"
SCHEMA = 1
STDOUT_LIMIT = 64 * 1024

APPLIED = "applied"
NOT_APPLIED = "not_applied"
UNKNOWN = "unknown"


# ---------------------------------------------------------------- utilities


def now_iso() -> str:
    stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(
        timespec="milliseconds"
    )
    return stamp.replace("+00:00", "Z")


def new_op_id() -> str:
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    return f"rec_{stamp}_{uuid.uuid4().hex[:6]}"


def default_journal() -> Path:
    if os.environ.get("OPEN_RECOVERY_HOME"):
        return Path(os.environ["OPEN_RECOVERY_HOME"]) / "journal"
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "open-recovery" / "journal"


def ops_root(journal: Path) -> Path:
    return journal / "ops"


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    data = json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=False).encode(
        "utf-8"
    )
    with open(tmp, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def load_json(path: Path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def safe_print(text: str = "") -> None:
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode("ascii", "replace").decode("ascii"))


def display_command(argv) -> str:
    parts = []
    for item in argv:
        if not item:
            parts.append('""')
        elif any(ch.isspace() or ch in '"&|<>^' for ch in item):
            parts.append('"' + item.replace('"', '\\"') + '"')
        else:
            parts.append(item)
    return " ".join(parts)


def claim(default_verify_timeout):
    return int(default_verify_timeout or 120)


# ---------------------------------------------------------------- execution


class Capture:
    """Drain a pipe into a bounded buffer while echoing to our own stdout."""

    def __init__(self, stream, echo: bool):
        self.stream = stream
        self.echo = echo
        self.data = bytearray()
        self.truncated = False
        self.thread = threading.Thread(target=self._pump, daemon=True)
        self.thread.start()

    def _pump(self) -> None:
        try:
            while True:
                chunk = self.stream.read(4096)
                if not chunk:
                    break
                if self.echo:
                    try:
                        sys.stdout.buffer.write(chunk)
                        sys.stdout.buffer.flush()
                    except Exception:
                        pass
                self.data.extend(chunk)
                if len(self.data) > STDOUT_LIMIT:
                    overflow = len(self.data) - STDOUT_LIMIT
                    del self.data[:overflow]
                    self.truncated = True
        except Exception:
            pass

    def text(self) -> str:
        return self.data.decode("utf-8", "replace")

    def join(self) -> None:
        self.thread.join(timeout=5)


def kill_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True,
            text=True,
        )
        return
    try:
        os.killpg(os.getpgid(pid), 9)
    except Exception:
        try:
            os.kill(pid, 9)
        except Exception:
            pass


def execute(argv, cwd: Path, timeout: int, echo: bool):
    started = time.time()
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as exc:
        return {
            "kind": "spawn_error",
            "error": str(exc),
            "exit_code": None,
            "duration_ms": int((time.time() - started) * 1000),
            "stdout_tail": "",
            "stderr_tail": "",
            "truncated": False,
        }

    out = Capture(proc.stdout, echo)
    err = Capture(proc.stderr, echo)
    kind = "exit"
    try:
        exit_code = proc.wait(timeout=timeout or None)
    except subprocess.TimeoutExpired:
        kind = "timeout"
        kill_tree(proc.pid)
        try:
            exit_code = proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            exit_code = None
    finally:
        out.join()
        err.join()

    if kind == "exit" and exit_code not in (None, 0):
        kind = "failed"
    if exit_code is None:
        kind = "signal"

    return {
        "kind": kind,
        "exit_code": exit_code,
        "duration_ms": int((time.time() - started) * 1000),
        "stdout_tail": out.text(),
        "stderr_tail": err.text(),
        "truncated": out.truncated or err.truncated,
    }


def run_verify(intent, journal: Path) -> dict | None:
    command = intent.get("verify_command")
    if not command:
        return None
    cwd = intent.get("verify_cwd") or intent.get("cwd") or str(Path.cwd())
    started = time.time()
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=claim(intent.get("verify_timeout")),
        )
        exit_code = proc.returncode
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
        timed_out = False
    except subprocess.TimeoutExpired:
        exit_code = None
        stdout = ""
        stderr = f"verification exceeded {claim(intent.get('verify_timeout'))}s"
        timed_out = True
    except OSError as exc:
        exit_code = None
        stdout = ""
        stderr = str(exc)
        timed_out = False

    state = None
    evidence = None
    text = (stdout or "").strip()
    if text.startswith("{"):
        try:
            payload = json.loads(text)
            candidate = str(payload.get("state", "")).strip().lower()
            if candidate in (APPLIED, NOT_APPLIED, UNKNOWN):
                state = candidate
                evidence = payload.get("evidence")
        except ValueError:
            pass
    if state is None:
        if exit_code == 0:
            state = APPLIED
        elif exit_code == 1:
            state = NOT_APPLIED
        else:
            state = UNKNOWN

    record = {
        "schema": SCHEMA,
        "operation_id": intent.get("operation_id"),
        "command": command,
        "cwd": cwd,
        "state": state,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration_ms": int((time.time() - started) * 1000),
        "observed_at": now_iso(),
        "stdout": stdout[-4000:],
        "stderr": (stderr or "")[-4000:],
        "evidence": evidence,
        "journal": str(journal),
    }
    write_json(other_path(intent, journal, "verify.json"), record)
    return record


def other_path(intent, journal: Path, name: str) -> Path:
    return journal / "ops" / str(intent.get("operation_id")) / name


# ---------------------------------------------------------------- decisions


def _verdict(state, stage, confidence, replay, reasons, evidence):
    return {
        "state": state,
        "stage": stage,
        "confidence": confidence,
        "replay": replay,
        "reasons": reasons,
        "evidence": evidence,
        "decided_at": now_iso(),
    }


def decide(intent, receipt, verify) -> dict:
    evidence = []
    if receipt:
        evidence.append(
            "receipt: kind={kind} exit={exit_code} at {finished_at}".format(
                kind=receipt.get("kind"),
                exit_code=receipt.get("exit_code"),
                finished_at=receipt.get("finished_at"),
            )
        )
    if verify:
        line = "verify: state={state} exit={exit_code} in {duration_ms}ms".format(
            state=verify.get("state"),
            exit_code=verify.get("exit_code"),
            duration_ms=verify.get("duration_ms"),
        )
        if verify.get("evidence"):
            line += " evidence=" + str(verify.get("evidence"))
        evidence.append(line)

    if receipt is None:
        if verify and verify.get("state") == APPLIED:
            return _verdict(
                APPLIED,
                "interrupted",
                "high",
                "not_required",
                [
                    "the process ended without a receipt",
                    "independent verification confirms the effect",
                ],
                evidence,
            )
        if verify and verify.get("state") == NOT_APPLIED:
            return _verdict(
                NOT_APPLIED,
                "interrupted",
                "high",
                "safe",
                [
                    "the process ended without a receipt",
                    "independent verification shows no effect",
                ],
                evidence,
            )
        if verify:
            return _verdict(
                UNKNOWN,
                "interrupted",
                "low",
                "blocked",
                [
                    "the process ended without a receipt",
                    "verification was inconclusive",
                ],
                evidence,
            )
        return _verdict(
            UNKNOWN,
            "interrupted",
            "low",
            "blocked",
            [
                "the process ended without a receipt",
                "no verifier was recorded, so the effect is unknowable",
            ],
            evidence,
        )

    kind = receipt.get("kind")
    exit_code = receipt.get("exit_code")

    if kind == "spawn_error":
        return _verdict(
            NOT_APPLIED,
            "spawn_failed",
            "high",
            "safe",
            ["the command never started; no execution occurred"],
            evidence,
        )

    verified_applied = bool(verify and verify.get("state") == APPLIED)
    verified_absent = bool(verify and verify.get("state") == NOT_APPLIED)

    if verified_applied:
        if kind == "exit" and exit_code == 0:
            reasons = ["clean exit", "independent verification confirms the effect"]
        else:
            reasons = [
                "the exit record was not clean",
                "independent verification overrides it and confirms the effect",
            ]
        return _verdict(
            APPLIED, "completed_verified", "high", "not_required", reasons, evidence
        )

    if verified_absent:
        return _verdict(
            NOT_APPLIED,
            "completed_verified",
            "high",
            "safe",
            ["independent verification shows no effect", "replay is safe"],
            evidence,
        )

    if verify:
        reasons = ["verification was inconclusive"]
        if kind == "exit" and exit_code == 0:
            reasons.insert(0, "clean exit is only a claim")
        return _verdict(
            UNKNOWN, "completed_unverified", "low", "blocked", reasons, evidence
        )

    if kind == "exit" and exit_code == 0:
        return _verdict(
            APPLIED,
            "completed_unverified",
            "medium",
            "not_required",
            [
                "clean exit is a claim, not proof",
                "no independent verifier was recorded",
            ],
            evidence,
        )

    if kind == "timeout":
        reasons = [
            "the command exceeded its time limit and was killed",
            "the effect may have landed before the kill",
        ]
    elif kind in ("failed", "signal"):
        reasons = [
            "non-zero exit does not prove the effect is absent",
            "the effect may have landed before the failure",
        ]
    else:
        reasons = ["the receipt is not a clean success"]
    return _verdict(
        UNKNOWN, "completed_unverified", "low", "blocked", reasons, evidence
    )


# ---------------------------------------------------------------- journal I/O


def op_dir(journal: Path, op_id: str) -> Path:
    return journal / "ops" / op_id


def read_op(journal: Path, op_id: str):
    directory = op_dir(journal, op_id)
    return (
        load_json(directory / "intent.json"),
        load_json(directory / "receipt.json"),
        load_json(directory / "verify.json"),
        load_json(directory / "result.json"),
    )


def list_ops(journal: Path):
    root = ops_root(journal)
    if not root.is_dir():
        return []
    items = []
    for child in root.iterdir():
        if not child.is_dir():
            continue
        intent = load_json(child / "intent.json")
        if not intent:
            continue
        if intent.get("operation_id") != child.name:
            continue
        items.append((intent.get("started_at") or "", intent, child))
    items.sort(key=lambda row: row[0])
    return items


def find_by_key(journal: Path, key: str):
    if not key:
        return None
    for _, intent, directory in list_ops(journal):
        if intent.get("idempotency_key") == key:
            return intent, directory
    return None


def effective_state(journal: Path, op_id: str) -> dict:
    intent, receipt, verify, result = read_op(journal, op_id)
    if result:
        return result
    if not intent:
        return {
            "state": UNKNOWN,
            "stage": "missing",
            "confidence": "low",
            "replay": "blocked",
            "reasons": ["no intent record"],
            "evidence": [],
        }
    return decide(intent, receipt, verify)


# ---------------------------------------------------------------- readout


STATE_LABEL = {APPLIED: "APPLIED", NOT_APPLIED: "NOT_APPLIED", UNKNOWN: "UNKNOWN"}
CONF_LABEL = {"high": "HIGH", "medium": "MEDIUM", "low": "LOW"}
REPLAY_LABEL = {
    "not_required": "NOT REQUIRED",
    "safe": "SAFE TO RETRY",
    "blocked": "BLOCKED - verify before retry",
}


def execution_label(receipt) -> str:
    if receipt is None:
        return "INTERRUPTED (no receipt: the process ended before it could record one)"
    kind = receipt.get("kind")
    code = receipt.get("exit_code")
    if kind == "exit":
        return f"COMPLETED (exit {code})"
    if kind == "failed":
        return f"FAILED (exit {code})"
    if kind == "timeout":
        return "TIMED OUT (killed after the limit)"
    if kind == "signal":
        return "INTERRUPTED (process died without an exit record)"
    if kind == "spawn_error":
        return "NOT STARTED (spawn error)"
    return f"UNRECOGNISED ({kind})"


def verification_label(verify) -> str:
    if verify is None:
        return "NOT RECORDED"
    state = verify.get("state")
    evidence = verify.get("evidence")
    suffix = f" - {evidence}" if evidence else ""
    if state == APPLIED:
        return "applied" + suffix
    if state == NOT_APPLIED:
        return "not applied" + suffix
    return "inconclusive" + suffix


def print_readout(intent, result, receipt, verify, journal: Path) -> None:
    safe_print()
    safe_print("OPEN RECOVERY")
    safe_print(f"  Operation      {intent.get('operation') or '(unnamed)'}")
    safe_print(f"  Idempotency    {intent.get('idempotency_key')}")
    safe_print(f"  Record         {intent.get('operation_id')}")
    safe_print(f"  Journal        {journal}")
    safe_print()
    safe_print(f"  Execution      {execution_label(receipt)}")
    safe_print(f"  Verification   {verification_label(verify)}")
    safe_print(f"  Final state    {STATE_LABEL.get(result['state'], result['state'])}")
    safe_print(
        f"  Confidence     {CONF_LABEL.get(result['confidence'], result['confidence'])}"
    )
    safe_print(
        f"  Replay         {REPLAY_LABEL.get(result['replay'], result['replay'])}"
    )
    if result.get("reasons"):
        safe_print("  Why")
        for reason in result["reasons"]:
            safe_print(f"    - {reason}")
    if result["state"] == UNKNOWN and result["replay"] == "blocked":
        safe_print(
            "  Next           record a verifier, then run: open-recovery recover"
        )
    safe_print()


def result_exit_code(result) -> int:
    if result["state"] == APPLIED:
        return 0
    if result["state"] == NOT_APPLIED:
        return 3
    return 2


# ---------------------------------------------------------------- commands


def cmd_run(args) -> int:
    journal = Path(args.journal).expanduser().resolve()
    cwd = Path(args.cwd).expanduser().resolve() if args.cwd else Path.cwd()
    if not cwd.is_dir():
        safe_print(f"open-recovery: cwd does not exist: {cwd}")
        return 1
    if not args.cmd:
        safe_print(
            "open-recovery: nothing to run. Usage: open-recovery run --operation NAME -- CMD ..."
        )
        return 1

    key = args.idempotency_key
    if key:
        prior = find_by_key(journal, key)
        if prior:
            prior_intent, prior_dir = prior
            prior_result = effective_state(journal, prior_intent["operation_id"])
            if prior_result["state"] == APPLIED:
                safe_print()
                safe_print("OPEN RECOVERY")
                safe_print(f"  Refused        idempotency key {key} is already APPLIED")
                safe_print(f"  Record         {prior_intent['operation_id']}")
                safe_print(f"  Replay         NOT REQUIRED")
                safe_print()
                return 4
            if prior_result["state"] == UNKNOWN and not args.force:
                safe_print()
                safe_print("OPEN RECOVERY")
                safe_print(f"  Refused        idempotency key {key} is UNKNOWN")
                safe_print(f"  Record         {prior_intent['operation_id']}")
                safe_print(
                    "  Next           open-recovery recover --op "
                    + prior_intent["operation_id"]
                )
                safe_print()
                return 2
    else:
        digest = hashlib.sha256(
            (
                "\0".join([args.operation or "", display_command(args.cmd), str(cwd)])
            ).encode("utf-8")
        ).hexdigest()[:24]
        key = "auto_" + digest

    op_id = new_op_id()
    directory = op_dir(journal, op_id)
    intent = {
        "schema": SCHEMA,
        "operation_id": op_id,
        "operation": args.operation,
        "idempotency_key": key,
        "idempotency_key_source": "explicit" if args.idempotency_key else "auto",
        "command": args.cmd,
        "command_display": display_command(args.cmd),
        "cwd": str(cwd),
        "verify_command": args.verify,
        "verify_cwd": str(Path(args.verify_cwd).expanduser().resolve())
        if args.verify_cwd
        else str(cwd),
        "verify_timeout": args.verify_timeout,
        "timeout": args.timeout,
        "host": os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME") or "",
        "pid": os.getpid(),
        "started_at": now_iso(),
        "wrapper_version": VERSION,
    }
    write_json(directory / "intent.json", intent)
    safe_print(f"INTENT   {op_id}  {intent['operation'] or intent['command_display']}")
    safe_print(f"         journal: {directory}")

    receipt = execute(args.cmd, cwd, args.timeout, not args.no_echo)
    receipt.update(
        {
            "schema": SCHEMA,
            "operation_id": op_id,
            "command": args.cmd,
            "command_display": intent["command_display"],
            "cwd": str(cwd),
            "started_at": intent["started_at"],
            "finished_at": now_iso(),
        }
    )
    write_json(directory / "receipt.json", receipt)
    safe_print(
        f"RECEIPT  kind={receipt['kind']} exit={receipt['exit_code']} duration={receipt['duration_ms']}ms"
    )

    verify = run_verify(intent, journal)
    result = decide(intent, receipt, verify)
    result.update(
        {"schema": SCHEMA, "operation_id": op_id, "operation": intent.get("operation")}
    )
    write_json(directory / "result.json", result)
    print_readout(intent, result, receipt, verify, journal)
    return result_exit_code(result)


def cmd_recover(args) -> int:
    journal = Path(args.journal).expanduser().resolve()
    targets = []
    for _, intent, directory in list_ops(journal):
        if args.op and intent.get("operation_id") not in args.op:
            continue
        if (directory / "result.json").exists() and not args.recheck:
            continue
        targets.append((intent, directory))

    if not targets:
        safe_print("open-recovery: nothing to recover (no unresolved records).")
        return 0

    worst = 0
    for intent, directory in targets:
        receipt = load_json(directory / "receipt.json")
        verify = load_json(directory / "verify.json")
        if verify is None or args.recheck:
            fresh = run_verify(intent, journal)
            if fresh is not None:
                verify = fresh
        result = decide(intent, receipt, verify)
        result.update(
            {
                "schema": SCHEMA,
                "operation_id": intent.get("operation_id"),
                "operation": intent.get("operation"),
            }
        )
        write_json(directory / "result.json", result)
        print_readout(intent, result, receipt, verify, journal)
        worst = max(worst, result_exit_code(result))

    if len(targets) > 1:
        safe_print(f"open-recovery: {len(targets)} record(s) reconciled.")
    return worst


def cmd_status(args) -> int:
    journal = Path(args.journal).expanduser().resolve()
    rows = []
    for _, intent, directory in list_ops(journal):
        result = effective_state(journal, intent["operation_id"])
        rows.append(
            {
                "operation_id": intent.get("operation_id"),
                "operation": intent.get("operation"),
                "state": result["state"],
                "confidence": result.get("confidence"),
                "replay": result.get("replay"),
                "started_at": intent.get("started_at"),
                "idempotency_key": intent.get("idempotency_key"),
                "journal": str(directory),
            }
        )

    if args.json:
        safe_print(json.dumps({"journal": str(journal), "records": rows}, indent=2))
        return 0

    if not rows:
        safe_print(f"open-recovery: no records in {journal}")
        return 0

    safe_print(f"{'STATE':<12} {'CONF':<7} {'OPERATION':<34} {'RECORD':<32} STARTED")
    for row in rows:
        operation = (row["operation"] or "")[:34]
        safe_print(
            f"{STATE_LABEL.get(row['state'], row['state']):<12} "
            f"{CONF_LABEL.get(row['confidence'], row['confidence']):<7} "
            f"{operation:<34} {row['operation_id']:<32} {row['started_at']}"
        )
    unknown = sum(1 for row in rows if row["state"] == UNKNOWN)
    safe_print()
    safe_print(
        f"{len(rows)} record(s), {unknown} UNKNOWN. Run 'open-recovery recover' to verify unresolved records."
    )
    return 0


def cmd_show(args) -> int:
    journal = Path(args.journal).expanduser().resolve()
    intent, receipt, verify, result = read_op(journal, args.op)
    if not intent:
        safe_print(f"open-recovery: no record {args.op} in {journal}")
        return 1
    if args.json:
        safe_print(
            json.dumps(
                {
                    "intent": intent,
                    "receipt": receipt,
                    "verify": verify,
                    "result": result or decide(intent, receipt, verify),
                },
                indent=2,
            )
        )
        return 0
    print_readout(
        intent, result or decide(intent, receipt, verify), receipt, verify, journal
    )
    if receipt and receipt.get("stdout_tail"):
        safe_print("  Receipt stdout tail")
        for line in receipt["stdout_tail"].rstrip().splitlines()[-15:]:
            safe_print("    " + line)
    if receipt and receipt.get("stderr_tail"):
        safe_print("  Receipt stderr tail")
        for line in receipt["stderr_tail"].rstrip().splitlines()[-15:]:
            safe_print("    " + line)
    safe_print()
    return 0


# ---------------------------------------------------------------- dashboard


def dashboard_record(journal: Path, intent, directory: Path) -> dict:
    """One journal record as the dashboard UI model.

    Derived server-side from intent/receipt/verify/result using the same
    decide() rules as the CLI, so the page never re-implements (and never
    second-guesses) a verdict. Evidence lines missing from decide() because
    a receipt or verifier simply does not exist are stated explicitly.
    """
    if not intent or not directory:
        return None
    receipt = load_json(directory / "receipt.json")
    verify = load_json(directory / "verify.json")
    result = load_json(directory / "result.json")
    effective = result or decide(intent, receipt, verify)
    evidence = [str(x) for x in (effective.get("evidence") or [])]
    if receipt is None:
        evidence.insert(0, "receipt: missing — no receipt was recorded")
    if verify is None:
        evidence.append("verify: not recorded")
    verify_ui = None
    if verify:
        vstate = verify.get("state")
        verify_ui = {
            "state": vstate if vstate in (APPLIED, NOT_APPLIED, UNKNOWN) else UNKNOWN,
            "exit": verify.get("exit_code"),
            "ms": verify.get("duration_ms") or 0,
            "evidence": str(verify.get("evidence") or ""),
        }
    state = effective.get("state")
    confidence = effective.get("confidence")
    replay = effective.get("replay")
    return {
        "id": intent.get("operation_id"),
        "op": intent.get("operation") or intent.get("command_display") or "(unnamed)",
        "key": intent.get("idempotency_key") or "",
        "keySource": intent.get("idempotency_key_source") or "",
        "state": state if state in (APPLIED, NOT_APPLIED, UNKNOWN) else UNKNOWN,
        "stage": str(effective.get("stage") or ""),
        "confidence": confidence if confidence in ("high", "medium", "low") else "low",
        "replay": replay
        if replay in ("not_required", "safe", "blocked")
        else "blocked",
        "started": intent.get("started_at") or "",
        "duration": (receipt or {}).get("duration_ms") or 0,
        "host": intent.get("host") or "",
        "receiptKind": (receipt or {}).get("kind"),
        "exit": (receipt or {}).get("exit_code"),
        "receiptNote": (receipt or {}).get("error") or "",
        "verify": verify_ui,
        "reasons": [str(x) for x in (effective.get("reasons") or [])],
        "evidence": evidence,
    }


def dashboard_records(journal: Path) -> list:
    rows = [
        row
        for _, intent, directory in list_ops(journal)
        if (row := dashboard_record(journal, intent, directory)) is not None
    ]
    rows.sort(key=lambda row: row.get("started") or "", reverse=True)
    return rows


def find_intent(journal: Path, op_id: str):
    for _, intent, directory in list_ops(journal):
        if intent.get("operation_id") == op_id:
            return intent, directory
    return None


def recover_one(journal: Path, op_id: str):
    """Re-run the recorded verifier for one record and persist the decision.

    Same semantics as `recover --recheck` for a single record, but gated:
    only a record whose effective replay is `blocked` is re-verified (409
    otherwise), so a resolved verdict is never overwritten. The verifier
    command comes from the journal itself, so this must only be served on
    loopback; the journal is trusted input (see README limits).
    """
    found = find_intent(journal, op_id)
    if not found:
        return 404, None
    intent, directory = found
    receipt = load_json(directory / "receipt.json")
    verify = load_json(directory / "verify.json")
    stored = load_json(directory / "result.json")
    effective = stored or decide(intent, receipt, verify)
    if effective.get("replay") != "blocked":
        return 409, dashboard_record(journal, intent, directory)
    fresh = run_verify(intent, journal)
    if fresh is not None:
        verify = fresh
    result = decide(intent, receipt, verify)
    result.update(
        {
            "schema": SCHEMA,
            "operation_id": intent.get("operation_id"),
            "operation": intent.get("operation"),
        }
    )
    write_json(directory / "result.json", result)
    return 200, dashboard_record(journal, intent, directory)


def _dashboard_handler(journal: Path, root: Path, sessions, usage=None, insights=None):
    usage = usage or UsageStore()
    insights = insights or InsightStore()
    _locks = {}
    _locks_guard = threading.Lock()

    class DashboardHandler(BaseHTTPRequestHandler):
        server_version = "open-recovery-dashboard"

        def log_message(self, *args):  # quiet; cmd_serve prints the URL
            pass

        def _send(self, code, body, content_type):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code, obj):
            self._send(
                code,
                json.dumps(obj, indent=2, ensure_ascii=False),
                "application/json; charset=utf-8",
            )

        def _error(self, code, message):
            self._json(code, {"error": message})

        app_version = APP_VERSION

        def _host_ok(self):
            host = self.headers.get("Host") or ""
            if host.startswith("["):
                end = host.find("]")
                name = host[1:end] if end > 0 else ""
            else:
                name = host.split(":", 1)[0]
            return name.strip().lower() in ("127.0.0.1", "localhost", "::1", APP_HOST)

        def _origin_ok(self):
            origin = self.headers.get("Origin")
            if not origin:
                return True
            return (
                origin.lower() == f"http://{(self.headers.get('Host') or '').lower()}"
            )

        def _serve_file(self, target: Path, content_type: str):
            try:
                data = target.read_bytes()
            except OSError:
                self._error(404, f"not found: {target.name}")
                return
            self._send(200, data, content_type)

        def do_GET(self):
            try:
                self._do_GET()
            except Exception:
                try:
                    self._error(500, "internal error")
                except Exception:
                    pass

        def _do_GET(self):
            path = urlparse(self.path).path
            # Another website must not be able to keep the app awake.
            if self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin"):
                self.server.requests_seen = getattr(self.server, "requests_seen", 0) + 1
            if path.startswith("/api/") and not self._host_ok():
                self._error(403, "forbidden host")
                return
            if path == "/":
                self._serve_file(root / "variants" / "linear-v2.html", "text/html; charset=utf-8")
            elif path == "/api/ping":
                self._json(200, {"app": "open-recovery", "root": str(root), "version": self.app_version})
            elif path == "/api/sessions":
                self._json(200, sessions.payload())
            elif path in ("/usage", "/failures", "/patterns"):
                self._serve_file(root / "variants" / "insights.html", "text/html; charset=utf-8")
            elif path == "/api/failures":
                self._json(200, insights.failures())
            elif path == "/api/patterns":
                self._json(200, insights.patterns())
            elif path == "/api/usage":
                self._json(200, usage.payload())
            elif path.startswith("/variants/"):
                name = unquote(path[len("/variants/") :])
                variants_root = (root / "variants").resolve()
                target = (variants_root / name).resolve()
                if (
                    variants_root not in target.parents
                    or not target.is_file()
                    or target.suffix != ".html"
                ):
                    self._error(404, "variant not found")
                    return
                self._serve_file(target, "text/html; charset=utf-8")
            elif path.startswith("/fonts/"):
                name = unquote(path[len("/fonts/") :])
                fonts_root = (root / "fonts").resolve()
                target = (fonts_root / name).resolve()
                if fonts_root not in target.parents or not target.is_file():
                    self._error(404, "font not found")
                    return
                ctype = (
                    "font/woff2"
                    if target.suffix == ".woff2"
                    else "application/octet-stream"
                )
                self._serve_file(target, ctype)
            elif path == "/api/records":
                self._json(
                    200,
                    {
                        "journal": str(journal),
                        "version": VERSION,
                        "records": dashboard_records(journal),
                    },
                )
            elif path.startswith("/api/records/"):
                op_id = unquote(path[len("/api/records/") :])
                found = (
                    find_intent(journal, op_id) if op_id and "/" not in op_id else None
                )
                if not found:
                    self._error(404, f"no record {op_id} in {journal}")
                    return
                intent, directory = found
                receipt = load_json(directory / "receipt.json")
                verify = load_json(directory / "verify.json")
                result = load_json(directory / "result.json")
                self._json(
                    200,
                    {
                        "journal": str(directory),
                        "intent": intent,
                        "receipt": receipt,
                        "verify": verify,
                        "result": result or decide(intent, receipt, verify),
                    },
                )
            else:
                self._error(404, f"not found: {path}")

        def do_POST(self):
            try:
                self._do_POST()
            except Exception:
                try:
                    self._error(500, "internal error")
                except Exception:
                    pass

        def _do_POST(self):
            path = urlparse(self.path).path
            match = re.match(r"^/api/records/([^/]+)/recover$", path)
            restore = re.match(r"^/api/sessions/(claude|opencode)/([^/]+)/restore$", path)
            rule = re.match(r"^/api/patterns/([0-9a-f]{16})/rule$", path)
            if not match and not restore and not rule:
                self._error(404, f"not found: {path}")
                return
            if not self._host_ok():
                self._error(403, "forbidden host")
                return
            if not self._origin_ok():
                self._error(403, "forbidden origin")
                return
            raw_length = self.headers.get("Content-Length")
            try:
                length = int(raw_length) if raw_length is not None else 0
            except (TypeError, ValueError):
                self._error(400, "invalid Content-Length")
                return
            if length < 0 or length > 65536:
                self._error(400, "invalid Content-Length")
                return
            raw = self.rfile.read(length) if length else b""
            if restore or rule:
                # A JSON body forces a CORS preflight, so no other site can launch.
                kind = (self.headers.get("Content-Type") or "").split(";")[0].strip()
                if kind.lower() != "application/json":
                    self._error(415, "expected application/json")
                    return
                try:
                    body = json.loads(raw or b"{}")
                    confirm = isinstance(body, dict) and body.get("confirm") is True
                    if rule and not (isinstance(body, dict) and "date" in body):
                        raise ValueError
                except ValueError:
                    self._error(400, "invalid JSON")
                    return
                if rule:
                    self._json(*insights.set_rule(rule.group(1), body["date"]))
                    return
                self._json(*sessions.restore(restore.group(1), unquote(restore.group(2)), confirm))
                return
            op_id = unquote(match.group(1))
            with _locks_guard:
                lock = _locks.setdefault(op_id, threading.Lock())
            with lock:
                status, record = recover_one(journal, op_id)
            if status == 404:
                self._error(404, f"no record {op_id} in {journal}")
                return
            if status == 409:
                self._json(
                    409,
                    {
                        "error": "replay is not blocked for this record",
                        "record": record,
                    },
                )
                return
            self._json(200, {"record": record})

    return DashboardHandler


def make_dashboard_server(
    journal: Path, host="127.0.0.1", port=8765, root=None, sessions=None
):
    root = Path(root).resolve() if root else Path(__file__).resolve().parent
    server = ThreadingHTTPServer(
        (host, port),
        _dashboard_handler(Path(journal).resolve(), root, sessions or SessionStore()),
    )
    server.daemon_threads = True
    return server


def cmd_serve(args) -> int:
    journal = Path(args.journal).expanduser().resolve()
    if str(args.host).strip().lower().strip("[]") not in (
        "127.0.0.1",
        "localhost",
        "::1",
    ):
        raise SystemExit(
            f"open-recovery serve: refusing non-loopback --host {args.host!r}; "
            "the dashboard is loopback-only"
        )
    try:
        server = make_dashboard_server(journal, args.host, args.port)
    except OSError as exc:
        raise SystemExit(
            f"open-recovery serve: could not bind {args.host}:{args.port} ({exc}). "
            f"Is serve already running? Open http://127.0.0.1:{args.port}/"
        )
    host, port = server.server_address[:2]
    safe_print(f"open-recovery dashboard http://{host}:{port}/")
    safe_print(f"  journal: {journal}")
    safe_print(
        "  Ctrl-C to stop. Loopback by default; Recover runs the recorded verifier."
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        safe_print()
    finally:
        server.server_close()
    return 0


# ------------------------------------------------------------------ app


def cmd_app(args) -> int:
    import app_window

    if args.at_sign_in:
        safe_print(app_window.set_at_sign_in(args.at_sign_in == "on"))
        return 0
    return app_window.run(Path(args.journal).expanduser().resolve(), args.after_crash)


# ---------------------------------------------------------------- entry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="open-recovery",
        description="Side-effect durability wrapper: INTENT -> EXECUTE -> RECEIPT -> VERIFY.",
    )
    parser.add_argument(
        "--version", action="version", version=f"open-recovery {VERSION}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="execute a command under a durable intent record")
    run.add_argument("--operation", help="human label for the side effect")
    run.add_argument(
        "--idempotency-key", help="key that makes replay detectable and refusable"
    )
    run.add_argument(
        "--verify",
        help="independent probe: exit 0 = applied, exit 1 = not applied, else inconclusive",
    )
    run.add_argument(
        "--verify-cwd", help="working directory for the verifier (defaults to --cwd)"
    )
    run.add_argument("--verify-timeout", type=int, default=120)
    run.add_argument(
        "--timeout",
        type=int,
        default=0,
        help="kill the child after N seconds (0 = no limit)",
    )
    run.add_argument("--cwd", help="working directory for the command")
    run.add_argument("--journal", default=str(default_journal()))
    run.add_argument(
        "--no-echo", action="store_true", help="do not stream the child's output"
    )
    run.add_argument(
        "--force",
        action="store_true",
        help="allow a run whose idempotency key is UNKNOWN",
    )
    run.add_argument("cmd", nargs=argparse.REMAINDER, help="command, after --")

    status = sub.add_parser("status", help="list records and their current state")
    status.add_argument("--journal", default=str(default_journal()))
    status.add_argument("--json", action="store_true")

    recover = sub.add_parser(
        "recover", help="verify records that ended without a result"
    )
    recover.add_argument("--journal", default=str(default_journal()))
    recover.add_argument("--op", nargs="*", help="only these record ids")
    recover.add_argument(
        "--recheck",
        action="store_true",
        help="re-run verification even if a result exists",
    )

    show = sub.add_parser("show", help="print one record")
    show.add_argument("op")
    show.add_argument("--journal", default=str(default_journal()))
    show.add_argument("--json", action="store_true")

    serve = sub.add_parser(
        "serve",
        help="serve the case-file dashboard from the journal (Recover runs the recorded verifier)",
    )
    serve.add_argument("--journal", default=str(default_journal()))
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)

    app = sub.add_parser("app", help="open the sessions page in its own window (used by Open Recovery.exe)")
    app.add_argument("--journal", default=str(default_journal()))
    app.add_argument("--after-crash", action="store_true",
                     help="open only if this PC stopped unexpectedly, once per crash")
    app.add_argument("--at-sign-in", choices=("on", "off"),
                     help="turn opening after a crash, at Windows sign-in, on or off")

    return parser


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()

    # Split at the first bare "--" so the child command is passed through
    # untouched while the wrapper's own flags are parsed normally.
    passthrough = []
    if "--" in argv:
        split = argv.index("--")
        passthrough = argv[split + 1 :]
        argv = argv[:split]

    args = parser.parse_args(argv)
    if args.command == "run":
        args.cmd = passthrough
        return cmd_run(args)
    if args.command == "status":
        return cmd_status(args)
    if args.command == "recover":
        return cmd_recover(args)
    if args.command == "show":
        return cmd_show(args)
    if args.command == "serve":
        return cmd_serve(args)
    if args.command == "app":
        return cmd_app(args)
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
