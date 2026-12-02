# 头部 ERP/CRM 返利能力横向研究（2026-12-02）

> 目的：在 Oracle Fusion 研究之外，补齐 Microsoft、Salesforce、NetSuite、PeopleSoft、Vistex、Epicor/Infor、金蝶/用友的返利能力事实，用于校验本平台返利域规格（[返利域 Spec](../superpowers/specs/2026-12-02-rebate-domain-spec.md)）的定位与缺口。
> 范围：客户返利（卖方向）为主，兼顾供应商返利（买方向）；只覆盖「协议 → 业务量 → 应计 → 结算 → 兑现」链路，不含促销优化、渠道库存、扣款争议。
> 来源口径：优先厂商官方文档/帮助中心；官方页面因鉴权或 JS 渲染无法直读时，用官方文档标题、官方培训模块与产品数据模型文档交叉取证。标注 **【确定】/【基本确定】/【未找到】** 区分证据强度。

---

## 0. 结论先行

1. **头部产品的返利域都在「结算/返利管理」模块，不在定价引擎内**：D365 是 Rebate management，Salesforce 是 Rebate Management（含 Data 360 计算），NetSuite 是 Rebates and Trade Promotions SuiteApp，PeopleSoft 是 Purchasing 的 Vendor Rebate Agreements【确定】。
2. **协议（Program/Deal/Agreement）是计划对象，不是单据**；单据只出现在结算与兑现环节【确定】。这与本 spec「合同 = `master_data`、结算单 = `document`」一致。
3. **应计频率与结算频率被显式解耦**：D365 的 provision（计提）与 claim（索赔）频率可不同；Salesforce Advanced 版区分 `Accrual Frequency` 与 `Payout Frequency`【确定】。这是本 spec 目前最大的缺失。
4. **应计是否过账总账存在两种架构**：D365 / NetSuite / PeopleSoft 允许应计直接过账并自动生成贷项；本 spec 采用「余额台账」不过账。二者都成立，但必须在 spec 中显式选边，不能含糊。
5. **兑现形态不止贷项**：D365 支持财务兑现（扣款日记账 / free text invoice / vendor invoice）与物料兑现（0 价销售订单 / 采购订单）；金蝶支持冲抵应付、现金、赠品【确定】。本 spec 只做贷项，属有意收窄，需登记为边界。
6. **多返利叠加是成熟能力**：D365 有 rebate reduction principle，NetSuite 支持 stack 与 best deal。本 spec 当前默认「同方向同商品单合同命中」，属能力缺口。

---

## 1. Microsoft Dynamics 365 Supply Chain Management — Rebate management

来源：Microsoft Learn `rebate-management-overview`、`rebate-management-deals`，以及官方培训模块（Stepped / Cumulative / Rolling / Total value）。

### 1.1 对象结构

| 对象 | 作用 |
|---|---|
| Deal（返利协议） | 头层：协议编号、类型、期间、币种、计算方式、计提/索赔频率 |
| Deal line | 明细：客户/供应商、商品范围（Table / Group / All）、费率、阶梯 |
| Rebate calculation line | 计算行：按期间与交易类型生成的计算结果 |
| Rebate provision / claim | 计提与索赔两类过程单据 |

返利类型分三类：**客户返利（customer rebate）、客户 royalty、供应商返利（vendor rebate）**【确定】。

### 1.2 计算算法（四选一）【确定】

| 算法 | 语义 |
|---|---|
| Stepped | 达到新档后，仅后续交易享更高档 |
| Cumulative | 达到新档后，全部合格交易按新档回算 |
| Rolling | 按滚动窗口累计，窗口外交易不参与 |
| Total value | 按协议期累计总额一次性取档 |

对应本 spec：`tier_mode ∈ {whole_band, progressive}` × `achievement_mode ∈ {retrospective, incremental}` 可表达 Stepped / Cumulative；**Rolling 与 Total value 无对应**（缺口）。

### 1.3 业务量口径

- `Basis`：数量（quantity）或价值（value）【确定】。
- 事务类型：订单（order）、已交货（delivered）、发票（invoiced）【确定】。
- 对应本 spec：`amount_basis` 覆盖价值/数量；但 **事务类型（订单/交货/发票）未建模**，当前只取已开票/已过账事实。

### 1.4 应计与结算解耦【确定】

- provision（计提）与 claim（索赔）**频率可不同**：例如每日计提、每月索赔。
- provision 与 write-off **直接过账总账并自动生成贷项**。
- 兑现两条路：财务兑现（deduction journal、free text invoice、vendor invoice）与物料兑现（0 价销售订单、0 价采购订单）。

### 1.5 多返利命中

- 同一交易命中多条返利时，按 **rebate reduction principle** 决定优先级/扣减顺序【确定】。

---

## 2. Salesforce — Rebate Management

来源：Salesforce Help（Advanced Rebate Management 工作流与配置清单、常见返利类型配置、DPE 数据准备、关键角色），Salesforce Data 360 数据模型对象文档。Help 页面为 JS 渲染，正文未能直读，以下为 **【基本确定】**。

### 2.1 对象模型（8 对象）

```
Rebate Program
  └─ Rebate Program Member
       └─ Program Rebate Type
            ├─ Rebate Type Benefit（档位）
            ├─ Transactional Journal（交易暂存）
            ├─ Rebate Member Product Aggregate（成员-商品聚合）
            ├─ Program Rebate Type Payout（应付）
            └─ Rebate Program Payout Period（结算期）
```

### 2.2 关键设计

- 返利类型：volume / growth / flat-rate / tiered【基本确定】。
- Advanced 版显式区分 **Accrual Frequency（计提频率）** 与 **Payout Frequency（结算频率）**【基本确定】。
- `Calculation Basis ∈ {Accrual, Payout, Payout and Accrual}`，决定按计提还是结算口径计算【基本确定】。
- 批量计算由 **Data 360 Data Processing Engine（DPE）** 执行，回写 Accrual Source / Accrual / Member Accrual 字段【基本确定】。
- 交易先入 **Transactional Journal** 暂存，再聚合到成员-商品维度，最后生成 payout【基本确定】。

### 2.3 对本 spec 的启示

- 「交易暂存 → 聚合 → payout」三段式，与本 spec「事实行 → 快照 → 结算单」同构；但 Salesforce 把聚合结果**持久化**，本 spec 选择实时聚合 + 结算快照，属不同取舍。
- `Calculation Basis` 说明「计提口径」与「结算口径」可能不同，本 spec 目前只有一套业务量口径。

---

## 3. Oracle NetSuite — Rebates and Trade Promotions SuiteApp

来源：NetSuite Help `article_163647289997`（能力清单）、`section_163647645540`（四类返利）、`section_163659015619`（结算与负值反向单据）。

### 3.1 四类返利【确定】

销售返利（应收）/ 采购返利（应付）× 收款/付款方向，共 4 类。

### 3.2 计算

- 基于数量（volume-based），费率可为金额百分比或单位费率【确定】。
- 支持**多返利叠加**、**标准返利与量返利叠加**、`best deal` 取优、最小/最大金额限制【确定】。

### 3.3 协议变更与重算【确定】

- 协议变更只对未来交易生效。
- 已过期协议在数量/价格变化时，可对**关联交易重算**。

### 3.4 应计与结算【确定】

- 应计按协议 + Class / Department / Location / 自定义段分组。
- 结算先生成 **pro forma**（预结算单），确认后生成 vendor credit / invoice / credit memo / vendor bill。
- **负结算自动切换反方向单据**（如应退变为应收）。
- 最终结算在协议有效期结束后执行。

### 3.5 对本 spec 的启示

- 「pro forma → 正式单据」两段式，可作为本 spec 结算单 `calculated → approved → posted` 的旁证。
- 负结算自动切换方向，本 spec 用 `delta < 0` 生成借项（clawback），语义等价。

---

## 4. Oracle PeopleSoft — Purchasing Vendor Rebate Agreements

来源：PeopleSoft Purchasing 9.2 官方文档 `understanding-rebate-accrual-process`（应计流程与 `PO_VRBTACCR` 表）。

### 4.1 规则类型【确定】

| 类型 | 说明 |
|---|---|
| Stepped / Standard | 阶梯或标准费率 |
| Retrospective | 追溯回算 |
| Flat Amount | 固定金额，可按比例分摊（prorate） |
| Growth Bonus | 增长奖励 |
| Marketing Contribution | 市场费用分摊 |

### 4.2 应计流程【确定】

- 应计分**头层 + 规则明细层**。
- 先按 PO 估价 + 收货量计提，凭证可用后重算。
- **已进入 claim 的应计不再更新，改为生成差额子应计（rebate accruals split）**。

### 4.3 索赔【确定】

- 索赔通知 AP/AR；供应商返利在 AR 为 debit，冲销为 credit。

### 4.4 对本 spec 的启示

- 「已索赔应计冻结，差额另立子应计」与本 spec「已结算期间不重算、差额走 delta 结算单」同构，可直接引用为设计依据。
- 「头层 + 规则明细层」对应本 spec 合同头 + 条件行。

---

## 5. Vistex（SAP 生态增强）

来源：Vistex 官网 `rebates-reimbursements` 与 SAP 返利方案手册。

- 覆盖销售返利、采购返利、终端定价、MDF、royalty【确定】。
- 支持 % / 固定金额 / scaled / growth / outcome-based 计算【确定】。
- 强调**预测（forecast）**、**下一档可见性（next-tier visibility）**、工作流与灵活应计【基本确定】。
- 弱点：强绑定 SAP，实施重、许可成本高【基本确定】。

对本 spec 的启示：下一档可见性是结算前的重要用户价值，可作为报表/提示需求候选，但不进首期对象模型。

---

## 6. Epicor / Infor

来源：Epicor EDA Rebates 与 Kinetic 返利合同文档；Infor CloudSuite Distribution Supplier Rebates 文档。

- **Epicor**：EDA Rebates + Kinetic 返利合同；兑现三种形态——credit memo、直接付款、抵扣货款【基本确定】。
- **Infor**：通过 Promotion Agreement 管理供应商追溯返利（supplier retrospective rebate）【基本确定】。

对本 spec 的启示：兑现形态多样化是分销/制造业的常见诉求，进一步支持把「兑现方式」列为可扩展点，而非硬编码为贷项。

---

## 7. 金蝶 / 用友（国产 ERP）

### 7.1 金蝶【基本确定】

- 对象：**返利政策** + **返利模式**（返利类别 × 返利方式）。
- 返利依据：采购入库单 / 应付单 / 销售出库单。
- 返利方式：返利率、单位返利额、赠品。
- 结算单审核后上账到 **返利资金池**，兑现方式为冲抵应付、现金、赠品。

### 7.2 用友 YonSuite【基本确定】

- **返利中心**：协议分类、预警报表、对账/建账/兑现/核销。
- 支持按返利计算结果拉单、多次结算核销。

### 7.3 对本 spec 的启示

- 「返利资金池」= 本 spec 的应计余额台账，概念一致，可借用其用户语言。
- 赠品/冲抵应付说明兑现方式必须可扩展；本 spec 首期只做贷项，需在边界中写明。

---

## 8. 横向对照

| 维度 | D365 | Salesforce | NetSuite | PeopleSoft | Vistex | 金蝶/用友 | 本 spec |
|---|---|---|---|---|---|---|---|
| 协议对象 | Deal / Deal line | Rebate Program 等 8 对象 | Rebate 协议 | Rebate Agreement | Agreement | 返利政策/模式 | `rebate_contract` |
| 业务量来源 | 订单/交货/发票 | 交易暂存 → 聚合 | 交易行 | PO 收货 + 估价 | 多源 | 入库/应付/出库单 | 已开票/已过账事实 |
| 计提频率可独立 | 是（provision/claim 分离） | 是（Accrual/Payout 分离） | 间接 | 是 | 是 | 弱 | **否（缺口）** |
| 应计过账总账 | 是 | 否（余额字段） | 是（可配） | 是 | 是 | 资金池（非 GL） | **否（明确不过账）** |
| 兑现形态 | 财务 + 物料 | 财务 | 多单据 + 负值反向 | AP/AR | 多形态 | 冲抵/现金/赠品 | **仅贷项（收窄）** |
| 多返利叠加 | reduction principle | 多 program | stack + best deal | 有限 | 是 | 有限 | **否（缺口）** |
| 部分/最终/差额 | 支持 | Payout Period | 支持 | 子应计 | 支持 | 多次核销 | 支持 |

---

## 9. 对返利 spec 的 4 个真实缺口

| # | 缺口 | 竞品证据 | 建议处置 |
|---|---|---|---|
| G-1 | 应计频率未定义 | D365 provision/claim 分离；Salesforce Accrual/Payout 分离 | 登记 TBD-11；合同增加应计频率字段的候选方案 |
| G-2 | 应计是否过账总账未拍板 | D365/NetSuite/PeopleSoft 过账 vs 本 spec 余额台账 | 登记 TBD-12；默认不过账，保留 GL 接口位 |
| G-3 | 兑现形态只有贷项 | D365 物料兑现；金蝶冲抵/现金/赠品 | 登记 TBD-13；首期只做贷项，兑现方式留扩展点 |
| G-4 | 多返利叠加缺失 | D365 reduction principle；NetSuite stack/best deal | 登记 TBD-14；当前默认单合同命中 + 重叠告警 |

---

## 10. 已确认「不做」的能力（与竞品对齐后仍不做）

- 扣款/争议（Deductions / Dispute）：Fusion 与 D365 都独立成模块，本 spec 不并入。
- Rolling / Total value 算法：D365 有，但与本平台当前业务场景匹配度低，列为后续候选。
- 下一档可见性、返利预测：Vistex 强项，属报表/分析层，不进首期对象模型。
- 促销优化、渠道库存、CSV 自由导入：与竞品能力边界一致，继续不做。

---

## 11. 官方来源清单

| 产品 | 来源 |
|---|---|
| D365 | Microsoft Learn：`rebate-management-overview`、`rebate-management-deals`；Dynamics 365 Supply Chain Management 培训模块（Rebate management） |
| Salesforce | Salesforce Help：`admin_rebates_adv_workflow`、`admin_rebates_adv_checklist`、`user_rebates_adv_common_rebate_type_configs`、`admin_rebates_adv_dpe_data_preparation`、`admin_rebates_adv_key_roles`；Data 360 DMO：`RebateProgramRbtTypPayout`、`Rebate Program Rbt Typ Payout Src DMO` |
| NetSuite | NetSuite Help：`article_163647289997`、`section_163647645540`、`section_163659015619` |
| PeopleSoft | PeopleSoft Purchasing 9.2：`understanding-rebate-accrual-process`（`PO_VRBTACCR`） |
| Vistex | Vistex 官网 `rebates-reimbursements`；SAP 返利方案手册 |
| Epicor | Epicor EDA Rebates；Epicor Kinetic 返利合同文档 |
| Infor | Infor CloudSuite Distribution：Supplier Rebates |
| 金蝶 | 金蝶云帮助中心：返利政策、商品返利模式、返利结算 |
| 用友 | 用友 YonSuite：返利中心（协议、对账、兑现、核销） |

> 说明：Salesforce Help 与部分国产 ERP 帮助中心为登录/JS 渲染页面，正文无法直接抓取，相关结论标注为【基本确定】，落地前建议由业务侧用试用账号复核一次。

---

## 12. TBD-11 ~ TBD-14 专项取证与建议（2026-12-02 补充）

> 对应[返利域 Spec](../superpowers/specs/2026-12-02-rebate-domain-spec.md) §10 的四个新登记 TBD。

### 12.1 TBD-11：应计频率与结算频率

| 产品 | 做法 | 证据 |
|---|---|---|
| D365 | provision 支持日/周/月/季/年/自定义；payout 可等长或更长；provision 与 claim 周期可不同【确定】 | `rebate-management-overview` |
| Salesforce | Advanced 版分设 `Accrual Frequency`、`Payout Frequency` 与两套 Period【确定】 | `admin_rebates_adv_checklist` |
| NetSuite | 逐笔计提、结算时反冲（Rebate Accruals / Accrual Reversal）【基本确定】 | NetSuite Help `section_163658970847` |
| PeopleSoft | 应计按需运行；claim 另按生成日；已索赔应计冻结，差额出子应计【确定】 | `understanding-rebate-accrual-process` |
| Vistex | 销售发生时应计、期末支付【基本确定】 | Vistex 官网 |

**建议**：首期在合同加 `accrual_frequency`（默认 `MONTH`），**复用现有结算日历**，不新建第二套日历；约束 `settlement_frequency` 不短于 `accrual_frequency`。P2 再支持独立应计日历与期中重算。
**理由**：头部确实解耦，但解耦的代价是双日历对账；MVP 用「同频 + 字段预留」即可覆盖绝大多数月度返利，避免一上来就建第二真源。

### 12.2 TBD-12：应计是否过账总账

| 产品 | 做法 | 证据 |
|---|---|---|
| D365 | provision、write-off 直接过账总账，并自动生成贷/借项【确定】 | `rebate-management-posting` |
| NetSuite | 应计挂 accrual journal entry，结算出 reversal journal【基本确定】 | NetSuite Help `section_163658970847` |
| PeopleSoft | `PO_VRBTACCR` 只产应计记录作为 claim 依据，会计分录在 claim 结算经 AP/AR 产生【确定】 | PeopleSoft 9.2.057 |
| Fusion | 应计经 SLA 入 GL：借销售/费用、贷返利负债；结算借负债、贷应收清算【确定】 | Channel Revenue Management SLA 文档 |

**平台现状**：无独立 GL/凭证模块；但已有 `grir_accrual_run` 先例——**分录不落表，随 post 返回原语；冲回不红冲，创建次期负数批次**（[grir_accrual_run.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/grir_accrual_run.yaml) `doc_effect.posting/reversal`）。

**建议**：首期**不过账**，`rebate_accrual` 作管理台账；沿用 GR/IR 暂估模式产出借贷原语（不落表），冲回用次期负数批次，预留 `gl_batch_id`。P2 若接外部 GL，走 `accounting_event + outbox`，不自建凭证表。
**理由**：PeopleSoft 也把应计记录与会计分录分开；在没有 GL 的前提下强行建凭证表，会造出无法对账的第三套账。

### 12.3 TBD-13：兑现形态

| 产品 | 形态 | 适用场景 | 证据 |
|---|---|---|---|
| D365 | deduction journal / free text invoice / vendor invoice / 0 价销售或采购订单 | 冲应收、需开票、现金/代付、赠品 | `rebate-management-posting` |
| NetSuite | A/R Invoice、Credit Memo、A/P Debit、Bill；负数自动换反向单 | 正向/负向结算 | NetSuite Help `section_163659015619` |
| 金蝶 | 冲减应收、其他应付（返现）、赠品出库、返还返利账户 | 国内分销常见组合 | 金蝶「返利结算单」 |

**必须非贷项兑现的场景**【基本确定】：应收余额不足、需要现金支付、赠品/0 价发货、冲抵应付、收款方≠原客户、需要单独开票。

**建议**：首期 `settlement_method` 仅 `CREDIT_NOTE`，复用 `customer_invoice` 贷项；其余形态登记为线下兑现，不自动出单。P2 增 `AP_OFFSET / CASH / FREE_GOODS`，可复用 `vendor_invoice` 与 `receipt`。
**理由**：平台贷项能力已完整（`credit_memo`、`create_credit_on_account`），先做透一条兑现链，比同时铺五种形态更可控。

### 12.4 TBD-14（并入 TBD-1）：多返利叠加

| 产品 | 做法 | 证据 |
|---|---|---|
| D365 | `rebate reduction principle` 按 deal line 配 Apply reduction、Reduction basis（Provision/Rebates/Both）、Exclude；**无独立优先级，按处理顺序**，顺序不同总额不同（610/650/625/630）【确定】 | `rebate-reduction-principle` |
| NetSuite | stackable 合并；非 stackable 按 payee/payer 取高（best deal），可手工覆盖【确定】 | NetSuite Help |
| Salesforce | 按 member–rebate type–period 独立计提，未见跨 Program 规则【未找到】 | Help/DMO 文档 |

**建议**：与 spec 中语义重复的 TBD-1 合并。首期 `EXCLUSIVE`（同方向同商品单合同 + 重叠告警）；P2 引入合同 `rebate_group_code` + `calc_strategy ∈ {STACK, BEST_DEAL, EXCLUSIVE}` + `priority`，优先用**显式优先级**而非处理顺序，并在快照冻结 `applied_contract_id / reduction_base / excluded_ids`。
**理由**：D365 的隐式顺序依赖是已知痛点；显式 priority 更可审计，也与本 spec 的快照回放设计一致。

### 12.5 建议汇总

| TBD | 首期建议 | P2 扩展 | 拍板人 |
|---|---|---|---|
| TBD-11 | 加 `accrual_frequency`（默认月），复用同一日历 | 独立应计日历、期中重算 | 业务/财务 |
| TBD-12 | 不过账；沿用 GR/IR 原语 + 次期负数冲回 | `accounting_event + outbox` 接外部 GL | 财务 |
| TBD-13 | 仅 `CREDIT_NOTE` | `AP_OFFSET / CASH / FREE_GOODS` | 业务 |
| TBD-1（含 TBD-14） | `EXCLUSIVE` + 重叠告警 | `STACK / BEST_DEAL` + 显式 priority | 业务 |

---

## 13. TBD-2 ~ TBD-10 专项取证与建议（2026-12-02 补充）

> 取证范围：D365、NetSuite、PeopleSoft、Salesforce 官方文档；SAP 条件合同仅取二手结论。标注同 §12：`【确定】` = 官方文档明示；`【基本确定】` = 多来源一致但无单页原文；`【未找到】` = 未检索到官方依据。

### 13.1 TBD-2：多币种折算时点

| 产品 | 做法 | 证据 |
|---|---|---|
| PeopleSoft | 应计处理时把金额与数量**折算为返利协议币种与规则单位**；PO/receipt/voucher/RTV 一并参与 | 【确定】`understanding-rebate-accrual-process` |
| NetSuite | 交易金额按**子公司汇率**折算（Preferred Vendor Rate / Cost basis） | 【基本确定】Agreement Details Fields |
| D365 | Deal 上单独设 `Rebate currency`，兑现/扣缴/royalty 用该币种；未见"取哪一天汇率"的明示 | 【确定】币种；【未找到】时点 |
| 行业共性 | 无统一"折算时点"标准，普遍要求在单据上留痕 | 【基本确定】 |

**建议**：
- 业务量与应计统一按**事实行日期**汇率折为合同币种（与当前默认一致），快照存 `exchange_rate / rate_date`；
- 结算兑现默认按**合同币种**出具贷项，不二次换算；仅当贷项币种 ≠ 合同币种时，按**结算日**汇率换算并在结算单记录 `settlement_rate / rate_date`；
- P2 支持合同级配置 `conversion_date_type ∈ {fact_date, period_end, settlement_date}`。

**理由**：PeopleSoft 明确"按协议币种"、D365 明确"兑现币种"，但都没规定时点；本 spec 已有快照，把汇率作为快照证据即可满足可回放，无需首期引入三种时点。

### 13.2 TBD-3：退货/贷项是否冲减业务量

| 产品 | 做法 | 证据 |
|---|---|---|
| NetSuite | `Allow Negative Rebate Calculation` 开关：开启后对**退货**计算负返利；关闭则负值按 0 处理 | 【确定】Negative Rebate Amount |
| NetSuite | Linked Returns 支持按源单据退货并联动返利 | 【确定】Linked Returns |
| D365 | 业务量可取 order / delivered / invoiced，退货按事务类型进入计算 | 【确定】Basis 与事务类型 |

**建议**：保持"负数冲减 + 可配关闭"，但**默认开启**，配置粒度放 `rebate_contract_type`；返利自身贷项继续强制排除（§8 红线 7）。

**理由**：头部都把退货纳入口径，差异只在"是否允许负值"这一个开关；当前默认方向正确，只需明确默认值与配置位。

### 13.3 TBD-4：合同追溯变更影响范围

| 产品 | 做法 | 证据 |
|---|---|---|
| NetSuite | 协议变更**只对未来交易生效**，不改历史 | 【确定】协议变更说明 |
| PeopleSoft | 提供 **Backdate Vendor Rebates** 组件：显式把 PO 关联到新协议，并触发 receipt / RTV 重算 | 【确定】Backdate Vendor Rebates |
| SAP | 条件合同支持追溯生效，但通过结算期间控制，不静默改已结期间 | 【基本确定】 |

**建议**：默认"只进下一次结算、不改历史"不变；**新增受控追溯入口**（P2）：`rebate_contract` 增加 `backdate` 动作，只允许重算**未结算期间**，已结算期间一律走 delta 结算单；动作需审批并写审计，快照记录 `recalc_reason / backdated_from`。

**理由**：头部没有"静默追溯"，但都提供**受控追溯**；当前默认缺少这个入口，实际业务中补录合同会频繁遇到。

### 13.4 TBD-5：审批阈值与层级

| 产品 | 做法 | 证据 |
|---|---|---|
| D365 | 供应商返利协议用 `Approval required` 布尔开关；开启后 claim 必须审批才能计提/支付，**无原生金额阈值** | 【确定】Vendor rebates |
| Salesforce | 用平台 **Approval Process** 配置审批流，可配多级 | 【基本确定】Advanced Rebate setup |
| NetSuite | 结算前可人工编辑 settlement 详情，未见原生多级阈值 | 【基本确定】Rebate Settlements |

**建议**：首期做 `approval_required`（合同、结算单各一）+ 单级金额阈值 `approval_threshold`（放 `rebate_contract_type`）；P2 接平台审批矩阵（多级、按金额/伙伴等级/毛利）；**不自建审批引擎**。

**理由**：头部只做"开关 + 平台工作流"，阈值属于实施配置；自建引擎会与平台权限/审计重复。

### 13.5 TBD-6：性能目标量化

- 未检索到 D365 / NetSuite / PeopleSoft 对返利聚合的官方量化 SLA【未找到】。
- 可借鉴的工程约束：NetSuite 自动结算脚本按日扫描到期协议【确定】；D365/Salesforce 批量计算均异步执行【基本确定】。

**建议**：把目标定为可压测的工程指标，而非行业对标——
- 单合同 10 万事实行聚合 P95 ≤ 5s；
- 批量结算 ≥ 1,000 合同/小时；
- 聚合查询必须命中 `(partner_id, fact_date, status)` 与 `(contract_id, period)` 索引；
- 超限自动转异步 `rebate_settlement_run`，不允许同步阻塞。

**理由**：无行业基准可引；异步化是头部共同做法，指标只能由本平台压测确定。

### 13.6 TBD-7：内置公式 vs `calc_procedure`

| 产品 | 做法 | 证据 |
|---|---|---|
| D365 | 四种计算方法（Stepped / Cumulative / Rolling / Total value）在 deal 上**配置选择** | 【确定】Rebate management deals |
| NetSuite | `Calculation Method`（Flat Amount / % / Preferred Vendor Rate）+ tier scheme（Marginal / Linear）**配置化** | 【确定】Agreement Details、Calculation Methods |
| SAP | 条件技术以 calculation procedure 组合条件类型 | 【基本确定】 |

**建议**：首期保留内置公式，但把**计算方法、档位算法、取整规则全部做成配置字段**（`calc_method / tier_mode / rounding`），代码按配置分派，不写死分支；P3 切 `calc_procedure` 时保持 `rebate_settlement_line` 输出契约不变。

**理由**：头部全是配置化而非硬编码；先"配置化内置"，再"引擎化"，迁移面最小且不影响已有结算单回放。

### 13.7 TBD-8：负结算（clawback）

| 产品 | 做法 | 证据 |
|---|---|---|
| NetSuite | **负结算自动切换反方向单据**（应退变应收） | 【确定】Rebate Settlements |
| NetSuite | `Allow Negative Rebate Calculation` 控制负值是否显示/计算 | 【确定】Negative Rebate Amount |
| D365 | 兑现支持 deduction journal 等财务反向单据 | 【确定】Vendor rebates |

**建议**：允许 clawback 且**默认开启**；`delta < 0` 生成借项，结算单方向取反；合同类型可关闭；借项必须走审批。

**理由**：与 NetSuite 语义等价；多付追回是财务硬需求，默认关闭会导致只能线下处理。

### 13.8 TBD-9：返利贷项的税处理

| 产品 | 做法 | 证据 |
|---|---|---|
| NetSuite | 结算方式 `Credit Memo` 是标准应收递减单据，按普通贷项税规则处理 | 【基本确定】Rebate Agreement Fields |
| D365 | 财务兑现走 deduction journal / free text invoice / vendor invoice，税随单据 | 【确定】Vendor rebates |
| 返利专属税务规则 | 未检索到 | 【未找到】 |

**建议**：返利结算金额定义为**不含税净额**；税额完全继承开票域 `customer_invoice` 贷项的税码/税组规则，返利域**不建税引擎**；若合同约定含税返利，加 `tax_inclusive` 标志并在结算行拆税——首期仅支持不含税。

**理由**：税规则属于开票/税务域，返利域重复建模会造第二真源，违反 §1.6 SSOT。

### 13.9 TBD-10：采购侧事实源（收货 vs 供应商发票）

| 产品 | 做法 | 证据 |
|---|---|---|
| PeopleSoft | 应计同时取 **PO + receipts + vouchers + RTVs**，按协议规则计算 | 【确定】Rebate Accrual Process |
| D365 | 供应商返利可配 `Cumulate purchase by`（发票/收货）与 `Calculation date type`（PO 创建日/请求收货日） | 【确定】Vendor rebates |
| NetSuite | 销售与采购交易均可计提返利，支持 linked returns | 【确定】Rebates and Trade Promotions |

**建议**：分两段口径——**应计用收货（GR）事实，结算用供应商发票（IR）事实**；采购侧 `settlement_basis` 增加 `receipt_date`，快照分别记录 `accrual_basis / settlement_basis`。首期可只实现发票口径，但字段与快照结构预留收货口径。

**理由**：只按发票会漏计"已收货未开票"的返利，与 §3.4 的 GR/IR 暂估模式不一致；PeopleSoft 两段式是最贴近本 spec 的先例。

### 13.10 建议汇总

| TBD | 首期建议 | P2 / 后续 | 拍板人 |
|---|---|---|---|
| TBD-2 | 事实行日期汇率，快照留痕；贷项用合同币种 | 合同级 `conversion_date_type`、多币种贷项 | 财务 |
| TBD-3 | 负数冲减，默认开，配置位放合同类型 | 按伙伴/商品例外 | 业务 |
| TBD-4 | 默认只进下一次结算 | 受控 `backdate` 动作（仅未结期间 + 审批审计） | 业务 |
| TBD-5 | `approval_required` + 单级阈值 | 接平台多级审批矩阵 | 财务 |
| TBD-6 | 10 万行 P95 ≤ 5s、批量 ≥ 1,000 合同/小时 | 压测后校准 | 技术 |
| TBD-7 | 配置化内置公式 | 切 `calc_procedure`，输出契约不变 | 技术 |
| TBD-8 | 允许 clawback，默认开 | 按合同类型细分 | 财务 |
| TBD-9 | 不含税净额，继承开票域税规则 | `tax_inclusive` 拆税 | 财务 |
| TBD-10 | 应计用收货、结算用发票（首期可只做发票） | 收货口径 + 快照双 basis | 业务 |

### 13.11 来源

- Microsoft Learn：[Vendor rebates](https://learn.microsoft.com/en-gb/dynamics365/supply-chain/procurement/vendor-rebates)、[Rebate management deals](https://learn.microsoft.com/en-au/dynamics365/supply-chain/rebate-management/rebate-management-deals)
- Oracle NetSuite Help：[Rebate Settlements](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_163659015619.html)、[Rebate Agreement Fields](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_1231073906.html)、[Negative Rebate Amount](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/subsect_67094124745.html)、[Agreement Details Fields](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_1231080218.html)、[Calculation Methods for Volume Rebates](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_25172236752.html)、[Linked Returns](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/subsect_164015931324.html)、[Automatic Rebate Settlements](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_163659084427.html)
- Oracle PeopleSoft：[Understanding the Rebate Accrual Process](https://docs.oracle.com/en/applications/peoplesoft/financials-and-supply-chain-management/9.2.057/peoplesoft-purchasing/understanding-rebate-accrual-process.html)、[Understanding the Backdate Vendor Rebates Component Processes](http://docs.oracle.com/en/applications/peoplesoft/financials-and-supply-chain-management/9.2.057/peoplesoft-purchasing/understanding-backdate-vendor-rebates-component-processes.html)
- Salesforce Help：[Advanced Workflow](https://help.salesforce.com/s/articleView?id=xcloud.admin_rebates_adv_workflow.htm&language=en_US&type=5)、[Set Up Advanced](https://help.salesforce.com/s/articleView?id=xcloud.admin_rebates_adv_setup.htm&language=en_US&type=5)