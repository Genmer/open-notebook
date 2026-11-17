# ADR-021: Essay structure recognition is a pure rule engine with reserved confidence, a re-analyze endpoint, and the code point offset caliber

- **Status**: Accepted
- **Date**: 2026-10
- **Related**: ADR-017 (model-essay red line), ADR-018 (local-first user data)

## Context

The essay workbench needed the eight 软考 essay sections (abstract / background / q2 / arg1-4 / closing) as addressable units for three consumers: colored section rendering, text-selection annotations anchored to a section, and an `is_essay` flag on source listings. Model essays are red-line material (ADR-017) — sending their full text to an LLM for parsing would create a new exfiltration path through provider logs. The engine must also run inside the sources list endpoint (per-row detection), so it has to be cheap, deterministic and dependency-free. Offsets cross a Python backend and a JavaScript frontend, and JS strings index by UTF-16 code units while essay text contains emoji and CJK — the two calibers drift exactly where annotations land.

## Decision

**A pure rule engine (regex + paragraph heuristics) in phase 1, storing per-section confidence for a future model-assisted pass; results are re-computable on demand; offsets are Unicode code point indices everywhere.**

- The engine (`open_notebook/domain/ruankao_essay_structure.py`) takes only the full text: length hard gates, a header-or-keyword abstract rule, a closing-marker rule, a `第二问` marker rule, sequential-word (`首先/其次/…`) argument grouping with length-band splitting/merging fallbacks. Output is sections with `type/start_offset/end_offset/char_count/confidence` plus an overall confidence; `is_essay` is overall ≥ 0.5 with earlier hard returns. No AI call, no I/O, no state.
- One stored result per source (`ruankao_essay_structure`, migration 45, unique on source, cascade-deleted with it); `POST /api/ruankao/essay-structure/analyze` re-runs detection and replaces (or deletes, when the text is no longer an essay) the stored row. Consumers: the sources list pre-filters candidates by a length band in SQL then runs the in-memory detector on those rows only (its `is_essay` is computed per request, not stored); the source-detail `is_essay` runs the engine inline on the full text (stateless, writes no row — the engine is cheap and deterministic, so inline is fine); the reading desk reads the stored row and re-analyzes only on the explicit button.
- Confidence is persisted per section but drives nothing yet; it reserves the seam for a future model pass without another migration.
- **Offset caliber (pinned here, in the `api/models.py` field descriptions and `frontend/src/lib/ruankao/essay-text.ts`)**: `start_offset`/`end_offset` are Unicode code point indices into the full text, invariant `full_text[s:e]` equals the section text and `char_count == e-s`, adjacent-section gaps whitespace-only. Python satisfies it naturally; the frontend converts with `Array.from` (`sliceCodePoints`) — the only slicing exit — and re-verifies all invariants client-side before rendering cards, falling back to plain text on any failure.

## Alternatives considered

- **LLM parsing of the essay text** — rejected: red-line material would reach providers (ADR-017); non-deterministic output cannot back a list-endpoint flag; per-row cost.
- **No storage — parse on every read** — rejected: the reading desk and annotations need stable offsets between requests; re-detecting per request invites flicker and wasted work. Re-analyze is one explicit click instead.
- **UTF-16 / byte offsets** — rejected: byte offsets are language-bound (Surreal `string::len` ambiguity already bit the list prefilter); UTF-16 breaks on astral chars. Code points are the only caliber invariant across Python, JS and the annotation anchors.

## Consequences

- Rule quality bounds everything: unusual layouts degrade to lower confidence or a plain-text reading desk — acceptable for phase 1; the confidence column is the upgrade seam.
- Any new consumer of section offsets must go through `sliceCodePoints` (frontend) or Python slicing; a raw JS `.slice()` on these offsets is a latent astral-char bug and lint cannot catch it.
- The structure table joins the export package (format v5), so a restore keeps sections; re-analysis remains available when the rule improves.
