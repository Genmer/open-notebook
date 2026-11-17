import { describe, expect, it, vi } from 'vitest'

import { pushQuickAskContext, subscribeQuickAskContext } from './context-inject'

describe('context-inject store', () => {
  it('订阅后收到 push 的块；取消订阅后不再收到', () => {
    const listener = vi.fn()
    const unsubscribe = subscribeQuickAskContext(listener)

    pushQuickAskContext({ label: '摘要', text: '整段摘要文本' })
    expect(listener).toHaveBeenCalledTimes(1)
    expect(listener).toHaveBeenCalledWith({ label: '摘要', text: '整段摘要文本' })

    unsubscribe()
    pushQuickAskContext({ label: '结尾', text: '另一段' })
    expect(listener).toHaveBeenCalledTimes(1)
  })

  it('后订阅者替换先订阅者', () => {
    const first = vi.fn()
    const second = vi.fn()
    subscribeQuickAskContext(first)
    const unsubSecond = subscribeQuickAskContext(second)

    pushQuickAskContext({ label: '问题2', text: 'x' })
    expect(first).not.toHaveBeenCalled()
    expect(second).toHaveBeenCalledTimes(1)
    unsubSecond()
  })

  it('过期取消句柄不清掉现任订阅者', () => {
    const first = vi.fn()
    const second = vi.fn()
    const unsubFirst = subscribeQuickAskContext(first)
    const unsubSecond = subscribeQuickAskContext(second)

    unsubFirst() // listener 已是 second，此调用应无效
    pushQuickAskContext({ label: '论点1', text: 'y' })
    expect(second).toHaveBeenCalledTimes(1)
    unsubSecond()
  })

  it('无订阅者时 push 静默丢弃（侧卡未挂载）', () => {
    expect(() =>
      pushQuickAskContext({ label: '摘要', text: 'z' }),
    ).not.toThrow()
  })
})
