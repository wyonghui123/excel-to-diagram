# 返利域（Rebate）规格草案

> **版本**：v0.7 | **日期**：2026-12-02 | **状态**：草案（待评审）
>
> **上游研究**：
> - [Oracle Fusion 返利深度研究](../../specs/research-fusion-rebate-2026-12-02.md)
> - [头部 ERP/CRM 返利能力横向研究](../../specs/research-rebate-landscape-2026-12-02.md)
> - SAP S/4HANA Settlement Management / Condition Contract Management 研究（本次会话结论，待落盘）
>
> **关联规格**：
> - [定价引擎 Spec](2026-10-05-pricing-engine-spec.md)（`rate_type` / `rate_record` / `key_schema` / `calc_procedure` / `calc_result`）
> - [单据流服务 Spec](2026-11-08-doc-flow-service-spec.md)（`doc_flow`）
> - [计划域能力合并清单](../../specs/plan-domain-capability-consolidation-2026-11-29.md)（G4 返利缺口）
>
> **范围**：客户返利（卖方向）为主；采购返利（买方向）同构复用。
> **非目标**：扣款/争议（Deductions / Dispute）、返利预算与费用上限、渠道库存 / sell-through、促销优化、CSV 自由导入。
>
> **本文回答**：返利对象怎么建、关系怎么连、流程怎么走、逻辑怎么算、与既有资产怎么接、先做什么。

---

## 0. 结论摘要

1. **合同是计划对象，不是单据**：`rebate_contract` 建模为 `master_data`，不挂 `doc_flow`、不参与 `composition` 单据链；只有**结算单**才是 `document`。
2. **业务量不落流水**：直接从已开票/已过账事实行**实时聚合**，只在结算时冻结一份 `rebate_volume_snapshot`，避免第二真源。
3. **应计是余额台账，结算是核销事件**：二者不是父子关系；结算通过冲销应计明细把余额打掉。
4. **结算单独立成单、独立计算**：不产出 `pricing_result`；返利只读事实并产出结算单与贷项。
5. **追溯与差额只能新增，不能原地改**：已结算期间不可重算，差额走 delta 结算单。
6. **主链路不依赖 `adjustment`**：`adjustment.rebate_settlement` 保留为历史/手工会计入口，不参与新返利链路，避免两套冲销。
7. **单一事实（SSOT）**：一个语义只在一个地方声明——档位算法只认合同 `tier_mode`，计算类型只认 `rate_type`，`partner_type` 由 `direction` 推导不落库；派生金额只计算、不另立真源。
8. **首期口径已确认**：应计按月、复用结算日历；应计不过总账（沿用 GR/IR 分录原语 + 次期负数冲回）；兑现仅贷项；多返利互斥 + 重叠告警；TBD-2 ~ TBD-10 按研究稿 §13 建议采纳（汇率留痕、退货默认冲减、受控追溯、单级审批阈值、配置化计算、允许 clawback、不含税净额、采购两段口径）（详见 §10）。

---

## 1. 背景与目标

### 1.1 问题

平台已有「率」的载体（`rate_type` / `rate_record` / 阶梯）、「键」的载体（`key_schema`）、「结果」的载体（`calc_result` / `calc_detail`）、「单据链」（`doc_flow`）、「贷项」（`customer_invoice`），但缺**跨单据、跨期间的累计与结算链路**：

- 没有合同/协议对象承载「返给谁、按什么量、按什么价、何时结」；
- 没有业务量口径与快照；
- 没有应计余额与冲回；
- 没有部分/最终/差额结算；
- 没有结算单到贷项的受控出口。

### 1.2 定位与边界

| 域 | 回答的问题 | 结果对象 | 是否本 spec |
|---|---|---|---|
| 定价 | 这一行价格怎么一层层算出来 | `pricing_result` | 否（复用配置） |
| 返利 | 这段期间累计该返多少、何时兑现 | `rebate_*` + 结算单 + 贷项 | **是** |
| 扣款/争议 | 客户短付、发票争议怎么处理 | Claim / Dispute | 否（独立域） |
| 开票 | 贷项怎么开、怎么应用 | `customer_invoice` | 否（复用） |

**边界红线**：

- off-invoice 即时折扣走定价；accrual / lump sum 返利走本域。
- 返利**不产生** `pricing_result`，也不得写回原发票价格。
- 返利结算的贷项**复用**开票域的贷项能力，不新建第二种贷项单据。

### 1.3 与上一轮分析的 4 处修正

| # | 上一轮 | 本 spec | 原因 |
|---|---|---|---|
| 1 | 差额/冲销复用 `adjustment` | 主链路用 `rebate_accrual` + 新结算单；`adjustment` 仅保留历史入口 | 避免「应计冲销」与「定价补差」两套语义互相污染 |
| 2 | 手工调整走 `adjustment` | 走 `rebate_accrual(accrual_type = manual)` | 手工调整本质是调应计余额，不是改定价结果 |
| 3 | 业务量可作为流水 | 明确不落流水，只落结算快照 | 发票/订单行已是事实源，流水会造第二真源 |
| 4 | 合同归属未定 | 明确 `bo_category = master_data`、`semantics.category = business_object` | 计划对象与单据对象必须分开 |

### 1.4 术语

| 术语 | 含义 |
|---|---|
| 合同 | 返利协议（SAP Condition Contract / Fusion Program） |
| 业务量 | 期间内满足资格的事实行聚合值（金额/数量/重量/体积） |
| 应计 | 已发生但未兑现的返利负债余额 |
| 部分结算 | 期间内多次兑现，累计式或单独式 |
| 最终结算 | 全期整体重算并冲回前序 |
| 差额结算 | 最终结算后的更正 |
| 快照 | 结算时点冻结的业务量与配置证据 |

### 1.5 竞品对照（摘要）

> 详细证据与官方来源见[头部 ERP/CRM 返利能力横向研究](../../specs/research-rebate-landscape-2026-12-02.md)。

| 能力 | 头部做法 | 本 spec 现状 |
|---|---|---|
| 协议对象 | Deal（D365）/ Rebate Program（Salesforce）/ Rebate Agreement（PeopleSoft）| `rebate_contract`（`master_data`），一致 |
| 计提与结算频率 | **显式解耦**：D365 provision/claim 可不同频；Salesforce `Accrual Frequency` 与 `Payout Frequency` 分离 | 未定义，仅一条结算日历 → **TBD-11** |
| 应计账务 | D365/NetSuite/PeopleSoft 应计可过账总账；金蝶用「返利资金池」 | 余额台账，不过账 → **TBD-12** |
| 兑现形态 | D365 财务+物料；金蝶冲抵应付/现金/赠品 | 仅贷项（有意收窄）→ **TBD-13** |
| 多返利叠加 | D365 reduction principle；NetSuite stack / best deal | 单合同命中 + 重叠告警 → **TBD-1（并入原 TBD-14）** |
| 结算过程 | NetSuite pro forma → 正式单据；PeopleSoft 已索赔应计冻结、差额另立子应计 | `calculated → approved → posted`；差额 delta 结算单，语义等价 |
| 负结算 | NetSuite 自动切换反方向单据 | `delta < 0` 生成借项（clawback），语义等价 |

**结论**：对象分层、差额不原地改、快照可回放三项与头部一致；真实差距集中在「频率解耦、账务出口、兑现形态、叠加策略」四点，已登记为 TBD-11 ~ TBD-13 与 TBD-1（原 TBD-14 并入），取证与建议见[研究稿 §12](../../specs/research-rebate-landscape-2026-12-02.md)。

### 1.6 单一事实（SSOT）规范审视

本 spec 遵循「一个语义只有一个声明处」，下表为强制约定：

| 语义 | 唯一真源 | 禁止的重复声明 |
|---|---|---|
| 返利方向与伙伴类型 | `rebate_contract.direction` | `partner_type` 字段（已删除；方向已决定伙伴类型） |
| 档位算法 | `rebate_contract.tier_mode` | `rebate_condition.scale_mode`（已删除） |
| 计算类型（百分比 / 金额） | `rate_type` 配置 | `rebate_condition.calc_type`（已删除） |
| 结算 ↔ 快照 | `rebate_settlement.snapshot_id` | 快照反向持有 `settlement_id`（已删除） |
| 结算 ↔ 日历 | `rebate_settlement.calendar_id` | 日历行 `settlement_id` 仅结果回填索引，不作发起依据 |
| 结算金额 | `gross_amount` + 已结算单合计 + 应计台账 | `previously_settled / accrual_reversed / net_amount` 为派生值，不单独对账 |
| 类型默认值 | 合同自身字段 | `rebate_contract_type.default_*` 仅创建时下沉，运行时不回读 |
| 合同版本 | 合同 `version` | 结算/快照/应计只引用 `contract_version`，不复制条件配置 |
| 日历模板 | `rebate_settlement_calendar` 行记录 | `rebate_contract_type.calendar_template` 仅生成器，生成后不回读 |
| 结算兑现方式 | `rebate_contract.settlement_method`（约定） | 结算单同名字段为执行快照；draft 覆盖后以结算单为准 |
| 结算金额明细 | `rebate_settlement_line.amount` | 快照 `detail_json` 仅审计证据，不参与二次计算 |
| 应计状态语义 | `rebate_accrual.status` | `posted` 仅表示已计入余额台账，不代表总账过账 |
| 税额与税码 | 开票域 `customer_invoice` 贷项的税规则 | 返利域不建税引擎；仅保留 `tax_inclusive` 标志与结算行拆税结果 |
| 计算分派与取整 | `rate_type` + `contract.tier_mode` + `contract.rounding_mode / rounding_scale` | 不新增 `calc_method` 业务字段；P3 切 `calc_procedure` 时保持输出契约 |

> 判定规则：若某字段可由其他字段推导，则只保留推导源；若两表互相持有引用，则声明唯一发起方向，另一侧仅作回填索引。

### 1.7 元数据模型驱动规范审视

平台的对象、字段、状态、动作、权限、视图均以 `meta/schemas/*.yaml` 声明为准，服务层只承载计算与编排。本 spec 按此逐项检查：

| 检查项 | 规范要求 | 本 spec 处置 |
|---|---|---|
| BO 分类配对 | `bo_category`（transactional/master_data/analytical/configuration）与 `semantics.category`（core_entity/business_document/business_document_line/business_object…）分别取受控枚举，不得混用 | §2.1 原 `master_data / business_object` 配对不成立，已改为 `master_data / core_entity`；其余对象逐行对齐 |
| 状态与迁移 | 状态枚举与迁移只声明在 YAML `states` / `rules`，服务不得直接 UPDATE 状态 | §2.4 状态机即 YAML 声明源；`rebate_accrual.status` 补齐 `cancelled` |
| 动作声明 | 计算、过账、冲回、重试走 `actions` + `action_runtime`，同步/异步由元数据决定 | 结算 `calculate/approve/post/reverse`、运行 `check/post/retry` 均登记为动作 |
| 单据副作用 | 结算过账/冲回用 `doc_effect`（参照 `grir_accrual_run`：分录原语不落表、次期负数批次） | 不新建凭证表；`posted` 仅管理口径 |
| 编号与权限 | 单据编号走 `number_range`；金额/费率/审批字段做字段级权限 | 合同编号由 `contract_type.number_range_id`；结算单独立编号；金额字段受限 |
| 视图与派生值 | 派生金额不建存储列，由视图/查询计算 | `previously_settled / accrual_reversed / net_amount` 只在视图与结算计算中出现 |
| 审计与删除 | 主数据逻辑删、单据过账后禁删；聚合内级联仅限 draft | 合同 `deletion_policy: restrict`；快照/行随结算单 draft 级联 |

> 落地物：§2.5 给出 10 个对象到 schema 文件的声明清单；新增枚举统一登记 `meta/core/models_enums.py`，YAML 只引用枚举名，不写裸字符串。

---

## 2. 领域模型

### 2.1 对象总览

| 层 | 对象 | `bo_category` / `sub_category` / `semantics.category` | 生命周期 | 复用/新建 |
|---|---|---|---|---|
| 配置 | `rebate_contract_type` | `configuration` / `customizing` / `business_config` | draft → active → inactive | 新建 |
| 计划 | `rebate_contract` | `master_data` / — / `core_entity` | draft → approved → released → closed | 新建 |
| 计划 | `rebate_eligibility` | `master_data` / — / `core_entity` | 随合同版本 | 新建（键复用 `key_schema`） |
| 计划 | `rebate_condition` | `master_data` / — / `core_entity` | 随合同版本 | 新建（率复用 `rate_record`） |
| 计划 | `rebate_settlement_calendar` | `master_data` / — / `core_entity` | open → settled | 新建 |
| 事实 | `rebate_volume_snapshot` | `analytical` / `aggregate` / `business_object` | 只读 | 新建 |
| 过程 | `rebate_accrual` | `transactional` / `fact_table` / `business_object` | pending → posted → reversed / cancelled | 新建 |
| 过程 | `rebate_settlement_run` | `transactional` / `process_instance` / `business_object` | created → posted / failed | 新建 |
| 结果 | `rebate_settlement` | `transactional` / `document` / `business_document` | draft → calculated → approved → posted → closed | 新建 |
| 结果 | `rebate_settlement_line` | `transactional` / `document` / `business_document_line` | 随结算单 | 新建 |
| 兑现 | `customer_invoice`（贷项） | 既有 / `document` / `business_document` | 既有生命周期 | **复用** |
| 单据链 | `doc_flow` | 既有 / — / `relationship` | 既有 | **复用** |

> 不新建 `rebate_tier`：阶梯统一由 `rate_record.scale[]` 承载。
> 不新建 `rebate_manual_adjustment`：手工调整落 `rebate_accrual.accrual_type = manual`。

### 2.2 关系图

```
rebate_contract_type 1──N rebate_contract
rebate_contract 1──N rebate_eligibility        （资格 + 业务量口径）
rebate_contract 1──N rebate_condition          （结算条件 + 应计条件）
rebate_contract 1──N rebate_settlement_calendar（结算日历行）
rebate_contract 1──N rebate_accrual            （应计余额台账）
rebate_contract 1──N rebate_settlement         （N 次部分 + 1 次最终 + N 次差额）
rebate_settlement 1──N rebate_settlement_line
rebate_settlement 1──1 rebate_volume_snapshot  （结算时冻结）
rebate_settlement 1──0..N rebate_accrual       （冲销关系，经 settlement_id）
rebate_settlement 0..1──1 customer_invoice     （doc_flow 边）
rebate_settlement_calendar 1──0..1 rebate_settlement
```

**关系约束**：

| 约束 | 规则 |
|---|---|
| 聚合内 | `contract → eligibility / condition / calendar`、`settlement → line / snapshot` 用 `composition`，级联删除仅限 draft |
| 引用 | 伙伴、商品、币种、`rate_record`、`key_schema`、`customer_invoice` 只存 id，不建 DB 外键（平台约定） |
| 版本 | 合同变更 `version + 1`，旧版本只读；结算单必引 `contract_version` |
| 唯一 | `rebate_settlement_calendar(contract_id, seq)` 唯一；`rebate_accrual(contract_id, period, accrual_type, contract_version)` 唯一。`period` 编码随 `accrual_frequency`：日 `YYYY-MM-DD` / 周 `YYYY-Www` / 月 `YYYY-MM` / 季 `YYYY-Qn` / 年 `YYYY` |
| 单据链 | 只有 `rebate_settlement → customer_invoice` 建 `doc_flow`；合同不进单据链 |
| 关联真源 | `rebate_settlement.snapshot_id` 为结算↔快照唯一真源，快照不反向持有 `settlement_id`；`rebate_settlement.calendar_id` 为结算↔日历唯一真源，日历行 `settlement_id` 仅结果回填 |
| 派生值 | `previously_settled / accrual_reversed / net_amount` 由结算单计算时写入，不作独立真源；对账以 `gross_amount`、已结算单合计与应计台账反推 |

### 2.3 字段明细

#### 2.3.1 `rebate_contract`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | text | Y | PK |
| `code` | text | Y | 合同编号，按 `contract_type.number_range_id` |
| `contract_type_id` | text | Y | 引用类型 |
| `direction` | enum(`customer`,`supplier`) | Y | 返利方向 |
| `name` | text | Y | 合同名称 |
| `partner_id` | text | Y | 客户/供应商 id（类型由 `direction` 推导，不落库） |
| `currency` | text | Y | 合同币种 |
| `valid_from` / `valid_to` | date | Y | 有效期 |
| `settlement_basis` | enum(`invoice_date`,`actual_ship_date`,`order_date`,`requested_ship_date`) | Y | 业务量日期口径 |
| `accrual_frequency` | enum(`day`,`week`,`month`,`quarter`,`year`) | Y | 应计频率，默认 `month`；结算频率由日历行决定，不另设字段 |
| `tier_mode` | enum(`whole_band`,`progressive`) | Y | 档位算法：整单取档 / 逐档累进 |
| `achievement_mode` | enum(`retrospective`,`incremental`) | Y | 达标后：全量回算 / 仅新增业务量 |
| `partial_mode` | enum(`cumulative`,`separate`) | Y | 部分结算口径 |
| `settlement_method` | enum(`credit_note`) | Y | 约定兑现方式，默认 `credit_note`；结算单记录执行快照 |
| `accrual_basis` | enum(`invoice_date`,`receipt_date`,`actual_ship_date`,`order_date`) | N | 应计业务量日期口径；采购侧可设 `receipt_date`，为空时同 `settlement_basis` |
| `rounding_mode` | enum(`half_up`,`half_even`,`down`) | Y | 取整方式，默认 `half_up` |
| `rounding_scale` | int | Y | 取整小数位，默认 2 |
| `approval_required` | bool | Y | 是否需要审批，创建时由类型下沉 |
| `approval_threshold` | decimal | N | 单级金额阈值；结算净额超阈值需审批，为空表示不按金额限制 |
| `status` | enum(`draft`,`approved`,`released`,`locked`,`closed`,`expired`,`cancelled`) | Y | 状态 |
| `version` | int | Y | 版本号，默认 1 |
| `parent_contract_id` | text | N | 扩展来源合同 |
| `owner_id` | text | N | 负责人 |
| `approved_by` / `approved_at` | text / datetime | N | 审批留痕 |
| `remark` | text | N | 备注 |

#### 2.3.2 `rebate_contract_type`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` / `code` / `name` | text | 主键、编码、名称 |
| `direction` | enum | 适用方向 |
| `number_range_id` | text | 编号规则 |
| `default_currency` | text | 默认币种 |
| `default_settlement_basis` | enum | 默认日期口径 |
| `default_tier_mode` | enum | 默认档位算法 |
| `default_partial_mode` | enum | 默认部分结算口径 |
| `default_accrual_frequency` | enum | 默认应计频率 |
| `default_settlement_method` | enum | 默认兑现方式 |
| `default_accrual_basis` | enum | 默认应计日期口径 |
| `default_rounding_mode` / `default_rounding_scale` | enum / int | 默认取整方式与小数位 |
| `allowed_condition_types` | json | 允许的 `rate_type` 编码列表 |
| `approval_required` | bool | 合同是否需审批 |
| `approval_threshold` | decimal | 单级金额阈值；为空表示不按金额限制 |
| `allow_negative_rebate` | bool | 退货/贷项是否按负数冲减业务量，默认 true |
| `allow_clawback` | bool | 是否允许负结算生成借项，默认 true |
| `settlement_doc_type` | text | 结算单据类型 |
| `calendar_template` | json | 结算日历模板 |
| `status` | enum(`draft`,`active`,`inactive`) | 状态 |

> `default_*` 仅在合同创建时下沉为合同字段；运行时一律读合同自身字段，**不回读类型默认值**，修改类型默认值不影响已创建合同。

#### 2.3.3 `rebate_eligibility`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` / `contract_id` | text | 主键、合同 |
| `seq` | int | 规则序号 |
| `match_level` | enum(`item`,`category`,`all`) | 匹配层级 |
| `key_schema_id` | text | 复用键表（伙伴/商品/区域等维度） |
| `match_values` | json | 具体键值 |
| `include_exclude` | enum(`include`,`exclude`) | 含/排除 |
| `amount_basis` | enum(`net_value`,`list_value`,`quantity`,`weight`,`volume`) | 业务量口径 |
| `uom` | text | 计量单位 |
| `uom_factor` | decimal | 换算系数 |
| `date_basis_override` | enum / null | 覆盖合同的日期口径 |
| `priority` | int | 同层级优先级 |
| `status` | enum(`active`,`inactive`) | 状态 |

#### 2.3.4 `rebate_condition`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` / `contract_id` | text | 主键、合同 |
| `role` | enum(`settlement`,`accrual`) | 结算条件 / 应计条件 |
| `rate_type_id` | text | 复用费率类型（如返利、应计） |
| `rate_record_id` | text | 复用费率记录（含 `scale[]`） |
| `estimate_rate` / `estimate_type` | decimal / enum | 应计估算率与类型 |
| `tax_inclusive` | bool | 返利金额是否含税，默认 false；首期仅支持 false |
| `valid_from` / `valid_to` | date | 条件有效期 |
| `status` | enum(`active`,`inactive`) | 状态 |

> 计算类型（percent / amount）以 `rate_type` 为唯一真源；阶梯语义以合同 `tier_mode` 为唯一真源。条件行**不重复声明** `calc_type` 与 `scale_mode`。

#### 2.3.5 `rebate_settlement_calendar`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` / `contract_id` | text | 主键、合同 |
| `seq` | int | 序号，合同内唯一 |
| `settlement_type` | enum(`delta_accrual`,`partial`,`final`,`delta`) | 结算日期类型 |
| `period_from` / `period_to` | date | 业务量区间 |
| `reference_date_type` | enum(`none`,`final`,`delta`) | delta 类的引用基准 |
| `reference_date` | date | 被引用的结算日 |
| `execution_date` | date | 批处理挑单日 |
| `status` | enum(`open`,`settled`,`skipped`,`error`) | 状态 |
| `settlement_id` | text | 成功后的结算单 |
| `remark` | text | 备注 |

#### 2.3.6 `rebate_volume_snapshot`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` / `contract_id` | text | 主键、合同（结算单经 `rebate_settlement.snapshot_id` 单向引用，本表不反向持有） |
| `contract_version` | int | 合同版本 |
| `period_from` / `period_to` | date | 快照区间 |
| `amount_basis` | enum | 业务量口径 |
| `total_volume` | decimal | 业务量总额 |
| `total_qty` | decimal | 业务量数量（按 `uom`） |
| `currency` / `uom` | text | 币种、单位 |
| `accrual_basis` / `settlement_basis` | enum | 应计与结算分别使用的日期口径（采购侧可为 receipt / invoice） |
| `exchange_rate` / `rate_date` | decimal / date | 事实行折算汇率与取数日期（审计与回放证据） |
| `fact_count` | int | 事实行数 |
| `detail_json` | json | 按商品/客户/档位的明细聚合 |
| `config_hash` | text | 资格/条件/阶梯配置哈希 |
| `computed_at` | datetime | 计算时间 |

#### 2.3.7 `rebate_accrual`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` / `contract_id` | text | 主键、合同 |
| `contract_version` | int | 合同版本 |
| `period` | text | 期间（如 `2026-12`） |
| `accrual_type` | enum(`periodic`,`delta`,`manual`,`initial`) | 计提类型 |
| `amount` | decimal | 金额，可为负 |
| `currency` | text | 币种 |
| `status` | enum(`pending`,`posted`,`reversed`,`cancelled`) | 状态；`posted` 仅表示已计入余额台账，不代表总账过账 |
| `posted_at` / `reversed_at` | datetime | 过账/冲回时间 |
| `gl_batch_id` | text | 预留：接入外部 GL 后的批次号，首期为空 |
| `settlement_id` | text | 冲销来源结算单 |
| `fact_hash` | text | 业务量指纹，用于幂等 |
| `manual_reason` / `manual_by` | text | 手工调整原因与操作人 |
| `remark` | text | 备注 |

#### 2.3.8 `rebate_settlement`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` / `code` | text | 主键、结算单号 |
| `contract_id` / `calendar_id` | text | 合同、日历行 |
| `settlement_type` | enum(`partial`,`final`,`delta`) | 结算类型 |
| `period_from` / `period_to` | date | 结算区间 |
| `contract_version` | int | 结算所依据的合同版本（必填） |
| `settlement_method` | enum(`credit_note`) | 执行快照：默认取合同，draft 可覆盖，覆盖后以本单为准 |
| `approval_required` | bool | 执行快照：取合同设置；`true` 时 `calculated` 后必须审批才能 `posted` |
| `tax_inclusive` | bool | 执行快照：默认 false；首期仅支持不含税 |
| `settlement_rate` / `rate_date` | decimal / date | 贷项币种 ≠ 合同币种时的结算日汇率与日期；同币种为空 |
| `status` | enum(`draft`,`calculated`,`approved`,`posted`,`closed`,`reversed`,`cancelled`) | 状态 |
| `gross_amount` | decimal | 本期应得 |
| `previously_settled` | decimal | 此前已结算 |
| `accrual_reversed` | decimal | 本次冲回应计 |
| `net_amount` | decimal | 本次应付 = 应得 − 已结算 |
| `currency` | text | 币种 |
| `snapshot_id` | text | 业务量快照（结算↔快照唯一关联入口） |
| `calc_result_id` | text | 可选：计算明细 |
| `credit_invoice_id` | text | 兑现贷项 |
| `attempt` | int | 运行尝试次数 |
| `approved_by` / `approved_at` | text / datetime | 审批留痕 |
| `posted_at` | datetime | 过账时间 |
| `remark` | text | 备注 |

#### 2.3.9 `rebate_settlement_line`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` / `settlement_id` | text | 主键、结算单 |
| `line_no` | int | 行号 |
| `item_id` / `category_id` | text | 商品/品类 |
| `rate_record_id` | text | 命中的费率记录 |
| `tier_from` / `tier_to` | decimal | 命中档位区间 |
| `volume_amount` / `volume_qty` | decimal | 本行业务量 |
| `rate` | decimal | 费率 |
| `amount` | decimal | 本行金额 |
| `basis` | json | 计算依据（口径、汇率、单位换算） |

### 2.4 状态机

**合同**

```
draft ──approve──▶ approved ──release──▶ released ──close──▶ closed
  │                    │                    │
  └──cancel──▶ cancelled└──cancel──▶ cancelled└──lock──▶ locked ──unlock──▶ released
released/closed ──到期作业──▶ expired
```

- 只有 `released` 参与业务量聚合与结算。
- 变更 = 新版本；已 `released` 的旧版本只读。
- 已有应计或结算的合同不可删除（`deletion_policy: restrict`）。

**应计**

```
pending ──post──▶ posted ──reverse──▶ reversed
   └──cancel──▶ cancelled
```

**结算日历行**

```
open ──settle──▶ settled
  ├──skip──▶ skipped
  └──error──▶ error ──fix──▶ open
```

**结算运行**

```
created ──check──▶ checking ──▶ checked   （检查运行不写业务表）
created ──post───▶ posting ──▶ posted
                      └──fail──▶ failed ──retry──▶ posting
```

**结算单**

```
draft ──calculate──▶ calculated ──approve──▶ approved ──post──▶ posted ──credit──▶ closed
   │                     │                        │
   └──cancel──▶ cancelled└──cancel──▶ cancelled   └──reverse(管理员)──▶ reversed
```

### 2.5 元数据声明清单

| 对象 | schema 文件 | 必须声明 |
|---|---|---|
| `rebate_contract_type` | `rebate_contract_type.yaml` | `bo_category: configuration`、`semantics.category: business_config`、`default_*`、`allow_negative_rebate / allow_clawback`、`approval_threshold`、列表/表单视图、字段权限 |
| `rebate_contract` | `rebate_contract.yaml` | 编号走 `contract_type.number_range_id`、`states/transitions`、`approve/release/lock/unlock/close/cancel/backdate` 动作、`audit`、`deletion_policy: restrict`、金额字段权限 |
| `rebate_eligibility` | `rebate_eligibility.yaml` | `relations: composition(contract)`、索引 `(contract_id, seq)`、无独立动作 |
| `rebate_condition` | `rebate_condition.yaml` | `rate_type_id / rate_record_id` 仅存 id、`role` 枚举、索引 `(contract_id, role)` |
| `rebate_settlement_calendar` | `rebate_settlement_calendar.yaml` | 唯一约束 `(contract_id, seq)`、状态机 `open/settled/skipped/error`、结算回填字段只读 |
| `rebate_volume_snapshot` | `rebate_volume_snapshot.yaml` | 只读对象、无动作、索引 `(contract_id, period_to)`、`detail_json` 标记审计用途、`exchange_rate / rate_date / accrual_basis / settlement_basis` 只读 |
| `rebate_accrual` | `rebate_accrual.yaml` | `states`（含 `cancelled`）、唯一 `(contract_id, period, accrual_type, contract_version)`、幂等键 `fact_hash`、金额字段权限 |
| `rebate_settlement_run` | `rebate_settlement_run.yaml` | `sub_category: process_instance`、`action_runtime` 异步 `check/post/retry`、审计 |
| `rebate_settlement` | `rebate_settlement.yaml` | `number_range`、`states/transitions`、`doc_effect: posting/reversal`、`calculate/approve/post/reverse` 动作、金额与审批字段权限 |
| `rebate_settlement_line` | `rebate_settlement_line.yaml` | `business_document_line`、随头 `composition`（仅 draft 级联）、无独立动作 |

**元数据驱动红线**：

- 枚举统一登记 `meta/core/models_enums.py`，YAML 只引用枚举名，服务层不得写裸字符串。
- 状态迁移只在 YAML 声明；服务通过动作处理器迁移，禁止直接 UPDATE `status`。
- `calculate / post / reverse / retry` 全部声明为动作，异步由 `action_runtime` 决定；幂等键固定为 `(contract_id, period, calendar_id)`。
- 结算过账/冲回走 `doc_effect`，参照 `grir_accrual_run` 的「分录原语不落表 + 次期负数批次」，不新建凭证表。
- 合同编号、结算单编号分别走各自 `number_range`；金额、费率、审批字段配置字段级权限。
- 派生金额不建存储列；列表/详情视图只读展示，写操作只允许出现在动作入口。
- 新 schema 合入前必须通过元数据校验（schema lint），并补齐中英文标签、菜单与权限资源。

---

## 3. 计算逻辑

### 3.1 业务量聚合

```
V(period) = Σ fact.volume
  where fact.date ∈ [period_from, period_to]
    and fact.status ∈ {posted, invoiced}
    and matches eligibility（伙伴 / 商品 / 品类 / 区域 / 含排除）
    and 同一事实行只计一次（按 fact_id 去重）

volume = switch(amount_basis)
  net_value  → Σ(line.net_amount − tax)
  list_value → Σ(line.qty × list_price)
  quantity   → Σ(line.base_qty 换算到合同 uom)
  weight     → Σ(line.qty × weight_factor)
  volume     → Σ(line.qty × volume_factor)
```

- 日期口径默认 `invoice_date`，可按资格行覆盖；采购侧允许 `receipt_date` 作为应计口径（见 §3.8）。
- 多币种按**事实行日期汇率**折合同币种，汇率与取数日期写入快照；贷项默认用合同币种，不二次换算。
- 贷项/退货按**负数冲减**业务量（`rebate_contract_type.allow_negative_rebate`，默认 true）；返利自身贷项不得回流。
- 聚合是纯读操作，无副作用。

### 3.2 档位与三组语义

三组语义必须正交，不得混为一个枚举：

| 语义 | 取值 | 回答的问题 |
|---|---|---|
| `tier_mode` | `whole_band` / `progressive` | 档位金额怎么乘 |
| `achievement_mode` | `retrospective` / `incremental` | 达标后历史业务量怎么办 |
| `partial_mode` | `cumulative` / `separate` | 部分结算按全期还是当期 |

计算：

```
tier = locate(scales, V)          # from ≤ V < to，末档开口
earned =
  whole_band   → V × rate(tier)
  progressive  → Σ(segment_volume × segment_rate)

achievement_mode:
  retrospective → 达标后对 [合同开始, t] 全部合格业务量按当前档位重算
  incremental   → 仅对达标后新增业务量按更高档，历史不追溯
```

校验：

- 首档 `from = 0`；
- 档位连续断点（上一档 `to = 下一档 from`）；
- 末档 `to` 为空（开口）；
- 同档位不得重叠。

### 3.3 部分结算

```
cumulative:
  earned_k  = R(V[contract_start .. t_k])
  payable_k = earned_k − Σ已结算

separate:
  earned_k  = R(V[period_k] only)
  payable_k = earned_k
```

- `cumulative` 下，追溯新增的事实/条件变更自动进入下一次部分结算，**不重开已结算单**。
- `separate` 下，每次只按当期业务量定位档位；全期口径留给最终结算。

### 3.4 应计

```
accrual_target = earned_to_date − accrued_to_date
periodic       = estimate_rate × period_volume
```

- 计提只记**差额**（delta accrual），保证余额准确。
- `period` 的粒度与编码由合同 `accrual_frequency` 决定（日 / 周 / 月 / 季 / 年），上文公式中的 `period_volume` 即该粒度内的业务量；应计频率与结算频率互不影响。
- 期末冲回可配：`period_end_reverse = true` 时，未结算应计在期末反向过账。
- 应计允许负数（红字冲减），不允许直接改历史已过账记录。
- 估算应计（`periodic = estimate_rate × period_volume`）与结算实算的差额，归入**下一次应计补差（`accrual_type = delta`）**；最终结算时统一冲回未结算应计余额，不追改历史应计行。

### 3.5 最终结算

```
earned_final = R(V[contract_start .. contract_end])
net          = earned_final − Σ partial settled
```

步骤固定：

1. 冻结全期快照；
2. 冲回尚未结算的应计余额；
3. 全期整体重算（含 scales）；
4. 生成最终结算单；
5. 合同置 `closed`（可配）。

### 3.6 差额结算

```
delta = R(V_corrected) − R(V_original)
```

- 必须引用已完成的 `final` 或 `delta` 结算单；
- 生成新的差额结算单，不修改原结算单；
- `delta < 0` 时生成借项（clawback），是否允许由合同类型配置。

### 3.7 精度与舍入

- 内部金额 `Decimal`，保留 6 位；输出 2 位。
- 舍入 `ROUND_HALF_UP`；币种小数位可配。
- 多行分摊尾差用**最大余数法**，确保行合计 = 单头金额。

### 3.8 采购侧两段口径（P2）

```
应计：V_accrual(period) = 收货/退货事实行（receipt_date）按合同币种折算
结算：V_settlement(t)   = 供应商发票/贷项事实行（invoice_date）按合同币种折算
```

- `rebate_contract.accrual_basis` 默认取 `settlement_basis`；采购侧建议 `accrual_basis = receipt_date`、`settlement_basis = invoice_date`。
- 两段口径分别写入快照 `accrual_basis / settlement_basis`，允许口径差异导致应计与结算金额不同，差额在结算时统一冲回。
- 首期仅客户返利（`direction = customer`），采购侧随 M3 启用；字段与快照结构预先保留。

---

## 4. 功能需求（FR）

> **优先级约定**：Must = P1–P2（本期必须）；Should = P3；Could = P4（可后置）。
> **通用护栏**：① 已开票/已过账事实只读；② 重算须显式触发且留痕；③ 结算必须引用快照与合同版本。

### FR-001 返利合同（计划对象）

- **Description**：系统 MUST 提供 `rebate_contract`，承载伙伴、有效期、币种、日期口径、应计频率、兑现方式、档位算法、达标语义、部分结算口径与状态。
- **Acceptance Criteria**：
  - 合同按 `master_data` 建模，**不挂 `doc_flow`、不参与单据链**；
  - 必填 `contract_type_id / partner_id / currency / valid_from / valid_to`；
  - `accrual_frequency` 默认 `month`，仅决定计提周期；结算节奏由结算日历行决定，合同不另设结算频率字段；
  - `settlement_method` 首期约定为 `credit_note`；结算单同名字段为执行快照，draft 时可覆盖；
  - `approval_required / approval_threshold` 由类型下沉，合同可覆盖；取整用 `rounding_mode / rounding_scale`，默认 `half_up / 2`；
  - 只有 `status = released` 参与业务量聚合与结算；
  - 合同变更生成新版本，旧版本只读；已产生应计/结算的版本不可改；
  - 已有应计或结算的合同不可删除（`restrict`）；
  - 同伙伴、同类型、有效期重叠 SHOULD 告警（可配置为阻断）。
- **Priority**：Must
- **Type Mapping**：Solution / Functional
- **Source**：SAP Condition Contract；Fusion Program

### FR-002 合同类型（配置对象）

- **Description**：系统 MUST 提供 `rebate_contract_type`，作为合同模板，控制编号、默认币种、日期口径、默认应计频率、默认兑现方式、允许条件类型、审批要求、结算单据类型与日历模板。
- **Acceptance Criteria**：
  - 类型为可维护配置对象，**自建即生效，改配置不改代码**；
  - 合同创建时必选类型，`default_currency / default_accrual_frequency / default_settlement_method / default_*` 等默认值由类型下沉；
  - `default_*` **仅创建时下沉**，运行时不再回读类型；合同字段为唯一真源；
  - 被合同引用时不可删除（`restrict`）。
- **Priority**：Must
- **Type Mapping**：Solution / Functional
- **Source**：Fusion Program Type；SAP Contract Type

### FR-003 资格与业务量选择

- **Description**：系统 MUST 提供 `rebate_eligibility`，用多规则表达「哪些事实行计入业务量」，并复用 `key_schema` 作为匹配键。
- **Acceptance Criteria**：
  - 支持 `match_level ∈ {item, category, all}`，优先级 **item > category（层级最深） > all**；同层级按 `priority` 取首个命中；
  - 支持 `include / exclude`；
  - 支持 `amount_basis ∈ {net_value, list_value, quantity, weight, volume}` 与 UoM 换算；
  - 支持按资格行覆盖合同的日期口径；
  - **不得重复定义字段目录**；匹配维度一律引用 `key_schema`；
  - 未命中资格的事实行不参与业务量。
- **Priority**：Must
- **Type Mapping**：Solution / Functional
- **Source**：Fusion Product Rule；SAP Business Volume Selection

### FR-004 返利条件与阶梯

- **Description**：系统 MUST 提供 `rebate_condition`，以「结算条件 + 应计条件」两类角色承载费率与阶梯，率与阶梯复用 `rate_type` / `rate_record`。
- **Acceptance Criteria**：
  - `role ∈ {settlement, accrual}`；同一合同可各有多条；
  - `rate_record` 提供 `scale[]`，**不新建 tier 表**；
  - 计算类型以 `rate_type` 为唯一真源；阶梯语义以合同 `tier_mode` 为唯一真源，条件行不重复声明；
  - 校验：首档 `from = 0`、档位连续、末档开口、不得重叠；
  - 应计估算率可独立于结算费率配置；
  - `tax_inclusive` 默认 `false`，首期仅支持 `false`；税码/税额不在此声明，统一由开票域贷项决定；
  - 取整由合同 `rounding_mode / rounding_scale` 决定，条件行不重复声明；
  - 条件变更走合同新版本，不改历史版本。
- **Priority**：Must
- **Type Mapping**：Solution / Functional
- **Source**：定价引擎 Spec FR-001/FR-009；SAP 条件技术

### FR-005 结算日历

- **Description**：系统 MUST 提供 `rebate_settlement_calendar`，按行安排 `delta_accrual / partial / final / delta` 四类结算。
- **Acceptance Criteria**：
  - `settlement_type` 四类齐备；
  - `partial` 必须有 `period_from / period_to`；
  - `delta` 必须引用已完成的 `final` 或更晚的 `delta`（`reference_date_type` + `reference_date`）；
  - `(contract_id, seq)` 唯一；
  - `execution_date` 供批处理挑单；
  - **结算节奏只由日历行决定**：应计频率（`accrual_frequency`）只影响计提周期，不改变日历行的结算频率与挑单顺序；
  - 已 `settled` 的日历行不可修改，调整走新行或合同新版本。
- **Priority**：Must（P2）
- **Type Mapping**：Solution / Functional
- **Source**：SAP Settlement Calendar

### FR-006 业务量聚合

- **Description**：系统 MUST 能从已开票/已过账事实行按合同口径实时聚合业务量。
- **Acceptance Criteria**：
  - 只读事实源，**不得写回原单据**；
  - 状态过滤 `posted / invoiced`；
  - 支持五种 `amount_basis`；
  - 支持多币种折算（默认事实行日期汇率）；
  - 贷项/退货默认负数冲减业务量（可配关闭）；
  - 返利自身生成的贷项**不得回流计入业务量**（按 `credit_invoice_id` / `doc_flow` 排除）；
  - 同一 `fact_id` 只计一次，聚合结果可复现；
  - 聚合查询必须有索引支撑，性能目标见 NFR-004。
- **Priority**：Must
- **Type Mapping**：Solution / Functional
- **Source**：SAP 业务量视图实时聚合；Fusion 交易导入

### FR-007 业务量快照

- **Description**：系统 MUST 在每次结算时冻结业务量快照，作为结算单的唯一依据与回放证据。
- **Acceptance Criteria**：
  - 快照含区间、口径、总额、数量、币种、单位、事实行数、明细聚合、配置哈希、合同版本；另存 `accrual_basis / settlement_basis / exchange_rate / rate_date`；
  - 快照创建后只读，不随事实变化；
  - 结算单必须引用快照；**无快照禁止结算**；
  - 快照可支撑「合同 → 结算单 → 明细」逐层下钻。
- **Priority**：Must
- **Type Mapping**：Solution / Functional
- **Source**：本 spec §3.1；SAP 结算时不落索引表的设计取舍

### FR-008 应计台账

- **Description**：系统 MUST 提供 `rebate_accrual` 余额台账，支持周期计提、差额补记、手工调整、期初余额与冲回。
- **Acceptance Criteria**：
  - `accrual_type ∈ {periodic, delta, manual, initial}`；
  - 计提只记 `应得 − 已计提` 的差额，重复运行不重复计提；
  - 幂等键 `(contract_id, period, accrual_type, contract_version)`；
  - 状态 `pending → posted → reversed`；`cancelled` 用于未过账即作废（`posted` 仅表示已计入余额台账，不代表总账过账）；
  - 期末冲回可配；
  - 应计允许负数；
  - 已过账记录不可改，只能反向冲销。
- **Priority**：Must
- **Type Mapping**：Solution / Functional
- **Source**：SAP Delta Accrual / Accrual Reversal；Fusion Accrual

### FR-009 结算运行

- **Description**：系统 MUST 提供结算运行，区分「检查运行」与「正式运行」。
- **Acceptance Criteria**：
  - 检查运行**不得写业务表**（仅日志/临时结果）；
  - 正式运行按 `execution_date` 挑日历行，生成结算单；
  - 合同级并发锁，防重复结算；
  - 运行幂等键 `(contract_id, calendar_id, attempt)`；
  - 失败可重试，已成功的日历行不得重复结算；
  - 逐行返回 `success / skipped / error` 与原因。
- **Priority**：Must（P2）
- **Type Mapping**：Solution / Functional
- **Source**：SAP Settlement Run（Check / Live）

### FR-010 结算单与结算行

- **Description**：系统 MUST 提供 `rebate_settlement`（document 型）与 `rebate_settlement_line`，独立完成返利计算。
- **Acceptance Criteria**：
  - 结算单**不产出 `pricing_result`**；首期用内置公式，`calc_result_id` 可选；
  - 行按商品/档位拆分，含业务量、费率、金额、依据；
  - 单头金额满足：`net_amount = gross_amount − previously_settled`；
  - 状态机完整，`posted` 后不可改；
  - 审批可配：`contract_type.approval_required` 为开关，`approval_threshold` 为单级金额阈值；净额超阈值时必须 `approve` 才能 `post`；
  - 金额按合同 `rounding_mode / rounding_scale` 取整，行合计与单头差额用最大余数法分摊；
  - 更正只能新建差额结算单，不原地改；
  - 结算单可回放：合同版本 + 快照 + 条件 + 档位 + 行明细。
- **Priority**：Must（P2）
- **Type Mapping**：Solution / Functional
- **Source**：SAP Settlement Document；Fusion Claim/Settlement

### FR-011 部分结算两口径

- **Description**：系统 MUST 支持 `cumulative` 与 `separate` 两种部分结算口径。
- **Acceptance Criteria**：
  - `cumulative`：`payable = R(V[合同开始..t]) − 已结算`；
  - `separate`：`payable = R(V[当期])`；
  - 两种口径均必须落快照；
  - 追溯新增事实在 `cumulative` 下自动进入下一次部分结算，不重开已结算单；
  - 部分结算不得覆盖已完成的 `final` 期间。
- **Priority**：Must（P2）
- **Type Mapping**：Solution / Functional
- **Source**：SAP 累计式/单独式部分结算

### FR-012 最终结算与差额结算

- **Description**：系统 MUST 支持最终结算与最终结算后的差额更正。
- **Acceptance Criteria**：
  - 最终结算先冲回未结算应计，再按全期整体重算；
  - `net = earned_final − Σ partial settled`；
  - 同一合同最终结算只能成功一次（可配多次 final）；
  - `delta` 必须引用已完成的 `final / delta`，计算 `R(V_corrected) − R(V_original)`；
  - 负差额可生成借项（clawback），由 `rebate_contract_type.allow_clawback` 控制，默认 `true`；借项必须审批；
  - 合同追溯变更只允许通过 `backdate` 动作重算**未结算期间**；已结算期间只能生成 `delta`；
  - 最终结算完成后合同可自动 `closed`。
- **Priority**：Must（P2）
- **Type Mapping**：Solution / Functional
- **Source**：SAP Final / Delta Settlement

### FR-013 兑现为贷项

- **Description**：系统 MUST 把结算单净额兑现为开票域贷项，并以引用字段记录结算单与贷项的单据链。
- **Acceptance Criteria**：
  - **首期仅支持 `settlement_method = credit_note`**；非贷项方式（`AP_OFFSET / CASH / FREE_GOODS`）为 P2，未实现前不得出现在可选项；
  - 复用 `customer_invoice` 贷项，支持 `on-account / on-invoice`；
  - 贷项金额 = 结算单 `net_amount`，币种一致；结算净额为**不含税**金额，税额由贷项按开票域税规则计算；
  - 贷项币种 ≠ 合同币种时，按结算日汇率换算并记录 `settlement_rate / rate_date`；同币种为空；
  - 以 `fulfillment_doc_type / fulfillment_doc_id` + `credit_invoice_id` 记录 `rebate_settlement → customer_invoice` 的引用事实（on-account 贷项允许无来源单据），不写入数量型 `doc_flow` 边；
  - 兑现失败可重试，结算单保持 `posted` 待兑现；
  - 兑现成功后结算单置 `closed`；
  - 不新建第二种贷项单据，不改开票域规则。

> 单据链口径：数量型 `doc_flow` 仅承载行级数量流转（对齐 SAP `VBFA` + `RFMNG`）；财务引用对齐 SAP `BKPF.AWTYP/AWKEY`、NetSuite 事务链接、Oracle claim → credit memo 的参考键模式。跨数量流与财务引用的统一血缘视图为后续演进项，不在 P2 范围。
- **Priority**：Must（P2）
- **Type Mapping**：Solution / Functional
- **Source**：Fusion AutoInvoice 贷项；平台 `customer_invoice` S8 Wave C

### FR-014 手工调整

- **Description**：系统 MUST 支持补漏、冲错、期初余额三类手工调整，落 `rebate_accrual`。
- **Acceptance Criteria**：
  - `accrual_type = manual / initial`，金额可正可负；
  - 必填原因与操作人；
  - 只能调整应计余额，不能修改已结算金额；
  - 需独立权限与审计留痕；
  - 不得借道 `adjustment` 生成第二套冲销。
- **Priority**：Must
- **Type Mapping**：Solution / Functional
- **Source**：Fusion Manual Adjustment

### FR-015 采购侧对称

- **Description**：系统 SHOULD 用同一套对象支持供应商返利，仅切换方向、事实源与结算单据类型。
- **Acceptance Criteria**：
  - `direction = supplier`；
  - 事实源改为收货或供应商发票（可配）；
  - 结算生成供应商借项/贷项（AP 侧）；
  - 与销售侧共用合同、资格、条件、日历、应计、结算对象与算法。
- **Priority**：Should（P3）
- **Type Mapping**：Solution / Functional
- **Source**：SAP 采购返利 `0PC1`；Fusion Supplier Channel Management

### FR-016 可解释回放

- **Description**：系统 MUST 支持任一结算单从结果回放到依据。
- **Acceptance Criteria**：
  - 可查看：合同版本、快照、资格规则、条件与档位、业务量明细、计算步骤；
  - 快照 + `config_hash` 保证同配置可复现；
  - 不允许只显示结果不显示依据；
  - 回放为只读，不触发重算。
- **Priority**：Must
- **Type Mapping**：Solution / Functional
- **Source**：定价引擎 Spec FR-010

### FR-017 边界登记

- **Description**：系统 MUST 在数据与代码层登记返利域边界，防止能力重复建设。
- **Acceptance Criteria**：
  - 不新建 `rebate_tier`（复用 `rate_record.scale[]`）；
  - 不新建 `pricing_result`；
  - `adjustment.rebate_settlement` 不参与新主链路，仅保留历史/手工会计入口；
  - 不做扣款/争议、预算控制、渠道库存、促销优化；
  - 首期不接 CSV 自由导入，只用内部事实源。
- **Priority**：Must
- **Type Mapping**：Solution / Functional
- **Source**：定价引擎 Spec FR-018；本 spec §1.2

---

## 5. 非功能需求（NFR）

| ID | 需求 | 验收口径 |
|---|---|---|
| NFR-001 | 幂等 | 同一 `(contract, calendar, attempt)` 与 `(contract, period, accrual_type, version)` 重复执行不产生重复记录 |
| NFR-002 | 并发 | 合同级锁；同一合同同一时刻只允许一个正式结算运行 |
| NFR-003 | 精度 | 内部 Decimal 6 位，输出 2 位；行合计 = 单头金额（最大余数法） |
| NFR-004 | 性能 | 单合同 10 万事实行聚合 P95 ≤ 5s；批量结算 ≥ 1,000 合同/小时；超限自动转异步 `rebate_settlement_run`（目标值，压测后校准） |
| NFR-005 | 可回放 | 任一结算单可凭快照 + `config_hash` + 合同版本复现 |
| NFR-006 | 权限 | 合同编辑、审批、结算执行、过账四类权限分离 |
| NFR-007 | 审计 | 合同、条件、应计、结算、兑现全链路 `audit_aspect` |
| NFR-008 | 可配置 | 新增合同类型/条件类型/日历模板不改代码 |
| NFR-009 | 确定性 | 给定事实与配置，聚合与计算结果确定且可重复 |

---

## 6. 外部接口需求（IF）

| ID | 接口 | 说明 |
|---|---|---|
| IF-001 | 事实源 | 已开票/已过账的销售发票行；采购侧为收货/供应商发票行 |
| IF-002 | 配置载体 | `rate_type` / `rate_record` / `key_schema`（定价引擎） |
| IF-003 | 计算载体 | 首期内置公式；P3 可切 `calc_procedure`（可选） |
| IF-004 | 贷项 | `customer_invoice` 贷项（on-account / on-invoice） |
| IF-005 | 单据链 | `doc_flow`：结算单 → 贷项 |
| IF-006 | 审批 | 复用平台审批/权限体系 |
| IF-007 | 编号 | 复用平台编号规则（`number_range`） |
| IF-008 | 汇率 | 复用平台汇率主数据，按事实行日期取数 |
| IF-009 | 报表/导出 | 业务量、应计余额、结算明细、合同台账 |

---

## 7. 过渡 / 迁移需求（TR）

| ID | 需求 |
|---|---|
| TR-001 | 本域为新域，无存量返利合同，无需数据迁移 |
| TR-002 | 历史 `adjustment.rebate_settlement` 手工记录保留只读，不迁移为合同；报表标注「历史手工返利」 |
| TR-003 | 表结构由 YAML 声明经 schema 生成器产出，不手写 DDL |
| TR-004 | 初始化至少一套合同类型（销售返利）与示例条件/日历模板 |

---

## 8. 约束、假设与红线

**约束**

- 平台约定：主数据引用不建 DB 外键；聚合内部（contract → 明细）建外键。
- 金额一律 `Decimal`；日期一律业务日期，不含时区。
- 所有写操作走审计；软删除遵循平台 `deletion_policy`。

**假设**

- 事实行在开票/过账后不可变；更正通过贷项/退货产生新事实。
- 合同币种与事实币种可不同，需汇率换算。
- 首期只做客户返利，采购侧后置。

**红线**

1. 不得写回或隐式重算已开票/已过账事实。
2. 不得对已结算期间原地重算，只能差额结算。
3. 不得无快照结算。
4. 不得让返利产出 `pricing_result`。
5. 不得建立第二套冲销（`adjustment` 不参与主链路）。
6. 结算净额不得超过「全期应得 − 已结算」（除非显式配置 clawback）。
7. 返利自身贷项不得回流计入业务量；聚合必须排除返利兑现单据。
8. 不得在返利域重复定义税码/税率/税额规则；一律继承开票域 `customer_invoice` 贷项。

---

## 9. 优先级与里程碑

| 里程碑 | 范围 | 验收场景 |
|---|---|---|
| **M1 应计闭环** | FR-001 ~ FR-008、FR-014、FR-016 | 3 张发票 100/200/300，档位 0–500 为 1%、500+ 为 2%，`whole_band + retrospective`：V=600 → 应得 12；1 月 V=300 → 计提 3；2 月 V=600 → 补提 9；重跑不重复；期末冲回后余额为 0；另验「按周计提、按月结算」频率解耦、退货默认负数冲减、取整配置生效 |
| **M2 结算闭环** | FR-005、FR-009 ~ FR-013 | `cumulative`：300 结 3、600 结 9、最终结 0；`separate`：两期各 3、最终补 6；最终结算冲回应计；贷项金额 = 净额；重跑幂等；`credit_note` 生成贷项；另验审批阈值拦截、负结算生成借项、`backdate` 只重算未结期间 |
| **M3 采购侧与报表** | FR-015、FR-017、IF-009 | 供应商返利同构跑通；应计取收货、结算取发票，两段口径差额可回放；业务量/应计/结算三张报表可下钻；回放可复现 |

---

## 10. TBD / 开放问题

> 2026-12-02 已确认：TBD-1 ~ TBD-13 按下列口径执行（TBD-2 ~ TBD-10 采纳[研究稿 §13](../../specs/research-rebate-landscape-2026-12-02.md)建议）。

| ID | 问题 | 已确认口径 / 当前默认 | 需谁拍板 |
|---|---|---|---|
| TBD-1 | 同一事实行命中多个合同：叠加 / 取优 / 互斥（原 TBD-14 并入） | 首期 `EXCLUSIVE` + 重叠告警；P2 支持 `STACK / BEST_DEAL`，合同加 `rebate_group_code / calc_strategy / priority` | 业务 |
| TBD-2 | 多币种折算时点 | 已确认：业务量/应计按事实行日期汇率，快照存 `exchange_rate / rate_date`；贷项默认合同币种不二次换算，跨币种按结算日汇率并记录 `settlement_rate / rate_date`；P2 合同级 `conversion_date_type`（document/posting/settlement/fixed）已细化，见执行计划 §9.2 | 财务 |
| TBD-3 | 退货/贷项是否冲减业务量 | 已确认：负数冲减，`rebate_contract_type.allow_negative_rebate` 默认 `true` | 业务 |
| TBD-4 | 合同追溯变更影响范围 | 已确认：默认只进下一次结算；新增 `backdate` 动作仅重算未结算期间，需审批与审计，已结期间只能 delta | 业务 |
| TBD-5 | 审批阈值与层级 | 已确认：`approval_required` + 单级 `approval_threshold`（类型下沉、合同可覆盖）；P2 接平台多级审批矩阵（`approval_policies` 唯一真源，默认业务负责人→财务，金额三档），已细化见执行计划 §9.1 | 财务 |
| TBD-6 | 性能目标量化 | 已确认：单合同 10 万事实行 P95 ≤ 5s；批量结算 ≥ 1,000 合同/小时；超限自动转异步 | 技术 |
| TBD-7 | 结算计算用内置公式还是 `calc_procedure` | 已确认：首期配置化内置（`rate_type + tier_mode + rounding_*`），不新增 `calc_method`；P3 切 `calc_procedure`，输出契约不变 | 技术 |
| TBD-8 | 负结算（clawback）是否允许 | 已确认：允许，`allow_clawback` 默认 `true`，`delta < 0` 生成借项且需审批 | 财务 |
| TBD-9 | 返利贷项的税处理 | 已确认：结算恒输出 `net/tax/gross` 三元组并落 `tax_amount`；`is_tax_inclusive` 只决定业务量基数（净额/含税额）；税码优先原发票行→合同默认→手工并记录 `tax_source`；贷项继承原发票税率、价税分离；已细化见执行计划 §9.3 | 财务 |
| TBD-10 | 采购侧事实源：收货 vs 供应商发票 | 已确认：应计用收货（`receipt_date`）、结算用供应商发票（`invoice_date`），快照双 basis；首期客户侧，采购侧 M3 | 业务 |
| TBD-11 | 应计频率与结算频率是否解耦（D365 provision/claim、Salesforce Accrual/Payout） | 已确认：合同加 `accrual_frequency`（默认月），复用同一结算日历；P2 独立应计日历（`rebate_accrual_calendar`，按频率生成期间行、任务按 `execution_date` 挑单），已细化见执行计划 §9.6 | 业务 / 财务 |
| TBD-12 | 应计是否过账总账（D365/NetSuite/PeopleSoft 过账 vs 本 spec 余额台账） | 已确认：首期不过账；P2 沿用 GR/IR 暂估模式（分录原语不落表、次期负数批次冲回），科目由 `control_parameter` 配置、开关默认关、`gl_batch_id` 回写，已细化见执行计划 §9.5 | 财务 |
| TBD-13 | 兑现形态是否只做贷项（D365 物料、金蝶冲抵/现金/赠品） | 已确认：首期仅 `CREDIT_NOTE`；P2 扩 `AP_OFFSET / CASH`（按 `direction` 约束组合，`fulfillment_doc_type/id` 通用引用），`FREE_GOODS` 列为后续实物兑现扩展点；已细化见执行计划 §9.4 | 业务 |

> TBD-1 与 TBD-14 语义重复，已合并为 TBD-1；四个 TBD 的竞品取证与建议见[研究稿 §12](../../specs/research-rebate-landscape-2026-12-02.md)。
> TBD-2 ~ TBD-10 的竞品取证与建议见[研究稿 §13](../../specs/research-rebate-landscape-2026-12-02.md)；已按建议采纳并落字段（v0.7）。

---

## 11. 边界登记（明确不做）

- 扣款/争议管理（Deductions / Dispute）：独立域，不在本 spec。
- 返利预算、费用上限、超付阈值（pay-over-earnings）：P3 之后再评估。
- 渠道库存、sell-through、sell-in 数据接入。
- 促销优化、返利方案推荐。
- CSV 自由格式交易导入。
- 多级分销/合作伙伴分层返利。

---

## CHANGELOG

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-02 | v0.7 | 采纳研究稿 §13 建议并落字段/动作/需求：合同加 `accrual_basis / rounding_* / approval_*`，类型加 `allow_negative_rebate / allow_clawback / approval_threshold / default_*`，条件加 `tax_inclusive`，快照加汇率与双 basis，结算加审批快照与结算汇率；新增 §3.8 采购两段口径与 `backdate` 动作；NFR-004 量化吞吐；§8 补税务红线；TBD-2~10 全部确认 |
| 2026-12-02 | v0.6 | 补 TBD-2 ~ TBD-10 竞品取证与建议索引（研究稿 §13）；TBD 口径未变更，确认前仍按当前默认执行 |
| 2026-12-02 | v0.5 | FR 段与 v0.4 决策同步：FR-001 补 `accrual_frequency / settlement_method` 与频率职责边界，FR-002 补 `default_*` 创建时下沉，FR-005 声明结算节奏只由日历行决定，FR-008 补 `cancelled`，FR-013 限定首期仅贷项；§3.4 补 `period` 随频率泛化；M1/M2 验收补频率解耦与 `credit_note` 用例 |
| 2026-12-02 | v0.4 | 确认 TBD-1/11~13 并落字段：合同加 `accrual_frequency / settlement_method`，类型加对应默认值，应计补 `cancelled / gl_batch_id`；新增 §1.7 元数据驱动审视与 §2.5 声明清单；修正 BO 分类配对、`period` 编码与应计状态语义 |
| 2026-12-02 | v0.3 | TBD 专项取证：TBD-11 建议加 `accrual_frequency`、TBD-12 采用 GR/IR 暂估原语不过账、TBD-13 首期仅贷项、TBD-14 并入 TBD-1 并给出 EXCLUSIVE→STACK/BEST_DEAL 路径 |
| 2026-12-02 | v0.2 | 新增 §1.5 竞品对照（7 家头部产品）与 §1.6 单一事实规范审视；SSOT 修正：删 `partner_type / calc_type / scale_mode`，补结算单 `contract_version`，声明快照/日历单向真源与派生金额；补应计估算差额归属、返利贷项不回流红线；登记 TBD-11 ~ TBD-14 |
| 2026-12-02 | v0.1 | 首版：对象/关系/流程/逻辑/FR/NFR/IF/TR/里程碑/TBD |