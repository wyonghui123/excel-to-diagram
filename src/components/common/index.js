import AppHeader from './AppHeader.vue'
import ui from '../ui'
import MetaTable from './MetaTable.vue'
import MetaForm from './MetaForm.vue'
import MetaDialog from './MetaDialog.vue'
import EnumSelect from './EnumSelect.vue'
import EnumSearchHelp from './EnumSearchHelp.vue'
import ValueHelpField from './ValueHelpField.vue'
import SearchHelpDialog from './SearchHelpDialog.vue'
import { FilterBar } from './FilterBar'
import { PermissionDimensionSelector } from './PermissionDimensionSelector'

import { AppSideNav } from './AppSideNav'
import { AuditLog } from './AuditLog'
import { MasterDetailLayout } from './MasterDetailLayout'
import { ObjectPage, ObjectPageWithChildren } from './ObjectPage'
import { ImpactPreview } from './ImpactPreview'
import { ConditionRuleEditor, ValueHelpSelector } from './ConditionRuleEditor'
import { DetailPage, DetailSection } from './DetailPage'
import { AssignmentDialog } from './AssignmentDialog'
import { AppHeader as TopNavHeader } from './TopNavHeader'
import { AppShell } from './AppShell'
import { AppLayout } from './AppLayout'
import { MetaListPage } from './MetaListPage'
import MetaResourcePage from './MetaResourcePage.vue'
import { MetaListV2 } from './MetaListV2'  // [FR-005] 虚拟滚动 wrapper
import { ObjectChildSection } from './ObjectChildSection'
import { PageShell } from './PageShell'
import { FkLinkField } from './FkLinkField'
import { default as HierarchicalTreePicker } from './HierarchicalTreePicker'
import { ConditionRuleBuilder, ConditionRuleRow } from './ConditionRuleBuilder'
import ApprovalFlowSteps from './ApprovalFlowSteps.vue'

export * from '../ui'
export { AppSideNav } from './AppSideNav'
export { AuditLog } from './AuditLog'
export { MasterDetailLayout } from './MasterDetailLayout'
export { ObjectPage, ObjectPageWithChildren } from './ObjectPage'
export { ImpactPreview } from './ImpactPreview'
export { ConditionRuleEditor, ValueHelpSelector } from './ConditionRuleEditor'
export { DetailPage, DetailSection } from './DetailPage'
export { AssignmentDialog } from './AssignmentDialog'
export { AppHeader, TopNavHeader, MetaTable, MetaForm, MetaDialog, EnumSelect, EnumSearchHelp, ValueHelpField, SearchHelpDialog, FilterBar }
export { PermissionDimensionSelector } from './PermissionDimensionSelector'
export { AppShell } from './AppShell'
export { AppLayout } from './AppLayout'
export { MetaListPage } from './MetaListPage'
export { default as MetaResourcePage } from './MetaResourcePage.vue'
export { ObjectChildSection } from './ObjectChildSection'
export { PageShell } from './PageShell'
export { FkLinkField } from './FkLinkField'
export { default as HierarchicalTreePicker } from './HierarchicalTreePicker'
export { default as ApprovalFlowSteps } from './ApprovalFlowSteps.vue'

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
