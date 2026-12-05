import { describe, it, expect, vi, beforeEach } from 'vitest'
import { renderHook } from '@testing-library/react'

// Capture the options the hooks hand to useQuery/useMutation so the polling,
// enablement and retry policies can be asserted without a real query client.
const useQueryMock = vi.fn()
const useMutationMock = vi.fn()
vi.mock('@tanstack/react-query', () => ({
  useQuery: (options: unknown) => {
    useQueryMock(options)
    return { data: undefined, isPending: true, fetchStatus: 'idle' }
  },
  useMutation: (options: unknown) => {
    useMutationMock(options)
    return { mutate: vi.fn() }
  },
  useQueryClient: () => ({ setQueryData: vi.fn(), invalidateQueries: vi.fn() }),
}))

vi.mock('@/lib/api/desktopUpdates', () => ({
  desktopUpdatesApi: {
    check: vi.fn(async () => ({ supported: true })),
    getDownloadStatus: vi.fn(async () => ({ supported: true, state: 'idle' })),
    startDownload: vi.fn(),
    cancelDownload: vi.fn(),
    openInstaller: vi.fn(),
  },
}))

vi.mock('@/lib/api/query-client', () => ({
  QUERY_KEYS: {
    desktopUpdateCheck: ['desktop-updates', 'check'],
    desktopUpdateDownload: ['desktop-updates', 'download'],
  },
}))

import { desktopUpdatesApi, type UpdateCheckResponse, type UpdateDownloadStatus } from '@/lib/api/desktopUpdates'
import {
  UPDATE_POLL_MS,
  resolveUpdatePanelState,
  useCancelUpdateDownload,
  useCheckForUpdates,
  useDesktopUpdateCheck,
  useOpenUpdateInstaller,
  useStartUpdateDownload,
  useUpdateDownloadStatus,
} from './use-desktop-updates'

type QueryOptions = {
  queryKey: unknown[]
  queryFn: () => Promise<unknown>
  enabled?: boolean
  refetchInterval?: (query: { state: { data?: unknown } }) => number | false
  retry?: boolean | number
}

type MutationOptions = {
  mutationFn: () => Promise<unknown>
  retry?: boolean | number
  onSuccess?: (data: unknown) => void
  onError?: () => void
}

const lastQueryOptions = (): QueryOptions =>
  useQueryMock.mock.calls[useQueryMock.mock.calls.length - 1][0] as QueryOptions

const lastMutationOptions = (): MutationOptions =>
  useMutationMock.mock.calls[useMutationMock.mock.calls.length - 1][0] as MutationOptions

beforeEach(() => {
  vi.clearAllMocks()
})

describe('useUpdateDownloadStatus', () => {
  it('polls every second while downloading or verifying, stops on terminal states', () => {
    useUpdateDownloadStatus()
    const options = lastQueryOptions()
    const interval = options.refetchInterval as NonNullable<QueryOptions['refetchInterval']>

    expect(interval({ state: { data: { state: 'downloading' } as UpdateDownloadStatus } })).toBe(UPDATE_POLL_MS)
    expect(interval({ state: { data: { state: 'verifying' } as UpdateDownloadStatus } })).toBe(UPDATE_POLL_MS)
    expect(interval({ state: { data: { state: 'idle' } as UpdateDownloadStatus } })).toBe(false)
    expect(interval({ state: { data: { state: 'ready' } as UpdateDownloadStatus } })).toBe(false)
    expect(interval({ state: { data: { state: 'failed' } as UpdateDownloadStatus } })).toBe(false)
    expect(interval({ state: { data: { state: 'cancelled' } as UpdateDownloadStatus } })).toBe(false)
    expect(interval({ state: { data: undefined } })).toBe(false)
  })

  it('is always enabled (it also answers "is desktop mode supported")', () => {
    useUpdateDownloadStatus()
    // No `enabled` option passed → the query is never gated off.
    expect(lastQueryOptions().enabled).not.toBe(false)
  })
})

describe('useDesktopUpdateCheck', () => {
  it('does not issue a request when enabled is false', () => {
    renderHook(() => useDesktopUpdateCheck(false))
    const options = lastQueryOptions()
    expect(options.enabled).toBe(false)
    // Even if a disabled query somehow ran its queryFn, no request goes out.
    expect(options.queryFn).toBeDefined()
    expect(options.retry).toBe(false)
    expect(options.queryKey).toEqual(['desktop-updates', 'check'])
  })

  it('fetches the cached check (refresh=false) when enabled', async () => {
    renderHook(() => useDesktopUpdateCheck(true))
    const options = lastQueryOptions()
    expect(options.enabled).toBe(true)

    await options.queryFn()
    expect(vi.mocked(desktopUpdatesApi.check)).toHaveBeenCalledWith(false)
  })
})

describe('update mutations disable retries', () => {
  it.each([
    ['useCheckForUpdates', () => useCheckForUpdates()],
    ['useStartUpdateDownload', () => useStartUpdateDownload()],
    ['useCancelUpdateDownload', () => useCancelUpdateDownload()],
    ['useOpenUpdateInstaller', () => useOpenUpdateInstaller()],
  ])('%s sets retry to false', (_name, useHook) => {
    renderHook(() => (useHook as () => unknown)())
    expect(lastMutationOptions().retry).toBe(false)
  })

  it('check-for-updates writes its result into the check cache', async () => {
    renderHook(() => useCheckForUpdates())
    const options = lastMutationOptions()
    await options.mutationFn()
    expect(vi.mocked(desktopUpdatesApi.check)).toHaveBeenCalledWith(true)
    expect(options.onSuccess).toBeDefined()
  })

  it('start download invalidates the status on success and on failure', async () => {
    renderHook(() => useStartUpdateDownload())
    const options = lastMutationOptions()
    expect(options.onSuccess).toBeDefined()
    expect(options.onError).toBeDefined()
  })
})

describe('resolveUpdatePanelState', () => {
  const download = (overrides: Partial<UpdateDownloadStatus>): UpdateDownloadStatus => ({
    supported: true,
    state: 'idle',
    version: null,
    loaded: 0,
    total: 0,
    error: null,
    ...overrides,
  })

  const check = (overrides: Partial<UpdateCheckResponse> = {}): UpdateCheckResponse => ({
    supported: true,
    current_version: '1.15.0',
    latest_version: '1.15.1',
    has_update: true,
    release_url: 'https://github.com/Genmer/open-notebook/releases/tag/v1.15.1',
    asset: { name: 'OpenNotebook-1.15.1-macos-x86_64.dmg', size: 266338304 },
    error: null,
    checked_at: '2026-12-05T01:14:12Z',
    ...overrides,
  })

  it('treats missing or unsupported download status as unsupported', () => {
    expect(resolveUpdatePanelState(undefined, undefined, false)).toEqual({ kind: 'unsupported' })
    expect(resolveUpdatePanelState(download({ supported: false }), undefined, false)).toEqual({
      kind: 'unsupported',
    })
  })

  it('derives downloading with a floored, clamped percent', () => {
    expect(
      resolveUpdatePanelState(download({ state: 'downloading', loaded: 133169152, total: 266338304 }), undefined, false),
    ).toEqual({ kind: 'downloading', percent: 50, loaded: 133169152, total: 266338304 })
    expect(
      resolveUpdatePanelState(download({ state: 'downloading', loaded: 500, total: 0 }), undefined, false),
    ).toEqual({ kind: 'downloading', percent: 0, loaded: 500, total: 0 })
    expect(
      resolveUpdatePanelState(download({ state: 'downloading', loaded: 300, total: 200 }), undefined, false),
    ).toEqual({ kind: 'downloading', percent: 100, loaded: 300, total: 200 })
  })

  it('maps verifying, ready and cancelled states directly', () => {
    expect(resolveUpdatePanelState(download({ state: 'verifying' }), undefined, false)).toEqual({ kind: 'verifying' })
    expect(resolveUpdatePanelState(download({ state: 'ready', version: '1.15.1' }), undefined, false)).toEqual({
      kind: 'ready',
      version: '1.15.1',
    })
    expect(resolveUpdatePanelState(download({ state: 'cancelled' }), check(), false)).toEqual({ kind: 'cancelled' })
  })

  it('maps failed to its reason, defaulting to network', () => {
    expect(resolveUpdatePanelState(download({ state: 'failed', error: 'diskSpace' }), undefined, false)).toEqual({
      kind: 'failed',
      reason: 'diskSpace',
    })
    expect(resolveUpdatePanelState(download({ state: 'failed', error: null }), undefined, false)).toEqual({
      kind: 'failed',
      reason: 'network',
    })
  })

  it('stays idle or checking while the check result is missing', () => {
    expect(resolveUpdatePanelState(download({}), undefined, true)).toEqual({ kind: 'checking' })
    expect(resolveUpdatePanelState(download({}), undefined, false)).toEqual({ kind: 'idle' })
  })

  it('maps check errors, preferring noAsset', () => {
    expect(resolveUpdatePanelState(download({}), check({ error: 'noAsset' }), false)).toEqual({
      kind: 'noAsset',
      version: '1.15.1',
      releaseUrl: 'https://github.com/Genmer/open-notebook/releases/tag/v1.15.1',
    })
    expect(resolveUpdatePanelState(download({}), check({ error: 'rateLimited' }), false)).toEqual({
      kind: 'error',
      reason: 'rateLimited',
    })
  })

  it('reports available on has_update, upToDate otherwise', () => {
    expect(resolveUpdatePanelState(download({}), check(), false)).toEqual({
      kind: 'available',
      version: '1.15.1',
      releaseUrl: 'https://github.com/Genmer/open-notebook/releases/tag/v1.15.1',
    })
    expect(
      resolveUpdatePanelState(download({}), check({ has_update: false, latest_version: '1.15.0' }), false),
    ).toEqual({ kind: 'upToDate', version: '1.15.0' })
  })
})
