#!/usr/bin/env python3
# <wtl> project: research | file: tools/related_watch.py | author: watchthelight </wtl>
"""Post one Discord digest of what moved in the projects scout/watchlist.json follows: new releases, commits on
the default branch (minus obvious noise), and new comments from other people on watchthelight-labs issues.
No AI and no writes; the daily scout run reads the details. Run by .github/workflows/related-watch.yml.

A run that could not read everything posts nothing and fails: the workflow then keeps its old SINCE, and the next run
covers the same time again. A repo that is gone (404, 410, 451) or blocked is a warning in the job log and does not fail
the run.

Env: GITHUB_TOKEN, DISCORD_WEBHOOK, SINCE (ISO time of the last successful run), TEST=1 to post even when quiet.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

GH = "https://api.github.com"
TOKEN = os.environ.get("GITHUB_TOKEN", "")
HOOK = os.environ.get("DISCORD_WEBHOOK", "")
SINCE = os.environ["SINCE"]
ROOT = Path(__file__).resolve().parents[1]
NOISE = re.compile(r"(?i)^(bump|chore\(deps\)|merge branch|ci:|fix typo|typo|translations?|\[bot\])")
FAILED, GONE = [], set()
PAGE = 100
MAX_PAGES = 5          # commits of one repo: at most 500 are read, and the digest says so when there were more


def gh(path, params=None, wait=(5, 20)):
    url = GH + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "Authorization": f"Bearer {TOKEN}",
                                               "X-GitHub-Api-Version": "2022-11-28"})
    for pause in (*wait, None):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.load(r)
            return data["items"] if isinstance(data, dict) and "items" in data else data
        except urllib.error.HTTPError as e:
            blocked = e.code == 403 and b"access blocked" in e.read()       # taken down by GitHub; every other 403 is a limit
            if blocked or e.code in (410, 451) or e.code == 404 and TOKEN:      # no token: a private repo looks gone too
                GONE.add(path.split("/repos/", 1)[-1].rsplit("/", 1)[0])
                return []
            if e.code == 409:       # an empty repository has no commits
                return []
            error = e
        except Exception as e:   # noqa: BLE001  network trouble: try again
            error = e
        if pause is None:
            FAILED.append(f"{path}: {error}")
            return []
        time.sleep(pause)


def gh_pages(path, params):
    """(items, True when there may be more): up to MAX_PAGES pages of PAGE"""
    items = []
    for page in range(1, MAX_PAGES + 1):
        got = gh(path, {**params, "per_page": PAGE, "page": page}) or []
        items += got
        if len(got) < PAGE:
            return items, False
    return items, True


def text(s, limit):
    """somebody else's title in a Discord message: no links, no formatting, no mentions"""
    return re.sub(r"([\\\[\]()*_~`|<>])", r"\\\1", s[:limit]).replace("@", "@\u200b")


def count(found, more):
    return f"{len(found)}{'+' if more else ''}"


def main():
    wl = json.loads((ROOT / "scout" / "watchlist.json").read_text(encoding="utf-8"))
    repos = {}
    for name, t in wl["targets"].items():
        for r in t["related"]:
            repos.setdefault(r["repo"], set()).add(name)
    lines = []
    for repo, targets in sorted(repos.items()):
        rel = [r for r in gh(f"/repos/{repo}/releases", {"per_page": 5}) or [] if (r.get("published_at") or "") >= SINCE]
        found, more = gh_pages(f"/repos/{repo}/commits", {"since": SINCE})
        com = [c for c in found if not NOISE.search(c["commit"]["message"].split("\n", 1)[0])]
        if not rel and not com:
            continue
        bits = [f"release [{r['tag_name']}]({r['html_url']})" for r in rel]
        if com:
            first = text(com[0]["commit"]["message"].split("\n", 1)[0], 70)
            bits.append(f"[{count(com, more)} commit(s)](https://github.com/{repo}/commits) e.g. \"{first}\""
                        + (f" (more than {len(found)}: the rest was not read)" if more else ""))
        lines.append(f"**{repo}** ({', '.join(sorted(targets))}): " + "; ".join(bits))
    issues = gh("/search/issues", {"q": f"org:watchthelight-labs updated:>={SINCE[:19]}", "per_page": PAGE}) or []
    for it in issues:
        repo = it["repository_url"].split("/repos/", 1)[1]
        new = [c for c in gh(f"/repos/{repo}/issues/{it['number']}/comments", {"since": SINCE, "per_page": PAGE}) or []
               if c["user"]["login"] != "watchthelight"]
        if new:
            logs = " (has logs)" if any("```" in (c.get("body") or "") for c in new) else ""
            lines.append(f"**{repo}#{it['number']}**: {len(new)} new comment(s) from "
                         f"{', '.join(sorted({c['user']['login'] for c in new}))}{logs}: [{text(it['title'], 60)}]({it['html_url']})")
    if FAILED:
        sys.exit("not posted, the next run covers this time again:\n  " + "\n  ".join(FAILED[:20]))
    if GONE:
        print("::warning::not there any more: " + ", ".join(sorted(GONE)))
    if not lines and os.environ.get("TEST") != "1":
        print("nothing new")
        return
    desc, left = "", len(lines)
    for line in lines:
        if len(desc) + len(line) > 3850:
            desc += f"... and {left} more"
            break
        desc, left = desc + line + "\n", left - 1
    desc = desc or "nothing new since " + SINCE
    payload = {"username": "related-watch", "allowed_mentions": {"parse": []}, "embeds": [{"title": f"Related projects since {SINCE[:16].replace('T', ' ')} UTC",
                                                         "description": desc, "color": 0x2ECC71}]}
    if not HOOK:
        print(desc)
        return
    req = urllib.request.Request(HOOK, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json",
                                                                                   "User-Agent": "related-watch"})
    urllib.request.urlopen(req, timeout=30).read()
    print(f"posted {len(lines)} line(s)")


if __name__ == "__main__":
    main()
