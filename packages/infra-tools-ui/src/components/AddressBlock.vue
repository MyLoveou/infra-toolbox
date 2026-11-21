<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Tool } from '../types'

const props = defineProps<{ tool: Tool; busy: boolean }>()
const emit = defineEmits<{ open: [] }>()

const copied = ref(false)

const endpoint = computed(() => props.tool.endpoint)
const hasUrl = computed(() => endpoint.value.kind === 'web' && endpoint.value.url.length > 0)
const ready = computed(() => hasUrl.value && endpoint.value.ready)

const statusText = computed(() => {
  if (!hasUrl.value) {
    return props.tool.kind === 'desktop-gui' ? '桌面应用，没有 Web 地址' : '该工具没有 Web 地址'
  }
  return ready.value ? '已就绪' : '未就绪'
})

async function copy(): Promise<void> {
  if (!hasUrl.value) return
  await navigator.clipboard.writeText(endpoint.value.url)
  copied.value = true
  window.setTimeout(() => (copied.value = false), 1200)
}
</script>

<template>
  <div class="address" :class="{ ready }">
    <div class="head">
      <span class="dot" :class="{ on: ready }" />
      <span class="label">访问地址</span>
      <span class="state">{{ statusText }}</span>
    </div>

    <div class="body">
      <code class="url" :class="{ dim: !ready }">{{ hasUrl ? endpoint.url : '—' }}</code>
      <div class="actions">
        <button class="btn ghost" :disabled="!hasUrl" @click="copy">
          {{ copied ? '已复制' : '复制' }}
        </button>
        <button class="btn primary" :disabled="!ready || busy" @click="emit('open')">打开</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.address {
  display: flex;
  flex-direction: column;
  gap: var(--s2);
  padding: var(--s3) var(--s4);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-2);
}
.address.ready { border-color: var(--line-accent); background: var(--surface-3); }

.head { display: flex; align-items: center; gap: var(--s2); }
.label { font-size: var(--fs-12); color: var(--text-muted); }
.state { font-size: var(--fs-11); color: var(--text-dim); }
.address.ready .state { color: var(--success); }

.body { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); }
.url {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-strong);
  font-size: var(--fs-13);
  user-select: text;
}
.url.dim { color: var(--text-dim); }
.actions { display: flex; gap: var(--s2); flex-shrink: 0; }
</style>
