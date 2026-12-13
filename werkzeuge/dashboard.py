#!/usr/bin/env python3
"""dashboard.py – Live-Ansicht eines Rekonstruktionsprojekts im Browser (bisher für den Adapter st_modula2).

    python3 werkzeuge/dashboard.py projekte/<name> [--bind 127.0.0.1,<LAN-Adresse>] [--port 8788] [--einmal]

Nur lesend: liest re/karte.json, projekt.toml, laeufe/ und per git log/ls-tree den eingecheckten Stand. Schreibt nichts,
startet keinen Compiler und stört deshalb einen laufenden Aufseher nicht. Nur Standardbibliothek, ab Python 3.11.

LLM-Werte kommen optional von einem eigenen Exporter (--exporter, JSON unter /api/status); fehlt er, bleibt die
Anzeige leer. Nicht direkt /slots oder /metrics von llama-server abfragen (dort gab es Hänger).
Sitzungslogs werden ausgewertet, aber nicht im Wortlaut ausgeliefert: die Seite ist im LAN ohne Anmeldung erreichbar.
"""
from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import json
import os
import re
import socket
import statistics
import subprocess
import threading
import time
import tomllib
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

KLASSEN = [(0, 100), (101, 200), (201, 500), (501, 700), (701, 1000), (1001, 2500), (2501, 10**9)]
ENDE = "# Sitzungsende:"


# ---------------------------------------------------------------- lesen

def aufgaben(karte: list[dict]) -> list[dict]:
    """Wie StModula2.tasks(): innere Prozeduren zählen zur Größe ihrer äußeren."""
    innen: dict[str, int] = {}
    for o in karte:
        if o.get("aussen"):
            innen[o["aussen"]] = innen.get(o["aussen"], 0) + o["groesse"]
    return [{"name": o["name"], "modul": o["modul"], "adr": o["adr"], "bytes": o["groesse"] + innen.get(o["name"], 0)}
            for o in karte if o["art"] in ("spiel", "rumpf") and not o.get("aussen")]


def lies_protokoll(pfad: Path) -> list[dict]:
    """Eine gerade halb geschriebene letzte Zeile wird übergangen."""
    out = []
    try:
        zeilen = pfad.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return out
    for z in zeilen:
        try:
            out.append(json.loads(z))
        except json.JSONDecodeError:
            continue
    return out


def groessenklassen(auf: list[dict], versuche: list[dict]) -> list[dict]:
    gr = {a["name"]: a["bytes"] for a in auf}
    rows = []
    for lo, hi in KLASSEN:
        a = [x for x in auf if lo <= x["bytes"] <= hi]
        v = [x for x in versuche if x["task"] in gr and lo <= gr[x["task"]] <= hi]
        rows.append({"von": lo, "bis": hi if hi < 10**9 else None, "aufgaben": len(a),
                     "geloest": sum(x["status"] == "geloest" for x in a), "versuche": len(v),
                     "treffer": sum(x["verdict"] == "match" for x in v),
                     "median_s": statistics.median([x["seconds"] for x in v if x["verdict"] == "match"] or [0]) or None})      # nur Treffer
    return rows


def optionen(arg: list[str]) -> dict:
    """Aufgaben, Zeitbudget und Anzahl aus der Befehlszeile von `archaeologie lauf` (oder lauf_danach.sh)."""
    def wert(name: str) -> str:
        for i, a in enumerate(arg):
            if a == name and i + 1 < len(arg):
                return arg[i + 1]
            if a.startswith(name + "="):
                return a.split("=", 1)[1]
        return ""
    zahl = lambda n: int(wert(n)) if wert(n).isdigit() else None      # noqa: E731
    return {"aufgaben": [x for x in wert("--aufgaben").split(",") if x], "minuten": zahl("--minuten"), "anzahl": zahl("--anzahl"),
            "parallel": zahl("--parallel") or 1}


class Leser:
    def __init__(self, projekt: Path, exporter: str):
        self.dir, self.exporter = projekt.resolve(), exporter.rstrip("/")
        if not (self.dir / "re/karte.json").is_file():
            raise SystemExit(f"{self.dir}: re/karte.json fehlt")

    def git(self, *args: str) -> str:
        r = subprocess.run(["git", *args], cwd=self.dir, capture_output=True, text=True, timeout=20,
                           env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
        if r.returncode:
            raise RuntimeError("git " + args[0] + ": " + r.stderr.strip()[-200:])
        return r.stdout

    def geloest(self) -> dict[str, str]:
        """Name → Zeitpunkt. Eingecheckt = gelöst (der Aufseher sichert nur nach bestandener Prüfung)."""
        da = {Path(z).stem for z in self.git("ls-tree", "--name-only", "HEAD", "src/").splitlines() if z.endswith(".MOD")}
        zeit: dict[str, str] = {}
        wann = ""
        for z in self.git("log", "--diff-filter=A", "--format=@%cI", "--name-only", "--", "src").splitlines():
            if z.startswith("@"):
                wann = z[1:]
            elif z.endswith(".MOD"):
                zeit.setdefault(Path(z).stem, wann)
        return {n: zeit.get(n, "") for n in da}

    def lauf(self) -> dict | None:
        """Laufender Aufseher dieses Projekts aus /proc (der Python-Prozess, nicht die uv- oder Shell-Hülle)."""
        for p in Path("/proc").glob("[0-9]*"):
            try:
                arg = (p / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")[:-1]
                if "lauf" not in arg or "python" not in Path(arg[0]).name:
                    continue
                i = arg.index("lauf")
                if Path(arg[i - 1]).name != "archaeologie":
                    continue
                cwd = Path(os.readlink(p / "cwd"))
                if not any((cwd / a).resolve() == self.dir / "projekt.toml" for a in arg[i + 1:]):
                    continue
                ticks = int((p / "stat").read_text().rsplit(")", 1)[1].split()[19])
                alter = float(Path("/proc/uptime").read_text().split()[0]) - ticks / os.sysconf("SC_CLK_TCK")
            except (OSError, ValueError, IndexError):
                continue
            return {"seit": time.time() - alter, **optionen(arg)}
        return None

    def danach(self) -> dict | None:
        """Eingereihter Folgelauf: werkzeuge/lauf_danach.sh wartet auf das Ende des laufenden."""
        for p in Path("/proc").glob("[0-9]*"):
            try:
                arg = (p / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")[:-1]
            except OSError:
                continue
            i = next((i for i, a in enumerate(arg[:2]) if Path(a).name == "lauf_danach.sh"), None)
            if i is not None and any((Path.home() / "archaeologie" / a).resolve() == self.dir / "projekt.toml" for a in arg[i + 1:]):
                return optionen(arg)
        return None

    def aktuell(self, seit: float) -> list[dict]:
        """Offene Sitzungen des Laufs (bei --parallel mehrere): Logs ab Laufbeginn ohne Endezeile."""
        out = []
        for log in sorted((self.dir / "laeufe/sitzungen").glob("*.log")):
            m = re.match(r"(\d{8}-\d{6})-(.+)-([^-]+)$", log.stem)
            t0 = dt.datetime.strptime(m.group(1), "%Y%m%d-%H%M%S").timestamp() if m else 0
            if t0 < seit - 1:
                continue
            text = log.read_text(encoding="utf-8", errors="replace")
            if text.rfind(ENDE) > text.rfind("> build"):          # nach Anhalten oder Nachhaken geht dieselbe Sitzung hinter der Endezeile weiter
                continue
            text = re.sub(r"^.*Daten bis \$\w+\nergebnis \w+: \w+$", "", text, flags=re.M)      # alte Meldung von make layout (bis 08.12.), kein Vergleich
            urteile = re.findall(rf"^ergebnis {re.escape(m.group(2))}: (MATCH|DIFFER)\s*$", text, re.M)
            out.append({"task": m.group(2), "stufe": m.group(3), "seit": t0, "log_still_s": time.time() - log.stat().st_mtime,
                        "schritte": len(re.findall(r"^> build", text, re.M)), "pruefungen": len(urteile),
                        "letztes": urteile[-1] if urteile else None})
        return out

    def wartet(self) -> dict | None:
        """Wartet gerade eine Anfrage auf Platz im gemeinsamen Kontextspeicher? (KV-Sperre im Protokoll von llm-compact-proxy)"""
        try:
            o = subprocess.run(["journalctl", "--user", "-u", "llm-compact-proxy", "--since", "-15 min", "--no-pager", "-o", "short-unix"],
                               capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        offen: dict[str, tuple[float, int]] = {}                   # Bedarf der wartenden Anfrage -> (Beginn, Bedarf der laufenden)
        for m in re.finditer(r"^([\d.]+) .*KV-Sperre: Anfrage \(~(\d+) Tok\.\) (?:wartet, \d+ laufen mit ~(\d+)|nach \d+ s freigegeben)", o, re.M):
            if m[3]:
                offen[m[2]] = (float(m[1]), int(m[3]))
            else:
                offen.pop(m[2], None)
        if not offen:
            return None
        t = max(offen, key=offen.get)
        return {"tokens": int(t), "seit": offen[t][0], "laufend": offen[t][1]}      # beide mit Reserve für die Antwort

    def llm(self, modell: str) -> dict | None:
        try:
            with urllib.request.urlopen(self.exporter + "/api/status", timeout=2) as r:
                d = json.load(r)
            s, m = d["state"], d["models"].get(modell, {})
            return {"modell": modell, "geladen": s.get("loaded"), "beschaeftigt": s.get("busy"), "phase": s.get("phase"),
                    "tps": m.get("last_generation_tokens_per_second"), "kontext": m.get("last_context_tokens"),
                    "wartet": self.wartet() if any(not x.get("busy") for x in m.get("slots", {}).values()) else None,
                    "kontext_max": m.get("context_size"), "kontext_geteilt": bool(m.get("kv_unified")),
                    "slots": [{"nr": n, "arbeitet": x.get("busy"), "kontext": x.get("context_tokens"), "tps": x.get("live_tokens_per_second") or 0,
                               "tps_zuletzt": x.get("last_generation_tokens_per_second") or 0} for n, x in sorted(m.get("slots", {}).items())],
                    "gpus": [{"name": g.get("name", "").replace("NVIDIA GeForce ", ""), "last": g.get("utilization_percent"),
                              "watt": g.get("power_watts"), "temp": g.get("temperature_celsius")} for g in s.get("gpus", [])]}
        except Exception:  # noqa: BLE001  Exporter weg: nur diese Karte bleibt leer
            return None

    def stand(self) -> dict:
        cfg = tomllib.loads((self.dir / "projekt.toml").read_text(encoding="utf-8"))
        maxb = int(cfg["projekt"].get("max_bytes", 0))
        stufen = [s for s in cfg["stufe"] if not s.get("human")]
        auf = aufgaben(json.loads((self.dir / "re/karte.json").read_text(encoding="utf-8")))
        fertig, vers = self.geloest(), lies_protokoll(self.dir / "laeufe/versuche.jsonl")
        lauf, danach = self.lauf(), self.danach()
        geplant = {n for x in (lauf, danach) if x for n in x["aufgaben"]}
        akt = self.aktuell(lauf["seit"]) if lauf else []
        for a in auf:
            v = [x for x in vers if x["task"] == a["name"]]
            a["versuche"] = len(v)
            if a["name"] in fertig:
                a["status"], a["zeit"] = "geloest", fertig[a["name"]]
            elif any(x["task"] == a["name"] for x in akt):
                a["status"] = "arbeit"
            elif stufen and all(sum(x["counts"] for x in v if x["tier"] == s["name"]) >= s["max_attempts"] for s in stufen):
                a["status"] = "mensch"
            elif v:
                a["status"] = "versucht"
            elif a["name"] in geplant:
                a["status"] = "geplant"
            else:
                a["status"] = "spaeter" if maxb and a["bytes"] > maxb else "offen"
        gr = {a["name"]: a["bytes"] for a in auf}
        ganz = {p.stem for p in (self.dir / "module").glob("*.MOD") if self.git("ls-tree", "--name-only", "HEAD", f"module/{p.name}").strip()}
        module = [{"name": m, "bytes": sum(a["bytes"] for a in auf if a["modul"] == m), "fertig": m in ganz, "arbeit": any(x["task"] == m for x in akt)}
                  for m in sorted({a["modul"] for a in auf})]
        gr.update({m["name"]: m["bytes"] for m in module})          # Aufgabe „Modul zusammensetzen“ heißt wie das Modul
        for x in akt:
            x["bytes"] = gr.get(x["task"])
            x["budget_s"] = lauf["minuten"] * 60 if lauf["minuten"] else next((s["time_budget_s"] for s in stufen if s["name"] == x["stufe"]), None)
        if lauf:
            lauf["fertig"] = sum(dt.datetime.fromisoformat(x["started"]).timestamp() >= lauf["seit"] - 1 for x in vers)
            lauf["geloest"] = sum(n in fertig or n in ganz for n in lauf["aufgaben"])
        verlauf, b = [], 0
        for a in sorted((a for a in auf if a.get("zeit")), key=lambda a: dt.datetime.fromisoformat(a["zeit"])):
            b += a["bytes"]
            verlauf.append({"t": a["zeit"], "bytes": b, "n": len(verlauf) + 1, "name": a["name"]})
        return {"jetzt": time.time(), "projekt": cfg["projekt"]["name"], "max_bytes": maxb, "aufgaben": auf, "module": module,
                "lauf": lauf, "danach": danach, "aktuell": akt, "verlauf": verlauf, "klassen": groessenklassen(auf, vers),
                "versuche": [{"task": x["task"], "bytes": gr.get(x["task"]), "stufe": x["tier"], "start": x["started"],
                              "s": x["seconds"], "urteil": x["verdict"], "ursache": x["cause"], "commit": x["secured"],
                              "notiz": x["notes"][-1200:]} for x in reversed(vers)],
                "llm": self.llm(stufen[0]["modell"].split("/")[-1]) if stufen else None}


# ---------------------------------------------------------------- ausliefern

class Cache:
    def __init__(self, leser: Leser, ttl: float):
        self.leser, self.ttl, self.at, self.wert = leser, ttl, -1e9, b""
        self.lock = threading.Lock()

    def get(self) -> bytes:
        with self.lock:
            if time.monotonic() - self.at > self.ttl:
                try:
                    self.wert = json.dumps(self.leser.stand()).encode()
                except Exception as e:  # noqa: BLE001  Lesefehler anzeigen, Server läuft weiter
                    self.wert = json.dumps({"fehler": f"{type(e).__name__}: {e}"}).encode()
                self.at = time.monotonic()
            return self.wert


def host_ok(kopf: str | None) -> bool:
    """Gegen DNS-Rebinding: nur IP-Adressen und der eigene Rechnername."""
    host = (kopf or "").strip().lower()
    host = host[1:].split("]", 1)[0] if host.startswith("[") else host.split(":", 1)[0]
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        ich = socket.gethostname().lower()
        return host in ("localhost", ich, ich + ".local")


def handler(cache: Cache, seite: str = ""):
    class H(BaseHTTPRequestHandler):
        timeout = 10

        def do_GET(self):
            pfad = self.path.split("?", 1)[0]
            if not host_ok(self.headers.get("Host")):
                self.send_error(421)
                return
            if pfad == "/api/stand":
                body, typ = cache.get(), "application/json"
            elif pfad in ("/", "/index.html"):
                body, typ = (seite or SEITE).encode(), "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            for k, v in (("Content-Type", typ), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                         ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return H


def main(leser_klasse=None, seite: str = "", port: int = 8788) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("projekt", type=Path, help="Projektordner, z. B. projekte/<name>")
    ap.add_argument("--bind", default="127.0.0.1", help="Adressen, durch Komma getrennt")
    ap.add_argument("--port", type=int, default=port)
    ap.add_argument("--ttl", type=float, default=4.0, help="Sekunden zwischen zwei Lesevorgängen")
    ap.add_argument("--exporter", default="http://127.0.0.1:9101")
    ap.add_argument("--einmal", action="store_true", help="Stand als JSON ausgeben und beenden")
    a = ap.parse_args()
    leser = (leser_klasse or Leser)(a.projekt, a.exporter)
    if a.einmal:
        print(json.dumps(leser.stand(), ensure_ascii=False, indent=1))
        return 0
    h = handler(Cache(leser, a.ttl), seite)
    server = [ThreadingHTTPServer((b.strip(), a.port), h) for b in a.bind.split(",")]
    print("Dashboard:", ", ".join(f"http://{b.strip()}:{a.port}" for b in a.bind.split(",")), flush=True)
    for s in server[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        server[0].serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


# ---------------------------------------------------------------- die Seite (Gestaltung wie bench_dashboard.py)

SEITE = r"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Rekonstruktion</title>
<link rel="icon" href="data:,">
<style>
:root {
  color-scheme: dark;
  --bg: #111111; --surface-1: #191919; --surface-2: #222222; --border: #2e2e2e;
  --text-primary: #efefef; --text-secondary: #9c9c9c; --grid: #2a2a2a;
  --series-1: #338ced; --geplant: #24507f; --offen: #4a4a4a; --spaeter: #2b2b2b;
  --good: #0aac23; --warning: #fbb315; --critical: #dc3c3d;
}
@media (prefers-color-scheme: light) {
  :root {
    color-scheme: light;
    --bg: #f4f4f4; --surface-1: #ffffff; --surface-2: #f0f0f0; --border: #e2e2e2;
    --text-primary: #191919; --text-secondary: #666666; --grid: #ececec;
    --series-1: #257de0; --geplant: #a9cbf2; --offen: #b4b4b4; --spaeter: #e0e0e0;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text-primary);
  font: 14px/1.45 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 1240px; margin: 0 auto; padding: 24px 20px 48px; }
header { display: flex; justify-content: space-between; align-items: baseline; gap: 16px; flex-wrap: wrap; }
h1 { font-size: 20px; margin: 0; font-weight: 650; letter-spacing: -0.01em; }
h2 { font-size: 13px; margin: 0 0 12px; font-weight: 600; color: var(--text-secondary);
  text-transform: uppercase; letter-spacing: 0.06em; }
.meta, .note { color: var(--text-secondary); font-size: 12px; }
.dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 6px; vertical-align: 1px; }
.grid { display: grid; gap: 16px; margin-top: 16px; }
.kpis { grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); }
.two { grid-template-columns: 2fr 1fr; }
@media (max-width: 900px) { .two { grid-template-columns: 1fr; } }
.card { background: var(--surface-1); border: 1px solid var(--border); border-radius: 10px; padding: 16px; min-width: 0; }
.scroll { overflow-x: auto; }
.kpi .v { font-size: 28px; font-weight: 650; font-variant-numeric: tabular-nums; letter-spacing: -0.02em; }
.kpi .l, .kpi .s { color: var(--text-secondary); font-size: 12px; font-variant-numeric: tabular-nums; }
.bar { height: 8px; background: var(--surface-2); border-radius: 4px; overflow: hidden; margin: 6px 0 2px; }
.bar > i { display: block; height: 100%; border-radius: 4px; background: var(--series-1); }
.row { display: flex; justify-content: space-between; gap: 12px; color: var(--text-secondary); font-size: 12px;
  font-variant-numeric: tabular-nums; margin-top: 8px; }
.row b { color: var(--text-primary); font-weight: 600; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th { text-align: left; color: var(--text-secondary); font-weight: 500; font-size: 12px; padding: 0 12px 8px 0;
  border-bottom: 1px solid var(--border); white-space: nowrap; }
td { padding: 8px 12px 8px 0; border-bottom: 1px solid var(--border); vertical-align: top; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
tr:last-child td { border-bottom: 0; }
.empty { color: var(--text-secondary); font-size: 13px; padding: 8px 0; }
svg { display: block; width: 100%; height: auto; }
svg text { fill: var(--text-secondary); font-size: 11px; font-variant-numeric: tabular-nums; }
.legend { display: flex; gap: 16px; flex-wrap: wrap; font-size: 12px; color: var(--text-secondary); margin-bottom: 12px; }
.legend i { width: 10px; height: 10px; border-radius: 2px; display: inline-block; margin-right: 6px; vertical-align: -1px; }
.mod { display: grid; grid-template-columns: 132px 1fr; gap: 12px; padding: 8px 0; border-top: 1px solid var(--border); }
.mod:first-child { border-top: 0; }
.tiles { display: flex; flex-wrap: wrap; gap: 3px; align-content: flex-start; }
.tiles i { height: 18px; border-radius: 3px; }
.geloest { background: var(--good); } .arbeit { background: var(--series-1); } .versucht { background: var(--warning); }
.geplant { background: var(--geplant); } .mensch { background: var(--critical); } .offen { background: var(--offen); } .spaeter { background: var(--spaeter); }
pre { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 11px; margin: 6px 0 0; color: var(--text-secondary); }
summary { cursor: pointer; color: var(--text-secondary); font-size: 12px; }
.slot { margin-top: 12px; } .row.klein { margin-top: 2px; }
.sitzungen { display: grid; gap: 24px; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); }
.filter { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; }
.filter button { font: inherit; font-size: 12px; min-height: 32px; padding: 0 12px; border-radius: 999px; cursor: pointer;
  background: transparent; color: var(--text-secondary); border: 1px solid var(--border); }
.filter button[aria-pressed="true"] { color: var(--text-primary); border-color: var(--text-secondary); background: var(--surface-2); }
.err { color: var(--critical); }
.tiles { flex-wrap: nowrap !important; gap: 2px !important; } .tiles i { min-width: 2px; flex: none; border-radius: 2px; }
</style>
</head>
<body>
<main>
  <header>
    <h1>Rekonstruktion <span id="projekt"></span></h1>
    <div class="meta"><span class="dot" id="live"></span><span id="stamp">lädt …</span></div>
  </header>
  <section class="grid kpis" id="kpis"></section>
  <section class="grid two">
    <div class="card"><h2>Laufende Sitzungen</h2><div id="aktuell"></div></div>
    <div class="card"><h2>Lokales Modell</h2><div id="llm"></div></div>
  </section>
  <section class="grid"><div class="card">
    <h2>Prozeduren nach Modul</h2>
    <div class="legend" id="legende"></div><div id="karte"></div>
    <p class="note" style="margin:8px 0 0">Reihenfolge wie im Programm, Breite maßstabsgetreu (sehr kleine Teile mindestens 2 Pixel). Name und Größe beim Überfahren.</p>
  </div></section>
  <section class="grid two">
    <div class="card"><h2>Gelöste Bytes über die Zeit</h2>
      <svg id="chart" viewBox="0 0 760 260" role="img" aria-label="Gelöste Bytes über die Zeit"></svg></div>
    <div class="card"><h2>Nach Größe</h2><div class="scroll" id="klassen"></div>
      <p class="note" style="margin:8px 0 0">„je Treffer“ ist die mittlere Dauer (Median) der erfolgreichen Versuche.</p></div>
  </section>
  <section class="grid"><div class="card"><h2>Versuche</h2><div class="filter" id="filter"></div><div class="scroll" id="versuche"></div></div></section>
  <p class="meta" style="margin-top:20px">Nur lesend. Gelöst heißt: byte-gleich mit dem Original und eingecheckt.</p>
</main>
<script>
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const nf = (n, d = 0) => n == null ? "–" : n.toLocaleString("de-DE", {maximumFractionDigits: d});
const pct = (a, b) => b ? nf(100 * a / b, 1) + " %" : "–";
const sum = (l, f) => l.reduce((a, x) => a + f(x), 0);
const tfmt = t => new Date(t).toLocaleString("de-DE", {day:"2-digit", month:"2-digit", hour:"2-digit", minute:"2-digit"});
const dauer = s => s == null ? "–" : s < 90 ? Math.round(s) + " s" : s < 5400 ? Math.round(s / 60) + " min" : nf(s / 3600, 1) + " h";
const STATUS = {geloest: "gelöst", arbeit: "in Arbeit", geplant: "eingeplant", versucht: "versucht, noch offen", mensch: "Versuche verbraucht", offen: "offen", spaeter: "über der Größengrenze"};
const URSACHE = {none: "", model: "Modell", budget: "Zeit abgelaufen", infra: "Werkzeug oder Dienst", operator: "abgebrochen"};
const URTEIL = {match: ["var(--good)", "byte-gleich"], differ: ["var(--warning)", "weicht ab"], error: ["var(--critical)", "Fehler"]};
let offen = new Set(), letzteVersuche = "", ansicht = "neu", letzterStand = null;
const ZEILEN = 15;

function table(head, rows, num = []) {
  if (!rows.length) return `<div class="empty">Keine Einträge.</div>`;
  const c = i => num.includes(i) ? ' class="num"' : "";
  return `<table><thead><tr>${head.map((h, i) => `<th${c(i)}>${h}</th>`).join("")}</tr></thead><tbody>` +
    rows.map(r => `<tr>${r.map((x, i) => `<td${c(i)}>${x}</td>`).join("")}</tr>`).join("") + `</tbody></table>`;
}
function kpis(s) {
  const A = s.aufgaben, g = A.filter(a => a.status === "geloest"), v = s.versuche, t = v.filter(x => x.urteil === "match").length;
  const B = sum(A, a => a.bytes), b = sum(g, a => a.bytes), l = s.lauf;
  const cells = [
    ["Aufgaben gelöst", `${g.length} / ${A.length}`, pct(g.length, A.length)],
    ["Bytes gelöst", pct(b, B), `${nf(b)} von ${nf(B)} Bytes`],
    ["Trefferquote", v.length ? pct(t, v.length) : "–", `${t} von ${v.length} Versuchen`],
    ["Aktuelle Runde", !l ? "keine" : l.aufgaben.length ? `${l.geloest} / ${l.aufgaben.length}` : l.anzahl ? `${l.fertig} / ${l.anzahl}` : nf(l.fertig),
      (l ? `${l.aufgaben.length ? "Aufgaben gelöst" : "Versuche fertig"}, läuft seit ${dauer(s.jetzt - l.seit)}` : "es läuft kein Aufseher") + (s.danach ? `<br>danach: ${s.danach.aufgaben.length ? s.danach.aufgaben.length + " weitere Aufgaben" : "nächste Runde"}` : "")],
    ["Module am Stück", `${s.module.filter(m => m.fertig).length} / ${s.module.length}`, s.module.some(m => m.arbeit) ? `in Arbeit: ${s.module.filter(m => m.arbeit).map(m => m.name).join(", ")}` : "zusammengesetzt und byte-gleich"],
    ["Rechenzeit", dauer(sum(v, x => x.s)), "alle abgeschlossenen Versuche"],
  ];
  $("kpis").innerHTML = cells.map(([l, v, u]) => `<div class="card kpi"><div class="l">${l}</div><div class="v">${v}</div><div class="s">${u}</div></div>`).join("");
}
function aktuell(s) {
  if (!s.aktuell.length) { $("aktuell").innerHTML = `<div class="empty">${s.lauf ? "Zwischen zwei Sitzungen." : "Zurzeit läuft keine Runde."}</div>`; return; }
  $("aktuell").innerHTML = `<div class="sitzungen">` + s.aktuell.map(a => {
    const t = s.jetzt - a.seit, p = a.budget_s ? Math.min(100, 100 * t / a.budget_s) : 0;
    const u = {MATCH: "byte-gleich", DIFFER: "weicht ab"}[a.letztes] || "noch keines";
    return `<div><div style="font-size:20px;font-weight:650">${esc(a.task)} <span class="meta">${nf(a.bytes)} Bytes · Stufe ${esc(a.stufe)}</span></div>
    <div class="row"><span>Zeitbudget</span><span><b>${dauer(t)}</b>${a.budget_s ? " von " + dauer(a.budget_s) : ""}</span></div>
    <div class="bar"><i style="width:${p}%"></i></div>
    <div class="row"><span>Schritte im Log</span><b>${a.schritte}</b></div>
    <div class="row"><span>Prüfungen durch das Modell</span><b>${a.pruefungen}</b></div>
    <div class="row"><span>Letztes Prüfergebnis</span><b>${u}</b></div>
    <div class="row"><span>Letzte Ausgabe</span><span>vor ${dauer(a.log_still_s)}</span></div></div>`;
  }).join("") + `</div>`;
}
function llm(s) {
  const l = s.llm;
  if (!l) { $("llm").innerHTML = `<div class="empty">Keine Daten vom llm-exporter.</div>`; return; }
  const phase = {generation: "erzeugt", prompt: "liest ein"}[l.phase] || "arbeitet";
  const r = (a, b) => `<div class="row"><span>${a}</span><b>${b}</b></div>`;
  $("llm").innerHTML = `<div><span class="dot" style="background:${l.beschaeftigt ? "var(--good)" : "var(--offen)"}"></span>${esc(l.modell)}, ${l.geladen !== l.modell ? "nicht geladen" : l.beschaeftigt ? phase : "wartet"}</div>` +
    (l.slots.length ? l.slots.map(x => `<div class="slot"><div class="row"><span><span class="dot" style="background:${x.arbeitet ? "var(--good)" : "var(--offen)"}"></span>Slot ${esc(x.nr)}</span>` +
      `<b>${x.arbeitet ? (x.tps ? nf(x.tps) + " Token/s" : "liest ein") : "frei" + (x.tps_zuletzt ? `, zuletzt ${nf(x.tps_zuletzt)} Token/s` : "")}</b></div>` +
      `<div class="bar"><i style="width:${l.kontext_max ? Math.min(100, 100 * x.kontext / l.kontext_max) : 0}%"></i></div><div class="row klein"><span>${x.arbeitet ? "Kontext" : "noch im Speicher"}</span><span>${nf(x.kontext)}${l.kontext_geteilt || !l.kontext_max ? "" : " von " + nf(l.kontext_max)} Token</span></div></div>`).join("") +
      (l.wartet ? `<p class="note" style="margin:10px 0 0"><span class="dot" style="background:var(--warning)"></span>Ein Slot ist frei, weil eine Sitzung seit ${dauer(s.jetzt - l.wartet.seit)} auf Platz wartet. Beide passen nicht zusammen in den Speicher:</p>` +
        `<div class="row klein"><span>laufende Sitzung braucht</span><span>${nf(l.wartet.laufend)}</span></div><div class="row klein"><span>wartende Sitzung braucht</span><span>${nf(l.wartet.tokens)}</span></div>` +
        `<div class="row klein"><span>zusammen</span><b>${nf(l.wartet.laufend + l.wartet.tokens)} von ${nf(l.kontext_max)}</b></div><p class="note" style="margin:4px 0 0">Geschätzt, jeweils mit Reserve für die Antwort. Das ist mehr, als gerade geladen ist.</p>` : "") +
      r("Tempo zusammen", nf(sum(l.slots, x => x.arbeitet ? x.tps : 0)) + " Token/s") + (l.kontext_geteilt && l.kontext_max ? r("Gerade geladen", `${nf(sum(l.slots, x => x.kontext))} von ${nf(l.kontext_max)}`) : "")
      : r("Tempo, letzte Anfrage", nf(l.tps) + " Token/s") + r("Kontext, letzte Anfrage", nf(l.kontext) + " Token")) +
    l.gpus.map(g => r(esc(g.name), `${nf(g.last)} % · ${nf(g.watt)} W · ${nf(g.temp)} °C`)).join("");
}
function karte(s) {
  const n = k => s.aufgaben.filter(a => a.status === k).length;
  $("legende").innerHTML = Object.entries(STATUS).filter(([k]) => n(k)).map(([k, t]) => `<span><i class="${k}"></i>${t}${k === "spaeter" && s.max_bytes ? ` (${s.max_bytes} B)` : ""}: ${n(k)}</span>`).join("");
  const mods = [...new Set(s.aufgaben.map(a => a.modul))].sort();
  const groesstes = Math.max(...mods.map(m => sum(s.aufgaben.filter(a => a.modul === m), a => a.bytes)));      // volle Breite = größtes Modul
  $("karte").innerHTML = mods.map(m => {
    const A = s.aufgaben.filter(a => a.modul === m).sort((a, b) => a.adr - b.adr), g = A.filter(a => a.status === "geloest");
    return `<div class="mod"><div><b>${esc(m)}</b>${(x => x.fertig ? ` <span class="meta">am Stück gleich</span>` : x.arbeit ? ` <span class="meta">wird zusammengesetzt</span>` : "")(s.module.find(x => x.name === m))}<div class="note">${g.length} / ${A.length} Teile<br>${pct(sum(g, a => a.bytes), sum(A, a => a.bytes))} von ${nf(sum(A, a => a.bytes))}&nbsp;B</div></div><div class="tiles">` +
      A.map(a => `<i class="${a.status}" style="width:calc(${(100 * a.bytes / groesstes).toFixed(3)}% - 2px)" title="${esc(a.name)}: ${nf(a.bytes)} Bytes, ${STATUS[a.status]}${a.versuche ? ", Versuche: " + a.versuche : ""}"></i>`).join("") + `</div></div>`;
  }).join("");
}
function chart(s) {
  const P = s.verlauf.map(p => ({...p, t: new Date(p.t).getTime()})), svg = $("chart");
  const W = 760, H = 260, L = 52, R = 16, T = 12, B = 28;
  if (!P.length) { svg.innerHTML = `<text x="${L}" y="40">Noch nichts gelöst.</text>`; return; }
  const t0 = P[0].t, t1 = Math.max(s.jetzt * 1000, t0 + 60000), top = P[P.length - 1].bytes;
  const roh = top / 4, zehn = 10 ** Math.floor(Math.log10(roh)), st = [1, 2, 5, 10].map(k => k * zehn).find(k => k >= roh), max = st * Math.ceil(top / st);
  const x = t => L + (W - L - R) * (t - t0) / (t1 - t0), y = v => T + (H - T - B) * (1 - v / max);
  let g = "";
  for (let v = 0; v <= max; v += st) g += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="var(--grid)"/><text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${nf(v)}</text>`;
  for (let i = 0; i <= 4; i++) { const t = t0 + (t1 - t0) * i / 4; g += `<text x="${x(t)}" y="${H - 8}" text-anchor="${i === 0 ? "start" : i === 4 ? "end" : "middle"}">${tfmt(t)}</text>`; }
  let d = `M${x(t0)},${y(0)}`;
  for (const p of P) d += `H${x(p.t).toFixed(1)}V${y(p.bytes).toFixed(1)}`;
  g += `<path d="${d}H${x(t1)}" fill="none" stroke="var(--series-1)" stroke-width="2" stroke-linejoin="round"/>`;
  g += P.map(p => `<circle cx="${x(p.t).toFixed(1)}" cy="${y(p.bytes).toFixed(1)}" r="4" fill="var(--series-1)" stroke="var(--surface-1)"><title>${esc(p.name)}, ${tfmt(p.t)}: ${p.n} Aufgaben, ${nf(p.bytes)} Bytes</title></circle>`).join("");
  svg.innerHTML = g;
}
function klassen(s) {
  $("klassen").innerHTML = table(["Bytes", "gelöst", "Treffer / Versuche", "je Treffer"], s.klassen.filter(k => k.aufgaben).map(k => [
    k.bis == null ? "über " + (k.von - 1) : k.von ? `${k.von}–${k.bis}` : `bis ${k.bis}`, `${k.geloest} / ${k.aufgaben}`,
    k.versuche ? `${k.treffer} / ${k.versuche}` : "–", dauer(k.median_s)]), [1, 2, 3]);
}
function versuche(s) {
  const fehl = s.versuche.filter(v => v.urteil !== "match"), runde = s.lauf ? s.versuche.filter(v => new Date(v.start) / 1000 >= s.lauf.seit - 1) : [];
  const ANSICHT = {neu: [`letzte ${Math.min(ZEILEN, s.versuche.length)}`, s.versuche.slice(0, ZEILEN)], runde: [`aktuelle Runde (${runde.length})`, runde], fehl: [`ohne Treffer (${fehl.length})`, fehl], alle: [`alle (${s.versuche.length})`, s.versuche]};
  const neu = ansicht + JSON.stringify(s.versuche) + (s.lauf ? 1 : 0); if (neu === letzteVersuche) return; letzteVersuche = neu; letzterStand = s;
  $("filter").innerHTML = Object.entries(ANSICHT).map(([k, [t]]) => `<button data-k="${k}" aria-pressed="${k === ansicht}">${t}</button>`).join("");
  for (const b of $("filter").children) b.addEventListener("click", () => { ansicht = b.dataset.k; versuche(letzterStand); });
  $("versuche").innerHTML = table(["Beginn", "Prozedur", "Bytes", "Stufe", "Dauer", "Ergebnis", "Commit oder Prüferausgabe"], ANSICHT[ansicht][1].map(v => {
    const [c, t] = URTEIL[v.urteil] || ["var(--offen)", esc(v.urteil)], id = v.start + v.task, u = URSACHE[v.ursache] ?? v.ursache;
    return [tfmt(v.start), `<b>${esc(v.task)}</b>`, nf(v.bytes), esc(v.stufe), dauer(v.s), `<span class="dot" style="background:${c}"></span>${t}${u ? `<div class="note">${esc(u)}</div>` : ""}`,
      v.commit ? `<code>${esc(v.commit)}</code>` : v.notiz ? `<details data-id="${esc(id)}"${offen.has(id) ? " open" : ""}><summary>anzeigen</summary><pre>${esc(v.notiz)}</pre></details>` : "–"];
  }), [2, 4]);
  for (const d of document.querySelectorAll("details[data-id]")) d.addEventListener("toggle", () => d.open ? offen.add(d.dataset.id) : offen.delete(d.dataset.id));
}
async function laden() {
  try {
    const s = await (await fetch("/api/stand", {cache: "no-store"})).json();
    if (s.fehler) throw new Error(s.fehler);
    $("projekt").textContent = s.projekt.toUpperCase(); document.title = "Rekonstruktion " + s.projekt.toUpperCase();
    for (const f of [kpis, aktuell, llm, karte, chart, klassen, versuche]) f(s);
    $("stamp").textContent = "Stand " + new Date(s.jetzt * 1000).toLocaleTimeString("de-DE"); $("live").style.background = "var(--good)";
  } catch (e) {
    $("stamp").innerHTML = `<span class="err">Fehler: ${esc(e.message)}</span>`; $("live").style.background = "var(--critical)";
  }
}
laden(); setInterval(laden, 5000);
</script>
</body>
</html>
"""

if __name__ == "__main__":
    raise SystemExit(main())
