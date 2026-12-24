# Spec：租户防线通用化到全部 BO 类型 + 身份声明单一事实审视

> 状态：已实施（2026-12-24；含 §6 遗留治理 L1/L2a/L3a/L3b）
> 范围：MDL-06 去 `master_data_profile` 门槛（覆盖全部租户表 BO 类型）、顶层 `semantics.business_key` 声明形状 fail-closed、存量声明修复/审计例外、非主数据 BO（单据/行/配置）隔离矩阵测试；遗留治理：平台声明形状、真漂移、top-only ratchet、EnrichmentEngine 租户缓存隔离、取号/doc_flow 双租户矩阵
> 上游：`spec-tenant-defense-hardening-2026-12-23.md`（WP1–WP6）、`spec-business-key-identity-2026-11-20/spec.md`
> 不在范围：租户隔离运行期逻辑（WP1–WP6 已完成，不回退）、字段级/顶层业务键 165 处存量漂移的批量改写

---

## 0. 实现契约摘要（≤50 行）

```text
1. 运行期身份唯一裁决仍是 business_key_resolver（alternative_keys > field.semantics.business_key
   > import_export.conflict_key）；本规格不新增第二套运行期解析器。
2. 顶层 semantics.business_key 定位为「声明层身份描述」（供 lint/审计/工具读），
   不得被任何工具用于推断运行期唯一性裁决；声明形状必须 fail-closed：
   非空 list[str]；布尔/标量/空列表视为声明错误（ERROR）。
3. MDL-06 去 master_data_profile 门槛：所有 tenant 非视图表（546 张）只要声明了顶层
   semantics.business_key，生成 DDL 必须存在含 tenant_id 的唯一约束覆盖该键列集合，
   否则 ERROR；例外仅允许登记在 MDL06_EXCEPTIONS（带语义理由，可审计，不占基线）。
4. registry / resolver 不读顶层 semantics.business_key 做唯一性裁决；两层声明的漂移
   （165 处）不在本批批量改写，只约束新/改声明与 lint 覆盖面。
5. 存量 8 处缺口修复：product 声明错误改 [code]；customer_credit_profile 对齐已有
   更强唯一约束 (customer_account_id, scope_key)；4 张补 (tenant_id, 键列) 唯一索引；
   2 张登记 MDL06_EXCEPTIONS（状态相关约束由服务层校验）。
6. 非主数据 BO 隔离矩阵：business_document(purchase_orders)、business_document_line
   (purchase_order_lines)、business_config(store_profiles) 双租户读写/唯一键/守卫用例。
7. 验证：MDL-05/06/07 全绿（零基线）；sync_schema --check --against snapshot 一致；
   test_tenant_declarations_wp4 + test_tenant_bo_isolation_matrix 全绿。
```

---

## 1. 身份声明单一事实审视（main `a0e22f46` 实测，2026-12-24）

| 事实 | 数值 | 结论 |
|---|---:|---|
| tenant 非视图表 | 546 | WP1–WP3 按表生效，已天然覆盖所有 BO 类型 |
| 声明顶层 `semantics.business_key` 的 tenant 表 | 219 | MDL-06 此前仅校验其中 61 张（带 `master_data_profile`）|
| 非主数据对象（158 张）中 DDL 无租户内唯一支撑 | 8 | **真实盲区**：MDL-06 被 `master_data_profile` 门槛挡住未拦 |
| 顶层 `semantics.business_key` 非法形状（布尔 `true`） | 1（product，租户）；另 business_object 为 platform | 声明错误，需修复/后续处理 |
| 顶层与字段级 `business_key` 不一致 | 165 | 两套口径语义不同（声明层 vs 运行期标记），本批不批量改写 |
| 仅字段级 `business_key`（无顶层声明）的 tenant 表 | 59 | 由运行期 resolver 校验唯一性，不新增 DDL 门槛 |

单一事实边界裁定：

- **运行期身份事实**：`meta/core/business_key_resolver.py` 唯一解析（alternative_keys → field.semantics.business_key → conflict_key）；`metadata_driven_validator` / `action_executor` / 索引生成只消费它。
- **声明层身份描述**：顶层 `semantics.business_key` 仅作为对象身份契约描述，由 MDL-06 校验其「声明即受租户内唯一约束支撑」；不得在运行期被当作唯一性来源（禁止双裁决）。
- **禁止双写推导**：不自动用字段级推导顶层或反向覆盖，避免制造第二事实；新增/修改声明必须自身结构合法并通过 MDL-06。

---

## 2. 工作包

### WP-G1 MDL-06 通用化（`meta/masterdata/lint_rules/declarations.py`）

1. 移除 `isinstance(profile, dict)` 门槛：tenant 非视图表均校验顶层 `semantics.business_key`。
2. 声明形状 fail-closed：`business_key` 存在时必须是 `list[str]` 非空且元素为非空字符串；否则报 `MDL-06` ERROR（`field=business_key.shape`，`baseline_key=MDL-06|rel|business_key|shape`）。
3. 覆盖判定沿用 `_has_tenant_unique(blobs, cols)`（唯一约束含 `tenant_id` 且覆盖全部键列）。
4. 例外仅走 `MDL06_EXCEPTIONS`（每条带语义理由），不新增/不抬高基线。

### WP-G2 存量声明修复

| 对象 | 问题 | 处置 |
|---|---|---|
| product | `semantics.business_key: true`（非法形状） | 改 `[code]`（字段级 business_key + DDL `UNIQUE(tenant_id, code)` 已具备） |
| customer_credit_profile | 声明三元组，DDL 唯一约束为 `(tenant_id, customer_account_id, scope_key)`（更强） | 声明对齐为 `[customer_account_id, scope_key]`（scope_key 已含作用域，币种不参与唯一） |
| contract_obligations | 声明键无唯一索引 | 补 `uq_contract_obligations_key`（unique） |
| contract_revisions | 声明键无唯一索引 | 补 `uq_contract_revisions_key`（unique） |
| grir_accrual_lines | 声明键无唯一索引 | 补 `uq_grir_accrual_lines_key`（unique） |
| sla_coverages | 声明键无唯一索引 | 补 `uq_sla_coverage_name`（unique） |
| cash_drawer_sessions | 状态相关唯一（同班次最多一个 open）无法用静态唯一索引表达 | 入 `MDL06_EXCEPTIONS` |
| store_shift_declarations | 语义唯一（start_amount 恰好一次）由服务层校验 | 入 `MDL06_EXCEPTIONS` |

改写后运行 `python -m meta.tools.sync_schema --generate` 重生 `meta/schemas/generated_schema.sql`（及 PG 快照，若基线支持）。

### WP-G3 非主数据 BO 隔离矩阵测试

- `meta/tests/service/tenant/test_tenant_bo_isolation_matrix.py`：
  - business_document（`purchase_orders`）：单号 `(tenant_id, order_no)` 租户内唯一、跨租户可同号；
  - business_document_line（`purchase_order_lines`）：行按 `(tenant_id, order_id, line_no)` 内唯一，A 租户看不到 B 租户行，跨租户按父 id 查询返回空；
  - business_config（`store_profiles`）：配置键 `(tenant_id, store_id)` 租户内唯一、跨租户互不污染；严格模式缺上下文/平台表误用 fail-closed。
- `meta/tests/core/test_tenant_declarations_wp4.py` 扩展：
  - 无 `master_data_profile` 的租户表声明 `business_key` 但 DDL 缺租户唯一 → ERROR；
  - 补齐含 `tenant_id` 唯一索引 → PASS；
  - `business_key: true`（非法形状）→ ERROR；
  - 真实仓库 `MDL06_EXCEPTIONS` 每条在 schema 中存在且 reason 非空。

---

## 3. 验收与验证

```powershell
$env:TEST_PROJECT_ROOT='D:/filework/tenant-bo-generalize-worktree'
python -m meta.tools.masterdata_lint --rule MDL-05,MDL-06,MDL-07
python -m meta.tools.sync_schema --check --against snapshot --tracked-only
python d:/filework/test.py --file meta/tests/core/test_tenant_declarations_wp4.py
python d:/filework/test.py --file meta/tests/service/tenant/test_tenant_bo_isolation_matrix.py
python d:/filework/test.py --file meta/tests/service/tenant/test_tenant_isolation_matrix.py
python d:/filework/test.py --file meta/tests/service/tenant/test_tenant_guard_strict.py
```

---

## 4. 回滚与后续

- 纯声明/lint/DDL 快照变更，无 DB 迁移；按 commit revert 即可。
- 后续（不在本批）：platform 表 `business_object.yaml` 的 `business_key: true` 形状修复；顶层/字段级 165 处漂移按域分批收口；其余 BO 类型的业务级不变量（取号、文档流、缓存租户键）补服务层隔离用例。

## 5. 执行记录

- [x] WP-G1 MDL-06 通用化：`meta/masterdata/lint_rules/declarations.py`（去 `master_data_profile` 门槛、顶层 `semantics.business_key` 形状 fail-closed、`MDL06_EXCEPTIONS` +2 审计例外）
- [x] WP-G2 存量声明修复 + DDL 重生：product `[code]`；customer_credit_profile 对齐 `[customer_account_id, scope_key]`；contract_obligations / contract_revisions / grir_accrual_lines / sla_coverages 补唯一索引；`sync_schema --generate` 重生 sqlite/pg 快照
- [x] WP-G3 测试补齐：`meta/tests/core/test_tenant_declarations_wp4.py`（8 passed）、`meta/tests/service/tenant/test_tenant_bo_isolation_matrix.py`（4 passed）、`test_tenant_isolation_matrix.py`（7 passed）
- [x] 验证：`masterdata_lint --rule MDL-05,MDL-06,MDL-07` OK；`sync_schema --check --against snapshot --tracked-only` OK（LINT-1–LINT-10 全绿）
- 后续：见 §6 遗留治理已收口 L1/L2a/L3a/L3b；剩余 L2b（top-only 106 张分域收敛）按域后置批次。

---

## 6. 遗留治理（v2，2026-12-24）

### 6.1 L1 平台声明形状修复 + 全局形状规则

- `meta/masterdata/lint_rules/declarations.py` MDL-06 形状校验扩展到全部非视图表（不分 tenancy）：非空声明必须为非空 `list[str]`、字段真实存在、非 virtual、不得包含 `tenant_id`（租户作用域为隐式维度）。
- 修复 7 张 platform 表布尔声明：business_object / domain / service_module / sub_domain → `[code]`；enum_type → `[id]`；enum_value → `[enum_type_id, code]`；version → `[product_id, name]`（与字段级/conflict_key 的运行时唯一组一致）。
- 同步清理 11 张租户表顶层键中的 `tenant_id`：attribute_definition、attribute_scope、batch_attribute_values、doc_flow_lookup、doc_flow_rule、doc_flow_rule_revision、extension_package_installations、governance_change_request_targets、package_deployments、party_attribute_values、seed_deployments。

### 6.2 L2a 真漂移修复 + top-only ratchet + field-only 核查

- 真漂移 3 处对齐（声明层与运行期 resolver 同键）：
  - device_event：connection_id 补字段级 `business_key: true`，运行期键 = `(event_id, connection_id)`，与顶层 `[connection_id, event_id]` / DDL 唯一一致；
  - measuring_point：object_type、object_id 补字段级 `business_key: true`，运行期键与顶层 `[object_type, object_id, code]` / DDL 一致；
  - type_definition：顶层去 `tenant_id` → `[scope_bo, level, code]`；scope_bo、level 补字段级 `business_key: true`。
- top-only ratchet：新增基线 `meta/schemas/.business_key_top_only_baseline.json`（version/files，共 106 条；已排除 6 张 `MDL06_EXCEPTIONS` 审计例外）。MDL-06 对“仅顶层 business_key、无运行期来源（字段级/alternative_keys/conflict_key）”的租户表：不在基线 → ERROR；基线条目已不再 top-only/已移除 → stale ERROR（基线只减不增）。
- field-only 3 张核查结论（不算 DDL 缺口）：
  - attendance_shift_patterns：`code` 由 `uq_attendance_shift_pattern_group_code(tenant_id, group_id, code)` 兜底、`anchor_date` 由 `(tenant_id, anchor_date)` 兜底 —— 实际是多独立唯一键而非组合键；
  - payroll_result_batches：`code` 与 `(source_system, source_batch_no)` 各有租户内唯一索引 —— 同上，多独立唯一键；
  - attendance_shift_swaps：`work_date` 为排班日期过滤/审计标记（无 DB 唯一约束，业务并发由审批/服务层校验）—— 无需补 DDL。
  - 残留治理点：多字段 `field.semantics.business_key` 被运行期 resolver 视为组合键，上述 2 张（多独立键）存在语义歧义，后续批次拆为 `alternative_keys` 或显式组合键，不在本批改动。

### 6.3 L3a EnrichmentEngine 租户隔离（A 级风险修复）

- `meta/core/enrichment_engine.py`：
  - 缓存桶键统一加租户前缀 `t{tid}:`（`_tenant_cache_prefix`/`_bucket_key`，覆盖 `_cache_bucket` 与 join-batch 直接读取 `_record_cache` 的位置）；跨租户不再复用显示名/引用记录缓存；
  - 全部原始 SQL 对租户表追加 `tenant_condition(table)` 谓词（`_tenant_scope_parts`：仅 `is_tenant_scoped(table)` 才追加，平台/豁免/共享表不加谓词）：`_resolve_simple`、`_resolve_simple_batch`、`_resolve_join_path`、`_resolve_join_path_batch`、`enrich_fk_display_names`（显示名/明细表/明细目标三次查询）、`enrich_association_counts`；
  - 严格模式缺租户上下文时由 `current_tenant_id()`/`tenant_condition` fail-closed 抛 `TenantContextMissingError`。
- 测试：新增 `meta/tests/service/tenant/test_enrichment_engine_tenant.py`（3 passed）覆盖 A 缓存不泄漏给 B、B 查 A id 返回空、缺上下文 fail-closed；既有 enrichment 测试（engine/cache/enum/fk_display_format）全部通过。

### 6.4 L3b 取号 / doc_flow 双租户隔离矩阵

- 新增 `meta/tests/service/tenant/test_tenant_numbering_docflow_isolation.py`（2 passed）：
  - number_sequence：tenant 1 与 tenant 2 同 code 独立计数（1→2、跨租户从 1 重起、互不推进）；
  - doc_flow：平台基线 tenant_id=0 + tenant 5 覆盖池 `inventory_return`，运行期 `DocFlowService.list_effective_rules` 按 `tenant_scope(5/6/1)` 分别得到租户覆盖/平台回退/平台基线。

### 6.5 验证

- `masterdata_lint --rule MDL-05,MDL-06,MDL-07` → OK（零基线）
- `sync_schema --check --against snapshot --tracked-only` → OK（LINT-1–LINT-10 全绿）
- `test_tenant_declarations_wp4.py` → 11 passed；`test_enrichment_engine_tenant.py` → 3 passed；`test_tenant_numbering_docflow_isolation.py` → 2 passed
- 既有回归：enrichment 引擎/缓存/枚举/display_format、tenant matrix、non-masterdata BO matrix 全部通过。
