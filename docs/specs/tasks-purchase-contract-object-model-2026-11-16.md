# 采购合同对象模型 — 实施任务清单（Tasks）

> 对应 Spec：[spec-purchase-contract-object-model-2026-11-16.md](./spec-purchase-contract-object-model-2026-11-16.md)（v1.5）
> 工作树：`d:\filework\w12w14-worktree`（分支 `agent/w12w14`）
> 状态：**已完成**（2026-11-16 执行；迁移 v286~v290，测试全绿）
> 测试唯一入口：`python d:\filework\test.py --root d:\filework\w12w14-worktree --file <path>`

---

## 阶段 0：前置核对（只读，0 代码）

- [x] T0.1 确认 `meta/schemas/generated_schema.sql` 当前无未提交漂移
- [x] T0.2 确认 `v285` 为当前最大迁移号，新迁移从 `v286` 起
- [x] T0.3 复核 `doc_flow_schema.py` 现有池常量（`billing` / `ap_match` / `sales_contract`）与 `doc_flow_rule` 14 列
- [x] T0.4 复核 `approval_task_service.py` 中 `APPROVAL_TASK_SPECS` / `DECISION_ACTIONS` 的既有键（PO / sales_contract）
- 验收：4 项核对结论写入执行记录；发现不一致先改 Spec 再动手。

## 阶段 1：元模型 YAML（契约先行）

- [x] T1.1 新建 `meta/schemas/purchase_contract.yaml`
  - `document:` 六件套（`contract_no` / `contract_date` / `status` / 行对象 / `contract_id` / `line_no`）
  - `states:` 四态 + `rules:` 四条迁移（`activate_purchase_contract` / `close_purchase_contract` / `terminate_purchase_contract` / `reopen_purchase_contract`）
  - 字段含 `purchase_legal_entity_id`（nullable，派生默认）、`over_release_mode`（激活快照）、`reopen_reason`（C-PC-12）、`amount_limit` / `min_release_amount`（Fusion 额度）、`is_frozen`（默认 false，C-PC-15）
  - `approval: {table: purchase_contracts, amount_fields: [net_amount, gross_amount]}`
  - `relations:` 3 条（行 / 供应商 / 前序合同）
  - `ui_view_config`：list / form / detail + `child_sections`
- [x] T1.2 新建 `meta/schemas/purchase_contract_line.yaml`（字段见 Spec §3.2，含 `service_acceptance_required` 与 `price_source`；派生字段用 `computed_by: doc_flow_consumed`；`billing_method` 三枚举与物料主数据一致，Wave A 业务放开 `fixed_price` / `time_and_material`）
- [x] T1.3 `python -m meta.tools.sync_schema --generate`，确认 `generated_schema.sql` 只新增两表/索引，无既有表改动
- 验收：`sync_schema --check` 零漂移；YAML 可被 `meta` 服务加载（`meta_object.id` 正确）。

## 阶段 2：建表迁移

- [x] T2.1 `meta/migrations/v286__purchase_contract.py`
  - `purchase_contracts`（含 `purchase_legal_entity_id`、`over_release_mode`、`reopen_reason`、`amount_limit`、`min_release_amount`、`is_frozen INTEGER NOT NULL DEFAULT 0`、`approval_status TEXT DEFAULT 'not_required'`、`CHECK(status IN (...))`）
  - `purchase_contract_lines`（含 `measure` / `contract_amount` / `price_source` / 服务三字段，Wave A 一次建全，避免后续补列）
  - 11 个索引（实际实现：6 头 + 5 行，覆盖编号/合同号/供应商/组织/行号/物料/税码）
  - `verify`：表 + 索引 + 状态 CHECK
- [x] T2.2 `meta/migrations/v287__purchase_contract_links.py`
  - `purchase_orders.contract_id` / `purchase_order_lines.contract_line_id`（`ALTER TABLE ... ADD COLUMN`，幂等 `[SKIP]`）
  - 2 个索引；`rollback` 保留列（SQLite 限制，与 v178/v179 同口径）
- 验收：空库顺序执行 v286→v287 成功；重复执行全 `[SKIP]`；`verify PASS`；`sync_schema --check` 零漂移。

## 阶段 3：类型 / 编号 / 参数 / doc_flow

- [x] T3.1 `meta/migrations/v288__purchase_contract_type_seed.py`
  - `number_sequences: PC`（`PC-{DATE:yyyymm}-{SEQ:5}`，`date_field=contract_date`，`on_exhaust=error`）
  - `type_definitions`：`PC`（header，standard）/ `PCL_STD`（line，material，1）/ `PCL_SVC`（line，service，0）
  - 绑定：`PC.number_sequence_id`、`PC.default_type_id → PCL_STD`
  - `line_type_assignments`：`PC + NULL 物料组 → PCL_STD`（rank 100 兜底）；服务物料组 → `PCL_SVC` 由行类型配置页维护，迁移不写死物料组 id
  - 参数：`pc_approval_threshold`（decimal 0）、`pc_over_release_mode`（enum warn，`warn|block`），`domain='procurement'`，`target_bo='purchase_contract'`
- [x] T3.2 `meta/core/doc_flow_schema.py` 增 `POOL_PURCHASE_CONTRACT = "purchase_contract"`
- [x] T3.3 `meta/migrations/v289__purchase_contract_doc_flow_rule.py`
  - `purchase_contract_line_release`：`purchase_contract_line.contract_qty → purchase_order_line.qty`，`pool=POOL_PURCHASE_CONTRACT`，`head_fk_field=order_id`，`display_fields=["line_no"]`，`ON CONFLICT DO UPDATE`
  - `rollback` 删除该规则
- 验收：三迁移 `verify PASS`；二次执行 `[SKIP]`；规则 14 列与 Spec §6.1 逐列一致。

## 阶段 4：审批接线

- [x] T4.1 `meta/migrations/v290__purchase_contract_approval.py`
  - 加 `approval_status`（v286 已含 → `[SKIP]`）
  - 策略 `PC_APPROVAL_DEFAULT`（`scope_bo='purchase_contract'`，`trigger_action='submit'`）
  - 条件：`net_amount >= 阈值`（读 `pc_approval_threshold`，缺省 0）；步骤：`1 / role / purchase_manager / any`
  - 权限码：`purchase_contract:approve` / `purchase_contract:reject`
- [x] T4.2 `meta/services/purchase_contract_approval_decision.py`
  - `_decide(target_status, approval_status, approver_required)`：写 `approved_by`（`params['approved_by']` 或 `context['actor']`）与 `approved_at`
  - 复核落库（`EFFECT_NOT_APPLIED` 防假成功）；同值 no-op；非 pending 返回 `INVALID_STATUS`
  - 走 `bo_framework.execute('purchase_contract', 'crud_update', payload)`
  - 实现修正：approve 同时接受 `draft` 与 `closed`（重开合同 C-PC-12 需重走审批）
- [x] T4.3 `meta/services/approval_task_service.py`
  - `APPROVAL_TASK_SPECS['purchase_contract'] = {table:'purchase_contracts', title_prefix:'采购合同审批', title_field:'contract_no', app_id:'purchasing', id_key:'purchase_contract_id'}`
  - `DECISION_ACTIONS['purchase_contract'] = {approve:'purchase_contract.approve', reject:'purchase_contract.reject'}`
- [x] T4.4 `meta/services/bo_action_registrations.py` 注册两个动作（`governance='audit'`，`idempotent=True`，`requires_auth=True`）
- 验收：`test_document_approval.py` 新 4 例通过；动作契约测试 2 例通过。

## 阶段 5：守卫与拦截器

- [x] T5.1 `meta/services/purchase_contract_guard_service.py`
  - 常量：`APPROVAL_NOT_REQUIRED/PENDING/APPROVED/REJECTED`、`APPROVAL_ACTIVE_ALLOWED`
  - `validate_contract_write`（C-PC-1~6、C-PC-14~16 的头侧）、`validate_contract_line_write`（C-PC-7~11、C-PC-13）、`is_frozen` 拦截（C-PC-15）、`_validate_reopen`（C-PC-12）、`_ensure_previous_chain`（C-PC-9）
  - 金额复用 `compute_line_amounts`（禁止第二套算法）
- [x] T5.2 `meta/core/interceptors/purchase_contract_guard_interceptor.py`
  - `priority=48`，受管对象：`purchase_contract` + `purchase_contract_line` + `purchase_order`（头/行）
  - `purchase_contract` 侧：`_resolve_submit_approval`（命中 → `pending` + 保持当前状态 + `extra['pc_approval']`）、`after_action` 建待办
  - `purchase_order` 侧：G-PC-1~14（仅当 `contract_line_id` / `contract_id` 非空时生效）
  - 超量处置读**合同头快照** `over_release_mode`（激活时从参数写入），不回读实时参数
  - 实现修正：命中审批时 `status` 回落原状态（draft 或 closed），不强制 draft
- [x] T5.3 注册拦截器（`meta/server.py` create_app 与 `meta/core/app_builder.py` with_interceptors 两处）
- [x] T5.4 合同行取价动作 `purchase_contract.price_line`（复用 `PurchasePricingService` 取价链路，写回 `unit_price` + `price_source`；手工行默认跳过，`force=true` 可覆盖；无命中回落 `manual`）
  - 实现：`meta/services/purchase_contract_price_action.py`（`_ContractLinePricingAdapter` 把合同行映射为订单行/头形状，过滤 `price_trace` 列）+ `bo_action_registrations.py` 注册（权限 `purchase_contract:update`，`idempotent=True`）
  - 测试：`test_purchase_contract_guard.py` 新增 4 例、`test_bo_action_contract.py` 新增 1 例
- 验收：合同守卫 16 条 + G 规则 14 条全部有对应用例；PO 无合同场景零行为变化。

## 阶段 6：测试与回归

- [x] T6.1 新建 `meta/tests/test_purchase_contract_guard.py`（C-PC-1~16 + G-PC-1~14，含 `closed→active` 重开正/反例、`fixed_price`/`time_and_material` 服务行释放、`milestone` 拒绝、零行合同不可激活、`is_frozen` 写拦截、`amount_limit` 低于已释放额被拒）— 48 例通过
  - 补漏：`computed_by: doc_flow_consumed` 派生余量字段按 BO 选池（采购合同池），新增 1 例回归
- [x] T6.2 新建 `meta/tests/test_purchase_contract_doc_flow.py`（规则 14 列 / 余量聚合 / 金额边 / v288 种子幂等）— 5 例通过
- [x] T6.3 扩 `test_document_approval.py`（4 例）、`test_bo_action_contract.py`（3 例）、`test_permission_coverage.py`（6 码）
- [x] T6.4 回归：`test_purchase_order_guard.py`（39 例）、`test_sales_contract_guard.py`（39 例）零失败
- 验收：新增全绿 + 既有零失败。

## 阶段 7：Spec 回写与提交

- [x] T7.1 回写 Spec：实际迁移号、索引数、用例数、实现修正（见 Spec §19）
- [x] T7.2 `git add` 指定文件 → `git commit`（Conventional Commits，中文正文）
- [x] T7.3 提交后核验：`git log --oneline -1` / `git status --short`

## 阶段 8：类型 / 行类型 / 上下游复核修补（Spec §20）

- [x] T8.1 G-PC-15 计量单位一致：`validate_line_write` 紧跟 G-PC-9，`link_changed or qty_changed` 门禁
- [x] T8.2 G-PC-16 物料一致：`_load_contract_line` SELECT 增补 `item_id`，同函数同门禁
- [x] T8.3 `line_defaults` 追加 `service_start_date` / `service_end_date`（只填空不覆盖）
- [x] T8.4 `order_defaults` 追加 `org_id`；G-PC-4 增 `org_id` 不一致拦截
- [x] T8.5 测试：guard 新增 6 例 → **54 passed**；回归 doc_flow 5 / PO guard 39 / SC guard 39 全绿
- [x] T8.6 Spec §7.2 增列 G-PC-15/16、§20.4 回写实测用例数，commit 后核验

---

## 风险闸门（任一命中即停）

1. `sync_schema --check` 出现**既有表**漂移 ⇒ 停，先查是否 DDL 手写不一致。
2. 审批命中时 `status` 未回落 ⇒ 待办建不出来（销售合同已踩过；本实现回落原状态）。
3. G-PC-* 在无 `contract_id` 的 PO 上误触发 ⇒ 用「先判空再校验」短路。
4. `rollback` 删列在 SQLite 不可用 ⇒ 与 v178/v179 一致，只删策略/索引/表，保留列。
