/* probe_bail.h - makes the original Phoenix decoder abortable.
 *
 * The unmodified kernel.c calls exit(1) whenever a Huffman table does not add
 * up. For a sweep that is fatal: the first wrong offset kills the process.
 *
 * Each offset is therefore tried in a forked child (see lzhuf_sweep.c), and this
 * header turns PROBE_BAIL into a plain _exit from that child. The decoder code
 * itself is not modified beyond the exit->PROBE_BAIL substitution that was
 * applied by sed, so the algorithm stays the verified one.
 */
#ifndef PROBE_BAIL_H
#define PROBE_BAIL_H

#include <unistd.h>
#include <stdio.h>

/* Exit code 9 marks "decoder rejected this stream". A child that finishes
 * normally exits 0, so the parent can tell the two apart without parsing.
 *
 * NOTE: no fflush here. A child inherits the parent's stdout buffer, and
 * flushing it would re-print the progress header once per forked child. _exit
 * deliberately skips flushing, which is exactly what is wanted. */
#define PROBE_BAIL() do { _exit(9); } while (0)

#endif
