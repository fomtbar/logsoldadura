"""Configuracion del adquisidor: config/site.toml (de ESTA maquina, no se versiona).

La password de la base puede ir en site.toml o en la variable de entorno
LOGSOLD_DB_PASSWORD, que tiene prioridad.
"""
from __future__ import annotations

import os
import re
import sys
import tomllib
from pathlib import Path

ENV_PASSWORD = "LOGSOLD_DB_PASSWORD"

# El esquema se interpola en el SQL (no se puede parametrizar): se valida.
# Permite empezar con digito porque el esquema real es [737d].
_RE_ESQUEMA = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_RE_LINEA = re.compile(r"^[A-Za-z0-9_]{1,10}$")


class ErrorConfig(Exception):
    """Configuracion invalida: reintentar no lo arregla."""


def raiz_por_defecto() -> Path:
    """Carpeta donde esta config/: junto al exe empaquetado, o la del proyecto."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def cargar(raiz: Path) -> dict:
    ruta = raiz / "config" / "site.toml"
    if not ruta.exists():
        raise ErrorConfig(f"No existe {ruta}. Copiar config/site.example.toml a site.toml y completarlo.")
    try:
        with open(ruta, "rb") as f:
            t = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ErrorConfig(f"{ruta}: TOML invalido: {e}") from e

    g = t.get("general", {})
    general = {
        "intervalo_s": float(g.get("intervalo_s", 2.0)),     # lectura de cabecera de cada PLC
        "envio_s": float(g.get("envio_s", 5.0)),             # cada cuanto se vacia el buffer
        "estado_s": float(g.get("estado_s", 30.0)),          # heartbeat a door_estado
        "retencion_dias": int(g.get("retencion_dias", 90)),  # buffer local ya enviado
        "buffer": str(raiz / g.get("buffer", "data/buffer.sqlite")),
        "nivel_log": str(g.get("nivel_log", "INFO")),
    }

    lineas = []
    for nombre, l in (t.get("linea") or {}).items():
        if not _RE_LINEA.match(nombre):
            raise ErrorConfig(f"Nombre de linea invalido: {nombre!r} (letras/digitos, max 10)")
        try:
            lineas.append({
                "nombre": nombre,
                "ip": str(l["ip"]).strip(),
                "db": int(l.get("db", 0)),
                "rack": int(l.get("rack", 0)),
                "slot": int(l.get("slot", 1)),
                "puerto": int(l.get("puerto", 102)),
                "activa": bool(l.get("activa", True)),
            })
        except KeyError as e:
            raise ErrorConfig(f"[linea.{nombre}] falta {e}") from e
    if not lineas:
        raise ErrorConfig("site.toml no tiene ninguna seccion [linea.XXX]")

    d = t.get("db")
    if not d:
        raise ErrorConfig("site.toml no tiene la seccion [db]")
    esquema = str(d.get("esquema", "737d"))
    if not _RE_ESQUEMA.match(esquema):
        raise ErrorConfig(f"[db] esquema invalido: {esquema!r}")
    password = os.environ.get(ENV_PASSWORD) or d.get("password", "")
    if not password or password == "poner-aca":
        raise ErrorConfig(f"Falta la password de la base: [db] password en site.toml o la variable {ENV_PASSWORD}")
    for k in ("servidor", "base", "usuario"):
        if not d.get(k):
            raise ErrorConfig(f"[db] falta {k}")
    db = {
        "servidor": str(d["servidor"]),
        "puerto": int(d.get("puerto", 1433)),
        "base": str(d["base"]),
        "esquema": esquema,
        "usuario": str(d["usuario"]),
        "password": password,
        "timeout_s": float(d.get("timeout_s", 20.0)),
    }
    return {"general": general, "lineas": lineas, "db": db}
