# ADR-024: 桌面版启动白屏治理与 GitHub 更新接入

- **Status**: Accepted
- **Date**: 2026-12
- **Related**: ADR-023（LLM 进度流，本记录明确不复用其 SSE 机制）、`packaging/DESKTOP_PACKAGING_NOTES.md`

## Context

桌面版（PyInstaller 打的 .app）一次真实启动等了约 12 秒，用户看到的是启动窗口过早退场后的 1 秒多白屏。根因有两个：前端启动后第一个调用 `GET /api/config` 会同步等 GitHub 版本检查（httpx 10 秒超时，缓存未命中时每次应用启动都发生）；主窗口在 pywebview 的 `loaded` 事件就显示，比 React 渲染出可交互页面早约 1 秒。另外桌面版一直没有更新机制，且打包后读不到版本号（`/api/config` 显示 unknown，Info.plist 是 0.0.0）——接入更新前这些基础得先补上。

## Decision

1. **桌面模式开关**：启动器给所有子进程注入 `OPEN_NOTEBOOK_DESKTOP=1`（另有 `OPEN_NOTEBOOK_DESKTOP_HOME` 指向配置目录）。公共规则集中在 `open_notebook/desktop.py`（只依赖标准库，导入无副作用）。
2. **桌面模式下 `/api/config` 不联网**：返回 `latestVersion: null`、`hasUpdate: false`；更新检查改由独立的 `GET /api/updates/check` 负责。网页版和源码模式行为不变。
3. **启动进度带百分比**：启动窗口进度条改为确定长度，按各阶段已等待时间平滑前进（数据库 3→15、API 15→70、后台任务 →75、前端 75→90，加载界面 96，页面就绪 100）。
4. **主窗口等「页面就绪」再显示**：前端首次渲染完可交互页面后调用 js_api 的 `page_ready()`，桌面壳收到后才显示主窗口（15 秒超时兜底，超时也显示）；启动窗口在主窗口显示后再停留 0.25 秒退场。
5. **更新由后端下载**：只在桌面模式下开放（macOS）。下载走 https + 主机白名单（github.com、release-assets.githubusercontent.com、objects.githubusercontent.com），完成后做 sha256 校验；前端每秒轮询下载状态。
6. **发布流程**：发布命令只建草稿 Release 并上传安装包，tag 由 GitHub 在发布时按 `--target` 创建；安装包文件名 `OpenNotebook-{版本}-macos-{架构}.dmg`（版本从打包时带入的 pyproject.toml 读取，同时修掉版本号 unknown 问题）。不自动替换已装应用、不加系统隔离标记（临时签名未公证）。

## Alternatives considered

- **改网页版的 `/api/config`** — 否，超出本次范围，网页版行为必须零变化。
- **`loaded` 事件即显示主窗口** — 否，比 React 渲染完成早约 1 秒，正是白屏来源。
- **前端页面自己下载安装包** — 否，pywebview 的下载能力默认关闭，且下载不该依赖窗口存活。
- **复用大模型调用的 SSE 进度流（ADR-023）** — 否，其事件类型与进度面板都是为生成过程设计的，不适合下载进度；下载状态用轮询更简单。
- **本地打 `git tag` 再推送建 Release** — 否，上传失败会留下有 tag 没 Release 的残局。
- **`gh release upload` 传草稿时按 tag 找 Release** — 否，草稿的 tag 尚未生效，按 tag 找不到，只能按草稿 id 操作。

## Consequences

- 网页版和源码模式零变化（`/api/config` 的响应键不变，契约测试锁定）。
- 下载状态只存在 API 进程内存里，应用重启后忘记「已下载」，需要重新下载。
- 更新只支持 macOS；Windows 不在本次范围。
- 发布命令只建草稿，发布需要人工确认，不会自动公开。
- 带更新器的第一个版本没有旧更新器可升级，必须手动安装一次。
