# e5010 — BIOS settings audit and GPU firmware analysis

Work done in `ML6/bios-re`. Images: `images/e5010/`. Every number below was
measured on e5010 (192.168.178.85) or produced from the verified chip dump.

| artefact | what it is |
|---|---|
| `e5010_bios_pm49fl004.bin` | the chip, 512 KiB, sha256 `3625e18c…`, verified through two access paths |
| `e5010_vga_shadow_C0000.bin` | 128 KiB shadow window read from `/dev/mem` at runtime |
| `e5010_vga_bios_62k5.bin` | the extracted VGA BIOS, 64000 bytes, checksum valid |

---

## 1. The BIOS module format, and how it was cracked

`phnxdeco 0.33` reports `PhoenixBIOS hook found at 7741D`, `BCP Modules: 34`,
but prints an **empty module map** — its `PHNXID` assumptions do not fit this
TrustedCore build. So the format was derived from the bytes and then verified:

```
T-8:   f8 <b> <comp:le16> <type:le16>
T+0:   tag, 8 bytes ("_A00" + padding)
T+8:   8 bytes contentType
T+16:  8 bytes metadata
T+24:  le32 decompressed size
T+28:  LZHUF stream
```

**Verification, not assumption:** for `_A00` at `0x5D271` the size field reads
`0x3F7C = 16252`, and decoding with that size produces output byte-identical to
`toolkit/a00_phnx_decoded.bin` (`sha256 725113ed…`).

### The compression is LZHUF, not M3

`phnxfunc.c:decodeM3` is a different, older Phoenix scheme. Applied to this
image it yields 0.14–0.21 printable, i.e. noise. The correct algorithm is
**LZHUF from the LHA archiver**, `dicbit=13` (8 KiB window), as implemented in
`kernel.c`.

The decoder is used **unmodified**. A behaviour change was needed for sweeping
(a wrong offset must not kill the process), and that was solved outside the
decoder: `PROBE_BAIL` replaces `exit()`, and each offset runs in a forked child.

### Result: 16 of 28 modules decoded

Modules whose size field does not parse were resolved by **bisection against the
decoder** — `size > true` makes the Huffman tables invalid and the decoder
abort, `size <= true` decodes cleanly, so the largest size that still exits 0 is
the true size. That is a measurement, not a guess.

```
_R00 64004   _R01 43012   _Q00 55780   _K00 34356   _H00 86341
_E00 39167   _M00 18532   _L03 32001   _T00 22740   _S00 17696
_A00 16252   _L00 14778   _L02 19415   _D00  4212   _L01  1881
```

Twelve records still do not decode with any size in range. Reported as open, not
worked around. One bug of my own is fixed and documented in the script: the
bisection left a stale output file, so `true=64004` once appeared with
`outlen=57344`. Size and content now always belong to the same run.

---

## 2. What the setup menu actually offers

Read from the decoded string module `_S00`, which is 79 % printable text. These
are the **real labels**, not a generic Phoenix feature list:

| setting | choices / note in the BIOS |
|---|---|
| **Frame Buffer Size** | "Selects the memory size used for the video controller." + NOTE: "After any change in this option, system must be powered off to take effect." |
| **Core Multi-Processing** | Disabled = 2nd core is disabled |
| **C State supported** | `_C1` / `_C1C2` / `_C1C2C3` — currently C1,C2,C3 |
| **SATA Mode** | Legacy / Native / RAID |
| **Boot priority order** | full device list with F/r/x/Shift+1 keys |
| **Password on boot** | Clear / Set |
| **USB Legacy Support** | enable/disable |
| **Wireless LAN** | off, or last status at power on |
| **Cache System BIOS / Cache Video BIOS area** | caching controls |
| **TV Out / HDTV Type / TV H/W Layout** | VT1623 encoder: NTSC, PAL variants, 480P…1080P |
| **SMART Monitoring**, **Post Beep**, **Boot-time Diagnostic Screen**, **Boot-time Diagnostic** | misc |
| **Frequency Ratio** | "Select the internal frequency multiplier of the CPU" |

Also present as strings, so the firmware knows about them: DDR200/266/333/400/
533/667, `Dual Channel`, `Single Channel`, 128 MB, 256 MB.

---

## 3. Which of those can actually help — measured, not assumed

The question behind the audit is "make the renderer faster". So the bottleneck
was measured first.

### The renderer is CPU-compute-bound, not memory-bound

```
192x120  23040 px  43.37 fps   23.1 ms   1002.6 ns/pixel
256x160  40960 px  22.71 fps   44.0 ms   1074.2 ns/pixel
320x200  64000 px  13.84 fps   72.3 ms   1129.7 ns/pixel
384x240  92160 px   9.30 fps  107.5 ms   1166.4 ns/pixel
480x300 144000 px   5.67 fps  176.4 ms   1225.0 ns/pixel
```

Cost per pixel **rises** with resolution (1003 → 1225 ns) and there is no fixed
overhead term, so the work is per-pixel. Thread scaling is:

```
1 thread   4.68 fps      2 threads  9.31 fps      = 1.99x
```

**Perfect 1.99× scaling at two threads rules out any shared bottleneck**,
including memory bandwidth. This is the single most useful number in the audit,
because it tells us which settings are pointless.

The arithmetic agrees: 64 bytes of per-pixel state × 92160 px × 9.3 fps is
52 MiB/s against a measured 4235 MiB/s of read bandwidth — about 1.2 %.

### Therefore: Frame Buffer Size and Dual Channel cannot help the renderer

- **Frame Buffer Size** reclaims RAM. Available memory is 1840 MiB and the
  renderer's working set is ~96 MiB. Reclaiming 128 MiB changes nothing about
  throughput.
- **Dual Channel** is a bandwidth lever. Bandwidth is not the limit (1.99×
  scaling). It would be the right lever for a *different* workload.

Measured for the record: single-channel read is **4235 MiB/s**, and the DIMMs
are **1 GiB + 2 GiB**, i.e. mismatched, so full interleave is not possible
anyway. The 256 MiB at `0xAFF00000–0xBFFFFFFF` is the IGP framebuffer backing.

### No thermal throttling

```
idle  51–58 °C   2194 MHz constant
load  77–81 °C   2194 MHz constant
```

The CPU never leaves its maximum frequency. There is nothing to gain here.

### The one real defect: broken TSC

```
clocksource: timekeeping watchdog on CPU0: Marking clocksource 'tsc' as unstable
             'tsc' skewed 420117 ns over watchdog 'acpi_pm' interval of 506 ms
tsc: Marking TSC unstable due to clocksource watchdog
current clocksource: acpi_pm
```

Cost measured:

```
e5010 (acpi_pm)   clock_gettime  1366.0 ns/call
host  (tsc)       clock_gettime    19.3 ns/call      = 71x
```

FADT explains why TSC is unusable: `C1_NOT_AVAIL`, `C3_NOT_STOP`,
`P_LVL3_CANNOT_BE_USED` are all set, so the firmware declares C3 but states its
timer cannot be trusted. This is a genuine firmware defect.

**But it cannot help the renderer.** The source only reads the clock ~4× per
frame (`nowSec()` at `frameStart`, `tRender`, `tPresent`, `tDone`), not per
pixel:

```
4 × 1366 ns = 5.5 µs  against  107 ms/frame  = 0.005 %
```

Worth fixing for general system behaviour and for tracing accuracy, not for
throughput. Fixing it is `clocksource=tsc` on the cmdline, an OS-side change, not
a setup option.

### SATA is link-limited, not queue-limited

```
nr_requests = 2 → 512 MiB sequential = 138 MB/s
nr_requests = 256 → 512 MiB sequential = 138 MB/s
4K random: 1677 ms vs 1685 ms  (no difference)
ata1.00: NCQ (depth 0/32)
```

Queue depth is irrelevant here; the 1.5 Gbps SATA link is the ceiling. NCQ depth
`0/32` means the drive supports it but the driver does not use it, consistent
with the VIA legacy controller.

> [!NOTE]
> A correction on `nr_requests`. The first reading in my log was 2, and the test
> claimed to restore that value; it did not. Measured afterwards: `sda` sits at
> **4**, and writing 1 or 2 returns `rc=0` but the value does not change, so 4 is
> enforced as a floor. 4 is also the kernel default (`BLKDEV_DEFAULT_RQ`), so the
> current state is the normal one and nothing was left altered. The "restored to
> 2" line in my script output was wrong and is retracted here.

---

## 4. GPU firmware: it exists, it is identified, and it is separable

There is **no `55AA` option ROM anywhere in the chip** — 12 raw `55AA` byte pairs
exist but none at an option-ROM header position, and no `VGA BIOS` / `Chrome9`
strings. That is why an earlier pass concluded "the VGA BIOS is not in the flash".

It is in the flash — **compressed, as module `_R00`**:

```
_R00 at 0x14B67   decompressed size 64004   payload 40936   ratio 1.56:1
```

Decoded, it starts `55 AA 7D E9` and is **byte-identical** to the runtime shadow
read from `/dev/mem` at `0xC0000`:

```
sha256 242c00410028fff315a6627a2c935e21ac1b0d856cce178a16b157e12bdc40cc
       (identical for the decoded module and the shadow copy)
```

### Identity

```
option ROM signature   55 AA
size                   125 blocks = 64000 bytes
PCIR                   vendor 0x1106  device 0x3371  class 0x030000
8-bit checksum         0x00  (valid)
strings                '   VIA A3L2146N'      at 0x5E
                       '*VT3364   Mobile  VT1623'  at 0x6F
                       'VIA N3364'           at 0x648F
build date             05/30/07
```

The device ID matches the running card exactly: `01:00.0 VGA 1106:3371
[Chrome 9 HC]`. This is the machine's own VGA BIOS, not a lookalike.

---

## 5. Can it be upgraded? The encoder question, answered

A patch needs the reverse direction. Measured, in order:

| step | result |
|---|---|
| decoder vs known-good reference | **byte-identical** |
| stock encoder round-trips its own output | **identical** (16252 → 6708 → 16252) |
| stock encoder stream fed to the Phoenix decoder | **0 bytes** |

The reason is a format incompatibility, not a bug:

| constant | `toolkit/lzhuf.c` | `kernel.c` (Phoenix) |
|---|---|---|
| `THRESHOLD` | 2 | 3 |
| `MAXMATCH` | 60 | 256 |
| `NC` (literal alphabet) | 314 | 510 |

A different alphabet size means different Huffman tables, so the bitstreams are
not interchangeable. **There is no encoder in this repository, or on this
machine, that produces Phoenix-LZHUF.** Writing one from the decoder is possible
but it is a project, and it is not started.

One more trap worth recording: `lzhuf.c` writes a 4-byte little-endian size header
before the stream; Phoenix records keep the size in the record header at `T+24`
instead. Feeding a headerless Phoenix stream to the stock decoder made it emit
**2.6 GB** of garbage. Every decode is now run under a `ulimit -f` cap.

So the honest answer to "can we take the GPU firmware apart and upgrade it":

- **Apart: yes.** Done, identified, checksum validated, and reproducible.
- **Back together: not yet.** The compressor is missing. Everything else a patch
  needs (record length update, `T+24` update, BIOS checksum) is straightforward
  once that exists.

---

## 6. What still blocks any write, and it is not software

1. **No serial console.** Measured earlier: every register at `0x3F8` reads
   `0xFF`, scratch register holds no value, `type` is `PORT_UNKNOWN`, writes
   return `EIO`. netconsole is the only channel and it depends on the NIC.
2. **No proven way to see the firmware POST screen.** Unverified.
3. **No compressor for the module format** (§5).
4. **No upgraded VGA BIOS to install.** The installed one is from 2007, and VIA
   stopped shipping Chrome9 updates long ago. Even with a compressor there is
   nothing newer to put in.

Point 4 matters most: the question "can we upgrade the GPU firmware" has a
mechanical answer and a practical one. Mechanically we are one component short.
Practically, there is no newer firmware in existence for `1106:3371` that this
project has located, so the upgrade has no destination.

## 7. Retractions and corrections in this pass

- "The VGA BIOS is not in the flash" — wrong. It is there as compressed module
  `_R00`, byte-identical to the shadow.
- "The image is LZHUF-compressed throughout" — the compressor is LZHUF, but
  `decodeM3` is the wrong algorithm for it and was tried first.
- The `comp_size` field at `T-6` is **not** the compressed length: `_R00` reads
  2634 but consumes 40929. Module boundaries come from neighbouring tag offsets,
  and `consumed ≤ span` holds with 7 bytes of bit-buffer slack.
- A stale-output bug in my own bisection made `true` and `outlen` disagree once.
  Fixed; size and content now come from the same run.
