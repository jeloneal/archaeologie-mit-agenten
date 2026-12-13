# Architektur

## Begriffe

| Begriff | Bedeutung |
|---|---|
| **Projekt** | ein zu rekonstruierendes Programm, beschrieben in `projekte/<name>/projekt.toml` |
| **Aufgabe** (`Task`) | eine Routine/Funktion mit Adresse, Größe, Einheit, Status |
| **Versuch** (`Attempt`) | eine Agentensitzung an genau einer Aufgabe, mit Stufe, Dauer, Kosten, Urteil und Ursache |
| **Prüfer** (`Verifier`) | sagt für eine Aufgabe `match` / `differ` / `error`, deterministisch, ohne Modell |
| **Stufe** (`Tier`) | `local` (eigenes Modell), `frontier` (API-Modell mit Kostendeckel), `human` |
| **Aufseher** (`Supervisor`) | Python, kein Modell: wählt Aufgaben, startet Sitzungen, prüft, sichert, zählt |
| **Adapter** | plattform- und variantenspezifisch: Arbeitspaket, Prüfer, Sichern |

## Ablauf je Versuch

```
Aufseher: nächste Aufgabe wählen (Status offen, Versuche je Stufe nicht erschöpft)
   → Arbeitspaket vom Adapter (Disassembly, Rahmen, Aufrufer, Globale, Erkenntnisse)
   → Sitzung über das Harness starten (eine Aufgabe, Budget der Stufe)
   → Sitzung endet: fertig, abgebrochen (Budget), Infrastrukturfehler
   → Aufseher prüft SELBST mit dem Prüfer, egal wie die Sitzung endete
       match  → sichern (Commit), Aufgabe `matched`; Lesbarkeit als eigene Folgeaufgabe
       differ → Entwurf archivieren, Versuch mit Ursache `model` (bzw. `budget`, s. u.)
       error  → Versuch mit Ursache `infra`, zählt nicht
   → Versuch protokollieren (Dauer, Tokens, Kosten, Urteil, Ursache)
```

## Ursachen und Zählung

| Ursache | Beispiel | zählt gegen das Versuchslimit |
|---|---|---|
| `model` | Sitzung beendet, Prüfer sagt `differ` | ja |
| `budget` | Zeitlimit, Prüfer sagt `differ` | einstellbar (`budget_counts`), Standard nein, aber höchstens N-mal je Aufgabe |
| `infra` | Modellserver nicht erreichbar, Werkzeug kaputt, Prüfer `error` | nein |
| `operator` | vom Menschen abgebrochen | nein |

## Stufen und Eskalation

Eine Aufgabe beginnt in der günstigsten Stufe. Hat sie dort `max_attempts` zählende Versuche verbraucht, steigt sie
eine Stufe auf. Die nächste Stufe bekommt die Geschichte der gescheiterten Versuche (Entwürfe, Prüferausgaben).
Jede Stufe hat ein Budget je Versuch (Zeit, bei `frontier` zusätzlich Kosten), einen Tagesdeckel (Kosten), optional ein
Zeitfenster und eine Höchstzahl je 24 h. Meldet das Harness ein Limit (z. B. Abo-Kontingent), pausiert die Stufe bis zum
Reset; der Versuch zählt nicht. Die Frontier-Stufe läuft über Claude Code mit dem Abo (`harness/claude_code.py`).
`human` sammelt nur und wartet.

## Varianten

| | `matching` | `behavior` |
|---|---|---|
| Prüfer | Original-Compiler im Emulator, Byte-Vergleich je Routine | Funktion im CPU-Emulator gegen Nachbildung, erzeugte Eingaben, Abdeckung |
| Voraussetzung | Compiler belegt und lauffähig | Emulator mit nachgebildetem Betriebssystem |
| Urteil `match` | Bytes gleich (Relokationen ausgenommen) | 0 Abweichungen bei Abdeckung ≥ Schwelle |

## Adapter (geplant)

| Adapter | Variante | Plattform | Stand |
|---|---|---|---|
| `dos_tp6` | matching | DOS, Turbo Pascal 6.0 | erster Adapter, über das Pool-of-Radiance-Projekt |
| `st_behavior` | behavior | Atari ST (GEMDOS/XBIOS/Line-A, Unicorn) | aus der früheren ST-Rekonstruktion |
| `amiga_hunk` | matching/behavior | Amiga (Hunk, vamos) | später |
