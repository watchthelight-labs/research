#!/usr/bin/env python3
# <wtl> project: research | file: tests/test_redact_cases.py | author: watchthelight </wtl>
"""One small text per way a log can identify somebody, each on a fresh map, plus texts that must stay as they are.
All values are made up. Run: python tests/test_redact_cases.py [word in the case name]"""
import collections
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
    ("home folder with a mark behind it", "see `/Users/jdoe77`) and (C:\\Users\\jdoe77), then /home/jdoe77.\n", ["jdoe77"],
     ["`/Users/USER`) and (C:\\Users\\USER), then /home/USER.\n"]),
    ("home folder and a comma", "in /Users/jdoe77, docs/x.md and /home/jdoe77; src/y.c", ["jdoe77"], ["/Users/USER, docs/x.md and /home/USER; src/y.c"]),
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
    # hardware that is named without a key: UEFI device paths, /dev/disk/by-id, SMART tools, Windows' instance ids
    ("nvme disk in a device path", "PciRoot(0x0)/Pci(0x6,0x0)/Pci(0x0,0x0)/NVMe(0x1,3C-77-A9-12-8B-44-1B-00)/HD(1,GPT,8D0C1E52-7A11-4B0E-9C55-6E2B1F6A7788,0x800,0x64000)",
     ["3C-77-A9", "8D0C1E52"], ["Pci(0x0,0x0)/NVMe(0x1,SERIAL-1)/HD(1,GPT,UUID-1,0x800,0x64000)"]),
    ("the same disk as apple's boot.efi wants it", "Pci(0x0,0x0)/NVMe(0x1,3C-77-A9-12-8B-44-1B-00)\nPci(0x0,0x0)/SasEx(0x01000000001B448B,0x12A9773C7074616C,0x0,NoTopology,0,0,0)/x",
     ["3C-77-A9", "1B448B", "12A9773C"], ["NVMe(0x1,SERIAL-1)", "SasEx(SERIAL-1,0x0,NoTopology,0,0,0)/x"]),
    ("one disk, every spelling, one token", "SerialNumber       : 001B_448B_12A9_773C.\nUniqueId               : eui.001B448B12A9773C\nNVMe(0x1,3C-77-A9-12-8B-44-1B-00)\n"
     "nvme-eui.001b448b12a9773c -> ../../nvme0n1\neui64   : 001b448b12a9773c\nNamespace 1 IEEE EUI-64:            001b44 8b12a9773c\nwwid: eui.001b448b12a9773c\nraw 00-1b-44-8b-12-a9-77-3c",
     ["001b", "3C-77", "SERIAL-2"], ["UniqueId               : eui.SERIAL-1", "nvme-eui.SERIAL-1 -> ../../nvme0n1", "eui64   : SERIAL-1", "raw SERIAL-1"]),
    ("nguid and wwn", "nguid   : e8238fa6bf530001001b448b12a9773c\nLU WWN Device Id: 5 000c50 0a1b2c3d4\n/dev/disk/by-id/wwn-0x5000c500a1b2c3d4-part1 -> ../../sda1\nWWN: 5000C500A1B2C3D4\nnaa.5000c500a1b2c3d4",
     ["e8238fa6", "000c50", "c500a1b2"], ["LU WWN Device Id: ", "by-id/wwn-SERIAL-", "-part1 -> ../../sda1", "naa.SERIAL-"]),
    ("sas and fibre channel disks", "Pci(0x0,0x0)/SAS(0x5000C500A1B2C3D4,0x0,0x1,SATA)\nPci(0x0,0x0)/SasEx(0x5000C500A1B2C3D4,0x0000000000000000,0x1,SATA)\nFibre(0x210000E08B05D7A1,0x0)",
     ["A1B2C3D4", "8B05D7A1"], ["SAS(SERIAL-1,0x0,0x1,SATA)", "SasEx(SERIAL-1,0x0000000000000000,0x1,SATA)", "Fibre(SERIAL-2,0x0)"]),
    ("apfs volume as raw bytes", "APFS Volume Info - 541CD998 (131072, 0D8C1E52-117A-4E0B-9C55-6E2B1F6A7788, 16)\nVenMedia(BE74FCF7-0B7C-49F3-9147-01F4042E6842,521E8C0D7A110B4E9C556E2B1F6A7788)/\\System",
     ["0D8C1E52", "521E8C0D"], ["(131072, UUID-1, 16)", "VenMedia(BE74FCF7-0B7C-49F3-9147-01F4042E6842,UUID-1)/\\System"]),
    ("network card in a device path", "Boot0002* UEFI: PXE PciRoot(0x0)/Pci(0x1f,0x6)/MAC(a45e60123456,0)/IPv4(0.0.0.0,0x0,DHCP)\nether a4:5e:60:12:34:56\nBluetooth(a45e60123457)",
     ["a45e60", "a4:5e"], ["MAC(MAC-1,0)", "ether MAC-1", "Bluetooth(MAC-2)"]),
    ("a disk of lsblk --json", '{"name":"sda1", "size":536870912, "uuid":"0d8c1e52-117a-4e0b-9c55-6e2b1f6a7788", "mountpoint":"/"}', ["0d8c1e52"], ['"size":536870912, "uuid":"UUID-1"']),
    ("disk signature of a usb stick", "USB(0x10,0x0)/HD(1,MBR,0x40AB7D3C,0x800,0x1000000)", ["40AB7D3C"], ["HD(1,MBR,UUID-1,0x800,0x1000000)"]),
    ("disks by id", "ata-x -> 1\n/dev/disk/by-id/ata-Samsung_SSD_870_EVO_1TB_S6PUNX0R123456A-part2 -> ../../sda2\n/dev/disk/by-id/nvme-WD_PC_SN7100S_SDFPNSJ-1T00-1101_24123A800123_1 -> ../../nvme0n1\n"
     "/dev/disk/by-id/usb-SanDisk_Cruzer_Blade_4C530001140508105205-0:0 -> ../../sdb\nSerial Number: 24123A800123",
     ["S6PUNX0R", "24123A80", "4C530001"], ["ata-Samsung_SSD_870_EVO_1TB_SERIAL-", "-part2 -> ../../sda2", "SDFPNSJ-1T00-1101_SERIAL-", "_1 -> ../../nvme0n1", "Cruzer_Blade_SERIAL-", "-0:0 -> ../../sdb"]),
    ("nvme list and id-ctrl", "/dev/nvme0n1          /dev/ng0n1            24123A800123         WD PC SN7100S SDFPNSJ-1T00-1101          0x1\nsn        : 24123A800123        \nmn        : WD PC SN7100S",
     ["24123A80"], ["/dev/ng0n1            SERIAL-1 ", "sn        : SERIAL-1", "mn        : WD PC SN7100S"]),
    ("pci express serial number", "Capabilities: [140 v1] Device Serial Number a4-5e-60-ff-ff-12-34-56", ["a4-5e-60"], ["Device Serial Number SERIAL-1"]),
    ("windows instance ids", "USB\\VID_0951&PID_1666\\E0D55EA573CCF450B97A1234\nUSBSTOR\\DISK&VEN_KINGSTON&PROD_DATATRAVELER&REV_PMAP\\E0D55EA573CCF450B97A1234&0\n"
     "BTHENUM\\DEV_A45E60123456\\8&2F5B1A2C&0&BLUETOOTHDEVICE_A45E60123456", ["E0D55EA5", "A45E60"], ["PID_1666\\SERIAL-1", "REV_PMAP\\SERIAL-1&0", "DEV_MAC-1\\8&2F5B1A2C&0&BLUETOOTHDEVICE_MAC-1"]),
    # review 1, finding 5 and 6: keys with other separators, other spellings and other tools' output
    ("bssid in an ioreg dump", '"IO80211BSSID" ssid-5 <504f5e12007f>\n"IO80211BSSID" = <504f5e12007e>\n"BSSID" = "504f5e12007d"', ["504f5e12007"], ["IO80211BSSID"]),
    ("router mac as raw bytes", '"ROUTER_MAC_ADDR" = {length = 6, bytes = 0x02aa00bb00cc};\n"IOMemory" = {length = 4, bytes = 0x02aa00bb};', ["02aa00bb00cc"], ["02aa00bb"]),
    ("mac and ssid as raw bytes under any key", '"IOMACAddress" = {length = 6, bytes = 0x02aa00bb00cc}\nbssid = {length = 6, bytes = 0x02aa00bb00cd}\nBSSID: {length = 6, bytes = 0x02aa00bb00ce}\nSSID = {length = 7, bytes = 0x446f65204e6574}',
     ["02aa00bb00cc", "02aa00bb00cd", "02aa00bb00ce", "446f65204e6574"], ["length = 6, bytes = 0x", "SSID = {length"]),
    ("ssid in hex behind wifi.ssid.", "Roam profile Single (2) from known network (wifi.ssid.446f65204e6574)\nand (wifi.ssid.446F65204E6574)", ["446f65204e6574", "446F65204E6574"], ["wifi.ssid."]),
    ("user name in an autojoin line", "airportd[220:6fd] [com.apple.WiFiManager:] AutoJoin: <airport[220]> user: jdoe77\nAutoJoin: <airport[220]> user: root", ["jdoe77"], ["user: root", "AutoJoin: <airport"]),
    ("provisioning udid of apple silicon (8-16 form)", "Provisioning UDID: 00008103-001A2B3C4D5E801E\nbare 00008103-001A2B3C4D5E801F here", ["001A2B3C4D5E801E", "001A2B3C4D5E801F"], ["Provisioning UDID"]),
    ("bssid after a mangled equals sign", '"IO80211BSSID" mac-5 <504f5e12007f>', ["504f5e12007f"], ["IO80211BSSID"]),
    ("json keys with an underscore", '{"local_host_name":"janes-mbp","user_name":"Jane Doe (jdoe77)","machine_name":"MacBook Pro"}',
     ["janes-mbp", "Jane Doe", "jdoe77"], ['"machine_name":"MacBook Pro"']),
    ("airport json names", '{"SPAirPortDataType":[{"spairport_airport_interfaces":[{"_name":"en0","spairport_current_network_information":{"_name":"Doe Family 5G",'
     '"spairport_network_channel":"36"},"spairport_airport_other_local_wireless_networks":[{"_name":"Cafe Doe"},{"_name":"Doe Guest"}]}]}]}',
     ["Doe"], ['"_name":"en0"', '"spairport_network_channel":"36"']),
    ("crash reporter key in json", '{"crashReporterKey":"8f3b2a1c9d4e5f60718293a4b5c6d7e8f9012345","incident_id":"x"}', ["8f3b2a1c"], ["crashReporterKey"]),
    ("escaped quotes", '{"eventMessage":"SSID \\"Doe Family 5G\\" joined"}', ["Doe Family"], ["joined"]),
    ("serial under bare keys", "Serial: C02ZK1ABCD12\nDevice Serial: C02ZK1ABCD13\nHardware serial: C02ZK1ABCD14",
     ["C02ZK1ABCD1"], ["Serial: ", "Device Serial: "]),
    ("identifying number", "IdentifyingNumber : PF3ABCDE\nName              : 83F0\nVersion           : Legion 5 15IAX10", ["PF3ABCDE"], ["83F0", "Legion 5 15IAX10"]),
    ("udev serials", "E: ID_SERIAL=SanDisk_Ultra_4C530001230123456789-0:0\nE: ID_SERIAL_SHORT=4C530001230123456789\nE: ID_MODEL=Ultra", ["4C5300012301"], ["ID_MODEL=Ultra"]),
    ("windows serial on the next line", "SerialNumber\nPF1ABCDE\n\nSerialNumber\n------------\nPF1ABCDF\n", ["PF1ABCD"], ["SerialNumber"]),
    ("lsusb serial", "  iSerial                 3 0123456789AB\n  iSerial                 3 000000000\n  iProduct 2 Thing", ["0123456789AB"], ["iProduct 2 Thing", "000000000"]),
    ("serial data in ioreg", '"serial-number" = <433032 5a4b31 414243 443132 0000>\n"serial-number" = <433032314b3141424344313200000000>', ["433032"], ["serial-number"]),
    ("serial data in a plist", "<key>serial-number</key>\n<data>\nQzAyWksxQUJDRDEyAAAAAA==\n</data>", ["QzAyWksx"], ["<key>serial-number</key>"]),
    ("volume ids", 'UUID="ABCD-1234" TYPE="vfat" PARTUUID="1a2b3c4d-5e6f-4a1b-8c9d-0e1f2a3b4c5d"\n   Volume UUID:               ABCE-1234', ["ABCD-1234", "ABCE-1234", "1a2b3c4d"], ['TYPE="vfat"']),
    ("windows host names", "   Host Name . . . . . . . . . . . . : JANES-PC\n   Primary Dns Suffix  . . . . . . . : \n   DNS Suffix Search List. . . . . . : fritz.box\n"
     "                                       home.doe-family.example\n   Physical Address. . . . . . . . . : A4-5E-60-12-34-56\n   DHCPv6 Client DUID. . . . . . . . : 00-01-00-01-2A-1B-3C-4D-A4-5E-60-12-34-56\n",
     ["JANES-PC", "fritz.box", "doe-family", "A4-5E", "2A-1B-3C-4D"], ["Host Name", "DNS Suffix Search List", "Physical Address"]),
    ("powershell computer names", "CsName : JANES-PC\nCsDNSHostName : janes-pc\nCsUserName : JANES-PC\\jdoe77\nCsDomain : WORKGROUP", ["JANES-PC", "janes-pc", "jdoe77"], ["CsName", "WORKGROUP"]),
    ("whoami", "$ whoami\nlegion-5\\jdoe77\nPS C:\\> whoami /user\nlegion-5\\jdoe77\n", ["legion-5", "jdoe77"], ["whoami"]),
    ("person's devices", "Name: Jane's MacBook Pro\n\"USB Product Name\" = \"Jane's Keyboard\"\n\"DeviceName\" = \"Jane\u2019s iPhone\"\n\"Product\" = \"Jane's Mouse\"\n"
     "Computer Name: Jane's Mac mini\n      Jane's Magic Mouse:\n         Address: 11-22-33-44-55-66\n", ["Jane"], ["Name: ", "\"USB Product Name\" = \"", "Address: "]),
    ("person's volumes", "/Volumes/Jane's SSD/EFI and Mount Point: /Volumes/Jane's Backup\nVolume Name:               Jane's Backup\n", ["Jane"], ["/EFI and Mount Point: /Volumes/", "Volume Name:"]),
    ("volume labels", "LABEL=Jane\\040Backup /Volumes/x\nLABEL=\"Jane Backup\" UUID=\"ABCD-1234\"\n", ["Jane", "ABCD-1234"], ["LABEL="]),
    ("ansi colours in a prompt", "\x1b[32mjdoe77@Janes-MacBook-Pro\x1b[0m ~ % ls\n\x1b[1;32mjdoe77@jdoe-box\x1b[0m:\x1b[1;34m~\x1b[0m$ ls\n", ["jdoe77", "Janes-MacBook", "jdoe-box"], ["~ % ls", "$ ls"]),
    ("terminal title", "\x1b]0;jdoe77@jdoe-box: ~\x07jdoe77@jdoe-box:~$ ls\n\x1b]0;jdoe77@jdoe-box: ~/src\x07", ["jdoe77", "jdoe-box"], ["$ ls"]),
    ("root prompt", "root@jdoe-box:/home/jdoe77# ls\n", ["jdoe-box", "jdoe77"], ["# ls"]),
    ("fish and powerline prompts", "jdoe77@jdoe-box ~/D/project> ls\n\u256d\u2500jdoe77@jdoe-box ~/Developer \u2039main*\u203a\n\u2570\u2500$ ls\njdoe77 in ~/Developer on main\n",
     ["jdoe77", "jdoe-box"], ["> ls", "$ ls", "~/Developer on main"]),
    ("ansi around a key", "\x1b[1mSerial Number (system):\x1b[0m C02ZK1ABCD12\n\x1b[1m  Hardware UUID:\x1b[0m 1A2B3C4D-5E6F-4A1B-8C9D-0E1F2A3B4C5D\n", ["C02ZK1ABCD12", "1A2B3C4D"], ["Serial Number (system): "]),
    ("keychain and wifi keys", 'keychain: "/Library/Keychains/System.keychain"\n    "acct"<blob>="Doe Family 5G"\n    "svce"<blob>="AirPort"\n<key>wifi.network.ssid.Doe Guest 5G</key>\nwifi.network.ssid.DoeFamily5G\n',
     ["Doe"], ['"svce"<blob>="AirPort"', "<key>wifi.network.ssid.", "</key>"]),
    # finding 8: texts that changed on a second run
    ("unc paths", "\\\\JANES-PC\\share\n\\\\jdoe-nas.local\\x and \\\\HOST-7\\share", ["JANES-PC", "jdoe-nas"], ["\\share", "\\\\HOST-7\\share"]),
    ("mixed e-mail forms", "Contact: <jane@example.org>\nmailto:jane@example.org\nJane Doe (jane@example.org)\nJANE@EXAMPLE.ORG\njane@example.org, jane@Example.org", ["jane@", "JANE@"], ["Contact: <", "mailto:"]),
    ("a token behind a key and a lone carriage return", "Current Wi-Fi Network: doenet\r\nChannel: 6\r\r\nx", ["doenet"], ["Channel: 6\nx"]),
    # finding 18: the one-line form of OpenCore
    ("opencore setting line", "00:121 00:008 OC: Setting SSN C02ZK1ABCD12 MLB C02912345ABCDEFG1 SmUUID 1A2B3C4D-5E6F-4A1B-8C9D-0E1F2A3B4C5D ROM a45e60123456",
     ["C02ZK1ABCD12", "C02912345ABCDEFG1", "1A2B3C4D", "a45e60123456"], ["OC: Setting SSN "]),
    ("whoami output on the next line", "$ whoami\njdoe77\njdoe78@box ~ % whoami\njdoe79\n% whoami\nroot\n", ["jdoe77", "jdoe79"], ["whoami", "root"]),
    ("dhcp host name option", 'option host-name "janes-mbp";\n  option domain-name "home.example";', ["janes-mbp"], ["option host-name", "domain-name"]),
    ("ssh key comment", "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIK0123456789abcdefghijklmnopqrstuvwxyzABCD jdoe77@janes-mbp\n", ["jdoe77", "janes-mbp"], ["ssh-ed25519 AAAA"]),
    ("mdns service instance", "Janes-MBP._airplay._tcp.local and Janes-MBP._companion-link._tcp.local\nplain _airplay._tcp.local", ["Janes-MBP"], ["._airplay._tcp.local", "plain _airplay._tcp.local"]),
    ("mdns names with spaces", "resolved Jane's iPhone._airplay._tcp.local.\nJane\u2019s iPad Pro._companion-link._tcp.local\nfound Brother HL-L2350DW series._ipp._tcp.local\nReached Jane's iPhone._airplay._tcp.local.",
     ["Jane", "iPad Pro", "Brother", "L2350"], ["resolved ", "found ", "._ipp._tcp.local"]),
    ("mdns names with escapes", "Janes\\032iPhone._airplay._tcp.local\nJane\\226\\128\\153s\\032Mac\\.home._ssh._tcp.local.", ["Jane", "iPhone", "Mac"], ["._airplay._tcp.local", "._ssh._tcp.local."]),
    ("mdns browse list", "Timestamp     A/R    Flags  if Domain               Service Type         Instance Name\n15:11:01.123  Add        2   6 local.               _airplay._tcp.       Jane's iPhone (2)\n",
     ["Jane", "iPhone"], ["Instance Name", "local.               _airplay._tcp.       "]),
    # finding 16: a folder name with the path's slashes written as dashes
    ("dash encoded home", "/private/tmp/claude-501/-Users-jdoe77-project/tasks/x.output\n", ["jdoe77"], ["/private/tmp/claude-501/-Users-USER-project/tasks"]),
]
KEEP = [
    ("images of a crash report in json", '"usedImages" : [\n  {\n    "source" : "P",\n    "arch" : "x86_64",\n    "base" : 4706373632,\n    "size" : 29126656,\n    "uuid" : "6C35F0BA-5F1D-3A44-9B0E-1F2A3B4C5D6E",\n    "path" : "\\/Library\\/GPUBundles\\/NVMTLDriver.bundle"'
     '\n"binaryImages" : [["87453B1D-A163-31FA-B33B-0FB4BE78E6E8",18446743523956785152,"K"],["EC9908B8-1D2E-3F40-8A1B-2C3D4E5F6071",4406620160,"P"]]\n{"app_version":"600.00","slice_uuid":"D91CBD97-0A1B-3C2D-9E4F-5A6B7C8D9E0F","build_version":""}'),
    ("images of a spindump", "    0xffffff7f958b4000 - 0xffffff7f96dd1fff  com.nullmoth.NVAccel (2.3.5)   <DFB6C7CE-1A2B-3C4D-8E5F-60718293A4B5>__TEXT_EXEC  /Library/Extensions/NVAccel.kext/Contents/MacOS/NVAccel\n"
     "    0x7ff800000000 - 0x7ff8000fffff  com.apple.CoreText 877.20.0.1 (877.20.0.1)  <3BE7E4F6-1A2B-3C4D-8E5F-60718293A4B5>  /System/Library/Frameworks/CoreText.framework/Versions/A/CoreText"),
    ("process and shared cache of a spindump", "Process:          WindowServer [201]\nUUID:             C3C0A271-1A2B-3C4D-8E5F-60718293A4B5\nPath:             /System/Library/PrivateFrameworks/SkyLight.framework/Resources/WindowServer\n"
     "Codesigning ID:   com.apple.WindowServer\nShared Cache:     31374756-1A2B-34E8-A34F-60718293A4B5 slid base address 0x7ff813663000, slide 0x13663000"),
    ("files that a metal driver loaded", "WindowServer/NVMTLDriver: NVMTL: NVMTLDevice +load in pid 376 (static class, image-owned) image 5C0E21D4-1A2B-3C4D-8E5F-60718293A4B5 /Library/GPUBundles/NVMTLDriver.bundle/Contents/MacOS/NVMTLDriver\n21:35:29.093 Df mtlprobe[2006:3250] (NVMTLDriver) NVMTL: translate: opened D7C517D1-1A2B-3C4D-8E5F-60718293A4B5 /Library/GPUBundles/NVMTLDriver.bundle/Contents/MacOS/libtranslator.dylib"),
    ("kexts that kmutil loads", "flags [0, 1, 4, 8, 9, 14], org.watchthelight.XeGfx v0.0.38 (8F5FFF67-1A2B-3C4D-8E5F-60718293A4B5) in executable kext bundle org.watchthelight.XeGfx"),
    ("a disk without an id", "Pci(0x0,0x0)/NVMe(0x1,00-00-00-00-00-00-00-00)/HD(1,MBR,0x00000000,0x800,0x1000000)\nNVMe(0x1,AA)\neui64   : 0000000000000000\nnguid   : 00000000000000000000000000000000"),
    ("a serial number that every card of a kind has", "Capabilities: [160 v1] Device Serial Number 01-00-00-00-68-4c-e0-00"),
    ("ids that windows makes up", "USB\\VID_048D&PID_C615\\5&2A6B0A2C&0&3\nUSB\\ROOT_HUB30\\4&1A2B3C4D&0&0\nPCI\\VEN_8086&DEV_7D67&SUBSYS_3E3817AA&REV_06\\3&11583659&0&10\nSCSI\\DISK&VEN_NVME&PROD_WD_PC_SN7100S\\4&2F5B1A2C&0&000000"),
    ("the build record of boot.efi", 'OC: LD] <"BUILD-INFO[395]:{"DisplayName":"boot.efi","DisplayVersion":"583~5931","RecordUuid":"D1DE4B66-5BF7-4B53-93C8-522B3ED40637","BuildTime":"2026-08-18T20:06:40-0700"'),
    ("protocols that boot.efi asks for", "AAPL: #[EB.OPT.RKS|!] Err(0xE) <- BS.LocP EDB4A040-6D8A-11EC-8FAD-3E22FB93ADCF\nAAPL: #[EB.FS.AGSVH|!] Err(0xE) <- BS.LocHB 59D76AE4-37E3-55A7-B460-EF13D46E6020"),
    ("types in a device path", "OCDI: Built DMG DP: VenHw(957932CC-7E8E-433B-8F41-D391EA3C10F8,00000000)/MemoryMapped(0xA,0x180029000,0x18002A000)/DMG_0000000034B59E5E.dmg/VenMsg(004B07E8-0B9C-427E-B0D4-A466E6E57A62,5E9EB53400000000)"),
    ("types of plug-ins", '"IOCFPlugInTypes" = {"F4545CE5-BF5B-11D6-A4BB-0003933E3E3E"="IOHIDFamily.kext/Contents/PlugIns/IOHIDLib.plugin","40A57A4E-26A0-11D8-9295-000A958A2C78"="IOHIDFamily.kext/Contents/PlugIns/IOHIDLib.plugin"}'),
    ("dns-sd meta queries", "db._dns-sd._udp.local and lb._dns-sd._udp.local and _services._dns-sd._udp.local"),
    ("whoami in a sentence", "run whoami to see your user\nwhoami: command not found\nthen whoami\nanswers"),
    ("efi and device paths with two backslashes", "\\\\EFI\\BOOT\\BOOTx64.efi\n\\\\efi\\OC\n\\\\wsl$\\Ubuntu\\home\n\\\\.\\PhysicalDrive0\n\\\\?\\C:\\x\n\\\\localhost\\c$"),
    ("a vendor heading with a possessive", "    Apple's Bluetooth Stack:\n    Intel's Thunderbolt Controller:\n  NVIDIA's Driver:  \n"),
    ("versions after a word", "FW 1.2.3.4 build\nmacOS 15.6.1.2\nFirmware: 4.19.201.50\ndriver=1.2.3.4\nlibFoo.1.2.3.4.dylib\nOCABC: Matching 1.0.9.4 gcc\nrev 1.2.3.4 release 1.2.3.4 kext 1.2.3.4"),
    ("a version in a plist key", "<key>CFBundleShortVersionString</key><string>1.0.0.2</string>"),
    ("a number with five parts", "1.2.3.4.5\n12.34.56.78.90"),
    ("public addresses", "Contact support@apple.com or security@kernel.org, info@mediatek.com for help"),
    ("loopback and local names", "fe80::1%lo0 prefixlen 64\n::1 ff02::fb"),
    ("build machine home", "/home/runner/work/x/x and /home/vagrant/y"),
    ("six single digits", "1:2:3:4:5:6"),
    ("possessives in prose", "OpenCore's Booter loads Apple's kernel\nName: Apple Inc.\nProduct: MacBookPro16,1"),
    ("a machine name that is a model", '{"machine_name":"MacBook Pro","_name":"hardware_overview"}'),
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
    ("a wrapped sentence with 'in' and a folder", "the old plugin was put\nup in /Library/XeGfx/backup-20261024.\nEverything\nis in ~/src and\nstored in /var/log\n"),
    ("generic account names", "/Users/USER/Desktop and the mac user opened Users & Groups"),
    ("addresses in a panic", "0xffffffa0a45e6012 : 0xffffff8001c0a45e"),
    ("a count under the name of a kind", '"replaced": {"MAC": 4, "SSID": 12, "HOST": 3}'),
    ("a message id in a list archive", "see https://lore.kernel.org/intel-xe/20261020101112.123-1-jane@example.org/ and"),
    ("tokens with something behind them", "Darwin HOST-1115.local 24.6.0 Darwin Kernel Version 24.6.0\nSSID: SSID-1), BSSID=MAC-4)\n"
                                          "roamed from BSSID SSID-1) on channel 6"),
    ("short hex under a secret's name", "PSK = 0x1234\npsk: 1"), ("secret placeholders", "x-api-key: <redacted>\ntoken: null\ntoken: <private>\npassword: ****"),
    ("words that contain a secret's name", "tokens=12345678\nthe token is wrong\nsetToken:forNetwork:\nUSB token: 123"),
    ("a password setting", "lock screen password = Never, FileVault off\nrequire password: immediately.\nPassword: Required;\npassword = (disabled)"),
    ("doubled backslashes in an EFI path", '<"\\\\System\\\\Library\\\\CoreServices\\\\com.apple.Boot.plist">'),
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
    ("curl split over lines", "curl \\\n  -u jane:hunter2xx https://example.org/x"), ("curl split twice", "curl -s \\\n  -H 'a: b' \\\n  --user jane:hunter2xx https://example.org"),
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
          "words": "word ", "curl": "curl -x ", "login": "login a ", "machine": "machine a ", "authorization": "authorization: ", "token": "token=", "equals": "a=", "colon space": ": ", "paths": "/Users/a ", "versions": "1.2.3.4 ", "uuid": "0-", "scan": "a b ",
          "disks": "by-id/ata-a_", "disk name": "a_1", "usb ids": "USB\\a&b", "eui": "eui: 00 ", "path nodes": "NVMe(0x1,00-", "nvme": "\n/dev/nvme0n1 ",
          "plug-ins": '"IOCFPlugInTypes" = {"0-'}


def seconds(work, limit):
    """how long work() takes; above the limit the best of four runs, so that a busy machine is not taken for a slow pattern"""
    best = None
    for _ in range(4):
        t0 = time.perf_counter()
        work()
        took = time.perf_counter() - t0
        best = took if best is None else min(best, took)
        if best <= limit or best > 20 * limit:
            break
    return best


def slow(limit):
    """(pattern, input) pairs that take longer than limit seconds over SIZE characters. A hundredth and a tenth of the text go first: a
    pattern that is quadratic on them would need far too long on the full text, and is reported without it."""
    found = []
    for name, regex in patterns():
        for what, unit in STRESS.items():
            for size, allowed in ((SIZE // 50, 0.03), (SIZE // 10, limit / 20), (SIZE, limit)):
                text = (unit * (size // len(unit) + 1))[:size]
                for variant in (text, "x" + text + "!", text + "\n" + text[:1000]):
                    took = seconds(lambda r=regex, v=variant: collections.deque(r.finditer(v), 0), allowed)
                    if took > allowed:
                        found.append(f"{name} on {what}: {took:.2f} s for {size} characters")
                        break
                else:
                    continue
                break
    return found


KEY_WORDS = ["serial number", "SerialNumber", "IdentifyingNumber", "SSN", "MLB", "board-id", "ROM", "IOPlatformUUID", "hardware uuid", "UUID",
             "SSID", "Network Name", "Current Network", "BSSID", "IOMACAddress", "IOEthernetAddress", "bd_addr", "Hostname", "ComputerName",
             "LocalHostName", "Name", "Product Name", "kUSBProductString", "device_name", "user name", "RealName", "Apple ID", "provisioning_udid"]
SEPARATORS = [": ", " = ", "=", "\t", "\" = ", "\":", " . . . : "]
# a value of the wrong type: a number, a bracket, a quote, nothing, a placeholder
WRONG = ["12,", "5; ", "<", '"', "", "(null) ", "0 ", "{ ", "x=1,", "-1 "]


def key_shapes(limit):
    """a line of 100 KB made of repeats of key + separator + wrong value, for every key and every pattern that reads keys"""
    found, size = [], 100_000
    regexes = [(f"FIELDS[{i}]", r) for i, (_, r) in enumerate(R.FIELDS)] + [(f"PLISTS[{i}]", r) for i, (_, r) in enumerate(R.PLISTS)]
    regexes += [(f"NAMES[{i}]", r) for i, (r, _) in enumerate(R.NAMES)]
    for n, word in enumerate(KEY_WORDS):
        for j in range(6):
            quote = ['"', "", "<key>", "'"][j % 4]
            unit = quote + word + (quote if quote not in ("<key>", "") else "") + SEPARATORS[(n + j) % len(SEPARATORS)] + WRONG[(n + 3 * j) % len(WRONG)]
            if quote == "<key>":
                unit = "<key>" + word + "</key><string>" + WRONG[(n + j) % len(WRONG)]
            line = (unit * (size // len(unit) + 1))[:size]
            for name, regex in regexes:
                took = seconds(lambda r=regex, v=line: collections.deque(r.finditer(v), 0), limit)
                if took > limit:
                    found.append(f"{name} on {unit!r} repeated: {took:.2f} s")
            if j % 3:
                continue
            took = seconds(lambda v=line: leftovers(redact(v, "jane/box", {})[0]), 6)
            if took > 6:
                found.append(f"redact and gate on {unit!r} repeated: {took:.1f} s")
    return sorted(set(found))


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
    for text, name in (("see `/Users/jdoe77`) or /Users/jdoe77, docs/x and C:\\Users\\jdoe77.", "jdoe77"), ("/Users/Jane Doe/x, /Users/Jane Doe (Work)/y", None)):
        if want in "learned home names":
            mapping = {}
            redact(text, "jane/box", mapping)
            got = set(mapping["machines"]["jane/box"].get("USER", {}))
            result("learned", text, [f"{got}"] if got != ({name} if name else {"Jane Doe", "Jane Doe (Work)"}) else [])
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
    # a big log is read window by window (only around the words a rule needs): the same result as reading it whole
    R.WINDOW_MIN = 0
    try:
        for name, text, _gone, _stay in HIDE:
            if want in "window " + name:
                for pad in ("", "\n" * 5 + "plain line\n" * 40):
                    mixed = pad + text + "\n" + pad + text.replace("\n", "\n\n") + pad
                    whole = redact(mixed, "jane/box", {})[0]
                    R.WINDOW_MIN, saved = 10 ** 9, R.WINDOW_MIN
                    plain = redact(mixed, "jane/box", {})[0]
                    R.WINDOW_MIN = saved
                    gate_whole = leftovers(mixed.replace("jdoe77", "jdoe78"))
                    R.WINDOW_MIN, saved = 10 ** 9, R.WINDOW_MIN
                    gate_plain = leftovers(mixed.replace("jdoe77", "jdoe78"))
                    R.WINDOW_MIN = saved
                    if gate_whole != gate_plain:
                        result("window", name, ["the gate differs from reading the text whole", repr(gate_whole), repr(gate_plain)])
                        break
                    if whole != plain:
                        result("window", name, ["differs from reading the text whole", repr(whole[:200]), repr(plain[:200])])
                        break
                else:
                    result("window", name, [])
    finally:
        R.WINDOW_MIN = 20_000
    R.WINDOW_MIN = 0
    try:
        for name, text in REFUSE:
            if want in "window " + name:
                a = leftovers("plain line\n" * 30 + text + "\n" + "plain line\n" * 30)
                R.WINDOW_MIN = 10 ** 9
                b = leftovers("plain line\n" * 30 + text + "\n" + "plain line\n" * 30)
                R.WINDOW_MIN = 0
                result("window", "gate " + name, [] if a == b and a else [f"windowed {a}, whole {b}"])
    finally:
        R.WINDOW_MIN = 20_000
    # review 2, N3: a map that holds junk (words, numbers, short serials) must not turn ordinary text into tokens
    junk_words = ["legion", "legion-5", "15iax10", "github", "master", "main", "boot", "debug", "kext", "tahoe", "nvram", "acpi", "opencore", "thinkpad",
                  "bios", "efi", "driver", "kernel", "hackintosh", "nvgfx", "xegfx", "wtl", "research", "2026", "2026-12-22", "1401", "5070", "0000", "com", "bash",
                  "intel", "apple", "wifi", "nvidia", "lenovo", "admin", "test", "state"]
    junk_serials = ["HACKINTOSH", "INTEL", "APPLE", "WIFI", "NVIDIA", "LENOVO", "ADMIN", "TEST", "BASH", "AB12C", "ABCDEFG", "ABCDEFGH", "12345678", "2026-12-22", "LEGION"]
    junk = {"machines": {"jane/box": {"USER": {w: f"USER-{i}" for i, w in enumerate(junk_words, 1)}, "HOST": {w: f"HOST-{i}" for i, w in enumerate(junk_words, 1)},
                                      "SSID": {w: f"SSID-{i}" for i, w in enumerate(junk_words, 1)}, "SERIAL": {w: f"SERIAL-{i}" for i, w in enumerate(junk_serials, 1)},
                                      "MLB": {"ABCDEFG": "MLB-1", "ABCDEFGH": "MLB-2"}, "EMAIL": {"admin": "EMAIL-1", "test": "EMAIL-2"}}}}
    archive = ("legion github master main boot debug kext tahoe nvram acpi opencore thinkpad bios efi driver kernel hackintosh nvgfx xegfx wtl research\n"
               "2026 2026-12-22 1401 5070 0000 com bash intel apple wifi nvidia lenovo admin test state legion-5 15iax10 HACKINTOSH ABCDEFG ABCDEFGH AB12C 12345678\n"
               "see github.com/watchthelight-labs/NvGfx and kexts of Tahoe, the OpenCore EFI driver, boot-args debug=0x100\n")
    if want in "set junk in a map is not searched for":
        table = junk["machines"]["jane/box"]
        out = R.replace_known(archive, table)
        left = leftovers(archive, junk)
        bad = [f"changed: {a!r} to {b!r}" for a, b in zip(archive.split(), out.split()) if a != b][:4] + ([f"the gate refuses it: {left[:2]}"] if left else [])
        table["USER"]["jdoe77"], table["SERIAL"]["C02ZK1ABCD12"] = "USER-90", "SERIAL-90"
        text = "who is jdoe77 on C02ZK1ABCD12 with c02zk1abcd12\n" + archive
        out = R.replace_known(text, table)
        bad += [f"a real value stays: {out.splitlines()[0]!r}"] if "jdoe77" in out or "C02ZK1ABCD12" in out.upper() else []
        bad += [] if leftovers("jdoe77\n", junk) or leftovers("C02ZK1ABCD12\n", {"machines": {"jane/box": table}}) else ["the gate passes a real value"]
        del table["USER"]["jdoe77"], table["SERIAL"]["C02ZK1ABCD12"]
        result("set", "junk in a map is not searched for, real values are", bad)
        short = {"SSID": {"cafe": "SSID-1"}, "HOST": {"tower": "HOST-1"}, "USER": {"jane": "USER-1"}}
        text = "joined cafe (ch 6) ok\nknown network cafe, channel 6\nssh jane@tower\nmount //jane@tower/share\njane  console\nnetwork \"cafe\" selected\n"
        out = R.replace_known(text + "decaffeinate towers janes cafeteria\n", short)
        result("set", "short plain names of the map are found in free text, as whole words",
               [f"still there: {w}" for w in ("cafe", "tower", "jane") if re.search(rf"\b{w}\b", out)] + ([] if "decaffeinate towers janes cafeteria" in out else ["part of a word was replaced"]))
        for kind, value, want_ok in (("USER", "ab", False), ("USER", "2026", False), ("USER", "1.2.3.4", False), ("USER", "2026-12-22", False), ("USER", "legion", False),
                                     ("USER", "Legion-5", False), ("HOST", "github", False), ("HOST", "admin", False), ("SSID", "cafe", True), ("USER", "jane", True), ("HOST", "tower", True), ("USER", "build", False), ("SSID", "link", False), ("HOST", "state", False), ("SSID", "Cafe5G", True),
                                     ("USER", "jdoe77", True), ("HOST", "Janes-MacBook", True), ("USER", "Hackintosh", False), ("SERIAL", "ABCDEFG", False),
                                     ("SERIAL", "ABCDEFGH", False), ("SERIAL", "C02ZK1AB", True), ("SERIAL", "HACKINTOSH", False), ("MLB", "C02ZK1ABCD", True),
                                     ("MAC", "A4:5E:60:12:34:56", True), ("UUID", "5B1E7C0A-1111-4222-8333-444455556666", True), ("EMAIL", "admin", False),
                                     ("EMAIL", "jane@example.org", True)):
            result("set", f"searchable({kind}, {value})", [] if R.searchable(kind, value) == want_ok else [f"expected {want_ok}"])
        learn = {"machines": {}}
        out = redact("Serial Number: AB12C\nSerial Number: AB12C0\nSerial Number: AB12C0D9\n", "jane/box", learn)[0]
        result("set", "a serial of fewer than 6 characters is not learned", [] if "AB12C\n" in out and "AB12C0\n" not in out and "AB12C0D9" not in out
               and "AB12C" not in learn["machines"]["jane/box"].get("SERIAL", {}) else [repr(out), repr(learn)])
    # review 2, N1 and N4: one network, one token, whether its name is plain, in hex or in raw bytes
    if want in "set hex ssid shares the token":
        text = 'SSID: Doe Net\nknown network (wifi.ssid.446f65204e6574)\nSSID = {length = 7, bytes = 0x446f65204e6574}\nCurrent Wi-Fi Network: Doe Net\n'
        out = redact(text, "jane/box", {})[0]
        tokens = re.findall(r"SSID-\d+", out)
        result("set", "a network name in hex gets the token of the plain name", [] if len(tokens) == 4 and len(set(tokens)) == 1 else [repr(out)])
    # review 2, N5 and N6: a character that changes length when lower-cased, a key whose hint word was missing
    uid40 = "A1B2C3D4E5F60718293A4B5C6D7E8F9012345678"
    for name, head, body in (("turkish capital i before a network name", "\u0130" * 21000, "Current Wi-Fi Network: Doe Family 5G\n"),
                             ("provisioning udid key in a big log", "plain line\n" * 2500, f'"ProvisioningUDID" = "{uid40}"\n"provisioning_UDID":"{uid40.lower()}"\n')):
        if want in "window " + name:
            big = head + "\n" + body + "plain line\n" * 100
            out = redact(big, "jane/box", {})[0]
            bad = [f"still there: {x}" for x in ("Doe Family", uid40, uid40.lower()) if x in out]
            bad += [f"the gate does not see it: {leftovers(big)}"] if not leftovers(big) else []
            result("window", name, bad)
    # ALLOW is a set that a caller may extend; it has to hold in redact(), known_values() and leftovers()
    mine, mac, uid = "02:AA:BB:CC:DD:EE", "02:AA:BB:CC:DD:EF", "5B1E7C0A-1111-4222-8333-444455556666"
    R.ALLOW.update({mine, uid, "JDOE77"})
    try:
        text = f"BSSID {mine} and {mac}\nvolume uuid {uid}\nuser: JDOE77 jdoe77@box ~ % ls"
        out, _ = redact(text, "jane/box", {})
        bad = [f"still there: {x}" for x in (mac,) if x in out] + [f"changed: {x}" for x in (mine, uid) if x not in out]
        old = {"machines": {"jane/box": {"MAC": {mine: "MAC-1", mac: "MAC-2"}, "UUID": {uid: "UUID-1"}}}}
        bad += ["known_values takes an allowed value from the map"] if any(x in R.known_values(old["machines"]["jane/box"], text)[1] for x in (mine.lower(), uid.lower())) else []
        left = leftovers(f"BSSID {mine}\nvolume uuid {uid}\n", old)
        bad += [f"leftovers refuses allowed values: {left}"] if left else []
        bad += [] if leftovers(f"BSSID {mac}\n", old) else ["leftovers passes a value that is not allowed"]
        result("allow", "a caller may extend ALLOW", bad and bad + [repr(out)])
    finally:
        R.ALLOW.difference_update({mine, uid, "JDOE77"})
    low_mac, low_uid = "02:aa:bb:cc:dd:f0", "5b1e7c0a-2222-4333-8444-555566667777"
    R.ALLOW.update({low_mac, low_uid})
    try:
        text = f"BSSID {low_mac.upper()} and {low_uid.upper()} and {low_uid}\n"
        out, _ = redact(text, "jane/box", {})
        old = {"machines": {"jane/box": {"MAC": {low_mac.upper(): "MAC-1"}, "UUID": {low_uid.upper(): "UUID-1"}}}}
        bad = [] if out == text else [f"redact changed an allowed value written in lower case: {out!r}"]
        bad += ["known_values takes it from the map"] if R.known_values(old["machines"]["jane/box"], text)[0] else []
        bad += [f"leftovers: {leftovers(text, old)}"] if leftovers(text, old) else []
        result("allow", "an entry in lower case works the same as one in upper case", bad)
    finally:
        R.ALLOW.difference_update({low_mac, low_uid})
    # a caller with thousands of public ids (every build id of a release archive) must not make each look-up slower
    ids = {f"{k:08X}-0000-4000-8000-00000000{k % 65536:04X}" for k in range(1, 4001)}

    def cost(times=20000):
        best = 9.0
        for _ in range(3):
            t0 = time.perf_counter()
            for _ in range(times):
                R.is_allowed("AA:BB:CC:DD:EE:01")
            best = min(best, time.perf_counter() - t0)
        return best / times
    few = cost()
    R.ALLOW.update(ids)
    try:
        many = cost()
        bad = [f"{few * 1e6:.2f} us per look-up with the built-in set, {many * 1e6:.2f} us with {len(ids)} ids more"] if many > few * 4 else []
    finally:
        R.ALLOW.difference_update(ids)
    result("speed", "a look-up in ALLOW does not depend on how many ids a caller added", bad)
    # a short text against the values of many machines: the search for the value comes first, the rules for it only after a hit
    table = {"MAC": {f"02:{k >> 8:02X}:{k & 255:02X}:11:22:33": f"MAC-{k}" for k in range(1, 1501)}, "HOST": {f"box-of-{k}x": f"HOST-{k}" for k in range(1, 501)}}
    t0 = time.perf_counter()
    for k in range(300):
        R.known_values(table, f"wifi: join again after a deauth, attempt {k}")
    took = time.perf_counter() - t0
    result("speed", "300 short texts against a map of 2000 values", [f"{took:.2f} s, 1 s allowed"] if took > 1 else [])
    link = "7f0e5c1a-2b3d-4e5f-8a9b-0c1d2e3f4a5b"
    old = {"machines": {"jane/box": {"UUID": {link.upper(): "UUID-1"}}}}
    for name, text, public in (
            ("assets", f"see https://github.com/user-attachments/assets/{link} here", True),
            ("files", f"https://github.com/user-attachments/files/123456/{link}", True),
            ("githubusercontent", f"![x](https://private-user-images.githubusercontent.com/1/2/{link}.png?jwt=a.b.c)", True),
            ("plain uuid", f"Volume UUID: {link}", False),
            ("other site", f"https://example.org/assets/{link}", False),
            ("a word before it", f"the assets {link}", False),
            ("a github name in the path of another site", f"https://evil.example/githubusercontent.com/{link}", False),
            ("user-attachments in the path of another site", f"https://evil.example/github.com/user-attachments/assets/{link}", False),
            ("a subdomain of githubusercontent", f"https://user-images.githubusercontent.com/{link}", True),
            ("a look-alike domain", f"https://notgithubusercontent.com/{link}", False)):
        if want in "link " + name:
            out = redact(text, "jane/box", {})[0]
            fixed = R.replace_known(text, old["machines"]["jane/box"])
            gate = leftovers(text, old)
            bad = []
            if public:
                bad += ["redact() changed a public file link"] if link not in out else []
                bad += ["replace_known() changed a public file link"] if link not in fixed else []
                bad += [f"leftovers refuses a public file link: {gate}"] if gate else []
            else:
                bad += ["redact() kept a private uuid"] if link in out.lower() else []
                bad += ["replace_known() kept a private uuid"] if link in fixed.lower() else []
                bad += ["leftovers passes a private uuid"] if not gate else []
            result("link", name, bad and bad + [repr(out)])
    if want in "pattern speed":
        bad = slow(1.5)
        result("speed", "no pattern is slow on 200,000 characters of anything", bad)
        result("speed", "no key pattern is slow on 100 KB of key, separator and a value of the wrong type", key_shapes(1.0))
        t0 = time.time()
        redact('"SSID": 12,' * 9000, "jane/box", {})
        result("speed", "a line of 100 KB of quoted SSID keys with numbers", [f"{time.time() - t0:.1f} s"] if time.time() - t0 > 1 else [])
        for what, unit in (("blank lines", "\n"), ("dots", "1."), ("hex dashes", "ab-"), ("blank lines with spaces", "\n" + " " * 100)):
            t0 = time.time()
            leftovers(redact(unit * (SIZE // len(unit)), "jane/box", {})[0])
            result("speed", f"redact and gate on {what}", [f"{time.time() - t0:.1f} s"] if time.time() - t0 > 6 else [])
    print(f"{n - len(fails)} of {n} cases pass")
    print("FAIL" if fails else "PASS")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
