#!/usr/bin/env python3
# <wtl> project: research | file: tools/redact.py | author: watchthelight </wtl>
"""Redact a log before it goes into this public repo.

Hardware identity, network data and user names become tokens that stay the same for one machine (SERIAL-1, MAC-2,
SSID-1 ...), so two logs from the same machine still line up. The value-to-token map is private and lives outside
this repo (pass it with --map); without it the tokens are still consistent inside one run.

  python tools/redact.py --map <private map.json> --machine <username>/<machine> <in> [<out>]

As a module: redact(text, machine, mapping) -> (text, hits) and leftovers(text) -> [problems].
Works on Python 3.9 (the macOS system Python). tests/test_redact_cases.py has one case per rule.
"""
import argparse
import base64
import binascii
import json
import re
import sys
from pathlib import Path
from urllib.parse import unquote_to_bytes

VERSION = "3"

# Map values that are also published defaults, so they appear in every user's logs: MtkWlan's shipped
# MtkAutoOpenSsids list (Info.plist, README). They stay tokens in our own logs but do not block anyone else's.
PUBLIC_VALUES = {"boingo 5ghz", "boingo"}
DOC_IP = ("192.0.2.", "198.51.100.", "203.0.113.")      # RFC 5737: addresses for documentation
# our own tokens, also with something behind them ("HOST-1.local", "SSID-1) on channel 6"): already redacted. Old runs
# stored a few of them as values, and those must not block or rewrite a log that uses the same token
KINDS = "SERIAL|MLB|ROM|UUID|SSID|MAC|HOST|IP|EMAIL|USER"
TOKEN_SHAPE = re.compile(rf"(?i)^(?:{KINDS})-\d+(?![\w-])")
TOKEN = re.compile(rf"(?i)(?<![\w-])({KINDS})-(\d+)(?![\w-])")
# placeholders other tools (and macOS's log privacy) already put in place of a value; never tokenised
PLACEHOLDER = re.compile(r"(?i)^\(?<?(?:redacted|private|null|nil|none|hidden|n/?a|unknown|\?+|-|)>?\)?$")
# names of accounts, hosts and networks that are also ordinary words: replaced where they stand as a name, but not
# searched for in the rest of the text
COMMON_NAMES = set("admin administrator apple bash computer default desktop guest hack hackintosh hidden home host hotspot "
                   "imac intel internet kernel laptop linksys local localhost login mac macbook macos mobile name netgear "
                   "network nobody office owner password phone private public root router shared staff system test unknown "
                   "user users wheel wifi wi-fi wireless wlan daemon zsh amd nvidia lenovo asus dell acer gigabyte huawei "
                   "xiaomi windows linux ubuntu debian fedora".split())

# Public constants that look like identifiers but identify nobody: EFI variable GUIDs OpenCore and Apple
# use, GPT partition types, all-zero/broadcast values.
ALLOW = {
    # EFI / OpenCore / Apple NVRAM GUIDs
    "7C436110-AB2A-4BBB-A880-FE41995C9F82", "4D1EDE05-38C7-4A6A-9CC6-4BCCA8B38C14",
    "4D1FDA02-38C7-4A6A-9CC6-4BCCA8B38C14", "8BE4DF61-93CA-11D2-AA0D-00E098032B8C",
    "5EDDA193-A070-416A-85EB-2A1181F45B18", "E09B9297-7928-4440-9AAB-D1F8536FBF0A",
    "36C28AB5-6566-4C50-9EBD-CBB920F83843", "D8F0CCF5-580E-4334-87B6-9FBBA831271F",
    "8D63D4FE-BD3C-4AAD-881D-86FD974BC1DF", "EB704011-1402-11D3-8E77-00A0C969723B",
    "4D1FDA02-38C7-4A6A-9CC6-4BCCA8B30102", "BE74FCF7-0B7C-49F3-9147-01F4042E6842",
    "64517CC8-6561-4051-B03C-5964B60F4C7A",
    "00000000-0000-0000-0000-000000000000",
    # GPT partition types
    "C12A7328-F81F-11D2-BA4B-00A0C93EC93B", "7C3457EF-0000-11AA-AA11-00306543ECAC",
    "48465300-0000-11AA-AA11-00306543ECAC", "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7",
    "E3C9E316-0B5C-4DB8-817D-F92DF00215AE", "DE94BBA4-06D1-4D40-A16A-BFD50179D6AC",
    "426F6F74-0000-11AA-AA11-00306543ECAC", "52637672-7900-11AA-AA11-00306543ECAC",
    "0FC63DAF-8483-4772-8E79-3D69D8477DE4",
    "00:00:00:00:00:00", "FF:FF:FF:FF:FF:FF",
}

HEX = r"[0-9A-Fa-f]"
OCTET = r"(?:25[0-5]|2[0-4]\d|1?\d?\d)"
UUID_RE = re.compile(rf"\b{HEX}{{8}}-{HEX}{{4}}-{HEX}{{4}}-{HEX}{{4}}-{HEX}{{12}}\b")
MAC_RE = re.compile(rf"(?<![0-9A-Fa-f:-]){HEX}{{2}}([:-]){HEX}{{2}}(?:\1{HEX}{{2}}){{4}}(?![0-9A-Fa-f:-])")
# netstat drops the leading zero of each MAC octet ("0c" prints as "c"); the short form needs one such octet
MAC_SHORT_RE = re.compile(rf"(?<![\w:.-])((?:{HEX}{{1,2}}:){{5}}{HEX}{{1,2}})(?![\w:])")
# Bonjour and home-router host names; service names start with "_" and are left alone
LOCAL = r"\.(?:local|lan|localdomain|fritz\.box|home\.arpa)"
LOCAL_HOST_RE = re.compile(rf"(?<![\w.-])([A-Za-z0-9][A-Za-z0-9-]{{1,62}}){LOCAL}\b")
# a full stop right after an address ends a sentence; only a digit (or ".digit") means it is part of a longer number.
# tcpdump prints address.port ("192.0.2.1.68"): take the four octets, keep the port
IPV4_RE = re.compile(rf"(?<!\d)(?<!\d\.)({OCTET}(?:\.{OCTET}){{3}})(?!\d|\.\d)")
IPV4_PORT_RE = re.compile(rf"(?<![\d.])({OCTET}(?:\.{OCTET}){{3}})\.\d{{1,5}}(?=[\s:,>)]|$)", re.M)
# IPv6 candidates; _is_ipv6 then keeps only "::" forms or the full eight groups, so clock times (12:34:56),
# MAC-like strings and C++ names (add::face) are left alone
IPV6_RE = re.compile(rf"(?<![\w:])((?:{HEX}{{0,4}}:){{2,7}}{HEX}{{0,4}}(?:%\w+)?)(?![\w:])")
# not "icon@2x.png" and not the user name of a git remote
EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])(?!git@|noreply@)[A-Za-z0-9._%+-]{1,64}@(?!\d+x\.)(?!users\.noreply\.github\.com)[A-Za-z0-9.-]+\."
                      r"(?!(?:png|jpe?g|gif|icns|svg|tiff?|pdf|plist|kext|dylib|swift|cpp|h|c|m)\b)[A-Za-z]{2,}\b")
# a home folder; with a space in its name only when the path goes on behind it
HOME_RE = re.compile(r"(/Users/|/home/|[A-Za-z]:\\{1,2}Users\\{1,2})(?!(?:Shared|USER|Public|Default)\b)"
                     r"(\w[^/\\\s\"'<>:|]*(?: [^/\\\s\"'<>:|]+){1,2}(?=[/\\])|\w[^/\\\s\"'<>:|]*)")
NAME = r"[A-Za-z][\w.-]*"
HOSTNAME = r"[A-Za-z0-9][\w.-]*"
# (pattern, kinds of its groups)
NAMES = [
    # shell prompts of a pasted line: "user@host ~ % cmd", "user@host:~$ cmd", "[user@host dir]$ cmd", "host:~ user$ cmd"
    (re.compile(rf"(?m)^(?:\([\w.-]+\) )?({HOSTNAME})@({HOSTNAME})(?=(?: \S+ |:\S* ?)[%$#](?: |$))"), ("USER", "HOST")),
    (re.compile(rf"(?m)^\[({HOSTNAME})@({HOSTNAME}) [^\]\n]*\][%$#]"), ("USER", "HOST")),
    (re.compile(rf"(?m)^({HOSTNAME}):[~/\w][^\s:]* ({NAME})[$#] "), ("HOST", "USER")),
    # uname -a, and the host column of a syslog line
    (re.compile(rf"\bDarwin ({HOSTNAME}) \d+\.\d+\.\d+ Darwin Kernel Version"), ("HOST",)),
    (re.compile(rf"(?m)^[A-Z][a-z]{{2}} [ \d]\d \d\d:\d\d:\d\d ({HOSTNAME}) [\w.() -]+\[\d+\]"), ("HOST",)),
    # id, sudo, env, "User:" lines, ls -l, ps aux
    (re.compile(rf"\bu?id=\d+\(({NAME})\)(?= gid=|,|$|\s)"), ("USER",)),
    (re.compile(rf"\bsudo(?:\[\d+\])?:\s+({NAME}) :"), ("USER",)),
    (re.compile(rf"(?m)^[ \t]*(?:User|USER|LOGNAME|SUDO_USER|Login)\s*[:=]\s*({NAME})(?=\s*(?:\(\d+\))?\s*$)"), ("USER",)),
    (re.compile(r"(?mi)^[ \t]*(?:user ?name|account name|full name|real ?name|login name)\s*[:=]\s*(\S+(?: \S+){0,2})\s*$"), ("USER",)),
    (re.compile(rf"(?m)^[-dlbcps][-rwxsStT]{{9}}[@+.]?\s+\d+\s+({NAME})\s+(?:staff|wheel|admin|everyone|{NAME})\s+[\d,]+"), ("USER",)),
    (re.compile(rf"(?m)^({NAME})\s+\d+\s+\d+\.\d\s+\d+\.\d\s+\d+\s+\d+\s"), ("USER",)),
    # networksetup, airport -s, a quoted name behind the word SSID, and what WTLWireless prints: its scan list, its scan
    # table, its join lines
    (re.compile(r"(?m)^Current Wi-Fi Network: (.+?)\s*$"), ("SSID",)),
    (re.compile(rf"(?m)^[ \t]*(\S.*?) (?=(?:{HEX}{{2}}:){{5}}{HEX}{{2}}\s+-\d+\s+\d)"), ("SSID",)),
    (re.compile(r"\bSSID\s+\"([^\"\n]+)\""), ("SSID",)),
    (re.compile(r"(?:(?<=\")|(?<=; ))([^;\"\n]{1,64}?)(?=/\d{1,3}/-\d{1,3}/(?:open|wpa|wep|sae|owe|rsn))"), ("SSID",)),
    (re.compile(r"(?m)^[> ][* ] (\S.*?)(?= +\d{1,3} +-\d{1,3}  \S)"), ("SSID",)),
    (re.compile(r"\b(?:joining|associated to) (.{1,32}?)(?= \(ch \d)"), ("SSID",)),
]

# key names per kind. Values are taken from ioreg ("Key" = "value" / <hex>), JSON, system_profiler ("Key: value"),
# nvram -p (Key<tab>value), property lists (<key>Key</key><string>value</string>) and OpenCore ("OC: Setting SSN value")
KEYS = [
    ("SERIAL", r"(?i:serial[ _-]?(?:number|num|no)(?:string)?(?: \(system\))?)|\b(?:HW_)?SSN"),
    ("MLB", r"\b(?:HW_)?MLB|(?i:board[ _-]serial)"),
    ("ROM", r"\b(?:HW_)?ROM"),
    ("UUID", r"(?i:IOPlatformUUID|(?:hardware|platform)[ _-]?uuid|SystemUUID|provisioning[ _]udid|system-id|crashreporter key)"),
    ("SSID", r"(?<![Bb])(?:SSID|Ssid|\bssid)(?:_STR|String|Name)?|Network Name|Current Network"),
    ("MAC", r"(?i:bssid|mac[ _-]?addr(?:ess)?|IOEthernetAddress|permanent[ _-]address|bd_addr|hwaddr|fallbackMAC|"
            r"(?:bluetooth|controller|device)[ _-]?address)"),
    ("HOST", r"(?i:\b(?:computer|local ?host|host|node) ?name)"),
    ("EMAIL", r"(?i:apple[ _]?id)"),
]
SEP = r"(?P<k>\")?(?:[ \t]*[=:][ \t]*|\t)"
# a value without quotes ends at the line's end, before the next field, or (except in network names) at a bracket or comma
NEXT = r"\s*$|\s{2,}|\s+[\w.-]{1,24}=|[,;]\s*\"?[\w .-]{1,24}\"?\s*[=:]"
VALUE = r"(?:\"(?P<q>(?:[^\"\\\n]|\\.)*)\"|<(?P<a>[^>\n]*)>|(?P<b>[^\s\"<>(\[{][^\n]*?)(?=" + NEXT
FIELD = {kind: re.compile("(?m)(?:" + key + ")" + SEP + VALUE + (r")(?(k)(?!)))" if kind == "SSID" else r"|[,;)}\]]| [(]))"))
         for kind, key in KEYS}     # an SSID behind a quoted key is quoted too: "SSID": 12 is a count
PLIST = {kind: re.compile(rf"<key>[^<\n]*(?:{key})</key>\s*<(?:string|data)>\s*(?P<q>[^<]*?)\s*</") for kind, key in KEYS}
OPENCORE = re.compile(r"OC: Setting (?:HW_)?(SSN|MLB|ROM) (\S+)")
SSID_LIST = re.compile(r"(?<=Ssids)\"?\s*=\s*\((?:\"[^\"\n]*\"|[^)\"\n])*\)")

# a few things are never published, token or not
WORDS = r"pass(?:phrase|word|wd)|psk|pmk|client[_-]secret|secret[_-]?key|api[_-]?key|(?:access|auth)[_-]?token"
# a setting's value ("lock screen password = Never, FileVault off") is no password
SETTING = r"(?:never|always|none|required|optional|enabled|disabled|immediately|unknown|unchanged|default|empty|missing|removed|hidden|redacted|private|null)"
SECRETS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key"),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,})"), "GitHub token"),
    (re.compile(r"\b(?:xox[abposr]-[\w-]{10,}|sk-[\w-]{20,}|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{35})"), "API token"),
    (re.compile(r"\beyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}"), "JSON web token"),
    (re.compile(r"(?i)\bbearer\s+[\w.~+/-]{20,}"), "bearer token"),
    (re.compile(r"\b[MN][A-Za-z\d]{23,25}\.[\w-]{6}\.[\w-]{27,38}\b"), "Discord token"),
    (re.compile(r"discord(?:app)?\.com/api/webhooks/\d+/[\w-]{20,}"), "Discord webhook"),
    (re.compile(r"(?<![A-Za-z0-9+.-])[a-z][a-z0-9+.-]*://[^\s/:@\"'<>]+:[^\s/@\"'<>]{3,}@"), "URL with a password"),
    # an Objective-C selector ("associateToWiFiNetwork:password:is8021X:") names a parameter, it holds no value; "0x1234" is a
    # number, not a key
    (re.compile(rf"(?i)(?<![A-Za-z0-9])(?:{WORDS})[\"']?[ \t]*[:=][ \t]*(?![A-Za-z]\w*:)[\"']?(?![<(]?{SETTING}\b)"
                r"(?!0x[0-9a-f]{1,8}\b)[^\s\"']{5,}[^\s\"',;.)\]}]"), "credential"),
    (re.compile(r"(?i)(?<![A-Za-z0-9])token[\"']?[ \t]*[:=][ \t]*[\"']?(?=[\w+/=-]{0,64}\d)(?=[\w+/=-]{0,64}[a-z])[\w+/=-]{16,512}"), "credential"),
    (re.compile(r"(?i)\bauthorization[\"']?[ \t]*[:=][ \t]*[\"']?(?:basic|digest|negotiate|token|apikey)[ \t]+(?!<?redacted)[^\s\"']{8,}"), "credential"),
    (re.compile(r"(?i)\b(?:curl|wget|http)\b[^\n]{0,300}?[ \t](?:-u|--user|--proxy-user)[ =]+[\"']?[^\s:\"']+:[^\s\"']{3,}"), "credential"),
    (re.compile(r"(?i)\blogin[ \t]+\S+\s+password[ \t]+(?!<?redacted)\S{4,}|\bmachine[ \t]+\S+\s+password[ \t]+\S{4,}"), "credential"),
    (re.compile(rf"(?i)<key>[^<\n]*(?:{WORDS})</key>\s*<string>[^<]{{4,}}</"), "credential"),
]


def decode(raw: bytes, strict: bool = False) -> str:
    """Text of a file as every tool reads it: UTF-8 with or without a byte order mark, UTF-16 with a mark or recognised by
    its NUL bytes (PowerShell's > writes it), else UTF-8 where a byte that is not valid becomes U+FFFD (strict: an error)."""
    errors = "strict" if strict else "replace"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors)
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors)
    head = raw[:4096]
    even, odd = head[0:len(head):2].count(0), head[1:len(head):2].count(0)
    if len(head) >= 4 and max(even, odd) * 4 >= len(head) // 2 and min(even, odd) * 10 <= max(even, odd):
        return raw.decode("utf-16-le" if odd > even else "utf-16-be", errors)
    return raw.decode("utf-8", errors)


def clean(text: str) -> str:
    """what a text is stored as: LF line ends (a lone CR ends a line too), no NUL, no byte order mark, no lone surrogate"""
    text = re.sub(r"\r+\n|\r", "\n", text.replace("\0", "").replace("\ufeff", ""))
    return re.sub("[\ud800-\udfff]", "\ufffd", text) if re.search("[\ud800-\udfff]", text) else text


def _is_ipv6(s: str) -> bool:
    core = s.split("%")[0]
    groups = [g for g in core.split(":") if g]
    return len(groups) >= 2 and ("::" in core or core.count(":") == 7) and any(c.isdigit() for c in core)


def _bytes(v: str, n: int):
    """n bytes from 'a45e..', 'a4 5e ..', 'a4:5e:..', netstat's '4:5e:..', base64 or nvram's %a4^..; else None"""
    parts = re.split(r"[ :-]", v)
    if len(parts) == n and all(re.fullmatch(HEX + "{1,2}", p) for p in parts):
        return bytes(int(p, 16) for p in parts)
    if re.fullmatch(rf"(?:0x)?{HEX}{{{2 * n}}}", v):
        return bytes.fromhex(v[-2 * n:])
    try:
        raw = unquote_to_bytes(v) if "%" in v else base64.b64decode(v, validate=True)
    except (binascii.Error, ValueError):
        return None
    return raw if len(raw) == n else None


def _normal(kind: str, v: str):
    """the form a value is stored under, or None when it is not a value of this kind"""
    if not v or PLACEHOLDER.match(v) or "redacted" in v.lower():
        return None
    if kind == "MAC":
        b = _bytes(v, 6)
        mac = b.hex(":").upper() if b else None
        return None if mac in ALLOW else mac
    if kind == "ROM":
        b = _bytes(v, 6)
        return b.hex().upper() if b and any(b) else None
    if kind == "UUID":
        h = v.replace("-", "").upper()
        if len(h) == 32 and re.fullmatch(HEX + "+", h):
            h = f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"
            return None if h in ALLOW else h
        return h if re.fullmatch(HEX + "{40}", h) else None      # CrashReporter Key
    if kind in ("SERIAL", "MLB"):
        return v.upper() if re.fullmatch(r"[\w/+.-]{5,}", v) and re.search(r"\d", v) and not re.fullmatch(r"0x\w+|0+", v) else None
    if kind == "SSID" and v.lower() in ("yes", "no", "on", "off", "true", "false"):
        return None
    if kind in ("HOST", "USER") and re.search(r"[\"\[\]{}|\\<>=]", v):      # code, not a name
        return None
    if kind == "HOST" and (v.lower() in ("localhost", "localhost.local", "broadcasthost") or v.isdigit()):
        return None
    if kind == "USER" and (v.lower() in ("root", "nobody", "daemon", "user", "users") or v.startswith("_")):
        return None
    return v


class Tokens:
    """value -> token for one machine, persisted in the private map."""

    def __init__(self, mapping: dict, machine: str):
        self.m = mapping.setdefault("machines", {}).setdefault(machine, {})
        self.used = mapping.get("used", {}).get(machine, {})
        self.owner = machine.split("/")[0].lower()     # the folder is named after the GitHub user: public already
        self.hits = {}

    def get(self, kind: str, value: str):
        """the token for a value, or None when it has to stay as it is"""
        key, tail = value.strip(), ""
        if TOKEN_SHAPE.match(key):     # already one of ours (HOST-1.local): a rescrub must not renumber it
            return None
        if kind == "HOST" and re.search(LOCAL + "$", key):      # one machine, one token: with and without .local
            key, tail = re.fullmatch(rf"(.*?)({LOCAL})", key).groups()
        if kind in ("SERIAL", "MLB", "ROM", "UUID", "MAC", "SSID", "HOST", "USER"):
            key = _normal(kind, key)
            if key is None or (kind == "USER" and key.lower() == self.owner):
                return None
        table = self.m.setdefault(kind, {})
        if key not in table:
            table[key] = f"{kind}-{max([self.used.get(kind, 0), *(int(t.rsplit('-', 1)[1]) for t in table.values())]) + 1}"
        self.hits[kind] = self.hits.get(kind, 0) + 1
        return table[key] + tail


def _swap(tok: Tokens, m, groups):
    """the match with each (group, kind) replaced by its token"""
    text, base = m.group(0), m.start()
    for group, kind in sorted(groups, key=lambda g: -m.start(g[0])):
        if m.group(group) is not None:
            value = m.group(group)
            token = tok.get(kind, value.replace('\\"', '"'))
            if token:
                text = text[:m.start(group) - base] + token + text[m.end(group) - base:]
    return text


def _public_uuid(m) -> bool:
    """a build's UUID (kernel, kext, library): needed to find its symbols, and the same on every machine"""
    before, after = m.string[max(0, m.start() - 40):m.start()], m.string[m.end():m.end() + 12]
    return bool(re.search(r"(?i)kernel ?(?:cache|collection)? uuid: *$", before)
                or (before.endswith(")[") and after.startswith("]"))
                or (re.search(r"\([\w.]+\) $", before) and after.startswith(" <"))
                or (before.endswith("<") and after.startswith("> /"))
                or re.match(r" \((?:x86_64|arm64)", after))


def _public_email(m) -> bool:
    """a message id in the address of a mailing list archive (https://lore.kernel.org/<list>/2026...@example.org/)"""
    return m.string[max(0, m.start() - 200):m.start()].split(" ")[-1].count("://") > 0


def _public_ip(m) -> bool:
    first = int(m.group(1).split(".")[0])
    if first in (0, 127, 255) or 224 <= first <= 239 or m.group(1).startswith(DOC_IP):     # any, loopback, netmask, multicast
        return True
    before = m.string[max(0, m.start() - 60):m.start()]
    # "version 1.0.8.2", "CFBundleVersion" = "1.0.0.1", com.apple.driver.AppleHDA (1.2.3.4): versions, not addresses
    return bool(re.search(r"(?i)(?:version\w*|\bver|\bv)[\s\"':=<(]*$|version</key>\s*<string>$|\b[a-z]+(?:\.[\w-]+)+ ?\($", before))


def _ssid_blocks(text: str, tok: Tokens) -> str:
    # system_profiler SPAirPortDataType lists networks as an indented "<name>:" line under "Current Network Information:"
    # and "Other Local Wi-Fi Networks:"; networksetup lists them, one per tab-indented line, under "Preferred networks on"
    out, mode, depth = [], "", 0
    for line in text.split("\n"):
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        if stripped in ("Current Network Information:", "Other Local Wi-Fi Networks:", "Preferred Networks:"):
            mode, depth = "profiler", indent
        elif stripped.startswith("Preferred networks on "):
            mode, depth = "setup", indent
        elif mode and stripped and indent <= depth:
            mode = ""
        elif mode and stripped and (mode == "setup" or (stripped.endswith(":") and indent == depth + 2)):
            name = stripped if mode == "setup" else stripped[:-1]
            line = line.replace(name, tok.get("SSID", name) or name, 1)
        out.append(line)
    return "\n".join(out)


def _spellings(kind: str, value: str):
    """how a known value can be written, lower case"""
    v = value.lower()
    if kind == "MAC":
        return [v, v.replace(":", "-"), v.replace(":", " "), v.replace(":", "")]
    if kind == "UUID":
        return [v, v.replace("-", "")]
    if kind == "SSID":
        return [v, v.encode().hex()]
    return [v]


def known_values(table: dict, text: str):
    """(pattern, {spelling: token}) for the values of one machine that occur in a text; (None, {}) if there are none.
    The plain search comes first: a pattern of every value a machine ever had takes minutes on a large log."""
    low, found = text.lower(), {}
    for kind, values in table.items():
        for value, token in values.items():
            if len(value) < 4 or PLACEHOLDER.match(value) or TOKEN_SHAPE.match(value) or value.lower() in PUBLIC_VALUES \
                    or (kind == "IP" and value.startswith(DOC_IP)) \
                    or (kind in ("USER", "HOST", "SSID") and value.lower() in COMMON_NAMES):
                continue
            for spelling in _spellings(kind, value):
                if spelling in low:
                    edge = HEX if kind == "MAC" else "[A-Za-z0-9]" if kind in ("USER", "HOST", "SSID") else None
                    found.setdefault(spelling, (token, rf"(?<!{edge}){re.escape(spelling)}(?!{edge})" if edge else re.escape(spelling)))
    if not found:
        return None, {}
    order = sorted(found, key=len, reverse=True)
    return re.compile("|".join(found[s][1] for s in order), re.I), {s: found[s][0] for s in order}


def replace_known(text: str, table: dict) -> str:
    regex, tokens = known_values(table, text)
    return regex.sub(lambda m: tokens.get(m.group(0).lower(), m.group(0)), text) if regex else text


def reserve(text: str, machine: str, mapping: dict):
    """Note the tokens a log already carries (WTLWireless's report script uses the same names): new ones get higher
    numbers, so MAC-1 never means two things in one set of files. Call it for every file of a set before redact()."""
    used = mapping.setdefault("used", {}).setdefault(machine, {})
    for m in TOKEN.finditer(text):
        kind = m.group(1).upper()
        used[kind] = max(used.get(kind, 0), int(m.group(2)))


def redact(text: str, machine: str, mapping: dict):
    """Returns (redacted text, {kind: count})."""
    text = clean(text)   # stored with LF, so the hashes in meta.json hold everywhere
    reserve(text, machine, mapping)
    tok = Tokens(mapping, machine)

    def shape(regex, kind, group=0, skip=lambda m: False):
        def sub(m):
            v = m.group(group)
            token = None if v.upper() in ALLOW or skip(m) else tok.get(kind, v)
            return m.group(0).replace(v, token) if token else m.group(0)
        return regex.sub(sub, text)

    def home(m):
        name = m.group(2)
        tok.get("USER", name)
        return m.group(1) + ("USER" if not TOKEN_SHAPE.match(name) else name)

    text = OPENCORE.sub(lambda m: _swap(tok, m, [(2, {"SSN": "SERIAL"}.get(m.group(1), m.group(1)))]), text)
    for kind, _ in KEYS:
        text = PLIST[kind].sub(lambda m, k=kind: _swap(tok, m, [("q", k)]), text)
        text = FIELD[kind].sub(lambda m, k=kind: _swap(tok, m, [("q", k), ("a", k), ("b", k)]), text)
    text = SSID_LIST.sub(lambda m: re.sub(r"(?<=[(,])\s*\"([^\"]+)\"", lambda n: n.group(0) if n.group(1).lower() in PUBLIC_VALUES
                                          else _swap(tok, n, [(1, "SSID")]), m.group(0)), text)
    text = _ssid_blocks(text, tok)
    text = HOME_RE.sub(home, text)
    for regex, kinds in NAMES:
        text = regex.sub(lambda m, k=kinds: _swap(tok, m, list(enumerate(k, 1))), text)
    text = shape(UUID_RE, "UUID", skip=_public_uuid)
    text = shape(MAC_RE, "MAC")
    text = shape(MAC_SHORT_RE, "MAC", 1)
    text = shape(LOCAL_HOST_RE, "HOST", 1)
    text = shape(IPV6_RE, "IP", 1, lambda m: not _is_ipv6(m.group(1)))
    text = shape(IPV4_PORT_RE, "IP", 1, _public_ip)
    text = shape(IPV4_RE, "IP", 1, _public_ip)
    text = shape(EMAIL_RE, "EMAIL", skip=_public_email)
    # second guard: every value this machine ever had, anywhere in the text (also catches a serial printed
    # without its key, the way the OpenCore log redactor does)
    return replace_known(text, tok.m), tok.hits


def leftovers(text: str, mapping: dict = None, machine: str = "-/-"):
    """Anything that still looks like an identity or a secret. Empty list = safe to publish.
    The test for identities is the redactor itself: with an empty map it must find nothing left to replace."""
    problems = []
    for regex, what in SECRETS:
        for m in regex.finditer(text):
            problems.append(f"line {text.count(chr(10), 0, m.start()) + 1}: {what}")
    again, hits = redact(text, machine, {})
    if hits:
        old, new = clean(text).split("\n"), again.split("\n")
        lines = [n for n, (a, b) in enumerate(zip(old, new), 1) if a != b] if len(old) == len(new) else []
        problems.append("still identifying: " + ", ".join(f"{k} x{v}" for k, v in sorted(hits.items()))
                        + (f" (line {', '.join(map(str, lines[:8]))})" if lines else ""))
    if mapping:   # no known private value may survive anywhere
        for table in mapping.get("machines", {}).values():
            regex, _tokens = known_values(table, text)
            if regex and regex.search(text):
                problems.append("a value from the private map is still present")
                break
    return problems


def load_map(path):
    p = Path(path) if path else None
    if p and p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"version": 1, "machines": {}}


def save_map(path, mapping):
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(mapping, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--map", help="private value-to-token map (JSON); kept outside this repo")
    ap.add_argument("--machine", required=True, help="<username>/<machine>")
    ap.add_argument("src")
    ap.add_argument("dst", nargs="?")
    a = ap.parse_args()
    mapping = load_map(a.map)
    text, hits = redact(decode(Path(a.src).read_bytes()), a.machine, mapping)
    left = leftovers(text, mapping, a.machine)
    if left:
        sys.exit("refusing, still identifying:\n  " + "\n  ".join(left[:20]))
    save_map(a.map, mapping)
    if a.dst:
        Path(a.dst).parent.mkdir(parents=True, exist_ok=True)
        with open(a.dst, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    else:
        sys.stdout.write(text)
    print("redacted: " + (", ".join(f"{k} {v}" for k, v in sorted(hits.items())) or "nothing found"), file=sys.stderr)


if __name__ == "__main__":
    main()
