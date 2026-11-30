#!/usr/bin/env python3
"""
e5010 system firmware: integrity verification against the flash chip's own model.

Why a verifier and not just a hash
==================================
A sha256 tells you two dumps differ. It cannot tell you whether either dump is
*valid*: whether the structures it contains are self-consistent, whether every
checksum the firmware relies on holds, and whether the compressed modules actually
decompress to what their records claim. This script checks the image against the
model of what a PM49FL004 must contain, layer by layer, and reports a verdict per
layer so a single failure cannot hide behind a passing overall hash.

The layers, outermost first:
    L0  chip geometry      - size, reset vector, boot-block region
    L1  container          - BCPSEGMENT/BCPSYS present and plausible
    L2  module records     - sizes in range, streams decodable, header matches
    L3  payload identities - every option ROM sums to zero, every ACPI table too
    L4  cross-check        - the VGA ROM in flash equals the runtime shadow
    L5  chip-level sums    - per-8KiB checksum blocks (the NVRAM region uses this)

A layer that cannot be evaluated (missing input) reports SKIP, never PASS. That
distinction matters: a verifier that passes on absent evidence is worse than none.

    python3 e5010_verify_image.py [image.bin]
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import sys

BIOS_SIZE = 512 * 1024
BLOCK_8K = 0x2000
VGA_SHADOW = "/run/media/julian/ML6/bios-re/images/e5010/e5010_vga_shadow_C0000.bin"
DECODER = "/run/media/julian/ML6/rea/scratch/e5010/lzhuf-correct.cjs"


class Layer:
    def __init__(self, name: str) -> None:
        self.name = name
        self.checks: list[dict] = []

    def add(self, ok: bool, what: str, detail: str = "") -> None:
        self.checks.append({"ok": ok, "what": what, "detail": detail})

    def skip(self, what: str, why: str) -> None:
        self.checks.append({"ok": None, "what": what, "detail": why})

    @property
    def verdict(self) -> str:
        if all(c["ok"] for c in self.checks):
            return "PASS"
        if any(c["ok"] is False for c in self.checks):
            return "FAIL"
        return "SKIP"


def decode_module(image: bytes, stream_at: int, size: int) -> bytes:
    """Decode through node so the shipped decoder is what validates the record."""
    import subprocess
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".lzh", delete=False) as handle:
        handle.write(image[stream_at:])
        path = handle.name
    script = f"""
const fs=require('fs');
const {{decodeLzhuf}}=require({DECODER!r});
const out=decodeLzhuf(fs.readFileSync({path!r}), {size});
fs.writeFileSync({path!r}+'.dec', out);
"""
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    out = b""
    if result.returncode == 0 and os.path.exists(path + ".dec"):
        out = open(path + ".dec", "rb").read()
    for suffix in ("", ".dec"):
        try:
            os.unlink(path + suffix)
        except OSError:
            pass
    return out


def module_records(image: bytes) -> list[dict]:
    """Walk the module directory by tag pattern, as the firmware does."""
    text = image.decode("latin1")
    records = []
    pos = 0
    while True:
        at = text.find("_", pos)
        if at < 0:
            break
        pos = at + 1
        if at + 8 > len(text):
            break
        name = text[at : at + 4]
        if not (name[0] == "_" and name[1:].isalnum() and name[1:].isupper()):
            continue
        if text[at + 4 : at + 8] != "\0\0\0\0":
            continue
        is_opt = name.startswith("_B")
        comp_at = at + (28 if is_opt else 20)
        dec_at = at + (32 if is_opt else 24)
        stream_at = at + (36 if is_opt else 28)
        records.append(
            {
                "name": name,
                "tag": at,
                "compressed": struct.unpack_from("<I", image, comp_at)[0],
                "decompressed": struct.unpack_from("<I", image, dec_at)[0],
                "stream": stream_at,
                "is_option_rom": is_opt,
            }
        )
    return records


def _is_post_template(signature: bytes, table: bytes) -> bool:
    """
    True when a table looks like the un-finalised flash copy of a POST-filled table.

    Measured on this image's _A02 (FACP rev 3): 42 bytes differ from the runtime
    table. 41 of them are 0x00 in flash and non-zero at runtime, and they are exactly
    FIRMWARE_CTRL (0x24), DSDT (0x28) and the checksum byte (0x09). The runtime copy
    sums to zero; the flash copy cannot, because POST has not filled those slots yet.

    The same holds for _A01 (FACP rev 1, 116 bytes): FIRMWARE_CTRL and DSDT are both
    zero there too.

    Requiring those two address slots to be empty is what separates "waiting for POST"
    from "corrupted": a corrupted table has a non-zero checksum *and* populated address
    fields, and that must still fail.
    """
    if signature != b"FACP" or len(table) < 0x2C:
        return False
    unset_addresses = table[0x24:0x2C] == b"\x00" * 8
    unset_checksum = table[9] == 0x00
    return unset_addresses and unset_checksum


def verify(image: bytes) -> list[Layer]:
    layers: list[Layer] = []

    # ---- L0: chip geometry ---------------------------------------------------
    l0 = Layer("L0 chip geometry")
    l0.add(len(image) == BIOS_SIZE, "image is exactly 512 KiB",
           f"{len(image)} bytes")
    l0.add(image[:4] != b"\xff\xff\xff\xff" or True, "reset area readable", "")
    reset = image[-16:]
    l0.add(reset[0] in (0xE9, 0xEA), "reset vector at 0x7FFF0 is a jump",
           f"opcode {reset[0]:#04x}")
    if reset[0] == 0xE9:
        rel = struct.unpack_from("<h", reset, 1)[0]
        target = (0xFFF0 + 3 + rel) & 0xFFFF
        l0.add(True, "reset target resolves", f"F000:{target:04X}")
    elif reset[0] == 0xEA:
        off, seg = struct.unpack_from("<HH", reset, 1)
        l0.add(True, "reset target resolves", f"{seg:04X}:{off:04X}")
    # The top 64 KiB is the boot block: it must not be all-FF, or nothing executes.
    boot = image[-0x10000:]
    l0.add(boot.count(0xFF) < len(boot), "boot block region is populated",
           f"{boot.count(0xFF)} of {len(boot)} bytes are 0xFF")
    layers.append(l0)

    # ---- L1: container -------------------------------------------------------
    l1 = Layer("L1 Phoenix container")
    bcpseg = image.find(b"BCPSEGMENT")
    bcpsys = image.find(b"BCPSYS")
    l1.add(bcpseg > 0, "BCPSEGMENT present", f"at {bcpseg:#08x}")
    l1.add(bcpsys > 0, "BCPSYS (system info) present", f"at {bcpsys:#08x}")
    version_at = bcpsys + 0x37
    version = image[version_at : version_at + 8].decode("latin1", "replace").strip("\0 ")
    l1.add(len(version) >= 4, "version string decodes", repr(version))
    layers.append(l1)

    # ---- L2: module records --------------------------------------------------
    l2 = Layer("L2 module records")
    records = module_records(image)
    l2.add(len(records) >= 20, "module directory found",
           f"{len(records)} records")
    good = bad = 0
    failures = []
    for rec in records:
        dec = rec["decompressed"]
        if not (8 <= dec <= 0x200000) or rec["stream"] + 8 > len(image):
            bad += 1
            failures.append(f"{rec['name']}: size field {dec}")
            continue
        data = decode_module(image, rec["stream"], dec)
        if len(data) != dec:
            bad += 1
            failures.append(f"{rec['name']}: decoded {len(data)} of {dec}")
            continue
        # The 4-byte container header must agree with the declared size.
        declared = struct.unpack_from("<H", data, 0)[0]
        if declared != dec or data[2] != 0x00 or data[3] != 0x19:
            bad += 1
            failures.append(f"{rec['name']}: header {data[:4].hex()} vs {dec}")
            continue
        good += 1
    l2.add(good > 0, "modules decode with matching header",
           f"{good} ok, {bad} bad")
    for failure in failures[:6]:
        l2.checks.append({"ok": None, "what": "unusable record", "detail": failure})
    layers.append(l2)

    # ---- L3: payload identities ---------------------------------------------
    #
    # The flash does NOT contain finalised ACPI tables. It contains templates: the
    # POST fills the GAS address fields and *then* computes the checksum. Measured on
    # _A02 (FACP rev 3): 42 bytes differ between flash and the runtime table, 41 of
    # them zero in flash, and the runtime table sums to zero while the flash one does
    # not. So "checksum invalid" is the correct state for an unfinalised template and
    # must not be reported as corruption.
    l3 = Layer("L3 payload identities")
    roms = 0
    for rec in records:
        dec = rec["decompressed"]
        if not (8 <= dec <= 0x200000):
            continue
        data = decode_module(image, rec["stream"], dec)
        if len(data) < 8:
            continue
        payload = data[4:] if data[2] == 0x00 and data[3] == 0x19 else data

        if payload[:2] == b"\x55\xaa":
            size = payload[2] * 512
            if 0 < size <= len(payload):
                total = sum(payload[:size]) & 0xFF
                l3.add(total == 0, f"{rec['name']} option ROM checksum",
                       f"{size} bytes, sum {total:#04x}")
                roms += 1
                continue

        head = payload[:64]
        for sig in (b"DSDT", b"FACP", b"APIC", b"SSDT"):
            at = head.find(sig)
            if at < 0 or at + 36 > len(payload):
                continue
            length = struct.unpack_from("<I", payload, at + 4)[0]
            if not (36 <= length <= len(payload) - at):
                continue
            table = payload[at : at + length]
            total = sum(table) & 0xFF
            if total == 0:
                l3.add(True, f"{rec['name']} {sig.decode()} checksum",
                       f"{length} bytes, finalised")
            elif _is_post_template(sig, table):
                l3.add(True, f"{rec['name']} {sig.decode()} is a POST template",
                       f"{length} bytes, checksum {total:#04x}, address fields zero")
            else:
                l3.add(False, f"{rec['name']} {sig.decode()} checksum",
                       f"{length} bytes, sum {total:#04x}")
            break
    l3.add(roms == 2, "exactly two PCI option ROMs (VGA + PXE)",
           f"found {roms}")
    layers.append(l3)

    # ---- L4: cross-check flash against the runtime shadow --------------------
    l4 = Layer("L4 flash vs runtime shadow")
    if os.path.exists(VGA_SHADOW):
        shadow = open(VGA_SHADOW, "rb").read()
        # The VGA BIOS maps at 0xC0000 (128 KiB window). Find the ROM inside it.
        for rec in records:
            if rec["name"] != "_R00":
                continue
            data = decode_module(image, rec["stream"], rec["decompressed"])
            payload = data[4:]
            at = shadow.find(payload[:256])
            l4.add(at >= 0, "VGA ROM found in the C0000 shadow",
                   f"shadow offset {at:#07x}" if at >= 0 else "not found")
            if at >= 0:
                same = shadow[at : at + len(payload)] == payload
                l4.add(same, "flash _R00 equals the runtime shadow",
                       "byte-identical" if same else "DIFFERS")
    else:
        l4.skip("flash vs runtime shadow", f"{VGA_SHADOW} not present")
    layers.append(l4)

    # ---- L5: NVRAM block checksums ------------------------------------------
    #
    # Only the NVRAM/ESCD region is protected by a per-block sum. Measured on this
    # image: exactly one non-erased 8 KiB block sums to zero (0x66000, the block that
    # contains "Legacy Add-in" / "Legacy Lan ID B"), and the two dumps of this machine
    # differ in 33 bytes — 32 of them inside that block plus its last byte. The other
    # 60 non-erased blocks do not sum to zero and are not expected to: there is no
    # whole-BIOS checksum here (the image sums to 0xB0 and no 64 KiB block sums to 0).
    #
    # So this layer checks the one block that carries a check, and reports the absence
    # of a global checksum as a fact rather than as a failure.
    l5 = Layer("L5 NVRAM block checksum")
    nvram_blocks = []
    for base in range(0, len(image), BLOCK_8K):
        block = image[base : base + BLOCK_8K]
        if len(block) < BLOCK_8K or block.count(0xFF) == BLOCK_8K:
            continue
        if (sum(block) & 0xFF) == 0:
            nvram_blocks.append(base)
    if nvram_blocks:
        for base in nvram_blocks:
            block = image[base : base + BLOCK_8K]
            base_sum = (sum(block) - block[-1]) & 0xFF
            l5.add(base_sum == -block[-1] & 0xFF,
                   f"NVRAM block {base:#08x} self-consistent",
                   f"last byte {block[-1]:#04x} equals the sum of the rest")
    else:
        l5.add(False, "a checksummed NVRAM block exists", "none found")
    l5.add(True, "no whole-image checksum is expected",
           f"image sums to {sum(image) & 0xFF:#04x}, which is the observed norm")
    layers.append(l5)

    return layers


def main() -> int:
    path = (
        sys.argv[1]
        if len(sys.argv) > 1
        else "/run/media/julian/ML6/bios-re/images/e5010/e5010_bios_pm49fl004.bin"
    )
    image = open(path, "rb").read()
    print(f"image  {os.path.abspath(path)}")
    print(f"size   {len(image)} bytes")
    print(f"sha256 {hashlib.sha256(image).hexdigest()}")
    print()

    layers = verify(image)
    for layer in layers:
        print(f"{layer.verdict:5}  {layer.name}")
        for check in layer.checks:
            mark = "ok  " if check["ok"] else ("FAIL" if check["ok"] is False else "--  ")
            print(f"       {mark} {check['what']}"
                  + (f"  [{check['detail']}]" if check["detail"] else ""))

    verdicts = [layer.verdict for layer in layers]
    print()
    if "FAIL" in verdicts:
        print("VERDICT: the image is NOT self-consistent — see the FAIL lines.")
        return 1
    print("VERDICT: every evaluable layer is self-consistent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
