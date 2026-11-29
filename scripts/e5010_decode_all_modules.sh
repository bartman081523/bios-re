#!/bin/bash
# e5010_decode_all_modules.sh - decode every catalog module and inventory it.
#
# WHY: the catalog names 29 modules but says nothing about what they do. Decoding
# them turns "there is a compressed payload" into "here are the features this
# BIOS has", which is what a settings audit actually needs.
#
# VALIDATED PATH: toolkit/phnx_probe/decode_one was proven byte-identical to
# toolkit/a00_phnx_decoded.bin before being used here (same sha256).
set -u
ROM=/run/media/julian/ML6/bios-re/images/e5010/e5010_bios_pm49fl004.bin
DEC=/run/media/julian/ML6/bios-re/toolkit/phnx_probe/decode_one
OUT=/run/media/julian/ML6/bios-re/scratch/e5010_modules
mkdir -p "$OUT"

# offset(tag) -> tag, decompressed size, and the payload start (tag+0x1C)
# Sizes taken from the catalog pass; "-" means the size field was unreadable and
# the module is skipped rather than guessed at.
while read -r tag off size; do
    [ "$size" = "-" ] && continue
    start=$((off + 0x1C))
    "$DEC" "$ROM" "$start" "$size" 13 "$OUT/${tag}.bin" 2>"$OUT/${tag}.log"
    n=$(stat -c %s "$OUT/${tag}.bin" 2>/dev/null || echo 0)
    pr=$(python3 -c "
d=open('$OUT/${tag}.bin','rb').read()
print('%.3f' % (sum(1 for c in d if 32<=c<127 or c in (9,10,13))/len(d))) if d else print('0')
")
    printf '%-6s size=%-6s got=%-6s printable=%s\n' "$tag" "$size" "$n" "$pr"
done <<'EOF'
_R00 0x14b67 64004
_R01 0x3630e 43012
_Q00 0x3c509 55780
_K00 0x467d9 34356
_H00 0x4b1d7 24900
_E00 0x4f6dc 39152
_M00 0x53649 18532
_L03 0x56594 15680
_T00 0x58bf1 22740
_S00 0x5b19b 17696
_A00 0x5d271 16252
_L00 0x64498 14775
_L02 0x68008 19408
_D00 0x68cb2 4212
_L01 0x6984e 1881
_X02 0x69c99 518
EOF

echo
echo "=== failed decodes, if any ==="
for f in "$OUT"/*.log; do
    s=$(cat "$f" 2>/dev/null)
    case "$s" in
        *"Bad Table"*|*"Fatal"*) echo "  $(basename "$f"): $s" ;;
    esac
done

ls -la "$OUT" | head -25
