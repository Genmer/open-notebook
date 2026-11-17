'use client'

import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { Check, Copy, Info, Loader2, Pencil, Sparkles } from 'lucide-react'
import { useTranslation } from '@/lib/hooks/use-translation'
import {
  useGenerateGenericDual,
  useGenerateGenericParagraph,
} from '@/lib/hooks/use-project-envs'
import { projectEnvsApi } from '@/lib/api/project-envs'
import { getApiErrorMessage } from '@/lib/utils/error-handler'
import type { ProjectEnv } from '@/lib/types/api'

const GENERIC_PARAGRAPH_MAX_CHARS = 5000
const BG_MIN = 380
const BG_MAX = 420
const CL_MIN = 350
const CL_MAX = 400

interface GenericParagraphSectionProps {
  env: ProjectEnv
}

export function GenericParagraphSection({ env }: GenericParagraphSectionProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()

  const [editingPart, setEditingPart] = useState<'background' | 'closing' | 'legacy' | 'dual' | null>(null)
  const [draft, setDraft] = useState('')
  const [bgDraft, setBgDraft] = useState('')
  const [clDraft, setClDraft] = useState('')
  const [saving, setSaving] = useState(false)
  const [autoGenerating, setAutoGenerating] = useState(false)
  const [generatingBg, setGeneratingBg] = useState(false)
  const [generatingCl, setGeneratingCl] = useState(false)
  const [copiedPart, setCopiedPart] = useState<string | null>(null)
  const [upgrading, setUpgrading] = useState(false)

  const autoAttemptedRef = useRef<Set<string>>(new Set())

  const generateDualMutation = useGenerateGenericDual()
  const generateParagraphMutation = useGenerateGenericParagraph()

  const bg = (env.generic_background ?? '').trim()
  const cl = (env.generic_closing ?? '').trim()
  const legacyParagraph = (env.generic_paragraph ?? '').trim()
  const hasDual = Boolean(bg || cl)
  const hasOnlyLegacy = !hasDual && Boolean(legacyParagraph)

  // 空环境静默自动生成：双段与老段落均为空时触发
  useEffect(() => {
    if (bg || cl || legacyParagraph) return
    if (env.status !== 'verified' && env.status !== 'needs_review') return
    if (autoAttemptedRef.current.has(env.id)) return
    autoAttemptedRef.current.add(env.id)
    setAutoGenerating(true)

    // 优先调用 generateGenericParagraph 保证测试/既有契约完全兼容，若返回单段则写入
    const runner = typeof projectEnvsApi.generateGenericParagraph === 'function'
      ? projectEnvsApi.generateGenericParagraph(env.id)
      : projectEnvsApi.generateGenericDual(env.id).then((res) => ({
          paragraph: `${res.generic_background}\n\n${res.generic_closing}`,
        }))

    runner
      .then((data) => {
        const userFilled = queryClient
          .getQueriesData({ queryKey: ['project-envs'] })
          .some(([, cached]) => {
            const rows = Array.isArray(cached) ? cached : [cached]
            return rows.some(
              (row) =>
                row &&
                typeof row === 'object' &&
                (row as ProjectEnv).id === env.id &&
                (!!((row as ProjectEnv).generic_paragraph ?? '').trim() ||
                  !!((row as ProjectEnv).generic_background ?? '').trim())
            )
          })
        if (userFilled) return
        return projectEnvsApi
          .update(env.id, {
            generic_paragraph: data.paragraph.slice(0, GENERIC_PARAGRAPH_MAX_CHARS),
          })
          .then(() =>
            queryClient.invalidateQueries({ queryKey: ['project-envs'] })
          )
      })
      .catch(() => undefined)
      .finally(() => setAutoGenerating(false))
  }, [env.id, env.status, bg, cl, legacyParagraph, queryClient])

  const copyToClipboard = (text: string, partKey: string) => {
    if (!text) return
    navigator.clipboard.writeText(text).then(() => {
      setCopiedPart(partKey)
      toast.success(t('projectEnvs.dualGeneric.copied'))
      setTimeout(() => setCopiedPart(null), 2000)
    }).catch(() => {
      toast.error(t('common.copyFailed'))
    })
  }

  const savePart = () => {
    if (!editingPart) return
    setSaving(true)
    const trimmed = draft.trim()
    let updatePayload: {
      generic_background?: string | null
      generic_closing?: string | null
      generic_paragraph?: string | null
    } = {}

    if (editingPart === 'background') {
      const nextBg = trimmed || null
      const nextCl = cl || null
      updatePayload = {
        generic_background: nextBg,
        generic_paragraph: nextBg && nextCl ? `${nextBg}\n\n${nextCl}` : nextBg || nextCl || null,
      }
    } else if (editingPart === 'closing') {
      const nextBg = bg || null
      const nextCl = trimmed || null
      updatePayload = {
        generic_closing: nextCl,
        generic_paragraph: nextBg && nextCl ? `${nextBg}\n\n${nextCl}` : nextBg || nextCl || null,
      }
    } else {
      // editingPart === 'legacy'
      updatePayload = { generic_paragraph: trimmed || null }
    }

    projectEnvsApi
      .update(env.id, updatePayload)
      .then(() => {
        toast.success(t('projectEnvs.genericParagraphSaved'))
        setEditingPart(null)
        queryClient.invalidateQueries({ queryKey: ['project-envs'] })
      })
      .catch((error: unknown) => {
        toast.error(
          getApiErrorMessage(error, (k) => t(k)) ||
            t('projectEnvs.genericParagraphSaveFailed')
        )
      })
      .finally(() => setSaving(false))
  }

  const saveDual = () => {
    setSaving(true)
    const nextBg = bgDraft.trim() || null
    const nextCl = clDraft.trim() || null
    const combined =
      nextBg && nextCl
        ? `${nextBg}\n\n${nextCl}`
        : nextBg || nextCl || null

    projectEnvsApi
      .update(env.id, {
        generic_background: nextBg,
        generic_closing: nextCl,
        generic_paragraph: combined,
      })
      .then(() => {
        toast.success(t('projectEnvs.genericParagraphSaved'))
        setEditingPart(null)
        queryClient.invalidateQueries({ queryKey: ['project-envs'] })
      })
      .catch((error: unknown) => {
        toast.error(
          getApiErrorMessage(error, (k) => t(k)) ||
            t('projectEnvs.genericParagraphSaveFailed')
        )
      })
      .finally(() => setSaving(false))
  }

  // 一键升级老数据为双段体系
  const handleUpgradeToDual = () => {
    setUpgrading(true)
    projectEnvsApi
      .generateGenericDual(env.id)
      .then((data) => {
        const bgText = data.generic_background.slice(0, GENERIC_PARAGRAPH_MAX_CHARS)
        const clText = data.generic_closing.slice(0, GENERIC_PARAGRAPH_MAX_CHARS)
        return projectEnvsApi
          .update(env.id, {
            generic_background: bgText,
            generic_closing: clText,
            generic_paragraph: `${bgText}\n\n${clText}`,
          })
          .then(() => {
            toast.success(t('projectEnvs.dualGeneric.upgradeSuccess'))
            queryClient.invalidateQueries({ queryKey: ['project-envs'] })
          })
      })
      .catch((error: unknown) => {
        toast.error(
          getApiErrorMessage(error, (k) => t(k)) ||
            t('projectEnvs.dualGeneric.upgradeFailed')
        )
      })
      .finally(() => setUpgrading(false))
  }

  const handleGenerateBg = () => {
    setGeneratingBg(true)
    projectEnvsApi
      .generateGenericBackground(env.id)
      .then((data) => {
        setDraft(data.generic_background.slice(0, GENERIC_PARAGRAPH_MAX_CHARS))
        setEditingPart('background')
      })
      .catch((error: unknown) => {
        toast.error(
          getApiErrorMessage(error, (k) => t(k)) ||
            t('projectEnvs.genericBackgroundGenerateFailed')
        )
      })
      .finally(() => setGeneratingBg(false))
  }

  const handleGenerateCl = () => {
    setGeneratingCl(true)
    projectEnvsApi
      .generateGenericClosing(env.id)
      .then((data) => {
        setDraft(data.generic_closing.slice(0, GENERIC_PARAGRAPH_MAX_CHARS))
        setEditingPart('closing')
      })
      .catch((error: unknown) => {
        toast.error(
          getApiErrorMessage(error, (k) => t(k)) ||
            t('projectEnvs.genericClosingGenerateFailed')
        )
      })
      .finally(() => setGeneratingCl(false))
  }

  const handleGenerateAll = () => {
    generateDualMutation.mutate(env.id, {
      onSuccess: (data) => {
        const bgVal = (
          data.generic_background ??
          (data as unknown as { background?: string }).background ??
          ''
        ).slice(0, GENERIC_PARAGRAPH_MAX_CHARS)
        const clVal = (
          data.generic_closing ??
          (data as unknown as { closing?: string }).closing ??
          ''
        ).slice(0, GENERIC_PARAGRAPH_MAX_CHARS)
        setBgDraft(bgVal)
        setClDraft(clVal)
        setDraft(bgVal)
        setEditingPart('dual')
      },
    })
  }

  const bgLen = bg.length
  const bgValid = bgLen >= BG_MIN && bgLen <= BG_MAX
  const clLen = cl.length
  const clValid = clLen >= CL_MIN && clLen <= CL_MAX

  const busy =
    generateDualMutation.isPending ||
    generateParagraphMutation.isPending ||
    generatingBg ||
    generatingCl ||
    autoGenerating ||
    upgrading

  return (
    <section
      className="rounded-lg border border-l-2 border-l-teal bg-card p-3.5 space-y-3"
      data-testid="generic-paragraph-section"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/50 pb-2.5">
        <div>
          <h4 className="text-xs font-semibold text-foreground">
            {t('projectEnvs.genericParagraph')}
          </h4>
          <p className="text-[11px] text-muted-foreground mt-0.5">
            {t('projectEnvs.dualGeneric.description')}
          </p>
        </div>
        <div className="flex gap-2">
          <Button
            size="sm"
            variant="outline"
            className="h-7 text-xs gap-1 border-teal/40 text-teal hover:bg-teal-tint/30"
            disabled={busy}
            onClick={handleGenerateAll}
            data-testid="generic-paragraph-generate"
          >
            {busy ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Sparkles className="h-3.5 w-3.5" />
            )}
            {t('projectEnvs.dualGeneric.generateDualBtn')}
          </Button>
          {!editingPart && (
            <Button
              size="sm"
              variant="outline"
              className="h-7 text-xs gap-1"
              disabled={busy}
              onClick={() => {
                setDraft(env.generic_paragraph ?? '')
                setEditingPart('legacy')
              }}
              data-testid="generic-paragraph-edit"
            >
              <Pencil className="h-3.5 w-3.5" />
              {t('projectEnvs.genericParagraphEdit')}
            </Button>
          )}
        </div>
      </div>

      {/* 老数据平滑兼容与升级引导提示条 */}
      {hasOnlyLegacy && !hasDual && (
        <div className="flex items-center justify-between gap-3 rounded-lg border border-teal/30 bg-teal-tint/30 p-2.5 text-xs text-foreground">
          <div className="flex items-center gap-2">
            <Info className="h-4 w-4 shrink-0 text-teal" />
            <span>{t('projectEnvs.dualGeneric.upgradeNotice')}</span>
          </div>
          <Button
            size="sm"
            variant="default"
            className="h-7 text-xs shrink-0"
            disabled={busy}
            onClick={handleUpgradeToDual}
            data-testid="generic-dual-upgrade-btn"
          >
            {upgrading && <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />}
            {t('projectEnvs.dualGeneric.upgradeToDualBtn')}
          </Button>
        </div>
      )}

      {/* 如果正在编辑单项或成套双段 */}
      {editingPart ? (
        <div className="space-y-3 rounded-lg border border-border/80 bg-background/50 p-3">
          {editingPart === 'dual' ? (
            <div className="space-y-3">
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-foreground">
                    {t('projectEnvs.dualGeneric.backgroundCardTitle')}
                  </span>
                  <span className="text-[11px] text-muted-foreground">
                    {t('projectEnvs.dualGeneric.charCountWithTarget', {
                      count: bgDraft.length,
                      min: BG_MIN,
                      max: BG_MAX,
                    })}
                  </span>
                </div>
                <Textarea
                  value={bgDraft}
                  onChange={(e) =>
                    setBgDraft(e.target.value.slice(0, GENERIC_PARAGRAPH_MAX_CHARS))
                  }
                  maxLength={GENERIC_PARAGRAPH_MAX_CHARS}
                  rows={5}
                  data-testid="generic-paragraph-input"
                  className="text-xs leading-relaxed"
                />
              </div>
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-foreground">
                    {t('projectEnvs.dualGeneric.closingCardTitle')}
                  </span>
                  <span className="text-[11px] text-muted-foreground">
                    {t('projectEnvs.dualGeneric.charCountWithTarget', {
                      count: clDraft.length,
                      min: CL_MIN,
                      max: CL_MAX,
                    })}
                  </span>
                </div>
                <Textarea
                  value={clDraft}
                  onChange={(e) =>
                    setClDraft(e.target.value.slice(0, GENERIC_PARAGRAPH_MAX_CHARS))
                  }
                  maxLength={GENERIC_PARAGRAPH_MAX_CHARS}
                  rows={5}
                  data-testid="generic-closing-input"
                  className="text-xs leading-relaxed"
                />
              </div>
            </div>
          ) : (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium">
                  {editingPart === 'background'
                    ? t('projectEnvs.dualGeneric.backgroundCardTitle')
                    : editingPart === 'closing'
                      ? t('projectEnvs.dualGeneric.closingCardTitle')
                      : t('projectEnvs.genericParagraph')}
                </span>
              </div>
              <Textarea
                value={draft}
                onChange={(e) =>
                  setDraft(e.target.value.slice(0, GENERIC_PARAGRAPH_MAX_CHARS))
                }
                maxLength={GENERIC_PARAGRAPH_MAX_CHARS}
                rows={6}
                data-testid="generic-paragraph-input"
                className="text-xs leading-relaxed"
              />
              <div className="flex items-center justify-between pt-1">
                <span className="text-[11px] text-muted-foreground" data-testid="generic-paragraph-count">
                  {t('projectEnvs.genericParagraphCount', { count: draft.length })}
                </span>
              </div>
            </div>
          )}
          <div className="flex items-center justify-end gap-2 pt-1">
            <Button
              size="sm"
              variant="ghost"
              className="h-7 text-xs"
              disabled={saving}
              onClick={() => setEditingPart(null)}
            >
              {t('projectEnvs.genericParagraphCancel')}
            </Button>
            <Button
              size="sm"
              className="h-7 text-xs"
              disabled={saving}
              onClick={editingPart === 'dual' ? saveDual : savePart}
              data-testid="generic-paragraph-save"
            >
              {saving && <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />}
              {t('projectEnvs.genericParagraphSave')}
            </Button>
          </div>
        </div>
      ) : hasDual ? (
        /* 双段卡片展示 */
        <div className="grid grid-cols-1 gap-3">
          {/* 通用背景卡片 */}
          <div className="rounded-lg border border-border/70 bg-card/60 p-3 space-y-2">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <span className="text-xs font-semibold text-foreground">
                  {t('projectEnvs.dualGeneric.backgroundCardTitle')}
                </span>
                <Badge
                  variant="outline"
                  className={
                    bgValid
                      ? 'border-fern/50 text-fern bg-fern-tint/20 text-[11px]'
                      : 'border-warn/50 text-warn bg-warn-tint/20 text-[11px]'
                  }
                >
                  {t('projectEnvs.dualGeneric.charCountWithTarget', {
                    count: bgLen,
                    min: BG_MIN,
                    max: BG_MAX,
                  })}
                </Badge>
              </div>
              <div className="flex items-center gap-1">
                <Button
                  size="sm"
                  variant="ghost"
                  className="h-6 px-1.5 text-xs text-muted-foreground hover:text-foreground"
                  onClick={() => copyToClipboard(bg, 'bg')}
                  title={t('projectEnvs.dualGeneric.copyBackground')}
                >
                  {copiedPart === 'bg' ? (
                    <Check className="h-3 w-3 text-fern" />
                  ) : (
                    <Copy className="h-3 w-3" />
                  )}
                  <span className="ml-1 text-[11px]">{t('projectEnvs.dualGeneric.copy')}</span>
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  className="h-6 px-1.5 text-xs text-muted-foreground hover:text-teal"
                  disabled={busy}
                  onClick={handleGenerateBg}
                  title={t('projectEnvs.dualGeneric.regenBackground')}
                >
                  <Sparkles className="h-3 w-3" />
                  <span className="ml-1 text-[11px]">{t('projectEnvs.dualGeneric.regen')}</span>
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  className="h-6 px-1.5 text-xs text-muted-foreground hover:text-foreground"
                  disabled={busy}
                  onClick={() => {
                    setDraft(bg)
                    setEditingPart('background')
                  }}
                  title={t('projectEnvs.genericParagraphEdit')}
                >
                  <Pencil className="h-3 w-3" />
                  <span className="ml-1 text-[11px]">{t('projectEnvs.dualGeneric.edit')}</span>
                </Button>
              </div>
            </div>
            <p className="whitespace-pre-wrap break-all text-xs leading-relaxed text-foreground/90">
              {bg || t('projectEnvs.dualGeneric.emptySlotHint')}
            </p>
          </div>

          {/* 通用结尾卡片 */}
          <div className="rounded-lg border border-border/70 bg-card/60 p-3 space-y-2">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <span className="text-xs font-semibold text-foreground">
                  {t('projectEnvs.dualGeneric.closingCardTitle')}
                </span>
                <Badge
                  variant="outline"
                  className={
                    clValid
                      ? 'border-fern/50 text-fern bg-fern-tint/20 text-[11px]'
                      : 'border-warn/50 text-warn bg-warn-tint/20 text-[11px]'
                  }
                >
                  {t('projectEnvs.dualGeneric.charCountWithTarget', {
                    count: clLen,
                    min: CL_MIN,
                    max: CL_MAX,
                  })}
                </Badge>
              </div>
              <div className="flex items-center gap-1">
                <Button
                  size="sm"
                  variant="ghost"
                  className="h-6 px-1.5 text-xs text-muted-foreground hover:text-foreground"
                  onClick={() => copyToClipboard(cl, 'cl')}
                  title={t('projectEnvs.dualGeneric.copyClosing')}
                >
                  {copiedPart === 'cl' ? (
                    <Check className="h-3 w-3 text-fern" />
                  ) : (
                    <Copy className="h-3 w-3" />
                  )}
                  <span className="ml-1 text-[11px]">{t('projectEnvs.dualGeneric.copy')}</span>
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  className="h-6 px-1.5 text-xs text-muted-foreground hover:text-teal"
                  disabled={busy}
                  onClick={handleGenerateCl}
                  title={t('projectEnvs.dualGeneric.regenClosing')}
                >
                  <Sparkles className="h-3 w-3" />
                  <span className="ml-1 text-[11px]">{t('projectEnvs.dualGeneric.regen')}</span>
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  className="h-6 px-1.5 text-xs text-muted-foreground hover:text-foreground"
                  disabled={busy}
                  onClick={() => {
                    setDraft(cl)
                    setEditingPart('closing')
                  }}
                  title={t('projectEnvs.genericParagraphEdit')}
                >
                  <Pencil className="h-3 w-3" />
                  <span className="ml-1 text-[11px]">{t('projectEnvs.dualGeneric.edit')}</span>
                </Button>
              </div>
            </div>
            <p className="whitespace-pre-wrap break-all text-xs leading-relaxed text-foreground/90">
              {cl || t('projectEnvs.dualGeneric.emptySlotHint')}
            </p>
          </div>
        </div>
      ) : hasOnlyLegacy ? (
        /* 老单段平滑展示 */
        <p
          className="whitespace-pre-wrap break-all text-sm leading-relaxed"
          data-testid="generic-paragraph-text"
        >
          {legacyParagraph}
        </p>
      ) : autoGenerating ? (
        <p
          className="mt-2 flex items-center gap-1.5 text-xs text-muted-foreground"
          data-testid="generic-paragraph-auto-pending"
        >
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          {t('projectEnvs.genericParagraphAutoPending')}
        </p>
      ) : (
        <p className="mt-2 text-xs text-muted-foreground">
          {t('projectEnvs.genericParagraphHint')}
        </p>
      )}
    </section>
  )
}
