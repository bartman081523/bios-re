#!/usr/bin/env python3
"""
End-to-end proof that a modified VGA ROM can be turned back into module _R00.

This does NOT write anything to the device. It builds the artefact that a write
*would* use and proves it decodes byte-exactly, so the only remaining unknowns are
physical (flash write, read-back verification), not format-related.

Pipeline:
    1. take the real 64000-byte VGA ROM out of the decoded _R00 module
    2. apply a candidate modification
    3. restore the ROM's own 8-bit checksum (a mutated ROM fails its own sum)
    4. encode with the Phoenix LZHUF encoder
    5. decode with the verified decoder and require byte equality
    6. report the size delta against the 40928-byte slot _R00 occupies

    python3 e5010_vga_repack.py [rom.bin] [outdir]
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
DECODER = "/run/media/julian/ML6/rea/scratch/e5010/lzhuf-correct.cjs"
SLOT_BYTES = 40928  # measured: compressed size field of _R00


def load_encoder():
    spec = importlib.util.spec_from_file_location(
        "enc", os.path.join(HERE, "e5010_lzhuf_encode.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def decode_with_verified(packed: bytes, size: int) -> bytes:
    """Decode through node so the shipped decoder is what checks the encoder."""
    with tempfile.NamedTemporaryFile(suffix=".lzh", delete=False) as handle:
        handle.write(packed)
        path = handle.name
    script = f"""
const fs=require('fs');
const {{decodeLzhuf}}=require({DECODER!r});
const out=decodeLzhuf(fs.readFileSync({path!r}), {size});
fs.writeFileSync({path!r}+'.dec', out);
"""
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"decode failed:\n{result.stdout}\n{result.stderr[:2000]}")
    data = open(path + ".dec", "rb").read()
    os.unlink(path)
    os.unlink(path + ".dec")
    return data


def fix_rom_checksum(rom: bytearray) -> int:
    """Restore the option ROM's 8-bit sum to zero by adjusting its last byte."""
    size = rom[2] * 512
    total = sum(rom[:size]) & 0xFF
    corrected = (rom[size - 1] - total) & 0xFF
    rom[size - 1] = corrected
    return corrected


def main() -> int:
    rom_path = (
        sys.argv[1]
        if len(sys.argv) > 1
        else "images/e5010/e5010_vga_bios_62k5.bin"
    )
    outdir = sys.argv[2] if len(sys.argv) > 2 else "scratch/e5010_repack"
    os.makedirs(outdir, exist_ok=True)

    original = bytearray(open(rom_path, "rb").read())
    print(f"original      {len(original)} bytes  sha256 {hashlib.sha256(original).hexdigest()[:16]}")
    print(f"own checksum  {sum(original) & 0xFF:#04x} "
          f"({'valid' if (sum(original) & 0xFF) == 0 else 'INVALID'})")

    # --- the candidate modification -------------------------------------------
    # The VBE mode list at 0x4610 ends in 0x0183 (1440x900x8). Appending 0x0184
    # (1440x900x16) is the smallest structurally meaningful edit: it extends a list
    # the ROM already owns. It is used here to prove the pipeline, not because it
    # changes anything the Linux driver reads (see the findings document: the driver
    # derives panel modes from CR3F + EDID, never from these tables).
    modified = bytearray(original)
    list_start = 0x4610
    entries = 0
    while True:
        value = int.from_bytes(modified[list_start + 2 * entries : list_start + 2 * entries + 2], "little")
        if value == 0xFFFF:
            break
        entries += 1
    print(f"mode list     {entries} entries at 0x{list_start:04X}, terminator at "
          f"0x{list_start + 2 * entries:04X}")

    # Overwrite the first entry instead of growing the ROM: the ROM has zero free
    # bytes, so a real edit must reuse space rather than extend it.
    old = int.from_bytes(modified[list_start : list_start + 2], "little")
    modified[list_start : list_start + 2] = (0x0184).to_bytes(2, "little")
    print(f"edit          first entry 0x{old:04X} -> 0x0184 (identical length)")

    checksum_byte = fix_rom_checksum(modified)
    print(f"checksum fix  last byte -> {checksum_byte:#04x}, "
          f"sum now {sum(modified[: modified[2] * 512]) & 0xFF:#04x}")

    # --- encode and verify ----------------------------------------------------
    encoder = load_encoder()
    packed = encoder.encode(bytes(modified), 0x8000)
    print(f"encoded       {len(packed)} bytes "
          f"(slot {SLOT_BYTES}, delta {len(packed) - SLOT_BYTES:+d})")

    decoded = decode_with_verified(packed, len(modified))
    identical = decoded == bytes(modified)
    print(f"decode        {len(decoded)} bytes  identical={identical}")
    if not identical:
        for i, (a, b) in enumerate(zip(modified, decoded)):
            if a != b:
                print(f"  first difference at 0x{i:04X}: {a:#04x} != {b:#04x}")
                break
        return 1

    packed_path = os.path.join(outdir, "r00_modified.lzh")
    open(packed_path, "wb").write(packed)
    rom_out = os.path.join(outdir, "vga_modified.bin")
    open(rom_out, "wb").write(modified)
    print(f"\nartefacts     {packed_path}")
    print(f"              {rom_out}")
    print(f"                 sha256 {hashlib.sha256(modified).hexdigest()}")
    print("\nRESULT: the modified ROM survives encode+decode byte-exactly.")
    print(f"        A write would need {len(packed) - SLOT_BYTES:+d} bytes of slot change;")
    print("        nothing has been written to any device.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
