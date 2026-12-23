# <wtl> project: research | file: tools/wide.py | author: watchthelight </wtl>
"""The wide check of tools/privacy_check.py --wide: a second opinion on the redactor.

The normal gate asks the redactor itself whether it would still replace something, so a shape that the redactor does not
know is a shape that the gate does not know either. These patterns are written without looking at redact.py: they are
broad on purpose, they find more than there is, and a person looks at what they find. A finding that was looked at and
is harmless goes into tools/wide-allow.txt as the SHA-256 of "<pattern name>\\n<value in lower case>", never as the value.
"""
import bisect
import hashlib
import re
from pathlib import Path

ALLOW_FILE = Path(__file__).resolve().parent / "wide-allow.txt"
# the GitHub names of the people whose logs these are: the folders under logs/ are named after them, so they are public
PUBLIC_NAMES = {p.name.lower() for p in (Path(__file__).resolve().parents[1] / "logs").glob("*") if p.is_dir()} | {"related-watch", "watchthelight-labs"}

# a value that is one of our tokens, or a placeholder, is what the logs are supposed to hold
PUBLIC_NAMES_FLAT = {re.sub(r"[^a-z0-9]", "", n) for n in PUBLIC_NAMES}
TOKENISH = re.compile(r"(?i)^(?:<?(?:serial|mlb|rom|uuid|ssid|mac|host|ip|email|user)-\d+(?:\.local)?>?|user|<?redacted>?|xx+|\*+|x{2}(?::x{2})+)$")
ZEROISH = re.compile(r"^[0:.\-fF]+$")
WORDS = {"none", "null", "nil", "true", "false", "yes", "no", "n/a", "na", "unknown", "default", "empty", "missing", "enabled", "disabled",
         "string", "number", "data", "value", "name", "type", "key", "id", "off", "on", "auto", "any", "all", "root", "system", "admin",
         "private", "public", "shared", "guest", "nobody", "wheel", "staff", "daemon", "localhost", "local"}

H = r"[0-9A-Fa-f]"
# the words of a key that names somebody or something of theirs, the way they are written in plists, JSON, ioreg, ipconfig and
# shell output: alone ("user", "host", "owner"), or as a compound ("hostname", "device name", "serial number")
KEYWORD = (r"(?:serial(?:[ _-]?(?:number|num|no))?|uuid|guid|ssid|bssid|mac(?:[ _-]?addr(?:ess)?)?|owner|"
           r"(?:host|user|computer|device|machine|account|login|full|real|volume|network|product)[ _-]?name|host|user)")
SEPKEY = rf"(?<![A-Za-z]){KEYWORD}(?:[ _-]?(?:name|str|string|id|addr|address|number|num|no)){{0,2}}(?![A-Za-z0-9])"

# name -> (pattern, group that holds the value)
PATTERNS = {
    "possessive device or volume": (re.compile(
        r"(?<![\w'])([A-Z][a-z]{2,}['\u2019]s (?:MacBook|iMac|Mac|iPhone|iPad|iPod|AirPods|Apple Watch|Watch|PC|Laptop|Desktop|Computer|"
        r"SSD|HDD|Drive|Disk|Backup|Volume|Time Machine|Network|Wi-?Fi|Router|Phone|Pixel|Galaxy|Studio|TV|Speaker|Headphones|Keyboard|"
        r"Mouse|Hackintosh|Legion|ThinkPad|Surface|Desk|Room|Home|Office|Pro|Air)\b[\w -]{0,20})"), 1),
    "possessive volume path": (re.compile(r"/Volumes/([^/\n\"<>]{0,30}['\u2019]s[^/\n\"<>]{0,30})"), 1),
    "user at host": (re.compile(r"(?<![\w.%+-])([A-Za-z][\w.-]{1,31}@[A-Za-z0-9][\w-]{1,62})(?=[ :]+[~/\w.\\-]*\s*[%$#>])"), 1),
    "home folder": (re.compile(r"(?i)(?:[A-Z]:\\{1,2}Users\\{1,2}|/Users/|/home/|-Users-|-home-)([A-Za-z0-9_.][\w.-]{0,40})"), 1),
    "address near a name": (re.compile(
        rf"(?i)(?:bssid|\bmac\b|mac[ _-]?addr|hw[ _-]?addr|ether|physical address|permanent address|bd_addr)[^\n]{{0,40}}?(?<![0-9a-fx:.-])({H}{{2}}(?:[:.-]?{H}{{2}}){{5}}|{H}{{4}}\.{H}{{4}}\.{H}{{4}})(?![0-9a-f:.-])"), 1),
    "address as raw bytes": (re.compile(rf"(?i)(?:mac|addr|bssid)[^\n]{{0,50}}?bytes = 0x({H}{{12}})\b"), 1),
    "network name in hex": (re.compile(r"(?i)(?:\.ssid\.|ssid[^\n]{0,30}?bytes = 0x)([0-9a-f]{8,})"), 1),
    "value behind a key": (re.compile(
        rf"(?i){SEPKEY}[\"']?(?:[ \t]*\.)*[ \t]*(?:[:=]|\t)[ \t]*[\"'<\[]?([^\s\"'<>,;\]\[(){{}}]{{3,}})"), 1),
    "e-mail": (re.compile(r"(?<![\w.%+-])([\w.%+-]{1,64}@[\w-]+(?:\.[\w-]+)+)"), 1),
    "coordinates": (re.compile(r"(?<![\d.])(-?\d{1,3}\.\d{4,}\s*[,;]\s*-?\d{1,3}\.\d{4,})(?![\d.])"), 1),
    "latitude or longitude": (re.compile(r"(?i)\b(?:lat|lon|lng|latitude|longitude)\w*[\"']?\s*[:=]\s*(-?\d{1,3}\.\d{3,})"), 1),
    "phone number": (re.compile(r"(?<![\w.:/-])(\+\d{1,3}[ .-]?(?:\(\d{1,4}\)[ .-]?)?\d{2,4}[ .-]\d{3,4}[ .-]?\d{2,4}|\(\d{3}\) ?\d{3}-\d{4}|\d{3}-\d{3}-\d{4})(?![\w.:/-])"), 1),
    # hardware that a text names without a key: a node of a UEFI device path, the names that disk tools use, Windows' USB instances
    "id in a device path": (re.compile(
        rf"\b[A-Z][A-Za-z]{{1,12}}\((?:[^()\n]{{0,80}},)?(\"[^\"\s]{{6,}}\"|0x{H}{{12,}}|{H}{{12,}}|{H}{{2}}(?:[-:]{H}{{2}}){{5,}})(?=[,)])"), 1),
    "signature of a disk": (re.compile(rf"\bMBR,(0x{H}{{5,8}})\b"), 1),
    "world wide id": (re.compile(rf"(?i)(?<![a-z])(?:eui|naa|nguid|wwn|wwid)[a-z0-9]{{0,4}}[\"'.\-_: =\t]{{1,12}}(?:0x)?({H}{{12,}}|{H}{{2,4}}(?:[-:_ ]{H}{{2,4}}){{3,}})"), 1),
    "disk by its id": (re.compile(r"by-id/([\w.:+-]{12,})"), 1),
    "instance of a usb device": (re.compile(r"(?i)(?:VID_[0-9A-F]{4}&PID_[0-9A-F]{4}|&PROD_)[\w&.-]*[\\#]{1,2}(?!.&)([\w&.-]{8,})"), 1),
    "long base64 in data": (re.compile(r"<data>\s*([A-Za-z0-9+/]{4}[A-Za-z0-9+/=\s]{20,}?)\s*</data>"), 1),
}


# a UUID of version 3 is made from the contents of a file, by a linker: a build has it, not a machine. Unless the key says otherwise
LINKED = re.compile(rf"{H}{{8}}-{H}{{4}}-3{H}{{3}}-[89ABab]{H}{{3}}-{H}{{12}}(?![\w-])")
MACHINE_KEY = re.compile(r"(?i)(?:hardware|platform|system|machine|device|disk|volume|partition|container|group|media|boot)[\"' _-]*$")


def _skip(name: str, value: str, key: str = "", front: str = "") -> bool:
    if name == "coordinates":      # colour matrices and chromaticities, not places: a number that is 0 or 1, or both below 1
        nums = [float(x) for x in re.findall(r"-?\d+\.\d+", value)]
        return any(n in (0.0, 1.0, -1.0) for n in nums) or all(abs(n) < 1 for n in nums)
    v = value.strip()
    if TOKENISH.match(v) or len(v) < 2:
        return True
    low = v.lower()
    if low in PUBLIC_NAMES or re.sub(r"[^a-z0-9]", "", low) in PUBLIC_NAMES_FLAT:
        return True
    if re.fullmatch(r"(?:mac|ssid|host|user|serial|uuid|ip|email|rom|mlb)-[0-9a-f:.-]+", low):   # a placeholder an older run wrote
        return True
    if name == "value behind a key":
        if re.fullmatch(r"[a-z][a-z0-9-]*(?:\.[a-z0-9_-]+){2,}", low):      # a bundle id such as com.apple.iokit.Family
            return True
        if re.search(r"(?i)uuid|guid", key) and len(v) < 8:       # a number a log counts its sessions with, not an id
            return True
        if LINKED.match(v) and not MACHINE_KEY.search(front):
            return True
        return (low.strip(".-_") in WORDS or ZEROISH.match(v) is not None or not re.search(r"[A-Za-z0-9]", v)
                or re.fullmatch(r"[\d.,:+/-]+|0x[0-9a-f]+", low) is not None)
    if name in ("id in a device path", "world wide id", "signature of a disk"):      # nothing but zeros and a few digits is no id
        pairs = re.findall("..", re.sub(r"^0x|[^0-9A-Fa-f]", "", v)) if not v.startswith('"') else []
        return TOKENISH.match(v.strip('"')) is not None or (bool(pairs) and sum(p != "00" for p in pairs) < min(5, len(pairs) // 2 + 1))
    if name == "disk by its id":
        return re.search(r"(?:SERIAL|UUID)-\d+", v) is not None
    if name == "address near a name":
        return bool(ZEROISH.match(re.sub(r"[:.-]", "", v)))
    if name == "user at host":
        return (all(TOKENISH.match(x) for x in v.split("@", 1))
                or re.fullmatch(r"(?:checkout|setup-python)@[0-9a-f]{40}", low) is not None)      # a workflow action pinned to a commit
    if name == "home folder":
        return low.startswith("user-") or low in WORDS or low in {"shared", "public", "default", "runner", "all", "username", "name", "you", "me", "yourname"}
    if name == "e-mail":
        return bool(re.search(r"@v?\d+(?:\.\d+)+$", v)) or bool(re.search(r"(?i)@(?:users\.noreply\.github\.com|example\.(?:com|org|net))$|\.(?:service|target|socket|mount|device|slice|scope|timer|path)$", v)) or low.startswith(("git@", "noreply@"))
    return False


def digest(name: str, value: str) -> str:
    return hashlib.sha256(f"{name}\n{value.strip().lower()}".encode("utf-8")).hexdigest()


def load_allow(path: Path = ALLOW_FILE) -> set:
    """{(pattern name, sha256)} from lines "<pattern name> | <sha256> | <what kind of thing it is, no value>" """
    allowed = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 2 and not line.lstrip().startswith("#") and re.fullmatch(r"[0-9a-f]{64}", parts[1]):
                allowed.add((parts[0], parts[1]))
    return allowed


def mask(value: str) -> str:
    v = value.strip()
    return v[0] + "*" * min(len(v) - 2, 8) + v[-1] if len(v) > 4 else "***"


def scan(name: str, text: str):
    """[(line number, pattern name, value, masked line)] for every finding in a text"""
    found = []
    starts = [0] + [m.end() for m in re.finditer(r"\n", text)]
    for pat, (regex, group) in PATTERNS.items():
        for m in regex.finditer(text):
            value = m.group(group)
            if _skip(pat, value, m.group(0)[:m.start(group) - m.start()], text[max(0, m.start() - 24):m.start()]):
                continue
            line = bisect.bisect_right(starts, m.start(group)) - 1
            ls = text.rfind("\n", 0, m.start(group)) + 1
            le = text.find("\n", m.end(group))
            row = text[ls:len(text) if le < 0 else le]
            cut = m.start(group) - ls
            shown = row[:cut] + "<" + mask(value) + ">" + row[cut + len(value):]
            found.append((line + 1, pat, value, shown[:140]))
    return found
