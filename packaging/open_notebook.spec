# -*- mode: python ; coding: utf-8 -*-
# Open Notebook 桌面版 PyInstaller spec（Windows POC + macOS dmg）。
# 用法：uv run pyinstaller packaging/open_notebook.spec --distpath dist/desktop \
#         --workpath build/pyinstaller --noconfirm
# 产物：Windows dist/desktop/OpenNotebook/{OpenNotebook.exe,_internal/}；
#       macOS（windowed）dist/desktop/OpenNotebook/OpenNotebook.app/。
# web/ 与 surreal sidecar 由 build_windows.py / build_macos.py 组装进产物。

import sys
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

IS_WINDOWS = sys.platform == "win32"

REPO = Path(SPECPATH).parent  # noqa: F821  (SPECPATH=spec 所在目录，即 packaging/)

with open(REPO / "pyproject.toml", "rb") as _f:
    APP_VERSION = tomllib.load(_f)["project"]["version"]

# 应用图标：两套网格都由 packaging/icons/build_icons.mjs 从 open-notebook.svg 生成。
# macOS 走 Apple 图标网格（.icns，由 BUNDLE 挂进 .app）；Windows 走紧凑网格（.ico，挂在 EXE 上）
ICONS = REPO / "packaging" / "icons"
ICON = ICONS / ("icon.ico" if IS_WINDOWS else "icon.icns")

# esperanto 的 provider 全部 importlib 动态导入（factory.py），静态分析看不到，
# 在 spec 里（构建 venv 内）直接枚举注册表
from esperanto.factory import AIFactory  # noqa: E402

provider_modules: set[str] = set()
for service_map in AIFactory._provider_modules.values():
    for module_path in service_map.values():
        provider_modules.add(module_path.split(":")[0])

# langchain 后端包：esperanto to_langchain() 运行时才 import（pyproject 注释）
langchain_backends = [
    "langchain_openai",
    "langchain_anthropic",
    "langchain_ollama",
    "langchain_google_genai",
    "langchain_groq",
    "langchain_mistralai",
]

# tiktoken 的 BPE 编码注册走 tiktoken_ext 插件命名空间，静态分析不可见
tiktoken_ext = ["tiktoken_ext.openai_public"]

# worker 以 --import-modules commands 动态导入；commands/__init__ 静态拉全部子模块
worker_modules = ["commands", "surreal_commands.cli.worker"]

# 应用窗口（packaging/desktop_gui.py → pywebview）按平台动态 import GUI 后端，
# 静态分析看不见；PyObjC 框架（AppKit/WebKit/Foundation）是 cocoa.py 的静态 import，会自动跟到
gui_modules = (
    ["webview.platforms.edgechromium", "webview.platforms.winforms"]
    if IS_WINDOWS
    else ["webview.platforms.cocoa", "Quartz"]
)

hiddenimports = (
    sorted(provider_modules)
    + langchain_backends
    + tiktoken_ext
    + worker_modules
    + gui_modules
)

datas = [
    # 运行时读版本号（ Contents/Resources/pyproject.toml ）
    (str(REPO / "pyproject.toml"), "."),
    (str(REPO / "prompts"), "prompts"),
    # 迁移 sql：async_migrate 按 cwd 相对路径 open()，启动器会同步进 data/
    (
        str(REPO / "open_notebook" / "database" / "migrations"),
        "open_notebook/database/migrations",
    ),
]
datas += collect_data_files("pycountry")  # 国家/语言名数据文件
datas += collect_data_files("babel", include_py_files=False)  # locale 数据
datas += collect_data_files(
    "webview"
)  # pywebview 的 JS 桥 / 资源（Windows 的 DLL 由 hooks-contrib 的 hook-webview 收）

# mypyc 编译包（tomli ≥2.1 等）运行时按名加载共享库 *__mypyc*.{pyd,so}，
# 静态分析不可见；放 _internal 根才能被 frozen importer 找到
import sysconfig  # noqa: E402

site_packages = Path(sysconfig.get_paths()["purelib"])
_mypyc_glob = "*__mypyc*.pyd" if IS_WINDOWS else "*__mypyc*.so"
binaries = [(str(p), ".") for p in site_packages.glob(_mypyc_glob)]

a = Analysis(  # noqa: F821  (Analysis/PYZ/EXE/COLLECT/BUNDLE 由 PyInstaller 注入 spec 执行环境)
    [str(REPO / "packaging" / "launcher.py")],
    pathex=[str(REPO)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "pip",
        "setuptools",
        "wheel",
        "pytest",
        "ipython",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OpenNotebook",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    # darwin 关控制台 → onedir 下 COLLECT 直接产出 OpenNotebook.app
    console=IS_WINDOWS,
    # Windows 的 exe 图标；macOS 的 .app 图标由下面的 BUNDLE 负责
    icon=str(ICON) if IS_WINDOWS else None,
    disable_windowed_traceback=False,
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="OpenNotebook",
)

if not IS_WINDOWS:
    # macOS 的 .app 壳：命令行 --windowed 会自动加 BUNDLE，spec 模式必须显式
    # 声明，否则只有平铺目录。载荷落在 Contents/Frameworks（sys._MEIPASS）。
    app = BUNDLE(  # noqa: F821
        coll,
        exe,
        name="OpenNotebook.app",
        icon=str(ICON),
        version=APP_VERSION,
        info_plist={"CFBundleVersion": APP_VERSION},
    )
