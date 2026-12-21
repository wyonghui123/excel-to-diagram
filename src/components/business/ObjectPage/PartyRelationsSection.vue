<template>
  <div class="op-merged-relations">
    <!-- [入口 2026-10-20] 引导式新建：业务伙伴档案侧预绑对手侧，组织档案侧预绑我方侧 -->
    <div v-if="partyRelationToolbarActions.length" class="op-party-relations-toolbar">
      <AppButton
        v-for="a in partyRelationToolbarActions"
        :key="a.key"
        :variant="a.variant || 'primary'"
        @click="handlePartyRelationToolbar(a)"
      >{{ a.label }}</AppButton>
    </div>

    <el-table :data="partyRelationsData" v-loading="partyRelationsLoading" size="small" max-height="400">
      <!-- [列口径 2026-10-21] 本分区挂在「业务伙伴」档案上 ⇒ 当前对象恒为对手侧，
           「对方」列恒显示我方组织，词义与业务词「对方企业」打架且与归属法人撞脸。
           改为绝对口径：首列直接叫「我方组织」（= party1 侧的组织身份），
           删掉零信息量的「方向」列（本分区恒为对手侧）。组织名下补 org 编码副标题，
           与「归属法人」区分（同名时也能看出是两条不同 org 记录）。
           我方组织与归属法人相邻（与 party_relation.yaml 的「我方信息」分组同序）。
           [组织侧 2026-10-21] 分区改挂组织档案时本对象即我方组织，首列换成「业务伙伴」，
           否则该列整列重复显示当前对象、零信息量。 -->
      <el-table-column v-if="!isOrgPartyRelations" label="我方组织" min-width="200">
        <template #default="{ row }">
          <div class="op-relation-cell">
            <!-- [2026-10-22] 改用 FkLinkField：与列表/详情一致可跳；
                 落点口径由后端 {field}_link_object_type / {field}_link_id 下发。 -->
            <FkLinkField
              :value="row.party1_id"
              :display-value="row._selfOrgName || row.party1_id_display || ''"
              target-object-type="party_internal"
              :link-object-type="row.party1_id_link_object_type"
              :link-id="row.party1_id_link_id"
              target-object-label="我方组织"
            />
            <span v-if="row._selfOrgCode" class="op-relation-cell__code">{{ row._selfOrgCode }}</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column v-else label="业务伙伴" min-width="200">
        <template #default="{ row }">
          <FkLinkField
            :value="row.party2_id"
            :display-value="row.party2_id_display || ''"
            target-object-type="party_archive"
            :link-object-type="row.party2_id_link_object_type"
            :link-id="row.party2_id_link_id"
            target-object-label="业务伙伴"
          />
        </template>
      </el-table-column>
      <el-table-column label="归属法人" min-width="200">
        <template #default="{ row }">
          <div class="op-relation-cell">
            <FkLinkField
              :value="row.le_org_id"
              :display-value="row.le_org_id_display || ''"
              target-object-type="org_legal_entity"
              :link-object-type="row.le_org_id_link_object_type"
              :link-id="row.le_org_id_link_id"
              target-object-label="归属法人"
            />
            <span v-if="row._leOrgCode" class="op-relation-cell__code">{{ row._leOrgCode }}</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="角色" width="100">
        <template #default="{ row }">
          <span>{{ ROLE_LABEL[row.role] || row.role || '-' }}</span>
        </template>
      </el-table-column>
      <el-table-column label="业务伙伴组" min-width="150">
        <template #default="{ row }">
          <FkLinkField
            :value="row.group_id"
            :display-value="row.group_id_display || ''"
            target-object-type="party_group"
            :link-object-type="row.group_id_link_object_type"
            :link-id="row.group_id_link_id"
            target-object-label="业务伙伴组"
          />
        </template>
      </el-table-column>
      <el-table-column label="状态" width="90">
        <template #default="{ row }">
          <span>{{ STATUS_LABEL[row.status] || row.status || '-' }}</span>
        </template>
      </el-table-column>
    </el-table>
    <div class="op-empty-state" v-if="!partyRelationsLoading && partyRelationsData.length === 0">
      <AppIcon name="link" size="lg" />
      <p>暂无往来关系</p>
    </div>

    <!-- [2026-10-20] 显式传标题：本入口为预绑对手侧必传 entityData，MetaDialog 的
         新增/编辑判态（entityData 是否为空）会因此误判为编辑，故不依赖该判态。 -->
    <MetaDialog
      :visible="partyRelationFormVisible"
      :meta="partyRelationMeta"
      :entity-data="partyRelationEntityData"
      :title="partyRelationDialogTitle"
      :saving="partyRelationSaving"
      :field-dependencies="partyRelationFieldDependencies"
      :z-index="9990"
      @close="handlePartyRelationDialogClose"
      @save="handlePartyRelationSave"
      @update:visible="partyRelationFormVisible = $event"
    />
  </div>
</template>

<script setup>
/**
 * [拆分 2026-12-05] AssociationSection 的往来关系（party_relations / org_party_relations）分支。
 * 查询/预绑/保存逻辑仍在 usePartyRelations（纯搬移），此处只做渲染与生命周期触发。
 */
import { computed, watch } from 'vue'
import AppIcon from '@/components/ui/AppIcon/AppIcon.vue'
import AppButton from '@/components/ui/AppButton/AppButton.vue'
import FkLinkField from '../FkLinkField/FkLinkField.vue'
import MetaDialog from '../MetaDialog.vue'
import metaService from '@/services/meta/metaService'
import boService from '@/services/meta/boService'
import { can } from '@/services/domain/P02/permissionService'
import { useCrudMessage } from '@/composables/useCrudMessage'
import { usePartyRelations } from './usePartyRelations'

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

const hasRealObjectId = computed(() => {
  const id = props.objectId
  if (id == null || id === '' || id === 'new') return false
  const numId = Number(id)
  return !isNaN(numId) && numId > 0
})

// [关系分区 2026-10-17] 往来关系（party_relation）分区：两侧合并口径 C。
//   不能走平台关联端点 —— associationFilters 把过滤列写死为 `{父对象类型}_id`，
//   父对象是 party 时会得 `party_id`，而 party_relation 的列是 party1_id/party2_id。
//   故在此做两次查询（party1_id = 本 id / party2_id = 本 id）后按 id 合并去重。
//   同一行不会两侧都命中（party1_id 恒为我方侧、party2_id 为对手侧），去重只为防御。
// [列口径 2026-10-21] 表内不再展示「本对象站哪一侧」：本分区只挂在业务伙伴档案上，
//   那一侧恒为对手侧 ⇒ 该列零信息量。首列改为「我方组织」（party1 侧的组织身份）。
const {
  isOrgPartyRelations,
  ROLE_LABEL,
  STATUS_LABEL,
  partyRelationsData,
  partyRelationsLoading,
  loadPartyRelations,
  partyRelationFormVisible,
  partyRelationEntityData,
  partyRelationSaving,
  partyRelationToolbarActions,
  partyRelationDialogTitle,
  partyRelationMeta,
  partyRelationFieldDependencies,
  handlePartyRelationToolbar,
  handlePartyRelationDialogClose,
  handlePartyRelationSave
} = usePartyRelations({
  props,
  emit,
  message,
  metaService,
  boService,
  can,
  authStore: props.authStore,
  hasRealObjectId
})

watch(() => props.objectId, (newVal, oldVal) => {
  if (newVal === oldVal) return
  loadPartyRelations()
}, { immediate: true })

defineExpose({ loadPartyRelations, reload: loadPartyRelations })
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

.op-party-relations-toolbar {
  display: flex;
  justify-content: flex-end;
  gap: var(--spacing-sm);
  margin-bottom: var(--spacing-sm);
}

/* [列口径 2026-10-21] 组织名 + org 编码副标题：两列都是组织名时靠编码区分 */
.op-relation-cell {
  display: flex;
  flex-direction: column;
  line-height: 1.35;
}

.op-relation-cell__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.op-relation-cell__code {
  color: var(--color-text-secondary);
  font-size: var(--font-size-xs);
}
</style>