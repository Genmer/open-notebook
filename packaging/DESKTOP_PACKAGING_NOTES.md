# Open Notebook 桌面版打包经验教程（Windows POC 实录 → Mac 参考）

> 2026-11-23 在 Windows 上把 open-notebook 打成免安装桌面应用（双击即用，无需
> Docker/Python/Node），全链路真机验收通过。本文是完整复盘：架构决策、踩坑
> 全记录、Mac 端移植指南。**Mac 打包直接看 §6。**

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

构建一条命令（首次约 5-8 分钟）：

```bash
uv add --dev pyinstaller                  # 已入 pyproject，通常跳过
# 下载 sidecar（见 §3）
uv run python packaging/build_windows.py            # 全量
uv run python packaging/build_windows.py --skip-frontend   # 前端产物已有时
```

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
| surreal | `.../v2.3.6/surreal-v2.3.6.windows-amd64.exe` | 同 URL 规律换成 `surreal-v2.3.6.darwin-{amd64\|arm64}.tar.gz`（先 `curl -I` 验证再下载解压；Apple Silicon 用 arm64） |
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

- 无自动更新（升级 = 重新下载整个目录；数据在 data/ 不受影响）
- 未签名 exe 触发 SmartScreen（"仍要运行"可过）；正式分发再买代码签名证书
- 单实例未做（双开会换端口各起一套；数据目录 rocksdb 锁会挡住第二个 surreal）
- AI 供应商密钥照旧在设置页配置（存 data/，instance.env 的加密钥加密）
- MCP server（stdio）不在桌面版范围
