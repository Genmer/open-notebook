import { describe, it, expect, vi, beforeEach, afterEach, type Mock } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'

vi.mock('sonner', () => ({
  toast: { info: vi.fn(), error: vi.fn(), success: vi.fn() },
}))

vi.mock('@/lib/api/desktopUpdates', () => ({
  desktopUpdatesApi: {
    getDownloadStatus: vi.fn(),
    check: vi.fn(),
    startDownload: vi.fn(),
    cancelDownload: vi.fn(),
    openInstaller: vi.fn(),
  },
}))

vi.mock('@/lib/config', () => ({
  getConfig: vi.fn(),
}))

const { pushMock } = vi.hoisted(() => ({ pushMock: vi.fn() }))
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: vi.fn(() => ''),
  useSearchParams: () => new URLSearchParams(),
}))

import { toast } from 'sonner'
import { AxiosError, type AxiosResponse } from 'axios'
import { desktopUpdatesApi } from '@/lib/api/desktopUpdates'
import { getConfig } from '@/lib/config'

const webConfig = {
  apiUrl: 'http://127.0.0.1:5055',
  version: '1.15.0',
  buildTime: '2026-01-01',
  hasUpdate: true,
  latestVersion: '1.16.0',
  dbStatus: 'online',
}

const desktopStatus = { supported: true, state: 'idle', version: null, loaded: 0, total: 0, error: null }

const wrapper = ({ children }: { children: ReactNode }) => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

// 模块级 hasChecked 标记跨用例共享，逐用例重载模块
beforeEach(() => {
  vi.resetModules()
  vi.clearAllMocks()
})

afterEach(() => {
  vi.restoreAllMocks()
})

const renderVersionCheck = async (enabled: boolean) => {
  const { useVersionCheck } = await import('./use-version-check')
  return renderHook(() => useVersionCheck(enabled), { wrapper })
}

const updateCheckResult = {
  supported: true,
  current_version: '1.15.0',
  latest_version: '1.15.1',
  has_update: true,
  release_url: 'https://github.com/Genmer/open-notebook/releases/tag/v1.15.1',
  asset: { name: 'OpenNotebook-1.15.1-macos-x86_64.dmg', size: 266338304 },
  error: null,
  checked_at: '2026-12-05T01:14:12Z',
}

const mockUpdateAvailable = () => {
  vi.mocked(desktopUpdatesApi.getDownloadStatus).mockResolvedValue(desktopStatus as never)
  vi.mocked(desktopUpdatesApi.check).mockResolvedValue(updateCheckResult as never)
}

const axiosReject = (status: number) =>
  new AxiosError('Request failed', undefined, undefined, undefined, { status } as unknown as AxiosResponse)

describe('useVersionCheck', () => {
  it('web mode: skips the updates API and toasts the upstream GitHub release', async () => {
    vi.mocked(desktopUpdatesApi.getDownloadStatus).mockRejectedValue(new Error('404'))
    vi.mocked(getConfig).mockResolvedValue(webConfig as never)

    await renderVersionCheck(true)

    await waitFor(() => expect(toast.info).toHaveBeenCalledTimes(1))
    expect(vi.mocked(desktopUpdatesApi.check)).not.toHaveBeenCalled()

    const [message, options] = (toast.info as Mock).mock.calls[0]
    expect(message).toBe('advanced.updateAvailable')
    expect(options).toMatchObject({
      description: 'advanced.updateAvailableDesc',
      action: { label: 'advanced.viewOnGithub' },
    })
  })

  it('desktop mode with an update: skips getConfig, offers the download action', async () => {
    vi.mocked(desktopUpdatesApi.getDownloadStatus).mockResolvedValue(desktopStatus as never)
    vi.mocked(desktopUpdatesApi.check).mockResolvedValue({
      supported: true,
      current_version: '1.15.0',
      latest_version: '1.15.1',
      has_update: true,
      release_url: 'https://github.com/Genmer/open-notebook/releases/tag/v1.15.1',
      asset: { name: 'OpenNotebook-1.15.1-macos-x86_64.dmg', size: 266338304 },
      error: null,
      checked_at: '2026-12-05T01:14:12Z',
    } as never)
    vi.mocked(desktopUpdatesApi.startDownload).mockResolvedValue(desktopStatus as never)

    await renderVersionCheck(true)

    await waitFor(() => expect(toast.info).toHaveBeenCalledTimes(1))
    expect(vi.mocked(getConfig)).not.toHaveBeenCalled()

    const [message, options] = (toast.info as Mock).mock.calls[0]
    expect(message).toBe('advanced.updateAvailable')
    expect(options.action.label).toBe('advanced.updateDownload')

    options.action.onClick()
    expect(pushMock).toHaveBeenCalledWith('/advanced')
    expect(vi.mocked(desktopUpdatesApi.startDownload)).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(toast.error).not.toHaveBeenCalled())
  })

  it('desktop mode: a failed background check stays silent', async () => {
    vi.mocked(desktopUpdatesApi.getDownloadStatus).mockResolvedValue(desktopStatus as never)
    vi.mocked(desktopUpdatesApi.check).mockRejectedValue(new Error('network down'))

    await renderVersionCheck(true)

    await waitFor(() => expect(vi.mocked(desktopUpdatesApi.check)).toHaveBeenCalled())
    expect(toast.info).not.toHaveBeenCalled()
    expect(toast.error).not.toHaveBeenCalled()
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('desktop mode: a 409 from startDownload stays silent (already downloading)', async () => {
    mockUpdateAvailable()
    vi.mocked(desktopUpdatesApi.startDownload).mockRejectedValue(axiosReject(409))

    await renderVersionCheck(true)
    await waitFor(() => expect(toast.info).toHaveBeenCalledTimes(1))

    ;(toast.info as Mock).mock.calls[0][1].action.onClick()
    await new Promise(resolve => setTimeout(resolve, 20))

    expect(vi.mocked(desktopUpdatesApi.startDownload)).toHaveBeenCalledTimes(1)
    expect(toast.error).not.toHaveBeenCalled()
  })

  it('desktop mode: non-409 startDownload failures still toast updateFailed', async () => {
    mockUpdateAvailable()
    vi.mocked(desktopUpdatesApi.startDownload).mockRejectedValue(axiosReject(500))

    await renderVersionCheck(true)
    await waitFor(() => expect(toast.info).toHaveBeenCalledTimes(1))

    ;(toast.info as Mock).mock.calls[0][1].action.onClick()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('advanced.updateFailed'))
  })

  it('desktop mode without an installable asset: no toast', async () => {
    vi.mocked(desktopUpdatesApi.getDownloadStatus).mockResolvedValue(desktopStatus as never)
    vi.mocked(desktopUpdatesApi.check).mockResolvedValue({
      supported: true,
      current_version: '1.15.0',
      latest_version: '1.15.1',
      has_update: true,
      release_url: null,
      asset: null,
      error: 'noAsset',
      checked_at: null,
    } as never)

    await renderVersionCheck(true)

    await waitFor(() => expect(vi.mocked(desktopUpdatesApi.check)).toHaveBeenCalled())
    expect(toast.info).not.toHaveBeenCalled()
  })

  it('does nothing while enabled is false', async () => {
    await renderVersionCheck(false)
    await new Promise(resolve => setTimeout(resolve, 20))

    expect(vi.mocked(desktopUpdatesApi.getDownloadStatus)).not.toHaveBeenCalled()
    expect(vi.mocked(getConfig)).not.toHaveBeenCalled()
    expect(toast.info).not.toHaveBeenCalled()
  })

  it('checks once per page session across unmount/remount', async () => {
    vi.mocked(desktopUpdatesApi.getDownloadStatus).mockResolvedValue(desktopStatus as never)
    vi.mocked(desktopUpdatesApi.check).mockRejectedValue(new Error('silent'))

    const first = await renderVersionCheck(true)
    first.unmount()
    await renderVersionCheck(true)

    await waitFor(() => expect(vi.mocked(desktopUpdatesApi.getDownloadStatus)).toHaveBeenCalledTimes(1))
    // Reruns stay gated: a second call would mean re-checking after remount.
    await new Promise(resolve => setTimeout(resolve, 20))
    expect(vi.mocked(desktopUpdatesApi.getDownloadStatus)).toHaveBeenCalledTimes(1)
  })
})
