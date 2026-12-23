#!/usr/bin/env python3
# <wtl> project: research | file: tests/test_tools.py | author: watchthelight </wtl>
"""ingest.py, index.py, privacy_check.py --fix and related_watch.py on made-up data in a temporary folder: no network,
no gh, nothing in the repo is touched. Run: python tests/test_tools.py"""
import argparse
import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import urllib.error
from pathlib import Path

os.environ.setdefault("SINCE", "2026-01-01T00:00:00Z")
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import index  # noqa: E402
import ingest  # noqa: E402
import privacy_check  # noqa: E402
import related_watch as watch  # noqa: E402
import wide  # noqa: E402

CHECKS = []


def check(name, ok, seen=""):
    CHECKS.append(bool(ok))
    print(f"{'ok  ' if ok else 'FAIL'} {name}" + (f": {seen!r}" if not ok else ""))


def quiet(fn, *a):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            return fn(*a), out.getvalue()
        except SystemExit as e:
            return e.code, out.getvalue()


def test_pages():
    body = {"body": "a[1][2] and ]\n["}
    check("one page", ingest.join_pages(json.dumps([body])) == [body])
    check("pages are joined, the text inside a post is not changed", ingest.join_pages(json.dumps([body]) + json.dumps([body]) + "\n[]") == [body, body])
    check("a single object", ingest.join_pages('{"title": "x"}\n') == {"title": "x"})


def put(path, text):
    """write_text(newline=) needs Python 3.10"""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def args(**kw):
    base = dict.fromkeys(("issue", "user", "machine", "source", "project", "component", "topic", "date", "macos_build", "opencore",
                          "model", "board", "cpu", "gpu", "chips"))
    return argparse.Namespace(**{**base, "include_self": False, "dry_run": False, "files": [], **kw})


def test_issue(root):
    def post(n, text, user="jane", day="20"):
        return {"html_url": f"https://github.com/o/r/issues/7#issuecomment-{n}", "user": {"login": user}, "body": text,
                "created_at": f"2026-10-{day}T10:00:00Z"}
    block = "```\n" + "\n".join(["panic(cpu 0)", "Darwin Janes-MacBook.local 25.0.0 Darwin Kernel Version 25.0.0", "a", "b", "c[1][2]"]) + "\n```"
    issue = {"html_url": "https://github.com/o/r/issues/7", "user": {"login": "watchthelight"}, "body": "x", "title": "wifi on Janes-MacBook.local",
             "created_at": "2026-10-20T09:00:00Z"}
    posts = [post(1, block), post(2, block + '\n```\npassword: "hunter2hunter2"\n1\n2\n3\n4\n```'), post(3, block.replace("cpu 0", "cpu 3")), post(4, "thanks")]
    ingest.gh_json = lambda path: posts if path.endswith("/comments") else issue
    mapping, ledger, machines = {"version": 1, "machines": {}}, {}, {}
    a = args(issue="https://github.com/o/r/issues/7", machine="box")
    rc, out = quiet(ingest.ingest_issue, a, mapping, ledger, machines)
    sets = sorted(p.parent.name for p in root.glob("logs/*/*/*/meta.json"))
    check("a refused post does not stop the others, exit code 2", rc == 2 and len(ledger) == 2 and "REFUSED" in out, (rc, sorted(ledger), out))
    check("two posts of one day keep a folder each", sets == ["2026-10-20-r-7-panic", "2026-10-20-r-7-panic-2"], sets)
    metas = [json.loads(p.read_text(encoding="utf-8")) for p in root.glob("logs/*/*/*/meta.json")]
    check("the title is redacted", all(m["issue_title"] == "wifi on HOST-1.local" for m in metas), [m["issue_title"] for m in metas])
    check("the hash is the one of the file", all(hashlib.sha256((p.parent / n).read_bytes()).hexdigest() == h
          for p in root.glob("logs/*/*/*/meta.json") for n, h in json.loads(p.read_text(encoding="utf-8"))["files"].items()))
    check("the log text is unchanged where nothing identifies", all("c[1][2]" in f.read_text(encoding="utf-8") for f in root.glob("logs/*/*/*/*.txt")))
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    rc, _ = quiet(ingest.ingest_issue, a, mapping, ledger, machines)
    check("a second run adds nothing", before == {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} and rc == 2)


def test_files(root):
    mapping, ledger, machines, paths = {"version": 1, "machines": {}}, {}, {}, []
    for n in "12":
        (root / f"in{n}").mkdir()
        (root / f"in{n}" / "opencore.txt").write_text(f"00:000 00:000 OCB: OpenCore {n}\n", encoding="utf-8")
        paths.append(str(root / f"in{n}" / "opencore.txt"))
    (root / "in3").mkdir()
    with open(root / "in3" / "windows.txt", "wb") as f:     # what PowerShell's > writes
        f.write("jdoe77@Janes-MacBook-Pro ~ % ls\r\nHostname: Janes-MacBook-Pro\r\n".encode("utf-16"))
    paths.append(str(root / "in3" / "windows.txt"))
    a = args(user="joe", machine="box", source="N-1", project="legion", topic="Kernel Log", date="2026-10-21", files=paths)
    rc, out = quiet(ingest.ingest_files, a, mapping, ledger, machines)
    folder = root / "logs/joe/box/2026-10-21-n-1-kernel-log"
    check("equal file names are both kept", rc == 0 and sorted(p.name for p in folder.glob("*.txt")) == ["opencore-2.txt", "opencore.txt", "windows.txt"], out)
    win = (folder / "windows.txt").read_text(encoding="utf-8") if (folder / "windows.txt").exists() else ""
    check("a UTF-16 file is read as text and redacted", win == "USER-1@HOST-1 ~ % ls\nHostname: HOST-1\n", win)
    (root / "machines.json").write_text(json.dumps(machines), encoding="utf-8")
    old = root / "logs/joe/box/2026-10-22-old-name-7-kernel-log"
    old.mkdir()
    (old / "meta.json").write_text(json.dumps({"source": "https://github.com/o/r/issues/7", "project": "old-name", "collected": "2026-10-22", "username": "joe",
                                               "machine": "box", "files": {}}), encoding="utf-8")
    index.build()
    text = (root / "INDEX.md").read_text(encoding="utf-8")
    check("the index shows the whole topic", text.count("| kernel-log |") == 2, text)


def test_rescrub(root):
    folder = root / "logs/jane/box"
    for day, text in (("01", "host Janes-Box here\n"), ("02", "Hostname: Janes-Box\n\"IOMACAddress\" = <a45e60123456>\n"), ("03", "ether MAC-1\n")):
        (folder / f"2026-11-{day}-a-log").mkdir(parents=True)
        put(folder / f"2026-11-{day}-a-log/x.txt", text)
        (folder / f"2026-11-{day}-a-log/meta.json").write_text(json.dumps({"files": {}}), encoding="utf-8")
    n = privacy_check.rescrub({"version": 1, "machines": {}})
    seen = [(folder / f"2026-11-{d}-a-log/x.txt").read_text(encoding="utf-8") for d in ("01", "02", "03")]
    check("a value from a later log is replaced in an earlier one, foreign tokens stay apart",
          n == 2 and seen == ["host HOST-1 here\n", "Hostname: HOST-1\n\"IOMACAddress\" = <MAC-2>\n", "ether MAC-1\n"], (n, seen))
    check("nothing left to do on a second run", privacy_check.rescrub({"version": 1, "machines": {"jane/box": {"HOST": {"Janes-Box": "HOST-1"}}}}) == 0)


def test_watch(root):
    (root / "scout").mkdir()
    (root / "scout/watchlist.json").write_text(json.dumps({"targets": {"T": {"related": [{"repo": "a/b"}, {"repo": "gone/x"}, {"repo": "blocked/y"}]}}}), encoding="utf-8")
    commit = {"commit": {"message": "fix [x](http://evil) *now*\n\nmore"}}

    def answer(fail):
        def urlopen(req, timeout=0):
            url = req.full_url
            if "gone/x" in url:
                raise urllib.error.HTTPError(url, 404, "gone", {}, None)
            if "blocked/y" in url:
                raise urllib.error.HTTPError(url, 403, "Forbidden", {}, io.BytesIO(b'{"message":"Repository access blocked"}'))
            if fail == "limit" and "/commits" in url:
                raise urllib.error.HTTPError(url, 403, "Forbidden", {}, io.BytesIO(b'{"message":"API rate limit exceeded"}'))
            if fail and "/commits" in url:
                raise urllib.error.HTTPError(url, 502, "bad gateway", {}, None)
            return contextlib.closing(io.BytesIO(json.dumps([commit] * 100 if "/commits" in url else []).encode()))      # every page full: there is no end
        return urlopen
    saved = watch.time.sleep, watch.urllib.request.urlopen, watch.HOOK, watch.TOKEN, watch.FAILED[:], set(watch.GONE)
    try:
        watch.time.sleep = lambda s: None
        watch.TOKEN = "t"
        for fail in (True, "limit", False):
            watch.urllib.request.urlopen, watch.HOOK = answer(fail), ""
            watch.FAILED.clear()
            watch.GONE.clear()
            rc, out = quiet(watch.main)
            if fail:
                check("a failed request fails the run and posts nothing", rc not in (None, 0) and "a/b" not in out, (rc, out))
            else:
                check("other people's titles are plain text", "\\[x\\]\\(http://evil\\) \\*now\\*" in out, out)
                check("a repo that is gone is a warning", rc is None and "::warning::not there any more: blocked/y, gone/x" in out, (rc, out))
                check("commits are followed over several pages and the limit is said", "[" + str(watch.PAGE * watch.MAX_PAGES) + "+ commit(s)]" in out and "more than" in out, out)
        watch.FAILED.clear()
        watch.GONE.clear()
        watch.TOKEN = ""
        watch.urllib.request.urlopen = answer(False)
        rc, out = quiet(watch.main)
        check("without a token a 404 may be a private repo: the run fails", rc not in (None, 0) and "a/b" not in out, (rc, out))
        watch.TOKEN = "t"
        sent = []

        def hook(req, timeout=0):
            if "discord" in req.full_url:
                sent.append(json.loads(req.data))
                return io.BytesIO(b"")
            return answer(False)(req, timeout)
        commit["commit"]["message"] = "ping @everyone and <@123> @here"
        watch.FAILED.clear()
        watch.GONE.clear()
        watch.urllib.request.urlopen, watch.HOOK = hook, "https://discord.example/api/webhooks/1/x"
        rc, out = quiet(watch.main)
        body = json.dumps(sent[0]) if sent else ""
        check("the digest cannot ping anybody", sent and sent[0].get("allowed_mentions") == {"parse": []} and "@everyone" not in body and "@here" not in body, (rc, body[:300]))
    finally:
        watch.time.sleep, watch.urllib.request.urlopen, watch.HOOK, watch.TOKEN = saved[:4]
        watch.FAILED.clear()
        watch.GONE.clear()
        watch.GONE.update(saved[5])


class InProcess:
    """a pool that runs in this process, so that the test's ROOT is seen"""
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def map(self, fn, items, chunksize=1):
        return map(fn, items)


def hits(text):
    return {(pat, val) for _, pat, val, _ in wide.scan("x.txt", text)}


def test_wide(root):
    cases = [
        ("possessive device", "Jane's MacBook Pro", ("possessive device or volume", "Jane's MacBook Pro")),
        ("possessive volume path", "/Volumes/Jane's Backup/x", ("possessive volume path", "Jane's Backup")),
        ("user at host", "jdoe77@box ~ % ls", ("user at host", "jdoe77@box")),
        ("user at a host named like a short commit", "jdoe77@0123456789ab ~ % ls", ("user at host", "jdoe77@0123456789ab")),
        ("home folder", "C:\\Users\\jdoe77\\x and /home/jdoe77/y", ("home folder", "jdoe77")),
        ("dash home folder", "/private/tmp/-Users-jdoe77/x", ("home folder", "jdoe77")),
        ("address near a name", "bssid=02:aa:00:bb:00:cc", ("address near a name", "02:aa:00:bb:00:cc")),
        ("address as bytes", '"PEER_MAC_ADDR" = {length = 6, bytes = 0x02aa00bb00cc}', ("address as raw bytes", "02aa00bb00cc")),
        ("ssid as hex digits", "known network (wifi.ssid.446f65204e6574)", ("network name in hex", "446f65204e6574")),
        ("ssid as raw bytes", "SSID = {length = 7, bytes = 0x446f65204e6574}", ("network name in hex", "446f65204e6574")),
        ("serial key", 'Serial Number: ZX81QRT7', ("value behind a key", "ZX81QRT7")),
        ("a machine's uuid, whatever its version", "Hardware UUID: 6C35F0BA-5F1D-3A44-9B0E-1F2A3B4C5D6E", ("value behind a key", "6C35F0BA-5F1D-3A44-9B0E-1F2A3B4C5D6E")),
        ("a disk's uuid", '"size":536870912, "uuid":"0d8c1e52-117a-4e0b-9c55-6e2b1f6a7788"', ("value behind a key", "0d8c1e52-117a-4e0b-9c55-6e2b1f6a7788")),
        ("ssid key", '"ssid_name": "DoeNet"', ("value behind a key", "DoeNet")),
        ("owner key", "owner = jdoe77", ("value behind a key", "jdoe77")),
        ("e-mail", "write to jdoe77@mail.example.net now", ("e-mail", "jdoe77@mail.example.net")),
        ("coordinates", "at 51.50735, -0.12776 today", ("coordinates", "51.50735, -0.12776")),
        ("phone number", "call +1 202 555 0143 now", ("phone number", "+1 202 555 0143")),
        ("nvme disk in a device path", "PciRoot(0x0)/Pci(0x6,0x0)/NVMe(0x1,9A-BC-12-34-56-78-0B-10)/HD(1,GPT)", ("id in a device path", "9A-BC-12-34-56-78-0B-10")),
        ("the same as apple writes it", "SasEx(0x01000000100B7856,0x3412BC9A12345678,0x0,0x0)", ("id in a device path", "0x3412BC9A12345678")),
        ("volume in a device path", "VenMedia(BE74FCF7-0B7C-49F3-9147-01F4042E6842,00112233445566778899AABBCCDDEEFF)", ("id in a device path", "00112233445566778899AABBCCDDEEFF")),
        ("network card in a device path", "MAC(02AA00BB00CC,0x1)", ("id in a device path", "02AA00BB00CC")),
        ("wwid of a usb device", 'UsbWwid(0x1234,0x5678,0x0,"ZX81QRT7")', ("id in a device path", '"ZX81QRT7"')),
        ("stick with a master boot record", "HD(1,MBR,0x5EC7A91B,0x800,0x1DCF800)", ("signature of a disk", "0x5EC7A91B")),
        ("eui in words", "namespace 1 eui.00100b7856341200", ("world wide id", "00100b7856341200")),
        ("disk by its id", "/dev/disk/by-id/nvme-Acme_SSD_ZX81QRT7-part1", ("disk by its id", "nvme-Acme_SSD_ZX81QRT7-part1")),
        ("usb instance", "USB\\VID_1234&PID_5678\\ZX81QRT7AB", ("instance of a usb device", "ZX81QRT7AB")),
        ("long base64", "<data>\nQWxsIHlvdXIgYmFzZSBhcmUgYmVsb25nIHRvIHVz\n</data>", ("long base64 in data", "QWxsIHlvdXIgYmFzZSBhcmUgYmVsb25nIHRvIHVz")),
    ]
    for name, text, want in cases:
        check(f"wide: {name}", want in hits(text), hits(text))
    quiet_text = ("SSID: SSID-3\nHostname: HOST-1\nuser: USER-1\nFW 1.2.3.4\nCFBundleShortVersionString = 1.2.3\nmac = 00:00:00:00:00:00\n"
                  "/Users/Shared/x\nUSER-1@HOST-1 ~ % ls\nmail support@example.org and git@host.example\nconsole user=related-watch\n"
                  "color 0.000000, 1.000000 and 0.640000, 0.330000\n"
                  "  \"size\" : 8192,\n  \"uuid\" : \"6C35F0BA-5F1D-3A44-9B0E-1F2A3B4C5D6E\",\nKernel UUID: 87453B1D-A163-31FA-B33B-0FB4BE78E6E8\\nroots installed: 0\n"
                  "raise ValueError(\"over 5 MB\")\n"
                  "NVMe(0x1,SERIAL-1)/HD(2,GPT,UUID-3,0x800,0x64000) NVMe(0x1,00-00-00-00-00-00-00-00) SasEx(SERIAL-1,0x0,0x0,NoTopology,0,0,0,0x0)\n"
                  "VenMedia(BE74FCF7-0B7C-49F3-9147-01F4042E6842,UUID-4) HD(1,MBR,UUID-5,0x800) MAC(MAC-1,0x1) eui.SERIAL-1 USB\\VID_1234&PID_5678\\5&2F3D4E5&0&1\n"
                  "- uses: actions/checkout@" + "0123456789" * 4 + "  # v4.4.0\n")
    check("wide: tokens, placeholders, versions, zero addresses, public names and colour numbers stay quiet", hits(quiet_text) == set(), hits(quiet_text))
    out = wide.scan("x.txt", "line one\nHostname: Janes-Box and more text\n")
    check("wide: the line number and a masked excerpt", len(out) == 1 and out[0][0] == 2 and "Janes-Box" not in out[0][3] and "Hostname" in out[0][3], out)
    check("wide: a digest does not depend on the case of the value", wide.digest("p", "AbC") == wide.digest("p", "abc") != wide.digest("q", "abc"))
    allow = root / "allow.txt"
    pat, val = "value behind a key", "Janes-Box"
    put(allow, f"# comment\n{pat} | {wide.digest(pat, val)} | a host name that is the point of the test\nbad line | nothing\n")
    check("wide: the allow file is read, comments and bad lines are skipped", wide.load_allow(allow) == {(pat, wide.digest(pat, val))}, wide.load_allow(allow))
    put(root / "notes.md", "Hostname: Janes-Box\n")
    old_pool, old_allow = privacy_check.ProcessPoolExecutor, wide.ALLOW_FILE
    privacy_check.ProcessPoolExecutor = InProcess
    try:
        wide.ALLOW_FILE = root / "none.txt"
        code, out = quiet(privacy_check.run_wide, ["notes.md"])
        check("wide: a hit nobody looked at fails and is listed with a masked excerpt", code == 1 and "Janes-Box" not in out and "notes.md:1" in out and "1 group" in out, (code, out))
        wide.load_allow.__defaults__ = (allow,)
        code, out = quiet(privacy_check.run_wide, ["notes.md"])
        check("wide: the same hit, once allowed, passes", code == 0 and "0 group" in out and "1 allowed" in out, (code, out))
    finally:
        privacy_check.ProcessPoolExecutor, wide.ALLOW_FILE = old_pool, old_allow
        wide.load_allow.__defaults__ = (old_allow,)
    code, out = run_main(privacy_check, "--wide", "--fix")
    check("wide: --fix still needs a map", code == 2 and "--fix needs --map" in out, (code, out))


def test_workflow(root):
    steps = [l.strip() for l in (REPO / ".github/workflows/privacy.yml").read_text(encoding="utf-8").splitlines() if l.strip().startswith("- run:")]
    check("every check of the workflow runs the same way (all show their output, or none do)", len(steps) >= 4 and len({"/dev/null" in s for s in steps}) == 1, steps)
    watch_yml = (REPO / ".github/workflows/related-watch.yml").read_text(encoding="utf-8")
    step = watch_yml.split("run: python3 tools/related_watch.py")[0].rsplit("- name:", 1)[-1]
    check("the related-watch step that runs the tool gets the token", "GITHUB_TOKEN: ${{ github.token }}" in step, step)
    check("every test file is a step of the workflow", all(any(t.name in s for s in steps) for t in sorted((REPO / "tests").glob("test_*.py"))), steps)


def run_main(module, *argv):
    old = sys.argv
    sys.argv = [module.__name__, *argv]
    try:
        return quiet(module.main)
    finally:
        sys.argv = old


def test_maps(root):
    missing = root / "typo" / "map.json"
    rc, out = run_main(privacy_check, "--map", str(missing))
    check("a --map that does not exist is an error for the gate", rc not in (None, 0) and not missing.parent.exists(), (rc, out))
    rc, out = run_main(privacy_check, "--fix")
    check("--fix without --map is an error", rc not in (None, 0) and "--map" in out, (rc, out))
    rc, out = run_main(ingest, "--map", str(missing), "--user", "joe", "--machine", "box", "--source", "N-1")
    check("a --map that does not exist stops ingest and creates nothing", rc not in (None, 0) and not missing.parent.exists(), (rc, out))
    src = root / "in.txt"
    put(src, "00:000 00:000 OCB: OpenCore\n")
    new = root / "new" / "map.json"
    rc, out = run_main(ingest, "--map", str(new), "--new-map", "--user", "joe", "--machine", "box", "--source", "N-1", "--date", "2026-10-21", str(src))
    check("--new-map starts a map", rc in (None, 0) and new.exists(), (rc, out))
    rc, out = run_main(ingest, "--map", str(new), "--new-map", "--user", "joe", "--machine", "box", "--source", "N-2", "--date", "2026-10-22", str(src))
    check("--new-map with a map that is there loads it", rc in (None, 0) and "nothing new" in out, (rc, out))
    (root / "logs/jane/tests/2026-11-01-a-log").mkdir(parents=True)
    put(root / "logs/jane/tests/2026-11-01-a-log/x.txt", "x\n")
    (root / "tests").mkdir()
    put(root / "tests/y.txt", "y\n")
    names = privacy_check.files()
    check("only the repo's own tests/ folder is skipped", "logs/jane/tests/2026-11-01-a-log/x.txt" in names and "tests/y.txt" not in names, names)


def tree(root):
    """every file; of the map only what it maps (its "used" counter only says how high the tokens already in the texts go,
    and it depends on how many passes saw them)"""
    out = {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}
    for name, raw in out.items():
        if name.endswith("map.json"):
            out[name] = json.dumps(json.loads(raw)["machines"], sort_keys=True).encode()
    return out


class Stop(BaseException):
    """what Ctrl-C raises, without stopping the test run itself"""


class Interrupt:
    """os.replace fails at the n-th call (n = 0: never) before it replaces anything; counts the calls"""

    def __init__(self, n=0):
        self.n, self.calls = n, 0

    def __enter__(self):
        self.real, os.replace = os.replace, self
        return self

    def __exit__(self, *exc):
        os.replace = self.real
        return exc[0] is Stop

    def __call__(self, src, dst):
        self.calls += 1
        if self.calls == self.n:
            raise Stop()
        return self.real(src, dst)


def rescrub_tree(root):
    folder = root / "logs/jane/box"
    for day, text in (("01", "host Janes-Box here\nBSSID 3c:84:6a:aa:bb:cc\n"), ("02", "Hostname: Janes-Box\n\"IOMACAddress\" = <a45e60123456>\nSSID: Doe Net\n"),
                      ("03", "ether MAC-1\nSSID: Doe Net\nbssid=3c846aaabbcc\n"), ("04", "Hostname: Janes-Box\n\"IOMACAddress\" = <a45e60123457>\n")):
        (folder / f"2026-11-{day}-a-log").mkdir(parents=True)
        put(folder / f"2026-11-{day}-a-log/x.txt", text)
        put(folder / f"2026-11-{day}-a-log/meta.json", json.dumps({"files": {}, "redaction": {"tool": "tools/redact.py v2"}}))


def run_rescrub(root):
    privacy_check.ROOT = root
    path = root / "map.json"
    mapping = privacy_check.load_map(path, True)
    privacy_check.rescrub(mapping, path)


def test_rescrub_interrupt(root):
    base, ref = root / "base", root / "ref"
    base.mkdir()
    rescrub_tree(base)
    shutil.copytree(base, ref)
    with Interrupt() as counter:
        run_rescrub(ref)
    expected, writes = tree(ref), counter.calls
    bad = []
    for n in range(1, writes + 1):
        work = root / f"work{n}"
        shutil.copytree(base, work)
        with Interrupt(n):
            run_rescrub(work)
        run_rescrub(work)
        if tree(work) != expected:
            bad.append((n, sorted(k for k in set(tree(work)) | set(expected) if tree(work).get(k) != expected.get(k))))
    check(f"rescrub: an interrupted run and a normal one after it give the tree of one run ({writes} places to stop)", writes >= 6 and not bad, bad)
    leftovers_ = [k for k in expected if k.endswith(".tmp")]
    check("rescrub: no temporary file stays", not leftovers_, leftovers_)
    check("rescrub: the map holds what the files need", all(b"HOST-1" in v or b"MAC-" in v for k, v in expected.items() if k.endswith("x.txt")) and b"Janes-Box" not in b"".join(v for k, v in expected.items() if k.endswith("x.txt")))


def test_ingest_interrupt(root):
    def post(n):
        block = "```\n" + "\n".join(["panic(cpu 0)", f"Darwin Janes-MacBook.local 25.0.0 Darwin Kernel Version 25.0.0 # {n}", "a", "b", "c"]) + "\n```"
        return {"html_url": f"https://github.com/o/r/issues/7#issuecomment-{n}", "user": {"login": "jane"}, "body": block, "created_at": f"2026-10-2{n}T10:00:00Z"}
    issue = {"html_url": "https://github.com/o/r/issues/7", "user": {"login": "watchthelight"}, "body": "x", "title": "t", "created_at": "2026-10-20T09:00:00Z"}
    posts = [post(1), post(2), post(3)]
    ingest.gh_json = lambda path: posts if path.endswith("/comments") else issue

    def run(work):
        ingest.ROOT = index.ROOT = work
        ingest.LOGS, ingest.LEDGER, ingest.MACHINES = work / "logs", work / "logs/ingested.json", work / "machines.json"
        rc, _ = run_main(ingest, "--map", str(work / "map.json"), "--new-map", "--issue", "https://github.com/o/r/issues/7", "--machine", "box")
        return rc
    ref = root / "ref"
    (ref / "logs").mkdir(parents=True)
    with Interrupt() as counter:
        run(ref)
    expected, writes = tree(ref), counter.calls
    bad = []
    for n in range(1, writes + 1):
        work = root / f"work{n}"
        (work / "logs").mkdir(parents=True)
        with Interrupt(n):
            run(work)
        run(work)
        if tree(work) != expected:
            bad.append((n, sorted(k for k in set(tree(work)) | set(expected) if tree(work).get(k) != expected.get(k))))
    names = sorted(k for k in expected if k.endswith(".txt"))
    check(f"ingest: an interrupted run and a normal one after it give the tree of one run ({writes} places to stop)", writes >= 8 and not bad, bad)
    check("ingest: three posts, three files, no duplicate names", len(names) == 3 and not any("-2.txt" in k for k in names), names)


def main():
    test_pages()
    for test in (test_issue, test_files, test_rescrub, test_watch, test_maps, test_rescrub_interrupt, test_ingest_interrupt, test_wide, test_workflow):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            ingest.ROOT = index.ROOT = privacy_check.ROOT = watch.ROOT = root
            ingest.LOGS, ingest.LEDGER, ingest.MACHINES = root / "logs", root / "logs/ingested.json", root / "machines.json"
            (root / "logs").mkdir()
            test(root)
    print("PASS" if all(CHECKS) else f"FAIL ({CHECKS.count(False)} of {len(CHECKS)})")
    sys.exit(0 if all(CHECKS) else 1)


if __name__ == "__main__":
    main()
