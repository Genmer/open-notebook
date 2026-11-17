import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Literal, Optional, Tuple, Union

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, field_validator
from surreal_commands import submit_command
from surrealdb import RecordID

from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.base import ObjectModel
from open_notebook.domain.model_essay_mark import _is_excluded, get_marked_source_ids
from open_notebook.exceptions import (
    DatabaseOperationError,
    InvalidInputError,
    NotFoundError,
)

# Sentinel for set_embedding_state(error=...): unset means "don't touch the
# stored error", explicit None means "clear it".
_UNSET: Any = object()

# Denormalized embedding progress on source - owned exclusively by
# set_embedding_state (worker/API targeted updates), never by save().
_EMBEDDING_PROGRESS_FIELDS = (
    "embedding_status",
    "embedding_command",
    "embedding_error",
    "total_chunks",
    "embedded_chunks",
)

# A 'running' command with no updates for this long was abandoned by a dead
# worker; readers fail it on sight so it can't block source retry forever.
COMMAND_STALE_TIMEOUT_SECONDS = 900
STALE_COMMAND_ERROR_MESSAGE = (
    "Processing timed out or worker was interrupted. "
    "You can retry processing this source."
)


def _parse_command_datetime(raw: Any) -> Optional[datetime]:
    """Normalize a DB timestamp to an aware UTC datetime (None when unusable)."""
    parsed: Optional[datetime]
    if isinstance(raw, datetime):
        parsed = raw
    elif isinstance(raw, str):
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
    else:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _is_stale_running(status_result: Any) -> bool:
    """True when a 'running' command outlived COMMAND_STALE_TIMEOUT_SECONDS."""
    if status_result is None or status_result.status != "running":
        return False
    # updated is the worker's last write; created covers rows a dead worker
    # never touched after the job started.
    last_update = _parse_command_datetime(getattr(status_result, "updated", None))
    if last_update is None:
        last_update = _parse_command_datetime(getattr(status_result, "created", None))
    if last_update is None:
        return False
    return datetime.now(timezone.utc) - last_update > timedelta(
        seconds=COMMAND_STALE_TIMEOUT_SECONDS
    )


async def _fail_stale_command(command_id: str) -> None:
    """Best-effort, status-guarded write: a command that finished between the
    stale check and this UPDATE is never rewritten as failed."""
    try:
        await repo_query(
            "UPDATE command SET status = 'failed', error_message = $msg, "
            "updated = time::now() WHERE id = $id AND status = 'running'",
            {"id": ensure_record_id(command_id), "msg": STALE_COMMAND_ERROR_MESSAGE},
        )
        logger.warning(
            f"Marked stale command {command_id} as failed "
            f"(no updates for over {COMMAND_STALE_TIMEOUT_SECONDS}s)"
        )
    except Exception as e:
        logger.warning(f"Failed to mark stale command {command_id} as failed: {e}")


class Notebook(ObjectModel):
    table_name: ClassVar[str] = "notebook"
    name: str
    # Rows created outside the API (scripts, manual inserts) may miss this
    # field; a default keeps model loads and cascading deletes working on them.
    description: str = ""
    archived: Optional[bool] = False
    last_viewed_at: Optional[datetime] = None

    @field_validator("name")
    @classmethod
    def name_must_not_be_empty(cls, v):
        if not v.strip():
            raise InvalidInputError("Notebook name cannot be empty")
        return v

    async def get_sources(self, include_full_text: bool = False) -> List["Source"]:
        try:
            source_projection = "" if include_full_text else " omit source.full_text"
            srcs = await repo_query(
                f"""
                select *{source_projection} from (
                select in as source from reference where out=$id
                fetch source
            ) order by source.updated desc
            """,
                {"id": ensure_record_id(self.id)},
            )
            return [Source(**src["source"]) for src in srcs] if srcs else []
        except Exception as e:
            logger.error(f"Error fetching sources for notebook {self.id}: {str(e)}")
            logger.exception(e)
            raise DatabaseOperationError(e)

    async def get_notes(self, include_content: bool = False) -> List["Note"]:
        try:
            note_projection = (
                " omit note.embedding"
                if include_content
                else " omit note.content, note.embedding"
            )
            srcs = await repo_query(
                f"""
            select *{note_projection} from (
                select in as note from artifact where out=$id
                fetch note
            ) order by note.updated desc
            """,
                {"id": ensure_record_id(self.id)},
            )
            return [Note(**src["note"]) for src in srcs] if srcs else []
        except Exception as e:
            logger.error(f"Error fetching notes for notebook {self.id}: {str(e)}")
            logger.exception(e)
            raise DatabaseOperationError(e)

    async def get_context(self) -> str:
        """
        Build long-form notebook context for podcast and LLM workflows.

        Normal list retrieval omits large source/note bodies, so this method uses
        opt-in full-content fetches and formats only substantive context blocks.
        """
        sources = await self.get_sources(include_full_text=True)
        # Model-essay red line (mark landing ③): sources in the effective set
        # never reach LLM contexts; their insights leave with them (R9).
        # Fail-closed: a mark-table failure fails this call, not silently
        # including the marked sources.
        if sources:
            excluded_source_ids = await get_marked_source_ids()
            if excluded_source_ids:
                sources = [
                    source
                    for source in sources
                    if not (source.id and source.id in excluded_source_ids)
                ]
        notes = await self.get_notes(include_content=True)
        context_blocks = []

        insights_by_source = await SourceInsight.get_for_sources(
            [source.id for source in sources if source.id]
        )
        for source in sources:
            source_context = await source.get_context(
                context_size="long",
                insights=insights_by_source.get(source.id or "", []),
            )
            if isinstance(source_context, dict):
                title = source_context.get("title") or source.title or "Untitled source"
                full_text = source_context.get("full_text")
                insights = source_context.get("insights") or []

                content_parts = []
                if full_text:
                    content_parts.append(str(full_text))

                insight_lines = []
                for insight in insights:
                    if not isinstance(insight, dict):
                        continue

                    insight_content = insight.get("content")
                    if not insight_content:
                        continue

                    insight_type = insight.get("insight_type") or "Insight"
                    insight_lines.append(f"- {insight_type}: {insight_content}")

                if insight_lines:
                    content_parts.append("Insights:\n" + "\n".join(insight_lines))

                content = "\n\n".join(content_parts).strip()
            else:
                title = source.title or "Untitled source"
                content = str(source_context).strip()

            if content:
                context_blocks.append(f"## Source: {title}\n\n{content}")

        for note in notes:
            note_context = note.get_context(context_size="long")
            if isinstance(note_context, dict):
                title = note_context.get("title") or note.title or "Untitled note"
                content = note_context.get("content")
                content = str(content).strip() if content else ""
            else:
                title = note.title or "Untitled note"
                content = str(note_context).strip()

            if content:
                context_blocks.append(f"## Note: {title}\n\n{content}")

        return "\n\n".join(context_blocks)

    async def get_chat_sessions(self) -> List["ChatSession"]:
        try:
            srcs = await repo_query(
                """
                select * from (
                    select
                    <- chat_session as chat_session
                    from refers_to
                    where out=$id
                    fetch chat_session
                )
                order by chat_session.updated desc
            """,
                {"id": ensure_record_id(self.id)},
            )
            return (
                [ChatSession(**src["chat_session"][0]) for src in srcs] if srcs else []
            )
        except Exception as e:
            logger.error(
                f"Error fetching chat sessions for notebook {self.id}: {str(e)}"
            )
            logger.exception(e)
            raise DatabaseOperationError(e)

    async def get_delete_preview(self) -> Dict[str, Any]:
        """
        Get counts of items that would be affected by deleting this notebook.

        Returns a dict with:
        - note_count: Number of notes that will be deleted
        - exclusive_source_count: Sources only in this notebook (can be deleted)
        - shared_source_count: Sources in other notebooks (will be unlinked only)
        """
        try:
            notebook_id = ensure_record_id(self.id)

            # Count notes
            note_result = await repo_query(
                "SELECT count() as count FROM artifact WHERE out = $notebook_id GROUP ALL",
                {"notebook_id": notebook_id},
            )
            note_count = note_result[0]["count"] if note_result else 0

            # Get sources with count of references to OTHER notebooks
            # If assigned_others = 0, source is exclusive to this notebook
            # If assigned_others > 0, source is shared with other notebooks
            source_counts = await repo_query(
                """
                SELECT
                    id,
                    count(->reference[WHERE out != $notebook_id].out) as assigned_others
                FROM (SELECT VALUE <-reference.in AS sources FROM $notebook_id)[0]
                """,
                {"notebook_id": notebook_id},
            )

            exclusive_count = 0
            shared_count = 0
            for src in source_counts:
                if src.get("assigned_others", 0) == 0:
                    exclusive_count += 1
                else:
                    shared_count += 1

            return {
                "note_count": note_count,
                "exclusive_source_count": exclusive_count,
                "shared_source_count": shared_count,
            }
        except Exception as e:
            logger.error(f"Error getting delete preview for notebook {self.id}: {e}")
            logger.exception(e)
            raise DatabaseOperationError(e)

    async def delete(self, delete_exclusive_sources: bool = False) -> Dict[str, int]:
        """
        Delete notebook with cascade deletion of notes and optional source deletion.

        Args:
            delete_exclusive_sources: If True, also delete sources that belong
                                     only to this notebook. Default is False.

        Returns:
            Dict with counts: deleted_notes, deleted_sources, unlinked_sources,
            deleted_chat_sessions
        """
        if self.id is None:
            raise InvalidInputError("Cannot delete notebook without an ID")

        try:
            notebook_id = ensure_record_id(self.id)
            deleted_notes = 0
            deleted_sources = 0
            unlinked_sources = 0
            deleted_chat_sessions = 0

            # 1. Get and delete all notes linked to this notebook
            notes = await self.get_notes()
            for note in notes:
                await note.delete()
                deleted_notes += 1
            logger.info(f"Deleted {deleted_notes} notes for notebook {self.id}")

            # Delete artifact relationships
            await repo_query(
                "DELETE artifact WHERE out = $notebook_id",
                {"notebook_id": notebook_id},
            )

            # 2. Handle sources
            if delete_exclusive_sources:
                # Find sources with count of references to OTHER notebooks
                # If assigned_others = 0, source is exclusive to this notebook
                source_counts = await repo_query(
                    """
                    SELECT
                        id,
                        count(->reference[WHERE out != $notebook_id].out) as assigned_others
                    FROM (SELECT VALUE <-reference.in AS sources FROM $notebook_id)[0]
                    """,
                    {"notebook_id": notebook_id},
                )

                for src in source_counts:
                    source_id = src.get("id")
                    if source_id and src.get("assigned_others", 0) == 0:
                        # Exclusive source - delete it
                        try:
                            source = await Source.get(str(source_id))
                            await source.delete()
                            deleted_sources += 1
                        except Exception as e:
                            logger.warning(
                                f"Failed to delete exclusive source {source_id}: {e}"
                            )
                    else:
                        unlinked_sources += 1
            else:
                # Just count sources that will be unlinked
                source_result = await repo_query(
                    "SELECT count() as count FROM reference WHERE out = $notebook_id GROUP ALL",
                    {"notebook_id": notebook_id},
                )
                unlinked_sources = source_result[0]["count"] if source_result else 0

            # Delete reference relationships (unlink all sources)
            await repo_query(
                "DELETE reference WHERE out = $notebook_id",
                {"notebook_id": notebook_id},
            )
            logger.info(
                f"Unlinked {unlinked_sources} sources, deleted {deleted_sources} "
                f"exclusive sources for notebook {self.id}"
            )

            # 3. Delete chat sessions linked to this notebook
            chat_sessions = await self.get_chat_sessions()
            for chat_session in chat_sessions:
                await chat_session.delete()
                deleted_chat_sessions += 1
            logger.info(
                f"Deleted {deleted_chat_sessions} chat sessions for notebook {self.id}"
            )

            # 3.5 Delete per-source chat context preferences scoped to this notebook
            await repo_query(
                "DELETE chat_context_pref WHERE notebook = $notebook_id",
                {"notebook_id": notebook_id},
            )

            # 4. Delete the notebook record itself
            await super().delete()
            logger.info(f"Deleted notebook {self.id}")

            return {
                "deleted_notes": deleted_notes,
                "deleted_sources": deleted_sources,
                "unlinked_sources": unlinked_sources,
                "deleted_chat_sessions": deleted_chat_sessions,
            }

        except Exception as e:
            logger.error(f"Error deleting notebook {self.id}: {e}")
            logger.exception(e)
            raise DatabaseOperationError(f"Failed to delete notebook: {e}")


class Asset(BaseModel):
    file_path: Optional[str] = None
    url: Optional[str] = None
    # 文本粘贴来源无实体文件：filename 记录用户选择的保存格式（.txt/.md），
    # 下载端点用 full_text 现场合成文件
    filename: Optional[str] = None


class SourceEmbedding(ObjectModel):
    table_name: ClassVar[str] = "source_embedding"
    content: str
    # Chunk position in document order (written by embed_source). Optional:
    # historical readers of this model only ever used content.
    order: Optional[int] = None

    @classmethod
    async def get_passage_chunks(cls, source_id: str) -> List["SourceEmbedding"]:
        """Chunks of a source in document order, without the vector payloads.

        Serves citation passage location, which only needs the text; the
        embedding column itself can be kilobytes per row.
        """
        try:
            rows = await repo_query(
                "SELECT id, content, `order` FROM source_embedding "
                "WHERE source = $sid ORDER BY `order` ASC",
                {"sid": ensure_record_id(source_id)},
            )
        except Exception as e:
            logger.error(f"Error fetching chunks for source {source_id}: {e}")
            raise DatabaseOperationError("Failed to fetch source chunks")
        return [cls(**row) for row in rows]

    async def get_source(self) -> "Source":
        try:
            src = await repo_query(
                """
            select source.* from $id fetch source
            """,
                {"id": ensure_record_id(self.id)},
            )
            return Source(**src[0]["source"])
        except Exception as e:
            logger.error(f"Error fetching source for embedding {self.id}: {str(e)}")
            logger.exception(e)
            raise DatabaseOperationError(e)


class SourceInsight(ObjectModel):
    table_name: ClassVar[str] = "source_insight"
    insight_type: str
    content: str

    @classmethod
    async def get_for_sources(
        cls, source_ids: List[str]
    ) -> Dict[str, List["SourceInsight"]]:
        """
        Batch-fetch insights for many sources in a single query.

        Building notebook/chat context otherwise calls get_insights() once
        per source - fine for one source, but O(n) round trips (each paying
        its own connection setup - no pooling in the repository layer) when
        a caller loops over every source in a notebook.
        """
        grouped: Dict[str, List[SourceInsight]] = {sid: [] for sid in source_ids if sid}
        if not grouped:
            return grouped
        try:
            result = await repo_query(
                "SELECT * FROM source_insight WHERE source IN $source_ids",
                {"source_ids": [ensure_record_id(sid) for sid in grouped]},
            )
        except Exception as e:
            logger.error(f"Error batch-fetching insights for sources: {str(e)}")
            logger.exception(e)
            raise DatabaseOperationError("Failed to fetch insights for sources")
        for row in result:
            key = str(row.get("source"))
            grouped.setdefault(key, []).append(cls(**row))
        return grouped

    async def get_source(self) -> "Source":
        try:
            src = await repo_query(
                """
            select source.* from $id fetch source
            """,
                {"id": ensure_record_id(self.id)},
            )
            return Source(**src[0]["source"])
        except Exception as e:
            logger.error(f"Error fetching source for insight {self.id}: {str(e)}")
            logger.exception(e)
            raise DatabaseOperationError(e)

    async def save_as_note(self, notebook_id: Optional[str] = None) -> Any:
        source = await self.get_source()
        note = Note(
            title=f"{self.insight_type} from source {source.title}",
            content=self.content,
        )
        await note.save()
        if notebook_id:
            await note.add_to_notebook(notebook_id)
        return note


class Source(ObjectModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    table_name: ClassVar[str] = "source"
    asset: Optional[Asset] = None
    title: Optional[str] = None
    topics: Optional[List[str]] = Field(default_factory=list)
    full_text: Optional[str] = None
    last_viewed_at: Optional[datetime] = None
    command: Optional[Union[str, RecordID]] = Field(
        default=None, description="Link to surreal-commands processing job"
    )
    # Denormalized embedding progress (written by the embed_source command)
    embedding_status: Optional[str] = None
    embedding_command: Optional[Union[str, RecordID]] = None
    embedding_error: Optional[str] = None
    total_chunks: Optional[int] = None
    embedded_chunks: Optional[int] = None

    @field_validator("command", mode="before")
    @classmethod
    def parse_command(cls, value):
        """Parse command field to ensure RecordID format"""
        if isinstance(value, str) and value:
            return ensure_record_id(value)
        return value

    @field_validator("embedding_command", mode="before")
    @classmethod
    def parse_embedding_command(cls, value):
        if isinstance(value, str) and value:
            return ensure_record_id(value)
        return value

    @field_validator("id", mode="before")
    @classmethod
    def parse_id(cls, value):
        """Parse id field to handle both string and RecordID inputs"""
        if value is None:
            return None
        if isinstance(value, RecordID):
            return str(value)
        return str(value) if value else None

    async def get_status(self) -> Optional[str]:
        """Get the processing status of the associated command"""
        if not self.command:
            return None

        try:
            from surreal_commands import get_command_status

            status = await get_command_status(str(self.command))
            if not status:
                return "unknown"
            if _is_stale_running(status):
                await _fail_stale_command(str(self.command))
                return "failed"
            return status.status
        except Exception as e:
            logger.warning(f"Failed to get command status for {self.command}: {e}")
            return "unknown"

    async def get_processing_progress(self) -> Optional[Dict[str, Any]]:
        """Get detailed processing information for the associated command"""
        if not self.command:
            return None

        try:
            from surreal_commands import get_command_status

            status_result = await get_command_status(str(self.command))
            if not status_result:
                return None

            # Extract execution metadata if available
            result = getattr(status_result, "result", None)
            execution_metadata = (
                result.get("execution_metadata", {}) if isinstance(result, dict) else {}
            )

            if _is_stale_running(status_result):
                await _fail_stale_command(str(self.command))
                return {
                    "status": "failed",
                    "started_at": execution_metadata.get("started_at"),
                    "completed_at": execution_metadata.get("completed_at"),
                    "error": STALE_COMMAND_ERROR_MESSAGE,
                    "result": result,
                }

            return {
                "status": status_result.status,
                "started_at": execution_metadata.get("started_at"),
                "completed_at": execution_metadata.get("completed_at"),
                "error": getattr(status_result, "error_message", None),
                "result": result,
            }
        except Exception as e:
            logger.warning(f"Failed to get command progress for {self.command}: {e}")
            return None

    async def release_stale_processing(self) -> bool:
        """True when the linked command is not actively running and retry may proceed.

        Safety net for the retry endpoint: get_status() already fails stale
        commands, so a remaining 'running' verdict gets one more row-level
        staleness check before the retry is blocked.
        """
        if not self.command:
            return True
        try:
            from surreal_commands import get_command_status

            status_result = await get_command_status(str(self.command))
        except Exception as e:
            logger.warning(f"Failed to get command status for {self.command}: {e}")
            return True
        if _is_stale_running(status_result):
            await _fail_stale_command(str(self.command))
            return True
        return status_result is None or status_result.status != "running"

    async def get_context(
        self,
        context_size: Literal["short", "long"] = "short",
        insights: Optional[List["SourceInsight"]] = None,
    ) -> Dict[str, Any]:
        # Callers looping over many sources can batch-fetch insights up front
        # via SourceInsight.get_for_sources() and pass them in here, instead
        # of paying a separate query per source.
        insight_objects = (
            insights if insights is not None else await self.get_insights()
        )
        insights = [insight.model_dump() for insight in insight_objects]
        if context_size == "long":
            return dict(
                id=self.id,
                title=self.title,
                insights=insights,
                full_text=self.full_text,
            )
        else:
            return dict(id=self.id, title=self.title, insights=insights)

    async def get_embedded_chunks(self) -> int:
        try:
            result = await repo_query(
                """
                select count() as chunks from source_embedding where source=$id GROUP ALL
                """,
                {"id": ensure_record_id(self.id)},
            )
            if len(result) == 0:
                return 0
            return result[0]["chunks"]
        except Exception as e:
            logger.error(f"Error fetching chunks count for source {self.id}: {str(e)}")
            logger.exception(e)
            raise DatabaseOperationError(f"Failed to count chunks for source: {str(e)}")

    async def get_insights(self) -> List[SourceInsight]:
        try:
            result = await repo_query(
                """
                SELECT * FROM source_insight WHERE source=$id
                """,
                {"id": ensure_record_id(self.id)},
            )
            return [SourceInsight(**insight) for insight in result]
        except Exception as e:
            logger.error(f"Error fetching insights for source {self.id}: {str(e)}")
            logger.exception(e)
            raise DatabaseOperationError("Failed to fetch insights for source")

    async def add_to_notebook(self, notebook_id: str) -> Any:
        if not notebook_id:
            raise InvalidInputError("Notebook ID must be provided")
        await Notebook.get(notebook_id)  # raises NotFoundError if invalid/missing
        return await self.relate("reference", notebook_id)

    async def set_embedding_state(
        self,
        *,
        status: str,
        embedded_chunks: Optional[int] = None,
        total_chunks: Optional[int] = None,
        error: Union[Optional[str], object] = _UNSET,
        command_id: Optional[str] = None,
        best_effort: bool = False,
    ) -> None:
        """Write the denormalized embedding progress fields via a targeted UPDATE.

        Uses repo_query instead of save() so concurrent writers (command worker
        vs API) don't overwrite each other's whole-object changes. Only the
        fields explicitly passed are touched; error=None (as opposed to leaving
        it unset) actively clears a previous error.
        """
        data: Dict[str, Any] = {"embedding_status": status}
        if embedded_chunks is not None:
            data["embedded_chunks"] = embedded_chunks
        if total_chunks is not None:
            data["total_chunks"] = total_chunks
        if error is not _UNSET:
            data["embedding_error"] = None if error is None else str(error)[:500]
        if command_id and command_id != "unknown":
            data["embedding_command"] = ensure_record_id(command_id)

        try:
            await repo_query(
                "UPDATE $source_id MERGE $data",
                {
                    "source_id": ensure_record_id(self.id),
                    "data": data,
                },
            )
        except Exception as e:
            if best_effort:
                logger.warning(
                    f"Failed to update embedding state for source {self.id}: {e}"
                )
            else:
                raise

    async def vectorize(self) -> str:
        """
        Submit vectorization as a background job using the embed_source command.

        This method leverages the job-based architecture to prevent HTTP connection
        pool exhaustion when processing large documents. The embed_source command:
        1. Detects content type from file path
        2. Chunks text using content-type aware splitter
        3. Generates all embeddings in batches
        4. Bulk inserts source_embedding records

        Returns:
            str: The command/job ID that can be used to track progress via the commands API

        Raises:
            ValueError: If source has no text to vectorize
            DatabaseOperationError: If job submission fails
        """
        logger.info(f"Submitting embed_source job for source {self.id}")

        try:
            if not self.full_text or not self.full_text.strip():
                raise ValueError(f"Source {self.id} has no text to vectorize")

            # Submit the embed_source command
            command_id = submit_command(
                "open_notebook",
                "embed_source",
                {"source_id": str(self.id)},
            )

            command_id_str = str(command_id)
            logger.info(
                f"Embed source job submitted for source {self.id}: "
                f"command_id={command_id_str}"
            )

            await self.set_embedding_state(
                status="queued",
                command_id=command_id_str,
                error=None,
                best_effort=True,
            )

            return command_id_str

        except ValueError:
            raise
        except Exception as e:
            logger.error(f"Failed to submit embed_source job for source {self.id}: {e}")
            logger.exception(e)
            raise DatabaseOperationError(e)

    async def add_insight(self, insight_type: str, content: str) -> str:
        """
        Submit insight creation as an async command (fire-and-forget).

        Submits a create_insight command that handles database operations with
        automatic retry logic for transaction conflicts. The command also submits
        an embed_insight command for async embedding.

        This method returns immediately after submitting the command - it does NOT
        wait for the insight to be created. Use this for batch operations where
        throughput is more important than immediate confirmation.

        Args:
            insight_type: Type/category of the insight
            content: The insight content text

        Returns:
            command_id for optional tracking

        Raises:
            InvalidInputError: If insight_type or content is empty
            DatabaseOperationError: If submitting the command fails. Matches
                vectorize()'s contract - callers (transformation.py, source.py)
                run inside surreal-commands jobs whose outer exception
                handling already retries transient failures, so a swallowed
                submission failure here previously meant a transformation
                could report success while the insight was silently never
                persisted.
        """
        if not insight_type or not content:
            raise InvalidInputError("Insight type and content must be provided")

        try:
            # Submit create_insight command (fire-and-forget)
            # Command handles retries internally for transaction conflicts
            command_id = submit_command(
                "open_notebook",
                "create_insight",
                {
                    "source_id": str(self.id),
                    "insight_type": insight_type,
                    "content": content,
                },
            )
            logger.info(
                f"Submitted create_insight command {command_id} for source {self.id} "
                f"(type={insight_type})"
            )
            return str(command_id)

        except Exception as e:
            logger.exception(
                f"Error submitting create_insight for source {self.id}: {e}"
            )
            raise DatabaseOperationError(e)

    def _prepare_save_data(self) -> dict:
        """Override to ensure command fields are always RecordID format for database"""
        data = super()._prepare_save_data()

        # Ensure command fields are RecordID format if not None
        if data.get("command") is not None:
            data["command"] = ensure_record_id(data["command"])

        # Embedding progress is written exclusively via set_embedding_state's
        # targeted UPDATE; a generic save() carries a stale in-memory copy that
        # would clobber fresher worker state between load and save.
        for field in _EMBEDDING_PROGRESS_FIELDS:
            data.pop(field, None)

        return data

    async def delete(self) -> bool:
        """Delete source and clean up associated file, embeddings, and insights."""
        # Clean up uploaded file if it exists
        if self.asset and self.asset.file_path:
            file_path = Path(self.asset.file_path)
            if file_path.exists():
                try:
                    os.unlink(file_path)
                    logger.info(f"Deleted file for source {self.id}: {file_path}")
                except Exception as e:
                    logger.warning(
                        f"Failed to delete file {file_path} for source {self.id}: {e}. "
                        "Continuing with database deletion."
                    )
            else:
                logger.debug(
                    f"File {file_path} not found for source {self.id}, skipping cleanup"
                )

        # Delete associated embeddings and insights to prevent orphaned records
        try:
            source_id = ensure_record_id(self.id)
            await repo_query(
                "DELETE source_embedding WHERE source = $source_id",
                {"source_id": source_id},
            )
            await repo_query(
                "DELETE source_insight WHERE source = $source_id",
                {"source_id": source_id},
            )
            # Chat context prefs are keyed (notebook, folder, source); sources can
            # also be deleted via group cascade / notebook exclusive delete, which
            # bypass the API endpoint's own sweep.
            await repo_query(
                "DELETE chat_context_pref WHERE source = $source_id",
                {"source_id": source_id},
            )
            logger.debug(f"Deleted embeddings and insights for source {self.id}")
        except Exception as e:
            logger.warning(
                f"Failed to delete embeddings/insights for source {self.id}: {e}. "
                "Continuing with source deletion."
            )

        # Annotations are irreplaceable user assets (PDR-003): snapshot them to
        # the exports folder before the source row — and with it the cleanup
        # EVENT — removes them. Inside delete() so cascade/notebook-exclusive
        # delete paths are covered too; skips silently when there are none.
        from open_notebook.domain.source_annotation import backup_source_annotations

        await backup_source_annotations(self)

        # Call parent delete to remove database record
        return await super().delete()


class Note(ObjectModel):
    table_name: ClassVar[str] = "note"
    title: Optional[str] = None
    note_type: Optional[Literal["human", "ai"]] = None
    content: Optional[str] = None

    @field_validator("content")
    @classmethod
    def content_must_not_be_empty(cls, v):
        if v is not None and not v.strip():
            raise InvalidInputError("Note content cannot be empty")
        return v

    async def save(self) -> Optional[str]:
        """
        Save the note and submit embedding command.

        Overrides ObjectModel.save() to submit an async embed_note command
        after saving, instead of inline embedding.

        Returns:
            Optional[str]: The command_id if embedding was submitted, None
                otherwise (either no content to embed, or submission failed)
        """
        # Call parent save (without embedding)
        await super().save()

        # Submit embedding command (fire-and-forget) if note has content.
        # Unlike Source.vectorize()/add_insight() (explicit, dedicated calls
        # whose whole point is the submission), this runs automatically
        # inside save() - the note itself is already durably saved above,
        # so a submission hiccup here shouldn't fail an otherwise-successful
        # save with a 500. Best-effort: log and move on.
        if self.id and self.content and self.content.strip():
            try:
                command_id = submit_command(
                    "open_notebook",
                    "embed_note",
                    {"note_id": str(self.id)},
                )
                logger.debug(f"Submitted embed_note command {command_id} for {self.id}")
                return command_id
            except Exception as e:
                logger.error(f"Failed to submit embed_note command for {self.id}: {e}")
                return None

        return None

    async def add_to_notebook(self, notebook_id: str) -> Any:
        if not notebook_id:
            raise InvalidInputError("Notebook ID must be provided")
        await Notebook.get(notebook_id)  # raises NotFoundError if invalid/missing
        return await self.relate("artifact", notebook_id)

    def get_context(
        self, context_size: Literal["short", "long"] = "short"
    ) -> Dict[str, Any]:
        if context_size == "long":
            return dict(id=self.id, title=self.title, content=self.content)
        else:
            return dict(
                id=self.id,
                title=self.title,
                content=self.content[:100] if self.content else None,
            )


class ChatSession(ObjectModel):
    table_name: ClassVar[str] = "chat_session"
    nullable_fields: ClassVar[set[str]] = {"model_override", "agent", "project_env"}
    title: Optional[str] = None
    model_override: Optional[str] = None
    agent: Optional[str] = None
    project_env: Optional[str] = None

    async def relate_to_notebook(self, notebook_id: str) -> Any:
        if not notebook_id:
            raise InvalidInputError("Notebook ID must be provided")
        return await self.relate("refers_to", notebook_id)

    async def relate_to_source(self, source_id: str) -> Any:
        if not source_id:
            raise InvalidInputError("Source ID must be provided")
        return await self.relate("refers_to", source_id)


async def resolve_notebook_scope(notebook_ids: List[str]) -> List[str]:
    """Validate a notebook scope before it reaches text_search / vector_search.

    Every id must be a well-formed `notebook:<key>` id naming an existing
    notebook: a typo would otherwise silently return an empty result set that
    is indistinguishable from "no matches". Existence is checked with one query
    for the whole list. Returns the ids unchanged (empty list = whole knowledge
    base). Raises InvalidInputError for malformed ids, NotFoundError for
    unknown notebooks.
    """
    if not notebook_ids:
        return []

    # Only notebook ids are accepted: a source or note id would fail the typed
    # record<notebook> parameter inside SurrealDB instead of returning cleanly,
    # and "notebook:" with an empty key would blow up in RecordID.parse.
    record_ids: List[RecordID] = []
    invalid: List[str] = []
    for nb_id in notebook_ids:
        if not nb_id.startswith("notebook:") or not nb_id[len("notebook:") :]:
            invalid.append(nb_id)
            continue
        try:
            record_ids.append(ensure_record_id(nb_id))
        except Exception:
            invalid.append(nb_id)
    if invalid:
        raise InvalidInputError(f"Invalid notebook id(s): {', '.join(invalid)}")

    try:
        rows = await repo_query(
            "SELECT id FROM notebook WHERE id IN $ids", {"ids": record_ids}
        )
    except Exception as e:
        # Same contract as text_search / vector_search: log the raw driver
        # error here, surface a typed error to the API layer.
        logger.error(f"Error resolving notebook scope: {str(e)}")
        logger.exception(e)
        raise DatabaseOperationError("Failed to resolve notebook scope")
    # The driver returns ids as RecordID objects (unhashable, and never equal
    # to the request strings), so normalize to strings before comparing.
    found = {str(row["id"]) for row in rows}
    missing = [nb_id for nb_id in notebook_ids if nb_id not in found]
    if missing:
        raise NotFoundError(f"Notebook(s) not found: {', '.join(missing)}")
    return notebook_ids


def _scope_record_ids(notebook_ids: Optional[List[str]]) -> Optional[List[RecordID]]:
    """Normalize a notebook scope for fn::text_search / fn::vector_search.

    Returns None for an empty scope (global search) so the SurrealQL functions
    take their unfiltered path, otherwise the ids as RecordIDs.
    """
    if not notebook_ids:
        return None
    return [ensure_record_id(nb_id) for nb_id in notebook_ids]


_CJK_RUN_RE = re.compile(r"[\u3400-\u9fff]+")
_QUERY_TOKEN_RE = re.compile(r"[\u3400-\u9fff]+|[A-Za-z0-9_]+")


def split_search_terms(keyword: str, max_terms: int = 8) -> List[str]:
    """Split a failed (typically Chinese compound) query into sub-terms.

    SurrealDB's full-text index only matches whole analyzer tokens, and a long
    Chinese compound like 微服务治理 is one such token: a query for the
    compound returns nothing even though its parts (微服务, 治理) are all over
    the corpus. When the full query comes back empty we retry with the query's
    tokens plus the sliding 2-grams of every CJK run, merged and deduplicated
    by _search_by_sub_terms. Returns [] when there is nothing useful to split
    (no CJK at all, a single 2-char CJK word, ...).
    """
    keyword = keyword.strip() if keyword else ""
    if not keyword or not _CJK_RUN_RE.search(keyword):
        return []
    terms: List[str] = []
    # The keyword as a whole already failed - never retry it verbatim.
    seen = {keyword}
    for token in _QUERY_TOKEN_RE.findall(keyword):
        if token not in seen:
            terms.append(token)
            seen.add(token)
        if len(token) > 2 and _CJK_RUN_RE.fullmatch(token):
            for i in range(len(token) - 1):
                gram = token[i : i + 2]
                if gram not in seen:
                    terms.append(gram)
                    seen.add(gram)
    return terms[:max_terms]


async def _raw_text_search(
    keyword: str,
    results: int,
    source: bool,
    note: bool,
    notebook_ids: Optional[List[str]],
) -> List[Dict[str, Any]]:
    """One fn::text_search round-trip, with the #648 overflow fallback.

    Shared by the primary query and the split-term retries so both get the
    same position-overflow -> vector_search degradation.
    """
    try:
        return await repo_query(
            """
            select *
            from fn::text_search($keyword, $results, $source, $note, $notebook_ids)
            """,
            {
                "keyword": keyword,
                "results": results,
                "source": source,
                "note": note,
                "notebook_ids": _scope_record_ids(notebook_ids),
            },
        )
    except RuntimeError as e:
        # SurrealDB's search::highlight can compute a byte position that exceeds the
        # stored string length on large or multi-byte chunks, aborting the whole query
        # ("position overflow"). Fall back to vector search so the user still gets
        # results instead of a 500. See issue #648.
        if "position overflow" in str(e):
            logger.warning(
                f"Highlight position overflow, falling back to vector search: {str(e)}"
            )
            try:
                return await vector_search(
                    keyword, results, source, note, notebook_ids=notebook_ids
                )
            except Exception as ve:
                # Both search paths failed (e.g. no embedding model configured).
                # Surface the failure instead of returning [] — an empty list would
                # be indistinguishable from a legitimate "no matches" and mask a
                # total search outage from callers.
                logger.error(f"Vector search fallback also failed: {str(ve)}")
                logger.exception(ve)
                raise DatabaseOperationError(ve)
        logger.error(f"Error performing text search: {str(e)}")
        logger.exception(e)
        raise DatabaseOperationError(e)
    except Exception as e:
        logger.error(f"Error performing text search: {str(e)}")
        logger.exception(e)
        raise DatabaseOperationError(e)


async def _search_by_sub_terms(
    sub_terms: List[str],
    results: int,
    source: bool,
    note: bool,
    notebook_ids: Optional[List[str]],
) -> List[Dict[str, Any]]:
    """Run one text search per sub-term and merge the rows.

    Rows matched by more distinct sub-terms rank first; ties keep the
    per-term relevance order (dict insertion order + stable sort). A failed
    sub-term is skipped: the primary query already succeeded (it returned no
    rows), so a flaky retry must not turn a legitimate empty result into an
    error.
    """
    merged: Dict[str, Tuple[Dict[str, Any], int]] = {}
    for term in sub_terms:
        try:
            rows = await _raw_text_search(term, results, source, note, notebook_ids)
        except DatabaseOperationError as e:
            logger.warning(f"Split-term search for '{term}' failed, skipping: {str(e)}")
            continue
        for row in rows or []:
            # Rows without any id are unexpected, but a dict is unhashable as
            # a key and would blow up the whole degraded path — stringify.
            key = str(row.get("id") or row.get("parent_id") or str(row))
            hit = merged.get(key)
            merged[key] = (hit[0], hit[1] + 1) if hit else (row, 1)
    ranked = sorted(merged.values(), key=lambda hit: -hit[1])
    return [row for row, _count in ranked[:results]]


async def _drop_marked_essay_rows(
    rows: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Model-essay red line filter for search results (mark landing ②).

    Rows whose parent_id names a source in the mark effective set are dropped,
    so title/full-text/chunk/insight shapes of a marked essay all disappear
    while note rows pass through. Fail-closed: a mark-table failure fails the
    search instead of returning unfiltered rows. New callers must go through
    text_search/vector_search — do not query fn::text_search/fn::vector_search
    directly, that bypasses this filter.
    """
    if not rows:
        return rows
    excluded = await get_marked_source_ids()
    if not excluded:
        return rows
    return [row for row in rows if not _is_excluded(row.get("parent_id"), excluded)]


async def text_search(
    keyword: str,
    results: int,
    source: bool = True,
    note: bool = True,
    notebook_ids: Optional[List[str]] = None,
):
    if not keyword:
        raise InvalidInputError("Search keyword cannot be empty")
    search_results = await _drop_marked_essay_rows(
        await _raw_text_search(keyword, results, source, note, notebook_ids)
    )
    if search_results:
        return search_results
    # Empty result on a Chinese compound query: retry the split terms before
    # giving up (same spirit as the position-overflow -> vector fallback,
    # which also only kicks in when the primary path cannot answer).
    sub_terms = split_search_terms(keyword)
    if not sub_terms:
        return search_results
    logger.warning(
        f"Text search for '{keyword}' returned no results; "
        f"retrying with split terms: {sub_terms}"
    )
    return await _drop_marked_essay_rows(
        await _search_by_sub_terms(sub_terms, results, source, note, notebook_ids)
    )


async def vector_search(
    keyword: str,
    results: int,
    source: bool = True,
    note: bool = True,
    minimum_score=0.2,
    notebook_ids: Optional[List[str]] = None,
):
    if not keyword:
        raise InvalidInputError("Search keyword cannot be empty")
    try:
        from open_notebook.utils.embedding import generate_embedding

        # Use unified embedding function (handles chunking if query is very long)
        embed = await generate_embedding(keyword)
        search_results = await repo_query(
            """
            SELECT * FROM fn::vector_search($embed, $results, $source, $note, $minimum_score, $notebook_ids);
            """,
            {
                "embed": embed,
                "results": results,
                "source": source,
                "note": note,
                "minimum_score": minimum_score,
                "notebook_ids": _scope_record_ids(notebook_ids),
            },
        )
        # SurrealDB fn::vector_search declares ORDER BY similarity DESC, but the
        # SELECT * FROM fn::... wrapper can still return rows out of rank order.
        # Enforce descending similarity (stable by id for ties) before returning.
        return await _drop_marked_essay_rows(
            sorted(
                search_results or [],
                key=lambda item: (
                    -float(item.get("similarity") or 0.0),
                    str(item.get("id") or ""),
                ),
            )
        )
    except Exception as e:
        logger.error(f"Error performing vector search: {str(e)}")
        logger.exception(e)
        raise DatabaseOperationError(e)
