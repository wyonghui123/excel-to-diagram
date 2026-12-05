<!--
  MetaListDialogs - MetaListPage 内置弹层（导出 / 导入 / 详情 / 删除确认）
  [2026-12-05 前端分层] 从 MetaListPage.vue 模板 667-713 行拆出。
  注意：父组件仍保留空的 `<slot name="dialogs">`，本组件作为其后的兄弟节点渲染，
  与拆分前一致——外部覆盖 #dialogs 不会隐藏内置弹层。
-->
<template>
  <ExportDialog
    :visible="showExportDialog"
    :object-type="objectType"
    :object-type-name="metaConfig?.name || ''"
    :current-count="dataLength"
    :total-count="filteredTotalCount"
    :filters="exportFilters"
    :sort-info="sortInfo"
    :default-sort="defaultSort"
    @update:visible="(v) => emit('update:showExportDialog', v)"
    @success="handleExportSuccess"
    @close="emit('update:showExportDialog', false)"
  />

  <ImportDialog
    :visible="showImportDialog"
    :object-type="objectType"
    :fields="visibleColumns"
    :import-options="importOptions"
    :context="importContext"
    @update:visible="(v) => emit('update:showImportDialog', v)"
    @success="handleImportSuccess"
    @close="emit('update:showImportDialog', false)"
  />

  <DetailPage
    v-if="enableDetailPage && showDetailDrawer && (detailCreateMode || selectedDetailId)"
    :model-value="showDetailDrawer"
    :id="selectedDetailId"
    :object-type="objectType"
    :title="detailTitle"
    :edit-mode="detailEditMode"
    :create-mode="detailCreateMode"
    :initial-data="detailCreateMode ? createInitialValues : {}"
    :show-delete="enableAutoDelete"
    @update:model-value="(v) => emit('update:showDetailDrawer', v)"
    @update:id="(v) => emit('update:selectedDetailId', v)"
    @delete="handleDetailDelete"
    @close="handleDetailClose"
    @created="handleDetailCreated"
    @saved="handleDetailSaved"
  />

  <ConfirmDialog
    v-if="enableAutoDelete"
    :model-value="showDeleteConfirm"
    :title="deleteConfirmTitle"
    :message="deleteConfirmMessage"
    :loading="deleteLoading"
    @update:model-value="(v) => emit('update:showDeleteConfirm', v)"
    @confirm="executeDelete"
  />
</template>

<script setup>
import ExportDialog from '@/components/business/ExportDialog/ExportDialog.vue'
import ImportDialog from '@/components/business/ImportDialog/ImportDialog.vue'
import { DetailPage } from '@/components/business/DetailPage'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'

defineOptions({ name: 'MetaListDialogs' })

defineProps({
  showExportDialog: Boolean,
  objectType: String,
  metaConfig: { type: Object, default: null },
  dataLength: { type: Number, default: 0 },
  filteredTotalCount: Number,
  exportFilters: { type: Object, default: () => ({}) },
  sortInfo: {},
  defaultSort: Object,
  // 以下三个为透传字段：父组件原样转交内层弹层，不做类型校验
  // （handleXxxSuccess 历史上是事件监听而非 prop；detailEditMode 在源码里是 ref(false)）
  handleExportSuccess: {},
  showImportDialog: Boolean,
  visibleColumns: Array,
  importOptions: { type: Object, default: () => ({}) },
  importContext: { type: Object, default: () => ({}) },
  handleImportSuccess: {},
  enableDetailPage: Boolean,
  showDetailDrawer: Boolean,
  selectedDetailId: {},
  detailCreateMode: Boolean,
  detailTitle: String,
  detailEditMode: {},
  createInitialValues: { type: Object, default: () => ({}) },
  enableAutoDelete: Boolean,
  handleDetailDelete: Function,
  handleDetailClose: Function,
  handleDetailCreated: Function,
  handleDetailSaved: Function,
  showDeleteConfirm: Boolean,
  deleteConfirmTitle: String,
  deleteConfirmMessage: String,
  deleteLoading: Boolean,
  executeDelete: Function,
})

const emit = defineEmits([
  'update:showExportDialog',
  'update:showImportDialog',
  'update:showDetailDrawer',
  'update:selectedDetailId',
  'update:showDeleteConfirm',
])
</script>