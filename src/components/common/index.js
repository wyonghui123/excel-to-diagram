import AppHeader from './AppHeader.vue'
import ui from '../ui'
import MetaTable from '../business/MetaTable.vue'
import MetaForm from '../business/MetaForm.vue'
import MetaDialog from '../business/MetaDialog.vue'
import EnumSelect from '../business/EnumSelect.vue'
import EnumSearchHelp from '../business/EnumSearchHelp.vue'
import ValueHelpField from '../business/ValueHelpField.vue'
import SearchHelpDialog from '../business/SearchHelpDialog.vue'
import { FilterBar } from '../business/FilterBar'
import { PermissionDimensionSelector } from '../business/PermissionDimensionSelector'

import { AppSideNav } from './AppSideNav'
import { AuditLog } from '../business/AuditLog'
import { MasterDetailLayout } from './MasterDetailLayout'
import { ObjectPage, ObjectPageWithChildren } from '../business/ObjectPage'
import { ImpactPreview } from '../business/ImpactPreview'
import { ConditionRuleEditor, ValueHelpSelector } from '../business/ConditionRuleEditor'
import { DetailPage, DetailSection } from '../business/DetailPage'
import { AssignmentDialog } from '../business/AssignmentDialog'
import { AppHeader as TopNavHeader } from './TopNavHeader'
import { AppShell } from './AppShell'
import { AppLayout } from './AppLayout'
import { MetaListPage } from '../business/MetaListPage'
import MetaResourcePage from '../business/MetaResourcePage.vue'
import { MetaListV2 } from '../business/MetaListV2'  // [FR-005] 虚拟滚动 wrapper
import { ObjectChildSection } from '../business/ObjectChildSection'
import { PageShell } from '../business/PageShell'
import { FkLinkField } from '../business/FkLinkField'
import { default as HierarchicalTreePicker } from '../business/HierarchicalTreePicker'
import { ConditionRuleBuilder, ConditionRuleRow } from '../business/ConditionRuleBuilder'
import ApprovalFlowSteps from '../business/ApprovalFlowSteps.vue'

export * from '../ui'
export { AppSideNav } from './AppSideNav'
export { AuditLog } from '../business/AuditLog'
export { MasterDetailLayout } from './MasterDetailLayout'
export { ObjectPage, ObjectPageWithChildren } from '../business/ObjectPage'
export { ImpactPreview } from '../business/ImpactPreview'
export { ConditionRuleEditor, ValueHelpSelector } from '../business/ConditionRuleEditor'
export { DetailPage, DetailSection } from '../business/DetailPage'
export { AssignmentDialog } from '../business/AssignmentDialog'
export { AppHeader, TopNavHeader, MetaTable, MetaForm, MetaDialog, EnumSelect, EnumSearchHelp, ValueHelpField, SearchHelpDialog, FilterBar }
export { PermissionDimensionSelector } from '../business/PermissionDimensionSelector'
export { AppShell } from './AppShell'
export { AppLayout } from './AppLayout'
export { MetaListPage } from '../business/MetaListPage'
export { default as MetaResourcePage } from '../business/MetaResourcePage.vue'
export { ObjectChildSection } from '../business/ObjectChildSection'
export { PageShell } from '../business/PageShell'
export { FkLinkField } from '../business/FkLinkField'
export { default as HierarchicalTreePicker } from '../business/HierarchicalTreePicker'
export { default as ApprovalFlowSteps } from '../business/ApprovalFlowSteps.vue'

export default {
  ...ui,
  AppSideNav,
  AuditLog,
  MasterDetailLayout,
  ObjectPage,
  ObjectPageWithChildren,
  MetaTable,
  MetaForm,
  MetaDialog,
  AppHeader,
  TopNavHeader,
  FilterBar,
  EnumSearchHelp,
  PermissionDimensionSelector,
  ImpactPreview,
  ConditionRuleEditor,
  ValueHelpSelector,
  DetailPage,
  DetailSection,
  AssignmentDialog,
  ValueHelpField,
  SearchHelpDialog,
  AppShell,
  AppLayout,
  MetaListPage,
  MetaResourcePage,
  MetaListV2,  // [FR-005]
  ObjectChildSection,
  PageShell,
  FkLinkField,
  HierarchicalTreePicker,
  // [v26 2026-08-26] 通用条件规则配置组件（替代 ConditionRuleDialog 内嵌实现）
  ConditionRuleBuilder,
  ConditionRuleRow,
  // [9.13.4.5 2026-11-16] 审批实例流转步骤条（任务抽屉 + 单据侧投影共用）
  ApprovalFlowSteps
}