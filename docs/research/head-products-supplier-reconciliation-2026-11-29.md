# 供应商对账（待开票）→ 发票：Oracle Fusion 能力研究

> 日期：2026-11-29 ｜ 定位：为「工序委外结算 → 采购发票」链条提供头部产品对标，回答两个问题：
> 1) Oracle Fusion 的「供应商对账（待开票）」到底是什么对象/流程？
> 2) 从「对账结果」到「发票（Invoice）」在 Fusion 里怎么走，哪些机制值得本平台采纳？
>
> 方法：以 Oracle 官方 Cloud 文档（25C/26B/24D 等）为一级来源；EBS 文档仅用于说明能力渊源并标注；社区问答仅用于确认「某能力是否存在于 Fusion」，不作为产品能力唯一依据。
> 数据截止：2026-11-29。

## ① 摘要

1. **Fusion 没有「供应商对账单」这个单据对象，也没有「对账后生成发票」的单据转换动作。** 它的「待开票」是**派生口径 + 报表/查询**，不是可流转的单据：`未开票收货`（uninvoiced receipts）、`收货应计`（receipt accrual）、`寄售消耗建议`（consumption advice）三类。[cite:1][cite:2][cite:9]
2. **Fusion 的主流程是「发票先行、验证期匹配」**：供应商先来票（AP 录入 / Supplier Portal 提交），Payables 在 `Validate Invoice` 时做 2/3/4 路匹配、容差判断与暂挂，而不是先做一张对账单再开票。[cite:5][cite:6][cite:7]
3. **「待开票」在 Fusion 有两套口径，必须分开**：①实物采购 = `已收货未匹配发票`（receipt accrual / uninvoiced receipts）；②寄售 = `已消耗未开票`（consumption advice）。前者按收货计时点，后者按消耗/所有权转移时点。[cite:1][cite:2][cite:9]
4. **匹配是「验证」的一部分，不是独立审批环节**：`Validate Invoice` 统一做税率、数量/金额差异、暂挂（holds）、预算资金检查；匹配暂挂只是 holds 的一个子类（另有账户、资金、发票类 holds）。[cite:5][cite:4]
5. **容差按供应商模板解析，缺省回落全局**：数量/金额/价格/汇率等容差不是写死在单据上，而是「供应商容差模板 → Manage Invoice Options 全局」；匹配基数与「发票匹配选项（PO / Receipt）」是两个独立开关。[cite:5][cite:6]
6. **「可开票量」的行业口径 = 收货量 − 不可开票的拒收/报废**：Fusion 4-way 把「检验接受量」作为第四单；本平台已用 `qty_invoiceable = qty_received − Σ qty_rejected(return_to_supplier/scrap)` 等价表达（让步接收/返工仍可开票）。[cite:6][cite:16]
7. **供应商对账的落地载体是「四张查询/报表 + 一个门户」**：Uninvoiced Receipt Accrual Report、Receipt Accrual Reconciliation/Clearing、Supplier Balance Aging、Payables Trial Balance，加 Supplier Portal 的发票历史/状态；Fusion **没有** EBS 的 Supplier Open Balance Letter（社区确认仅有账龄报表）。[cite:1][cite:2][cite:10][cite:11][cite:12]
8. **寄售是唯一「先出对账凭证、再开票」的例外**：`Create Consumption Advice` 按周期汇总消耗生成消耗建议，发票必须匹配到 consumption advice 行，且**一张发票只对应一个 consumption advice 号**；可选 `pay on use` 在使用即付。[cite:9]
9. **对本平台的结论（详见 ⑧）**：不要新造「对账单」对象。应补的是**待开票台账（派生视图）+ 从台账生成发票草稿的桥接动作 + 供应商维度差异报表**；匹配/容差/holds/红冲继续复用现有 `vendor_invoice` 能力，寄售/委外走 `resolve_settlement` 与 `supplier_custody` 事实链。

## ② 研究范围与方法

| 域 | Fusion 模块 | 本文关注点 | 来源等级 |
|---|---|---|---|
| 采购 | Procurement / Self Service Procurement / Supplier Portal | PO、收货、门户开票、供应商协同 | P0 官方 Cloud 文档 |
| 库存与成本 | Receiving / Inventory / Cost Management（Receipt Accounting） | 收货应计、未开票收货、寄售消耗建议 | P0 官方 Cloud 文档 |
| 应付 | Payables（Invoice to Pay） | 发票类型、验证、匹配、容差、暂挂、审批、付款状态 | P0 官方 Cloud 文档 |
| 报表 | Payables / SCM 预定义报表 | 未开票、应计对账、供应商余额账龄、试算平衡 | P0 官方 Cloud 文档 |
| 历史渊源 | EBS Payables / iSupplier / Inventory | 说明能力来源（Supplier Open Balance Letter、Consumption Advice） | P1 Oracle 官方旧文档 / Support |

**术语约定**：本文的「待开票」= 已发生可结算事实（收货/消耗/验收）但尚未被**有效发票**覆盖的数量或金额；「对账」= 将该口径与供应商账面/发票进行比对并解释差异，不特指某张单据。

## ③ 概念与术语对位表

| Oracle Fusion | 含义 | 本平台对应 | 差异/备注 |
|---|---|---|---|
| `Receipt` / `Receipt Line` | 收货事实（可含检验接受） | `receipt` / `receipt_line` | 平台已把服务验收也归入 receipt（`schedule_kind='service'`） |
| `Uninvoiced Receipts` | 已收货、尚未被发票匹配的数量/金额 | 派生量：`qty_invoiceable − 已开票量` | Fusion 是报表口径；平台可由 `doc_flow(ap_match)` 视图派生 |
| `Receipt Accrual` | 收货时（或期末）确认的暂估负债 | **无**（平台无 GL/应计域） | 只可做「待开票金额」报表，不做会计分录 |
| `Consumption Advice` | 寄售消耗建议，供应商据此开票 | 委外：`resolve_settlement` + 保管事实 | 平台无独立单据；以收货行/工序结算为锚 |
| `Consignment Agreement` / `pay on use` | 寄售协议；使用即付 | 供应商保管 + 寄售结算 | 平台 `stock_segment_type='supplier_custody'` 表达保管权 |
| `Invoice`（Standard / Credit / Debit / Prepayment） | 应付发票四类 | `vendor_invoice` 的 `document_category`/`direction` | 平台另有调整单、红字单等类型种子 |
| `Invoice Validation` | 验证：税、匹配、容差、holds、预算 | `match` + `post` 前置校验 | 平台把「匹配」与「过账」分开，Fusion 验证是统一入口 |
| `Match Approval Level`（2/3/4-way） | 2/3/4 路匹配严格度 | `vi_match_mode = po_based / gr_based` + 4-way 折抵 | 平台用拒收处置折抵表达 4-way |
| `Invoice Match Option`（PO / Receipt） | 匹配对象是 PO 还是收货 | `po_based` / `gr_based` | 与匹配级别正交 |
| `Tolerance Template` | 供应商级容差模板 | `control_parameter_def` 四维参数 | 平台无模板对象（TBD-12 已裁决不建） |
| `Hold`（AP_HOLDS_ALL） | 暂挂：账户/资金/发票/匹配 | `match_status=exception` + `override` | 平台无独立 holds 表（D-VI-17 不预埋） |
| `OK to Pay` / `Validated` / `Unpaid` / `Paid` | 可付款/已验证/未付/已付 | `status=posted` + 后续付款域（未建） | 平台付款域延后 |
| `Supplier Balance Aging` | 供应商未付发票账龄 | **无**（付款域未建） | 可作为后续应付报表需求 |
| `Payables Trial Balance` | 负债科目余额与明细 | **无**（无 GL） | 不纳入本期 |

## ④ 端到端流程：从「待开票」到「可付款」

```
采购                 收货/消耗                 应付（AP）                         付款
───                 ─────────                ──────────                        ───
PO/协议  ──▶  收货（Receiving） ──▶  收货应计（Receipt Accounting）
                    │                        │
                    │                        ├─ 未开票收货报表/应计对账（查询口径）
                    │                        │
寄售：消耗 ──▶ Consumption Advice ──▶ 供应商开票 / 门户提交
                    │                        │
                    └──────────────▶  发票录入（手工 / Supplier Portal / 导入 / ERS）
                                             │
                                             ▼
                                    Validate Invoice（验证）
                                    ├─ 税计算 / 预扣
                                    ├─ 匹配 2/3/4-way + 容差
                                    ├─ 数量/金额/价格差异 → 匹配 holds
                                    ├─ 账户/资金/预算 → 其他 holds
                                    └─ 审批工作流（金额/未匹配规则）
                                             │
                                             ▼
                                    Validated / Unpaid（可付款）
                                             │
                                             ▼
                                    付款批次 → Paid
```

**关键点**：Fusion 的「对账」发生在**发票之后**（验证期），而不是「先对账、再生成发票」。唯一例外是寄售：`Consumption Advice` 是开票前的正式对账凭证。[cite:1][cite:9]

### 4.1 三种「待开票」的产生方式

| 场景 | 待开票事实 | 何时进入应付 | Fusion 载体 | 本平台对应 |
|---|---|---|---|---|
| 实物采购（库存/费用目的地） | 收货 | 收货即应计，或期末应计 | `Receipt Accrual` / `Create Uninvoiced Receipt Accrual` | `receipt_line` + `qty_invoiceable` |
| 寄售（consignment） | 消耗（所有权转移） | 消耗后按周期出消耗建议 | `Consumption Advice` | `inventory_transactions(CONSUME)` + `supplier_custody` |
| 服务采购 | 验收（Receipt-as-acceptance） | 验收后开票 | Receipt + 3-way | `receipt(schedule_kind='service')` + `service_acceptance_required` |
| 工序委外 | 合格收货（含档位） | 收货后按结算量开票 | OSP 收货 + 3-way | `receipt_line` + `resolve_settlement`（GAP-02 已接） |

## ⑤ 六个关键机制

### 5.1 待开票口径：应计（accrual）不是对账单

Fusion 把「货已收、票未到」拆成两件事：

1. **负债的会计表达**：收货时或期末做 `Receipt Accrual`。库存目的地**总是收货即应计**；费用目的地可选「收货应计」或「期末应计（发票未处理时）」。[cite:1]
2. **业务的可视化表达**：`Create Uninvoiced Receipt Accrual` 只针对「不在收货时应计」且「收货尚未与发票匹配」的 PO，生成应计分录；支持 `Report` 模式先看金额、`Accounting` 模式正式入账，后续期间自动冲回。[cite:2]

对账/清理机制：
- `Match Receipt Accruals`：把 AP 已处理发票金额与收货应计勾对（针对 `Accrue at Receipt` 的 PO）。[cite:3]
- `Adjust Receipt Accrual Balances`：手工清理「无收货但有订单匹配发票」「收货已更正/退回且 PO 已关闭」等历史余额。[cite:1]
- `Accrual Clearing Rules`：按规则自动清理小额差异；大额差异人工核实。[cite:1]

> 启示：Fusion 的「待开票」是**应计 + 报表**，没有一张「待开票单」。本平台无 GL，不应照搬应计分录；应照搬的是「口径定义 + 差异可解释 + 可手工清理」三件事，落在**查询视图 + 差异原因**上。

### 5.2 对账载体：四张报表 + 一个门户

Fusion 没有「供应商对账单」对象，实务上用以下组合完成对账：

| 载体 | 回答的问题 | 粒度 | 来源 |
|---|---|---|---|
| Uninvoiced Receipt Accrual Report | 哪些收货还没开票、金额多少 | 收货/PO/供应商 | [cite:2] |
| Receipt Accrual Reconciliation / Clearing | 应计余额与发票的差异是什么、怎么清 | 收货/发票/科目 | [cite:1] |
| Supplier Balance Aging Report | 供应商还有多少未付、账龄分布 | 供应商/发票 | [cite:10] |
| Payables Trial Balance | 负债科目余额与明细、可下钻 | 科目/供应商/发票 | [cite:11] |
| Supplier Portal「View Invoices」 | 供应商侧看到的发票状态/历史 | 发票 | [cite:13] |

**重要事实**：EBS 有 `Supplier Open Balance Letter`（按供应商列出未结发票、付款、预付款等），但 **Fusion 没有对应报表**；社区问答确认 Fusion 仅有 `Supplier Balance Aging`（只给账龄桶余额）。[cite:12] 这说明「供应商对账单」在 Fusion 也不是一等对象，而是报表组合。

### 5.3 开票入口：四条路，匹配规则相同

| 入口 | 谁发起 | 适用 | Fusion 机制 | 本平台可借鉴 |
|---|---|---|---|---|
| 手工录入（Invoices work area） | 买方 AP | 所有 | 录入头/行、匹配 PO/收货、验证 | 已有草稿录入 |
| Supplier Portal | 供应商 | PO 未开满、标准/ blanket release；可对多张 PO 合并开票 | 在线创建、保存（Incomplete）→ 提交（Pending Import）；可对已开满 PO 开贷项 | **可借鉴「供应商自助开票」但本期不做门户** |
| 导入 / 接口 | 系统 | 大批量 | `AP_INVOICES_INTERFACE` 等 | 可留接口位 |
| ERS / 自动结算 | 系统 | 收货/验收后按 PO 价自动生成 | 自动开票仍需验证与匹配 | 平台已预留 `settlement_mode='ers'`（未实现定时任务） |

Supplier Portal 的关键状态与约束（对平台设计有直接参考价值）：
- 保存 = `Incomplete`；提交 = `Pending Import`；提交后供应商不可改，只能另开贷项冲销。[cite:13]
- 保存时即分配单据序列；**匹配型发票在保存时就会回写 PO 的已开票量**（不是提交时）。[cite:13]
- 处于 `Incomplete` 的供应商门户发票会**阻塞期间关闭**，必须先清理/扫尾。[cite:13]
- 审批被拒后，只有供应商可编辑重提；系统拒绝的，只有买方 AP 可重提；`Force Approve` 需专门权限。[cite:13]

> 启示：如果未来做「供应商自助开票」，必须明确「保存是否占用可开票量」「草稿是否阻塞关账」「拒绝后谁能改」三件事；Fusion 的答案是「保存即占量、草稿阻塞关账、按拒绝来源区分编辑权」。

### 5.4 匹配与容差：2/3/4 路 + 双开关 + 模板化

**匹配级别**（`Match Approval Level`）：
- 2-way：PO 数量与发票数量在容差内；
- 3-way：再加「收货数量」；
- 4-way：再加「检验接受数量」；
- 只有满足级别才可付款。[cite:6]

**两个独立开关**：
- `Invoice Match Option`：匹配对象是 PO 还是 Receipt（决定是否看收货）；
- `Match Approval Level`：匹配严格度（决定是否看收货/验收）。[cite:6]

> 这与本平台的 `vi_match_mode`（`po_based`/`gr_based`）是同一维度；平台把「4-way 的接受量」折成 `qty_invoiceable`（拒收处置扣减），语义等价。

**容差解析顺序**：
1. 供应商有数量/金额容差模板 → 用模板；
2. 无模板 → 用 `Manage Invoice Options` 的全局容差；
3. 验证时检查「订购 / 收货 / 消耗 / 开票」四组数量与金额差异，超限则上匹配暂挂。[cite:5]

容差维度至少包括：数量百分比/绝对值、单价百分比/绝对值、金额绝对值、汇率差异、运费/杂费金额、总额上限。EBS 文档明确「只有发票数量或价格**超过**采购数量/价格且超出容差才上暂挂」，即**少开票不拦、多开票才拦**。[cite:7]

### 5.5 暂挂（Holds）：匹配只是其中一类

Fusion 的 holds 是**独立对象**（`AP_HOLDS_ALL`），不写在发票状态里。分类与处置：

| 类别 | 典型暂挂 | 产生时机 | 解除方式 |
|---|---|---|---|
| 账户类 | 分布账户无效、汇率差异账户无效 | 验证 | 改账户后重新验证（不可手工放行） |
| 资金/预算类 | 资金检查失败、预算不足 | 验证（启用 budgetary control） | 补预算/改账户；部分可手工放行 |
| 发票类 | 发票金额与行合计不符、税差、重复发票 | 验证 | 修正发票/PO 后重新验证 |
| 匹配类 | 开票数量 > 收货数量、单价 > PO 价、金额超上限、未匹配、最终匹配 | 验证 | 补收货/改价/开票贷项；或调整容差后重新验证 |

规则要点：
- **系统 holds 不能手工放行**，必须修正异常条件后重跑验证；只有部分「可手工放行」的 holds 能走 `Holds Resolution` 工作流（可配置路由给经理审批）。[cite:4][cite:8]
- 暂挂阻止付款，部分还阻止生成会计分录（如账户无效）。[cite:4]
- `Invoices` 落地页用 infotile 汇总「不完整 / 新增 / 暂挂与审批 / 预付款 / 到期付款」，暂挂按类型计数并可下钻。[cite:14]

> 启示：平台当前把「例外」压在 `match_status=exception` + `override` 上，对**匹配类**足够；但一旦引入付款域，账户/资金/审批类暂挂必须有独立载体（Fusion 的做法是独立 holds 表），否则会出现「状态列承担多语义」。这与 `spec-vendor-invoice-object-model` 的 D-VI-17（不预埋 `payment_block`）一致：**现在不建，建付款域时按 holds 表建**。

### 5.6 贷项/借项、寄售、期间关账

- **发票四类**：Standard（供应商来票）、Prepayment（预付，验证后状态 Unpaid）、Credit Memo（供应商给贷项）、Debit Memo（供应商未给贷项时买方自建）。[cite:15]
- **贷项是冲销已开票量的标准手段**：Supplier Portal 明确「提交后不可改，需调整就针对同一 PO 行开贷项冲销，PO 随即恢复可开票」。[cite:13]
- **寄售开票**：发票必须匹配到 consumption advice 行，且**一票对一消耗建议号**；启用 `pay on use` 可在使用即付。[cite:9]
- **期间关账**：期末应计在下一期间自动冲回；已开票的收货不再计入期末应计；`Incomplete` 的门户发票阻塞关账，必须先清理。[cite:2][cite:13]

## ⑥ 可直接落地的规则清单（R-FUS）

| # | 规则 | Fusion 依据 | 平台落点 |
|---|---|---|---|
| R-FUS-01 | 待开票量 = 可开票量 − 有效发票已消耗量；只按明细行、按供应商+PO/收货+币种切片 | Uninvoiced Receipts / Match Receipt Accruals | `qty_invoiceable` − `v_doc_flow_consumed_qty` |
| R-FUS-02 | 可开票量以「收货 − 不可开票拒收（退供应商/报废）」为基数；让步接收/返工可开票 | 4-way 接受量 | 平台既有 `qty_invoiceable`（v1.6 口径） |
| R-FUS-03 | 匹配级别与匹配对象正交：先定匹配对象（PO/收货），再定 2/3/4 路 | Match Approval Level + Invoice Match Option | `vi_match_mode` + 参数 |
| R-FUS-04 | 容差按「供应商模板 → 全局」解析；少开票不拦、多开票超容差才拦 | Tolerance Template / Matching Tolerance | `control_parameter_value` 四维（若加供应商维度需评估） |
| R-FUS-05 | 匹配例外必须显式 override 才能过账，且留痕 | Holds release | 平台 R-VI-16 已实现 |
| R-FUS-06 | 重复发票（供应商+发票号）硬拦 | Duplicate invoice check | 平台 R-VI-14 已实现 |
| R-FUS-07 | 发票号在供应商范围内唯一；贷项/借项也占用发票号空间 | `AP_INVOICES_ALL` 唯一性 | 平台同供应商唯一索引已具备 |
| R-FUS-08 | 提交后的发票不可改，只能红冲/贷项 | Supplier Portal 提交后锁定 | 平台 `posted` 后仅允许 reverse |
| R-FUS-09 | 红冲/贷项必须回指原发票与原锚点，并释放已消耗量 | Credit memo / reversal | 平台 `reversed` + 红字边已实现 |
| R-FUS-10 | 待开票清单可按「供应商 / 采购员 / 收货日期 / 账龄」分组，并下钻到收货行 | Uninvoiced Receipt Accrual Report | 需新增只读视图 |
| R-FUS-11 | 寄售/委外按「消耗/合格收货」出结算凭证，一票对一结算批次 | Consumption Advice 1:1 | `resolve_settlement` + 结算批次号（平台以 delivery_line 为锚） |
| R-FUS-12 | 期末冻结待开票口径快照，后续期间不追溯改历史快照 | Period-end accrual | 可选（无 GL 时仅报表快照） |

## ⑦ 异常与逆向处理对照

| 异常 | Fusion 表现 | 标准处置 | 平台对应 |
|---|---|---|---|
| 开票数量 > 收货数量 | 匹配暂挂（Qty billed > Qty received） | 补收货 / 减开票 / 开贷项 | `match_status=exception` + 数量容差 |
| 单价 > PO 价 | 价格暂挂（Price） | 改价 / 供应商贷项 / 调容差 | 平台价格容差 + `vi_price_tolerance` |
| 金额 > PO 行金额 | 金额暂挂（Amt Ord） | 改 PO / 拆票 / override | 平台金额容差 |
| 重复发票 | 重复检查拦截/暂挂 | 取消重复票，保留一张 | R-VI-14 硬拦 |
| 收货后退货 | 4-way 接受量下降；应计需清理 | 供应商贷项 / 手工清应计 | `return_to_supplier` 减 `qty_invoiceable` |
| 发票多开需调减 | Credit Memo | 对同一 PO 行开贷项 | 负向行 / 红字单 |
| 供应商未给贷项 | Debit Memo | 买方自建借项 | 平台 `direction='debit'`（若已建模） |
| 跨期发票 | 期末应计 → 次期冲回 | 期间关账 + 应计冲回 | 无 GL；仅报表口径提示 |
| 汇率差异 | ERV 暂挂/账户 | 修汇率或走差异账户 | 平台汇率容差参数 |
| 门户草稿阻塞关账 | Incomplete 阻塞 | 清理/提交/取消 | 若做门户需同样约束 |

## ⑧ 对本平台的映射建议

### 8.1 结论先行

**不新增「供应商对账单」对象。** Fusion 本身也没有；它的对账能力 = 派生口径 + 报表 + 发票验证期匹配。本平台已有 `vendor_invoice`（匹配/容差/暂挂例外/红冲）与 `qty_invoiceable`（可开票量）两块地基，缺的是**「把待开票事实组织成可查询、可下钻、可一键生成发票草稿」的那一层**。

### 8.2 可采纳项（按优先级）

| 优先级 | 采纳项 | 具体做法 | 对应 Fusion 能力 |
|---|---|---|---|
| P0 | **待开票台账（只读）** | 新增只读视图/服务：按 `供应商 + PO/PO行 + 收货行/结算行 + 物料 + 币种` 聚合 `qty_invoiceable`、`qty_invoiced`（`v_doc_flow_consumed_qty`）、`qty_open`、`amount_open`、`oldest_receipt_date`、`aging_bucket`、`block_reason` | Uninvoiced Receipts / Uninvoiced Receipt Accrual Report [cite:1][cite:2] |
| P0 | **台账 → 发票草稿** | 选中行后预填锚点（`receipt_line_id` / `delivery_line_id` / `schedule_id`）、数量=open、单价=PO 价/结算价、税码；生成 `draft`，后续仍走 match/post；支持按供应商+PO 合并成一张票 | PO 默认 / Supplier Portal 开票 [cite:13] |
| P0 | **差异原因枚举** | `block_reason ∈ {未收货, 已退货, 已开票, 红冲中, 价格差异, 数量容差, 重复发票, 锚点缺失}`；只做解释，不落库为单据状态 | Holds 分类 + 匹配暂挂 [cite:4][cite:5] |
| P1 | **供应商对账查询页** | 三段式：待开票 / 已开票未付（若付款域可用）/ 差异与红冲；支持导出与按供应商发送 | Supplier Balance Aging + Portal 发票历史 [cite:10][cite:13] |
| P1 | **委外/寄售结算批次口径** | 明确「一票对一结算批次」；平台以 `receipt_line`（委外）/消耗批次（寄售）为锚，不新建 consumption advice 单据 | Consumption Advice 1:1 [cite:9] |
| P2 | **供应商维度容差** | 仅当出现「同一参数不同供应商不同容差」的真实需求时，给控制参数增加 `supplier_party_id` 维度；不建容差模板对象 | Tolerance Template [cite:5] |
| P2 | **期末待开票快照** | 若未来接 GL/应付报表，再冻结期末快照；当前只做实时查询 | Period-end accrual [cite:2] |

### 8.3 不采纳项与理由

| 不采纳 | 理由 |
|---|---|
| 独立「供应商对账单 / 对账确认单」对象 | Fusion 没有；会与收货、发票形成第二真源。对账是**查询与解释**，不是事实 |
| `Receipt Accrual`（收货应计）对象与分录 | 平台无 GL/应计域；硬做会产生「账实两张皮」。只保留待开票金额口径 |
| Supplier Portal（供应商自助开票） | 本期无门户与外部身份体系；先做内部台账 + 草稿桥接，门户后置 |
| 一票对一 `consumption advice` 号 | 平台以 `receipt_line`/`delivery_line` 为锚已足够；强制 1:1 会限制合并开票与拆票 |
| `payment_block` / holds 表预埋 | 与 D-VI-17 一致：付款域未建前不预埋；建付款域时按独立 holds 表建 |
| 容差模板对象 | 与既有 TBD-12 裁决一致；参数四维足够，必要时加供应商维度 |
| 用发票 `status` 表达「账户/资金/匹配」多类暂挂 | 状态列多语义；匹配例外留在 `match_status`，其余等付款域 |

### 8.4 需要新增的字段 / 规则 / 视图（最小集）

**新增视图（不加表列）**
- `v_supplier_uninvoiced`：待开票台账，字段见 8.2 P0。
- 可选 `v_supplier_recon_summary`：按供应商汇总「待开票金额 / 已开票未付 / 本期红冲 / 差异原因 TopN」。

**新增动作（服务层，不新增对象）**
- `build_invoice_draft_from_uninvoiced(selection)`：批量选中台账行 → 生成 `draft` 发票头/行，锚点与金额预填；**不跳过** match/post。
- `explain_uninvoiced_gap(supplier, po)`：返回差异原因分解（供对账页与导出）。

**新增规则（收敛为 4 条）**
- `R-UNINV-01` 待开票量 = `qty_invoiceable` − 有效发票已消耗量；有效发票 = `posted` 且非 `reversed`（与 R-OS-17 同口径）。
- `R-UNINV-02` 草稿生成不得超 `qty_open`；同一锚点并发生成草稿需按事务内重算校验（防两单超开）。
- `R-UNINV-03` 差异原因必须可追溯到「收货/退货/发票/红冲/价格」之一，不允许只给总额。
- `R-UNINV-04` 委外/寄售结算批次与发票行必须双向可追溯（`doc_flow` + 红字边），红冲后待开票量自动回升。

### 8.5 与既有委外规则的接点

| 既有规则/机制 | 与本文的关系 |
|---|---|
| `qty_invoiceable`（v1.6 口径：收货 − 退供应商/报废） | 就是本文的「可开票量」，**不需要改口径**；4-way 接受量已等价表达 [cite:16] |
| GAP-02：委外收货行接入发票匹配（`receipt_line_id = delivery_lines.id`） | 是「待开票台账」在委外场景的锚点来源；台账直接复用，不另建结算单 |
| R-OS-09 价格校验 | 对应 Fusion 的 Price hold；待开票台账的 `unit_price` 应取 PO/结算价快照，差异进 `block_reason='价格差异'` |
| R-OS-16 超耗扣款负向发票行 | 对应 Fusion 的 Debit Memo（供应商未给贷项时买方自建）；仍在发票行上表达，不新造索赔单 [cite:15] |
| R-OS-24 工单净额 | 是委外对账的「工单级」汇总口径；可作为台账的第二层分组（供应商→PO→工单） |
| `resolve_settlement` / `reconcile_custody` / `supplier_custody` | 提供「消耗/合格收货/保管净额」事实；台账只读聚合，不写回这些事实 |

## ⑨ 与其他产品的差异（简表）

> SAP / 金蝶 / 用友列基于公开产品资料与实务共识，本报告未逐条取证（P2）；Oracle 列为本报告 P0 取证结果。
> **已由 [Part 2 多产品对标](./head-products-supplier-reconciliation-multi-vendor-2026-11-29.md) 逐条取证并更正**：金蝶是「对账单 → 应付单 → 发票」两跳，用友无对账单（只有「采购结算」配对动作）。

| 维度 | Oracle Fusion | SAP S/4HANA | 金蝶云星空 | 用友 BIP / U9 | 本平台 |
|---|---|---|---|---|---|
| 待开票口径 | 收货应计 / 未开票收货；寄售看消耗建议 [cite:1][cite:2][cite:9] | GR/IR 清算账户（收货未开票），MR11 对账 | 采购/委外对账单作为协同单据 | 采购结算（发票↔入库单配对）+ 暂估 | `qty_invoiceable` 派生 |
| 对账载体 | 报表 + 门户，**无对账单对象** [cite:12] | GR/IR 余额 + 供应商行项目报表，**无对账单对象** | **有**采购对账单（确认后→应付单→发票，两跳） | **无**对账单（采购结算为配对动作） | 无（本文建议补台账） |
| 开票入口 | 手工 / Supplier Portal / 导入 / ERS [cite:13] | MIRO 等发票校验 | 对账单下推 / 手工 | 对账单下推 / 手工 | 手工草稿 |
| 匹配 | 2/3/4-way + 容差模板 + holds [cite:5][cite:6] | PO/收货/GR 三单匹配 + 容差 | 收料/检验/发票匹配 | 三单匹配 | `po_based`/`gr_based` + 容差 |
| 暂挂 | 独立 holds 表 + 审批工作流 [cite:4][cite:8] | 发票/付款冻结 | 应付暂挂 / 审核 | 审核 / 冻结 | `match_status` + override |
| 红冲 | Credit / Debit Memo [cite:15] | 贷项/借项凭证 | 红字应付单 | 红字应付单 | `reverse` 红字单 |

**差异解读**：
- **Fusion/SAP 是「发票先行」**：不建对账单，靠应计/GR-IR 余额与匹配暂挂控制风险；
- **金蝶是「对账单先行」，用友是「结算配对」**：金蝶对账单确认后生成应付单（暂估应付 / 业务应付），业务应付单再下推发票，更贴近中国供应链的对账习惯；用友没有对账单，只有发票与入库单的采购结算；
- **本平台当前更接近 Fusion**（发票 + 匹配），但客户侧很可能期待金蝶式「对账单」体验。折中方案是本文 8.2 的「只读台账 + 草稿桥接」：体验上像对账单，模型上不是单据，避免第二真源。

## ⑩ 反模式清单

- **把「对账单」做成可写单据，并与发票双向回写**：一旦允许对账单改数量，收货/发票/对账单三处都能改，必然对不上。
- **用发票状态同时表达账户、资金、匹配、审批四类暂挂**：状态爆炸且无法分别授权解除；Fusion 用独立 holds 表是有原因的。
- **无 GL 却做「预提应付」**：应计没有总账承接，报表与账务两张皮。
- **供应商门户保存草稿不占可开票量**：多个供应商用户/多次保存会超开；Fusion 在保存时就回写已开票量。[cite:13]
- **拆票绕过容差**：按单张发票判断金额容差，拆成多张即可绕过；必须按 PO 行累计校验。
- **红冲不释放消耗边**：待开票量永久缺失，供应商对账永远差一笔。
- **对账差异只给总额不给原因**：财务无法向供应商解释，也无法定位是收货、退货还是价格问题。
- **强制「一票对一收货行」**：贸易场景供应商常合并多行开票；Fusion 只在寄售消耗建议上做 1:1，不应泛化到所有采购。[cite:9]
- **把供应商门户当成纯展示**：Fusion 的门户发票有独立的保存/提交/审批/拒绝/重提状态机，且草稿会阻塞关账；照搬 UI 而不照搬状态机必然出问题。[cite:13]

## ⑪ 待决问题（OQ）

| # | 问题 | 建议 | 影响 |
|---|---|---|---|
| OQ-1 | 「已收货未验收」的服务是否进入待开票台账？ | 默认**不进入**；仅当 `service_acceptance_required=false` 时按收货进入 | 台账口径与 R-OS 收货口径一致性 |
| OQ-2 | 合并开票粒度：按供应商+PO，还是按结算批次？ | 贸易按 PO；委外/寄售按结算批次（收货行/消耗批次） | 草稿生成动作的参数设计 |
| OQ-3 | 草稿是否占用 `qty_open`？ | **不占用**（过账才占），但生成时事务内校验 + 提交时二次校验，防两单超开 | 与 Fusion 门户「保存即占量」相反，需业务确认 |
| OQ-4 | 是否需要供应商维度容差？ | 先不做；出现真实差异化需求再加 `supplier_party_id` 维度 | 参数解析契约变更 |
| OQ-5 | 是否需要「对账确认」留痕（谁在何时确认了哪批待开票）？ | 若客户强需求，做成**独立协同单据（P3）**，不塞进发票；否则只记查询日志 | 涉及新对象，须过单一事实审视 |

## ⑫ 参考资料

- [cite:1] Oracle《Receipt Accrual, Reconciliation, and Clearing》（25C，收货应计/自动清理/手工调整/差异示例） https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/fapma/receipt-accrual-reconciliation-and-clearing.html
- [cite:2] Oracle《Create Uninvoiced Receipt Accrual》（25C，Report/Accounting 模式、期末冲回、参数） https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faspc/create-uninvoiced-receipt-accrual.html
- [cite:3] Oracle《Match Receipt Accruals》（25D，发票金额与收货应计勾对） https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/faspc/match-receipt-accruals.html
- [cite:4] Oracle《Types of Holds》（24A，账户/资金/发票/匹配类 holds、系统 vs 手工解除） https://docs.oracle.com/en/cloud/saas/financials/24a/fappp/types-of-holds.html
- [cite:5] Oracle《How Invoices Are Validated》（23D，验证动作、容差模板回落、匹配暂挂示例） https://docs.oracle.com/en/cloud/saas/financials/23d/fappp/how-invoices-are-validated.html
- [cite:6] Oracle《Match Approval Level Options》（26B，2/3/4-way 定义、与 Invoice Match Option 正交） https://docs.oracle.com/en/cloud/saas/procurement/26b/oapro/match-approval-level-options.html
- [cite:7] Oracle Payables Reference《2-way, 3-way, and 4-way Matching / Matching Tolerance》（EBS，容差超限才上暂挂） https://docs.oracle.com/cd/E26401_01/doc.122/e48763/h/uaework/tmp/archive/e48763/T434602T367249.htm
- [cite:8] Oracle《How Routing Invoices with Manually-Releasable Holds Are Processed》（24C，holds 解除路由） http://docs.oracle.com/en/cloud/saas/financials/24c/fappp/how-routing-invoices-with-manually-releasable-holds-are.html
- [cite:9] Oracle《Consigned Inventory Lifecycle》（24D，寄售生命周期、消耗建议、一票对一建议号、pay on use） http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24d/famml/consigned-inventory-lifecycle.html
- [cite:10] Oracle《Oracle Fusion Payables Predefined Reports》（24A，Payables Invoice Aging / Supplier Balance Aging） https://docs.oracle.com/en/cloud/saas/financials/24a/ocuar/oracle-fusion-payables-predefined-reports.html
- [cite:11] Oracle《Payables Trial Balance Report》（23C，负债科目余额与下钻） https://docs.oracle.com/en/cloud/saas/financials/23c/fappp/payables-trial-balance-report.html
- [cite:12] Oracle Cloud Customer Connect《Is there a Supplier Open Balance Letter report in Fusion Payables?》（社区确认 Fusion 仅有 Supplier Balance Aging） https://community.oracle.com/CustomerConnect/discussion/729013/is-there-a-supplier-open-balance-letter-report-in-fusion-payables
- [cite:13] Oracle《Enhanced Invoicing Through the Supplier Portal》（26B，保存/提交状态、保存即回写已开票量、草稿阻塞关账、拒绝后编辑权） https://docs.oracle.com/en/cloud/saas/financials/26b/fappp/enhanced-invoicing-through-the-supplier-portal.html
- [cite:14] Oracle《Using Payables Invoice to Pay》（25A，Invoices 落地页 infotile：不完整/暂挂/审批/预付款/到期） https://docs.oracle.com/en/cloud/saas/financials/25a/fappp/using-payables-invoice-to-pay.pdf
- [cite:15] Oracle《Using Payables Invoice to Pay·Invoice Types》（25B，Standard/Prepayment/Credit/Debit） https://docs.oracle.com/en/cloud/saas/financials/25b/fappp/using-payables-invoice-to-pay.pdf
- [cite:16] 本平台内部规格：[采购发票对象模型](file:///d:/filework/excel-to-diagram/docs/specs/spec-vendor-invoice-object-model-2026-11-11.md)（§5.2 可开票量、§10 SES/ERS、§11.2 派生视图判别（`v_vendor_return_open_amount`）、§24.4 红冲链）· [工序委外规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-outsourcing-operation-2026-11-28.md)（§4.3 三档价、§7 R-OS-09/16/24、§20 GAP-02、§25 动作/视图/守卫）