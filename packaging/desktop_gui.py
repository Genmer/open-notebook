"""Open Notebook 桌面版应用窗口（pywebview → macOS WKWebView / Windows WebView2）。

取代旧的 `webbrowser.open`：双击 .app 立刻弹出启动页（logo 动画 + 阶段文字），
进程栈在 boot 线程拉起；就绪后在同一应用内打开主窗口加载前端，关掉主窗口 =
退出应用（启动器逆序收尾子进程）。Dock 图标不再空跳——pywebview 是真正的
NSApplication，窗口一出来就算启动完成。

启动失败 / 运行中子进程挂掉：弹出错误窗口给「重试」「退出」两个按钮，重试会先
收尾残留子进程、重新探测端口再拉一遍；超时无人操作自动退出。

退路：OPEN_NOTEBOOK_DESKTOP_BROWSER=1 强制走系统浏览器（旧行为）；
pywebview 导入/初始化失败也自动回落浏览器，功能不受影响。

线程模型（改前先读）：
- webview.start() 必须占主线程（Cocoa 要求），进程栈编排 + 看门狗跑在 boot 线程
- 阶段状态通过 js_api 暴露给启动页，由页面 JS 轮询读取。不用 evaluate_js：
  页面还没加载完时调用会静默丢失
- 主窗口等「页面就绪」通知再显示：等待在 loaded 事件回调线程里轮询，另有
  PAGE_READY_TIMEOUT_SECONDS 定时器兜底；pywebview 的事件回调默认在新线程执行
  （webview/event.py 的 Event.set），阻塞等待不会卡界面线程
- 页面就绪通知（js_api page_ready）可能早于 loaded 事件到达（pywebview 在页面
  load 之后才注入桥接，React 可能更早渲染完），两个触发点先后任意，都只显示一次
- 关窗顺序：先 show 主窗口再关启动页——pywebview 在最后一个窗口关闭时退出
  GUI 循环，反过来会在一瞬间零窗口导致应用直接退出；子进程挂掉时同样要先建
  错误窗口、再关主窗口
- SIGTERM（Dock 退出）有两道坑：PyObjC 会吞掉委托回调里抛出的异常（sys.exit 到不了
  finally），且 Cocoa 空闲时主线程不在执行 Python，signal.signal 的处理器根本不会被
  调用（PyObjCTools.MachSignals 实测在 pywebview 的 run loop 下也不送达）。用
  signal.set_wakeup_fd + 读线程，收到后 request_quit() → 关窗 → start() 正常
  返回 → 启动器收尾
"""

from __future__ import annotations

import os
import signal
import threading
import time
import traceback
import webbrowser
from dataclasses import dataclass, field
from typing import Any, Callable

ProgressFn = Callable[[str, int], None]  # 第二个参数：0-100 的进度百分比
AbortFn = Callable[[], bool]
Proc = tuple[str, Any]
Procs = list[Proc]
PrepareFn = Callable[[], Any]
SpawnFn = Callable[[Any, ProgressFn, AbortFn], tuple[Procs, str | None]]
TeardownFn = Callable[[Procs], None]
WatchdogFn = Callable[[Procs, threading.Event], int]

WINDOW_TITLE = "Open Notebook"
NAVY = "#0e1629"
ERROR_AUTO_QUIT_SECONDS = 60
PAGE_READY_TIMEOUT_SECONDS = 15.0  # 从主窗口创建起算
SPLASH_EXIT_DELAY_SECONDS = 0.25  # 主窗口显示后，启动窗口再停留这么久才销毁
T0 = time.monotonic()  # 模块导入 ≈ 进程启动；日志里的 +N.Ns 都以此为起点


def log(message: str) -> None:
    """启动器与窗口模块共用：带启动耗时的日志行（stdout 已接到日志文件）。"""
    print(f"[desktop +{time.monotonic() - T0:5.1f}s] {message}", flush=True)


SPLASH_SIZE = (560, 380)
MAIN_SIZE = (1280, 840)
MAIN_MIN_SIZE = (1024, 640)

# 启动页：深蓝底 + 应用图标（几何与 packaging/icons/open-notebook.svg 一致）。
# N 的斜笔用 stroke-dashoffset 画出来，两竖先后浮现，整体呼吸；阶段文字 + 百分比进度条。
# state=error 时显示「重试 / 退出」按钮（pywebview.api.retry / quit）。
SPLASH_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><style>
  html,body{margin:0;height:100%;background:transparent;overflow:hidden;
    font-family:-apple-system,"PingFang SC","Helvetica Neue",sans-serif;
    -webkit-user-select:none;user-select:none;cursor:default}
  .card{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;
    justify-content:center;gap:22px;
    background:radial-gradient(120% 90% at 22% 0%,#1d2f57 0%,#0e1629 62%,#0a1120 100%)}
  .logo{width:136px;height:136px;border-radius:31px;position:relative;
    background:linear-gradient(135deg,#2ee6d6,#009488);
    box-shadow:0 18px 40px rgba(0,0,0,.45),inset 0 1px 0 rgba(255,255,255,.25);
    animation:breathe 2.8s 1.3s ease-in-out infinite}
  .logo svg{position:absolute;inset:0;width:100%;height:100%}
  .stem{fill:#0e1629;opacity:0;animation:pop .45s ease forwards}
  .stemL{animation-delay:.05s}.stemR{animation-delay:.75s}
  .diag{fill:none;stroke:#0e1629;stroke-width:118;stroke-linecap:round;
    stroke-dasharray:480;stroke-dashoffset:480;
    animation:draw .8s .3s cubic-bezier(.2,.7,.2,1) forwards}
  @keyframes draw{to{stroke-dashoffset:0}}
  @keyframes pop{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}
  @keyframes breathe{0%,100%{transform:scale(1)}50%{transform:scale(1.04)}}
  .title{color:#fdfefd;font-size:23px;font-weight:600;letter-spacing:.3px;
    opacity:0;animation:fade .5s .9s forwards}
  .stage{color:#a3c3d8;font-size:13px;height:18px;opacity:0;animation:fade .5s 1.1s forwards}
  .bar{width:220px;height:4px;border-radius:2px;background:rgba(255,255,255,.13);
    overflow:hidden;opacity:0;animation:fade .5s 1.1s forwards}
  .bar i{display:block;height:100%;width:0;border-radius:2px;
    background:linear-gradient(90deg,#2ee6d6,#00c2b6);transition:width .25s linear}
  @keyframes fade{to{opacity:1}}
  .err{display:none;color:#ff9d95;font-size:12px;line-height:1.6;max-width:440px;
    text-align:center;padding:0 24px}
  .btns{display:none;gap:12px;margin-top:2px}
  .btns button{font:inherit;font-size:13px;padding:7px 22px;border-radius:8px;cursor:pointer;
    border:1px solid transparent;transition:filter .15s}
  .btns button:hover{filter:brightness(1.12)}
  .btns button:active{filter:brightness(.9)}
  .btns .primary{background:linear-gradient(135deg,#2ee6d6,#00b3a6);color:#062024;font-weight:600;
    box-shadow:0 6px 18px rgba(0,194,182,.25)}
  .btns .ghost{background:rgba(255,255,255,.06);color:#c5d2df;border-color:rgba(255,255,255,.14)}
  .hint{display:none;color:#5f7288;font-size:11px;margin-top:-10px}
</style></head>
<body>
<div class="card">
  <div class="logo"><svg viewBox="0 0 1024 1024">
    <rect class="stem stemL" x="281" y="300" width="118" height="440" rx="59"/>
    <path class="diag" d="M340 681 L684 359"/>
    <g class="stem stemR">
      <circle cx="684" cy="359" r="59"/>
      <path d="M625 359 h118 v381 l-59 -56 l-59 56 z"/>
    </g>
  </svg></div>
  <div class="title">Open Notebook</div>
  <div class="stage" id="stage">正在启动…</div>
  <div class="bar" id="bar"><i></i></div>
  <div class="err" id="err"></div>
  <div class="btns" id="btns">
    <button class="primary" id="retry">重试</button>
    <button class="ghost" id="quit">退出</button>
  </div>
  <div class="hint" id="hint"></div>
</div>
<script>
(async function () {
  const $ = (id) => document.getElementById(id);
  const stage = $('stage'), bar = $('bar'), err = $('err'), btns = $('btns'), hint = $('hint');
  const ready = new Promise((resolve) => {
    if (window.pywebview && window.pywebview.api) resolve();
    else window.addEventListener('pywebviewready', resolve, { once: true });
  });
  $('retry').addEventListener('click', () => window.pywebview.api.retry());
  $('quit').addEventListener('click', () => window.pywebview.api.quit());
  document.addEventListener('keydown', (e) => {
    if (btns.style.display !== 'flex') return;
    if (e.key === 'Enter') window.pywebview.api.retry();
    if (e.key === 'Escape') window.pywebview.api.quit();
  });
  await ready;
  const api = () => window.pywebview.api;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let countdown = null;
  let inError = false;
  while (true) {
    let s;
    try { s = await api().stage(); }
    catch (e) { await sleep(300); continue; }
    if (!s) break;
    if (s.state === 'error') {
      // 只在刚进入错误态时聚焦、起一次倒计时；循环保持轮询，
      // 点重试回到 starting 后要能恢复进度画面
      if (!inError) {
        inError = true;
        $('retry').focus();
        if (s.timeout) {
          const until = Date.now() + s.timeout * 1000;
          hint.style.display = 'block';
          const tick = () => { const left = Math.max(0, Math.round((until - Date.now()) / 1000));
            hint.textContent = left > 0 ? `${left} 秒后自动退出 · Enter 重试 · Esc 退出` : ''; };
          tick(); clearInterval(countdown); countdown = setInterval(tick, 500);
        }
      }
      stage.style.display = 'none'; bar.style.display = 'none';
      err.style.display = 'block'; err.textContent = s.text;
      btns.style.display = 'flex';
      await sleep(200);
      continue;
    }
    inError = false;
    clearInterval(countdown); countdown = null;
    err.style.display = 'none'; btns.style.display = 'none'; hint.style.display = 'none';
    stage.style.display = ''; bar.style.display = '';
    stage.textContent = s.text;
    bar.firstElementChild.style.width = Math.max(0, Math.min(100, Number(s.percent) || 0)) + '%';
    await sleep(200);
  }
})();
</script>
</body></html>
"""


@dataclass
class GuiResult:
    exit_code: int
    procs: Procs
    gui_error: str | None = (
        None  # GUI 栈起不来时的原因（此时 procs 必为空，调用方可回落浏览器）
    )


def available() -> bool:
    """pywebview 能否导入（frozen 下缺 hidden import 时这里就会 False，调用方回落浏览器）。"""
    try:
        import webview  # noqa: F401

        return True
    except Exception:
        return False


@dataclass
class _Choice:
    """错误窗口上用户的选择：retry / quit。"""

    event: threading.Event = field(default_factory=threading.Event)
    value: str | None = None

    def set(self, value: str) -> None:
        self.value = value
        self.event.set()

    def wait(self, timeout: float, abort: threading.Event) -> str:
        """等到用户选择、超时或 abort（关窗/退出）；超时与 abort 都按 quit 处理。"""
        deadline = time.monotonic() + timeout
        while not self.event.wait(0.2):
            if abort.is_set() or time.monotonic() > deadline:
                return "quit"
        return self.value or "quit"

    def clear(self) -> None:
        self.value = None
        self.event.clear()


class DesktopShell:
    """启动页 + 主窗口的状态机；js_api 方法直接暴露给两个窗口的 JS。"""

    def __init__(
        self,
        prepare: PrepareFn,
        spawn_stack: SpawnFn,
        teardown: TeardownFn,
        watchdog: WatchdogFn,
    ) -> None:
        self._prepare = prepare
        self._spawn_stack = spawn_stack
        self._teardown = teardown
        self._watchdog = watchdog
        self._lock = (
            threading.RLock()
        )  # boot 失败分支持锁调 _close_main/_set_stage，需可重入
        self._stage: dict[str, Any] = {
            "state": "starting",
            "text": "正在启动…",
            "percent": 0,
        }
        self._percent = 0
        self._page_ready = threading.Event()
        self._reveal_timer: threading.Timer | None = None
        self._reveal_token = 0
        self._main_created_at = 0.0
        self._procs: Procs = []
        self._splash: Any = None
        self._main: Any = None
        self._main_shown = False
        self._choice = _Choice()
        self.stop = threading.Event()
        self.boot_done = threading.Event()
        self.exit_code = 1
        self.plan: Any = None

    # ---- js_api（启动页和主窗口共用）----
    def stage(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._stage)

    def page_ready(self) -> None:
        """前端首次渲染完可交互页面后调用。可能早于 loaded 事件到达。"""
        if not self._page_ready.is_set():
            log("收到页面就绪通知")
        self._page_ready.set()

    def retry(self) -> None:
        self._choice.set("retry")

    def quit(self) -> None:
        self._choice.set("quit")
        self.request_quit()

    # ---- 控制 ----
    def request_quit(self) -> None:
        """SIGTERM / 菜单退出 / JS quit() 统一入口：关掉所有窗口让 GUI 循环自然结束。"""
        self.stop.set()
        self._choice.set("quit")
        self._close_all()

    def _close_all(self) -> None:
        import webview

        for w in list(webview.windows):
            try:
                w.destroy()
            except Exception:
                pass

    def _set_stage(self, state: str, text: str, **extra: Any) -> None:
        with self._lock:
            self._stage = {"state": state, "text": text, **extra}
        log(f"{text}")

    def _progress(self, text: str, percent: int) -> None:
        percent = min(100, max(self._percent, percent))  # 只增不减
        self._percent = percent
        if text != self._stage.get("text"):
            log(text)  # 同一阶段内的平滑前进不刷日志
        with self._lock:
            self._stage = {"state": "starting", "text": text, "percent": percent}

    # ---- boot 线程 ----
    def boot(self) -> None:
        try:
            while True:
                procs, error = self._try_spawn()
                self._procs = procs
                if error is None:
                    if self.stop.is_set():
                        break
                    self._open_main()
                    # 阻塞到用户关窗（0）或某个子进程挂掉（1）
                    code = self._watchdog(procs, self.stop)
                    self.exit_code = 0 if code == 0 else 1
                    if code == 0:
                        break
                    error = "服务意外退出，可以重试（详情见桌面日志）"
                # 失败：先建错误窗口再关主窗口（零窗口 = 应用退出），收尾残留子进程。
                # 四步必须原子（_reveal_main 可能同时在等待），锁为 RLock
                with self._lock:
                    self._choice.clear()
                    self._set_stage("error", error, timeout=ERROR_AUTO_QUIT_SECONDS)
                    self._ensure_error_window()
                    if self._main is not None:
                        self._close_main()
                self._teardown(procs)
                self._procs = []
                if self._choice.wait(ERROR_AUTO_QUIT_SECONDS, self.stop) != "retry":
                    break
                self.exit_code = 1
                self._percent = 0
                self._set_stage("starting", "正在重新启动…")
                log("用户选择重试")
        except Exception as e:  # 状态机本身的异常：停在错误窗口，不留半拉子进程
            traceback.print_exc()
            self.exit_code = 1
            try:
                self._teardown(self._procs)
                self._procs = []
            except Exception:
                pass
            self._choice.clear()
            self._set_stage("error", f"启动异常：{e}", timeout=ERROR_AUTO_QUIT_SECONDS)
            try:
                self._ensure_error_window()
            except Exception:
                pass
            self._choice.wait(ERROR_AUTO_QUIT_SECONDS, self.stop)
        finally:
            # 子进程挂掉 / 启动失败 / 用户退出 → 关掉剩余窗口，start() 才会返回
            self._close_all()
            self.boot_done.set()

    def _try_spawn(self) -> tuple[Procs, str | None]:
        try:
            self.plan = self._prepare()
            if self.plan is None:
                return list(self._procs), "预检失败：应用目录不完整（详情见桌面日志）"
            return self._spawn_stack(self.plan, self._progress, self.stop.is_set)
        except Exception as e:
            traceback.print_exc()
            return list(self._procs), f"启动异常：{e}"

    def _ensure_error_window(self) -> None:
        """启动页还在就复用（已经切到 error 态）；已经被主窗口顶掉就再建一个。"""
        if self._splash is None:
            self._splash = _create_splash(self)
            log("已弹出错误窗口")
        try:
            self._splash.show()
        except Exception:
            pass

    def _close_main(self) -> None:
        with self._lock:
            self._reveal_token += 1  # 让还在等待的定时器和 loaded 回调线程失效
            if self._reveal_timer is not None:
                self._reveal_timer.cancel()
                self._reveal_timer = None
            main, self._main = self._main, None
            self._main_shown = False
            self._page_ready.clear()
        if main is not None:
            try:
                main.destroy()
            except Exception:
                pass

    def _open_main(self) -> None:
        import webview
        from webview.menu import Menu, MenuAction, MenuSeparator

        url = self.plan.web_url
        self._page_ready.clear()
        with self._lock:
            self._percent = max(self._percent, 90)
            self._stage = {
                "state": "loading",
                "text": "正在加载界面…",
                "percent": self._percent,
            }
        log("正在加载界面…")

        def reload() -> None:
            if self._main is not None:
                self._main.load_url(url)

        def open_in_browser() -> None:
            webbrowser.open(url)

        menu = [
            Menu(
                "视图",
                [
                    MenuAction("重新加载", reload),
                    MenuSeparator(),
                    MenuAction("在浏览器中打开", open_in_browser),
                ],
            )
        ]
        main = webview.create_window(
            WINDOW_TITLE,
            url=url,
            js_api=self,
            width=MAIN_SIZE[0],
            height=MAIN_SIZE[1],
            min_size=MAIN_MIN_SIZE,
            hidden=True,  # 页面就绪再 show，避免先闪一帧空白
            background_color=NAVY,
            text_select=True,  # 笔记/引文要能选中复制；pywebview 默认禁用
            menu=menu,
        )
        if main is None:
            raise RuntimeError("主窗口创建失败")
        self._main = main
        self._main_created_at = time.monotonic()
        self._reveal_token += 1
        timer = threading.Timer(
            PAGE_READY_TIMEOUT_SECONDS,
            self._reveal_main,
            args=("timeout", self._reveal_token),
        )
        timer.daemon = True
        timer.start()
        self._reveal_timer = timer
        log("主窗口已创建（隐藏），等待页面就绪")
        # 闭包带上窗口对象：上一轮启动遗留的窗口迟到事件要能被认出来
        main.events.loaded += lambda: self._on_main_loaded(main)
        main.events.closed += lambda: self._on_main_closed(main)

    def _on_main_loaded(self, window: Any) -> None:
        if window is not self._main:  # 上一轮启动遗留的窗口迟到的事件
            return
        if self._main_shown or self.stop.is_set():
            return
        log("主窗口 HTML 加载完成")
        self._progress("正在加载界面…", 96)
        token = self._reveal_token
        deadline = self._main_created_at + PAGE_READY_TIMEOUT_SECONDS
        while not self._page_ready.wait(0.1):  # 每轮都能响应 stop 和截止时间
            if self.stop.is_set() or time.monotonic() >= deadline:
                break
        if self.stop.is_set():
            log("等待页面就绪期间收到退出请求，不显示主窗口")
            return
        self._reveal_main(
            "page_ready" if self._page_ready.is_set() else "timeout", token
        )

    def _on_main_closed(self, window: Any) -> None:
        # _close_main 销毁主窗口前已把 _main 置空：程序自己关窗不算用户关窗，
        # 否则子进程挂掉弹的错误窗口会被立刻关掉，重试永远用不上
        if window is self._main:
            self.stop.set()

    def _reveal_main(self, reason: str, token: int | None = None) -> None:
        with self._lock:  # 显示与「切到错误窗口」互斥
            if token is not None and token != self._reveal_token:
                return  # 上一轮启动遗留的定时器
            if self._main_shown or self._main is None or self.stop.is_set():
                return
            if self._stage.get("state") == "error":
                return
            self._main_shown = True
            if self._reveal_timer is not None:
                self._reveal_timer.cancel()
                self._reveal_timer = None
            self._percent = 100
            main, splash = self._main, self._splash
            self._splash = None
            main.show()  # 先显示主窗口：零窗口等于应用退出
            if splash is not None:
                # 启动窗口再停留一小会儿，盖住主窗口的头几帧画面
                closer = threading.Timer(SPLASH_EXIT_DELAY_SECONDS, splash.destroy)
                closer.daemon = True
                closer.start()
        how = (
            "页面就绪"
            if reason == "page_ready"
            else f"等待页面就绪超时 {PAGE_READY_TIMEOUT_SECONDS:g} 秒"
        )
        log(f"主窗口已显示（{main.width}×{main.height}，{how}），启动页退场")


def _create_splash(shell: DesktopShell) -> Any:
    import webview

    return webview.create_window(
        WINDOW_TITLE,
        html=SPLASH_HTML,
        js_api=shell,
        width=SPLASH_SIZE[0],
        height=SPLASH_SIZE[1],
        resizable=False,
        frameless=True,
        easy_drag=True,
        background_color=NAVY,
        text_select=False,
    )


_shell: DesktopShell | None = None


def request_quit() -> bool:
    """给启动器的 SIGTERM 处理用：有窗口就走关窗并返回 True；否则返回 False 由调用方 sys.exit。"""
    if _shell is None:
        return False
    _shell.request_quit()
    return True


def _install_signal_wakeup(
    shell: DesktopShell, signums: tuple[int, ...]
) -> Callable[[], None]:
    """让 SIGTERM/SIGINT 在 Cocoa run loop 里也能被处理。

    signal.signal 的 Python 处理器只在主线程执行字节码时才轮得到，而空闲的 Cocoa
    应用主线程停在 C 层 run loop 里（Dock 退出 = SIGTERM 会被无视）。这里用
    signal.set_wakeup_fd：C 级处理器直接往管道写一字节，读线程收到后调
    request_quit()；destroy() 内部走 performSelectorOnMainThread，会唤醒 run loop。
    返回恢复函数。必须在主线程调用。"""
    r, w = os.pipe()
    os.set_blocking(w, False)
    previous = {s: signal.getsignal(s) for s in signums}
    signal.set_wakeup_fd(w)
    for s in signums:
        signal.signal(
            s, lambda *_: None
        )  # Python 级处理器留空，真正的工作在 C 级 + 读线程

    def reader() -> None:
        while True:
            try:
                if not os.read(r, 1):
                    break
            except OSError:
                break
            shell.request_quit()

    threading.Thread(target=reader, name="open-notebook-signal", daemon=True).start()

    def restore() -> None:
        signal.set_wakeup_fd(-1)
        for s, handler in previous.items():
            signal.signal(s, handler)
        os.close(w)
        os.close(r)

    return restore


def run(
    prepare: PrepareFn, spawn_stack: SpawnFn, teardown: TeardownFn, watchdog: WatchdogFn
) -> GuiResult:
    """主线程调用：弹启动页 → boot 线程拉栈 → 开主窗口；所有窗口关闭后返回。
    返回时子进程可能仍在（正常退出），由调用方 teardown。"""
    global _shell
    import webview

    shell = DesktopShell(prepare, spawn_stack, teardown, watchdog)
    _shell = shell
    restore_signals: Callable[[], None] | None = None
    try:
        shell._splash = _create_splash(shell)
        if shell._splash is None:
            return GuiResult(1, [], "启动页窗口创建失败")
        log("启动页已创建")
        restore_signals = _install_signal_wakeup(shell, (signal.SIGTERM, signal.SIGINT))
        # 注意：启动页 closed 不能挂 stop——正常流程里它是被主窗口顶掉的，
        # 挂了会在主窗口出现的一瞬间把整个应用关掉。启动页阶段 Cmd+Q 走
        # applicationShouldTerminate 关掉所有窗口，GUI 循环自然结束，无需钩子
        # private_mode=False：WKWebView 用默认持久数据目录，localStorage 里的
        # 登录态/主题设置跨启动保留（pywebview 默认每次清空）
        webview.start(func=shell.boot, private_mode=False)
    except Exception as e:
        traceback.print_exc()
        return GuiResult(1, shell._procs, f"应用窗口初始化失败：{e}")
    finally:
        # 窗口全关了，但 boot 线程可能还在 spawn / 等用户选择：先叫停再交给
        # 调用方收尾，否则收尾和 spawn 会竞争同一个 procs 列表
        shell.stop.set()
        shell._choice.set("quit")
        shell.boot_done.wait(timeout=30)
        if restore_signals is not None:
            restore_signals()
        _shell = None
    return GuiResult(shell.exit_code, shell._procs)
