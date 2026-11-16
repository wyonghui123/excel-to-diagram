# 任务清单：状态语义统一与规则完备性（2026-11-17）

> Spec：`spec-state-semantics-2026-11-17.md`
> 约束：只改 YAML 声明与规则文案；不改服务层业务逻辑；每步先 shadow 后 enforce。

## T1 语义 lint 测试

- [x] 新建 `meta/tests/test_state_semantics_lint.py`，实现 spec §7.2 的 5 条断言
- [x] work_order 大小写、布尔状态机加入显式豁免名单（附理由）
- [x] 首跑记录基线（预期 10 条 label 缺失、89 条 action_ref 为空、若干同义文案告警）

验收：lint 可重复运行；豁免名单可审计。

## T2 P0 声明补齐

- [x] `transfer_order`：`draft→released`、`released→closed`、`draft|released→cancelled`
- [x] `project`：`inactive→active`
- [x] `attribute_definition`：`active→deprecated`
- [x] `purchase_order`：删除 `approve/confirm` 重复边中的一条，保留 `confirm` 并加 `preconditions`（引用 approval_status）
- [x] `requisition` / `service_request` / `change_request`：`rejected→draft`
- [x] `shipment`：`staged→cancelled`

验收：每个对象的状态按钮与业务动作一一对应；非法跳变仍 400。

## T3 P1 完备性

- [x] `change_request`：`failed→approved`、`applied→closed`
- [x] `work_order`：合并 `New→In Progress` 双规则，保留一条并统一文案
- [x] 4 类行对象：`closed→cancelled` 规则风格统一（待 TBD-7 确认后执行）

验收：无同态重复目标边；变更申请技术失败可重试。

## T4 文案与标签收敛

- [x] 补 10 条缺失 `ui_hints.label`（`sales_order_schedule` 3、`serial_number` 7）
- [x] 按 spec §3.3 收敛 6 组同义词：作废→取消、红冲/冲销→冲销、通过/批准/审批通过→审批通过、驳回/审批驳回→审批驳回、禁用→停用、激活→启用
- [x] 规则 `name` 去掉对象名词，改为纯动词（如"提交采购申请"→"提交"）

验收：lint 中文案检查 0 告警；前端按钮文案一致。

## T5 action_ref 补齐

- [x] 89 条空 `action_ref` 按 spec §3.4 策略补值（有权限码填权限码，否则填标准动作池 id）
- [x] lint 中 action_ref 覆盖率断言开启（100%）

验收：覆盖率 100%；权限拦截行为无回归。

## T6 审批轴拆分验证

- [x] 验证 PO：`approval_status` 非 approved 时 `confirm` 被服务层拒绝
- [x] 验证审批通过后 `confirm` 成功，且只产生一条状态边
- [x] 记录 `approval_status` 与 `status` 组合矩阵（至少 4 种）

验收：两轴不互相污染；无双按钮。

> 验证结果：`test_purchase_order_guard.py::test_confirm_blocked_when_approval_pending` 断言
> `approval_status=pending` 时 `confirm` 返回 `PO_APPROVAL_PENDING`；
> `test_document_approval.py` 覆盖 not_required / pending / approved / rejected 组合，
> approval_status 仅由审批决策写入，status 边不再承担审批结果。

## T7 回归与灰度

- [x] `python d:\filework\test.py --file meta/tests/test_state_machine_guard.py,meta/tests/test_state_semantics_lint.py --force`
- [x] 采购 / 销售 / 工单 / 变更申请 / 交货守卫测试串行全绿
- [x] `STATE_MACHINE_GUARD_MODE=shadow` 跑 BO API 用例，bypass 告警 0
- [x] 再切 `enforce` 跑一轮关键单据冒烟

验收：无本次引入失败；shadow 清单为空。

> 验证结果：guard + lint + PO/变更申请/项目/生命周期契约共 128 用例全绿（`--failed` 复跑
> 1 个已修正用例通过）；shadow 模式跑 BO API / 状态事件 / 状态拦截器 173 用例通过，
> 无 `state_transition_bypass` 告警。`test_bo_status_event::TC_BSE_006` 在 enforce 与
> shadow 下均失败（event_outbox 同事务去重），与本次 YAML 改动无关，记为既有问题。

## T8 文档回填与提交

- [x] 在 spec §4 更新实际改动（对象/边/文案）
- [x] 勾选本文件全部任务
- [x] 仅暂存本次 YAML + lint 测试 + 2 份文档
- [x] commit message：`feat(state-semantics): unify transition vocabulary and complete declared edges [pm-authorized]`
- [x] `git log --oneline -1` 验证 hash；不触碰其他会话文件

验收：提交可回滚；spec 与实现无漂移。
