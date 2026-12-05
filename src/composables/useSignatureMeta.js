/**
 * 签署域 UI 元数据加载（进程内缓存）
 *
 * 唯一口径：GET /api/v1/meta/<object_type>/ui-meta
 *  - 列表列/筛选/徽标色 → list.columns[].{label,badge_colors,filter_options}
 *  - 详情分组/字段标签 → detail.sections[].{fields,field_labels,field_options}
 * 页面禁止复制状态中文名、色值与字段清单。
 */
import { reactive, ref } from 'vue'
import { metaService } from '@/services/meta/metaService'

const cache = new Map()

export function useSignatureMeta(objectTypes = []) {
  const loading = ref(false)
  const error = ref(null)
  const metas = reactive({})

  async function load(force = false) {
    loading.value = true
    error.value = null
    try {
      await Promise.all(objectTypes.map(async (objectType) => {
        if (!force && cache.has(objectType)) {
          metas[objectType] = cache.get(objectType)
          return
        }
        const data = await metaService.getUiMeta(objectType, { force })
        cache.set(objectType, data)
        metas[objectType] = data
      }))
    } catch (e) {
      error.value = e
    } finally {
      loading.value = false
    }
  }

  return { loading, error, metas, load }
}