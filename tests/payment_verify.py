#!/usr/bin/env python3
"""Independent verifier for payment_server.py's ledger.

Asks the server's own ledger, not the client. Exit contract: 0 applied, 1 not
applied, 2 inconclusive.
"""

import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--key", required=True)
    args = parser.parse_args()

    target = Path(args.ledger)
    if not target.exists():
        print(
            json.dumps({"state": "not_applied", "evidence": "payment ledger missing"})
        )
        return 1

    try:
        with open(target, "r", encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle if line.strip()]
    except (OSError, ValueError) as exc:
        print(
            json.dumps(
                {"state": "unknown", "evidence": f"payment ledger unreadable: {exc}"}
            )
        )
        return 2

    matches = [row for row in rows if row.get("key") == args.key]
    if len(matches) == 1:
        print(
            json.dumps(
                {
                    "state": "applied",
                    "evidence": "server ledger holds exactly one charge for this key",
                }
            )
        )
        return 0
    if len(matches) > 1:
        print(
            json.dumps(
                {
                    "state": "unknown",
                    "evidence": f"server ledger holds {len(matches)} charges for this key",
                }
            )
        )
        return 2

    print(
        json.dumps(
            {
                "state": "not_applied",
                "evidence": "server ledger has no charge for this key",
            }
        )
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
