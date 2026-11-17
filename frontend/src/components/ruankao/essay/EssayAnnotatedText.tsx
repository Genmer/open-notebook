'use client'

import type { CSSProperties } from 'react'

import type { SourceAnnotation } from '@/lib/api/source-annotations'
import type { RuankaoEssaySection } from '@/lib/api/ruankao-essay-structure'
import { buildAnnotatedSegments, sliceCodePoints } from '@/lib/ruankao/essay-text'

// 批注墨色（原型视觉色值；语义色名 gold/fern/plum/slate/clay 走存储枚举）
export const ESSAY_INK_HEX: Record<string, string> = {
  gold: '#eab308',
  fern: '#22c55e',
  plum: '#3b82f6',
  slate: '#ef4444',
  clay: '#a855f7',
}

export function annotationSpanStyle(annotation: {
  color: string
  line_style: string
}): CSSProperties {
  const hex = ESSAY_INK_HEX[annotation.color] ?? ESSAY_INK_HEX.gold
  if (annotation.line_style === 'mark') {
    return {
      background: `color-mix(in oklab, ${hex} 32%, transparent)`,
      boxDecorationBreak: 'clone',
      WebkitBoxDecorationBreak: 'clone',
      borderRadius: '2px',
      padding: '0 1px',
    }
  }
  return {
    textDecorationColor: hex,
    textDecorationThickness: '2px',
    textUnderlineOffset: '3px',
  }
}

export interface LocatedAnnotation {
  annotation: SourceAnnotation
  startOffset: number // 段内 code point 下标
  endOffset: number
}

/**
 * 批注重定位：锚点 offset 落在本段且 quote 命中 → 用锚点；未命中 → 段内
 * 首个 quote 出现处；再未命中 → null（孤儿：不渲染 span，面板标未定位）。
 */
export function locateAnnotation(
  section: RuankaoEssaySection,
  sectionText: string,
  annotation: SourceAnnotation,
): LocatedAnnotation | null {
  const anchor = annotation.text_anchor
  const quote = anchor?.quote ?? annotation.quote ?? ''
  if (!quote) return null

  const byOffset = (): LocatedAnnotation | null => {
    const start = anchor?.start_offset
    const end = anchor?.end_offset
    if (typeof start !== 'number' || typeof end !== 'number') return null
    const localStart = start - section.start_offset
    const localEnd = end - section.start_offset
    if (localStart < 0 || localEnd > section.char_count || localEnd <= localStart) {
      return null
    }
    if (sliceCodePoints(sectionText, localStart, localEnd) !== quote) return null
    return { annotation, startOffset: localStart, endOffset: localEnd }
  }

  const anchored = byOffset()
  if (anchored) return anchored

  const chars = Array.from(sectionText)
  const quoteChars = Array.from(quote)
  const first = chars.findIndex(
    (_, i) =>
      i + quoteChars.length <= chars.length &&
      quoteChars.every((c, j) => chars[i + j] === c),
  )
  if (first < 0) return null
  return { annotation, startOffset: first, endOffset: first + quoteChars.length }
}

interface EssayAnnotatedTextProps {
  section: RuankaoEssaySection
  sectionText: string
  annotations: SourceAnnotation[]
}

/** 段内批注渲染：按重定位结果拆 span，孤儿批注不渲染（面板仍可见）。 */
export function EssayAnnotatedText({
  section,
  sectionText,
  annotations,
}: EssayAnnotatedTextProps) {
  const located = annotations
    .map((a) => locateAnnotation(section, sectionText, a))
    .filter((x): x is LocatedAnnotation => x !== null)
  const wrapped = located.map((l) => ({
    start_offset: l.startOffset,
    end_offset: l.endOffset,
    located: l,
  }))
  const segments = buildAnnotatedSegments(sectionText, wrapped)

  return (
    <span data-testid={`essay-annotated-${section.type}`}>
      {segments.map((seg, i) =>
        seg.annotation ? (
          <span
            key={i}
            style={annotationSpanStyle(seg.annotation.located.annotation)}
            className={
              seg.annotation.located.annotation.line_style === 'wavy'
                ? 'underline decoration-wavy'
                : seg.annotation.located.annotation.line_style === 'straight'
                  ? 'underline'
                  : undefined
            }
            data-annotation-id={seg.annotation.located.annotation.id}
            data-testid={`essay-anno-span-${seg.annotation.located.annotation.id}`}
          >
            {seg.text}
          </span>
        ) : (
          <span key={i}>{seg.text}</span>
        ),
      )}
    </span>
  )
}
