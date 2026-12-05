/**
 * tenantStore - 当前租户上下文（租户模型 P2 / T2.5）
 *
 * 约定（spec §13.3）：
 *   - URL 不带 tenant，请求不带 X-Tenant-Id；租户由服务端 session 决定
 *   - 切换租户：POST /api/v1/session/tenant（服务端校验平台运维授权）
 *   - 切换后失效菜单/权限/字典缓存并 +1 bootstrapVersion，其他模块可据此失效本地缓存
 *   - 多标签：BroadcastChannel('tenant') 广播切换，其他标签失效缓存并刷新数据
 *
 * 状态：
 *   current           当前租户 { id, code, name, tenant_type } | null
 *   available         可切换租户列表（由 bootstrap 下发；无接口时不臆造请求）
 *   switching         切换请求进行中
 *   bootstrapVersion  租户上下文版本号，切换成功后 +1
 *   enforceEnabled    TENANT_ENFORCE_ENABLED（bootstrap 下发；null = 未知，不显示横幅）
 *   blockedReason     租户级阻断原因（'tenant_disabled' → 全屏提示）
 *   metaVersionStale  元数据版本不匹配（提示刷新/等待升级）
 */
import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { apiV1 } from '@/utils/httpClient'
import { useMenuPermissions } from '@/composables/useMenuPermissions'
import { useMenuCache } from '@/composables/useMetaCache'
import { invalidatePermissionMetaCache } from '@/services/domain/P02/permissionService'
import EnumService from '@/services/meta/enumService'
import { logger } from '@/utils/logger'

const TENANT_CHANNEL_NAME = 'tenant'
let _channel = null

export const useTenantStore = defineStore('tenant', () => {
  const current = ref(null)
  const available = ref([])
  const switching = ref(false)
  const bootstrapVersion = ref(0)
  const enforceEnabled = ref(null)
  const blockedReason = ref(null)
  const metaVersionStale = ref(false)

  const currentTenantId = computed(() => current.value?.id ?? null)
  // 徽标展示名：优先 name，退化到 code
  const tenantDisplayName = computed(
    () => current.value?.name || current.value?.code || ''
  )

  function setTenant(tenant) {
    current.value = tenant || null
  }

  function clearTenant() {
    current.value = null
    available.value = []
    blockedReason.value = null
    metaVersionStale.value = false
  }

  function bumpBootstrapVersion() {
    bootstrapVersion.value += 1
  }

  /**
   * 吸收 bootstrap / 会话返回体中的租户相关字段（字段缺失时不覆盖）
   *
   * 当前后端尚未下发独立 bootstrap 接口，本方法只做容错接线：
   *   { tenant, available_tenants, tenant_enforce_enabled | enforce_enabled }
   */
  function setBootstrap(payload) {
    if (!payload || typeof payload !== 'object') return
    if (payload.tenant !== undefined) setTenant(payload.tenant)
    if (Array.isArray(payload.available_tenants)) available.value = payload.available_tenants
    const flag = payload.tenant_enforce_enabled !== undefined
      ? payload.tenant_enforce_enabled
      : payload.enforce_enabled
    if (flag !== undefined) enforceEnabled.value = resolveBool(flag)
  }

  function resolveBool(value) {
    if (typeof value === 'boolean') return value
    if (value === 0 || value === 1) return value === 1
    if (typeof value === 'string') {
      return !['0', 'false', 'off', 'no', ''].includes(value.trim().toLowerCase())
    }
    return null
  }

  /** 失效所有按租户维度的前端缓存（菜单 / 权限元数据 / 字典） */
  function invalidateTenantScopedCaches() {
    try {
      useMenuCache().clearCache()
    } catch (e) {
      logger.warn('[tenantStore] clear menu cache failed:', e)
    }
    try {
      invalidatePermissionMetaCache()
    } catch (e) {
      logger.warn('[tenantStore] clear permission meta cache failed:', e)
    }
    try {
      EnumService.clearCache()
    } catch (e) {
      logger.warn('[tenantStore] clear enum cache failed:', e)
    }
  }

  /** 重拉菜单（再配合路由重新注册即为"重拉菜单/权限"；字典缓存已在上一步清空） */
  async function refreshTenantScopedData() {
    invalidateTenantScopedCaches()
    try {
      const menus = useMenuPermissions()
      menus.reset()
      await menus.loadMenuPermissions()
    } catch (e) {
      logger.warn('[tenantStore] reload menu permissions failed:', e)
    }
  }

  /**
   * 切换租户
   * @param {number|string} tenantId
   * @returns {Promise<{success: boolean, message?: string}>}
   */
  async function switchTenant(tenantId) {
    if (switching.value) return { success: false, message: '切换中，请稍候' }
    switching.value = true
    try {
      const r = await apiV1.post('/session/tenant', { tenant_id: tenantId })
      if (!r.success) {
        return { success: false, message: r.message || '切换租户失败' }
      }
      const data = r.data && typeof r.data === 'object' ? r.data : {}
      if (data.tenant !== undefined) {
        setTenant(data.tenant)
      } else if (data.id) {
        setTenant(data)
      }
      if (Array.isArray(data.available_tenants)) available.value = data.available_tenants
      bumpBootstrapVersion()
      await refreshTenantScopedData()
      return { success: true }
    } catch (e) {
      return { success: false, message: e?.message || '切换租户失败' }
    } finally {
      switching.value = false
    }
  }

  function markBlocked(reason) {
    blockedReason.value = reason || 'tenant_disabled'
  }

  function clearBlocked() {
    blockedReason.value = null
  }

  function markMetaVersionStale() {
    metaVersionStale.value = true
  }

  function clearMetaVersionStale() {
    metaVersionStale.value = false
  }

  /**
   * 初始化跨标签同步（幂等，整个页面只注册一次）
   * 其他标签切换租户后：失效缓存 + 整页刷新，保证菜单/字典/权限与数据一致。
   */
  function initCrossTabSync() {
    if (_channel) return
    const BroadcastChannelImpl = typeof window !== 'undefined' ? window.BroadcastChannel : null
    if (!BroadcastChannelImpl) return
    _channel = new BroadcastChannelImpl(TENANT_CHANNEL_NAME)
    _channel.onmessage = (event) => {
      if (event?.data?.type !== 'tenant-switched') return
      invalidateTenantScopedCaches()
      if (typeof window !== 'undefined') window.location.reload()
    }
  }

  function broadcastTenantSwitch() {
    if (!_channel) return
    _channel.postMessage({
      type: 'tenant-switched',
      tenant_id: currentTenantId.value,
      version: bootstrapVersion.value,
      at: Date.now(),
    })
  }

  return {
    current,
    available,
    switching,
    bootstrapVersion,
    enforceEnabled,
    blockedReason,
    metaVersionStale,
    currentTenantId,
    tenantDisplayName,
    setTenant,
    clearTenant,
    setBootstrap,
    bumpBootstrapVersion,
    invalidateTenantScopedCaches,
    refreshTenantScopedData,
    switchTenant,
    markBlocked,
    clearBlocked,
    markMetaVersionStale,
    clearMetaVersionStale,
    initCrossTabSync,
    broadcastTenantSwitch,
  }
})
