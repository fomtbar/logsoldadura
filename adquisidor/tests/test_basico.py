"""Tests unitarios (sin PLC ni SQL Server). Correr: python -m pytest -q tests"""
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src import buffer                                   # noqa: E402
from src.config import ErrorConfig, cargar              # noqa: E402
from src.fechas import calc_fecha_real, desfase_min     # noqa: E402
from src.lector import TAM_REG, parse_registro          # noqa: E402
from sim_plc import registro                            # noqa: E402


def test_parse_registro_ida_y_vuelta():
    f = datetime(2014, 4, 11, 0, 14, 15, 559908)
    r = parse_registro(registro(42, f, 6))
    assert len(registro(42, f, 6)) == TAM_REG
    assert r["nro"] == 42 and r["receta"] == 6 and r["fecha"] == f
    assert r["pts_rec"] == [8, 7, 4, 4]
    assert len(r["tiempos"]) == 4 and all(len(x) == 15 for x in r["tiempos"])
    assert r["tiempos"][0][8] == 0          # fuera de la receta: sin tiempo


def test_fecha_invalida_del_plc_da_none():
    b = bytearray(registro(1, datetime(2020, 1, 1), 1))
    b[6] = 13                               # mes 13
    assert parse_registro(bytes(b))["fecha"] is None


def test_calc_fecha_real():
    # PLC 12 anios atrasado, leida 10 min despues de soldada
    assert calc_fecha_real("2014-01-01T10:00:00", "2026-01-01T10:10:00", 378691200.0) == "2026-01-01T10:00:00"
    # sin desfase: la hora de lectura
    assert calc_fecha_real("2014-01-01T10:00:00", "2026-01-01T10:10:00", None) == "2026-01-01T10:10:00"
    # nunca despues de leida
    assert calc_fecha_real("2014-01-01T10:20:00", "2026-01-01T10:10:00", 378691200.0) == "2026-01-01T10:10:00"


def test_desfase_min():
    d = desfase_min([("US1", "2014-01-01T10:00:00", "2026-01-01T10:00:05"),
                     ("US1", "2014-01-01T11:00:00", "2026-01-01T12:00:00")])
    assert d["US1"] == pytest.approx((datetime(2026, 1, 1, 10, 0, 5) - datetime(2014, 1, 1, 10)).total_seconds())


def test_buffer_sync(tmp_path):
    ruta = str(tmp_path / "b.sqlite")
    buffer.crear(ruta)
    con = buffer.abrir(ruta)
    con.execute("INSERT INTO cunas (linea,nro,fecha,receta,total_ms,ciclos,faltantes,timeouts,extras,"
                "pts_rec,pts_ok,leido,fecha_real) VALUES ('US1',1,'2014-01-01T10:00:00',1,1,1,0,0,0,'[]','[]',"
                "'2026-01-01T10:10:00',NULL)")
    cid = con.execute("SELECT id FROM cunas").fetchone()[0]
    assert len(buffer.pendientes(con, 10)) == 1
    buffer.marcar_enviada(con, cid, None)
    assert len(buffer.pendientes(con, 10)) == 0
    # se calcula fecha_real despues de enviada: vuelve a quedar pendiente
    assert buffer.completar_fecha_real(con, "US1", 378691200.0) == 1
    p = buffer.pendientes(con, 10)
    assert len(p) == 1 and p[0]["fecha_real"] == "2026-01-01T10:00:00"
    # si fecha_real cambia mientras se envia, no se marca enviada con el valor viejo
    buffer.marcar_enviada(con, cid, None)
    assert len(buffer.pendientes(con, 10)) == 1
    buffer.marcar_enviada(con, cid, "2026-01-01T10:00:00")
    assert len(buffer.pendientes(con, 10)) == 0
    con.close()


def _site(tmp_path, texto):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "site.toml").write_text(texto, encoding="utf-8")
    return tmp_path


BASE = """
[linea.US1]
ip = "192.168.10.1"
db = 30
[db]
servidor = "x"
base = "Mantenimiento"
usuario = "u"
password = "p"
"""


def test_config_ok(tmp_path, monkeypatch):
    monkeypatch.delenv("LOGSOLD_DB_PASSWORD", raising=False)
    c = cargar(_site(tmp_path, BASE))
    assert c["db"]["esquema"] == "737d" and c["lineas"][0]["puerto"] == 102


def test_config_password_por_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("LOGSOLD_DB_PASSWORD", "de_env")
    c = cargar(_site(tmp_path, BASE.replace('password = "p"', 'password = "poner-aca"')))
    assert c["db"]["password"] == "de_env"


@pytest.mark.parametrize("cambio", [
    ('esquema', 'password = "p"\nesquema = "737d]; DROP TABLE x--"'),
    ('password', 'password = "poner-aca"'),
])
def test_config_invalida(tmp_path, monkeypatch, cambio):
    monkeypatch.delenv("LOGSOLD_DB_PASSWORD", raising=False)
    with pytest.raises(ErrorConfig):
        cargar(_site(tmp_path, BASE.replace('password = "p"', cambio[1])))
