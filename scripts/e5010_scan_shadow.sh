#!/bin/bash
# scan_shadow_for_setup.sh - run with sudo on e5010, dev entry (iomem=relaxed).
#
# IDEA
# ====
# The flash payload is compressed (entropy 8.0 in 0x10000-0x5FFFF) and neither
# M3 nor phnxdeco's module table fits this TrustedCore build. But the machine has
# ALREADY decompressed the BIOS into shadow RAM during POST. If the setup module
# lives there, its strings are readable without decoding anything.
#
# So rather than fight the compressor, read the memory the firmware built.
#
# Windows of interest:
#   0xA0000-0xBFFFF  legacy graphics/text buffer (unlikely, but cheap)
#   0xE0000-0xEFFFF  extended system BIOS shadow, where TrustedCore often unpacks
#   0xF0000-0xFFFFF  system BIOS shadow (already known to have shifted strings)
#
# Also reads the E0000 window separately because the earlier dump showed the
# firmware strings shifted by 0x6F100 relative to the chip, which suggests a
# relocated copy.
set -u
OUT=/root/e5010-shadow-$(date +%Y%m%d-%H%M%S)
mkdir -p "$OUT"
echo "out: $OUT"

python3 - "$OUT" <<'PY'
import mmap, os, sys, re
out = sys.argv[1]

KEYWORDS = [
    b"Frame Buffer", b"UMA", b"DVMT", b"Aperture", b"AGP", b"Shared",
    b"Video Memory", b"SidePort", b"Graphics",
    b"SpeedStep", b"Speed Step", b"Thermal", b"Throttl", b"Fan",
    b"Boot", b"Password", b"Legacy", b"USB",
    b"HyperTransport", b"Hyper Transport", b"Memory Clock", b"DRAM",
    b"CAS", b"Spread Spectrum", b"Power", b"Resume", b"Wake",
    b"Setup", b"Advanced", b"Main", b"Security", b"Exit",
    b"Enabled", b"Disabled", b"Auto", b"Default",
]

regions = [
    ("A0000_128k", 0xA0000, 0x20000),
    ("C0000_128k", 0xC0000, 0x20000),
    ("E0000_64k",  0xE0000, 0x10000),
    ("F0000_64k",  0xF0000, 0x10000),
]

for name, base, size in regions:
    try:
        fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
        m = mmap.mmap(fd, size, mmap.MAP_SHARED, mmap.PROT_READ, offset=base)
        data = m[:]
        m.close(); os.close(fd)
    except OSError as e:
        print("%s: mmap failed %s" % (name, e))
        continue
    open(os.path.join(out, name + ".bin"), "wb").write(data)
    pr = sum(1 for c in data if 32 <= c < 127) / len(data)
    hits = {}
    for kw in KEYWORDS:
        i = data.find(kw)
        if i >= 0:
            hits[kw.decode()] = base + i
    print("%-12s %s printable=%.3f  keyword hits=%d" % (name, hex(base), pr, len(hits)))
    for k, v in list(hits.items())[:12]:
        print("    %-18s at 0x%05x" % (k, v))
PY

echo
echo "############ readable strings in the E0000 and F0000 windows ############"
for f in "$OUT"/E0000_64k.bin "$OUT"/F0000_64k.bin; do
    [ -f "$f" ] || continue
    echo "--- $(basename "$f") ---"
    python3 - "$f" <<'PY'
import sys, re
d = open(sys.argv[1], "rb").read()
base = 0xE0000 if "E0000" in sys.argv[1] else 0xF0000
pats = [(m.start(), m.group()) for m in re.finditer(rb"[ -~]{8,}", d)]
# Keep only ones that look like menu text, not code noise.
good = [(o, s) for o, s in pats if re.match(rb"^[A-Z][A-Za-z0-9 /(),.\-:&']+$", s)]
print("  %d strings total, %d look like UI text" % (len(pats), len(good)))
for o, s in good[:40]:
    print("    0x%05x  %r" % (base + o, s[:70]))
PY
done

echo
echo "RESULT shadow-scan done in $OUT"
