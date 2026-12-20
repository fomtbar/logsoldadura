"""Lector de DB_LogSold (v1.2, NO optimizado) por snap7. Uno por linea.

Copiado de LogSoldadura/PC/logsold.py (probado en la app de pruebas) con 3 cambios:
  - guarda en el buffer local (src/buffer.py), no en la base de la web;
  - logging con loguru;
  - se detiene limpio con un Event (parada por stop.flag / Ctrl+C).

Solo LEE del PLC. No escribe nada.
"""
from __future__ import annotations

import json
import struct
import threading
import time
from datetime import datetime

import snap7
from loguru import logger as log

from src import buffer
from src.fechas import calc_fecha_real

# ---- Mapa de DB_LogSold (no optimizado). Igual al comentario del .scl v1.2 ----
OFS_IDX = 0          # Int
OFS_ULTIMO_IDX = 2   # Int
OFS_TOTAL = 4        # DInt
OFS_REG0 = 294       # reg[0]
TAM_REG = 286        # UDT_RegSoldCuna
N_REG = 100
N_CAB = 4
N_PTO = 15
TIMEOUT_MS = 6900    # igual a T_TIMEOUT del FB
MAX_LECTURA = 200    # bytes por db_read (entra en cualquier PDU)


class ErrorLayout(Exception):
    """El DB no tiene la estructura esperada (optimizado, otro numero, otra version)."""


def parse_registro(b):
    nro = struct.unpack_from(">i", b, 0)[0]
    anio, mes, dia, _ds, hh, mm, ss = struct.unpack_from(">HBBBBBB", b, 4)
    ns = struct.unpack_from(">I", b, 12)[0]
    try:
        fecha = datetime(anio, mes, dia, hh, mm, ss, min(ns // 1000, 999999))
    except ValueError:
        fecha = None
    receta, total_ms, ciclos = struct.unpack_from(">hih", b, 16)
    pts_rec = list(struct.unpack_from(">4h", b, 24))
    pts_ok = list(struct.unpack_from(">4h", b, 32))
    faltantes, timeouts, extras = struct.unpack_from(">3h", b, 40)
    t = struct.unpack_from(">60i", b, 46)
    tiempos = [[t[c * N_PTO + p] for p in range(N_PTO)] for c in range(N_CAB)]
    return {
        "nro": nro, "fecha": fecha, "receta": receta, "total_ms": total_ms,
        "ciclos": ciclos, "pts_rec": pts_rec, "pts_ok": pts_ok,
        "faltantes": faltantes, "timeouts": timeouts, "extras": extras,
        "tiempos": tiempos,
    }


class Lector(threading.Thread):
    def __init__(self, linea, intervalo, ruta_base, parar: threading.Event):
        super().__init__(daemon=True, name=f"lector-{linea['nombre']}")
        self.l = linea
        self.intervalo = intervalo
        self.ruta_base = ruta_base
        self.parar = parar
        self.plc = None
        self.lock = threading.Lock()
        self.st = {
            "linea": linea["nombre"], "ip": linea["ip"], "db": linea["db"],
            "conectado": False, "error": "", "ultima_lectura": None,
            "total_plc": None, "visto": None, "nuevas_sesion": 0, "perdidas": 0,
            "inconsistencias": 0, "desfase_s": None,
        }
        self.vivo = False      # True: el ciclo anterior leyo bien en esta conexion

    # -- estado (lo manda el writer a door_estado) --
    def estado(self):
        with self.lock:
            return dict(self.st)

    def _set(self, **kw):
        with self.lock:
            self.st.update(kw)

    # -- snap7 --
    def _conectar(self):
        self.plc = snap7.client.Client()
        self.plc.connect(self.l["ip"], self.l["rack"], self.l["slot"], self.l["puerto"])
        if not self.plc.get_connected():
            raise ConnectionError("no conecta")
        self._set(conectado=True, error="")
        self.vivo = False
        log.info("{}: conectado a {} (DB{})", self.l["nombre"], self.l["ip"], self.l["db"])

    def desconectar(self):
        try:
            if self.plc is not None:
                if self.plc.get_connected():
                    self.plc.disconnect()
                self.plc.destroy()
        except Exception:
            pass
        self.plc = None
        self._set(conectado=False)

    def _leer(self, start, size):
        out = bytearray()
        while size > 0:
            n = min(size, MAX_LECTURA)
            out += self.plc.db_read(self.l["db"], start, n)
            start += n
            size -= n
        return bytes(out)

    def _leer_registro(self, slot):
        """Lee un registro dos veces y exige que sean iguales (el PLC puede estar escribiendo)."""
        ofs = OFS_REG0 + slot * TAM_REG
        for _ in range(3):
            a = self._leer(ofs, TAM_REG)
            b = self._leer(ofs, TAM_REG)
            if a == b:
                return parse_registro(a)
            time.sleep(0.05)
        return None

    # -- bucle --
    def run(self):
        if self.l["db"] <= 0:
            self._set(error="Falta el numero de DB en site.toml")
            return
        espera = 5
        while not self.parar.is_set():
            try:
                if self.plc is None or not self.plc.get_connected():
                    self._conectar()
                    espera = 5
                    self._verificar_reset()
                self._ciclo()
                self.parar.wait(self.intervalo)
            except ErrorLayout as e:
                log.error("{}: {}", self.l["nombre"], e)
                self._set(error=str(e))
                self.desconectar()
                self.parar.wait(30)
            except Exception as e:
                msg = f"{type(e).__name__}: {e}"
                if self.estado()["error"] != msg:
                    log.warning("{}: {}", self.l["nombre"], msg)
                self._set(error=msg)
                self.desconectar()
                self.parar.wait(espera)
                espera = min(espera * 2, 60)
        self.desconectar()
        log.info("{}: lector detenido", self.l["nombre"])

    def cabecera(self):
        h = self._leer(OFS_IDX, 8)
        idx, ult = struct.unpack_from(">hh", h, 0)
        total = struct.unpack_from(">i", h, 4)[0]
        if not (0 <= idx < N_REG) or not (-1 <= ult < N_REG) or total < 0:
            raise ErrorLayout(
                f"DB{self.l['db']} no tiene el formato esperado (nIdx={idx}, nUltimo={ult}, "
                f"nTotalRegs={total}). Revisar numero de DB y que sea NO optimizado (v1.2).")
        return idx, ult, total

    def _verificar_reset(self):
        """Si el PLC reinicio el log (carga del DB, reset), vuelve a leer desde 0."""
        con = buffer.abrir(self.ruta_base)
        try:
            fila = con.execute("SELECT visto, fecha FROM estado WHERE linea=?",
                               (self.l["nombre"],)).fetchone()
            if not fila or fila["visto"] == 0:
                return
            _, _, total = self.cabecera()
            visto = fila["visto"]
            reiniciado = total < visto
            if not reiniciado and total - visto < N_REG:
                r = self._leer_registro((visto - 1) % N_REG)
                fecha = r["fecha"].isoformat() if r and r["fecha"] else None
                reiniciado = (r is None or r["nro"] != visto or fecha != fila["fecha"])
            if reiniciado:
                log.warning("{}: el log del PLC se reinicio, se relee desde 0", self.l["nombre"])
                con.execute("UPDATE estado SET visto=0, fecha=NULL WHERE linea=?",
                            (self.l["nombre"],))
                con.commit()
        finally:
            con.close()

    def _ciclo(self):
        _, _, total = self.cabecera()
        self._set(total_plc=total, ultima_lectura=datetime.now().isoformat(timespec="seconds"))
        con = buffer.abrir(self.ruta_base)
        try:
            fila = con.execute("SELECT visto, desfase FROM estado WHERE linea=?",
                               (self.l["nombre"],)).fetchone()
            visto = fila["visto"] if fila else 0
            desfase = fila["desfase"] if fila else None
            self._set(desfase_s=desfase, visto=visto)
            if total < visto:                      # reset del log en el PLC
                log.warning("{}: nTotalRegs bajo de {} a {} (reset del log)",
                            self.l["nombre"], visto, total)
                visto = 0
                con.execute("UPDATE estado SET visto=0, fecha=NULL WHERE linea=?",
                            (self.l["nombre"],))
                con.commit()
            if total == visto:
                if not fila:
                    con.execute("INSERT INTO estado (linea, visto) VALUES (?, 0)",
                                (self.l["nombre"],))
                    con.commit()
                self.vivo = True
                return

            desde = max(visto + 1, total - N_REG + 1)
            if desde > visto + 1:
                perdidas = desde - (visto + 1)
                log.warning("{}: se perdieron {} cunas (el buffer del PLC es de {})",
                            self.l["nombre"], perdidas, N_REG)
                with self.lock:
                    self.st["perdidas"] += perdidas

            # Desfase del reloj del PLC: se mide con una cuna que termino recien (estabamos
            # leyendo en vivo y aparecieron 1 o 2 nuevas): hora PC - hora PLC de esa cuna.
            if self.vivo and 0 < total - visto <= 2:
                r = self._leer_registro((total - 1) % N_REG)
                if r is not None and r["nro"] == total and r["fecha"] is not None:
                    nuevo = (datetime.now() - r["fecha"]).total_seconds()
                    if desfase is None or abs(nuevo - desfase) > 2:
                        if desfase is not None and abs(nuevo - desfase) > 300:
                            log.warning("{}: cambio el reloj del PLC (desfase {:.0f} -> {:.0f} s)",
                                        self.l["nombre"], desfase, nuevo)
                        desfase = nuevo
                        if fila:
                            con.execute("UPDATE estado SET desfase=? WHERE linea=?",
                                        (desfase, self.l["nombre"]))
                        self._set(desfase_s=desfase)

            ultimo_ok, fecha_ok = visto, None
            for nro in range(desde, total + 1):
                r = self._leer_registro((nro - 1) % N_REG)
                if r is None or r["nro"] != nro:
                    # El PLC lo esta escribiendo o no coincide: se reintenta en el proximo ciclo
                    with self.lock:
                        self.st["inconsistencias"] += 1
                    break
                self._guardar(con, r, desfase)
                ultimo_ok = nro
                fecha_ok = r["fecha"].isoformat() if r["fecha"] else None
            # Sin desfase todavia (primer arranque): quedan sin fecha_real y se completan
            # apenas se mide el desfase con una cuna en vivo.
            buffer.completar_fecha_real(con, self.l["nombre"], desfase)

            if ultimo_ok != visto or not fila:
                con.execute(
                    "INSERT INTO estado (linea, visto, fecha, desfase) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(linea) DO UPDATE SET visto=excluded.visto, fecha=excluded.fecha, "
                    "desfase=excluded.desfase",
                    (self.l["nombre"], ultimo_ok, fecha_ok, desfase))
            con.commit()
            self._set(visto=ultimo_ok)
            self.vivo = True
        finally:
            con.close()

    def _guardar(self, con, r, desfase):
        fecha = (r["fecha"] or datetime.now()).isoformat()
        leido = datetime.now().isoformat(timespec="seconds")
        if r["fecha"] is None:
            real = leido                       # fecha del PLC invalida
        elif desfase is None:
            real = None                        # se completa cuando se mida el desfase
        else:
            real = calc_fecha_real(r["fecha"].isoformat(), leido, desfase)
        cur = con.execute(
            "INSERT OR IGNORE INTO cunas (linea, nro, fecha, receta, total_ms, ciclos, faltantes,"
            " timeouts, extras, pts_rec, pts_ok, leido, fecha_real, sync)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
            (self.l["nombre"], r["nro"], fecha, r["receta"], r["total_ms"], r["ciclos"],
             r["faltantes"], r["timeouts"], r["extras"], json.dumps(r["pts_rec"]),
             json.dumps(r["pts_ok"]), leido, real))
        if cur.rowcount != 1:
            return
        cid = cur.lastrowid
        filas = [(cid, c + 1, p, ms) for c in range(N_CAB) for p, ms in enumerate(r["tiempos"][c])
                 if ms > 0]
        con.executemany("INSERT INTO puntos (cuna_id, cabezal, punto, ms) VALUES (?,?,?,?)", filas)
        with self.lock:
            self.st["nuevas_sesion"] += 1
        log.info("{}: cuna {} receta {} total {} ms, {} puntos, timeouts {}, faltantes {}",
                 self.l["nombre"], r["nro"], r["receta"], r["total_ms"], len(filas),
                 r["timeouts"], r["faltantes"])
