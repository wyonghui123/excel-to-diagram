# SAP S/4HANA 与 Workday 供应商生命周期管理研究报告

> 研究对象：SAP S/4HANA 的 Business Partner（BP）/供应商主数据体系与 SAP Ariba SLP 的分工；Workday 的 Supplier Onboarding、Supplier Portal、Supplier Directory、Supplier Performance 与 Supplier Risk。
> 资料基准：SAP 官方产品页、SAP Ariba 官方支持知识库、Workday 官方文档（doc.workday.com）、Workday 产品页与官方数据手册。SAP Help Portal 本次未能稳定抓取，涉及 BP 角色、CVI 与表字段的部分以公开表结构参考佐证并显式标注 [未验证]。
> 说明：本文只陈述可溯源的公开事实；无法核实的字段/行为标 [未验证]，查不到的写 [资料缺口]。关键结论以 [S#] 标注来源，编号见第 12 节。

---

## 1. 摘要

1. **S/4HANA 不是完整的供应商生命周期产品**：它提供 BP 统一主数据入口、三层供应商数据（一般/公司代码/采购组织）、冻结与删除标记、供应商评估与分级；注册、资格、首选认定、绩效与风险的完整流程由 Ariba SLP / Supplier Risk 承载[S1][S3][S4]。
2. **S/4HANA 的“阻断”是分层的**：中央冻结（BP 级）、采购冻结（LFA1 级）、采购组织冻结（LFM1 级）、公司代码记账冻结（LFB1）互不相同，不能用一个 `status` 表达[S9][S10][S11]。
3. **S/4HANA 的“删除”是标记而非物理删除**：各数据段有独立删除标记，BP 另有中央归档标记；归档前需先完成业务清理[S9][S11]。
4. **MDG-S 负责主数据治理**：workflow 驱动的创建/变更、审批、审计、合并清洗、批量变更与数据质量；供应商分发依赖 MDG[S2]。
5. **Workday 是“一体化套件”**：Procurement 内的 Supplier 主档 + Supplier Request/Change Event 业务流程 + Supplier Portal，加上 Strategic Sourcing 的 Supplier Directory、Segmentation、Scorecard 与 Risk 同步[S12][S14][S16][S18]。
6. **Workday 用三个正交维度描述供应商**：状态（Active/Inactive/Hold）、分级（Segmentation tier）、风险（Risk），而不是一个生命周期状态机[S13][S16]。
7. **Workday 的资格能力弱于 Oracle/Ariba**：公开文档可见问卷、合规调查、审批组与制裁名单筛查，但未见到“资格结论 + 有效期 + 再认证”的独立对象模型[S12][S25][资料缺口]。
8. **两家的共同启示**：主档只存稳定事实；流程、结论、阻断、分级各自独立；结论要带 scope 与有效期；停用与淘汰必须留痕。

---

## 2. 定位与模块边界

### 2.1 SAP：双产品分工（S/4HANA 管运营，Ariba 管生命周期）

| 能力 | 承载产品 | 公开依据 |
|---|---|---|
| 业务伙伴/供应商主数据（BP、公司代码、采购组织） | SAP S/4HANA | S/4HANA 是运营采购的 digital core，供应商主数据用于日常采购执行[S1][S4] |
| 采购执行（PR/PO、收货、发票校验） | SAP S/4HANA | 同上 |
| 供应商评估、分类与分级 | SAP S/4HANA（Procurement） | 产品页列出 real-time supplier evaluation、supplier classification and segmentation[S1] |
| 主数据治理与分发 | SAP MDG（MDG-S） | 统一 golden record、审批流、审计、合并、批量变更[S2] |
| 供应商注册、资格、首选认定、绩效 | SAP Ariba SLP | 模块化问卷、认证/财务/合规采集、scorecard、Supplier 360[S3] |
| 供应商风险与持续监控 | SAP Ariba Supplier Risk | 外部数据源、风险敞口、问题与行动计划 |
| 供应商网络与门户 | SAP Business Network | 供应商账号、问卷应答、交易协同 |

关键事实：S/4HANA Cloud 的 BP/供应商数据可经 SAP Master Data Integration（MDI）复制到 Ariba 应用，方向为**单向**（ERP → Ariba），且为单实例、不支持多 ERP/MDG 多源场景[S4]。因此 SAP 的推荐形态是：**Ariba 做注册/准入/资格/绩效，S/4HANA 保留 vendor master 用于运营采购**；不推荐在 Ariba 侧新建供应商再回写 ERP[S4]。

### 2.2 Workday：单套件内的一体化

| 能力 | 承载模块 | 公开依据 |
|---|---|---|
| 供应商主档、Supplier Request/Change、重复检测、制裁名单筛查 | Workday Procurement（Supplier） | 官方课程手册与 Setup Considerations 列出 supplier categories/groups/connections/hierarchy、BP、duplicate detection、sanction screening[S12][S14] |
| 供应商自助注册与门户 | Supplier Portal / External Supplier Site | 潜在供应商提交信息、查看状态、更新申请；批准后查看 PO/开票、维护联系人/银行[S15][S12] |
| 供应商目录、分级、状态、风险 | Workday Strategic Sourcing（WSS）Supplier Directory | Supplier Status、Supplier Segmentation、Risk 三字段[S16] |
| 供应商绩效 | WSS Scorecards / Supplier Performance | 干系人评分卡、自评、KPI、行动计划、加权计分、对比[S25][S21][S22] |
| 第三方风险 | WSS Supplier Risk Sync | D&B、EcoVadis、OneTrust、Relish 等数据同步到 Risk Profile[S19][S20] |
| 主数据同步 | Unified Supplier Integration（USI） | Procurement 与 WSS 之间双向同步供应商与事件[S18] |

Workday 官方将 Strategic Sourcing 描述为覆盖“从 onboarding 到 performance assessment 的端到端供应商生命周期”[S23]；产品页同时强调 onboarding、绩效评分、风险监控、供应商登录与 segmentation/status/risk 看板[S24]。

### 2.3 边界结论

| 问题 | SAP | Workday |
|---|---|---|
| 谁是供应商主数据真源 | S/4HANA（运营采购）+ MDG（治理） | Workday Procurement（USI 下为系统记录源）[S18] |
| 生命周期流程在哪 | Ariba SLP | Workday 内部 BP + WSS |
| 是否有独立“资格”产品 | 有（Ariba SLP） | 无独立产品，能力分散在问卷/审批/评分卡[S25][资料缺口] |
| 是否跨企业网络 | 是（SAP Business Network） | 否，以采购方门户为主[S15] |

---

## 3. 对象与数据模型

### 3.1 SAP S/4HANA：BP + 三层供应商数据

| 对象/表层 | 语义 | 关键字段 | 来源 |
|---|---|---|---|
| Business Partner（BUT000） | 统一业务伙伴主档，供应商只是其一个角色 | `PARTNER`、`XDELE`（中央归档标记）、`XBLCK`（中央冻结） | [S11] |
| BP 角色 | 供应商角色按 FI/MM 拆分 | `FLVN00`（FI Supplier）、`FLVN01`（MM Supplier） | [未验证]（公开资料常见表述，help.sap.com 本次不可访问） |
| CVI 映射 | BP 与 LFA1/LFB1/LFM1 保持同步 | 由 CVI 自定义映射维护 | [未验证] |
| LFA1（一般数据） | client 级供应商一般信息 | `SPERM`（Centrally imposed purchasing block）、`LOEVM`（删除标记） | [S9] |
| LFB1（公司代码数据） | 公司代码级财务/记账 | `SPERR`（Posting block for company code）、`LOEVM` | [未验证]（字段名经公开表结构参考，未获官方页面） |
| LFM1（采购组织数据） | 采购组织级采购控制 | `SPERM`（Purchasing block at purchasing organization level）、`LOEVM` | [S10] |
| 供应商分类/分级 | 分类与分层用于策略与报告 | 由配置与评估结果驱动 | [S1] |

**三个设计要点：**

1. **角色与主档分离**：同一 BP 可以是客户、供应商、员工等多角色；供应商角色再按 FI/MM 拆分。这与“party + party_relation(role)”的思路同构。
2. **组织层级决定阻断粒度**：中央冻结（BP）> 一般数据采购冻结（LFA1）> 采购组织冻结（LFM1）> 公司代码记账冻结（LFB1）。系统允许“集团层面拉黑但某采购组织仍可用”这类组合。
3. **删除是分段标记**：LFA1/LFB1/LFM1 各有删除标记，BP 另有中央归档标记；真正归档前需清理业务数据。常见维护事务码包括 MM 侧 MK05/MK06、FI 侧 FK05/FK06（具体含义以系统为准）[未验证]。

### 3.2 Workday：Supplier 业务对象 + 目录条目

| 对象 | 语义 | 关键属性/关系 | 来源 |
|---|---|---|---|
| Supplier | 供应商主档（Workday 内） | 名称、地址、联系人、银行、税务、分类、供应商组、层级、连接关系 | [S12][S14] |
| Supplier Category / Group | 分类与分组 | 用于采购策略、权限与报表 | [S12] |
| Supplier Hierarchy / Connection | 母子关系与关联关系 | 支持集团级供应商结构 | [S12] |
| Supplier Request | 内部发起的供应商创建申请 | 走 business process 审批 | [S12][S14] |
| External Supplier Request / Prospective Supplier Request Event | 外部潜在供应商自助申请 | 由门户提交，进入审批 | [S12] |
| Supplier Change Event | 供应商变更业务流程 | 变更联系人、银行、地址等敏感信息时触发审批 | [S12][S14] |
| Supplier Directory Entry（WSS） | 寻源侧的供应商目录条目 | `Supplier Status`、`Supplier Segmentation`、`Risk` | [S16] |
| Supplier Portal User | 供应商侧登录身份 | 与供应商记录关联，可查看申请状态与单据 | [S15] |

**设计要点：**

1. **状态、分级、风险是三个正交字段**：Supplier Status（Active/Inactive/Hold）、Segmentation（tier）、Risk 分别维护，互不覆盖[S13][S16]。
2. **主档与目录分离**：Workday Procurement 的供应商经 USI 同步到 WSS 的 Supplier Directory；WSS 侧新增/批准也会回同步[S18]。这是“核心主档 + 寻源视图”的双层结构。
3. **门户身份独立**：供应商联系人通过门户账号登录，不等同于内部用户；权限按供应商与流程授予[S15]。

### 3.3 模型对照

| 维度 | SAP S/4HANA | Workday |
|---|---|---|
| 主档粒度 | BP（跨角色）+ 供应商三段数据 | Supplier（单主档）+ 目录条目 |
| 组织维度 | 公司代码、采购组织 | 公司/组织 + 供应商组/层级 |
| 阻断维度 | 中央/一般/采购组织/公司代码 | 状态 Hold/Inactive（全局） |
| 分类维度 | 分类与分级（评估驱动） | Category/Group + Segmentation tier |
| 删除语义 | 分段删除标记 + 归档标记 | 停用/冻结，未见物理删除[S8][资料缺口] |

---

## 4. 生命周期流程

### 4.1 SAP S/4HANA：以“主数据扩展”为主线

| 阶段 | 关键动作 | 作用对象 | 结果 |
|---|---|---|---|
| 1. 创建 BP | 创建业务伙伴并分配供应商角色 | BUT000 + 角色 | BP 存在，但尚不可采购 |
| 2. 扩展一般数据 | 维护地址、银行、税号、采购冻结等 | LFA1 | client 级可用 |
| 3. 扩展公司代码 | 维护对账科目、付款条件、记账冻结 | LFB1 | 可记账 |
| 4. 扩展采购组织 | 维护采购组、币种、采购冻结 | LFM1 | 可下单 |
| 5. 分类/分级 | 打分类标签、参与评估 | 配置 + 评估结果 | 用于策略与报表[S1] |
| 6. 运营使用 | PR/PO、收货、发票 | 采购与财务单据 | 正常交易 |
| 7. 冻结 | 中央/一般/采购组织/公司代码冻结 | BUT000/LFA1/LFM1/LFB1 | 相应范围停止新业务 |
| 8. 删除标记/归档 | 分段打删除标记，清理后归档 | 各段 + BUT000 | 主档退出 |

> 注意：S/4HANA 本身不包含“注册—资格—首选—淘汰”的流程对象；这些在 Ariba SLP 中完成[S3][S4]。S/4HANA 的“生命周期”更接近**主数据启用与停用**，而不是供应商准入流程。

### 4.2 SAP Ariba SLP：流程项目驱动（与 S/4HANA 衔接）

| 阶段 | 载体 | 结果 |
|---|---|---|
| 供应商请求 | Supplier Request | 请求单 + 审批 |
| 注册 | Registration Project | Registered / Denied |
| 资格 | Qualification Project + 矩阵 | 结论 + 有效期 |
| 首选认定 | Preferred Supplier 流程 | 首选资格生效 |
| 绩效 | Scorecard / KPI | 评分与改进行动 |
| 淘汰 | Disqualification 独立流程 | 目标资格失效 |
| 停用 | 管理端 deactivate | 供应商不可搜索/不可用[S8] |

SLP 的资格与淘汰细节见第 5、6 节。

### 4.3 Workday：业务事件驱动

| 阶段 | 触发 | 关键动作 | 结果 |
|---|---|---|---|
| 1. 潜在供应商申请 | 外部自助或内部发起 | 填写公司信息、联系人、商品服务、银行、问卷 | 申请单 |
| 2. 审核与查重 | 提交后 | 重复检测、制裁名单筛查、审批组审批 | 通过/拒绝[S12][S14] |
| 3. 创建供应商 | 审批通过 | 生成 Supplier 记录、开通门户身份 | Active |
| 4. Onboarding | 新供应商 | 合规调查、银行验证、分类/分组、层级 | 可交易 |
| 5. 变更 | 信息变化 | Supplier Change Event 审批 | 主档更新 |
| 6. 绩效评估 | 周期/项目 | Scorecard、自评、KPI、行动计划 | 评分与改进 |
| 7. 风险监控 | 持续 | 第三方风险数据同步、筛查 | Risk Profile 更新[S19] |
| 8. 冻结/停用 | 质量/合规/长期不用 | 置 Hold 或 Inactive | 交易受限[S13] |

工作流名称（Supplier Request、External Supplier Request、Prospective Supplier Request Event、Supplier Change Event）见官方课程手册与 Setup Considerations[S12][S14]。

### 4.4 流程对照

| 维度 | SAP S/4HANA（+Ariba） | Workday |
|---|---|---|
| 流程载体 | 事务码维护 + Ariba 流程项目 | Business Process + 门户申请 |
| 审批点 | MDG workflow / SLP 审批组 | BP 审批、审批组 |
| 注册状态 | Ariba：Invited/In Registration/Pending Approval/Registered/Denied | 申请单状态 + 供应商状态 |
| 生命周期状态数 | 多段冻结 + 删除标记 | Active/Inactive/Hold（+Draft[未验证]） |
| 淘汰 | Ariba 独立 Disqualification 流程 | 无独立淘汰对象，用 Hold/Inactive + 重新审批[资料缺口] |

---

## 5. 资格与准入

### 5.1 SAP：资格在 Ariba，评估在 S/4HANA

| 能力 | 承载 | 公开事实 |
|---|---|---|
| 注册问卷 | Ariba SLP | 模板化问卷，供应商在门户填写，采购方审批；支持周期性更新提醒[S3][S7] |
| 资格问卷 | Ariba SLP | 独立 Qualification 模板；支持字段映射（如 ExpirationDate、RequalificationEligibilityDate）[S6] |
| 资格矩阵 | Ariba SLP | 资格按矩阵/范围成立，淘汰按矩阵发起[S5] |
| 有效期与再认证 | Ariba SLP | 资格到期与再认证流程[S3][S6] |
| 供应商评估 | S/4HANA | real-time supplier evaluation：用 survey 分类、评估、计算绩效[S1] |
| 准入门禁 | S/4HANA | 由主数据是否存在、采购组织是否扩展、是否冻结决定；资格不直接阻断 PO[S4][资料缺口] |

关键区分：**S/4HANA 的 “supplier evaluation” 是评估/打分，不是带有效期的资格结论**；带有效期与再认证的资格对象在 Ariba SLP[S1][S3][S6]。

### 5.2 Workday：问卷 + 审批 + 筛查，缺少独立资格对象

| 能力 | 公开事实 | 来源 |
|---|---|---|
| Onboarding 问卷 | 可为潜在供应商配置问卷/合规调查，随申请采集 | [S12][S25] |
| 审批组 | 注册/变更可按审批组路由（法务、财务等） | [S14] |
| 重复检测 | 按名称等规则检测重复供应商 | [S12][S14] |
| 制裁名单筛查 | 支持 ITA Consolidated Screening List、OIG List 等 | [S12] |
| 供应商状态 | Active/Inactive/Hold 可配置，影响交易 | [S13] |
| 资格有效期/再认证 | 未见独立“qualification + expiry”对象 | [资料缺口] |
| 评分卡 | 可用于准入评分，但属于绩效/评估域 | [S25][S21] |

Workday 的准入更接近**“申请 → 审批 → 建主档 → 状态控制”**，资格语义分散在问卷、审批与评分卡中[S12][S25]；这与 Ariba/Oracle 的“资格结论 + 有效期”模型有明显差距。

### 5.3 资格模型对照

| 维度 | SAP（Ariba SLP） | Workday |
|---|---|---|
| 问卷模板 | 有，模板化、可复用[S3][S6] | 有，随 onboarding/合规调查配置[S25] |
| 资格范围 | 矩阵/品类/范围[S5] | 未见显式 scope[资料缺口] |
| 评分 | 资格评估 + S/4HANA supplier evaluation[S1] | Scorecard 加权计分[S21] |
| 有效期 | 有，字段映射与再认证[S6] | 未见[资料缺口] |
| 淘汰项 | 未见字段级公开说明[资料缺口] | 未见[资料缺口] |
| 结论不可变 | 未见公开说明[资料缺口] | 未见[资料缺口] |

---

## 6. 首选/战略供应商与淘汰机制

### 6.1 SAP

| 机制 | 承载 | 事实 |
|---|---|---|
| 首选供应商 | Ariba SLP | 有 Preferred Supplier 认定流程与角色；目标是引导支出集中于首选供应商[S3] |
| 分类/分级 | S/4HANA + Ariba | 分类与 segmentation 用于策略分组；Ariba 支持多样性等标签[S1][S3] |
| 采购冻结 | S/4HANA | 中央（BP）、一般（LFA1-SPERM）、采购组织（LFM1-SPERM）三级 |
| 删除标记 | S/4HANA | 各段 LOEVM + BP 中央归档标记[S9][S11] |
| 停用 | Ariba SLP | 只能 deactivate，不能删除；停用后不出现于搜索、不可编辑[S8] |
| 淘汰 | Ariba SLP | 独立 Disqualification 流程，有独立状态与模板，只能针对资格流程发起[S5] |

**要点**：SAP 体系中“首选”是流程认定，“冻结”是主数据控制，“淘汰”是资格终止，“停用”是账号/档案不可用——四种语义四种载体，不能合并成一个字段。

### 6.2 Workday

| 机制 | 承载 | 事实 |
|---|---|---|
| 战略/分级供应商 | WSS Supplier Directory | Segmentation tier 由管理员配置选项，可与风险、状态并列展示[S16] |
| 首选标记 | WSS/Scorecard | 公开文档可见分级与评分，未见独立“preferred”对象[资料缺口] |
| 冻结 | Supplier Status = Hold | 临时不可用，影响交易[S13] |
| 停用 | Supplier Status = Inactive | 长期不用，影响交易[S13] |
| 删除 | 未见物理删除 | 以状态控制为主[资料缺口] |
| 淘汰 | 无独立流程 | 通过 Hold/Inactive + 变更审批实现[资料缺口] |

### 6.3 对照

| 维度 | SAP | Workday |
|---|---|---|
| 首选认定 | 独立流程（Ariba）[S3] | 分级字段（WSS）[S16] |
| 阻断粒度 | 中央/一般/采购组织/公司代码 | 全局状态 Hold[S13] |
| 淘汰 | 独立流程 + 引用资格[S5] | 无独立对象[资料缺口] |
| 删除 | 分段标记 + 归档 | 无物理删除[资料缺口] |
| 可追溯性 | 流程 + 审批 + 审计 | BP 审批历史 |

---

## 7. 绩效与风险管理

### 7.1 SAP

| 能力 | 承载 | 事实 |
|---|---|---|
| 实时供应商评估 | S/4HANA | survey 分类、评估、计算绩效；产品页明确列为 supplier management 能力[S1] |
| 评分卡/KPI | Ariba SLP / SPM | 评分卡模板、KPI 库、加权评分、对比视图[S3] |
| 供应商风险 | Ariba Supplier Risk | 外部数据源、风险敞口、问题与行动计划 |
| 风险与交易 | S/4HANA | 风险不直接改主档；阻断经冻结/淘汰实现（结论为设计推断） |

### 7.2 Workday

| 能力 | 事实 | 来源 |
|---|---|---|
| 干系人评分卡 | 按供应商/项目发起，干系人打分 | [S25] |
| 供应商自评 | 供应商提交自评与 KPI | [S25] |
| 加权计分 | 支持权重与评分逻辑配置 | [S21] |
| 对比评分卡 | 多供应商/多期对比 | [S22] |
| 行动计划 | 低分触发 action plan | [S25] |
| 主模板 | Master templates 复用评分卡结构 | [S25] |
| 第三方风险 | D&B、EcoVadis、OneTrust、Relish 数据同步到 Risk Profile | [S19][S20] |
| 制裁名单 | ITA Consolidated Screening List、OIG | [S12] |
| 风险与交易 | Hold/Inactive 影响交易；风险等级本身是否硬阻断未见说明[资料缺口] | [S13] |

### 7.3 对照

| 维度 | SAP | Workday |
|---|---|---|
| 绩效主体 | S/4HANA 评估 + Ariba 评分卡 | WSS Scorecard |
| 数据来源 | 调研 + 交易数据 | 干系人 + 自评 + KPI |
| 加权/对比 | 支持[S3] | 支持[S21][S22] |
| 风险数据 | Ariba Supplier Risk 外部源 | D&B/EcoVadis/OneTrust/Relish[S19] |
| 风险处置 | 问题 + 行动计划 | Risk Profile + Hold |
| 风险是否阻断交易 | 经冻结/淘汰 | 经 Hold/Inactive[S13] |

---

## 8. 治理（审批、权限、审计、门户、主数据治理）

| 维度 | SAP | Workday |
|---|---|---|
| 主数据治理 | MDG-S：golden record、合并、central governance、批量变更、数据质量[S2] | 无独立 MDG 产品；靠 BP、重复检测与审批控制[S12][S14] |
| 审批 | MDG workflow + SLP 审批组 | Business Process 审批 + 审批组[S14] |
| 权限 | BP 角色 + 授权对象；SLP 用户组（如 Preferred Supplier Manager） | 安全组 + 域策略；门户按供应商授权[S15] |
| 审计 | MDG 变更文档与审计[S2]；SLP 流程留痕 | BP 审批历史、变更事件留痕 |
| 门户 | SAP Business Network（供应商侧） | Supplier Portal / External Supplier Site[S15] |
| 查重 | MDG 去重/合并[S2] | Duplicate detection[S12][S14] |
| 合规筛查 | 通过 Ariba Supplier Risk 外部数据 | 内置制裁名单筛查[S12] |
| 数据分发 | MDG-S supplier distribution；MDI 复制到 Ariba[S2][S4] | USI 在 Procurement 与 WSS 间双向同步[S18] |

**治理差异**：SAP 把“治理”做成独立产品（MDG），可以跨系统分发；Workday 把治理内嵌在业务流程与安全模型中，范围限于本套件。对自建平台而言，前者适合多系统集团，后者适合单平台闭环。

---

## 9. 与 SAP Ariba / Oracle Fusion 的对照表

| # | 维度 | SAP S/4HANA | SAP Ariba SLP | Oracle Fusion | Workday |
|---|---|---|---|---|---|
| 1 | 产品定位 | 运营采购 digital core + 供应商主数据 | 供应商生命周期与绩效平台 | Procurement 内的 Supplier Management + SQM | 单套件内 Procurement + Strategic Sourcing |
| 2 | 主数据模型 | BP + LFA1/LFB1/LFM1 三层 | 供应商档案（依赖 ERP 主数据） | 全局 Supplier + Site + 地址/联系人 | Supplier + 目录条目 |
| 3 | 组织层级 | 公司代码、采购组织 | 租户/站点 | 业务单元 + Site | 公司/组织 + 供应商组/层级 |
| 4 | 供应商身份 | BP 角色（FI/MM） | Business Network 账号（ANID） | 采购方门户账号 | 门户账号（Supplier Portal） |
| 5 | 准入/注册 | 主数据扩展（非流程） | Request → Registration 流程 | 外部自助/内部代注册 + 审批 | 外部/内部 Supplier Request + 审批 |
| 6 | 资格模型 | 评估（无有效期结论） | 资格问卷 + 矩阵 + 有效期/再认证 | 问题库 + 资格领域 + 评分模型 + 有效期 | 问卷/审批/评分卡，无独立资格对象 |
| 7 | 分级/首选 | 分类与 segmentation | Preferred Supplier 认定流程 | 业务分类 + 评估 | Segmentation tier |
| 8 | 绩效 | real-time supplier evaluation | Scorecard + KPI | 评分卡 + 评估 | Scorecard + 自评 + KPI |
| 9 | 风险 | 无独立风险产品 | Supplier Risk（外部数据） | 风险属性 + Purchasing Hold | 第三方风险同步 + 制裁筛查 |
| 10 | 阻断机制 | 中央/一般/采购组织/公司代码冻结 | 停用（deactivate） | Prospective vs Spend Authorized + Hold | Hold/Inactive 状态 |
| 11 | 淘汰 | 删除标记 + 归档 | 独立 Disqualification 流程 | 停用/合并 | 无独立淘汰对象 |
| 12 | 门户 | Business Network | Business Network | Supplier Portal | Supplier Portal |
| 13 | 治理 | MDG-S + 审计 | 模板/审批组/审计 | Approval Management + 查重 | BP 审批 + 安全组 + 查重 |
| 14 | 与 ERP 集成 | 自身即 ERP | MDI 单向复制（ERP → Ariba） | 自身即 ERP | USI 双向同步（Procurement ↔ WSS） |

> 表中 Workday 的“无独立资格对象”“无独立淘汰对象”为基于公开文档的结论，字段级细节标 [资料缺口]；Oracle 列依据已完成的研究报告。

---

## 10. 对本项目的启示（P0/P1/P2）

本项目对象模型：`party` → `party_relation(role='vendor', le_org_id)` → `vendor_account`（1:1）；生命周期用单一 `supplier_lifecycle_process` + `process_type`；结论投影为 `supplier_qualification` / `supplier_preferred`（`supplier_hold` 为 P2）。

| # | 启示 | 来源 | 落到本项目 | 优先级 |
|---|---|---|---|---|
| 1 | 主档只存稳定事实，流程与结论分离 | SAP BP + Ariba 流程项目；Workday BP | 保持 `vendor_account` 不承载流程状态；流程写 `supplier_lifecycle_process` | P0 |
| 2 | 阻断必须分层、可组合 | S/4HANA 中央/一般/采购组织/公司代码冻结 | `party_relation.status`（关系级）+ `supplier_hold`（临时、可按 scope）；不要单一 `vendor.status` | P0 |
| 3 | 资格结论必须带 scope + 有效期 | Ariba 资格矩阵 + ExpirationDate/再认证 | `supplier_qualification` 的 scope（relation/category/org/site）+ 有效期不重叠 | P0 |
| 4 | 注册审批是准入门禁 | Workday Supplier Request / Ariba Registration | `process_type='registration'` 审批通过才允许建/启用 `vendor_account` | P0 |
| 5 | 淘汰是独立流程，不能直接改状态 | Ariba Disqualification | `process_type='disqualification'` 必须引用有效资格，审批后置 `revoked` | P0 |
| 6 | 首选是认定，不是布尔字段 | Ariba Preferred Supplier 流程；Workday Segmentation | `supplier_preferred` 投影 + `process_type='preferred'`，记录认定人/范围/有效期 | P1 |
| 7 | 到期再认证要可运营 | Ariba 资格到期与再认证 | 资格到期提醒 + `process_type='qualification'` 复评；历史结论保留 | P1 |
| 8 | 门户变更走审批，不直改主档 | Workday Supplier Change Event；Ariba 注册更新 | 供应商自助变更 → `process_type='change'` 审批后更新 | P1 |
| 9 | 分类/分级是独立维度 | S/4HANA segmentation；Workday Segmentation tier | 在 `party_relation` 或扩展表加分级字段，不混入资格状态 | P1 |
| 10 | 绩效与风险不写回主档 | Ariba Supplier Risk；Workday Scorecard/Risk | P2 建独立绩效/风险对象，主档只留“当前摘要” | P2 |
| 11 | 临时阻断要独立于停用 | S/4HANA SPERM；Workday Hold | `supplier_hold` 支持按 scope、带原因与解除流程 | P2 |
| 12 | 治理需要查重、审计、合并 | MDG-S；Workday duplicate detection | 注册查重 + 全流程审计日志；合并作为后续能力 | P2 |
| 13 | 外部风险数据可插拔 | Workday D&B/EcoVadis/OneTrust/Relish | 风险数据源适配层，结果只进风险对象与摘要 | P2 |

**明确不做的事：**

- 不把 `preferred`、`qualified`、`hold` 做成 `vendor_account` 上的布尔字段（SAP 与 Workday 都证明它们是不同语义、不同粒度）。
- 不用一个 `status` 同时表达“注册到哪一步”“能否交易”“资格是否有效”“是否被暂停”（Fusion/Ariba/Workday 均为多对象/多字段）。
- 不让问卷流程中间态参与下单门禁；门禁只读投影（`party_relation.status` + `supplier_hold` + `supplier_qualification`）。

---

## 11. 资料缺口与不确定性

1. **SAP Help Portal 不可达**：本次访问 `help.sap.com` 仅返回 SPA 外壳，无法直接核验 BP 角色 `FLVN00/FLVN01`、CVI 映射、LFA1/LFB1/LFM1 字段帮助。相关表述标 [未验证]，字段名以公开表结构参考佐证[S9][S10][S11]。
2. **MDG-S 授权与分发细节**：MDG 产品页确认治理能力[S2]，但“MDG-S license 不含在 S/4HANA license 内”“supplier distribution 的具体配置”未获官方页面直接佐证，标 [未验证]/[资料缺口]。
3. **S/4HANA 是否原生支持资格有效期**：公开产品页只确认 supplier evaluation 与 classification/segmentation[S1]，未见“资格结论 + 有效期 + 再认证”对象；本文按“无”处理，属 [资料缺口]。
4. **事务码含义**：MK05/MK06/FK05/FK06 的具体映射未在官方页面核验，正文仅作示例并标 [未验证]。
5. **Workday 默认状态值**：官方文档说明状态可配置，并说明 Inactive/Hold 对交易的影响[S13]；`Draft` 仅见于客户侧 job aid，标 [未验证]。
6. **Workday 资格/淘汰对象**：公开文档未见“qualification + expiry”“disqualification 流程”的独立对象，标 [资料缺口]；不排除通过问卷、评分卡或自定义 BP 实现。
7. **Workday 删除策略**：未见物理删除说明，标 [资料缺口]。
8. **交易门禁关系**：SAP 侧资格是否直接影响 PO、Workday 侧 Risk 是否硬阻断交易，公开资料未明确；本文按“阻断经冻结/Hold/淘汰实现”处理，属设计推断。
9. **量化基准缺失**：未获取可公开验证的实施周期、成本、采用率数据，本文不提供此类数字。

---

## 12. Sources

| 编号 | 标题 | URL | 访问日期 |
|---|---|---|---|
| S1 | SAP S/4HANA Cloud ERP — Procurement 功能页（supplier management、supplier evaluation、classification and segmentation） | https://www.sap.com/products/erp/s4hana/features/procurement.html | 2026-12-03 |
| S2 | SAP Master Data Governance — 产品页（golden record、consolidation、central governance、mass change、data quality） | https://www.sap.com/products/technology-platform/master-data-governance.html | 2026-12-03 |
| S3 | SAP Ariba Supplier Lifecycle and Performance — 产品页（问卷、scorecard、Supplier 360、首选供应商） | https://www.sap.com/products/spend-management/supplier-lifecycle.html | 2026-12-03 |
| S4 | SAP Ariba Support — Supplier data integration with S/4HANA Cloud using SAP MDI（单向、单实例） | https://support.ariba.com/item/view/200017_en | 2026-12-03 |
| S5 | SAP Ariba Release Update — Supplier discontinuation / Disqualification process（SM-12984） | https://support.ariba.com/item/view/203102 | 2026-12-03 |
| S6 | SAP Ariba Support — SLP: How to create a new/custom supplier qualification form?（含 ExpirationDate / RequalificationEligibilityDate 映射） | https://support.ariba.com/Item/view/173020 | 2026-12-03 |
| S7 | SAP Ariba Support — 注册问卷周期性更新提醒（Send reminders for periodic updates） | https://support.ariba.com/item/view/200602 | 2026-12-03 |
| S8 | SAP Ariba Support — How do I deactivate a supplier in Ariba SLP?（只能 deactivate，不能删除） | https://support.ariba.com/item/view/187268 | 2026-12-03 |
| S9 | leanx.eu — SAP Table LFA1（SPERM = Centrally imposed purchasing block；LOEVM 删除标记） | https://leanx.eu/en/sap/table/lfa1.html | 2026-12-03 |
| S10 | leanx.eu — SAP Table LFM1（SPERM = Purchasing block at purchasing organization level） | https://leanx.eu/en/sap/table/lfm1.html | 2026-12-03 |
| S11 | leanx.eu — SAP Table BUT000（XDELE 中央归档标记、XBLCK 中央冻结） | https://leanx.eu/en/sap/table/but000.html | 2026-12-03 |
| S12 | Workday — Procure to Pay for Administrators: Suppliers（supplier categories/groups/connections/hierarchy、duplicate detection、Supplier Request、External Supplier Site、Prospective Supplier Request Event、门户、制裁筛查） | https://doc.workday.com/workday-education/en-us/course-manuals/procure-to-pay-for-administrators/suppliers.html | 2026-12-03 |
| S13 | Workday — Reference: Supplier Status Results（Active/Inactive/Hold 对交易的影响） | https://doc.workday.com/admin-guide/en-us/spend-management/procurement/suppliers/par1442510855608.html | 2026-12-03 |
| S14 | Workday — Setup Considerations: Suppliers（BP、查重、变更、制裁筛查、协作） | https://doc.workday.com/admin-guide/en-us/spend-management/procurement/suppliers/wfu1588674423145.html | 2026-12-03 |
| S15 | Workday — Set Up the Supplier Portal | https://doc.workday.com/admin-guide/en-us/spend-management/procurement/supplier-portal/par1444754246846.html | 2026-12-03 |
| S16 | Workday — Manage Supplier Segmentation（Supplier Status、Segmentation、Risk 三字段） | https://doc.workday.com/admin-guide/en-us/spend-management/strategic-sourcing/supplier-management/vqk1595348614899.html | 2026-12-03 |
| S17 | Workday — Search and Filter Supplier Directory（approved suppliers 经 USI 进入 WSS Directory） | https://doc.workday.com/user-guide/en-us/strategic-sourcing-sourcing-managers/supplier-management/tyg1595331858841.html | 2026-12-03 |
| S18 | Workday — Concept: Unified Supplier Integration（Procurement ↔ WSS 双向同步、Supplier Event/Change、WSS Approved 回同步） | https://doc.workday.com/admin-guide/en-us/spend-management/strategic-sourcing/supplier-management/unified-supplier-integration/concept--unified-supplier-integration.html | 2026-12-03 |
| S19 | Workday — Set Up Supplier Risk Sync（D&B、EcoVadis、OneTrust、Relish；Risk Profile） | https://doc.workday.com/admin-guide/en-us/spend-management/strategic-sourcing/supplier-management/unified-supplier-integration/set-up-supplier-risk-sync-with-workday.html | 2026-12-03 |
| S20 | Workday — Set Up Dun & Bradstreet in Strategic Sourcing（D-U-N-S、SSI、SER） | https://doc.workday.com/admin-guide/en-us/spend-management/strategic-sourcing/strategic-sourcing-admin-setup/third-party-integrations/set-up-dun-bradstreet-in-strategic-sourcing.html | 2026-12-03 |
| S21 | Workday — Concept: Scorecard Scoring Logic（加权计分） | https://doc.workday.com/admin-guide/en-us/spend-management/strategic-sourcing/events/submission-evaluations/scy1595890181273.html | 2026-12-03 |
| S22 | Workday — Compare Scorecards | https://doc.workday.com/user-guide/en-us/strategic-sourcing-sourcing-managers/supplier-management/supplier-forms/efw1595503052117.html | 2026-12-03 |
| S23 | Workday — Feature Description: Strategic Sourcing（end-to-end supplier lifecycle：onboarding → performance assessment） | https://doc.workday.com/admin-guide/en-us/workday-feature-descriptions/workday-spend-management/future--strategic-sourcing.html | 2026-12-03 |
| S24 | Workday — Strategic Sourcing & Supplier Management 产品页（onboarding、绩效评分、风险监控、供应商登录、segmentation/status/risk 看板） | https://www.workday.com/en-us/products/spend-management/strategic-sourcing-supplier-management.html | 2026-12-03 |
| S25 | Workday — Strategic Sourcing & Supplier Management 数据手册（templates、risk scorecards、approval groups、compliance surveys、scorecards、action items、supplier feedback/KPIs、master templates） | https://www.workday.com/content/dam/web/en-us/documents/datasheets/workday-strategic-sourcing-supplier-management-datasheet-enus.pdf | 2026-12-03 |
| S26 | Workday — Procurement 数据手册（single supplier master、third-party risk scoring、supplier punch-out） | https://www.workday.com/content/dam/web/uk/documents/datasheets/datasheet-workday-procurement.pdf | 2026-12-03 |