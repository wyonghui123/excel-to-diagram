<template>
  <el-dropdown
    v-if="visible"
    trigger="click"
    :disabled="tenantStore.switching"
    @command="handleSwitch"
  >
    <span class="tenant-switcher__trigger" :class="{ 'is-loading': tenantStore.switching }">
      <el-icon class="tenant-switcher__icon"><Switch /></el-icon>
      <span class="tenant-switcher__text">切换租户</span>
    </span>
    <template #dropdown>
      <el-dropdown-menu>
        <el-dropdown-item
          v-for="item in options"
          :key="item.id"
          :command="item.id"
          :disabled="item.id === tenantStore.currentTenantId"
        >
          {{ item.name || item.code || item.id }}
          <span v-if="item.code" class="tenant-switcher__option-code">{{ item.code }}</span>
        </el-dropdown-item>
        <el-dropdown-item v-if="options.length === 0" disabled>
          暂无可切换租户
        </el-dropdown-item>
      </el-dropdown-menu>
    </template>
  </el-dropdown>
</template>

<script setup>
/**
 * TenantSwitcher - 租户切换器（租户模型 P2 / T2.5）
 *
 * 仅平台运维（authStore.canSwitchTenant === true）可见；普通用户恒为 false（决策 17）。
 *
 * 切换流程（spec §13.3）：
 *   1. 二次确认（切换会丢弃未保存表单）
 *   2. POST /api/v1/session/tenant（P2 后端可能返回 403，属预期）
 *   3. 成功 → tenantStore 失效菜单/权限/字典缓存 + bootstrapVersion+1
 *      → 重新注册动态路由 → 保持当前 path（无权限回首页）→ 广播多标签 → 整页重载
 */
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { Switch } from '@element-plus/icons-vue'
import { useMessage } from '@/composables/useMessage'
import { useAuthStore } from '@/stores/authStore'
import { useTenantStore } from '@/stores/tenantStore'
import { generateDynamicRoutes, resetDynamicRoutes } from '@/router/dynamicRoutes'

const router = useRouter()
const message = useMessage()
const authStore = useAuthStore()
const tenantStore = useTenantStore()

const visible = computed(() => authStore.canSwitchTenant === true)

const options = computed(() => {
  const list = tenantStore.available || []
  const current = tenantStore.current
  if (current && !list.some(t => t.id === current.id)) {
    return [current, ...list]
  }
  return list
})

async function handleSwitch(tenantId) {
  if (tenantStore.switching) return
  if (tenantId === tenantStore.currentTenantId) return

  const confirmed = await message.confirm({
    title: '切换租户',
    content: '切换租户后将重新加载菜单、权限与数据，未保存的表单内容会丢失。是否继续？'
  })
  if (!confirmed) return

  const result = await tenantStore.switchTenant(tenantId)
  if (!result.success) {
    message.error(result.message || '切换租户失败')
    return
  }

  // 按新租户重新注册动态路由，再判断当前路径是否仍有权限
  resetDynamicRoutes()
  await generateDynamicRoutes(router)
  const currentPath = router.currentRoute.value.fullPath
  const target = router.resolve(currentPath).matched.length > 0 ? currentPath : '/'

  tenantStore.broadcastTenantSwitch()
  // 整页重载：重写会话、重拉菜单/权限/字典，并保持当前 path
  window.location.assign(target)
}
</script>

<style scoped>
.tenant-switcher__trigger {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 8px;
  border-radius: 4px;
  color: var(--el-text-color-regular, #606266);
  font-size: var(--el-font-size-small, 12px);
  cursor: pointer;
  white-space: nowrap;
  transition: background-color 0.2s, color 0.2s;
}

.tenant-switcher__trigger:hover {
  background: var(--el-fill-color-light, #f5f7fa);
  color: var(--yonyou-orange-600, #ea580c);
}

.tenant-switcher__trigger.is-loading {
  cursor: progress;
  opacity: 0.6;
}

.tenant-switcher__icon {
  flex-shrink: 0;
}

.tenant-switcher__option-code {
  margin-left: 6px;
  color: var(--el-text-color-secondary, #909399);
  font-size: var(--el-font-size-extra-small, 12px);
}
</style>
