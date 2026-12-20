@echo off
rem Arranque manual con la consola a la vista (desarrollo / laptop, con Python).
rem En la PC de planta se usa el correr.cmd del paquete (logsold.exe).
cd /d "%~dp0.."
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" main.py
) else (
  "..\.venv\Scripts\python.exe" main.py
)
pause
