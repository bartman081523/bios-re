#!/bin/bash
# e5010_test_two_levers.sh - measure the only two things that can still move.
#
# LEVER 1: the clocksource. The kernel disabled TSC and fell back to acpi_pm
# (3.579545 MHz, ~280 ns granularity). Every clock_gettime, every scheduler tick
# estimate and every ftrace timestamp pays for that. Measurable cost, cheap test.
#
# LEVER 2: nr_requests = 2. A queue depth of 2 on an SSD means the drive is
# asked for almost no parallelism. If the BIOS is in legacy IDE mode, libata
# cannot use NCQ and this is the ceiling; raising nr_requests tests whether the
# ceiling is a kernel knob or a firmware one.
set -u

echo "############ LEVER 1: clocksource cost ############"
CUR=$(cat /sys/devices/system/clocksource/clocksource0/current_clocksource)
echo "current clocksource: $CUR"
echo "available: $(cat /sys/devices/system/clocksource/clocksource0/available_clocksource)"
echo
cat > /tmp/clkbench.c <<'EOF'
#include <stdio.h>
#include <time.h>
#include <stdint.h>
int main(void) {
    struct timespec ts;
    const long N = 2000000;
    struct timespec a, b;
    clock_gettime(CLOCK_MONOTONIC, &a);
    for (long i = 0; i < N; i++) clock_gettime(CLOCK_MONOTONIC, &ts);
    clock_gettime(CLOCK_MONOTONIC, &b);
    double dt = (b.tv_sec - a.tv_sec) + (b.tv_nsec - a.tv_nsec) / 1e9;
    printf("clock_gettime: %.1f ns/call over %ld calls\n", dt * 1e9 / N, N);
    /* Also measure the resolution: smallest observable delta. */
    struct timespec p, c;
    clock_gettime(CLOCK_MONOTONIC, &p);
    long changes = 0, zeros = 0;
    for (long i = 0; i < 200000; i++) {
        clock_gettime(CLOCK_MONOTONIC, &c);
        if (c.tv_nsec == p.tv_nsec && c.tv_sec == p.tv_sec) zeros++;
        else changes++;
        p = c;
    }
    printf("identical successive readings: %.1f%% (high = coarse clock)\n",
           100.0 * zeros / (zeros + changes));
    return 0;
}
EOF
gcc -O2 -o /tmp/clkbench /tmp/clkbench.c && /tmp/clkbench

echo
echo "############ LEVER 2: I/O queue depth ############"
echo "before: nr_requests=$(cat /sys/block/sda/queue/nr_requests)  ncq=$(cat /sys/block/sda/queue/ncq 2>/dev/null || echo n/a)"
echo "--- is the drive limited by queue depth or by the link? ---"
cat /sys/class/ata_link/link1/../../ata_device/dev1.0/xfer_mode 2>/dev/null || true
grep -oE "UDMA/[0-9]+" /sys/class/ata_device/dev1.0/../../../dmesg 2>/dev/null | head -1 || true

measure_io() {
    # 512 MiB sequential read with direct I/O so the page cache cannot lie.
    sync
    if [ -r /root/iotest.bin ]; then
        rm -f /root/iotest.bin
    fi
    # Use O_DIRECT dd over the raw device region we own: read the first 512 MiB
    # of the disk. That is the installed system, so it exists and is mapped.
    dd if=/dev/sda of=/dev/null bs=1M count=512 iflag=direct 2>&1 | tail -1
}

echo "--- sequential read, nr_requests=2 ---"
measure_io

echo "--- raise to 256 and re-measure ---"
OLD=$(cat /sys/block/sda/queue/nr_requests)
echo 256 > /sys/block/sda/queue/nr_requests 2>/dev/null && echo "set nr_requests=256 (was $OLD)"
measure_io

echo "--- 4K random-ish read at both depths (queue depth matters most here) ---"
for depth in 2 256; do
    echo $depth > /sys/block/sda/queue/nr_requests 2>/dev/null
    sync
    t0=$(date +%s%N)
    for i in $(seq 1 40); do
        dd if=/dev/sda of=/dev/null bs=4k count=256 skip=$(( (i*7919) % 200000 )) iflag=direct 2>/dev/null
    done
    t1=$(date +%s%N)
    echo "  nr_requests=$depth : $(( (t1-t0)/1000000 )) ms for 40 MiB of 4K reads"
done

echo "--- restore original depth ---"
echo "$OLD" > /sys/block/sda/queue/nr_requests 2>/dev/null
echo "restored nr_requests=$(cat /sys/block/sda/queue/nr_requests)"

echo
echo "############ what the kernel says about NCQ capability ############"
dmesg | grep -iE "ata1\.00.*NCQ|NCQ.*(enable|disable)|sata_via.*NCQ" | head -5 || echo "  no NCQ lines"
echo "--- sata_via: does this driver even expose NCQ on VT8237A? ---"
modinfo sata_via 2>/dev/null | grep -E "^description|^parm" | head -3

echo
echo "RESULT two-levers done"
