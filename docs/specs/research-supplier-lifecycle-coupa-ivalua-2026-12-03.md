# Coupa 与 Ivalua 供应商生命周期管理研究报告

> 研究对象：Coupa Supplier Management（SIM / Supplier Onboarding / Supplier Risk / Segmentation / Supplier Portal）与 Ivalua Supplier Management（SIM / Advanced SIM / Qualification / Segmentation / SPM / Risk）。
> 资料基准：厂商官方产品页与开发者文档、客户公开的供应商指南、实施方公开资料，均标注来源编号（见第 12 节）。
> 说明：客户指南描述的是“该企业配置后的流程”，不等于产品默认行为；厂商页面中的规模与收益数字属于厂商口径，本文单独标注。查不到的内容写入第 11 节资料缺口，不做推测。

---

## 1. 摘要

1. Coupa 的供应商是**扁平主档 + Supplier/SIM Sites + 大量标志位**，没有公开的父子层级对象；企业层级只以 `Parent Company` 文本属性存在[S1][S2]。
2. Coupa 的准入由 **SIM 审批 + Coupa Risk Assess/CRA 风险门槛**共同决定；风险结论未通过时可把供应商置于 `On Hold`，从而阻断采购订单[S1][S7][S9][S10]。
3. Coupa 公开可见的“分级/首选”形态是 `Strategic Supplier`、`Preferred Commodities`、`Tags`、`Diversity Type`、`Savings (%)` 与社区评分，**未发现可配置的动态分层模型或独立的首选认定流程**[S1][S4][S5]。
4. Ivalua 以 **Golden Record + 可扩展层级 + 动态分层**为核心；Supplier Master Data Management 明确五个流程：Create、Extend、Update、Block/Deactivate、Reactivate[S13]。
5. Ivalua 把**注册与资格分离**：注册收集法律实体、制裁声明、证书与第三方合规筛查；资格再按 InfoSec、国家/服务、CSR 等要求追加问卷；证书到期触发刷新[S18][S13]。
6. Ivalua Risk Center 覆盖供应商、次级供应商网络与合同三个层级，聚合 D&B、Moody's、EcoVadis、Prewave 等外部信号并自动重算风险分[S16][S12]。
7. 对本项目的结论：**party → party_relation(role='vendor') → vendor_account 三层成立**；`process_type` 必须覆盖 extend / qualification / preferred / block / deactivate / reactivate；资格与首选应是带有效期、范围与来源流程的**投影**，而不是主档布尔字段（分析，见第 10 节）。

---

## 2. 厂商定位与产品模块

| 维度 | Coupa | Ivalua |
|---|---|---|
| 平台定位 | AI 原生总支出管理平台，供应商管理隶属于 Source-to-Contract[S4][S5] | 端到端 S2P 套件，供应商管理是独立能力域[S11][S20] |
| 供应商主档 | Supplier Information Management（SIM）[S5] | Supplier Information Management（SIM）与 Advanced SIM[S11] |
| 准入门户 | Coupa Supplier Portal（CSP，供应商免费使用）+ Coupa Supplier Network（CSN）[S3][S1] | Ivalua Supplier Portal（客户品牌化门户）[S18][S19] |
| 风险 | Coupa Risk Assess（CRA）、Coupa Risk Aware、第三方筛查集成[S4][S7][S10] | Supplier Risk Management / Risk Center[S11][S16] |
| 绩效 | 供应商绩效反馈、Community Intelligence、Post Award Contract Management 中的 Relationship Scorecard[S4][S8] | Supplier Performance Management（SPM）评分卡与评估活动[S11][S12] |
| 分层/分级 | 标志位组合：Strategic Supplier、Preferred Commodities、Tags、Diversity[S1] | 可配置动态供应商分层（strategic importance / risk / performance）[S14][S15] |
| 问题闭环 | 风险行动计划、风险摘要审批[S7] | Supplier Issues Management + Improvement Plans[S11][S12] |
| 主数据治理 | 导入/API 维护，未见公开的去重合并产品化说明[S1][S2] | Golden Record、重复检测、合并与可审计变更[S13][S12] |

> Coupa 的供应商管理模块在官方页面被拆为 Supplier Adoption、SIM、Third-Party Risk Management、Supply Chain Risk Monitoring、Supplier Diversity、Supplier Insights[S5]。Ivalua 则把 SIM、SRM、SPM、Issues、Collaboration 作为并列能力呈现[S11]。

---

## 3. 对象与数据模型

### 3.1 Coupa

| 对象/概念 | 公开可见事实 | 来源 |
|---|---|---|
| Supplier 主档 | 单一扁平记录，包含名称、编号、状态、税号、DUNS、主要联系人、付款方式、Remit-To、货币等 | [S1][S2] |
| 状态 | `active` / `inactive` / `draft`；`On Hold` 为独立阻断标记 | [S1][S2] |
| 企业层级 | 仅 `Parent Company` / `Parent Business Entity Name` 文本属性，无父子对象 | [S1] |
| 站点 | SIM Sites（供应商站点）随主档返回，可承载地址/联系人/银行等关系信息 | [S2] |
| 分类/分级 | `Tags`、`Preferred Commodities`、`Strategic Supplier`、`Diversity Type`、`Content Groups`、`ICT Supplier`、`One Time Supplier`、`Scope Three Emissions`、`Exempt from Risk Aware` | [S1] |
| 联系人 | 主联系人 + 联系人集合；CSP 侧维护门户用户 | [S1][S2][S3] |
| 银行/收款 | `Payment Method`、`Remit-To`、API 的 separate remit-to；银行信息在 SIM 准入中采集 | [S1][S2][S9] |
| 风险属性 | 风险评分、风险摘要、风险问卷结果作为关联信息返回 | [S2][S7][S10] |
| 社区画像 | Community Intelligence 提供跨客户的使用与评价信号（厂商能力） | [S4][S5] |

**关键判断**：Coupa 没有公开的“供应商层级对象”。多组织、多地点语义通过 **Sites** 表达；集团关系只靠文本字段，无法承载股权、合并、跨实体审批等结构[S1][S2]。这与 Ivalua 的显式层级模型形成鲜明对照。

### 3.2 Ivalua

| 对象/概念 | 公开可见事实 | 来源 |
|---|---|---|
| Golden Record | 全公司唯一、权威的供应商记录；支持重复检测、合并、第三方数据 enrichment | [S13] |
| 层级 | 支持供应商层级与“扩展”到新业务单元/地区/法人实体的关系 | [S11][S13] |
| 注册档案 | 法律实体、地址、联系人、税号、银行、证书、合规声明 | [S18] |
| 分类/分层 | 可配置分层模型，条件可用 spend、category、strategic importance、risk、criticality、performance | [S14][S15] |
| 联系人 | 门户内联系人列表；公司管理员可维护联系人 | [S18] |
| 银行 | 注册阶段采集银行信息；变更走门户/审批 | [S18][S13] |
| 证书 | 保险、SOC、业务连续性、HSSE、InfoSec、CSR、QMS 等，带到期与刷新机制 | [S18][S13] |
| 风险档案 | 风险类型、指标、问卷、评分卡可配置；覆盖供应商、次级供应商、合同 | [S12][S16] |
| 绩效档案 | 评分卡、评估活动、纠正措施、改进计划 | [S11][S12] |

### 3.3 模型差异小结

| 维度 | Coupa | Ivalua |
|---|---|---|
| 层级 | 扁平 + Parent Company 文本 | 原生层级 + Extend 关系 |
| 地点 | SIM Sites | 实体/业务单元扩展（站点模型公开细节不足） |
| 分类 | 固定标志位 + 标签 | 可配置动态分层，可重算 |
| 身份 | CSP 账号 | 门户账号 + Golden Record |
| 合规证据 | 证书/保险/风险问卷（客户配置） | 证书库 + 到期刷新 + 第三方筛查 |

---

## 4. 生命周期流程

| 阶段 | Coupa | Ivalua |
|---|---|---|
| 请求/发起 | 供应商通过 CSP 自助注册或被采购方邀请；内部请求表单细节公开不足[S3][S9] | 供应商在客户门户自助注册，或由采购方邀请[S18][S19] |
| 注册 | 填写公司、税务、银行、联系人、证书与合规声明；提交进入审批[S9][S10] | 通用问卷 + 制裁声明 + 证书问卷/上传 + IntegrityNext 等第三方筛查[S18] |
| 审批 | `Submit for Approval` → `Pending Approval` → 批准/退回[S9][S10] | 可配置审批路由，按 ERP/系统、品类、地区等设置审批人[S13][S18] |
| 资格 | 无公开独立资格对象；以 CRA 风险问卷与 SIM 审批承担准入判断[S10][S7] | 注册之外追加资格问卷：InfoSec、国家/服务特定、CSR[S18] |
| 分级 | Strategic/Preferred Commodities/Tags/Diversity 标志[S1] | 动态分层，按 spend/category/risk/performance 持续重算[S14][S15] |
| 绩效 | PACM Relationship Scorecard、社区绩效反馈[S8][S4] | SPM 评分卡与评估活动[S11][S12] |
| 风险 | CRA 固有/残余风险、Risk Aware 持续监控[S7][S4] | Risk Center 多层级风险与外部数据源[S16] |
| 停用/淘汰 | `inactive`、`On Hold`；恢复通过重新激活[S1][S2] | Block（临时阻止交易）→ Deactivate（永久退休）→ Reactivate（重新验证）[S13] |
| 变更 | 通过 SIM/门户更新，需审批[S9][S10] | Update 流程 + 门户变更申请 + 可审计[S13][S18] |

> 生命周期形态差异：Coupa 更接近“**主档状态 + 审批 + 风险门槛**”，Ivalua 更接近“**主数据流程 + 关系扩展 + 独立资格/绩效/风险能力**”。

---

## 5. 资格与准入

### 5.1 Coupa：审批 + 风险门槛，而非独立资格对象

| 要素 | 公开事实 | 来源 |
|---|---|---|
| 采集内容 | SIM 收集银行信息与政府注册信息；CRA 收集风险问卷 | [S9][S10] |
| 审批状态 | 提交后进入 Pending Approval，由采购方审批 | [S9][S10] |
| 风险分层 | 新供应商先算固有风险（风险域 + 国家），分低/中/高，再尽调得残余风险 | [S7] |
| 准入门槛 | 风险摘要审批未通过时，准入被置于 on hold | [S7] |
| 持续监控 | 外部数据源 + 社区信号持续监控，高风险可 on hold 或寻找替代供应商 | [S4][S7] |
| 资格有效期 | 公开资料未提供统一的“资格有效期/再认证”对象[S1][S10] | [资料缺口] |
| 评分模型 | CRA 有风险评分，但公开资料未给出资格评分卡与阈值配置 | [资料缺口] |

> 结论：Coupa 的“资格”是**准入审批 + 风险结论**的组合，且很大程度依赖客户配置（Qualcomm、Solenis 的实施指南均描述各自流程）[S9][S7]。这与 Ariba 的资格矩阵、Fusion 的资格领域/评分模型不在同一抽象层级。

### 5.2 Ivalua：注册门槛与资格要求分离

| 要素 | 公开事实 | 来源 |
|---|---|---|
| 注册问卷 | 通用公司问卷、制裁声明、证书问卷与上传 | [S18] |
| 第三方筛查 | IntegrityNext 等合规筛查 | [S18] |
| 资格问卷 | 按 InfoSec、国家/服务特定要求、CSR 追加 | [S18] |
| 证书类型 | 保险（含核能/英国要求）、SOC、业务连续性、HSSE、InfoSec、CSR、QMS | [S18] |
| 有效期 | 证书有到期日，系统按计划刷新/提醒 | [S13] |
| 再认证 | 通过 scheduled refresh 与重新验证完成 | [S13] |
| 评分/阈值 | 公开资料未披露资格评分卡与通过阈值 | [资料缺口] |

### 5.3 共性

- 两者都把**合规证据（证书、保险、制裁声明）**作为准入材料，而不是只填公司信息[S9][S18]。
- 两者都让**风险/合规结论能够阻断业务**：Coupa 用 `On Hold`，Ivalua 用 `Block`[S1][S13]。
- 差异在于：Coupa 把资格折叠进审批与风险；Ivalua 把资格做成可追加的问卷集合。

---

## 6. 首选/战略供应商与淘汰机制

| 机制 | Coupa | Ivalua |
|---|---|---|
| 战略标识 | `Strategic Supplier` 布尔标志[S1] | 动态分层中的 strategic 段位[S14][S15] |
| 首选表达 | `Preferred Commodities` 指定优先品类 + `Savings (%)`[S1] | 分层/品类策略驱动，未见独立“首选认定”对象[S14] |
| 认定流程 | 公开资料未发现独立的首选认定工作流[S1][S5] | 公开资料未发现独立的首选认定工作流[资料缺口] |
| 分级治理 | 标志由主档维护，可批量导入[S1] | 分层模型可配置、可重算，可由 IVA 建议调整[S15] |
| 淘汰 | 无公开 Disqualification 流程；通过 `inactive` 停用[S1][S2] | Deactivate 为永久退休，需重新验证才能 Reactivate[S13] |
| 临时阻断 | `On Hold` 阻断 PO[S1] | Block 临时阻止交易，可与 Deactivate 区分[S13] |

**判断**：Coupa 的“首选”是**主档属性 + 品类偏好**，缺少流程与有效期语义；Ivalua 的“首选”隐含在**分层结果**中，同样不是独立认定流程。两者都不同于 Ariba 的 Preferred Supplier 流程。

---

## 7. 绩效与风险管理

### 7.1 绩效

| 维度 | Coupa | Ivalua |
|---|---|---|
| 评分卡 | PACM Relationship Scorecard：21 个问题映射 6 个 KPI（EHS、Planning、Delivery、Local Content、Innovation、Cost & Cashflow）[S8] | SPM 评分卡与评估活动，可配置 KPI[S11][S12] |
| 量表 | 1–4 分（1 Poor / 2 Below / 3 Meets / 4 Exceeds），数字化得分 1.1–3.9[S8] | 公开资料未披露统一量表[资料缺口] |
| 数据来源 | 干系人问卷、合同执行、跨客户社区 KPI 对比（厂商能力）[S8][S4] | 评估活动、交易/绩效数据、scorecard 趋势[S14][S12] |
| 运行节奏 | SBR/SPM 例会与定期评分[S8] | 周期性评估活动与持续更新[S12] |
| 结果用途 | 供应商改进、合同治理[S8] | 纠正措施、改进计划、反馈进入分层[S12][S14] |

### 7.2 风险

| 维度 | Coupa | Ivalua |
|---|---|---|
| 风险层级 | 供应商级；供应链接续风险由 Risk Aware 监控[S4][S7] | 供应商、次级供应商网络、合同三级[S11][S16] |
| 风险域 | InfoSec、ABAC、GDPR、财务、地缘、灾难等[S4][S7] | 财务、地理、合规、可持续、绩效、InfoSec[S16] |
| 外部数据源 | 第三方筛查（如 Interos）、社区数据、公开数据[S7][S4] | D&B、Moody's、EcoVadis、Prewave 等[S16][S17] |
| 评分方式 | 固有风险 → 残余风险；Supplier Health Score = 固有 + 残余 + 绩效 KPI[S7] | 自动生成风险分，按计划或事件触发更新[S16] |
| 处置闭环 | 风险摘要审批、行动计划、On Hold[S7] | Issues Management、Improvement Plans、Block[S12][S13] |
| 持续监控 | 是，持续监控外部信号[S4] | 是，Risk Center 持续更新[S16] |

### 7.3 问题闭环

- Ivalua 把 **Supplier Issues Management** 与 **Improvement Plans** 作为独立对象，问题可指派、跟踪、关闭，并回写绩效/分层[S11][S12]。
- Coupa 的闭环主要体现在**风险行动计划 + 风险摘要审批 + On Hold**，以及 PACM 的合同治理会议[S7][S8]；未见独立的“供应商问题单”对象[资料缺口]。

---

## 8. 治理

| 维度 | Coupa | Ivalua |
|---|---|---|
| 审批 | SIM 提交审批、风险摘要审批；审批链按客户配置[S9][S7] | 可配置工作流与审批路由，可按 ERP/系统、品类、地区设置[S13][S18] |
| 角色与权限 | 采购方角色 + 供应商门户角色；CSP 公司管理员[S3][S18] | 供应商公司管理员维护联系人；采购方按域授权[S18] |
| 审计 | 公开资料未披露字段级审计日志与留痕范围[资料缺口] | 主数据变更可审计；合并/去重有记录[S12][S13] |
| 门户 | CSP（免费）+ 现代化 Supplier Portal + Supplier Workbench[S3][S6] | 客户品牌化 Supplier Portal：档案、任务、证书、变更申请、合同、招标[S18][S19] |
| 集成 | 开放网络、API、CSV 导入[S1][S2] | 多 ERP 连接与系统级审批规则[S13] |
| 供应商体验 | 自助注册、订单确认、开票、目录[S3] | 注册、资格、投标、合同、绩效协同[S18][S19] |

---

## 9. 与 SAP Ariba / Oracle Fusion 的对照

> Ariba 与 Fusion 两列基于本项目既有研究（`research-supplier-lifecycle-ariba-2026-12-03.md`、`research-supplier-lifecycle-fusion-2026-12-03.md`），不新增外部推断。

| # | 维度 | SAP Ariba | Oracle Fusion | Coupa | Ivalua |
|---|---|---|---|---|---|
| 1 | 产品组合 | SLP + Supplier Risk + Business Network | Supplier Management + SQM + Portal + Risk | SIM + CRA/Risk Aware + CSP | SIM/ASIM + SRM + SPM + Risk Center |
| 2 | 核心建模 | 供应商档案 + 流程项目 | 全局供应商 + Address + Site + 注册单 + 资格 | 扁平主档 + Sites + 标志位 | Golden Record + 层级 + 动态分层 |
| 3 | 企业层级 | 供应商组织 + 分组标签，非强层级 | Site 承载业务单元关系 | 仅 Parent Company 文本[S1] | 原生层级 + Extend[S13] |
| 4 | 站点/地点 | 地址与联系人 | Site 为交易控制单元 | SIM Sites[S2] | 实体/业务单元扩展（站点细节不足） |
| 5 | 分类/分级 | 品类、多样性标签 | 业务分类 + 资格领域 | Tags/Preferred Commodities/Diversity[S1] | 可配置动态分层[S14] |
| 6 | 注册入口 | 自请求/内部发起 + ANID | 注册 URL + 一次性访问码 | CSP 自助/邀请[S3][S9] | 客户门户自助[S18] |
| 7 | 交易门禁 | 资格影响寻源邀请；交易由 ERP/网络控制 | Prospective vs Spend Authorized + Site 控制（硬门禁） | On Hold 阻断 PO[S1] | Block 阻止交易[S13] |
| 8 | 资格模型 | 模板化问卷 + 资格矩阵 | 问题库 + 资格领域 + 评分模型 + 淘汰项 | 无独立对象；SIM 审批 + CRA[S10] | 注册后追加资格问卷[S18] |
| 9 | 有效期/再认证 | 资格到期与再认证 | 有效期 + 到期提醒 + 再认证，结论不可重叠 | 公开资料未提供统一机制[资料缺口] | 证书到期 + scheduled refresh[S13] |
| 10 | 首选/战略 | 独立 Preferred Supplier 流程 | 未见独立认定流程 | 主档标志，无认定流程[S1] | 分层结果，无独立认定流程[S14] |
| 11 | 绩效 | SPM 评分卡/KPI/调研 | Assessments + 评分卡 | PACM Scorecard + 社区 KPI[S8] | SPM 评分卡 + 评估活动[S12] |
| 12 | 风险 | Supplier Risk：600k+ 数据源、200+ 事件 | 风险属性 + Purchasing Hold | CRA/Risk Aware + 第三方筛查[S4][S7] | Risk Center + D&B/Moody's/EcoVadis/Prewave[S16] |
| 13 | 淘汰/停用 | 独立 Disqualification 流程 | Inactive / 合并 | inactive / On Hold，无淘汰流程[S1] | Block / Deactivate / Reactivate[S13] |
| 14 | 治理与门户 | 模板管理 + Business Network | AMS 审批 + Supplier Portal | 审批配置 + CSP[S3][S9] | 可配置审批 + 品牌化门户[S13][S18] |
| 15 | 主数据去重 | ANID 网络身份 | D-U-N-S / 税号查重 | DUNS/税号字段，去重规则未公开[S1] | 重复检测 + 合并 + Golden Record[S13] |

**横向结论**：
- 在“资格”这一维度，Ariba 与 Fusion 都把它做成一等对象；Coupa 折叠进审批与风险，Ivalua 折叠进问卷与证书管理[S1][S10][S18]。
- 在“层级/站点”维度，Fusion 的 Site 与 Ivalua 的 Extend 最接近本项目的 `vendor_account` 语义；Coupa 的 Sites 次之；Ariba 更依赖流程与网络身份。
- 在“首选/淘汰”维度，只有 Ariba 提供了完整的独立流程；Coupa、Ivalua、Fusion 都以标志、分层或状态表达。

---

## 10. 对本项目对象模型的启示

### 10.1 三层模型校验

- **party**：Ivalua Golden Record 与重复检测证明“身份层”必须独立于交易关系存在[S13]；Coupa 把 DUNS/税号放在主档，但没有合并治理[S1]。
- **party_relation(role='vendor')**：Ivalua 的 Extend 流程（进入新业务单元/地区/法人实体）说明“关系”是独立生命周期，不应塞进供应商主档[S13]。
- **vendor_account**：Coupa SIM Sites 与 Fusion Site 都表明“可与某采购组织交易的账户/站点”是独立对象，承载地址、联系人、银行、交易控制[S2]。

结论：三层结构可同时容纳 Coupa 的“主档 + 站点”与 Ivalua 的“主档 + 关系扩展”，优于任一厂商的单层实现。

### 10.2 单一 supplier_lifecycle_process + process_type

Ivalua 的五个主数据流程可直接映射为 `process_type`[S13]；Ariba 的流程项目进一步说明资格、首选、淘汰都应是独立流程实例。建议枚举至少覆盖：

| process_type | 触发 | 产物 |
|---|---|---|
| `onboarding` | 新供应商注册 | 新建 party/vendor_account |
| `extend` | 进入新业务单元/地区/法人 | 新增 party_relation 或 vendor_account |
| `update` | 档案变更 | 变更单 + 审批 + 审计 |
| `qualification` | 准入或周期复评 | 资格投影 + 有效期 |
| `preferred_designation` | 业务认定 | 首选投影 + 生效范围 |
| `performance_review` | 周期评估 | 绩效结论 + 改进计划 |
| `risk_assessment` | 新供应商/事件触发 | 风险结论 + 处置 |
| `block` / `deactivate` | 暂停/终止合作 | 交易阻断或永久停用 |
| `reactivate` | 恢复合作 | 重新验证后恢复 |

### 10.3 投影设计

| 投影 | 必备字段（建议） | 依据 |
|---|---|---|
| `supplier_qualification` | qualification_type、scope（品类/站点/业务单元）、status、score、conclusion、valid_from、valid_to、next_review、evidence_ref、source_process_id | Fusion 有效期与结论、Ariba 资格矩阵、Ivalua 证书刷新[S18][S13] |
| `supplier_preferred` | scope（品类/站点）、effective_from、effective_to、source_process_id、status | Coupa 的 Preferred Commodities 只有属性、无有效期[S1]；Ariba 有独立认定流程 |
| `supplier_segment`（P1） | segment_type、segment_value、calculated_at、inputs_hash | Ivalua 动态分层可重算[S14][S15] |
| `supplier_risk`（P1） | risk_domain、inherent_score、residual_score、level、assessed_at、source | Coupa Health Score、Ivalua Risk Center[S7][S16] |

### 10.4 分阶段建议

| 优先级 | 建议 | 理由 |
|---|---|---|
| **P0** | vendor_account 下建 site / contact / bank / tax registration 子对象 | Coupa SIM Sites、Fusion 三级模型均证明其必要性[S2] |
| **P0** | `process_type` 覆盖 onboarding/extend/update/qualification/preferred/block/deactivate/reactivate | Ivalua 五流程 + Ariba 流程项目[S13] |
| **P0** | 资格投影带 status/score/validity/evidence/source_process_id，并能被交易门禁消费 | Coupa On Hold、Ivalua Block 证明“结论必须能阻断交易”[S1][S13] |
| **P0** | 变更与再认证走独立流程实例，历史结论不可原地修改 | Fusion Finalize 不可变、Ivalua 可审计[S12] |
| **P1** | 增加 `supplier_segment` 时间序列投影，支持动态重算 | Ivalua 可配置动态分层[S14][S15] |
| **P1** | `supplier_preferred` 作为带生效期的投影，而非主档布尔 | Coupa 仅有属性、缺流程与有效期[S1] |
| **P1** | 风险对象按供应商/次级供应商/合同分层；问题与改进行动独立建模 | Ivalua Risk Center + Issues/Improvement Plans[S11][S16] |
| **P1** | 企业层级（parent_of）放 party_relation，而非 vendor_account | Coupa 只有 Parent Company 文本，暴露了主档承载层级的不足[S1] |
| **P2** | 门户身份 = party 门户账号 + vendor_account 关系，支持一个供应商服务多采购方 | CSP/ANID/Uniper 门户均为此形态[S3][S19] |
| **P2** | 外部标识（DUNS/Tax ID/ERP code）与查重合并、Golden Record 治理 | Ivalua 重复检测与合并[S13] |
| **P2** | 多样性/ESG/Scope 3 等分类扩展 | Coupa 已有对应字段[S1] |
| **P2** | 外部风险数据源连接器与持续监控 | D&B/Moody's/EcoVadis/Prewave[S16] |

---

## 11. 资料缺口

**Coupa**
1. SIM 的字段级数据字典、必填规则与校验规则未完整公开（仅有导入/API 字段清单）[S1][S2]。
2. 审批链的默认配置、审批人角色与升级规则未公开；客户指南均为配置后流程[S9][S7]。
3. 字段级审计日志、历史留痕范围未公开[资料缺口]。
4. 供应商分层（segmentation）是否支持可配置模型与自动重算，公开资料仅有标志位与社区评分，**未验证**[S1][S4]。
5. 资格的评分卡、通过阈值、有效期与再认证机制，公开资料未提供[资料缺口]。
6. 首选供应商是否存在独立认定流程，公开资料未发现，**未验证**[S1][S5]。
7. `On Hold` 的精确作用范围（PO、发票、寻源邀请）公开描述有限[S1]。
8. 供应商去重/合并规则未公开[S1]。

**Ivalua**
1. 供应商对象的数据字典、状态枚举与字段级校验未公开[资料缺口]。
2. 资格评分模型、通过阈值、有效期长度未公开[S18]。
3. 首选供应商是否存在独立认定流程，公开资料未发现，**未验证**[S14]。
4. 站点（site）模型与多地点交易控制细节未公开[资料缺口]。
5. 淘汰（deactivate）后的数据保留、重新激活条件与审批要求仅有概述[S13]。
6. 次级供应商（sub-tier）数据模型与采集方式未公开[S16]。
7. API 与集成清单未在本次资料中获取[资料缺口]。

**通用**
1. Gartner/Forrester 完整报告在付费墙后，本文只使用厂商公开引用的结论，未引用具体评分[S20]。
2. Coupa/Ivalua 客户指南描述的是企业配置结果，不能等同于产品默认行为[S9][S7][S18]。
3. 厂商公布的规模与收益数字（如社区供应商数、风险盲区降低比例）属于厂商口径，未独立验证[S5][S6]。
4. 部分 Coupa 文档页面受访问限制，字段级信息以可获取的导入/API 文档为准[S1][S2]。

---

## 12. Sources

| 编号 | 标题 | URL | 访问日期 |
|---|---|---|---|
| S1 | Coupa Developer Documentation — Suppliers Import | https://docs.coupa.com/en/developer-documentation/coupa-core-flat-files-csv/flat-file-csv-import/suppliers-import | 2026-12-03 |
| S2 | Coupa Developer Documentation — Supplier Information API | https://docs.coupa.com/en/developer-documentation/the-coupa-core-api/resources/reference-data-resources/supplier-information-api-supplier_information | 2026-12-03 |
| S3 | Coupa for Suppliers Glossary（CSP / Coupa Verified Supplier） | https://docs.coupa.com/en/supplier-documentation/coupa-for-suppliers/coupa-for-suppliers-glossary | 2026-12-03 |
| S4 | Coupa — Supplier Risk & Performance 产品页 | https://www.coupa.com/products/source-to-contract/supplier-risk-performance/ | 2026-12-03 |
| S5 | Coupa — Supplier Management 产品页（FR） | https://www.coupa.com/fr/produits/supplier-management | 2026-12-03 |
| S6 | Coupa — January 2026 Product Release | https://www.coupa.com/product-release/january-2026/ | 2026-12-03 |
| S7 | Solenis — Supplier Risk Assessment Protocol（PDF） | https://sustainability.solenis.com/globalassets/resources/sustainability--regulatory-library/solenis-risk-assessment--management-protocol.pdf | 2026-12-03 |
| S8 | Tullow Oil — Supplier Post Award Contract Management (PACM) Overview（PDF） | https://www.tullowoil.com/media/nn4n3qee/supplier_pacm_summary_guide_external_version.pdf | 2026-12-03 |
| S9 | Qualcomm — Coupa Supplier Onboarding (SIM) User Guide（PDF） | https://sp.qualcomm.com/procurement/TandC/QC_Coupa_Supp_onboarding.pdf | 2026-12-03 |
| S10 | Qualcomm — Coupa Risk Assess (CRA) User Guide（PDF） | https://sp.qualcomm.com/procurement/TandC/QC_Coupa_Supp_Thirdparty.pdf | 2026-12-03 |
| S11 | Ivalua — Supplier Management 产品页 | https://www.ivalua.com/solutions/business/supplier-management/ | 2026-12-03 |
| S12 | Ivalua — Supplier Information Management Software Datasheet | https://info.ivalua.com/datasheet/supplier-information-management-software-datasheet | 2026-12-03 |
| S13 | Ivalua — Supplier Master Data Management: The Complete Guide | https://www.ivalua.com/blog/supplier-master-data-management/ | 2026-12-03 |
| S14 | Ivalua — Supplier Segmentation: Models, Criteria, and How To Do It | https://www.ivalua.com/blog/supplier-segmentation/ | 2026-12-03 |
| S15 | Ivalua — Supplier Management: AI Use Cases & Examples | https://www.ivalua.com/blog/ai-supplier-management/ | 2026-12-03 |
| S16 | Ivalua — Vendor Risk Management: Definition and Strategies | https://www.ivalua.com/blog/vendor-risk-management/ | 2026-12-03 |
| S17 | Ivalua — Vendor Risk Assessment: How to Build the Process | https://www.ivalua.com/blog/vendor-risk-assessment/ | 2026-12-03 |
| S18 | Uniper — Ivalua Supplier Management Guide (EN)（PDF） | https://www.uniper.energy/sites/default/files/2025-05/Ivalua%20Supplier%20Management%20Guide%20%28EN%29.pdf | 2026-12-03 |
| S19 | Uniper — Supplier Information（Ivalua Supplier Portal） | https://www.uniper.energy/about-uniper/procurement/supplier-information | 2026-12-03 |
| S20 | Ivalua — 官网首页（分析师认可） | https://www.ivalua.com/ | 2026-12-03 |

> 内部参照（非公开来源，不计入编号）：`research-supplier-lifecycle-ariba-2026-12-03.md`、`research-supplier-lifecycle-fusion-2026-12-03.md`，均位于本目录。