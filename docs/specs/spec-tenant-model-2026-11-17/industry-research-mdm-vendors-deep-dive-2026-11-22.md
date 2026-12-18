# 主数据管理头部产品深挖（第二辑）

> [EM-P1 边界注记 2026-12-18]（spec-masterdata-enterprise-followup-2026-12-18）：变更审批/人工覆盖留痕、校验入口统一、生效期先行与 AI 红线结论已吸收进该 spec §1.5 / EM-P1-5 / EM-P1-6 / EM-P2-4~6；不改写下方研究结论。

> 2026-11-22。上一篇 [MDM 与集成融合研究](./industry-research-mdm-integration-fusion-2026-11-22.md) 给了
> 八块能力模型与厂商粗对比；本文补**未展开的头部产品**，逐个看「核心抽象 / 强项 / 短板 / 可借鉴」，
> 最后收敛成可复用的设计模式与对我方的增量启示。
>
> 分工：第一篇回答「MDM 有哪些能力、融合往哪走」；本文回答「具体产品为什么这么做、哪些设计值得抄」。
> 证据分级沿用 [roadmap 研究 §1](./industry-research-cross-instance-roadmap-2026-11-22.md#1-研究方法与证据分级)：A 官方、B 二手、C `[待复核]`。
> **本文不改任何契约；§5 的增量建议需另行评审。**

## 0. 结论先行

1. **市场已进入整合期**：Salesforce 于 2025-11-18 完成对 Informatica 的收购 [A]，
   MDM 从独立品类变成「数据平台 / 应用平台的一个能力域」。这印证第一篇的判断：**MDM 的归宿是平台内聚，不是独立套件**。
2. **TIBCO EBX 是「元模型即产品」的极致**：模型、数据集、层级、工作流、版本、权限全部在线可配，
   应用可运行时生成 [A]。它的强项是我方最该警惕的**镜像**——我们选择 YAML + 生成器（可 diff、可 CI、可评审），
   换取的是可审计性，代价是不能在线热改模型。这是刻意取舍，不是缺陷。
3. **Stibo / Syndigo 代表「产品域 PIM 化」**：产品主数据的重心不在键值，而在**多语言长描述、渠道内容、
   层级分类、对外分发网络**（GDSN / 零售商 / 市场）[A]。我方 `item` 是 ERP 物料，不是 PIM 商品；
   这条边界必须写死，否则主数据表会被内容字段撑爆。
4. **IBM 代表「匹配引擎最强」**：概率 / 确定性 / 规则三种匹配可组合，权重与阈值可调，ML 辅助，
   大实体单独队列避免阻塞 [A]。这是 P2 才该碰的能力，且必须先有标注数据。
5. **Semarchy 的「合并结果 vs 人工覆盖」两阶段设计**是最值得抄的一个小模式 [A]：
   先按规则算出合并值，用户覆盖单独记录、可审计、可回退。我方已有的
   `computed_fields` + `audit_derived_fields` 可以直接承载，不需要新表。
6. **MuleSoft 的 Partner Manager Lookup Tables 给了码表映射的正确姿势** [A]：
   「概念 + 伙伴」复合键、具体覆盖通用（specific beats general）、一对一才用 cross-reference。
   我方 W3 的 `lookups` 目前只是静态码表，缺这两条规则。
7. **Boomi Data Hub 是「MDM 长在 iPaaS 里」的样本** [A]：轻量 MDM、黄金记录、回写运营系统、
    stewardship 与发现作为路线图重点。它证明：**MDM 的最小内核可以由集成平台承载**，这正是我方的定位。
8. **纯身份解析（Verato / Tilores 类）不能替代 MDM** [A/B]：前者回答「这条记录是不是同一个人」，
   后者回答「谁有权改、改完发给谁、错了怎么追溯」。我方要的是后者，前者只能作为 P2 的旁路能力。
9. **国内产品的强项在「审批 + 编码 + 分发 + 行业模板」**（亿信华辰 EsMDM 为代表）[B]：
   零编码建模、申请-审批-生效、多码段编码规则、审批后自动推送、消息通知。这与我方已有件高度重合，
   说明我方缺的不是「功能」，而是把这些件串成一条**可演示的主数据治理链路**。
10. **横向看下来，只有两个能力是「真差异化」**：匹配准确率（IBM/Verato/Reltio）与分发网络（Syndigo）。
    其余都是「模型 + 工作流 + 映射 + 审计」的组合。我方不应在差异化项上硬碰，应在组合项上做扎实。

## 1. 研究边界

| 已在第一篇覆盖 | 本文新增 |
|---|---|
| Informatica（模式与 survivorship）、SAP MDG、Oracle Fusion + EDM、Reltio、Semarchy / Profisee（仅列名） | TIBCO EBX、Stibo STEP、IBM MDM、Semarchy xDM（深）、Ataccama ONE、Syndigo、Verato、Boomi Data Hub、MuleSoft Partner Manager、亿信华辰 EsMDM |

本文不比较价格、不引用配额；只描述**能力形态与设计取舍**。

## 2. 厂商逐一深挖

### 2.1 TIBCO EBX（Cloud Software Group）

| 项 | 内容 |
|---|---|
| 定位 | 多域 MDM，宣称「发明了多域 MDM」，一套平台管主数据 + 参考数据 + 元数据 [A] |
| 核心抽象 | **数据模型**（表/字段/组/约束）→ **数据集**（dataset）→ **层级**（节点）→ **工作流** → **版本** → **角色权限**；应用可在运行时生成 [A] |
| 强项 | ① 建模自由度高，业务可配；② 参考数据与主数据同平台；③ 层级管理内建；④ 版本与协作编辑强 |
| 短板 | ① 抽象多、学习曲线陡；② 「模型即运行态」意味着改模型=改生产，治理靠流程而非 CI；③ 与业务系统的分发需另配集成 |
| 可借鉴 | 「参考数据是主数据的子集」这一视角——我方 `enum` / `uom` / `currency` 与业务对象同库同模型，方向一致 |
| 不可借鉴 | 运行时热改模型。我方 YAML + `sync_schema` + 漂移检测是**刻意换来的可审计性**，不应为「灵活」放弃 |

### 2.2 Stibo Systems STEP

| 项 | 内容 |
|---|---|
| 定位 | PIM 起家，演进为 MDM / PXM；产品域（Product Experience Data Cloud）[A] |
| 核心抽象 | 对象类型 + 属性 + 引用 + 分类层级 + 渠道/上下文；对外走数据池与 syndication |
| 强项 | ① 产品数据深度（多语言、富文本、数字资产、渠道要求）；② GDSN / 零售商对接；③ 供应商数据入驻（onboarding）与校验；④ 分发进度可见 |
| 短板 | ① 强在产品域，客商/财务域不是主场；② 重内容治理，轻事务集成；③ 实施周期长 |
| 可借鉴 | **「按渠道/上下文取不同字段子集」**——我方 `field_sets`（`export_min` 等）本质相同，可在对外报文里显式声明 context |
| 不可借鉴 | 把产品内容（图片、长描述、营养成分、渠道模板）塞进主数据主表。我方应走属性字典 + 附件/内容对象，且**明确 `item` 不是商品** |

### 2.3 IBM（InfoSphere MDM 14 / Match 360 → IBM MDM）

| 项 | 内容 |
|---|---|
| 定位 | 企业级 MDM，金融/医疗/政府为主；2025-12 起 Match 360 归并入 IBM MDM [A] |
| 核心抽象 | 数据模型可定制 → 数据映射 → **属性合成规则（attribute composition）** → 匹配（probabilistic / deterministic / rule-based 可组合，ML 辅助权重与阈值）→ 工作流 [A] |
| 强项 | ① 匹配引擎最成熟；② 大实体单独低优队列，避免小实体被阻塞 [A]；③ 源记录与主记录分离，可追溯 |
| 短板 | ① 重、贵、实施依赖专家；② 云化较晚；③ 非结构化与实时场景弱 |
| 可借鉴 | **「属性合成」与「匹配」分离**：先定义某个主记录属性由哪些源属性按什么顺序取值，再谈匹配。我方若做字段主控方声明，应先把「合成顺序」表达清楚，而不是只写一个来源 |
| 不可借鉴 | 概率匹配进核心链路（P0/P1 明确不做，见第一篇 §7） |

### 2.4 Semarchy xDM

| 项 | 内容 |
|---|---|
| 定位 | 低代码多域 MDM + 内建 RDM；SaaS / 云 / Snowflake 原生 / 本地 [A/B] |
| 核心抽象 | 模型（实体/属性/关系）→ 匹配规则（fuzzy / phonetic）→ **survivorship 两阶段：consolidation（规则合并）+ override（人工覆盖）** → 工作流 → 认证表（certified tables）[A] |
| 强项 | ① 落地快（天/周级）；② 认证表直接落在数据仓库（Snowflake），不搬数据；③ 覆盖与合并分离，可审计；④ SQL / REST 双端点 |
| 短板 | ① 强在分析型主数据，事务型协作弱；② 复杂跨系统分发需配 xDI / 外部集成 |
| 可借鉴 | **两阶段 survivorship**：规则结果与人工覆盖分开存、分开审计、可回退。这比「一次算完写死」稳健得多 |
| 不可借鉴 | 「认证表 = 主数据真值」的仓库化路线；我方真值在业务库，仓库只做导出 |

### 2.5 Profisee

| 项 | 内容 |
|---|---|
| 定位 | 「快速 MDM」，深度绑定 Microsoft 生态（Azure Data Factory、Purview、Fabric、Power BI）[A] |
| 核心抽象 | 实体模型 → 摄取/映射/标准化/校验/修正/同步；治理界面面向业务用户 |
| 强项 | ① 上手快、界面友好；② 与 Fabric / Purview 原生集成；③ 不要求替换现有系统 |
| 短板 | ① 复杂匹配不如 IBM；② 大规模多域治理深度有限；③ 强依赖微软栈 |
| 可借鉴 | 「不推倒重建」的落地话术与路径：先接一个域、先出可见报表 |
| 不可借鉴 | 绑定单一云生态（我方是自托管，不押注） |

### 2.6 Ataccama ONE

| 项 | 内容 |
|---|---|
| 定位 | 「数据信任平台」：质量、目录、血缘、可观测、参考/主数据一个平台 [A] |
| 核心抽象 | 规则/质量维度 → 剖析 → 监控 → 治理 → MDM 合并 |
| 强项 | ① DQ 与 MDM 同栈，闭环顺；② 大规模剖析与持续监控；③ 面向 AI 的「可信数据层」定位清晰 |
| 短板 | ① MDM 是能力之一，不是最强项；② 平台组件多，实施面广 |
| 可借鉴 | **DQ 是 MDM 的前置而非附属**：先能量化质量，再谈黄金记录 |
| 不可借鉴 | 全栈数据目录 + 血缘（我方明确不做，见第一篇 §7） |

### 2.7 Syndigo

| 项 | 内容 |
|---|---|
| 定位 | 产品体验管理（PXM）+ 产品数据网络：PIM · MDM · GDSN · Vendor Central · 营养健康 [A] |
| 核心抽象 | 每个产品/供应商/地点一条可信记录 → 校验 → 按各零售商要求映射 → 分发到 3,500+ 渠道 [A] |
| 强项 | ① 分发网络是护城河；② 渠道模板与校验规则内建；③ 供应商自助入驻；④ 已接 AI 购物/智能体渠道 [A] |
| 短板 | ① 强在零售/快消，制造业 B2B 弱；② 网络型商业模式，数据过中心 |
| 可借鉴 | 「校验先于分发」：不合格不出门。我方入站/出站校验应统一在同一处声明 |
| 不可借鉴 | **数据过中心的分发网络**。与「双方直连、不做 hub」冲突，明确不采纳（第一篇 §2 已定） |

### 2.8 纯身份解析（Verato / Tilores 类）

| 项 | 内容 |
|---|---|
| 定位 | 身份解析即服务：把记录对到「同一个真实实体」，常配参考身份库（Verato Carbon 覆盖 3 亿+ 美国身份）[A] |
| 核心抽象 | 记录 → 匹配（含参考库比对的 referential matching）→ 置信分 + 证据 → 身份图 |
| 强项 | ① 准确率高（有参考库）；② API 化、实时；③ 不要求改业务系统 |
| 短板 | ① 主要面向个人（患者/会员/消费者），**法人实体与 B2B 场景弱**；② 依赖参考库覆盖（国别/行业受限）[B]；③ 只回答「是不是同一个」，不回答「谁有权改、发给谁」 |
| 可借鉴 | 「置信分 + 证据」的输出形态：即使不做概率匹配，人工查重也应给出**命中理由**（命中哪个键、哪条记录） |
| 不可借鉴 | 引入外部参考身份库（合规与成本都不成立） |

### 2.9 Boomi Data Hub（iPaaS 内嵌 MDM）

| 项 | 内容 |
|---|---|
| 定位 | 轻量 MDM，长在 Boomi 集成平台里：把分散数据解析为每实体一条黄金记录，再同步回各运营系统 [A] |
| 核心抽象 | 数据模型 + 匹配/合并 + 黄金记录 + 回写；stewardship 与发现是路线图重点 [A] |
| 强项 | ① 无需另建平台，复用集成连接与调度；② 回写路径天然具备；③ 轻量、上线快 |
| 短板 | ① 复杂治理（审批、多域层级）不如专业 MDM；② 深度匹配能力有限 |
| 可借鉴 | **「MDM 的最小内核 = 模型 + 匹配 + 黄金记录 + 回写」**，且它天然复用集成连接——与我方 `integration_connection` 复用思路一致 |
| 不可借鉴 | 黄金记录作为唯一真值（我方真值在业务表，跨实例靠 uid + 别名） |

### 2.10 MuleSoft（Anypoint + Partner Manager）

| 项 | 内容 |
|---|---|
| 定位 | 集成平台；通过连接器接 MDM，通过 Partner Manager 管 B2B 伙伴与码表 [A] |
| 关键件 | ① Informatica MDM 连接器：实体 CRUD、原生 Search Match、merge/unmerge/promote/reparent [A]；② Partner Manager Lookup Tables：标识→属性→复合键；**同概念不同编码 → cross-reference（仅一对一）**；**伙伴覆盖全局规则 → `(概念 + 伙伴)` 复合键，具体压过通用，且覆盖值的 ERP 类型保持标准，不许伙伴专有** [A] |
| 可借鉴 | 这三条规则可直接写进我方 `mapping_profile.lookups` 的语义：复合键、具体优先、覆盖值不改类型 |
| 不可借鉴 | DataWeave 式脚本映射（我方 P0 明确不做表达式） |

### 2.11 国内代表：亿信华辰 EsMDM

| 项 | 内容 |
|---|---|
| 定位 | 一站式主数据管理平台，内置客户/供应商/员工/物料/组织/科目等主流模型 [B] |
| 功能链 | 零编码可视化建模（可由库表/视图生成）→ 属性分层（业务/技术/管理）→ 多码段编码规则 → 参考数据 → 申请-审批-生效（留痕、版本）→ 质量监控仪表盘 → 分发引擎（审批通过后按规则推送 ERP/CRM + 标准 REST API）[B] |
| 强项 | ① 与国内 ERP/审批习惯贴合；② 编码规则与分发开箱即用；③ 行业模板多；④ 消息通知（飞书等）集成 |
| 短板 | ① 匹配能力弱（多为精确/简单相似）；② 平台封闭、二次开发受限；③ 治理深度依赖实施 |
| 可借鉴 | 「审批通过即分发」的默认链路，以及「编码规则多码段」的表达方式（我方 `key_template` 已具备，缺的是 UI 可配性） |
| 不可借鉴 | 行业模板捆绑（我方是元模型驱动，不预置行业包） |

### 2.12 市场格局（只作背景，不作选型依据）

| 事实 | 级别 | 含义 |
|---|---|---|
| Salesforce 于 2025-11-18 完成收购 Informatica | A | MDM 被并入更大的数据/应用平台 |
| 2026 Gartner MDM 魔力象限（2026-04-06 发布）：Salesforce(Informatica)、Reltio、Profisee、Semarchy、Stibo 位于领导者；Reltio 愿景完整性最靠前；Syncari 为远见者 | B（二手转述） | 领导者构成与本文观察一致：平台型 + 专业型并存 |
| Stibo 同时位列 2026 PIM 魔力象限领导者 | B | 产品域与主数据域的评价体系仍分开 |

> 魔力象限的具体坐标与评语属付费内容，本文不复述；只取「谁在牌桌上」这一层信息。

## 3. 横向对比矩阵

| 维度 | TIBCO EBX | Stibo STEP | IBM MDM | Semarchy | Profisee | Ataccama | Syndigo | Boomi Data Hub | 亿信 EsMDM |
|---|---|---|---|---|---|---|---|---|---|
| 主战场 | 多域 MDM + RDM | 产品域 PIM/PXM | 企业级多域 | 分析型多域 | 中端快速落地 | DQ 为核心 | 产品数据网络 | 轻量 MDM | 国内一体化 |
| 模型可配 | 极强（运行时） | 强（产品模型） | 强（需实施） | 强（低代码） | 中 | 中 | 中 | 中 | 强（可视化） |
| 匹配能力 | 中 | 弱 | **强** | 中（fuzzy/phonetic） | 中 | 中 | 弱 | 中 | 弱 |
| survivorship | 规则 + 版本 | 规则 | 属性合成 + 规则 | **两阶段（合并 + 覆盖）** | 规则 | 规则 | 渠道规则 | 规则 | 规则 |
| 层级 | 强 | 强（分类） | 中 | 中 | 中 | 中 | 中（渠道） | 中 | 中 |
| RDM | 内建 | 弱 | 中 | **内建** | 中 | 内建 | 弱 | 弱 | 内建 |
| 工作流 | 强 | 强 | 强 | 中 | 中 | 中 | 中 | 中 | **强（审批）** |
| 分发 | 需配集成 | **网络化** | 需配集成 | SQL/REST | 需配集成 | 中 | **网络化** | **复用 iPaaS** | 内建推送 |
| 部署 | 本地/云 | 本地/云 | 本地/云 | SaaS/Snowflake/本地 | Azure 生态 | SaaS | SaaS | iPaaS | 本地/云 |
| 对我方参考度 | 高（模型观） | 中（边界警示） | 高（匹配分层） | **高（覆盖模式）** | 中（落地路径） | 中（DQ 前置） | 低（网络冲突） | **高（定位）** | 中（链路演示） |

## 4. 设计模式提炼（可复用清单）

| # | 模式 | 出处 | 一句话 | 我方现状 |
|---|---|---|---|---|
| P1 | 模型即元数据 | EBX / 我方 | 对象、字段、约束、关系全部声明化 | ✅ 已具备（YAML + 生成器） |
| P2 | 规则值与人工覆盖分离 | Semarchy | 合并结果可重算，人工覆盖单列且可审计 | ⚠️ 有 `computed_fields` / `audit_derived_fields`，未用于主数据裁决 |
| P3 | 属性合成顺序 | IBM | 一个属性可以由多源按顺序取值 | ❌ 无；建议并入「字段主控方」 |
| P4 | 匹配分层 | IBM / Reltio | 确定性 → 概率 → 参考库；分层启用，不混用 | ⚠️ 仅确定性（唯一键） |
| P5 | crosswalk 三件套 | 全行业 | 命名空间 + 归一化 + 唯一约束 + 保留旧值 | 🟡 规划中（`collab_identity_alias`） |
| P6 | 复合键码表 + 具体优先 | MuleSoft | `(概念, 伙伴)` 复合键，伙伴覆盖全局 | ❌ 我方 `lookups` 仅静态一对一 |
| P7 | 校验先于分发 | Syndigo / SAP | 不合格不出门，校验与分发同一处声明 | ⚠️ 出站校验分散 |
| P8 | 分发作业 + 水位 + 失败重跑 | SAP / Oracle | 按对象批处理，记水位，只重跑失败行 | ⚠️ 有逐条投递，无作业/水位 |
| P9 | 上下文取字段子集 | Stibo | 同一实体对不同渠道给不同字段集 | ✅ `field_sets` 已具备 |
| P10 | 参考数据与主数据分层 | EBX / Semarchy | 码表与实体分开治理，码表变更不触发主数据版本 | ✅ `enum` / `attribute_definition` 分离 |

## 5. 对我方的增量启示（不重复第一篇）

### 5.1 三条产品化路线，明确不跟

| 路线 | 代表 | 不跟的理由 |
|---|---|---|
| 通用元模型 IDE（在线改模型、运行时生成应用） | TIBCO EBX | 与我方「YAML + 生成器 + 漂移检测 + CI」冲突；可审计性优先 |
| 产品内容平台（多语言长描述、渠道模板、数据池） | Stibo / Syndigo | 我方 `item` 是 ERP 物料；内容应走属性字典与附件，不进主表 |
| 身份解析 SaaS（参考库 + 概率匹配） | Verato / Tilores | 合规、成本、场景（B2B 法人弱）均不成立 |

### 5.2 五个小设计（可直接排期，不建新表）

| # | 设计 | 落点 | 与既有波次的关系 |
|---|---|---|---|
| D1 | `lookups` 升级为「复合键 + 具体优先」：键从 `uom: {PCS: piece}` 扩为 `{concept, partner?}`，伙伴条目覆盖通用条目；命中失败仍拒绝 | `integration_connection.mapping_profile` 的语义扩展；`collab_mapping.py` 校验 | 并入 W3（T3-5/T3-6），不新增表 |
| D2 | 查重输出带「命中证据」：返回命中的键类型（业务键/税号/外部码）、命中记录 uid、强弱标记（强=阻断确认，弱=仅提示） | 平台 CRUD 查重入口（第一篇 M2/M3b） | MDM-P0 |
| D3 | 主数据裁决复用「规则值 + 人工覆盖」：冲突先按声明算出建议值，人工覆盖单独记录并审计，可回退 | `computed_fields` + `audit_derived_fields` + 审批 | MDM-P1，零新表 |
| D4 | 分发从「逐条推送」升级为「作业 + 水位」：按对象批量、记已同步最大 `doc_version`、失败行单独重跑 | `notification_deliveries` 聚合 + `job_run_store` | MDM-P1，先推导后考虑落表 |
| D5 | 「校验先于分发」统一出口：出站前必须过同一份校验声明；不合格进 `disputed` 并留证据 | `collab_receiver` / 出站 dispatcher 共用校验器 | MDM-P1 |

### 5.3 一句话定位

> 我方不是要做「又一个 MDM 产品」，而是把**主数据治理**做成元模型上的一个能力域：
> 身份用 `uid` + 别名，语义用 schema 声明，治理用既有审批与事件，分发用既有投递与连接。
> 与 Boomi Data Hub 的「MDM 长在集成平台里」同构，但真值仍在各实例业务库，不经中心。

## 6. 风险

| 风险 | 对策 |
|---|---|
| 把厂商功能清单当路线图，越做越像套件 | 只允许在「元模型 / 身份 / 事件」三处扩展；新增表需证明不可复用 |
| 抄 EBX 的灵活性，破坏可审计性 | 模型变更只走 YAML + 评审 + 漂移检测；禁止运行时改模型 |
| 抄 Stibo 的内容能力，撑爆主数据表 | `item` 与「商品内容」分域；内容走属性字典 + 附件 |
| 抄 IBM 的匹配，提前引入复杂度 | 匹配分层：P0 确定性、P1 规则、P2 才评概率 |
| 抄 Syndigo 的网络，违背直连原则 | 分发只做「主控实例 → 订阅实例」直连 |
| 研究结论被当成已定契约 | 本文只到「建议」；进 spec 需单独评审并写 AC |

## 7. 待验证项

| 结论 | 级别 | 怎么验证 |
|---|---|---|
| 2026 Gartner MDM 象限领导者名单与坐标 | B | 取得原报告再引用；本文只用「谁在牌桌上」 |
| EBX 数据集继承 / 适配树的具体语义 | C | 读 6.2.2 官方文档对应章节后再写入设计 |
| Stibo 的渠道模板与 GDSN 校验项 | C | 仅作边界参考，不进入我方验收 |
| 国内厂商的匹配能力细节 | C | 不作为对标依据；只借「审批 + 分发」链路形态 |
| MuleSoft Lookup Tables 的「具体优先」实现细节 | B | 已在 Partner Manager 文档确认语义，实现细节待复核 |

## 8. 来源

- Salesforce：完成对 Informatica 的收购（2025-11-18）[A] <https://www.salesforce.com/news/press-releases/2025/11/18/salesforce-completes-acquisition-of-informatica/>
- Salesforce：2026 年报（Informatica 并入描述）[A] <https://d18rn0p25nwr6d.cloudfront.net/CIK-0001108524/124f523f-1f0b-4e13-8076-23cfd73951cf.pdf>
- TIBCO：EBX 产品页（多域 + 参考数据）[A] <https://www.tibco.com/products/ebx>
- TIBCO：EBX 6.2.2 高级文档（模型/工作流/层级/版本/权限）[A] <https://docs.tibco.com/pub/ebx/6.2.2/doc/pdf/TIB_ebx_6.2.2_advanced_documentation.pdf>
- TIBCO：EBX 与 Cloud EBX 数据表（多域、运行时生成应用）[A] <https://www.tibco.com/content/dam/tibco/documents/data-sheet/tibco-ebx-and-tibco-cloud-ebx-master-data-management.pdf>
- Stibo：Product Experience Data Cloud 方案页 [A] <https://www.stibosystems.com/hubfs/resource-library/en/solution-sheet/solution-sheet-product-experience-data-cloud-en.pdf>
- Stibo：PIM 方案页（开放架构、ERP/CRM/PLM/电商/DAM 连接）[A] <https://www.stibosystems.com/pt-br/solution/product-experience-data-cloud/product-information-management>
- IBM：Match 360 as a Service 文档（概率/确定性/规则匹配，ML 权重与阈值）[A] <https://jp-tok.dataplatform.cloud.ibm.com/docs/content/svc-welcome/mdm.html?context=cpdaas&locale=en>
- IBM：Match 360 配置指南（模型/映射/属性合成/匹配/工作流）[A] <https://www.ibm.com/docs/en/cloud-paks/cp-data/5.1.x?topic=data-configuring-master>
- IBM：大实体单独队列 [A] <https://www.ibm.com/docs/en/software-hub/5.2.x?topic=360-post-installation-setup>
- IBM：Match 360 归并进 IBM MDM（2025-12）[A] <https://www.ibm.com/jp-ja/new/announcements/from-match-360-to-ibm-master-data-management-a-new-era-begins>
- Semarchy：xDM 2025.1 文档（survivorship 两阶段：consolidation + override）[A] <https://semarchy.com/doc/xdm/2025.1.9/xdm/2023.1/Install/upgrade/post-upgrade-actions.html>
- Semarchy：Snowflake 原生认证表与无代码 [A/B] <https://semarchy.com/blog/building-certified-trusted-data-natively-in-snowflake-with-semarchy-xdm/>
- Microsoft：Purview 与 Semarchy（数据流与端点）[A] <https://learn.microsoft.com/zh-cn/purview/data-governance-master-data-management-semarchy>
- Microsoft：Purview 与 Profisee（组件与 Data Factory）[A] <https://learn.microsoft.com/en-us/Purview/data-governance-master-data-management-profisee>
- Ataccama：BARC 2025 报告与统一平台定位 [A] <https://www.ataccama.com/news/ataccama-recognized-in-barc-data-intelligence-platform-report-2025>
- Ataccama：平台页（DQ / 目录 / 血缘 / 可观测 / RDM 一体）[A] <https://www.ataccama.com/platform>
- Syndigo：Product Experience Cloud（PIM·MDM·GDSN·Vendor Central·分发网络）[A] <https://staging.syndigo.com/>
- Syndigo：What is PIM（GDSN 与渠道）[A] <https://syndigo.com/what-is-pim/>
- Verato：引用式匹配（参考身份库）[A] <https://verato.com/blog/what-is-referential-matching/>
- Tilores：云原生实体解析 vs 第三方 MDM [B] <https://tilores.io/content/Cloud-Native-Entity-Resolution-vs-Third-Party-MDM-Runtime-Identity-Layer-or-Master-Data-Operating-Model>
- Boomi：Data Hub（轻量 MDM、黄金记录、回写）[A] <https://boomi.com/platform/datahub/>
- Boomi：产品路线图（stewardship 与发现）[A] <https://boomi.com/it/blog/boomi-product-roadmap-q2-2025-everything-you-want-to-know/>
- MuleSoft：Informatica MDM 连接器（匹配/合并/拆分/提级）[A] <https://blogs.mulesoft.com/news/mulesoft-anypoint-connector-for-informatica-mdm/>
- MuleSoft：Partner Manager Lookup Tables（复合键、具体优先、cross-reference 仅一对一）[A] <https://blogs.mulesoft.com/news/anypoint-partner-manager-lookup-tables/>
- Gartner：MDM 魔力象限（2026-04-06 发布，摘要页）[A] <https://www.gartner.com/en/documents/7683461>
- Reltio：2026 Gartner MDM 领导者与愿景完整性 [B] <https://www.reltio.com/resources/analyst-reports/reltio-was-recognized-by-gartner-as-a-leader-in-the-april-2026-gartner-magic-quadrant-for-master-data-management-solutions/>
- 亿信华辰：睿码主数据平台（建模/审批/质量/分发）[B] <https://www.esensoft.com/industry-news/data-governance-58568.html>
- 亿信华辰：EsMDM 产品页（内置模型、分发引擎、REST API）[B] <https://www.esensoft.com/products/esdmd.html>
- 亿信华辰：制造业主数据架构（主数据中心 + 分发层）[B] <https://www.esensoft.com/industry-news/digital-61932.html>
