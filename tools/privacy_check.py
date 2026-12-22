#!/usr/bin/env python3
# <wtl> project: research | file: tools/privacy_check.py | author: watchthelight </wtl>
"""Gate before every push: nothing identifying may be in the repo.

  python tools/privacy_check.py [--map <private map.json> [--fix]] [--wide]

Without --map (as in CI) it runs the redactor over every tracked text file, file names included, and reports what it
would still replace, plus secret shapes. With the private map it also looks for every original value the map has ever
replaced; --fix first applies the current rules and the whole map to every log again. Exit 1 on any hit. tests/ holds
made-up values on purpose and is skipped.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wide  # noqa: E402
from redact import VERSION, add_public_users, atomic_write, decode, leftovers, load_map, redact, reserve, save_map  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", "__pycache__"}      # any folder of this name; plus the top-level tests/ (made-up values on purpose)
MAPPING = None      # set in every worker


def read(path: Path) -> str:
    """a file of the repo as text; UnicodeDecodeError when it is not text"""
    return decode(path.read_bytes(), strict=True)


def files():
    out = subprocess.run(["git", "-c", "core.quotepath=off", "ls-files", "--cached", "--others", "--exclude-standard"],
                         cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    names = out.stdout.split("\n") if out.returncode == 0 else [p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*")]
    return [n for n in names if n and (ROOT / n).is_file() and not (set(Path(n).parts) & SKIP_DIRS) and Path(n).parts[0] != "tests"]


def _start(mapping, root):
    global MAPPING, ROOT
    MAPPING, ROOT = mapping, root
    add_public_users(root / "logs")


def check(name: str):
    try:
        text = read(ROOT / name)
    except UnicodeDecodeError:
        return [f"{name}: binary file in the repo"]
    machine = "/".join(Path(name).parts[1:3]) if name.startswith("logs/") else "-/-"      # whose folder: its owner's name is public
    return [f"{name}: {p}" for p in leftovers(text, MAPPING, machine)] + [f"{name}: file name: {p}" for p in leftovers(name, MAPPING, machine)]


def check_wide(name: str):
    try:
        text = read(ROOT / name)
    except UnicodeDecodeError:
        return []
    return [(name, *f) for f in wide.scan(name, text)]


def run_wide(names) -> int:
    """the second opinion (tools/wide.py): groups of findings that nobody has looked at yet; 1 if there are any"""
    allowed, groups = wide.load_allow(), {}
    with ProcessPoolExecutor() as pool:
        for found in pool.map(check_wide, names, chunksize=16):
            for name, line, pat, value, shown in found:
                key = (pat, wide.digest(pat, value))
                if key not in allowed:
                    groups.setdefault(key, []).append((name, line, shown))
    for (pat, h), hits in sorted(groups.items(), key=lambda kv: (kv[0][0], -len(kv[1]))):
        print(f"[{pat}] {h} x{len(hits)} in {len({n for n, _, _ in hits})} file(s)")
        for name, line, shown in hits[:3]:
            print(f"    {name}:{line}: {shown}")
    print(f"wide check: {len(names)} files, {len(groups)} group(s) not looked at yet, {len(wide.load_allow())} allowed")
    return 1 if groups else 0


def _would_change(name: str) -> bool:
    text, machine = read(ROOT / name), "/".join(Path(name).parts[1:3])
    mapping = {"machines": {machine: {k: dict(v) for k, v in MAPPING["machines"].get(machine, {}).items()}},
               "used": {machine: dict(MAPPING.get("used", {}).get(machine, {}))}}
    return redact(text, machine, mapping)[0] != text


def write(path: Path, text: str):
    atomic_write(path, text)


def logfiles(folder: Path):
    """the logs of one folder: not meta.json, not the temporary file of a write that was cut off"""
    return [f for f in sorted(folder.iterdir()) if f.name != "meta.json" and not f.name.endswith(".tmp")]


def rescrub(mapping, map_path=None) -> int:
    """Apply the current rules and the whole map to every log. A value first seen in a later log was not known yet when
    earlier logs of the same machine were redacted, so this repeats until nothing changes. Returns the files changed."""
    add_public_users(ROOT / "logs")
    metas = sorted((ROOT / "logs").glob("*/*/*/meta.json"))
    names = [f.relative_to(ROOT).as_posix() for m in metas for f in logfiles(m.parent)]
    for name in names:
        reserve(read(ROOT / name), "/".join(Path(name).parts[1:3]), mapping)
    save_map(map_path, mapping)      # first: a file that is written holds tokens that this map has to explain
    changed = set()
    for _ in range(6):
        with ProcessPoolExecutor(initializer=_start, initargs=(mapping, ROOT)) as pool:
            todo = [n for n, yes in zip(names, pool.map(_would_change, names, chunksize=16)) if yes]
        if not todo:
            break
        new = {name: redact(read(ROOT / name), "/".join(Path(name).parts[1:3]), mapping)[0] for name in todo}
        save_map(map_path, mapping)      # the tokens just handed out are in the map before a file holds one
        for name, text in new.items():
            write(ROOT / name, text)
        changed.update(todo)
    for p in metas:
        old = p.read_text(encoding="utf-8")
        meta, machine = json.loads(old), "/".join(p.parts[-4:-2])
        logs = logfiles(p.parent)
        meta["files"] = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in logs}
        if "issue_title" in meta:
            meta["issue_title"] = redact(meta["issue_title"], machine, mapping)[0]
        if meta["files"] != json.loads(old).get("files") or any(f.relative_to(ROOT).as_posix() in changed for f in logs):
            meta.setdefault("redaction", {})["tool"] = f"tools/redact.py v{VERSION}"
        new = json.dumps(meta, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
        if new != old:
            write(p, new)
    return len(changed)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--map")
    ap.add_argument("--wide", action="store_true", help="also run the broad second check (tools/wide.py); findings are grouped, "
                    "and what was looked at and is harmless goes into tools/wide-allow.txt as a hash")
    ap.add_argument("--fix", action="store_true", help="re-apply the rules and the full map to every log first (needs --map)")
    a = ap.parse_args()
    if a.fix and not a.map:
        ap.error("--fix needs --map")
    mapping = load_map(a.map) if a.map else None
    if a.fix:
        print(f"rescrubbed {rescrub(mapping, a.map)} file(s)")
    names = files()
    with ProcessPoolExecutor(initializer=_start, initargs=(mapping, ROOT)) as pool:
        bad = [b for found in pool.map(check, names, chunksize=16) for b in found]
    for b in bad[:50]:
        print(b)
    print(f"{len(names)} files checked, {len(bad)} problem(s)" + (" (map values checked)" if mapping else ""))
    wide_bad = run_wide(names) if a.wide else 0
    sys.exit(1 if bad or wide_bad else 0)


if __name__ == "__main__":
    main()
