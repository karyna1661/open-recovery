#!/usr/bin/env python3
"""Daily copy of the Claude Code sessions to a folder on this PC.

    files/   the newest copy of every file
    older/   what a file was before it was shortened or rewritten, and copies that went bad
    list.json  the fingerprint of every one of them
Every run compares every copy with its fingerprint, also of sessions Claude Code no longer has.
Nothing in the copy is ever deleted. VERIFIED means that everything saved so far is still as it was saved.
The copy is not encrypted, and it is on the same disk, so it does not protect against losing the disk.

    python session_backup.py                       copy now
    python session_backup.py --restore-to FOLDER   unpack everything into a new, empty folder
OpenCode has its own job (OpenCodeSessionBackup)."""
import argparse, datetime, gzip, hashlib, json, os, shutil, subprocess, sys, zlib
from pathlib import Path

SOURCE = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
DEST = Path.home() / ".scratch" / "session-durability" / "claude-sessions"
SPARE = 2 * 1024 ** 3  # leave this much of the disk free
CHUNK = 1024 * 1024


def long(path):
    """Windows stops at 260 characters without this prefix."""
    path = os.path.abspath(path)
    return path if os.name != "nt" or path.startswith("\\\\") else "\\\\?\\" + path


def digest(stream, limit=None):
    h, n = hashlib.sha256(), 0
    while limit is None or n < limit:
        part = stream.read(CHUNK if limit is None else min(CHUNK, limit - n))
        if not part:
            break
        h.update(part)
        n += len(part)
    return h.hexdigest(), n


def unpacked(path):
    """(hash, length) of a saved copy, or None when it is missing or damaged."""
    try:
        if os.path.getsize(long(path)) == 0:  # Python unpacks an empty file without complaint
            return None
        with gzip.open(long(path), "rb") as f:
            return digest(f)
    except (OSError, EOFError, zlib.error):
        return None


def write_json(path, value):
    new = str(path) + ".new"
    with open(long(new), "w", encoding="utf-8") as f:
        json.dump(value, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(long(new), long(path))


def files_in(root):
    root = long(root)
    def stop(error):
        raise error
    for folder, _, names in os.walk(root, onerror=stop):
        for name in names:
            full = os.path.join(folder, name)
            yield os.path.relpath(full, root).replace("\\", "/"), full


def raw(path):
    """(hash, length) of a file as it is on the disk, or None."""
    try:
        with open(long(path), "rb") as f:
            return digest(f)
    except OSError:
        return None


def set_aside(dest, rel, listed):
    """Keep the present copy in older/ as well. It stays in files/ until the new one replaces it."""
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    name, source = f"{rel}.{stamp}.gz", dest / "files" / (rel + ".gz")
    older = dest / "older" / name
    os.makedirs(long(older.parent), exist_ok=True)
    new = long(str(older) + ".new")
    with open(long(source), "rb") as f, open(new, "wb") as out:
        shutil.copyfileobj(f, out, CHUNK)
        out.flush()
        os.fsync(out.fileno())
    mark = raw(new)
    if mark is None or mark != raw(source):
        raise OSError("the older copy could not be kept")
    os.replace(new, long(older))
    listed["older"][name] = list(mark)


def save_one(source, dest, rel, opener, listed):
    """Copy one file and write its fingerprint into the list."""
    target = dest / "files" / (rel + ".gz")
    os.makedirs(long(target.parent), exist_ok=True)
    new = long(str(target) + ".new")
    h, n = hashlib.sha256(), 0
    with opener(source, "rb") as f, open(new, "wb") as raw:
        before = os.fstat(f.fileno())
        with gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=6, filename="") as out:
            while n < before.st_size:  # a session in use keeps growing: the rest is for tomorrow
                part = f.read(min(CHUNK, before.st_size - n))
                if not part:
                    break
                h.update(part)
                out.write(part)
                n += len(part)
        raw.flush()
        os.fsync(raw.fileno())  # on the disk before it replaces anything
    if unpacked(new) != (h.hexdigest(), n):
        raise OSError("the copy did not match the original")
    if os.path.exists(long(target)):
        old = unpacked(target)
        same = old == (h.hexdigest(), n)
        if old and not same and n >= old[1]:
            with opener(source, "rb") as f:
                same = digest(f, old[1]) == old  # it only grew
        if not same:
            set_aside(dest, rel, listed)
    # Both fingerprints are on the disk before the swap, so a stop in between is not mistaken for damage.
    listed["files"][rel] = {**listed["files"].get(rel, {}), "next": [h.hexdigest(), n]}
    write_json(dest / "list.json", listed)
    os.replace(new, long(target))
    listed["files"][rel] = {"now": [h.hexdigest(), n], "mtime": before.st_mtime_ns}
    write_json(dest / "list.json", listed)


def as_saved(record, got):
    return got is not None and list(got) in (record.get("now"), record.get("next"))


def read_list(dest):
    """The fingerprints, or empty ones when the list is missing or unreadable. Then the copies that unpack are listed again."""
    try:
        listed = json.loads((dest / "list.json").read_text(encoding="utf-8"))
        return {part: {k: v for k, v in listed[part].items() if isinstance(v, kind)} for part, kind in (("files", dict), ("older", list))}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {"files": {}, "older": {}}


def backup(source=SOURCE, dest=DEST, opener=open, free=lambda p: shutil.disk_usage(p).free):
    source, dest = Path(source), Path(dest)
    status = {"started": datetime.datetime.now().isoformat(timespec="seconds"), "result": "RUNNING", "files": 0, "copied": 0, "unchanged": 0, "only_in_backup": 0, "errors": []}
    try:
        os.makedirs(long(dest / "files"), exist_ok=True)
        write_json(dest / "status.json", status)  # a run that is killed leaves RUNNING, not yesterday's VERIFIED
        if not source.is_dir():
            raise OSError(f"{source} was not found")
        found = sorted(files_in(source))
        if not found:
            raise OSError(f"{source} is empty")
        listed = read_list(dest)
        status["list_rebuilt"] = not listed["files"] and any(True for _ in files_in(dest / "files"))
        names = {os.path.normcase(rel): rel for rel in listed["files"]}
        status["files"] = len(found)
        for rel, full in found:
            target = dest / "files" / (rel + ".gz")
            try:
                known = names.get(os.path.normcase(rel), rel)
                if known != rel:  # only the capitals changed
                    listed["files"][rel] = listed["files"].pop(known)
                now, was = os.stat(full), listed["files"].get(rel, {})
                if was.get("mtime") == now.st_mtime_ns and was.get("now") and was["now"][1] == now.st_size and as_saved(was, unpacked(target)):
                    status["unchanged"] += 1
                    continue
                if free(dest) < SPARE + now.st_size:
                    raise OSError("the disk is nearly full")
                save_one(full, dest, rel, opener, listed)
                status["copied"] += 1
            except OSError as exc:
                status["errors"].append(f"{rel}: {exc}")
        # Sessions Claude Code no longer has: this is their only copy. One that is not as it was saved keeps
        # its old fingerprint, so it is reported every day until someone looks.
        seen = {os.path.normcase(rel) for rel, _ in found} | set(names)
        extra = [rel[:-3] for rel, _ in files_in(dest / "files") if rel.endswith(".gz") and os.path.normcase(rel[:-3]) not in seen]
        here = {os.path.normcase(rel) for rel, _ in found}
        for rel in sorted([rel for rel in listed["files"] if os.path.normcase(rel) not in here] + extra):
            got, record = unpacked(dest / "files" / (rel + ".gz")), listed["files"].get(rel)
            if got is None or (record and not as_saved(record, got)):
                status["errors"].append(f"{rel}: the only copy is missing or damaged. Look in older/")
                continue
            status["only_in_backup"] += 1
            listed["files"][rel] = {**(record or {}), "now": list(got)}
        if (dest / "older").is_dir():
            for name, full in files_in(dest / "older"):
                if name.endswith(".gz"):
                    listed["older"].setdefault(name, list(raw(full) or ()))
        for name, was in listed["older"].items():
            if list(raw(dest / "older" / name) or ()) != was:
                status["errors"].append(f"older/{name}: missing or damaged")
        write_json(dest / "list.json", listed)
        status["result"] = "FAILED" if status["errors"] else "VERIFIED"
    except OSError as exc:
        status["result"] = "FAILED"
        status["errors"].append(str(exc))
    status["finished"] = datetime.datetime.now().isoformat(timespec="seconds")
    try:
        write_json(dest / "status.json", status)
    except OSError as exc:
        status["result"] = "FAILED"
        status["errors"].append(f"status.json: {exc}")
    return status


def restore(dest, out):
    """Unpack the newest copy of every file into an empty folder.
    Returns how many worked, and what did not. One damaged copy never stops the rest."""
    dest, out = Path(dest), Path(out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty. Choose a new folder, so nothing is written over.")
    listed = read_list(dest)["files"]
    records = {os.path.normcase(rel): record for rel, record in listed.items()}
    done, bad, n = set(), [], 0
    for rel, full in files_in(dest / "files"):
        if not rel.endswith(".gz"):  # a .new file from a run that was stopped
            continue
        name = rel[:-3]
        done.add(os.path.normcase(name))
        target = long(out / name)
        part = target + ".restoring"
        try:
            got, record = unpacked(full), records.get(os.path.normcase(name))
            if got is None or (record and not as_saved(record, got)):
                raise OSError("the copy is damaged, or not what was saved")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with gzip.open(full, "rb") as f, open(part, "xb") as t:
                shutil.copyfileobj(f, t, CHUNK)
            with open(part, "rb") as t:
                if digest(t) != got:
                    raise OSError("it was not written correctly")
            os.rename(part, target)
            n += 1
        except (OSError, EOFError, zlib.error) as exc:
            bad.append(f"{name}: {exc}")
            if os.path.exists(part):
                os.remove(part)
    bad += [f"{rel}: the copy is missing" for rel in sorted(listed) if os.path.normcase(rel) not in done]
    return n, bad


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dest", default=DEST)
    p.add_argument("--restore-to")
    p.add_argument("--quiet", action="store_true", help="no message on screen when it fails")
    a = p.parse_args()
    if a.restore_to:
        done, bad = restore(a.dest, a.restore_to)
        print(done, "files restored to", a.restore_to)
        for line in bad:
            print("NOT RESTORED", line)
        older = sum(1 for _ in files_in(Path(a.dest) / "older")) if (Path(a.dest) / "older").is_dir() else 0
        if older:
            print(older, "older or damaged copies were left in", Path(a.dest) / "older")
        return 1 if bad else 0
    s = backup(dest=a.dest)
    if sys.stdout:  # pythonw has none
        print(json.dumps(s, indent=1))
    if s["result"] != "VERIFIED" and not a.quiet:
        subprocess.run(["msg.exe", os.environ.get("USERNAME", "*"), "/TIME:86400", "Claude Code session backup FAILED: " + s["errors"][0][:180]],
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=20, check=False)
    return 0 if s["result"] == "VERIFIED" else 1


if __name__ == "__main__":
    sys.exit(main())
