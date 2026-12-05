# 采购/ERP 套件合同能力竞品调研（6 家）

> 调研日期：2026-12-03｜ 范围：Coupa、Ivalua、GEP SMART、JAGGAER、Zycus、Workday（Supplier Contracts / Strategic Sourcing）
> 目的：为「战略合同层」（`contract` / `contract_version` / `contract_clause_snapshot` / `contract_revision` / `contract_link` / 合同主数据）判断**该借什么、该简化什么、明确不做什么**
> 方法：仅用厂商官网产品页、官方文档/帮助中心、官方 API 文档；未取得官方证据的条目标注【未找到官方来源】，不作推测性字段或功能命名
> 证据等级：【确定】= 官方文档/API 明确写出；【基本确定】= 官方产品页明确提及但无实现细节；【未找到官方来源】= 公开官方渠道未覆盖

---

## 0. 结论先行

1. **市场主流是「一个合同对象通吃」**：Coupa、Ivalua、GEP、JAGGAER、Zycus 都把条款、价格、PO 释放放在同一合同记录上（Coupa 的 `/contracts` 同时含法律文本与 `object-line`、`contract_terms`、`order-window`）。【确定】我们坚持「战略层 / 运营层」两层，是少数派，但方向正确。
2. **唯一与我们结构同构的是 Workday**：Strategic Sourcing 管文本/谈判/修订，Procurement 的 Supplier Contract 管行、价格、PO/发票校验，两者通过 CLM 集成同步，且**只同步 header，line 与付款条款在 Procurement 侧维护**。【确定】这直接验证了 `contract_link` 的必要性，也给出了「同步范围必须显式」的教训。
3. **「合同释放」只有少数做成原生**：Coupa 有 order window、`stop-spend-based-on-max-value`、`strict-invoicing-rules`；Workday 有 supplier contract line + PO/发票金额与日期上限；Zycus 有 PO 价格校验与超差拦截。GEP/JAGGAER/Ivalua 更多是「合同价 + 合规报表 + ERP 执行」。【确定/基本确定】
4. **条款库 ≠ 商务条款**：Coupa 的 Contract Terms API 实际是**阶梯价/总量/总额承诺**（`PerOrderContractTerm` / `TotalQtyContractTerm` / `TotalAmtContractTerm`），法律条款库只存在于 CLM 的 Word 插件中、无公开 API。【确定】我们的 `contract_clause_snapshot` 必须只装法律条款，不能把价格/量装进去。
5. **没有厂商公开承诺「发布后不可变版本 + 条款文本快照」**：Workday 用「修订记录 + Amendments 页签」保留历史版本，JAGGAER 强调 amendment 生效后旧条款不再显示为现行；但都没到「文本级不可变快照 + 哈希举证」。【确定/基本确定】这是我们的差异化，可保留但不要过度工程化。
6. **五类修订是我们的本地化创新**：厂商普遍只有 amendment / termination / renewal 三类动作，**没有把 PriceUpdate 单列**；Coupa 甚至把续约做成合同属性（`no-of-renewals`、`renewal-length`）而非修订单。【确定】建议保留五类，但 Administrative 与 PriceUpdate 均**不产出版本**（与我们的 S-04 一致）。
7. **合同类型即行为开关，是行业通行做法**：Workday 的 supplier contract type 直接携带「是否允许目录、是否排程 PO、是否自动续约、是否收货、是否多供应商」等行为位；Coupa 的 contract type 只是标签 + 自定义字段。【确定】我们的 `contract_type` 应只承载治理位（`allow_release` / `requires_signature` / 强制条款），**不要**下沉价格与释放行为。
8. **不该做**：AI 条款抽取/红线比对、Word 在线协同、批量修订代理、义务（obligation）跟踪、合同层级树、多供应商/寄售/租赁合同类型——这些是 CLM 套件的护城河，不是 B2B 订单平台的核心价值。

---

## 1. 能力对比矩阵

> ● = 官方文档明确原生能力；◐ = 官方页面提及但无实现细节/需配置；○ = 依赖 ERP/第三方；— = 非独立能力；？ = 未找到官方来源

| 产品 | 合同类型 | 模板 | 条款库 | 版本/修订 | 续约 | 审批 | 电子签 | 供应商合规 | 合同→PO 释放 | 发票/计费 | AI | 开放 API |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Coupa** | ● | ● | ● | ◐ | ● | ● | ● | ● | ● | ● | ● | ● |
| **Ivalua** | ● | ● | ● | ◐ | ● | ● | ● | ● | ◐ | ● | ● | ？ |
| **GEP SMART** | ● | ● | ● | ● | ● | ● | ● | ◐ | ◐ | ● | ● | ？ |
| **JAGGAER** | ● | ● | ● | ● | ● | ● | ● | ◐ | ◐ | ◐ | ● | ◐ |
| **Zycus** | ● | ● | ● | ◐ | ● | ● | ● | ◐ | ◐ | ◐ | ● | ？ |
| **Workday** | ● | ● | ？ | ● | ● | ● | ● | ？ | ● | ● | ◐ | ◐ |

关键读法：

- 「合同→PO 释放」一列只有 Coupa / Workday / Zycus 达到 ●，其余是「合同价 + 报表 + ERP 执行」。
- 「条款库」Workday 在 Strategic Sourcing 文档中未出现 clause library（CLM 侧未取得公开文档），故标 ？。
- 「开放 API」只有 Coupa 有完整的公开 REST 资源文档；Workday 有文档化集成但合同字段级 API 未公开。

---

## 2. 分产品分析

### 2.1 Coupa（Source-to-Contract + Procure-to-Pay）

**定位与边界**【确定】
Coupa 把 CLM 作为 S2P 套件内的一个模块，合同对象同时服务法务与采购：`/api/contracts` 同时暴露法律文本动作（`check_out` / `check_in` / `legal_agreement` / `ccc_signature_created` / `withdraw_signatures`）与采购执行字段（`object-line`、`contract-terms`、`order-window`、`strict-invoicing-rules`）。官方产品页明确「Connect contracts with sourcing & purchasing」：寻源中标数据推送合同，合同直接进入采购，发票按合同价校验。

**合同生命周期**【确定】
状态由 `status` 承载，公开动作覆盖：创建 → `submit_for_approval` → `create_published` / `update_published` → `complete`。`publish` 与 `complete` 分离；已发布合同可直接更新，但需启用 Contract Hierarchy；未启用 CLM Standard 时走 contract revisions。合同有 `parent` / `master-contract`，支持主合同—子合同层级。

**条款/模板治理**【确定】
- 模板：`/contracts/templates` 只提供 GET（`index` / `show`），模板在 UI 维护；字段含 `authoring-method`（`msword` / `msword_and_online`）、`contract_types`、`hierarchy-type`、`content-groups`（按内容组限制可见性）、`template-generator-id`。
- 条款：法律条款库在 Word 插件内（产品页描述），**无公开 API**；API 里的 `contract_terms` 是商务条款：`contract-term-type` = `PerOrderContractTerm` / `TotalQtyContractTerm` / `TotalAmtContractTerm`，最多 20 档 `tier-N-disc-pct` / `tier-N-upper-bound`。
- 我们的启示：把「法律条款」与「商务阶梯价」彻底分表，后者归运营合同。

**修订/续约**【确定】
续约是合同属性而非修订单：`no-of-renewals`（1..100）、`renewal-length-value/unit`、`auto-extend-end-date-for-renewal`、`length-of-notice-value/unit`。`amended-contract-type` 标记修订后类型。没有公开的「条款快照」或「不可变版本号」字段。

**合同到采购执行**【确定】
`order-window-tz`、`schedule`（Order Window）、`requisition-message`、`po-message`、`stop-spend-based-on-max-value`、`strict-invoicing-rules`、`preferred`、`max-commit` / `min-commit`。产品页补充：合同价直接出现在 guided buying，发票对 PO 与合同价自动校验。这是六家中最完整的「原生释放」。

**供应商合规**【确定】
产品页：供应商风险画像驱动条款建议；合同管理与供应商风险管理同页联动，共享风险与绩效数据。

**集成与 API**【确定】
Coupa Core API 覆盖 contracts、templates、contract terms、contract types、object lines、rate cards；另有 CSV/SFTP 合同导入（需 CLM 模块）。API 文档为服务端渲染，可直接抓取。

**证据等级**：整体【确定】；条款库无公开 API 为【确定】的「不存在证据」，不等于无能力。

---

### 2.2 Ivalua（CLM）

**定位与边界**【确定】
Ivalua 将 CLM 放在 Source-to-Contract 下，强调「合同是可检索、可执行的数据」，并把合同与寻源、供应商、P2P、AP 自动化并列在同一平台。

**合同生命周期**【确定】
官方页面覆盖：请求 → 起草 → 谈判 → 审批 → 电子签 → 执行 → 续约；Contract 360 汇总条款、版本、义务、文档、干系人、风险、价格与绩效。

**条款/模板治理**【确定】
预批准模板 + 条款库；AI 辅助起草、条款分类、风险评估、fallback；支持条款相似度比对与推荐合规语言。模板与条款的版本管理体现在「版本历史」中，但未公开数据模型。

**修订/续约**【确定】
「从创建到续约」全周期；续约提醒与合同健康度看板；审计追踪与版本历史用于合规举证。没有公开的修订分类法。

**合同到采购执行**【基本确定】
官方页面称「Bridge contract and purchase execution, ensuring every order and invoice complies with agreed upon terms」，并同步 sourcing / supplier / orders / invoices / spend 指标；但未公开 PO 行级校验或 order window 机制，故降为 ◐。

**供应商合规**【确定】
合同与供应商主数据同一视图；合同级与供应商级风险评分、预警、纠正动作。

**集成与 API**【未找到官方来源】
未检索到公开的 Ivalua 合同 API 文档或开发者门户。

**证据等级**：产品能力【确定】；API 与实现细节【未找到官方来源】。

---

### 2.3 GEP SMART（现官网并行使用 GEP Quantum Intelligence 品牌）

**定位与边界**【确定】
GEP SMART 合同管理是统一 S2P 平台的一部分，官方强调「eContract 原生存在于更大的采购平台」，因此合同合规可贯穿采购周期。

**合同生命周期**【确定】
请求 → 协作起草（Word 集成、check-out/check-in、红线、并排比较）→ 审批路由 → 数字签名 → 执行/续约/重招标；合同仓库集中存储，支持从既有 ERP/CLM 迁移。

**条款/模板治理**【确定】
预批准条款库、合同变量、复制既有合同；Quantum 页面称模板库可复制并用合同变量定制，编辑内容以新版本保存。审计追踪与版本控制、非破坏性编辑。强制条款/playbook 的发布门禁未在官方页明确。

**修订/续约**【确定】
可配置自动提醒覆盖合同评审、续约、重招标；版本控制与完整审计日志。无公开的修订类型划分或不可变版本承诺。

**合同到采购执行**【确定】
官方 FAQ：支持 purchase order tracking against contracts，并报告合同与发票之间的价格差异；合同利用率与合规报表按用户自定义属性统计。未公开 order window 或释放守卫机制，故矩阵标 ◐。

**供应商合规**【基本确定】
与 supplier management / onboarding 同平台；合同页只作联动描述，未给出合规证件或保险到期的具体能力。

**集成与 API**【基本确定】
官方 FAQ：可与 ERP/CLM 建「custom-configured interface」自动回传合同；不是自助式公开 API，故矩阵标 ？。

**证据等级**：合同功能【确定】；API 与释放机制【未找到官方来源】。

---

### 2.4 JAGGAER（JAGGAER One Contract Management）

**定位与边界**【确定】
JAGGAER One 将 Contract Management 与 Sourcing、P2P、Supplier Intelligence 放在同一数据层；官方 S2P 页明确「decisions made in sourcing enforce automatically in purchasing」。

**合同生命周期**【确定】
起草 → 谈判（Word 插件）→ 阶段门审批 → 电子签 → 执行 → 续约/义务实现；合同库支持全文检索、元数据过滤、AI 关键条款抽取。

**条款/模板治理**【确定】
按地区/业务单元/合同类型维护预批准条款与模板，法务拥有、业务可用，官方称 80% 条款可复用；JAI 支持条款比对（偏离分级、fallback 按使用率与接受率排序）与第三方纸张分析。

**修订/续约**【确定】
义务与续约日期全程跟踪、自动提醒、避免自动展期；amendment 生效后**被取代条款不再显示为现行**（官方 JAI 页明确）。Word 内提供版本控制与审批。未见「不可变版本 + 文本哈希」表述。

**合同到采购执行**【基本确定】
S2P 页面称同一数据层使寻源决策在采购中自动生效；另有 GPO 合同合规与支出控制描述。但未公开 PO 行级释放或 order window 字段，故矩阵标 ◐。

**供应商合规**【基本确定】
首页提及供应商准入与文档化 onboarding、供应商智能；合同页未展开合规证件/保险维度。

**集成与 API**【基本确定】
西班牙语产品页提到「robust web services integration」集中元数据与里程碑；未检索到公开 API 参考。

**证据等级**：合同与 AI 能力【确定】；API 与释放机制【基本确定/未找到官方来源】。

---

### 2.5 Zycus（iContract）

**定位与边界**【确定】
Zycus CLM 以「签后不失守」为主张：从 playbook 起草、逐条风险审查、签后义务与续约跟踪；同时隶属 Zycus S2P 套件，与 iProcurement、iSupplier 联动。

**合同生命周期**【确定】
Merlin Intake 请求 → 起草（模板 + 条款库）→ 风险审查/红线 → 审批路由 → 电子签 → 签署 → 义务与续约跟踪。官方页面展示「模板版本 6」「38 条条款、24 个字段自动填充」「18 项义务、1 个续约日」。

**条款/模板治理**【确定】
条款库 + playbook + fallback；偏离按高/中/低风险标注（如无限责任 vs 12 个月费用上限）；模板版本化（页面示例为 version 6）。

**修订/续约**【基本确定】
续约日期、通知窗口、义务跟踪为明确能力；是否以「修订单」建模未公开。

**合同到采购执行**【基本确定】
官方对比页明确：PO 创建时按现行合同校验供应商在批准名单、单价在容差内、数量在承诺结构内；超差直接阻断并告警。官方 P2P 页补充：请购在生成 PO 前校验合同价与预算。矩阵据此标 ◐（有明确校验与阻断语义，但仅见营销页，无实现文档），证据为「基本确定」。

**供应商合规**【基本确定】
策略路由示例含「Supplier active in master data」；与 iSupplier 联动。合规证件维度未公开。

**集成与 API**【未找到官方来源】
未检索到公开的 Zycus 合同 API 或开发者文档。

**证据等级**：CLM 功能【确定】；PO 校验为【基本确定】；API 为【未找到官方来源】。

---

### 2.6 Workday（Strategic Sourcing Contracts / Supplier Contracts / CLM）

**定位与边界**【确定】
Workday 明确分成三层：
- **Strategic Sourcing Contracts**：文本、模板、谈判、修订、里程碑、干系人、合同层级；
- **Procurement Supplier Contracts**：合同行、价格、PO/发票执行约束；
- **Contract Lifecycle Management (CLM)**：法务起草/审阅/签署工作流。
官方文档写明：CLM 完成后「updated header information syncs to the corresponding supplier contract in Procurement」；**付款条款、行级信息等非集成字段应直接在 Procurement 修改**。

**合同生命周期**【确定】
Strategic Sourcing 状态：In Progress → Approved → Active → Expired / Terminated / Canceled / Archived；另支持 evergreen（免续约审批）与「Doesn't Need Attention」暂缓提醒。Procurement 侧状态：Draft / Approval in Process / Approved / Amendment in Process / In Progress / Terminated / Canceled / Closed / Denied。

**条款/模板治理**【确定】
模板在 Templates > Contracts 页维护；**上传新模板文档即生成模板新版本**；.docx/.pdf 模板可生成合同；谈判文档必须 .docx，可浏览器内 Word 编辑（Microsoft 365）。Strategic Sourcing 公开文档未出现 clause library，故矩阵标 ？。

**修订/续约**【确定】
- 修订：仅 Active/Expired 可 Revise；可改标题、描述、类别、结束日（仅 Auto Renew=No）、Final Spend、续约通知期、自定义字段；**不可改合同类型与供应商**；修订记录独立审批，Complete Revision 后原合同历史多一行。
- 续约：Supplier Contract Type 可开 Renewal Terms，按合同与行自动续约；但不能给带 renewal terms 的合同启用目录。
- 合同类型：Strategic Sourcing 交付 4 类（Contract Amendments、MSA、NDA、SOW）并可扩展。

**合同到采购执行**【确定】
Supplier Contract Type 的行为位包括：Scheduled Invoices、Scheduled Purchase Orders、Manual Invoices、Manual POs、Allow Catalogs、Receive Contract Lines、Create Obligations、Multi-Supplier、Renewal Terms、Consignment、Multi-Participant、Financial/Operating Lease、Allow Retention。执行约束：发票行合计不得超过合同总额；PO 与发票日期必须落在合同期；On Hold 阻断 PO/发票。

**供应商合规**【未找到官方来源】
Supplier Contract 文档覆盖供应商、参与者、多供应商，但未检索到合规证件/保险到期管理；Strategic Sourcing 有供应商目录与准入，但合同侧合规矩阵未公开。

**集成与 API**【基本确定】
CLM ↔ Procurement 的 header 同步、Strategic Sourcing → CLM 工单创建均有官方文档；但合同字段级公开 API 未取得，矩阵标 ◐。

**证据等级**：流程与字段【确定】；API【基本确定】。

---

## 3. 横向归纳

### 3.1 战略层与运营层的分界

| 模式 | 代表 | 结构 | 风险 |
|---|---|---|---|
| **单对象通吃** | Coupa、Ivalua、GEP、JAGGAER、Zycus | 一个合同记录同时装文本、条款、价格、PO 规则 | 条款变更与价格变更互相污染；API 字段膨胀（Coupa 20 档阶梯价） |
| **双对象 + 集成** | Workday | Sourcing Contract（文本/修订）↔ Procurement Supplier Contract（行/价格/执行） | 同步范围不清会导致双账；Workday 用「只同步 header」规避 |

Workday 的官方表述是本次调研对我们最有价值的证据：**分层不是理论洁癖，而是大规模产品的实际选择**；但分层必须定义「哪些字段单向同步、哪些字段下游维护」。

### 3.2 谁把「合同释放」做成原生能力

- **Coupa**：order window + requisition/PO message + max commit + stop-spend + strict invoicing。最完整，且释放规则挂在合同头上。
- **Workday**：contract line + scheduled PO + 收货 + 金额/日期上限 + on-hold。最接近 ERP 级执行。
- **Zycus**：PO 创建时价格/供应商/数量三重校验，超差阻断（官方页面明确，非文档级）。校验型释放。
- **Ivalua / GEP / JAGGAER**：合同价进入采购、发票对账与合规报表，但释放机制未公开，实质依赖平台 P2P 或 ERP。

### 3.3 谁依赖 ERP

- **GEP**：官方 FAQ 明确通过定制接口回传 ERP，ERP 是合同主数据的下游。
- **JAGGAER**：eProcurement 页明确 ERP 集成用于预算与财务数据。
- **Ivalua**：AP Automation 独立，但财务过账仍以 ERP 为终点。
- **Coupa / Workday / Zycus**：平台内闭环更强，但大型客户仍会回传 ERP。

### 3.4 共同缺口（对我们有利）

1. 没有厂商把「发布时条款文本快照 + 哈希」作为公开能力。
2. 没有厂商把「价格修订」单独建模为修订类型；价格变更通常直接改合同或走 amendment。
3. 没有厂商公开「战略合同版本 ↔ 运营合同版本」的同步状态机（`synced` / `out_of_sync`）。
4. 条款库与商务条款在多数产品中仍是两个概念，但常被同一 UI 混淆。

---

## 4. 对本项目战略合同层的启示

### 4.1 `contract`（战略合同主档）

| 判断 | 内容 | 依据 |
|---|---|---|
| **应借鉴** | 增加「通知期」字段（`notice_period_value/unit`），续约提醒不能只有 `renewal_remind_days` | Coupa `length-of-notice-*`；Workday `Renewal Termination Notice`【确定】 |
| **应借鉴** | 保持 `status` 与「是否可被运营引用」解耦：发布 ≠ 生效，生效由有效期决定 | Workday Approved → Active 自动流转【确定】 |
| **应简化** | 不引入 `parent_contract_id` 合同层级树；`contract_link` 已能表达战略↔运营 | Coupa parent/master、Workday hierarchy 均为 CLM 需求【确定】 |
| **明确不做** | 不在 `contract` 上放 object line、阶梯价、order window、stop-spend | Coupa 的字段膨胀即是反例【确定】 |

### 4.2 `contract_version`（不可变版本）

| 判断 | 内容 | 依据 |
|---|---|---|
| **应借鉴** | 修订记录与原合同分离、修订不可改类型与相对方、完成后原合同历史留痕 | Workday Revise 明确禁止改 contract type / supplier【确定】 |
| **应保留** | 发布后不可变 + 单一 `published` 部分唯一索引；市场无同等承诺，这是举证优势 | Workday 仅保留版本记录，未承诺不可变【基本确定】 |
| **应简化** | 不做 redline/差异比对/在线协同编辑；只存 `content_hash` + `change_summary` | 厂商的比对能力均依赖 AI/Word 插件，成本高【确定】 |
| **明确不做** | 不做模板/合同正文在线编辑；正文仍以附件形式冻结 | Coupa `msword_and_online` 是其 CLM 护城河【确定】 |

### 4.3 `contract_clause_snapshot`（条款快照）

| 判断 | 内容 | 依据 |
|---|---|---|
| **应借鉴** | 强制条款在发布门禁校验（`required_clause_codes`），偏离分级 + 接受人留痕 | JAGGAER 80% 预批准条款、偏离分级；GEP playbook【确定】 |
| **应保留** | 快照只装**法律条款文本**，不装价格、数量、付款账期 | Coupa `contract_terms` 是商务条款，与法律条款库分离【确定】 |
| **应简化** | 不做条款相似度比对、不做 AI 推荐 fallback；偏离只记 `none/minor/major` | 属 AI CLM 范畴【确定】 |
| **明确不做** | 不做条款级多人协作编辑与版本分支 | 无厂商在采购套件内提供【未找到官方来源】 |

### 4.4 `contract_revision`（五类修订）

| 类型 | 建议 | 依据 |
|---|---|---|
| **Administrative** | 不建版本、不改 `current_version_id`（与 S-04 一致）；只改元数据 | Coupa 直接 update；Workday header 修改不等同修订【确定】 |
| **Amendment** | 建新版本 + 重审 + 重签（若类型要求）+ 新快照 | Workday amendment 生成新文档与审批；JAGGAER amendment 覆盖旧条款【确定】 |
| **Renewal** | 建新版本，但仅延长有效期、不重写条款正文；快照可复用并标 `renewal` | Coupa 续约是属性；Workday renewal terms 自动续约【确定】 |
| **Termination** | 不建版本，只置 `terminated` 并联动 `contract_link` 禁止新建释放 | Workday termination 是 amendment 类型；Coupa `complete` 独立【确定】 |
| **PriceUpdate** | **不建版本、不产生快照**；只下发运营合同价格并置 link `out_of_sync → synced` | 六家均无此独立类型；价格属运营层【确定/未找到官方来源】 |

补充建议：`contract_revision` 增加 `sync_scope`（`header` / `pricing` / `full`），显式声明本次修订要同步到运营层的字段范围，避免 Workday 式的「只同步 header」歧义。

### 4.5 `contract_link`（战略 ↔ 运营）

| 判断 | 内容 | 依据 |
|---|---|---|
| **应借鉴** | 一个运营合同最多一个战略合同；同一战略合同下的运营合同应共享相对方 | Workday 合同层级：只能 1 个父合同、同一供应商【确定】 |
| **应借鉴** | 同步失败不阻塞发布；记录 `sync_status` 与原因，可重试 | 我们的 S-12 已具备；Workday 用独立审批隔离【确定】 |
| **应简化** | 不做双向实时同步；运营执行结果不回写合同文本（与 D-SC-08 一致） | Workday 明确非集成字段在 Procurement 维护【确定】 |
| **明确不做** | 不做跨租户/跨法人合同共享、多供应商合同、GPO 合同引用 | Workday multi-supplier / multi-participant 属大型 ERP 场景【确定】 |

### 4.6 合同主数据（`contract_type` / `contract_template` / `contract_clause`）

| 判断 | 内容 | 依据 |
|---|---|---|
| **应借鉴** | 模板「上传新文档 = 新版本」的朴素模型；模板按合同类型绑定 | Workday Templates 页【确定】；Coupa 模板绑 `contract_types`【确定】 |
| **应借鉴** | 类型只带治理行为位（`allow_release` / `requires_signature` / 强制条款 / 提醒天数） | 我们已有；Workday 类型带执行位是反面教材（耦合过深）【确定】 |
| **应简化** | 不建 `contract_type` 自定义字段 1..10；需要扩展用 JSON attributes | Coupa 的 10 个自定义字段是历史包袱【确定】 |
| **明确不做** | 不做行业条款库、监管模板包、按地区/业务单元多维模板矩阵 | JAGGAER/GEP 的行业模板是其咨询业务延伸【确定】 |

### 4.7 一句话取舍

**借 Workday 的「分层 + 只同步 header + 修订不可改类型/相对方」，借 Coupa 的「续约通知期与发布/完成分离」，借 JAGGAER 的「强制条款与偏离分级」；不借任何厂商的 AI 条款工程、Word 协同、义务跟踪、合同层级树与单对象价格字段。**

---

## 5. 来源附录

> 访问日期均为 2026-12-03。可达性说明基于本次抓取结果。

| # | 来源 | URL | 可达性 |
|---|---|---|---|
| 1 | Coupa Contracts API | https://docs.coupa.com/en/developer-documentation/the-coupa-core-api/resources/transactional-resources/contracts-api-contracts | 可达，服务端渲染，字段表完整 |
| 2 | Coupa Contract Template API | https://docs.coupa.com/en/developer-documentation/the-coupa-core-api/resources/transactional-resources/contracts-api-contracts/contract-template-api-contractstemplates | 可达 |
| 3 | Coupa Contract Terms API | https://docs.coupa.com/en/developer-documentation/the-coupa-core-api/resources/transactional-resources/contracts-api-contracts/contract-terms-api | 可达 |
| 4 | Coupa Contract Types API | https://docs.coupa.com/en/developer-documentation/the-coupa-core-api/resources/transactional-resources/contracts-api-contracts/contract-types-api | 可达 |
| 5 | Coupa Contract Management 产品页 | https://www.coupa.com/products/contract-management/ | 可达 |
| 6 | Coupa Contract Import | https://docs.coupa.com/en/developer-documentation/coupa-core-flat-files-csv/flat-file-csv-import/contract-import | 可达（需 CLM 模块） |
| 7 | Ivalua CLM 产品页 | https://www.ivalua.com/solutions/process/strategic-sourcing/contract-lifecycle-management-software/ | 可达 |
| 8 | Ivalua 采购合同博客 | https://www.ivalua.com/blog/procurement-contracts/ | 可达（营销内容，仅作补充） |
| 9 | GEP SMART Contract Management | https://www.gep.com/software/gep-smart/procurement-software/contract-management-old | 可达（页面标题含 old，内容仍在线） |
| 10 | GEP Quantum Intelligence Contract Management | https://www.gep.com/software/gep-quantum-intelligence/procurement/contract-management | 可达 |
| 11 | GEP 智能合同仓库 | https://www.gep.com/software/gep-quantum-intelligence/procurement/contract-management/intelligent-contract-repository | 可达 |
| 12 | JAGGAER Contract Management | https://www.jaggaer.com/solutions/contracts | 可达，内容完整 |
| 13 | JAGGAER Source-to-Pay | https://www.jaggaer.com/solutions/source-to-pay | 可达 |
| 14 | JAGGAER eProcurement | https://www.jaggaer.com/solutions/eprocurement | 可达 |
| 15 | Zycus iContract | https://zycusicontract.com | 可达（独立域名） |
| 16 | Zycus Contract Management | https://www.zycus.com/solution/contract-management | 可达 |
| 17 | Zycus CLM 对比页（PO 价格校验） | https://www.zycus.com/compare/best-contract-lifecycle-management-clm-software | 可达（营销对比页，证据降级） |
| 18 | Zycus PO Management | https://www.zycus.com/solution/procure-to-pay/e-procurement/purchase-order-management-software | 可达 |
| 19 | Workday Concept: Strategic Sourcing Contracts | https://doc.workday.com/admin-guide/en-us/spend-management/strategic-sourcing/contracts/ieg1594330091324.html | 可达，结构清晰 |
| 20 | Workday Revise Contracts | https://doc.workday.com/admin-guide/en-us/spend-management/strategic-sourcing/contracts/woj1617717320959.html | 可达 |
| 21 | Workday Steps: Create Supplier Contracts | https://doc.workday.com/admin-guide/en-us/spend-management/procurement/supplier-contracts/dan1370796851318.html | 可达，类型行为位完整 |
| 22 | Workday Reference: Supplier Contract Statuses | https://doc.workday.com/admin-guide/en-us/spend-management/procurement/supplier-contracts/xfi1680724569130.html | 可达 |
| 23 | Workday CLM Amendments | https://doc.workday.com/admin-guide/en-us/spend-management/contract-lifecycle-management/create-contract-lifecycle-management-supplier-c-0.html | 可达，header-only 同步关键证据 |
| 24 | Workday CLM Supplier Contracts in Strategic Sourcing | https://doc.workday.com/admin-guide/en-us/spend-management/contract-lifecycle-management/create-contract-lifecycle-management-supplier-cont.html | 可达 |
| 25 | Workday Supplier Contract Renewals | https://doc.workday.com/admin-guide/en-us/spend-management/procurement/supplier-contract-renewals/sus1398984298552.html | 链接存在；本次未逐页抓取（结论仅用 Create Supplier Contracts 中的 Renewal Terms 描述） |

**不可达 / 未找到官方来源**

- Coupa Help Center（`compass.coupa.com`）的合同类型、合同层级、CLM 配置文章：需登录，未抓取；本报告未引用其内容。
- Coupa 法律条款库 API：官方 API 目录中不存在，判定为「无公开 API」，非「无能力」。
- Ivalua 开发者/API 文档：未检索到公开入口。
- GEP 合同 API：未检索到公开文档；仅有「custom-configured ERP interface」描述。
- JAGGAER 合同 API 参考：未检索到；仅有 web services 集成表述。
- Zycus 合同 API：未检索到公开文档。
- Workday Strategic Sourcing 条款库（clause library）：公开 Admin Guide 中未出现，标 ？；Workday CLM 是否内置条款库未取得公开文档。
- Workday 供应商合规证件/保险管理：合同相关公开文档未覆盖。
- 六家的「发布时条款文本快照 / 不可变版本号」：均未找到官方表述，故不作为既有能力引用。

---

*本文件仅为竞品研究，不含实现建议之外的代码或配置变更。*