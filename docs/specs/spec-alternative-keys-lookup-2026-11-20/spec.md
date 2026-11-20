# Alternative Keys A 组 + 按键反查（落地步骤 ②）

> 来源：`docs/specs/analysis-head-product-model-comparison.md` §13.3 / §13.6 第 2 步
> 前置：步骤 ① 已完成（`spec-business-key-identity-2026-11-20/`，未 commit）
> 状态：已实施（2026-11-20，未 commit；v318 未在真实库执行）

---

## 1. 取证结论（按语义取证，不按键名猜）

### 1.1 A 组对象的真实身份字段

| BO | 真实身份字段 | 证据 | 判定 |
|---|---|---|---|
| `item` | `code`（业务键）、`barcode`（可空，EAN/GTIN） | `items.yaml:26` `business_key: [code]`、`:112-127` code 字段、`:755-766` barcode 字段（nullable, searchable）、`:928-929` 非唯一索引 `idx_item_barcode` | 做：`code`(primary) + `barcode` |
| `party` | `code` | `party.yaml:72-83` code + 字段级 `business_key: true` | 做：`code`(primary) |
| `sales_quotation` | `quote_no` | `sales_quotation.yaml:61,164` | 做：`quote_no` |
| `sales_contract` | `contract_no` | `sales_contract.yaml:44,130` | 做：`contract_no` |
| `purchase_order` | `order_no` | `purchase_order.yaml:46,220` | 做：`order_no` |
| `purchase_contract` | `contract_no` | `purchase_contract.yaml:52,139` | 做：`contract_no` |
| `requisition` | `requisition_no` | `requisition.yaml:42,100,659` | 做：`requisition_no` |
| `delivery` | `delivery_no` | `delivery.yaml:28,125` | 做：`delivery_no` |
| `customer_invoice` | `invoice_no` | `customer_invoice.yaml:30` | 做：`invoice_no` |
| `customer_account` | `relation_id`（与 party_relation 1:1）、`name` | `customer_account.yaml:50-57` 无 `semantics.business_key`；字段清单 `:110-411` 无 `code` | **不做**（§13.3 误判：无 code 字段） |
| `vendor_account` | `relation_id`、`name` | `vendor_account.yaml:61-69` 无 business_key；字段清单 `:107-337` 无 `code` | **不做**（同上） |
| `sales_order` | `order_no` | `sales_order.yaml:53,138` | **跳过**：该文件有他人未提交改动（L2） |

> §13.3 的「10 个 `code` 反查」表述与事实不符：单据类键名是 `*_no`，`customer_account` / `vendor_account` 根本没有 `code` 字段。本步按真实字段声明，并同步修正 §13.3 表格。

### 1.2 能力现状（步骤 ① 已建成，本步直接复用）

- `meta/core/business_key_resolver.py`：`BusinessKeyGroup(source,key_id,field_ids,unique)`、`resolve_business_keys`（含 primary 优先与同元组去重）、`resolve_unique_keys`（支配消解）、`resolve_index_keys`（alternative + conflict）、`resolve_primary_key`、`group_db_columns`、`unique_index_name`。
- `MetaAlternativeKey(id, fields, unique, lookup, primary)` 与 `MetaObject.alternative_keys` 已存在；`yaml_loader.parse_alternative_keys` 已做 id/字段/virtual/primary≤1 校验（`yaml_loader.py:537-613`）。
- `schema_generator.generate_create_index` 已按 `resolve_index_keys` 产出 `uidx_<table>_<cols>`（复用 `unique_index_name`，租户前导列沿用现值逻辑）。
- 运行期唯一性裁决已改为按组遍历（`metadata_driven_validator._check_business_key_composite`）。
- 通用 BO 读取链在 `meta/api/bo_api.py`，蓝图前缀是 **`/api/v2/bo`**（`bo_api.py:34`），仓库内**不存在** `/api/v1/objects` 路由。

### 1.3 与 §5.4 约定的两处偏差（按事实修正，不是新增自由设计）

| §5.4 原文 | 实际 | 本步采用 |
|---|---|---|
| `GET /api/v1/<object_type>/lookup?<field>=<value>` | 无 v1 通用对象路由；真实读取链在 `/api/v2/bo/<object_type>` | `GET /api/v2/bo/<object_type>/lookup?key=<key_id>&value=<v1[,v2]>` |
| 索引命名 `ux_<table>_<id>` | 步骤 ① 已统一为 `uidx_<table>_<cols>`（生成器与迁移共用） | 沿用 `unique_index_name`，不新增第二套命名 |
| `lookup: true` 才暴露（默认 false） | 现有解析器默认 `True` | 改为默认 `False` |

---

## 2. 目标与非目标

**目标**
1. A 组 YAML 声明 `alternative_keys`（按 §1.1 判定），使「按键反查」有声明依据。
2. 新增单条按键反查端点，复用详情读取链（权限 + 租户重写 + 脱敏/字段裁剪），不写第二套 SQL 与裁剪。
3. 加载期补两条硬约束：`lookup` 默认 false；`primary` 与 `business_key` 必须一致（禁止双真源）。
4. 修正 §13.3 与实施事实不符的两行。

**非目标**
- 不做批量反查、不做按键更新/删除（§5.4 明确不做）。
- 不声明 `customer_account` / `vendor_account`（无 `code` 字段）、不触碰 `sales_order.yaml`（他人改动）。
- 不重生成 `meta/schemas/generated_schema.sql`；不在真实库执行 v318；不 commit。
- 不改 FieldSet（步骤 ③）。

---

## 3. 模型与解析改造

### 3.1 `meta/core/yaml_loader.py::parse_alternative_keys`

- `lookup=bool(item.get("lookup", False))`（默认 false）。
- 新增一致性校验（在字段解析完成后）：
  - 取本对象 `business_key` 字段集合（与 `MetaObject.get_business_key_fields` 同口径：字段级 `semantics.business_key`；对象级 `semantics.business_key` 由 `parse_semantics` 已落到字段，直接复用字段级判断即可）；
  - 若声明了 `primary: true` 且 business_key 非空，则主键字段集合必须与之相等，否则 `ValueError`：`[keys] <obj>.<key>: primary 与 business_key 不一致（primary=<...>, business_key=<...>）`；
  - business_key 为空时不做校验（允许 primary 独立存在）。

### 3.2 `meta/core/business_key_resolver.py`

- `BusinessKeyGroup` 增加 `lookup: bool = True` 字段：
  - `alternative_key` 来源取 `MetaAlternativeKey.lookup`；
  - `business_key` / `conflict_key` 来源固定 `lookup=False`（避免「80 个 BO 默认全开放」）。
- 新增 `resolve_lookup_keys(meta_object) -> List[BusinessKeyGroup]`：过滤 `source == alternative_key and lookup`，保持 `resolve_business_keys` 的顺序（primary 优先）。
- `resolve_primary_key` 行为不变。

> 唯一性裁决与索引生成不受影响（lookup 不参与）。

---

## 4. YAML 声明（只改下列文件）

统一写法（`primary` 仅主身份键；单据号沿用 §13.3，不标 primary）：

```yaml
# items.yaml
alternative_keys:
  - id: code
    fields: [code]
    unique: true
    lookup: true
    primary: true
  - id: barcode
    fields: [barcode]
    unique: true
    lookup: true
```

| 文件 | 声明 |
|---|---|
| `items.yaml` | `code`(unique+lookup+primary)、`barcode`(unique+lookup)；**删除** `:928-929` 的 `idx_item_barcode`（被唯一索引 `uidx_items_barcode` 取代，避免同一列两份索引声明） |
| `party.yaml` | `code`(unique+lookup+primary) |
| `sales_quotation.yaml` | `quote_no`(unique+lookup) |
| `sales_contract.yaml` | `contract_no`(unique+lookup) |
| `purchase_order.yaml` | `order_no`(unique+lookup) |
| `purchase_contract.yaml` | `contract_no`(unique+lookup) |
| `requisition.yaml` | `requisition_no`(unique+lookup) |
| `delivery.yaml` | `delivery_no`(unique+lookup) |
| `customer_invoice.yaml` | `invoice_no`(unique+lookup) |

- `barcode` 可空：PostgreSQL / SQLite 的唯一索引本身允许多个 NULL，无需部分索引；
- 若真实库已存在重复条码/单号，v318 预检会中止并列出冲突（不自动清洗数据）。

---

## 5. 反查端点

**路由**：`meta/api/bo_api.py`，`GET /api/v2/bo/<object_type>/lookup`，注册在 `/<object_type>/<path:obj_id>`（`:1254`）**之前**。
装饰器：`@login_required` + `@declare_permission('crud_read')`。

**参数**

| 参数 | 规则 |
|---|---|
| `key` | 必填，必须是 `resolve_lookup_keys` 中的 key_id |
| `value` | 必填；单字段键直接用；组合键用英文逗号分隔，必须给全且个数一致 |
| `fields` | 可选，逗号分隔的返回字段白名单（只缩窄，不放大） |

**处理链（R13：复用详情读取链）**

1. `registry.get(object_type)` 为空 → 404 `not_found`；
2. `resolve_lookup_keys(meta_object)` 不含 `key` → 400 `alternative_key_unknown`（响应附可用 key 列表）；
3. 组合键拆分/个数校验失败或任一值为空 → 400 `lookup_invalid_value`；
4. `group_db_columns` 拿 db 列，`SELECT id FROM <table> WHERE <col1> = ? AND ... LIMIT 2`（`ds.query`，租户谓词由 sql_adapters 重写层注入，不手拼 tenant_id）；
5. 0 行 → 404 `not_found`；≥2 行 → 409 `lookup_ambiguous`（仅 `unique: false` 组可能出现）；
6. 命中：`_check_single_bo_in_dim_scope(object_type, id)` 拒绝 → 404；`bo.read` 失败 → 404；`mask_record` 脱敏后按 `fields` 裁剪；
7. 返回 200：`{id, key_id, values: {<field>: <value>}, record: {...}}`。

---

## 6. 文档修正

`analysis-head-product-model-comparison.md` §13.3：
- `items / customer_account / vendor_account / party` 行的 `code` 说明改为：仅 `items`、`party` 有 `code`；另两对象无 code 字段，移出 A 组。
- 单据行键名由 `code` 改为实际字段（`quote_no` / `contract_no` / `order_no` / `requisition_no` / `delivery_no` / `invoice_no`），并标注 `sales_order` 因并发改动本步跳过。

---

## 7. 验收

1. `python meta/tools/lint_metamodel.py --keys` → 0 violation（声明后仍通过字段存在性校验）。
2. 新测试 `meta/tests/test_alternative_key_lookup_api.py`：
   - 命中 200（含组合键）；
   - 未命中 404；
   - 非法 key / 缺值 / 个数不符 400；
   - `unique: false` 多命中 409；
   - `fields` 只缩窄；
   - 跨租户不可见（若测试库支持租户上下文）。
3. `meta/tests/test_business_key_resolver.py` 新增：`resolve_lookup_keys`、lookup 默认 false、primary 与 business_key 不一致时加载失败。
4. 回归：`test_yaml_loader.py`、`test_metadata_driven_validator.py`（50）、`test_schema_generator.py`（11）。
5. 统一入口 `python d:\filework\test.py --file <绝对路径>`（禁 pytest，L1）。

---

## 8. 风险

| 风险 | 缓解 |
|---|---|
| `/lookup` 被 `/<path:obj_id>` 吞掉 | 固定段先注册 + 用例覆盖 `lookup` 字面量 |
| 条码/单号存量重复导致建索引失败 | v318 预检中止 + 列冲突值，不自动清洗 |
| 单据类声明与 business_key 同元组 | 去重后保留 alternative 组，语义与校验行为不变 |
| 改动他人文件 | 明确跳过 `sales_order.yaml` / `vendor_invoice*.yaml` |
