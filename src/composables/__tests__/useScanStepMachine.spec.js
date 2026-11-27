import { describe, expect, it } from 'vitest'
import { ref } from 'vue'
import { useScanStepMachine } from '@/composables/useScanStepMachine'

/* eslint-disable max-lines-per-function -- 测试 describe 块按场景分组，可读性 > 单函数行数 */

function makeSteps() {
  return [
    { key: 'location_code', title: '扫描库位', match: v => v === 'LOC-1' },
    { key: 'item_code', title: '扫描物料', match: v => v === 'ITEM-1' }
  ]
}

describe('useScanStepMachine', () => {
  it('初始停在第一步，未完成', () => {
    const machine = useScanStepMachine(ref(makeSteps()))
    expect(machine.stepIndex.value).toBe(0)
    expect(machine.currentStep.value.key).toBe('location_code')
    expect(machine.stepStatus.value).toBe('idle')
    expect(machine.isComplete.value).toBe(false)
    expect(machine.evidence).toEqual({})
  })

  it('匹配成功推进到下一步并记录证据', () => {
    const machine = useScanStepMachine(ref(makeSteps()))
    const result = machine.scan('LOC-1')
    expect(result).toMatchObject({ ok: true, complete: false })
    expect(machine.stepIndex.value).toBe(1)
    expect(machine.evidence.location_code).toBe('LOC-1')
    expect(machine.currentStep.value.key).toBe('item_code')
  })

  it('不符不推进，仅把当前步标记为 error', () => {
    const machine = useScanStepMachine(ref(makeSteps()))
    const result = machine.scan('WRONG')
    expect(result.ok).toBe(false)
    expect(result.step.key).toBe('location_code')
    expect(machine.stepIndex.value).toBe(0)
    expect(machine.stepStatus.value).toBe('error')
    expect(machine.evidence.location_code).toBeUndefined()
  })

  it('重扫清空当前步证据与状态', () => {
    const machine = useScanStepMachine(ref(makeSteps()))
    machine.scan('LOC-1')
    machine.scan('WRONG')
    expect(machine.stepStatus.value).toBe('error')
    machine.rescan()
    expect(machine.stepStatus.value).toBe('idle')
    expect(machine.evidence.item_code).toBeUndefined()
    expect(machine.evidence.location_code).toBe('LOC-1')
  })

  it('最后一步完成后 complete=true 且 isComplete=true', () => {
    const machine = useScanStepMachine(ref(makeSteps()))
    machine.scan('LOC-1')
    const result = machine.scan('ITEM-1')
    expect(result).toMatchObject({ ok: true, complete: true })
    expect(machine.currentStep.value).toBeNull()
    expect(machine.isComplete.value).toBe(true)
    expect(machine.evidence).toEqual({ location_code: 'LOC-1', item_code: 'ITEM-1' })
  })

  it('restart 回到第一步并清空全部证据', () => {
    const machine = useScanStepMachine(ref(makeSteps()))
    machine.scan('LOC-1')
    machine.restart()
    expect(machine.stepIndex.value).toBe(0)
    expect(machine.evidence).toEqual({})
    expect(machine.currentStep.value.key).toBe('location_code')
    expect(machine.stepStatus.value).toBe('idle')
  })

  it('无扫码步骤时直接视为完成', () => {
    const machine = useScanStepMachine(ref([]))
    expect(machine.currentStep.value).toBeNull()
    expect(machine.isComplete.value).toBe(true)
    expect(machine.scan('X')).toMatchObject({ ok: false, complete: false, step: null })
  })
})
