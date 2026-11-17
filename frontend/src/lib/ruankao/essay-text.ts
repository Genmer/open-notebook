// 论文分段文本工具：code point 口径的唯一出口（ADR-021）。
// JS string 下标按 UTF-16 code unit 计数，emoji 会占 2 位——与后端/批注
// 的 Unicode code point 口径不一致，所以这里统一 Array.from 转换后再切。

export interface SectionLike {
  type: string
  start_offset: number
  end_offset: number
  char_count: number
}

/** code point 口径切片：等价 Python full_text[start:end]。 */
export function sliceCodePoints(text: string, start: number, end: number): string {
  return Array.from(text).slice(start, end).join('')
}

// 零宽字符：md 语料的"空行"常含它们，与后端 _ZW_CHARS 口径一致
const ZW_CHARS = new Set(['\u200b', '\u200c', '\u200d', '\ufeff'])

function isWhitespaceOnly(text: string): boolean {
  return [...text].every((ch) => /\s/.test(ch) || ZW_CHARS.has(ch))
}

/**
 * 校验分段是否与全文自洽（首尾相接、缝隙仅空白、char_count 一致、切片
 * 非空）。渲染前的硬门槛：任一失败回落纯文本整块。
 */
export function verifySections(fullText: string, sections: SectionLike[]): boolean {
  if (!sections.length) return false
  const chars = Array.from(fullText)
  let prevEnd = 0
  for (const sec of sections) {
    if (!Number.isInteger(sec.start_offset) || !Number.isInteger(sec.end_offset)) {
      return false
    }
    if (sec.start_offset < prevEnd || sec.start_offset < 0) return false
    if (sec.end_offset <= sec.start_offset || sec.end_offset > chars.length) {
      return false
    }
    if (sec.char_count !== sec.end_offset - sec.start_offset) return false
    const gap = chars.slice(prevEnd, sec.start_offset).join('')
    if (gap !== '' && !isWhitespaceOnly(gap)) return false
    const sliced = chars.slice(sec.start_offset, sec.end_offset).join('')
    if (!sliced.trim()) return false
    prevEnd = sec.end_offset
  }
  return true
}

export interface AnchorSegment<T> {
  text: string
  annotation?: T
}

/**
 * 按批注（offset 相对所在段文本，code point）把段文本拆成交错片段；
 * 重叠批注保留先出现者，越界部分裁剪，片段顺序与原文一致。
 */
export function buildAnnotatedSegments<
  T extends { start_offset: number; end_offset: number },
>(sectionText: string, annotations: T[]): AnchorSegment<T>[] {
  const chars = Array.from(sectionText)
  const clipped = annotations
    .map((a) => ({
      a,
      s: Math.max(0, Math.floor(a.start_offset)),
      e: Math.min(chars.length, Math.ceil(a.end_offset)),
    }))
    .filter((x) => x.e > x.s)
    .sort((x, y) => x.s - y.s || x.e - y.e)

  const segments: AnchorSegment<T>[] = []
  let cursor = 0
  for (const { a, s, e } of clipped) {
    const start = Math.max(cursor, s)
    if (start >= e) continue
    if (start > cursor) segments.push({ text: chars.slice(cursor, start).join('') })
    segments.push({ text: chars.slice(start, e).join(''), annotation: a })
    cursor = e
  }
  if (cursor < chars.length) segments.push({ text: chars.slice(cursor).join('') })
  return segments
}

// 原型色名 → 批注语义色 token（gold/fern/plum/slate/clay），仅前端视觉映射
const PROTO_COLOR_TO_TOKEN: Record<string, string> = {
  yellow: 'gold',
  green: 'fern',
  blue: 'plum',
  red: 'slate',
  purple: 'clay',
}

export function protoColorToToken(name: string): string {
  return PROTO_COLOR_TO_TOKEN[name] ?? name
}
