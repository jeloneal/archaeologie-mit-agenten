# Digitale Archäologie mit Agenten

Ein agentisches Setup, das alte Programme möglichst selbständig in Quelltext zurückverwandelt, in zwei Varianten:

| Variante | Ziel | Prüfer |
|---|---|---|
| **byte-genau** (`matching`) | Quelltext, aus dem der Original-Compiler exakt die Original-Bytes erzeugt | Compiler-Vergleich je Routine |
| **verhaltensgleich** (`behavior`) | Quelltext, der sich wie das Original verhält | Differenztest im CPU-Emulator |

Zielplattformen: DOS, Atari ST, Amiga. Der Kern ist plattformunabhängig, alles Plattformspezifische steckt in
Adaptern.

**Stand (Dezember 2026):** Erprobt an zwei Programmen. Bei *Pool of Radiance* (DOS, Turbo Pascal 6.0) löste ein
lokales Modell 9 von 41 Routinen byte-genau, daraus stammen die Grundsätze unten. *HASCS* (Atari ST, Modula-2/ST,
1991) wurde vollständig rekonstruiert: Am 08.12.2026 kam HASCS.PRG mit allen 63.918 Bytes byte-gleich aus dem
rekonstruierten Quelltext. Von den 150 Teilen schrieb das lokale Modell 144, sechs kamen von Claude. Hintergrund zu HASCS:
[docs/HASCS.md](docs/HASCS.md). Die Projektdateien beider Programme (Quelltexte, Compiler, Spieldateien) sind nicht
Teil dieses Repos; es enthält das Gerüst, die Adapter und die Erkenntnisse.

## Grundsätze

Die Regeln stammen aus dem ersten Bench-Lauf (Pool of Radiance, Qwen4, Dezember 2026), Belege in
[docs/ERKENNTNISSE.md](docs/ERKENNTNISSE.md):

1. **Erst der Prüfer, dann der Agent.** Ohne harte Ja-Nein-Prüfung keine Autonomie.
2. **Sichern, sobald etwas bewiesen ist.** Der Aufseher prüft nach jeder Sitzung selbst, auch nach einem Abbruch,
   und sichert jeden Treffer. Lesbarkeit ist ein eigener, späterer Schritt.
3. **Das Zeitbudget passt sich dem Modell an.** Budgets je Stufe, aus Messungen abgeleitet.
4. **Eine Aufgabe pro Sitzung, das Nötige direkt im Auftrag.**
5. **Prüfstufen sind auch für Teilstände erreichbar.** Keine Gesamtprüfung, die erst am Ende grün werden kann.
6. **Ein Fehlversuch zählt nur, wenn das Modell ihn verschuldet hat.** Jeder Versuch trägt eine Ursache.
7. **Stufen statt eines Modells für alles:** lokal → Frontier-Modell → Mensch, mit Kostendeckel.
8. **Ehrlich messen:** Zeit, Tokens, Kosten und Ergebnis je Versuch werden protokolliert.
9. **Ein Dashboard gehört zum Bau dazu.** Läufe dauern Stunden; wer sie verfolgen will, soll nicht in Protokollen suchen müssen. Für jedes
   neue Projekt von Anfang an anbieten und einrichten (`werkzeuge/dashboard.py`, nur lesend, stört den Lauf nicht).

## Aufbau

```
src/archaeologie/
  core/        Aufgaben, Versuche, Urteile, Budgets, Stufen, Aufseher (plattformunabhängig)
  harness/     Anbindung an Agenten-Programme: opencode (lokales Modell), Claude Code (Frontier-Stufe)
  adapters/    je Plattform und Variante: Arbeitspaket bauen, prüfen, sichern
               dos_tp6 (DOS, Turbo Pascal 6), st_modula2 (Atari ST, Modula-2/ST 3.00a), c_port (Portierung nach C)
projekte/      je rekonstruiertem Programm eine projekt.toml (Adapter, Stufen, Budgets); hier nur ein Beispiel
docs/          Architektur, Erkenntnisse, Fahrplan, Hintergrund HASCS
tests/         Kern-Tests mit Attrappen für Prüfer und Agent
werkzeuge/     Dashboards, Checkout-Hilfe für dos_tp6, Läufe nacheinander als systemd-Dienst
```

Details: [docs/ARCHITEKTUR.md](docs/ARCHITEKTUR.md), Fahrplan: [docs/FAHRPLAN.md](docs/FAHRPLAN.md).

## Voraussetzungen

- Python 3.12+ und [uv](https://docs.astral.sh/uv/).
- Für die lokale Stufe: [opencode](https://opencode.ai) mit einem lokalen Modell, erprobt mit Qwen4-35B-A3B über
  llama.cpp. Den Modellnamen trägt jedes Projekt in seiner `projekt.toml` ein.
- Für die Frontier-Stufe: [Claude Code](https://claude.com/claude-code). Das Harness ruft `claude -p` auf und nutzt
  den dort angemeldeten Zugang, ein Abo oder einen API-Schlüssel. Kosten und Kontingent gehen zu Lasten dieses Zugangs;
  `cost_budget` in der `projekt.toml` begrenzt jede Sitzung.
- Je Projekt die passende Werkzeugkette: Original-Compiler, Emulator (z. B. Hatari für den Atari ST, DOSBox für DOS),
  das Originalprogramm. Nichts davon liegt hier bei. Für `matching` muss der Compiler vorher bestimmt sein, siehe
  nächster Abschnitt.

## Sicherheit

Die Agenten arbeiten unbeaufsichtigt, oft über Stunden:

- **opencode** startet jede Sitzung mit `opencode run --auto`. Rückfragen zu Rechten werden dabei automatisch bejaht:
  Das Modell darf alle Befehle ausführen und alle Dateien ändern, auf die der Benutzer Zugriff hat. Läufe deshalb
  unter einem eigenen Benutzer, in einem Container oder einer VM starten, und die Rechte zusätzlich in der
  `opencode.json` des Projekts einschränken.
- **Claude Code** (Frontier-Stufe) läuft mit einer engen Freigabeliste: Lesen, Schreiben nur in den Arbeitsordnern,
  nur die `make`-Ziele des Prüfers, kein Commit, kein Netz (`harness/claude_code.py`). Alles andere wird verweigert.
- Die Dashboards haben keine Anmeldung. Sie lauschen standardmäßig nur auf `127.0.0.1`; eine weitere Adresse nur im
  eigenen Netz freigeben.
- Nur Programme rekonstruieren, an denen man die nötigen Rechte hat. Auch rekonstruierter Quelltext unterliegt den
  Rechten am Original.

## Byte-genau: zuerst den Compiler bestimmen

Die Variante `matching` vergleicht, was der Compiler aus dem rekonstruierten Quelltext macht, Byte für Byte mit dem
Original. Das geht nur mit **genau dem Compiler, mit dem das Original gebaut wurde**: gleiche Version, gleiche
Laufzeitbibliothek, gleiche Optionen, und auch der Linker samt seiner Optionen muss passen. Schon eine Nebenversion
erzeugt anderen Code. Bei HASCS sah Modula-2/ST 3.01a im Programm gleich aus wie 3.00a, gepasst hat nur 3.00a.

Bevor ein Agent auch nur eine Routine bekommt, steht deshalb immer dieser Schritt, und der Compiler muss **tatsächlich
vorliegen** und im Emulator laufen. Er gehört nicht in dieses Repo; jeder braucht eine eigene, rechtmäßige Kopie. Ohne
ihn bleibt nur die Variante `behavior`.

So lässt sich der Compiler prinzipiell eingrenzen:

1. **Spuren im Programm lesen.** Copyright-Zeilen, Versionsbanner und Fehlermeldungen der Laufzeitbibliothek verraten
   Sprache und Hersteller, oft auch eine Versionsspanne. Ein Banner allein beweist aber keine Version, es wird oft
   über mehrere Versionen unverändert mitgeschleppt.
2. **Laufzeitbibliothek vergleichen.** Startcode und Bibliotheksroutinen landen unverändert im Programm. Sie werden
   Byte für Byte mit den Bibliotheken der in Frage kommenden Compiler-Versionen verglichen. Passt eine Version bei
   mehreren Routinen und die anderen nicht, ist das der stärkste Beleg.
3. **Codemuster prüfen.** Aufbau von Prozeduranfang und -ende, Registerverwendung, Parameterübergabe, Sprungtabellen
   und typische Optimierungen unterscheiden Compiler und Optionen.
4. **Gegenprobe mit kleinen Routinen.** Einige kurze Routinen des Originals von Hand nachschreiben und übersetzen. Kommen
   sie mit Standardoptionen byte-gleich heraus, stimmen Compiler und Optionen. Sonst Optionen durchprobieren.
5. **Linker prüfen.** Das ganze Programm einmal binden, notfalls mit Platzhaltern aus den Original-Bytes für noch nicht
   gelöste Teile. Weicht die Länge ab, fehlen meist Linker-Optionen (bei HASCS: OPTIMISE, die unbenutzte
   Bibliotheksteile weglässt).

Erst wenn Schritt 4 gelingt, lohnt der Lauf: Dann ist jeder Fehlschlag ein Fehler im Quelltext und nicht im Werkzeug.

## Entwicklung

```
uv sync
uv run pytest
uv run archaeologie --help
```

## Dashboard

```
python3 werkzeuge/dashboard.py projekte/<name> [--bind 127.0.0.1,<LAN-Adresse>] [--port 8788]
```

Zeigt Fortschritt, laufende Sitzungen mit Zeitbudget, eine Karte aller Aufgaben, Trefferquote nach Größe und alle Versuche mit Prüferausgabe.
Bisher für Projekte mit `re/karte.json` (Adapter `st_modula2`). Ein neuer Adapter braucht dafür nur dieselben Angaben je Aufgabe: Name,
Einheit, Adresse, Größe; alles andere kommt aus dem Versuchsprotokoll und aus Git. Keine Anmeldung, deshalb nur im eigenen Netz und ohne
Sitzungslogs im Wortlaut. Modellwerte (Tempo, Kontext) zeigt es, wenn unter `--exporter` ein Dienst JSON unter `/api/status`
liefert; sonst bleibt der Bereich leer. `werkzeuge/port_dashboard.py` ist dasselbe für Portierungsprojekte (Adapter `c_port`).
Die Überschrift kommt aus `titel` in der `projekt.toml`, sonst aus `name`.

## Ein Projekt laufen lassen (Beispiel Pool of Radiance, Adapter `dos_tp6`)

```
werkzeuge/tp6_checkout.sh <projekt-hauptcheckout> <checkout> <branch>   # eigener Arbeitsstand
# projekte/pool-of-radiance/projekt.toml: checkout = <checkout>
uv run archaeologie lauf projekte/pool-of-radiance/projekt.toml --trocken    # nächste Aufgabe + Auftrag, kein Agent
uv run archaeologie lauf projekte/pool-of-radiance/projekt.toml --anzahl 1   # ein Versuch
uv run archaeologie stand projekte/pool-of-radiance/laeufe/versuche.jsonl    # Auswertung
```

Laufdaten (Protokoll, Sitzungslogs, Entwürfe) liegen unter `projekte/<name>/laeufe/` und werden nicht eingecheckt.

## Herkunft und Dank

Den Anstoß gab [poolrad-decomp](https://github.com/episcopus/poolrad-decomp), die byte-genaue Dekompilierung von
*Pool of Radiance* (DOS) in Turbo Pascal 6.0 durch KI-Agenten, mit einer Artikelreihe unter
[anonymousformula.com/poolrad](https://anonymousformula.com/poolrad/). Der erste Lauf dieses Setups war ein Vergleich
auf jenem Projekt; was dabei auffiel, steht in [docs/ERKENNTNISSE.md](docs/ERKENNTNISSE.md) und hat die Grundsätze oben
geprägt. Der Adapter `dos_tp6` und `werkzeuge/tp6_checkout.sh` arbeiten auf einem Checkout von poolrad-decomp und nutzen
dessen `make`-Ziele. Zwei kleine Stücke in `harness/opencode.py` sind von dort übernommen (MIT, Hinweis in
[`LICENSE`](LICENSE)).

## Lizenz

MIT, siehe [`LICENSE`](LICENSE); dort steht auch der Hinweis zu den aus poolrad-decomp übernommenen Teilen. Die Lizenz gilt für dieses Gerüst, nicht für Programme, die damit rekonstruiert
werden: Deren Rechte richten sich nach dem jeweiligen Original.
