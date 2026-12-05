import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// The bridge keeps module-level flags (requested/listening); reload it per test.
beforeEach(() => {
  vi.resetModules()
})

afterEach(() => {
  vi.unstubAllGlobals()
  delete (window as unknown as { pywebview?: unknown }).pywebview
})

const loadBridge = () => import('./desktop-bridge')

describe('desktop-bridge notifyPageReady', () => {
  it('calls page_ready once when the pywebview bridge already exists', async () => {
    const page_ready = vi.fn()
    ;(window as unknown as { pywebview?: unknown }).pywebview = { api: { page_ready } }

    const bridge = await loadBridge()
    bridge.notifyPageReady()

    expect(page_ready).toHaveBeenCalledTimes(1)
    expect(bridge.hasRequestedPageReady()).toBe(true)
  })

  it('does not throw when the bridge is absent', async () => {
    const bridge = await loadBridge()
    expect(() => bridge.notifyPageReady()).not.toThrow()
    expect(bridge.hasRequestedPageReady()).toBe(true)
    // Consume the pending pywebviewready listener so it cannot leak into later tests
    window.dispatchEvent(new Event('pywebviewready'))
  })

  it('sends once after pywebview injects itself and fires pywebviewready', async () => {
    const page_ready = vi.fn()
    const bridge = await loadBridge()

    // Rendered before pywebview injects the bridge: no direct call yet.
    bridge.notifyPageReady()
    expect(page_ready).not.toHaveBeenCalled()

    ;(window as unknown as { pywebview?: unknown }).pywebview = { api: { page_ready } }
    window.dispatchEvent(new Event('pywebviewready'))

    expect(page_ready).toHaveBeenCalledTimes(1)
  })

  it('returns safely when window is undefined (SSR)', async () => {
    vi.stubGlobal('window', undefined)
    const bridge = await loadBridge()

    expect(() => bridge.notifyPageReady()).not.toThrow()
    expect(bridge.hasRequestedPageReady()).toBe(false)
  })
})
