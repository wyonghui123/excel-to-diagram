import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import {
  createRfTelemetry, sanitizeProps,
  TELEMETRY_BUFFER_KEY, TELEMETRY_MAX_BUFFER
} from '@/services/platform/rfTelemetry'

function memoryStorage() {
  const map = new Map()
  return {
    _map: map,
    getItem: key => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
    removeItem: (key) => map.delete(key)
  }
}

function idSequence() {
  let index = 0
  return () => {
    index += 1
    return `eid-${index}`
  }
}

describe('rfTelemetry', () => {
  let storage
  let send
  let sent
  let telemetry

  function build(overrides = {}) {
    send = vi.fn(async (payload) => {
      sent.push(payload)
      return { success: true }
    })
    telemetry = createRfTelemetry({
      storage,
      send,
      beacon: () => true,
      idFactory: idSequence(),
      flushMs: 10000,
      ...overrides
    })
    return telemetry
  }

  beforeEach(() => {
    vi.useFakeTimers()
    storage = memoryStorage()
    sent = []
    build()
  })

  afterEach(() => {
    telemetry.clear()
    telemetry.unbind()
    vi.useRealTimers()
  })

  it('只接受白名单事件类型', () => {
    const id = telemetry.emit('rf_task_open', { task_id: 'T1' })
    expect(id).toBe('eid-1')
    expect(telemetry.emit('rf_unknown', { task_id: 'T1' })).toBeNull()
    expect(telemetry.emit('', {})).toBeNull()
    expect(telemetry.getBuffer()).toHaveLength(1)
  })

  it('sanitizeProps 丢弃条码/客户/库位/token 等敏感键并截断长文本', () => {
    const props = sanitizeProps({
      task_id: 'T1',
      step_key: 'scan_item',
      barcode: '6901234567890',
      item_code: 'ITEM-001',
      location_code: 'A-01-02',
      customer_name: '某客户',
      serial_no: 'SN001',
      batch_no: 'B2026',
      client_token: 'tok',
      evidence: { raw: 'x' },
      note: '备注'.repeat(50),
      detail: '长'.repeat(200),
      qty: 3,
      ok: true
    })

    expect(props).toEqual({
      task_id: 'T1',
      step_key: 'scan_item',
      qty: 3,
      ok: true,
      detail: '长'.repeat(64)
    })
  })

  it('达到 20 条立即批量上报并清空缓冲', async () => {
    for (let i = 0; i < 20; i += 1) telemetry.emit('rf_step_scan', { task_id: `T${i}` })
    await vi.advanceTimersByTimeAsync(0)

    expect(send).toHaveBeenCalledTimes(1)
    expect(sent[0].events).toHaveLength(20)
    expect(telemetry.getBuffer()).toHaveLength(0)
  })

  it('不足批量阈值时 10s 后上报', async () => {
    telemetry.emit('rf_task_open', { task_id: 'T1' })
    await vi.advanceTimersByTimeAsync(9999)
    expect(send).not.toHaveBeenCalled()

    await vi.advanceTimersByTimeAsync(1)
    expect(send).toHaveBeenCalledTimes(1)
    expect(sent[0].events[0]).toMatchObject({ type: 'rf_task_open', task_id: 'T1' })
  })

  it('上报失败保留缓冲并计数，不抛出', async () => {
    telemetry.clear()
    telemetry.unbind()
    build({ send: vi.fn().mockResolvedValue({ success: false, httpStatus: 502 }) })

    for (let i = 0; i < 20; i += 1) telemetry.emit('rf_confirm_submit', { task_id: `T${i}` })
    await vi.advanceTimersByTimeAsync(0)

    expect(telemetry.getBuffer()).toHaveLength(20)
    expect(telemetry.getFailures()).toBe(1)
  })

  it('缓冲上限 200 条，超出丢弃最旧事件', () => {
    telemetry.clear()
    telemetry.unbind()
    build({ batchSize: 1000 })

    for (let i = 0; i < TELEMETRY_MAX_BUFFER + 5; i += 1) {
      telemetry.emit('rf_step_scan', { task_id: `T${i}` })
    }

    const buffer = telemetry.getBuffer()
    expect(buffer).toHaveLength(TELEMETRY_MAX_BUFFER)
    expect(buffer[0].task_id).toBe('T5')
    expect(buffer[TELEMETRY_MAX_BUFFER - 1].task_id).toBe(`T${TELEMETRY_MAX_BUFFER + 4}`)
  })

  it('pagehide 用 sendBeacon 发一批，成功才出队', () => {
    const beacon = vi.fn(() => true)
    telemetry.clear()
    telemetry.unbind()
    build({ batchSize: 1000, beacon })

    for (let i = 0; i < 25; i += 1) telemetry.emit('rf_offline_replay', { task_id: `T${i}` })
    expect(telemetry.flushBeacon()).toBe(20)

    expect(beacon).toHaveBeenCalledTimes(1)
    expect(beacon.mock.calls[0][0].events).toHaveLength(20)
    expect(telemetry.getBuffer()).toHaveLength(5)
  })

  it('缓冲写入 rf:telemetry，可被新实例恢复', () => {
    telemetry.emit('rf_task_open', { task_id: 'T1' })
    expect(storage.getItem(TELEMETRY_BUFFER_KEY)).toContain('rf_task_open')
    telemetry.unbind()

    const restored = build({ storage })
    expect(restored.getBuffer()).toHaveLength(1)
    expect(restored.getBuffer()[0]).toMatchObject({ type: 'rf_task_open', task_id: 'T1' })
  })

  it('clear 清空内存缓冲与本地键', () => {
    telemetry.emit('rf_task_open', { task_id: 'T1' })
    telemetry.clear()
    expect(telemetry.getBuffer()).toHaveLength(0)
    expect(storage.getItem(TELEMETRY_BUFFER_KEY)).toBeNull()
  })
})