'use client'

import { useMemo } from 'react'

import { useTranslation } from '@/lib/hooks/use-translation'
import type { RuankaoEssaySection } from '@/lib/api/ruankao-essay-structure'
import { sliceCodePoints, verifySections } from '@/lib/ruankao/essay-text'
import { EssaySectionCard } from '@/components/ruankao/essay/EssaySectionCard'
import { useEssayStructure } from '@/lib/hooks/use-essay-structure'

interface EssayStructuredTextProps {
  sourceId: string
  fullText: string
  /** 问一问回调（批11 接 contextInject，本批可空）。 */
  onAskSection?: (section: RuankaoEssaySection, sectionText: string) => void
  /** 段正文渲染替换（批9 起换 EssayAnnotatedText，本批默认纯文本）。 */
  renderSectionBody?: (
    section: RuankaoEssaySection,
    sectionText: string,
  ) => React.ReactNode
}

/**
 * 查询 + 校验后的分段状态：有效 = 查询成功 && is_essay && verify 通过。
 * 校验失败/未识别/查询失败都视为无效，读模式回落纯文本整块（唯一出口）。
 */
export function useValidatedEssayStructure(sourceId: string, fullText: string) {
  const query = useEssayStructure(sourceId)
  const sections = query.data?.sections ?? []
  const valid = useMemo(
    () =>
      !query.isError &&
      query.data?.is_essay === true &&
      sections.length > 0 &&
      verifySections(fullText, sections),
    [query.isError, query.data?.is_essay, sections, fullText],
  )
  return { query, sections: valid ? sections : [], valid }
}

export function EssayStructuredText({
  sourceId,
  fullText,
  onAskSection,
  renderSectionBody,
}: EssayStructuredTextProps) {
  const { t } = useTranslation()
  const { valid, sections } = useValidatedEssayStructure(sourceId, fullText)

  if (!valid) {
    // 兜底：结构 error / analyzed:false / verify 失败 → 纯文本整块渲染
    return (
      <div
        className="whitespace-pre-wrap break-words font-mono text-sm leading-7"
        data-testid="ruankao-essay-read-text"
      >
        {fullText || t('sources.noContent')}
      </div>
    )
  }

  return (
    <div className="space-y-3" data-testid="ruankao-essay-structured">
      {sections.map((section) => {
        const sectionText = sliceCodePoints(
          fullText,
          section.start_offset,
          section.end_offset,
        )
        return (
          <EssaySectionCard
            key={section.type}
            section={section}
            sectionText={sectionText}
            onAsk={onAskSection}
          >
            {renderSectionBody
              ? renderSectionBody(section, sectionText)
              : undefined}
          </EssaySectionCard>
        )
      })}
    </div>
  )
}
