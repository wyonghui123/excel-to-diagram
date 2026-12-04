/**
 * countScanSteps - 盘点作业扫码步骤（T16 / P1-2）。
 *
 * 模板只依赖 work / scan_targets，不按 task_kind 分支：
 *   - 必扫盘点库位（防止盘错位置）；
 *   - 必扫物料；
 *   - 盘点行带批次时必扫批次。
 *
 * 盲盘不暴露账面量；实盘数量在扫码完成后录入。
 *
 * @param {object} work
 * @param {object} scanTargets
 * @returns {Array<{key:string,title:string,expected:string,match:(v:string)=>boolean}>}
 */
export function countScanSteps(work = {}, scanTargets = {}) {
  if (!work.item) return []
  const norm = v => String(v || '').trim().toUpperCase()
  const list = []

  if (scanTargets.location?.required) {
    const loc = scanTargets.location.role === 'to'
      ? work.to_location : work.from_location
    list.push({
      key: 'location_code', title: '扫描盘点库位', expected: loc?.code || '—',
      match: v => norm(v) === norm(loc?.code)
    })
  }
  if (scanTargets.item?.required) {
    list.push({
      key: 'item_code', title: '扫描物料', expected: work.item.code || '—',
      match: v => [work.item.barcode, work.item.code].some(x => norm(x) === norm(v))
    })
  }
  if (scanTargets.batch?.required) {
    const batchNo = work.batch?.batch_no || '—'
    list.push({
      key: 'batch_no', title: '扫描批次', expected: batchNo,
      match: v => norm(v) === norm(batchNo)
    })
  }
  return list
}

export default countScanSteps