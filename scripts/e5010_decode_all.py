#!/usr/bin/env python3
"""Decode every module in the e5010 firmware, including those whose size field
did not parse on the first pass.

HEADER STRUCTURE, DERIVED AND THEN VERIFIED
===========================================
For the module tag "_A00" at offset T the record is:

  T-8:  f8 <b> <comp_size:le16> <type:le16>
  T+0:  tag, 8 bytes ("_A00" + padding)
  T+8:  8 bytes, contentType (0x00ff = code)
  T+16: 8 bytes, module metadata
  T+24: le32 decompressed size
  T+28: LZHUF stream

Verification of that layout, not assumption:
  _A00 comp_size at T-6 = 0x1906 = 6406
      and the payload really spans 0x5D28D..0x5EB93 = 0x1906 bytes
  _A00 decompressed size at T+24 = 0x3F7C = 16252
      and decoding with 16252 produces byte-identical output to
      toolkit/a00_phnx_decoded.bin (sha256 725113ed...)

FINDING THE TRUE SIZE WHEN T+24 IS NOT USABLE
=============================================
Some record types put something else at T+24. Rather than guess, the size is
found by bisection against the decoder itself:

  size > true  -> the stream runs out, the Huffman tables become invalid,
                  the decoder aborts (exit 9)
  size <= true -> decodes cleanly (exit 0)

That predicate is monotonic, so the largest size that still exits 0 is the true
decompressed size. This is a measurement, not an inference.
"""
import os
import re
import struct
import subprocess
import sys

ROM = "images/e5010/e5010_bios_pm49fl004.bin"
DEC = "toolkit/phnx_probe/decode_one"
OUT = "scratch/e5010_modules_all"

d = open(ROM, "rb").read()
os.makedirs(OUT, exist_ok=True)

# --- collect tags, skipping the false positive inside the VGA BIOS payload ---
recs = []
for m in re.finditer(rb"_([A-Z])([0-9]{2})", d):
    T = m.start()
    if T < 8:
        continue
    hdr = d[T - 8:T]
    if hdr[0] != 0xF8:            # every real record starts with f8
        continue
    comp = struct.unpack_from("<H", d, T - 6)[0]
    typ = struct.unpack_from("<H", d, T - 2)[0]
    if not (32 <= comp <= 0x10000):
        continue
    recs.append((T, m.group().decode(), comp, typ))

print("=== records found: %d ===" % len(recs))
print("%-6s %-9s %-8s %-7s %s" % ("tag", "offset", "comp", "type", "payload span"))
payloads = []
for T, tag, comp, typ in recs:
    start = T + 28
    end = start + comp
    ok = end <= len(d)
    payloads.append((tag, T, comp, typ, start, ok))
    print("%-6s 0x%05x   %-8d 0x%04x  %s%s" % (tag, T, comp, typ,
          "0x%05x..0x%05x" % (start, end), "" if ok else "  OUT OF RANGE"))


def run(start, size, outp):
    """Return (exitcode, outlen). Exit 9 means the decoder rejected the stream."""
    r = subprocess.run([DEC, ROM, hex(start), str(size), "13", outp],
                       capture_output=True)
    n = os.path.getsize(outp) if os.path.exists(outp) else 0
    return r.returncode, n


def find_size(start, upper, outp):
    """Largest size that decodes without the decoder bailing.

    NOTE ON A BUG THAT WAS HERE: the bisection leaves the output file from
    whichever run happened last, not from `best`. An earlier version reported
    true=64004 but outlen=57344 for exactly that reason - the size was right and
    the file was stale. A final run at `best` fixes it, and the caller can then
    trust that size and content belong together.
    """
    lo, hi = 256, upper
    best = None
    # Prove the upper bound fails. If it does not, the stream is larger than
    # expected and the caller is told so instead of being handed a truncated
    # size that merely looks plausible.
    rc, n = run(start, hi, outp)
    if rc == 0:
        return None, n, "decodes at upper bound %d (stream larger?)" % hi
    while lo <= hi:
        mid = (lo + hi) // 2
        rc, n = run(start, mid, outp)
        if rc == 0:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    if best is None:
        return None, 0, "no size in 256..%d decodes" % upper
    # Re-run at the winning size so the file on disk matches `best`.
    rc, n = run(start, best, outp)
    if rc != 0 or n != best:
        return best, n, "size %d but only %d bytes written" % (best, n)
    return best, n, ""


print()
print("=== decoding (size by bisection) ===")
print("%-6s %-9s %-8s %-8s %s" % ("tag", "true", "outlen", "print", "note"))
results = []
for tag, T, comp, typ, start, ok in payloads:
    outp = os.path.join(OUT, tag + ".bin")
    # Upper bound: compression never expands this much; 40x is generous and a
    # bail at that bound is expected for a well-formed stream.
    upper = min(comp * 40, 1_048_576)
    size, _, note = find_size(start, upper, outp)
    if size is None:
        print("%-6s %-9s %-8s %-8s %s" % (tag, "-", "-", "-", note))
        results.append((tag, T, None, outp, False))
        continue
    data = open(outp, "rb").read()
    pr = sum(1 for c in data if 32 <= c < 127 or c in (9, 10, 13)) / len(data) if data else 0
    print("%-6s %-9d %-8d %-8.3f %s" % (tag, size, len(data), pr, ""))
    results.append((tag, T, size, outp, True))

print()
print("decoded %d of %d records" % (sum(1 for r in results if r[4]), len(results)))
