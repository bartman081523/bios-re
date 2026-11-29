#!/usr/bin/env python3
"""Parse the Phoenix BCP module directory of the e5010 firmware.

FORMAT DERIVED FROM THE IMAGE (not from documentation)
======================================================
phnxdeco reports "PhoenixBIOS hook found at 7741D" and "BCP Modules: 34", but its
module map comes out empty, so its PHNXID assumptions do not fit this
TrustedCore build. Walking the bytes gives a consistent record format:

    Name[6]  Flags[2]  Len[2]   ... payload ...

with Len = TOTAL record length including those 10 header bytes. Verified by
chaining, every step landing exactly on the next module name:

    0x77427 BCPSCN len=11 -> 0x77432 BCPFWS
    0x77432 BCPFWS len=14 -> 0x77440 BCPMB3
    0x77440 BCPMB3 len=14 -> 0x7744e BCPOST
    0x7744e BCPOST len=64 -> 0x7748e BCPFDD
    0x7748e BCPFDD len=19 -> 0x774a1 BCPSYS   (= "System Information at")

So the directory is self-consistent with the kernel's own reported anchor.

What this is for: finding the module that holds the setup menus, because a BIOS
"setting" only exists if some module defines it as a question with a value.
"""
import sys
import struct

path = sys.argv[1]
d = open(path, "rb").read()

HOOK = 0x7741D
print("image      : %s (%d bytes)" % (path, len(d)))
print("phoenix hook: 0x%05x  sig=%r" % (HOOK, d[HOOK:HOOK + 10]))

# Directory starts right after the 10-byte "BCPSEGMENT" signature.
pos = HOOK + 10
mods = []
while pos + 10 <= len(d):
    name = d[pos:pos + 6]
    if not all(0x20 <= c < 0x7F for c in name):
        break
    if not name.startswith(b"BCP"):
        break
    flags, length = struct.unpack_from("<HH", d, pos + 6)
    if length < 10 or length > 0x4000:
        break
    payload = d[pos + 10:pos + length]
    mods.append((pos, name.decode("ascii"), flags, length, payload))
    pos += length

print()
print("%-8s %-9s %-7s %-6s %s" % ("offset", "name", "flags", "len", "payload head"))
print("-" * 78)
for off, name, flags, length, payload in mods:
    print("0x%05x %-9s 0x%04x  %-6d %s" % (off, name, flags, length, payload[:8].hex()))
print("-" * 78)
print("%d modules parsed, directory ends at 0x%05x" % (len(mods), pos))

print()
print("=== what sits after the directory ===")
print("  next 32 bytes at 0x%05x: %s" % (pos, d[pos:pos + 32].hex()))

print()
print("=== modules whose names suggest setup / configuration ===")
INTEREST = ("SCN", "SYS", "CMP", "NVS", "MCF", "MSF", "MST", "MCT", "MNT",
            "KBF", "MOU", "OEM", "DMI", "PCI", "CPU", "ACP", "FFV", "P6")
for off, name, flags, length, payload in mods:
    tag = name[3:]
    if tag in INTEREST:
        print("  0x%05x %-8s len=%-4d flags=0x%04x" % (off, name, length, flags))
