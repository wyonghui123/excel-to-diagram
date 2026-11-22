# 头部 QMS / 质量管理产品横向研究

> 版本 v1.0 · 2026-11-21 · 性质：对标研究（只读）
> 覆盖：Siemens Opcenter Quality（含 Opcenter X Quality）、MasterControl Quality Excellence、Octave Reliance（原 ETQ Reliance）、Veeva Vault QMS
> 已单独研究：SAP QM（[报告](research-sap-qm-2026-11-21.md)）、Oracle Fusion QM（[报告](research-fusion-quality-2026-11-21.md)）
> 结论先行：市场分两族——**制造执行型 QM**（SAP、Fusion、Opcenter：检验/抽样/SPC 贴着库存与产线）与**合规流程型 QMS**（MasterControl、Reliance、Veeva：不符合/CAPA/审计/培训/变更贴着文档与法规）。本平台是 ERP，P0 必须走制造执行型；合规型只借"事件 → CAPA → 有效性验证"这一层。

---

## 0. 结论摘要

1. **两族产品不能混为一谈**：Opcenter 与 SAP/Fusion 是"检验执行"起家；MasterControl/Reliance/Veeva 是"质量事件与合规流程"起家，检验往往不是核心。
2. **所有产品都遵守同一条主线**：`标准/计划 → 检验或事件 → 判定/处置 → 整改（CAPA）→ 验证关闭`。差别在"入口是检验批还是质量事件"。
3. **合规型产品的真正壁垒不是功能，而是对象关系**：不符合 ↔ 风险 ↔ CAPA ↔ 变更 ↔ 文档 ↔ 培训 ↔ 审计，六者互相引用且全程审计追踪。
4. **制造执行型的差异点在抽样与 SPC**：Opcenter 的 SPC 与在线图表最强，SAP 的动态抽样最强，Fusion 的动作规则最灵活。
5. **没有任何一家把"UD 代码"当作通用范式**：SAP 独有；Opcenter 用 NCR + 处置，Fusion 用 action rule + quality issue，Veeva 用 deviation + disposition。
6. **对本平台的直接结论**：P0 维持"检验单 + 处置 + 物料状态"；P1 再引入"质量事件（NCR）+ CAPA + 有效性验证"；SPC、审计管理、培训、文档控制明确不做。

---

## 1. 产品定位矩阵

| 产品 | 出身 | 主入口 | 行业重心 | 与本平台关系 |
|---|---|---|---|---|
| SAP QM | ERP 模块 | 检验批 | 离散/流程制造 | 对象最完整，可直接对标 |
| Oracle Fusion QM | ERP 云模块 | 检验事件 | 离散制造/供应链 | 交互与规则最接近云产品 |
| Siemens Opcenter Quality | MOM/MES | 检验 + SPC | 汽车/离散制造 | SPC 与车间执行最强 |
| MasterControl | 合规 QMS | 文档/事件 | 制药/医疗器械 | 合规流程最深 |
| Octave Reliance（ETQ） | 合规 QMS | 事件/应用套件 | 多行业 | 可配置性最强（40+ 应用） |
| Veeva Vault QMS | 生命科学云 | 质量事件 | 制药/器械 | 对象生命周期与外部协同最强 |

---

## 2. 逐产品分析

### 2.1 Siemens Opcenter Quality / Opcenter X Quality

**定位**：面向车间的质量管理（MOM/MES 体系内），强调"检验到分析、偏差处理、不合格管理"的闭环，云端版本为 Opcenter X Quality。

**核心能力**

| 域 | 内容 |
|---|---|
| 进货检验 | 基于随机样本与动态抽样表；供应商评估（交付质量、交付可靠性、价格/响应等主观项） |
| 过程检验 | SPC 模块记录制造过程检验；实时控制图、历史分析、违规自动触发动作 |
| 不合格 | NCR（不合格项报告）：记录产品/位置/资源，完整分类，驱动问题解决 |
| 投诉与抱怨 | CCM（Concern & Complaint Management）：跟踪、追溯、分析 |
| 质量行动 | QAM（Quality Action Management）：集中管理投诉行动、SPC、进货检验等 |
| 供应商质量 | 进货检验、FSI/FAI（首件）、PPAP（生产件批准） |
| 设计质量 | 与 Teamcenter 数字孪生联动（设计质量前移） |

**强项**：SPC/控制图、车间实时反馈、与 MES/PLM 的闭环；AI 辅助 SPC 与违规动作。
**弱项/代价**：偏制造现场，供应链与财务联动弱；完整能力依赖西门子生态。

### 2.2 MasterControl Quality Excellence

**定位**：受监管行业（制药、医疗器械）的合规 QMS，以文档与表单为底座。

**核心能力**

| 域 | 内容 |
|---|---|
| 文档控制 | 审批、分发、修订历史自动化 |
| 变更控制 | 变更流程与文档联动 |
| 培训控制 | 培训任务、资质与文档版本绑定 |
| 审计 | 审计计划、执行、发现项跟踪 |
| CAPA | 纠正/预防措施，关联事件与文档 |
| 投诉/事件 | 客户投诉、质量事件捕捉与分流 |
| 合规 | 电子签名、审计追踪、Part 11 等法规适配 |

**强项**：合规闭环（文档-培训-变更-审计-CAPA 一体化）、 regulated 行业开箱即用。
**弱项/代价**：检验执行、抽样、SPC 不是强项；偏"流程与证据"，不解决库存/产线判定。

### 2.3 Octave Reliance（原 ETQ Reliance）

**定位**：可配置的通用 QMS 套件，40+ 预置应用，覆盖多行业。

**核心能力**

| 域 | 内容 |
|---|---|
| 应用组合 | 文档控制、CAPA、审计、培训、供应商质量、不符合、风险、合规义务、任务、会议 |
| 不符合 | 非 conform 处理与持续改进 |
| CAPA | 根因分析、行动项、内外部干系人、SCAR（供应商纠正措施） |
| 风险 | 企业风险管理：风险识别、缓解、趋势 |
| 扩展 | 无代码应用设计器（表单/流程/规则） |
| 合规 | 审计追踪、电子签名、可配置工作流（ISO/FDA） |
| 集成 | ERP/PLM/CRM/MES 数据同步 |

**强项**：无代码可配置、应用覆盖广、供应商 SCAR 与风险联动。
**弱项/代价**：偏"流程平台"，制造现场的检验/SPC 深度不如 Opcenter/SAP；实施依赖配置治理。

### 2.4 Veeva Vault QMS

**定位**：生命科学行业云 QMS，对象生命周期与外部协同最强。

**核心对象/流程**

| 对象 | 说明 |
|---|---|
| Deviation | 偏差：偏离既定要求的事件 |
| Complaint | 投诉：客户/患者视角 |
| Lab Investigation | 实验室调查 |
| Change Control | 变更控制 |
| CAPA | 纠正预防措施 |
| Audit（内部/外部） | 审计程序、计划、发现项 |
| Quality Incident | 质量事件分诊，决定是否升级为正式事件 |
| Supplier Change Notification / SCAR | 供应商变更通知与纠正措施 |
| Effectiveness Check | 有效性验证（CAPA/变更关闭前） |
| Risk Assessment / Risk Register | 质量风险管理（矩阵、热图、定期复核） |
| APQR / QMR | 年度产品质量回顾 / 质量体系管理评审 |

**强项**：对象关系自动化（Related Record Automation）、外部用户协作、有效性验证、审计追踪、文档生成。
**弱项/代价**：价格与实施成本高；制造执行/库存联动弱；强绑定生命科学法规语境。

---

## 3. 横向对比

| 维度 | SAP QM | Fusion QM | Opcenter Quality | MasterControl | Reliance | Veeva QMS |
|---|---|---|---|---|---|---|
| 主入口 | 检验批 | 检验事件 | 检验 + SPC | 文档/事件 | 事件/应用 | 质量事件 |
| 检验计划 | 任务清单（多工序） | 计划 + 级别 | 检验标准 + 动态抽样表 | 弱 | 中 | 弱 |
| 抽样 | 固定/百分比/100/动态 | AQL/固定/百分比+跳批 | 随机样本 + 动态表 | — | 可配置 | — |
| SPC | 有（基础） | 无（OTBI 报表） | **强（实时图表/AI）** | 无 | 中 | 无 |
| 不符合载体 | 质量通知 | Quality Issue | NCR | 事件/NC | NC 应用 | Deviation/Incident |
| CAPA/8D | 通知+任务 | Quality Action | QAM | **强** | **强** | **强（含有效性验证）** |
| 供应商质量 | QIR + Q2 + 评估 | 计划 criteria + SCAR | 供应商评估 + PPAP | 中 | **强（SCAR）** | **强（风险+SCAR）** |
| 审计管理 | 独立模块 | 无 | 有 | **强** | **强** | **强** |
| 文档/培训 | 弱 | 弱 | 弱 | **强** | **强** | **强** |
| 电子签名/审计追踪 | 有 | 有（处置） | 有 | **强** | **强** | **强** |
| 外部协同 | 供应商门户 | 供应商门户 | 有限 | 有限 | 中 | **强** |
| 可配置性 | 中（配置） | 中（动作规则） | 中 | 中 | **强（无代码）** | **强（对象/生命周期）** |
| 库存/产线联动 | **强** | **强** | **强** | 弱 | 中 | 弱 |

---

## 4. 共性模式提炼

1. **事件驱动**：检验/偏差/投诉/审计发现都是"事件"，事件有来源、对象、严重度、责任人。
2. **检查与处置分离**：检验只负责"发现"，处置（use-as-is/rework/scrap/return）与整改（CAPA）是独立记录。
3. **CAPA 是独立对象**：不挂在检验单上；行动项、责任人、截止日期、验证结论各自可追踪。
4. **有效性验证（Effectiveness Check）**：Veeva 把它做成独立记录与生命周期入口；SAP 用通知任务；这是"闭环"与"假闭环"的分水岭。
5. **风险分级驱动流程**：严重度/风险矩阵决定审批层级、是否需要 CAPA、是否需要审计。
6. **文档-培训-变更联动**：合规型产品的核心；制造型产品通常留给 PLM/文档系统。
7. **外部协同**：供应商/合同制造商需要受限访问（Veeva 的外部用户、SAP/Fusion 的供应商门户）。
8. **全程审计追踪**：字段级变更、签名、状态迁移、任务分派都要留痕；这是受监管行业的硬门槛。

---

## 5. 对本平台的取舍

### 5.1 明确不做（避免过度设计）

| 能力 | 不做的理由 |
|---|---|
| 文档控制 / 培训管理 | 属合规 QMS 领域，需独立产品与法规适配 |
| 审计管理 | 独立域，P2 前无客户强需求 |
| 完整 SPC（控制图/CPK） | 需要数据采集与统计引擎，投入产出比低 |
| 动态抽样阶段（SAP DMR） | 依赖供应商质量历史，先有数据再做 |
| 40+ 应用套件式无代码平台 | 与现有元数据驱动架构重叠，且治理成本高 |

### 5.2 值得借鉴（按阶段）

| 阶段 | 借鉴对象 | 具体做法 |
|---|---|---|
| P0 | Opcenter/Fusion | 检验单 + 处置（disposition）+ 物料状态联动；已写入 P0 spec |
| P1 | Veeva/SAP | 质量事件（NCR）独立对象：来源、严重度、受影响对象、处置、根因 |
| P1 | Veeva/Reliance | CAPA 行动项（责任人/截止/状态）+ 供应商 SCAR |
| P1 | Veeva | **有效性验证**作为 CAPA/变更关闭的前置条件 |
| P2 | Opcenter/SAP | 静态抽样 + 跳批；供应商质量得分；SPC 只做只读趋势 |
| P2 | Veeva | 风险矩阵驱动审批层级（高严重度强制 CAPA） |

### 5.3 对象骨架建议（跨产品的最小公共模型）

```
QualityEvent（质量事件，P1）
├─ source：inspection / complaint / audit / manual
├─ severity / risk_level
├─ affected_objects（检验单、批次、序列、工单工序、收货、供应商、物料）
├─ disposition（accept/use_as_is/rework/scrap/return）
├─ defect（缺陷代码、数量、位置）
└─ actions → CAPA（纠正/预防/供应商）
             ├─ root_cause
             ├─ action_items（责任人/截止/状态）
             └─ effectiveness_check（验证结论 → 关闭）
```

> 这个骨架能同时承接 SAP 的通知、Fusion 的 Quality Issue、Veeva 的 Deviation、Opcenter 的 NCR；本平台 P1 建一次即可复用。

---

## 6. 风险提示

| # | 风险 | 说明 |
|---|---|---|
| R1 | 照搬合规 QMS 导致范围爆炸 | MasterControl/Veeva 的能力是数十年法规沉淀，不能作为 ERP P0 模板 |
| R2 | 事件对象与 `case` 重复 | 若 P1 建 `quality_event`，需明确与 `case` 的边界，避免两套审批/附件 |
| R3 | CAPA 只做表单不做验证 | 没有有效性验证的 CAPA 是"假闭环"，Veeva 的做法值得抄 |
| R4 | SPC 数据源缺失 | 没有设备/量具采集，控制图只能手工录入，价值有限 |
| R5 | 供应商质量依赖主数据 | 无供应商-物料质量档案，SCAR 与评分无法沉淀 |

---

## 7. 来源

- [Siemens Opcenter X Quality（中文产品页）](https://www.siemens.com/zh-cn/products/opcenter/quality-x-cloud-qms/)
- [Siemens Opcenter Quality 电子书（进货检验/SPC/CCM/QAM/供应商评估）](https://www.plm.automation.siemens.com/media/global/cz/facilitating-quality-management-with-opcenter-quality-ebook_tcm84-70951.pdf)
- [Siemens Opcenter X Quality 2607 更新（SPC 评估类型/控制图）](https://blogs.sw.siemens.com/opcenter/whats-new-opcenter-x-quality-2607/)
- [MasterControl 软件解决方案概况（文档/变更/培训/审计/CAPA/投诉）](https://www.mastercontrol.cn/assets/documents/mc-ds-solutions-overview-a4-zh-CN.pdf)
- [MasterControl Quality Excellence 产品概览](https://www.mastercontrol.cn/assets/documents/mc-so-quality-excellence-a4-zh-CN.pdf)
- [Octave Reliance（原 ETQ Reliance）产品页](https://www.octave.com/products/asset-performance-management/reliance)
- [ETQ Reliance 产品总览（CAPA/审计/供应商/风险）](https://www.etq.com/product-overview/)
- [ETQ Reliance 供应链质量与 SCAR](https://host.etq.com/supply-chain-quality/)
- [Veeva Vault QMS 功能总览](https://quality.veevavault.help/en/gr/34814/)
- [Veeva QMS 产品简介](https://www.veeva.com/resources/veeva-vault-qms-product-brief/)
