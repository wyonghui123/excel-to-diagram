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

  describe('restore', () => {
    it('正常恢复前缀步骤证据并定位当前步', () => {
      const machine = useScanStepMachine(ref(makeSteps()))
      const ok = machine.restore({
        stepIndex: 1,
        evidence: { location_code: 'LOC-1', item_code: 'IGNORED' }
      })
      expect(ok).toBe(true)
      expect(machine.stepIndex.value).toBe(1)
      expect(machine.currentStep.value.key).toBe('item_code')
      expect(machine.evidence).toEqual({ location_code: 'LOC-1' })
      expect(machine.stepStates.location_code).toBe('ok')
    })

    it('完整恢复后 isComplete=true', () => {
      const machine = useScanStepMachine(ref(makeSteps()))
      const ok = machine.restore({
        stepIndex: 2,
        evidence: { location_code: 'LOC-1', item_code: 'ITEM-1' }
      })
      expect(ok).toBe(true)
      expect(machine.isComplete.value).toBe(true)
      expect(machine.currentStep.value).toBeNull()
    })

    it('越界或非整数索引拒绝且不改变状态', () => {
      const machine = useScanStepMachine(ref(makeSteps()))
      machine.scan('LOC-1')
      expect(machine.restore({ stepIndex: 3, evidence: { location_code: 'LOC-1', item_code: 'ITEM-1' } })).toBe(false)
      expect(machine.restore({ stepIndex: 1.5, evidence: { location_code: 'LOC-1' } })).toBe(false)
      expect(machine.stepIndex.value).toBe(1)
      expect(machine.evidence).toEqual({ location_code: 'LOC-1' })
    })

    it('前缀证据缺键或空值拒绝', () => {
      const machine = useScanStepMachine(ref(makeSteps()))
      expect(machine.restore({ stepIndex: 2, evidence: { location_code: 'LOC-1' } })).toBe(false)
      expect(machine.restore({ stepIndex: 1, evidence: { location_code: '  ' } })).toBe(false)
      expect(machine.stepIndex.value).toBe(0)
      expect(machine.evidence).toEqual({})
    })

    it('形状不符拒绝', () => {
      const machine = useScanStepMachine(ref(makeSteps()))
      expect(machine.restore(null)).toBe(false)
      expect(machine.restore({ stepIndex: 0 })).toBe(false)
      expect(machine.restore({ stepIndex: '1', evidence: {} })).toBe(false)
      expect(machine.restore({ stepIndex: 0, evidence: [] })).toBe(false)
    })

    it('恢复前会清空旧状态与证据', () => {
      const machine = useScanStepMachine(ref(makeSteps()))
      machine.scan('WRONG')
      expect(machine.restore({ stepIndex: 0, evidence: {} })).toBe(true)
      expect(machine.stepIndex.value).toBe(0)
      expect(machine.evidence).toEqual({})
      expect(machine.stepStatus.value).toBe('idle')
    })
  })

  describe('重复步骤（序列号）', () => {
    function makeRepeatSteps(requiredCount = 3) {
      return [
        { key: 'location_code', title: '扫描库位', match: v => v === 'LOC-1' },
        {
          key: 'serial_no', title: '扫描序列号', repeat: true,
          requiredCount, listKey: 'serial_no_list', match: v => !!String(v).trim()
        },
        { key: 'item_code', title: '扫描物料', match: v => v === 'ITEM-1' }
      ]
    }

    it('按件累加，未满不推进，满件后进入下一步', () => {
      const machine = useScanStepMachine(ref(makeRepeatSteps()))
      machine.scan('LOC-1')
      const first = machine.scan('SN-1')
      expect(first).toMatchObject({ ok: true, complete: false })
      expect(first.progress).toEqual({ collected: 1, required: 3, done: false })
      expect(machine.stepIndex.value).toBe(1)
      expect(machine.stepProgress.value).toEqual({ collected: 1, required: 3 })
      machine.scan('SN-2')
      const last = machine.scan('SN-3')
      expect(last).toMatchObject({ ok: true, complete: false })
      expect(last.progress).toEqual({ collected: 3, required: 3, done: true })
      expect(machine.currentStep.value.key).toBe('item_code')
      expect(machine.evidence.serial_no_list).toEqual(['SN-1', 'SN-2', 'SN-3'])
      expect(machine.evidence.serial_no).toBeUndefined()
    })

    it('同一步内重复序列号拒绝且不累加', () => {
      const machine = useScanStepMachine(ref(makeRepeatSteps()))
      machine.scan('LOC-1')
      machine.scan('SN-1')
      const result = machine.scan(' sn-1 ')
      expect(result).toMatchObject({ ok: false, complete: false, reason: 'duplicate' })
      expect(machine.evidence.serial_no_list).toEqual(['SN-1'])
      expect(machine.stepStatus.value).toBe('error')
    })

    it('单件模式写 serial_no 而非列表', () => {
      const machine = useScanStepMachine(ref(makeRepeatSteps(1)))
      machine.scan('LOC-1')
      const result = machine.scan('SN-1')
      expect(result.progress).toEqual({ collected: 1, required: 1, done: true })
      expect(machine.evidence.serial_no).toBe('SN-1')
      expect(machine.evidence.serial_no_list).toBeUndefined()
      expect(machine.currentStep.value.key).toBe('item_code')
    })

    it('重扫清空当前步累加值', () => {
      const machine = useScanStepMachine(ref(makeRepeatSteps()))
      machine.scan('LOC-1')
      machine.scan('SN-1')
      machine.rescan()
      expect(machine.evidence.serial_no_list).toBeUndefined()
      expect(machine.stepStatus.value).toBe('idle')
      expect(machine.stepProgress.value).toEqual({ collected: 0, required: 3 })
    })

    it('restore 恢复已完成的序列号列表', () => {
      const machine = useScanStepMachine(ref(makeRepeatSteps()))
      const ok = machine.restore({
        stepIndex: 2,
        evidence: {
          location_code: 'LOC-1',
          serial_no_list: ['SN-1', 'SN-2', 'SN-3'],
          item_code: 'IGNORED'
        }
      })
      expect(ok).toBe(true)
      expect(machine.currentStep.value.key).toBe('item_code')
      expect(machine.evidence.serial_no_list).toEqual(['SN-1', 'SN-2', 'SN-3'])
      expect(machine.stepStates.serial_no).toBe('ok')
    })

    it('restore 拒绝数量不足的序列号列表', () => {
      const machine = useScanStepMachine(ref(makeRepeatSteps()))
      expect(machine.restore({
        stepIndex: 2,
        evidence: { location_code: 'LOC-1', serial_no_list: ['SN-1', 'SN-2'] }
      })).toBe(false)
      expect(machine.stepIndex.value).toBe(0)
    })
  })
})
