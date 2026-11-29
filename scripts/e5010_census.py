#!/usr/bin/env python3
"""Definitive module census of the e5010 firmware.

SIZE SOURCES, AND WHICH ONE WINS
================================
The record layout is:
    T-8:  f8 <b> <comp:le16> <type:le16>
    T+20: le32 compressed size in payload bytes  (+28 stream start)
    T+24: le32 decompressed size

For ACPI modules the field at T+24 equals table_len + 4 (a 4-byte prefix), and the
table's own length field confirms it. For option ROMs (_Bxx) the payload starts at
T+36, not T+28, so the fields shift by 8 - which REA's parser already handles.

A RETRACTION: an earlier bisection ("largest size that decodes without aborting")
gave 86341 for _H00 from a payload of 17641 bytes. That is impossible and the
method was wrong: LZHUF is not self-terminating, so an oversized request keeps
decoding into the following modules and still produces plausible output. The
record field at T+24 is the authority, and it agrees with a decode that stays
inside the payload span.

This script decodes every record with the verified decoder, using the record
field, and identifies each module by content.
"""
import struct
import subprocess
import os
import re
import hashlib

ROM = "images/e5010/e5010_bios_pm49fl004.bin"
DEC = "toolkit/phnx_probe/decode_measure"
OUT = "scratch/e5010_census"
os.makedirs(OUT, exist_ok=True)
d = open(ROM, "rb").read()

recs = []
for m in re.finditer(rb"_([A-Z])([0-9]{2})", d):
    T = m.start()
    if T < 8 or d[T - 8] != 0xF8:
        continue
    typ = struct.unpack_from("<H", d, T - 2)[0]
    recs.append((T, m.group().decode(), typ))
recs.sort()

CLASS = {
    "A": "ACPI table", "B": "option ROM / BIOS module", "C": "setup core",
    "D": "DMI/SMBIOS", "E": "extended setup", "G": "graphics?",
    "H": "hard disk", "K": "kernel", "L": "language strings",
    "M": "microcode", "Q": "ACPI loader", "R": "expansion ROM",
    "S": "POST / strings", "T": "timer/power", "X": "extended code",
}

def sniff(data):
    """Identify by content, not by name.

    Several modules carry a 4-byte prefix before their real signature: _A00 begins
    with 7c3f0019 then "DSDT", and _R00 begins with 04fa0019 then 55AA. So every
    signature is searched in the first 16 bytes instead of only at offset 0.
    """
    if len(data) < 8:
        return "empty"
    head = data[:16]
    for sig, label in ((b"DSDT", "DSDT"), (b"FACP", "FACP/FADT"), (b"APIC", "APIC/MADT"),
                       (b"SSDT", "SSDT"), (b"RSDT", "RSDT")):
        j = head.find(sig)
        if j >= 0 and j + 8 <= len(data):
            tlen = struct.unpack_from("<I", data, j + 4)[0]
            oem = data[j + 10:j + 16]
            return "%s len=%d oem=%s" % (label, tlen, oem.decode("ascii", "replace").rstrip("\x00 "))
    # Option ROM: 55AA + PCIR
    j = head.find(b"\x55\xaa")
    if j >= 0 and j + 0x1c <= len(data):
        ptr = struct.unpack_from("<H", data, j + 0x18)[0]
        if 0x10 < ptr < 0x80 and data[j + ptr:j + ptr + 4] == b"PCIR":
            vend = struct.unpack_from("<H", data, j + ptr + 4)[0]
            dev = struct.unpack_from("<H", data, j + ptr + 6)[0]
            blocks = data[j + 2]
            return "PCI option ROM %04x:%04x %d B" % (vend, dev, blocks * 512)
        return "option ROM 55AA at +%d" % j
    if b"Phoenix" in data[:4096]:
        return "Phoenix text"
    return "code/data"

print("%-6s %-9s %-8s %-8s %-7s %-6s %-8s %s" % (
    "tag", "offset", "type", "decomp", "comp", "ratio", "print", "content"))
print("-" * 96)

rows = []
for i, (T, tag, typ) in enumerate(recs):
    is_rom = tag.startswith("_B")
    field_off = T + (24 if not is_rom else 32)
    stream = T + (28 if not is_rom else 36)
    if field_off + 4 > len(d):
        continue
    size = struct.unpack_from("<I", d, field_off)[0]
    nxt = recs[i + 1][0] if i + 1 < len(recs) else len(d)
    span = nxt - stream
    if size == 0 or size > 0x200000:
        print("%-6s 0x%05x   0x%04x   %-8d %-8s %-6s %-8s %s" % (
            tag, T, typ, size, "-", "-", "-", "SIZE-FIELD-INVALID"))
        continue

    outp = os.path.join(OUT, tag + ".bin")
    r = subprocess.run([DEC, ROM, hex(stream), str(size), "13", outp],
                       capture_output=True, text=True)
    produced = os.path.getsize(outp) if os.path.exists(outp) else 0
    m2 = re.search(r"input_consumed=(-?\d+)", r.stdout)
    consumed = int(m2.group(1)) if m2 else -1

    data = open(outp, "rb").read() if produced else b""
    pr = sum(1 for c in data if 32 <= c < 127 or c in (9, 10, 13)) / len(data) if data else 0
    content = sniff(data) if data else "DECODE FAILED"
    ok = produced == size and 0 <= consumed <= span
    print("%-6s 0x%05x   0x%04x   %-8d %-8d %-6s %-8.3f %s%s" % (
        tag, T, typ, size, consumed,
        "%.2f" % (size / consumed) if consumed else "-",
        pr, content, "" if ok else "   <-- INCONSISTENT"))
    rows.append((tag, T, size, consumed, ok, content, hashlib.sha256(data).hexdigest()))

print("-" * 96)
good = [r for r in rows if r[4]]
print("%d of %d modules decode exactly within their payload span" % (len(good), len(rows)))
print()
print("=== modules worth looking at ===")
for tag, T, size, consumed, ok, content, sha in rows:
    if any(k in content for k in ("option ROM", "DSDT", "FACP", "APIC")):
        print("  %-6s %-34s %6d bytes  sha256 %s" % (tag, content, size, sha[:16]))
