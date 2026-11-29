#!/usr/bin/env python3
"""
Phoenix LZHUF encoder — the missing counterpart to the verified decoder.

Why this exists
===============
The decoder in rea is byte-exact against an independent C implementation, but there
was no encoder anywhere: not in bios-re, not in rea. Without one, a modified 64000-byte
VGA ROM cannot be put back into module _R00, and any "GPU firmware upgrade" stops at a
dead end. This file proves the format is understood in both directions.

Format, as the decoder reads it
===============================
Per block:
    16 bits                     block length (payload symbols in this block)
    pt_len over NT=19 (TBIT=5)  code lengths for the code-length alphabet
    c_len over NC=510 (CBIT=9)  code lengths for the literal/match alphabet
    pt_len over NP=14 (PBIT=4)  code lengths for the position alphabet
    symbols                     literal (0..255) or match (256..509 => length 3..256)

The two pt_len descriptions share one serialisation (`pt_len` coding): a value <= 6
costs 3 bits; a larger value c costs c-3 bits as (c-4) ones followed by a zero. The
decoder additionally reads a 2-bit count of extra zeros after position 3 of the first
table and never for the position table.

c_len is described through the 19-symbol alphabet, where symbols 0..2 introduce zero
runs (1; 3..18; 20..531) and symbols 3..18 mean a code length of symbol-2.

THE CONSTRAINT THAT MATTERS: the decoder's table builder demands that the code is
complete (Kraft sum exactly 1), otherwise it raises "codeword != table size". Huffman
lengths from a real tree satisfy that; a hand-picked length assignment does not.

    python3 e5010_lzhuf_encode.py encode <in> <out> [blocksize]
    python3 e5010_lzhuf_encode.py roundtrip <plain> [blocksize]
"""

from __future__ import annotations

import heapq
import sys

NC, NP, NT = 510, 14, 19
CBIT, PBIT, TBIT = 9, 4, 5
MAXMATCH, THRESHOLD = 256, 3
DICSIZ = 1 << 13
OFFSET = 0x100 - THRESHOLD  # 253: c - OFFSET is the match length

SHORT_EXTRA = None  # documentation anchor


class BitWriter:
    def __init__(self) -> None:
        self.out = bytearray()
        self.acc = 0
        self.nbits = 0

    def put(self, count: int, value: int) -> None:
        """Write `count` bits, most significant first (the decoder's order)."""
        if count <= 0:
            return
        value &= (1 << count) - 1
        self.acc = (self.acc << count) | value
        self.nbits += count
        while self.nbits >= 8:
            self.nbits -= 8
            self.out.append((self.acc >> self.nbits) & 0xFF)
        self.acc &= (1 << self.nbits) - 1

    def flush(self) -> bytes:
        if self.nbits:
            self.out.append((self.acc << (8 - self.nbits)) & 0xFF)
            self.acc = 0
            self.nbits = 0
        return bytes(self.out)


def huffman_lengths(freqs: list[int]) -> list[int]:
    """
    Canonical Huffman code lengths for the symbols with non-zero frequency.

    Lengths from a real Huffman tree always satisfy Kraft == 1, which is what the
    decoder's table builder verifies. Pathological distributions can push the depth
    past 16, and the format cannot express a length above 16, so the frequencies are
    halved and the tree rebuilt until every length fits. Halving keeps the ordering
    and therefore still yields a complete code.
    """
    lengths = [0] * len(freqs)
    used = [i for i, f in enumerate(freqs) if f > 0]
    if not used:
        return lengths
    if len(used) == 1:
        # A single used symbol gives a tree with one leaf and no bits. Encoding it as
        # a 1-bit code together with a never-emitted second symbol keeps the code
        # complete without the degenerate uniform-table path.
        used.append((used[0] + 1) % len(freqs))
        freqs = list(freqs)
        freqs[used[1]] = 1

    working = list(freqs)
    while True:
        depth = _tree_depths(working)
        if max(depth.values()) <= 16:
            for symbol, value in depth.items():
                lengths[symbol] = value
            return lengths
        working = [(value + 1) >> 1 for value in working]


def _tree_depths(freqs: list[int]) -> dict[int, int]:
    heap = [(f, i, [i]) for i, f in enumerate(freqs) if f > 0]
    heapq.heapify(heap)
    if len(heap) == 1:
        return {heap[0][2][0]: 1}
    counter = len(freqs)
    depths: dict[int, int] = {}
    while len(heap) > 1:
        fa, _, sa = heapq.heappop(heap)
        fb, _, sb = heapq.heappop(heap)
        for symbol in sa:
            depths[symbol] = depths.get(symbol, 0) + 1
        for symbol in sb:
            depths[symbol] = depths.get(symbol, 0) + 1
        heapq.heappush(heap, (fa + fb, counter, sa + sb))
        counter += 1
    return depths


def canonical_codes(lengths: list[int]) -> dict[int, tuple[int, int]]:
    """symbol -> (code, length), assigned shortest-first then by symbol order."""
    codes: dict[int, tuple[int, int]] = {}
    code = 0
    for length in range(1, 17):
        for symbol, value in enumerate(lengths):
            if value == length:
                codes[symbol] = (code, length)
                code += 1
        code <<= 1
    return codes


def put_pt_len(writer: BitWriter, lengths: list[int], nbit: int, i_special: int) -> None:
    """Serialise one code-length table (used for both pt tables)."""
    last = max((i for i, value in enumerate(lengths) if value), default=-1)
    n = last + 1
    writer.put(nbit, n)
    if n == 0:
        writer.put(nbit, 0)
        return
    i = 0
    while i < n:
        value = lengths[i]
        i += 1
        if value <= 6:
            writer.put(3, value)
        else:
            # (value-4) ones followed by a zero = value-3 bits
            writer.put(value - 3, ((1 << (value - 4)) - 1) << 1)
        if i == i_special:
            zeros = 0
            while i + zeros < n and lengths[i + zeros] == 0:
                zeros += 1
            zeros = min(zeros, 3)
            # 2 bits encode the count directly (decoder does while (--c >= 0))
            writer.put(2, zeros)
            i += zeros


def put_c_len(writer: BitWriter, lengths: list[int], pt_codes: dict[int, tuple[int, int]]) -> None:
    """Serialise the literal/match table through the 19-symbol alphabet."""
    last = max((i for i, value in enumerate(lengths) if value), default=-1)
    n = last + 1
    writer.put(CBIT, n)
    if n == 0:
        writer.put(CBIT, 0)
        return
    i = 0
    pending: list[tuple[int, int | None]] = []

    def emit(symbol: int, extra_bits: int = 0, extra: int = 0) -> None:
        code, length = pt_codes[symbol]
        writer.put(length, code)
        if extra_bits:
            writer.put(extra_bits, extra)

    while i < n:
        if lengths[i] != 0:
            emit(lengths[i] + 2)
            i += 1
            continue
        run = 0
        while i + run < n and lengths[i + run] == 0:
            run += 1
        remaining = run
        while remaining > 0:
            if remaining == 1:
                emit(0)
                remaining -= 1
            elif 3 <= remaining <= 18:
                emit(1, 4, remaining - 3)
                remaining = 0
            elif remaining >= 20:
                chunk = min(remaining, 20 + 511)
                emit(2, CBIT, chunk - 20)
                remaining -= chunk
            else:
                # 2 and 19 have no single-symbol form; split into representable parts.
                emit(0)
                remaining -= 1
        i += run


def encode(plain: bytes, blocksize: int = 0x8000) -> bytes:
    writer = BitWriter()
    text = bytearray(b"\x20" * DICSIZ)  # decoder initialises the dictionary to spaces
    loc = 0
    pos = 0

    while pos < len(plain):
        size = min(blocksize, len(plain) - pos)
        block = plain[pos : pos + size]

        lengths_and_symbols = _tokenise(block, text, loc)
        symbols = [s for s, _, _ in lengths_and_symbols]

        c_freq = [0] * NC
        p_freq = [0] * NP
        for symbol, distance, _ in lengths_and_symbols:
            c_freq[symbol] += 1
            if symbol > 255:
                p_freq[_position_symbol(distance)] += 1

        c_len = huffman_lengths(c_freq)
        p_len = huffman_lengths(p_freq)

        # The c_len array is itself compressed, so its description needs a third table.
        pt_freq = _c_len_symbol_freq(c_len)
        t_len = huffman_lengths(pt_freq)

        # The block length counts SYMBOLS, not bytes: the decoder decrements its
        # counter once per decodeC() and only then starts a new block.
        writer.put(16, len(lengths_and_symbols))
        put_pt_len(writer, t_len, TBIT, 3)
        put_c_len(writer, c_len, canonical_codes(t_len))
        put_pt_len(writer, p_len, PBIT, -1)

        c_codes = canonical_codes(c_len)
        p_codes = canonical_codes(p_len)
        for symbol, distance, _ in lengths_and_symbols:
            code, length = c_codes[symbol]
            writer.put(length, code)
            if symbol > 255:
                psym = _position_symbol(distance)
                code, length = p_codes[psym]
                writer.put(length, code)
                if psym:
                    writer.put(psym - 1, distance - (1 << (psym - 1)))

        pos += size

    return writer.flush()


def _position_symbol(distance: int) -> int:
    """Inverse of the decoder's exponent/mantissa position coding."""
    return distance.bit_length()


def _c_len_symbol_freq(c_len: list[int]) -> list[int]:
    """Frequencies of the symbols that would describe c_len, for building t_len."""
    freq = [0] * NT
    last = max((i for i, value in enumerate(c_len) if value), default=-1)
    n = last + 1
    i = 0
    while i < n:
        if c_len[i] != 0:
            freq[c_len[i] + 2] += 1
            i += 1
            continue
        run = 0
        while i + run < n and c_len[i + run] == 0:
            run += 1
        remaining = run
        while remaining > 0:
            if remaining == 1:
                freq[0] += 1
                remaining = 0
            elif 3 <= remaining <= 18:
                freq[1] += 1
                remaining = 0
            elif remaining >= 20:
                freq[2] += 1
                remaining -= min(remaining, 531)
            else:
                freq[0] += 1
                remaining -= 1
        i += run
    return freq


def _tokenise(block: bytes, text: bytearray, loc: int) -> list[tuple[int, int, int]]:
    """
    Greedy longest-match tokenisation against the already-emitted dictionary.

    Returns (symbol, distance, length). A literal is symbol=byte, distance=0. A match
    of length L uses symbol = L + OFFSET and distance = distance-1 as the decoder
    computes it.
    """
    tokens: list[tuple[int, int, int]] = []
    i = 0
    n = len(block)
    # Simple hash chains over the input seen so far. Correctness does not depend on
    # match quality; this only keeps the output close to the original ratio.
    chains: dict[int, list[int]] = {}

    def key(at: int) -> int:
        return (block[at] << 16) | (block[at + 1] << 8) | block[at + 2]

    while i < n:
        best_len = 0
        best_dist = 0
        if i + THRESHOLD <= n:
            candidates = chains.get(key(i), [])
            for start in reversed(candidates[-64:]):
                distance = i - start
                if distance <= 0 or distance > DICSIZ - 1:
                    continue
                length = 0
                limit = min(MAXMATCH, n - i)
                while length < limit and block[start + length] == block[i + length]:
                    length += 1
                if length > best_len and length >= THRESHOLD:
                    best_len = length
                    best_dist = distance
                    if length == MAXMATCH:
                        break

        if best_len >= THRESHOLD:
            tokens.append((best_len + OFFSET, best_dist - 1, best_len))
            for k in range(best_len):
                at = i + k
                if at + 3 <= n:
                    chains.setdefault(key(at), []).append(at)
                text[loc] = block[at]
                loc = (loc + 1) % DICSIZ
            i += best_len
        else:
            tokens.append((block[i], 0, 1))
            if i + 3 <= n:
                chains.setdefault(key(i), []).append(i)
            text[loc] = block[i]
            loc = (loc + 1) % DICSIZ
            i += 1
    return tokens


def main() -> int:
    import importlib.util
    import os

    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location(
        "dec", os.path.join("/run/media/julian/ML6/rea/scratch/e5010/lzhuf-correct.cjs")
    )
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    command = sys.argv[1]

    if command == "encode":
        plain = open(sys.argv[2], "rb").read()
        blocksize = int(sys.argv[4]) if len(sys.argv) > 4 else 0x8000
        packed = encode(plain, blocksize)
        open(sys.argv[3], "wb").write(packed)
        print(f"input   {len(plain)}")
        print(f"output  {len(packed)}  ratio {len(packed) / len(plain):.3f}")
        return 0

    if command == "roundtrip":
        plain_path = sys.argv[2]
        blocksize = int(sys.argv[3]) if len(sys.argv) > 3 else 0x8000
        plain = open(plain_path, "rb").read()
        packed = encode(plain, blocksize)
        print(f"plain   {len(plain)}")
        print(f"packed  {len(packed)}  ratio {len(packed) / len(plain):.3f}")
        # Decode with the verified decoder, driven through node so the exact same
        # implementation the project ships is what validates the encoder.
        import subprocess
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".lzh", delete=False) as handle:
            handle.write(packed)
            packed_path = handle.name
        script = f"""
const fs=require('fs');
const {{decodeLzhuf}}=require('/run/media/julian/ML6/rea/scratch/e5010/lzhuf-correct.cjs');
const packed=fs.readFileSync({packed_path!r});
const out=decodeLzhuf(packed, {len(plain)});
fs.writeFileSync({packed_path!r}+'.dec', out);
console.log('decoded', out.length);
"""
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        if result.returncode != 0:
            print("DECODE FAILED")
            print(result.stdout)
            print(result.stderr[:3000])
            return 1
        decoded = open(packed_path + ".dec", "rb").read()
        print(result.stdout.strip())
        same = decoded == plain
        print(f"identical: {same}")
        if not same:
            for i, (a, b) in enumerate(zip(plain, decoded)):
                if a != b:
                    print(f"first difference at {i}: {a:#04x} != {b:#04x}")
                    break
            print(f"lengths {len(plain)} vs {len(decoded)}")
        return 0 if same else 1

    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
