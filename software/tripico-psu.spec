# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the TriPico PSU host application (onedir layout).

Build with:
    pyinstaller --noconfirm tripico-psu.spec
"""

from pathlib import Path

SOFTWARE_DIR = Path(SPECPATH).resolve()

datas = [
    (str(SOFTWARE_DIR / "tripico-psu_config.yaml"), "."),
    (str(SOFTWARE_DIR / "validation_schema.yaml"), "."),
    (str(SOFTWARE_DIR / "examples"), "examples"),
]

hiddenimports = [
    "matplotlib.backends.backend_tkagg",
    "matplotlib.backends.backend_agg",
    # Pillow's native Tk bridge imports this helper at runtime.
    "PIL._tkinter_finder",
    # pyserial resolves its platform backend lazily.
    "serial.serialposix",
    "serial.tools.list_ports",
    "serial.tools.list_ports_linux",
]

# Keep the bundle as small as is safely possible.
excludes = [
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "wx",
    "IPython",
    "jupyter",
    "notebook",
    "nbconvert",
    "nbformat",
    "pytest",
    "sphinx",
    "tornado",
    "zmq",
    "sqlalchemy",
    "PIL.ImageQt",
]

a = Analysis(
    [str(SOFTWARE_DIR / "cli.py")],
    pathex=[str(SOFTWARE_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="tripico-psu",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    # Console kept on purpose: the YAML runner streams progress to stdout and
    # tracebacks must stay visible when launched from a terminal.
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="tripico-psu",
)
