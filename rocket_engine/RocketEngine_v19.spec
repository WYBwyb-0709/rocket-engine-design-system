# -*- mode: python ; coding: utf-8 -*-
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

SPEC_DIR = Path(SPECPATH)

hiddenimports = ['manifold3d', 'accel', 'render_backend']
hiddenimports += collect_submodules('trimesh')

# Windows COM / SolidWorks 互操作仅存在于 Windows。
if sys.platform == 'win32':
    hiddenimports += ['clr', 'pythonnet', 'clr_loader']

# FastAPI / uvicorn：uvicorn 的协议实现是运行时动态导入的，必须显式声明
hiddenimports += [
    'uvicorn',
    'uvicorn.logging',
    'uvicorn.loops',
    'uvicorn.loops.auto',
    'uvicorn.loops.asyncio',
    'uvicorn.protocols',
    'uvicorn.protocols.http',
    'uvicorn.protocols.http.auto',
    'uvicorn.protocols.http.h11_impl',
    # httptools 未安装时不声明，避免构建期告警（h11 为默认实现）
    'uvicorn.protocols.websockets',
    'uvicorn.protocols.websockets.auto',
    'uvicorn.protocols.websockets.websockets_impl',
    'uvicorn.lifespan',
    'uvicorn.lifespan.on',
    'websockets',
    'fastapi',
    'starlette',
    'starlette.staticfiles',
    'anyio._backends._asyncio',
]

# pywebview：Windows 下走 WinForms + WebView2；其它平台由运行时自行选择后端。
hiddenimports += ['webview']
if sys.platform == 'win32':
    hiddenimports += [
        'webview.platforms.winforms',
        'webview.platforms.edgechromium',
    ]


a = Analysis(
    [str(SPEC_DIR / 'launch.py')],
    pathex=[str(SPEC_DIR)],
    binaries=[],
    datas=[(str(SPEC_DIR / 'webui'), 'webui')],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # matplotlib 仅 Tk 回退版的可选 3D/GIF 预览需要，打包版默认不收集（约 7 MB）
    excludes=['matplotlib', 'mpl_toolkits'],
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
    name='RocketEngine_v19',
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
