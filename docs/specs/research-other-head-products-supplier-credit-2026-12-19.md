# 其他头部产品“供应商信用”能力研究报告

> 研究对象：SAP S/4HANA + SAP Ariba、Microsoft Dynamics 365、Oracle NetSuite、Coupa、Ivalua、JAGGAER、Workday、Zycus、GEP、用友 BIP、金蝶（星瀚/苍穹 SRM）等头部 ERP / SRM / 供应商风险管理产品。
> 对比基线：Oracle Fusion Cloud 供应商侧能力（详见 [research-fusion-supplier-credit-2026-12-19.md](research-fusion-supplier-credit-2026-12-19.md)）。
> 说明：头部产品对“供应商信用”的覆盖明显分成三条路线：① ERP 内**供应商信用额度/交易冻结**；② SRM 内**供应商准入/资格/风险/绩效**；③ 第三方风险数据与 AI 持续监控。除 NetSuite 外，多数头部产品公开文档中并没有“供应商信用额度 + 实时敞口”的完整对象，更多是供应商冻结、风险评分、资格评估与外部数据监控。

---

## 1. 结论先行

1. **“供应商信用额度”在头部 ERP 中普遍不是核心对象**：本次调研的 10+ 产品中，只有 **Oracle NetSuite** 明确在供应商档案上提供 Vendor Credit Limit，并支持按“含未开票采购订单”计算、在供应商账单上显示 Available Vendor Credit；且它的默认行为是**超限警告，不阻止保存**（warning only）[cite:8][cite:9][cite:10]。
2. **ERP 的主流控制是“供应商冻结/交易阻断”而非额度计算**：
   - SAP S/4HANA：供应商主数据支持采购冻结/记账冻结（按采购组织/公司代码维度），阻断新建采购订单、预付款、发票校验、付款清账等；发票侧另有 payment block[cite:3][cite:4]；
   - Microsoft Dynamics 365：供应商支持按交易类型设置 Hold（Invoice / All / Payment / Requisition / Purchase order），可带原因与结束日期；较新版本支持 global/local vendor hold 并同步到 SCM[cite:6][cite:7]；
   - Oracle Fusion：Supplier Site 级 Hold All New Purchasing Documents / Hold All Invoices / Hold Unvalidated Invoices / Hold All Payments，以及站点级 Invoice Amount Limit 触发的发票 Amount hold[cite:2]。
3. **SRM/采购套件的主流是“供应商风险/资格/绩效 + 外部数据持续监控”**：
   - SAP Ariba：SLP 负责供应商生命周期、模块化问卷、认证/财务稳定性/合规信息、加权计分卡、证书到期监控；Supplier Risk 负责基于关系的风险暴露、内在风险控制评估、60 万+ 公开/私有数据源过滤、200+ 风险事件类型监控、问题整改与行动方案，并可接入 source-to-pay 流程[cite:1][cite:2]；
   - Coupa：基于绩效、限制方筛查、财务风险的多维动态风险评分，结合客户社区洞察与第三方财务/司法/新闻/筛查名单数据；提供 spend-at-risk 视图、PO/发票在途风险可见性、风险变化时的处置建议（如暂挂供应商 spend on hold）[cite:11]；
   - Ivalua / JAGGAER / Workday：风险评估 + 第三方数据（财务/网络/ESG/地缘/欺诈等）+ 风险自适应问卷/流程 + 记分卡 + 持续监控与整改工作流；JAGGAER 明确接入 Moody's / Sphera / EcoVadis，Workday 明确欺诈/财务健康/ESG/安全数据源与自动告警[cite:14][cite:16][cite:18]；
   - Zycus iRisk：AI 驱动的 360° 风险评分，整合内部评估、外部评分数据库、ERP 绩效数据与海量在线数据源，按 critical/tactical/commodity/strategic 分群[cite:20]；
   - 用友 BIP / 金蝶：覆盖供应商准入、分级资质、绩效评估、画像/风险预警、淘汰降级；金蝶采购风控平台以 AI Agent + 规则引擎打通内部 ERP 与外部供应商征信数据，覆盖准入到付款全链路，并在审批订单时给出交付/质量/价格/供应商征信风险评分[cite:23][cite:25][cite:26]。
4. **“交易前/付款前硬门禁”与“风险监控”在多数产品里仍是两套系统**：
   - D365/SAP 的 hold/block 是硬阻断，但与风险评分/资格评估通常没有实时额度公式联动；
   - Ariba/Coupa/Ivalua/JAGGAER/Workday/Zycus 的风险评分更多是告警、建议、工作流/整改闭环，部分可把高风险供应商置为 hold 或触发流程，但公开文档未见“按 PO 承诺 + 未开票 + AP + 预付款实时计算供应商可用信用”的标准能力[cite:1][cite:11][cite:14][cite:18]；
   - NetSuite 的 Vendor Credit Limit 是唯一明确把“已开票/未开票订单 + 供应商信用额度”结合并给出 warning 的产品，但它不做硬拦截，也不提供完整风险/资格/多级审批体系[cite:8][cite:9]。
5. **对我们平台的定位机会**：把“客户信用 P0”的实时敞口引擎、检查日志、特批放行、拦截器模式扩展到供应商侧，同时吸收头部 SRM 的“资格有效期/风险评分/外部数据”，形成：
   - **供应商信用/风险档案**（供应商 + 站点/采购组织作用域、有效期、状态、风险等级、额度/容忍度）；
   - **供应商资格与风险门禁**（资质到期、风险评级降级、外部核验失败自动触发 hold/复核）；
   - **采购/应付敞口实时派生**（PO 承诺 + 未开票/GRIR + AP 未清 + 预付款 − 供应商贷项，口径按业务确认）；
   - **可配置门禁强度**（shadow / warn / hard / approval release）+ 检查日志 + 特批；
   - 相比头部产品，差异化在于**把实时敞口与风险/资格、交易门禁、特批闭环统一在一个元数据驱动平台上**，而不是把额度做成简单的 warning 或孤立的风险评分。

---

## 2. 头部产品能力对比总览

| 产品 | 是否有明确“供应商信用额度” | 交易门禁方式 | 资格/风险评估 | 外部数据/监控 | 关键特点 |
|---|---|---|---|---|---|
| **Oracle Fusion Cloud** | 否（站点级 Invoice Amount Limit + holds） | Supplier Site 级 Hold（采购/发票/付款）+ Invoice Amount hold[cite:2] | Supplier Qualification Management：Questionnaire / 评分权重 / Knockout / Outcome / 有效期 / 到期提醒 / 自动再认证[cite:5] | 26B Moody's、26C TINCheck；26A Supplier Qualification Workspace AI[cite:5] | 无供应商信用档案/额度；SQM 强、交易 hold 强、但无实时敞口公式 |
| **Oracle NetSuite** | **是**（Vendor Credit Limit） | 超限 warning（不阻止保存）；可显示 Available Vendor Credit[cite:8][cite:10] | 无同等资格/风险模型（依赖 SuiteApp/扩展） | 可选外部 SuiteApp | 最接近“供应商信用额度”标准字段；仅 warning；可含未开票 PO[cite:9] |
| **SAP S/4HANA** | 否（公开标准功能以 freeze/block 为主，未见供应商信用额度对象） | 采购冻结/记账冻结（按采购组织/公司代码）；payment block 阻断付款选择[cite:3][cite:4] | 供应商评估（Vendor Evaluation）：加权硬指标（价格/时间/数量）+ 软因素问卷，Fiori 权重与评分应用[cite:3] | 可结合 Ariba Supplier Risk 外部数据 | 强交易阻断 + 强评估，但两套能力需组合 |
| **SAP Ariba** | 否（Supplier Risk 的 exposure 是关系风险暴露，不是可用信用额度） | 风险告警/整改工作流 + 接入 source-to-pay 流程；可联动采购控制[cite:1] | SLP：模块化问卷收集认证/财务稳定性/合规；加权计分卡、基准比较、证书/合同到期监控[cite:2] | Supplier Risk：60 万+ 公开/私有来源、200+ 风险事件、第三方风险评估[cite:1] | SRM + 风险监控的头部标杆；风险与 S2P 集成强，但无财务信用额度引擎 |
| **Microsoft Dynamics 365** | 否（公开标准功能未见供应商信用额度对象，主要是 holds） | Vendor Hold：No / Invoice / All / Payment / Requisition / Purchase order；可填原因与结束日期；global/local hold 预览[cite:6][cite:7] | 标准供应商评估能力弱于 SAP/Ariba；生态/ISV 扩展 | 可接第三方风险/征信（扩展/预览能力） | 交易类型级硬冻结最清晰；无内置风险评分/额度公式 |
| **Coupa** | 否（侧重风险评分；可通过 hold 建议管控 spend） | 风险变化给出 prescriptive 建议（如 supplier/spend on hold）；PO/发票在途可见[cite:11] | 多维风险评分（绩效、限制方筛查、财务风险）、社区基准、持续更新；Risk Assess 评估分数/评论/附件 API[cite:11][cite:12] | 第三党财务、司法、新闻、筛查名单 + Coupa 社区数据[cite:11] | 动态评分 + 在途控制建议强；不是额度占用/授权系统 |
| **Ivalua** | 否（以风险为核心） | 风险自适应工作流/问卷/升级与缓解流程[cite:14] | 外部+内部风险评估、第三方风险数据、运营数据；按关键性/暴露分群；含财务稳定性/信用可靠性、运营、网络、合规、ESG、地缘 | 第三方风险数据 + 证据库（认证/政策/声明）[cite:14] | 风险流程可配置性强；重 SRM，不是 AP 信用额度 |
| **JAGGAER** | 否（风险/资格为核心） | 风险自适应行动计划、纠正措施、再认证周期；风险触发工作流[cite:16][cite:17] | 准入与资格评估（自助门户、合规检查、AI 文档校验）、绩效记分卡（质量/交付/ESG）、360° 供应商视图 | Moody's、Sphera、EcoVadis 等金融/地缘/ESG 信号[cite:16] | 供应商情报/ESG/风险一体化强；非财务信用额度 |
| **Workday** | 否（风险/绩效为核心） | 按风险等级/分群/第三方结果自动触发供应商工作流[cite:19] | 供应商表单、风险评估、多元化、审计记录；协作式评分卡、供应商自评、行动方案[cite:18] | 欺诈、财务健康、ESG、安全等第三方数据 + 自动告警[cite:18] | 统一供应商 Hub + 持续监控；无供应商信用额度对象 |
| **Zycus iRisk** | 否（风险评分/监控） | 风险处置/行动建议（AI 风险套件）；与采购流程集成[cite:20] | 360° 风险评分，整合内部评估、外部评分库、ERP 绩效、海量在线数据；供应商分群[cite:20] | 外部评分数据库 + 在线数据源，动态持续更新[cite:20] | AI 风险评分与分群强；非交易额度 |
| **GEP** | 否（供应风险管理服务+方案） | 风险评估、优先级、治理/报告与缓解计划[cite:21][cite:22] | 综合风险评估（多项指标、内外部数据、概率与影响打分）[cite:21][cite:22] | 供应商财务表现、新闻、社交媒体、趋势等外部数据[cite:22] | 更偏供应风险管理咨询+软件；公开产品细节较少 |
| **用友 BIP 采购云** | 否（公开资料以供应商管理/风险预警为主） | 准入/分级/淘汰降级 + 风险预警；企业画像识别围标/串标等 | 供应商注册、分级资质认证、绩效智能评估、画像分析、奖励与改善计划[cite:23] | 企业画像/大数据风控模型，社会化数据订阅供应商风险[cite:23][cite:24] | 中国头部 ERP 代表：SRM 全生命周期 + 外部数据画像 |
| **金蝶（星瀚/苍穹 SRM）** | 否（公开资料以采购风控/风险评分为主） | 采购风控助手覆盖准入→寻源→合同→订单→质检→付款，风险自动识别/实时预警/智能管控；AI 自动核验资质、信用评级、经营状态[cite:25][cite:26][cite:27] | 供应商生命周期管理、组织/品类双维度管控、准入/绩效智能评估；订单审批时给风险综合评分（交货/质量/价格/供应商征信）[cite:25][cite:27] | 内部 ERP 数据 + 外部供应商征信/工商/人行征信等[cite:26][cite:27] | AI Agent + 规则引擎、全链路风控，但未见标准“供应商信用额度/实时敞口”对象 |

> 注：表中 Oracle Fusion 的站点 hold / SQM 详细来源见上一份报告及其引用；NetSuite “是否有明确额度”依据官方帮助与记录字段说明；SAP S/4HANA 标准功能依据公开实现资料整理，不同版本/行业方案可能存在差异。

---

## 3. 重点产品拆解

### 3.1 SAP：S/4HANA 交易冻结 + Ariba SLP/Supplier Risk 分离

- **S/4HANA 供应商主数据**：支持采购冻结（按采购组织/全部，阻止新建采购订单）与记账/付款冻结（阻止预付款、发票校验、付款清账；发票可被 payment block 阻止选入付款）[cite:3][cite:4]。这是一种**静态/按组织维度的硬门禁**，不计算供应商累计敞口。
- **S/4HANA 供应商评估（Vendor Evaluation）**：按“采购组织 + 供应商”评估，主准则加权得到总分；硬指标来自价格/时间/数量等历史交易，软指标来自问卷；Fiori 提供 Supplier Evaluation Weighting and Score 调整权重与评分[cite:3]。这与信用额度无直接联动。
- **SAP Ariba Supplier Lifecycle and Performance（SLP）**：模块化问卷收集认证、财务稳定性、合规信息；支持供应商自助填报；提供加权评分记分卡、跨供应商基准、证书与合同到期监控、Supplier 360 视图；AI 生成档案摘要与提取关键属性[cite:2]。
- **SAP Ariba Supplier Risk**：基于供应商关系与参与度计算风险暴露（exposure）；按内在风险做智能控制评估；可从 60 万+ 公开/私有来源筛选高风险供应商；监控超过 200 类风险事件，覆盖财务、运营、环境、社会、监管、法律；提供问题管理/行动方案/风险处置工作流，并连接 source-to-pay 流程[cite:1]。

**对标启示**：SAP 把“硬冻结（主数据/付款）”“供应商评估（绩效）”“供应商风险（外部数据+尽调）”“资格/生命周期（问卷/证书）”分散在 S/4HANA 与 Ariba 两个产品族，靠集成连接；没有统一的“供应商信用档案+实时可用额度”。我们若做一体化对象，可在元数据平台上避免这种割裂。

### 3.2 Oracle NetSuite：唯一明确的 Vendor Credit Limit，但为 warning 模式

- **供应商信用额度设置**：Vendor 记录 Financial 子页可设 Credit Limit；系统在 Vendor Bill 等交易界面显示超限警告与超限金额，但**警告不阻止保存交易**[cite:8][cite:10]。
- **计算口径可配置**：Accounting Preferences 提供 `Vendor Credit Limit Warnings`（是否告警）与 `Vendor Credit Limit Includes Orders`；勾选 Includes Orders 后，计算额度时包含**已录入但未开票的采购订单（entered but unbilled PO）**，无论是否已批准都计入，但已关闭/取消订单不计入；不勾选则只考虑已开票订单[cite:9]。
- **可用额度展示**：启用相关偏好后，Vendor Bill 表单显示 `Available Vendor Credit`，表示在收到付款前该供应商的剩余可用信用，按供应商主币种折算为交易币种；仅编辑模式可见；超限提示不阻止保存[cite:10]。
- **个人偏好覆盖**：允许管理员开启 override 后，个人可在 Set Preferences 覆盖 Vendor Credit Limit Warnings[cite:10]。
- **局限**：没有独立的信用审批/特批、检查日志、风险/资格评估、供应商站点/组织多维额度、实时应付+预付款敞口引擎；warning only 意味着不能真正阻断超限交易。

**对标启示**：NetSuite 证明“供应商信用额度 + 未开票 PO 计入”是真实存在的业务需求，但其 warning-only 与单表字段实现不足以支撑集团/多组织/严格风控；这正是我们可以做得更深的地方。

### 3.3 Microsoft Dynamics 365：按交易类型的硬 Hold，清晰但无信用额度

- Vendor Master 的 `Putting a vendor on hold` 提供：No / Invoice / All / Payment / Requisition / Purchase order / Never；例如 `Invoice` 阻止发票过账，`Payment` 阻止生成付款，`Requisition` 阻止新申请并将既有申请行转 PO，`Purchase order` 阻止新建 PO 但允许处理已有发票/付款；可填写 hold reason 与结束日期，不填结束日期则长期有效；可在 Vendor inactivation 页面批量置 All 并填原因[cite:7]。
- Dynamics 365 SCM 另有 global and local vendor holds（预览功能）：global 影响所有已发布供应商，local 仅影响单个法人实体；hold 更新同步到 SCM 以保持交易控制一致[cite:6]。

**对标启示**：D365 的按交易类型 hold + 原因/结束日期 + 法人范围，是非常实用的“门禁粒度”参考；可纳入我们供应商信用/风险状态机的 hold 类型设计。

### 3.4 Coupa：动态多维风险评分 + 在途交易建议

- 供应商风险评分综合：供应商绩效、限制方/制裁筛查、财务风险；结合 Coupa 全球客户社区洞察与第三方财务、司法、新闻、筛查名单信息，生成每个供应商的统一风险分数，持续更新[cite:11]。
- 提供 spend-at-risk 视图，实时查看风险供应商相关的 PO/发票；风险等级变化时给出 prescriptive 建议，例如将高风险供应商 spend on hold 或评审替代供应商；强调“in-flight transaction controls”[cite:11]。
- Coupa Risk Assess 文档/API 支持获取评估分数、评论、附件与供应商扩展字段，说明评估记录可审计、可集成[cite:12]；供应商门户（CSP）支持上传证书（ISO/SOC/CMMI 等）用于供应商档案与准入[cite:13]。

**对标启示**：Coupa 的“风险评分 + 在途单据可见 + 建议/处置”是风险联动交易的标杆，但其控制多为建议/流程，不是“额度占用/释放”；我们可借鉴风险→hold 建议与审计，同时补上额度引擎的硬约束/特批。

### 3.5 Ivalua / JAGGAER / Workday：SRM 风险与资格主线

- **Ivalua**：外部+内部风险评估、第三方风险数据、运营数据综合分析；按关键性与暴露分群，风险维度覆盖财务稳定性与信用可靠性（信用评级、营收、盈利、负债、付款历史）、运营连续性、网络安全、合规、ESG、地缘政治；支持风险自适应问卷/工作流/文档校验/升级缓解；中央证据库（认证、政策、声明）[cite:14]。
- **JAGGAER**：自助供应商门户注册 + 合规检查 + AI 文档校验；绩效记分卡（质量/交付/ESG）；按财务/地理/地缘风险评分与自动行动计划；360° 供应商视图；整合 Moody's、Sphera、EcoVadis 等外部信号；行业方案包含再认证周期与 CAPA 工作流[cite:16][cite:17]。
- **Workday**：统一供应商 Hub 管理表格、风险评估、多元化、审计记录；通过第三方数据做欺诈、财务健康、ESG、安全持续监控并自动告警；结构化记分卡、干系人反馈、供应商自评、行动计划；按风险等级/分群/第三方结果自动触发供应商流程[cite:18][cite:19]。

**对标启示**：头部 SRM 在“资格/风险评估模型 + 第三方数据 + 持续监控 + 整改闭环”上高度成熟，但普遍不把这些评分直接换算成“可用信用敞口/额度”。我们的供应商信用应把这一层做成“风险/资格输入”，与“额度/敞口门禁”解耦又联动。

### 3.6 中国头部产品：用友 BIP / 金蝶 SRM 的“风控 + 外部数据 + AI”

- **用友 BIP 采购云**：供应商管理覆盖从注册到风险预警的全流程，包括智能化注册审批、分级资质认证、绩效智能评估、供应商画像和分析、奖励与改善计划；后续还强调准入、分级评定、绩效、淘汰/降级、风险、信息管理、供应商发展[cite:23]。企业画像/社会化数据可识别复杂关系网络、围标串标等潜在供应链风险[cite:24]。
- **金蝶**：星瀚/苍穹 SRM 覆盖供应商注册准入、合作、评估分级、淘汰退出全生命周期，支持组织/品类双维度供应商管控策略与准入/绩效智能评估[cite:25]；AI 采购平台在准入环节自动核验资质、信用评级、经营状态，形成动态供应商档案；订单履约环节实时监控逾期交付、质量不达标、超额付款等风险预警[cite:26]；采购风控平台以 AI Agent + 规则引擎打通内部 ERP 与外部供应商征信数据，覆盖准入→寻源招标→合同→订单履约→质检→财务付款全链路；数据智能服务在订单审批时给出交付/质量/价格/供应商征信风险综合评分与风险等级[cite:27]。

**对标启示**：中国头部产品更强调“外部征信/工商数据 + AI 风控评分 + 全链路预警”，但在公开资料中仍未看到“供应商信用额度 + 实时敞口派生 + 硬门禁/特批”的标准化对象；我们的元数据驱动 + 实时敞口引擎有机会形成差异。

---

## 4. 横向归纳：供应商信用的五个设计维度

| 维度 | 头部产品做法 | 对我们的建议 |
|---|---|---|
| **额度语义** | 仅 NetSuite 有 Vendor Credit Limit（含未开票 PO 可配置，warning only）；Fusion/SAP/D365 无信用额度对象；SRM 套件把信用当财务风险评分项[cite:8][cite:9] | 若做额度，明确“采购/应付敞口”语义，独立于风险评分；支持额度、单笔上限、容忍度、币种、作用域与有效期 |
| **作用域** | NetSuite Vendor 记录；SAP 采购组织/公司代码冻结；D365 global/local legal entity；Fusion 站点/采购 BU[cite:3][cite:6][cite:7][cite:2] | 显式支持 supplier + site/procurement_org/legal_entity 多级作用域与继承/覆盖 |
| **门禁强度** | D365/SAP/Fusion 可硬阻断；NetSuite warning 不阻止保存；Coupa 建议 hold/在途控制；Ariba/Workday 工作流/整改[cite:6][cite:8][cite:11][cite:1] | 做成可配置 `shadow / warn / hard / approval` 策略；每次检查落日志，超限可走特批放行并留审计 |
| **资格/有效期** | Fusion SQM 有效期/到期提醒/自动再认证；Ariba 证书/合同到期监控；Jaggaer 再认证/CAPA；Ivalua 风险自适应评估；Workday 自动告警[cite:5][cite:2][cite:16][cite:14][cite:18] | 建独立 qualification 对象，带有效期/提醒/再认证；资格过期可作为供应商信用状态/hold 的输入 |
| **外部数据与风险评分** | Ariba 60 万+来源/200+事件；Coupa 社区+财务/司法/新闻/筛查；Ivalua/Jaggaer/Workday 第三方数据；Zycus 海量在线数据；用友/金蝶征信/工商数据[cite:1][cite:11][cite:14][cite:16][cite:18][cite:20][cite:24][cite:27] | 不重复造数据源：预留 external_validation 表/接口，先支持导入第三方征信/工商/评级摘要；AI 评分只作参考与建议，不自动改额度/不自动解 hold |

---

## 5. 主要差距与差异化机会

1. **头部产品缺“实时供应商信用敞口”闭环**：
   - NetSuite 额度只看已开票 + 可选未开票 PO，且 warning only，不含 GRIR/未开票收货、预付款、AP 期次、供应商贷项等完整口径[cite:8][cite:9]；
   - Fusion/SAP/D365 有 hold/block，但没有“按交易事实实时计算可用信用”的对象；
   - SRM 套件有风险评分和外部监控，但没有“额度占用/释放/特批”的资金/应付口径。
   → 我们的机会：用与客户信用 P0 同源的单一事实源 + 单一 SQL/CTE 实时派生，做真正可落地的供应商信用额度/敞口引擎（口径需业务确认），并把风险/资格作为门禁输入。
2. **头部产品门禁与评估割裂**：
   - SAP 交易冻结在 S/4HANA，风险/资格在 Ariba；Coupa/Workday 风险处置多建议/流程；D365 hold 与风险模型弱联动；Fusion SQM 与站点 hold 分属不同对象。
   → 我们的机会：在一个元数据平台上把“信用档案 + 风险/资格 + 实时敞口 + 检查日志 + 特批放行 + 拦截器”打通，并可配置 shadow→warn→hard 渐进上线。
3. **AI 与外部数据是头部标配，但不是额度引擎**：
   - 头部产品普遍接入第三方风险/征信数据与 AI 评分/摘要（Ariba、Coupa、Ivalua、Jaggaer、Workday、Zycus、用友、金蝶）[cite:1][cite:11][cite:14][cite:16][cite:18][cite:20][cite:24][cite:27]；
   → 我们应把 AI 定位为“风险摘要/建议/证据提取”，严格区分于“可审计的硬规则与额度计算”，避免模型输出直接改额度或自动解 hold。
4. **不要照搬 NetSuite warning-only**：头部证据表明额度告警不阻断易被绕过；我们可支持 warn 模式兼容渐进上线，但正式阶段应支持 hard 阻断 + 特批审批 + 审计，适配集团/多组织风控要求。

---

## 6. 对自建平台的需求建议（基于竞品证据收敛）

1. **P0 必做**：
   - `supplier_credit_profile`：作用域（supplier/site/procurement_org）、有效期、状态（normal/watch/hold/blocked）、risk_grade、credit_limit/single_po_limit/tolerance/credit_currency、是否计入 PO/AP/prepayment 的开关；
   - 门禁策略：PO 提交/审批前检查（shadow/warn/hard/approval 可配）；供应商状态/hold 检查；资格到期/风险降级可触发复核或 hold；
   - 检查日志 + 特批放行（可复用客户信用日志/approval/release 模式）+ 诊断接口。
2. **P1 建议**：
   - 实时供应商敞口派生（PO 未收货/未开票、GRIR/未开票、AP 未清、预付款、供应商贷项等，需业务定义）；
   - 资格/评估模型：问卷/评分/权重/knockout/outcome/有效期/到期提醒/自动再认证（对齐 Fusion SQM 与 Ariba SLP 的成熟做法）；
   - 外部数据核验接口与证据库（工商/征信/税务/评级摘要、有效期、附件）。
3. **P2 可选**：
   - 风险评分卡/绩效记分卡、供应商分群、改进计划/整改工作流；
   - AI 风险摘要/文档提取（参考 Ariba/Workday/Zycus/金蝶，仅建议不自动改额度）；
   - 第三方数据持续监控与告警。
4. **关键决策点需与业务确认**：
   - “供应商信用”到底控制的是什么：我方对供应商的采购/应付敞口（PO+GRIR+AP+预付款），还是供应商风险/资质评分，还是两者组合；
   - 额度作用域（供应商/站点/采购组织/法人）与币种折算；
   - 审批门禁点与硬/软控制策略、特批层级；
   - 是否纳入供应商贷项/预付款/未开票收货等口径。

---

## 7. 资料缺口与版本说明

1. 本报告以公开官网/官方帮助文档/公开产品资料为主；SAP S/4HANA 的冻结与供应商评估细节部分来自公开实施资料与第三方整理，不同版本、行业解决方案或本地化可能存在差异，落地前应以客户实际 S/4HANA 版本与 Ariba 合同模块范围核实。
2. NetSuite Vendor Credit Limit 的具体计算口径（是否含预付款、贷项、多币种/多子公司汇总）官方帮助仅明确 `Vendor Credit Limit Includes Orders` 包含 entered but unbilled PO，其他边界需实测/查完整帮助；本报告不推断未公开逻辑。
3. Coupa/Ariba/Ivalua/JAGGAER/Workday/Zycus 的“风险评分”“第三方数据源”“工作流/建议”在公开页面披露较充分，但内部评分公式、阈值、与 ERP 交易硬阻断的集成边界公开资料有限；本报告按公开描述归纳，不将其等同于“实时信用额度引擎”。
4. 用友/金蝶公开资料以产品能力/营销文章为主，具体数据模型、额度字段与 API 细节未公开；本报告只归纳其“供应商全生命周期 + 风险预警/风控 + 外部征信/AI 评分”的方向。
5. 本报告日期 2026-12-19，后续产品版本升级可能新增能力（尤其 AI Agent/外部数据连接），实施前建议再核对最新 Release Notes。

---

## 8. 来源

1. [SAP Ariba Supplier Risk（产品页：评估 / 缓解 / 监控、60 万+来源、200+风险事件）](https://www.sap.com/products/spend-management/supplier-risk.html)
2. [SAP Ariba Supplier Lifecycle and Performance（产品页：模块化问卷、加权计分卡、证书/合同到期监控、Supplier 360）](https://www.sap.com/products/spend-management/supplier-lifecycle.html)
3. [SAP S/4HANA Vendor Evaluation 实现资料（加权硬指标/软因素问卷、Fiori 权重与评分）](https://www.pikon.com/uk/blog/supplier-evaluation-in-sap-success-through-partner-optimisation/)
4. [SAP 供应商冻结/采购冻结/记账冻结（S/4HANA 实现资料）](https://itcanvass.com/sap-mm-vendors)
5. [Oracle Fusion Cloud 供应商信用研究（本站：SQM / 站点 holds / Invoice Amount Limit / 26B/26C 等）](research-fusion-supplier-credit-2026-12-19.md)
6. [Microsoft Learn — Global and local vendor holds (preview)](https://learn.microsoft.com/en-us/dynamics365/supply-chain/supplier-engagement/supplier-engagement-vendor-holds)
7. [Microsoft Learn — Set up vendor accounts: Putting a vendor on hold](https://learn.microsoft.com/en-us/dynamics365/supply-chain/procurement/set-up-vendor-accounts)
8. [NetSuite Help — Setting Vendor Credit Limits](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_161960732270.html)
9. [NetSuite Help — General Accounting Preferences（Vendor Credit Limit Warnings / Includes Orders）](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N1385293.html)
10. [NetSuite Help — Vendor Bill / Available Vendor Credit 与警告行为](https://system.netsuite.com/help/helpcenter/en_US/srbrowser/Browser2019_2/script/record/vendorbill.html)
11. [Coupa — Supply Chain Risk Monitoring（动态评分、spend-at-risk、在途控制建议）](https://www.coupa.com/products/supplier-management/supply-chain-risk)
12. [Coupa Documentation — Risk Assess REST API](https://docs.coupa.com/en/developer-documentation/risk-assess-integrations/risk-assess-rest-api)
13. [Coupa Documentation — 供应商门户上传证书](https://docs.coupa.com/en/supplier-documentation/coupa-for-suppliers/the-coupa-supplier-portal-or-csp/manage-your-csp-account-and-profile/create-and-manage-your-business-profile-in-the-csp/certificates-and-diversity-reports/how-to-upload-certificates-as-a-supplier)
14. [Ivalua Blog — Vendor Risk Management（风险评估、第三方数据、风险维度、自适应流程）](https://www.ivalua.com/blog/vendor-risk-management/)
15. [Ivalua Blog — Vendor Risk Assessment（财务稳定性与信用可靠性等风险参数）](https://it.ivalua.com/blog/valutazione-del-rischio-dei-vendor-come-strutturare-il-processo-e-garantire-la-conformita/)
16. [JAGGAER — Supplier Intelligence（准入/资格评估、记分卡、风险分群、Moody's/Sphera/EcoVadis）](https://www.jaggaer.com/solutions/supplier-intelligence)
17. [JAGGAER — Supplier Management & Performance Product Brief（PDF）](https://www.jaggaer.com/wp-content/uploads/Supplier-Management-and-Performance-Product-Brief.pdf)
18. [Workday — Supplier Management Software（持续风险监控、第三方数据、协作评分卡、行动方案）](https://www.workday.com/en-us/products/spend-management/strategic-sourcing-supplier-management.html)
19. [Workday Documentation — Automate Supplier Workflows（按风险等级/分群/第三方结果触发流程）](https://doc.workday.com/user-guide/en-us/strategic-sourcing-sourcing-managers/supplier-management/automate-supplier-workflow.html)
20. [Zycus — Supplier Relationship Management 指南（iRisk：360°风险、外部数据、动态评分、供应商分群）](https://www.zycus.com/blog/supplier-relationship-management/supplier-relationship-management-a-comprehensive-guide)
21. [GEP — Supply Risk Management（风险评估、优先级、治理与报告）](https://www.gep.com/managed-services/procurement-outsourcing/supply-risk-management)
22. [GEP — Supply Chain Risk Management (Consulting)（多源内外部数据输入）](https://www.gep.com/strategy/supply-chain-consulting/supply-chain-risk-management)
23. [用友 BIP 采购云（供应商管理：注册→风险预警、分级资质、绩效评估、画像分析、奖励与改善）](https://www.yonyou.com.hk/zh-hant/solutions/procurement-management/)
24. [用友 BIP 采购云 / 企业画像风控能力（AI 驱动数字化采购、外部数据与风险模型）](https://www.yonyou.com/subject/gd-cg-zhcg)
25. [金蝶云·星瀚采购云（供应商全生命周期、组织/品类双维度管控、准入/绩效智能评估）](https://www.kingdee.com.hk/products/cosmic/purchase/)
26. [金蝶 AI 采购平台（AI 核验资质/信用评级/经营状态、动态档案、超额付款等风险预警）](https://www.kingdee.com/resources/activity_center/articles/1529876096028918849)
27. [金蝶 AI 采购风控平台（AI Agent + 规则引擎、内外部征信数据、全链路风控）](https://www.kingdee.com/resources/ai-agent/1487129753241313281)
28. [金蝶云社区 — 采购风控助手产品介绍](https://club.kdcloud.com/knowledge/858424017085442560)
