/**
 * [UI-Downshift 批次二] 枚举/标签统一读取
 *
 * 单一真源：后端 `GET /api/v2/meta/enums/batch`（metaEnumService 内已有模块级缓存 +
 * name 级单飞）。本 composable 只负责把批量结果暴露成模板友好的 label/tone 查询，
 * 前端不再维护任何 label/color 常量表。
 *
 * 边界：
 * - 请求失败或后端未返回某个 name → 该 name 为空数组，labelOf 回退原值（页面不阻断）
 * - 后端 batch 对未知 name 是「跳过不返回」，因此必须按「key 缺失 = []」处理
 * - 不做 localStorage 持久化：枚举随版本变化，缓存只在进程内
 */

import { ref } from 'vue'
import { getEnumBatch } from '@/services/meta/metaEnumService'

/**
 * @param {string[]|string} names 枚举名列表
 * @returns {{
 *   options: import('vue').Ref<Record<string, Array<{value: string, label: string, color?: string}>>>,
 *   itemsOf: (key: string) => Array<Object>,
 *   labelOf: (key: string, value: any) => string,
 *   toneOf: (key: string, value: any, fallback?: string) => string,
 *   ready: import('vue').Ref<boolean>,
 *   loading: import('vue').Ref<boolean>,
 *   reload: () => Promise<void>,
 * }}
 */
export function useEnumOptions(names) {
  const keys = [...new Set((Array.isArray(names) ? names : [names]).filter(Boolean))]
  /** @type {import('vue').Ref<Record<string, Array<Object>>>} */
  const options = ref({})
  const ready = ref(false)
  const loading = ref(false)

  async function load() {
    if (!keys.length) {
      ready.value = true
      return
    }
    loading.value = true
    try {
      const data = await getEnumBatch(keys)
      const next = {}
      for (const key of keys) next[key] = Array.isArray(data?.[key]) ? data[key] : []
      options.value = next
    } catch {
      // fail-soft：渲染回退原值，不阻断页面
      const next = {}
      for (const key of keys) next[key] = []
      options.value = next
    } finally {
      ready.value = true
      loading.value = false
    }
  }

  function itemsOf(key) {
    return options.value?.[key] || []
  }

  function labelOf(key, value) {
    if (value === null || value === undefined || value === '') return ''
    const hit = itemsOf(key).find(item => item.value === value)
    return hit ? hit.label : String(value)
  }

  function toneOf(key, value, fallback = 'default') {
    const hit = itemsOf(key).find(item => item.value === value)
    return (hit && hit.color) || fallback
  }

  load()

  return { options, itemsOf, labelOf, toneOf, ready, loading, reload: load }
}
