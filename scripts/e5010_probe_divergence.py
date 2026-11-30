#!/usr/bin/env python3
"""
Measure SIMD lane efficiency inside the 4-wide marcher.

WHY THIS MEASUREMENT DECIDES THE NEXT STEP
==========================================
Measured: the 4-wide marcher delivers 2.48x over scalar, not 4x. The documented reason
is that the loop runs while ANY lane is still marching, so lanes that have already hit
(or left the bounding sphere) keep their slot and do no useful work.

Before building ray compaction — which is a real algorithmic change with real risk of
subtly reordering results — the size of the prize has to be known. This script
instrumented the kernel and reports:

    lane_steps   total (lane, step) pairs actually executed
    useful       lane-steps with that lane still alive
    efficiency   useful / lane_steps      <- the ceiling compaction could recover

If efficiency is 0.85, compaction buys at most 18 % and is not worth the risk.
If it is 0.55, there is a 1.8x prize and it is.

The instrumentation is a COPY of the source; the shipped binary is untouched.

    python3 e5010_probe_divergence.py <srcdir>
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

PROBE_DECL = """
/* --- divergence probe (added by e5010_probe_divergence.py, never shipped) --- */
static unsigned long long g_laneSteps = 0;
static unsigned long long g_usefulSteps = 0;
static unsigned long long g_packets = 0;
"""

# Inserted right after `alive` is computed, and inside the step loop.
ANCHOR_ALIVE = "    __m128 alive = _mm_and_ps(hasDisc, _mm_cmple_ps(t, tEnd));"

PROBE_PACKET = ANCHOR_ALIVE + """
    ++g_packets;
"""

PROBE_STEP_OLD = """        const __m128 pxp = _mm_add_ps(rox, _mm_mul_ps(rdx, t));"""
PROBE_STEP_NEW = """        {
            const int liveMask = _mm_movemask_ps(alive);
            int liveCount = 0;
            for (int b = 0; b < 4; ++b)
                if (liveMask & (1 << b)) ++liveCount;
            g_laneSteps += 4;
            g_usefulSteps += static_cast<unsigned long long>(liveCount);
        }
        const __m128 pxp = _mm_add_ps(rox, _mm_mul_ps(rdx, t));"""

REPORT_OLD = """        std::printf("BENCH exp=%d res=%dx%d frames=%d total=%.2fs fps=%.2f threads=%d simd=%d%s%s\\n","""


def build_probe(srcdir: str) -> str:
    src = os.path.join(srcdir, "mb_soft.cpp")
    text = open(src, encoding="utf-8").read()

    # 1. globals
    anchor = "struct HitF4 {"
    if text.count(anchor) != 1:
        raise SystemExit("HitF4 anchor not unique")
    text = text.replace(anchor, PROBE_DECL + "\n" + anchor, 1)

    # 2. packet counter
    if text.count(ANCHOR_ALIVE) != 1:
        raise SystemExit("alive anchor not unique")
    text = text.replace(ANCHOR_ALIVE, PROBE_PACKET, 1)

    # 3. per-step accounting
    if text.count(PROBE_STEP_OLD) != 1:
        raise SystemExit("step anchor not unique")
    text = text.replace(PROBE_STEP_OLD, PROBE_STEP_NEW, 1)

    # 4. report
    marker = 'std::printf("BENCH exp=%d'
    idx = text.index(marker)
    end = text.index(";", idx) + 1
    text = (
        text[:end]
        + """

    if (g_laneSteps > 0) {
        const double eff = double(g_usefulSteps) / double(g_laneSteps);
        std::printf("DIVERGENCE packets=%llu laneSteps=%llu useful=%llu efficiency=%.4f\\n",
                    g_packets, g_laneSteps, g_usefulSteps, eff);
    }"""
        + text[end:]
    )

    out = os.path.join(srcdir, "_probe_div.cpp")
    open(out, "w", encoding="utf-8").write(text)
    return out


def main() -> int:
    srcdir = sys.argv[1] if len(sys.argv) > 1 else "/home/julian/mandelbulber/src"
    src = build_probe(srcdir)
    flags = (
        "-std=c++20 -O3 -march=native -fno-math-errno -ffp-contract=fast "
        "-funsafe-math-optimizations -fno-signed-zeros -fno-trapping-math"
    )
    cmd = (
        f"cd {srcdir} && g++ {flags} $(pkg-config --cflags libpulse-simple 2>/dev/null) "
        f"{os.path.basename(src)} -o _probe_div -lX11 -lXext "
        f"$(pkg-config --libs libpulse-simple 2>/dev/null || echo '-lpulse-simple -lpulse') "
        f"-lpthread -lm"
    )
    result = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True)
    if result.returncode != 0:
        print("BUILD FAILED")
        print(result.stderr[:2500])
        return 1

    run = subprocess.run(
        ["bash", "-c",
         f"cd {srcdir} && DISPLAY=:0 timeout 200 ./_probe_div "
         f"--bench 6 --width 480 --height 300 --threads 1"],
        capture_output=True, text=True,
    )
    print(run.stdout.strip())
    if run.stderr.strip():
        print(run.stderr[:800])

    for line in run.stdout.splitlines():
        if line.startswith("DIVERGENCE"):
            parts = dict(p.split("=") for p in line.split() if "=" in p)
            eff = float(parts["efficiency"])
            print()
            print(f"SIMD-Lane-Effizienz: {eff * 100:.1f} %")
            print(f"  Theorie bei perfekter Kompaktierung: 4.00x statt 2.48x")
            print(f"  erreichbarer Gewinn: bis zu {(1 / eff):.2f}x auf den Marcher")
            print(f"  realistisch (Kompaktierung kostet selbst): "
                  f"{1 / eff * 0.75 + 0.25:.2f}x")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
