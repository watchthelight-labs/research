#!/usr/bin/env python3
# <wtl> project: research | file: tests/test_redact_cases.py | author: watchthelight </wtl>
"""One small text per way a log can identify somebody, each on a fresh map, plus texts that must stay as they are.
All values are made up. Run: python tests/test_redact_cases.py [word in the case name]"""
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import redact as R  # noqa: E402
from redact import decode, leftovers, redact, reserve  # noqa: E402

# name, text, what must be gone, what must still be there
HIDE = [
    ("ioreg mac without separators", '"IOMACAddress" = <a45e60123456>', ["a45e60123456"], ['"IOMACAddress" = <']),
    ("ioreg mac, other keys", '"local-mac-address" = <a45e60123456>\n"mac-address" = <a45e60123457>\n"IOEthernetAddress" = <a45e60123458>',
     ["a45e60"], ["local-mac-address"]),
    ("mac with spaces between the bytes", '"IOMACAddress" = <a4 5e 60 12 34 56>', ["a4 5e 60"], []),
    ("mac inside one-line ioreg output", '{"IOMACAddress"=<a45e60123456>,"IOLinkSpeed"=1000000000}', ["a45e60123456"], ["1000000000"]),
    ("same mac, two spellings, one token", '"IOMACAddress" = <a45e60123456>\nether a4:5e:60:12:34:56', ["a45e60", "a4:5e"], ["<MAC-1>", "ether MAC-1"]),
    ("system id", '"system-id" = <1a2b3c4d5e6f4a1b8c9d0e1f2a3b4c5d>', ["1a2b3c4d5e6f"], []),
    ("crash reporter key", "CrashReporter Key:  8f3b2a1c9d4e5f60718293a4b5c6d7e8f9012345", ["8f3b2a1c"], ["CrashReporter Key"]),
    ("plist serial", "<key>SystemSerialNumber</key>\n\t<string>C02ZK1ABCD12</string>\n<key>MLB</key><string>C02912345ABCDEFG1</string>",
     ["C02ZK1ABCD12", "C02912345ABCDEFG1"], ["<key>SystemSerialNumber</key>", "</string>"]),
    ("plist rom and uuid", "<key>ROM</key>\n<data>pF5gEjRW</data>\n<key>SystemUUID</key>\n<string>1A2B3C4D-5E6F-4A1B-8C9D-0E1F2A3B4C5D</string>",
     ["pF5gEjRW", "1A2B3C4D"], ["</data>"]),
    ("json serial", '{"serial_number" : "C02ZK1ABCD12", "platform_UUID" : "1A2B3C4D-5E6F-4A1B-8C9D-0E1F2A3B4C5D"}', ["C02ZK1ABCD12", "1A2B3C4D"], []),
    ("bracketed prompt", "[jdoe77@jdoe-box ~]$ ls\nREADME", ["jdoe"], ["]$ ls", "README"]),
    ("old macos prompt", "Janes-MacBook-Pro:~ jdoe77$ kextstat", ["Janes-MacBook", "jdoe77"], ["$ kextstat"]),
    ("zsh prompt after a venv", "(venv) jdoe77@Janes-MacBook-Pro kexts % make", ["Janes-MacBook", "jdoe77"], ["kexts % make"]),
    ("host name keys", "Hostname: janes-macbook\nHost Name: janes-imac\n  hostName = janes-mini", ["janes-"], ["Hostname: "]),
    ("one host, two spellings, one token", "Darwin Janes-Mac.local 25.0.0 Darwin Kernel Version 25.0.0\nHostname: Janes-Mac\nping janes-mac",
     ["Janes-Mac"], ["Darwin HOST-1.local 25", "Hostname: HOST-1\n", "ping HOST-1"]),
    ("host name with a router suffix", "Darwin Janes-MacBook-Pro.lan 25.0.0 Darwin Kernel Version 25.0.0", ["Janes-MacBook"], ["Darwin Kernel Version 25.0.0"]),
    ("uid", "uid=501(jdoe77) gid=20(staff) groups=20(staff),12(everyone)", ["jdoe77"], ["uid=501(", "gid=20(staff)"]),
    ("user keys", "User: jdoe77 (501)\nUSER=jdoe77\nLOGNAME=jdoe77", ["jdoe77"], ["(501)"]),
    ("sudo line", "Oct 21 10:11:12 localhost sudo:   jdoe77 : TTY=ttys000 ; PWD=/ ; USER=root", ["jdoe77"], ["USER=root"]),
    ("user name of a home path elsewhere", "path /Users/jdoe77/Desktop/EFI\nowner jdoe77 staff", ["jdoe77"], ["/Users/USER/Desktop/EFI", "owner USER-"]),
    ("home folder with a space", "/Users/Jane Doe/Documents/log.txt and C:\\Users\\Jane Doe\\Desktop", ["Jane", "Doe"], ["Documents/log.txt", "\\Desktop"]),
    ("networksetup", "Current Wi-Fi Network: Doe Family 5G", ["Doe Family"], ["Current Wi-Fi Network: "]),
    ("preferred networks", "Preferred networks on en0:\n\tDoe Family 5G\n\tCafe Doe\nen1: active", ["Doe"], ["Preferred networks on en0:", "en1: active"]),
    ("ssid with a comma", "  SSID: Doe, Jane 5G\n  Channel: 36", ["Doe", "Jane"], ["Channel: 36"]),
    ("ssid before another field", "SSID: DoeNet, BSSID: 3c:84:6a:aa:bb:cc, channel: 11", ["DoeNet", "3c:84"], ["channel: 11"]),
    ("ssid without a separator", 'joined SSID "Doe Net" on channel 36', ["Doe Net"], ["on channel 36"]),
    ("our own driver's keys", '"MtkTargetSsid" = "Doe Net"\n"MtkSsid" = "Doe Net"\n"MtkAutoOpenSsids" = ("Cafe Doe","Doe Bar")', ["Doe"], ["MtkTargetSsid"]),
    ("scan table", "   SSID                              ch  rssi  security                 age\n"
                   ">* Doe Family 5G                     36   -50  wpa2-psk ccmp            3s\n"
                   "   Cafe Doe                          11   -71  open                     12s\n"
                   "   (hidden)                           6   -80  wpa2-psk ccmp            1s\n"
                   "* = this driver can join it", ["Doe"], ["SSID  ", "ch  rssi", "36   -50  wpa2-psk ccmp", "(hidden)", "* = this driver"]),
    ("our driver's scan list", '"MtkScan" = "Doe Net/1/-88/wpa2; (hidden)/44/-67/wpa2!; Cafe-Doe/44/-67/open; ???/7/-99/wpa2"',
     ["Doe"], ["/1/-88/wpa2; (hidden)/44/-67/wpa2!; ", "/44/-67/open; ???/7/-99/wpa2\""]),
    ("our driver's log lines", "MtkWlan: W5 joining Doe Net (ch 44, wpa2, rssi -61)\nMtkWlan: W5 pass: associated to Doe Net (ch 44, aid 3, open)",
     ["Doe"], ["W5 joining ", "(ch 44, wpa2, rssi -61)", "associated to "]),
    ("airport scan", "                            SSID BSSID             RSSI CHANNEL HT CC SECURITY\n"
                     "                    Doe Net 5G 3c:84:6a:aa:bb:cc -61  36,+1   Y  DE WPA2(PSK/AES/AES)", ["Doe", "3c:84"], ["-61  36,+1", "SSID BSSID"]),
    ("nvram", "4D1EDE05-38C7-4A6A-9CC6-4BCCA8B38C14:MLB\tC02912345ABCDEFG1\n4D1EDE05-38C7-4A6A-9CC6-4BCCA8B38C14:ROM\t%a4^%604V%99",
     ["C02912345", "%a4^"], ["4D1EDE05-38C7-4A6A-9CC6-4BCCA8B38C14:MLB\t"]),
    ("ls and ps", "drwxr-xr-x  3 jdoe77  staff  96 Oct 21 10:11 EFI\njdoe77  512  0.0  0.1 4123 88 ??  S 10:11AM 0:01.00 /bin/zsh", ["jdoe77"], ["staff  96", "/bin/zsh"]),
    ("known mac in another spelling", "ether a4:5e:60:12:34:56\nbeacon ff ff a4 5e 60 12 34 56 00\nraw a45e60123456", ["a4 5e 60", "a45e6012"], ["beacon ff ff "]),
    ("scan json", '[{"ssid":"Doe \\"5G\\"","channel":36},{"ssid":"Cafe, Doe","channel":11}]', ["Doe"], ['"channel":36', '"channel":11']),
    ("usb serial", '"USB Serial Number" = "AB12CD34EF56"\n"kUSBSerialNumberString" = "AB12CD34EF56"', ["AB12CD34EF56"], []),
    ("names that are ordinary words", "SSID: Home\nHostname: hackintosh\n/Users/test/x\nHomeKit home test of a hackintosh",
     ["SSID: Home", "Hostname: hack", "/Users/test"], ["HomeKit home test of a hackintosh"]),
    ("a name inside another word", "SSID: Doenet\nDoenet doenetwork", ["Doenet\n", "Doenet "], ["doenetwork"]),
    ("ip addresses", "inet 192.168.1.23 netmask 0xffffff00\n198.18.0.7 > 192.168.1.23", ["192.168.1.23", "198.18.0.7"], ["netmask 0xffffff00"]),
    ("e-mail", "Contact: jane.doe@example.org.", ["jane.doe"], ["Contact: "]),
]
KEEP = [
    ("quoted version", '"CFBundleVersion" = "1.0.0.1"\n"CFBundleShortVersionString" = "2.10.3.4"'),
    ("plist version", "<key>CFBundleVersion</key>\n<string>1.0.0.1</string>"),
    ("kext version in brackets", "com.apple.driver.AppleHDA (1.2.3.4) <1 2 3>"),
    ("kext with its uuid in a panic", "com.apple.iokit.IOPCIFamily(2.9)[1A2B3C4D-5E6F-3A1B-8C9D-0E1F2A3B4C5D]@0xffffff8001c0a000->0xffffff8001c3bfff"),
    ("kernel uuid in a panic", "Kernel UUID: 1A2B3C4D-5E6F-3A1B-8C9D-0E1F2A3B4C5D\nKernelCache UUID: 1A2B3C4D5E6F3A1B8C9D0E1F2A3B4C5D"),
    ("kextstat with its uuid", "  123    0 0xffffff7f9b0d1000 0x5000 0x5000 org.watchthelight.MtkBt (1.0) 1A2B3C4D-5E6F-3A1B-8C9D-0E1F2A3B4C5D <7 6 5>"),
    ("asset name", "icon@2x.png icon@3x.png"),
    ("git remote", "git clone git@github.com:watchthelight-labs/research.git"),
    ("class id", "classid = 5, classSSID"),
    ("rom size", "ROM: 4096 bytes\nROM size: 1024 KB\nExpansion ROM = 0x0"),
    ("netmask, multicast and documentation", "netmask 255.255.0.0 224.0.0.251 239.255.255.250 192.0.2.1 203.0.113.9"),
    ("a pattern in code", 'HOSTNAME = r"[a-z][\\w.-]*"\nre.compile(r"(/Users/|/home/|C:)")\nuser = m["user"]'),
    ("c++ scope", "add::face dead::beef"),
    ("clock times", "12:34:56 11:14:50-11:14:57"),
    ("selector", "associateToWiFiNetwork:password:is8021X:"),
    ("null mac", '"IOMACAddress" = <000000000000>\n00:00:00:00:00:00 ff:ff:ff:ff:ff:ff'),
    ("generic account names", "/Users/USER/Desktop and the mac user opened Users & Groups"),
    ("addresses in a panic", "0xffffffa0a45e6012 : 0xffffff8001c0a45e"),
    ("a count under the name of a kind", '"replaced": {"MAC": 4, "SSID": 12, "HOST": 3}'),
    ("a message id in a list archive", "see https://lore.kernel.org/intel-xe/20261020101112.123-1-jane@example.org/ and"),
    ("tokens with something behind them", "Darwin HOST-1115.local 24.6.0 Darwin Kernel Version 24.6.0\nSSID: SSID-1), BSSID=MAC-4)\n"
                                          "roamed from BSSID SSID-1) on channel 6"),
    ("short hex under a secret's name", "PSK = 0x1234\npsk: 1"), ("secret placeholders", "x-api-key: <redacted>\ntoken: null\ntoken: <private>\npassword: ****"),
    ("words that contain a secret's name", "tokens=12345678\nthe token is wrong\nsetToken:forNetwork:\nUSB token: 123"),
    ("a password setting", "lock screen password = Never, FileVault off\nrequire password: immediately.\nPassword: Required;\npassword = (disabled)"),
    ("tokens", "MAC-1 SSID-2 HOST-3.local USER-1@HOST-1 ~ % ls\n/Users/USER/x\n\"IOMACAddress\" = <MAC-4>\nSSID: SSID-1, BSSID: MAC-2"),
]
REFUSE = [
    ("quoted password", '"password" = "hunter2hunter2"'), ("json password", '{"password": "hunter2hunter2"}'),
    ("plist password", "<key>password</key>\n<string>hunter2hunter2</string>"), ("plain password", "password: hunter2hunter2"),
    ("psk", 'network={ psk="hunter2hunter2" }'), ("bearer", "Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345"),
    ("url with a password", "https://jane:hunter2hunter2@example.org/x"),
    ("github token", "ghp_" + "A" * 36), ("fine-grained github token", "github_pat_" + "A1" * 20 + "_" + "b2" * 20),
    ("anthropic key", "sk-ant-api03-" + "Ab1-" * 12), ("openai key", "sk-proj-" + "Ab1_" * 12), ("aws key", "AKIA" + "ABCDEFGH23456789"),
    ("jwt", "eyJ" + "a" * 20 + ".eyJ" + "b" * 20 + "." + "c" * 20), ("discord webhook", "https://discord.com/api/webhooks/123456789012345678/" + "aB3-" * 17),
    ("private key", "-----BEGIN OPENSSH PRIVATE KEY-----"),
    ("x-api-key header", "x-api-key: abcdef0123456789abcdef0123456789"), ("api key with a prefix", "my_api_key=abcdef0123456789"),
    ("a real looking value after a setting's text", "lock screen password = Xk9vQ2mLp4, FileVault off"), ("value with a comma behind it", "password: Xk9vQ2mLp4,"),
    ("bare token", "token=abcd1234efgh5678ijkl9012"), ("basic authorization", "Authorization: Basic dXNlcjpwYXNzd29yZA=="),
    ("quoted authorization", '"Authorization": "Basic dXNlcjpwYXNzd29yZA=="'), ("curl user", "curl -u jane:hunter2xx https://example.org/x"),
    ("curl long user", "curl --user jane:hunter2xx https://example.org/x"), ("netrc", "machine example.org login jane password hunter2hunter2"),
    ("netrc on lines", "machine example.org\nlogin jane\npassword hunter2hunter2"),
    # things redact() would have replaced: a text that never went through it must not pass the gate
    ("raw ioreg mac", '"IOMACAddress" = <a45e60123456>'), ("raw plist serial", "<key>MLB</key>\n<string>C02912345ABCDEFG1</string>"),
    ("raw prompt", "[jdoe77@jdoe-box ~]$ ls"), ("raw old prompt", "Janes-MacBook-Pro:~ jdoe77$ ls"),
    ("raw wifi name", "Current Wi-Fi Network: Doe Family 5G"), ("raw uid", "uid=501(jdoe77)"),
    ("raw home path", "/Users/jdoe77/Desktop"), ("raw e-mail", "jane.doe@example.org"), ("raw address", "inet 192.168.1.23"),
]


ENC_BASE = ("jdoe77@Janes-MacBook-Pro ~ % ioreg -l | grep -i mac\n  \"IOMACAddress\" = <a45e60123456>\n"
            "  \"IOPlatformSerialNumber\" = \"C02ZK1ABCD12\"\nHostname: Jörgs-Mac\nSSID: Café Zürich\nlast line é\n")
ENC_SECRETS = ["jdoe77", "Janes-MacBook", "a45e60123456", "C02ZK1ABCD12", "Jörgs", "Zürich"]


def encodings():
    """one log in every encoding a user's text editor or Windows shell may have saved it in"""
    crlf = ENC_BASE.replace("\n", "\r\n")
    return [("utf-8", ENC_BASE.encode()), ("utf-8 with bom", b"\xef\xbb\xbf" + ENC_BASE.encode()), ("crlf", crlf.encode()),
            ("utf-16 with bom", ENC_BASE.encode("utf-16")), ("utf-16 be with bom", b"\xfe\xff" + ENC_BASE.encode("utf-16-be")),
            ("utf-16 crlf with bom", crlf.encode("utf-16")), ("utf-16 le, no bom", ENC_BASE.encode("utf-16-le")),
            ("utf-16 be, no bom", ENC_BASE.encode("utf-16-be")), ("utf-16 le ascii only", "jdoe77@Janes-MacBook-Pro ~ % ls\n".encode("utf-16-le")),
            ("latin-1", ENC_BASE.encode("latin-1", "replace")), ("cp1252", ENC_BASE.encode("cp1252", "replace"))]


def patterns():
    """every compiled pattern of redact.py, by name"""
    for name, val in sorted(vars(R).items()):
        if isinstance(val, re.Pattern):
            yield name, val
        elif isinstance(val, dict):
            yield from ((f"{name}[{k}]", v) for k, v in val.items() if isinstance(v, re.Pattern))
        elif isinstance(val, list):
            yield from ((f"{name}[{i}]", item[0]) for i, item in enumerate(val) if isinstance(item, tuple) and isinstance(item[0], re.Pattern))


SIZE = 200_000
# long runs of the characters a log is full of; none of them may take a pattern more than a moment
STRESS = {"blank lines": "\n", "blank lines with spaces": "\n  ", "spaces": " ", "tabs": "\t", "dots": ".", "dashes": "-", "hex digits": "0123456789abcdef",
          "a-": "a-", "0:": "0:", "1.": "1.", "ab:": "ab:", "a.b": "a.b", "quotes": '"', "angle": "<a", "keys": "SSID ", "at": "a@", "slashes": "/a",
          "words": "word ", "curl": "curl -x ", "login": "login a ", "machine": "machine a ", "authorization": "authorization: ", "token": "token=", "equals": "a=", "colon space": ": ", "paths": "/Users/a ", "versions": "1.2.3.4 ", "uuid": "0-", "scan": "a b "}


def slow(limit):
    """(pattern, input) pairs that take longer than limit seconds over SIZE characters. A hundredth and a tenth of the text go first: a
    pattern that is quadratic on them would need far too long on the full text, and is reported without it."""
    found = []
    for name, regex in patterns():
        for what, unit in STRESS.items():
            for size, allowed in ((SIZE // 50, 0.03), (SIZE // 10, limit / 20), (SIZE, limit)):
                text = (unit * (size // len(unit) + 1))[:size]
                for variant in (text, "x" + text + "!", text + "\n" + text[:1000]):
                    t0 = time.time()
                    for _ in regex.finditer(variant):
                        pass
                    if time.time() - t0 > allowed:
                        found.append(f"{name} on {what}: {time.time() - t0:.1f} s for {size} characters")
                        break
                else:
                    continue
                break
    return found


def main():
    want, fails, n = (sys.argv[1] if len(sys.argv) > 1 else ""), [], 0

    def result(kind, name, bad):
        nonlocal n
        n += 1
        if bad:
            fails.append(f"{kind}: {name}")
            print(f"FAIL {kind}: {name}\n     " + "\n     ".join(bad))

    for name, text, gone, stay in HIDE:
        if want in name:
            out, _ = redact(text, "jane/box", {})
            bad = [f"still there: {g}" for g in gone if g.lower() in out.lower()] + [f"lost: {s}" for s in stay if s not in out]
            again = redact(out, "jane/box", {})[0]
            bad += ["not stable on a second run: " + repr(again)] if again != out else []
            left = leftovers(out)
            bad += [f"its own output is refused: {left[:2]}"] if left else []
            result("hide", name, bad and bad + [repr(out)])
    for name, text in KEEP:
        if want in name:
            out, _ = redact(text, "jane/box", {})
            left = leftovers(text)
            result("keep", name, ([f"changed to {out!r}"] if out != text else []) + ([f"refused: {left[:2]}"] if left else []))
    for name, text in REFUSE:
        if want in name:
            result("refuse", name, [] if leftovers(text) else ["passed the gate"])
    # a report that another tool already redacted: its MAC-3 is not our first MAC
    files, m = ['"IOMACAddress" = <a45e60123456>', "ether MAC-3, BSSID MAC-1, SSID SSID-2"], {}
    for f in files:
        reserve(f, "jane/box", m)
    out = [redact(f, "jane/box", m)[0] for f in files]
    result("set", "tokens of another tool are not reused", [] if out == ['"IOMACAddress" = <MAC-4>', files[1]] else [repr(out)])
    old = {"machines": {"jane/box": {"SSID": {"SSID-1)": "SSID-1", "Doe Net": "SSID-2"}, "HOST": {"HOST-3.local": "HOST-4"}}}}
    text = "BSSID=MAC-9, ssid SSID-1), host HOST-3.local"
    result("set", "tokens an old run stored as values", [] if redact(text, "jane/box", old)[0] == text else [redact(text, "jane/box", old)[0]])
    result("set", "a private value blocks", [] if leftovers("on Doe Net now", old) else ["passed the gate"])
    for name, raw in encodings():
        if want in "encoding " + name:
            text = decode(raw)
            out = redact(text, "jane/box", {})[0]
            bad = [f"still there: {x}" for x in ENC_SECRETS if x.lower() in out.lower() and x.encode("latin-1", "replace") in ENC_BASE.encode("latin-1", "replace")]
            bad += ["NUL left in the text"] if "\0" in text else []
            bad += ["byte order mark left"] if "\ufeff" in text else []
            result("encoding", name, bad and bad + [repr(out[:200])])
    for name, text in (("lone surrogate", 'x "ab\ud800cd"\njdoe77@box ~ % ls'), ("lone carriage returns", "Current Wi-Fi Network: Doe Net\r\r\nC02ZK1ABCD12\rjdoe77@box ~ % ls\r")):
        if want in "encoding " + name:
            out = redact(text, "jane/box", {})[0]
            bad = []
            try:
                out.encode("utf-8")
            except UnicodeEncodeError:
                bad.append("cannot be written as UTF-8")
            bad += ["not stable on a second run: " + repr(redact(out, "jane/box", {})[0])] if redact(out, "jane/box", {})[0] != out else []
            bad += [f"still there: {x}" for x in ("Doe Net", "jdoe77") if x in out]
            result("encoding", name, bad and bad + [repr(out)])
    if want in "pattern speed":
        bad = slow(1.5)
        result("speed", "no pattern is slow on 200,000 characters of anything", bad)
        for what, unit in (("blank lines", "\n"), ("dots", "1."), ("hex dashes", "ab-"), ("blank lines with spaces", "\n" + " " * 100)):
            t0 = time.time()
            leftovers(redact(unit * (SIZE // len(unit)), "jane/box", {})[0])
            result("speed", f"redact and gate on {what}", [f"{time.time() - t0:.1f} s"] if time.time() - t0 > 6 else [])
    print(f"{n - len(fails)} of {n} cases pass")
    print("FAIL" if fails else "PASS")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
