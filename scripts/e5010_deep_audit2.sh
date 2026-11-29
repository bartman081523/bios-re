#!/bin/bash
# e5010_deep_audit2.sh - run with sudo on e5010. Read-only.
#
# Three questions this answers with measurement:
#   1. Where does the Chrome9 VGA BIOS actually live, given it is not in the
#      system flash verbatim?
#   2. Is the TSC problem real (and is it C-state related), or a watchdog
#      artefact? The kernel says "broken BIOS" - verify what that means here.
#   3. Can the setup database be read anywhere in low memory, or is it truly
#      only inside the compressed payload?
set -u
OUT=/root/e5010-audit2-$(date +%Y%m%d-%H%M%S)
mkdir -p "$OUT"
echo "out: $OUT"

echo
echo "############ 1. the VGA ROM question ############"
echo "--- PCI: is there a ROM BAR with a real address now? ---"
lspci -vv -s 01:00.0 2>/dev/null | grep -iE "ROM|Expansion"
echo
echo "--- kernel says where the shadowed ROM is: ---"
dmesg | grep -iE "shadowed ROM|01:00.0.*ROM"
echo
echo "--- who claims 0xC0000-0xDFFFF now? ---"
grep -iE "c0000|dffff" /proc/iomem
echo
echo "--- viafb / drm options actually in use ---"
ls /sys/module/via/parameters/ 2>/dev/null | head -20
for p in /sys/module/via/parameters/*; do
    [ -r "$p" ] && printf '  %-24s %s\n' "$(basename "$p")" "$(cat "$p" 2>/dev/null | head -c 60)"
done

echo
echo "############ 2. the TSC problem ############"
echo "--- what the kernel decided ---"
cat /sys/devices/system/clocksource/clocksource0/current_clocksource
echo "available: $(cat /sys/devices/system/clocksource/clocksource0/available_clocksource)"
echo "--- cpu flags that matter here ---"
grep -m1 flags /proc/cpuinfo | tr ' ' '\n' | grep -E "^constant_tsc$|^nonstop_tsc$|^tsc_deadline|^dtherm$|^est$" || echo "  none of interest"
echo "--- was TSC ever accepted, and when did it fail? ---"
dmesg | grep -iE "tsc" | head -12
echo "--- idle states available (a stopped TSC in C3+ is the usual cause) ---"
if [ -d /sys/devices/system/cpu/cpu0/cpuidle ]; then
    for s in /sys/devices/system/cpu/cpu0/cpuidle/state*/; do
        n=$(basename "$s")
        printf '  %s: %-14s exit_latency=%-6s disabled=%s\n' "$n" \
            "$(cat "$s/name" 2>/dev/null)" "$(cat "$s/latency" 2>/dev/null)" "$(cat "$s/disable" 2>/dev/null)"
    done
else
    echo "  no cpuidle sysfs"
fi
echo "--- ACPI C-state declaration in the firmware ---"
ls /sys/firmware/acpi/tables/ | tr '\n' ' '
echo
echo "--- does the BIOS declare a C2/C3 in FADT? (bit fields) ---"
if [ -r /sys/firmware/acpi/tables/FACP ]; then
    python3 - <<'PY'
import struct
d = open("/sys/firmware/acpi/tables/FACP","rb").read()
print("  FADT length %d, rev %d" % (len(d), d[8]))
# PLVL2 at offset 0x21, PLVL3 at 0x22 in FADT rev1+
if len(d) > 0x23:
    print("  PLVL2 (C2 latency) = %d" % d[0x21])
    print("  PLVL3 (C3 latency) = %d" % d[0x22])
# Flag word at 0x70 in ACPI 2.0+
if len(d) >= 0x72:
    flags = struct.unpack_from("<I", d, 0x70)[0]
    print("  flags = 0x%08x" % flags)
    names = {0:"WBINVD",1:"WBINVD_USE_64BIT",2:"C1_NOT_AVAIL",3:"C2_AVAIL",4:"C3_AVAIL",
             5:"C3_NOT_STOP",6:"P_LVL2_CANNOT_BE_USED",7:"P_LVL3_CANNOT_BE_USED",8:"DUMP_NOT_POSSIBLE",
             9:"FIXED_FEATURE",10:"RESET_REG_SUP",11:"NO_SEQ_STANDARD",12:"NO_FULL_UNLOCK",
             13:"PSCI_COMPLIANT",14:"LOW_POWER_S0"}
    on = [n for b, n in names.items() if flags & (1 << b)]
    print("  set flags: %s" % ", ".join(on))
PY
fi

echo
echo "############ 3. is the setup database anywhere in low memory? ############"
python3 - "$OUT" <<'PY'
import mmap, os, sys
out = sys.argv[1]
# Scan 0x90000-0xFFFFF in 64 KiB slices for setup-menu vocabulary.
PROBES = [b"Load Setup Defaults", b"Save & Exit", b"Advanced", b"PCIPnP",
          b"Frame Buffer", b"Share Memory", b"UMA", b"AGP Aperture",
          b"SpeedStep", b"C1E", b"Fan Control", b"Boot Settings",
          b"Supervisor Password", b"I/O Interface", b"IDE Configuration"]
total_hits = 0
for base in range(0x90000, 0x100000, 0x10000):
    try:
        fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
        m = mmap.mmap(fd, 0x10000, mmap.MAP_SHARED, mmap.PROT_READ, offset=base)
        data = m[:]
        m.close(); os.close(fd)
    except OSError:
        continue
    found = [p.decode() for p in PROBES if p in data]
    if found:
        print("  0x%05x-0x%05x: %s" % (base, base+0xFFFF, ", ".join(found)))
        total_hits += len(found)
print("  total setup-vocabulary hits in 0x90000-0xFFFFF: %d" % total_hits)
if total_hits == 0:
    print("  -> the setup question database is NOT resident in low memory.")
    print("     It must be inside the compressed payload, loaded only when the")
    print("     setup screen is entered. Enumerating setting names therefore")
    print("     requires decoding that payload, which failed (see docs).")
PY

echo
echo "############ 4. CMOS: what is actually set right now ############"
dd if=/dev/nvram bs=1 count=128 2>/dev/null | od -A x -t x1z > "$OUT/cmos_now.txt"
cat "$OUT/cmos_now.txt"
echo "--- RTC interpretation (safe subset) ---"
python3 - "$OUT/cmos_now.txt" <<'PY'
import sys, re
raw = open(sys.argv[1]).read()
hexbytes = []
for line in raw.splitlines():
    m = re.match(r"^[0-9a-f]{6}\s+(.*?)\s+>", line)
    if m:
        hexbytes += m.group(1).split()
b = [int(x, 16) for x in hexbytes]
if len(b) >= 14:
    def bcd(v):
        return (v >> 4) * 10 + (v & 0x0F)
    # Guard against not-BCD
    ok = all((x & 0x0F) <= 9 and (x >> 4) <= 9 for x in b[0:9])
    print("  reg 0x0B (status B) = 0x%02x  -> %s mode" % (b[0x0B], "BCD" if not (b[0x0B] & 0x04) else "binary"))
    print("  reg 0x0B bit1 (24h) = %s" % ("24-hour" if (b[0x0B] & 0x02) else "12-hour"))
    if ok:
        print("  time  %02d:%02d:%02d" % (bcd(b[4]), bcd(b[2]), bcd(b[0])))
        print("  date  %02d.%02d.%02d" % (bcd(b[7]), bcd(b[8]), bcd(b[9])))
    else:
        print("  RTC registers are not valid BCD right now (update in progress?)")
print("  reg 0x32/0x33 (century, if used): 0x%02x 0x%02x" % (b[0x32], b[0x33]) if len(b) > 0x33 else "")
# Non-standard upper bank: Phoenix often keeps a checksum and reset reason here.
print("  upper 48 bytes (0x40-0x6F): %s" % " ".join("%02x" % x for x in b[0x40:0x70]))
PY

echo
echo "############ 5. memory slots: what the board can take ############"
dmidecode -t 16 2>/dev/null | grep -E "Maximum Capacity|Number Of Devices|Use|Error Correction"
echo "--- per-slot ---"
dmidecode -t 17 2>/dev/null | grep -E "^Memory Device|Size:|Locator|Type:|Speed|Configured" | sed 's/^[[:space:]]*//'

echo
echo "RESULT deep-audit2 done in $OUT"
