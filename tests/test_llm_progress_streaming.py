"""LLM 调用实时进度通用能力的后端测试。

覆盖三块：
1. 管线钩子（project_env_pipeline._invoke_text + render_* 透传）；
2. api/llm_progress 注册表（start/attach/回放/冲突/终态保留/淘汰/缓冲上界）；
3. 五个流端点（prd-parse/polish 无状态断连取消；creation 三端点注册表
   断连续跑 + 落库 + regen_rounds 成功才计数 + 守卫）。

测试隔离：注册表是模块级单例，autouse fixture 每测后 reset。
"""

import asyncio
import time
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from api.llm_progress import (
    EVENT_BUFFER_MAX,
    SUBSCRIBER_QUEUE_MAX,
    LlmTaskConflict,
    LlmTaskRegistry,
    ProgressTask,
)
from open_notebook.ai.project_env_pipeline import PrdParseDraft
from open_notebook.exceptions import ConfigurationError


@pytest.fixture(autouse=True)
def _reset_registry():
    from api.llm_progress import llm_task_registry

    yield
    llm_task_registry.reset()


def _client() -> TestClient:
    from api.main import app

    return TestClient(app)


def _parse_sse(body: str) -> List[Dict[str, Any]]:
    import json as _json

    events = []
    for line in body.split("\n"):
        if line.startswith("data: "):
            events.append(_json.loads(line[len("data: ") :]))
    return events


# --- 1. 管线钩子 ---


def _fake_stream_model(chunks: List[str]):
    async def astream(_prompt):
        for piece in chunks:
            yield SimpleNamespace(content=piece)

    return SimpleNamespace(astream=astream)


class _StubPrompter:
    instances: List["SimpleNamespace"] = []

    def __init__(self, prompt_template=None, parser=None):
        self.template = prompt_template

    def render(self, data=None):
        rendered = SimpleNamespace(template=self.template, data=data)
        _StubPrompter.instances.append(rendered)
        return f"PROMPT:{self.template}"


@pytest.mark.asyncio
async def test_invoke_text_streams_with_stage_and_delta_callbacks():
    """on_delta 路径：waiting（节流前）→ thinking（首空 chunk）→ generating
    （首个文本 delta），delta 顺序透传，返回拼接文本。"""
    import open_notebook.ai.project_env_pipeline as pipeline

    stream_model = _fake_stream_model(["", " Hel", "lo"])
    base = SimpleNamespace(
        astream=stream_model.astream,
        model_copy=lambda update: stream_model,
    )

    async def fake_provision(_prompt, *_a, **_k):
        return SimpleNamespace(langchain_model=base)

    stages: List[str] = []
    deltas: List[str] = []
    with (
        patch.object(pipeline, "Prompter", _StubPrompter),
        patch.object(pipeline, "provision_langchain_model_with_info", fake_provision),
    ):
        text = await pipeline._invoke_text(
            "project_env/polish",
            {"background": "原文"},
            None,
            on_delta=deltas.append,
            on_stage=stages.append,
        )

    assert text == "Hello"
    assert stages == ["waiting", "thinking", "generating"]
    assert deltas == [" Hel", "lo"]


@pytest.mark.asyncio
async def test_invoke_text_without_hooks_uses_ainvoke():
    import open_notebook.ai.project_env_pipeline as pipeline

    calls: Dict[str, int] = {"ainvoke": 0, "astream": 0}

    async def ainvoke(_prompt):
        calls["ainvoke"] += 1
        return SimpleNamespace(content="润色结果")

    async def astream(_prompt):
        calls["astream"] += 1
        yield SimpleNamespace(content="x")
        raise AssertionError("astream must not run without on_delta")

    model = SimpleNamespace(
        ainvoke=ainvoke,
        astream=astream,
        model_copy=lambda update: (_ for _ in ()).throw(AssertionError()),
    )

    async def fake_provision(_prompt, *_a, **_k):
        return SimpleNamespace(langchain_model=model)

    with (
        patch.object(pipeline, "Prompter", _StubPrompter),
        patch.object(pipeline, "provision_langchain_model_with_info", fake_provision),
    ):
        text = await pipeline._invoke_text("project_env/polish", {}, None)

    assert text == "润色结果"
    assert calls == {"ainvoke": 1, "astream": 0}


@pytest.mark.asyncio
async def test_invoke_text_empty_output_raises_value_error():
    import open_notebook.ai.project_env_pipeline as pipeline

    async def ainvoke(_prompt):
        return SimpleNamespace(content="   ")

    async def fake_provision(_prompt, *_a, **_k):
        return SimpleNamespace(langchain_model=SimpleNamespace(ainvoke=ainvoke))

    with (
        patch.object(pipeline, "Prompter", _StubPrompter),
        patch.object(pipeline, "provision_langchain_model_with_info", fake_provision),
    ):
        with pytest.raises(ValueError):
            await pipeline._invoke_text("project_env/polish", {}, None)


@pytest.mark.asyncio
async def test_invoke_text_configuration_error_propagates():
    import open_notebook.ai.project_env_pipeline as pipeline

    async def fake_provision(_prompt, *_a, **_k):
        raise ConfigurationError("no model")

    with (
        patch.object(pipeline, "Prompter", _StubPrompter),
        patch.object(pipeline, "provision_langchain_model_with_info", fake_provision),
    ):
        with pytest.raises(ConfigurationError):
            await pipeline._invoke_text("project_env/polish", {}, None)


@pytest.mark.asyncio
async def test_parse_prd_draft_forwards_hooks_to_invoke_json():
    import open_notebook.ai.project_env_pipeline as pipeline

    captured: Dict[str, Any] = {}

    async def fake_invoke(*_a, **kwargs):
        captured.update(kwargs)
        return PrdParseDraft(name="T")

    with patch.object(pipeline, "_invoke_json", fake_invoke):
        await pipeline.parse_prd_draft(
            "PRD", on_delta=lambda d: None, on_stage=lambda s: None
        )

    assert captured["on_delta"] is not None
    assert captured["on_stage"] is not None


# --- 2. 注册表单测 ---


@pytest.mark.asyncio
async def test_registry_start_attach_replay_and_terminal_retention():
    registry = LlmTaskRegistry()
    started = asyncio.Event()
    hold = asyncio.Event()

    async def body(entry: ProgressTask) -> None:
        entry.emit_stage("waiting")
        entry.emit_delta("片")
        started.set()
        await hold.wait()
        entry.emit_complete({"ok": True})

    entry = registry.start("k1", "generate", body)
    assert registry.running_action("k1") == "generate"
    assert registry.list_running("k1") == ["k1"]
    await started.wait()

    # 在途 attach：begin(replayed) + 缓冲回放
    queue = entry.subscribe()
    buffered = list(entry.events)
    begin_like = {
        "type": "begin",
        "action": "generate",
        "replayed": bool(buffered),
        "tokens_so_far": entry.tokens_so_far,
    }
    assert begin_like["replayed"] is True
    assert begin_like["tokens_so_far"] == 1
    assert [e["type"] for e in buffered] == ["stage", "delta"]
    entry.unsubscribe(queue)
    hold.set()
    assert entry.task is not None
    await entry.task

    # 终态 60s 保留期内 attach 仍可得；running 已空
    assert registry.running_action("k1") is None
    assert registry.list_running("k1") == []
    assert registry.attach("k1") is entry

    # 保留期外惰性淘汰
    entry.finished_at_ms = int(time.time() * 1000) - 61_000
    registry._evict()
    assert registry.attach("k1") is None


@pytest.mark.asyncio
async def test_registry_same_action_reuses_and_different_action_conflicts():
    registry = LlmTaskRegistry()
    hold = asyncio.Event()

    async def body(_entry: ProgressTask) -> None:
        await hold.wait()

    first = registry.start("k1", "generate", body)
    # 同 action：返回在途条目（不新建）
    assert registry.start("k1", "generate", body) is first
    # 异 action：冲突
    with pytest.raises(LlmTaskConflict):
        registry.start("k1", "paragraph", body)
    hold.set()
    assert first.task is not None
    await first.task


@pytest.mark.asyncio
async def test_registry_buffer_is_bounded():
    entry = ProgressTask(key="k", action="a")
    for i in range(EVENT_BUFFER_MAX + 5):
        entry.emit_delta(str(i))
    assert len(entry.events) == EVENT_BUFFER_MAX
    # 丢最旧：缓冲头部是第 5 条之后的事件
    assert entry.events[0]["content"] == "5"


@pytest.mark.asyncio
async def test_registry_subscriber_queue_drops_oldest_when_full():
    entry = ProgressTask(key="k", action="a")
    queue = entry.subscribe()
    for i in range(SUBSCRIBER_QUEUE_MAX + 10):
        entry.emit_delta(str(i))
    assert queue.qsize() == SUBSCRIBER_QUEUE_MAX
    dropped = queue.get_nowait()
    # 满后丢最旧：队首不再是第 0 条
    assert dropped["content"] == "10"


@pytest.mark.asyncio
async def test_registry_finish_sentinel_survives_full_subscriber_queue():
    """满订阅队列下 finish() 不抛 QueueFull：丢最旧腾位后哨兵仍可达，
    每个订阅者都能取到 None 正常收口（不残留永久 ping 的流）。"""
    entry = ProgressTask(key="k", action="a")
    queues = [entry.subscribe() for _ in range(2)]
    for i in range(SUBSCRIBER_QUEUE_MAX + 3):
        entry.emit_delta(str(i))
    assert all(queue.full() for queue in queues)

    entry.finish()
    assert entry.done

    for queue in queues:
        drained = []
        while True:
            try:
                drained.append(queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        assert drained[-1] is None


@pytest.mark.asyncio
async def test_registry_task_crash_emits_internal_error_and_finishes():
    registry = LlmTaskRegistry()

    async def body(_entry: ProgressTask) -> None:
        raise RuntimeError("boom")

    entry = registry.start("k", "generate", body)
    assert entry.task is not None
    await entry.task
    assert entry.done
    assert entry.events[-1]["type"] == "error"
    assert entry.events[-1]["reason"] == "internal_error"


# --- 3a. prd-parse 流 ---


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


def test_prd_parse_stream_pre_stream_422_family():
    """7 种输入 422 在流开始前以普通 JSON 报错（同同步端点）。"""
    client = _client()
    cases: List[Tuple[str, Dict[str, Any]]] = [
        ("missing_input", dict()),
        (
            "both_inputs",
            dict(
                data={"text": "PRD 文本"},
                files={"file": ("a.txt", b"PRD bytes", "text/plain")},
            ),
        ),
        ("text_too_long", dict(data={"text": "字" * 100_001})),
        (
            "unsupported_type",
            dict(files={"file": ("v.exe", b"MZ", "application/octet-stream")}),
        ),
        (
            "file_too_large",
            dict(
                files={
                    "file": (
                        "big.pdf",
                        b"\0" * (10 * 1024 * 1024 + 1),
                        "application/pdf",
                    )
                }
            ),
        ),
    ]
    for reason, kwargs in cases:
        with patch("api.routers.project_envs.parse_prd_draft") as parse:
            response = client.post("/api/project-envs/prd-parse/stream", **kwargs)
        assert response.status_code == 422, (reason, response.text)
        assert response.json()["detail"]["reason"] == reason
        parse.assert_not_awaited()


def test_prd_parse_stream_extraction_failures_pre_stream():
    client = _client()

    async def boom(file_path):
        import content_core as cc

        raise cc.ContentCoreError("bad file")

    with (
        patch(
            "api.routers.project_envs.extract_content",
            new_callable=AsyncMock,
            side_effect=boom,
        ),
        patch("api.routers.project_envs.parse_prd_draft") as parse,
    ):
        response = client.post(
            "/api/project-envs/prd-parse/stream",
            files={"file": ("a.txt", b"PRD bytes", "text/plain")},
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "extraction_failed"
    parse.assert_not_awaited()

    with (
        patch(
            "api.routers.project_envs.extract_content",
            new_callable=AsyncMock,
            return_value=SimpleNamespace(content="   "),
        ),
        patch("api.routers.project_envs.parse_prd_draft") as parse,
    ):
        response = client.post(
            "/api/project-envs/prd-parse/stream",
            files={"file": ("a.txt", b"PRD bytes", "text/plain")},
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "extraction_empty"
    parse.assert_not_awaited()


def test_prd_parse_stream_success_events_and_complete_shape():
    client = _client()

    async def fake_parse(
        prd_text, model_id=None, user_prompt=None, on_delta=None, on_stage=None
    ):
        if on_stage:
            on_stage("waiting")
            on_stage("thinking")
        if on_delta:
            on_delta('{"name":')
        if on_stage:
            on_stage("generating")
        if on_delta:
            on_delta(' "TMS"}')
        return _parsed()

    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        side_effect=fake_parse,
    ):
        with client.stream(
            "POST", "/api/project-envs/prd-parse/stream", data={"text": "PRD 原文"}
        ) as response:
            assert response.status_code == 200
            body = "".join(response.iter_text())

    events = _parse_sse(body)
    assert [e["type"] for e in events] == [
        "stage",
        "stage",
        "stage",
        "delta",
        "stage",
        "delta",
        "complete",
    ]
    assert [e["stage"] for e in events if e["type"] == "stage"] == [
        "preparing",
        "waiting",
        "thinking",
        "generating",
    ]
    result = events[-1]["result"]
    # complete.result 与同步端点响应同形
    assert result["draft"]["name"] == "物流 TMS 运输管理系统"
    assert result["prd_content"] == "PRD 原文"
    assert result["input_truncated"] is False
    assert "omitted" in result


def test_prd_parse_stream_model_errors():
    client = _client()

    async def timeout_parse(*_a, **_k):
        raise asyncio.TimeoutError()

    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        side_effect=timeout_parse,
    ):
        with client.stream(
            "POST", "/api/project-envs/prd-parse/stream", data={"text": "PRD"}
        ) as response:
            body = "".join(response.iter_text())
    events = _parse_sse(body)
    assert [e["type"] for e in events] == ["stage", "error"]
    assert events[-1]["reason"] == "model_timeout"

    async def unconfigured_parse(*_a, **_k):
        raise ConfigurationError("no model")

    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        side_effect=unconfigured_parse,
    ):
        with client.stream(
            "POST", "/api/project-envs/prd-parse/stream", data={"text": "PRD"}
        ) as response:
            body = "".join(response.iter_text())
    events = _parse_sse(body)
    assert events[-1]["reason"] == "model_not_configured"

    with patch(
        "api.routers.project_envs.parse_prd_draft",
        new_callable=AsyncMock,
        return_value=None,
    ):
        with client.stream(
            "POST", "/api/project-envs/prd-parse/stream", data={"text": "PRD"}
        ) as response:
            body = "".join(response.iter_text())
    events = _parse_sse(body)
    assert events[-1]["reason"] == "model_error"


# --- 3b. polish 流 ---


def test_polish_background_stream_success_and_empty_output():
    client = _client()
    request = {"background": "原始背景文本"}

    async def fake_polish(
        background, name=None, tech_background=None, on_delta=None, on_stage=None
    ):
        if on_stage:
            on_stage("waiting")
        if on_delta:
            on_delta("润色")
        return "润色后的背景"

    with patch(
        "api.routers.project_envs.render_polish",
        new_callable=AsyncMock,
        side_effect=fake_polish,
    ):
        with client.stream(
            "POST", "/api/project-envs/polish-background/stream", json=request
        ) as response:
            assert response.status_code == 200
            body = "".join(response.iter_text())

    events = _parse_sse(body)
    assert events[0] == {"type": "stage", "stage": "preparing"}
    assert {"type": "delta", "content": "润色"} in events
    assert events[-1] == {"type": "complete", "result": {"polished": "润色后的背景"}}

    async def empty_polish(*_a, **_k):
        raise ValueError("polish returned empty output")

    with patch(
        "api.routers.project_envs.render_polish",
        new_callable=AsyncMock,
        side_effect=empty_polish,
    ):
        with client.stream(
            "POST", "/api/project-envs/polish-background/stream", json=request
        ) as response:
            body = "".join(response.iter_text())
    events = _parse_sse(body)
    assert events[-1]["type"] == "error"
    assert events[-1]["reason"] == "model_error"


# --- 3c. creation 三端点（注册表：断连不取消、后台落库、守卫） ---

import contextlib

import anyio

from open_notebook.ai.project_env_pipeline import (
    CreationBackground,
    CreationBoxText,
    CreationCardsDraft,
    CreationTechCard,
)
from open_notebook.domain.project_env import ProjectEnv


@contextlib.contextmanager
def _portal_client():
    """共享事件循环的 TestClient（不走 lifespan/DB 迁移）：注册表任务跨请求
    存活，断连后续跑与轮询才能在同一 loop 里观察。"""
    client = _client()
    with anyio.from_thread.start_blocking_portal() as portal:
        client.portal = portal
        try:
            yield client
        finally:
            client.portal = None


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
    )
    data.update(overrides)
    return ProjectEnv(**data)


def _get_env_patch(env: ProjectEnv):
    return patch(
        "api.routers.project_envs.ProjectEnv.get",
        new_callable=AsyncMock,
        return_value=env,
    )


@pytest.mark.asyncio
async def test_task_event_stream_close_does_not_cancel_task():
    """断连契约的生成器级钉死：SSE 生成器被中途关闭（=客户端断开）只解除
    订阅，注册表持有的任务照常跑完并落终态。"""
    from api.llm_progress import task_event_stream

    registry = LlmTaskRegistry()
    release = asyncio.Event()

    async def body(entry: ProgressTask) -> None:
        entry.emit_stage("waiting")
        await release.wait()
        entry.emit_complete({"ok": True})

    entry = registry.start("k1", "generate", body)
    # 等首个事件进缓冲，确保生成器确实读到过内容再关闭
    for _ in range(100):
        if entry.events:
            break
        await asyncio.sleep(0)

    gen = task_event_stream(entry)
    first = await gen.__anext__()
    assert first.startswith("data: ")
    await gen.aclose()  # 客户端断开：Starlette 取消生成器等价于 aclose
    assert not entry.done  # 任务未被取消

    release.set()
    assert entry.task is not None
    await entry.task
    assert entry.done
    assert entry.events[-1]["type"] == "complete"


def _wait_not_running(client: TestClient, env_id: str) -> Dict[str, Any]:
    """轮询 GET creation 至 running_stages 清空（后台任务跑完落库）。"""
    body: Dict[str, Any] = {}
    for _ in range(200):
        body = client.get(f"/api/project-envs/{env_id}/creation").json()
        if not body.get("running_stages"):
            return body
        time.sleep(0.05)
    raise AssertionError(f"creation task still running: {body.get('running_stages')}")


def test_generate_stream_disconnect_continues_and_persists_unconfirmed():
    """断连不取消：客户端提前断流 → 任务后台跑完 → 落库为已生成未确认
    （无 confirmed_at），background 框另写 my_role。"""
    with _portal_client() as client:
        env = _creation_env()

        async def fake_render(ctx, on_delta=None, on_stage=None):
            if on_stage:
                on_stage("waiting")
            if on_delta:
                on_delta("生成的")
                on_delta("背景文本")
            return CreationBackground(text="生成的背景文本", my_role="系统架构师")

        with (
            _get_env_patch(env),
            patch(
                "api.routers.project_envs.render_creation_background",
                new_callable=AsyncMock,
                side_effect=fake_render,
            ),
            patch.object(ProjectEnv, "save", new_callable=AsyncMock) as mock_save,
        ):
            with client.stream(
                "POST",
                "/api/project-envs/project_env:c1/creation/background/generate/stream",
            ) as response:
                first_line = next(response.iter_lines())
            # first_line 之后立即断开（客户端取消观察，任务继续）
            assert first_line.startswith("data: ")
            body = _wait_not_running(client, "project_env:c1")

        assert body["running_stages"] == []
        assert env.creation_draft is not None
        box = env.creation_draft["boxes"]["background"]
        assert box["text"] == "生成的背景文本"
        assert "confirmed_at" not in box
        assert env.creation_draft["my_role"] == "系统架构师"
        assert mock_save.await_count >= 1


def test_generate_stream_success_complete_matches_sync_shape():
    """complete.result 与同步端点响应同形；事件序 begin→stage→delta→complete。"""
    client = _client()
    env = _creation_env()

    async def fake_render(ctx, on_delta=None, on_stage=None):
        if on_stage:
            on_stage("generating")
        if on_delta:
            on_delta("文本")
        return CreationBoxText(text="调优过程文本")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_tuning",
            new_callable=AsyncMock,
            side_effect=fake_render,
        ),
        patch.object(ProjectEnv, "save", new_callable=AsyncMock),
    ):
        with client.stream(
            "POST",
            "/api/project-envs/project_env:c1/creation/tuning_process/generate/stream",
        ) as response:
            assert response.status_code == 200
            body = "".join(response.iter_text())

    events = _parse_sse(body)
    assert events[0]["type"] == "begin"
    assert events[0]["action"] == "generate"
    assert [e["type"] for e in events] == [
        "begin",
        "stage",
        "stage",
        "delta",
        "complete",
    ]
    # complete.result=同步端点响应同形（响应模型全字段序列化，未用字段为 null）
    assert events[-1]["result"]["stage"] == "tuning_process"
    assert events[-1]["result"]["text"] == "调优过程文本"
    assert events[-1]["result"]["cards"] is None


def test_generate_stream_pre_stream_validations():
    """invalid_stage / prompt_too_long / not_in_creation 均在任务启动前。"""
    client = _client()
    env = _creation_env()

    with _get_env_patch(env):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/bogus/generate/stream"
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "invalid_stage"

    with _get_env_patch(env):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate/stream",
            json={"prompt": "x" * 2001},
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "prompt_too_long"

    with _get_env_patch(_creation_env(status="verified")):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate/stream"
        )
    assert response.status_code == 409
    assert response.json()["detail"]["reason"] == "not_in_creation"

    # attach_only 无在途任务 → 409 not_running
    with _get_env_patch(env):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/background/generate/stream",
            params={"attach_only": "true"},
        )
    assert response.status_code == 409
    assert response.json()["detail"]["reason"] == "not_running"


def _open_stream_in_thread(client: TestClient, method: str, url: str, **kwargs):
    """TestClient 的请求线程会阻塞到 ASGI app 结束——长任务（持流）必须在
    旁路线程打开，主线程才能观察到在途状态/发第二个请求。"""
    import threading

    result: Dict[str, Any] = {"body": "", "status": None}

    def _run() -> None:
        with client.stream(method, url, **kwargs) as response:
            result["status"] = response.status_code
            result["body"] = "".join(response.iter_text())

    thread = threading.Thread(target=_run)
    thread.start()
    return thread, result


def _wait_running(env_id: str, stage: str, timeout_s: float = 10.0) -> Any:
    from api.llm_progress import llm_task_registry

    key = f"creation:{env_id}:{stage}"
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if llm_task_registry.running_action(key):
            return llm_task_registry.attach(key)
        time.sleep(0.02)
    raise AssertionError(f"creation task for {stage} never started")


def _wait_subscribers(entry: Any, count: int, timeout_s: float = 10.0) -> None:
    """等 SSE 生成器们完成订阅再放行任务（否则回放流可能错过终帧竞态）。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if len(entry._subscribers) >= count:
            return
        time.sleep(0.02)
    raise AssertionError(f"only {len(entry._subscribers)} subscribers attached")


def test_generate_stream_same_action_resend_replays_and_conflict_409():
    with _portal_client() as client:
        env = _creation_env()
        release = asyncio.Event()

        async def fake_render(ctx, on_delta=None, on_stage=None):
            if on_stage:
                on_stage("waiting")
            if on_delta:
                on_delta("片")
            await release.wait()
            return CreationBoxText(text="文本")

        with (
            _get_env_patch(env),
            patch(
                "api.routers.project_envs.render_creation_tuning",
                new_callable=AsyncMock,
                side_effect=fake_render,
            ),
            patch.object(ProjectEnv, "save", new_callable=AsyncMock),
        ):
            base = "/api/project-envs/project_env:c1/creation/tuning_process/generate/stream"
            thread_a, body_a = _open_stream_in_thread(client, "POST", base)
            entry = _wait_running("project_env:c1", "tuning_process")
            # 任务在途：同 action 重发 = 回放（begin.replayed=True + 缓冲事件
            # + 实时到终帧），两个流都在任务结束后自然收口
            thread_b, body_b = _open_stream_in_thread(client, "POST", base)
            _wait_subscribers(entry, 2)
            body = client.get("/api/project-envs/project_env:c1/creation").json()
            assert body["running_stages"] == ["tuning_process"]

            client.portal.call(release.set)
            thread_a.join(timeout=10)
            thread_b.join(timeout=10)
            assert not thread_a.is_alive() and not thread_b.is_alive()
            _wait_not_running(client, "project_env:c1")

        events_a = _parse_sse(body_a["body"])
        events_b = _parse_sse(body_b["body"])
        # 首发/重发都恒以 begin 开头；replayed 只对"接的是已在途任务"为真
        # （首发流也可能因订阅竞态回放到缓冲，语义上等价）
        assert events_a[0]["type"] == "begin"
        assert events_b[0]["replayed"] is True
        # 回放流：begin 后先回放缓冲（stage+delta），再到 complete
        assert [e["type"] for e in events_b] == [
            "begin",
            "stage",
            "stage",
            "delta",
            "complete",
        ]
        assert events_b[-1]["result"]["text"] == "文本"


def test_tech_stack_stream_conflicting_action_409_and_sync_guards():
    with _portal_client() as client:
        env = _creation_env()
        release = asyncio.Event()

        async def fake_render(ctx, cards, on_delta=None, on_stage=None):
            await release.wait()
            return CreationBoxText(text="段落")

        with (
            _get_env_patch(env),
            patch(
                "api.routers.project_envs.render_creation_paragraph",
                new_callable=AsyncMock,
                side_effect=fake_render,
            ),
            patch.object(ProjectEnv, "save", new_callable=AsyncMock),
        ):
            base = (
                "/api/project-envs/project_env:c1/creation/tech_stack/paragraph/stream"
            )
            thread, _body = _open_stream_in_thread(
                client, "POST", base, json={"cards": [{"name": "Redis"}]}
            )
            entry = _wait_running("project_env:c1", "tech_stack")
            _wait_subscribers(entry, 1)
            # 在途（paragraph）：同步三端点 + save 409 守卫
            for url, payload in [
                (
                    "/api/project-envs/project_env:c1/creation/tech_stack/generate",
                    None,
                ),
                (
                    "/api/project-envs/project_env:c1/creation/tech_stack/regenerate",
                    {"mode": "more"},
                ),
                (
                    "/api/project-envs/project_env:c1/creation/tech_stack/paragraph",
                    {"cards": [{"name": "Redis"}]},
                ),
                (
                    "/api/project-envs/project_env:c1/creation/tech_stack/save",
                    {"cards": [{"name": "Redis"}], "paragraph": "段落"},
                ),
            ]:
                response = (
                    client.post(url, json=payload) if payload else client.post(url)
                )
                assert response.status_code == 409, (url, response.text)
                assert response.json()["detail"]["reason"] == "generation_in_progress"
            # finalize 任一框在途 → 409
            draft = env.creation_draft
            assert draft is not None
            draft["boxes"] = {
                stage: {"text": "t", "confirmed_at": "x"}
                for stage in (
                    "background",
                    "tuning_process",
                    "problems_solutions",
                    "generic_paragraph",
                )
            }
            draft["boxes"]["tech_stack"] = {
                "cards": [{"name": "Redis", "selected": True}],
                "paragraph": "段落",
                "confirmed_at": "x",
            }
            response = client.post(
                "/api/project-envs/project_env:c1/creation/finalize", json={}
            )
            assert response.status_code == 409
            assert response.json()["detail"]["reason"] == "generation_in_progress"

            # 异 action（generate）对流端点 → 409
            response = client.post(
                "/api/project-envs/project_env:c1/creation/tech_stack/generate/stream"
            )
            assert response.status_code == 409
            assert response.json()["detail"]["reason"] == "generation_in_progress"

            client.portal.call(release.set)
            thread.join(timeout=10)
            _wait_not_running(client, "project_env:c1")


def test_regenerate_stream_rounds_count_on_success_only():
    """失败不增 regen_rounds；成功 +1 且并入落库的同一次 save；重跑已确认框
    去掉 confirmed_at。"""
    with _portal_client() as client:
        env = _creation_env(
            creation_draft={
                "boxes": {
                    "tech_stack": {
                        "cards": [
                            {
                                "name": "Redis",
                                "version": None,
                                "kind": "cache",
                                "description": "缓存",
                                "selected": True,
                                "round": 0,
                            }
                        ],
                        "paragraph": "旧段落",
                        "confirmed_at": "2026-01-01T00:00:00",
                    }
                },
                "my_role": "",
                "input_source": {"kind": "keywords"},
                "regen_rounds": 0,
            }
        )

        async def failing_render(
            ctx, existing_names, mode, on_delta=None, on_stage=None
        ):
            raise asyncio.TimeoutError()

        base = "/api/project-envs/project_env:c1/creation/tech_stack/regenerate/stream"
        with (
            _get_env_patch(env),
            patch(
                "api.routers.project_envs.render_creation_cards",
                new_callable=AsyncMock,
                side_effect=failing_render,
            ),
            patch.object(ProjectEnv, "save", new_callable=AsyncMock),
        ):
            with client.stream("POST", base, json={"mode": "more"}) as response:
                body = "".join(response.iter_text())
        events = _parse_sse(body)
        assert events[-1]["type"] == "error"
        assert events[-1]["reason"] == "model_timeout"
        assert env.creation_draft is not None
        assert env.creation_draft["regen_rounds"] == 0
        assert env.creation_draft["boxes"]["tech_stack"]["confirmed_at"] == (
            "2026-01-01T00:00:00"
        )

        async def ok_cards(ctx, existing_names, mode, on_delta=None, on_stage=None):
            if on_stage:
                on_stage("generating")
            return CreationCardsDraft(
                cards=[CreationTechCard(name="Kafka", kind="queue", description="队列")]
            )

        async def ok_paragraph(ctx, cards, on_delta=None, on_stage=None):
            return CreationBoxText(text="换血后段落")

        with (
            _get_env_patch(env),
            patch(
                "api.routers.project_envs.render_creation_cards",
                new_callable=AsyncMock,
                side_effect=ok_cards,
            ),
            patch(
                "api.routers.project_envs.render_creation_paragraph",
                new_callable=AsyncMock,
                side_effect=ok_paragraph,
            ),
            patch.object(ProjectEnv, "save", new_callable=AsyncMock) as mock_save,
        ):
            with client.stream("POST", base, json={"mode": "polish"}) as response:
                body = "".join(response.iter_text())
        events = _parse_sse(body)
        complete = events[-1]
        assert complete["type"] == "complete"
        assert complete["result"]["rounds_used"] == 1
        assert env.creation_draft is not None
        assert env.creation_draft["regen_rounds"] == 1
        box = env.creation_draft["boxes"]["tech_stack"]
        # 重跑已确认框：去掉 confirmed_at；存量卡保留 + 新卡 round=新轮次
        assert "confirmed_at" not in box
        assert [card["name"] for card in box["cards"]] == ["Redis", "Kafka"]
        assert box["cards"][1]["round"] == 1
        assert box["paragraph"] == "换血后段落"
        assert mock_save.await_count >= 1


def test_paragraph_stream_persists_hardened_cards_and_paragraph():
    with _portal_client() as client:
        env = _creation_env()

        async def fake_paragraph(ctx, cards, on_delta=None, on_stage=None):
            if on_delta:
                on_delta("段")
            return CreationBoxText(text="派生段落")

        with (
            _get_env_patch(env),
            patch(
                "api.routers.project_envs.render_creation_paragraph",
                new_callable=AsyncMock,
                side_effect=fake_paragraph,
            ),
            patch.object(ProjectEnv, "save", new_callable=AsyncMock),
        ):
            with client.stream(
                "POST",
                "/api/project-envs/project_env:c1/creation/tech_stack/paragraph/stream",
                json={
                    "cards": [{"name": "Redis", "kind": "cache"}],
                    "prompt": "偏运维",
                },
            ) as response:
                body = "".join(response.iter_text())

        events = _parse_sse(body)
        assert events[-1]["result"] == {"paragraph": "派生段落"}
        _wait_not_running(client, "project_env:c1")
        assert env.creation_draft is not None
        box = env.creation_draft["boxes"]["tech_stack"]
        # cards=harden 后的请求卡（补齐 kind/description 等缺省键）
        assert box["cards"][0]["name"] == "Redis"
        assert box["cards"][0]["kind"] == "cache"
        assert box["paragraph"] == "派生段落"


def test_generate_stream_injects_existing_context_excluding_own_box():
    """SSE 孪生端点与同步 generate 同一注入契约：其余框已定文本进
    existing_context，当前框自身旧文本绝不回流。"""
    client = _client()
    env = _creation_env(
        creation_draft={
            "boxes": {
                "background": {
                    "text": "流式已定背景，立下平均响应 10ms 指标。",
                    "confirmed_at": "t1",
                },
                "tuning_process": {
                    "text": "当前调优框自身旧文本",
                    "confirmed_at": "t0",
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
        return CreationBoxText(text="新调优文本")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_tuning",
            new_callable=AsyncMock,
            side_effect=fake_render,
        ),
        patch.object(ProjectEnv, "save", new_callable=AsyncMock),
    ):
        with client.stream(
            "POST",
            "/api/project-envs/project_env:c1/creation/tuning_process/generate/stream",
        ) as response:
            assert response.status_code == 200
            body = "".join(response.iter_text())

    events = _parse_sse(body)
    assert events[-1]["type"] == "complete"  # 注入断言建立在成功跑完之上
    assert captured["existing_context"] == {
        "background": "流式已定背景，立下平均响应 10ms 指标。"
    }
    assert "当前调优框自身旧文本" not in captured["existing_context"].values()


def test_paragraph_stream_injects_existing_context_excluding_tech_stack():
    """段落派生的 SSE 孪生端点同样注入其余框文本；tech_stack 自身（存量
    卡+段落）排除——存量段落绝不回流。"""
    client = _client()
    env = _creation_env(
        creation_draft={
            "boxes": {
                "background": {"text": "流式已定背景。", "confirmed_at": "t1"},
                "tech_stack": {
                    "cards": [
                        {
                            "name": "Redis",
                            "version": None,
                            "kind": "cache",
                            "description": "缓存。",
                            "selected": True,
                            "round": 0,
                        }
                    ],
                    "paragraph": "存量技术段落。",
                    "confirmed_at": "t2",
                },
            },
            "my_role": "",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 0,
        }
    )
    captured: Dict[str, Any] = {}

    async def fake_paragraph(ctx, cards, on_delta=None, on_stage=None):
        captured.update(ctx)
        return CreationBoxText(text="派生段落")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_paragraph",
            new_callable=AsyncMock,
            side_effect=fake_paragraph,
        ),
        patch.object(ProjectEnv, "save", new_callable=AsyncMock),
    ):
        with client.stream(
            "POST",
            "/api/project-envs/project_env:c1/creation/tech_stack/paragraph/stream",
            json={"cards": [{"name": "Redis", "kind": "cache"}]},
        ) as response:
            assert response.status_code == 200
            body = "".join(response.iter_text())

    events = _parse_sse(body)
    assert events[-1]["type"] == "complete"
    assert captured["existing_context"] == {"background": "流式已定背景。"}
    assert "存量技术段落。" not in captured["existing_context"].values()


def test_generate_stream_over_confirmed_box_clears_confirmed_at_and_updates_text():
    """对已确认框（非 tech_stack）重跑：成功后 text 更新、confirmed_at 消失
    （box dict 重建），带 prompt 时随框落库。"""
    with _portal_client() as client:
        env = _creation_env(
            creation_draft={
                "boxes": {
                    "tuning_process": {
                        "text": "旧调优文本",
                        "confirmed_at": "2026-01-01T00:00:00",
                    }
                },
                "my_role": "",
                "input_source": {"kind": "keywords"},
                "regen_rounds": 0,
            }
        )

        async def fake_render(ctx, on_delta=None, on_stage=None):
            if on_delta:
                on_delta("新")
            return CreationBoxText(text="新调优文本")

        with (
            _get_env_patch(env),
            patch(
                "api.routers.project_envs.render_creation_tuning",
                new_callable=AsyncMock,
                side_effect=fake_render,
            ),
            patch.object(ProjectEnv, "save", new_callable=AsyncMock),
        ):
            with client.stream(
                "POST",
                "/api/project-envs/project_env:c1/creation/tuning_process/generate/stream",
                json={"prompt": "偏查询优化"},
            ) as response:
                assert response.status_code == 200
                body = "".join(response.iter_text())
            _wait_not_running(client, "project_env:c1")

        events = _parse_sse(body)
        assert events[-1]["type"] == "complete"
        assert env.creation_draft is not None
        box = env.creation_draft["boxes"]["tuning_process"]
        assert box["text"] == "新调优文本"
        assert "confirmed_at" not in box
        assert box["prompt"] == "偏查询优化"


def test_regenerate_stream_regen_rounds_exceeded_pre_stream_422():
    """轮次已达上限：regenerate/stream 在任务启动前以普通 JSON 报 422，
    不触达 LLM、不产生在途任务。"""
    client = _client()
    env = _creation_env(
        creation_draft={
            "boxes": {
                "tech_stack": {
                    "cards": [{"name": "Redis", "selected": True, "round": 0}],
                    "paragraph": "旧段落",
                    "confirmed_at": "2026-01-01T00:00:00",
                }
            },
            "my_role": "",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 5,
        }
    )

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_cards",
            new_callable=AsyncMock,
        ) as mock_cards,
    ):
        response = client.post(
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate/stream",
            json={"mode": "more"},
        )
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "regen_rounds_exceeded"
    mock_cards.assert_not_awaited()
    from api.llm_progress import llm_task_registry

    key = "creation:project_env:c1:tech_stack"
    assert llm_task_registry.running_action(key) is None
    assert llm_task_registry.attach(key) is None


def test_regenerate_stream_model_returns_none_keeps_rounds_and_box():
    """more 模式 LLM 返回 None：model_error，轮次不加、存量框原样保留。"""
    client = _client()
    env = _creation_env(
        creation_draft={
            "boxes": {
                "tech_stack": {
                    "cards": [{"name": "Redis", "selected": True, "round": 0}],
                    "paragraph": "旧段落",
                    "confirmed_at": "2026-01-01T00:00:00",
                }
            },
            "my_role": "",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 0,
        }
    )

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_cards",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch.object(ProjectEnv, "save", new_callable=AsyncMock) as mock_save,
    ):
        with client.stream(
            "POST",
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate/stream",
            json={"mode": "more"},
        ) as response:
            body = "".join(response.iter_text())

    events = _parse_sse(body)
    assert events[-1]["type"] == "error"
    assert events[-1]["reason"] == "model_error"
    assert env.creation_draft is not None
    assert env.creation_draft["regen_rounds"] == 0
    box = env.creation_draft["boxes"]["tech_stack"]
    assert box["confirmed_at"] == "2026-01-01T00:00:00"
    assert box["paragraph"] == "旧段落"
    mock_save.assert_not_awaited()


def test_regenerate_stream_polish_paragraph_failure_keeps_rounds_and_box():
    """polish 模式卡片成功、段落失败：整轮作废——轮次不加、框与段落原样
    保留（persist 未执行）。"""
    client = _client()
    env = _creation_env(
        creation_draft={
            "boxes": {
                "tech_stack": {
                    "cards": [{"name": "Redis", "selected": True, "round": 0}],
                    "paragraph": "旧段落",
                    "confirmed_at": "2026-01-01T00:00:00",
                }
            },
            "my_role": "",
            "input_source": {"kind": "keywords"},
            "regen_rounds": 0,
        }
    )

    async def ok_cards(ctx, existing_names, mode, on_delta=None, on_stage=None):
        return CreationCardsDraft(
            cards=[CreationTechCard(name="Kafka", kind="queue", description="队列")]
        )

    async def failing_paragraph(ctx, cards, on_delta=None, on_stage=None):
        raise asyncio.TimeoutError()

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_cards",
            new_callable=AsyncMock,
            side_effect=ok_cards,
        ),
        patch(
            "api.routers.project_envs.render_creation_paragraph",
            new_callable=AsyncMock,
            side_effect=failing_paragraph,
        ),
        patch.object(ProjectEnv, "save", new_callable=AsyncMock) as mock_save,
    ):
        with client.stream(
            "POST",
            "/api/project-envs/project_env:c1/creation/tech_stack/regenerate/stream",
            json={"mode": "polish"},
        ) as response:
            body = "".join(response.iter_text())

    events = _parse_sse(body)
    assert events[-1]["type"] == "error"
    assert events[-1]["reason"] == "model_timeout"
    assert env.creation_draft is not None
    assert env.creation_draft["regen_rounds"] == 0
    box = env.creation_draft["boxes"]["tech_stack"]
    assert box["confirmed_at"] == "2026-01-01T00:00:00"
    assert box["paragraph"] == "旧段落"
    assert [card["name"] for card in box["cards"]] == ["Redis"]
    mock_save.assert_not_awaited()


def test_save_during_persist_window_rejected_until_task_fully_landed():
    """竞态窗口：LLM 已返回、落库未完成（任务体重取 env 处阻塞）时用户
    save → 仍 409（守卫覆盖到任务完全落地）；落地后 save 放行并作为用户
    确认覆盖文本。顺带覆盖非 tech_stack 框（background）的 save 守卫。"""
    with _portal_client() as client:
        env = _creation_env()
        reached_persist = asyncio.Event()
        release_persist = asyncio.Event()
        gets = {"n": 0}

        async def fake_render(ctx, on_delta=None, on_stage=None):
            return CreationBackground(text="后台生成文本", my_role="系统架构师")

        async def counting_get(_env_id):
            gets["n"] += 1
            if gets["n"] == 2:  # 第 2 次 = 任务体 render 成功后的重取
                reached_persist.set()
                await release_persist.wait()
            return env

        with (
            patch("api.routers.project_envs.ProjectEnv.get", new=counting_get),
            patch(
                "api.routers.project_envs.render_creation_background",
                new_callable=AsyncMock,
                side_effect=fake_render,
            ),
            patch.object(ProjectEnv, "save", new_callable=AsyncMock),
        ):
            thread, _body = _open_stream_in_thread(
                client,
                "POST",
                "/api/project-envs/project_env:c1/creation/background/generate/stream",
                json={"prompt": "偏高并发"},
            )
            client.portal.call(reached_persist.wait)

            response = client.post(
                "/api/project-envs/project_env:c1/creation/background/save",
                json={"text": "用户抢先保存的文本"},
            )
            assert response.status_code == 409
            assert response.json()["detail"]["reason"] == "generation_in_progress"

            client.portal.call(release_persist.set)
            thread.join(timeout=10)
            assert not thread.is_alive()
            body = _wait_not_running(client, "project_env:c1")

        assert body["running_stages"] == []
        assert env.creation_draft is not None
        box = env.creation_draft["boxes"]["background"]
        assert box["text"] == "后台生成文本"
        assert "confirmed_at" not in box
        assert box["prompt"] == "偏高并发"

        with (
            patch(
                "api.routers.project_envs.ProjectEnv.get",
                new_callable=AsyncMock,
                return_value=env,
            ),
            patch.object(ProjectEnv, "save", new_callable=AsyncMock),
        ):
            response = client.post(
                "/api/project-envs/project_env:c1/creation/background/save",
                json={"text": "用户确认的文本"},
            )
        assert response.status_code == 200
        box = env.creation_draft["boxes"]["background"]
        assert box["text"] == "用户确认的文本"
        assert box["confirmed_at"]


def test_background_save_during_tech_stack_persist_window_keeps_both_writes():
    """整对象丢更新回归：tech_stack 任务 render 完成、persist 持锁前阻塞——
    此刻用户 save background 成功落库；任务 persist 随后在锁内重取 env 合并，
    background.confirmed_at 与 tech_stack 任务结果两者都存活。"""
    import api.routers.project_envs as project_envs

    with _portal_client() as client:
        env = _creation_env()
        entered_lock = asyncio.Event()
        release_lock = asyncio.Event()
        real_lock = project_envs._creation_env_lock
        hook_state = {"first_blocked": False}

        class _HookedLock:
            def __init__(self, inner: asyncio.Lock) -> None:
                self._inner = inner

            async def __aenter__(self) -> None:
                # 首个获取者（任务体 persist 段）阻塞在真锁之外：
                # 模拟"render 已完成、persist 未开始"的窗口
                if not hook_state["first_blocked"]:
                    hook_state["first_blocked"] = True
                    entered_lock.set()
                    await release_lock.wait()
                await self._inner.__aenter__()

            async def __aexit__(self, *exc: Any) -> None:
                await self._inner.__aexit__(*exc)

        def _hooked_lock(env_id: str) -> Any:
            return _HookedLock(real_lock(env_id))

        async def ok_cards(ctx, existing_names, mode, on_delta=None, on_stage=None):
            return CreationCardsDraft(
                cards=[CreationTechCard(name="Redis", kind="cache", description="缓存")]
            )

        async def ok_paragraph(ctx, cards, on_delta=None, on_stage=None):
            return CreationBoxText(text="任务生成的段落")

        async def _wait_entered() -> None:
            await asyncio.wait_for(entered_lock.wait(), timeout=10)

        with (
            _get_env_patch(env),
            patch(
                "api.routers.project_envs.render_creation_cards",
                new_callable=AsyncMock,
                side_effect=ok_cards,
            ),
            patch(
                "api.routers.project_envs.render_creation_paragraph",
                new_callable=AsyncMock,
                side_effect=ok_paragraph,
            ),
            patch.object(ProjectEnv, "save", new_callable=AsyncMock),
            patch.object(project_envs, "_creation_env_lock", _hooked_lock),
        ):
            thread, _body = _open_stream_in_thread(
                client,
                "POST",
                "/api/project-envs/project_env:c1/creation/tech_stack/generate/stream",
            )
            client.portal.call(_wait_entered)

            # 任务在途但持的是 tech_stack 槽位：background save 放行且成功
            response = client.post(
                "/api/project-envs/project_env:c1/creation/background/save",
                json={"text": "用户确认的背景"},
            )
            assert response.status_code == 200, response.text
            assert env.creation_draft is not None
            assert env.creation_draft["boxes"]["background"]["confirmed_at"]

            client.portal.call(release_lock.set)
            thread.join(timeout=10)
            assert not thread.is_alive()
            _wait_not_running(client, "project_env:c1")

        assert env.creation_draft is not None
        boxes = env.creation_draft["boxes"]
        assert boxes["background"]["text"] == "用户确认的背景"
        assert boxes["background"]["confirmed_at"]
        tech_box = boxes["tech_stack"]
        assert [card["name"] for card in tech_box["cards"]] == ["Redis"]
        assert tech_box["paragraph"] == "任务生成的段落"
        assert "confirmed_at" not in tech_box


def test_attach_only_after_completion_replays_terminal_result():
    """任务已结束（终态保留期内）：attach_only=true 不报 not_running，
    回放 begin(replayed)+缓冲既有 delta 到 complete——断线重连拿最终结果。"""
    with _portal_client() as client:
        env = _creation_env()

        async def fake_render(ctx, on_delta=None, on_stage=None):
            if on_delta:
                on_delta("结")
            return CreationBoxText(text="结果文本")

        base = (
            "/api/project-envs/project_env:c1/creation/tuning_process/generate/stream"
        )
        with (
            _get_env_patch(env),
            patch(
                "api.routers.project_envs.render_creation_tuning",
                new_callable=AsyncMock,
                side_effect=fake_render,
            ),
            patch.object(ProjectEnv, "save", new_callable=AsyncMock),
        ):
            with client.stream("POST", base) as response:
                assert response.status_code == 200
                "".join(response.iter_text())
            _wait_not_running(client, "project_env:c1")

            with client.stream("POST", base, params={"attach_only": "true"}) as replay:
                assert replay.status_code == 200
                replay_body = "".join(replay.iter_text())

        events = _parse_sse(replay_body)
        assert events[0]["type"] == "begin"
        assert events[0]["replayed"] is True
        assert {"type": "delta", "content": "结"} in events
        assert events[-1]["type"] == "complete"
        assert events[-1]["result"]["text"] == "结果文本"


def test_tech_stack_generate_stream_stage_fallback_across_serial_calls():
    """tech_stack 双串行调用（卡片→段落）：stage 序列容忍 generating→waiting
    回退（最新事件获胜是前端职责，这里钉死后端顺序）。"""
    client = _client()
    env = _creation_env()

    async def fake_cards(ctx, existing_names, mode, on_delta=None, on_stage=None):
        if on_stage:
            on_stage("waiting")
            on_stage("generating")
        if on_delta:
            on_delta('{"cards":')
        return CreationCardsDraft(
            cards=[CreationTechCard(name="Redis", kind="cache", description="缓存")]
        )

    async def fake_paragraph(ctx, cards, on_delta=None, on_stage=None):
        if on_stage:
            on_stage("waiting")
            on_stage("generating")
        if on_delta:
            on_delta("段落")
        return CreationBoxText(text="技术栈段落")

    with (
        _get_env_patch(env),
        patch(
            "api.routers.project_envs.render_creation_cards",
            new_callable=AsyncMock,
            side_effect=fake_cards,
        ),
        patch(
            "api.routers.project_envs.render_creation_paragraph",
            new_callable=AsyncMock,
            side_effect=fake_paragraph,
        ),
        patch.object(ProjectEnv, "save", new_callable=AsyncMock),
    ):
        with client.stream(
            "POST",
            "/api/project-envs/project_env:c1/creation/tech_stack/generate/stream",
        ) as response:
            body = "".join(response.iter_text())

    events = _parse_sse(body)
    stages = [e["stage"] for e in events if e["type"] == "stage"]
    assert stages == [
        "preparing",
        "waiting",
        "generating",
        "waiting",
        "generating",
    ]
    assert events[-1]["type"] == "complete"
    assert events[-1]["result"]["paragraph"] == "技术栈段落"
