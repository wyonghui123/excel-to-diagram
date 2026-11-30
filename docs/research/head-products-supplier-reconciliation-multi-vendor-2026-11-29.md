# 供应商对账（待开票）→ 发票：SAP / D365 / NetSuite / 金蝶 / 用友 横向对标

> 日期：2026-11-29 ｜ 定位：Part 2。Part 1 已取证 Oracle Fusion（见 [head-products-supplier-reconciliation-2026-11-29.md](./head-products-supplier-reconciliation-2026-11-29.md)），本文补齐另外五家头部 ERP，回答三个问题：
> 1) 除 Fusion 外，是否有人把「供应商对账单」做成**一等单据对象**？
> 2) 「待开票」与「发票」之间的差异，各家用什么机制兜住（拦截 / 审批 / 核销 / 补差）？
> 3) 哪些结论能推翻或修正 Part 1 给出的平台落点？
>
> 取证等级：**A** = 厂商官方文档/帮助中心直接取证；**B** = 厂商官方产品页或官方社区（偏营销/概述，细节不足）；**C** = 第三方实务文章（仅用于确认「某能力是否存在」，不作唯一依据）。
> 数据截止：2026-11-29。

## ① 摘要

1. **六家里只有金蝶把「采购对账单」做成正式单据**，但它的终点不是发票，而是**应付单**：对账单确认后生成「暂估应付单 / 业务应付单」，业务应付单再下推采购发票。[cite:13][cite:14] 「对账单 → 发票」在主流 ERP 里从来没有一次跳转。
2. **SAP / D365 / NetSuite / Fusion / 用友都没有「供应商对账单」对象**。它们的对账是「派生余额 + 报表 + 发票侧匹配」，其中 SAP 用 `GR/IR 清算科目` 做账实载体，D365/NetSuite 用「收货未匹配账单」的池子。[cite:1][cite:5][cite:10]
3. **用友的对应物是「采购结算」，不是对账单**：把采购发票与采购入库单按明细配对、确定入库成本并回冲暂估；它是**配对动作**，不产生可流转的对账单据。[cite:17][cite:18]
4. **差异处置只有三种范式**：①SAP = 硬拦截（付款冻结 + `MRBR` 释放事务）；②D365 / NetSuite = 差异路由审批（工作流）；③金蝶 / 用友 = 核销 + 补差（应付调整单 / 结算回冲）。本平台现有的 `match_status=exception + override` 属 Fusion 范式，最接近 ②，但不带审批人。[cite:4][cite:9][cite:10][cite:15][cite:18]
5. **容差配置有四种粒度**：Fusion 模板回落、SAP 容差键 + 容差组、D365 策略层级覆盖（法人→供应商→物料→PO 行可覆盖）、NetSuite 物料级 `Match Bill to Receipt`。本平台的「四维参数 + `specificity_rank`」与 D365 的层级覆盖同构，**不需要新模型**。[cite:3][cite:6][cite:7][cite:10]
6. **「预付」在五家里都是独立对象**（SAP 预付定金/预付发票、D365 预付发票、NetSuite `Vendor Prepayment`、Fusion `Prepayment`、金蝶/用友预付单），没有一家把它塞进普通发票当余额字段。这反向印证 Part 1 对 `D-VI-17` 的判断。[cite:12]
7. **供应商协作开票是普遍能力而非差异化能力**：SAP Business Network、D365 Vendor collaboration workspace、NetSuite 供应商中心、金蝶供应商协同、用友 SCC 都有「草稿 → 提交 → 审批/拒绝 → 重提」状态机。**本期不自建门户**的结论不变，但状态机口径可直接复用。[cite:8][cite:9b][cite:16]
8. **对 Part 1 的两处修正**：①「金蝶/用友有对账单可下推发票」表述不准确——金蝶是「对账单 → 应付单 → 发票」两跳，用友无对账单；②「本平台更接近 Fusion」成立，但 D365/NetSuite 的**差异路由审批**比 Fusion 的 holds 更轻、更可落地，建议 P1 吸收其最小形态（例外指派处理人 + 处置动作三选一）。

## ② 研究范围与方法

| 产品 | 版本口径 | 关注模块 | 取证 |
|---|---|---|---|
| SAP S/4HANA | S/4HANA 2023+（MM-IV / FI-AP） | 采购订单、收货、发票校验（MIRO / Supplier Invoice）、GR/IR、ERS、预付款 | A + C |
| Microsoft Dynamics 365 Finance | 10.0.x | Procurement and sourcing、Accounts payable（发票匹配策略、待定供应商发票、供应商协作） | A |
| Oracle NetSuite | 2024.x+ | Purchase Order、Item Receipt、Vendor Bill、3-Way Match 审批工作流、Vendor Prepayment | A |
| 金蝶云星空 | 当前企业版 | 采购管理（采购对账单 / 采购业务对账）、应付款管理、供应商协同 | B |
| 用友 U8+ / BIP | U8+ 16.x、YonBIP | 采购结算、暂估回冲、采购发票、应付、SCC 协同 | B + C |
| Oracle Fusion | 25C/26B | （Part 1 已取证，本文仅作横向列） | A |

**方法**：每家产品先定「待开票口径」，再定「对账载体」，最后定「差异处置与纠偏手段」三段；只写官方可查的能力，社区/第三方资料仅用于交叉确认。

**术语统一**：本文「对账单」= 可流转、可确认、可作为下游单据来源的**单据对象**；「台账/报表」= 只读派生结果。两者不可混称——这是 Part 1 与本文的共同判定标准。

## ③ 全景对照表

| 维度 | SAP S/4HANA | D365 Finance | NetSuite | 金蝶云星空 | 用友 U8/BIP | Oracle Fusion | 本平台现状 |
|---|---|---|---|---|---|---|---|
| 待开票口径 | 收货未开票（GR/IR 清算科目余额） | 产品收货未匹配账单 | Item Receipt 未 Bill（物料级开关） | 入库/退料/收料未开票（按对账方案取数） | 入库未结算、暂估应付 | 收货应计 / 未开票收货 | `qty_invoiceable − 已开票量` 派生 |
| 对账单对象 | **无** | **无** | **无** | **有**（采购对账单 / 采购业务对账） | **无**（有「采购结算」配对动作） | **无** | **无**（Part 1 建议只读台账） |
| 对账载体 | GR/IR 余额 + 供应商行项目 + 采购订单历史 | 待定供应商发票 + 匹配差异 | 3-Way Match 审批工作流 + 账单列表 | 对账单（双方线上确认） | 采购结算 + 暂估回冲 | 四张报表 + 门户 | 待开票台账（拟建） |
| 开票入口 | MIRO / Supplier Invoice app / ERS / 计划发票 / 寄售结算 | 发票登记簿 → 发票审核日记账 / 供应商协作工作区 | Vendor Bill（可由 PO/收货生成）/ 供应商中心 | 业务应付单下推 / 手工 | 采购发票（关联入库单）/ 结算 | 手工 / 门户 / 导入 / ERS | 手工草稿 |
| 匹配严格度 | 2/3 路 + GR-based IV 标识 | 2 路 / 3 路 / 费用匹配 + 策略层级覆盖 | 2 路 / 3 路（SuiteApp 工作流） | 入库/收料/发票匹配 | 订单/入库/发票三单匹配 | 2/3/4 路 + 两个正交开关 | `po_based` / `gr_based` + 拒收折抵 |
| 容差粒度 | 容差键 + 容差组（`OMR6`） | 法人→供应商→物料→供应商+物料→PO 行（可覆盖） | 工作流内设金额/数量/价格容差；物料级 Bill-to-Receipt | 对账方案 / 立账类型驱动 | 采购参数 + 结算 | 供应商模板 → 全局回落 | 四维参数 + `specificity_rank` |
| 差异处置 | 付款冻结 + `MRBR` 释放 | `Require approval` → 工作流审批 | 自动路由主管审批 | 核销 + 应付调整单补差 | 结算差异 → 入库调整/回冲 | 匹配 holds + 手工放行路由 | `match_status=exception` + `override` |
| 暂挂载体 | 发票付款冻结（block） | 待定供应商发票（未过账） | 审批状态（Pending Approval） | 应付单审核状态 | 应付单审核 / 冻结 | 独立 holds 表 | `match_status` 列 |
| 预付 | 预付定金 / 预付发票（独立） | 预付发票（独立） | `Vendor Prepayment`（独立，可 Auto-Apply） | 预付单 | 预付款单 | Prepayment 发票（独立） | 付款域未建 |
| 红冲/纠偏 | 贷项凭证、冲销 | 贷项通知单、冲销 | 贷项账单（Vendor Credit） | 红字应付单 / 应付调整单 | 红字发票 / 红字应付 | Credit / Debit Memo | 红字发票（`reversal_of_invoice_id`） |

## ④ SAP S/4HANA：GR/IR 是账实载体，容差键决定「拦不拦」

### 4.1 待开票口径：一张清算科目，不是一个单据

SAP 把「货已收、票未到」压进 **GR/IR 清算科目**（收货时借存货/费用、贷 GR/IR；发票校验时借 GR/IR、贷应付）。因此「待开票」在 SAP 里的可查询形态是：

- **GR/IR 余额**（按供应商 / PO / 科目下钻）；
- **供应商行项目**与**采购订单历史**（看某行已收多少、已开票多少）；
- **期末对账**：`Monitor GR/IR Account Reconciliation` Fiori 应用 + 自动清账作业（`F.13` 一类）+ 手工调整（`MR11`）。[cite:1]

> 结论：SAP 与 Fusion 同构——**无对账单对象**，对账是「科目余额 + 行项目 + 期末清账作业」。

### 4.2 开票入口：MIRO 为内核，外围是自动化

| 入口 | 说明 | 与「对账」的关系 |
|---|---|---|
| MIRO / `Supplier Invoice` 应用 | 采购发票校验的标准入口，录头/行、参照 PO/收货、执行匹配与容差判断 | 对账发生在**这里**（输入发票时校验） |
| ERS（Evaluated Receipt Settlement） | 收货后按 PO 价自动生成发票，无需供应商来票 | 对账被「收货即结算」替代，适合低风险物料 [cite:2] |
| 计划发票（Invoice Plan） | PO 上按里程碑/周期排定发票计划，到期生成 | 结算节奏由计划决定，而非对账结果 [cite:2] |
| 寄售/管道结算 | 按消耗结算（Consignment Settlement） | 与 Fusion `Consumption Advice` 对应，是「先有结算凭证再开票」的例外 [cite:2] |

### 4.3 匹配与容差：`GR-based IV` + 容差键

- **匹配严格度**：由采购订单行上的 **GR-based IV（基于收货的发票校验）标识**决定——未勾选时按 PO 数量/金额校验（2 路），勾选后还必须逐笔对应收货（3 路），支持分批开票与分批收货对位。[cite:1]
- **容差**：`OMR6` 配置**容差键**，常用 `PP`（价格差异）、`DQ`（数量差异）、`BD`（百分比）、`BR`（绝对金额）。发票超限即**冻结**（payment block）。
- **方向性**：只有「发票数量/价格**高于** PO/收货且超容差」才拦；少开票不拦。这与 Fusion、与本平台 `qty_invoiceable` 单向容差一致。[cite:3]

> 与 Fusion 的差别：Fusion 是「模板 → 全局」两级回落；SAP 是「容差组 + 容差键」配置矩阵。两者都需要「按维度分别设阈值」，本平台的四维参数已覆盖。

### 4.4 差异处置：硬拦截 + 释放事务

| 机制 | 行为 |
|---|---|
| Payment block（发票冻结） | 超容差/数量不符时发票可过账但被冻结，不可付款；冻结原因码区分「差异 / 手工 / 随机」 |
| `MRBR`（Release Blocked Invoices） | 批量释放被冻结发票；只有差异已消除（补收货、改价、开贷项）才放得掉 [cite:4] |
| Park / Hold | 发票暂存不占用凭证号、不进入应付；与「冻结」是两个层级 |
| 贷项凭证 / 冲销 | 唯一纠偏手段；不原地改已过账发票 |

**关键设计点**：SAP 的冻结是**发票级单一状态 + 原因码**，而不是「多条 holds」。这与 Fusion 的 `AP_HOLDS_ALL` 多 holds 模型相反——说明「holds 要不要独立建表」取决于是否要**同一张发票同时挂多类问题并分别授权解除**。本平台当前只有匹配类例外，用 `match_status` 足够。

### 4.5 对本平台的启示

1. 「待开票」可以不落表，靠 GR/IR（本平台对应 `done`/`qty_invoiceable` 派生）即可；但**必须能按供应商 + PO 行下钻**，否则财务无法对账。
2. `gr_based` 的语义应明确为「逐收货行对位、支持分批」——本平台 `vi_match_mode=gr_based` 已如此，无需改。
3. 差异处置**不需要**引入 payment block 字段（呼应 `D-VI-17`）；等付款域建设时，按「发票级冻结 + 原因码」而非「多 holds 表」起步即可，成本更低。

## ⑤ Microsoft Dynamics 365 Finance：策略层级 + 两段式过账 + 差异审批

### 5.1 待开票口径与对账载体

D365 的待开票 = **已过账产品收货（Product receipt）但尚未匹配到供应商发票的数量**。它没有对账单对象，实务用「待定供应商发票（Pending vendor invoice）列表 + 采购订单行上的已开票量」完成对账。[cite:5]

> 与 Fusion 的 `Uninvoiced Receipts`、SAP 的 GR/IR 余额同构，只是查询入口不同。

### 5.2 匹配策略：唯一提供「五级覆盖」的产品

D365 的匹配策略（matching policy）按以下顺序解析，**越具体越优先**，且允许在 PO 行上覆盖：

```
法人（Accounts payable parameters）
  └─ 供应商
       └─ 物料
            └─ 供应商 + 物料
                 └─ 采购订单行（Allow matching policy override）
```

匹配类型：**2 路**（发票净单价 vs PO 净单价）、**3 路**（再加发票数量 vs 产品收货数量）、**费用匹配**（发票杂费 vs PO 杂费）。[cite:6][cite:7]

> 这是五家里**最接近本平台 `control_parameter_def` + `specificity_rank`** 的模型：都是「按维度逐级特化、后者覆盖前者」。本平台已具备该能力，**不需要新建匹配方案对象**（印证 Part 1 的 `D-VI-20`）。

### 5.3 两段式过账：登记 ≠ 过账

| 阶段 | 单据 | 副作用 |
|---|---|---|
| 登记 | **发票登记簿（Invoice register）** | 生成待定供应商发票，**不进应付、不占额度**，可暂存待补资料 |
| 审批过账 | **发票审核日记账（Invoice approval journal）** | 复审后过账，形成应付 |

参数 `Post invoice with discrepancies = Require approval` 时，**有差异的发票一律转为「待定供应商发票」等审批**，而不是直接拦截报错。[cite:9]

> 对本平台的意义：`draft / submitted / posted` 三段已经等价表达「登记 / 待审 / 过账」，**不需要新增状态**；缺的是「差异必须有人批准」这一层路由。

### 5.4 供应商协作：状态机可直接复用

D365 的 **Vendor collaboration invoicing workspace** 按状态分桶：`Draft`（未提交）→ `Submitted`（已提交未批准）→ `Approved`（已过账未付）→ `Paid` → `Rejected`。供应商可从 PO 开票或「从零开票」（费用类，不关联 PO）。[cite:8][cite:9b]

> 与 Fusion Supplier Portal 的 `Incomplete / Pending Import` 一一对应：**草稿态不入账、提交后进审批**。两家都证明「门户的核心是状态机，不是页面」。

### 5.5 对本平台的启示

1. **吸收「差异路由审批」的最小形态**：`match_status=exception` 时要求填 `exception_owner`（处理人）+ 处置动作（补收货 / 改价 / 开贷项 / 接受差异），比 Fusion 的 holds 表轻，比当前「override 一句话」重。P1 可做，不新建表。
2. **确认「登记态不占量」**：D365 的发票登记簿不产生应付，与本平台 Part 1 `OQ-3`「草稿不占量」一致——两家独立产品同口径，可作为 `OQ-3` 的裁决依据（仍留业务确认）。
3. **容差层级覆盖**：直接复用现有 `specificity_rank`，无需新增对象。

## ⑥ NetSuite：把「3 路匹配」做成审批工作流

### 6.1 待开票口径与载体

待开票 = **Item Receipt 已入库、未开 Vendor Bill**。控制粒度是**物料级开关** `Match Bill to Receipt`（物料记录上勾选后，账单数量必须对应收货数量，等价于 3 路；不勾选即 2 路）。[cite:10]

无对账单对象；对账靠「收货未开票查询 + 账单列表 + 采购订单已开票量」。

### 6.2 3-Way Match Vendor Bill Approval Workflow

NetSuite 的 3 路匹配不是「验证时报错」，而是**工作流**：

```
Vendor Bill 提交
  → Approval Routing（初始校验）
      ├─ 无差异 → 自动批准（Approved）
      └─ 有差异 → 路由给主管（Pending Approval）
                    ├─ 批准 → Approved
                    └─ 拒绝 → Rejected（供应商/采购修改后重提）
```

差异包括数量、单价、金额超容差；容差在工作流配置中按金额/数量/百分比设定。Bills 的差异信息（发票、PO、收货、备注）一并推送给审批人。[cite:10][cite:11]

> 与 D365 的 `Require approval` 同范式：**差异 = 转审批，不是 = 报错**。这是与本平台 `match_status=exception` 最大的行为差异——本平台当前停在「状态标记 + override」，没有把「谁批准、批了什么」结构化。

### 6.3 预付：独立交易，可自动冲抵

`Vendor Prepayment` 是独立交易类型，先付款后开票；账单到来后用 **Auto-Apply** 自动冲抵（也可手工核销）。[cite:12]

> 印证：预付是「付款域对象」，不是发票的一个字段或余额。

### 6.4 对本平台的启示

1. 3 路开关做在**物料级**（NetSuite）而非单据级（Fusion 的 `Invoice Match Option`）——本平台按「单据类型/行类型/物料组」分层解析（`D-VI-9`），已覆盖该粒度，无需改。
2. 若做「差异审批」，最小集是：例外行 → 指派审批人 → 批准/拒绝 → 拒绝必须填原因并回流到草稿。**不新建审批引擎**，复用平台既有工作流能力即可。

## ⑦ 金蝶云星空：唯一「对账单是一等对象」的产品

### 7.1 采购业务对账：双方确认 + 生成下游财务单据

金蝶的「采购对账单」是可流转单据，核心特征（官方帮助中心）：

- **发起方**：企业方或供应商均可发起；
- **取数维度**：按**入库 / 退料 / 收料**对账（业务人员按场景选）；
- **双方确认**：对账发布后由双方线上确认，确认后可调整业务数量、价格；
- **下游**：确认后**由企业方按对账单生成下游财务单据**，完成对账流程。[cite:13][cite:14]

### 7.2 对账方案：立账类型决定「对账后生成什么」

这是最关键的一条——对账单**不直接生成发票**，而是按「立账类型」生成应付类单据：

| 立账类型 | 可选的单据转换 | 结果 |
|---|---|---|
| **暂估应付单** | 暂估应付单 → 下推**财务应付单** | 先暂估、后到票调整 |
| **业务应付单** | 业务应付单 → 下推**采购发票** | 业务应付即「准发票」 |

且官方明确：**不支持自定义单据转换、不支持单据合并**。[cite:14]

### 7.3 暂估体系：应付单与发票的核销 + 补差

标准流程（官方《采购入库核算应用》）：

```
采购入库单审核
  → 一次性下推应付单（确认暂估成本）
  → 实际收到发票时，应付单与发票核销
      └─ 有差异 → 生成应付调整单 → 调整入库成本
```

另有「非标准流程」：**应付单当发票用**——收到发票才下推应付单。这一分支说明金蝶自己也承认「暂估应付」与「业务应付」是两套口径，靠**立账类型**切换。[cite:15]

供应商协同侧：供应商可在协同平台查看「标准应付单 + 业务类型=暂估应付」的应付单，**作为开票依据**。[cite:16]

### 7.4 对本平台的启示

1. 金蝶能做「对账单 → 应付单 → 发票」的前提是**存在「暂估应付 / 业务应付」双立账体系**。本平台无暂估应付域，直接照搬会造出第二真源。
2. **可借的最小能力**：对账的「双方确认」留痕 + 「按入库/退料/收料取数」的取数口径。前者 Part 1 已列为 `OQ-5`（P3 选项），后者对应本平台 `qty_invoiceable` 的扣减口径（退供应商/报废）。
3. **不可借**：三级下推（对账单 → 应付单 → 发票）。平台已用 `doc_flow` 表达配对，再叠一层应付单等于重复记账。

## ⑧ 用友 U8 / BIP：「采购结算」是配对动作，不是对账单

### 8.1 U8：采购结算 + 暂估回冲

- **采购结算**：把**采购发票与采购入库单按明细匹配**，确定采购入库成本；可「按发票列表匹配」自动勾选入库单明细后结算。[cite:18]
- **暂估**：货到票未到时按暂估价入账；下月发票到后做采购发票并结算，存货核算做「结算成本处理」，按**单到回冲 / 月初回冲 / 调差**三种模式冲回暂估。[cite:17]
- 全流程：`采购入库 → 暂估入账 → 发票到 → 采购结算 → 暂估回冲 → 确认应付`。

### 8.2 BIP：采购发票是「业务属性 + 财务属性」的双重单据

官方帮助中心表述：采购发票**与采购入库单关联，同时代表从供应商收到的实际税务发票**，是后续核算采购成本与应付立账的依据；已审核的采购发票可进行采购结算；发票协同面向采购企业提供「接收 / 查看 / 核实供应商开具的发票」。[cite:19]

BIP 采购云的对外表述补充：**订单、入库、发票三单自动匹配**，差异自动标记并推送双方线上核对；对账结果为结算提供业务依据。[cite:20][cite:21]

### 8.3 与本平台的对照

| 用友概念 | 本质 | 本平台对应 |
|---|---|---|
| 采购结算（U8） | 发票 ↔ 入库单的**配对动作**，确定成本 | `doc_flow` 边 + `receipt_line` ↔ `vendor_invoice_line` |
| 暂估 / 暂估回冲 | 货到票未到的成本暂记 + 次期冲回 | **无**（无 GL/成本域） |
| 采购发票（BIP） | 业务 + 财务双重属性，应付立账依据 | `vendor_invoice`（`posted` 即应付依据） |
| 三单自动匹配 + 差异标记 | 校验 + 差异提示，人工核对 | `match_status` + `match_exception_reason` |

**结论**：用友没有「对账单」，它的「对账」= 结算配对 + 差异标记。这与本平台「doc_flow 配对 + 匹配例外」同构，**支持 Part 1「不建对账单」的结论**；同时说明「暂估」是成本/GL 域能力，本平台不该做。

## ⑨ 横向结论：七个共性、五个分歧

### 9.1 七个共性（可直接作为平台设计的不变量）

| # | 共性 | 证据（跨产品） | 对平台的含义 |
|---|---|---|---|
| C1 | 「待开票」都是**派生口径**（收货量 − 已开票量），不落事实表 | SAP GR/IR、D365 待定发票、NetSuite 未 Bill 收货、金蝶对账取数、用友结算差额 | 维持 Part 1「只读台账」；**禁止**落 `uninvoiced_qty` 缓存列 |
| C2 | 匹配发生在**发票侧**，不在对账侧 | 六家一致 | 不新建「匹配单据」；`match_status` 留在发票行 |
| C3 | 差异处置只有三种范式：**硬拦 / 转审批 / 核销补差** | SAP `MRBR`；D365 `Require approval`；NetSuite 审批工作流；金蝶应付调整单；用友结算回冲 | 平台选「转审批」最轻；已有 `exception + override` 是其退化形态 |
| C4 | 纠偏唯一手段是**贷项/红字**，绝不原地改已过账单据 | SAP 贷项、D365 贷项通知单、NetSuite Vendor Credit、金蝶红字/调整单、Fusion Credit Memo | 维持 `reversal_of_invoice_id` 红冲链 |
| C5 | **预付是独立对象**，不是发票字段 | NetSuite `Vendor Prepayment`、D365 预付发票、SAP 预付定金、Fusion Prepayment、金蝶/用友预付单 | 维持 `D-VI-17`；付款域建 `prepayment` 对象 |
| C6 | 供应商协作的核心是**状态机**，不是页面 | Fusion `Incomplete → Pending Import`；D365 `Draft → Submitted → Approved → Paid → Rejected`；NetSuite 审批状态机；金蝶/用友协同 | 本期不自建门户；若做，先定状态机与「拒绝后谁可改」 |
| C7 | 容差**按维度配置**，无一家写死在单据上 | SAP 容差键+容差组；D365 五级覆盖；NetSuite 物料级开关；Fusion 模板回落 | 维持 `control_parameter_def` + `specificity_rank` |

### 9.2 五个分歧（必须做选择，不能「都要」）

| # | 分歧 | 各方立场 | 本平台选择 |
|---|---|---|---|
| D1 | 对账单是否为**一等对象** | 金蝶：是（且分暂估/业务两种立账）；其余五家：否 | **否**。金蝶成立的前提是「暂估应付 + 财务应付」双立账，平台无此域 |
| D2 | 差异处置**时点** | 金蝶/用友：发票前（对账/结算阶段消化）；SAP/D365/NetSuite/Fusion：发票后（校验阶段消化） | **发票后**（与平台单据骨架一致） |
| D3 | 差异**承载形态** | SAP：发票级单一冻结 + 原因码；Fusion：多 holds 表；D365/NetSuite：审批状态 | **匹配例外走 `match_status`**；付款/账户类等付款域再按「冻结 + 原因码」起（比 holds 表轻） |
| D4 | 容差**粒度** | 物料级（NetSuite）到五级覆盖（D365）不等 | **四维参数 + `specificity_rank`**（与 D365 同构，无需新对象） |
| D5 | 「草稿是否占可开票量」 | Fusion 门户：**保存即占量**；D365 登记簿：**不占量** | **不占量**（过账才占）。见 ⑫ `OQ-8` |

## ⑩ 对平台的结论（相对 Part 1 的增量）

### 10.1 Part 1 结论的复核

| Part 1 结论 | 本文复核 | 依据 |
|---|---|---|
| 不新建「对账单」对象 | **成立**（强化） | 六家中五家无此对象；金蝶的前提平台不具备（D1） |
| 补「只读待开票台账」 | **成立** | C1：六家一致靠派生口径 |
| 补「台账 → 发票草稿」桥接动作 | **成立** | 金蝶的两跳证明「落到草稿」比「落到应付单」更安全 |
| 差异原因枚举 | **成立**（需扩展为「原因 + 处置 + 归属」三元组） | C3：三家都用「审批 + 处置」而非单纯标记 |
| 不建供应商容差模板（TBD-12） | **成立** | D4：D365 层级覆盖与平台 `specificity_rank` 等价 |
| 不预埋 `payment_block`（D-VI-17） | **成立** | C5 + D3：三家都把冻结/holds 独立于发票主体 |
| `OQ-3` 草稿是否占量 | **证据分裂**（Fusion 占 / D365 不占）→ 平台取「不占」 | D5 |

### 10.2 可采纳（按优先级）

| 优先级 | 建议 | 采纳自 | 落点 | 成本 |
|---|---|---|---|---|
| **P0** | 待开票台账视图 + 台账→发票草稿桥接 + 差异原因枚举 | Part 1 + C1 | `v_supplier_uninvoiced` / `build_invoice_draft_from_uninvoiced` | 中 |
| **P1** | 例外「原因 + 处置动作 + 处理人」三元组；处置动作四值：补收货 / 改价 / 开贷项 / 接受差异 | D365 `Require approval` + NetSuite 审批工作流 | `vendor_invoice_lines` 补 `exception_owner` / `exception_disposition`（不新建审批引擎） | 低 |
| **P1** | 「登记态不占量、过账才占量」写入口径文档 | D365 发票登记簿 | 文档 + 校验（`posted` 才写 `ap_match` 边） | 极低 |
| **P2** | 供应商对账查询页（供应商 × PO 行 × 待开票/已开票/在途） | SAP 行项目 + Fusion 报表组合 | 视图 + 只读页 | 中 |
| **P2** | `explain_uninvoiced_gap(supplier, po)`：解释「差额从哪来」 | 金蝶取数维度（入库/退料/收料） | 只读服务 | 低 |
| **P3** | 可选「对账确认」：选择集 + 双方确认留痕 + 生成草稿（**不生成应付单**） | 金蝶对账单最小子集 | 独立轻对象或确认记录表 | 高（需业务强需求） |

### 10.3 明确不采纳

| 不采纳项 | 出处 | 理由 |
|---|---|---|
| 对账单 → 应付单 → 发票 三级下推 | 金蝶 | 平台无暂估应付域；三级下推会产生第二真源（`doc_flow` 已表达配对） |
| 「采购结算单」作为独立对象 | 用友 U8 | 结算 = 配对动作，平台 `doc_flow` 边已覆盖；建单等于重复记账 |
| 暂估应付 / 财务应付双立账 | 金蝶/用友 | 属成本 / GL 域，平台无 GL |
| 容差组 + 容差键配置体系 | SAP `OMR6` | 平台四维参数 + `specificity_rank` 已覆盖（D4） |
| 多 holds 表 | Fusion `AP_HOLDS_ALL` | 无付款域时纯负担；付款域建时按「冻结 + 原因码」起步（D3） |
| 发票级 `payment_block` 列 | SAP | 维持 `D-VI-17`：无码表的单值枚举 = 幽灵枚举 |
| 「保存即占量 + 草稿阻塞关账」 | Fusion 门户 | 门户未建，不提前引入（D5） |

### 10.4 新增规则（接 Part 1 的 `R-UNINV-01..04`）

| 规则 | 内容 | 校验点 | 错误码 |
|---|---|---|---|
| **R-UNINV-05** | 例外行必须有归属与处置：`match_status=exception` 时 `exception_owner` + `exception_disposition` 必填；`disposition` 为空不得 `override` | 发票提交 / override 动作 | `EXCEPTION_UNOWNED` |
| **R-UNINV-06** | 对账确认（若启用 P3）**不产生事实**：不改 `qty_invoiceable`、不改库存、不生成应付；仅产出「选择集 + 确认留痕 + 草稿」 | 对账确认动作 | `RECON_CONFIRM_NO_FACT` |
| **R-UNINV-07** | 已过账发票的差异不得原地改数：补差走贷项/红字或调整单；`posted` 后行金额只读 | 发票编辑 / 过账 | `POSTED_INVOICE_IMMUTABLE` |

> `R-UNINV-05` 是本文唯一建议**近期落地**的新规则；`R-UNINV-06` / `R-UNINV-07` 分别在 P3 与既有 `R-VI` 系列下生效（`R-UNINV-07` 与现有「过账后不可改」校验重合，落地时只做引用，不新增实现）。

### 10.5 与既有 spec 的接点

| 既有条目 | 接点 |
|---|---|
| `spec-vendor-invoice-object-model` §5.2 `qty_invoiceable` | 台账基数，本文不改口径 |
| 同 spec `D-VI-17`（不预埋 `payment_block`） | 本文强化（C5 + D3） |
| 同 spec `TBD-12`（不建容差模板对象） | 本文强化（D4） |
| 同 spec `D-VI-9`（匹配模式多级解析） | 与 D365 五级覆盖同构 |
| `spec-outsourcing-operation` §25 动作/视图/守卫 | `build_invoice_draft_from_uninvoiced` 应挂 `vendor_invoice` 对象、走拦截器守卫，不新建 guards 模块 |
| Part 1 §8.4 拟新增对象 | 本文补充 `exception_owner` / `exception_disposition` 两列（若 P1 通过） |

## ⑪ 跨产品反模式（补 Part 1 的 10 条）

| # | 反模式 | 谁踩过 / 为何危险 |
|---|---|---|
| A1 | 把「对账单」做成发票的必经前置节点 | 只在「暂估应付 + 财务应付」双立账体系下成立；单立账体系照搬会导致每笔采购多一张单据、多一次状态流转 |
| A2 | 用应付单当发票（金蝶「非标准流程」） | 同一笔负债被两张单据表达，对账时无法判断谁是事实源 |
| A3 | 差异只标记、不指派 | 例外池会腐烂：没人认领的差异永远停在 `exception`，最后被批量 override 掩盖 |
| A4 | 容差写死在单据/类型上 | 无法按供应商 / 物料特化，最终只能靠人工 override |
| A5 | 先学门户（保存即占量 + 草稿阻塞关账），后建内部匹配 | 内部匹配未稳定就引入外部写入方，会把「占量口径」变成跨组织争议 |
| A6 | 把「待开票」落成缓存列 | 六家全部用派生口径；落列即引入对账不一致风险（C1） |

## ⑫ 待决问题（接 Part 1 的 `OQ-1..5`）

| ID | 问题 | 本文证据 | 建议 |
|---|---|---|---|
| OQ-6 | 例外是否必须指派处理人？ | D365 / NetSuite 均「差异 → 审批人」；SAP 靠冻结原因码不指派 | 建议**是**（P1，`R-UNINV-05`）；若业务嫌重，退化为「按供应商指派默认处理人」 |
| OQ-7 | 是否需要「对账确认」双方留痕？ | 仅金蝶提供；其余五家无此需求 | 默认**不做**；客户有供应商协同强诉求时按 P3 最小子集做 |
| OQ-8 | 草稿是否占用可开票量？ | Fusion 门户占 / D365 登记簿不占 | 建议**不占**（过账才写 `ap_match` 边）；若未来做门户再单独定 |
| OQ-9 | 是否在 P2 启用 ERS（收货即结算）？ | SAP ERS、Fusion ERS 均成熟；平台已预留 `settlement_mode='ers'` | 建议 P2 评估，前置条件是「匹配 + 容差 + 差异处置」稳定 |

## ⑬ 参考资料

| # | 来源 | 等级 | 用途 |
|---|---|---|---|
| 1 | [SAP F1130 — Explaining Payables Management Processes in SAP S/4HANA（SAP 官方课程 PDF）](https://cdn.training.sap.com/cdn/course-pdf/F1130_EN_Col04_CO_A4.pdf/G/EN/F1130/004) | A | GR/IR 对账、应付发票处理、ERS |
| 2 | [SAP PRESS — Automatic Settlements（ERS / Consignment / Invoicing Plan 目录）](https://www.sap-press.com/sap-erp-hcm-processes-and-forms_3124/toc/370) | B | ERS、寄售结算、计划发票 |
| 3 | [VoiSAP — SAP MM Interview Questions（MIRO 容差 OMR6：PP / 数量）](https://www.voisap.com/sap-mm-interview-questions) | C | 容差键与单向拦截 |
| 4 | [Claro — Releasing Blocked Invoices in SAP (MRBR)](https://getclaro.ai/resources/guides/releasing-blocked-invoices-mrbr/) | C | 冻结原因与释放事务 |
| 5 | [Microsoft Learn — Three-way matching policies](https://learn.microsoft.com/en-nz/dynamics365/finance/accounts-payable/three-way-matching-policies) | A | D365 匹配策略 |
| 6 | [Microsoft Learn — 应付帐款发票匹配概览（2 路 / 3 路 / 费用匹配）](https://learn.microsoft.com/zh-cn/dynamics365/finance/accounts-payable/accounts-payable-invoice-matching) | A | 匹配类型定义 |
| 7 | [Microsoft Learn — Set up Accounts payable invoice matching validation（策略覆盖层级）](https://learn.microsoft.com/en-us/dynamics365/finance/accounts-payable/tasks/set-up-accounts-payable-invoice-matching-validation) | A | 法人→供应商→物料→PO 行覆盖 |
| 8 | [Microsoft Learn — Vendor collaboration invoicing workspace](https://learn.microsoft.com/en-au/dynamics365/finance/accounts-payable/vendor-portal-invoicing-workspace) | A | 供应商协作状态分桶 |
| 9 | [Microsoft Learn — Work with accounting distributions, invoice validations, and settlements（Post invoice with discrepancies = Require approval）](https://learn.microsoft.com/uk-ua/training/modules/accounting-distributions-invoice-validation-dyn365-finance/12-record-invoice-match) | A | 差异转审批参数 |
| 9b | [Microsoft Learn — View and create invoices in the supplier portal (preview)](https://learn.microsoft.com/en-us/dynamics365/supply-chain/supplier-engagement/supplier-engagement-portal-invoices) | A | 供应商门户开票状态 |
| 10 | [Oracle NetSuite — 3 Way Match Vendor Bill Approval Workflow](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_4096219721.html) | A | 差异路由审批 |
| 11 | [Oracle NetSuite — 3 Way Match Vendor Bill Approval States](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_4096454192.html) | A | 审批状态机 |
| 12 | [Oracle NetSuite — Vendor Prepayment Application](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_157294424267.html) | A | 预付独立对象 |
| 13 | [金蝶云产品手册 — 采购业务对账](https://help.open.kingdee.com/dokuwiki/doku.php?id=%E9%87%87%E8%B4%AD%E4%B8%9A%E5%8A%A1%E5%AF%B9%E8%B4%A6) | B | 对账单为正式单据、双方确认 |
| 14 | [金蝶云产品手册 — 采购对账方案（立账类型 / 单据转换）](https://help.open.kingdee.com/dokuwiki/doku.php?id=%E9%87%87%E8%B4%AD%E5%AF%B9%E8%B4%A6%E6%96%B9%E6%A1%88) | B | 暂估应付 / 业务应付两条下推路径 |
| 15 | [金蝶云产品手册 — 采购入库核算应用](https://help.open.kingdee.com/dokuwiki_std/doku.php?id=%E9%87%87%E8%B4%AD%E5%85%A5%E5%BA%93%E6%A0%B8%E7%AE%97%E5%BA%94%E7%94%A8) | B | 应付单与发票核销、补差 |
| 16 | [金蝶云产品手册 — 供应商协同（暂估应付单作为开票依据）](https://help.open.kingdee.com/dokuwiki_std/doku.php?id=%E4%BE%9B%E5%BA%94%E5%95%86%E5%8D%8F%E5%90%8C) | B | 协同开票依据 |
| 17 | [用友社区 — 采购入库暂估流程详解（开票确认应付）](https://success.yonyou.com/community/askDetail?aId=b36eee60eca9dfe93f2262a73276e002f45df1dcd68869fd&st=d&themeType=2) | B | U8 暂估与结算 |
| 18 | [用友 U8 案例教程 — 存货核算（采购结算按发票匹配入库单）](https://blog.csdn.net/erplabs/article/details/103862027) | C | 采购结算配对动作 |
| 19 | [用友 BIP 帮助中心 — 采购发票（业务属性 + 财务属性、关联入库单）](https://yonbip.diwork.com/iuap-hc-client/ucf-wh/client/index.html#/detail/st_purinvoicelist1) | B | 采购发票定位 |
| 20 | [用友 — 采购对账怎么做：从对账差异、发票核验到付款申请](https://www.yonyou.com/subject/caigou-liucheng/news/7572) | B | 对账 → 结算业务依据 |
| 21 | [用友 — 采购管理核心能力（订单/入库/发票三单自动匹配）](https://www.yonyou.com/subject/caigou-liucheng/news/5824) | B | 三单匹配与差异标记 |

> 关联：Part 1（Oracle Fusion 单产品深挖）见 [head-products-supplier-reconciliation-2026-11-29.md](./head-products-supplier-reconciliation-2026-11-29.md)。