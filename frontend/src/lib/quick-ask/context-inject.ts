// QuickAsk 显式注入通道（ADR-022）：问一问等入口把整段文本推进侧卡上下文。
// 模块级 store 与 React 状态解耦——入口只管 push，QuickAskHost 订阅后决定
// 去重/上限/打开面板；无订阅者时 push 静默丢弃（侧卡未挂载）。

export interface QuickAskContextBlock {
  label: string
  text: string
}

type Listener = (block: QuickAskContextBlock) => void

let listener: Listener | null = null

export function subscribeQuickAskContext(l: Listener): () => void {
  listener = l
  return () => {
    if (listener === l) listener = null
  }
}

export function pushQuickAskContext(block: QuickAskContextBlock): void {
  listener?.(block)
}
