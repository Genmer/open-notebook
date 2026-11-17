# ADR-022: QuickAsk context is explicit pickup only — 问一问 rides the single-source-chat exception, no red-line filter inside the channel

- **Status**: Accepted
- **Date**: 2026-10
- **Related**: ADR-017 (model-essay red line), ADR-018 (local-first user data)

## Context

QuickAsk (快捷问答) is the global side card with an element picker that assembles page content as chat context. The essay workbench added two whole-section entry points: the reading desk's per-section 问一问 button (model-essay text, red-line material) and the writing desk's five section cards (the user's own draft, local per ADR-018). The question was whether the injection channel needs ADR-017's fail-closed filter, and whether the desk should auto-attach its current section as implicit context.

## Decision

**A module-level store (`frontend/src/lib/quick-ask/context-inject.ts`) carrying only explicitly pushed blocks; 问一问 on a red-line source rides ADR-017's single-source-chat exception semantics — the channel itself adds no filter.**

- Push side: `pushQuickAskContext({label, text})` from an explicit user action only (a button click). No effect, no observer, no automatic attachment ever pushes.
- Receive side: QuickAskHost subscribes once — dedup by label+text, the existing 12-block cap, open-on-push. Blocks join the same context payload as picked elements (same 8000-char cap); nothing new reaches the backend beyond the existing quick-chat request shape.
- Red-line caliber: asking about a marked model essay in QuickAsk is the user explicitly opening that essay — the same standing as single-source chat in ADR-017. The red line filters retrieval (what the system surfaces on its own); it does not intercept content the user deliberately hands over. So the channel applies no mark check, and 问一问 is not a leak by construction.
- The element picker's chip label prefers the nearest `data-quick-ask-label` ancestor so picked fragments report their section name — display only, same channel.

## Alternatives considered

- **Auto-attach the current section as implicit context** — rejected: silent context changes what the model sees without a user gesture; violates the explicit-pickup posture and makes turns unreproducible.
- **Apply the red-line filter to injected blocks** — rejected: the user is already looking at the essay and clicked the button; filtering their own explicit action duplicates ADR-017's exception channels as a second, divergent rule. The exception stays where ADR-017 pinned it.
- **Per-tab context buses instead of one global store** — rejected: one host consumes the channel; a bus per tab is unneeded surface.

## Consequences

- Everything in QuickAsk context is attributable to a visible user action — turn reproducibility is by construction.
- If a future feature wants to push without a click, it needs a new decision here; the store's push is module-public and that is the only guardrail.
- 问一问 on marked essays works like single-source chat: allowed, unfiltered, and confined to that conversation's request.
