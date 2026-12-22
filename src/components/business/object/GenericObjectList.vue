<template>
  <div class="generic-object-list">
    <MetaListPage
      ref="metaListRef"
      :object-type="objectType"
      :options="listOptions"
      :initial-filters="initialFilters"
      :enable-detail="enableDetail"
      :enable-auto-crud="enableAutoCrud"
      :extra-batch-actions="extraBatchActions"
  :cell-renderers="true"
      @detail="(payload) => $emit('detail', payload)"
      @row-dblclick="handleRowDblClick"
      @batch-action="handleBatchAction"
    >
      <template v-for="(_, slotName) in $slots" :key="slotName" #[slotName]="slotProps">
        <slot :name="slotName" v-bind="slotProps" />
      </template>
    </MetaListPage>

    <!-- [S9-5 U2] 灰度开关：开启走新 Launcher/Workbench；关闭保留旧首规则面板 -->
    <template v-if="workbenchEnabled">
      <DocFlowDeriveLauncher
        v-model="deriveVisible"
        direction="push"
        :object-type="objectType"
        :source-bo="objectType"
        :selected-ids="derivePreselected"
        @rules-change="onRulesChange('push', $event)"
        @done="refreshList"
      />
      <DocFlowDeriveLauncher
        v-model="pullVisible"
        direction="pull"
        :object-type="objectType"
        :target-bo="objectType"
        @rules-change="onRulesChange('pull', $event)"
        @done="refreshList"
      />
    </template>
    <DocFlowDerivePanel
      v-else-if="docFlowRule"
      v-model="deriveVisible"
      :rule-id="deriveRuleId"
      :rule-label="deriveRuleLabel"
      :preselected-ids="derivePreselected"
      @done="refreshList"
    />
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { MetaListPage } from '@/components/business/MetaListPage'
import DocFlowDerivePanel from '@/components/business/DocFlow/DocFlowDerivePanel.vue'
import DocFlowDeriveLauncher from '@/components/business/DocFlow/derive/DocFlowDeriveLauncher.vue'
import { resolveBlockedReason } from '@/components/business/DocFlow/derive/deriveGuards'
import { listRules } from '@/services/domain/X1/docFlowService'
import { isFeatureEnabled } from '@/utils/featureFlags'

defineOptions({ name: 'GenericObjectList' })

const props = defineProps({
  objectType: {
    type: String,
    required: true
  },
  pageSize: {
    type: Number,
    default: 20
  },
  debug: {
    type: Boolean,
    default: false
  },
  enableDetail: {
    type: Boolean,
    default: true
  },
  enableAutoCrud: {
    type: Boolean,
    default: true
  },
  // [B6-T9 2026-12-15] 菜单声明下发的预设视图配置（page_config.initial_filters）
  pageConfig: {
    type: Object,
    default: () => ({})
  }
})

defineEmits(['detail'])

const metaListRef = ref(null)

const listOptions = computed(() => ({
  autoLoad: true,
  pageSize: props.pageConfig?.page_size || props.pageSize,
  debug: props.debug
}))

// 预设视图筛选（菜单数据 → 列表初始过滤；前端不出现域/类型码硬编码）
const initialFilters = computed(() => {
  const filters = props.pageConfig?.initial_filters
  return filters && typeof filters === 'object' ? filters : {}
})

// [FIX 2026-06-29] 行双击触发 detail action (与点击 detail 按钮行为一致)
//   - Spec: docs/specs/useMetaList-refactor/spec-base-v1.0.0.md #15
//   - Batch2 Agent dd01708 在 MetaListPage 加了 emit, 但 4 个 consumer 都没监听
function handleRowDblClick({ row }) {
  if (!row) return
  metaListRef.value?.onRowAction?.({ action: { key: 'detail' }, row })
}

// [单据流 2026-11-08] 通用派生入口：规则来自服务端（source_bo 命中当前列表才显示按钮），
//   前端不硬编码规则名 / BO 名。
const docFlowRules = ref([])
const deriveVisible = ref(false)
const deriveRuleId = ref('')
const deriveRuleLabel = ref('')
const derivePreselected = ref([])

const docFlowRule = computed(
  () => docFlowRules.value.find((rule) => rule.source_bo === props.objectType) || null,
)

// [S9-5 U2] 工作台开关（默认关 = 旧路径）；开启后入口由 effective DTO 权限/阻断控制
const workbenchEnabled = isFeatureEnabled('docFlowWorkbench')
const pullVisible = ref(false)
const pushRules = ref([])
const pullRules = ref([])

const hasPushDocFlow = computed(
  () => pushRules.value.some((rule) => !resolveBlockedReason(rule, 'push')),
)
const hasPullDocFlow = computed(
  () => pullRules.value.some((rule) => !resolveBlockedReason(rule, 'pull')),
)

const extraBatchActions = computed(() => {
  if (workbenchEnabled) {
    const actions = []
    if (hasPushDocFlow.value) {
      actions.push({ key: 'doc_flow_derive', label: '生成下游单据', variant: 'primary' })
    }
    if (hasPullDocFlow.value) {
      actions.push({ key: 'doc_flow_pull', label: '从上游拉单' })
    }
    return actions
  }
  return docFlowRule.value
    ? [{ key: 'doc_flow_derive', label: '生成下游单据', variant: 'primary' }]
    : []
})

function onRulesChange(direction, rules) {
  if (direction === 'push') pushRules.value = rules || []
  else pullRules.value = rules || []
}

async function loadDocFlowRules() {
  try {
    const data = await listRules({})
    docFlowRules.value = data.rules || []
  } catch (error) {
    docFlowRules.value = []
  }
}

function openDerivePanel(ids) {
  if (!docFlowRule.value) return
  deriveRuleId.value = docFlowRule.value.rule_id
  deriveRuleLabel.value = '生成下游单据'
  derivePreselected.value = ids || []
  deriveVisible.value = true
}

function handleBatchAction(payload) {
  const key = payload?.action?.key
  if (key === 'doc_flow_derive') {
    if (workbenchEnabled) {
      derivePreselected.value = payload.selectedIds || []
      deriveVisible.value = true
    } else {
      openDerivePanel(payload.selectedIds || [])
    }
    return
  }
  if (workbenchEnabled && key === 'doc_flow_pull') {
    pullVisible.value = true
  }
}

function refreshList() {
  metaListRef.value?.refresh?.()
}

onMounted(() => {
  if (!workbenchEnabled) loadDocFlowRules()
})

defineExpose({
  metaListRef
})
</script>

<style scoped>
/* [FIX 2026-10-14 分页器被顶出视口] 本容器只写了 height:100%，没声明
   display:flex —— 子元素 MetaListPage 的 `flex:1` 因此完全失效（flex 属性
   只在父为 flex 容器时生效），它退回按内容高度撑开。
   实测 360x800 业务配置页: meta-list-page 撑到 4115px、卡片列表 3958px，
   分页器被顶到 4212px 处，用户需下滚 3412px 才碰得到分页器，
   看起来像「没有分页」；PC 端同样被顶出视口 263px。
   改为 flex column + min-height:0 后约束链恢复:
   meta-list-page 614px（=容器高）→ 卡片列表自己内部滚动 → 分页器常驻底部。 */
.generic-object-list {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
}
</style>
