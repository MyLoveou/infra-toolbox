import type { LogChunk, Snapshot } from './types'

interface RuntimeConfig {
  base: string
  events?: string
  token: string
}

declare global {
  interface Window {
    __INFRA__?: RuntimeConfig
  }
}

function runtime(): RuntimeConfig {
  if (window.__INFRA__) return window.__INFRA__
  return {
    base: import.meta.env.VITE_API_BASE ?? 'http://127.0.0.1:8787',
    token: import.meta.env.VITE_API_TOKEN ?? '',
  }
}

export class ApiError extends Error {
  code: string
  status: number

  constructor(message: string, code: string, status: number) {
    super(message)
    this.code = code
    this.status = status
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const { base, token } = runtime()
  const response = await fetch(`${base}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
      ...(init.headers ?? {}),
    },
  })
  if (!response.ok) {
    let code = 'http_error'
    let message = `HTTP ${response.status}`
    try {
      const body = await response.json()
      code = body?.error?.code ?? code
      message = body?.error?.message ?? message
    } catch {
      /* response had no JSON body */
    }
    throw new ApiError(message, code, response.status)
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

export const api = {
  tools: () => request<Snapshot>('/api/tools'),
  install: (id: string) => request<{ tool: string }>(`/api/tools/${id}/install`, { method: 'POST' }),
  start: (id: string) => request<{ pid: number }>(`/api/tools/${id}/start`, { method: 'POST' }),
  stop: (id: string) => request<{ stopped: boolean }>(`/api/tools/${id}/stop`, { method: 'POST' }),
  open: (id: string) => request<{ opened: boolean; url: string }>(`/api/tools/${id}/open`, {
    method: 'POST',
  }),
  reveal: (id: string) =>
    request<{ revealed: boolean; path: string }>(`/api/tools/${id}/reveal`, { method: 'POST' }),
  logs: (id: string, offset: number) =>
    request<LogChunk>(`/api/tools/${id}/logs?offset=${offset}`),
  clearLogs: (id: string) =>
    request<{ cleared: boolean }>(`/api/tools/${id}/logs/clear`, { method: 'POST' }),
}

export function apiBase(): string {
  return runtime().base
}

export function apiAuth(): RuntimeConfig {
  return runtime()
}
