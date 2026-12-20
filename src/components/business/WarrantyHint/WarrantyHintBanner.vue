<template>
  <div v-if="visible" class="warranty-hint-banner">
    <AppAlert type="success">
      <div class="warranty-hint-banner__title">{{ title }}</div>
      <div
        v-for="(line, index) in lines"
        :key="index"
        class="warranty-hint-banner__line"
      >{{ line }}</div>
    </AppAlert>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import AppAlert from '@/components/ui/AppAlert/AppAlert.vue'
import { apiV2 } from '@/utils/httpClient'

const props = defineProps({
  objectType: { type: String, default: '' },
  objectId: { type: [Number, String], default: null }
})

const payload = ref(null)
let requestSeq = 0

const normalizedId = computed(() => {
  const text = String(props.objectId ?? '').trim()
  return /^[1-9]\d*$/.test(text) ? text : ''
})

function endpointFor(objectType, id) {
  if (objectType === 'equipment') {
    return { url: '/equipment-warranty/coverage', options: { params: { equipment_id: id } } }
  }
  if (objectType === 'work_order') {
    return { url: `/equipment-warranty/work-orders/${id}/hints`, options: undefined }
  }
  if (objectType === 'case') {
    return { url: `/equipment-warranty/cases/${id}/hint`, options: undefined }
  }
  return null
}

async function fetchHint() {
  const id = normalizedId.value
  const endpoint = id ? endpointFor(props.objectType, id) : null
  const currentSeq = ++requestSeq
  if (!endpoint) {
    payload.value = null
    return
  }
  // 对象/ID 切换时先清旧数据，避免异步返回前短暂显示上一对象提示。
  payload.value = null
  try {
    const res = endpoint.options
      ? await apiV2.get(endpoint.url, endpoint.options)
      : await apiV2.get(endpoint.url)
    if (currentSeq !== requestSeq) return
    payload.value = res && res.success ? (res.data || null) : null
  } catch (error) {
    if (currentSeq !== requestSeq) return
    payload.value = null
    console.warn('[WarrantyHintBanner] 在保提示加载失败', error)
  }
}

onMounted(fetchHint)
watch([() => props.objectType, () => props.objectId], fetchHint)

const title = '设备在保'

const lines = computed(() => {
  const data = payload.value
  if (!data) return []
  if (props.objectType === 'equipment') {
    return data.covered === true && data.text ? [data.text] : []
  }
  if (props.objectType === 'work_order') {
    const hints = Array.isArray(data.hints) ? data.hints : []
    return hints
      .filter(item => item && item.covered === true && item.text)
      .map(item => {
        const no = item.equipment_no || `设备 #${item.equipment_id}`
        const name = item.equipment_name ? ` ${item.equipment_name}` : ''
        return `${no}${name}：${item.text}`
      })
  }
  if (props.objectType === 'case') {
    if (!(data.applicable === true && data.covered === true && data.text)) return []
    const no = data.equipment_no || `设备 #${data.equipment_id}`
    const name = data.equipment_name ? ` ${data.equipment_name}` : ''
    return [`${no}${name}：${data.text}`]
  }
  return []
})

const visible = computed(() => lines.value.length > 0)
</script>

<style scoped>
.warranty-hint-banner {
  margin-bottom: var(--spacing-sm, 8px);
}

.warranty-hint-banner__title {
  font-weight: 600;
  margin-bottom: 2px;
}

.warranty-hint-banner__line + .warranty-hint-banner__line {
  margin-top: 2px;
}
</style>
