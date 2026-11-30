#!/usr/bin/env python3
"""
Sweep the marcher's step scale: speed against image fidelity.

WHY THIS IS THE INTERESTING LEVER
=================================
Measured on the device at 480x300, exp=1, 2 threads:

    baseline                       5.68 fps
    --no-normal                    6.45 fps   (normals cost 12 %)
    --no-refine                    5.68 fps   (refinement is already free)
    --no-normal --no-refine        5.68 fps

Normals are 12 % of the frame but they are what the picture is made of, so spending
them is correct. What is left is the step itself. The marcher advances by `d * 0.78`:
a 22 % safety margin below the distance estimate. Every step taken below the true
free distance is wasted work, and the sphere-tracing literature uses 1.0 for exact
distance fields and 0.9-0.95 only when the estimator can overshoot.

The only honest question is whether the estimator here overshoots. The existing SIMD
kernel already documents a lane that "takes one more or one fewer iteration when its
r2 sits on the escape threshold" — so it can overshoot by a hair. Raising the factor
therefore buys speed at a measurable risk of surface detail being stepped through.

This script measures BOTH sides: frames per second, and the pixel difference against
the baseline image. A variant that is faster but changes the picture is not an
improvement, it is a different renderer.

    python3 sweep_step.py <srcdir> <outdir>
"""

from __future__ import annotations

import os
import subprocess
import sys

CXXFLAGS = (
    "-std=c++20 -O3 -march=native -fno-math-errno -ffp-contract=fast "
    "-funsafe-math-optimizations -fno-signed-zeros -fno-trapping-math"
)
SCALES = ["0.78", "0.85", "0.90", "0.95", "0.99"]


def build(srcdir: str, scale: str, binary: str) -> bool:
    src = os.path.join(srcdir, "mb_soft.cpp")
    text = open(src, encoding="utf-8").read()
    # Two distinct sites: the SIMD marcher and the scalar marcher. Count the exact
    # expressions, not the bare constant -- "d * 0.78f" contains "0.78f" as well.
    simd_hits = text.count("_mm_set1_ps(0.78f)")
    scalar_hits = text.count("d * 0.78f")
    if simd_hits != 1 or scalar_hits != 1:
        print(f"FAIL: expected one SIMD and one scalar step site, got "
              f"{simd_hits} / {scalar_hits}")
        return False
    patched = os.path.join(srcdir, f"_step_{scale.replace('.', '')}.cpp")
    text = text.replace("_mm_set1_ps(0.78f)", f"_mm_set1_ps({scale}f)")
    text = text.replace("d * 0.78f", f"d * {scale}f")
    open(patched, "w", encoding="utf-8").write(text)

    cmd = (
        f"cd {srcdir} && g++ {CXXFLAGS} $(pkg-config --cflags libpulse-simple 2>/dev/null) "
        f"{os.path.basename(patched)} -o {binary} -lX11 -lXext "
        f"$(pkg-config --libs libpulse-simple 2>/dev/null || echo '-lpulse-simple -lpulse') "
        f"-lpthread -lm"
    )
    result = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True)
    if result.returncode != 0:
        print(f"build failed for {scale}: {result.stderr[:600]}")
        return False
    return True


def bench(srcdir: str, binary: str, runs: int = 3) -> list[float]:
    values = []
    for _ in range(runs):
        cmd = (
            f"cd {srcdir} && DISPLAY=:0 timeout 200 ./{binary} "
            f"--bench 10 --width 480 --height 300 --threads 2"
        )
        result = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True)
        for token in result.stdout.split():
            if token.startswith("fps="):
                values.append(float(token.split("=")[1]))
    return values


def still(srcdir: str, binary: str, out: str) -> bool:
    cmd = (
        f"cd {srcdir} && timeout 300 ./{binary} --render-still {out} "
        f"--width 480 --height 300 --threads 2 --spp 1"
    )
    return subprocess.run(["bash", "-c", cmd], capture_output=True, text=True).returncode == 0


def compare(a: str, b: str) -> dict:
    """Pixel statistics between two PPM frames."""
    import struct

    def load(path: str) -> tuple[int, int, bytes]:
        with open(path, "rb") as handle:
            data = handle.read()
        parts = data.split(b"\n", 3)
        if parts[0] != b"P6":
            raise SystemExit(f"{path}: not a binary PPM")
        idx = 0
        fields = []
        pos = 2
        while len(fields) < 2:
            while data[pos : pos + 1].isspace():
                pos += 1
            if data[pos : pos + 1] == b"#":
                pos = data.index(b"\n", pos) + 1
                continue
            start = pos
            while not data[pos : pos + 1].isspace():
                pos += 1
            fields.append(int(data[start:pos]))
        pos += 1
        while data[pos : pos + 1].isspace():
            pos += 1
        return fields[0], fields[1], data[pos:]

    w1, h1, p1 = load(a)
    w2, h2, p2 = load(b)
    if (w1, h1) != (w2, h2):
        raise SystemExit(f"size mismatch {w1}x{h1} vs {w2}x{h2}")
    n = min(len(p1), len(p2)) // 3
    differing = 0
    total = 0
    peak = 0
    for i in range(n):
        d = 0
        for k in range(3):
            d = max(d, abs(p1[3 * i + k] - p2[3 * i + k]))
        total += d
        if d:
            differing += 1
        peak = max(peak, d)
    return {
        "pixels": n,
        "differing": differing,
        "pct": 100.0 * differing / n if n else 0.0,
        "mean": total / n if n else 0.0,
        "max": peak,
    }


def main() -> int:
    srcdir = sys.argv[1] if len(sys.argv) > 1 else "/home/julian/mandelbulber/src"
    outdir = sys.argv[2] if len(sys.argv) > 2 else "/tmp/step_sweep"
    os.makedirs(outdir, exist_ok=True)

    reference = os.path.join(outdir, "ref.ppm")
    print("building baseline (0.78, the shipped value)...")
    if not build(srcdir, "0.78", "_b_step78"):
        return 1
    if not still(srcdir, "_b_step78", reference):
        print("FAIL: baseline still render failed")
        return 1

    print(f"{'scale':>6} {'fps (3 runs)':>24} {'vs base':>9} "
          f"{'pixels changed':>15} {'mean':>7} {'max':>5}")
    rows = []
    for scale in SCALES:
        binary = f"_b_step{scale.replace('.', '')}"
        if not build(srcdir, scale, binary):
            continue
        fps = bench(srcdir, binary)
        if not fps:
            print(f"{scale:>6}  bench produced no fps")
            continue
        image = os.path.join(outdir, f"step{scale.replace('.', '')}.ppm")
        stats = {"pct": 0.0, "mean": 0.0, "max": 0}
        if still(srcdir, binary, image):
            stats = compare(reference, image)
        rows.append((scale, fps, stats))
        avg = sum(fps) / len(fps)
        print(f"{scale:>6} {avg:>10.2f} "
              f"({', '.join(f'{v:.2f}' for v in fps)}) "
              f"{avg / 5.68:>8.2f}x {stats['pct']:>13.2f}% "
              f"{stats['mean']:>7.3f} {stats['max']:>5d}")

    print()
    best = None
    for scale, fps, stats in rows:
        avg = sum(fps) / len(fps)
        # A variant only counts if the picture is unchanged within PPM rounding.
        acceptable = stats["max"] <= 2
        if acceptable and (best is None or avg > best[1]):
            best = (scale, avg, stats)
    if best:
        print(f"REGEL: höchste Geschwindigkeit ohne sichtbare Änderung "
              f"(max <= 2/255): scale={best[0]}, {best[1]:.2f} fps")
    else:
        print("REGEL: keine Variante bleibt innerhalb 2/255 - "
              "die Schrittweite ist qualitätsgebunden.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
