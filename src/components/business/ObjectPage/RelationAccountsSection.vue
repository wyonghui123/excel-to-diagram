<template>
  <!-- [B 2026-10-23] 1:1 明细面：字段组表单，不是表格。
       依据：customer_accounts.relation_id / vendor_accounts.relation_id 均为
       UNIQUE NOT NULL ⇒ 一条关系最多一条档案；表格形态（含 pageSize）是错的。
       形态对齐 SAP S/4 的角色页签字段组 / D365 CustTable 表单页签。 -->
  <template v-if="isSingletonAccount">
    <div class="op-party-relations-toolbar">
      <template v-if="singletonEditing">
        <AppButton variant="default" @click="cancelSingletonEdit">取消</AppButton>
        <AppButton variant="primary" :loading="singletonSaving" @click="saveSingleton">
          {{ singletonRecord ? '保存' : '创建' }}
        </AppButton>
      </template>
      <template v-else-if="singletonRecord">
        <AppButton variant="default" @click="startSingletonEdit">编辑</AppButton>
      </template>
      <template v-else>
        <AppButton
          v-for="a in relationAccountToolbarActions"
          :key="a.key"
          :variant="a.variant || 'primary'"
          @click="startSingletonCreate"
        >{{ a.label }}</AppButton>
      </template>
    </div>

    <div v-loading="relationAccountsLoading">
      <MetaForm
        v-if="singletonEditing"
        :fields="relationAccountFields"
        v-model="singletonDraft"
        layout="vertical"
      />
      <!-- [窄屏 2026-10-23] 写死 :column="2" 在手机抽屉里会把 label/value 挤成两半、
           右侧留大片空白 ⇒ 窄屏降为单列。口径与 DetailSection 的 ds-grid 一致。 -->
      <el-descriptions
        v-else-if="singletonRecord"
        :column="isMobile ? 1 : 2"
        border
        size="small"
      >
        <el-descriptions-item
          v-for="f in relationAccountFields"
          :key="f.key"
          :label="f.label"
        >
          <!-- [风格 2026-10-23] 枚举字段渲染 el-tag（取 enum_values.color），
               与「状态 启用」的绿色 tag 同风格；此前走纯文本，同一抽屉内两种风格。 -->
          <el-tag
            v-if="singletonIsEnumFilled(f, singletonRecord)"
            :type="singletonTagType(f, singletonRecord)"
            size="small"
          >{{ singletonDisplayValue(f, singletonRecord) }}</el-tag>
          <span v-else :class="{ 'op-singleton-value--empty': singletonIsEmpty(f, singletonRecord) }">
            {{ singletonDisplayValue(f, singletonRecord) }}
          </span>
        </el-descriptions-item>
      </el-descriptions>
      <div v-else class="op-empty-state">
        <AppIcon name="link" size="lg" />
        <p>{{ emptyRelationAccountText }}</p>
      </div>
    </div>
  </template>

  <!-- 集合面兜底（cardinality != one）：保留原表格，避免影响既有配置 -->
  <template v-else>
    <div class="op-party-relations-toolbar">
      <AppButton
        v-for="a in relationAccountToolbarActions"
        :key="a.key"
        :variant="a.variant || 'primary'"
        @click="handleRelationAccountToolbar"
      >{{ a.label }}</AppButton>
    </div>

    <el-table :data="relationAccountsData" v-loading="relationAccountsLoading" size="small" max-height="400">
      <el-table-column prop="name" label="档案名称" min-width="200" />
      <el-table-column prop="description" label="说明" min-width="200" />
      <el-table-column prop="created_at" label="创建时间" width="170" />
      <el-table-column label="操作" width="80" align="center">
        <template #default="{ row }">
          <el-button link type="primary" @click="handleRelationAccountRowAction(row)">编辑</el-button>
        </template>
      </el-table-column>
    </el-table>
    <div class="op-empty-state" v-if="!relationAccountsLoading && relationAccountsData.length === 0">
      <AppIcon name="link" size="lg" />
      <p>{{ emptyRelationAccountText }}</p>
    </div>
  </template>

  <MetaDialog
    :visible="relationAccountFormVisible"
    :meta="relationAccountMeta"
    :entity-data="relationAccountEntityData"
    :title="relationAccountDialogTitle"
    :saving="relationAccountSaving"
    :z-index="9990"
    @close="handleRelationAccountDialogClose"
    @save="handleRelationAccountSave"
    @update:visible="relationAccountFormVisible = $event"
  />
</template>

<script setup>
/**
 * [拆分 2026-12-05] AssociationSection 的客户/供应商档案（relation_accounts）分支。
 * 逻辑在 useRelationAccounts（纯搬移），此处只做渲染与生命周期触发。
 */
import AppIcon from '@/components/ui/AppIcon/AppIcon.vue'
import AppButton from '@/components/ui/AppButton/AppButton.vue'
import MetaDialog from '../MetaDialog.vue'
import MetaForm from '../MetaForm.vue'
import { useCrudMessage } from '@/composables/useCrudMessage'
import { useBreakpoints } from '@/composables/useBreakpoints'
import { useRelationAccounts } from './useRelationAccounts'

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
  // authStore 由 AssociationSection.vue（B→X 冻结名单内）注入，避免组件直接 import stores。
  authStore: {
    type: Object,
    required: true
  }
})

const emit = defineEmits(['refresh'])

const message = useCrudMessage()
const { isMobile } = useBreakpoints()

const {
  isSingletonAccount,
  relationAccountsData,
  relationAccountsLoading,
  loadRelationAccounts,
  emptyRelationAccountText,
  relationAccountToolbarActions,
  relationAccountFormVisible,
  relationAccountEntityData,
  relationAccountSaving,
  relationAccountFields,
  relationAccountMeta,
  relationAccountDialogTitle,
  handleRelationAccountToolbar,
  handleRelationAccountRowAction,
  handleRelationAccountDialogClose,
  handleRelationAccountSave,
  singletonRecord,
  singletonEditing,
  singletonDraft,
  singletonSaving,
  singletonDisplayValue,
  singletonIsEmpty,
  singletonIsEnumFilled,
  singletonTagType,
  startSingletonCreate,
  startSingletonEdit,
  cancelSingletonEdit,
  saveSingleton
} = useRelationAccounts({
  props,
  emit,
  message,
  authStore
})

defineExpose({ loadRelationAccounts, reload: loadRelationAccounts })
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

.op-party-relations-toolbar {
  display: flex;
  justify-content: flex-end;
  gap: var(--spacing-sm);
  margin-bottom: var(--spacing-sm);
}

/* [窄屏 2026-10-23] 只读态空值占位灰字，与 DetailSection.ds-value--empty 同口径 */
.op-singleton-value--empty {
  color: var(--color-text-placeholder);
}
</style>