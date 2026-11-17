import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useEssaySelection } from './use-essay-selection'
import { sliceCodePoints } from '@/lib/ruankao/essay-text'

// DOM Range 的 node offset 按 UTF-16 code unit 计（emoji/扩展区字符占 2），
// 而 EssaySelection.localStart/End 是 code point 下标（ADR-021 口径）。
// 卡片结构与 EssaySectionCard 对齐：section > header 文本 + 正文 div
// （data-essay-section-body），offset 以正文 div 为 walk 根——header 文本
// 不计入段内下标。

let cleanupFns: Array<() => void> = []

function mountCard(type: string, headerText: string, ...texts: string[]): HTMLElement {
  const card = document.createElement('section')
  card.setAttribute('data-essay-section', type)
  const header = document.createElement('header')
  header.append(document.createTextNode(headerText))
  const body = document.createElement('div')
  body.setAttribute('data-essay-section-body', '')
  for (const text of texts) {
    const p = document.createElement('p')
    p.append(document.createTextNode(text))
    body.append(p)
  }
  card.append(header, body)
  document.body.append(card)
  cleanupFns.push(() => card.remove())
  return card
}

function selectRange(
  startNode: Node,
  startOffset: number,
  endNode: Node,
  endOffset: number,
  quote: string,
) {
  const range = document.createRange()
  range.setStart(startNode, startOffset)
  range.setEnd(endNode, endOffset)
  // jsdom 的 Range 未实现 getBoundingClientRect：补零值 rect（坐标不入断言）
  range.getBoundingClientRect = () =>
    ({ top: 10, left: 20, width: 30 }) as DOMRect
  const fake = {
    isCollapsed: false,
    rangeCount: 1,
    toString: () => quote,
    getRangeAt: () => range,
  }
  const spy = vi
    .spyOn(window, 'getSelection')
    .mockReturnValue(fake as unknown as Selection)
  cleanupFns.push(() => spy.mockRestore())
  return range
}

function fireMouseUp() {
  act(() => {
    document.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }))
  })
}

beforeEach(() => {
  cleanupFns = []
})

afterEach(() => {
  for (const fn of cleanupFns) fn()
  cleanupFns = []
})

describe('useEssaySelection（UTF-16 → code point 换算）', () => {
  it('含 𝕏/𠀀 扩展区字符的选区换算成 code point 下标不偏移', () => {
    // UTF-16 单元： 甲0 𝕏1-2 乙3 丙4 丁5 𠀀6-7 戊8 己9
    // code point：甲0 𝕏1 乙2 丙3 丁4 𠀀5 戊6 己7
    const card = mountCard('abstract', '摘要 250 字', '甲𝕏乙丙丁𠀀戊己')
    const textNode = card.querySelector('p')!.firstChild as Text
    // 选 UTF-16 单元 [3,6)：正文里的「乙丙丁」
    selectRange(textNode, 3, textNode, 6, '乙丙丁')

    const { result } = renderHook(() => useEssaySelection(true))
    fireMouseUp()

    expect(result.current.selection).not.toBeNull()
    expect(result.current.selection!.sectionType).toBe('abstract')
    // 正文无前置节点：乙丙丁 = code point [2,5)
    expect(result.current.selection!.localStart).toBe(2)
    expect(result.current.selection!.localEnd).toBe(5)
    expect(result.current.selection!.quote).toBe('乙丙丁')
    // 往返：按下标切片必须还原 quote（handleApplyAnnotation 的取词路径）
    expect(
      sliceCodePoints('甲𝕏乙丙丁𠀀戊己', 2, 5),
    ).toBe(result.current.selection!.quote)
  })

  it('头部文本（段名/字数）不计入段内下标：切片往返还原 quote', () => {
    // header 含 emoji（📝 占 1 个 code point），若误以整卡为根会被抬高
    const card = mountCard('arg1', '📝论点1 · 500 字', '甲𝕏乙丙丁𠀀戊己')
    const body = card.querySelector('[data-essay-section-body]')!
    const textNode = body.querySelector('p')!.firstChild as Text
    // 正文内 UTF-16 单元 [0,6)：甲𝕏乙丙丁 = code point [0,5)
    selectRange(textNode, 0, textNode, 6, '甲𝕏乙丙丁')

    const { result } = renderHook(() => useEssaySelection(true))
    fireMouseUp()

    expect(result.current.selection).not.toBeNull()
    expect(result.current.selection!.localStart).toBe(0)
    expect(result.current.selection!.localEnd).toBe(5)
    // 组合口径：localStart/End 直接切片 sectionText 必须等于 quote
    expect(sliceCodePoints('甲𝕏乙丙丁𠀀戊己', 0, 5)).toBe(
      result.current.selection!.quote,
    )
  })

  it('选区起点落在头部文本 → 丢弃（起点必须在正文容器内）', () => {
    const card = mountCard('arg2', '论点2 · 480 字', '甲乙丙丁')
    const headerNode = card.querySelector('header')!.firstChild as Text
    const body = card.querySelector('[data-essay-section-body]')!
    const bodyNode = body.querySelector('p')!.firstChild as Text
    // 从 header 末尾划到正文中间
    selectRange(headerNode, 9, bodyNode, 2, '乙丙')

    const { result } = renderHook(() => useEssaySelection(true))
    fireMouseUp()

    expect(result.current.selection).toBeNull()
  })

  it('正文跨段落（多文本节点）选区按 code point 累计', () => {
    const card = mountCard('closing', '结尾 400 字', '甲乙丙', '丁戊己')
    const paragraphs = card.querySelectorAll('p')
    const first = paragraphs[0].firstChild as Text
    const second = paragraphs[1].firstChild as Text
    // 从第一段末尾划到第二段末尾
    selectRange(first, 2, second, 3, '丙丁戊己')

    const { result } = renderHook(() => useEssaySelection(true))
    fireMouseUp()

    expect(result.current.selection!.localStart).toBe(2)
    expect(result.current.selection!.localEnd).toBe(6)
    expect(sliceCodePoints('甲乙丙丁戊己', 2, 6)).toBe(
      result.current.selection!.quote,
    )
  })

  it('emoji 起止的选区（emoji 本身被选中）下标按 1 位计', () => {
    const card = mountCard('closing', '结尾 400 字', '引𝕏尾')
    const textNode = card.querySelector('p')!.firstChild as Text
    // UTF-16 单元 [1,3)：正好是 𝕏（2 个单元 = 1 个 code point）
    selectRange(textNode, 1, textNode, 3, '𝕏')

    const { result } = renderHook(() => useEssaySelection(true))
    fireMouseUp()

    expect(result.current.selection!.localStart).toBe(1)
    expect(result.current.selection!.localEnd).toBe(2)
  })

  it('跨分段卡的选区被丢弃（不弹工具条）', () => {
    const cardA = mountCard('abstract', '摘要', '甲乙')
    const cardB = mountCard('arg1', '论点1', '丙丁')
    const nodeA = cardA.querySelector('p')!.firstChild as Text
    const nodeB = cardB.querySelector('p')!.firstChild as Text
    selectRange(nodeA, 0, nodeB, 2, '甲乙\n丙丁')

    const { result } = renderHook(() => useEssaySelection(true))
    fireMouseUp()

    expect(result.current.selection).toBeNull()
  })

  it('折叠选区与纯空白 quote 被丢弃', () => {
    const card = mountCard('q2', '问题2', '  ')
    const textNode = card.querySelector('p')!.firstChild as Text
    const range = document.createRange()
    range.setStart(textNode, 0)
    range.setEnd(textNode, 0)
    const collapsed = {
      isCollapsed: true,
      rangeCount: 1,
      toString: () => '',
      getRangeAt: () => range,
    }
    const spy = vi
      .spyOn(window, 'getSelection')
      .mockReturnValue(collapsed as unknown as Selection)
    cleanupFns.push(() => spy.mockRestore())

    const { result } = renderHook(() => useEssaySelection(true))
    fireMouseUp()
    expect(result.current.selection).toBeNull()

    spy.mockRestore()
    selectRange(textNode, 0, textNode, 2, '  ')
    fireMouseUp()
    expect(result.current.selection).toBeNull()
  })

  it('enabled=false 不产生选区；clear 可手动清空', () => {
    const card = mountCard('arg1', '论点1', '甲𝕏乙')
    const textNode = card.querySelector('p')!.firstChild as Text
    selectRange(textNode, 0, textNode, 4, '甲𝕏乙')

    const { result } = renderHook(() => useEssaySelection(false))
    fireMouseUp()
    expect(result.current.selection).toBeNull()
  })
})
