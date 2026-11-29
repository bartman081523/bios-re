#!/usr/bin/env python3
"""Align shadow RAM against the flash chip, to learn what the firmware unpacks.

WHY THIS MATTERS
================
The chip payload at 0x04000-0x5FFFF has entropy ~8.0, i.e. it is compressed, and
neither decodeM3 (0.14-0.21 printable = noise) nor phnxdeco's module table fits
this TrustedCore build. Fighting the compressor may be unnecessary: the machine
has already done it. If I can align the shadow copy to the chip, I learn the
compression ratio and, more importantly, whether the setup module is present in
the resident image at all.

METHOD
======
Find the longest common substring between the chip dump and the F0000 shadow by
anchoring on distinctive long strings, then measure the offset shift. Then test
whether the shadow is a *prefix expansion* of the compressed region (evidence of
whole-image decompression) or only the resident core (evidence that most modules
are loaded on demand, hence not visible in RAM).

Report facts; do not conclude a decoding scheme from a partial match.
"""
import sys

chip_path = sys.argv[1]
shadow_paths = sys.argv[2:]

chip = open(chip_path, "rb").read()
print("chip: %s (%d bytes)" % (chip_path, len(chip)))

ANCHORS = [
    b"Phoenix TrustedCore(tm) NB",
    b"Copyright 1985-2005 Phoenix Technologies Ltd.",
    b"All Rights Reserved",
    b"Notebook        ",
    b"E5010         ",
    b"Press any key to continue Boot.",
    b"Bootable Add-in Cards",
    b"DREVO X1 SSD-(S1)",
]

for sp in shadow_paths:
    sh = open(sp, "rb").read()
    print()
    print("=== %s (%d bytes) ===" % (sp, len(sh)))
    for a in ANCHORS:
        ci = chip.find(a)
        si = sh.find(a)
        if ci >= 0 and si >= 0:
            print("  %-45s chip 0x%05x  shadow 0x%05x  delta %+d"
                  % (a.decode(errors="replace")[:45], ci, si, si - ci))
        elif ci >= 0:
            print("  %-45s chip 0x%05x  shadow absent" % (a.decode(errors="replace")[:45], ci))
        elif si >= 0:
            print("  %-45s chip absent   shadow 0x%05x" % (a.decode(errors="replace")[:45], si))

    # How much of the shadow appears verbatim in the chip at all? Sample 32-byte
    # blocks every 4 KiB and test membership.
    total = 0
    found = 0
    for off in range(0, len(sh) - 32, 4096):
        probe = sh[off:off + 32]
        if probe.count(0) > 24:
            continue  # skip zero padding, it matches everything
        total += 1
        if probe in chip:
            found += 1
    if total:
        print("  sampled 32-byte blocks present in chip: %d of %d (%.0f%%)"
              % (found, total, 100.0 * found / total))

    # Entropy profile: is the shadow compressed like the chip, or plain?
    import collections, math
    for i in range(0, len(sh), 16384):
        blk = sh[i:i + 16384]
        if not blk:
            continue
        c = collections.Counter(blk)
        ent = -sum((v / len(blk)) * math.log2(v / len(blk)) for v in c.values())
        pr = sum(1 for b in blk if 32 <= b < 127) / len(blk)
        print("    0x%05x-0x%05x entropy %5.2f printable %.3f"
              % (i, i + len(blk) - 1, ent, pr))
