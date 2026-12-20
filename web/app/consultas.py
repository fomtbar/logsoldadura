"""Consultas a Mantenimiento.[737d].door_* para la web. SOLO LECTURA.

Son las mismas consultas de la app de pruebas (LogSoldadura/PC/logsold.py) pasadas de
SQLite a T-SQL, con el mismo JSON de salida: los HTML no se enteran del cambio.
Las fechas salen como texto ISO ('2026-12-18T06:31:00'), igual que antes.

Solo SELECT con parametros, READ UNCOMMITTED + NOLOCK: la web nunca frena al adquisidor.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import statistics
from datetime import datetime, timedelta

import pymssql

N_CAB = 4
N_PTO = 15
TIMEOUT_MS = 6900

_esq = os.environ.get("DB_ESQUEMA", "737d")
if not re.match(r"^[A-Za-z0-9_]{1,64}$", _esq):
    raise SystemExit(f"DB_ESQUEMA invalido: {_esq!r}")
T_CUNAS = f"[{_esq}].door_cunas"
T_PUNTOS = f"[{_esq}].door_puntos"
T_ESTADO = f"[{_esq}].door_estado"
T_RECETAS = f"[{_esq}].door_recetas"
ESQUEMA = _esq

# Fecha de la cuna para filtrar y mostrar: la real (reloj del PLC corregido por el desfase).
# Si todavia no se pudo calcular, la hora de lectura.
FECHA = "COALESCE(c.fecha_real, c.leido)"


class SinBase(Exception):
    pass


def _iso(v):
    return v.isoformat() if isinstance(v, datetime) else v


def _fila(d: dict) -> dict:
    return {k: _iso(v) for k, v in d.items()}


def conectar():
    try:
        con = pymssql.connect(
            server=os.environ["DB_HOST"], port=int(os.environ.get("DB_PUERTO", "1433")),
            user=os.environ["DB_USUARIO"], password=os.environ["DB_PASSWORD"],
            database=os.environ["DB_NOMBRE"], login_timeout=5, timeout=60, as_dict=True)
    except KeyError as e:
        raise SinBase(f"falta la variable {e} en .env")
    except Exception as e:
        raise SinBase(str(e).splitlines()[0][:200])
    cur = con.cursor()
    cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
    return con


class Base:
    """Una conexion por pedido HTTP (trafico bajo: simple y sin estado compartido)."""

    def __enter__(self):
        self.con = conectar()
        return self

    def __exit__(self, *_):
        try:
            self.con.close()
        except Exception:
            pass

    def q(self, sql, args=()):
        cur = self.con.cursor()
        cur.execute(sql, tuple(args))
        return cur.fetchall()


# ---------------------------------------------------------------- filtros
def _fecha_param(v, fin):
    """'AAAA-MM-DD' o 'AAAA-MM-DDTHH:MM' -> datetime limite. fin=True: incluye todo ese dia/minuto."""
    v = (v or "").strip()
    if not v:
        return None
    d = datetime.fromisoformat(v)          # ValueError si no es fecha: la web lo muestra
    if len(v) <= 10:
        if fin:
            d = d.replace(hour=23, minute=59, second=59)
    elif fin:
        d = d.replace(second=59)
    return d


def _filtros(q):
    linea = q.get("linea", [""])[0]
    receta = q.get("receta", [""])[0]
    dias = q.get("dias", ["7"])[0]
    desde = _fecha_param(q.get("desde", [""])[0], False)
    hasta = _fecha_param(q.get("hasta", [""])[0], True)
    where, args = ["1=1"], []
    if linea:
        where.append("c.linea = %s")
        args.append(linea)
    if receta != "":
        where.append("c.receta = %s")
        args.append(int(receta))
    if desde or hasta:
        # Rango desde/hasta: manda sobre el periodo
        if desde:
            where.append(f"{FECHA} >= %s")
            args.append(desde)
        if hasta:
            where.append(f"{FECHA} <= %s")
            args.append(hasta)
    elif dias and dias != "0":
        where.append(f"{FECHA} >= %s")
        args.append(datetime.now() - timedelta(days=float(dias)))
    return " AND ".join(where), args


def _pct(vals, p):
    if not vals:
        return None
    s = sorted(vals)
    k = (len(s) - 1) * p
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return round(s[f] + (s[c] - s[f]) * (k - f))


# ---------------------------------------------------------------- consultas
def q_resumen(b: Base, q):
    """Una fila por linea + receta."""
    w, a = _filtros(q)
    grupos = {}
    for f in b.q(f"""SELECT c.linea, c.receta, c.total_ms, c.timeouts, c.faltantes, c.extras, c.ciclos,
                            {FECHA} f
                     FROM {T_CUNAS} c WITH (NOLOCK) WHERE {w}""", a):
        g = grupos.setdefault((f["linea"], f["receta"]), {
            "linea": f["linea"], "receta": f["receta"], "n": 0, "tot": [], "timeouts": 0, "faltantes": 0,
            "extras": 0, "cunas_timeout": 0, "resoldadas": 0, "ultima": None})
        g["n"] += 1
        g["tot"].append(f["total_ms"])
        g["timeouts"] += f["timeouts"]
        g["faltantes"] += f["faltantes"]
        g["extras"] += f["extras"]
        g["cunas_timeout"] += 1 if f["timeouts"] > 0 else 0
        g["resoldadas"] += 1 if f["ciclos"] > 1 else 0
        if g["ultima"] is None or f["f"] > g["ultima"]:
            g["ultima"] = f["f"]
    out = []
    for g in grupos.values():
        tot = g.pop("tot")
        g["prom_total"] = round(statistics.fmean(tot)) if tot else 0
        g["p90_total"] = _pct(tot, 0.9)
        g["ultima"] = _iso(g["ultima"])
        out.append(g)
    out.sort(key=lambda g: (g["linea"], -g["n"]))
    return out


def q_mapa(b: Base, q):
    """Estadistica por cabezal x punto, para una linea y receta."""
    w, a = _filtros(q)
    n_cunas = b.q(f"SELECT COUNT(*) n FROM {T_CUNAS} c WITH (NOLOCK) WHERE {w}", a)[0]["n"]
    datos = {}
    for f in b.q(f"""SELECT p.cabezal, p.punto, p.ms FROM {T_PUNTOS} p WITH (NOLOCK)
                     JOIN {T_CUNAS} c WITH (NOLOCK) ON c.id = p.cuna_id WHERE {w}""", a):
        datos.setdefault((f["cabezal"], f["punto"]), []).append(f["ms"])
    celdas = []
    for (cab, pto), v in sorted(datos.items()):
        celdas.append({
            "cab": cab, "pto": pto, "n": len(v), "prom": round(statistics.fmean(v)),
            "min": min(v), "p50": _pct(v, 0.5), "p90": _pct(v, 0.9), "max": max(v),
            "desv": round(statistics.pstdev(v)) if len(v) > 1 else 0,
            "timeouts": sum(1 for x in v if x >= TIMEOUT_MS),
        })
    p50s = [c["p50"] for c in celdas]
    ref = statistics.median(p50s) if p50s else 0
    for c in celdas:
        c["ratio"] = round(c["p50"] / ref, 2) if ref else 0
        c["n_falta"] = n_cunas - c["n"]
    return {"n_cunas": n_cunas, "ref_p50": round(ref), "celdas": celdas}


def q_serie(b: Base, q):
    w, a = _filtros(q)
    cab = int(q["cab"][0])
    pto = int(q["pto"][0])
    filas = b.q(f"""SELECT TOP 500 {FECHA} fecha, p.ms, c.id FROM {T_PUNTOS} p WITH (NOLOCK)
                    JOIN {T_CUNAS} c WITH (NOLOCK) ON c.id = p.cuna_id
                    WHERE {w} AND p.cabezal = %s AND p.punto = %s ORDER BY c.id DESC""", a + [cab, pto])
    return [{"fecha": _iso(f["fecha"]), "ms": f["ms"]} for f in reversed(filas)]


def q_cunas(b: Base, q):
    w, a = _filtros(q)
    lim = max(1, min(int(q.get("limit", ["100"])[0]), 5000))
    filas = b.q(f"""SELECT TOP {lim} c.id, c.linea, c.nro, {FECHA} fecha, c.leido, c.fecha_plc, c.receta,
                           c.total_ms, c.ciclos, c.timeouts, c.faltantes, c.extras
                    FROM {T_CUNAS} c WITH (NOLOCK) WHERE {w} ORDER BY c.id DESC""", a)
    return [_fila(f) for f in filas]


def q_cuna(b: Base, q):
    cid = int(q["id"][0])
    filas = b.q(f"""SELECT id, linea, nro, fecha_plc AS fecha, fecha_real, leido, receta, total_ms, ciclos,
                           faltantes, timeouts, extras, pts_rec, pts_ok
                    FROM {T_CUNAS} WITH (NOLOCK) WHERE id = %s""", [cid])
    if not filas:
        return None
    d = _fila(filas[0])
    d["pts_rec"] = json.loads(d["pts_rec"])
    d["pts_ok"] = json.loads(d["pts_ok"])
    m = [[0] * N_PTO for _ in range(N_CAB)]
    for f in b.q(f"SELECT cabezal, punto, ms FROM {T_PUNTOS} WITH (NOLOCK) WHERE cuna_id = %s", [cid]):
        m[f["cabezal"] - 1][f["punto"]] = f["ms"]
    d["tiempos"] = m
    return d


def q_csv(b: Base, q):
    w, a = _filtros(q)
    buf = io.StringIO()
    wr = csv.writer(buf, delimiter=";")
    wr.writerow(["linea", "nro", "fecha_real", "leido_pc", "fecha_plc", "receta", "total_ms", "ciclos",
                 "timeouts", "faltantes", "extras"]
                + [f"C{c + 1}_P{p}" for c in range(N_CAB) for p in range(N_PTO)])
    cunas = b.q(f"""SELECT c.id, c.linea, c.nro, c.fecha_real, c.leido, c.fecha_plc, c.receta, c.total_ms,
                           c.ciclos, c.timeouts, c.faltantes, c.extras
                    FROM {T_CUNAS} c WITH (NOLOCK) WHERE {w} ORDER BY c.id""", a)
    pts = {}
    if cunas:
        for f in b.q(f"""SELECT p.cuna_id, p.cabezal, p.punto, p.ms FROM {T_PUNTOS} p WITH (NOLOCK)
                         JOIN {T_CUNAS} c WITH (NOLOCK) ON c.id = p.cuna_id WHERE {w}""", a):
            pts[(f["cuna_id"], f["cabezal"], f["punto"])] = f["ms"]
    for c in cunas:
        wr.writerow([c["linea"], c["nro"], _iso(c["fecha_real"] or c["leido"]), _iso(c["leido"]),
                     _iso(c["fecha_plc"]), c["receta"], c["total_ms"], c["ciclos"], c["timeouts"],
                     c["faltantes"], c["extras"]]
                    + [pts.get((c["id"], cc + 1, p), 0) for cc in range(N_CAB) for p in range(N_PTO)])
    return buf.getvalue()


def recetas(b: Base) -> dict:
    out = {}
    for f in b.q(f"SELECT linea, receta, nombre FROM {T_RECETAS} WITH (NOLOCK)"):
        out.setdefault(f["linea"], {})[f["receta"]] = f["nombre"]
    return out


def estado(b: Base, max_s: int) -> list:
    """Estado de cada linea como lo dejo el adquisidor en door_estado. Si el heartbeat
    tiene mas de max_s segundos, el adquisidor esta caido o sin red: se muestra desconectado."""
    cuenta = {f["linea"]: f["n"] for f in
              b.q(f"SELECT linea, COUNT(*) n FROM {T_CUNAS} WITH (NOLOCK) GROUP BY linea")}
    out = []
    for e in b.q(f"""SELECT *, DATEDIFF(SECOND, actualizado, SYSDATETIME()) seg_sin_datos
                     FROM {T_ESTADO} WITH (NOLOCK) ORDER BY linea"""):
        d = _fila(e)
        d["cunas_base"] = cuenta.get(e["linea"], 0)
        d["conectado"] = bool(e["conectado"])
        d["error"] = e["error"] or ""
        if e["seg_sin_datos"] > max_s:
            d["conectado"] = False
            m = e["seg_sin_datos"] // 60
            d["error"] = (f"El adquisidor ({e['equipo'] or '?'}) no reporta hace {m} min: "
                          "PC apagada, sin red o detenido. Las cunas nuevas se recuperan al volver "
                          "(el PLC guarda las ultimas 100)." + (f" Ultimo error: {e['error']}" if e["error"] else ""))
        out.append(d)
    # Lineas con cunas importadas pero sin estado (adquisidor nunca corrio)
    for l, n in cuenta.items():
        if l not in [x["linea"] for x in out]:
            out.append({"linea": l, "ip": "", "db": "", "conectado": False, "cunas_base": n,
                        "error": "Sin datos del adquisidor todavia", "total_plc": None,
                        "nuevas_sesion": 0, "perdidas": 0, "inconsistencias": 0, "desfase_s": None,
                        "ultima_lectura": None, "pendientes": 0, "equipo": None})
    return out


def salud(b: Base) -> int:
    """Para /api/health: una consulta parametrizada real contra door_estado."""
    return b.q(f"SELECT COUNT(*) n FROM {T_ESTADO} WITH (NOLOCK) WHERE linea LIKE %s", ["%"])[0]["n"]
