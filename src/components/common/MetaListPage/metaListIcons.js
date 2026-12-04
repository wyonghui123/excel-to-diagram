import { markRaw } from 'vue'
import { View, Edit, Delete, List, Plus, Upload, Download, Setting, MoreFilled, CopyDocument } from '@element-plus/icons-vue'

const ICON_MAP = {
  view: markRaw(View),
  edit: markRaw(Edit),
  delete: markRaw(Delete),
  list: markRaw(List),
  plus: markRaw(Plus),
  upload: markRaw(Upload),
  download: markRaw(Download),
  setting: markRaw(Setting),
  default: markRaw(View)
}

function getIconComponent(icon) {
  return ICON_MAP[icon] || ICON_MAP.default
}

const ACTION_ICON_MAP = {
  'view': View,
  'detail': View,
  '查看': View,
  '详情': View,
  'edit': Edit,
  '编辑': Edit,
  'update': Edit,
  'delete': Delete,
  '删除': Delete,
  'remove': Delete,
  'copy': CopyDocument,
  '复制': CopyDocument,
  'export': Download,
  '导出': Download,
  'import': Upload,
  '导入': Upload,
  'create': Plus,
  '新建': Plus,
  'add': Plus,
  'list': List,
  '列表': List,
  'setting': Setting,
  '设置': Setting,
  'config': Setting,
  'default': MoreFilled
}

function getActionIcon(action) {
  if (action.icon) {
    return ICON_MAP[action.icon] || ACTION_ICON_MAP.default
  }
  const key = action.key?.toLowerCase() || ''
  return ACTION_ICON_MAP[key] || ACTION_ICON_MAP.default
}

export { ICON_MAP, getIconComponent, ACTION_ICON_MAP, getActionIcon }
