#!/usr/bin/env python3
"""Inventory the decoded Phoenix modules: what functionality each one carries.

Approach: dump the human-readable strings. Phoenix setup menus, error messages
and option labels are all plain text in the resident modules, so the strings ARE
the feature list. Nothing is inferred from a module's letter code, which would be
a guess.

The point is to answer a concrete question: which settings does this BIOS
actually offer, and is any of them worth changing?
"""
import sys
import os
import re
import hashlib

MODDIR = sys.argv[1] if len(sys.argv) > 1 else "scratch/e5010_modules"

# Only strings that look like UI text, not code fragments.
UI = re.compile(rb"^[A-Za-z][A-Za-z0-9 /(),.\-:&'+%\[\]]{4,}$")
NOISE = re.compile(rb"^(ffff|UUUU|6666|\d{5,}|[A-Z]{1,2}\d)")

def strings(d, minlen=5, limit=60):
    out = []
    for m in re.finditer(rb"[ -~]{%d,}" % minlen, d):
        s = m.group()
        if UI.match(s) and not NOISE.match(s):
            out.append((m.start(), s))
            if len(out) >= limit:
                break
    return out

files = sorted(f for f in os.listdir(MODDIR) if f.endswith(".bin"))
print("modules: %d\n" % len(files))

# Categories worth looking for, because they map to changeable settings.
CATS = {
    "VIDEO/IGP":     [b"Frame", b"UMA", b"DVMT", b"Aperture", b"AGP", b"Video", b"Graphic",
                      b"SidePort", b"Share", b"LVDS", b"Panel", b"TV Out", b"CRT", b"DVI"],
    "CPU/POWER":     [b"SpeedStep", b"Thermal", b"Throttl", b"Fan", b"C1E", b"Power",
                      b"Sleep", b"Resume", b"Wake", b"Battery", b"Performance"],
    "MEMORY":        [b"Memory", b"DRAM", b"CAS", b"Clock", b"Channel", b"Timing", b"Frequency"],
    "BOOT":          [b"Boot", b"Order", b"Legacy", b"Quick", b"Quiet", b"F12", b"Bootable"],
    "SECURITY":      [b"Password", b"Security", b"Supervisor", b"Virus", b"Boot Sector"],
    "STORAGE":       [b"SATA", b"IDE", b"AHCI", b"RAID", b"Serial", b"PATA", b"DMA"],
    "ONBOARD IO":    [b"Audio", b"LAN", b"Modem", b"USB", b"Serial Port", b"Parallel", b"PS/2"],
    "SETUP UI":      [b"Setup", b"Advanced", b"Main", b"Exit", b"Default", b"Save", b"Load"],
}

for fn in files:
    path = os.path.join(MODDIR, fn)
    d = open(path, "rb").read()
    tag = fn[:-4]
    pr = sum(1 for c in d if 32 <= c < 127) / len(d) if d else 0
    print("=" * 78)
    print("%s   %d bytes   printable %.3f   sha256 %s"
          % (tag, len(d), pr, hashlib.sha256(d).hexdigest()[:16]))
    hits = {}
    for cat, keys in CATS.items():
        got = []
        for k in keys:
            i = d.lower().find(k.lower())
            if i >= 0:
                got.append(k.decode())
        if got:
            hits[cat] = got
    if hits:
        print("  categories: " + "; ".join("%s: %s" % (c, ",".join(v)) for c, v in hits.items()))
    ss = strings(d, 5, 24)
    if ss:
        print("  strings (%d shown):" % len(ss))
        for off, s in ss:
            print("    0x%05x  %r" % (off, s[:70].decode(errors="replace")))
