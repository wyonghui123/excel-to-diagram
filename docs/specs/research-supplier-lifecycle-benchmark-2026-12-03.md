# 供应商生命周期管理 — 跨产品横向对标合并

> 日期：2026-12-03　状态：对标分析稿（不新增外部事实）
> 输入：本目录 5 份研究文档；输出仅一份合并结论，供 `spec-supplier-lifecycle-object-model-2026-12-03.md` 修订使用。

---

## 1. 目的与方法

**目的**：把 9 家产品（SAP Ariba、Oracle Fusion、Coupa、Ivalua、SAP S/4HANA、Workday、JAGGAER、GEP SMART、Zycus）在供应商生命周期上的做法压成一张可比矩阵，提炼共性、识别分歧，并对现有 spec 给出可落地的修订建议。

**方法**：

1. 仅读取并综合下列 5 份文档，**不做任何新的网络检索，不补充文档外事实**。
2. 每条事实性结论标注上游章节，格式为「（Coupa 研究 §5）」；上游未覆盖或明确标为未验证的，写「[资料缺口]」。
3. “各方做法”只复述上游；“建议/理由”是本文分析，不冒充厂商事实。
4. 引用简写：本文中的「Ariba 研究」= 文档 1，「Fusion 研究」= 文档 2，「Coupa/Ivalua 研究」= 文档 3，「SAP/Workday 研究」= 文档 4，「JAGGAER/GEP/Zycus 研究」= 文档 5；具体章节见 §7。

| # | 文档 | 本文简称 | 覆盖产品 |
|---|---|---|---|
| 1 | `research-supplier-lifecycle-ariba-2026-12-03.md` | Ariba 研究 | SAP Ariba SLP / Supplier Risk / Business Network |
| 2 | `research-supplier-lifecycle-fusion-2026-12-03.md` | Fusion 研究 | Oracle Fusion Supplier Management / SQM / Portal |
| 3 | `research-supplier-lifecycle-coupa-ivalua-2026-12-03.md` | Coupa/Ivalua 研究 | Coupa SIM、Ivalua SIM/SPM/Risk |
| 4 | `research-supplier-lifecycle-sap-workday-2026-12-03.md` | SAP/Workday 研究 | S/4HANA BP/MDG、Workday Procurement + WSS |
| 5 | `research-supplier-lifecycle-jaggaer-gep-zycus-2026-12-03.md` | JAGGAER/GEP/Zycus 研究 | JAGGAER、GEP SMART、Zycus |

> 说明：第 3 份文档内同时研究 Coupa 与 Ivalua，故引用时以「Coupa 研究 §x」「Ivalua 研究 §x」区分；第 4、5 份同理。

---

## 2. 九家横向矩阵

> 为控制表宽，按产品拆为 A（Ariba/Fusion/Coupa/Ivalua/S/4HANA）与 B（Workday/JAGGAER/GEP/Zycus）两张表，维度一致、可逐行对照。Coupa、Ivalua 在 Coupa/Ivalua 研究中分节，故引用分别标注。

### 2.1 维度 1–4

| 维度 | SAP Ariba | Oracle Fusion | Coupa | Ivalua | SAP S/4HANA |
|---|---|---|---|---|---|
| **主档层级** | 供应商档案（组织+联系人+地址）+ 分类标签/分组；无强父子层级（Ariba 研究 §4） | 全局供应商 + Address + Site + 联系人；Site 承载业务单元关系（Fusion 研究 §4） | 扁平主档 + SIM Sites；集团关系仅 `Parent Company` 文本（Coupa 研究 §3.1） | Golden Record + 原生层级 + Extend（Ivalua 研究 §3.2） | BP（跨角色）+ LFA1/LFB1/LFM1 三层（SAP 研究 §3.1） |
| **注册与准入载体** | Supplier Request → Registration Project；Business Network 账号（Ariba 研究 §3.1、§5.2） | 注册单（外部自助/内部代注册）+ 一次性访问码 + 审批查重（Fusion 研究 §5.1–5.3） | CSP 自助/邀请 + SIM 审批 + CRA 风险门槛（Coupa 研究 §4、§5.1） | 品牌化门户自助/邀请 + 可配置审批（Ivalua 研究 §4） | BP/主数据扩展，非流程；注册资格在 Ariba SLP（SAP 研究 §4.1） |
| **资格对象与时效** | Qualification Project + 资格矩阵 + 有效期/再认证（Ariba 研究 §6.1–6.2） | 问题库→领域→评分模型→淘汰项→结论+有效期，Finalize 不可变（Fusion 研究 §6.1–6.2） | 无独立资格对象；SIM 审批 + CRA；有效期/再认证 [资料缺口]（Coupa 研究 §5.1） | 注册后追加资格问卷（InfoSec/国家/CSR）+ 证书到期刷新（Ivalua 研究 §5.2） | 无带有效期的资格结论；`supplier evaluation` 仅评估（SAP 研究 §5.1） |
| **首选认定方式** | 独立 Preferred Supplier 认定流程 + Preferred Supplier Manager 角色（Ariba 研究 §6.3） | 无独立认定对象，以资格/绩效表达（Ariba 研究 §10 对照） | 主档标志位 `Strategic Supplier` / `Preferred Commodities` / Tags；无认定流程（Coupa 研究 §6） | 动态分层结果隐含；无独立认定流程（Ivalua 研究 §6） | 分类/segmentation；首选在 Ariba（SAP 研究 §6.1） |

### 2.2 维度 1–4（续）

| 维度 | Workday | JAGGAER | GEP SMART | Zycus |
|---|---|---|---|---|
| **主档层级** | Supplier 单主档 + Hierarchy/Connection + Directory 条目（Workday 研究 §3.2） | Supplier record + Supplier 360；Multi-Tier & Ownership（JAGGAER 研究 §3.1–3.2） | One Trusted Supplier Record（买卖共维）+ hierarchical mapping（GEP 研究 §3.1–3.2） | Supplier master（SIM）多 facility；母子公司层级 [资料缺口]（Zycus 研究 §3.1–3.2） |
| **注册与准入载体** | Supplier Request / External Supplier Request + BP 审批 + 查重 + 制裁名单筛查（Workday 研究 §4.3） | Supplier Request Form → 门户注册（Basic/Full）+ 三步审批（JAGGAER 研究 §4.1） | PRF 12 类字段章节 + Onboarding Agent + Smart Approval Routing（GEP 研究 §4.1、§5.1） | Merlin Intake 自助表单/文档/审批（Zycus 研究 §4.1） |
| **资格对象与时效** | 问卷 + 审批 + 评分卡，无独立「资格+有效期」对象 [资料缺口]（Workday 研究 §5.2） | Onboarding & Qualification 评估 + Evaluation Agent；证照到期自动触发（JAGGAER 研究 §5.2–5.3） | PRF + 证书结构化 90/60/30 提醒；失效限制新 PO（GEP 研究 §5.3） | AI scoring 资格/拒绝 + 预资格；再评估复用 + Tier A/B/C 节奏（Zycus 研究 §5.2–5.3） |
| **首选认定方式** | Segmentation tier；无独立 preferred 对象 [资料缺口]（Workday 研究 §6.2） | Segment（org×category：preferred/alternate/phase-out/unapproved）+ status flag（JAGGAER 研究 §6.1） | status flag = preferred，结合 category/region（最接近布尔）（GEP 研究 §6.1） | 排名 strategic/preferred/approved/transactional + ASL，非永久、持续复核（Zycus 研究 §6.1） |

### 2.3 维度 5–10

| 维度 | SAP Ariba | Oracle Fusion | Coupa | Ivalua | SAP S/4HANA |
|---|---|---|---|---|---|
| **淘汰与停用** | 独立 Disqualification 流程（仅针对资格）；停用走管理端 deactivate（Ariba 研究 §6.4、§3.1） | Inactive/合并；无独立淘汰流程（Fusion 研究 §3.1） | `inactive` 停用 + On Hold；无淘汰流程（Coupa 研究 §6） | Block（临时）→ Deactivate（永久退休）→ Reactivate（Ivalua 研究 §4、§6） | 四级冻结 + 分段删除标记/归档（SAP 研究 §3.1、§6.1） |
| **交易阻断机制** | 资格约束寻源邀请、首选引导支出；未见 SLP 直接硬门禁 PO（Ariba 研究 §6.5、§12-4） | `Prospective` vs `Spend Authorized` + Site 控制，下单前硬校验；Purchasing Hold（Fusion 研究 §3.2、§7.3） | On Hold 阻断 PO（阻断范围细节 [资料缺口]）（Coupa 研究 §3.1、§11） | Block 阻止交易（Ivalua 研究 §6） | 中央/一般/采购组织/公司代码四级冻结（SAP 研究 §3.1） |
| **绩效** | SPM scorecard + KPI 库 + 调研/交易数据 + 阈值（Ariba 研究 §7） | Assessments/评分卡/加权总分/门户应答（Fusion 研究 §7.1–7.2） | PACM Relationship Scorecard 21 题 6 KPI + 社区 KPI（Coupa 研究 §7.1） | SPM 评分卡 + 评估活动（Ivalua 研究 §7.1） | real-time supplier evaluation（SAP 研究 §7.1） |
| **风险数据源** | Supplier Risk：60 万+ 数据源、200+ 事件、风险敞口 API（Ariba 研究 §8） | 风险属性 + 结构化评估 + Agentic 资格工作台（Fusion 研究 §7.3） | CRA 固有/残余风险 + Risk Aware 第三方筛查（Coupa 研究 §7.2） | Risk Center 供应商/次级/合同三级 + D&B/Moody's/EcoVadis/Prewave（Ivalua 研究 §7.2） | 无独立风险产品（SAP 研究 §7.1） |
| **门户** | SAP Business Network（ANID）跨租户（Ariba 研究 §5.2） | 采购方自有 Supplier Portal，变更申请走审批（Fusion 研究 §8） | CSP（免费）+ Supplier Portal/Workbench（Coupa 研究 §8） | Ivalua Supplier Portal（Ivalua 研究 §8） | Business Network（供应商侧）（SAP 研究 §8） |
| **与 ERP 的主数据关系** | MDI 单向 S/4HANA→Ariba；ERP 为主数据锚点（Ariba 研究 §5.5） | 自身即 ERP，全局主档（Fusion 研究 §4） | 导入/API 维护；去重规则 [资料缺口]（Coupa 研究 §11） | 多 ERP 连接 + Golden Record 治理（Ivalua 研究 §8、§3.2） | 自身即 ERP；MDG-S 治理；MDI 单向输出 Ariba（SAP 研究 §2.1、§8） |

### 2.4 维度 5–10（续）

| 维度 | Workday | JAGGAER | GEP SMART | Zycus |
|---|---|---|---|---|
| **淘汰与停用** | Supplier Status `Hold` / `Inactive`；无独立淘汰对象 [资料缺口]（Workday 研究 §6.2） | Segment = phase-out/unapproved + `blocked`；offboarding 工作流 [资料缺口]（JAGGAER 研究 §6.2） | `blacklisted` flag + Offboarding 阶段（系统流程 [资料缺口]）（GEP 研究 §6.2） | 改进计划/被替换 + Offboarding 阶段（细节 [资料缺口]）（Zycus 研究 §6.2） |
| **交易阻断机制** | Hold/Inactive 影响交易；风险等级是否硬阻断 [资料缺口]（Workday 研究 §6.2、§7.2） | `blocked` 供应商被阻止收 RFQ；sourcing 可按 segment hide/block（JAGGAER 研究 §6.1–6.2） | 证书失效/风险异常限制新 PO；须 Approved 才收 PO（GEP 研究 §4.2、§6.2） | 高风险 PO 自动阻断（Zycus 研究 §6.2、§7.2） |
| **绩效** | WSS Scorecard：干系人+自评+KPI+加权+对比（Workday 研究 §7.2） | Configurable Scorecards + Development Plans；低分自动 ticket（JAGGAER 研究 §7.1） | 自定义 scorecard 定量+定性 + action plans（GEP 研究 §7.1） | iPerform KPI/权重 + SCAR + MCI 基准（Zycus 研究 §7.1） |
| **风险数据源** | D&B/EcoVadis/OneTrust/Relish + 制裁名单（Workday 研究 §7.2） | Moody's/Sphera/EcoVadis + 阈值告警（JAGGAER 研究 §7.2） | EcoVadis/OneTrust/Exiger/CyberVadis + Anomaly Agent（GEP 研究 §7.2） | BVD/EcoVadis/D&B + 新闻/社媒/财报（Zycus 研究 §7.2） |
| **门户** | Supplier Portal / External Supplier Site（Workday 研究 §8） | Supplier Portal + 13M+ Network + 邮件兜底（JAGGAER 研究 §8） | Supplier Portal（GEP Qi）（GEP 研究 §8） | ZSN 多语言 + Teams（Zycus 研究 §8） |
| **与 ERP 的主数据关系** | 自身主档；USI 双向同步 Procurement↔WSS（Workday 研究 §2.2、§8） | [资料缺口] | [资料缺口] | [资料缺口] |

---

## 3. 共性结论

> 每条后括注支撑产品；仅列上游有明确记载的共性。

**C1｜主档只存稳定事实，流程实例与资格/首选等“结论”分层存放。**
Ariba 用 Registration/Qualification/Disqualification 等项目承载流程，档案单独存在（Ariba 研究 §3.2、§6）；Fusion 注册单与 SQM 结论分离（Fusion 研究 §10.1）；Ivalua 以 Golden Record + 五类流程分层（Ivalua 研究 §3.2、§4）；JAGGAER/GEP/Zycus 均为“流程实例 + 结论层”（JAGGAER 研究 §9.1）；S/4HANA 则把 BP 作为唯一稳定层、评估不落主档（SAP 研究 §10）。**Coupa 是唯一以主档状态位为主的例外**（Coupa 研究 §3.1、§10.1）。

**C2｜注册是“先请求、后建档”，且审批内嵌查重。**
Ariba Supplier Request→Registration（Ariba 研究 §5.2）；Fusion 注册单 + 一次性访问码 + 查重（Fusion 研究 §5.1–5.3）；Workday Supplier Request + 查重 + 制裁筛查（Workday 研究 §4.3）；JAGGAER Supplier Request Form + 三步审批（JAGGAER 研究 §4.1）；GEP PRF + Smart Approval（GEP 研究 §5.1）；Zycus Merlin Intake（Zycus 研究 §4.1）。支持：Ariba/Fusion/Workday/JAGGAER/GEP/Zycus。Coupa 的内部请求路径细节 [资料缺口]（Coupa 研究 §11）。

**C3｜“合格”必须带范围与时效，到期需再认证。**
Ariba 资格矩阵 + 有效期（Ariba 研究 §6.1–6.2）；Fusion 同领域同 BU 不重叠 + Finalize 不可变（Fusion 研究 §6.2）；JAGGAER 证照到期自动触发评估（JAGGAER 研究 §5.3）；Zycus Tier A/B/C 复核节奏（Zycus 研究 §5.3）；GEP 证书 90/60/30 提醒（GEP 研究 §5.3）；Ivalua 证书到期刷新（Ivalua 研究 §5.2）。Coupa、Workday 未见独立“资格+有效期”对象（Coupa 研究 §5.1、Workday 研究 §5.2）。

**C4｜“首选”是关系性质或认定结论，而不是单一布尔位。**
Ariba 有独立 Preferred 认定流程与角色（Ariba 研究 §6.3）；JAGGAER 用 org×category 的 Segment（JAGGAER 研究 §6.1）；Zycus 用排名 + ASL 且非永久（Zycus 研究 §6.1）；Coupa 退化为标志位（Coupa 研究 §6）；GEP 最接近布尔 flag（GEP 研究 §6.1）；Workday 用 tier（Workday 研究 §6.2）。支撑：Ariba/JAGGAER/Zycus 为强证据，Coupa/GEP/Workday 为弱证据。

**C5｜阻断必须能落到交易层，且支持分层/分范围。**
Fusion `Spend Authorized` + Site 控制、Purchasing Hold（Fusion 研究 §3.2、§7.3）；Coupa On Hold 阻断 PO（Coupa 研究 §6）；Ivalua Block（Ivalua 研究 §6）；S/4HANA 中央/一般/采购组织/公司代码四级冻结（SAP 研究 §3.1）；Zycus 高风险 PO 自动阻断（Zycus 研究 §7.2）；GEP 证书失效/风险异常限制新 PO（GEP 研究 §6.2）；JAGGAER `blocked` 不收 RFQ（JAGGAER 研究 §6.2）。Ariba 的阻断主要发生在寻源层（Ariba 研究 §6.5、§12-4）。

**C6｜银行信息是高风险管理对象，审批与验证独立于其他档案字段。**
JAGGAER 接 Trustpair 银行验证（JAGGAER 研究 §3.4）；GEP 双人审批（GEP 研究 §3.4）；Zycus KYC/银行验证（Zycus 研究 §3.4）；Ariba、Fusion 明确“银行信息采购方不可编辑、由指定审批人维护”（Ariba 研究 §5.4、Fusion 研究 §5.3）；Coupa 在准入阶段采集银行（Coupa 研究 §3.1）。支撑：Ariba/Fusion/Coupa/JAGGAER/GEP/Zycus。

**C7｜绩效与风险是“信号→告警→纠正→阻断/放行”的闭环，不直接写回主档。**
Ariba Supplier Risk 输出风险敞口 API（Ariba 研究 §8）；Fusion Agentic 资格工作台（Fusion 研究 §7.3）；Ivalua Issues/Improvement Plan（Ivalua 研究 §7.2）；GEP Anomaly Agent（GEP 研究 §7.2）；Zycus SCAR（Zycus 研究 §7.1）；JAGGAER Development Plan + 低分 ticket（JAGGAER 研究 §7.1）；Workday Risk Profile（Workday 研究 §7.2）。支撑：除 S/4HANA 外全部。

**C8｜淘汰/停用不等于删除，必须留痕且可逆性受限。**
Ariba 淘汰只置资格、不删档案（Ariba 研究 §6.4）；Ivalua Deactivate→Reactivate（Ivalua 研究 §4、§6）；S/4HANA 删除标记 + 归档（SAP 研究 §3.1、§6.1）；GEP/Zycus 设 Offboarding 阶段（GEP 研究 §6.2、Zycus 研究 §6.2）；Workday Hold/Inactive（Workday 研究 §6.2）；JAGGAER phase-out 段（JAGGAER 研究 §6.2）。Coupa 仅 `inactive`，无淘汰流程（Coupa 研究 §6）。

---

## 4. 关键分歧与裁定建议

### D1｜银行变更：独立流程 vs 变更子类型

- **分歧点**：银行账户变更应是独立 `process_type`，还是变更流程下的一种 `change_type`。
- **各方做法**：JAGGAER 以 Trustpair 做独立银行验证、审批期间挂起（JAGGAER 研究 §3.4）；GEP 银行变更走双人审批（GEP 研究 §3.4）；Zycus 走 KYC 验证（Zycus 研究 §3.4）；Ariba/Fusion 把银行作为档案字段，但限制编辑人并要求指定审批人（Ariba 研究 §5.4、Fusion 研究 §5.3）；Coupa 在准入阶段采集银行（Coupa 研究 §3.1）。**上游没有任何一家把“银行变更”做成独立顶层流程**，差异在审批链与验证动作，而非对象类型。
- **对本项目建议**：保留 `process_type='change'` + `change_type='bank'`，但在 spec §6.8 把 `bank` 从“中风险”提升为最高风险子类型：**强制独立验证步骤 + 双人审批 + 不得与其他字段合并提交 + 生效前挂起**。不新建独立流程头。
- **理由**：① 上游证据只支持“审批/验证独立”，不支持“流程对象独立”；② 现有 spec 已用 `change_type='bank'` 且有统一变更状态链（spec §6.8），拆出独立头会产生两套入口与两套审计；③ 银行欺诈的风险可通过 `approval_policies` 的 `min_approvals=2` 与验证节点控制，成本更低。

### D2｜首选供应商：独立认定流程/投影 vs 主档标志位

- **分歧点**：首选应作为独立认定流程并投影为一等对象，还是主档上的布尔/标签。
- **各方做法**：Ariba 独立 Preferred 认定流程 + 专职角色（Ariba 研究 §6.3）；JAGGAER 用 org×category Segment（JAGGAER 研究 §6.1）；Zycus 用排名 + ASL 且持续复核（Zycus 研究 §6.1）；Coupa 用 `Strategic Supplier`/`Preferred Commodities` 标志（Coupa 研究 §6）；GEP 用 preferred flag（GEP 研究 §6.1）；Workday 用 segmentation tier（Workday 研究 §6.2）。
- **对本项目建议**：维持 spec 的独立 `process_type='preferred'` + `supplier_preferred` 投影（spec §6.5、§4.5），**拒绝在主档加布尔位**；同时把 Coupa/JAGGAER 的“品类偏好”吸收为投影上的 `priority`/`is_default`（spec §6.5 已有），不新增对象。
- **理由**：布尔位无法回答“谁认定、覆盖哪些品类/组织、有效期到何时、依据哪条资格”；上游强证据（Ariba/JAGGAER/Zycus）都要求范围与时效；现有 spec 已按此建模，且明确“首选不改变 vendor_account 任何字段”（spec §6.5），与 C4 一致。

### D3｜阻断：独立 hold 对象 vs 各模块状态位

- **分歧点**：临时阻断应建统一对象，还是散落在各模块状态（停用、冻结、Hold、Block）。
- **各方做法**：S/4HANA 用四级冻结（中央/一般/采购组织/公司代码）（SAP 研究 §3.1）；Workday 用 Supplier Status `Hold`/`Inactive`（Workday 研究 §6.2）；Coupa 用 On Hold（Coupa 研究 §6）；Ivalua 用 Block 且与 Deactivate 分离（Ivalua 研究 §4、§6）；Fusion 用 Purchasing Hold（Fusion 研究 §7.3）。
- **对本项目建议**：保留**独立 `supplier_hold` 作为唯一临时阻断入口**，与 `party_relation.status`（长期停用）、资格状态三者职责分离；门禁统一走 `VendorEligibilityService`（spec §6.11）。给 `supplier_hold` 增补 `scope`（relation/category/org）与 `effect`（`stop_new` vs `block_all`）两个维度，吸收 SAP 的分层语义。
- **理由**：① 上游“Hold/Block”与“Inactive/Deactivate”始终是两个概念，混用会丢失“临时可解除”与“长期停用”的区别；② spec 已规定“一个阻断入口”（§6.10 规则、§6.11），但未定义 hold 的范围/强度，直接照搬状态位会破坏该设计；③ 分级冻结是 SAP 的成熟做法，可用两个字段低成本吸收，不必建四级对象。

### D4｜站点/组织粒度：site 级 vs 关系级

- **分歧点**：资格、首选、阻断应按 site 粒度还是按供应商关系粒度。
- **各方做法**：Fusion 有 Address/Site 且 Site 承载业务单元与交易控制（Fusion 研究 §4、§3.2）；Coupa 有 SIM Sites（Coupa 研究 §3.1）；Ivalua 支持实体/业务单元扩展（Ivalua 研究 §3.2）；S/4HANA 以采购组织层 LFM1 控制（SAP 研究 §3.1）；JAGGAER 按 org×category 分段（JAGGAER 研究 §6.1）；Ariba 无强 site 层级（Ariba 研究 §4）；Workday 以全局状态为主（Workday 研究 §3.2）。
- **对本项目建议**：P0 维持 `relation + category_id + org_id` 三维，`site_id` 仅作为可选扩展字段保留在资格/首选表（spec §4.4 已有），**不建独立 supplier_site 对象、不把 site 纳入门禁强制**；同时把 spec §14-Q2 从“P3”提前为“P1 决策点”，明确 org_id 语义。
- **理由**：① 9 家中只有 Fusion/Coupa 显式做 site 级控制，属少数派；② 本项目现有 spec 已决定不建 `supplier_site`（spec §3 对象清单），且用 `org_id` 近似；③ 真正影响交易的是“采购组织/收货组织”，用 `org_id` 表达成本最低；④ site 粒度可作为 P1 扩展字段，避免 P0 过度建模。

### D5｜主档层级：原生父子层级 vs 扁平主档 + 文本关联

- **分歧点**：是否在 P0 建供应商集团/母子公司层级。
- **各方做法**：Ivalua 原生层级 + Extend（Ivalua 研究 §3.2）；GEP hierarchical mapping、JAGGAER Multi-Tier & Ownership（GEP 研究 §3.2、JAGGAER 研究 §3.2）；Workday Hierarchy/Connection（Workday 研究 §3.2）；Coupa 仅 `Parent Company` 文本、无强层级（Coupa 研究 §3.1）；S/4HANA 无供应商层级，靠 BP 关系（SAP 研究 §3.1）。
- **对本项目建议**：P1 在 `party` 增加 `parent_party_id`（自关联）+ 关系类型，**不新建层级表、不在 `vendor_account` 建层级**；P0 允许为空。
- **理由**：① 上游层级能力集中在集团采购强的产品（Ivalua/GEP/JAGGAER/Workday），但均为“可见性/汇总”用途，未见作为交易门禁依据；② 自关联字段即可满足汇总与报表，成本最低；③ 避免与现有 `party`/`party_relation` 双层模型冲突（spec §2）。

---

## 5. 对现有 spec 的修订建议

> 目标文件：`spec-supplier-lifecycle-object-model-2026-12-03.md`。已核对 §0、§4.4–§4.5、§6.4–§6.11、§14，确保建议可落地。

| 编号 | 建议 | 影响章节 | 优先级 |
|---|---|---|---|
| S1 | **统一淘汰的“必须引用有效资格”规则**：§0 中淘汰相关条目要求淘汰必须引用一条有效 `supplier_qualification`，但 §6.6 字段表写“全品类时 `target_qualification_id` 可为空”，二者矛盾。建议改为：全品类淘汰时 `target_qualification_id` 可空，但生效事务前必须校验该 relation 在 scope 内存在至少一条 `active` 资格，否则拒绝并发起资格复评。 | §0、§6.6 | P0 |
| S2 | **银行变更升级为最高风险子类型**：§6.8 中 `change_type='bank'` 由“中/必须审批”改为“高风险 + 独立验证步骤 + 双人审批”，并新增“银行变更不得与 contact/address 等其他字段合并提交”“验证未通过前 `vendor_account` 保持旧值并挂起”。对应 D1。 | §6.8、§14-Q3、§14-Q5 | P0 |
| S3 | **资格投影补 3 个字段**：`supplier_qualification` 增加 `evidence_ref`（验证证据/报告引用）、`next_review_at`（下次复核时点）、`block_reason`（不可用原因码），吸收 JAGGAER/Zycus 的证书到期与评估触发做法。 | §4.4、§6.4 | P1 |
| S4 | **明确停用与 hold 不双写**：§6.7 已规定停用直接由门禁读 `party_relation.status` 阻断且保留资格；建议补一句“停用不自动创建 `supplier_hold`，避免两个阻断入口”，并在 §6.11 门禁判定表注明 hold 与 relation.status 的优先级（status 优先）。对应 D3。 | §6.7、§6.11 | P1 |
| S5 | **站点粒度裁定写入开放问题**：把 §14-Q2 从 P3 提前为 P1 决策点，写明“P0 不建 `supplier_site`，`site_id` 仅预留、不参与门禁；如启用仅影响展示与报表”。对应 D4。 | §14-Q2、§4.4 | P1 |
| S6 | **增加供应商分级（segment/tier）可选对象**：9 家中 6 家有明确分级（Strategic/Preferred/Approved/Transactional 或 tier），现 spec 只用资格与首选表达。建议 P2 在 `party_relation` 增加 `segment_code`（或独立 `supplier_segment` 表），只用于报表/策略，不替代资格与首选。 | §3 对象清单、§6.5 | P2 |
| S7 | **门禁增加 `payment` 目的与银行验证态读取**：§6.11 的 `purpose` 已含 `payment`，建议明确“payment 场景读取 `vendor_account` 验证状态；未验证则阻断或告警（由控制参数）”，与 S2 闭环。 | §6.11、§12.2 | P2 |

> 无需修订、已与对标一致的项：首选用独立流程 + 投影（§6.5，对应 D2）；风险等级不直接阻断、只经 hold（§6.10）；淘汰不删数据（§6.6）。

---

## 6. 资料缺口

**跨产品共性缺口**

1. 九家均**无字段级对象模型**（各研究 §11 均列此项），矩阵只能到“能力/载体”层，无法逐字段比对。
2. 九家均**无量化基准**（导入周期、TCO、准确率），不做量化结论。
3. **门禁强度与覆盖单据范围**多数未公开（JAGGAER 研究 §11-G8）；Coupa On Hold 的具体范围亦缺（Coupa 研究 §11）。

**按产品**

| 产品 | 缺口 | 出处 |
|---|---|---|
| Coupa | 资格有效期/再认证；首选独立流程；On Hold 范围；主数据去重 | Coupa 研究 §5.1、§6、§11 |
| Ivalua | 首选是否有独立认定流程；site/实体粒度的门禁强度 | Ivalua 研究 §6、§11 |
| S/4HANA | 资格结论的有效期；BP 角色字段级结构 | SAP 研究 §5.1、§11 |
| Workday | 独立资格/淘汰对象；删除策略；风险等级是否硬阻断 | Workday 研究 §5.2、§6.2、§11 |
| JAGGAER | offboarding 工作流；与 ERP 主数据关系 | JAGGAER 研究 §6.2、§11 |
| GEP | 淘汰的系统化流程；与 ERP 主数据关系 | GEP 研究 §6.2、§11 |
| Zycus | 母子公司层级；与 ERP 主数据关系 | Zycus 研究 §3.2、§11 |
| Ariba | 资格评分/淘汰项的字段级配置 | Ariba 研究 §12 |
| Fusion | 现代绩效/风险模块的细节 | Fusion 研究 §11 |

> 以上缺口**不得用常识补齐**；涉及本项目的设计选择，按 §4 裁定或列入 spec §14 开放问题。

---

## 7. 引用来源

> 仅指向上游 5 份文档章节，不重复列 URL。

| 文档 | 本文引用章节 |
|---|---|
| Ariba 研究 | §3.1、§3.2、§4、§5.2、§5.4、§5.5、§6.1–6.5、§7、§8、§9、§10、§12 |
| Fusion 研究 | §3.1、§3.2、§4、§5.1–5.3、§6.1–6.2、§7.1–7.3、§8、§10.1、§11 |
| Coupa/Ivalua 研究 | Coupa：§3.1、§4、§5.1、§6、§7.1–7.2、§8、§10.1、§11；Ivalua：§3.2、§4、§5.2、§6、§7.1–7.2、§8、§10.2、§11 |
| SAP/Workday 研究 | S/4HANA：§2.1、§3.1、§4.1、§5.1、§6.1、§7.1、§8、§10、§11；Workday：§2.2、§3.2、§4.3、§5.2、§6.2、§7.2、§8、§10、§11 |
| JAGGAER/GEP/Zycus 研究 | §3.1–3.4、§4.1–4.2、§5.1–5.4、§6.1–6.2、§7.1–7.2、§8、§9.1、§10.1、§11 |
| 项目 spec（非上游事实，仅用于落地对照） | §0、§2、§3、§4.4–§4.5、§6.4–§6.11、§12.2、§14 |