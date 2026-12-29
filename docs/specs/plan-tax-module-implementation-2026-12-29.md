# 税务模块单一事实源审视与实现方案

> 日期：2026-12-29
> 状态：**草案（审视结论 + 实施拆分，待评审；合入 spec v0.3 后进入实施）**
> 审视对象：[spec-tax-module-detailed-design-2026-12-29.md](spec-tax-module-detailed-design-2026-12-29.md)（v0.2）
> 上游：[plan-tax-module-proposal-2026-12-29.md](plan-tax-module-proposal-2026-12-29.md)
> 关联规格：[spec-pricing-amount-layer-2026-12-28.md](spec-pricing-amount-layer-2026-12-28.md)（金额/税额/舍入/快照真源）
> 性质：先裁定「每个事实只有一个权威落点」，再给出文件级可执行拆分（WBS）、依赖门禁、迁移兼容与验收映射；不改变 spec v0.2 的领域模型与分期边界。

---

## 0. 结论摘要

1. **审视方法**：按「一个事实 → 一个权威写点 → 其余只允许派生/快照/缓存」逐项裁定。快照允许存在，但必须不可变、带 hash、且不能反写主数据；缓存允许存在，但必须由唯一写点同步并有守卫校验一致。
2. **发现 6 处硬冲突**（§2）：税率/税额双实现风险、事实行「只追加 vs upsert」互斥、豁免求值时机与推导链顺序冲突、税码 `tax_treatment` 与 `tax_statuses` 双写未定主从、`tax_rounding_level` 参数归属两处、期间终态与报表运行状态互为真源风险。本文逐条给出裁定（§3 修订点 RC-01…RC-11）。
3. **依赖落差（实测）**：金额层规格中的 `meta/core/pricing_snapshot.py`、`amount_kernel.compute_document_tax`、`tax_codes.tax_rounding_level` **当前均不存在**（`meta/core/` 无 `pricing_snapshot.py`，`meta/schemas/generated_schema.sql` 无 `tax_rounding_level` 列）。税模块 P0 只能依赖已存在的 `tax_rate_resolver`、`amount_kernel`、`rounding`、`amount_writer`；多级税额聚合与快照回放以金额层 WP12 为**硬门禁 G1**。
4. **实施拆分**：W0 契约固化 → M0（P0 地基/模拟器/快照）→ M1（P1 主数据与守卫）→ M2（P1 规则/豁免/登记）→ M3（P1 事实投影与期间）→ M4（P2 骨架）。每个里程碑给出文件落点、接口签名、依赖与对应验收编号（T0-01…T2-02）。
5. **默认开关**：新增控制参数 `tax.determination.mode = legacy | default | rules`，默认 `legacy`；旧 `pricing_determination_service._resolve_tax_for_line` 改造为委托新入口且行为等价，回归通过后再逐级切换。

---

## 1. 单一事实源判定标准

| 类别 | 定义 | 允许条件 |
|---|---|---|
| 权威（SSOT） | 唯一可写、其余只读；跨模块引用必须回到此点 | 必经守卫/服务唯一写函数，不允许多个模块各自 UPDATE |
| 快照 | 某一时刻的权威取值冻结副本，用于历史重放/红冲 | 不可变、带 `snapshot_hash`、禁止回写主数据；后续主数据变更不影响快照 |
| 投影 | 为报表/对账从权威单向派生的数据集 | 单向派生、可重建、不反向成为算税输入 |
| 缓存 | 为读性能或兼容保留的冗余字段 | 必须由一个写函数同步，且有守卫校验与权威一致；权威变更后旧值不得被读为新结论 |
| 参数 | 行为开关的唯一读取入口 | 经 `parameter_reader` / `control_parameter_def/value`，禁止 `os.getenv` 散落 |

---

## 2. 单一事实源盘点与裁定

| 编号 | 事实 | 现状/草案中的重复点 | 唯一真源（裁定） | 允许的副本与规则 | 冲突处理 / 守卫 |
|---|---|---|---|---|---|
| S-01 | 一笔税额/税基/税率 | 单据行 `tax_amount/tax_rate_percent`；`pricing-snapshot.v1.tax`；`tax_transaction_lines` | **金额层计算输出**；已确认单据以 `pricing-snapshot.v1.tax`（含 `snapshot_hash`）为历史真源 | 单据行 = 快照写回后的展示/汇总缓存；事实行 = 快照的申报投影（只追加/受控更新，见 RC-05） | 三者不一致时：回放/红冲读快照；报表读事实行；派生差异对账报告（不在算税路径自动纠偏） |
| S-02 | 税率取值 | `tax_rates` 表；`resolve_tax_rate`；`tax_rules(rate, result_type=rate_row)` | **`tax_rates` + `meta/core/tax_rate_resolver.py`**（`resolve_required_tax_rate` / 批量 `resolve_tax_context`） | `rate_row` 规则仅做「指向某个 `tax_rates.id`」，仍须经 `is_effective` 与税码一致校验（R4/R5 + 运行时 `result_invalid`） | 禁止新增第二个取率 SQL；不允许 `on_date=None` 走今天（新路径强制业务日期，缺失抛 `TAX_BUSINESS_DATE_MISSING`） |
| S-03 | 税额/舍入/聚合算法 | 税务 spec §5.4 公式；`amount_kernel`；`rounding` | **`meta/core/amount_kernel.py` + `meta/core/rounding.py`（`round_by_mode`）**；聚合级为 `compute_document_tax`（待 G1） | 税务模块只产出税行输入（税码、税率、税基、口径、舍入方式），不实现舍入、尾差分摊、最大余数 | 守卫：税模块新增代码不得出现独立 rounding 实现；共享分摊只用金额层 `allocate` |
| S-04 | `tax_rounding_level` 优先级与解析 | 税务 spec §5.11 列为税务控制参数；金额层 §4.2.13 已定义四级链 | **金额层 `resolve_amount_flags` + `control_parameter_def/value`**；税务侧仅显式传参（行/单据策略若已有） | 税务 spec 只引用优先级链，不重复解析 `AMOUNT_TAX_ROUNDING_LEVEL` | 冲突处理：两处出现同一参数时以金额层为准，见 RC-06；`line` 之外取值在 G1 关闭前显式报错 |
| S-05 | 税务处理语义（应税/零税率/免税/不征税 + 是否出行） | `tax_codes.tax_treatment`；`tax_statuses.tax_treatment` / `line_behavior` | **P1 起 `tax_statuses`（id）为权威**（`tax_treatment` + `line_behavior`）；`tax_codes.tax_treatment` 降级为兼容镜像列 | 未配置 `tax_status_id` 时由 `tax_treatment` 派生行为（兼容旧数据）；统一读函数 `resolve_treatment(tax_code, tax_status)` | 守卫 T1/T2：两列不一致拒绝写入；旧 `TaxGuardService` 的 C1/C2 原样保留 |
| S-06 | 默认税码来源 | 分类 `default_tax_code_id`；`tax_rules(applicability, tax_code)`；豁免 `override_tax_code_id`；旧服务 `_resolve_tax_for_line` | **唯一产生函数 `step_candidate_tax_code`（`meta/core/tax_determination.py`）**：L1 行显式 → L2 物料分类 → L3 对手方分类 → L4/L5 规则；豁免是其后唯一的覆盖入口 | 分类主数据只存 `default_tax_code_id`，规则只存 `result_ref_id`；两者不互为派生 | 同一上下文只允许一个函数产出候选，旧服务改为委托；禁止在服务层另写「查分类/查规则」分支 |
| S-07 | 税务分类默认税码合法性 | `tax_classifications.default_tax_code_id`（新增） | `tax_classifications` 表 + 守卫 T3 | 无 | 停用/方向不符/国家不符时视为未命中并记 `classification_default_invalid`，继续下落 |
| S-08 | `reporting_code` | `tax_codes.reporting_code`；事实行 `reporting_code`；快照 `reporting_code` | **`tax_codes.reporting_code`**（主数据）；空则回落 `tax_codes.code` | 事实行/快照在投影时冻结取值，后续主数据改动不回写历史 | 投影函数 `resolve_reporting_code(tax_code)` 唯一实现 |
| S-09 | 业务日期 `business_date` | spec §5.1 优先级用了 `tax_date/ship_date/accounting_date`；实际单据字段为 `invoice_date` / `posting_date`（`customer_invoice.yaml`、`vendor_invoice.yaml`） | **唯一纯函数 `resolve_business_date(doc, line)`**，字段映射按实际 schema 修订（RC-01） | 快照/事实行保存解析结果 `business_date`/`tax_date` | 缺失抛 `TAX_BUSINESS_DATE_MISSING`，不回落系统今日 |
| S-10 | 税务期间状态 | `tax_reporting_periods.status`；`tax_report_runs.status=completed`；参数 `tax.period.finalize_require_report` | **`tax_reporting_periods.status` 状态机为唯一真源** | `tax_report_runs` 是「是否满足 finalize 门禁」的证据，不反推期间状态；参数只控制是否校验该证据（default `true`） | 期间归属唯一函数 `resolve_reporting_period(...)`；调用方不自行推算期间 |
| S-11 | 期间归属 | 事实行 `reporting_period_id`；`tax_date` | **由 S-10 的解析函数写入**；事实行只存结果 | `tax_date` 保留真实业务日期，`reporting_period_id` 可为下一开放期间（F6） | 写前同事务复检期间状态（防 TOCTOU）；已 `final/locked` 拒绝写入 |
| S-12 | 组织/法人口径 | `orgs`；`org_legal_entity`；`tax_regimes.owner_org_id`；`tax_reporting_periods.org_id`；单据 `org_id` / `sales_org_id` | **`orgs` 中具备法人资格的节点（`org_legal_entity` 既有能力）**，统一谓词复用现有实现 | `sales_org_id` 不用于税务归属 | 守卫 R1（税制归属）/ PD（期间）/ F（事实行）均以同一谓词校验，不新建「legal entity」表或视图 |
| S-13 | 第一方税号主体 | `orgs`/`org_legal_entity` 与 `parties` 映射 | 实施前核对既有字段（Q-01）；无则 additive `tax_party_id` 单一字段，不做多路径猜测 | 无映射时登记号留空 + trace `first_party_not_mapped` | 映射解析只在 `tax_registration_resolver` 一处 |
| S-14 | 税务登记号选择 | `party_tax_registrations`；trace 里的 `registration_id`；快照里的 `*_registration_id` | **`party_tax_registrations`** + 守卫 G5/G6；选择算法唯一在 `tax_registration_resolver` | 快照冻结 id（号码不可变，经 id 反查即快照） | 多号并存按 `is_primary DESC, valid_from DESC, id DESC` 取一 + 警告 `multiple_registrations` |
| S-15 | 因子与条件语义 | `tax_condition_lines.factor`；规则求值代码；配置文档 | **`meta/core/tax_factors.py` 因子注册表**（名称、类型、上下文取值键、允许运算符） | YAML 枚举、守卫 C4/C5、求值、trace 均引用同一注册表 | 未登记因子在守卫时拒绝、运行时按 `condition_eval_error` 处理（strict 模式抛错） |
| S-16 | 树/税率区间判定工具 | `tax_rate_resolver.ranges_overlap/is_effective`；各守卫自行比较 | 复用 `meta/core/tax_rate_resolver.py` 已有纯函数 | 无 | 新守卫（R2/R6/J2/E1/W*）统一 import 复用，不重写区间比较 |
| S-17 | 快照结构与哈希 | 税 spec §5.4.3 `pricing-snapshot.v1.tax`（内含 `version: tax-snapshot.v1`）；金额层 `pricing-snapshot.v1` | **容器唯一为 `pricing-snapshot.v1.tax`**；`snapshot_hash` 由金额层 `pricing_snapshot` 的 canonical JSON SHA-256 唯一计算（G1） | 税段版本号 `tax-snapshot.v1` 仅标识税段结构，不构成第二个顶层快照格式 | 禁止税模块自建 hash 逻辑；G1 未关闭前 `snapshot_hash=null` + trace 标 `snapshot_unavailable` |
| S-18 | 确定轨迹（trace） | 快照 `steps/trace` 摘要；`tax_determination_traces.trace_json`；日志事件 | **计算真源永远是快照；trace 表是审计/排障派生（只追加）** | `summary` 与 `full` 只是落库详细度差异，结构同一 schema（`tax-trace.v1`） | 轨迹不得作为任何算税输入；查询按 `(source_doc_type, source_doc_id, source_line_id)` + 最新版本 |
| S-19 | 控制参数 | 税务 spec 5 个参数；金额层 `AMOUNT_TAX_ROUNDING_LEVEL` 等 | **`parameter_reader.read_parameter` + `control_parameter_def/value`** | 环境变量仅金额层 `resolve_amount_flags` 用作缺省；税务模块不读 env | 6 个（含新增 `tax.determination.mode`）参数统一 seed，禁止散落硬编码默认之外的读取 |
| S-20 | 错误码与 HTTP 映射 | spec §5.10 表；`meta/core/error_codes.py`；`error_mapping.py` | 平台错误码/映射注册表；税务错误类继承 `meta/core/exceptions.py` | 文档表只是注册表的展示 | 代码引用常量，禁止裸字符串字面量分散比较 |
| S-21 | 守卫落点 | `meta/services/tax_guard_service.py`；`tax_guard_interceptor.py` | 单一服务类 + 单一拦截器注册表 | 各对象只新增 `validate_*_write` 方法 | 不新建第二套 guard 服务/拦截器 |
| S-22 | 租户/审计/权限/分层登记 | 平台生成物：`tenant_tables_generated.py`、`audit_aspect`、权限 seed、`layering_baseline.json` | 平台单点（生成，不手写） | 新增对象在 4 处各登记一次（schema、tenant 表、layering 的 layers+domains 两段、菜单/权限 seed） | 生成物出现手写漂移按守卫失败处理 |
| S-23 | 事实行投影方向 | 单据行 ↔ `tax_transaction_lines` | **单向：单据/快照 → 事实行**；事实行永不作为单据金额来源 | 可重建（按 `source_key`） | 禁止事实行反算单据行；`adjustment` 类事实行必须 `adjustment_reason` |
| S-24 | 豁免语义位置 | `tax_exemptions.override_tax_code_id`；分类/规则默认 | **唯一覆盖入口**：候选税码最终化之后替换；豁免不参与「默认税码」推导 | trace 记 `suppressed_tax_code_ids` | 手工税码跳过豁免（`exemption_skipped_manual`）；E1–E5 守卫 |

---

## 3. spec v0.2 修订点（RC）

| 编号 | 涉及章节 | 冲突/问题 | 修订结论 |
|---|---|---|---|
| RC-01 | §5.1 业务日期口径 | 引用的 `tax_date/ship_date/accounting_date` 在 `customer_invoice.yaml` / `vendor_invoice.yaml` 中不存在；实际有 `invoice_date`、`posting_date` | 优先级改为：① 行级 `tax_date`（字段不存在即跳过，预留给未来）→ ② 单据 `tax_date`（同上）→ ③ 单据 `posting_date`（记账日）→ ④ 单据 `invoice_date` → ⑤ 抛 `TAX_BUSINESS_DATE_MISSING`。实现期封装为 `resolve_business_date` 单函数 |
| RC-02 | §5.1 步骤 3 vs | 步骤 3 在规则求值（步骤 4）之前就用「当前候选税码」匹配豁免，但候选可能来自步骤 4 的 `applicability` 规则，顺序矛盾 | 拆开：步骤 3 只做 L1–L3 + 分类默认；步骤 4 顺序调整为 `applicability（候选税码）→ 豁免替换 → registration → status → rate`，豁免输入为最终候选；无候选时豁免跳过 |
| RC-03 | §5.1 步骤 6 / §2.1 | `tax_codes.tax_treatment` 与 `tax_statuses.tax_treatment/line_behavior` 双写未定主从 | 明确主从（S-05）：`tax_status_id` 非空时以其为准，`tax_codes.tax_treatment` 必须与之相等（守卫 T2），写入服务提供唯一同步函数；为空时按 `tax_treatment` 派生（兼容） |
| RC-04 | §5.11 | `AMOUNT_TAX_ROUNDING_LEVEL` 同时出现在金额层与税务控制参数 | 从税务控制参数清单移除，仅保留引用；参数解析与优先级链唯一在金额层 §4.2.13（G1 相关） |
| RC-05 | §4.3.1 vs §5.7.3 | §4.3.1 称事实行「只追加，不允许 UPDATE/DELETE」，§5.7.3 称按 `source_key` 幂等 upsert | 明确：`event_type=issue` 在期间状态 ∈ `{draft, preliminary}` 时允许同事务原地更新（重算/改口径）；一旦归属期间进入 `final/locked`，禁止更新/删除，只能追加 `correction`/`reversal`/`adjustment`。守卫 F4/F6 执行 |
| RC-06 | §5.4.3 / §5.7.3 | `source_key` 格式 `{doc}:{doc_id}:{line}:{event}:{seq}` 在单行多税种（P3）下不唯一 | 调整并冻结为 `{source_doc_type}:{source_doc_id}:{source_line_id}:{tax_code_id}:{event_type}:{seq}`（P1 单税种等价，未来多税种无需迁移；`tax_code_id` 取该税行最终税码） |
| RC-07 | §5.1 兼容口径 | 未定义新旧路径的切换开关，存在「两套真值并行」风险 | 新增控制参数 `tax.determination.mode ∈ {legacy, default, rules}`（默认 `legacy`）；旧 `pricing_determination_service._resolve_tax_for_line` 改为调用新入口并保持行为等价；切换仅改参数并回滚同参数 |
| RC-08 | §5.9 / §5.11 | `tax.engine.fallback_to_internal` 等开关读取入口未统一 | 所有税务控制参数集中由 `meta/services/tax/tax_settings.py` 一处读 `parameter_reader`，禁止其它模块直接读参数 |
| RC-09 | §3.9 / §5.7.2 | `reporting_period_id` 归属「由写入方计算」未收口 | 收口到唯一函数 `resolve_reporting_period(ds, org_id, tax_date)`（在 `tax_period_service`），事实行写入只能经它取期间 |
| RC-10 | §5.11 权限 | 期间动作用 `tax_period:read/...`，与单段式 `{bo}:{action}` 命名不完全一致 | 统一为 `tax_period:{action}` 并在权限 seed 中以权限码常量登记（read/preliminary/finalize/lock/unlock/reopen），不新增第二套命名 |
| RC-11 | §5.4.1 含税口径 | 仅 `vendor_invoice_line` 有 `price_includes_tax`（实测），`customer_invoice_line` 无此字段 | P1 含税倒算先只启用 `vendor_invoice_line`；`customer_invoice_line` 如需支持走 additive 字段评审（列入待确认 Q-4），未支持前按不含税处理并记 trace `inclusive_unsupported` |

---

## 4. 依赖门禁（实施前必须确认）

| 门禁 | 内容 | 当前实测状态 | 未满足时的影响 |
|---|---|---|---|
| G0 | 平台登记就绪：新对象走 metadata gate、租户表生成、layering `layers`+`domains` 注册、测试文件登记（`unregistered-new-test` 门禁） | 机制存在 | 未登记即提交会被门禁拦截 |
| G1 | 金额层 WP12：`meta/core/pricing_snapshot.py`、`amount_kernel.compute_document_tax`、`tax_codes.tax_rounding_level` 枚举与字段 | **未落地**（`meta/core` 无 `pricing_snapshot.py`；`generated_schema.sql` 无 `tax_rounding_level` 列） | 税模块 P0 可先交付行级计算与 `tax` 段结构；`tax_rounding_level ∈ {tax_group, document}` 与 `snapshot_hash`/回放（T0-06）须待 G1 |
| G2 | 单据业务日期字段（RC-01/Q-1） | `invoice_date` / `posting_date` 存在 | 按 RC-01 默认裁决实施 |
| G3 | 第一方税务主体映射（Q-01） | 待核对 `orgs`/`org_legal_entity` 与 party 关联字段 | 未确认前第一方登记号留空 + trace 警告，不阻断 P0 |

---

## 5. 实现方案（文件级 WBS）

> 分层约定：`meta/core/*` 为 L0 纯原语（不 import `meta.services`、不写 SQL）；`meta/services/tax/*` 为服务层（L2 及以上，按平台分层/域注册）；`meta/api/tax_api.py` 仅做入参校验与编排。测试放 `meta/tests/`（具体目录按 `meta/tests/` 现有结构对齐：core 原语 → `meta/tests/unit/`；service/API → 对应 `service/` 目录），并按 lint 门禁登记。

### 5.1 W0 契约固化（1 个提交，先做）

| 任务 | 内容 | 落点 | 验收 |
|---|---|---|---|
| W0-1 | 将 RC-01…RC-11 合入 spec v0.3；把 §5.1 步骤顺序、§3.9 `source_key` 格式、§5.11 参数清单改到与本文一致 | `docs/specs/spec-tax-module-detailed-design-2026-12-29.md` | 文档评审通过 |
| W0-2 | 核对 G2/G3（业务日期字段与 org→party 映射），把结论写回 spec §8.3 Q-01 与实际字段名 | spec 同上 | 无「字段不存在」类待办残留 |

### 5.2 M0（P0：地基与可解释）

| 任务 | 内容 | 落点文件 | 依赖 | 验收 |
|---|---|---|---|---|
| M0-1 | 因子注册表：因子名、类型（text/enum/number/bool/date/id）、取值键、允许运算符；单测覆盖 | `meta/core/tax_factors.py`（新增，L0） | 无 | T0-07（trace 枚举）/ T1-02 基础 |
| M0-2 | 确定纯函数：`TaxContext` / `TaxLine` / `TaxDecision` DTO；`resolve_treatment`（S-05）；`resolve_business_date`（RC-01）；`compute_line_behavior`；`determine_tax_lines(ctx, config)`（P0 只实现 L1–L3 + 税码默认税状态 + `resolve_required_tax_rate` + 行级计算组装） | `meta/core/tax_determination.py`（新增，L0） | M0-1、`tax_rate_resolver`、`amount_kernel`、`rounding` | T0-02、T0-03、T0-04、T0-05（line 档） |
| M0-3 | 税前配置加载器（唯一 DB 读侧）：按上下文加载分类默认税码、税码/税状态、税率、单据日期等，封装为纯配置对象 | `meta/services/tax/tax_config_loader.py`（新增，租户谓词必带） | M0-2 | T1-10（租户） |
| M0-4 | 确定服务：装配上下文 → 调纯函数 → 返回结果 + trace（`tax-trace.v1`）+ `tax` 快照段；支持 dry-run 不落库；`tax.determination.mode` 开关 | `meta/services/tax/tax_determination_service.py`、`meta/services/tax/tax_settings.py`、`meta/services/tax/tax_trace_service.py`（或并入 service） | M0-3、G0 登记 | T0-06、T1-09、T1-12 |
| M0-5 | 旧路径委托：`pricing_determination_service._resolve_tax_for_line` 在 `mode=legacy` 时保持原行为，`mode=default` 时改走新入口并记录差异（dual-run 告警，不切主结果） | `meta/services/pricing_determination_service.py`（改） | M0-4 | T1-12、T0-01 |
| M0-6 | 模拟器 API：`POST /api/v1/tax/simulate`（权限 `tax_simulate`），无任何写入 | `meta/api/tax_api.py`（新增） | M0-4 | T1-09、T1-11 |
| M0-7 | 快照段：产出 `pricing-snapshot.v1.tax` 结构体；`snapshot_hash` 调金额层 `pricing_snapshot`（G1 未关闭时 `null` + `snapshot_unavailable`） | `meta/services/tax/tax_determination_service.py` | G1（部分） | T0-06（G1 后） |
| M0-8 | P0 测试集：默认链优先级、业务日期缺失、含税倒算守恒、zero/no_line、舍入方式、trace 结构枚举、模拟器无副作用、旧路径等价 | `meta/tests/` 对应目录（新增，按门禁登记） | 各任务 | T0-01…T0-07、T1-09、T1-12 |

### 5.3 M1（P1：主数据与守卫）

| 任务 | 内容 | 落点文件 | 依赖 | 验收 |
|---|---|---|---|---|
| M1-1 | 新增 7 个 schema（均带 `status/created_at/states/transitions/rules`）：`tax_regime`、`tax_jurisdiction`、`tax_status`、`tax_rule`、`tax_condition_set`、`tax_condition_line`、`tax_exemption` | `meta/schemas/tax_regime.yaml` 等 7 个（新增） | W0-1 | T1-01 |
| M1-2 | 既有 schema additive：`tax_code.yaml` 加 `regime_id/jurisdiction_id/tax_status_id/reporting_code`（全部 nullable）；`tax_classification.yaml` 加 `default_tax_code_id`（nullable） | `meta/schemas/tax_code.yaml`、`meta/schemas/tax_classification.yaml`（改） | M1-1 | T0-01、T1-01 |
| M1-3 | 生成物同步（不手写）：generated schema / metadata gate、`meta/core/tenant_tables_generated.py`、`meta/tests/layering_baseline.json`（layers + domains 两段，为 `meta/services/tax/*` 注册）、菜单与权限 seed（含 RC-10 权限码）、模型注解 | 平台生成脚本执行 | G0、M1-1 | 门禁通过 |
| M1-4 | 守卫扩展（唯一落点）：新增 `validate_tax_regime_write`（R1–R3）、`validate_tax_jurisdiction_write`（J1–J3）、`validate_tax_status_write`（S1–S3）、`validate_tax_rule_write`（R4–R7）、`validate_tax_condition_line_write`（C4–C5）、`validate_tax_exemption_write`（E1–E5）、`validate_tax_classification_write`（T3）、`validate_tax_code_write` 增补 T2；拦截器注册 | `meta/services/tax_guard_service.py`（改）、`meta/services/tax_guard_interceptor.py`（改） | M1-2、`tax_rate_resolver.ranges_overlap/is_effective` | T1-01 |
| M1-5 | 种子：4 条全局税状态词表（STANDARD/ZERO/EXEMPT/OUT_OF_SCOPE，含 `line_behavior` 与 `default_rate_required`）；6 个控制参数定义（`tax.trace.persist`、`tax.rule.strict`、`tax.period.finalize_require_report`、`tax.period.require_open`、`tax.engine.fallback_to_internal`、`tax.determination.mode`） | seed 迁移文件（`meta/migrations/` 或平台 seed 脚本，按现有约定） | M1-4 | T0-01、T1-08（部分） |
| M1-6 | 主数据 CRUD 可用性（通用 BO CRUD + 权限码 + `ui_view_config`） | 平台通用 CRUD（配置），不新写专用接口 | M1-3 | T1-11 |

### 5.4 M2（P1：规则 / 豁免 / 登记）

| 任务 | 内容 | 落点文件 | 依赖 | 验收 |
|---|---|---|---|---|
| M2-1 | 条件集求值纯函数：`eval_condition_set(condition_set, factors)`（all/any、空集语义、运算符、布尔限制、错误转 false + warnings） | `meta/core/tax_condition_eval.py`（新增，L0） | M0-1、M1-1 | T1-02 |
| M2-2 | 阶段规则求值纯函数：`evaluate_stage(stage, rules, ctx)`（排序、窗口、短路、`result_invalid` 续跑、按 stage 应用） | `meta/core/tax_determination.py`（扩） | M2-1 | T1-03 |
| M2-3 | 规则/条件/豁免/登记的数据加载（租户作用域，raw SQL 带租户谓词或 `apply_tenant_scope`） | `meta/services/tax/tax_config_loader.py`（扩） | M1-3 | T1-10 |
| M2-4 | 豁免匹配纯函数（`match_exemption`，特异性排序）+ 接入主流程（RC-02 顺序：applicability → 豁免 → registration → status → rate）；手工税码跳过 | `meta/core/tax_determination.py`（扩） | M2-2 | T1-05 |
| M2-5 | 登记号解析：`resolve_registrations`（第一方/对手方，主号优先、有效期、缺号不阻断） | `meta/core/tax_registration.py`（新增，L0）+ `tax_config_loader` | M2-3、G3 | T1-06 |
| M2-6 | 税制/辖区解析接入主流程（法人覆盖优先、辖区精确→国家回落、`place_basis` 规则） | `meta/core/tax_determination.py`（扩） | M2-2 | T1-04 |
| M2-7 | 规则/豁免集成测试 | `meta/tests/`（新增） | M2-1…M2-6 | T1-02…T1-06 |

### 5.5 M3（P1：事实投影与期间）

| 任务 | 内容 | 落点文件 | 依赖 | 验收 |
|---|---|---|---|---|
| M3-1 | 新增 3 个 schema：`tax_determination_trace`、`tax_transaction_line`、`tax_reporting_period`（含状态机 `draft→preliminary→final→locked` + `unlock/reopen` 与动作校验；字段与 RC-05/RC-06 一致） | `meta/schemas/tax_determination_trace.yaml`、`tax_transaction_line.yaml`、`tax_reporting_period.yaml`（新增） | M1-3 | T1-07、T1-08 |
| M3-2 | 期间服务：动作实现（经平台 states/transitions 单一真源）、`resolve_reporting_period(ds, org_id, tax_date)`（RC-09）、`require_open` 控制参数、同事务复检防 TOCTOU | `meta/services/tax/tax_period_service.py`（新增） | M3-1 | T1-08 |
| M3-3 | 投影服务：`source_key` 生成（RC-06）、issue 原地更新 vs final/locked 后仅追加（RC-05）、reversal/correction/adjustment 规则、`reporting_code` 快照（S-08） | `meta/services/tax/tax_projection_service.py`（新增） | M3-2、M0-4 | T1-07 |
| M3-4 | 单据接入：`customer_invoice` / `vendor_invoice` 保存与过账钩子在**同一事务**内调「确定 → 写快照 → 投影事实行 → 条件写 trace」；`tax.determination.mode=rules` 才启用规则路径 | `meta/services/customer_invoice_service.py`（对应 mixin）、`meta/services/vendor_invoice_service.py`（对应 mixin） | M3-3、M2-* | T1-07、T1-12 |
| M3-5 | API：事实行列表/明细/手工调整；期间列表与动作端点；轨迹查询（GET 只读） | `meta/api/tax_api.py`（扩） | M3-2、M3-3 | T1-08、T1-11 |
| M3-6 | 集成测试：幂等投影、红冲、期间锁期拒写、迟到归下一开放期间、权限与租户 | `meta/tests/`（新增） | M3-1…M3-5 | T1-07…T1-11 |

### 5.6 M4（P2 骨架，仅登记）

| 任务 | 内容 | 落点 | 验收 |
|---|---|---|---|
| M4-1 | 6 个 P2 schema（`withholding_tax_types/codes/certificates`、`tax_recovery_types/rates`、`tax_engine_routes`、`tax_report_runs`）与守卫 W1–W4 | `meta/schemas/` 新增 | T2-01、T2-02（评审后） |
| M4-2 | 预扣/回收/引擎路由/报表运行服务骨架 | `meta/services/tax/` 扩 | T2-01、T2-02 |

---

## 6. 迁移、兼容与回滚

1. **零数据迁移**：所有新增列 nullable、新增表空置；旧数据走 `legacy` 行为（`tax_status_id IS NULL` → 由 `tax_treatment` 派生；无税制 → trace `no_regime`）。
2. **路径切换**：`tax.determination.mode` 三级：`legacy`（默认，完全旧行为）→ `default`（新入口默认链，无规则）→ `rules`（含规则/豁免）。每次切换以 `dual-run` 差异告警观察后再切，回滚只改参数。
3. **旧服务收口**：`_resolve_tax_for_line` 只保留为委托薄包装，不保留并行逻辑（禁止两套真值）；切换稳定后删除死分支（按平台兼容字段清理流程）。
4. **事实行历史回填**：P1 默认不回填历史单据；如需回填，放 `scripts/`（一次性脚本，不进 `meta/`），只补 `event_type=issue` 且不改单据，可重复执行（按 `source_key` 幂等）。
5. **快照兼容**：无 `pricing-snapshot.v1.tax` 的旧单据视为 `legacy_snapshot_missing=true`，红冲/重算走旧逻辑 + WARNING，作为迁移债务登记（与金额层规格口径一致）。
6. **回滚**：关闭 `tax.determination.mode` 回 `legacy`；新增表/列保留不删；期间状态变更保留审计。不引入不可逆 DDL。

---

## 7. 验收映射（测试落点与命令）

| 验收编号 | 测试落点 | 运行 |
|---|---|---|
| T0-01 / T0-02 / T0-03 / T0-04 / T0-05 / T0-07 | 新增 core 原语单测（`meta/tests/unit/` 对应 tax 目录） | `python d:\filework\test.py --single <path>` |
| T0-06 | 快照回放验收（依赖 G1 金额层 WP12） | 同上 |
| T1-01…T1-06 | 新增 service/规则单测 | 同上 |
| T1-07…T1-12 | 集成测试（含旧路径等价回归） | `python d:\filework\test.py --file <spec>` |
| 全量回归 | 现有税码/税率/守卫/定价测试不回归 | `python d:\filework\test.py --all`，再 `--failed` 串行确认 |
| T2-01 / T2-02 | P2 阶段补 | 同 T1 |

统一约束：禁 `pytest`（L1）；新增测试文件按 `unregistered-new-test` 门禁登记；不抬高租户/SSOT 基线。

---

## 8. 待决策项

| 编号 | 问题 | 默认建议 | 影响 |
|---|---|---|---|
| D-1 | 是否接受「P0 完成门槛依赖金额层 WP12（G1）」——即多级税额聚合与快照 hash/回放不在税模块内自建 | 接受；税模块只交付 `tax` 段结构与调用点，G1 关闭前这些用例标记等待，不由税模块复制金额层实现 | M0-7、T0-06 |
| D-2 | 事实行 `issue` 行在 `draft/preliminary` 期间原地更新（RC-05）是否可接受 | 接受（否则重算会产生大量冗余行、报表需去重） | S-01、M3-3 |
| D-3 | 业务日期默认优先级用 `posting_date` 高于 `invoice_date`（RC-01） | 采用（记账日更贴近纳税义务时点）；若业务口径为开票日则对调 | M0-2 |
| D-4 | `customer_invoice_line` 是否需要 additive `price_includes_tax`（RC-11） | 需要时单独立项 additive 字段；P1 先只支持 `vendor_invoice_line` | M0-2、M3-4 |
| D-5 | `tax_codes.tax_treatment` 是否最终下线（S-05 镜像列） | P1 保留镜像 + 守卫；待所有读侧迁移到 `tax_status_id` 后再单独评审下线 | M1-2 |

---

> 变更记录：v0.1（2026-12-29）首版：单一事实源盘点（S-01…S-24）、spec 修订点（RC-01…RC-11）、依赖门禁（G0–G3）、文件级 WBS（W0/M0–M4）、迁移兼容与验收映射、待决策项（D-1…D-5）。
