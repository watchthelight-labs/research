#!/usr/bin/env python3
# <wtl> project: research | file: tests/test_links.py | author: watchthelight </wtl>
"""Every relative link in every Markdown file of the repo must point at a file or folder that exists.
Links to other sites, mail addresses and in-page anchors are not looked at. Run: python tests/test_links.py"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote

REPO = Path(__file__).resolve().parents[1]
FENCE = re.compile(r"^(`{3,}|~{3,}).*?^\1[ \t]*$", re.S | re.M)
CODE = re.compile(r"`[^`\n]*`")
INLINE = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'][^)]*[\"'])?\s*\)")
REFDEF = re.compile(r"^ {0,3}\[[^\]]+\]:\s*<?(\S+?)>?(?:\s+.*)?$", re.M)


def broken(root):
    """List of 'file: link' for every relative link in the Markdown files under root that leads nowhere."""
    root = Path(root)
    out = subprocess.run(["git", "ls-files", "*.md"], cwd=root, capture_output=True, text=True)
    names = out.stdout.split() if out.returncode == 0 and out.stdout.strip() else [
        p.relative_to(root).as_posix() for p in root.rglob("*.md")]
    bad = []
    for name in names:
        text = CODE.sub("", FENCE.sub("", (root / name).read_text(encoding="utf-8", errors="replace")))
        for link in INLINE.findall(text) + REFDEF.findall(text):
            if re.match(r"(?i)^([a-z][a-z0-9+.-]*:|#|//)", link):
                continue
            path = unquote(re.split(r"[#?]", link)[0])
            if not path:
                continue
            target = root / path[1:] if path.startswith("/") else (root / name).parent / path
            if not target.exists():
                bad.append(f"{name}: {link}")
    return bad


def self_test():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "docs").mkdir()
        (root / "docs" / "a.md").write_text("[up](../b.md) [dir](../docs/) [anchor](#x) [web](https://example.org/x)\n"
                                            "[spaced](a%20b.md#top) `[code](nope.md)`\n", encoding="utf-8")
        (root / "docs" / "a b.md").write_text("text\n", encoding="utf-8")
        (root / "b.md").write_text("```\n[fenced](nope.md)\n```\n[ref][r]\n\n[r]: docs/a.md\n", encoding="utf-8")
        ok = broken(root) == []
        (root / "docs" / "c.md").write_text("[gone](../evidence/N-1/README.md) ![img](pic.png)\n[r]: missing.md\n",
                                            encoding="utf-8")
        found = sorted(broken(root))
        bad_ok = found == ["docs/c.md: ../evidence/N-1/README.md", "docs/c.md: missing.md", "docs/c.md: pic.png"]
    print(("ok   " if ok else "FAIL ") + "good links stay quiet")
    print(("ok   " if bad_ok else "FAIL ") + "dead links are named" + ("" if bad_ok else f": {found!r}"))
    return ok and bad_ok


def main():
    good = self_test()
    bad = broken(REPO)
    for b in bad:
        print("dead link", b)
    print(f"{'ok  ' if not bad else 'FAIL'} relative links in the repo: {len(bad)} dead")
    print("PASS" if good and not bad else "FAIL")
    sys.exit(0 if good and not bad else 1)


if __name__ == "__main__":
    main()
