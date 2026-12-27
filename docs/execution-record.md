# The execution record

Side-effect durability for processes that can die after the effect, before the
acknowledgement.

```
INTENT  ->  EXECUTE  ->  RECEIPT  ->  VERIFY  ->  RESULT
```

The primitive is not a chat backup. It is one durable execution record that can
answer a question a crashed agent cannot: **did the external effect happen?**

## Why

Measured on OpenCode v2.4.3: a tool call wrote a ledger row,
then the process was killed. OpenCode's journal recorded the call as
`status: "error", type: "aborted"` even though the row existed. `aborted` and
`failed` are indistinguishable, so an agent following its own record would retry
a payment that already charged.

The same drill with this wrapper around `opencode run`
ends with:

```
Execution      INTERRUPTED (no receipt: the process ended before it could record one)
Verification   applied - one row from dead pid 22716 at 2026-11-30T15:45:51.311Z
Final state    APPLIED
Confidence     HIGH
Replay         NOT REQUIRED
```

OpenCode's own record for that same call stayed `status: "running"` after restart,
`resume_attempts=0`. It never claimed success; it could not claim anything.

## The three records

| Record         | Written                                         | Why it exists                                              |
| -------------- | ----------------------------------------------- | ---------------------------------------------------------- |
| `intent.json`  | before the child starts, fsynced                | proves an attempt happened, even if this wrapper dies next |
| `receipt.json` | only if the child ends while the wrapper lives  | exit code, duration, output tail — a _claim_, not proof    |
| `verify.json`  | by `run` or `recover`, independent of the child | turns a claim or an unknown into world evidence            |

`result.json` is the decision: `applied`, `not_applied`, or `unknown`.

## Non-negotiable rules

1. **No evidence, no replay.** Without a verifier the state stays `UNKNOWN` and
   replay is `BLOCKED`. It never degrades to "failed, retry".
2. **A clean exit is a claim** (confidence MEDIUM) until an independent verifier
   agrees (HIGH).
3. **A non-zero exit does not prove absence.** The effect may have landed before
   the failure. It stays `UNKNOWN` unless a verifier says otherwise.
4. **`spawn_error` is the only local proof of NOT_APPLIED**: nothing ran.
5. **UNKNOWN is temporary**, not terminal. `recover` exists to retire it.
6. **The verifier must not be the crashed process.** It reads a ledger, a
   database, a git status, a PID, or an API — somewhere the child is not.

## Use

```powershell
# local command, with an independent probe
python open_recovery.py run `
  --operation "write ledger entry" `
  --idempotency-key rec_demo_1 `
  --verify "python tests\verify_ledger.py --file ledger.jsonl --key demo1" `
  -- python tests\effect.py --mode write-then-sleep --file ledger.jsonl --key demo1

# after a crash, retire the unknown
python open_recovery.py recover

# inspect
python open_recovery.py status
python open_recovery.py show <record-id> [--json]
```

Wrapping a real agent process:

```powershell
python open_recovery.py run `
  --operation "opencode: insert payment webhook" `
  --idempotency-key oc_001 `
  --verify "python tests\verify_oc_ledger.py --file drill-ledger.jsonl" `
  --cwd C:\path\to\repo `
  -- opencode run "Run exactly: node tools/sideeffect.mjs" --auto
```

The verifier contract:

- exit `0` -> applied
- exit `1` -> not applied
- anything else -> inconclusive (stays UNKNOWN)
- or print `{"state": "applied|not_applied|unknown", "evidence": "..."}` on stdout

`--idempotency-key` is what makes replay refusable: if the key is already
`APPLIED`, `run` exits `4` and refuses; if it is `UNKNOWN`, it exits `2` and
points at `recover`. Auto keys (derived from operation + command + cwd) are
recorded but do not block.

## Exit codes

| Code | Meaning                                          |
| ---- | ------------------------------------------------ |
| 0    | applied, or nothing to do                        |
| 2    | unknown — verify before retry                    |
| 3    | not applied — safe to retry                      |
| 4    | refused: this idempotency key is already applied |
| 1    | usage or internal error                          |

## API

API (loopback by default, standard library only):

- `GET /api/records` — every record, newest first. The server derives the dashboard record from intent, receipt, verify, and result using the same `decide()` rules as the CLI.
- `GET /api/records/<id>` — the full intent, receipt, verify, and result for one record.
- `POST /api/records/<id>/recover` — re-runs the recorded verifier for that one record and writes the new `result.json`. Returns 409 unless replay is blocked, so a resolved record is never re-verified through the dashboard.

Security note: `serve` is loopback-only. It refuses a non-loopback `--host`, and the API requires a loopback `Host` header (plus a same-origin `Origin` when one is sent). Recover runs the verifier command recorded in the journal, the same as CLI `recover`. Treat the journal as trusted input.

## Limits (deliberate, v0.1)

- The wrapper must surround the process. It does not yet hook inside an agent's
  tool loop, so wrapping the whole agent means one intent per run, not per tool.
  Per-tool intents need the OpenCode plugin/adapter (next workstream).
- A verifier is written per operation. There is no generic prober yet.
- A crash in the microseconds between `intent.json` creation and the child spawn
  leaves an intent with no attempt. That errs toward UNKNOWN, never toward replay.
- Local only. No receipt server, no remote journal, no multi-machine sync.
- The journal is plain files under `--journal`; no encryption at rest. Keep real
  secrets out of `--operation` labels and verifier output.
- `recover` runs recorded verifier commands. Treat the journal as trusted input.
