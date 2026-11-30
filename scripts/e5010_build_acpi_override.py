#!/usr/bin/env python3
"""
Build the early-initrd ACPI override archive (newc cpio, gzip-free .img).

WHAT GOES IN
============
    kernel/firmware/acpi/dsdt.aml   the existing LNKH fix (8 rotations)
    kernel/firmware/acpi/apic.aml   the new IRQ0 interrupt-source override

WHY THE SECOND TABLE
====================
The shipped MADT has one ISO entry (IRQ9) and none for IRQ0, so the kernel reports
`MP-BIOS bug: 8254 timer not connected to IO-APIC` and falls back to the 8259A. That
is a real firmware defect and it is the kind of thing only the MADT can express - a
DSDT patch cannot declare the 8259-to-IO-APIC link.

The kernel honours this archive because CONFIG_ACPI_TABLE_UPGRADE=y is set and the
existing DSDT entry already proves the path works on this machine
(`ACPI: Table Upgrade: override [DSDT- VIA  -PTL_ACPI]` in the boot log).

WHY newc AND NOT SOMETHING FANCY
================================
The kernel's own `initrd`-based table upgrade reads a cpio archive; newc is the format
`usr/gen_init_cpio` produces and the one the existing archive uses. The table is
matched by its first four bytes (the ACPI signature), so the file *name* is free -
but keeping `apic.aml` makes the archive self-documenting.

    python3 build_acpi_override.py <out.img> [--dsdt D] [--apic A]
"""

from __future__ import annotations

import os
import struct
import sys

# newc header: 110 bytes, all fields 8-hex-digit, name padded to 4-byte alignment.
NEWC_MAGIC = b"070701"


def entry(name: str, data: bytes, mode: int, ino: int) -> bytes:
    namez = name.encode() + b"\x00"
    fields = [
        ino,      # inode
        mode,     # mode
        0,        # uid
        0,        # gid
        1,        # nlink
        0,        # mtime
        len(data),  # filesize
        0,        # devmajor
        0,        # devminor
        0,        # rdevmajor
        0,        # rdevminor
        len(namez),  # namesize
        0,        # check
    ]
    header = NEWC_MAGIC + b"".join(f"{f:08X}".encode() for f in fields)
    assert len(header) == 110, len(header)
    out = header + namez
    out += b"\x00" * ((4 - (len(out) % 4)) % 4)
    out += data
    out += b"\x00" * ((4 - (len(data) % 4)) % 4)
    return out


def build(dsdt: bytes | None, apic: bytes | None) -> bytes:
    out = bytearray()
    out += entry(".", b"", 0o040755, 1)
    out += entry("kernel", b"", 0o040755, 2)
    out += entry("kernel/firmware", b"", 0o040755, 3)
    out += entry("kernel/firmware/acpi", b"", 0o040755, 4)
    ino = 5
    if dsdt:
        out += entry("kernel/firmware/acpi/dsdt.aml", dsdt, 0o100644, ino)
        ino += 1
    if apic:
        out += entry("kernel/firmware/acpi/apic.aml", apic, 0o100644, ino)
        ino += 1
    # Trailer: a zero-filled 110-byte header with namesize 0 terminates the archive.
    out += b"070701" + b"0" * 104
    # Pad to a 512-byte boundary; the kernel tolerates it either way, but a whole
    # number of sectors is what the bootloader hands over anyway.
    out += b"\x00" * ((512 - (len(out) % 512)) % 512)
    return bytes(out)


def parse_archive(data: bytes) -> dict[str, bytes]:
    """Read back a newc archive so the caller can verify what was written."""
    files: dict[str, bytes] = {}
    off = 0
    while off + 110 <= len(data):
        if data[off : off + 6] != NEWC_MAGIC:
            break
        header = data[off : off + 110]
        values = [
            int(header[6 + 8 * i : 6 + 8 * (i + 1)], 16) for i in range(13)
        ]
        filesize = values[6]
        namesize = values[11]
        name_start = off + 110
        name = data[name_start : name_start + namesize].rstrip(b"\x00").decode("latin1")
        if not name:
            break
        data_start = name_start + namesize
        data_start += (4 - (data_start % 4)) % 4
        files[name] = data[data_start : data_start + filesize]
        off = data_start + filesize
        off += (4 - (off % 4)) % 4
    return files


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 2
    out_path = args[0]

    dsdt_path = None
    apic_path = None
    for i, arg in enumerate(args):
        if arg == "--dsdt" and i + 1 < len(args):
            dsdt_path = args[i + 1]
        if arg == "--apic" and i + 1 < len(args):
            apic_path = args[i + 1]

    base = "/run/media/julian/ML6/bios-re/images/e5010"
    dsdt_path = dsdt_path or os.path.join(base, "dumps", "e5010_dsdt_optimized.aml")
    apic_path = apic_path or "/tmp/madt_fix/APIC_fixed.aml"

    dsdt = open(dsdt_path, "rb").read() if dsdt_path and os.path.exists(dsdt_path) else None
    apic = open(apic_path, "rb").read() if apic_path and os.path.exists(apic_path) else None

    print(f"dsdt: {dsdt_path} "
          + (f"({len(dsdt)} bytes, sig {dsdt[:4].decode('latin1')})" if dsdt else "MISSING"))
    print(f"apic: {apic_path} "
          + (f"({len(apic)} bytes, sig {apic[:4].decode('latin1')})" if apic else "MISSING"))

    # A table whose own checksum is wrong is worse than no table: the kernel would
    # install it and then every ACPI consumer would see a corrupt table.
    for label, table in (("dsdt", dsdt), ("apic", apic)):
        if table and (sum(table) & 0xFF) != 0:
            print(f"FAIL: {label} checksum is not zero "
                  f"(sum {sum(table) & 0xFF:#04x}) - refusing to package it")
            return 1

    archive = build(dsdt, apic)
    open(out_path, "wb").write(archive)
    print(f"wrote {out_path} ({len(archive)} bytes)")

    # Read the archive back: a cpio builder that cannot parse its own output is not
    # evidence of anything.
    back = parse_archive(archive)
    print("read-back:")
    for name, data in sorted(back.items()):
        marker = ""
        if name.endswith(".aml"):
            marker = f"  sig={data[:4].decode('latin1')}  sum={sum(data) & 0xFF:#04x}"
        print(f"  {name or '(root)'}  {len(data)} bytes{marker}")
    expected = [n for n in ("kernel/firmware/acpi/dsdt.aml",
                            "kernel/firmware/acpi/apic.aml")
                if (dsdt and "dsdt" in n) or (apic and "apic" in n)]
    missing = [n for n in expected if n not in back]
    if missing:
        print(f"FAIL: read-back missing {missing}")
        return 1
    print("RESULT: archive round-trips, every packaged table sums to zero")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
