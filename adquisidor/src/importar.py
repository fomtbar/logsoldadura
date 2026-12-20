"""Importa historial a door_*: la base SQLite de la app de pruebas (logsold.sqlite) o
un CSV exportado con el boton "Exportar CSV".

No duplica: usa el mismo envio idempotente que el writer (UNIQUE linea+nro+fecha_plc).
Se puede correr las veces que haga falta. Solo LEE el archivo de origen.

    logsold importar ruta\\logsold.sqlite
    logsold importar ruta\\logsold_20261203_1700.csv
"""
from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

from loguru import logger as log

from src.door import Door
from src.fechas import calc_fecha_real, desfase_min

N_CAB, N_PTO = 4, 15


def _desde_sqlite(ruta: Path):
    # Solo lectura (mode=ro): nunca se toca la base de la app de pruebas
    con = sqlite3.connect(f"file:{ruta.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(cunas)")}
        tiene_real = "fecha_real" in cols
        for c in con.execute("SELECT * FROM cunas ORDER BY id"):
            d = dict(c)
            if not tiene_real:
                d["fecha_real"] = None
            pts = [(p["cabezal"], p["punto"], p["ms"]) for p in
                   con.execute("SELECT cabezal, punto, ms FROM puntos WHERE cuna_id=? ORDER BY cabezal, punto",
                               (c["id"],))]
            yield d, pts
    finally:
        con.close()


def _desde_csv(ruta: Path):
    filas = []
    with open(ruta, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f, delimiter=";"):
            try:
                filas.append({
                    "linea": r["linea"], "nro": int(r["nro"]),
                    "fecha": r.get("fecha_plc") or "",
                    "leido": r.get("leido_pc") or r.get("fecha") or "",
                    "fecha_real": r.get("fecha_real") or None,
                    "receta": int(r["receta"]), "total_ms": int(r["total_ms"]),
                    "ciclos": int(r["ciclos"]), "timeouts": int(r["timeouts"]),
                    "faltantes": int(r["faltantes"]), "extras": int(r.get("extras") or 0),
                    # el CSV no trae pts_rec / pts_ok
                    "pts_rec": "[0, 0, 0, 0]", "pts_ok": "[0, 0, 0, 0]",
                    "t": [(c + 1, p, int(r.get(f"C{c + 1}_P{p}") or 0)) for c in range(N_CAB) for p in range(N_PTO)],
                })
            except (KeyError, ValueError):
                continue
    # CSV viejos sin fecha_plc no sirven (la clave unica la necesita)
    filas = [x for x in filas if x["fecha"] and x["leido"]]
    sin = [x for x in filas if not x["fecha_real"]]
    if sin:
        des = desfase_min((x["linea"], x["fecha"], x["leido"]) for x in sin)
        for x in sin:
            x["fecha_real"] = calc_fecha_real(x["fecha"], x["leido"], des.get(x["linea"]))
    for x in filas:
        yield x, [t for t in x.pop("t") if t[2] > 0]


def importar(ruta: str, cfg_db: dict) -> int:
    p = Path(ruta)
    if not p.exists():
        log.error("No existe {}", p)
        return 1
    origen = _desde_csv(p) if p.suffix.lower() == ".csv" else _desde_sqlite(p)
    door = Door(cfg_db)
    door.conectar()
    leidas = nuevas = 0
    try:
        for c, pts in origen:
            leidas += 1
            if door.enviar_cuna(c, pts):
                nuevas += 1
            if leidas % 500 == 0:
                log.info("... {} leidas, {} nuevas", leidas, nuevas)
    finally:
        door.desconectar()
    log.info("Importacion de {}: {} cunas leidas, {} nuevas, {} ya estaban", p.name, leidas, nuevas,
             leidas - nuevas)
    print(f"\n{p.name}: {leidas} cunas leidas, {nuevas} nuevas, {leidas - nuevas} ya estaban")
    return 0
