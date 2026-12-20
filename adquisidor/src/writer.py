"""Writer: vacia el buffer local hacia SQL Server. Unico hilo que habla con la base.

- Cada envio_s: manda las cunas pendientes (sync = 0), de a una por transaccion, y
  las marca enviadas recien despues del commit.
- Cada estado_s: actualiza door_estado (heartbeat que mira la web).
- Una vez por hora: poda del buffer local lo enviado hace mas de retencion_dias.
- Si la base no responde, reintenta con espera creciente (5 s -> 60 s). El lector
  sigue leyendo el PLC y guardando en el buffer: no se pierde nada.
"""
from __future__ import annotations

import threading
import time

from loguru import logger as log

from src import buffer
from src.door import Door, ErrorDb

LOTE = 50              # cunas por pasada (despues vuelve a mirar parada y estado)


class Writer(threading.Thread):
    def __init__(self, cfg_db: dict, general: dict, lectores, parar: threading.Event):
        super().__init__(daemon=True, name="writer")
        self.door = Door(cfg_db)
        self.g = general
        self.lectores = lectores
        self.parar = parar
        self.enviadas = 0
        self.ultimo_error = ""
        self._t_estado = 0.0
        self._t_poda = 0.0

    def run(self):
        espera = 5.0
        while not self.parar.is_set():
            try:
                if not self.door.conectado:
                    self.door.conectar()
                self.vaciar()
                ahora = time.monotonic()
                if ahora - self._t_estado >= self.g["estado_s"]:
                    self.enviar_estado()
                    self._t_estado = ahora
                if ahora - self._t_poda >= 3600:
                    self._podar()
                    self._t_poda = ahora
                if self.ultimo_error:
                    log.info("SQL Server: envio normalizado")
                    self.ultimo_error = ""
                espera = 5.0
                self.parar.wait(self.g["envio_s"])
            except ErrorDb as e:
                if str(e) != self.ultimo_error:
                    log.warning("{} (reintento en {:.0f} s; las cunas quedan en el buffer)", e, espera)
                    self.ultimo_error = str(e)
                self.door.desconectar()
                self.parar.wait(espera)
                espera = min(espera * 2, 60.0)
            except Exception:
                log.exception("writer: error inesperado")
                self.door.desconectar()
                self.parar.wait(30)
        self._ultimo_intento()

    def vaciar(self, max_lotes: int = 20) -> int:
        """Manda pendientes. Devuelve cuantas cunas envio."""
        total = 0
        con = buffer.abrir(self.g["buffer"])
        try:
            for _ in range(max_lotes):
                filas = buffer.pendientes(con, LOTE)
                if not filas:
                    break
                for c in filas:
                    nueva = self.door.enviar_cuna(c, buffer.puntos_de(con, c["id"]))
                    buffer.marcar_enviada(con, c["id"], c["fecha_real"])
                    con.commit()
                    total += 1
                    if nueva:
                        self.enviadas += 1
                if self.parar.is_set():
                    break
        finally:
            con.close()
        if total:
            log.debug("SQL Server: {} cunas enviadas", total)
        return total

    def enviar_estado(self) -> None:
        con = buffer.abrir(self.g["buffer"])
        try:
            pend = buffer.contar_pendientes(con)
        finally:
            con.close()
        filas = []
        for lec in self.lectores:
            e = lec.estado()
            e["pendientes"] = pend.get(e["linea"], 0)
            filas.append(e)
        self.door.enviar_estado(filas)

    def _podar(self) -> None:
        con = buffer.abrir(self.g["buffer"])
        try:
            n = buffer.podar(con, self.g["retencion_dias"])
            con.commit()
        finally:
            con.close()
        if n:
            log.info("buffer: {} cunas viejas ya enviadas eliminadas", n)

    def _ultimo_intento(self) -> None:
        """Al detenerse: un ultimo envio (corto) para no dejar nada pendiente sin necesidad."""
        try:
            if not self.door.conectado:
                self.door.conectar()
            self.vaciar(max_lotes=4)
            for lec in self.lectores:
                lec._set(conectado=False, error="adquisidor detenido")
            self.enviar_estado()
        except Exception as e:
            log.info("Al detener no se pudo vaciar el buffer ({}): se envia en el proximo arranque", e)
        finally:
            self.door.desconectar()
