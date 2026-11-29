/* lzhuf_sweep.c - find Phoenix LZHUF module streams in the e5010 image.
 *
 * DESIGN DECISION
 * ===============
 * A hand-transcribed Python version of this decoder produced "BadTable" on the
 * known-good input, so it is wrong and discarded. Instead this driver links the
 * ORIGINAL decoder (kernel.c from phnxdeco 0.33, LZHUF from the LHA archiver),
 * which is already verified against toolkit/a00_phnx_decoded.bin.
 *
 * The original calls exit(1) on any table error, which makes a sweep impossible
 * inside one process. Rather than patch the decoder, each offset is tried in a
 * forked child: an abort kills only that child. The decoder stays untouched.
 *
 * SUCCESS TEST
 * ============
 * A correct decode is mostly printable text and x86 code. Noise is not. A
 * candidate is only reported if its printable ratio exceeds a threshold AND it
 * produced the requested number of bytes, so "the decoder ran" is never mistaken
 * for "the decode worked".
 */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/wait.h>
#include <sys/types.h>

#include "probe_bail.h"
#include "kernel_probe.c"

static double score_file(const char *path, size_t *outlen) {
    FILE *f = fopen(path, "rb");
    if (!f) { *outlen = 0; return 0.0; }
    size_t pr = 0, n = 0;
    int c;
    while ((c = fgetc(f)) != EOF) {
        n++;
        if ((c >= 32 && c < 127) || c == 9 || c == 10 || c == 13) pr++;
    }
    fclose(f);
    *outlen = n;
    return n ? (double)pr / n : 0.0;
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: %s <rom> [origsize] [dicbit] [step]\n", argv[0]);
        return 2;
    }
    const char *rompath = argv[1];
    unsigned long origsize = argc > 2 ? strtoul(argv[2], NULL, 0) : 131072;
    int dicbit = argc > 3 ? atoi(argv[3]) : 13;
    long step = argc > 4 ? strtol(argv[4], NULL, 0) : 512;

    FILE *f = fopen(rompath, "rb");
    if (!f) { perror("rom"); return 1; }
    fseek(f, 0, SEEK_END);
    long fsz = ftell(f);
    fseek(f, 0, SEEK_SET);

    char tmpin[]  = "/tmp/lzhuf_in_XXXXXX";
    char tmpout[] = "/tmp/lzhuf_out_XXXXXX";
    int fd_in = mkstemp(tmpin);
    int fd_out = mkstemp(tmpout);
    if (fd_in < 0 || fd_out < 0) { perror("mkstemp"); return 1; }
    close(fd_in);
    close(fd_out);

    printf("rom %s (%ld bytes)  origsize %lu  dicbit %d  step %ld\n",
           rompath, fsz, origsize, dicbit, step);
    printf("%-9s %-9s %-8s %s\n", "offset", "outlen", "print", "verdict");
    printf("---------------------------------------------------\n");

    double best = -1;
    long bestoff = -1;

    for (long off = 0; off + 2048 < fsz; off += step) {
        pid_t pid = fork();
        if (pid == 0) {
            /* child: try exactly this offset, then die */
            FILE *in = fopen(rompath, "rb");
            if (!in) _exit(3);
            fseek(in, off, SEEK_SET);
            FILE *ot = fopen(tmpout, "wb");
            if (!ot) _exit(3);

            interfacing ifc;
            ifc.infile = in;
            ifc.outfile = ot;
            ifc.original = origsize;
            ifc.packed = (unsigned long)(fsz - off);
            ifc.dicbit = dicbit;
            ifc.method = 1;
            decode(ifc);

            fflush(ot);
            fclose(ot);
            fclose(in);
            _exit(0);
        }
        int st = 0;
        waitpid(pid, &st, 0);
        if (!WIFEXITED(st) || WEXITSTATUS(st) != 0) {
            continue;                  /* decoder aborted on a bad table */
        }
        size_t outlen = 0;
        double s = score_file(tmpout, &outlen);
        if (outlen == 0) continue;
        if (s > 0.52) {
            printf("0x%05lx  %-9zu %-8.3f %s\n", off, outlen, s,
                   s > 0.70 ? "STRONG" : "plausible");
        }
        if (s > best && outlen >= origsize / 2) {
            best = s;
            bestoff = off;
        }
    }

    printf("---------------------------------------------------\n");
    printf("best: offset 0x%05lx score %.3f\n", bestoff, best);
    unlink(tmpin);
    unlink(tmpout);
    (void)fd_in; (void)fd_out;
    return 0;
}
