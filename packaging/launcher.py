"""Open Notebook 桌面版启动器（Windows POC）。

一个 exe 三种角色：默认 root 编排本地进程栈（SurrealDB sidecar → API →
worker → Next 前端 node sidecar → 打开浏览器）；`api` / `worker` 参数下
以子进程身份运行单个角色；`storage` 参数重选数据存储位置。所有子进程与
启动器共用一个控制台，日志交错上屏；Ctrl+C 或关窗按逆序收尾。

目录布局（frozen）：
  <root>/OpenNotebook.exe        本启动器
  <root>/_internal/              PyInstaller 载荷（prompts/、迁移 sql、依赖）
  <root>/surreal.exe             SurrealDB v2 服务端二进制
  <root>/web/                    node.exe + Next standalone 产物
  <root>/desktop.env             存储位置指针（STORAGE_ROOT=用户所选路径）
  <数据目录>/                     默认 <root>/data；自定义 = 所选路径/open-notebook

关键约束（改前先读）：
- open_notebook/config.py 的 DATA_FOLDER="./data" 与
  async_migrate.py 的迁移路径都相对 cwd，所以子进程 cwd 固定为 data/，
  启动器每次把 _internal 里的迁移 sql 同步进 data/open_notebook/...
- ai_prompter 靠 PROMPTS_PATH 或 cwd/prompts 找模板，用 PROMPTS_PATH
  指向 _internal/prompts（数据与代码分离）
- 前端 /config 路由兜底把 API 端口写死 5055，但 API_URL 环境变量优先级
  最高——动态端口全靠它 + INTERNAL_API_URL（next rewrites 代理目标）
"""

from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.request import urlopen

DB_PORT_DEFAULT = 8000
API_PORT_DEFAULT = 5055
WEB_PORT_DEFAULT = 3000


def _desktop_root() -> Path:
    """打包根目录：frozen 取 exe 所在目录；开发调试用环境变量指到构建产物。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    override = os.environ.get("OPEN_NOTEBOOK_DESKTOP_ROOT")
    if override:
        return Path(override).resolve()
    # 未构建直接跑脚本：以仓库根当载荷源（仅能起 DB/API/worker，无前端）
    return Path(__file__).resolve().parents[1]


def _payload_dir(root: Path) -> Path:
    return Path(getattr(sys, "_MEIPASS", root))


def _self_command(mode: str) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, mode]
    return [sys.executable, str(Path(__file__).resolve()), mode]


def _find_free_port(preferred: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])


def _load_instance_env(data_dir: Path) -> dict[str, str]:
    """首次启动生成并持久化实例级密钥（丢了已存凭据就解不开，不动文件）。"""
    path = data_dir / "instance.env"
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip()
    changed = False
    if not values.get("SURREAL_USER"):
        values["SURREAL_USER"] = "root"
        changed = True
    if not values.get("SURREAL_PASSWORD"):
        values["SURREAL_PASSWORD"] = secrets.token_urlsafe(16)
        changed = True
    if not values.get("OPEN_NOTEBOOK_ENCRYPTION_KEY"):
        values["OPEN_NOTEBOOK_ENCRYPTION_KEY"] = secrets.token_urlsafe(32)
        changed = True
    if changed:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "\n".join(f"{k}={v}" for k, v in values.items()) + "\n",
            encoding="utf-8",
        )
    return values


def _storage_pointer_file(app_root: Path) -> Path:
    return app_root / "desktop.env"


def _data_dir_from_storage_root(storage_root: Path) -> Path:
    """实际存储路径 = 用户所选路径 + 固定子目录 open-notebook。"""
    return storage_root / "open-notebook"


def _read_configured_storage_root(app_root: Path) -> Path | None:
    """读 desktop.env 与环境变量覆盖；悬空/非法一律返回 None 走默认。"""
    for line in (
        _storage_pointer_file(app_root).read_text(encoding="utf-8").splitlines()
        if _storage_pointer_file(app_root).exists()
        else []
    ):
        if line.startswith("STORAGE_ROOT=") and line[len("STORAGE_ROOT=") :].strip():
            return Path(line[len("STORAGE_ROOT=") :].strip().strip('"').strip("'"))
    env_override = os.environ.get("OPEN_NOTEBOOK_DESKTOP_STORAGE_ROOT", "").strip()
    return Path(env_override) if env_override else None


def choose_storage_interactive(app_root: Path) -> Path:
    """交互选择存储位置；返回实际数据目录并持久化指针。"""
    default_data = app_root / "data"
    print("=" * 56)
    print("选择数据存储位置（数据库、上传文件、密钥等都存这里）")
    print(f"直接回车 = 默认（应用目录内）：{default_data}")
    try:
        raw = input("存储路径: ").strip().strip('"').strip("'")
    except (EOFError, OSError):
        raw = ""
    if not raw:
        print(f"实际存储路径：{default_data}")
        return default_data

    root = Path(raw)
    if not root.is_absolute():
        root = app_root / root
    root = root.resolve()
    target = _data_dir_from_storage_root(root)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"无法创建 {target}（{e}），回落默认")
        print(f"实际存储路径：{default_data}")
        return default_data
    _storage_pointer_file(app_root).write_text(
        f"STORAGE_ROOT={root}\n", encoding="utf-8"
    )
    print(f"实际存储路径：{target}")
    print("已写入 desktop.env，重启应用后生效（已有数据不会自动搬迁）")
    return target


def _resolve_data_dir(app_root: Path) -> Path:
    configured = _read_configured_storage_root(app_root)
    if configured is not None:
        target = _data_dir_from_storage_root(configured)
        if target.exists() or not _storage_pointer_file(app_root).exists():
            # 环境变量覆盖允许指向尚未创建的目录；文件指针悬空则回落默认
            return target
        print(f"[desktop] desktop.env 指向的 {target} 不存在，回落默认存储位置")
    pointer = _storage_pointer_file(app_root)
    if not pointer.exists() and sys.stdin is not None and sys.stdin.isatty():
        return choose_storage_interactive(app_root)
    return app_root / "data"


def _sync_migrations(payload: Path, data_dir: Path) -> None:
    """按 cwd 相对路径读取的载荷树，必须搬进 data_dir 同构目录。

    迁移 sql：open_notebook/database/async_migrate.py；
    prompts/：ai_prompter 兜底路径 cwd/prompts + podcast_creator 只认
    ./prompts/podcast/*.jinja（无 PROMPTS_PATH 机制），两者都要落 cwd。
    """
    for rel in ("open_notebook/database/migrations", "prompts"):
        src = payload / rel
        if src.is_dir():
            shutil.copytree(src, data_dir / rel, dirs_exist_ok=True)


def _wait_tcp(port: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(0.3)
    return False


def _wait_http(url: str, timeout: float, watch: subprocess.Popen | None = None) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if watch is not None and watch.poll() is not None:
            print(f"[desktop] 等待就绪期间进程已退出 (code={watch.returncode})")
            return False
        try:
            with urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return True
        except OSError:
            time.sleep(0.5)
    return False


def _force_utf8_stdio() -> None:
    """frozen 内嵌解释器不吃 PYTHONUTF8/PYTHONIOENCODING，stdio 落回 GBK
    本地编码，rich 打 ✅ 即 UnicodeEncodeError。进程入口处手动翻成
    UTF-8（errors=replace 保证任何代码页都不崩）。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            # TextIO 协议没有 reconfigure，但 CPython 的 std 流实际都有
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, OSError):
            pass


def run_api() -> None:
    _force_utf8_stdio()
    import uvicorn

    import api.main  # noqa: F401  # uvicorn 按 "api.main:app" 字符串导入

    uvicorn.run(
        "api.main:app",
        host="127.0.0.1",
        port=int(os.environ.get("API_PORT", str(API_PORT_DEFAULT))),
        reload=False,
    )


def run_worker() -> None:
    _force_utf8_stdio()
    from surreal_commands.cli.worker import main as worker_main

    import commands  # noqa: F401  # worker --import-modules commands 动态导入

    sys.argv = [
        "surreal-commands-worker",
        "--import-modules",
        "commands",
        "--max-tasks",
        os.environ.get("OPEN_NOTEBOOK_WORKER_MAX_TASKS", "5"),
    ]
    worker_main()


def run_root() -> int:
    root = _desktop_root()
    payload = _payload_dir(root)
    data_dir = _resolve_data_dir(root)
    data_dir.mkdir(parents=True, exist_ok=True)
    print(f"[desktop] 数据存储：{data_dir}")

    surreal_exe = root / "surreal.exe"
    web_dir = root / "web"
    node_exe = web_dir / "node.exe"
    missing = [
        required
        for required in (surreal_exe, web_dir, node_exe)
        if not required.exists()
    ]
    if missing:
        print("[desktop] 缺少 sidecar 文件，不完整的应用目录：")
        for required in missing:
            print(f"        {required}")
        return 1

    instance = _load_instance_env(data_dir)
    _sync_migrations(payload, data_dir)

    db_port = _find_free_port(DB_PORT_DEFAULT)
    api_port = _find_free_port(API_PORT_DEFAULT)
    web_port = _find_free_port(WEB_PORT_DEFAULT)

    common_env = {
        **os.environ,
        "SURREAL_URL": f"ws://127.0.0.1:{db_port}/rpc",
        "SURREAL_USER": instance["SURREAL_USER"],
        "SURREAL_PASSWORD": instance["SURREAL_PASSWORD"],
        "SURREAL_NAMESPACE": "open_notebook",
        "SURREAL_DATABASE": "open_notebook",
        "OPEN_NOTEBOOK_ENCRYPTION_KEY": instance["OPEN_NOTEBOOK_ENCRYPTION_KEY"],
        "PROMPTS_PATH": str(payload / "prompts"),
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
    }

    procs: list[tuple[str, subprocess.Popen]] = []

    def spawn(
        name: str,
        cmd: list[str],
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> subprocess.Popen:
        p = subprocess.Popen(cmd, cwd=cwd, env=env or common_env)
        procs.append((name, p))
        print(f"[desktop] 已启动 {name} (pid={p.pid})")
        return p

    try:
        print(f"[desktop] SurrealDB  127.0.0.1:{db_port}  (rocksdb: data/surreal)")
        spawn(
            "surrealdb",
            [
                str(surreal_exe),
                "start",
                "--bind",
                f"127.0.0.1:{db_port}",
                "--user",
                instance["SURREAL_USER"],
                "--pass",
                instance["SURREAL_PASSWORD"],
                f"rocksdb:{data_dir / 'surreal'}",
            ],
        )
        if not _wait_tcp(db_port, 30):
            print("[desktop] SurrealDB 30 秒内未就绪，退出")
            return 1

        print(f"[desktop] API        127.0.0.1:{api_port}  (首次启动跑迁移)")
        api_env = {**common_env, "API_PORT": str(api_port), "API_RELOAD": "false"}
        api_proc = spawn("api", _self_command("api"), cwd=data_dir, env=api_env)
        if not _wait_http(f"http://127.0.0.1:{api_port}/health", 180, watch=api_proc):
            print("[desktop] API 未就绪（迁移失败或启动崩溃？看上方日志），退出")
            return 1

        spawn("worker", _self_command("worker"), cwd=data_dir)

        print(f"[desktop] Web        127.0.0.1:{web_port}")
        web_env = {
            **common_env,
            "PORT": str(web_port),
            "HOSTNAME": "127.0.0.1",
            "INTERNAL_API_URL": f"http://127.0.0.1:{api_port}",
            "API_URL": f"http://127.0.0.1:{api_port}",
        }
        web_proc = spawn("web", [str(node_exe), "server.js"], cwd=web_dir, env=web_env)
        if not _wait_http(f"http://127.0.0.1:{web_port}/config", 30, watch=web_proc):
            print("[desktop] 前端 30 秒内未就绪，退出")
            return 1

        url = f"http://127.0.0.1:{web_port}/"
        print(f"[desktop] 就绪，打开浏览器：{url}")
        webbrowser.open(url)

        while True:
            time.sleep(1)
            for name, p in procs:
                if p.poll() is not None:
                    print(f"[desktop] {name} 已退出 (code={p.returncode})，收尾")
                    return 1
    except KeyboardInterrupt:
        print("\n[desktop] Ctrl+C，收尾中…")
        return 0
    finally:
        for name, p in reversed(procs):
            if p.poll() is None:
                try:
                    p.terminate()
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    print(f"[desktop] {name} 5 秒未退，强杀")
                    p.kill()
        print("[desktop] 全部子进程已结束")


def _pause_if_frozen() -> None:
    """双击运行时窗口随进程关闭，停一下让输出可读；脚本调用可关掉。"""
    if (
        getattr(sys, "frozen", False)
        and sys.stdin is not None
        and not os.environ.get("OPEN_NOTEBOOK_DESKTOP_NO_PAUSE")
    ):
        try:
            input("\n按回车键关闭窗口…")
        except EOFError:
            pass


def _setup_windows_console() -> None:
    """中文 Windows 控制台默认 GBK 代码页，rich 启动横幅里的 ✅ 会直接
    UnicodeEncodeError 崩掉 API/worker。切到 UTF-8 代码页，子进程继承。"""
    if sys.platform == "win32":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            kernel32.SetConsoleOutputCP(65001)
            kernel32.SetConsoleCP(65001)
        except Exception:
            pass


def main() -> int:
    # frozen 下 multiprocessing 子进程重入保护（uvicorn reload 关闭，防御性保留）
    import multiprocessing

    multiprocessing.freeze_support()
    _setup_windows_console()

    mode = sys.argv[1] if len(sys.argv) > 1 else "root"
    if mode == "api":
        run_api()
    elif mode == "worker":
        run_worker()
    elif mode == "storage":
        choose_storage_interactive(_desktop_root())
        _pause_if_frozen()
    else:
        code = run_root()
        _pause_if_frozen()
        return code
    return 0


if __name__ == "__main__":
    sys.exit(main())
