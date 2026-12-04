/**
 * useScanStepMachine - 扫码步骤机（纯 UI 状态）。
 *
 * 只维护「当前第几步 / 每步匹配状态 / 已扫证据」，不访问服务端：
 * 本地判断仅用于提前报错，最终合法性以服务端 scan_evidence 校验为准。
 *
 * @param {import('vue').Ref<Array<{key:string,title:string,match:(v:string)=>boolean}>>} stepsRef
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

  /**
   * 提交一次扫码值。
   * @returns {{ok:boolean,complete:boolean,step:object|null,value:string}}
   */
  function scan(value) {
    const step = currentStep.value
    if (!step) return { ok: false, complete: false, step: null, value: '' }
    if (!step.match(value)) {
      stepStates[step.key] = 'error'
      return { ok: false, complete: false, step, value }
    }
    stepStates[step.key] = 'ok'
    evidence[step.key] = String(value).trim()
    stepIndex.value += 1
    return { ok: true, complete: !currentStep.value, step, value }
  }

  /** 重扫当前步：清状态与证据，步序不动。 */
  function rescan() {
    const step = currentStep.value
    if (!step) return
    stepStates[step.key] = 'idle'
    delete evidence[step.key]
  }

  /** 从第一步重来：清空全部状态与证据。 */
  function restart() {
    stepIndex.value = 0
    Object.keys(stepStates).forEach(k => { stepStates[k] = 'idle' })
    Object.keys(evidence).forEach(k => { delete evidence[k] })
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
      const key = steps[i] && steps[i].key
      const value = key ? source[key] : undefined
      if (typeof value !== 'string' || !value.trim()) return false
      restored[key] = value.trim()
    }

    stepIndex.value = index
    Object.keys(stepStates).forEach((k) => { stepStates[k] = 'idle' })
    Object.keys(evidence).forEach((k) => { delete evidence[k] })
    Object.keys(restored).forEach((key) => {
      evidence[key] = restored[key]
      stepStates[key] = 'ok'
    })
    return true
  }

  return {
    stepIndex, stepStates, evidence,
    currentStep, stepStatus, isComplete,
    scan, rescan, restart, restore
  }
}
