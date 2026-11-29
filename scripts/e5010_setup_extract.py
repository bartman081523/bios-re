#!/usr/bin/env python3
"""Extract the e5010 setup menu structure from the string module.

WHY THIS WORKS
==============
Phoenix stores setup as a string table plus a question database. The string table
is plain text: menu labels, help text, and the *choice lists* ("Disabled",
"Enabled", "Auto", "DDR200"...). Dumping the table in file order shows the menu
structure without needing the question database, because Phoenix emits labels
and their choices adjacently.

Nothing here is inferred from memory of other Phoenix BIOSes: every line printed
below came out of scratch/e5010_modules_all/_S00.bin, which was decoded from the
chip with a decoder validated byte-identical against a known-good reference.
"""
import re
import sys
import os

MOD = sys.argv[1] if len(sys.argv) > 1 else "scratch/e5010_modules_all/_S00.bin"
d = open(MOD, "rb").read()
print("module: %s (%d bytes)" % (MOD, len(d)))

# Collect printable strings with offsets, in order.
strs = [(m.start(), m.group().decode("ascii", "replace"))
        for m in re.finditer(rb"[ -~]{4,}", d)]
print("printable strings: %d\n" % len(strs))

# Choice values Phoenix uses. Recognising these lets a label be separated from
# its options without a question database.
CHOICES = {
    "Disabled", "Enabled", "Auto", "AUTO", "Manual", "None", "Both", "Off", "On",
    "Yes", "No", "Clear", "Set", "Other", "User", "System",
    "DDR200", "DDR266", "DDR333", "DDR400", "DDR533",
    "1", "2", "4", "8", "16", "32", "64", "128", "256", "512",
    "Mode 0", "Mode 1", "Mode 2", "Mode 3",
    "Legacy", "Native", "AHCI", "RAID", "IDE",
    "S1", "S3", "S1&S3",
    "Quick", "Diagnostic",
    "COM1", "COM2", "COM3", "COM4",
    "PS/2", "USB", "FDD", "HDD", "CDROM", "LAN",
}

# Labels: capitalised, end with ':' most of the time, and are not help sentences.
def is_label(s):
    if len(s) > 48:
        return False
    if s in CHOICES:
        return False
    if s.endswith(":"):
        return True
    # Phoenix also uses non-colon labels for headings
    return bool(re.match(r"^[A-Z][A-Za-z0-9 /&\-]{2,30}$", s)) and " " not in s.strip()

print("=== menu labels with the choices that follow them ===")
cur_label = None
cur_help = []
found = 0
for i, (off, s) in enumerate(strs):
    if is_label(s):
        # Print the previous block if it had choices
        if cur_label is not None and cur_help:
            print("\n  %-40s @0x%05x" % (cur_label[1][:40], cur_label[0]))
            for h in cur_help[:8]:
                print("      %s" % h[:78])
            found += 1
            if found > 60:
                break
        cur_label = (off, s)
        cur_help = []
    elif s in CHOICES:
        cur_help.append("<choice> " + s)
    elif 12 <= len(s) <= 90 and s[0].isupper() and " " in s:
        # help text sentence
        cur_help.append(s)

# Final block
if cur_label and cur_help:
    print("\n  %-40s @0x%05x" % (cur_label[1][:40], cur_label[0]))
    for h in cur_help[:8]:
        print("      %s" % h[:78])

print()
print("=== every DISTINCT choice value present in the module ===")
present = sorted({s for _, s in strs if s in CHOICES})
print("  " + ", ".join(present))

print()
print("=== all labels ending in ':' ===")
labels = [(o, s) for o, s in strs if s.endswith(":") and len(s) < 60]
print("  %d labels" % len(labels))
for o, s in labels:
    print("    0x%05x  %s" % (o, s))
