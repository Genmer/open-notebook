import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { ruankaoEssayStructureApi } from '@/lib/api/ruankao-essay-structure'

// 分段识别缓存键；重新识别成功后按同 key 失效刷新
export const ESSAY_STRUCTURE_QUERY_KEY = 'ruankao-essay-structure'

export function useEssayStructure(sourceId: string | null) {
  return useQuery({
    queryKey: [ESSAY_STRUCTURE_QUERY_KEY, sourceId],
    queryFn: () => ruankaoEssayStructureApi.get(sourceId as string),
    enabled: sourceId != null && sourceId !== '',
  })
}

export function useAnalyzeEssayStructure() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (sourceId: string) => ruankaoEssayStructureApi.analyze(sourceId),
    onSuccess: (data) => {
      queryClient.invalidateQueries({
        queryKey: [ESSAY_STRUCTURE_QUERY_KEY, data.source_id],
      })
    },
  })
}
