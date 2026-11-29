/* decode_one.c - decode a single Phoenix LZHUF stream at a known offset.
 *
 * Uses the unmodified, already-verified decoder from kernel.c (LZHUF from the
 * LHA archiver). Success is judged by the caller with an independent check, not
 * by this program's exit code: a stream can decode without error and still be
 * the wrong offset, which is why the printable ratio and the size are reported.
 *
 * usage: decode_one <rom> <offset> <origsize> [dicbit]
 */
#include <stdio.h>
#include <stdlib.h>

#include "probe_bail.h"
#include "kernel_probe.c"

static double printable_ratio(const char *path, size_t *n) {
    FILE *f = fopen(path, "rb");
    if (!f) { *n = 0; return 0.0; }
    size_t pr = 0, cnt = 0;
    int c;
    while ((c = fgetc(f)) != EOF) {
        cnt++;
        if ((c >= 32 && c < 127) || c == 9 || c == 10 || c == 13) pr++;
    }
    fclose(f);
    *n = cnt;
    return cnt ? (double)pr / cnt : 0.0;
}

int main(int argc, char **argv) {
    if (argc < 4) {
        fprintf(stderr, "usage: %s <rom> <offset> <origsize> [dicbit] [out]\n", argv[0]);
        return 2;
    }
    const char *rom = argv[1];
    long off = strtol(argv[2], NULL, 0);
    unsigned long origsize = strtoul(argv[3], NULL, 0);
    int dicbit = argc > 4 ? atoi(argv[4]) : 13;
    const char *outpath = argc > 5 ? argv[5] : "/tmp/decode_one_out.bin";

    FILE *in = fopen(rom, "rb");
    if (!in) { perror("rom"); return 1; }
    fseek(in, 0, SEEK_END);
    long fsz = ftell(in);
    fseek(in, off, SEEK_SET);

    FILE *ot = fopen(outpath, "wb");
    if (!ot) { perror("out"); return 1; }

    interfacing ifc;
    ifc.infile = in;
    ifc.outfile = ot;
    ifc.original = origsize;
    ifc.packed = (unsigned long)(fsz - off);
    ifc.dicbit = dicbit;
    ifc.method = 1;

    decode(ifc);
    fclose(ot);
    fclose(in);

    size_t n = 0;
    double pr = printable_ratio(outpath, &n);
    fprintf(stderr, "decoded %zu of %lu bytes, printable %.3f -> %s\n",
            n, origsize, pr, outpath);
    return 0;
}
