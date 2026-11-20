<template>
  <div class="op-object-relations">
    <div v-if="loading" class="op-empty-state"><p>加载中…</p></div>

    <template v-else-if="groups.length">
      <div v-for="group in groups" :key="group.key" class="oor-group">
        <div class="oor-group-title">
          <span>{{ group.label }}</span>
          <span class="oor-count">{{ group.items.length }}</span>
        </div>
        <el-table :data="group.items" size="small" max-height="320">
          <el-table-column label="关系" width="130">
            <template #default="{ row }">{{ row.relation_label || row.relation || '—' }}</template>
          </el-table-column>
          <el-table-column label="对象" min-width="220">
            <template #default="{ row }">
              <a
                v-if="canOpen(row.ref)"
                class="oor-link"
                href="#"
                @click.prevent="openRef(row.ref)"
              >{{ displayName(row.ref) }}</a>
              <span v-else>{{ displayName(row.ref) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="类型" width="120">
            <template #default="{ row }">{{ row.ref?.label || row.object_type || '—' }}</template>
          </el-table-column>
          <el-table-column label="说明" min-width="160">
            <template #default="{ row }">
              {{ row.remark || row.reason || row.action?.status || '—' }}
            </template>
          </el-table-column>
        </el-table>
      </div>
    </template>

    <div v-else class="op-empty-state">
      <AppIcon name="link" size="lg" />
      <p>暂无关联对象</p>
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref, watch } from 'vue'
import AppIcon from '../AppIcon/AppIcon.vue'
import { useNavigation } from '@/composables/useNavigation'
import { apiV2 } from '@/utils/httpClient'

defineOptions({ name: 'ObjectRelationsSection' })

const props = defineProps({
  objectType: { type: String, required: true },
  objectId: { type: [String, Number], required: true },
  config: { type: Object, default: () => ({}) },
})

const { navigateToDetail } = useNavigation()

const groups = ref([])
const loading = ref(false)

function displayName(ref) {
  if (!ref) return '—'
  return ref.display_name || ref.object_id || '—'
}

function canOpen(ref) {
  return !!(ref && ref.object_type && ref.object_id !== undefined && ref.object_id !== null)
}

function openRef(ref) {
  if (!canOpen(ref)) return
  navigateToDetail(ref.object_type, ref.object_id)
}

async function load() {
  if (!props.objectType || props.objectId === '' || props.objectId === null) return
  loading.value = true
  try {
    const res = await apiV2.get(`/bo/${props.objectType}/${props.objectId}/relations`)
    groups.value = res?.data?.groups || []
  } catch (e) {
    groups.value = []
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(() => [props.objectType, props.objectId], load)
</script>

<style scoped>
.op-object-relations { padding: 4px 0; }
.oor-group { margin-bottom: 16px; }
.oor-group-title {
  display: flex; align-items: center; gap: 8px;
  font-weight: 600; font-size: 13px; margin-bottom: 6px;
}
.oor-count {
  padding: 0 6px; border-radius: 8px; background: #f3f4f6;
  color: #6b7280; font-size: 12px; font-weight: 400;
}
.oor-link { color: var(--color-primary, #2563eb); text-decoration: none; }
.oor-link:hover { text-decoration: underline; }
</style>
