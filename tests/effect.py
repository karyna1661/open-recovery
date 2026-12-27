#!/usr/bin/env python3
"""A stand-in for a non-idempotent side effect.

Modes exist so the drill can crash on either side of the effect:

  write              append a row, exit 0
  write-then-sleep   append a row, say so, then sleep (effect already applied)
  sleep-then-write   sleep first, then append (effect not yet applied)

Each row is fsynced before the process reports EFFECT_WRITTEN, so a kill after
that line leaves a durable artifact that an independent verifier can find.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path


def append_row(path: Path, key: str) -> None:
    row = {"key": key, "pid": os.getpid(), "written_at": time.time()}
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode",
        choices=["write", "write-then-sleep", "sleep-then-write"],
        required=True,
    )
    parser.add_argument("--file", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--sleep", type=float, default=60.0)
    args = parser.parse_args()

    target = Path(args.file)

    if args.mode == "sleep-then-write":
        print("SLEEPING_BEFORE_EFFECT", flush=True)
        time.sleep(args.sleep)
        append_row(target, args.key)
        print("EFFECT_WRITTEN", flush=True)
        return 0

    append_row(target, args.key)
    print("EFFECT_WRITTEN", flush=True)

    if args.mode == "write-then-sleep":
        time.sleep(args.sleep)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
