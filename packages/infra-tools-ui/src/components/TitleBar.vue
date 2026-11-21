<script setup lang="ts">
import { ref } from 'vue'
import { windowControls } from '../lib/window'

defineProps<{ connected: boolean; platform: string; summary: string }>()

const maximized = ref(false)

async function toggleMaximize(): Promise<void> {
  await windowControls.toggleMaximize()
  maximized.value = await windowControls.isMaximized()
}
</script>

<template>
  <header class="titlebar" data-tauri-drag-region @dblclick="toggleMaximize">
    <div class="brand" data-tauri-drag-region>
      <span class="mark">i</span>
      <span class="name">infra launcher</span>
    </div>

    <div class="drag" data-tauri-drag-region />

    <div class="status" data-tauri-drag-region>
      <span class="chip">
        <span class="dot" :class="connected ? 'on' : 'off'" />
        {{ connected ? '已连接' : '断开' }}
      </span>
      <span class="chip">{{ platform || '—' }}</span>
      <span class="chip">{{ summary }}</span>
    </div>

    <div class="controls">
      <button class="ctl" title="最小化" @click="windowControls.minimize()">
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
          <path d="M2 6h8" stroke="currentColor" stroke-width="1.2" />
        </svg>
      </button>
      <button class="ctl" :title="maximized ? '还原' : '最大化'" @click="toggleMaximize">
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
          <rect x="2.4" y="2.4" width="7.2" height="7.2" rx="1" fill="none" stroke="currentColor" stroke-width="1.2" />
        </svg>
      </button>
      <button class="ctl close" title="关闭" @click="windowControls.close()">
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
          <path d="M3 3l6 6M9 3l-6 6" stroke="currentColor" stroke-width="1.2" />
        </svg>
      </button>
    </div>
  </header>
</template>

<style scoped>
.titlebar {
  display: flex;
  align-items: center;
  gap: var(--s3);
  padding: 0 var(--s1) 0 var(--s4);
  background: var(--surface-1);
  border-bottom: 1px solid var(--line-weak);
}

.brand { display: flex; align-items: center; gap: var(--s2); }
.mark {
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border-radius: var(--r-sm);
  background: var(--surface-3);
  color: var(--info);
  font-family: var(--mono);
  font-weight: 700;
}
.name { font-size: var(--fs-13); font-weight: 600; color: var(--text-strong); letter-spacing: 0.01em; }

.drag { flex: 1; height: 100%; }

.status { display: flex; align-items: center; gap: var(--s2); min-width: 0; overflow: hidden; }
.chip {
  display: inline-flex;
  align-items: center;
  gap: var(--s1);
  height: 22px;
  padding: 0 var(--s2);
  border-radius: 999px;
  background: var(--surface-2);
  color: var(--text-muted);
  font-size: var(--fs-11);
  white-space: nowrap;
}

@media (max-width: 1180px) {
  .status .chip:nth-child(3) { display: none; }
}
@media (max-width: 1020px) {
  .status .chip:nth-child(2) { display: none; }
}

.controls { display: flex; align-items: center; }
.ctl {
  display: grid;
  place-items: center;
  width: 44px;
  height: 32px;
  border: 0;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--text-muted);
  cursor: pointer;
}
.ctl:hover { background: var(--surface-3); color: var(--text); }
.ctl.close:hover { background: var(--danger); color: var(--text-strong); }
</style>
