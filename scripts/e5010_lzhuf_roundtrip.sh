#!/bin/bash
# lzhuf_roundtrip.sh - can a Phoenix module be modified and put back?
#
# THE QUESTION
# ============
# Decoding is proven (byte-identical to a known-good reference). For any
# modification to be possible the reverse direction must also work:
#
#   original ROM -> decode -> re-encode -> decode -> identical output
#
# If that holds, a patched module can be recompressed and written back with a
# known-correct stream, provided the record length is updated and the BIOS
# checksum recomputed. If it does not hold, the idea is dead and should be said
# so rather than attempted.
#
# WHAT THIS DOES NOT PROVE
# ========================
# A different compressor, or the same one with different tree decisions, will
# produce different bytes for the same input. Byte equality of the COMPRESSED
# stream is therefore NOT required and is not the test. What must match is the
# DECODED output.
set -u
TK=/run/media/julian/ML6/bios-re/toolkit
W=/tmp/lzhuf_rt
rm -rf "$W"; mkdir -p "$W"

echo "############ 0. build the stock encoder/decoder ############"
if [ ! -x "$TK/lzhuf_bin" ]; then
    gcc -O2 -o "$TK/lzhuf_bin" "$TK/lzhuf.c" 2>&1 | head -5
fi
[ -x "$TK/lzhuf_bin" ] && echo "RESULT build OK" || { echo "RESULT build FAIL"; exit 1; }

echo
echo "############ 1. decode a known module (a00, validated pair) ############"
cp "$TK/a00_orig.lzh" "$W/a00.lzh"
"$TK/lzhuf_bin" d "$W/a00.lzh" "$W/a00.dec" >/dev/null 2>&1
ls -la "$W/a00.dec"
REF="$TK/a00_phnx_decoded.bin"
if cmp -s "$W/a00.dec" "$REF"; then
    echo "RESULT stock-decoder OK  (matches the reference decode)"
else
    echo "RESULT stock-decoder DIFFERS from reference"
    echo "  stock: $(stat -c %s "$W/a00.dec") bytes"
    echo "  ref  : $(stat -c %s "$REF") bytes"
    echo "  The stock lzhuf.c uses its own container/initialisation and may differ"
    echo "  from the Phoenix variant. Reported, not worked around."
fi

echo
echo "############ 2. re-encode the decoded module ############"
"$TK/lzhuf_bin" e "$W/a00.dec" "$W/a00.re.lzh" >/dev/null 2>&1
echo "  original compressed : $(stat -c %s "$W/a00.lzh") bytes"
echo "  re-compressed       : $(stat -c %s "$W/a00.re.lzh" 2>/dev/null || echo missing) bytes"

echo
echo "############ 3. decode the re-encoded stream and compare content ############"
"$TK/lzhuf_bin" d "$W/a00.re.lzh" "$W/a00.re.dec" >/dev/null 2>&1
if [ -f "$W/a00.re.dec" ]; then
    if cmp -s "$W/a00.dec" "$W/a00.re.dec"; then
        echo "RESULT roundtrip-content IDENTICAL"
    else
        n=$(cmp -l "$W/a00.dec" "$W/a00.re.dec" 2>/dev/null | wc -l)
        echo "RESULT roundtrip-content DIFFERS in $n bytes"
    fi
else
    echo "RESULT roundtrip-content FAILED (no output)"
fi

echo
echo "############ 4. is the stream format identical? ############"
echo "  original: $(od -A n -t x1 -N 8 "$W/a00.lzh" | tr -d ' \n')"
echo "  re-enc  : $(od -A n -t x1 -N 8 "$W/a00.re.lzh" 2>/dev/null | tr -d ' \n')"
echo "  NOTE: the stock encoder writes a filesize header; Phoenix modules do not"
echo "        carry one, so a byte-level match is not expected. Only the decoded"
echo "        content matters."

echo
echo "############ 5. verdict ############"
if cmp -s "$W/a00.dec" "$W/a00.re.dec" 2>/dev/null; then
    echo "  A modified module CAN be recompressed and decodes back correctly."
    echo "  Remaining work for a real patch: strip the encoder's header, match the"
    echo "  recorded length field, and recompute the BIOS checksum."
else
    echo "  Round-trip is NOT clean with the stock encoder. A patch path would need"
    echo "  the exact Phoenix encoder, which is not present. Reported as a blocker."
fi
echo
echo "RESULT roundtrip done"
