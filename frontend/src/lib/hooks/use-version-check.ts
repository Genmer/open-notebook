import { useEffect } from 'react'
import { isAxiosError } from 'axios'
import { toast } from 'sonner'
import { useRouter } from 'next/navigation'
import { useQueryClient } from '@tanstack/react-query'
import { getConfig } from '@/lib/config'
import { useTranslation } from '@/lib/hooks/use-translation'
import { desktopUpdatesApi } from '@/lib/api/desktopUpdates'
import { QUERY_KEYS } from '@/lib/api/query-client'

// 模块级标记：根布局的 I18nProvider 重新挂载会让组件内 ref 失效
let hasChecked = false

// 后台检查一次：桌面模式走 /updates 接口弹下载提示，网页版走上游 getConfig 的 GitHub 版本提示
async function runBackgroundUpdateCheck(
  t: (key: string, params?: Record<string, unknown>) => string,
  router: ReturnType<typeof useRouter>,
  queryClient: ReturnType<typeof useQueryClient>,
) {
  let supported = false
  try {
    supported = (await desktopUpdatesApi.getDownloadStatus()).supported
  } catch {
    // 接口不存在（404）或异常：按不支持处理，不提示
    supported = false
  }

  if (supported) {
    let result
    try {
      result = await desktopUpdatesApi.check()
    } catch {
      return // 后台检查失败不出声
    }
    if (!result.has_update || !result.latest_version || !result.asset) return

    toast.info(t('advanced.updateAvailable', { version: result.latest_version }), {
      description: t('advanced.updateAvailableDesc'),
      duration: Infinity,
      closeButton: true,
      action: {
        label: t('advanced.updateDownload'),
        onClick: () => {
          router.push('/advanced')
          desktopUpdatesApi
            .startDownload()
            .catch((error: unknown) => {
              // 409 = 已在下载中（快速双击会拿到）：下载照常进行，不弹失败
              if (isAxiosError(error) && error.response?.status === 409) return
              toast.error(t('advanced.updateFailed'))
            })
            .finally(() =>
              queryClient.invalidateQueries({ queryKey: QUERY_KEYS.desktopUpdateDownload }),
            )
        },
      },
    })
    return
  }

  // 网页版：沿用上游仓库版本提示
  getConfig()
    .then(config => {
      if (!config.hasUpdate || !config.latestVersion) return

      const dismissKey = `version_notification_dismissed_${config.latestVersion}`
      if (sessionStorage.getItem(dismissKey)) return

      toast.info(t('advanced.updateAvailable', { version: config.latestVersion }), {
        description: t('advanced.updateAvailableDesc'),
        duration: Infinity,
        closeButton: true,
        action: {
          label: t('advanced.viewOnGithub'),
          onClick: () => window.open('https://github.com/lfnovo/open-notebook', '_blank', 'noopener,noreferrer'),
        },
        onDismiss: () => sessionStorage.setItem(dismissKey, 'true'),
      })
    })
    .catch(() => {
      // Silently fail - version check is non-critical
    })
}

/**
 * Hook to check for version updates and display notification.
 * Should be called once per session in the dashboard layout, gated by `enabled`
 * (true only after auth has settled and the page is actually usable).
 */
export function useVersionCheck(enabled: boolean) {
  const { t } = useTranslation()
  const router = useRouter()
  const queryClient = useQueryClient()

  useEffect(() => {
    if (!enabled || hasChecked) return
    hasChecked = true
    void runBackgroundUpdateCheck(t, router, queryClient)
  }, [enabled, t, router, queryClient])
}
