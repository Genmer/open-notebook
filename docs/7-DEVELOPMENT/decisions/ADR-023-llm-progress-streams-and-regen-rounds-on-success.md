# ADR-023: LLM call progress streams — stateless twins for one-shot calls, a registry-held lifetime for creation boxes

- **Status**: Accepted (supersedes the earlier ruling that `regen_rounds` is persisted up-front to survive a page refresh)
- **Date**: 2026-10
- **Related**: ADR-004 (background workers), ADR-015 (project-env paragraph granularity)

## Context

Every project-env LLM call (PRD parse, background polish, five creation-box generations, tech-stack regenerate, paragraph derivation) was a blocking HTTP request: minutes of spinner with no signal, an accidental dialog close losing the work, and tech-stack rounds burned by failed calls. The question was how to add live progress (stage / tok/s / stopwatch / tokens) without forking the pipeline or moving generation into the worker.

## Decision

**Five SSE POST stream endpoints twin their sync counterparts; the pipeline gains optional `on_delta` / `on_stage` hooks (no hooks = byte-identical legacy behavior), and only the creation streams get a server-side task registry.**

1. **Pipeline hooks, not a fork.** `parse_prd_draft` and the `render_creation_*` / polish / paragraph functions take `on_delta`/`on_stage` (default `None`). The stream path uses a throwaway `model_copy(update={"streaming": True})` per call; sync callers are untouched.
2. **Two stream lifetimes.**
   - *Stateless* (prd-parse, polish): the endpoint's own task runs the call; client disconnect cancels it (`finally` cancels the asyncio task). These calls are cheap to redo and have no persistent half-result.
   - *Registry-held* (creation generate / regenerate / paragraph): `api/llm_progress.py` keeps a module singleton keyed `creation:{env_id}:{stage}`. Disconnect detaches the view only; the task runs to completion and persists the box as generated-unconfirmed (no `confirmed_at`). Same key + same action while running returns the existing entry; a different action on the same key is a 409 `LlmTaskConflict`. Terminal entries stay attachable for 60s (late reopens replay the buffered events, ring buffer 4096) and are evicted lazily.
3. **Event grammar** (business-agnostic helpers in `api/llm_progress.py`): `begin {action, started_at_ms, replayed, tokens_so_far}` → `stage {waiting|thinking|generating}` → `delta {content}` → `complete {result}` | `error {reason, message}`, plus a 15s `: ping` keepalive. `complete.result` is byte-identical to the sync endpoint's 200 body.
4. **Guards.** Sync generate/regenerate/paragraph and box save reject while a stream owns the box (409 `generation_in_progress`); finalize rejects while any box runs. `GET /creation` exposes `running_stages` (frontend polls at 3s while non-empty).
5. **`regen_rounds` counts on success only — retiring the "persist the round up-front so a refresh cannot bypass the cap" ruling.** That ruling existed because a refresh aborted the HTTP call after the round had been consumed, so persisting first was the only way to keep the cap honest. With the registry the task outlives the page: a refresh reattaches instead of restarting, so there is no bypass window anymore. The round is stamped onto the box in the same save that persists the successful result; a failed call leaves `regen_rounds` and any `confirmed_at` untouched (rerunning on a confirmed box still lifts `confirmed_at`, on success). The sync twin endpoint keeps its stateless-draft semantics (result returns to the client, the user saves); its round is persisted by a separate in-lock save on success only.
6. **Frontend plumbing is generic**: `postSseStream` SSE reader (direct API base — the Next dev proxy buffers streamed chunks), `useLlmProgressStream` hook (1Hz stopwatch from the server's `started_at_ms`, 3s sliding-window tok/s, tokens = `begin.tokens_so_far` baseline + connection deltas, latest-event-wins stage machine that tolerates the tech_stack double call's generating→waiting fallback), and the shared `LlmProgressPanel` (moved from the question-bank workbench).

## Alternatives considered

- **Move generation into the surreal-commands worker** — rejected: boxes need the request's validated context and per-call model ids, the registry gives the same survive-refresh guarantee with far less machinery, and podcast-style queueing buys nothing for a one-shot render.
- **WebSocket instead of SSE** — rejected: one-directional progress; SSE over POST reuses the auth middleware and the ruankao stream precedent.
- **Persist a partial box on disconnect and let the user resume text-generation from it** — rejected: half-generated text invites confirming garbage; running to completion unconfirmed is strictly better and needs no new draft states.

## Consequences

- Sync endpoints stay as the compatibility surface (scripts, tests, older clients); the two surfaces share the runners, so behavior cannot drift apart unnoticed.
- The registry is process-local (single API process, same standing as the in-memory model cache); a multi-process deployment would need it shared before scaling out.
- A creation stream's stop button means "转为后台继续" (detach), not cancel — the copy says so, and the box lands unconfirmed either way.
