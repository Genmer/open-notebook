'use client'

import { useEffect, useState } from 'react'
import { Card } from '@/components/ui/card'
import { getConfig } from '@/lib/config'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Progress } from '@/components/ui/progress'
import { useTranslation } from '@/lib/hooks/use-translation'
import { formatBytes } from '@/lib/utils/format'
import {
  UPDATE_ERROR_TEXT_KEYS,
  resolveUpdatePanelState,
  useCancelUpdateDownload,
  useCheckForUpdates,
  useDesktopUpdateCheck,
  useOpenUpdateInstaller,
  useStartUpdateDownload,
  useUpdateDownloadStatus,
} from '@/lib/hooks/use-desktop-updates'

export function SystemInfo() {
  const { t } = useTranslation()
  const [config, setConfig] = useState<{
    version: string
    latestVersion?: string | null
    hasUpdate?: boolean
  } | null>(null)
  const [isLoading, setIsLoading] = useState(true)

  const download = useUpdateDownloadStatus()
  // 检查结果只在支持更新的环境（桌面模式）里取
  const check = useDesktopUpdateCheck(download.data?.supported === true)
  const checkForUpdates = useCheckForUpdates()
  const startDownload = useStartUpdateDownload()
  const cancelDownload = useCancelUpdateDownload()
  const openInstaller = useOpenUpdateInstaller()

  const panel = resolveUpdatePanelState(
    download.data,
    check.data,
    check.isPending && check.fetchStatus === 'fetching',
  )

  useEffect(() => {
    const loadConfig = async () => {
      try {
        const cfg = await getConfig()
        setConfig(cfg)
      } catch (error) {
        console.error('Failed to load config:', error)
      } finally {
        setIsLoading(false)
      }
    }

    loadConfig()
  }, [])

  if (isLoading) {
    return (
      <Card className="p-6">
        <div className="space-y-4">
          <h2 className="font-display text-xl font-semibold tracking-tight">{t('advanced.systemInfo')}</h2>
          <div className="text-sm text-muted-foreground">{t('common.loading')}</div>
        </div>
      </Card>
    )
  }

  return (
    <Card className="p-6">
      <div className="space-y-4">
        <h2 className="font-display text-xl font-semibold tracking-tight">{t('advanced.systemInfo')}</h2>

        <div className="space-y-3">
          {/* Current Version */}
          <div className="flex items-center justify-between">
            <span className="text-sm font-medium">{t('advanced.currentVersion')}</span>
            <Badge variant="outline" className="font-mono text-[11px]">{config?.version || t('advanced.unknown')}</Badge>
          </div>

          {panel.kind === 'unsupported' && (
            <>
              {/* Latest Version */}
              {config?.latestVersion && (
                <div className="flex items-center justify-between">
                  <span className="text-sm font-medium">{t('advanced.latestVersion')}</span>
                  <Badge variant="outline" className="font-mono text-[11px]">{config.latestVersion}</Badge>
                </div>
              )}

              {/* Update Status */}
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium">{t('advanced.status')}</span>
                {config?.hasUpdate ? (
                  <Badge variant="outline" className="border-transparent bg-warn-tint text-warn">
                    {t('advanced.updateAvailable', { version: config.latestVersion || '' })}
                  </Badge>
                ) : config?.latestVersion ? (
                  <Badge variant="outline" className="text-fern border-fern/30">
                    {t('advanced.upToDate')}
                  </Badge>
                ) : (
                  <Badge variant="outline" className="text-muted-foreground">
                    {t('advanced.unknown')}
                  </Badge>
                )}
              </div>

              {/* GitHub Repository Link */}
              {config?.hasUpdate && (
                <div className="pt-2 border-t">
                  <a
                    href="https://github.com/lfnovo/open-notebook"
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-sm text-primary hover:underline inline-flex items-center gap-1"
                  >
                    {t('advanced.viewOnGithub')}
                    <svg
                      className="w-4 h-4"
                      fill="none"
                      stroke="currentColor"
                      viewBox="0 0 24 24"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M10 6H6a2 2 0 00-2 2v10a2 2 0 002 2h10a2 2 0 002-2v-4M14 4h6m0 0v6m0-6L10 14"
                      />
                    </svg>
                  </a>
                </div>
              )}

              {/* Version Check Failed Message */}
              {!config?.latestVersion && config?.version && (
                <div className="pt-2 text-xs text-muted-foreground">
                  {t('advanced.updateCheckFailed')}
                </div>
              )}
            </>
          )}

          {panel.kind === 'idle' && (
            <div className="pt-2">
              <Button variant="outline" onClick={() => checkForUpdates.mutate()}>
                {t('advanced.checkForUpdates')}
              </Button>
            </div>
          )}

          {panel.kind === 'checking' && (
            <div className="pt-2">
              <Button variant="outline" disabled>
                {t('advanced.checking')}
              </Button>
            </div>
          )}

          {panel.kind === 'error' && (
            <>
              <div className="text-sm text-destructive">{t(UPDATE_ERROR_TEXT_KEYS[panel.reason])}</div>
              <div className="pt-2">
                <Button variant="outline" onClick={() => checkForUpdates.mutate()}>
                  {t('advanced.checkForUpdates')}
                </Button>
              </div>
            </>
          )}

          {panel.kind === 'upToDate' && (
            <>
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium">{t('advanced.latestVersion')}</span>
                <Badge variant="outline" className="font-mono text-[11px]">{panel.version}</Badge>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium">{t('advanced.status')}</span>
                <Badge variant="outline" className="text-fern border-fern/30">
                  {t('advanced.upToDate')}
                </Badge>
              </div>
              <div className="pt-2">
                <Button variant="outline" onClick={() => checkForUpdates.mutate()}>
                  {t('advanced.checkForUpdates')}
                </Button>
              </div>
            </>
          )}

          {panel.kind === 'available' && (
            <>
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium">{t('advanced.latestVersion')}</span>
                <Badge variant="outline" className="font-mono text-[11px]">{panel.version}</Badge>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium">{t('advanced.status')}</span>
                <Badge variant="outline" className="border-transparent bg-warn-tint text-warn">
                  {t('advanced.updateAvailable', { version: panel.version })}
                </Badge>
              </div>
              <div className="pt-2 flex items-center gap-2">
                <Button onClick={() => startDownload.mutate()}>
                  {t('advanced.updateDownload')}
                </Button>
                {panel.releaseUrl && (
                  <Button variant="outline" asChild>
                    <a href={panel.releaseUrl} target="_blank" rel="noopener noreferrer">
                      {t('advanced.viewReleaseNotes')}
                    </a>
                  </Button>
                )}
              </div>
            </>
          )}

          {panel.kind === 'noAsset' && (
            <>
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium">{t('advanced.status')}</span>
                <Badge variant="outline" className="border-transparent bg-warn-tint text-warn">
                  {t('advanced.updateAvailable', { version: panel.version || '' })}
                </Badge>
              </div>
              <div className="text-sm text-muted-foreground">{t('advanced.updateErrors.noAsset')}</div>
              {panel.releaseUrl && (
                <div className="pt-2">
                  <Button variant="outline" asChild>
                    <a href={panel.releaseUrl} target="_blank" rel="noopener noreferrer">
                      {t('advanced.viewReleaseNotes')}
                    </a>
                  </Button>
                </div>
              )}
            </>
          )}

          {panel.kind === 'downloading' && (
            <>
              <Progress value={panel.percent} data-testid="update-progress" />
              <div className="text-sm text-muted-foreground" data-testid="update-progress-label">
                {t('advanced.updateDownloading', { percent: panel.percent })}
                {' · '}
                {t('advanced.updateDownloadProgress', {
                  loaded: formatBytes(panel.loaded),
                  total: formatBytes(panel.total),
                })}
              </div>
              <div className="pt-2">
                <Button variant="outline" onClick={() => cancelDownload.mutate()}>
                  {t('common.cancel')}
                </Button>
              </div>
            </>
          )}

          {panel.kind === 'verifying' && (
            <>
              <Progress value={100} data-testid="update-progress" />
              <div className="text-sm text-muted-foreground" data-testid="update-progress-label">
                {t('advanced.updateVerifying')}
              </div>
            </>
          )}

          {panel.kind === 'ready' && (
            <>
              <div className="text-sm">{t('advanced.updateReadyTitle', { version: panel.version || '' })}</div>
              <div className="text-sm text-muted-foreground">{t('advanced.updateReadyHint')}</div>
              <div className="pt-2">
                <Button onClick={() => openInstaller.mutate()}>
                  {t('advanced.updateOpenInstaller')}
                </Button>
              </div>
            </>
          )}

          {panel.kind === 'failed' && (
            <>
              <div className="text-sm text-destructive">{t('advanced.updateFailed')}</div>
              <div className="text-sm text-destructive">{t(UPDATE_ERROR_TEXT_KEYS[panel.reason])}</div>
              <div className="pt-2">
                <Button variant="outline" onClick={() => startDownload.mutate()}>
                  {t('common.retry')}
                </Button>
              </div>
            </>
          )}

          {panel.kind === 'cancelled' && (
            <>
              {check.data?.latest_version && (
                <div className="flex items-center justify-between">
                  <span className="text-sm font-medium">{t('advanced.latestVersion')}</span>
                  <Badge variant="outline" className="font-mono text-[11px]">{check.data.latest_version}</Badge>
                </div>
              )}
              <div className="pt-2">
                <Button onClick={() => startDownload.mutate()}>
                  {t('advanced.updateDownload')}
                </Button>
              </div>
            </>
          )}
        </div>
      </div>
    </Card>
  )
}
