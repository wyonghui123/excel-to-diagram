import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { fetchEffectiveRules } from '@/services/domain/X1/docFlowService'
import { useTenantStore } from '@/stores/tenantStore'

/**
 * 拉取有效规则 DTO 并监听租户切换（bootstrapVersion / currentTenantId 变化重拉）。
 * 竞态保护：仅最后一次请求结果生效，卸载后丢弃在途响应。
 */
export function useEffectiveRules(paramsFactory, { watchTenant = true } = {}) {
  const rules = ref([])
  const loading = ref(false)
  const loaded = ref(false)
  const error = ref(null)
  let seq = 0

  async function reload() {
    const current = ++seq
    loading.value = true
    error.value = null
    try {
      const params = typeof paramsFactory === 'function'
        ? paramsFactory()
        : (paramsFactory || {})
      const data = await fetchEffectiveRules(params)
      if (current !== seq) return
      rules.value = data?.rules || []
      loaded.value = true
    } catch (err) {
      if (current !== seq) return
      error.value = err
      rules.value = []
      loaded.value = true
    } finally {
      if (current === seq) loading.value = false
    }
  }

  onMounted(reload)
  onBeforeUnmount(() => { seq += 1 })

  if (watchTenant) {
    try {
      const tenantStore = useTenantStore()
      watch(
        () => [tenantStore.currentTenantId, tenantStore.bootstrapVersion],
        () => { reload() }
      )
    } catch (_) {
      // 无 active Pinia 的独立单测不监听租户变化
    }
  }

  return { rules, loading, loaded, error, reload }
}
