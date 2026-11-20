# 任务清单：P2-0/P2-1（数据层 + 纯策略）

> 对应 [`spec.md`](spec.md) · 状态：**已实施（待提交审批）**
> 执行约束：不 commit；主工作树存在他人未提交改动。

## 任务

- [x] **T1** SO 头/行配对字段 + partial unique 索引 + `internal_po` 枚举
  - 文件：`meta/schemas/sales_order.yaml`、`meta/schemas/sales_order_line.yaml`
  - 验收：`source_purchase_order_id` / `source_purchase_order_line_id` 存在且 nullable；`price_source` 含 `internal_po`
- [x] **T2** AP 直发锚点 + 匹配模式枚举
  - 文件：`meta/schemas/vendor_invoice_line.yaml`、`meta/schemas/vendor_invoice.yaml`
  - 验收：`shipment_line_id` 存在（target = `shipment_line`）；`match_mode` 含 `shipment_based`
- [x] **T3** 迁移 v317：加列 → 放宽两处 CHECK → 建部分唯一索引
  - 文件：`meta/migrations/v317__internal_iso_pairing_fields.py`
  - 验收：对旧库连续执行两次均 exit 0，第二次全部 SKIP，`verify()` OK
- [x] **T4** 重新生成结构快照
  - 文件：`meta/schemas/generated_schema.sql`
  - 验收：`--check --against snapshot` 合计差异 0（OK）；`.schema_version.json` 未改
- [x] **T5** 纯策略模块
  - 文件：`meta/services/internal_trade_policy.py`
  - 验收：时点/直发/退货计划纯函数；非法时点、越界数量、越界金额抛对应异常；对手单缺失返回 exception
- [x] **T6** 新增纯函数单测
  - 文件：`meta/tests/test_internal_iso_policy.py`
  - 验收：默认 departure；arrival → received；直发三态；退货双方向；守卫边界（36 passed 集合内）
- [x] **T7** T8 schema 扫描扩展
  - 文件：`meta/tests/test_internal_trade_ssot.py`
  - 验收：四个新结构断言通过，原有两条不回归
- [x] **T8** 全量验证与汇报
  - 验收：snapshot 比对 OK；单测 73/73；漂移测试 4/4；Ruff `E9,F821,F401` All checks passed

## 执行顺序

T1 → T2 → T3 → T4 → T5 → T6 → T7 → T8（已完成）。

## 不做

- 不实现 P2-2 配对服务、P2-3 行守卫、P2-4 匹配重算。
- 不写依赖真实 pair 数据的集成用例（T1-T7）。
- 不改历史迁移文件、不动 `.schema_version.json`、不 commit。
