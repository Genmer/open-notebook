"""Tests for packaging/desktop_gui.py — the splash/main window state machine.

pywebview is replaced by a fake module (no `start` attribute, so any
webview.start() call fails loudly). Events fire synchronously in a worker
thread like the real Event.set. desktop_gui.run() is never called here.
"""

import importlib.util
import sys
import threading
import time
import types
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGING_DIR = REPO_ROOT / "packaging"

# 跨窗口共享的操作顺序记录：("show"/"destroy", window)
EVENT_LOG: list[tuple[str, object]] = []


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class FakeEvent:
    def __init__(self):
        self._handlers = []

    def __iadd__(self, handler):
        self._handlers.append(handler)
        return self

    def fire(self):
        # 真实 pywebview 的 Event.set 默认在新线程执行回调
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        for handler in list(self._handlers):
            handler()


class FakeWindow:
    def __init__(self, title, index, **kwargs):
        self.title = title
        self.index = index
        self.width = kwargs.get("width", 0)
        self.height = kwargs.get("height", 0)
        self.events = SimpleNamespace(loaded=FakeEvent(), closed=FakeEvent())
        self.shown_count = 0
        self.destroyed = False

    def show(self):
        self.shown_count += 1
        EVENT_LOG.append(("show", self))

    def destroy(self):
        self.destroyed = True
        EVENT_LOG.append(("destroy", self))
        self.events.closed.fire()  # pywebview 的 destroy 会触发 closed


@pytest.fixture
def gui(monkeypatch):
    EVENT_LOG.clear()
    fake_webview = cast(Any, types.ModuleType("webview"))
    fake_webview.windows = []

    def create_window(title=None, **kwargs):
        window = FakeWindow(title, next(counter), **kwargs)
        fake_webview.windows.append(window)
        return window

    counter = count()
    fake_webview.create_window = create_window
    fake_menu = cast(Any, types.ModuleType("webview.menu"))
    fake_menu.Menu = lambda *a, **k: SimpleNamespace(args=a)
    fake_menu.MenuAction = lambda *a, **k: SimpleNamespace(args=a)
    fake_menu.MenuSeparator = lambda *a, **k: SimpleNamespace()
    fake_webview.menu = fake_menu
    # 不提供 start：任何 webview.start() 调用都会 AttributeError
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setitem(sys.modules, "webview.menu", fake_menu)
    module = _load_module("desktop_gui_under_test", PACKAGING_DIR / "desktop_gui.py")
    return module, fake_webview


def wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _make_shell(module):
    def watchdog(procs, stop):
        stop.wait(5)
        return 0

    return module.DesktopShell(
        prepare=lambda: SimpleNamespace(web_url="http://127.0.0.1:3000/"),
        spawn_stack=lambda plan, progress, should_abort: ([("web", object())], None),
        teardown=lambda procs: None,
        watchdog=watchdog,
    )


def _open_main(module, shell):
    shell.plan = SimpleNamespace(web_url="http://127.0.0.1:3000/")
    shell._splash = module._create_splash(shell)
    shell._open_main()
    return shell._main


class TestSplashHtml:
    def test_determinate_bar(self):
        module = _load_module(
            "desktop_gui_html_probe", PACKAGING_DIR / "desktop_gui.py"
        )
        html = module.SPLASH_HTML
        assert "width:30%" not in html
        assert "@keyframes slide" not in html
        assert "width:0" in html
        assert "transition:width .25s linear" in html
        assert "s.percent" in html

    def test_error_branch_keeps_polling(self, gui):
        module, _ = gui
        html = module.SPLASH_HTML
        # 错误分支不再退出轮询循环（点重试后要能恢复进度画面）；
        # 唯一允许的 return 是键盘监听里那个
        assert html.count("return;") == 1
        assert "continue;" in html

    def test_stage_dict_carries_percent(self, gui):
        module, _ = gui
        shell = _make_shell(module)
        assert shell.stage()["percent"] == 0
        shell._progress("正在启动数据库…", 3)
        assert shell.stage() == {
            "state": "starting",
            "text": "正在启动数据库…",
            "percent": 3,
        }


class TestProgressPercent:
    def test_percent_monotonic(self, gui):
        module, _ = gui
        shell = _make_shell(module)
        shell._progress("正在启动数据库…", 10)
        shell._progress("正在启动数据库…", 5)  # 回退被夹住
        assert shell.stage()["percent"] == 10
        assert shell._percent == 10
        shell._progress("正在启动界面…", 40)
        assert shell.stage()["percent"] == 40
        assert shell.stage()["state"] == "starting"

    def test_percent_caps_at_100(self, gui):
        module, _ = gui
        shell = _make_shell(module)
        shell._progress("正在启动界面…", 500)
        assert shell._percent == 100


class TestRevealFlow:
    def test_loaded_then_page_ready_shows_once(self, gui, monkeypatch, capsys):
        module, _ = gui
        monkeypatch.setattr(module, "SPLASH_EXIT_DELAY_SECONDS", 0.05)
        shell = _make_shell(module)
        main = _open_main(module, shell)
        splash = shell._splash

        main.events.loaded.fire()
        time.sleep(0.15)
        assert not main.shown_count  # loaded 之后仍不显示

        shell.page_ready()
        assert wait_until(lambda: main.shown_count == 1)
        assert wait_until(lambda: splash.destroyed, timeout=2)
        # show 必须先于启动窗口销毁（零窗口 = 应用退出）
        assert EVENT_LOG.index(("show", main)) < EVENT_LOG.index(("destroy", splash))

        # 重复通知、重复 loaded 都不再显示
        shell.page_ready()
        main.events.loaded.fire()
        time.sleep(0.3)
        assert main.shown_count == 1

    def test_page_ready_before_loaded_shows(self, gui):
        module, _ = gui
        shell = _make_shell(module)
        main = _open_main(module, shell)

        shell.page_ready()  # 通知早于 loaded 到达
        main.events.loaded.fire()
        assert wait_until(lambda: main.shown_count == 1)

    def test_timeout_reveals_without_notification(self, gui, monkeypatch, capsys):
        module, _ = gui
        monkeypatch.setattr(module, "PAGE_READY_TIMEOUT_SECONDS", 0.2)
        shell = _make_shell(module)
        main = _open_main(module, shell)

        assert wait_until(lambda: main.shown_count == 1, timeout=3)
        # show() 先于日志行写入（_reveal_main 尾部才打日志），日志也要等
        assert wait_until(lambda: "超时" in capsys.readouterr().out, timeout=2)

    def test_loaded_notification_and_timer_together_show_once(self, gui, monkeypatch):
        module, _ = gui
        monkeypatch.setattr(module, "PAGE_READY_TIMEOUT_SECONDS", 0.2)
        monkeypatch.setattr(module, "SPLASH_EXIT_DELAY_SECONDS", 0.05)
        shell = _make_shell(module)
        main = _open_main(module, shell)

        shell.page_ready()
        main.events.loaded.fire()
        time.sleep(0.5)  # 定时器截止时间也已过去
        assert main.shown_count == 1

    def test_stop_during_wait_never_shows(self, gui, monkeypatch):
        module, _ = gui
        monkeypatch.setattr(module, "PAGE_READY_TIMEOUT_SECONDS", 0.2)
        shell = _make_shell(module)
        main = _open_main(module, shell)

        main.events.loaded.fire()
        time.sleep(0.15)  # 等 loaded 回调进入等待循环
        shell.stop.set()
        time.sleep(0.5)  # 定时器截止时间也已过去
        assert main.shown_count == 0


class TestCloseAndStaleEvents:
    def test_close_main_clears_pending_state(self, gui):
        module, _ = gui
        shell = _make_shell(module)
        main = _open_main(module, shell)
        token_after_open = shell._reveal_token
        timer = shell._reveal_timer
        assert timer is not None
        shell._page_ready.set()

        shell._close_main()

        assert shell._main is None
        assert shell._reveal_timer is None
        assert shell._reveal_token == token_after_open + 1
        assert not shell._page_ready.is_set()
        assert timer.finished.is_set()
        assert main.destroyed

    def test_stale_loaded_event_does_not_show_new_window(self, gui):
        module, _ = gui
        shell = _make_shell(module)
        shell.plan = SimpleNamespace(web_url="http://127.0.0.1:3000/")
        shell._splash = module._create_splash(shell)
        shell._open_main()
        stale = shell._main
        shell._close_main()
        shell._open_main()
        current = shell._main

        stale.events.loaded.fire()  # 上一轮窗口迟到的 loaded
        time.sleep(0.3)
        assert current.shown_count == 0

        shell.page_ready()
        current.events.loaded.fire()
        assert wait_until(lambda: current.shown_count == 1)


class TestBootRetry:
    def test_retry_resets_percent_to_zero(self, gui, monkeypatch):
        module, _ = gui
        monkeypatch.setattr(module, "PAGE_READY_TIMEOUT_SECONDS", 5.0)
        rounds = {"n": 0}
        round2_percent_at_entry: list[int] = []
        shell_holder: dict[str, Any] = {}

        def spawn_stack(plan, progress, should_abort):
            rounds["n"] += 1
            if rounds["n"] == 1:
                progress("正在启动数据库…", 3)
                progress("正在启动界面…", 90)
                return [], "boom"
            shell = shell_holder["shell"]
            # error/重试阶段的 stage 字典不带 percent（启动页 JS 按 0 处理），读内部值
            round2_percent_at_entry.append(shell._percent)
            progress("正在启动数据库…", 3)
            return [("web", object())], None

        def watchdog(procs, stop):
            stop.wait(5)
            return 0

        shell = module.DesktopShell(
            prepare=lambda: SimpleNamespace(web_url="http://127.0.0.1:3000/"),
            spawn_stack=spawn_stack,
            teardown=lambda procs: None,
            watchdog=watchdog,
        )
        shell_holder["shell"] = shell
        thread = threading.Thread(target=shell.boot, daemon=True)
        thread.start()

        assert wait_until(lambda: shell.stage()["state"] == "error")
        assert shell._percent == 90

        shell.retry()
        assert wait_until(lambda: shell._main is not None)
        # 重试后百分比从 0 重新开始，再由 _open_main 提到 90
        assert round2_percent_at_entry == [0]
        assert shell._percent == 90
        assert shell.stage()["text"] == "正在加载界面…"

        shell.stop.set()
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert shell.exit_code == 0


class TestChildDeathErrorWindow:
    """主窗口显示后子进程挂掉：错误窗口必须保持到用户选择；程序自己销毁
    主窗口（_close_main）不能被当成用户关窗。"""

    @staticmethod
    def _shell_with_dying_child(module):
        watchdog_rounds = {"n": 0}
        main_shown = threading.Event()

        def watchdog(procs, stop):
            watchdog_rounds["n"] += 1
            if watchdog_rounds["n"] == 1:
                main_shown.wait(5)  # 等测试把主窗口显示出来，再让子进程挂掉
                return 1
            stop.wait(5)
            return 0

        shell = module.DesktopShell(
            prepare=lambda: SimpleNamespace(web_url="http://127.0.0.1:3000/"),
            spawn_stack=lambda plan, progress, should_abort: (
                [("web", object())],
                None,
            ),
            teardown=lambda procs: None,
            watchdog=watchdog,
        )
        return shell, main_shown

    def _boot_until_error(self, module, shell, main_shown):
        shell.plan = SimpleNamespace(web_url="http://127.0.0.1:3000/")
        thread = threading.Thread(target=shell.boot, daemon=True)
        thread.start()
        assert wait_until(lambda: shell._main is not None)
        main1 = shell._main
        shell.page_ready()
        main1.events.loaded.fire()
        assert wait_until(lambda: main1.shown_count == 1)
        main_shown.set()  # 放行看门狗：子进程挂掉
        assert wait_until(lambda: shell.stage()["state"] == "error")
        error_splash = shell._splash
        assert error_splash is not None
        return thread, main1, error_splash

    def test_error_window_stays_until_retry_relaunches(self, gui, monkeypatch):
        module, _ = gui
        monkeypatch.setattr(module, "PAGE_READY_TIMEOUT_SECONDS", 5.0)
        shell, main_shown = self._shell_with_dying_child(module)
        thread, main1, error_splash = self._boot_until_error(module, shell, main_shown)

        time.sleep(0.3)  # 给错误的 closed 事件留出到达时间
        assert not shell.stop.is_set()  # 程序自己关主窗口 ≠ 用户关窗
        assert not error_splash.destroyed
        assert thread.is_alive()

        # 用户选重试 → 重新拉栈、重新显示主窗口
        shell.retry()
        assert wait_until(lambda: shell._main is not None and shell._main is not main1)
        assert shell.stage()["state"] == "loading"
        main2 = shell._main
        shell.page_ready()
        main2.events.loaded.fire()
        assert wait_until(lambda: main2.shown_count == 1)

        shell.stop.set()
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert shell.exit_code == 0

    def test_error_window_stays_until_quit(self, gui, monkeypatch):
        module, _ = gui
        monkeypatch.setattr(module, "PAGE_READY_TIMEOUT_SECONDS", 5.0)
        shell, main_shown = self._shell_with_dying_child(module)
        thread, _main1, error_splash = self._boot_until_error(module, shell, main_shown)

        time.sleep(0.3)
        assert not shell.stop.is_set()
        assert not error_splash.destroyed
        assert thread.is_alive()

        shell.quit()  # 用户点退出：choice=quit + request_quit（stop + 关所有窗口）
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert shell.exit_code == 1
