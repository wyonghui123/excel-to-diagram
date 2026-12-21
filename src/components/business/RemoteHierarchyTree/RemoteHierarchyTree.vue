<template>
  <div class="rht">
    <div v-if="source.searchParam" class="rht-search">
      <AppInput
        v-model="searchQuery"
        :placeholder="source.searchPlaceholder || '搜索'"
        clearable
        size="sm"
        @update:model-value="handleSearch"
      >
        <template #prefix>
          <el-icon :size="14"><Search /></el-icon>
        </template>
      </AppInput>
    </div>

    <div class="rht-toolbar">
      <AppButton v-if="!source.flat && selectable" variant="text" size="sm" @click="handleToggleExpandAll">
        <el-icon :size="14">
          <component :is="isAllExpanded ? Fold : Expand" />
        </el-icon>
        {{ isAllExpanded ? '收起' : '展开' }}
      </AppButton>
      <AppButton v-if="selectable" variant="text" size="sm" @click="handleSelectAll">
        <el-icon :size="14"><Select /></el-icon>
        全选
      </AppButton>
      <AppButton v-if="selectable" variant="text" size="sm" @click="handleClear">
        <el-icon :size="14"><CircleClose /></el-icon>
        清空
      </AppButton>
      <AppButton variant="text" size="sm" :disabled="refreshing" @click="handleRefresh">
        <el-icon :size="14" :class="{ 'is-loading': refreshing }"><RefreshRight /></el-icon>
        刷新
      </AppButton>
    </div>

    <div class="rht-tree-container">
      <div v-if="loading" class="rht-loading">
        <el-icon class="is-loading" :size="20"><Loading /></el-icon>
        <span>加载中...</span>
      </div>
      <div v-else-if="error" class="rht-error">
        <span>{{ error }}</span>
        <el-button size="small" link type="primary" @click="loadTreeData">重试</el-button>
      </div>
      <el-tree
        v-else
        ref="treeRef"
        :key="treeKey"
        :data="treeData"
        :props="treeProps"
        node-key="id"
        :show-checkbox="selectable"
        :check-strictly="false"
        :default-expand-all="!!source.flat"
        :default-expanded-keys="expandedKeys"
        :default-checked-keys="checkedKeysFromScope"
        :expand-on-click-node="false"
        :filter-node-method="filterNodeMethod"
        :indent="source.flat ? 12 : 16"
        @check="handleCheck"
        @node-expand="handleNodeExpand"
      >
        <template #default="{ data }">
          <span class="rht-node">
            <span class="rht-node-label" :title="data.label">{{ data.label }}</span>
            <el-tag
              v-for="(badge, index) in badgesOf(data)"
              :key="index"
              class="rht-node-badge"
              size="small"
              :type="badge.type"
              disable-transitions
            >{{ badge.label }}</el-tag>
            <span v-if="!badgesOf(data).length && data.code" class="rht-node-code">
              {{ data.code }}
            </span>
          </span>
        </template>
      </el-tree>
      <div v-if="!loading && !error && !treeData.length" class="rht-empty">
        <el-empty :description="source.emptyText || '暂无数据'" :image-size="60" />
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * RemoteHierarchyTree — 通用远程多视图层级树（OM-UI-P0）。
 *
 * 数据来自服务端 tree_endpoint（声明于 hub.tree_views），组件不做对象专属分支：
 *   - 节点由服务端返回（label/code/badges/node_type/children/source_mode）
 *   - 勾选仅 emit 旧 scope-change 形状（[idsKey]/[effectiveIdsKey]/selectedIds/effectiveIds/scopeKey）
 *   - 过滤事实由 MOMP 调服务端 scope-resolve 产出，本组件不计算业务过滤
 *   - 视图切换通过 key 重挂载 + scopeIds[scopeKey] 恢复勾选
 */
import { ref, computed, watch, onMounted, nextTick, shallowRef, triggerRef, inject } from 'vue'
import {
  Search, Loading, Expand, Fold, Select, CircleClose, RefreshRight
} from '@element-plus/icons-vue'
import { apiV1, apiV2, apiRoot } from '@/utils/httpClient'
import { AppButton } from '@/components/ui/AppButton'
import { AppInput } from '@/components/ui/AppInput'
import { createScopeGuard } from '@/composables/scopeGuard'
import { buildParamsFromContext } from '@/utils/viewContextParams'
import {
  normalizeTreeNodes,
  collectAllKeys,
  collectDescendantIds,
  collectExpandableKeys,
  buildScopePayload,
  extractTreeNodes,
  splitEndpoint,
  SOURCE_MODE_LABELS
} from './treeUtils'

const props = defineProps({
  // 归一化后的 hub.tree_views[viewKey]
  source: { type: Object, required: true },
  // resolveTreeSource(view, viewContext, extra) 产出的请求参数
  params: { type: Object, default: () => ({}) },
  scopeKey: { type: String, required: true },
  // MOMP 传入 page.scopeIds，读 scopeIds[scopeKey] = { selected, effective }
  scopeIds: { type: Object, default: () => ({}) },
  // [OM-UI-P2] 只读树分区（详情历史版本树）：不可勾选，支持上下文参数注入
  readonly: { type: Boolean, default: false },
  selectable: { type: Boolean, default: true },
  paramsFromContext: { type: Object, default: null }
})

const emit = defineEmits(['scope-change', 'load', 'error'])

const viewContext = inject('hubViewContext', null)
const contextParams = computed(() => buildParamsFromContext(props.paramsFromContext, viewContext))
const expandedRoots = new Set()

const treeRef = shallowRef(null)
const treeData = shallowRef([])
const loading = ref(false)
const refreshing = ref(false)
const error = ref('')
const searchQuery = ref('')
const expandedKeys = shallowRef([])
const treeKey = ref(1)
const isAllExpanded = ref(false)
const guard = createScopeGuard()

const treeProps = computed(() => ({ label: 'label', children: 'children' }))

function badgesOf(data) {
  const raw = data?.badges
  if (!Array.isArray(raw) || !raw.length) return []
  return raw.map((item) => {
    if (item && typeof item === 'object') {
      return {
        label: item.label ?? item.value ?? '',
        type: item.type || item.tag_type || 'info'
      }
    }
    return { label: String(item), type: 'info' }
  }).filter((b) => b.label !== '')
}

function requestTree(rootId) {
  const endpoint = splitEndpoint(props.source.treeEndpoint)
  const namespace = endpoint.version === 'v2'
    ? apiV2
    : (endpoint.version === 'root' ? apiRoot : apiV1)
  const method = String(props.source.method || 'get').toLowerCase()
  const params = { ...(props.params || {}), ...(contextParams.value || {}) }
  if (rootId !== undefined && rootId !== null && props.source.rootParam) {
    params[props.source.rootParam] = rootId
  }
  if (method === 'post') return namespace.post(endpoint.path, params)
  if (method === 'put') return namespace.put(endpoint.path, params)
  return namespace.get(endpoint.path, { params })
}

async function loadTreeData() {
  if (!props.source?.treeEndpoint) {
    treeData.value = []
    error.value = '未声明树端点'
    return
  }
  loading.value = true
  error.value = ''
  expandedRoots.clear()
  try {
    const result = await requestTree()
    if (result && result.success === false) {
      error.value = result.message || '加载失败'
      treeData.value = []
      emit('error', { message: error.value, code: result.code || result.businessCode || '' })
      return
    }
    const { nodes, meta } = extractTreeNodes(result)
    const normalized = normalizeTreeNodes(nodes, {
      nodeIdField: props.source.nodeIdField,
      parentField: props.source.parentField,
      labelField: props.source.labelField,
      codeField: props.source.codeField
    })
    treeData.value = normalized
    treeKey.value++
    const selectedKeys = (props.scopeIds?.[props.scopeKey]?.selected || [])
    expandedKeys.value = collectExpandableKeys(normalized, selectedKeys)
    emit('load', {
      nodes: normalized,
      meta,
      sourceMode: meta?.source_mode || meta?.sourceMode || '',
      sourceModeLabel: SOURCE_MODE_LABELS[meta?.source_mode || meta?.sourceMode] || '',
      raw: meta
    })
  } catch (e) {
    error.value = String(e?.message || e)
    treeData.value = []
    emit('error', { message: error.value, code: '' })
  } finally {
    loading.value = false
  }
}

function emitScope(selected, effective) {
  emit('scope-change', buildScopePayload(props.scopeKey, selected, effective))
}

function handleCheck() {
  if (guard.active()) return
  if (!treeRef.value) return
  const checkedNodes = treeRef.value.getCheckedNodes?.(false, false) || []
  const selected = checkedNodes.map((n) => n.data?.originalId ?? n.id)
  const effective = new Set(selected)
  checkedNodes.forEach((n) => {
    collectDescendantIds(n.data || n).forEach((id) => effective.add(id))
  })
  emitScope(selected, [...effective])
}

const checkedKeysFromScope = computed(() => {
  const scope = props.scopeIds?.[props.scopeKey]
  const ids = scope?.selected?.length ? scope.selected : (scope?.effective || [])
  if (!ids.length) return []
  const idSet = new Set(ids.map(String))
  const keys = []
  ;(function walk(list) {
    for (const n of list || []) {
      if (idSet.has(String(n.originalId ?? n.id))) keys.push(n.id)
      if (n.children?.length) walk(n.children)
    }
  })(treeData.value)
  return keys
})

watch(checkedKeysFromScope, (newKeys) => {
  nextTick(async () => {
    if (!treeRef.value) return
    guard.enter()
    treeRef.value.setCheckedKeys(newKeys)
    await nextTick(); await nextTick()
    guard.exit()
  })
})

/**
 * [OM-UI-P1] root_id 懒加载：展开未加载子级且节点声明 child_count>0 时按 root_param 拉取子树并挂载。
 * 服务端首屏返回完整树时不触发（children 已有值）。
 */
async function handleNodeExpand(data) {
  if (!props.source?.rootParam || !data) return
  const nodeId = data.originalId ?? data.id
  if (nodeId === undefined || nodeId === null) return
  const key = String(nodeId)
  if (Array.isArray(data.children) && data.children.length) return
  if (expandedRoots.has(key)) return
  const childCount = Number(data.child_count ?? data.childCount ?? 0)
  if (childCount <= 0) return
  expandedRoots.add(key)
  try {
    const result = await requestTree(nodeId)
    if (!result || result.success === false) return
    const { nodes } = extractTreeNodes(result)
    const normalized = normalizeTreeNodes(nodes, {
      nodeIdField: props.source.nodeIdField,
      parentField: props.source.parentField,
      labelField: props.source.labelField,
      codeField: props.source.codeField
    })
    if (normalized.length) {
      data.children = normalized
      triggerRef(treeData)
    }
  } catch (e) {
    expandedRoots.delete(key)
  }
}

function handleSearch(query) {
  treeRef.value?.filter(query)
}
function filterNodeMethod(value, data) {
  if (!value) return true
  const kw = String(value).toLowerCase()
  return String(data.label || '').toLowerCase().includes(kw)
    || String(data.code || '').toLowerCase().includes(kw)
}

function setAllExpanded(expanded) {
  if (!treeRef.value?.store) return
  const nodesMap = treeRef.value.store.nodesMap || {}
  Object.values(nodesMap).forEach((node) => {
    if (node.childNodes?.length) node.expanded = expanded
  })
}
function handleToggleExpandAll() {
  if (isAllExpanded.value) {
    expandedKeys.value = []
    setAllExpanded(false)
  } else {
    const keys = []
    ;(function walk(nodes) {
      for (const n of nodes || []) {
        if (n.children?.length) { keys.push(n.id); walk(n.children) }
      }
    })(treeData.value)
    expandedKeys.value = [...keys]
    setAllExpanded(true)
  }
  isAllExpanded.value = !isAllExpanded.value
}

async function handleSelectAll() {
  if (!treeData.value.length) return
  guard.enter()
  treeRef.value?.setCheckedKeys(collectAllKeys(treeData.value))
  await nextTick(); await nextTick()
  guard.exit()
  handleCheck()
}

async function handleClear() {
  guard.enter()
  treeRef.value?.setCheckedKeys([])
  await nextTick(); await nextTick()
  guard.exit()
  emitScope([], [])
}

async function handleRefresh() {
  if (refreshing.value) return
  refreshing.value = true
  try { await loadTreeData() } finally { refreshing.value = false }
}

watch(
  () => [
    props.source?.treeEndpoint,
    props.source?.method,
    JSON.stringify(props.params || {}),
    contextParams.value ? JSON.stringify(contextParams.value) : ''
  ],
  () => { loadTreeData() }
)

onMounted(loadTreeData)

defineExpose({
  clear: handleClear,
  loadTreeData,
  handleSelectAll,
  _test: {
    get treeData() { return treeData.value },
    get nodeCount() { return treeData.value?.length || 0 },
    get checkedKeys() { return treeRef.value?.getCheckedKeys?.() || [] }
  }
})
</script>

<style scoped>
.rht {
  display: flex;
  flex-direction: column;
  height: 100%;
}
.rht-search {
  padding: var(--spacing-xs) var(--spacing-sm);
  border-bottom: var(--border-width-thin) solid var(--color-border);
}
.rht-toolbar {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 0;
  padding: 2px var(--spacing-xs);
  border-bottom: var(--border-width-thin) solid var(--color-border);
  flex-shrink: 0;
  overflow: hidden;
}
.rht-toolbar :deep(.app-btn) {
  font-size: var(--font-size-xs);
  padding: 0 2px;
  min-width: 0;
  white-space: nowrap;
  flex-shrink: 1;
}
.rht-tree-container {
  flex: 1;
  min-height: 150px;
  overflow-y: auto;
  overflow-x: hidden;
  padding: var(--spacing-xs) 0;
  min-width: 0;
}
.rht-loading,
.rht-error,
.rht-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 16px;
  color: var(--color-text-tertiary);
  font-size: 13px;
}
.rht-node {
  display: flex;
  align-items: center;
  flex: 1;
  gap: 6px;
  overflow: hidden;
}
.rht-node-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rht-node-code {
  color: var(--color-text-tertiary);
  font-size: 12px;
  margin-left: 4px;
}
.rht-node-badge {
  flex-shrink: 0;
}
</style>
