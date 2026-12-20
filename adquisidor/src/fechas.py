"""Fecha real de la cuna (copiado de LogSoldadura/PC/analisis.py, misma logica).

El reloj de los PLC puede estar mal (US1 en 2014, US2 en 2012), pero avanza bien.
Fecha real = fecha del PLC + desfase (hora PC - hora PLC). Asi una cuna leida horas
despues (buffer del PLC) queda con la hora en que se soldo, no con la de lectura.
"""
from __future__ import annotations

from datetime import datetime, timedelta


def _dt(s):
    if isinstance(s, datetime):
        return s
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
