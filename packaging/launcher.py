"""Open Notebook 桌面版启动器（Windows POC → macOS 应用窗口）。

一个可执行文件三种角色：默认 root 编排本地进程栈（SurrealDB sidecar → API →
worker → Next 前端 node sidecar → 应用窗口）；`api` / `worker` 参数下以子进程
身份运行单个角色；`storage` 参数重选数据存储位置。子进程与启动器共用 stdio，
日志交错上屏；关窗 / Ctrl+C 按逆序收尾。

窗口模式（desktop_gui.py，pywebview）：启动页 → 主窗口承载前端，关主窗口即退出。
OPEN_NOTEBOOK_DESKTOP_BROWSER=1 退回系统浏览器；OPEN_NOTEBOOK_DESKTOP_NO_BROWSER=1
headless（验收用，不开任何窗口）；pywebview 不可用时自动回落浏览器。

目录布局（frozen）：
  Windows：
  <root>/OpenNotebook.exe        本启动器
  <root>/_internal/              PyInstaller 载荷（prompts/、迁移 sql、依赖）
  <root>/surreal.exe             SurrealDB v2 服务端二进制
  <root>/web/                    node.exe + Next standalone 产物
  <root>/desktop.env             存储位置指针（STORAGE_ROOT=用户所选路径）
  macOS（windowed .app）：
  OpenNotebook.app/Contents/MacOS/OpenNotebook    本启动器
  OpenNotebook.app/Contents/Frameworks/           PyInstaller 载荷（_MEIPASS）
  OpenNotebook.app/Contents/Resources/{surreal,web/}  sidecar（随 .app 整体分发）
  ~/Library/Application Support/OpenNotebook/desktop.env  指针（.app 旁会随更新丢失）
  <数据目录>/                     Windows 默认 <root>/data；mac 默认 App Support 下 data；
                                 自定义 = 所选路径/open-notebook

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

import math
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.request import urlopen

import desktop_gui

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


def _sidecar_dir(root: Path) -> Path:
    """surreal/web 所在目录：darwin frozen 时 exe 在 .app/Contents/MacOS，
    sidecar 放 Contents/Resources（.app 拖进 /Applications 时才会完整随行）。"""
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        return root.parent / "Resources"
    return root


def _exe(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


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


def _config_base(app_root: Path) -> Path:
    """指针/默认数据的落点：Windows 随 exe 走；mac 放 App Support——.app 旁的
    文件会随更新覆盖丢失，bundle 内也不该写入。"""
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "OpenNotebook"
        try:
            base.mkdir(parents=True, exist_ok=True)
        except OSError:
            return app_root
        return base
    return app_root


def _storage_pointer_file(app_root: Path) -> Path:
    return _config_base(app_root) / "desktop.env"


def _default_data_dir(app_root: Path) -> Path:
    return _config_base(app_root) / "data"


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
    default_data = _default_data_dir(app_root)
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
    return _default_data_dir(app_root)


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


WaitFn = Callable[[float], None]  # 参数：本阶段已等待的秒数


def _wait_tcp(
    port: int,
    timeout: float,
    on_wait: WaitFn | None = None,
    should_abort: Callable[[], bool] | None = None,
) -> bool:
    started = time.monotonic()
    deadline = started + timeout
    while time.monotonic() < deadline:
        if should_abort is not None and should_abort():
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            if on_wait is not None:
                on_wait(time.monotonic() - started)
            time.sleep(0.3)
    return False


def _wait_http(
    url: str,
    timeout: float,
    watch: subprocess.Popen | None = None,
    on_wait: WaitFn | None = None,
    should_abort: Callable[[], bool] | None = None,
) -> bool:
    started = time.monotonic()
    deadline = started + timeout
    while time.monotonic() < deadline:
        if should_abort is not None and should_abort():
            return False
        if watch is not None and watch.poll() is not None:
            print(f"[desktop] 等待就绪期间进程已退出 (code={watch.returncode})")
            return False
        try:
            with urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return True
        except OSError:
            if on_wait is not None:
                on_wait(time.monotonic() - started)
            time.sleep(0.5)
    return False


# 进度条阶段区间 (起点, 终点, 时间常数秒)：等满一个时间常数走完本阶段的 63%。
# PROGRESS_WORKER 无等待，只记录区间端点。
PROGRESS_DATABASE = (3, 15, 1.5)
PROGRESS_API = (15, 70, 8.0)
PROGRESS_WORKER = (70, 75)
PROGRESS_WEB = (75, 90, 3.0)


def _band(
    progress: desktop_gui.ProgressFn, text: str, start: int, end: int, tau: float
) -> WaitFn:
    progress(text, start)

    def on_wait(elapsed: float) -> None:
        done = 1 - math.exp(-elapsed / tau)
        progress(text, start + int((end - start) * done))

    return on_wait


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


@dataclass
class BootPlan:
    """拉起进程栈所需的一切：_prepare_boot 产出，_spawn_stack 只管按序启动。"""

    payload: Path
    data_dir: Path
    surreal_exe: Path
    web_dir: Path
    node_exe: Path
    db_port: int
    api_port: int
    web_port: int
    instance: dict[str, str]
    common_env: dict[str, str]

    @property
    def web_url(self) -> str:
        return f"http://127.0.0.1:{self.web_port}/"


Proc = tuple[str, subprocess.Popen]


def _prepare_boot() -> BootPlan | None:
    """预检 + 端口探测 + 实例密钥；失败原因已打印，返回 None 表示不该继续。"""
    root = _desktop_root()
    payload = _payload_dir(root)
    data_dir = _resolve_data_dir(root)
    data_dir.mkdir(parents=True, exist_ok=True)
    print(f"[desktop] 数据存储：{data_dir}")

    sidecar = _sidecar_dir(root)
    surreal_exe = sidecar / _exe("surreal")
    web_dir = sidecar / "web"
    node_exe = web_dir / _exe("node")
    missing = [
        required
        for required in (surreal_exe, web_dir, node_exe)
        if not required.exists()
    ]
    if missing:
        print("[desktop] 缺少 sidecar 文件，不完整的应用目录：")
        for required in missing:
            print(f"        {required}")
        return None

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
        "OPEN_NOTEBOOK_DESKTOP": "1",
        "OPEN_NOTEBOOK_DESKTOP_HOME": str(_config_base(root)),
    }
    return BootPlan(
        payload=payload,
        data_dir=data_dir,
        surreal_exe=surreal_exe,
        web_dir=web_dir,
        node_exe=node_exe,
        db_port=db_port,
        api_port=api_port,
        web_port=web_port,
        instance=instance,
        common_env=common_env,
    )


def _spawn_stack(
    plan: BootPlan,
    progress: desktop_gui.ProgressFn = lambda _text, _percent: None,
    should_abort: desktop_gui.AbortFn = lambda: False,
) -> tuple[list[Proc], str | None]:
    """按序拉起 DB → API → worker → web。返回 (已启动的进程, 失败原因或 None)；
    should_abort() 为真时立刻返回已启动部分，由调用方收尾。"""
    procs: list[Proc] = []

    def spawn(
        name: str,
        cmd: list[str],
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> subprocess.Popen:
        p = subprocess.Popen(cmd, cwd=cwd, env=env or plan.common_env)
        procs.append((name, p))
        print(f"[desktop] 已启动 {name} (pid={p.pid})")
        return p

    try:
        db_text = "正在启动数据库…"
        db_wait = _band(progress, db_text, *PROGRESS_DATABASE)
        print(f"[desktop] SurrealDB  127.0.0.1:{plan.db_port}  (rocksdb: data/surreal)")
        spawn(
            "surrealdb",
            [
                str(plan.surreal_exe),
                "start",
                "--bind",
                f"127.0.0.1:{plan.db_port}",
                "--user",
                plan.instance["SURREAL_USER"],
                "--pass",
                plan.instance["SURREAL_PASSWORD"],
                f"rocksdb:{plan.data_dir / 'surreal'}",
            ],
        )
        if not _wait_tcp(plan.db_port, 30, on_wait=db_wait, should_abort=should_abort):
            if should_abort():
                return procs, None
            return procs, "SurrealDB 30 秒内未就绪"
        progress(db_text, PROGRESS_DATABASE[1])
        if should_abort():
            return procs, None

        api_text = "正在启动服务（首次启动需要初始化数据库，请稍候）…"
        api_wait = _band(progress, api_text, *PROGRESS_API)
        print(f"[desktop] API        127.0.0.1:{plan.api_port}  (首次启动跑迁移)")
        api_env = {
            **plan.common_env,
            "API_PORT": str(plan.api_port),
            "API_RELOAD": "false",
        }
        api_proc = spawn("api", _self_command("api"), cwd=plan.data_dir, env=api_env)
        if not _wait_http(
            f"http://127.0.0.1:{plan.api_port}/health",
            180,
            watch=api_proc,
            on_wait=api_wait,
            should_abort=should_abort,
        ):
            if should_abort():
                return procs, None
            return procs, "API 未就绪（数据库迁移失败或启动崩溃）"
        progress(api_text, PROGRESS_API[1])
        if should_abort():
            return procs, None

        progress("正在启动后台任务…", PROGRESS_WORKER[1])
        spawn("worker", _self_command("worker"), cwd=plan.data_dir)

        web_text = "正在启动界面…"
        web_wait = _band(progress, web_text, *PROGRESS_WEB)
        print(f"[desktop] Web        127.0.0.1:{plan.web_port}")
        web_env = {
            **plan.common_env,
            "PORT": str(plan.web_port),
            "HOSTNAME": "127.0.0.1",
            "INTERNAL_API_URL": f"http://127.0.0.1:{plan.api_port}",
            "API_URL": f"http://127.0.0.1:{plan.api_port}",
        }
        web_proc = spawn(
            "web", [str(plan.node_exe), "server.js"], cwd=plan.web_dir, env=web_env
        )
        if not _wait_http(
            f"http://127.0.0.1:{plan.web_port}/config",
            30,
            watch=web_proc,
            on_wait=web_wait,
            should_abort=should_abort,
        ):
            if should_abort():
                return procs, None
            return procs, "前端 30 秒内未就绪"
        progress(web_text, PROGRESS_WEB[1])
        return procs, None
    except BaseException:
        # 启动中途异常/被中止（无头路径的 SystemExit）也不能把已拉起的子进程留成孤儿
        _teardown(procs)
        raise


def _watchdog(procs: list[Proc], stop: threading.Event | None) -> int:
    """每秒巡检子进程：stop 置位（用户关窗）返回 0；有子进程挂掉返回 1。"""
    while stop is None or not stop.is_set():
        time.sleep(1)
        for name, p in procs:
            if p.poll() is not None:
                print(f"[desktop] {name} 已退出 (code={p.returncode})，收尾")
                return 1
    return 0


def _teardown(procs: list[Proc]) -> None:
    for name, p in reversed(procs):
        if p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                print(f"[desktop] {name} 5 秒未退，强杀")
                p.kill()
    print("[desktop] 全部子进程已结束")


def run_root() -> int:
    desktop_gui.log(f"启动（pid={os.getpid()}）")
    headless = bool(os.environ.get("OPEN_NOTEBOOK_DESKTOP_NO_BROWSER"))
    prefer_browser = bool(os.environ.get("OPEN_NOTEBOOK_DESKTOP_BROWSER"))
    use_gui = not headless and not prefer_browser and desktop_gui.available()
    procs: list[Proc] = []
    try:
        if use_gui:
            # 预检（数据目录/端口）由 shell 每次（重）启动时自己做
            result = desktop_gui.run(_prepare_boot, _spawn_stack, _teardown, _watchdog)
            procs = result.procs
            if result.gui_error is None:
                return result.exit_code
            print(f"[desktop] {result.gui_error}，回落系统浏览器")
        # 浏览器 / headless 路径
        plan = _prepare_boot()
        if plan is None:
            return 1
        procs, error = _spawn_stack(plan)
        if error is not None:
            print(f"[desktop] {error}，退出")
            return 1
        if headless:
            print(f"[desktop] 就绪：{plan.web_url}（已设 NO_BROWSER，不自动打开）")
        else:
            print(f"[desktop] 就绪，打开浏览器：{plan.web_url}")
            webbrowser.open(plan.web_url)
        return _watchdog(procs, None)
    except KeyboardInterrupt:
        print("\n[desktop] Ctrl+C，收尾中…")
        return 0
    finally:
        _teardown(procs)


def _desktop_log_path() -> Path | None:
    """frozen + windowed 从 Finder 启动时 stdout 为 None：日志落到
    App Support/logs/desktop.log（超过 2 MB 轮转一份），启动失败才有据可查。"""
    try:
        log_dir = _config_base(_desktop_root()) / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / "desktop.log"
        if path.exists() and path.stat().st_size > 2 * 1024 * 1024:
            path.replace(path.with_name("desktop.log.1"))
        return path
    except OSError:
        return None


def _ensure_stdio() -> None:
    """窗口模式下 stdout/stderr 接到日志文件（启动失败才有据可查），其余情况只统一行缓冲。

    从 Finder / `open` 启动的 .app，stdout 不是 None 而是指向 /dev/null 的文件对象，
    print 不会崩但也没有任何输出可查；所以在 frozen 且 fd 1 不是 tty 时，用 dup2
    把日志文件直接接到 fd 1/2——子进程（API/worker/node）继承同一 fd，日志一并落盘。
    终端里直接跑二进制（tty）保持原样，方便调试。"""
    for name, fd in (("stdout", 1), ("stderr", 2)):
        stream = getattr(sys, name, None)
        redirect = stream is None
        if not redirect and getattr(sys, "frozen", False) and sys.platform == "darwin":
            try:
                redirect = not os.isatty(fd)
            except OSError:
                redirect = True
        if redirect:
            log = _desktop_log_path()
            if log is not None:
                try:
                    log_fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
                    os.dup2(log_fd, fd)
                    os.close(log_fd)
                    setattr(sys, name, open(fd, "a", encoding="utf-8", buffering=1))  # noqa: SIM115
                    continue
                except OSError:
                    pass
            if stream is None:
                setattr(sys, name, open(os.devnull, "w"))  # noqa: SIM115
        try:
            getattr(sys, name).reconfigure(line_buffering=True)  # type: ignore[union-attr]
        except (AttributeError, OSError):
            pass


def _pause_if_frozen() -> None:
    """双击运行时窗口随进程关闭，停一下让输出可读；脚本调用可关掉。"""
    if (
        getattr(sys, "frozen", False)
        and sys.platform
        == "win32"  # mac 窗口版没有控制台可停，input() 只会往日志里写提示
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
    _ensure_stdio()
    # frozen 下 multiprocessing 子进程重入保护（uvicorn reload 关闭，防御性保留）
    import multiprocessing

    multiprocessing.freeze_support()
    _setup_windows_console()
    if sys.platform == "darwin":
        # mac 上 dock 退出/活动监视器杀进程走 SIGTERM，默认行为不跑 finally，
        # 子进程会变孤儿。有应用窗口时必须走关窗（PyObjC 会吞掉委托回调里
        # 抛出的异常，sys.exit 到不了 finally）；无窗口时翻成 SystemExit 让收尾链路执行
        import signal

        signal.signal(
            signal.SIGTERM, lambda *_: desktop_gui.request_quit() or sys.exit(0)
        )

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
