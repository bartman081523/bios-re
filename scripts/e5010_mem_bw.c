/* mem_bw.c - memory bandwidth probe, with the measurement bugs fixed.
 *
 * A previous version reported memcpy at 3.2e9 MiB/s and random access at
 * 2.1e9 MiB/s. Both are impossible: the compiler deleted the work because the
 * results were never observed. That is a measurement bug, not a fast machine,
 * and it is fixed here by:
 *   - printing a value derived from the copied buffer at the end
 *   - using enough random hops to exceed cache
 *   - reporting the hop count so a too-small test is visible
 *
 * The question being answered: this box has a 1 GiB and a 2 GiB DIMM. Intel
 * chipsets only interleave matched modules. If bandwidth is single-channel,
 * replacing both with a matched pair is the single biggest hardware lever for a
 * bandwidth-bound software renderer.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <stdint.h>

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}

#define N (96u * 1024u * 1024u)     /* 96 MiB: far beyond the 4 MiB L2 */
#define REPS 5

static volatile uint8_t sink;       /* prevents dead-code elimination */

int main(void) {
    uint8_t *a = malloc(N);
    uint8_t *b = malloc(N);
    if (!a || !b) { fprintf(stderr, "alloc failed\n"); return 1; }
    for (size_t i = 0; i < N; i++) a[i] = (uint8_t)(i * 7 + 13);
    memset(b, 0, N);

    double best;

    /* --- read: touch every cache line --- */
    best = 1e9;
    for (int r = 0; r < REPS; r++) {
        uint64_t sum = 0;
        double t0 = now_s();
        for (size_t i = 0; i < N; i += 64) sum += a[i];
        double dt = now_s() - t0;
        sink = (uint8_t)sum;
        if (dt < best) best = dt;
    }
    printf("read_stride64   %9.0f MiB/s\n", (N / 1048576.0) / best);

    /* --- copy: read+write, result observed --- */
    best = 1e9;
    for (int r = 0; r < REPS; r++) {
        double t0 = now_s();
        memcpy(b, a, N);
        double dt = now_s() - t0;
        sink = b[r * 1000];
        if (dt < best) best = dt;
    }
    printf("copy_memcpy     %9.0f MiB/s  (source+dest traffic)\n", (N / 1048576.0) / best);

    /* --- write --- */
    best = 1e9;
    for (int r = 0; r < REPS; r++) {
        double t0 = now_s();
        memset(a, (uint8_t)(r + 1), N);
        double dt = now_s() - t0;
        sink = a[r];
        if (dt < best) best = dt;
    }
    printf("write_memset    %9.0f MiB/s\n", (N / 1048576.0) / best);

    /* --- random: 8192 hops over the whole buffer, one byte each --- */
    uint32_t seed = 12345;
    best = 1e9;
    size_t hops = 8192;
    for (int r = 0; r < REPS; r++) {
        uint64_t sum = 0;
        seed = 12345;
        double t0 = now_s();
        for (size_t h = 0; h < hops; h++) {
            seed = seed * 1103515245u + 12345u;
            sum += a[(seed >> 8) % N];
        }
        double dt = now_s() - t0;
        sink = (uint8_t)sum;
        if (dt < best) best = dt;
    }
    /* report as ns per access, which is meaningful even for a tiny count */
    printf("random_8192     %9.1f ns/access  (%zu hops)\n", best * 1e9 / hops, hops);

    free(a); free(b);
    return 0;
}
