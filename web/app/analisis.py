"""Analisis de tiempos de soldadura por cabezal (robot) para la pagina /analisis.

Fuente: las tablas door_ de SQL Server (las llena el adquisidor).
Los 4 cabezales sueldan cada indice de punto a la vez (FB3 da bStartSeq a todos
en el paso 80) y la secuencia sigue cuando terminan todos: en cada indice manda
el cabezal mas lento ("cuello de botella") y los demas lo esperan.
"""
import csv
import os
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta

N_CAB = 4
N_PTO = 15
TIMEOUT_MS = 6900


# ---------------------------------------------------------------------
# Fecha real de la cuna
# ---------------------------------------------------------------------
# El reloj de los PLC puede estar mal (ej. US1 en 2014, US2 en 2012), pero avanza bien.
# Fecha real = fecha del PLC + desfase (hora PC - hora PLC). Asi una cuna leida dias
# despues (buffer del PLC) queda con la hora en que se solde, no con la de lectura.
def _dt(s):
    try:
        return datetime.fromisoformat(s) if s else None
    except (TypeError, ValueError):
        return None


def calc_fecha_real(fecha_plc, leido, desfase_s):
    """ISO sin microsegundos. Sin desfase o sin fecha del PLC: la hora de lectura."""
    fp, fl = _dt(fecha_plc), _dt(leido)
    if fl is None:
        return (fp.isoformat(timespec="seconds") if fp else "")
    if fp is None or desfase_s is None:
        return fl.isoformat(timespec="seconds")
    r = fp + timedelta(seconds=desfase_s)
    if r > fl:              # no puede haber terminado despues de leida
        r = fl
    return r.isoformat(timespec="seconds")


def desfase_min(filas):
    """{linea: segundos} = minimo de (leido - fecha PLC) por linea. Las cunas leidas apenas
    terminaron dan el minimo: es el desfase del reloj. filas: (linea, fecha_plc, leido)."""
    out = {}
    for linea, fp, fl in filas:
        a, b = _dt(fp), _dt(fl)
        if a is None or b is None:
            continue
        d = (b - a).total_seconds()
        if linea not in out or d < out[linea]:
            out[linea] = d
    return out


# ---------------------------------------------------------------------
# Carga
# ---------------------------------------------------------------------
def listar_csv(carpeta):
    if not carpeta or not os.path.isdir(carpeta):
        return []
    return sorted((f for f in os.listdir(carpeta) if f.lower().endswith(".csv")), reverse=True)


def cargar_csv(ruta):
    """En las cunas, "leido" es la fecha REAL (columna fecha_real; en CSV viejos sin esa
    columna se calcula con el desfase minimo del reloj de cada linea)."""
    cunas, filas = [], []
    with open(ruta, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f, delimiter=";"):
            try:
                t = [[int(r.get(f"C{c + 1}_P{p}") or 0) for p in range(N_PTO)] for c in range(N_CAB)]
                cunas.append({
                    "linea": r["linea"], "nro": int(r["nro"]),
                    "leido": r.get("fecha_real") or "",
                    "leido_pc": r.get("leido_pc") or r.get("fecha") or "",
                    "fecha_plc": r.get("fecha_plc") or "",
                    "receta": int(r["receta"]), "total_ms": int(r["total_ms"]),
                    "ciclos": int(r["ciclos"]), "timeouts": int(r["timeouts"]),
                    "faltantes": int(r["faltantes"]), "t": t,
                })
            except (KeyError, ValueError):
                continue  # fila incompleta: se ignora
    sin = [c for c in cunas if not c["leido"]]
    if sin:
        des = desfase_min((c["linea"], c["fecha_plc"], c["leido_pc"]) for c in sin)
        for c in sin:
            c["leido"] = calc_fecha_real(c["fecha_plc"], c["leido_pc"], des.get(c["linea"]))
    return cunas


def cargar_base(consultar, esquema, desde="", hasta=""):
    """Cunas de door_cunas/door_puntos (SQL Server). consultar(sql, params) -> filas dict.
    desde/hasta ('AAAA-MM-DD' o 'AAAA-MM-DDTHH:MM') se aplican en SQL como pre-filtro amplio
    (para no traer todo el historico); el filtro exacto lo hace filtrar() como antes."""
    where, args = ["1=1"], []
    f = "COALESCE(c.fecha_real, c.leido)"
    if desde:
        where.append(f"{f} >= %s")
        args.append(datetime.fromisoformat(desde))
    if hasta:
        h = datetime.fromisoformat(hasta)
        where.append(f"{f} < %s")
        args.append(h + (timedelta(days=1) if len(hasta) <= 10 else timedelta(minutes=1)))
    w = " AND ".join(where)
    cunas = {}
    # "leido" = fecha real de la cuna (si todavia no se calculo, la de lectura)
    for c in consultar(f"""SELECT c.id, c.linea, c.nro, {f} leido, c.receta, c.total_ms, c.ciclos,
                                  c.timeouts, c.faltantes
                           FROM [{esquema}].door_cunas c WITH (NOLOCK) WHERE {w} ORDER BY c.id""", args):
        cunas[c["id"]] = {"linea": c["linea"], "nro": c["nro"],
                          "leido": c["leido"].isoformat(timespec="seconds"),
                          "receta": c["receta"], "total_ms": c["total_ms"], "ciclos": c["ciclos"],
                          "timeouts": c["timeouts"], "faltantes": c["faltantes"],
                          "t": [[0] * N_PTO for _ in range(N_CAB)]}
    if cunas:
        for p in consultar(f"""SELECT p.cuna_id, p.cabezal, p.punto, p.ms
                               FROM [{esquema}].door_puntos p WITH (NOLOCK)
                               JOIN [{esquema}].door_cunas c WITH (NOLOCK) ON c.id = p.cuna_id
                               WHERE {w}""", args):
            cu = cunas.get(p["cuna_id"])
            if cu:
                cu["t"][p["cabezal"] - 1][p["punto"]] = p["ms"]
    return list(cunas.values())


# ---------------------------------------------------------------------
# Estadistica
# ---------------------------------------------------------------------
def _pct(v, p):
    if not v:
        return None
    s = sorted(v)
    k = (len(s) - 1) * p
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return round(s[f] + (s[c] - s[f]) * (k - f))


def _est(v):
    if not v:
        return {"n": 0}
    return {"n": len(v), "prom": round(statistics.fmean(v)), "p50": _pct(v, .5),
            "p90": _pct(v, .9), "min": min(v), "max": max(v),
            "desv": round(statistics.pstdev(v)) if len(v) > 1 else 0}


def _cuello(cu):
    """Por indice de punto: (cabezal mas lento 0..3, tiempo critico, espera que causa)."""
    out = []
    for p in range(N_PTO):
        ts = [(cu["t"][c][p], c) for c in range(N_CAB) if cu["t"][c][p] > 0]
        if not ts:
            continue
        ts.sort(reverse=True)
        espera = ts[0][0] - ts[1][0] if len(ts) > 1 else 0
        out.append((ts[0][1], ts[0][0], espera))
    return out


def filtrar(cunas, linea="", receta="", desde="", hasta=""):
    r = cunas
    if linea:
        r = [c for c in r if c["linea"] == linea]
    if receta != "":
        r = [c for c in r if c["receta"] == int(receta)]
    # desde / hasta: 'AAAA-MM-DD' (dia completo) o 'AAAA-MM-DDTHH:MM' (desde esa hora)
    if desde:
        r = [c for c in r if c["leido"][:len(desde)] >= desde]
    if hasta:
        r = [c for c in r if c["leido"][:len(hasta)] <= hasta]
    return r


def analizar_linea(cunas):
    # solo cunas con puntos (ej. receta 0 sin puntos no aporta)
    cunas = [c for c in cunas if any(any(x > 0 for x in fila) for fila in c["t"])]
    n = len(cunas)
    if not n:
        return {"n": 0}

    cab = []
    veces = Counter()
    espera = Counter()
    n_idx = 0
    crit_cuna = []
    for cu in cunas:
        s = 0
        for c, t, e in _cuello(cu):
            veces[c] += 1
            espera[c] += e
            n_idx += 1
            s += t
        crit_cuna.append(s)

    for c in range(N_CAB):
        v = [cu["t"][c][p] for cu in cunas for p in range(N_PTO) if cu["t"][c][p] > 0]
        suma = [sum(cu["t"][c]) for cu in cunas]
        d = _est(v)
        d.update({
            "cab": c + 1,
            "pts_cuna": round(len(v) / n, 1),
            "suma_cuna_p50": _pct(suma, .5),
            "cuello_veces": veces[c],
            "cuello_pct": round(100 * veces[c] / n_idx) if n_idx else 0,
            "espera_total_s": round(espera[c] / 1000, 1),
            "espera_cuna_ms": round(espera[c] / n),
            "timeouts": sum(1 for x in v if x >= TIMEOUT_MS),
        })
        cab.append(d)

    # por receta
    recetas = []
    por_rec = defaultdict(list)
    for cu in cunas:
        por_rec[cu["receta"]].append(cu)
    for rec, lista in sorted(por_rec.items(), key=lambda kv: -len(kv[1])):
        fila = {"receta": rec, "n": len(lista),
                "total": _est([cu["total_ms"] for cu in lista]), "cab": []}
        vc = Counter()
        for cu in lista:
            for c, _, _ in _cuello(cu):
                vc[c] += 1
        for c in range(N_CAB):
            v = [cu["t"][c][p] for cu in lista for p in range(N_PTO) if cu["t"][c][p] > 0]
            fila["cab"].append({"p50": _pct(v, .5), "p90": _pct(v, .9),
                                "pts": round(len(v) / len(lista), 1),
                                "cuello_pct": round(100 * vc[c] / sum(vc.values())) if vc else 0})
        fila["cuello"] = (vc.most_common(1)[0][0] + 1) if vc else None
        recetas.append(fila)

    # por dia
    dias = []
    por_dia = defaultdict(list)
    for cu in cunas:
        por_dia[cu["leido"][:10]].append(cu)
    for d, lista in sorted(por_dia.items()):
        fila = {"dia": d, "n": len(lista), "total_p50": _pct([cu["total_ms"] for cu in lista], .5),
                "cab": []}
        for c in range(N_CAB):
            v = [cu["t"][c][p] for cu in lista for p in range(N_PTO) if cu["t"][c][p] > 0]
            fila["cab"].append(_pct(v, .5))
        dias.append(fila)

    # puntos mas lentos (receta, cabezal, punto): el indice de punto depende de la receta
    celdas = defaultdict(list)
    for cu in cunas:
        for c in range(N_CAB):
            for p in range(N_PTO):
                if cu["t"][c][p] > 0:
                    celdas[(cu["receta"], c + 1, p)].append(cu["t"][c][p])
    lentos = []
    for (rec, c, p), v in celdas.items():
        if len(v) >= 5:
            e = _est(v)
            e.update({"receta": rec, "cab": c, "pto": p})
            lentos.append(e)
    lentos.sort(key=lambda e: -e["p50"])

    # eventos
    eventos = []
    for cu in cunas:
        motivos = []
        if cu["timeouts"]:
            pts = [f"C{c + 1}P{p}" for c in range(N_CAB) for p in range(N_PTO)
                   if cu["t"][c][p] >= TIMEOUT_MS]
            motivos.append(f"timeout {', '.join(pts)}")
        if cu["ciclos"] > 1:
            motivos.append(f"ciclos {cu['ciclos']}")
        if cu["faltantes"]:
            motivos.append(f"faltantes {cu['faltantes']}")
        if motivos:
            eventos.append({"leido": cu["leido"], "nro": cu["nro"], "receta": cu["receta"],
                            "total_ms": cu["total_ms"], "motivo": " · ".join(motivos)})

    tot = [cu["total_ms"] for cu in cunas]
    resto = [t - s for t, s in zip(tot, crit_cuna)]
    lento = max(cab, key=lambda d: d["cuello_pct"])
    return {
        "n": n,
        "desde": min(cu["leido"] for cu in cunas)[:16],
        "hasta": max(cu["leido"] for cu in cunas)[:16],
        "total": _est(tot),
        "critico_p50": _pct(crit_cuna, .5),
        "resto_p50": _pct(resto, .5),
        "cabezales": cab,
        "mas_lento": lento["cab"],
        "recetas": recetas,
        "dias": dias,
        "lentos": lentos[:15],
        "eventos": eventos[-100:],
    }


def analizar(cunas, linea="", receta="", desde="", hasta=""):
    sel = filtrar(cunas, "", receta, desde, hasta)
    lineas = sorted({c["linea"] for c in cunas})
    out = {"lineas": lineas, "resultado": {}}
    for l in lineas:
        if linea and l != linea:
            continue
        out["resultado"][l] = analizar_linea([c for c in sel if c["linea"] == l])
    return out
