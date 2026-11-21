<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { api } from '../api'
import type { Tool } from '../types'

const props = defineProps<{ tool: Tool }>()

const lines = ref<string[]>([])
const offset = ref(0)
const query = ref('')
const follow = ref(true)
const error = ref('')
const view = ref<HTMLElement | null>(null)

const MAX_LINES = 4000
let timer: number | undefined

const visible = computed(() => {
  const keyword = query.value.trim().toLowerCase()
  if (!keyword) return lines.value
  return lines.value.filter((line) => line.toLowerCase().includes(keyword))
})

async function pull(): Promise<void> {
  try {
    const chunk = await api.logs(props.tool.id, offset.value)
    if (chunk.next_offset < offset.value) lines.value = []
    if (chunk.lines.length) {
      lines.value.push(...chunk.lines)
      if (lines.value.length > MAX_LINES) lines.value.splice(0, lines.value.length - MAX_LINES)
    }
    offset.value = chunk.next_offset
    error.value = ''
    if (follow.value) await nextTick(scrollToEnd)
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  }
}

function scrollToEnd(): void {
  const element = view.value
  if (element) element.scrollTop = element.scrollHeight
}

async function clear(): Promise<void> {
  try {
    await api.clearLogs(props.tool.id)
    lines.value = []
    offset.value = 0
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  }
}

async function copy(): Promise<void> {
  await navigator.clipboard.writeText(lines.value.join('\n'))
}

function reset(): void {
  lines.value = []
  offset.value = 0
  pull()
}

watch(() => props.tool.id, reset)

onMounted(() => {
  pull()
  timer = window.setInterval(pull, 800)
})

onUnmounted(() => {
  if (timer) window.clearInterval(timer)
})
</script>

<template>
  <section class="logpanel">
    <div class="bar">
      <input v-model="query" class="filter" placeholder="过滤关键字…" />
      <label class="toggle"><input v-model="follow" type="checkbox" />跟随</label>
      <span class="spacer" />
      <span class="path mono">{{ tool.log_path }}</span>
      <button class="btn ghost" @click="copy">复制</button>
      <button class="btn danger" @click="clear">清空</button>
    </div>

    <div v-if="error" class="err">{{ error }}</div>

    <pre ref="view" class="lines"><template v-for="(line, index) in visible" :key="index">{{ line }}
</template><span v-if="!visible.length" class="dim">（暂无输出）</span></pre>

    <div class="foot mono">{{ visible.length }} / {{ lines.length }} 行 · offset {{ offset }}</div>
  </section>
</template>

<style scoped>
.logpanel { display: flex; flex-direction: column; min-height: 0; height: 100%; }

.bar {
  display: flex;
  align-items: center;
  gap: var(--s2);
  padding: var(--s2) var(--s4);
  border-bottom: 1px solid var(--line-weak);
}
.filter {
  width: 200px;
  height: 28px;
  padding: 0 var(--s2);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-2);
  color: var(--text);
  font: inherit;
  font-size: var(--fs-12);
}
.filter:focus { outline: none; border-color: var(--line-strong); box-shadow: var(--focus-ring); }
.filter::placeholder { color: var(--text-dim); }
.toggle { display: flex; align-items: center; gap: var(--s1); font-size: var(--fs-12); color: var(--text-muted); }
.spacer { flex: 1; }
.path { color: var(--text-dim); font-size: var(--fs-11); max-width: 320px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.err {
  margin: var(--s2) var(--s4) 0;
  padding: var(--s2) var(--s3);
  border-radius: var(--r-sm);
  background: var(--danger-bg);
  color: var(--danger);
  font-size: var(--fs-12);
}

.lines {
  flex: 1;
  margin: 0;
  padding: var(--s2) var(--s4) var(--s4);
  overflow: auto;
  font-family: var(--mono);
  font-size: var(--fs-12);
  line-height: 1.55;
  color: var(--text);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  user-select: text;
}
.dim { color: var(--text-dim); }

.foot {
  padding: var(--s1) var(--s4);
  border-top: 1px solid var(--line-weak);
  color: var(--text-dim);
  font-size: var(--fs-11);
}
</style>
