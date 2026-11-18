<template>
  <el-tooltip
    v-if="tenantStore.tenantDisplayName"
    :content="tooltipText"
    placement="bottom"
    effect="dark"
  >
    <span class="tenant-badge" :title="tooltipText">
      <el-icon class="tenant-badge__icon"><OfficeBuilding /></el-icon>
      <span class="tenant-badge__name">{{ tenantStore.tenantDisplayName }}</span>
    </span>
  </el-tooltip>
</template>

<script setup>
/**
 * TenantBadge - 头部当前租户徽标（租户模型 P2 / T2.5）
 *
 * 数据源：tenantStore.current（由 authStore.tenant 同步，见 TenantNotice.vue）。
 * 展示租户名称，title + tooltip 展示租户编码（及类型）。
 * 无租户上下文（未登录 / 旧会话）时不渲染。
 */
import { computed } from 'vue'
import { OfficeBuilding } from '@element-plus/icons-vue'
import { useTenantStore } from '@/stores/tenantStore'

const tenantStore = useTenantStore()

const tooltipText = computed(() => {
  const tenant = tenantStore.current
  if (!tenant) return ''
  const parts = []
  if (tenant.code) parts.push(`租户编码：${tenant.code}`)
  if (tenant.tenant_type) parts.push(`类型：${tenant.tenant_type}`)
  return parts.join(' · ') || tenant.name || ''
})
</script>

<style scoped>
.tenant-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 180px;
  padding: 2px 8px;
  border-radius: 4px;
  background: var(--el-fill-color-light, #f5f7fa);
  color: var(--el-text-color-regular, #606266);
  font-size: var(--el-font-size-small, 12px);
  line-height: 20px;
  white-space: nowrap;
  cursor: default;
}

.tenant-badge__icon {
  flex-shrink: 0;
  color: var(--yonyou-orange-600, #ea580c);
}

.tenant-badge__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media screen and (max-width: 768px) {
  .tenant-badge {
    max-width: 96px;
  }
}
</style>
