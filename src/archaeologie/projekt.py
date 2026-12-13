"""projekt.toml lesen und daraus Adapter, Harnesses, Stufen und Aufseher bauen."""
from __future__ import annotations

import subprocess
import tomllib
from dataclasses import fields
from pathlib import Path

from .core.journal import Journal
from .core.model import Tier
from .core.supervisor import Supervisor

TIER_KEYS = {f.name for f in fields(Tier)}


def load(path: Path) -> dict:
    cfg = tomllib.loads(path.read_text(encoding="utf-8"))
    cfg["_dir"] = path.parent
    return cfg


def run_dir(cfg: dict) -> Path:
    """Laufdaten (Protokoll, Sitzungslogs, Entwürfe) liegen beim Projekt unter laeufe/ (nicht eingecheckt)."""
    return Path(cfg["_dir"]) / "laeufe"


def tiers(cfg: dict) -> list[Tier]:
    return [Tier(**{k: v for k, v in s.items() if k in TIER_KEYS}) for s in cfg["stufe"]]


def arbeitsordner(cfg: dict) -> Path:
    """`checkout` aus der projekt.toml; "." = der Ordner der projekt.toml selbst."""
    return (Path(cfg["_dir"]) / Path(cfg["projekt"]["checkout"]).expanduser()).resolve()


def adapter(cfg: dict):
    p = cfg["projekt"]
    if p["adapter"] == "dos_tp6":
        from .adapters.dos_tp6 import DosTp6
        return DosTp6(repo=arbeitsordner(cfg), units=p["einheiten"],
                      run_dir=run_dir(cfg) / "entwuerfe", author=p.get("autor", ""))
    if p["adapter"] == "st_modula2":
        from .adapters.st_modula2 import StModula2
        return StModula2(repo=arbeitsordner(cfg), run_dir=run_dir(cfg) / "entwuerfe",
                         max_bytes=int(p.get("max_bytes", 0)), module=tuple(p.get("module", [])), author=p.get("autor", ""))
    if p["adapter"] == "c_port":
        from .adapters.c_port import CPort
        return CPort(repo=arbeitsordner(cfg), run_dir=run_dir(cfg) / "entwuerfe", material=tuple(p.get("material", [])), author=p.get("autor", ""))
    raise SystemExit(f"unbekannter Adapter: {p['adapter']}")


def harnesses(cfg: dict, work: Path | None = None, ad=None) -> dict:
    out = {}
    work = work or arbeitsordner(cfg)
    for s in cfg["stufe"]:
        if s.get("human"):
            continue
        if s.get("harness") == "opencode":
            from .harness.opencode import OpenCode
            out[s["name"]] = OpenCode(model=s["modell"], workdir=work, log_dir=run_dir(cfg) / "sitzungen",
                                      lebenszeichen=getattr(ad, "lebenszeichen", None), entwurf=getattr(ad, "entwurf_da", None))
        elif s.get("harness") == "claude_code":
            from .harness.claude_code import ClaudeCode
            out[s["name"]] = ClaudeCode(model=s["modell"], workdir=work, log_dir=run_dir(cfg) / "sitzungen",
                                        effort=s.get("effort", "high"))
        # eine Stufe ohne bekanntes Harness wird übersprungen
    return out


def arbeiter(cfg: dict, ad, parallel: int, immer: bool = False) -> list | None:
    """Je paralleler Sitzung ein eigener Worktree neben dem Repo: <repo>-arbeiter/<projekt>-<n>."""
    if parallel <= 1 and not immer:
        return None
    if not hasattr(ad, "arbeiter"):
        raise SystemExit(f"Adapter {cfg['projekt']['adapter']} kann nicht parallel arbeiten")
    wurzel = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=ad.repo, capture_output=True, text=True,
                                 check=True).stdout.strip())
    out = []
    for i in range(1, parallel + 1):
        a = ad.arbeiter(wurzel.parent / f"{wurzel.name}-arbeiter" / f"{cfg['projekt']['name']}-{i}")
        out.append((a, harnesses(cfg, a.repo, a)))
    return out


def supervisor(cfg: dict, parallel: int = 1, worktree: bool = False) -> Supervisor:
    ad = adapter(cfg)
    h = harnesses(cfg, ad=ad)
    ts = [t for t in tiers(cfg) if t.human or t.name in h]
    return Supervisor(ad, h, ts, Journal(run_dir(cfg) / "versuche.jsonl"), arbeiter=arbeiter(cfg, ad, parallel, worktree))
