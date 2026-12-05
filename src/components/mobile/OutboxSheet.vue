<template>
  <div class="outbox-mask" @click.self="$emit('close')">
    <div class="outbox-sheet">
      <header class="outbox-sheet__head">
        <h3>待重放操作</h3>
        <button type="button" class="outbox-sheet__close" @click="$emit('close')">×</button>
      </header>

      <p v-if="loading" class="outbox-sheet__hint">加载中…</p>
      <p v-else-if="!entries.length" class="outbox-sheet__hint">暂无待重放操作</p>
      <ul v-else class="outbox-sheet__list">
        <li v-for="item in entries" :key="item.opId" class="outbox-sheet__item">
          <div class="outbox-sheet__row">
            <b>{{ kindLabel(item.kind) }}</b>
            <span class="outbox-sheet__task">任务 {{ item.taskId }}</span>
            <span class="outbox-sheet__status" :class="`is-${item.status}`">
              {{ statusLabel(item.status) }}
            </span>
          </div>
          <p class="outbox-sheet__meta">
            {{ timeText(item.updatedAt) }} · 已重试 {{ item.attempts }} 次
            <template v-if="item.lastError"> · {{ item.lastError }}</template>
          </p>
          <div v-if="item.status === 'conflict'" class="outbox-sheet__actions">
            <button type="button" class="outbox-sheet__mini" @click="onRefreshTask(item)">
              刷新任务
            </button>
            <button type="button" class="outbox-sheet__mini is-danger" @click="onDiscard(item)">
              丢弃
            </button>
          </div>
        </li>
      </ul>

      <footer class="outbox-sheet__foot">
        <button
          type="button"
          class="outbox-sheet__danger"
          :disabled="busy || !entries.length"
          @click="onClear"
        >清空队列</button>
        <button
          type="button"
          class="outbox-sheet__primary"
          :disabled="busy || !entries.length"
          @click="onReplay"
        >{{ busy ? '重放中…' : '立即重放' }}</button>
      </footer>
    </div>
  </div>
</template>

<script setup>
/**
 * OutboxSheet - 离线队列查看/手动重放底部弹层。
 * 数据来自 offlineQueue 单例；重放原样复用 payload 内的 client_token。
 */
import { onMounted, ref } from 'vue'
import { getOfflineQueue } from '@/services/platform/offlineQueue'

const props = defineProps({
  queue: { type: Object, default: null }
})
const emit = defineEmits(['close', 'changed', 'refresh-task'])

const queue = props.queue || getOfflineQueue()
const entries = ref([])
const loading = ref(false)
const busy = ref(false)

function kindLabel(kind) {
  return kind === 'exception' ? '异常上报' : '确认过账'
}

function statusLabel(status) {
  if (status === 'failed') return '重放失败'
  if (status === 'conflict') return '冲突待处理'
  return '待重放'
}

function timeText(ts) {
  if (!Number.isFinite(ts)) return '—'
  try {
    return new Date(ts).toLocaleString('zh-CN', { hour12: false })
  } catch {
    return '—'
  }
}

async function refresh() {
  loading.value = true
  try {
    entries.value = await queue.list()
  } finally {
    loading.value = false
  }
}

async function onReplay() {
  busy.value = true
  try {
    await queue.replay({ force: true })
    await refresh()
    emit('changed')
  } finally {
    busy.value = false
  }
}

async function onDiscard(item) {
  busy.value = true
  try {
    await queue.remove(item.opId)
    await refresh()
    emit('changed')
  } finally {
    busy.value = false
  }
}

function onRefreshTask(item) {
  emit('refresh-task', item.taskId)
}

async function onClear() {
  const ask = globalThis.confirm
  if (typeof ask === 'function' && !ask('确认清空本地待重放操作？未过账的数据将丢失。')) return
  busy.value = true
  try {
    await queue.clearAll()
    await refresh()
    emit('changed')
  } finally {
    busy.value = false
  }
}

onMounted(refresh)
</script>

<style scoped>
.outbox-mask {
  position: fixed;
  inset: 0;
  z-index: 100;
  background: rgba(0, 0, 0, 0.45);
  display: flex;
  align-items: flex-end;
}

.outbox-sheet {
  width: 100%;
  max-height: 88vh;
  overflow-y: auto;
  background: #fff;
  border-radius: 16px 16px 0 0;
  padding: 16px 16px calc(16px + env(safe-area-inset-bottom));
}

.outbox-sheet__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.outbox-sheet__head h3 { margin: 0; font-size: 18px; }

.outbox-sheet__close {
  width: 44px;
  height: 44px;
  border: none;
  background: transparent;
  font-size: 26px;
  color: #909399;
}

.outbox-sheet__hint {
  margin: 28px 0;
  text-align: center;
  color: #909399;
  font-size: 15px;
}

.outbox-sheet__list {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
}

.outbox-sheet__item {
  padding: 12px 0;
  border-bottom: 1px solid #ebeef5;
}

.outbox-sheet__row {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 16px;
}

.outbox-sheet__task { color: #606266; font-size: 14px; }

.outbox-sheet__status {
  margin-left: auto;
  font-size: 13px;
  padding: 2px 8px;
  border-radius: 10px;
  background: #fdf6ec;
  color: #e6a23c;
}

.outbox-sheet__status.is-failed {
  background: #fef0f0;
  color: #f56c6c;
}

.outbox-sheet__status.is-conflict {
  background: #fdf6ec;
  color: #e6a23c;
}

.outbox-sheet__actions {
  display: flex;
  gap: 10px;
  margin-top: 8px;
}

.outbox-sheet__mini {
  min-height: 40px;
  padding: 0 16px;
  border-radius: 8px;
  border: 1px solid #dcdfe6;
  background: #fff;
  font-size: 14px;
  color: #303133;
}

.outbox-sheet__mini.is-danger {
  border-color: #fbc4c4;
  color: #f56c6c;
}

.outbox-sheet__meta {
  margin: 6px 0 0;
  font-size: 13px;
  color: #909399;
  word-break: break-all;
}

.outbox-sheet__foot {
  display: flex;
  gap: 12px;
  margin-top: 18px;
}

.outbox-sheet__danger,
.outbox-sheet__primary {
  flex: 1;
  min-height: 56px;
  border-radius: 10px;
  font-size: 17px;
  border: 1px solid #dcdfe6;
  background: #fff;
}

.outbox-sheet__primary {
  border: none;
  background: var(--el-color-primary, #409eff);
  color: #fff;
}

.outbox-sheet__danger:disabled,
.outbox-sheet__primary:disabled { opacity: 0.6; }
</style>