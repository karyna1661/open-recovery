#!/usr/bin/env python3
"""Local payment stub.

The effect is applied and fsynced BEFORE the response is written, then the
handler sleeps for --delay seconds. A client killed during that sleep has no
idea whether the payment went through, but the server's ledger knows.
"""

import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LEDGER = None
DELAY = 3.0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # keep drill output clean
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            self.send_response(400)
            self.end_headers()
            return

        key = body.get("key")
        row = {"key": key, "amount": body.get("amount"), "applied_at": time.time()}
        with open(LEDGER, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

        # The effect is durable now. Losing the client here is the whole point.
        time.sleep(DELAY)

        payload = json.dumps({"status": "charged", "key": key}).encode("utf-8")
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if self.path != "/health":
            self.send_response(404)
            self.end_headers()
            return
        payload = b'{"ok":true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main():
    global LEDGER, DELAY
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--delay", type=float, default=3.0)
    args = parser.parse_args()
    LEDGER = args.ledger
    DELAY = args.delay
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.daemon_threads = True
    server.serve_forever()


if __name__ == "__main__":
    main()
