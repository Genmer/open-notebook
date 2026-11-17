import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import {
  sourceAnnotationsApi,
  type AnnotationColor,
  type AnnotationLineStyle,
  type SourceAnnotation,
} from '@/lib/api/source-annotations'
import { useTranslation } from '@/lib/hooks/use-translation'

// 论文工作台读模式批注：一次拉全量（无 page 维度），乐观更新 + 失败回滚
// （语义照 use-annotations.ts，减去 PDF page 分页）。
const ESSAY_ANNOTATIONS_KEY = 'source-annotations'

export interface EssayAnnotationInput {
  color: AnnotationColor
  line_style: AnnotationLineStyle
  quote: string
  start_offset: number
  end_offset: number
  prefix?: string
  suffix?: string
}

export function useEssayAnnotations(sourceId: string | null) {
  return useQuery({
    queryKey: [ESSAY_ANNOTATIONS_KEY, sourceId, 'all'],
    queryFn: () => sourceAnnotationsApi.list(sourceId as string),
    enabled: sourceId != null && sourceId !== '',
  })
}

export function useCreateEssayAnnotation(sourceId: string | null) {
  const queryClient = useQueryClient()
  const { t } = useTranslation()
  const key = [ESSAY_ANNOTATIONS_KEY, sourceId, 'all']
  return useMutation({
    mutationFn: async (input: EssayAnnotationInput) => {
      if (input.quote.length > 5000) {
        throw new Error('quote_too_long')
      }
      return sourceAnnotationsApi.create({
        source_id: sourceId as string,
        color: input.color,
        line_style: input.line_style,
        text_anchor: {
          quote: input.quote,
          prefix: input.prefix ?? '',
          suffix: input.suffix ?? '',
          start_offset: input.start_offset,
          end_offset: input.end_offset,
        },
      })
    },
    onMutate: async (input) => {
      await queryClient.cancelQueries({ queryKey: key })
      const previous = queryClient.getQueryData<SourceAnnotation[]>(key)
      if (previous) {
        const optimistic: SourceAnnotation = {
          id: `optimistic-${Date.now()}`,
          source: sourceId as string,
          color: input.color,
          line_style: input.line_style,
          body: null,
          display_position: null,
          quote: input.quote,
          text_anchor: {
            quote: input.quote,
            start_offset: input.start_offset,
            end_offset: input.end_offset,
          },
          pdf_anchor: null,
          page: null,
          start_offset: input.start_offset,
          created: new Date().toISOString(),
          updated: new Date().toISOString(),
        }
        queryClient.setQueryData<SourceAnnotation[]>(key, [
          ...previous,
          optimistic,
        ])
      }
      return { previous }
    },
    onError: (error: unknown, _input, context) => {
      queryClient.setQueryData(key, context?.previous)
      const message =
        error instanceof Error && error.message === 'quote_too_long'
          ? t('ruankao.essay.read.annot.quoteTooLong')
          : t('ruankao.essay.read.annot.failed')
      toast.error(message)
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: key })
    },
  })
}

export function useRemoveEssayAnnotation(sourceId: string | null) {
  const queryClient = useQueryClient()
  const { t } = useTranslation()
  const key = [ESSAY_ANNOTATIONS_KEY, sourceId, 'all']
  return useMutation({
    mutationFn: (annotationId: string) => sourceAnnotationsApi.remove(annotationId),
    onMutate: async (annotationId) => {
      await queryClient.cancelQueries({ queryKey: key })
      const previous = queryClient.getQueryData<SourceAnnotation[]>(key)
      if (previous) {
        queryClient.setQueryData<SourceAnnotation[]>(
          key,
          previous.filter((a) => a.id !== annotationId),
        )
      }
      return { previous }
    },
    onError: (error: unknown, _id, context) => {
      queryClient.setQueryData(key, context?.previous)
      toast.error(t('ruankao.essay.read.annot.failed'))
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: key })
    },
  })
}
