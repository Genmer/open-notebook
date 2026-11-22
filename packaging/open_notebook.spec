# -*- mode: python ; coding: utf-8 -*-
# Open Notebook 桌面版 PyInstaller spec（Windows POC）。
# 用法：uv run pyinstaller packaging/open_notebook.spec --distpath dist/desktop \
#         --workpath build/pyinstaller --noconfirm
# 产物：dist/desktop/OpenNotebook/{OpenNotebook.exe,_internal/}，web/ 与
# surreal.exe 由 build_windows.py 组装进同一目录。

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

REPO = Path(SPECPATH).parent  # noqa: F821  (SPECPATH=spec 所在目录，即 packaging/)

# esperanto 的 provider 全部 importlib 动态导入（factory.py），静态分析看不到，
# 在 spec 里（构建 venv 内）直接枚举注册表
from esperanto.factory import AIFactory  # noqa: E402

provider_modules: set[str] = set()
for service_map in AIFactory._provider_modules.values():
    for module_path in service_map.values():
        provider_modules.add(module_path.split(":")[0])

# langchain 后端包：esperanto to_langchain() 运行时才 import（pyproject 注释）
langchain_backends = [
    "langchain_openai", "langchain_anthropic", "langchain_ollama",
    "langchain_google_genai", "langchain_groq", "langchain_mistralai",
]

# tiktoken 的 BPE 编码注册走 tiktoken_ext 插件命名空间，静态分析不可见
tiktoken_ext = ["tiktoken_ext.openai_public"]

# worker 以 --import-modules commands 动态导入；commands/__init__ 静态拉全部子模块
worker_modules = ["commands", "surreal_commands.cli.worker"]

hiddenimports = sorted(provider_modules) + langchain_backends + tiktoken_ext + worker_modules

datas = [
    (str(REPO / "prompts"), "prompts"),
    # 迁移 sql：async_migrate 按 cwd 相对路径 open()，启动器会同步进 data/
    (str(REPO / "open_notebook" / "database" / "migrations"),
     "open_notebook/database/migrations"),
]
datas += collect_data_files("pycountry")  # 国家/语言名数据文件
datas += collect_data_files("babel", include_py_files=False)  # locale 数据

# mypyc 编译包（tomli ≥2.1 等）运行时按名加载共享库 *__mypyc*.pyd，
# 静态分析不可见；放 _internal 根才能被 frozen importer 找到
import sysconfig  # noqa: E402

site_packages = Path(sysconfig.get_paths()["purelib"])
binaries = [(str(p), ".") for p in site_packages.glob("*__mypyc*.pyd")]

a = Analysis(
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
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OpenNotebook",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="OpenNotebook",
)
