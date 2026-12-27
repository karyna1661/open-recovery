#!/usr/bin/env python3
"""Independent verifier for effect.py's ledger.

Exit contract: 0 = applied, 1 = not applied, 2 = inconclusive.
"""

import argparse
import json
import os
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--key", required=True)
    args = parser.parse_args()

    target = Path(args.file)
    if not target.exists():
        print(
            json.dumps(
                {"state": "not_applied", "evidence": "ledger file does not exist"}
            )
        )
        return 1

    try:
        with open(target, "r", encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle if line.strip()]
    except (OSError, ValueError) as exc:
        print(json.dumps({"state": "unknown", "evidence": f"ledger unreadable: {exc}"}))
        return 2

    matches = [row for row in rows if row.get("key") == args.key]
    if len(matches) == 1:
        print(
            json.dumps(
                {
                    "state": "applied",
                    "evidence": f"1 ledger row for key (pid {matches[0].get('pid')})",
                }
            )
        )
        return 0
    if len(matches) > 1:
        print(
            json.dumps(
                {
                    "state": "unknown",
                    "evidence": f"{len(matches)} duplicate ledger rows for key",
                }
            )
        )
        return 2

    print(json.dumps({"state": "not_applied", "evidence": "no ledger row for key"}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
