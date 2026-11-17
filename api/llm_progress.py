"""LLM 调用实时进度的通用基建（业务无关）。

两部分：
1. LlmTaskRegistry — 后台可续跑的 LLM 任务注册表（创造模式素材框生成用）：
   任务由注册表持有，SSE 断连只解除订阅、不取消任务，切框/关向导后服务端
   跑完落库为"已生成未确认"；同 key 在途任务可被重复 attach 回放。
2. SSE 组帧 helper — data 帧/keep-alive ping/StreamingResponse 头，供注册表
   流与无状态流（断连即取消）共用。
"""

import asyncio
import json
import time
from collections import deque
from typing import Any, Callable, Coroutine, Deque, Dict, List, Optional, Set
from uuid import uuid4

from fastapi.responses import StreamingResponse
from loguru import logger

# 事件环形缓冲上界：极端长流也不无限吃内存（回放截尾即可接受）
EVENT_BUFFER_MAX = 4096
# 单订阅者队列上界：慢消费者不拖垮任务（满则丢最旧）
SUBSCRIBER_QUEUE_MAX = 1024
# 终态条目保留期：attach 可回放 complete/error 的窗口
TERMINAL_RETENTION_MS = 60_000
# SSE keep-alive：静默期（思考/排队）防中间层掐连接
KEEPALIVE_SECONDS = 15.0

SSE_PING = ": ping\n\n"


def sse_data(event: Dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def sse_response(generator: Any) -> StreamingResponse:
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


class LlmTaskConflict(Exception):
    """同 key 在途任务 action 不同，不能复用也不能覆盖。"""

    def __init__(self, key: str, action: str, running_action: str):
        super().__init__(
            f"llm task {key!r} already running action {running_action!r}, "
            f"refusing {action!r}"
        )
        self.key = key
        self.action = action
        self.running_action = running_action


class ProgressTask:
    """注册表条目：任务句柄 + 事件缓冲 + 订阅者 fan-out。

    业务协程通过 emit_* 写事件（进缓冲并 fan-out）；任务结束由注册表
    包装器置终态并推送哨兵关闭所有订阅流。
    """

    def __init__(self, key: str, action: str):
        self.key = key
        self.action = action
        self.started_at_ms = int(time.time() * 1000)
        self.finished_at_ms: Optional[int] = None
        self.tokens_so_far = 0
        self.task: Optional[asyncio.Task] = None
        self.events: Deque[Dict[str, Any]] = deque(maxlen=EVENT_BUFFER_MAX)
        self._subscribers: Set[asyncio.Queue] = set()

    @property
    def done(self) -> bool:
        return self.finished_at_ms is not None

    def _publish(self, event: Dict[str, Any]) -> None:
        self.events.append(event)
        for queue in self._subscribers:
            if queue.full():
                try:
                    queue.get_nowait()  # 丢最旧，保任务不被慢消费者拖死
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(event)

    def _close_subscribers(self) -> None:
        for queue in self._subscribers:
            if queue.full():
                try:
                    queue.get_nowait()  # 同 _publish：满则丢最旧，保哨兵必达
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(None)

    def emit_stage(self, stage: str) -> None:
        self._publish({"type": "stage", "stage": stage})

    def emit_delta(self, content: str) -> None:
        self.tokens_so_far += 1
        self._publish({"type": "delta", "content": content})

    def emit_complete(self, result: Any) -> None:
        self._publish({"type": "complete", "result": result})

    def emit_error(self, reason: str, message: Optional[str] = None) -> None:
        event: Dict[str, Any] = {"type": "error", "reason": reason}
        if message:
            event["message"] = message
        self._publish(event)

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_MAX)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)

    def finish(self) -> None:
        if self.finished_at_ms is None:
            self.finished_at_ms = int(time.time() * 1000)
            self._close_subscribers()


class LlmTaskRegistry:
    """同 key 单任务；同 action 在途→复用回放，异 action→冲突；终态 60s 保留。"""

    def __init__(self) -> None:
        self._tasks: Dict[str, ProgressTask] = {}

    def _evict(self) -> None:
        now = time.time() * 1000
        stale = [
            key
            for key, entry in self._tasks.items()
            if entry.done and now - (entry.finished_at_ms or 0) > TERMINAL_RETENTION_MS
        ]
        for key in stale:
            del self._tasks[key]

    def start(
        self,
        key: str,
        action: str,
        coro_factory: Callable[[ProgressTask], Coroutine[Any, Any, Any]],
    ) -> ProgressTask:
        self._evict()
        existing = self._tasks.get(key)
        if existing is not None and not existing.done:
            if existing.action == action:
                return existing
            raise LlmTaskConflict(key, action, existing.action)
        entry = ProgressTask(key=key, action=action)
        entry.task = asyncio.create_task(self._run(entry, coro_factory(entry)))
        self._tasks[key] = entry
        return entry

    async def _run(self, entry: ProgressTask, coro: Coroutine[Any, Any, Any]) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            entry.finish()
            raise
        except Exception as e:
            # 安全网：业务协程正常应自己 emit_error；这里兜底置终态并给订阅者
            # 一个可展示的错误，异常只记日志不外抛（任务由注册表持有）。
            logger.error(f"LLM progress task {entry.key} crashed: {e}")
            if not entry.done:
                entry.emit_error("internal_error", str(e))
            entry.finish()
        else:
            entry.finish()

    def attach(self, key: str) -> Optional[ProgressTask]:
        """在途或终态保留期内的条目；无/已淘汰返回 None。"""
        self._evict()
        return self._tasks.get(key)

    def running_action(self, key: str) -> Optional[str]:
        entry = self._tasks.get(key)
        return entry.action if entry is not None and not entry.done else None

    def list_running(self, prefix: str) -> List[str]:
        self._evict()
        return [
            key
            for key, entry in self._tasks.items()
            if key.startswith(prefix) and not entry.done
        ]

    def reset(self) -> None:
        """测试隔离：清空并取消全部在途任务（跨线程取消失败不致命）。"""
        for entry in list(self._tasks.values()):
            if entry.task is not None and not entry.task.done():
                try:
                    entry.task.cancel()
                except RuntimeError:
                    pass  # loop 已关/跨线程：条目随之丢弃即可
        self._tasks.clear()


# 模块级单例：进程内全局注册表（创造模式三端点与 GET /creation 共用）
llm_task_registry = LlmTaskRegistry()


async def task_event_stream(entry: ProgressTask) -> Any:
    """注册表条目的 SSE 生成器：begin（恒首）→ 缓冲回放 → 实时事件 → 终态关闭。

    begin.tokens_so_far 是 attach 时刻的累计值（前端以此为基线继续计数）；
    replayed=True 表示本连接接的是已在途/已结束的任务（回放缓冲）。
    """
    # 先订阅再快照：同一次事件循环内原子，finish 哨兵与缓冲快照不漏不重
    queue = entry.subscribe()
    try:
        buffered = list(entry.events)
        yield sse_data(
            {
                "type": "begin",
                "action": entry.action,
                "started_at_ms": entry.started_at_ms,
                "replayed": bool(buffered),
                "tokens_so_far": entry.tokens_so_far,
            }
        )
        for event in buffered:
            yield sse_data(event)
        if entry.done:
            return
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_SECONDS)
            except asyncio.TimeoutError:
                yield SSE_PING
                continue
            if item is None:
                break
            yield sse_data(item)
    finally:
        entry.unsubscribe(queue)


def ephemeral_stream_key(prefix: str) -> str:
    """无状态流（断连即取消）不需要注册表复用，但仍要唯一 key 便于日志。"""
    return f"{prefix}:{uuid4().hex[:8]}"
