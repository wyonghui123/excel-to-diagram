# 供应商寻源 P0 任务清单（tasks.md）

> 依据：`spec.md`（实现契约）+ `docs/specs/spec-supplier-sourcing-object-model-2026-11-20.md` v1.2。
> 状态：待审批。未批准不执行。
> 测试入口：`python d:\filework\test.py --single <file>`。

## T1 数据层与元数据（P0-1）

- [x] T1.1 新建 `meta/migrations/v325__supplier_sourcing.py`
  - 建 5 表 + 4 归属列 + 16 索引；`rate_tables.type` CHECK 扩展为 `standard/contract/promotion/quotation/quote/agreement/bpa`（重建表，保留数据/索引/视图）。
  - 种子：2 头类型 + 2 行类型、2 编号序列（RFQ/RFI）、9 权限码、审批策略 `SN_AWARD`、3 控制参数、1 菜单。
  - `migrate/verify/rollback` 全幂等。
- [x] T1.2 更新 `meta/schemas/rate_table.yaml`：`type.enum_values` 增补 `quotation`（并覆盖引擎已用的 quote/agreement/bpa）。
- [x] T1.3 新建 `meta/schemas/supplier_negotiation.yaml`（`generic_api_mode: read_only`；rules 5 条；detail tabs：fields/stage_indicator/bid_comparison(custom)/history；list queues/markers）。
- [x] T1.4 新建 `meta/schemas/supplier_negotiation_line.yaml`。
- [x] T1.5 新建 `meta/schemas/supplier_negotiation_supplier.yaml`。
- [x] T1.6 新建 `meta/schemas/supplier_response.yaml`。
- [x] T1.7 新建 `meta/schemas/supplier_response_line.yaml`。
- [x] T1.8 重新生成 `meta/schemas/generated_schema.sql`（`python -m meta.tools.sync_schema --generate`；不可用则手工同步同段 DDL）。

验收：迁移连续跑两次第二次全 `[SKIP]`；`PRAGMA table_info` 能看到 4 个新列；YAML 可被 registry 加载（启动无报错）。

## T2 服务层（P0-2）

- [x] T2.1 `meta/services/supplier_negotiation_service.py`
  - `SupplierSourcingError`；`publish/close/start_evaluation/cancel/convert_to_rfq`；`effective_responses`；`line_awarded_qty`。
- [x] T2.2 `meta/services/supplier_response_service.py`
  - `submit_response`（修订取号 N-24）、`withdraw_response`、`effective_responses`。
- [x] T2.3 `meta/services/supplier_compare_service.py`
  - `build_comparison`（sealed/blind 可见性、有效响应、行级矩阵、汇总）。
- [x] T2.4 `meta/services/supplier_award_service.py`
  - `award`、`project_price_facts`（幂等）、`create_po_drafts`（幂等、按供应商分组）。
- [x] T2.5 改造 `meta/services/purchase_pricing_service.py::_scoped_tables`
  - 增 `supplier_party_id` 过滤（订单有供应商时，仅空或同供应商命中）。
- [x] T2.6 改造 `meta/services/stage_indicator_service.py`
  - 支持 `props.stages` 内联阶段。

验收：服务单测覆盖主路径 + 错误码；重复授标不产生重复数据。

## T3 API 与注册（P0-3）

- [x] T3.1 新建 `meta/api/supplier_sourcing_api.py`（9 个端点，权限装饰器，错误映射）。
- [x] T3.2 `meta/server.py` 注册 `supplier_sourcing_bp`（`sourcing_bp` 之后）。
- [x] T3.3 若 `app_builder` 有独立蓝图登记表，同址补齐。

验收：端点 401/403/404/422 契约正确；comparison 在 sealed 截止前 403。

## T4 前端（P0-4）

- [x] T4.1 新建 `src/components/common/ObjectPage/BidComparison.vue`（矩阵 + 状态操作条 + 空态/错误）。
- [x] T4.2 新建 `src/components/common/ObjectPage/AwardDialog.vue`（行级拆分授标 + 前端超量校验）。
- [x] T4.3 `src/views/ObjectDetailPage.vue` 增加 `#section-bid_comparison` 插槽（仅 `supplier_negotiation`）。
- [x] T4.4 列表队列/标记/阶段/时间线全部由 T1.3 YAML 提供，不改列表组件。

验收：`npm run build` 通过；详情页能打开比价页签并发起授标。

## T5 测试与验证（P0-5）

- [x] T5.1 `meta/tests/test_supplier_sourcing.py`
- [x] T5.2 `meta/tests/test_supplier_compare_api.py`
- [x] T5.3 `meta/tests/test_supplier_award.py`
- [x] T5.4 回归 `meta/tests/test_purchase_pricing_service.py`
- [x] T5.5 依次执行：
  1. `python d:\filework\test.py --single meta/tests/test_supplier_sourcing.py`
  2. `python d:\filework\test.py --single meta/tests/test_supplier_compare_api.py`
  3. `python d:\filework\test.py --single meta/tests/test_supplier_award.py`
  4. `python d:\filework\test.py --single meta/tests/test_purchase_pricing_service.py`
  5. `npm run build`

验收：全部通过；迁移幂等复跑通过；汇总结果附命令与输出。

## 依赖顺序

```
T1.1 → T1.2/T1.3~T1.7 → T1.8
        ↓
T2.1 → T2.2 → T2.3 → T2.4
        ↓
T3.1 → T3.2
        ↓
T4.1/T4.2 → T4.3
        ↓
T5.1~T5.5
```

## 完成定义（DoD）

- [x] 9 个端点可用，权限与错误码符合 spec。
- [x] 授标写回价格事实与 PO 草稿幂等。
- [x] sealed 截止前不可见。
- [x] 测试与构建全绿，输出已附。
- [x] 未经用户授权不提交 git。
