import { reactive, getCurrentScope, onScopeDispose } from 'vue'
import { apiV2 } from '@/utils/httpClient'
import { useAuthStore } from '@/stores/authStore'

/**
 * PII 单次揭示（B2 招聘规格 §5.3 / D-PII-05）
 *
 * 契约（`POST /api/v2/person/pii/reveal`）：
 *  - 入参：`object_type` / `field` / `record_id` / `purpose_code` / `reason`；
 *  - 出参：`{ value, expires_in }`，服务端已在 `Cache-Control: no-store` 下返回；
 *  - 拒绝同样写访问审计，失败原因通过 `message` 回显。
 *
 * 前端约束：
 *  - 明文只存在本组合式函数的组件级 `revealed` 里，**不落 store、不写缓存**；
 *  - 展示 60 秒后自动复原为掩码值（服务端 `expires_in=0` 不提供回收，由前端兜底）；
 *  - 组件卸载即清空明文（`onScopeDispose`）。
 */

/** 明文展示时长（毫秒）：到期自动复原为掩码值 */
export const PII_REVEAL_VISIBLE_MS = 60 * 1000

/** 用途码内置码表（与后端 `pii_access_audit.PURPOSE_CODES` 对齐，剔除 system_job） */
export const PII_PURPOSE_OPTIONS = [
  { value: 'onboarding_verification', label: '入职核验' },
  { value: 'compliance_review', label: '合规审查' },
  { value: 'audit_investigation', label: '审计调查' },
  { value: 'employee_service', label: '员工服务' },
  { value: 'payroll_processing', label: '薪酬处理' },
]

function revealKey(objectType, recordId, fieldKey) {
  return `${objectType}:${recordId}:${fieldKey}`
}

/* eslint-disable max-lines-per-function -- 揭示状态（pending/revealed/定时器）共享同一组闭包，拆分会引入参数透传 */
export function usePiiReveal() {
  const authStore = useAuthStore()
  const revealed = reactive({})
  const pending = reactive({})
  const timers = new Map()

  function scheduleHide(key) {
    const existing = timers.get(key)
    if (existing) clearTimeout(existing)
    const timer = setTimeout(() => {
      delete revealed[key]
      timers.delete(key)
    }, PII_REVEAL_VISIBLE_MS)
    timers.set(key, timer)
  }

  /** 当前用户是否具备该权限码（缺权限码一律 false） */
  function canReveal(permission) {
    if (!permission) return false
    return authStore.hasPermission(permission)
  }

  function getRevealed(objectType, recordId, fieldKey) {
    const value = revealed[revealKey(objectType, recordId, fieldKey)]
    return value === undefined ? null : value
  }

  function isPending(objectType, recordId, fieldKey) {
    return pending[revealKey(objectType, recordId, fieldKey)] === true
  }

  /**
   * 揭示单个字段（单次、单字段，不支持批量）
   *
   * @returns {Promise<{success: boolean, value?: string, message?: string, code?: string}>}
   */
  async function reveal({ objectType, recordId, fieldKey, purposeCode, reason }) {
    const id = Number(recordId)
    if (!objectType || !fieldKey || !Number.isInteger(id) || id <= 0) {
      return { success: false, message: '揭示参数不完整' }
    }
    const key = revealKey(objectType, id, fieldKey)
    if (pending[key]) return { success: false, message: '揭示请求处理中' }

    pending[key] = true
    try {
      const res = await apiV2.post('/person/pii/reveal', {
        object_type: objectType,
        field: fieldKey,
        record_id: id,
        purpose_code: purposeCode,
        reason: (reason || '').trim(),
      })
      if (!res || !res.success) {
        return {
          success: false,
          message: res?.message || '揭示失败',
          code: res?.businessCode || res?.code || '',
        }
      }
      const value = res.data?.value
      revealed[key] = value == null ? '' : String(value)
      scheduleHide(key)
      return { success: true, value: revealed[key] }
    } finally {
      pending[key] = false
    }
  }

  /** 立即复原某个字段（再次点击「隐藏」时用） */
  function hide(objectType, recordId, fieldKey) {
    const key = revealKey(objectType, recordId, fieldKey)
    const timer = timers.get(key)
    if (timer) clearTimeout(timer)
    timers.delete(key)
    delete revealed[key]
  }

  /** 清空全部明文（组件卸载） */
  function clearAll() {
    for (const timer of timers.values()) clearTimeout(timer)
    timers.clear()
    for (const key of Object.keys(revealed)) delete revealed[key]
  }

  if (getCurrentScope()) onScopeDispose(clearAll)

  return {
    revealed,
    canReveal,
    getRevealed,
    isPending,
    reveal,
    hide,
    clearAll,
  }
}
