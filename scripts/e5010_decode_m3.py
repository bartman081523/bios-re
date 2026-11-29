#!/usr/bin/env python3
"""Phoenix decodeM3 (LZSS variant) in Python, with an honest success test.

Source of the algorithm: toolkit/phnxdeco/phnxdeco-0.33.orig/src/phnxfunc.c,
function decodeM3. Reimplemented here so it can be applied at arbitrary offsets
and scored, instead of relying on phnxdeco's module table - which is empty for
this TrustedCore build even though it counts 34 modules.

Algorithm as in the C original:
    buffer[0x1000] zeroed, Index=0xFEE, DX=0, bit flags MSB-first
    bit set   -> literal byte: emit, buffer[Index++] = byte
    bit clear -> two bytes: Index = b0 | ((b1 & 0xF0) << 4); Loop = (b1 & 0x0F) + 3
                 copy Loop bytes from buffer[Index++], also appending to buffer
A compressed stream that decodes correctly produces mostly printable text and
x86 code; a wrong offset produces noise. That difference is the test.
"""
import sys

def decode_m3(data, limit=262144):
    buf = bytearray(0x1000)
    out = bytearray()
    index = 0xFEE
    pos = 0
    n = len(data)
    dx = 0
    while pos < n and len(out) < limit:
        dx >>= 1
        if (dx & 0x100) == 0:
            if pos >= n:
                break
            dx = 0xFF00 + data[pos]
            pos += 1
        if dx & 1:
            if pos >= n:
                break
            b = data[pos]
            pos += 1
            out.append(b)
            buf[index] = b
            index = (index + 1) & 0xFFF
            continue
        if pos + 1 >= n:
            break
        b0 = data[pos]
        b1 = data[pos + 1]
        pos += 2
        index = b0 | ((b1 & 0xF0) << 4)
        loop = (b1 & 0x0F) + 3
        i2 = index  # Index2 is the write cursor, initialised to Index
        # In the C code Index2 = Index before Index is overwritten; the copy
        # reads from Index and writes to Index2, both advancing.
        for _ in range(loop):
            b = buf[index]
            index = (index + 1) & 0xFFF
            out.append(b)
            buf[i2] = b
            i2 = (i2 + 1) & 0xFFF
    return bytes(out)


def score(b):
    """Fraction printable, and how much it looks like real firmware text."""
    if not b:
        return 0.0, 0
    printable = sum(1 for c in b if 32 <= c < 127 or c in (9, 10, 13)) / len(b)
    # Count runs of >= 6 printable chars, a good signal for real strings.
    runs = 0
    cur = 0
    for c in b:
        if 32 <= c < 127:
            cur += 1
        else:
            if cur >= 6:
                runs += 1
            cur = 0
    if cur >= 6:
        runs += 1
    return printable, runs


if __name__ == "__main__":
    path = sys.argv[1]
    d = open(path, "rb").read()
    print("image: %s (%d bytes)" % (path, len(d)))

    # Candidate entry points: everything phnxdeco mentioned, plus the module
    # directory end, plus a sweep to avoid trusting any single guess.
    cands = [0x790A5, 0x7B5C3, 0x7780D, 0x70000, 0x60000, 0x78000]
    print()
    print("%-9s %-9s %-8s %s" % ("offset", "outlen", "print", "runs>=6"))
    print("-" * 46)
    best = None
    for off in cands:
        out = decode_m3(d[off:])
        p, r = score(out)
        print("0x%05x  %-9d %-8.3f %d" % (off, len(out), p, r))
        if best is None or r > best[2]:
            best = (off, out, r)

    # Sweep the whole image in 4 KiB steps; the real module start should stand
    # out sharply rather than by a hair.
    print()
    print("=== sweep, 4 KiB steps, top 12 by string runs ===")
    results = []
    for off in range(0, len(d) - 0x8000, 0x1000):
        out = decode_m3(d[off:], limit=65536)
        p, r = score(out)
        results.append((r, p, off, len(out)))
    results.sort(reverse=True)
    for r, p, off, ln in results[:12]:
        print("  0x%05x  runs=%-4d print=%.3f outlen=%d" % (off, r, p, ln))
