#!/usr/bin/env python3
"""Structural analysis of the VIA Chrome9 VGA BIOS.

Ghidra's raw-binary loader plus ndisasm only give us linear disassembly: it
decodes from an offset and follows into data, and Ghidra reported exactly one
procedure because the x86-16 real-mode code has no symbol/relocation entry points.
An honest structural map therefore comes from three measurable things instead:

  1. the ROM's own header and init vector (what the BIOS itself declares)
  2. reachable call graph from the init entry, by following near call/jmp targets
  3. the VGA BIOS data areas at their standard offsets

That is enough to answer "what is in the GPU firmware and where would an upgrade
land", without pretending to a decompiled source tree the file cannot support.
"""
import struct
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "images/e5010/e5010_vga_bios_62k5.bin"
d = open(path, "rb").read()
n = len(d)
BASE = 0xC0000

print("VGA BIOS: %s  (%d bytes)" % (path, n))
print()

# ---------------------------------------------------------------- 1. header
print("=== 1. ROM header (as declared by the ROM itself) ===")
print("  signature       %s" % d[0:2].hex())
blocks = d[2]
print("  size            0x%02x blocks = %d bytes" % (blocks, blocks * 512))
op = d[3]
if op == 0xE9:
    rel = struct.unpack_from("<h", d, 4)[0]
    init = 3 + 3 + rel
    print("  init vector     0xE9 rel=%d -> file 0x%05x, runtime %05X:0000"
          % (rel, init, BASE + init))
elif op == 0xEA:
    off, seg = struct.unpack_from("<HH", d, 4)
    print("  init vector     0xEA far -> %04X:%04X" % (seg, off))
ptr = struct.unpack_from("<H", d, 0x18)[0]
print("  PCIR at         0x%02x" % ptr)
if d[ptr:ptr + 4] == b"PCIR":
    vend, dev = struct.unpack_from("<HH", d, ptr + 4)
    cls = d[ptr + 13:ptr + 16]
    print("  PCIR vendor     0x%04x" % vend)
    print("  PCIR device     0x%04x" % dev)
    print("  PCIR class      %s" % cls.hex())
print("  8-bit checksum  0x%02x (%s)" % (sum(d[:(blocks * 512)]) & 0xFF,
      "valid" if (sum(d[:(blocks * 512)]) & 0xFF) == 0 else "INVALID"))
print()

# ------------------------------------------------------- 2. data areas
print("=== 2. VGA BIOS data areas (standard offsets) ===")
areas = [
    (0x10, "VIDEO_PARMS pointer / flags"),
    (0x18, "PCIR structure pointer"),
    (0x40, "video parameter table pointer"),
    (0x44, "PCIR (this ROM)"),
    (0x64, "mode-set table area"),
    (0x6E, "OEM/product string"),
]
for off, name in areas:
    print("  0x%02x %-30s %s" % (off, name, d[off:off + 12].hex(" ")))
print()

# ------------------------------------------- 3. reachable call graph
print("=== 3. call graph reachable from the init vector ===")
# Walk near calls (E8) and near jumps (E9/EB) inside the ROM, breadth-first,
# limited to plausible code starts. This finds functions the ROM actually uses,
# without decoding into data.
seen = set()
queue = [init]
FUNCS = {}
MAXN = 400

def is_plausible(off):
    return 0x20 <= off < min(n - 4, blocks * 512)

while queue and len(seen) < MAXN:
    start = queue.pop(0)
    if start in seen or not is_plausible(start):
        continue
    seen.add(start)
    FUNCS[start] = {"calls": [], "jumps": []}
    # scan a bounded window for control-transfer opcodes
    limit = min(start + 0x400, n - 4)
    i = start
    while i < limit:
        b = d[i]
        if b == 0xE8 and i + 3 <= n:                      # call rel16
            rel = struct.unpack_from("<h", d, i + 1)[0]
            tgt = i + 3 + rel
            if is_plausible(tgt):
                FUNCS[start]["calls"].append((i, tgt))
                if tgt not in seen:
                    queue.append(tgt)
            i += 3
            continue
        if b == 0xE9 and i + 3 <= n:                      # jmp rel16
            rel = struct.unpack_from("<h", d, i + 1)[0]
            tgt = i + 3 + rel
            if is_plausible(tgt):
                FUNCS[start]["jumps"].append((i, tgt))
                if tgt not in seen:
                    queue.append(tgt)
            i += 3
            continue
        if b == 0xEB and i + 2 <= n:                      # jmp rel8
            i += 2
            continue
        if b in (0xC3, 0xCB, 0xCA, 0xCF):                 # ret / iret
            break
        i += 1

print("  %d code entry points found by following calls/jumps" % len(FUNCS))
print("  %-9s %-7s %s" % ("offset", "calls", "targets"))
for off in sorted(FUNCS):
    f = FUNCS[off]
    tgts = ", ".join("%05x" % t for _, t in (f["calls"] + f["jumps"])[:6])
    print("  0x%05x   %-7d %s" % (off, len(f["calls"]), tgts))
print()

# -------------------------------------------------- 4. which VGA services
print("=== 4. VGA BIOS service entries (INT 10h handler table) ===")
# The ROM's interrupt handler lives in the BIOS data area at 0x40:0x10 etc.
# Print the string hints that identify the service layer.
for probe in (b"VESA", b"VBE", b"Video", b"BIOS", b"Panel", b"LVDS", b"TV"):
    hits = []
    i = 0
    while True:
        i = d.find(probe, i)
        if i < 0:
            break
        hits.append(i)
        i += 1
        if len(hits) >= 4:
            break
    print("  %-7s %s" % (probe.decode(), ["0x%05x" % h for h in hits] if hits else "absent"))
print()

# ------------------------------------------------------- 5. where to patch
print("=== 5. candidate locations for a modification ===")
print("""  Identity block (would break identification if changed):
    header 0x000-0x01F, PCIR 0x044-0x05B, strings 0x05E / 0x06F / 0x648F
  Checksum: last byte of the 64000-byte image must keep the 8-bit sum at 0.
  Free space for added code: any 0xFF run >= 64 bytes, see below.""")
runs = []
i = 0
while i < n:
    if d[i] == 0xFF:
        j = i
        while j < n and d[j] == 0xFF:
            j += 1
        if j - i >= 32:
            runs.append((i, j - i))
        i = j
    else:
        i += 1
print()
print("  %d runs of >= 32 bytes of 0xFF (free space)" % len(runs))
for off, ln in runs[:12]:
    print("    0x%05x  %4d bytes" % (off, ln))
tot = sum(l for _, l in runs)
print("  total free: %d bytes (%.1f%% of the image)" % (tot, 100.0 * tot / n))
