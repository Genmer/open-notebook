'use client'

import {
  annotationSpanStyle,
} from '@/components/ruankao/essay/EssayAnnotatedText'
import {
  buildAnnotatedSegments,
  sliceCodePoints,
} from '@/lib/ruankao/essay-text'
import type {
  DraftAnnotation,
  RuankaoEssaySections,
} from '@/lib/ruankao/essay-drafts'

// 论点区渲染层的空行分段色阶（仅视觉，不进草稿 schema、不进守卫）
const ARG_LEVEL_HEX = ['#d97706', '#ea580c', '#e11d48']

/**
 * 草稿批注重定位：offset 处文本等于 quote → 用 offset；否则退回段内
 * 首次出现；再未命中 → null（孤儿：不渲染 span，面板标未定位）。
 */
export function locateDraftAnnotation(
  sectionText: string,
  annotation: DraftAnnotation,
): { start: number; end: number } | null {
  const quoteChars = Array.from(annotation.quote)
  const end = annotation.offset + quoteChars.length
  if (sliceCodePoints(sectionText, annotation.offset, end) === annotation.quote) {
    return { start: annotation.offset, end }
  }
  const chars = Array.from(sectionText)
  const first = chars.findIndex(
    (_, i) =>
      i + quoteChars.length <= chars.length &&
      quoteChars.every((c, j) => chars[i + j] === c),
  )
  if (first < 0) return null
  return { start: first, end: first + quoteChars.length }
}

interface ParagraphSpan {
  text: string
  start: number // 段首 code point 下标（相对整段字符串）
}

/** 按空行拆段（分隔符 = 至少一个空行），返回各段文本与段首 code point 下标。 */
function splitByBlankLine(text: string): ParagraphSpan[] {
  const out: ParagraphSpan[] = []
  const re = /\n[ \t\r]*\n+/
  let rest = text
  let base = 0
  while (rest) {
    const m = re.exec(rest)
    if (!m) {
      if (rest.trim()) out.push({ text: rest, start: base })
      break
    }
    const head = rest.slice(0, m.index)
    if (head.trim()) out.push({ text: head, start: base })
    base += Array.from(head).length + Array.from(m[0]).length
    rest = rest.slice(m.index + m[0].length)
  }
  return out
}

interface DraftPreviewSpan extends DraftAnnotation {
  start_offset: number
  end_offset: number
}

function AnnotationSpans({
  text,
  spans,
}: {
  text: string
  spans: DraftPreviewSpan[]
}) {
  const segments = buildAnnotatedSegments(text, spans)
  return (
    <>
      {segments.map((seg, i) =>
        seg.annotation ? (
          <span
            key={i}
            style={annotationSpanStyle({
              color: seg.annotation.color,
              line_style: seg.annotation.style,
            })}
            className={
              seg.annotation.style === 'wavy'
                ? 'underline decoration-wavy'
                : seg.annotation.style === 'straight'
                  ? 'underline'
                  : undefined
            }
            data-annotation-id={seg.annotation.id}
            data-testid={`essay-anno-span-${seg.annotation.id}`}
          >
            {seg.text}
          </span>
        ) : (
          <span key={i}>{seg.text}</span>
        ),
      )}
    </>
  )
}

interface EssayDraftPreviewProps {
  sectionKey: keyof RuankaoEssaySections
  text: string
  annotations: DraftAnnotation[]
}

/**
 * 写作台批注预览：非论点段整块渲染批注 span；论点段按空行拆出论点
 * 色阶（渲染层，arguments 桶 schema 不动），批注 offset 按整段字符串
 * 换算到段内后裁剪渲染。空段不渲染。
 */
export function EssayDraftPreview({
  sectionKey,
  text,
  annotations,
}: EssayDraftPreviewProps) {
  if (!text.trim()) return null

  const located = annotations
    .map((a) => ({ a, loc: locateDraftAnnotation(text, a) }))
    .filter((x): x is { a: DraftAnnotation; loc: { start: number; end: number } } => x.loc !== null)

  if (sectionKey !== 'arguments') {
    const spans = located.map(({ a, loc }) => ({
      ...a,
      start_offset: loc.start,
      end_offset: loc.end,
    }))
    return (
      <p
        className="mt-3 whitespace-pre-wrap break-words text-sm leading-relaxed text-muted-foreground"
        data-testid={`essay-draft-preview-${sectionKey}`}
      >
        <AnnotationSpans text={text} spans={spans} />
      </p>
    )
  }

  const paragraphs = splitByBlankLine(text)
  return (
    <div
      className="mt-3 space-y-2"
      data-testid={`essay-draft-preview-${sectionKey}`}
    >
      {paragraphs.map((para, i) => {
        const paraLen = Array.from(para.text).length
        const spans = located
          .filter(({ loc }) => loc.start < para.start + paraLen && loc.end > para.start)
          .map(({ a, loc }) => ({
            ...a,
            start_offset: Math.max(0, loc.start - para.start),
            end_offset: Math.min(paraLen, loc.end - para.start),
          }))
        const hex = ARG_LEVEL_HEX[i % ARG_LEVEL_HEX.length]
        return (
          <p
            key={i}
            className="whitespace-pre-wrap break-words border-l-2 pl-2 text-sm leading-relaxed"
            style={{
              borderColor: hex,
              background: `color-mix(in oklab, ${hex} 5%, transparent)`,
            }}
            data-testid={`essay-draft-arg-${i}`}
          >
            <AnnotationSpans text={para.text} spans={spans} />
          </p>
        )
      })}
    </div>
  )
}
