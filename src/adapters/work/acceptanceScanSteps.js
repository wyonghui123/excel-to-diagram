/**
 * acceptanceScanSteps - 验收作业扫码步骤（P2-1）。
 *
 * 模板只依赖 work / scan_targets，不按 task_kind 分支：
 *   - 必扫设备标签：匹配 work.doc.equipment_no（安装单关联的设备编号）。
 *
 * 验收没有物料行与数量，结论在扫码完成后录入。
 *
 * @param {object} work
 * @param {object} scanTargets
 * @returns {Array<{key:string,title:string,expected:string,match:(v:string)=>boolean}>}
 */
export function acceptanceScanSteps(work = {}, scanTargets = {}) {
  const doc = work.doc || {}
  const norm = v => String(v || '').trim().toUpperCase()
  const list = []

  if (scanTargets.equipment?.required) {
    list.push({
      key: 'equipment_code',
      title: '扫描设备标签',
      expected: doc.equipment_no || '—',
      match: v => !!doc.equipment_no && norm(v) === norm(doc.equipment_no)
    })
  }
  return list
}

export default acceptanceScanSteps