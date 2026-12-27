#!/usr/bin/env python3
"""Payment client: POST, then record that the response was received.

If this process is killed while the server is sleeping, the payment has been
applied but `--record` is never written. That is the lost-acknowledgement case.
"""

import argparse
import json
import time
import urllib.request
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--amount", type=float, default=42.0)
    parser.add_argument("--record", required=True)
    args = parser.parse_args()

    body = json.dumps({"key": args.key, "amount": args.amount}).encode("utf-8")
    request = urllib.request.Request(
        args.url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = response.read().decode("utf-8")

    Path(args.record).write_text(
        json.dumps({"key": args.key, "response": payload, "received_at": time.time()}),
        encoding="utf-8",
    )
    print("RESPONSE_RECEIVED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
