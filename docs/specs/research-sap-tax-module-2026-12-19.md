# SAP 税务模块研究（S/4HANA 核心税 + Global Tax Management）

> 研究日期：2026-12-19
> 研究对象：SAP S/4HANA 核心税务能力（FI/CO + SD + MM）与 SAP Global Tax and Trade Management 组合（Document and Reporting Compliance、Tax Compliance、历史 Tax Service 等），并附与 Oracle Fusion Tax 的对比。
> 资料基础：SAP 官方产品页、SAP 公开演示/培训 PDF、SAP Help/架构中心及公开合作伙伴资料；部分核心配置机制参考 SAP Press 目录与第三方实施资料，已在来源中标注性质。

---

## 0. 结论先行

1. **SAP 的税务能力不是一个单模块，而是三层组合**：① **S/4HANA 核心交易税**（FI/CO 税码与税程序、SD 定价条件技术、MM 采购税码、过账与税科目）；② **Global Tax Management 组合**（SAP Document and Reporting Compliance、SAP Tax Compliance、历史 SAP Localization Hub Tax Service 等）；③ **外部税务引擎与本地化生态**（Vertex、Avalara、Thomson Reuters ONESOURCE、Sovos 等）[cite:1][cite:4][cite:9][cite:10]。
2. **核心计算是“税码 + 税计算程序/条件类型 + 科目确定”**：FI 侧通过 Tax Code、Tax Calculation Procedure、条件类型与账户键/税务科目完成计算和过账；SD 侧通过定价条件技术（定价过程、条件类型、访问序列、条件记录、客户/物料税分类）确定税码与税额；MM 采购通过税码/税分类传递到发票校验与 FI 过账 [cite:14][cite:15][cite:10][cite:13]。
3. **税码（Tax Code）是核心配置对象**：封装税类型（进项/销项）、税率、税务科目/清算规则以及与辖区/国家相关的确定逻辑；SAP S/4HANA Cloud 还引入 **Time-Dependent Tax（TDT）**，允许一个税码随时间维护不同税率，减少频繁新建税码 [cite:4][cite:14][cite:15]。
4. **美国/加拿大等复杂销售税依赖 Tax Jurisdiction Code 或外部引擎**：SAP 内置 `TAXUSJ` 等基于辖区的税程序；更常见的全球间接税实践是改用外部程序 `0TXUSX`（美国）/ `0TXCAJ`（加拿大），通过 RFC/TAX 接口（如 `TAXDOC00`、External System `A`）调用外部税务云（Vertex/Avalara/ONESOURCE/Sovos 等）[cite:10][cite:12][cite:13][cite:9][cite:11]。
5. **预扣税（Extended Withholding Tax）是 SAP 的强项**：通过 **WHT Type（预扣类型：发票/付款时点、计算基数、税率表、账户等）+ WHT Code（税率/科目/减免等）+ Official WHT Key/Recipient Type**，在供应商/客户主数据与公司代码层分配，支持自动计算、过账、代扣代缴与多国本地化申报（1099/1042-S、26Q/27Q/27EQ、PND、DAS2、281.50、37A 等）[cite:5][cite:16][cite:17][cite:4]。
6. **SAP Document and Reporting Compliance（DRC）是全球电子发票/实时报送/法定报表的支柱**：整合原 SAP Document Compliance 与 SAP Advanced Compliance Reporting（ACR）；覆盖电子单据交换/清关/对账、合规日历、任务清单与审批、自动提交、审计追踪、场景与报表可扩展；支持 Peppol/本地标准，DRC Cloud Edition 为 SAP BTP 上的托管服务 [cite:2][cite:3][cite:6][cite:18]。
7. **SAP Tax Compliance 是独立于“算税”的合规检查与整改层**：企业级检查库，近实时扫描税务相关交易与过账数据，识别不合规数据并触发/记录更正（尽量在当期申报期内完成），提供集中整改平台与工作流，面向 VAT、关税等合规风险 [cite:1][cite:4]。
8. **ACR/DRC 的法定报表框架能力强**：统一法定报表框架、Fiori 仪表盘、XML/XBRL/TXT/PDF/JSON 多格式、基于 CDS 的实时报表、嵌入式分析、人工调整、更正运行、政府校验/电子提交、审计追踪与格式版本管理、灵活报告层级、报表活动/税务项目/税务应付过账等；不同版本的 GA 状态需核实 [cite:2][cite:5]。
9. **SAP 云端税务计算服务（历史 SAP Localization Hub, Tax Service）**：曾作为 SAP Cloud Platform 上的微服务提供间接税/预扣税确定与计算、多国预置内容、递延税/可抵扣性与多币种时效税率；公开资料多为 2016–2017 年，当前是否独立售卖需向 SAP 核实，实际项目更常见的是第三方税务引擎 [cite:7][cite:8][cite:9][cite:10]。
10. **与 Oracle Fusion Tax 的核心差异**：SAP 强在 ERP 核心深度集成、Extended WHT 成熟度、全球本地化/DRC 电子发票与法定申报、Tax Compliance 检查整改和庞大的外部税务引擎生态；Oracle Fusion Tax 强在统一税务引擎抽象（Regime→Tax→Jurisdiction→Status→Rate + 规则/条件集 + 多主体配置订阅/覆盖 + Tax Simulator 可解释轨迹）。SAP 核心配置更偏“税码/税程序/定价条件技术”，跨国家统一规则编排与模拟诊断不如 Oracle 集中，但合规/电子发票/申报产品化更强 [cite:1][cite:4][cite:14][cite:10][cite:23][cite:24][cite:25]。
11. **主要局限与风险**：核心税配置分散在 FI/SD/MM；复杂全球间接税内容与规则高度依赖本地化包或外购引擎；DRC、Tax Compliance 等为额外产品/许可；不同版本/国家/部署模式（Public Cloud / Private Cloud / On-Premise）能力差异大，公开资料存在版本时效性，需按实际版本核实。

---

## 1. 概念边界：SAP 税务不是单一模块

| 层次 | 组成 | 作用 | 参考 |
|---|---|---|---|
| **核心交易税（S/4HANA）** | FI/CO Tax on Sales/Purchases、SD 定价条件技术、MM 采购税码、税务科目/过账、Extended WHT | 在订单、采购、发票、付款、总账过账中计算并记录交易税/预扣税 | [cite:14][cite:15][cite:10] |
| **Global Tax Management 组合** | SAP Document and Reporting Compliance（DRC）、SAP Tax Compliance、历史 SAP Localization Hub Tax Service、本地化包 | 电子发票/实时报送/法定报表、合规检查与整改、部分云端税计算与全球内容 | [cite:1][cite:2][cite:4][cite:7] |
| **外部税务引擎生态** | Vertex、Avalara、Thomson Reuters ONESOURCE、Sovos 等 | 全球间接税内容、复杂确定/计算、申报合规集成 | [cite:9][cite:10][cite:11][cite:12][cite:13] |
| **相邻能力** | 全球贸易管理（GTS、海关/出口管制等）、所得税/税会差异、运营转移定价、BEPS 2.0 报表等 | 与税务相邻但并非交易税引擎本身；SAP 在税务与贸易管理页面统一呈现 | [cite:1] |

> 关键理解：**SAP 的交易税核心内嵌在 ERP 单据流**，不是像 Oracle Fusion Tax 那样的独立“统一税务配置中心”；SAP 将“计算引擎/内容”“法定报表/电子发票”“合规检查/整改”拆成不同产品或能力组合，再通过本地化与伙伴生态补齐全球覆盖。

---

## 2. 能力地图总览

| 能力域 | 核心能力 | 关键对象/机制 | 参考 |
|---|---|---|---|
| 税码与税程序 | 税码、税计算程序、条件类型、税率/科目 | Tax Code、Tax Calculation Procedure、Condition Type、Account Key | [cite:14][cite:15] |
| 销售税确定 | 定价条件技术确定税码/税额 | Pricing Procedure、Condition Type、Access Sequence、Condition Records、Customer/Material Tax Classification | [cite:14][cite:10] |
| 采购与发票 | 采购税码/税分类、发票校验、FI 过账 | PO/Invoice Tax Code、Tax Account、Tax Posting | [cite:14][cite:15] |
| 税收辖区 | 美国/加拿大等辖区税码与结构 | Tax Jurisdiction Code（TJC）、Structure for TJC | [cite:13][cite:12] |
| 时间相关税 | 同一税码按时间维护多税率 | Time-Dependent Tax（TDT） | [cite:4] |
| 预扣税 | 扩展预扣税类型/代码、发票或付款时点、报表 | WHT Type、WHT Code、Official WHT Key、Recipient Type、WHT Certificates | [cite:16][cite:17][cite:5] |
| 外部税引擎 | RFC/云集成外部计算与内容 | External Tax System、TAXDOC00、0TXUSX/0TXCAJ、UTXD/UTXE 等 | [cite:12][cite:10][cite:11] |
| 电子发票/法定报表 | 全球 e-document、实时/周期申报、合规日历 | DRC、Peppol/本地标准、Submission、Correction、Audit Trail | [cite:2][cite:3][cite:6] |
| 法定报表框架 | 多格式法定报表设计/调整/提交/跟踪 | ACR/DRC、CDS Real-Time Reporting、Reporting Activities | [cite:5][cite:2] |
| 合规检查与整改 | 近实时扫描交易/过账、发现错误、触发更正 | SAP Tax Compliance Repository、Checks、Remediation Workflow | [cite:1][cite:4] |
| 云端税计算（历史） | 多国间接税/预扣税计算微服务 | SAP Localization Hub, Tax Service | [cite:7][cite:8] |

---

## 3. S/4HANA 核心交易税机制

### 3.1 核心配置对象

| 对象 | 作用 | 关键点 |
|---|---|---|
| **Tax Code（税码）** | 交易税的核心配置标识（如进项税码、销项税码、零税率/免税码等） | 关联税类型、税率、税务科目/清算与相关确定规则；在 FI 凭证、MM 采购/发票、SD 开票等中使用 [cite:14][cite:15] |
| **Tax Calculation Procedure（税计算程序）** | 定义税额如何计算、条件类型按什么顺序处理 | 按国家分配计算程序；包含条件类型、步骤、账户/科目确定等；SAP 交付国家程序并允许复制/扩展 [cite:15][cite:12][cite:14] |
| **Condition Type（条件类型）** | 税程序/定价过程中的计算步骤或条件 | 可用于基础税额、税基、特殊税、预扣税等；SD 中与定价条件类型共用条件技术 [cite:15][cite:14][cite:10] |
| **Tax Accounts / Account Keys（税务科目/账户键）** | 把税码计算出的税额过账到正确 G/L 科目 | 例如销项税、进项税、预扣税负债等；通过过账码/账户键/税科目确定关联 G/L [cite:15][cite:14] |
| **Customer / Material Tax Classification（税分类）** | 客户/物料主数据上的税务分类 | SD 税务确定的关键输入：客户税分类 + 物料税分类 + 国家等通过条件记录/访问序列确定税码 [cite:14][cite:10] |
| **Pricing Procedure / Access Sequence / Condition Records** | SD 定价与税确定的规则框架 | 定价过程包含税条件类型；访问序列按客户/物料/国家等维度查找条件记录；外部税引擎常改用 UTXJ/UTXD/UTXE 等条件类型 [cite:14][cite:10] |
| **Tax Jurisdiction Code（TJC）** | 按税收辖区细分税率/税码（美国州/县/市等场景） | 支持可配置结构（如 state-county-city-postal 分段）；`TAXUSJ` 等税程序使用 TJC；外部引擎模式改 `0TXUSX` [cite:13][cite:12] |
| **Time-Dependent Tax（TDT）** | 一个税码随时间维护多税率 | 降低税率变更频繁新建税码的运维成本；S/4HANA Cloud 采用该能力 [cite:4] |
| **Withholding Tax Type / Code** | 预扣税计算/过账配置 | Type 控制时点/基数/规则，Code 控制税率/科目等；详见第 4 节 [cite:16][cite:17] |

### 3.2 销售（SD）税确定：定价条件技术

SAP SD 的税不是像 Oracle Fusion Tax 那样由独立“税规则引擎”逐步推导，而是嵌入 **定价条件技术** [cite:14][cite:10]：

1. 客户主数据维护 **Customer Tax Classification**，物料主数据维护 **Material Tax Classification**；
2. 定价过程（Pricing Procedure）包含税条件类型（标准如 `MWST`，美国外部引擎场景常用 `UTXJ`/`UTXD`/`UTXE` 等）；
3. 条件类型通过 **Access Sequence** 与条件表，按国家、客户税分类、物料税分类等维度找到 **Condition Record**，从而得到税码/税率；
4. 开票时税额进入定价结果并过账到税务科目；外部税引擎场景下，条件类型可能标记为统计/必需，税额由外部引擎计算后回写/校验 [cite:10][cite:11]。

**含义**：SD 税确定本质是“定价条件 + 税码/税条件记录”，灵活但配置链路长；多国家/多税制统一治理依赖项目规范与外部引擎。

### 3.3 采购（MM）与 FI 过账

- 采购订单/发票校验使用税码与税分类；税额在发票校验时计算并进入 FI 凭证，按税码/账户键过账到进项税或相关税务科目 [cite:14][cite:15]。
- FI 凭证中可维护/派生税码（如 `FTXP` 维护税码，`OB40` 维护税务科目，`OBQ3` 定义税计算程序等，具体事务码随版本/本地化略有差异）[cite:15][cite:14]。
- 预扣税在供应商/客户发票过账或付款时计算并生成预扣负债/冲销科目，详见第 4 节 [cite:16][cite:17]。

### 3.4 外部税务引擎接入方式

SAP 同时支持“内置税计算”和“外部税务引擎计算”两种模式 [cite:4][cite:10][cite:12]：

| 机制 | 说明 | 参考 |
|---|---|---|
| **External Tax Calculation 激活** | SPRO：Financial Accounting → Financial Global Settings → Tax on Sales/Purchases → Basic Settings → External Tax Calculation → Activate External Tax Calculation；配置 External System（如 `A`）、Tax Interface Version（如 `TAXDOC00`）、RFC Destination | [cite:12] |
| **国家计算程序替换** | 美国：ECC `TAXUSX` → S/4HANA `0TXUSX`；加拿大：`TAXCAJ` → `0TXCAJ`；也可从 SAP 内置 `TAXUSJ` 切换为 `0TXUSX` | [cite:12][cite:13] |
| **定价过程适配** | 美国 `0TXUSX` 配合定价过程 500/501 计算例程；ONESOURCE 指南建议用 `UTXD`/`UTXE` 等条件类型替换 `UTXJ` 并配置 FI/SD/MM | [cite:10] |
| **TJC 结构** | `Specify structure for TJC` 配置 Tax Jurisdiction Code 分段（如 2-2-5-4 等，按项目/国家设定） | [cite:13] |
| **接口/云集成** | 通过 RFC/SOAP/云服务与外部税引擎（Vertex、Avalara、ONESOURCE、Sovos）通信；ONESOURCE 指南说明通过 SOAP 调用外部确定服务，覆盖 VAT、美国销售使用税及其他国家税 | [cite:11][cite:12][cite:9] |

**典型生态能力** [cite:9][cite:11][cite:20][cite:21][cite:22]：

- **Vertex**：面向 SAP S/4HANA（Private Cloud/On-Premise）的全球税确定，覆盖销售税、卖方/买方使用税、GST、VAT、巴西税制及改革等；强调全球内容、辖区精度、行级责任、多系统/多法人/多区域 [cite:9]。
- **Thomson Reuters ONESOURCE**：为 SAP S/4HANA/ERP 提供美国/加拿大 Determination，SAP S/4HANA Cloud Public Edition 提供 US Determination；另有 Tax Provision 方案；间接税 Integration 支持全球 VAT/美国销售使用税/其他国家税 [cite:10][cite:11][cite:20]。
- **Avalara**：通过 BTP 集成 SAP S/4HANA Cloud Private Edition，强调 clean core 与减少 ERP 自定义 [cite:22]。
- **Sovos**：提供 SAP Connector 外部税确定配置指南，覆盖 External System/TAXDOC00/RFC 与计算程序替换 [cite:12]。

---

## 4. 预扣税（Extended Withholding Tax）能力

SAP 的预扣税体系成熟且高度本地化，分为经典预扣税与扩展预扣税（Extended WHT）两条线；扩展预扣税广泛用于多国代扣所得税/预提税/增值税预扣场景 [cite:16][cite:5][cite:17]。

### 4.1 核心配置对象

| 对象 | 作用 | 说明 |
|---|---|---|
| **Withholding Tax Type（预扣类型）** | 决定“怎么扣、什么时候扣、按什么基数扣” | 区分发票过账时预扣 vs 付款时预扣；定义计算基数、税率表/累进规则、账户确定、日期/汇率规则等；可分配到公司代码 [cite:16][cite:17] |
| **Withholding Tax Code（预扣代码）** | 决定具体税率、金额/比例、减免与过账科目 | 一个类型下可多个代码；可对应标准税率、减免税率、免税/不扣税等；与供应商/客户主数据关联使用 [cite:16][cite:17] |
| **Official WHT Key / Section Code（官方预扣键/申报段）** | 对应税局申报字段/申报表分类 | 如美国 1099 的 box/section、墨西哥官方 key、各国税局申报代码；用于申报取数与汇总 [cite:17][cite:5] |
| **Recipient Type（收款人类型）** | 按收款方类型（个人/公司/居民/非居民等）区分预扣规则 | 一部分国家（如墨西哥）在扩展 WHT 中按 recipient type 区分个人/法人等 [cite:17] |
| **Vendor/Customer Master WHT Data** | 在业务伙伴主数据维护预扣类型/代码/减免等 | 交易时默认带出，可手工调整（受权限/配置控制）；供应商/客户可多组类型-代码并存 [cite:16][cite:17] |
| **Company Code Assignment & WHT Accounts** | 按公司代码激活 WHT 类型并确定负债/冲销科目 | 把预扣税额记入“代扣代缴税负债”和相应成本/应付冲销科目 [cite:16][cite:17] |

### 4.2 计算时点与过账

- **Invoice Posting（发票过账时预扣）**：在供应商/客户发票过账时按发票金额/基数计算预扣，生成预扣行/科目并减少实际应付或增加应收 [cite:16][cite:17]。
- **Payment Posting（付款时预扣）**：在付款清账时按付款金额计算预扣；部分国家（如墨西哥）规定服务/租金等在付款时预扣，使用 payment posting 的 WHT 类型并以净额/特定基数计算 [cite:17][cite:16]。
- **自动计算与过账**：扩展 WHT 在发票或付款自动生成预扣金额与负债科目；可配合 WHT 证书、减免/不扣税证明、累计/阈值等本地化规则 [cite:16][cite:17]。
- **申报与对账**：支持预扣税申报/明细/凭证报表与对账；多国本地化直接提供法定申报输出或接入 DRC/ACR [cite:5][cite:2]。

### 4.3 多国本地化示例（来自 SAP 2019 ACR 报表清单快照）

SAP 公开的 ACR 报表清单显示大量预扣税本地化输出（具体清单随版本变化）[cite:5]：

- **美国**：1099-MISC、1099-G、1099-INT、1099-K、1042-S 等；
- **印度**：Withholding Tax Quarterly Declaration 26Q、27Q、27EQ；
- **泰国**：PND2、PND3、PND53、PND54、PND2A、PND3A、50BIS 等；
- **法国**：DAS2；**比利时**：281.50；**英国**：CIS 300；**墨西哥**：37A；**日本**：Blue/White Returns 等；
- **西班牙**：Model 190；**葡萄牙**：Modulo 30；**沙特**：Form 06 等。

> 这些是 2019 年 ACR 资料中的快照，用于说明 SAP 的本地化覆盖广度，不代表当前版本完整清单；实际以最新版本与 DRC 支持矩阵为准。

---

## 5. 全球税务管理组合：DRC、ACR 与 Tax Compliance

### 5.1 SAP Document and Reporting Compliance（DRC）

DRC 是 SAP 面向**电子发票、实时/周期法定报告、政府/伙伴电子交换**的统一合规平台 [cite:2][cite:3][cite:6]：

- **前身与整合**：据 KPMG 等实施方资料，DRC 整合了原来的 **SAP Document Compliance**（电子单据交换/清关）与 **SAP Advanced Compliance Reporting / ACR**（法定报告）[cite:18]；
- **电子单据（e-documents）**：自动传输与数字清关，支持 **Peppol** 网络或各国本地标准/平台；支持发票、贷项、自助账单、电子订单等场景（2024 SAP 资料显示覆盖新加坡 InvoiceNow/PINT、澳新 Peppol PINT、SAP 作为 Access Point Provider 等）[cite:2][cite:6]；
- **法定报告（statutory reporting）**：合规日历提醒/跟踪全球义务；任务清单（checklist）覆盖调整、审批、提交等；自动提交并保留完整审计轨迹；集中仪表盘处理更正与跟进 [cite:2]；
- **可扩展平台**：预置流程/实时场景复用、可复制/自定义合规报表、统一用户体验覆盖标准/自定义/伙伴场景 [cite:2]；
- **部署形态**：DRC 有 On-Premise/Private Cloud/Public Cloud 版本；**DRC Cloud Edition** 是运行在 SAP BTP 上的托管云服务，集中管理合规流程，支持 Peppol/本地主管机构、AS4 连接、SAP Connectivity Service、SAP Application Interface Framework（AIF）监控错误；也可用 **SAP Integration Suite** 集成流或手工上传作为替代 [cite:3][cite:19]；
- **本地化规模**：SAP 宣称超过 1,000 个本地化版本；2021 年资料称 S/4HANA Cloud 预置 43 个国家/地区、25 种语言、64 个版本（数据随时间变化，仅作量级参考）[cite:2][cite:4]。

### 5.2 ACR/DRC 法定报表框架能力

SAP 2019 ACR 资料及当前 DRC 页面展示的能力包括 [cite:5][cite:2]：

| 能力 | 说明 |
|---|---|
| 统一法定报表框架 | 用一套框架承载不同国家/税种/报告类型，避免单点报表工具 |
| 多格式输出 | XML、XBRL（基础能力）、TXT、PDF 表单、JSON、CSV 等 |
| 实时/周期报告 | 基于 CDS 视图的实时报告与定期法定报告；无需数据复制/对账 |
| 数据预览与嵌入式分析 | 报表运行前预览/分析数据，支持审计线索 |
| 人工调整与更正运行 | 支持对输出格式的 manual adjustment、更正运行/重跑 |
| 政府校验与电子提交 | 通过政府接口/平台提交，支持验证与双向交互（按国家/版本） |
| 审计追踪与版本管理 | 报表/输出格式/定义版本化、审计轨迹、归档/数据老化 |
| 报告活动与状态跟踪 | 报表活动、工作流/审批、到期提醒、报表状态与邮件通知 |
| 税务项目与税务应付过账 | 管理税务项目（tax items）、支持税务应付过账（tax payable postings）等 |
| 可扩展性 | Design Studio/Define Advanced Compliance Reports 扩展报表定义 |

> 注：上述能力来自 2019 ACR 资料（部分当时属于近期/规划/愿景项）与当前 DRC 产品页；具体某功能在某个版本/部署是否 GA，需要以实际版本 Release Notes 为准 [cite:5][cite:2]。

### 5.3 SAP Tax Compliance（税务合规检查与整改）

SAP Tax Compliance 不是“算税引擎”，而是**税务合规监控/检查/整改层** [cite:1][cite:4]：

- 提供企业级 **compliance checks repository**（检查规则/场景库）；
- 从多个来源采集税务相关交易与过账数据，进行高通量、近实时筛选（不是抽样检查）；
- 识别不合规/风险数据，自动触发并记录更正（尽量在当期申报期内），并支持整改工作流/任务编排；
- 官方页面强调 VAT、关税等合规检查、集中整改平台、审计与可追溯性 [cite:1][cite:4]。
- 与 DRC 的关系：DRC 负责“对外的电子单据/法定报告/提交”；Tax Compliance 负责“对内的交易/过账合规检查与整改”；两者可与 S/4HANA 核心税、外部税引擎配合使用 [cite:1][cite:4]。

### 5.4 历史 SAP Localization Hub, Tax Service（云端税计算服务）

SAP 曾推出 **SAP Localization Hub, Tax Service**（SAP Cloud Platform 上的税务微服务）[cite:7][cite:8]：

- 目标：统一确定并计算交易的间接税（VAT/GST 等）及预扣税，支持递延税、可抵扣性等财务指标、多币种与时效税率；
- 2016 资料称 VAT 计算覆盖 75+ 国家；2017 资料称预置 120 个国家内容；
- 作为云服务可被业务应用调用，是 SAP “Global Tax Management” 组合的一部分。

> 注意：这些公开资料为 2016–2017 年，产品形态与当前是否作为独立 SKU 售卖可能已变化；SAP 官方 2021 组合资料更强调 S/4HANA 内置税计算 + 外部税引擎，以及 DRC/ACR、Document Compliance、Tax Compliance [cite:4]。因此对当前项目，应优先核实最新产品目录与合同。

### 5.5 相邻能力：直接税/转移定价/贸易合规

SAP 官方“Tax and Trade Management”页面还列示了以下相邻能力（与交易税引擎不同，需按产品目录确认具体归属）[cite:1]：

- **所得税与税会差异计算**：自动化计算、可追溯调整；
- **运营转移定价**：自动化运营转移定价与情景模拟、税务影响分析；
- **BEPS 2.0 报告**：与会计数据可追溯的税务管理与报告；
- **全球贸易管理**：制裁名单/出口许可校验、自贸区/特殊海关程序自动化等（与税务合规并列，不属于交易税计算范围）。

---

## 6. SAP 与 Oracle Fusion Tax 对比

| 维度 | SAP（S/4HANA + Global Tax Management） | Oracle Fusion Tax（ERP/Financials） |
|---|---|---|
| 产品形态 | 核心税内嵌于 S/4HANA FI/SD/MM；另有 DRC、Tax Compliance、本地化与伙伴组合 [cite:1][cite:4][cite:14] | 统一税务引擎/数据中枢，单点配置交易税与预扣税，单一接口服务所有 Fusion 流程 [cite:30] |
| 配置核心 | Tax Code、Tax Calculation Procedure、条件类型、Tax Accounts、客户/物料税分类、定价条件技术 [cite:14][cite:15][cite:10] | Tax Regime → Tax → Jurisdiction → Status → Rate + 税规则/确定因子/条件集/公式 [cite:23][cite:24] |
| 税确定方式 | FI 税程序 + SD 定价条件技术 + 条件记录/访问序列；美国等可切换 TJC/外部引擎 [cite:14][cite:10][cite:13] | 9 步确定的规则引擎：候选税制→供应地→适用性→登记→状态→税率→税基→计算→回收，规则优先/默认兜底 [cite:23][cite:24] |
| 跨主体共享 | 以 Client/Company Code/国家程序/本地化为主；全球化多公司共享更多依赖模板、本地化与项目治理 [cite:14][cite:12] | 配置所有者（全局/法人/BU/父法人）+ 4 种订阅模式 + 覆盖 + 生效日期，原生多主体治理 [cite:24] |
| 外部税引擎 | 非常成熟：Vertex/Avalara/ONESOURCE/Sovos 等通过 RFC/云集成，支持全球内容/计算/申报 [cite:9][cite:10][cite:11][cite:12] | 也支持，但 Oracle 文档将其定位为伙伴内容/计算/报表三类集成；Fusion Tax 自身规则引擎较强 [cite:29] |
| 预扣税 | Extended WHT 成熟：类型/代码/时点/官方键/收款人类型/多国本地化报表覆盖广 [cite:16][cite:17][cite:5] | 交易税 + 预扣税统一框架；Payables WHT 选项/分类/证书/税局供应商/自动负税额行 + 国家本地化 [cite:27] |
| 电子发票/法定申报 | DRC + ACR + 本地化/Peppol/主管机关连接，产品化强；1000+ 本地化版本 [cite:2][cite:3][cite:5][cite:6] | 核心有税务报表/登记簿/锁期与更正；全球申报/电子发票多依赖本地化与伙伴（Vertex/ONESOURCE 等）[cite:29] |
| 合规检查/整改 | SAP Tax Compliance 独立产品：检查库、近实时扫描交易/过账、自动触发更正、整改工作流 [cite:1][cite:4] | 公开资料未见同等的独立合规检查/整改层（更多依赖配置校验、报表与伙伴） |
| 可解释性/模拟 | 核心税配置与排障依赖条件记录/税程序/外部引擎日志；未见类似 Fusion Tax Simulator 的统一模拟轨迹（需借助测试环境/外部工具）[cite:14][cite:10] | Tax Simulator 可展示税确定分解、规则命中/未命中/未求值、条件集、舍入规则，且不影响生产数据 [cite:25][cite:26] |
| 直接税/集团税 | 官方页面列示所得税/税会差异、运营转移定价、BEPS 2.0 等相邻能力 [cite:1] | 由独立产品 Oracle Fusion Cloud EPM Tax Reporting 承担（税计提、递延税、CbCR、Pillar Two）[cite:28] |

**综合判断**：

- **Oracle Fusion Tax 更偏“统一税规则平台”**：多主体配置治理、统一确定流水线、模拟器可解释性是其差异化优势；电子发票/申报更多依靠本地化/伙伴。
- **SAP 更偏“ERP 深度交易税 + 全球合规/电子发票/申报组合”**：核心税紧贴 FI/SD/MM 单据流，Extended WHT 与全球化申报积累深，DRC 在电子发票/法定报表/Peppol/实时报告上产品化程度高，并通过 Tax Compliance 补齐“检查—整改”闭环；但核心税配置分散、复杂规则需依赖本地化或外部引擎，跨国家统一抽象与模拟诊断不如 Oracle 集中。

---

## 7. SAP 的优势、局限与实施注意

### 7.1 优势

1. **与 ERP 业务单据深度耦合**：采购、销售、开票、付款、过账同一套税码/税程序/条件技术驱动，税务结果直接进入 FI 总账与子分类账 [cite:14][cite:15]。
2. **Extended WHT 成熟且本地化深**：类型/代码/时点/官方申报键/收款人类型等模型能覆盖多国复杂预扣规则 [cite:16][cite:17][cite:5]。
3. **全球电子发票/法定报表产品化强**：DRC/ACR 覆盖 Peppol/本地标准、电子单据清关/对账、合规日历、任务审批、自动提交、审计追踪、更正运行与可扩展报表 [cite:2][cite:3][cite:5][cite:6]。
4. **合规检查与整改闭环**：SAP Tax Compliance 提供企业级检查库、近实时扫描与整改工作流，适合大型集团税务风控 [cite:1][cite:4]。
5. **外部税务引擎生态最大**：Vertex、Avalara、ONESOURCE、Sovos 等长期集成 SAP，提供全球内容/确定/申报，适合复杂多国/US 销售使用税场景 [cite:9][cite:10][cite:11][cite:12][cite:22]。
6. **全球化网络与本地化积累**：1,000+ 本地化版本、长期全球化服务网络，多国法定要求响应快 [cite:2][cite:4]。

### 7.2 局限与实施风险

1. **核心税配置分散且技术性强**：FI 税程序、SD 定价条件技术、MM 采购税码、账户确定、国家本地化分散在不同配置域；跨模块一致性与回归测试成本高 [cite:14][cite:15][cite:10]。
2. **复杂全球税依赖外部引擎或本地化**：SAP 内置税程序适合标准 VAT/简单规则；美国销售使用税、多国复杂确定/内容更新通常需要 Vertex/Avalara/ONESOURCE 等，增加许可、集成与运维复杂度 [cite:9][cite:10][cite:12]。
3. **产品组合多、边界复杂**：DRC、Tax Compliance、ACR、本地化包、SAP Integration Suite/BTP、AIF 等组合需要明确许可与责任边界；不能假设“S/4HANA 自带全部申报/电子发票能力” [cite:1][cite:2][cite:3]。
4. **版本与部署差异**：S/4HANA Public Cloud / Private Cloud / On-Premise 的功能、本地化、DRC 版本差异明显；公开资料（尤其 2019/2021 演示）存在时效性，需按当前版本 Release Notes 核实 [cite:4][cite:5]。
5. **缺少统一模拟/可解释诊断体验**：核心税排障需查看条件记录、税程序、外部引擎日志/测试环境；不见类似 Oracle Tax Simulator 的统一“规则求值轨迹”能力 [cite:14][cite:10]。
6. **历史云端 Tax Service 定位不确定**：SAP Localization Hub, Tax Service 公开资料较旧，当前是否独立售卖/如何与 DRC/外部引擎组合需向 SAP 确认 [cite:7][cite:8]。
7. **税务检查/整改与算税分离**：SAP Tax Compliance 是额外产品，需与核心税/DRC/外部引擎协同；项目若只实施 S/4HANA 核心税，不能默认拥有同等合规检查能力 [cite:1][cite:4]。

---

## 8. 对自研/集成平台的启示

| SAP 概念/机制 | 可借鉴设计建议 |
|---|---|
| Tax Code + Tax Calculation Procedure + Condition Types | 保留“税码/税程序”作为交易可引用的稳定标识，同时把计算逻辑参数化/版本化；交易行保存税码与计算快照 |
| SD 定价条件技术（Access Sequence/Condition Records/Tax Classification） | 支持按客户/物料/国家/组织等维度配置条件记录与访问优先级；清晰区分“税确定”与“定价折算” |
| TJC/Tax Jurisdiction Code 与外部引擎切换 | 抽象“税确定提供方”接口：内置规则/外部引擎可切换；保留外部请求/响应、税行与审计快照 |
| Extended WHT（Type/Code/Official Key/Recipient Type/时点） | 预扣模型同时支持发票时点/付款时点、基数/减免、官方申报键/收款人类别、证书/例外；与应付/应收/总账自动过账联动 |
| DRC 合规日历/任务/审批/提交/审计追踪 | 报表/申报按“义务—期间—任务—审批—提交—回执—更正”状态机建模；支持多格式输出与版本化模板 |
| SAP Tax Compliance 检查库/整改工作流 | 建立独立“合规规则库 + 近实时扫描 + 问题单/整改任务 + 审计日志”，与算税引擎解耦、可独立扩展规则 |
| 多国本地化/伙伴生态 | 抽象本地化包/伙伴适配器；对税率/规则/报表模板建立来源、版本与生效日期；明确更新责任与 SLA |
| 全球化多法人治理 | 参考 SAP 公司代码/本地化差异的同时，可学习 Oracle 的配置所有权/订阅覆盖；在自研平台中避免每个主体重复配置 |

---

## 9. 资料缺口与后续待核实

1. 未获取并逐页阅读 SAP 当前版本（S/4HANA 最新版本）官方 Tax on Sales/Purchases、Extended WHT 的完整配置文档；核心税机制部分参考了 SAP Press 目录、SAP/第三方培训与伙伴配置指南；
2. 未核实 DRC、Tax Compliance、Tax Service、ACR 当前版本的许可（是否包含在 S/4HANA 订阅、是否需额外购买 BTP/DRC 许可）；
3. 未核实 DRC 当前逐国支持矩阵、Peppol/主管机关覆盖清单与 SAP Tax Compliance 检查库的更新频率；
4. 未深入研究 SAP 直接税（所得税/税会差异/转移定价/BEPS 2.0）具体产品归属与实现，仅依据官方 Tax and Trade Management 页面概述；
5. 未核实历史 SAP Localization Hub, Tax Service 是否仍作为独立产品售卖；
6. 未对比具体 API/RFC/BAPI/ODATA/事件（如外部税引擎 TAXDOC00、DRC 接口、AIF 监控）的实现细节；
7. 2019/2021 的 SAP 演示与伙伴资料存在时效性，具体功能与 GA 状态需以当前版本/SAP 支持矩阵为准。

---

## 10. 参考来源

1. [SAP — Global Tax and Trade Management（产品页）](http://global.sap.com/uk/products/financial-management/tax-and-trade-management.html)
2. [SAP — Document and Reporting Compliance（产品页）](https://www.sap.com/products/financial-management/document-reporting-compliance.html)
3. [SAP Architecture Center — Business-to-Government Integration Reference Architecture（页面标注已归档，仅供参考；含 DRC Cloud Edition/Peppol/AS4/AIF）](https://architecture.learning.sap.com/docs/ref-arch/b3c3ac)
4. [SAP — SAP Solutions for Global Tax Management: Holistic Portfolio for Indirect Tax（2021 公开演示 PDF）](https://assets.dm.ux.sap.com/webinars/sap-user-groups-k4u/pdfs/210313_sap_solutions_for_global_tax_management.pdf)
5. [SAP — SAP S/4HANA for Advanced Compliance Reporting（2019 公开演示 PDF）](https://assets.dm.ux.sap.com/pt-localization-innovation-summit/pdfs/sap_s4hana_for_advanced_compliance_reporting.pdf)
6. [SAP — PINT Enablement for Australia, New Zealand and Singapore with SAP Document and Reporting Compliance（2024 PDF）](https://assets.dm.ux.sap.com/sap-user-groups/pdfs/241204_enablement_with-sap_document_reporting_compliance.pdf)
7. [SAP — SAP Localization Hub Overview（2016 PDF，含 Tax Service 能力）](http://www.sapevents.edgesuite.net/desapusergroupsknowledgetransfer/2016/pdfs/160601_slh_overview.pdf)
8. [SAP — Digital Transformation in Indirect Tax: SAP Solutions for Global Tax Management（2017 PDF，含 Tax Service 120 国内容）](https://ausape.org/documentos/Archivo/1-Presentaciones/Sesiones_Tematicas/2017/Localizacion/2017-11-17_3Localization_Day_Spain_DigTransformationTax.pdf)
9. [Vertex — Tax Determination for SAP S/4HANA（2025 数据表 PDF）](https://www.vertexinc.com/_sanity-cdn/files/lxv47hos/production/4b068fed6ed13c104c0f99913c247dff8933e337.pdf/202508-data-sheet-sap-s4hana-1-1.pdf)
10. [Thomson Reuters — ONESOURCE US Tax Integration for SAP S/4HANA Cloud User Guide（PDF）](https://www.thomsonreuters.com/content/dam/helpandsupp/en-us/Topics/os-determination/files/integrations/sap-integration-s4hana-user-guide.pdf)
11. [Thomson Reuters — ONESOURCE Indirect Tax Integration for SAP User Guide（PDF）](https://www.thomsonreuters.com/content/dam/helpandsupp/en-us/Topics/os-indirect-tax-family/files/osit-integration-sap-user-guide-6-5-0-0.pdf)
12. [Sovos — Configure external tax determination in SAP（产品文档）](https://docs.sovos.com/en/tax-determination/sap-connector-for-tax-determination/configure/configure-external-tax-determination-in-sap)
13. [Avalara — Configure SAP tax procedures（产品文档）](https://knowledge.avalara.com/bundle/gxo2724439639058_gxo2724439639058/page/boi7781804707878.html)
14. [SAP Press — Tax with SAP S/4HANA（目录/章节结构）](https://www.sap-press.com/tax-with-sap-s4hana_5495/toc/4532)
15. [SAP S/4HANA FI Tax on Sale/Purchase 培训资料（第三方 vatupdate，2020 PDF）](https://www.vatupdate.com/wp-content/uploads/2020/12/2020-12-31-SAP.pdf)
16. [SAP Press — Maximizing SAP ERP Financials Accounts Payable（目录，含 1099/Extended Withholding Tax 章节）](https://www.sap-press.com/maximizing-sap-erp-financials-accounts-payable_1754/toc/179)
17. [SAP NFe — Mexico Localization（社区本地化指南，扩展预扣税示例）](https://www.sapnfe.com/mexico-localization)
18. [KPMG — SAP DRC: Compliance-Optimierung & Effiziente E-Rechnung（第三方概述，说明 DRC 整合原 Document Compliance 与 ACR）](https://kpmg.com/ch/de/themen/technologie/sap-s4hana-erp-potential/sap-drc-technologie.html)
19. [SAP Help Portal — SAP Document and Reporting Compliance, Cloud Edition 文档入口](https://help.sap.com/docs/cloud-edition?locale=en-US)
20. [Thomson Reuters — Thomson Reuters and SAP 合作页面](https://www.thomsonreuters.com/en/partners/sap)
21. [Vertex — TaxCalc for Global Tax Determination（集成页面，含 SAP 合作说明）](https://www.vertexinc.com/solutions/taxcalc-global-tax-determination)
22. [Avalara — Avalara and SAP（BTP 集成 S/4HANA Cloud Private Edition 说明）](https://www.avalara.com/us/en/products/integrations/sap/videos/video-avalara-and-sap-partner.html)
23. [Oracle Fusion Cloud Financials 25C — Tax Determination](http://docs.oracle.com/en/cloud/saas/financials/25c/fautx/tax-determination.html)
24. [Oracle Fusion Cloud Financials 24C — Tax Configuration Options](http://docs.oracle.com/en/cloud/saas/financials/24c/faitx/tax-configuration-options.html)
25. [Oracle Fusion Cloud Financials 25D — Tax Simulator](http://docs.oracle.com/en/cloud/saas/financials/25d/faitx/tax-simulator.html)
26. [Oracle Fusion Cloud Financials 26C — Tax Determination in Tax Simulator](http://docs.oracle.com/en/cloud/saas/financials/26c/fautx/tax-determination-in-tax-simulator.html)
27. [Oracle Fusion Cloud Financials 25D — Define Payables Setup for Withholding Tax](http://docs.oracle.com/en/cloud/saas/financials/25d/fappp/define-payables-setup-for-withholding-tax.html)
28. [Oracle Cloud EPM Tax Reporting 产品页](https://www.oracle.com/performance-management/tax-reporting/)
29. [Oracle Fusion Cloud Financials 26C — Overview of External Tax Partner Integrations](http://docs.oracle.com/en/cloud/saas/financials/26c/faitx/overview-of-external-tax-partner-integrations.html)
30. [Oracle Fusion Cloud Financials 25B — Overview of Define Tax Configuration](http://docs.oracle.com/en/cloud/saas/financials/25b/faitx/overview-of-define-tax-configuration.html)
