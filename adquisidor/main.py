"""Adquisidor LogSoldadura US: lee DB_LogSold de US1/US2 y lo registra en SQL Server.

Uso:
    logsold                     arranca el servicio (equivale a 'logsold servicio')
    logsold probe               diagnostica la conexion con cada PLC (cabecera del log)
    logsold leer                lee y muestra la ultima cuna de cada linea (no guarda nada)
    logsold testdb              verifica la conexion a SQL Server (solo SELECT)
    logsold importar ARCHIVO    importa logsold.sqlite o un CSV exportado a door_*
    logsold --config RUTA ...   raiz alternativa (donde esta config/)

En desarrollo se invoca igual con 'python main.py <subcomando>'.

El servicio se detiene con Ctrl+C o creando stop.flag en la raiz (eso hace
detener.cmd). En los dos casos cierra las conexiones S7 y hace un ultimo envio.

Solo puede correr una instancia por maquina; una segunda sale con codigo 3.
Solo LEE de los PLC. En SQL Server solo escribe las tablas door_cunas/puntos/estado.
"""
from __future__ import annotations

import argparse
import signal
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from loguru import logger

from src import buffer
from src.config import ErrorConfig, cargar, raiz_por_defecto
from src.logger import configurar
from src.proceso import InstanciaUnica, ParadaPorArchivo, YaCorriendo, esperar_si_interactivo

SALIDA_OK = 0              # parada pedida (stop.flag o Ctrl+C)
SALIDA_FALLA = 1           # se murieron los hilos
SALIDA_CONFIG = 2          # configuracion invalida: reintentar no lo arregla
SALIDA_YA_CORRIENDO = 3    # hay otra instancia en esta maquina


def main() -> int:
    ap = argparse.ArgumentParser(prog="logsold", description="Adquisidor DB_LogSold -> SQL Server")
    ap.add_argument("--config", default=str(raiz_por_defecto()), help="raiz (donde esta config/)")
    ap.add_argument("comando", nargs="?", default="servicio",
                    choices=["servicio", "probe", "leer", "testdb", "importar"])
    ap.add_argument("archivo", nargs="?", help="para 'importar': logsold.sqlite o CSV")
    args = ap.parse_args()
    raiz = Path(args.config)
    configurar(raiz / "logs")

    try:
        cfg = cargar(raiz)
    except ErrorConfig as e:
        logger.error(str(e))
        esperar_si_interactivo()
        return SALIDA_CONFIG

    if args.comando == "probe":
        return probe(cfg)
    if args.comando == "leer":
        return leer(cfg)
    if args.comando == "testdb":
        return testdb(cfg)
    if args.comando == "importar":
        if not args.archivo:
            logger.error("Falta el archivo: logsold importar ruta\\logsold.sqlite")
            return SALIDA_CONFIG
        from src.importar import importar
        return importar(args.archivo, cfg["db"])

    cerrojo = InstanciaUnica()
    try:
        cerrojo.adquirir()
    except YaCorriendo as e:
        logger.error(str(e))
        esperar_si_interactivo()
        return SALIDA_YA_CORRIENDO
    try:
        return servicio(raiz, cfg)
    finally:
        cerrojo.liberar()


def servicio(raiz: Path, cfg: dict) -> int:
    from src.lector import Lector
    from src.writer import Writer

    g = cfg["general"]
    parada = ParadaPorArchivo(raiz)
    if parada.existia_al_arrancar():
        logger.warning(f"Existe {parada.ruta}: el servicio esta detenido a proposito. Esta instancia "
                       "corre igual, pero el watchdog no la va a relanzar hasta usar iniciar.cmd.")
    buffer.crear(g["buffer"])

    parar = threading.Event()
    lectores = []
    for l in cfg["lineas"]:
        lec = Lector(l, g["intervalo_s"], g["buffer"], parar)
        lectores.append(lec)
        if l["activa"]:
            lec.start()
        else:
            lec._set(error="Desactivada en site.toml")
    writer = Writer(cfg["db"], g, lectores, parar)
    writer.start()

    def _senal(*_):
        parar.set()
    signal.signal(signal.SIGINT, _senal)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _senal)

    activos = [lec for lec in lectores if lec.is_alive()]
    logger.info("Adquisidor en marcha: {} linea(s) -> SQL Server {}/{} [{}]. Ctrl+C o stop.flag para detener.",
                len(activos), cfg["db"]["servidor"], cfg["db"]["base"], cfg["db"]["esquema"])
    codigo = SALIDA_OK
    while not parar.wait(1.0):
        if parada.pedida():
            logger.info("stop.flag: parada pedida")
            break
        if activos and not any(lec.is_alive() for lec in activos):
            logger.error("Se detuvieron todos los lectores")
            codigo = SALIDA_FALLA
            break
        if not writer.is_alive():
            logger.error("Se detuvo el writer")
            codigo = SALIDA_FALLA
            break
    parar.set()
    for lec in lectores:
        lec.join(timeout=10)
    writer.join(timeout=60)
    logger.info("Adquisidor detenido (codigo {})", codigo)
    return codigo


def _cliente(l):
    from src.lector import Lector
    lec = Lector(l, 0, "", threading.Event())
    lec._conectar()
    return lec


def probe(cfg: dict) -> int:
    ok = True
    for l in cfg["lineas"]:
        print(f"\n== {l['nombre']}  {l['ip']}  DB{l['db']}  rack {l['rack']} slot {l['slot']}")
        if not l["activa"]:
            print("   desactivada en site.toml")
            continue
        try:
            lec = _cliente(l)
            idx, ult, total = lec.cabecera()
            print(f"   conecta OK. nIdx={idx} nUltimo={ult} nTotalRegs={total}")
            lec.desconectar()
        except Exception as e:
            ok = False
            print(f"   ERROR: {type(e).__name__}: {e}")
            print("   Revisar: cable/IP, PUT/GET habilitado en la CPU, numero de DB, DB NO optimizado.")
    esperar_si_interactivo()
    return 0 if ok else 1


def leer(cfg: dict) -> int:
    from src.lector import N_REG
    for l in [x for x in cfg["lineas"] if x["activa"]]:
        print(f"\n== {l['nombre']}")
        try:
            lec = _cliente(l)
            _, _, total = lec.cabecera()
            if total == 0:
                print("   el log esta vacio")
            else:
                r = lec._leer_registro((total - 1) % N_REG)
                if r is None:
                    print("   no se pudo leer estable (el PLC estaba escribiendo); probar de nuevo")
                else:
                    print(f"   cuna {r['nro']}  fecha PLC {r['fecha']}  receta {r['receta']}  "
                          f"total {r['total_ms']} ms  timeouts {r['timeouts']}  faltantes {r['faltantes']}")
                    for c, fila in enumerate(r["tiempos"]):
                        print(f"   C{c + 1}: " + " ".join(f"{x:5d}" for x in fila))
            lec.desconectar()
        except Exception as e:
            print(f"   ERROR: {type(e).__name__}: {e}")
    esperar_si_interactivo()
    return 0


def testdb(cfg: dict) -> int:
    from src.door import Door, ErrorDb
    d = Door(cfg["db"])
    try:
        d.conectar()
        r = d.probar()
    except ErrorDb as e:
        print(f"ERROR: {e}")
        esperar_si_interactivo()
        return 1
    except Exception as e:
        print(f"ERROR: {type(e).__name__}: {e}")
        print("Si dice 'Invalid object name': faltan las tablas (correr sql/01_crear_door.sql).")
        esperar_si_interactivo()
        return 1
    finally:
        d.desconectar()
    print(f"OK  {r['version']}")
    print(f"door_cunas: {r['cunas'] or 'vacia'}")
    print(f"door_estado: {r['estado'] or 'vacia'}")
    esperar_si_interactivo()
    return 0


if __name__ == "__main__":
    sys.exit(main())
