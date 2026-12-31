# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec — JARVIS Tactical Clean HUD v3.5.0 (MIT, MaxFabio Baere)
# Public installer build: excludes personal avatar/voice files (dani_avatar.*)

from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH).resolve().parent

web_datas = []
web_root = root / "web"
for fpath in sorted(web_root.rglob("*")):
    if not fpath.is_file():
        continue
    rel = fpath.relative_to(web_root)
    rel_low = rel.as_posix().lower()
    # Explicitly omit personal avatar model & loader from public installer builds
    if "dani_avatar" in rel_low or "dani" in fpath.name.lower():
        continue
    dest_dir = str(Path("web") / rel.parent) if str(rel.parent) != "." else "web"
    web_datas.append((str(fpath), dest_dir))

datas = web_datas + [
    (str(root / "jarvis_plugins"), "jarvis_plugins"),
    (str(root / "jarvis_core" / "builtin_scores.json.gz"), "jarvis_core"),
    (str(root / "config" / "config.example.json"), "config"),
    (str(root / "config" / "mcp_servers.example.json"), "config"),
    (str(root / "LICENSE"), "."),
    (str(root / "THIRD_PARTY_NOTICES.md"), "."),
]

hiddenimports = (
    collect_submodules("jarvis_core")
    + ["server", "edge_tts", "psutil", "docx", "openpyxl", "pptx", "qrcode", "qrcode.image.svg", "qrcode.image.base", "pycaw", "comtypes", "yt_dlp", "av", "soundfile", "webview"]
)

a = Analysis(
    [str(root / "app_launcher.py")],
    pathex=[str(root)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter.test", "unittest", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="JarvisTacticalClean",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(root / "web" / "assets" / "jarvis_tactical.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="JarvisTacticalClean",
)
