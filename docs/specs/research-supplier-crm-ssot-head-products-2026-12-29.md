# 头部产品研究：供应商 / CRM / 绩效评估应用层业务对象单一事实对标（2026-12-29）

> **状态**：调研完成，已支撑 2026-12-29 拍板（D-SS-1~5 均取 A 取向；见 `spec-supplier-crm-app-ssot-2026-12-29.md` §3）
> **服务规格**：[spec-supplier-crm-app-ssot-2026-12-29.md](spec-supplier-crm-app-ssot-2026-12-29.md)（SASS v1；本调研为 D-SS-1 ~ D-SS-4 提供头部产品依据，**不代替拍板**）
> **目的**：针对 SASS 中「资格结论归属 / 自然人联系方式 / 默认地点与 site 有效期 / 绩效评估接线」四个待定项，回答头部产品（Oracle Fusion、SAP S/4HANA & Ariba、Workday、Coupa、Ivalua、JAGGAER、GEP、Zycus、Salesforce、Dynamics 365、HCM 绩效厂商）分别怎么建模，并列出**候选取向（待定）**。

## 研究方法与证据边界

- 本轮为仓库内既有对标研究的二次综合（下列文档均为既有 `docs/specs/research-*.md`），未重新抓取厂商官方页面；**标 [资料缺口] 的结论不推测**。
- 引用证据：
  - `research-supplier-lifecycle-fusion-2026-12-03.md`（Oracle Fusion SLP）
  - `research-supplier-lifecycle-ariba-2026-12-03.md`（SAP Ariba SLP）
  - `research-supplier-lifecycle-sap-workday-2026-12-03.md`（SAP S/4HANA & Workday）
  - `research-supplier-lifecycle-coupa-ivalua-2026-12-03.md`（Coupa & Ivalua）
  - `research-supplier-lifecycle-jaggaer-gep-zycus-2026-12-03.md`（JAGGAER / GEP / Zycus）
  - `research-supplier-lifecycle-benchmark-2026-12-03.md`（共性结论 C1~C6）
  - `research-supplier-lifecycle-landscape-2026-12-05.md`（格局与采纳口径）
  - `research-masterdata-identity-role-head-products-2026-12-22.md`（身份/角色分层、合并与 survivorship）
  - `research-salesforce-crm-2026-12-04.md`、`research-crm-fusion-2026-12-04.md`（CRM 联系人模型）
  - `research-hcm-object-model-hire-transfer-exit-2026-12-05.md`、`research-hcm-performance-leaders-2026-12-15.md`（HCM 联系方式与绩效）
  - `research-item-product-location-head-products-2026-12-23.md`（store/warehouse/location 边界，T3 背景）

---

## §1 一句话总览

| 主题 | 对应待定项 | 头部产品共识（要点） | 状态 |
|---|---|---|---|
| T1 供应商资格 | D-SS-1 | 「证书/证照事实」与「资格结论（decision + 范围 + 有效期 + 来源流程）」**分层**：证书提供事实与到期触发，结论由资格流程产出并最终不可变 | 待定 |
| T2 联系方式 | D-SS-2 | 联系方式是**独立于主体的多值渠道对象**（可带生效期/验证状态），既可挂自然人，也可按关系/账户角色化挂在客商侧；主体不复制渠道 | 待定 |
| T3 默认地点 / site | D-SS-3 | 交易可用性 = 关系状态 + 站点/组织层级绑定 + 有效期的**联合判定**，不是主档单一指针或布尔位；地点是独立 site 对象 | 待定 |
| T4 绩效评估 | D-SS-4 | 评估是**对象化引擎**（模板/周期/计划/评分/结果/行动），结果用于分级、风险、改进闭环；员工绩效与供应商/客户评估是不同体系但共享「周期+模板+评分+审批/校准+只读结果」模式 | 待定 |

---

## §2 T1 — 供应商资格：证书事实 vs 资格结论（D-SS-1）

### 2.1 头部产品事实

| 产品 | 资格建模 | 证书/证照 | 结论与有效期 | 交易含义 |
|---|---|---|---|---|
| Oracle Fusion SLP | 资格领域（Qualification Area）+ 评分模型 + 资格计划/倡议（面向一批供应商或站点）+ 问卷 + 评估打分；资格与评估共用同一 Initiative 工作台；结论 Finalize 后不可变、同领域同 BU 不重叠（fusion §6 / benchmark §3 C2） | 采集与检查项；到期提醒 | 独立「资格（Qualification）」结论对象：分数、结论、起止日期、到期提醒、是否共享、是否自动再认证（fusion §6 表） | Prospective 不能下单/开票；可参与资格活动；不合格可 Purchasing Hold |
| SAP Ariba SLP | 独立 Qualification Project（一次资格流程实例）+ Qualification Matrix（按品类/矩阵划分适用范围）+ 评估人/审批；Disqualification 为独立流程 | 注册/资格问卷与证书材料 | 结论（合格/不合格）+ 有效期 + 再认证；**淘汰按矩阵发起**，只让该矩阵下资格失效（ariba §3.1/§5） | 资格结论用于寻源邀请过滤；未见 SLP 直接硬门禁 PO（benchmark §2） |
| SAP S/4HANA | 无独立资格产品；BP + 公司代码 + 采购组织三层，四级冻结（中央/一般/采购组织/公司代码）；供应商评估与分级在 S/4 侧（sap-workday §3/§6） | 主档附件/证件属性 | 资格/首选流程由 Ariba 承载 | 按组织层级分层冻结，不能用一个 status 表达（sap-workday §2） |
| Workday | 问卷/合规调查/审批组/制裁筛查；未见「资格结论+有效期+再认证」独立对象（sap-workday §2、benchmark §2） | 合规调查与文档 | [资料缺口] | Hold/Inactive 全局状态 |
| Coupa | 资格折叠进准入审批 + CRA 风险；无公开独立资格对象；是否独立「资格+有效期」对象 [资料缺口]（coupa-ivalua §5.1） | 风险问卷与材料 | 未见统一有效期/再认证对象 [资料缺口] | On Hold 阻断 PO；Approved 才能收 PO |
| Ivalua | **注册与资格分离**：注册收集法律实体、制裁声明、证书与第三方筛查；资格再按 InfoSec / 国家·服务 / CSR 追加问卷 | 证书有到期日，系统按计划刷新/提醒（coupa-ivalua §5.2） | 资格问卷集合 + 证书到期触发刷新；评分卡/阈值 [资料缺口] | Block 阻止交易；Deactivate/Reactivate 独立 |
| JAGGAER | Onboarding & Qualification 评估；Supplier Evaluation Agent 建议准入决策（人审在环，触发即记录可审计） | 证照到期 / 表单返回自动触发评估状态与流程步骤（jaggaer-gep-zycus §3/§5.2） | 资格/首选状态带范围（组织/品类/区域）与时效 | 资格决定能否参与寻源/成为 approved/preferred；高风险阻断 RFQ/PO |
| GEP SMART | Supplier Onboarding Agent 引导 setup/validation；Smart Approval Routing 按 spend/risk/category/region 决定审批链 | Certificate Extraction Agent 结构化证书；**90/60/30 天到期提醒**（benchmark §2） | 证书失效限制新 PO | 须 Approved 才收 PO |
| Zycus | Merlin Intake 自助注册 + AI 资格评分 + 预资格/合规检查 | 文档/证书校验 | Tier A/B/C 对应复核节奏（A 持续、B 季度、C 年度） | 高风险 PO 自动阻断 |

### 2.2 共性结论（对应 SASS SS-01）

- **C1（主档只存稳定事实，结论分层存放）**：供应商主档存稳定身份与描述事实；资格、首选、绩效等「结论」是独立层，带范围、有效期、来源流程（benchmark §3 C1、C3）。
- **C3（范围 + 时效 + 再认证是资格结论的必备属性）**：Fusion 资格计划可同时覆盖资格与评估、结论有起止日期与到期提醒；Ariba 按 Qualification Matrix 分品类/矩阵；JAGGAER Ivalua GEP Zycus 均带范围与时效/复核节奏（benchmark §3 C3）。
- **证书与结论不是同一张表**：证书/证照是「事实 + 到期触发信号」（GEP 90/60/30 提醒、Ivalua 到期刷新、JAGGAER 到期触发评估），结论是「人/流程评审后的 decision + 范围 + 有效期」（Fusion Finalize 不可变、Ariba 资格项目审批、JAGGAER Evaluation Agent 建议+人审）。
- **并行多状态是常态**：Ariba 同一供应商可同时处于「注册完成 / 某品类资格有效 / 另一品类待复评 / 绩效进行中」（ariba §3.1），因此 decision + scope 不能压回证书行或主档布尔位。
- **读方消费的是结论，不是证书行**：资格结论决定寻源邀请/准入/交易（Ariba、Fusion、JAGGAER、GEP），质量/合规读方若直接读证书表会失去 decision 分级与 scope 维度——与 SASS SS-01 的判断一致。

### 2.3 对 D-SS-1 的候选取向（待定）

| 取向 | 内容 | 头部产品映射 | 主要代价/风险 |
|---|---|---|---|
| **取向 A**：证书事实 + 结论对象两层 | `supplier_qualifications` 只存证书事实；另由资格流程/服务产出结论（decision + scope + 有效期 + 来源），读方读结论 | 与 Fusion/Ariba/JAGGAER/GEP/Ivalua 一致 | 需定结论生成触发点（证书复核 / 评估结果 / 人审）、scope 维度、旧 process 依赖解除 |
| **取向 B**：读方改读证书、放弃 decision/scope | 质量域/员工合规直接读 `supplier_qualifications` | 仅接近 GEP「证书失效限制新 PO」的简化形态，丢掉 Fusion/Ariba 的范围与分级 | 能力降级：失去 qualified/conditionally_qualified 分级与 category/org/site 范围 |
| **取向 C**：冻结投影、明确未投产 | 不动代码，开关保持 false，runbook 与门禁注明「投影无写方不得启用」 | Coupa 式「未独立建模」现状被显式标注 | 零改造成本；但 D-SS-1 迟早要选 A 或 B；必须配硬门防止误开 |

**待拍板的具体问题**（保持待定）：
1. 选 A / B / C 中哪一个；
2. 若选 A：结论生成触发点是证书审批、评估结果还是人工评审；`decision` 来源字段；
3. 若选 B：质量域与员工合规是否接受失去 decision 分级与 category/org/site 范围；
4. 结论与证书是否 1:N（多证书合并出一条结论）及 scope 的最小维度集合。

---

## §3 T2 — 自然人 / 客商联系方式（D-SS-2）

### 3.1 头部产品事实

| 产品 | 主体与联系方式的关系 |
|---|---|
| Salesforce | Account 为交易主体（可组织/可个人 Person Account）；Contact 有唯一主属主 `Contact.AccountId`，额外账户经 `AccountContactRelation`（多对多 + 角色）；购买组/联系人角色在对象级表达；合并时联系人/交易重定向（salesforce-crm §2/§3、crm-fusion §7） |
| Oracle Fusion CRM | 购买组 + 角色 + 主联系人；复用 party + customer_account；供应商侧联系人可关联地址，并隐式关联使用该地址的所有站点（crm-fusion §3、fusion supplier §4.2） |
| SAP | BP Relationships 表达联系关系；**Contact Person 是关联到组织 BP 的人员，同时自身也是可独立存在的 BP**；旧 KNA1/LFA1 经 CVI 同步到 BP，地址等关键字段须严格一致否则同步/合并被拒（identity-role §3） |
| Dynamics 365 F&O | Party（DirPartyTable）为身份底座；Global Address Book 集中管理名称/语言/联系人/地址，**改一处所有使用处生效**；account site 以角色关联 address，不把地址字符串复制进 account；合并时角色分配、交易、地址、联系人重定向到存活 Party（identity-role §2/§4） |
| 通用主数据治理 | 角色/账户层保存场景属性（含联系方式角色）；合并采用字段级 survivorship：法定名称以 party/注册源为准，地址按来源/验证级别，**联系方式按最新验证**（identity-role §1/§7） |
| HCM 侧 | `person_contact` 承载现居/户籍/通讯地址、手机、邮箱、紧急联系人，**可多值、可生效日期化**（research-hcm-object-model-hire-transfer-exit-2026-12-05.md:521,547） |

### 3.2 共性结论（对应 SASS SS-02）

- 头部产品不把电话/邮箱做成主体表上的唯一列；它们是**独立的、可多值、可带生效期与验证状态**的渠道对象。
- 同时，头部产品承认**角色/关系层可以持有自己的联系方式**（CRM 的 Account/AccountContactRelation 角色联系、供应商站点联系人、GAB 联系人），并由合并/同步规则保证「单点更新、处处生效」。
- 因此「一个自然人手机邮箱只有一个真源」与「客商联系卡是另一件事」在头部产品中**并不矛盾**，关键在分层与单点维护：主体层渠道对象（person_contact）→ 关系/账户层做角色化引用或展示快照，不允许各自独立复制为可写真源。
- 头部对遗留副本的处理方式：明确 survivorship 规则（联系方式按最新验证），而不是长期三处并存、各自可写。

### 3.3 对 D-SS-2 的候选取向（待定）

| 取向 | 内容 | 头部产品映射 | 主要代价/风险 |
|---|---|---|---|
| **取向 A**：`person_contacts` 唯一 + `contacts` 快照 | 自然人渠道唯一真源为 `person_contacts`（多值+生效期）；`person_profiles.mobile/email` 退役；`contacts.mobile/email` 语义降为客商联系卡展示快照；如需单点维护，`contact_service` 写 `contacts` 时对已绑定 `party_id` 单向同步 `person_contacts` 主值 | 接近 D365/主数据「GAB 单点、联系人/地址不复制进 account」+ survivorship 按最新验证 | 需改三处读路径（自助、外部账号、CRM）；回填与旧列弃用迁移 |
| **取向 B**：`contacts` 唯一（CRM D5） | HCM 改读 `contacts`；`person_contacts` 退役 | 接近 Salesforce「Contact 为 Account 下联系人」一侧 | 纯员工（无客商关系）无法用 `contacts` 锚定；与 HCM SS1 及 `person_contact` 多值生效期模型冲突 |
| **取向 C**：保持三类并存、各自声明 | 不做统一，只把 `contact.yaml` 的「以本表为准」措辞与 SS 声明对齐 | 无直接对应；Coupa 式「折叠/未独立建模」的退化态 | 同一个人改手机不同步的问题持续；读路径各喊唯一真源 |
| **取向 D**（调研新增候选）：三层明确分工 | 自然人渠道 = `person_contacts`（唯一可写、多值+生效期+验证状态）；`contacts` = 关系/账户层角色化展示（可快照、不可与真源矛盾，写时同步或只读派生）；`person_profiles.mobile/email` = 退役遗留列 | 同时覆盖 D365/主数据「主体层渠道对象 + 关系层角色引用」两面 | 改造面大于 A；需定 `contacts` 快照的刷新时机与冲突策略（以哪边验证更新为准） |

**待拍板的具体问题**（保持待定）：
1. 选 A / B / C / D；
2. `contacts.mobile/email` 是保留为「客商联系卡独立可写事实」还是「快照/派生」；
3. `person_profiles.mobile/email` 的弃用节奏与回填方向；
4. 若保留两份，冲突时以「最新验证」还是「自助申请优先」为准（survivorship）。

---

## §4 T3 — 默认地点与 vendor site（D-SS-3）

### 4.1 头部产品事实

| 产品 | 地点 / 站点建模 | 交易可用性判定 |
|---|---|---|
| Oracle Fusion SLP | 供应商是全局实体，不属于某个业务单元；业务单元通过 **Site** 建立关系并施加交易控制；**一个 Site 必须关联且仅关联一个地址**，同一地址可对应多个 Site；地址/站点/联系人/银行/税务按供应商-地址-站点三级建模；地址与联系人可多对多（联系人关联地址 → 隐式关联该地址下所有站点）；站点有交易控制、业务单元分配（fusion §4.2） | Prospective 状态站点档案不可见；Spend Authorized 后站点可见并带交易控制；**「能不能交易」= 业务关系状态 + 站点交易控制的联合判定**（fusion §3.1/§4.2） |
| SAP S/4HANA | 三层供应商数据：一般（BP/LFA1）、公司代码（LFB1）、采购组织（LFM1）；LFM1 承载采购组/币种/采购冻结等采购组织级控制；四级冻结（中央/一般/采购组织/公司代码）互不相同（sap-workday §2/§3.1/§6） | 按组织层级逐级扩展与冻结；不能用一个 status 表达（sap-workday §2） |
| Ariba / Coupa / Workday | 主档 + 流程对象；交易阻断以 Hold/Inactive/blocked 为主；站点的独立有效期模型 [资料缺口] | Hold/Inactive 影响交易；Workday 全局 Hold/Inactive |
| 位置边界背景 | store/warehouse/plant 等 location 类型存在「分离型 vs 统一型」两种行业模式，位置模型需显式声明而非假定（item-product-location §1） | 交易场景中的地点必须是受约束的 location 角色，而不是自由文本/任意 location |

### 4.2 共性结论（对应 SASS SS-03）

- **交易可用性是联合判定**：头部产品（Fusion 最明确，SAP 按组织层级）都把「能否在某业务/组织下与供应商交易」拆成「关系状态 + 站点/组织层级绑定 + 有效期/冻结」的联合结果，而非主档上一个指针或布尔值。
- **地点是独立对象**：Site 必关联一个地址、可被多个业务单元/采购组织使用；默认/常用地点属于**关系或组织层级**的绑定，而不是把地址字符串塞进主档（identity-role §7 亦指出 account site 角色关联 address、不把地址复制进 account）。
- **有效绑定需要被读路径尊重**：既然站点/组织绑定决定交易可用性，任何直联 `locations` 绕过站点绑定与有效期的读路径都与头部做法背道而驰。
- 关于「默认地点由谁维护」：头部产品未见「仅靠主档指针、不校验、不联动」的形态；Fusion 由 Site Assignments/交易控制承载，SAP 由采购组织数据承载。

### 4.3 对 D-SS-3 的候选取向（待定）

| 取向 | 内容 | 头部产品映射 | 主要代价/风险 |
|---|---|---|---|
| **取向 A**：补守卫 + 读路径走服务有效口径 | `vendor_account` 写默认指针时加守卫（`supplier_site` 类型、属于本供应商、存在 `vendor_sites` 有效绑定）；`subcontract_service` 改走 `VendorSiteService.resolve_default_site` 并校验 `effective_status == 'active'` | 与 Fusion「关系状态 + 站点绑定联合判定」一致 | 需定无效时**阻断**还是**告警**（既有无分包单据影响面） |
| **取向 B**：只补守卫、不动读路径 | 新写入受约束，历史读路径保留 | 弱于头部（Fusion 明确下单前硬校验） | 过期/未绑定的历史指针仍会被分包路径直接使用 |
| **取向 C**：默认地点下沉到 `vendor_sites` 绑定层维护并回写 | 由 `vendor_site` 的 mark-default 动作维护默认，`vendor_account` 指针只作投影/缓存 | 接近 Fusion「Site 承载交易关系」、SAP「采购组织数据承载」 | 与现规格「默认唯一真源 = `vendor_account.default_outsourcing_location_id`、禁 `vendor_site.is_default`」需先改规格口径；同步测试需覆盖 v712 之外路径 |

**待拍板的具体问题**（保持待定）：
1. 选 A / B / C；
2. 默认地点无效时，`subcontract_service` 阻断还是告警；
3. 默认指针由通用 BO 维护（补守卫）还是由 `VendorSiteService` 动作回写。

---

## §5 T4 — 绩效评估（D-SS-4）

### 5.1 头部产品事实

**员工绩效（HCM 侧，research-hcm-performance-leaders-2026-12-15.md）**

- 头部产品（Lattice / SAP SuccessFactors / Workday / 飞书 / Betterworks / Leapsome 等）普遍以「周期 + 模板 + 评审（自评/上级/360）+ 加权评分/手动覆盖 + 校准前后值 + 只读结果」为主干（§8 判断）。
- **目标周期独立于评估周期**（飞书 OKR+绩效、Leapsome automatic goal cycles 均如此，§2 第 2 条）；**目标完成率 ≠ 绩效评级**（§2 第 4 条：progress_pct 作为独立事实 + 经理评级 + 校准后有效评级）。
- 校准是独立环节：Lattice 默认开启校准组且不向员工展示分数（§1 表）；头部建议只把「校准组/前后对比报表/批量接受」等列为二期（§2 第 8 条）。
- 不要照抄：任意模板/问题库设计器、跨系统目标自动同步、营销 AI 效果数字（§2 第 9 条）。

**供应商/客户评估（采购侧）**

| 产品 | 评估建模 |
|---|---|
| SAP Ariba | SPM scorecard + KPI 库 + 调研/交易数据 + 阈值（benchmark §2） |
| Oracle Fusion | Assessments / 评分卡 / 加权总分 / 门户应答 + 风险属性 + Purchasing Hold（benchmark §2） |
| SAP S/4HANA | real-time supplier evaluation、supplier classification and segmentation（sap-workday §3、benchmark §2） |
| Coupa | PACM Relationship Scorecard（21 题 6 KPI）+ 社区 KPI（benchmark §2） |
| Ivalua | SPM 评分卡 + 评估活动（benchmark §2） |
| JAGGAER | Configurable Scorecards（质量/交付/合规/ESG）+ Development Plans；低分自动 ticket（jaggaer §7.1） |
| GEP SMART | 自定义 scorecard（定量+定性）+ action plans（benchmark §2） |
| Zycus | iPerform KPI/权重 + SCAR + MCI 行业基准（benchmark §2） |

### 5.2 共性结论（对应 SASS SS-05 / SS-08）

- **评估是对象化引擎，不是主档字段**：模板、周期、计划/评估活动、评分、结果、改进动作/行动计划分层建模；结果用于分级、风险信号、改进闭环（SCAR/Development Plan/低分自动 ticket），而不是改写主档状态。
- **员工绩效与供应商/客户评估是不同体系**：一个锚定员工与目标/校准；一个锚定供应商/客户/item 与 KPI/scorecard/改进。但二者共享「周期 + 模板 + 评分 + 审批/校准 + 只读结果」引擎模式——本平台 `evaluation_*` 以 `object_type` 复用同一引擎与 `performance_*` 分开，与头部形态一致（SASS SS-08 澄清成立）。
- **「建了引擎但未接线」在头部产品中不存在为终态**：头部要么提供菜单/入口/动作闭环，要么不作为已发布对象暴露；半接线状态会被视为产品缺陷。
- 评估结果的下游消费是划闭环的关键（JAGGAER 低分自动 ticket、Zycus SCAR、Fusion Hold），本平台 `supplier_segmentation_service` 的 `performance=None` 处正是该闭环缺口。

### 5.3 对 D-SS-4 的候选取向（待定）

| 取向 | 内容 | 头部产品映射 | 主要代价/风险 |
|---|---|---|---|
| **取向 A**：本期接线 | 补 `action_runtime`（计划/计分等）、`init_menu_permissions` 补 evaluation 3 菜单 + 权限、`supplier_segmentation_service` 消费 `evaluation_result`、新增「YAML 菜单必须登记」回归测试 | 与头部「对象化引擎 + 入口 + 结果消费闭环」一致 | 工作量最大；需界定本期接线对象范围（仅模板/计划，还是含评分/结果/动作） |
| **取向 B**：暂缓并关菜单 | 移除/隐藏 3 个菜单声明、标注「本期待接线」、`supplier_segmentation_service` 注释同步、加门禁防半接线 | 避免「已发布但空转」 | 需重新排期；已建引擎继续闲置 |
| **取向 C**（调研新增候选）：只读接线（渐进） | 先做计划/模板只读入口与 `evaluation_result` 消费，动作侧显式禁用直到二期 | 接近 HCM 头部「先主干后二期清单」（§2 第 8 条） | 需定义「只读/禁用」在 schema 与菜单层的表达方式，避免又形成新的半状态 |

**待拍板的具体问题**（保持待定）：
1. 选 A / B / C；
2. 若选 A/C：本期接线范围（模板/计划/评分/结果/动作/菜单/权限/前端路由）；
3. `evaluation_*` 是否长期只服务 supplier/customer/item，明确不合并 `performance_*`（当前 SS-08 已澄清不冲突）。

---

## §6 汇总：头部共识 vs 本平台现状（全部待定）

| 待定项 | 头部共识 | 本平台现状（详见 SASS §2） | 候选取向 | 状态 |
|---|---|---|---|---|
| D-SS-1 资格结论 | 证书事实与结论分层；结论带范围+有效期+来源流程；读方消费结论 | 证书表 `supplier_qualifications` 有写方；投影 `supplier_qualification` 无写方但被质量/员工合规当真源读 | A（双层补结论服务）/ B（读证书降级）/ C（冻结+硬门） | **待定** |
| D-SS-2 联系方式 | 渠道对象独立多值可带生效期/验证；关系/账户层角色化引用或快照；单点更新不留三份可写真源 | `contacts` / `person_contacts` / `person_profiles` 三处并存，读路径偏好不同 | A（person_contacts 唯一+contacts 快照）/ B（contacts 唯一）/ C（并存）/ D（三层分工） | **待定** |
| D-SS-3 默认地点 | 交易可用性 = 关系状态 + 站点/组织绑定 + 有效期联合判定；地点为独立 site 对象 | 默认指针无守卫；`subcontract_service` 直联 `locations` 不校验绑定与有效期 | A（守卫+读路径走服务）/ B（仅守卫）/ C（默认下沉 site 绑定层） | **待定** |
| D-SS-4 评估接线 | 对象化引擎 + 入口 + 结果消费闭环；员工绩效与客商评估分体系共享模式 | `evaluation_*` 无 `action_runtime`、菜单未登记、`performance=None` | A（本期接线）/ B（暂缓关菜单）/ C（只读渐进） | **待定** |
| D-SS-5 旧聚合根 | 主档+流程实例+结论分层，旧流程不悬空 | `supplier_lifecycle_process` 等无引用未标废弃 | A（标废弃+关 UI）/ B（删表，平台惯例不做） | **待定** |

---

## §7 资料缺口与后续验证建议

- Coupa / Workday 是否存在独立「资格结论 + 有效期」对象：既有研究标 [资料缺口]，若 D-SS-1 倾向简化方案（B/C），需补抓官方文档再确认头部是否也有「无独立资格对象」的合理先例。
- Oracle Site 的生效期字段（`EFFECTIVE_START/END_DATE`、`INACTIVE_DATE`）与站点用途（site purposes）细节来自 `research-supplier-lifecycle-landscape-2026-12-05.md` 的整理，落地前若采用取向 C 需回官方文档复核字段粒度。
- Oracle TCA 联系点（HZ_CONTACT_POINTS）与 SAP ADR6 的字段级细节本轮**未在仓库调研中找到出处，未写入结论**；若 D-SS-2 倾向取向 D，建议补抓 Oracle TCA Contact Points 与 SAP BP 地址/联系方式（ADR2/ADR6）官方文档。
- HCM 绩效头部研究为 2026-12-15 版本，未覆盖最新版本 UI 变化；本轮仅引用其共性结论，不引用厂商营销数字。
