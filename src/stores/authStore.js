import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { useUserPreferencesStore } from '@/stores/userPreferences'
import { useTenantStore } from '@/stores/tenantStore'
import * as authService from '@/services/domain/P02/authService'
import { logger } from '@/utils/logger'

export const useAuthStore = defineStore('auth', () => {
  const user = ref(null)
  const loading = ref(false)
  const error = ref('')
  const mustChangePassword = ref(false)
  const sessionReady = ref(false)
  const activeDataPermissionHint = ref(null)
  // [租户模型 P2 T2.5] 会话上下文中的租户信息（决策 17：普通用户 can_switch_tenant 恒 false）
  const tenant = ref(null)
  const canSwitchTenant = ref(false)

  function setActiveDataPermissionHint(hint) {
    activeDataPermissionHint.value = hint
  }

  /**
   * 合并会话返回体中的租户上下文
   *
   * 两个来源：
   *   - 登录 / dev-login：data.tenant + data.can_switch_tenant
   *   - 会话恢复 GET /api/v1/auth/me：data.tenant + data.can_switch_tenant
   * 仅当字段存在时才覆盖，避免 /users/me 之类不含租户字段的响应把已有值清空。
   *
   * @param {object|null} data - 会话返回体 data
   */
  function applySessionTenant(data) {
    if (!data || typeof data !== 'object') return
    if (data.tenant !== undefined) {
      tenant.value = data.tenant || null
    }
    if (typeof data.can_switch_tenant === 'boolean') {
      canSwitchTenant.value = data.can_switch_tenant
    }
    // [租户模型 P4/T4.1] 同步给 tenantStore：available_tenants 供 TenantSwitcher 下拉
    try {
      useTenantStore().setBootstrap({
        tenant: data.tenant,
        available_tenants: data.available_tenants,
        tenant_enforce_enabled: data.tenant_enforce_enabled,
      })
    } catch (e) {
      logger.warn('[authStore] sync tenantStore failed:', e)
    }
  }

  const isLoggedIn = computed(() => !!user.value)
  const isAdmin = computed(() => {
    if (!user.value) return false
    // Prefer server-provided is_admin field
    if (typeof user.value.is_admin === 'boolean') return user.value.is_admin
    // Fallback: '*' 通配权限即视为 admin (V1 简化, spec-auth-object-category-v2-2026-06-10.md FR-V1-003)
    if (user.value.permissions?.includes('*')) return true
    return false
  })
  const userDisplayName = computed(
    () => user.value?.display_name || user.value?.username || ''
  )

  /**
   * 从 Cookie 恢复/刷新会话（合并原 restoreSession + fetchCurrentUser）
   *
   * @param {'restore'|'refresh'} mode
   *   - 'restore': 应用启动时调用，无论成功失败都设 sessionReady=true
   *   - 'refresh': 路由守卫等场景调用，不翻转 sessionReady
   * @returns {Promise<boolean>} 是否成功获取用户信息
   */
  async function loadFromCookie(mode = 'restore') {
    // [租户模型 P2 T2.5] 会话恢复同时取租户上下文：
    //   /users/me 提供完整用户资料（含偏好），/auth/me 提供 tenant + can_switch_tenant。
    const sessionPromise = (async () => {
      try {
        if (typeof authService.getSessionContext !== 'function') return { success: false }
        return await authService.getSessionContext()
      } catch (e) {
        return { success: false }
      }
    })()
    const [r, session] = await Promise.all([
      authService.getCurrentUser(),
      sessionPromise,
    ])
    if (r.success && r.data) {
      user.value = r.data
      applySessionTenant(session && session.success ? session.data : r.data)
      if (mode === 'restore') {
        sessionReady.value = true
      }
      try {
        useUserPreferencesStore().loadFromUser(r.data)
      } catch (e) {
        // pref store not yet initialized
      }
      return true
    }
    user.value = null
    tenant.value = null
    canSwitchTenant.value = false
    if (mode === 'restore') {
      sessionReady.value = true
    }
    if (r.message && r.message.includes('Token')) {
      logger.debug('[Auth] Session expired, clearing')
    }
    return false
  }

  async function login(username, password) {
    loading.value = true
    error.value = ''
    const r = await authService.login(username, password)
    if (r.success) {
      user.value = r.data.user
      // [租户模型 P2 T2.5] 登录响应已含 tenant / can_switch_tenant
      applySessionTenant(r.data)
      mustChangePassword.value = r.data.must_change_password || false
      loading.value = false
      return true
    } else {
      error.value = r.message || '登录失败'
      loading.value = false
      return false
    }
  }

  /**
   * [FIX v1.0.4 2026-06-09] 退出登录 - 彻底清空所有状态
   *
   * 修复场景: admin 退出后用 TEST60 登录, 看到 admin 的菜单
   * 根因:
   *   1. 原版只 user.value = null, 其他 ref (loading/error/sessionReady) 残留
   *   2. router.push 抢跑 (async logout 未 await)
   *   3. sessionStorage 中 useMultiObjectPage 缓存的 BO state 未清
   * 修复:
   *   1. 显式重置所有 ref 到初始值
   *   2. 清空 sessionStorage (项目命名空间)
   *   3. 调用方必须 await 本函数
   */
  async function logout() {
    try {
      await authService.logout()
    } catch (e) {
      logger.warn('[authStore.logout] authService.logout failed:', e)
    }
    // 1. 清空 auth store 全部 state
    user.value = null
    loading.value = false
    error.value = ''
    mustChangePassword.value = false
    sessionReady.value = false
    activeDataPermissionHint.value = null
    // [租户模型 P2 T2.5] 登出清空租户上下文，避免下一个账号复用旧租户
    tenant.value = null
    canSwitchTenant.value = false
    // 2. 清空 sessionStorage (项目命名空间, 避免误删用户其他站点数据)
    try {
      // useMultiObjectPage 缓存的 page state
      sessionStorage.removeItem('archManagerStateBeforeDiagram')
      sessionStorage.removeItem('returningFromDiagram')
      // useVersionContext 缓存的 LAST_CONTEXT
      sessionStorage.removeItem('arch-context-last')
      // 可能存在的 user 缓存
      sessionStorage.removeItem('auth_user_cache')
      // [NOTE] localStorage 中 FREQUENT_PRODUCTS 是用户偏好, 不清
    } catch (e) {
      logger.warn('[authStore.logout] clear storage failed:', e)
    }
    // 3. 清理 RF 手持本地状态（草稿 / client_token / 离线队列），避免跨账号残留
    try {
      const { clearRfLocalState } = await import('@/services/platform/rfLocalState')
      await clearRfLocalState()
    } catch (e) {
      logger.warn('[authStore.logout] clear RF local state failed:', e)
    }
  }

  async function changePassword(oldPassword, newPassword) {
    const r = await authService.changePassword(oldPassword, newPassword)
    if (r.success) {
      mustChangePassword.value = false
    }
    return r
  }

  async function updateProfile(profileData) {
    const r = await authService.updateProfile(profileData)
    if (r.success && r.data && r.data.user_id) {
      // 重新拉取当前用户, 拿最新值
      const cur = await authService.getCurrentUser()
      if (cur.success && cur.data) {
        user.value = cur.data
      }
    }
    return r
  }

  /**
   * 返回认证请求头（Cookie 模式下为空对象）
   *
   * Cookie 由浏览器自动携带（http-only 模式），无需手动设置 Authorization 头。
   * 保留此方法以维持类型一致性，调用方可安全展开 `...authStore.getAuthHeaders()`。
   *
   * @returns {Object} 当前始终返回空对象
   */
  function getAuthHeaders() {
    return {}
  }

  function hasPermission(perm) {
    if (!user.value) return false
    if (typeof perm !== 'string') return false
    if (perm === '*') return isAdmin.value
    const perms = user.value.permissions || []
    if (perms.includes('*')) return true
    return perms.includes(perm)
  }

  return {
    user,
    loading,
    error,
    mustChangePassword,
    sessionReady,
    tenant,
    canSwitchTenant,
    isLoggedIn,
    isAdmin,
    hasPermission,
    userDisplayName,
    login,
    logout,
    loadFromCookie,
    applySessionTenant,
    changePassword,
    updateProfile,
    getAuthHeaders,
    activeDataPermissionHint,
    setActiveDataPermissionHint,
  }
}, {
  persist: {
    key: 'app-auth',
    pick: ['user'],
  }
})
