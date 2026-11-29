#!/usr/bin/env python3
"""Deep analysis of the extracted VIA Chrome9 VGA BIOS.

Goal: answer "can the GPU firmware be taken apart and upgraded" with evidence
about what is actually IN it, not with a general statement about VGA BIOSes.

A VIA Chrome9 VGA BIOS contains:
  - a 55AA option ROM header with a PCIR structure (identity)
  - VBE (VESA BIOS Extension) mode tables, usually ending in 'VBE2'
  - the video BIOS data tables at fixed offsets (VIDEO_PARMS at 0x07..0x0F)
  - possibly DVI/LVDS/TV-out configuration for the VT1623 companion chip
Listing what the strings say is the honest way to see what could be tuned.
"""
import sys
import struct
import re

path = sys.argv[1]
d = open(path, "rb").read()
print("VGA ROM: %s (%d bytes)" % (path, len(d)))

print()
print("=== identity ===")
print("  signature     %s" % d[:2].hex())
print("  size blocks   %d -> %d bytes" % (d[2], d[2] * 512))
ptr = struct.unpack_from("<H", d, 0x18)[0]
vend, dev = struct.unpack_from("<HH", d, ptr + 4)
print("  PCIR          vendor 0x%04x device 0x%04x" % (vend, dev))
print("  class         %s" % d[ptr + 13:ptr + 16].hex())
# VIDEO_PARMS: signature 'IBM COMPATIBLE' style block at 0x1E area
print("  string 0x5E   %r" % d[0x5E:0x70].split(b"\x00")[0])
print("  string 0x6F   %r" % d[0x6F:0x7C].split(b"\x00")[0])

print()
print("=== VBE / VESA presence ===")
for probe in (b"VBE2", b"VESA", b"VBE", b"VBEMode", b"VESAMode"):
    idx = d.find(probe)
    print("  %-8s %s" % (probe.decode(), "0x%05x" % idx if idx >= 0 else "absent"))

print()
print("=== video data tables (standard offsets in a VGA BIOS) ===")
# Offset 0x40 area holds the video parameter table pointer; 0x64/0x65 the
# mode-set tables. Report what is there rather than interpret blindly.
for off in (0x34, 0x38, 0x3C, 0x40, 0x44, 0x48, 0x4C):
    print("  0x%02x: %s" % (off, d[off:off + 8].hex(" ")))

print()
print("=== all printable strings >= 6, filtered for UI/identity relevance ===")
pats = [(m.start(), m.group()) for m in re.finditer(rb"[ -~]{6,}", d)]
print("  total %d strings" % len(pats))
INTEREST = (b"VIA", b"VT", b"BIOS", b"VGA", b"LCD", b"LVDS", b"DVI", b"TV",
            b"Panel", b"Mode", b"Rev", b"Ver", b"Copy", b"Panel", b"Clock",
            b"DDR", b"Memory", b"128", b"64", b"MB")
shown = 0
for off, s in pats:
    if any(k.lower() in s.lower() for k in INTEREST):
        # Reject code noise: require it to start with a letter or space.
        if not re.match(rb"^[A-Za-z ]", s):
            continue
        print("  0x%05x  %r" % (off, s[:72]))
        shown += 1
        if shown >= 45:
            break

print()
print("=== does it reference the VT1623 / panel / LVDS? ===")
for probe in (b"VT1623", b"VT1632", b"VT1631", b"LVDS", b"LVCDS", b"Chrontel",
              b"CH7", b"Panel", b"1024x768", b"1280x800", b"800x600"):
    idx = d.find(probe)
    print("  %-10s %s" % (probe.decode(), "0x%05x" % idx if idx >= 0 else "absent"))

print()
print("=== resolution/mode table scan (common VGA mode signatures) ===")
# 0x99 = VESA mode list terminator convention, 0xFFFF = end of mode table
print("  count of 0xFFFF pairs: %d" % d.count(b"\xff\xff"))
print("  count of 0x0000 pairs: %d" % d.count(b"\x00\x00"))

print()
print("=== build/date strings ===")
for m in re.finditer(rb"\d{2}/\d{2}/\d{2}", d):
    print("  0x%05x  %s" % (m.start(), m.group().decode()))
