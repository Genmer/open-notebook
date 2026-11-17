import { describe, expect, it } from 'vitest'

import {
  buildAnnotatedSegments,
  protoColorToToken,
  sliceCodePoints,
  verifySections,
} from './essay-text'

describe('sliceCodePoints', () => {
  it('按 code point 切片（emoji 占 1 位）', () => {
    const text = '📝摘要正文📌结尾'
    expect(sliceCodePoints(text, 0, 1)).toBe('📝')
    expect(sliceCodePoints(text, 1, 5)).toBe('摘要正文')
    expect(sliceCodePoints(text, 6, 8)).toBe('结尾')
    // UTF-16 口径会切坏 emoji；code point 口径不会
    expect(sliceCodePoints(text, 0, 1).length).toBe(2)
  })

  it('越界与空切片', () => {
    expect(sliceCodePoints('abc', 0, 99)).toBe('abc')
    expect(sliceCodePoints('abc', 2, 2)).toBe('')
  })
})

describe('verifySections', () => {
  const fullText = '摘要段。\n背景段。\n论点段。'

  it('合法分段通过', () => {
    expect(
      verifySections(fullText, [
        { type: 'abstract', start_offset: 0, end_offset: 4, char_count: 4 },
        { type: 'background', start_offset: 5, end_offset: 9, char_count: 4 },
        { type: 'closing', start_offset: 10, end_offset: 13, char_count: 3 },
      ]),
    ).toBe(true)
  })

  it('缝隙含非空白字符拒绝', () => {
    expect(
      verifySections('甲乙丙丁', [
        { type: 'a', start_offset: 0, end_offset: 2, char_count: 2 },
        { type: 'b', start_offset: 2, end_offset: 4, char_count: 2 },
      ]),
    ).toBe(true) // 相邻无缝
    expect(
      verifySections('甲乙丙丁', [
        { type: 'a', start_offset: 0, end_offset: 2, char_count: 2 },
        // 缝隙 = 丙丁（非空白）→ 拒绝
        { type: 'b', start_offset: 4, end_offset: 4, char_count: 0 },
      ]),
    ).toBe(false)
  })

  it('char_count 不一致拒绝', () => {
    expect(
      verifySections('甲乙丙', [
        { type: 'a', start_offset: 0, end_offset: 3, char_count: 2 },
      ]),
    ).toBe(false)
  })

  it('重叠/越界/空段/空数组拒绝', () => {
    const sec = (s: number, e: number) => ({
      type: 'a',
      start_offset: s,
      end_offset: e,
      char_count: e - s,
    })
    expect(verifySections('甲乙丙丁', [sec(0, 2), sec(1, 3)])).toBe(false)
    expect(verifySections('甲乙', [sec(0, 99)])).toBe(false)
    expect(verifySections('甲乙', [sec(1, 1)])).toBe(false)
    expect(verifySections('甲乙', [])).toBe(false)
  })

  it('emoji 全文与分段一致（code point 口径）', () => {
    const text = '📝甲乙\n丙丁📌'
    expect(
      verifySections(text, [
        { type: 'a', start_offset: 0, end_offset: 3, char_count: 3 },
        { type: 'b', start_offset: 4, end_offset: 6, char_count: 2 },
      ]),
    ).toBe(true)
  })
})

describe('buildAnnotatedSegments', () => {
  it('按 offset 拆交错片段', () => {
    const segs = buildAnnotatedSegments('甲乙丙丁戊', [
      { id: '1', start_offset: 1, end_offset: 3 },
    ])
    expect(segs).toEqual([
      { text: '甲' },
      { text: '乙丙', annotation: { id: '1', start_offset: 1, end_offset: 3 } },
      { text: '丁戊' },
    ])
  })

  it('重叠保留先出现者、越界裁剪', () => {
    // id1 先起（0），id2 与其后半重叠：id2 只保留剩余 3..4
    const segs = buildAnnotatedSegments('甲乙丙丁', [
      { id: '1', start_offset: 0, end_offset: 3 },
      { id: '2', start_offset: 2, end_offset: 4 },
    ])
    expect(segs.map((s) => s.annotation?.id)).toEqual(['1', '2'])
    expect(segs[0].text).toBe('甲乙丙')
    expect(segs[1].text).toBe('丁')

    // 负起点/超终点裁剪到段内
    const clipped = buildAnnotatedSegments('甲乙丙', [
      { id: '3', start_offset: -5, end_offset: 99 },
    ])
    expect(clipped).toEqual([
      { text: '甲乙丙', annotation: { id: '3', start_offset: -5, end_offset: 99 } },
    ])
  })

  it('整段无批注返回单片段', () => {
    expect(buildAnnotatedSegments('甲乙', [])).toEqual([{ text: '甲乙' }])
  })
})

describe('protoColorToToken', () => {
  it('原型色名映射到语义 token', () => {
    expect(protoColorToToken('yellow')).toBe('gold')
    expect(protoColorToToken('green')).toBe('fern')
    expect(protoColorToToken('blue')).toBe('plum')
    expect(protoColorToToken('red')).toBe('slate')
    expect(protoColorToToken('purple')).toBe('clay')
    expect(protoColorToToken('gold')).toBe('gold')
    expect(protoColorToToken('unknown')).toBe('unknown')
  })
})
