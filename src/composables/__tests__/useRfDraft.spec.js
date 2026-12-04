import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  DRAFT_DEBOUNCE_MS,
  DRAFT_MAX_BYTES,
  DRAFT_TTL_MS,
  canonicalJson,
  fingerprint,
  fnv1a32,
  useRfDraft
} from '../useRfDraft'

/* eslint-disable max-lines-per-function -- 测试 describe 块按场景分组，可读性 > 单函数行数 */

const KEY = (taskId) => `rf:progress:t1:u1:${taskId}`

function seed(taskId, savedAt, extra = {}) {
  localStorage.setItem(KEY(taskId), JSON.stringify({
    v: 1, savedAt, stepIndex: 0, evidence: {}, qty: '', fp: '0', ...extra
  }))
}

describe('useRfDraft', () => {
  let draft

  beforeEach(() => {
    localStorage.clear()
    draft = useRfDraft({ tenant: 't1', user: 'u1', storage: localStorage })
  })

  afterEach(() => {
    vi.useRealTimers()
    localStorage.clear()
  })

  it('canonicalJson 对键顺序稳定', () => {
    expect(canonicalJson({ b: 1, a: { d: 2, c: 3 } }))
      .toBe(canonicalJson({ a: { c: 3, d: 2 }, b: 1 }))
  })

  it('fnv1a32 输出已知值', () => {
    expect(fnv1a32('')).toBe(2166136261)
    expect(fnv1a32('a')).toBe(3826002220)
  })

  it('指纹只受关键字段与步骤影响', () => {
    const work = {
      status: 'ready',
      qty_planned: 10,
      qty_remaining: 10,
      item: { code: 'I1', barcode: '6901' },
      from_location: { code: 'L1' }
    }
    const steps = [{ key: 'location_code' }, { key: 'item_code' }]
    const base = fingerprint(work, steps)
    expect(fingerprint({ ...work, status: 'blocked' }, steps)).toBe(base)
    expect(fingerprint({ ...work, item: { barcode: '6901', code: 'I1' } }, steps)).toBe(base)
    expect(fingerprint({ ...work, qty_remaining: 9 }, steps)).not.toBe(base)
    expect(fingerprint(work, [...steps, { key: 'batch_no' }])).not.toBe(base)
  })

  it('保存后可读取，qty 统一为字符串', () => {
    draft.saveDraft('T1', {
      stepIndex: 1, evidence: { location_code: 'L1' }, qty: 3, fp: '123'
    })
    expect(draft.flush()).toBe(true)

    const loaded = draft.loadDraft('T1')
    expect(loaded).toMatchObject({
      v: 1, stepIndex: 1, evidence: { location_code: 'L1' }, qty: '3', fp: '123'
    })
    expect(loaded.savedAt).toBeTypeOf('number')
  })

  it('保存按 300ms 防抖，到点自动落盘', () => {
    vi.useFakeTimers()
    const local = useRfDraft({ tenant: 't1', user: 'u1', storage: localStorage })
    local.saveDraft('T1', { stepIndex: 1, evidence: { location_code: 'L1' } })
    expect(local.loadDraft('T1')).toBeNull()
    vi.advanceTimersByTime(DRAFT_DEBOUNCE_MS - 1)
    expect(local.loadDraft('T1')).toBeNull()
    vi.advanceTimersByTime(1)
    expect(local.loadDraft('T1')).toMatchObject({ stepIndex: 1 })
  })

  it('过期草稿读取即删除', () => {
    seed('T9', Date.now() - DRAFT_TTL_MS - 1)
    expect(draft.loadDraft('T9')).toBeNull()
    expect(localStorage.getItem(KEY('T9'))).toBeNull()
  })

  it('损坏 JSON 直接删除', () => {
    localStorage.setItem(KEY('T2'), '{oops')
    expect(draft.loadDraft('T2')).toBeNull()
    expect(localStorage.getItem(KEY('T2'))).toBeNull()
  })

  it('版本不符直接删除', () => {
    seed('T3', Date.now(), { v: 0 })
    expect(draft.loadDraft('T3')).toBeNull()
    expect(localStorage.getItem(KEY('T3'))).toBeNull()
  })

  it('单条超过 8KB 拒绝写入', () => {
    const ok = draft.saveDraft('BIG', {
      stepIndex: 1,
      evidence: { location_code: 'X'.repeat(DRAFT_MAX_BYTES) },
      qty: '',
      fp: '1'
    })
    expect(ok).toBe(true)
    expect(draft.flush()).toBe(false)
    expect(localStorage.getItem(KEY('BIG'))).toBeNull()
  })

  it('超过 20 条按 savedAt 淘汰最旧', () => {
    const now = Date.now()
    for (let i = 0; i < 21; i += 1) seed(`L${i}`, now - i * 1000)
    expect(draft.pruneDrafts()).toBe(1)
    expect(localStorage.getItem(KEY('L20'))).toBeNull()
    expect(localStorage.getItem(KEY('L0'))).not.toBeNull()
  })

  it('过期清理不波及其他租户/用户', () => {
    seed('MINE', Date.now())
    localStorage.setItem('rf:progress:t2:u9:OTHER', JSON.stringify({
      v: 1, savedAt: Date.now() - DRAFT_TTL_MS - 1, stepIndex: 0, evidence: {}, qty: '', fp: ''
    }))
    draft.pruneDrafts()
    expect(localStorage.getItem(KEY('MINE'))).not.toBeNull()
    expect(localStorage.getItem('rf:progress:t2:u9:OTHER')).not.toBeNull()
  })

  it('clearDraft 同时取消待保存任务', () => {
    draft.saveDraft('T4', { stepIndex: 1, evidence: { location_code: 'L1' } })
    draft.clearDraft('T4')
    expect(draft.flush()).toBe(false)
    expect(localStorage.getItem(KEY('T4'))).toBeNull()
  })

  it('身份缺失时读写均为 no-op', () => {
    const anon = useRfDraft({ tenant: '', user: '', storage: localStorage })
    expect(anon.saveDraft('T5', { stepIndex: 1, evidence: {} })).toBe(false)
    expect(anon.flush()).toBe(false)
    expect(anon.loadDraft('T5')).toBeNull()
    expect(anon.pruneDrafts()).toBe(0)
    expect(localStorage.length).toBe(0)
  })
})