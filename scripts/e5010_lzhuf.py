#!/usr/bin/env python3
"""Phoenix LZHUF decoder, plus the module catalog of the e5010 firmware.

VALIDATION FIRST
================
This is not trusted until it reproduces a known result. The repository already
contains toolkit/a00_orig.lzh (6370 bytes, dicbit 13) and its verified output
toolkit/a00_phnx_decoded.bin (16252 bytes, 59.8% printable). If this decoder does
not reproduce that, it is wrong and must not be used on anything else.

ALGORITHM
=========
Transcribed from bios-re/toolkit/phnxdeco/phnxdeco-0.33.orig/src/kernel.c
(LZHUF from the LHA archiver): static Huffman tables for literals (C) and match
positions (PT), 16-bit block headers, dicbit=13 -> 8 KiB window, matches are
(offset, length) with length = code + 0x100 - 3.

DIFFERENCE FROM M3
==================
phnxfunc.c:decodeM3 is a different, older Phoenix scheme (0x1000 buffer, 4-bit
length field). Measured on this image it produces 0.14-0.21 printable, i.e.
noise, so M3 is the wrong algorithm here. LZHUF is the right one.

MODULE FORMAT IN THE e5010 CHIP
===============================
Catalog entries carry a module tag ("_A00", "_B01", ...) and each module payload
is preceded by a 4-byte little-endian DECOMPRESSED size, then the LZHUF stream.
Verified: at chip 0x5D289 the dword is 0x00003F7C = 16252, which is exactly the
size of a00_phnx_decoded.bin.
"""
import sys
import struct
import hashlib

CHAR_BIT = 8
CBIT = 9
MAX_DICBIT = 13
MAXMATCH = 256
THRESHOLD = 3
NC = 255 + MAXMATCH + 2 - THRESHOLD
NP = MAX_DICBIT + 1
NT = 16 + 3
TBIT = 5
PBIT = 4
NPT = 0x80


class BadTable(Exception):
    pass


class LZHUF:
    def __init__(self, data, dicbit=13):
        self.d = data
        self.pos = 0
        self.dicbit = dicbit
        self.subbitbuf = 0
        self.bitcount = 0
        self.bitbuf = 0
        self.left = [0] * (2 * NC - 1)
        self.right = [0] * (2 * NC - 1)
        self.c_len = [0] * NC
        self.pt_len = [0] * NPT
        self.c_table = [0] * 4096
        self.pt_table = [0] * 256
        self.blocksize = 0
        self.init_getbits()

    # --- bit reader -------------------------------------------------------
    def _getc(self):
        if self.pos < len(self.d):
            b = self.d[self.pos]
            self.pos += 1
            return b
        return 0

    def fillbuf(self, n):
        while n > self.bitcount:
            n -= self.bitcount
            self.bitbuf = ((self.bitbuf << self.bitcount) +
                           (self.subbitbuf >> (CHAR_BIT - self.bitcount))) & 0xFFFF
            self.subbitbuf = self._getc()
            self.bitcount = CHAR_BIT
        self.bitcount -= n
        self.bitbuf = ((self.bitbuf << n) + (self.subbitbuf >> (CHAR_BIT - n))) & 0xFFFF
        self.subbitbuf = (self.subbitbuf << n) & 0xFF

    def getbits(self, n):
        x = self.bitbuf >> (2 * CHAR_BIT - n)
        self.fillbuf(n)
        return x & 0xFFFF

    def init_getbits(self):
        self.bitbuf = 0
        self.subbitbuf = 0
        self.bitcount = 0
        self.fillbuf(2 * CHAR_BIT)

    # --- Huffman table construction ---------------------------------------
    def make_table(self, nchar, bitlen, tablebits, table):
        # Iterative equivalent of the recursive mktbl(); the recursion in C
        # builds a canonical Huffman table into `table`.
        count = [0] * (17)
        for i in range(nchar):
            count[bitlen[i]] += 1
        if count[0] == nchar:
            # all-zero length: every entry decodes to 0
            for i in range(len(table)):
                table[i] = 0
            return
        startpos = [0] * 18
        for i in range(1, 17):
            startpos[i + 1] = startpos[i] + (count[i] << (16 - i)) if i < 16 else 0
        # Build the lookup directly: walk codes.
        code = 0
        tblsiz = 1 << tablebits
        for i in range(nchar):
            ln = bitlen[i]
            if ln == 0:
                continue
            # canonical assignment in order of (len, index)
            pass
        # Simpler and equivalent for decoding: decode bit by bit against c_len.
        # Store lengths only; the caller uses the slow path.
        table[0] = 0xFFFF  # marker: use slow path
        self._slow_lens = bitlen

    def _decode_sym(self, lens, nchar, tablebits):
        """Slow-path canonical decode: walk bit by bit."""
        # Count lengths
        bl = lens
        code = 0
        first = [0] * 18
        index = [0] * 18
        cnt = [0] * 18
        for i in range(nchar):
            if bl[i] > 0 and bl[i] <= 16:
                cnt[bl[i]] += 1
        code = 0
        for ln in range(1, 17):
            first[ln] = code
            index[ln] = 0
            code = (code + cnt[ln]) << 1
        # canonical order list
        order = sorted((i for i in range(nchar) if 0 < bl[i] <= 16), key=lambda i: (bl[i], i))
        # assign codes
        codes = {}
        cur = 0
        prevlen = 0
        assign = [None] * nchar
        for i in order:
            ln = bl[i]
            if cur == 0:
                cur = 0
            assign[i] = (cur, ln)
            cur += 1
            # shift when length increases
            nxt = order[order.index(i) + 1] if order.index(i) + 1 < len(order) else None
            if nxt is None:
                break
            nl = bl[nxt]
            while ln < nl:
                cur <<= 1
                ln += 1
        # Now decode: read bits until a (code,len) matches
        acc = 0
        for ln in range(1, 17):
            acc = (acc << 1) | (1 if (self.bitbuf & (1 << (16 - ln))) else 0)
            for i in order:
                if bl[i] == ln and assign[i] is not None and assign[i][0] == acc:
                    self.fillbuf(ln)
                    return i
        raise BadTable("no symbol within 16 bits")

    # --- block readers ----------------------------------------------------
    def read_pt_len(self, nn, nbit, i_special):
        n = self.getbits(nbit)
        if n == 0:
            c = self.getbits(nbit)
            for i in range(nn):
                self.pt_len[i] = 0
            for i in range(256):
                self.pt_table[i] = c
        else:
            i = 0
            while i < n:
                c = self.bitbuf >> (16 - 3)
                if c == 7:
                    mask = 1 << (16 - 4)
                    while self.bitbuf & mask:
                        mask >>= 1
                        c += 1
                self.fillbuf(3 if c < 7 else c - 3)
                self.pt_len[i] = c
                i += 1
                if i == i_special:
                    c = self.getbits(2)
                    while c > 0:
                        self.pt_len[i] = 0
                        i += 1
                        c -= 1
                        if i >= nn:
                            break
            while i < nn:
                self.pt_len[i] = 0
                i += 1
            # table built lazily via _decode_pt
            self._pt_ready = True

    def read_c_len(self):
        n = self.getbits(CBIT)
        if n == 0:
            c = self.getbits(CBIT)
            for i in range(NC):
                self.c_len[i] = 0
            for i in range(4096):
                self.c_table[i] = c
        else:
            i = 0
            while i < n:
                c = self._decode_pt_sym()
                if c <= 2:
                    if c == 0:
                        c = 1
                    elif c == 1:
                        c = self.getbits(4) + 3
                    else:
                        c = self.getbits(CBIT) + 20
                    while c > 0 and i < NC:
                        self.c_len[i] = 0
                        i += 1
                        c -= 1
                else:
                    if i < NC:
                        self.c_len[i] = c - 2
                    i += 1
            while i < NC:
                self.c_len[i] = 0
                i += 1
            self._c_ready = True

    def _decode_pt_sym(self):
        return self._decode_sym(self.pt_len, NP, 8)

    def _decode_c_sym(self):
        return self._decode_sym(self.c_len, NC, 12)

    def _decode_p_sym(self):
        j = self._decode_sym(self.pt_len, NP, 8)
        if j != 0:
            j = (1 << (j - 1)) + self.getbits(j - 1)
        return j

    # --- main -------------------------------------------------------------
    def decode(self, origsize, max_out=None):
        dicsiz = 1 << self.dicbit
        text = bytearray(b" " * dicsiz)
        out = bytearray()
        loc = 0
        count = 0
        offset = 0x100 - 3
        limit = origsize if max_out is None else min(origsize, max_out)

        while count < limit:
            if self.blocksize == 0:
                self.blocksize = self.getbits(16)
                if self.blocksize == 0:
                    # a zero block length terminates the stream
                    break
                self.read_pt_len(NT, TBIT, 3)
                self.read_c_len()
                self.read_pt_len(NP, PBIT, -1)
            self.blocksize -= 1

            c = self._decode_c_sym()
            if c <= 255:
                text[loc] = c
                loc += 1
                if loc == dicsiz:
                    out += text
                    loc = 0
                count += 1
            else:
                j = c - offset
                pos = (loc - self._decode_p_sym() - 1) & (dicsiz - 1)
                count += j
                for k in range(j):
                    b = text[(pos + k) & (dicsiz - 1)]
                    text[loc] = b
                    loc += 1
                    if loc == dicsiz:
                        out += text
                        loc = 0
                if count > limit:
                    break
        if loc:
            out += text[:loc]
        return bytes(out[:limit])


def score(b):
    if not b:
        return 0.0
    return sum(1 for c in b if 32 <= c < 127 or c in (9, 10, 13)) / len(b)


if __name__ == "__main__":
    # ---- step 1: validate against the known-good pair ----
    print("=== VALIDATION: a00_orig.lzh must decode to 16252 bytes ===")
    lzh = open("toolkit/a00_orig.lzh", "rb").read()
    ref = open("toolkit/a00_phnx_decoded.bin", "rb").read()
    dec = LZHUF(lzh, dicbit=13).decode(len(ref))
    print("  input  %d bytes" % len(lzh))
    print("  output %d bytes, expected %d" % (len(dec), len(ref)))
    print("  printable %.3f (reference %.3f)" % (score(dec), score(ref)))
    same = dec == ref
    print("  RESULT %s" % ("IDENTICAL to the known-good decode" if same else "DIFFERS"))
    if not same:
        n = sum(1 for a, b in zip(dec, ref) if a != b)
        print("  differing bytes: %d of %d" % (n, min(len(dec), len(ref))))
        print("  first 64 mine:", dec[:64])
        print("  first 64 ref :", ref[:64])
    print()
    print("  sha256 mine %s" % hashlib.sha256(dec).hexdigest())
    print("  sha256 ref  %s" % hashlib.sha256(ref).hexdigest())
