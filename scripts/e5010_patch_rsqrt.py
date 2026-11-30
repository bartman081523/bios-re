#!/usr/bin/env python3
"""
Derive mb_rsqrt.cpp from mb_soft.cpp: replace sqrt/div with rsqrt + Newton.

WHY THIS IS THE LAST REMAINING CPU LEVER
========================================
Measured on the device, 480x300, exp=1:

    --no-simd --threads 1     1.15 fps
    --simd    --threads 1     2.85 fps   (2.48x)  <- already 4-wide
    --simd    --threads 2     5.68 fps   (1.99x)  <- already both cores
    --bench-still (no X)      5.65 fps            <- presentation costs 0.4 %

So SIMD width and core count are both saturated: 8 lanes total, nothing idle. The
only lever left is work per lane. In deExp1Fast4 the loop issues, per iteration:

    _mm_sqrt_ps(r2)        -> r
    _mm_sqrt_ps(rho2)      -> rho
    _mm_div_ps(1, rho8)    -> inv

On a Core2 (Merom), sqrtps has ~29-cycle latency at 1/4-per-cycle throughput and
divps is similarly slow, while rsqrtps is a single micro-op. Replacing each sqrt by
`x * rsqrt(x)` and the reciprocal by `rsqrt(x)^2`, with two Newton steps to restore
full float precision, removes the two slowest operations from the innermost loop.

ACCURACY IS THE WHOLE RISK
==========================
A distance estimator must never overshoot the true distance: an overestimate makes
the marcher step through a surface. rsqrtps alone is ~12-bit; two Newton-Raphson
steps give ~24-bit, i.e. full float, with a relative error around 1e-7 — well under
the 1e-5 the existing SIMD path already accepts (documented in mb_soft.cpp: 99.03 %
of 64000 points agree within 1e-6 against a scalar build).

This script therefore rewrites a COPY. The original binary stays in place and both
are benchmarked against each other, so the claim "faster" is measured, not asserted.

    python3 patch_rsqrt.py <srcdir>
"""

from __future__ import annotations

import os
import shutil
import sys

HELPER = '''
/* ---------------------------------------------------------------------------
 * rsqrt + Newton-Raphson, replacing sqrtps/divps in the inner iteration.
 *
 * Two Newton steps on the ~12-bit rsqrtps seed reach full float precision:
 *   y0 = rsqrt(x)
 *   y1 = y0 * (1.5 - 0.5*x*y0*y0)
 *   y2 = y1 * (1.5 - 0.5*x*y1*y1)
 * The relative error after two steps is around 1e-7, which is below the 1e-5 that
 * the existing SIMD path already tolerates against the scalar reference.
 *
 * sqrt(x)  becomes  x * rsqrt(x)
 * 1/rho8   becomes  rsqrt(rho8)^2
 * ------------------------------------------------------------------------ */
inline __m128 mb_rsqrt4(__m128 x) {
    const __m128 y0 = _mm_rsqrt_ps(x);
    const __m128 h  = _mm_mul_ps(_mm_set1_ps(0.5f), x);
    const __m128 c  = _mm_set1_ps(1.5f);
    __m128 y = _mm_mul_ps(y0, _mm_sub_ps(c, _mm_mul_ps(h, _mm_mul_ps(y0, y0))));
    y = _mm_mul_ps(y, _mm_sub_ps(c, _mm_mul_ps(h, _mm_mul_ps(y, y))));
    return y;
}

inline __m128 mb_sqrt4(__m128 x) {
    return _mm_mul_ps(x, mb_rsqrt4(x));
}
'''

REPLACEMENTS = [
    # (unique anchor, old, new)
    (
        "const __m128 r = _mm_sqrt_ps(r2);\n        /* dr advances ONLY",
        "const __m128 r = _mm_sqrt_ps(r2);",
        "const __m128 r = mb_sqrt4(r2);",
    ),
    (
        "const __m128 rho = _mm_sqrt_ps(rho2);",
        "const __m128 rho = _mm_sqrt_ps(rho2);",
        "const __m128 rho = mb_sqrt4(rho2);",
    ),
    (
        "const __m128 inv = mb_sel4(_mm_set1_ps(1e30f),\n"
        "                                   _mm_div_ps(_mm_set1_ps(1.0f), rho8), ok);",
        "const __m128 inv = mb_sel4(_mm_set1_ps(1e30f),\n"
        "                                   _mm_div_ps(_mm_set1_ps(1.0f), rho8), ok);",
        "const __m128 rs = mb_rsqrt4(rho8);\n"
        "        const __m128 inv = mb_sel4(_mm_set1_ps(1e30f),\n"
        "                                   _mm_mul_ps(rs, rs), ok);",
    ),
    (
        "const __m128 rr = _mm_sqrt_ps(r2);",
        "const __m128 rr = _mm_sqrt_ps(r2);",
        "const __m128 rr = mb_sqrt4(r2);",
    ),
]

# Insert the helper right after mb_sel4, which every kernel already uses.
ANCHOR = """inline __m128 mb_sel4(__m128 a, __m128 b, __m128 mask) {
    return _mm_or_ps(_mm_and_ps(mask, b), _mm_andnot_ps(mask, a));
}
"""


def main() -> int:
    srcdir = sys.argv[1] if len(sys.argv) > 1 else "/home/julian/mandelbulber/src"
    src = os.path.join(srcdir, "mb_soft.cpp")
    dst = os.path.join(srcdir, "mb_rsqrt.cpp")
    with open(src, encoding="utf-8") as handle:
        text = handle.read()

    if "mb_rsqrt4" in text:
        print("source already patched; refusing to double-patch")
        return 1

    if ANCHOR not in text:
        print("FAIL: mb_sel4 anchor not found — the file changed, re-check offsets")
        return 1
    text = text.replace(ANCHOR, ANCHOR + HELPER, 1)

    for name, old, new in REPLACEMENTS:
        count = text.count(old)
        if count != 1:
            print(f"FAIL: {name!r} matched {count} times, expected 1")
            return 1
        text = text.replace(old, new, 1)

    with open(dst, "w", encoding="utf-8") as handle:
        handle.write(text)

    # Sanity: no stray slow ops left in the exp1 kernel.
    kernel = text[text.index("deExp1Fast4") : text.index("mapDEFast")]
    slow = kernel.count("_mm_sqrt_ps") + kernel.count("_mm_div_ps")
    print(f"wrote {dst}")
    print(f"slow ops remaining inside deExp1Fast4: {slow}")
    print(f"rsqrt helper inserted: {'mb_rsqrt4' in text}")
    return 0 if slow == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
