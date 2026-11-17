'use client'

import type { ReactNode } from 'react'
import { CircleHelp } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { useTranslation } from '@/lib/hooks/use-translation'
import type { RuankaoEssaySection } from '@/lib/api/ruankao-essay-structure'

// 分段名 i18n 键：全字面量映射（未用键检测靠源码文本扫描，模板串会漏报）
const SECTION_NAME_KEYS: Record<string, string> = {
  abstract: 'ruankao.essay.read.sectionNames.abstract',
  background: 'ruankao.essay.read.sectionNames.background',
  q2: 'ruankao.essay.read.sectionNames.q2',
  arg1: 'ruankao.essay.read.sectionNames.arg1',
  arg2: 'ruankao.essay.read.sectionNames.arg2',
  arg3: 'ruankao.essay.read.sectionNames.arg3',
  arg4: 'ruankao.essay.read.sectionNames.arg4',
  closing: 'ruankao.essay.read.sectionNames.closing',
}

export function essaySectionNameKey(type: string): string {
  return SECTION_NAME_KEYS[type] ?? SECTION_NAME_KEYS.arg1
}

interface EssaySectionCardProps {
  section: RuankaoEssaySection
  /** 段全文文本（code point 切片结果），供「问一问」注入上下文。 */
  sectionText: string
  /** 问一问：整段加入 QuickAsk 上下文（批11 接 contextInject，本批占位）。 */
  onAsk?: (section: RuankaoEssaySection, sectionText: string) => void
  children?: ReactNode
}

export function EssaySectionCard({
  section,
  sectionText,
  onAsk,
  children,
}: EssaySectionCardProps) {
  const { t } = useTranslation()
  const sectionName = t(essaySectionNameKey(section.type))
  const askDisabled = !onAsk || sectionText.trim() === ''

  return (
    <section
      className={`essay-section-card essay-sec-${section.type} rounded-r-lg px-4 py-3 transition-colors`}
      data-essay-section={section.type}
      data-quick-ask-label={sectionName}
      data-testid={`essay-section-${section.type}`}
    >
      <header className="mb-1.5 flex flex-wrap items-center gap-2">
        <span
          className="text-xs font-semibold"
          style={{ color: 'var(--sec)' }}
          data-testid={`essay-section-name-${section.type}`}
        >
          {sectionName}
        </span>
        <span className="font-mono text-xs tabular-nums text-muted-foreground">
          {t('ruankao.essay.read.charCount', { count: section.char_count })}
        </span>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="ml-auto h-7 gap-1 px-2 text-xs"
          disabled={askDisabled}
          title={t('ruankao.essay.read.askSectionHint')}
          data-testid={`essay-section-ask-${section.type}`}
          onClick={() => onAsk?.(section, sectionText)}
        >
          <CircleHelp className="h-3.5 w-3.5" />
          {t('ruankao.essay.read.askSection')}
        </Button>
      </header>
      {/* 划词 offset 以本 div 文本为基准（header 段名/字数不计入） */}
      <div
        className="whitespace-pre-wrap break-words text-sm leading-7"
        data-essay-section-body=""
      >
        {children ?? sectionText}
      </div>
    </section>
  )
}
