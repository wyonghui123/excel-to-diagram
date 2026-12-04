/**
 * defaultScanSteps - scan_targets → 通用扫码步骤的默认映射。
 *
 * 按 scan_targets 的 required 与 work 字段生成步骤；本地 match 仅用于提前报错，
 * 最终合法性以服务端 scan_evidence 校验为准。
 *
 * 序列号步骤（`repeat: true`）按剩余量逐件累加：
 *   - `requiredCount` 为本次应扫件数；
 *   - 单件证据写 `serial_no`，多件按扫描顺序写 `serial_no_list`。
 *
 * @param {object} work
 * @param {object} scanTargets
 * @returns {Array<{key:string,title:string,expected:string,match:(v:string)=>boolean}>}
 */
import { rfFlags } from '@/config/rfFlags'

/** 本次应扫序列号件数：优先剩余量，其次计划量，至少 1 件。 */
function serialCount(work) {
  const remaining = Number(work.qty_remaining)
  const planned = Number(work.qty_planned)
  const base = Number.isFinite(remaining) && remaining > 0
    ? remaining
    : (Number.isFinite(planned) && planned > 0 ? planned : 1)
  return Math.max(1, Math.ceil(base))
}

export function defaultScanSteps(work = {}, scanTargets = {}) {
  if (!work.item) return []

  const norm = v => String(v || '').trim().toUpperCase()
  const list = []
  const role = scanTargets.location?.role || (work.from_location ? 'from' : 'to')
  const loc = role === 'from' ? work.from_location : work.to_location

  if (scanTargets.location?.required !== false) {
    list.push({
      key: 'location_code', title: '扫描库位', expected: loc?.code || '—',
      match: v => norm(v) === norm(loc?.code)
    })
  }
  if (scanTargets.item?.required !== false) {
    list.push({
      key: 'item_code', title: '扫描物料',
      expected: work.item.barcode || work.item.code || '—',
      match: v => [work.item.barcode, work.item.code].some(x => norm(x) === norm(v))
    })
  }
  if (scanTargets.serial?.required && rfFlags.serialScanMode !== 'none') {
    list.push({
      key: 'serial_no',
      title: scanTargets.serial.label || '扫描序列号',
      expected: `${serialCount(work)} 件`,
      repeat: true,
      requiredCount: serialCount(work),
      listKey: 'serial_no_list',
      match: v => !!norm(v)
    })
  }
  if (scanTargets.batch?.required) {
    list.push({
      key: 'batch_no', title: '扫描批次', expected: work.batch?.batch_no || '—',
      match: v => !work.batch?.batch_no || norm(v) === norm(work.batch.batch_no)
    })
  }
  if (scanTargets.handling_unit?.required) {
    list.push({
      key: 'hu_no', title: '扫描容器', expected: work.handling_unit?.hu_no || '—',
      match: v => !work.handling_unit?.hu_no || norm(v) === norm(work.handling_unit.hu_no)
    })
  }
  return list
}