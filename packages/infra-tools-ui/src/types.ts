export interface Artifact {
  platform: string
  url: string
  archive: string
  size: number
  sha256: string
  exe: string
}

export interface Service {
  port: number | null
  health: string
  api_base: string
  requires_api_key: boolean
  ui_url: string
}

export interface RunState {
  tool: string
  running: boolean
  pid: number | null
  started_at: string | null
  uptime_seconds: number | null
  log_path: string | null
  port: number | null
}

export interface Endpoint {
  url: string
  ready: boolean
  kind: 'web' | 'none'
}

export interface Tool {
  id: string
  title: string
  kind: string
  status: string
  version: string
  license: string
  redistribute: boolean
  homepage: string
  provides: string[]
  consumed_by: string[]
  notes: string
  service: Service
  launch: { window_title: string }
  artifact: Artifact | null
  installed: boolean
  install_dir: string
  executable: string | null
  service_running: boolean | null
  endpoint: Endpoint
  log_path: string
  run: RunState
}

export interface Snapshot {
  schema_version: string
  platform: string
  manifest: string
  tools_root: string
  tools: Tool[]
  summary: { errors: number; warnings: number }
}

export interface LogChunk {
  tool: string
  lines: string[]
  next_offset: number
}
