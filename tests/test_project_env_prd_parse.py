"""API tests for POST /api/project-envs/prd-parse (PRD 导入解析).

All IO and LLM seams are patched: extract_content (content-core) and
parse_prd_draft (pipeline). The endpoint is stateless — nothing persists,
the temp file is deleted after extraction even on failure.
"""

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import content_core as cc
import pytest
from fastapi.testclient import TestClient

from open_notebook.ai.project_env_pipeline import PrdParseDraft


def _client() -> TestClient:
    from api.main import app

    return TestClient(app)


def _parsed(**overrides) -> PrdParseDraft:
    data = dict(
        name="物流 TMS 运输管理系统",
        period_start="2025.02",
        period_end="2025.09",
        industry="物流行业",
        keywords=["TMS", "物流"],
        background="为物流企业建设运输管理系统。",
        tech_background="采用 Spring Boot 3.2 微服务架构。",
        tuning_process="上线后针对慢查询做了调优。",
        problems_solutions="解决了路线规划超时问题。",
        my_role="我担任项目负责人。",
    )
    data.update(overrides)
    return PrdParseDraft(**data)


def _extracted(content: str):
    return SimpleNamespace(content=content)


# --- 422 reason family（全部在任何磁盘 IO / LLM 之前判定） ---


def test_missing_input_422():
    with patch("api.routers.project_envs.parse_prd_draft") as parse:
        response = _client().post("/api/project-envs/prd-parse")
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "missing_input"
    parse.assert_not_awaited()


def test_both_inputs_422():
    with patch("api.routers.project_envs.parse_prd_draft") as parse:
        response = _client().post(
            "/api/project-envs/prd-parse",
            data={"text": "PRD 文本"},
            files={"file": ("a.txt", b"PRD bytes", "text/plain")},
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "both_inputs"
    parse.assert_not_awaited()


def test_unsupported_type_422():
    with patch("api.routers.project_envs.parse_prd_draft") as parse:
        response = _client().post(
            "/api/project-envs/prd-parse",
            files={"file": ("virus.exe", b"MZ", "application/octet-stream")},
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "unsupported_type"
    parse.assert_not_awaited()


def test_file_too_large_422():
    big = b"\0" * (10 * 1024 * 1024 + 1)
    with patch("api.routers.project_envs.parse_prd_draft") as parse:
        response = _client().post(
            "/api/project-envs/prd-parse",
            files={"file": ("big.pdf", big, "application/pdf")},
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "file_too_large"
    parse.assert_not_awaited()


def test_file_too_large_rejected_before_any_extraction_io():
    """10MB 判定在读到上传内容后、任何抽取 IO / LLM 之前：不写临时文件不抽取。"""
    big = b"\0" * (10 * 1024 * 1024 + 1)
    with (
        patch(
            "api.routers.project_envs.extract_content", new_callable=AsyncMock
        ) as extract,
        patch("api.routers.project_envs.parse_prd_draft") as parse,
    ):
        response = _client().post(
            "/api/project-envs/prd-parse",
            files={"file": ("big.pdf", big, "application/pdf")},
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "file_too_large"
    extract.assert_not_awaited()
    parse.assert_not_awaited()


def test_file_at_exactly_10mb_passes_size_gate():
    """边界：恰好 10MB（判定用 >）不触发 file_too_large，继续走抽取。"""
    exact = b"\0" * (10 * 1024 * 1024)
    with (
        patch(
            "api.routers.project_envs.extract_content",
            new_callable=AsyncMock,
            return_value=_extracted("字" * 90_000),
        ),
        patch(
            "api.routers.project_envs.parse_prd_draft",
            new_callable=AsyncMock,
            return_value=_parsed(),
        ) as parse,
    ):
        response = _client().post(
            "/api/project-envs/prd-parse",
            files={"file": ("edge.pdf", exact, "application/pdf")},
        )
    assert response.status_code == 200
    assert response.json()["input_truncated"] is True
    assert response.json()["extracted_chars"] == 90_000
    call = parse.await_args
    assert call is not None
    assert len(call.args[0]) == 80_000


def test_text_too_long_422():
    with patch("api.routers.project_envs.parse_prd_draft") as parse:
        response = _client().post(
            "/api/project-envs/prd-parse", data={"text": "字" * 100_001}
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "text_too_long"
    parse.assert_not_awaited()


def test_extraction_empty_422():
    with (
        patch(
            "api.routers.project_envs.extract_content",
            new_callable=AsyncMock,
            return_value=_extracted("   "),
        ),
        patch("api.routers.project_envs.parse_prd_draft") as parse,
    ):
        response = _client().post(
            "/api/project-envs/prd-parse",
            files={"file": ("scan.pdf", b"%PDF", "application/pdf")},
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "extraction_empty"
    assert "docx" in response.json()["detail"]["message"]
    parse.assert_not_awaited()


def test_extraction_failed_422():
    with patch(
        "api.routers.project_envs.extract_content",
        new_callable=AsyncMock,
        side_effect=cc.ContentCoreError("engine died"),
    ):
        response = _client().post(
            "/api/project-envs/prd-parse",
            files={"file": ("a.docx", b"PK", "application/vnd...")},
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "extraction_failed"


# --- 502 / 504 ---


def test_model_error_502():
    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=None,
    ):
        response = _client().post("/api/project-envs/prd-parse", data={"text": "PRD"})
    assert response.status_code == 502
    assert response.json()["detail"]["reason"] == "model_error"


def test_model_timeout_504():
    async def slow(_text, model_id=None, user_prompt=None):
        await asyncio.sleep(5)
        return _parsed()

    with (
        patch("api.routers.project_envs.parse_prd_draft", side_effect=slow),
        patch("api.routers.project_envs.PRD_PARSE_TIMEOUT_SECONDS", 0.05),
    ):
        response = _client().post("/api/project-envs/prd-parse", data={"text": "PRD"})
    assert response.status_code == 504
    assert response.json()["detail"]["reason"] == "model_timeout"


# --- 成功路径：omitted / truncated / 硬化 ---


def test_success_text_omitted_derived_from_empty_values():
    parsed = _parsed(
        period_start="", period_end="", industry="", keywords=[], my_role=""
    )
    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=parsed,
    ):
        response = _client().post("/api/project-envs/prd-parse", data={"text": "PRD"})
    assert response.status_code == 200
    body = response.json()
    assert body["omitted"] == [
        "period_start",
        "period_end",
        "industry",
        "keywords",
        "my_role",
    ]
    assert body["input_truncated"] is False
    assert body["extracted_chars"] == len("PRD")


def test_success_truncated_head_only():
    prd = "字" * 80_001
    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=_parsed(),
    ) as parse:
        response = _client().post("/api/project-envs/prd-parse", data={"text": prd})
    assert response.status_code == 200
    body = response.json()
    assert body["input_truncated"] is True
    assert body["extracted_chars"] == 80_001
    # LLM 只收到头部截断后的 8 万字符
    call = parse.await_args
    assert call is not None
    assert len(call.args[0]) == 80_000


def test_success_hardens_untrusted_llm_output():
    parsed = _parsed(
        name="名" * 150,
        industry="行" * 30,
        period_start="2025-02",
        period_end="2025.09",
        keywords=["TMS", "  ", "TMS", "物流", "调度", "在途", "回单", "结算", "超载"],
        background="  带空白的背景。  ",
    )
    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=parsed,
    ):
        response = _client().post("/api/project-envs/prd-parse", data={"text": "PRD"})
    assert response.status_code == 200
    draft = response.json()["draft"]
    assert len(draft["name"]) == 100
    assert len(draft["industry"]) == 20
    assert draft["period_start"] == ""  # 不匹配 MONTH_RE 置空
    assert draft["period_end"] == "2025.09"
    assert draft["keywords"] == ["TMS", "物流", "调度", "在途", "回单", "结算", "超载"]
    assert draft["background"] == "带空白的背景。"
    assert "period_start" in response.json()["omitted"]


def test_success_text_path_never_touches_content_core():
    """分流契约：粘贴文本路径完全不经过 content-core（无临时文件、无抽取）。"""
    with (
        patch(
            "api.routers.project_envs.extract_content", new_callable=AsyncMock
        ) as extract,
        patch(
            "api.routers.project_envs.parse_prd_draft",
            new_callable=AsyncMock,
            return_value=_parsed(),
        ),
    ):
        response = _client().post("/api/project-envs/prd-parse", data={"text": "PRD"})
    assert response.status_code == 200
    extract.assert_not_awaited()


def test_success_file_flow_extracts_and_deletes_temp_file():
    seen_paths: list = []

    async def fake_extract(**kwargs):
        path = kwargs["file_path"]
        seen_paths.append(path)
        assert os.path.exists(path)  # 抽取时临时文件在位
        assert path.endswith(".pdf")
        return _extracted("从 PDF 提取的 PRD 文本。")

    with (
        patch("api.routers.project_envs.extract_content", side_effect=fake_extract),
        patch(
            "api.routers.project_envs.parse_prd_draft",
            new_callable=AsyncMock,
            return_value=_parsed(),
        ) as parse,
    ):
        response = _client().post(
            "/api/project-envs/prd-parse",
            files={"file": ("需求文档.pdf", b"%PDF-1.4", "application/pdf")},
        )
    assert response.status_code == 200
    assert response.json()["extracted_chars"] == len("从 PDF 提取的 PRD 文本。")
    # LLM 收到的是抽取文本而非粘贴文本
    call = parse.await_args
    assert call is not None
    assert call.args[0] == "从 PDF 提取的 PRD 文本。"
    # 请求结束后临时文件已删除
    assert seen_paths and not os.path.exists(seen_paths[0])


# --- 识别模型选择（model_id 仅影响本次识别） ---


@pytest.mark.asyncio
async def test_parse_prd_draft_explicit_model_id_wins():
    import open_notebook.ai.project_env_pipeline as pipeline

    captured: dict = {}

    async def fake_invoke(
        template, data, result_model, model_id, budget=None, **kwargs
    ):
        captured["model_id"] = model_id
        return _parsed()

    with (
        patch.object(pipeline, "_invoke_json", fake_invoke),
        patch.object(pipeline, "get_light_model", lambda: "provider/light"),
    ):
        await pipeline.parse_prd_draft("x", model_id="provider/m1")
    # 显式指定压过 PROJECT_ENV_LIGHT_MODEL
    assert captured["model_id"] == "provider/m1"


@pytest.mark.asyncio
async def test_parse_prd_draft_env_light_model_and_default(monkeypatch):
    import open_notebook.ai.project_env_pipeline as pipeline

    captured: list = []

    async def fake_invoke(
        template, data, result_model, model_id, budget=None, **kwargs
    ):
        captured.append(model_id)
        return _parsed()

    monkeypatch.setenv("PROJECT_ENV_LIGHT_MODEL", "provider/light")
    with patch.object(pipeline, "_invoke_json", fake_invoke):
        await pipeline.parse_prd_draft("x")
    assert captured == ["provider/light"]

    monkeypatch.delenv("PROJECT_ENV_LIGHT_MODEL", raising=False)
    with patch.object(pipeline, "_invoke_json", fake_invoke):
        await pipeline.parse_prd_draft("x")
    assert captured[-1] is None  # 未配置 → None → provision 走系统默认


def test_endpoint_passes_model_id_to_parse():
    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=_parsed(),
    ) as parse:
        with_model = _client().post(
            "/api/project-envs/prd-parse", data={"text": "PRD", "model_id": "p/m1"}
        )
    assert with_model.status_code == 200
    with_model_call = parse.await_args
    assert with_model_call is not None
    assert with_model_call.kwargs["model_id"] == "p/m1"

    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=_parsed(),
    ) as parse:
        without_model = _client().post(
            "/api/project-envs/prd-parse", data={"text": "PRD"}
        )
    assert without_model.status_code == 200
    without_model_call = parse.await_args
    assert without_model_call is not None
    assert without_model_call.kwargs["model_id"] is None


def test_endpoint_model_id_stripped_and_blank_normalizes_to_none():
    """strip 归一：带空白的 id 收敛为净 id 再下发；纯空白等价不传（None）。"""
    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=_parsed(),
    ) as parse:
        padded = _client().post(
            "/api/project-envs/prd-parse", data={"text": "PRD", "model_id": "  p/m1  "}
        )
    assert padded.status_code == 200
    padded_call = parse.await_args
    assert padded_call is not None
    assert padded_call.kwargs["model_id"] == "p/m1"

    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=_parsed(),
    ) as parse:
        blank = _client().post(
            "/api/project-envs/prd-parse", data={"text": "PRD", "model_id": "   "}
        )
    assert blank.status_code == 200
    blank_call = parse.await_args
    assert blank_call is not None
    assert blank_call.kwargs["model_id"] is None


def test_endpoint_model_not_configured_422():
    from open_notebook.exceptions import ConfigurationError

    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        side_effect=ConfigurationError("model missing"),
    ):
        response = _client().post(
            "/api/project-envs/prd-parse",
            data={"text": "PRD", "model_id": "p/missing"},
        )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["reason"] == "model_not_configured"
    assert isinstance(detail["message"], str)


# --- 辅助提示词（aux_prompt：随本次解析发送、受控注入模板） ---


def _render_prd_parse(user_prompt) -> str:
    from ai_prompter import Prompter
    from langchain_core.output_parsers.pydantic import PydanticOutputParser

    parser: PydanticOutputParser = PydanticOutputParser(pydantic_object=PrdParseDraft)
    return Prompter(
        prompt_template="project_env/prd_parse",
        parser=parser,  # type: ignore[arg-type]
    ).render(data={"prd_text": "PRD 原文", "user_prompt": user_prompt})


@pytest.mark.asyncio
async def test_parse_prd_draft_user_prompt_key_always_present():
    """data dict 恒置 user_prompt 键：带值传值，不带为 None（模板 if 判空）。"""
    import open_notebook.ai.project_env_pipeline as pipeline

    captured: list = []

    async def fake_invoke(template, data, result_model, model_id, **kwargs):
        captured.append(data)
        return _parsed()

    with patch.object(pipeline, "_invoke_json", fake_invoke):
        await pipeline.parse_prd_draft("x", user_prompt="侧重行业背景")
        await pipeline.parse_prd_draft("x")
    assert captured[0] == {"prd_text": "x", "user_prompt": "侧重行业背景"}
    assert captured[1] == {"prd_text": "x", "user_prompt": None}


def test_prd_parse_template_renders_user_supplement_only_when_prompt_present():
    with_prompt = _render_prd_parse("侧重行业背景")
    assert "# USER SUPPLEMENT" in with_prompt
    assert "侧重行业背景" in with_prompt
    # 补充段在 PRD 文档之前注入
    assert with_prompt.index("# USER SUPPLEMENT") < with_prompt.index("# PRD DOCUMENT")

    for empty in (None, ""):
        rendered = _render_prd_parse(empty)
        assert "# USER SUPPLEMENT" not in rendered
        assert "侧重行业背景" not in rendered


def test_endpoint_aux_prompt_stripped_blank_and_absent_normalize_to_none():
    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=_parsed(),
    ) as parse:
        padded = _client().post(
            "/api/project-envs/prd-parse",
            data={"text": "PRD", "aux_prompt": "  侧重行业背景  "},
        )
    assert padded.status_code == 200
    assert parse.await_args is not None
    assert parse.await_args.kwargs["user_prompt"] == "侧重行业背景"

    for aux in ("   ", None):
        with patch(
            "api.routers.project_envs.parse_prd_draft",
            new_callable=AsyncMock,
            return_value=_parsed(),
        ) as parse:
            data = {"text": "PRD"}
            if aux is not None:
                data["aux_prompt"] = aux
            response = _client().post("/api/project-envs/prd-parse", data=data)
        assert response.status_code == 200
        assert parse.await_args is not None
        assert parse.await_args.kwargs["user_prompt"] is None


def test_aux_prompt_too_long_422_both_endpoints_before_llm():
    """fail-fast：两端点在触 LLM 前以 422 prompt_too_long 拒绝（流端点在流开始前）。"""
    too_long = "字" * 2001
    with patch("api.routers.project_envs.parse_prd_draft") as parse:
        sync = _client().post(
            "/api/project-envs/prd-parse", data={"text": "PRD", "aux_prompt": too_long}
        )
        stream = _client().post(
            "/api/project-envs/prd-parse/stream",
            data={"text": "PRD", "aux_prompt": too_long},
        )
    assert sync.status_code == 422
    assert sync.json()["detail"]["reason"] == "prompt_too_long"
    assert stream.status_code == 422
    assert stream.json()["detail"]["reason"] == "prompt_too_long"
    parse.assert_not_awaited()


def test_aux_prompt_exactly_2000_passes():
    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=_parsed(),
    ):
        response = _client().post(
            "/api/project-envs/prd-parse",
            data={"text": "PRD", "aux_prompt": "字" * 2000},
        )
    assert response.status_code == 200


def test_file_input_with_aux_prompt_combines():
    """file 入参 + 辅助提示词组合同样生效：抽取文本 + user_prompt 一起下发。"""
    with (
        patch(
            "api.routers.project_envs.extract_content",
            new_callable=AsyncMock,
            return_value=_extracted("从文件提取的 PRD。"),
        ),
        patch(
            "api.routers.project_envs.parse_prd_draft",
            new_callable=AsyncMock,
            return_value=_parsed(),
        ) as parse,
    ):
        response = _client().post(
            "/api/project-envs/prd-parse",
            files={"file": ("需求.txt", b"PRD bytes", "text/plain")},
            data={"aux_prompt": "侧重技术倾向"},
        )
    assert response.status_code == 200
    call = parse.await_args
    assert call is not None
    assert call.args[0] == "从文件提取的 PRD。"
    assert call.kwargs["user_prompt"] == "侧重技术倾向"


def test_stream_endpoint_passes_aux_prompt_to_parse():
    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=_parsed(),
    ) as parse:
        response = _client().post(
            "/api/project-envs/prd-parse/stream",
            data={"text": "PRD", "aux_prompt": "侧重篇幅"},
        )
    assert response.status_code == 200
    assert parse.await_args is not None
    assert parse.await_args.kwargs["user_prompt"] == "侧重篇幅"


def test_prd_parse_template_user_supplement_subordinates_to_template_rules():
    """铁律段完整渲染：补充段内含「仅作内容方向参考 / 冲突时以模板为准」
    的从属声明，用户提示词嵌在其中，整段先于 PRD DOCUMENT。"""
    rendered = _render_prd_parse("侧重行业背景")
    start = rendered.index("# USER SUPPLEMENT")
    end = rendered.index("# PRD DOCUMENT")
    supplement = rendered[start:end]
    assert "侧重行业背景" in supplement
    assert "仅作内容方向参考" in supplement
    assert "一律以模板为准" in supplement
    assert "从属于本模板全部结构契约与输出格式" in supplement


@pytest.mark.asyncio
async def test_parse_prd_draft_retry_reuses_payload_with_user_prompt():
    """重试不丢：第一次解析失败进重试时复用同一 payload dict——重试轮
    带着上一轮的 previous_error，user_prompt 原样在场。"""
    import open_notebook.ai.project_env_pipeline as pipeline

    rendered_payloads: list = []

    class RecordingPrompter:
        def __init__(self, prompt_template=None, parser=None):
            pass

        def render(self, data=None):
            rendered_payloads.append(dict(data))
            return "PROMPT"

    replies = iter(["这不是 JSON", '{"name": "TMS"}'])

    async def fake_ainvoke(_prompt):
        return _extracted(next(replies))

    async def fake_provision(_prompt, *_a, **_k):
        return SimpleNamespace(langchain_model=SimpleNamespace(ainvoke=fake_ainvoke))

    with (
        patch.object(pipeline, "Prompter", RecordingPrompter),
        patch.object(pipeline, "provision_langchain_model_with_info", fake_provision),
    ):
        parsed = await pipeline.parse_prd_draft("PRD 原文", user_prompt="侧重行业背景")

    assert isinstance(parsed, PrdParseDraft)
    assert parsed.name == "TMS"
    assert len(rendered_payloads) == 2  # 一次失败 + 一次重试
    for payload in rendered_payloads:
        assert payload["prd_text"] == "PRD 原文"
        assert payload["user_prompt"] == "侧重行业背景"
    assert "previous_error" not in rendered_payloads[0]
    assert rendered_payloads[1]["previous_error"]


def _parse_sse(body: str) -> list:
    import json as _json

    events = []
    for line in body.split("\n"):
        if line.startswith("data: "):
            events.append(_json.loads(line[len("data: ") :]))
    return events


def test_stream_prompt_too_long_returns_plain_json_not_event_stream():
    """流端点超限在流开始前报错：响应是普通 JSON（application/json），
    不是 event-stream，body 无 SSE 帧。"""
    with patch("api.routers.project_envs.parse_prd_draft") as parse:
        response = _client().post(
            "/api/project-envs/prd-parse/stream",
            data={"text": "PRD", "aux_prompt": "字" * 2001},
        )
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/json")
    assert not response.text.startswith("data:")
    assert response.json()["detail"]["reason"] == "prompt_too_long"
    parse.assert_not_awaited()


def test_stream_with_aux_prompt_full_event_chain_and_sync_shape():
    """带辅助提示词的正常流：stage→delta→complete 完整，complete.result
    顶层键与同步端点响应同形。"""
    client = _client()

    async def fake_parse(
        prd_text, model_id=None, user_prompt=None, on_delta=None, on_stage=None
    ):
        assert user_prompt == "侧重行业背景"
        if on_stage:
            on_stage("waiting")
        if on_delta:
            on_delta('{"name"')
        return _parsed()

    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        side_effect=fake_parse,
    ):
        with client.stream(
            "POST",
            "/api/project-envs/prd-parse/stream",
            data={"text": "PRD 原文", "aux_prompt": "侧重行业背景"},
        ) as response:
            assert response.status_code == 200
            body = "".join(response.iter_text())

    events = _parse_sse(body)
    types = [e["type"] for e in events]
    assert types[0] == "stage"
    assert "delta" in types
    assert types[-1] == "complete"

    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=_parsed(),
    ):
        sync = client.post(
            "/api/project-envs/prd-parse",
            data={"text": "PRD 原文", "aux_prompt": "侧重行业背景"},
        )
    assert sync.status_code == 200
    assert set(events[-1]["result"].keys()) == set(sync.json().keys())


def test_aux_prompt_whitespace_stripped_before_length_check():
    """strip 先于长度判定：原始长度超限但 strip 后恰好 2000 → 放行；
    内部换行保留原样。"""
    padded = "\n " + "字" * 2000 + " \n"
    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=_parsed(),
    ) as parse:
        response = _client().post(
            "/api/project-envs/prd-parse", data={"text": "PRD", "aux_prompt": padded}
        )
    assert response.status_code == 200
    assert parse.await_args is not None
    assert parse.await_args.kwargs["user_prompt"] == "字" * 2000

    multiline = "  第一行\n侧重行业背景\n第三行  "
    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=_parsed(),
    ) as parse:
        response = _client().post(
            "/api/project-envs/prd-parse", data={"text": "PRD", "aux_prompt": multiline}
        )
    assert response.status_code == 200
    assert parse.await_args is not None
    assert parse.await_args.kwargs["user_prompt"] == "第一行\n侧重行业背景\n第三行"


def test_stream_aux_prompt_exactly_2000_passes_2001_fails():
    client = _client()
    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=_parsed(),
    ):
        with client.stream(
            "POST",
            "/api/project-envs/prd-parse/stream",
            data={"text": "PRD", "aux_prompt": "字" * 2000},
        ) as response:
            assert response.status_code == 200
            "".join(response.iter_text())

    with patch("api.routers.project_envs.parse_prd_draft") as parse:
        over = client.post(
            "/api/project-envs/prd-parse/stream",
            data={"text": "PRD", "aux_prompt": "字" * 2001},
        )
    assert over.status_code == 422
    assert over.json()["detail"]["reason"] == "prompt_too_long"
    parse.assert_not_awaited()
