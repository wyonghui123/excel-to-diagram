/**
 * assetScanSteps - 资产作业扫码步骤（P1-1）。
 *
 * 模板只依赖 work / scan_targets，不按 task_kind 分支：
 *   - 有目标库位：先扫目标库位（防止送错位置）；
 *   - 必扫资产标签：匹配 equipment_no（work.item.code）。
 *
 * @param {object} work
 * @param {object} scanTargets
 * @returns {Array<{key:string,title:string,expected:string,match:(v:string)=>boolean}>}
 */
export function assetScanSteps(work = {}, scanTargets = {}) {
  if (!work.item) return []
  const norm = v => String(v || '').trim().toUpperCase()
  const list = []

  if (scanTargets.location?.required) {
    const loc = scanTargets.location.role === 'from'
      ? work.from_location : work.to_location
    list.push({
      key: 'location_code', title: '扫描目标库位', expected: loc?.code || '—',
      match: v => norm(v) === norm(loc?.code)
    })
  }
  if (scanTargets.asset?.required) {
    list.push({
      key: 'asset_code', title: '扫描资产标签',
      expected: work.item.barcode || work.item.code || '—',
      match: v => [work.item.barcode, work.item.code].some(x => norm(x) === norm(v))
    })
  }
  return list
}

export default assetScanSteps