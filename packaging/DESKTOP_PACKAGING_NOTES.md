# Open Notebook 桌面版打包经验教程（Windows POC 实录 → Mac 参考）

> 2026-11-23 在 Windows 上把 open-notebook 打成免安装桌面应用（双击即用，无需
> Docker/Python/Node），全链路真机验收通过。本文是完整复盘：架构决策、踩坑
> 全记录、Mac 端移植指南。**Mac 打包直接看 §6，发布安装包看 §9。**

## 1. 结论与产物形态

**可行，且不需要 Docker。** SurrealDB 是单个 Rust 静态二进制，Docker 只是它的
一种运行方式——打包时作为 sidecar 进程随应用分发即可。

产物目录（Windows 实测 **506.6 MB**）：

```
OpenNotebook/
  OpenNotebook.exe   28.8 MB   启动器（PyInstaller，一个 exe 三种角色）
  _internal/        288.1 MB   Python 运行时 + API + worker + 全部依赖
  web/              131.8 MB   node.exe + Next standalone 产物
  surreal.exe        58.0 MB   SurrealDB v2.3.6 服务端
  desktop.env                 存储位置指针（STORAGE_ROOT=用户所选路径）
  data/                       运行数据（默认；自定义时在所选路径/open-notebook）
```

一个 exe 三种角色：
- 默认（root）：编排进程栈 → 打开浏览器 → 看门狗（任一子进程死亡全链收尾）
- `api`：uvicorn 跑 `api.main:app`（子进程身份）
- `worker`：surreal-commands worker（子进程身份）
- `storage`：交互式重选数据存储位置

## 2. 三件套文件

| 文件 | 职责 |
|---|---|
| `packaging/launcher.py` | 启动器源码（打包入口；也是 api/worker/storage 模式入口） |
| `packaging/open_notebook.spec` | PyInstaller spec（hiddenimports + 数据文件 + mypyc 运行库） |
| `packaging/build_windows.py` | 构建编排（前端 build → PyInstaller → 组装 web/surreal） |
| `packaging/icons/` | 应用图标：`open-notebook.svg` 母版 + `build_icons.mjs` 一键派生 icns/ico/png/favicon |
| `packaging/desktop_gui.py` | 应用窗口（pywebview）：启动页动画 → 主窗口承载前端；关主窗口即退出 |

构建一条命令（首次约 5-8 分钟）：

```bash
uv add --dev pyinstaller                  # 已入 pyproject，通常跳过
# 下载 sidecar（见 §3）
uv run python packaging/build_windows.py            # 全量
uv run python packaging/build_windows.py --skip-frontend   # 前端产物已有时
```

应用图标（Windows exe / macOS .app / 浏览器 favicon）统一由 `packaging/icons/` 产出：
`open-notebook.svg` 是唯一母版，`node packaging/icons/build_icons.mjs` 一键派生
`icon.icns`（Apple 图标网格，824/1024 squircle，`iconutil` 合成 10 个尺寸）、
`icon.ico`（紧凑网格 ~89%——Windows 和浏览器不会像 macOS 那样替你留白，直接套
Apple 网格会显小；ImageMagick 合成 16–256 六帧）、`icon-1024/512.png` 预览，并覆写
`frontend/src/app/favicon.ico` 与 `frontend/public/logo.svg`。spec 按平台取用：
Windows `EXE(icon=icon.ico)`，macOS `BUNDLE(icon=icon.icns)`——**.app 的图标只认
BUNDLE**，darwin 上 EXE 的 icon 不生效。依赖 `frontend/node_modules/sharp`、macOS
`iconutil` 与 ImageMagick `magick`；iconset 目录名必须以 `.iconset` 结尾，否则
iconutil 直接报 `Invalid Iconset`。

## 3. SurrealDB v2 二进制从哪来（重要：官方已改分发方式）

GitHub releases 上的 surrealdb/surreal **已撤/不再可靠**（匿名 API 限流，
releases/latest 404）。现行官方分发是自建主机 `download.surrealdb.com`：

```
https://download.surrealdb.com/v2.3.6/surreal-v2.3.6.windows-amd64.exe
```

- 版本选择：**锁 v2 线**（2.3.6），与 docker-compose 的 `surrealdb/surrealdb:v2`
  和 python 客户端 `surrealdb>=1.0.4` 匹配。`latest.txt` 已指向 v4，别追新。
- 下载后 `surreal.exe version` 验证；放 `packaging/bin/surreal.exe`
  （该目录已 gitignore，二进制永不进 git）。
- 启动参数：`surreal start --bind 127.0.0.1:<port> --user <u> --pass <p>
  rocksdb:<data_dir>/surreal`（随机口令存 data_dir/instance.env）。

## 4. 架构决策（为什么这么拼）

1. **cwd 策略是命门**：`open_notebook/config.py` 的 `DATA_FOLDER="./data` 和
   `database/async_migrate.py` 的迁移路径都是**相对 cwd** 的裸 `open()`。
   因此所有 Python 子进程 cwd 固定为数据目录，且启动器每次把
   `_internal/open_notebook/database/migrations/` 与 `_internal/prompts/`
   同步进数据目录同构位置（顺带实现"升级即更新模板/迁移"）。
2. **prompts 双通道**：ai_prompter 认 `PROMPTS_PATH` 环境变量（指 _internal），
   但 `podcast_creator` 只认 `./prompts/podcast/*.jinja`（cwd 相对，无环境变量
   机制）——所以除了 PROMPTS_PATH 还必须同步一份到 cwd。
3. **前端动态端口**：Next `/config` 路由兜底把 API 端口写死 5055，但
   `API_URL` 环境变量优先级最高。给 node server.js 同时传
   `API_URL=http://127.0.0.1:<api>` 与 `INTERNAL_API_URL=同值`（rewrites 代理
   目标），动态端口零前端改动。生产构建的 Next 不缓冲 SSE（那是 dev 模式坑）。
4. **存储路径功能**：`desktop.env`（随 exe 走的指针文件）+ 实际目录 =
   `所选路径/open-notebook` 固定后缀 + 选择时回显实际路径 + 悬空指针自动回落
   默认不崩 + `OPEN_NOTEBOOK_DESKTOP_STORAGE_ROOT` 环境变量可无交互覆盖。
5. **看门狗**：主循环每秒 poll 子进程；`_wait_http` 同时盯 health 与子进程
   退出（崩溃秒级感知，不傻等 180s）；收尾逆序 terminate→5s→kill。
6. **端口**：默认 8000/5055/3000，被占自动换临时端口（每轮启动重新探测）。
7. **应用窗口（pywebview）**：最初版本是 `webbrowser.open` 开网页——Dock 图标
   空跳（进程没有 NSApplication，Launch Services 永远等不到"启动完成"），
   体验不像个 app。现在 `desktop_gui.py` 用 pywebview（macOS 原生 WKWebView）
   先弹启动页，进程栈在 boot 线程拉起，就绪后主窗口加载 Next；关主窗口 =
   退出应用。`OPEN_NOTEBOOK_DESKTOP_BROWSER=1` 退回浏览器，pywebview 导入失败
   自动回落。细节见 §6.5。

## 5. 踩坑全记录（Windows 实测，Mac 大概率复现一半）

1. **tomli ≥2.1 是 mypyc 编译的 wheel**：import 时按名加载共享库
   `*_​_mypyc*.pyd`（躺在 site-packages 根，静态分析看不见）→
   `ModuleNotFoundError: No module named '<hash>__mypyc'`。修法：spec 里
   `binaries = [(str(p), ".") for p in site_packages.glob("*__mypyc*.pyd")]`。
2. **frozen 进程的 stdio 是 GBK**：PyInstaller 内嵌解释器**不吃**
   `PYTHONUTF8`/`PYTHONIOENCODING`（实测直接注入环境变量仍 GBK）。
   surreal_commands worker 用 rich 打 `✅ Imported`，中文 Windows 控制台
   （CP936）直接 `UnicodeEncodeError` 崩掉。修法：launcher 的 api/worker
   模式入口处 `sys.stdout.reconfigure(encoding="utf-8", errors="replace")`
   （`_force_utf8_stdio`），root 模式再 `SetConsoleOutputCP(65001)` 双保险。
3. **esperanto 的 48 个 provider 全是 importlib 动态导入**：spec 里 import
   `AIFactory` 枚举 `_provider_modules` 生成 hiddenimports（构建 venv 内执行，
   所以 pyinstaller 必须装在项目 venv 里）。langchain-* 后端包同理手写清单。
4. **tiktoken 插件命名空间**：`tiktoken_ext.openai_public` 必须 hiddenimport。
5. **SPECPATH 是 spec 所在目录**（不是 spec 文件路径）：`REPO = Path(SPECPATH).parent`，
   多写一个 `.parent` 会指到仓库外面去。
6. **PyInstaller COLLECT 会整目录删建**：先组装的 web/ 会被抹掉——**必须
   pyinstaller 先跑、web/surreal 后组装**（build_windows.py 的 main 顺序）。
7. **删除产物目录撞锁两连**：(a) Defender 实时扫描新写的 exe/dll 瞬时锁
   （WinError 5）→ `_rmtree_retry` 5×2s 重试 + 调 pyinstaller 前预删；
   (b) **自己的 shell 站在目标目录里**（WinError 32"另一个程序正在使用"）
   → 构建前确认 cwd 不在 dist 树内。
8. **`.next/dev` 残留类型校验器引用已删除页面** → TS2304/TS2307，`next build`
   失败。构建前 `shutil.rmtree(frontend/.next)` 全清。
9. **后台/管道吞退出码**：`cmd | tail` 拿到的是 tail 的 0——构建脚本别用管道
   包，或用 `${PIPESTATUS[0]}`。
10. **Next standalone 三件套**：`server.js` 树之外还必须拷
    `.next/static → web/.next/static` 和 `public → web/public`，缺一白屏。
11. **uv add 在大依赖树上锁文件解析很慢**（几分钟单核拉满），正常现象别中断，
    中断留半套环境更慢。
12. **桌面优先级**：build 脚本的子进程统一 `BELOW_NORMAL_PRIORITY_CLASS`，
    构建期间桌面不掉帧。
13. **gitignore**：`packaging/bin/`（sidecar 二进制）、`dist/`、`build/`
    （后两者仓库原本就有）。

## 6. Mac 端移植指南（dmg）

### 6.1 前置差异

| 项 | Windows | Mac |
|---|---|---|
| 构建 | 本机直接跑 build_windows.py | **必须在 Mac 上构建**（PyInstaller 不跨平台交叉编译） |
| surreal | `.../v2.3.6/surreal-v2.3.6.windows-amd64.exe` | 同 URL 规律换成 `surreal-v2.3.6.darwin-{amd64\|arm64}.tgz`（**注意后缀是 `.tgz`，`.tar.gz` 实测 403**；先 `curl -I` 验证再下载解压；Apple Silicon 用 arm64） |
| node | node.exe | node 二进制（nodejs.org/macos installer 的 `/usr/local/bin/node` 拷出） |
| mypyc 运行库 | `*__mypyc*.pyd` | `*__mypyc*.so`（glob 同款改后缀） |
| GBK 坑 | 有（§5.2） | 无（Mac locale 是 UTF-8），`_force_utf8_stdio` 留着无害 |
| Defender 锁 | 有 | 无，但 Gatekeeper 更狠（见 6.3） |

### 6.2 建议步骤

1. 拉同一份仓库，`uv sync` + `npm install`，把 `packaging/launcher.py`、
   `open_notebook.spec` 复用（spec 里 glob 后缀 `.pyd→.so`、加
   `console=False` 或用 `--windowed`）。
2. `packaging/bin/` 放 mac 版 surreal 二进制；写 `build_macos.py`
   （抄 build_windows.py，改三处：可执行文件后缀、rmtree 的锁重试可删、
   node 路径）。
3. launcher.py 平台分支：`surreal.exe → surreal`、`node.exe → node`、
   `_setup_windows_console` 加 `sys.platform` 判断已有；浏览器打开
   `webbrowser.open` 通用。
4. **.app 壳**：PyInstaller `--windowed` 会生成 `OpenNotebook.app/`
   （onedir 模式下 Contents/Frameworks 载荷同 _internal）；web/、surreal
   二进制放进 `Contents/Resources/` 或保持 app 目录旁挂（POC 推荐旁挂，
   即 .app 与 web/、surreal 同级放一个发行目录）。
5. **dmg**：`hdiutil create -volname OpenNotebook -srcfolder <发行目录>
   -ov -format UDZO OpenNotebook.dmg`（或 `create-dmg` 加图标/拖拽背景）。
6. **签名**：无开发者账号就 ad-hoc：`codesign --force --deep -s -
   OpenNotebook.app`；分发后用户首次打开需右键→打开（Gatekeeper），或
   `xattr -dr com.apple.quarantine OpenNotebook.app` 去隔离属性。
   正式分发买 Developer ID（`codesign ... -s "Developer ID Application: ..."`
   + `productsign`/`notarytool` 公证）。

### 6.3 Mac 上要重点重验的点

- launcher spawn 子进程用 `sys.executable`（.app 内同样成立）
- 数据目录默认放 `~/.open-notebook`（或 `~/Library/Application Support`），
  desktop.env 指针放 .app 旁会随更新丢失——Mac 建议指针固定放
  `~/Library/Application Support/OpenNotebook/desktop.env`
- Ctrl+C 在 .app 图形方式启动时不存在：看门狗靠子进程 poll 兜底（已有）；
  菜单栏退出/关窗钩子后续再加
- surreal rocksdb 数据与 Windows **不互通**（平台二进制不同但数据格式同源，
  跨机迁移用应用内导出/导入，不要直接拷 rocksdb 目录）

### 6.4 Mac 实测记录（2026-11-23，Intel x86_64 / macOS 14.7，全链验收过）

- 构建一条命令：`.venv/bin/python packaging/build_macos.py`；pyinstaller 用
  venv 的 pip 装（版本与 uv.lock 一致）。产物 `dist/desktop/OpenNotebook.app`
  710.7 MB（未压）→ `dist/OpenNotebook-<版本号>-macos-<架构>.dmg` 254 MB
  （UDZO，含 /Applications 拖拽符号链接，本地制作无 quarantine 双击即开；
  文件名规则见 §9）。
- **spec 模式必须显式 `BUNDLE(coll, exe, name="OpenNotebook.app")` 才出 .app**：
  `--windowed` 只有命令行方式会自动补 BUNDLE；spec 里仅 `console=False` 只换
  windowed bootloader（runw），产物还是平铺目录。
- **.app 内 `Contents/Resources` 就是 `_internal` 载荷位**，与
  `Contents/Frameworks` 互为符号链接（dylibs 实体在 Frameworks、数据实体在
  Resources）；sidecar（surreal/web）与载荷同居 Resources，
  `_sidecar_dir = exe目录.parent / "Resources"`（写成 parent.parent 会指到
  .app 根，启动时报缺 sidecar）。
- **stdout 重定向到文件是块缓冲**，`[desktop]` 进度行整段憋住不落盘，看日志
  与验收全瞎——`_ensure_stdio` 统一 `reconfigure(line_buffering=True)`。
- **windowed bootloader 忽略 SIGINT**（Ctrl+C 对 .app 进程无效）；dock 退出/
  活动监视器走 SIGTERM，默认行为不跑 finally、子进程全孤儿——须注册
  SIGTERM→SystemExit 让收尾链路执行（实测踩中后修复）。
- darwin 包后缀 `.tgz`（§6.1 已勘误，`.tar.gz` 403）；sidecar 61 MB。
- headless 验收（§7 清单机器可测部分全过）：与开发栈同机共跑走动态端口
  （55547-49）；`/health` 200、`/config` 回传 `apiUrl` 指向实际 API 端口、
  notebooks GET/POST 200；杀 surreal 子进程 → 看门狗秒级全链收尾；重启后
  数据持久（写入的笔记本仍在）；SIGTERM 退出零残留进程。

### 6.5 应用窗口（pywebview 6.2）实测坑

- **主线程归 Cocoa**：`webview.start()` 占主线程，进程栈编排 + 看门狗必须放
  `start(func=…)` 的 boot 线程；子进程列表在 boot 线程写、主线程 `start()`
  返回后收尾——收尾前先 `stop.set()` 再等 `boot_done`，否则和 spawn 竞争。
- **最后一个窗口关闭 = GUI 循环退出**：启动页必须在主窗口 `show()` **之后**
  再 destroy，反过来会一瞬间零窗口直接退出。同理启动页的 `closed` 事件**不能**
  挂 `stop.set()`——正常流程里它就是被主窗口顶掉的（踩过：主窗口刚出现整
  个应用就退了）。
- **SIGTERM 在 Cocoa run loop 里根本到不了 Python**：PyObjC 会吞掉委托回调里
  抛出的异常（`sys.exit` 到不了 finally），而且空闲时主线程停在 C 层 run loop，
  `signal.signal` 的 Python 处理器永远轮不到执行——Dock 退出会被无视。
  `PyObjCTools.MachSignals` 实测在 pywebview 的 run loop 下也不送达。可用解：
  `signal.set_wakeup_fd(管道)`（C 级处理器直接写字节）+ 读线程收到后
  `request_quit()`；`destroy()` 内部走 `performSelectorOnMainThread` 会唤醒
  run loop → `start()` 自然返回 → 收尾链路执行（实测 SIGTERM 后 1s 内清空）。
- **阶段进度别用 `evaluate_js`**：页面没加载完时调用会静默丢失。改用
  `js_api` 暴露 `stage()`，启动页 JS 等 `pywebviewready` 后轮询。
- **默认值要改的三个**：`private_mode=False`（默认每次清空 localStorage，
  登录态/主题全丢）；主窗口 `text_select=True`（默认禁选中，笔记应用复制
  不了）；`hidden=True` + `loaded` 事件里再 `show()`（避免先闪一帧空白）。
  默认菜单已含 Edit（复制粘贴可用）和 Quit，`OPEN_EXTERNAL_LINKS_IN_BROWSER`
  默认 True。
- **PyInstaller**：`webview.platforms.cocoa` 按平台名动态 import，必须
  hidden import（Windows 是 `edgechromium` + `winforms`）；PyObjC 框架是
  cocoa.py 的静态 import 会自动跟到；`collect_data_files("webview")` 收 JS 桥。
  hooks-contrib 的 `hook-webview` 只管 Windows 的 DLL。
- **无屏幕录制权限的验证法**：`screencapture` 没有 Screen Recording 权限时只
  拍到壁纸，别据此判断窗口没出来；`CGWindowListCopyWindowInfo` 枚举**别的进程**
  （如 `open` 启动的 .app）窗口时 onscreen/尺寸也不可信。真值来源：① 同进程
  （脚本里直接跑 `desktop_gui.run`）用 Quartz 枚举自己的窗口；② WKWebView
  `takeSnapshotWithConfiguration_completionHandler_` 给页面内容拍真实快照；
  ③ 打包后的 .app 靠启动器写进 `logs/desktop.log` 的 `+N.Ns` 时间线
  （启动页已创建 / 主窗口已显示 / 全部子进程已结束）。
  headless Chrome 的 `--virtual-time-budget` 不会推进 CSS 动画，拿不到动画终态。
- **`open` 启动的 .app，stdout 不是 None**：是指向 /dev/null 的文件对象，
  "stdout 为 None 才接日志"的判断永远不触发。要在 frozen 且 fd 1 非 tty 时
  用 `dup2` 把日志文件直接接到 fd 1/2——子进程继承同一 fd，API/worker/node
  的输出一并落盘。

### 6.6 主窗口等「页面就绪」再显示（2026-12-05 增，治启动白屏）

- **交接时序**：启动窗口（splash）先出，主窗口创建时隐藏；前端首次把可交互的
  功能页面渲染完成后，向桌面壳发「页面就绪」通知，桌面壳才 `show()` 主窗口、
  启动页退场。兜底：从主窗口创建起 15 秒还没收到页面就绪，也强制显示（前端
  挂了不至于让窗口永远不出来）。启动页 `destroy` 仍必须在主窗口 `show()` 之后
  （§6.5 的零窗口退出坑不变）。
- **进度条是确定长度**（不是转圈动画），各阶段区间：准备 0–3 / 数据库 3–15 /
  API 15–70 / 任务进程 70–75 / 前端服务 75–90 / 主窗口 HTML 加载完成 90–96 /
  页面就绪 96–100。进度仍走 `js_api` 暴露的 `stage()`（§6.5：页面没加载完时
  `evaluate_js` 会静默丢失）。
- **桌面模式下 `/api/config` 不再联网检查版本**（版本检查归桌面更新链路管）。
- **验收看 `logs/desktop.log` 的新时间线**：`主窗口已创建（隐藏），等待页面就绪`
  → `主窗口 HTML 加载完成` → `收到页面就绪通知` → `主窗口已显示（W×H，页面就绪），
  启动页退场`；15 秒兜底触发时是 `主窗口已显示（W×H，等待页面就绪超时 15 秒），
  启动页退场`。

## 7. 验收清单（Windows 实测全过，Mac 照单重跑）

```
[ ] storage 模式选路径 → 回显"所选路径/open-notebook" → desktop.env 写入
[ ] 首启（无 desktop.env 且真终端）→ 交互式询问存储位置
[ ] root 启动：surreal TCP → API /health 200（含首启迁移）→ worker ✅ → web → 浏览器自动开
[ ] GET /api/notebooks 200（DB 支撑接口，证明 surreal+迁移+API 链路）
[ ] GET /config 返回 apiUrl=http://127.0.0.1:<实际API端口>
[ ] 数据落所选路径/open-notebook/{data,instance.env,prompts,open_notebook,surreal}
[ ] 杀 surreal.exe → 数秒内全链收尾、端口释放、启动器退出
[ ] 重启 → 数据仍在（notebooks 列表持久）
```

## 8. 已知边界（POC 范围外）

- 自动更新：macOS 已有（构建与发布见 §9）；Windows 升级仍是重新下载整个目录（数据在 data/ 不受影响）
- 未签名 exe 触发 SmartScreen（"仍要运行"可过）；正式分发再买代码签名证书
- 单实例未做（双开会换端口各起一套；数据目录 rocksdb 锁会挡住第二个 surreal）
- AI 供应商密钥照旧在设置页配置（存 data/，instance.env 的加密钥加密）
- MCP server（stdio）不在桌面版范围

## 9. 版本号与发布（macOS 安装包）

### 9.1 版本规则

- 版本号唯一来源是 `pyproject.toml` 的 `project.version`。每次发布前递增它；
  安装包、.app 的 Info.plist、应用内"关于"读的都是这一处。
- Release tag = `v` 加版本号（如 `1.15.1` → `v1.15.1`）。只发正式版（三段数字），
  `1.15`、`1.15.1-rc1`、`nightly` 这类一律拒绝。
- 一个版本号只发一次：远端已有同名 tag 或同 tag 非草稿 Release 时直接拒绝。
  tag 不用本地 `git tag`/`git push`——由 GitHub 在草稿发布时按 `--target` 指定的
  提交创建。

### 9.2 构建自检

每次构建（普通构建和发布一样）在 PyInstaller 之后自检三处版本一致，不一致直接
构建失败：

1. 包内 `Contents/Info.plist` 的 `CFBundleShortVersionString`（spec 的 `BUNDLE(version=…)`）
2. 同文件里的 `CFBundleVersion`（spec 的 `info_plist`）
3. 包内 `Contents/Resources/pyproject.toml` 的 `version`（spec 把仓库根
   `pyproject.toml` 打进 datas，运行时读版本号也靠它）

以前没这机制时 BUNDLE 默认写 `0.0.0`，访达"显示简介"就是 0.0.0——自检就是防它复发。

### 9.3 安装包文件名

```
OpenNotebook-{版本号}-macos-{架构}.dmg     架构 = x86_64 | arm64
例：OpenNotebook-1.15.1-macos-x86_64.dmg
```

旁边有一份 `OpenNotebook-…-macos-….dmg.sha256.json`（version / arch / commit /
sha256 / size），发布时校验用，`--reuse-dmg` 也靠它确认复用的是同一份产物。
Windows 构建将来可复用同一规则（`-windows-{架构}.exe` 之类），本次未实现。

### 9.4 发布命令

```bash
.venv/bin/python packaging/build_macos.py --release            # 完整发布
                                        --dry-run              # 只构建+打印计划，不碰远端
                                        --reuse-dmg            # 跳过打包，复用已校验的 dmg（失败重跑用）
                                        --yes                  # 跳过发布前确认
```

步骤（`--dry-run` 走完前两步就停）：

1. **预检**（全只读）：gh 已装并登录 → 工作区无未提交改动（只看已跟踪文件；
   未跟踪的会话产物不拦发布，只打印一条提示——这些文件不会进这次发布对应的提交） →
   从 origin remote 解析
   `用户名/仓库名` → 远端无同名 tag → 当前不在游离 HEAD、且 HEAD 已推送到远端分支 →
   提示"会触发 Docker 构建工作流" → 目标仓库不是 `Genmer/open-notebook` 时醒目警告
   （应用的更新来源默认是它，发到别处应用内检查不到）→ 非 `--yes` 要求输入 y 确认。
2. **打包**：前端构建 → PyInstaller → 版本自检 → 组装 Resources → ad-hoc 签名 →
   dmg → 算 sha256、写 `.sha256.json`。
3. **建草稿**：`gh release create <tag> --draft --generate-notes --target <commit>`
   （只在没有同 tag Release 时建；已有草稿直接复用——Release 只创建一次）。
4. **上传**：`gh api --method POST "<upload_url>?name=安装包名" --input <dmg>`。
   草稿里已有同名、同大小、同 digest 的附件就跳过。
5. **校验**：重新拉 Release 列表，核对远端附件的 size 和 digest（`sha256:<十六进制>`）
   与本地一致；远端没有 digest 也算失败。
6. **发布**：PATCH 把草稿置为正式版。
7. **确认**：轮询 `releases/latest`（最多 10 次、每次 3 秒），tag、附件大小、digest
   全对上才算成功，顺手 `git fetch origin tag <tag>`。

### 9.5 失败重跑

上传或校验失败时草稿保留，直接重跑：

```bash
.venv/bin/python packaging/build_macos.py --release --reuse-dmg --yes
```

不重新打包（复用 sha256 一致的 dmg）、不重复建草稿、已传好的附件自动跳过。
dmg 或 `.sha256.json` 缺失/对不上时会拒绝复用，提示去掉 `--reuse-dmg` 重新打包。

### 9.6 连带的 Docker 构建工作流

Release 发布会触发继承的 `.github/workflows/build-and-release.yml`（多架构 Docker
构建，镜像名指向上游 lfnovo）。发布命令不改工作流——上游仓库的 Docker 发布链路
照常走自己的节奏。

### 9.7 为什么上传用 `gh api` 而不是 `gh release upload`

`gh release upload` 按 tag 找 Release 时看不到草稿，报 "release not found"
（cli/cli#6198、cli/cli#5252）。而 `gh api` 直接拿草稿返回的 `upload_url` 上传，
草稿、正式版都稳定。

### 9.8 应用内更新流程

1. 应用启动后后台检查一次更新；「高级工具」页也可手动检查。
2. 发现新版 → 后端把安装包下载到
   `~/Library/Application Support/OpenNotebook/updates/`，下载完做 sha256 校验。
3. 用户点开安装包，自己把 .app 拖进「应用程序」——安装前先退出应用并备份数据
   （数据在 `~/Library/Application Support/OpenNotebook/`，正常覆盖安装不受影响，
   备份是防手滑）。

### 9.9 更新相关环境变量

| 变量 | 谁设置 | 含义 |
|---|---|---|
| `OPEN_NOTEBOOK_DESKTOP` | 启动器，固定 `1` | 桌面模式开关 |
| `OPEN_NOTEBOOK_DESKTOP_HOME` | 启动器，值为应用主目录 | macOS 上是 `~/Library/Application Support/OpenNotebook` |
| `OPEN_NOTEBOOK_DESKTOP_UPDATES_DIR` | 用户或测试，可选 | 覆盖安装包下载目录，必须是绝对路径 |
| `OPEN_NOTEBOOK_DESKTOP_UPDATE_REPOSITORY` | 用户，可选 | 更新来源，形如 `用户名/仓库名`，默认 `Genmer/open-notebook` |
| `OPEN_NOTEBOOK_GITHUB_TOKEN` | 用户，可选 | GitHub 令牌，用于提高接口访问限额；调用时读取，永不写日志 |

接口主机 `api.github.com` 和下载主机不开放配置。完整清单见
[环境变量参考](../docs/5-CONFIGURATION/environment-reference.md)。

### 9.10 安全说明

- 更新检查和下载全部走 https；接口和下载主机是代码里的固定白名单，不开放配置。
- 安装包有 sha256 校验，对不上不安装。
- 不给下载的安装包加系统隔离标记（quarantine）：应用是临时签名（ad-hoc）未公证，
  带隔离标记的新版会直接打不开。代价是用户拿到包后 Gatekeeper 首次打开仍需
  右键→打开（§6.2 的老问题）。

### 9.11 已知限制

- 下载状态只在内存：应用重启后忘记已下载的安装包（文件还在 updates/ 目录，但不
  在界面里显示，需要重新触发下载）。
- 不做断点续传，下载中断就重来。
- 应用内更新只支持 macOS。
- 带更新器的第一个版本必须手动安装一次——装它的这一版还没有检查更新的能力。
