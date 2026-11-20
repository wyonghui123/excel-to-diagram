# FieldSet（字段集）v1 — 规格

> 日期: 2026-11-20
> 依据: `docs/specs/analysis-head-product-model-comparison.md` §5.3、§13.2、§13.6 第 3 步
> 状态: 实施中

## 1. 目标与边界

给对象声明**命名的非渲染字段子集**，让「导出列 / 导入模板 / 打印候选」引用同一份清单，避免各处各写一份字段数组。

v1 只做四件事（全部是**缩窄**，不放大权限）：

1. 对象 YAML 顶层 `field_sets` 声明；
2. `GET /api/v1/meta/objects/<object_type>/field-sets` 查询清单；
3. 导出 / 导入模板 `options.field_set` 缩窄列；
4. `derive_variables(bo_code, field_set=None)` 缩窄打印候选。

**不做**：列表/详情 API 的 `?fields=` 投影；field_set 编辑 UI；打印渲染快照改造；把 `ui_view_config` 分组迁到 field_set。

## 2. 模型

```python
@dataclass
class MetaFieldSet:
    id: str                                  # 对象内唯一，不可改名
    name: str = ""
    fields: List[str] = field(default_factory=list)   # 本对象非 virtual 字段 id
    deprecated: bool = False                 # 废弃标记；v1 只透出，不拦截使用
```

`MetaObject.field_sets: List[MetaFieldSet]`，默认空列表。未声明对象零行为变化。

## 3. 解析与校验

- 白名单：`yaml_loader._KNOWN_OBJECT_KEYS` 放行 `field_sets`。
- 加载期（`parse_meta_object` → `parse_field_sets`）做**结构**校验：必须是列表、每项是映射、`id` 非空且对象内唯一、`fields` 是非空字符串列表、同一集合内不重复。违规直接 `ValueError`。
- lint（`lint_metamodel.py --field-sets`）做**引用**校验：`fields` 每个字段必须存在于本对象且非 virtual；`id` 重复再次兜底。
- 不强制 `name` 非空（缺失时 API 回退为 `id`）。

## 4. API

`GET /api/v1/meta/objects/<object_type>/field-sets`

- 对象存在：`200 {"success": true, "data": [{id, name, fields, deprecated}]}`；未声明 → `data: []`（不是 404）。
- 对象不存在：`404 {"success": false, "error": ...}`。
- 路径说明：分析文档原写 `/api/v1/objects`，但仓库无该蓝图；按现有元数据入口落在 `meta_bp`（前缀 `/api/v1/meta`）。

## 5. 导出 / 导入模板

`import_export_service._get_export_headers_with_editable` 在 `all_fields` 之后、`should_export_field` 之前插入过滤：

```python
all_fields = list(meta_obj.fields)
field_set = _resolve_field_set(meta_obj, options)   # options.get("field_set")
if field_set is not None:
    allowed = set(field_set.fields)
    all_fields = [f for f in all_fields if f.id in allowed]
```

- 两个入口（`export_template` / `export_selected_types` / `export_cascade`）都走此函数，因此导入模板与主导出列一致。
- 最终**业务字段列** = `field_set.fields` ∩ `_should_export_field` 可导出字段（越权/敏感字段仍被拦截）；结构性列（层级路径、父对象业务键）由既有选项控制，不受 field_set 影响。
- 对象不存在该 `field_set` → 抛 `FieldSetUnknownError`，API 层返回 `400 {"code": "field_set_unknown"}`。

## 6. 打印候选

`print_template_service.derive_variables(bo_code, field_set=None)`：

- 不传：与现状逐字段一致；
- 传 `field_set`：先按清单收窄 `variables['fields']`；集合不存在 → `PrintTemplateError('field_set_unknown', status=400)`。
- 只收窄根对象字段；`collections`（子对象）与 `variables_signature` 不变（渲染仍以发布快照为准）。

## 7. A 组采用清单（8 个单据）

| BO | 声明 | 字段来源 |
|---|---|---|
| sales_quotation | export_min / print_header | quote_no、quote_date、customer_account_id、金额、status 等 |
| sales_contract | export_min / print_header | contract_no、contract_date、customer_account_id、金额、status 等 |
| purchase_order | export_min / print_header | order_no、order_date、supplier_party_id、金额、status 等 |
| purchase_contract | export_min / print_header | contract_no、contract_date、supplier_party_id、金额、status 等 |
| requisition | export_min / print_header | requisition_no、need_date、组织、status、priority |
| delivery | export_min / print_header | delivery_no、doc_type、direction、from/to party、planned_date、status |
| purchase_receipt_delivery | export_min / print_header | receipt_no、receipt_date、supplier_party_id、source_doc_no、status |
| customer_invoice | export_min / print_header | invoice_no、invoice_date、customer_account_id、金额、status 等 |

`sales_order` 本批不声明（工作树正被 ISO P2 并发修改）；`fulfillment_order` 按 §13.6 的「8 个单据类」口径不在本批。所有声明字段均按实际 YAML 字段清单核对。

## 8. 验收

1. 未声明对象：导出列与打印候选与改造前逐列一致（零回归）。
2. `options.field_set=export_min` → 业务字段列 = 声明字段 ∩ 可导出字段（结构性列不受影响）。
3. field_set 含不可导出字段 → 导出文件不含该列（`_should_export_field` 仍是最终关卡）。
4. `derive_variables(bo, 'print_header')` = 声明字段；不传时与现状一致。
5. 查询 API：声明对象返回清单，未声明返回 `[]`；非法值在导出/打印侧返回 `field_set_unknown`。
6. lint：引用不存在 / virtual 字段 / id 重复 → 违规。

## 9. 回滚

无表 / 列变更。删除对象 YAML 的 `field_sets` 顶层键即回到原行为；白名单保留无副作用。
