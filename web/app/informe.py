"""Informe por rango de fechas: que secuencia se soldo, con que receta/set y como salio la cuna.

Junta TB-L (lo que soldo el cliente: secuencia, panel, resultado, programa) con nuestro
log (door_cunas: tiempos, timeouts, faltantes), emparejados con emparejar.alinear_rango.
Sirve para encontrar cunas mal soldadas: estado "Revisar" = NOK del cliente, timeouts
o puntos faltantes en nuestro log.

Solo lectura en las dos bases. Salidas: JSON (pagina /informe), Excel y PDF.
"""
import io
from datetime import datetime, timedelta

import consultas as cq
import emparejar
import tbl

MAX_DIAS = 31          # rango maximo (la consulta a TB-L y el emparejamiento crecen con el rango)
MAX_PDF = 5000         # filas: mas que eso, el PDF no se lee; para eso esta el Excel

COLUMNAS = [  # (clave, titulo, ancho Excel)
    ("fecha", "Fecha soldadura", 19), ("linea", "Línea", 6), ("lector", "Lector", 6),
    ("secuencia", "Secuencia", 9), ("orden", "Orden", 9), ("referencia", "Referencia", 16),
    ("lado", "Lado", 10), ("resultado", "Resultado", 9), ("receta", "Receta", 7),
    ("receta_nombre", "Nombre receta", 26), ("set", "Set", 5), ("cuna_nro", "Cuna nro", 9),
    ("total_s", "Total s", 8), ("ciclos", "Ciclos", 7), ("timeouts", "Timeouts", 9),
    ("faltantes", "Faltantes", 9), ("estado", "Estado", 9), ("detalle", "Observación", 28),
]


class ErrorFiltro(ValueError):
    pass


def _fecha(v, fin):
    v = (v or "").strip()
    if not v:
        raise ErrorFiltro("faltan las fechas desde y hasta")
    try:
        d = datetime.fromisoformat(v)
    except ValueError:
        raise ErrorFiltro(f"fecha invalida: {v}")
    if not fin:
        return d
    # "hasta" incluye el dia entero ('AAAA-MM-DD') o el minuto entero ('AAAA-MM-DDTHH:MM')
    if len(v) <= 10:
        return d + timedelta(days=1)
    return d + timedelta(minutes=1) if len(v) <= 16 else d


def _sec(v, nombre):
    v = (v or "").strip()
    if not v:
        return None
    if not v.isdigit() or int(v) > 999:
        raise ErrorFiltro(f"{nombre} invalida: {v}")
    return int(v)


def filtros(q):
    g = lambda k: (q.get(k, [""])[0] or "").strip()
    f = {"desde": _fecha(g("desde"), False), "hasta": _fecha(g("hasta"), True),
         "linea": g("linea").upper(), "lector": g("lector").upper(), "set": g("set"),
         "solo_revisar": g("revisar") in ("1", "true", "si"),
         "sec_desde": _sec(g("sec_desde"), "secuencia desde"), "sec_hasta": _sec(g("sec_hasta"), "secuencia hasta")}
    if f["hasta"] <= f["desde"]:
        raise ErrorFiltro("'hasta' tiene que ser posterior a 'desde'")
    if f["hasta"] - f["desde"] > timedelta(days=MAX_DIAS, seconds=1):
        raise ErrorFiltro(f"el rango maximo es de {MAX_DIAS} dias")
    if f["set"] and not f["set"].isdigit() and f["set"] != "sin":
        raise ErrorFiltro("set invalido")
    return f


def _limites_secuencia(ev, f, lector_cliente):
    """Rango de horas [ini, fin] segun las secuencias pedidas (si las hay).
    sec_desde: la PRIMERA vez que aparece esa secuencia desde la fecha 'desde'; arranca en el
    primer panel de esa orden. sec_hasta: la ULTIMA vez que aparece antes de 'hasta'; termina
    en el ultimo panel de esa orden (las dos lineas). La secuencia vuelve a 0 despues de 999,
    por eso se corta por hora y no por numero: 879 -> 341 trae 879..999, 0..341.
    Cada lector tiene su numeracion: se usa el del filtro, o el del cliente (H)."""
    t_ini, t_fin = f["desde"], f["hasta"]
    lec = f["lector"] or lector_cliente

    def orden_de(sec, ultima):
        cand = [e for e in ev if e["secuencia"] == sec and e["lector"] == lec]
        if not cand:
            raise ErrorFiltro(f"la secuencia {sec} ({lec}) no se soldo entre "
                              f"{f['desde']:%d/%m %H:%M} y {f['hasta'] - timedelta(seconds=1):%d/%m %H:%M}")
        o = (cand[-1] if ultima else cand[0])["orden"]
        return [e["fecha"] for e in ev if e["orden"] == o]

    if f["sec_desde"] is not None:
        t_ini = min(orden_de(f["sec_desde"], False))
    if f["sec_hasta"] is not None:
        t_fin = max(orden_de(f["sec_hasta"], True))
    if t_fin < t_ini:
        raise ErrorFiltro(f"la secuencia hasta ({t_fin:%d/%m %H:%M}) es anterior a la secuencia desde "
                          f"({t_ini:%d/%m %H:%M}): ampliá el rango de fechas")
    return t_ini, t_fin


def generar(b, c_tbl, f):
    """Filas del informe y resumen. b: cq.Base abierta; c_tbl: config de TB-L."""
    if not c_tbl:
        raise tbl.SinConexion("sin TBL_HOST en la configuracion (.env)")
    puestos = {p: l for p, l in c_tbl["puestos"].items() if not f["linea"] or l == f["linea"]}
    if not puestos:
        raise ErrorFiltro(f"linea desconocida: {f['linea']}")
    ev = tbl.eventos_rango(c_tbl, list(puestos), f["desde"], f["hasta"])
    t_ini, t_fin = _limites_secuencia(ev, f, c_tbl["lector"])
    nombres = cq.recetas(b)
    st = cq.sets(b)
    sets = st["recetas"]

    # Emparejar por linea: eventos del puesto contra cunas del log de esa linea
    cuna_de = {}
    for p, linea in puestos.items():
        evp = [e for e in ev if e["puesto"] == p]
        if not evp:
            continue
        filas = b.q(f"""SELECT c.id, c.nro, {cq.FECHA} f, c.receta, c.total_ms, c.ciclos, c.timeouts, c.faltantes
                        FROM {cq.T_CUNAS} c WITH (NOLOCK)
                        WHERE c.linea = %s AND {cq.FECHA} BETWEEN %s AND %s ORDER BY {cq.FECHA}, c.id""",
                    [linea, f["desde"] + timedelta(seconds=emparejar.DT_MIN),
                     f["hasta"] + timedelta(seconds=emparejar.DT_MAX)])
        cu = [dict(r, t=r["f"]) for r in filas]
        par = emparejar.alinear_rango([dict(e, t=e["fecha"]) for e in evp], cu)
        for i, j in par.items():
            cuna_de[evp[i]["id_sec"]] = cu[j]

    out = []
    for e in ev:
        if not t_ini <= e["fecha"] <= t_fin:
            continue
        n_set = sets.get(e["programa"])
        if f["lector"] and e["lector"] != f["lector"]:
            continue
        if f["set"] == "sin" and n_set is not None:
            continue
        if f["set"].isdigit() and n_set != int(f["set"]):
            continue
        c = cuna_de.get(e["id_sec"])
        obs = []
        if e["resultado"] != "OK":
            obs.append(f"cliente {e['resultado'] or 'sin resultado'}")
        if c and c["timeouts"]:
            obs.append(f"{c['timeouts']} timeout(s)")
        if c and c["faltantes"]:
            obs.append(f"{c['faltantes']} punto(s) faltante(s)")
        estado = "Revisar" if obs else ("OK" if c else "Sin log")
        if not c:
            obs.append("sin cuna en el log")
        if f["solo_revisar"] and estado != "Revisar":
            continue
        out.append({
            "fecha": e["fecha"].isoformat(sep=" ", timespec="seconds"), "linea": e["linea"],
            "lector": e["lector"], "secuencia": e["secuencia"], "orden": e["orden"],
            "referencia": e["referencia"], "lado": e["lado"], "resultado": e["resultado"],
            "receta": e["programa"], "receta_nombre": (nombres.get(e["linea"]) or {}).get(e["programa"], ""),
            "set": n_set, "cuna_id": c["id"] if c else None, "cuna_nro": c["nro"] if c else None,
            "total_s": round(c["total_ms"] / 1000, 1) if c else None,
            "ciclos": c["ciclos"] if c else None, "timeouts": c["timeouts"] if c else None,
            "faltantes": c["faltantes"] if c else None, "estado": estado, "detalle": "; ".join(obs),
        })

    res = {"total": len(out), "ok": 0, "revisar": 0, "sin_log": 0, "por_set": {}}
    for r in out:
        res[{"OK": "ok", "Revisar": "revisar", "Sin log": "sin_log"}[r["estado"]]] += 1
        k = f"Set {r['set']}" if r["set"] is not None else "Sin set"
        d = res["por_set"].setdefault(k, {"total": 0, "revisar": 0})
        d["total"] += 1
        d["revisar"] += r["estado"] == "Revisar"
    return {"filas": out, "resumen": res, "sets_ok": st["ok"],
            "filtros": {"desde": f["desde"].isoformat(sep=" ", timespec="minutes"),
                        "hasta": (f["hasta"] - timedelta(seconds=1)).isoformat(sep=" ", timespec="minutes"),
                        "linea": f["linea"] or "todas", "lector": f["lector"] or "todos",
                        "set": f["set"] or "todos", "solo_revisar": f["solo_revisar"],
                        "sec_desde": f["sec_desde"], "sec_hasta": f["sec_hasta"],
                        # hora real del primer y ultimo panel cuando se corta por secuencia
                        "desde_sec": t_ini.isoformat(sep=" ", timespec="seconds") if f["sec_desde"] is not None else None,
                        "hasta_sec": t_fin.isoformat(sep=" ", timespec="seconds") if f["sec_hasta"] is not None else None}}


def _titulo_filtros(d):
    t = d["filtros"]
    de = f"sec {t['sec_desde']} ({t['desde_sec']})" if t["sec_desde"] is not None else t["desde"]
    ha = f"sec {t['sec_hasta']} ({t['hasta_sec']})" if t["sec_hasta"] is not None else t["hasta"]
    s = f"Desde {de} hasta {ha} · línea {t['linea']} · lector {t['lector']} · set {t['set']}"
    return s + (" · solo a revisar" if t["solo_revisar"] else "")


def _resumen_txt(d):
    r = d["resumen"]
    return (f"{r['total']} soldaduras · {r['ok']} OK · {r['revisar']} a revisar · {r['sin_log']} sin log · "
            + " · ".join(f"{k}: {v['total']} ({v['revisar']} a revisar)" for k, v in sorted(r["por_set"].items())))


def excel(d) -> bytes:
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook(write_only=True)          # write_only: decenas de miles de filas sin llenar la memoria
    ws = wb.create_sheet("Informe")
    for i, (_, _, ancho) in enumerate(COLUMNAS, 1):
        ws.column_dimensions[get_column_letter(i)].width = ancho
    ws.freeze_panes = "A4"
    negrita, rojo = Font(bold=True), Font(color="CF222E", bold=True)
    fondo_rev = PatternFill("solid", fgColor="FFE5E5")

    def celda(v, font=None, fill=None):
        x = WriteOnlyCell(ws, value=v)
        if font:
            x.font = font
        if fill:
            x.fill = fill
        return x

    ws.append([celda("Informe de soldadura por secuencia - " + _titulo_filtros(d), negrita)])
    ws.append([_resumen_txt(d)])
    ws.append([celda(t, negrita) for _, t, _ in COLUMNAS])
    for r in d["filas"]:
        rev = r["estado"] == "Revisar"
        fila = []
        for k, _, _ in COLUMNAS:
            v = r[k]
            if k == "fecha":
                v = datetime.fromisoformat(v)
            fila.append(celda(v, rojo if rev and k == "estado" else None, fondo_rev if rev else None))
        ws.append(fila)
    ws.auto_filter.ref = f"A3:{get_column_letter(len(COLUMNAS))}{len(d['filas']) + 3}"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def pdf(d) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

    if len(d["filas"]) > MAX_PDF:
        raise ErrorFiltro(f"{len(d['filas'])} filas: el PDF admite hasta {MAX_PDF}. "
                          "Achicá el rango, filtrá 'solo a revisar' o bajá el Excel.")
    cols = [("fecha", "Fecha", 30), ("linea", "Línea", 10), ("lector", "Lec.", 8), ("secuencia", "Sec.", 10),
            ("orden", "Orden", 14), ("referencia", "Referencia", 24), ("lado", "Lado", 16),
            ("resultado", "Res.", 10), ("receta", "Rec.", 9), ("set", "Set", 8), ("cuna_nro", "Cuna", 11),
            ("total_s", "Total s", 12), ("timeouts", "TO", 7), ("faltantes", "Falt.", 8),
            ("estado", "Estado", 14), ("detalle", "Observación", 66)]
    est = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=10 * mm, bottomMargin=12 * mm,
                            title="Informe de soldadura por secuencia")
    filas = [[t for _, t, _ in cols]]
    estilo = [("FONT", (0, 0), (-1, -1), "Helvetica", 7), ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7),
              ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#DDE1E8")),
              ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#DDE1E8")),
              ("VALIGN", (0, 0), (-1, -1), "TOP"),
              ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]
    for i, r in enumerate(d["filas"], 1):
        filas.append(["" if r[k] is None else str(r[k]) for k, _, _ in cols])
        if r["estado"] == "Revisar":
            estilo += [("BACKGROUND", (0, i), (-1, i), colors.HexColor("#FFE5E5")),
                       ("TEXTCOLOR", (-2, i), (-2, i), colors.HexColor("#CF222E"))]
    t = LongTable(filas, colWidths=[w * mm for _, _, w in cols], repeatRows=1)
    t.setStyle(TableStyle(estilo))

    generado = datetime.now().strftime("%d/%m/%Y %H:%M")

    def pie(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.drawString(10 * mm, 6 * mm, f"LogSoldadura US · generado {generado}")
        canvas.drawRightString(landscape(A4)[0] - 10 * mm, 6 * mm, f"Página {doc_.page}")
        canvas.restoreState()

    doc.build([Paragraph("Informe de soldadura por secuencia", est["Title"]),
               Paragraph(_titulo_filtros(d), est["Normal"]), Paragraph(_resumen_txt(d), est["Normal"]),
               Spacer(1, 4 * mm), t], onFirstPage=pie, onLaterPages=pie)
    return buf.getvalue()
