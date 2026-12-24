# Spec：租户防线通用化到全部 BO 类型 + 身份声明单一事实审视

> 状态：已实施（2026-12-24；§6 L1/L2a/L3a/L3b 已落地；§7 方案 M 已被 §9 方案 S 取代（不执行镜像）；§8 漏洞清单含 I1–I14；§9 为 SSOT 修订方案；§10 为元数据模型驱动的实现方案（v5）；§11 为 W0–W6 执行记录；§12 为平台级 BO 层单一事实收口细化规格（v8，M0–M5 已实施，含单一事实×元数据模型驱动审视 §12.8））
> 变更：v3 §7/§8；v4 §9 SSOT 修订（方案 S + I13/I14）；v5（§10）元数据模型五层驱动的 identity contract 实现方案（descriptor + policy + review + gate + W0–W6 工作包）；v6（§11）W0–W6 执行记录与残留批次；v7（§12）平台级 BO 层（platform/exempt/shared）单一事实缺口与 M0–M4 收口工作包；v8（§12）并入单一事实×元数据模型驱动审视：tenancy 策略/描述符单点、异常元数据注册表、元数据扩展（base_object / predicate）、唯一性规划 M5、防漂移 B1–B6
> 范围：MDL-06 去 `master_data_profile` 门槛（覆盖全部租户表 BO 类型）、顶层 `semantics.business_key` 声明形状 fail-closed、存量声明修复/审计例外、非主数据 BO（单据/行/配置）隔离矩阵测试；遗留治理：平台声明形状、真漂移、top-only ratchet、EnrichmentEngine 租户缓存隔离、取号/doc_flow 双租户矩阵；§12 扩展至平台级 BO 层 tenancy 单入口/策略驱动、非租户 identity 门禁、平台对象身份补齐、双声明清理与唯一性规划统一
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

> **⚠ v4 修订（见 §9）**：经单一事实（SSOT）审视，本节的“方案 M：把顶层键镜像为字段级 `business_key: true`”**不再执行**——它把同一身份键复制到两处声明，属双写，且 C 类需依赖 I3 索引修复。已裁定采用 §9 的**方案 S：canonical 顶层声明直接进入 `business_key_resolver`**，0 schema 镜像、106 条基线直接清零。本节保留为备选记录与数据画像依据。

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
| **I13** | 身份声明读取点分散：6 个非测试模块直接读原始 `semantics['business_key']`（`declarations.py`、`tm_masterdata_lint.py`、`rule_model_audit.py`、`customizing_package.py`、`view_config_service.py`、`audit_api.py`），解析口径各写一套 | 每个消费方都可能对同一键产生不同解释（布尔/列表/空值），新 BO/新工具重复复制解析 | 单一 accessor（`identity_declaration` / meta-model 描述符）返回规范化的 canonical 键组 + shape 校验，所有消费方（lint/audit/package/view/registry/manifest）必须经它读取；grep 门禁禁止 raw `semantics.get('business_key')` | P0 |
| **I14** | 身份语义混用：`import_export.conflict_key` 被 resolver 当第三类身份来源；`field.semantics.business_key` 实质是 canonical 顶层声明的第二份镜像（96 张 top+field 并存，1 张不相等 contract_clause 被 alt 支配消解） | 一个键最多四处声明（top/field/alt/conflict），职责不清；后续任何 BO 改一处就会漂移 | 职责拆分：canonical 顶层 `semantics.business_key` = 唯一业务身份声明；`alternative_keys` = 额外命名键（同源解析）；field 级标志降级 legacy 兼容（仅无 canonical 时兜底）；`conflict_key` 限定导入冲突策略、不再产出身份组（数据证明 conflict-only=0，零损失） | P0 |

### 8.1 路线图

- **P0（L2b 方案 S 前置 / 收口必做）**：I1 声明形状校验前移到 loader；I13 身份声明单一 accessor；I14 身份语义职责拆分（canonical 顶层进 resolver、conflict_key 降级）；I3 唯一索引推导统一（输入改为 canonical 组 + 声明索引 + field.unique）；I4 租户执行边界代理；I11 一致性 lint 固化。
- **P1（下一批通用能力）**：I2 identity groups 表达、I5 TenantScopedCache、I6 平台模板租户统一、I7 视图租户 lint、I8 例外/基线统一注册、I10 规则分层、I12 唯一约束覆盖 lint。
- **P2（规模化）**：I9 元数据驱动隔离矩阵生成器；I10 适用矩阵 policy 落地（与 `spec-masterdata-business-ssot-2026-12-24.md` BM-6 规范审视对接）。

### 8.2 与既有规格的关系

- 本条不新增运行期第二真源：仍以 `business_key_resolver` 为唯一运行期裁决、顶层声明为**唯一业务身份声明**（§9 修订后：resolver 直接消费顶层声明；字段级标志仅 legacy 兼容）；I1/I3/I11/I13/I14 是把“声明 → 解析 → 索引 → 校验”收敛为一处定义。
- I4/I5/I6/I7 属租户隔离能力增强，不回退 `spec-tenant-defense-hardening-2026-12-23.md` WP1–WP6；涉及 BO 类型适用矩阵部分与 MDM-Biz BM-6 对齐。

---

## 9. 单一事实（SSOT）审视与 L2b 方案修订（v4，2026-12-24）

### 9.1 审视原则（四条）

1. **一处声明**：同一身份事实只允许一个权威写入点；其他写法要么是命名键补充（同样进入同源解析），要么降级为只读兼容并登记存量基线。
2. **一处解析**：所有消费方经同一个 accessor / `business_key_resolver`，不允许任何工具或服务自行 `semantics.get('business_key')` 解析。
3. **一处推导**：DDL 唯一索引与运行期唯一性校验都由同一份解析结果推导（`UniqueIndexPlanner`），DB 约束与预校验不各用一套规则。
4. **一处治理**：例外/基线/测试矩阵/平台覆盖统一能力，不回写第二真源。

### 9.2 数据事实（546 张租户非视图表，main `a19fdb9c` 实测）

| 声明组合 | 数量 | 说明 |
|---|---:|---|
| 四者皆无（top/field/alt/conflict） | 267 | 多为行/辅表，无身份声明（符合预期） |
| 仅顶层声明（top-only） | 112 | 106 基线 + 6 个 `MDL06_EXCEPTIONS`；DDL 全兜底 |
| top + field（字段镜像） | 69 | 顶层与字段完全一致 |
| top + field + alt | 10 | 含 contract_clause（top=alt 主键，field 为子集被支配消解） |
| top + field + alt + ck | 1 | — |
| top + field + ck | 16 | — |
| top + ck（无 field） | 10 | — |
| top + alt（无 field） | 1 | — |
| **field-only**（无 top/alt/ck） | 57 | 仅字段级，属 legacy 兼容迁移对象 |
| field + alt | 1 | — |
| **alt-only**（无 top/field/ck） | 1 | `item_xref` |
| **conflict-only** | **0** | 证明 `conflict_key` 从未单独承担身份来源，可安全降级为导入策略 |

top+field 并存的 96 张中：95 张集合相等，1 张为 `contract_clause`（细分：top `[clause_code, version_no]` 与 alt 主键一致，field 仅 `clause_code` ⊂ top，支配消解后一致）。L2a 的 3 处真漂移已修复，本表无其他不一致。

### 9.3 方案对比与裁定

| 方案 | 做法 | 成本/风险 | SSOT 评价 | 裁定 |
|---|---|---|---|---|
| **方案 M**（原 §7） | 106 张表把顶层键镜像成 `field.semantics.business_key: true`（A 66 复合 + B 19 单字段 + C 21 显式单列唯一索引需先修 I3） | 106 文件改动 + C 类依赖 I3 + 字段布尔无法表达独立键（I2）；新增 1 个一致性 lint 保双写 | **双写**：同一事实两处声明，靠 lint 追一致性；长期维护成本高 | 备选，**不执行** |
| **方案 S（采用）** | `business_key_resolver` 增加 canonical 来源：顶层 `semantics.business_key` 直接产出身份组；`field` 级仅在无 canonical 时兜底；`conflict_key` 退出身份裁决（只作导入策略）；loader 前置形状校验（I1）+ accessor 收敛（I13）+ 一致性 lint（I11） | 1 个解析模块 + loader + accessor + lint；**0 张 schema 镜像、0 DDL 改动**；106 top-only 自动成为运行期身份，基线清零 | **单一声明 + 单一解析**：顶层是唯一业务身份声明，其余降级/退出；歧义由支配消解 + 一致性 lint 兜底 | **采用** |

方案 S 解析规则细化（写死在 `business_key_resolver` 文档与测试）：
1. 组来源：`alternative_keys`（命名/查询键，`primary` 优先）+ canonical 顶层 `semantics.business_key`；`field.semantics.business_key` 仅当**该对象无 canonical 顶层声明**时作为 legacy 来源纳入；`import_export.conflict_key` 不进入身份组（改为 `import_conflict_key()` 显式 API 供导入服务消费）。
2. 支配消解不变：若组 A ⊂ 组 B（真子集），丢弃 A；`contract_clause`（field 子集被 alt/top 支配）仍得到组合键。
3. 组排序：resolver 主键 = `alternative_keys` 中 `primary` 组 > canonical 顶层组 > legacy 字段组；唯一性预校验/反查消费全部唯一组。
4. 顶层键顺序保持声明顺序（不随 YAML 字段顺序变化）；字段存在/非 virtual/禁 `tenant_id` 由 loader（I1）与 MDL-06 双重校验。

### 9.4 唯一真源矩阵（v4 目标态）

| 主题 | 唯一真源 | 派生/只读 | 禁止 | 校验点 |
|---|---|---|---|---|
| 业务身份键声明 | 顶层 `semantics.business_key`（单/复合键列表，canonical） | registry manifest / 审阅报告 | 新表再写 field 级镜像、把 `tenant_id` 写进键、布尔形状 | loader(I1) + MDL-06 + I11 一致性 lint |
| 额外命名键 | `alternative_keys`（同一解析器处理） | — | 与 canonical 冲突的独立语义 | `lint_metamodel.lint_business_keys` + resolver |
| 导入冲突策略 | `import_export.conflict_key` | 导入服务 | 被 resolver 当身份来源 | resolver 单测 + 导入测试 |
| 字段级 `business_key` | **legacy**（仅无 canonical 对象的兜底） | — | 新增/修改对象写入（存量 153 张：57 field-only + 96 镜像） | 新 legacy baseline（只减不增）+ 一致性 lint |
| 身份解析 | `business_key_resolver` | 唯一性校验/反查/索引规划 | 任何模块自解析或直读 `semantics`（I13） | grep 门禁 + 单测 |
| 唯一索引推导 | `UniqueIndexPlanner`（I3，输入 canonical/alt resolver 组 + 声明唯一索引 + field.unique） | `generated_schema.sql` / PG 快照 | rule_engine 与 resolver 各推导一套 | `sync_schema --check` + 唯一约束覆盖 lint(I12) |
| 租户谓词/上下文 | `tenant_sql_guard` + 租户感知 Datasource 代理（I4） | — | 服务层直连 ds 裸 SQL | WP2 静态护栏（升级 AST）+ 运行时代理 |
| 例外/基线 | 统一注册中心（I8） | 各规则只读引用 | 代码内字典/散落 JSON 新增 | `meta/governance/baseline.py` 校验（owner/expiry/审批/stale） |
| 平台模板+租户覆盖 | 统一解析能力（I6，tenant 0 模板） | 各域配置 | 业务代码硬编码 tenant 1 回落 | lint + 双租户矩阵测试 |
| 隔离测试矩阵 | 元数据驱动生成器（I9） | 手写补充用例 | 各域各自 SQLite fixture | 测试门禁 |

### 9.5 修订后的 L2b 工作包（方案 S）

| 工作包 | 内容 | 验收 |
|---|---|---|
| **W1（I1）** | `yaml_loader`/`declaration_schema` 前置 canonical `business_key` 形状校验：非空 `list[str]`、字段存在、非 virtual、禁 `tenant_id`；平台/租户/共享表同一规则 fail-closed；错误直接阻断加载 | 布尔/缺失字段/virtual/tenant_id 四类反例单测；全仓 schema 加载通过 |
| **W2（I14）** | `business_key_resolver` 增加 canonical 来源与优先级/支配规则；`conflict_key` 退出身份组并提供 `import_conflict_key` API；field 级仅在无 canonical 时兜底；更新 resolver 文档/单测 | resolver 单测：canonical 组、alt+canonical 支配、legacy 兜底、conflict-only=0；受影响模块（validator/action_executor/import）回归 |
| **W3（I13）** | 新增单一 accessor（如 `meta/core/identity_declaration.py`：`canonical_business_key(meta_object)` / `declared_identity_groups`），6 个 raw reader（declarations、tm_masterdata_lint、rule_model_audit、customizing_package、view_config_service、audit_api）全部改走 accessor；grep 门禁禁止 raw `semantics.get('business_key')` | 6 个消费方单测/快照一致；grep 门禁零 raw 读 |
| **W4（I11 + 基线切换）** | MDL-06 固化一致性 lint：有运行期身份的表，canonical 顶层集合必须等于 resolver 某个唯一组；删除 `.business_key_top_only_baseline.json`（top-only 概念消失）；新增 legacy baseline（57 field-only + 96 镜像，或并入 I8 统一注册中心），只减不增；按域把 field-only 57 迁移到 canonical/alt | MDL-06 绿；legacy 基线 ≤153 且只减；后续提交新增“镜像”被拦 |
| **W5（特例与残留）** | `rule_hit_log` 顶层改 `[trace_key, rule_id, rule_version]`（对齐 DDL 复合唯一）；`item_barcodes` 记录“全局 barcode 唯一 + 门店复合附加唯一”口径；`attendance_shift_patterns`/`payroll_result_batches` 独立键按 I2 处理（identity groups 或拆 `alternative_keys`）；`item_xref` 保留 alt-only；1:1 扩展表（asset/production/warehouse_task 的 `task_id`）及 store_profiles/location_fulfillment_profile/task_kind_profile 由域确认后接受 canonical 口径 | 特例清单逐条有结论/测试；无 schema 语义漂移 |

### 9.6 风险、兼容与验收

- **行为变化**：canonical 顶层进入 resolver 后，112 张 top-only（含 6 个 `MDL06_EXCEPTIONS`）在写入前获得租户内唯一预校验；106 张有等价 DB 唯一约束，结果一致；6 个例外表的行为需逐个验证（`cash_drawer_sessions` 仅 `(shift_id, opened_at)` 重复才拦、`store_shift_declarations` 同键、4 张主数据例外与既有服务校验一致，不产生误拒）。
- **不破坏契约**：顶层已有 DDL 约束（MDL-06 保证 219/219 中除例外外全兜底）；方案 S 不改 schema/DDL，`sync_schema --check` 必须零 diff；`contract_clause` 支配消解结果不变。
- **测试回归范围**：`business_key_resolver` 单测、`metadata_driven_validator`/`action_executor`/`import_export` 相关用例、6 个例外对象服务测试、transport/contract/retail/org/HR 域（top-only 集中区）抽样与全量受影响文件。
- **回滚**：W1–W4 拆独立 commit；若 canonical 解析导致行为回归，可 revert W2 恢复三来源兼容，不影响 W1 形状校验与 W3 accessor。
- **收口判定**：`.business_key_top_only_baseline.json` 不存在；MDL-06 通过且一致性 lint 全仓绿；legacy baseline 只减不增；`sync_schema --check` 一致；I13 grep 门禁零 raw 读取。

### 9.7 与 §7/§8 的关系（文档自身 SSOT）

- §7 方案 M 保留为“已评估未采用”历史记录，不再实施；所有实施项以 §9 + §8 的 I1/I3/I4/I11/I13/I14 为准。
- I3 `UniqueIndexPlanner` 的 resolver 输入按 §9 规则改为 canonical/alt 组（不再含 conflict_key、不再以 field 级为唯一来源）。
- I11 的一致性 lint 判定按 §9.6 改为“canonical 顶层集合 == resolver 某个唯一组（含 alt 支配后的组）”。

---

## 10. 元数据模型驱动的实现方案（v5，identity contract 五层）

> 沿用 MDM-Biz BM-7 的五层驱动契约（声明 / 策略 / 投影 / 审视 / 执行），把 §9 方案 S 从“零散改几个模块”收敛为“一处描述符 + 一处策略 + 一处评估/审视 + 一处执行”。目标：新增规则/BO 类型改 policy/描述符即可，不在 lint/resolver/report 各写一套解析。

### 10.1 模块布局与职责（唯一写点）

| 层 | 文件 | 职责（唯一写点） | 禁止 |
|---|---|---|---|
| **声明模型** | `meta/core/identity_meta_model.py`（描述符） | 路径键常量（canonical / legacy_field / alt / conflict / tenancy）、字段约束（非空 `list[str]`、字段存在、非 virtual、禁 `tenant_id`）、`EVIDENCE_TOKENS` 注册表、`token → 评估器`绑定、`SUPPORTED_POLICY_VERSIONS`、消费方清单 `CONSUMERS` | 描述符不做 I/O、不读 YAML、不出现对象 id 或按 token 名写分支；版本常量以 policy 为唯一真源，描述符只做支持范围校验 |
| **策略模型** | `meta/config/identity_policy.yaml`（version: 1） | resolver 来源顺序/排除/legacy 兜底条件/支配规则；tenancy 要求（tenant 需 DDL 唯一、platform/shared/exempt 仅形状）；legacy 基线文件路径与必需元数据；review 适用性（按 category/profile）与状态枚举；gate token 严重级 | 策略只引用 token 名与路径，不写对象 id、不写规则分支代码 |
| **访问/校验单点** | `meta/core/identity_contract.py` | 唯一 accessor（`canonical_business_key(data)`、`declared_identity_groups(data)`）、唯一 validator（loader/lint 共用，返回 Issue 列表 + 错误类）、legacy baseline 载入与 stale 校验、各 token 评估函数 | 不实现业务规则之外的解析；不直接调用工具层；不复制 YAML 路径字面量（从描述符取） |
| **投影模型** | `python -m meta.tools.identity_contract --review --json` | 派生报告（默认 stdout，不提交持久 JSON；可 `--out` 临时产物）：每对象 declarations / resolver_groups / checks / status / evidence；汇总按 domain/category、legacy 剩余、一致性计数 | 投影不手改、不反向作为输入；不落第二真源文件 |
| **审视模型** | 同上 `--review`（`--gate` 复用同结果） | 每对象 `pass/gap/waived/not_applicable` + 证据 token + 关联规则；BM-6 主数据规范审视（N2/N3）直接引用 `identity.*` token，不重复解析 | 审视不读 schema 原始 dict（必须走 loader/accessor） |
| **执行模型** | loader + resolver + `masterdata_lint` + `metadata_gate` | `yaml_loader` 调 validator fail-closed；`business_key_resolver` 按 policy 组装来源；MDL-06/I11 调 accessor+validator；`metadata_gate` 新增 `GateStep('identity_contract', -m meta.tools.identity_contract --gate)`；grep 门禁（测试）禁止 raw 读 `semantics.business_key` | 各工具不得自带解析；新增消费方必须登记 `CONSUMERS` |

### 10.2 描述符与策略契约（示意）

```yaml
# meta/config/identity_policy.yaml
version: 1
declaration:
  canonical_path: semantics.business_key          # 键名由描述符声明，policy 引用
  shape: non_empty_list_str
  require_existing_fields: true
  forbid_virtual_fields: true
  forbidden_columns: [tenant_id]
resolver:
  source_order: [alternative_keys, canonical_business_key]
  legacy_field_fallback: only_without_canonical
  excluded_sources: [import_export.conflict_key]  # 仅导入策略，api: import_conflict_key()
  domination: subset_drops
  group_priority: [alternative_primary, canonical_business_key, legacy_field]
tenancy:
  tenant: {shape: required, ddl_unique: required}
  platform: {shape: required, ddl_unique: not_applicable}
  shared: {shape: required, ddl_unique: not_applicable}
  exempt: {shape: required, ddl_unique: not_applicable}
legacy_baselines:
  file: meta/schemas/.identity_legacy_baseline.json
  sections: [field_only, legacy_mirror]
  required_meta: [owner, approved_by, decision_ref, expires_on]
review:
  applicability:
    required:
      has_master_data_profile: true
      categories: [core_entity, business_object, business_document, configuration, business_config]
    not_required_categories: [business_document_line, auxiliary]
  statuses: [pass, gap, waived, not_applicable]
gate:
  error_tokens: [identity.canonical_shape, identity.consistency, identity.conflict_only]
  warn_tokens: [identity.field_legacy, identity.legacy_mirror]
```

描述符 `identity_meta_model.py` 约定：
- `PATHS`：`canonical` / `legacy_field` / `alternative_keys` / `conflict_key` / `tenancy`（测试 A1 断言全部落在 `declaration_schema.KNOWN_KEYS ∪ CONSUMERS` 或已登记字段作用域键）。
- `EVIDENCE_TOKENS`：`identity.canonical_shape`、`identity.canonical_declared`、`identity.alt_keys`、`identity.field_legacy`、`identity.conflict_excluded`、`identity.resolver_groups`、`identity.consistency`、`identity.ddl_backing`、`identity.legacy_mirror`、`identity.tenancy`。
- `TOKEN_EVALUATORS`：token → `identity_contract` 内纯函数；审视/门禁只按 policy 选取并调用，**不出现 `if norm_id/n ==` 或对象 id 分支**。
- `CONSUMERS`：`yaml_loader`、`business_key_resolver`、`declarations(MDL-06)`、`tm_masterdata_lint`、`rule_model_audit`、`customizing_package`、`view_config_service`、`audit_api`、`identity_contract`（工具）。
- 防漂移测试（复刻 BM-7 S1–S5 教训）：A1 路径键存在性；A2 policy 中 token 全部在注册表、无未绑定 token；A3 描述符无 YAML/I/O/对象 id/按 token 分支；A4 工具不直接读 YAML 原文（通过 loader/accessor）；A5 版本唯一真源（policy `version` vs `SUPPORTED_POLICY_VERSIONS`，未知版本 fail-closed）。

### 10.3 数据流（执行序）

```text
schema YAML ──loader(I1 形状校验/validator)──> MetaObject
     │                                             │
     └─ identity_policy.yaml ──> identity_contract ─┴──> accessor(canonical/legacy groups)
                                     │                     ├─ resolver(W2) ──> 唯一性预校验/反查/索引规划(I3)
                                     │                     ├─ MDL-06/I11(W4) ──> 门禁
                                     │                     ├─ 6 个消费方(W3) ──> audit/package/view/tm
                                     │                     └─ 审视 --review(W6) ──> status+evidence ──> BM-6
                                     └─ legacy baseline（owner/expiry/stale 校验）
metadata_gate: schema_lint / MDL-05,06,07 / identity_contract --gate / sync_schema snapshot / migration_policy
```

### 10.4 工作包 W0–W6（替代原 W1–W5 排列，映射保留）

| 包 | 内容 | 产出 / 验收 |
|---|---|---|
| **W0** | 建描述符 + policy + `identity_contract` 访问器/评估器骨架 + `--review` 只读工具（先不改任何行为）；登记 `metadata_gate` 步骤（默认 warn 或单独 step 先观测）；加 A1–A5 防漂移测试 | 对当前 main 输出基线审视报告（546 租户表：canonical 219 / top-only 112 / field-only 57 / alt-only 1 / conflict-only 0）；w0 不改运行期行为；A1–A5 绿 |
| **W1（I1）** | `yaml_loader` 接入 validator（canonical 形状 fail-closed：4 类非法 × 全 tenancy） | 非法样例单测（bool/缺失字段/virtual/tenant_id）阻断加载；全仓 schema 加载通过；错误文案走 `declaration_schema` 体系 |
| **W2（I13）** | 6 个 raw reader 改走 accessor（`declarations`/`tm_masterdata_lint`/`rule_model_audit`/`customizing_package`/`view_config_service`/`audit_api`）；加 grep 门禁测试（allowlist 仅 `identity_meta_model.py`/`identity_contract.py`/测试） | 6 模块单测/快照一致；grep 扫描零 raw `semantics.get('business_key')` |
| **W3（I14）** | `business_key_resolver` 按 policy 组装来源：alt + canonical；legacy field 仅无 canonical 时兜底；`conflict_key` 退出身份组并提供 `import_conflict_key`；支配/优先级按 policy | resolver 单测（canonical 组、alt 支配、legacy 兜底、conflict 排除）；review 显示 canonical 覆盖 219、冲突仅导入；6 例外表逐一行为验证 |
| **W4（I11 + 门禁）** | MDL-06/I11 用 `identity_contract` 校验一致性（canonical 集合 ∈ resolver 唯一组；legacy 镜像仅登记）；删除 `.business_key_top_only_baseline.json`；新增 `.identity_legacy_baseline.json`（`field_only` 57 + `legacy_mirror` 96，带 owner/approved_by/decision_ref/expires_on，复用 baseline 校验语义，只减不增）；`identity_contract --gate` 进入 `metadata_gate` | MDL-06/MDL-07 通过；top-only 基线文件已删；新增 degraded/非法声明被拦；`metadata_gate --steps identity_contract` 通过 |
| **W5（特例）** | `rule_hit_log` 顶层改 `[trace_key, rule_id, rule_version]`；`item_barcodes` 口径记录；`attendance_shift_patterns`/`payroll_result_batches` 按 I2（identity groups 或拆 `alternative_keys`）处理；`item_xref` alt-only 保留；1:1 `task_id` 扩展表与 store_profiles/location_fulfillment_profile/task_kind_profile 域确认 | 特例逐条结论 + 测试；review 中 waived/gap 清零或登记 waiver |
| **W6（收敛与审视）** | 按域迁移 field-only 57 → canonical/alt（分批删 legacy baseline 条目）；`--review` 输出接入 BM-6 主数据规范审视证据（N2/N3），并输出 legacy 收敛看板 | legacy baseline 只减；review gate 绿；BM-6 可引用 `identity.*` tokens 无需重复解析 |

### 10.5 测试与门禁清单

- 防漂移：A1–A5（见 §10.2）；新增消费方未登记 `CONSUMERS` 即失败。
- 声明校验：canonical 4 类非法 × tenant/platform/shared/exempt 反例 + 合法样例；loader 错误类与 MDL-06 同源。
- 解析：canonical/alt/legacy/conflict 组合矩阵；支配消解（子集丢弃）；`import_conflict_key` 不再出现在身份组。
- 消费方：6 模块快照级测试（audit/package/view/tm 输出结构不变）；grep 门禁测试。
- 审视：小型 fixture（4–5 对象）golden JSON 断言状态/证据 token；真实仓库汇总计数断言（546/219/57/1/0 等，随迁移更新为 ratchet）。
- 门禁：`python -m meta.tools.metadata_gate --steps identity_contract`、`masterdata_lint --rule MDL-05,MDL-06,MDL-07`、`sync_schema --check --against snapshot --tracked-only`。
- 回归：resolver/validator/action_executor/import_export 相关用例 + 6 个 `MDL06_EXCEPTIONS` 对象服务测试 + top-only 集中域（transport/contract/retail/org/HCM）。

### 10.6 兼容、风险与回滚

- **W0–W2 行为不变**（W1 仅拒绝现仓库已不存在的非法声明；若测试夹具构造非法 schema 需同步修正或明确测试专用构造器），可单独合入。
- **W3 为最大行为变化**：112 张 top-only（含 6 例外）新增运行期唯一预校验；与 DDL/服务校验一致性见 §9.6；如出现误拒，可按 commit revert W3，W0–W2 保留。
- **W4 基线切换**：删除 top-only 基线、新建 legacy 基线（带元数据/stale）；任何“新增镜像/新增 field-only”被 ratchet 拦截；gate 先以 warn 观测一轮再切 error（policy `gate.error_tokens` 控制，不写代码）。
- **不落第二真源**：review 默认不产出持久文件；如用户显式 `--out` 则视为临时证据，不纳入仓库提交。
- **与 BM-7 关系**：本 identity 描述符是通用身份层；`masterdata_meta_model`（BM-7）应引用本描述符的路径/证据 token 与 accessor，不得复制一份路径解析；若 BM-7 先落地，本模块作为子描述符登记到同一注册表。

---

## 11. 执行记录（identity contract W0–W6，2026-12-24）

> 状态：**W0–W5 已实现并验证；W6 已完成审视投影/BM-6 证据接线与 legacy 收敛看板；57 张 field-only 按域迁移仍为后续批次**（本批 0 schema 批量改写、0 DB 迁移、0 DDL 变更）。

| 包 | 落地内容 | 验证 |
|---|---|---|
| **W0** | 新增 `meta/core/identity_meta_model.py`（路径键/10 个证据 token/`SUPPORTED_POLICY_VERSIONS`/`CONSUMERS`/token 评估器注册，无 I/O 无按 token 分支）；`meta/config/identity_policy.yaml`（version 1）；`meta/core/identity_contract.py`（accessor/validator/组编译/baseline/评估器）；`meta/tools/identity_contract.py`（`--review --json`、`--gate`、`--out` 临时证据）；`metadata_gate` 新增 `identity_contract` 步骤；A1–A5 防漂移 + fixture golden + 真实仓库计数断言 | `python -m meta.tools.identity_contract --review`：546 租户非视图表 = canonical 219 / top-only 112 / legacy_mirror 96 / field-only 57 / alt-only 1 / conflict-only 0 / none 267；一致性 gap 0；`--gate` OK；A1–A5 绿 |
| **W1（I1）** | `yaml_loader.load_yaml_file` 在 includes/aspects 展开后调用共享 validator，canonical 4 类非法（bool/缺字段/virtual/tenant_id）× 全 tenancy 抛 `IdentityDeclarationError`（复用 `DeclarationError` 体系） | `test_identity_contract.py::test_w1_loader_*`（16 非法 + 1 合法）绿；全仓 schema 加载通过 |
| **W2（I13）** | `declarations.py`（MDL-06）、`tm_masterdata_lint.py`（TM-1/MDM-9）、`rule_model_audit.py`、`customizing_package.py`、`view_config_service.py` 全部改走 accessor；字段级 legacy 标志读点（`metadata_driven_validator`/`index_rule_engine`）改走 `field_is_business_key`；grep 门禁扫描 `meta/**/*.py`（排除 tests）零 raw `semantics.get('business_key')`/`semantics['business_key']`/`doc.get('semantics')...business_key`（仅 `identity_contract.py` 豁免） | 上述模块单测/契约测试全绿；`test_w2_no_raw_schema_business_key_readers_outside_contract` 绿。注：`audit_api.py` 仅写审计日志 `log['business_key']`，不读取 schema 声明，无需改动 |
| **W3（I14）** | `business_key_resolver` 改为消费 `identity_contract` 组编译：来源 = alternative_keys + canonical；字段级 business_key 仅无 canonical 时 legacy 兜底；`import_export.conflict_key` 退出身份组并新增 `import_conflict_key()`；支配/优先级由 policy 驱动。`resolve_index_keys` 保留历史兼容口径（alt + field + conflict）作为 I3 前的 DDL 快照零 diff shim，并明确标注运行期不得使用 | resolver 单测 30 passed；`metadata_driven_validator` 50 passed；`action_executor_validation_integration` 8 passed；`master_data` 16 passed；`business_key_service` 7 passed；6 张 `MDL06_EXCEPTIONS` 对象均有解析后的 canonical 唯一组 |
| **W4（I11+门禁）** | MDL-06 改用 `identity_contract` validator/DDL 帮助函数；删除 `meta/schemas/.business_key_top_only_baseline.json`；新增 `meta/schemas/.identity_legacy_baseline.json`（owner/approved_by/decision_ref/expires_on=2027-06-30；`field_only` 57 条 + `legacy_mirror` 96 条，只减不增，新增/失效条目均报错，过期/缺元数据阻断）；一致性检查（canonical ∈ resolver 唯一组、conflict-only 拒绝）写入 MDL-06 与 `--gate` | `masterdata_lint --rule MDL-05,MDL-06,MDL-07` OK；`metadata_gate --steps identity_contract` OK；`sync_schema --check --against snapshot --tracked-only` OK（LINT-1–10 全绿，零 DDL diff）；`test_tenant_declarations_wp4.py` 11 passed（含 legacy ratchet 改写用例） |
| **W5（特例）** | `rule_hit_log.yaml` 顶层 `business_key` 改为 `[trace_key, rule_id, rule_version]`（与 `uidx_rule_hit_trace` exact 对齐，review `ddl_backing=exact`）；`item_barcodes` 口径：`barcode` 为业务键，租户内唯一约束 exact 支撑，跨租户同条码按租户作用域隔离（不改 DDL）；`attendance_shift_patterns`/`payroll_result_batches` 在 `identity_policy.yaml` 登记 `identity.field_legacy` waiver（I2 后续拆 `alternative_keys`），review 显示 `waived`；`item_xref` 保留 alt-only（`alternative_key: item_id, partner_type, partner_id`，一致性 pass）；`store_profiles`/`location_fulfillment_profile`/`task_kind_profile` 等 1:1 `task_id`/profile 扩展表确认 canonical 口径（如 `store_profile:[location_id]`、`task_kind_profile:[kind]`，DDL exact，纳入运行期唯一预校验） | review waived=2；rule_hit_log ddl exact；`item_barcode` ddl exact；一致性 gap 0 |
| **W6（审视/收敛）** | `--review` 输出 `bm6` 块：`tokens`（identity.* 全量）、`N2_identity_coverage`（对象数/canonical 覆盖/一致性 pass-gap）、`N3_legacy_convergence`（field_only/legacy_mirror 剩余与基线条数、ratchet 问题数），并保留 `summary.legacy` 收敛看板与 `by_category`/`by_domain` 汇总；BM-6 可直接引用 `identity.*` token。**收敛落地**：field-only 57 → canonical/alt、legacy_mirror 96 + 非租户/视图/共享镜像清零、I3 `UniqueIndexPlanner` 替换 legacy shim、消费方改走 `business_key_field_ids` / `MetaObject.is_business_key_field` | review `canonical_declared=277 / top_only=235 / alt_only=2 / field_only=0 / legacy_mirror=0 / conflict_only=0 / consistency_gap=0 / waived=0`；gate OK；MDL-05/06/07 OK；SQLite + PG 快照 oracle 与 `sync_schema --check` 一致；`test_identity_contract` / `test_tenant_declarations_wp4` / resolver / validator / import-export / master_data 等定向回归通过（存量 2 条非本批失败除外） |

### 11.1 残留与后续批次

**[W6 2026-12-24 收敛完成]**

- **field-only 57 全部收敛**：55 张迁为 canonical 顶层声明（含 3 张多字段表按声明顺序整体声明）；`attendance_shift_patterns` → `canonical=[group_id, code]` + `alternative_keys.anchor_date_key(unique)`；`payroll_result_batches` → `canonical=[code]` + `alternative_keys.source_batch_key(source_system, source_batch_no, unique)`；`attendance_shift_swaps` 的 `work_date` 仅为过滤/审计标记（非业务身份），移除标记后声明 `alternative_keys.work_date_filter(unique:false)`，不产生唯一约束/DDL。原 2 条 `identity.field_legacy` waiver 已移除，policy `waivers: []`。
- **legacy_mirror 96 + 非租户/视图/共享镜像清零**：183 个 schema 文档 + `shared_properties.yaml` / `aspects.yaml` / `_template.yaml` / `examples/` 的字段级 `business_key: true` 镜像全部移除；`user` 补 `canonical=[username]`（消除 conflict-only，`conflict_key` 仅作导入策略）、`party` 补 `canonical=[code]`、`permission_set` 补 `canonical=[code]`、`relationship` 由 `business_key: false` 改为 `canonical=[version_id, code]`、`menu`/`test_objects` 补各自 canonical（`menu_code`/`code`）；4 张租户视图仅去标记不加 canonical。**virtual 上下文字段** `product_code`/`version_code`（跨环境导入导出上下文，非对象身份）保留字段级语义标记，按契约口径不计入 legacy。`.identity_legacy_baseline.json` 的 `field_only` / `legacy_mirror` 已清空（元数据保留）。
- **I3 `UniqueIndexPlanner` 落地**：`business_key_resolver.resolve_index_keys` 改为与运行期身份同源（`alternative_keys` + `canonical`，legacy 仅无 canonical 兜底；`conflict_key` 退出身份组）；`schema_generator` 对 canonical/legacy 兜底组复现原规则引擎抑制口径（显式唯一索引包含、`field.unique`、复合唯一覆盖、等价冗余字段），替代键仅 exact 跳过；MDL-06 的 6 张服务层唯一性例外表（`cash_drawer_sessions` / `store_shift_declarations` / `delivery_restrictions` / `inventory_policies` / `promotion_rules` / `transport_lanes`）不建 DB 唯一索引，由服务层校验；`resolve_primary_key` 显式 primary 替代键 > canonical 主键组 > 首个唯一组，保证多键对象展示/反查主键为 canonical。
- **消费方迁移（单一 accessor）**：新增 `identity_contract.business_key_field_ids` / `identity_field_ids`（alt + canonical + legacy 兜底，用于 display_name 等按身份组集合判断）与 `MetaObject.is_business_key_field`；`MetaObject.get_business_key_fields`、`metadata_driven_validator`、`index_rule_engine`（display_name 抑制按身份字段集合）、`view_config_service`、`business_key_service`、`condition_permission_service`、`action_executor`、`agent_api` / `export_import_api` / `meta_utility_routes_api` 与 import_export 各 mixin 全部改走该 accessor；展示键/导入导出列序/必填校验行为与原口径一致。
- **迁移后审视计数（`--review`）**：`tenant_non_view_tables=546 / canonical_declared=277 / top_only=235 / alt_only=2（item_xref + attendance_shift_swaps）/ conflict_only=0 / field_only=0 / legacy_mirror=0 / no_declaration=267`；`consistency_gap=0`；`statuses: pass=595, not_applicable=29, waived=0`；组合分布 `none=267, canonical=235, canonical+ck=27, canonical+alt=14, alt=2, canonical+alt+ck=1`。
- **DDL 零语义变化与快照说明**：SQLite / PostgreSQL 全量生成与快照逐行比对仅 1 处**索引发射顺序**差异（`attendance_shift_patterns` 的 `uidx_attendance_shift_patterns_anchor_date` 由原规则引擎高优先级位置移到规划器条目位置，列集/名称/唯一性不变）；已用 `sync_schema --generate` 重生成 `generated_schema.sql` 与 `generated_schema_pg.sql`（仅该行位移 + 时间戳头），`sync_schema --check --against snapshot --tracked-only`（含 PG 快照校验）均通过。无表/列/索引增删。
- **superset 声明 17 表（canonical 列集严格小于 DDL 唯一列集，MDL-06 判定 pass，留待域对齐）**：`attendance_group_members`、`attendance_schedules`、`batches`、`employees`、`engineering_change_lines`、`expense_card_transactions`、`expense_compliance_findings`、`expense_policy_rules`、`fulfillment_order_lines`、`handling_units`、`person_change_request_lines`、`sales_quotation_lines`、`serial_numbers`、`social_insurance_cities`、`tax_rates`、`work_areas`、`work_definitions`。
- **残留（R0 后）**：267 张 `no_declaration` 表保持未声明；`item_xref` 保持 alt-only；6 张原 MDL-06 服务层例外表已由 §12.7 R0 收敛（`identity_binding`，`identity_exceptions.yaml`/`MDL06_EXCEPTIONS` 归零）；原 4 条基线失败已全部修复（delivery MDM-10 与 v560 `store_profiles` DDL 漂移 → `50b361d1`；`plant_location_id` status filter 与 `test_schema_generator` relations 用例 → `6af495a8`）。
- **平台层（platform/exempt/shared）单一事实缺口与收口工作包**：见 §12（v8 细化规格，含单一事实 × 元数据模型驱动审视 §12.8）。

---

## 12. 平台级 BO 层单一事实收口（v8，2026-12-24）

> 状态：**已实施**（M0–M5 与 R0 残留清零均已合入 main，见 §12.7；起点为基于 main `a44093aa` 的只读审计；仅 M0 触及 `stock_segment_stocking_policies` 单表 DDL）。
> 定位：§11 的 W0–W6 只覆盖 **546 张租户非视图表**；§12 把同一套 identity contract 原则扩展到平台级 BO 层：60 份非租户文档 = platform 28（25 非视图 + 3 视图别名）+ exempt 29 + shared 1 + 2 份 `persistent:false` 元配置；非视图持久对象共 55 张（生成表清单 56 项，因 `data_permission_rules` 仅由视图文档声明）。
> v8 修订（单一事实 × 元数据模型驱动审视，详见 §12.8）：所有规则必须落为「元数据声明 + 策略 + 单一解释器」，不在代码/工具各写一套；v7 中「策略内嵌对象级 superset 例外」「新增 `object_kind` 字段」「superset 以永久例外固化」三处按 §12.8 修订（改为异常元数据注册表、由 `persistent`/`is_view` 派生对象种类、优先 canonical 对齐 DDL 作用域）。

### 12.1 范围与事实画像（main `a44093aa` 实测）

**对象盘点**

| 类别 | 数量 | 说明 |
|---|---:|---|
| `tenancy: platform` | 28 份文档（25 非视图 + 3 视图别名）；生成表清单 26 项 | 平台元数据/权限/枚举/测试对象；视图别名：`permission_resource`（映射 `permissions`）、`permission_resource_inheritance`（映射 `data_permission_rules`）、`permission_set_dimension_scopes`（映射 `permission_set_dimension_scopes`，基对象 `permission_set_dimension_scope`） |
| `tenancy: exempt` | 29 项（非视图） | `attribute_*`、`agent_*`、`governance_*`、`seed_*`、`package_*` 等；含 `item_attribute_value`（无 canonical，两条 partial unique index） |
| `tenancy: shared` | 1 项 | `stock_segment_stocking_policy`（`stock_segment_stocking_policies`） |
| `persistent: false` 且无 `table_name` | 2 项 | `hierarchies`、`dimension_object_mapping`（元配置文档，非持久表） |
| 非视图持久对象但**完全没有 canonical/alt 声明** | 9 项 | `menu_permission`、`permission`、`permission_bundle`、`permission_rule`、`permission_set_data_permission`、`permission_set_dimension_scope`、`permission_set_permission`、`test_table`（platform 8）+ `item_attribute_value`（exempt 1）；另有 3 个平台视图别名（`permission_resource`、`permission_resource_inheritance`、`permission_set_dimension_scopes`）同样无 canonical |

**已健康面（不动）**

- `tenant_tables_generated.py` 四类集合互斥，与 schema 声明分类一致；`tools/gen_tenant_tables.py --check` 通过。
- 平台层字段级 `business_key` 镜像已在 W6 清零；已有 canonical 声明形状校验通过。
- 非租户带 canonical 的对象，其唯一性当前均有 DDL 唯一索引/inline UNIQUE 覆盖（未发现完全无索引背书的裸声明）。
- 重复 `table_name` 仅为视图别名（`permission_resource`、`permission_set_dimension_scopes`）与 4 个 delivery 写锚，属设计内复用。

### 12.2 缺口清单（编号与交付包映射）

| 编号 | 优先级 | 事实（证据） | 影响 | 交付包 |
|---|---|---|---|---|
| **P-01** | P0 | `stock_segment_stocking_policy.yaml` 声明 `tenancy: shared`“无租户维度”；`tenancy.py` 把 shared 折叠为 platform 且 `is_tenant_scoped=False`；但 `schema_generator.resolve_tenancy` 只认 tenant/platform/exempt，shared 走 category 兜底 → 返回 tenant | DDL 生成 `tenant_id` + `uq(tenant_id, stocking_type, stock_segment_type)`，与运行期“不按租户过滤”矛盾；同一 tenancy 值在 6 处实现（tenancy.py / schema_generator / identity_contract / declarations / gen_tenant_tables / metadata_model_lint）语义不一致 | **M0** |
| **P-02** | P1 | identity review/MDL-06 仅覆盖 tenant；非租户 `identity.ddl_backing` 一律 `not_applicable`（`identity_policy.yaml` 的 `tenancy.platform/shared/exempt.ddl_unique: not_applicable` 把盲区写进了策略）；review 适用性靠 `master_data_profile`/category，平台元对象天然被排除 | 平台层声明与 DDL 漂移无闸门；现有 platform superset 5 表（`business_object`/`domain`/`service_module`/`sub_domain` 的 `canonical=[code]` vs DDL `(version_id, code)`；`reason_code` 的 `canonical=[code]` vs DDL `(scope, code)`）无法被拦截；exempt 表 `tenant_id` 前缀索引（如 `attribute_definitions`/`attribute_scopes`）为隐式语义 | **M1**（门禁）+ **M2**（canonical 对齐） |
| **P-03** | P1 | 9 张平台/豁免非视图持久表 + 3 个视图别名无 canonical/alt（见 12.1 清单）；`item_attribute_values` 两条 partial unique index（`WHERE org_id IS NULL` / `IS NOT NULL`）无法用现有 canonical 模型表达；3 个视图别名无基对象绑定声明；`persistent:false` 元配置无派生对象种类 | 身份约束只存在于 `field.unique`/索引/运行期；视图、partial unique、元配置在元模型中没有可声明的事实载体，契约盲区 | **M2** |
| **P-04** | P1 | `import_export.conflict_key` 全仓 36 处与 canonical 列集合完全相同、0 处分叉（platform 8 处：`business_object`/`domain`/`enum_value`/`key_schema`/`permission_set`/`service_module`/`sub_domain`/`version`）；`field.unique` 与 canonical 重叠 133 处（platform 8 处：`enum_type`/`key_schema`/`menu`/`permission_set`/`purchase_pricing_determination`/`region`/`tenant`/`test_objects`） | 唯一性事实同时存在于 canonical / conflict_key / field.unique / 显式唯一索引四处，靠生成器静默抑制维持 DDL 零 diff，不是单一事实 | **M3** |
| **P-05** | P2 | `hierarchies`/`dimension_object_mapping` 为 `persistent:false` 无 `table_name`/`tenancy`，但 loader 仍注册为 MetaObject；review `_tenancy_kind` 缺省判 tenant，`resolve_tenancy` 按 category 兜底判 platform，registry 不产表；`tools/gen_tenant_tables.py` 的 `ALLOWED_TENANCY`/缺省/legacy 清单为 Python 常量，`metadata_model_lint.VALID_TENANCY` 无 `platform`、`_expected_tenancy` 无 platform 分支；“未声明默认 tenant”与旧 lint“非视图必须显式 tenancy”口径并存 | 非 BO 配置文档混入 BO 注册/审视口径；tenancy 规则散落多处、非元数据策略驱动 | **M4** |

### 12.3 目标态唯一真源矩阵

| 语义事实 | 唯一真源 | 派生 / 消费（只读） | 明确禁止 |
|---|---|---|---|
| 租户归属（`tenant/platform/exempt/shared`） | `meta/schemas/*.yaml` 的 `tenancy` + `tenancy_reason` + `persistent`/`is_view` 声明；分类规则（枚举/缺省/优先级/requires reason/展示桶/遗留无 schema 清单）唯一真源 = `meta/config/tenancy_policy.yaml` | `tenancy_meta_model.py`（描述符/路径/tokens）→ `tenancy.py` 唯一解释器（`resolve_object_tenancy()/classify_table()/is_tenant_scoped()/derive_object_kind()`）→ `tools/gen_tenant_tables.py` 生成 `tenant_tables_generated.py` → schema_generator / uid_scope / masterdata_registry / identity_contract / MDL-05/06 / metadata_model_lint | 禁止各模块自行解析 raw tenancy、自带枚举/缺省或按 category 兜底；展示/统计可把 shared 归 platform 桶，但 shared 原始语义不得丢失，更不得解析成 tenant |
| 元模型对象种类（bo_table / view_alias / meta_config） | 由已声明事实**派生**：`persistent:false` → `meta_config`；`is_view:true` → `view_alias`；否则 `bo_table`（单一函数 `tenancy.derive_object_kind()`，不新增冗余 `object_kind` 字段） | yaml_loader / 注册清单 / review applicability / registry 生成 | 禁止再声明一个与 `persistent`/`is_view` 重复的 `object_kind` 布尔字段；禁止靠 `semantics.category` 推断对象种类 |
| 对象业务身份 | `semantics.business_key`（canonical）+ `alternative_keys`（显式唯一组；partial unique 用声明式 predicate 扩展，见 M2） | `identity_contract` accessor/validator → `business_key_resolver` → `UniqueConstraintPlan`（M5 统一 planner）→ review/gate/MDL-06 | 禁止字段级 `business_key: true` 镜像；禁止把 `conflict_key`/`field.unique`/显式索引作为独立身份语义 |
| 导入冲突策略 | `meta/config/identity_policy.yaml` 规则（`conflict_key.must_differ_from_canonical`）+ 仅在**与主身份不同**时声明 `import_export.conflict_key` | `business_key_resolver.import_conflict_key()` 缺省回落 canonical/primary 组；token `identity.conflict_duplicate` fail-closed | 禁止与 canonical 列集合重复的 conflict_key（当前 36 处全部应删除）；禁止在代码里按对象硬编码回落规则 |
| DDL 唯一性落点 | canonical/alt 唯一组 + 策略声明的作用域（`exempt` 允许 `tenant_id` 前缀）；索引为 DDL 发射落点 | `UniqueConstraintPlan` → `schema_generator` / `generated_schema*.sql` / 快照；review/gate 对账 plan ↔ DDL | 禁止声明无对账；非租户与租户同受 `ddl_backing` 约束；superset 默认通过 canonical 对齐 DDL 作用域消解，只有暂时无法对齐或确实无法表达的（partial unique）才进异常注册表（带 owner/expiry），不得沉淀为永久规则 |
| 对象级例外/豁免 | `meta/config/identity_exceptions.yaml`（元数据事实：rule/token/tenancy/object/reason/owner/decision_ref/expires_on） | `identity_contract` 通用异常校验器（必填元数据/过期/stale/未知对象 fail-closed）→ review 显示 `waived/exception` + 证据 | 禁止把对象 id 写进 `identity_policy.yaml`（策略只写规则/路径/token，遵守 §10.1）；禁止过期例外静默通过 |
| 非表元配置 | `persistent: false` + 显式 `tenancy` + `tenancy_reason`（无 `table_name`）；派生 `meta_config` | yaml_loader / BO 注册清单 / review（`not_applicable(meta_config)`） | 禁止无 table_name 的配置文档靠 category 推断 tenancy、进入租户表生成清单或身份检查 |

### 12.4 工作包 M0–M5（细化到文件、步骤与验收；元数据驱动实现约束）

#### M0（P-01）tenancy 策略/描述符单入口 + shared 口径修正（唯一触及 DDL 的批次）

改动点：
1. `meta/config/tenancy_policy.yaml`（新增，version: 1，tenancy 分类唯一策略真源）：
   ```yaml
   version: 1
   states: [tenant, platform, exempt, shared]
   default_for_missing: tenant        # 仅 persistent table 文档；persistent:false 不得缺
   require_reason: [platform, exempt, shared]
   precedence: [explicit, registry_table, category_fallback]
   registry:
     generated_file: meta/core/tenant_tables_generated.py
     sets: {tenant: SCHEMA_TENANT_TABLES, exempt: SCHEMA_EXEMPT_TABLES,
            platform: SCHEMA_PLATFORM_TABLES, shared: SCHEMA_SHARED_TABLES}
   object_kind_rules:                  # 派生，不再声明重复字段
     meta_config: {persistent: false}
     view_alias: {is_view: true}
     bo_table: {persistent: true, is_view: false}
   display_buckets: {shared: platform} # 只影响展示归类，不改原始值
   legacy_exceptions_file: meta/config/tenancy_exceptions.yaml
   ```
   `legacy_without_schema` 清单（原 `tools/gen_tenant_tables.py::LEGACY_WITHOUT_SCHEMA_REASONS`）迁入独立元数据注册表 `meta/config/tenancy_exceptions.yaml`（每条带 `reason`/`owner`/`expires_on`，由 tenancy 通用异常校验器校验过期/stale），**不留在策略或 Python 常量**；原 `ALLOWED_TENANCY`/缺省/reason 规则改为读 policy，不在 Python 里再维护一份；`tools/gen_tenant_tables.py` 只保留“读取 YAML+policy+exceptions → 校验不变量 → 生成缓存文件”的驱动逻辑。
2. `meta/core/tenancy_meta_model.py`（新增描述符，按 §10 五层模式）：`PATHS`（`tenancy/tenancy_reason/persistent/is_view/base_object/table_name`）、`EVIDENCE_TOKENS`（`tenancy.declared`、`tenancy.reason_present`、`tenancy.registry_parity`、`tenancy.object_kind`、`tenancy.ddl_scope`）、`SUPPORTED_POLICY_VERSIONS={1}`、`CONSUMERS`；只声明不做 I/O、不写对象 id、不按 token 名写分支。
3. `meta/core/tenancy.py`：变成唯一解释器：`resolve_object_tenancy(meta_object) -> str` 返回四态 `tenant/platform/exempt/shared`（explicit 优先，其次 generated registry 集合，最后按 policy 的 category fallback），`derive_object_kind(meta_object) -> str`（`meta_config/view_alias/bo_table`，由 `persistent`/`is_view` 派生），保留 `classify_table()` 四态 fail-closed（用于运行期隔离判定：shared→非租户；`resolve_object_tenancy` 保留 shared 原始值）。
4. `meta/core/schema_generator.py`：删除本地 `resolve_tenancy`，改从 `tenancy` 导入同名 alias（`== "tenant"` 对 shared 自然为 False）；核对 `_tenant_scope`、`is_tenant_table`、索引前缀、uid 生成四处调用；禁止在 schema_generator 里再出现 `["tenant","platform","exempt"]` 枚举字面量。
5. `meta/core/masterdata_registry.py`：`_resolve_tenancy` 改走 `tenancy.resolve_object_tenancy`，去掉 try/except 降级 raw 的分支，保证登记输出与生成器同口径。
6. `meta/core/identity_contract.py` 与 `meta/masterdata/lint_rules/declarations.py`：两个 `_tenancy_kind` 删除本地 raw 解析，统一调用 tenancy helper；review 保留 `shared` 原始值，MDL-05/06 将 shared 视为非租户（与 platform 同规则但保留原始分类用于报告）。
7. `meta/tools/metadata_model_lint.py`：`VALID_TENANCY` 改为从 `tenancy_policy.states` 派生（不再硬编码），`_expected_tenancy()` 补全 platform/shared/exempt/tenant 四类映射（仅口径对齐，不扩大该 lint 作用域）。
8. 业务裁定与快照：`stock_segment_stocking_policies` 按 YAML 语义为“平台共享、无租户维度”→ M0 后应移除 `tenant_id` 列与唯一索引中的 `tenant_id` 前缀，变为全局 `(stocking_type, stock_segment_type)` 唯一；重生成 `meta/schemas/generated_schema.sql` 与 `generated_schema_pg.sql` 并重跑 SQLite/PG oracle。若业务实际要求租户隔离，则改 YAML 为 `tenancy: tenant` 并删除 `tenancy_reason`，**不得**保留 shared 声明。
9. 存量库：不新增/改写历史迁移脚本，不自动 `ALTER TABLE DROP COLUMN`；M0 仅保证新库 DDL 与快照一致。若同步链会在已有库执行 DROP，须在实施记录中单独标注影响与备份步骤（默认不纳入 M0）。

测试与验收：
- `meta/tests/service/tenant/test_tenant_classification_single_source.py`：补 `resolve_object_tenancy(shared_doc) == 'shared'`、`is_tenant_scoped(shared_table) is False`。
- `meta/tests/core/test_identity_contract.py`：shared 文档 review 输出 `shared` 且无 tenancy drift。
- 新增/补充 schema_generator 用例：shared 对象生成结果不含 `tenant_id` 与 tenant 前缀唯一索引；platform/exempt 行为不变。
- 验收：`--review` 三方漂移（raw/resolved/generated）由 3 处降为 0；`sync_schema --check --against snapshot --tracked-only` 通过且 DDL diff 仅 `stock_segment_stocking_policies`；`gen_tenant_tables --check --tracked-only` 通过；MDL-05/06/07 通过。

#### M1（P-02）非租户 identity contract 审视与门禁

改动点：
1. `meta/core/identity_contract.py`：把 review/gate 的覆盖从 `tenancy == tenant` 扩到**全部非视图持久对象**（546 租户 + 55 非租户 = 601 张；3 个平台视图别名按视图规则单独校验），分 tenancy 输出计数与状态；对声明了 canonical/alt 的非租户对象执行：
   - `consistency`：canonical ∈ resolver 唯一组（与租户同一口径）；
   - `ddl_backing`：`platform/shared` 要求 DDL 唯一约束列集合 **exact 等于** canonical（或 alt）列集；`exempt` 允许 exact 或 `canonical ∪ {tenant_id}`（旧豁免语义，review 标注 `tenant_scoped_unique`）；inline UNIQUE / `field.unique` 复用现有 DDL 帮助函数识别；主键/复合主键视同 backing。
2. `meta/config/identity_policy.yaml`（`version: 2`，同步 `identity_meta_model.py::SUPPORTED_POLICY_VERSIONS` 与 golden；未知版本 fail-closed）按元数据驱动重构策略（仅列新增/变更段；既有 `declaration`/`resolver`/`legacy_baselines`/`gate` 保留并随 v2 评审；原 `review.waivers` 删除，统一由 `identity_exceptions.yaml` 承载）：
   ```yaml
   version: 2
   ddl_backing:                    # 原 tenancy.*.ddl_unique 盲区修订；states 由 tenancy_policy 提供
     tenant: {required: true, match: exact}
     platform: {required: true, match: exact}
     shared: {required: true, match: exact}
     exempt: {required: true, match: exact_or_prefix, prefix_columns: [tenant_id]}
   conflict_key:
     must_differ_from_canonical: true
     fallback_source: canonical_groups
   review:
     applicability:
       tenant:
         required: {has_master_data_profile: true, categories: [core_entity, business_object, business_document, configuration, business_config]}
         not_required_categories: [business_document_line, auxiliary, relationship, test]
       non_tenant:
         enabled: true
         require_identity: false   # M1 报告 no_declaration；M2 完成后翻 true
         exclude_object_kinds: [meta_config]
         view_requires_base: true
     exceptions:
       file: meta/config/identity_exceptions.yaml
       required_meta: [reason, owner, decision_ref, expires_on]
   ```
   `tenancy_policy.states` 与 `ddl_backing` 的键必须在 A1/B2 测试中校验一致；`review.applicability` 由 `tenancy`/`derive_object_kind()` 驱动，`_required_applicability()` 不再写 tenancy/category 硬编码分支。
3. 对象级例外落 `meta/config/identity_exceptions.yaml`（**元数据事实，不入 policy**；遵守 §10.1 policy 不写对象 id）：
   ```yaml
   version: 1
   exceptions:
     - rule: identity.ddl_backing
       tenancy: platform
       object: business_object   # M1 过渡登记，M2 优先 canonical 对齐后删除
       reason: 版本内 code 唯一；待 canonical 对齐 [version_id, code]
       owner: meta-platform
       decision_ref: docs/specs/...
       expires_on: 2027-06-30
     # domain / service_module / sub_domain / reason_code 同上
   ```
   `identity_contract` 提供通用异常校验器：必填元数据缺失、未知 rule/object/tenancy、已过期、stale（对象已不存在或已 pass）均 fail-closed；review 输出 `waived/exception` 并保留证据，不允许静默通过。
4. `meta/core/identity_meta_model.py`：`PATHS` 增 `persistent`/`is_view`/`base_object`；`EVIDENCE_TOKENS` 增 `identity.conflict_duplicate`（M3）与 `identity.duplicate_uniqueness`（M3/M5 审计），`identity.ddl_backing`/`identity.canonical_declared`/`identity.tenancy` 复用并扩展评估范围到非租户；`CONSUMERS` 登记新消费方；A1–A5 + §12.8 B1–B6 全绿。
5. `meta/tools/identity_contract.py`（CLI `--review/--gate`）与 `meta/tools/metadata_gate.py`：review bm6 增 `N4_platform_identity`（by_tenancy 计数、canonical 覆盖、consistency/ddl_backing gap、active exceptions、no_declaration 基线）；gate 默认 fail-closed，例外按注册表校验后方可通过。
6. 报告策略：M1 阶段已有声明对象任何 `ddl_backing` gap（非登记例外）直接 fail；9 张无声明非视图对象 + 3 个视图别名计入 `no_declaration` ratchet（只减不增），为 M2 留出过渡。

测试与验收：
- `meta/tests/core/test_identity_contract.py`：新增 fixture — platform 表无唯一索引 → gate fail；platform 严格 superset 未登记 → fail；已登记 `identity_exceptions.yaml` 例外 → pass；exempt 带 `tenant_id` 前缀 → pass；共享表按 platform 严格规则；策略/例外过期、缺 owner/decision_ref、stale 对象 → fail；`identity_policy.version=2` 未知版本 fail-closed。
- 验收：`--review` 601 张非视图对象全覆盖输出 + 3 视图别名状态；已声明非租户对象 `consistency_gap=0`、`ddl_backing_gap=0`（仅 `identity_exceptions.yaml` 登记且未过期例外 pass）；`--gate` OK；`metadata_gate --steps identity_contract` OK。

#### M2（P-03）平台/豁免对象身份声明补齐与视图/配置治理

实施前先产出**对象 → 现有唯一索引 → 拟定 canonical/alt/例外** 对照表（至少含下表 9 张非视图表 + 3 个视图别名 + 2 份配置），禁止凭猜写声明：

| 对象 | 处理方案 |
|---|---|
| `permission` / `permission_bundle` / `permission_rule` / `permission_set_data_permission` / `permission_set_dimension_scope` | 按实际唯一索引声明 `canonical`（若其唯一性仅来自主键/服务层约束，则登记 `no_identity` 例外，附 owner/reason/expiry，不得伪造 canonical） |
| `menu_permission` / `permission_set_permission`（关系表） | 按实际复合唯一索引声明组合 canonical；无唯一索引则登记 `no_identity` 例外 |
| `test_table` | 确认其运行期定位；测试专用对象移出平台 schema 或登记 `no_identity` 例外，不留在契约盲区 |
| `item_attribute_value`（exempt） | 元数据扩展：`alternative_keys[]` 增加声明式 `predicate: {field: org_id, is_null: true|false}`（禁裸 SQL；loader/validator 校验字段存在），由 planner/review 按 partial unique 匹配；首期未扩展前可用 `identity_exceptions.yaml` 登记 partial unique 例外（列集+predicate+owner/expiry），不得留空 |
| `permission_resource` / `permission_resource_inheritance` / `permission_set_dimension_scopes`（视图别名） | 元数据补 `base_object`（优先；须全局校验存在且 `table_name` 一致）或 `base_table`（纯表视图如 `data_permission_rules`，须 reason）；review 仅校验绑定有效并输出 `not_applicable(view_alias)`，跳过身份/DDL 检查；禁止在视图里重复一套字段真相 |
| `hierarchies` / `dimension_object_mapping` | 显式补 `tenancy: platform` + `tenancy_reason` + `persistent: false`（不新增 `object_kind` 字段）；`tenancy.derive_object_kind()` 自动派生 `meta_config`，loader 不将其注册为持久 BO，review 输出 `not_applicable(meta_config)` |

元数据模型扩展约束（不新增重复事实）：
- `base_object`（校验目标 BO 存在且 `table_name` 一致）/`base_table`：视图别名的基对象事实，加入 `declaration_schema` + `yaml_loader` allowlist；无基对象且不是纯表视图的情况不得以空声明放行。
- `alternative_keys[].predicate`：partial unique 声明式表达（`{field, is_null}`，不写 SQL 片段）；`alternative_key_declarations()` / validator / DDL 索引解析器统一读取；不新增第二套 `unique_predicates` 顶层键。
- 不新增 `object_kind` 字段（与 `persistent`/`is_view` 重复）；不新增 `unique_scope` 字段——`business_object`/`domain`/`service_module`/`sub_domain` 的 canonical 对齐 DDL 作用域为 `[version_id, code]`，`reason_code` 对齐为 `[scope, code]`，用既有 canonical 直接表达。

约束与风险：
- 新增 canonical 会改变 `business_key_resolver` 的 primary/唯一组，进而影响导入导出列序、展示键、必填预校验；每个对象迁移必须同时回归 `business_key_service`、`metadata_driven_validator`、`import_export`、`view_config_service` 相关用例。
- 5 张 platform superset 表默认在 M2 **对齐 canonical 为 DDL 复合作用域**并删除 M1 过渡例外；只有运行期语义确认确实需要不同身份时才保留 `identity_exceptions.yaml` 例外（带到期），禁止在 `identity_policy.yaml` 固化对象级例外。
- 完成后把 `identity_policy.yaml` 的 `review.applicability.non_tenant.require_identity` 翻为 `true`，`no_declaration` 必须为 0（或全部有 owner/expiry 例外）。

验收：非租户 `no_declaration=0`（或仅登记例外）；视图/配置对象 review 状态明确为 `not_applicable(meta_config/view_alias)`；`--gate` OK；目标对象回归通过；`sync_schema --check` 无 DDL 变化（M2 不允许改 DDL）。

#### M3（P-04）唯一性/冲突策略去双声明

1. **conflict_key 去重（策略驱动批次）**
   - 先确认 `business_key_resolver.import_conflict_key()` 按 `identity_policy.conflict_key.fallback_source=canonical_groups` 在 `import_export.conflict_key` 缺失时回落 canonical/primary 唯一组且导入行为不变（补单测）；不在代码里按对象硬编码回落。
   - 删除全部 36 处与 canonical 列集合相同的 `import_export.conflict_key`（platform 8 + tenant 28；当前 `canonical != conflict_key` 为 0，意味着删除后无任何导入策略分叉）。
   - 新 token `identity.conflict_duplicate` 进入 `identity_policy.gate.error_tokens`：`conflict_key` 列集等于 canonical 列集 → ERROR；`conflict_key` 引用不存在字段 → ERROR。
   - 回归：导入导出冲突用例、`business_key_service`、`metadata_driven_validator`、`export_import_api`；DDL 零变更。
2. **field.unique / 显式唯一索引与 canonical 重叠（只审计，不删不改）**
   - 本批在 review 增加 `identity.duplicate_uniqueness` 计数（platform 8/全仓 133 处 field.unique 重叠 + 显式唯一索引重叠），入基线只减不增。
   - 后续由 M5 的 `UniqueConstraintPlan` 统一决定 DDL 落点；本批不改 DDL、不删 `field.unique`。

验收：`canonical == conflict_key` 计数 = 0；导入导出回归全绿；`sync_schema --check` 无 DDL 变化。

#### M4（P-05）元配置/缺省规则/文档口径收口（策略驱动）

- `hierarchies`、`dimension_object_mapping` 按 M2 方案显式化，`tenancy.derive_object_kind()` 派生 `meta_config`，退出 review 漂移；
- 统一 tenancy 缺省口径（写进 `tenancy_policy.yaml`，不散落在工具/代码）：有 `table_name` 且未声明 tenancy → `default_for_missing=tenant`；`persistent:false` 不得缺 tenancy、不产表、`require_reason` 适用；`metadata_model_lint.VALID_TENANCY` 从 `tenancy_policy.states` 派生，`_expected_tenancy()` 覆盖四类；旧 `metadata_model_lint` 的“非视图必须显式 tenancy”仅保留在其 org 作用域且与全局策略对齐后不得与 policy 冲突；
- 更新 `§12` 实施记录表（M0–M5 每批完成后在 §12.7 登记 hash/验证结果），保持文档自身 SSOT。

验收：`--review` tenancy 三方漂移 = 0；`tenancy_policy.yaml` 与 `gen_tenant_tables --check`/`metadata_model_lint` 枚举一致性测试通过；配置文档 review 状态 `not_applicable(meta_config)`。

#### M5 元数据驱动的唯一性规划统一（后续批次，不改运行期语义）

> 定位：M0–M4 解决平台层身份覆盖与分类单一事实；M5 把「身份声明 vs DDL 落点 vs 重复声明」从生成器局部抑制升级为元数据驱动的统一规划，覆盖平台与租户存量。

- 元数据角色（在 `identity_policy.yaml` 显式声明，禁止代码里隐式分支）：
  ```yaml
  uniqueness:
    identity_sources: [canonical, alternative_keys.unique]
    ddl_hints: [field.unique, indexes[type=unique]]
    hint_rules:
      require_identity_backing: true
      overlap_token: identity.duplicate_uniqueness
    partial_unique: {predicate_path: alternative_keys[].predicate, index_predicate_required: true}
  ```
- `UniqueConstraintPlan`（新增只读投影，与 `business_key_resolver` 同源）：
  - 输入：schema 声明 + policy（含 tenancy 作用域规则/predicate）；
  - 输出：每对象 planned unique constraints（列集 + 作用域 + predicate + 来源优先级）；
  - 消费：`schema_generator` 只按 plan 发射唯一约束/索引（不再保留“canonical/legacy 抑制”与显式索引各自为政的局部规则）；review 用同一 plan 对账 `ddl_backing` 并输出 `identity.unique_plan` 证据；`field.unique`/显式唯一索引若与 plan 重复，只作为 DDL 落点/校验项，不构成第二身份语义。
- 步骤：
  1. M5a 只读投影 + 基线：review 输出 `identity.unique_plan` 与 `identity.duplicate_uniqueness`，登记 platform 8 / 全仓 133 field.unique 重叠与显式唯一索引重叠，入 ratchet 只减不增；
  2. M5b platform 先行：将 platform 8 处 `field.unique` 重叠与 5 张 superset 的 canonical/索引统一到 plan；租户 133 处分批跟随；
  3. M5c 收敛：`field.unique` 与 canonical 重复时由 plan 决定单一声明；每次变更前重生成 SQLite/PG 快照并逐行 oracle，零表/列/索引增删；如产生语义 diff 必须单独评审。
- 验收：`identity.duplicate_uniqueness=0`；plan 与 DDL 逐对象 parity=0（部分 unique 按 predicate 匹配）；`--gate` OK；快照零语义 diff。

### 12.5 总验收命令与门禁

```powershell
python -m meta.tools.identity_contract --review --json
python -m meta.tools.identity_contract --gate
python -m meta.tools.metadata_gate --steps identity_contract
python tools/gen_tenant_tables.py --check --tracked-only
python -m meta.tools.masterdata_lint --rule MDL-05,MDL-06,MDL-07
python -m meta.tools.sync_schema --check --against snapshot --tracked-only
python d:\filework\test.py --file meta/tests/core/test_identity_contract.py
python d:\filework\test.py --file meta/tests/service/tenant/test_tenant_classification_single_source.py
```

| 批次 | 必过门禁 | 额外验证 |
|---|---|---|
| M0 | review / gate / MDL-05,06,07 / `sync_schema --check` / 两个定向测试文件 | SQLite + PG oracle；stock 表 DDL diff 仅预期项；tenancy_policy/描述符 B1–B2、B5 防漂移测试 |
| M1 | 同上 + `metadata_gate --steps identity_contract` | fixture 新增 superset/partial/exempt prefix/异常元数据用例；601 张非视图对象覆盖计数 + 3 视图别名；policy version 2 golden |
| M2 | 同上 | 每个迁移对象相关 service/validator/import_export 回归；`base_object`/`predicate` 元数据校验测试；无 DDL diff |
| M3 | 同上 | 导入导出冲突用例；`canonical == conflict_key` 计数 0；`identity.conflict_duplicate` fail-closed；无 DDL diff |
| M4 | 同上 | `metadata_model_lint` 全量测试；tenancy_policy ↔ lint 枚举一致性；review 配置文档状态 |
| M5 | 同上 | `identity.unique_plan` ↔ DDL parity=0；`identity.duplicate_uniqueness=0`；快照零语义 diff |

### 12.6 风险、兼容与回滚

- **M0 是唯一 DDL 变更批次**：只影响 `stock_segment_stocking_policies`；若业务实际需要租户隔离，改为 `tenancy: tenant` 替代。存量库不回填、不自动删列；如迁移链要求同步 DROP COLUMN，须先做备份与迁移评审后单独实施。回滚 = revert M0 commit + 重生成快照。
- **M1 gate 扩张**：先登记 5 条 superset 过渡例外到 `meta/config/identity_exceptions.yaml` 并落 `ddl_backing` 规则，再启用 `ddl_backing.required=true`；策略 `version` 升到 2 须同步 `SUPPORTED_POLICY_VERSIONS`/golden，未知版本 fail-closed；策略中禁止写对象 id（对象级例外只在异常注册表）；gate 异常可通过 revert M1 commit 回退。
- **M2 canonical/元数据扩展**：`base_object`/`predicate` 属新增声明键，须同步 `declaration_schema`/`yaml_loader` allowlist 与文档模板；`canonical` 补齐可能改变运行期身份解析主键/导入列序，按对象逐个迁移、逐个跑回归，不确定时走 `identity_exceptions.yaml` 例外而非伪造声明或新增重复字段。
- **M3 去 conflict_key**：先保证 `import_conflict_key()` 按 policy 回落正确并跑导入冲突用例，再批量删 36 行；DDL 零变更。
- **M5 planner 统一**：先在只读 review 投影 `identity.unique_plan` 建基线，再分平台/租户批次收敛；任何 DDL 快照变化必须逐行 oracle 评审，回滚按批次 revert。
- 全程遵循 §9 四原则：声明单一、消费者走共享 accessor、零静默漂移（fail-closed）、例外可审计可过期；并遵守 §12.8 元数据模型驱动约束（策略/描述符/解释器/生成器各只有一处真源）。

### 12.7 与既有章节的关系与实施记录

- §6（平台声明形状）、§9（SSOT 原则与方案 S）、§10（identity contract 五层）、§11（W0–W6 执行记录）保持有效；§12 不重开 W0–W6，不修改其结论，只把同一契约扩展到非租户并收敛 tenancy 多实现。
- §11.1 中“平台层残留”由 §12.2 接管；§12.8 给出单一事实 × 元数据模型驱动的层间审视矩阵与防漂移测试 B1–B6；M0–M5 完成后在本节追加执行记录（日期 / commit / 门禁结果 / 例外清单）。

| 批次 | 状态 | commit | 验证结果 |
|---|---|---|---|
| M0 | 已实施 | `e998c349` | tenancy_policy + tenancy_meta_model + tenancy 唯一解释器；shared 保留（stock 表 DDL 去 tenant_id/租户前缀索引，SQLite/PG 快照仅该表预期 diff）；6 处调用收敛，metadata_model_lint VALID_TENANCY/期望映射/reason 读 policy；26 张 exempt 补 tenancy_reason；gen/review/gate/MDL-05,06,07/sync_schema（SQLite+PG）全绿；B1/B2/B5 与 identity/tenancy 测试 50 passed |
| M1 | 已实施 | `9e528cb2` | identity_policy v2（ddl_backing 四态、非租户 applicability、exceptions 元数据校验、waivers 移除）；identity_exceptions.yaml（5 条 platform superset 过渡例外 + 6 条 MDL-06 存量服务层例外迁移）；review N4（601 非视图表 + 3 视图别名 + no_declaration/view 基线 + by_tenancy）与通用异常校验（缺元数据/过期/stale/未知对象 fail）；`identity.ddl_backing` 入 error_tokens；fixture 覆盖 superset/exempt prefix/shared strict/异常元数据；identity/tenancy 测试 57 passed，gate/metadata_gate OK |
| M2 | 已实施 | `1c728af6` | 5 张 platform superset canonical 对齐 DDL 并删除 M1 过渡例外（business_object/domain/service_module/sub_domain `[version_id, code]`、reason_code `[scope, code]`）；9 张无声明表：4 张补 canonical（permission/permission_bundle/menu_permission/permission_set_permission）、4 张登记 `identity.canonical_declared` no_identity 例外（permission_rule/permission_set_data_permission/permission_set_dimension_scope/test_table）、item_attribute_value 用 `alternative_keys[].predicate` 表达 partial unique（review/DDL 按 predicate 匹配）；3 视图别名补 base_object/base_table（绑定全局校验）；hierarchies/dimension_object_mapping 显式 platform+reason；non_tenant.require_identity=true、no_declaration/view 基线归零；DDL 零 diff；import_export/business_key/validator/view_config 回归通过，identity/declaration 738 passed |
| M3 | 已实施 | `4c4daba5` | 删除 36 处与 canonical 重复的 `import_export.conflict_key`（platform 8 + tenant 28；canonical != conflict_key 计数 0）；`identity.conflict_duplicate` 入 error_tokens（fixture 重复/分叉用例）；租户 top_only 235→262；DDL 零 diff；import_export 回归 90 passed，identity 测试 65 passed |
| M4 | 已实施 | `6e6ff639` | metadata_model_lint 口径统一回归（VALID_TENANCY/expected_tenancy 四类/reason 规则读 tenancy_policy，缺失声明规则保留在 org 作用域且与 policy 不冲突）；hierarchies/dimension_object_mapping 显式 platform+reason 且 review `not_applicable(meta_config)`（meta_config_not_applicable=2）；tenancy/lint 31 passed |
| M5 | 已实施 | `66409412` | 新增 `meta/core/unique_constraint_plan.py`（只读投影：constraints/hints/overlaps/conflicts/parity + platform 先行排序）；identity_policy 增加 uniqueness 段与 duplicate 基线文件；schema_generator 唯一索引决策改由 plan 消费（DDL 零 diff）；review 新增 `identity.unique_plan`（parity_gap=0）与 `identity.duplicate_uniqueness`（hint_landing 统一，残余冲突 2 项入基线只减不增，unbaselined=0），二者入 error_tokens；3 张 tenant partial unique 存量（employee/item_barcode/member_identity）登记 `identity.unique_plan` 例外；补齐 `import_conflict_key()` 按 policy 回落 canonical_groups 与单测；identity/tenancy/business_key/tenant 测试 111 passed，gate/metadata_gate、MDL-05,06,07、sync_schema SQLite+PG 全绿 |
| R0（残留清零） | 已实施 | `e23d8e14` | `identity_exceptions.yaml` 13→0、duplicate baseline conflicts 2→0、`MDL06_EXCEPTIONS` 6→0：① predicate 模型扩展声明式 `{field, equals}`（禁裸 SQL），运行期唯一性预校验按谓词过滤候选行/存量行；② 3 张 tenant partial unique（employee/item_barcode/member_identity）改 `alternative_keys`+predicate 并与 DDL 列集对齐（employee → `[org_id, employee_no]` WHERE status='active'）；cash_drawer_sessions/store_shift_declarations 增 partial unique 索引（status='open' / type='start_amount'）+ alt predicate，v560 同步；③ transport_lane canonical 对齐已有 `[code]`；inventory_policies/delivery_restrictions 补静态唯一索引（v586/v589 同步）；permission_set_data_permission/dimension_scope 补 canonical+唯一索引；④ permission_rule(`none`)/promotion_rules(`service`) 声明元数据 `identity_binding` + reason（policy v2 增 identity_binding 取值/理由校验、禁止与 canonical 并存；MDL-06/unique_plan/审视按绑定豁免 DDL 要求）；test_table 由 non_tenant `exclude_categories:[test]` 与 tenant 同口径覆盖；⑤ 审视：canonical 271 / top_only 256 / alt_only 7、exceptions active=0、statuses pass=593/NA=31，unique_plan parity_gap=0、duplicate_uniqueness_total=0；gate、MDL-05,06,07、sync_schema SQLite+PG、metadata_gate identity 与提交钩子全绿；受影响域测试（identity 64、barcode/employee/permission/promotion/delivery 106、store/policy/security/data-perm 85、tenant/声明/resolver 55、retail guards 31、member/metadata 8）通过 |
| R0-补充（基线失败修复 + 门禁编目） | 已实施 | `50b361d1` / `6af495a8` / `18879777` | `50b361d1`：delivery 三个位置引用字段补齐 MDM-10 元数据（`semantics.display` / `value_help.source{type:bo,target_bo:location}` / `ui.relation` / UI 表单与详情字段）、v560 `TABLE_PROFILE_SQL` 补 `store_profiles.return_window_days`/`price_adjust_window_days` 对齐快照；`6af495a8`：location 引用候选过滤由 `location_domain.yaml` 新增 `value_help_base_filter{status: active}` 经 `reference_contract.value_filter_for_ref` 与 profile 约束合并派生（schema 不重复写 filter，满足 LOC-REL-06）、`test_schema_generator` relations 用例补显式 `source_field` 对齐 REL-C、同批刷 `rule_catalog.json` 使 `last_change` 归位；`18879777`：`yaml_loader` 目录解析缓存失效戳纳入 `reference_contract.py`/`location_domain.py`/`config/location_domain.yaml` mtime 并把缓存版本升 v5（避免旧 pickle 缓存返回未含 status 的派生 filter）；验证：tm_masterdata_lint、v560 4 passed、tm_masterdata_followup 51 passed、master_data_contracts 10 passed、item_location_alignment 20 passed、schema_generator 13 passed、sync_schema / masterdata_registry / identity gate / MDL-05,06,07 / rule_catalog --check 全绿 |

> 汇总：identity_exceptions.yaml 原 13 条已全部收敛归零（partial unique 走声明式 predicate + DDL partial unique；无自然键/服务层唯一性走元数据 `identity_binding`；其余补齐静态唯一索引），由通用校验器 fail-closed 审视过期/stale；`MDL06_EXCEPTIONS={}`、duplicate baseline conflicts=[]。

### 12.8 单一事实 × 元数据模型驱动审视矩阵（v8）

> 判据：任何规则/事实必须同时满足 ① 只用一份元数据/策略声明；② 只经单一解释器/访问器消费；③ 可被审视投影出证据并由门禁 fail-closed 验证；④ 新增规则不改多个模块、不写对象 id 特判。对照 §10 五层（声明/策略/访问/投影/执行）+ 生成物。

**层间缺口（MD-01 ~ MD-06）**

| 编号 | 层 | 现状事实（证据） | 目标态（本规格落点） |
|---|---|---|---|
| **MD-01** | 声明 | `persistent:false`/`is_view` 已被声明但未被解释；无视图基对象声明（`permission_resource` 等仅注释/description）；`item_attribute_values` 的 partial unique 只能存在于 DDL，元数据无表达 | 既有字段派生 `object_kind`（不新增重复字段）；新增 `base_object`/`base_table`；`alternative_keys[].predicate` 声明式表达 partial unique（M2） |
| **MD-02** | 策略 | `tenancy` 分类规则散落：`tools/gen_tenant_tables.py` 硬编码 `ALLOWED_TENANCY`/default/legacy reasons；`identity_policy.yaml` 写死 `platform/shared/exempt.ddl_unique: not_applicable`（把盲区策略化）；`metadata_model_lint.VALID_TENANCY` 无 platform | 新增 `tenancy_policy.yaml` 唯一分类策略 + `tenancy_exceptions.yaml` 遗留无 schema 清单；`identity_policy.yaml` 改为 `ddl_backing` 规则（version 2）；策略键 ⊆ tenancy_policy.states；lint 枚举派生（M0/M1/M4） |
| **MD-03** | 策略/声明 | 对象级例外若写入 `identity_policy.yaml` 会违反 §10.1（policy 不写对象 id），且无通用过期/stale 校验；`review.applicability` 按 profile/category 硬编码，平台对象被整体排除 | 对象级例外落 `identity_exceptions.yaml` 元数据注册表，通用校验；`review.applicability` 按 tenancy/object_kind 配置驱动（M1/M2） |
| **MD-04** | 访问/校验 | 同一 tenancy 值在 6 个模块有独立 enum/缺省/解析（tenancy.py / schema_generator / identity_contract / declarations / gen_tenant_tables / metadata_model_lint）；`masterdata_registry._resolve_tenancy` 有 try/except 降级 raw；`_tenancy_kind` 各自实现 | `tenancy_meta_model.py` 描述符 + `tenancy.py` 唯一解释器；所有消费方只调用解释器；grep/防漂移测试禁止重复 enum/raw 解析（M0） |
| **MD-05** | 投影/审视 | review bm6 的 N2/N3 只有租户；非租户无 N4；tokens 缺 `identity.conflict_duplicate`/`identity.duplicate_uniqueness`；`identity_policy.tenancy` 与生成 registry 的一致性无 token 证据 | 扩展 `identity_meta_model.py` PATHS/EVIDENCE_TOKENS/CONSUMERS；review 增 N4（by_tenancy/coverage/gap/exceptions/no_declaration）与 tenancy parity 证据；投影只读、不落第二真源 |
| **MD-06** | 执行/规划 | `schema_generator` 仅有 canonical/legacy 局部抑制 + `field.unique` inline + 显式索引各自发射；无统一 `UniqueConstraintPlan`；非租户 `ddl_backing` 不执行；生成器 `gen_tenant_tables.py` 自己维护一套规则 | `UniqueConstraintPlan`（M5）从 canonical/alt + policy 派生 constraint 并供 generator/review 共用；`gen_tenant_tables.py` 只做 YAML+policy → 缓存驱动；DDL 快照与 plan parity 入 gate |

**目标数据流（元数据驱动，替换多处手写解析）**

```text
schema YAML ──loader(声明校验/allowlist)──┐
tenancy_policy.yaml ──────────────────────┼─> tenancy_meta_model / tenancy.py 唯一解释器
identity_policy.yaml (v2) ────────────────┤        │  (tenancy/object_kind/scope)
identity_exceptions.yaml ─────────────────┘        ├─> tools/gen_tenant_tables.py ──> tenant_tables_generated.py
                                                    ├─> identity_contract + review/gate ──> N4 + tokens (投影)
                                                    ├─> schema_generator (经 UniqueConstraintPlan, M5) ──> DDL/snapshots
                                                    └─> MDL-05/06/07 + metadata_model_lint（同一口径）
```

**防漂移测试 B1–B6（沿用 §10 A1–A5 思路，实施 M0–M5 时同步加入）**

| 编号 | 断言（fail-closed） | 覆盖包 |
|---|---|---|
| **B1** | tenancy 枚举/缺省/reason 规则/registry 集合名只出现在 `tenancy_policy.yaml`/`tenancy_meta_model.py`/`tenancy.py`；`schema_generator`/`declarations`/`identity_contract`/`metadata_model_lint`/`tools/gen_tenant_tables.py` grep 零重复枚举/缺省解析 | M0 |
| **B2** | `identity_policy.yaml` 的 `ddl_backing`/`review` 引用的 tenancy 键 ⊆ `tenancy_policy.states`；policy version 与 `SUPPORTED_POLICY_VERSIONS` 一致、未知版本 fail；golden 校验 | M0/M1 |
| **B3** | 描述符无 I/O/无对象 id/不按 token 分支；对象级例外只能来自 `identity_exceptions.yaml`，无 owner/decision_ref/expires_on、过期、stale、未知对象均 fail | M1/M2 |
| **B4** | 新增 PATHS/token 全部已绑定且 `CONSUMERS` 登记；A1–A5 扩展后全绿；review bm6 含 N4 且只读 | M1 |
| **B5** | `gen_tenant_tables --check`、`sync_schema --check`、oracle 与 `tenancy.registry_parity` 一致；派生 `object_kind` 与 `persistent`/`is_view` 一一对应（meta_config/view_alias/bo_table 无交叉） | M0/M4 |
| **B6** | `identity.conflict_duplicate` 与 `identity.duplicate_uniqueness` 计数只减不增；`UniqueConstraintPlan` 与 DDL 逐对象 parity 校验（部分 unique 按 predicate） | M3/M5 |
