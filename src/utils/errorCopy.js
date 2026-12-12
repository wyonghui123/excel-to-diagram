/**
 * 服务端错误码 → 「怎么办」句式文案。
 * 键为服务端错误码（本地伪码统一 RF_LOCAL_*），页面只消费本映射。
 */
const COPY = {
  NETWORK_ERROR: '网络不可用。请移动到有信号的位置后重试。',
  TIMEOUT: '请求超时。请检查网络后重试，避免重复提交。',
  ABORTED: '请求已取消。请重新操作一次。',
  PARSE_ERROR: '服务返回异常。请重试；若持续出现请联系管理员。',

  TASK_STATUS_INVALID: '任务状态已变化。请返回列表刷新后重新进入。',
  TASK_QTY_EXCEEDED: '确认数量超过计划量。请把数量改到剩余数量以内。',
  TASK_SCAN_LOCATION_MISMATCH: '库位条码与任务不符。请核对库位后重扫。',
  TASK_SCAN_ITEM_MISMATCH: '物料条码与任务不符。请核对物料后重扫。',
  TASK_SCAN_BATCH_MISMATCH: '批次与任务不符。请确认批次后重扫。',
  TASK_SCAN_HU_MISMATCH: '容器号与任务不符。请核对容器后重扫。',
  TASK_SCAN_EVIDENCE_INCOMPLETE: '扫码步骤未完成。请按提示补扫后再确认。',
  TASK_EXCEPTION_OPEN: '任务有未处理异常。请到「待处理」跟进后再确认。',
  TASK_BATCH_EXPIRED: '批次已过期。请登记异常并联系现场主管。',
  TASK_STOCK_FROZEN: '库存已冻结。请登记异常并联系现场主管。',
  TASK_NOT_FOUND: '任务不存在或已关闭。请返回列表刷新。',
  TASK_BATCH_MISMATCH: '批次与任务不符。请核对批次后重扫。',
  TASK_SERIAL_MISMATCH: '序列号与任务不符。请核对序列号后重扫。',
  TASK_SERIAL_NOT_FOUND: '序列号不存在。请核对标签后重扫。',
  TASK_SERIAL_STATUS_INVALID: '序列号状态不可用。请登记异常。',
  TASK_SERIAL_LOCATION_MISMATCH: '序列号不在当前库位。请核对库位。',
  TASK_HU_CONTENT_MISMATCH: '容器内容与任务不符。请核对容器。',
  TASK_HU_CONTENT_UOM_MISMATCH: '容器单位与任务不符。请登记异常。',
  TASK_WT_REQUIRED: '该任务需先完成称重。请回称重环节后再确认。',
  TASK_FEATURE_DISABLED: '该功能未启用。请联系管理员。',
  TASK_ORG_FEATURE_DISABLED: '当前组织未启用该功能。请联系管理员。',
  TASK_USE_PRODUCTION_REPORTING: '请使用生产报工页面处理该任务。',
  TASK_NOT_WORK_TASK: '该任务不支持手持作业。请使用桌面端处理。',
  TASK_PAYLOAD_INVALID: '提交内容不完整。请检查数量与扫码后重试。',
  TASK_TOKEN_REQUIRED: '提交缺少幂等标识。请刷新页面后重试。',
  TASK_LINE_REQUIRED: '至少需要一行确认数据。请补全后重试。',

  // 福利（B5 P0）
  BENEFIT_GROUP_AMBIGUOUS: '未唯一确定福利组。请联系 HR 核对员工类型与组织配置。',
  BENEFIT_ENROLLMENT_OVERLAP: '所选生效期间与已有参保重叠。请调整生效日期，或先终止原参保。',
  BENEFIT_PERIOD_NOT_OPEN: '缴费周期尚未开启。请先在薪资周期中开启该期间后重试。',
  BENEFIT_WINDOW_CLOSED: '参保窗口已关闭。请联系 HR 走线下参保。'
}

/**
 * @param {string} code 服务端错误码
 * @param {string} [fallback] 服务端 message（无映射时优先使用）
 */
export function errorCopy(code, fallback = '') {
  if (!code) return fallback || '操作失败，请重试。'
  return COPY[code] || fallback || '操作失败，请重试；若反复出现请联系管理员。'
}