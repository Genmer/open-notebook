type PageReadyApi = { page_ready?: () => void }

let requested = false
let listening = false

function send(): void {
  const api = (window as unknown as { pywebview?: { api?: PageReadyApi } }).pywebview?.api
  if (typeof api?.page_ready === 'function') api.page_ready()
}

export function hasRequestedPageReady(): boolean {
  return requested
}

export function notifyPageReady(): void {
  if (typeof window === 'undefined') return
  requested = true
  try {
    const api = (window as unknown as { pywebview?: { api?: PageReadyApi } }).pywebview?.api
    if (typeof api?.page_ready === 'function') {
      api.page_ready()
      return
    }
    // pywebview 在页面 load 之后才注入桥接：渲染更早时等 pywebviewready 再发；浏览器里该事件不会触发
    if (!listening) {
      listening = true
      window.addEventListener('pywebviewready', send, { once: true })
    }
  } catch {
    // 桥接不可用时忽略
  }
}
