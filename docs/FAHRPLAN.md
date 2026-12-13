# Fahrplan

## M0: Kern (fertig)
- Datenmodell Aufgabe/Versuch/Urteil/Ursache, Stufen mit Budgets, Versuchszählung nach Ursache
- Aufseher-Schleife mit Attrappen für Harness und Prüfer, Tests
- Protokoll je Versuch (JSON-Zeilen, nie überschreiben)

## M1: erster echter Adapter `dos_tp6` (fertig, ohne Modell-Lauf)
- Adapter `adapters/dos_tp6.py`: Aufgaben aus `re/symbols.toml`, Auftrag = knappe Regeln + `make packet` +
  Prüferausgaben früherer Versuche, Prüfer `make match UNIT=` (MATCH nur, wenn die Einheit sonst sauber ist),
  Sichern mit `WRITE=1` + Commit, Archivieren von Entwürfen je Versuch
- Harness `harness/opencode.py`: eigene Prozessgruppe, Zeit- und Kostenbudget, Anbieterfehler = `infra`
- `projekt.toml` steuert Adapter, Stufen und Harnesses; `archaeologie lauf <projekt.toml> [--trocken]`
- Eigener Checkout per `werkzeuge/tp6_checkout.sh` (ohne die Sperren/Übergaben des Projekts)
- Geprüft mit echten Werkzeugen ohne Modell: Treffer → MATCH → Commit; falscher Entwurf → DIFFER → archiviert,
  Stand sauber. Ein Vergleichslauf mit Modellen ist nicht vorgesehen (Nutzerentscheidung 2026-12-06).

## M2: Frontier-Stufe und Kosten (fertig)
- Harness `harness/claude_code.py`: `claude -p` mit dem **Abo-Login** von Claude Code (kein API-Schlüssel, nicht
  `--bare`), Modell Claude Opus 5.5, Effort je Stufe. Zählt gegen die Abo-Limits (5-h- und Wochenfenster).
- Rechte eng: Lesen, Bearbeiten nur in `src/`, `re/`, `tools/re/tp_idioms/`, nur `make packet/match/tpc/learn`;
  `--permission-mode dontAsk --permission-prompts none` (alles andere wird ohne Rückfrage verweigert); kein Commit.
  Zusatz zum Systemprompt: Ablauf aus CLAUDE.md/AGENTS.md des Projekts (Claims, Heartbeats, Übergaben) ignorieren.
- Kosten und Tokens aus `--output-format json` (`total_cost_usd` = Schätzung zum Listenpreis), Deckel je Sitzung
  `--max-budget-usd`, Tagesdeckel über das Protokoll.
- Abo-Limit erreicht → Ursache `infra` (zählt nicht) und Pause der Stufe bis zur gemeldeten Reset-Zeit; die Pause
  steht im Protokoll und überlebt einen Neustart.
- Stufen-Regeln: `fenster` (z. B. nachts 23-07 Uhr) und `max_per_24h`. Lokale Aufgaben laufen weiter, während die
  Frontier-Stufe wartet.
- Rauchtest 2026-12-06: Bearbeiten erlaubt, Schreiben außerhalb verweigert, JSON ausgewertet (Grundlast einer
  Sitzung ~66k Eingabetokens, überwiegend Cache).
- Offen: Kennzahl „Kosten je gelöstem Byte“ in `archaeologie stand`; API-Harness als Alternative, falls das
  Abo-Kontingent geschont werden soll.

## M3: Variante `behavior` für den Atari ST
- Adapter aus der früheren ST-Rekonstruktion (Unicorn, GEMDOS/XBIOS/Line-A, Abdeckung)
- Prüfer liefert Abweichungen und Abdeckung als Urteil

## M4: Amiga
- Compiler-Erkennung, vamos als Laufzeit für Original-Compiler, Hunk-Format
