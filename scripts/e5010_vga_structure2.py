#!/usr/bin/env python3
"""Deeper structural analysis: find the VGA mode tables and the real code regions.

WHY THE FIRST PASS WAS SHALLOW
==============================
The earlier call-graph walk stopped at the first `ret`, so it found 11 entries and
claimed 0 bytes of free space. Both are artefacts:
  - a `ret` ends one path but not one function; scanning must continue linearly
  - "free space" measured as long 0xFF runs misses that a BIOS ROM is packed
    solid, and that a patch would have to *displace* something rather than use
    a hole

This pass measures what is actually there:
  1. entropy and code-likeness per 2 KiB block, to separate code from tables
  2. the VESA mode table, which is the structured list an upgrade would touch
  3. the ROM's own table pointers, followed
"""
import struct
import sys
import collections
import math

path = sys.argv[1] if len(sys.argv) > 1 else "images/e5010/e5010_vga_bios_62k5.bin"
d = open(path, "rb").read()
n = len(d)

print("=== 1. block map: entropy and code-likeness per 2 KiB ===")
print("  %-13s %-7s %-7s %-6s %s" % ("range", "entropy", "print", "uniq", "guess"))
blocks = []
for i in range(0, n, 2048):
    blk = d[i:i + 2048]
    if not blk:
        continue
    c = collections.Counter(blk)
    ent = -sum((v / len(blk)) * math.log2(v / len(blk)) for v in c.values())
    pr = sum(1 for b in blk if 32 <= b < 127) / len(blk)
    # x86-16 code has many short instructions: look for common prologue/epilogue bytes
    codeish = sum(blk.count(x) for x in (0xE8, 0xE9, 0xEB, 0xC3, 0x50, 0x58,
                                         0x8B, 0x89, 0xCD, 0x1E, 0x1F)) / len(blk)
    guess = ""
    if ent > 7.9:
        guess = "high entropy (data/compressed)"
    elif pr > 0.45:
        guess = "text/strings"
    elif codeish > 0.10:
        guess = "code"
    elif ent < 5.0:
        guess = "sparse table"
    blocks.append((i, ent, pr, codeish, guess))
    print("  0x%05x-0x%05x %-7.2f %-7.3f %-6d %s"
          % (i, i + len(blk) - 1, ent, pr, len(c), guess))

print()
print("=== 2. VESA mode list (the structured table an upgrade would extend) ===")
# A VBE mode list is a word array ending in 0xFFFF, containing 0x0100..0x01FF.
cands = []
for i in range(0, n - 4, 2):
    j = i
    modes = []
    while j + 2 <= n:
        v = struct.unpack_from("<H", d, j)[0]
        if v == 0xFFFF:
            break
        if 0x0100 <= v <= 0x01FF:
            modes.append(v)
            j += 2
        else:
            break
    if len(modes) >= 6:
        cands.append((i, len(modes), modes))
    # skip ahead to avoid reporting every offset inside the same list
    if cands and i - cands[-1][0] < 2 * cands[-1][1]:
        continue

# de-duplicate by start offset
seen = set()
uniq = []
for off, cnt, modes in cands:
    if off in seen:
        continue
    seen.add(off)
    uniq.append((off, cnt, modes))
print("  %d candidate VBE mode lists" % len(uniq))
for off, cnt, modes in uniq[:8]:
    print("  0x%05x  %d modes: %s%s"
          % (off, cnt, " ".join("%04x" % m for m in modes[:14]),
             " ..." if cnt > 14 else ""))

print()
print("=== 3. VGA text-mode parameter tables (offset 0x40 pointer chain) ===")
# The IVT-independent pointer at 0x40 gives the video parameter table.
ptr = struct.unpack_from("<H", d, 0x40)[0]
seg = struct.unpack_from("<H", d, 0x42)[0]
print("  video params: offset 0x%04x segment 0x%04x" % (ptr, seg))
print("  flags at 0x46: %s" % d[0x46:0x4A].hex(" "))

print()
print("=== 4. how much of the ROM is reachable code? ===")
# Linear sweep for call/jmp targets anywhere, then mark which 2 KiB blocks contain
# at least one target. That is a lower bound on "this block holds code".
targets = set()
i = 0
while i < n - 3:
    b = d[i]
    if b in (0xE8, 0xE9):
        rel = struct.unpack_from("<h", d, i + 1)[0]
        t = i + 3 + rel
        if 0x20 <= t < n:
            targets.add(t)
    elif b == 0xEB:
        rel = struct.unpack_from("<b", d, i + 1)[0]
        t = i + 2 + rel
        if 0x20 <= t < n:
            targets.add(t)
    i += 1
print("  %d distinct control-transfer targets" % len(targets))
hit = set(t // 2048 for t in targets)
print("  %d of %d 2 KiB blocks contain a target (%.0f%%)"
      % (len(hit), (n + 2047) // 2048, 100.0 * len(hit) / ((n + 2047) // 2048)))

print()
print("=== 5. does the ROM contain its own size for a later patch? ===")
print("  declared blocks 0x%02x = %d bytes; file is %d bytes (%s)"
      % (d[2], d[2] * 512, n, "consistent" if d[2] * 512 == n else "MISMATCH"))
