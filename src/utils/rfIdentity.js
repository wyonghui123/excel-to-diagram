/**
 * rfIdentity - RF 本地状态（草稿 / token / 离线队列 / 埋点）的身份键。
 *
 * 口径（方案 §T2/T6）：
 *   tenant = tenantStore.current?.id ?? current?.code
 *   user   = authStore.user?.user_id ?? user?.id ?? user?.username
 * 任一缺失返回 null；调用方应降级为「仅内存 / 不落盘」。
 *
 * @module utils/rfIdentity
 */
import { useAuthStore } from '@/stores/authStore'
import { useTenantStore } from '@/stores/tenantStore'

/**
 * @returns {{tenant:string,user:string}|null}
 */
export function resolveRfIdentity() {
  try {
    const tenantStore = useTenantStore()
    const authStore = useAuthStore()
    const tenant = tenantStore.current?.id ?? tenantStore.current?.code
    const user = authStore.user?.user_id ?? authStore.user?.id ?? authStore.user?.username
    if (tenant && user) return { tenant: String(tenant), user: String(user) }
  } catch { /* 无 active pinia：不落本地 */ }
  return null
}

export default { resolveRfIdentity }