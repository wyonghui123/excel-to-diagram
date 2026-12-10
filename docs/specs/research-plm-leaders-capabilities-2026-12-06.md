# PLM 头部产品能力对比研究

> 版本 v1.0 · 2026-12-06 · 性质：对标研究（只读，不含代码改动）
> 研究对象：PTC Windchill、Siemens Teamcenter、Dassault ENOVIA（3DEXPERIENCE）、SAP PLM（S/4HANA）、Oracle Agile PLM、Aras Innovator、PTC Arena、Autodesk Fusion Manage；Odoo PLM 作开源对照
> 与既有研究的分工：本文做**能力维度横向对比**；对象 / 关系 / 规则的纵深研究见 [`research-fusion-plm-object-model-2026-12-05.md`](./research-fusion-plm-object-model-2026-12-05.md)、[`research-sap-plm-object-model-2026-12-06.md`](./research-sap-plm-object-model-2026-12-06.md)、[`research-teamcenter-plm-object-model-2026-12-06.md`](./research-teamcenter-plm-object-model-2026-12-06.md)；本项目 G4 落点见 [`spec-project-g4-engineering-bom-2026-11-03.md`](./spec-project-g4-engineering-bom-2026-11-03.md)
> 证据分级：**P0** = 厂商官方产品页 / 官方文档 / 官方路线图；**P1** = 厂商官方博客、白皮书、新闻稿；**P2** = 第三方评测 / 实施文章（仅作交叉印证，不单独支撑结论）
> 结论先行：头部产品在「有没有 BOM / 有没有变更单」上已无差异，真正拉开差距的是六件事——**配置与 effectivity 的深度、多学科 BOM 的对账能力、变更治理链的长度、质量与供应链闭环、平台扩展方式、AI 的落地形态**。

---

## 0. 结论摘要

| # | 结论 | 证据 |
|---|---|---|
| 1 | 能力可分为三档：**平台级套件**（Windchill / Teamcenter / ENOVIA / SAP）、**可配置中台**（Aras）、**云原生轻量**（Arena / Fusion Manage）；Agile 属存量过渡，Odoo 属开源对照。 | P0/P1 官方定位 [1][5][8][11][15][19][22][25] |
| 2 | **EBOM 与 MBOM 的「双结构 + 对账」是平台级产品的分水岭**：Windchill（MPMLink）、Teamcenter（Manufacturing）、ENOVIA（DELMIA 相邻）、SAP（BOM Usage 多套）都能表达，Arena / Fusion Manage / Odoo 只做到「一套 BOM + 变体」。 | P0 [1][5][8][11][19][22] |
| 3 | **配置与 effectivity 深度差异最大**：Teamcenter 有日期 / 序列号 / 生产单元 / 变型四类 + Revision Rule；SAP 有参数生效与变式配置；Windchill 有 Options & Variants 与服务生效；Arena 主要是「修订 + 生效版本」。 | P0 [6][7][28][29][11][20] |
| 4 | **变更治理链长度不同**：Teamcenter / Aras 走 CMII 的 PR → CR → CN；Windchill 有 Problem Report / Change Request / Change Order / Change Notice；ENOVIA 是 ECR → ECO 闭环；Arena / Fusion Manage 以 ECO 为中心；Odoo 是 ECO 阶段流。 | P0 [7][17][8][9][20][26] |
| 5 | **质量闭环是「PLM + QMS」融合度问题**：ENOVIA（Proactive Quality & Compliance）、PTC（Windchill QMS / Arena QMS / Codebeamer）、SAP（QM）都原生覆盖 CAPA / NCR；纯 PDM 起家的轻量产品需外挂。 | P0/P1 [10][20][27][30] |
| 6 | **供应链协同是 Arena / Agile 的传统强项**，平台级产品通过独立模块补齐；本项目当前无供应商门户诉求。 | P0 [19][12][22] |
| 7 | **平台扩展方式决定 TCO**：Aras 以开放低代码模型为核心卖点；Windchill / Teamcenter / ENOVIA 以「配置 + 专有扩展」为主；SAP 以 ABAP / BTP 扩展；Arena / Fusion Manage 以 SaaS 配置为主。 | P0/P2 [15][16][1][5][8][11][19][22] |
| 8 | **云交付已成标配但形态不同**：Teamcenter X、Windchill+、3DEXPERIENCE、SAP S/4HANA Cloud、Arena、Fusion Manage 均为 SaaS；Agile 9.3.6 的 Premier Support 于 **2027-12** 结束，之后仅 sustaining support。 | P0 [6][1][8][11][14][13] |
| 9 | **AI 已从「助手」走向「代理」**：Teamcenter 2606 的 BOM Agent 可理解 BOM 上下文、提出并执行多步变更；Windchill 有 AI Part Intelligence / AI Assistant / MCP 连接；Oracle 有组件替换助手；Arena 有 AI 红线与文件摘要。 | P1 [6][4][11][20] |
| 10 | 对本项目：G4 已覆盖「差异 → 变更单 → 审批 → 生效 → 落生产 BOM → 影响预览」的最小闭环；**不应**为对齐头部而补变式配置、多学科 BOM、供应商门户；若要演进，优先「质量议题挂接 → 行级影响 → 字段级红线」。 | 本文 §6 |

---

## 1. 研究范围与方法

### 1.1 为什么是这 8 + 1 款

- **平台级套件**：PTC Windchill、Siemens Teamcenter、Dassault ENOVIA、SAP PLM。四家长期占据离散制造 PLM 的主流选择，能力覆盖面最广。[1][5][8][11][3]
- **可配置平台**：Aras Innovator。以开放数据模型 + 低代码著称，是「平台 vs 套件」路线的代表。[15][16]
- **云原生轻量**：PTC Arena、Autodesk Fusion Manage。面向中小型 / 中型制造企业，强调开箱即用与快速上线。[19][22]
- **存量过渡**：Oracle Agile PLM。仍有大量存量客户，但已进入支持周期尾段，适合作为「传统 PLM 能力基线」。[13][14]
- **开源对照**：Odoo PLM。用于验证「最小 ECO」能做到什么程度，不代表头部能力。[25][26]

> 说明：Gartner《Magic Quadrant for PLM Software in Discrete Manufacturing Industries》2026 年版的公开可见厂商包括 Aras、Autodesk、Dassault Systèmes、PTC（Windchill / Arena）、Siemens 等；具体象限位置以 Gartner 原文为准，本文只引用厂商公开新闻稿，不引用未获授权的二手排名。[3]

### 1.2 能力维度定义（12 维）

| # | 维度 | 判定口径 |
|---|---|---|
| D1 | EBOM 管理 | 设计结构、版本 / 修订、组件属性、替代件、位号 |
| D2 | MBOM / 多学科 BOM | 制造结构派生、EBOM→MBOM 对账、电气 / 软件 / 机械多域 |
| D3 | BOM 可视化与编辑 | 树 / 表视图、批量编辑、拖拽、差异高亮 |
| D4 | 变更管理 | 请求（PR/ECR）→ 执行（ECN/ECO）→ 任务 / 审批的链路完整度 |
| D5 | 配置与 effectivity | 日期 / 序列号 / 生产单元 / 变型；修订规则；生效视图 |
| D6 | 文档与 CAD 数据管理 | 图文档、CAD 集成、可视化、版本与权限 |
| D7 | 红线 / 版本对比 | 逐字段或逐行差异、BOM 对比、可视化红线 |
| D8 | 工作流与审批 | 可配置流程、会签、电子签名、审计追踪 |
| D9 | 质量 / 合规 | NCR、CAPA、8D、法规（ISO 13485 / EU MDR / FDA） |
| D10 | 供应链协同 | 供应商门户、RFQ、AML / 合规声明、变更通知 |
| D11 | ERP / MES / CAD 集成 | 与主流 ERP、MES、CAD 的原生或标准连接器 |
| D12 | 平台扩展与云 / AI | 低代码 / 二次开发、SaaS 交付、AI 能力形态 |

### 1.3 证据与限制

- 本文优先采用厂商官方页面与官方文档；产品能力名称随版本变化，文中涉及版本处尽量标注（如 Teamcenter 2606、Windchill 13.0）。
- 厂商营销页不可避免地夸大「AI / 云」能力，本文对无法在官方文档中落到具体对象的描述只给 ◐，不按 ● 计。
- **未采用**未经证实的市场份额数字与「排名」类二手文章。市场规模与份额仅作背景，不作为能力结论依据。

---

## 2. 产品定位与商业形态

| 产品 | 交付形态 | 目标客户 | 商业模式（公开信息） | 一句话定位 |
|---|---|---|---|---|
| **PTC Windchill** | 本地部署 + Windchill+（SaaS） | 中大型离散制造，尤其航空 / 汽车 / 医疗 | 订阅 / 永久许可 + 维护（未公开标准价） | 以 PDM 为底座的企业级 PLM，BOM 与变更一体化，CAD 生态（Creo / Creo View）强 [1][2] |
| **Siemens Teamcenter** | 本地 + Teamcenter X（SaaS） | 大型复杂产品（汽车 / 航空 / 机械 / 电子） | 订阅 / 永久许可（未公开标准价） | 覆盖最广的 PLM 平台，配置管理与多学科 BOM 深度最强 [5][6] |
| **Dassault ENOVIA** | 3DEXPERIENCE 云 / 本地 | 航空、汽车、工业装备，CATIA / SOLIDWORKS 用户 | 按角色（role）订阅 | 以 3DEXPERIENCE 平台为中心的协同 PLM，BOM 与变更闭环 + 质量合规 [8][9][10] |
| **SAP PLM** | S/4HANA 内嵌 + SAP PLM Cloud | 已运行 SAP ERP 的制造企业 | 随 S/4HANA / 云订阅 | ERP 原生 PLM：物料、BOM、变更、工艺与 ERP 同库同流程 [11][27] |
| **Oracle Agile PLM** | 本地部署 | 电子 / 高科技存量客户 | 传统许可 + 维护 | 经典 PLM，BOM / 变更 / 供应链协同能力成熟；Premier Support 至 2027-12 [12][13][14] |
| **Aras Innovator** | 本地 / 云 | 中大型，重视可改造性 | 订阅（含平台） | 开放低代码 PLM 平台，CMII 变更与数字化主线可深度定制 [15][16][17] |
| **PTC Arena** | 纯 SaaS | 中小型 / 中型电子、医疗器械、消费品 | 按用户订阅（未公开标准价） | 云原生 PLM + QMS，BOM、ECO、供应商协同、质量闭环一体化 [19][20][21] |
| **Autodesk Fusion Manage** | 纯 SaaS | 中小型制造，Fusion / Autodesk 生态用户 | 按用户年订阅（公开约 US$1,115/用户/年）[23] | 与 Fusion CAD 紧耦合的轻量云 PLM，BOM + 变更 + 发布 [22][24] |
| **Odoo PLM**（对照） | 自托管 / Odoo SaaS | 小型制造，已用 Odoo ERP | 开源 + 企业版订阅 | ERP 内的 ECO 与 BoM 版本管理，最小可用 [25][26] |

> 价格仅记录可公开查到的 Fusion Manage 订阅价，其余厂商未公开标准价，本文不做推测。[23]

---

## 3. 能力矩阵

### 3.1 主矩阵

图例：**●** 原生强能力（官方文档可落到具体对象 / 流程）；**◐** 可用但非核心、需配置或依赖相邻模块；**○** 弱或主要依赖第三方；**—** 不适用 / 无公开能力。

| 能力维度 | Windchill | Teamcenter | ENOVIA | SAP PLM | Agile PLM | Aras | Arena | Fusion Manage | Odoo PLM |
|---|---|---|---|---|---|---|---|---|---|
| D1 EBOM 管理 | ● | ● | ● | ● | ● | ● | ● | ◐ | ◐ |
| D2 MBOM / 多学科 BOM | ● | ● | ◐ | ● | ◐ | ● | ◐ | ◐ | ◐ |
| D3 BOM 可视化与编辑 | ● | ● | ● | ◐ | ● | ● | ● | ● | ◐ |
| D4 变更管理（PR/ECR/ECN/ECO） | ● | ● | ● | ● | ● | ● | ● | ● | ◐ |
| D5 配置与 effectivity | ● | ● | ● | ● | ◐ | ● | ◐ | ◐ | ◐ |
| D6 文档 / CAD 数据管理 | ● | ● | ● | ◐ | ◐ | ◐ | ◐ | ● | ○ |
| D7 红线 / 版本对比 | ● | ● | ● | ◐ | ● | ● | ● | ◐ | ◐ |
| D8 工作流与审批 | ● | ● | ● | ● | ● | ● | ● | ● | ◐ |
| D9 质量 / 合规（CAPA/NCR） | ● | ● | ● | ● | ● | ◐ | ● | ◐ | ○ |
| D10 供应链协同 | ◐ | ◐ | ◐ | ◐ | ● | ◐ | ● | ◐ | ○ |
| D11 ERP / MES / CAD 集成 | ● | ● | ● | ● | ● | ◐ | ◐ | ◐ | ● |
| D12 平台扩展 / 云 / AI | ◐ | ● | ◐ | ● | ○ | ● | ◐ | ◐ | ◐ |

### 3.2 矩阵判读

1. **没有「全 ●」产品**：D10 供应链协同与 D12 平台扩展几乎互为 trade-off——Arena / Agile 强在供应链，Aras 强在扩展，平台套件则靠模块拼。
2. **轻量产品的缺口集中在 D2 / D5 / D6**：Arena 与 Fusion Manage 的 BOM 与变更开箱即用，但多学科对账、序列号级 effectivity、深度 CAD 数据管理需外挂或不做。
3. **SAP 的短板是 D6 / D7**：ERP 原生带来 D11 与 D5 的优势，但图文档与红线通常要配合 DMS / 工程记录，弱于 PDM 起家的产品。
4. **Agile 的能力并不弱，弱在生命周期**：D1–D11 大多数仍可用，但云与 AI（D12）明显落后，且支持终止时间已定。[13][14]

---

## 4. 分维度结论

### 4.1 BOM 与多学科对账（D1–D3）

- **平台级**：Windchill 以 AI 增强的 BOM 管理协调 eBOM / mBOM / 软件 BOM，支持重复件识别与变型管理；Teamcenter 支持软件、电气、电子、机械多域 BOM 与域间自动对账；ENOVIA 以 EBOM 版本 / 修订控制为核心，MBOM 由 DELMIA 侧承接；SAP 以 BOM Usage 并行多套结构（设计 / 生产 / 成本 / 销售）。[1][2][5][8][11]
- **轻量级**：Arena 与 Fusion Manage 提供协同 BOM 编辑、采购 / 装配 / 生产计划信息的统一维护，但通常是一套主结构 + 修订 / 变体，不强调 EBOM↔MBOM 双结构对账。[19][22]
- **结论**：若企业的核心痛点是「设计 BOM 与制造 BOM 长期不一致」，应选平台级；若只是「把 BOM 管起来、变更可追溯」，轻量云产品足够。

### 4.2 变更治理（D4）

| 产品 | 治理链 | 特点 |
|---|---|---|
| Teamcenter | Problem Report → Change Request → Change Notice | 典型 CMII；Change Notice 用 problem / impacted / solution / reference 四类文件夹组织受影响数据；可在 ECN 内直接编辑一个或多个 BOM [7] |
| Windchill | Problem Report / Change Request / Change Order / Change Notice / Change Task | 变更与配置级变更管理结合，支持配置项级别的变更流程 [1][28] |
| ENOVIA | ECR → ECO | 正式闭环，强调全追溯与可审计 [8][9] |
| SAP PLM | ECR → ECO + Change Master（变更号） | 变更号统一挂 BOM、工艺、文档、物料；对象级 Complete / Release 门禁 |
| Agile PLM | ECR / ECO + Change Analyst | 变更影响分析成熟，BOM 变更需走已批准 ECO [12] |
| Aras | PR → ECR → ECN（CMII）+ Express ECO | Express ECO 用 Impact Matrix 快速评估零件改动对层级的影响 [17] |
| Arena | ECO + Change Task + Problem Report | 变更与受影响 BOM / 文档直接关联，强调审批可预测 [20] |
| Fusion Manage | Change Request / Change Order / Change Task / Problem Report | 与 BOM 更新直接联动，内置审批与任务路由 [22][24] |
| Odoo PLM | ECO（多阶段） | 支持变更版本的应用与回滚，最小闭环 [26] |

- **结论**：头部产品的差异不在「有没有 ECO」，而在**请求层是否独立**（PR / ECR 是否作为可追溯对象）与**受影响对象是否分类组织**。这两点直接影响变更评审质量。

### 4.3 配置与 effectivity（D5）

- **Teamcenter 最深**：日期、序列号、生产单元、变型四类生效；Revision Rule 决定「按什么上下文解析结构」；2512 起用 Usage BOM 把控制粒度下沉到零件使用级。[6][7]
- **SAP 最「ERP 原生」**：Change Master 决定日期生效或参数生效，参数生效可精确到序列号区间；变式配置（Variant Configuration）与 Classification 是传统强项。[11]
- **Windchill 完整**：Options & Variants 管理产品族与配置，支持服务生效；配置级变更管理会按变更动作设置 / 调整 design solution 的生效区间。[28][29]
- **ENOVIA / Aras**：均提供变型配置与 effectivity，ENOVIA 与 3DEXPERIENCE 的配置上下文绑定，Aras 以可建模的 effectivity 对象见长。[8][15]
- **轻量产品**：Arena 以「修订 + 生效版本 + BOM 快照」为主，能覆盖时点追溯，但不做序列号 / 单元级 effectivity；Fusion Manage 以修订与生效日期为主。[20][21][22]
- **结论**：effectivity 深度直接对应行业——航空 / 汽车 / 国防需要序列号与单元级；消费电子 / 医疗器械更常用「修订 + 日期」。

### 4.4 文档与 CAD 数据管理（D6）

- **Windchill / Teamcenter / ENOVIA**：与自家 CAD（Creo / NX / CATIA、SOLIDWORKS）深度绑定，支持多 CAD、可视化、图文档与 BOM 联动。[1][5][8]
- **Fusion Manage**：与 Autodesk Fusion 紧耦合，CAD 数据与 BOM 同源，是「CAD 起家」的轻量 PLM 优势。[22]
- **SAP / Agile**：文档能力存在，但更偏「文档记录 + 变更关联」，不是 CAD 数据管理的主战场。[11][12]
- **结论**：CAD 数据管理是平台级产品的护城河之一，也是轻量产品最容易「够用但不深」的地方。

### 4.5 质量与合规（D9）

- **ENOVIA**：Proactive Quality & Compliance 把质量、法规、材料合规、IP 保护、可持续性嵌入产品开发，强调召回与返工减少、审计就绪。[10]
- **PTC 系**：Windchill QMS 覆盖 CAPA / SCAR 闭环；Arena 原生 QMS 覆盖 CAPA、NCR、投诉；Codebeamer 补需求—风险—测试追溯。[20][30]
- **SAP**：QM 模块提供检验、通知、CAPA 相关流程，优势是与生产 / 采购同库。[11]
- **Aras / Fusion Manage**：有质量相关应用 / 问题报告，但深度弱于专业 QMS。
- **结论**：质量闭环正在从「独立 QMS」向「PLM 内嵌」迁移；对医疗器械、汽车等强监管行业，这是选型硬指标。

### 4.6 供应链协同（D10）

- **Arena / Agile**：传统强项。Arena 提供供应商协同与 RFQ；Agile 的 PG&C 覆盖供应商与合规。[19][12]
- **平台套件**：Windchill、Teamcenter、ENOVIA、SAP 均通过独立模块或门户补齐，能力不弱但通常另购。[1][5][8][11]
- **结论**：供应链协同的强弱更多取决于「是否买对应模块」，而非平台本身。

### 4.7 平台与扩展（D12 之一）

- **Aras**：开放、低代码、模型驱动，官方以「可改造性 + 降低 TCO」作为对 Windchill / Teamcenter / ENOVIA 的差异化卖点。[15][16]
- **平台套件**：扩展能力强但偏专有（Windchill 的 Java 定制、Teamcenter 的 BMIDE、ENOVIA 的 3DEXPERIENCE 模型），升级成本较高。
- **SAP**：ABAP / BTP 扩展，Clean Core 约束下更强调标准能力。
- **轻量 SaaS**：配置能力强、代码扩展弱，适合标准流程。

### 4.8 云与商业模式（D12 之二）

- **SaaS 已普及**：Teamcenter X、Windchill+、3DEXPERIENCE、SAP S/4HANA Cloud、Arena、Fusion Manage 均可云交付。[1][5][8][11][19][22]
- **Agile 是例外**：9.3.6 为最终版本，Premier Support 至 2027-12，之后仅 sustaining support，不再有安全补丁与新功能；Oracle 官方引导迁移至 Fusion Cloud PLM。[13][14]
- **定价透明度**：只有 Fusion Manage 公开了按用户年订阅价（约 US$1,115/用户/年）；其余厂商按模块 / 角色 / 用量报价。[23]

### 4.9 AI 能力（2025–2026）

| 产品 | AI 形态 | 证据 |
|---|---|---|
| Teamcenter | Teamcenter Copilot 扩展到 MBSE 与质量；**BOM Agent** 可理解 BOM 上下文、提出并执行多步变更（人在环） | P1 [6] |
| Windchill | AI Part Intelligence（重复件识别、BOM 合理化）、AI Assistant、MCP 连接让企业 AI 在权限内访问零件 / 文档 / 变更 | P1 [4] |
| Oracle PLM | Component Replacement Assistant：识别受组件变更影响的全部产品与 BOM，推荐替代件并模拟影响 | P0 [11] |
| Arena | AI 文件摘要与对比、AI item redlines，加速修订评审 | P0 [20] |
| ENOVIA / SAP / Aras | 平台级 AI / 助手已发布，但公开可验证的「对象级动作」细节较少 | P0 [8][11][15] |

- **结论**：AI 的竞争点已从「问答助手」转向「**能执行多步变更的代理**」，但都强调 human oversight。对 PLM 数据模型的要求是：对象、关系、权限、审计必须结构化——这反过来验证了「对象模型先行」的路线。

---

## 5. 竞争格局分层

| 层级 | 产品 | 适合谁 | 不适合谁 |
|---|---|---|---|
| **平台级套件** | Windchill、Teamcenter、ENOVIA、SAP PLM | 多学科、多工厂、强配置管理、强合规的中大型制造 | 预算有限、流程标准化程度低、希望快速上线的小团队 |
| **可配置中台** | Aras | 需要深度改造、希望摆脱厂商锁定、有平台团队的企业 | 希望开箱即用、无二次开发能力的企业 |
| **云原生轻量** | Arena、Fusion Manage | 中小型电子 / 医疗 / 消费品，重视开箱即用与供应链协同 | 需要序列号级 effectivity、多学科 BOM 对账的大型复杂产品 |
| **存量过渡** | Agile PLM | 已有大量历史数据、迁移窗口内的企业 | 新选型（支持周期已定，云与 AI 弱） |
| **开源对照** | Odoo PLM | 已用 Odoo ERP、变更场景简单的小型制造 | 复杂 BOM、强合规、多组织 |

> 判断「头部」不应只看知名度，而应看**在目标行业的对象模型深度 + 生态 + 支持周期**。Agile 的能力仍在，但支持周期使其不适合作为新选型基准。

---

## 6. 对本项目的启示与取舍

### 6.1 G4 已覆盖的能力（对照矩阵）

| 能力 | 本项目 G4 落点 | 对标位置 |
|---|---|---|
| EBOM / 生产 BOM 双用途 | `item_structure.usage ∈ {engineering, production}` | 与 SAP BOM Usage、Teamcenter EBOM/MBOM 同语义 |
| 变更单 | `engineering_change` + `engineering_change_line` | 对应 ECO / Change Notice 的最小形态 |
| 审批状态机 | `draft / in_review / approved / applied / rejected / cancelled` | 对应平台产品的审批流简化版 |
| 生效 | `effective_date` + 行 `valid_from / valid_to` | **仅日期生效**，无序列号 / 单元 / 变型 |
| 差异应用 | 差异实时计算 → 明细固化 → apply 落生产结构 | 对应「受影响对象 + 红线」的行级降级实现 |
| 影响预览 | where-used + 在途工单 / 采购 / 备件 / 库存只读反查 | 对应 Impact Analysis 的最小版 |
| 自动应用 | `is_auto_apply` + `apply_due()` | 对应定时生效，非平台级调度 |

### 6.2 明确不追的能力

| 能力 | 不追理由 |
|---|---|
| 变式配置 / 序列号 / 生产单元 effectivity | 需要配置模型 + 解析引擎 + 行业规则；当前无真实诉求（与 G4 §14.6 一致） |
| 多学科 BOM（电气 / 软件）与 EBOM↔MBOM 自动对账 | 属平台级能力，投入产出比低 |
| 字段级红线（逐属性旧值 / 新值） | 本期行级操作已满足审计；字段级需要影子表与全属性快照 |
| 供应商门户 / RFQ / AML | 采购域已有供应商主数据，不在 BOM 变更范围 |
| AI Agent 自动改 BOM | 先有稳定对象模型与审计，再谈代理；当前不具备 |
| 自建 CAD 数据管理 | 非本项目定位 |

### 6.3 若继续演进，建议顺序

1. **质量议题挂接**（P2）：`engineering_change.case_id` 关联质量 / 问题对象，形成「议题 → 变更 → 验证」闭环；对标 ENOVIA / Arena / Windchill QMS 的最小交集。
2. **行级影响分析扩展**：在现有 where-used 基础上补「受影响工单 / 采购 / 库存」的**可执行处置建议**（仍只读）。
3. **字段级红线（按需）**：仅对关键属性（用量、位号、替代组）记录旧值 / 新值，不扩散到全属性。
4. **多结构 / 修订**：仅当出现「同物料多修订并存」或「多组织修订集不同」时再评估，升级路径已在 G4 §14.2.1 给出。

### 6.4 一句话取舍

> **学头部产品的「治理结构」，不学它们的「能力广度」。** 本项目应把 ECM 最小闭环做扎实（对象、状态、生效、审计、影响），而不是把 PLM 全量能力塞进一张变更单。

---

## 7. 待验证清单

| # | 待验证项 | 原因 |
|---|---|---|
| 1 | Windchill / Teamcenter / ENOVIA / SAP 的具体版本能力矩阵与许可包 | 厂商未公开标准价与完整模块清单，需商务资料 |
| 2 | ENOVIA 质量模块与 DELMIA MBOM 的边界 | 官方页面偏能力概述，缺少对象级文档 |
| 3 | Aras 云交付的具体形态与合规认证 | 官方页面侧重平台能力，SaaS 细节有限 |
| 4 | Arena / Fusion Manage 的 effectivity 上限（是否支持序列号 / 单元） | 公开文档只到「修订 + 生效日期」 |
| 5 | 各厂商 AI 功能的 GA 范围与计费方式 | 2026 年多为发布期，需以合同为准 |
| 6 | Gartner MQ 2026 的完整象限与厂商清单 | 本文只引用厂商公开新闻稿，未获授权原文 [3] |

---

## 8. 来源

| # | 来源 | 级别 | URL |
|---|---|---|---|
| [1] | PTC Windchill 产品页（BOM / 变更 / AI） | P0 | https://www.ptc.com/en/products/windchill |
| [2] | PTC Windchill 中文产品页 | P0 | https://www.ptc.com/cn/products/windchill |
| [3] | PTC 2026 Gartner MQ 新闻稿（Windchill Leader / Arena Visionary） | P1 | https://www.ptc.com/en/news/2026/gartner-magic-quadrant |
| [4] | PTC NEXT 2026：Windchill 嵌入式 AI / MCP | P1 | https://www.ptc.com/en/news/2026/ptc-redefines-plm-with-embedded-ai-across-product-development-and-product-intelligence-at-ptc-next |
| [5] | Siemens Teamcenter BOM 管理（中文） | P0 | https://www.siemens.com/zh-cn/products/teamcenter/solutions/bom-bill-of-materials-management/ |
| [6] | Siemens Teamcenter 2606 发布说明（Copilot / BOM Agent） | P1 | https://blogs.sw.siemens.com/teamcenter/teamcenter-2606/ |
| [7] | Siemens Teamcenter 多 BOM 编辑（ECN 内编辑多个 BOM） | P1 | https://blogs.sw.siemens.com/teamcenter/teamcenter-multi-bom-edits/ |
| [8] | Dassault ENOVIA BOM 管理 | P0 | https://discover.3ds.com/bill-of-materials-management |
| [9] | Dassault ENOVIA ECM（ECR / ECO） | P0 | https://discover.3ds.com/ecm-software-change-management |
| [10] | Dassault ENOVIA Proactive Quality & Compliance | P0 | https://www.3ds.com/products/enovia/proactive-quality-compliance |
| [11] | Oracle PLM 产品页（BOM / AI 替换助手） | P0 | https://www.oracle.com/nz/scm/product-lifecycle-management/ |
| [12] | Oracle Agile Product Collaboration User Guide 9.3.3 | P0 | https://docs.oracle.com/cd/E50306_29/otn/pdf/user/html_agaad/output/toc.htm |
| [13] | Oracle Agile PLM Roadmap（9.3.6 Premier Support 至 2027-12） | P0 | https://docs.oracle.com/cd/G33470_01/otn/pdf/roadmap/G33470_01.pdf |
| [14] | Oracle：从 Agile 迁移到 Fusion Cloud PLM | P0 | https://www.oracle.com/a/ocom/docs/applications/scm/moving-from-agile-to-oracle-plm.pdf |
| [15] | Aras Innovator Product Summary（MPP / MBOM / 平台） | P0 | https://aras.com/de-de/technology/platform/aras-innovator-product-summary |
| [16] | Aras 竞品对比（低代码 / TCO 主张） | P0 | https://aras.com/en/compare |
| [17] | Aras CMII Change Management 文档（PR / ECR / ECN） | P0 | https://www.aras.com/community/documentationlibrary/Innovator/33/Content/Innovator%2024%20Docs/Aras%20PE%2014%20-%20User%27s%20Guide/CMII%20Change%20Management.htm |
| [18] | Aras Digital Manufacturing Engineering Accelerator（EBOM→MBOM） | P1 | https://aras.com/fr/news/press-releases/2026/11/aras-extends-the-digital-thread-into-manufacturing-planning-with-digital-manufacturing-engineering-accelerator |
| [19] | PTC Arena 产品页（BOM / 变更 / 供应链） | P0 | https://www.ptc.com/en/products/arena |
| [20] | Arena 工程变更管理（AI redline / 变更关联） | P0 | https://www.arenasolutions.com/solutions/engineering-change-management/ |
| [21] | Arena BOM Snapshot 与自动化变更管理 | P1 | https://www.arenasolutions.com/blog/how-automated-engineering-change-management-helps-manufacturers-move-faster-with-less-risk/ |
| [22] | Autodesk Fusion Manage 产品页（BOM / 变更 / 供应链） | P0 | https://www.autodesk.com/ca-en/products/fusion-360/fusion-manage |
| [23] | Autodesk Fusion Manage 订阅定价 | P0 | https://www.autodesk.com/products/fusion-360/fusion-manage?tab=subscription |
| [24] | Autodesk：BOM 如何支撑变更管理 | P1 | https://www.autodesk.com/products/fusion-360/blog/boms-change-management-autodesk-fusion/ |
| [25] | Odoo PLM 功能页 | P0 | https://www.odoo.com/app/plm-features |
| [26] | Odoo 工程变更指令（ECO）文档 | P0 | https://www.odoo.com/documentation/master/applications/inventory_and_mrp/plm/manage_changes/engineering_change_orders.html |
| [27] | SAP Integrated Product Development | P0 | https://global.sap.com/uk/products/scm/integrated-product-development.html |
| [28] | PTC Windchill 配置级变更管理帮助 | P0 | http://support.ptc.com/help/windchill/r13.0.0.0/en/Windchill_Help_Center/WADM/WADMConfigLevelChgMgmt.html |
| [29] | PTC Windchill Options & Variants / 服务生效帮助 | P0 | https://support.ptc.com/help/windchill/plus/r12.0.2.0/en/Windchill_Help_Center/DocMgmtAbout.html |
| [30] | PTC 案例：Windchill QMS / CAPA 与医疗器械合规 | P1 | https://www.ptc.com/en/case-studies/how-weinmann-emergency-streamlined-medtech-compliance |

---

## 变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-06 | v1.0 | 首版：8 + 1 款产品定位、12 维能力矩阵、9 个分维度结论、三层竞争格局、对本项目 G4 的取舍建议与待验证清单 |