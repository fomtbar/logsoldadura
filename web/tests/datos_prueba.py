"""Datos sinteticos para probar /secuencia, /informe y /admin SIN tocar las bases reales.

Solo contra el SQL Server local descartable del CLAUDE.md (127.0.0.1:14333). Crea:
  - [TB-L]: dbo.Orden_Produccion y dbo.Produccion_Secuencia con las columnas que usa tbl.py
  - [Mantenimiento].[737d]: door_cunas emparejables con esas soldaduras
    (antes hay que correr sql/01, 02 y 05 en esa base de prueba)

Un dia (ayer) de soldaduras en DL02 (US1) y DR02 (US2), un auto cada ~100 s, con:
  - algunos NOK del cliente, cunas con timeouts y con puntos faltantes,
  - una hora (10:00-11:00) sin cunas en el log (adquisidor apagado),
  - algunas soldaduras de stock (lector X), y una receta que no esta en ningun set (19).

Uso:  ../.venv/Scripts/python.exe web/tests/datos_prueba.py --clave <sa de prueba>
"""
import argparse
import json
import random
from datetime import datetime, timedelta

import pymssql

ap = argparse.ArgumentParser()
ap.add_argument("--host", default="127.0.0.1")
ap.add_argument("--puerto", type=int, default=14333)
ap.add_argument("--usuario", default="sa")
ap.add_argument("--clave", required=True)
ap.add_argument("--sec-inicial", type=int, default=100, help="800 para que la secuencia pase por 999 -> 0")
a = ap.parse_args()
if a.host not in ("127.0.0.1", "localhost"):
    raise SystemExit("Solo contra el SQL Server local de prueba.")

random.seed(7)
SET1 = [12, 20, 14, 22, 17, 13, 21, 15]
SET2 = [7, 5, 1, 4, 8, 6, 3, 2]
dia = (datetime.now() - timedelta(days=1)).replace(hour=6, minute=0, second=0, microsecond=0)


def con(base):
    return pymssql.connect(server=a.host, port=a.puerto, user=a.usuario, password=a.clave,
                           database=base, autocommit=True)


c = con("TB-L")
k = c.cursor()
k.execute("""IF OBJECT_ID('dbo.Produccion_Secuencia') IS NOT NULL DROP TABLE dbo.Produccion_Secuencia;
             IF OBJECT_ID('dbo.Orden_Produccion') IS NOT NULL DROP TABLE dbo.Orden_Produccion;
             CREATE TABLE dbo.Orden_Produccion (
                 ID_OrdenProduccion int IDENTITY PRIMARY KEY, ID_OrdenCliente int, Secuencia int,
                 Fecha_Secuencia datetime, Lector char(2), Puesto char(10), Referencia varchar(30),
                 Mano varchar(5), Posicion varchar(10), Orden int, SD varchar(5), Suffix varchar(5));
             CREATE TABLE dbo.Produccion_Secuencia (
                 ID_Secuencia int IDENTITY PRIMARY KEY, ID_OrdenProduccion int, Puesto char(10),
                 Fecha datetime, Resultado varchar(5), Programa int);""")

m = con("Mantenimiento")
mk = m.cursor()
mk.execute("DELETE FROM [737d].door_cunas")

t = dia
nro = {"US1": 0, "US2": 0}
orden_cli, sec_h, sec_x = 50000, a.sec_inicial, 500
n_ev = 0
while t < dia + timedelta(hours=16):
    stock = random.random() < 0.05
    lector = "X" if stock else "H"
    if stock:
        sec_x = (sec_x + 1) % 1000
    else:
        sec_h = (sec_h + 1) % 1000
    sec = sec_x if stock else sec_h
    orden_cli += 1
    juego = SET1 if (t.hour // 2) % 2 == 0 else SET2          # cambia de set cada 2 h
    for puesto, linea, mano in (("DL02", "US1", "LH"), ("DR02", "US2", "RH")):
        prog = 19 if random.random() < 0.02 else random.choice(juego)
        k.execute("""INSERT INTO dbo.Orden_Produccion (ID_OrdenCliente, Secuencia, Fecha_Secuencia, Lector, Puesto,
                         Referencia, Mano, Posicion, Orden, SD, Suffix)
                     VALUES (%s, %s, %s, %s, %s, %s, %s, 'FR', 1, '', ''); SELECT SCOPE_IDENTITY() id""",
                  (orden_cli, sec, t - timedelta(minutes=20), lector, puesto, f"REF-{prog:03d}", mano))
        id_op = int(k.fetchone()[0])
        tf = t + timedelta(seconds=random.randint(0, 40))
        res = "NOK" if random.random() < 0.02 else "OK"
        k.execute("INSERT INTO dbo.Produccion_Secuencia (ID_OrdenProduccion, Puesto, Fecha, Resultado, Programa) "
                  "VALUES (%s, %s, %s, %s, %s)", (id_op, puesto, tf, res, prog))
        n_ev += 1
        if 10 <= tf.hour < 11:
            continue                                            # adquisidor apagado
        nro[linea] += 1
        to = 1 if random.random() < 0.03 else 0
        falt = 2 if random.random() < 0.02 else 0
        fr = tf + timedelta(seconds=random.randint(20, 150))
        mk.execute("""INSERT INTO [737d].door_cunas (linea, nro, fecha_plc, fecha_real, leido, receta, total_ms,
                          ciclos, faltantes, timeouts, extras, pts_rec, pts_ok)
                      VALUES (%s, %s, %s, %s, %s, %s, %s, 1, %s, %s, 0, %s, %s)""",
                   (linea, nro[linea], fr - timedelta(days=4383), fr, fr, prog, random.randint(38000, 52000),
                    falt, to, json.dumps([12, 12, 12, 12]), json.dumps([12, 12 - falt, 12, 12])))
    t += timedelta(seconds=random.randint(85, 120))

k.execute("SELECT COUNT(*) FROM dbo.Produccion_Secuencia")
print("soldaduras TB-L:", k.fetchone()[0], "· cunas US1/US2:", nro, "· dia:", dia.date())
