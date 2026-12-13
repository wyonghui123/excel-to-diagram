/**
 * dynamicFilterOptions.spec.js - 动态筛选项懒加载（13.10 B4）
 *
 * 覆盖：缓存键 / TTL 归一 / 响应形态提取 / 字段映射 / 并发去重 / TTL 过期 /
 *       失败回退 / 面板展开触发。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { ref, nextTick } from 'vue'
import {
  DEFAULT_OPTIONS_TTL_MS,
  buildOptionsCacheKey,
  resolveOptionsTtl,
  extractOptionItems,
  mapOptions,
  createDynamicFilterOptions,
  useDynamicFilterOptions
} from '@/components/business/MetaListPage/useDynamicFilterOptions'

const SOURCE = {
  type: 'api',
  url: '/api/v2/bo/status/',
  label_field: 'name',
  value_field: 'id',
  ttl_ms: 60000
}

function makeField(overrides = {}) {
  return { key: 'status', options_source: SOURCE, options: [], ...overrides }
}

describe('buildOptionsCacheKey', () => {
  it('无声明/非法声明返回空键', () => {
    expect(buildOptionsCacheKey({ key: 'a' })).toBe('')
    expect(buildOptionsCacheKey({ key: 'a', options_source: { type: 'static' } })).toBe('')
    expect(buildOptionsCacheKey({ key: 'a', options_source: { type: 'api' } })).toBe('')
    expect(buildOptionsCacheKey(null)).toBe('')
  })

  it('同字段换 url 视为两份缓存', () => {
    const a = buildOptionsCacheKey(makeField())
    const b = buildOptionsCacheKey(makeField({ options_source: { ...SOURCE, url: '/api/v2/bo/other/' } }))
    expect(a).not.toBe(b)
  })
})

describe('resolveOptionsTtl', () => {
  it('非法或缺失回退默认 5min', () => {
    expect(resolveOptionsTtl(null)).toBe(DEFAULT_OPTIONS_TTL_MS)
    expect(resolveOptionsTtl({})).toBe(DEFAULT_OPTIONS_TTL_MS)
    expect(resolveOptionsTtl({ ttl_ms: 'abc' })).toBe(DEFAULT_OPTIONS_TTL_MS)
    expect(resolveOptionsTtl({ ttl_ms: 0 })).toBe(DEFAULT_OPTIONS_TTL_MS)
  })

  it('越界夹取到 [1000, 3600000]', () => {
    expect(resolveOptionsTtl({ ttl_ms: 10 })).toBe(1000)
    expect(resolveOptionsTtl({ ttl_ms: 999999999 })).toBe(3600000)
    expect(resolveOptionsTtl({ ttl_ms: 60000 })).toBe(60000)
  })
})

describe('extractOptionItems / mapOptions', () => {
  it('兼容数组 / data 数组 / data.items / items', () => {
    expect(extractOptionItems([1, 2])).toEqual([1, 2])
    expect(extractOptionItems({ data: [1] })).toEqual([1])
    expect(extractOptionItems({ data: { items: [2] } })).toEqual([2])
    expect(extractOptionItems({ items: [3] })).toEqual([3])
    expect(extractOptionItems({ data: { list: [] } })).toEqual([])
  })

  it('按声明字段映射，缺值项丢弃，label 缺失回退 value', () => {
    const options = mapOptions(
      [{ id: 'A', name: '激活' }, { id: 'B' }, { name: '无值' }],
      SOURCE
    )
    expect(options).toEqual([
      { value: 'A', label: '激活' },
      { value: 'B', label: 'B' }
    ])
  })

  it('未声明字段名时按 label / value 取', () => {
    expect(mapOptions([{ value: 1, label: '一' }], {})).toEqual([{ value: 1, label: '一' }])
  })
})

describe('createDynamicFilterOptions', () => {
  let now

  beforeEach(() => {
    now = 1000
  })

  it('并发加载同一字段只发一次请求', async () => {
    const request = vi.fn().mockResolvedValue({ data: [{ id: 'A', name: '激活' }] })
    const store = createDynamicFilterOptions({ request, now: () => now })
    const field = makeField()
    const [r1, r2] = await Promise.all([store.load(field), store.load(field)])
    expect(request).toHaveBeenCalledTimes(1)
    expect(request).toHaveBeenCalledWith(SOURCE.url)
    expect(r1).toEqual([{ value: 'A', label: '激活' }])
    expect(r2).toEqual(r1)
  })

  it('TTL 内命中缓存，过期后重新请求', async () => {
    const request = vi.fn().mockResolvedValue({ data: [{ id: 'A', name: '激活' }] })
    const store = createDynamicFilterOptions({ request, now: () => now })
    const field = makeField()
    await store.load(field)
    now += 59999
    await store.load(field)
    expect(request).toHaveBeenCalledTimes(1)
    now += 2
    await store.load(field)
    expect(request).toHaveBeenCalledTimes(2)
  })

  it('失败返回空数组且不缓存，下次可重试', async () => {
    const request = vi.fn()
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({ data: [{ id: 'A', name: '激活' }] })
    const store = createDynamicFilterOptions({ request, now: () => now })
    const field = makeField()
    expect(await store.load(field)).toEqual([])
    expect(await store.load(field)).toEqual([{ value: 'A', label: '激活' }])
    expect(request).toHaveBeenCalledTimes(2)
  })

  it('未声明 options_source 的字段不请求', async () => {
    const request = vi.fn()
    const store = createDynamicFilterOptions({ request, now: () => now })
    expect(await store.load({ key: 'x', options: [{ value: 1, label: '1' }] })).toEqual([])
    expect(request).not.toHaveBeenCalled()
  })
})

describe('useDynamicFilterOptions', () => {
  it('面板关闭不请求，展开后填充 dynamicOptions', async () => {
    const request = vi.fn().mockResolvedValue({ data: [{ id: 'A', name: '激活' }] })
    const active = ref(false)
    const fields = ref([makeField(), { key: 'plain', options: [{ value: 1, label: '1' }] }])
    const { dynamicOptions } = useDynamicFilterOptions({ fields, active, request })
    expect(request).not.toHaveBeenCalled()

    active.value = true
    await nextTick()
    await vi.waitFor(() => {
      expect(dynamicOptions.value.status).toEqual([{ value: 'A', label: '激活' }])
    })
    expect(request).toHaveBeenCalledTimes(1)
    expect(dynamicOptions.value.plain).toBeUndefined()
  })
})