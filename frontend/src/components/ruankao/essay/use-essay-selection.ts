'use client'

import { useCallback, useEffect, useState } from 'react'

// 划词选区（限同一分段卡内）：offset 为段内 code point 下标
export interface EssaySelection {
  sectionType: string
  localStart: number
  localEnd: number
  quote: string
  rect: { top: number; left: number; width: number }
}

function containerElement(node: Node): Element | null {
  return node.nodeType === Node.ELEMENT_NODE
    ? (node as Element)
    : node.parentElement
}

function codePointOffsetIn(root: Element, container: Node, offset: number): number {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  let count = 0
  let node = walker.nextNode()
  while (node) {
    if (node === container) {
      const text = container.nodeValue ?? ''
      return count + Array.from(text.slice(0, offset)).length
    }
    count += Array.from(node.nodeValue ?? '').length
    node = walker.nextNode()
  }
  return -1
}

/**
 * 读模式划词：mouseup 时读取现行选区，选区两端必须落在同一张分段卡
 * （data-essay-section）内且在正文容器（data-essay-section-body）中——
 * 卡头（段名/字数/问一问）文本不计入 offset，选在头部即丢弃。
 * 跨段/折叠/空 quote 一律不弹工具条。
 */
export function useEssaySelection(enabled: boolean) {
  const [selection, setSelection] = useState<EssaySelection | null>(null)

  useEffect(() => {
    if (!enabled) {
      setSelection(null)
      return
    }
    const handle = () => {
      const sel = window.getSelection()
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
        setSelection(null)
        return
      }
      const range = sel.getRangeAt(0)
      const quote = sel.toString()
      if (!quote.trim()) {
        setSelection(null)
        return
      }
      const startCard = containerElement(range.startContainer)?.closest(
        '[data-essay-section]',
      )
      const endCard = containerElement(range.endContainer)?.closest(
        '[data-essay-section]',
      )
      if (!startCard || startCard !== endCard) {
        setSelection(null)
        return
      }
      // walk 根用正文 div，不是整卡：header 文本节点不累计进段内下标
      const bodyRoot = startCard.querySelector('[data-essay-section-body]')
      if (!bodyRoot) {
        setSelection(null)
        return
      }
      const localStart = codePointOffsetIn(
        bodyRoot,
        range.startContainer,
        range.startOffset,
      )
      const localEnd = codePointOffsetIn(
        bodyRoot,
        range.endContainer,
        range.endOffset,
      )
      if (localStart < 0 || localEnd <= localStart) {
        setSelection(null)
        return
      }
      const rect = range.getBoundingClientRect()
      setSelection({
        sectionType: startCard.getAttribute('data-essay-section') ?? '',
        localStart,
        localEnd,
        quote,
        rect: { top: rect.top, left: rect.left, width: rect.width },
      })
    }
    document.addEventListener('mouseup', handle)
    return () => document.removeEventListener('mouseup', handle)
  }, [enabled])

  const clear = useCallback(() => setSelection(null), [])
  return { selection, clear }
}
