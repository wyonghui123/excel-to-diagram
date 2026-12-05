<template>
  <div v-if="scene" class="signature-panel">
    <AppCard :title="`电子签署 · ${scene.name}`">
      <template #extra>
        <el-button type="primary" size="small" @click="goCreate">
          发起签署
        </el-button>
      </template>

      <el-table
        v-loading="loading"
        :data="rows"
        size="small"
        border
        row-key="id"
        class="signature-panel__table"
        @row-click="openDetail"
      >
        <el-table-column prop="request_no" label="签署编号" min-width="150" />
        <el-table-column prop="subject" label="主题" min-width="200" show-overflow-tooltip />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag
              v-if="statusColumn"
              :type="optionBadgeType(statusColumn.enum_values, row.status, statusColumn.badge_colors)"
              size="small"
              disable-transitions
            >
              {{ optionLabel(statusColumn.enum_values, row.status) }}
            </el-tag>
            <span v-else>{{ row.status }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="created_at" label="创建时间" width="170" />
      </el-table>

      <div v-if="!loading && !rows.length" class="signature-panel__empty">
        暂无签署请求
      </div>
    </AppCard>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { listSignatureRequests, listSignatureScenes } from '@/services/domain/D06/signatureService'
import { useSignatureMeta } from '@/composables/useSignatureMeta'
import { optionBadgeType, optionLabel } from '../columnUtils'

const props = defineProps({
  objectType: { type: String, default: '' },
  objectId: { type: [Number, String], default: null }
})

const router = useRouter()
const { metas, load: loadMeta } = useSignatureMeta(['signature_request'])

// 场景元数据模块级缓存：同一会话只拉一次，失败时允许下次重试。
let scenesPromise = null
function loadScenes() {
  if (!scenesPromise) {
    scenesPromise = listSignatureScenes()
      .then((res) => res?.data?.items || [])
      .catch((error) => {
        scenesPromise = null
        throw error
      })
  }
  return scenesPromise
}

const scenes = ref([])
const scene = computed(() => {
  if (!props.objectType || props.objectId === null || props.objectId === undefined) {
    return null
  }
  return scenes.value.find((item) => item.business_object === props.objectType) || null
})

const rows = ref([])
const loading = ref(false)

const statusColumn = computed(() => {
  const columns = metas.signature_request?.list?.columns || []
  return columns.find((column) => column.field === 'status') || null
})

async function loadPanel() {
  const current = scene.value
  const id = Number(props.objectId)
  if (!current || !Number.isFinite(id)) {
    rows.value = []
    return
  }
  loading.value = true
  try {
    const res = await listSignatureRequests({
      business_object_type: current.business_object,
      business_object_id: id,
      limit: 20
    })
    rows.value = res?.data?.items || []
  } catch {
    rows.value = []
  } finally {
    loading.value = false
  }
}

function goCreate() {
  const current = scene.value
  if (!current) return
  router.push({
    name: 'signature-request-create',
    query: {
      object_type: current.business_object,
      object_id: String(props.objectId),
      scene: current.code
    }
  })
}

function openDetail(row) {
  if (!row?.id) return
  router.push({ name: 'signature-request-detail', params: { id: row.id } })
}

watch(
  () => [props.objectType, props.objectId],
  async () => {
    try {
      scenes.value = await loadScenes()
    } catch {
      scenes.value = []
      return
    }
    loadMeta()
    loadPanel()
  },
  { immediate: true }
)
</script>

<style scoped lang="scss">
.signature-panel {
  padding: 0 var(--spacing-md) var(--spacing-md);
  flex-shrink: 0;
  max-height: 320px;
  overflow: auto;
}

.signature-panel__table {
  cursor: pointer;
}

.signature-panel__empty {
  padding: 12px 0;
  text-align: center;
  font-size: 13px;
  color: var(--color-text-tertiary);
}
</style>