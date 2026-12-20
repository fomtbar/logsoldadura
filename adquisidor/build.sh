#!/usr/bin/env bash
#
# Genera el ejecutable del adquisidor logSoldadura y arma el paquete para llevar a la PC de
# adquisicion. Se corre desde Git Bash, parado en la raiz del proyecto:
#
#     ./build.sh                     build normal
#     ./build.sh --con-credenciales  incluye config/site.toml (TRAE LA PASSWORD)
#     ./build.sh --sin-tests         saltea los tests (no recomendado)
#     ./build.sh --version 5         fuerza el numero de version
#
# Deja:
#     release/logSoldadura_vN/          la carpeta lista para copiar
#     release/logSoldadura_vN.zip       la misma, comprimida
#
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$RAIZ"

PY=".venv/Scripts/python.exe"
[[ -f "$PY" ]] || PY="../.venv/Scripts/python.exe"     # venv comun en logSoldadura/
CON_CREDENCIALES=0
CORRER_TESTS=1
VERSION_FORZADA=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --con-credenciales) CON_CREDENCIALES=1; shift ;;
    --sin-tests)        CORRER_TESTS=0; shift ;;
    --version)          VERSION_FORZADA="${2:-}"; shift 2 ;;
    -h|--help)          sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "Opcion desconocida: $1  (probá --help)" >&2; exit 2 ;;
  esac
done

titulo() { printf '\n\033[1;36m== %s ==\033[0m\n' "$1"; }
ok()     { printf '  \033[32m✓\033[0m %s\n' "$1"; }
aviso()  { printf '  \033[33m!\033[0m %s\n' "$1"; }
morir()  { printf '\n\033[31mERROR: %s\033[0m\n' "$1" >&2; exit 1; }

# --------------------------------------------------------------- prerequisitos
titulo "Prerrequisitos"
[[ -f "$PY" ]] || morir "No existe $PY. Crear el entorno: py -m venv .venv && .venv/Scripts/python.exe -m pip install -r requirements.txt"
ok "python: $("$PY" -V 2>&1)"

if ! "$PY" -m PyInstaller --version >/dev/null 2>&1; then
  aviso "PyInstaller no esta instalado, instalandolo en .venv ..."
  "$PY" -m pip install -q --disable-pip-version-check pyinstaller || morir "No se pudo instalar PyInstaller"
fi
ok "pyinstaller: $("$PY" -m PyInstaller --version 2>&1 | tail -1)"

# Que no falte ninguna dependencia de runtime antes de congelar: un import roto
# aca es un exe que arranca y muere en planta.
"$PY" - <<'PYEOF' || morir "Falta alguna dependencia. Revisar: .venv/Scripts/python.exe -m pip install -r requirements.txt"
import importlib.util, sys
faltan = [m for m in ("pytds", "snap7", "loguru") if not importlib.util.find_spec(m)]
if faltan:
    print("  faltan modulos:", ", ".join(faltan)); sys.exit(1)
PYEOF
ok "dependencias de runtime presentes"

# ----------------------------------------------------------------------- tests
if [[ $CORRER_TESTS -eq 1 ]]; then
  titulo "Tests"
  "$PY" -m pytest -q tests || morir "Los tests fallan. Corregir antes de empaquetar (o usar --sin-tests bajo tu responsabilidad)."
  ok "todos los tests pasan"
else
  aviso "tests salteados por --sin-tests"
fi

# --------------------------------------------------------------------- version
titulo "Version"
if [[ -n "$VERSION_FORZADA" ]]; then
  VERSION="$VERSION_FORZADA"
else
  VERSION=$(( $(cat VERSION 2>/dev/null || echo 0) + 1 ))
fi
echo "$VERSION" > VERSION
NOMBRE="logSoldadura_v${VERSION}"
DEST="release/${NOMBRE}"
ok "version $VERSION  ->  $DEST"

# ----------------------------------------------------------------------- build
titulo "Compilando el ejecutable"
# El watchdog puede tener el exe tomado y bloquear el borrado del dist anterior.
if command -v taskkill >/dev/null 2>&1; then
  taskkill //F //IM logsold.exe >/dev/null 2>&1 || true
fi
rm -rf build dist "$DEST" "${DEST}.zip"
"$PY" -m PyInstaller logsold.spec --clean --noconfirm --log-level WARN \
  || morir "Fallo PyInstaller"
[[ -f "dist/logsold/logsold.exe" ]] || morir "PyInstaller no genero dist/logsold/logsold.exe"
ok "dist/logsold/logsold.exe"

# ------------------------------------------------------------------- humo
titulo "Prueba de humo del ejecutable"
# Que al menos arranque y resuelva sus imports. Se usa --help, que no toca red.
if ! ./dist/logsold/logsold.exe --help >/dev/null 2>&1; then
  morir "El ejecutable generado no arranca. Probar a mano: ./dist/logsold/logsold.exe --help"
fi
ok "el ejecutable arranca y responde --help"

# ------------------------------------------------------------------- empaquetado
titulo "Armando el paquete"
mkdir -p "$DEST"
cp -r dist/logsold/. "$DEST/"

mkdir -p "$DEST/config" "$DEST/sql"
cp config/site.example.toml  "$DEST/config/"
cp ../sql/*.sql              "$DEST/sql/"
cp ../README.md              "$DEST/"
ok "config de ejemplo, SQL y README"

if [[ $CON_CREDENCIALES -eq 1 ]]; then
  cp config/site.toml "$DEST/config/site.toml"
  aviso "site.toml INCLUIDO: el paquete contiene la password de la base de datos"
else
  ok "site.toml NO incluido (usar --con-credenciales si lo querés adentro)"
fi

# data/ y logs/ se generan solos en el primer arranque; no se copian
# para que la PC de destino arranque limpia.

# -------------------------------------------------------------- scripts de planta
# Los .ps1 y .cmd de operacion viven versionados en deploy/ y se copian tal cual.
# Antes se validan con el parser de PowerShell: un error de sintaxis en
# preparar_pc.ps1 o watchdog.ps1 se descubriria recien en la PC de planta.
titulo "Validando scripts de PowerShell"
for ps in deploy/preparar_pc.ps1 deploy/watchdog.ps1 deploy/control.ps1; do
  ruta_win="$(cygpath -w "$RAIZ/$ps")"
  salida=$(powershell.exe -NoProfile -Command "\
    \$t=\$null; \$e=\$null; \
    [System.Management.Automation.Language.Parser]::ParseFile('$ruta_win',[ref]\$t,[ref]\$e) | Out-Null; \
    \$e | ForEach-Object { 'linea ' + \$_.Extent.StartLineNumber + ': ' + \$_.Message }; \
    if ([IO.File]::ReadAllBytes('$ruta_win') | Where-Object { \$_ -gt 127 }) { 'tiene caracteres no ASCII (PS 5.1 los lee mal sin BOM)' }" 2>&1 | tr -d '\r')
  [[ -z "$salida" ]] || morir "$ps no es valido:"$'\n'"$salida"
  ok "$ps"
done

cp deploy/preparar_pc.ps1 deploy/watchdog.ps1 deploy/control.ps1 "$DEST/"
cp deploy/iniciar.cmd deploy/detener.cmd deploy/estado.cmd deploy/ver_log.cmd "$DEST/"
ok "preparar_pc.ps1, watchdog.ps1, control.ps1"
ok "iniciar.cmd, detener.cmd, estado.cmd, ver_log.cmd"

cat > "$DEST/correr.cmd" <<'EOF'
@echo off
rem Arranque MANUAL con la consola a la vista, para depurar (o en la laptop).
rem Si el servicio esta corriendo, esta instancia sale enseguida (solo puede
rem haber una): usar primero detener.cmd.
cd /d "%~dp0"
logsold.exe
echo.
echo El proceso termino. Presione una tecla para cerrar.
pause >nul
EOF

cat > "$DEST/diagnostico.cmd" <<'EOF'
@echo off
rem Diagnostico: base de datos (solo lectura), conexion a los PLC y ultima cuna.
cd /d "%~dp0"
echo ============================== BASE DE DATOS ==============================
logsold.exe testdb
echo.
echo ============================== CONEXION PLC ===============================
logsold.exe probe
echo.
echo ============================== ULTIMA CUNA ================================
logsold.exe leer
echo.
pause
EOF

cat > "$DEST/importar.cmd" <<'EOF'
@echo off
rem Importa historial a la base: arrastrar logsold.sqlite (o un CSV exportado)
rem sobre este archivo. No duplica: se puede repetir. Primero la base, despues CSV.
cd /d "%~dp0"
if "%~1"=="" (
  echo Uso: arrastrar logsold.sqlite o un .csv sobre importar.cmd
) else (
  logsold.exe importar "%~1"
)
pause
EOF

ok "correr.cmd, diagnostico.cmd, importar.cmd"

# --------------------------------------------------------------------- LEEME
cat > "$DEST/LEEME.txt" <<EOF
logSoldadura v${VERSION} - adquisidor DB_LogSold (US1/US2) hacia SQL Server
Generado: $(date '+%Y-%m-%d %H:%M')

Ver README.md (seccion "Adquisidor") para el detalle.

INSTALACION EN LA PC DE ADQUISICION
-----------------------------------
1. Descomprimir esta carpeta en C:\logSoldadura
   (fuera de Escritorio/Documentos: el servicio corre como SYSTEM).
2. Red. La PC necesita DOS caminos:
     - placa a la red de los PLC US (192.168.10.x): IP fija libre, SIN puerta de enlace
     - placa/Wi-Fi a la red de IT                 : con puerta de enlace (la unica)
3. Si no viene incluido, copiar config\site.example.toml a config\site.toml
   y completarlo (usuario/password SQL con rol door_escritor).
4. diagnostico.cmd : tiene que dar OK la base y los 2 PLC.
5. PowerShell como Administrador:
     cd C:\logSoldadura
     powershell -ExecutionPolicy Bypass -File .\preparar_pc.ps1
   (SOLO en la PC dedicada: apaga Windows Update y cambia la energia.
    En la laptop NO: usar correr.cmd.)
6. BIOS (MANUAL): Restore after AC Power Loss = Power On, ErP Ready = Disabled.
7. Reiniciar: sin iniciar sesion, el adquisidor tiene que estar corriendo.
   La web del servidor muestra "Adquisidor: <nombre de esta PC>".

OPERACION
---------
  iniciar.cmd       arranca el servicio
  detener.cmd       lo para de forma limpia (y no se relanza solo)
  estado.cmd        proceso, tarea, watchdog y log
  ver_log.cmd       log en vivo
  diagnostico.cmd   base, PLC y ultima cuna
  importar.cmd      importa logsold.sqlite / CSV viejos (arrastrar el archivo encima)
  correr.cmd        arranque manual con consola (detener el servicio antes)

  Si se cae la base, sigue leyendo y guarda en data\buffer.sqlite; cuando vuelve,
  manda todo solo. Si la PC esta apagada, el PLC guarda solo las ultimas 100 cunas
  por linea (unas 4 h): lo anterior se pierde.
EOF
ok "LEEME.txt"

echo "$VERSION" > "$DEST/VERSION.txt"
date '+%Y-%m-%d %H:%M' >> "$DEST/VERSION.txt"

# ------------------------------------------------------------------------- zip
titulo "Comprimiendo"
"$PY" - "$DEST" "${DEST}.zip" <<'PYEOF'
import shutil, sys, pathlib
origen, destino = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
shutil.make_archive(str(destino.with_suffix("")), "zip", origen.parent, origen.name)
PYEOF
ok "$(ls -lh "${DEST}.zip" | awk '{print $9, "(" $5 ")"}')"

# --------------------------------------------------------------------- resumen
titulo "Listo"
printf '  carpeta : %s\n' "$RAIZ/$DEST"
printf '  zip     : %s\n' "$RAIZ/${DEST}.zip"
printf '  tamano  : %s\n' "$(du -sh "$DEST" | cut -f1)"
printf '  archivos: %s\n' "$(find "$DEST" -type f | wc -l | tr -d ' ')"
echo
echo "  Copiar el zip a la PC de adquisicion, descomprimir y seguir LEEME.txt"
[[ $CON_CREDENCIALES -eq 1 ]] && printf '\n  \033[33mOJO: el paquete incluye la password de la base en config/site.toml\033[0m\n'
echo
