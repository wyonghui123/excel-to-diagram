# MES 主数据研究：标准模型、头部对照与本平台映射

> v1.0 · 2026-11-24 · 性质：只读研究（不改 schema、不提交）
> 证据口径：ISA-95/IEC 62264 对象模型、Siemens Opcenter 公开资料、本仓库 `meta/schemas/`。
> 置信度：〔高〕标准/官方直述；〔中〕多处一致；〔低〕推断。

---

## 0. 结论先行

| # | 结论 | 证据 |
|---|---|---|
| 1 | MES 主数据是 **8 类**：产品结构、工艺路线、资源与工厂层级、人员技能、班次日历、质量特性、原因码、参数定义。不是「工单」。 | 〔高〕ISA-95；〔高〕仓库 schema |
| 2 | 本平台已覆盖 6 类半，**只缺原因码字典与参数目录**。 | 〔高〕见 §3 |
| 3 | **不需要新增 `work_center` / `site` / `line` / `cell` 表**：`resource_group` 已是单父树（最大深度 10），带 `org_id` / `location_id` / `group_type`，可承载 ISA-95 的工厂层级。 | 〔高〕`resource_group.yaml` L10/L442-L470 |
| 4 | 作业层 spec 里的 `work_center_id` 是**悬空引用**（schema 无 `work_center`），应改为 `resource_group_id`。 | 〔高〕`work_definition_operation.resource_group_id` 已是同口径 |
| 5 | 工装/模具**不建新表**：`equipment` 明确覆盖「生产设备/设施/车辆/工装/仪表」，且可挂 `resource_id`。 | 〔高〕`equipment.yaml` L18 |
| 6 | MES 与 WMS/TMS 共享 `item`、`resource`、`calendar`、`org`、`uom`；MES 只管工序/资源/技能/参数。 | 〔中〕沿用既有边界结论 |

---

## 1. 标准骨架（ISA-95 / IEC 62264）

| 层 | 对象 | 含义 |
|---|---|---|
| 资源 | Personnel / Equipment / Material / Process Segment | 四类基础资源；Process Segment 描述「一段工艺需要什么」 |
| 层级 | Enterprise → Site → Area → **Work Center → Work Unit** | Work Center 是 Equipment 的层级节点，不是独立业务单据 |
| 信息模型 | Operations Definition / Production Capability / Production Schedule / Production Performance | 前两者是主数据，后两者是执行数据 |

对建模的直接含义：
- **Work Center 属于资源层级**，不应建成与资源并列的主数据表。
- 人员用 **Personnel Class（角色）** 分类，技能/资质挂在人员与工序两侧。
- 工艺定义（Operations Definition）承载 BOM、工艺路线、工序、资源要求。

---

## 2. 头部对照

### 2.1 Siemens Opcenter Execution〔高：官方白皮书/产品页〕

| 能力 | 官方表述要点 | 对我们的启示 |
|---|---|---|
| Work master | 产品/工艺定义 + work master operations | 对应 `work_definition` + `work_definition_operation` |
| BOM + BOR | 同时定义物料清单与**资源清单（Bill of Resources）** | 我们的 `operation_resource_requirement` 已等价于 BOR 的行级 |
| Parameter catalog | 参数集中管理，目标值/公差/上下限可被 work master 与工单复用 | **我们缺**：工序参数定义无对象 |
| 技能/证书 | 证书、技能、技能等级定义在工序级；未认证操作员不能执行 | 我们有 `operation_resource_requirement.min_level` + `resource_capability`，缺「作业前校验」规则 |
| 工装使用 | 工装使用声明 + 零件/工装正确性检查 | `equipment` 可承载工装台账，缺「工序-工装要求」链接 |
| 生产规则 | BOM/BOR、工艺、指令、维护规程 | `process_instruction` 覆盖指令；维护规程在资产域 |

### 2.2 SAP Digital Manufacturing

本轮未检索到可引用的官方主数据页（多次搜索无结果），仅列为待补证据。已知概念（material / BOM / routing / work center / operation activity / tool / skill / reason code）**不作为本文结论依据**〔低〕。

---

## 3. 本平台现状（按 9 个维度）

| 维度 | 承载对象 | 判定 | 关键字段/说明 |
|---|---|---|---|
| 产品结构与 BOM | `item_structure` + `item_structure_line` | 已覆盖 | `qty_per` / `fixed_qty` 互斥、替代组、可选性、有效期、组件角色矩阵 |
| 工艺路线 | `work_definition` | 已覆盖 | `definition_kind`、`item_id`（routing 必填）、`revision`、`status` |
| 工序与顺序 | `work_definition_operation` + `work_definition_sequence` | 已覆盖 | `sequence_id`、`operation_name`、`resource_group_id`、6 类工时（setup/teardown/run/queue/move/travel） |
| 工序产出与用料 | `work_definition_operation_output` + `work_definition_item_requirement` | 已覆盖 | 产出物、组件需求 |
| 工厂层级 / 工作中心 | `resource_group`（单父树、`org_id`、`location_id`、`group_type`）+ `resource` | 部分 | 结构可承载 site/work center/line/cell；**缺明确枚举与唯一约束** |
| 设备 / 工装 / 模具 | `equipment`（parent 层级、`resource_id`、`serial_number_id`） | 已覆盖 | 描述已含「工装/仪表」；缺工序侧要求链接 |
| 人员 / 技能 / 资质 | `resource(person)` + `skill` + `resource_capability` + `operation_resource_requirement` | 已覆盖 | 能力侧 1–5 级、有效期、认证；要求侧含角色/数量/最低等级/提前期 |
| 班次 / 日历 | `shift` + `calendar` + `calendar_shift` + `employee_shift_assignment` | 已覆盖 | 资源可用性另有 `resource_availability` |
| 质量特性 / 检验 | `inspection_characteristic` + `inspection_plan_line` + `measurement_record` | 已覆盖 | 特性定义与实测分离 |
| 缺陷 / 报废 / 原因码 | 无 | **缺失** | 各表自由文本，已多次出现 |
| 工序参数 / 配方 | `process_instruction`（指令文本） | 部分 | 缺结构化参数目录（目标值/公差/上下限） |

---

## 4. 缺口与建议

| # | 缺口 | 建议 | 期 |
|---|---|---|---|
| M1 | 原因码字典缺失 | 建 `reason_code`（`scope` = production / quality / wms / transport / common），报废、不良、偏差、异常共用；与作业层 A10 合并 | P1 |
| M2 | 工厂层级枚举不全 | 不建 `work_center`；补 `resource_group.group_type` 枚举（site / work_center / line / cell / work_unit）+ 同组织内编码唯一；`work_center_id` 全部改 `resource_group_id` | P1 |
| M3 | 结构化参数目录缺失 | 建 `operation_parameter`（挂 `work_definition_operation`）：`param_code`、`target_value`、`lower_limit`、`upper_limit`、`uom_id`、`is_critical`；工单实测值仍落 `measurement_record` | P2 |
| M4 | 工序-工装要求缺失 | 不建 `tool` 表；用 `operation_resource_requirement` 的 `role='tool'` + `equipment` 表达 | P2 |
| M5 | 资质到期校验缺失 | 服务规则：派工时校验 `resource_capability.valid_to` ≥ 作业日、`level ≥ min_level`；不新增对象 | P2 |
| M6 | 工单路线快照口径未写 | 工单只存 `work_definition_id + revision` 快照，不复制工序定义；防止工程变更影响在制 | P1（文档） |

显式**不做**：
- `work_center` / `site` / `plant` / `line` / `cell` 独立主数据表
- `tool` / `die` / `mold` 独立主数据表
- 独立 BOR 头（行级要求已足够）

---

## 5. 单一事实矩阵

| 概念 | 唯一权威 | 禁止 |
|---|---|---|
| 工艺路线 | `work_definition` | 工单复制一份完整工序字段 |
| 工序顺序 | `work_definition_sequence` | 工序行上另存 `next_operation` |
| 工序资源要求 | `operation_resource_requirement` | 工序表冗余 `skill/level/qty` |
| 人员技能 | `resource_capability` | 等级写在 `resource` 主表 |
| 工作中心/层级 | `resource_group` | 新建 `work_center` 与 `resource_group` 并存 |
| 设备/工装台账 | `equipment` | 另建 `tool` 表 |
| 班次/日历 | `calendar` / `shift` | 资源上存班次副本 |
| 质量特性定义 | `inspection_characteristic` | 任务/工单复制特性定义 |
| 原因码 | `reason_code` | 各表自由文本 |
| 参数定义 | `operation_parameter` | 工单另存一份「标准值」 |
| 实测值 | `measurement_record` | 回写到参数定义 |

---

## 6. 与 WMS / TMS / 资产域的边界

| 概念 | 归属 | 共享方式 |
|---|---|---|
| 物料、UOM、BOM | 共享主数据 | `item` / `uom` / `item_structure` |
| 资源（设备/人员/车辆） | 统一资源模型 | `resource` + `resource_group` |
| 班次日历 | 共享 | `calendar` / `shift` |
| 库位 | WMS | `location` |
| 工作中心/产线 | MES | `resource_group`（不是 `location`） |
| 承运商/运价/停靠 | TMS | `party` / `rate_*` / `freight_order` |
| 生产任务 | 作业层 | `task(task_kind='production_operation')` + `production_task`（P2） |
| 不良与异常 | 分层 | `reason_code` 定义；`task_exception` / `case` 承载处置 |

---

## 7. 待决

1. `resource_group.group_type` 现有枚举是否已含 work_center / line / cell？若缺，补枚举即可，不建表。
2. 工单是否强制存 `work_definition.revision` 快照？（**2026-12-18 裁定**：`work_order_operation.work_definition_revision` 单标量快照，PE-M3 已落地，不复制工序）
3. 参数目录 P2 建，还是先用 `process_instruction` 文本过渡？（**2026-12-18 裁定**：`process_instruction(instruction_kind='parameter')` 为唯一真源，不新建 `operation_parameter`，PE-M5）
4. SAP DM 官方主数据页待补取证。
