'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { MessageSquareText } from 'lucide-react'

import { useTranslation } from '@/lib/hooks/use-translation'

// 悬浮钮位置（视口左上原点，卡片左上角坐标）。只在拖动松手时写入 LS，
// 其余读取均为只读 effect（StrictMode 纪律见 QuickAskHost 的坑注释）。
const LS_POS = 'quickask:launcherPos'
const MARGIN = 8
const HOLD_MS = 300
const DRAG_THRESHOLD_PX = 8

interface LauncherPos {
  x: number
  y: number
}

interface QuickAskLauncherProps {
  onOpen: () => void
}

interface PressState {
  pointerId: number
  startX: number
  startY: number
  offsetX: number
  offsetY: number
  at: number
}

function clampIntoViewport(x: number, y: number, w: number, h: number): LauncherPos {
  const vw = window.innerWidth
  const vh = window.innerHeight
  return {
    x: Math.min(Math.max(x, MARGIN), Math.max(MARGIN, vw - w - MARGIN)),
    y: Math.min(Math.max(y, MARGIN), Math.max(MARGIN, vh - h - MARGIN)),
  }
}

/** 读取已存位置；损坏或越界返回 null（=CSS 右下默认）。 */
export function readSavedLauncherPos(): LauncherPos | null {
  try {
    const raw = window.localStorage.getItem(LS_POS)
    if (!raw) return null
    const saved = JSON.parse(raw) as Partial<LauncherPos>
    if (
      typeof saved.x !== 'number' ||
      typeof saved.y !== 'number' ||
      Number.isNaN(saved.x) ||
      Number.isNaN(saved.y) ||
      saved.x < 0 ||
      saved.y < 0 ||
      saved.x >= window.innerWidth ||
      saved.y >= window.innerHeight
    ) {
      return null
    }
    return { x: saved.x, y: saved.y }
  } catch {
    return null
  }
}

export function QuickAskLauncher({ onOpen }: QuickAskLauncherProps) {
  const { t } = useTranslation()
  const btnRef = useRef<HTMLButtonElement | null>(null)
  const [pos, setPos] = useState<LauncherPos | null>(null)
  const posRef = useRef<LauncherPos | null>(null)
  const [dragging, setDragging] = useState(false)
  const draggingRef = useRef(false)
  const pressRef = useRef<PressState | null>(null)
  const holdTimerRef = useRef<number | null>(null)
  // 拖动/长按后的原生 click 抑制：开面板只走 click 一次
  const suppressClickRef = useRef(false)

  const applyPos = useCallback((next: LauncherPos) => {
    posRef.current = next
    setPos(next)
  }, [])

  const setDrag = useCallback((next: boolean) => {
    draggingRef.current = next
    setDragging(next)
  }, [])

  const clearHoldTimer = useCallback(() => {
    if (holdTimerRef.current !== null) {
      window.clearTimeout(holdTimerRef.current)
      holdTimerRef.current = null
    }
  }, [])

  // 挂载一次性恢复位置（只读 effect）
  useEffect(() => {
    const saved = readSavedLauncherPos()
    if (!saved) return
    const el = btnRef.current
    applyPos(
      clampIntoViewport(saved.x, saved.y, el?.offsetWidth ?? 0, el?.offsetHeight ?? 0),
    )
  }, [applyPos])

  // resize 只夹紧内存坐标，不写 LS
  useEffect(() => {
    const onResize = () => {
      const prev = posRef.current
      if (!prev) return
      const el = btnRef.current
      applyPos(
        clampIntoViewport(
          prev.x,
          prev.y,
          el?.offsetWidth ?? 0,
          el?.offsetHeight ?? 0,
        ),
      )
    }
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [applyPos])

  useEffect(() => clearHoldTimer, [clearHoldTimer])

  const handlePointerDown = (e: React.PointerEvent<HTMLButtonElement>) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return
    const el = btnRef.current
    if (!el || pressRef.current) return
    const rect = el.getBoundingClientRect()
    try {
      el.setPointerCapture(e.pointerId)
    } catch {
      // jsdom / 已释放指针：捕获失败不影响坐标逻辑
    }
    suppressClickRef.current = false
    pressRef.current = {
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      offsetX: e.clientX - rect.left,
      offsetY: e.clientY - rect.top,
      at: performance.now(),
    }
    setDrag(false)
    clearHoldTimer()
    holdTimerRef.current = window.setTimeout(() => setDrag(true), HOLD_MS)
  }

  const handlePointerMove = (e: React.PointerEvent<HTMLButtonElement>) => {
    const press = pressRef.current
    if (!press || e.pointerId !== press.pointerId) return
    const dx = e.clientX - press.startX
    const dy = e.clientY - press.startY
    if (!draggingRef.current) {
      if (Math.abs(dx) <= DRAG_THRESHOLD_PX && Math.abs(dy) <= DRAG_THRESHOLD_PX) {
        return
      }
      // 300ms 内位移超阈值：立即转拖动并取消点击
      clearHoldTimer()
      setDrag(true)
    }
    const el = btnRef.current
    applyPos(
      clampIntoViewport(
        e.clientX - press.offsetX,
        e.clientY - press.offsetY,
        el?.offsetWidth ?? 0,
        el?.offsetHeight ?? 0,
      ),
    )
  }

  const endPress = useCallback(
    (e: React.PointerEvent<HTMLButtonElement>) => {
      const press = pressRef.current
      if (!press || e.pointerId !== press.pointerId) return
      clearHoldTimer()
      if (draggingRef.current) {
        // 吸附最近水平边缘，此刻显式写 LS（唯一写入点）
        const el = btnRef.current
        const w = el?.offsetWidth ?? 0
        const h = el?.offsetHeight ?? 0
        const snapped = clampIntoViewport(
          e.clientX - press.offsetX,
          e.clientY - press.offsetY,
          w,
          h,
        )
        snapped.x =
          snapped.x + w / 2 < window.innerWidth / 2
            ? MARGIN
            : Math.max(MARGIN, window.innerWidth - w - MARGIN)
        applyPos(snapped)
        try {
          window.localStorage.setItem(LS_POS, JSON.stringify(snapped))
        } catch {
          // LS 满/禁用：位置仅本次会话生效
        }
        suppressClickRef.current = true
      }
      setDrag(false)
      pressRef.current = null
    },
    [applyPos, clearHoldTimer, setDrag],
  )

  const handleClick = () => {
    if (suppressClickRef.current) {
      suppressClickRef.current = false
      return
    }
    // 短按开面板：pointerup 未进入拖动态时放行原生 click
    onOpen()
  }

  return (
    <button
      ref={btnRef}
      type="button"
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={endPress}
      onPointerCancel={endPress}
      onClick={handleClick}
      className={
        'fixed z-40 flex h-11 items-center gap-2 rounded-xl border border-border/60 ' +
        'bg-background/70 px-3 text-sm font-medium shadow-lg backdrop-blur-md ' +
        (dragging ? 'cursor-grabbing touch-none select-none' : 'cursor-grab')
      }
      style={
        pos
          ? { left: pos.x, top: pos.y, right: 'auto', bottom: 'auto' }
          : { right: '1.5rem', bottom: '1.5rem' }
      }
      aria-label={t('quickAsk.launcherAria')}
      title={t('quickAsk.launcherAria')}
      data-testid="quick-ask-launcher"
      data-dragging={dragging ? 'true' : undefined}
    >
      <MessageSquareText className="h-4 w-4 text-primary" />
      {t('quickAsk.title')}
    </button>
  )
}
