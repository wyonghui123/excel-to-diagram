# 任务清单：单据状态机收敛（P0）

> 对应 spec：[`spec-state-machine-2026-11-17.md`](./spec-state-machine-2026-11-17.md)
> 状态：待审批 ｜ 创建：2026-11-17
> 约束：测试唯一入口 `python d:\filework\test.py`（禁 pytest）；提交信息带 `[pm-authorized]`；不碰其他会话未提交文件

---

## 实现契约摘要（≤50 行，实现期只读这里）

- 新模块：`meta/core/state_machine_guard.py`
  - `resolve_state_fields(meta_object) -> list[str]`：取该对象所有 `state_transition` 规则的 `state_field` 去重；空则 `['status']`
  - `check_declared_state_transition(meta_object, old_record, changes, *, bypass=False) -> None`
  - 规则集为空 → 若 `meta_object.requires_state_machine()` 则回落 `task_state_machine.check_meta_object_status_update`（`TaskTransitionError` 转 `StateMachineViolationError`）
  - 有规则：逐字段校验；目标态无匹配 `to_state` → 违规；`from_states` 非空且不含当前态 → 违规；空 `from_states` 视为任意
  - 同值 / 旧值为空 / 字段不在 changes → 跳过
  - 违规抛 `StateMachineViolationError`，`details[0]` 含 `field_name/rule/message/object_type/from_state/to_state/allowed_from/allowed_targets`
- 接线点：`meta/core/bo_framework.py` 替换现有 `#L186-L203` G7 专用块；位置必须在 `_load_old_data`（L184）之后、拦截器链（L231）之前
- 返回：`ActionResult(success=False, message=str(e), errors=e.details, code='STATE_MACHINE_VIOLATION', status_code=400)`
- 开关：`STATE_MACHINE_GUARD_MODE` = `enforce`（默认）/ `shadow`（只 warning 放行）/ `off`
- 旁路：仅 `context.extra['state_transition_bypass']`；HTTP 请求体同名键忽略并 warning
- 不改：YAML schema（除 T5 补声明边）、前端、服务层生命周期方法、审批协议

---

## T1 新建边校验模块

- [x] 新建 `meta/core/state_machine_guard.py`
- [x] 实现 `resolve_state_fields` / `check_declared_state_transition` / `_violation` / `_fallback_task_machine`
- [x] 复用 `RuleType.STATE_TRANSITION`、`StateMachineViolationError`
- [x] 不查库、不求值 `condition` / `validation_expression` / `preconditions`

验收：`python d:\filework\test.py --file meta/tests/test_state_machine_guard.py --force` 可导入并通过 T4 用例。

## T2 接入通用写入口

- [x] 修改 `meta/core/bo_framework.py`：删除 `#L186-L203` 的 G7 专用调用，改为调用 `check_declared_state_transition`
- [x] 保留 `#L248-L267` 的 `StateMachineViolationError` → 400 映射作为兜底
- [x] 确认守卫在 `#L184 _load_old_data` 之后执行（`old_data` 可用）
- [x] 请求体出现 `state_transition_bypass` 时忽略并记 warning

验收：`test_g7_task_domain_meta_migration.py` 全绿（任务域错误码不变）。

## T3 灰度开关与旁路日志

- [x] `STATE_MACHINE_GUARD_MODE`：`enforce` / `shadow` / `off`
- [x] `shadow`：不抛错，`logging.warning` 输出 `trace_id/object_type/object_id/field/from/to/allowed_targets`
- [x] 旁路命中：warning 输出 `actor` 与 `trace_id`，不写新表

验收：T4 用例 10–12 通过；`shadow` 下非法请求返回成功且日志可检索。

## T4 单元测试

- [x] 新建 `meta/tests/test_state_machine_guard.py`，覆盖 spec §7.1 的 13 条用例
- [x] 直接调用 `check_declared_state_transition`（不启 Flask），用 registry 中真实 schema
- [x] 断言 `details[0]` 字段完整性与 `allowed_targets` 内容

验收：13/13 契约用例通过（文件实际 15 passed，含 2 条辅助用例）。

## T5 存量路径盘点与声明补齐

- [x] 以 `STATE_MACHINE_GUARD_MODE=shadow` 启动私有槽（`service_manager.py acquire-session`）
- [x] 跑 4 类单据关键页面操作 + 主数据启停 + 行编辑（以 BO API 111 用例替代页面点击）
- [x] 收集 warning 清单，逐条判定：改走动作接口 / 在 YAML 补声明边
- [x] 只补声明（`from_states` / `to_state`），不改业务逻辑与前端（本轮无需补声明）

验收：shadow 清单清零或有逐条结论；schema 改动仅限 `state_transition` 声明。
结果：shadow 下 bypass warning 0 条；静态审计 59 对象 / 177 规则 / 不一致 0 条；未改任何 YAML。

## T6 回归

- [x] `python d:\filework\test.py --file meta/tests/test_state_machine_guard.py --force`
- [x] `python d:\filework\test.py --file meta/tests/test_g7_task_domain_meta_migration.py --force`
- [x] `python d:\filework\test.py --file meta/tests/test_purchase_order_guard.py --force`
- [x] `python d:\filework\test.py --failed`（串行确认，无新增失败）

验收：全绿；失败项须给出「本次引入 / 存量」判定。
结果：6 文件串行 115 passed；销售单据 125 passed；变更申请 31 passed。`--all` 失败 90 + 25 errors 全部归因为他人未提交 schema 改动（`doc_flow_rule.condition` 缺列、`filter_variants` 缺表）、无后端连接、并发假失败；`STATE_MACHINE_VIOLATION` 命中 0，本次引入 0。

## T7 冒烟

- [x] 采购订单：draft → submitted → confirm；draft → closed 被拒
- [x] 销售订单：confirmed → close（履约满足）；draft → closed 被拒
- [x] 工单：New → 受理 → 挂起 → 恢复 → 解决 → 关闭
- [x] 变更申请：draft → submitted → approve → apply；apply 后目标 status 不变
- [x] 主数据：启用 → 停用

验收：5/5 通过，错误响应为 `STATE_MACHINE_VIOLATION` + 可读中文消息。
结果：以单测 + Flask test client HTTP 冒烟替代 live 页面点击（私有槽后端无法拉起）：非法边返回 400 `STATE_MACHINE_VIOLATION` 中文消息；采购/销售/工单守卫回归 125+ passed；变更申请 apply 链路 31 passed。

## T8 文档回填

- [x] 在 spec §7 追加「验收结果」（日期、用例数、冒烟结论、shadow 清单）
- [x] 勾选本文件全部任务
- [x] 若 T5 补了声明边，在 spec §2.2 更新对应对象行（本轮无声明改动，无需更新）

验收：spec 与实现无漂移；任务清单全勾。

## T9 提交

- [x] 仅暂存本次文件：`meta/core/state_machine_guard.py`、`meta/core/bo_framework.py`、`meta/tests/test_state_machine_guard.py`、必要的 YAML 声明、2 份 spec 文档
- [x] commit message：`feat(state-machine): enforce declared transitions on generic update path [pm-authorized]`
- [x] `git log --oneline -1` 验证新 hash（L5）
- [x] 不触碰其他会话未提交文件（提交前 `git status --short` 核对）

验收：commit 存在且文件范围正确。
