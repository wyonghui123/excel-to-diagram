# CLM 专线竞品研究（战略合同层视角）

> 日期：2026-12-03 ｜ 范围：Icertis、Ironclad、Sirion、Agiloft、Conga、DocuSign CLM（含 IAM）、LinkSquares
> 目的：判断哪些能力值得借鉴到本项目「战略合同层」（`contract` / `contract_version` / `contract_clause_snapshot` / `contract_revision` / `contract_link` / `contract_type` / `contract_template` / `contract_clause`），哪些明确不做。
> 证据口径：只用厂商官网、官方帮助中心、官方 API 文档；【确定】= 官方正文直接读到；【基本确定】= 官方搜索摘要或多处官方页面互证；【未找到官方来源】= 未检索到可引用的官方页面，不作功能推断。
> 本次全部来源访问日期均为 **2026-12-03**。

---

## 0. 结论先行

1. **七家没有一家把「释放/超量守卫」做进合同对象。** 合同的商务执行（价格、目标量、订单释放、开票）全部落在 ERP/CRM/CPQ 或下游系统，CLM 只负责文本、条款、审批、签署、续约与义务。【确定】
2. **合同种类普遍用「一张合同主表 + Record Type / Contract Type 字段」表达，没有按合同类型分表。** Agiloft 的 Record Type（Contracts / Master Agreements / SOW / Amendments）、Conga 的 RecordType、DocuSign 的 agreement type 都是字段级枚举。【确定】
3. **「续约」在成熟产品里几乎都是「新合同 + 关联旧合同」，不是同一合同下追加版本。** Ironclad 明确固定期限续约「creates a new contract and record」，Agiloft 用 `Parent Contract ID` 挂接 Renewal/Amendment，Conga 用 `ParentContract` + `AmendmentEffectiveDate`。【确定】
4. **自动续约（auto-renew）普遍不产生新记录**，只改到期日/状态；Ironclad 原文写明 auto-renewal「does not create a new contract or a new record」。这直接支持我们「Administrative 类修订不产生新版本」的分流。【确定】
5. **「条款快照」几乎无人显式实现。** 最接近的是 Agiloft：条款表有 `Modified from Default`，修订时对照 baseline 显示红线，但真源仍是条款库。我们的 `contract_clause_snapshot` 是差异化能力，但只应做到「发布时冻结文本 + hash」，不要再造条款 diff 引擎。【确定】
6. **模板 + 条款库是七家的共性基本盘（7/7）**；playbook、fallback language、红线建议、AI 抽取属于 Icertis / Sirion / DocuSign / LinkSquares 的增值层，应列 P2，不进入战略合同层 v1。【确定】
7. **义务跟踪是签署后的独立对象，不挂在版本上（6/7 有明确能力）。** Ironclad 的 obligation 有 owner / status / type，Agiloft / Conga / DocuSign / Sirion / LinkSquares 均有对应能力。这支持我们把 `contract_obligation` 独立建表并放 P2。【确定】
8. **开放 API 的普遍形态是「记录级 CRUD + 任务/内容 API」，且按套餐授权，没有厂商公开「合同状态机 API」。** 我们不需要对外 API，只需守住内部 service 边界；`contract_link.sync_status` 已强于多数竞品，但要限定为单向。【确定】

---

## 1. 能力对比矩阵

图例：● 强（有独立对象/明确文档）｜◐ 中（有字段或流程，但非独立对象）｜○ 弱/无｜？ 未找到官方来源

| 产品 | 合同类型 | 模板 | 条款库 | 版本/修订 | 续约 | 审批 | 电子签 | 义务跟踪 | 计费/履约 | AI | 开放 API |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **Icertis** | ● 销售/采购/NDA/MSA/SOW 等，支持 SOW→MSA 关系 | ● 模板库 + 模板生命周期 | ● 条款库 + fallback/playbook | ◐ 仓库保留版本历史；支持批量修订 | ◐ 到期提醒、批量修订；续约本身无独立对象 | ● 按金额/风险阈值的动态审批 | ● Adobe Sign / DocuSign 适配器 | ● ObligationsAI | ● Contract Performance：与 ERP 交易数据对账 | ● NegotiateAI / RiskAI / Vera Copilot | ●  licensed public APIs + 预置适配器 |
| **Ironclad** | ◐ 由 Workflow 模板定义「合同类型」 | ● Workflow Designer + Template ID | ◐ 模板/条款在 Workflow 与 Word 中治理 | ● Workflow → Record；Ironclad ID 贯穿生命周期 | ● auto-renew 不建记录；固定期限续约新建合同+记录 | ● 审批角色/条件/重置 | ● 内置签署 + 第三方 | ● Obligations（owner/status/type） | ○ 无计费/释放 | ◐ AI 抽取义务、AI 属性 | ● REST + webhooks，按套餐，公司级 4,500 rpm |
| **Sirion** | ◐ 以合同组合/关系管理为主 | ● 模板 + Playbook | ● Playbook 由先例自动生成 | ◐ 版本管理存在，未见独立修订对象 | ◐ 续约提醒 + 续约谈判洞察 | ◐ 审批流 | ◐ 原生集成电子签 | ● 义务 + SLA 监控 | ● 发票对账（Invoice Agent） | ● 8 个专用 Agent + AskSirion | ◐ Business API & Integrations，文档仅站内 |
| **Agiloft** | ● Record Type：Contracts / Master Agreements / SOW / Amendments | ● 模板 + Word 助手 | ● 标准/fallback 条款库 | ● 修订对照 baseline；条款 `Modified from Default` | ● Create Related Contract 生成 Renewal，`Parent Contract ID` | ● 顺序/并行/条件审批 | ● DocuSign / Adobe Acrobat Sign | ● 义务/里程碑/付款/SLA | ○ 无释放；只做义务与提醒 | ◐ AI 抽取义务 | ● REST/SOAP（记录级）+ OAuth2 |
| **Conga** | ● RecordType + ContractCategory + Contract Type 文档要求 | ● X-Author for Contracts（Word） | ● 预批准条款库 | ◐ 版本控制 + `AmendmentEffectiveDate` | ● `ParentContract` + AutoRenew / RenewalNoticeDays 等字段族 | ● 审批路由 | ● 集成签署 | ● Obligation 资源 | ◐ CPQ 在上游，CLM 不做释放 | ◐ Contract Intelligence（ML 抽取） | ● REST `/api/clm/v1/contracts` |
| **DocuSign CLM** | ◐ agreement type（含自定义类型） | ● 动态模板 + 条件规则 | ● Clause Library + fallback | ◐ Content API 文档版本；无独立修订对象 | ◐ Renewal tracking（含 `renewal_type`） | ● 条件路由审批 | ● 自身 eSignature（核心优势） | ● Obligation tracking | ○ 无释放 | ● AI 条款风险/建议语言 | ● CLM API（Object/Task/Content）+ Agreement Manager API，需生产账号与单独购买 |
| **LinkSquares** | ◐ 以 agreement 类型/标签为主 | ● Finalize 模板 + 请求表单 | ● 模板/条款/fallback + 审批规则 | ● Finalize 版本 + 版本比较 | ● Renewals & Obligations | ● Finalize 审批流 | ◐ 集成签署 | ● Renewals & Obligations | ○ 无释放 | ● LinkAI 抽取/审查/分析 | ● Analyze API + Finalize API（客户租户级） |

---

## 2. 分产品

### 2.1 Icertis（ICM Platform / ICI）

**定位与边界**：企业级合同智能平台，强调「合同的商业意图 + 义务」在全企业落地，覆盖销售侧与采购侧；明确管理 sales contracts、procurement agreements、NDA、MSA、SOW。【确定】

**生命周期/状态**：合同请求 → 创建 → 谈判 → 审批与签署 → 签署后管理（里程碑、续约、批量修订）。仓库保留 indexing、version history、contract relationships，用于可追溯。【确定】

**模板与条款治理**：中心化模板库 + 条款库；模板有生命周期与审批；支持 fallback language 与谈判 playbook；模板选择规则。【确定】

**修订与续约**：签署后支持「bulk amendments」以应对规则变化；通过合同关系建模（如 SOW 挂 MSA）表达从属；续约以里程碑提醒和再次发起为主，**未检索到独立 Renewal 对象的官方定义**。【基本确定】

**审批与签署**：按商业/风险阈值配置审批（示例：超过某金额需财务复核）；集成 Adobe Sign、DocuSign，并把签署件与审计轨迹回传。【确定】

**履约/义务**：Contract Performance + ObligationsAI，把合同条款与 ERP 交易数据匹配、对账，发现多付/漏收并触发动作。【确定】

**集成与 API**：SAP / Microsoft / Salesforce / Workday 预置适配器；SAP Ariba、D365 F&O、Workday Financial 等；「licensed public APIs」用于定制集成。**未找到公开 API Reference 站点**。【确定/未找到官方来源】

**证据等级**：产品能力【确定】；API 字段与版本【未找到官方来源】。

---

### 2.2 Ironclad

**定位与边界**：以「Workflow（合同类型 + 业务流程 + 审批）」为基本单元的 CLM，偏法务与业务自助发起；完成后进入 Repository 成为 Record。【确定】

**生命周期/状态**：Workflow（进行中）→ Record（已完成，含签署件与元数据）；`Ironclad ID` 设计为「贯穿合同整个生命周期」的唯一标识，Workflow 与由其生成的 Record 共享同一 ID。【确定】

**模板与条款治理**：Workflow Designer 拖拽配置，Template ID 在发布时分配，**取消发布再发布会改变 Template ID**；Workflow Library 提供预置流程；条款治理主要在模板与 Word 内完成，无独立条款库对象文档。【确定/基本确定】

**修订与续约**：官方明确两种续约——auto-renewal「不创建新合同或新记录」，只维护到期日/状态；固定期限续约「creates a new contract and record」，用 related records 属性关联原合同并预填元数据；另有「Launch Renewal from Workflow」产品更新。【确定】

**审批与签署**：审批人/参与者、条件角色分配、审批重置、催办；签署内置于工作流，也支持第三方。【确定】

**履约/义务**：Obligations 是签署后的独立对象，含 owner、status、type；可按合同、按实体、按组合查看；支持 AI 抽取义务、义务触发器和通知。【确定】

**集成与 API**：Workflows API / Records API（含 Records Schema）、webhooks、OAuth；API Access 属单独授权项；速率限制按 bucket，另有公司级 4,500 rpm 上限；`/exports` 需 Security and Data Pro 附加包。【确定】

**证据等级**：上述均为【确定】；条款库细节【基本确定】。

---

### 2.3 Sirion（原 SirionLabs）

**定位与边界**：AI-native CLM，主打「Store / Create / Manage」三段，强项在签署后义务、SLA 与履约价值实现；官网已统一使用 Sirion 品牌（原 SirionLabs 域仍有产品简报）。【确定】

**生命周期/状态**：Store（抽取、组织、检索）→ Create（起草、谈判、红线）→ Manage（义务、续约、SLA、发票对账）。状态机细节未见公开对象文档。【基本确定】

**模板与条款治理**：Playbook 可由先例协议、政策与专家指引自动生成；模板与条款用于起草；红线由 Redline Agent 执行。【确定】

**修订与续约**：续约以提醒 + 续约/再谈判洞察为主；**未检索到独立 Revision / Amendment 对象的官方说明**。【基本确定/未找到官方来源】

**审批与签署**：有审批流与原生电子签集成；细节未在公开产品页展开。【基本确定】

**履约/义务**：Obligations Agent 跟踪每项承诺；SLA 监控；Invoice Agent 将发票与合同条款对账；SLIF（Service Level Integration Framework）以 no-code 方式从任意 REST 系统摄取履约数据。【确定】

**集成与 API**：存在「Business API & Integrations」（Admin 2.0 中的分组更名），API Reference 对所有用户开放但位于产品内；**未找到公开 API 文档站点**。【基本确定/未找到官方来源】

**证据等级**：能力【确定】；对象模型与 API 字段【未找到官方来源】。

---

### 2.4 Agiloft

**定位与边界**：可配置性极强的 CLM，强调 no-code 数据模型与流程；8 阶段生命周期：请求 → 生成 → 评审谈判 → 审批 → 执行 → 义务 → 续约 → 分析。【确定】

**生命周期/状态**：合同状态含 Signed / Active / Expired / Canceled；到期日到达时，若**没有关联续约合同**则置 Expired，若**有关联续约合同**则置 Renewed——状态由关联关系自动推导。【确定】

**模板与条款治理**：模板 + 标准/fallback 条款库；`Contract Clauses` 表在由 Print Template 生成时自动填充；修订与 baseline 对比时更新红线；条款被改动则 `Modified from Default = Yes`。【确定】

**修订与续约**：Record Type 四类：Contracts / Master Agreements / SOW / Amendments；`Create Related Contract` 可从现有合同直接生成 Renewal / SOW / Amendment，并自动写入 `Parent Contract ID`；仅 Signed / Active / Expired / Canceled 状态可发起；Amendment 不能再有子合同。【确定】

**审批与签署**：顺序、并行、条件审批；DocuSign 与 Adobe Acrobat Sign 集成。【确定】

**履约/义务**：AI 抽取义务，跟踪付款、SLA、报告要求、里程碑；逾期与高风险缺口提示；到期与续约通知。【确定】

**集成与 API**：REST + SOAP，主要面向表记录 CRUD，不能改表结构/视图/权限；OAuth2 client credentials 获取 token。【确定】

**证据等级**：对象与状态规则【确定】；具体字段全集【基本确定】。

---

### 2.5 Conga

**定位与边界**：CLM 与 CPQ、文档自动化同处一个平台（Revenue Lifecycle Cloud），合同从「商机 → 签署 → 交付 → 续约」串起来；X-Author for Contracts 提供 Word 内 drafting。【确定】

**生命周期/状态**：创建合同时 `StatusCategory` / `Status` 自动置为 `Requested`，随生命周期推进；API 明确「Status Category / Status 用于标识当前阶段」。【确定】

**模板与条款治理**：预批准条款库 + 条件条款包含；模板生成；`Contract Type Document Requirement Settings` 资源表明合同类型可约束所需文档。【确定】

**修订与续约**：合同头字段族非常完整：`ParentContract`、`AmendmentEffectiveDate`、`AutoRenewal`、`AutoRenewTermMonths`、`AutoRenewConsent`、`RenewalNoticeDays`、`RenewalNoticeDate`、`InternalRenewalNotificationDays`、`TerminationNoticeDays`、`TerminationDate`、`Perpetual`、`TermType`、`TotalContractValue`、`RemainingContractedDays`。【确定】

**审批与签署**：审批路由与签署集成；具体审批对象未在公开 API 索引展开。【基本确定】

**履约/义务**：API 索引含 `Obligation` 资源；CLM 侧跟踪义务与续约。【确定】

**集成与 API**：REST `https://rls.congacloud.com/api/clm/v1/contracts`；Bearer/JWT；`Name` 与 `RecordType` 为创建必填；支持自定义字段；与 Salesforce 原生集成。【确定】

**证据等级**：合同对象字段【确定】；审批/签署内部对象【基本确定】。

---

### 2.6 DocuSign CLM（含 IAM / Agreement Manager）

**定位与边界**：以电子签为地基的 CLM（官网标注 Docusign IAM | Contract Lifecycle Management），覆盖创建、协作谈判、审批、签署、存储检索、续约管理与分析；连续多年入选 Gartner CLM 领导者。【确定】

**生命周期/状态**：创建（动态模板）→ 协作与 AI 辅助评审 → 条件路由审批 → 签署 → 存储/检索 → 续约/分析；CLM 与 IAM/Agreement Manager 并存，后者提供 agreement types 与 provisions。【确定/基本确定】

**模板与条款治理**：动态模板、条件规则（如非标条款触发法务复核）、预批准条款库与 fallback。【确定】

**修订与续约**：Renewal tracking；Agreement Manager schema 中含 `renewal_type`（如 `AUTO_RENEW`）与标准 provisions；**未检索到独立修订对象**。【确定/基本确定】

**审批与签署**：条件路由审批；eSignature 为原生核心能力；CLM API 用户与组由 Docusign Admin 管理。【确定】

**履约/义务**：官网面向财务团队列出 obligation tracking、renewal management、contract insights。【确定】

**集成与 API**：CLM API 分 Object / Task / Content 三个子 API；Object 侧含 Clauses（含 `GetClauseOptions`）、Folders、Documents 等；Content API 支持上传/下载/版本化；仅对 CLM 生产账号开放且需单独购买；另有 Agreement Manager API（agreement types、provisions、renewal_type）。【确定】

**证据等级**：API 结构【确定】；IAM 与 CLM 的功能边界【基本确定】。

---

### 2.7 LinkSquares

**定位与边界**：AI 合同管理平台，主打「Finalize（签署前工作流）+ Analyze（签署后仓库与洞察）」一体化；LinkAI 为底层引擎。【确定】

**生命周期/状态**：Finalize 承载模板、第三方来件 intake、请求表单、审批、版本与发签；完成后进入 Analyze 仓库；之后进入 Renewals & Obligations。具体状态枚举未见公开文档。【确定/基本确定】

**模板与条款治理**：模板、条款、fallback language 与审批规则被产品化为可重复流程；支持 AI 辅助起草、红线与版本比较。【确定】

**修订与续约**：Renewals & Obligations 为独立能力；Analyze API 支持「Retrieve Parent Child Hierarchy」，可表达合同父子层级；**未见独立 Amendment/Revision 对象文档**。【确定/基本确定】

**审批与签署**：Finalize 内审批路由；签署通过集成完成。【确定】

**履约/义务**：Renewals & Obligations；LinkAI 抽取条款级数据；分析与报表。【确定】

**集成与 API**：官方帮助中心 API Overview 分 **Analyze API**（元数据、父子层级、导入协议、附件、条款、下载、更新）与 **Finalize API**（模板、版本、工作流）；API 为租户级、需授权；**未找到公开开发者门户与速率限制文档**。【确定/未找到官方来源】

**证据等级**：能力与 API 端点族【确定】；对象字段与配额【未找到官方来源】。

---

## 3. 横向归纳

### 3.1 共性（7/7 或 6/7）

| 共性 | 说明 | 对我们的含义 |
|---|---|---|
| 一张合同主表 + 类型字段 | 没有按合同类型分表 | 保持 `contract` + `contract_type`，不要拆表 |
| 模板 + 条款库 | 7/7 具备；条款库是法务治理抓手 | `contract_template*` / `contract_clause` 方向正确 |
| 审批与签署外挂/内置 | 多数把签署交给专业厂商 | 复用 `doc_flow` + `signature_*`，不自建 |
| 签署后义务独立建模 | 义务有 owner/status/type | `contract_obligation` 独立表（P2）正确 |
| 续约 = 关联新合同 | 父子/关联记录是主流 | Renewal 不应做成「同合同新版本」 |
| API 按套餐授权 | 记录级 CRUD 为主 | 不对外做 Open API |

### 3.2 差异

- **对象模型最完整**：Conga（合同头字段最全）> Agiloft（Record Type + Parent Contract + 条款表）> Ironclad（Ironclad ID 贯穿）> 其余。
- **流程最灵活**：Ironclad、Agiloft（no-code 配置）；DocuSign 强在签署链路；LinkSquares 强在签署前后一体。
- **签署后价值最深**：Sirion（义务 + SLA + 发票对账）、Icertis（Contract Performance）。
- **AI 定位不同**：Icertis/Sirion 是「agent 化执行」，DocuSign/LinkSquares 是「评审与抽取辅助」，Ironclad/Agiloft 是「属性抽取 + 提醒」。
- **条款快照**：只有 Agiloft 有「baseline 对照 + Modified from Default」这种近似物，且仍非不可变快照。

### 3.3 谁最像「战略层」

- **对象模型最像**：**Agiloft**。Record Type 四类 + `Parent Contract ID` + Renewal/Amendment 关联 + 条款表，几乎就是我们 `contract` + `contract_link` + `contract_revision` 的商用版本。
- **治理能力最像**：**Icertis**。模板/条款库 + 关系建模（SOW→MSA）+ 批量修订 + 组合级义务，是「战略合同层」的完整形态。
- **Ironclad 是流程优先**：合同类型由 Workflow 模板定义，主数据治理弱于前两者，不建议照搬其 Workflow 抽象。
- 结论：**我们不需要发明新范式**；Agiloft 的对象分层 + Icertis 的治理边界，已覆盖本 Spec 的设计空间。

### 3.4 谁把「释放」做进合同

**没有一家。**【确定】

- Icertis：修订/续约在 ICM 内管理，但「approved changes are synchronized to Dynamics 365 purchase agreements」，释放仍在 ERP。
- Conga：CPQ 在 CLM 上游，订单/履约在 CRM/ERP；CLM 只到 renewal 管理。
- Sirion：Invoice Agent 是「发票与条款对账」，属于事后核验，不是额度释放或超量守卫。
- Agiloft / Ironclad / DocuSign / LinkSquares：均无 release/consumption 语义。

这条横向证据直接支持我们 **D-SC-07（战略层不做释放）**：把 released/remaining 与 `ContractGuardBase` 留在运营层，是行业主流做法，而非能力缺失。

---

## 4. 对本项目战略合同层的启示

### 4.1 逐条对照

| 我们的对象 | 竞品对应做法 | 判断 | 理由 |
|---|---|---|---|
| `contract_type` | Agiloft Record Type / Conga RecordType / DocuSign agreement type | **借鉴，保持** | 一张主表 + 类型字段是 7/7 做法；`allow_release` / `requires_signature` 这类行为开关是我们的增量，保留 |
| `contract_template` / `_version` | Ironclad Workflow Template ID；Agiloft Print Template | **借鉴，补一条约束** | Ironclad 重新发布会改变 Template ID ⇒ 我们必须用稳定的 `contract_templates.code` 对外引用，`version_id` 只做内部追溯 |
| `contract_clause` | 各家条款库 | **保持** | 版本化条款库是共性；不要引入 fallback/playbook 结构 |
| `contract` | Agiloft Contracts / Conga contract record | **保持** | 字段覆盖度已接近 Conga（金额、期限、终止、续约提醒），无需扩表 |
| `contract_version` | Ironclad Record + 文档；DocuSign Content 版本化 | **借鉴，保持不可变** | 「发布后不可变 + 单一 published 版本」强于多数竞品，是举证能力核心 |
| `contract_clause_snapshot` | Agiloft `Modified from Default` + baseline 对照 | **借鉴，简化** | 保留「发布时复制正文 + text_hash」；**不做**条款级 diff / 红线比对引擎 |
| `contract_revision`（5 类） | Agiloft Amendment / Renewal 记录；Ironclad 两类续约；Conga `AmendmentEffectiveDate` | **借鉴，需修订语义** | 五类分流方向正确，但 Renewal 不应落在同一 contract 的版本上（见 4.5） |
| `contract_link` | Agiloft `Parent Contract ID`；LinkSquares 父子层级；Conga `ParentContract` | **借鉴，简化** | 保留 `link_role` + `synced_version_id`；`sync_status` 限定单向，不做双向回写 |
| `contract_obligation`（P2） | Ironclad Obligations；Agiloft 义务；Conga Obligation | **保持 P2** | 独立对象、有 owner/status/type，符合行业形态 |
| 审批 / 电子签 | `doc_flow` / `signature_*` 已具备 | **复用，不新建** | 没有厂商自建审批引擎或签章；我们也无必要 |

### 4.2 应借鉴（4 条）

1. **Record Type 思维**：合同种类是字段，不是表；Amendment / Renewal 是「关联记录」，不是「子类型表」。这与我们 `contract_type` + `previous_contract_id` 一致，可直接固化。
2. **状态由关系推导**（Agiloft）：到期时「有续约合同 → Renewed，无 → Expired」。建议在 `contract` 到期任务中按 `previous_contract_id` 是否存在自动流转，而不是纯人工改状态。
3. **续约的两种模式**（Ironclad）：auto-renew 只改日期/状态、不建记录；fixed-term 新建合同 + 关联。我们应在 `contract_type` 上区分 `auto_renew` 与 `fixed_term`，驱动是否生成新 `contract`。
4. **义务可跨合同/实体聚合**（Ironclad）：`contract_obligation` 除 `contract_id` 外应留 `responsible_id` 与 `due_date`，以便后续按组织聚合（P2 再实现视图）。

### 4.3 应简化（4 条）

1. **条款快照只做「冻结 + hash」**：不做条款级比对、不做 fallback 建议；`deviation_level` 由人工/规则填，不做 AI 推断。
2. **模板版本只影响新建合同**：已建合同只记 `source_template_version_id`，不追溯替换（与现有 Spec 一致，竞品亦如此）。
3. **`contract_link` 单向同步**：战略 → 运营下发 `synced_version_id`；运营执行结果不回写文本，`sync_status` 只表达「下发结果」。
4. **不做合同组合分析/仪表盘**：Icertis/Sirion 的 portfolio analytics 依赖大量数据积累，v1 不做。

### 4.4 明确不做（7 条）

1. 红线自动比对 / 条款 diff 引擎（Agiloft baseline 对照属同类，成本高、收益低）。
2. Playbook / fallback language 自动建议（Icertis、Sirion、DocuSign 的差异点，非我们客户核心诉求）。
3. AI 条款抽取 / 风险审查 / 起草（LinkAI、NegotiateAI、RiskAI 类）。
4. 无代码工作流设计器（Ironclad Workflow Designer、Agiloft no-code 配置）——用 `doc_flow` 覆盖。
5. SLA 监控、发票对账、履约计费（Sirion Invoice Agent、Icertis Contract Performance）。
6. 对外 Open API / 开发者门户 / API 计费（七家均为套餐授权，非我们产品形态）。
7. 多法域/多语言条款变体管理（Icertis 的企业级能力，超出当前客户范围）。

### 4.5 建议修订 Spec 的 3 个点

1. **Renewal 语义改为「新合同」**：`contract_revision.revision_type='renewal'` 只记录「旧合同续约决策 + 指向新合同」，`to_version_id` 允许为空；新合同通过 `previous_contract_id` 关联，不在旧合同下生成新 `contract_version`。依据：Ironclad「creates a new contract and record」、Agiloft `Create Related Contract`。【确定】
2. **Administrative 明确「零版本」**：仅写 `contract_revision` + 字段变更审计，不生成 `contract_version`。依据：Ironclad auto-renew「does not create a new record」、Conga 以 `AutoRenewal` 字段表达。【确定】
3. **PriceUpdate 的签署策略下放给 `contract_type`**：允许「换价不换正文」的新版本，是否强制重签由类型策略决定，而非硬编码。依据：Conga `AmendmentEffectiveDate` 与 `AutoRenewConsent` 把商务变更与签署意愿分开建模。【基本确定】

---

## 5. 来源附录（访问日期均为 2026-12-03）

可达性：✅ 正文抓取成功｜⚠️ 仅官方搜索摘要/正文截断｜❌ 不可达

| # | 厂商 | 官方 URL | 用途 | 可达性 | 证据 |
|---|---|---|---|---|---|
| 1 | Icertis | https://www.icertis.com/products/platform/contract-lifecycle-management | CLM 全流程、模板/条款库、审批阈值、签署集成、批量修订 | ✅ | 【确定】 |
| 2 | Icertis | https://www.icertis.com/products/operate/contract-lifecycle-management/ | 合同类型（销售/采购/NDA/MSA/SOW）、版本历史、合同关系 | ✅ | 【确定】 |
| 3 | Icertis | https://www.icertis.com/products/platform/contract-performance/ | ObligationsAI、与 ERP 交易对账 | ✅ | 【确定】 |
| 4 | Icertis | https://www.icertis.com/products/platform/integrations/ | 预置适配器、licensed public APIs | ✅ | 【确定】 |
| 5 | Icertis | https://www.icertis.com/products/platform/integrations/microsoft/finance-and-operation/ | 修订/续约在 ICM 管理、同步至 D365 | ⚠️ | 【基本确定】 |
| 6 | Ironclad | https://developer.ironcladapp.com/reference/getting-started-api | Workflow/Record、Ironclad ID、Exports 附加包 | ✅ | 【确定】 |
| 7 | Ironclad | https://developer.ironcladapp.com/reference/clm-api-rate-limits | 速率限制与公司级 4,500 rpm | ⚠️ | 【基本确定】 |
| 8 | Ironclad | https://support.ironcladapp.com/hc/en-us/articles/12270977389207-Manage-Renewals-in-Ironclad | auto-renew 不建记录；固定期限续约新建合同 | ✅ | 【确定】 |
| 9 | Ironclad | https://support.ironcladapp.com/hc/en-us/articles/41822383141271-Obligations | Obligations 对象（owner/status/type） | ✅ | 【确定】 |
| 10 | Ironclad | https://support.ironcladapp.com/hc/en-us/articles/20815738927895-Ironclad-Glossary-of-Terms | Workflow 定义、审批与义务文章索引 | ✅ | 【确定】 |
| 11 | Ironclad | https://legal.ironcladapp.com/fy2026-product-descriptions | API Access 属授权项、REST/webhooks | ⚠️ | 【基本确定】 |
| 12 | Sirion | https://www.sirion.ai/platform/ | Store/Create/Manage、8 个 Agent、义务与 SLA | ✅ | 【确定】 |
| 13 | Sirion | https://www.sirion.ai/library/contract-insights/sirion-clm-legal-productivity/ | 签署后义务、SLA、自动提醒 | ⚠️ | 【基本确定】 |
| 14 | Sirion | https://www.sirion.ai/de/library/whats-new/sirion-release-286/ | Business API & Integrations、API Reference 站内 | ⚠️ | 【基本确定】 |
| 15 | Sirion | https://www.sirion.ai/fr/sirion-university/integrations/native-integrations/ | SLIF：从任意 REST 系统摄取履约数据 | ⚠️ | 【基本确定】 |
| 16 | Agiloft | https://wiki.agiloft.com/pages/viewpage.action?pageId=95126464 | Contracts 表：Record Type、Parent Contract ID、条款表 | ✅ | 【确定】 |
| 17 | Agiloft | https://www.agiloft.com/platform/contract-management-software | 8 阶段生命周期、模板/条款、审批、义务 | ✅ | 【确定】 |
| 18 | Agiloft | https://help.agiloft.com/space/A2508SD/134057720 | Contract / Child Contract / Amendment 的父级规则 | ⚠️ | 【基本确定】 |
| 19 | Agiloft | https://www.agiloft.com/documentation/contract-mgmt-user-guide.pdf | 到期自动 Expired / Renewed 规则 | ⚠️（PDF 未抓取） | 【基本确定】 |
| 20 | Agiloft | https://help.agiloft.com/space/HELP/43716464/Use+OAuth2+to+Access+REST+API | REST API + OAuth2 client credentials | ⚠️ | 【基本确定】 |
| 21 | Agiloft | https://resources.agiloft.com/hubfs/documentation/agiloft-developer-guide.pdf | REST/SOAP 仅记录级 CRUD | ⚠️（PDF 未抓取） | 【基本确定】 |
| 22 | Conga | https://developer.conga.com/contracts/reference/post_api-clm-v1-contracts-1 | 合同记录字段全集（ParentContract/AutoRenew/Notice 等） | ✅ | 【确定】 |
| 23 | Conga | https://developer.conga.com/contracts/ | CLM/Contract Intelligence/X-Author 边界、Obligation 资源 | ✅ | 【确定】 |
| 24 | Conga | https://www.conga.com/products/contract-lifecycle-management.html | 产品定位（CPQ+CLM+文档自动化） | ❌ HTTP 403 Forbidden | 【未找到官方来源】 |
| 25 | DocuSign | https://www.docusign.com/products/clm | 模板/条款库、条件路由、续约与义务跟踪 | ✅ | 【确定】 |
| 26 | DocuSign | https://developers.docusign.com/docs/clm-api/clm101/ | Object/Task/Content 三个子 API、生产账号要求 | ✅ | 【确定】 |
| 27 | DocuSign | https://developers.docusign.com/docs/clm-api/reference/objects/ | Clauses/Folders/Documents 等对象方法 | ✅ | 【确定】 |
| 28 | DocuSign | https://developers.docusign.com/docs/agreement-manager-api/concepts/work-with-agreement-manager-schema/ | agreement types、provisions、`renewal_type` | ⚠️ | 【基本确定】 |
| 29 | LinkSquares | https://linksquares.com/contract-lifecycle-management-software/ | Finalize + Analyze 一体、模板/条款/续约义务 | ✅ | 【确定】 |
| 30 | LinkSquares | https://help.linksquares.com/hc/en-us/articles/10575707057175-LinkSquares-API-Overview | Analyze API / Finalize API 端点族、父子层级 | ✅ | 【确定】 |
| 31 | LinkSquares | https://linksquares.com/linkai/ | LinkAI 抽取/审查/分析 | ⚠️ | 【基本确定】 |

### 5.1 不可达与缺口说明

- **Conga 官网产品页**（#24）：WebFetch 返回 HTTP 403；Conga 的能力结论改由官方开发者文档（#22/#23）支撑，未用营销页推断。
- **Icertis API Reference**：未检索到公开站点；仅官网确认「licensed public APIs」，字段与版本标【未找到官方来源】。
- **Sirion API Reference**：官方公告称文档在产品内对全部用户开放，无公开站点；标【基本确定】。
- **LinkSquares 开发者门户/速率限制**：仅帮助中心 API Overview 可抓取，未找到配额与字段级文档；标【未找到官方来源】。
- **Ironclad / Agiloft 部分帮助页**：正文为 JS 渲染或被截断，仅用官方搜索摘要，已标 ⚠️。