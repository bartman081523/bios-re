/* decode_measure.c - decode a module and report how many INPUT bytes were used.
 *
 * WHY: the record header suggests 2634 compressed bytes for a 64004-byte VGA ROM
 * (24:1). That is implausible for code, so the field may not be a compressed
 * length at all. The honest way to settle it is to count what the decoder really
 * consumes: after decode() returns, `ftell(infile)` is the true stream length.
 *
 * If consumed > field, the field is not comp_size and any tool relying on it for
 * record spanning is wrong. If consumed == field, the ratio is real.
 */
#include <stdio.h>
#include <stdlib.h>

#include "probe_bail.h"
#include "kernel_probe.c"

int main(int argc, char **argv) {
    if (argc < 4) {
        fprintf(stderr, "usage: %s <rom> <offset> <origsize> [dicbit] [out]\n", argv[0]);
        return 2;
    }
    const char *rom = argv[1];
    long off = strtol(argv[2], NULL, 0);
    unsigned long origsize = strtoul(argv[3], NULL, 0);
    int dicbit = argc > 4 ? atoi(argv[4]) : 13;
    const char *outpath = argc > 5 ? argv[5] : "/tmp/decode_measure.bin";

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
    ifc.packed = (unsigned long)(fsz - off);   /* deliberately permissive */
    ifc.dicbit = dicbit;
    ifc.method = 1;

    decode(ifc);

    long consumed = ftell(in) - off;
    fflush(ot);
    long outsz = ftell(ot);
    fclose(ot);
    fclose(in);

    printf("offset=0x%05lx requested=%lu produced=%ld input_consumed=%ld\n",
           off, origsize, outsz, consumed);
    return 0;
}
