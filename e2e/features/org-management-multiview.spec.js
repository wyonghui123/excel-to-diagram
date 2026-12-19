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

    // 默认组织视角 tabs = 组织 / 人事组织 / 角色分派 / 调整单
    const tabTexts = await page.locator('.momp-tab-btn').allTextContents()
    expect(tabTexts.map((t) => t.trim())).toEqual(['组织', '人事组织', '角色分派', '调整单'])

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
    // 详情打开时主分区（基本信息）挂载两个远程只读树：版本树（按 as_of）+ 岗位汇报线
    const treeResp = page.waitForResponse((resp) => (
      resp.url().includes('/api/v1/org-structure/hierarchy/tree')
      && resp.url().includes('as_of=')
      && resp.status() === 200
    ), { timeout: 20000 })
    const posTreeResp = page.waitForResponse((resp) => (
      resp.url().includes('/api/v1/org-structure/position-tree') && resp.status() === 200
    ), { timeout: 20000 })
    const previewResp = page.waitForResponse((resp) => (
      resp.url().includes('/permission-config') && resp.status() === 200
    ), { timeout: 20000 })
    await page.locator('.el-table__row').first().dblclick()
    // 详情抽屉内切到权限预览分区
    const detailDrawer = page.locator('.el-drawer:visible').last()
    const previewTab = detailDrawer.getByRole('button', { name: '权限预览', exact: true }).first()
    await expect(previewTab).toBeVisible({ timeout: 15000 })
    await previewTab.click()
    await previewResp
    const trace = page.locator('[data-testid="ras-trace"]').first()
    await expect(trace).toBeVisible({ timeout: 15000 })
    await expect(trace.getByText(/口径日期/).first()).toBeVisible()
    await expect(trace.getByText(/权限边界说明/).first()).toBeVisible()

    // 切回主分区：版本树（只读）与岗位汇报线均为只读树（服务端按 as_of 返回，不可勾选）
    const treeJson = await (await treeResp).json()
    expect(treeJson.success).toBe(true)
    const posTreeJson = await (await posTreeResp).json()
    expect(posTreeJson.success).toBe(true)
    await detailDrawer.getByRole('button', { name: '基本信息', exact: true }).first().click()
    await expect(detailDrawer.locator('h3:visible', { hasText: '版本树（只读）' }).first()).toBeVisible({ timeout: 15000 })
    await expect(detailDrawer.locator('h3:visible', { hasText: '岗位汇报线' }).first()).toBeVisible()
    const trees = detailDrawer.locator('.rht:visible')
    await expect(trees.first()).toBeVisible({ timeout: 15000 })
    expect(await trees.locator('.el-checkbox').count()).toBe(0)
  })

  test('角色分派动作闭环：分派→停用→启用→结束（写库：worktree 测试库）', async ({ page }) => {
    test.setTimeout(120000)
    const apiBase = process.env.TEST_BASE_URL || 'http://localhost:3030'
    const fmtDate = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    const tomorrow = new Date(Date.now() + 86400000)
    // 生效日取 2000~2020 之间的随机日期，结束日取次日：区间覆盖当日（列表按 as_of 可见），
    // 且随机生效日避免重复跑与唯一键冲突
    const dayOffset = Math.floor(Math.random() * 7669)
    const effDate = new Date(Date.UTC(2000, 0, 1) + dayOffset * 86400000).toISOString().slice(0, 10)
    const endDate = fmtDate(tomorrow)

    await openOrgManagement(page)
    await expect(page.locator('.el-table__row').first()).toBeVisible({ timeout: 20000 })

    // 选择当前无 active 角色分派的组织（避开已有主负责人分派在当日生效的组织）
    const orgsRes = await page.request.get(`${apiBase}/api/v2/bo/org?page=1&page_size=500`)
    const orgsJson = await orgsRes.json()
    const allOrgs = orgsJson.data?.items || []
    const idByCode = new Map(allOrgs.map((o) => [o.code, o.id]))
    const rowsLoc = page.locator('.el-table__row:visible')
    const rowCount = await rowsLoc.count()
    let targetOrgCode = null
    for (let i = 0; i < rowCount; i++) {
      const cells = rowsLoc.nth(i).locator('td')
      if (await cells.count() < 2) continue
      const code = (await cells.nth(1).innerText()).trim()
      const orgId = idByCode.get(code)
      if (!orgId) continue
      const roleRes = await page.request.get(
        `${apiBase}/api/v1/org-structure/roles?org_entity=org&org_id=${orgId}&include_history=1`)
      const roleJson = await roleRes.json()
      const activeCount = (roleJson.data?.items || []).filter((r) => r.status === 'active').length
      if (activeCount > 0) continue
      targetOrgCode = code
      break
    }
    expect(targetOrgCode).toBeTruthy()
    const targetRow = () => page.locator('.el-table__row:visible', { hasText: targetOrgCode }).first()
    await targetRow().dblclick()

    const rolesResp = page.waitForResponse((resp) => (
      resp.url().includes('/api/v1/org-structure/roles')
      && resp.status() === 200
    ), { timeout: 20000 })
    await page.getByText('负责人与角色', { exact: true }).first().click()
    await rolesResp

    // 分派角色（manager 主负责人：org 实体要求 assignee_type=user 且 is_primary=1）
    await page.locator('.rts-toolbar:visible').first().getByRole('button', { name: '分派角色' }).click()
    const modal = page.locator('.app-modal:visible').last()
    await expect(modal).toBeVisible()
    const formItem = (label) => modal.locator('.el-form-item', { hasText: label }).first()
    await formItem('角色类型').locator('input').fill('manager')
    await formItem('承担者类型').locator('input').fill('user')
    await formItem('承担者ID').locator('input').fill('1')
    await formItem('是否主负责人').locator('input').fill('1')
    const effInput = formItem('生效日期').locator('input').first()
    await effInput.click()
    await effInput.fill(effDate)
    await effInput.press('Enter')
    // 同步填结束日期（生效日次日），形成一天区间，避免与既有主负责人分派的生效区间重叠
    const assignEndInput = formItem('结束日期').locator('input').first()
    await assignEndInput.click()
    await assignEndInput.fill(endDate)
    await assignEndInput.press('Enter')

    const assignResp = page.waitForResponse((resp) => (
      resp.url().includes('/action/org_role_assignment.assign')
      && resp.request().method() === 'POST'
      && resp.status() === 200
    ), { timeout: 20000 })
    await modal.getByRole('button', { name: '确定' }).click()
    const assignJson = await (await assignResp).json()
    expect(assignJson.success).toBe(true)

    // 本次新建分派行（本次唯一生效日期 + manager）
    const findRow = () => page.locator('.rts .el-table__row:visible', { hasText: effDate })
      .filter({ hasText: 'manager' }).last()
    await expect(findRow()).toBeVisible({ timeout: 15000 })

    // 停用
    await findRow().getByRole('button', { name: '停用' }).click()
    let actionResp = page.waitForResponse((resp) => (
      resp.url().includes('/action/org_role_assignment.deactivate') && resp.status() === 200
    ), { timeout: 20000 })
    await page.locator('.el-message-box:visible').getByRole('button', { name: '确定' }).click()
    expect((await (await actionResp).json()).success).toBe(true)

    // 停用后默认列表只显示 active：关闭抽屉 → 勾选「包含历史」→ 重新打开详情让 inactive 行可见
    await page.keyboard.press('Escape')
    await expect(page.locator('.el-drawer:visible')).toHaveCount(0, { timeout: 10000 })
    const orgsReloadResp = page.waitForResponse((resp) => (
      resp.url().includes('/api/v1/org-structure/orgs') && resp.status() === 200
    ), { timeout: 15000 })
    await page.locator('[data-testid="momp-view-context"]').getByText('包含历史').click()
    await orgsReloadResp
    await expect(targetRow()).toBeVisible({ timeout: 15000 })
    const historyRolesResp = page.waitForResponse((resp) => (
      resp.url().includes('/api/v1/org-structure/roles')
      && resp.url().includes('include_history')
      && !resp.url().includes('include_history=false')
      && resp.status() === 200
    ), { timeout: 20000 })
    await targetRow().dblclick()
    await page.getByText('负责人与角色', { exact: true }).first().click()
    await historyRolesResp
    await expect.poll(async () => await findRow().getByRole('button', { name: '启用' }).count(), {
      timeout: 15000
    }).toBeGreaterThan(0)

    // 启用
    await findRow().getByRole('button', { name: '启用' }).click()
    actionResp = page.waitForResponse((resp) => (
      resp.url().includes('/action/org_role_assignment.activate') && resp.status() === 200
    ), { timeout: 20000 })
    await page.locator('.el-message-box:visible').getByRole('button', { name: '确定' }).click()
    expect((await (await actionResp).json()).success).toBe(true)
    await expect.poll(async () => await findRow().getByRole('button', { name: '结束' }).count(), {
      timeout: 15000
    }).toBeGreaterThan(0)

    // 结束（需填写结束日期）
    await findRow().getByRole('button', { name: '结束' }).click()
    const endModal = page.locator('.app-modal:visible').last()
    await expect(endModal).toBeVisible()
    const endDateInput = endModal.locator('.el-form-item', { hasText: '结束日期' }).locator('input').first()
    await endDateInput.click()
    await endDateInput.fill(endDate)
    await endDateInput.press('Enter')
    actionResp = page.waitForResponse((resp) => (
      resp.url().includes('/action/org_role_assignment.end') && resp.status() === 200
    ), { timeout: 20000 })
    await endModal.getByRole('button', { name: '确定' }).click()
    expect((await (await actionResp).json()).success).toBe(true)

    // 清理：结束后的分派仍为 active（当日区间），停用以免下次运行主负责人区间重叠
    const cleanupResp = page.waitForResponse((resp) => (
      resp.url().includes('/action/org_role_assignment.deactivate') && resp.status() === 200
    ), { timeout: 20000 })
    await findRow().getByRole('button', { name: '停用' }).click()
    await page.locator('.el-message-box:visible').getByRole('button', { name: '确定' }).click()
    expect((await (await cleanupResp).json()).success).toBe(true)
  })

  test('调整单状态流：草稿→提交→审批→立即生效（写库：worktree 测试库）', async ({ page }) => {
    test.setTimeout(120000)
    const suffix = Date.now().toString().slice(-8)
    const newOrgCode = `E2E_ORG_${suffix}`
    const newOrgName = `E2E 组织 ${suffix}`

    await openOrgManagement(page)
    const title = `E2E 状态流 ${suffix}`
    await page.locator('[data-testid="momp-wizard-entry"]').click()
    const wizardDialog = page.locator('.el-dialog:visible', { hasText: '发起调整' })
    await expect(wizardDialog).toBeVisible()
    await wizardDialog.getByPlaceholder('请输入调整单标题').fill(title)
    const dateInput = wizardDialog.locator('input[placeholder="请选择日期"]').first()
    await dateInput.click()
    await dateInput.fill('2026-12-19')
    await dateInput.press('Enter')
    await wizardDialog.getByRole('button', { name: '下一步' }).click()

    // 每次新建一个唯一组织（create_org：无 target_id），发布后新增组织+版本，可重复执行
    const itemForm = wizardDialog.locator('.cwd-item-form')
    await wizardDialog.getByPlaceholder('update_org / create_org / disable_org 等').fill('create_org')
    await itemForm.locator('.el-form-item', { hasText: '目标实体' }).locator('input').fill('org')
    await wizardDialog.getByPlaceholder('{"name": "新名称"}').fill(JSON.stringify({
      code: newOrgCode,
      name: newOrgName,
      org_kind: 'operating_unit',
      org_subtype: 'department',
      parent_id: 1
    }))
    await wizardDialog.getByRole('button', { name: '添加调整项' }).click()
    await wizardDialog.getByRole('button', { name: '下一步' }).click()

    const saveResp = page.waitForResponse((resp) => (
      resp.url().includes('/api/v2/action/') && resp.status() === 200
    ), { timeout: 20000 })
    await wizardDialog.getByRole('button', { name: '保存草稿' }).click()
    expect((await (await saveResp).json()).success).toBe(true)
    await expect(wizardDialog).toBeHidden({ timeout: 15000 })

    // 保存后面板自动切到「调整单」tab 并刷新列表
    if (await page.locator('.momp-tab-btn.is-active', { hasText: '调整单' }).count() === 0) {
      await page.locator('.momp-tab-btn', { hasText: '调整单' }).click()
    }
    const findRow = () => page.locator('.el-table__row:visible', { hasText: title }).first()
    await expect(findRow()).toBeVisible({ timeout: 20000 })

    // 打开调整单详情（抽屉），详情页动作区按 status 展示 提交/审批/立即生效
    await findRow().dblclick()
    const detailDrawer = page.locator('.el-drawer:visible', { hasText: '组织调整单详情' }).last()
    await expect(detailDrawer).toBeVisible({ timeout: 15000 })
    await expect(detailDrawer.getByText(title).first()).toBeVisible({ timeout: 15000 })

    // 提交
    let actionResp = page.waitForResponse((resp) => (
      resp.url().includes('/action/org_adjustment.submit') && resp.status() === 200
    ), { timeout: 20000 })
    await detailDrawer.getByRole('button', { name: '提交' }).click()
    await page.locator('.el-message-box:visible').getByRole('button', { name: '确定' }).click()
    expect((await (await actionResp).json()).success).toBe(true)
    await expect(detailDrawer.getByText('已提交').first()).toBeVisible({ timeout: 15000 })

    // 审批
    actionResp = page.waitForResponse((resp) => (
      resp.url().includes('/action/org_adjustment.approve') && resp.status() === 200
    ), { timeout: 20000 })
    await detailDrawer.getByRole('button', { name: '审批' }).click()
    await page.locator('.el-message-box:visible').getByRole('button', { name: '确定' }).click()
    expect((await (await actionResp).json()).success).toBe(true)
    await expect(detailDrawer.getByText('已审批').first()).toBeVisible({ timeout: 15000 })

    // 立即生效（确认弹窗）
    actionResp = page.waitForResponse((resp) => (
      resp.url().includes('/action/org_adjustment.publish') && resp.status() === 200
    ), { timeout: 20000 })
    await detailDrawer.getByRole('button', { name: '立即生效' }).click()
    await page.locator('.el-message-box:visible').getByRole('button', { name: '确定' }).click()
    expect((await (await actionResp).json()).success).toBe(true)
    await expect(detailDrawer.getByText('已发布').first()).toBeVisible({ timeout: 15000 })
  })

  test('层级管理：层级版本详情发布/归档动作与只读节点树', async ({ page }) => {
    test.setTimeout(120000)
    // 层级新表在 worktree 测试库默认 readonly 且无回填数据；本用例聚焦前端（元数据动作/弹窗/状态刷新/只读树），
    // 通过 page.route 提供版本行、详情与动作响应，真实链路（ui-config detail.actions、input_fields 弹窗、
    // confirm_message、remote_tree 请求与渲染）仍走真实前后端元数据。
    const versionState = {
      id: 900001,
      hierarchy_id: 1,
      version_no: 7,
      status: 'draft',
      effective_from: '2026-12-19',
      effective_to: null,
      change_note: 'E2E 草稿版本',
      published_at: null,
      published_by: null,
      adjustment_id: null
    }
    let publishPayload = null
    await page.route('**/api/v1/org-structure/hierarchy/versions**', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          success: true,
          data: {
            items: [{
              id: versionState.id,
              hierarchy_id: versionState.hierarchy_id,
              version_no: versionState.version_no,
              status: versionState.status,
              effective_from: versionState.effective_from,
              effective_to: versionState.effective_to,
              change_note: versionState.change_note,
              published_at: versionState.published_at
            }],
            total: 1
          }
        })
      })
    })
    await page.route('**/api/v2/bo/org_hierarchy_version/900001**', async (route) => {
      // 状态机按钮组件会额外请求 /state_transitions，返回空数组避免被详情读取路由误拦
      if (route.request().url().includes('/state_transitions')) {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ success: true, data: [] })
        })
        return
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ success: true, data: { ...versionState } })
      })
    })
    await page.route('**/api/v1/org-structure/hierarchy/nodes**', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          success: true,
          data: {
            version_id: versionState.id,
            total: 2,
            nodes: [
              { id: 1, entity_type: 'org', entity_id: 1, parent_id: null, code: 'ROOT', name: 'E2E 根组织', tree_order: 1, child_count: 1, badges: [] },
              { id: 2, entity_type: 'org', entity_id: 2, parent_id: 1, code: 'SUB', name: 'E2E 子组织', tree_order: 2, child_count: 0, badges: [] }
            ]
          }
        })
      })
    })
    await page.route('**/api/v2/action/org_hierarchy_version.publish**', async (route) => {
      publishPayload = route.request().postDataJSON()
      versionState.status = 'published'
      versionState.effective_from = publishPayload?.effective_from || versionState.effective_from
      versionState.published_at = '2026-12-19 10:00:00'
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ success: true, data: { ...versionState } })
      })
    })
    await page.route('**/api/v2/action/org_hierarchy_version.archive**', async (route) => {
      versionState.status = 'archived'
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ success: true, data: { ...versionState } })
      })
    })

    await openOrgManagement(page)
    await page.locator('[data-testid="momp-management-entry"]').click()
    const mgmtDialog = page.locator('.el-dialog:visible', { hasText: '层级管理' })
    await expect(mgmtDialog).toBeVisible()
    await mgmtDialog.locator('.momp-tab-btn, .el-tabs__item', { hasText: '层级版本' }).first().click()
    const row = mgmtDialog.locator('.el-table__row:visible', { hasText: 'E2E 草稿版本' }).first()
    await expect(row).toBeVisible({ timeout: 15000 })

    // 版本详情：层级节点树只读分区在打开详情时按 version_id 请求节点并渲染（不可勾选）
    const nodesResp = page.waitForResponse((resp) => (
      resp.url().includes('/api/v1/org-structure/hierarchy/nodes')
      && resp.url().includes(`version_id=${versionState.id}`)
      && resp.status() === 200
    ), { timeout: 20000 })
    await row.dblclick()
    const detailDrawer = page.locator('.el-drawer:visible').last()
    await expect(detailDrawer).toBeVisible({ timeout: 15000 })
    await nodesResp
    const nodeTree = page.locator('.rht:visible').last()
    await expect(nodeTree).toBeVisible({ timeout: 15000 })
    await expect(nodeTree.getByText('E2E 根组织').first()).toBeVisible()
    expect(await nodeTree.locator('.el-checkbox').count()).toBe(0)

    // 发布：detail.actions input_fields 弹窗（生效日期/变更说明）
    await detailDrawer.getByRole('button', { name: '发布' }).click()
    const publishModal = page.locator('.app-modal:visible').last()
    await expect(publishModal).toBeVisible({ timeout: 10000 })
    const pubDate = publishModal.locator('.el-form-item', { hasText: '生效日期' }).locator('input').first()
    await pubDate.click()
    await pubDate.fill('2026-12-19')
    await pubDate.press('Enter')
    const pubNote = publishModal.locator('.el-form-item', { hasText: '变更说明' }).locator('input, textarea').first()
    await pubNote.fill('E2E 发布层级')
    const publishResp = page.waitForResponse((resp) => (
      resp.url().includes('/action/org_hierarchy_version.publish') && resp.status() === 200
    ), { timeout: 20000 })
    await publishModal.getByRole('button', { name: '确定' }).click()
    expect((await (await publishResp).json()).success).toBe(true)
    expect(publishPayload?.effective_from).toBe('2026-12-19')
    await expect(detailDrawer.getByText('已发布').first()).toBeVisible({ timeout: 15000 })

    // 归档：published 态展示「归档」动作，confirm_message 确认框
    const archiveBtn = detailDrawer.getByRole('button', { name: '归档' })
    await expect(archiveBtn).toBeVisible({ timeout: 15000 })
    const archiveResp = page.waitForResponse((resp) => (
      resp.url().includes('/action/org_hierarchy_version.archive') && resp.status() === 200
    ), { timeout: 20000 })
    await archiveBtn.click()
    await page.locator('.el-message-box:visible').getByRole('button', { name: '确定' }).click()
    expect((await (await archiveResp).json()).success).toBe(true)
    await expect(detailDrawer.getByText('已归档').first()).toBeVisible({ timeout: 15000 })
  })
})
