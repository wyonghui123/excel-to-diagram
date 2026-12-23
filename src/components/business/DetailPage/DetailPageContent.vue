<template>
  <div class="detail-page" :class="{ 'detail-page--standalone': standalone }">
    <div v-if="loading" class="dp-loading">
      <AppIcon name="refresh" size="24" class="spin" />
      <span>加载中...</span>
    </div>

    <div v-else-if="error" class="dp-error">
      <AppIcon name="warning" size="24" />
      <p>{{ error }}</p>
      <AppButton variant="primary" size="sm" @click="$emit('refresh')">重试</AppButton>
    </div>

    <div v-else-if="!data" class="dp-empty">
      <AppIcon name="warning" size="24" />
      <p>未找到数据</p>
    </div>

    <div v-else class="dp-content">
      <!-- [2026-10-21 自解释说明] 「这是什么」说明横幅。
           只读面（party_internal / org_legal_entity）的对象名是技术口径，
           用户单看字段无法判断这是自家公司还是外部单位 → 详情页顶部给一句业务语言说明。
           文案由 YAML 的 ui_view_config.detail.description 提供，缺省不渲染。 -->
      <div v-if="detailDescription" class="dp-self-note">
        <AppIcon name="info" size="sm" />
        <span>{{ detailDescription }}</span>
      </div>
      <!-- [OM-UI-P0 2026-12-19] 历史时点只读横幅：写动作已隐藏或拦截，此处显式提示 -->
      <div v-if="viewReadonly" class="dp-readonly-note">
        <AppIcon name="info" size="sm" />
        <span>当前为历史时点只读视图，不可执行写操作</span>
      </div>
      <slot name="default" :data="data" />
      <ObjectPage
        v-if="!$slots.default && metaLoaded"
        ref="objectPageRef"
        :title="drawerTitle"
        :subtitle="dataSubtitle"
        :status="standalone ? '' : dataStatus"
        :status-type="dataStatusType"
        :show-back-button="false"
        :sections="sections"
        :form-data="data"
        :field-definitions="fieldDefinitions"
        :cascade-fields="cascade.cascadeFields?.value"
        :is-cascade-field="cascade.isCascadeField"
        :get-cascade-parent="cascade.getParentField"
        :actions="actions"
        :editing="editing"
        :saving="saving"
        :auto-load-meta="true"
        :object-type="objectType"
        :object-id="objectId"
        :card-size="'sm'"
        :loading="false"
        size="sm"
        :hide-header="hideHeader"
        @tab-change="$emit('tab-change', $event)"
        @field-update="$emit('field-update', $event)"
        @field-display-update="$emit('field-display-update', $event)"
        @out-mapping="$emit('out-mapping', $event)"
        @update:editing="$emit('update:editing', $event)"
        @action="$emit('action', $event)"
        @row-action="$emit('row-action', $event)"
      >
        <template v-for="section in sections" :key="section.key" #[`section-${section.key}`]="sectionData">
          <RuleTracePanel
            v-if="section.key === 'rule_trace'"
            :object-type="objectType"
            :record-id="objectId"
            :scenarios="ruleTraceConfig.scenarios || []"
            :codes="ruleTraceConfig.codes || []"
          />
          <AmountBreakdownPanel
            v-else-if="section.key === 'amount_trace'"
            :object-type="objectType"
            :record-id="objectId"
            @recalculated="$emit('refresh')"
          />
          <AttachmentSection
            v-else-if="section.key === 'attachments'"
            :object-type="objectType"
            :object-id="objectId"
            :section="section"
          />
          <!-- B6-T6 通用工单消息时间线 -->
          <CaseMessageTimeline
            v-else-if="section.panelType === 'case_messages' || section.type === 'case_messages' || section.key === 'messages'"
            :case-id="objectId"
            @changed="$emit('refresh')"
          />
          <!-- B6-T8 知识文章反馈聚合 -->
          <ArticleFeedbackPanel
            v-else-if="section.panelType === 'kb_feedback' || section.type === 'kb_feedback' || section.key === 'feedback'"
            :article-id="objectId"
          />
          <!-- P2-16 在保只读提示（YAML detail.warranty_hint 声明驱动） -->
          <WarrantyHintBanner
            v-else-if="section.key === 'warranty_hint'"
            :object-type="objectType"
            :object-id="objectId"
          />
          <!-- 售后 T10 通用举证侧栏（元数据驱动：接口与枚举由 tab.props + BO 声明下发） -->
          <CaseEvidencePanel
            v-else-if="section.panelType === 'case_evidence' || section.type === 'case_evidence'"
            :case-id="objectId"
            :config="section.props || {}"
            @changed="$emit('refresh')"
          />
          <!-- 售后 T10 知识推荐与反馈侧栏（元数据驱动） -->
          <CaseKnowledgePanel
            v-else-if="section.panelType === 'case_knowledge' || section.type === 'case_knowledge'"
            :case-id="objectId"
            :config="section.props || {}"
          />
          <!-- Always render slot if provided by parent -->
          <slot v-else :name="`section-${section.key}`" :data="data" />
        </template>
      </ObjectPage>
      <div v-if="docFlowMatched" class="dp-doc-flow">
        <div class="dp-doc-flow__header">
          <h4 class="dp-doc-flow__title">单据流追溯</h4>
          <div class="dp-doc-flow__actions">
            <!-- [S9-5 U2-03] append 入口：仅已保存单据可追加，目标头固定/只读，未保存禁用并说明原因 -->
            <DocFlowDeriveLauncher
              show-entry
              direction="append"
              :object-type="objectType"
              :target-bo="objectType"
              :target-id="objectId"
              :target-data="data"
              :target-saved="appendTargetSaved"
              :target-dirty="editing"
              :disabled-reason="viewReadonly ? '当前为历史时点只读视图，不可执行写操作' : ''"
              label="追加/拉上游"
              size="xs"
            />
            <!-- [S9 T4] 调整/逆向/退货入口：写能力由上层 capability/权限驱动，默认只读 -->
            <AppButton
              data-test="doc-flow-adjust-toggle"
              variant="secondary"
              size="xs"
              @click="adjustVisible = !adjustVisible"
            >{{ adjustVisible ? '收起调整预检' : '调整/逆向退货' }}</AppButton>
          </div>
        </div>
        <DocFlowTracePanel :object-type="objectType" :record-id="objectId" />
        <DocFlowAdjustPanel
          v-if="adjustVisible"
          :object-type="objectType"
          :object-id="objectId"
          :write-enabled="effectiveDocFlowWriteEnabled"
          :write-disabled-reason="effectiveDocFlowWriteDisabledReason"
          :allowed-rule-ids="docFlowAllowedRuleIds"
        />
      </div>
      <div v-if="!$slots.default && !metaLoaded" class="dp-loading-inline">
        <AppIcon name="refresh" size="16" class="spin" />
        <span>加载配置中...</span>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { AppButton } from '@/components/ui/AppButton'
import { AppIcon } from '@/components/ui/AppIcon'
import { ObjectPage } from '@/components/business/ObjectPage'
import RuleTracePanel from '@/components/business/RuleTrace/RuleTracePanel.vue'
import AmountBreakdownPanel from '@/components/business/AmountTrace/AmountBreakdownPanel.vue'
import AttachmentSection from '@/components/business/ObjectPage/AttachmentSection.vue'
import DocFlowTracePanel from '@/components/business/DocFlow/DocFlowTracePanel.vue'
import DocFlowAdjustPanel from '@/components/business/DocFlow/DocFlowAdjustPanel.vue'
import DocFlowDeriveLauncher from '@/components/business/DocFlow/derive/DocFlowDeriveLauncher.vue'
import CaseMessageTimeline from '@/components/business/HelpCenter/CaseMessageTimeline.vue'
import ArticleFeedbackPanel from '@/components/business/HelpCenter/ArticleFeedbackPanel.vue'
import WarrantyHintBanner from '@/components/business/WarrantyHint/WarrantyHintBanner.vue'
import CaseEvidencePanel from '@/components/business/HelpCenter/CaseEvidencePanel.vue'
import CaseKnowledgePanel from '@/components/business/HelpCenter/CaseKnowledgePanel.vue'

// 共享内容体：drawer 与 standalone 两种外壳复用同一套状态分支 / 默认 slot /
// ObjectPage / section-* 插槽覆盖 / 单据流追溯面板。
const props = defineProps({
  standalone: { type: Boolean, default: false },
  loading: { type: Boolean, default: false },
  error: { type: [String, Object], default: null },
  data: { type: Object, default: null },
  metaLoaded: { type: Boolean, default: false },
  detailDescription: { type: String, default: '' },
  drawerTitle: { type: String, default: '' },
  dataSubtitle: { type: String, default: '' },
  dataStatus: { type: String, default: '' },
  dataStatusType: { type: String, default: 'default' },
  hideHeader: { type: Boolean, default: false },
  sections: { type: Array, default: () => [] },
  fieldDefinitions: { type: Object, default: () => ({}) },
  cascade: { type: Object, required: true },
  actions: { type: Array, default: () => [] },
  editing: { type: Boolean, default: false },
  saving: { type: Boolean, default: false },
  objectType: { type: String, required: true },
  objectId: { type: [String, Number], required: true },
  ruleTraceConfig: { type: Object, default: () => ({}) },
  docFlowMatched: { type: Boolean, default: false },
  docFlowWriteEnabled: { type: Boolean, default: false },
  docFlowWriteDisabledReason: {
    type: String,
    default: '当前环境未开启单据流调整写操作（由后端能力/权限控制），仅提供只读预览。'
  },
  docFlowAllowedRuleIds: { type: Array, default: null },
  viewReadonly: { type: Boolean, default: false }
})

defineEmits([
  'refresh',
  'update:editing',
  'tab-change',
  'field-update',
  'field-display-update',
  'out-mapping',
  'action',
  'row-action'
])

// 透出 ObjectPage 实例，父组件继续通过 objectPageRef 访问 refreshAllSections /
// visibleActions / hasChildUnsavedChanges 等既有方法。
const objectPageRef = ref(null)
defineExpose({ objectPageRef })

const adjustVisible = ref(false)
const effectiveDocFlowWriteEnabled = computed(() => (
  props.docFlowWriteEnabled === true && props.viewReadonly !== true
))
const effectiveDocFlowWriteDisabledReason = computed(() => {
  if (props.viewReadonly) return '当前为历史时点只读视图，不可执行写操作'
  return props.docFlowWriteDisabledReason
})

// [S9-5 U2-03] append 已保存判定：已落库（有对象 id / 数据）且非编辑态才允许追加
const appendTargetSaved = computed(() => {
  if (props.editing) return false
  if (props.objectId === '' || props.objectId === null || props.objectId === undefined) return false
  return !!props.data
})
</script>

<style scoped lang="scss">
.detail-page {
  /* [FIX 2026-06-20] flex:1 替代 height:100% */
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.dp-loading,
.dp-error,
.dp-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--spacing-sm);
  padding: 60px var(--spacing-lg);
  color: var(--color-text-secondary);
  font-size: 14px;

  p {
    margin: 0;
    color: var(--color-text-tertiary);
  }
}

/* [2026-10-21 自解释说明] 「这是什么」说明横幅：中性底 + 左侧信息图标，
   不抢主内容焦点，但一眼可读。 */
.dp-self-note {
  display: flex;
  align-items: flex-start;
  gap: var(--spacing-sm);
  margin: 0 var(--spacing-md) var(--spacing-sm);
  padding: var(--spacing-sm) var(--spacing-md);
  border-radius: var(--radius-sm, 6px);
  background: var(--color-bg-secondary, var(--color-fill-2, #f4f6f8));
  color: var(--color-text-secondary);
  font-size: 13px;
  line-height: 1.6;

  span {
    min-width: 0;
  }
}

.dp-readonly-note {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
  margin: 0 var(--spacing-md) var(--spacing-sm);
  padding: var(--spacing-xs) var(--spacing-md);
  border-radius: var(--radius-sm, 6px);
  background: var(--color-warning-light, #fdf6ec);
  color: var(--color-warning, #b88230);
  font-size: 13px;
}

.dp-content {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.dp-loading-inline {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs);
  padding: var(--spacing-md);
  color: var(--color-text-secondary);
  font-size: 13px;
}

/* [单据流 2026-11-08] 平台级追溯面板容器 */
.dp-doc-flow {
  margin: var(--spacing-md);
  padding: var(--spacing-md);
  border: 1px solid var(--color-border-light, var(--el-border-color-lighter));
  border-radius: var(--radius-sm, 6px);
}

.dp-doc-flow__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--spacing-sm);
  flex-wrap: wrap;
  margin-bottom: var(--spacing-sm);
}

.dp-doc-flow__title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.dp-doc-flow__actions {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs, 6px);
  flex-wrap: wrap;
}

.spin {
  animation: spin 1s linear infinite;
}

@keyframes spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}
</style>