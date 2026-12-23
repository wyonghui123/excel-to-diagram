# 主数据单一事实修复（B1 正确性批次）

> 状态：已实施（v3，2026-12-23：B1-0..B1-5 已落地并有 SSOT 测试；原保留偏差已全部收口：MDL-03 强制覆盖、document_type sharing/tenancy、24 张平台表重叠、init_tax_seed SQL、doc_flow_rule 枚举 lint）
> 范围：元数据声明闭环、汇率/税率取数单一实现、合并 fail-closed、查重/外部身份/业务键唯一校验租户化、租户守卫 fail-open 收紧
> 上游：2026-12-23 全盘主数据 SSOT 审视（四路只读审计 + 门禁工具实跑，未改代码）
> 相关规范：
> - `spec-masterdata-enterprise-followup-2026-12-18.md`（S1–S22 单一事实裁定）
> - `spec-master-data-governance-2026-11-22.md`（MDM-P0：uid / business_key / collab_identity_alias / DQ）
> - `spec-tenant-model-2026-11-17/spec.md`（租户模型与 fail-open 降级）
> - `spec-scm-sales-master-data-2026-12-19.md` §5.7（`purchase_pricing_determinations` 租户化 P2）

---

## 0. 实现契约摘要（≤50 行）

```text
1. 元数据声明先行（B1-0）：数据模型语义只在 schema 声明一次，代码只做解释器。
   - master_data_profile 键白名单唯一真源 = declaration_schema.KNOWN_KEYS（删除 yaml_loader / masterdata_registry 副本）
   - 新增 master_data_profile.merge（enabled / references / person_references / person_conflict_keys / forbidden_direct_tables）
     → master_data_merge 读声明决定「能否合并 + 迁哪些表」，删除全部硬编码引用表/角色/冲突键常量
   - 新增顶层 temporal_semantics（half_open | as_of_latest）：tax_rate=half_open、currency_rate=as_of_latest
     → 解析器读声明并断言，不再按注释语义各写一套
   - 汇率默认 rate_types 从 currency_rate.rate_type 字段默认值派生，删除字面量 ('spot',)
   - 每个新键四件套：KNOWN_KEYS 登记 + CONSUMERS 登记 + 加载期/lint 校验 + 测试
2. 本批 0 迁移、0 新表、0 新列；只改 core / services / api / schema 声明 / generated 清单 / tests / docs。
3. 汇率：唯一取数实现 meta/core/currency_convert.py（新增 resolve_rate_detail，resolve_rate 保留为兼容包装）。
   - 参数 rate_types（有序回退链，默认取 schema 声明）、allow_inverse（默认 True）、rate_date（默认今天）
   - 租户一律 apply_tenant_scope(table='currency_rates')，禁止手写 tenant_id = ?
   - 排序统一 valid_from DESC, id DESC；倒数 = 1/rate 保留 10 位 ROUND_HALF_UP
   - 无记录返回 None；查询/租户异常上抛，不得伪装成「无汇率」
4. 税率：新增唯一解析器 meta/core/tax_rate_resolver.py。
   - 语义由 tax_rate.temporal_semantics=half_open 驱动：
     effective_from <= on_date AND (effective_to IS NULL OR on_date < effective_to)
   - ORDER BY effective_from DESC, id DESC；租户 apply_tenant_scope(table='tax_rates')
   - 提供纯函数 is_effective / ranges_overlap 供守卫复用；无记录返回 None；异常上抛
5. 合并（master_data_merge）：
   - _tenant_scoped 去 except 回退；异常上抛 → 事务回滚（fail-closed）
   - _ensure_same_tenant：表有 tenant 列且任一侧 None → 409 MERGE_TENANT_UNRESOLVED；不等 → 403（既有）
   - 合并资格由 master_data_profile.merge.enabled 声明决定（当前仅 party，含 person 子集）；
     无声明对象（含 item）→ 409 MERGE_OBJECT_UNSUPPORTED；B4 给 item 声明 merge 后自动开放
   - 不新增 merged_into_party_id 列；删除 _record_merged_into 死分支；响应键 merged_into_recorded 保留恒 False
   - _write_audit_merge 用 tenant_insert_parts(ds,'audit_logs') 盖章（audit_logs 是租户表）
   - unmerge 契约不变：已迁移引用不回滚（仅租户作用域改为 fail-closed）
6. 查重/身份/业务键唯一校验：
   - master_data.check_duplicates：查询加 tenant_condition；异常/无 ds → 抛 DuplicateCheckError；
     API duplicate-check 捕获 → 503 DUPLICATE_CHECK_UNAVAILABLE（不再返回 decision='clear'）
   - collab_identity 全部读写（resolve/get_active_or_latest/list/retire/write 去重）加
     apply_tenant_scope(table='collab_identity_alias')；写路径缺盖章则补 tenant_insert_parts
   - action_executor._validate_business_key_uniqueness：WHERE 加 tenant_condition；删除 except: pass
7. 租户守卫 fail-closed：
   - tax_guard / currency_rate_guard / uom_conversion_guard 查询异常不再返回 None/[] 放行，
     改为按各守卫既有违规结构返回阻断错误，错误码 MASTER_DATA_GUARD_UNAVAILABLE
   - purchase_pricing_determinations：schema 显式 tenancy: exempt + tenancy_reason（v179 无 tenant_id，
     租户化 P2）→ 重生成 tenant_tables_generated.py；与 tenancy.PLATFORM_TABLES 口径对齐
   - has_tenant_column 探针语义不变（兼容桩/旧库），新增门禁测试防静默 fail-open
8. 新增错误码（error_codes.py + error_fix_hints.py 同步）：
   MERGE_OBJECT_UNSUPPORTED / MERGE_TENANT_UNRESOLVED / DUPLICATE_CHECK_UNAVAILABLE /
   MASTER_DATA_GUARD_UNAVAILABLE
9. 测试：新增 5 个 SSOT 测试文件（含 test_masterdata_declarations_b1.py）+ 更新受影响既有测试。
10. 非目标（B2/B3/B4）：写路径收口与事件、治理元数据与门禁、结构债（见 §10）。
```

---

## 1. 问题基线（审计取证，2026-12-23）

| 主题 | 现状 | 证据 |
|---|---|---|
| 元数据声明 | ① `master_data_profile` 键白名单存在 3 份副本（declaration_schema / yaml_loader / masterdata_registry），新增键需三处同改；② 合并的引用表/角色/人员冲突键/禁直接合并表全部硬编码在代码；③ 有效期端点语义只写在 schema 注释，代码不读取声明；④ 汇率默认 `'spot'` 与 `currency_rate.rate_type` 默认值重复 | `meta/core/declaration_schema.py`（`KNOWN_KEYS['master_data_profile']`）、`meta/core/yaml_loader.py:555-557`、`meta/core/masterdata_registry.py:30-32`、`meta/core/master_data_merge.py`（`PARTY_REFERENCE_TABLES` 等 6 个常量，仅本文件使用）、`meta/schemas/tax_rate.yaml`、`meta/core/currency_convert.py:77` |
| 汇率取数 | 5 套独立实现：租户/rate_type/排序/倒数/异常语义各不相同；`expense_common` 无租户、无 rate_type 过滤；`currency_convert.resolve_rate` 实际无调用方（仅注释声称唯一） | `meta/core/currency_convert.py:76-84`、`meta/services/sales_order_pricing_service.py:396-404`、`meta/services/rebate_volume_service.py:309-329`、`meta/services/expense_common.py:97-102`、`meta/services/customer_credit/exposure_service.py:508-510` |
| 税率有效期 | 同一 `tax_rate` 三种端点语义：金额半开 `[from,to)`、供应商奖励含截止日（`effective_to >=`）、返利结算忽略 `effective_to`；金额取数异常吞成 None | `meta/core/amount_writer.py:339-345`、`meta/services/supplier_award_service.py:124-130`、`meta/services/rebate_settlement_service.py:642-645`、`meta/schemas/tax_rate.yaml` |
| 合并 | `_tenant_scoped` 异常吞掉回退裸 SQL；`_ensure_same_tenant` 任一侧 None 放行；item 合并零引用迁移（子表留在 inactive 源）；`_record_merged_into` 依赖不存在列；审计 INSERT 缺 `tenant_id` | `meta/core/master_data_merge.py:39-50,141-144,177-181,189-209,250-260,737-747` |
| 查重/身份/唯一键 | `check_duplicates` 无租户、异常返回 `[]`；`collab_identity` 全部查询无租户；`_validate_business_key_uniqueness` 无租户且 `except: pass` | `meta/core/master_data.py:93-158`、`meta/core/collab_identity.py:85-153`、`meta/core/action_executor.py:709-764` |
| 租户守卫 | 三个守卫查询异常 fail-open；`purchase_pricing_determinations` 同时在 generated 租户表与手写平台表 | `meta/services/tax_guard_service.py:145-170`、`meta/services/currency_rate_guard_service.py:91-98`、`meta/services/uom_conversion_guard_service.py:640-655`、`meta/core/tenant_tables_generated.py:397`、`meta/core/tenancy.py:44-46` |

---

## 2. B1-0 元数据声明与消费闭环（元数据模型驱动，先落）

### 2.1 原则

1. **数据模型语义只在 schema 声明一次**：对象是否可合并、合并迁哪些引用表、有效期端点语义、租户分类、枚举默认值 —— 全部是元数据；服务代码只做解释器，不得维护平行常量/白名单/字面量。
2. **新键四件套**（沿用项目既有声明门禁）：
   - `meta/core/declaration_schema.py` `KNOWN_KEYS` 登记（含嵌套块键）；
   - `meta/core/declaration_consumers.py` `CONSUMERS` 登记真实可调用消费方（`dotted.path` 元组）；
   - 加载期（`yaml_loader`）或 lint 规则（`meta/masterdata/lint_rules/`）校验取值形态与跨表引用；
   - 测试覆盖「声明合法通过 / 声明非法被拒 / 运行时确实读声明」。
3. **生成物只由工具生成**：`masterdata_registry.json` 经 `python -m meta.tools.masterdata_registry --generate` 生成，`--check` 入验收；禁止手改。

### 2.2 B1-0a `master_data_profile` 键白名单唯一化（去 3 副本）

| 项 | 改动 |
|---|---|
| 唯一真源 | `declaration_schema.KNOWN_KEYS['master_data_profile']` 增加 `merge`；新增嵌套键 `master_data_profile.merge`（`enabled / references / person_references / person_conflict_keys / forbidden_direct_tables`）、`master_data_profile.merge.reference`（`table / column / role`）、`master_data_profile.merge.conflict_key`（`table / keys / reason`） |
| 派生 | `yaml_loader._MASTER_DATA_PROFILE_KEYS` 删除，`parse_master_data_profile` 改为引用 `declaration_schema.KNOWN_KEYS['master_data_profile']`；`masterdata_registry.PROFILE_KEYS` 改为 `frozenset(KNOWN_KEYS['master_data_profile'])`（不再手写副本） |
| 嵌套校验 | `validate_declaration` 在 `master_data_profile` 校验后追加 `merge` 块（映射 + `validate_keys('master_data_profile.merge', ...)` + 条目键校验）；`parse_master_data_profile` 同步做加载期硬校验（非法直接 `ValueError`，fail-fast） |
| 验收 | `grep -n "_MASTER_DATA_PROFILE_KEYS" meta/` 无结果；`masterdata_registry --check` 无 diff；`test_masterdata_enterprise_*.py` 既有用例全绿 |

### 2.3 B1-0b 合并能力与引用迁移声明化（`master_data_profile.merge`）

**声明示例（`meta/schemas/party.yaml`，条目以现文件常量为准原样搬入，不改语义）**：

```yaml
master_data_profile:
  kind: core
  domain: party
  owner: masterdata.party
  sharing: tenant
  change_fields: [code, name, party_type, status, org_id]
  merge:
    enabled: true
    references:                       # 原 PARTY_REFERENCE_TABLES + ACCOUNT_TABLE_ROLES 合并表达
      - {table: party_addresses, column: party_id}
      - {table: party_tax_registrations, column: party_id}
      - {table: customer_accounts, column: relation_id, role: customer}
      - {table: vendor_accounts, column: relation_id, role: vendor}
    person_references:                # 原 PERSON_REFERENCE_TABLES（逐项搬入）
      - {table: <原表>, column: <原列>}
    person_conflict_keys:             # 原 PERSON_CONFLICT_KEYS + PERSON_CONFLICT_REASONS（reason 并入条目）
      - {table: <原表>, keys: [<原键...>], reason: <原 reason>}
    forbidden_direct_tables:          # 原 PERSON_DIRECT_MERGE_FORBIDDEN_TABLES
      - <原表...>
```

**字段语义**：

| 键 | 语义 |
|---|---|
| `enabled` | bool，缺省 `false`。`true` 才允许合并；无 `merge` 块或 `enabled != true` → 409 `MERGE_OBJECT_UNSUPPORTED`（**代码不再维护对象白名单**） |
| `references` | 对象级引用迁移清单；迁移/一致性校验只遍历此清单；条目 `role` 存在时要求目标 `party_relations.role` 匹配（原 `ACCOUNT_TABLE_ROLES` 语义） |
| `person_references` | 人员合并（`MergePerson` 路径）改挂表清单 |
| `person_conflict_keys` | 人员合并目标已存在自然键时的冲突键 + `reason`（替代原 `PERSON_CONFLICT_KEYS` / `PERSON_CONFLICT_REASONS`） |
| `forbidden_direct_tables` | 禁止直接合并的人员表（原 `PERSON_DIRECT_MERGE_FORBIDDEN_TABLES`） |

**校验（lint + 加载期）**：

| # | 规则 |
|---|---|
| 1 | `references[].table` / `person_references[].table` / `person_conflict_keys[].table` 必须在 schema 表集合内（经 registry 表索引），且 `column` 非空字符串；表无 schema 的历史表沿用现文件白名单并在 lint 中显式列出，不得静默放过 |
| 2 | `enabled: true` 时 `references` 必须非空（否则 lint ERROR：声明可合并但无迁移清单）；`enabled: false` 时不得声明 `references`（避免死配置） |
| 3 | `person_conflict_keys[].table` 必须出现在 `person_references` 的 table 集合内；`keys` 非空且 `reason` 非空 |
| 4 | `role` 非空字符串；若 `party_relation.role` 枚举可解析，必须在枚举内 |

**消费方（`meta/core/master_data_merge.py`）**：

- 新增 `_merge_profile(meta_obj)`：读取 `master_data_profile.merge`（缺失返回 `{}`），供 `validate_merge` / 迁移 / 一致性校验 / 人员合并统一读取；
- `validate_merge`：`if not profile.get('enabled'): raise 409 MERGE_OBJECT_UNSUPPORTED`；
- `_migrate_party_references` / `_verify_merge_consistency` 遍历 `profile['references']`；人员路径遍历 `person_references` / `person_conflict_keys` / `forbidden_direct_tables`；
- **删除**模块常量 `PARTY_REFERENCE_TABLES`、`ACCOUNT_TABLE_ROLES`、`PERSON_REFERENCE_TABLES`、`PERSON_CONFLICT_KEYS`、`PERSON_CONFLICT_REASONS`、`PERSON_DIRECT_MERGE_FORBIDDEN_TABLES`（已确认仅本文件使用，无外部 import）。

**注册**：`CONSUMERS['master_data_profile.merge']` / `['master_data_profile.merge.reference']` / `['master_data_profile.merge.conflict_key']` → `meta.core.master_data_merge._merge_profile`（及 `meta.core.yaml_loader.parse_master_data_profile`）。

### 2.4 B1-0c 时间语义声明化（顶层 `temporal_semantics`）

| 取值 | 语义 | 使用对象 |
|---|---|---|
| `half_open` | 区间表：`effective_from <= d < effective_to`，`effective_to IS NULL` 长期有效 | `tax_rate` |
| `as_of_latest` | 生效点表：取 `valid_from <= d` 中 `valid_from DESC, id DESC` 最新一行 | `currency_rate` |

- 声明：`meta/schemas/tax_rate.yaml` 顶层 `temporal_semantics: half_open`；`meta/schemas/currency_rate.yaml` 顶层 `temporal_semantics: as_of_latest`。
- 注册：`KNOWN_KEYS['bo']` 增 `temporal_semantics`；`MetaObject` 增字段 `temporal_semantics: str = ''`（`meta/core/models.py`，与 `master_data_profile` 同区）；`yaml_loader` 加载时读取并校验闭集；`CONSUMERS['temporal_semantics']` → `meta.core.masterdata_registry.temporal_semantics_of`、`meta.core.tax_rate_resolver.resolve_tax_rate`、`meta.core.currency_convert.resolve_rate_detail`。
- `masterdata_registry.temporal_semantics_of(obj_or_id)`：唯一读取入口；`collect_registry` 输出 `temporal_semantics` 字段（生成物同步）。
- lint 规则（新增，登记到 `meta/masterdata/lint_rules/`）：
  - 字段含 `effective_from` 的对象必须声明 `temporal_semantics: half_open`（缺省或错值 → ERROR）；
  - 字段含 `valid_from` 且无 `effective_from` 的汇率类对象必须声明 `as_of_latest`；
  - 解析器断言：`tax_rate_resolver` 断言 `temporal_semantics_of('tax_rate') == 'half_open'`；`currency_convert` 断言 `== 'as_of_latest'`；不符立即 `ValueError`（不静默按错误语义取数）。

### 2.5 B1-0d 汇率默认 `rate_types` 从 schema 派生

- `resolve_rate_detail` 默认参数不再写字面量：`DEFAULT_RATE_TYPES = (default_rate_type(),)`，`default_rate_type()` 从 `currency_rate` schema 的 `rate_type` 字段默认值派生（经 registry 读取；schema 未声明默认值 → 加载期报错）。
- 调用方的业务回退链（如 `rebate` 的 corporate→spot）属于业务策略，仍由调用方显式传 `rate_types`，不入元数据。

### 2.6 测试（`meta/tests/core/test_masterdata_declarations_b1.py`）

- `KNOWN_KEYS['master_data_profile']` 与 `yaml_loader` / `masterdata_registry` 同源（改 KNOWN_KEYS 即同步，无需改 3 处）；
- `party.yaml` 声明解析成功且 `_merge_profile` 返回 `enabled=True`、引用清单与旧常量逐项等价（以旧常量快照断言迁移无遗漏）；
- 非法声明被拒：`enabled: true` + 空 `references`、`merge` 未知键、`person_conflict_keys.table` 不在 `person_references`、`temporal_semantics` 未知值 / `tax_rate` 缺声明；
- `temporal_semantics_of` 返回 `tax_rate=half_open`、`currency_rate=as_of_latest`；`DEFAULT_RATE_TYPES` 等于 schema 默认值；
- 声明消费登记：新键均在 `CONSUMERS` 且可解析到真实 callable（复用既有 declaration gate 测试模式）。

---

## 3. B1-1 汇率解析单一实现

### 3.1 单一事实裁定

`currency_rates` 的**取数语义**唯一实现 = `meta/core/currency_convert.py`。业务服务只调用解析器，禁止再写 `FROM currency_rates` 的换算 SQL（写前守卫 `currency_rate_guard_service` 的校验查询除外）。

### 3.2 解析器契约

```python
# meta/core/currency_convert.py
DEFAULT_RATE_TYPES = (default_rate_type(),)   # B1-0d：从 currency_rate schema 派生，非字面量

def resolve_rate_detail(
    data_source, from_currency_id, to_currency_id, rate_date=None, *,
    rate_types=None, tenant_id=None, allow_inverse=True,
) -> Optional[dict]:
    """rate_types=None 时取 DEFAULT_RATE_TYPES；
    返回 {'rate': Decimal, 'rate_type': str, 'valid_from': str, 'row_id': int,
           'direction': 'same'|'direct'|'inverse'}；无记录返回 None。"""

def resolve_rate(...)  # 兼容包装：rate_types=None（默认链）, allow_inverse=False，行为与现网一致
```

规则：

| # | 规则 |
|---|---|
| 1 | 同币种直接返回 `rate=1, direction='same'`，不查库 |
| 2 | `rate_date` 缺省 = 今天（沿用现状） |
| 3 | 租户：`apply_tenant_scope(sql, params, table='currency_rates', data_source=data_source)`，禁止手写 `tenant_id = ?`；异常上抛 |
| 4 | 语义声明：调用前断言 `temporal_semantics_of('currency_rate') == 'as_of_latest'`（B1-0c） |
| 5 | 按 `rate_types` 顺序回退：对每个 type 先查 direct（`currency_id=from AND to_currency_id=to`），未命中且 `allow_inverse` 再查 reverse（`currency_id=to AND to_currency_id=from`），命中即返回并停止后续 type |
| 6 | 排序统一 `ORDER BY valid_from DESC, id DESC LIMIT 1`（同日多行取最大 id） |
| 7 | 倒数统一 `Decimal(1) / Decimal(raw)`，`quantize(Decimal('0.0000000001'), ROUND_HALF_UP)` |
| 8 | 仅「查无记录」返回 None；数据库/租户异常原样上抛 |

### 3.3 调用方收口（5 处 → 1 处）

| 调用方 | 收口后参数 | 行为变化 |
|---|---|---|
| `sales_order_pricing_service._resolve_exchange_rate` | `rate_types=None`（默认链），`allow_inverse=True` | 新增反向汇率回退（原无）；缺汇率仍走既有错误码 |
| `rebate_volume_service._rate_on` | `rate_types=('corporate','spot'), allow_inverse=True` | 补 `id DESC` 同日决胜；其余不变 |
| `expense_common.fx_rate` | `rate_types=None`（默认链），`allow_inverse=True` | **修复**：补租户过滤、补 rate_type 约束；仅捕获 `CurrencyRateMissing` 返回 None，其它异常上抛 |
| `customer_credit/exposure_service` | `rate_types=(ctx_rate_type or default_rate_type(),), allow_inverse=True` | 语义不变，改委托解析器（去掉自写子查询） |
| `currency_convert.resolve_rate`（既有调用方） | 兼容包装 `allow_inverse=False` | 不变 |

### 3.4 测试

新增 `meta/tests/core/test_fx_resolver_ssot.py`：
- 同币种短路；direct；inverse（含 10 位量化）；同日多行取 id 最大；`valid_from` 未来不命中；
- `rate_types=('corporate','spot')`：corporate 有则命中，无则回退 spot；
- 租户隔离：租户 2 的汇率对租户 1 不可见（同库双租户）；
- 无记录返回 None；异常（桩 ds 抛错）向上抛；
- 默认链来自 schema：`DEFAULT_RATE_TYPES == (schema_default,)`（改 schema 默认值可影响默认链，无代码字面量）；
- 断言：`meta/services/**` 中除 `currency_rate_guard_service.py` 外不再出现 `FROM currency_rates`。

---

## 4. B1-2 税率解析单一实现（半开区间）

### 4.1 单一事实裁定

- 有效期语义真源 = `meta/schemas/tax_rate.yaml` 的声明：`temporal_semantics: half_open`（**半开区间 `[effective_from, effective_to)`**，`effective_to IS NULL` 表示长期有效）。
- 解析唯一实现 = 新增 `meta/core/tax_rate_resolver.py`；业务服务禁止再写 `FROM tax_rates` 取数 SQL（守卫重叠校验除外）。

### 4.2 解析器契约

```python
# meta/core/tax_rate_resolver.py
def resolve_tax_rate(data_source, tax_code_id, on_date=None, *, tenant_id=None) -> Optional[dict]:
    """返回 {'id', 'rate_percent', 'effective_from', 'effective_to'}；无命中返回 None。"""

def is_effective(row: dict, on_date: str) -> bool: ...          # 纯函数：半开判定
def ranges_overlap(a_from, a_to, b_from, b_to) -> bool: ...     # 纯函数：[from, to) 重叠
```

规则：

| # | 规则 |
|---|---|
| 1 | 语义声明：调用前断言 `temporal_semantics_of('tax_rate') == 'half_open'`（B1-0c），不符抛 `ValueError` |
| 2 | 条件：`effective_from <= on_date AND (effective_to IS NULL OR on_date < effective_to)` |
| 3 | 排序：`ORDER BY effective_from DESC, id DESC LIMIT 1` |
| 4 | 租户：`apply_tenant_scope(..., table='tax_rates', data_source=data_source)`；禁止手写 `tenant_id = ?` |
| 5 | 无命中返回 None；数据库/租户异常上抛（不得静默按 0 税） |

### 4.3 调用方收口（4 处）

| 调用方 | 改动 | 行为变化 |
|---|---|---|
| `amount_writer._lookup_rate_percent` | 委托解析器；去掉 `except Exception → None` | 异常不再被当作「无税率」 |
| `supplier_award_service._resolve_tax_rate` | 委托解析器；去掉手写 `tenant_id = ?` 与 `effective_to >=` | **修复**：`effective_to` 当天不再命中旧税率（半开） |
| `rebate_settlement_service._tax_defaults` | 委托解析器 | **修复**：补 `effective_to` 上界（原忽略，过期税率仍命中） |
| `tax_guard_service`（重叠/边界校验） | 复用 `is_effective` / `ranges_overlap` | 校验项集合不变，只统一端点判定 |

### 4.4 测试

新增 `meta/tests/core/test_tax_rate_resolver_ssot.py`：
- `effective_from` 当天命中、`effective_to` 当天**不**命中（半开）、`effective_to IS NULL` 长期命中；
- 多行重叠取 `effective_from` 最大，同日取 id 最大；
- 租户隔离；无命中 None；异常上抛；
- `ranges_overlap` 边界：`[1/1, 2/1)` 与 `[2/1, 3/1)` 不重叠，`[1/1, 2/1]` 输入按半开处理；
- 声明驱动：把 `temporal_semantics_of` 桩成非 `half_open` 时解析器抛 `ValueError`；
- 更新 `supplier_award` / `rebate_settlement` / `amount_writer` 既有测试中依赖旧端点语义的用例，并各补一条「边界日」回归。

---

## 5. B1-3 合并 fail-closed 与引用边界

| ID | 改动 | 说明 |
|---|---|---|
| B1-3a | `_tenant_scoped` 删除 `except Exception` 回退原 SQL；统一经 `apply_tenant_scope(..., data_source=ds)`，异常上抛 | `_load_row` / 引用迁移 / `_verify_merge_consistency` / `_write_audit_merge` / unmerge 全部覆盖 |
| B1-3b | `_ensure_same_tenant`：`has_tenant_column(ds, table)` 为真时，任一侧 `tenant_id is None` → 409 `MERGE_TENANT_UNRESOLVED`；两侧有值且不等 → 403（既有）；表无 tenant 列（旧库/桩）→ 维持放行 | 不再「任一侧 None 即放行」 |
| B1-3c | 合并资格声明化（B1-0b）：`validate_merge` 读 `master_data_profile.merge.enabled`；无声明或 false → 409 `MERGE_OBJECT_UNSUPPORTED`（当前仅 `party` 声明；`item` 无声明 → 拒绝；B4 补 item `merge` 声明后自动开放） | 删除代码内对象白名单；不再「代码里只有 party」与「能力声明」两套口径 |
| B1-3d | 不新增 `merged_into_party_id` 列（归并关系唯一载体 = `collab_identity_alias`）；删除 `_record_merged_into` 与调用；响应键 `merged_into_recorded` 保留恒 `False` | 去掉死分支，DTO 契约不破坏 |
| B1-3e | `_write_audit_merge` INSERT 用 `tenant_insert_parts(ds, 'audit_logs')` 盖章 | `audit_logs` 是租户表（`tenant_tables_generated.py:48`），原实现跨租户落到默认租户，且 `_verify_merge_consistency` 审计校验在非 1 租户必失败 |
| B1-3f | 引用迁移/一致性校验/人员冲突键全部改为遍历 B1-0b 声明（删除 6 个硬编码常量） | 迁移集合由 `party.yaml` 唯一声明；声明漂移由 lint 拦截 |
| B1-3g | unmerge 契约不变（已迁移引用不回滚，仅恢复状态与别名）；租户作用域随 B1-3a fail-closed | 在模块 docstring 显式标注该边界 |

测试（`meta/tests/core/test_master_data_merge.py` 扩展）：
- 双租户库：A 租户 party 不可被 B 租户合并（404/403），`_tenant_scoped` 异常场景合并整体回滚；
- `tenant_id` 为 NULL（列存在）→ 409 `MERGE_TENANT_UNRESOLVED`；无 tenant 列（桩库）→ 行为不变；
- `item` 合并 → 409 `MERGE_OBJECT_UNSUPPORTED`；既有 item 合并用例同步改为断言拒绝；
- 租户 2 下 party 合并：审计行 `tenant_id=2`，`_verify_merge_consistency` 通过；
- 声明驱动：桩掉 `party` 的 `merge.enabled=False` → 合并被拒；桩掉某条 reference → 该表不迁移（证明运行时读声明而非代码常量）。

---

## 6. B1-4 查重 / 外部身份 / 业务键唯一校验：租户 + fail-closed

| 目标 | 改动 | 失败语义 |
|---|---|---|
| `meta/core/master_data.py` `check_duplicates` / `_query_by_group` | 查询追加 `tenant_condition(meta_obj.table_name, data_source)`；删除 `except Exception: return []`；`data_source is None` 不再返回 `decision='clear'` | 抛 `DuplicateCheckError`（保留原始异常为 `__cause__`） |
| `meta/api/bo/actions.py` duplicate-check 路由 | 捕获 `DuplicateCheckError` → 503 + `DUPLICATE_CHECK_UNAVAILABLE` | 不静默返回「无重复」 |
| `meta/core/collab_identity.py` | `resolve_uid_alias` / `get_active_or_latest_uid_alias` / `list_uid_aliases` / `retire_uid_alias` / `write_uid_alias` 的去重查询统一 `apply_tenant_scope(..., table=TABLE, data_source=ds)`；`TABLE='collab_identity_alias'`（租户表，`tenant_tables_generated.py:104`）；写路径缺盖章处补 `tenant_insert_parts` | 异常上抛 |
| `meta/core/action_executor.py` `_validate_business_key_uniqueness` | 唯一性 SQL 追加 `tenant_condition(meta_object.table_name, self.ds)`；删除 `except Exception: pass` | 异常上抛 → 保存失败（不再跳过唯一校验） |

测试：
- 新增 `meta/tests/core/test_master_data_tenant_isolation.py`：租户 A/B 同名 party、同业务键 item 互不可见；查重跨租户不命中；`check_duplicates` 在 ds 异常时抛 `DuplicateCheckError`，API 返回 503；
- `collab_identity`：A 租户写入 `uid_alias`，B 租户 `resolve_uid_alias` 返回 None；同租户正常解析；
- `action_executor`：跨租户同业务键可保存；查询异常时保存被阻断。

---

## 7. B1-5 租户守卫与平台表口径

| ID | 改动 | 说明 |
|---|---|---|
| B1-5a | 三守卫查询异常 fail-open → fail-closed：`tax_guard_service._one/_all/_load_tax_code`、`currency_rate_guard_service._one`、`uom_conversion_guard_service._tenant_scoped_one/_tenant_scoped_rows` | 查询失败不再返回 None/[] 放行；按各守卫既有违规结构返回阻断结果，错误码 `MASTER_DATA_GUARD_UNAVAILABLE`；调用方签名不变 |
| B1-5b | `purchase_pricing_determinations` 口径对齐：`meta/schemas/purchase_pricing_determination.yaml` 显式 `tenancy: exempt` + `tenancy_reason`（v179 历史表无 tenant_id，租户化 P2，引 `spec-scm-sales-master-data-2026-12-19.md` §5.7）；重生成 `meta/core/tenant_tables_generated.py`（移出 `SCHEMA_TENANT_TABLES` 入 `SCHEMA_EXEMPT_TABLES`）；`tenancy.PLATFORM_TABLES` 条目按 `test_tenant_classification` 约束处理 | 消除「generated=租户表 / 手写=平台表 / DDL 无 tenant_id」三方矛盾；`is_tenant_scoped` 统一为 False |
| B1-5c | `has_tenant_column` 探针语义不变（兼容桩/旧库）；新增防回归测试：真实库上 `SCHEMA_TENANT_TABLES - 已知历史无列清单` 全部 `has_tenant_column=True`，且 `reset_tenant_column_cache` 后仍成立 | 防止探针异常静默变成全局 fail-open |
| B1-5d | 租户分类一致性门禁（元数据驱动）：新增测试断言 `SCHEMA_TENANT_TABLES ∩ PLATFORM_TABLES = ∅` 且 `SCHEMA_TENANT_TABLES` 每张表有 tenant 列（除显式历史清单）；`tenancy` 声明仍是唯一真源，手写表只做兼容派生 | 防止再出现「generated 与手写口径各说各话」 |

测试：
- 守卫：桩 ds 抛错时三守卫均返回阻断结果（含 `MASTER_DATA_GUARD_UNAVAILABLE`），正常库不受影响；
- `test_tenant_classification.py` 通过；`tenant_tables_generated.py` 重新生成后无 diff 漂移；
- 租户分类一致性断言通过。

---

## 8. 错误码与提示登记

| 错误码 | HTTP/出口 | 触发 | 修复提示（error_fix_hints） |
|---|---|---|---|
| `MERGE_OBJECT_UNSUPPORTED` | 409 | 对象未声明 `master_data_profile.merge.enabled: true`（当前含 item） | 当前仅支持已声明合并能力的业务伙伴（party/person）合并 |
| `MERGE_TENANT_UNRESOLVED` | 409 | 租户表记录 `tenant_id` 为空 | 先补齐记录租户归属再合并 |
| `DUPLICATE_CHECK_UNAVAILABLE` | 503 | 查重查询失败/数据源不可用 | 稍后重试或联系管理员检查数据库 |
| `MASTER_DATA_GUARD_UNAVAILABLE` | 守卫既有出口 | 税率/汇率/单位守卫查询失败 | 主数据校验暂不可用，已阻断写入 |

登记位置：`meta/core/error_codes.py` + `meta/core/error_fix_hints.py`（与 Phase 0 错误码登记同模式）。

---

## 9. 实施顺序、验证与门禁

1. **B1-0**（声明层先落）：profile 白名单唯一化 → `merge` 声明 + `master_data_merge` 读声明 → `temporal_semantics` 声明 + registry 读取 → 默认汇率类型派生；同时跑 `masterdata_registry --generate/--check` 与声明测试；
2. B1-1 → B1-2（纯新增解析器 + 调用方委托，风险最低）；
3. B1-3（合并 fail-closed；item 合并测试改断言）；
4. B1-4（查重/身份/唯一校验租户化）；
5. B1-5（守卫 fail-closed + 平台表口径 + 探针防回归 + 分类一致性）；
6. B1-6 收尾：错误码/提示、文档注记、全量定向测试。

验证命令（唯一测试入口，禁 pytest）：

```powershell
python -m meta.tools.masterdata_registry --generate
python -m meta.tools.masterdata_registry --check
python d:/filework/test.py --file meta/tests/core/test_masterdata_declarations_b1.py
python d:/filework/test.py --file meta/tests/core/test_fx_resolver_ssot.py
python d:/filework/test.py --file meta/tests/core/test_tax_rate_resolver_ssot.py
python d:/filework/test.py --file meta/tests/core/test_master_data_tenant_isolation.py
python d:/filework/test.py --file meta/tests/core/test_master_data_merge.py
python d:/filework/test.py --failed        # 串行确认
```

静态门禁：`lint_tests --changed`、`check_agent_knowledge --strict`（若改规则/知识库）、`gen_specs_index`（本 spec 入库后）。

分支与提交：`agent/md-ssot`（worktree `D:/filework/md-ssot-worktree`），按 B1-0…B1-5 分 6 个 commit，全部完成后 merge 主干并做 L9 双端校验。

### 验收清单

- [ ] 声明层：`master_data_profile` 键白名单仅 1 处真源；`merge` / `temporal_semantics` 新键完成 KNOWN_KEYS + CONSUMERS + 加载期/lint + 测试四件套；`masterdata_registry --check` 无 diff；
- [ ] 合并：`master_data_merge.py` 无硬编码引用表/冲突键常量；合并资格由 `merge.enabled` 决定；item 拒绝、tenant 未定拒绝、审计 tenant 正确、无 tenant 列兼容；
- [ ] `meta/services/**`（除 `currency_rate_guard_service.py`）无 `FROM currency_rates`；默认链来自 schema 默认值；
- [x] `meta/**`（除 `tax_rate_resolver.py`、`tax_guard_service.py`）无 `FROM tax_rates`；税率解析断言 `temporal_semantics=half_open`（含 `init_tax_seed.py` 已收口到 `find_rate_id`）；
- [ ] `check_duplicates` / `collab_identity` / `_validate_business_key_uniqueness` 均有跨租户测试且无 `except ... pass/return []`；
- [ ] 三守卫异常场景均阻断；
- [ ] `purchase_pricing_determinations` 仅出现在 `SCHEMA_EXEMPT_TABLES`；租户分类一致性断言通过；
- [ ] 4 个新错误码已登记且有 hint；
- [ ] 定向测试 + `test.py --failed` 全绿。

---

## 10. 非目标（留给 B2 / B3 / B4）

- **B2 写路径收口**：transition 发 `masterdata.changed.v1`、补齐 `change_fields`、org_adjustment / seed / offer / variant / mirror 直写收编、导入 `skip_audit`、事件载荷 `tenant_id`。
- **B3 治理元数据与门禁（剩余）**：MG-01/MG-02、`category=master_data` 口径、service_bindings/DQ/CDE 覆盖、断链 spec_ref、`registry --check` 入 CI。
  - 原保留偏差已于 2026-12-23 收口：`document_type` `sharing: tenant`（与 `tenancy: tenant` 一致）、24 张平台表 schema 显式 `tenancy: exempt`（租户分类零重叠）、MDL-03 强制所有含 `effective_from` 对象声明 `half_open`（48 个存量 schema 补齐）、`init_tax_seed.py` 读取收口到 `tax_rate_resolver.find_rate_id`、`doc_flow_rule` 枚举字段补 `value_help.source`。
- **B4 结构债**：`org_hierarchy` 退役、`person_profile.mobile/email` 收口、`org_legal_entity` 谓词、`sales_uom` 双声明、**item 补 `merge` 声明与引用迁移**、`tax_classification` 映射、`party.name` 同步、`employee` 枚举漂移、`uom` 两层换算校验、汇率/税率停用与版本列。

## 11. 风险与待决

| 风险 | 应对 |
|---|---|
| 新增声明键若漏登记 CONSUMERS / 校验，会导致加载期或门禁失败 | 严格按四件套落地；先在 B1-0 跑通声明测试与 registry `--check`，再进入 B1-1 之后改动 |
| `merge` 声明搬迁与现有常量若有一项遗漏，合并迁移会漏表 | `test_masterdata_declarations_b1.py` 用旧常量快照逐项断言等价；迁移清单以现文件为准原样搬入 |
| `temporal_semantics` 成为新顶层键后，存量 schema 若被误加或缺失会被 lint 拦截 | MDL-03 强制：含 `effective_from` 的对象必须 `half_open`（48 个存量 schema 已补齐）、`currency_rate` 必须 `as_of_latest`；`half_open` 需有 `effective_from`、`as_of_latest` 需有 `valid_from` |
| 税率半开边界修正会改变边界日金额（supplier_award / rebate_settlement） | 属口径纠错（以 schema 声明为准）；测试显式覆盖边界日；上线说明标注 |
| 汇率新增反向回退（sales_order_pricing）可能让原先报「缺汇率」的单据通过 | 与其余 4 处对齐；如产品要求销售定价禁止倒数，只改该调用方 `allow_inverse=False` |
| 守卫 fail-closed 在库结构异常时阻断写入 | 错误码 + hint 明确；回滚路径 = revert 对应 commit（无迁移，无数据不可逆） |
| item 合并被临时禁用 | 合并入口提示 `MERGE_OBJECT_UNSUPPORTED`；B4 在 `item.yaml` 声明 `merge` 后自动开放（无需改合并代码） |
| 待决：`expense_common` 报销汇率是否需 `corporate` 优先 | 默认链来自 schema（`spot`）；若财务确认，仅改该调用方 `rate_types=('corporate','spot')` |
