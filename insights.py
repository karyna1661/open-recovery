"""What agents keep getting wrong, and what you keep having to say. Read only, counted on this PC.

Failures: every saved action of Claude Code and OpenCode. An error is sorted by its wording and then dropped.
Patterns: short messages you sent with the same wording in several sessions. Their text is shown on the page,
          but never written to a file: the file that remembers counts holds only a fingerprint of each.
Nothing here understands meaning. Two sentences that mean the same are two wordings."""
import datetime, hashlib, json, os, re, sqlite3, threading, time, zlib
from collections import Counter
from pathlib import Path

from usage_totals import BAD, LATE, UsageStore, day_of, num, rows_in

CODE = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
FOLDER = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Open Recovery"
SHORT = 200  # longer messages are pasted text, not something you keep saying
OFTEN, SESSIONS, SHOWN = 3, 3, 20

KINDS = [(name, re.compile(words)) for name, words in (
    ("File not read first", r"has not been read|must read .{0,40}file"),
    ("File changed before the edit", r"modified since|changed since|has been (modified|changed)"),
    ("Text to replace not found", r"string to replace not found|oldstring not found|could not find (oldstring|old)|failed to find expected|verification failed"),
    ("Ran out of time", r"timed? ?out|timeout"),
    ("File or folder not found", r"no such file|not found: |does not exist|cannot find (the )?(path|file)|enoent|file not found"),
    ("Permission refused", r"permission|denied|rejected|not allowed|eperm|eacces|declined"),
    ("Command not found", r"command not found|not recognized"),
    ("Too much output", r"exceeds|too large|maximum allowed"),
    ("Wrong tool input", r"invalid (arguments|input|tool)|inputvalidation|schema|required parameter|expected .* received"),
    ("Python error", r"traceback|syntaxerror|unicode.*error"),
    ("Command ended with an error", r"^(<error>)?exit code [1-9]"),
    ("Interrupted", r"interrupted|abort|cancel"))]
BY_TOOL = {"bash": "Command failed", "powershell": "Command failed", "webfetch": "Web page did not load", "compress": "Context tool failed"}
VAGUE = {None, "Python error", "Command ended with an error"}


def kind_of(tool, error):
    if isinstance(error, dict):
        error = error.get("message")
    text = str(error)[:600].lower()
    kind = next((name for name, words in KINDS if words.search(text)), None)
    return BY_TOOL.get(str(tool).lower(), "Other tool failed") if kind in VAGUE else kind


def words_of(content):
    if isinstance(content, list):
        if any(isinstance(p, dict) and p.get("type") == "tool_result" for p in content):
            return ""
        content = " ".join(str(p.get("text") or "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return content.strip() if isinstance(content, str) and not content.lstrip().startswith(("<", "[Request interrupted by user")) else ""


def mark_of(text):
    """The fingerprint of a wording: capitals, spaces and punctuation do not matter. Empty for a long message."""
    plain = re.sub(r"\W+", " ", text.lower()).strip()
    return hashlib.sha256(plain.encode()).hexdigest()[:16] if plain and len(text) <= SHORT else ""


# Readers return actions {id: [month, kind of failure or None, tool]}, messages {id: [seconds, fingerprint, session]},
# the wordings behind the fingerprints, and the records they could not read.

def read_claude(path):
    acts, said, texts, skipped = {}, {}, {}, []
    helper = "subagents" in Path(path).parts
    for row in rows_in(path, b'"tool_use"', b'"tool_result"', b'"type":"user"', skipped=skipped):
        if row.get("type") not in ("user", "assistant"):  # Claude Code's own request logs repeat whole conversations
            continue
        message = row.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        try:
            for p in content if isinstance(content, list) else ():
                if not isinstance(p, dict):
                    continue
                if p.get("type") == "tool_use" and p["id"] not in acts:
                    acts[p["id"]] = [day_of(row["timestamp"])[:7], None, str(p.get("name"))]
                elif p.get("type") == "tool_result" and p.get("is_error"):
                    act = acts.setdefault(p["tool_use_id"], [day_of(row["timestamp"])[:7], None, "?"])
                    error = p.get("content")
                    if isinstance(error, list):
                        error = " ".join(str(x.get("text") or "") for x in error if isinstance(x, dict))
                    act[1] = kind_of(act[2], error)
            if row.get("type") == "user" and not (helper or row.get("isMeta") or row.get("isCompactSummary") or row.get("isSidechain")):
                text = words_of(content)
                if text:
                    mark = mark_of(text)
                    said[row["uuid"]] = [datetime.datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")).timestamp(), mark, str(row.get("sessionId"))]
                    texts.setdefault(mark, text)
        except BAD:
            skipped.append(row.get("uuid"))
    return acts, said, texts, skipped


def read_opencode(path, since=0, doubtful=()):
    acts, said, texts, skipped, newest = {}, {}, {}, [], since
    db = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True, timeout=5)

    def act(key, at, tool, state):
        state = state if isinstance(state, dict) else {}
        acts[key] = [day_of(at)[:7], kind_of(tool, state.get("error")) if state.get("status") == "error" else None, str(tool)]

    def say(key, at, text, sid):
        text = words_of(text)
        if text and sid not in helpers:
            mark = mark_of(text)
            said[key] = [at / 1000, mark, sid]
            texts.setdefault(mark, text)

    try:
        tables = {r[0] for r in db.execute("select name from sqlite_master where type='table'")}
        helpers = {r[0] for t in ("session", "session_v2") if t in tables for r in db.execute(f"select id from {t} where parent_id is not null")}
        if "session_message" in tables:
            for mid, sid, kind, at, changed, data in db.execute(
                    "select id, session_id, type, time_created, time_updated, data from session_message where type in ('user','assistant') and (time_updated >= ? or id in (select value from json_each(?)))",
                    (int(since), json.dumps(list(doubtful)))):
                newest = max(newest, num(changed))
                if kind == "assistant" and '"tool"' not in data:
                    continue
                try:
                    d = json.loads(data)
                    if kind == "user":
                        say(mid, at, d.get("text"), sid)
                        continue
                    for i, p in enumerate(d.get("content") or []):
                        if isinstance(p, dict) and p.get("type") == "tool":
                            act(f"{mid}.{i}", at, p.get("name") or p.get("tool"), p.get("state"))
                except BAD:
                    skipped.append(mid)
        if {"part", "message"} <= tables and (doubtful or not since):  # the older tables no longer change: only what was never moved, and what could not be read
            moved = "p.message_id not in (select id from session_message)" if "session_message" in tables else "1"
            for pid, sid, at, role, data in db.execute(
                    f"select p.id, p.session_id, p.time_created, case when json_valid(m.data) then json_extract(m.data,'$.role') end, p.data from part p join message m on m.id = p.message_id where {moved} and (? or p.id in (select value from json_each(?)))",
                    (not since, json.dumps(list(doubtful)))):
                try:
                    d = json.loads(data)
                    if d.get("type") == "tool":
                        act(pid, at, d.get("tool"), d.get("state"))
                    elif d.get("type") == "text" and role == "user" and not d.get("synthetic"):
                        say(pid, at, d.get("text"), sid)
                except BAD:
                    skipped.append(pid)
        return acts, said, texts, skipped, newest
    finally:
        db.close()


class InsightStore(UsageStore):
    def __init__(self, claude=None, opencode_db=None, backup=None, seen=FOLDER / "insights-seen.json", rules=FOLDER / "rules.json"):
        super().__init__(claude, opencode_db, backup=backup, seen=seen)
        self.rules, self._texts, self._rules_lock = Path(rules), {}, threading.Lock()

    def _files(self):
        yield "claude", next(iter(self._sources()))[2]  # also sessions that only the daily copy still has
        yield "opencode", [self.opencode_db] if self.opencode_db.exists() else []

    def _remembered(self):
        try:
            saved = json.loads(self.seen.read_text(encoding="utf-8"))
            return {p: c for p, c in saved["files"].items() if len(c) == 5} if saved["code"] == CODE else {}
        except BAD:
            return {}

    def _remember(self):
        try:
            self.seen.parent.mkdir(parents=True, exist_ok=True)
            new = self.seen.with_suffix(".new")
            new.write_text(json.dumps({"code": CODE, "files": self._cache}), encoding="utf-8")
            os.replace(new, self.seen)
        except OSError:
            pass

    def _count(self):
        """Actions and messages of both tools, each once, and what could not be read."""
        if self._cache is None:
            self._cache = self._remembered()
        acts, said, problems, changed, present = {}, {}, [], False, set()
        for tool, paths in self._files():
            unread = damaged = 0
            for path in paths:
                name = str(path)
                present.add(name)
                try:
                    stamp, was = self._stamp(path), self._cache.get(name)
                    if not was or was[0] != stamp:
                        if tool == "opencode":
                            a, s, texts, skipped, newest = read_opencode(path, max(0, was[3] - LATE) if was else 0, was[4] if was else ())
                            if was:
                                a, s = {**was[1], **a}, {**was[2], **s}
                        else:
                            (a, s, texts, skipped), newest = read_claude(path), 0
                        self._cache[name], changed = [stamp, a, s, newest, skipped], True
                        for mark, text in texts.items():
                            self._texts.setdefault(mark, text)
                except (*BAD, EOFError, zlib.error, sqlite3.Error):
                    self._cache.pop(name, None)
                    unread += 1
                    continue
                _, a, s, _, skipped = self._cache[name]
                damaged += len(skipped)
                for key, value in a.items():  # a continued session repeats earlier actions: a known failure wins
                    if key not in acts or value[1]:
                        acts[key] = value
                for key, value in s.items():
                    said.setdefault(key, (*value, name))
            if unread or damaged:
                problems.append({"tool": tool, "unread": unread, "files": len(paths), "skipped": damaged})
        for gone in set(self._cache) - present:
            del self._cache[gone]
            changed = True
        if changed:
            self._remember()
        return acts, said, problems

    def failures(self):
        with self._lock:
            acts, _, problems = self._count()
        months = [m["m"] for m in self._filled({a[0]: {} for a in acts.values()})]
        at, calls, kinds = {m: i for i, m in enumerate(months)}, [0] * len(months), {}
        for month, kind, tool in acts.values():
            calls[at[month]] += 1
            if kind:
                k = kinds.setdefault(kind, {"n": [0] * len(months), "tools": Counter()})
                k["n"][at[month]] += 1
                k["tools"][tool] += 1
        out = [{"name": name, "n": k["n"], "all": sum(k["n"]), "tools": k["tools"].most_common(3)} for name, k in kinds.items()]
        out.sort(key=lambda k: (-k["all"], k["name"]))
        return {"months": months, "calls": calls, "kinds": out, "problems": problems, "read_at": time.time()}

    def _wording(self, mark, places):
        """The text behind a fingerprint, looked up again after a restart."""
        if mark not in self._texts:
            for key, name in sorted(places, key=lambda p: (p[1] != str(self.opencode_db), os.path.getsize(p[1]) if os.path.exists(p[1]) else 0)):
                try:
                    if name == str(self.opencode_db):
                        db = sqlite3.connect(Path(name).as_uri() + "?mode=ro", uri=True, timeout=5)
                        try:
                            for table in ("session_message", "part"):
                                if db.execute("select 1 from sqlite_master where name=?", (table,)).fetchone():
                                    row = db.execute(f"select data from {table} where id=?", (key,)).fetchone()
                                    if row:
                                        self._texts.setdefault(mark, words_of(json.loads(row[0]).get("text")))
                        finally:
                            db.close()
                    else:
                        for row in rows_in(name, key.encode()):
                            if row.get("uuid") == key:
                                self._texts[mark] = words_of(row["message"]["content"])
                                break
                except (*BAD, EOFError, zlib.error, sqlite3.Error):
                    continue
                if mark in self._texts:
                    break
        return self._texts.get(mark) or "Wording not found"

    def _repeats(self, said):
        by = {}
        for key, (at, mark, sid, name) in said.items():
            if mark:
                by.setdefault(mark, []).append((at, sid, key, name))
        often = [(mark, v) for mark, v in by.items() if len(v) >= OFTEN and len({x[1] for x in v}) >= SESSIONS]
        return sorted(often, key=lambda x: (-len(x[1]), x[0]))

    def read_rules(self):
        """{fingerprint: date}. A file that exists but cannot be read is an error, so it is never written over."""
        try:
            rules = json.loads(self.rules.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if not isinstance(rules, dict) or not all(isinstance(v, str) and datetime.date.fromisoformat(v).isoformat() == v for v in rules.values()):
            raise ValueError("rules.json is damaged")
        return rules

    def patterns(self, now=None):
        now = now or time.time()
        with self._lock:
            _, said, problems = self._count()
            try:
                rules = self.read_rules()
            except (OSError, ValueError):
                rules, problems = {}, problems + [{"tool": "rules", "unread": 1, "files": 1, "skipped": 0}]
            often = self._repeats(said)
            shown = often[:SHOWN] + [x for x in often[SHOWN:] if x[0] in rules]  # one with a rule stays, however rare it gets
            items = [self._item(mark, v, rules.get(mark), now) for mark, v in shown]
        return {"items": items, "more": len(often) - len(shown), "messages": len(said), "problems": problems, "read_at": now}

    def _item(self, mark, v, rule, now):
        times, week = sorted(x[0] for x in v), 7 * 86400
        item = {"id": mark, "text": self._wording(mark, [(x[2], x[3]) for x in v]), "n": len(v), "sessions": len({x[1] for x in v}),
                "first": day_of(times[0] * 1000), "last": day_of(times[-1] * 1000), "rule": rule}
        if not rule:
            item["week"] = len(times) / max(1, (now - times[0]) / week)
            return item
        start = datetime.datetime.fromisoformat(rule).timestamp()
        before = [t for t in times if t < start]
        item["before"] = len(before) / max(1, (start - times[0]) / week) if before else None
        item["since"] = len(times) - len(before)
        item["after"] = item["since"] / ((now - start) / week) if now - start >= week else None  # under a week says nothing yet
        return item

    def set_rule(self, mark, date):
        """Save or remove the day you made a rule. Returns an HTTP status and a body."""
        if date is not None:
            try:
                if not isinstance(date, str) or datetime.date.fromisoformat(date).isoformat() != date or not "2020-01-01" <= date <= datetime.date.today().isoformat():
                    raise ValueError
            except ValueError:
                return 400, {"error": "Choose a date up to today."}
        with self._rules_lock:
            try:
                rules = self.read_rules()
                if date is None:
                    rules.pop(mark, None)
                else:
                    rules[mark] = date
                self.rules.parent.mkdir(parents=True, exist_ok=True)
                new = self.rules.with_suffix(".new")
                new.write_text(json.dumps(rules, indent=1), encoding="utf-8")
                os.replace(new, self.rules)
            except (OSError, ValueError):
                return 500, {"error": "The date could not be saved."}
        return 200, {"id": mark, "rule": date}
