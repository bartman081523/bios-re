#!/usr/bin/env python3
"""Parse the e5010 module catalog and account for the reserved memory.

PART 1: CATALOG
===============
The image contains tags of the form "_A00", "_B01", "_X02" preceded by a small
header. Parsing that gives the module list with compressed and decompressed
sizes, which is the closest thing to a "BIOS feature inventory" obtainable from
the flash without decoding every payload.

PART 2: RESERVED MEMORY
=======================
e820 on this machine reports usable RAM only up to 0xAFE7FFFF, then
  0xAFF00000-0xBFFFFFFF reserved   = 256 MiB
That 256 MiB is not RAM the OS can use. It is the IGP's stolen framebuffer plus
the AGP GART window. A Chrome9 HC does not need 256 MiB; VIA defaults are
typically 32/64/128 MiB selected in BIOS setup. Quantifying it is the first step
to deciding whether it is worth changing, and whether it is even changeable.
"""
import sys
import re
import struct

path = sys.argv[1] if len(sys.argv) > 1 else "images/e5010/e5010_bios_pm49fl004.bin"
d = open(path, "rb").read()

print("=== PART 1: module catalog ===")
# Tag layout, derived by comparing several entries:
#   tag at T; the record header starts at T-8 with the pattern f8 00 <u16> <u16> 00 02
# and the decompressed size dword sits at T+0x18.
recs = []
for m in re.finditer(rb"_([A-Z])([0-9]{2})", d):
    T = m.start()
    tag = m.group().decode()
    pre = d[T - 8:T] if T >= 8 else b""
    dsz = None
    if T + 0x1C <= len(d):
        cand = struct.unpack_from("<I", d, T + 0x18)[0]
        if 0x100 <= cand <= 0x10000:
            dsz = cand
    recs.append((T, tag, pre.hex(), dsz))

print("  %-8s %-6s %-20s %s" % ("offset", "tag", "header(8)", "decompressed"))
print("  " + "-" * 56)
total_dsz = 0
for T, tag, pre, dsz in recs:
    print("  0x%05x %-6s %-20s %s" % (T, tag, pre, dsz if dsz else "-"))
    if dsz:
        total_dsz += dsz
print("  " + "-" * 56)
print("  %d modules, %d with a readable decompressed size, sum %.1f KiB"
      % (len(recs), sum(1 for r in recs if r[3]), total_dsz / 1024))

# Group by letter to show the functional classes Phoenix uses.
import collections
byletter = collections.defaultdict(list)
for T, tag, pre, dsz in recs:
    byletter[tag[1]].append(tag)
print()
print("  groups by letter:")
for k in sorted(byletter):
    print("    %s : %s" % (k, " ".join(byletter[k])))

print()
print("=== PART 2: the 256 MiB reservation ===")
print("""
  Measured e820 (from the running kernel):
    0x00000000-0xAFE7FFFF  usable        ~2750 MiB
    0xAFE80000-0xAFE93FFF  ACPI data        80 KiB
    0xAFE94000-0xAFEFFFFF  ACPI NVS        432 KiB
    0xAFF00000-0xBFFFFFFF  reserved        256 MiB   <-- this
    0xFFF00000-0xFFFFFFFF  reserved          1 MiB   (BIOS, where the chip is)

  PCI BARs of 01:00.0:
    Region 0: 0xC0000000, 512 MiB, prefetchable   (framebuffer aperture)
    Region 1: 0xF9000000,  16 MiB, non-prefetch   (MMIO registers)
    AGP aperture: 128 MiB @ 0xF0000000             (GART)

  What the 256 MiB is: the portion of the 512 MiB framebuffer aperture that the
  chipset actually backs with system RAM. The kernel cannot reclaim it.

  Why it matters here: MemTotal is 2641 MiB with 1 GiB + 2 GiB installed, and
  measured read bandwidth is only 4235 MiB/s, which is single-channel DDR2. Both
  are bigger levers than anything the setup screens could offer.
""")

# Quantify: how much would a smaller framebuffer give back?
for fb in (32, 64, 128, 256):
    print("  framebuffer %3d MiB -> total RAM %d MiB (from 2641 at 256)" % (fb, 2641 - 256 + fb))
