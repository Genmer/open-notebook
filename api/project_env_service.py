"""Shared service for project environments: prompt injection gate and
session binding validation (软考项目环境).

Injection gate matrix (the ONLY source is env.verified_snapshot):
- verified                  -> snapshot text
- pending + old snapshot    -> snapshot text prefixed with a stale-version note
- pending, no snapshot      -> not injectable
- needs_review / failed     -> not injectable
- dangling id (env deleted) -> state "dangling" signal, not injectable
"""

import asyncio
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from fastapi import HTTPException
from loguru import logger

from open_notebook.ai.project_env_pipeline import (
    PRD_SEED_FIELDS,
    parse_prd_draft,
    render_tuning_rewrite,
)
from open_notebook.domain.project_env import TEXT_FIELDS, ProjectEnv
from open_notebook.domain.project_env_rules import MONTH_RE
from open_notebook.exceptions import NotFoundError

INJECTABLE_STATUS_NOTE = "（以下为最近一次通过验证的版本）"
PRD_INPUT_MAX_CHARS = 80_000
PRD_PARSE_TIMEOUT_SECONDS = 600


def apply_prd_content(
    env: ProjectEnv,
    prd_content: Optional[str] = None,
    prd_filename: Optional[str] = None,
) -> None:
    """Save PRD original content and filename on the environment if provided."""
    if prd_content is not None:
        env.prd_content = prd_content
    if prd_filename is not None:
        env.prd_filename = prd_filename


async def regenerate_project_env_from_prd(
    env: ProjectEnv,
    submit_verification_fn: Callable[..., Any],
    cancel_active_job_fn: Callable[..., Any],
) -> str:
    """Regenerate a project environment from its stored PRD original content.
    Re-parses the PRD, updates candidate fields/seed, and submits verification."""
    prd_text = str(env.prd_content or "").strip()
    if not prd_text:
        raise HTTPException(
            status_code=422,
            detail={"message": "无 PRD 原稿，无法重新生成", "reason": "no_prd_content"},
        )

    if len(prd_text) > PRD_INPUT_MAX_CHARS:
        prd_text = prd_text[:PRD_INPUT_MAX_CHARS]

    try:
        parsed = await asyncio.wait_for(
            parse_prd_draft(prd_text), timeout=PRD_PARSE_TIMEOUT_SECONDS
        )
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail={"reason": "model_timeout"})
    if parsed is None:
        raise HTTPException(status_code=502, detail={"reason": "model_error"})

    await cancel_active_job_fn(env)

    if env.source_type == "mock":
        keywords: List[str] = []
        for raw in parsed.keywords:
            value = str(raw).strip()
            if value and value not in keywords and len(keywords) < 8:
                keywords.append(value)
        if keywords:
            env.keywords = keywords
        if parsed.industry and parsed.industry.strip():
            env.industry = parsed.industry.strip()[:20]

        prd_seed: Dict[str, str] = {}
        for field in PRD_SEED_FIELDS:
            val = getattr(parsed, field, None)
            if val and str(val).strip():
                prd_seed[field] = str(val).strip()[:4000]

        env.status = "pending"
        env.pending_claims = None
        env.draft_content = None
        env.verified_snapshot = None
        env.materials_selection = None
        # PRD 重解析会整体重写技术背景：结构化卡片随之失效
        env.tech_cards = None
        for field in TEXT_FIELDS:
            setattr(env, field, "")

        ai_assisted = dict(env.ai_assisted or {})
        ai_assisted.update(
            prd_import=True,
            prd_regenerated_at=datetime.now(timezone.utc).isoformat(),
        )
        env.ai_assisted = ai_assisted
        await env.save()
        return await submit_verification_fn(env, "mock", prd_seed or None)
    else:
        if parsed.background and parsed.background.strip():
            env.background = parsed.background.strip()
        if parsed.tech_background and parsed.tech_background.strip():
            env.tech_background = parsed.tech_background.strip()
        if parsed.tuning_process and parsed.tuning_process.strip():
            env.tuning_process = parsed.tuning_process.strip()
        if parsed.problems_solutions and parsed.problems_solutions.strip():
            env.problems_solutions = parsed.problems_solutions.strip()
        if parsed.my_role and parsed.my_role.strip():
            env.my_role = parsed.my_role.strip()
        if parsed.industry and parsed.industry.strip():
            env.industry = parsed.industry.strip()[:20]

        keywords = []
        for raw in parsed.keywords:
            val = str(raw).strip()
            if val and val not in keywords and len(keywords) < 8:
                keywords.append(val)
        if keywords:
            env.keywords = keywords

        start = parsed.period_start.strip()
        end = parsed.period_end.strip()
        if start and MONTH_RE.match(start) and end and MONTH_RE.match(end):
            env.period_start = start
            env.period_end = end

        env.status = "pending"
        env.pending_claims = None
        env.draft_content = None
        env.verified_snapshot = None
        env.materials_selection = None
        # 同 mock 分支：PRD 重解析整体重写技术背景，卡片失效
        env.tech_cards = None

        ai_assisted = dict(env.ai_assisted or {})
        ai_assisted.update(
            prd_import=True,
            prd_regenerated_at=datetime.now(timezone.utc).isoformat(),
        )
        env.ai_assisted = ai_assisted
        await env.save()
        return await submit_verification_fn(env, "material")


async def regenerate_project_env_tuning(
    env: ProjectEnv,
    submit_verification_fn: Callable[..., Any],
    cancel_active_job_fn: Callable[..., Any],
) -> str:
    """Rewrite tuning_process into the fixed enumeration structure (facts and
    numbers preserved verbatim from the existing text), then re-verify. The
    self-heal path for envs without stored PRD content — PRD regen needs
    prd_content, this needs only the tuning text itself."""
    original = env.text_for("tuning_process")
    if not original.strip():
        raise HTTPException(
            status_code=422,
            detail={
                "message": "调优过程为空，无文本可重写",
                "reason": "no_tuning_text",
            },
        )

    try:
        rewritten = await asyncio.wait_for(
            render_tuning_rewrite(
                name=env.name or "",
                period_start=env.period_start,
                period_end=env.period_end,
                source_type=env.source_type or "real",
                original=original,
                candidate=env.candidate_fields(),
            ),
            timeout=PRD_PARSE_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail={"reason": "model_timeout"})
    except ValueError:
        raise HTTPException(status_code=502, detail={"reason": "model_error"})

    await cancel_active_job_fn(env)

    # apply_candidate_text writes into draft_content while a mock run holds the
    # candidate, so promote_draft() carries the rewrite back to the main field
    env.apply_candidate_text("tuning_process", rewritten)
    env.status = "pending"
    env.pending_claims = None
    env.verified_snapshot = None
    ai_assisted = dict(env.ai_assisted or {})
    ai_assisted.update(tuning_regenerated_at=datetime.now(timezone.utc).isoformat())
    env.ai_assisted = ai_assisted
    await env.save()
    mode = "mock" if env.source_type == "mock" else "material"
    return await submit_verification_fn(env, mode)


def _generic_paragraph_block(
    paragraph: Optional[str] = None,
    background: Optional[str] = None,
    closing: Optional[str] = None,
) -> str:
    """Live generic dual paragraph block: read from the env at injection time (not
    the snapshot), so edits reach chats without a re-verification."""
    bg = str(background or "").strip()
    cl = str(closing or "").strip()
    if bg or cl:
        parts = []
        if bg:
            parts.append(
                f"【考场通用背景（正文一开头）】（可直接套用并填补技术留空）：\n{bg}"
            )
        if cl:
            parts.append(
                f"【考场通用结尾（正文三结尾与反思）】（包含业务稳定运行成效、深度架构权衡折衷与真实反思不足）：\n{cl}"
            )
        return "\n\n".join(parts)
    text = str(paragraph or "").strip()
    if not text:
        return ""
    return f"通用段落（写作时直接套用，填空处按项目实情填充）：\n{text}"


async def render_project_env_context(env_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """Resolve a session's project_env reference into injectable prompt text.

    Returns {"text": str | None, "state": str}; text is None whenever the gate
    is closed. Never raises for missing/deleted envs (dangling signal)."""
    if not env_id:
        return None
    try:
        env = await ProjectEnv.get(env_id)
    except Exception as e:  # dangling ref degrades; chat must not break
        logger.warning(f"Project env {env_id} unavailable at injection time: {e}")
        return {"text": None, "state": "dangling"}

    if env.status == "verified" and env.verified_snapshot:
        text = "\n\n".join(
            part
            for part in (
                _render_snapshot(env.verified_snapshot),
                _generic_paragraph_block(
                    paragraph=env.generic_paragraph,
                    background=env.generic_background,
                    closing=env.generic_closing,
                ),
            )
            if part
        )
        return {"text": text, "state": "verified"}

    if env.status == "pending" and env.verified_snapshot:
        combined = "\n\n".join(
            part
            for part in (
                _render_snapshot(env.verified_snapshot),
                _generic_paragraph_block(
                    paragraph=env.generic_paragraph,
                    background=env.generic_background,
                    closing=env.generic_closing,
                ),
            )
            if part
        )
        return {
            "text": f"{INJECTABLE_STATUS_NOTE}\n{combined}",
            "state": "pending_stale",
        }

    return {"text": None, "state": env.status}


async def resolve_project_env_context(env_ref: Optional[str]) -> Optional[str]:
    """Convenience wrapper for the chat chains: injectable text or None."""
    if not env_ref:
        return None
    result = await render_project_env_context(env_ref)
    return result["text"] if result else None


def _render_snapshot(snapshot: Dict[str, Any]) -> str:
    source_type = snapshot.get("source_type", "")
    lines: list[str] = []
    labels = {
        "name": "项目名称",
        "period_start": "项目起始时间",
        "period_end": "项目结束时间",
        "background": "项目背景",
        "tech_background": "技术背景",
        "tuning_process": "调优过程",
        "problems_solutions": "问题与解决方案",
        "my_role": "本人角色",
        "scale": "项目规模",
    }
    for key, label in labels.items():
        value = snapshot.get(key)
        if isinstance(value, str) and value.strip():
            lines.append(f"{label}：{value.strip()}")
    if source_type:
        lines.append(
            f"素材来源：{'真实项目' if source_type == 'real' else 'AI 模拟项目'}"
        )
    frozen_at = snapshot.get("frozen_at")
    if frozen_at:
        lines.append(f"验证通过时间：{frozen_at}")
    return "\n".join(lines)


async def require_verified_project_env(env_id: str) -> ProjectEnv:
    """Session binding gate: only verified envs may be bound (decision ⑤)."""
    try:
        env = await ProjectEnv.get(env_id)
    except NotFoundError:
        raise HTTPException(
            status_code=422,
            detail={"message": f"Project env {env_id} not found", "env_status": None},
        )
    if env.status != "verified":
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Project env is not verified; only verified project "
                "environments can be bound to a session",
                "env_id": str(env.id),
                "env_status": env.status,
            },
        )
    return env
