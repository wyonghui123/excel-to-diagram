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

  test('调整向导完整流程：填写基本信息/添加调整项/保存草稿', async ({ page }) => {
    await openOrgManagement(page)
    await page.locator('[data-testid="momp-wizard-entry"]').click()
    const wizardDialog = page.locator('.el-dialog:visible', { hasText: '发起调整' })
    await expect(wizardDialog).toBeVisible()

    await wizardDialog.getByPlaceholder('请输入调整单标题').fill('E2E 组织调整单')
    const dateInput = wizardDialog.locator('input[placeholder="请选择日期"]').first()
    await dateInput.click()
    await dateInput.fill('2026-12-31')
    await dateInput.press('Enter')
    await wizardDialog.getByRole('button', { name: '下一步' }).click()

    // 第 2 步：填写一条调整项（payload 为 JSON 文本，必须为合法 JSON；update_org 必须有 target_id）
    await wizardDialog.getByPlaceholder('update_org / create_org / disable_org 等').fill('update_org')
    await wizardDialog
      .locator('.cwd-item-form .el-form-item', { hasText: '目标ID' })
      .locator('input')
      .fill('1')
    await wizardDialog.getByPlaceholder('{"name": "新名称"}').fill('{"name":"E2E组织"}')
    await wizardDialog.getByRole('button', { name: '添加调整项' }).click()
    await wizardDialog.getByRole('button', { name: '下一步' }).click()

    // 第 3 步：确认并保存草稿（写库：worktree 测试库）
    const saveResp = page.waitForResponse((resp) => (
      resp.url().includes('/api/v2/action/') && resp.status() === 200
    ), { timeout: 20000 })
    await wizardDialog.getByRole('button', { name: '保存草稿' }).click()
    await saveResp
    await expect(wizardDialog).toBeHidden({ timeout: 15000 })
    await expect(page.getByText('调整单草稿已保存').first()).toBeVisible({ timeout: 10000 })
  })

  test('层级管理弹窗：层级版本列表走只读 facade 并展示行', async ({ page }) => {
    await openOrgManagement(page)
    await page.locator('[data-testid="momp-management-entry"]').click()
    const mgmtDialog = page.locator('.el-dialog:visible', { hasText: '层级管理' })
    await expect(mgmtDialog).toBeVisible()

    const tab = mgmtDialog.locator('.momp-tab-btn, .el-tabs__item', { hasText: '层级版本' }).first()
    await expect(tab).toBeVisible({ timeout: 15000 })
    const versionsResp = page.waitForResponse((resp) => (
      resp.url().includes('/api/v1/org-structure/hierarchy/versions') && resp.status() === 200
    ), { timeout: 20000 })
    await tab.click()
    await versionsResp
    // 只读 facade 返回结构被列表消费：有数据渲染行，无数据渲染空态（真实库可能无默认安全层级版本）
    // 列表消费只读 facade 结果（真实库可能无默认安全层级版本 → 空态也属正常）
    await expect(mgmtDialog.locator('.el-pagination__total:visible').first()).toContainText(/共 \d+ 条/, { timeout: 15000 })
    await mgmtDialog.locator('.el-dialog__headerbtn').click()
    await expect(mgmtDialog).toBeHidden()
  })

  test('组织详情权限预览展示口径追溯与边界说明', async ({ page }) => {
    await openOrgManagement(page)
    await expect(page.locator('.el-table__row').first()).toBeVisible({ timeout: 20000 })
    const previewResp = page.waitForResponse((resp) => (
      resp.url().includes('/permission-config') && resp.status() === 200
    ), { timeout: 20000 })
    await page.locator('.el-table__row').first().dblclick()
    // 详情抽屉内切到权限预览分区
    const previewTab = page.getByText('权限预览', { exact: true }).first()
    await expect(previewTab).toBeVisible({ timeout: 15000 })
    await previewTab.click()
    await previewResp
    const trace = page.locator('[data-testid="ras-trace"]').first()
    await expect(trace).toBeVisible({ timeout: 15000 })
    await expect(trace.getByText(/口径日期/).first()).toBeVisible()
    await expect(trace.getByText(/权限边界说明/).first()).toBeVisible()
  })
})
