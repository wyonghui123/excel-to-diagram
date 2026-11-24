# 其他头部 MES 产品研究：主数据与事务模型对照

> v1.0 · 2026-11-24 · 性质：只读研究（不改 schema、不提交）
> 对象：Rockwell FactoryTalk Production / AVEVA MES / DELMIA Apriso / Critical Manufacturing
> 对照基线：[Fusion MES 主数据](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-mes-masterdata-2026-11-24.md) · [Siemens Opcenter](file:///d:/filework/excel-to-diagram/docs/specs/research-mes-masterdata-2026-11-24.md) · [MES 主数据 spec](file:///d:/filework/excel-to-diagram/docs/specs/spec-mes-masterdata-2026-11-24.md)
> 置信度：〔高〕官方直述；〔中〕多处一致；〔低〕推断

---

## 0. 结论先行

| # | 结论 | 证据 |
|---|---|---|
| 1 | 四家都采用 **ISA-95 式分层**：Plant → Area/Line → Work Center → Station/Work Unit → Resource。 | 〔中〕Rockwell「plant model + stations」；AVEVA/Apriso 同构 |
| 2 | **工艺 = 路线 + 工序 + BOM + 资源/工装要求**；Rockwell 用「Build Plan」把 BOM、plant model、workflow、station 串起来。 | 〔高〕Rockwell 产品手册 |
| 3 | **容器/SFC 在追溯型行业是一等对象**（Critical：lot/batch/device unit/carrier；Apriso：container），但 Oracle 不以容器为核心。 | 〔高〕Critical 文档；〔中〕Apriso |
| 4 | **原因码/缺陷码是通用字典**，四家都有；这验证了我们建 `reason_code` 的决定。 | 〔中〕四家产品能力页 |
| 5 | **工序排队时间约束（PQT / max queue time）** 是半导体/医疗的硬需求，我们的 spec 尚未覆盖。 | 〔高〕Critical「Process Time Constraints / PQT」 |
| 6 | **工装（Tooling）在 Apriso/Rockwell 是一等能力**（required tooling、tool management）；我们用 `equipment + role='tool'` 表达，需要在 spec 写死。 | 〔高〕Apriso 操作台；Rockwell 产品页 |

---

## 1. 产品定位差异

| 产品 | 定位 | 对建模的含义 |
|---|---|---|
| **Rockwell FactoryTalk Production** | 离散装配为主，强调 Build Plan、路线强制、工位执行 | 「工位/Station」是一等概念 |
| **AVEVA MES** | 流程+离散混合，强调 BOM/配方、谱系、OEE | 配方与物料称重是主数据 |
| **DELMIA Apriso** | MOM（制造运营管理），跨厂、低代码 | 质量/物料/维护/工时统一模型 |
| **Critical Manufacturing** | 半导体/电子/医疗，强追溯 | 容器、载具、批次、PQT、eBR |

---

## 2. 主数据对照

| 维度 | Rockwell | AVEVA | Apriso | Critical | 我们的落点 |
|---|---|---|---|---|---|
| 工厂层级 | Plant model + Station | Plant/Area/Line | Site/Area/Line/Cell | Area/Line/Station | `org` + `location` + `resource_group` |
| 工作中心 | Work Center | Work Center | Work Center | Work Center | `resource_group` |
| 工位 | **Station（显式）** | Work Unit | Cell/Station | Station | `resource_group(group_type='station')` |
| 资源 | Equipment/Labor | Resource | Resource/Labor | Equipment | `resource` |
| 工艺 | Build Plan / Route | Routing | Routing/Operation | Route/Operation | `work_definition` |
| 工序库 | Operation 库 | Operation | Operation Master | Operation | `definition_kind='standard_operation'` |
| BOM | BOM | BOM | MBOM | BOM | `item_structure` |
| 资源清单 | 工艺内资源 | BOR | BOR | Operation Resource | `operation_resource_requirement` |
| 配方/参数 | Recipe management | **Pre-weighed recipes** | Parameter/Spec | Recipe/Parameter | `operation_parameter`（P2） |
| 工装 | Tool management | Tool | **Required tooling** | Tool | `equipment` + `role='tool'` |
| 质量 | Inspection/NC | Quality | Quality data specs | SPC/NC | `inspection_*` + `case` |
| 谱系 | Genealogy | Genealogy | Traceability | Lot/Batch/Unit | `demand_trace_link` + HU |
| 原因码 | Defect/Scrap reason | Reason | Defect code | Reason/Defect | `reason_code` |
| 排队时间 | — | — | Process constraints | **PQT** | **缺失** |
| 班次/工时 | Shift/Labor | Shift | Time & Labor | Shift/Labor | `shift` + `resource_capability` |

---

## 3. 事务模型对照

| 产品 | 执行核心 | 推进方式 |
|---|---|---|
| Rockwell | 生产订单 → 工序 → 工位执行 | 工序报工 + 路线强制 |
| AVEVA | 工单 → 作业 → 批次 | 作业执行 + 批次记录 |
| Apriso | 生产订单 → 工序 → Container | 容器移动 + 工序事务 |
| Critical | Batch/Container → Track-In/Out | 容器进出站 + 物料装配 |
| Oracle | 工单工序 | Complete/Reject/Scrap |
| Siemens | Container（SFC） | Move/Split/Merge |

结论：**没有统一答案**。选择取决于追溯粒度：
- 只要「工单/工序级」追溯 → Oracle 式（我们的 `production_task` 已对齐）；
- 需要「单件/载具级」追溯 → 必须引入容器状态（复用 HU，`hu_type='wip'`）。

---

## 4. 四条新发现

### N1 工位（Station）需要显式枚举

Rockwell 的 Build Plan 明确把「plant model + stations」与 BOM、workflow 关联。我们的 `resource_group` 能承载，但 `group_type` 必须包含 `station` / `work_unit`，否则实施时会各自造表。

### N2 工序排队时间（PQT / max queue time）

Critical 把「Process Time Constraints」列为主数据能力，用于半导体/医疗的「两工序间最长等待」。我们当前只有 6 类工时，没有排队约束。

建议：`work_definition_operation` 增 `min_queue_minutes` / `max_queue_minutes`（P2），由执行层校验；不建独立对象。

### N3 工装需要「能力声明 + 校准状态」

Apriso 的操作台直接列出「required tooling」；Rockwell 有独立 Tool management。我们用 `equipment` + `operation_resource_requirement(role='tool')` 能表达「需要什么工装」，但「工装校准是否有效」需要 `equipment` 的校准/维护字段或 `resource_capability` 扩展。

建议：P2 在 `equipment` 增 `calibration_due_at` / `calibration_status`，派工前校验；不建 `tool` 表。

### N4 配方/称重在流程行业是主数据

AVEVA 的「pre-weighed recipes」与 Critical 的「Change Material Characteristics」说明：**配方参数与物料特性是主数据**，不是工单备注。

建议：`operation_parameter`（P2）保留；物料侧特性用 `item` 扩展属性或 `inspection_characteristic`，不新建对象。

---

## 5. 对现有 spec 的修订建议

| # | 修订 | 目标文档 | 期 |
|---|---|---|---|
| R1 | `resource_group.group_type` 枚举补 `station` / `work_unit` / `crew` | MES 主数据 spec §7 | P1 |
| R2 | `work_definition_operation` 增 `min_queue_minutes` / `max_queue_minutes` | MES 主数据 spec §3 | P2 |
| R3 | `equipment` 增 `calibration_due_at` / `calibration_status` | MES 主数据 spec §9（新） | P2 |
| R4 | 明确「工装 = equipment + role='tool'」，写入不做清单 | MES 主数据 spec §0 | P1（文档） |

已被验证、不需要改的：
- `reason_code` 共享字典（四家都有）
- `operation_parameter`（AVEVA/Critical 都需要）
- `definition_kind='standard_operation'`（Rockwell/Apriso 都有工序库）
- 不建 `production_line` 表（用 `resource_group`）

---

## 6. 明确不做

- 独立 Station / Work Unit 表（用 `resource_group` 层级）
- 独立 Tool / Die 表（用 `equipment`）
- SPC 控制图与 binning（P3）
- eBR/eDHR 电子批记录（P3，医药行业再评估）
- 载具/晶圆级追踪（除非进入半导体行业）
- OEE 分析模型（属分析域，不是主数据）

---

## 7. 参考

- Rockwell Automation — FactoryTalk Production 产品手册（Build Plan、BOM、Route Enforcement）
- Rockwell Automation — FactoryTalk ProductionCentre 产品页（Tool/Recipe/Order/Material Management）
- AVEVA — Manufacturing Execution System 产品页（BOM、pre-weighed recipes、genealogy、OEE）
- Dassault Systèmes — DELMIA Apriso 产品页 / Production 页（MOM、required tooling、quality data specs、time & labor）
- Critical Manufacturing — Materials & Containers（lot/batch/device unit、BOM、process time constraints、eBR/eDHR）
- Critical Manufacturing — 半导体行业页（carrier、PQT、binning）
- Critical Manufacturing — 文档门户（Batch Container、Track-In、Assemble Material）
