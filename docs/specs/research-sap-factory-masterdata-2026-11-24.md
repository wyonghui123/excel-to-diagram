# SAP 工厂内主数据研究：Plant / Storage Location / Work Center / PSA

> 承接：[Fusion 工厂内主数据研究](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-factory-masterdata-2026-11-24.md)（组织轴 / 物理轴 / 生产轴）
> 输入：[SAP EWM 研究](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-ewm-2026-11-23.md) · [WMS 主数据深化](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-2026-11-23.md)
> 本文只回答：**SAP 的"工厂内主数据"怎么分层；它的 Work Area 对应物是什么；据此校准我们的 `work_area` 设计。**

---

## 0. 一句话结论

SAP 同样是**三轴**，但比 Fusion 多切了一刀：

| 轴 | SAP 对象链 | 关键差异 |
|---|---|---|
| **组织轴** | Client → Company Code → **Plant** → **Storage Location** | Plant 是"工厂/仓库/DC"的统一体；Storage Location 是库存归属点，**不能跨 Plant 共享** |
| **物理轴** | Plant → Storage Location →（WM/EWM）**Warehouse Number → Storage Type → Storage Section → Storage Bin** | Storage Bin 只在 WM/EWM 存在；IM 层最低到 Storage Location |
| **生产/人力轴** | Plant → **Work Center**（产能/成本）→ Capacity / Shift；EWM → **Resource**（执行单元 + 队列） | **空间/流动** 与 **产能/成本** 是两个对象，SAP 不合并 |

**SAP 对"Work Area"的回答**：PP 里没有独立的 Work Area 主数据——
- 仓内"作业区"由 **Activity Area**（按拣货/上架/盘点给 bin 分组）和 **PSA（Production Supply Area，生产供应区）** 承载；
- 生产"工作中心"由 **Work Center** 承载（含产能、班次、成本中心、工艺路线锚点）；
- 线边补给由 **PSA** 一等对象承载（暂存 bin + 关联 Work Center + 补货策略）。

这直接校准了 Fusion 研究里的"选项 B"：**不该把 `work_area` 扩到 site 级，而应拆成 `work_area`（仓内空间/流动）+ `work_center`（工厂产能/成本）。**

---

## 1. 组织轴：Plant 是统一体，Storage Location 是库存点

### 1.1 事实

| 层级 | 说明 | 证据 |
|---|---|---|
| Client | 最高配置隔离 | 〔高〕SAP 标准 |
| Company Code（公司代码） | 法人核算单位；Plant 必须分配给公司代码 | 〔高〕Plant 定义 |
| **Plant（工厂）** | 物料计划、采购、生产、存储发生的组织单位；**工厂、仓库、配送中心都用 Plant 表示** | 〔高〕SAP Plant 定义 |
| **Storage Location（存储地点）** | 隶属于 **一个** Plant，**不能跨 Plant 共享**；库存按存储地点管理 | 〔高〕OX09 / Storage Location 配置 |
| Warehouse Number（仓库号） | WM/EWM 的最高层；通过 **Plant + Storage Location** 组合激活/分配 | 〔高〕EWM 组织单元 |

### 1.2 与 Fusion / 本项目的对照

| 概念 | Fusion | SAP | 本项目 |
|---|---|---|---|
| 法人 | Legal Entity | Company Code | `org`（不完整） |
| 工厂/仓库统一体 | Inventory Organization（plant/storage 两型） | **Plant**（含工厂/仓库/DC） | `warehouse` + 待加 `warehouse_role` |
| 库存归属点（Plant 下一层） | **Subinventory** | **Storage Location** | **缺失** |
| 货位 | Locator | Storage Bin（仅 WM/EWM） | `bin` |

**关键校准**：上一份 Fusion 文档把 `Inventory Organization → warehouse` 是合理的；但 SAP 证明 **Plant 之下还有一层"库存归属点"**（Storage Location / Subinventory）。我们的 `warehouse` 更接近 **Plant**，缺的是 **Storage Location 层**，而不是"再往下加一个仓"。

---

## 2. 物理轴：Storage Type / Section / Bin / Activity Area

### 2.1 层级

```
Plant
 └── Storage Location（库存归属，IM 层最低）
      └── Warehouse Number（WM/EWM，按 Plant + Storage Location 激活）
           ├── Storage Type（存储类型：货架/Open/收货/发货/生产暂存…）
           │    └── Storage Section（存储分区：同特征的 bin 分组，如快/慢动）
           │         └── Storage Bin（货位，EWM 最底层）
           ├── Activity Area（活动区：按拣货/上架/盘点给 bin 分组）
           └── Quant（货位上的库存数量对象）
```

事实：
- **Storage Type** 是物理存储类别（Open storage、GI/GR、货架等）（〔高〕EWM 组织单元）。
- **Storage Section** 是 Storage Type 的一部分，代表"同特征 bin 的组"（快/慢动）（〔高〕同上）。
- **Storage Bin** 是组织架构最底层，存物必须指明货位（〔高〕同上）。
- **Activity Area** 把 bin 按活动（拣货/上架/盘点）分组；**同一个 bin 可属于多个 Activity Area**（〔高〕同上）。
- **Quant** 表示货位上的货物数量，是货位库存管理对象（〔高〕同上）。

### 2.2 对本项目的含义

| SAP | 本项目 | 判断 |
|---|---|---|
| Storage Location | 无 | 缺口（同 Fusion Subinventory），P1 用 `location_class.stocking_role` 过渡 |
| Storage Type | `location_class`（行为/物理分类） | 方向一致；我们缺"存储类型"这一层显式分组 |
| Storage Section | `zone` + `location_class` | 语义部分重叠；SAP 的分区是"同特征 bin 组"，可映射 zone |
| Storage Bin | `bin` | 可映射 |
| **Activity Area** | `work_area`（N:M 成员） | **最接近的对应物**；SAP 明确"一个 bin 可属多个活动区"，验证我们的 N:M |
| Quant | `inventory_balance`（按 location） | 我们无"货位数量"独立对象，余额即事实，合理 |

---

## 3. 生产轴：Work Center 是产能/成本锚点

### 3.1 事实

- **Work Center**：定义生产资源（机器、工作组、生产线）的主数据；存**产能、标准工时、成本归属**；每条工艺路线的每道工序必须引用且只能引用一个 Work Center（〔高〕PP Work Center）。
- **归属 Plant**：Work Center 在 Plant 内唯一，不能跨 Plant 共享；移动需重建（〔高〕同上）。
- **Work Center Category**：机器 / 人工 / 机器+人工 / 生产线（重复制造），决定可用页签、产能类别、排程与成本方式（〔高〕同上）。
- **产能与班次**：Available capacity、shift schedule、pooled capacity；排程用工厂日历（〔高〕同上）。
- **成本**：关联一个 Cost Center 与最多 6 个 Activity Type（〔高〕同上）。
- **层级**：`CRHH`（Work Center hierarchy）支持工作中心层级（〔高〕表名）。
- **与 PM 集成**：设备/功能位置可关联 Work Center，用于维修计划（〔高〕同上）。

### 3.2 与 Fusion 的差异

| | Fusion | SAP |
|---|---|---|
| 空间区域 | Work Area（plant 级）+ 下属 Work Center | **无 Work Area**；只有 Work Center（plant 级）及其层级 |
| 产能单元 | Work Center（work area 之下） | Work Center（直接挂 plant，含产能/成本） |
| 资源 | Resource（人/设备/工具）挂 work center | Capacity category + EWM Resource（执行单元） |
| 成本 | 无强绑定 | Work Center → Cost Center + Activity Type |
| 工艺锚点 | Work Definition 的 operation | Routing Operation 必须引用 Work Center |

**结论**：Fusion 用"Work Area → Work Center"表达空间与产能；SAP 把空间交给 **Activity Area/Storage Section**，把产能交给 **Work Center**，两者解耦。**解耦更干净**，也更适合我们这种"WMS + 生产"共存的平台。

---

## 4. 线边与补给：PSA 是一等对象

### 4.1 事实

PSA（Production Supply Area）是"把物料从 EWM 仓库暂存到产线/工作中心"的主数据对象（〔高〕EWM PSA）。

层级：
```
Warehouse Number
 └── Storage Type（如 0060 生产暂存）
      └── PSA（如 PSA-LINE-A）
           ├── Staging Bins（1:N，每个 bin 只属一个 PSA，顺序控制任务生成）
           └── PP Work Center Link（1:N，可服务多个工作中心）
```

- **Supply Type** 四种：①标准暂存（推式 min/max）②Kanban 拉动 ③直送产线（无暂存 bin）④PICK+GO（拣货直送线边）（〔高〕）。
- PSA 始终属于**一个 Warehouse Number**，不能跨仓（〔高〕）。
- PSA 可服务**多个 Work Center**；每个链接带自己的补货控制参数（〔高〕）。
- 补货控制：最小/最大量、补货提前期、来源存储类型、Kanban 控制循环（〔高〕）。

### 4.2 对本项目的含义

PSA 同时具备我们 `work_area` 想要的四件事：**暂存位集合 + 关联工作中心 + 补货策略 + 任务生成顺序**。

**不应新建 `production_supply_area` 表**，否则与 `work_area` 重复。建议：

| PSA 能力 | 落到我们的对象 |
|---|---|
| 暂存 bin 集合 | `work_area_locations`（已有） |
| 关联 Work Center | `work_area_work_centers`（P2，N:M） |
| 补货策略（min/max/提前期/来源） | `work_area_supply_policy`（P2，或 `area_type='line_side'` 的扩展） |
| Supply Type（推/拉/直送/PICK+GO） | `work_area.supply_type`（P2 枚举） |
| 任务生成顺序 | `work_area_locations.sequence`（P2） |

即：**`work_area` + `area_type='line_side'` 就是 PSA 的泛化**；只有出现"一个工作区需要多套独立补货策略"时才拆子表。

---

## 5. 人力/执行：EWM Resource 是"人/设备 + 队列 + 产能"

事实（〔高〕EWM Resource）：
- Resource 代表能执行仓库任务的人或设备；类型 `HU`（人）/`ME`（MFS 设备）/`CR`（组合）。
- 层级：Warehouse Number → Resource Type → Resource Group → Resource。
- Resource 分配 **Warehouse Queue**（无队列 = 收不到任务）；带**最大重量/体积/容器数**产能、**班次日历**。
- Warehouse Order 分配给 Resource，确认后关闭，用于产能/工时统计。
- 与我们的映射：`task_group` 的派工队列 ≈ Queue；`executor_assignee` ≈ Resource；`equipment` ≈ ME 资源；缺 **Resource Type/Group/产能/班次**。

---

## 6. 资产/技术位置：Functional Location ≠ Storage Location

事实（〔高〕SAP PM 技术对象）：
- **Functional Location（功能位置）**：工厂内**逻辑/空间位置**，按 structure indicator 形成层级（如 `PLANT01-BLD02-FL01-BAY04`），是"维修发生的地方"，可挂功能位置 BOM、测量点。
- **Equipment（设备）**：可安装/拆卸/移动的单台资产，保留全生命周期历史；安装到功能位置，换件时"拆下-装上"并转移历史。
- **维修工厂 vs 计划工厂**：物理工厂与集中计划工厂可以不同（集中/分散/混合维修模式）。

对本项目：
- `equipment` + `equipment_installation` 已覆盖"设备 + 位置历史"；
- 缺**功能位置层级**（技术位置，不是存储位置）。P2 可加 `functional_location`（或复用 `location` 增 `location_role='functional'`，但会污染存储树，**不推荐**）。

---

## 7. 三轴咬合：SAP vs Fusion vs 本项目

| 维度 | Fusion | SAP | 本项目 | 结论 |
|---|---|---|---|---|
| 工厂 | Inventory Org（plant 型） | Plant | `warehouse` + `warehouse_role` | 用角色区分即可 |
| 库存归属点 | Subinventory | Storage Location | **缺失** | P1 过渡、按需引入 |
| 货位 | Locator | Storage Bin | `bin` | 一致 |
| 物理分区 | Zone | Storage Type / Section | `zone` + `location_class` | 基本一致 |
| 仓内作业区 | WMS Work Area（facility） | **Activity Area** | `work_area`（warehouse 级） | **保持 warehouse 级** |
| 线边补给区 | （subinventory + 补货） | **PSA**（warehouse 级 + work center） | `work_area(area_type=line_side)` + P2 策略 | 泛化，不新建表 |
| 生产区域 | Work Area（plant） | 无（Work Center 层级） | 不建；用 work_center 层级 | 不为它扩 work_area |
| 产能单元 | Work Center | Work Center | **缺失** | P2 新建 |
| 执行资源 | Resource / Instance | EWM Resource | executor + equipment | P2 补队列/产能 |
| 技术位置 | 无独立对象 | Functional Location | **缺失** | P2 可选 |
| 设备 | Equipment | Equipment | `equipment` | 一致 |

---

## 8. 对 `work_area` 设计的最终校准

上一份 Fusion 文档提出"选项 B：work_area 支持 site/warehouse 双级"。**SAP 证据要求收回这个建议**：

| 理由 | 说明 |
|---|---|
| SAP 的作业区（Activity Area）**始终属于 Warehouse Number** | 不跨仓，更不跨到 plant/site |
| SAP 的线边区（PSA）**始终属于一个 Warehouse Number** | 跨仓线边不是标准需求 |
| 生产区域/产能是 **Work Center（plant 级）**，不是作业区 | 用 `work_center` 承载，不要塞给 `work_area` |
| Fusion 制造 Work Area 的 plant 级语义 | 由 `work_center` 层级（`parent_work_center_id`）或 P2 `production_area` 承载 |

**最终口径（建议）**：

1. `work_area.warehouse_id` **保持必填**；`scope_level` 不做。
2. `work_area.area_type` 增 `line_side / vas / staging / quarantine / count / pick / putaway / replenish`。
3. 新增 `work_area_work_centers`（P2，N:M），承载 PSA 的"服务多个工作中心"。
4. 新增 `work_center`（P2）：`plant_id(warehouse_role=plant)`、`category(machine/labor/machine_labor/line)`、`capacity`、`shift`、`cost_center`、`parent_work_center_id`。
5. `work_area_supply_policy`（P2）只在需要多套补货策略时拆。
6. 仍然**禁止** `location.work_area_id`。

这样：仓内区、线边区、VAS 区都是 `work_area`；工厂产能是 `work_center`；两者 N:M 关联；没有 site 级 work_area。

---

## 9. 缺口与分期

| # | 缺口 | 期 | 建议 |
|---|---|---|---|
| S1 | 无 Storage Location / Subinventory 层 | P1 观察 | `location_class.stocking_role` 过渡；独立核算/计划时再建 |
| S2 | 无 `work_center`（产能/成本/班次） | P2 | 新建；挂 plant；`parent_work_center_id` 做层级 |
| S3 | 无 `work_area` 线边补货策略 | P2 | `area_type=line_side` + supply policy |
| S4 | 无资源队列/产能/可用工时 | P2 | 派工队列 + resource type/group；复用 `task_group.executor_*` |
| S5 | 无功能位置层级 | P2 | `functional_location`，不复用存储 `location` |
| S6 | 无存储类型（Storage Type）显式分组 | P2 观察 | 可用 `location_class.code` 前缀或新增 `storage_type` 轻对象 |

**不做**：不把 work_area 扩到 site；不新建 `production_supply_area`；不复用 `location` 表达功能位置。

---

## 10. 验收标准

| 编号 | 断言 |
|---|---|
| AS-01 | 一个 bin 可同时属于"拣货区/盘点区/线边区"多个 work_area，且都只挂同一 warehouse |
| AS-02 | 线边 work_area 可关联多个 work_center，一个 work_center 可被多个 work_area 服务 |
| AS-03 | 线边 work_area 的暂存 bin 顺序可配置，任务生成按顺序 |
| AS-04 | 工厂（`warehouse_role=plant`）下可建 work_center，work_center 不能跨 plant |
| AS-05 | work_area 成员变更不产生库存事务、不改任务历史 |
| AS-06 | 不存在 `location.work_area_id` 字段；work_area 关系只经成员表 |

---

## 11. 开放问题

| # | 问题 | 倾向 |
|---|---|---|
| Q1 | work_area 是否需要 `width/height/weight` 级容量？ | P2；先靠 `location_class` |
| Q2 | `work_center` 是否要独立于 `equipment`？ | 是；work_center 是产能/成本单元，equipment 是资产卡，N:M 关联 |
| Q3 | 线边补货策略放 `work_area` 还是 `work_area_supply_policy`？ | 单策略放 work_area；多策略拆子表 |
| Q4 | 是否需要 `storage_type` 轻对象？ | 观察；现有 `location_class` 可先覆盖 |
| Q5 | 功能位置用独立对象还是 location 扩展？ | 独立对象；不复用存储树 |

---

## Sources

- [SAP Plant: Storage Locations and Assignment（IT Canvass）](https://itcanvass.com/sap-plant)
- [Plant in SAP MM: Definition and Configuration (OX10)](https://www.saponlinetutorials.com/how-to-create-plant-in-sap-mm-define-plant/)
- [Define Storage Location in SAP – OX09 Configuration Guide](https://www.learntosap.com/mmtutorialdefinepurchaseorg.html)
- [Storage Location in SAP MM – Configuration & Examples](https://www.saponlinetutorials.com/how-to-create-storage-location-in-sap-mm/)
- [SAP EWM – Quick Guide（组织单元：Warehouse Number / Storage Type / Storage Section / Storage Bin / Activity Area / Quant）](https://www.tutorialspoint.com/sap_ewm/sap_ewm_quick_guide.htm)
- [SAP EWM Production Supply Area](https://sap.gugulii.com/docs/s4-ewm/ewm-a04-04/)
- [SAP PP Work Center](https://sap.gugulii.com/docs/s4-pp/pp-a03-01/)
- [SAP EWM Resource](https://sap.gugulii.com/docs/s4-ewm/ewm-a06-01/)
- [Demystifying Functional Locations and Equipment in SAP Plant Maintenance](https://leantech.com/post/sap-pm-technical-objects)
- [Warehouse Management with SAP S/4HANA — Organizational Structures（SAP PRESS 目录）](https://www.sappress.com/warehouse-management-with-sap-s4hana_5480/toc/4337)
- [Integration of Production Supply (PP) in EWM（PDF）](https://learning.scmgurus.com/wp-content/uploads/2024/07/PP-EWM-Integration-.pdf)
