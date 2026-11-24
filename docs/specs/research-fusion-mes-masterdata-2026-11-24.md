# Oracle Fusion MES 主数据研究（Work Definition 侧）

> v1.0 · 2026-11-24 · 性质：只读研究（不改 schema、不提交）
> 范围：Fusion Cloud Manufacturing 26C 的**主数据**，不含工单执行事务（见 [Fusion MES 事务研究](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-mes-2026-11-24.md)）
> 证据：Oracle `faumf` / `faips` / `faumm` 官方页、Using Manufacturing PDF、`WIS_WORK_DEFINITIONS` 表说明
> 置信度：〔高〕官方直述；〔中〕多处一致；〔低〕推断

---

## 0. 结论先行

| # | 结论 | 证据 |
|---|---|---|
| 1 | 主数据分五层：**企业共享（物料/BOM）→ 工厂（Plant/Work Area/Work Center/Line）→ 资源（Resource）→ 工艺（Work Definition）→ 质量**。 | 〔高〕Overviewof Manufacturing |
| 2 | **Work Center 是资源容器**：产能、可用单位、是否 24 小时、班次都在「工作中心-资源」分配上，不在工序上。 | 〔高〕Assign Resources to a Work Center |
| 3 | **工序物料 = Operation Items**：把 BOM 组件分配到工序，也可加「临时物料」，需专门权限。 | 〔高〕Overview of Work Definitions |
| 4 | **标准工序是引用关系**：工序可引用 Standard Operation；取消 `Referenced` 后才能改 Count Point / Automatically Transact。 | 〔高〕How You Edit Work Definitions |
| 5 | **工艺定义分版本受控与不可变属性**：主产品、物料结构、工序、资源、产出。 | 〔高〕`WIS_WORK_DEFINITIONS` |
| 6 | 我们的主数据已覆盖约 80%，缺口集中在**版本/生效期、标准工序引用、产能属性、产出类型、原因码**。 | 〔高〕schema 对照 |

---

## 1. 主数据全景

```
【企业共享】
  Item ── Item Structure(BOM) ── UOM / 批次 / 序列号
  Calendar / Shift
【工厂】
  Plant ── Work Area ── Work Center ── Resource（产能与可用性）
                       └── Production Line（连续/流水）
【工艺】
  Standard Operation（可复用库）
  Work Definition（版本受控）
      ├── Operation（序号、工作中心、Count Point、Automatically Transact）
      ├── Operation Item（组件 / 临时物料）
      ├── Operation Resource（资源、用量、费率）
      └── Output（主产品 / 联产品 / 副产品）
【质量】
  Inspection Characteristic / Specification ── 挂到工艺或工序
【执行辅助】
  Reason Code（报废/拒绝/异常）
  Supplier（外协工序）
```

---

## 2. 对象清单

| 对象 | 用途 | 关键属性 | 唯一键 / 关系 |
|---|---|---|---|
| **Plant** | 工厂参数 | 制造日历、参数与配置项 | 1:N Work Area |
| **Work Area** | 工厂内区域 | 隶属工厂 | 1:N Work Center |
| **Work Center** | 部门/产线的工作中心 | 隶属工作区；含生产资源；产能与可用性 | 1:N Resource 分配 |
| **Production Line** | 物理顺序设备组（流水/连续） | 产线配置与规模 | N:1 Plant |
| **Resource** | 设备或人工资源 | 类型、资源实例、费率、日历 | N:1 Work Center 分配 |
| **Work Center Resource** | 工作中心-资源分配 | **默认可用单位、是否 24 小时、效率、利用率** | 复合唯一 |
| **Standard Operation** | 标准工序库 | 工序名、资源与用量、可自制/外协 | 被 Work Definition Operation 引用 |
| **Work Definition** | 工艺定义 | 主产品、工作方法（离散/流程）、版本、状态、物料结构引用、产出 | 1:N Operation |
| **Work Definition Operation** | 工序 | 序号、名称、工作中心、Count Point、Automatically Transact、是否引用标准工序 | 1:N Item / Resource |
| **Operation Item** | 工序物料 | 组件、数量、临时物料标记、替代组 | N:1 Operation；N:1 Item |
| **Operation Resource** | 工序资源 | 资源组/资源、角色、数量、技能等级、提前期 | N:1 Operation |
| **Output** | 产出 | 主产品/联产品/副产品、数量、成本分配 | N:1 Operation |
| **Item Structure** | BOM | 组件、用量、替代、有效期 | 被 Work Definition 引用 |
| **Calendar / Shift** | 工厂与资源日历 | 工作日、班次、例外 | N:1 Plant / Resource |
| **Quality Specification** | 质量规格 | 特性、上下限、抽样 | 挂工艺/工序 |
| **Reason Code** | 原因码 | 报废/拒绝/异常原因 | 全局字典 |
| **Supplier Operation** | 外协工序 | 供应商、采购/发运 | 工序属性 |

---

## 3. 三条建模规则

### 3.1 版本控制

- 工艺定义有**版本受控属性**（工序、组件、资源、产出）与**不可变属性**（主产品）。
- 工单在 Release 时**快照**工艺；之后定义改版不影响在制。

### 3.2 引用而非复制

- 工序可引用 Standard Operation；引用期间继承其资源与用量。
- 需要偏离时取消引用，才可改 `Count Point` / `Automatically Transact`。
- **禁止**标准工序与工艺工序双向维护。

### 3.3 产能挂在工作中心

- `默认可用单位`、`是否 24 小时`、`效率`、`利用率` 都挂在**工作中心-资源**分配上。
- 工序只声明「需要什么资源、多少量」，不声明「有多少产能」。

---

## 4. 关系骨架

```
Plant 1─N Work Area 1─N Work Center 1─N Work Center Resource N─1 Resource
Work Center N─N Resource（默认单位/24h/效率/利用率）
Work Definition N─1 Item（主产品）
Work Definition 1─N Operation 1─N Operation Item N─1 Item
                          1─N Operation Resource N─1 Resource
                          1─N Output N─1 Item
Operation N─1 Standard Operation（可选引用）
Work Definition N─1 Item Structure（可选）
Work Definition 1─N Quality Specification
```

---

## 5. 与本平台映射

| Oracle | 本平台 | 覆盖 | 字段级缺口 |
|---|---|---|---|
| Plant | `org` + `location` | 部分 | 无「工厂参数 + 制造日历」绑定对象 |
| Work Area | `location` / `resource_group` | 部分 | 区域语义未定 |
| Work Center | `resource_group`（单父树） | 已覆盖 | 缺 `group_type` 的 work_center/line 枚举 |
| Production Line | `resource_group(group_type='line')` | 部分 | 无流水线顺序语义 |
| Resource | `resource` + `resource_types` + `resource_rate` | 已覆盖 | — |
| Work Center Resource | `resource_capacity` / `work_area_resource_group` | 部分 | 缺 `default_units`、`available_24h`、`efficiency_pct`、`utilization_pct` 的统一落点 |
| Standard Operation | `work_definition` | 部分 | 缺 `is_standard_operation`、`source_standard_operation_id`、`is_referenced` |
| Work Definition | `work_definition` | 已覆盖 | 缺 `work_method`（离散/流程）、生效期、`yield_pct` |
| Operation | `work_definition_operation` + `_sequence` | 已覆盖 | `count_point` 已有；缺 `auto_transact`、外协标记 |
| Operation Item | `work_definition_item_requirement` | 已覆盖 | 缺「临时物料」标记、按工序分配、替代组 |
| Operation Resource | `operation_resource_requirement` | 已覆盖 | 缺「每单位用量」与资源实例 |
| Output | `work_definition_operation_output` | 部分 | 缺 `output_type`（main/co/by）与成本分配 |
| Item Structure | `item_structure` + `_line` | 已覆盖 | — |
| Calendar / Shift | `calendar` + `shift` + `employee_shift_assignment` | 已覆盖 | 缺工厂级日历绑定 |
| Quality Specification | `inspection_characteristic` + `inspection_plan_line` | 已覆盖 | 缺工艺/工序挂接 |
| Reason Code | 无 | **缺失** | 需建 `reason_code` |
| Supplier Operation | 无 | **缺失** | 外协工序 P3 |

---

## 6. 与 Siemens 主数据对照

| 能力 | Oracle | Siemens Opcenter | 我们的落点 |
|---|---|---|---|
| 工艺定义 | Work Definition（版本受控） | Work Master | `work_definition` |
| 工序库 | Standard Operation | Work Master Operation | 缺标识 |
| BOM | Item Structure + Operation Item | BOM | `item_structure` |
| 资源清单 | Operation Resource | BOR | `operation_resource_requirement` |
| 参数目录 | 工艺附件/质量规格 | Parameter Catalog | 缺结构化参数 |
| 技能要求 | 工序资源 + 技能 | 工序级证书 | 已有 `resource_capability` |
| 版本 | 版本受控属性 | Work Master 版本 | `revision`（需补生效期） |

---

## 7. 缺口与建议

| # | 缺口 | 建议 | 期 |
|---|---|---|---|
| MD1 | 标准工序无标识/引用 | `work_definition` 增 `is_standard_operation`；工序增 `source_standard_operation_id` + `is_referenced` | P1 |
| MD2 | 工艺缺工作方法与生效期 | `work_definition` 增 `work_method`(discrete/process)、`effective_from/to`、`yield_pct` | P1 |
| MD3 | 工作中心产能属性分散 | 统一落到 `work_area_resource_group`：`default_units`、`available_24h`、`efficiency_pct`、`utilization_pct` | P1 |
| MD4 | 缺原因码字典 | 建 `reason_code`（scope 含 production/quality），报废/拒绝/异常共用 | P1 |
| MD5 | 产出无类型 | `work_definition_operation_output` 增 `output_type` + `cost_share_pct` | P2 |
| MD6 | 工序物料无法标「临时」/替代组 | `work_definition_item_requirement` 增 `is_adhoc`、`substitute_group` | P2 |
| MD7 | 工序资源无每单位用量 | `operation_resource_requirement` 增 `usage_per_unit`、`uom_id` | P2 |
| MD8 | 质量规格未挂工艺 | 增 `work_definition_id/operation_id` 弱引用 | P2 |
| MD9 | 外协工序 | P3 再建「工序外协 = 采购 + 发运」 | P3 |
| MD10 | 结构化参数目录 | `operation_parameter`（目标值/公差/上下限） | P2 |

**明确不做**：独立 Standard Operation 表、独立 Production Line 表、独立 Supplier Operation 表（P3 前）。

---

## 8. 单一事实

| 事实 | 权威 | 禁止 |
|---|---|---|
| 工艺定义 | `work_definition`（含版本） | 工单反向改定义 |
| 标准工序 | `work_definition(is_standard_operation=true)` | 另建标准工序表 |
| 工序物料 | `work_definition_item_requirement` | 工序表冗余组件 |
| BOM 用量 | `item_structure_line` | 工序物料再写一份「标准用量」 |
| 工作中心产能 | `work_area_resource_group` | 资源与工序各存一份产能 |
| 资源费率 | `resource_rate` | 工序上存费率 |
| 产出类型 | `work_definition_operation_output` | 联产品另建表 |
| 原因码 | `reason_code` | 各表自由文本 |

---

## 9. 待决

1. 工艺版本用 `revision + effective_from/to` 够，还是需要 `work_definition_version` 子表？
2. 工厂参数对象是否要建（绑定制造日历与配置项），还是复用 `org` 属性？
3. 标准工序用标识位，还是独立表？（建议标识位）
4. 质量规格挂工艺还是挂工序？

---

## 10. 参考

- Overview of Work Definitions（Operation Items、临时物料）
- How You Create Work Definitions（离散/流程、引用标准工序）
- How You Edit Work Definitions（Referenced、Count Point、Automatically Transact）
- Assign Resources to a Work Center（默认可用单位、24 小时、班次）
- Using Manufacturing（Standard Operations、Production Lines）
- `WIS_WORK_DEFINITIONS` 表说明（版本受控属性）
