# JAGGAER / GEP SMART / Zycus 供应商生命周期管理竞品研究报告

> 研究对象：三家专业采购套件（JAGGAER、GEP SMART、Zycus）的供应商主数据、准入/资格、分级/首选、绩效、风险与停用能力，用于补齐项目已有的 SAP Ariba 与 Oracle Fusion 研究。
> 资料基准：厂商官方产品页、发布说明（Release Highlights）、公开配置文档、实施手册/客户使用指南、客户案例、术语表与分析师公开摘要。
> 说明：本文只陈述可公开核验的事实；厂商未公开的字段级模型不做推测。无法核实的表述标 `[未验证]`，公开检索不到的内容标 `[资料缺口]`。关键结论以 `[S#]` 标注来源，编号见第 12 节。访问日期统一为 2026-12-03。

---

## 1. 摘要

1. 三家都不是"一张供应商表 + 一个 status 字段"，而是**单一供应商主档 + 可配置流程实例 + 资格/风险/绩效的结论层**三件套；与 Ariba（流程项目）、Fusion（注册单+主档+Site+资格）殊途同归。
2. **JAGGAER** 的差异化在 segmentation（关系性质：preferred/alternate/phase-out/unapproved）、供应商门户与 13M+ 供应商网络、以及"证照到期/表单返回自动触发评估状态与流程步骤"的自动化[S6][S11][S4]。
3. **GEP SMART** 的差异化在 "One Trusted Supplier Record"、按 spend/risk/category/region 的 Smart Approval Routing、银行变更双重审批，以及 GEP Qi 的 Agent 编排（Onboarding / Certificate Extraction / Performance Monitor）[S14][S21][S23]。
4. **Zycus** 的差异化在 Tier A/B/C 分级对应的复核节奏（A 持续、B 季度、C 年度）、iRisk + Merlin Risk Radar 风险卡与高风险 PO 阻断、SCAR 闭环，以及 SIM 的 Merlin Intake 自助注册与 AI 资格评分[S29][S31][S35]。
5. 三家共性：资格/首选状态**都带范围（组织/品类/区域）与时效**，需复核/再认证；**合规与风险状态可阻断 RFQ/PO/新委托**；**银行账户变更是高风险操作，需独立验证/双重审批**。
6. 对本项目：三层 `party → party_relation(role='vendor') → vendor_account` 足以承载三家实践；`supplier_qualification` / `supplier_preferred` 必须做成**带 scope、validity、source、block_reason 的投影**，而非布尔字段。

---

## 2. 三家定位与模块

| 厂商 | 产品定位 | 供应商相关模块/组件 | 公开能力要点 |
|---|---|---|---|
| **JAGGAER** | 端到端采购套件（Sourcing、Supplier Management、Spend、Contracts、eProcurement），强调 direct/indirect 与供应商网络[S1][S13] | Supplier Management & Performance；Supplier Intelligence；Supplier Network；Strategic Sourcing[S1][S2][S4][S13] | Onboarding & Qualification、Relationship & Performance、Risk Management、Automatic Development Plans、Supplier Segmentation[S1][S2][S11] |
| **GEP SMART** | 云原生 S2P 套件（2025 Gartner MQ S2P Leader）[S24][S25] | Supplier Management（SIM）、Supplier Performance、Supplier Relationship、Supplier Intelligence & Risk、Third-Party Risk[S14][S15][S16][S17][S18][S19] | One Trusted Supplier Record、Supplier 360 视图、Smart Approval Routing、GEP Qi Agents[S14][S21][S23] |
| **Zycus** | S2P 套件（2026 Gartner MQ S2P Leader；Forrester Wave SVM Leader）[S40] | Supplier Management（SIM + SPM + SRM）、Supplier Risk（iRisk/MRR）、Supplier Network（ZSN）[S29][S30][S31][S32] | Merlin Intake 自助注册、AI 资格评分、KPI/权重/SCAR、MCI 行业基准、风险卡与 PO 阻断[S29][S31][S35] |

> 术语澄清：Zycus 公开站点使用 **iSupplier / Supplier Information Management (SIM) / ZSN**，未检索到名为 "Supplier InfoCenter" 的独立产品页，本文按 `[资料缺口]` 处理该名称。GEP 官方使用 "One Trusted Supplier Record / Supplier Intelligence at a Glance"，"Supplier 360" 属第三方评测常用说法，本文标注 `[未验证]`。

---

## 3. 对象与数据模型

### 3.1 供应商主档

| 厂商 | 主档概念 | 公开粒度/结构 |
|---|---|---|
| JAGGAER | Supplier record + Supplier 360 | 组织信息、联系人、地址、证书/文档、银行（含验证）、品类与分级；Supplier 360 汇总 sourcing events、contracts、trx activity 到单一实时界面[S6] |
| GEP SMART | One Trusted Supplier Record（Vendor Master） | buyer 与 supplier 共维的单一记录，覆盖 risk、financials、certifications、documents；支持无限扩展 forms/字段；跨 sourcing/contracts/purchasing 去重同步[S14][S15] |
| Zycus | Supplier master（SIM） | 多 facility 联系人、税号/银行、认证、审计日志；GenAI 数据完整性与异常自动纠错；360° 供应商视图[S30][S33] |

### 3.2 层级与母子公司

| 厂商 | 层级能力 | 来源 |
|---|---|---|
| JAGGAER | Multi-Tier & Ownership Visibility：可查看上游/母公司实体与多级供应关系[S3] | [S3] |
| GEP SMART | 明确支持 hierarchical relationship mapping（corporate structure、subsidiary、ultimate parent ownership）[S14] | [S14] |
| Zycus | 公开资料仅提及多 facility，未见母子公司层级建模说明 → `[资料缺口]` | [S30] |

### 3.3 分类与分级

| 厂商 | 分类/分级模型 | 来源 |
|---|---|---|
| JAGGAER | **Segment（关系性质）**：preferred、alternate、phase-out、unapproved 等，可定义在 Organisation 与 Category 层级，可按 segment 自动 hide/block 于 sourcing；另有 status flag（preferred/potential/approved/blocked）[S11][S9] | [S11][S9][S1] |
| GEP SMART | Status flags：preferred、qualified、blacklisted；risk-based segmentation；可按品类/区域/风险分层[S18][S21]；Kraljic 类维度未在官方页明示 → `[未验证]` | [S18][S21] |
| Zycus | 排名 tier：strategic、preferred、approved、transactional；ASL（Approved Supplier List）；Kraljic（strategic/leverage/bottleneck/non-critical）；Tier A/B/C 复核节奏[S36][S37][S35] | [S35][S36][S37] |

> JAGGAER 白皮书进一步把供应商分为 **Strategic Suppliers、Approved Suppliers、Basic Suppliers（tail spend）**，强调价值与风险比 spend volume 更重要，并以 Approved Supplier Lists 作为准入依据[S12]。

### 3.4 联系人与银行

| 维度 | JAGGAER | GEP SMART | Zycus |
|---|---|---|---|
| 联系人 | 供应商门户用户与角色（Supplier Manager、Approver）[S8] | 注册表 Contact Information 章节，多联系人[S20] | 多 facility 联系人管理[S30] |
| 银行验证 | 与第三方合作做银行账户验证/欺诈检测[S4]；Trustpair 嵌入注册/审核，银行信息可自动 approve/hold[S5]；Bank and VAT Mismatch 检查[S7] | 银行账户变更必须独立验证 + dual approval[S21] | 自动验证税号与银行、KYC[S29][S30] |

> 共性结论：**银行账户独立于普通档案字段**，变更走独立校验与审批链；这直接支撑本项目把银行放在 `vendor_account` 而非 `party` 的设计。

---

## 4. 生命周期流程

### 4.1 阶段对照

| 阶段 | JAGGAER | GEP SMART | Zycus |
|---|---|---|---|
| 请求/发现 | Supplier Request Form；Supplier Discovery（网络匹配）[S8][S4] | Identification（干系人识需）→ Supplier Discovery Agent[S22][S23] | Supplier Identification & Intake[S34]；Discovery & Pre-Qualification[S35] |
| 注册 | 自助门户注册 + Basic/Full 注册剖面（Base 可配 2 个）[S8] | Primary Registration Form（PRF），含 12 类字段章节[S20] | Merlin Intake 表单/文档/审批[S29][S30] |
| 资格/准入 | Onboarding & Qualification 评估；Supplier Evaluation Agent 建议准入决策[S1][S7] | Supplier Onboarding Agent 引导 setup/validation；Certificate Extraction Agent[S14][S23] | AI scoring 资格/拒绝；预资格与合规检查[S29][S30] |
| 分级 | Segment + status flag[S11][S9] | Status flag + risk-based segmentation[S18] | tier/ASL + Tier A/B/C 节奏[S35][S36] |
| 绩效 | Configurable Scorecards（质量/交付/合规/ESG）+ Development Plans[S3] | 自定义 scorecard，定量+定性，来自 supplier master[S16] | iPerform KPI/权重 + SCAR + MCI 基准[S29] |
| 风险 | Moody's/Sphera/EcoVadis；阈值告警、纠正动作[S2] | 财务/ESG/网络/合规；Risk Anomaly Agent[S19][S23] | iRisk + MRR；内外部评分；高风险 PO 阻断[S31] |
| 停用/淘汰 | Segment=phase-out/unapproved；blocked 阻断 RFQ[S9][S11]；正式 offboarding 工作流 `[资料缺口]` | Offboarding 列为 8 阶段之一（合同终止、数据转移/销毁、exit interview）[S22]；具体系统流程 `[资料缺口]` | Offboarding & Transition 阶段[S35]；被替换机制[S36] |

### 4.2 流程主线特征

1. **注册前置请求**：JAGGAER 有独立 Supplier Request Form 与单步审批，注册后走三步审批[S8]；GEP 由干系人识需触发 PRF[S22]；Zycus 以 Intake 表单与审批起步[S34]。三家共同点是"先有需求/请求，再落主档"，避免无审批建档。
2. **资格与注册分离**：三家均在注册后进入独立资格/评估环节，资格结论决定能否参与寻源或成为 approved/preferred[S1][S34][S21]。
3. **状态不是单字段**：JAGGAER 用 segment（关系性质）与 status flag（preferred/approved/blocked）两套语义[S11][S9]；GEP 用 preferred/qualified/blacklisted flag[S18]；Zycus 用 tier + ASL[S36]。
4. **停用≠删除**：GEP offboarding 明确包含合同义务、数据转移/销毁、exit interview[S22]，说明退出是有流程、有留痕的。
5. **生命周期阶段的公开表述**：Zycus 以 "8 Unique Phases of Supplier Lifecycle Management" 描述从资格/入驻到绩效、风险、退出的全程[S38]；GEP 以 8 阶段（Identification → Offboarding）描述[S22]，两者与 JAGGAER 的 onboarding/qualification/performance/risk/segmentation 组合基本对应。
6. **状态门禁的客户实证**：PETRONAS 的 GEP 部署中，供应商档案须为 **Approved** 才能收 PO/Service Confirmation，而参与 RFx 可在 approval 前[S27]；其客户配置文档出现 **Inactive、Suspended** 等状态[S26]——印证"交易门禁"与"状态机"在实施层是分开的。

---

## 5. 资格与准入

### 5.1 问卷与采集

| 厂商 | 问卷/表单机制 | 来源 |
|---|---|---|
| JAGGAER | Configurable Registration Profiles（Basic/Full）、Registration Questions、50 个 Direct Supplier Management 通用注册问题；可按 commodity 定制问卷[S8][S9] | [S8][S9] |
| GEP SMART | PRF 12 类字段章节（Basic/Identification/Supplier Source/Certifications/Diversity/Location/Contact/Business/Transaction Type/Marketing/Payment Terms/Documents）；无限扩展 forms[S20][S15] | [S20][S15] |
| Zycus | Merlin Intake 表单/文档/审批；预资格与合规检查；GenAI 数据完整性[S29][S30] | [S29][S30] |

### 5.2 评分与决策

- **JAGGAER**：Supplier Evaluation Agent 按资格要求评估供应商并**建议** onboarding 决策（人审仍在环）[S7]；自动化评估可基于 supplier profile answers/custom fields 的 include/exclude 规则自动创建或跳过，**触发即记录、可审计**[S5]。
- **GEP**：Supplier Onboarding Agent 引导 setup 与 validation、Certificate Extraction Agent 结构化证书；Smart Approval Routing 按 spend 阈值、risk tier、category、region、变更性质决定审批链，**低风险注册验证后可 auto-approve**[S14][S21][S23]。
- **Zycus**：AI scoring 给出资格/拒绝建议[S29]；风险分层决定控制深度、监控频率与审批阈值[S34]。

### 5.3 有效期与再认证

| 厂商 | 到期/再认证机制 | 来源 |
|---|---|---|
| JAGGAER | 证照到期或表单返回时**自动触发 assessment statuses / workflow steps**；certificate update reminders[S6][S8] | [S6][S8] |
| GEP SMART | 证书结构化记录，**90/60/30 天提醒**；证书失效可标记供应商、告警、**限制新 PO** 或触发复核[S21] | [S21] |
| Zycus | 再评估问题更少（复用历史）；Tier A 持续监控 / B 季度复核 / C 年度验证[S31][S35] | [S31][S35] |

> 共性结论：**资格/证照是有时效的结论**，到期触发提醒 → 状态变更 → 可能的交易阻断，形成"有效期驱动生命周期"的闭环。这是三家最一致的设计。客户实证：Merck 在关键证书缺失时可阻止供应商的新委托，直至补齐[S10]。

### 5.4 准入的合规筛查

- JAGGAER 配置含 **OFAC Check** 与 Duplicate Check，字段变更可触发 accept/decline 复核[S8]。
- GEP 注册含实时验证/enrichment 与重复检测[S21]。
- Zycus 自动验证税号、银行并做 KYC/合规检查[S29]。

> 三家都把"制裁名单/重复/税号/银行"作为准入门槛，而非事后校验；对本项目意味着 **qualification 结论需能记录 block_reason（如 OFAC 命中、重复实体、证照缺失）**。

---

## 6. 首选/战略供应商与淘汰机制

### 6.1 首选/战略的表达方式

| 厂商 | 首选/战略如何建模 | 是否带范围/时效 | 来源 |
|---|---|---|---|
| JAGGAER | Segment 值（preferred/alternate/phase-out）可定义在 **Organisation 与 Category** 层级；status flag 另有 preferred | 是（org × category） | [S11][S9] |
| GEP SMART | Supplier status flag = preferred；风险/品类/区域分层 | 部分（status flag 本身不带范围，需结合 category/region 维度） | [S18][S21] |
| Zycus | 排名：strategic / preferred / approved / transactional；ASL；preferred **非永久**，持续绩效监控，表现不佳进改进计划或被替换 | 是（ASL + 持续复核） | [S36] |

> 关键观察：JAGGAER 的 segment 与 Zycus 的 ASL 都明确**首选/战略是"关系性质 + 范围"**，会直接影响 sourcing 可见性（JAGGAER 可按 segment hide/block 于 sourcing[S11]；Zycus 首选在 sourcing events 与采购量上优先[S36]）。GEP 更依赖 status flag + 维度组合[S18]。

### 6.2 淘汰/降级机制

| 机制 | JAGGAER | GEP SMART | Zycus |
|---|---|---|---|
| 降级/淘汰表达 | Segment 改为 phase-out/unapproved；status 置 blocked，**blocked 供应商被阻止收 RFQ**[S9][S11] | blacklisted flag；risk-based 控制[S18] | 表现不佳进入改进计划或被替换[S36] |
| 触发方式 | 绩效下降可自动触发 development/corrective plan[S1]；到期/表单返回自动触发状态变更[S6] | 证书失效/风险异常可限制新 PO 或触发复核[S21][S19] | 高风险 PO 自动阻断；SCAR 闭环[S31] |
| 独立 offboarding 流程 | `[资料缺口]`（仅见 phase-out/blocked/development，无公开 offboarding 工作流） | 列为生命周期阶段（合同终止、数据转移/销毁、exit interview），但系统流程细节 `[资料缺口]`[S22] | 列为阶段（Offboarding & Transition），细节 `[资料缺口]`[S35] |

> 结论：三家都**不把"淘汰"简化为删除或改状态**，而是通过 phase-out/blocked/blacklisted + 纠正计划表达；但"完整 offboarding 工作流"（含合同终止、数据处置）公开资料均不完整，属共同资料缺口。

---

## 7. 绩效与风险管理

### 7.1 绩效评分模型

| 维度 | JAGGAER | GEP SMART | Zycus |
|---|---|---|---|
| 评分载体 | Configurable Scorecards & Dashboards[S3] | 自定义 scorecard，定量+定性 + 意见反馈[S16] | iPerform：KPI 分组、权重、实时数据[S29][S39] |
| KPI 维度 | quality、delivery、compliance、ESG[S3] | 来自 supplier master data 的 scores/KPIs[S16] | 交付/质量等 KPI + 合同 SLA；MCI 行业基准[S29][S39] |
| 改进闭环 | 绩效下降自动触发 development/corrective plan[S1]；Supplier Development Plans[S3] | action plans、分配 stakeholders、衡量结果[S17] | SCAR（供应商纠正措施请求）[S29][S31] |
| 案例佐证 | ElringKlinger：每月评估，总分 <70% 自动开 ticket，供应商 4 周内交 action plan[S41] | — | — |

### 7.2 风险数据源与监控

| 厂商 | 外部数据源 | 风险维度 | 处置/阻断 | 来源 |
|---|---|---|---|---|
| JAGGAER | Moody's、Sphera、EcoVadis；12+ integrated partners[S2] | 财务稳定性、地理/地缘政治、ESG、合规、网络安全 | 阈值触发告警与纠正动作[S2] | [S2][S3] |
| GEP SMART | EcoVadis、ProcessUnity、OneTrust、Exiger、XDI、CyberVadis、GRMS 等[S23][S28] | 财务、ESG、网络、合规、法律 | 实时监控、告警、纠正动作；Risk Anomaly Agent（SOC2 偏差）[S19][S23] | [S19][S23][S28] |
| Zycus | BVD、EcoVadis、D&B；新闻/社交媒体/财务报告[S31] | 财务、ESG、法律、合规 | 风险卡/仪表盘/实时告警；**高风险 PO 自动阻断**；SCAR[S31] | [S31] |

### 7.3 问题闭环

- **JAGGAER**：风险阈值 → 告警 → 纠正动作；绩效下降 → 自动 development plan[S1][S2]。
- **GEP**：Risk Anomaly / Policy Response Agent → 纠正动作；issue/action plan 与 stakeholder 分配[S17][S23]。
- **Zycus**：SCAR + 再评估（问题更少）+ 高风险 PO 阻断[S31]。

> 共性：**风险与绩效不是报表，而是"信号 → 告警 → 纠正措施 → 阻断/放行"的处置闭环**；三家都能把结论转化为交易层动作（blocked/PO block/限制新 PO）。

---

## 8. 治理（审批、权限、审计、门户）

| 治理维度 | JAGGAER | GEP SMART | Zycus |
|---|---|---|---|
| 审批路由 | Supplier Request 单步 + Registration 三步；按 supplier type、country、registration data 路由审批[S8][S7] | Smart Approval Routing（spend 阈值/risk tier/category/region/变更性质）；低风险可 auto-approve[S21] | 按 supplier type 与 risk level 路由到 procurement/finance/legal/compliance/risk[S34] |
| 角色/权限 | Supplier Manager (Viewer/Administrator)、Approver[S8] | role-based access controls（FAQ 明示）[S14] | TMS 角色同步；审计日志[S30] |
| 审计留痕 | 自动评估触发即记录、可审计；Trustpair 银行判定可审计[S5] | 审计历史[S21] | 审计日志[S30] |
| 门户 | Supplier Portal + 13M+ Supplier Network；无门户供应商可通过安全邮件链接确认 PO/ASN/发票[S4][S6] | Supplier Portal（GEP Qi）[S14][S23] | ZSN（多语言、MS Teams 集成）[S29][S32] |
| 供应商自维护 | 门户自助注册/更新[S8] | 门户自助更新、证书管理[S21] | 自助注册 + 持续数据维护/再验证[S34] |

> 治理共性：**审批链由风险/金额/品类/区域/变更性质动态决定**，而非固定串签；且**低风险可自动通过、高风险强制人工与双重审批**（尤其银行变更）。这是本项目审批引擎设计最值得借鉴的一点。

---

## 9. 与 SAP Ariba / Oracle Fusion 的对照

> Ariba 列依据项目已有报告 `research-supplier-lifecycle-ariba-2026-12-03.md`（下称 Ariba 研究）；Fusion 列依据 `research-supplier-lifecycle-fusion-2026-12-03.md`（下称 Fusion 研究）。两家的事实与引用编号以该两份报告为准，本文不复述其来源。

| # | 维度 | JAGGAER | GEP SMART | Zycus | SAP Ariba | Oracle Fusion |
|---|---|---|---|---|---|---|
| 1 | 主档粒度 | Supplier record + Supplier 360 汇总[S6] | One Trusted Supplier Record，买卖双方共维[S14] | Supplier master（SIM），多 facility[S30] | 供应商档案 + 流程项目双层（Ariba 研究 §3.2） | 全局供应商 + 地址 + Site + 联系人（Fusion 研究 §4） |
| 2 | 交易关系/范围 | 关系性质按 Organisation × Category[S11] | status flag + category/region 维度[S18] | tier/ASL + 持续复核[S36] | 网络账号 ANID + 租户私有流程；以首选引导支出（Ariba 研究 §5.2、§6.5） | Prospective / Spend Authorized + Site 交易控制（Fusion 研究 §3.2） |
| 3 | 层级/母子公司 | Multi-Tier & Ownership Visibility[S3] | hierarchical mapping（parent/subsidiary）[S14] | `[资料缺口]` | 公开资料未涉及母子公司层级建模（Ariba 研究 §4、§9 无对应对象） | 全局供应商 + Site（多 BU 关系），未见母子公司层级（Fusion 研究 §4） |
| 4 | 分类分级 | Segment：preferred/alternate/phase-out/unapproved + blocked[S11][S9] | preferred/qualified/blacklisted + risk segmentation[S18] | strategic/preferred/approved/transactional + Kraljic + Tier A/B/C[S36][S37][S35] | 资格矩阵 + Diversity 等标签（Ariba 研究 §4、§9） | 资格领域 + 业务分类（Diversity 等）（Fusion 研究 §4、§6） |
| 5 | 注册入口/门户 | 自助门户 + 13M+ 网络 + 邮件链接兜底[S4][S6][S8] | Supplier Portal（GEP Qi）[S14][S23] | ZSN（多语言、Teams）[S29][S32] | Business Network 跨租户账号（Ariba 研究 §5.2） | Supplier Portal，含一次性访问码（Fusion 研究 §5.1、§8） |
| 6 | 资格模型 | 问卷/评估 + Supplier Evaluation Agent + 自动触发规则[S1][S5][S7] | PRF + Onboarding Agent + Smart Approval[S14][S20][S21] | AI scoring + 预资格 + 风险分层[S29][S30][S34] | 模板化资格问卷 + 资格矩阵 + 有效期/再认证（Ariba 研究 §6.1–6.2） | 问题库→资格领域→评分模型→淘汰项→结论+有效期，Finalize 不可变（Fusion 研究 §6.2） |
| 7 | 首选/战略 | Segment=preferred，带 org/category 范围[S11] | preferred status flag[S18] | 排名 + ASL，非永久、持续复核[S36] | 独立 Preferred Supplier 认定流程与角色（Ariba 研究 §6.3） | 无独立首选对象，以资格/绩效表达（Ariba 研究 §10 对照） |
| 8 | 淘汰/停用 | phase-out/unapproved/blocked；无公开 offboarding 工作流[S9][S11] | blacklisted + Offboarding 阶段（细节缺）[S18][S22] | 改进计划/被替换 + Offboarding 阶段[S35][S36] | 独立 Disqualification 流程，独立状态与审批（Ariba 研究 §6.4） | Inactive/合并；Purchasing Hold 临时阻断（Fusion 研究 §3.1、§7.3） |
| 9 | 绩效评分 | Scorecards（质量/交付/合规/ESG）+ Development Plans[S3] | 自定义 scorecard，定量+定性[S16] | iPerform KPI/权重 + SCAR + MCI 基准[S29][S39] | SPM 评分卡 + KPI 库 + 调研/交易数据 + 阈值告警（Ariba 研究 §7） | Assessments 评分卡 + 加权总分 + Supplier Portal 应答（Fusion 研究 §7.1–7.2） |
| 10 | 风险数据源/阻断 | Moody's/Sphera/EcoVadis，阈值告警[S2] | EcoVadis/OneTrust/Exiger 等 + Anomaly Agent[S19][S23] | BVD/EcoVadis/D&B + **高风险 PO 阻断**[S31] | 600,000+ 数据源、200+ 事件、风险敞口 API（Ariba 研究 §8） | 风险属性 + 结构化评估 + Purchasing Hold + Agentic 工作台（Fusion 研究 §7.3） |
| 11 | 审批路由 | 按 supplier type/country/registration data[S7][S8] | spend 阈值/risk tier/category/region/变更性质，低风险 auto-approve[S21] | 按 supplier type + risk level 路由多部门[S34] | 模板定义审批组（Legal/Finance 等）（Ariba 研究 §5.4） | Approval Management Service 路由（Fusion 研究 §5.3） |
| 12 | 银行验证 | Trustpair 嵌入 + Bank/VAT Mismatch[S5][S7] | 独立验证 + dual approval[S21] | 税号/银行自动验证 + KYC[S29][S30] | 银行账户属档案，注册审批人不可编辑（Ariba 研究 §4） | 银行账户按供应商/地址/站点维护，审批人不可编辑（Fusion 研究 §4、§5.3） |
| 13 | AI/Agent | JAI、Supplier Assistant、Evaluation Agent[S7] | GEP Qi：Onboarding/Certificate/Performance/Discovery Agents[S23] | Merlin Agentic AI + Autonomous Onboarding Agent[S29][S30] | Joule + Supplier 360 AI 摘要（Ariba 研究 §9） | Supplier Qualification Workspace（Agentic，2026-08）（Fusion 研究 §7.3） |
| 14 | 定位/背书 | 采购套件 + 供应商网络[S1][S4] | 2025 Gartner MQ S2P Leader[S24][S25] | 2026 Gartner MQ S2P Leader、Forrester SVM Leader[S40] | 采购网络平台（Ariba 研究 §1） | ERP 延伸，主数据锚定 S/4 类模型（Fusion 研究 §1） |

### 9.1 五家横向结论

| 结论 | 说明 |
|---|---|
| 对象骨架高度趋同 | 五家均为"主档 + 关系/范围 + 资格结论 + 绩效/风险事件 + 独立退出"，差异在流程载体（项目模板 vs 状态机 vs Agent） |
| 资格必带范围与时效 | Ariba（矩阵）、Fusion（领域×BU，不重叠）、JAGGAER（org×category）、Zycus（tier 节奏）均显式；GEP 更多依赖维度组合 |
| 首选多为"关系性质"而非布尔 | Ariba 独立认定流程；JAGGAER segment；Zycus ASL；GEP status flag 最接近布尔（较弱） |
| 风控能落到交易层 | Zycus PO 阻断、GEP 限制新 PO、JAGGAER blocked 不收 RFQ、Fusion Purchasing Hold、Ariba 引导支出/资格过滤寻源 |
| 银行是独立高风险对象 | 五家一致把银行与普通档案分离，变更需独立验证/审批 |

---

## 10. 对本项目对象模型的启示（P0/P1/P2）

> 本项目现有骨架：`party`（法律实体）→ `party_relation(role='vendor')`（供应关系）→ `vendor_account`（交易账户/银行）；单一 `supplier_lifecycle_process` + `process_type`；结论投影 `supplier_qualification` / `supplier_preferred`。以下为基于五家公开事实的分析，非厂商结论。

### 10.1 P0（不做会直接导致模型返工）

| # | 建议 | 依据 |
|---|---|---|
| P0-1 | **保持三层职责分离**：`party` 只存法律实体共用事实（法定名称、税号、注册地、母子公司归属）；`party_relation` 存"组织/品类/区域"范围的供应关系与商务条件；`vendor_account` 存银行、付款条件、账期。**银行绝不放在 `party`** | 五家银行均独立维护与审批[S21][S5][S29]；JAGGAER segment 定义在 org×category[S11]；GEP hierarchy[S14]；Fusion 银行三级维护（Fusion 研究 §4） |
| P0-2 | **单一 `supplier_lifecycle_process` + `process_type` 承载全生命周期**，`process_type` 至少覆盖：`onboarding` / `qualification` / `requalification` / `risk_assessment` / `performance_review` / `development_plan` / `bank_change` / `suspension` / `offboarding`；实例带 `template_version`、`status`、`trigger_reason`、审计 | 三家均为"流程实例 + 结论"结构[S34][S22][S5]；Ariba 淘汰是独立流程（Ariba 研究 §6.4） |
| P0-3 | **`supplier_qualification` 必须是带范围与时效的投影**：`scope_type`（org/category/region）、`scope_id`、`valid_from`、`valid_to`、`score`、`decision`、`source_process_id`、`block_reason`；到期自动失效并触发 `requalification` | JAGGAER 到期自动触发状态/流程[S6]；GEP 90/60/30 提醒 + 限制新 PO[S21]；Zycus 再评估[S31]；Fusion 有效期不可重叠（Fusion 研究 §6.2） |
| P0-4 | **`supplier_preferred` 做成"关系性质 + 范围 + 复核期"的投影**：`scope`、`source`（认定流程/segment 变更）、`effective_from/to`、`review_date`；**禁止用布尔 `is_preferred`** | JAGGAER segment 按 org/category[S11]；Zycus preferred 非永久、持续复核[S36]；Ariba 独立认定流程（Ariba 研究 §6.3）；GEP 单纯 status flag 是最弱实现[S18] |
| P0-5 | **资格/风险结论落到交易门禁**：sourcing 邀请、PO/委托创建前校验 `supplier_qualification` 与风险状态；blocked / 高风险 / 证照失效 → 硬阻断或 hold | Zycus 高风险 PO 阻断[S31]；GEP 限制新 PO[S21]；JAGGAER blocked 不收 RFQ[S9]；Fusion Purchasing Hold（Fusion 研究 §7.3） |
| P0-6 | **银行变更独立流程** `process_type='bank_change'`：独立验证 + dual approval，不随普通档案变更自动生效 | GEP dual approval[S21]；JAGGAER Trustpair 自动 approve/hold[S5]；Zycus KYC/银行验证[S29] |

### 10.2 P1（决定可用性与合规深度）

| # | 建议 | 依据 |
|---|---|---|
| P1-1 | `party` 增加层级关系（parent/subsidiary/ultimate parent），或至少在 `party_relation` 预留层级字段 | GEP hierarchical mapping[S14]；JAGGAER ownership visibility[S3] |
| P1-2 | 问卷/评估的**条件触发规则**（include/exclude），命中才创建评估、未命中记录跳过原因，全程可审计 | JAGGAER 25.3 自动评估触发[S5] |
| P1-3 | 证照有效期自动化：90/60/30 提醒 → 到期状态变更 → 交易限制/复核任务 | GEP[S21]；JAGGAER certificate reminders[S8]；ElringKlinger 月度评估 + 4 周 action plan[S41] |
| P1-4 | 绩效 scorecard：KPI 库 + 权重 + 数据源（调研/交易/手工）+ 阈值 → corrective action（`development_plan` / SCAR），结论只进投影不写回主档 | JAGGAER Scorecards[S3]；GEP scorecard[S16]；Zycus iPerform + SCAR[S29][S31] |
| P1-5 | 门户身份与角色：供应商侧用户/角色（Supplier Manager、Approver）、自维护字段白名单、变更走 `change_request` | JAGGAER 角色[S8]；GEP 门户自助[S21]；Zycus 自助注册[S34]；Fusion 门户变更（Fusion 研究 §8） |
| P1-6 | 审批路由规则引擎：按风险等级、金额阈值、品类、区域、变更类型动态路由；低风险可 auto-approve，高风险强制人工 | GEP Smart Approval Routing[S21]；JAGGAER 按 type/country 路由[S7]；Zycus 多部门路由[S34] |

### 10.3 P2（增强与生态）

| # | 建议 | 依据 |
|---|---|---|
| P2-1 | 供应商发现/网络来源 + 去重合并（发现 → 请求 → 主档） | JAGGAER 13M+ Network[S4]；GEP Discovery Agent[S23]；Zycus matching[S32] |
| P2-2 | 外部评分/行业基准接入（EcoVadis、Moody's、D&B、BVD、MCI 基准） | JAGGAER[S2]；GEP[S23]；Zycus[S31][S29] |
| P2-3 | 完整 offboarding：合同终止、义务清算、数据转移/销毁、exit interview，统一走 `process_type='offboarding'` | GEP 8 阶段[S22]；Zycus 阶段[S35] |
| P2-4 | Agent 编排（Onboarding/Certificate/Performance/Anomaly），统一以 `process_type` + 工具调用落地，保留 human-in-the-loop 与审计 | GEP Qi[S23]；JAGGAER JAI[S7]；Zycus Merlin Agentic AI[S29] |
| P2-5 | 无门户供应商的邮件兜底（PO/ASN/发票确认） | JAGGAER 26.1[S6] |

### 10.4 一句话结论

三家专业套件印证：**本项目"三层实体 + 单一流程对象 + 两张结论投影"的骨架方向正确**；真正需要补强的是投影的**范围、时效、来源与阻断原因**四个维度，以及把结论**接到交易门禁与审批路由**上——这恰是三家相对 Ariba/Fusion 更强调"能阻断、能自动触发"的部分。

---

## 11. 资料缺口

| # | 缺口 | 说明 |
|---|---|---|
| G1 | 字段级数据字典 | 三家均未公开供应商主档、资格、绩效、风险的物理表/字段级模型；本文只能基于产品页、配置文档与实施手册描述结构 |
| G2 | Zycus "Supplier InfoCenter" | 公开站点使用 iSupplier / SIM / ZSN，未见名为 Supplier InfoCenter 的产品页 → `[资料缺口]` |
| G3 | Zycus 母子公司层级 | 公开资料仅提及多 facility，未见母子公司/ultimate parent 建模说明 → `[资料缺口]` |
| G4 | GEP "Supplier 360" | 官方术语为 One Trusted Supplier Record / Supplier Intelligence at a Glance，"Supplier 360" 属第三方用法 → `[未验证]` |
| G5 | GEP 淘汰/黑名单系统流程 | 有 blacklisted flag 与 Offboarding 阶段叙述，但系统级审批/数据处置流程细节未公开 → `[资料缺口]` |
| G6 | JAGGAER offboarding 工作流 | 公开资料仅有 phase-out/unapproved/blocked 与 development plan，未见正式 offboarding 工作流文档 → `[资料缺口]` |
| G7 | 评分算法与权重细节 | 三家均未公开资格评分权重、淘汰项（knockout）规则细节，不能与 Fusion 的评分模型/淘汰项等同 |
| G8 | 交易门禁强度 | Zycus 明确 PO 阻断、GEP 限制新 PO；JAGGAER 仅见 blocked 不收 RFQ；硬门禁是否覆盖全部单据需以客户配置为准 |
| G9 | 客户案例的代表性 | MANN+HUMMEL、Merck、ElringKlinger、PETRONAS 均为客户配置结果，不代表厂商默认行为 |
| G10 | 量化基准 | 未获取可公开验证的实施周期、成本、采用率数据，本文不提供此类数字 |
| G11 | 分析师报告正文 | 仅引用厂商公开新闻稿/奖项页（Gartner MQ、Forrester Wave），未获取报告全文 |

---

## 12. Sources

> 访问日期均为 2026-12-03。

| 编号 | 标题 | URL |
|---|---|---|
| S1 | JAGGAER — Supplier Management | https://www.jaggaer.com/solutions/supplier-management |
| S2 | JAGGAER — Supplier Intelligence | https://www.jaggaer.com/solutions/supplier-intelligence |
| S3 | JAGGAER — Supplier Management and Performance Product Brief (PDF) | https://www.jaggaer.com/wp-content/uploads/Supplier-Management-and-Performance-Product-Brief.pdf |
| S4 | JAGGAER — Supplier Network | https://www.jaggaer.com/solutions/supplier-network |
| S5 | JAGGAER — 25.3 Release Highlights | https://www.jaggaer.com/releases/25-3-release-highlights |
| S6 | JAGGAER — 26.1 Release Highlights | https://www.jaggaer.com/releases/jaggaer-26-1-release-highlights |
| S7 | JAGGAER — 26.3 Release Highlights | https://www.jaggaer.com/releases/26-3-release-highlights |
| S8 | JAGGAER — Base Services Configuration Details | https://www.jaggaer.com/configuration-details-base |
| S9 | JAGGAER — MANN+HUMMEL Success Story | https://www.jaggaer.com/success-stories/award-decision-question-category-strategy |
| S10 | JAGGAER — Merck Success Story | https://www.jaggaer.com/success-stories/merck |
| S11 | JAGGAER — G-Cloud 13 Service Definition (2022, PDF) | https://assets.applytosupply.digitalmarketplace.service.gov.uk/g-cloud-13/documents/92417/522821436092946-service-definition-document-2022-05-16-1351.pdf |
| S12 | JAGGAER — Holistic Supplier Management Whitepaper (PDF) | https://assets.sig.org/s3fs-public/200115_JAGGAER_HolisticSupplierManagement.pdf |
| S13 | JAGGAER — Strategic Sourcing | https://www.jaggaer.com/lp/strategic_sourcing |
| S14 | GEP — SMART Supplier Management | https://www.gep.com/software/gep-smart/procurement-software/supplier-management |
| S15 | GEP — Supplier Information Management | https://www.gep.com/software/gep-smart/procurement-software/supplier-management/supplier-information-management |
| S16 | GEP — Supplier Performance Management | https://www.gep.com/software/gep-smart/procurement-software/supplier-management/supplier-performance-management |
| S17 | GEP — Supplier Relationship Management | https://www.gep.com/software/gep-smart/procurement-software/supplier-management/supplier-relationship-management |
| S18 | GEP — Supplier Intelligence and Risk Management | https://www.gep.com/software/gep-smart/procurement-software/supplier-management/supplier-base-intelligence |
| S19 | GEP — Third-Party Risk Management | https://www.gep.com/software/gep-smart/third-party-risk-management-solution |
| S20 | GEP — Supplier On-Boarding User Manual (PDF) | https://static-smart.gep.com/cumuluscontent/Manual/PartnerManual_2.pdf |
| S21 | GEP — Supplier Registration & Updates Functionality Guide | https://www.gep.com/info-guide/supplier-registration-updates-functionality-guide |
| S22 | GEP — Mastering the Vendor Management Lifecycle (Blog) | https://www.gep.com/blog/strategy/mastering-vendor-management-lifecycle-strategic-guide |
| S23 | GEP — Quantum Intelligence (GEP Qi Agents) | https://www.gep.com/software/gep-quantum-intelligence |
| S24 | GEP — 2025 Gartner MQ for Source-to-Pay Suites (Newsroom) | https://www.gep.com/newsroom/gep-placed-in-the-leaders-quadrant-in-gartner-2025-magic-quadrant-for-source-to-pay-suites |
| S25 | GEP — Company / About | https://www.gep.com/company |
| S26 | PETRONAS — GEP Supplier User Guide (PDF) | https://www.petronas.com/sites/default/files/uploads/content/2024/Supplier%20User%20Guide.pdf |
| S27 | PETRONAS — SMART by GEP FAQs (PDF) | https://www.petronas.com/themes/custom/petronas/pdf/SMART-by-GEP-FAQs.pdf |
| S28 | GEP — GEP & GRMS Partnership (Newsroom) | https://www.gep.com/newsroom/gep-grms-strategic-partnership-to-enhance-risk-management-capabilities-of-smart-by-gep |
| S29 | Zycus — Supplier Management | https://www.zycus.com/solution/supplier-management |
| S30 | Zycus — Supplier Information Management Software | https://www.zycus.com/solution/supplier-information-management-software |
| S31 | Zycus — Supplier Risk Management (iRisk / Merlin Risk Radar) | https://www.zycus.com/solution/supplier-risk-management |
| S32 | Zycus — Supplier Network (ZSN) | https://www.zycus.com/solution/supplier-network |
| S33 | Zycus — Supplier Management Datasheet | https://www.zycus.com/solution/supplier-management-datasheet |
| S34 | Zycus — Glossary: What is Supplier Onboarding | https://www.zycus.com/glossary/what-is-supplier-onboarding |
| S35 | Zycus — Glossary: What is Supplier Management | https://www.zycus.com/glossary/what-is-supplier-management |
| S36 | Zycus — Glossary: What is a Preferred Supplier | https://www.zycus.com/glossary/what-is-preferred-supplier |
| S37 | Zycus — Glossary: Supplier Segmentation | https://www.zycus.com/glossary/supplier-segmentation |
| S38 | Zycus — 8 Unique Phases of Supplier Lifecycle Management (Blog) | https://www.zycus.com/blog/supplier-management/8-unique-phases-of-supplier-lifecycle-management |
| S39 | Zycus — Strategic Sourcing Suite | https://www.zycus.com/solution/strategic-sourcing-suite |
| S40 | Zycus — Awards and Recognition | https://www.zycus.com/company/awards-and-recognition |
| S41 | ElringKlinger — Supplier Evaluation Process, CU-SQM_023 (PDF) | https://elringklinger.de/fileadmin/user_upload/CI_CU-SQM_023_Supplier_Evaluation_Homepage.pdf |