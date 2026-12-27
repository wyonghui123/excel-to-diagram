<template>
  <div class="op-association-section">
    <ManyToManySection
      v-if="isManyToMany"
      ref="manyToManyRef"
      :section="section"
      :object-type="objectType"
      :object-id="objectId"
      :target-type="targetType"
      :ui-config="uiConfig"
      @open-assign="emit('open-assign', $event)"
      @refresh="emit('refresh')"
      @embedded-action="handleChildEmbeddedAction"
    />

    <RelatedTasksSection
      v-else-if="isRelatedTasks"
      :object-type="objectType"
      :object-id="objectId"
    />

    <ObjectRelationsSection
      v-else-if="isObjectRelations"
      :object-type="objectType"
      :object-id="objectId"
      :config="section.relationConfig || {}"
    />

    <StageActivitySection
      v-else-if="isStageIndicator || isActivityTimeline"
      ref="stageActivityRef"
      :section="section"
      :object-type="objectType"
      :object-id="objectId"
      :mode="isStageIndicator ? 'stage' : 'timeline'"
    />

    <MergedRelationsSection
      v-else-if="isMergedRelationships"
      ref="mergedRelationsRef"
      :object-type="objectType"
      :object-id="objectId"
    />

    <PartyRelationsSection
      v-else-if="isPartyRelations"
      ref="partyRelationsRef"
      :section="section"
      :object-type="objectType"
      :object-id="objectId"
      :auth-store="authStore"
      @refresh="emit('refresh')"
    />

    <RelationAccountsSection
      v-else-if="isRelationAccounts"
      ref="relationAccountsRef"
      :section="section"
      :object-type="objectType"
      :object-id="objectId"
      :auth-store="authStore"
      @refresh="emit('refresh')"
    />

    <ApprovalProgressSection
      v-else-if="isApprovalProgress"
      ref="approvalProgressRef"
      :object-type="objectType"
      :object-id="objectId"
    />

    <TargetChangeRequestsSection
      v-else-if="isTargetChangeRequests"
      ref="targetChangeRequestsRef"
      :object-type="objectType"
      :object-id="objectId"
    />

    <AnnotationSection
      v-else-if="isAnnotation"
      ref="annotationRef"
      :section="section"
      :object-type="objectType"
      :object-id="objectId"
      @refresh="emit('refresh')"
    />

    <MetaListPage
      v-else-if="targetType && objectType && objectId && parentFieldReady"
      :ref="setMetaListRef"
      :object-type="targetType || section.association"
      :options="associationOptions"
      :initial-filters="associationFilters"
      :enable-detail="section.enableDetail !== undefined ? section.enableDetail : true"
      :enable-auto-crud="section.enableAutoCrud !== undefined ? section.enableAutoCrud : !section.readonly"
      :row-mutability="section.rowMutability || (section.readonly ? 'locked' : 'fullEditable')"
      :extra-row-actions="section.extraRowActions || null"
      :external-editing="editing ? true : null"
      :exclude-column-keys="excludedColumnKeys"
      @request-edit="$emit('request-edit')"
      @action="handleEmbeddedAction($event, props.section)"
    />

    <div v-else-if="targetType && objectType && objectId" class="op-empty-state">
      <p>加载中...</p>
    </div>

    <div v-else-if="!objectId || objectId === 'new'" class="op-empty-state">
      <AppIcon name="link" size="lg" />
      <p>保存对象后可以查看关联数据</p>
    </div>
    <div v-else class="op-empty-state">
      <AppIcon name="link" size="lg" />
      <p>缺少关联配置信息，无法加载关联数据。</p>
      <p>调试信息: assocType={{ section.assocType }}, assocName={{ section.assocName }}, objectType={{ objectType }}, objectId={{ objectId }}</p>
    </div>
  </div>
</template>

<script setup>
/**
 * [拆分 2026-12-05] 关联分区父组件：只保留分支判定与分发、共享 props/emit/expose，
 * 以及「普通关联」与空态。各业务分支已拆到同目录子组件 + composable，行为不变。
 */
import { ref, computed, shallowRef, inject, onMounted, watch } from 'vue'
import MetaListPage from '../MetaListPage/MetaListPage.vue'
import AppIcon from '@/components/ui/AppIcon/AppIcon.vue'
import boService from '@/services/meta/boService'
import metaService from '@/services/meta/metaService'
import { useCrudMessage } from '@/composables/useCrudMessage'
import { useAuthStore } from '@/stores/authStore'
import RelatedTasksSection from './RelatedTasksSection.vue'
import ObjectRelationsSection from './ObjectRelationsSection.vue'
import StageActivitySection from './StageActivitySection.vue'
import MergedRelationsSection from './MergedRelationsSection.vue'
import PartyRelationsSection from './PartyRelationsSection.vue'
import RelationAccountsSection from './RelationAccountsSection.vue'
import ApprovalProgressSection from './ApprovalProgressSection.vue'
import TargetChangeRequestsSection from './TargetChangeRequestsSection.vue'
import AnnotationSection from './AnnotationSection.vue'
import ManyToManySection from './ManyToManySection.vue'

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
  editing: {
    type: Boolean,
    default: false
  },
  uiConfig: {
    type: Object,
    default: () => ({})
  }
})

const emit = defineEmits(['request-edit', 'open-assign', 'refresh', 'embedded-action'])

const message = useCrudMessage()
const authStore = useAuthStore()

const hasRealObjectId = computed(() => {
  const id = props.objectId
  if (id == null || id === '' || id === 'new') return false
  const numId = Number(id)
  return !isNaN(numId) && numId > 0
})

function getAssociationConfig(assocName) {
  if (props.uiConfig?.associations) {
    const assocConfig = props.uiConfig.associations.find(a => a.name === assocName)
    if (assocConfig) {
      return assocConfig
    }
  }
  if (props.section.assocName === assocName || props.section.association === assocName) {
    return { target_type: props.section.association, ...props.section }
  }
  return {}
}

function getAssociationTargetType(assocName) {
  const assocConfig = props.uiConfig?.associations?.find(a => a.name === assocName)
  if (assocConfig?.target_type) return assocConfig.target_type
  if (props.section.assocName === assocName && props.section.association) return props.section.association
  const sectionConfig = getAssociationConfig(assocName)
  return sectionConfig?.target_type || ''
}

const targetType = computed(() => {
  return getAssociationTargetType(props.section.assocName)
})

// ── 分支判定：各子组件只负责渲染，分支切换仍由父组件集中控制 ──────────────
const isManyToMany = computed(() => {
  return (props.section.assocType === 'many_to_many' || props.section.assocType === 'reverse_many_to_many')
    && props.section.assocName
    && getAssociationTargetType(props.section.assocName)
    && props.objectType
    && props.objectId
})

const isMergedRelationships = computed(() => {
  return props.section.customFetcher === 'merged_bo_relationships'
})

// [K10a 2026-11-20] 通用读模型分区：任务与审批 / 关联对象
const isRelatedTasks = computed(() => props.section.customFetcher === 'related_tasks')
const isObjectRelations = computed(() => props.section.customFetcher === 'object_relations')
// [K10e 2026-11-20] 通用阶段步进 / 活动时间线
const isStageIndicator = computed(() => props.section.customFetcher === 'stage_indicator')
const isActivityTimeline = computed(() => props.section.customFetcher === 'activity_timeline')
const isPartyRelations = computed(() => {
  return props.section.customFetcher === 'party_relations'
    || props.section.customFetcher === 'org_party_relations'
})

const isAnnotation = computed(() => {
  return props.section.type === 'annotation'
})

const isRelationAccounts = computed(() => {
  return props.section.customFetcher === 'relation_accounts'
})

const isTargetChangeRequests = computed(() => {
  return props.section.customFetcher === 'target_change_requests'
})

const isApprovalProgress = computed(() => {
  return props.section.customFetcher === 'approval_progress'
})

// ── 子组件引用：refresh / load* 对外契约仍由父组件暴露并下发给子组件 ─────────
const manyToManyRef = ref(null)
const stageActivityRef = ref(null)
const mergedRelationsRef = ref(null)
const partyRelationsRef = ref(null)
const relationAccountsRef = ref(null)
const approvalProgressRef = ref(null)
const targetChangeRequestsRef = ref(null)
const annotationRef = ref(null)

// [FIX 2026-06-14] 父对象下的子对象 children 列表: 隐藏冗余的"所属产品"列
// 场景: product → version 列表, version 自带 product_name (所属产品) 列
//       但当前上下文父对象已经是 product, 该列是冗余信息
// 仅在 product → version 上下文生效, 不影响其他父子关系
const excludedColumnKeys = computed(() => {
  const parentType = props.objectType
  const childType = targetType.value || props.section.association
  if (parentType === 'product' && childType === 'version') {
    return ['product_id', 'product_name', 'product_code']
  }
  return []
})

const registerMetaListRef = inject('registerMetaListRef', null)
const metaListRef = shallowRef(null)

function setMetaListRef(el) {
  if (el && metaListRef.value !== el) {
    metaListRef.value = el
    registerMetaListRef?.(props.section.key, el)
  }
}

// [FIX2026-10-26] 子表的过滤父键不能写死 `${objectType}_id`：
//   子对象可在 schema 里用 hierarchy.parent_field 声明非常规父键
//   （如 sales_order_line.order_id）。写死约定时后端会静默忽略该过滤条件，
//   子表退化为全量行（订单详情里能看到别的订单的行）。
// [供应商分类 P0 2026-12-05] 子分区可在 child_sections 直接声明 parent_key_field
//   （如 vendor_account → vendor_category.vendor_relation_id），优先于 schema 推导。
//   parent_value_field 指定过滤值取父记录的哪个字段（默认父对象 id）；
//   如 vendor_account.id ≠ party_relation.id，必须取父记录 relation_id。
const declaredParentField = ref(props.section?.parentKeyField || '')

const declaredFilterValue = computed(() => {
  if (!props.section?.parentValueField) return null
  const value = props.section?.parentFilterValue
  return value === undefined || value === null || value === '' ? null : value
})

// 父键解析完成前不渲染子表，避免先按错误键拉一次全量数据（视觉闪一下无关行）
const parentFieldReady = ref(
  (!props.section?.parentValueField || declaredFilterValue.value !== null)
  && (!!props.section?.parentKeyField || props.section?.assocType !== 'parent_child'))

// 父记录异步加载完成后 parentFilterValue 才就绪，就绪后再挂载子表
watch(declaredFilterValue, (value) => {
  if (value !== null) parentFieldReady.value = true
})

async function resolveParentField() {
  if (declaredParentField.value || props.section?.assocType !== 'parent_child') {
    // 声明了 parent_value_field 时等父记录加载就绪（由 watch(declaredFilterValue) 放行）
    if (!props.section?.parentValueField || declaredFilterValue.value !== null) {
      parentFieldReady.value = true
    }
    return
  }
  const childType = props.section?.assocName || props.section?.association
  if (!childType) {
    parentFieldReady.value = true
    return
  }
  const res = await metaService.getSchema(childType).catch(() => null)
  const parentField = res?.success ? res.data?.hierarchy?.parent_field : ''
  if (parentField) declaredParentField.value = parentField
  parentFieldReady.value = true
}

const associationFilters = computed(() => {
  const section = props.section
  if (section.assocType === 'many_to_many' || section.assocType === 'reverse_many_to_many') {
    return {}
  }
  const parentKey = declaredParentField.value || `${props.objectType}_id`
  const filterValue = declaredFilterValue.value !== null
    ? declaredFilterValue.value
    : props.objectId
  return { [parentKey]: filterValue }
})

const associationFetcher = computed(() => {
  return (params) => {
    // [GUARD 2026-06-14] 同 manyToManyFetcher, 创建态 objectId='new' 拦截
    if (!hasRealObjectId.value) {
      return Promise.resolve({ success: true, data: { items: [], total: 0, counts: {} } })
    }
    return boService.queryAssociations(props.objectType, props.objectId, props.section.assocName, params)
  }
})

const associationOptions = computed(() => {
  const baseOptions = {
    autoLoad: true,
    pageSize: props.section.pageSize || 10
  }

  if (props.section.inlineEdit) {
    baseOptions.inlineEdit = props.section.inlineEdit
  }

  if (props.section.assocType === 'parent_child') {
    return baseOptions
  }
  return {
    ...baseOptions,
    fetcher: associationFetcher.value
  }
})

// [普通关联] 行内操作：移除后刷新本表并通知外层
async function handleEmbeddedAction({ action, row }, section) {
  emit('embedded-action', { action, row }, section)
  if (action?.key === 'remove' && row?.id) {
    try {
      const result = await boService.unassignAssociationV2(
        props.objectType,
        props.objectId,
        section.assocName,
        { association_record_id: row.id }
      )
      if (result && (result.success || result === true)) {
        message.success('已移除')
        boService._clearCache(props.objectType)
      } else {
        message.error('移除失败', result)
      }
    } catch (e) {
      console.error('[AssociationSection] unassign failed:', e)
      message.error('移除失败', e)
    }
    await refresh()
    emit('refresh')
  }
}

// 子组件（多对多）转发 embedded-action：保留原三段参数
function handleChildEmbeddedAction(payload, section) {
  emit('embedded-action', payload, section)
}

onMounted(() => {
  resolveParentField()
})

function refresh() {
  if (isPartyRelations.value) return partyRelationsRef.value?.loadPartyRelations?.()
  if (isRelationAccounts.value) return relationAccountsRef.value?.loadRelationAccounts?.()
  if (isTargetChangeRequests.value) return targetChangeRequestsRef.value?.loadTargetChangeRequests?.()
  if (isApprovalProgress.value) return approvalProgressRef.value?.loadApprovalProgress?.()
  if (isStageIndicator.value || isActivityTimeline.value) return stageActivityRef.value?.reload?.()
  if (isMergedRelationships.value) return mergedRelationsRef.value?.loadMergedRelationships?.()
  if (isAnnotation.value) return annotationRef.value?.refresh?.()
  if (isManyToMany.value) return manyToManyRef.value?.refresh?.()
  metaListRef.value?.refresh?.()
}

function loadMergedRelationships() {
  return mergedRelationsRef.value?.loadMergedRelationships?.()
}

function loadPartyRelations() {
  return partyRelationsRef.value?.loadPartyRelations?.()
}

function loadRelationAccounts() {
  return relationAccountsRef.value?.loadRelationAccounts?.()
}

function loadTargetChangeRequests() {
  return targetChangeRequestsRef.value?.loadTargetChangeRequests?.()
}

function loadApprovalProgress() {
  return approvalProgressRef.value?.loadApprovalProgress?.()
}

defineExpose({ refresh, loadMergedRelationships, loadPartyRelations, loadRelationAccounts, loadTargetChangeRequests, loadApprovalProgress })
</script>

<style scoped>
.op-association-section {
  padding: var(--spacing-sm) 0;
  min-height: 200px;
}

.op-empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--spacing-md);
  padding: var(--spacing-xl);
  color: var(--color-text-secondary);
  text-align: center;
}
</style>