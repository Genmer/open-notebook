'use client'

import { useAuth } from '@/lib/hooks/use-auth'
import { useVersionCheck } from '@/lib/hooks/use-version-check'
import { notifyPageReady } from '@/lib/desktop-bridge'
import { useRouter } from 'next/navigation'
import { useEffect, useState } from 'react'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { ErrorBoundary } from '@/components/common/ErrorBoundary'
import { ModalProvider } from '@/components/providers/ModalProvider'
import { CreateDialogsProvider } from '@/lib/hooks/use-create-dialogs'
import { CommandPalette } from '@/components/common/CommandPalette'
import { QuickAskHost } from '@/components/quick-ask/QuickAskHost'

export default function DashboardLayout({
  children,
}: {
  children: React.ReactNode
}) {
  const { isAuthenticated, isLoading } = useAuth()
  const router = useRouter()
  const [hasCheckedAuth, setHasCheckedAuth] = useState(false)
  // 页面就绪：鉴权检查结束、加载结束且已登录，首次渲染出功能页面时通知桌面壳显示主窗口
  const pageReady = !isLoading && hasCheckedAuth && isAuthenticated

  // Check for version updates once per session
  useVersionCheck(pageReady)

  useEffect(() => {
    if (pageReady) notifyPageReady()
  }, [pageReady])

  useEffect(() => {
    // Mark that we've completed the initial auth check
    if (!isLoading) {
      setHasCheckedAuth(true)

      // Redirect to login if not authenticated
      if (!isAuthenticated) {
        // Store the current path to redirect back after login
        const currentPath = window.location.pathname + window.location.search
        sessionStorage.setItem('redirectAfterLogin', currentPath)
        router.push('/login')
      }
    }
  }, [isAuthenticated, isLoading, router])

  // Show loading spinner during initial auth check or while loading
  if (isLoading || !hasCheckedAuth) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <LoadingSpinner />
      </div>
    )
  }

  // Don't render anything if not authenticated (during redirect)
  if (!isAuthenticated) {
    return null
  }

  return (
    <ErrorBoundary>
      <CreateDialogsProvider>
        {children}
        <ModalProvider />
        <CommandPalette />
        {/* 快捷问答侧边卡：挂在 dashboard 布局 → 所有页面（含 window.open
            新窗口打开的应用页）都可用，且路由切换不卸载 */}
        <QuickAskHost />
      </CreateDialogsProvider>
    </ErrorBoundary>
  )
}
