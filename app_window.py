"""Open Recovery as an app: one hidden local server, one window, no terminal.

Open Recovery.exe runs `pythonw open_recovery.py app`. The server listens on this
PC only and stops by itself about half an hour after the last window closes.
"""

from __future__ import annotations

import ctypes
import json
import http.client
import os
import socket
import subprocess
import threading
import time
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORTS = range(8765, 8770)
# Browsers remember zoom per address. 127.0.0.1 is shared with every other local page, and one
# left at 25% made this app unreadable. *.localhost always means this PC, so nothing else can use it.
HOST = "open-recovery.localhost"
VERSION = 8  # raise it when a running older copy could not serve the new page
HOME = "/"
IDLE_LIMIT = 1800  # seconds without a request. An open window asks every 60, but a hidden one can be slowed
RUN_KEY, RUN_NAME = r"Software\Microsoft\Windows\CurrentVersion\Run", "Open Recovery"
EXE = ROOT / "Open Recovery.exe"
STATE = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Open Recovery" / "last-shown.json"


def ours(port, root=ROOT, timeout=3):
    """True only when this same app folder answers on the port."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        # Windows takes 2 s to refuse a closed port. A listening one connects at once.
        socket.create_connection(("127.0.0.1", port), 0.5).close()
        with opener.open(f"http://127.0.0.1:{port}/api/ping", timeout=timeout) as reply:
            body = json.loads(reply.read(4096))
        return body.get("app") == "open-recovery" and body.get("root") == str(root) and body.get("version") == VERSION
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False


def taken_on_ipv6(port):
    try:
        socket.create_connection(("::1", port), 0.3).close()
        return True
    except OSError:
        return False


class AppServer(ThreadingHTTPServer):
    # On Windows, address reuse lets two programs hold one port. Refuse that.
    allow_reuse_address = os.name != "nt"
    daemon_threads = True


def bind(handler, ports=PORTS):
    """(server, port). server is None when this app is already running there."""
    with ThreadPoolExecutor(len(ports)) as pool:
        running = [p for p, mine in zip(ports, pool.map(ours, ports)) if mine]
    if running:
        return None, running[0]
    for port in ports:
        if taken_on_ipv6(port):  # the browser may try ::1 first and show that program
            continue
        try:
            server = AppServer(("127.0.0.1", port), handler)
            return server, server.server_address[1]
        except OSError:
            if ours(port):  # another start won the race
                return None, port
    raise RuntimeError("Ports 8765 to 8769 are all in use by other programs.")


def browser():
    for base in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
        for tail in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe"):
            path = Path(os.environ.get(base) or "C:/") / tail
            if path.is_file():
                return path
    return None


def open_window(url):
    program = browser()
    if program:
        subprocess.Popen([str(program), f"--app={url}", "--window-size=1280,860", "--start-maximized"])
    else:
        webbrowser.open(url)


def should_show(crash, state=STATE):
    """Once per crash, known by the time Windows logged it. If the log never
    answered, once per start: a window nobody needed beats a missed crash."""
    if crash["known"] and not crash["unexpected"]:
        return False
    try:
        last = json.loads(state.read_text(encoding="utf-8"))
        if crash["known"]:
            return last["event"] != crash["event"]
        return abs(last["boot"] - crash["boot"]) > 120
    except (OSError, ValueError, KeyError, TypeError):
        return True


def remember(crash, state=STATE):
    try:
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({"event": crash["event"], "boot": crash["boot"]}), encoding="utf-8")
    except OSError:
        pass  # worst case it opens once more; never lose the window that is open


def look_for_crash(check, pause, tries=5):
    """The Windows log can lag or time out just after a start, so ask again."""
    for left in range(tries, 0, -1):
        crash = check()
        fresh = crash["boot"] and time.time() - crash["boot"] < 600
        if crash["unexpected"] or left == 1 or (crash["known"] and not (fresh and left == tries)):
            return crash
        pause(15)


def with_stops(crash, read):
    """The crash already found. Only a missing stop time is asked for again, so a slow log can't hide the crash."""
    return crash if crash.get("stops") is not None else {**crash, "stops": read()}


def stop_when_idle(server, limit=IDLE_LIMIT, step=15):
    # Counts its own steps, not the clock, so a PC waking from sleep is not "idle".
    seen, quiet = None, 0
    while quiet < limit:
        time.sleep(step)
        now = getattr(server, "requests_seen", 0)
        quiet, seen = (quiet + step, seen) if now == seen else (0, now)
    server.shutdown()


def set_at_sign_in(on, key=RUN_KEY, exe=EXE):
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as run:
        if on:
            if not exe.is_file():
                raise SystemExit(f"{exe} is missing. Build it first: app\\build.cmd")
            winreg.SetValueEx(run, RUN_NAME, 0, winreg.REG_SZ, f'"{exe}" --after-crash')
            return "On. After a crash, Open Recovery opens when you sign in."
        try:
            winreg.DeleteValue(run, RUN_NAME)
        except FileNotFoundError:
            pass
        return "Off. Open Recovery opens only when you double-click it."


def tell_user(words):
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(None, words, "Open Recovery", 0x10)


def run(journal, after_crash=False, show=open_window, state=STATE, ports=PORTS,
        check=None, pause=time.sleep, idle=stop_when_idle, tell=tell_user):
    try:
        from open_recovery import _dashboard_handler
        from session_recovery import SessionStore, last_shutdown, read_stops

        crash, store = None, SessionStore()
        if after_crash:
            crash = look_for_crash(check or last_shutdown, pause)
            if not should_show(crash, state):
                return 0
            if crash["known"]:
                store = SessionStore(crash=lambda: with_stops(crash, read_stops))
        server, port = bind(_dashboard_handler(journal, ROOT, store), ports)
        if server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        show(f"http://{HOST}:{port}{HOME}")
        if crash:
            remember(crash, state)
        if server:
            idle(server)
            server.server_close()
        return 0
    except Exception as exc:  # no terminal, so say it in a window
        tell(f"Open Recovery could not start.\n\n{exc}")
        return 3  # the exe reads 3 as "already told"
