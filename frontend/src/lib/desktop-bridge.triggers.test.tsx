import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'

// Stable per-test spy standing in for the pywebview bridge.
let page_ready: ReturnType<typeof vi.fn>

vi.mock('@/lib/hooks/use-auth', () => ({ useAuth: vi.fn() }))
vi.mock('@/lib/hooks/use-version-check', () => ({ useVersionCheck: vi.fn() }))
vi.mock('@/lib/config', () => ({
  getConfig: vi.fn(),
  resetConfig: vi.fn(),
}))
vi.mock('@/lib/stores/auth-store', () => ({ useAuthStore: vi.fn() }))
vi.mock('@/components/errors/ConnectionErrorOverlay', () => ({
  ConnectionErrorOverlay: () => <div data-testid="connection-error-overlay" />,
}))
vi.mock('@/components/providers/ModalProvider', () => ({ ModalProvider: () => null }))
vi.mock('@/components/common/CommandPalette', () => ({ CommandPalette: () => null }))
vi.mock('@/components/quick-ask/QuickAskHost', () => ({ QuickAskHost: () => null }))
vi.mock('@/lib/hooks/use-create-dialogs', () => ({
  CreateDialogsProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}))

import { useAuth } from '@/lib/hooks/use-auth'
import { useAuthStore } from '@/lib/stores/auth-store'
import { getConfig } from '@/lib/config'
import DashboardLayout from '@/app/(dashboard)/layout'
import { ConnectionGuard } from '@/components/common/ConnectionGuard'
import { ErrorBoundary } from '@/components/common/ErrorBoundary'
import { LoginForm } from '@/components/auth/LoginForm'

beforeEach(() => {
  page_ready = vi.fn()
  ;(window as unknown as { pywebview?: unknown }).pywebview = { api: { page_ready } }
  vi.mocked(getConfig).mockResolvedValue({
    apiUrl: 'http://127.0.0.1:5055',
    version: '1.15.0',
    buildTime: '2026-01-01T00:00:00Z',
    hasUpdate: false,
    latestVersion: null,
    dbStatus: 'online',
  } as never)
})

afterEach(() => {
  vi.restoreAllMocks()
  delete (window as unknown as { pywebview?: unknown }).pywebview
})

describe('page-ready triggers', () => {
  it('dashboard layout: does not notify while auth is loading, notifies once usable', async () => {
    vi.mocked(useAuth).mockReturnValue({ isAuthenticated: false, isLoading: true } as never)
    const { rerender } = render(<DashboardLayout><div>page content</div></DashboardLayout>)
    expect(page_ready).not.toHaveBeenCalled()

    vi.mocked(useAuth).mockReturnValue({ isAuthenticated: true, isLoading: false } as never)
    rerender(<DashboardLayout><div>page content</div></DashboardLayout>)

    await waitFor(() => expect(page_ready).toHaveBeenCalledTimes(1))
  })

  it('dashboard layout: does not notify when auth settled unauthenticated (login redirect)', async () => {
    vi.mocked(useAuth).mockReturnValue({ isAuthenticated: false, isLoading: false } as never)
    render(<DashboardLayout><div>page content</div></DashboardLayout>)

    // Auth settled: the redirect ran and the layout renders nothing.
    await waitFor(() => expect(document.body.textContent).not.toContain('page content'))
    await new Promise(resolve => setTimeout(resolve, 20))
    expect(page_ready).not.toHaveBeenCalled()
  })

  it('connection guard: notifies when the error overlay takes over', async () => {
    vi.mocked(getConfig).mockRejectedValue(new Error('api unreachable'))
    render(<ConnectionGuard><div>children</div></ConnectionGuard>)

    await waitFor(() => expect(document.querySelector('[data-testid="connection-error-overlay"]')).toBeTruthy())
    await waitFor(() => expect(page_ready).toHaveBeenCalledTimes(1))
  })

  it('error boundary: notifies when it catches a render error', async () => {
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    const Bomb = () => {
      throw new Error('boom')
    }

    render(
      <ErrorBoundary>
        <Bomb />
      </ErrorBoundary>,
    )

    await waitFor(() => expect(page_ready).toHaveBeenCalledTimes(1))
    // The class boundary renders the raw en-US fallback copy.
    expect(document.body.textContent).toContain('Try Again')
    consoleSpy.mockRestore()
  })

  it('login form: notifies once the form is shown (auth state settled)', async () => {
    vi.mocked(useAuth).mockReturnValue({ login: vi.fn(), isLoading: false, error: null } as never)
    vi.mocked(useAuthStore).mockReturnValue({
      authRequired: true,
      checkAuthRequired: vi.fn(async () => true),
      hasHydrated: true,
      isAuthenticated: false,
    } as never)

    render(<LoginForm />)

    await waitFor(() => expect(document.body.textContent).toContain('auth.loginTitle'))
    await waitFor(() => expect(page_ready).toHaveBeenCalledTimes(1))
  })
})
