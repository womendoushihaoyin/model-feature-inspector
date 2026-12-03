# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Model Feature Inspector macOS .app bundle."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parent

datas = [
    (str(ROOT / "web"), "web"),
    (str(ROOT / "profiles"), "profiles"),
    (str(ROOT / "samples" / "benchmark_combo.stl"), "samples"),
    (str(ROOT / "samples" / "slender_tower_16to1.stl"), "samples"),
]
for extra in ("multicolor_tiles.3mf",):
    p = ROOT / "samples" / extra
    if p.exists():
        datas.append((str(p), "samples"))
binaries = []
hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "multipart",
    "python_multipart",
    "lxml.etree",
    "lxml._elementpath",
    "scipy.spatial.transform._rotation_groups",
    "scipy.sparse.csgraph._validation",
    "webview.platforms.cocoa",
]

for pkg in ("rtree", "shapely", "trimesh", "webview"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

binaries += collect_dynamic_libs("scipy")
hiddenimports += collect_submodules("inspector")

icon_path = ROOT / "packaging" / "AppIcon.icns"

a = Analysis(
    [str(ROOT / "inspector" / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "PIL"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ModelFeatureInspector",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="ModelFeatureInspector",
)

app = BUNDLE(
    coll,
    name="Model Feature Inspector.app",
    icon=str(icon_path) if icon_path.exists() else None,
    bundle_identifier="com.snapmaker.model-feature-inspector",
    info_plist={
        "CFBundleName": "Model Feature Inspector",
        "CFBundleDisplayName": "Model Feature Inspector",
        "CFBundleShortVersionString": "0.1.0",
        "CFBundleVersion": "0.1.0",
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "12.0",
    },
)
