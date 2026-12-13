#!/usr/bin/env python3
"""port_dashboard.py – Live-Ansicht eines Portierungsprojekts (Adapter c_port).

    python3 werkzeuge/port_dashboard.py <projektordner> [--bind 127.0.0.1,<LAN-Adresse>] [--port 8789] [--einmal]

Nur lesend wie dashboard.py, von dem es Sitzungs- und Modellanzeige übernimmt. Liest projekt.toml, aufgaben/*.toml, laeufe/ und messwerte.jsonl
(schreibt `make messen` im Projekt). Aus den Sitzungslogs kommen nur Zahlen des Prüfers auf die Seite, kein Wortlaut.
"""
from __future__ import annotations

import datetime as dt
import re
import sys
import time
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dashboard as d                                              # noqa: E402


class PortLeser(d.Leser):
    def __init__(self, projekt: Path, exporter: str):
        self.dir, self.exporter = projekt.expanduser().resolve(), exporter.rstrip("/")
        if not (self.dir / "aufgaben").is_dir():
            raise SystemExit(f"{self.dir}: aufgaben/ fehlt")

    def ziele(self, task: str, seit: float) -> list[dict]:
        """Tempo-Ziele aus der letzten Prüfung der laufenden Sitzung ('Fenster: 11.2-mal so schnell, verlangt 12-mal')."""
        z: dict[str, dict] = {}
        for log in sorted((self.dir / "laeufe/sitzungen").glob(f"*-{task}-*.log")):
            if log.stat().st_mtime >= seit:
                for m in re.finditer(r"^(?:DIFF\s+)?(\w+): ([\d.]+)-mal so schnell, verlangt (\d+)-mal", log.read_text(encoding="utf-8", errors="replace"), re.M):
                    z[m[1]] = {"name": m[1], "ist": float(m[2]), "soll": int(m[3])}
                for m in re.finditer(r"^(?:DIFF\s+)?(\w+): (\d+) us, erlaubt (\d+) us", log.read_text(encoding="utf-8", errors="replace"), re.M):
                    z[m[1]] = {"name": m[1], "ms": int(m[2]) / 1000, "max": int(m[3]) / 1000}
        return list(z.values())

    def stand(self) -> dict:
        cfg = tomllib.loads((self.dir / "projekt.toml").read_text(encoding="utf-8"))
        stufen = [s for s in cfg["stufe"] if not s.get("human")]
        vers, lauf = d.lies_protokoll(self.dir / "laeufe/versuche.jsonl"), self.lauf()
        akt = self.aktuell(lauf["seit"]) if lauf else []
        geloest = {x["task"]: x for x in vers if x["verdict"] == "match"}
        auf = []
        for p in sorted((self.dir / "aufgaben").glob("*.toml")):
            c = tomllib.loads(p.read_text(encoding="utf-8"))
            v = [x for x in vers if x["task"] == p.stem]
            a = {"name": p.stem, "titel": c.get("titel", p.stem), "bereich": c.get("bereich", ""), "nach": c.get("nach", []), "versuche": len(v), "s": sum(x["seconds"] for x in v)}
            if p.stem in geloest:
                a["status"], a["zeit"], a["commit"] = "geloest", geloest[p.stem]["started"], geloest[p.stem]["secured"]
            elif not c.get("bereit", True):
                a["status"] = "spaeter"
            elif any(x["task"] == p.stem for x in akt):
                a["status"] = "arbeit"
            elif stufen and all(sum(x["counts"] for x in v if x["tier"] == s["name"]) >= s["max_attempts"] for s in stufen):
                a["status"] = "mensch"
            elif any(n not in geloest for n in a["nach"]):
                a["status"] = "wartet"
            else:
                a["status"] = "versucht" if v else "geplant" if lauf and p.stem in lauf["aufgaben"] else "offen"
            auf.append(a)
        for x in akt:
            x["budget_s"] = lauf["minuten"] * 60 if lauf["minuten"] else next((s["time_budget_s"] for s in stufen if s["name"] == x["stufe"]), None)
            x["ziele"] = self.ziele(x["task"], x["seit"])
        if lauf:
            lauf["fertig"] = sum(dt.datetime.fromisoformat(x["started"]).timestamp() >= lauf["seit"] - 1 for x in vers)
        return {"jetzt": time.time(), "projekt": cfg["projekt"]["name"], "titel": cfg["projekt"].get("titel", cfg["projekt"]["name"]), "aufgaben": auf, "lauf": lauf, "aktuell": akt, "messwerte": d.lies_protokoll(self.dir / "messwerte.jsonl"),
                "versuche": [{"task": x["task"], "stufe": x["tier"], "start": x["started"], "s": x["seconds"], "urteil": x["verdict"], "ursache": x["cause"], "commit": x["secured"],
                              "notiz": x["notes"][-1200:]} for x in reversed(vers)],
                "llm": self.llm(stufen[0]["modell"].split("/")[-1]) if stufen else None}


def teil(von: str, bis: str) -> str:
    i = d.SEITE.index(von)
    return d.SEITE[i:d.SEITE.index(bis, i)]


SEITE = r"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Port</title>
<link rel="icon" href="data:,">
""" + teil("<style>", "</style>") + r""".wartet { background: var(--spaeter); }
.paar { display: grid; gap: 4px 12px; grid-template-columns: 120px 1fr 92px; align-items: center; font-size: 12px; font-variant-numeric: tabular-nums; color: var(--text-secondary); margin-top: 10px; }
.paar .bar { margin: 0; } .paar b { color: var(--text-primary); text-align: right; font-weight: 600; }
.ok { background: var(--good) !important; } .neben { background: var(--warning) !important; }
</style>
</head>
<body>
<main>
  <header>
    <h1 id="titel">Portierung</h1>
    <div class="meta"><span class="dot" id="live"></span><span id="stamp">lädt …</span></div>
  </header>
  <section class="grid kpis" id="kpis"></section>
  <section class="grid two">
    <div class="card"><h2>Laufende Sitzungen</h2><div id="aktuell"></div></div>
    <div class="card"><h2>Lokales Modell</h2><div id="llm"></div></div>
  </section>
  <section class="grid"><div class="card"><h2>Aufgaben</h2><div class="scroll" id="aufgaben"></div></div></section>
  <section class="grid two">
    <div class="card"><h2>Mittlere Dauer eines Zugs</h2><div class="legend" id="legende"></div>
      <svg id="chart" viewBox="0 0 760 260" role="img" aria-label="Mittlere Dauer eines Zugs je Messung"></svg>
      <p class="note" style="margin:8px 0 0">Im Emulator gemessen, 4 MB, ohne FPU. Echte Rechner können abweichen.</p></div>
    <div class="card"><h2>Letzte Messung</h2><div class="scroll" id="messung"></div></div>
  </section>
  <section class="grid"><div class="card"><h2>Versuche</h2><div class="scroll" id="versuche"></div></div></section>
  <p class="meta" style="margin-top:20px">Nur lesend. Gelöst heißt: Der Prüfer der Aufgabe hat bestanden und das Ergebnis ist eingecheckt.</p>
</main>
<script>
""" + teil("const $ = id", "function kpis(s)") + teil("function llm(s)", "function karte(s)") + r"""
Object.assign(STATUS, {wartet: "wartet auf eine andere Aufgabe", spaeter: "vorgesehen, Prüfer fehlt noch"});
URTEIL.match[1] = "bestanden"; URTEIL.differ[1] = "nicht bestanden";
const ms = x => x == null ? "–" : x < 1000 ? nf(x) + " ms" : nf(x / 1000, 1) + " s";
const kb = x => x == null ? "–" : nf(x / 1024) + " KB";
const letzte = s => s.messwerte[s.messwerte.length - 1];
function kpis(s) {
  const A = s.aufgaben, g = A.filter(a => a.status === "geloest").length, v = s.versuche, t = v.filter(x => x.urteil === "match").length, l = s.lauf, m = letzte(s);
  const frei = m ? Math.min(...m.laeufe.map(x => x.frei)) : null, zug = m ? m.laeufe.reduce((a, x) => x.mittel_ms > a.mittel_ms ? x : a) : null;
  const cells = [
    ["Aufgaben gelöst", `${g} / ${A.length}`, `${A.filter(a => a.status === "offen" || a.status === "geplant" || a.status === "wartet" || a.status === "spaeter").length} noch nicht begonnen`],
    ["Trefferquote", v.length ? pct(t, v.length) : "–", `${t} von ${v.length} Versuchen`],
    ["Aktuelle Runde", !l ? "keine" : l.anzahl ? `${l.fertig} / ${l.anzahl}` : nf(l.fertig), l ? `Versuche fertig, läuft seit ${dauer(s.jetzt - l.seit)}` : "es läuft kein Aufseher"],
    ["Langsamstes Spiel", zug ? ms(zug.mittel_ms) : "–", zug ? `je Zug: ${esc(zug.spiel)} auf ${esc(zug.maschine)}` : "noch nicht gemessen"],
    ["Frei bei 4 MB", kb(frei), m ? "im knappsten Lauf, nach dem Laden" : "noch nicht gemessen"],
    ["Programm im Speicher", m ? kb(m.code + m.daten) : "–", m ? `${kb(m.code)} Code, ${kb(m.daten)} Daten` : "noch nicht gemessen"],
  ];
  $("kpis").innerHTML = cells.map(([l, v, u]) => `<div class="card kpi"><div class="l">${l}</div><div class="v">${v}</div><div class="s">${u}</div></div>`).join("");
}
function aktuell(s) {
  if (!s.aktuell.length) { $("aktuell").innerHTML = `<div class="empty">${s.lauf ? "Zwischen zwei Sitzungen, oder der Aufseher prüft gerade." : "Zurzeit läuft keine Runde."}</div>`; return; }
  $("aktuell").innerHTML = `<div class="sitzungen">` + s.aktuell.map(a => {
    const t = s.jetzt - a.seit, p = a.budget_s ? Math.min(100, 100 * t / a.budget_s) : 0, u = {MATCH: "bestanden", DIFFER: "nicht bestanden"}[a.letztes] || "noch keines";
    return `<div><div style="font-size:20px;font-weight:650">${esc(a.task)} <span class="meta">Stufe ${esc(a.stufe)}</span></div>
    <div class="row"><span>Zeitbudget</span><span><b>${dauer(t)}</b>${a.budget_s ? " von " + dauer(a.budget_s) : ""}</span></div><div class="bar"><i style="width:${p}%"></i></div>
    <div class="row"><span>Schritte im Log</span><b>${a.schritte}</b></div><div class="row"><span>Prüfungen durch das Modell</span><b>${a.pruefungen}</b></div>
    <div class="row"><span>Letztes Prüfergebnis</span><b>${u}</b></div><div class="row"><span>Letzte Ausgabe</span><span>vor ${dauer(a.log_still_s)}</span></div>` +
    (a.ziele.length ? `<div class="note" style="margin-top:14px">Tempo in der letzten Messung des Modells</div><div class="paar" style="margin-top:4px">` + a.ziele.map(z => z.max ? `<span>${esc(z.name)}</span><div class="bar"><i class="${z.ms <= z.max ? "ok" : "neben"}" style="width:${Math.min(100, 100 * z.ms / z.max)}%"></i></div><b>${nf(z.ms, 1)} / ${nf(z.max, 1)} ms</b>` :
      `<span>${esc(z.name)}</span><div class="bar"><i class="${z.ist >= z.soll ? "ok" : "neben"}" style="width:${Math.min(100, 100 * z.ist / z.soll)}%"></i></div><b>${nf(z.ist, 1)} / ${z.soll}-mal</b>`).join("") + `</div>` : "") + `</div>`;
  }).join("") + `</div>`;
}
function aufgaben(s) {
  $("aufgaben").innerHTML = table(["Aufgabe", "Bereich", "Stand", "Versuche", "Rechenzeit", "Commit"], s.aufgaben.map(a => [
    `<b>${esc(a.titel)}</b><div class="note">${esc(a.name)}${a.nach.length ? ", nach " + esc(a.nach.join(", ")) : ""}</div>`, esc(a.bereich), `<span class="dot ${a.status}"></span>${STATUS[a.status]}`,
    a.versuche, a.versuche ? dauer(a.s) : "–", a.commit ? `<code>${esc(a.commit)}</code>` : "–"]), [3, 4]);
}
const FARBE = ["var(--series-1)", "var(--good)", "var(--warning)", "var(--critical)", "#9d7cd8", "#4fb3bf"];
function chart(s) {
  const M = s.messwerte, svg = $("chart"), W = 760, H = 260, L = 56, R = 16, T = 12, B = 28;
  const reihen = [...new Set(M.flatMap(m => m.laeufe.map(x => x.spiel + " " + x.maschine)))];
  $("legende").innerHTML = reihen.map((r, i) => `<span><i style="background:${FARBE[i % FARBE.length]}"></i>${esc(r)}</span>`).join("");
  if (!M.length) { svg.innerHTML = `<text x="${L}" y="40">Noch keine Messung.</text>`; return; }
  const top = Math.max(...M.flatMap(m => m.laeufe.map(x => x.mittel_ms))), zehn = 10 ** Math.floor(Math.log10(top / 4)), st = [1, 2, 5, 10].map(k => k * zehn).find(k => k >= top / 4), max = st * Math.ceil(top / st);
  const x = i => M.length < 2 ? (L + W - R) / 2 : L + 20 + (W - L - R - 40) * i / (M.length - 1), y = v => T + (H - T - B) * (1 - v / max);
  let g = "";
  for (let v = 0; v <= max + 0.1; v += st) g += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="var(--grid)"/><text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${ms(v)}</text>`;
  const jede = Math.ceil(M.length / 6);
  M.forEach((m, i) => { if (i % jede === 0 || i === M.length - 1) g += `<text x="${x(i)}" y="${H - 8}" text-anchor="middle">${tfmt(m.zeit)}</text>`; });
  reihen.forEach((r, k) => {
    const P = M.map((m, i) => { const e = m.laeufe.find(q => q.spiel + " " + q.maschine === r); return e && {x: x(i), y: y(e.mittel_ms), e, m}; }).filter(Boolean), c = FARBE[k % FARBE.length];
    g += `<path d="${P.map((p, i) => (i ? "L" : "M") + p.x.toFixed(1) + "," + p.y.toFixed(1)).join("")}" fill="none" stroke="${c}" stroke-width="2"/>` +
      P.map(p => `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="4" fill="${c}" stroke="var(--surface-1)"><title>${esc(r)}: ${ms(p.e.mittel_ms)} je Zug, höchstens ${ms(p.e.max_ms)} (${tfmt(p.m.zeit)}, ${esc(p.m.commit)})</title></circle>`).join("");
  });
  svg.innerHTML = g;
}
function messung(s) {
  const m = letzte(s);
  if (!m) { $("messung").innerHTML = `<div class="empty">Noch keine Messung.</div>`; return; }
  $("messung").innerHTML = table(["Spiel", "Rechner", "je Zug", "höchstens", "frei"], m.laeufe.map(x => [esc(x.spiel), esc(x.maschine), ms(x.mittel_ms), ms(x.max_ms), kb(x.frei)]), [2, 3, 4]) +
    `<p class="note" style="margin:8px 0 0">${tfmt(m.zeit)}, Stand <code>${esc(m.commit)}</code>${m.anlass ? ": " + esc(m.anlass) : ""}</p>`;
}
function versuche(s) {
  const neu = JSON.stringify(s.versuche); if (neu === letzteVersuche) return; letzteVersuche = neu;
  $("versuche").innerHTML = table(["Beginn", "Aufgabe", "Stufe", "Dauer", "Ergebnis", "Commit oder Prüferausgabe"], s.versuche.map(v => {
    const [c, t] = URTEIL[v.urteil] || ["var(--offen)", esc(v.urteil)], id = v.start + v.task, u = URSACHE[v.ursache] ?? v.ursache;
    return [tfmt(v.start), `<b>${esc(v.task)}</b>`, esc(v.stufe), dauer(v.s), `<span class="dot" style="background:${c}"></span>${t}${u ? `<div class="note">${esc(u)}</div>` : ""}`,
      v.commit ? `<code>${esc(v.commit)}</code>` : v.notiz ? `<details data-id="${esc(id)}"${offen.has(id) ? " open" : ""}><summary>anzeigen</summary><pre>${esc(v.notiz)}</pre></details>` : "–"];
  }), [3]);
  for (const e of document.querySelectorAll("details[data-id]")) e.addEventListener("toggle", () => e.open ? offen.add(e.dataset.id) : offen.delete(e.dataset.id));
}
async function laden() {
  try {
    const s = await (await fetch("/api/stand", {cache: "no-store"})).json();
    if (s.fehler) throw new Error(s.fehler);
    $("titel").textContent = s.titel;
    document.title = s.titel + ": " + s.aufgaben.filter(a => a.status === "geloest").length + " / " + s.aufgaben.length;
    for (const f of [kpis, aktuell, llm, aufgaben, chart, messung, versuche]) f(s);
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
    d.__doc__ = __doc__
    raise SystemExit(d.main(PortLeser, SEITE, 8789))
