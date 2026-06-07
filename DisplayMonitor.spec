# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['hid_live.py'],
    pathex=[],
    binaries=[('hidapi.dll', '.')],
    datas=[],
    hiddenimports=['pystray', 'PIL', 'PIL.Image', 'PIL.ImageDraw', 'pynvml', 'wmi', 'pycaw', 'pycaw.pycaw'],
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
    a.binaries,
    a.datas,
    [],
    name='DisplayMonitor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
