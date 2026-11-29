# e5010 GPU-Firmware: Quellcode-Analyse, Struktur und Upgradepfad

**Stand:** 2026-11-30 · **Gerät:** e5010 (VIA CN896 / Chrome9 HC IGP `1106:3371`)
**Repo:** `bios-re` · **Engine:** `ML6/rea`
**Nichts wurde auf ein Gerät geschrieben.** Alle Aussagen sind Messungen am Dump.

---

## 0. Kurzfassung

| Frage | Antwort | Beleg |
| --- | --- | --- |
| Wo ist die GPU-Firmware? | Modul `_R00`, LZHUF-komprimiert, 64000 B Nutzdaten | Dekodat byte-identisch mit Laufzeit-Shadow `0xC0000` |
| Ist die Formatbeschreibung vollständig? | Ja, in **beide** Richtungen | Encoder → Decoder byte-exakt, 64000/64000 |
| Kann man sie ändern? | Ja, technisch vollständig | Repack-Pipeline läuft, `identical=True` |
| Bringt ein Upgrade etwas? | **Nein, nicht für Linux** | Treiber liest die VBE-Tabellen nicht (siehe §5) |
| Was fehlt zum Schreiben? | Prüfsummen-Schema unbekannt | Gesamt-Summe `0xB0`, keine 64K-Konvention |
| Was fehlt physisch? | Programmer + 2 Read-Backs | kein UART, netconsole erst ab ~21 s |

**Der entscheidende Befund ist nicht technisch, sondern funktional:** das VGA-BIOS ist
auf diesem Gerät für den laufenden Linux-Betrieb **wirkungslos**, weil `via_drm` seine
Modi aus einem Hardwareregister und EDID ableitet. Ein Firmware-Upgrade wäre nur für
den Pre-Boot-Pfad (POST, VGA-Text, Bootmenü) und für DOS/FreeDOS relevant.

---

## 1. Modul-Zensus des System-BIOS (512 KiB)

28 Modul-Records gefunden, **23 dekodierbar**. Jedes Dekodat trägt ein
4-Byte-Container-Präfix:

```
off 0: le16 Gesamtlänge  (== decompressedSize, Nutzdaten inklusive)
off 2: 0x00
off 3: 0x19
```

**Gemessen: 23 von 23 Modulen** tragen exakt dieses Präfix. Wird es nicht abgezogen,
scheitert jede Signatur-Suche und jede Prüfsumme um genau 4 Byte — das war die Ursache
dafür, dass eine frühere Analyse `DSDT` und `55AA` nicht fand.

| Modul | Tag-Offset | dekomprimiert | Inhalt | Identifikation |
| --- | --- | --- | --- | --- |
| `_R00` | `0x014b67` | 64004 | **PCI-Option-ROM `1106:3371`, class `030000`** | VGA-BIOS, Checksumme OK, `05/30/07` |
| `_R01` | `0x03630e` | 43012 | **PCI-Option-ROM `1106:3065`, class `000002`** | PXE: Intel UNDI PXE-2.0 (build 082), VIA BootAgent v2.43 (2005/12/15) |
| `_A00` | `0x05d271` | 16252 | ACPI `DSDT`, len 16248, OEM `VIA`/`PTL_ACPI` | Runtime-DSDT |
| `_A02` | `0x05fea6` | 248 | ACPI `FACP`, len 244, OEM `VN896` | FADT v3 |
| `_A01` | `0x05ff32` | 120 | ACPI `FACP`, len 116, OEM `VN896` | FADT v1 |
| `_S00` | `0x05b19b` | 17696 | Text, 79 % printable | Setup-Strings |
| `_L00` | `0x064498` | 14775 | Text, 93 % printable | Sprachstrings |
| `_B00`–`_B05` | — | 28934…62676 | **Code, kein Option-ROM** | siehe Korrektur unten |
| `_C00`,`_X00`,`_X01`,`_G00` | — | — | Größenfeld unsinnig | Record defekt |
| `_X02` | `0x069c99` | 156 | Dekodierung scheitert (`depth > 16`) | Record/Stream defekt |

### Korrektur einer früheren Annahme

Ich hatte aus dem Tag-Buchstaben geschlossen, `_B00`–`_B05` seien Option-ROMs
(`classType: "OPTION_ROM"`). **Das ist falsch.** Gemessen: keines der sechs beginnt mit
`55AA`, keines hat eine `PCIR`-Struktur. Es ist gewöhnlicher Code.
`classifyModuleName()` in REA klassifiziert weiter nach Buchstaben — die Funktion ist
als Heuristik brauchbar, aber ihre Ausgabe darf nicht als Befund gelesen werden. Die
verlässliche Klassifikation ist `decompressModule()`, das die Bytes prüft.

Zweite Korrektur: `compressedSize` im Record ist **nicht** die Zahl der Bytes, die der
Decoder konsumiert, sondern deren Wert minus eins. Gemessen an zwei Modulen:

| Modul | Record `comp` | tatsächlich konsumiert | Differenz |
| --- | --- | --- | --- |
| `_R00` | 40928 | 40929 | +1 |
| `_A00` | 6370 | 6371 | +1 |

Der Decode muss deshalb über `decompressedSize` gesteuert werden, nicht über `comp`.
Zwei von zwei gemessenen Modulen zeigen `+1`; das ist ein belastbarer Befund für dieses
Image, aber keine allgemeine Formatregel.

---

## 2. Der Encoder — das fehlende Stück

Es gab **keinen** Phoenix-LZHUF-Encoder, weder in `bios-re` noch in REA. `toolkit/lzhuf.c`
ist die LHA-Variante mit anderen Konstanten (`THRESHOLD` 2/3, `MAXMATCH` 60/256,
`NC` 314/510) und deshalb nicht kompatibel. Ohne Encoder ist jedes Firmware-Upgrade eine
Sackgasse: man kann lesen, aber nicht zurückschreiben.

`scripts/e5010_lzhuf_encode.py` schließt die Lücke. Format, wie der Decoder es liest:

```
pro Block:  16 Bit Symbollänge   (Symbole, nicht Bytes — der Decoder dekrementiert
                                  seinen Zähler pro decodeC())
            pt_len über NT=19 (TBIT=5)
            c_len  über NC=510 (CBIT=9)
            pt_len über NP=14 (PBIT=4)
            Symbole: Literal 0..255 | Match 256..509 (Länge 3..256)
```

Zwei harte Randbedingungen, beide aus dem Decoder abgeleitet:

1. **Der Code muss vollständig sein.** `makeTable()` wirft `codeword != table size`,
   wenn die Kraft-Summe nicht exakt 1 ist. Huffman-Längen aus einem echten Baum
   erfüllen das; handgewählte Längen nicht.
2. **Keine Codelänge > 16.** Der Decoder wirft bei `depth > 16`. Bei pathologischen
   Verteilungen werden die Frequenzen halbiert und der Baum neu gebaut, bis alle Längen
   passen — das erhält die Ordnung und damit die Vollständigkeit.

### Messergebnisse

```
Länge der Modusliste 0x4610: 60 Einträge, Terminator bei 0x4688
Blockgröße  0x1000 → 42652 B  (0.666)   round-trip identisch
Blockgröße  0x4000 → 41516 B  (0.649)   round-trip identisch
Blockgröße  0x8000 → 41370 B  (0.646)   round-trip identisch
Original _R00       40928 B            ← Vergleichswert
```

Der Encoder ist damit 442 Byte (1.08 %) schlechter als der Original-Encoder von VIA.
Das ist erwartbar (einfache Hash-Ketten, 64 Kandidaten) und für einen Beweis
ausreichend — für einen echten Schreibvorgang wäre es ein Problem, weil der Slot
`_R00` exakt 40928 Byte groß ist und alle folgenden Module lückenlos anschließen
(8 Byte Zwischenraum, `measured`).

### Der Repack-Beweis

`scripts/e5010_vga_repack.py`:

```
original      64000 bytes  sha256 242c00410028fff3
own checksum  0x00 (valid)
mode list     60 entries at 0x4610, terminator at 0x4688
edit          first entry 0x0101 -> 0x0184 (identical length)
checksum fix  last byte -> 0x7d, sum now 0x00
encoded       41370 bytes (slot 40928, delta +442)
decode        64000 bytes  identical=True
```

Damit ist die Formatfrage **vollständig geklärt**, in beiden Richtungen, mit einer
echten Änderung und wiederhergestellter ROM-Prüfsumme.

---

## 3. Struktur der VGA-Firmware

Header: `55AA`, `0x7D` Blöcke = 64000 B, Checksumme `0x00` gültig, `PCIR` bei `0x44`
→ Vendor `0x1106`, Device `0x3371`, Class `0x030000`.
Init-Vektor `0xE9 rel=152` → **Datei `0x009E`, Laufzeit `C009E:0000`**.
Identitätsstrings: `VIA A3L2146N` @`0x5E`, `*VT3364   Mobile  VT1623` @`0x6F`,
`VIA N3364` @`0x648F`. Build-Datum `05/30/07`.

### 16-Bit-Kontrollfluss

Ghidra liefert für dieses Rohformat **1 Prozedur und 0 Strings** — nutzlos. Der Index
in `scripts/e5010_vga_cfg.py` dekodiert stattdessen selbst. Die zentrale Falle:

> Capstone gibt für `CS_MODE_16` Branch-Ziele in einer Form zurück, die nicht als
> Adresse brauchbar ist: `call 0xbcb48` für ein Byte bei IP `0x00B7` ist **nicht**
> „Offset `0xBCB48`". Über 90 Branches im Init-Bereich gemessen gilt stattdessen
> `(IP + Länge + rel16) & 0xFFFF` in **90 von 90** Fällen.

Mit korrekter Maskierung ab `0x009E`:

```
erreicht     2669 Instruktionen, 5779 Bytes = 9.0 %
Routinen     442
call-Ziele   157
jmp-Ziele    287
```

Die 9 % sind **kein** Analysefehler, sondern eine Eigenschaft des Images. Der
Init-Code installiert seinen Hauptpfad über die IVT:

```
00d1  mov word ptr [0x40], ax     ; [0x0040] = Offset des INT-10h-Vektors
00d4  mov word ptr [0x42], cs     ; [0x0042] = Segment
```

und `[0x40] = 0x8368`. Dieser Handler ist über den Root erreichbar (geprüft: +29 Byte,
+2 Routinen), der Hauptpfad geht also nicht über einen verpassten Call verloren.
Die großen unbelegten Bereiche sind datenlastig:

```
Region 0x03A5..0x6503 = 24926 B: 6638 Nullbytes, 188 ASCII-Läufe ≥6,
                                  kein `out`, kein `push bp`, alle 256 Bytewerte
```

Gegenprobe mit naivem 16-Alignment-Sweep: 97.2 % „dekodierbar" — ein Wert, der nichts
beweist, weil beliebige Bytefolgen in 16 Bit fast immer dekodieren. **9 % erreichte
Bytes sind die belastbare Zahl, 97 % sind es nicht.**

### VBE-Moduslisten

`0x4610`: 60 Einträge, `0xFFFF`-Terminator bei `0x4688`.
`0x463A`: 39 Einträge (Teilmenge ab `0x0105`).

Enthalten sind u. a. `0x0101` 640×480×8, `0x0111` 640×480×16, `0x0118` 1024×768×24,
`0x013C` 1280×800×24, `0x013E` 1280×800×32, `0x017C` 1680×1050×32, `0x01B9` 1920×1200×32.
Die Liste ist für ein Gerät von 2007 ungewöhnlich vollständig.

Der eigentliche VBE-Info-Block existiert **nicht** im ROM — er wird zur Laufzeit vom
Code erzeugt. Der String `VESA` bei `0xA23D` ist eine Instruktion (`mov eax,'VESA'`),
kein Datenblock (VBE-Version läse sich sonst als `0x2666`).

---

## 4. Zwei DSDTs — und was sie unterscheidet

| | Flash `_A00` | Laufzeit-Dump | 
| --- | --- | --- |
| Länge | 16248 | 16248 |
| OEM/Table | `VIA` / `PTL_ACPI` | `VIA` / `PTL_ACPI` |
| OEM-Revision | `0x00001000` | `0x06040000` |
| Prüfsumme | `0xAF` | `0x05` |
| Differierende Bytes | **25 von 16248** | |

Fünf Cluster, nicht ein einzelner Patch:

| Offset | Flash | Laufzeit | Deutung |
| --- | --- | --- | --- |
| `0x0009` | `0xAF` | `0x05` | Prüfsumme (Folge der anderen Änderungen) |
| `0x0019..0x001B` | `…` | `…` | OEM-Revision |
| `0x016F..0x0177` | `FF FF FF FF 0C 47 00 FF FF` | `4C 4F E9 AF 0C 01 00 00 00` | **POST-Platzhalter**, `OperationRegion(OSTY)`-Basis |
| `0x079F..0x07A7` | `FF FF FF FF 0C 40 00 FF FF` | `00 FE 00 00 0C 02 00 00 00` | **POST-Platzhalter**, `OperationRegion(PSIB)` |
| `0x07BD..0x07C5` | `FF FF FF FF 0C 41 00 FF FF` | `BC 4E E9 AF 0C 90 00 00 00` | **POST-Platzhalter**, `OperationRegion(PSCB)` |

Die drei `0xFFFFFFFF`-Werte sind **nicht** der LNKH-Patch: es sind
`OperationRegion`-Basen, die der BIOS-POST zur Laufzeit mit realen MMIO-Adressen füllt
(`0xAFE94F4C`, `0x0000FE00`, `0xAFE94EBC`). Dass ein Runtime-Dump existiert, der sich
in genau diesen Bytes unterscheidet, ist damit **kein Widerspruch**, sondern der
Normalfall: der Flash enthält das noch nicht initialisierte Bild.

Der aktive LNKH-Fix (8 Ersetzungen `LNKH` → rotierend `LNKA..LNKD`) ist davon
unabhängig und liegt in `PEGC`/`PEGD`; er wurde über den GRUB-Override eingespielt
und ist im laufenden System verifiziert (`LNKA` IRQ 9 … `LNKD` IRQ 3, keine
`AE_NOT_FOUND`-Fehler).

---

## 5. Warum ein Firmware-Upgrade für Linux nichts bringt

Das ist der wichtigste Befund und er widerspricht der Erwartung, mit der die Aufgabe
begonnen wurde.

`via_drm` bestimmt den Panel-Modus **nicht** aus den VBE-Tabellen:

```c
/* via_lvds.c:909 */
reg_value = (vga_rcrt(VGABASE, 0x3f) & 0x0f);
hdisplay  = via_lvds_info_table[reg_value].x;
vdisplay  = via_lvds_info_table[reg_value].y;
if (hdisplay && vdisplay)
        native_mode = drm_cvt_mode(dev, hdisplay, vdisplay, 60, false, false, false);
```

Die Quelle ist `CR3F[3:0]` — ein Hardwareregister — indiziert in eine **statische
Tabelle im Treiber** (`via_lvds_info_table`, 16 Einträge). Davor wird EDID über I²C
versucht. In beiden Fällen: kein Zugriff auf `0x4610`, `0x463A` oder einen VBE-Block.

Am Gerät gemessen:

```
card0-LVDS-1   status=connected   enabled=enabled   modes=1280x800 1280x800
card0-VGA-1    status=disconnected enabled=disabled modes=
```

Der Treiber liefert genau **einen** Modus (1280×800), abgeleitet aus dem Register.
Eine zusätzliche Zeile in der VBE-Liste würde daran nichts ändern.

**Konsequenz:** die VGA-Firmware wirkt auf diesem System nur im Pre-Boot-Pfad —
POST-Anzeige, VGA-Textmodus, Bootmenü, und für DOS/FreeDOS. Für den Linux-Desktop,
DRI und den Renderer ist sie irrelevant. Die früher gemessenen
Renderer-Engpässe (CPU-Compute-gebunden, perfekte Thread-Skalierung, 4235 MiB/s
Speicherbandbreite) sind davon ohnehin unberührt.

Die PXE-Firmware `_R01` ist der **einzige** Teil, dessen Upgrade eine reale Funktion
hätte: Netzwerk-Boot. Sie ist von 2005 und unterstützt kein UEFI-HTTP-Boot.

---

## 6. Was ein Schreibvorgang bräuchte

Technisch vollständig geklärt bis auf einen Punkt:

1. **Encoder** — vorhanden und verifiziert (§2).
2. **ROM-Prüfsumme** — `PciOptionRomParser.fixChecksum()` / `fix_rom_checksum()`,
   verifiziert (§2).
3. **Modul-Record** — `decomp` bei `T+24`, `comp` bei `T+20`, alle folgenden Module
   verschieben. **Kein absoluter Modul-Offset wird irgendwo im Image als `le32`
   referenziert** (gemessen für alle 28 Records) → Verschieben ist strukturell möglich.
4. **Platz** — es gibt 2200 Byte freien `0xFF`-Bereich bei `0x070230..0x070AC8` und
   24973 Byte bei `0x069E73..0x070000`. Der Encoder braucht +442 Byte; das passt in
   den freien Bereich **nur, wenn** die Verschiebung korrekt nachgezogen wird.
5. **System-BIOS-Prüfsumme — UNBEKANNT.** Gemessen:
   - Gesamt-Image-Summe `& 0xFF` = `0xB0` (**nicht** null)
   - 64-KiB-Blöcke: `5E EC 0E A2 1B 08 F4 9F` — keiner null
   - Nur 4 von 64 8-KiB-Blöcken summieren zu null (`0x66000`, `0x6a000`, `0x6c000`, `0x6e000`)
   - Kein einzelnes Byte an den üblichen Positionen macht einen 64-KiB-Block zu null

   Das Phoenix-BIOS prüft also **nicht** die simple Summe. Ohne dieses Wissen ist ein
   Schreiben ein Blindflug: ein Image mit falscher Prüfsumme wird beim nächsten Boot
   verworfen, und ohne externen Programmer ist das ein Brick.
6. **Physisch** — kein UART (`0x3F8` liefert überall `0xFF`, alle 32 `ttyS*` sind
   `serial8250`-Platzhalter), netconsole erst ab ~21 s. Ein Recovery-Pfad existiert
   nur mit CH341A + SOIC-8-Klemme und zwei identischen Read-Backs.

---

## 7. Offene Entscheidung

Bevor irgendetwas geschrieben wird, ist eine Frage zu beantworten, die die Technik
nicht beantworten kann:

> **Was soll das Upgrade leisten, wenn der Linux-Treiber die Firmware nicht liest?**

Drei Wege, mit unterschiedlichem Nutzen:

| Weg | Wirkung | Aufwand / Risiko |
| --- | --- | --- |
| **A. Nichts schreiben** | — | 0. Empfohlen, solange kein Ziel benannt ist |
| **B. VBE-Liste erweitern** | Pre-Boot + DOS; Linux unverändert | Repack steht, Prüfsummen-Schema fehlt, Flash-Risiko |
| **C. `_R01` (PXE) modernisieren** | Netzwerk-Boot, echte Funktion | Neues UNDI-ROM müsste in 43008 B passen; Herkunft/Rechtelage unklar |
| **D. Treiber-/OS-seitig** | sofort wirksam, reversibel | `via_lvds_info_table` oder EDID-Override; kein Flash nötig |

Weg **D** ist der einzige, der die Panel-Modi tatsächlich beeinflusst — und er ist
reversibel. Weg **B** ist der einzige, für den die gesamte hier aufgebaute Pipeline
tatsächlich gebraucht wird.

---

## 8. Artefakte

| Datei | Zweck | Status |
| --- | --- | --- |
| `scripts/e5010_lzhuf_encode.py` | Phoenix-LZHUF-Encoder | verifiziert, round-trip byte-exakt |
| `scripts/e5010_vga_repack.py` | Ende-zu-Ende-Repack-Beweis | `identical=True` |
| `scripts/e5010_vga_cfg.py` | 16-Bit-Kontrollfluss-Index | 442 Routinen ab `0xC009E` |
| `scripts/e5010_census.py` | Modul-Zensus | 23/28 dekodierbar |
| `rea/src/firmware/PhoenixLzh.ts` | verifizierter Decoder (ausgelagert) | sha256-Test |
| `rea/src/firmware/PhoenixBios.ts` | Container, Option-ROM, ACPI | 12/12 Tests |
| `rea/tests/fixtures/firmware/e5010/` | Referenzpaar mit Herkunft | 6370 → 16252 B |
| `images/e5010/e5010_vga_bios_62k5.bin` | GPU-Firmware, entpackt | sha256 `242c0041…` |
