# -*- mode: python ; coding: utf-8 -*-

import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata


ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))


datas = [
    (os.path.join(ROOT, "app.py"), "."),
    (os.path.join(ROOT, "config.yaml"), "."),
    (os.path.join(ROOT, "README.md"), "."),
]

streamlit_config = os.path.join(ROOT, ".streamlit")
if os.path.isdir(streamlit_config):
    datas.append((streamlit_config, ".streamlit"))

for package_name in [
    "streamlit",
    "altair",
    "plotly",
    "pyarrow",
    "pandas",
    "numpy",
    "yfinance",
    "requests",
    "yaml",
    "webview",
    "pythonnet",
    "clr_loader",
    "bottle",
]:
    try:
        datas += collect_data_files(package_name)
    except Exception:
        pass
    try:
        datas += copy_metadata(package_name)
    except Exception:
        pass

hiddenimports = []
for package_name in [
    "scanner",
    "streamlit",
    "plotly",
    "altair",
    "pyarrow",
    "yfinance",
    "webview",
    "pythonnet",
    "clr_loader",
]:
    try:
        hiddenimports += collect_submodules(package_name)
    except Exception:
        pass

hiddenimports += [
    "streamlit.web.cli",
    "streamlit.runtime.scriptrunner.magic_funcs",
    "streamlit.components.v1",
    "plotly.graph_objects",
    "plotly.subplots",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "clr",
]


a = Analysis(
    [os.path.join(ROOT, "launcher.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="NasdaqKlineScanner",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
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
    upx=True,
    upx_exclude=[],
    name="NasdaqKlineScanner",
)
