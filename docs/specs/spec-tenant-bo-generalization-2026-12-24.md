# Spec：租户防线通用化到全部 BO 类型 + 身份声明单一事实审视

> 状态：已实施（2026-12-24；§6 L1/L2a/L3a/L3b 已落地；§7 L2b 收敛方案待实施；§8 基础设施/能力通用性漏洞清单）
> 变更：v3 增加 §7 L2b top-only 106 张收敛细化与 §8 基础设施与能力通用性漏洞（I1–I12）及优先级路线图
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

---

## 7. L2b 细化：top-only business_key 106 张收敛方案（待实施）

### 7.1 现状画像（main `3d4c54ca`）

| 维度 | 数值 | 说明 |
|---|---:|---|
| 基线表总数 | 106 | `meta/schemas/.business_key_top_only_baseline.json` |
| 带 `master_data_profile`（主数据） | 22 | transport 6 / organization 5 / retail 3 / item 3 / 其余 5 域 |
| 非主数据 BO | 84 | business_object 32、business_document 18、core_entity 11、business_document_line 9、business_config 6、auxiliary 3、relationship 2、fact/link_entity/transactional 各 1 |
| 键形态 | 单字段 40 / 复合 66 | — |
| DDL 已有 `(tenant_id + 键全集)` 唯一约束 | 106/106 | MDL-06 已保证写入侧兜底 |

缺口本质：仅“运行期 resolver 不识别身份键”（预校验/按业务键反查/导入冲突识别/错误码），非写入安全缺口。

### 7.2 按收敛机制分 3 类（机械可落地）

| 类 | 数量 | 目标机制 | DDL 影响 |
|---|---:|---|---|
| **A 复合键** | 66 | 全部键字段补 `field.semantics.business_key: true` | 零 diff：66 张均有与键集合精确一致的 schema 复合唯一索引，`index_rule_engine._get_fields_in_composite_unique` 豁免；`business_key` 组不参与 resolver 建索引（`INDEX_SOURCES` 仅 alternative_key/conflict_key） |
| **B 单字段 + `fields[].unique: true`** | 19 | 该字段补 `business_key: true` | 零 diff：`sem.business_key and not f.unique` 条件跳过推导 |
| **C 单字段 + 显式单列唯一索引** | 21 | 先修索引引擎豁免缺口（见 §8 I3），再补 `business_key: true`；备选 `alternative_keys`（零 diff，但多一种写法） | 现状直接补标记会多生成冗余 `uidx_{table}_{col}`；修引擎后零 diff |

C 类 21 张：channel_order_ext、consignment_consumption、consignment_settlement、customer_consignment_consumption、fulfillment_pickup、item_barcodes、job_family、job_grade、location_fulfillment_profile、member_account、member_attribution、member_growth_ledger、member_tier、order_processing_rule、org_unit、position、promotions、rule_hit_log、sla_coverage、store_receipt_notes、vendor_invoice。

### 7.3 需领域确认的特殊项（不机械批量）

| 对象 | 现状 | 风险/决策 | 建议 |
|---|---|---|---|
| rule_hit_log | 顶层 `[trace_key]`，DDL 唯一 `(tenant_id, trace_key, rule_id, rule_version)` | 顶层声明比 DB 实际唯一键更窄，直接补 `trace_key` 标记会误拒合法的“同 trace 不同规则/版本”行 | 顶层改为 `[trace_key, rule_id, rule_version]` 并三字段补标记（或确认 trace_key 全局唯一则补单列唯一索引） |
| item_barcodes | 顶层 `[barcode]`，DDL 同时有 `(tenant_id,barcode)` 与 `(tenant_id,location_id,barcode)` | 全局条码唯一 vs 门店内唯一的口径需确认；冗余约束需登记 | 确认“全局条码唯一”后补 `barcode` 标记；保留冗余约束并纳入 §8 I12 检查 |
| asset_task / production_task / warehouse_task | 顶层 `[task_id]`（技术外键，`unique`） | 1:1 扩展表把技术外键标为业务键会影响展示/导出语义 | 域确认：接受“task_id 即身份”或登记“1:1 扩展表例外” |
| store_profiles / location_fulfillment_profile | 顶层单键 `[location_id]` | 以位置而非编码为身份 | 确认口径后补字段标记（无需改 DDL） |
| task_kind_profile | 顶层 `[kind]` | 枚举型引用配置 | 确认后补 `kind` 标记 |

既有残留（不在 106 中，建议同期收口）：`attendance_shift_patterns`、`payroll_result_batches` 多字段 `business_key` 实际是“多个独立唯一键”，resolver 视为组合键 —— 见 §8 I2。

### 7.4 批次划分

1. **MASTER（22 张，主数据，先做）**：transport 6、organization 5、item 3、retail 3、carrier/pack_spec/task_kind_profile/location_fulfillment_profile/asset_financial_link 5。
2. **N1（32 张）**：business_object（21 复合 + 11 单字段）。
3. **N2（24 张）**：business_document 18 + business_config 6。
4. **N3（28 张）**：core_entity 11 + business_document_line 9 + auxiliary 3 + relationship 2 + fact/link_entity/transactional 3（全部复合）。

每批提交必须同步从 `.business_key_top_only_baseline.json` 删除已收敛文件（stale 校验强制，ratchet 只减不增）。

### 7.5 实施步骤与验收

1. **先做 §8 I3 引擎豁免修复**（C 类前置）：唯一索引推导统一并豁免显式单列唯一索引；验证全仓 `sync_schema --check --against snapshot --tracked-only` **零 diff**（现状 27 处 field bk + 显式单列 unique 组合抽样均未生成 `uidx_*`，仍须全量验证）。
2. 按 MASTER → N1 → N2 → N3 补字段标记（A/B 类先，C 类在 I3 完成后），每批：删对应基线条目 → `masterdata_lint --rule MDL-05,MDL-06,MDL-07` 通过 → `sync_schema --check` 零 diff → 受影响域测试回归。
3. 特殊项按 §7.3 决策后单独提交；最终基线 `files: []`（或删除文件保留空集）。
4. **收口时固化 §8 I11**：MDL-06 增加一致性校验（已有运行期来源时，顶层 `semantics.business_key` 集合必须等于 resolver 某个唯一组集合），并禁止顶层含 `tenant_id`（已落）。
5. 最终验收：MDL-06 零 top-only；sync 快照一致；一致性 lint 全仓绿；影响面测试（单据/行/供应链/考勤/主数据）全绿。

### 7.6 风险与回滚

- 行为变化：resolver 开始返回身份组，`metadata_driven_validator`/`action_executor` 在写入前做租户内唯一预校验；106 张 DB 已有等价唯一约束，正常结果一致（仅 rule_hit_log 需先改声明），需关注测试对重复插入错误码/时机的断言。
- 纯声明 + 小范围索引推导去重，无数据迁移；按批次 commit 可单独回退；ratchet 自动拦截“补标记不删基线”与新增 top-only。

---

## 8. 基础设施与能力通用性漏洞（I1–I12）

> 通用性视角：这些不是单个对象问题，而是“同类 BO 都可能再次踩中”的能力缺口或治理规则分散。按 P0 / P1 / P2 排序。

| ID | 现象 / 证据 | 通用性影响（其他 BO 类型） | 建议能力 / 修法 | 优先级 |
|---|---|---|---|---|
| **I1** | 顶层 `semantics` 形状校验只在 MDL-06 lint；`yaml_loader`/`declaration_schema` 未对顶层 semantics 做白名单/形状校验，非 lint 读取入口仍可静默接受 `business_key: true`/未知键 | 所有 BO 类型：声明错误可绕过闸门被运行期静默忽略（历史 `posting_states` 事故同型） | 形状校验前移到 loader/声明 schema（identity contract 定义唯一真源），lint 复用同一定义，所有入口 fail-closed | P0 |
| **I2** | 字段级 `semantics.business_key` 布尔只能表达“组合键”，无法表达“多个独立唯一键”；`attendance_shift_patterns`(code + anchor_date)、`payroll_result_batches`(code + source_batch_no) 已被 resolver 误当组合键 | 任何同时有两个自然唯一键的 BO 都会出现运行期校验口径错误 | identity contract 显式表达 groups（组合键 / 独立键列表），或规定多键只能走 `alternative_keys`；lint 禁止歧义形态 | P1 |
| **I3** | 唯一索引推导双轨：`index_rule_engine._get_fields_in_composite_unique` 只豁免 `len>1` 的复合唯一索引（显式单列 unique 不豁免 → C 类 21 张补标记会重复生成 `uidx_*`）；`schema_generator` 只对 resolver(alt/conflict) 做 declared_unique 去重；支配消解只存在于 resolver | 任意 BO 新增业务键声明可能产生冗余/冲突唯一索引或 DDL 漂移 | 统一 `UniqueIndexPlanner`：输入“声明唯一索引 + field.unique + resolver groups”，按列集合包含关系去重/支配消解；DDL 生成与 lint 共用一处 | P0 |
| **I4** | 租户执行边界只在调用点：`ds.execute/query` 不强制租户谓词；enrichment_engine 此前裸 SQL 无 tenant 谓词却未被 WP2 静态护栏拦截（对变量/f-string 拼接 SQL 检测不足） | 所有 BO 服务：漏写一次 `tenant_condition` 就跨租户；新服务无兜底 | 租户感知 Datasource/Query 代理：执行前检查租户表 SQL 必须带 tenant 谓词（可自增/可拒绝，fail-closed）；静态扫描升级支持 SQL 变量/AST 数据流 | P0/P1 |
| **I5** | 缓存无统一租户维度：enrichment_engine 已修，但 `permission_cache` 键 `(role_id, resource_type, action)` 无租户维度待核；`query_plan_cache` 租户无关性无强制校验；仓库无共享租户缓存封装 | 任何后续模块自建全局/LRU 缓存都可能重演跨租户泄漏 | 提供统一 `TenantScopedCache`（强制显式 tenant 前缀，缺失即抛错），静态扫描模块级缓存实例并纳入检查 | P1 |
| **I6** | 默认租户 1 双重角色：`document_number_service` 回落 `tenant_id=1` 模板行、`number_sequence_engine` 对 tenant 1 不加 `t1:` 前缀；平台基线 tenant_id=0 仅 doc_flow 使用；其他配置/字典各用 origin/source_package_code/seed | 所有 reference/config BO：模板与真实租户混淆，跨租户回落语义不统一 | 平台模板统一 tenant 0/系统 scope；lint 禁止业务代码硬编码 tenant 1 回落；抽象可复用“platform baseline + tenant override”解析能力（优先级/审计统一） | P1 |
| **I7** | `object_type: view` 视图被 MDL-06 整体跳过（cs_case_view、receipts、line_type、shipment 等），视图行级隔离完全依赖定义 SQL，无任何 lint 校验视图是否过滤/输出 tenant 列 | 所有视图型 BO：底层租户表被无过滤暴露或聚合会绕过所有表级防线 | 视图租户安全 lint：引用租户表的视图必须含 tenant 过滤或输出 tenant 列，系统视图须登记例外；tenancy 分类覆盖视图并纳入 guard | P1 |
| **I8** | 例外/基线治理分散：`MDL06_EXCEPTIONS` 为代码内字典（无 owner/expiry/审批）、top-only 为独立 JSON baseline（无过期/审批）、SQL 豁免另在 `tenant_sql_exemptions.json` | 每个规则族/BO 都可能自建豁免机制，绕过统一审批与过期收敛 | 统一例外/基线注册（复用 `meta/governance/baseline.py` 的 owner/reason/expires_on/approved_by/decision_ref 与 stale 校验），所有规则族/BO 通用 | P1 |
| **I9** | 隔离矩阵测试手工不可复用：`tenant_pair`、`test_tenant_bo_isolation_matrix`、`test_enrichment_engine_tenant`、`test_tenant_numbering_docflow_isolation` 各自搭 SQLite fixture | 每个新 BO 类型/新服务靠手写用例，覆盖不可规模化 | 元数据驱动的隔离矩阵生成器（按表唯一约束、行表父隔离、缓存键、取号、视图）+ 统一 harness，新 BO 默认生成回归 | P2 |
| **I10** | 治理角色双轨：`master_data_profile`（120 主数据）与 `semantics.category`（全域 BO 归类）职责正交，N1–N8 适用矩阵未落地；MDL-05/07 仍绑定 master_data_profile，MDL-06 已通用；非 tenant 表只做形状不做一致性校验 | 跨 BO 类型治理要求靠零散 if/else，新类型需要到处加分支 | 规则拆两层：通用层（identity/tenancy 全对象）+ 适用矩阵层（policy 驱动主数据/交易/单据/配置）；统一收口到 `metadata_gate` 单一入口 | P1/P2 |
| **I11** | 身份漂移无持续防护：L2a 3 处真漂移（device_event/measuring_point/type_definition）靠人工分析发现；MDL-06 目前不校验 top-level 与 resolver 组集合一致 | 任意 BO 修改字段级或顶层声明后可再次漂移而无人知 | 在 §7 收口时固化 MDL-06：已有运行期来源时顶层 `semantics.business_key` 集合必须等于 resolver 某个唯一组（含禁 tenant_id、字段存在/非 virtual；平台表同步校验） | P0 |
| **I12** | 唯一约束冗余/覆盖无 lint：item_barcodes 等同时存在全局单列与门店复合唯一；C 类若不做 I3 会产生重复 `uidx_*`；无“同列集合唯一约束重复/未含 tenant_id 前导”检查 | 任何 BO 的 schema/DDL 可能积累冗余或漏租户前导的唯一约束 | schema 门禁增加唯一约束覆盖检查：重复列集合、tenant 表唯一约束必须含 tenant_id 前导、被更窄/更宽组支配提示 | P1 |

### 8.1 路线图

- **P0（L2b 前置 / 收口必做）**：I1 声明形状校验前移到 loader；I3 统一唯一索引推导；I11 一致性 lint 固化；I4 租户执行边界代理（与安全直接相关，优先于一般功能）。
- **P1（下一批通用能力）**：I2 identity groups 表达、I5 TenantScopedCache、I6 平台模板租户统一、I7 视图租户 lint、I8 例外/基线统一注册、I10 规则分层、I12 唯一约束覆盖 lint。
- **P2（规模化）**：I9 元数据驱动隔离矩阵生成器；I10 适用矩阵 policy 落地（与 `spec-masterdata-business-ssot-2026-12-24.md` BM-6 规范审视对接）。

### 8.2 与既有规格的关系

- 本条不新增运行期第二真源：仍以 `business_key_resolver` 为唯一运行期裁决、顶层声明为声明层；I1/I3/I11 只是把“声明 → 索引 → 校验”收敛为一处定义。
- I4/I5/I6/I7 属租户隔离能力增强，不回退 `spec-tenant-defense-hardening-2026-12-23.md` WP1–WP6；涉及 BO 类型适用矩阵部分与 MDM-Biz BM-6 对齐。
