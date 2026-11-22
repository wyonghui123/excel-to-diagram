# MDM-P1 / FR-6 DQ 扫描 — 任务与实现契约（2026-11-22）

> **规格复用**：`spec-master-data-governance-2026-11-22.md`（v1.3）
> §3.4 `data_quality` 独立声明、§4.6 FR-6、§5 接口表、§8 第 9–10 项、AC-MDM-11/12/20。
> 本文件只补「决策 + 落点 + 验证」，不重复规格正文。
>
> **状态**：已批准并实施完成（2026-11-22）。测试：`meta/tests/test_data_quality.py` 17 passed。

---

## 1. 决策（需确认）

| ID | 决策 | 理由 / 影响 |
|---|---|---|
| DQ-D1 | 首批规则字段以真实 schema 为准：`party.name` / `party.code`、`item_uom_conversion.factor` | 规格 §3.4 示例中的 `party.tax_id`、`item_uom_conversion.rate` 在 `meta/schemas/` 中不存在，照抄会直接加载失败 |
| DQ-D2 | 闭集新增第 8 项 `xref_snapshot_mismatch` | §4.8 与 AC-MDM-20 已要求该检查，但 §3.4 闭集表漏登记；仍禁止自由表达式 / 脚本 |
| DQ-D3 | 无伙伴标识可声明时，快照规则按集合判定：`item_id` + `partner_type` 下的 `item_xref.part_no` 集合；快照值不在集合内 = 不一致/无法解析；`exempt: {field, values}` 豁免已过账/历史行 | 销售行无 `partner_id`，`customer_account_id` 与 `item_xref.partner_id`（`party_archive`）不同源，不能等值连接；P1 先做「可证明的不一致」，不做猜测性反查 |
| DQ-D4 | 报告只写文件：`meta/exports/dq/latest.json` + `meta/exports/dq/dq_<run_id>.json`；不落表、零 DDL | 对齐 §4.6「不落表」与 AC-MDM-11 |
| DQ-D5 | `GET /dq/report` 需 `crud_read`；`POST /dq/scan` 仅管理员（`is_admin`） | 对齐 §5 权限列 |

> DQ-D2 / DQ-D3 需要同步回写规格 §3.4 闭集表（一行 + 参数说明），否则规格与实现再次分叉。

---

## 2. 文件与函数（精确落点）

### 2.1 `meta/quality/rules/party.yaml`（新建）

```yaml
version: 1
rules:
  - id: party_name_required
    object: party
    severity: error
    check: required
    field: name
  - id: party_code_required
    object: party
    severity: error
    check: required
    field: code
  - id: party_code_unique
    object: party
    severity: error
    check: unique
    field: code
```

### 2.2 `meta/quality/rules/item_uom_conversion.yaml`（新建）

```yaml
version: 1
rules:
  - id: item_uom_factor_positive
    object: item_uom_conversion
    severity: warning
    check: range
    field: factor
    params: {min: 0, exclusive_min: true}
```

### 2.3 `meta/quality/rules/xref_snapshot.yaml`（新建）

```yaml
version: 1
rules:
  - id: sales_line_customer_item_code_snapshot
    object: sales_order_line
    severity: warning
    check: xref_snapshot_mismatch
    field: customer_item_code
    params:
      item_field: item_id
      partner_type: customer
      target_object: item_xref
      target_field: part_no
      exempt: {field: status, values: [closed, cancelled]}
  - id: purchase_line_supplier_item_code_snapshot
    object: purchase_order_line
    severity: warning
    check: xref_snapshot_mismatch
    field: supplier_item_code
    params:
      item_field: item_id
      partner_type: vendor
      target_object: item_xref
      target_field: part_no
      exempt: {field: status, values: [closed, cancelled]}
```

### 2.4 `meta/core/data_quality.py`（新建）

| 符号 | 契约 |
|---|---|
| `ALLOWED_CHECKS` | `frozenset({'required','unique','regex','range','enum_membership','referential_exists','not_null_rate','xref_snapshot_mismatch'})` |
| `SEVERITIES` | `{'error','warning','info'}` |
| `MAX_SAMPLES` | `5` |
| `RULES_DIR` / `EXPORT_DIR` | `meta/quality/rules` / `meta/exports/dq`（`Path`，由 `__file__` 推导） |
| `DqRuleError` | 加载/校验失败（AC-MDM-12） |
| `DqRule` | `id/object/severity/check/field/params`，`as_dict()` |
| `DqRuleResult` | `rule_id/object/scanned/failed/samples/severity/run_at`，`as_dict()` |
| `DqReport` | `run_at/rules/totals`，`as_dict()` |
| `load_rules(*, rules_dir=None, registry_get=None) -> List[DqRule]` | glob `*.yaml`；校验 `version == 1`、键闭集、`check` 闭集、`severity` 闭集、对象存在、字段存在且 STORED、参数闭集；任一违规 → `DqRuleError` |
| `scan_data_quality(object_type=None, rule_id=None, *, rules=None, rules_dir=None, data_source=None, output_dir=None) -> DqReport` | 只读；过滤规则；逐条执行；写 `latest.json` + 历史文件；返回报告 |
| `_run_rule(rule, ds, meta_obj) -> DqRuleResult` | 按 `check` 分发，禁止 `eval/exec` |
| `_default_data_source()` | 复用 `meta.services.query_service._get_data_source` |
| `_registry_get(object_id)` | 复用 `meta.core.models.registry.get` |

**各 check 的只读 SQL 契约**

| check | 实现要点 |
|---|---|
| `required` | `SELECT COUNT(*) AS scanned, SUM(CASE WHEN col IS NULL OR col='' THEN 1 ELSE 0 END) AS failed FROM tbl` |
| `unique` | 可选 `params.group: [字段]`；`GROUP BY group..., col HAVING COUNT(*) > 1`，`failed` = 重复组数；样本取每组一条 |
| `regex` | `SELECT id, col FROM tbl WHERE col IS NOT NULL AND col<>''`，Python `re.fullmatch(pattern, str(v))` 判定；`pattern` 为声明参数（非自由表达式） |
| `range` | `min/max/exclusive_min/exclusive_max` 拼 `WHERE`；空值跳过 |
| `enum_membership` | 用 `meta.core.enum_resolver.get_enum_map(meta_field, ds)` 取值域；无值域 → `DqRuleError` |
| `referential_exists` | `params: {target_object, target_field}`；`NOT EXISTS (SELECT 1 FROM target WHERE target_field = s.col)` |
| `not_null_rate` | `params: {threshold}`；空值占比 → 非空率低于阈值记失败，`failed` = 空值行数 |
| `xref_snapshot_mismatch` | `params: {item_field, partner_type, target_object, target_field, exempt?}`；`NOT EXISTS (SELECT 1 FROM item_xref x WHERE x.item_id = s.item_field AND x.partner_type = ? AND x.part_no = s.col)`；`exempt.field` 命中 `exempt.values` 的行排除；`item_field` 为空的行跳过 |

**报告 JSON**

```json
{
  "run_at": "2026-11-22T10:00:00",
  "totals": {"rules": 5, "failed": 3, "error": 1, "warning": 3},
  "rules": [
    {"rule_id": "party_name_required", "object": "party", "severity": "error",
     "scanned": 100, "failed": 2, "samples": [{"id": 7, "value": null}],
     "run_at": "2026-11-22T10:00:00"}
  ]
}
```

- `samples` 每规则 ≤ 5；`failed` 不受样本上限影响。
- 幂等：连跑 3 次，除 `run_at` 外 `rules` 完全一致；业务表行数前后不变。

### 2.5 `meta/api/master_data_api.py`（追加）

| 路由 | 行为 |
|---|---|
| `GET /api/v2/master-data/dq/report` | 读 `EXPORT_DIR/latest.json`；不存在 → 404 `DQ_REPORT_NOT_FOUND`；存在 → `ok(payload)` |
| `POST /api/v2/master-data/dq/scan` | body `{object?, rule_id?}`；`is_admin()` 为假 → 403 `FORBIDDEN`；调用 `scan_data_quality`；返回 `ok(report.as_dict())` |

- 模块级导入 `from meta.services.auth_middleware import is_admin, login_required`，测试可 monkeypatch `master_data_api.is_admin`。
- 不做对象/规则白名单；参数只做字符串与存在性校验。

### 2.6 `meta/tools/dq_scan.py`（新建）

```
python -m meta.tools.dq_scan --object party
python -m meta.tools.dq_scan --rule-id party_name_required
```

- argparse：`--object` / `--rule-id` / `--rules-dir` / `--output-dir`；
- 调用 `scan_data_quality`，stdout 输出 `json.dumps(report.as_dict(), ensure_ascii=False, indent=2)`；
- 加载失败 → 退出码 2 并打印 `DqRuleError` 信息。

### 2.7 `meta/tests/test_data_quality.py`（新建）

覆盖：

1. 非法 `check`（如 `check: python:print(...)`）→ `DqRuleError`（AC-MDM-12）；
2. 非法 `severity` / 缺失 `field` / 字段不存在 → `DqRuleError`；
3. `required` / `range` / `unique` / `regex` / `referential_exists` 各自命中与不命中；
4. `xref_snapshot_mismatch`：快照值不在集合 → failed；`exempt` 命中排除；`item_id` 为空跳过；
5. 同一脚本数据源连跑 3 次 → 除 `run_at` 外结果一致；记录 SQL 全部以 `SELECT` 开头；业务表零写入（脚本数据源断言无写方法调用）；
6. 报告落盘 `latest.json` + 历史文件；`samples` ≤ 5；
7. API：无报告 404、有报告 200、非管理员 403、管理员 200、参数透传。

---

## 3. 任务表

| ID | 任务 | 落点 | DoD |
|---|---|---|---|
| [x] T-DQ1 | 三个规则文件 | `meta/quality/rules/*.yaml` | 加载通过；未知字段/闭集外的规则被拒 |
| [x] T-DQ2 | DQ 核心 | `meta/core/data_quality.py` | 8 个 check 可用；只读；报告结构与样本上限符合 |
| [x] T-DQ3 | API | `meta/api/master_data_api.py` | `GET /dq/report`、`POST /dq/scan` 行为与权限符合 |
| [x] T-DQ4 | CLI | `meta/tools/dq_scan.py` | `--object` / `--rule-id` 可用；退出码正确 |
| [x] T-DQ5 | 测试 | `meta/tests/test_data_quality.py` | 上述 7 组断言全绿 |
| [x] T-DQ6 | 规格回写 | 本 spec §3.4 闭集表 | 补 `xref_snapshot_mismatch` 一行与参数说明 |

**执行顺序**：T-DQ1 → T-DQ2 → T-DQ5 → T-DQ3 → T-DQ4 → T-DQ6。

---

## 4. 验证命令

```powershell
python d:\filework\test.py --file meta\tests\test_data_quality.py
python d:\filework\test.py --file meta\tests\test_delivery_watermark.py
python -m meta.tools.dq_scan --object party
python -m meta.tools.lint_metamodel
```

- 禁 pytest（L1）；
- `lint_metamodel` 必须无新增 ERROR；DQ YAML 不在 schema 白名单内属于预期；
- 不跑 `--all`，避免并发假失败。

---

## 5. 边界（明确不做）

- 不新增表 / 迁移 / 列；不写业务表；不发事件；不改 `change_event_dispatcher`。
- 不复用 `constraint_engine` / `record_validations`；不复活 `MetaField.data_quality_rules`。
- 不做字段级合并、不做别名投影、不做合并审批（后续 P1 项）。
- 不引入自由表达式 / 脚本 / 插件式 check；新增 check 必须改 `ALLOWED_CHECKS` 并走评审。
- 不修 DQ 之外的脏文件（MagicMock/、asset-management docs、被删 mp4）。

---

## 6. 待批准

请确认 DQ-D1～DQ-D5（尤其 **DQ-D2 新增第 8 个闭集 check**、**DQ-D3 快照按集合判定**）。
批准后按 §3 任务表执行，完成后汇报并与 P1 已完成的「水位」一起询问是否提交。
