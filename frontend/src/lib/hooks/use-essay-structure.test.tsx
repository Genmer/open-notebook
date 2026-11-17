import type { ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  ESSAY_STRUCTURE_QUERY_KEY,
  useAnalyzeEssayStructure,
  useEssayStructure,
} from './use-essay-structure'
import { ruankaoEssayStructureApi } from '@/lib/api/ruankao-essay-structure'

const getSpy = vi.spyOn(ruankaoEssayStructureApi, 'get')
const analyzeSpy = vi.spyOn(ruankaoEssayStructureApi, 'analyze')

function unanalyzed() {
  return {
    source_id: 'source:s1',
    analyzed: false,
    is_essay: false,
    overall_confidence: null,
    sections: [],
    created: null,
    updated: null,
  }
}

function analyzed() {
  return {
    source_id: 'source:s1',
    analyzed: true,
    is_essay: true,
    overall_confidence: 0.9,
    sections: [
      {
        type: 'abstract' as const,
        start_offset: 0,
        end_offset: 250,
        char_count: 250,
        confidence: 1,
      },
    ],
    created: '2026-10-01T00:00:00',
    updated: '2026-10-01T00:00:00',
  }
}

function makeWrapper(client: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>
  }
}

describe('useAnalyzeEssayStructure', () => {
  beforeEach(() => {
    getSpy.mockReset()
    analyzeSpy.mockReset()
  })

  it('mutation 触发 analyze(sourceId) 并失效同源分段查询（get 重取）', async () => {
    getSpy.mockResolvedValueOnce(unanalyzed()).mockResolvedValueOnce(analyzed())
    analyzeSpy.mockResolvedValue(analyzed())

    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    })
    const wrapper = makeWrapper(client)
    const structure = renderHook(() => useEssayStructure('source:s1'), { wrapper })
    const mutation = renderHook(() => useAnalyzeEssayStructure(), { wrapper })

    await waitFor(() => expect(structure.result.current.data?.analyzed).toBe(false))
    expect(getSpy).toHaveBeenCalledTimes(1)

    await act(async () => {
      mutation.result.current.mutate('source:s1')
    })
    expect(analyzeSpy).toHaveBeenCalledWith('source:s1')
    // invalidate → 同 key 的活跃查询自动重取拿到新形态
    await waitFor(() => expect(structure.result.current.data?.analyzed).toBe(true))
    expect(getSpy).toHaveBeenCalledTimes(2)
  })

  it('缓存键口径：[ESSAY_STRUCTURE_QUERY_KEY, sourceId]', () => {
    expect(ESSAY_STRUCTURE_QUERY_KEY).toBe('ruankao-essay-structure')
  })
})
