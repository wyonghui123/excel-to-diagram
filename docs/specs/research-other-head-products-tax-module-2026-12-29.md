# 其他头部产品税务模块研究（对标 Oracle Fusion / SAP 税务）

> 研究日期：2026-12-29
> 目的：在已完成的 [research-fusion-tax-module-2026-12-19.md](research-fusion-tax-module-2026-12-19.md) 与 [research-sap-tax-module-2026-12-19.md](research-sap-tax-module-2026-12-19.md) 基础上，补充 Microsoft Dynamics 365、NetSuite、Workday、Infor、Epicor、Sage Intacct、Coupa、Odoo 等 ERP/采购平台，以及 Vertex、Avalara、Thomson Reuters ONESOURCE、Sovos 等专业税务引擎、用友/金蝶/百望云等国内厂商的税务能力，作为 [plan-tax-module-proposal-2026-12-29.md](plan-tax-module-proposal-2026-12-29.md) 的对标依据。
> 范围：交易税（VAT/GST/Sales Tax/Excise）、预扣税（WHT）、税确定与计算、税务合规/申报/电子发票、税务数据与风险；不覆盖企业所得税、递延税、转让定价等企业税领域。
> 说明：内容来自公开产品文档、数据表与厂商页面（见文末 Sources）。厂商文档颗粒度不一，标注「未证实/待核实」处需以当前版本与合同为准。

---

## 1. 结论先行

1. **主流 ERP 的交易税架构高度趋同**：税码/税组 + 税务登记号 + 税率表 + 税期间/税务机关 + 申报/账务过账；差异主要在「是否有独立可配置的税确定规则引擎」「是否有外部税引擎接入」「本地化/电子发票深度」。
2. **Dynamics 365 Finance 是「双引擎」代表**：内置 Sales tax（税码、税组、物料税组、税务机关、结算期间、WHT 代码/组、税 on tax 复合税）覆盖 100+ 国家/地区；同时提供独立的 **Tax Calculation** 服务（原 LCS/RCS 体系演化），支持高级税确定（自动确定税组/物料税组/税码、多税务登记号、可配置公式与条件、跨法人共享配置），并通过 **Universal Tax Rate API** 接入 Vertex/Avalara/Wolters Kluwer/Thomson Reuters 等外部税务引擎。与 Fusion 的「统一引擎 + 配置所有权」和 SAP 的「税码 + 外部引擎」最接近的混合路线。
3. **NetSuite（SuiteTax）** 以「Nexus 决定用哪个税引擎」为核心，把交易税计算委托给与 Nexus 关联的税引擎（内置或第三方），税务类型决定过账影响，税码承载税率；支持 WHT（用「Does Not Add To Transaction」专用税类型，发票/账单时触发）、反向征税、不可抵扣 VAT、OSS 税码；2026 年瑞士/欧盟 OSS 等税率表仍持续更新。
4. **Workday Financials** 强在**交易税规则与可回收性**：税码可组合多个税率（如 BC 的 PST+GST），交易税规则按国家/物料/支出类别/税收物料组自动推导 tax applicability、税码、可回收率和 tax option；支持第三方税务集成（需第三方为空税率占位）、VIES/UK VAT 税号校验、SAF-T/FEC/GoBD/1099/DAS2 等合规报表与部分电子申报（ELSTER）。
5. **Infor / Epicor / Sage Intacct 走「本地化包 + 税务引擎 + 外部服务」**：Infor LN/M3/Business Cloud 有独立税务子模块与 GST 税种/税码/税表码、HSN/SAC；Epicor 有 Tax Engine（税制/税类/税率生效日/税务类别/税报告类别/税箱）+ Tax Connect（美国销售税自动计算、免税证书、申报）+ 各国 CSF（印度 GST/TDS/电子发票、泰国 WHT 开票或付款时点、新西兰 GST 与 WHT/自评/逆向征收、预扣税）；Sage Intacct 有 Taxes 应用（VAT/GST 单辖区标准方案如法国 TVA、多辖区销售税、Avalara/Advanced Tax 推导）+ Sage Regulatory Reporting 申报。
6. **Coupa 等采购平台不自己维护全球税率内容**：通过 ONESOURCE/Vertex/Avalara 等集成在发票提交时取数、回写税额/税码，并比对供应商填报税额做异常标记；Sovos 明确把 Coupa、Jaggaer、Zycus 等列为其采购生态集成对象。
7. **专业税务引擎（Vertex/Avalara/ONESOURCE/Sovos）是「内容 + 确定 + 合规」的外部大脑**：全球税率与规则库（Vertex O Series 300+ 国家、ONESOURCE 215 国家/74,000+ 税局/174,000+ 商品服务分类、Avalara AvaTax 实时计算并解释逐行判定、Sovos 185+ 国家 VAT 确定 + 71 国申报 + 电子发票/SAF-T），提供地址校验、辖区判定、免税证书管理、申报/电子发票/CTC，并以标准 API 嵌入 ERP。**Fusion/SAP/D365/NetSuite/Workday/Sage/Odoo 都提供与它们的集成或用它们做兜底。**
8. **国内厂商（用友、金蝶、百望云）强在「票财税一体化 + 中国税制」**：以发票（数电票/乐企直连）为入口，覆盖进销项采集、勾选认证、全税种计税、一键申报、税务风险模型/预警与集团税务共享；与 SAP/Fusion 的「全球交易税引擎」定位不同，更偏中国合规与发票运营。
9. **对平台的启示**：行业已形成「事务税码（交易锚点）+ 确定规则（默认推导）+ 外部税引擎适配（内容/复杂辖区）+ 税务数据底座（申报/对账）」四层分工；没有一家头部产品把全球税率内容内置到 ERP 核心，也没有一家把申报/电子发票留在核心算税逻辑里。这验证了我们「轻引擎 + 可解释 + 适配器」的方向。

---

## 2. 能力地图总览

| 产品 | 定位 | 税确定方式 | 税率/规则内容 | WHT | 申报/电子发票 | 外部引擎集成 | 可解释/模拟 |
|---|---|---|---|---|---|---|---|
| **D365 Finance** | 中大型企业 ERP | 内置 Sales tax（税码/税组/物料税组/税务机关/结算期间）+ **Tax Calculation** 高级确定（多登记号、公式/条件、跨法人共享） | 内置多国；高级内容在 Globalization studio（RCS/LCS 演进） | 有（WHT 代码/组、net/gross 基数、按金额变税率、销售/采购场景） | 内置欧盟/多国申报；电子发票靠本地化与 ISV | **Universal Tax Rate API**：Vertex（可用）、Avalara/Wolters Kluwer/Thomson Reuters（规划中） | Tax Calculation 提供配置化条件与公式；逐行解释能力依赖外部引擎/配置 |
| **NetSuite SuiteTax** | 中大型云端 ERP | Nexus 决定调用哪个税引擎（内置 SuiteTax 或第三方），税类型决定过账，税码承载税率/组合 | 内置税率表持续更新（OSS 六类税码等）；美国/复杂辖区靠引擎 | 有（专用税类型，发票/账单时计算）；反向征税、不可抵扣 VAT 有 | SuiteTax 税务报告/申报与 SuiteApp 生态 | 支持第三方税引擎绑定到 Nexus | Tax Details 展示引擎返回明细（引擎给什么展示什么） |
| **Workday Financials** | 大型企业 HCM+财务 | 交易税规则（国家/物料/支出类别/税收物料组/Worktag）自动填充 tax applicability、税码、可回收率、tax option；税码可组合多税率 | 内置税类别/税率/适用性/可回收性；美国等复杂场景靠第三方 | 有（税种示例含预扣税；1099/DAS2 等付款类申报） | SAF-T/FEC/GoBD/ELSTER/VIES/UK VAT 校验、部分电子申报 | 第三方税务集成（第三方需建空税率占位） | 规则可覆盖优先级（item 规则可覆盖其他税码/适用性） |
| **Infor（LN/M3/CloudSuite）** | 行业 ERP | 税务子模块：税实体/税系统（Infor Tax 或外部）、税码、税表码、税率、税种（GST CGST/SGST/IGST）、HSN/SAC 映射 | 本地化国家包 + Infor Tax 内容；外部系统可选 | 各国本地化包支持（如印度 TDS） | 各国增值税/销售税申报报表、本地化申报 | 支持外部税系统标识 | 未见统一模拟器；按模块文档 |
| **Epicor Financials** | 中型制造/分销 ERP | Tax Engine：税制/税类/税 liability/产品税类别/税报告类别/税箱、税率生效日覆盖；Tax Connect 自动判定辖区 | Tax Connect（美国销售税内容+申报）；CSF 国家包 | 有（泰国开票或付款时点；印度 TDS） | Tax Connect 申报；印度电子发票（CSF） | Tax Connect 可选；外部引擎集成视版本 | 税率生效日覆盖与税制配置可见；无独立模拟器证据 |
| **Sage Intacct** | 中型云端财务 | Taxes 应用：单辖区标准方案（法国 TVA、新加坡 GST 等）或多辖区销售税；Advanced Tax 税表映射；Avalara AvaTax 集成 | 标准方案税率 + Avalara 内容 | 未见独立 WHT 引擎（待核实） | Sage Regulatory Reporting（电子申报或导出）、SAF-T/FEC 等报表 | Avalara AvaTax（AR 发票/ recurring invoice 等） | 报表可核对申报取数；无模拟器证据 |
| **Coupa** | 采购/支出管理（BSM） | 不自建全球税确定；发票提交时调用 ONESOURCE/Vertex/Avalara 等取税并与供应商填报比对 | 外部引擎提供 | 外部引擎/合规套件（如 Sovos 的 WHT） | 依赖外部合规套件；采购侧 VAT 校验/差异标记 | ONESOURCE、Vertex（CoupaLink 认证）等 | 外部引擎回写税码/税额并标记差异 |
| **Odoo** | 开源/中小企业 ERP | 行上税（tax）计算，财政状况（fiscal position）做映射；美国可用 TaxCloud/Avalara 等 | 社区/企业本地化包，各国税率表随版本更新 | 有基础 WHT/税种配置（以本地化包为准） | 税报表 + 各国本地化申报模块（企业版/第三方） | TaxCloud、Avalara 等 | 计算简单透明；无统一模拟/审计轨迹 |
| **Vertex O Series** | 专业税务引擎 | 全球间接税确定（销售/使用/VAT/通信/租赁），地址清洗与经纬度辖区判定，全球供应地规则（三角贸易） | 300+ 国家内容、行业内容、自定义内容 | 与合规套件组合（另购） | 与申报/合规产品组合 | 与 SAP/D365/Coupa/电商等预置集成 | 内容与判定可审计；有免税证书管理 |
| **Avalara AvaTax** | 专业税务引擎 | 实时多税种计算（美国销售使用税、VAT、行业税），逐行判定解释，交易数据校验 | 全球税率/规则内容，跨境关税/进口估算（190+ 国家） | 合规套件中有 WHT 相关（信息申报/预扣） | E-Invoicing and Live Reporting、VAT Reporting、Managed VAT Reporting | 与主流 ERP/电商/计费集成；提供 MCP 接入 | 「explains line-item determinations」，可解释性作为卖点 |
| **Thomson Reuters ONESOURCE** | 专业税务引擎 | 间接税确定（销售使用税/VAT/GST/消费税），215 国家/74,000+ 税局/174,000+ 分类；专利端到端自动化 | 自有内容团队 + 认证流程（SSAE 18/ISAE 3402） | 与预扣/信息申报套件组合（待核实） | 间接税合规/申报与电子发票套件 | 与 ERP/财务/账单/电商预置与定制集成；Coupa 配置指南 | 规则/内容可审计；可标记供应商发票税额差异 |
| **Sovos** | 专业税务合规平台 | 全球税确定 + VAT 确定（185+ 国家）、IPT、使用税；CertManager 证书管理 | 全球内容；采购/AP 场景（含 Coupa/Jaggaer/Zycus） | Information Reporting & Withholding（1099、TIN 匹配、ACA 等） | eInvoicing/eReceipt/eArchive、VAT 申报（71 国）、SAF-T、SUT 申报 | SAP（认证 add-on）/Oracle/NetSuite/采购平台 | 合规网络与对账；风险/差异管理 |
| **用友（BIP/税务云）** | 中国 ERP/云 | 全税种计税自动化：销项/进项发票数据自动归集、计税规则引擎、自定义报表 | 中国税制与实时税政内容；乐企平台/电子税务局直连 | 个税等通过人力/薪酬对接（税种覆盖视模块） | 一键申报（增值税申报表及附表）、乐企直连电子税务局、数电票 | 与业务/财务系统、发票平台、税局直连 | 税务风险管控与税务分析；无模拟器公开证据 |
| **金蝶（星瀚/星空 税务云）** | 中国 ERP/云 | 业财税票资档一体化：涉税数据采集、智能算税、一键报税、多维计税（V8.0 新特性） | 实时税政内容、申报表同步更新 | 个税等模块化（视产品线） | 一键申报/缴款、乐企服务、全票种开票用票、风险预警 | 税企直连、乐企平台、银行/发票生态 | 内置风险模型、事中事后管控；无模拟器公开证据 |
| **百望云** | 中国票财税数字化 | 以发票为核心：票财税一体化方案、统一税费计算规则与申报流程、税务数据底座 | 中国发票/税制合规规则、风险模型（发票风险预警、供应商风险监控、税务风险测评） | 以发票/申报数据为基座，WHT 非主打（待核实） | 发票全流程、数电票、申报协同、合规风控 | 与业务/财务系统、税局/乐企对接 | 风险监控与大数据分析；无税确定模拟器 |

---

## 3. 分产品观察

### 3.1 Microsoft Dynamics 365 Finance：双引擎 + 外部税 API

- **内置 Sales tax**：销售税代码（tax code）存储税率与计算规则，关联结算期间（settlement period）与税务机关（tax authority）；税务机关定义申报缴纳对象与报表版式。支持销售税/VAT/GST/单位费用/预缴税等间接税；支持「税 on tax」复合计算（计算来源选择 Tax on tax，则按同一行其他税额合计为基数）。[cite:1][cite:2][cite:3][cite:4]
- **Withholding tax**：在 Indirect tax > Withholding tax 下定义 WHT 代码与 WHT 组，供应商挂组，付款时扣缴；基数可选净额或含税总额，税率可随发票金额变化；也支持销售场景（客户付款时预扣）。[cite:1][cite:5]
- **Tax Calculation（高级引擎）**：按法人启用；配置项含税配置版本、税码、税组、物料税组、税组适用性/物料组适用性；能力包括增强确定机制自动选择税组/物料税组/税码、单法人多税务登记号自动匹配、转移订单的税确定/计算/过账/结算、可配置计算公式与条件、跨法人共享确定与计算方案。[cite:6][cite:7]
- **Universal Tax Rate API**：在 Tax Calculation 数据模型上定义标准 API，让外部税务服务在同一框架内提供税率确定、税额计算与扩展能力；官方文档列 Vertex（可用）、Avalara/Wolters Kluwer/Thomson Reuters（规划中）；Microsoft 提供平台与 API，ISV 提供税内容与税率、单独订阅。[cite:8][cite:9]
- **启示**：D365 演示了「内置基础引擎保底 + 高级引擎按法人开启 + 标准 API 接外部内容」的渐进路径；与我们建议的「规则/默认 + provider 适配器」一致。其多登记号自动匹配、跨法人共享配置值得在 P1/P2 对标。

### 3.2 NetSuite SuiteTax：Nexus 路由 + 引擎委托

- **Nexus 决定引擎**：保存或预览交易时，SuiteTax 通过 nexus 查找逻辑决定使用哪个税引擎，调用后把税明细回填到 Tax Details 子页（引擎返回什么展示什么，不建议自定义该子页）。[cite:10]
- **税类型与税码**：税类型关联 nexus，决定税额如何影响交易（是否计入总额/毛额、过账到哪个资产负债表科目），本身不影响计算；税码承载税率与组合。[cite:11]
- **WHT / 反向征税 / 不可抵扣**：SuiteTax 下 WHT 用特殊税类型「Does Not Add To Transaction」实现，在发票或账单创建时触发；支持带总账过账的反向征税、不可抵扣 VAT 计入物料成本。[cite:12]
- **欧盟 OSS**：为 OSS 交易预置 6 类税码（标准/减税/超减/超超减/零税率/不适用），税率表持续更新（页面标注 2026-12 更新）。[cite:13]
- **启示**：把「用哪个引擎」和「税码/税类型」分开，是外部引擎接入的干净抽象；我们的 provider 路由可借鉴 Nexus 概念（按法人/国家/税种路由到内部或外部引擎）。

### 3.3 Workday Financials：交易税规则 + 可回收性

- **交易税配置**：可配置 Workday 报告/计算采购或销售中支付、自评、收取的税；税额可分配到支出行或单独税务日记账行；税码可组合多个税率（例：不列颠哥伦比亚的 PST+GST 合成一个税码）。[cite:14]
- **交易税规则**：按国家、物料、支出类别、税收物料组、Worktag 自动填充税码、tax applicability、可回收率、tax option；item 级规则可覆盖其他税码与适用性；在供应商发票、采购订单、临时付款行级生效。[cite:15][cite:16]
- **第三方集成约束**：可用 Workday 自身或第三方税务集成；第三方需在 Workday 建空税率占位以回写税率；必须有活跃的默认税码与行税码才能提交单据。[cite:14]
- **合规与报表**：VIES/UK VAT 税号校验；支持 SAF-T Core/Norway、FEC、GoBD 审计合规报表，以及 1099-MISC/NEC、法国 DAS2、全球第三方付款文件；部分国家电子申报（如英国/德国 ELSTER）；支持与税务分类账对账。[cite:17]
- **启示**：Workday 把「税属性默认填充规则」做成核心配置对象（applicability/税码/可回收率/option），与我们的 `tax_rule` 四因子设计相近；其「可回收性」作为税规则的一等属性和费用场景值得借鉴。

### 3.4 Infor / Epicor / Sage Intacct：本地化与税务引擎组合

- **Infor**：LN 有税务子模块与增值税申报；M3/Food Supply 等支持印度 GST（CGST/SGST/IGST）与 Tax Table Code 组合，关联 HSN/SAC 与总账科目；可选外部税系统（如 Infor Tax）。[cite:18][cite:19][cite:20]
- **Epicor**：Tax Engine 含税类/税务类别/税报告类别/税箱、税率生效日覆盖；Tax Connect 自动按交易地点计算美国销售税、管理免税证书、生成辖区报表并支持申报与电商实时税率；CSF 提供印度 GST/TDS/电子发票、泰国 WHT（开票或付款时点）、新西兰 GST 及 WHT/自评/逆向征收（区分 Invoicing、Withholding、Self-Assessment 三种征收类型）。[cite:21][cite:22][cite:23][cite:24][cite:25]
- **Sage Intacct**：Taxes 应用面向 VAT/GST 与企业间销售使用税；单辖区用标准税务方案（法国 TVA、新加坡 GST 等），多辖区配置销售税；交易行自动确定销售税可走 Advanced Tax 税表映射或 Avalara AvaTax；Sage Regulatory Reporting 生成申报表并电子提交或导出，标准方案配套汇总/明细/区域报表用于对账。[cite:26][cite:27][cite:28][cite:29]
- **启示**：中型 ERP 普遍不做全球内容，而用「本地化标准包 + 可选外部税引擎 + 监管报表」组合；我们同样把「内容/申报格式」外置，核心只做与本地化无关的税确定与数据底座。

### 3.5 Coupa 与 Odoo

- **Coupa**：采购/支出管理平台，VAT/税确定依赖 ONESOURCE、Vertex（CoupaLink 认证集成，Vertex O Series 接收 Coupa 交易明细回写税额）、Avalara 等；可在提交时获取税信息、记录税码/税额，并对供应商填报税额与引擎结果差异做标记复核。[cite:30][cite:31][cite:32]
- **Odoo**：税配置在行上，按税配置自动计算并生成税务日记账项，税报表可查看税基/税额借贷并用于申报；财政状况（fiscal position）做税映射；美国销售税可接 TaxCloud（TIC 税分类）或 Avalara。[cite:33][cite:34][cite:35]
- **启示**：采购侧对税的核心诉求是「发票校验与差异复核」，不是自己算税；我们的供应商发票场景应把外部/内部引擎结果与供应商填报做一致性检查。

### 3.6 专业税务引擎（Vertex / Avalara / ONESOURCE / Sovos）

- **Vertex O Series**：自动化/集中化间接税确定（销售、使用、VAT、通信、租赁税），地址清洗与经纬度精度辖区判定，全球供应地规则（三角贸易）、产品与服务可税性规则、自定义内容、免税证书管理与自助豁免流程、300+ 国家内容，多部署（云/本地）与 ERP/电商/采购集成。[cite:36][cite:37][cite:38]
- **Avalara AvaTax**：实时多税种计算与逐行判定解释（explains line-item determinations）、交易数据校验；AvaTax Cross-Border 估算 190+ 国家关税/进口税；合规套件含 E-Invoicing and Live Reporting、VAT Reporting、Managed VAT Reporting；提供 MCP 让 AI 智能体调用。[cite:39][cite:40][cite:41]
- **Thomson Reuters ONESOURCE Determination**：覆盖 215 国家/74,000+ 税局/174,000+ 商品服务分类，专利端到端确定引擎，SSAE 18/ISAE 3402 认证流程，预置与定制集成到 ERP/财务/账单/电商；与 Coupa 有配置指南并标记发票税额差异。[cite:42][cite:43][cite:44][cite:45]
- **Sovos**：Agentic 税务合规平台四大产品组——间接税套件（Global/VAT/IPT 确定、CertManager、Use Tax、eInvoice/eReceipt/eArchive、SUT Filing、VAT Reporting 71 国、SAF-T）、信息申报与预扣（1099、WHT、TIN 匹配、ACA）、数字信任、行业专项；VAT 确定覆盖 185+ 国家；采购集成 Coupa/Jaggaer/Zycus/Tradeshift 等，ERP 集成 SAP（认证 add-on）/Oracle/NetSuite。[cite:46][cite:47][cite:48]
- **启示**：专业引擎护城河是「内容 + 地址/辖区判定 + 免税证书 + 申报/电子发票 + 审计认证」，不是税码界面。我们的适配器接口应把这些作为外部能力建模：determine / calculate / validateRegistration / exemptionCertificate / report / eInvoice，并明确「内部引擎只负责规则与默认，全球内容走外部」。

### 3.7 国内厂商（用友 / 金蝶 / 百望云）

- **用友（BIP / 税务云）**：以发票为入口的「票财税」一体化——进项发票采集、价税分离、查验查重、合规校验、勾选认证与对账；进项发票池直连电子底账库；计税申报打通数据源自动抽取、税金自动计算、一键申报与实缴统计、税金自动核算；集团侧支持全税种计税、税务风险管控、乐企平台直连电子税务局（增值税申报表及附表）。[cite:49][cite:50][cite:51][cite:52]
- **金蝶（星瀚/星空 税务云）**：业财税票资档一体化，涉税数据归集、智能算税、一键报税/缴款、申报任务监控；全票种开票用票与乐企服务；风险管控含业务端发票校验、财务端自动对账、申报表金三校验与风险预警；V8.0 强调多维计税、非税收入管理、AI 问答与智能风控。[cite:53][cite:54][cite:55][cite:56]
- **百望云**：票财税一体化解决方案（统一基础设施/用户权限/业务与数据标准/税费计算规则与申报流程/地区政策口径），面向集团提供发票全流程、数电票、税务数据底座；税务风险管理平台含发票风险预警、供应商风险监控、税务风险测评、大数据监控。[cite:57][cite:58][cite:59]
- **启示**：国内厂商的差异化在中国税制与发票/税局直连，不在全球交易税规则引擎；若平台面向中国合规，发票与申报适配器应优先对接乐企/电子税务局与数电票，而核心税确定仍可保持中立模型。

---

## 4. 横向对比小结（含 Fusion / SAP）

| 维度 | Fusion Tax | SAP | D365 | NetSuite SuiteTax | Workday | 专业引擎（Vertex 等） | 国内厂商 |
|---|---|---|---|---|---|---|---|
| 交易税码模型 | Regime/Tax/Jurisdiction/Status/Rate + 配置所有权 | Tax Code + 计算程序/条件技术 | Sales tax code + 税组/物料税组 + Tax Calculation | Nexus + Tax Type + Tax Code | Tax Code（可组合税率）+ Tax Rule | 内容驱动，API 返回税行 | 发票 + 税种/税率 + 申报规则 |
| 确定规则引擎 | 强（9 步 + 规则/条件集/因子） | 中（条件技术，偏定价/本地化） | 强（Tax Calculation 公式/条件/适用性） | 弱（委托引擎） | 中强（规则按国家/物料/类别/Worktag） | 极强（全球内容 + 辖区判定） | 中（计税规则 + 申报取数） |
| 多主体共享/覆盖 | 强（4 种订阅） | 中（公司代码 + 本地化） | 强（跨法人共享方案、多登记号） | 中（Nexus/子公司） | 中（公司层配置） | 强（多实体/多 ERP 集中） | 强（集团税务共享/管控） |
| 预扣税 | 强（分类/证书/负税额行） | 强（Extended WHT Type/Code） | 中强（WHT 代码/组、net/gross、按金额变率） | 中（专用税类型） | 中（税种含 WHT、1099/DAS2） | 另购合规套件 | 视模块（个税/非税） |
| 进项回收/不可抵扣 | 强（主/次回收类型） | 中（本地化/条件类型） | 有（WHT/税计算，回收细节待核实） | 有（不可抵扣 VAT 入成本） | 强（可回收率是税规则属性） | 有（Use Tax Manager/CertManager） | 有进项转出/勾选（中国语境） |
| 电子发票/申报 | 依赖伙伴/本地化 | 极强（DRC） | 本地化 + ISV | SuiteApp 生态 | 中（部分电子申报/SAF-T/ELSTER） | 极强（Avalara/Sovos/Vertex 合规套件） | 极强（乐企/税局直连/数电票） |
| 外部引擎集成 | 有伙伴生态 | 有（Vertex/Avalara 等） | 有（Universal Tax Rate API） | 有（Nexus 绑定引擎） | 有（第三方集成 + 空税率占位） | 本身就是 | 主要自建/税局直连 |
| 可解释/模拟 | Tax Simulator（强） | 无统一模拟 | 配置化条件/公式，可审计 | Tax Details 原样展示 | 规则覆盖优先级可见 | 逐行判定解释（Avalara 主打） | 风险预警/分析，无模拟器证据 |

---

## 5. 对平台方案的修正建议

1. **保留方向不变**：轻引擎 + 税码锚点 + 可解释 + 税务事实表 + 适配器，与 D365/Workday/Sage/NetSuite 的行业分工一致；不需要因头部产品而扩大核心范围。
2. **补强 P1 的两个点**：
   - **多税务登记号自动匹配**（D365 Tax Calculation 能力）：一个法人下多个 TRN 时按交易国家/税种/业务场景自动选择，`party_tax_registration` 已具备基础，需要在流水线第 4 步明确「第一方登记号」选择规则与 trace。
   - **可回收性作为税规则属性**（Workday）：把「税是否可抵扣/可回收及回收率」提前挂在税码/税规则上，为 P2 进项回收做接口预留，而不是 P2 才从零建模。
3. **明确 provider 路由**（NetSuite Nexus 启示）：在适配器层增加 `engine_routing`（按租户/法人/国家/税种决定走内部引擎或外部 provider），避免每张单据硬编码走哪套。
4. **申报与发票适配器的优先级按市场定**：中国场景先对接乐企/电子税务局/数电票（用友/金蝶/百望模式）；欧美场景优先做 SAF-T/VAT 申报导出与 Vertex/Avalara/ONESOURCE/Sovos 的通用 provider 接口。
5. **不追内容军备竞赛**：全球税率/规则内容（215 国家、74,000 税局量级）只通过外部引擎获取；平台内只维护业务自有的税码、豁免、特殊规则和本地税率，并保留内容版本/生效期/来源标记。
6. **供应商发票差异校验**（Coupa/ONESOURCE 模式）：P1 对账规则中加入「供应商发票填报税额 vs 我方引擎/税行结果」比对，差异出问题清单，不自动改动业务单据。

---

## 6. 资料缺口与待核实

| 项 | 状态 | 建议核实方式 |
|---|---|---|
| D365 内置 Sales tax 与 Tax Calculation 的能力边界与许可 | 部分公开资料，功能随版本变化 | 查 Microsoft Learn 当前版本与 License Guide |
| Workday 是否支持独立 WHT 引擎（非 1099/DAS2 类） | 未证实 | 查 Workday 当前版本税务文档/合同范围 |
| Infor LN/M3/CloudSuite 的税务模块统一能力矩阵 | 仅有分散文档 | 查 Infor 产品文档门户与本地化指南 |
| Sage Intacct WHT 与多国本地化申报覆盖 | 未证实 | 查 Sage Intacct 帮助中心 Taxes/Regulatory Reporting |
| Coupa 内置税能力（是否仅依赖伙伴） | 趋势明确，细节待证实 | 查 Coupa 当前版本与伙伴集成清单 |
| 用友/金蝶/百望云的具体税种覆盖与 WHT 能力 | 公开资料以营销页为主 | 查产品手册/招标文档或售前资料 |
| 专业引擎价格与实施周期 | 公开资料不含报价 | 以厂商报价与 POC 为准 |

---

## 7. 参考来源（Sources）

1. Microsoft Learn：Describe tax capabilities（D365 Finance 税务能力总览） — https://learn.microsoft.com/zh-hk/training/modules/explore-microsoft-dynamics-365-finance-core-capabilities/5-explore-tax-capabilities
2. Microsoft Learn：Sales tax overview（销售税代码/结算期间/税务机关） — https://learn.microsoft.com/en-gb/dynamics365/finance/general-ledger/indirect-taxes-overview
3. Microsoft Learn：销售税概览（中文） — https://learn.microsoft.com/zh-cn/dynamics365/finance/general-ledger/indirect-taxes-overview
4. Microsoft Learn：Set up tax codes（含 Tax on tax 复合税） — https://learn.microsoft.com/en-us/dynamics365/finance/localizations/global/set-up-tax-codes
5. Microsoft Learn：Withholding tax in sales transactions — https://learn.microsoft.com/es-es/dynamics365/finance/general-ledger/withholding-tax-in-sales-transactions
6. Microsoft Learn：Get started with Tax Calculation（按法人启用、税配置版本、税码/税组/适用性） — https://learn.microsoft.com/en-us/dynamics365/finance/localizations/global/global-get-started-with-tax-calculation-service
7. Microsoft Learn：Tax Calculation overview（高级确定、多登记号、跨法人共享） — https://learn.microsoft.com/en-ie/dynamics365/finance/localizations/global/global-tax-calcuation-service-overview
8. Microsoft Learn：Universal Tax Rate API overview（外部税务服务提供方） — https://learn.microsoft.com/en-us/dynamics365/finance/localizations/global/universal-tax-rate-api-overview
9. Microsoft Learn：TechTalk Tax calculation updates（2024，Vertex/Avalara 集成） — https://learn.microsoft.com/ja-jp/dynamics365/guidance/techtalks/finance-tax-updates-2024
10. Oracle NetSuite Help：Tax Details on Transactions in SuiteTax（Nexus 决定税引擎） — http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_4283867856.html
11. Oracle NetSuite Help：Understanding Tax Types and Tax Codes in SuiteTax — http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_4283869397.html
12. Oracle NetSuite Help：Differences between SuiteTax and Legacy Tax（WHT/反向征税/不可抵扣） — http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_0315035511.html
13. Oracle NetSuite Help：Tax Code Provisioning in One Stop Shop (OSS) — https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_163107998132.html
14. Workday Docs：Setup Considerations: Transaction Taxes（税码组合、第三方集成、空税率占位） — https://doc.workday.com/admin-guide/en-us/financial-management/financial-transaction-taxes/transaction-taxes/zvb1566602964432.html
15. Workday Docs：Setup Considerations: Transaction Tax Rules（自动填充税属性） — https://doc.workday.com/admin-guide/en-us/financial-management/financial-transaction-taxes/transaction-tax-rules/wjw1549666114288.html
16. Workday Docs：Configure Transaction Tax Rules for Items / Worktags — https://doc.workday.com/admin-guide/en-us/financial-management/financial-transaction-taxes/transaction-tax-rules/cho1470865900641.html
17. Workday Docs：Reference: General Ledger Capabilities（Tax Processing and Reporting） — https://doc.workday.com/admin-guide/en-us/workday-feature-descriptions/workday-financial-management/future--accounting-and-finance.html
18. Infor LN：User Guide for Taxation（PDF） — https://docs.infor.com/ln/10.5/en-us/lnolh/docs/ln_10.5_comtaxug__en-us.pdf
19. Infor Food Supply：Enabling the GST tax calculations-IN（税码/税表码/HSN） — https://docs.infor.com/ifsm/2023.x/en-us/ifsmolh/ifsmincg/tml1589297874935.html
20. Infor M3：Goods and Service Tax (GST) in India — https://docs.infor.com/m3udi/16.x/en-us/m3beud/finaccths/llx1572938118922.html
21. Epicor：Tax Connect 产品页 — https://www.epicor.com/en-us/products/epicor-financials/tax-connect/
22. Epicor Financial Management：Taxes（Tax Engine/Tax Regimes） — https://e2btek.com/docs/Epicor-Financial-Management-Suite-BR-ENS.pdf
23. Epicor CSF New Zealand：GST 与 WHT/自评/逆向征收 — https://www.epicor.com/en-us/products/epicor-financials/country-specific-functionality/new-zealand/
24. Epicor CSF Thailand：Withholding taxes（开票/付款时点） — https://www.epicor.com/en-us/products/epicor-financials/country-specific-functionality/thailand/
25. Epicor CSF India：GST/TDS/E-Invoice Reporting — https://www.epicor.com/en-us/products/epicor-financials/country-specific-functionality/india/
26. Sage Intacct Help：Taxes application overview（VAT/GST/多辖区销售税） — https://www.intacct.com/ia/docs/en_US/help_action/Taxes/Indirect_Tax/taxes-application-overview.htm
27. Sage Intacct Help：Tax and tax compliance overview — https://www.intacct.com/ia/docs/en_US/help_action/Taxes/taxes-overview.htm
28. Sage Intacct Help：Standard tax solution workflow（Sage Regulatory Reporting） — https://www.intacct.com/ia/docs/en_US/help_action/Taxes/Indirect_Tax/VAT_and_GST/standard-solution-submission-overview.htm
29. Sage Intacct Help：Enter taxable transactions（Advanced Tax/Avalara） — https://www.intacct.com/ia/docs/en_US/help_action/Taxes/Indirect_Tax/Use/Enter_transactions/enter-taxable-transactions.htm
30. Vertex：Coupa Integration Data Sheet（Vertex O Series × Coupa） — https://www.vertexinc.com/sites/default/files/2024-10/Coupa%20Integration-Data%20Sheet_09-24_0.pdf
31. Coupa Blog：How to Overcome Indirect Tax Challenges in Your BSM（ONESOURCE 集成、“差异标记”） — https://www.coupa.com/blog/how-overcome-indirect-tax-challenges-coupa-and-thomson-reuters-onesource/
32. Thomson Reuters：ONESOURCE Indirect Tax Solution for Coupa Configuration Guide（PDF） — https://www.thomsonreuters.com/content/dam/helpandsupp/en-us/Topics/os-determination/files/integrations/coupa/configuration-guide-os-global-tax-solution-coupa-1002.pdf
33. Odoo Documentation：Taxes（税计算/税务日记账/税报表） — https://www.odoo.com/documentation/master/applications/finance/accounting/taxes.html
34. Odoo Documentation：TaxCloud 集成（财政状况、TIC 税分类） — https://www.odoo.com/documentation/user/14.0/zh_CN/accounting/taxation/taxes/taxcloud.html
35. Odoo Documentation：Taxes（中文繁体，税额日记账） — https://www.odoo.com/documentation/19.0/zh_TW/applications/finance/accounting/taxes.html
36. Vertex：O Series Data Sheet（2025-02，全球间接税确定） — https://www.vertexinc.com/sites/default/files/2025-02/vertex-o-series-data-sheet-021225.pdf
37. Vertex：O Series Data Sheet（2025-09） — https://www.vertexinc.com/_sanity-cdn/files/lxv47hos/production/f4f0713f11ce925d3a1b6a0f5f6e059e4aa8186d.pdf/202509-data-sheet-vertex-o-series-0.pdf
38. KPMG：What's new in O Series（300+ 国家内容、供应地规则、豁免管理） — https://kpmg.com/kpmg-us/content/dam/kpmg/pdf/2023/what-indirect-tax-groups-need-from-tax-automation-vertex.pdf
39. Avalara：AvaTax 产品页（实时计算、逐行判定解释） — https://www.avalara.com/us/en/products/calculations.html.html
40. Avalara：VAT solutions（AvaTax + E-Invoicing and Live Reporting + VAT Reporting） — https://www.avalara.com/eu/fr/products/vat-solutions.html
41. Avalara：Cross-Border / 行业税与多税种说明 — https://www.avalara.com/us/en/products/integrations/apttus.html
42. Thomson Reuters：ONESOURCE Indirect Tax Determination 产品页（215 国家/74,000 税局/174,000 分类） — https://tax.thomsonreuters.com/en/products/onesource-determination
43. Thomson Reuters：Indirect Tax Determination 中文页 — https://www.thomsonreuters.cn/zh/products-services/tax-accounting/indirect-tax/indirect-tax-determination.html
44. Thomson Reuters：ONESOURCE Indirect Tax 手册（专利确定引擎） — https://www.thomsonreuters.in/content/dam/ewp-m/documents/india/en/pdf/brochures/onesource-indirect-tax-brochure.pdf
45. Thomson Reuters：About ONESOURCE Determination — http://thomsonreuters.com/en-us/help/onesource-indirect-tax/determination/get-started/about-onesource-determination
46. Sovos Taxapedia：What Does Sovos Do?（四大产品组） — https://sovos.com/taxapedia/about/
47. Sovos Taxapedia：VAT Compliance Across Multiple Countries（185+ 国家、71 国申报、SAF-T） — https://sovos.com/taxapedia/solutions/vat-determination/
48. Sovos Taxapedia：How to Handle Tax Across Procure-to-Pay（Coupa/Jaggaer/Zycus 等采购集成） — https://sovos.com/taxapedia/business-processes/procure-to-pay-p2p/
49. 用友：BIP 助力现代服务行业税务管理数智化转型（发票管理/计税申报/一键申报） — https://yonyou.com/news/2425
50. 用友云税务服务：发票+申报产品介绍 — https://fapiao.yonyoucloud.com/invoice-station.html
51. 用友 BIP：云南英茂糖业税务管控案例（一键申报、乐企直连电子税务局） — https://www.yonyou.com/subject/yonbip/news/4266
52. 用友 BIP 税务管理建设目标（涉税数据管理/数电票/全税种计税/数据分析） — https://mk.yybip.com/articleDetail.html?id=b4d27359-ce1a-4034-8d74-c67c617ea2bc
53. 金蝶：AI 星空税务云产品页 — https://www.kingdee.com/products/galaxy_taxation.html
54. 金蝶：云·星瀚税务云（一键报税、风险管控） — https://www.kingdee.com.hk/products/cosmic/taxcloud/
55. 金蝶：AI 星瀚财务云（一站式乐企服务、税务管理核心应用） — https://www.kingdee.com/products/cosmic_finance.html
56. 金蝶：AI 星瀚 V8.0 税务云新特性（多维计税、智能风控、非税收入） — https://www.kingdee.com/resources/articles/1450169941532602241
57. 百望云：企业如何应对税务风险（税务风险管理平台四部分） — https://www.baiwang.com/official_website/news_145.html
58. 百望云：票财税一体化解决方案实践（华为云 PDF） — https://support.huaweicloud.com/bwcit-saasapp/%E7%99%BE%E6%9C%9B%E4%BA%91%E7%A5%A8%E8%B4%A2%E7%A8%8E%E4%B8%80%E4%BD%93%E5%8C%96%E8%A7%A3%E5%86%B3%E6%96%B9%E6%A1%88%E5%AE%9E%E8%B7%B5.pdf
59. 百望云：智能税务合规解决方案 — https://web.baiwang.com/solution/risk-manage.html
