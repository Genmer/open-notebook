"""Data export/import commands: package notebooks, sources, notes, groups and
their files/vectors into one zip and restore them into another environment.
Format v2 adds model configuration (credential/model/default_models); when the
export scope includes it, credential api_keys are written decrypted (ADR-014
risk accepted by product) and re-encrypted on import with the local
OPEN_NOTEBOOK_ENCRYPTION_KEY. Format v3 adds project environments; format v4
adds the agent table (chat personas); format v5 adds the essay-library
mark and essay-structure tables (软考范文库标记与分段识别结果). Format v6 adds
chat_context_pref and stops writing refers_to.

Key invariants (ADR-011, extended by ADR-014):
- Progress lives in data_transfer_state:{export,import}; surreal-commands has
  no native progress API.
- Writes are inline-id CREATE/RELATE SQL (or UPSERT MERGE for singleton configs),
  never domain save() (Source.save drops embedding progress fields, Note.save
  submits embed jobs).
- Import skips whole records by id for data/edges: existing files, embeddings
  and edges are never touched; singleton config records (content_settings,
  default_prompts, default_models) are safely merged with whitelisted fields.
- Model-configuration conflicts (same id, different content) are decided
  up-front by the caller via model_decisions; undecided conflicts skip.
"""

import asyncio
import hashlib
import json
import os
import re
import time
import zipfile
from contextlib import nullcontext, suppress
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as pkg_version
from typing import (
    Any,
    AsyncIterator,
    ContextManager,
    Dict,
    Iterator,
    List,
    Literal,
    Optional,
    Set,
    Tuple,
)

import numpy as np
from loguru import logger
from pydantic import BaseModel, Field, ValidationError
from surreal_commands import CommandInput, CommandOutput, command
from surrealdb import RecordID

from open_notebook.ai.models import DefaultModels
from open_notebook.config import DATA_FOLDER, UPLOADS_FOLDER
from open_notebook.database.repository import (
    ensure_record_id,
    repo_query,
)
from open_notebook.domain.source_grouping import DEFAULT_VIEW_IDS, ensure_default_views
from open_notebook.exceptions import InvalidInputError
from open_notebook.utils.encryption import (
    decrypt_value,
    encrypt_value,
    get_fernet,
)

# Package-validation errors (bad manifest, unsupported version, illegal member
# name) are permanent ValueErrors; transient DB errors retry safely because
# both commands are idempotent (fresh tmp zip / id-skip semantics).
TRANSFER_RETRY_CONFIG = {
    "max_attempts": 3,
    "wait_strategy": "exponential_jitter",
    "wait_min": 5,
    "wait_max": 60,
    "stop_on": [ValueError],
    "retry_log_level": "warning",
}

FORMAT_VERSION = 6
# v1 packages (data/files only) stay importable; model members in a v1 package
# are a packaging bug and reject the whole import.
SUPPORTED_FORMAT_VERSIONS = (1, 2, 3, 4, 5, 6)
EXPORT_BATCH = 500
WRITE_BATCH = 100
# Per-file skip details kept for the summary; beyond this only the counter
# grows so the state record can't balloon on a badly broken uploads dir.
MAX_SKIPPED_FILE_DETAILS = 100
COPY_CHUNK = 1024 * 1024

EXPORTS_FOLDER = os.path.join(DATA_FOLDER, "exports")

DEFAULT_MAX_IMPORT_UNCOMPRESSED_MB = 4096

# Import write order keeps referenced records (views/groups) ahead of their
# dependents; SurrealDB does not enforce it but logs stay reviewable.
DATA_TABLES = (
    "notebook",
    "transformation",
    "agent",
    "source_view",
    "source_group",
    "source",
    "source_insight",
    "note",
    "source_annotation",
    "model_essay_mark",
    "ruankao_essay_structure",
    "chat_context_pref",
)
# reference (in=source, out=notebook) is the notebook→source membership edge
# (see Notebook.get_sources); artifact = note→notebook (and source_insight→
# notebook via reference as well); source_group_member = source→group.
EDGE_TABLES = ("reference", "artifact", "source_group_member")
# 已退役成员表 = 旧版本的包会带、但本版本既不导出也不读的表。refers_to 只是
# 对话会话的归属边，对话会话本身不在包里，这些行导入后必然被跳过。
RETIRED_MEMBER_TABLES = ("refers_to",)
EMBEDDING_TABLE = "source_embedding"
# Single-record tables living at fixed ids (open_notebook:<table>), not at
# <table>:<key>; export reads them with LIMIT 1 and import MERGEs unconditionally.
CONFIG_TABLES = ("content_settings", "default_prompts", "annotation_settings")
# Model configuration (format v2, ADR-014); default_models is a singleton like
# the CONFIG_TABLES entries, credential/model are regular keyed records.
MODEL_CONFIG_TABLES = ("credential", "model", "default_models")
SINGLETON_TABLES = CONFIG_TABLES + ("default_models",)
# Project environments and their verification detail rows (format v3). Only
# the latest run per env is exported; fencing tokens are whitelisted out on
# both sides so imported needs_review envs stay directly actionable.
PROJECT_ENV_TABLES = ("project_env", "project_env_verification")
# Fork rule: every new project-data table MUST join ALL_TABLES or the
# not-exported list in tests/test_data_transfer_scope.py, which fails otherwise.
ALL_TABLES = (
    DATA_TABLES
    + EDGE_TABLES
    + (EMBEDDING_TABLE,)
    + CONFIG_TABLES
    + MODEL_CONFIG_TABLES
    + PROJECT_ENV_TABLES
)

# The query layer excludes model_usage/command/chat_session/refers_to from
# every export; credential/model are only read for model-config exports
# (include_models/models scope, ADR-014).
SOURCE_EXPORT_COLUMNS = (
    "id, asset, title, topics, full_text, last_viewed_at, embedding_status, "
    "embedding_error, total_chunks, embedded_chunks, created, updated"
)
EMBEDDING_EXPORT_COLUMNS = "id, source, order, content, embedding"

EXPORT_STAGES = {
    "collecting": (0, 10),
    "exporting_tables": (10, 30),
    "copying_files": (40, 25),
    "exporting_embeddings": (65, 25),
    "packaging": (90, 9),
}

# Model-configuration exports have no files/embeddings to move.
EXPORT_STAGES_MODELS = {
    "collecting": (0, 20),
    "exporting_tables": (20, 70),
    "packaging": (90, 9),
}

IMPORT_STAGES = {
    "validating": (0, 8),
    "precheck": (8, 7),
    "metadata": (15, 23),
    "model_config": (38, 2),
    "files": (40, 20),
    "embeddings": (60, 25),
    "relations": (85, 10),
}

# Field whitelist for both directions; keys outside it are dropped on import.
TABLE_FIELDS: Dict[str, Tuple[str, ...]] = {
    "notebook": (
        "name",
        "description",
        "archived",
        "last_viewed_at",
        "created",
        "updated",
    ),
    "source": (
        "asset",
        "title",
        "topics",
        "full_text",
        "last_viewed_at",
        "embedding_status",
        "embedding_error",
        "total_chunks",
        "embedded_chunks",
        "created",
        "updated",
    ),
    "source_insight": (
        "source",
        "insight_type",
        "content",
        "embedding",
        "created",
        "updated",
    ),
    "note": (
        "title",
        "note_type",
        "summary",
        "content",
        "embedding",
        "created",
        "updated",
    ),
    "source_annotation": (
        "source",
        "color",
        "line_style",
        "body",
        "display_position",
        "quote",
        "text_anchor",
        "pdf_anchor",
        "page",
        "start_offset",
        "created",
        "updated",
    ),
    "model_essay_mark": (
        "target_type",
        "source",
        "source_group",
        "created",
        "updated",
    ),
    "ruankao_essay_structure": (
        "source",
        "sections",
        "confidence",
        "created",
        "updated",
    ),
    # folder is NONE for the ungrouped bucket and source_group:__all__ for the
    # whole-notebook view; both may point at no existing row (reads never join).
    "chat_context_pref": (
        "notebook",
        "source",
        "folder",
        "mode",
        "created",
        "updated",
    ),
    "transformation": (
        "name",
        "title",
        "description",
        "prompt",
        "apply_default",
        "model_id",
        "created",
        "updated",
    ),
    # agent.model is a record link that may dangle (execute time falls back
    # to the default model), so imports never validate it against model.
    "agent": (
        "name",
        "system_prompt",
        "description",
        "model",
        "temperature",
        "max_tokens",
        "enabled",
        "sort_order",
        "created",
        "updated",
    ),
    "source_view": ("name", "view_type", "last_classified_at", "created", "updated"),
    "source_group": ("name", "source_view", "parent", "created", "updated"),
    EMBEDDING_TABLE: ("source", "order", "content", "embedding"),
    "content_settings": (
        "default_content_processing_engine_doc",
        "default_content_processing_engine_url",
        "default_embedding_option",
        "auto_delete_files",
        "docling_ocr",
        "docling_formulas",
        "docling_vision",
        "youtube_preferred_languages",
        "chunk_size",
        "chunk_overlap",
        "min_chunk_size",
        "embedding_batch_size",
        "usage_tracking_enabled",
    ),
    "default_prompts": ("transformation_instructions",),
    "annotation_settings": (
        "color_names",
        "updated",
    ),
    "credential": (
        "name",
        "provider",
        "modalities",
        "api_key",
        "base_url",
        "endpoint",
        "api_version",
        "endpoint_llm",
        "endpoint_embedding",
        "endpoint_stt",
        "endpoint_tts",
        "project",
        "location",
        "credentials_path",
        "config",
        "created",
        "updated",
    ),
    "model": (
        "name",
        "provider",
        "type",
        "credential",
        "price_input_per_m",
        "price_output_per_m",
        "price_source",
        "price_matched_key",
        "price_fetched_at",
        "created",
        "updated",
    ),
    "default_models": (
        "default_chat_model",
        "default_transformation_model",
        "large_context_model",
        "default_text_to_speech_model",
        "default_speech_to_text_model",
        "default_embedding_model",
        "default_tools_model",
        "default_qa_model",
    ),
    # Deliberately excluded: verification_token / active_job_id /
    # verification_progress are fencing/runtime state, not user data (the
    # import's pending->failed remap writes a fresh progress object).
    "project_env": (
        "name",
        "background",
        "period_start",
        "period_end",
        "source_type",
        "keywords",
        "industry",
        "tech_background",
        "tuning_process",
        "problems_solutions",
        "my_role",
        "scale",
        "generic_paragraph",
        "generic_background",
        "generic_closing",
        "status",
        "draft_content",
        "verified_snapshot",
        "pending_claims",
        "time_adjusted",
        "ai_assisted",
        "materials",
        "materials_selection",
        "tech_cards",
        "creation_draft",
        "prd_content",
        "prd_filename",
        "created",
        "updated",
    ),
    "project_env_verification": (
        "project_env",
        "mode",
        "status",
        "degraded",
        "llm_calls",
        "summary",
        "points",
        "time_warnings",
        "created",
        "updated",
    ),
}
ASSET_FIELDS = ("file_path", "url", "filename")

RECORD_FIELDS: Dict[str, Set[str]] = {
    "source_insight": {"source"},
    "transformation": {"model_id"},
    "agent": {"model"},
    "source_group": {"source_view", "parent"},
    EMBEDDING_TABLE: {"source"},
    "model": {"credential"},
    "source_annotation": {"source"},
    "model_essay_mark": {"source", "source_group"},
    "ruankao_essay_structure": {"source"},
    "project_env_verification": {"project_env"},
    "chat_context_pref": {"notebook", "source", "folder"},
}
DATETIME_FIELDS = {"created", "updated", "last_viewed_at", "last_classified_at"}

# Business fingerprinting ignores bookkeeping fields; credential api_key is
# compared on the decrypted plaintext (see fingerprint_payload).
FINGERPRINT_EXCLUDED_FIELDS = ("created", "updated")

SOURCE_ID_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

# Zip member whitelist; anything else rejects the whole package (zip-slip etc).
_MEMBER_PATTERNS = (
    re.compile(r"^manifest\.json$"),
    re.compile(r"^data/[a-z_]+\.ndjson$"),
    re.compile(r"^files/[A-Za-z0-9_-]{1,128}/[^/\\]+$"),
)


class ExportDataInput(CommandInput):
    include_files: bool = True
    include_models: bool = False
    scope: Literal["full", "models", "notebooks"] = "full"
    # Only honored for scope="notebooks": the selected notebook ids make up
    # the .onbook-style topic package (sources/notes/insights/embeddings of
    # those notebooks only; shared structures export whole for idempotent
    # re-imports).
    notebook_ids: List[str] = []


class ExportDataOutput(CommandOutput):
    success: bool
    package_path: Optional[str] = None
    package_size_bytes: int = 0
    counts: Dict[str, int] = {}
    files_skipped: int = 0
    skipped_files: List[Dict[str, str]] = []
    duration_seconds: float = 0.0
    processing_time: float = 0.0
    error_message: Optional[str] = None


class ModelImportDecision(BaseModel):
    kind: Literal["credential", "model"]
    id: str
    action: Literal["skip", "overwrite"]


class ImportDataInput(CommandInput):
    package_path: str
    model_decisions: List[ModelImportDecision] = []


class TransferWarning(BaseModel):
    """Structured import warning: stable code + interpolation params so the UI
    can localize it; the raw English text stays in `warnings` as fallback."""

    code: str
    params: Dict[str, Any] = {}


class ImportDataOutput(CommandOutput):
    success: bool
    imported: Dict[str, int] = {}
    skipped: Dict[str, int] = {}
    warnings: List[str] = []
    warning_codes: List[TransferWarning] = []
    duration_seconds: float = 0.0
    processing_time: float = 0.0
    error_message: Optional[str] = None


class TransferWarningCollector:
    """Accumulates import warnings as raw text plus structured codes in parallel."""

    def __init__(self) -> None:
        self.messages: List[str] = []
        self.codes: List[TransferWarning] = []

    def add(self, code: str, message: str, **params: Any) -> None:
        self.messages.append(message)
        self.codes.append(TransferWarning(code=code, params=params))


class ManifestFileEntry(BaseModel):
    sha256: str
    size: int


class ManifestEmbedding(BaseModel):
    model_id: Optional[str] = None
    dominant_dimension: Optional[int] = None


class PackageManifest(BaseModel):
    format_version: int
    app_version: str = "unknown"
    exported_at: Optional[str] = None
    package_type: Literal["full", "models"] = "full"
    embedding: ManifestEmbedding = Field(default_factory=ManifestEmbedding)
    counts: Dict[str, int] = Field(default_factory=dict)
    files: Dict[str, ManifestFileEntry] = Field(default_factory=dict)


def get_command_id(input_data: CommandInput) -> str:
    if input_data.execution_context:
        return str(input_data.execution_context.command_id)
    return "unknown"


def _rid_sql(record_id: RecordID) -> str:
    """Render a RecordID as safe SQL text (angle quoting covers keys SurrealDB
    would not parse bare)."""
    key = str(record_id.id)
    table = str(record_id.table_name)
    if not re.fullmatch(r"[A-Za-z0-9_]+", key):
        key = f"⟨{key}⟩"
    return f"{table}:{key}"


async def set_transfer_state(
    kind: str,
    stage: str,
    percent: int,
    message: str = "",
    error: Optional[str] = None,
    command_id: Optional[str] = None,
    result: Optional[Dict[str, Any]] = None,
    detail: Optional[Dict[str, Any]] = None,
    stages: Optional[Dict[str, Dict[str, Any]]] = None,
    reset: bool = False,
) -> None:
    """Best-effort progress write; a failure here must not kill the job."""
    # SET assigns each field wholesale; repo_upsert's MERGE would deep-merge
    # nested objects, leaving stale keys inside a fresh result (e.g. an empty
    # imported dict from a no-op rerun keeping the previous run's counts).
    assignments = ["kind = $kind", "progress = $progress"]
    progress = {
        "stage": stage,
        "percent": percent,
        "message": message,
        "error": error,
    }
    if detail is not None:
        progress["detail"] = detail
    if stages is not None:
        progress["stages"] = stages
    params: Dict[str, Any] = {
        "target": ensure_record_id(f"data_transfer_state:{kind}"),
        "kind": kind,
        "progress": progress,
    }
    if reset:
        # 新任务排队时必须清掉上一个任务的 command_id/result，否则任务进程
        # 接手前状态接口会拿旧任务答 completed 并附上旧汇总。
        assignments.append("command_id = NONE")
        assignments.append("result = NONE")
    else:
        if command_id:
            assignments.append("command_id = $command_id")
            params["command_id"] = command_id
        if result is not None:
            assignments.append("result = $result")
            params["result"] = result
    try:
        await repo_query(f"UPSERT $target SET {', '.join(assignments)}", params)
    except Exception as e:
        logger.warning(f"Failed to update data_transfer_state:{kind}: {e}")


def _stage_percent(
    stages: Dict[str, Tuple[int, int]], stage: str, done: int, total: int
) -> int:
    base, span = stages[stage]
    if total <= 0:
        return base
    return base + int(span * done / total)


def _app_version() -> str:
    try:
        return pkg_version("open-notebook")
    except PackageNotFoundError:
        return "unknown"


def _max_import_uncompressed_bytes() -> int:
    raw = os.environ.get("OPEN_NOTEBOOK_MAX_IMPORT_UNCOMPRESSED_MB", "").strip()
    try:
        mb = float(raw) if raw else DEFAULT_MAX_IMPORT_UNCOMPRESSED_MB
    except ValueError:
        mb = DEFAULT_MAX_IMPORT_UNCOMPRESSED_MB
    if mb <= 0:
        mb = DEFAULT_MAX_IMPORT_UNCOMPRESSED_MB
    return int(mb * 1024 * 1024)


async def _current_embedding_model_id() -> Optional[str]:
    try:
        defaults = await DefaultModels.get_instance()
        return defaults.default_embedding_model or None
    except Exception as e:
        logger.warning(f"Could not read default embedding model: {e}")
        return None


def _file_sha256(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def mask_secret(value: Optional[str]) -> Optional[str]:
    """UI-safe api_key preview; absent or short values carry no preview."""
    if not value:
        return None
    if len(value) < 8:
        return "***"
    return "***" + value[-4:]


def fingerprint_payload(
    table: str,
    row: Dict[str, Any],
    api_key_plain: Optional[str] = None,
) -> Dict[str, Any]:
    """Business fields of a row (id/created/updated excluded), normalized for
    comparison. credential api_key must arrive decrypted: pass api_key_plain
    for rows where it is known (export/import paths decrypt it anyway);
    without it, a set api_key is decrypted here (ValueError propagates)."""
    fields: Dict[str, Any] = {}
    for key in TABLE_FIELDS[table]:
        if key in FINGERPRINT_EXCLUDED_FIELDS:
            continue
        value = row.get(key)
        if key == "api_key" and table == "credential":
            if api_key_plain is not None:
                value = api_key_plain
            elif value:
                value = decrypt_value(str(value))
        elif key in RECORD_FIELDS.get(table, set()) and value is not None:
            value = str(value)
        fields[key] = value
    return fields


def record_fingerprint(
    table: str,
    row: Dict[str, Any],
    api_key_plain: Optional[str] = None,
) -> str:
    payload = fingerprint_payload(table, row, api_key_plain)
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


async def _count_table(
    table: str, where: str = "", params: Optional[Dict[str, Any]] = None
) -> int:
    where_sql = f" WHERE {where}" if where else ""
    rows = await repo_query(
        f"SELECT VALUE count() FROM {table}{where_sql} GROUP ALL", params
    )
    if not rows:
        return 0
    first = rows[0]
    if isinstance(first, dict):
        return int(first.get("count") or 0)
    return int(first)


async def _resolve_notebook_scope_ids(notebook_ids: List[str]) -> List[str]:
    """Validate scope="notebooks" ids and normalize to full record ids.

    Reuses the domain resolver (malformed id -> InvalidInputError, unknown
    notebook -> NotFoundError) so a typo fails the export loudly instead of
    producing a silently empty package.
    """
    from open_notebook.domain.notebook import resolve_notebook_scope

    return await resolve_notebook_scope(list(notebook_ids))


def _notebook_scope_filters(
    notebooks: List[str], sources: List[str], notes: List[str]
) -> Dict[str, Tuple[str, Dict[str, Any]]]:
    """Per-table WHERE clauses restricting an export to the selected notebooks.

    Shared, idempotently-reimported structures (transformation, source_view,
    source_group, config/model tables) stay unfiltered on purpose: a topic
    package must still carry them so a restore into an empty database works,
    and importing into a populated one skips them by id.
    """
    notebook_rids = [ensure_record_id(v) for v in notebooks]
    source_rids = [ensure_record_id(v) for v in sources]
    note_rids = [ensure_record_id(v) for v in notes]
    filters: Dict[str, Tuple[str, Dict[str, Any]]] = {
        "notebook": ("id IN $notebooks", {"notebooks": notebook_rids}),
        "source": ("id IN $sources", {"sources": source_rids}),
        "note": ("id IN $notes", {"notes": note_rids}),
        "source_insight": ("source IN $sources", {"sources": source_rids}),
        EMBEDDING_TABLE: ("source IN $sources", {"sources": source_rids}),
        # personal reading marks follow their source into the topic package
        "source_annotation": ("source IN $sources", {"sources": source_rids}),
        # 分段识别结果跟来源走；范文库标记是全局红线状态，来源级标记跟
        # 来源、文件夹级标记整表带走（restore 到空库时不缺引用）
        "ruankao_essay_structure": ("source IN $sources", {"sources": source_rids}),
        "model_essay_mark": (
            "(source IN $sources) OR (target_type = 'source_group')",
            {"sources": source_rids},
        ),
        # 对话上下文偏好按笔记本带走，不检查行里的来源、文件夹是否还在
        "chat_context_pref": ("notebook IN $notebooks", {"notebooks": notebook_rids}),
        # membership edges: keep only the pairs owned by the selection
        "artifact": ("out IN $notebooks", {"notebooks": notebook_rids}),
        "reference": ("out IN $notebooks", {"notebooks": notebook_rids}),
        "source_group_member": ("in IN $sources", {"sources": source_rids}),
    }
    return filters


async def _fetch_record_row(table: str) -> Optional[Dict[str, Any]]:
    rows = await repo_query(f"SELECT * FROM open_notebook:{table} LIMIT 1")
    return rows[0] if rows else None


async def _iter_paged(
    columns: str,
    table: str,
    where: str = "",
    base_params: Optional[Dict[str, Any]] = None,
) -> AsyncIterator[Dict[str, Any]]:
    """Keyset pagination (RecordID comparison, verified on SurrealDB 2.6.5)."""
    last: Optional[RecordID] = None
    while True:
        params = dict(base_params or {})
        clauses = [where] if where else []
        if last is not None:
            clauses.append("id > $last")
            params["last"] = last
        params["limit"] = EXPORT_BATCH
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = (
            await repo_query(
                f"SELECT {columns} FROM {table}{where_sql} ORDER BY id LIMIT $limit",
                params,
            )
            or []
        )
        for row in rows:
            yield row
        if len(rows) < EXPORT_BATCH:
            return
        last = ensure_record_id(str(rows[-1]["id"]))


def _export_row(table: str, row: Dict[str, Any]) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"id": str(row.get("id"))}
    allowed = TABLE_FIELDS[table]
    for key, value in row.items():
        if key != "id" and key in allowed:
            payload[key] = value
    return payload


def _write_ndjson_line(member: Any, payload: Dict[str, Any]) -> None:
    member.write((json.dumps(payload, default=str) + "\n").encode("utf-8"))


@command("export_data", app="open_notebook", retry=TRANSFER_RETRY_CONFIG)
async def export_data_command(input_data: ExportDataInput) -> ExportDataOutput:
    start = time.time()
    cmd_id = get_command_id(input_data)
    models_scope = input_data.scope == "models"
    notebooks_scope = input_data.scope == "notebooks"
    include_models = models_scope or input_data.include_models
    include_files = input_data.include_files and not models_scope
    stages = EXPORT_STAGES_MODELS if models_scope else EXPORT_STAGES
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    prefix = (
        "open_notebook_models"
        if models_scope
        else "open_notebook_topic"
        if notebooks_scope
        else "open_notebook_export"
    )
    filename = f"{prefix}_{ts}.zip"
    tmp_path = os.path.join(EXPORTS_FOLDER, f".export_{ts}.zip.tmp")
    final_path = os.path.join(EXPORTS_FOLDER, filename)

    counts: Dict[str, int] = {}
    files_manifest: Dict[str, Dict[str, Any]] = {}
    file_refs: List[Tuple[str, str]] = []  # (source id key, absolute file path)
    files_skipped = 0
    skipped_files: List[Dict[str, str]] = []
    lengths: List[int] = []
    decrypted_keys: Dict[str, str] = {}  # credential id -> plaintext api_key

    # Notebook-scope selection: which records belong to the chosen topic
    # packages. Resolved up front so counting and exporting share one filter
    # set (and a bad id fails before any package bytes are written).
    scope_filters: Dict[str, Tuple[str, Dict[str, Any]]] = {}
    if notebooks_scope:
        selected_notebooks = await _resolve_notebook_scope_ids(input_data.notebook_ids)
        if not selected_notebooks:
            raise InvalidInputError(
                "scope='notebooks' requires at least one notebook id"
            )
        selected_sources = [
            # The notebook→source membership edge is `reference` (in=source,
            # out=notebook — see Notebook.get_sources); refers_to is only the
            # chat-session citation edge. SELECT VALUE yields bare values.
            str(r)
            for r in await repo_query(
                "SELECT VALUE in FROM reference WHERE out IN $notebooks",
                {"notebooks": [ensure_record_id(v) for v in selected_notebooks]},
            )
            or []
            if r is not None
        ]
        selected_notes = [
            str(r)
            for r in await repo_query(
                "SELECT VALUE in FROM artifact WHERE out IN $notebooks",
                {"notebooks": [ensure_record_id(v) for v in selected_notebooks]},
            )
            or []
            if r is not None
        ]
        scope_filters = _notebook_scope_filters(
            selected_notebooks, selected_sources, selected_notes
        )

    # Per-stage last detail kept in the state record so the UI can render
    # result stats on finished stage rows, surviving page refreshes.
    stage_stats: Dict[str, Dict[str, Any]] = {}

    async def report(
        stage: str,
        percent: int,
        message: str = "",
        detail: Optional[Dict[str, Any]] = None,
        **kw: Any,
    ) -> None:
        if detail:
            stage_stats[stage] = dict(detail)
        await set_transfer_state(
            "export", stage, percent, message, stages=stage_stats, **kw
        )

    # project_env data rides only in full packages: topic packages describe
    # notebooks, model packages describe credentials/models.
    project_env_scope = not models_scope and not notebooks_scope
    counted_tables: Tuple[str, ...] = DATA_TABLES + EDGE_TABLES + (EMBEDDING_TABLE,)
    if not models_scope:
        counted_tables += CONFIG_TABLES
    if include_models:
        counted_tables += MODEL_CONFIG_TABLES
    if project_env_scope:
        counted_tables += PROJECT_ENV_TABLES
    if models_scope:
        export_tables: Tuple[str, ...] = ("credential", "model")
    else:
        export_tables = DATA_TABLES + EDGE_TABLES
        if include_models:
            export_tables += ("credential", "model")
        if project_env_scope:
            # only the env table goes through the generic paged loop; its
            # verification runs are exported latest-per-env further below
            export_tables += ("project_env",)
    singleton_tables: Tuple[str, ...] = (
        ("default_models",)
        if models_scope
        else CONFIG_TABLES + (("default_models",) if include_models else ())
    )

    await report("starting", 0, command_id=cmd_id)
    try:
        await asyncio.to_thread(os.makedirs, EXPORTS_FOLDER, exist_ok=True)

        await report("collecting", stages["collecting"][0])
        for i, table in enumerate(counted_tables):
            if table in SINGLETON_TABLES:
                counts[table] = 1 if await _fetch_record_row(table) else 0
            else:
                nb_where, nb_params = scope_filters.get(table, ("", None))
                counts[table] = await _count_table(table, nb_where, nb_params)
            await report(
                "collecting",
                _stage_percent(stages, "collecting", i + 1, len(counted_tables)),
                f"Collecting metadata (tables {i + 1}/{len(counted_tables)})",
                detail={
                    "table": table,
                    "current": i + 1,
                    "total": len(counted_tables),
                },
            )

        if include_models:
            # api_keys enter the package as plaintext, so every credential must
            # decrypt here or the whole export fails before anything is written.
            await report(
                "collecting",
                stages["collecting"][0] + stages["collecting"][1],
                "Checking credential decryption",
            )
            for row in await repo_query("SELECT * FROM credential") or []:
                raw = row.get("api_key")
                if not raw:
                    continue
                try:
                    decrypted_keys[str(row.get("id"))] = decrypt_value(str(raw))
                except ValueError as e:
                    raise ValueError(
                        f"Credential {row.get('id')} ({row.get('name')}) could not "
                        f"be decrypted with the current OPEN_NOTEBOOK_ENCRYPTION_KEY"
                    ) from e

        with zipfile.ZipFile(
            tmp_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6
        ) as zf:
            await report("exporting_tables", stages["exporting_tables"][0])
            exported_env_ids: List[str] = []
            for i, table in enumerate(export_tables):
                if table == "source":
                    columns = SOURCE_EXPORT_COLUMNS
                    where, params = scope_filters.get("source", ("", None))
                elif table == "source_view":
                    columns = "*"
                    where = "id NOT IN $defaults"
                    params = {
                        "defaults": [ensure_record_id(v) for v in DEFAULT_VIEW_IDS]
                    }
                else:
                    columns = "*"
                    where, params = scope_filters.get(table, ("", None))
                columns = "id, in, out" if table in EDGE_TABLES else columns
                written = 0
                with zf.open(f"data/{table}.ndjson", "w") as member:
                    async for row in _iter_paged(columns, table, where, params):
                        written += 1
                        if table in EDGE_TABLES:
                            payload = {
                                "in": str(row.get("in")),
                                "out": str(row.get("out")),
                            }
                        else:
                            payload = _export_row(table, row)
                            if table == "source":
                                asset = row.get("asset")
                                file_path = (
                                    asset.get("file_path", "").strip()
                                    if isinstance(asset, dict)
                                    else ""
                                )
                                if file_path:
                                    rid = ensure_record_id(str(row["id"]))
                                    file_refs.append((str(rid.id), file_path))
                            elif table == "credential":
                                plain = decrypted_keys.get(str(row.get("id")))
                                if plain is not None:
                                    payload["api_key"] = plain
                            elif table == "project_env":
                                exported_env_ids.append(str(row.get("id")))
                        _write_ndjson_line(member, payload)
                # counts must describe the package contents, not the source
                # table (source_view rows are filtered down on export).
                counts[table] = written
                await report(
                    "exporting_tables",
                    _stage_percent(
                        stages, "exporting_tables", i + 1, len(export_tables)
                    ),
                    f"Exporting {table} ({i + 1}/{len(export_tables)})",
                    detail={
                        "table": table,
                        "current": i + 1,
                        "total": len(export_tables),
                        "rows": written,
                    },
                )

            if project_env_scope:
                # Verification detail: only the latest run per exported env
                # enters the package — older runs are history whose fencing
                # token is stale anyway.
                written_runs = 0
                with zf.open(f"data/{PROJECT_ENV_TABLES[1]}.ndjson", "w") as member:
                    for env_id_str in exported_env_ids:
                        run_rows = await repo_query(
                            "SELECT * FROM project_env_verification "
                            "WHERE project_env = $id ORDER BY created DESC LIMIT 1",
                            {"id": ensure_record_id(env_id_str)},
                        )
                        for run_row in run_rows or []:
                            _write_ndjson_line(
                                member,
                                _export_row("project_env_verification", run_row),
                            )
                            written_runs += 1
                counts["project_env_verification"] = written_runs

            for table in singleton_tables:
                # Named distinctly from the paged-loop `row` above: this one
                # is Optional (a singleton table may be absent), and reusing
                # the name would pin it to the earlier dict-only type.
                singleton_row = await _fetch_record_row(table)
                written = 0
                if singleton_row is not None:
                    with zf.open(f"data/{table}.ndjson", "w") as member:
                        _write_ndjson_line(member, _export_row(table, singleton_row))
                        written = 1
                counts[table] = written

            if not models_scope:
                if include_files:
                    await report("copying_files", stages["copying_files"][0])
                    total_files = len(file_refs)
                    for idx, (sid_key, file_path) in enumerate(file_refs):
                        basename = os.path.basename(file_path)
                        if not SOURCE_ID_KEY_RE.match(sid_key) or not basename:
                            files_skipped += 1
                            if len(skipped_files) < MAX_SKIPPED_FILE_DETAILS:
                                skipped_files.append(
                                    {
                                        "source_id": f"source:{sid_key}",
                                        "file": file_path,
                                        "reason": "invalid_path",
                                    }
                                )
                            continue
                        if not await asyncio.to_thread(os.path.isfile, file_path):
                            files_skipped += 1
                            if len(skipped_files) < MAX_SKIPPED_FILE_DETAILS:
                                skipped_files.append(
                                    {
                                        "source_id": f"source:{sid_key}",
                                        "file": file_path,
                                        "reason": "missing_on_disk",
                                    }
                                )
                            continue
                        digest = await asyncio.to_thread(_file_sha256, file_path)
                        size = await asyncio.to_thread(os.path.getsize, file_path)
                        arcname = f"files/{sid_key}/{basename}"
                        await asyncio.to_thread(zf.write, file_path, arcname)
                        files_manifest[arcname] = {"sha256": digest, "size": size}
                        await report(
                            "copying_files",
                            _stage_percent(
                                stages, "copying_files", idx + 1, total_files
                            ),
                            f"Copying files ({idx + 1}/{total_files})",
                            detail={
                                "current": idx + 1,
                                "total": total_files,
                                "item": basename,
                            },
                        )
                else:
                    await report(
                        "copying_files",
                        stages["copying_files"][0],
                        "Skipping files (data-only export)",
                    )

                await report(
                    "exporting_embeddings",
                    stages["exporting_embeddings"][0],
                )
                total_chunks = counts.get(EMBEDDING_TABLE, 0)
                written = 0
                emb_where, emb_params = scope_filters.get(EMBEDDING_TABLE, ("", None))
                with zf.open(f"data/{EMBEDDING_TABLE}.ndjson", "w") as member:
                    async for row in _iter_paged(
                        EMBEDDING_EXPORT_COLUMNS,
                        EMBEDDING_TABLE,
                        emb_where,
                        emb_params,
                    ):
                        vec = row.get("embedding")
                        if isinstance(vec, list):
                            lengths.append(len(vec))
                        _write_ndjson_line(
                            member,
                            {
                                "id": str(row.get("id")),
                                "source": str(row.get("source")),
                                "order": row.get("order"),
                                "content": row.get("content"),
                                "embedding": vec,
                            },
                        )
                        written += 1
                        if written % EXPORT_BATCH == 0:
                            await report(
                                "exporting_embeddings",
                                _stage_percent(
                                    stages,
                                    "exporting_embeddings",
                                    written,
                                    total_chunks,
                                ),
                                f"Exporting embeddings ({written}/{total_chunks})",
                                detail={
                                    "current": written,
                                    "total": total_chunks,
                                },
                            )

            await report("packaging", stages["packaging"][0], "Packaging")
            dominant = int(np.argmax(np.bincount(lengths))) if lengths else 0
            manifest: Dict[str, Any] = {
                "format_version": FORMAT_VERSION,
                "app_version": _app_version(),
                "exported_at": datetime.now(timezone.utc).isoformat(),
                "package_type": "models" if models_scope else "full",
                "counts": dict(counts),
            }
            if models_scope:
                # Keep the manifest honest: no embedding/files members exist.
                manifest["counts"] = {
                    table: counts.get(table, 0) for table in MODEL_CONFIG_TABLES
                }
            else:
                manifest["embedding"] = {
                    "model_id": await _current_embedding_model_id(),
                    "dominant_dimension": dominant or None,
                }
                manifest["counts"] = {**counts, "files": len(files_manifest)}
                manifest["files"] = files_manifest
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))

        await asyncio.to_thread(os.replace, tmp_path, final_path)
        package_size = await asyncio.to_thread(os.path.getsize, final_path)

        result: Dict[str, Any] = {
            "package_path": final_path,
            "package_filename": filename,
            "package_size_bytes": package_size,
            "package_type": "models" if models_scope else "full",
            "counts": manifest["counts"],
            "files_skipped": files_skipped,
            "skipped_files": skipped_files,
            "exported_at": manifest["exported_at"],
            "duration_seconds": round(time.time() - start, 1),
        }
        if not models_scope:
            result["embedding_model_id"] = manifest["embedding"]["model_id"]
            result["embedding_dimension"] = manifest["embedding"]["dominant_dimension"]
        if models_scope:
            done_message = (
                f"Export complete: {counts.get('credential', 0)} credentials, "
                f"{counts.get('model', 0)} models"
            )
        else:
            done_message = (
                f"Export complete: {counts.get('source', 0)} sources, "
                f"{counts.get(EMBEDDING_TABLE, 0)} chunks, {len(files_manifest)} files"
            )
        await report(
            "done",
            100,
            done_message,
            result=result,
        )
        logger.info(f"[export] wrote {final_path} ({package_size} bytes)")
        return ExportDataOutput(
            success=True,
            package_path=final_path,
            package_size_bytes=package_size,
            counts=manifest["counts"],
            files_skipped=files_skipped,
            skipped_files=skipped_files,
            duration_seconds=round(time.time() - start, 1),
            processing_time=time.time() - start,
        )
    except Exception as e:
        await report("failed", 100, error=str(e)[:500])
        with suppress(OSError):
            await asyncio.to_thread(os.unlink, tmp_path)
        raise


def _parse_member_row(table: str, line: str) -> Dict[str, Any]:
    try:
        row = json.loads(line)
    except json.JSONDecodeError as e:
        raise ValueError(f"Corrupted ndjson row in data/{table}.ndjson: {e}") from e
    if not isinstance(row, dict):
        raise ValueError(f"Invalid row in data/{table}.ndjson (not an object)")
    if table in EDGE_TABLES:
        for side in ("in", "out"):
            value = row.get(side)
            if not isinstance(value, str) or not value:
                raise ValueError(f"Edge row in data/{table}.ndjson missing '{side}'")
            try:
                ensure_record_id(value)
            except Exception as e:
                raise ValueError(
                    f"Invalid record id {value!r} in data/{table}.ndjson"
                ) from e
        return row
    rid_value = row.get("id")
    if not isinstance(rid_value, str) or not rid_value:
        raise ValueError(f"Row in data/{table}.ndjson missing 'id'")
    try:
        rid = ensure_record_id(rid_value)
    except Exception as e:
        raise ValueError(
            f"Invalid record id {rid_value!r} in data/{table}.ndjson"
        ) from e
    if table in SINGLETON_TABLES:
        # Singleton records live at open_notebook:<table>, so the generic
        # table-name check below does not apply.
        if rid_value != f"open_notebook:{table}":
            raise ValueError(
                f"Row id {rid_value!r} does not belong to open_notebook:{table}"
            )
        return row
    if str(rid.table_name) != table:
        raise ValueError(f"Row id {rid_value!r} does not belong to table {table}")
    return row


def _open_member(zf: zipfile.ZipFile, table: str) -> ContextManager[Iterator[bytes]]:
    """Line iterator over data/<table>.ndjson; empty when the member is absent."""
    member = f"data/{table}.ndjson"
    if member not in zf.namelist():
        return nullcontext(iter(()))
    return zf.open(member)


def _prepare_import_row(
    table: str, row: Dict[str, Any], warnings: TransferWarningCollector
) -> Dict[str, Any]:
    allowed = TABLE_FIELDS[table]
    record_fields = RECORD_FIELDS.get(table, set())
    prepared: Dict[str, Any] = {}
    for key, value in row.items():
        if key == "id":
            continue
        if key not in allowed:
            warnings.add(
                "droppedField",
                f"{table}: dropped field '{key}' (not in whitelist)",
                table=table,
                field=key,
            )
            continue
        if value is None:
            # None means unset; SCHEMAFULL non-optional fields reject NONE.
            continue
        if key == "asset" and isinstance(value, dict):
            value = {k: v for k, v in value.items() if k in ASSET_FIELDS}
        elif key in record_fields and isinstance(value, str):
            try:
                value = ensure_record_id(value)
            except Exception as e:
                raise ValueError(
                    f"Invalid record reference {value!r} for {table}.{key}"
                ) from e
        elif key in DATETIME_FIELDS and isinstance(value, str):
            try:
                value = datetime.fromisoformat(value)
            except ValueError:
                warnings.add(
                    "unparseableDatetime",
                    f"{table}: unparseable {key}, using database default",
                    table=table,
                    field=key,
                )
                continue
        prepared[key] = value
    return prepared


def _restored_asset(
    file_path: Optional[str] = None,
    url: Optional[str] = None,
    filename: Optional[str] = None,
) -> Dict[str, Any]:
    """asset of a restored source; only parts with a value are written
    (text-paste sources carry nothing but filename)."""
    asset: Dict[str, Any] = {}
    if file_path:
        asset["file_path"] = file_path
    if url:
        asset["url"] = url
    if filename:
        asset["filename"] = filename
    return asset


def _build_create_sql(
    table: str, batch: List[Tuple[RecordID, Dict[str, Any]]]
) -> Tuple[str, Dict[str, Any]]:
    statements: List[str] = []
    params: Dict[str, Any] = {}
    for i, (rid, row) in enumerate(batch):
        assignments = []
        for field, value in row.items():
            param = f"p{i}_{field}"
            params[param] = value
            assignments.append(f"{field} = ${param}")
        statements.append(f"CREATE {_rid_sql(rid)} SET {', '.join(assignments)};")
    return "\n".join(statements), params


async def _write_create_batch(
    table: str,
    batch: List[Tuple[RecordID, Dict[str, Any]]],
    imported: Dict[str, int],
) -> None:
    sql, params = _build_create_sql(table, batch)
    await repo_query(sql, params)
    imported[table] = imported.get(table, 0) + len(batch)


def _extract_member(zf: zipfile.ZipFile, member: str, dst: str) -> str:
    digest = hashlib.sha256()
    with zf.open(member) as src, open(dst, "wb") as out:
        while True:
            chunk = src.read(COPY_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
            out.write(chunk)
    return digest.hexdigest()


def _unique_upload_path(filename: str) -> str:
    # Lazy import: api.routers.sources would pull the FastAPI layer into the
    # worker process at module import time.
    from api.routers.sources import generate_unique_filename

    return generate_unique_filename(filename, UPLOADS_FOLDER)


def _validate_package(zf: zipfile.ZipFile) -> PackageManifest:
    names = zf.namelist()
    data_tables: Set[str] = set()
    for name in names:
        if ".." in name.split("/") or "\\" in name or name.startswith("/"):
            raise ValueError(f"Unsafe package member name: {name!r}")
        if not any(p.match(name) for p in _MEMBER_PATTERNS):
            raise ValueError(f"Unexpected package member: {name!r}")
        if name.startswith("data/"):
            table = name[len("data/") : -len(".ndjson")]
            if table not in ALL_TABLES and table not in RETIRED_MEMBER_TABLES:
                raise ValueError(f"Unknown data table in package: {table!r}")
            data_tables.add(table)
    if "manifest.json" not in names:
        raise ValueError("Package is missing manifest.json")
    try:
        manifest = PackageManifest.model_validate(json.loads(zf.read("manifest.json")))
    except (json.JSONDecodeError, ValidationError) as e:
        raise ValueError(f"Invalid manifest.json: {e}") from e
    if manifest.format_version not in SUPPORTED_FORMAT_VERSIONS:
        raise ValueError(
            f"Unsupported package format_version {manifest.format_version} "
            f"(supported: {', '.join(str(v) for v in SUPPORTED_FORMAT_VERSIONS)})"
        )
    if manifest.format_version < 2 and data_tables & set(MODEL_CONFIG_TABLES):
        raise ValueError("Model configuration members require package format_version 2")
    if manifest.format_version < 3 and data_tables & set(PROJECT_ENV_TABLES):
        raise ValueError("project_env members require package format_version 3")
    if manifest.format_version < 4 and data_tables & {"agent"}:
        raise ValueError("agent members require package format_version 4")
    if manifest.format_version < 5 and data_tables & {
        "model_essay_mark",
        "ruankao_essay_structure",
    }:
        raise ValueError(
            "essay mark/structure members require package format_version 5"
        )
    if manifest.format_version < 6 and "chat_context_pref" in data_tables:
        raise ValueError("chat_context_pref members require package format_version 6")
    if manifest.package_type == "models" and data_tables - set(MODEL_CONFIG_TABLES):
        unexpected = sorted(data_tables - set(MODEL_CONFIG_TABLES))
        raise ValueError(
            f"Model-configuration package carries non-model tables: {unexpected}"
        )
    total = sum(info.file_size for info in zf.infolist())
    if total > _max_import_uncompressed_bytes():
        raise ValueError(f"Package uncompressed size {total} exceeds the import limit")
    return manifest


def _safe_fingerprint(
    table: str,
    row: Dict[str, Any],
    api_key_plain: Optional[str] = None,
) -> Optional[str]:
    """Fingerprint that degrades to None on undecryptable local secrets (e.g.
    a rotated OPEN_NOTEBOOK_ENCRYPTION_KEY): the row then counts as a conflict
    so the decision flow applies instead of failing the whole import."""
    try:
        return record_fingerprint(table, row, api_key_plain)
    except ValueError:
        return None


def _endpoint_known(
    rid_str: str,
    existing_ids: Dict[str, Set[str]],
    package_ids: Dict[str, Set[Any]],
) -> bool:
    table = rid_str.partition(":")[0]
    return rid_str in existing_ids.get(table, set()) or rid_str in package_ids.get(
        table, set()
    )


def _imported_this_run(
    rid_str: str,
    existing_ids: Dict[str, Set[str]],
    package_ids: Dict[str, Set[Any]],
) -> bool:
    table = rid_str.partition(":")[0]
    return (
        table in DATA_TABLES
        and rid_str in package_ids.get(table, set())
        and rid_str not in existing_ids.get(table, set())
    )


async def _embedding_consistency_warnings(
    manifest: PackageManifest, warnings: TransferWarningCollector
) -> None:
    pkg_model = manifest.embedding.model_id
    current = await _current_embedding_model_id()
    if pkg_model and current and pkg_model != current:
        warnings.add(
            "embeddingModelMismatch",
            f"Package was embedded with {pkg_model} but this environment defaults "
            f"to {current}; similarity search may be inconsistent",
            packageModel=pkg_model,
            currentModel=current,
        )
    elif pkg_model and not current:
        warnings.add(
            "noDefaultEmbeddingModel",
            "No default embedding model configured here; imported vectors may "
            "not match newly generated ones",
        )
    pkg_dim = manifest.embedding.dominant_dimension
    if pkg_dim:
        # Pull raw lengths and bincount client-side: GROUP BY on an aliased
        # expression collapses in this SurrealDB version.
        rows = await repo_query(
            f"SELECT VALUE array::len(embedding) FROM {EMBEDDING_TABLE} LIMIT 2000"
        )
        raw_lengths: List[Any] = rows or []
        lengths = [int(r) for r in raw_lengths if isinstance(r, (int, float))]
        if lengths:
            target_dim = int(np.argmax(np.bincount(lengths)))
            if target_dim != pkg_dim:
                warnings.add(
                    "embeddingDimensionMismatch",
                    f"Package embedding dimension {pkg_dim} differs from this "
                    f"environment's dominant dimension {target_dim}",
                    packageDimension=pkg_dim,
                    currentDimension=target_dim,
                )


# Fields rewritten when a conflicting model is overwritten (business fields
# only; created bookkeeping stays local, updated is stamped to now).
MODEL_OVERWRITE_FIELDS = (
    "name",
    "provider",
    "type",
    "credential",
    "price_input_per_m",
    "price_output_per_m",
    "price_source",
    "price_matched_key",
    "price_fetched_at",
)

DEFAULT_MODELS_RECORD_ID = "open_notebook:default_models"


async def _import_model_config(
    zf: zipfile.ZipFile,
    names: Set[str],
    decisions: Dict[Tuple[str, str], str],
    imported: Dict[str, int],
    skipped: Dict[str, int],
    warnings: TransferWarningCollector,
) -> None:
    """Apply v2 model-configuration members (credential/model/default_models);
    a no-op for v1 packages and full packages without model config. Undecided
    conflicts (same id, different fingerprint) skip."""
    if not any(f"data/{table}.ndjson" in names for table in MODEL_CONFIG_TABLES):
        return

    local_credentials = {
        str(r.get("id")): r for r in await repo_query("SELECT * FROM credential") or []
    }
    with _open_member(zf, "credential") as member:
        for raw in member:
            line = raw.decode("utf-8").strip()
            if not line:
                continue
            row = _parse_member_row("credential", line)
            rid = ensure_record_id(row["id"])
            rid_str = str(rid)
            plain_key = str(row.get("api_key")) if row.get("api_key") else None
            local = local_credentials.get(rid_str)
            if local is None:
                prepared = _prepare_import_row("credential", row, warnings)
                if plain_key:
                    prepared["api_key"] = encrypt_value(plain_key)
                await _write_create_batch("credential", [(rid, prepared)], imported)
                continue
            pkg_fp = record_fingerprint("credential", row, api_key_plain=plain_key)
            local_fp = _safe_fingerprint("credential", local)
            if (
                local_fp == pkg_fp
                or decisions.get(("credential", rid_str)) != "overwrite"
            ):
                skipped["credential"] = skipped.get("credential", 0) + 1
                continue
            # Overwrite keeps the local name/provider; only the secret and
            # provider tuning fields take the package state.
            values = {
                "api_key": encrypt_value(plain_key) if plain_key else None,
                "config": row.get("config"),
                "modalities": row.get("modalities"),
                "updated": datetime.now(timezone.utc),
            }
            await repo_query(
                "UPDATE $id SET api_key = $api_key, config = $config, "
                "modalities = $modalities, updated = $updated;",
                {"id": rid, **values},
            )
            imported["credential"] = imported.get("credential", 0) + 1

    local_models = {
        str(r.get("id")): r for r in await repo_query("SELECT * FROM model") or []
    }
    # Ids a default_models pointer may legally target: pre-existing models plus
    # everything this run created or overwrote.
    known_model_ids = set(local_models)
    with _open_member(zf, "model") as member:
        for raw in member:
            line = raw.decode("utf-8").strip()
            if not line:
                continue
            row = _parse_member_row("model", line)
            rid = ensure_record_id(row["id"])
            rid_str = str(rid)
            local = local_models.get(rid_str)
            if local is None:
                prepared = _prepare_import_row("model", row, warnings)
                await _write_create_batch("model", [(rid, prepared)], imported)
            else:
                pkg_fp = record_fingerprint("model", row)
                local_fp = _safe_fingerprint("model", local)
                if (
                    local_fp == pkg_fp
                    or decisions.get(("model", rid_str)) != "overwrite"
                ):
                    skipped["model"] = skipped.get("model", 0) + 1
                else:
                    prepared = _prepare_import_row("model", row, warnings)
                    values = {
                        field: prepared.get(field) for field in MODEL_OVERWRITE_FIELDS
                    }
                    values["updated"] = datetime.now(timezone.utc)
                    assignments = ", ".join(f"{f} = ${f}" for f in values)
                    await repo_query(
                        f"UPDATE $id SET {assignments};",
                        {"id": rid, **values},
                    )
                    imported["model"] = imported.get("model", 0) + 1
            known_model_ids.add(rid_str)

    with _open_member(zf, "default_models") as member:
        for raw in member:
            line = raw.decode("utf-8").strip()
            if not line:
                continue
            row = _parse_member_row("default_models", line)
            merge: Dict[str, Any] = {}
            for field in TABLE_FIELDS["default_models"]:
                if field not in row:
                    continue
                target = row.get(field)
                if target and str(target) in known_model_ids:
                    merge[field] = ensure_record_id(str(target))
                    continue
                if target:
                    warnings.add(
                        "defaultModelTargetMissing",
                        f"Default model {target} from the package was not imported; "
                        f"the {field} assignment was cleared",
                        model=str(target),
                    )
                merge[field] = None
            await repo_query(
                f"UPSERT {DEFAULT_MODELS_RECORD_ID} MERGE $data;",
                {"data": merge},
            )
            imported["default_models"] = imported.get("default_models", 0) + 1


@command("import_data", app="open_notebook", retry=TRANSFER_RETRY_CONFIG)
async def import_data_command(input_data: ImportDataInput) -> ImportDataOutput:
    start = time.time()
    cmd_id = get_command_id(input_data)
    imported: Dict[str, int] = {}
    skipped: Dict[str, int] = {}
    warnings = TransferWarningCollector()
    # Same as export: keeps finished stage rows' stats renderable after refresh.
    stage_stats: Dict[str, Dict[str, Any]] = {}

    async def report(
        stage: str,
        percent: int,
        message: str = "",
        detail: Optional[Dict[str, Any]] = None,
        **kw: Any,
    ) -> None:
        if detail:
            stage_stats[stage] = dict(detail)
        await set_transfer_state(
            "import", stage, percent, message, stages=stage_stats, **kw
        )

    permanent = False
    completed = False
    await report("starting", 0, command_id=cmd_id)
    try:
        # Default views are excluded from export but groups may reference them.
        await ensure_default_views()

        with zipfile.ZipFile(input_data.package_path) as zf:
            names = set(zf.namelist())
            await report("validating", 0, "Validating package")
            manifest = _validate_package(zf)

            # Full parse pass: any failure below happens before a single write.
            package_ids: Dict[str, Set[Any]] = {}
            transformation_models: Set[str] = set()
            package_transformation_titles: Dict[str, str] = {}
            package_has_api_keys = False
            for table in ALL_TABLES:
                ids: Set[Any] = set()
                with _open_member(zf, table) as member:
                    for raw in member:
                        line = raw.decode("utf-8").strip()
                        if not line:
                            continue
                        row = _parse_member_row(table, line)
                        if table in EDGE_TABLES:
                            ids.add((str(row["in"]), str(row["out"])))
                        else:
                            ids.add(str(row["id"]))
                            if table == "transformation" and row.get("model_id"):
                                transformation_models.add(str(row["model_id"]))
                            if table == "transformation":
                                title = str(row.get("title") or "")
                                package_transformation_titles.setdefault(
                                    title, str(row.get("prompt") or "")
                                )
                            if table == "credential" and row.get("api_key"):
                                package_has_api_keys = True
                package_ids[table] = ids

            # Model decisions must reference package members exactly once; a
            # package carrying API keys is unimportable without the local
            # encryption key (fast-fail before any write, ADR-014).
            decisions: Dict[Tuple[str, str], str] = {}
            for decision in input_data.model_decisions:
                decision_key = (decision.kind, decision.id)
                if decision.id not in package_ids.get(decision.kind, set()):
                    raise ValueError(
                        f"Model decision references an id outside the package: "
                        f"{decision.kind} {decision.id}"
                    )
                if decision_key in decisions:
                    raise ValueError(
                        f"Duplicate model decision for {decision.kind} {decision.id}"
                    )
                decisions[decision_key] = decision.action
            if package_has_api_keys:
                try:
                    get_fernet()
                except ValueError as e:
                    raise ValueError(
                        "The package contains credential API keys; set "
                        "OPEN_NOTEBOOK_ENCRYPTION_KEY on this instance before "
                        "importing it"
                    ) from e
            await report(
                "validating",
                IMPORT_STAGES["validating"][0] + IMPORT_STAGES["validating"][1],
                "Validating package",
            )

            await report("precheck", IMPORT_STAGES["precheck"][0])
            existing_ids: Dict[str, Set[str]] = {}
            for table in DATA_TABLES + (EMBEDDING_TABLE,) + PROJECT_ENV_TABLES:
                rows = await repo_query(f"SELECT VALUE id FROM {table}")
                existing_ids[table] = {str(r) for r in rows or []}
            # Transformations are keyed by title in the UI (the insight-type
            # dropdown). Default transformations are seeded locally by
            # migration 5, so importing a package that carries the same titles
            # would duplicate every entry in that dropdown; skip by title.
            existing_transformation_titles: Dict[str, str] = {
                str(r.get("title") or ""): str(r.get("prompt") or "")
                for r in await repo_query("SELECT title, prompt FROM transformation")
                or []
            }
            existing_pairs: Dict[str, Set[Any]] = {}
            for edge in EDGE_TABLES:
                rows = await repo_query(f"SELECT in, out FROM {edge}")
                existing_pairs[edge] = {
                    (str(r.get("in")), str(r.get("out"))) for r in rows or []
                }

            # Estimates for the progress message only; embeddings are counted
            # for real in their stage (rows skip for id AND source reasons).
            total_import = total_skip = 0
            for table in DATA_TABLES:
                ids = package_ids.get(table, set())
                to_import = len(ids - existing_ids.get(table, set()))
                skipped[table] = len(ids) - to_import
                if table == "transformation":
                    # Title-duplicates land in the skip count, not import.
                    title_dups = sum(
                        1
                        for title in package_transformation_titles
                        if title in existing_transformation_titles
                    )
                    to_import = max(0, to_import - title_dups)
                    skipped[table] += title_dups
                total_import += to_import
                total_skip += skipped[table]
            est_embedding = len(
                package_ids.get(EMBEDDING_TABLE, set())
                - existing_ids.get(EMBEDDING_TABLE, set())
            )
            total_import += est_embedding
            total_skip += len(package_ids.get(EMBEDDING_TABLE, set())) - est_embedding
            for edge in EDGE_TABLES:
                pairs = package_ids.get(edge, set())
                to_import = len(pairs - existing_pairs.get(edge, set()))
                skipped[edge] = len(pairs) - to_import
                total_import += to_import
                total_skip += skipped[edge]
            await report(
                "precheck",
                IMPORT_STAGES["precheck"][0] + IMPORT_STAGES["precheck"][1],
                f"Precheck: {total_import} to import, {total_skip} to skip",
            )

            await _embedding_consistency_warnings(manifest, warnings)
            if transformation_models:
                rows = await repo_query("SELECT VALUE id FROM model")
                # Model members of this same package land in model_config after
                # the metadata stage, so they count as known targets here.
                known = {str(r) for r in rows or []} | package_ids.get("model", set())
                missing = transformation_models - known
                if missing:
                    warnings.add(
                        "transformationModelMissing",
                        "Transformation model(s) not found in this environment: "
                        + ", ".join(sorted(missing)),
                        models=", ".join(sorted(missing)),
                    )

            imported_source_ids: Set[str] = set()
            # (id, package file key, url, filename) — file_path is rewritten
            # after extraction, the rest come from the package's asset.
            pending_files: List[Tuple[str, str, Optional[str], Optional[str]]] = []
            package_file_keys = {
                key.split("/")[1] for key in manifest.files if key.startswith("files/")
            }

            await report("metadata", IMPORT_STAGES["metadata"][0])
            for i, table in enumerate(DATA_TABLES):
                if f"data/{table}.ndjson" not in names:
                    continue
                batch: List[Tuple[RecordID, Dict[str, Any]]] = []
                with _open_member(zf, table) as member:
                    for raw in member:
                        line = raw.decode("utf-8").strip()
                        if not line:
                            continue
                        row = _parse_member_row(table, line)
                        rid = ensure_record_id(row["id"])
                        if str(rid) in existing_ids.get(table, set()):
                            continue
                        prepared = _prepare_import_row(table, row, warnings)
                        if table == "transformation":
                            title = str(prepared.get("title") or "")
                            if title in existing_transformation_titles:
                                if existing_transformation_titles[title] != str(
                                    prepared.get("prompt") or ""
                                ):
                                    warnings.add(
                                        "transformationPromptConflict",
                                        f"Transformation '{title}' exists with a "
                                        "different prompt; kept the local version",
                                        title=title,
                                    )
                                skipped[table] = skipped.get(table, 0) + 1
                                continue
                            existing_transformation_titles[title] = str(
                                prepared.get("prompt") or ""
                            )
                        if table == "source":
                            url = None
                            filename = None
                            asset = prepared.pop("asset", None)
                            if isinstance(asset, dict):
                                url = asset.get("url")
                                filename = asset.get("filename")
                                restored = _restored_asset(url=url, filename=filename)
                                if restored:
                                    prepared["asset"] = restored
                            # The source-env file_path is meaningless here; the
                            # files stage rewrites it after extraction.
                            key = str(rid.id)
                            if key in package_file_keys:
                                pending_files.append((str(rid), key, url, filename))
                            imported_source_ids.add(str(rid))
                        batch.append((rid, prepared))
                        if len(batch) >= WRITE_BATCH:
                            await _write_create_batch(table, batch, imported)
                            batch = []
                    if batch:
                        await _write_create_batch(table, batch, imported)
                await report(
                    "metadata",
                    _stage_percent(IMPORT_STAGES, "metadata", i + 1, len(DATA_TABLES)),
                    f"Writing {table} ({i + 1}/{len(DATA_TABLES)})",
                    detail={
                        "table": table,
                        "current": i + 1,
                        "total": len(DATA_TABLES),
                    },
                )

            # Project-env members (format v3): env rows first, then their
            # verification runs. Fencing tokens are whitelisted out on both
            # sides, so an imported needs_review env's dismiss/rewrite work
            # right away until a local reverify rotates the token.
            if any(f"data/{table}.ndjson" in names for table in PROJECT_ENV_TABLES):
                local_env_owner: Dict[str, str] = {
                    str(r.get("name") or ""): str(r.get("id"))
                    for r in await repo_query("SELECT id, name FROM project_env") or []
                }
                imported_env_ids: Set[str] = set()
                batch = []
                with _open_member(zf, "project_env") as member:
                    for raw in member:
                        line = raw.decode("utf-8").strip()
                        if not line:
                            continue
                        row = _parse_member_row("project_env", line)
                        rid = ensure_record_id(row["id"])
                        if str(rid) in existing_ids.get("project_env", set()):
                            skipped["project_env"] = skipped.get("project_env", 0) + 1
                            continue
                        name = str(row.get("name") or "")
                        owner = local_env_owner.get(name)
                        if owner and owner != str(rid):
                            warnings.add(
                                "projectEnvNameDuplicate",
                                f"Project env '{name}' already exists under a "
                                "different id; imported anyway",
                                name=name,
                            )
                        prepared = _prepare_import_row("project_env", row, warnings)
                        # An in-flight status can never finish after the move:
                        # mark it failed with a progress note telling the user
                        # to re-verify (an env that never verified is useless
                        # but harmless). creation_pending 除外：素材流无后台
                        # 任务，creation_draft 随包迁移后可断点续作。
                        if str(prepared.get("status") or "") in (
                            "pending",
                            "material_pending",
                        ):
                            prepared["status"] = "failed"
                            prepared["verification_progress"] = {
                                "stage": "done",
                                "percent": 100,
                                "message": "",
                                "error": "导入时验证未完成，请重新验证",
                                "updated": datetime.now(timezone.utc).isoformat(),
                            }
                        batch.append((rid, prepared))
                        imported_env_ids.add(str(rid))
                        local_env_owner.setdefault(name, str(rid))
                        if len(batch) >= WRITE_BATCH:
                            await _write_create_batch("project_env", batch, imported)
                            batch = []
                    if batch:
                        await _write_create_batch("project_env", batch, imported)

                batch = []
                with _open_member(zf, "project_env_verification") as member:
                    for raw in member:
                        line = raw.decode("utf-8").strip()
                        if not line:
                            continue
                        row = _parse_member_row("project_env_verification", line)
                        rid = ensure_record_id(row["id"])
                        if str(rid) in existing_ids.get(
                            "project_env_verification", set()
                        ):
                            skipped["project_env_verification"] = (
                                skipped.get("project_env_verification", 0) + 1
                            )
                            continue
                        env_ref = str(row.get("project_env") or "")
                        known_env = (
                            env_ref in imported_env_ids
                            or env_ref in existing_ids.get("project_env", set())
                        )
                        if not known_env:
                            skipped["project_env_verification"] = (
                                skipped.get("project_env_verification", 0) + 1
                            )
                            warnings.add(
                                "projectEnvRunOrphan",
                                f"Skipped verification run {rid}: its project "
                                f"env {env_ref} is neither present locally nor "
                                "in the package",
                                env=env_ref,
                            )
                            continue
                        prepared = _prepare_import_row(
                            "project_env_verification", row, warnings
                        )
                        batch.append((rid, prepared))
                        if len(batch) >= WRITE_BATCH:
                            await _write_create_batch(
                                "project_env_verification", batch, imported
                            )
                            batch = []
                    if batch:
                        await _write_create_batch(
                            "project_env_verification", batch, imported
                        )

            # Config records merge unconditionally into the fixed target id:
            # MERGE keeps target fields absent from the package untouched, and
            # absent members (older packages) simply iterate to nothing.
            for table in CONFIG_TABLES:
                with _open_member(zf, table) as member:
                    for raw in member:
                        line = raw.decode("utf-8").strip()
                        if not line:
                            continue
                        row = _parse_member_row(table, line)
                        prepared = _prepare_import_row(table, row, warnings)
                        if not prepared:
                            continue
                        target_rid = ensure_record_id(f"open_notebook:{table}")
                        await repo_query(
                            f"UPSERT {target_rid} MERGE $data;",
                            {"data": prepared},
                        )
                        imported[table] = imported.get(table, 0) + 1

            await _import_model_config(
                zf, names, decisions, imported, skipped, warnings
            )
            await report(
                "model_config",
                IMPORT_STAGES["model_config"][0] + IMPORT_STAGES["model_config"][1],
                "Model configuration applied",
            )

            await report("files", IMPORT_STAGES["files"][0])
            for idx, (source_id, key, url, filename) in enumerate(pending_files):
                prefix = f"files/{key}/"
                last_name = ""
                for member_name in list(manifest.files):
                    if not member_name.startswith(prefix):
                        continue
                    entry = manifest.files[member_name]
                    if member_name not in names:
                        warnings.add(
                            "manifestFileMissing",
                            f"Package file {member_name} listed in manifest but "
                            f"missing; source {source_id} keeps asset.url",
                            file=member_name,
                            sourceId=str(source_id),
                        )
                        continue
                    name = member_name[len(prefix) :]
                    last_name = name
                    dst = await asyncio.to_thread(_unique_upload_path, name)
                    digest = await asyncio.to_thread(
                        _extract_member, zf, member_name, dst
                    )
                    if digest != entry.sha256:
                        with suppress(OSError):
                            await asyncio.to_thread(os.unlink, dst)
                        warnings.add(
                            "fileChecksumMismatch",
                            f"sha256 mismatch for {member_name}; file skipped, "
                            f"source {source_id} keeps asset.url",
                            file=member_name,
                            sourceId=str(source_id),
                        )
                        continue
                    await repo_query(
                        "UPDATE $id SET asset = $asset",
                        {
                            "id": ensure_record_id(source_id),
                            "asset": _restored_asset(
                                file_path=dst, url=url, filename=filename
                            ),
                        },
                    )
                await report(
                    "files",
                    _stage_percent(IMPORT_STAGES, "files", idx + 1, len(pending_files)),
                    f"Saving files ({idx + 1}/{len(pending_files)})",
                    detail={
                        "current": idx + 1,
                        "total": len(pending_files),
                        "item": last_name,
                    },
                )

            await report("embeddings", IMPORT_STAGES["embeddings"][0])
            if f"data/{EMBEDDING_TABLE}.ndjson" in names:
                batch = []
                with _open_member(zf, EMBEDDING_TABLE) as member:
                    for raw in member:
                        line = raw.decode("utf-8").strip()
                        if not line:
                            continue
                        row = _parse_member_row(EMBEDDING_TABLE, line)
                        rid = ensure_record_id(row["id"])
                        # Chunks of a skipped source and already-present rows
                        # are skipped whole (id-skip semantics).
                        if (
                            str(rid) in existing_ids.get(EMBEDDING_TABLE, set())
                            or str(row.get("source")) not in imported_source_ids
                        ):
                            skipped[EMBEDDING_TABLE] = (
                                skipped.get(EMBEDDING_TABLE, 0) + 1
                            )
                            continue
                        prepared = _prepare_import_row(EMBEDDING_TABLE, row, warnings)
                        batch.append((rid, prepared))
                        if len(batch) >= WRITE_BATCH:
                            await _write_create_batch(EMBEDDING_TABLE, batch, imported)
                            batch = []
                    if batch:
                        await _write_create_batch(EMBEDDING_TABLE, batch, imported)

            await report("relations", IMPORT_STAGES["relations"][0])
            for i, edge in enumerate(EDGE_TABLES):
                if f"data/{edge}.ndjson" not in names:
                    continue
                pairs = existing_pairs.get(edge, set())
                statements: List[str] = []
                with _open_member(zf, edge) as member:
                    for raw in member:
                        line = raw.decode("utf-8").strip()
                        if not line:
                            continue
                        row = _parse_member_row(edge, line)
                        in_rid = ensure_record_id(row["in"])
                        out_rid = ensure_record_id(row["out"])
                        pair = (str(in_rid), str(out_rid))
                        if pair in pairs:
                            continue
                        # Records we did not create keep their edges untouched;
                        # dangling endpoints from malformed packages are warned.
                        if not _imported_this_run(
                            str(in_rid), existing_ids, package_ids
                        ):
                            skipped[edge] = skipped.get(edge, 0) + 1
                            warnings.add(
                                "edgeEndpointNotImported",
                                f"Skipped {edge} edge {pair[0]} -> {pair[1]}: "
                                f"in endpoint was not imported this run",
                                edge=edge,
                                source=pair[0],
                                target=pair[1],
                            )
                            continue
                        if not _endpoint_known(
                            str(in_rid), existing_ids, package_ids
                        ) or not _endpoint_known(
                            str(out_rid), existing_ids, package_ids
                        ):
                            skipped[edge] = skipped.get(edge, 0) + 1
                            warnings.add(
                                "edgeEndpointUnknown",
                                f"Skipped {edge} edge {pair[0]} -> {pair[1]}: "
                                f"endpoint not in package or database",
                                edge=edge,
                                source=pair[0],
                                target=pair[1],
                            )
                            continue
                        statements.append(
                            f"RELATE {_rid_sql(in_rid)}->{edge}->{_rid_sql(out_rid)};"
                        )
                        pairs.add(pair)
                        if len(statements) >= WRITE_BATCH:
                            await repo_query("\n".join(statements))
                            imported[edge] = imported.get(edge, 0) + WRITE_BATCH
                            statements = []
                    if statements:
                        await repo_query("\n".join(statements))
                        imported[edge] = imported.get(edge, 0) + len(statements)
                await report(
                    "relations",
                    _stage_percent(IMPORT_STAGES, "relations", i + 1, len(EDGE_TABLES)),
                    f"Linking {edge} ({i + 1}/{len(EDGE_TABLES)})",
                    detail={
                        "table": edge,
                        "current": i + 1,
                        "total": len(EDGE_TABLES),
                    },
                )

        completed = True
        result = {
            "imported": imported,
            "skipped": skipped,
            "warnings": warnings.messages,
            "warning_codes": [w.model_dump() for w in warnings.codes],
            "embedding_model_id": manifest.embedding.model_id,
            "embedding_dimension": manifest.embedding.dominant_dimension,
            "duration_seconds": round(time.time() - start, 1),
        }
        # Report what was actually written, not the precheck estimate: edges
        # with dangling endpoints are skipped at write time (precheck counts
        # them as import candidates).
        await report(
            "done",
            100,
            f"Import complete: {sum(imported.values())} imported, "
            f"{sum(skipped.values())} skipped",
            result=result,
        )
        logger.info(f"[import] done: imported={imported} skipped={skipped}")
        return ImportDataOutput(
            success=True,
            imported=imported,
            skipped=skipped,
            warnings=warnings.messages,
            warning_codes=warnings.codes,
            duration_seconds=round(time.time() - start, 1),
            processing_time=time.time() - start,
        )
    except ValueError as e:
        permanent = True
        await report("failed", 100, error=str(e)[:500])
        raise
    except Exception as e:
        await report("failed", 100, error=str(e)[:500])
        raise
    finally:
        # Keep the zip for the retry layer on transient failures only.
        if completed or permanent:
            with suppress(OSError):
                await asyncio.to_thread(os.unlink, input_data.package_path)
