import apiClient from './client'

// 软考论文分段识别 API client（ADR-021）。offset 均为 Unicode code point
// 下标，与批注 text_anchor 同口径；后端 full_text[start:end] 恒等于段文本。
export type RuankaoEssaySectionType =
  | 'abstract'
  | 'background'
  | 'q2'
  | 'arg1'
  | 'arg2'
  | 'arg3'
  | 'arg4'
  | 'closing'

export interface RuankaoEssaySection {
  type: RuankaoEssaySectionType
  start_offset: number
  end_offset: number
  char_count: number
  confidence: number
}

export interface RuankaoEssayStructure {
  source_id: string
  analyzed: boolean
  is_essay: boolean
  overall_confidence: number | null
  sections: RuankaoEssaySection[]
  created: string | null
  updated: string | null
}

export const ruankaoEssayStructureApi = {
  /** 已存储的识别结果；无行时后端返回未识别形态（analyzed=false）。 */
  get: async (sourceId: string): Promise<RuankaoEssayStructure> => {
    const response = await apiClient.get<RuankaoEssayStructure>(
      '/ruankao/essay-structure',
      { params: { source_id: sourceId } },
    )
    return response.data
  },

  /** 重新识别：论文 upsert 覆盖旧分段，非论文清行不落。 */
  analyze: async (sourceId: string): Promise<RuankaoEssayStructure> => {
    const response = await apiClient.post<RuankaoEssayStructure>(
      '/ruankao/essay-structure/analyze',
      { source_id: sourceId },
    )
    return response.data
  },
}
