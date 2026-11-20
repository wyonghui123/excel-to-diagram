# 身份语义归一 + 唯一索引（落地步骤 ①）

> 来源：`docs/specs/analysis-head-product-model-comparison.md` §13.4 S1/S2、§13.5 R9/R10、§13.6 第 1 步
> 范围：只做身份语义归一与 DB 唯一索引；FieldSet、替代键 A 组 YAML 声明、`/lookup` API 均不在本步
> 状态：待批准后实施

---

## 1. 已核实事实（本步的立论依据，不再重复调研）

| # | 事实 | 证据 |
|---|---|---|
| F1 | 业务键唯一来源是 `field.semantics.business_key`；`MetaField` 无该属性 | `meta/core/models.py:1478-1489` |
| F2 | 运行期唯一校验实际走 `MetadataDrivenValidator._check_business_key_composite`，**不是** `ActionExecutor._validate_business_key_uniqueness`（后者全仓仅 1 处命中 = 定义，无调用点） | `meta/core/metadata_driven_validator.py:576-661`；`meta/core/action_executor.py:706` |
| F3 | 该实现用 `semantics.meaning` 中文关键词表（`产品内唯一`/`客户内唯一`…）补 FK 作用域，属隐式第二套身份规则 | `metadata_driven_validator.py:609-633` |
| F4 | `import_export.conflict_key` 在 30+ schema 声明，但**只**被导入匹配读取；唯一性校验、索引生成都不读 | `import_export_service.py:8159-8165`；`export_import_api.py:1237`；`version.yaml:476-477` |
| F5 | `version` 的真实身份是 `(product_id,name)`，`business_key` 只有 `name`；`enum_value` 同理（`enum_type_id,code` vs `code`） | `version.yaml:79,319-331`；`enum_value.yaml:28,246` |
| F6 | 租户谓词由 SQL 重写层注入，索引不会被重写 ⇒ 唯一索引必须显式含 `tenant_id` | `meta/core/sql_adapters.py:213-238`；`schema_generator.py:659-662` |
| F7 | 生成器已支持租户唯一索引前导列；`index_rule_engine` 会为 `business_key` 字段推导单列唯一索引（`uidx_versions_name` 事故即由此产生） | `schema_generator.py:620-695`；`version.yaml:473-479` |
| F8 | 迁移按文件名排序执行，签名 `migrate(db_path, skip_backup=False)`；`v317` 已被占用（两个文件） | `meta/core/migration_runner.py:1128-1132,678-736` |

## 2. 目标与非目标

**目标**
1. 建立**唯一**的身份解析器：`alternative_keys` → `semantics.business_key` → `import_export.conflict_key`，三处声明归一，不再各自实现校验。
2. 修正真实缺陷：`version` 等对象的组合唯一在当前实现里依赖中文关键词兜底；归一后由**声明**决定。
3. 为已声明 `conflict_key` 的对象补 DB 唯一索引 `(tenant_id, <键列>)`，建前做重复预检。

**非目标（明确不做）**
- 不新增 `/lookup` API、不声明 A 组 `alternative_keys`（步骤 ②）。
- 不改 `field_sets`、导出/打印字段清单（步骤 ③）。
- 不调整 HTTP 状态码映射；冲突仍走现有校验错误通道。
- 不删除 `semantics.meaning` 关键词兜底（保留为无声明对象的降级路径，步骤 ② 完成后再清理）。
- 不重新生成 `meta/schemas/generated_schema.sql`（当前有他人未提交改动，见 §7 风险 R3）。

## 3. 模型契约

### 3.1 新增 `MetaAlternativeKey`（`meta/core/models.py`，紧跟 `ImportExportConfig`）

```python
@dataclass
class MetaAlternativeKey:
    """替代键声明：身份语义 SSOT 的第一优先级来源。"""
    id: str                                   # 键标识（对象内唯一）
    fields: List[str] = field(default_factory=list)   # 字段 id，按声明顺序
    unique: bool = True                       # False = 仅反查，不建唯一索引
    lookup: bool = True                       # 是否开放按键反查（步骤②消费，本步仅解析）
    primary: bool = False                     # 主身份键；每对象最多 1 个
```

`MetaObject` 新增（与 `import_export` 相邻）：
```python
alternative_keys: List[MetaAlternativeKey] = field(default_factory=list)
```

### 3.2 解析（`meta/core/yaml_loader.py`）

- 新增 `parse_alternative_keys(raw, fields, obj_id, source_file) -> List[MetaAlternativeKey]`，加载期硬失败（`ValueError`，与 `_parse_metric_definitions` 同口径）当：
  - 段不是列表、项不是映射、`id` 为空或重复；
  - `fields` 为空、含非字符串、含**不存在**的字段 id、含 virtual 字段；
  - `primary` 多于 1 个，或 `primary: true` 且 `unique: false`。
- `parse_meta_object` 传入 `alternative_keys=...`；`_KNOWN_OBJECT_KEYS`（`yaml_loader.py:3317`）加入 `"alternative_keys"`。
- `conflict_key` 解析保持不变（仍是 `import_export.conflict_key` 字符串），字段存在性由 lint 负责（F4 的 30+ 对象一次性受检）。

### 3.3 单一解析器（新建 `meta/core/business_key_resolver.py`）

```python
@dataclass(frozen=True)
class BusinessKeyGroup:
    source: str                 # "alternative_key" | "business_key" | "conflict_key"
    key_id: str                 # 替代键 id / "business_key" / "conflict_key"
    field_ids: Tuple[str, ...]
    unique: bool
```

对外函数：
| 函数 | 语义 |
|---|---|
| `resolve_business_keys(obj)` | 按 `alternative_keys`（primary 优先，其余按声明序）→ `business_key` 字段元组 → `conflict_key` 字段元组生成组；按 `field_ids` 去重（**同元组优先 unique=True**）；含未知/virtual 字段的组直接跳过 |
| `resolve_unique_keys(obj)` | 在上一结果上只保留 `unique=True`，再做**支配消解**：若存在严格更宽的组（`set(G) ⊂ set(H)`）则丢弃 G |
| `resolve_index_keys(obj)` | `resolve_unique_keys` 中 `source ∈ {alternative_key, conflict_key}` 的子集（本步建索引的唯一口径） |
| `resolve_primary_key(obj)` | 第一个 `primary=True` 的替代键组；无则第一个 unique 组；无则 `None` |
| `unique_index_name(table, db_columns)` | `uidx_{table}_{col1}_{col2}`，生成器与迁移共用，禁止两处各拼名字 |

`conflict_key` 拆分规则：按 `,` 与中文 `，` 分割、`strip`、去空。

**支配消解的意义**（F5）：`version` 得到 `{name}` 与 `{product_id,name}` 两组，丢弃 `{name}`，唯一性只按组合键裁决 —— 与 `version.yaml:18` 注释的「产品内唯一」一致，且不再依赖中文关键词。

## 4. 运行时改造

### 4.1 `metadata_driven_validator._check_business_key_composite`（唯一运行期裁决点）

- 改为遍历 `resolve_unique_keys(meta_object)`，逐组校验：
  - 组内任一字段值缺失/空白 ⇒ 跳过该组（组合键缺分量无法裁决，不再用「存在部分」拼 WHERE）；
  - WHERE 用全字段；保留 `version_id` 隔离（对象有该字段且 data 有值）；
  - 保留 `semantics.meaning` 关键词兜底块（`metadata_driven_validator.py:609-633`），但只对**当前组**字段生效；命中后若 FK 条件已在 WHERE 中则跳过（现有 `not in where_clauses` 判断已满足）。
- 返回 `ValidationDetail`：
  - `source == "alternative_key"` ⇒ `rule="alternative_key_duplicate"`，消息键 `validation.object.alternative_key_duplicate`；
  - 其余保持 `rule="business_key_composite"` 与既有消息键，**保证现有测试断言不变**（`test_metadata_driven_validator.py:405,423`）。
- `meta/core/message_registry.py` 新增中英文条目：
  - zh：`"替代键「{key_name}」值已存在：{values}"`
  - en：`"Alternative key '{key_name}' already exists: {values}"`

### 4.2 `action_executor`（消除第二套实现）

`_validate_business_key_uniqueness` 改为：调用 `resolve_unique_keys`，逐组拼 WHERE（含 `version_id` 与 `exclude_id`），命中即返回既有 `ValidationMessageRegistry` 文案（组合/单值两分支保留）。`_get_business_key_fields` 保留原样（仍被该方法与展示层使用），不再承担裁决语义。

## 5. 索引生成与迁移

### 5.1 生成器（`meta/core/schema_generator.py::generate_create_index`）

在 `rule_engine.derive_indexes(meta_object)` 之后：
1. `resolver_groups = resolve_index_keys(meta_object)`，转成 db 列元组（字段必须 `db_column` 非空且持久化）。
2. **抑制**：丢弃规则引擎产生的 unique 索引，当其列元组是某解析器组的**真子集或相等**（相等时保留解析器版本）→ 解决 F7 的 `uidx_versions_name` 类冲突；也跳过对象 YAML 已在 `indexes:` 里声明过的等价唯一索引（同字段集合）。
3. 追加 `CREATE UNIQUE INDEX IF NOT EXISTS {unique_index_name(table, cols)} ON {table}({tenant_id?, cols})`；`tenant_id` 前导列沿用 `schema_generator.py:659-662` 的判定（`resolve_tenancy(obj) == "tenant"`），不写 `WHERE`（SQL 唯一索引本身允许 NULL 重复，满足条码可空要求）。

### 5.2 迁移 `meta/migrations/v318__business_key_unique_indexes.py`

- `MIGRATION_NAME = 'v318__business_key_unique_indexes'`；签名 `migrate(db_path, skip_backup=False)`；自带 `verify(db_path)`。
- 对象来源：`meta.core.yaml_loader.load_yaml_directory(<meta/schemas 绝对路径>)`（返回元组时取第一个元素）。
- 只处理 `resolve_index_keys(obj)`（本步即 `conflict_key` 组；步骤 ② 声明替代键后自动覆盖，无需再改迁移）。
- 流程：
  1. 表不存在 / 列不存在 ⇒ 打印 `[SKIP]`；
  2. 已存在同列集合的唯一索引（`PRAGMA index_list` + `PRAGMA index_info` 判定列集合相等，忽略 `tenant_id` 前导差异）⇒ `[SKIP]`；
  3. **重复预检**：`SELECT [tenant_id,] cols..., COUNT(*) FROM t WHERE col1 IS NOT NULL AND ... GROUP BY ... HAVING COUNT(*) > 1 LIMIT 20`；
  4. 预检有任何命中 ⇒ 打印全部命中组与对象名后 **`return False`，不创建任何索引**（全有或全无，避免半套约束）；
  5. 全部通过 ⇒ `CREATE UNIQUE INDEX IF NOT EXISTS ...`；
  6. 幂等：连跑两次结果一致。
- `verify`：按 `resolve_index_keys` 重新计算应有索引名，缺失即 `False`（表不存在的对象跳过）。
- 回滚说明写入文件头：索引可 `DROP INDEX`，但**不自动回滚**（唯一约束属于数据正确性，回滚需人工确认）。

## 6. Lint（`meta/tools/lint_metamodel.py`）

新增 `--keys` 子命令并纳入 `--all`，读取 `meta/schemas/*.yaml` 原始字典（与本工具现有只读口径一致）：
1. `alternative_keys` 结构、id 唯一、`fields` 非空且字段存在、非 virtual；
2. `primary` ≤ 1，且 `primary.unique` 必须为 true；
3. 同对象内两个键字段集合完全相同 ⇒ 报错（重复声明）；
4. `import_export.conflict_key` 的每个字段必须存在于 `fields`（**30+ 存量声明立即受检**）；
5. 退出码沿用：违规 1，通过 0。

## 7. 风险与处置

| # | 风险 | 处置 |
|---|---|---|
| R1 | 30+ 表存量数据已重复，建唯一索引失败 | 迁移先做重复预检并**整体中止**，打印前 20 组；由数据方清理后重跑。不做「跳过冲突行」的静默降级 |
| R2 | 关键词兜底删除导致 `version` 回归 | 本步不删兜底；`version` 走组合组后兜底条件已存在，重复添加被 `where_clauses` 判重跳过 |
| R3 | `generated_schema.sql` 与真实库出现索引漂移，但该文件当前有他人未提交改动 | **本步不重生成快照**；待他人改动合入后执行 `python meta/tools/sync_schema.py --write` 并纳入同一提交。`--check` 若报索引差异，按此说明登记，不改快照 |
| R4 | 主工作树有他人未提交改动（`meta/schemas/sales_order*.yaml`、`generated_schema.sql` 等），L2 禁止原地 commit | 实施在独立 worktree（`scripts/agent_bootstrap.ps1 -AgentName bizkey -Port 3011`）；若环境不允许，只改文件、不 commit，完成后告知 |
| R5 | `MetaObject` 直接构造的测试对象没有 `alternative_keys` 默认值 | dataclass 提供 `default_factory=list`，旧构造不受影响 |

## 8. 验收（全部可执行）

1. `python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\test_business_key_resolver.py` 通过（新用例，见 tasks.md T6）。
2. `python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\test_metadata_driven_validator.py` 通过（既有断言不回归）。
3. `python meta/tools/lint_metamodel.py --keys` 退出码 0；故意把 `version.yaml` 的 `conflict_key` 改成不存在字段时退出码 1（手工验证后还原）。
4. 临时库跑 `v318.migrate()` 两次：第一次在含重复数据的库返回 `False` 且打印命中组；清理后返回 `True`，`verify()` 为 `True`，重复执行仍 `True`。
5. `version` 对象解析结果固定为 `[BusinessKeyGroup(source='conflict_key', field_ids=('product_id','name'))]`（不含单列 `name` 组）。
6. 生成器对 `version` 不再产出单列 `uidx_versions_name` 等价的 unique 索引。

## 9. 文件清单

| 动作 | 文件 |
|---|---|
| 改 | `meta/core/models.py`（`MetaAlternativeKey` + `MetaObject.alternative_keys`） |
| 改 | `meta/core/yaml_loader.py`（解析 + 白名单） |
| 增 | `meta/core/business_key_resolver.py` |
| 改 | `meta/core/metadata_driven_validator.py` |
| 改 | `meta/core/action_executor.py` |
| 改 | `meta/core/message_registry.py` |
| 改 | `meta/core/schema_generator.py` |
| 增 | `meta/migrations/v318__business_key_unique_indexes.py` |
| 改 | `meta/tools/lint_metamodel.py` |
| 增 | `meta/tests/test_business_key_resolver.py` |
