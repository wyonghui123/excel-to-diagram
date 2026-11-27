/**
 * M-RF 手持作业端（/m）冒烟 E2E
 *
 * 覆盖：
 *   1. 列表三视图（可抢 / 我的 / 待处理）渲染，切换时按 scope 重新请求
 *   2. 空态 / 卡片三量（计划 / 已确认 / 剩余）展示
 *   3. 非法任务 id 进入执行页 → 错误提示 + 返回列表
 *
 * 说明：领取→扫码→确认的写路径需要种子任务与作业区数据，避免污染共享库，
 * 由后端 API 测试（test_wms_mobile_api.py / test_wms_task_confirm_api.py）覆盖。
 *
 * 运行：npx playwright test e2e/features/mobile-execution.spec.js
 */
import { test, expect } from '../helpers/auto-fixtures.js'

const TABS = ['可抢', '我的', '待处理']

test.describe('M-RF 手持作业端', () => {
  test('列表渲染三视图并按 scope 请求', async ({ page, navigateTo }, testInfo) => {
    const boardUrls = []
    page.on('request', req => {
      if (req.url().includes('/task-board')) boardUrls.push(req.url())
    })

    await navigateTo(page, '/m')

    const tabs = page.locator('.mobile-list__tab')
    await expect(tabs).toHaveCount(3)
    for (let i = 0; i < TABS.length; i += 1) {
      await expect(tabs.nth(i)).toHaveText(TABS[i])
    }
    await expect(page.locator('.mobile-list__tab.is-active')).toHaveText(TABS[0])
    await expect(page.locator('.mobile-list__count')).toContainText('共')

    // 默认按可抢池拉取
    await expect.poll(() => boardUrls.length).toBeGreaterThan(0)
    expect(boardUrls[0]).toContain('scope=pool')
    await expect(page.locator('.mobile-list__error')).toHaveCount(0)

    // 切换「我的」
    await tabs.nth(1).click()
    await expect(page.locator('.mobile-list__tab.is-active')).toHaveText(TABS[1])
    await expect.poll(
      () => boardUrls.some(url => url.includes('scope=mine'))
    ).toBe(true)

    // 切换「待处理」
    await tabs.nth(2).click()
    await expect(page.locator('.mobile-list__tab.is-active')).toHaveText(TABS[2])
    await expect.poll(
      () => boardUrls.some(url => url.includes('scope=exceptions'))
    ).toBe(true)

    const cards = page.locator('.task-card')
    if (await cards.count() === 0) {
      await expect(page.locator('.mobile-list__empty')).toContainText('暂无任务')
    } else {
      await expect(cards.first()).toContainText('计划')
      await expect(cards.first()).toContainText('已确认')
      await expect(cards.first()).toContainText('剩余')
    }

    await testInfo.attach('mobile-task-list', {
      body: await page.screenshot(),
      contentType: 'image/png'
    })
  })

  test('非法任务 id 显示错误并可返回列表', async ({ page, navigateTo }, testInfo) => {
    await navigateTo(page, '/m/task/__e2e_missing_task__', {
      waitForTable: false,
      skipHealthCheck: true
    })

    const error = page.locator('.exec__error')
    await expect(error).toBeVisible()
    await expect(error.locator('button')).toHaveText('返回列表')

    await testInfo.attach('mobile-exec-error', {
      body: await page.screenshot(),
      contentType: 'image/png'
    })

    await error.locator('button').click()
    await expect(page).toHaveURL(/\/m$/)
    await expect(page.locator('.mobile-list__tabs')).toBeVisible()
  })
})
