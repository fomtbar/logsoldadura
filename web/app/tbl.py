"""Consultas a la base del cliente (SQL Server TB-L) para la pagina /secuencia.

SOLO LECTURA: solo SELECT fijos con parametros, aislamiento READ UNCOMMITTED + NOLOCK
(no bloquea nada del sistema del cliente). Nunca se hace COMMIT.
Si no hay red o falla el login, las funciones lanzan SinConexion y la web muestra
"sin conexion a db"; el resto del sistema sigue igual.
"""
import os

try:
    import pymssql
except ImportError:          # sin la libreria: la pagina dice sin conexion
    pymssql = None


class SinConexion(Exception):
    pass


def cargar_config():
    """Config de TB-L desde variables de entorno (las arma deploy.sh en infraestructura/.env).
    Devuelve None si no hay TBL_HOST: la pagina /secuencia dice "sin conexion" y el resto sigue."""
    servidor = os.environ.get("TBL_HOST", "").strip()
    if not servidor:
        return None
    # TBL_PUESTOS = "DL02=US1,DR02=US2" -> {"DL02": "US1", "DR02": "US2"}
    puestos = {}
    for par in os.environ.get("TBL_PUESTOS", "DL02=US1,DR02=US2").split(","):
        if "=" in par:
            k, v = par.split("=", 1)
            puestos[k.strip().upper()] = v.strip().upper()
    return {
        "servidor": servidor,
        "puerto": int(os.environ.get("TBL_PUERTO", "1433")),
        "base": os.environ.get("TBL_NOMBRE", "TB-L").strip(),
        "usuario": os.environ.get("TBL_USUARIO", "").strip(),
        "clave": os.environ.get("TBL_PASSWORD", ""),
        "puestos": puestos or {"DL02": "US1", "DR02": "US2"},
        # Lector de la secuencia real del cliente (H). Hay otro (X) con su propia numeracion.
        "lector": os.environ.get("TBL_LECTOR", "H").strip().upper()[:2],
        "lector_stock": os.environ.get("TBL_LECTOR_STOCK", "X").strip().upper()[:2],
        "ciclo": int(os.environ.get("TBL_CICLO", "1000")),   # 0..999
    }


def _con(c):
    if pymssql is None:
        raise SinConexion("falta la libreria pymssql")
    if not c or not c["servidor"]:
        raise SinConexion("sin TBL_HOST en la configuracion (.env)")
    try:
        con = pymssql.connect(server=c["servidor"], port=c["puerto"], user=c["usuario"],
                              password=c["clave"], database=c["base"],
                              login_timeout=5, timeout=15, as_dict=True)
    except Exception as e:
        raise SinConexion(str(e).splitlines()[0][:200])
    cur = con.cursor()
    cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
    return con, cur


def _lista(puestos):
    # Los puestos vienen de config.ini (no del usuario web); igual se validan
    ps = [p for p in puestos if p.isalnum()]
    return ", ".join(f"'{p}'" for p in ps)


def _iso(v):
    return v.isoformat(sep=" ", timespec="seconds") if v is not None and hasattr(v, "isoformat") else v


def estado(c):
    """Secuencia actual del cliente y la ultima soldada por cada linea (solo lector del cliente)."""
    con, cur = _con(c)
    try:
        cur.execute("""SELECT TOP 1 ID_OrdenCliente, Secuencia, Fecha_Secuencia
                       FROM dbo.Orden_Produccion WITH (NOLOCK)
                       WHERE Lector = %s
                       ORDER BY ID_OrdenCliente DESC""", (c["lector"],))
        cli = cur.fetchone()
        # Ultimo evento de soldadura de cada puesto, por lector (cliente H y stock X).
        # Se mira solo lo reciente (ultimos 20000 eventos) para que sea liviano.
        cur.execute(f"""
            SELECT ps.Puesto, op.Lector, op.ID_OrdenCliente, op.Secuencia, ps.Fecha, ps.Resultado, ps.Programa
            FROM dbo.Produccion_Secuencia ps WITH (NOLOCK)
            JOIN dbo.Orden_Produccion op WITH (NOLOCK) ON op.ID_OrdenProduccion = ps.ID_OrdenProduccion
            WHERE ps.ID_Secuencia IN (
                SELECT MAX(p2.ID_Secuencia)
                FROM dbo.Produccion_Secuencia p2 WITH (NOLOCK)
                JOIN dbo.Orden_Produccion o2 WITH (NOLOCK) ON o2.ID_OrdenProduccion = p2.ID_OrdenProduccion
                WHERE p2.Resultado IS NOT NULL AND p2.Puesto IN ({_lista(c['puestos'])})
                  AND o2.Lector IN (%s, %s)
                  AND p2.ID_Secuencia > (SELECT MAX(ID_Secuencia) - 20000 FROM dbo.Produccion_Secuencia WITH (NOLOCK))
                GROUP BY p2.Puesto, o2.Lector)""", (c["lector"], c["lector_stock"]))
        filas = cur.fetchall()
        # Ultima de stock por puesto (se compara la hora con la ultima H del mismo puesto)
        stock = {}
        for f in filas:
            if (f["Lector"] or "").strip() == c["lector_stock"]:
                stock[f["Puesto"].strip()] = f
        lineas = []
        for f in filas:
            if (f["Lector"] or "").strip() != c["lector"]:
                continue
            x = stock.get(f["Puesto"].strip())
            lineas.append({
                "stock": {"secuencia": x["Secuencia"], "orden": x["ID_OrdenCliente"],
                          "fecha": _iso(x["Fecha"]), "resultado": x["Resultado"],
                          "programa": x["Programa"],
                          # haciendo stock = la ultima soldadura del puesto es de stock
                          "activo": x["Fecha"] > f["Fecha"]} if x else None,
                "linea": c["puestos"].get(f["Puesto"].strip(), f["Puesto"]),
                "puesto": f["Puesto"].strip(),
                "orden": f["ID_OrdenCliente"], "secuencia": f["Secuencia"],
                "fecha": _iso(f["Fecha"]), "resultado": f["Resultado"], "programa": f["Programa"],
                # Secuencias del cliente entre la suya y la nuestra (vuelve a 0 despues de 999)
                "atras": (cli["Secuencia"] - f["Secuencia"]) % c["ciclo"] if cli else None,
            })
        lineas.sort(key=lambda x: x["linea"])
        return {
            "cliente": {"orden": cli["ID_OrdenCliente"], "secuencia": cli["Secuencia"],
                        "fecha": _iso(cli["Fecha_Secuencia"])} if cli else None,
            "lineas": lineas,
        }
    finally:
        con.close()


def buscar(c, secuencia, orden=None, lector=None):
    """Paneles de una secuencia con su soldadura (linea, receta, resultado, hora).
    lector: el del cliente (H) o el de stock (X, cargado aca). Cada uno tiene su numeracion.
    La secuencia se repite (ciclo): se devuelven las ultimas 8 ordenes con ese numero
    de ese lector para elegir, y por defecto se muestra la mas reciente."""
    lector = (lector or c["lector"]).strip().upper()[:2]
    con, cur = _con(c)
    try:
        cur.execute("""SELECT TOP 8 ID_OrdenCliente, MIN(Lector) AS Lector, MIN(Fecha_Secuencia) AS Fecha
                       FROM dbo.Orden_Produccion WITH (NOLOCK)
                       WHERE Secuencia = %s AND Lector = %s
                       GROUP BY ID_OrdenCliente
                       ORDER BY ID_OrdenCliente DESC""", (secuencia, lector))
        cands = [{"orden": f["ID_OrdenCliente"], "lector": (f["Lector"] or "").strip(),
                  "fecha": _iso(f["Fecha"])} for f in cur.fetchall()]
        if not cands:
            return {"candidatas": [], "orden": None, "secuencia": secuencia, "lector": lector, "paneles": []}
        if orden is None or orden not in [x["orden"] for x in cands]:
            orden = cands[0]["orden"]          # la mas reciente de ese lector
        cur.execute(f"""
            SELECT op.ID_OrdenProduccion, op.Puesto, op.Referencia, op.Mano, op.Posicion, op.Orden,
                   op.SD, op.Suffix, ps.ID_Secuencia, ps.Fecha, ps.Resultado, ps.Programa
            FROM dbo.Orden_Produccion op WITH (NOLOCK)
            LEFT JOIN dbo.Produccion_Secuencia ps WITH (NOLOCK)
                   ON ps.ID_OrdenProduccion = op.ID_OrdenProduccion AND ps.Resultado IS NOT NULL
            WHERE op.ID_OrdenCliente = %s AND op.Puesto IN ({_lista(c['puestos'])})
            ORDER BY op.Puesto, op.Orden, ps.ID_Secuencia""", (orden,))
        pan = []
        for f in cur.fetchall():
            p = f["Puesto"].strip()
            pan.append({
                "linea": c["puestos"].get(p, p), "puesto": p,
                "id_op": f["ID_OrdenProduccion"], "referencia": (f["Referencia"] or "").strip(),
                "mano": (f["Mano"] or "").strip(), "posicion": (f["Posicion"] or "").strip(),
                "orden_puesto": f["Orden"], "sd": (f["SD"] or "").strip(),
                "fecha": _iso(f["Fecha"]), "resultado": (f["Resultado"] or "").strip() or None,
                "programa": f["Programa"], "id_sec": f["ID_Secuencia"],
            })
        return {"candidatas": cands, "orden": orden, "secuencia": secuencia, "lector": lector, "paneles": pan}
    finally:
        con.close()


def eventos(c, puesto, ini, fin):
    """Soldaduras de un puesto entre dos horas (datetime), en orden. Para emparejar con el log."""
    con, cur = _con(c)
    try:
        cur.execute("""SELECT ID_Secuencia, Fecha, Programa, Resultado
                       FROM dbo.Produccion_Secuencia WITH (NOLOCK)
                       WHERE Puesto = %s AND Resultado IS NOT NULL AND Fecha BETWEEN %s AND %s
                       ORDER BY Fecha, ID_Secuencia""", (puesto, ini, fin))
        return [{"id_sec": f["ID_Secuencia"], "fecha": f["Fecha"], "programa": f["Programa"]}
                for f in cur.fetchall()]
    finally:
        con.close()


def eventos_rango(c, puestos, ini, fin):
    """Soldaduras de los puestos entre ini y fin (datetime, fin excluido), con la secuencia,
    la orden y el panel de cada una. Todos los lectores (cliente y stock): las cunas del
    log son fisicas y hay que emparejarlas con todo lo que se soldo. Para /informe."""
    con, cur = _con(c)
    try:
        cur.execute(f"""
            SELECT ps.ID_Secuencia, ps.Puesto, ps.Fecha, ps.Resultado, ps.Programa,
                   op.ID_OrdenCliente, op.Secuencia, op.Lector, op.Referencia, op.Mano, op.Posicion
            FROM dbo.Produccion_Secuencia ps WITH (NOLOCK)
            JOIN dbo.Orden_Produccion op WITH (NOLOCK) ON op.ID_OrdenProduccion = ps.ID_OrdenProduccion
            WHERE ps.Puesto IN ({_lista(puestos)}) AND ps.Resultado IS NOT NULL
              AND ps.Fecha >= %s AND ps.Fecha < %s
            ORDER BY ps.Fecha, ps.ID_Secuencia""", (ini, fin))
        out = []
        for f in cur.fetchall():
            p = f["Puesto"].strip()
            out.append({"id_sec": f["ID_Secuencia"], "puesto": p, "linea": c["puestos"].get(p, p),
                        "fecha": f["Fecha"], "resultado": (f["Resultado"] or "").strip(),
                        "programa": f["Programa"], "orden": f["ID_OrdenCliente"],
                        "secuencia": f["Secuencia"], "lector": (f["Lector"] or "").strip(),
                        "referencia": (f["Referencia"] or "").strip(),
                        "lado": f"{(f['Mano'] or '').strip()} {(f['Posicion'] or '').strip()}".strip()})
        return out
    finally:
        con.close()
