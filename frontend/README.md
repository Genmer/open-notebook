

### 17. 考场论文通用开头结尾双段体系重构（2026-10-23，已交付，coding-full 流水线）
- [x] **用户痛点与第一性原理**：原系统将通用段落强行压制为单段 320-450 字无换行散文（`generic_paragraph`），导致论文开头（正文一，项目概要）缺少核心功能展开与引出考题技术留白，论文结尾（正文三，实施效果与反思展望）完全丢失了架构权衡（Trade-off/ATAM）与真实技术反思不足。用户原话：“当然是分段了，通用开头结尾是放在论文开头结尾的，合一起怎么用”。
- [x] **数据模型与存储（迁移 46）**：SurrealDB `project_env` 增加 `generic_background` 与 `generic_closing`（`FLEXIBLE TYPE option<string>`），保留 `generic_paragraph` 兼容老数据；`ProjectEnv` 与 DTO 同步扩充；`commands/data_transfer_commands.py` 导出白名单追加两字段。
- [x] **提示词重构（双独立模板）**：
  - `prompts/project_env/generic_background.jinja`：380-450 字。宏观趋势 $\to$ 业务痛点立项 $\to$ 核心功能展开与架构师角色 $\to$ 强制自然引出考题留空占位句（连续 13 个下划线 `_____________`）。
  - `prompts/project_env/generic_closing.jinja`：350-450 字。业务高峰平稳运行成效 $\to$ 真实架构级反思不足 $\to$ ATAM/选型权衡折衷案例 $\to$ 架构师未来展望收束句（连续 13 个下划线 `_____________`）。
  - 两模板均严格坚守零研发经费、零团队人数与隐性业务视角红线。
- [x] **全流程消费端改造**：
  - `api/project_env_service.py`：注入端优先渲染带有【考场通用背景（正文一开头）】与【考场通用结尾（正文三结尾与反思）】两个清晰标头的二段式结构，老数据平滑降级。
  - `prompts/ruankao/question_essay.jinja`：正文一与正文三明确引导大模型直接消费这两个标准化考场组件。
  - `commands/project_env_commands.py: _converge`：收敛时自动成套补齐双段，带乐观锁防并发覆盖；收敛落盘前从数据库回读刷新三个通用字段，防止冲掉验证期间用户在界面提交的修改。
- [x] **前端交互重构**：
  - 创造模式第 5 步向导：重构为 `CreationDualGenericBoxEditor` 双卡片组件，支持独立字数达标 Badge、单段/成套流式生成（挂载进度面板）与统一确认保存。
  - 环境详情页：重构 `GenericParagraphSection` 为双段卡片展示，支持独立单段复制、独立重新生成、单段编辑保存与成套生成；存量仅有单段的老环境渲染友好升级引导，提供【一键升级为双段体系】按钮。
  - 补齐全部 14 套语言包 i18n 字典，插值严格采用双花括号。
- [x] **质量与实测**：reviewer 报出的 2 个 Critical（收敛覆写丢失用户修改、SurrealQL 条件语法非法）与 3 个 Important 全部回炉修复；tester 端到端验收覆盖率 100%；全量后端 **2990 passed**、前端 **3172 passed** 全绿；真机实测详情弹窗老数据一键升级、双段卡片（444 字 / 382 字，均绿灯达标）、独立复制按钮全部走通。
