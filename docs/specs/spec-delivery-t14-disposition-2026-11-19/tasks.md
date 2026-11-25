# T14 任务清单 — 签收差异处置 / 方向单 / backorder

> 契约: `spec.md`（同目录，决策完备）
> 执行顺序固定；每步完成即勾选，不跳步。

| # | 任务 | 文件 | 完成判据 |
|---|---|---|---|
| T14-1 | 迁移 v310：建 `delivery_dispositions` + 唯一索引 + `type_definitions` 4 列 + 3 组枚举 | `meta/migrations/v310__delivery_disposition.py` | `migrate/verify/rollback` 齐备；临时副本连跑两次终态一致 |
| T14-2 | 声明表 schema 并重新生成 | `meta/schemas/delivery_disposition.yaml`、`meta/schemas/generated_schema.sql`、`.schema_version.json` | `sync_schema --generate` 成功；`--check --against meta/architecture.db` 0 drift |
| T14-3 | 交付类型配置扩展 | `meta/core/delivery/lifecycle.py` | `DeliveryTypeConfig` 增 4 字段；非法 `backorder_policy` 抛 `DLV_CONFIG_INVALID`；T13a 测试仍全绿 |
| T14-4 | 事件名登记 | `meta/core/event_names.py` | 5 个两段式事件名进入 `ALL_EVENTS`；`validate_event_name` 通过 |
| T14-5 | 处置服务 | `meta/services/delivery_disposition_service.py` | `propose/approve/execute/cancel/decide_backorder` + `open_qty` + `enqueue_discrepancy`；异常带 `DLV_*` |
| T14-6 | 单测 | `meta/tests/test_delivery_disposition.py` | spec §4.6 的 11 条断言全绿 |
| T14-7 | 迁移与回归验证 | — | `sync_schema --check` 0 drift；`test_delivery_action_service` / `test_receipt_service` / `test_shipment_service` / `test_migrations_contracts` 全绿 |
| T14-8 | 分类提交 | — | `[pm-authorized]` 前缀；`feat(backend)` / `test` / `docs` 三笔，只 add 本任务文件 |

## 明确不做

- 不接 API / BO Action / 前端；
- 不改 `receipt_service` / `shipment_service` 过账判定与 `confirm_received`；
- 不调用 `InventoryAdjustmentService`（`scrap_poster` 留待 T15 注入）；
- 不实现 `returnable_qty`（T16）。
