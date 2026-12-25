# -*- mode: python ; coding: utf-8 -*-
import os
from importlib.util import find_spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve().parent.parent

datas = [
    (str(ROOT / "dist"), "."),
]
binaries = []
hiddenimports = ["fitz", "pypdf", "pytesseract", "webview"]

# Hugging Face is optional because torch is large. If it is installed in the
# build environment, include it so the packaged provider remains available.
for package in ("transformers", "torch"):
    if find_spec(package) is not None:
        package_datas, package_binaries, package_hiddenimports = collect_all(package)
        datas += package_datas
        binaries += package_binaries
        hiddenimports += package_hiddenimports

a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

common = dict(
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

if os.name == "nt":
    # Windows users receive one portable EXE.
    exe = EXE(
        pyz, a.scripts, a.binaries, a.datas, [],
        name="LokalesRAG", runtime_tmpdir=None, **common
    )
else:
    # Linux packages distribute the onedir bundle through Flatpak/Snap.
    exe = EXE(
        pyz, a.scripts, [], exclude_binaries=True,
        name="LokalesRAG", **common
    )
    coll = COLLECT(
        exe, a.binaries, a.datas,
        strip=False, upx=False, upx_exclude=[], name="LokalesRAG",
    )
