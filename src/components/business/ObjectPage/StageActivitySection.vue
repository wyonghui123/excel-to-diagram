<template>
  <!-- [K10e 2026-11-20] 通用阶段步进与活动时间线 -->
  <StageIndicator
    v-if="mode === 'stage'"
    :stages="stageInfo.stages || []"
    :current="stageInfo.current || ''"
  />

  <ActivityTimeline
    v-else
    :items="activityItems"
    :loading="activityLoading"
    :object-type="objectType"
    :object-id="objectId"
    :allow-note="!!section.props?.allow_note"
    @note="submitNote"
    @complete="completeActivity"
  />
</template>

<script setup>
/**
 * [拆分 2026-12-05] AssociationSection 的阶段步进 / 活动时间线分支。
 * 纯搬移自父组件，行为不变：数据加载、留言、完成活动均在此子域。
 */
import { ref, computed, watch } from 'vue'
import StageIndicator from './StageIndicator.vue'
import ActivityTimeline from './ActivityTimeline.vue'
import boService from '@/services/meta/boService'
import { useCrudMessage } from '@/composables/useCrudMessage'

const props = defineProps({
  section: {
    type: Object,
    required: true
  },
  objectType: {
    type: String,
    default: null
  },
  objectId: {
    type: [String, Number],
    default: null
  },
  mode: {
    type: String,
    default: 'stage'
  }
})

const message = useCrudMessage()

const hasRealObjectId = computed(() => {
  const id = props.objectId
  if (id == null || id === '' || id === 'new') return false
  const numId = Number(id)
  return !isNaN(numId) && numId > 0
})

const stageInfo = ref({})
const activityItems = ref([])
const activityLoading = ref(false)

async function loadStageInfo() {
  if (!props.objectType || props.objectId == null) return
  try {
    const res = await boService.read(props.objectType, props.objectId)
    stageInfo.value = res?.data?.stage_info || {}
  } catch (e) {
    console.error('[AssociationSection] 加载阶段信息失败:', e)
  }
}

async function loadActivities() {
  if (!props.objectType || props.objectId == null) return
  activityLoading.value = true
  try {
    const res = await boService._request(
      'GET', `/bo/${props.objectType}/${props.objectId}/activities`)
    activityItems.value = res?.data?.items || []
  } catch (e) {
    console.error('[AssociationSection] 加载活动时间线失败:', e)
  } finally {
    activityLoading.value = false
  }
}

// [CAP-27 2026-11-30] 留言/活动写操作：组件只 emit，请求在此统一发并刷新时间线
async function submitNote(body) {
  if (!hasRealObjectId.value || !props.objectType) return
  try {
    const res = await boService._request(
      'POST', `/bo/${props.objectType}/${props.objectId}/notes`, { body })
    if (res && res.success === false) throw new Error(res.message || '发布留言失败')
    await loadActivities()
  } catch (e) {
    message.error('发布留言失败', e)
  }
}

async function completeActivity(entryId) {
  if (entryId == null) return
  try {
    const res = await boService._request(
      'POST', `/bo/activity-log/${entryId}/complete`)
    if (res && res.success === false) throw new Error(res.message || '完成活动失败')
    await loadActivities()
  } catch (e) {
    message.error('完成活动失败', e)
  }
}

function reload() {
  if (props.mode === 'stage') return loadStageInfo()
  return loadActivities()
}

watch(() => props.objectId, (newVal, oldVal) => {
  if (newVal === oldVal) return
  reload()
}, { immediate: true })

defineExpose({ reload, loadStageInfo, loadActivities })
</script>