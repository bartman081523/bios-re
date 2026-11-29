#!/bin/bash
# e5010_bottleneck.sh - is the renderer bound by CPU or by memory bandwidth?
#
# WHY: the setup menu offers "Frame Buffer Size" and the memory shows
# "Dual Channel"/"Single Channel" as choices. Both are memory-related levers.
# Whether they are worth anything depends on a single measurable fact: does the
# renderer spend its time waiting for memory or computing?
#
# METHOD
# ------
#   1. Render at several internal resolutions. If time scales with pixels, the
#      work is per-pixel compute or bandwidth, not fixed overhead.
#   2. Run the same render with 1 thread and 2 threads. Perfect scaling means
#      no shared bottleneck; poor scaling means contention (memory or thermal).
#   3. Compare against the measured single-channel bandwidth of 4235 MiB/s.
set -u

MB=~/mandelbulber/mb_soft
# This script runs as root, so ~ is /root. The renderer lives in julian's home.
# Use an absolute path instead of relying on HOME.
WORKDIR=/home/julian/mandelbulber
if [ ! -x "$WORKDIR/mb_soft" ]; then
    echo "renderer not found at $WORKDIR/mb_soft"
    exit 1
fi
echo "renderer: $WORKDIR/mb_soft"
echo

echo "=== 1. resolution scaling (fixed thread count) ==="
for res in "192 120" "256 160" "320 200" "384 240" "480 300"; do
    set -- $res
    out=$(cd "$WORKDIR" && DISPLAY=:0 timeout 60 ./mb_soft --bench 8 \
          --width "$1" --height "$2" --threads 2 --no-audio 2>&1 | tail -1)
    px=$(( $1 * $2 ))
    fps=$(printf '%s' "$out" | sed -n 's/.*fps=\([0-9.]*\).*/\1/p')
    if [ -n "$fps" ] && [ "$fps" != "0" ]; then
        ms=$(awk -v f="$fps" 'BEGIN{printf "%.1f", 1000/f}')
        nspp=$(awk -v m="$ms" -v p="$px" 'BEGIN{printf "%.1f", m*1e6/p}')
        printf '  %4dx%-4d  %7d px  %6s fps  %7s ms/frame  %6s ns/pixel\n' \
            "$1" "$2" "$px" "$fps" "$ms" "$nspp"
    else
        printf '  %4dx%-4d  failed\n' "$1" "$2"
    fi
done

echo
echo "=== 2. thread scaling at fixed resolution ==="
for t in 1 2; do
    out=$(cd "$WORKDIR" && DISPLAY=:0 timeout 60 ./mb_soft --bench 12 \
          --width 384 --height 240 --threads $t --no-audio 2>&1 | tail -1)
    printf '  threads=%d  %s\n' "$t" "$out"
done

echo
echo "=== 3. how much memory does one frame touch? ==="
python3 - <<'PY'
# Per pixel the raymarcher keeps a few floats. This is a lower bound on traffic:
# if the working set per frame exceeds L2 (4 MiB here), it is streaming from RAM.
px = 384 * 240
print("  internal 384x240 = %d pixels" % px)
print("  L2 cache is 4 MiB total")
print("  a per-pixel state of even 64 bytes already needs %.1f MiB/frame"
      % (px * 64 / 1048576))
print("  64 bytes/pixel x 9.3 fps = %.0f MiB/s of state traffic"
      % (px * 64 * 9.3 / 1048576))
print()
print("  measured single-channel bandwidth: 4235 MiB/s read")
PY

echo
echo "=== 4. current framebuffer reservation, restated ==="
free -m | head -2
grep -E "AFF00000|AFE8" /proc/iomem 2>/dev/null | head -3
dmesg | grep -iE "BIOS-e820.*0x00000000aff|BIOS-e820.*0x00000000bf" | head -3

echo
echo "RESULT bottleneck-probe done"
