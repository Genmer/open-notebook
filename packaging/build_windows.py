"""Open Notebook 桌面版 Windows 构建编排（POC）。

一条命令完成：前端 production 构建 → 组装应用目录（node sidecar、surreal
sidecar、standalone 前端）→ PyInstaller 打后端。产物：
  dist/desktop/OpenNotebook/
    OpenNotebook.exe  surreal.exe  web/  _internal/  （data/ 运行时生成）

用法：uv run python packaging/build_windows.py [--skip-frontend]
前置：packaging/bin/surreal.exe 已就位（见 DESKTOP_PACKAGING_NOTES.md）。
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "dist" / "desktop" / "OpenNotebook"
WEB = APP / "web"


def run(cmd: list[str], cwd: Path | None = None) -> None:
    print(f"[build] {' '.join(cmd)}" + (f"  (cwd={cwd})" if cwd else ""))
    # npm/PyInstaller 都是吃满单核的重活，降到低于普通优先级，桌面交互优先。
    # getattr：这个常量只有 Windows 的类型声明里有，mac/linux 上跑 mypy 会报错
    flags = (
        getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        if sys.platform == "win32"
        else 0
    )
    subprocess.run(cmd, cwd=cwd, check=True, creationflags=flags)


def build_frontend() -> None:
    npm = shutil.which("npm")
    if not npm:
        sys.exit("[build] 找不到 npm")
    # 残留的 .next/dev 类型校验器会引用已删除的页面导致 TS2307，构建前全清
    next_dir = REPO / "frontend" / ".next"
    if next_dir.exists():
        shutil.rmtree(next_dir)
    run([npm, "run", "build"], cwd=REPO / "frontend")


def _rmtree_retry(path: Path, attempts: int = 5) -> None:
    """Defender 实时扫描会短暂锁住刚写出的 exe/dll，删除重试兜底。"""
    import time

    for i in range(attempts):
        try:
            shutil.rmtree(path)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(2)


def assemble_web() -> None:
    next_dir = REPO / "frontend" / ".next"
    standalone = next_dir / "standalone"
    if not standalone.joinpath("server.js").exists():
        sys.exit("[build] frontend/.next/standalone 缺失，先构建前端")
    node_exe = shutil.which("node")
    if not node_exe:
        sys.exit("[build] 找不到 node")

    if WEB.exists():
        _rmtree_retry(WEB)
    WEB.mkdir(parents=True)

    # Next standalone 三件套：server.js 树 + .next/static + public
    shutil.copytree(standalone, WEB, dirs_exist_ok=True)
    shutil.copytree(next_dir / "static", WEB / ".next" / "static", dirs_exist_ok=True)
    public = REPO / "frontend" / "public"
    if public.is_dir():
        shutil.copytree(public, WEB / "public", dirs_exist_ok=True)
    shutil.copy2(node_exe, WEB / "node.exe")
    print(f"[build] web/ 组装完成（node {shutil.which('node')}）")


def build_backend() -> None:
    surreal_src = REPO / "packaging" / "bin" / "surreal.exe"
    if not surreal_src.exists():
        sys.exit("[build] packaging/bin/surreal.exe 缺失，先下载 sidecar")
    pyinstaller = shutil.which("pyinstaller")
    if not pyinstaller:
        sys.exit("[build] 找不到 pyinstaller（uv add --dev pyinstaller）")

    # 预先自删应用目录（带重试）：否则 COLLECT 删目录撞 Defender 瞬时锁
    # 直接失败，且会把上次组装的 web/ 一并抹掉
    if APP.exists():
        _rmtree_retry(APP)
    run(
        [
            pyinstaller,
            str(REPO / "packaging" / "open_notebook.spec"),
            "--distpath",
            str(APP.parent),
            "--workpath",
            str(REPO / "build" / "pyinstaller"),
            "--noconfirm",
        ]
    )
    shutil.copy2(surreal_src, APP / "surreal.exe")
    print(f"[build] 后端打包完成 → {APP}")


def report() -> None:
    def size(p: Path) -> int:
        if p.is_file():
            return p.stat().st_size
        return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())

    print(f"[build] 应用目录：{APP}")
    for sub in ("OpenNotebook.exe", "_internal", "web", "surreal.exe"):
        p = APP / sub
        mb = size(p) / 1048576 if p.exists() else 0
        print(f"        {sub:<18} {mb:8.1f} MB")
    print(f"        合计               {size(APP) / 1048576:8.1f} MB")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--skip-frontend", action="store_true", help="跳过 npm run build（已有产物时）"
    )
    args = parser.parse_args()

    if not args.skip_frontend:
        build_frontend()
    # 顺序：先 PyInstaller（COLLECT 会整目录删建，必须最先跑），再组装 web
    build_backend()
    assemble_web()
    report()


if __name__ == "__main__":
    main()
