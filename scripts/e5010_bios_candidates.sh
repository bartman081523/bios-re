#!/bin/bash
# e5010_bios_candidates.sh - test the only setup options that could matter.
#
# The renderer is CPU-compute-bound, measured:
#   192x120  1003 ns/pixel   480x300  1225 ns/pixel   (per-pixel cost, not fixed)
#   1 thread 4.68 fps -> 2 threads 9.31 fps  = 1.99x, i.e. perfect scaling
# Perfect scaling rules out a shared bottleneck such as memory bandwidth. So
# "Dual Channel" and "Frame Buffer Size" cannot help the renderer, and this
# script stops pretending otherwise and tests what is left.
set -u

echo "############ 1. SATA mode: what is actually configured ############"
echo "--- controller and driver ---"
lspci -k -s 00:0f.0 2>/dev/null | grep -E "Kernel driver|Kernel modules|SATA|IDE"
echo "--- is libata in AHCI, legacy, or compatibility mode? ---"
dmesg | grep -iE "ahci|ata.*(SATA|UDMA)|sata_via|ata[0-9]+:" | head -12
echo "--- negotiated link speed and mode ---"
for d in /sys/class/ata_link/*/; do
    [ -r "$d/sata_spd" ] && echo "  $d sata_spd=$(cat $d/sata_spd 2>/dev/null)"
done
for dev in /sys/class/ata_device/*/; do
    [ -r "$dev/class" ] && printf '  %s class=%s\n' "$dev" "$(cat $dev/class 2>/dev/null)"
done
echo "--- disk queue capabilities actually in effect ---"
for f in /sys/block/sda/queue/ncq /sys/block/sda/queue/rotational \
         /sys/block/sda/queue/scheduler /sys/block/sda/queue/nr_requests \
         /sys/block/sda/queue/read_ahead_kb; do
    [ -r "$f" ] && printf '  %-42s %s\n' "$(basename $f)" "$(cat $f)"
done
echo "  NOTE: nr_requests > 1 and scheduler != none indicate NCQ is available,"
echo "        which only happens in AHCI/native mode."

echo
echo "############ 2. C states and the TSC problem ############"
echo "--- what the kernel marked as the reason ---"
dmesg | grep -iE "clocksource.*skew|Marking TSC unstable|tsc: Refined" | head -6
echo "--- FADT said (see audit): C1_NOT_AVAIL set, C3_NOT_STOP set, P_LVL3 unusable ---"
echo "--- so C3 is declared but not usable; only C1/C2 are exposed: ---"
for s in /sys/devices/system/cpu/cpu0/cpuidle/state*/; do
    printf '  %s %-12s latency=%s\n' "$(basename $s)" \
        "$(cat $s/name 2>/dev/null)" "$(cat $s/latency 2>/dev/null)"
done
echo "--- a stopped TSC in deep C states is the classic cause. Test it: ---"
echo "    current clocksource: $(cat /sys/devices/system/clocksource/clocksource0/current_clocksource)"
echo "    constant_tsc flag:   $(grep -qm1 constant_tsc /proc/cpuinfo && echo present || echo absent)"

echo
echo "############ 3. is the CPU throttling, and does it cap the renderer? ############"
echo "--- sample temp and frequency for 12 s while idle ---"
for i in $(seq 1 6); do
    t=$(cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null)
    f=$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq 2>/dev/null)
    printf '  t=%2ds  temp=%d C  freq=%d MHz\n' "$((i*2))" "$((t/1000))" "$((f/1000))"
    sleep 2
done
echo "--- under load ---"
(cd /home/julian/mandelbulber && DISPLAY=:0 timeout 12 ./mb_soft --bench 99 \
    --width 320 --height 200 --threads 2 --no-audio >/dev/null 2>&1) &
LOADPID=$!
for i in $(seq 1 6); do
    t=$(cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null)
    f=$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq 2>/dev/null)
    printf '  t=%2ds  temp=%d C  freq=%d MHz\n' "$((i*2))" "$((t/1000))" "$((f/1000))"
    sleep 2
done
wait $LOADPID 2>/dev/null

echo
echo "############ 4. what the setup menu offers, and whether it is actionable ############"
cat <<'TXT'
  Measured from the decoded string module (_S00), so these are the real labels:

  Frame Buffer Size:      Selects the memory size used for the video controller.
                          NOTE in the BIOS: "After any change in this option,
                          system must be powered off to take effect."
  Core Multi-Processing:  Disabled = 2nd core is disabled.
  C State supported:      _C1 / _C1C2 / _C1C2C3   (C1,C2,C3 is currently chosen)
  SATA Mode:              Legacy / Native / RAID
  USB Legacy Support:     Enable/disable
  Wireless LAN:           off or last status at power on
  TV Out / HDTV / PAL:    TV encoder options, VT1623
  Cache System/Video BIOS: caching controls
  SMART Monitoring, Post Beep, Boot-time Diagnostic Screen, Password on boot

  Which of these can plausibly change the CPU-bound render throughput?
TXT
echo "  -> none. Frame Buffer Size reclaims RAM the renderer does not need"
echo "     (1840 MiB available, working set is ~96 MiB)."
echo "  -> C State is the only one touching the TSC defect, and it is an OS-side"
echo "     fix (clocksource=tsc) rather than a setting to change blind."

echo
echo "RESULT candidates-probe done"
