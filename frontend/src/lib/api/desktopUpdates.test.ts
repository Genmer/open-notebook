import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from 'vitest'

vi.mock('./client', () => {
  const mock = {
    get: vi.fn(),
    post: vi.fn(),
    delete: vi.fn(),
  }
  return { default: mock, apiClient: mock }
})

import { desktopUpdatesApi } from './desktopUpdates'
import { apiClient } from './client'

beforeEach(() => {
  vi.clearAllMocks()
})

afterEach(() => {
  vi.restoreAllMocks()
})

const respond = <T,>(data: T) => {
  ;(apiClient.get as Mock).mockResolvedValue({ data })
  ;(apiClient.post as Mock).mockResolvedValue({ data })
}

describe('desktopUpdatesApi', () => {
  it('checks without the refresh param by default', async () => {
    const result = { supported: true, has_update: false }
    respond(result)

    await expect(desktopUpdatesApi.check()).resolves.toBe(result)
    expect(apiClient.get).toHaveBeenCalledWith('/updates/check', { params: undefined })
  })

  it('passes refresh=true on a manual check', async () => {
    respond({ supported: true })

    await desktopUpdatesApi.check(true)
    expect(apiClient.get).toHaveBeenCalledWith('/updates/check', { params: { refresh: true } })
  })

  it('reads the download status from GET /updates/download', async () => {
    const status = { supported: true, state: 'downloading' }
    respond(status)

    await expect(desktopUpdatesApi.getDownloadStatus()).resolves.toBe(status)
    expect(apiClient.get).toHaveBeenCalledWith('/updates/download')
  })

  it('starts a download via POST /updates/download', async () => {
    const status = { supported: true, state: 'downloading' }
    respond(status)

    await expect(desktopUpdatesApi.startDownload()).resolves.toBe(status)
    expect(apiClient.post).toHaveBeenCalledWith('/updates/download')
  })

  it('cancels via POST /updates/download/cancel', async () => {
    respond({ supported: true, state: 'cancelled' })

    await desktopUpdatesApi.cancelDownload()
    expect(apiClient.post).toHaveBeenCalledWith('/updates/download/cancel')
  })

  it('opens the installer via POST /updates/open', async () => {
    respond({ opened: true })

    await expect(desktopUpdatesApi.openInstaller()).resolves.toEqual({ opened: true })
    expect(apiClient.post).toHaveBeenCalledWith('/updates/open')
  })
})
