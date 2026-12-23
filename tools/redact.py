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
import bisect
import binascii
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import unquote_to_bytes

VERSION = "3.1"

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

# words of the project and of the machines it runs on: replaced where they stand as a name, never searched for elsewhere
PROJECT_WORDS = set("legion github master main boot debug kext kexts tahoe nvram acpi opencore thinkpad bios efi driver drivers kernel hackintosh "
                    "nvgfx xegfx wtl 15iax10 83f0 sequoia sonoma ventura monterey macos windows bootdump research agents project-legion nullmoth "
                    "mtkwlan mtkbt mtkwlannative wtlwireless wtlintelgfx kcabi legioncpupower legion-reboot hackintosh-feature-test wifi-guard "
                    "numpad-arrows gpu-guard watchthelight".split())
STOP = COMMON_NAMES | PROJECT_WORDS
# words of four and five letters that stand in the logs of at least three testers' machines: vocabulary, not somebody's name
LOG_WORDS = set("aacp about accel added addr after agent agpm alcid alive alloc allow alone amfi apfs apply args arrow async audio "
                "authd auto avrcp back base below blend block bool boost build built bulk busy byte bytes cache call calls card cause "
                "char check child chip class clear clock cloud cmio code cold conn const copy core cores could count cpus crash ctrl "
                "data dead depth diag diff dirty disk dock does done down draw drmn dylib eapol edid empty ends enter entry error ether "
                "event exist exit extra fail fails false fast fault fence ffff file files find fired first flag flags flip flips flush "
                "force found frame free from front full func gatt ggtt grep group guard half have head heard high holds homed hooks "
                "hostb https idle igpu image index inet info init input into intr ioctl iokit iommu ioreg issue joins keeps kern keys "
                "labs lake lane last later layer left lifs like lilu limit line lines link linkd list live load lock logs long look "
                "looks loop lower mach made mask media menu metal milod minor misc mode model modes most multi names netif never none "
                "nopn note null nvmtl omen once only open osset other over page pages panel panic part party pass path pcib pcie pcode "
                "peer phys pipe pitch plane plist plus port post power probe proxy pull qdrop queue range read reads ready real refs "
                "reply reset rest role runs same scan seen self send share short show side since size skip slow slpc smart space speed "
                "spin split ssid ssids stage stall start state stats stay step steps still store sudo surf sync tail task tccd team "
                "text than that there they third this time timed timer title tool tools total trace trans trap tree tries true type "
                "uart ugcig ugscg uhli uhlwi ultra umci umcs using uuid value vers view vlan vmap void vram wait wake want warn well "
                "were what when which while whole will wired with work works would write your zero".split())


def searchable(kind: str, value: str) -> bool:
    """whether a value of the map is specific enough to be an identifier when it is found anywhere in a text. A value that is
    not stays in the map and is still replaced where it stands behind its key, only the search in the rest of the text is skipped."""
    v = value.lower().strip()
    if len(v) < 4 or v in STOP or re.fullmatch(r"[\d._:/-]+", v):      # short, a word of the project, numbers, dates, versions
        return False
    if all(part in STOP or part.isdigit() for part in re.split(r"[^a-z0-9]+", v) if part):      # "legion-5"
        return False
    if kind in ("USER", "HOST", "SSID") and v in LOG_WORDS:
        return False
    if kind in ("SERIAL", "MLB") and not (len(v) >= 8 and re.search(r"\d", v)):
        return False
    return True


# GitHub names of this project's own accounts and bots, and (added by the tools) of everybody who has a folder under logs/: a
# user name that is public already is never replaced
PUBLIC_USERS = {"watchthelight", "watchthelight-labs", "related-watch"}


class UpperSet(set):
    """a set of strings that keeps and finds them in upper case, so a look-up costs the same for ten entries and for ten thousand"""

    def __init__(self, items=()):
        super().__init__(x.upper() for x in items)

    def __contains__(self, x):
        return super().__contains__(x.upper())

    def add(self, x):
        super().add(x.upper())

    def discard(self, x):
        super().discard(x.upper())

    def update(self, *more):
        super().update(x.upper() for items in more for x in items)

    def difference_update(self, *less):
        super().difference_update({x.upper() for items in less for x in items})


# Public constants that look like identifiers but identify nobody: EFI variable GUIDs OpenCore and Apple
# use, GPT partition types, all-zero/broadcast values. A set a caller may extend (ALLOW.update({...})):
# a value in it is never replaced by redact(), never taken from a map by known_values() and never reported by leftovers().
# Case does not matter. The set belongs to the process: workers that privacy_check starts on Windows import this module afresh
# and do not see what a caller added, so a caller with a pool extends it in every worker.
ALLOW = UpperSet({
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
})

HEX = r"[0-9A-Fa-f]"
OCTET = r"(?:25[0-5]|2[0-4]\d|1?\d?\d)"
# Apple silicon's provisioning UDID: eight digits of the chip, then its 16-digit ECID
UDID_RE = re.compile(rf"(?<![\w-]){HEX}{{8}}-{HEX}{{16}}(?![\w-])")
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
IPV6_RE = re.compile(rf"(?<![\w:])((?:{HEX}{{0,4}}:){{2,7}}(?:(?:{OCTET}\.){{3}}{OCTET}|{HEX}{{0,4}})(?:%\w+)?)(?![\w:.])")
# not an image scale suffix of a file name (a 2x icon) and not the user name of a git remote
EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])(?!git@|noreply@)[A-Za-z0-9._%+-]{1,64}@(?!\d+x\.)(?!users\.noreply\.github\.com)[A-Za-z0-9.-]+\."
                      r"(?!(?:png|jpe?g|gif|icns|svg|tiff?|pdf|plist|kext|dylib|swift|cpp|h|c|m)\b)[A-Za-z]{2,}\b")
# a home folder; with a space in its name only when the path goes on behind it. A comma, a semicolon and a backtick end the name
HOME_RE = re.compile(r"(/Users/|/home/|[A-Za-z]:\\{1,2}Users\\{1,2})(?!(?:Shared|USER|Public|Default|runner|vagrant|jenkins)\b)"
                     r"(\w[^/\\\s\"'<>:|#$%`,;]*(?: [^/\\\s\"'<>:|#$%`,;]+){1,2}(?=[/\\])|\w[^/\\\s\"'<>:|#$%`,;]*)")
# a folder name made from a path with its slashes written as dashes (Claude Code's project folders)
DASH_HOME_RE = re.compile(r"(?<![\w-])(-(?:Users|home)-)(?!(?:USER|Shared|Public|Default|runner)\b)([A-Za-z0-9_.]+)")
NAME = r"[A-Za-z][\w.-]*"
SENTENCE = ("(?i:a|again|all|also|and|are|as|back|be|build|builds|built|copied|copies|copy|directly|down|everything|file|files|folder|found|go|goes|here|"
            "installed|is|it|its|kept|lies|live|lives|located|log|logs|look|looks|not|now|nothing|one|only|or|out|placed|put|run|runs|saved|see|sits|"
            "something|still|stored|that|them|there|they|this|up|used|was|were|work|works|writes|written)")
HOSTNAME = r"[A-Za-z0-9][\w.-]*"
# (pattern, kinds of its groups)
NAMES = [
    # shell prompts of a pasted line: user, at sign, host, then a folder and a prompt sign; the same in square brackets; or host:folder user$
    (re.compile(rf"(?m)^(?:\([\w.-]+\) )?({HOSTNAME})@({HOSTNAME})(?=(?: \S+ |:\S* ?)[%$#](?: |$))"), ("USER", "HOST")),
    (re.compile(rf"(?m)^\[({HOSTNAME})@({HOSTNAME}) [^\]\n]*\][%$#]"), ("USER", "HOST")),
    (re.compile(rf"(?m)^({HOSTNAME}):[~/\w][^\s:]* ({NAME})[$#] "), ("HOST", "USER")),
    # fish, zsh themes and powerline put user and host before a folder, sometimes after a box-drawing character, or write "name in folder"
    (re.compile(rf"(?m)^[^\w\n]{{0,6}}({HOSTNAME})@({HOSTNAME}) (?=[~/])"), ("USER", "HOST")),
    # (not a wrapped sentence: "up in /Library", "stored in ~/x")
    (re.compile(rf"(?m)^(?!(?:{SENTENCE}) )({NAME}) in (?=[~/])"), ("USER",)),
    # the machine of a UNC path
    (re.compile(r"(?<![\w\\])\\\\(?!(?i:efi)\\)([A-Za-z0-9][\w.-]*)(?=\\(?!\\))"), ("HOST",)),
    # the service instance of an mDNS name (a name, then a service type and tcp or udp, then local)
    # a device's name in front of a service (<name>._airplay._tcp.local), with spaces (back to the first word with a capital, a digit or
    # a possessive) or with the escapes of dns-sd (\032 is a space); and the last column of dns-sd -B
    (re.compile(r"(?<![\w.\\'\u2019()+&-])((?:(?:[a-z]?[A-Z0-9][\w'\u2019()+&-]*|\w+['\u2019]s) ){0,5}" + rf"(?!(?:{KINDS})-\d+\._)"
                r"(?:\\.|[\w'\u2019()+&-]){1,80})(?=\._(?!dns-sd\b)[a-z0-9-]+\._(?:tcp|udp)\.local\b)"), ("HOST",)),
    (re.compile(r"(?m)\blocal\.[ \t]+_[a-z0-9-]+\._(?:tcp|udp)\.[ \t]+(\S[^\n]{0,80}?)[ \t]*$"), ("HOST",)),
    # windows: whoami prints host\user, Get-ComputerInfo prints CsUserName like that
    (re.compile(r"(?m)^(?:[$>#] ?|PS [^>\n]*> ?)?whoami\b[^\n]*\n[ \t]*([\w.-]+)\\([\w.-]+)[ \t]*$"), ("HOST", "USER")),
    (re.compile(r"(?mi)^[ \t]*(?:CsUserName|UserName|Logon ?Name)[ \t.]*:[ \t]*([\w.-]+)\\([\w.-]+)[ \t]*$"), ("HOST", "USER")),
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
    (re.compile(r"\bSSID\s+(?:\\\"([^\"\\\n]+)\\\"|\"([^\"\n]+)\")"), ("SSID", "SSID")),
    # the keychain's name for a wi-fi password is the network, and the preferences name their keys after it
    (re.compile(r"(?m)\"acct\"<blob>=\"([^\"\n]+)\"(?=(?:\n[^\n]*){0,12}?\n[^\n]*\"svce\"<blob>=\"AirPort)"), ("SSID",)),
    (re.compile(r"(?m)wifi\.network\.ssid\.([^<\n\"]+?)(?=</key>|[ \t]*$)"), ("SSID",)),
    # a BSSID whose "=" an old run turned into a token (a name in lower case, a number, then the address in angle brackets)
    (re.compile(r"(?i)\"(?:IO80211)?BSSID\"[ \t]*(?:=|(?:ssid|mac|host)-\d+)?[ \t]*<([0-9a-f]{12})>"), ("MAC",)),
    # lsusb, wmic and Get-CimInstance: the serial is behind a word of its own, or on the line below the title
    (re.compile(r"(?m)^[ \t]*iSerial[ \t]+\d+[ \t]+(\S+)"), ("SERIAL",)),
    (re.compile(r"(?m)^[ \t]*(?:SerialNumber|IdentifyingNumber)[ \t]*\n(?:[ \t]*-+[ \t]*\n)?[ \t]*(\S+)[ \t]*$"), ("SERIAL",)),
    # a person's device and volume names: a possessive as a heading line, or as a folder under /Volumes
    (re.compile(r"(?m)^[ \t]+(?!(?i:apple|intel|nvidia|microsoft|lenovo|google|samsung|realtek|qualcomm|amd|broadcom|mediatek|dell|hp|asus|acer|logitech|razer)['\u2019]s )([A-Z][\w-]*['\u2019]s [^:\n]{1,40}):[ \t]*$"), ("HOST",)),
    (re.compile(r"/Volumes/([^/\n\"<>:]{0,30}?\w['\u2019]s(?: [^/\s\"<>:]+){0,3})"), ("HOST",)),
    (re.compile(r"(?:(?<=\")|(?<=; ))([^;\"\n]{1,64}?)(?=/\d{1,3}/-\d{1,3}/(?:open|wpa|wep|sae|owe|rsn))"), ("SSID",)),
    (re.compile(r"(?m)^[> ][* ] (\S.*?)(?= +\d{1,3} +-\d{1,3}  \S)"), ("SSID",)),
    (re.compile(r"\b(?:joining|associated to) (.{1,32}?)(?= \(ch \d)"), ("SSID",)),
    # a MAC address that ioreg prints as raw bytes, and the user name airportd logs when it joins a network
    (re.compile(r"(?i)(?<![A-Za-z])mac_?addr[^\n]{0,40}?bytes = 0x([0-9a-f]{12})\b"), ("MAC",)),
    # a MAC or a network name as raw bytes, under any key ("IOMACAddress", "bssid", "SSID"), and a name in hex in a roaming line
    (re.compile(r"(?i)\{length = 6, bytes = 0x([0-9a-f]{12})\}"), ("MAC",)),
    (re.compile(r"(?i)ssid[^\n]{0,20}?\{length = \d+, bytes = 0x((?:[0-9a-f]{2}){1,32})\}"), ("SSIDHEX",)),
    (re.compile(r"(?i)wifi\.ssid\.((?:[0-9a-f]{2}){1,32})(?![0-9a-f])"), ("SSIDHEX",)),
    # lines a command prints without a key: the output of whoami, a dhcp client's host name, the comment of an ssh public key
    (re.compile(rf"(?m)^(?:[^\n]*[$%#>] ?)?whoami[ \t]*\n[ \t]*({NAME})[ \t]*$"), ("USER",)),
    (re.compile(r"\boption host-name \"([^\"\n]+)\""), ("HOST",)),
    (re.compile(rf"\b(?:ssh-(?:rsa|ed25519|dss)|ecdsa-sha2-\S+|sk-\S+) [A-Za-z0-9+/=]{{20,}} ({NAME})@({HOSTNAME})"), ("USER", "HOST")),
    (re.compile(rf"(?m)\bAutoJoin: <airport\[\d+\]> user: ({NAME})\b"), ("USER",)),
]

# key names per kind. Values are taken from ioreg ("Key" = "value" / <hex>), JSON, system_profiler ("Key: value"),
# nvram -p (Key<tab>value), property lists (<key>Key</key><string>value</string>) and OpenCore ("OC: Setting SSN value")
# (kind, key names, what must follow the separator, a value may hold brackets)
POSSESSIVE = r"(?=[\"<]?[^\n\"<>]{1,40}?\w['\u2019]s\b)"       # a person's device: a name, 's, then the model
MIXED = r"(?=[\"<]?[\w-]*\d)(?=[\"<]?[\w-]*[A-Za-z])"           # letters and digits: a serial, not "Serial: 115200"
VOLUME_ID = rf"(?=[\"<]?(?:{HEX}{{4}}-{HEX}{{4}}|{HEX}{{16}})(?![\w-]))"       # FAT and NTFS volume ids
KEYS = [
    ("SERIAL", r"(?i:serial[ _-]?(?:number|num|no)(?:string)?(?: \(system\))?|IdentifyingNumber)|\b(?:HW_)?SSN", "", False),
    ("SERIAL", r"(?i:(?<![A-Za-z])(?:[a-z]+[ _-])?serial(?:[ _-]short)?)", MIXED, False),
    ("MLB", r"\b(?:HW_)?MLB|(?i:board[ _-]serial)", "", False),
    ("ROM", r"\b(?:HW_)?ROM", "", False),
    ("UUID", r"(?i:IOPlatformUUID|(?:hardware|platform)[ _-]?uuid|SystemUUID|provisioning[ _]?udid|system-id|crash[ _-]?reporter[ _-]?key|"
             r"DHCPv6[ \w]*DUID|(?<![A-Za-z])DUID)", "", False),
    ("UUID", r"(?<![A-Za-z])(?:PART|Volume |Disk / Partition )?UUID(?:_SUB)?", VOLUME_ID, False),
    ("SSID", r"(?<![Bb])(?:SSID|Ssid|\bssid)(?:_STR|String|Name)?|Network Name|Current Network", "", True),
    ("MAC", r"(?i:bssid|mac[ _-]?addr(?:ess)?|IOEthernetAddress|permanent[ _-]address|bd_addr|hwaddr|fallbackMAC|"
            r"(?:bluetooth|controller|device)[ _-]?address)", "", False),
    ("HOST", r"(?i:(?<![A-Za-z])(?:computer|local[ _-]?host|host|node)[ _-]?name|CsName|CsDNSHostName)", "", False),
    ("HOST", r"(?i:(?<![A-Za-z])(?:[a-z]+ ){0,3}(?:name|product)|device_?name|kUSBProductString)", POSSESSIVE, True),
    ("USER", r"(?i:(?<![A-Za-z])(?:user|login|real|full|account)[ _-]?name)", "", True),
    ("EMAIL", r"(?i:apple[ _]?id)", "", False),
]
# a dotted line of ipconfig ("Host Name . . . . : x") separates like a colon
SEP = r"(?P<k>\")?(?:[ \t]*(?:\.[ \t]*)*[=:][ \t]*|\t)"
# a value without quotes ends at the line's end, before the next field, or (except in network names) at a bracket or comma
NEXT = r"\s*$|\s{2,}|\s+[\w.-]{1,24}=|[,;]\s*\"?[\w .-]{1,24}\"?\s*[=:]"
VALUE = r"(?:\"(?P<q>(?:[^\"\\\n]|\\.)*)\"|<(?P<a>[^>\n]{0,300})>|(?P<b>[^\s\"<>(\[{][^\n]{0,300}?)(?=" + NEXT
# an SSID behind a quoted key is quoted too: "SSID": 12 is a count
# a quoted SSID key needs a quoted or bracketed value ("SSID": 12 is a count): said before the value, so that the lazy value is not
# scanned to the end of the line for every key of a long line
FIELDS = [(kind, re.compile("(?m)(?:" + key + ")" + SEP + extra + (r"(?(k)(?=[\"<]))" if kind == "SSID" else "") + VALUE + (r")(?(k)(?!)))" if kind == "SSID" else r"|[,;)}\]]| [(]))" if not brackets else r"))")))
          for kind, key, extra, brackets in KEYS]
PLISTS = [(kind, re.compile(rf"<key>[^<\n]*(?:{key})</key>\s*<(?:string|data)>\s*(?P<q>[^<]*?)\s*</")) for kind, key, extra, _ in KEYS if not extra]
# the lower-case words of which at least one is in the text when the key can match (the text is lower-cased once per run)
HINTS = [("serial", "identifyingnumber", "ssn"), ("serial",), ("mlb", "board"), ("rom",),
         ("uuid", "udid", "system-id", "crash", "duid"), ("uuid",), ("ssid", "network name", "current network"),
         ("bssid", "mac", "ethernetaddress", "permanent", "bd_addr", "hwaddr", "address"),
         ("name",), ("name", "product", "kusbproductstring"), ("name",), ("apple",)]
assert len(HINTS) == len(KEYS)
FIELD_HINTS = HINTS
PLIST_HINTS = [h for h, (_, _, extra, _) in zip(HINTS, KEYS) if not extra]
# for NAMES: (the words of which one is in every match, lines to look at after a hit); None: look at everything
NAME_HINTS = [(("@",), 2), (("@",), 2), (("$ ", "# "), 2), (("@",), 2), ((" in ~", " in /"), 2), (("\\\\",), 2), (("._tcp.local", "._udp.local"), 2), (("._tcp.", "._udp."), 2), (("whoami",), 3),
              (("username", "logon"), 2), (("darwin kernel version",), 2), (None, 2), (("id=",), 2), (("sudo",), 2),
              (("user", "logname", "login"), 2), (("user name", "username", "account name", "full name", "real name", "realname", "login name"), 2),
              (None, 2), (None, 2), (("current wi-fi network:",), 2), (None, 2), (("ssid",), 2), (("acct",), 14),
              (("wifi.network.ssid.",), 2), (("bssid",), 2), (("iserial",), 2), (("serialnumber", "identifyingnumber"), 4),
              (("'s ", "\u2019s "), 2), (("/volumes/",), 2), (("/open", "/wpa", "/wep", "/sae", "/owe", "/rsn"), 2), (None, 2),
              (("joining ", "associated to "), 2), (("bytes = 0x",), 2), (("length = 6",), 2), (("bytes = 0x",), 2), (("wifi.ssid.",), 2), (("whoami",), 2), (("option host-name",), 2), (("ssh-", "ecdsa-"), 2), (("autojoin:",), 2)]
assert len(NAME_HINTS) == len(NAMES)
# "OC: Setting SSN x MLB y SmUUID z ROM w": one line holds all of them
OPENCORE = re.compile(r"(?m)OC: Setting .*$")
OPENCORE_PAIR = re.compile(r"\b(?:HW_)?(SSN|MLB|ROM|SmUUID)\s+(\S+)")
OPENCORE_KIND = {"SSN": "SERIAL", "MLB": "MLB", "ROM": "ROM", "SmUUID": "UUID"}
SSID_LIST = re.compile(r"(?<=Ssids)\"?\s*=\s*\((?:\"[^\"\n]*\"|[^)\"\n])*\)")


def _disk_id(v: str):
    """An EUI-64, NGUID or WWN (16 or 32 hex digits, however they are grouped) the way Windows prints it as the serial number of
    an NVMe disk, 001B_448B_12A9_773C.: one stored form, so one disk has one token in every spelling. None when it has hardly
    any digits: a disk without an id has zeros there, and cheap parts share one like 01-00-00-00-68-4c-e0-00."""
    h = re.sub(r"[ _.:-]", "", v).upper()
    if len(h) not in (16, 32) or sum(b != "00" for b in re.findall("..", h)) < 5:
        return None
    return "_".join(re.findall("....", h)) + "."


def _guid(v: str):
    """a GUID from its 16 bytes as they lie in memory"""
    b = bytes.fromhex(v)
    h = (b[3::-1] + b[5:3:-1] + b[7:5:-1] + b[8:]).hex().upper()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


# Hardware that a text names without a key in front: the UEFI device paths in OpenCore's log, /dev/disk/by-id, smartctl, nvme-cli,
# lspci, and the instance ids of Windows. (pattern, kind of its group, what turns the group into the stored form, words to look for)
DISK = rf"{HEX}(?:[ _-]?{HEX}){{15}}(?:(?:[ _-]?{HEX}){{16}})?"
DEVICES = [
    # the firmware prints the bytes of an EUI-64 last one first
    (re.compile(rf"\bNVMe\(0x{HEX}{{1,8}},((?:{HEX}{{2}}-){{7}}{HEX}{{2}})(?=\))"), "SERIAL", lambda v: _disk_id("".join(reversed(v.split("-")))), ("nvme(",)),
    # Apple's boot.efi wants an NVMe disk as an SAS node: 4 bytes of namespace, 8 of EUI-64, 4 that mean nothing
    (re.compile(rf"\bSasEx\((0x{HEX}{{2}}000000{HEX}{{8}},0x{HEX}{{16}})(?=,)"), "SERIAL", lambda v: _disk_id(v[10:18] + v[21:29]), ("sasex(",)),
    (re.compile(rf"\b(?:SAS|SasEx|Fibre|FibreEx)\((0x{HEX}{{16}})(?=,)"), "SERIAL", lambda v: _disk_id(v[2:]), ("sas(", "sasex(", "fibre")),
    (re.compile(r"\b(?i:UsbWwid)\((?:0x[0-9A-Fa-f]+,){3}\"([^\"\n]{4,64})(?=\")"), "SERIAL", str, ("usbwwid(",)),
    # an APFS volume: the type of the node, then the volume's UUID as raw bytes
    (re.compile(rf"\bVenMedia\([\w-]{{6,40}},({HEX}{{32}})(?=\))"), "UUID", _guid, ("venmedia(",)),
    (re.compile(rf"\bHD\(\d+,MBR,(0x{HEX}{{8}})(?=,)"), "UUID", lambda v: f"{v[2:6]}-{v[6:]}" if v[2:].strip("0") else None, (",mbr,",)),
    (re.compile(rf"\b(?:MAC|Bluetooth|BluetoothLE)\(({HEX}{{12}})(?=[,)])"), "MAC", str, ("mac(", "bluetooth(", "bluetoothle(")),
    (re.compile(rf"(?i)\b(?:DEV|BLUETOOTHDEVICE)_({HEX}{{12}})(?!\w)"), "MAC", str, ("dev_", "bluetoothdevice_")),
    (re.compile(rf"(?i)\b(?:eui|naa|nguid)\.({HEX}{{16}}(?:{HEX}{{16}})?)(?!\w)"), "SERIAL", _disk_id, ("eui.", "naa.", "nguid.")),
    (re.compile(rf"\bwwn-(0x{HEX}{{16}}(?:{HEX}{{16}})?)(?!\w)"), "SERIAL", lambda v: _disk_id(v[2:]), ("wwn-0x",)),
    (re.compile(rf"(?i)(?<![A-Za-z])(?:EUI-?64|NGUID|WWN Device Id|WWN|WWID|UniqueId)\b[\"']?[ \t]*[:=][ \t]*[\"']?(?:0x)?({DISK})(?!\w)"), "SERIAL", _disk_id,
     ("eui", "nguid", "wwn", "wwid", "uniqueid")),
    (re.compile(rf"(?i)\bDevice Serial Number[ \t]+((?:{HEX}{{2}}-){{7}}{HEX}{{2}})(?![\w-])"), "SERIAL", _disk_id, ("device serial number",)),
    # the serial is the last part of the name, before the namespace, the unit and the partition
    (re.compile(r"\bby-id/(?:ata|nvme|usb|scsi|mmc|virtio)-[\w.:+-]*_(?:0x)?([0-9A-Za-z]{6,40})(?=(?:_\d{1,2})?(?:-\d+:\d+)?(?:-part\d+)?(?![\w.:-]))"), "SERIAL", str, ("by-id/",)),
    (re.compile(r"(?m)^/dev/nvme\d+n\d+[ \t]+(?:/dev/ng\d+n\d+[ \t]+)?([0-9A-Z]{8,20})(?=[ \t]+\S)"), "SERIAL", str, ("/dev/nvme",)),
    (re.compile(r"(?m)^[ \t]*sn[ \t]+:[ \t]+([\w-]{6,40})(?=[ \t]*$)"), "SERIAL", str, ("sn ", "sn\t")),
    # Windows makes ids with an ampersand in them up; one without is the serial number that the device reports
    (re.compile(r"(?i)\bUSB(?:STOR)?[\\#]{1,2}[^\s\\#\"&]+&[^\s\\#\"]+[\\#]{1,2}([0-9A-Z]{8,64})(?=(?:&\d+)?(?![\w&]))"), "SERIAL", str, ("usb\\", "usb#", "usbstor")),
]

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
    (re.compile(r"(?i)\b(?:curl|wget|http)\b(?:\\\n|[^\n]){0,300}?[ \t](?:-u|--user|--proxy-user)[ =]+[\"']?[^\s:\"']+:[^\s\"']{3,}"), "credential"),
    (re.compile(r"(?i)\blogin[ \t]+\S+\s+password[ \t]+(?!<?redacted)\S{4,}|\bmachine[ \t]+\S+\s+password[ \t]+\S{4,}"), "credential"),
    (re.compile(rf"(?i)<key>[^<\n]*(?:{WORDS})</key>\s*<string>[^<]{{4,}}</"), "credential"),
]


def add_public_users(logs: Path):
    """everybody with a folder under logs/ is known by a GitHub name: never replaced"""
    if logs.is_dir():
        PUBLIC_USERS.update(p.name.lower() for p in logs.iterdir() if p.is_dir())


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


# colours, cursor moves and window titles of a terminal ("\x1b[32m", "\x1b]0;user@host: ~\x07"): not part of the text
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b\n]*(?:\x07|\x1b\\)|\x1b[()][A-Za-z0-9]|\x1b[=>78]")


def clean(text: str) -> str:
    """what a text is stored as: LF line ends (a lone CR ends a line too), no NUL, no byte order mark, no lone surrogate,
    no terminal control codes"""
    text = ANSI.sub("", text) if "\x1b" in text else text
    text = re.sub(r"\r+\n|\r", "\n", text.replace("\0", "").replace("\ufeff", ""))
    return re.sub("[\ud800-\udfff]", "\ufffd", text) if re.search("[\ud800-\udfff]", text) else text


def _is_ipv6(s: str) -> bool:
    core = s.split("%")[0]
    if core.lower() in ("::", "::1", "fe80::1", "fe80::") or re.match(r"(?i)ff[0-9a-f]{2}:", core):     # loopback, multicast: no one's
        return False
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


def is_allowed(value: str) -> bool:
    """value is in ALLOW, in any case"""
    return bool(value) and value in ALLOW


def _normal(kind: str, v: str):
    """the form a value is stored under, or None when it is not a value of this kind"""
    if not v or PLACEHOLDER.match(v) or "redacted" in v.lower():
        return None
    if kind == "MAC":
        b = _bytes(v, 6)
        mac = b.hex(":").upper() if b else None
        return None if is_allowed(mac) else mac
    if kind == "ROM":
        b = _bytes(v, 6)
        return b.hex().upper() if b and any(b) else None
    if kind == "UUID":
        h = re.sub(r"[-: ]", "", v).upper()
        if len(h) == 32 and re.fullmatch(HEX + "+", h):
            h = f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"
            return None if is_allowed(h) else h
        if re.fullmatch(HEX + "{8}-" + HEX + "{16}", v):       # Apple silicon's provisioning UDID: chip, then ECID
            return v.upper()
        if re.fullmatch(HEX + "{8}", h) and re.fullmatch(rf"{HEX}{{4}}-{HEX}{{4}}", v):        # FAT volume id
            return v.upper()
        return h if re.fullmatch(HEX + "{16}|" + HEX + "{40}|" + HEX + "{28,64}", h) else None    # NTFS id, CrashReporter Key, DUID
    if kind in ("SERIAL", "MLB"):
        if re.fullmatch(r"(?:[0-9a-fA-F]{2,}\s)+[0-9a-fA-F]{2,}", v):       # ioreg's <433032 5a4b31 ...>
            v = v.replace(" ", "")
        return v.upper() if re.fullmatch(r"[\w/+.=-]{6,}", v) and (re.search(r"\d", v) or v.endswith("=")) and not re.fullmatch(r"0x\w+|0+", v) else None
    if kind == "SSID" and v.lower() in ("yes", "no", "on", "off", "true", "false"):
        return None
    if kind == "HOST" and re.search(r"\\(?:\d{3}|\.)", v):
        v = _dns_name(v)
    if kind in ("HOST", "USER") and re.search(r"[\"\[\]{}|\\<>=]", v):      # code, not a name
        return None
    if kind == "HOST" and (v.lower() in ("localhost", "localhost.local", "broadcasthost") or v.isdigit()):
        return None
    if kind == "USER" and (v.lower() in ("root", "nobody", "daemon", "user", "users") or v.startswith("_")):
        return None
    return v


def _dns_name(v: str) -> str:
    """the plain name behind the escapes of dns-sd: \\032 is the byte 32, \\. a dot"""
    raw = re.sub(rb"\\(\d{3}|\.)", lambda m: b"." if m[1] == b"." else bytes([int(m[1]) & 255]), v.encode("utf-8", "replace"))
    return raw.decode("utf-8", "replace")


def _hex_name(h: str) -> str:
    """the text that hex digits spell, or the digits when they are not text"""
    try:
        text = bytes.fromhex(h).decode("utf-8")
    except ValueError:
        return h
    return text if text.isprintable() else h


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
        if kind == "SSIDHEX":      # a network name written as hex digits: the token of the plain name
            kind, key = "SSID", _hex_name(key)
        if is_allowed(key):
            return None
        if TOKEN_SHAPE.match(key):     # already one of ours (HOST-1.local): a rescrub must not renumber it
            return None
        if kind == "HOST" and re.search(LOCAL + "$", key):      # one machine, one token: with and without .local
            key, tail = re.fullmatch(rf"(.*?)({LOCAL})", key).groups()
        if kind in ("SERIAL", "MLB", "ROM", "UUID", "MAC", "SSID", "HOST", "USER"):
            key = _normal(kind, key)
            if key is None or is_allowed(key) or (kind == "USER" and key.lower() in (self.owner, *PUBLIC_USERS)):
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


def _device(tok: Tokens, m, kind: str, stored):
    """a match of DEVICES with its group replaced by the token of the stored form; as it was when there is no id in it"""
    value = stored(m.group(1))
    token = tok.get(kind, value) if value else None
    return m.group(0)[:m.start(1) - m.start()] + token + m.group(0)[m.end(1) - m.start():] if token else m.group(0)


# a link on github.com or on a host of githubusercontent.com; the host is part of it, so another site's path that names them is no link
PUBLIC_LINK = re.compile(r"(?i)https?://(?:[\w-]+\.)*(?:github\.com/user-attachments/(?:assets/|files/\d+/)|githubusercontent\.com/[^\s\"'<>()]{0,200}?)$")


def _public_link(text: str, start: int) -> bool:
    """the UUID that starts at start is the name of a file on github.com (an attachment link): public, anybody can open it"""
    return bool(PUBLIC_LINK.search(text[max(0, start - 260):start]))


# Where a UUID is public: (what stands in front of it, what follows, only one that a linker made: version 3).
# A build has its own (kernel, kext, library, boot.efi). It is needed to find the symbols for a crash, and every machine that runs the
# build shows the same one. A type is defined by a specification or a program, and is the same everywhere too.
PUBLIC_UUID = [(re.compile(f"(?:{front})$"), re.compile(behind), linker) for front, behind, linker in (
    (r"(?i:kernel ?(?:cache|collection)? uuid): *", "", False),
    (r"\)\[", r"\]", False),                                        # name(1.0)[uuid]: the backtrace of a panic
    (r"\([\w.]+\) ", " <", False),                                  # kextstat
    (r"<", r">\s*(?:__TEXT_EXEC\s+)?/", False),                     # the images of a crash report, a spindump, an error of dyld
    (r"\nUUID: +", r"\r?\nPath:", True),                             # the process that a spindump is about
    (r"\bShared Cache: +", " slid base", False),
    (r"", r" \((?:x86_64|arm64)", False),                           # dwarfdump --uuid
    (r"\bv[\w.]+ \(", r"\) in ", False),                            # kmutil, about a kext that it loads
    (r"\b(?:opened|image) ", " /", True),                           # a driver's own line about a file that it loaded
    (r"\"slice_uuid\"\s*:\s*\"", "", False),
    (r"\[\"", r"\",\s*\d+,\s*\"[A-Z]\"\]", False),                  # the images of a crash report in JSON, short form
    (r"\"size\"\s*:\s*\d+,\s*\"uuid\"\s*:\s*\"", "", True),         # and long form (lsblk -b --json writes the UUID of a disk like this)
    (r"\"RecordUuid\"\s*:\s*\"", "", False),                        # the build record that boot.efi prints of itself
    (r"<- BS\.\w+ ", "", False),                                    # a protocol that boot.efi asks the firmware for
    (r"\bVen(?:Hw|Msg|Media)\(", "", False),                        # the type of a vendor's node in a device path
)]


def _in_plugin_types(text: str, start: int) -> bool:
    """start is inside the braces of ioreg's "IOCFPlugInTypes" = {"type of a plug-in"="path of its bundle",...}"""
    key = text.rfind("\"IOCFPlugInTypes\"", max(0, start - 600), start)
    return key >= 0 and not re.search(r"[}\n]", text[key:start])


def _public_uuid(m) -> bool:
    """a UUID that says nothing about a machine (PUBLIC_UUID), or the name of a file in a github.com attachment link"""
    text, start = m.string, m.start()
    before, after, linker = text[max(0, start - 80):start], text[m.end():m.end() + 40], text[start + 14:start + 15] == "3"
    return (_public_link(text, start)
            or any(front.search(before) and behind.match(after) and (linker or not only) for front, behind, only in PUBLIC_UUID)
            or (after.startswith("\"=\"") and _in_plugin_types(text, start)))


ROLES = set("support info security sales contact help press abuse postmaster webmaster noreply no-reply donotreply feedback privacy "
            "legal license licensing developer developers bugs bugreport bug-report".split())


def _public_email(m) -> bool:
    """a mailbox of a role (support, noreply, security), or a message id in the address of a mailing list archive
    (a lore.kernel.org link)"""
    if m.group(0).split("@")[0].lower() in ROLES:
        return True
    return m.string[max(0, m.start() - 200):m.start()].split(" ")[-1].count("://") > 0


# what stands in front of a version number: "version 1.0.8.2", "FW 1.2.3.4", "driver=1.2.3.4", "libFoo.1.2.3.4.dylib",
# "<key>CFBundleShortVersionString</key><string>1.0.0.2</string>", "com.apple.driver.AppleHDA (1.2.3.4)"
VERSIONISH = re.compile(r"(?i)(?:(?<!\w)\w*version\w*|\bver|\bv|\bfw|firmware|driver|rev(?:ision)?|release|build|matching|macos|kext|bios|bootloader)"
                        r"[\s\"':=<(]*$|(?<!\w)\w*version\w*</key>\s*<string>$|(?<![\w.-])[a-z]+(?:\.[\w-]+)+ ?\($|[A-Za-z]\.$")
# an address with a port ("192.0.2.1.68") is tcpdump's or netstat's: the line says so
NETLINE = re.compile(r"(?i)\b(?:tcp\d?|udp\d?|IP6?|ESTABLISHED|LISTEN|SYN_SENT|SYN_RCVD|TIME_WAIT|CLOSE_WAIT|FIN_WAIT_?\d)\b|>")


def _not_net_port(m) -> bool:
    line = m.string[m.string.rfind("\n", 0, m.start()) + 1:(m.string.find("\n", m.end()) + 1 or len(m.string) + 1) - 1]
    return _public_ip(m) or not NETLINE.search(line)


def _public_ip(m) -> bool:
    first = int(m.group(1).split(".")[0])
    if first in (0, 127, 255) or 224 <= first <= 239 or m.group(1).startswith(DOC_IP):     # any, loopback, netmask, multicast
        return True
    before = m.string[max(0, m.start() - 60):m.start()]
    # "version 1.0.8.2", "CFBundleVersion" = "1.0.0.1", com.apple.driver.AppleHDA (1.2.3.4): versions, not addresses
    return bool(VERSIONISH.search(before))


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


# system_profiler -json names the networks of a Wi-Fi card "_name" inside these keys
AIRPORT_KEY = re.compile(r"\"spairport_(?:current_network_information|airport_other_local_wireless_networks|airport_known_networks|"
                         r"preferred_networks)\"\s*:\s*")
JSON_TOKEN = re.compile(r"\"(?:[^\"\\]|\\.)*\"|[\[\]{}]")
JSON_NAME = re.compile(r"(\"_name\"\s*:\s*\")((?:[^\"\\]|\\.)*)(\")")


def _airport_json(text: str, tok: Tokens) -> str:
    out, pos = [], 0
    for key in AIRPORT_KEY.finditer(text):
        if key.start() < pos:
            continue
        depth, end = 0, key.end()
        for t in JSON_TOKEN.finditer(text, key.end()):
            if t.group(0) in "[{":
                depth += 1
            elif t.group(0) in "]}":
                depth -= 1
            end = t.end()
            if depth <= 0:
                break
        out.append(text[pos:key.end()])
        out.append(JSON_NAME.sub(lambda n: n.group(1) + (tok.get("SSID", n.group(2).replace('\\"', '"')) or n.group(2)) + n.group(3),
                                 text[key.end():end]))
        pos = end
    return "".join(out) + text[pos:] if out else text


DNS_SUFFIX = re.compile(r"(?i)DNS Suffix")


def _dns_suffixes(text: str, tok: Tokens) -> str:
    """ipconfig: "DNS Suffix Search List. . . : fritz.box" with the next suffixes on lines below, indented"""
    if not DNS_SUFFIX.search(text):
        return text
    out, more = [], False
    for line in text.split("\n"):
        m = re.match(r"(?i)^(\s*(?:[\w -]*)DNS Suffix[^:\n]*:\s*)([\w.-]+)\s*$", line)
        if m or (more and re.match(r"^\s{12,}[\w-]+(?:\.[\w-]+)*\s*$", line)):
            head, value = (m.group(1), m.group(2)) if m else (line[:len(line) - len(line.lstrip())], line.strip())
            line = head + (tok.get("HOST", value) or value)
            more = True
        else:
            more = False
        out.append(line)
    return "\n".join(out)


LABEL_RE = re.compile(r"\bLABEL=(?:\"([^\"\n]*)\"|([^\s\"]+))")
COMMON_LABELS = re.compile(r"(?i)(?:EFI|ESP|Macintosh|Windows|Recovery|Preboot|macOS|Install|OpenCore|Boot|System|Basic|Microsoft|Linux|Untitled|No ?Name|Apple|Data|OS)\b")


def _label(m, tok: Tokens) -> str:
    """a volume label with a space or a possessive in it (a first name and a word, or a name with 's) is a person's; "EFI" is nobody's"""
    value = m.group(1) if m.group(1) is not None else m.group(2)
    plain = value.replace("\\040", " ")
    if COMMON_LABELS.match(plain) or not re.search(r" |['\u2019]s\b", plain):
        return m.group(0)
    token = tok.get("HOST", plain)
    return m.group(0).replace(value, token) if token else m.group(0)


DISK_ID = re.compile(r"[0-9a-f]{4}(?:_[0-9a-f]{4}){3}(?:(?:_[0-9a-f]{4}){4})?\.")      # what _disk_id makes, in lower case


def _spellings(kind: str, value: str):
    """how a known value can be written, lower case"""
    v = value.lower()
    if kind == "MAC":
        return [v, v.replace(":", "-"), v.replace(":", " "), v.replace(":", "")]
    if kind == "UUID":
        return [v, v.replace("-", "")]
    if kind == "SSID":
        return [v, v.encode().hex()]
    if kind == "SERIAL" and DISK_ID.fullmatch(v):
        b = re.findall("..", re.sub(r"[_.]", "", v))
        return [v, v[:-1], "".join(b), "-".join(b), "-".join(reversed(b)), ":".join(b)]
    return [v]


def known_values(table: dict, text: str):
    """(pattern, {spelling: token}) for the values of one machine that occur in a text; (None, {}) if there are none.
    The plain search comes first: a pattern of every value a machine ever had takes minutes on a large log."""
    low, found = text.lower(), {}
    for kind, values in table.items():
        for value, token in values.items():
            here = [s for s in _spellings(kind, value) if s in low]      # nearly always none: the rules below cost more than the search
            if not here or is_allowed(value) or PLACEHOLDER.match(value) or TOKEN_SHAPE.match(value) or value.lower() in PUBLIC_VALUES \
                    or (kind == "IP" and value.startswith(DOC_IP)) or not searchable(kind, value):
                continue
            edge = HEX if kind == "MAC" else "[A-Za-z0-9]" if kind in ("USER", "HOST", "SSID") else None
            for s in here:
                found.setdefault(s, (token, rf"(?<!{edge}){re.escape(s)}(?!{edge})" if edge else re.escape(s)))
    if not found:
        return None, {}
    order = sorted(found, key=len, reverse=True)
    return re.compile("|".join(found[s][1] for s in order), re.I), {s: found[s][0] for s in order}


def replace_known(text: str, table: dict) -> str:
    """every known value, but not inside a token that stands there already ("ssid" in "SSID-1")"""
    regex, tokens = known_values(table, text)
    if not regex:
        return text
    spans = [m.span() for m in TOKEN.finditer(text)]
    starts = [a for a, _ in spans]

    def sub(m):
        if UUID_RE.fullmatch(m.group(0)) and _public_uuid(m):
            return m.group(0)
        i = bisect.bisect_right(starts, m.start()) - 1
        inside = (i >= 0 and m.start() < spans[i][1]) or (i + 1 < len(spans) and spans[i + 1][0] < m.end())
        return m.group(0) if inside else tokens.get(m.group(0).lower(), m.group(0))
    return regex.sub(sub, text)


TOKEN_HINTS = tuple(k + "-" for k in ("serial", "mlb", "rom", "uuid", "ssid", "mac", "host", "ip", "email", "user"))


def reserve(text: str, machine: str, mapping: dict):
    """Note the tokens a log already carries (WTLWireless's report script uses the same names): new ones get higher
    numbers, so MAC-1 never means two things in one set of files. Call it for every file of a set before redact()."""
    used = mapping.setdefault("used", {}).setdefault(machine, {})
    for m in _finditer(TOKEN, text, TOKEN_HINTS):
        kind = m.group(1).upper()
        used[kind] = max(used.get(kind, 0), int(m.group(2)))


_LOW = [None, ""]


def _lower(text: str) -> str:
    """text.lower(), kept for the next rule when the text is still the same"""
    if _LOW[0] is not text:
        _LOW[:] = [text, text.lower()]
    return _LOW[1]


# what every match of a shape contains (they begin with a character class and a look-behind, which makes them slow to search for)
NEEDS_UUID = re.compile(rf"-{HEX}{{4}}-{HEX}{{4}}-")
NEEDS_UDID = re.compile(rf"-{HEX}{{16}}")
NEEDS_MAC = re.compile(rf"[:-]{HEX}{{2}}[:-]{HEX}{{2}}[:-]")
NEEDS_MAC_SHORT = re.compile(rf":{HEX}{{1,2}}:{HEX}{{1,2}}:")
NEEDS_IPV6 = re.compile(rf":{HEX}{{0,4}}:")
NEEDS_IPV4 = re.compile(r"\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}")
WINDOW_MIN = 20_000       # a shorter text is read whole by every rule


def _line_end(text: str, p: int, after: int) -> int:
    """the end of the line `after` lines below the one that holds p (empty lines do not count)"""
    e = text.find("\n", p)
    for _ in range(after):
        while e >= 0:
            nxt = text.find("\n", e + 1)
            blank = not text[e + 1:len(text) if nxt < 0 else nxt].strip()
            e = nxt
            if not blank:
                break
    return len(text) if e < 0 else e + 1


def _windows(text: str, hints, before: int, after: int):
    """[(start, end)] of the lines (with before/after lines around them) that hold one of the lower-case hint words;
    None when that is most of the text anyway, or too many to be worth it"""
    low, spans, cap = _lower(text), [], max(200, len(text) // 400)
    if len(low) != len(text):      # a capital I with a dot is two letters in lower case: positions in low would not be those of text
        return None
    for h in hints:
        if not isinstance(h, str):       # a pattern that every match has to contain, quick to look for
            for m in h.finditer(text):
                spans.append(m.start())
                if len(spans) > cap:
                    return None
            continue
        pos = low.find(h)
        while pos >= 0:
            spans.append(pos)
            if len(spans) > cap:
                return None
            pos = low.find(h, pos + 1)
    if not spans:
        return []
    out = []
    for p in sorted(spans):
        if out and p < out[-1][1]:       # inside the window before
            e = _line_end(text, p, after)
            out[-1][1] = max(out[-1][1], e)
            continue
        start = p
        for _ in range(before + 1):      # the start of the line, and before more lines above it
            start = low.rfind("\n", 0, start)
            if start < 0:
                break
        start = start + 1 if start >= 0 else 0
        if out:
            start = max(start, out[-1][1])
        out.append([start, _line_end(text, p, after)])
    return out


def _apply(regex, repl, text: str, hints=None, after: int = 2):
    """regex.sub(repl, text), but only on the lines around the words (hints) that a match has to contain: on a big log
    most rules have nothing to do, and they would still read all of it. Matches never span more than `after` lines."""
    if not hints or len(text) < WINDOW_MIN:
        return regex.sub(repl, text)
    spans = _windows(text, hints, 2, after)
    if spans is None:
        return regex.sub(repl, text)
    out, pos, changed = [], 0, False
    for start, end in spans:
        out.append(text[pos:start])
        old = text[start:end]
        new = regex.sub(repl, old)
        changed = changed or new != old
        out.append(new)
        pos = end
    out.append(text[pos:])
    return "".join(out) if changed else text


def _finditer(regex, text: str, hints=None, after: int = 2):
    """regex.finditer(text), but only around the hint words (see _apply); the matches are those of the whole text"""
    spans = _windows(text, hints, 2, after) if hints and len(text) >= WINDOW_MIN else None
    for start, end in spans if spans is not None else [(0, len(text))]:
        yield from regex.finditer(text, start, end)


def redact(text: str, machine: str, mapping: dict):
    """Returns (redacted text, {kind: count})."""
    text = clean(text)   # stored with LF, so the hashes in meta.json hold everywhere
    reserve(text, machine, mapping)
    tok = Tokens(mapping, machine)

    def shape(regex, kind, group=0, skip=lambda m: False, hints=None):
        def sub(m):
            v = m.group(group)
            token = None if is_allowed(v) or skip(m) else tok.get(kind, v)
            return m.group(0).replace(v, token) if token else m.group(0)
        return _apply(regex, sub, text, hints)

    def home(m):
        name = m.group(2).rstrip(".)]}!?*") if m.end() == len(text) or text[m.end()] not in "/\\" else m.group(2)     # a bracket or a full stop behind the path
        tok.get("USER", name)
        return m.group(1) + ("USER" if not TOKEN_SHAPE.match(name) else name) + m.group(2)[len(name):]

    text = OPENCORE.sub(lambda m: OPENCORE_PAIR.sub(lambda n: _swap(tok, n, [(2, OPENCORE_KIND[n.group(1)])]), m.group(0)), text)
    for (kind, regex), hint in zip(PLISTS, PLIST_HINTS):
        text = _apply(regex, lambda m, k=kind: _swap(tok, m, [("q", k)]), text, hint, 4)
    for (kind, regex), hint in zip(FIELDS, FIELD_HINTS):
        text = _apply(regex, lambda m, k=kind: _swap(tok, m, [("q", k), ("a", k), ("b", k)]), text, hint)
    text = _airport_json(text, tok)
    text = _dns_suffixes(text, tok)
    text = _apply(LABEL_RE, lambda m: _label(m, tok), text, ("label=",))
    text = SSID_LIST.sub(lambda m: re.sub(r"(?<=[(,])\s*\"([^\"]+)\"", lambda n: n.group(0) if n.group(1).lower() in PUBLIC_VALUES
                                          else _swap(tok, n, [(1, "SSID")]), m.group(0)), text)
    text = _ssid_blocks(text, tok)
    text = _apply(HOME_RE, home, text, ("/users/", "/home/", "users\\"))
    text = _apply(DASH_HOME_RE, lambda m: m.group(1) + ("USER" if tok.get("USER", m.group(2)) or True else ""), text, ("-users-", "-home-"))
    for (regex, kinds), (hint, after) in zip(NAMES, NAME_HINTS):
        text = _apply(regex, lambda m, k=kinds: _swap(tok, m, list(enumerate(k, 1))), text, hint, after)
    for regex, kind, stored, hint in DEVICES:
        text = _apply(regex, lambda m, k=kind, f=stored: _device(tok, m, k, f), text, hint)
    text = shape(UUID_RE, "UUID", skip=_public_uuid, hints=(NEEDS_UUID,))
    text = shape(UDID_RE, "UUID", hints=(NEEDS_UDID,))
    text = shape(MAC_RE, "MAC", hints=(NEEDS_MAC,))
    text = shape(MAC_SHORT_RE, "MAC", 1, lambda m: re.fullmatch(r"(?:\d:){5}\d", m.group(1)) is not None, hints=(NEEDS_MAC_SHORT,))
    text = shape(LOCAL_HOST_RE, "HOST", 1, hints=(".local", ".lan", ".localdomain", ".fritz.box", ".home.arpa"))
    text = shape(IPV6_RE, "IP", 1, lambda m: not _is_ipv6(m.group(1)), hints=(NEEDS_IPV6,))
    text = shape(IPV4_PORT_RE, "IP", 1, _not_net_port, hints=(NEEDS_IPV4,))
    text = shape(IPV4_RE, "IP", 1, _public_ip, hints=(NEEDS_IPV4,))
    text = shape(EMAIL_RE, "EMAIL", skip=_public_email, hints=("@",))
    # second guard: every value this machine ever had, anywhere in the text (also catches a serial printed
    # without its key, the way the OpenCore log redactor does)
    return replace_known(text, tok.m), tok.hits


SECRET_HINTS = [("-----begin",), ("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"), ("xox", "sk-", "akia", "asia", "aiza"), ("eyj",),
                ("bearer",), None, ("webhooks/",), ("://",), ("pass", "psk", "pmk", "secret", "api", "token"), ("token",),
                ("authorization",), ("curl", "wget", "http"), ("login", "machine"), ("<key>",)]
assert len(SECRET_HINTS) == len(SECRETS)


def leftovers(text: str, mapping: dict = None, machine: str = "-/-"):
    """Anything that still looks like an identity or a secret. Empty list = safe to publish.
    The test for identities is the redactor itself: with an empty map it must find nothing left to replace."""
    problems = []
    for (regex, what), hints in zip(SECRETS, SECRET_HINTS):
        for m in _finditer(regex, text, hints, 8):       # a command can go over lines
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
            if regex and any(not (UUID_RE.fullmatch(m.group(0)) and _public_uuid(m)) for m in regex.finditer(text)):
                problems.append("a value from the private map is still present")
                break
    return problems


def load_map(path, new: bool = False):
    """The private map. A path that is not there is an error (a typo would start a map of its own, and the tokens of one
    machine would restart at 1); only new=True (--new-map) may start one. No path: a map for this run only."""
    p = Path(path) if path else None
    if p and p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    if p and not new:
        sys.exit(f"map file not found: {p} (--new-map starts a new one)")
    return {"version": 1, "machines": {}}


def atomic_write(path, text: str):
    """The old file or the whole new one, never half of it: a temporary file beside it, then os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_map(path, mapping):
    if path:
        atomic_write(path, json.dumps(mapping, indent=1, sort_keys=True) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--map", help="private value-to-token map (JSON); kept outside this repo")
    ap.add_argument("--new-map", action="store_true", help="--map may be a file that does not exist yet")
    ap.add_argument("--machine", required=True, help="<username>/<machine>")
    ap.add_argument("src")
    ap.add_argument("dst", nargs="?")
    a = ap.parse_args()
    mapping = load_map(a.map, a.new_map)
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
