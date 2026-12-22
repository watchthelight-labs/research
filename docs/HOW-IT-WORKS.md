<!-- <wtl> project: research | file: docs/HOW-IT-WORKS.md | author: watchthelight </wtl> -->
# How it works

## Redaction (`tools/redact.py`)

Redaction runs in five passes over the text, in this order:

1. **Keyed values.** A table of keys that hold an identity: `IOPlatformSerialNumber`, `Serial Number (system)`, `MLB`, `ROM`, `Hardware UUID`, `SSID`, `BSSID`, `IOMACAddress`, `Computer Name`, the OpenCore `OC: Setting SSN/MLB/ROM` lines and so on. The value behind the key becomes a token, whether it comes from ioreg (`"Key" = "value"` or `<hex>`), JSON, `system_profiler`, `nvram -p` or a property list (`<key>` with a `<string>` or `<data>` below it). Values that are already placeholders (`<redacted>`, `(null)`, `<private>`) are left alone.
2. **Lists of networks.** `system_profiler SPAirPortDataType` prints network names as indented headings, `networksetup` as a list under "Preferred networks on". Both become `SSID-n`.
3. **Names by position.** User and host names stand in fixed places: shell prompts, `uname -a`, `id`, `sudo` lines, `ls -l`, `ps aux`, home folders. The same goes for the network names in `airport -s`, in WTLWireless's scan list and in its join messages.
4. **Shapes.** UUIDs, MAC addresses, IPv6 (only `::` forms or the full eight groups, so clock times survive), IPv4 (with tcpdump's `address.port` form handled, and version numbers, netmasks and multicast left alone) and e-mail addresses. A short allowlist keeps public constants: EFI variable GUIDs, GPT partition types, broadcast and loopback addresses. The UUIDs of a kernel or a kext stay too: they are the same on every machine, and a panic can't be read without them.
5. **Known values.** Every value the machine has ever had is replaced anywhere it appears, longest first. This catches a serial printed without its key, a network name inside a sentence, or a MAC address written without its colons. Names count only as whole words, and ordinary words ("home", "guest") are not searched for.

Tokens are numbered per machine and kind (`MAC-1`, `MAC-2`) and stored in a private map outside this repo, so the same value gets the same token in every log from that machine. If a log already carries tokens from another tool, such as WTLWireless's report script, new ones start above them.

`leftovers()` is the check on the result. It runs the redactor again with an empty map, and if there's still something to replace, the file is refused. A token, key or password is always refused.

`tests/test_redact_cases.py` has one short text for every rule, and one for everything that must stay as it is. A new kind of leak starts there.

### What the redactor does not catch (known limits)

Lines that carry no key and no prompt are only caught where a rule knows their shape: the output of `whoami` after a prompt, the dhcp option `host-name` and the comment of an ssh public key are. These are not: the output of `last`, `who` and `ps`, a kernel line such as "en0: hostname ...", a `search domain` line, a `machine_name` value, a volume path with an escaped space, a person's device name on a line of its own, and a plist `<data>` value that is wrapped over several lines. When the same user or host also appears in a prompt, the map has it and the second guard replaces it everywhere; alone it can leak.

A value of the private map is searched for in the rest of a text only when it is specific enough to be an identifier (`searchable()` in `tools/redact.py`): not shorter than 4 characters, not only digits, dates or versions, not a common word or a word of the project, not a word of four or five letters that stands in the logs of several machines (`LOG_WORDS`), and a serial or board id of at least 8 characters with a digit. Such a value is still replaced where it stands behind its key. A serial of fewer than 6 characters is not learned.

The second run of `redact()` over its own output gives the same text on every real log in the tree. A random mix of fragments with neighbours glued together (an address directly followed by a UUID, say) can still change on a second run; no real log looks like that.

`ALLOW` (public constants such as EFI GUIDs) is one set for all kinds, case does not matter, and it belongs to the process: the pool of `privacy_check` on Windows does not see an entry a caller added after import.

## Ingest (`tools/ingest.py`)

Given an issue, it reads the issue and every comment through `gh api`. Fenced code blocks of five lines or more (or shorter ones that are clearly an ioreg, panic, OpenCore or kernel log) and attached `.txt`/`.log`/`.panic` files become one log set per post, filed under the post's author. Given local files, it takes the list plus `--user`, `--machine` and `--source`.

Every file is redacted, and so are file names and the issue title, since they can carry a host name. If one file is refused, nothing from that post is written; the other posts still are, and the exit code says so. A second post from the same day gets a folder of its own.

`logs/ingested.json` remembers each post URL and each local file's hash, so running it twice adds nothing. `machines.json` gets the model, the chips and every macOS build seen. The build is only read next to a label ("macOS", "Build", "ProductBuildVersion") or as "26.7.1 (25G241)", so hex dumps don't count.

## The privacy check (`tools/privacy_check.py`)

CI runs it on every push, and it checks each tracked file and its name with `leftovers()`. Run locally with the private map, it also checks that no original value from the map appears anywhere. `--fix` runs the redactor again over every log first and repeats that until nothing changes, because a value learned from a later log (a network name, say) wasn't known yet when an earlier log of the same machine was redacted.

## The index (`tools/index.py`)

`INDEX.md` is generated from the `meta.json` files and `machines.json`: a table of machines, then each person's machines with their log sets, newest first, then the scout reports.

## The scout

The scout itself runs from the private project repo. It reads the watchlist, collects what changed in each related repository since its last run, searches for new related projects, and has the findings read and judged. What lands here is the write-ups in `scout/<project>/`, the run reports in `scout/reports/` and the public copy of the watchlist (`scout/watchlist.json`).

The `related-watch` workflow in this repo posts a short digest of new releases and commits to Discord every few hours, so nothing big waits for the next daily run. If a request fails, it posts nothing and the next run covers the same hours.
