import { QueryClient } from '@tanstack/react-query'
import { isNotFoundError } from '@/lib/utils/error-handler'

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5 * 60 * 1000, // 5 minutes
      gcTime: 10 * 60 * 1000, // 10 minutes
      // Retry transient failures, but never retry 404s: the item was
      // deleted (or never existed) and retrying cannot change that.
      retry: (failureCount, error) => !isNotFoundError(error) && failureCount < 2,
      refetchOnWindowFocus: false,
    },
    mutations: {
      retry: 1,
    },
  },
})

export const QUERY_KEYS = {
  notebooks: ['notebooks'] as const,
  notebook: (id: string) => ['notebooks', id] as const,
  notes: (notebookId?: string) => ['notes', notebookId] as const,
  note: (id: string) => ['notes', id] as const,
  sources: (notebookId?: string) => ['sources', notebookId] as const,
  sourcesInfinite: (notebookId: string) => ['sources', 'infinite', notebookId] as const,
  source: (id: string) => ['sources', id] as const,
  sourceTypeGroups: ['sources', 'type-groups'] as const,
  settings: ['settings'] as const,
  sourceChatSessions: (sourceId: string) => ['source-chat', sourceId, 'sessions'] as const,
  sourceChatSession: (sourceId: string, sessionId: string) => ['source-chat', sourceId, 'sessions', sessionId] as const,
  notebookChatSessions: (notebookId: string) => ['notebook-chat', notebookId, 'sessions'] as const,
  notebookChatSession: (sessionId: string) => ['notebook-chat', 'sessions', sessionId] as const,
  podcastEpisodes: ['podcasts', 'episodes'] as const,
  podcastEpisode: (episodeId: string) => ['podcasts', 'episodes', episodeId] as const,
  episodeProfiles: ['podcasts', 'episode-profiles'] as const,
  speakerProfiles: ['podcasts', 'speaker-profiles'] as const,
  languages: ['languages'] as const,
  embeddingStatus: ['embeddings', 'status'] as const,
  sourceViews: ['source-views'] as const,
  sourceViewGroups: (viewId: string) => ['source-views', 'groups', viewId] as const,
  contextPreferences: (notebookId: string, folderId: string | null) =>
    ['context-preferences', notebookId, folderId] as const,
  usageSummary: (days: number, callType?: string) =>
    ['usage', 'summary', days, callType ?? null] as const,
  usageRecords: ['usage', 'records'] as const,
  storageSummary: ['storage', 'summary'] as const,
  tasks: (params?: Record<string, unknown>) => ['tasks', params ?? {}] as const,
  dataTransferExport: ['data-transfer', 'export'] as const,
  dataTransferImport: ['data-transfer', 'import'] as const,
  dataTransferExportEstimate: ['data-transfer', 'export', 'estimate'] as const,
  agents: ['agents'] as const,
  projectEnvs: (view: string) => ['project-envs', view] as const,
  projectEnv: (id: string) => ['project-envs', 'detail', id] as const,
  projectEnvVerification: (id: string) =>
    ['project-envs', 'detail', id, 'verification'] as const,
  projectEnvMaterials: (id: string) =>
    ['project-envs', 'detail', id, 'materials'] as const,
  projectEnvCreation: (id: string) =>
    ['project-envs', 'detail', id, 'creation'] as const,
  essayMarksLibrary: (viewId: string) =>
    ['ruankao-essay-marks', 'library', viewId] as const,
  essayMarkStatus: (sourceId: string) =>
    ['ruankao-essay-marks', 'status', sourceId] as const,
  desktopUpdateCheck: ['desktop-updates', 'check'] as const,
  desktopUpdateDownload: ['desktop-updates', 'download'] as const,
}
