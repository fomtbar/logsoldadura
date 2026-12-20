"""Escritura en SQL Server: Mantenimiento.[<esquema>].door_* (python-tds, Python puro).

Solo toca las tablas door_cunas, door_puntos y door_estado. Nada mas.

Cada cuna va en su propia transaccion (cuna + sus puntos): o entra entera o no entra.
Es idempotente: si la cuna ya existe (UNIQUE linea+nro+fecha_plc) no se duplica, solo
se completa fecha_real si estaba vacia (nunca se pisa: un CSV viejo con fecha estimada
no puede arruinar la que midio el adquisidor). Por eso se puede reenviar sin miedo (caida de
red despues del commit, dos adquisidores a la vez, reimportar el historial).
"""
from __future__ import annotations

import json
import socket
from datetime import datetime

import pytds
from loguru import logger as log


class ErrorDb(Exception):
    """Falla al hablar con SQL Server."""


def _dt(v):
    if v is None or v == "":
        return None
    return v if isinstance(v, datetime) else datetime.fromisoformat(str(v))


class Door:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        e = f"[{cfg['esquema']}]"           # validado en config.py
        self.t_cunas = f"{e}.[door_cunas]"
        self.t_puntos = f"{e}.[door_puntos]"
        self.t_estado = f"{e}.[door_estado]"
        self._cn = None
        self.equipo = socket.gethostname()[:60]

        self._sql_cuna = f"""SET NOCOUNT ON;
DECLARE @id bigint, @nueva bit = 0, @real datetime2(0) = %s;
SELECT @id = id FROM {self.t_cunas} WITH (UPDLOCK, HOLDLOCK)
 WHERE linea = %s AND nro = %s AND fecha_plc = %s;
IF @id IS NULL
BEGIN
    INSERT INTO {self.t_cunas} (linea, nro, fecha_plc, fecha_real, leido, receta, total_ms, ciclos,
                                faltantes, timeouts, extras, pts_rec, pts_ok)
    VALUES (%s, %s, %s, @real, %s, %s, %s, %s, %s, %s, %s, %s, %s);
    SET @id = SCOPE_IDENTITY();
    SET @nueva = 1;
END
ELSE IF @real IS NOT NULL
    UPDATE {self.t_cunas} SET fecha_real = @real
     WHERE id = @id AND fecha_real IS NULL;    -- solo completa, nunca pisa
SELECT @id, @nueva;"""

        self._sql_estado = f"""SET NOCOUNT ON;
MERGE {self.t_estado} AS d
USING (SELECT %s AS linea) AS s ON d.linea = s.linea
WHEN MATCHED THEN UPDATE SET
    equipo = %s, ip = %s, db = %s, conectado = %s, error = %s, total_plc = %s, visto = %s,
    perdidas = %s, inconsistencias = %s, nuevas_sesion = %s, desfase_s = %s,
    ultima_lectura = %s, pendientes = %s, actualizado = SYSDATETIME()
WHEN NOT MATCHED THEN INSERT (linea, equipo, ip, db, conectado, error, total_plc, visto, perdidas,
    inconsistencias, nuevas_sesion, desfase_s, ultima_lectura, pendientes, actualizado)
VALUES (s.linea, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, SYSDATETIME());"""

    # -- conexion --
    @property
    def conectado(self) -> bool:
        return self._cn is not None

    def conectar(self) -> None:
        self.desconectar()
        c = self.cfg
        try:
            self._cn = pytds.connect(
                dsn=c["servidor"], port=c["puerto"], database=c["base"],
                user=c["usuario"], password=c["password"],
                timeout=c["timeout_s"], login_timeout=c["timeout_s"],
                autocommit=False, appname="logSoldadura",
            )
            log.info("SQL Server: conectado a {}/{} -> {}", c["servidor"], c["base"], self.t_cunas)
        except Exception as e:
            self._cn = None
            raise ErrorDb(f"No se pudo conectar a SQL Server {c['servidor']}/{c['base']} como "
                          f"{c['usuario']} -- {type(e).__name__}: {e}") from e

    def desconectar(self) -> None:
        if self._cn is not None:
            try:
                self._cn.close()
            except Exception:
                pass
            self._cn = None

    def _fallo(self) -> None:
        """Rollback y se descarta la conexion: puede ser un socket muerto."""
        try:
            self._cn.rollback()
        except Exception:
            pass
        self.desconectar()

    # -- escritura --
    def enviar_cuna(self, c, puntos) -> bool:
        """c: fila del buffer (sqlite3.Row o dict con las columnas de 'cunas').
        puntos: [(cabezal, punto, ms)]. Commit incluido. Devuelve True si la cuna era nueva."""
        if self._cn is None:
            raise ErrorDb("SQL Server no conectado")
        fecha_plc = _dt(c["fecha"])
        real = _dt(c["fecha_real"])
        leido = _dt(c["leido"])
        pts_rec = c["pts_rec"] if isinstance(c["pts_rec"], str) else json.dumps(c["pts_rec"])
        pts_ok = c["pts_ok"] if isinstance(c["pts_ok"], str) else json.dumps(c["pts_ok"])
        params = [real, c["linea"], c["nro"], fecha_plc,
                  c["linea"], c["nro"], fecha_plc, leido, c["receta"], c["total_ms"], c["ciclos"],
                  c["faltantes"], c["timeouts"], c["extras"], pts_rec, pts_ok]
        try:
            cur = self._cn.cursor()
            cur.execute(self._sql_cuna, params)
            cid, nueva = cur.fetchone()
            if nueva and puntos:
                valores = ",".join(["(%s,%s,%s,%s)"] * len(puntos))
                p = []
                for cab, pto, ms in puntos:
                    p += [cid, cab, pto, ms]
                cur.execute(f"INSERT INTO {self.t_puntos} (cuna_id, cabezal, punto, ms) VALUES {valores}", p)
            self._cn.commit()
            return bool(nueva)
        except Exception as e:
            self._fallo()
            raise ErrorDb(f"Error enviando cuna {c['linea']} {c['nro']}: {type(e).__name__}: {e}") from e

    def enviar_estado(self, filas: list[dict]) -> None:
        if self._cn is None:
            raise ErrorDb("SQL Server no conectado")
        try:
            cur = self._cn.cursor()
            for e in filas:
                v = [self.equipo, e["ip"], e["db"], bool(e["conectado"]), (e["error"] or None) and e["error"][:300],
                     e["total_plc"], e["visto"], e["perdidas"], e["inconsistencias"], e["nuevas_sesion"],
                     e["desfase_s"], _dt(e["ultima_lectura"]), e.get("pendientes", 0)]
                cur.execute(self._sql_estado, [e["linea"]] + v + v)
            self._cn.commit()
        except Exception as ex:
            self._fallo()
            raise ErrorDb(f"Error actualizando door_estado: {type(ex).__name__}: {ex}") from ex

    # -- diagnostico (solo lectura) --
    def probar(self) -> dict:
        if self._cn is None:
            raise ErrorDb("SQL Server no conectado")
        cur = self._cn.cursor()
        cur.execute("SELECT @@VERSION")
        version = cur.fetchone()[0].splitlines()[0].strip()
        cur.execute(f"SELECT linea, COUNT(*), MAX(COALESCE(fecha_real, leido)) FROM {self.t_cunas} "
                    "WITH (NOLOCK) GROUP BY linea ORDER BY linea")
        cunas = [(r[0], r[1], r[2]) for r in cur.fetchall()]
        cur.execute(f"SELECT linea, equipo, conectado, actualizado FROM {self.t_estado} WITH (NOLOCK) "
                    "ORDER BY linea")
        estado = [tuple(r) for r in cur.fetchall()]
        self._cn.rollback()
        return {"version": version, "cunas": cunas, "estado": estado}
