import { apiAuth } from '../api'

export interface ServerEvent {
  type: string
  tool?: string
  stage?: string
  done?: number
  total?: number
  message?: string
  url?: string
  pid?: number
  install_dir?: string
}

/**
 * 订阅服务端的 SSE 事件流。
 *
 * 用 fetch + ReadableStream 而不是 EventSource：EventSource 不能带 Authorization 头，
 * 而我们的服务要求每个请求都带 token。
 */
export function subscribeEvents(onEvent: (event: ServerEvent) => void): () => void {
  const controller = new AbortController()
  const { base, events, token } = apiAuth()
  const stream = events ?? `${base}/api/events`

  const run = async (): Promise<void> => {
    const response = await fetch(stream, {
      headers: { Authorization: `Bearer ${token}` },
      signal: controller.signal,
    })
    if (!response.ok || !response.body) return

    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''

    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const chunks = buffer.split('\n\n')
      buffer = chunks.pop() ?? ''
      for (const chunk of chunks) {
        const line = chunk.split('\n').find((item) => item.startsWith('data:'))
        if (!line) continue
        try {
          onEvent(JSON.parse(line.slice(5).trim()) as ServerEvent)
        } catch {
          /* ignore malformed frame */
        }
      }
    }
  }

  run().catch(() => undefined)
  return () => controller.abort()
}
