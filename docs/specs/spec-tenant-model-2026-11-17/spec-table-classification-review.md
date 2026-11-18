# 表分类复核：全局标准字典误入 TENANT_SCOPED

> 依据：`spec.md` §3.2 / §5.2、`spec-low-invasiveness.md` §4.1；2026-11-18 PM 决定「regions 不需要租户隔离」。
> 配套任务：`tasks.md` § T6。

---

## 1. 问题

`meta/core/tenancy.py` 按「业务/主数据 → 租户隔离」一条规则裁剪，
把**全局标准字典**（所有租户共享同一份、由平台初始化脚本写入）也归入了
`TENANT_SCOPED_TABLES`。后果：

1. v286 给这些表加了 `tenant_id INTEGER NOT NULL DEFAULT 1`，平台种子全部落在租户 1；
2. `TenantIsolationInterceptor` / `TenantSqlRewriter` 在 enforce 模式下给查询追加
   `tenant_id = ?`，**租户 2+ 查不到任何字典行**（如省市区、贸易术语）；
3. 字典行被跨租户重复播种，凭证/唯一键也按租户分裂，属于「隔离过度」。

判定标准（本次复核采用）：

| 判据 | 结论 |
|---|---|
| 行集是否是外部标准（ISO / GB / 行业标准），所有租户应完全一致 | 是 → PLATFORM |
| 是否存在租户自定义写入口（UI/API 可新增、改状态、改精度） | 是 → 保留 TENANT_SCOPED |
| 是否只是平台初始化脚本写入、业务代码只读 | 是 → PLATFORM |

---

## 2. 复核结果

### 2.1 本次改判（→ PLATFORM_TABLES）

| 表 | 初始化脚本 | 性质 | 决定 |
|---|---|---|---|
| `regions` | `meta/scripts/init_region_seed.py` | ISO 3166-1 + GB/T 2260 行政区划树；`addresses` / `customers` 的 FK 目标 | **改判 PLATFORM**（PM 2026-11-18 决定） |
| `incoterms` | `meta/scripts/init_incoterm_seed.py` | Incoterms 2020 封闭标准集（13 条），无任何租户自定义写入口 | **改判 PLATFORM**（同一根因） |

### 2.2 复核后保留 TENANT_SCOPED（含理由）

| 表 | 保留理由 |
|---|---|
| `currencies` | 虽是 ISO 4217，但 `status` / `decimal_places` 是租户可维护的启停与精度语义；改平台会让 A 租户停用 JPY 影响 B。后续需要「平台字典 + 租户启用表」，本轮不动 |
| `currency_rates` | 企业汇率（corporate/user 口径），按租户维护 |
| `tax_classifications` / `tax_codes` / `tax_rates` | 税码按法人/税辖区配置（SAP 按 company code）；`init_tax_seed.py` 的全局种子是**租户供给缺口**，不是分类错误 |
| `uoms` / `uom_groups` / `uom_conversions` | 无平台全局种子；租户可自建单位与换算，属主数据 |
| `control_parameter_defs` | 规则中心可编辑参数定义（`meta/tests/api/test_rule_center_crud.py` 直接写该表），v286 后唯一键为 `(tenant_id, code)` |
| `calendars` / `calendar_days` / `calendar_shifts` / `shifts` | 企业工作日历，按租户/组织 |
| `item_groups` / `skills` / `territories` / `lookup_sequences` / `number_sequences` | 租户自维护的分类、技能、区域、编号规则 |
| `workflows` / `task_templates` / `print_templates` / `print_bindings` / `print_runs` | `spec.md` §5.5 明确按租户配置 |

---

## 3. 实施（精确改动）

### 3.1 `meta/core/tenancy.py`

- `PLATFORM_TABLES` 增加：
  ```python
  # 全局标准字典：所有租户共享同一份，平台维护，不参与行级租户过滤
  "incoterms",
  "regions",
  ```
- `TENANT_SCOPED_TABLES` 删除 `"incoterms"`、`"regions"`。
- 不改 `EXEMPT_TABLES`、`is_tenant_scoped()`、`resolve_tenant_db()`。

### 3.2 快照重生成

```powershell
python meta/tools/sync_schema.py --generate   # cwd = 仓库根目录
```

期望 diff 仅：`generated_schema.sql` 中 `regions`、`incoterms` 两处 DDL 不再输出
`tenant_id INTEGER NOT NULL DEFAULT 1`，以及文件头生成时间。
若出现任何其他表的结构差异 → 停止并汇报，不提交。

### 3.3 迁移

- `v286__tenant_foundation.py` **不改**：它遍历 `TENANT_SCOPED_TABLES`，两表移出后自动跳过；
  已迁移库的 `tenant_id` 物理列保留（SQLite 不支持 DROP COLUMN），多余列不影响
  `sync_schema --check`（`compare_schema` 只报缺失列/类型/CHECK，不报多余列）。
- 不新增迁移文件。

### 3.4 测试

`meta/tests/test_tenant_classification.py` 追加断言：

```python
def test_global_dictionaries_are_platform():
    for table in ("regions", "incoterms"):
        assert not tenancy.is_tenant_scoped(table)
        assert table in tenancy.PLATFORM_TABLES
```

---

## 4. 验证

| 项 | 命令 | 通过标准 |
|---|---|---|
| 分类测试 | `python d:\filework\test.py --file meta/tests/test_tenant_classification.py` | 全部 passed |
| 迁移回归 | `python d:\filework\test.py --file meta/tests/test_tenant_migration.py` | 全部 passed |
| 区划/地址回归 | `python d:\filework\test.py --file meta/tests/test_f4_region_dictionary.py` | 全部 passed |
| 改写器回归 | `python d:\filework\test.py --file meta/tests/test_tenant_sql_rewriter.py` | 全部 passed |
| 快照一致性 | `python meta/tools/sync_schema.py --check --against snapshot` | 0 漂移 |
| 库一致性 | `python meta/tools/sync_schema.py --check` | 0 漂移（多余 `tenant_id` 列被忽略） |
| enforce 冒烟 | `TENANT_SQL_REWRITE=enforce` 下查询 `regions` | 不追加 `tenant_id` 谓词，返回全部 4 国 + 省份 |

---

## 5. 风险与后续

- **已迁移库残留列**：`regions.tenant_id` / `incoterms.tenant_id` 仍在，默认 1；
  不再被拦截器读取，属无害残留。新库不再生成该列。
- **数据前提**：两表不存在租户私有行（初始化脚本按 `code` 幂等 upsert，无 `tenant_id` 入参）。
  若存量库存在 `tenant_id <> 1` 的行，本次改动会使其对所有租户可见；
  上线前由运维执行一次只读核查（`SELECT tenant_id, COUNT(*) FROM regions GROUP BY tenant_id`），
  非 1 行需人工确认后再执行本改动。
- **后续（不在本批）**：`currencies` 需要「平台字典 + 租户启用/精度覆盖表」；
  `tax_*`、`control_parameter_defs`、`uoms` 的全局种子需改为**按租户供给**，
  否则 enforce 开启后新租户缺基础数据。

---

## 6. 审批

- 需 PM 批准：本文件 §3 的两处分类改判 + 快照重生成。
- 批准后执行 `tasks.md` T6.1 → T6.3，按 `--file` 逐项验证，再决定是否主工作树 commit（`[pm-authorized]`）。
