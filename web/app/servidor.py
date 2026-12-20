"""Web LogSoldadura US (servidor): log de soldadura, analisis y secuencia del cliente.

Es la web de la app de pruebas (LogSoldadura/PC/logsold.py) sin el lector del PLC:
los datos los pone el adquisidor de planta en Mantenimiento.[737d].door_*.

SOLO LECTURA en todas las bases:
  - Mantenimiento: SELECT sobre door_* (consultas.py)
  - TB-L (cliente): SELECT con NOLOCK (tbl.py), igual que siempre

Configuracion por variables de entorno (infraestructura/.env, lo arma deploy.sh).
"""
import json
import logging
import os
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import analisis
import consultas as cq
import tbl

AQUI = os.path.dirname(os.path.abspath(__file__))
PUERTO = int(os.environ.get("PUERTO_INTERNO", "8080"))
ESTADO_MAX_S = int(os.environ.get("ESTADO_MAX_S", "120"))

logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("logsoldweb")

TBL = tbl.cargar_config()

PAGINAS = {"/": "index.html", "/index.html": "index.html",
           "/analisis": "analisis.html", "/analisis.html": "analisis.html",
           "/secuencia": "secuencia.html", "/secuencia.html": "secuencia.html"}


# Emparejar soldaduras del cliente con cunas de nuestro log (copiado de logsold.py).
# No alcanza con "la mas cercana en hora": la misma receta se repite cada auto (~1,5-2 min)
# y nuestra hora sale 0..2 min despues que la del cliente. Se alinean las dos listas de
# recetas en orden (como un diff): pares con la misma receta y nuestra hora entre
# -60 s y +240 s de la del cliente. Asi faltantes (receta 19, cortes) no corren el resto.
DT_MIN, DT_MAX = -60, 240
from datetime import timedelta  # noqa: E402
VENTANA = timedelta(minutes=20)


def _alinear(ev, cu):
    """LCS entre eventos del cliente y cunas. Devuelve {indice_evento: indice_cuna}."""
    n, m = len(ev), len(cu)
    ok = lambda i, j: (ev[i]["programa"] == cu[j]["receta"]
                       and DT_MIN <= (cu[j]["t"] - ev[i]["t"]).total_seconds() <= DT_MAX)
    L = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            L[i][j] = L[i + 1][j + 1] + 1 if ok(i, j) else max(L[i + 1][j], L[i][j + 1])
    par, i, j = {}, 0, 0
    while i < n and j < m:
        if ok(i, j) and L[i][j] == L[i + 1][j + 1] + 1:
            par[i] = j
            i += 1
            j += 1
        elif L[i + 1][j] >= L[i][j + 1]:
            i += 1
        else:
            j += 1
    return par, len(par)


def cuna_del_evento(b, linea, puesto, id_sec, fecha):
    """Cuna del log que corresponde a la soldadura id_sec del cliente. None si no se encuentra."""
    if not fecha or id_sec is None:
        return None
    t = datetime.fromisoformat(str(fecha))
    ev = tbl.eventos(TBL, puesto, t - VENTANA, t + VENTANA)
    for e in ev:
        e["t"] = e["fecha"]
    filas = b.q(f"""SELECT c.id, {cq.FECHA} f, c.receta, c.timeouts, c.faltantes FROM {cq.T_CUNAS} c WITH (NOLOCK)
                    WHERE c.linea = %s AND {cq.FECHA} BETWEEN %s AND %s ORDER BY {cq.FECHA}, c.id""",
                [linea, t - VENTANA, t + VENTANA + timedelta(seconds=DT_MAX)])
    cu = [{"id": r["id"], "t": r["f"], "receta": r["receta"],
           "timeouts": r["timeouts"], "faltantes": r["faltantes"]} for r in filas]
    if not ev or not cu:
        return None
    par, n_par = _alinear(ev, cu)
    k = next((i for i, e in enumerate(ev) if e["id_sec"] == id_sec), None)
    if k is None or k not in par:
        return None
    c = cu[par[k]]
    return {"id": c["id"], "dif_s": round((c["t"] - t).total_seconds()),
            "timeouts": c["timeouts"], "faltantes": c["faltantes"],
            # cuantas soldaduras del cliente en +-20 min se pudieron emparejar
            "emparejadas": f"{n_par}/{len(ev)}"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _enviar(self, codigo, cuerpo, tipo="application/json; charset=utf-8", extra=None):
        datos = cuerpo.encode("utf-8") if isinstance(cuerpo, str) else cuerpo
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(datos)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(datos)

    def _json(self, obj, codigo=200):
        self._enviar(codigo, json.dumps(obj, ensure_ascii=False, default=str))

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path in PAGINAS:
                with open(os.path.join(AQUI, "web", PAGINAS[u.path]), "rb") as f:
                    return self._enviar(200, f.read(), "text/html; charset=utf-8")
            if u.path == "/api/health":
                try:
                    with cq.Base() as b:
                        n = cq.salud(b)
                    return self._json({"ok": True, "base": "arriba", "lineas": n})
                except Exception as e:
                    log.error("health: la base no responde: %s", e)
                    # 503: el proceso esta sano, quien no responde es la base
                    return self._json({"ok": False, "base": "caida"}, 503)
            if u.path in ("/api/sec/estado", "/api/sec/buscar"):
                with cq.Base() as b:
                    try:
                        if u.path == "/api/sec/estado":
                            res = tbl.estado(TBL)
                        else:
                            sec = int(q.get("sec", [""])[0])
                            orden = q.get("orden", [""])[0]
                            lector = q.get("lector", [""])[0]
                            if not lector.isalnum():
                                lector = None
                            res = tbl.buscar(TBL, sec, int(orden) if orden else None, lector)
                            for pn in res["paneles"]:
                                pn["cuna"] = cuna_del_evento(b, pn["linea"], pn["puesto"], pn.get("id_sec"),
                                                             pn["fecha"])
                    except tbl.SinConexion as e:
                        return self._json({"sin_conexion": True, "error": str(e)})
                    res["recetas"] = cq.recetas(b)
                return self._json(res)
            if u.path == "/api/analisis/fuentes":
                # En el servidor la unica fuente es la base. Los CSV viejos se importan
                # con el adquisidor ('logsold importar archivo.csv').
                return self._json({"csv": []})
            if u.path == "/api/analisis":
                g = lambda k: q.get(k, [""])[0]
                with cq.Base() as b:
                    cunas = analisis.cargar_base(b.q, cq.ESQUEMA, g("desde"), g("hasta"))
                    nombres = cq.recetas(b)
                    todas = [f["linea"] for f in b.q(f"SELECT DISTINCT linea FROM {cq.T_CUNAS} WITH (NOLOCK)")]
                res = analisis.analizar(cunas, g("linea"), g("receta"), g("desde"), g("hasta"))
                # Las cunas vienen prefiltradas por fecha: las lineas sin cunas en el rango
                # se agregan vacias, como en la app de pruebas (que cargaba toda la base).
                for l in todas:
                    if l not in res["lineas"]:
                        res["lineas"].append(l)
                        if not g("linea") or g("linea") == l:
                            res["resultado"][l] = {"n": 0}
                res["lineas"].sort()
                res["resultado"] = dict(sorted(res["resultado"].items()))
                res["recetas_nombres"] = nombres
                return self._json(res)
            if u.path == "/api/estado":
                with cq.Base() as b:
                    est = cq.estado(b, ESTADO_MAX_S)
                    rec = cq.recetas(b)
                return self._json({"lineas": est, "recetas": rec,
                                   "ahora": datetime.now().isoformat(timespec="seconds")})
            rutas = {"/api/resumen": cq.q_resumen, "/api/mapa": cq.q_mapa, "/api/serie": cq.q_serie,
                     "/api/cunas": cq.q_cunas, "/api/cuna": cq.q_cuna}
            if u.path in rutas:
                with cq.Base() as b:
                    return self._json(rutas[u.path](b, q))
            if u.path == "/api/export.csv":
                with cq.Base() as b:
                    txt = cq.q_csv(b, q)
                nombre = f"logsold_{datetime.now():%Y%m%d_%H%M}.csv"
                return self._enviar(200, "\ufeff" + txt, "text/csv; charset=utf-8",
                                    {"Content-Disposition": f'attachment; filename="{nombre}"'})
            self._enviar(404, '{"error":"no existe"}')
        except cq.SinBase as e:
            log.error("base Mantenimiento: %s", e)
            self._json({"error": f"sin conexion a la base: {e}"}, 503)
        except Exception as e:
            log.exception("web: %s", self.path)
            self._json({"error": str(e)}, 500)


def main():
    srv = ThreadingHTTPServer(("0.0.0.0", PUERTO), Handler)
    log.info("Web LogSoldadura en el puerto %d (base %s/%s, esquema %s, TB-L %s)", PUERTO,
             os.environ.get("DB_HOST"), os.environ.get("DB_NOMBRE"), cq.ESQUEMA,
             TBL["servidor"] if TBL else "sin configurar")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
