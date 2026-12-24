# Spec：租户防线通用化到全部 BO 类型 + 身份声明单一事实审视

> 状态：已实施（2026-12-24）
> 范围：MDL-06 去 `master_data_profile` 门槛（覆盖全部租户表 BO 类型）、顶层 `semantics.business_key` 声明形状 fail-closed、存量声明修复/审计例外、非主数据 BO（单据/行/配置）隔离矩阵测试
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
- 后续：platform 表 `business_object.yaml` 的 `business_key: true` 形状修复；顶层/字段级 165 处漂移按域分批收口（其余 BO 服务级不变量：取号、文档流、缓存租户键在服务层测试另立批次）
