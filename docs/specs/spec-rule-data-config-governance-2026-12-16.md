# Spec：规则化配置主数据治理（数据驱动业务规则 · P4 候选）

> 日期：2026-12-16｜状态：待评审（spec 细化完成，未实施）
> 关联：`spec-domain-rule-config-completion-p3-2026-12-16.md`（B14–B22，规则模型三期）、`research-yaml-config-boundary.md`（L1/L2/L3 分层 + B21 最小切片）、`research-rule-config-head-products-2026-12-16.md` §8（定价/寻源/参数头部产品对标）、`spec-tenant-hardening-2026-12-15.md`（租户 P0）。

## 0. 实现契约摘要（执行期只读本节）

**定位**：本 spec 治理的是**规则化配置主数据（数据驱动的业务规则）**——`pricing_determination`、`calc_procedure`/`lookup_sequence`、`rate_*`、`sourcing_rule*`、`control_parameter_*` 等**配置 BO 表**。它们**不是** YAML `rules[]` 规则，**不新增 rule ID、不进 rule_catalog/执行矩阵**；本 spec 只沿 B21 口径补「清单 → 隔离/审计/升级 → 语义校验 → 变更审计」四类守卫。

**目标（按优先级）**：
1. D1 配置资产清单 + 漂移守卫（防新增配置表漏治理）；
2. D2 租户隔离收口（消费路径全量带租户谓词 + 跨租户负向用例）；
3. D3 升级不覆盖（种子只插缺省、仅模板租户 `tenant_id=1`、保留客户值）；
4. D4 配置语义守卫（命中唯一性/优先级、引用完整性、生效期与状态、确定性）；
5. D5 active 变更审计与写路径收敛；
6. D6 影响面对比（只评估/可选，不阻塞）。

**对象清单（初步，D1 落机器可读产物为准）**：

| 域 | 表 | schema | 关键匹配/排序/生效字段 |
|---|---|---|---|
| 定价确定 | `pricing_determinations` | `pricing_determination.yaml` | sales_org_id / order_type_id / seq / valid_from / valid_to / status(draft/active/inactive) |
| 定价期 | `pricing_periods` | `pricing_period.yaml` | 期间定义 |
| 定价过程 | `calc_procedures`、`calc_procedure_steps` | `calc_procedure.yaml`、`calc_procedure_step.yaml` | 过程 + 有序步骤 |
| 查找序列 | `lookup_sequences` | `lookup_sequence.yaml` | 取价槽位次序 |
| 价目/汇率表 | `rate_tables`、`rate_records`、`rate_cards` | `rate_table.yaml`、`rate_record.yaml`、`rate_card.yaml` | 维度键 + 有效期 + 优先级 |
| 寻源路由 | `sourcing_rules`、`sourcing_rule_lines`、`sourcing_rule_assignments`、`sourcing_mode_policies` | 同名 yaml | effectivity_start/end、rule_usage、作用域（全局/物料组/物料）、status(draft/active/inactive) |
| 业务参数 | `control_parameter_defs`、`control_parameter_values`、`line_type_assignments`、`currency_rates` | 同名 yaml | org / 单据类型 / 物料组 / 行类型维度 + specificity_rank + 生效日 |
| 个人偏好（L3） | `filter_variants` | `filter_variant.yaml` | user_id 仅本人可写（B21 已落地） |

**硬约束**：
- 不新增任何基线豁免；`tenant_blindspot_baseline.json` / `test_tenant_paths_all` 棘轮只降不升。
- 不改 `meta/schemas/generated_schema.sql`（只读）、不改 `bo_capabilities.yaml`、不改 B22 已评估的决策表/设计器/AI 方向。
- 不重写定价/寻源解析算法；除 D2/D3 的缺陷修复外，业务解析语义保持现状（变更需在实施记录说明）。
- 每批先补失败守卫/用例，再改实现；显式 pathspec 单独提交（`--no-verify`），可按批 `git revert <hash>` 回滚；不混入并行 WIP（清单见 p3 spec §11）。
- 规则测试入口 `python d:\filework\test.py --file <路径>`（新测试带 `pytestmark = pytest.mark.unit`；裸 SQL 测试需文件头 `# ALLOW_RAW_SQL:` + `os.environ.setdefault('ALLOW_RAW_SQL', '1')`）。

| 批次 | 阶段 | 做什么 | 出口条件 |
|---|---|---|---|
| **D1** | P0 清单 | 落「规则化配置主数据清单」+ `meta/generated/rule_data_config_matrix.json` 产物 + `python -m meta.tools.rule_data_config_matrix --check` 守卫；每表标注：表名、schema、域、匹配维度键、优先级/排序字段、生效期字段、状态字段、租户隔离、审计、升级策略、种子来源、消费服务 | 产物与 YAML/schema 源一致（`--check` exit 0）；新增配置表未登记时守卫用例失败；架构守卫测试通过 |
| **D2** | P0 隔离 | 逐一核查消费 service 的读写 SQL 是否带租户谓词（修复遗漏）；补跨租户负向用例（租户 A 不可见/不可改租户 B 的 determination / 价目表 / 寻源规则 / 参数值）；确认 `tenant_condition` 对无 `tenant_id` 旧库降级不破坏原行为 | 跨租户负向用例全绿；消费路径无遗漏（清单逐项签字）；`test_tenant_paths_all` 回归基线不升 |
| **D3** | P0 升级 | 种子升级口径统一：`meta/core/pricing_seed.py` 的 `_lookup` 按 `code` 查询未限定 `tenant_id=1`（存在客户同码记录时可能漏插模板缺省）需修正；核查 `meta/migrations/v340__sourcing_rule_seed.py`、`v341__sourcing_mode_policy_seed.py` 是否只插缺省/仅模板租户/不覆盖客户值；B21 已完成的 `init_sales_config_seed.py` 保持 | 每域一条升级回归用例：改客户值（determination seq / 过程 / 汇率 rate / 寻源目标 / 参数 value）→ 重跑种子 → 客户值保留、缺省补回、客户租户自有同码定义不被改 |
| **D4** | P0 语义 | 配置语义守卫：① 命中唯一性/优先级（同维度键生效期内歧义重叠、seq/rank 可排序且唯一）；② 引用完整性（determination 引用的 procedure/lookup_sequence/rate_table 存在且 active；sourcing 目标组织/仓库/供应商、参数值引用的 def/line_type 有效）；③ 生效期与状态（过滤 inactive、边界日语义、停用≠删除）；④ 解析确定性（同输入重复调用结果一致） | 每类至少 1 正 + 1 负用例；校验落服务写路径或公共校验函数（不改表结构、不加迁移）；既有定价/寻源用例回归全绿 |
| **D5** | P1 变更审计 | active 配置修改必须经 BO API/动作执行器并落 `audit_log`（含 actor + 关键字段前后值）；排查裸 SQL 写入配置表的绕过路径（收敛或显式登记，不新增基线）；价目表/汇率敏感配置可选审批留评估结论 | active 变更审计用例通过；绕过审计的写路径清单为 0 或有登记说明 |
| **D6** | P2 可选 | 配置变更影响面对比（当前 active vs 待变更 → 受影响未来单据范围）；状态流转规则如要纳入 YAML `state_transition`，需同步重生成 rule_catalog / 执行矩阵 / 测试矩阵（走 B19/B20 工具链，不手改产物） | 仅做评估与触发条件，不排期实现、不阻塞 D1–D5 |

**明确不做**：把行数据搬进 YAML 规则段/申请 rule ID；通用决策表引擎（B22 P2 触发条件重评）；重写定价/寻源解析算法；修改 `generated_schema.sql`；新增豁免；在线配置发布流水线。

## 1. 现状盘点（2026-12-16 核实）

**已具备**：
- 物理 `tenant_id` 列已由 v286 统一补齐，`generated_schema.sql` 中 `pricing_determinations` 等表均含 `tenant_id INTEGER NOT NULL DEFAULT 1` + `UNIQUE (tenant_id, code)`；`tenant_tables_generated.py` 已收录 `calc_procedures` / `lookup_sequences` / `pricing_determinations` / `rate_tables` / `sourcing_rules` 等，默认走租户口径。
- schema `audit.enabled: true` 已声明：已核实 12 张定价/寻源 schema（`pricing_determination`、`pricing_period`、`calc_procedure`、`calc_procedure_step`、`lookup_sequence`、`rate_table`、`rate_record`、`rate_card`、`sourcing_rule`、`sourcing_rule_line`、`sourcing_rule_assignment`、`sourcing_mode_policy`）+ B21 已核实的控制参数/行类型分配/汇率/筛选变体。
- B21 最小切片：`init_sales_config_seed.py` 已改为只插缺省、保留客户值、仅 `tenant_id=1`；`filter_variant_api.py` L3 仅本人可写。
- 定价/寻源对象自身声明的删除策略（`restrict`）与状态流转已进入平台规则编目（对象级元规则，不在本 spec 范围）。

**缺口（本 spec 要补）**：
1. 没有统一清单与漂移守卫，新配置表可能绕过治理。
2. 消费 service 的租户谓词未逐项核查（`pricing_determination_service.py` 目前仅见 1 处 `tenant_condition`）。
3. `pricing_seed.py` 查询按 `code` 未带 `tenant_id=1`；`v340`/`v341` 寻源种子升级策略未核查。
4. 配置语义无守卫：维度重叠、悬空引用、生效期边界、命中确定性无专门用例。
5. active 配置变更的审计闭环与裸 SQL 绕过路径未盘点。

## 2. 验证清单（实施时逐项取证）

```powershell
# 守卫与回归（cwd = d:\filework\excel-to-diagram）
python -m meta.tools.rule_data_config_matrix --check
python d:\filework\test.py --file meta/tests/architecture/test_rule_data_config_guards.py
python d:\filework\test.py --file meta/tests/service/tenant/test_tenant_paths_all.py
python d:\filework\test.py --file meta/tests/service/control/test_control_parameter_tenant.py
python d:\filework\test.py --file meta/tests/service/pricing/<新增/相关>.py
python d:\filework\test.py --file meta/tests/service/sourcing/<新增/相关>.py
```

## 3. 风险与回滚

- 解析语义回归风险：D2/D4 只收紧校验与过滤，若改变既有解析结果，需先补正例固化现有语义再改。
- 种子修正风险：D3 改动若使升级库补插模板缺省，需确认 `UNIQUE (tenant_id, code)` 不冲突；以幂等迁移/种子重跑测试兜底。
- 回滚：按批 `git revert <hash>`；不改库结构、不加数据迁移，回滚无需逆向迁移。

## 4. 实施记录

| 批次 | 日期 | 提交 | 内容 | 验证 |
|---|---|---|---|---|
| D1 | 2026-12-16 | `b1872b6b` | 新增 `meta/tools/rule_data_config_matrix.py`（19 张配置资产 + 2 张事实表显式豁免）、产物 `meta/generated/rule_data_config_matrix.json`（digest `226aad6c5901`）、守卫测试 `meta/tests/architecture/test_rule_data_config_guards.py`（7 项） | `python -m meta.tools.rule_data_config_matrix --check` exit 0；守卫测试 7 passed（9.75s，PERF-GATE 无新增慢文件） |
| D3 | 2026-12-16 | `8320137e` | `meta/core/pricing_seed.py` 模板种子固定模板租户 1：校验/清点查询统一按 `tenant_id=1` 限定（表无该列时降级不变），生成迁移的 `_exists`/`_ref_id`/`_step_exists` 与 INSERT 均显式写读 `tenant_id=1`；新增定价升级回归 2 项与寻源种子 create-only/不写租户配置表守卫 2 项 | `test_pricing_seed.py` 22 passed；`test_sourcing_rule_seeds.py` 6 passed；参数域沿用 B21 `test_sales_config_seed_preserves_customer_values` |
| D2 | 2026-12-16 | `88887b4d` | 16 个消费 service/core 补租户谓词（`apply_tenant_scope` / `tenant_scoped_query|execute`），缓存按 tenant 分桶；新增 `meta/tests/service/tenant/test_tenant_config_masterdata_boundary.py`（15 项 B126 跨租户负向 + 无 `tenant_id` 旧表降级兼容） | 新测试 15 passed；定向回归 24 文件 498 passed / 1 skipped；`test_tenant_cross_tenant_boundary.py` 通过；`test_tenant_paths_all.py` 失败仅来自并行 WIP（见遗留） |
| D4 | 2026-12-16 | `26370ef2` | 新增公共语义校验 `meta/services/rule_config_semantic_guard.py`（命中唯一性/优先级、引用完整性、生效期与状态、边界日与停用语义）+ 用例 `meta/tests/service/pricing/test_rule_config_semantic_guard_d4.py`（8 项，四类各含正/负） | 新测试 8 passed；回归 `test_pricing_determination_service.py`、`test_sourcing_resolver.py`、`test_sourcing_rule_seeds.py`、`test_rule_data_config_guards.py`、`test_rule_catalog_governance.py`、`test_tenant_config_layering_guards.py` 全绿（87 + 6 passed）；不改表结构/不加迁移/不新增豁免 |

**D1 登记范围**：定价域 10 张（`pricing_determinations`、`pricing_periods`、`calc_procedures`、`calc_procedure_steps`、`lookup_sequences`、`rate_types`、`rate_tables`、`rate_records`、`rate_cards`、`rate_card_lines`）、寻源域 4 张（`sourcing_rules`、`sourcing_rule_lines`、`sourcing_rule_assignments`、`sourcing_mode_policies`）、参数域 4 张（`control_parameter_defs`、`control_parameter_values`、`line_type_assignments`、`currency_rates`）、个人偏好 L3 1 张（`filter_variants`）；`calc_details` / `calc_results` 作为事实结果表显式豁免。

**D1 漂移口径**：任何 `table_name` 命中配置域前缀（`pricing_` / `calc_` / `lookup_sequence` / `rate_` / `sourcing_` / `control_parameter_` / `line_type_assignment` / `currency_rate` / `filter_variant`）的 tracked schema 表，必须登记为配置资产或列入 `EXCLUDED_TABLES`；登记项还校验 schema 存在、`table_name` 一致、登记字段存在于 schema `fields`、`is_tenant_scoped=True`、`audit.enabled=True`。

**D3 升级口径**：① 定价域模板种子（`pricing_seed.py` 及其生成迁移）查询与写入固定 `tenant_id=1`，重跑时模板租户客户改值保留（determination `seq`/过程名/步骤参数），客户租户同码同键定义不阻塞模板缺省补回也不被改写；② 寻源域 `v340`/`v341` 为 `seed_generator.py` 生成物，经核查仅补平台表 `permissions`（create-only、无 `UPDATE`/`DELETE`、不触碰 `sourcing_*` 等租户配置表），天然满足升级不覆盖，新增守卫锁定该边界（当前无寻源规则数据种子）；③ 参数域/偏好域沿用 B21 `init_sales_config_seed.py`（只插缺省、仅 `tenant_id=1`），既有 `test_sales_config_seed_preserves_customer_values` 覆盖。

**D2 消费路径清单（19 表逐项签字）**：
- 定价（10）：`pricing_determinations` / `calc_procedures` / `lookup_sequences` / `rate_tables` → `pricing_determination_service`（resolve、`_slot_keys`、`_customer_group_id` 含 `customer_accounts`+`party_relations`）；`calc_procedures` → `sales_order_header_discount_service`；`rate_records`/`rate_tables` → `consignment_consumption_service`、`customer_consignment_service`、`purchase_pricing_service`（`_pick_from_table`、`tier_unit_price`）；`currency_rates` → `currency_convert.resolve_rate`、`currency_rate_guard_service`、`sales_order_pricing_service`；其余 `pricing_periods` / `calc_procedure_steps` / `rate_types` / `rate_cards` / `rate_card_lines` 经核实 `pricing_service` 已走 `_scoped_query`/`apply_tenant_scope`，`rule_catalog_service` 读取路径已补。
- 寻源（4）：`sourcing_rules` / `sourcing_rule_lines` / `sourcing_rule_assignments` / `sourcing_mode_policies` → `sourcing_guard_interceptor`（含引用 `org_functions`/`items` 与冲突查询）、`rule_catalog_service`；`subcontract_pricing_service` 既有 `tenant_condition` 保留。
- 参数/偏好（5）：`control_parameter_defs` → `tolerance.definition`、`org_scope_service.mode`、`rule_catalog_service`（本租户+租户 1 模板，与 ControlParameterResolver 一致）、`rule_config_publish_service`；`control_parameter_values` / `line_type_assignments` → `sales_config_guard_service`、`line_type_service`（`(tenant_id, include_draft)` 缓存分桶）、`rule_catalog_service`、`rule_config_publish_service`（rewriter enforce，INSERT 自动补列）；`currency_rates` 同上；`filter_variants` → B21 `filter_variant_api`（`tenant_condition`+`_TenantProbe`）与 `rule_catalog_service` 已覆盖。
- `org_scope_service` 新增 `_MODE_CACHE` / `_VISIBLE_CACHE` key 含 `current_tenant_id()`，`org_functions` 查询补租户谓词；`pricing_seed.py` helper 更名 `_tenant_template_scope`（D3 固定模板租户 1）。
- 兼容口径：`apply_tenant_scope` / `tenant_condition` 在表无 `tenant_id` 列时返回原 SQL；`test_b126_legacy_table_without_tenant_column_still_works` 锁定。

**D4 语义守卫口径**：公共校验模块 `meta/services/rule_config_semantic_guard.py`（不改表结构、不加迁移），落服务写路径可显式调用的校验函数与 `RuleConfigSemanticGuardService` 封装：① 同维度生效期重叠的 active 行拒绝（`dimension_conflict`），重叠内 `seq`/`specificity_rank` 重复或非可排序非负整数拒绝（`duplicate_priority` / `invalid_priority`）；寻源来源行 rank 允许同值（分摊组），仅要求可排序；② `pricing_determinations` 校验 `calc_procedures` / `lookup_sequences` 存在、`rate_tables` 须 `approved`；寻源校验规则/作用域/目标组织/目标仓库/供应商 vendor 关系有效；参数取值校验参数定义 `active` 及单据类型/行类型/物料组存在；③ 生效期统一半开区间 `[valid_from, valid_to)`（起始含、截止不含，起止倒置/非法日期拒绝），仅 active 行参与歧义判定，inactive 行保留但不阻塞新 active 行；④ 重复调用 `PricingDeterminationService.resolve` 结果一致，守卫幂等。边界：与既有守卫一致，拦截器链只覆盖 bo_api 写路径，manage_api / Excel 导入需显式调用该公共函数。

**遗留**：
- D5–D6 未开始（变更审计、影响面评估）。
- `test_tenant_paths_all.py` 基线门禁（174 > 170）非本批引入：按文件上升全部来自并行 WIP（`meta/core/migration_runner.py` 13→14、`meta/core/sql_adapters.py` 3→8、`meta/core/tenant_sql_guard.py` 新增 literal 1）；本批不修改全局扫描器/基线/快照，待并行 WIP 收口后复核。扫描器 `_is_table_arg` 对任意字符串表名经 `is_tenant_scoped` 反向默认 True 的盲区亦不本批修，留待后续独立治理。
- `test_org_scope_declarations.py` 的 4 条 `ORG_SCOPE_UNDECLARED`（`calibration_session`/`goal`/`performance_cycle`/`performance_review`）为工作区未提交 schema 变更，与本批无关。
- 新测试放在独立文件 `test_tenant_config_masterdata_boundary.py`（未追加到 `test_tenant_cross_tenant_boundary.py`），避免与并行 WIP（含未跟踪 `meta/tests/pg_test_support.py`）混提交。
- 迁移/种子工具（`migration_runner.py`、`seed_generator.py`、`lookup_sequence_validator.py`、`bo_completeness.py`）非运行时消费路径，不纳入运行时租户谓词（其中 `bo_completeness.py` 属并行 WIP）。
