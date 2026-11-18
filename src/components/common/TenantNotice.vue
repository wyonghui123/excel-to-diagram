<template>
  <!-- 租户停用：全屏阻断提示，禁止切换绕过 -->
  <div v-if="blocked" class="tenant-blocked-mask">
    <div class="tenant-blocked-card">
      <el-icon class="tenant-blocked-card__icon"><WarningFilled /></el-icon>
      <h3 class="tenant-blocked-card__title">当前租户已停用</h3>
      <p class="tenant-blocked-card__desc">请联系平台管理员恢复该租户后再继续使用。</p>
    </div>
  </div>

  <!-- 顶部降级与版本提示横幅 -->
  <div v-if="showEnforceBanner || tenantStore.metaVersionStale" class="tenant-banners">
    <div v-if="showEnforceBanner" class="tenant-banner tenant-banner--warning">
      租户隔离未启用
    </div>
    <div v-if="tenantStore.metaVersionStale" class="tenant-banner tenant-banner--info">
      <span>系统元数据已更新，当前页面内容可能已过期，请刷新页面或等待升级完成。</span>
      <button type="button" class="tenant-banner__action" @click="reloadPage">刷新</button>
    </div>
  </div>
</template>

<script setup>
/**
 * TenantNotice - 租户错误态与降级提示（租户模型 P2 / T2.6）
 *
 * 挂载位置：App.vue 根级（覆盖登录页与所有业务页，只挂一次）。
 *
 * 职责：
 *   1. 同步 authStore.tenant → tenantStore.current（登出清空）
 *   2. 租户停用 → 全屏提示 + 联系管理员（由 axios/httpClient 拦截层置位）
 *   3. TENANT_ENFORCE_ENABLED=false（bootstrap 下发）→ 顶部黄色横幅
 *   4. 元数据版本不匹配 → 提示刷新 / 等待升级，不静默降级
 *   5. BroadcastChannel('tenant') 跨标签同步初始化
 */
import { computed, onMounted, watch } from 'vue'
import { WarningFilled } from '@element-plus/icons-vue'
import { useAuthStore } from '@/stores/authStore'
import { useTenantStore } from '@/stores/tenantStore'

const authStore = useAuthStore()
const tenantStore = useTenantStore()

const blocked = computed(() => !!tenantStore.blockedReason)
const showEnforceBanner = computed(() => tenantStore.enforceEnabled === false)

watch(
  () => authStore.tenant,
  (tenant) => {
    tenantStore.setTenant(tenant)
    if (tenant) tenantStore.clearBlocked()
  },
  { immediate: true }
)

watch(
  () => authStore.isLoggedIn,
  (loggedIn) => {
    if (!loggedIn) tenantStore.clearTenant()
  }
)

function reloadPage() {
  tenantStore.clearMetaVersionStale()
  window.location.reload()
}

onMounted(() => {
  tenantStore.initCrossTabSync()
})
</script>

<style scoped>
.tenant-blocked-mask {
  position: fixed;
  inset: 0;
  z-index: 4000;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(255, 255, 255, 0.96);
}

.tenant-blocked-card {
  max-width: 420px;
  padding: 32px 24px;
  border: 1px solid var(--el-border-color-light, #ebeef5);
  border-radius: 8px;
  background: #fff;
  text-align: center;
  box-shadow: 0 6px 24px rgba(0, 0, 0, 0.08);
}

.tenant-blocked-card__icon {
  font-size: 40px;
  color: var(--el-color-warning, #e6a23c);
}

.tenant-blocked-card__title {
  margin: 12px 0 8px;
  font-size: 18px;
  color: var(--el-text-color-primary, #303133);
}

.tenant-blocked-card__desc {
  margin: 0;
  font-size: 14px;
  color: var(--el-text-color-regular, #606266);
}

.tenant-banners {
  position: fixed;
  top: 0;
  left: 50%;
  transform: translateX(-50%);
  z-index: 3500;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
}

.tenant-banner {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 6px 16px;
  border-radius: 0 0 8px 8px;
  font-size: 13px;
  line-height: 20px;
}

.tenant-banner--warning {
  background: #fff3cd;
  border: 1px solid #ffc107;
  color: #856404;
}

.tenant-banner--info {
  background: #e8f4ff;
  border: 1px solid #90caff;
  color: #1c5f99;
}

.tenant-banner__action {
  padding: 2px 10px;
  border: 1px solid currentColor;
  border-radius: 4px;
  background: transparent;
  color: inherit;
  font-size: 12px;
  cursor: pointer;
}

.tenant-banner__action:hover {
  background: rgba(0, 0, 0, 0.05);
}
</style>
