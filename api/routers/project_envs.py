"""Project environment CRUD + AI endpoints (软考项目环境).

Deletion is hard: the env row and its verification detail rows go together;
sessions keep the dangling id and degrade at injection time (same posture as
agent deletion, PDR-004). Every create and every trigger-field edit submits
the async verification job (decision ⑥).
"""

import asyncio
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Coroutine, Dict, List, Optional, TypeVar
from uuid import uuid4

import content_core as cc
from content_core import extract_content
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from loguru import logger

from api.command_service import CommandService
from api.llm_progress import (
    KEEPALIVE_SECONDS,
    SSE_PING,
    llm_task_registry,
    sse_data,
    sse_response,
    task_event_stream,
)
from api.models import (
    CreationBoxSaveRequest,
    CreationCardsRegenerateRequest,
    CreationCardsRegenerateResponse,
    CreationFinalizeRequest,
    CreationGenerateRequest,
    CreationGenerateResponse,
    CreationParagraphRequest,
    CreationParagraphResponse,
    CreationStatusResponse,
    FixedPartsResponse,
    GenericBackgroundResponse,
    GenericClosingResponse,
    GenericDualResponse,
    GenericParagraphResponse,
    MaterialsStatusResponse,
    MaterialsSubmitRequest,
    MockGenerateRequest,
    MockGenerateResponse,
    PolishBackgroundRequest,
    PolishBackgroundResponse,
    PrdParseDraft,
    PrdParseResponse,
    ProjectEnvCreate,
    ProjectEnvResponse,
    ProjectEnvUpdate,
    ReverifyAllResponse,
    ReverifyResponse,
    RewriteClaimRequest,
    RewriteClaimResponse,
    SkippedEnv,
    SuggestClaimRewriteResponse,
    VerificationStatusResponse,
)
from api.project_env_service import (
    apply_prd_content,
    regenerate_project_env_from_prd,
    regenerate_project_env_tuning,
)
from open_notebook.ai.project_env_pipeline import (
    PRD_SEED_FIELDS,
    _find_verbatim,
    _harden_cards,
    build_creation_ctx,
    parse_prd_draft,
    prescreen_point_anchors,
    render_creation_background,
    render_creation_cards,
    render_creation_paragraph,
    render_creation_problems,
    render_creation_tuning,
    render_fixed_parts,
    render_generic_background,
    render_generic_closing,
    render_generic_paragraph,
    render_polish,
    suggest_rewrite,
    verify_point_lane,
)
from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.project_env import (
    CREATION_STAGES,
    DEFAULT_INDUSTRY,
    TEXT_FIELDS,
    VERIFICATION_TRIGGER_FIELDS,
    ProjectEnv,
)
from open_notebook.domain.project_env_rules import (
    MONTH_RE,
    SOURCE_TYPES,
    complete_period,
    validate_period,
)
from open_notebook.exceptions import (
    ConfigurationError,
    ConflictError,
    InvalidInputError,
    NotFoundError,
    OpenNotebookError,
)

router = APIRouter()

REVERIFY_GUARD = timedelta(minutes=15)
FINAL_POINT_STATES = {"passed", "dismissed", "rewritten", "exempt"}
RUNNING_MATERIALS_MESSAGE = (
    "A materials generation run is already in progress for this project env"
)
RUNNING_VERIFICATION_MESSAGE = (
    "A verification run is already in progress for this project env"
)

# PRD 导入（prd-parse）上限：粘贴文本 10 万字符、文件 10MB、送入 LLM 前
# 头部截断 8 万字符
PRD_TEXT_MAX_CHARS = 100_000
PRD_INPUT_MAX_CHARS = 80_000
PRD_FILE_MAX_BYTES = 10 * 1024 * 1024
PRD_ALLOWED_EXTENSIONS = {".txt", ".md", ".pdf", ".docx"}
# 出长 JSON 的解析实测要 3 分钟以上，600 是下限，别改小
PRD_PARSE_TIMEOUT_SECONDS = 600

# 创造模式（生成素材流）：逐框 LLM 生成同 prd-parse 的 600s 下限；
# 文本框长度上限（generic 框收口后即通用段落，随 5000 上限）
CREATION_GENERATE_TIMEOUT_SECONDS = 600
CREATION_TEXT_MAX_CHARS = 8000
CREATION_GENERIC_MAX_CHARS = 5000
CREATION_REGEN_MAX_ROUNDS = 5
# 保存/派生段落路径只做卫生过滤不截断用户组合，上限防滥用
CREATION_CARDS_SAVE_MAX = 32
# 用户补充提示词上限（generate/regenerate/paragraph/save 四端点共用）
CREATION_PROMPT_MAX_CHARS = 2000
# real_text 通道：素材框生成所依据的用户手填原文字段
CREATION_STAGE_SOURCE_FIELDS = {
    "background": "background",
    "tech_stack": "tech_background",
    "tuning_process": "tuning_process",
    "problems_solutions": "problems_solutions",
}


def _time_warnings(env: ProjectEnv) -> List[Dict[str, Any]]:
    if not (env.period_start and env.period_end):
        return []
    result = validate_period(env.period_start, env.period_end, env.source_type)
    return [v for v in result["violations"] if v.get("severity") == "warn"]


def _env_response(env: ProjectEnv, usage: Dict[str, int]) -> ProjectEnvResponse:
    env_id = str(env.id) if env.id else ""
    return ProjectEnvResponse(
        id=env_id,
        name=env.name,
        background=env.background,
        period_start=env.period_start,
        period_end=env.period_end,
        source_type=env.source_type,
        keywords=env.keywords,
        industry=env.industry,
        # creation_pending 才带（详情续作引导数已确认框；列表卡片也走同一
        # 响应，弹窗 env 直接取自列表数据）；其他状态恒空
        creation_draft=(
            env.creation_draft or None if env.status == "creation_pending" else None
        ),
        tech_background=env.tech_background,
        tuning_process=env.tuning_process,
        problems_solutions=env.problems_solutions,
        my_role=env.my_role,
        scale=env.scale,
        generic_paragraph=env.generic_paragraph,
        generic_background=env.generic_background,
        generic_closing=env.generic_closing,
        prd_content=env.prd_content,
        prd_filename=env.prd_filename,
        draft_content=env.draft_content or None,
        tech_cards=env.tech_cards or None,
        status=env.status,
        ai_assisted=env.ai_assisted,
        time_adjusted=env.time_adjusted,
        time_warnings=_time_warnings(env),
        pending_claims_count=len(env.pending_claims or []),
        session_ref_count=usage.get(env_id, 0),
        verification_progress=env.verification_progress,
        has_snapshot=bool(env.verified_snapshot),
        active_job_id=env.active_job_id,
        created=str(env.created or ""),
        updated=str(env.updated or ""),
    )


async def _session_usage_by_project_env() -> Dict[str, int]:
    rows = await repo_query(
        "SELECT project_env, count() AS total FROM chat_session "
        "WHERE project_env != NONE GROUP BY project_env"
    )
    return {str(row.get("project_env")): int(row.get("total", 0)) for row in rows}


async def _get_env_or_404(env_id: str) -> ProjectEnv:
    try:
        return await ProjectEnv.get(env_id)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Project env not found")


async def _submit_verification(
    env: ProjectEnv, mode: str, prd_seed: Optional[Dict[str, str]] = None
) -> str:
    """Fencing token first, then the job; active_job_id recorded for cancel
    and status joins. prd_seed 只在新调用点（PRD 导入 mock 通道）传入，
    其余调用点零改动；无 seed 时 payload 不带该键。"""
    token = str(uuid4())
    env.verification_token = token
    await env.save()
    payload: Dict[str, Any] = {"env_id": str(env.id), "mode": mode, "token": token}
    if prd_seed:
        payload["prd_seed"] = prd_seed
    job_id = await CommandService.submit_command_job(
        "open_notebook",
        "verify_project_env",
        payload,
    )
    env.active_job_id = job_id
    await env.save()
    return job_id


async def _submit_materials_job(env: ProjectEnv) -> str:
    """Same fencing pattern as _submit_verification for the candidate job."""
    token = str(uuid4())
    env.verification_token = token
    await env.save()
    job_id = await CommandService.submit_command_job(
        "open_notebook",
        "generate_project_env_materials",
        {"env_id": str(env.id), "token": token},
    )
    env.active_job_id = job_id
    await env.save()
    return job_id


async def _cancel_active_job(env: ProjectEnv) -> None:
    if not env.active_job_id:
        return
    try:
        await CommandService.cancel_command_job(env.active_job_id)
    except Exception as e:
        logger.warning(
            f"Could not cancel stale verification job {env.active_job_id}: {e}"
        )


def _check_source_type(source_type: Optional[str]) -> None:
    if source_type and source_type not in SOURCE_TYPES:
        raise HTTPException(
            status_code=400, detail=f"source_type must be one of {SOURCE_TYPES}"
        )


def _reject_period(start: Optional[str], end: Optional[str], source_type: str) -> None:
    """R1 -> 400; R2/R3 blocking (mock) -> 422; real warnings pass through."""
    result = validate_period(start, end, source_type)
    r1 = [v for v in result["violations"] if v["rule"] == "R1"]
    if r1:
        raise HTTPException(status_code=400, detail={"violations": r1})
    blocking = [v for v in result["violations"] if v["severity"] == "block"]
    if blocking:
        raise HTTPException(status_code=422, detail={"violations": blocking})


@router.get("/project-envs", response_model=List[ProjectEnvResponse])
async def get_project_envs(view: str = Query("manage")):
    """view=manage: all statuses (default); view=selectable: verified plus
    needs_review for the session-binding picker, pending/filtered hidden."""
    try:
        envs = await ProjectEnv.get_all(order_by="updated desc")
        if view == "selectable":
            envs = [env for env in envs if env.status in ("verified", "needs_review")]
        usage = await _session_usage_by_project_env()
        rows = [_env_response(env, usage) for env in envs]
        # 列表从不展示 PRD 正文，剥离省负载；详情端点共用 _env_response 返回全文
        # draft_content 只对已验证行剥离：草稿抄回主字段仅发生在转已验证分支，
        # 待复核/mock 环境的正文可能只存在草稿里，剥了弹窗就空了
        for row in rows:
            row.prd_content = None
            if row.status == "verified":
                row.draft_content = None
        return rows
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching project envs: {e}")
        raise HTTPException(status_code=500, detail=f"Error fetching project envs: {e}")


@router.post("/project-envs", response_model=ProjectEnvResponse)
async def create_project_env(env_data: ProjectEnvCreate):
    try:
        _check_source_type(env_data.source_type)
        _reject_period(env_data.period_start, env_data.period_end, env_data.source_type)
        defer = env_data.defer_verification
        # 创造模式：完整信息只由素材框收口（finalize）写入，建行时叙述字段留空；
        # 填写页各段作为素材初稿种子化进 boxes，避免素材未把关、完整信息已落库
        env = ProjectEnv(
            name=env_data.name.strip(),
            background="" if defer else env_data.background,
            period_start=env_data.period_start,
            period_end=env_data.period_end,
            source_type=env_data.source_type,
            keywords=env_data.keywords or [],
            tech_background="" if defer else env_data.tech_background,
            tuning_process="" if defer else env_data.tuning_process,
            problems_solutions="" if defer else env_data.problems_solutions,
            my_role=None if defer else env_data.my_role,
            scale=env_data.scale,
            generic_paragraph=None if defer else env_data.generic_paragraph,
            generic_background=None if defer else env_data.generic_background,
            generic_closing=None if defer else env_data.generic_closing,
            status="creation_pending" if defer else "pending",
        )
        if defer:
            # PRD 导入必须落 prd_seed，否则 _check_creation_channel 拒绝生成素材框
            prd_seed = (
                _harden_prd_seed(
                    {
                        field: str(getattr(env_data, field) or "")
                        for field in PRD_SEED_FIELDS
                    }
                )
                if env_data.prd_imported
                else None
            )
            input_source: Dict[str, Any] = {
                "kind": "prd" if prd_seed else "real_text",
                "fields": {
                    field: str(getattr(env_data, field) or "")
                    for field in PRD_SEED_FIELDS
                },
            }
            if prd_seed:
                input_source["prd_seed"] = prd_seed
            # tech_stack 框不种子化：素材形态是卡片+段落，解析叙述经 prd_seed 喂给生成
            seeded_boxes: Dict[str, Any] = {
                stage: {"text": text}
                for field, stage in (
                    ("background", "background"),
                    ("tuning_process", "tuning_process"),
                    ("problems_solutions", "problems_solutions"),
                )
                if (text := str(getattr(env_data, field) or "").strip())
            }
            bg_seed = str(env_data.generic_background or "").strip()
            cl_seed = str(env_data.generic_closing or "").strip()
            legacy_gp = str(env_data.generic_paragraph or "").strip()
            if bg_seed or cl_seed or legacy_gp:
                if bg_seed or cl_seed:
                    combined_text = (
                        f"{bg_seed}\n\n{cl_seed}".strip()
                        if (bg_seed and cl_seed)
                        else (bg_seed or cl_seed)
                    )
                    seeded_boxes["generic_paragraph"] = {
                        "text": combined_text,
                        "generic_background": bg_seed or None,
                        "generic_closing": cl_seed or None,
                    }
                else:
                    seeded_boxes["generic_paragraph"] = {"text": legacy_gp}
            env.creation_draft = {
                "boxes": seeded_boxes,
                "my_role": (env_data.my_role or "").strip() or "系统架构师",
                "input_source": input_source,
                "regen_rounds": 0,
            }
        apply_prd_content(env, env_data.prd_content, env_data.prd_filename)
        # 合并式标记：polish 与 PRD 导入可并存（先例 background_ai_polished）
        ai_assisted: Dict[str, Any] = {}
        if env_data.background_ai_polished:
            ai_assisted.update(
                polish_count=1, last_polished_at=datetime.now().isoformat()
            )
        if env_data.prd_imported:
            ai_assisted.update(
                prd_import=True, prd_imported_at=datetime.now(timezone.utc).isoformat()
            )
        if ai_assisted:
            env.ai_assisted = ai_assisted
        await env.save()
        if not env_data.defer_verification:
            await _submit_verification(env, "material")
        usage = await _session_usage_by_project_env()
        return _env_response(env, usage)
    except HTTPException:
        raise
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error creating project env: {e}")
        raise HTTPException(status_code=500, detail=f"Error creating project env: {e}")


@router.post("/project-envs/reverify-all", response_model=ReverifyAllResponse)
async def reverify_all():
    """Re-verify every project env in one batch. Static path must register
    before the {env_id} routes so "reverify-all" is never captured as an id.
    The single-endpoint guards degrade to per-env skips; one env's failure
    never aborts the batch."""
    try:
        envs = await ProjectEnv.get_all()
        submitted = 0
        skipped: List[SkippedEnv] = []
        for env in envs:
            env_id = str(env.id)
            # creation_pending 的素材流无后台任务可续跑，导入/批量重验都不
            # 收口它——skip 并交给创造模式端点自己处理
            if env.status == "creation_pending":
                skipped.append(
                    SkippedEnv(
                        env_id=env_id, name=env.name, reason_code="creation_pending"
                    )
                )
                continue
            # concurrent-run guard: same predicate as _reject_running_env,
            # skip instead of 409
            if env.status in ("pending", "material_pending"):
                age = _progress_age(env.verification_progress)
                if age is not None and age <= REVERIFY_GUARD:
                    skipped.append(
                        SkippedEnv(env_id=env_id, name=env.name, reason_code="running")
                    )
                    continue
            if (
                env.source_type == "mock"
                and not env.draft_content
                and (env.ai_assisted or {}).get("prd_import")
            ):
                skipped.append(
                    SkippedEnv(
                        env_id=env_id, name=env.name, reason_code="prd_basis_lost"
                    )
                )
                continue
            try:
                await _cancel_active_job(env)
                env.status = "pending"
                env.pending_claims = None
                await env.save()
                mode = "mock" if env.source_type == "mock" else "material"
                await _submit_verification(env, mode)
            except Exception as e:
                logger.warning(f"reverify-all: env {env_id} submit failed: {e}")
                skipped.append(
                    SkippedEnv(
                        env_id=env_id,
                        name=f"{env.name} ({e})",
                        reason_code="error",
                    )
                )
                continue
            submitted += 1
        return ReverifyAllResponse(submitted=submitted, skipped=skipped)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error re-verifying all project envs: {e}")
        raise HTTPException(status_code=500, detail=f"Error re-verifying all: {e}")


@router.get("/project-envs/{env_id}", response_model=ProjectEnvResponse)
async def get_project_env(env_id: str):
    try:
        env = await _get_env_or_404(env_id)
        usage = await _session_usage_by_project_env()
        return _env_response(env, usage)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching project env {env_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error fetching project env: {e}")


@router.put("/project-envs/{env_id}", response_model=ProjectEnvResponse)
async def update_project_env(env_id: str, env_update: ProjectEnvUpdate):
    """Nullable fields are cleared by explicit null (model_fields_set).
    Any trigger-field change re-enters pending (old snapshot kept) and
    resubmits verification; name/keywords/source_type never retrigger."""
    try:
        env = await _get_env_or_404(env_id)
        update_data = env_update.model_dump(exclude_unset=True)
        originals = {
            field: getattr(env, field) for field in VERIFICATION_TRIGGER_FIELDS
        }
        # 创造模式守卫用：keywords/industry 虽不触发重验，但改动会釜底抽薪
        # 进行中的素材流（input_source 依据），一并视为触发字段
        creation_originals = {
            field: getattr(env, field)
            for field in (*VERIFICATION_TRIGGER_FIELDS, "keywords", "industry")
        }

        _check_source_type(update_data.get("source_type"))
        if update_data.get("name"):
            env.name = update_data["name"].strip()
        for field in (
            "tuning_process",
            "problems_solutions",
            "my_role",
            "scale",
            "generic_paragraph",
            "generic_background",
            "generic_closing",
        ):
            if field in update_data:
                setattr(env, field, update_data[field])
        if "keywords" in update_data:
            # 库 schema 不接受 NONE；显式 null 视为清空成 []
            env.keywords = update_data["keywords"] or []
        for field in ("background", "tech_background"):
            if update_data.get(field) is not None:
                setattr(env, field, update_data[field])
        for field in ("period_start", "period_end"):
            if update_data.get(field) is not None:
                setattr(env, field, update_data[field])
        if update_data.get("source_type"):
            env.source_type = update_data["source_type"]

        trigger_changed = any(
            getattr(env, field) != originals[field]
            for field in VERIFICATION_TRIGGER_FIELDS
        )
        if env.tech_background != originals["tech_background"]:
            # 技术背景被整体改写：结构化卡片与正文不再对应，随之失效
            env.tech_cards = None
        if env.status == "creation_pending" and any(
            getattr(env, field) != creation_originals[field]
            for field in creation_originals
        ):
            # reject before anything persists
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "生成素材流程进行中，验证触发字段不可变更（name 与通用段落除外）",
                    "reason": "creation_pending",
                },
            )
        if trigger_changed:
            # reject before anything persists
            _reject_period(env.period_start, env.period_end, env.source_type)
            env.status = "pending"
        await env.save()

        if trigger_changed:
            await _cancel_active_job(env)
            # source_type decides the pipeline: a mock env must never run the
            # KB-evidence lane even after an edit of its promoted fields
            await _submit_verification(
                env, "mock" if env.source_type == "mock" else "material"
            )

        usage = await _session_usage_by_project_env()
        return _env_response(env, usage)
    except HTTPException:
        raise
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error updating project env {env_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error updating project env: {e}")


@router.delete("/project-envs/{env_id}")
async def delete_project_env(env_id: str):
    """Hard delete: the env row plus its verification detail rows. Session
    bindings are never cascaded here; they dangle and degrade at injection."""
    try:
        env = await _get_env_or_404(env_id)
        usage = await _session_usage_by_project_env()
        env_id_str = str(env.id)
        await repo_query(
            "DELETE project_env_verification WHERE project_env = $id",
            {"id": ensure_record_id(env_id_str)},
        )
        await _cancel_active_job(env)
        await env.delete()
        return {"success": True, "affected_sessions": usage.get(env_id_str, 0)}
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error deleting project env {env_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error deleting project env: {e}")


# --- AI endpoint family (T6) ---


def _prd_error(reason: str, message: str) -> HTTPException:
    return HTTPException(status_code=422, detail={"message": message, "reason": reason})


PRD_AUX_PROMPT_MAX_CHARS = 2000


def _clean_aux_prompt(value: Optional[str]) -> Optional[str]:
    """辅助提示词归一：strip → 空即 None；>2000 抛 422（须在 LLM 调用前求值）。"""
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    if len(cleaned) > PRD_AUX_PROMPT_MAX_CHARS:
        raise _prd_error(
            "prompt_too_long", f"辅助提示词超过 {PRD_AUX_PROMPT_MAX_CHARS} 字符上限"
        )
    return cleaned


def _harden_prd_seed(seed: Optional[Dict[str, str]]) -> Optional[Dict[str, str]]:
    """键白名单五叙述字段；值 str 化 + strip + 各 ≤4000 字符；丢空值；
    空 dict → None。"""
    hardened: Dict[str, str] = {}
    for field in PRD_SEED_FIELDS:
        value = str((seed or {}).get(field) or "").strip()
        if value:
            hardened[field] = value[:4000]
    return hardened or None


@router.post("/project-envs/prd-parse", response_model=PrdParseResponse)
async def prd_parse(
    text: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    model_id: Optional[str] = Form(None),
    aux_prompt: Optional[str] = Form(None),
):
    """Stateless PRD -> candidate-fields parse (paste text OR file, not both).
    Nothing persists: the temp file lives only for extraction and the draft
    only travels back to the preview UI. model_id 仅影响本次识别，
    不传走 PROJECT_ENV_LIGHT_MODEL / 系统默认。aux_prompt 为本次解析的
    辅助提示词（会话内存态、不持久化，随解析请求受控注入模板）。"""
    prepared = await _prepare_prd_text(text, file)
    resolved_model_id = (model_id or "").strip() or None
    cleaned_aux_prompt = _clean_aux_prompt(aux_prompt)
    try:
        parsed = await asyncio.wait_for(
            parse_prd_draft(
                prepared["prd_text"],
                model_id=resolved_model_id,
                user_prompt=cleaned_aux_prompt,
            ),
            timeout=PRD_PARSE_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail={"reason": "model_timeout"})
    except ConfigurationError as e:
        # 全局 handler 会把 detail 序列化成纯字符串，这里本地转结构化 reason
        raise _prd_error(
            "model_not_configured", "模型未配置或不可用，请在 管理→模型 中配置后重试"
        ) from e
    if parsed is None:
        raise HTTPException(status_code=502, detail={"reason": "model_error"})

    draft, omitted = _harden_prd_draft(parsed)
    return PrdParseResponse(
        draft=draft,
        omitted=omitted,
        input_truncated=prepared["input_truncated"],
        extracted_chars=prepared["extracted_chars"],
        prd_content=prepared["prd_text"],
        prd_filename=prepared["prd_filename"],
    )


async def _prepare_prd_text(
    text: Optional[str], file: Optional[UploadFile]
) -> Dict[str, Any]:
    """prd-parse 入参校验 + 文件抽取 + 头部截断（同步/流式两端点共用）。

    返回 {prd_text, input_truncated, extracted_chars, prd_filename}；7 种
    输入问题以 _prd_error(422) 抛出（流端点因此天然在流开始前报错）。"""
    pasted = (text or "").strip()
    has_text = bool(pasted)
    has_file = file is not None and bool(file.filename)
    if not has_text and not has_file:
        raise _prd_error("missing_input", "请粘贴 PRD 文本或选择一个 PRD 文件")
    if has_text and has_file:
        raise _prd_error("both_inputs", "文本与文件只能二选一")
    if has_text and len(pasted) > PRD_TEXT_MAX_CHARS:
        raise _prd_error("text_too_long", f"粘贴文本超过 {PRD_TEXT_MAX_CHARS} 字符上限")

    prd_text = pasted
    if has_file:
        assert file is not None
        extension = Path(file.filename or "").suffix.lower()
        if extension not in PRD_ALLOWED_EXTENSIONS:
            raise _prd_error("unsupported_type", "仅支持 txt / md / pdf / docx 文件")
        content = await file.read()
        if len(content) > PRD_FILE_MAX_BYTES:
            raise _prd_error("file_too_large", "文件超过 10MB 上限")

        # 写入或等待线程被取消时文件可能已创建，unlink 纳入同一 finally 防残留
        tmp_path_holder: list[str] = []

        def _write_tmp() -> str:
            # 不落 UPLOADS_FOLDER：PRD 敏感内容解析即弃，finally 里删除
            fd, path = tempfile.mkstemp(suffix=extension)
            tmp_path_holder.append(path)
            with os.fdopen(fd, "wb") as handle:
                handle.write(content)
            return path

        try:
            tmp_path = await asyncio.to_thread(_write_tmp)
            extracted = await extract_content(file_path=tmp_path)
        except cc.ContentCoreError as e:
            logger.warning(f"PRD file extraction failed: {type(e).__name__}: {e}")
            raise _prd_error(
                "extraction_failed", "文件解析失败，请检查文件是否损坏或换个格式"
            ) from e
        finally:
            if tmp_path_holder:
                try:
                    os.unlink(tmp_path_holder[0])
                except OSError:
                    pass
        extracted_text = str(extracted.content or "")
        if not extracted_text.strip():
            raise _prd_error(
                "extraction_empty",
                "未提取到文本（扫描版 PDF 无文本层），请改用 docx 或 txt",
            )
        prd_text = extracted_text

    extracted_chars = len(prd_text)
    input_truncated = extracted_chars > PRD_INPUT_MAX_CHARS
    if input_truncated:
        prd_text = prd_text[:PRD_INPUT_MAX_CHARS]
    return {
        "prd_text": prd_text,
        "input_truncated": input_truncated,
        "extracted_chars": extracted_chars,
        "prd_filename": file.filename if file else None,
    }


def _harden_prd_draft(parsed: Any) -> tuple[PrdParseDraft, List[str]]:
    """服务端硬化：LLM 输出不可信，长度/格式/去重全部重算；omitted 从空值推导。"""
    keywords: List[str] = []
    for raw in parsed.keywords:
        value = str(raw).strip()
        if value and value not in keywords and len(keywords) < 8:
            keywords.append(value)

    def _period(value: str) -> str:
        stripped = value.strip()
        return stripped if MONTH_RE.match(stripped) else ""

    draft = PrdParseDraft(
        name=parsed.name.strip()[:100],
        period_start=_period(parsed.period_start),
        period_end=_period(parsed.period_end),
        industry=parsed.industry.strip()[:20],
        keywords=keywords,
        background=parsed.background.strip(),
        tech_background=parsed.tech_background.strip(),
        tuning_process=parsed.tuning_process.strip(),
        problems_solutions=parsed.problems_solutions.strip(),
        my_role=parsed.my_role.strip(),
    )
    omitted = [
        field
        for field in (
            "name",
            "period_start",
            "period_end",
            "industry",
            "keywords",
            "background",
            "tech_background",
            "tuning_process",
            "problems_solutions",
            "my_role",
        )
        if not (draft.keywords if field == "keywords" else getattr(draft, field))
    ]
    return draft, omitted


@router.post(
    "/project-envs/mock-generate", response_model=MockGenerateResponse, status_code=201
)
async def mock_generate(request: MockGenerateRequest):
    """Create a mock env from keywords and submit the mock pipeline job. The
    narrative fields are generated by the job; the row starts blank.
    flow="materials" swaps the job for candidate generation (素材/路线候选),
    landing the env in material_ready for the user to pick from. flow="creation"
    (生成素材) submits no job at all: the env sits in creation_pending until the
    user walks the box-by-box creation endpoints and finalizes. prd_seed
    (PRD 导入通道) forces the direct flow: the seed only lives in the job
    input, never on the row — except under flow=creation, where it persists
    into creation_draft.input_source."""
    try:
        if request.flow not in ("direct", "materials", "creation"):
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "flow 必须是 direct、materials 或 creation",
                    "reason": "invalid_flow",
                },
            )
        prd_seed = _harden_prd_seed(request.prd_seed)
        if prd_seed and request.flow == "materials":
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "prd_seed 与 flow=materials 不能同时使用",
                    "reason": "invalid_combination",
                },
            )
        period_start: Optional[str] = None
        period_end: Optional[str] = None
        if request.period_start or request.period_end:
            completed = complete_period(request.period_start, request.period_end)
            violations = completed.get("violations") or []
            if violations:
                raise HTTPException(status_code=422, detail={"violations": violations})
            period_start = completed["period_start"]
            period_end = completed["period_end"]
            result = validate_period(period_start, period_end, "mock")
            blocking = [v for v in result["violations"] if v["severity"] == "block"]
            if blocking:
                raise HTTPException(status_code=422, detail={"violations": blocking})

        env = ProjectEnv(
            name=(request.name or "AI 模拟项目").strip(),
            background="",
            period_start=period_start or "",
            period_end=period_end or "",
            source_type="mock",
            keywords=request.keywords,
            industry=(request.industry or "").strip() or DEFAULT_INDUSTRY,
            tech_background="",
            status=(
                "material_pending"
                if request.flow == "materials"
                else "creation_pending"
                if request.flow == "creation"
                else "pending"
            ),
        )
        if request.flow == "creation":
            input_source: Dict[str, Any] = {"kind": "prd" if prd_seed else "keywords"}
            if prd_seed:
                input_source["prd_seed"] = prd_seed
            env.creation_draft = {
                "boxes": {},
                "my_role": "",
                "input_source": input_source,
                "regen_rounds": 0,
            }
        apply_prd_content(env, request.prd_content, request.prd_filename)
        if prd_seed:
            env.ai_assisted = {
                "prd_import": True,
                "prd_imported_at": datetime.now(timezone.utc).isoformat(),
            }
        await env.save()
        job_id: Optional[str]
        if request.flow == "materials":
            job_id = await _submit_materials_job(env)
        elif request.flow == "creation":
            job_id = None  # 素材框生成走同步 creation 端点，无后台任务
        else:
            job_id = await _submit_verification(env, "mock", prd_seed)
        return MockGenerateResponse(id=str(env.id), job_id=job_id)
    except HTTPException:
        raise
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error in mock-generate: {e}")
        raise HTTPException(status_code=500, detail=f"Error in mock-generate: {e}")


@router.post("/project-envs/polish-background", response_model=PolishBackgroundResponse)
async def polish_background(request: PolishBackgroundRequest):
    """Expression-only polish of a background draft; never persisted."""
    try:
        polished = await render_polish(
            background=request.background,
            name=request.name,
            tech_background=request.tech_background,
        )
        return PolishBackgroundResponse(polished=polished)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error polishing background: {e}")
        raise HTTPException(status_code=500, detail=f"Error polishing background: {e}")


# 无状态流（断连即取消）的 SSE 骨架：渲染任务由 SSE 生成器持有，客户端断开
# 时 Starlette 取消生成器 → finally 取消在途模型调用（ruankao_questions 同款）。
# build_render(put_delta, put_stage, put_final)：业务协程用前两者透传增量，
# 用 put_final 发唯一终帧（complete/error）——骨架只管保序与关闭。
async def _stateless_llm_stream(build_render: Any) -> Any:
    queue: asyncio.Queue = asyncio.Queue()

    async def _run() -> None:
        def _put_delta(delta: str) -> None:
            queue.put_nowait({"type": "delta", "content": delta})

        def _put_stage(stage: str) -> None:
            queue.put_nowait({"type": "stage", "stage": stage})

        def _put_final(event: Dict[str, Any]) -> None:
            queue.put_nowait(event)

        try:
            await build_render(_put_delta, _put_stage, _put_final)
        except asyncio.CancelledError:
            raise  # 客户端断开：向上传播，无事可报
        finally:
            queue.put_nowait(None)

    async def event_stream():
        queue.put_nowait({"type": "stage", "stage": "preparing"})
        task = asyncio.create_task(_run())
        try:
            while True:
                try:
                    item = await asyncio.wait_for(
                        queue.get(), timeout=KEEPALIVE_SECONDS
                    )
                except asyncio.TimeoutError:
                    yield SSE_PING
                    continue
                if item is None:
                    break
                yield sse_data(item)
        finally:
            task.cancel()

    return sse_response(event_stream())


@router.post("/project-envs/prd-parse/stream")
async def prd_parse_stream(
    text: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    model_id: Optional[str] = Form(None),
    aux_prompt: Optional[str] = Form(None),
):
    """prd-parse 的 SSE 孪生端点：stage（preparing/waiting/thinking/generating）
    → delta → complete（result=同步端点 PrdParseResponse 同形）或 error
    （model_timeout/model_error/model_not_configured）。输入校验（含
    prompt_too_long，流开始前以普通 JSON 报错）；无状态、断连即取消。"""
    prepared = await _prepare_prd_text(text, file)
    resolved_model_id = (model_id or "").strip() or None
    cleaned_aux_prompt = _clean_aux_prompt(aux_prompt)

    async def _build_render(put_delta: Any, put_stage: Any, put_final: Any) -> None:
        try:
            parsed = await asyncio.wait_for(
                parse_prd_draft(
                    prepared["prd_text"],
                    model_id=resolved_model_id,
                    user_prompt=cleaned_aux_prompt,
                    on_delta=put_delta,
                    on_stage=put_stage,
                ),
                timeout=PRD_PARSE_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            put_final({"type": "error", "reason": "model_timeout"})
            return
        except ConfigurationError as e:
            logger.warning(f"PRD stream parse not configured: {e}")
            put_final(
                {
                    "type": "error",
                    "reason": "model_not_configured",
                    "message": "模型未配置或不可用，请在 管理→模型 中配置后重试",
                }
            )
            return
        if parsed is None:
            put_final({"type": "error", "reason": "model_error"})
            return
        draft, omitted = _harden_prd_draft(parsed)
        response = PrdParseResponse(
            draft=draft,
            omitted=omitted,
            input_truncated=prepared["input_truncated"],
            extracted_chars=prepared["extracted_chars"],
            prd_content=prepared["prd_text"],
            prd_filename=prepared["prd_filename"],
        )
        put_final({"type": "complete", "result": response.model_dump()})

    return await _stateless_llm_stream(_build_render)


@router.post("/project-envs/polish-background/stream")
async def polish_background_stream(request: PolishBackgroundRequest):
    """polish-background 的 SSE 孪生端点：事件语法与 prd-parse/stream 一致；
    complete.result=PolishBackgroundResponse；空输出→error model_error。
    无状态、断连即取消。"""

    async def _build_render(put_delta: Any, put_stage: Any, put_final: Any) -> None:
        try:
            polished = await render_polish(
                background=request.background,
                name=request.name,
                tech_background=request.tech_background,
                on_delta=put_delta,
                on_stage=put_stage,
            )
        except asyncio.TimeoutError:
            put_final({"type": "error", "reason": "model_timeout"})
            return
        except ConfigurationError as e:
            logger.warning(f"Polish stream not configured: {e}")
            put_final(
                {
                    "type": "error",
                    "reason": "model_not_configured",
                    "message": "模型未配置或不可用，请在 管理→模型 中配置后重试",
                }
            )
            return
        except ValueError as e:
            logger.warning(f"Polish stream failed: {e}")
            put_final({"type": "error", "reason": "model_error"})
            return
        put_final({"type": "complete", "result": {"polished": polished}})

    return await _stateless_llm_stream(_build_render)


async def _latest_run(env_id: str) -> Optional[Dict[str, Any]]:
    rows = await repo_query(
        "SELECT * FROM project_env_verification WHERE project_env = $id "
        "ORDER BY created DESC LIMIT 1",
        {"id": ensure_record_id(env_id)},
    )
    return rows[0] if rows else None


@router.get(
    "/project-envs/{env_id}/verification", response_model=VerificationStatusResponse
)
async def get_verification_status(env_id: str):
    try:
        env = await _get_env_or_404(env_id)
        run = await _latest_run(str(env.id))
        job = None
        if env.active_job_id:
            try:
                status = await CommandService.get_command_status(env.active_job_id)
                job = {
                    "id": env.active_job_id,
                    "status": status.get("status"),
                    "error_message": status.get("error_message"),
                }
            except Exception as e:
                logger.warning(f"Command status lookup failed: {e}")

        # Self-heal an orphaned "pending": a job that ended without writing
        # back (worker restart, manual cancel, crash mid-run) would otherwise
        # pin the UI on a spinning 0% with every action gated behind
        # status === 'pending'. The read repairs it once, permanently.
        # (.value: surreal_commands' CommandStatus is a str-Enum whose str()
        # is "CommandStatus.CANCELED", which would never match here.)
        raw_job_status = (job or {}).get("status")
        job_status = str(getattr(raw_job_status, "value", raw_job_status) or "")
        if env.status == "pending" and job_status in (
            "canceled",
            "failed",
            "completed",
        ):
            reason = {
                "canceled": "验证任务已取消。请点重新验证。",
                "failed": "验证任务执行失败。请点重新验证。",
                "completed": "验证任务已结束但未写回结果。请点重新验证。",
            }[job_status]
            env.status = "failed"
            env.verification_progress = {
                "stage": "done",
                "percent": 100,
                "message": "",
                "error": reason,
                "updated": datetime.now(timezone.utc).isoformat(),
            }
            await env.save()

        return VerificationStatusResponse(
            status=env.status,
            job=job,
            progress=env.verification_progress,
            summary=(run or {}).get("summary"),
            points=(run or {}).get("points") or [],
            degraded=(run or {}).get("degraded"),
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching verification status: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error fetching verification status: {e}"
        )


def _progress_age(env: Optional[Dict[str, Any]]) -> Optional[timedelta]:
    if not env:
        return None
    updated = env.get("updated")
    if not updated:
        return None
    try:
        updated_dt = datetime.fromisoformat(str(updated))
    except ValueError:
        return None
    if updated_dt.tzinfo is not None:
        updated_dt = updated_dt.replace(tzinfo=None)
    return datetime.now() - updated_dt


def _reject_running_env(env: ProjectEnv) -> None:
    """409 while a fenced run (verification or materials generation) is live.
    An over-age run is an orphan: the caller cancels its job and proceeds.
    creation_pending 无后台任务，不走龄期逃逸——直接 409。"""
    if env.status == "creation_pending":
        raise HTTPException(
            status_code=409,
            detail={
                "message": "生成素材流程尚未收口，请先在创造模式中完成或删除该环境",
                "reason": "creation_pending",
            },
        )
    if env.status not in ("pending", "material_pending"):
        return
    age = _progress_age(env.verification_progress)
    if age is None or age > REVERIFY_GUARD:
        return
    if env.status == "material_pending":
        raise HTTPException(status_code=409, detail=RUNNING_MATERIALS_MESSAGE)
    raise HTTPException(status_code=409, detail=RUNNING_VERIFICATION_MESSAGE)


@router.post("/project-envs/{env_id}/reverify", response_model=ReverifyResponse)
async def reverify(env_id: str):
    """Full re-verification. Concurrent-run guard: a pending env whose
    progress updated within 15 minutes returns 409."""
    try:
        env = await _get_env_or_404(env_id)
        _reject_running_env(env)
        # prd_seed only lives in the original job input; a PRD-imported mock
        # env whose draft never materialized would silently fall back to a
        # keywords-only rewrite, losing the PRD basis without telling the user.
        if (
            env.source_type == "mock"
            and not env.draft_content
            and (env.ai_assisted or {}).get("prd_import")
        ):
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "PRD 导入的草稿未生成，重新验证会丢失 PRD 依据。请删除该环境后重新导入",
                    "reason": "prd_basis_lost",
                },
            )
        await _cancel_active_job(env)
        env.status = "pending"
        env.pending_claims = None
        await env.save()
        # Mock envs always verify through the mock pipeline (B/C lanes, no KB
        # lane); the command (re)generates the draft only when it is missing.
        mode = "mock" if env.source_type == "mock" else "material"
        job_id = await _submit_verification(env, mode)
        return ReverifyResponse(job_id=job_id)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error re-verifying project env {env_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error re-verifying: {e}")


@router.post("/project-envs/{env_id}/regenerate", response_model=ReverifyResponse)
async def regenerate_mock(env_id: str):
    """Mock-only: discard the current draft/fields and regenerate the whole
    environment from its stored keywords (no delete-and-recreate needed).
    Sessions bound to the old snapshot lose the injection (dangling banner)."""
    try:
        env = await _get_env_or_404(env_id)
        if env.source_type != "mock":
            raise HTTPException(
                status_code=422,
                detail={"message": "仅 AI 模拟环境支持重新生成", "reason": "not_mock"},
            )
        if not (env.keywords or []):
            raise HTTPException(
                status_code=422,
                detail={"message": "关键词为空，无法重新生成", "reason": "no_keywords"},
            )
        _reject_running_env(env)
        await _cancel_active_job(env)
        env.status = "pending"
        env.pending_claims = None
        env.draft_content = None
        env.verified_snapshot = None
        env.materials_selection = None
        # 整体重写技术背景：结构化卡片随之失效（与素材选择同理）
        env.tech_cards = None
        for field in (
            "background",
            "tech_background",
            "tuning_process",
            "problems_solutions",
            "my_role",
            "scale",
        ):
            setattr(env, field, "")
        await env.save()
        job_id = await _submit_verification(env, "mock")
        return ReverifyResponse(job_id=job_id)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error regenerating project env {env_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error regenerating: {e}")


@router.post(
    "/project-envs/{env_id}/regenerate-from-prd", response_model=ReverifyResponse
)
async def regenerate_from_prd(env_id: str):
    """Regenerate a project environment from its stored PRD original content.
    Re-parses the PRD, updates candidate fields/seed, and submits verification."""
    try:
        env = await _get_env_or_404(env_id)
        if not (env.prd_content or "").strip():
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "无 PRD 原稿，无法重新生成",
                    "reason": "no_prd_content",
                },
            )
        _reject_running_env(env)
        job_id = await regenerate_project_env_from_prd(
            env=env,
            submit_verification_fn=_submit_verification,
            cancel_active_job_fn=_cancel_active_job,
        )
        return ReverifyResponse(job_id=job_id)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error regenerating from PRD for {env_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error regenerating from PRD: {e}")


@router.post(
    "/project-envs/{env_id}/regenerate-tuning", response_model=ReverifyResponse
)
async def regenerate_tuning(env_id: str):
    """Rewrite tuning_process into the fixed enumeration structure (facts and
    numbers preserved), then submit verification. Works without stored PRD
    content — the self-heal path for envs created before PRD persistence."""
    try:
        env = await _get_env_or_404(env_id)
        if not str(env.text_for("tuning_process") or "").strip():
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "调优过程为空，无文本可重写",
                    "reason": "no_tuning_text",
                },
            )
        _reject_running_env(env)
        job_id = await regenerate_project_env_tuning(
            env=env,
            submit_verification_fn=_submit_verification,
            cancel_active_job_fn=_cancel_active_job,
        )
        return ReverifyResponse(job_id=job_id)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error regenerating tuning for {env_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error regenerating tuning: {e}")


# --- materials step (素材生成：候选 store 与用户选择) ---


def _materials_error(message: str, reason: str, **extra: Any) -> HTTPException:
    detail: Dict[str, Any] = {"message": message, "reason": reason}
    detail.update(extra)
    return HTTPException(status_code=422, detail=detail)


def _clear_draft_outputs(env: ProjectEnv) -> None:
    """Drop every stale verification artifact so the new run starts clean."""
    env.pending_claims = None
    env.draft_content = None
    env.verified_snapshot = None
    env.materials_selection = None
    for field in (
        "background",
        "tech_background",
        "tuning_process",
        "problems_solutions",
        "my_role",
        "scale",
    ):
        setattr(env, field, "")


@router.get("/project-envs/{env_id}/materials", response_model=MaterialsStatusResponse)
async def get_materials_status(env_id: str):
    """Candidate stores + selection for the wizard's materials step. Real envs
    get an empty store (the frontend hides the flow) instead of an error."""
    try:
        env = await _get_env_or_404(env_id)
        job = None
        if env.active_job_id:
            try:
                status = await CommandService.get_command_status(env.active_job_id)
                job = {
                    "id": env.active_job_id,
                    "status": status.get("status"),
                    "error_message": status.get("error_message"),
                }
            except Exception as e:
                logger.warning(f"Command status lookup failed: {e}")

        # Self-heal an orphaned material_pending (same posture as GET
        # /verification; .value unwraps surreal_commands' str-Enum status).
        raw_job_status = (job or {}).get("status")
        job_status = str(getattr(raw_job_status, "value", raw_job_status) or "")
        if env.status == "material_pending" and job_status in (
            "canceled",
            "failed",
            "completed",
        ):
            reason = {
                "canceled": "素材生成任务已取消。请点重新生成。",
                "failed": "素材生成任务执行失败。请点重新生成。",
                "completed": "素材生成任务已结束但未写回结果。请点重新生成。",
            }[job_status]
            env.status = "failed"
            env.verification_progress = {
                "stage": "done",
                "percent": 100,
                "message": "",
                "error": reason,
                "updated": datetime.now(timezone.utc).isoformat(),
            }
            await env.save()

        store = env.materials if env.source_type == "mock" else None
        return MaterialsStatusResponse(
            status=env.status,
            job=job,
            progress=env.verification_progress,
            materials=(store or {}).get("materials"),
            routes=(store or {}).get("routes"),
            selection=env.materials_selection,
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching materials status: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error fetching materials status: {e}"
        )


@router.post(
    "/project-envs/{env_id}/materials/generate", response_model=ReverifyResponse
)
async def generate_materials(env_id: str):
    """Retry/redo candidate generation: from material_ready, failed,
    needs_review or verified (back into the materials flow). The old
    materials store survives until the command overwrites it."""
    try:
        env = await _get_env_or_404(env_id)
        if env.source_type != "mock":
            raise _materials_error("仅 AI 模拟环境支持素材生成", "not_mock")
        if not (env.keywords or []):
            raise _materials_error("关键词为空，无法生成素材", "no_keywords")
        _reject_running_env(env)
        await _cancel_active_job(env)
        env.status = "material_pending"
        _clear_draft_outputs(env)
        await env.save()
        job_id = await _submit_materials_job(env)
        return ReverifyResponse(job_id=job_id)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error generating materials for {env_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error generating materials: {e}")


@router.post("/project-envs/{env_id}/materials/submit", response_model=ReverifyResponse)
async def submit_materials(env_id: str, request: MaterialsSubmitRequest):
    """Turn the user's pick into the drafting source: persist the selection,
    clear stale outputs, re-enter pending and submit the mock pipeline (its
    drafting step renders from the selection)."""
    try:
        env = await _get_env_or_404(env_id)
        if env.source_type != "mock":
            raise _materials_error("仅 AI 模拟环境支持素材生成", "not_mock")
        if request.kind not in ("materials", "routes"):
            raise _materials_error("kind 必须是 materials 或 routes", "invalid_kind")

        store = env.materials or {}
        material_items = (store.get("materials") or {}).get("items") or []
        route_items = (store.get("routes") or {}).get("items") or []
        if request.kind == "materials" and not material_items:
            raise _materials_error("素材候选尚未生成，请先生成", "not_generated")
        if request.kind == "routes" and not route_items:
            raise _materials_error("备选路线尚未生成，请先生成", "not_generated")

        _reject_running_env(env)

        selection: Dict[str, Any]
        if request.kind == "materials":
            if request.route_id is not None:
                raise _materials_error(
                    "kind=materials 不能携带 route_id", "invalid_combination"
                )
            seen: set = set()
            ids: List[str] = []
            for item_id in request.material_ids or []:
                if item_id and item_id not in seen:
                    seen.add(item_id)
                    ids.append(item_id)
            if not ids:
                raise _materials_error("至少选择一条素材", "empty_selection")
            known = {str(m.get("id")) for m in material_items}
            unknown = [i for i in ids if i not in known]
            if unknown:
                raise _materials_error(
                    "包含不在候选集中的素材 id", "unknown_ids", unknown=unknown
                )
            selection = {
                "kind": "materials",
                "material_ids": ids,
                "route_id": None,
                "submitted_at": datetime.now(timezone.utc).isoformat(),
            }
        else:
            if request.material_ids is not None:
                raise _materials_error(
                    "kind=routes 不能携带 material_ids", "invalid_combination"
                )
            if not request.route_id:
                raise _materials_error("缺少路线 id", "missing_route_id")
            if not any(str(r.get("id")) == request.route_id for r in route_items):
                raise _materials_error("路线 id 不在候选集中", "unknown_route")
            selection = {
                "kind": "routes",
                "material_ids": None,
                "route_id": request.route_id,
                "submitted_at": datetime.now(timezone.utc).isoformat(),
            }

        await _cancel_active_job(env)
        _clear_draft_outputs(env)
        env.materials_selection = selection
        env.status = "pending"
        await env.save()
        job_id = await _submit_verification(env, "mock")
        return ReverifyResponse(job_id=job_id)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error submitting materials selection for {env_id}: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error submitting materials selection: {e}"
        )


# --- creation flow (创造模式：逐框生成/编辑/保存，收口进验证管线) ---


def _creation_error(
    message: str, reason: str, status_code: int = 422, **extra: Any
) -> HTTPException:
    detail: Dict[str, Any] = {"message": message, "reason": reason}
    detail.update(extra)
    return HTTPException(status_code=status_code, detail=detail)


def _clean_creation_prompt(value: Optional[str]) -> Optional[str]:
    """strip → 空 None；超上限 422（四端点共用的入参清洗）。"""
    prompt = str(value or "").strip()
    if not prompt:
        return None
    if len(prompt) > CREATION_PROMPT_MAX_CHARS:
        raise _creation_error(
            f"提示词超过 {CREATION_PROMPT_MAX_CHARS} 字符上限", "prompt_too_long"
        )
    return prompt


def _creation_draft(env: ProjectEnv) -> Dict[str, Any]:
    """creation_draft 副本（补齐缺省键）；调用方改完赋回 env.creation_draft。"""
    draft = dict(env.creation_draft or {})
    draft.setdefault("boxes", {})
    draft.setdefault("my_role", "")
    draft.setdefault("regen_rounds", 0)
    return draft


def _require_creation_env(env: ProjectEnv) -> Dict[str, Any]:
    if env.status != "creation_pending":
        raise _creation_error(
            "该环境不在生成素材流程中",
            "not_in_creation",
            status_code=409,
        )
    return _creation_draft(env)


def _check_creation_channel(env: ProjectEnv, draft: Dict[str, Any], stage: str) -> None:
    source = draft.get("input_source") or {}
    kind = "prd" if source.get("prd_seed") else str(source.get("kind") or "keywords")
    if kind == "keywords" and not (env.keywords or []):
        raise _creation_error("关键词为空，无法生成素材框", "no_keywords")
    if kind == "prd" and not (source.get("prd_seed") or {}):
        raise _creation_error("PRD 种子缺失，无法生成素材框", "no_prd_seed")
    if kind == "real_text":
        field = CREATION_STAGE_SOURCE_FIELDS.get(stage, "")
        text = str(((source.get("fields") or {}).get(field)) or "").strip()
        if field and not text:
            raise _creation_error(
                "该素材框对应的用户原文为空，无法生成", "no_source_text"
            )


def _creation_existing_context(draft: Dict[str, Any], stage: str) -> Dict[str, str]:
    """排重注入：其余素材框已定的可用文本（text，tech_stack 取 paragraph）。"""
    context: Dict[str, str] = {}
    for name, box in (draft.get("boxes") or {}).items():
        if name == stage or not isinstance(box, dict):
            continue
        text = str(box.get("text") or box.get("paragraph") or "").strip()
        if text:
            context[str(name)] = text
    return context


def _creation_render_ctx(
    env: ProjectEnv,
    draft: Dict[str, Any],
    stage: str,
    user_prompt: Optional[str] = None,
) -> Dict[str, Any]:
    ctx = build_creation_ctx(
        name=env.name,
        keywords=list(env.keywords or []),
        period_start=env.period_start,
        period_end=env.period_end,
        industry=env.industry,
        input_source=draft.get("input_source"),
        user_prompt=user_prompt,
    )
    existing = _creation_existing_context(draft, stage)
    if existing:
        ctx["existing_context"] = existing
    return ctx


def _creation_candidate(env: ProjectEnv, draft: Dict[str, Any]) -> Dict[str, Any]:
    """第五框（通用开头结尾）的事实来源：已确认素材框拼装。"""
    boxes = draft.get("boxes") or {}
    return {
        "background": (boxes.get("background") or {}).get("text"),
        "tech_background": (boxes.get("tech_stack") or {}).get("paragraph"),
        "tuning_process": (boxes.get("tuning_process") or {}).get("text"),
        "problems_solutions": (boxes.get("problems_solutions") or {}).get("text"),
        "my_role": draft.get("my_role"),
        "scale": None,
    }


_CreationBoxT = TypeVar("_CreationBoxT")


async def _render_creation_box(
    box_coro: Coroutine[Any, Any, Optional[_CreationBoxT]],
) -> _CreationBoxT:
    try:
        box = await asyncio.wait_for(
            box_coro, timeout=CREATION_GENERATE_TIMEOUT_SECONDS
        )
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail={"reason": "model_timeout"})
    if box is None:
        raise HTTPException(status_code=502, detail={"reason": "model_error"})
    return box


# --- LLM 任务注册表（创造模式素材框：切框/关向导后台续跑） ---


def _creation_task_key(env_id: str, stage: str) -> str:
    return f"creation:{env_id}:{stage}"


def _reject_creation_task_running(env_id: str, stage: str) -> None:
    """同步端点守卫：同框任一动作在途 → 409（不同动作用不同 action 名复用）。"""
    if llm_task_registry.running_action(_creation_task_key(env_id, stage)):
        raise _creation_error(
            "该素材框正在生成中", "generation_in_progress", status_code=409
        )


def _reject_any_creation_task_running(env_id: str) -> None:
    """finalize 守卫：任一框在途 → 409（收口不能吞掉后台生成结果）。"""
    if llm_task_registry.list_running(f"creation:{env_id}:"):
        raise _creation_error(
            "仍有素材框在生成中，无法收口", "generation_in_progress", status_code=409
        )


_creation_env_locks: Dict[str, asyncio.Lock] = {}


def _creation_env_lock(env_id: str) -> asyncio.Lock:
    """同 env 的 creation_draft 读改写段互斥：整对象 last-write-wins，
    后台任务落库/用户 save/finalize 交错 save 会互相抹掉对方刚写入的框。"""
    lock = _creation_env_locks.get(env_id)
    if lock is None:
        lock = asyncio.Lock()
        _creation_env_locks[env_id] = lock
    return lock


def _creation_http_detail(exc: HTTPException) -> Dict[str, Any]:
    detail = exc.detail
    if isinstance(detail, dict):
        return detail
    return {"reason": "model_error", "message": str(detail)}


async def _creation_task_body(
    entry: Any, env_id: str, render: Coroutine[Any, Any, Any], persist: Any
) -> None:
    """注册表任务体：runner（钩子→注册表事件）→ 成功后重新取 env 落库 →
    emit_complete；HTTPException→emit_error(detail.reason)；NotFound/
    Timeout/其余异常各自映射。落库=已生成未确认（重建 box dict，天然去掉
    confirmed_at）。"""
    try:
        response = await render
        # persist 段持锁并重取 env：锁外 render 期的旧快照不带进锁内写，
        # 与用户 save/finalize 的读改写互斥
        async with _creation_env_lock(env_id):
            env = await ProjectEnv.get(env_id)
            await persist(env, response)
        entry.emit_complete(response.model_dump())
    except HTTPException as e:
        detail = _creation_http_detail(e)
        entry.emit_error(
            str(detail.get("reason") or "model_error"), detail.get("message")
        )
    except NotFoundError:
        entry.emit_error("not_found", "项目环境不存在")
    except (asyncio.TimeoutError, TimeoutError):
        entry.emit_error("model_timeout")
    except ConfigurationError as e:
        entry.emit_error("model_not_configured", str(e))
    except Exception as e:
        logger.error(f"Creation stream task {entry.key} failed: {e}")
        entry.emit_error("model_error", str(e))


@router.get("/project-envs/{env_id}/creation", response_model=CreationStatusResponse)
async def get_creation_status(env_id: str):
    """creation_draft store for the box-by-box wizard (断点续作读回)。
    running_stages：注册表在途的素材框名（前端据此重挂续看进度）。"""
    try:
        env = await _get_env_or_404(env_id)
        running = [
            key.removeprefix(f"creation:{env_id}:")
            for key in llm_task_registry.list_running(f"creation:{env_id}:")
        ]
        return CreationStatusResponse(
            status=env.status,
            creation_draft=env.creation_draft or None,
            running_stages=running,
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching creation status for {env_id}: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error fetching creation status: {e}"
        )


async def _generate_creation_tech_stack(
    env: ProjectEnv,
    ctx: Dict[str, Any],
    on_delta: Optional[Any] = None,
    on_stage: Optional[Any] = None,
) -> CreationGenerateResponse:
    cards_draft = await _render_creation_box(
        render_creation_cards(ctx, [], "normal", on_delta=on_delta, on_stage=on_stage)
    )
    cards, dropped = _harden_cards(
        [card.model_dump() for card in cards_draft.cards], env.period_start or ""
    )
    for card in cards:
        card["selected"] = True
        card["round"] = 0
    paragraph_box = await _render_creation_box(
        render_creation_paragraph(ctx, cards, on_delta=on_delta, on_stage=on_stage)
    )
    return CreationGenerateResponse(
        stage="tech_stack",
        cards=cards,
        paragraph=paragraph_box.text.strip(),
        dropped=dropped,
    )


async def _generate_creation_generic(
    env: ProjectEnv,
    draft: Dict[str, Any],
    prompt: Optional[str] = None,
    on_delta: Optional[Any] = None,
    on_stage: Optional[Any] = None,
    target: Optional[str] = "all",
) -> CreationGenerateResponse:
    candidate = _creation_candidate(env, draft)
    if not any(str(text or "").strip() for text in candidate.values()):
        raise _creation_error("素材框尚未确认，无法生成通用开头结尾", "no_material")
    target_mode = (target or "all").strip().lower()
    if target_mode not in ("all", "background", "closing"):
        target_mode = "all"
    try:
        if target_mode == "background":
            bg = await asyncio.wait_for(
                render_generic_background(
                    name=env.name,
                    period_start=env.period_start,
                    period_end=env.period_end,
                    source_type=env.source_type,
                    candidate=candidate,
                    industry=env.industry,
                    prompt=prompt,
                    on_delta=on_delta,
                    on_stage=on_stage,
                ),
                timeout=CREATION_GENERATE_TIMEOUT_SECONDS,
            )
            return CreationGenerateResponse(
                stage="generic_paragraph",
                generic_background=bg,
                text=bg,
            )
        elif target_mode == "closing":
            cl = await asyncio.wait_for(
                render_generic_closing(
                    name=env.name,
                    period_start=env.period_start,
                    period_end=env.period_end,
                    source_type=env.source_type,
                    candidate=candidate,
                    industry=env.industry,
                    prompt=prompt,
                    on_delta=on_delta,
                    on_stage=on_stage,
                ),
                timeout=CREATION_GENERATE_TIMEOUT_SECONDS,
            )
            return CreationGenerateResponse(
                stage="generic_paragraph",
                generic_closing=cl,
                text=cl,
            )
        else:
            bg = await asyncio.wait_for(
                render_generic_background(
                    name=env.name,
                    period_start=env.period_start,
                    period_end=env.period_end,
                    source_type=env.source_type,
                    candidate=candidate,
                    industry=env.industry,
                    prompt=prompt,
                    on_delta=on_delta,
                    on_stage=on_stage,
                ),
                timeout=CREATION_GENERATE_TIMEOUT_SECONDS,
            )
            cl = await asyncio.wait_for(
                render_generic_closing(
                    name=env.name,
                    period_start=env.period_start,
                    period_end=env.period_end,
                    source_type=env.source_type,
                    candidate=candidate,
                    industry=env.industry,
                    prompt=prompt,
                    on_delta=on_delta,
                    on_stage=on_stage,
                ),
                timeout=CREATION_GENERATE_TIMEOUT_SECONDS,
            )
            combined = f"{bg}\n\n{cl}".strip()
            return CreationGenerateResponse(
                stage="generic_paragraph",
                generic_background=bg,
                generic_closing=cl,
                text=combined,
            )
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail={"reason": "model_timeout"})
    except ValueError:
        raise HTTPException(status_code=502, detail={"reason": "model_error"})


async def _run_creation_generate(
    env: ProjectEnv,
    draft: Dict[str, Any],
    stage: str,
    prompt: Optional[str],
    on_delta: Optional[Any] = None,
    on_stage: Optional[Any] = None,
    target: Optional[str] = "all",
) -> CreationGenerateResponse:
    """单框生成 runner（同步/流式共用主体；同步不传钩子=原路径）。"""
    if stage == "generic_paragraph":
        return await _generate_creation_generic(
            env, draft, prompt, on_delta, on_stage, target=target
        )
    _check_creation_channel(env, draft, stage)
    ctx = _creation_render_ctx(env, draft, stage, user_prompt=prompt)
    if stage == "background":
        box = await _render_creation_box(
            render_creation_background(ctx, on_delta=on_delta, on_stage=on_stage)
        )
        result = CreationGenerateResponse(stage=stage, text=box.text.strip())
        if ctx["kind"] in ("keywords", "prd"):
            result.my_role = box.my_role.strip()
        return result
    if stage == "tech_stack":
        return await _generate_creation_tech_stack(env, ctx, on_delta, on_stage)
    if stage == "tuning_process":
        tuning_box = await _render_creation_box(
            render_creation_tuning(ctx, on_delta=on_delta, on_stage=on_stage)
        )
        return CreationGenerateResponse(stage=stage, text=tuning_box.text.strip())
    problems_box = await _render_creation_box(
        render_creation_problems(ctx, on_delta=on_delta, on_stage=on_stage)
    )
    return CreationGenerateResponse(stage=stage, text=problems_box.text.strip())


@router.post(
    "/project-envs/{env_id}/creation/{stage}/generate",
    response_model=CreationGenerateResponse,
)
async def generate_creation_box(
    env_id: str, stage: str, request: Optional[CreationGenerateRequest] = None
):
    """Stateless single-box draft（不落库）：用户编辑后经 save 确认。
    request 可选（无 body 兼容旧调用方），prompt 仅影响本次生成。"""
    try:
        env = await _get_env_or_404(env_id)
        if stage not in CREATION_STAGES:
            raise _creation_error("stage 必须是五个素材框之一", "invalid_stage")
        # fail-fast：prompt 超限先于 409 状态守卫报错
        prompt = _clean_creation_prompt(request.prompt if request else None)
        target = (
            (request.target if request and request.target else "all").strip().lower()
        )
        draft = _require_creation_env(env)
        _reject_creation_task_running(env_id, stage)
        return await _run_creation_generate(env, draft, stage, prompt, target=target)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error generating creation box {stage} for {env_id}: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error generating creation box: {e}"
        )


async def _run_creation_regenerate(
    env: ProjectEnv,
    draft: Dict[str, Any],
    mode: str,
    prompt: Optional[str],
    next_round: int,
    on_delta: Optional[Any] = None,
    on_stage: Optional[Any] = None,
) -> CreationCardsRegenerateResponse:
    """补卡/换血 runner（同步/流式共用主体）。next_round=本次成功后的轮次
    值（两侧都是成功才计入），新卡 round 标记与 rounds_used 都用它。"""
    ctx = _creation_render_ctx(env, draft, "tech_stack", user_prompt=prompt)
    stored_cards = list(
        ((draft.get("boxes") or {}).get("tech_stack") or {}).get("cards") or []
    )
    if not stored_cards:
        # 无存量卡：等同首次 generate（normal 全量）
        cards_draft = await _render_creation_box(
            render_creation_cards(
                ctx, [], "normal", on_delta=on_delta, on_stage=on_stage
            )
        )
        cards, dropped = _harden_cards(
            [card.model_dump() for card in cards_draft.cards],
            env.period_start or "",
        )
        for card in cards:
            card["selected"] = True
            card["round"] = 0
        paragraph_box = await _render_creation_box(
            render_creation_paragraph(ctx, cards, on_delta=on_delta, on_stage=on_stage)
        )
        return CreationCardsRegenerateResponse(
            cards=cards,
            paragraph=paragraph_box.text.strip(),
            dropped=dropped,
            rounds_used=next_round,
        )

    existing_names = [str(card.get("name") or "") for card in stored_cards]
    cards_draft = await _render_creation_box(
        render_creation_cards(
            ctx, existing_names, mode, on_delta=on_delta, on_stage=on_stage
        )
    )
    new_cards, dropped = _harden_cards(
        [card.model_dump() for card in cards_draft.cards],
        env.period_start or "",
        existing=existing_names,
    )
    for card in new_cards:
        card["selected"] = True
        card["round"] = next_round
    cards = stored_cards + new_cards
    paragraph: Optional[str] = None
    if mode == "polish":
        selected = [card for card in cards if card.get("selected", True)]
        paragraph_box = await _render_creation_box(
            render_creation_paragraph(
                ctx, selected, on_delta=on_delta, on_stage=on_stage
            )
        )
        paragraph = paragraph_box.text.strip()
    return CreationCardsRegenerateResponse(
        cards=cards,
        paragraph=paragraph,
        dropped=dropped,
        rounds_used=next_round,
    )


def _check_creation_regen_budget(draft: Dict[str, Any]) -> int:
    """上限检查前置；返回本次成功后的轮次值。"""
    rounds = int(draft.get("regen_rounds") or 0)
    if rounds >= CREATION_REGEN_MAX_ROUNDS:
        raise _creation_error(
            f"重生成次数已达上限（{CREATION_REGEN_MAX_ROUNDS} 次）",
            "regen_rounds_exceeded",
        )
    return rounds + 1


@router.post(
    "/project-envs/{env_id}/creation/tech_stack/regenerate",
    response_model=CreationCardsRegenerateResponse,
)
async def regenerate_creation_tech_stack(
    env_id: str, request: CreationCardsRegenerateRequest
):
    """more=增量补卡（≤4 张新卡，round 标记高亮）；polish=换血（≤4 张 +
    覆盖全部选中卡的新 paragraph）。存量卡不动。"""
    try:
        env = await _get_env_or_404(env_id)
        if request.mode not in ("more", "polish"):
            raise _creation_error("mode 必须是 more 或 polish", "invalid_mode")
        # fail-fast：prompt 超限先于 409 状态守卫报错（对齐 generate）
        prompt = _clean_creation_prompt(request.prompt)
        draft = _require_creation_env(env)
        _check_creation_channel(env, draft, "tech_stack")
        next_round = _check_creation_regen_budget(draft)
        _reject_creation_task_running(env_id, "tech_stack")
        response = await _run_creation_regenerate(
            env, draft, request.mode, prompt, next_round
        )
        # 成功才计数（ADR-023）：失败/超时不扣轮次；随结果一次 save 落
        # regen_rounds，锁内重取 env 避免整对象写回归并期间落库的其他框
        async with _creation_env_lock(env_id):
            env2 = await _get_env_or_404(env_id)
            draft2 = _creation_draft(env2)
            draft2["regen_rounds"] = next_round
            env2.creation_draft = draft2
            await env2.save()
        return response
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error regenerating creation tech stack for {env_id}: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error regenerating creation tech stack: {e}"
        )


async def _run_creation_paragraph(
    env: ProjectEnv,
    draft: Dict[str, Any],
    cards: List[Dict[str, Any]],
    prompt: Optional[str],
    on_delta: Optional[Any] = None,
    on_stage: Optional[Any] = None,
) -> CreationParagraphResponse:
    """描述段落派生 runner：cards 已由调用端 harden。"""
    ctx = _creation_render_ctx(env, draft, "tech_stack", user_prompt=prompt)
    paragraph_box = await _render_creation_box(
        render_creation_paragraph(ctx, cards, on_delta=on_delta, on_stage=on_stage)
    )
    return CreationParagraphResponse(paragraph=paragraph_box.text.strip())


def _harden_paragraph_request_cards(
    env: ProjectEnv, request: CreationParagraphRequest
) -> List[Dict[str, Any]]:
    cards, _dropped = _harden_cards(
        list(request.cards or []),
        env.period_start or "",
        cap=CREATION_CARDS_SAVE_MAX,
    )
    if not cards:
        raise _creation_error("至少需要一张有效技术栈卡片", "no_cards")
    return cards


@router.post(
    "/project-envs/{env_id}/creation/tech_stack/paragraph",
    response_model=CreationParagraphResponse,
)
async def generate_creation_tech_paragraph(
    env_id: str, request: CreationParagraphRequest
):
    """描述段落由选中卡片派生：换选卡片后单独重出段落。"""
    try:
        env = await _get_env_or_404(env_id)
        # fail-fast：prompt 超限先于 409 状态守卫报错（对齐 generate）
        prompt = _clean_creation_prompt(request.prompt)
        draft = _require_creation_env(env)
        _check_creation_channel(env, draft, "tech_stack")
        cards = _harden_paragraph_request_cards(env, request)
        _reject_creation_task_running(env_id, "tech_stack")
        return await _run_creation_paragraph(env, draft, cards, prompt)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error generating creation tech paragraph for {env_id}: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error generating creation tech paragraph: {e}"
        )


def _reject_creation_conflict(env_id: str, stage: str, action: str) -> None:
    """注册表异 action 在途 → 409（同 action 在途已在端点里提前返回回放流）。"""
    running = llm_task_registry.running_action(_creation_task_key(env_id, stage))
    if running is not None and running != action:
        raise _creation_error(
            "该素材框正在生成中", "generation_in_progress", status_code=409
        )


def _attach_creation_stream(env_id: str, stage: str) -> Any:
    """attach_only=true 的公共分支：在途（任意 action）→回放流；否则 409。"""
    entry = llm_task_registry.attach(_creation_task_key(env_id, stage))
    if entry is None:
        raise _creation_error(
            "该素材框当前没有生成中的任务", "not_running", status_code=409
        )
    return sse_response(task_event_stream(entry))


@router.post("/project-envs/{env_id}/creation/{stage}/generate/stream")
async def generate_creation_box_stream(
    env_id: str,
    stage: str,
    request: Optional[CreationGenerateRequest] = None,
    attach_only: bool = Query(False),
):
    """generate 的 SSE 孪生端点（事件语法：begin/stage/delta/complete|error，
    complete.result=同步端点响应同形）。任务由注册表持有：断连不取消，
    服务端跑完落库为已生成未确认（重建 box dict 去掉 confirmed_at）——与
    ruankao 流的断连取消语义刻意相反。"""
    env = await _get_env_or_404(env_id)
    key = _creation_task_key(env_id, stage)
    if attach_only:
        return _attach_creation_stream(env_id, stage)
    # 同 action 在途 → 直接 attach 回放（忽略 body）
    if llm_task_registry.running_action(key) == "generate":
        attached = llm_task_registry.attach(key)
        assert attached is not None
        return sse_response(task_event_stream(attached))
    # 全部校验在任务启动前（普通 JSON 错误）
    if stage not in CREATION_STAGES:
        raise _creation_error("stage 必须是五个素材框之一", "invalid_stage")
    prompt = _clean_creation_prompt(request.prompt if request else None)
    target = (request.target if request and request.target else "all").strip().lower()
    draft = _require_creation_env(env)
    if stage != "generic_paragraph":
        _check_creation_channel(env, draft, stage)
    _reject_creation_conflict(env_id, stage, "generate")

    async def _persist(env2: ProjectEnv, response: CreationGenerateResponse) -> None:
        draft2 = _creation_draft(env2)
        boxes = dict(draft2.get("boxes") or {})
        if stage == "tech_stack":
            boxes["tech_stack"] = {
                "cards": response.cards or [],
                "paragraph": response.paragraph or "",
            }
        elif stage == "generic_paragraph":
            old_box = dict(boxes.get("generic_paragraph") or {})
            bg = response.generic_background or old_box.get("generic_background") or ""
            cl = response.generic_closing or old_box.get("generic_closing") or ""
            combined_text = (
                f"{bg}\n\n{cl}".strip()
                if (bg and cl)
                else (bg or cl or response.text or old_box.get("text") or "")
            )
            boxes["generic_paragraph"] = {
                "text": combined_text,
                "generic_background": bg or None,
                "generic_closing": cl or None,
                **({"prompt": prompt} if prompt else {}),
            }
        else:
            boxes[stage] = {
                "text": response.text or "",
                **({"prompt": prompt} if prompt else {}),
            }
        draft2["boxes"] = boxes
        if stage == "background" and response.my_role:
            draft2["my_role"] = response.my_role.strip()[:4000]
        env2.creation_draft = draft2
        await env2.save()

    def _factory(entry: Any) -> Coroutine[Any, Any, None]:
        async def _task() -> None:
            entry.emit_stage("preparing")
            await _creation_task_body(
                entry,
                env_id,
                _run_creation_generate(
                    env,
                    draft,
                    stage,
                    prompt,
                    on_delta=entry.emit_delta,
                    on_stage=entry.emit_stage,
                    target=target,
                ),
                _persist,
            )

        return _task()

    entry = llm_task_registry.start(key, "generate", _factory)
    return sse_response(task_event_stream(entry))


@router.post("/project-envs/{env_id}/creation/tech_stack/regenerate/stream")
async def regenerate_creation_tech_stack_stream(
    env_id: str,
    request: CreationCardsRegenerateRequest,
    attach_only: bool = Query(False),
):
    """补卡/换血的 SSE 孪生端点；regen_rounds 成功才计数（增量并入成功落库
    的同一次 env.save，上限检查仍前置）。断连不取消。"""
    env = await _get_env_or_404(env_id)
    key = _creation_task_key(env_id, "tech_stack")
    action = f"regenerate:{request.mode}"
    if attach_only:
        return _attach_creation_stream(env_id, "tech_stack")
    if llm_task_registry.running_action(key) == action:
        attached = llm_task_registry.attach(key)
        assert attached is not None
        return sse_response(task_event_stream(attached))
    if request.mode not in ("more", "polish"):
        raise _creation_error("mode 必须是 more 或 polish", "invalid_mode")
    prompt = _clean_creation_prompt(request.prompt)
    draft = _require_creation_env(env)
    _check_creation_channel(env, draft, "tech_stack")
    next_round = _check_creation_regen_budget(draft)
    _reject_creation_conflict(env_id, "tech_stack", action)

    async def _persist(
        env2: ProjectEnv, response: CreationCardsRegenerateResponse
    ) -> None:
        draft2 = _creation_draft(env2)
        boxes = dict(draft2.get("boxes") or {})
        old_box = boxes.get("tech_stack") or {}
        # more 模式不动段落（response.paragraph 为 None 时沿用存量）
        paragraph = (
            response.paragraph
            if response.paragraph is not None
            else str(old_box.get("paragraph") or "")
        )
        boxes["tech_stack"] = {"cards": response.cards, "paragraph": paragraph}
        draft2["boxes"] = boxes
        draft2["regen_rounds"] = next_round
        env2.creation_draft = draft2
        await env2.save()

    def _factory(entry: Any) -> Coroutine[Any, Any, None]:
        async def _task() -> None:
            entry.emit_stage("preparing")
            await _creation_task_body(
                entry,
                env_id,
                _run_creation_regenerate(
                    env,
                    draft,
                    request.mode,
                    prompt,
                    next_round,
                    on_delta=entry.emit_delta,
                    on_stage=entry.emit_stage,
                ),
                _persist,
            )

        return _task()

    entry = llm_task_registry.start(key, action, _factory)
    return sse_response(task_event_stream(entry))


@router.post("/project-envs/{env_id}/creation/tech_stack/paragraph/stream")
async def generate_creation_tech_paragraph_stream(
    env_id: str,
    request: CreationParagraphRequest,
    attach_only: bool = Query(False),
):
    """段落派生的 SSE 孪生端点；落库 cards=harden 后的请求卡（即用户当前
    选中集）。断连不取消。"""
    env = await _get_env_or_404(env_id)
    key = _creation_task_key(env_id, "tech_stack")
    if attach_only:
        return _attach_creation_stream(env_id, "tech_stack")
    if llm_task_registry.running_action(key) == "paragraph":
        attached = llm_task_registry.attach(key)
        assert attached is not None
        return sse_response(task_event_stream(attached))
    prompt = _clean_creation_prompt(request.prompt)
    draft = _require_creation_env(env)
    _check_creation_channel(env, draft, "tech_stack")
    cards = _harden_paragraph_request_cards(env, request)
    _reject_creation_conflict(env_id, "tech_stack", "paragraph")

    async def _persist(env2: ProjectEnv, response: CreationParagraphResponse) -> None:
        draft2 = _creation_draft(env2)
        boxes = dict(draft2.get("boxes") or {})
        boxes["tech_stack"] = {"cards": cards, "paragraph": response.paragraph}
        draft2["boxes"] = boxes
        env2.creation_draft = draft2
        await env2.save()

    def _factory(entry: Any) -> Coroutine[Any, Any, None]:
        async def _task() -> None:
            entry.emit_stage("preparing")
            await _creation_task_body(
                entry,
                env_id,
                _run_creation_paragraph(
                    env,
                    draft,
                    cards,
                    prompt,
                    on_delta=entry.emit_delta,
                    on_stage=entry.emit_stage,
                ),
                _persist,
            )

        return _task()

    entry = llm_task_registry.start(key, "paragraph", _factory)
    return sse_response(task_event_stream(entry))


@router.post(
    "/project-envs/{env_id}/creation/{stage}/save",
    response_model=CreationStatusResponse,
)
async def save_creation_box(env_id: str, stage: str, request: CreationBoxSaveRequest):
    """确认一个素材框：写入 creation_draft.boxes[stage].confirmed_at。"""
    try:
        if stage not in CREATION_STAGES:
            raise _creation_error("stage 必须是五个素材框之一", "invalid_stage")
        prompt = _clean_creation_prompt(request.prompt)
        # 同框生成在途时不可保存：后台任务随后落库会覆盖这次确认。
        # 守卫先于锁——任务 persist 持锁窗口内直接 409，不排队等锁
        _reject_creation_task_running(env_id, stage)
        # creation_draft 整对象 last-write-wins：get→改→save 全程持锁，
        # 与后台任务落库/finalize 互斥
        async with _creation_env_lock(env_id):
            env = await _get_env_or_404(env_id)
            draft = _require_creation_env(env)
            boxes = dict(draft.get("boxes") or {})
            confirmed_at = datetime.now(timezone.utc).isoformat()
            if stage == "tech_stack":
                cards, _dropped = _harden_cards(
                    list(request.cards or []),
                    env.period_start or "",
                    cap=CREATION_CARDS_SAVE_MAX,
                )
                if not [card for card in cards if card.get("selected", True)]:
                    raise _creation_error("至少选中一张技术栈卡片", "no_selected")
                paragraph = str(request.paragraph or "").strip()
                if not paragraph:
                    raise _creation_error("技术背景描述段落不能为空", "empty_paragraph")
                if len(paragraph) > CREATION_TEXT_MAX_CHARS:
                    raise _creation_error(
                        f"描述段落超过 {CREATION_TEXT_MAX_CHARS} 字符上限",
                        "text_too_long",
                    )
                boxes["tech_stack"] = {
                    "cards": cards,
                    "paragraph": paragraph,
                    "confirmed_at": confirmed_at,
                    # 不传/空白=清除旧值：box dict 整体重建，输入即真相
                    **({"prompt": prompt} if prompt else {}),
                }
            elif stage == "generic_paragraph" and (
                request.generic_background is not None
                or request.generic_closing is not None
            ):
                bg = str(request.generic_background or "").strip()
                cl = str(request.generic_closing or "").strip()
                if not bg or not cl:
                    raise _creation_error("素材框内容不能为空", "empty_text")
                if (
                    len(bg) > CREATION_GENERIC_MAX_CHARS
                    or len(cl) > CREATION_GENERIC_MAX_CHARS
                ):
                    raise _creation_error(
                        f"素材框内容超过 {CREATION_GENERIC_MAX_CHARS} 字符上限",
                        "text_too_long",
                    )
                combined_text = f"{bg}\n\n{cl}".strip()
                boxes["generic_paragraph"] = {
                    "text": combined_text,
                    "generic_background": bg,
                    "generic_closing": cl,
                    "confirmed_at": confirmed_at,
                    **({"prompt": prompt} if prompt else {}),
                }
            else:
                text = str(request.text or "").strip()
                if not text:
                    raise _creation_error("素材框内容不能为空", "empty_text")
                limit = (
                    CREATION_GENERIC_MAX_CHARS
                    if stage == "generic_paragraph"
                    else CREATION_TEXT_MAX_CHARS
                )
                if len(text) > limit:
                    raise _creation_error(
                        f"素材框内容超过 {limit} 字符上限", "text_too_long"
                    )
                boxes[stage] = {
                    "text": text,
                    "confirmed_at": confirmed_at,
                    # 不传/空白=清除旧值：box dict 整体重建，输入即真相
                    **({"prompt": prompt} if prompt else {}),
                }
                if stage == "background":
                    my_role = str(request.my_role or "").strip()
                    if my_role:
                        draft["my_role"] = my_role[:4000]
            draft["boxes"] = boxes
            env.creation_draft = draft
            await env.save()
            return CreationStatusResponse(
                status=env.status, creation_draft=env.creation_draft
            )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error saving creation box {stage} for {env_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error saving creation box: {e}")


@router.post(
    "/project-envs/{env_id}/creation/finalize", response_model=ReverifyResponse
)
async def finalize_creation(env_id: str, request: CreationFinalizeRequest):
    """收口：五框齐 → 写 draft_content(mock)/主字段(real) + tech_cards +
    generic_paragraph，清中间态，进既有验证管线。"""
    try:
        # 任一框在途时不可收口：后台任务的落库会写回已被清掉的 creation_draft。
        # 守卫先于锁——任务 persist 持锁窗口内直接 409，不排队等锁
        _reject_any_creation_task_running(env_id)
        # 主字段写入与 creation_draft 清空同一次 save：get→写→save 持锁，
        # 与后台任务落库/用户 save 互斥
        async with _creation_env_lock(env_id):
            env = await _get_env_or_404(env_id)
            draft = _require_creation_env(env)
            boxes = draft.get("boxes") or {}
            missing = [
                stage
                for stage in CREATION_STAGES
                if not (boxes.get(stage) or {}).get("confirmed_at")
            ]
            if missing:
                raise _creation_error(
                    "仍有素材框未确认，无法收口", "boxes_incomplete", missing=missing
                )
            now = datetime.now(timezone.utc).isoformat()
            my_role = (request.my_role or "").strip() or str(
                draft.get("my_role") or ""
            ).strip()
            background = str((boxes.get("background") or {}).get("text") or "")
            tech_background = str(
                (boxes.get("tech_stack") or {}).get("paragraph") or ""
            )
            tuning = str((boxes.get("tuning_process") or {}).get("text") or "")
            problems = str((boxes.get("problems_solutions") or {}).get("text") or "")
            selected_cards = [
                card
                for card in ((boxes.get("tech_stack") or {}).get("cards") or [])
                if card.get("selected", True)
            ]
            if env.source_type == "mock":
                env.draft_content = {
                    "background": background,
                    "tech_background": tech_background,
                    "tuning_process": tuning,
                    "problems_solutions": problems,
                    "my_role": my_role,
                }
            else:
                env.background = background
                env.tech_background = tech_background
                env.tuning_process = tuning
                env.problems_solutions = problems
                env.my_role = my_role or None
            gp_box = dict(boxes.get("generic_paragraph") or {})
            bg = gp_box.get("generic_background")
            cl = gp_box.get("generic_closing")
            legacy_text = gp_box.get("text")
            env.generic_background = bg or None
            env.generic_closing = cl or None
            env.generic_paragraph = (
                f"{bg}\n\n{cl}".strip()
                if (bg and cl)
                else (str(legacy_text or "").strip() or None)
            )
            env.tech_cards = {"items": selected_cards, "generated_at": now}
            # 清中间态但保留 input_source（PRD 种子/用户原文可回看）
            env.creation_draft = {
                "input_source": draft.get("input_source"),
                "finalized_at": now,
            }
            env.status = "pending"
            env.pending_claims = None
            env.verified_snapshot = None
            await env.save()
        job_id = await _submit_verification(
            env, "mock" if env.source_type == "mock" else "material"
        )
        return ReverifyResponse(job_id=job_id)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error finalizing creation for {env_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error finalizing creation: {e}")


def _find_point(run: Dict[str, Any], point_id: str) -> Dict[str, Any]:
    for point in run.get("points") or []:
        if str(point.get("point_id")) == point_id:
            return point
    raise HTTPException(status_code=404, detail=f"Claim point {point_id} not found")


async def _run_or_404(env: ProjectEnv) -> Dict[str, Any]:
    run = await _latest_run(str(env.id))
    if not run:
        raise HTTPException(status_code=404, detail="Verification run not found")
    return run


def _require_claim_state(env: ProjectEnv, point: Dict[str, Any]) -> None:
    if env.status != "needs_review":
        raise HTTPException(
            status_code=409,
            detail=f"Project env status is {env.status}, expected needs_review",
        )
    if point.get("state") != "manual_review":
        raise HTTPException(
            status_code=409,
            detail=f"Claim point state is {point.get('state')}, expected manual_review",
        )


def _sync_pending_claims(env: ProjectEnv, points: List[Dict[str, Any]]) -> bool:
    """Rebuild pending_claims from unresolved points; True when every point is
    in a final state (eligible to promote to verified)."""
    unresolved = [p for p in points if p.get("state") not in FINAL_POINT_STATES]
    env.pending_claims = [
        {
            "point_id": p.get("point_id"),
            "quote": p.get("quote"),
            "field": p.get("field"),
            "reason_code": p.get("manual_reason") or "lanes_failed",
            "lanes_summary": p.get("lanes"),
        }
        for p in unresolved
    ] or None
    return not unresolved


async def _require_run_token_current(env: ProjectEnv, run: Dict[str, Any]) -> None:
    """Fencing for claim outcomes: re-read the env's token right before the
    write — a rotated token means a newer run owns the env and this edit (and
    its full-field env.save) must be rejected, not clobbered."""
    rows = await repo_query(
        "SELECT verification_token FROM project_env WHERE id = $id",
        {"id": ensure_record_id(str(env.id))},
    )
    current = str((rows[0] or {}).get("verification_token") or "") if rows else ""
    if current != str(run.get("token") or ""):
        raise ConflictError("验证状态已变更，请刷新后重试")


async def _persist_claim_outcome(
    env: ProjectEnv, run: Dict[str, Any], points: List[Dict[str, Any]]
) -> bool:
    """Run row first, then env (write ordering mirrors the command side)."""
    await _require_run_token_current(env, run)
    resolved = _sync_pending_claims(env, points)
    if resolved:
        if env.source_type == "mock" and env.draft_content:
            env.promote_draft()
        env.verified_snapshot = env.build_snapshot()
        env.status = "verified"
    await repo_query(
        "UPDATE $run_id SET points = $points, updated = time::now()",
        {"run_id": ensure_record_id(str(run.get("id"))), "points": points},
    )
    await env.save()
    return resolved


def _remove_paragraph(text: str, quote: str) -> Optional[str]:
    """Drop the newline-delimited paragraph containing the quote
    (whitespace-normalized match). Returns the remaining text, "" when the
    field held nothing else (caller maps that to 409), None on no match."""
    if not text or not quote:
        return None
    needle = re.sub(r"\s+", "", quote)
    if not needle:
        return None
    paragraphs = text.split("\n")
    kept = [p for p in paragraphs if needle not in re.sub(r"\s+", "", p)]
    if len(kept) == len(paragraphs):
        return None
    return "\n".join(kept).strip()


def _settle_paragraph_peers(env: ProjectEnv, points: List[Dict[str, Any]]) -> None:
    """A >800-char line is split into several points quoting one physical row;
    removing it strands the still-open peers' quotes, so dismiss them too or
    they can neither be dismissed (502) nor rewritten (quote_drift)."""
    for peer in points:
        if peer.get("state") in FINAL_POINT_STATES:
            continue
        field_text = env.text_for(str(peer.get("field") or ""))
        if _find_verbatim(field_text, str(peer.get("quote") or "")):
            continue
        peer["state"] = "dismissed"
        peer.setdefault("rounds", []).append(
            {
                "round": len(peer.get("rounds", [])) + 1,
                "action": "dismiss",
                "lane_results": {},
                "verdict": "dismissed",
                "note": "removed_with_paragraph",
            }
        )


@router.post(
    "/project-envs/{env_id}/claims/{point_id}/dismiss",
    response_model=ProjectEnvResponse,
)
async def dismiss_claim(env_id: str, point_id: str):
    """Dismiss one manual-review claim: remove its whole supporting paragraph
    from the candidate. Dismissing the last open point promotes the env to
    verified with a refreshed snapshot."""
    try:
        env = await _get_env_or_404(env_id)
        run = await _run_or_404(env)
        point = _find_point(run, point_id)
        _require_claim_state(env, point)

        field = str(point.get("field") or "")
        text = env.text_for(field)
        quote = str(point.get("quote") or "")
        new_text = _remove_paragraph(text, quote)
        if new_text is None:
            raise HTTPException(
                status_code=502, detail="Could not remove the supporting statement"
            )
        if not new_text.strip():
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "该段是字段唯一内容，请改写而非移除",
                    "reason": "only_paragraph",
                },
            )
        env.apply_candidate_text(field, new_text)

        point["state"] = "dismissed"
        point.setdefault("rounds", []).append(
            {
                "round": len(point.get("rounds", [])) + 1,
                "action": "dismiss",
                "lane_results": {},
                "verdict": "dismissed",
            }
        )
        _settle_paragraph_peers(env, run.get("points") or [])
        await _persist_claim_outcome(env, run, run.get("points") or [])
        usage = await _session_usage_by_project_env()
        return _env_response(env, usage)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error dismissing claim {point_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error dismissing claim: {e}")


def _lane_context(env: ProjectEnv) -> Dict[str, Any]:
    return {
        "period_start": env.period_start,
        "period_end": env.period_end,
        "narrative": "\n\n".join(
            f"[{field}]\n{env.text_for(field)}" for field in TEXT_FIELDS
        ),
        "my_role": env.my_role or "",
        "keywords": env.keywords or [],
    }


@router.post(
    "/project-envs/{env_id}/claims/{point_id}/rewrite",
    response_model=RewriteClaimResponse,
)
async def rewrite_claim(env_id: str, point_id: str, request: RewriteClaimRequest):
    """Rewrite one claim with user text, re-verified through the verification
    lanes in parallel (B/C for mock envs — no KB lane). Always 200: fail keeps
    the point in manual_review and returns the lane opinions."""
    try:
        env = await _get_env_or_404(env_id)
        run = await _run_or_404(env)
        point = _find_point(run, point_id)
        _require_claim_state(env, point)

        # mock envs verify without lane A: a fictional project has no KB
        # evidence, so lane B must judge plausibility instead of off_table
        mode = "mock" if env.source_type == "mock" else "material"
        lane_ids = ("B", "C") if mode == "mock" else ("A", "B", "C")
        lane_results = await asyncio.gather(
            *[
                verify_point_lane(
                    lane=lane,
                    quote=request.text,
                    field=str(point.get("field") or ""),
                    context=_lane_context(env),
                    mode=mode,
                )
                for lane in lane_ids
            ]
        )
        lanes = dict(zip(lane_ids, lane_results))

        # R5 pre-screen covers the user's replacement text too: a GA violation
        # fails the point even when the lanes trust it. Undated (off-table)
        # techs no longer bounce — the lanes judge plausibility instead.
        prescreen = await prescreen_point_anchors(
            request.text, str(env.period_start or "")
        )
        point["prescreen"] = prescreen
        if prescreen.get("status") == "fail":
            lanes["B"] = {
                "verdict": "fail",
                "issues": [prescreen.get("message") or "GA after project start"],
                "prescreen": True,
            }

        passed = all(result.get("verdict") == "pass" for result in lanes.values())

        point["lanes"] = lanes
        point.setdefault("rounds", []).append(
            {
                "round": len(point.get("rounds", [])) + 1,
                "action": "user_rewrite",
                "lane_results": lanes,
                "corrected_text": request.text,
                "verdict": "pass" if passed else "fail",
            }
        )

        if passed:
            field = str(point.get("field") or "")
            old_quote = str(point.get("quote") or "")
            text = env.text_for(field)
            if old_quote and old_quote in text:
                env.apply_candidate_text(
                    field, text.replace(old_quote, request.text, 1)
                )
                point["state"] = "rewritten"
            else:
                # passing lanes are worthless if the sentence is not in the
                # material: the fix was never applied, so it stays manual
                point["manual_reason"] = "quote_drift"

        await _persist_claim_outcome(env, run, run.get("points") or [])
        usage = await _session_usage_by_project_env()
        return RewriteClaimResponse(
            passed=passed, lanes=lanes, env=_env_response(env, usage)
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error rewriting claim {point_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error rewriting claim: {e}")


SUGGESTIBLE_REASONS = ("lanes_failed", "exhausted")
# 实测默认 chat 模型出长文要 3 分钟以上，180 会把功能挡死；同步端点仍需有界
SUGGEST_TIMEOUT_SECONDS = 600


@router.post(
    "/project-envs/{env_id}/claims/{point_id}/suggest",
    response_model=SuggestClaimRewriteResponse,
)
async def suggest_claim_rewrite(env_id: str, point_id: str):
    """Stateless AI suggestion for rewriting a failed paragraph; never
    persisted — the user adopts it into the rewrite box or discards it."""
    try:
        env = await _get_env_or_404(env_id)
        run = await _run_or_404(env)
        point = _find_point(run, point_id)
        _require_claim_state(env, point)
        if point.get("manual_reason") not in SUGGESTIBLE_REASONS:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "该验证点不支持 AI 修改建议",
                    "reason": "not_suggestible",
                },
            )
        issues = [
            issue
            for result in (point.get("lanes") or {}).values()
            for issue in result.get("issues", [])
        ]
        try:
            suggestion = await asyncio.wait_for(
                suggest_rewrite(
                    quote=str(point.get("quote") or ""),
                    field=str(point.get("field") or ""),
                    issues=issues,
                    context=_lane_context(env),
                ),
                timeout=SUGGEST_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            raise HTTPException(status_code=504, detail={"reason": "model_timeout"})
        if suggestion is None:
            raise HTTPException(status_code=502, detail={"reason": "model_error"})
        return SuggestClaimRewriteResponse(
            suggestion=suggestion.suggestion, explanation=suggestion.explanation
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error suggesting rewrite for {point_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error suggesting rewrite: {e}")


@router.post(
    "/project-envs/{env_id}/generic-paragraph/generate",
    response_model=GenericParagraphResponse,
)
async def generate_generic_paragraph(env_id: str):
    """Stateless AI draft of the reusable generic paragraph; never persisted —
    the user reviews/edits the text and saves it via PUT."""
    try:
        env = await _get_env_or_404(env_id)
        candidate = env.candidate_fields()
        if not any(str(text or "").strip() for text in candidate.values()):
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "项目素材为空，无法生成通用段落",
                    "reason": "no_material",
                },
            )
        try:
            paragraph = await asyncio.wait_for(
                render_generic_paragraph(
                    name=env.name,
                    period_start=env.period_start,
                    period_end=env.period_end,
                    source_type=env.source_type,
                    candidate=candidate,
                    industry=env.industry,
                ),
                timeout=SUGGEST_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            raise HTTPException(status_code=504, detail={"reason": "model_timeout"})
        except ValueError as e:
            logger.warning(f"Generic paragraph generation failed for {env_id}: {e}")
            raise HTTPException(status_code=502, detail={"reason": "model_error"})
        return GenericParagraphResponse(paragraph=paragraph)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error generating generic paragraph for {env_id}: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error generating generic paragraph: {e}"
        )


@router.post(
    "/project-envs/{env_id}/generic-background/generate",
    response_model=GenericBackgroundResponse,
)
async def generate_generic_background(env_id: str):
    """Stateless AI draft of the generic background (开头); never persisted."""
    try:
        env = await _get_env_or_404(env_id)
        candidate = env.candidate_fields()
        if not any(str(text or "").strip() for text in candidate.values()):
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "项目素材为空，无法生成通用背景",
                    "reason": "no_material",
                },
            )
        try:
            bg = await asyncio.wait_for(
                render_generic_background(
                    name=env.name,
                    period_start=env.period_start,
                    period_end=env.period_end,
                    source_type=env.source_type,
                    candidate=candidate,
                    industry=env.industry,
                ),
                timeout=SUGGEST_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            raise HTTPException(status_code=504, detail={"reason": "model_timeout"})
        except ValueError as e:
            logger.warning(f"Generic background generation failed for {env_id}: {e}")
            raise HTTPException(status_code=502, detail={"reason": "model_error"})
        return GenericBackgroundResponse(generic_background=bg)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error generating generic background for {env_id}: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error generating generic background: {e}"
        )


@router.post(
    "/project-envs/{env_id}/generic-closing/generate",
    response_model=GenericClosingResponse,
)
async def generate_generic_closing(env_id: str):
    """Stateless AI draft of the generic closing (结尾/反思); never persisted."""
    try:
        env = await _get_env_or_404(env_id)
        candidate = env.candidate_fields()
        if not any(str(text or "").strip() for text in candidate.values()):
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "项目素材为空，无法生成通用结尾",
                    "reason": "no_material",
                },
            )
        try:
            cl = await asyncio.wait_for(
                render_generic_closing(
                    name=env.name,
                    period_start=env.period_start,
                    period_end=env.period_end,
                    source_type=env.source_type,
                    candidate=candidate,
                    industry=env.industry,
                ),
                timeout=SUGGEST_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            raise HTTPException(status_code=504, detail={"reason": "model_timeout"})
        except ValueError as e:
            logger.warning(f"Generic closing generation failed for {env_id}: {e}")
            raise HTTPException(status_code=502, detail={"reason": "model_error"})
        return GenericClosingResponse(generic_closing=cl)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error generating generic closing for {env_id}: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error generating generic closing: {e}"
        )


@router.post(
    "/project-envs/{env_id}/generic-dual/generate",
    response_model=GenericDualResponse,
)
async def generate_generic_dual(env_id: str):
    """Stateless AI draft of both generic background and generic closing; never persisted."""
    try:
        env = await _get_env_or_404(env_id)
        candidate = env.candidate_fields()
        if not any(str(text or "").strip() for text in candidate.values()):
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "项目素材为空，无法生成通用双段",
                    "reason": "no_material",
                },
            )
        try:
            bg = await asyncio.wait_for(
                render_generic_background(
                    name=env.name,
                    period_start=env.period_start,
                    period_end=env.period_end,
                    source_type=env.source_type,
                    candidate=candidate,
                    industry=env.industry,
                ),
                timeout=SUGGEST_TIMEOUT_SECONDS,
            )
            cl = await asyncio.wait_for(
                render_generic_closing(
                    name=env.name,
                    period_start=env.period_start,
                    period_end=env.period_end,
                    source_type=env.source_type,
                    candidate=candidate,
                    industry=env.industry,
                ),
                timeout=SUGGEST_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            raise HTTPException(status_code=504, detail={"reason": "model_timeout"})
        except ValueError as e:
            logger.warning(f"Generic dual generation failed for {env_id}: {e}")
            raise HTTPException(status_code=502, detail={"reason": "model_error"})
        return GenericDualResponse(generic_background=bg, generic_closing=cl)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error generating generic dual for {env_id}: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error generating generic dual: {e}"
        )


@router.post(
    "/project-envs/{env_id}/fixed-parts/generate",
    response_model=FixedPartsResponse,
)
async def generate_fixed_parts(env_id: str):
    """Stateless AI draft of the three exam-essay fixed parts (abstract /
    background / closing) as fill-in-the-blank text; never persisted — the
    user reviews/edits and saves into the writing-desk draft. Red line
    (ADR-017): the prompt context is ONLY the ProjectEnv material fields —
    no source retrieval, no notebook context, so marked model essays are
    unreachable by construction."""
    try:
        env = await _get_env_or_404(env_id)
        candidate = env.candidate_fields()
        if not any(str(text or "").strip() for text in candidate.values()):
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "项目素材为空，无法生成固定件",
                    "reason": "no_material",
                },
            )
        try:
            parts = await asyncio.wait_for(
                render_fixed_parts(
                    name=env.name,
                    period_start=env.period_start,
                    period_end=env.period_end,
                    source_type=env.source_type,
                    candidate=candidate,
                    industry=env.industry,
                ),
                timeout=SUGGEST_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            raise HTTPException(status_code=504, detail={"reason": "model_timeout"})
        except ValueError as e:
            logger.warning(f"Fixed parts generation failed for {env_id}: {e}")
            raise HTTPException(status_code=502, detail={"reason": "model_error"})
        return FixedPartsResponse(
            abstract=parts["abstract"],
            background=parts["background"],
            closing=parts["closing"],
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error generating fixed parts for {env_id}: {e}")
        raise HTTPException(
            status_code=500, detail=f"Error generating fixed parts: {e}"
        )
