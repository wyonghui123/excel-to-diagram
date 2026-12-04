/**
 * useScanStepMachine - 扫码步骤机（纯 UI 状态）。
 *
 * 只维护「当前第几步 / 每步匹配状态 / 已扫证据」，不访问服务端：
 * 本地判断仅用于提前报错，最终合法性以服务端 scan_evidence 校验为准。
 *
 * 重复步骤（`repeat: true`，如逐件序列号）：
 *   - 按 `requiredCount` 累加，未满不推进；
 *   - 同一步内重复值本地拒绝（`reason: 'duplicate'`）；
 *   - 单件写 `evidence[key]`，多件按扫描顺序写 `evidence[listKey]`。
 *
 * @param {import('vue').Ref<Array<{key:string,title:string,match:(v:string)=>boolean,repeat?:boolean,requiredCount?:number,listKey?:string}>>} stepsRef
 */
import { computed, reactive, ref } from 'vue'

/* eslint-disable max-lines-per-function -- 步骤机状态（index/states/evidence）共享同一组闭包，拆分会引入参数透传 */
export function useScanStepMachine(stepsRef) {
  const stepIndex = ref(0)
  const stepStates = reactive({})
  const evidence = reactive({})

  const currentStep = computed(() => stepsRef.value[stepIndex.value] || null)
  const stepStatus = computed(() => (
    currentStep.value ? (stepStates[currentStep.value.key] || 'idle') : 'idle'
  ))
  const isComplete = computed(() => stepIndex.value >= stepsRef.value.length)

  /** 重复步骤应扫件数（非法值按 1 件）。 */
  function repeatTotal(step) {
    const total = Number(step && step.requiredCount)
    return Number.isFinite(total) && total > 0 ? Math.floor(total) : 1
  }

  function listKeyOf(step) {
    return step.listKey || `${step.key}_list`
  }

  /** 已收集的重复值：单件读 key，多件读 listKey。 */
  function collectedValues(step) {
    if (!step || !step.repeat) return []
    if (repeatTotal(step) > 1) {
      const list = evidence[listKeyOf(step)]
      return Array.isArray(list) ? list.slice() : []
    }
    const single = evidence[step.key]
    return typeof single === 'string' && single ? [single] : []
  }

  /** 重复步骤当前进度（非重复步骤返回 null）。 */
  const stepProgress = computed(() => {
    const step = currentStep.value
    if (!step || !step.repeat) return null
    return { collected: collectedValues(step).length, required: repeatTotal(step) }
  })

  function scanRepeat(step, value) {
    const norm = v => String(v).trim().toUpperCase()
    const values = collectedValues(step)
    if (values.some(v => norm(v) === norm(value))) {
      stepStates[step.key] = 'error'
      return { ok: false, complete: false, step, value, reason: 'duplicate' }
    }
    values.push(value)
    const total = repeatTotal(step)
    stepStates[step.key] = 'ok'
    if (total > 1) evidence[listKeyOf(step)] = values
    else evidence[step.key] = value
    const progress = {
      collected: values.length, required: total, done: values.length >= total
    }
    if (progress.done) stepIndex.value += 1
    return { ok: true, complete: !currentStep.value, step, value, progress }
  }

  /**
   * 提交一次扫码值。
   * @returns {{ok:boolean,complete:boolean,step:object|null,value:string,reason?:string,progress?:object}}
   */
  function scan(value) {
    const step = currentStep.value
    if (!step) return { ok: false, complete: false, step: null, value: '' }
    const text = String(value === null || value === undefined ? '' : value).trim()
    if (!step.match(text)) {
      stepStates[step.key] = 'error'
      return { ok: false, complete: false, step, value }
    }
    if (step.repeat) return scanRepeat(step, text)
    stepStates[step.key] = 'ok'
    evidence[step.key] = text
    stepIndex.value += 1
    return { ok: true, complete: !currentStep.value, step, value }
  }

  /** 重扫当前步：清状态与证据，步序不动。 */
  function rescan() {
    const step = currentStep.value
    if (!step) return
    stepStates[step.key] = 'idle'
    delete evidence[step.key]
    if (step.repeat) delete evidence[listKeyOf(step)]
  }

  /** 从第一步重来：清空全部状态与证据。 */
  function restart() {
    stepIndex.value = 0
    Object.keys(stepStates).forEach(k => { stepStates[k] = 'idle' })
    Object.keys(evidence).forEach(k => { delete evidence[k] })
  }

  /** 恢复重复步骤的已完成值；形状不符返回 null。 */
  function restoreRepeat(step, source) {
    const total = repeatTotal(step)
    if (total > 1) {
      const raw = source[listKeyOf(step)]
      if (!Array.isArray(raw) || raw.length !== total) return null
      const values = raw.map(v => (typeof v === 'string' ? v.trim() : ''))
      return values.every(Boolean) ? values : null
    }
    const raw = source[step.key]
    if (typeof raw !== 'string' || !raw.trim()) return null
    return [raw.trim()]
  }

  /**
   * 从草稿恢复进度：只回填前缀步骤证据，不做成功反馈。
   *
   * 校验失败（越界 / 形状不符 / 前缀证据缺键）返回 false 且不改变当前状态，
   * 由调用方决定是否丢弃草稿；恢复后仍以服务端 scan_evidence 校验为准。
   *
   * @param {{stepIndex:number, evidence:object}} snapshot
   * @returns {boolean}
   */
  function restore(snapshot) {
    const steps = stepsRef.value || []
    if (!snapshot || typeof snapshot !== 'object' || Array.isArray(snapshot)) return false
    const index = snapshot.stepIndex
    const source = snapshot.evidence
    if (!Number.isInteger(index) || index < 0 || index > steps.length) return false
    if (!source || typeof source !== 'object' || Array.isArray(source)) return false

    const restored = {}
    for (let i = 0; i < index; i += 1) {
      const step = steps[i]
      if (!step || !step.key) return false
      if (step.repeat) {
        const values = restoreRepeat(step, source)
        if (!values) return false
        if (values.length > 1) restored[listKeyOf(step)] = values
        else restored[step.key] = values[0]
        continue
      }
      const value = source[step.key]
      if (typeof value !== 'string' || !value.trim()) return false
      restored[step.key] = value.trim()
    }

    stepIndex.value = index
    Object.keys(stepStates).forEach((k) => { stepStates[k] = 'idle' })
    Object.keys(evidence).forEach((k) => { delete evidence[k] })
    Object.keys(restored).forEach((key) => {
      evidence[key] = restored[key]
      const step = steps.find(item => item.key === key || listKeyOf(item) === key)
      if (step) stepStates[step.key] = 'ok'
    })
    return true
  }

  return {
    stepIndex, stepStates, evidence,
    currentStep, stepStatus, stepProgress, isComplete,
    scan, rescan, restart, restore
  }
}