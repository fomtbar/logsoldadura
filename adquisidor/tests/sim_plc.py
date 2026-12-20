"""PLC simulado (snap7 server) con un DB_LogSold v1.2 NO optimizado. Solo para pruebas.

    python tests/sim_plc.py --puerto 10201 --db 30 --cada 3
    python tests/sim_plc.py --puerto 10201 --db 30 --cada 3 --reset-tras 10

- Agrega una cuna cada --cada segundos (buffer circular de 100, como el PLC).
- Reloj del PLC atrasado --atraso-anios (por defecto 12) para probar el desfase.
- --previas N: arranca con N cunas ya grabadas (simula horas sin adquisidor).
- --reset-tras N: a las N cunas reinicia el log (como cargar el DB), y sigue.
- Crear el archivo <--control>.pausa pausa las cunas nuevas (el PLC sigue respondiendo).
"""
import argparse
import os
import random
import struct
import time
from datetime import datetime, timedelta

import snap7
from snap7.type import SrvArea

OFS_REG0, TAM_REG, N_REG = 294, 286, 100
TAM_DB = OFS_REG0 + TAM_REG * N_REG


def registro(nro, fecha, receta):
    b = bytearray(TAM_REG)
    struct.pack_into(">i", b, 0, nro)
    struct.pack_into(">HBBBBBB", b, 4, fecha.year, fecha.month, fecha.day, fecha.isoweekday() % 7 + 1,
                     fecha.hour, fecha.minute, fecha.second)
    struct.pack_into(">I", b, 12, fecha.microsecond * 1000)
    pts = [8, 7, 4, 4]
    t = [[(random.randint(900, 2500) if p < pts[c] else 0) for p in range(15)] for c in range(4)]
    timeouts = 0
    if nro % 7 == 0:
        t[1][2] = 7003
        timeouts = 1
    total = sum(max(t[c][p] for c in range(4)) for p in range(15)) + 4000
    struct.pack_into(">hih", b, 16, receta, total, 1)
    struct.pack_into(">4h", b, 24, *pts)
    struct.pack_into(">4h", b, 32, *pts)
    struct.pack_into(">3h", b, 40, 0, timeouts, 0)
    struct.pack_into(">60i", b, 46, *[t[c][p] for c in range(4) for p in range(15)])
    return bytes(b)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--puerto", type=int, default=10201)
    ap.add_argument("--db", type=int, default=30)
    ap.add_argument("--cada", type=float, default=3.0)
    ap.add_argument("--previas", type=int, default=0)
    ap.add_argument("--reset-tras", type=int, default=0)
    ap.add_argument("--atraso-anios", type=int, default=12)
    ap.add_argument("--control", default="sim")
    a = ap.parse_args()

    # bytearray: el server de python-snap7 3.x guarda la referencia (un array ctypes lo copia)
    area = bytearray(TAM_DB)
    srv = snap7.server.Server(log=False)
    srv.register_area(SrvArea.DB, a.db, area)
    srv.start(tcp_port=a.puerto)
    atraso = timedelta(days=365 * a.atraso_anios)
    total = 0

    def escribir_cuna(fecha_real):
        nonlocal total
        total += 1
        slot = (total - 1) % N_REG
        ofs = OFS_REG0 + slot * TAM_REG
        # Escritura no atomica, como el PLC: primero la mitad, despues el resto
        r = registro(total, fecha_real - atraso, random.choice([1, 4, 6]))
        area[ofs:ofs + 150] = r[:150]
        area[ofs + 150:ofs + TAM_REG] = r[150:]
        struct.pack_into(">hhi", area, 0, total % N_REG, slot, total)

    ahora = datetime.now()
    for k in range(a.previas):
        escribir_cuna(ahora - timedelta(minutes=2 * (a.previas - k)))
    print(f"sim PLC puerto {a.puerto} DB{a.db}: {total} cunas previas, una cada {a.cada} s", flush=True)
    try:
        while True:
            time.sleep(a.cada)
            if os.path.exists(a.control + ".pausa"):
                continue
            if a.reset_tras and total >= a.reset_tras:
                print(f"sim PLC {a.puerto}: RESET del log", flush=True)
                area[:] = bytes(TAM_DB)
                total = 0
                a.reset_tras = 0
            escribir_cuna(datetime.now())
            print(f"sim PLC {a.puerto}: cuna {total}", flush=True)
    finally:
        srv.stop()
        srv.destroy()


if __name__ == "__main__":
    main()
