import apiClient from './client'

export type UpdateErrorReason =
  | 'network'
  | 'rateLimited'
  | 'noRelease'
  | 'noAsset'
  | 'unexpectedDownload'
  | 'checksumMismatch'
  | 'diskSpace'
  | 'writeFailed'
  | 'fileMissing'

export type UpdateDownloadState = 'idle' | 'downloading' | 'verifying' | 'ready' | 'failed' | 'cancelled'

export interface UpdateAssetInfo {
  name: string
  size: number
}

export interface UpdateCheckResponse {
  supported: boolean
  current_version: string | null
  latest_version: string | null
  has_update: boolean
  release_url: string | null
  asset: UpdateAssetInfo | null
  error: UpdateErrorReason | null
  checked_at: string | null
}

export interface UpdateDownloadStatus {
  supported: boolean
  state: UpdateDownloadState
  version: string | null
  loaded: number
  total: number
  error: UpdateErrorReason | null
}

export const desktopUpdatesApi = {
  check: (refresh = false) =>
    apiClient
      .get<UpdateCheckResponse>('/updates/check', { params: refresh ? { refresh: true } : undefined })
      .then(r => r.data),
  getDownloadStatus: () => apiClient.get<UpdateDownloadStatus>('/updates/download').then(r => r.data),
  startDownload: () => apiClient.post<UpdateDownloadStatus>('/updates/download').then(r => r.data),
  cancelDownload: () => apiClient.post<UpdateDownloadStatus>('/updates/download/cancel').then(r => r.data),
  openInstaller: () => apiClient.post<{ opened: boolean }>('/updates/open').then(r => r.data),
}
