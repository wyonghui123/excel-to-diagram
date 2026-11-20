# 供应商寻源 P0 验收清单（checklist.md）

> 依据：`spec.md` + `docs/specs/spec-supplier-sourcing-object-model-2026-11-20.md` v1.2。

## 数据层与元数据

- [x] `v325__supplier_sourcing.py` 建 5 表、4 归属列、16 索引，`migrate/verify/rollback` 幂等（连跑两次第二次全 `[SKIP]`）
- [x] `rate_tables.type` CHECK 扩展 `quotation/quote/agreement/bpa`，`rate_table.yaml` 枚举同步
- [x] 5 个对象 YAML 可被 registry 加载，字段与 DDL 列逐一对齐（11 处 `type: enum` 已修正为 `string` + `enum_values`）
- [x] `generated_schema.sql` 已重生成且包含 5 张新表
- [x] 种子：2 头类型 + 2 行类型、RFQ/RFI 序列与绑定、11 权限码、`SN_AWARD` 审批策略、3 控制参数、1 菜单

## 服务层

- [x] 谈判服务：publish/close/start_evaluation/cancel/convert_to_rfq/effective_responses/line_awarded_qty
- [x] 响应服务：submit_response（修订递增）、withdraw_response、N-24 有效响应
- [x] 比价服务：sealed 截止前 403、blind 脱敏、行级报价矩阵与汇总
- [x] 授标服务：行级拆分、超量校验、响应头/头状态、逐行审计、`project_price_facts` 与 `create_po_drafts` 幂等
- [x] 取价引擎 `_scoped_tables` 增加 `supplier_party_id` 过滤，原优先级不变
- [x] `stage_indicator_service` 支持内联阶段并有单测覆盖

## API 与注册

- [x] 9 个端点按 spec §7 落地，统一 `login_required` + `require_permission`
- [x] 错误码映射：400 参数 / 403 sealed / 404 不存在 / 422 业务校验
- [x] `meta/server.py` 与 `meta/core/app_builder.py` 均注册 `supplier_sourcing_bp`

## 前端

- [x] `BidComparison.vue`：状态条/操作条、行级矩阵、汇总、sealed 空态
- [x] `AwardDialog.vue`：逐行多选拆分授标、前端超量校验、成功/失败反馈
- [x] `ObjectDetailPage.vue` 接入 `#section-bid_comparison`
- [x] `npm run build` 通过

## 测试与验证

- [x] `test_supplier_sourcing.py`：12 用例通过（迁移幂等、publish 校验、close/cancel、convert、修订 N-24、内联阶段）
- [x] `test_supplier_compare_api.py`：4 用例通过（sealed 403、open 矩阵、有效响应、blind 掩码）
- [x] `test_supplier_award.py`：5 用例通过（拆分、超量、幂等、price_only、审计）
- [x] `test_purchase_pricing_service.py`：8 用例通过（含新增供应商过滤）
- [x] 全程未使用 pytest，统一 `python d:\filework\test.py --single <file>`
- [x] 未经授权未执行 git 提交
