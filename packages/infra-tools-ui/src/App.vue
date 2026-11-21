<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api, ApiError } from './api'
import { subscribeEvents } from './lib/events'
import type { ServerEvent } from './lib/events'
import type { Snapshot, Tool } from './types'
import TitleBar from './components/TitleBar.vue'
import ToolListItem from './components/ToolListItem.vue'
import ToolDetail from './components/ToolDetail.vue'

const snapshot = ref<Snapshot | null>(null)
const selectedId = ref('')
const connected = ref(false)
const error = ref('')
const toast = ref('')
const busy = ref<Record<string, boolean>>({})
const progress = ref<Record<string, { done: number; total: number; stage: string }>>({})

let timer: number | undefined
let toastTimer: number | undefined
let unsubscribe: (() => void) | undefined

const tools = computed(() => snapshot.value?.tools ?? [])
const selected = computed(() => tools.value.find((tool) => tool.id === selectedId.value) ?? null)
const listEl = ref<HTMLElement | null>(null)

function move(delta: number): void {
  if (!tools.value.length) return
  const current = tools.value.findIndex((tool) => tool.id === selectedId.value)
  const index = Math.min(tools.value.length - 1, Math.max(0, (current < 0 ? 0 : current) + delta))
  selectedId.value = tools.value[index].id
}
const summary = computed(() =>
  snapshot.value
    ? `${tools.value.length} 个工具 · ${snapshot.value.summary.errors} error`
    : '连接中…',
)

async function refresh(): Promise<void> {  try {
    snapshot.value = await api.tools()
    connected.value = true
    error.value = ''
    if (!selectedId.value && tools.value.length) selectedId.value = tools.value[0].id
  } catch (err) {
    connected.value = false
    error.value = err instanceof Error ? err.message : String(err)
  }
}

function notify(message: string): void {
  toast.value = message
  if (toastTimer) window.clearTimeout(toastTimer)
  toastTimer = window.setTimeout(() => (toast.value = ''), 2400)
}

async function act(tool: Tool, action: 'install' | 'start' | 'stop'): Promise<void> {
  busy.value = { ...busy.value, [tool.id]: true }
  try {
    if (action === 'install') await api.install(tool.id)
    if (action === 'start') await api.start(tool.id)
    if (action === 'stop') await api.stop(tool.id)
  } catch (err) {
    const message = err instanceof ApiError ? `${err.code}: ${err.message}` : String(err)
    notify(`${tool.id} · ${action} 失败 —— ${message}`)
  } finally {
    busy.value = { ...busy.value, [tool.id]: false }
    await refresh()
  }
}

async function open(tool: Tool): Promise<void> {
  try {
    await api.open(tool.id)
  } catch (err) {
    const message = err instanceof ApiError ? err.message : String(err)
    notify(`打开失败 —— ${message}`)
  }
}

async function reveal(tool: Tool): Promise<void> {
  try {
    await api.reveal(tool.id)
  } catch (err) {
    const message = err instanceof ApiError ? err.message : String(err)
    notify(`打开目录失败 —— ${message}`)
  }
}

function handleEvent(event: ServerEvent): void {
  const tool = event.tool ?? ''
  if (event.type === 'install_progress') {
    progress.value = {
      ...progress.value,
      [tool]: { done: event.done ?? 0, total: event.total ?? 0, stage: event.stage ?? '' },
    }
    return
  }
  if (event.type === 'install_done') {
    const next = { ...progress.value }
    delete next[tool]
    progress.value = next
    notify(`${tool} 安装完成`)
    refresh()
    return
  }
  if (event.type === 'install_failed') {
    const next = { ...progress.value }
    delete next[tool]
    progress.value = next
    notify(`${tool} 安装失败 —— ${event.message ?? ''}`)
    return
  }
  if (event.type === 'opened') {
    notify(`${tool} 已打开 ${event.url ?? ''}`)
    return
  }
  if (event.type === 'health_timeout') {
    notify(`${tool} 已启动，但服务未就绪`)
    return
  }
  if (event.type === 'started') refresh()
}

onMounted(() => {
  refresh()
  timer = window.setInterval(refresh, 2000)
  unsubscribe = subscribeEvents(handleEvent)
  window.setTimeout(() => listEl.value?.focus(), 300)
})

onUnmounted(() => {
  if (timer) window.clearInterval(timer)
  if (toastTimer) window.clearTimeout(toastTimer)
  unsubscribe?.()
})
</script>

<template>
  <div class="app">
    <TitleBar :connected="connected" :platform="snapshot?.platform ?? ''" :summary="summary" />

    <div class="shell">
      <aside
        ref="listEl"
        class="list"
        tabindex="0"
        @keydown.down.prevent="move(1)"
        @keydown.up.prevent="move(-1)"
      >
        <ToolListItem
          v-for="tool in tools"
          :key="tool.id"
          :tool="tool"
          :active="tool.id === selectedId"
          @select="selectedId = tool.id"
        />
        <p v-if="!tools.length && snapshot" class="empty">清单里还没有工具</p>
      </aside>

      <main class="detail">
        <ToolDetail
          v-if="selected"
          :tool="selected"
          :busy="busy[selected.id] === true"
          :progress="progress[selected.id] ?? null"
          @install="act(selected, 'install')"
          @start="act(selected, 'start')"
          @stop="act(selected, 'stop')"
          @open="open(selected)"
          @reveal="reveal(selected)"
        />
        <div v-else-if="error" class="empty">
          后端未连接
          <div class="hint mono">{{ error }}</div>
        </div>
        <div v-else class="empty">选择一个工具</div>
      </main>
    </div>

    <footer class="footbar">
      <span>{{ snapshot?.manifest ?? '' }}</span>
      <span>{{ toast || '只在回环地址上通信' }}</span>
    </footer>
  </div>
</template>

<style scoped>
.hint { margin-top: var(--s2); color: var(--text-dim); font-size: var(--fs-11); }
</style>
