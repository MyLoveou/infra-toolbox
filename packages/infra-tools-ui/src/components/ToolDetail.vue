<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { Tool } from '../types'
import AddressBlock from './AddressBlock.vue'
import LogPanel from './LogPanel.vue'

const props = defineProps<{
  tool: Tool
  busy: boolean
  progress: { done: number; total: number; stage: string } | null
}>()
const emit = defineEmits<{
  install: []
  start: []
  stop: []
  open: []
  reveal: []
}>()

const tab = ref<'overview' | 'log'>('overview')

watch(
  () => props.tool.id,
  () => {
    tab.value = 'overview'
  },
)

const running = computed(() => props.tool.run.running)
const isWeb = computed(() => props.tool.kind === 'web-ui')
const canInstall = computed(() => props.tool.status === 'active' && !props.tool.installed && !props.busy)
const canStart = computed(() => props.tool.installed && !running.value && !props.busy)
const canStop = computed(() => running.value)

const artifactLabel = computed(() => {
  const artifact = props.tool.artifact
  if (!artifact) return '当前平台无产物'
  return `${artifact.archive} · ${(artifact.size / 1024 / 1024).toFixed(1)} MB · ${artifact.platform}`
})

const uptime = computed(() => {
  const seconds = props.tool.run.uptime_seconds ?? 0
  if (seconds < 60) return `${seconds} 秒`
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟`
  return `${Math.floor(seconds / 3600)} 小时`
})

const percent = computed(() => {
  const item = props.progress
  if (!item || !item.total) return 0
  return Math.min(100, Math.round((item.done / item.total) * 100))
})

const progressLabel = computed(() => {
  const item = props.progress
  if (!item) return ''
  if (item.stage === 'download' && item.total) {
    return `下载 ${(item.done / 1024 / 1024).toFixed(1)} / ${(item.total / 1024 / 1024).toFixed(1)} MB`
  }
  return item.stage || '处理中…'
})
</script>

<template>
  <div class="detail">
    <header class="head">
      <div class="ident">
        <h1>{{ tool.title }}</h1>
        <p class="meta mono">{{ tool.id }} · v{{ tool.version || '—' }}</p>
      </div>

      <div class="badges">
        <span class="badge">{{ tool.kind }}</span>
        <span class="badge" :class="tool.status === 'active' ? 'ok' : 'warn'">{{ tool.status }}</span>
        <span class="badge" :class="tool.installed ? 'ok' : 'warn'">
          {{ tool.installed ? 'installed' : 'not installed' }}
        </span>
        <span class="badge" :class="tool.run.running ? 'ok' : ''">
          {{ tool.run.running ? 'running' : 'stopped' }}
        </span>
      </div>

      <div class="actions">
        <button class="btn primary" :disabled="!canInstall" @click="emit('install')">
          {{ busy ? '处理中…' : '安装' }}
        </button>
        <button class="btn" :disabled="!canStart" @click="emit('start')">启动</button>
        <button class="btn danger" :disabled="!canStop" @click="emit('stop')">停止</button>
        <button class="btn ghost" :disabled="!tool.installed" @click="emit('reveal')">打开目录</button>
      </div>
    </header>

    <div v-if="progress" class="progress">
      <div class="track">
        <div class="fill" :style="{ width: percent + '%' }" />
      </div>
      <span class="label mono">{{ progressLabel }}</span>
    </div>

    <nav class="tabs">
      <button class="tab" :class="{ active: tab === 'overview' }" @click="tab = 'overview'">概览</button>
      <button class="tab" :class="{ active: tab === 'log' }" @click="tab = 'log'">日志</button>
      <span class="spacer" />
      <span v-if="running" class="running mono">
        {{ isWeb ? '托管中' : `pid ${tool.run.pid} · ${uptime}` }}
      </span>
    </nav>

    <div class="content">
      <div v-show="tab === 'overview'" class="overview">
        <AddressBlock :tool="tool" :busy="busy" @open="emit('open')" />

        <div class="columns">
          <section class="panel">
            <h2>运行与产物</h2>
            <dl>
              <dt>产物</dt>
              <dd class="mono">{{ artifactLabel }}</dd>
              <dt>校验和</dt>
              <dd class="mono dim">
                {{ tool.artifact?.sha256 ? tool.artifact.sha256.slice(0, 16) + '…' : '未固定' }}
              </dd>
              <dt>安装目录</dt>
              <dd class="mono dim">{{ tool.install_dir }}</dd>
              <dt>可执行文件</dt>
              <dd class="mono dim">{{ tool.executable || '—' }}</dd>
              <dt>进程</dt>
              <dd>
                <template v-if="isWeb && running">托管中 · {{ tool.endpoint.url }}</template>
                <template v-else-if="isWeb">未托管</template>
                <template v-else-if="tool.run.running">运行中 · pid {{ tool.run.pid }}</template>
                <template v-else>未运行</template>
              </dd>
            </dl>
          </section>

          <aside class="panel">
            <h2>能力与许可</h2>
            <dl>
              <dt>提供</dt>
              <dd class="mono">{{ tool.provides.join(', ') || '—' }}</dd>
              <dt>消费</dt>
              <dd class="mono">{{ tool.consumed_by.join(', ') || '—' }}</dd>
              <dt>许可</dt>
              <dd>{{ tool.license }}</dd>
              <dt>分发</dt>
              <dd :class="tool.redistribute ? '' : 'warn'">
                {{ tool.redistribute ? '允许随项目分发' : '不随项目分发' }}
              </dd>
            </dl>
            <p v-if="tool.notes" class="notes">{{ tool.notes }}</p>
            <a v-if="tool.homepage" class="home" :href="tool.homepage" target="_blank" rel="noopener">
              {{ tool.homepage }}
            </a>
          </aside>
        </div>
      </div>

      <div v-show="tab === 'log'" class="logwrap">
        <LogPanel :tool="tool" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.detail { display: flex; flex-direction: column; min-height: 0; height: 100%; }

.head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--s2) var(--s4);
  padding: var(--s4) var(--s5);
  border-bottom: 1px solid var(--line-weak);
}
.ident { flex: 1 1 220px; min-width: 0; }
.ident h1 { margin: 0; font-size: var(--fs-20); font-weight: 600; color: var(--text-strong); }
.meta { margin: 2px 0 0; color: var(--text-dim); }

.badges { display: flex; gap: var(--s1); flex-wrap: wrap; justify-content: flex-end; }
.actions { display: flex; gap: var(--s2); margin-left: auto; }

.progress {
  display: flex;
  align-items: center;
  gap: var(--s3);
  padding: var(--s2) var(--s5);
  border-bottom: 1px solid var(--line-weak);
}
.track { flex: 1; height: 4px; border-radius: 999px; background: var(--surface-3); overflow: hidden; }
.fill { height: 100%; background: var(--info); transition: width 0.2s linear; }
.label { color: var(--text-muted); font-size: var(--fs-11); white-space: nowrap; }

.tabs {
  display: flex;
  align-items: center;
  gap: var(--s1);
  height: 44px;
  padding: 0 var(--s5);
  border-bottom: 1px solid var(--line-weak);
}
.tab {
  height: 28px;
  padding: 0 var(--s3);
  border: 1px solid transparent;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--text-muted);
  cursor: pointer;
  font-size: var(--fs-12);
}
.tab:hover { color: var(--text); background: var(--surface-2); }
.tab.active { color: var(--text-strong); background: var(--surface-3); border-color: var(--line); }
.spacer { flex: 1; }
.running { color: var(--success); font-size: var(--fs-11); }

.content { flex: 1; min-height: 0; display: flex; flex-direction: column; }
.overview { display: flex; flex-direction: column; gap: var(--s4); padding: var(--s4) var(--s5); overflow: auto; }

.columns {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: var(--s4);
}

.panel {
  padding: var(--s4);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-2);
}
.panel h2 {
  margin: 0 0 var(--s3);
  font-size: var(--fs-11);
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--text-muted);
}
dl { display: grid; grid-template-columns: 76px minmax(0, 1fr); gap: var(--s1) var(--s3); margin: 0; }
dt { color: var(--text-dim); font-size: var(--fs-12); }
dd { margin: 0; overflow-wrap: anywhere; font-size: var(--fs-12); }
.dim { color: var(--text-dim); }
.warn { color: var(--warning); }

.notes {
  margin: var(--s3) 0 0;
  padding-top: var(--s3);
  border-top: 1px solid var(--line-weak);
  color: var(--text-muted);
  font-size: var(--fs-12);
  line-height: 1.7;
}
.home { display: inline-block; margin-top: var(--s2); color: var(--info); font-size: var(--fs-12); text-decoration: none; }
.home:hover { text-decoration: underline; }

.logwrap { flex: 1; min-height: 0; }

@media (max-width: 1040px) {
  .columns { grid-template-columns: minmax(0, 1fr); }
}
</style>
