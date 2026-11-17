"""Comprehensive acceptance tests for project env dual generic paragraph system.

Verifies:
1. Database models & migration 46 (registration, syntax, DTOs, data transfer whitelist)
2. Prompt templates contract & constraints (generic_background, generic_closing)
3. AI pipeline & API endpoints (dual render, creation mode target generation, box save, finalize)
4. Essay context injection (_generic_paragraph_block & prompt consumption)
"""

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from ai_prompter import Prompter
from fastapi.testclient import TestClient

from api.models import (
    CreationBoxSaveRequest,
    CreationGenerateRequest,
    CreationGenerateResponse,
    GenericBackgroundResponse,
    GenericClosingResponse,
    GenericDualResponse,
    ProjectEnvCreate,
    ProjectEnvResponse,
    ProjectEnvUpdate,
)
from api.project_env_service import _generic_paragraph_block, render_project_env_context
from commands.data_transfer_commands import TABLE_FIELDS
from open_notebook.ai.project_env_pipeline import (
    render_generic_background,
    render_generic_closing,
)
from open_notebook.database.async_migrate import AsyncMigrationManager
from open_notebook.domain.project_env import ProjectEnv

MIGRATIONS_DIR = Path("open_notebook/database/migrations")
ASYNC_MIGRATE = Path("open_notebook/database/async_migrate.py")


def _client() -> TestClient:
    from api.main import app

    return TestClient(app)


def _sample_env(**overrides) -> ProjectEnv:
    data = dict(
        id="project_env:test_dual",
        name="智能制造MES系统",
        background="生产制造车间数字孪生与实时调度",
        period_start="2024.03",
        period_end="2024.11",
        source_type="real",
        keywords=["制造执行", "数字孪生"],
        tech_background="Spring Cloud Alibaba + TiDB",
        status="verified",
        verified_snapshot={"name": "智能制造MES系统", "background": "快照背景"},
    )
    data.update(overrides)
    return ProjectEnv(**data)


# ============================================================================
# 验收 1：数据库模型与迁移
# ============================================================================


class TestAcceptance1DatabaseModelsAndMigration:
    def test_should_register_migration_46_up_and_down_in_async_migrate(self):
        content = ASYNC_MIGRATE.read_text(encoding="utf-8")
        assert (
            'AsyncMigration.from_file("open_notebook/database/migrations/46.surrealql")'
            in content
        )
        assert (
            'AsyncMigration.from_file(\n                "open_notebook/database/migrations/46_down.surrealql"\n            )'
            in content
            or "46_down.surrealql" in content
        )

        mgr = AsyncMigrationManager()
        assert len(mgr.up_migrations) >= 46
        assert len(mgr.down_migrations) >= 46
        up_sql = mgr.up_migrations[-1].sql
        down_sql = mgr.down_migrations[-1].sql
        assert "generic_background" in up_sql
        assert "generic_closing" in up_sql
        assert "generic_background" in down_sql
        assert "generic_closing" in down_sql

    def test_should_have_valid_surrealql_syntax_in_migration_46(self):
        up_sql = (MIGRATIONS_DIR / "46.surrealql").read_text(encoding="utf-8")
        down_sql = (MIGRATIONS_DIR / "46_down.surrealql").read_text(encoding="utf-8")

        assert (
            "DEFINE FIELD IF NOT EXISTS generic_background ON TABLE project_env FLEXIBLE TYPE option<string>;"
            in up_sql
        )
        assert (
            "DEFINE FIELD IF NOT EXISTS generic_closing ON TABLE project_env FLEXIBLE TYPE option<string>;"
            in up_sql
        )

        assert "REMOVE FIELD generic_background ON TABLE project_env;" in down_sql
        assert "REMOVE FIELD generic_closing ON TABLE project_env;" in down_sql

    def test_should_include_generic_background_and_closing_in_project_env_model(self):
        assert "generic_background" in ProjectEnv.model_fields
        assert "generic_closing" in ProjectEnv.model_fields
        assert "generic_background" in ProjectEnv.nullable_fields
        assert "generic_closing" in ProjectEnv.nullable_fields

        env = ProjectEnv(
            id="project_env:test",
            name="测试环境",
            source_type="real",
            generic_background="背景开头段落",
            generic_closing="结尾反思段落",
        )
        assert env.generic_background == "背景开头段落"
        assert env.generic_closing == "结尾反思段落"

    def test_should_include_generic_background_and_closing_in_pydantic_dtos(self):
        # Create DTO
        create = ProjectEnvCreate(
            name="新建环境",
            period_start="2024.01",
            period_end="2024.10",
            source_type="real",
            generic_background="背景",
            generic_closing="结尾",
        )
        assert create.generic_background == "背景"
        assert create.generic_closing == "结尾"

        # Update DTO
        update = ProjectEnvUpdate(
            generic_background="更新背景",
            generic_closing="更新结尾",
        )
        assert update.generic_background == "更新背景"
        assert update.generic_closing == "更新结尾"

        # Response DTO
        resp = ProjectEnvResponse(
            id="project_env:1",
            name="响应环境",
            source_type="real",
            status="verified",
            generic_background="响应背景",
            generic_closing="响应结尾",
        )
        assert resp.generic_background == "响应背景"
        assert resp.generic_closing == "响应结尾"

        # Creation mode DTOs
        req = CreationGenerateRequest(target="background", prompt="自定义方向")
        assert req.target == "background"
        assert req.prompt == "自定义方向"

        gen_resp = CreationGenerateResponse(
            stage="generic_paragraph",
            generic_background="生成背景",
            generic_closing="生成结尾",
        )
        assert gen_resp.generic_background == "生成背景"
        assert gen_resp.generic_closing == "生成结尾"

        box_save = CreationBoxSaveRequest(
            generic_background="保存背景",
            generic_closing="保存结尾",
        )
        assert box_save.generic_background == "保存背景"
        assert box_save.generic_closing == "保存结尾"

        # Stateless generic responses
        bg_resp = GenericBackgroundResponse(generic_background="背景")
        assert bg_resp.generic_background == "背景"

        cl_resp = GenericClosingResponse(generic_closing="结尾")
        assert cl_resp.generic_closing == "结尾"

        dual_resp = GenericDualResponse(
            generic_background="背景", generic_closing="结尾"
        )
        assert dual_resp.generic_background == "背景"
        assert dual_resp.generic_closing == "结尾"

    def test_should_include_generic_background_and_closing_in_export_whitelist(self):
        whitelist = TABLE_FIELDS.get("project_env", ())
        assert "generic_background" in whitelist
        assert "generic_closing" in whitelist


# ============================================================================
# 验收 2：提示词模板契约
# ============================================================================


class TestAcceptance2PromptTemplatesContract:
    def test_should_render_generic_background_template_with_required_constraints(self):
        rendered = Prompter(prompt_template="project_env/generic_background").render(
            data={
                "name": "高并发电商系统",
                "period_start": "2024.01",
                "period_end": "2024.10",
                "source_type": "real",
                "fields": [
                    {"field": "background", "text": "订单系统改造"},
                    {"field": "tech_background", "text": "Spring Cloud 微服务"},
                ],
                "user_prompt": "突出高并发挑战",
            }
        )
        assert "380-420" in rendered
        assert "NO line breaks" in rendered
        assert "_____________" in rendered
        assert len("_____________") == 13
        assert "绝对红线禁令" in rendered
        assert "投资金额" in rendered or "研发经费" in rendered
        assert "团队人员" in rendered or "人员规模" in rendered
        assert "<u>" in rendered

    def test_should_render_generic_closing_template_with_required_constraints(self):
        rendered = Prompter(prompt_template="project_env/generic_closing").render(
            data={
                "name": "高并发电商系统",
                "period_start": "2024.01",
                "period_end": "2024.10",
                "source_type": "real",
                "fields": [
                    {"field": "tuning_process", "text": "性能调优实录"},
                    {"field": "problems_solutions", "text": "主从延迟与缓存击穿"},
                ],
                "user_prompt": "强化可观测性反思",
            }
        )
        assert "350-400" in rendered
        assert "NO line breaks" in rendered
        assert "平稳高效运行" in rendered or "平稳运行" in rendered
        assert "真实技术不足" in rendered or "反思不足" in rendered
        assert "Trade-off" in rendered or "架构权衡" in rendered
        assert "_____________" in rendered
        assert len("_____________") == 13
        assert "绝对红线禁令" in rendered
        assert "严禁管理人员加班" in rendered
        assert "<u>" in rendered


# ============================================================================
# 验收 3：AI 管线与 API 端点
# ============================================================================


class TestAcceptance3AiPipelineAndApiEndpoints:
    @pytest.mark.asyncio
    async def test_should_invoke_render_generic_background_and_closing(self):
        with patch(
            "open_notebook.ai.project_env_pipeline._invoke_text",
            new_callable=AsyncMock,
            return_value="渲染出的段落内容",
        ) as mock_invoke:
            bg_result = await render_generic_background(
                name="测试项目",
                period_start="2024.01",
                period_end="2024.10",
                source_type="real",
                candidate={"background": "背景文本"},
            )
            assert bg_result == "渲染出的段落内容"
            assert mock_invoke.call_args[0][0] == "project_env/generic_background"

            cl_result = await render_generic_closing(
                name="测试项目",
                period_start="2024.01",
                period_end="2024.10",
                source_type="real",
                candidate={"background": "背景文本"},
            )
            assert cl_result == "渲染出的段落内容"
            assert mock_invoke.call_args[0][0] == "project_env/generic_closing"

    def test_should_support_target_all_background_and_closing_in_creation_generate(
        self,
    ):
        client = _client()
        draft = {
            "boxes": {
                "background": {"text": "已确认背景", "confirmed_at": "t1"},
                "tech_stack": {
                    "cards": [{"name": "TiDB", "selected": True}],
                    "paragraph": "技术段落",
                    "confirmed_at": "t2",
                },
                "tuning_process": {"text": "调优", "confirmed_at": "t3"},
                "problems_solutions": {"text": "问题与对策", "confirmed_at": "t4"},
            },
            "my_role": "架构师",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 0,
        }
        env = _sample_env(status="creation_pending", creation_draft=draft)

        with (
            patch(
                "api.routers.project_envs.ProjectEnv.get",
                new_callable=AsyncMock,
                return_value=env,
            ),
            patch(
                "api.routers.project_envs.repo_query",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "api.routers.project_envs.render_generic_background",
                new_callable=AsyncMock,
                return_value="考场通用背景段落。",
            ) as mock_bg,
            patch(
                "api.routers.project_envs.render_generic_closing",
                new_callable=AsyncMock,
                return_value="考场通用结尾反思段落。",
            ) as mock_cl,
        ):
            # 1. target = all
            res_all = client.post(
                "/api/project-envs/project_env:test_dual/creation/generic_paragraph/generate",
                json={"target": "all"},
            )
            assert res_all.status_code == 200, res_all.text
            data_all = res_all.json()
            assert data_all["generic_background"] == "考场通用背景段落。"
            assert data_all["generic_closing"] == "考场通用结尾反思段落。"
            assert data_all["text"] == "考场通用背景段落。\n\n考场通用结尾反思段落。"
            mock_bg.assert_awaited_once()
            mock_cl.assert_awaited_once()

            # 2. target = background
            mock_bg.reset_mock()
            mock_cl.reset_mock()
            res_bg = client.post(
                "/api/project-envs/project_env:test_dual/creation/generic_paragraph/generate",
                json={"target": "background"},
            )
            assert res_bg.status_code == 200
            data_bg = res_bg.json()
            assert data_bg["generic_background"] == "考场通用背景段落。"
            assert data_bg["generic_closing"] is None
            mock_bg.assert_awaited_once()
            mock_cl.assert_not_awaited()

            # 3. target = closing
            mock_bg.reset_mock()
            mock_cl.reset_mock()
            res_cl = client.post(
                "/api/project-envs/project_env:test_dual/creation/generic_paragraph/generate",
                json={"target": "closing"},
            )
            assert res_cl.status_code == 200
            data_cl = res_cl.json()
            assert data_cl["generic_closing"] == "考场通用结尾反思段落。"
            assert data_cl["generic_background"] is None
            mock_cl.assert_awaited_once()
            mock_bg.assert_not_awaited()

    def test_should_save_creation_box_with_generic_dual_parts_and_validate(self):
        client = _client()
        draft = {
            "boxes": {},
            "my_role": "架构师",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 0,
        }
        env = _sample_env(status="creation_pending", creation_draft=draft)

        with (
            patch(
                "api.routers.project_envs.ProjectEnv.get",
                new_callable=AsyncMock,
                return_value=env,
            ),
            patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
            patch(
                "api.routers.project_envs.repo_query",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            # 正常保存双段
            res = client.post(
                "/api/project-envs/project_env:test_dual/creation/generic_paragraph/save",
                json={
                    "generic_background": "手写通用背景段落",
                    "generic_closing": "手写通用结尾反思",
                    "prompt": "手填补充方向",
                },
            )
            assert res.status_code == 200, res.text
            assert env.creation_draft is not None
            saved_box = env.creation_draft["boxes"]["generic_paragraph"]
            assert saved_box["generic_background"] == "手写通用背景段落"
            assert saved_box["generic_closing"] == "手写通用结尾反思"
            assert saved_box["text"] == "手写通用背景段落\n\n手写通用结尾反思"
            assert saved_box["prompt"] == "手填补充方向"
            assert "confirmed_at" in saved_box

            # 异常路径：一空一有值报错 422 empty_text
            res_empty = client.post(
                "/api/project-envs/project_env:test_dual/creation/generic_paragraph/save",
                json={
                    "generic_background": "仅有背景",
                    "generic_closing": "   ",
                },
            )
            assert res_empty.status_code == 422
            assert res_empty.json()["detail"]["reason"] == "empty_text"

            # 异常路径：超过 5000 字符限制报错 422 text_too_long
            res_too_long = client.post(
                "/api/project-envs/project_env:test_dual/creation/generic_paragraph/save",
                json={
                    "generic_background": "长" * 5001,
                    "generic_closing": "正常结尾",
                },
            )
            assert res_too_long.status_code == 422
            assert res_too_long.json()["detail"]["reason"] == "text_too_long"

    def test_should_finalize_creation_persisting_dual_parts_and_syncing_generic_paragraph(
        self,
    ):
        client = _client()
        draft = {
            "boxes": {
                "background": {"text": "背景叙述。", "confirmed_at": "t1"},
                "tech_stack": {
                    "cards": [{"name": "Redis", "selected": True, "round": 0}],
                    "paragraph": "技术背景段落。",
                    "confirmed_at": "t2",
                },
                "tuning_process": {"text": "调优叙述。", "confirmed_at": "t3"},
                "problems_solutions": {"text": "问题与方案。", "confirmed_at": "t4"},
                "generic_paragraph": {
                    "generic_background": "双段背景收口内容。",
                    "generic_closing": "双段结尾收口内容。",
                    "text": "双段背景收口内容。\n\n双段结尾收口内容。",
                    "confirmed_at": "t5",
                },
            },
            "my_role": "资深架构师",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 0,
        }
        env = _sample_env(status="creation_pending", creation_draft=draft)

        with (
            patch(
                "api.routers.project_envs.ProjectEnv.get",
                new_callable=AsyncMock,
                return_value=env,
            ),
            patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
            patch(
                "api.routers.project_envs.CommandService.submit_command_job",
                new_callable=AsyncMock,
                return_value="command:job99",
            ),
        ):
            res = client.post(
                "/api/project-envs/project_env:test_dual/creation/finalize",
                json={"my_role": "资深架构师"},
            )
            assert res.status_code == 200, res.text
            assert env.generic_background == "双段背景收口内容。"
            assert env.generic_closing == "双段结尾收口内容。"
            assert env.generic_paragraph == "双段背景收口内容。\n\n双段结尾收口内容。"

    def test_should_call_stateless_generic_background_closing_and_dual_endpoints(self):
        client = _client()
        env = _sample_env(status="verified")
        with (
            patch(
                "api.routers.project_envs.ProjectEnv.get",
                new_callable=AsyncMock,
                return_value=env,
            ),
            patch(
                "api.routers.project_envs.repo_query",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "api.routers.project_envs.render_generic_background",
                new_callable=AsyncMock,
                return_value="无状态生成背景",
            ),
            patch(
                "api.routers.project_envs.render_generic_closing",
                new_callable=AsyncMock,
                return_value="无状态生成结尾",
            ),
        ):
            res_bg = client.post(
                "/api/project-envs/project_env:test_dual/generic-background/generate"
            )
            assert res_bg.status_code == 200
            assert res_bg.json()["generic_background"] == "无状态生成背景"

            res_cl = client.post(
                "/api/project-envs/project_env:test_dual/generic-closing/generate"
            )
            assert res_cl.status_code == 200
            assert res_cl.json()["generic_closing"] == "无状态生成结尾"

            res_dual = client.post(
                "/api/project-envs/project_env:test_dual/generic-dual/generate"
            )
            assert res_dual.status_code == 200
            assert res_dual.json()["generic_background"] == "无状态生成背景"
            assert res_dual.json()["generic_closing"] == "无状态生成结尾"

    def test_should_seed_dual_generic_boxes_on_defer_creation(self):
        client = _client()
        created_env = None

        async def fake_save(self_env):
            nonlocal created_env
            self_env.id = "project_env:seeded"
            created_env = self_env

        with (
            patch(
                "api.routers.project_envs.repo_query",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "api.routers.project_envs._submit_verification", new_callable=AsyncMock
            ),
            patch.object(ProjectEnv, "save", autospec=True, side_effect=fake_save),
        ):
            # 1. defer 模式且提供双段种子
            res = client.post(
                "/api/project-envs",
                json={
                    "name": "种子双段环境",
                    "period_start": "2024.01",
                    "period_end": "2024.10",
                    "source_type": "real",
                    "defer_verification": True,
                    "generic_background": "预设背景段落",
                    "generic_closing": "预设结尾段落",
                },
            )
            assert res.status_code == 200, res.text
            assert created_env is not None
            assert created_env.generic_background is None
            assert created_env.generic_closing is None
            gp_box = created_env.creation_draft["boxes"]["generic_paragraph"]
            assert gp_box["generic_background"] == "预设背景段落"
            assert gp_box["generic_closing"] == "预设结尾段落"
            assert gp_box["text"] == "预设背景段落\n\n预设结尾段落"

            # 2. 非 defer 模式直接落库
            res_direct = client.post(
                "/api/project-envs",
                json={
                    "name": "直接双段环境",
                    "period_start": "2024.01",
                    "period_end": "2024.10",
                    "source_type": "real",
                    "defer_verification": False,
                    "generic_background": "直接背景段落",
                    "generic_closing": "直接结尾段落",
                },
            )
            assert res_direct.status_code == 200, res_direct.text
            assert created_env.generic_background == "直接背景段落"
            assert created_env.generic_closing == "直接结尾段落"


# ============================================================================
# 验收 4：论文上下文注入与出文消费
# ============================================================================


class TestAcceptance4EssayContextInjectionAndConsumption:
    def test_should_render_dual_section_headers_when_background_and_closing_present(
        self,
    ):
        block = _generic_paragraph_block(
            paragraph="已组合单段（应被优先按双段标头拆分）",
            background="这是正文一通用的业务背景与立项说明。",
            closing="这是正文三通用的稳定运行成效、架构权衡与技术反思。",
        )
        assert (
            "【考场通用背景（正文一开头）】（可直接套用并填补技术留空）：\n这是正文一通用的业务背景与立项说明。"
            in block
        )
        assert (
            "【考场通用结尾（正文三结尾与反思）】（包含业务稳定运行成效、深度架构权衡折衷与真实反思不足）：\n这是正文三通用的稳定运行成效、架构权衡与技术反思。"
            in block
        )
        assert block.index("【考场通用背景（正文一开头）】") < block.index(
            "【考场通用结尾（正文三结尾与反思）】"
        )

    def test_should_gracefully_fallback_to_single_paragraph_when_only_legacy_generic_paragraph_exists(
        self,
    ):
        block = _generic_paragraph_block(
            paragraph="老版本存量通用段落，单段形式。",
            background=None,
            closing=None,
        )
        assert (
            block
            == "通用段落（写作时直接套用，填空处按项目实情填充）：\n老版本存量通用段落，单段形式。"
        )

    def test_should_return_empty_string_when_all_generic_fields_are_empty(self):
        assert _generic_paragraph_block(None, None, None) == ""
        assert _generic_paragraph_block("", "", "") == ""

    @pytest.mark.asyncio
    async def test_should_inject_dual_sections_into_rendered_project_env_context(self):
        env = _sample_env(
            status="verified",
            generic_background="注入背景。",
            generic_closing="注入结尾。",
            generic_paragraph="注入背景。\n\n注入结尾。",
        )
        with patch(
            "open_notebook.domain.project_env.ProjectEnv.get",
            new_callable=AsyncMock,
            return_value=env,
        ):
            result = await render_project_env_context("project_env:test_dual")
            assert result is not None
            text = result["text"]
            assert "【考场通用背景（正文一开头）】" in text
            assert "注入背景。" in text
            assert "【考场通用结尾（正文三结尾与反思）】" in text
            assert "注入结尾。" in text

    def test_should_verify_question_essay_template_consumption_contract(self):
        template_path = Path("prompts/ruankao/question_essay.jinja")
        content = template_path.read_text(encoding="utf-8")

        # 验证正文一明确指示消费【考场通用背景（正文一开头）】
        assert "【考场通用背景（正文一开头）】" in content
        assert "正文一" in content

        # 验证正文三明确指示消费【考场通用结尾（正文三结尾与反思）】
        assert "【考场通用结尾（正文三结尾与反思）】" in content
        assert "正文三" in content
