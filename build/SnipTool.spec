# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（32 位）。

本地与 CI 用同一条命令，路径全部相对本文件推算，不含任何绝对路径：

    pyinstaller --clean --noconfirm --distpath dist --workpath .pyi-build build/SnipTool.spec

为什么 upx=False：UPX 压缩会显著提高 Windows Defender 的误报率，而 CI 上本来
也没装 upx。关掉才能保证“本地构建 == CI 构建”，产物哈希也可以对比。
"""
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, os.pardir))

a = Analysis(
    [os.path.join(ROOT, "snip.pyw")],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=[],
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
    name="SnipTool",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=os.path.join(ROOT, "version_info.txt"),
    icon=[os.path.join(ROOT, "sniptool.ico")],
)
