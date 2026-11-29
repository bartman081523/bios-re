#!/usr/bin/env python3
"""
e5010 VGA BIOS: control-flow index.

Purpose
=======
The ROM is a 16-bit real-mode binary. Ghidra yields 1 procedure and 0 strings for
it (measured), so the structure has to be recovered by decoding: start at the init
vector, follow every direct control transfer, and report which byte ranges are
reached as code versus which are not.

Getting 16-bit targets right
============================
Capstone reports branch recipients for CS_MODE_16 in a form that cannot be used as
an address: `call 0xbcb48` for a byte at IP 0x00B7 is not "offset 0xBCB48", it is a
linear address Capstone formed and then folded. Measured over 90 branches in the
init region, the recipient equals `(IP + insn_size + rel) & 0xFFFF` in all 90
cases. This index therefore computes every target from the raw displacement and
masks to 16 bits, which is what the CPU actually does in real mode.

What this can and cannot prove
=============================
It proves reachability from the init vector along direct branches. It does NOT prove
that unreached bytes are data: a routine reached only through a computed jump or a
vector installed into the IVT will show as unreached. The output therefore reports
reached and unreached ranges and makes no semantic claim.

    python3 e5010_vga_cfg.py <rom.bin> [outdir]
"""

from __future__ import annotations

import json
import os
import sys
from collections import deque

from capstone import CS_ARCH_X86, CS_MODE_16, Cs

ROM_BASE = 0xC0000

# Opcodes with a one-byte signed displacement.
SHORT_JCC = set(range(0x70, 0x80)) | {0xE0, 0xE1, 0xE2, 0xE3, 0xEB}
# Opcodes with a two-byte signed displacement.
NEAR_BRANCH = {0xE8, 0xE9}


def load(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


def init_vector(rom: bytes) -> int:
    """File offset of the init routine, from the 0xE9 near jump at offset 3."""
    if rom[3] == 0xE9:
        return 6 + int.from_bytes(rom[4:6], "little", signed=True)
    if rom[3] == 0xEA:
        raise SystemExit("far init vector: start offset must be supplied manually")
    raise SystemExit(f"unexpected init opcode 0x{rom[3]:02x}")


def branch_target(offset: int, insn) -> int | None:
    """Real-mode target of a direct branch, or None if this is not one."""
    raw = insn.bytes
    first = raw[0]
    if first in SHORT_JCC:
        rel = int.from_bytes(raw[-1:], "little", signed=True)
    elif first in NEAR_BRANCH:
        rel = int.from_bytes(raw[-2:], "little", signed=True)
    elif first == 0x0F and 0x80 <= raw[1] <= 0x8F:
        rel = int.from_bytes(raw[-2:], "little", signed=True)
    else:
        return None
    return (offset + insn.size + rel) & 0xFFFF


def build_index(rom: bytes, entry: int) -> dict:
    md = Cs(CS_ARCH_X86, CS_MODE_16)

    reached: set[int] = set()
    insn_at: dict[int, tuple[int, str, str]] = {}
    calls: list[int] = []
    jumps: list[int] = []
    worklist = deque([entry])
    visited_starts: set[int] = set()

    while worklist:
        start = worklist.popleft()
        if start in visited_starts or not (0 <= start < len(rom)):
            continue
        visited_starts.add(start)

        for insn in md.disasm(rom[start:], start):
            off = insn.address
            if off in reached:
                break
            reached.add(off)
            insn_at[off] = (insn.size, insn.mnemonic, insn.op_str)

            mnemonic = insn.mnemonic
            if mnemonic in ("ret", "retf", "iret", "hlt"):
                break
            target = branch_target(off, insn)
            if target is not None:
                if mnemonic == "call":
                    calls.append(target)
                else:
                    jumps.append(target)
                worklist.append(target)
                if mnemonic == "jmp":
                    break

    unreached = unreached_ranges(rom, insn_at)
    covered = len(rom) - sum(end - start for start, end in unreached)
    return {
        "entry": entry,
        "instruction_count": len(insn_at),
        "covered_bytes": covered,
        "covered_ratio": round(covered / len(rom), 4),
        "runs": code_runs(sorted(reached)),
        "routine_starts": sorted(visited_starts),
        "call_targets": sorted(set(calls)),
        "jump_targets": sorted(set(jumps)),
        "unreached": unreached,
    }


def unreached_ranges(rom: bytes, insn_at: dict[int, tuple[int, str, str]]) -> list[list[int]]:
    """Ranges of the file that no decoded instruction covers."""
    covered = bytearray(len(rom))
    for off, (size, _, _) in insn_at.items():
        for i in range(off, min(off + size, len(rom))):
            covered[i] = 1
    ranges: list[list[int]] = []
    start = None
    for off, flag in enumerate(covered):
        if not flag and start is None:
            start = off
        elif flag and start is not None:
            ranges.append([start, off])
            start = None
    if start is not None:
        ranges.append([start, len(rom)])
    return ranges


def code_runs(offsets: list[int]) -> list[dict]:
    """Collapse a sorted offset list into contiguous runs."""
    if not offsets:
        return []
    runs = []
    start = previous = offsets[0]
    for off in offsets[1:]:
        if off == previous + 1:
            previous = off
            continue
        runs.append({"start": start, "end": previous})
        start = previous = off
    runs.append({"start": start, "end": previous})
    return runs


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    rom = load(sys.argv[1])
    outdir = sys.argv[2] if len(sys.argv) > 2 else "scratch/e5010_vga_cfg"
    os.makedirs(outdir, exist_ok=True)

    entry = init_vector(rom)
    index = build_index(rom, entry)
    index["file"] = os.path.abspath(sys.argv[1])
    index["size"] = len(rom)
    index["entry_runtime"] = f"{ROM_BASE + entry:#07x}"

    with open(os.path.join(outdir, "index.json"), "w", encoding="utf-8") as handle:
        json.dump(index, handle, indent=2)

    print(f"file        {index['file']}")
    print(f"size        {index['size']} bytes")
    print(f"entry       file 0x{entry:04X}  runtime {index['entry_runtime']}")
    print(f"reached     {index['instruction_count']} instructions, "
          f"{index['covered_bytes']} bytes = {index['covered_ratio'] * 100:.1f} %")
    print(f"runs        {len(index['runs'])}")
    print(f"routines    {len(index['routine_starts'])}")
    print(f"call tgt    {len(index['call_targets'])}")
    print(f"jump tgt    {len(index['jump_targets'])}")
    print()
    print("largest reached runs:")
    for run in sorted(index["runs"], key=lambda r: r["end"] - r["start"], reverse=True)[:8]:
        print(f"  0x{run['start']:04X}..0x{run['end']:04X}  {run['end'] - run['start'] + 1:6d} bytes")
    print()
    print("largest unreached ranges:")
    for start, end in sorted(index["unreached"], key=lambda r: r[1] - r[0], reverse=True)[:8]:
        print(f"  0x{start:04X}..0x{end - 1:04X}  {end - start:6d} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
