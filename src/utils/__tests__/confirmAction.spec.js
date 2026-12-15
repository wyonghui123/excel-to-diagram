import { describe, it, expect, vi, beforeEach } from 'vitest'

// 只 mock 需要的方法，其余保持真实（与 useMetaList.batch.spec.js 同风格）
const confirmMock = vi.fn()
vi.mock('element-plus', () => ({
  ElMessageBox: { confirm: (...args) => confirmMock(...args) }
}))

const { confirmAction } = await import('../confirmAction')

describe('confirmAction（F15-B1 确认弹窗归一）', () => {
  beforeEach(() => {
    confirmMock.mockReset()
  })

  it('确认后返回 true，并按默认值透传按钮文案与 type', async () => {
    confirmMock.mockResolvedValue('confirm')

    const result = await confirmAction({ message: '确认删除？', title: '删除' })

    expect(result).toBe(true)
    expect(confirmMock).toHaveBeenCalledWith('确认删除？', '删除', {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      type: 'warning'
    })
  })

  it('取消（reject cancel）归一为 false', async () => {
    confirmMock.mockRejectedValue('cancel')

    await expect(confirmAction({ message: '确认？' })).resolves.toBe(false)
  })

  it('关闭（reject close）归一为 false', async () => {
    confirmMock.mockRejectedValue('close')

    await expect(confirmAction({ message: '确认？' })).resolves.toBe(false)
  })

  it('按钮文案/type 可覆盖，且 rest 选项继续透传', async () => {
    confirmMock.mockResolvedValue('confirm')

    await confirmAction({
      message: '确认解封？',
      title: '解封确认',
      confirmText: '解封',
      cancelText: '返回',
      type: 'info',
      dangerouslyUseHTMLString: true
    })

    expect(confirmMock).toHaveBeenCalledWith('确认解封？', '解封确认', {
      confirmButtonText: '解封',
      cancelButtonText: '返回',
      type: 'info',
      dangerouslyUseHTMLString: true
    })
  })

  it('message 为空串时仍弹框（不做空值兜底，保持 ElMessageBox 既有行为）', async () => {
    confirmMock.mockResolvedValue('confirm')

    const result = await confirmAction({ message: '', title: '规则释放' })

    expect(confirmMock).toHaveBeenCalledTimes(1)
    expect(result).toBe(true)
  })
})
