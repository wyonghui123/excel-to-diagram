# Oracle Fusion 质量管理模块研究

> 版本 v1.0 · 2026-11-21 · 性质：对标研究（只读，不含代码改动）
> 证据来源：Oracle Fusion Cloud SCM《Using Quality Management》26B（G51992-01）与官方 Data Sheet
> 关联：`research-fusion-integration-2026-11-15.md`、`research-fusion-intercompany-2026-11-19.md`
> 结论先行：Fusion 把质量拆成**两段闭环**——前半段「检验管理」（定义要求 → 收货/WIP 在线检验 → 结果判定），后半段「质量议题与行动」（不符合 → CAPA/8D → 变更单）。真正驱动业务的是**检验计划 + 检验级别 + 动作规则**三件套，而不是一张检验单。

---

## 0. 结论摘要

1. **四步闭环**：Define（定义要求）→ Identify（识别不符合）→ Analyze（分析）→ Correct（纠正）。前两步 = Quality Inspection Management，后两步 = Quality Issues and Actions Management。
2. **检验是"计划驱动"的**：没有匹配的已批准检验计划，收货/WIP 在线检验会**直接停住**，不是"可选做"。
3. **五种计划类型**：Receiving / Work in Process / Inventory / Resource / Asset；只有 Receiving 与 WIP 支持抽样与跳批，其余强制 100%。
4. **抽样三种模式**：ANSI/ASQC Z1.4（AQL 接收质量限）、固定样本数、百分比；判定粒度是**整批**（一个样本不合格即整批拒收）。
5. **动作规则（Action Rule）是模块的核心引擎**：结果保存时可按条件改物料状态、建质量议题、建问题报告、发消息、抛事件、发通知、建维护工单。
6. **不符合的载体是 Quality Issue**，不是"检验单状态"；质量议题自动携带受影响对象（检验、收货、工单工序、资源、物料、库位等），再派生 Quality Action（CAPA/8D/5Why/供应商 SCAR），并可挂变更单。
7. **合规侧**：质量处置支持电子签名与电子记录，权限按职责分离（质量工程师 / 质量分析师 / 收货员 / 仓库员 / 生产操作员）。

---

## 1. 模块全景

```
Quality Management
├─ Quality Inspection Management（Define + Identify）
│  ├─ Inspection Characteristics（检验特征/检验项）
│  ├─ Inspection Characteristic Groups（特征组）
│  ├─ Inspection Levels（检验级别：全检/抽样/跳批）
│  ├─ Inspection Plans（检验计划：5 类型 + 版本 + 状态 + 适用条件 + 规格 + 动作规则）
│  └─ Inspections（检验单：在线 inline / 临时 ad hoc + 结果 + 判定）
└─ Quality Issues and Actions Management（Analyze + Correct）
   ├─ Quality Issues（质量议题：不符合/设计失效/问题报告）
   ├─ Quality Actions（质量行动：CAPA/失效分析/审计发现）
   ├─ Problem Reports（问题报告，PLM 视角）
   ├─ Corrective Actions（纠正措施，PLM 工作流）
   └─ 工作流 / 任务 / 审批 / 电子签名 / 审计 / OTBI 报表
```

---

## 2. 对象模型（检验侧）

| 对象 | 关键内容 | 设计要点 |
|---|---|---|
| Inspection Characteristic | 检验项名称、数据类型（数值/文本/布尔/日期）、目标值、上下限/公差、单位、必填 | 可被多个计划复用；停用后历史结果仍可追溯 |
| Characteristic Group | 特征分组 | 计划可按组批量挂检验项 |
| Inspection Level | 全检或抽样；抽样类型（AQL/固定数/百分比）；每样本用量与单位；跳批计划 | 仅 Receiving、WIP 可配置非 100%；跳批仅 Receiving |
| Inspection Plan | 计划类型、组织、物料/物料目录、适用条件（criteria）、规格（specifications）、动作规则、版本、状态 | 只有 **Approved** 可用于检验；状态：New / Approved / On hold / Obsolete |
| Inspection | 来源单据、批次/序列、样本数、逐样本结果、接受/拒收数量、判定、电子签名 | 在线检验由收货/WIP 触发；临时检验手工发起 |
| Action Rule | IF 条件（基于检验特征结果）+ THEN/ELSE 动作 | 检验结果保存时执行，是"检验 → 业务后果"的唯一通道 |

### 2.1 计划类型与触发方式

| 计划类型 | 覆盖对象 | 检验方式 | 典型触发 |
|---|---|---|---|
| Receiving | 仓库收货物料 | 仅**在线**检验 | 收货单（PO / RMA / 调拨 / 在途）走"检验必需"路由 |
| Work in Process | 工单执行 | 在线 + 临时 | 工序完工/报工 |
| Inventory | 库存物料 | 仅**临时**检验 | 质量工程师主动发起（盘点、复检、客诉追溯） |
| Resource | 车间设备/机器 | 仅**临时**检验 | 设备点检、保养后确认 |
| Asset | 资产/资产组/物料/物料类别 | 仅**临时**检验 | 维护工单场景，可自动建维护工单 |

### 2.2 计划匹配优先级（关键实现细节）

- Receiving：Quality Inspection Management → Purchasing → Inventory → Planning
- Work in Process：Quality Inspection Management → Planning → Inventory → Purchasing
- 计划适用条件按类型不同：
  - Receiving：供应商 + 供应商地点（采购订单）；或来源组织（在途调拨/退货/调拨单）
  - Inventory：子库存 + 货位
  - WIP：工序编码 / 工序序号 / 派工状态
  - Asset：工单类型/子类型、工艺路线、工序

> 这意味着"一张计划打天下"不可行，必须有**条件匹配 + 优先级**的解析器，否则会出现多条计划命中时的歧义。

---

## 3. 抽样与判定规则

| 抽样类型 | 规则 | 判定 |
|---|---|---|
| ANSI/ASQC Z1.4（AQL） | 按批量查表得出样本量与接收/拒收数 | 不合格样本数 ≥ 拒收数 → 整批拒收 |
| Fixed Count | 固定抽 N 个样本，与批量无关 | 任一样本不合格 → 整批拒收 |
| Percentage | 按总量百分比抽样 | 同上，整批判定 |
| 不抽样（100%） | 逐单位检验 | 逐单位分别接受/拒收 |

补充约束：
- 跳批（Skip Lot）只对 Receiving 生效，按跳批计划决定"检几批、跳几批"。
- WIP 序列件在百分比/固定数模式下，"全检"选项仅对完工量 < 800 可用。
- 无匹配计划时在线检验**阻塞**业务，不会静默放行。

---

## 4. 检验执行流程

### 4.1 收货在线检验（主流程）

```
PO/RMA/调拨 → 收货（Receipt Routing = Inspection Required）
  → 系统按物料/供应商/组织匹配已批准 Receiving 计划
  → 生成在线检验（含样本量与样本用量）
  → 检验员录入结果（逐样本/逐序列）
  → 保存时执行 Action Rule：
       改物料状态 / 建质量议题 / 建问题报告 / 提示消息 / 抛业务事件 / 发通知
  → 判定：接受 → 可上架；拒收 → 隔离/退货/报废（按处置）
```

### 4.2 WIP 在线检验

- 工序完工时报工触发，可按工序编码/序号/派工状态匹配计划。
- 检验失败自动生成 Quality Issue，并带上工单工序、资源实例、批次/序列。

### 4.3 临时检验（Inventory / Resource / Asset）

- 质量工程师手工建检验单，直接选检验特征或特征组。
- 支持批量录入结果（REST API / Excel Add-in），适用于结果值很多的场景。

### 4.4 电子签名与电子记录

- 质量处置（Disposition）支持电子签名与电子记录审批，满足受监管行业（如医疗器械/制药）的合规要求。

---

## 5. 质量议题与质量行动（Analyze + Correct）

### 5.1 质量议题（Quality Issue）

| 维度 | 取值 |
|---|---|
| 类型 | Nonconformance（外协/研发件/审计发现/库存/收货/资源/WIP）、Design Failure（物料）、Problem Report（物料/供应商） |
| 关键字段 | 组织、名称/描述、严重度、来源、工作流、提议处置、负责人 |
| 受影响对象 | 检验、资源、工作区、工作中心、工单工序、收货、物料 |
| 自动创建 | 库存/资源/WIP 检验失败时自动创建；收货不合格可手工登记 |
| 关联 | 质量行动、变更单、问题报告、任务、附件、历史/审计 |

### 5.2 质量行动（Quality Action）

- 预置类型：CAPA-纠正、CAPA-预防、CAPA-供应商纠正（SCAR）、CAPA-研发、失效分析-设计、失效分析-制造、审计-审计发现。
- 从议题派生行动时，自动继承附件与受影响对象。
- 行动可再挂变更单（Change Order）跟踪落地，形成"议题 → 行动 → 变更 → 验证关闭"的闭环。
- 方法论支持：CAPA、根因分析、8D、5Why；供应商 SCAR 通过 Supplier Portal 下发。

### 5.3 问题报告与纠正措施（PLM 侧）

- 面向物料的"客户视角问题报告 + 纠正措施"，按 Change Type 方式配置工作流。
- 能力：状态自动升降、进入/退出条件、动作权限、影响分析、任务分派、安全（Security）页签、供应商协同。
- 与质量议题的区别：Quality Issue 偏供应链执行现场；Problem Report/Corrective Action 偏产品研发与设计变更。

---

## 6. 权限、报表与集成

- **角色**：Quality Engineer（建/管检验特征、级别、计划、检验）、Quality Analyst（议题与行动）、Receiving Agent（收货检验）、Warehouse Operator、Production Operator。
- **权限粒度**：Manage/Record/View 分级（如 `Record and edit inline receiving inspection results`、`Manage inspection plans`、`Create/Review/Manage quality issues`）。
- **报表**：Infolet（在检/失败/未分配议题）、OTBI 报表、可跳转到议题明细。
- **集成面**：采购收货、库存、制造（WIP）、维护（Asset）、产品主数据（Item Quality Tab）、供应商门户、变更管理。
- **扩展点**：Application Composer 增字段/改页面；描述性弹性域（检验级 + 样本结果级）；REST API 批量录结果。

---

## 7. 与本平台现状的映射

> 现状取证：`meta/schemas/` 对象清单与关键字段。

### 7.1 已有可复用基础

| Fusion 概念 | 本平台现状 | 复用判断 |
|---|---|---|
| 物料状态变更（Quality Status） | `batches.quality_status`：unrestricted / inspection / blocked | ✅ 直接复用为"检验中/冻结/可用"物料状态 |
| 库存事务状态 | `inventory_transaction.status` 含 `inspection` | ✅ 作为状态流转落点 |
| 物料是否需检验 | `item_attribute_values` 的 `inspection_required` | ✅ 作为收货触发开关 |
| 收货单据 | `receipt`（视图）+ `purchase_receipt_delivery`（写锚点）+ `ReceiptService` | ⚠️ 需在服务层插入检验触发，不可绕过写锚点 |
| 工单/工序 | `work_order`、`work_order_operation`（状态投影走 tasks） | ✅ WIP 检验的挂载点 |
| 批次/序列 | `batches`、`serial_number`、`serial_transaction` | ✅ 检验粒度可到批次/序列 |
| 通用案件 | `case` / `case_line` / `case_action` / `case_link` / `case_type`（含 `quality` 类型）；已有 severity、root_cause、containment_summary、close_code、resolution_note、source_object、liability_party | ✅ 语义基础比预期完整，质量议题可优先复用 |
| 审批与权限 | `workflow`、`permission_*`、`audit_log`、`attachment` | ✅ 可直接复用 |

### 7.2 关键缺口

1. **无检验特征/检验项对象**：没有"测什么、目标值、上下限、单位"的数据模型。
2. **无检验计划与条件匹配**：没有计划类型、适用条件、优先级解析、版本与状态机。
3. **无抽样引擎**：AQL 查表、固定数、百分比、跳批均缺失。
4. **无检验单与结果模型**：结果录入、样本/序列粒度判定、接受/拒收数量均无载体。
5. **无动作规则引擎**：检验结果无法自动驱动物料状态、议题、通知、事件。
6. **质量议题/行动语义仍不足**：`case` 已有严重度、根因、遏制措施、关闭码，但缺不符合类型、提议处置（Accept/Rework/Scrap/RTV）、CAPA 类型、供应商 SCAR、变更单联动。
7. **收货无"检验必需"路由**：现有收货链路没有"待检 → 检验 → 放行/拒收"的阻塞点。

---

## 8. 迁移建议（分阶段）

### P0：最小可用闭环（建议先做）

- 对象：`inspection_characteristic`、`inspection_plan`、`inspection_plan_line`、`inspection`、`inspection_line`（+ 结果字段）。
- 计划类型先做 **Receiving**（在线）+ **Inventory**（临时），WIP 次之。
- 收货：`inspection_required=true` 时，收货完成后物料状态置 `inspection`，生成待检检验单；未判定前禁止上架/可用。
- 判定：整批接受/拒收；接受 → `unrestricted`，拒收 → `blocked`（隔离）。
- 质量议题：先复用 `case` + `case_type=quality`，补严重度、来源、提议处置、受影响对象关联。
- 权限：检验计划/检验单/质量议题三组权限码，按"管理/录入/查看"分级。

### P1：对标 Fusion 的核心能力

- 抽样：固定数 + 百分比 + AQL（Z1.4 表可配置化），跳批仅收货。
- 动作规则：条件 + 动作（改状态/建议题/发通知/抛事件），服务端执行，禁止前端判定。
- 质量行动：CAPA 类型、行动任务、与变更单（`change_request` / `engineering_change`）联动。
- 供应商质量：SCAR 下发（可挂供应商门户/消息），供应商回复与验证关闭。
- 检验计划状态机与版本：New → Approved → On hold → Obsolete；仅 Approved 生效。

### P2：增强与差异化

- WIP/Asset 检验（设备点检、维护工单自动创建）。
- 结果批量录入（REST/Excel Add-in）、检验工作台与 Infolet 式看板。
- 统计过程控制（控制图、Cp/Cpk）与趋势预警（Fusion 本体以 OTBI 报表为主，SPC 属增强项）。
- AI 辅助生成检验计划规格/描述（Fusion 26B 已有 AI Assist，可后置）。

---

## 9. 关键设计决策与风险

| # | 决策/风险 | 说明 | 建议 |
|---|---|---|---|
| D1 | 质量议题复用 `case` 还是独立对象 | `case` 已有严重度/根因/遏制/关闭码/source_object，复用成本低；独立对象一致性好但重复审批/附件能力 | 先复用 `case` 并以 `case_type=quality` 扩展处置与 CAPA 字段，P1 再评估拆分 |
| D2 | 检验触发点放在哪 | `receipt` 是只读视图，写入走 `purchase_receipt_delivery` / `ReceiptService` | 触发逻辑放服务层，禁止在视图或前端拼装 |
| D3 | 物料状态的唯一写入口 | 已有 `batches.quality_status` 与库存事务状态两套语义 | 明确"批次质量状态"为主，事务状态为审计投影，避免双写漂移 |
| D4 | 无计划时是否阻塞 | Fusion 是阻塞（停线/停收货） | 建议可配置：严格模式阻塞，宽松模式告警放行，默认严格 |
| D5 | 抽样判定的批次粒度 | Fusion 整批判定；逐单位判定仅 100% 检验 | 结果模型必须区分"样本结果"与"批次判定"两层 |
| D6 | 动作规则的可测试性 | 规则易变成隐式逻辑，难排查 | 规则落库 + 命中日志 + 单测覆盖每条动作 |
| D7 | 多组织/多租户隔离 | 计划与检验均按组织过滤 | 沿用现有 data_permission / org_data_permission 机制 |

---

## 10. 待验证清单

- [ ] 检验计划"多版本并存"的生效规则（按生效日期还是按状态）——官方 FAQ 存在，需读原文确认。
- [ ] 收货路由 `Inspection Required` 在现有 `deliveries` 模型中的落点字段（是否已有 routing 概念）。
- [ ] `case_line` / `case_action` / `case_link` 是否已有处置（disposition）与受影响对象语义，需读这三个 schema。
- [ ] AQL 表是按标准全量内置还是按 AQL 档位参数化。
- [ ] 电子签名在现有 `workflow` 上如何表达（签名字段/记录表）。

---

## 11. 来源

- [Oracle Fusion Cloud SCM Using Quality Management 26B（PDF）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauqm/using-quality-management.pdf)
- [Overview of Quality Management](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauqm/overview-of-quality-management.html)
- [Inspection Plans](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauqm/inspection-plans.html)
- [Inspection Levels](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauqm/inspection-levels.html)
- [Inspection Plan Criteria](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauqm/inspection-plan-criteria.html)
- [Plan Statuses](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauqm/plan-statuses.html)
- [Manage Action Rules](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauqm/manage-action-rules.html)
- [Overview of Ad Hoc and Inline Inspections](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauqm/overview-of-ad-hoc-and-inline-inspections.html)
- [Inline Inspections](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/fauqm/inline-inspections.html)
- [Skip Lot and Sampling Inspections: Overview](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauqm/skip-lot-and-sampling-inspections-overview.html)
- [Overview of Quality Issues and Actions](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauqm/overview-of-quality-issues-and-actions.html)
- [How You Work with Quality Issues and Inspection Results](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauqm/how-you-work-with-quality-issues-and-inspection-results.html)
- [Overview of Problem Reports and Corrective Actions](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauqm/overview-of-problem-reports-and-corrective-actions.html)
- [Oracle Quality Management Cloud Data Sheet](https://www.oracle.com/asean/a/ocom/docs/applications/scm/oracle-quality-management-cloud-ds.pdf)
