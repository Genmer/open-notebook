import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  desktopUpdatesApi,
  type UpdateCheckResponse,
  type UpdateDownloadState,
  type UpdateDownloadStatus,
  type UpdateErrorReason,
} from '@/lib/api/desktopUpdates'
import { QUERY_KEYS } from '@/lib/api/query-client'

export const UPDATE_POLL_MS = 1000

// 原因到文案键的对照必须是完整字面量对象：语言包测试要求每个键在源码里以完整字面量出现
export const UPDATE_ERROR_TEXT_KEYS: Record<UpdateErrorReason, string> = {
  network: 'advanced.updateErrors.network',
  rateLimited: 'advanced.updateErrors.rateLimited',
  noRelease: 'advanced.updateErrors.noRelease',
  noAsset: 'advanced.updateErrors.noAsset',
  unexpectedDownload: 'advanced.updateErrors.unexpectedDownload',
  checksumMismatch: 'advanced.updateErrors.checksumMismatch',
  diskSpace: 'advanced.updateErrors.diskSpace',
  writeFailed: 'advanced.updateErrors.writeFailed',
  fileMissing: 'advanced.updateErrors.fileMissing',
}

// downloading/verifying 时快速轮询进度，终态停止轮询
function downloadPollInterval(state: UpdateDownloadState | undefined): number | false {
  return state === 'downloading' || state === 'verifying' ? UPDATE_POLL_MS : false
}

// 始终启用：它同时回答「是否支持」（桌面模式还是网页版）
export function useUpdateDownloadStatus() {
  return useQuery({
    queryKey: QUERY_KEYS.desktopUpdateDownload,
    queryFn: desktopUpdatesApi.getDownloadStatus,
    refetchInterval: query => downloadPollInterval(query.state.data?.state),
  })
}

export function useDesktopUpdateCheck(enabled: boolean) {
  return useQuery({
    queryKey: QUERY_KEYS.desktopUpdateCheck,
    queryFn: () => desktopUpdatesApi.check(false),
    enabled,
    staleTime: 60 * 60 * 1000,
    retry: false,
  })
}

export function useCheckForUpdates() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => desktopUpdatesApi.check(true),
    retry: false,
    onSuccess: result => {
      queryClient.setQueryData(QUERY_KEYS.desktopUpdateCheck, result)
      queryClient.invalidateQueries({ queryKey: QUERY_KEYS.desktopUpdateDownload })
    },
  })
}

export function useStartUpdateDownload() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => desktopUpdatesApi.startDownload(),
    retry: false,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_KEYS.desktopUpdateDownload })
    },
    // 开始下载失败也要拉一次状态：可能是 409（已在下载），界面需跟上
    onError: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_KEYS.desktopUpdateDownload })
    },
  })
}

export function useCancelUpdateDownload() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => desktopUpdatesApi.cancelDownload(),
    retry: false,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_KEYS.desktopUpdateDownload })
    },
  })
}

export function useOpenUpdateInstaller() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => desktopUpdatesApi.openInstaller(),
    retry: false,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_KEYS.desktopUpdateDownload })
    },
  })
}

export type UpdatePanelState =
  | { kind: 'unsupported' }
  | { kind: 'idle' }
  | { kind: 'checking' }
  | { kind: 'error'; reason: UpdateErrorReason }
  | { kind: 'upToDate'; version: string }
  | { kind: 'available'; version: string; releaseUrl: string | null }
  | { kind: 'noAsset'; version: string | null; releaseUrl: string | null }
  | { kind: 'downloading'; percent: number; loaded: number; total: number }
  | { kind: 'verifying' }
  | { kind: 'ready'; version: string | null }
  | { kind: 'failed'; reason: UpdateErrorReason }
  | { kind: 'cancelled' }

// 界面状态推导：下载状态优先于检查结果；unsupported 一票定音
export function resolveUpdatePanelState(
  download: UpdateDownloadStatus | undefined,
  check: UpdateCheckResponse | undefined,
  checkPending: boolean,
): UpdatePanelState {
  if (download?.supported !== true) return { kind: 'unsupported' }

  switch (download.state) {
    case 'downloading': {
      const percent = download.total > 0 ? Math.min(100, Math.floor((download.loaded / download.total) * 100)) : 0
      return { kind: 'downloading', percent, loaded: download.loaded, total: download.total }
    }
    case 'verifying':
      return { kind: 'verifying' }
    case 'ready':
      return { kind: 'ready', version: download.version }
    case 'failed':
      return { kind: 'failed', reason: download.error ?? 'network' }
    case 'cancelled':
      return { kind: 'cancelled' }
  }

  if (!check) return checkPending ? { kind: 'checking' } : { kind: 'idle' }
  if (check.error === 'noAsset')
    return { kind: 'noAsset', version: check.latest_version, releaseUrl: check.release_url }
  if (check.error) return { kind: 'error', reason: check.error }
  if (check.has_update)
    return { kind: 'available', version: check.latest_version ?? '', releaseUrl: check.release_url }
  return { kind: 'upToDate', version: check.latest_version ?? '' }
}
