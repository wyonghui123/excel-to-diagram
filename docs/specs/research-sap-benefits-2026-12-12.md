# SAP 福利（Benefits）深研：双产品线、规则驱动与额度模型

> 研究对象：SAP 的福利产品——**SAP SuccessFactors Employee Central Global Benefits**（2023 起的新一代）与 **SAP ERP HCM / SuccessFactors 传统 Benefits Administration**（on-premise infotype 体系），以及二者与 Payroll 的集成边界。
> 资料基准：sap.com 官方产品页、SAP 官方培训课程大纲（THR93 Global Benefits Academy）、SuccessFactors 1H 2024 官方发布说明（经第三方转录）、SAP PRESS 官方目录（infotype / US Payroll 章节目录）；Oracle / Workday 对照取自各自官方手册。
> **资料限制（重要）**：`help.sap.com` 在本环境不可抓取（站点为 SPA/反爬），SAP 侧缺少逐页实施指南原文。因此本文对 SAP 的结论以"官方产品页 + 官方培训大纲 + 发布说明条目 + SAP PRESS 目录"为界，**凡是官方条目未覆盖的机制一律标「未证实」**，见 §13。本文不能替代 SAP 实施指南。
> 配套：B5 主研究见 [Oracle Fusion Benefits 深研](research-fusion-benefits-2026-12-12.md)；本文只做对标，不改变其 P0 结论，仅在 §11 给出修正建议。

---

## 0. 结论先行

1. **SAP 福利是两条产品线，不是一个**：on-premise 是 infotype（0167 健康 / 0168 保险 / 0170 FSA / 0171 一般福利）+ 国家 Payroll 直连；SuccessFactors 新线是 **Global Benefits（2023 起）**，以"福利类型 + 业务规则 + 引导式参保"重构。两者对象模型差异很大，**引用 SAP 经验前必须先说清是哪一代**。
2. **新版一级对象不是 Program/Plan/Option，而是"福利类型"**：Allowance、Reimbursement、Pension、Savings、Insurance、Deductible Allowance、Other，另配公共组件 pay component / workflow / dependency。**层级深度低于 Oracle**。
3. **SAP 把"资格"和"金额"都交给业务规则（Configure Business Rules）**：Benefit Management 场景下有 Determine Eligibility for Benefit Program / Insurance Plan / Savings Plan / Allowance / Reimbursement / Pension 等规则，资格可同时决定**额度（entitlement amount）**。
4. **"福利薪资（benefit salary）"是 SAP 的核心中间变量**：先取一个可配置薪资口径 → 规则调整 → 取整 → 再算保额与缴费。它等价于 Oracle 的 rate/coverage 双配置，但只有一条链路，**口径锁定比 SAP 更依赖规则可读性**。
5. **额度-报销（Allowance / Reimbursement / Deductible Allowance）是 SAP 的差异化能力**：天然适配弹性福利与消费账户（FSA/报销型福利），不需要为每一档建计划。
6. **参保是引导式线性流程 + 事件配置**：`Benefits Enrollment Experience`（1H 2024 GA）逐屏引导；事件由 `Benefit Work/Life Event Configuration` 定义、由 Job Scheduler 批量创建/更新参保；opt-out 是一等状态（Opt Out Successful / Pending / Cancelled）并走审批。
7. **集成只靠一个薄接口**：福利结果落成 **pay component / wage type** 进薪酬；on-premise 直接写 infotype，US Payroll 另有向保险商 remittance 报送的专章能力。
8. **中国社保公积金不属于福利对象模型**：SAP 把它放在本地化 + 本地 Payroll 里，与 B1「只声明不计算」的边界一致。
9. **对本平台的含义（关键）**：SAP 的"全规则驱动"路线**不能照抄**——本平台决策 D2/D3 已明确薪酬不做通用条件规则引擎。可借鉴的是 **①福利类型分类 ②福利薪资口径显式建模 ③额度-报销模型**；计划层级仍按 Fusion 的 program/plan/option 折中（比 SAP 深、比 Oracle 浅）。
10. **B5 P0 结论不变**，仅增补两项：`benefit_pay_basis`（福利薪资口径枚举 + 自定义口径引用）与 `benefit_allowance`（额度/报销账户，P1 落地）。

---

## 1. 两条产品线与边界

| 维度 | SAP ERP HCM（on-premise） | SuccessFactors Global Benefits（新版） |
|---|---|---|
| 载体 | infotype 记录（0167/0168/0170/0171） | 配置对象 + 业务规则 + 引导式参保 |
| 对象粒度 | 按"信息类型"分健康/保险/FSA/一般福利 | 按"福利类型"分 Allowance / Reimbursement / Pension / Savings / Insurance / Deductible Allowance / Other |
| 资格 | 国家 Payroll / 福利配置（条件为主） | Business Rules（规则表达式） |
| 金额 | 国家 Payroll 计算 | 规则算额度 / 缴费 / 保额 |
| 参保 | ESS/MSS 屏幕 + 国家流程 | 引导式线性参保体验 + 事件驱动 |
| 与薪资 | 同库同 Payroll，infotype 直连 | pay component / wage type 集成 |

**分析建议**：本平台没有 SAP 的历史包袱，方向应靠 SuccessFactors 新版（配置 + 规则 + 引导），但**规则引擎必须收敛为声明式配置**（条件行 + 枚举 + 版本化），不做自由表达式。

---

## 2. 对象模型

### 2.1 新版 Global Benefits

```text
福利类型（Benefit Type，一级分类）
  ├── Allowance（津贴型：固定额度）
  ├── Reimbursement（报销型：凭票报销，额度上限）
  ├── Pension（养老金）
  ├── Savings（储蓄计划，含年度限额）
  ├── Insurance（保险，含 Insurance Plan 配置对象）
  ├── Deductible Allowance（免赔额/自付额度）
  └── Other

公共组件
  ├── pay component（与薪资衔接的缴费组件）
  ├── workflow（审批流）
  └── dependency（计划间依赖）
```

| 对象 | 作用 | 关键内容 |
|---|---|---|
| Benefit（福利定义） | 可复用配置单元 | 类型、适用人群、额度/费率来源 |
| Insurance Plan | 保险计划独立对象 | 保额、覆盖层级、供应商 |
| Benefit Work/Life Event Configuration | 事件定义 | 事件类型、触发、允许变更 |
| pay component | 缴费落点 | 税前/税后由薪资侧组件属性决定 |
| dependency | 计划依赖 | 先决条件（如未参医保不得参补充医疗） |

**事实**：Benefit、Insurance Plan、Work/Life Event Configuration 都是"可复制复用"的独立配置对象（1H 2024 发布说明 BEN-14685）。

### 2.2 与 Oracle 的层级差异

| 维度 | Oracle Fusion | SAP 新版 | 本平台建议 |
|---|---|---|---|
| 层级 | Program > Plan Type > Plan > Option | 福利类型 → Benefit / Insurance Plan（+ 依赖） | program / plan / option 三层（Fusion 折中） |
| Option 复用 | 支持（option 跨 plan） | 未证实 | 用关联表支持复用 |
| Plan 脱离 Program | 支持（Plan Not In Program） | 未证实 | 保留 `plan_not_in_program` 标志位 |
| 资格 | Eligibility Profile + 派生因子 + 条件 | 业务规则 | 声明式条件行（受控） |
| 金额 | rate × coverage 双配置 | 规则算额度/保额 | 费率枚举 + 保额规则（受控） |

---

## 3. 资格与福利薪资口径

### 3.1 规则即资格

**事实**（1H 2024 发布说明 BEN-12388）：资格由 Configure Business Rules 的 Benefits Management 场景表达，规则名包括：

- Determine Eligibility for Benefit Program / Insurance Plan / Savings Plan / Allowance / Reimbursement / Pension
- Define Benefits Eligibility Criteria（自动评估）
- Define Coverages for Proof of Good Health（EOI）

**事实**：Allowance / Reimbursement / Benefit Program 的资格规则可同时输出**额度（entitlement amount）**；Savings 的资格可调整年度限额。

**推断**：SAP 用"规则"同时承担了 Oracle 的 eligibility profile + rate + coverage 三件事，因此**规则可读性与版本化是它的最大风险点**，也是它最灵活的地方。

### 3.2 福利薪资（benefit salary）

**事实**：规则场景支持"在计算保额前调整员工薪资并取整保额"。

**分析**：这条链路 = `薪资口径 → 调整 → 取整 → 保额/缴费`。对本平台的含义是：**"按薪酬倍数"的福利必须显式声明薪资口径**（基本工资 / 固定津贴 / 自定义口径），否则同一计划在不同人身上算出的保额不可解释。B1 的 `employee_payroll_profiles.base_amount` 可作为缺省口径，但不能默认它就是福利口径。

### 3.3 与本平台的差异

| 能力 | SAP | 本平台可做 |
|---|---|---|
| 资格表达式 | 自由业务规则 | 条件行（字段/运算符/值/any-all）+ 派生因子读时计算 |
| 额度与资格合一 | 规则输出额度 | 资格 profile 关联"缺省额度"，特例走参保记录覆盖 |
| 规则版本化 | 规则库版本 | 配置 `effective_from/to` + 参保快照 |

---

## 4. 生活事件与开放参保

**事实**：

- 存在独立对象 `Benefit Work/Life Event Configuration`（1H 2024）。
- 参保走"引导式线性 Benefits Enrollment Experience"（1H 2024 转 GA，BEN-14686）。
- 事件由 Intelligent Service Center for Global Benefits 创建与触发，Job Scheduler 批量创建/更新参保。
- 员工可提 opt-out 请求，状态为 `Opt Out Successful` / `Pending` / `Cancelled`，经审批流（BEN-14530）。

**未证实**：事件类型清单、时效窗口、允许变更集合、批量作业名称。

**分析建议**：

1. **opt-out 作为一等状态**值得抄：它不是"删除参保"，而是有独立状态与审批的"放弃"记录，审计价值高。
2. **引导式线性参保**与本平台的自助门户范式（`spec-hcm-self-service-portal-p1`）一致，可复用现有向导/步骤条组件，不必新造。
3. 事件驱动用"事件对象 + 批处理"而非前端即时计算——与 B5 Fusion 研究 §3.2 结论一致。

---

## 5. 成本、额度与覆盖

| 能力 | SAP 做法（事实/推断） | 说明 |
|---|---|---|
| 固定额度 | Allowance + entitlement amount | 资格规则直接给额度 |
| 报销型 | Reimbursement + 额度上限 | 凭票报销，需单据与核销 |
| 保额 | 福利薪资 → 调整 → 取整 | 取整发生在规则内 |
| 缴费 | Pension/Savings 用规则定雇主/雇员缴费额与百分比 | 双方向一次算清 |
| 免赔/自付 | Deductible Allowance 用规则定雇员缴费额 | 与保险计划联动 |
| EOI | `Define Coverages for Proof of Good Health` | 按 coverage 集合定义 |
| 年度限额 | FSA 类有年度限额；Savings 可按资格调整 | 限额与资格耦合 |

**未证实**：年龄/吸烟分档、上下限、部分月折算（proration）、多档叠加（treatment rule 式）。

**分析建议**：

- **额度-报销模型值得单独建对象**（`benefit_allowance`：额度、周期、上限、可报销类别、结转/过期），P1 落地；它同时覆盖弹性福利、补充医疗报销、体检额度等中国常见场景。
- **EOI（健康告知）**在 P0 不做，但参保记录要留 `eoi_required` / `eoi_status` 字段位，避免以后改表。
- **取整与上下限**必须做成配置而非规则：`rounding_mode` + `min/max` 三件套，与 B5 主研究 §3.4 一致。

---

## 6. 与 Payroll 的集成

| 层次 | SAP 做法 | 事实/推断 |
|---|---|---|
| 新版 | 福利结果 → pay component / wage type → EC Payroll | 事实（THR93 大纲；SAP PRESS EC Payroll 12.1） |
| on-premise | 福利写 infotype 0167/0168/0170/0171 → 同库 Payroll 读取 | 事实（SAP PRESS 目录） |
| 美国 Payroll | 健康/储蓄/保险/FSA 集成 + 向保险商 remittance 报送 | 事实（SAP PRESS《Practical SAP US Payroll》目录） |
| 税前/税后 | 由 pay component / wage type 属性决定 | 推断（未取到条目） |
| arrears（欠缴） | 未证实 | **待核实** |
| 对账报表 | 未证实（Oracle 有 `Benefits Person Element Entry Report`） | **待核实** |

**对本平台的含义**：

- 与 B1 的接口仍是"缴费 → 工资项 → 输入行 → 导出"三段，**不需要为福利新增薪资侧对象**。
- 唯一硬缺口仍是 `payroll_items.is_pre_tax`（税前/税后），SAP 把它放在 pay component 属性上，本平台放在工资项上即可对齐。
- **remittance（向保险商报送）** 可视为 P2 的"外部报送"能力，复用平台导出方案（`payroll_export_profiles` 同构思路），不在 P0。

---

## 7. 弹性账户与报销

**事实**：Reimbursement + entitlement amount 与 Deductible Allowance 共同构成"额度-报销"式账户能力；on-premise 侧有 0170 FSA infotype。

**未证实**：benefit points 积分制、HSA 独立对象。

**分析建议**：

- 中国的弹性福利通常表现为"积分商城 + 额度"，与 SAP 的 "额度-报销"同构，但**积分涉及定价与商品**，属另一条产品线（P2），B5 只做额度与核销。
- 税优健康险/税延养老的"税前扣除上限"需要在额度对象上打标记（`tax_qualified` + 上限），由外部引擎计税。

---

## 8. 中国本地化边界

**事实**：社保公积金归 SuccessFactors 本地化与本地 Payroll 承载，不属于 Benefits 对象模型。

**对本平台的含义**：与 B1 完全一致——社保基数上下限、比例、险种在 `social_insurance_city` + 外部引擎，B5 **不重复建模**，只做商业福利与补充医疗。若把社保塞进福利计划，会与导出的 `is_si_base` 声明口径冲突。

---

## 9. 三家对照

| 维度 | SAP（新版 Global Benefits） | Oracle Fusion | Workday |
|---|---|---|---|
| 一级分类 | 福利类型（Allowance/Reimbursement/Pension/Savings/Insurance…） | Program | Benefit Plan / Plan Year |
| 层级深度 | 浅（类型 → 计划） | 深（Program > Plan Type > Plan > Option） | 中（Plan + Coverage Type + Plan Year） |
| 资格 | 业务规则（可输出额度） | Eligibility Profile + 派生因子 + 条件 | Eligibility Rules + 事件资格检查 |
| 事件 | 独立事件配置对象 + 批处理 | 三类事件 + 时效/窗口 | 事件类别 + 业务流程驱动 |
| 金额 | 福利薪资 → 调整 → 取整 | rate 与 coverage 双配置 | Rate 表 + 计算规则 |
| 额度/报销 | **强项**（Allowance / Reimbursement / Deductible） | FSA/HSA（美国向） | 有消费账户但非核心 |
| 集成 | pay component / wage type | Deduction Element（就业层级） | Payroll 集成 |
| 中国社保 | 本地化 + 本地 Payroll | Payroll for China | 本地 Payroll |

> 三家对照仅取"官方明确"的差异，不做能力排名；SAP 侧多处未证实（见 §13）。

---

## 10. 平台现状与缺口（相对 SAP 能力）

| SAP 能力 | 本平台现状 | 处置 |
|---|---|---|
| 福利类型分类 | 无 | 码表 `benefit_type`（新） |
| 计划/保险计划配置 | 无 | `benefit_program` / `plan` / `option`（P0） |
| 资格（规则） | 无条件规则引擎（D2/D3 明确不做） | 声明式条件行（P0） |
| 福利薪资口径 | `employee_payroll_profiles.base_amount` | 增 `benefit_pay_basis` 口径枚举（P0） |
| 额度（entitlement） | 无 | `benefit_allowance`（P1） |
| 报销/核销 | 有通用单据能力（可参考既有报销类对象） | 复用单据 + 额度核销（P1） |
| 事件配置 | 无 | `benefit_life_event`（P1） |
| 引导式参保 | 自助门户 + 向导组件已有 | 复用（P0） |
| opt-out | 无 | 参保状态含 `WAIVED` + 审批留痕（P0） |
| EOI | 无 | 字段位预留（P0）、流程 P2 |
| pay component 桥接 | `payroll_items` + 输入行 | 补 `is_pre_tax` + `source_type=BENEFIT`（P0） |
| remittance 报送 | 导出方案可复用 | P2 |

---

## 11. 对 B5 的修正建议（相对 Fusion 主研究）

1. **对象模型增补**（不推翻七类对象）：
   - `benefit_plan.benefit_type`（码表：INSURANCE / ALLOWANCE / REIMBURSEMENT / PENSION / SAVINGS / OTHER）——吸收 SAP 的"类型即分类"思路，避免只按"医疗/寿险"分。
   - `benefit_rate.benefit_pay_basis`（枚举：BASE_SALARY / FIXED_AMOUNT / CUSTOM_BASIS + 引用）——把 SAP 的福利薪资口径显式化，是"按薪酬倍数"可解释的前提。
   - `benefit_enrollment` 状态补 `WAIVED`（放弃/豁免）与 `OPT_OUT_PENDING`——直接对应 SAP opt-out 状态机。
2. **额度-报销放 P1 而非 P2**：中国补充医疗报销、体检额度、节日额度都属于这一类，优先级高于 billing/COBRA。
3. **规则不开放**：资格与金额只允许"受控配置"（条件行 + 枚举 + 版本），**不引入表达式编辑器**；这是与 SAP 最大的路线差异，也是本平台分层与守卫能成立的前提。
4. **P0 验收补充两条**：
   - A9：同一计划在不同 `benefit_pay_basis` 下算出的保额可解释（记录计算口径与基数快照）。
   - A10：`WAIVED` / `OPT_OUT_PENDING` 不产生缴费行，且不破坏资格判定与导出批次。

---

## 12. 实施陷阱（SAP 经验反推）

1. **把两代 SAP 混谈**：拿 infotype 0167 的结论去指导云版设计，会得到错误的层级与集成假设。
2. **规则全开放**：SAP 靠规则库治理 + 版本管理兜底；本平台若无规则治理能力，开放表达式必然变成不可审计的配置债。
3. **忽略福利薪资口径**：直接拿基本工资做倍数，津贴型员工保额偏低且无法解释。
4. **把 opt-out 当删除**：丢失合规证据，年度对账查不出"谁放弃了"。
5. **额度与参保混存**：额度是"可给多少"，参保是"实际选了多少"，混存后调额会改历史。
6. **报销与缴费混算**：报销是"事后核销"，缴费是"事前扣款"，两条链路不能互相冲抵。
7. **在已导出期间补缴费**：与 B1 批次不可变性冲突，只能下一期间 + 追溯标记。
8. **把社保做成福利计划**：与 B1 的 `is_si_base` 口径冲突。

---

## 13. 未证实项与资料缺口

| # | 事项 | 状态 |
|---|---|---|
| 1 | SAP 新版是否存在 Program/Plan/Option/Coverage/Benefit Group 五层 | **未证实**（官方条目未见） |
| 2 | Option 能否跨 Plan 复用、Plan 能否脱离 Program | **未证实** |
| 3 | 参与人资格与家属资格是否分开配置 | **未证实** |
| 4 | 生活事件类型清单、时效窗口、允许变更集合、批处理作业名 | **未证实** |
| 5 | 年龄/吸烟分档、上下限、部分月折算、多档叠加 | **未证实** |
| 6 | 参保状态机、默认参保、家属覆盖计算 | **未证实** |
| 7 | 税前/税后、arrears、对账报表条目 | **未证实** |
| 8 | benefit points 积分制、HSA 独立对象 | **未证实** |
| 9 | 多任职（concurrent employment）与福利限制 | **未证实** |
| 10 | help.sap.com 逐页实施指南 | **不可达（反爬）**，需人工在 SAP 账号内核实 |

---

## 14. 参考来源

1. SAP SuccessFactors Employee Central 官方特性页（全球福利框架 / 引导式参保）：<https://www.sap.com/products/hcm/employee-central-hris/features.html>
2. SAP 官方培训课程大纲 THR93 *Global Benefits Academy*（福利类型、pay component、workflow、dependency、Job Scheduler）：<https://cdn.training.sap.com/cdn/course-pdf/THR93_EN_Col71_CO_A4.pdf/G/EN/THR93/071>
3. SuccessFactors 1H 2024 官方发布说明（BEN-12388 资格/保额规则、BEN-14685 配置对象复用、BEN-14686 引导式参保 GA、BEN-14530 opt-out）：经 <https://www.lorenzo-datasolutions.com/successfactors-global-benefits-h1-2024/> 转录。
4. SAP PRESS *SAP ERP HCM Infotypes* 目录（0167 健康计划 / 0168 保险计划 / 0170 FSA / 0171 一般福利）：<https://www.sap-press.com/sap-erp-hcm-infotypes_3223/toc/385>
5. SAP PRESS *Practical SAP US Payroll* 目录（福利集成与保险商 remittance）：<https://www.sap-press.com/practical-sap-us-payroll_3071/toc/364>
6. SAP PRESS *SAP SuccessFactors Employee Central Payroll* 第 12.1 节（导入配置与 wage type 衔接）——经书籍目录确认章节归属，未记录稳定直链，需人工核对。
7. Oracle Fusion Cloud HCM *Implementing Benefits* 24A（Plan in/Not in Program、Eligibility Profiles、Derived Factors、Waive、Life Events）：<https://docs.oracle.com/en/cloud/saas/human-resources/24a/faibf/implementing-benefits.pdf>
8. Workday *Benefits for Administrators*（事件驱动参保、Restricted by Reason）：<https://doc.workday.com/workday-education/en-us/course-manuals/benefits-for-administrators/>
9. 本仓库：[Oracle Fusion Benefits 深研](research-fusion-benefits-2026-12-12.md)、[Fusion vs Workday HCM](research-oracle-fusion-vs-workday-hcm-2026-12-05.md)、[B1 薪酬规格](spec-hcm-payroll-b1-2026-12-12.md)、[HCM Roadmap](roadmap-hcm-2026-12-10.md)。