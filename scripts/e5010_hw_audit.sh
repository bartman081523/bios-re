#!/bin/bash
# e5010_hw_audit.sh - run with sudo on e5010, dev entry (iomem=relaxed).
#
# Complete audit for the two questions: which BIOS settings exist, and is the
# GPU firmware separable. Read-only except where noted.
set -u
OUT=/root/e5010-audit-$(date +%Y%m%d-%H%M%S)
mkdir -p "$OUT"
echo "out: $OUT"

echo
echo "############ 1. dump the FULL extended BIOS shadow (0xE0000-0xFFFFF) ############"
python3 - "$OUT" <<'PY'
import mmap, os, sys
out = sys.argv[1]
base, size = 0xE0000, 0x20000          # 128 KiB: E and F segments together
fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
m = mmap.mmap(fd, size, mmap.MAP_SHARED, mmap.PROT_READ, offset=base)
data = m[:]
m.close(); os.close(fd)
open(os.path.join(out, "shadow_E0000_128k.bin"), "wb").write(data)
print("  wrote %d bytes (%d KiB)" % (len(data), len(data)//1024))
PY

echo
echo "############ 2. setup-relevant strings across the whole shadow ############"
python3 - "$OUT/shadow_E0000_128k.bin" <<'PY'
import sys, re
d = open(sys.argv[1], "rb").read()
base = 0xE0000
# Phoenix setup uses a question list; menu labels are short and capitalised.
pats = [(base + m.start(), m.group()) for m in re.finditer(rb"[ -~]{5,}", d)]
UI = re.compile(rb"^[A-Z][A-Za-z0-9 /(),.\-:&'+%/]{4,}$")
good = [(o, s) for o, s in pats if UI.match(s)]
print("  total strings %d, UI-like %d" % (len(pats), len(good)))
print()
# Group by obvious menu sections
SECTIONS = {
    "graphics": [b"Frame", b"UMA", b"DVMT", b"Aperture", b"AGP", b"Video", b"Graphics", b"IGP", b"Share"],
    "cpu_power": [b"SpeedStep", b"Thermal", b"Throttl", b"Fan", b"C1E", b"Power", b"Sleep", b"Resume"],
    "memory":   [b"Memory", b"DRAM", b"CAS", b"Clock", b"Channel", b"Timing", b"Frequency"],
    "boot":     [b"Boot", b"Order", b"Legacy", b"USB", b"Quick", b"Quiet", b"F12", b"Bootable"],
    "secu":     [b"Password", b"Security", b"Supervisor", b"Boot Sector", b"Virus"],
    "io":       [b"SATA", b"IDE", b"AHCI", b"RAID", b"Serial", b"Port", b"Audio", b"LAN", b"Modem"],
}
for sect, keys in SECTIONS.items():
    hits = [(o, s) for o, s in good if any(k.lower() in s.lower() for k in keys)]
    print("  --- %s (%d) ---" % (sect, len(hits)))
    for o, s in hits[:14]:
        print("    0x%05x  %r" % (o, s[:62]))
PY

echo
echo "############ 3. IGP framebuffer size actually reserved ############"
echo "--- e820 top of usable RAM (the hole is what the IGP took) ---"
dmesg | grep -E "BIOS-e820" | sed 's/.*BIOS-e820: //' | head -12
echo "--- PCI BARs of 01:00.0 ---"
lspci -vv -s 01:00.0 2>/dev/null | grep -E "Region [0-9]"
echo "--- AGP aperture ---"
dmesg | grep -iE "agpgart.*aperture|AGP aperture"
echo "--- DRM GEM/framebuffer info ---"
cat /sys/kernel/debug/dri/0/name 2>/dev/null
cat /sys/kernel/debug/dri/0/via_gem_info 2>/dev/null || true
dmesg | grep -iE "via .*drm.*(memory|vram|fb)" | head -5

echo
echo "############ 4. memory population and the channel question ############"
echo "--- SPD / DMI ---"
dmidecode -t 17 2>/dev/null | grep -E "Size:|Locator:|Bank|Speed|Manufacturer|Part Number|Rank" | sed 's/^[[:space:]]*//'
echo
echo "--- DIMM sum vs usable ---"
python3 - <<'PY'
import re, subprocess
out = subprocess.run(["dmidecode","-t","17"], capture_output=True, text=True).stdout
blocks = out.split("Memory Device")
tot = 0
dims = []
for b in blocks:
    m = re.search(r"Size:\s*(\d+)\s*(MB|GB)", b)
    if not m:
        continue
    v = int(m.group(1)) * (1024 if m.group(2) == "GB" else 1)
    if v == 0:
        continue
    loc = re.search(r"Locator:\s*(.+)", b)
    spd = re.search(r"Speed:\s*(.+)", b)
    part = re.search(r"Part Number:\s*(.+)", b)
    dims.append((v, loc.group(1).strip() if loc else "?", 
                 spd.group(1).strip() if spd else "?",
                 part.group(1).strip() if part else "?"))
    tot += v
for v, loc, spd, part in dims:
    print("  %-5s %5d MB  speed=%-10s part=%s" % (loc, v, spd, part))
print("  installed total: %d MB" % tot)
mem = int(re.search(r"MemTotal:\s+(\d+)", open("/proc/meminfo").read()).group(1)) // 1024
print("  MemTotal       : %d MB" % mem)
print("  difference     : %d MB  (framebuffer + reserved)" % (tot - mem))
if len(dims) >= 2:
    sizes = sorted(v for v, *_ in dims)
    if sizes[0] == sizes[-1]:
        print("  -> MATCHED pair: dual-channel interleaving is possible")
    else:
        print("  -> MISMATCHED (%s): Intel chipsets do not interleave unmatched")
        print("     modules fully. Either single-channel, or flex mode with only")
        print("     the common part (%d MB) interleaved and the rest single." % sizes[0])
PY

echo
echo "############ 5. memory bandwidth (the number that decides this) ############"
if [ -x /root/e5010_mem_bw ]; then
    taskset -c 0 /root/e5010_mem_bw
elif [ -x /tmp/e5010_mem_bw ]; then
    taskset -c 0 /tmp/e5010_mem_bw
else
    echo "  binary missing - copy e5010_mem_bw to /root and rerun"
fi

echo
echo "############ 6. current CPU / thermal state ############"
for f in scaling_governor scaling_cur_freq; do printf '  %-20s %s\n' "$f" "$(cat /sys/devices/system/cpu/cpu0/cpufreq/$f 2>/dev/null)"; done
for z in /sys/class/thermal/thermal_zone*/; do echo "  $(cat $z/type 2>/dev/null): $(cat $z/temp 2>/dev/null) mC"; done
grep -E "model name|MHz" /proc/cpuinfo | head -3

echo
echo "RESULT audit done in $OUT"
