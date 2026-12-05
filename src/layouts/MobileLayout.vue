<template>
  <div class="mobile-layout" :data-rf-profile="rfProfile">
    <header class="mobile-layout__bar">
      <button
        v-if="showBack"
        type="button"
        class="mobile-layout__back"
        @click="goBack"
      >‹ 返回</button>
      <span v-else class="mobile-layout__brand">{{ title }}</span>

      <div class="mobile-layout__right">
        <button
          v-if="outboxCount > 0"
          type="button"
          class="mobile-layout__outbox"
          @click="outboxOpen = true"
        >待处理 {{ outboxCount }}</button>
        <span class="mobile-layout__user">
          <i class="mobile-layout__dot" :class="{ 'is-off': !online }" />
          {{ userName || '未登录' }}
        </span>
      </div>
    </header>

    <main class="mobile-layout__main">
      <slot />
    </main>

    <OutboxSheet
      v-if="outboxOpen"
      @close="onOutboxClose"
      @changed="refreshOutbox"
      @refresh-task="onRefreshTask"
    />
  </div>
</template>

<script setup>
/**
 * MobileLayout - RF 手持全屏外壳：状态条 + 内容 + 底部安全区。
 * 不建侧栏/多标签；在线点只作提示（提交是否成功以请求结果为准）。
 * 挂载期间启动离线队列单例重放器，卸载即停止。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/authStore'
import { useMobileTaskStore } from '@/stores/mobileTaskStore'
import { useOnlineStatus } from '@/composables/useOnlineStatus'
import { useRfTerminalProfile } from '@/composables/useRfTerminalProfile'
import { getOfflineQueue } from '@/services/platform/offlineQueue'
import OutboxSheet from '@/components/mobile/OutboxSheet.vue'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const taskStore = useMobileTaskStore()
const queue = getOfflineQueue()

// Profile 判定：本地覆盖 > 详情下发的 capabilities.ui_profile > 屏宽。
const { profile: rfProfile } = useRfTerminalProfile({
  capabilities: () => taskStore.capabilities
})

const { online } = useOnlineStatus({ queue })
const outboxOpen = ref(false)
const outboxCount = ref(0)

const userName = computed(() => authStore.userDisplayName || '')
const title = computed(() => route.meta?.title || '现场作业')
const showBack = computed(() => route.path !== '/m')

async function refreshOutbox() {
  try {
    const summary = await queue.summary()
    outboxCount.value = summary.pending + summary.failed + summary.conflict
  } catch {
    outboxCount.value = 0
  }
}

function onOutboxClose() {
  outboxOpen.value = false
  refreshOutbox()
}

/** 冲突条目「刷新任务」：关闭弹层并跳到该任务执行页重拉服务端最新状态。 */
function onRefreshTask(taskId) {
  outboxOpen.value = false
  refreshOutbox()
  if (!taskId) return
  router.push(`/m/task/${encodeURIComponent(taskId)}`)
}

function goBack() {
  if (window.history.length > 1) router.back()
  else router.push('/m')
}

onMounted(() => {
  queue.start()
  refreshOutbox()
})

onUnmounted(() => {
  queue.stop()
})
</script>

<style scoped>
.mobile-layout {
  --rf-font-size: 16px;
  --rf-confirm-height: 20vh;
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  background: #f5f6f8;
  font-size: var(--rf-font-size);
}

.mobile-layout[data-rf-profile='tablet'] {
  --rf-font-size: 18px;
  --rf-confirm-height: 16vh;
}

.mobile-layout[data-rf-profile='desktop'] {
  --rf-font-size: 20px;
  --rf-confirm-height: 12vh;
}

.mobile-layout__bar {
  position: sticky;
  top: 0;
  z-index: 30;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 48px;
  padding: 8px 14px;
  background: #1f2d3d;
  color: #fff;
  font-size: 15px;
}

.mobile-layout__back {
  min-height: 40px;
  padding: 0 8px;
  border: none;
  background: transparent;
  color: #fff;
  font-size: 16px;
}

.mobile-layout__brand { font-weight: 600; }

.mobile-layout__right {
  display: flex;
  align-items: center;
  gap: 10px;
}

.mobile-layout__outbox {
  min-height: 32px;
  padding: 0 10px;
  border-radius: 16px;
  border: 1px solid rgba(255, 255, 255, 0.45);
  background: transparent;
  color: #fff;
  font-size: 12px;
}

.mobile-layout__user {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  opacity: 0.9;
}

.mobile-layout__dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #67c23a;
}

.mobile-layout__dot.is-off { background: #f56c6c; }

.mobile-layout__main {
  flex: 1;
  padding: 12px 12px calc(12px + env(safe-area-inset-bottom));
}
</style>
