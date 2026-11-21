<script setup lang="ts">
import { computed } from 'vue'
import type { Tool } from '../types'

const props = defineProps<{ tool: Tool; active: boolean }>()
defineEmits<{ select: [] }>()

const accent = computed(() => {
  if (props.tool.run.running) return 'running'
  if (props.tool.installed) return 'ready'
  return 'idle'
})

const stateText = computed(() => {
  if (props.tool.run.running) return props.tool.kind === 'web-ui' ? '托管中' : '运行中'
  if (props.tool.installed) return '已安装'
  return props.tool.status === 'planned' ? '计划中' : '未安装'
})
</script>

<template>
  <button class="item" :class="[accent, { active }]" @click="$emit('select')">
    <span class="bar" />
    <span class="text">
      <span class="title">{{ tool.title }}</span>
      <span class="meta">v{{ tool.version || '—' }} · {{ stateText }}</span>
    </span>
    <span v-if="tool.endpoint.ready" class="dot on" />
    <span v-else-if="tool.status === 'planned'" class="badge warn">planned</span>
  </button>
</template>

<style scoped>
.item {
  position: relative;
  display: grid;
  grid-template-columns: 3px minmax(0, 1fr) auto;
  align-items: center;
  gap: var(--s3);
  height: 56px;
  padding: 0 var(--s3) 0 0;
  border: 1px solid transparent;
  border-radius: var(--r-md);
  background: transparent;
  color: var(--text);
  text-align: left;
  cursor: pointer;
}
.item:hover { background: var(--surface-2); }
.item.active { background: var(--surface-4); border-color: var(--line); }

.bar { align-self: stretch; width: 3px; border-radius: 999px; background: transparent; }
.item.ready .bar { background: var(--line-accent); }
.item.running .bar { background: var(--success); }

.text { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.title { font-size: var(--fs-13); font-weight: 600; color: var(--text-strong); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.meta { font-size: var(--fs-11); color: var(--text-dim); font-family: var(--mono); }

.item.idle .title { color: var(--text); }
</style>
