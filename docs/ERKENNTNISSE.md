# Erkenntnisse aus dem ersten Bench-Lauf

Quelle: Pool of Radiance (DOS v1.3, Turbo Pascal 6.0), öffentliches Matching-Projekt mit eigenem Agenten-Gerüst;
drei Overlays (41 Routinen, 24.267 B) auf Platzhalter zurückgesetzt, Namen und Signaturen vorgegeben („leichter
Modus“). Zwei Worker mit Qwen4-35B-A3B lokal über opencode, 05.12. 20:34 bis 06.12. ~11:00.

## Zahlen

| | Wert |
|---|---|
| Ergebnis | 9/41 Routinen, 3.460 B (14,3 %) |
| Größte gelöste Routine | 2.319 B (mit verschachtelter Unterroutine) |
| Abgeschlossene Sitzungen (alter Lauf) | 22, davon 18 am Zeitlimit (60/90 min) |
| Treffer vor dem Commit verworfen | 3 (Zeitlimit zwischen MATCH und Commit) |
| Retries „keine Antwort“ vom Modellserver | 21 |
| Nach Umstellung auf 120 min | CureWounds (vorher verworfen) in 78 min gematcht und gesichert |

## Was daraus für dieses Setup folgt

| Beobachtung | Folge im Design |
|---|---|
| Treffer gingen verloren, weil erst nach dem Lesbarkeitsschritt committet wurde | Aufseher prüft nach jeder Sitzung selbst (auch nach Abbruch) und sichert jeden Treffer (`core/supervisor.py`) |
| Ein Abbruch durch das Zeitlimit kostete einen von zwei Versuchen | Versuche tragen eine Ursache; nur `model` zählt gegen das Limit (`core/attempts.py`) |
| 60 min reichten für eine Routine von 150 bis 400 B nicht | Budget je Stufe, Standard für lokale Modelle 120 min, aus Messungen nachstellen |
| `BATCH=2` kam nie zur zweiten Routine | genau eine Aufgabe pro Sitzung |
| Gesamtprüfung (byte-gleicher Neubau des ganzen Programms) kann mit Platzhaltern nie grün werden, also kein Merge | Prüfstufen je Aufgabe und je Einheit; die Gesamtprüfung ist ein Meilenstein, kein Tor |
| Übergabe sperrte die Einheit, Neustart nur über abgelehnte Übergabe | keine Übergabe-Sperren: Arbeitsstand gehört dem Projekt, nicht dem Agenten |
| Neustart nummerierte Logs neu, alte wurden überschrieben/angehängt | Versuchs-IDs mit Zeitstempel, ein Verzeichnis je Versuch, nie überschreiben |
| Jede Sitzung las ~37 KB Regeln | Auftrag enthält das Arbeitspaket; Regeln knapp und stufengerecht |
| Prüfer gibt exaktes Ja/Nein | kleines lokales Modell kann autonom arbeiten; das ist die Voraussetzung jeder Variante |

## Vergleich mit der früheren verhaltensgleichen Rekonstruktion (Atari ST)

Ein kleines Strategiespiel (GEMDOS/XBIOS/Line-A) wurde im September 2026 mit einem Frontier-Modell im Dialog als C
rekonstruiert: rund 170 Funktionen in zwei Tagen, Differenztest im Unicorn-68000-Emulator (93.823 Fälle, 100 %
Befehlsabdeckung, 0 Abweichungen). Compiler unbekannt und egal. Daraus für die Variante `behavior`:

- Der Prüfer ist ein Funktionsaufruf im Emulator mit erzeugten Eingaben, verglichen mit der Nachbildung.
- Abdeckung gehört zum Urteil: „0 Abweichungen“ ohne Abdeckung ist kein Beweis.
- Für Bit- und Byte-Routinen erst Spuren aus dem Emulator ziehen (Speicher-Schreib-Hook), dann übertragen.
