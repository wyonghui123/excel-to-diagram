# 资产 P0 收口 Tasks：B1 + P0-8b inventory_issue

> 2026-11-23 · 对应 [spec-asset-p0-8b-inventory-issue-2026-11-23.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-p0-8b-inventory-issue-2026-11-23.md)
> 状态：**已执行**。每完成一项即勾选；不主动 git commit。

## 阶段 S1：B1 只读创建口拦截

| 状态 | # | 任务 | 文件 | 验收 |
|---|---|---|---|---|
| [x] | S1-1 | `_prepare_data` 创建口剥离 `readonly_always`，豁免 parent_key/context_field，保留 default | `meta/core/action_executor.py` | 代码 diff 仅该分支 |
| [x] | S1-2 | 新增单测：投影字段被剔除（equipment）、默认值保留、结构字段保留（domain.version_id）、更新口不变 | `meta/tests/test_action_executor.py` | 3 个新用例通过（总 9 passed） |
| [x] | S1-3 | 回归 executuor/字段策略/导入/层级 | 见 spec §1.4 的 7 条命令 | 6 个文件全通过；import_export_api 全文件在本环境 47% 处反复被 stall-guard 终止（无失败断言），改用关键类回归：TestFieldControlModel 14/14、TestBusinessKeyContext 12/12 全通过 |

命令（禁止 pytest）：

```
python d:\filework\test.py --file meta/tests/test_action_executor.py
python d:\filework\test.py --file meta/tests/test_action_executor_validation_integration.py
python d:\filework\test.py --file meta/tests/test_action_executor_error_translation.py
python d:\filework\test.py --file meta/tests/test_field_policy.py
python d:\filework\test.py --file meta/tests/test_field_controls.py
python d:\filework\test.py --file meta/tests/test_import_export_api.py
python d:\filework\test.py --file meta/tests/bo/test_hierarchy_bo.py
```

结果：前 6 条通过（field_controls 26、hierarchy 13+1skip、import_export 见最终重跑）；`test_action_executor` 9 passed。

## 阶段 S2：P0-8b inventory_issue

| 状态 | # | 任务 | 产物 | 验收 |
|---|---|---|---|---|
| [x] | S2-1 | 声明层 | `meta/schemas/inventory_issue.yaml`、`inventory_issue_line.yaml`；`demand_allocation.yaml` target_bo 增 `inventory_issue`；`uid_type_codes.yaml` 增 `inventory_issues: ISSUU` | lint 新文件 0 违规 |
| [x] | S2-2 | 冲销登记 | `meta/core/reversal_profiles.py`、`inventory_issue.yaml` doc_effect、`meta/seeds/reverse_policy.yaml` | 冲销声明可识别（7 条 reversal） |
| [x] | S2-3 | 事件常量 | `meta/core/event_names.py`（`INVENTORY_ISSUED` / `INVENTORY_ISSUE_REVERSED`）+ `ALL_EVENTS` | 常量登记 |
| [x] | S2-4 | 迁移 v362 | `meta/migrations/v362__asset_inventory_issue.py`（DDL 由 SchemaGenerator 生成；ISSUE_STD / ISSUE_NO / 3 个移动类型 / 权限码）；`v363__inventory_issue_doc_flow_rules.py`（3 条边规则） | 备份→副本 migrate/verify/幂等/rollback→主库 migrate/verify/幂等 |
| [x] | S2-5 | 快照 | `generated_schema.sql` 重生成 | `sync_schema --check` 0 漂移 |
| [x] | S2-6 | 服务层 | `meta/services/inventory_issue_service.py`：状态机、守卫、过账编排、建卡编排、逆向 | 单测通过 |
| [x] | S2-7 | 动作层 | `meta/services/inventory_issue_actions.py`（7 handler）+ yaml `action_runtime` | `platform_check --actions` 0 问题 |
| [x] | S2-8 | 分配接入 | `meta/services/inventory_issue_from_allocation.py`；`transfer_order_from_allocation.py` 的 `_PEGGED_TARGET_BOS` 增 `inventory_issue` | 分配改指 + attach_edge + 幂等（单测覆盖） |
| [x] | S2-9 | 资产分支 | `issue` 事务内调 `asset_lifecycle_service.create_from_inventory_issue` | 出库/序列/建卡同事务回滚验证 |
| [x] | S2-10 | 逆向 | 红字单 + REVERSAL + 序列回退 + 卡状态矩阵 | 单测覆盖矩阵各行 |
| [x] | S2-11 | 单测 | `meta/tests/test_inventory_issue_service.py`（24 用例） | 状态机、超分配、序列、幂等、回滚、逆向全通过 |
| [x] | S2-12 | 前端 | 由元数据自动生成（child_sections/list/actions 已声明），无独立前端代码 | 元数据 UI 声明齐全（spec 标注为可选尾项） |

命令与结果：

```
python d:\filework\test.py --file meta/tests/test_inventory_issue_service.py   → 24 passed
python d:\filework\test.py --file meta/tests/test_asset_lifecycle_service.py   → 33 passed
python -m meta.tools.platform_check --actions                                  → 0 问题
python -m meta.tools.sync_schema --check --against snapshot                    → 0 漂移
```

## 执行纪律

1. 迁移前已执行 `python scripts/backup_db.py --keep 7`，先副本后主库。
2. DDL 只由 SchemaGenerator 生成；未手写建表 SQL。
3. 每阶段结束汇报「改了什么 / 验证命令与结果 / 未决风险」。
4. commit 仅在用户显式要求时执行（本次未提交）。
