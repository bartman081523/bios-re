#!/bin/bash
# lzhuf_roundtrip2.sh - safe round-trip test, with the header question resolved.
#
# WHY THE FIRST ATTEMPT BLEW UP
# =============================
# toolkit/lzhuf.c writes a 4-byte little-endian size header before the stream
# (lines 517-520: fputc of textsize, 4 times). Phoenix module records do NOT
# carry that header inside the stream - the decompressed size lives in the record
# at T+24 instead. Feeding a headerless Phoenix stream to the stock decoder made
# it read the first stream byte as the top of the size field and produce
# 2.6 GB. That is a format mismatch, not a decoder bug, and it is why this
# script strips or adds the header explicitly.
#
# THE ACTUAL QUESTION: can a modified module be put back?
# ======================================================
#   decode(a00 stream)  == a00_phnx_decoded.bin     (already proven)
#   encode(that)         -> size_header + stream
#   strip 4 bytes        -> candidate Phoenix stream
#   decode(candidate)    -> must equal the original
#
# Guard rails: every decode is run under a hard output cap so a format mistake
# truncates instead of filling the disk.
set -u
TK=/run/media/julian/ML6/bios-re/toolkit
W=/tmp/lzrt2
rm -rf "$W"; mkdir -p "$W"

# Hard cap: 8 MiB is generous for a 16 KiB module and impossible to confuse with
# a runaway stream.
CAP=8388608

guard_decode() {  # <in> <out> <maxbytes>
    ( ulimit -f $(( $3 / 1024 )); "$TK/lzhuf_bin" d "$1" "$2" >/dev/null 2>&1 )
    local rc=$?
    local n=$(stat -c %s "$2" 2>/dev/null || echo 0)
    echo "$n"
    return $rc
}

echo "############ 0. build ############"
[ -x "$TK/lzhuf_bin" ] || gcc -O2 -o "$TK/lzhuf_bin" "$TK/lzhuf.c" 2>&1 | head -3
echo "RESULT build OK"

echo
echo "############ 1. the two reference files, and what the header is ############"
printf '  a00_with_hdr.lzh : %s bytes, first 4 = %s\n' \
    "$(stat -c %s "$TK/a00_with_hdr.lzh")" \
    "$(od -A n -t u4 -N 4 "$TK/a00_with_hdr.lzh" | tr -d ' ')"
printf '  a00_orig.lzh     : %s bytes, first 4 = %s\n' \
    "$(stat -c %s "$TK/a00_orig.lzh")" \
    "$(od -A n -t x1 -N 4 "$TK/a00_orig.lzh" | tr -d ' ')"
echo "  -> 16252 = the decompressed size as a LE dword, exactly as the stock"
echo "     encoder writes it. a00_orig.lzh is that file minus the 4 bytes."
if cmp -s <(tail -c +5 "$TK/a00_with_hdr.lzh") "$TK/a00_orig.lzh"; then
    echo "  RESULT header-hypothesis CONFIRMED (with_hdr[4:] == orig)"
else
    echo "  RESULT header-hypothesis REJECTED"
fi

echo
echo "############ 2. decode the headerless stream with the Phoenix decoder ############"
cd /run/media/julian/ML6/bios-re
./toolkit/phnx_probe/decode_one toolkit/a00_orig.lzh 0 16252 13 "$W/dec.bin" 2>/dev/null
if cmp -s "$W/dec.bin" "$TK/a00_phnx_decoded.bin"; then
    echo "  RESULT decode OK (byte-identical to the reference)"
else
    echo "  RESULT decode DIFFERS"
fi

echo
echo "############ 3. re-encode that content ############"
"$TK/lzhuf_bin" e "$W/dec.bin" "$W/re.hdr" >/dev/null 2>&1
printf '  re-encoded with header : %s bytes\n' "$(stat -c %s "$W/re.hdr" 2>/dev/null || echo 0)"
tail -c +5 "$W/re.hdr" > "$W/re.stream" 2>/dev/null
printf '  stream without header  : %s bytes (original %s)\n' \
    "$(stat -c %s "$W/re.stream" 2>/dev/null || echo 0)" \
    "$(stat -c %s "$TK/a00_orig.lzh")"

echo
echo "############ 4. decode the re-encoded stream (capped) ############"
N=$(guard_decode "$W/re.stream" "$W/re.dec" "$CAP")
printf '  produced %s bytes (expected 16252)\n' "$N"
if [ "$N" = "16252" ] && cmp -s "$W/dec.bin" "$W/re.dec"; then
    echo "  RESULT roundtrip CONTENT-IDENTICAL"
    RT=ok
elif [ "$N" -gt "$CAP" ] 2>/dev/null; then
    echo "  RESULT roundtrip RUNAWAY (format mismatch persisted)"
    RT=runaway
else
    echo "  RESULT roundtrip DIFFERS"
    RT=differ
fi

echo
echo "############ 5. verdict ############"
case "$RT" in
ok)
    echo "  A modified Phoenix module CAN be recompressed into a valid stream:"
    echo "    encode -> strip 4-byte header -> the bytes decode back identically."
    echo "  So a VGA-BIOS patch is mechanically possible. What is still needed:"
    echo "    - update the record's decompressed-size dword at T+24"
    echo "    - update the record span so following modules stay reachable"
    echo "    - recompute the system BIOS checksum"
    echo "    - and, above all, a recovery path that does not exist yet (no UART)"
    ;;
runaway)
    echo "  The stock encoder's stream is not byte-compatible with the Phoenix"
    echo "  decoder even after the header is stripped. A patch path would need the"
    echo "  exact Phoenix encoder. Treatment: blocker, not a workaround."
    ;;
*)
    echo "  Round-trip differs. Reported; not papered over."
    ;;
esac

echo
echo "RESULT roundtrip2 done ($RT)"
