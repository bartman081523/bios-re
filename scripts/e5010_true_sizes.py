#!/usr/bin/env python3
"""Settle the true decompressed size of every module, properly.

A BUG IN MY OWN EARLIER METHOD
=============================
Earlier I used bisection: "the largest size that decodes without the decoder
aborting". That is wrong for this format, and the error is visible in the data:
for _H00 it produced 86341 while the payload span is only 17641 compressed bytes,
and for _L03 it produced 32001 from a 9601-byte span. Those numbers came from the
stream continuing to decode PAST the end of the module, because LZHUF is not
self-terminating - it stops when `count >= origsize`, so a too-large size keeps
consuming the following modules' bytes and still yields valid-looking output.

The correct sources, in order of trust:
  1. the record field at T+24 (the firmware's own statement)
  2. must satisfy: decompressed >= compressed is normal, but a decode of exactly
     that size must succeed AND must not need more bytes than the payload span
  3. for ACPI tables, the table's own length field must agree

This script reports all three per module and marks contradictions instead of
picking a number.
"""
import struct
import subprocess
import os
import re

ROM = "images/e5010/e5010_bios_pm49fl004.bin"
DEC = "toolkit/phnx_probe/decode_measure"
OUT = "/tmp/modsize_check"
os.makedirs(OUT, exist_ok=True)
d = open(ROM, "rb").read()

# Collect records: tag preceded by f8 marker
recs = []
for m in re.finditer(rb"_([A-Z])([0-9]{2})", d):
    T = m.start()
    if T < 8 or d[T - 8] != 0xF8:
        continue
    recs.append((T, m.group().decode()))
recs.sort()

print("%-6s %-8s %-8s %-8s %-9s %-9s %s" % (
    "tag", "T+24", "span", "next", "decoded", "consumed", "verdict"))
print("-" * 78)

results = []
for i, (T, tag) in enumerate(recs):
    nxt = recs[i + 1][0] if i + 1 < len(recs) else len(d)
    span = nxt - T - 28           # payload bytes available
    field = struct.unpack_from("<I", d, T + 24)[0]
    stream = T + 28

    # Decode exactly `field` bytes and record how much input that consumed.
    outp = os.path.join(OUT, tag + ".bin")
    r = subprocess.run([DEC, ROM, hex(stream), str(field), "13", outp],
                       capture_output=True, text=True)
    produced = 0
    consumed = -1
    if os.path.exists(outp):
        produced = os.path.getsize(outp)
    m2 = re.search(r"input_consumed=(-?\d+)", r.stdout)
    if m2:
        consumed = int(m2.group(1))

    verdict = "?"
    if produced == field and 0 <= consumed <= span:
        verdict = "OK"
    elif produced != field:
        verdict = "DECODE-SHORT"
    elif consumed > span:
        verdict = "OVERREAD"
    elif field == 0 or field > 0x200000:
        verdict = "FIELD-IMPLAUSIBLE"

    print("%-6s %-8d %-8d 0x%05x %-9d %-9d %s" % (
        tag, field, span, nxt, produced, consumed, verdict))
    results.append((tag, T, field, span, produced, consumed, verdict))

print()
ok = sum(1 for r in results if r[6] == "OK")
print("%d of %d records have a field that decodes exactly and stays in span" % (ok, len(results)))

print()
print("=== ACPI tables: does the internal length agree with the field? ===")
for tag, T, field, span, produced, consumed, verdict in results:
    outp = os.path.join(OUT, tag + ".bin")
    if not os.path.exists(outp):
        continue
    data = open(outp, "rb").read()
    j = data.find(b"DSDT")
    if j < 0:
        j = data.find(b"FACP")
    if j < 0:
        j = data.find(b"APIC")
    if j >= 0 and j + 8 <= len(data):
        tlen = struct.unpack_from("<I", data, j + 4)[0]
        sig = data[j:j + 4].decode("ascii", "replace")
        print("  %-6s %s at 0x%05x  table_len=%-6d field=%-6d %s" % (
            tag, sig, j, tlen, field,
            "AGREE" if tlen == field - j else "field=%d" % (tlen + j)))
