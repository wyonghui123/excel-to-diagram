# 采购合同对象模型 — 验收清单（Checklist）

> 对应 Spec v1.5 / Tasks（2026-11-16）。全部检查项已按实现与测试结果核验。

## 元模型与迁移

- [x] `meta/schemas/purchase_contract.yaml` / `purchase_contract_line.yaml` 存在且可被 registry 加载（测试 `_create_bo_table` 通过）
- [x] `purchase_contract_line` 的 4 个余量派生字段为 `storage: virtual` + `computed_by: doc_flow_consumed`
- [x] `generated_schema.sql` 已按 YAML 重新生成，仅新增两表/索引/PO 两列
- [x] v286 建表 + 11 索引，空库执行成功、二次执行幂等、`verify PASS`
- [x] v287 为 `purchase_orders.contract_id` / `purchase_order_lines.contract_line_id` 加列 + 2 索引，`rollback` 保留列
- [x] v288 种子（编号 PC / 类型 PC·PCL_STD·PCL_SVC / 兜底分配 / 2 控制参数）幂等
- [x] v289 `purchase_contract_line_release` 14 列取值正确，二次执行幂等，`rollback` 删除
- [x] v290 审批策略 / 条件 / 步骤 / 2 权限码齐备；`approval_status` 已存在时 `[SKIP]`

## 审批

- [x] 合同 `draft→active` 命中策略时 `approval_status=pending` 且状态不推进，after_action 建 `tasks(type=approval)` 待办
- [x] `closed→active` 重开同样重走审批；approve 接受 `draft` / `closed` 起点
- [x] approve 落库复核（`EFFECT_NOT_APPLIED`）；缺审批人返回 `APPROVER_REQUIRED`；非 pending 返回 `INVALID_STATUS`
- [x] reject 保持原状态、只改 `approval_status=rejected`
- [x] `purchase_contract.approve` / `.reject` 动作注册（governance=audit、requires_auth、idempotent）

## 守卫与拦截器

- [x] C-PC-1~16 全部由 `PurchaseContractGuardService` 实现并有对应用例
- [x] G-PC-1~16 全部实现；无 `contract_id` / `contract_line_id` 的 PO 零行为变化
- [x] G-PC-15 单位一致 / G-PC-16 物料一致：仅在建立关联或改数量时判定，合同行物料为空时只校验行类
- [x] `order_defaults` 带出 `org_id`，G-PC-4 拦截业务实体不一致
- [x] `line_defaults` 带出 `service_start_date` / `service_end_date`，不覆盖手工值
- [x] G-PC-6 / G-PC-7 仅在新建或更换关联时判定，合同关闭不卡死存量 PO 流转
- [x] 超量按合同头快照 `over_release_mode` 处置：`block` 抛错、`warn` 返回 detach 并清空 `contract_line_id`
- [x] 释放边 create attach、改量/改价先反冲再 attach（版本化 `target_item`）、删除归零，`v_doc_flow_consumed_qty/_amount` 聚合正确
- [x] 拦截器 priority=48，在 `server.py` 与 `app_builder.py` 两处注册
- [x] 守卫异常统一映射为 `ValidationFailedError`（带 field_name / rule）
- [x] 合同行取价动作 `purchase_contract.price_line`：仅草稿合同、写 `unit_price` + `price_source`、无命中回落 `manual`、手工行默认跳过
- [x] 余量派生字段按 BO 选池：采购合同行读 `purchase_contract` 池，销售合同行仍读 `sales_contract` 池

## 测试与回归

- [x] `test_purchase_contract_guard.py` 54 例全绿（§20 修补新增 6 例）
- [x] `test_purchase_contract_doc_flow.py` 5 例全绿
- [x] `test_document_approval.py` 34 例（新增 4）全绿
- [x] `test_bo_action_contract.py` 39 例（新增 3）全绿
- [x] `test_permission_coverage.py` 3 例（6 个采购合同权限码）全绿
- [x] 回归 `test_purchase_order_guard.py` 39 例、`test_sales_contract_guard.py` 39 例全绿
- [x] 测试均通过唯一入口 `python d:\filework\test.py --root d:\filework\w12w14-worktree --file <path>` 执行

## 文档与提交

- [x] Spec 追加 §19 实现记录（迁移号 / 索引数 / 用例数 / 实现修正）
- [x] tasks.md 全部完成项勾选，T5.4 标注 Wave B 未实施
- [x] `git commit` 后 `git log --oneline -1` 与 `git status --short` 核验
