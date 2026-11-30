#!/usr/bin/env python3
"""
Add the missing IRQ0 interrupt-source override to the MADT, and repack the ACPI
override archive.

THE DEFECT
==========
The shipped MADT (106 bytes) contains exactly one ISO entry:

    [0x60] ISO  bus 0  IRQ9 -> GSI9  flags 0x000D

There is no entry for IRQ0, and the FADT has TMR_VAL_EXT clear while the CPU lacks
`nonstop_tsc`. The kernel therefore reads the timer connection as unknown:

    [0.480605] ..MP-BIOS bug: 8254 timer not connected to IO-APIC
    [0.480654] ...trying to set up timer (IRQ0) through the 8259A ...

and later distrusts the TSC entirely:

    [2467.396335] TSC found unstable after boot, most likely due to broken BIOS.

WHY AN ISO AND NOT A DSDT PATCH
===============================
The link between an 8259 IRQ and an IO-APIC pin is described *only* by the MADT.
A DSDT patch cannot express it. The correct fix is one 10-byte ISO entry:

    Type 02, Length 0A, Bus 00, Source 00, GSI 00000000, Flags 000F

Flags `0x000F` = conforms to bus (polarity and trigger both "as the bus says"), which
is what ACPI requires for the 8254: it is edge-triggered, active-high, and identical
on the 8259 and the IO-APIC. `0x0005` would be wrong (that is what the existing IRQ9
entry uses, and it marks the pin as level-triggered).

The table grows by 10 bytes, so Length and Checksum are recomputed. ACPI table
*revision* is deliberately left at 1: raising it can make the kernel take different
paths for unrelated reasons, and higher is not needed here.

    python3 e5010_patch_madt.py <in.aml> <out.aml>
"""

from __future__ import annotations

import struct
import sys


def checksum(data: bytearray) -> int:
    """Byte that makes the table sum to zero."""
    return (-sum(data)) & 0xFF


def add_irq0_override(madt: bytes) -> tuple[bytes, list[str]]:
    notes: list[str] = []
    if madt[:4] != b"APIC":
        raise SystemExit("not a MADT (signature is not APIC)")

    length = struct.unpack_from("<I", madt, 4)[0]
    if length != len(madt):
        raise SystemExit(f"declared length {length} does not match {len(madt)} bytes")

    # Walk the subtable list to (a) prove IRQ0 is absent and (b) find the end.
    off = 44
    has_irq0 = False
    entries = 0
    while off < length:
        sub_type = madt[off]
        sub_len = madt[off + 1]
        if sub_len < 2:
            raise SystemExit(f"corrupt subtable at {off}: length {sub_len}")
        if sub_type == 0x02 and madt[off + 3] == 0x00:
            has_irq0 = True
        off += sub_len
        entries += 1
    if off != length:
        raise SystemExit(f"subtable walk ended at {off}, table length {length}")
    notes.append(f"{entries} subtables, IRQ0 override present: {has_irq0}")
    if has_irq0:
        return madt, notes + ["already fixed, nothing to do"]

    iso = bytes(
        [
            0x02,  # type: Interrupt Source Override
            0x0A,  # length
            0x00,  # bus: ISA
            0x00,  # source: IRQ0
            0x00, 0x00, 0x00, 0x00,  # GSI 0
            0x0F, 0x00,  # flags: conforms to bus (edge, active high)
        ]
    )
    notes.append("appending ISO: bus 0 IRQ0 -> GSI0 flags 0x000F")

    out = bytearray(madt) + iso
    struct.pack_into("<I", out, 4, len(out))
    out[9] = 0  # clear before recomputing
    out[9] = checksum(out)
    notes.append(f"length {length} -> {len(out)}, checksum {out[9]:#04x}, "
                 f"sum {sum(out) & 0xFF:#04x}")
    return bytes(out), notes


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    src, dst = sys.argv[1], sys.argv[2]
    data = open(src, "rb").read()
    patched, notes = add_irq0_override(data)
    for note in notes:
        print(f"  {note}")
    if patched == data:
        print("unchanged")
        return 0
    open(dst, "wb").write(patched)
    print(f"wrote {dst} ({len(patched)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
