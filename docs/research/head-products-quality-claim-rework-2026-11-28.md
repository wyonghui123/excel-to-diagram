# 责任判定 / 索赔单 / 返工委外计价：头部产品研究

> 日期：2026-11-28 ｜ 定位：为 `spec-outsourcing-operation-2026-11-28` 的 G11（责任判定/索赔）、返工委外计价（§6.3 / `subcontract_rework_fee`）提供对标依据
> 方法：优先厂商官方文档与官方帮助；SAP 官方 Help 为 JS 渲染抓取受限，改用教程站与二手资料并标注来源等级；社区帖（Epicor 用户论坛）标为实务经验，不作为产品能力唯一依据
> 数据截止：2026-11-28

## ① 摘要

1. 头部产品把「质量异常」拆成三层，且**三层各有独立载体**：缺陷事实（检验/不良记录）→ 责任归属（cause code / responsibility）→ 商务处置（借项通知 / 折让 / 免费返工）。没有一家把三层压成一个枚举字段。[cite:1][cite:4][cite:12]
2. **「索赔单」在头部产品里几乎不是独立单据对象**，而是「依据单 + 负向应付凭证」：SAP 走 MIRO 后续借项（subsequent debit）、Oracle 走 RTS debit memo、Epicor 走 DMR→AP debit memo request、金蝶走不良品处理单→负向费用应付单。[cite:3][cite:6][cite:10][cite:15]
3. 责任判定的最小闭环是 **缺陷代码 + 原因代码 + 任务/8D + 状态机**（SAP 四数据块：items/causes/tasks/activities），并配一个**成本归集容器**（SAP 的 QM Order）来沉淀返工工时与报废金额。[cite:1][cite:2]
4. 返工委外计价存在两种行业口径：**供应商责任=免费返工（0 加工费）+ 反向索赔返工成本**；**我方责任=按返工价目表付费**。合同样本常见「3% 返修费免费额度」「10 个工作日不交 8D 降价 10%」等硬条款。[cite:21][cite:23]
5. 三档价（合格/工废/料废）在金蝶是**扣款公式**而非**档位价**：`金额 = 合格数×合格单价 − 工废数×工废单价 + 料废数×料废单价`。这与本项目 SS25「到货量×档位价」语义不同，必须在 spec 里写明选用哪种口径，否则实现与客户预期会错位。[cite:13]

## ② 研究范围与方法

| 产品 | 覆盖模块 | 来源等级 |
|---|---|---|
| SAP S/4HANA QM | 质量通知 Q1/Q2/Q3、QM Order、MIRO 后续借项 | 官方教程/教程站（P1–P2） |
| Oracle Fusion Cloud QM | Quality Issue / Nonconformance、8D/5Why、CAPA、供应商纠正措施 | 官方 datasheet + 官方 25C 文档（P0） |
| Oracle EBS | 供应商级「RTS 自动建 debit memo」开关 | Oracle Support 知识库（P1） |
| Siemens Opcenter | 返工工艺按缺陷匹配、供应商投诉门户 | 官方白皮书/产品页（P0） |
| Plex（Rockwell） | QMS：8D/5Why/CAPA、供应商问题 | 官方产品页（P0） |
| Epicor Kinetic | DMR→AP debit memo request、返工工时×费率 | 用户社区（P2，实务） |
| Dynamics 365 SCM | 不符合项、更正、质量费用 | Microsoft Learn（P0） |
| 金蝶云星空 | 委外工序检验、工序加工结算单、委外超耗单、不良品处理单 | 官方产品手册（P0） |
| 用友 BIP / U9 | 供应商质量协同：检验→整改→索赔扣款 | 官方产品文章（P1） |
| 携客云 SRM | 来料 IQC、质量异常同步 | 官方产品页（P1） |

## ③ 横向能力矩阵

### 3.1 责任判定

| 能力 | SAP QM | Oracle Fusion QM | Opcenter / Plex | 金蝶云星空 | 用友 BIP | 本项目现状 |
|---|---|---|---|---|---|---|
| 缺陷分类目录 | 缺陷代码组 + 代码（可配置）[cite:1] | 不符合项 + 缺陷代码 | 缺陷代码 + 处置 | 检验使用决策枚举 [cite:12] | 检验单 + 问题记录 [cite:16] | `defect_type` 三值 |
| 原因分析 | causes 块（原因代码组）[cite:1] | 8D / 5 Whys / 根因分析 [cite:4] | 8D / 5 Why [cite:7][cite:9] | 不良品处理 + MRB 评审 [cite:12] | 原因分析与整改验证 [cite:16] | 无（仅档位） |
| 任务/整改闭环 | tasks + activities + 状态机 [cite:1] | CAPA / 供应商纠正措施 [cite:4] | CAPA / SCAR [cite:9] | 不良品处理单，可下推 MRB [cite:15] | 问题整改跟踪 [cite:16] | 无 |
| 责任归属载体 | Q2 通知关联供应商/PO/检验批 [cite:1] | 质量问题关联受影响对象（工单工序、收货检验）[cite:5] | 供应商投诉流程 [cite:8] | 工废（供应商）/ 料废（我方）枚举 [cite:12] | 责任归属 + 合同/质量协议 [cite:16] | 由 `defect_type` 推定 |
| 成本归集 | QM Order 累计返工工时/报废金额 [cite:1][cite:2] | 质量成本/不符合项成本（文档未展开） | 返工工艺执行工时 | 结算单按三档数量计价 [cite:13] | 索赔扣款金额 [cite:16] | 无独立容器 |

### 3.2 索赔/扣款的账务落点

| 产品 | 单据形态 | 账务落点 | 触发方式 | 备注 |
|---|---|---|---|---|
| SAP | 质量通知 Q2 + 后续借项 | MIRO「Subsequent debit」调增/调减应付 [cite:3] | 收货/发票校验后 | 价格容差超限会触发付款冻结 |
| Oracle EBS | RTS 收货退货 | 供应商主数据开关「Create debit memo on RTS」自动建借项 [cite:6] | 退货事务 | 供应商级开关，非单据级 |
| Epicor | DMR（不良品报告） | DMR 上录 debit memo request → AP 选取处理 [cite:10] | 质量判定后 | 社区实务：返工工时×返工费率汇总后录入原 DMR |
| D365 | 不符合项 + 更正 + 质量费用 | 质量费用挂在操作上 [cite:11] | 质检/不符合项批准后 | 文档未直接给借项单，需财务侧落地 |
| 金蝶 | 不良品处理单 / 委外超耗单 | 采购类→负向费用应付单；退货类→负向应收单 [cite:15]；超耗可下推应收单 [cite:14] | 检验/超耗确认后 | 「是否折让 + 折让金额 + 标准应付抵扣」成套字段 |
| 用友 BIP | 质量索赔/扣款 | 与结算、合同衔接 [cite:16] | 责任确认后 | 强调「不一定索赔」，以合同/质量协议为准 |
| 携客云 SRM | 质量异常 + 对账 | 应付协同内扣款 | IQC 判退 | 偏协同门户，不含完整索赔定价 |

### 3.3 返工委外计价

| 产品/来源 | 返工单形态 | 计价口径 | 责任规则 |
|---|---|---|---|
| SAP | 三种：原单追加返工工序；已确认后建**无料返工单**并结算到原单；技术完成后另建 [cite:2] | QM Order 归集返工工时 + 报废价值 [cite:1] | 供应商责任由 Q2 通知驱动 |
| 金蝶 | 返修/返工为检验使用决策值，非独立单据类型 [cite:12] | 合格/工废/料废三档单价；公式见 ①-5 [cite:13] | 工废=供应商责任（扣款），料废=我方责任 |
| Epicor | 返工工单（rework job）[cite:10] | 返工工时 × 返工费率，汇总进 DMR 借项 [cite:10] | 供应商责任则向供应商开借项 |
| 合同样本 | 返修/重作 | 甲方责任收物料成本+人工费；乙方制程责任全担；**3% 返修费免费** [cite:23] | 以制程归属切分 |
| 汽车供应链条款 | 8D 报告 | **10 个工作日未交 8D，缺陷批额外降价 10%** [cite:21] | 延时罚则 |

## ④ 三个主题的关键机制

### 4.1 责任判定：事实、责任、处置必须分离

SAP 把质量通知拆成四个数据块：**items（缺陷项）→ causes（原因）→ tasks（任务）→ activities（活动）**，状态从 outstanding → released(NOPR) → in process → completed(NOCO)，且「有未完成任务不能关闭」。[cite:1] 这意味着责任判定不是一个字段，而是**可举证的过程记录**：缺陷代码指向现象，原因代码指向根因，任务指向谁在何时修复。

Oracle 的路径类似：检验失败自动生成 quality issue，受影响对象自动挂上**工单工序与收货检验**，再进入 8D/5Why 与 CAPA，供应商纠正措施（SCAR）单独闭环。[cite:4][cite:5]

金蝶把责任压缩进使用决策枚举：委外工序检验可选「接收、让步接收、工废、料废、挑选（全检）、返修」；勾选「不良处理」需再走不良品处理单，勾选「MRB 评审」需下推 MRB 评审单。[cite:12] 也就是说，**责任争议的正式出口是 MRB**，不是检验单本身。

用友的口径最保守也最贴近实务：索赔前必须核实「问题事实、责任归属、影响范围、费用依据」，并明确「质量问题不必然产生索赔」，以合同/质量协议为准。[cite:16]

**对本项目**：现有 `defect_type` 同时承担「结算档位」和「责任推定」两个语义。这在委外场景（材料由我方提供）成立——工废=供应商、料废=我方——但必须写清它是**推定**，不是法定责任；真正的争议出口应保留在 MRB/8D，而不是靠改 `defect_type` 解决。

### 4.2 索赔单：本质是「依据 + 负向凭证」

各产品的共同点：**索赔金额不来自「售价×数量」，而来自可举证的实际损失清单**。一份标准 8D 表单的财务结算区把成本拆成：材料（MTL）、返工人工、挑选人工、运费、其他、管理费，并对应一个 Debit note no.；合计金额直接借记供应商账户。[cite:20]

法律与商业边界也一致：直接可回收的是检验、搬运、退运、替代采购等附带成本；停线损失、客户索赔等间接损失（consequential losses）在多数条款下被限制或排除。[cite:22] 承揽合同语境下，定作人可请求「修理、重作、减少报酬、赔偿损失」，且修理/重作优先于减报酬。[cite:19]

税务侧不能忽略：委外加工扣款若涉及退货部分可按加工费开红字票，但「成品仍归我方、按损失扣款」的部分如何开票，实务中连主管税务机关也需个案核实（江西 12366 案例即未给出通用口径）。[cite:18]

**对本项目**：当前 spec 用「负向 `vendor_invoice_line`（超耗扣款行）」是正确的最小落点，与金蝶「不良品处理单→负向费用应付单」同构。[cite:14][cite:15] 但需补两条约束：
- 负向行必须带**来源链**（检验单/收货行/超耗计算），否则无法举证；
- 间接损失（停线、客户罚款）默认不进负向行，需单独审批，避免税务与合同风险。

### 4.3 返工委外计价：先定责任，再定价格

三种成熟做法：
1. **不复活原单**：SAP/金蝶/D365 均倾向新建返工单或新增返工工序，成本归集更干净。[cite:2][cite:12]
2. **返工成本有归集容器**：SAP 用 QM Order 累计返工工时与报废价值，最终进入质量成本报表；[cite:1][cite:2] Epicor 用返工工单工时×费率，再汇入 DMR 借项。[cite:10]
3. **价格由责任决定**：供应商制程责任 → 加工费为 0 + 反向索赔返工成本；我方/客户责任 → 按返工价目表或成本价付费；合同常给 3% 免费返修额度。[cite:23]

Opcenter 还提供一个细节：返工工艺不是自由选择，而是**按缺陷代码预先配置可选返工工艺清单**，质量经理只能从中选。[cite:7] 这避免了「返工方案随意、成本无法标准计价」。

**对本项目**：`source_demand_type='rework'` + `subcontract_rework_fee` 的方向与行业一致；缺口是**责任开关**——当前「默认 0，有价目表才计价」隐含了「默认供应商责任」，但没显式记录依据。建议在返工 PO 行快照 `responsibility`（供应商/我方/客户）与 `claim_ref`，不新增表、只加快照列或复用 `price_trace`。

## ⑤ 对本项目 G11 / 返工计价的落地建议

> 约束：零 schema 变更、不新建表、不扩 `inspection_type`、G11/G15 本期不做。

1. **在 spec 中明确「档位 ≠ 责任」**：`defect_type` 只回答结算价档，责任判定是派生视图（工废→供应商、料废→我方），争议走 MRB。这样既不新增字段，也不给客户「系统已定责」的错误预期。
2. **索赔单 P3 的形态定为「依据单 + 负向应付行」**：新增对象只承载 `claim_type ∈ {quality, material_overuse, rework}`、来源链、8D 附件、审批状态；金额落到既有 `vendor_invoice_line` 负向行，不新造账务通道。对标 SAP/Epicor/金蝶三家的共同做法。[cite:3][cite:10][cite:15]
3. **索赔金额口径写死为「直接可举证成本」**：材料、返工/挑选人工、运费、管理费；停线/客户索赔列为「不可自动计算，需人工审批」。依据 8D 成本清单与可回收/不可回收损失划分。[cite:20][cite:22]
4. **返工计价补责任开关**：`rework` 场景在 PO 行快照责任方；供应商责任时加工费=0 且生成反向索赔依据；我方责任时按 `subcontract_rework_fee` 计价。避免「价目表缺失=默认免费」被误解为商务结论。
5. **返工计价基数二选一并写清**：按件（金蝶三档价）或按工时×费率（Epicor/SAP QM Order）。若选按件，`rate_record` 的 `uom` 维度需允许「工时」作为计量单位，否则返工工时无法进价目表。
6. **三档价公式必须显式选型**：金蝶是「合格×合格价 − 工废×工废价 + 料废×料废价」的扣款公式；[cite:13] 本项目 SS25 是「到货量×档位价」。二者只有在「档位价=该档实际应付单价」时才等价。建议 spec 增加一句换算说明，并在 `rate_record` 命名上避免把「扣款率」填进「单价」。
7. **超耗与质量索赔分型**：金蝶把「委外超耗单」独立于「不良品处理单」，前者是材料索赔、后者是质量折让。[cite:14][cite:15] 建议 P3 索赔单用 `claim_type` 区分，不要混在一个金额里。
8. **8D/供应商协同留接口位**：头部产品均有供应商门户承接 8D（Plex/Opcenter）。本期不做门户，但索赔单应预留 `external_ref`/附件位，避免未来接 SRM 时改表。

## ⑥ 反模式清单

- **用一个枚举同时表达缺陷、责任、处置**：SAP/Oracle 都拆成 defect code + cause code + disposition；压扁后无法回答「为什么定责」。[cite:1][cite:4]
- **索赔金额按售价×数量估算**：头部实践按实际损失清单（人工/运费/管理费）计价，售价倍数法在争议中不可举证。[cite:20]
- **用负向发票行替代全部索赔流程**：缺审批、缺依据链、缺 8D，财务与质量两张皮；金蝶也是「不良品处理单（依据）→ 负向应付单（账务）」两段式。[cite:15]
- **返工不建单、直接在原单改数**：成本无法归集，SAP/金蝶/D365 均不这么做。[cite:2][cite:12]
- **返工工艺自由选择**：Opcenter 要求按缺陷预配置可选返工工艺，否则无法标准计价。[cite:7]
- **忽略税务口径**：扣款是否红字票、是否进项转出，需财务前置确认；12366 案例显示部分场景无通用口径。[cite:18]
- **把 8D 当纯文档**：合同常绑定罚则（10 工作日未交 8D 降价 10%），8D 是商务杠杆而非附件。[cite:21]

## ⑦ 参考资料

- [cite:1] Guru99《Quality Notification in SAP QM: QM02》（Q1/Q2/Q3、四数据块、状态机、QM Order 成本归集） https://www.guru99.com/quality-notification-sap-qm.html
- [cite:2] SAPinsider《Quality Management Order Functionality Helps You Manage Quality Defect Costs More Efficiently》 https://sapinsider.org/quality-management-order-functionality-helps-you-manage-quality-defect-costs-more-efficiently/
- [cite:3] LearnToSAP《SAP MIRO: Subsequent Debit Process》 https://www.learntosap.com/mmtutorialsubsdebit.html
- [cite:4] Oracle《Oracle Cloud Quality Management》datasheet（NCR、8D/5Whys、CAPA、供应商纠正措施） https://www.oracle.com/my/a/ocom/docs/applications/scm/oracle-quality-management-cloud-ds.pdf
- [cite:5] Oracle《Using Quality Management 25C》（质量问题自动关联工单工序/收货检验） https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/fauqm/using-quality-management.pdf
- [cite:6] Oracle Support《R12: AP: Debit Memo Not Created For RTS/RTV Transaction》（供应商级开关） https://support.oracle.com/knowledge/Oracle%20E-Business%20Suite/2361491_1.html
- [cite:7] Siemens《Opcenter Execution Discrete》白皮书（按缺陷匹配返工工艺清单） https://www.plm.automation.siemens.com/media/global/zh/Siemens%20SW%20Opcenter%20Execution%20Discrete%20White%20Paper_tcm60-103617.pdf
- [cite:8] Siemens《Automate supplier-based complaint processes with Opcenter》 https://resources.sw.siemens.com/en-US/fact-sheet-automate-supplier-based-complaint-processes/
- [cite:9] Plex（Rockwell）《Quality Management System》 https://plex.rockwellautomation.com/en-us/products/quality-management-system.html
- [cite:10] Epicor 用户社区《Rework job → AP Debit memo》（DMR→debit memo request、返工工时×费率；P2 实务） https://www.epiusers.help/t/rework-job-ap-debit-memo-or-how-do-we-bill-back-a-supplier-for-us-reworking-their-parts/130282
- [cite:11] Microsoft Learn《Create and process nonconformances》 https://learn.microsoft.com/en-in/dynamics365/supply-chain/inventory/tasks/create-process-non-conformance
- [cite:12] 金蝶云产品手册《委外工序检验》（使用决策枚举、不良处理/MRB 分支） https://help.open.kingdee.com/dokuwiki/doku.php?id=%E5%A7%94%E5%A4%96%E5%B7%A5%E5%BA%8F%E6%A3%80%E9%AA%8C
- [cite:13] 金蝶云产品手册《工序加工结算单》（三档单价与金额公式） https://help.open.kingdee.com/dokuwiki_std/doku.php?id=%E5%B7%A5%E5%BA%8F%E5%8A%A0%E5%B7%A5%E7%BB%93%E7%AE%97%E5%8D%95
- [cite:14] 金蝶云产品手册《委外超耗单》（供应商责任超耗，扣加工费或索赔） https://help.open.kingdee.com/dokuwiki/doku.php?id=%E5%A7%94%E5%A4%96%E8%B6%85%E8%80%97%E5%8D%95
- [cite:15] 金蝶云产品手册《不良品处理单》（负向费用应付单/负向应收单、折让字段） https://help.open.kingdee.com/dokuwiki_std/doku.php?id=%E4%B8%8D%E8%89%AF%E5%93%81%E5%A4%84%E7%90%86%E5%8D%95
- [cite:16] 用友《供应商质量问题怎么处理？从检验单、问题整改到索赔扣款》 https://www.yonyou.com/subject/caigou-liucheng/news/7543
- [cite:17] 用友《供应商质量协同如何实现闭环管理？从到货检验到整改与质量索赔》 https://www.yonyou.com/subject/gd-cg-zhcg/news/7491
- [cite:18] 国家税务总局 12366（江西）《咨询一个委外加工涉及扣款的开票及税务处理问题》 https://12366.chinatax.gov.cn/nszx/onlinemessage/detail?id=90c4ac8408854917872ff726a542a16b
- [cite:19] 上海市第一中级人民法院《承揽合同纠纷案件的审理思路和裁判要点》（民法典 781 条） https://www.a-court.gov.cn/xxfb/no1court_412/docs/202310/d_3983503.html
- [cite:20] Methode Electronics《Supplier Rejection / 8D Report》（成本项与 debit note） https://supplier.methode.com/wp-content/uploads/2022/05/MQ-70e-Supplier-Rejection-8D-Report.pdf
- [cite:21] Excelitas《Standard Purchase Order Terms》（8D 时限与 10% 降价罚则） https://www.excelitas.com/standard-purchase-order-terms
- [cite:22] Saola《Cost of Poor Quality: Pricing a Bad Supplier Lot》（可回收附带成本 vs 间接损失） https://saolamfg.com/guides/cost-of-poor-quality-supplier
- [cite:23] 供应链合同样本（返修费用 3% 免费、乙方制程责任全担） https://www.sec.gov/Archives/edgar/data/1434388/000121390012003551/f8k062712ex10x_wonhehigh.htm
- [cite:24] 搜狐《委外加工返工了，材料不良却是自己采购的，加工费到底怎么结？》（实物退加工商 / 责任走采购退货两条线） https://m.sohu.com/a/1104373732_122617444/
