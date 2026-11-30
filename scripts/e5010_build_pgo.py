#!/usr/bin/env python3
"""
Profile-guided optimisation build for mb_soft, measured against the plain -O3 build.

WHY PGO IS THE LAST CREDIBLE LEVER
==================================
Everything structural is measured and exhausted (480x300, exp=1, on the device):

    scalar, 1 thread          1.15 fps
    4-wide SIMD, 1 thread     2.85 fps     (2.48x) - already 4 lanes
    4-wide SIMD, 2 threads    5.68 fps     (1.99x) - already both cores
    no X presentation         5.65 fps     (0.4 % cost) - compute-bound
    LANE EFFICIENCY           90.9 %       - compaction can win at most 10 %
    rsqrt instead of sqrt     -3.4 %       - rejected, measured
    step scale 0.85..0.99     0 % faster, 22-26 % of pixels change - rejected
    --no-audio                0 %          - audio is free
    --no-normal               +13.6 %      - but normals ARE the picture

What is left is not an algorithm but a compiler decision. A raymarcher is branch-heavy
(escape checks, hit tests, the live-lane mask), and the branch layout GCC picks from
static heuristics is frequently wrong for the real distribution of a fractal march.
PGO replaces the guess with measured counts.

Two stages, standard:
    -fprofile-generate  -> build instrumented, run the real workload, write .gcda
    -fprofile-use       -> rebuild with the profile, plus the branch-probability hints

The training run must look like the real use: several experiments and resolutions, so
the hot paths are weighted the way production weights them.

    python3 e5010_build_pgo.py <srcdir>
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

BASE = (
    "-std=c++20 -O3 -march=native -fno-math-errno -ffp-contract=fast "
    "-funsafe-math-optimizations -fno-signed-zeros -fno-trapping-math"
)
LIBS = (
    "-lX11 -lXext $(pkg-config --libs libpulse-simple 2>/dev/null || "
    "echo '-lpulse-simple -lpulse') -lpthread -lm"
)
PULSE_CFLAGS = "$(pkg-config --cflags libpulse-simple 2>/dev/null)"


def run(cmd: str, srcdir: str, quiet: bool = False) -> subprocess.CompletedProcess:
    result = subprocess.run(["bash", "-c", cmd], cwd=srcdir, capture_output=True, text=True)
    if not quiet and result.returncode != 0:
        print(f"FAILED: {cmd[:120]}")
        print(result.stderr[:1500])
    return result


def fps_of(stdout: str) -> list[float]:
    out = []
    for token in stdout.split():
        if token.startswith("fps="):
            out.append(float(token.split("=")[1]))
    return out


def main() -> int:
    srcdir = sys.argv[1] if len(sys.argv) > 1 else "/home/julian/mandelbulber/src"
    profdir = os.path.join(srcdir, "pgo_prof")
    shutil.rmtree(profdir, ignore_errors=True)
    os.makedirs(profdir, exist_ok=True)

    # ---- stage 1: instrumented build ----------------------------------------
    print("stage 1: building instrumented binary...")
    r = run(
        f"g++ {BASE} -fprofile-generate={profdir} {PULSE_CFLAGS} mb_soft.cpp "
        f"-o _pgo_gen {LIBS}",
        srcdir,
    )
    if r.returncode != 0:
        return 1

    # ---- training run: the real workload ------------------------------------
    print("stage 2: training on the real workload...")
    train = [
        "--bench 6 --width 480 --height 300 --threads 2 --spp 1",
        "--bench 6 --width 640 --height 400 --threads 2 --spp 1",
        "--bench 4 --width 320 --height 200 --threads 2 --spp 1",
        "--bench 3 --width 480 --height 300 --threads 2 --spp 1 --exp 2",
        "--bench 3 --width 480 --height 300 --threads 2 --spp 1 --exp 3",
    ]
    for args in train:
        r = run(f"DISPLAY=:0 timeout 300 ./_pgo_gen {args}", srcdir, quiet=True)
        if r.returncode != 0:
            print(f"  training run failed/limited: {args}")
    gcda = sum(
        1
        for root, _, files in os.walk(profdir)
        for f in files
        if f.endswith(".gcda")
    )
    print(f"  profile data files: {gcda}")
    if gcda == 0:
        print("FAIL: no profile was written, PGO cannot proceed")
        return 1

    # ---- stage 3: optimised build -------------------------------------------
    print("stage 3: rebuilding with -fprofile-use...")
    r = run(
        f"g++ {BASE} -fprofile-use={profdir} -fprofile-correction "
        f"-Wno-missing-profile {PULSE_CFLAGS} mb_soft.cpp -o mb_pgo {LIBS}",
        srcdir,
    )
    if r.returncode != 0:
        return 1

    # ---- measure ------------------------------------------------------------
    print()
    print(f"{'binary':>10} {'runs (fps)':>30} {'median':>8} {'vs -O3':>8}")
    results = {}
    for name, binary in (("plain -O3", "mb_soft"), ("PGO", "mb_pgo")):
        values = []
        for _ in range(5):
            r = run(
                f"DISPLAY=:0 timeout 200 ./{binary} --bench 12 "
                f"--width 480 --height 300 --threads 2",
                srcdir,
                quiet=True,
            )
            values.extend(fps_of(r.stdout))
        results[name] = values
        values_sorted = sorted(values)
        median = values_sorted[len(values_sorted) // 2] if values_sorted else 0.0
        print(f"{name:>10} {', '.join(f'{v:.2f}' for v in values):>30} "
              f"{median:>8.2f} {median / 5.68:>7.2f}x")

    base = sorted(results.get("plain -O3", []))
    pgo = sorted(results.get("PGO", []))
    if base and pgo:
        bm = base[len(base) // 2]
        pm = pgo[len(pgo) // 2]
        gain = (pm / bm - 1.0) * 100.0
        print()
        print(f"median gain: {gain:+.1f} %")
        # A result inside the run-to-run spread is not a result.
        spread = (base[-1] - base[0]) / bm * 100.0
        print(f"run-to-run spread of the baseline: {spread:.1f} %")
        if abs(gain) < spread / 2:
            print("VERDICT: the difference is inside measurement noise - "
                  "no measured benefit from PGO on this machine.")
        elif gain > 0:
            print(f"VERDICT: PGO is measured faster by {gain:.1f} %.")
        else:
            print(f"VERDICT: PGO is measured slower by {gain:.1f} % - rejected.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
