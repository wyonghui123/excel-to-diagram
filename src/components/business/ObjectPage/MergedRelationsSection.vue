<template>
  <div class="op-merged-relations">
    <el-table :data="mergedRelationsData" v-loading="mergedRelationsLoading" size="small" max-height="400">
      <el-table-column label="关系类型" width="120">
        <template #default="{ row }">
          <span>{{ getRelationTypeName(row.relation_type, row.relation_type_name) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="方向" width="80">
        <template #default="{ row }">
          <span>{{ getRelationDirectionName(row.relation_direction, row.relation_direction_name) }}</span>
        </template>
      </el-table-column>
      <el-table-column prop="source_bo_name" label="源对象" min-width="180" />
      <el-table-column prop="target_bo_name" label="目标对象" min-width="180" />
      <el-table-column prop="relation_desc" label="关系描述" min-width="150" />
    </el-table>
    <div class="op-empty-state" v-if="!mergedRelationsLoading && mergedRelationsData.length === 0">
      <AppIcon name="link" size="lg" />
      <p>暂无关系数据</p>
    </div>
  </div>
</template>

<script setup>
/**
 * [拆分 2026-12-05] AssociationSection 的合并关系（merged_bo_relationships）分支。
 * 纯搬移自父组件，行为不变。
 */
import { ref, computed, watch } from 'vue'
import AppIcon from '@/components/ui/AppIcon/AppIcon.vue'
import boService from '@/services/meta/boService'

const props = defineProps({
  objectType: {
    type: String,
    default: null
  },
  objectId: {
    type: [String, Number],
    default: null
  }
})

// [FIX 2026-06-29] 前端兜底 enum 映射
//   之前后端 relationship 序列化时没 join enum_values 表, relation_type_name 总是 null
//   详情页直接显示 code (GENERATES/PULL 等) 不友好
//   这里维护一份前端 enum 映射兜底, 即使后端不返 _name 也能显示中文
//   未来后端真返回 _name 时, computed 会优先用后端的
// [FIX 2026-06-29 v2] relation_direction 没有 enum 表
//   业务约定: PUSH=推送 / PULL=拉取, 直接映射 (这两个是常量)
const RELATION_TYPE_NAME_MAP = Object.freeze({
  GENERATES: '生成',
  UPDATES: '更新',
  TRIGGERS: '触发',
  REFERENCES: '引用'
})
const RELATION_DIRECTION_NAME_MAP = Object.freeze({
  PUSH: '推送',
  PULL: '拉取'
})

function getRelationTypeName(typeCode, typeName) {
  // [FIX V015e 2026-07-10] 兜底清洗历史脏 enum code (legacy_null / null 字符串等)
  //   原 BUG: 数据库早期导入数据时, 后端对空 relation_type 写了字符串 'legacy_null' 占位.
  //     详情页 getRelationTypeName 走 RELATION_TYPE_NAME_MAP[typeCode] 找不到,
  //     fallback 到 typeCode || '' → 直接显示 'legacy_null'.
  //   修复: 把 sentinel 值映射为 '-' (与空值/列表页保持一致).
  const isLegacyNull = (v) => {
    if (v == null) return false
    const s = String(v).trim().toLowerCase()
    return s === 'null' || s === 'undefined' || s === 'none' || s === 'n/a' || s === 'na' ||
           /^legacy[_\s-]*null$/.test(s)
  }
  if (isLegacyNull(typeCode) || isLegacyNull(typeName)) return '-'
  return typeName || RELATION_TYPE_NAME_MAP[typeCode] || typeCode || ''
}
function getRelationDirectionName(dirCode, dirName) {
  // 同 V015e: 兜底清洗 legacy_null
  const isLegacyNull = (v) => {
    if (v == null) return false
    const s = String(v).trim().toLowerCase()
    return s === 'null' || s === 'undefined' || s === 'none' || s === 'n/a' || s === 'na' ||
           /^legacy[_\s-]*null$/.test(s)
  }
  if (isLegacyNull(dirCode) || isLegacyNull(dirName)) return '-'
  return dirName || RELATION_DIRECTION_NAME_MAP[dirCode] || dirCode || '-'
}

const hasRealObjectId = computed(() => {
  const id = props.objectId
  if (id == null || id === '' || id === 'new') return false
  const numId = Number(id)
  return !isNaN(numId) && numId > 0
})

const mergedRelationsData = ref([])
const mergedRelationsLoading = ref(false)
let _mergedLoadVersion = 0

async function loadMergedRelationships() {
  if (!props.objectId) return
  // [GUARD 2026-06-14] 创建态 objectId='new' 拦截, 避免 source_bo_id='new' 触发后端异常
  if (!hasRealObjectId.value) {
    mergedRelationsData.value = []
    mergedRelationsLoading.value = false
    return
  }
  const version = ++_mergedLoadVersion
  mergedRelationsLoading.value = true
  try {
    const [r1, r2] = await Promise.all([
      boService.query('relationship', { page_size: 9999, source_bo_id: props.objectId }),
      boService.query('relationship', { page_size: 9999, target_bo_id: props.objectId })
    ])
    if (version !== _mergedLoadVersion) return
    const seen = new Set()
    const merged = []
    for (const r of [r1, r2]) {
      const items = r?.success ? (r.data?.items || (Array.isArray(r.data) ? r.data : [])) : []
      for (const it of items) {
        if (!seen.has(it.id)) { seen.add(it.id); merged.push(it) }
      }
    }
    mergedRelationsData.value = merged
  } catch (e) {
    console.error('[AssociationSection] loadMergedRelationships:', e)
  } finally {
    if (version === _mergedLoadVersion) {
      mergedRelationsLoading.value = false
    }
  }
}

watch(() => props.objectId, (newVal, oldVal) => {
  if (newVal === oldVal) return
  loadMergedRelationships()
}, { immediate: true })

defineExpose({ loadMergedRelationships, reload: loadMergedRelationships })
</script>

<style scoped>
.op-empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--spacing-md);
  padding: var(--spacing-xl);
  color: var(--color-text-secondary);
  text-align: center;
}

.op-merged-relations {
  padding: var(--spacing-sm) 0;
}
</style>