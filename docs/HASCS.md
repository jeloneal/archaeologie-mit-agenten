# HASCS (Hack-And-Slay-Construction-Set)

Recherche vom 06.12.2026 (Binäranalyse der PD-Disketten und Web-Recherche) als Hintergrund zum ersten Projekt, an
dem dieses Setup erprobt wurde. Der Stand ist der vom Beginn der Arbeit: Offene Punkte unten wurden später geklärt.
Am 08.12.2026 war HASCS.PRG vollständig und byte-gleich aus rekonstruiertem Modula-2-Quelltext übersetzt. Der
rekonstruierte Quelltext und die Projektdateien sind nicht Teil dieses Repos.

## Was es ist
- Deutsches Spielkonstruktionsset für den Atari ST: „Hascs – The Game Creator“
  (1991), später „Hascs II“ (Professional-Version; ST-Magazin 09/1991).
- Autor: **Alexander Kirchner** (Credit im Binary: „hascs von A. Kirchner“,
  Dank an „stefan, steffi, maic“). Derselbe auch für MARS 1.21 (1993, Core-War-Klon).
- Kommerziell: Computer-Service Köhler, Stuttgart, DM 59 (Test: ST-Computer 06/1991).
- PD-Vertrieb: **GFA Club 182** und **XE 306** (downloads.atari-home.de),
  AtariUpToDate-Eintrag 1390 („Version 3“, Programmer: Alexander Kirchner).
- PD-Fassung = Runtime-„Grundgerüst“ + Spiels „Allein in Eritra“ (HASCS.DOC).
  Der Editor ist ein eigenes Programm (HASCS-Tools-Eintrag nennt HASCSEDI.PRG;
  HASCSconfig 2 von Stefan Neher erzeugt Konfigs für „HASCS-II-EWS“).
- AtariUpToDate-Kategorie „Rollenspiel - HASCS“: 27 Spiele damit gebaut.

## Quellcode und Compiler (Binärbeleg)
- Sprache: **Modula-2**. Beleg in HASCS.PRG (63918 Bytes, beide PD-Disketten):
  - `Modula-2/ST (c) Copyright Modula 2 Software Ltd. 1985,1986,1987.`
  - `(c) Copyright TDI Software Inc. 1985,1986,1987.`
  - `The team : Chris Hall, Paul Curtis, and Phil Camp .`
  - `[3][Modula-2 Run Time Error : ...]` → Runtime-Library mitgeliefert.
- **Compiler: Modula-2/ST** für den Atari ST:
  - Modula 2 Software Ltd. (UK; Phil Camp, Chris Hall, Paul Curtis),
    Lizenzen/Distribution u. a. an TDI Software Inc. (USA, Dallas TX) und
    G Knupe GmbH (DE), Micro Application (FR).
  - Bekannte Versionen: v2.00B (STart v1n3 „Shoestring“, TDI Software Inc.,
    Winter 1986/87), 3.00a, Release 3.01a.
  - Zeitgenössische Alternative: Megamax Modula-2 (nicht in den USA);
    ST-Standard war ansonsten Alcyon C (langsam). Quelle: goto10retro.com,
    „Modula-2 on the Atari ST“ (Paul Lefebvre, 2024).

## Welche Compiler-Fassung passt
- **Modula-2/ST 3.00a** ist die Fassung, mit der HASCS übersetzt wurde. **3.01a passt nicht**, obwohl das Banner im
  Programm wortgleich ist. Belege (06.12.2026):
  - `GEMX` Prozedur 33 und 47 (Laufzeitkern) sind in HASCS byte-gleich mit 3.00a, mit 3.01a nicht. Das gilt für alle
    10 geprüften HASCS-Programme (I bis III). `Strings` findet sich nur mit 3.00a.
  - Drei Spielprozeduren (F011F4, F0121E, F01314) kommen mit Standardoptionen byte-gleich aus dem Compiler.
  - Der Linker bindet HASCS.PRG byte-gleich, wenn die Linker-Option OPTIMISE gesetzt ist (07.12.2026).
- Von v2.00B ist die Existenz belegt (STart v1n3, Artikel „Shoestring Development“), ein Abzug war in öffentlichen
  Archiven nicht zu finden.
- Der Compiler ist kommerzielle Software (Modula 2 Software Ltd., TDI Software) und liegt diesem Repo nicht bei. Wer die
  Rekonstruktion nachvollziehen will, braucht eine eigene Kopie von Modula-2/ST 3.00a.

## Das Programm
- Binary: klassischer Atari-ST-TOS-.PRG (68000, contiguous;
  file: txt=61200, dat=0, bss=111624).
- **Vorlage ist XE 306.** Die drei Abzüge von HASCS.PRG (63918 B) unterscheiden sich nur an zwei Stellen (Datei-Offset):
  0x1500: XE 306 und GFA 182 `FF`, ST-Computer PD 203 `1F` (beschädigter Rücksprung, bekannter FF→1F-Schaden dieser Serie);
  0xDD10: XE 306 und PD 203 `42` (CLR.W), GFA 182 `5E` (ADDQ.W #7, vermutlich beschädigt).

## Quellcode-Verfügbarkeit
- HASCS-Quelltext: **nicht aufgefunden** (weder auf den PD-Disketten noch im Web).

## Datenformate (von den PD-Disketten, Stand GFA Club 182)
- `HASCS.DIA/DIALOG.001…019` – Dialog-Dateien (laut Test ggf. verschlüsselbar).
- `HASCS.MAP/MAP.001…014` – Level-Karten, je 14100 Bytes.
- `HASCS.INS/TEXT.000…999` – Monster-/Text-Dateien (126–2993 Bytes).
- `HASCS.PLA/_.PLA` bzw. `PLA.PLA` – 576 Bytes.
- `HASCS.SPR` –Sprites (16×16), `HASCS.DAT` – 9400 Bytes Parameter.
- Level: max. 100×100 Felder, 999 Levels je Adventure (ST-Computer 06/1991).

## Für archaeologie relevant
- „matching“-Variante mit Modula-2/ST 3.00a in Hatari: ein Übersetzungslauf dauert unter einer Sekunde.
- Die PD-.st-Images sind **FAT12**-Disketten (720 KiB, BPB: 512 B/Sektor,
  2 Sektoren/Cluster, 112 Root-Einträge, 1440 Sektoren, Geometrie 5×9×32) –
  Übertragungs-Disketten, kein TOS-Dateisystem.

## Quellen
- images.atari-home.de: `Public_Domain/Serie_GFA-Club/GFA Club 182 (19xx)(GFA Club).st`,
  `Public_Domain/Serie_XEST/XEST 306 (19xx)(XEST).st`
- atariuptodate.de: `/de/1390/hascs`, `/de/4346/hascs-tools`, `/de/4347/hascsconfig-2`,
  `/de/authors/alexander-kirchner-1257`, Kategorie `/de/categories/rpg-hascs`
- stcarchiv.de: ST-Computer 06/1991 `/st-computer/1991/06/hascs`,
  ST-Magazin 02/1991 `/st-magazin/1991/02/hascs`
- atarimania.com: `atari-st-utilities-modula-2-st-28306` (Modula-2/ST, TDI Software 1987)
- goto10retro.com `/p/modula-2-on-the-atari-st`; atarimagazines.com: STart v1n3
  „Shoestring“, v5n1 „pascal and modula-2 for the st“, Byte 03/1986 (TDI-Adresse)
