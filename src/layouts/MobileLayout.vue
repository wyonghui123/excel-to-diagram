<template>
  <div class="mobile-layout">
    <header class="mobile-layout__bar">
      <button
        v-if="showBack"
        type="button"
        class="mobile-layout__back"
        @click="goBack"
      >‹ 返回</button>
      <span v-else class="mobile-layout__brand">{{ title }}</span>

      <span class="mobile-layout__user">
        <i class="mobile-layout__dot" :class="{ 'is-off': !online }" />
        {{ userName || '未登录' }}
      </span>
    </header>

    <main class="mobile-layout__main">
      <slot />
    </main>
  </div>
</template>

<script setup>
/**
 * MobileLayout - RF 手持全屏外壳：状态条 + 内容 + 底部安全区。
 * 不做侧栏/多标签；在线点取浏览器网络状态（提交仍以请求结果为准）。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/authStore'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()

const online = ref(typeof navigator === 'undefined' ? true : navigator.onLine)

const userName = computed(() => authStore.userDisplayName || '')
const title = computed(() => route.meta?.title || '现场作业')
const showBack = computed(() => route.path !== '/m')

function syncOnline() {
  online.value = navigator.onLine
}

function goBack() {
  if (window.history.length > 1) router.back()
  else router.push('/m')
}

onMounted(() => {
  window.addEventListener('online', syncOnline)
  window.addEventListener('offline', syncOnline)
})

onUnmounted(() => {
  window.removeEventListener('online', syncOnline)
  window.removeEventListener('offline', syncOnline)
})
</script>

<style scoped>
.mobile-layout {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  background: #f5f6f8;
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
