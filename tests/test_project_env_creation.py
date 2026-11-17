"""创造模式（生成素材流）后端测试：逐框生成/保存/收口 + 入口 + 守卫 + 收敛。

All DB and LLM seams are patched (same posture as test_project_envs_api.py);
the pipeline render functions are patched at the router namespace, the
convergence tests reuse the command Recorder pattern from
test_project_env_command.py.
"""

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from commands.project_env_commands import VerifyProjectEnvInput
from open_notebook.ai.project_env_pipeline import (
    CreationBackground,
    CreationBoxText,
    CreationCardsDraft,
    CreationTechCard,
    _harden_cards,
    _validate_creation_tuning,
    build_creation_ctx,
)
from open_notebook.domain.project_env import ProjectEnv
from open_notebook.exceptions import InvalidInputError

MIGRATIONS_DIR = Path("open_notebook/database/migrations")
ENV_TOKEN = "tok-creation"


def _client() -> TestClient:
    from api.main import app

    return TestClient(app)


def _creation_env(**overrides) -> ProjectEnv:
    data = dict(
        id="project_env:c1",
        name="物流 TMS 系统",
        background="",
        period_start="2025.01",
        period_end="2025.08",
        source_type="mock",
        keywords=["物流", "TMS"],
        industry="物流行业",
        tech_background="",
        status="creation_pending",
        creation_draft={
            "boxes": {},
            "my_role": "",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 0,
        },
        created=datetime(2026, 1, 1, 12, 0, 0),
        updated=datetime(2026, 1, 1, 12, 0, 0),
    )
    data.update(overrides)
    return ProjectEnv(**data)


def _get_env_patch(env: ProjectEnv):
    return patch(
        "api.routers.project_envs.ProjectEnv.get",
        new_callable=AsyncMock,
        return_value=env,
    )


async def _raise_timeout(*args: Any, **kwargs: Any) -> None:
    raise asyncio.TimeoutError()


# --- 迁移 44（creation_draft / tech_cards 字段） ---


class TestMigration44:
    def test_migration_files_exist(self):
        assert (MIGRATIONS_DIR / "44.surrealql").is_file()
        assert (MIGRATIONS_DIR / "44_down.surrealql").is_file()

    def test_manager_registers_migration_44_up_down_symmetric(self):
        from open_notebook.database.async_migrate import AsyncMigrationManager

        manager = AsyncMigrationManager()
        assert len(manager.up_migrations) == len(manager.down_migrations)
        up = manager.up_migrations[43].sql
        assert "creation_draft" in up
        assert "tech_cards" in up
        assert "project_env" in up
        assert "FLEXIBLE TYPE option<object>" in up
        down = manager.down_migrations[43].sql
        assert "REMOVE FIELD creation_draft" in down
        assert "REMOVE FIELD tech_cards" in down
        assert "project_env" in down

    def test_up_defines_flexible_optional_objects(self):
        sql = (MIGRATIONS_DIR / "44.surrealql").read_text()
        assert "DEFINE FIELD creation_draft ON TABLE project_env" in sql
        assert "DEFINE FIELD tech_cards ON TABLE project_env" in sql
        assert "FLEXIBLE TYPE option<object>" in sql

    def test_down_removes_both_fields(self):
        sql = (MIGRATIONS_DIR / "44_down.surrealql").read_text()
        assert "REMOVE FIELD creation_draft ON TABLE project_env" in sql
        assert "REMOVE FIELD tech_cards ON TABLE project_env" in sql


def test_creation_pending_passes_model_validation_new_fields_default_none():
    env = _creation_env()
    assert env.status == "creation_pending"
    # 存量行（迁移 44 前创建）不带新字段：模型侧默认 None
    legacy = _creation_env(status="pending", creation_draft=None, tech_cards=None)
    assert legacy.creation_draft is None
    assert legacy.tech_cards is None


def test_unknown_status_still_rejected():
    with pytest.raises(InvalidInputError):
        _creation_env(status="bogus")


# --- GET /creation（断点续作读回） ---


def test_get_creation_status_returns_draft():
    client = _client()
    draft = {
        "boxes": {"background": {"text": "已确认背景。", "confirmed_at": "x"}},
        "my_role": "架构师",
        "input_source": {"kind": "keywords"},
        "regen_rounds": 1,
    }
    env = _creation_env(creation_draft=draft)
    with _get_env_patch(env):
        response = client.get("/api/project-envs/project_env:c1/creation")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "creation_pending"
    assert body["creation_draft"] == draft


def test_get_creation_status_legacy_env_returns_200_without_draft():
    client = _client()
    env = _creation_env(status="verified", creation_draft=None)
    with _get_env_patch(env):
        response = client.get("/api/project-envs/project_env:c1/creation")

    assert response.status_code == 200
    # running_stages 恒在（注册表在途素材框名；无任务=空列表）
    assert response.json() == {
        "status": "verified",
        "creation_draft": None,
        "running_stages": [],
    }


def test_get_creation_status_unknown_env_404():
    client = _client()

    async def raise_not_found(env_id):
        from open_notebook.exceptions import NotFoundError

        raise NotFoundError("missing")

    with patch("api.routers.project_envs.ProjectEnv.get", side_effect=raise_not_found):
        response = client.get("/api/project-envs/project_env:nope/creation")

    assert response.status_code == 404


# --- 逐框 generate ---


def test_generate_background_box_keywords_channel_returns_text_and_my_role():
    client = _client()
    env = _creation_env()
    captured: Dict[str, Any] = {}

    async def fake_render(ctx, on_delta=None, on_stage=None):
        captured.update(ctx)
        return CreationBackground(text="项目背景叙述。", my_role="我担任架构师。")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_background",
            side_effect=fake_render,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate"
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stage"] == "background"
    assert body["text"] == "项目背景叙述。"
    assert body["my_role"] == "我担任架构师。"
    # keywords 通道入参注入
    assert captured["kind"] == "keywords"
    assert captured["keywords"] == ["物流", "TMS"]
    assert captured["period_start"] == "2025.01"
    assert "now_month" in captured  # legal_window 随 ctx 下发


def test_generate_background_box_real_text_channel_omits_my_role():
    client = _client()
    env = _creation_env(
        source_type="real",
        creation_draft={
            "boxes": {},
            "my_role": "系统架构师",
            "input_source": {
                "kind": "real_text",
                "fields": {
                    "background": "用户手填背景原文。",
                    "tech_background": "",
                    "tuning_process": "",
                    "problems_solutions": "",
                    "my_role": "项目负责人",
                },
            },
            "regen_rounds": 0,
        },
    )
    captured: Dict[str, Any] = {}

    async def fake_render(ctx, on_delta=None, on_stage=None):
        captured.update(ctx)
        return CreationBackground(text="改写后的背景。", my_role="AI 生成的角色")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_background",
            side_effect=fake_render,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate"
        )

    assert response.status_code == 200
    assert response.json()["my_role"] is None  # real_text 通道不带 AI 角色
    assert captured["kind"] == "real_text"
    assert captured["fields"]["background"] == "用户手填背景原文。"


def test_generate_prd_channel_ctx_carries_prd_seed():
    client = _client()
    seed = {"background": "PRD 背景原文。", "my_role": ""}
    env = _creation_env(
        creation_draft={
            "boxes": {},
            "my_role": "",
            "input_source": {"kind": "prd", "prd_seed": seed},
            "regen_rounds": 0,
        },
    )
    captured: Dict[str, Any] = {}

    async def fake_render(ctx, on_delta=None, on_stage=None):
        captured.update(ctx)
        return CreationBackground(text="按 PRD 改写的背景。", my_role="架构师")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_background",
            side_effect=fake_render,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate"
        )

    assert response.status_code == 200
    assert response.json()["my_role"] == "架构师"
    assert captured["kind"] == "prd"
    assert captured["prd_seed"] == seed


def test_generate_tuning_and_problems_boxes():
    client = _client()
    for stage, func in (
        ("tuning_process", "render_creation_tuning"),
        ("problems_solutions", "render_creation_problems"),
    ):
        env = _creation_env()

        async def fake_render(ctx, on_delta=None, on_stage=None, _func=func):
            return CreationBoxText(text=f"{_func} 输出。")

        with (
            _get_env_patch(env),
            patch(f"api.routers.project_envs.{func}", side_effect=fake_render),
        ):
            response = client.post(
                f"/api/project-envs/project_env:c1/creation/{stage}/generate"
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["stage"] == stage
        assert body["text"] == f"{func} 输出。"
        assert body["cards"] is None  # 文本框不带卡片结构


def test_generate_tuning_bad_structure_returns_502():
    """调优框 validator：无枚举标记的散文两次尝试都不合格 → None → 502。"""
    import open_notebook.ai.project_env_pipeline as pipeline

    client = _client()
    env = _creation_env()

    async def fake_invoke(
        template,
        data,
        result_model,
        model_id,
        budget=None,
        validator=None,
        max_tokens=4096,
        on_delta=None,
        on_stage=None,
    ):
        assert validator is not None
        bad = result_model(text="没有枚举标记的连续调优散文，也没有复测收口。")
        assert validator(bad)  # 坏结构必须被判不合格
        return None  # 重试后仍失败 → None

    with (
        _get_env_patch(env),
        patch.object(pipeline, "_invoke_json", fake_invoke),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tuning_process/generate"
        )

    assert response.status_code == 502
    assert response.json()["detail"]["reason"] == "model_error"


@pytest.mark.parametrize(
    "markers,expect_ok",
    [
        ("其一…其二…复测显示，延迟由100ms降至40ms。", True),
        ("一是…二是…复测显示，吞吐提升至2万QPS。", True),
        ("只有收口句没有枚举标记。", False),
        ("其一…其三…缺第二项也没有收口句。", False),
    ],
)
def test_validate_creation_tuning_contract(markers: str, expect_ok: bool):
    assert (_validate_creation_tuning(CreationBoxText(text=markers)) == "") is expect_ok


def test_generate_box_timeout_returns_504():
    client = _client()
    env = _creation_env()
    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_background",
            side_effect=_raise_timeout,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate"
        )

    assert response.status_code == 504
    assert response.json()["detail"]["reason"] == "model_timeout"


def test_generate_box_model_none_returns_502():
    client = _client()
    env = _creation_env()
    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_problems",
            new_callable=AsyncMock,
            return_value=None,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/problems_solutions/generate"
        )

    assert response.status_code == 502
    assert response.json()["detail"]["reason"] == "model_error"


def test_generate_box_guards():
    client = _client()
    # 非法 stage
    with _get_env_patch(_creation_env()):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/bogus/generate"
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "invalid_stage"

    # 非 creation_pending
    with _get_env_patch(_creation_env(status="pending")):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate"
        )
    assert response.status_code == 409
    assert response.json()["detail"]["reason"] == "not_in_creation"

    # keywords 通道缺关键词
    with _get_env_patch(_creation_env(keywords=[])):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate"
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "no_keywords"

    # prd 通道缺种子
    with _get_env_patch(
        _creation_env(
            creation_draft={
                "boxes": {},
                "my_role": "",
                "input_source": {"kind": "prd"},
                "regen_rounds": 0,
            }
        )
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate"
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "no_prd_seed"

    # real_text 通道缺对应原文
    with _get_env_patch(
        _creation_env(
            source_type="real",
            creation_draft={
                "boxes": {},
                "my_role": "系统架构师",
                "input_source": {"kind": "real_text", "fields": {}},
                "regen_rounds": 0,
            },
        )
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tuning_process/generate"
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "no_source_text"


def test_generate_tech_stack_returns_cards_paragraph_dropped():
    client = _client()
    env = _creation_env()
    cards_draft = CreationCardsDraft(
        cards=[
            CreationTechCard(
                name="Redis", version="7.0", kind="cache", description="缓存中间件。"
            ),
            CreationTechCard(name="JSON", kind="other", description="数据格式。"),
            CreationTechCard(
                name="Spring Boot",
                version="3.3",
                kind="framework",
                description="后端框架。",
            ),
        ]
    )

    async def fake_cards(ctx, existing_names, mode, on_delta=None, on_stage=None):
        assert existing_names == []
        assert mode == "normal"
        return cards_draft

    async def fake_paragraph(ctx, cards, on_delta=None, on_stage=None):
        return CreationBoxText(text="覆盖全部选中卡的技术背景段落。")

    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.render_creation_cards", side_effect=fake_cards),
        patch(
            "api.routers.project_envs.render_creation_paragraph",
            side_effect=fake_paragraph,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/generate"
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stage"] == "tech_stack"
    assert body["dropped"] == 1  # JSON 是禁入名
    names = [card["name"] for card in body["cards"]]
    assert names == ["Redis", "Spring Boot"]
    for card in body["cards"]:
        assert card["selected"] is True
        assert card["round"] == 0
    # 两版 GA（2022.05 / 2024.05）均不晚于 period_start 2025.01 → 版本保留
    assert body["cards"][0]["version"] == "7.0"
    assert body["cards"][1]["version"] == "3.3"
    assert body["paragraph"] == "覆盖全部选中卡的技术背景段落。"


def test_generate_generic_box_assembles_candidate_from_confirmed_boxes():
    client = _client()
    draft = {
        "boxes": {
            "background": {"text": "背景。", "confirmed_at": "t1"},
            "tech_stack": {
                "cards": [{"name": "Redis", "selected": True, "round": 0}],
                "paragraph": "技术段落。",
                "confirmed_at": "t2",
            },
            "tuning_process": {"text": "调优。", "confirmed_at": "t3"},
            "problems_solutions": {"text": "问题。", "confirmed_at": "t4"},
        },
        "my_role": "架构师",
        "input_source": {"kind": "keywords"},
        "regen_rounds": 0,
    }
    env = _creation_env(creation_draft=draft)
    captured: Dict[str, Any] = {}

    async def fake_bg(**kwargs):
        captured["bg"] = kwargs
        return "通用开头背景。"

    async def fake_cl(**kwargs):
        captured["cl"] = kwargs
        return "通用结尾反思。"

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_generic_background",
            side_effect=fake_bg,
        ),
        patch(
            "api.routers.project_envs.render_generic_closing",
            side_effect=fake_cl,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/generic_paragraph/generate"
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stage"] == "generic_paragraph"
    assert body["generic_background"] == "通用开头背景。"
    assert body["generic_closing"] == "通用结尾反思。"
    assert body["text"] == "通用开头背景。\n\n通用结尾反思。"
    candidate = captured["bg"]["candidate"]
    assert candidate["background"] == "背景。"
    assert candidate["tech_background"] == "技术段落。"
    assert candidate["tuning_process"] == "调优。"
    assert candidate["problems_solutions"] == "问题。"
    assert candidate["my_role"] == "架构师"


def test_generate_generic_box_without_confirmed_boxes_422():
    client = _client()
    with _get_env_patch(_creation_env()):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/generic_paragraph/generate"
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "no_material"


# --- 卡片硬化（_harden_cards） ---


def test_harden_cards_deversions_ga_violation():
    # Spring Boot 3.3 GA 2024.05，period_start 2024.01 → GA 晚于开始 → 去版本
    cards, dropped = _harden_cards(
        [{"name": "Spring Boot", "version": "3.3", "kind": "framework"}],
        "2024.01",
    )
    assert dropped == 0
    assert cards[0]["name"] == "Spring Boot"
    assert cards[0]["version"] is None


def test_harden_cards_off_table_version_kept():
    # etcd 不在静态锚点表：off_table 保留版本（对齐 prescreen 哲学）
    cards, _ = _harden_cards(
        [{"name": "etcd", "version": "3.5", "kind": "database"}],
        "2020.01",
    )
    assert cards[0]["version"] == "3.5"


def test_harden_cards_drops_era_card_before_earliest():
    # qwen 最早 2023.08，period_start 2023.01 → 整卡丢弃
    cards, dropped = _harden_cards(
        [{"name": "qwen", "version": "2.5", "kind": "model"}],
        "2023.01",
    )
    assert cards == []
    assert dropped == 1


def test_harden_cards_drops_disallowed_names_with_count():
    raw = [
        {"name": "Web API"},
        {"name": "Key"},
        {"name": "JSON"},
        {"name": "Redis", "version": "7.0", "kind": "cache", "description": "缓存"},
    ]
    cards, dropped = _harden_cards(raw, "2025.01")
    assert [card["name"] for card in cards] == ["Redis"]
    assert dropped == 3


def test_harden_cards_dedups_normalized_names():
    raw = [
        {"name": "Redis", "kind": "cache"},
        {"name": "redis ", "kind": "cache"},
        {"name": "Kafka", "kind": "framework"},
    ]
    cards, dropped = _harden_cards(raw, "2025.01")
    assert [card["name"] for card in cards] == ["Redis", "Kafka"]
    assert dropped == 1


def test_harden_cards_clamps_first_round_and_regen():
    raw = [{"name": f"Tech{i}", "kind": "other"} for i in range(10)]
    cards, dropped = _harden_cards(raw, "2025.01")
    assert len(cards) == 8  # 首轮 ≤8
    assert dropped == 2

    regen, dropped = _harden_cards(raw, "2025.01", existing=["Tech0"])
    assert len(regen) == 4  # 增量 ≤4
    assert [card["name"] for card in regen][0] == "Tech1"
    assert dropped == 6


def test_harden_cards_passes_through_selected_and_round():
    cards, _ = _harden_cards(
        [{"name": "Redis", "selected": False, "round": 2}], "2025.01"
    )
    assert cards[0]["selected"] is False
    assert cards[0]["round"] == 2


def test_harden_cards_truncates_description_to_200():
    cards, _ = _harden_cards([{"name": "Redis", "description": "描" * 300}], "2025.01")
    assert len(cards[0]["description"]) == 200


# --- tech_stack regenerate ---


def _stored_tech_box() -> Dict[str, Any]:
    return {
        "cards": [
            {
                "name": "Redis",
                "version": "7.0",
                "kind": "cache",
                "description": "缓存。",
                "selected": True,
                "round": 0,
            }
        ],
        "paragraph": "存量技术段落。",
        "confirmed_at": "t2",
    }


def _regen_env(**overrides) -> ProjectEnv:
    draft = {
        "boxes": {"tech_stack": _stored_tech_box()},
        "my_role": "",
        "input_source": {"kind": "keywords"},
        "regen_rounds": 0,
    }
    return _creation_env(creation_draft=draft, **overrides)


def test_regenerate_more_mode_appends_new_cards_with_round_marker():
    client = _client()
    env = _regen_env()

    async def fake_cards(ctx, existing_names, mode, on_delta=None, on_stage=None):
        assert existing_names == ["Redis"]
        assert mode == "more"
        return CreationCardsDraft(
            cards=[
                CreationTechCard(name="Redis", kind="cache"),  # 与存量重名 → 丢弃
                CreationTechCard(name="Kafka", kind="framework", description="消息。"),
            ]
        )

    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        patch("api.routers.project_envs.render_creation_cards", side_effect=fake_cards),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate",
            json={"mode": "more"},
        )

    assert response.status_code == 200, response.text
    body = response.json()
    names = [card["name"] for card in body["cards"]]
    assert names == ["Redis", "Kafka"]  # 两轮无重名
    assert body["cards"][0]["round"] == 0  # 存量卡不动
    assert body["cards"][1]["round"] == 1  # 新卡 round = 当前 regen_rounds
    assert body["dropped"] == 1
    assert body["rounds_used"] == 1
    assert body["paragraph"] is None  # more 模式不出段落
    # 成功才计数：随结果落库 regen_rounds
    assert (env.creation_draft or {}).get("regen_rounds") == 1


def test_regenerate_polish_mode_returns_paragraph_over_selected_cards():
    client = _client()
    env = _regen_env()

    async def fake_cards(ctx, existing_names, mode, on_delta=None, on_stage=None):
        assert mode == "polish"
        return CreationCardsDraft(
            cards=[
                CreationTechCard(name="RocketMQ", kind="framework"),
                CreationTechCard(name="etcd", kind="database"),
                CreationTechCard(name="Consul", kind="other"),
            ]
        )

    captured_paragraph_cards: List[Dict[str, Any]] = []

    async def fake_paragraph(ctx, cards, on_delta=None, on_stage=None):
        captured_paragraph_cards.extend(cards)
        return CreationBoxText(text="覆盖全部选中卡的新段落。")

    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        patch("api.routers.project_envs.render_creation_cards", side_effect=fake_cards),
        patch(
            "api.routers.project_envs.render_creation_paragraph",
            side_effect=fake_paragraph,
        ),
    ):
        polish_response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate",
            json={"mode": "polish"},
        )

    assert polish_response.status_code == 200, polish_response.text
    polish_body = polish_response.json()
    # polish 卡数 ≥ more（本夹具 more=2、polish=3+存量）
    assert len(polish_body["cards"]) >= 2
    assert polish_body["paragraph"] == "覆盖全部选中卡的新段落。"
    assert polish_body["rounds_used"] == 1
    # 段落覆盖全部选中卡（存量 Redis + 三张新卡）
    assert [card["name"] for card in captured_paragraph_cards] == [
        "Redis",
        "RocketMQ",
        "etcd",
        "Consul",
    ]


def test_regenerate_failure_does_not_count_round():
    """同步端点对齐流式/ADR-023：LLM 返回 None → 502 model_error，
    regen_rounds 不加、不落库（失败不扣轮次）。"""
    client = _client()
    env = _regen_env()
    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock
        ) as save,
        patch(
            "api.routers.project_envs.render_creation_cards",
            new_callable=AsyncMock,
            return_value=None,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate",
            json={"mode": "more"},
        )

    assert response.status_code == 502
    assert response.json()["detail"]["reason"] == "model_error"
    assert (env.creation_draft or {})["regen_rounds"] == 0
    save.assert_not_awaited()


def test_regenerate_success_counts_round_once():
    """成功才计数：卡片+段落两次串行 LLM 调用算一轮，regen_rounds 恰 +1、
    随结果恰一次落库（无前置计数 save）。"""
    client = _client()
    env = _regen_env()

    async def ok_cards(ctx, existing_names, mode, on_delta=None, on_stage=None):
        return CreationCardsDraft(
            cards=[
                CreationTechCard(name="Kafka", kind="framework", description="消息。")
            ]
        )

    async def ok_paragraph(ctx, cards, on_delta=None, on_stage=None):
        return CreationBoxText(text="换血段落。")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock
        ) as save,
        patch(
            "api.routers.project_envs.render_creation_cards", side_effect=ok_cards
        ) as render_cards,
        patch(
            "api.routers.project_envs.render_creation_paragraph",
            side_effect=ok_paragraph,
        ) as render_paragraph,
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate",
            json={"mode": "polish"},
        )

    assert response.status_code == 200, response.text
    assert response.json()["rounds_used"] == 1
    # 两次串行调用 = 一轮
    assert render_cards.await_count == 1
    assert render_paragraph.await_count == 1
    assert (env.creation_draft or {}).get("regen_rounds") == 1
    save.assert_awaited_once()


def test_regenerate_rounds_cap_returns_422():
    client = _client()
    draft = {
        "boxes": {"tech_stack": _stored_tech_box()},
        "my_role": "",
        "input_source": {"kind": "keywords"},
        "regen_rounds": 5,
    }
    env = _creation_env(creation_draft=draft)
    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.render_creation_cards", new_callable=AsyncMock),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate",
            json={"mode": "more"},
        )

    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "regen_rounds_exceeded"


def test_regenerate_guards_invalid_mode_and_status():
    client = _client()
    with (
        _get_env_patch(_regen_env()),
        patch("api.routers.project_envs.render_creation_cards", new_callable=AsyncMock),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate",
            json={"mode": "bogus"},
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "invalid_mode"

    with _get_env_patch(_creation_env(status="pending")):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate",
            json={"mode": "more"},
        )
    assert response.status_code == 409
    assert response.json()["detail"]["reason"] == "not_in_creation"


def test_regenerate_without_stored_cards_behaves_like_first_generate():
    client = _client()
    env = _creation_env()  # 无存量卡

    async def fake_cards(ctx, existing_names, mode, on_delta=None, on_stage=None):
        assert existing_names == []
        assert mode == "normal"
        return CreationCardsDraft(
            cards=[CreationTechCard(name="Redis", version="7.0", kind="cache")]
        )

    async def fake_paragraph(ctx, cards, on_delta=None, on_stage=None):
        return CreationBoxText(text="首段。")

    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        patch("api.routers.project_envs.render_creation_cards", side_effect=fake_cards),
        patch(
            "api.routers.project_envs.render_creation_paragraph",
            side_effect=fake_paragraph,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate",
            json={"mode": "more"},
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["cards"][0]["round"] == 0
    assert body["paragraph"] == "首段。"


# --- tech_stack/paragraph（描述段落由选中卡片派生） ---


def test_paragraph_endpoint_returns_derived_paragraph():
    client = _client()
    env = _creation_env()
    captured: Dict[str, Any] = {}

    async def fake_paragraph(ctx, cards, on_delta=None, on_stage=None):
        captured["cards"] = cards
        return CreationBoxText(text="派生段落。")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_paragraph",
            side_effect=fake_paragraph,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/paragraph",
            json={
                "cards": [
                    {"name": "Redis", "version": "7.0", "kind": "cache"},
                    {"name": "JSON"},
                ]
            },
        )

    assert response.status_code == 200, response.text
    assert response.json() == {"paragraph": "派生段落。"}
    assert [card["name"] for card in captured["cards"]] == ["Redis"]  # 垃圾名被硬化


def test_paragraph_endpoint_empty_cards_422():
    client = _client()
    with _get_env_patch(_creation_env()):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/paragraph",
            json={"cards": [{"name": "JSON"}]},  # 全部被禁入名拒收
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "no_cards"


# --- existing_context 排重注入（generate / paragraph 的 ctx 组装） ---


def test_generate_box_injects_existing_context_from_other_boxes():
    """多框已定：其余框 text（tech_stack 取 paragraph）注入 existing_context，
    当前框自身与空文本框排除。"""
    client = _client()
    env = _creation_env(
        creation_draft={
            "boxes": {
                "background": {
                    "text": "已定背景，立下平均响应 10ms 指标。",
                    "confirmed_at": "t1",
                },
                "tech_stack": {
                    "cards": [],
                    "paragraph": "已定技术段。",
                    "confirmed_at": "t2",
                },
                "tuning_process": {"text": "   "},  # 空文本框跳过
            },
            "my_role": "",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 0,
        }
    )
    captured: Dict[str, Any] = {}

    async def fake_render(ctx, on_delta=None, on_stage=None):
        captured.update(ctx)
        return CreationBoxText(text="问题与对策。")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_problems",
            side_effect=fake_render,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/problems_solutions/generate"
        )

    assert response.status_code == 200, response.text
    assert captured["existing_context"] == {
        "background": "已定背景，立下平均响应 10ms 指标。",
        "tech_stack": "已定技术段。",
    }


def test_generate_box_without_other_boxes_omits_existing_context():
    """只有当前框自身有内容：不注入 existing_context 键（模板 if 跳过）。"""
    client = _client()
    env = _creation_env(
        creation_draft={
            "boxes": {
                "tuning_process": {"text": "已有调优框自身。", "confirmed_at": "t1"}
            },
            "my_role": "",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 0,
        }
    )
    captured: Dict[str, Any] = {}

    async def fake_render(ctx, on_delta=None, on_stage=None):
        captured.update(ctx)
        return CreationBoxText(text="重写的调优叙述。")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_tuning",
            side_effect=fake_render,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tuning_process/generate"
        )

    assert response.status_code == 200, response.text
    assert "existing_context" not in captured


def test_paragraph_derive_injects_existing_context_excluding_tech_stack():
    """段落派生：注入其余框内容，tech_stack 自身（cards+paragraph）排除。"""
    client = _client()
    env = _creation_env(
        creation_draft={
            "boxes": {
                "background": {"text": "已定背景。", "confirmed_at": "t1"},
                "tech_stack": _stored_tech_box(),
            },
            "my_role": "",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 0,
        }
    )
    captured: Dict[str, Any] = {}

    async def fake_paragraph(ctx, cards, on_delta=None, on_stage=None):
        captured.update(ctx)
        return CreationBoxText(text="派生段落。")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_paragraph",
            side_effect=fake_paragraph,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/paragraph",
            json={"cards": [{"name": "Redis", "version": "7.0", "kind": "cache"}]},
        )

    assert response.status_code == 200, response.text
    assert captured["existing_context"] == {"background": "已定背景。"}


@pytest.mark.parametrize("mode", ["more", "polish"])
def test_regenerate_ctx_carries_existing_context_excluding_tech_stack(mode: str):
    """regenerate（more/polish）与 generate 同一注入契约：其余框文本进
    existing_context；tech_stack 自身（存量卡+段落）排除——存量段落绝不回流。
    polish 的段落渲染复用同一 ctx，两次调用注入一致。"""
    client = _client()
    env = _creation_env(
        creation_draft={
            "boxes": {
                "background": {
                    "text": "已定背景，立下 P95 指标。",
                    "confirmed_at": "t1",
                },
                "tuning_process": {"text": "已定调优。", "confirmed_at": "t3"},
                "problems_solutions": {"text": "  "},  # 空文本框跳过
                "tech_stack": _stored_tech_box(),  # 段落「存量技术段落。」
            },
            "my_role": "",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 0,
        }
    )
    captured: List[Dict[str, Any]] = []

    async def fake_cards(ctx, existing_names, mode_arg, on_delta=None, on_stage=None):
        assert mode_arg == mode
        captured.append(dict(ctx))
        return CreationCardsDraft(
            cards=[
                CreationTechCard(name="Kafka", kind="framework", description="消息。")
            ]
        )

    async def fake_paragraph(ctx, cards, on_delta=None, on_stage=None):
        captured.append(dict(ctx))
        return CreationBoxText(text="技术段落。")

    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        patch("api.routers.project_envs.render_creation_cards", side_effect=fake_cards),
        patch(
            "api.routers.project_envs.render_creation_paragraph",
            side_effect=fake_paragraph,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate",
            json={"mode": mode},
        )

    assert response.status_code == 200, response.text
    expected = {
        "background": "已定背景，立下 P95 指标。",
        "tuning_process": "已定调优。",
    }
    assert captured[0]["existing_context"] == expected
    assert "存量技术段落。" not in captured[0]["existing_context"].values()
    if mode == "polish":
        assert len(captured) == 2
        assert captured[1]["existing_context"] == expected
    else:
        assert len(captured) == 1  # more 模式不出段落


def test_generate_box_existing_context_strips_and_skips_degenerate_boxes():
    """边界：注入文本按 strip 后下发；非 dict 框、纯空白文本框、只有卡没有
    段落的 tech_stack 框（paragraph 空）一律不注入。"""
    client = _client()
    env = _creation_env(
        creation_draft={
            "boxes": {
                "background": {
                    "text": "  带首尾空格的背景。  ",
                    "confirmed_at": "t1",
                },
                "junk": "不是 dict 的框",  # 异常：脏数据不致崩、不注入
                "tuning_process": {"text": "\t\n "},
                "tech_stack": {
                    "cards": [{"name": "Redis", "selected": True, "round": 0}],
                    "paragraph": "",
                },
            },
            "my_role": "",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 0,
        }
    )
    captured: Dict[str, Any] = {}

    async def fake_render(ctx, on_delta=None, on_stage=None):
        captured.update(ctx)
        return CreationBoxText(text="问题与对策。")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_problems",
            side_effect=fake_render,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/problems_solutions/generate"
        )

    assert response.status_code == 200, response.text
    assert captured["existing_context"] == {"background": "带首尾空格的背景。"}


# --- save ---


def test_save_text_box_persists_confirmed_at_and_readback():
    client = _client()
    env = _creation_env()
    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
    ):
        save_response = client.post(
            "/api/project-envs/project_env:c1/creation/background/save",
            json={"text": "确认后的背景。", "my_role": "我担任系统架构师。"},
        )
        get_response = client.get("/api/project-envs/project_env:c1/creation")

    assert save_response.status_code == 200, save_response.text
    assert save_response.json()["status"] == "creation_pending"
    assert get_response.status_code == 200
    draft = get_response.json()["creation_draft"]
    box = draft["boxes"]["background"]
    assert box["text"] == "确认后的背景。"
    assert box["confirmed_at"]
    assert draft["my_role"] == "我担任系统架构师。"


def test_save_my_role_ignored_for_non_background_boxes():
    client = _client()
    env = _creation_env()
    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tuning_process/save",
            json={"text": "调优叙述。", "my_role": "不该生效"},
        )
    assert response.status_code == 200
    assert (env.creation_draft or {})["my_role"] == ""


def test_save_guards():
    client = _client()

    def _post(env: ProjectEnv, payload: Dict[str, Any], stage: str = "background"):
        with (
            _get_env_patch(env),
            patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        ):
            return client.post(
                f"/api/project-envs/project_env:c1/creation/{stage}/save",
                json=payload,
            )

    assert _post(_creation_env(), {"text": "   "}).status_code == 422
    body = _post(_creation_env(), {"text": "x" * 8001}).json()["detail"]
    assert body["reason"] == "text_too_long"
    body = _post(
        _creation_env(), {"text": "x" * 5001}, stage="generic_paragraph"
    ).json()["detail"]
    assert body["reason"] == "text_too_long"  # generic 框 5000 上限
    assert _post(_creation_env(status="pending"), {"text": "ok"}).status_code == 409

    # tech_stack 框：无选中卡 / 段落空 / 段落超长
    body = _post(
        _creation_env(),
        {"cards": [{"name": "Redis", "selected": False}], "paragraph": "段落。"},
        stage="tech_stack",
    ).json()["detail"]
    assert body["reason"] == "no_selected"
    body = _post(
        _creation_env(),
        {"cards": [{"name": "Redis"}], "paragraph": "  "},
        stage="tech_stack",
    ).json()["detail"]
    assert body["reason"] == "empty_paragraph"
    body = _post(
        _creation_env(),
        {"cards": [{"name": "Redis"}], "paragraph": "x" * 8001},
        stage="tech_stack",
    ).json()["detail"]
    assert body["reason"] == "text_too_long"  # 描述段落上限对齐文本框 8000


def test_save_tech_stack_box_hardens_and_persists():
    client = _client()
    env = _creation_env()
    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/save",
            json={
                "cards": [
                    {
                        "name": "Redis",
                        "version": "7.0",
                        "kind": "cache",
                        "description": "缓存。",
                        "selected": True,
                        "round": 0,
                    },
                    {"name": "Redis"},  # 重名去重
                    {"name": "Key"},  # 禁入名
                ],
                "paragraph": "技术背景段落。",
                "prompt": "偏好多线程组件",
            },
        )
    assert response.status_code == 200, response.text
    box = (env.creation_draft or {})["boxes"]["tech_stack"]
    assert [card["name"] for card in box["cards"]] == ["Redis"]
    assert box["paragraph"] == "技术背景段落。"
    assert box["prompt"] == "偏好多线程组件"
    assert box["confirmed_at"]


# --- 用户补充提示词（prompt：generate/regenerate/paragraph 携带 + save 持久化） ---


def test_generate_box_prompt_reaches_render_ctx():
    client = _client()
    env = _creation_env()
    captured: Dict[str, Any] = {}

    async def fake_render(ctx, on_delta=None, on_stage=None):
        captured.update(ctx)
        return CreationBackground(text="背景。", my_role="架构师")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_background",
            side_effect=fake_render,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate",
            json={"prompt": "多写性能调优"},
        )

    assert response.status_code == 200, response.text
    assert captured["user_prompt"] == "多写性能调优"


def test_generate_box_accepts_missing_and_empty_body():
    """可选 body 兼容：无 body 与 {} 都走原路径（旧调用方不破）。"""
    client = _client()
    with (
        _get_env_patch(_creation_env()),
        patch(
            "api.routers.project_envs.render_creation_background",
            new_callable=AsyncMock,
            return_value=CreationBackground(text="背景。", my_role="架构师"),
        ) as render,
    ):
        no_body = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate"
        )
        empty_json = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate", json={}
        )

    assert no_body.status_code == 200, no_body.text
    assert empty_json.status_code == 200, empty_json.text
    assert render.await_count == 2


def test_generate_box_prompt_too_long_422_before_status_guard():
    """2001 字符 prompt → 422 prompt_too_long，且先于 409 状态守卫判定。"""
    client = _client()
    with (
        _get_env_patch(_creation_env(status="pending")),
        patch(
            "api.routers.project_envs.render_creation_background",
            new_callable=AsyncMock,
        ) as render,
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate",
            json={"prompt": "x" * 2001},
        )

    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "prompt_too_long"
    render.assert_not_awaited()


def test_regenerate_and_paragraph_prompt_too_long_422():
    """regenerate / paragraph 端点共用清洗：超长 prompt 422，渲染与落库均未触达
    （regenerate 的清洗先于 regen_rounds 计数落库）。"""
    client = _client()
    with (
        _get_env_patch(_regen_env()),
        patch(
            "api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock
        ) as save,
        patch(
            "api.routers.project_envs.render_creation_cards", new_callable=AsyncMock
        ) as render_cards,
    ):
        regen = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate",
            json={"mode": "more", "prompt": "x" * 2001},
        )
    assert regen.status_code == 422
    assert regen.json()["detail"]["reason"] == "prompt_too_long"
    render_cards.assert_not_awaited()
    save.assert_not_awaited()

    with (
        _get_env_patch(_creation_env()),
        patch(
            "api.routers.project_envs.render_creation_paragraph",
            new_callable=AsyncMock,
        ) as render_paragraph,
    ):
        paragraph = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/paragraph",
            json={"cards": [{"name": "Redis"}], "prompt": "p" * 2001},
        )
    assert paragraph.status_code == 422
    assert paragraph.json()["detail"]["reason"] == "prompt_too_long"
    render_paragraph.assert_not_awaited()


def test_regenerate_prompt_too_long_422_before_status_guard():
    """非 creation_pending 环境 + 超长 prompt → 422 prompt_too_long 先于 409
    （对齐 generate 的 fail-fast 契约：mode 校验 → prompt 清洗 → 状态守卫）。"""
    client = _client()
    with (
        _get_env_patch(_creation_env(status="pending")),
        patch(
            "api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock
        ) as save,
        patch(
            "api.routers.project_envs.render_creation_cards", new_callable=AsyncMock
        ) as render_cards,
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate",
            json={"mode": "more", "prompt": "x" * 2001},
        )

    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "prompt_too_long"
    render_cards.assert_not_awaited()
    save.assert_not_awaited()  # regen_rounds 计数落库也未触达


def test_paragraph_prompt_too_long_422_before_status_guard():
    """非 creation_pending 环境 + 超长 prompt → 422 prompt_too_long 先于 409。"""
    client = _client()
    with (
        _get_env_patch(_creation_env(status="pending")),
        patch(
            "api.routers.project_envs.render_creation_paragraph",
            new_callable=AsyncMock,
        ) as render_paragraph,
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/paragraph",
            json={"cards": [{"name": "Redis"}], "prompt": "p" * 2001},
        )

    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "prompt_too_long"
    render_paragraph.assert_not_awaited()


def test_generate_box_no_body_sets_empty_user_prompt_key():
    """无 body POST：request=None → prompt=None → ctx 仍恒置 user_prompt 空串键。"""
    client = _client()
    captured: Dict[str, Any] = {}

    async def fake_render(ctx, on_delta=None, on_stage=None):
        captured.update(ctx)
        return CreationBackground(text="背景。", my_role="架构师")

    with (
        _get_env_patch(_creation_env()),
        patch(
            "api.routers.project_envs.render_creation_background",
            side_effect=fake_render,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate"
        )

    assert response.status_code == 200, response.text
    assert captured["user_prompt"] == ""


def test_generate_box_blank_prompt_equivalent_to_absent():
    """空白 prompt 等价不传：ctx 恒置 user_prompt 键（空串）。"""
    client = _client()
    captured: Dict[str, Any] = {}

    async def fake_render(ctx, on_delta=None, on_stage=None):
        captured.update(ctx)
        return CreationBoxText(text="调优。")

    with (
        _get_env_patch(_creation_env()),
        patch(
            "api.routers.project_envs.render_creation_tuning",
            side_effect=fake_render,
        ),
    ):
        blank = client.post(
            "/api/project-envs/project_env:c1/creation/tuning_process/generate",
            json={"prompt": "   "},
        )
    assert blank.status_code == 200
    assert captured["user_prompt"] == ""


def test_regenerate_with_prompt_reaches_ctx():
    """有存量卡路径：regenerate 的 prompt 进渲染 ctx。"""
    client = _client()
    env = _regen_env()
    captured: Dict[str, Any] = {}

    async def fake_cards(ctx, existing_names, mode, on_delta=None, on_stage=None):
        captured.update(ctx)
        return CreationCardsDraft(
            cards=[
                CreationTechCard(name="Kafka", kind="framework", description="消息。")
            ]
        )

    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        patch("api.routers.project_envs.render_creation_cards", side_effect=fake_cards),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate",
            json={"mode": "more", "prompt": "偏好多线程组件"},
        )

    assert response.status_code == 200, response.text
    assert captured["user_prompt"] == "偏好多线程组件"


def test_paragraph_endpoint_with_prompt_reaches_ctx():
    client = _client()
    captured: Dict[str, Any] = {}

    async def fake_paragraph(ctx, cards, on_delta=None, on_stage=None):
        captured.update(ctx)
        return CreationBoxText(text="派生段落。")

    with (
        _get_env_patch(_creation_env()),
        patch(
            "api.routers.project_envs.render_creation_paragraph",
            side_effect=fake_paragraph,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/paragraph",
            json={
                "cards": [{"name": "Redis", "version": "7.0", "kind": "cache"}],
                "prompt": "强调版本演进",
            },
        )

    assert response.status_code == 200, response.text
    assert captured["user_prompt"] == "强调版本演进"


def test_generate_generic_box_with_prompt_passes_prompt_kwarg():
    client = _client()
    draft = {
        "boxes": {
            "background": {"text": "背景。", "confirmed_at": "t1"},
            "tech_stack": {
                "cards": [{"name": "Redis", "selected": True, "round": 0}],
                "paragraph": "技术段落。",
                "confirmed_at": "t2",
            },
            "tuning_process": {"text": "调优。", "confirmed_at": "t3"},
            "problems_solutions": {"text": "问题。", "confirmed_at": "t4"},
        },
        "my_role": "架构师",
        "input_source": {"kind": "keywords"},
        "regen_rounds": 0,
    }
    env = _creation_env(creation_draft=draft)
    captured: Dict[str, Any] = {}

    async def fake_bg(**kwargs):
        captured["bg"] = kwargs
        return "通用开头背景。"

    async def fake_cl(**kwargs):
        captured["cl"] = kwargs
        return "通用结尾反思。"

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_generic_background",
            side_effect=fake_bg,
        ),
        patch(
            "api.routers.project_envs.render_generic_closing",
            side_effect=fake_cl,
        ),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/generic_paragraph/generate",
            json={"prompt": "补充通用段落方向"},
        )

    assert response.status_code == 200, response.text
    assert captured["bg"]["prompt"] == "补充通用段落方向"
    assert captured["cl"]["prompt"] == "补充通用段落方向"


def test_generate_generic_box_target_background_and_closing():
    client = _client()
    draft = {
        "boxes": {
            "background": {"text": "背景。", "confirmed_at": "t1"},
            "tech_stack": {
                "cards": [{"name": "Redis", "selected": True, "round": 0}],
                "paragraph": "技术段落。",
                "confirmed_at": "t2",
            },
            "tuning_process": {"text": "调优。", "confirmed_at": "t3"},
            "problems_solutions": {"text": "问题。", "confirmed_at": "t4"},
        },
        "my_role": "架构师",
        "input_source": {"kind": "keywords"},
        "regen_rounds": 0,
    }
    env = _creation_env(creation_draft=draft)

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_generic_background",
            new_callable=AsyncMock,
            return_value="仅背景。",
        ) as mock_bg,
        patch(
            "api.routers.project_envs.render_generic_closing",
            new_callable=AsyncMock,
            return_value="仅结尾。",
        ) as mock_cl,
    ):
        res_bg = client.post(
            "/api/project-envs/project_env:c1/creation/generic_paragraph/generate",
            json={"target": "background"},
        )
        assert res_bg.status_code == 200
        assert res_bg.json()["generic_background"] == "仅背景。"
        assert res_bg.json()["generic_closing"] is None
        mock_bg.assert_awaited_once()
        mock_cl.assert_not_awaited()

        mock_bg.reset_mock()
        mock_cl.reset_mock()

        res_cl = client.post(
            "/api/project-envs/project_env:c1/creation/generic_paragraph/generate",
            json={"target": "closing"},
        )
        assert res_cl.status_code == 200
        assert res_cl.json()["generic_closing"] == "仅结尾。"
        assert res_cl.json()["generic_background"] is None
        mock_cl.assert_awaited_once()
        mock_bg.assert_not_awaited()


def test_save_text_box_prompt_persist_readback_and_clear():
    """save 持久化：带 prompt 回读相等；不带再存即清除（输入即真相）。"""
    client = _client()
    env = _creation_env()
    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
    ):
        first = client.post(
            "/api/project-envs/project_env:c1/creation/background/save",
            json={"text": "确认后的背景。", "prompt": "多写量化指标"},
        )
        assert first.status_code == 200, first.text
        get_response = client.get("/api/project-envs/project_env:c1/creation")
        box = get_response.json()["creation_draft"]["boxes"]["background"]
        assert box["prompt"] == "多写量化指标"

        second = client.post(
            "/api/project-envs/project_env:c1/creation/background/save",
            json={"text": "确认后的背景。"},
        )
        assert second.status_code == 200
        cleared = (env.creation_draft or {})["boxes"]["background"]
        assert "prompt" not in cleared

    with (
        _get_env_patch(_creation_env()),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
    ):
        too_long = client.post(
            "/api/project-envs/project_env:c1/creation/background/save",
            json={"text": "ok", "prompt": "p" * 2001},
        )
    assert too_long.status_code == 422
    assert too_long.json()["detail"]["reason"] == "prompt_too_long"


def test_save_tech_stack_box_prompt_too_long_422():
    client = _client()
    with (
        _get_env_patch(_creation_env()),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/save",
            json={
                "cards": [{"name": "Redis"}],
                "paragraph": "段落。",
                "prompt": "p" * 2001,
            },
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "prompt_too_long"


def test_save_tech_stack_box_prompt_cleared_when_absent():
    """tech 框清除路径（独立于文本框分支）：带 prompt 存档后不带再存 → 键消失。"""
    client = _client()
    env = _creation_env()
    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
    ):
        first = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/save",
            json={
                "cards": [{"name": "Redis", "selected": True}],
                "paragraph": "技术背景段落。",
                "prompt": "偏好多线程组件",
            },
        )
        assert first.status_code == 200, first.text
        assert (env.creation_draft or {})["boxes"]["tech_stack"]["prompt"] == (
            "偏好多线程组件"
        )

        second = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/save",
            json={
                "cards": [{"name": "Redis", "selected": True}],
                "paragraph": "技术背景段落。",
            },
        )
        assert second.status_code == 200, second.text

    box = (env.creation_draft or {})["boxes"]["tech_stack"]
    assert "prompt" not in box
    assert box["paragraph"] == "技术背景段落。"  # 其余字段照常保留


# --- finalize（收口） ---


def _finalizable_env(**overrides) -> ProjectEnv:
    overrides.setdefault(
        "creation_draft",
        {
            "boxes": {
                "background": {"text": "背景叙述。", "confirmed_at": "t1"},
                "tech_stack": {
                    "cards": [
                        {
                            "name": "Redis",
                            "version": "7.0",
                            "kind": "cache",
                            "description": "缓存。",
                            "selected": True,
                            "round": 0,
                        },
                        {
                            "name": "Kafka",
                            "version": None,
                            "kind": "framework",
                            "description": "消息。",
                            "selected": False,
                            "round": 1,
                        },
                    ],
                    "paragraph": "技术背景段落。",
                    "confirmed_at": "t2",
                    "prompt": "框内提示词",
                },
                "tuning_process": {"text": "调优叙述。", "confirmed_at": "t3"},
                "problems_solutions": {"text": "问题与方案。", "confirmed_at": "t4"},
                "generic_paragraph": {"text": "通用开头结尾。", "confirmed_at": "t5"},
            },
            "my_role": "草稿里的角色。",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 1,
        },
    )
    return _creation_env(**overrides)


def test_finalize_mock_channel_writes_draft_and_submits():
    client = _client()
    env = _finalizable_env()
    submitted: List[Any] = []

    async def _submit(*args, **kwargs):
        submitted.append(args)
        return "command:job1"

    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
    ):
        mock_submit.side_effect = _submit
        response = client.post(
            "/api/project-envs/project_env:c1/creation/finalize", json={}
        )

    assert response.status_code == 200, response.text
    assert response.json() == {"job_id": "command:job1"}
    assert submitted[0][1] == "verify_project_env"
    assert submitted[0][2]["mode"] == "mock"
    assert env.draft_content == {
        "background": "背景叙述。",
        "tech_background": "技术背景段落。",
        "tuning_process": "调优叙述。",
        "problems_solutions": "问题与方案。",
        "my_role": "草稿里的角色。",
    }
    assert env.generic_paragraph == "通用开头结尾。"
    # tech_cards 只收选中卡
    assert env.tech_cards is not None
    assert [card["name"] for card in env.tech_cards["items"]] == ["Redis"]
    assert env.tech_cards["generated_at"]
    assert env.status == "pending"
    assert env.pending_claims is None
    assert env.verified_snapshot is None
    # 中间态清理但 input_source 保留
    finalized_draft = env.creation_draft or {}
    assert env.creation_draft == {
        "input_source": {"kind": "keywords"},
        "finalized_at": finalized_draft.get("finalized_at"),
    }
    # 收口后 creation_draft 无 boxes：框内 prompt 无残留
    assert "boxes" not in finalized_draft


def test_finalize_real_channel_writes_main_fields():
    client = _client()
    env = _finalizable_env(source_type="real")
    submitted: List[Any] = []

    async def _submit(*args, **kwargs):
        submitted.append(args)
        return "command:job1"

    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
    ):
        mock_submit.side_effect = _submit
        response = client.post(
            "/api/project-envs/project_env:c1/creation/finalize",
            json={"my_role": "收口时覆盖的角色。"},
        )

    assert response.status_code == 200, response.text
    assert submitted[0][2]["mode"] == "material"
    assert env.background == "背景叙述。"
    assert env.tech_background == "技术背景段落。"
    assert env.tuning_process == "调优叙述。"
    assert env.problems_solutions == "问题与方案。"
    assert env.my_role == "收口时覆盖的角色。"  # body 优先
    assert env.draft_content is None


def test_finalize_incomplete_boxes_422_with_missing_list():
    client = _client()
    env = _finalizable_env(
        creation_draft={
            "boxes": {"background": {"text": "x", "confirmed_at": "t1"}},
            "my_role": "",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 0,
        }
    )
    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/finalize", json={}
        )

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["reason"] == "boxes_incomplete"
    assert detail["missing"] == [
        "tech_stack",
        "tuning_process",
        "problems_solutions",
        "generic_paragraph",
    ]
    mock_submit.assert_not_awaited()


def test_finalize_not_in_creation_409():
    client = _client()
    with _get_env_patch(_creation_env(status="verified")):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/finalize", json={}
        )
    assert response.status_code == 409
    assert response.json()["detail"]["reason"] == "not_in_creation"


# --- 入口：mock-generate flow=creation / POST /project-envs defer ---


def test_mock_generate_flow_creation_enters_creation_pending_without_job():
    client = _client()
    saved: List[ProjectEnv] = []

    async def capture_save(env):
        saved.append(env)

    with (
        patch(
            "api.routers.project_envs.ProjectEnv.save",
            autospec=True,
            side_effect=capture_save,
        ),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        response = client.post(
            "/api/project-envs/mock-generate",
            json={
                "keywords": ["微服务", "高并发"],
                "flow": "creation",
            },
        )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["job_id"] is None
    mock_submit.assert_not_awaited()
    env = saved[0]
    assert env.status == "creation_pending"
    assert env.creation_draft == {
        "boxes": {},
        "my_role": "",
        "input_source": {"kind": "keywords"},
        "regen_rounds": 0,
    }


def test_mock_generate_flow_creation_with_prd_seed_persists_seed():
    client = _client()
    saved: List[ProjectEnv] = []

    async def capture_save(env):
        saved.append(env)

    with (
        patch(
            "api.routers.project_envs.ProjectEnv.save",
            autospec=True,
            side_effect=capture_save,
        ),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        response = client.post(
            "/api/project-envs/mock-generate",
            json={
                "keywords": ["微服务", "高并发"],
                "flow": "creation",
                "prd_seed": {"background": "PRD 背景。"},
            },
        )

    assert response.status_code == 201
    mock_submit.assert_not_awaited()
    source = (saved[0].creation_draft or {})["input_source"]
    assert source["kind"] == "prd"
    assert source["prd_seed"] == {"background": "PRD 背景。"}


def test_mock_generate_prd_seed_with_creation_flow_allowed_but_materials_still_422():
    client = _client()
    with (
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
    ):
        materials_response = client.post(
            "/api/project-envs/mock-generate",
            json={
                "keywords": ["微服务", "高并发"],
                "flow": "materials",
                "prd_seed": {"background": "x"},
            },
        )
    assert materials_response.status_code == 422
    assert materials_response.json()["detail"]["reason"] == "invalid_combination"
    mock_submit.assert_not_awaited()


def test_create_project_env_defer_verification_enters_creation_flow():
    client = _client()
    saved: List[ProjectEnv] = []

    async def capture_save(env):
        saved.append(env)

    with (
        patch(
            "api.routers.project_envs.ProjectEnv.save",
            autospec=True,
            side_effect=capture_save,
        ),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        response = client.post(
            "/api/project-envs",
            json={
                "name": "手填真实项目",
                "period_start": "2025.01",
                "period_end": "2025.08",
                "source_type": "real",
                "background": "手填背景原文。",
                "tech_background": "手填技术原文。",
                "tuning_process": "手填调优原文。",
                "problems_solutions": "手填问题原文。",
                "defer_verification": True,
            },
        )

    assert response.status_code == 200, response.text
    mock_submit.assert_not_awaited()  # 无 active_job_id
    env = saved[0]
    assert env.status == "creation_pending"
    # 创造模式建行不写主字段：完整信息只由素材框收口写入（含 my_role，角色存 draft）
    assert env.background == ""
    assert env.my_role is None
    assert env.tech_background == ""
    assert env.tuning_process == ""
    assert env.problems_solutions == ""
    draft = env.creation_draft or {}
    assert draft["my_role"] == "系统架构师"  # 请求未带 my_role 的默认
    assert draft["input_source"]["kind"] == "real_text"
    assert draft["input_source"]["fields"]["background"] == "手填背景原文。"
    assert draft["input_source"]["fields"]["tuning_process"] == "手填调优原文。"
    # 填写页各段直接成为素材初稿（tech_stack 框除外，卡片+段落走生成）
    assert draft["boxes"]["background"] == {"text": "手填背景原文。"}
    assert draft["boxes"]["tuning_process"] == {"text": "手填调优原文。"}
    assert draft["boxes"]["problems_solutions"] == {"text": "手填问题原文。"}
    assert "tech_stack" not in draft["boxes"]


def test_create_project_env_defer_with_prd_imported_uses_prd_kind():
    client = _client()
    saved: List[ProjectEnv] = []

    async def capture_save(env):
        saved.append(env)

    with (
        patch(
            "api.routers.project_envs.ProjectEnv.save",
            autospec=True,
            side_effect=capture_save,
        ),
        patch("api.routers.project_envs.CommandService.submit_command_job"),
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        response = client.post(
            "/api/project-envs",
            json={
                "name": "PRD 真实项目",
                "period_start": "2025.01",
                "period_end": "2025.08",
                "source_type": "real",
                "background": "PRD 预览背景。",
                "prd_imported": True,
                "defer_verification": True,
            },
        )

    assert response.status_code == 200
    env = saved[0]
    assert env.background == ""  # 建行不写主字段，素材收口才落
    draft = env.creation_draft or {}
    assert draft["input_source"]["kind"] == "prd"
    assert draft["input_source"]["prd_seed"] == {"background": "PRD 预览背景。"}
    assert draft["boxes"]["background"] == {"text": "PRD 预览背景。"}
    assert (env.ai_assisted or {}).get("prd_import") is True


def test_create_defer_prd_imported_then_generate_passes_channel_guard():
    """回归：真实通道 + PRD 导入 + 生成素材——创建必须落 prd_seed，
    否则 generate 被 no_prd_seed 挡死（E2E 实测踩过）。"""
    client = _client()
    saved: List[ProjectEnv] = []

    async def capture_save(env):
        saved.append(env)

    with (
        patch(
            "api.routers.project_envs.ProjectEnv.save",
            autospec=True,
            side_effect=capture_save,
        ),
        patch("api.routers.project_envs.CommandService.submit_command_job"),
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        response = client.post(
            "/api/project-envs",
            json={
                "name": "PRD 真实项目",
                "period_start": "2025.01",
                "period_end": "2025.08",
                "source_type": "real",
                "background": "PRD 预览背景。",
                "tech_background": "PRD 预览技术。",
                "prd_imported": True,
                "defer_verification": True,
            },
        )
    assert response.status_code == 200
    env = saved[0]
    captured: Dict[str, Any] = {}

    async def fake_render(ctx, on_delta=None, on_stage=None):
        captured.update(ctx)
        return CreationBackground(text="按 PRD 改写的背景。", my_role="架构师")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_background",
            side_effect=fake_render,
        ),
    ):
        gen_response = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate"
        )

    assert gen_response.status_code == 200, gen_response.text
    assert captured["kind"] == "prd"
    assert captured["prd_seed"] == {
        "background": "PRD 预览背景。",
        "tech_background": "PRD 预览技术。",
    }


def test_create_defer_seeded_boxes_readback_and_direct_save_roundtrip():
    """defer 建行 → 种子化框直接走 save 确认：结构兼容素材流读写路径（闭环）。"""
    client = _client()
    saved: List[ProjectEnv] = []

    async def capture_save(env):
        saved.append(env)

    with (
        patch(
            "api.routers.project_envs.ProjectEnv.save",
            autospec=True,
            side_effect=capture_save,
        ),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        created = client.post(
            "/api/project-envs",
            json={
                "name": "手填真实项目",
                "period_start": "2025.01",
                "period_end": "2025.08",
                "source_type": "real",
                "background": "手填背景原文。",
                "tech_background": "手填技术原文。",
                "tuning_process": "手填调优原文。",
                "problems_solutions": "手填问题原文。",
                "generic_paragraph": "手填通用段落。",
                "defer_verification": True,
            },
        )

    assert created.status_code == 200, created.text
    mock_submit.assert_not_awaited()
    env = saved[0]
    seeded = (env.creation_draft or {})["boxes"]
    # 四个叙述框种子化；tech_background 只进 fields 不进 boxes
    assert set(seeded) == {
        "background",
        "tuning_process",
        "problems_solutions",
        "generic_paragraph",
    }

    # 断点续作读回：种子化框（未确认）原样返回
    with _get_env_patch(env):
        draft_response = client.get("/api/project-envs/project_env:c1/creation")
    assert draft_response.status_code == 200
    assert draft_response.json()["creation_draft"]["boxes"] == seeded

    # 四个种子化文本框直接 save 确认（不经 generate）：全部 200 + confirmed_at 写入
    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
    ):
        for stage in (
            "background",
            "tuning_process",
            "problems_solutions",
            "generic_paragraph",
        ):
            response = client.post(
                f"/api/project-envs/project_env:c1/creation/{stage}/save",
                json={"text": seeded[stage]["text"]},
            )
            assert response.status_code == 200, response.text
        readback = client.get("/api/project-envs/project_env:c1/creation")

    assert readback.status_code == 200
    boxes = readback.json()["creation_draft"]["boxes"]
    for stage in (
        "background",
        "tuning_process",
        "problems_solutions",
        "generic_paragraph",
    ):
        assert boxes[stage]["text"] == seeded[stage]["text"]
        assert boxes[stage]["confirmed_at"]
    # 收口前主字段仍留空（完整信息只由 finalize 写入）
    assert env.background == ""
    assert env.problems_solutions == ""
    assert env.generic_paragraph is None


def test_create_defer_blank_fields_do_not_seed_boxes():
    """纯空白字段不种子化对应框；带首尾空格的有值字段按 strip 后文本种子化。"""
    client = _client()
    saved: List[ProjectEnv] = []

    async def capture_save(env):
        saved.append(env)

    with (
        patch(
            "api.routers.project_envs.ProjectEnv.save",
            autospec=True,
            side_effect=capture_save,
        ),
        patch("api.routers.project_envs.CommandService.submit_command_job"),
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        response = client.post(
            "/api/project-envs",
            json={
                "name": "部分留空项目",
                "period_start": "2025.01",
                "period_end": "2025.08",
                "source_type": "real",
                "background": "   ",  # 纯空白 → 不种子化
                "tech_background": "手填技术原文。",  # 不种子化（走生成）
                "tuning_process": "\n\t  ",  # 纯空白 → 不种子化
                "problems_solutions": "  手填问题原文  ",  # strip 后种子化
                "defer_verification": True,
            },
        )

    assert response.status_code == 200, response.text
    env = saved[0]
    draft = env.creation_draft or {}
    # 只有 strip 后非空的字段成为素材初稿，且值是 strip 后文本
    assert draft["boxes"] == {"problems_solutions": {"text": "手填问题原文"}}
    assert env.background == ""
    assert env.problems_solutions == ""


def test_create_defer_generic_paragraph_seeds_box_main_field_stays_none():
    """generic_paragraph 种子化路径：进 boxes 素材框，建行不落主字段。"""
    client = _client()
    saved: List[ProjectEnv] = []

    async def capture_save(env):
        saved.append(env)

    with (
        patch(
            "api.routers.project_envs.ProjectEnv.save",
            autospec=True,
            side_effect=capture_save,
        ),
        patch("api.routers.project_envs.CommandService.submit_command_job"),
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        response = client.post(
            "/api/project-envs",
            json={
                "name": "带通用段落项目",
                "period_start": "2025.01",
                "period_end": "2025.08",
                "source_type": "real",
                "background": "手填背景原文。",
                "generic_paragraph": "  提前写好的通用段落。  ",
                "defer_verification": True,
            },
        )

    assert response.status_code == 200, response.text
    env = saved[0]
    assert env.generic_paragraph is None  # 主字段留空，收口才写
    draft = env.creation_draft or {}
    assert draft["boxes"]["generic_paragraph"] == {"text": "提前写好的通用段落。"}
    # 其余未填叙述字段不产生种子化框
    assert "tuning_process" not in draft["boxes"]
    assert "problems_solutions" not in draft["boxes"]


def _usage_dispatch_no_rows():
    async def _dispatch(query, params=None):
        if "FROM chat_session" in query:
            return []
        raise AssertionError(f"unexpected repo_query: {query[:100]}")

    return _dispatch


# --- 守卫：reverify / reverify-all / PUT / 素材流互斥 ---


def test_reverify_on_creation_pending_returns_409():
    client = _client()
    with (
        _get_env_patch(_creation_env()),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
    ):
        response = client.post("/api/project-envs/project_env:c1/reverify")

    assert response.status_code == 409
    assert response.json()["detail"]["reason"] == "creation_pending"
    mock_submit.assert_not_awaited()


def test_reverify_all_skips_creation_pending_envs():
    client = _client()
    envs = [
        _creation_env(id="project_env:c1", name="创造中"),
        _creation_env(
            id="project_env:c2",
            name="已验证",
            status="verified",
            creation_draft=None,
        ),
    ]

    async def fake_get_all(order_by=None):
        return envs

    submitted: List[Any] = []

    async def _submit(*args, **kwargs):
        submitted.append(args)
        return "command:job2"

    with (
        patch("api.routers.project_envs.ProjectEnv.get_all", side_effect=fake_get_all),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
        patch("api.routers.project_envs.CommandService.cancel_command_job"),
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        mock_submit.side_effect = _submit
        response = client.post("/api/project-envs/reverify-all")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["submitted"] == 1
    assert [skip["reason_code"] for skip in body["skipped"]] == ["creation_pending"]
    assert [skip["env_id"] for skip in body["skipped"]] == ["project_env:c1"]


def test_put_trigger_field_change_on_creation_pending_409():
    client = _client()
    env = _creation_env()
    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
    ):
        response = client.put(
            "/api/project-envs/project_env:c1",
            json={"keywords": ["新关键词"]},
        )

    assert response.status_code == 409
    assert response.json()["detail"]["reason"] == "creation_pending"
    mock_submit.assert_not_awaited()


def test_put_name_only_and_generic_paragraph_pass_on_creation_pending():
    client = _client()
    with (
        _get_env_patch(_creation_env()),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        name_response = client.put(
            "/api/project-envs/project_env:c1", json={"name": "新名字"}
        )

    assert name_response.status_code == 200, name_response.text
    assert name_response.json()["name"] == "新名字"

    with (
        _get_env_patch(_creation_env()),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        paragraph_response = client.put(
            "/api/project-envs/project_env:c1",
            json={"generic_paragraph": "提前写好的通用段落。"},
        )

    assert paragraph_response.status_code == 200, paragraph_response.text
    mock_submit.assert_not_awaited()


@pytest.mark.parametrize(
    "path",
    [
        "/regenerate",
        "/regenerate-from-prd",
        "/regenerate-tuning",
        "/materials/generate",
    ],
)
def test_destructive_verbs_reject_creation_pending(path: str):
    """reverify 之外的守卫家族：破坏性动词对 creation_pending 一律 409。"""
    client = _client()
    env = _creation_env(
        prd_content="PRD 原文。",
        tuning_process="调优原文。",
    )
    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
    ):
        response = client.post(f"/api/project-envs/project_env:c1{path}")

    assert response.status_code == 409
    assert response.json()["detail"]["reason"] == "creation_pending"
    mock_submit.assert_not_awaited()


def test_env_response_carries_tech_cards():
    client = _client()
    env = _creation_env(
        status="verified",
        tech_cards={"items": [{"name": "Redis"}], "generated_at": "t"},
    )
    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        response = client.get("/api/project-envs/project_env:c1")

    assert response.status_code == 200
    assert response.json()["tech_cards"] == {
        "items": [{"name": "Redis"}],
        "generated_at": "t",
    }


def test_put_tech_background_change_clears_tech_cards():
    """技术背景被整体改写时，结构化卡片与正文不再对应 → 随之失效。"""
    client = _client()
    env = _creation_env(
        status="verified",
        creation_draft=None,
        tech_background="旧技术栈叙述。",
        tech_cards={"items": [{"name": "Redis"}], "generated_at": "t"},
    )
    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        patch(
            "api.routers.project_envs.CommandService.submit_command_job"
        ) as mock_submit,
        patch("api.routers.project_envs.CommandService.cancel_command_job"),
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        mock_submit.return_value = "command:job1"
        response = client.put(
            "/api/project-envs/project_env:c1",
            json={"tech_background": "手改后的全新技术栈叙述。"},
        )

    assert response.status_code == 200, response.text
    assert env.tech_cards is None
    assert env.status == "pending"  # 触发字段变更照常进重验


def test_put_unrelated_change_keeps_tech_cards():
    client = _client()
    tech_cards = {"items": [{"name": "Redis"}], "generated_at": "t"}
    env = _creation_env(
        status="verified",
        creation_draft=None,
        tech_background="技术栈叙述。",
        tech_cards=tech_cards,
    )
    with (
        _get_env_patch(env),
        patch("api.routers.project_envs.ProjectEnv.save", new_callable=AsyncMock),
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        response = client.put(
            "/api/project-envs/project_env:c1",
            json={"generic_paragraph": "新通用段落。"},
        )

    assert response.status_code == 200, response.text
    assert env.tech_cards == tech_cards  # 非技术背景变更不失效卡片


def test_list_strips_prd_content_but_detail_keeps_it():
    """列表从不展示 PRD 正文（省负载）；详情返回全文供回看/重生成。"""
    client = _client()
    env = _creation_env(
        status="verified",
        creation_draft=None,
        prd_content="很长的 PRD 原文正文。",
        prd_filename="spec.docx",
    )

    async def fake_get_all(order_by=None):
        return [env]

    with (
        patch("api.routers.project_envs.ProjectEnv.get_all", side_effect=fake_get_all),
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        list_response = client.get("/api/project-envs")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.repo_query",
            side_effect=_usage_dispatch_no_rows(),
        ),
    ):
        detail_response = client.get("/api/project-envs/project_env:c1")

    assert list_response.status_code == 200, list_response.text
    row = list_response.json()[0]
    assert row["prd_content"] is None  # 列表行剥离正文
    assert row["prd_filename"] == "spec.docx"  # 文件名（轻量）保留

    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    assert detail["prd_content"] == "很长的 PRD 原文正文。"  # 详情返回全文


# --- build_creation_ctx（通道上下文装配） ---


def test_build_creation_ctx_assembles_channel_and_window():
    ctx = build_creation_ctx(
        name="TMS",
        keywords=["物流"],
        period_start="2025.01",
        period_end="2025.08",
        industry="   ",
        input_source={"kind": "keywords"},
    )
    assert ctx["kind"] == "keywords"
    assert ctx["industry"]  # 空白行业兜底默认
    assert ctx["keywords"] == ["物流"]
    assert {"now_month", "legal_start_earliest", "legal_end_latest"} <= set(ctx)
    assert "prd_seed" not in ctx and "fields" not in ctx

    prd_ctx = build_creation_ctx(
        name=None,
        keywords=[],
        period_start=None,
        period_end=None,
        industry="物流行业",
        input_source={"kind": "keywords", "prd_seed": {"background": "b"}},
    )
    assert prd_ctx["kind"] == "prd"  # 有种子即 prd 通道
    assert prd_ctx["prd_seed"] == {"background": "b"}


# --- 收口后走既有验证收敛路径（命令侧） ---


class _CreationCommandRecorder:
    """Minimal SQL router for verify_project_env_command（mock 通道全过）。"""

    def __init__(
        self, token: str = ENV_TOKEN, db_generic_paragraph: Optional[str] = None
    ):
        self.token = token
        self.db_generic_paragraph = db_generic_paragraph
        self.events: List[str] = []
        self.paragraph_updates: List[Dict[str, Any]] = []

    async def query(self, sql: str, params: Optional[Dict[str, Any]] = None):
        if "FROM ONLY" in sql:
            return [{"default_chat_model": "model:chat"}]
        if "SELECT verification_token FROM project_env" in sql:
            return [{"verification_token": self.token}]
        if "SELECT generic_paragraph" in sql:
            return [
                {
                    "generic_paragraph": self.db_generic_paragraph,
                    "generic_background": getattr(self, "db_generic_background", ""),
                    "generic_closing": getattr(self, "db_generic_closing", ""),
                }
            ]
        if "count() AS total FROM source" in sql:
            return [{"total": 5}]
        if "count() AS total FROM note" in sql:
            return [{"total": 2}]
        if "FROM project_env_verification" in sql and sql.startswith("SELECT"):
            return []
        if "status = 'aborted'" in sql:
            return []
        if "SET status = 'failed'" in sql:
            self.events.append("env_failed")
            return []
        if "verification_progress = $progress" in sql:
            return []
        if "SET generic_paragraph = $paragraph" in sql:
            self.paragraph_updates.append(params or {})
            self.events.append("paragraph_write")
            return []
        if "SET generic_background = $bg" in sql:
            self.events.append("paragraph_write")
            return []
        if "SET generic_paragraph = string::trim" in sql:
            return []
        if sql.startswith("UPDATE $run_id"):
            self.events.append("run_write")
            return []
        raise AssertionError(f"unexpected query: {sql[:120]}")

    async def create(self, table: str, data: Dict[str, Any]):
        self.events.append("run_create")
        return {"id": "project_env_verification:r1", **data}


async def _run_finalize_shape_verification(
    env: ProjectEnv, recorder: _CreationCommandRecorder
):
    from commands.project_env_commands import verify_project_env_command

    async def fake_get(env_id):
        return env

    async def fake_save(self_env):
        recorder.events.append("env_save")

    async def defaults_row(sql, params=None):
        if "FROM ONLY" in sql:
            return [{"default_chat_model": "model:chat"}]
        raise AssertionError(f"unexpected ai.models query: {sql[:100]}")

    async def lane_pass(
        lane, quote, field, context, budget=None, lane_model=None, mode="material"
    ):
        return {"verdict": "pass", "issues": []}

    paragraph_mock = AsyncMock(return_value="自动生成的通用段落。")
    bg_mock = AsyncMock(return_value="自动生成的通用背景。")
    cl_mock = AsyncMock(return_value="自动生成的通用结尾。")

    with (
        patch("commands.project_env_commands.ProjectEnv.get", side_effect=fake_get),
        patch("commands.project_env_commands.repo_query", side_effect=recorder.query),
        patch("open_notebook.ai.models.repo_query", side_effect=defaults_row),
        patch("commands.project_env_commands.repo_create", side_effect=recorder.create),
        patch.object(ProjectEnv, "save", autospec=True, side_effect=fake_save),
        patch(
            "open_notebook.ai.project_env_pipeline.verify_point_lane",
            side_effect=lane_pass,
        ),
        patch(
            "open_notebook.ai.project_env_pipeline.extract_claims_llm",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch(
            "open_notebook.ai.project_env_pipeline.render_generic_paragraph",
            paragraph_mock,
        ),
        patch(
            "open_notebook.ai.project_env_pipeline.render_generic_background",
            bg_mock,
        ),
        patch(
            "open_notebook.ai.project_env_pipeline.render_generic_closing",
            cl_mock,
        ),
        patch(
            "open_notebook.ai.project_env_pipeline.resolve_ga_anchor",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "open_notebook.ai.project_env_pipeline.render_mock",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "open_notebook.ai.project_env_pipeline.render_prd_draft",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "open_notebook.ai.project_env_pipeline.compress_draft",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "open_notebook.ai.project_env_pipeline.correct_point",
            new_callable=AsyncMock,
            return_value=None,
        ),
    ):
        result = await verify_project_env_command(
            VerifyProjectEnvInput(env_id=str(env.id), mode="mock", token=ENV_TOKEN)
        )
    return result, paragraph_mock


def _finalized_mock_env(**overrides) -> ProjectEnv:
    """finalize 之后的 env 形状：draft 含五框、generic_paragraph 已收口写入。"""
    return _creation_env(
        status="pending",
        source_type="mock",
        verification_token=ENV_TOKEN,
        draft_content={
            "background": "系统采用 Redis 7.0 作为缓存。",
            "tech_background": "技术栈采用 Spring Boot 3.2。",
            "tuning_process": "调优过程其一其二，复测显示延迟下降。",
            "problems_solutions": "两个关键问题与解决方案。",
            "my_role": "我担任系统架构师。",
        },
        generic_background="收口写入的通用背景。",
        generic_closing="收口写入的通用结尾。",
        generic_paragraph="收口写入的通用背景。\n\n收口写入的通用结尾。",
        creation_draft={"input_source": {"kind": "keywords"}, "finalized_at": "t"},
        tech_cards={
            "items": [
                {
                    "name": "Redis",
                    "version": "7.0",
                    "kind": "cache",
                    "description": "缓存。",
                    "selected": True,
                    "round": 0,
                }
            ],
            "generated_at": "t",
        },
        **overrides,
    )


@pytest.mark.asyncio
async def test_finalized_draft_converges_verified_and_promotes_box_content():
    env = _finalized_mock_env()
    recorder = _CreationCommandRecorder()

    result, paragraph_mock = await _run_finalize_shape_verification(env, recorder)

    assert result.status == "verified"
    assert env.status == "verified"
    # promote_draft：主字段 = 框内容
    assert env.background == "系统采用 Redis 7.0 作为缓存。"
    assert env.tech_background == "技术栈采用 Spring Boot 3.2。"
    assert env.tuning_process == "调优过程其一其二，复测显示延迟下降。"
    assert env.problems_solutions == "两个关键问题与解决方案。"
    assert env.my_role == "我担任系统架构师。"
    assert (env.verified_snapshot or {})[
        "background"
    ] == "系统采用 Redis 7.0 作为缓存。"


@pytest.mark.asyncio
async def test_converge_does_not_overwrite_finalized_generic_paragraph():
    """收口已写 generic_paragraph → 收敛跳过空字段自动生成。"""
    env = _finalized_mock_env()
    recorder = _CreationCommandRecorder()

    result, paragraph_mock = await _run_finalize_shape_verification(env, recorder)

    assert result.status == "verified"
    paragraph_mock.assert_not_awaited()
    assert recorder.paragraph_updates == []
    assert env.generic_background == "收口写入的通用背景。"
    assert env.generic_closing == "收口写入的通用结尾。"
    assert env.generic_paragraph == "收口写入的通用背景。\n\n收口写入的通用结尾。"
    # tech_cards 随收敛保存存活
    assert env.tech_cards is not None and env.tech_cards["items"]
