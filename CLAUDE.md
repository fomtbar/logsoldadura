# CLAUDE.md: logSoldadura

Contexto para agentes que trabajen en esta carpeta. El detalle técnico está en `README.md`: leelo primero.

## Qué es
Log de soldadura de la línea US (PLC 1511T, `DB_LogSold` v1.2 en US1 DB30 y US2 DB28), llevado al servidor siguiendo los lineamientos de `C:\proyectosDev\scadaMtto`:
- `adquisidor/`: exe (PyInstaller) + watchdog. Hace PLC → buffer SQLite → SQL Server `Mantenimiento.[737d].door_*`. Hoy corre en la laptop con `correr.cmd`; todavía no hay PC de planta.
- `web/`: Docker en el servidor, puerto 3109. Lee `door_*` y TB-L. Escribe solo `door_set_recetas` (desde `/admin`, con clave).
- `sql/`: scripts de creación y permisos. **Los corre el usuario, no el agente.**

Viene de la app de pruebas `C:\proyectos\doorNuevo\Proyecto\LogSoldadura\PC` (Docker en la laptop).
**Esa app no se toca:** sigue siendo la referencia y el entorno de pruebas.

## Reglas (del usuario, obligatorias)
- **TB-L (SQL Server del cliente): solo lectura.** "Nunca escribas en la db, solo lectura."
  - Solo SELECT fijos con parámetros, `READ UNCOMMITTED` / `NOLOCK`.
  - Las credenciales viven solo en `web/infraestructura/.env` (servidor) o en el `config.ini` de la app de la laptop.
  - **Nunca** van en código, .md, planes, logs ni salidas de comandos: enmascarar al leer configs.
- **Escritura:** solo en `Mantenimiento.[737d]`, en tablas con prefijo `door_`. Cualquier cambio de esquema va como script nuevo en `sql/` (idempotente) para que lo corra el usuario.
- **Pruebas:** nunca contra la base real ni contra los PLC reales. Se usa:
  - SQL Server local descartable en Docker:
    ```
    docker run -d --name logsold-sqltest -e ACCEPT_EULA=Y -e MSSQL_SA_PASSWORD=Prueba_Local_123 -p 127.0.0.1:14333:1433 mcr.microsoft.com/mssql/server:2022-latest
    ```
    En Git Bash, `docker exec` con rutas necesita `MSYS_NO_PATHCONV=1`.
  - PLC simulados: `adquisidor/tests/sim_plc.py` (snap7 server; ver `--help`). Usa `bytearray`, no un array ctypes.
  - Al terminar, borrar contenedores, procesos y `.env` de prueba.
- Idioma: español. SCL sin acentos (si hay código PLC).
- Avisar siempre qué quedó probado y qué no; nada está probado contra producción hasta que lo despliegue el usuario.
- Lo nuevo se documenta en el `README.md` o en un `.md` propio.
- Simple y sólido antes que completo.

## Decisiones ya tomadas (no rediscutir sin motivo)
- **Idempotencia:** `UNIQUE (linea, nro, fecha_plc)` en `door_cunas`. Reenvíos y reimportaciones no duplican.
- **`fecha_real`:** se calcula como `fecha_plc + desfase` (PC − PLC). Solo se completa si es NULL, nunca se pisa.
- **Importación:** primero el SQLite de la laptop, después los CSV.
- **Heartbeat:** `door_estado.actualizado`. La web avisa si pasan más de 120 s (`ESTADO_MAX_S`).
- **Puertos:** web 3109; cerrojo de instancia única del adquisidor en 47831.
- **Variables de entorno:** `LOGSOLD_DB_PASSWORD` y `LOGSOLD_WATCHDOG`. En la web, `ADMIN_USUARIO` / `ADMIN_PASSWORD` (solo en el `.env`).
- **Usuario SQL:** el mismo de scadaMtto para el adquisidor y la web. Los roles de `sql/03` no se usan (decisión del usuario, 20/12).
- **Sets de cunas:** `door_set_recetas`; la receta vale para las dos líneas y está en un solo set. Se editan en `/admin`.
- **Informe:** rango máximo de 31 días, PDF hasta 5000 filas y emparejamiento por bloques (`web/app/emparejar.py`).

## Pendiente (al 26/12/2026)
1. El usuario corre `sql/01`, `02` y `05` (el `03` no se usa) y comprueba los permisos del usuario de scadaMtto.
2. Importar el historial (`copiar_base.bat` + `importar.cmd`).
3. Desplegar la web en el servidor (`web/deploy.sh`). No se probó en el servidor.
4. Correr el adquisidor en la laptop (`release/logSoldadura_v1`, `correr.cmd`).
5. **Verificar en `/secuencia` el emparejamiento panel → cuna** con una secuencia reciente. Hasta ahora dio 0 porque las secuencias probadas caían en horarios sin log.
6. PC de planta 24/7: los requisitos están en `README.md`, sección 2.
7. Probar `/informe` con la TB-L real: medir cuánto tarda un rango largo y confirmar los sets con producción.
8. Subir el repo a GitHub (privado). Todavía no tiene remoto.

## Comandos útiles
```bash
# venv comun en la raiz: .venv (python-tds, python-snap7, loguru, pymssql, pytest, pyinstaller)
cd adquisidor && ../.venv/Scripts/python.exe -m pytest -q tests     # tests unitarios
cd adquisidor && ./build.sh                                         # exe + release/logSoldadura_vN.zip
cd adquisidor && ../.venv/Scripts/python.exe main.py --config RUTA probe|leer|testdb|importar ARCHIVO
cd web && ./dev.sh build                                            # web local (necesita infraestructura/.env)
```
