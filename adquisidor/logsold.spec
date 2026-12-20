# -*- mode: python ; coding: utf-8 -*-
"""Spec de PyInstaller para el adquisidor logSoldadura (copiado de scadaMtto).

Modo onedir (no onefile): arranca mas rapido bajo el watchdog, no deja basura en
%TEMP% y permite mirar que hay adentro cuando algo falla en planta.
Se invoca desde build.sh, que ademas arma la carpeta de distribucion.
"""
from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules

# Los subcomandos importan tarde, adentro de funciones: el analisis estatico no los ve.
ocultos = [
    "src.lector", "src.writer", "src.door", "src.importar",
    *collect_submodules("pytds"),
    *collect_submodules("snap7"),
]
binarios = collect_dynamic_libs("snap7")

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=binarios,
    datas=[],
    hiddenimports=ocultos,
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "tkinter", "numpy", "PIL", "cv2", "matplotlib", "pandas",
        "PyQt5", "PyQt6", "PySide2", "PySide6", "pytest", "IPython",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="logsold",
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=True,                 # el watchdog la oculta; a mano se ve el log en vivo
    disable_windowed_traceback=False, argv_emulation=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="logsold")
