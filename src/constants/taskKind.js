/**
 * task_kind 展示字典（作业层任务动作类型，A1 枚举 13 值）
 *
 * 口径与后端 task_kind_profile 一致；本文件仅作展示 label 单一真源，
 * 不做 Tab 过滤逻辑（Tab 由 task_kind 分组，见 TaskBoard.vue）。
 *
 * @module constants/taskKind
 */

export const TASK_KIND_LABELS = {
  wms_pick: '拣货',
  wms_putaway: '上架',
  wms_replenish: '补货',
  wms_move: '移库',
  wms_stage: '集货',
  wms_pack: '包装',
  wms_inspection: '检验',
  wms_count: '盘点',
  vas_operation: '增值作业',
  acceptance: '验收',
  service_visit: '上门服务'
}

/** 移动类（有 warehouse_task 物理事实）——列表渲染物理事实列 */
export const MOVE_KINDS = ['wms_pick', 'wms_putaway', 'wms_replenish',
  'wms_move', 'wms_stage']

/** RF 手持端可执行白名单：只含移动类，避免非 WMS 任务进入执行路由 */
export const MOBILE_TASK_KINDS = [...MOVE_KINDS]

/** 看板 Tab 顺序：移动类在前，非移动类在后（与方案 §2.3 一致） */
export const BOARD_TAB_KINDS = [
  'wms_pick', 'wms_putaway', 'wms_replenish', 'wms_move', 'wms_stage',
  'wms_count', 'wms_inspection', 'wms_pack', 'vas_operation', 'acceptance',
  'service_visit'
]

export function taskKindLabel(kind) {
  return TASK_KIND_LABELS[kind] || kind || ''
}

export function isMoveKind(kind) {
  return MOVE_KINDS.includes(kind)
}

export default { TASK_KIND_LABELS, MOVE_KINDS, MOBILE_TASK_KINDS, BOARD_TAB_KINDS,
  taskKindLabel, isMoveKind }
