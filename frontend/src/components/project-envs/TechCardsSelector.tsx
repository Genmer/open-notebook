'use client'

import { useEffect, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Info, Loader2, RefreshCw, Sparkles, Wand2 } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { useTranslation } from '@/lib/hooks/use-translation'
import { QUERY_KEYS } from '@/lib/api/query-client'
import { projectEnvsApi } from '@/lib/api/project-envs'
import { LlmStreamEventError } from '@/lib/api/sse'
import { useLlmProgressStream } from '@/lib/hooks/use-llm-progress-stream'
import { useSaveCreationBox } from '@/lib/hooks/use-project-envs'
import type { ProjectEnvTechCard } from '@/lib/types/api'
import type { TechItem, TechKind } from '@/lib/utils/env-structure'
import { creationErrorInfo, creationErrorKey } from './creation-error'
import { accentOf } from './env-accent'
import { CreationPromptInput } from './CreationPromptInput'
import { LlmProgressPanel } from '@/components/common/LlmProgressPanel'
import { TechStackCards } from './TechStackCards'

interface TechCardsSelectorProps {
  envId: string
  title: string
  // 已确认框「返回修改」时的回填（首次进入为空）
  initialCards: ProjectEnvTechCard[]
  initialParagraph: string
  // 随框 save 持久化的提示词回填
  initialPrompt?: string
  // 挂载时该框已有后台生成在途（running_stages 命中）→ attach_only 续看
  initiallyRunning?: boolean
  onSaved: () => void
}

function isSelected(card: ProjectEnvTechCard): boolean {
  return card.selected !== false
}

// 创造模式技术栈框：卡片多选（默认全选）+ 增量补卡/美化 + 段落同步 + 保存。
// 四动作全走流式（实时进度面板）；停止=转为后台继续（服务端跑完落库）。
// 响应卡与本地卡按卡名合并保住本地勾选态；双串行调用的阶段回退（卡片→
// 段落各走 waiting/generating）由 hook 最新事件获胜口径自然容忍。
export function TechCardsSelector({
  envId,
  title,
  initialCards,
  initialParagraph,
  initialPrompt = '',
  initiallyRunning = false,
  onSaved,
}: TechCardsSelectorProps) {
  const { t } = useTranslation()
  const [cards, setCards] = useState<ProjectEnvTechCard[]>(initialCards)
  const [paragraph, setParagraph] = useState(initialParagraph)
  const [prompt, setPrompt] = useState(initialPrompt)
  const [newNames, setNewNames] = useState<ReadonlySet<string>>(new Set())
  const [actionError, setActionError] = useState<unknown>(null)
  const promptTrimmed = prompt.trim()

  const progress = useLlmProgressStream()
  const saveMutation = useSaveCreationBox()
  const queryClient = useQueryClient()
  const busy = progress.status === 'running' || saveMutation.isPending

  const accent = accentOf(envId)
  const selectedNames = new Set(cards.filter(isSelected).map((card) => card.name))
  const hasCards = cards.length > 0

  const refreshCreation = () => {
    queryClient.invalidateQueries({ queryKey: QUERY_KEYS.projectEnvCreation(envId) })
    queryClient.invalidateQueries({ queryKey: ['project-envs'] })
  }

  // 响应卡与本地卡按卡名合并：同名保本地（勾选态），新名进 newNames 高亮
  const mergeCards = (responseCards: ProjectEnvTechCard[]) => {
    const localByName = new Map(cards.map((card) => [card.name, card]))
    const fresh: string[] = []
    const merged = responseCards.map((responseCard) => {
      const local = localByName.get(responseCard.name)
      if (local) return local
      fresh.push(responseCard.name)
      return responseCard
    })
    setCards(merged)
    setNewNames(new Set(fresh))
  }

  const startGenerate = (attachOnly: boolean) => {
    setActionError(null)
    progress
      .run(
        (onEvent, signal) =>
          projectEnvsApi.generateCreationBoxStream(envId, 'tech_stack', {
            ...(attachOnly
              ? { attachOnly: true }
              : promptTrimmed
                ? { prompt: promptTrimmed }
                : {}),
            onEvent,
            signal,
          }),
        { detachOnAbort: true },
      )
      .then((result) => {
        if (!result) return
        setNewNames(new Set())
        setCards(result.cards ?? [])
        setParagraph(result.paragraph ?? '')
        refreshCreation()
      })
  }

  const handleRegenerate = (mode: 'more' | 'polish') => {
    setActionError(null)
    progress
      .run(
        (onEvent, signal) =>
          projectEnvsApi.regenerateCreationCardsStream(
            envId,
            { mode, ...(promptTrimmed ? { prompt: promptTrimmed } : {}) },
            { onEvent, signal },
          ),
        { detachOnAbort: true },
      )
      .then((result) => {
        if (!result) return
        mergeCards(result.cards)
        if (result.paragraph) setParagraph(result.paragraph)
        refreshCreation()
      })
  }

  const handleSyncParagraph = () => {
    setActionError(null)
    progress
      .run(
        (onEvent, signal) =>
          projectEnvsApi.deriveCreationParagraphStream(
            envId,
            {
              cards: cards.filter(isSelected),
              ...(promptTrimmed ? { prompt: promptTrimmed } : {}),
            },
            { onEvent, signal },
          ),
        { detachOnAbort: true },
      )
      .then((result) => {
        if (!result) return
        setParagraph(result.paragraph)
        refreshCreation()
      })
  }

  // 挂载时：在途（切框/重开向导）→ attach_only 重挂续看；框完全为空（从未
  // 生成过）→ 自动开始生成，进框即见进度与候选卡片，无需先点一次生成
  const attachedOnceRef = useRef(false)
  useEffect(() => {
    if (attachedOnceRef.current) return
    attachedOnceRef.current = true
    if (initiallyRunning) {
      startGenerate(true)
    } else if (initialCards.length === 0 && !initialParagraph.trim()) {
      startGenerate(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 流失败 → 错误 banner（reason 分流协议不变）
  useEffect(() => {
    if (progress.status !== 'error') return
    setActionError(
      new LlmStreamEventError(
        progress.errorReason ?? 'error',
        progress.errorMessage ?? undefined,
      ),
    )
  }, [progress.status, progress.errorReason, progress.errorMessage])

  const toggleCard = (name: string) => {
    setCards((prev) =>
      prev.map((card) =>
        card.name === name ? { ...card, selected: !isSelected(card) } : card
      )
    )
  }

  const handleSave = () => {
    if (!paragraph.trim() || selectedNames.size === 0 || busy) return
    setActionError(null)
    saveMutation.mutate(
      {
        envId,
        stage: 'tech_stack',
        data: {
          cards,
          paragraph: paragraph.trim(),
          ...(promptTrimmed ? { prompt: promptTrimmed } : {}),
        },
      },
      {
        onSuccess: () => onSaved(),
        onError: (error) => setActionError(error),
      }
    )
  }

  const items: TechItem[] = cards.map((card) => ({
    name: card.name,
    version: card.version ?? null,
    kind: card.kind as TechKind,
  }))
  const descriptions = Object.fromEntries(
    cards.map((card) => [card.name, card.description ?? ''])
  )

  const errorBanner = actionError
    ? (() => {
        const info = creationErrorInfo(actionError)
        return (
          <div
            className="flex items-center gap-2 rounded-lg border border-warn/30 bg-warn-tint/50 px-3 py-2 text-xs text-warn"
            data-testid="creation-tech-error"
          >
            <Info className="h-3.5 w-3.5 shrink-0" />
            <span>{t(creationErrorKey(info.reason))}</span>
          </div>
        )
      })()
    : null

  return (
    <div className="space-y-3" data-testid="creation-editor-tech_stack">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="text-sm font-medium">{title}</span>
          <span className="text-xs text-muted-foreground">
            {t('projectEnvs.creation.cardsSelectedCount', { count: selectedNames.size })}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 gap-1 text-xs text-teal"
            disabled={busy}
            onClick={() => handleRegenerate('more')}
            data-testid="creation-tech-regenerate"
          >
            {progress.status === 'running' ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <RefreshCw className="h-3.5 w-3.5" />
            )}
            {t('projectEnvs.creation.regenerate')}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 gap-1 text-xs text-teal"
            disabled={busy || !hasCards}
            onClick={() => handleRegenerate('polish')}
            data-testid="creation-tech-polish"
          >
            <Wand2 className="h-3.5 w-3.5" />
            {t('projectEnvs.creation.polish')}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 gap-1 text-xs text-muted-foreground"
            disabled={busy || selectedNames.size === 0}
            onClick={handleSyncParagraph}
            data-testid="creation-tech-sync"
          >
            {progress.status === 'running' ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Sparkles className="h-3.5 w-3.5" />
            )}
            {t('projectEnvs.creation.syncParagraph')}
          </Button>
        </div>
      </div>

      {progress.status === 'running' && (
        <LlmProgressPanel
          title={t('projectEnvs.creation.generating')}
          metrics={progress.metrics}
          stage={progress.stage ?? 'preparing'}
          testId="creation-progress-tech_stack"
          onStop={progress.abort}
          stopLabel={t('common.llmStream.detach')}
        />
      )}

      <CreationPromptInput
        idPrefix="creation-prompt-tech_stack"
        value={prompt}
        onChange={setPrompt}
        disabled={busy}
      />

      {hasCards ? (
        <TechStackCards
          items={items}
          accent={accent}
          narrative={paragraph}
          selectable
          selectedNames={selectedNames}
          onToggleCard={toggleCard}
          newNames={newNames}
          descriptions={descriptions}
          showAll
        />
      ) : (
        <div className="space-y-2 rounded-lg border border-dashed p-4">
          <p className="text-xs text-muted-foreground">
            {t('projectEnvs.creation.techEmptyHint')}
          </p>
          <Button
            size="sm"
            disabled={busy}
            onClick={() => startGenerate(false)}
            data-testid="creation-generate-tech_stack"
          >
            {progress.status === 'running' && (
              <Loader2 className="h-4 w-4 animate-spin" />
            )}
            <Sparkles className="h-3.5 w-3.5" />
            {t('projectEnvs.creation.generate')}
          </Button>
        </div>
      )}
      {errorBanner}
      <div className="flex items-center justify-end">
        <Button
          size="sm"
          disabled={!paragraph.trim() || selectedNames.size === 0 || busy}
          onClick={handleSave}
          data-testid="creation-save-tech_stack"
        >
          {saveMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
          {t('projectEnvs.creation.save')}
        </Button>
      </div>
    </div>
  )
}
