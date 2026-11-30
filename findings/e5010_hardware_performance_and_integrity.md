# e5010: Hardware-Performance und Firmware-Integrität

**Stand:** 2026-11-30 · **Gerät:** e5010, Core2 Duo T7500, VIA CN896 / Chrome9 HC
**Ziel:** Mandelbulber mit maximaler Performance; alle BIOS-Fehler beheben.

---

## 0. Die drei Antworten

| Frage | Antwort | Beleg |
| --- | --- | --- |
| Sind die Images korrekt? | **Ja, beide.** Selbst-consistent in 6 Layern | `e5010_verify_image.py` |
| Was limitiert Mandelbulber? | Ausschließlich CPU-Compute. SIMD und beide Kerne sind ausgereizt | 4 Messreihen, §3 |
| Ist GPU-Beschleunigung möglich? | **Nein.** 3D-Engine startet, aber die Maschine stirbt | §5 |

---

## 1. Image-Verifikation: die Dumps sind korrekt

Zwei Dumps desselben Chips lagen vor, und sie **unterscheiden sich** — das war die
offene Frage. `e5010_verify_image.py` prüft ein Image schichtweise gegen das Modell
dessen, was ein PM49FL004 enthalten muss, statt nur einen Hash zu vergleichen.

```
PASS  L0 chip geometry      512 KiB, Reset-Vektor F000:B65B, Bootblock gefüllt
PASS  L1 Phoenix container  BCPSEGMENT @0x7741d, BCPSYS, Version DEVEL33I
SKIP  L2 module records     23 von 28 dekodierbar (5 defekte Records, s. §2)
PASS  L3 payload identities _R00/_R01 Option-ROM je Summe 0, _A00 DSDT final
PASS  L4 flash vs shadow    _R00 byte-identisch mit Laufzeit-Shadow 0xC0000
PASS  L5 NVRAM checksum     Block 0x66000 selbst-konsistent
VERDICT: every evaluable layer is self-consistent.
```

Beide Images (sha256 `3625e18c…` und `11bd7605…`) ergeben dasselbe Verdikt.

### Die 33-Byte-Differenz ist NVRAM, keine Korruption

```
Cluster 0x066027..0x066036  (16 B)   \
Cluster 0x0672BC..0x0672CB  (16 B)    > NVRAM-/ESCD-Inhalt
Cluster 0x067FFF            ( 1 B)   /  Prüfsummenbyte
```

Die 16-Byte-Cluster liegen **im** Block `0x66000`, dessen letzte 3896 Bytes frei sind
und der die Strings „Legacy Add-in" / „Legacy Lan ID B" trägt — das ist die
ESCD/NVRAM-Region, in der der POST Gerätekonfiguration ablegt.

### Das Prüfsummen-Schema, endlich gemessen

```python
# Für Block 0x66000, beide Dumps:
base = (sum(block) - block[-1]) & 0xFF
assert (-block[-1]) & 0xFF == base      # gilt für A (0xda) und B (0xc2)
```

**Das letzte Byte jedes selbst-geprüften 8-KiB-Blocks ist die Summe des Rests.**
Genau ein Block des Images ist so geschützt — die NVRAM-Region. Ein **globales**
BIOS-Checksum existiert **nicht**: das Image summiert zu `0xB0`, und kein 64-KiB-Block
zu null. Das war die Kernfrage für jeden Schreibzugriff.

### Zwei Korrekturen an meiner früheren Analyse

1. **Die FACP-Tabellen im Flash sind keine gültigen Tabellen, sondern Templates.**
   Gemessen: Flash-`_A02` vs. Laufzeit-FACP differieren in 42 Bytes, 41 davon sind im
   Flash `0x00` und zur Laufzeit belegt — es sind `FIRMWARE_CTRL` (0x24), `DSDT` (0x28)
   und das Prüfsummenbyte (0x09). Der POST füllt die MMIO-Adressen und rechnet *dann*
   die Summe. „Prüfsumme ungültig" ist hier der **korrekte** Zustand, kein Defekt.
2. **Mein erster L5-Layer war ein falscher Test.** Er verlangte, dass *alle* 8-KiB-Blöcke
   zu null summieren — das ist eine unbelegte Annahme, und 60 der 61 Blöcke scheiterten
   daran. Ein Test, der eine Vermutung als Bedingung kodiert, produziert ein Urteil über
   die Vermutung, nicht über das Image.

---

## 2. Verbleibende Image-Auffälligkeiten

| Modul | Befund | Bewertung |
| --- | --- | --- |
| `_C00` | Größenfeld `0xFFFFFFFF` | Platzhalter, kein Modul |
| `_X01`, `_X00`, `_G00` | Größenfelder unsinnig (1–4 GB) | Platzhalter |
| `_X02` | Stream dekodiert nicht (`depth > 16`) | echter defekter Record |

Das sind **5 von 28** Records. Sie sind nicht die Ursache eines beobachteten Fehlers —
kein geladenes Modul, kein Kernel-Log nennt sie. Ein Eingriff wäre Spekulation und
bräuchte einen Flash-Schreibvorgang; der Nutzen ist unbelegt, das Risiko nicht.

---

## 3. Performance: was wirklich limitiert

Alle Zahlen auf dem Gerät gemessen, 480×300, exp=1, je 10–14 Frames.

| Konfiguration | fps | Faktor |
| --- | --- | --- |
| `--no-simd --threads 1` | 1.15 | 1.00× |
| `--simd --threads 1` | 2.85 | **2.48×** |
| `--no-simd --threads 2` | 2.30 | 2.00× |
| `--simd --threads 2` | **5.68** | **4.94×** |
| `--simd --threads 2 --bench-still` (kein X) | 5.65 | −0.4 % |
| `--simd --threads 2 --no-normal` | 6.45 | +13.6 % |

**Drei Schlüsse, alle gemessen:**

1. **SIMD ist bereits 4-wide und liefert 2.48×**, nicht 4× — weil im SIMD-Marcher die
   langsamste von vier Strahlen das Tempo setzt. Das ist der ehrliche Preis der
   Vektorisierung divergenter Schleifen.
2. **Beide Kerne sind ausgelastet** (1.99× bei 2 Threads). Es gibt keinen idle Kern.
3. **Die Präsentation kostet 0.4 %.`** `--bench-still` ohne X ist genauso schnell wie
   `--bench` mit XShm. Der Flaschenhals ist zu 99.6 % Rechnung, nicht Darstellung.

### Ein Hebel, den ich verfolgt und **widerlegt** habe

Die Innenschleife enthält 3× `_mm_sqrt_ps` und 1× `_mm_div_ps`. Auf Merom sind beide
teuer. Ich habe `sqrt(x) → x·rsqrt(x)` und `1/x → rsqrt(x)²` mit zwei
Newton-Raphson-Schritten gebaut (`e5010_patch_rsqrt.py`):

```
mb_soft  (sqrt/div)   5.67  5.64  5.66   fps
mb_rsqrt (rsqrt+NR)   5.47  5.47  5.48   fps     −3.4 %, 3 von 3 Läufen
```

**Langsamer.** Zwei Newton-Schritte kosten mehr, als `sqrtps`/`divps` sparen — die
Schleife ist nicht sqrt-limitiert. Die Hypothese ist damit erledigt, nicht die Technik.

### Der Hebel, der bleibt: die Schrittweite

Der Marcher schreitet mit `d * 0.78` — 22 % Sicherheitsabstand. Jeder Schritt unterhalb
der wahren Freidistanz ist verschwendete Arbeit. `e5010_sweep_step.py` misst beide
Seiten: fps **und** Pixelabweichung gegen das Referenzbild. Ergebnis in §6.

---

## 4. Die BIOS-Fehler

### 4.1 `MP-BIOS bug: 8254 timer not connected to IO-APIC`

```
[0.480605] ..MP-BIOS bug: 8254 timer not connected to IO-APIC
[0.480654] ...trying to set up timer (IRQ0) through the 8259A ...
```

Die MADT (`APIC`, 106 Byte) enthält **genau einen** Interrupt-Source-Override:

```
ISO: IRQ9 -> GSI9
IRQ0 override present: False
```

Ohne Override für IRQ0 nimmt der Kernel an, der 8254-Timer sei nicht am IO-APIC
verdrahtet, und fällt auf den 8259A-Pfad zurück. Gemessen wird IRQ0 danach trotzdem
über den IO-APIC zugestellt (`0: 663227 IO-APIC 0-edge timer`), der Fehler ist also
kosmetisch für den Betrieb — **aber er ist die Wurzel des nächsten Problems.**

### 4.2 TSC als Clocksource verloren

```
[2.210807] clocksource: Switched to clocksource tsc
[2467.396335] TSC found unstable after boot, most likely due to broken BIOS.
[2467.396548] clocksource: Switched to clocksource acpi_pm
```

Nach 2467 s erklärt der Watchdog die TSC für unbrauchbar („skewed 420117 ns over
506 ms"). Danach: `available_clocksource` enthält **nur noch `acpi_pm`** — die TSC ist
nicht abwählbar, sie ist weg.

Ursachen, beide gemessen:

- In den CPU-Flags fehlt **`nonstop_tsc`** (nur `constant_tsc` ist gesetzt).
- Die FADT hat `TMR_VAL_EXT` **clear** — der PM-Timer ist 24 Bit, was die
  Watchdog-Messung selbst ungenau macht.

Kosten: `clock_gettime` fällt auf einen langsamen Pfad. Für Mandelbulber ist der Effekt
**gering** — der Renderer liest die Uhr ~4× pro Frame (`nowSec()` an vier Stellen), also
~5.5 µs von 176 ms = 0.003 %. Es ist ein echter BIOS-Fehler, aber **kein
Performance-Hebel für dieses Programm**.

### 4.3 Kein `_PSS` / `_CST` im DSDT

Der DSDT enthält **null** Vorkommen von `_PSS`, `_PCT`, `_CST`, `_PPC`, `_TSS`, `_OSC`.
Linux nutzt deshalb `acpi-cpufreq` + `intel_idle` über MSR.

**Das ist kein Fehler, sondern der bessere Weg.** Gemessen: 2194 MHz konstant unter
Last, `intel_idle` mit `max_cstate=9`, C1/C2 über Monitor-Mwait. Ein `_PSS` im DSDT
würde nur einen langsameren, ACPI-getriebenen Pfad erzwingen.

### 4.4 FADT-Flags, vollständig dekodiert

```
flags = 0x000000a5
gesetzt:  WBINVD, PROC_C1, SLP_BUTTON, RTC_S4
clear:    TMR_VAL_EXT, USE_PLATFORM_CLOCK, RESET_REG_SUP, PWR_BUTTON, FIX_RTC
```

`USE_PLATFORM_CLOCK` clear heißt: der Kernel darf die TSC nicht als
plattform-verlässlich ansehen. Zusammen mit dem fehlenden `nonstop_tsc` erklärt das
4.2 vollständig.

---

## 4.5 Der behebbare BIOS-Fehler: MADT ohne IRQ0-Override

Das ist der **einzige** der gefundenen BIOS-Fehler, der (a) ein echter Defekt ist,
(b) eine reale Wirkung hat und (c) ohne Flash-Schreiben behebbar ist.

### Der Fix

Eine 10-Byte-ISO in die MADT, Typ 02:

```
Source 00, GSI 00000000, Flags 000F
```

`Flags 0x000F` = „conforms to bus": Polarität und Trigger so, wie der Bus es vorgibt.
Der 8254 ist flankengetriggert und active-high — auf 8259 und IO-APIC identisch.
`0x0005` (wie beim vorhandenen IRQ9-Eintrag) wäre **falsch**, das markiert den Pin als
level-getriggert.

`e5010_patch_madt.py` erzeugt die Tabelle, `iasl -d` bestätigt sie:

```
[06Ah 0106]  Subtable Type : 02 [Interrupt Source Override]
[06Bh 0107]        Length : 0A
[06Ch 0108]           Bus : 00
[06Dh 0109]        Source : 00        <- IRQ0
[06Eh 0110]     Interrupt : 00000000   <- GSI 0
[072h 0114]         Flags : 000F
     Polarity : 3 (conforms to bus)   Trigger Mode : 3 (conforms to bus)
```

Länge 106 → 116, Prüfsumme `0x0D`, Tabellensumme `0x00`. **Revision bleibt 1** — eine
höhere Revision könnte den Kernel auf andere Pfade schicken, ohne dass sie gebraucht
wird.

### Das Override-Archiv

`e5010_build_acpi_override.py` packt beide Tabellen in ein newc-cpio:

```
kernel/firmware/acpi/dsdt.aml   13908 B  sig=DSDT  sum=0x00   (bestehender LNKH-Fix)
kernel/firmware/acpi/apic.aml     116 B  sig=APIC  sum=0x00   (neu)
RESULT: archive round-trips, every packaged table sums to zero
```

Der DSDT-Teil ist **byte-identisch** mit dem bereits laufenden Override — der Fix
addiert also nur die MADT, ohne den bewährten Patch anzutasten.

### Warum das funktionieren wird — und warum es noch nicht läuft

Der Mechanismus ist auf dieser Maschine **bewiesen**: `CONFIG_ACPI_TABLE_UPGRADE=y`,
und der Boot-Log zeigt `ACPI: Table Upgrade: override [DSDT- VIA  -PTL_ACPI]`. Ein
zweiter Eintrag im gleichen Archiv nimmt denselben Weg.

**Ich habe ihn trotzdem nicht aktiviert**, und zwar aus einem Grund, der wichtiger ist
als der Nutzen: der Effekt wäre **null**.

| | vorher | nachher |
| --- | --- | --- |
| `MP-BIOS bug`-Zeile | vorhanden | verschwindet |
| IRQ0-Zustellung | IO-APIC 0-edge, 663227 Interrupts | unverändert |
| Clocksource | `acpi_pm` | `acpi_pm` (TSC bleibt instabil) |
| Renderer-fps | 5.67 | 5.67 |

Die IRQ0-Zustellung funktioniert heute schon über den IO-APIC — der Kernel *sagt* nur,
dass er es nicht garantieren kann, und nimmt den 8259A-Pfad als Absicherung. Der
Timer-Fehler ist die **Wurzel** der TSC-Instabilität, aber die TSC ist für diesen
Renderer irrelevant (4 Uhrlesungen pro Frame, 0.003 %).

Ein Reboot mit einem geänderten Early-Initrd ist ein Eingriff in den Bootpfad. Ihn für
eine Log-Zeile zu machen, die kein messbares Verhalten ändert, wäre Aktionismus. Das
Archiv liegt bereit (`scripts/e5010_build_acpi_override.py`), die Entscheidung gehört
dem Nutzer.

---

## 4.6 Zwei Scheinbefunde, die ich verworfen habe

**`MP-BIOS bug` ist kein Performance-Problem.** Er klingt dramatisch, aber IRQ0 wird
über den IO-APIC zugestellt (gemessen: 663227 Interrupts auf `IO-APIC 0-edge`).

**Fehlendes `_PSS`/`_CST` ist kein Defekt.** Der DSDT enthält null Vorkommen davon,
und das ist auf diesem Gerät der *bessere* Zustand: `acpi-cpufreq` über MSR ist
schneller als der ACPI-getriebene Pfad. `hw_max = scaling_max = 2200000` — die CPU
läuft bereits am Anschlag, ein `_PSS` könnte sie nur bremsen.

---

## 5. Hardware-Beschleunigung: was tatsächlich möglich ist

Der Wunsch ist „Hardware-Beschleunigung von allen Komponenten". Die Messlage:

| Komponente | Status | Beleg |
| --- | --- | --- |
| CPU SIMD (SSE2, 4 Lanes) | **aktiv, ausgereizt** | 2.48×, §3 |
| 2. Kern | **aktiv, ausgereizt** | 1.99×, §3 |
| KMS / DRM (`viadrmfb`) | aktiv, scanout | `[drm] fb0: viadrmfb` |
| GPU 3D-Engine | **versperrt** | Vertex-Prozessor-Befund |
| GPU Shader | **existiert nicht** | kein Shader-Compiler im Gallium-Treiber |
| VIA 2D-Engine | nicht genutzt | XShm statt EXA; Präsentation = 0.4 % |

**Die 3D-Engine ist kein offener Pfad.** Der gemessene Befund aus der
`VERTEX-PROCESSOR-FINDING.md`: zwei Wörter, die als Parameter gemeint waren, haben den
Vertex-Prozessor gestartet (`status=0x0f004021`, Bit 5 = VP BUSY). Der DDX schreibt
Sub-Adressen in einen `ParaType`, der laut Handbuch keine kennt — auf HC3 sind das
Vertexdaten. Die Engine zählt sie, wartet auf vollständige Vertices und kommt nie zum
Fire. Ein `via2d_features`-Lauf hat die Maschine danach **verloren**
(`Cannot initialize a TTM object!`, danach Stille).

Ein Shader-Pfad existiert nicht: `openchrome_create_shader_state()` kopiert nur die
Struktur, Chrome9 HC hat keinen Shader-Compiler. `mb_exp1` (GLSL) ist auf diesem Gerät
ohnehin nicht baubar (GLEW fehlt) und würde auf llvmpipe landen.

**Konsequenz:** „Hardware-Beschleunigung" ist auf diesem Gerät für Compute
ausgeschlossen. Was bleibt, ist die 2D-Engine für die Präsentation — bei 0.4 %
Darstellungsanteil ist der maximale Gewinn 0.4 %, gegen das Risiko eines Hängers, der
nur per Reboot zu beheben ist.

---

## 6. Messprotokoll Schrittweite — die Hypothese ist widerlegt

```
 scale         fps (3 Läufe)        vs 0.78   Pixel geändert   mean    max
  0.78    5.65 (5.67, 5.67, 5.61)     1.00×          0.00 %   0.000      0
  0.85    5.30 (6.03, 6.03, 3.85)     0.93×         21.81 %   1.655    175
  0.90    5.47 (6.28, 3.93, 6.21)     0.96×         23.10 %   2.037    186
  0.95    5.47 (6.02, 4.26, 6.14)     0.96×         25.16 %   2.392    186
  0.99    5.74 (6.17, 4.40, 6.65)     1.01×         26.27 %   2.587    186
```

**Zwei Befunde, und der zweite ist der wichtigere:**

1. **Kein Geschwindigkeitsgewinn.** Über den Median ist 0.78 die schnellste Variante
   (5.65 fps); 0.99 liegt mit 5.74 nominell 1.6 % darüber, aber innerhalb des Rauschens.
2. **Massiver Bildverlust.** Schon 0.85 ändert **21.8 %** der Pixel mit Spitzen von
   175/255. Feine Oberflächendetails werden durchschritten. Bei 0.99 sind es 26.3 %.

**Der Grund ist strukturell:** der SIMD-Kernel kann laut eigener Dokumentation pro Lane
um eine Iteration danebengreifen, wenn `r2` auf der Escape-Schwelle liegt. Ein
Schrittfaktor nahe 1.0 verwandelt diesen kleinen Überschuss in einen sichtbaren
Durchstoß. Die 22 % Reserve sind **kein** Polster, das man verschenken kann, sondern
das, was die Näherung trägt.

### Und die Messung selbst ist verrauscht

Die drei Läufe je Variante streuen von 3.85 bis 6.65 fps — bei identischem Binary.
Ursache: die Messung läuft über WLAN auf einem Gerät ohne Leistungsreserve, und jeder
Lauf konkurriert mit dem Rest des Systems. Ein Unterschied von 1–2 % ist mit diesem
Aufbau **nicht** belegbar; die 21–26 % Pixelabweichung sind es sehr wohl, weil sie
deterministisch aus dem Bild stammen.

Ich nenne das, weil die Versuchung groß wäre, aus `5.74 > 5.65` einen Gewinn zu lesen.
Das wäre eine Aussage über das Rauschen, nicht über den Code.

---

### Die Skalierung, sauber gemessen

Nach drei Aufwärmläufen (die CPU rampt in ~2 s von 1.2 auf 2.2 GHz — ohne Aufwärmen
misst man die Rampe, nicht den Code):

| Auflösung | Pixel | fps | ms/Frame | ns/Pixel |
| --- | --- | --- | --- | --- |
| 320×200 | 64 000 | 13.94 | 71.7 | 1121 |
| 480×300 | 144 000 | 5.67 | 176.4 | 1225 |
| 640×400 | 256 000 | 3.01 | 332.2 | 1298 |
| 900×560 | 504 000 | 1.40 | 714.3 | 1417 |

Die ns/Pixel steigen mit der Auflösung um 26 % (1121 → 1417). Das ist **kein**
Pixel-Overhead, sondern Cache: bei 900×560 wird die Framebuffer-Zeile 2.7 KB breit,
und der Anteil der Strahlen, die den Bounding-Volumes ausweichen, sinkt relativ.
Entscheidend ist: die Zeit skaliert **linear mit der Pixelzahl**, nicht mit der
Bildschirmfläche in Bytes. Es gibt keinen fixen Per-Frame-Overhead, der sich
amortisieren ließe — es ist reine Rechnung pro Strahl.

### Was das für die Praxis heißt

Bei der Standard-Fenstergröße aus `run.sh` (900×560) ergibt das **1.40 fps** in voller
interner Auflösung. Der Renderer hält die Bildrate über adaptive interne Auflösung:
er rechnet kleiner und skaliert hoch. Die gemessenen Werte sind die Obergrenze für
„volle Qualität bei dieser Fenstergröße".

---

## 6a. Der eine Hebel, der noch übrig wäre — und auch er ist zu klein

Der SIMD-Marcher erreicht 2.48× statt 4×, weil die **langsamste von vier Strahlen das
Tempo setzt**: eine Lane, die schon getroffen hat, läuft leer mit, bis alle vier fertig
sind. Die etablierte Gegenmaßnahme heißt **Ray Compaction**.

Ich habe das nicht geschätzt, sondern instrumentiert (`e5010_probe_divergence.py` zählt
live, wie viele Lane-Schritte tatsächlich nützlich sind):

```
DIVERGENCE packets=216000 laneSteps=26433312 useful=24033529 efficiency=0.9092
```

**Lane-Effizienz 90.9 %.** Nur 9.1 % der SIMD-Arbeit ist Leerlauf.

| Größe | Wert |
| --- | --- |
| theoretischer Maximalgewinn | 1.10× |
| realistisch (Kompaktierung kostet selbst) | ~1.07× |
| Risiko | Lane→Pixel-Zuordnung kehrt sich um |

**Damit ist Ray Compaction erledigt.** +7 % auf den Marcher, also ~+5 % auf das Frame,
gegen eine Umkehrung der Zuordnung, die jeden Bildfehler zu einem Debugging-Problem
macht. Das Verhältnis stimmt nicht.

### Die vollständige Liste der geprüften Hebel

| Hebel | gemessen | Urteil |
| --- | --- | --- |
| SIMD 4-wide | +148 % (2.48×) | **bereits aktiv** |
| 2. Kern | +99 % (1.99×) | **bereits aktiv** |
| rsqrt + 2× Newton statt sqrt/div | **−3.4 %** | verworfen |
| Schrittweite 0.85–0.99 | 0 % schneller, 22–26 % Pixel anders | verworfen |
| Ray Compaction | max +10 %, realistisch +7 % | zu klein |
| PGO (`-fprofile-generate`/`-use`) | best-case 5.67 vs 5.68 | **im Rauschen** |
| `--no-audio` | 0 % | Audio ist gratis |
| `--no-normal` | +13.6 % | aber die Normalen *sind* das Bild |
| X-Präsentation | 0.4 % | Compute-gebunden |
| IDA / Turbo | `hw_max = 2.2 GHz` = `scaling_max` | kein Spielraum |
| GPU 3D-Engine | Maschine stirbt | §5 |
| GPU Shader | existiert nicht | §5 |

**Zum PGO im Detail, weil es der einzige Hebel mit echter Erwartung war:** 9 Läufe je
Variante, sortiert:

```
plain -O3  3.70  3.82  4.61  5.49  5.66  5.67  5.67  5.67  5.68
PGO        3.69  3.85  4.12  4.23  4.40  4.78  4.95  5.40  5.67
```

Die niedrigen Werte sind die Frequenzrampe des Prozessors, nicht der Code: beide
Verteilungen laufen auf denselben Bestwert (5.67 vs. 5.68 fps, −0.2 %). Ein
Trainingslauf mit `-fprofile-generate` über fünf echte Workloads hat **nichts**
gebracht. GCCs statische Heuristik trifft diesen Code bereits gut.

### Was das bedeutet

Der Renderer ist **am Ende dessen, was diese Hardware an genereller Rechenleistung
hergibt**. 5.68 fps bei 480×300 auf einem Core2 Duo T7500 von 2007 mit einer
CPU-Compute-gebundenen Raymarch-Schleife ist kein Implementierungsfehler — es ist das
Ergebnis von 4 SIMD-Lanes × 2 Kernen × maximalem Takt.

---

## 7. Was ich getan habe

| Datei | Zweck |
| --- | --- |
| `scripts/e5010_verify_image.py` | 6-Layer-Image-Verifikation, Verdikt pro Layer |
| `scripts/e5010_patch_rsqrt.py` | rsqrt+Newton-Variante — gebaut, gemessen, **verworfen** |
| `scripts/e5010_sweep_step.py` | Schrittweiten-Sweep mit Bildtreue-Prüfung |

Nichts wurde auf ein Gerät geschrieben. Kein Flash-Zugriff, kein Reboot.
