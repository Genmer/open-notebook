"""Tests for packaging/launcher.py — the desktop stack orchestrator.

All subprocesses, port waits and HTTP waits are stubbed; the storage base is
patched into a tmp dir so the real ~/Library/Application Support/OpenNotebook
is never touched. Scripts under packaging/ are loaded by file path
(`import packaging.launcher` would resolve to a site-packages namesake).
"""

import importlib.util
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGING_DIR = REPO_ROOT / "packaging"

STAGE_TEXTS = {
    "正在启动数据库…",
    "正在启动服务（首次启动需要初始化数据库，请稍候）…",
    "正在启动后台任务…",
    "正在启动界面…",
}


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def launcher():
    # launcher.py 顶部 import desktop_gui：先注册同名模块再加载 launcher
    _load_module("desktop_gui", PACKAGING_DIR / "desktop_gui.py")
    return _load_module("desktop_launcher_under_test", PACKAGING_DIR / "launcher.py")


class _FakeProc:
    def __init__(self, cmd, cwd=None, env=None):
        self.cmd = cmd
        self.cwd = cwd
        self.env = env
        self.pid = 0
        self.returncode = 0
        self.terminated = False

    def poll(self):
        return None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0


def _make_plan(launcher, tmp_path):
    return launcher.BootPlan(
        payload=tmp_path,
        data_dir=tmp_path / "data",
        surreal_exe=tmp_path / "surreal",
        web_dir=tmp_path / "web",
        node_exe=tmp_path / "web" / "node",
        db_port=1,
        api_port=2,
        web_port=3,
        instance={
            "SURREAL_USER": "root",
            "SURREAL_PASSWORD": "pw",
            "OPEN_NOTEBOOK_ENCRYPTION_KEY": "key",
        },
        common_env={},
    )


def _stub_waits(launcher, monkeypatch, tcp_ok=True, http_ok=True):
    seen: dict[str, list] = {"tcp": [], "http": []}

    def fake_wait_tcp(port, timeout, on_wait=None, should_abort=None):
        seen["tcp"].append(port)
        if on_wait is not None:
            for elapsed in (0.0, 1.0, 5.0):
                on_wait(elapsed)
        return tcp_ok

    def fake_wait_http(url, timeout, watch=None, on_wait=None, should_abort=None):
        seen["http"].append(url)
        if on_wait is not None:
            for elapsed in (0.0, 1.0, 10.0):
                on_wait(elapsed)
        return http_ok

    monkeypatch.setattr(launcher.subprocess, "Popen", _FakeProc)
    monkeypatch.setattr(launcher, "_wait_tcp", fake_wait_tcp)
    monkeypatch.setattr(launcher, "_wait_http", fake_wait_http)
    return seen


def _record_popen(launcher, monkeypatch, spawned):
    def fake_popen(cmd, cwd=None, env=None):
        proc = _FakeProc(cmd, cwd, env)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(launcher.subprocess, "Popen", fake_popen)


def _fake_desktop_root(launcher, monkeypatch, tmp_path):
    """打桩应用根目录：sidecar 文件齐全，迁移/prompts 不存在（同步逻辑跳过）。"""
    fake_root = tmp_path / "app-root"
    (fake_root / "web").mkdir(parents=True)
    (fake_root / "surreal").write_text("", encoding="utf-8")
    (fake_root / "web" / "node").write_text("", encoding="utf-8")
    monkeypatch.setattr(launcher, "_desktop_root", lambda: fake_root)
    return fake_root


def _stub_free_ports(launcher, monkeypatch):
    # 真实现会短暂 bind 127.0.0.1:8000/5055/3000；测试里绝不碰这些端口
    monkeypatch.setattr(launcher, "_find_free_port", lambda preferred: preferred)


class TestCommonEnv:
    def test_desktop_flags_injected(self, launcher, monkeypatch, tmp_path):
        config_base = tmp_path / "config-base"
        _fake_desktop_root(launcher, monkeypatch, tmp_path)
        monkeypatch.setattr(launcher, "_config_base", lambda root: config_base)
        monkeypatch.delenv("OPEN_NOTEBOOK_DESKTOP_STORAGE_ROOT", raising=False)
        _stub_free_ports(launcher, monkeypatch)
        plan = launcher._prepare_boot()

        assert plan is not None
        assert plan.common_env["OPEN_NOTEBOOK_DESKTOP"] == "1"
        assert plan.common_env["OPEN_NOTEBOOK_DESKTOP_HOME"] == str(config_base)

    def test_nothing_written_to_real_app_support(self, launcher, monkeypatch, tmp_path):
        config_base = tmp_path / "config-base"
        _fake_desktop_root(launcher, monkeypatch, tmp_path)
        monkeypatch.setattr(launcher, "_config_base", lambda root: config_base)
        monkeypatch.delenv("OPEN_NOTEBOOK_DESKTOP_STORAGE_ROOT", raising=False)
        _stub_free_ports(launcher, monkeypatch)
        launcher._prepare_boot()
        # 数据目录、instance.env、迁移副本都落在打桩目录下
        assert (config_base / "data").is_dir()
        assert (config_base / "data" / "instance.env").exists()


class TestSpawnStackProgress:
    def _record(self):
        calls: list[tuple[str, int]] = []

        def progress(text, percent):
            calls.append((text, percent))

        return calls, progress

    def test_progress_monotonic_and_ends_at_90(self, launcher, monkeypatch, tmp_path):
        _stub_waits(launcher, monkeypatch)
        calls, progress = self._record()
        procs, error = launcher._spawn_stack(_make_plan(launcher, tmp_path), progress)

        assert error is None
        assert len(procs) == 4
        percents = [percent for _, percent in calls]
        assert percents == sorted(percents)
        assert all(0 <= percent <= 100 for percent in percents)
        assert percents[-1] == 90
        assert set(text for text, _ in calls) <= STAGE_TEXTS
        # 第一跳是数据库阶段的起点
        assert calls[0] == ("正在启动数据库…", 3)

    def test_stage_ends_jump_to_band_endpoints(self, launcher, monkeypatch, tmp_path):
        _stub_waits(launcher, monkeypatch)
        calls, progress = self._record()
        launcher._spawn_stack(_make_plan(launcher, tmp_path), progress)
        assert ("正在启动数据库…", 15) in calls
        assert ("正在启动服务（首次启动需要初始化数据库，请稍候）…", 70) in calls
        assert ("正在启动后台任务…", 75) in calls
        assert ("正在启动界面…", 90) in calls

    def test_retry_starts_from_zero_again(self, launcher, monkeypatch, tmp_path):
        _stub_waits(launcher, monkeypatch)
        first, first_progress = self._record()
        launcher._spawn_stack(_make_plan(launcher, tmp_path), first_progress)
        assert first[-1][1] == 90
        second, second_progress = self._record()
        launcher._spawn_stack(_make_plan(launcher, tmp_path), second_progress)
        # 第二轮（重试）从起点重新开始，而不是接着 90
        assert second[0] == ("正在启动数据库…", 3)
        assert second[-1][1] == 90

    def test_tcp_failure_returns_error_without_progressing(
        self, launcher, monkeypatch, tmp_path
    ):
        _stub_waits(launcher, monkeypatch, tcp_ok=False)
        calls, progress = self._record()
        procs, error = launcher._spawn_stack(_make_plan(launcher, tmp_path), progress)

        assert error == "SurrealDB 30 秒内未就绪"
        assert len(procs) == 1  # 只有 surrealdb 被拉起
        assert all(text == "正在启动数据库…" for text, _ in calls)
        assert max(percent for _, percent in calls) < 15

    def test_default_progress_accepts_two_args(self, launcher, monkeypatch, tmp_path):
        # run_root 的无界面 / 浏览器路径走这个默认回调
        _stub_waits(launcher, monkeypatch)
        procs, error = launcher._spawn_stack(_make_plan(launcher, tmp_path))
        assert error is None
        assert len(procs) == 4

    def test_on_wait_receives_monotonic_elapsed(self, launcher, monkeypatch, tmp_path):
        elapsed_seen: list[float] = []

        def fake_wait_tcp(port, timeout, on_wait=None, should_abort=None):
            if on_wait is not None:
                for elapsed in (0.5, 2.0, 7.5):
                    elapsed_seen.append(elapsed)
                    on_wait(elapsed)
            return True

        monkeypatch.setattr(launcher.subprocess, "Popen", _FakeProc)
        monkeypatch.setattr(launcher, "_wait_tcp", fake_wait_tcp)
        monkeypatch.setattr(
            launcher,
            "_wait_http",
            lambda url, timeout, watch=None, on_wait=None, should_abort=None: True,
        )
        calls, progress = self._record()
        launcher._spawn_stack(_make_plan(launcher, tmp_path), progress)
        assert elapsed_seen == [0.5, 2.0, 7.5]
        db_percents = [percent for text, percent in calls if text == "正在启动数据库…"]
        assert db_percents[0] == 3
        assert db_percents == sorted(db_percents)

    @pytest.mark.parametrize("exc", [SystemExit, RuntimeError])
    def test_exception_tears_down_started_procs(
        self, launcher, monkeypatch, tmp_path, exc
    ):
        spawned: list[_FakeProc] = []
        _record_popen(launcher, monkeypatch, spawned)

        def fake_wait_tcp(port, timeout, on_wait=None, should_abort=None):
            raise exc()

        monkeypatch.setattr(launcher, "_wait_tcp", fake_wait_tcp)
        monkeypatch.setattr(launcher, "_wait_http", lambda *a, **k: True)
        with pytest.raises(exc):
            launcher._spawn_stack(_make_plan(launcher, tmp_path))
        # 已拉起的 surrealdb 必须先收尾，异常才继续往上抛
        assert len(spawned) == 1
        assert spawned[0].terminated


class TestAbortDuringWait:
    def test_abort_mid_boot_returns_started_procs(
        self, launcher, monkeypatch, tmp_path
    ):
        state = {"aborted": False}

        def fake_wait_tcp(port, timeout, on_wait=None, should_abort=None):
            return True  # surrealdb 正常就绪

        def fake_wait_http(url, timeout, watch=None, on_wait=None, should_abort=None):
            state["aborted"] = True  # 第一次轮询后模拟用户请求退出
            return False

        spawned: list[_FakeProc] = []
        _record_popen(launcher, monkeypatch, spawned)
        monkeypatch.setattr(launcher, "_wait_tcp", fake_wait_tcp)
        monkeypatch.setattr(launcher, "_wait_http", fake_wait_http)

        procs, error = launcher._spawn_stack(
            _make_plan(launcher, tmp_path),
            lambda _text, _percent: None,
            lambda: state["aborted"],
        )

        assert error is None  # 被中止不算失败，交给调用方按退出处理
        assert len(procs) == 2
        assert [name for name, _proc in procs] == ["surrealdb", "api"]
        assert procs == [("surrealdb", spawned[0]), ("api", spawned[1])]

    def test_timeout_text_unchanged_when_not_aborted(
        self, launcher, monkeypatch, tmp_path
    ):
        spawned: list[_FakeProc] = []
        _record_popen(launcher, monkeypatch, spawned)

        def fake_wait_tcp(port, timeout, on_wait=None, should_abort=None):
            return True

        def fake_wait_http(url, timeout, watch=None, on_wait=None, should_abort=None):
            return False  # 真超时（should_abort 恒为 False）

        monkeypatch.setattr(launcher, "_wait_tcp", fake_wait_tcp)
        monkeypatch.setattr(launcher, "_wait_http", fake_wait_http)

        procs, error = launcher._spawn_stack(
            _make_plan(launcher, tmp_path), lambda _text, _percent: None, lambda: False
        )
        assert error == "API 未就绪（数据库迁移失败或启动崩溃）"
        assert len(procs) == 2


class TestWaitFunctionsAbort:
    """真等待函数：不传 should_abort 行为不变；传入后一个轮询周期内返回。
    本机环回连接会被代理层接受，不能用「连不上的端口」模拟不就绪，一律打桩。"""

    def test_wait_tcp_without_abort_times_out(self, launcher, monkeypatch):
        def refused(address, timeout=None):
            raise OSError("connection refused")

        monkeypatch.setattr(launcher.socket, "create_connection", refused)
        assert launcher._wait_tcp(12345, 0.4) is False

    def test_wait_tcp_aborts_before_timeout(self, launcher, monkeypatch):
        dials = {"n": 0}

        def refused(address, timeout=None):
            dials["n"] += 1
            raise OSError("connection refused")

        monkeypatch.setattr(launcher.socket, "create_connection", refused)
        polls = {"n": 0}

        def should_abort():
            polls["n"] += 1
            return polls["n"] > 2  # 前两轮放行，第三轮起中止

        started = time.monotonic()
        assert launcher._wait_tcp(12345, 30, should_abort=should_abort) is False
        assert time.monotonic() - started < 10  # 30 秒超时远未到
        assert dials["n"] == 2  # 第三轮在拨号前就退出

    def test_wait_tcp_aborts_before_first_dial(self, launcher):
        started = time.monotonic()
        assert launcher._wait_tcp(12345, 30, should_abort=lambda: True) is False
        assert time.monotonic() - started < 5

    def test_wait_http_without_abort_times_out(self, launcher, monkeypatch):
        def refused(url, timeout=None):
            raise OSError("connection refused")

        monkeypatch.setattr(launcher, "urlopen", refused)
        assert launcher._wait_http("http://127.0.0.1:1/health", 0.4) is False

    def test_wait_http_aborts_before_first_request(self, launcher):
        started = time.monotonic()
        assert (
            launcher._wait_http(
                "http://127.0.0.1:1/health", 30, should_abort=lambda: True
            )
            is False
        )
        assert time.monotonic() - started < 5


class TestBootPlanUrl:
    def test_web_url_property(self, launcher, tmp_path):
        plan = _make_plan(launcher, tmp_path)
        assert plan.web_url == "http://127.0.0.1:3/"
