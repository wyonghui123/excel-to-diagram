import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import EvidenceCapture from '@/components/mobile/EvidenceCapture.vue'

function imageFile(name = 'photo.jpg', type = 'image/jpeg') {
  return new File(['img'], name, { type })
}

function mountCapture(props = {}) {
  return mount(EvidenceCapture, { props: { modelValue: [], ...props } })
}

describe('EvidenceCapture 照片证据', () => {
  it('选择照片后追加本 kind 条目，保留其它 kind 原样', async () => {
    const signature = { kind: 'signature', file: imageFile('s.png', 'image/png'), captured_at: 'ts' }
    const wrapper = mountCapture({ kind: 'photo', modelValue: [signature] })
    const input = wrapper.find('input[type="file"]')
    const photo = imageFile()

    Object.defineProperty(input.element, 'files', { value: [photo], configurable: true })
    await input.trigger('change')

    const emitted = wrapper.emitted('update:modelValue')[0][0]
    expect(emitted).toHaveLength(2)
    expect(emitted[0]).toEqual(signature)
    expect(emitted[1]).toMatchObject({ kind: 'photo', file: photo })
    expect(typeof emitted[1].captured_at).toBe('string')
  })

  it('删除只移除本 kind 的指定条目', async () => {
    const photo = { kind: 'photo', file: imageFile(), captured_at: 'ts' }
    const signature = { kind: 'signature', file: imageFile('s.png', 'image/png'), captured_at: 'ts' }
    const wrapper = mountCapture({ kind: 'photo', modelValue: [photo, signature] })

    await wrapper.find('[data-test="evidence-remove"]').trigger('click')

    const emitted = wrapper.emitted('update:modelValue')[0][0]
    expect(emitted).toEqual([signature])
  })

  it('非图片文件被拒绝且不写入证据', async () => {
    const wrapper = mountCapture({ kind: 'photo' })
    const input = wrapper.find('input[type="file"]')

    Object.defineProperty(input.element, 'files', {
      value: [new File(['txt'], 'note.txt', { type: 'text/plain' })],
      configurable: true
    })
    await input.trigger('change')

    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    expect(wrapper.text()).toContain('仅支持图片文件')
  })

  it('达到上限后不再展示拍照入口', () => {
    const photos = [1, 2].map(i => ({
      kind: 'photo', file: imageFile(`p${i}.jpg`), captured_at: 'ts'
    }))
    const wrapper = mountCapture({ kind: 'photo', max: 2, modelValue: photos })

    expect(wrapper.find('[data-test="evidence-add"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('2/2')
  })
})