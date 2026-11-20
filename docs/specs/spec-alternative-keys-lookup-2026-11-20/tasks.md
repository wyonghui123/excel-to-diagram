# 任务清单：Alternative Keys A 组 + 按键反查（步骤 ②）

> 依据：同目录 `spec.md`。完成一项即打 `[x]`，并按「验证」列取证。全程不 commit、不重生成 `generated_schema.sql`、不在真实库执行 v318。

## T0 前置

- [x] T0.1 开工前记录 `git status --short`，实施期间不触碰 `sales_order.yaml` / `vendor_invoice*.yaml` / `generated_schema.sql`
  - 验证：收尾 `git status --short` 中这三类仍是开工前的 M 状态，无本次新增改动

## T1 解析器

- [x] T1.1 `meta/core/yaml_loader.py::parse_alternative_keys`：`lookup` 默认改 `False`（`MetaAlternativeKey.lookup` 默认同步改 `False`）
  - 验证：`test_alternative_key_lookup_api.py` 15 passed；`TestAlternativeKeyParsing.test_lookup_defaults_false` 通过
- [x] T1.2 同函数补 `primary` ↔ `business_key` 一致性校验（business_key 非空时必须集合相等，否则 `ValueError`）
  - 验证：`test_primary_inconsistent_with_business_key_raises` / `test_primary_allowed_without_business_key` 通过；全量 250 schema 加载无报错
- [x] T1.3 `meta/core/business_key_resolver.py`：`BusinessKeyGroup` 增 `lookup`；`business_key`/`conflict_key` 来源固定 `lookup=False`；新增 `resolve_lookup_keys`
  - 验证：`test_business_key_resolver.py` 24 passed

## T2 YAML 声明

- [x] T2.1 `items.yaml`：`code`(unique+lookup+primary) + `barcode`(unique+lookup)；删除 `idx_item_barcode`
- [x] T2.2 `party.yaml`：`code`(unique+lookup+primary)
- [x] T2.3 `sales_quotation.yaml` / `sales_contract.yaml` / `purchase_order.yaml` / `purchase_contract.yaml` / `requisition.yaml` / `delivery.yaml` / `customer_invoice.yaml`：各自 `*_no`(unique+lookup)
  - 验证：`python meta/tools/lint_metamodel.py --keys` → 250 schema(s), 0 violation
  - 未做：`customer_account` / `vendor_account`（无 `code` 字段）、`sales_order`（他人并发改动）

## T3 反查端点

- [x] T3.1 `meta/api/bo_api.py` 新增 `GET /api/v2/bo/<object_type>/lookup`（注册在 `/<object_type>/<path:obj_id>` 之前），参数 `key` / `value` / `fields`
  - 验证：`TestRouteMatching` 断言 `/api/v2/bo/item/lookup` 命中 `bo_v2.lookup_bo_by_alternative_key`
- [x] T3.2 处理链按 spec §5：`resolve_lookup_keys` → 组合列查询（`ds.query`，租户谓词由重写层注入）→ 0/多/单三态 → `_check_single_bo_in_dim_scope` + `bo.read` + `mask_record` + `fields` 裁剪
  - 验证：新用例覆盖 200 / 404 / 400 / 409 / 字段裁剪 / dim scope 拒绝 / read 失败

## T4 测试

- [x] T4.1 新建 `meta/tests/test_alternative_key_lookup_api.py`（命中、组合键、未命中、非法 key、缺值、`unique:false` 多命中、`fields` 缩窄、路由匹配、真实 YAML 声明）
  - 验证：15 passed
- [x] T4.2 回归 `test_yaml_loader.py`(53) / `test_metadata_driven_validator.py`(50) / `test_schema_generator.py`(11) / `test_business_key_resolver.py`(24)
  - 验证：`python d:\filework\test.py --file <绝对路径>` 全绿

## T5 文档与收尾

- [x] T5.1 修正 `analysis-head-product-model-comparison.md` §13.3（无 code 的两对象移出、单据键名改真实字段、标注 sales_order 跳过）与 §13.6 第 2 步计数
- [x] T5.2 汇总「做 / 不做 / 偏差」交用户确认；不 commit
