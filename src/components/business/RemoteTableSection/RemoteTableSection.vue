<template>
  <div class="rts">
    <div v-if="loading" class="rts-loading">
      <el-skeleton :rows="3" animated />
    </div>
    <el-alert
      v-else-if="error"
      :title="error"
      type="error"
      show-icon
      :closable="false"
    >
      <template #default>
        <el-button size="small" link type="primary" @click="load">重试</el-button>
      </template>
    </el-alert>
    <el-empty
      v-else-if="!rows.length"
      :description="emptyText"
      :image-size="60"
    />
    <el-table
      v-else
      :data="rows"
      :row-key="rowKey"
      size="small"
      border
      max-height="360"
    >
      <el-table-column
        v-for="col in tableColumns"
        :key="col.field"
        :prop="col.field"
        :label="col.label"
        :width="col.width"
        :min-width="col.minWidth"
        :align="col.align"
        show-overflow-tooltip
      >
        <template #default="{ row }">
          <slot :name="`cell-${col.field}`" :row="row" :value="row[col.field]">
            {{ formatValue(row[col.field]) }}
          </slot>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup>
/**
 * RemoteTableSection — 通用只读远程表格分区（OM-UI-P0）。
 *
 * 元数据驱动：接口/参数/列全部来自 section.props（detailSections 解析 YAML remote_table），
 * 支持 params_from_context（as_of/include_history）与父行占位符；不做任何领域分支。
 */
import { ref, computed, watch, onMounted, inject } from 'vue'
import { apiV1, apiV2, apiRoot } from '@/utils/httpClient'
import {
  normalizeColumns,
  buildRemoteTableRequest,
  extractRemoteRows,
  formatRemoteCell
} from './remoteTableUtils'
import { splitEndpoint } from '@/components/business/RemoteHierarchyTree/treeUtils'

const props = defineProps({
  section: { type: Object, required: true },
  objectType: { type: String, default: '' },
  objectId: { type: [String, Number], default: '' },
  parentData: { type: Object, default: () => ({}) }
})

const viewContext = inject('hubViewContext', null)
const loading = ref(false)
const error = ref('')
const rows = ref([])

const sectionProps = computed(() => props.section?.props || {})
const emptyText = computed(() => sectionProps.value.emptyText || '暂无数据')
const rowKey = computed(() => sectionProps.value.rowKey || 'id')
const tableColumns = computed(() => normalizeColumns(sectionProps.value.columns))
const paramsFromContext = computed(() => sectionProps.value.paramsFromContext || null)

function formatValue(value) {
  return formatRemoteCell(value)
}

async function load() {
  const endpointRaw = sectionProps.value.endpoint
  if (!endpointRaw) {
    rows.value = []
    error.value = '分区未声明 endpoint'
    return
  }
  loading.value = true
  error.value = ''
  try {
    const request = buildRemoteTableRequest({
      endpoint: endpointRaw,
      query: sectionProps.value.query,
      paramsFromContext: paramsFromContext.value,
      objectId: props.objectId,
      parentData: props.parentData,
      viewContext
    })
    const { version, path } = splitEndpoint(request.endpoint)
    const namespace = version === 'v2' ? apiV2 : (version === 'root' ? apiRoot : apiV1)
    const result = await namespace.get(path, { params: request.params })
    if (result && result.success === false) {
      error.value = result.message || '加载失败'
      rows.value = []
      return
    }
    rows.value = extractRemoteRows(result).rows
  } catch (e) {
    error.value = String(e?.message || e)
    rows.value = []
  } finally {
    loading.value = false
  }
}

watch(
  () => [
    props.objectId,
    sectionProps.value.endpoint,
    JSON.stringify(sectionProps.value.query || {}),
    viewContext?.contextKey
  ],
  () => { load() }
)

onMounted(load)
</script>

<style scoped>
.rts {
  padding: 4px 0;
}
.rts-loading {
  padding: 8px 0;
}
</style>
