"""Buffer local SQLite (store-and-forward).

Es el mismo esquema que la app de pruebas (LogSoldadura/PC/logsold.py) mas la
columna `sync`:
    sync = 0  pendiente de enviar a SQL Server (cuna nueva, o se le calculo fecha_real)
    sync = 1  enviada (SQL Server confirmo el commit)

El lector solo escribe aca. El writer es el unico que habla con SQL Server, y
marca sync = 1 recien despues del commit: si se corta la red o la luz, nada se
pierde y nada se duplica (door_cunas tiene UNIQUE linea+nro+fecha_plc).
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta

from src.fechas import calc_fecha_real

ESQUEMA = """
CREATE TABLE IF NOT EXISTS cunas (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    linea      TEXT    NOT NULL,
    nro        INTEGER NOT NULL,
    fecha      TEXT    NOT NULL,      -- fin de soldadura, hora del PLC (ISO)
    receta     INTEGER NOT NULL,
    total_ms   INTEGER NOT NULL,
    ciclos     INTEGER NOT NULL,
    faltantes  INTEGER NOT NULL,
    timeouts   INTEGER NOT NULL,
    extras     INTEGER NOT NULL,
    pts_rec    TEXT    NOT NULL,      -- json [c1..c4]
    pts_ok     TEXT    NOT NULL,      -- json [c1..c4]
    leido      TEXT    NOT NULL,      -- hora de la PC al leerla
    fecha_real TEXT,                  -- fecha PLC + desfase del reloj = hora real de fin
    sync       INTEGER NOT NULL DEFAULT 0,
    UNIQUE (linea, nro, fecha)
);
CREATE INDEX IF NOT EXISTS ix_cunas_sync ON cunas (sync, id);
CREATE TABLE IF NOT EXISTS puntos (
    cuna_id  INTEGER NOT NULL REFERENCES cunas(id) ON DELETE CASCADE,
    cabezal  INTEGER NOT NULL,        -- 1..4
    punto    INTEGER NOT NULL,        -- 0..14
    ms       INTEGER NOT NULL,        -- solo puntos con tiempo > 0
    PRIMARY KEY (cuna_id, cabezal, punto)
);
CREATE TABLE IF NOT EXISTS estado (
    linea  TEXT PRIMARY KEY,
    visto  INTEGER NOT NULL,          -- ultimo nTotalRegs procesado
    fecha  TEXT,                      -- fecha de la cuna 'visto' (detecta reset del PLC)
    desfase REAL                      -- s, hora PC - hora PLC (medido con cunas en vivo)
);
"""


def abrir(ruta: str) -> sqlite3.Connection:
    con = sqlite3.connect(ruta, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def crear(ruta: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(ruta)), exist_ok=True)
    con = abrir(ruta)
    try:
        con.executescript(ESQUEMA)
        con.commit()
    finally:
        con.close()


def completar_fecha_real(con, linea, desfase) -> int:
    """Calcula fecha_real de las cunas de la linea que todavia no la tienen y las
    deja pendientes de enviar (sync = 0) para que el writer actualice SQL Server."""
    if desfase is None:
        return 0
    filas = con.execute("SELECT id, fecha, leido FROM cunas WHERE linea=? AND fecha_real IS NULL",
                        (linea,)).fetchall()
    con.executemany("UPDATE cunas SET fecha_real=?, sync=0 WHERE id=?",
                    [(calc_fecha_real(f["fecha"], f["leido"], desfase), f["id"]) for f in filas])
    return len(filas)


def pendientes(con, limite: int):
    return con.execute("SELECT * FROM cunas WHERE sync=0 ORDER BY id LIMIT ?", (limite,)).fetchall()


def puntos_de(con, cuna_id: int):
    return [(f["cabezal"], f["punto"], f["ms"]) for f in
            con.execute("SELECT cabezal, punto, ms FROM puntos WHERE cuna_id=? ORDER BY cabezal, punto",
                        (cuna_id,))]


def marcar_enviada(con, cuna_id: int, fecha_real) -> None:
    """sync = 1 solo si fecha_real no cambio mientras se enviaba (si cambio, queda
    pendiente y se reenvia con el valor nuevo). 'IS' compara NULL con NULL."""
    con.execute("UPDATE cunas SET sync=1 WHERE id=? AND fecha_real IS ?", (cuna_id, fecha_real))


def contar_pendientes(con) -> dict:
    return {r[0]: r[1] for r in con.execute("SELECT linea, COUNT(*) FROM cunas WHERE sync=0 GROUP BY linea")}


def podar(con, dias: int) -> int:
    """Borra del buffer lo ya enviado hace mas de 'dias' (SQL Server es el historico)."""
    if dias <= 0:
        return 0
    limite = (datetime.now() - timedelta(days=dias)).isoformat(timespec="seconds")
    cur = con.execute("DELETE FROM cunas WHERE sync=1 AND leido < ?", (limite,))
    return cur.rowcount
