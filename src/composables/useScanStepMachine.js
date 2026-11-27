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

  return {
    stepIndex, stepStates, evidence,
    currentStep, stepStatus, isComplete,
    scan, rescan, restart
  }
}
