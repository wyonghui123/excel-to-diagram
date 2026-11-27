/**
 * defaultScanSteps - scan_targets → 通用扫码步骤的默认映射。
 *
 * 按 scan_targets 的 required 与 work 字段生成步骤；本地 match 仅用于提前报错，
 * 最终合法性以服务端 scan_evidence 校验为准。
 *
 * @param {object} work
 * @param {object} scanTargets
 * @returns {Array<{key:string,title:string,expected:string,match:(v:string)=>boolean}>}
 */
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
