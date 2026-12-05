import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'

// Hook 层整体打桩；resolveUpdatePanelState 等纯逻辑用真实实现，
// 面板状态通过桩返回的 download/check 数据驱动。
vi.mock('@/lib/hooks/use-desktop-updates', async importOriginal => {
  const actual = await importOriginal<typeof import('@/lib/hooks/use-desktop-updates')>()
  return {
    ...actual,
    useUpdateDownloadStatus: vi.fn(),
    useDesktopUpdateCheck: vi.fn(),
    useCheckForUpdates: vi.fn(),
    useStartUpdateDownload: vi.fn(),
    useCancelUpdateDownload: vi.fn(),
    useOpenUpdateInstaller: vi.fn(),
  }
})

vi.mock('@/lib/config', () => ({
  getConfig: vi.fn(async () => ({
    apiUrl: 'http://127.0.0.1:5055',
    version: '1.15.0',
    buildTime: '2026-01-01T00:00:00Z',
    hasUpdate: false,
    latestVersion: null,
    dbStatus: 'online',
  })),
}))

import {
  useUpdateDownloadStatus,
  useDesktopUpdateCheck,
  useCheckForUpdates,
  useStartUpdateDownload,
  useCancelUpdateDownload,
  useOpenUpdateInstaller,
} from '@/lib/hooks/use-desktop-updates'
import type { UpdateCheckResponse, UpdateDownloadStatus } from '@/lib/api/desktopUpdates'
import { SystemInfo } from './SystemInfo'

const idleDownload: UpdateDownloadStatus = {
  supported: true,
  state: 'idle',
  version: null,
  loaded: 0,
  total: 0,
  error: null,
}

const checkResult = (overrides: Partial<UpdateCheckResponse>): UpdateCheckResponse => ({
  supported: true,
  current_version: '1.15.0',
  latest_version: '1.15.1',
  has_update: false,
  release_url: null,
  asset: null,
  error: null,
  checked_at: '2026-12-05T01:14:12Z',
  ...overrides,
})

const stubMutation = (useHook: ReturnType<typeof vi.fn>) => {
  const mutate = vi.fn()
  useHook.mockReturnValue({ mutate, isPending: false } as never)
  return mutate
}

beforeEach(() => {
  const stubQuery = (data: unknown, extra: Record<string, unknown> = {}) =>
    ({ data, isPending: false, fetchStatus: 'idle', ...extra }) as never

  vi.mocked(useUpdateDownloadStatus).mockReturnValue(stubQuery(idleDownload))
  vi.mocked(useDesktopUpdateCheck).mockReturnValue(stubQuery(undefined, { isPending: true, fetchStatus: 'idle' }))
  stubMutation(useCheckForUpdates as unknown as ReturnType<typeof vi.fn>)
  stubMutation(useStartUpdateDownload as unknown as ReturnType<typeof vi.fn>)
  stubMutation(useCancelUpdateDownload as unknown as ReturnType<typeof vi.fn>)
  stubMutation(useOpenUpdateInstaller as unknown as ReturnType<typeof vi.fn>)
})

afterEach(() => {
  vi.clearAllMocks()
})

const downloadOf = (state: UpdateDownloadStatus) => {
  vi.mocked(useUpdateDownloadStatus).mockReturnValue({ data: state, isPending: false, fetchStatus: 'idle' } as never)
}

const checkOf = (data: UpdateCheckResponse | undefined) => {
  vi.mocked(useDesktopUpdateCheck).mockReturnValue({
    data,
    isPending: data === undefined,
    fetchStatus: data === undefined ? 'idle' : 'idle',
  } as never)
}

describe('SystemInfo update panel', () => {
  it('unsupported: keeps the legacy card and offers no update actions', async () => {
    downloadOf({ ...idleDownload, supported: false })

    render(<SystemInfo />)

    await waitFor(() => expect(screen.getByText('advanced.currentVersion')).toBeTruthy())
    expect(screen.queryByText('advanced.checkForUpdates')).toBeNull()
    expect(screen.queryByText('advanced.updateDownload')).toBeNull()
    expect(screen.queryByText('advanced.updateOpenInstaller')).toBeNull()
  })

  it('available 1.15.1: shows the update badge and starts the download once per click', async () => {
    downloadOf(idleDownload)
    checkOf(checkResult({ has_update: true, release_url: 'https://github.com/Genmer/open-notebook/releases/tag/v1.15.1' }))
    const startMutate = stubMutation(useStartUpdateDownload as unknown as ReturnType<typeof vi.fn>)

    render(<SystemInfo />)

    await waitFor(() => expect(screen.getByText('advanced.updateAvailable')).toBeTruthy())
    expect(screen.getByText('advanced.updateDownload')).toBeTruthy()

    fireEvent.click(screen.getByText('advanced.updateDownload'))
    expect(startMutate).toHaveBeenCalledTimes(1)
  })

  it('downloading 50%: progress bar at 50 with the byte counters', async () => {
    downloadOf({ ...idleDownload, state: 'downloading', loaded: 133169152, total: 266338304 })

    render(<SystemInfo />)

    const bar = await screen.findByRole('progressbar')
    // 共享的 Progress 包装只把 value 反映在 indicator 的位移上，Root 无 aria-valuenow
    const indicator = bar.querySelector('[data-slot="progress-indicator"]') as HTMLElement
    expect(indicator.style.transform).toBe('translateX(-50%)')
    expect(screen.getByTestId('update-progress')).toBeTruthy()
    expect(screen.getByTestId('update-progress-label').textContent).toContain('advanced.updateDownloadProgress')
    expect(screen.getByTestId('update-progress-label').textContent).toContain('advanced.updateDownloading')
  })

  it('ready: offers the installer open and calls it once per click', async () => {
    downloadOf({ ...idleDownload, state: 'ready', version: '1.15.1' })
    const openMutate = stubMutation(useOpenUpdateInstaller as unknown as ReturnType<typeof vi.fn>)

    render(<SystemInfo />)

    await waitFor(() => expect(screen.getByText('advanced.updateOpenInstaller')).toBeTruthy())
    expect(screen.getByText('advanced.updateReadyHint')).toBeTruthy()

    fireEvent.click(screen.getByText('advanced.updateOpenInstaller'))
    expect(openMutate).toHaveBeenCalledTimes(1)
  })

  it('failed checksumMismatch: maps the reason and offers retry', async () => {
    downloadOf({ ...idleDownload, state: 'failed', error: 'checksumMismatch' })
    const startMutate = stubMutation(useStartUpdateDownload as unknown as ReturnType<typeof vi.fn>)

    render(<SystemInfo />)

    await waitFor(() => expect(screen.getByText('advanced.updateErrors.checksumMismatch')).toBeTruthy())
    expect(screen.getByText('advanced.updateFailed')).toBeTruthy()
    expect(screen.getByText('common.retry')).toBeTruthy()

    fireEvent.click(screen.getByText('common.retry'))
    expect(startMutate).toHaveBeenCalledTimes(1)
  })

  it('upToDate (has_update=false): shows no download button', async () => {
    downloadOf(idleDownload)
    checkOf(checkResult({ has_update: false, latest_version: '1.15.0' }))

    render(<SystemInfo />)

    await waitFor(() => expect(screen.getByText('advanced.upToDate')).toBeTruthy())
    expect(screen.queryByText('advanced.updateDownload')).toBeNull()
    expect(screen.queryByText('advanced.updateOpenInstaller')).toBeNull()
  })

  it('available: the release-notes link opens safely with rel="noopener noreferrer"', async () => {
    downloadOf(idleDownload)
    checkOf(checkResult({ has_update: true, release_url: 'https://github.com/Genmer/open-notebook/releases/tag/v1.15.1' }))

    render(<SystemInfo />)

    const anchor = (await screen.findByText('advanced.viewReleaseNotes')).closest('a')
    expect(anchor?.getAttribute('rel')).toBe('noopener noreferrer')
    expect(anchor?.getAttribute('target')).toBe('_blank')
    expect(anchor?.getAttribute('href')).toBe('https://github.com/Genmer/open-notebook/releases/tag/v1.15.1')
  })

  it('idle while the check request is in flight: shows a disabled checking button', async () => {
    downloadOf(idleDownload)
    vi.mocked(useDesktopUpdateCheck).mockReturnValue({
      data: undefined,
      isPending: true,
      fetchStatus: 'fetching',
    } as never)

    render(<SystemInfo />)

    await waitFor(() => expect(screen.getByText('advanced.checking')).toBeTruthy())
    expect(screen.queryByText('advanced.updateDownload')).toBeNull()
  })
})
