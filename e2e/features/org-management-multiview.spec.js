import { test, expect } from '@playwright/test'

/**
 * 组织管理多视图 E2E（OM-UI 2026-12-19）
 * 覆盖：灰度开启后的视图上下文栏、视角/架构切换、tab 收窄、远程树/列表、向导/层级管理入口。
 * 写操作不落库：向导仅验证打开与取消，不保存草稿。
 */
const VIEW_URL = '/org-management?ff_mompViewContext=1'

async function openOrgManagement(page) {
  await page.goto(VIEW_URL, { waitUntil: 'domcontentloaded' })
  const vc = page.locator('[data-testid="momp-view-context"]')
  await expect(vc).toBeVisible({ timeout: 30000 })
  return vc
}

test.describe('组织管理多视图 MOMP', () => {
  test('视图上下文栏、四视角与默认组织视角渲染', async ({ page }) => {
    await openOrgManagement(page)

    const perspectiveTexts = await page.locator('.momp-vc-perspective-btn').allTextContents()
    expect(perspectiveTexts.map((t) => t.trim())).toEqual([
      '组织视角', '岗位视角', '人员视角', '权限视角'
    ])

    // 默认组织视角 tabs = 组织 / 人事组织
    const tabTexts = await page.locator('.momp-tab-btn').allTextContents()
    expect(tabTexts.map((t) => t.trim())).toEqual(['组织', '人事组织'])

    // 远程组织树与列表首屏加载（真实 DB 含 YonBIP 应用架构）
    await expect(page.getByText(/YonBIP/).first()).toBeVisible({ timeout: 20000 })
    await expect(page.locator('.el-table__row').first()).toBeVisible({ timeout: 20000 })
  })

  test('视角切换收窄 tabs 并加载岗位/角色列表', async ({ page }) => {
    await openOrgManagement(page)

    // 岗位视角：tabs 收窄为 岗位 / 人员（切视角可能自动激活首个 tab 并触发列表请求）
    const positionsResp = page.waitForResponse((resp) => (
      resp.url().includes('/api/v1/org-structure/positions') && resp.status() === 200
    ), { timeout: 20000 })
    await page.locator('.momp-vc-perspective-btn', { hasText: '岗位视角' }).click()
    await expect.poll(async () => (
      await page.locator('.momp-tab-btn').allTextContents()
    ).map((t) => t.trim())).toEqual(['岗位', '人员'])
    if (await page.locator('.momp-tab-btn.is-active', { hasText: '岗位' }).count() === 0) {
      await page.locator('.momp-tab-btn', { hasText: '岗位' }).click()
    }
    await positionsResp

    // 权限视角：tabs 收窄为 组织 / 角色分派
    const rolesResp = page.waitForResponse((resp) => (
      resp.url().includes('/api/v1/org-structure/roles') && resp.status() === 200
    ), { timeout: 20000 })
    await page.locator('.momp-vc-perspective-btn', { hasText: '权限视角' }).click()
    await expect.poll(async () => (
      await page.locator('.momp-tab-btn').allTextContents()
    ).map((t) => t.trim())).toEqual(['组织', '角色分派'])
    await page.locator('.momp-tab-btn', { hasText: '角色分派' }).click()
    await rolesResp
  })

  test('架构切换触发 management 树请求', async ({ page }) => {
    await openOrgManagement(page)

    // 组织视角默认安全层级；切到管理架构请求 view=management
    const mgmtResp = page.waitForResponse((resp) => (
      resp.url().includes('/api/v1/org-structure/hierarchy/tree')
      && resp.url().includes('view=management')
      && resp.status() === 200
    ), { timeout: 20000 })

    const select = page.locator('.momp-vc-select').first()
    await select.click()
    await page.locator('.el-select-dropdown__item:visible', { hasText: '管理架构' }).first().click()
    await mgmtResp
  })

  test('发起调整向导与层级管理入口可打开且无控制台错误', async ({ page }) => {
    const pageErrors = []
    page.on('pageerror', (err) => pageErrors.push(String(err)))
    await openOrgManagement(page)

    // 向导打开（3 步弹窗第一步）
    await page.locator('[data-testid="momp-wizard-entry"]').click()
    const wizardDialog = page.locator('.el-dialog:visible', { hasText: '发起调整' })
    await expect(wizardDialog).toBeVisible()
    await expect(wizardDialog.getByText('基本信息').first()).toBeVisible()
    await expect(wizardDialog.getByText('调整单标题').first()).toBeVisible()
    await wizardDialog.getByRole('button', { name: '取消' }).click()
    await expect(wizardDialog).toBeHidden()

    // 层级管理弹窗（复用独立对象列表）
    await page.locator('[data-testid="momp-management-entry"]').click()
    const mgmtDialog = page.locator('.el-dialog:visible', { hasText: '层级管理' })
    await expect(mgmtDialog).toBeVisible()
    await expect(mgmtDialog.locator('.momp-tab-btn, .el-tabs__item').first()).toBeVisible({ timeout: 15000 })
    await mgmtDialog.locator('.el-dialog__headerbtn').click()
    await expect(mgmtDialog).toBeHidden()

    expect(pageErrors).toEqual([])
  })
})
