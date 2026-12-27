"""Tokens and cost per month, counted from what each tool saved on this PC. Read only.

Only totals leave this file: never a message, a command or a session title.
Claude Code saves tokens but no money, so its cost is those tokens at Anthropic's API prices.
OpenCode and Cline save their own cost. Codex saves none.
Cursor and Antigravity are left out: they do not save usable token counts."""
import datetime, gzip, hashlib, json, os, re, sqlite3, threading, time, zlib
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

# Dollars per million tokens: input, 5-minute cache write, 1-hour cache write, cache read, output.
PRICES_FROM = "27 December 2026"  # platform.claude.com/docs/en/about-claude/pricing
PRICES = {
    "fable-5-2": (8, 10, 16, .2, 40), "fable-5-1": (10, 12.5, 20, .25, 50), "fable-5": (10, 12.5, 20, 1, 50),
    **dict.fromkeys(("opus-5-6", "opus-5-5"), (4, 5, 8, .2, 20)),
    **dict.fromkeys(("opus-5", "opus-4-8", "opus-4-7", "opus-4-6", "opus-4-5"), (5, 6.25, 10, .5, 25)),
    **dict.fromkeys(("sonnet-5-6", "sonnet-5-5"), (2, 2.5, 4, .1, 10)), "sonnet-5": (2, 2.5, 4, .2, 10),
    **dict.fromkeys(("sonnet-4-6", "sonnet-4-5"), (3, 3.75, 6, .3, 15)), "haiku-4-5": (1, 1.25, 2, .1, 5),
}
HAIKU = ((.1, .125, .2, .01, .5), (.5, .625, 1, .05, 2.5))  # Haiku 5.5: prompts up to 100,000 tokens, and longer
SEARCH = 0.01  # dollars per web search
CODE = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()  # new code or prices: count everything again
SEEN = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Open Recovery" / "usage-seen.json"
BAD = (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError)


def num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def split(u):
    """Claude's usage record as (input, 5-minute write, 1-hour write, cache read, output)."""
    made = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
    hour = num(made.get("ephemeral_1h_input_tokens"))
    return (num(u.get("input_tokens")), max(0, num(u.get("cache_creation_input_tokens")) - hour), hour,
            num(u.get("cache_read_input_tokens")), num(u.get("output_tokens")))


def price(model, u):
    """Dollars at API prices, or None for a model that is not in the list."""
    name = re.sub(r"(\[1m\]|-\d{8})+$", "", str(model)).removeprefix("claude-")
    t = split(u)
    rate = HAIKU[sum(t[:4]) > 100_000] if name == "haiku-5-5" else PRICES.get(name)
    if rate is None:
        return None
    cost = sum(n * r for n, r in zip(t, rate)) / 1e6
    if u.get("speed") == "fast":
        cost *= 2
    if u.get("inference_geo") == "us":
        cost *= 1.1
    web = u.get("server_tool_use") if isinstance(u.get("server_tool_use"), dict) else {}
    return cost + num(web.get("web_search_requests")) * SEARCH


def day_of(value):
    if isinstance(value, str):
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")
    return datetime.datetime.fromtimestamp(value / 1000).strftime("%Y-%m-%d")


@lru_cache(4096)
def folder_name(path):
    if not path:
        return "Folder not saved"
    path = str(path).replace("\\", "/").rstrip("/")
    name = path.rsplit("/", 1)[-1] or path
    return name + " (home folder)" if path.lower() == str(Path.home()).replace("\\", "/").lower() else name


def rows_in(path, *needles, skipped=None):
    """JSON lines that contain one of the needles. Damaged ones go into `skipped`, except a last line still being written."""
    with (gzip.open if str(path).endswith(".gz") else open)(path, "rb") as f:
        for number, line in enumerate(f):
            whole = line.rstrip()
            if whole and not whole.endswith(b"}"):  # cut off, so nobody can tell what it was
                if skipped is not None and line.endswith(b"\n"):
                    skipped.append(number)
            elif any(n in line for n in needles):
                try:
                    row = json.loads(line)
                except ValueError:
                    if skipped is not None and line.endswith(b"\n"):
                        skipped.append(number)
                    continue
                if isinstance(row, dict):
                    yield row


# Each reader returns its rows and a list of the records it could not read. Rows are {key: (day, folder, model, new input, read again, written, cost or None)}.
# The key is what makes a reply unique, so a copy of it in another file counts once.

def read_claude(path):
    out, start, skipped = {}, None, []
    for row in rows_in(path, b'"usage"', b'"cwd"', skipped=skipped):
        start = start or row.get("cwd")
        m = row.get("message")
        if row.get("type") != "assistant" or not isinstance(m, dict) or not isinstance(m.get("usage"), dict) or m.get("model") == "<synthetic>":
            continue
        try:
            t = split(m["usage"])
            key = (m.get("id"), row.get("requestId"))
            if key == (None, None):  # nothing to recognise a repeat by
                key = (str(path), len(out))
            if key not in out or t[4] >= out[key][5]:  # a reply is saved several times while it is being written
                out[key] = (day_of(row["timestamp"]), start, str(m.get("model")).removeprefix("claude-"), sum(t[:3]), t[3], t[4], price(m.get("model"), m["usage"]))
        except BAD:
            skipped.append(row.get("uuid"))
    return out, skipped


def read_codex(path):
    out, model, cwd, last, skipped = {}, "Model not saved", None, None, []
    for row in rows_in(path, b'"turn_context"', b'"token_count"', skipped=skipped):
        p = row.get("payload")
        if not isinstance(p, dict):
            continue
        if row.get("type") == "turn_context":
            model, cwd = p.get("model") or model, p.get("cwd") or cwd
        elif p.get("type") == "token_count" and isinstance(p.get("info"), dict):
            try:
                total, u = json.dumps(p["info"].get("total_token_usage"), sort_keys=True), p["info"]["last_token_usage"]
                if total == last:  # the same count, reported again
                    continue
                last = total
                cached = num(u.get("cached_input_tokens"))
                out[row["timestamp"], total] = (day_of(row["timestamp"]), cwd, model, num(u.get("input_tokens")) - cached, cached, num(u.get("output_tokens")), None)
            except BAD:
                skipped.append(row.get("timestamp"))
    return out, skipped


def read_cline(path):
    out, cost, cwd, skipped = {}, None, None, []
    with open(path, encoding="utf-8") as f:
        messages = json.load(f).get("messages") or []
    try:
        about = json.loads(Path(str(path).replace(".messages.json", ".json")).read_text(encoding="utf-8"))
        cwd, cost = about.get("cwd"), about["metadata"].get("totalCost")
    except BAD:
        pass
    for m in messages:
        if not isinstance(m, dict) or not m.get("metrics"):
            continue
        try:
            u = m["metrics"]
            read = num(u.get("cacheReadTokens"))
            out[str(path), m["id"]] = (day_of(m["ts"]), cwd, str((m.get("modelInfo") or {}).get("id")), num(u.get("inputTokens")) - read, read, num(u.get("outputTokens")), 0 if isinstance(cost, (int, float)) else None)
        except BAD:
            skipped.append(str(m.get("id")))
    if out and num(cost):  # Cline saves one cost for the session: it goes with the last reply
        key = list(out)[-1]
        out[key] = out[key][:6] + (cost,)
    return out, skipped


# One call per record: asking for each value on its own reads the whole record again every time.
PICK = "json_extract(data,'$.role','$.modelID','$.model.id','$.path.cwd','$.cost','$.tokens')"


LATE = 10 * 60 * 1000  # a record can be written a little after its own time, so the last ten minutes are read again


def read_opencode(path, since=0, doubtful=()):
    """Records changed at or after `since`, those it could not read, and the newest change seen.
    The `doubtful` ones, unreadable last time, are tried again whatever their age."""
    db = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        tables = {r[0] for r in db.execute("select name from sqlite_master where type='table'")}
        folders, found, out, newest, skipped = {}, [], {}, since, []
        for name in ("session", "session_v2"):
            if name in tables:
                folders.update(db.execute(f"select id, directory from {name}"))
        fresh, again = f"(time_updated >= {int(since)} or id in (select value from json_each(?)))", (json.dumps(list(doubtful)),)
        if "session_message" in tables:
            found.append(f"select id, session_id, time_created, time_updated, {PICK} from session_message where type='assistant' and {fresh}")
        if "message" in tables:  # the older table: only what was never moved to the new one
            moved = "id not in (select id from session_message)" if "session_message" in tables else "1"
            found.append(f"select id, session_id, time_created, time_updated, {PICK} from message where {moved} and {fresh}")
        for number, query in enumerate(found):
            try:
                rows = db.execute(query, again).fetchall()
            except sqlite3.OperationalError as exc:
                if "JSON" not in str(exc):
                    raise
                rows = db.execute(query.replace(PICK, f"case when json_valid(data) then {PICK} end"), again).fetchall()  # slower, skips damaged records
            for mid, sid, at, changed, picked in rows:
                newest = max(newest, num(changed))
                try:
                    role, model, model_id, cwd, cost, t = json.loads(picked)
                    if number + ("session_message" not in tables) and role != "assistant":
                        continue
                    t = t or {}
                    cache = t.get("cache") or {}
                    row = (num(t.get("input")) + num(cache.get("write")), num(cache.get("read")), num(t.get("output")) + num(t.get("reasoning")))
                    if any(row) or num(cost):
                        out[mid] = (day_of(at), folders.get(sid) or cwd, str(model or model_id), *row, cost if isinstance(cost, (int, float)) else None)
                except BAD:
                    skipped.append(mid)
        return out, skipped, newest
    finally:
        db.close()


class UsageStore:
    def __init__(self, claude=None, opencode_db=None, codex=None, cline=None, backup=None, seen=SEEN):
        home = Path.home()
        self.claude = Path(claude or os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")
        self.opencode_db = Path(opencode_db or Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share") / "opencode/opencode.db")
        self.codex = Path(codex or os.environ.get("CODEX_HOME") or home / ".codex")
        self.cline = Path(cline or home / ".cline")
        self.backup = Path(backup or home / ".scratch/session-durability/claude-sessions")
        self.seen, self._cache, self._lock = Path(seen), None, threading.Lock()

    def _sources(self):
        """Per tool: the files to read, and how."""
        projects, saved = self.claude / "projects", self.backup / "files"
        live = list(projects.rglob("*.jsonl"))
        have = {p.relative_to(projects).as_posix().lower() for p in live}
        # A session Claude Code no longer has still counts, from the daily copy.
        gone = [p for p in saved.rglob("*.jsonl.gz") if p.relative_to(saved).as_posix()[:-3].lower() not in have]
        yield "claude", read_claude, live + gone
        yield "opencode", read_opencode, [self.opencode_db] if self.opencode_db.exists() else []
        yield "codex", read_codex, [p for d in ("sessions", "archived_sessions") for p in sorted((self.codex / d).rglob("*.jsonl"))]
        yield "cline", read_cline, sorted((self.cline / "data/sessions").glob("*/*.messages.json"))

    def _stamp(self, path):
        stamps = []
        for p in (path, Path(str(path) + "-wal")):
            try:
                s = p.stat()
                stamps.append([s.st_mtime_ns, s.st_size])
            except FileNotFoundError:
                stamps.append(None)
        return stamps

    def _read(self, reader, paths):
        """Every reply one tool saved, how many of its files could not be read, and how many records in the others."""
        replies, unread, damaged = {}, 0, 0
        for path in paths:
            try:
                stamp, was = self._stamp(path), self._cache.get(str(path))
                if not was or was[0] != stamp:
                    if path == self.opencode_db:  # one large file: only its new and changed records
                        rows, skipped, newest = reader(path, max(0, was[2] - LATE) if was else 0, was[3] if was else ())
                        rows = {**(was[1] if was else {}), **rows}
                    else:
                        (rows, skipped), newest = reader(path), 0
                    self._cache[str(path)] = [stamp, rows, newest, skipped]
                damaged += len(self._cache[str(path)][3])
            except (*BAD, EOFError, zlib.error, sqlite3.Error):
                self._cache.pop(str(path), None)
                unread += 1
                continue
            for key, row in self._cache[str(path)][1].items():
                if key not in replies or row[5] > replies[key][5]:
                    replies[key] = row
        return replies, unread, damaged

    def _remembered(self):
        """What was counted before the app last closed: numbers, model and folder names. Anything odd is counted again."""
        try:
            saved = json.loads(self.seen.read_text(encoding="utf-8"))
            if saved["code"] != CODE:
                return {}
            whole = lambda k: tuple(k) if isinstance(k, list) else k
            return {path: [stamp, {whole(k): tuple(row) for k, row in rows if len(row) == 7}, newest, skipped] for path, (stamp, rows, newest, skipped) in saved["files"].items()}
        except BAD:
            return {}

    def _remember(self):
        try:
            self.seen.parent.mkdir(parents=True, exist_ok=True)
            new = self.seen.with_suffix(".new")
            new.write_text(json.dumps({"code": CODE, "files": {p: [s, list(rows.items()), n, bad] for p, (s, rows, n, bad) in self._cache.items()}}), encoding="utf-8")
            os.replace(new, self.seen)
        except OSError:
            pass  # the next start counts everything again

    def payload(self):
        with self._lock:
            if self._cache is None:
                self._cache = self._remembered()
            before = {p: c[0] for p, c in self._cache.items()}
            sources, months, problems = list(self._sources()), {}, []
            for gone in set(self._cache) - {str(p) for _, _, paths in sources for p in paths}:
                del self._cache[gone]
            with ThreadPoolExecutor(len(sources)) as pool:  # most of the wait is the disk, so the tools are read side by side
                results = list(pool.map(lambda s: self._read(s[1], s[2]), sources))
            if {p: c[0] for p, c in self._cache.items()} != before:
                self._remember()
            for (tool, _, paths), (replies, unread, damaged) in zip(sources, results):
                if unread or damaged:
                    problems.append({"tool": tool, "unread": unread, "files": len(paths), "skipped": damaged})
                for row in replies.values():
                    self._add(months, tool, row)
            return {"months": self._filled(months), "problems": problems, "read_at": time.time(), "prices_from": PRICES_FROM}

    @staticmethod
    def _add(months, tool, row):
        day, folder, model, new, read, wrote, cost = row
        total = new + read + wrote
        x = months.setdefault(day[:7], {}).setdefault(tool, {"in": 0, "read": 0, "out": 0, "cost": None, "unpriced": 0, "first": day, "days": {}, "proj": {}, "models": {}})
        x["in"] += new
        x["read"] += read
        x["out"] += wrote
        x["first"] = min(x["first"], day)
        for part, key in (("days", str(int(day[8:]))), ("proj", folder_name(folder))):
            x[part][key] = x[part].get(key, 0) + total
        m = x["models"].setdefault(model, [0, None])
        m[0] += total
        if cost is None:
            x["unpriced"] += total
        else:
            x["cost"], m[1] = (x["cost"] or 0) + cost, (m[1] or 0) + cost

    @staticmethod
    def _filled(months):
        """Every month from the first to the last, so a quiet one shows as empty instead of missing."""
        out = []
        if months:
            y, m = map(int, min(months).split("-"))
            while f"{y}-{m:02}" <= max(months):
                key = f"{y}-{m:02}"
                out.append({"m": key, "t": months.get(key, {})})
                y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return out
