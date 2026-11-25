# 其他头部 WMS 产品补充研究（主数据 / 基础数据）

> 目的：在 Oracle / SAP 三篇研究之外，横向核对其他头部产品，找出**我们尚未覆盖**的主数据与基础数据机制。
> 结论只写"增量"，已覆盖的不重复；每条建议都给出落点与优先级。
>
> 证据等级：〔官〕= 厂商官方文档；〔中〕= 厂商公开资料/行业资料（原文为准）。

---

## 0. 结论先行

**三家产品（Microsoft D365、Manhattan、Blue Yonder）在"库位档案"上的结构与我们完全同构**：

| 厂商 | 三件套 | 我们的对应 |
|---|---|---|
| D365 | Location profile + Location format + Location directive | `location_class` + `location_format`（新增）+ `strategy_sequence` |
| Manhattan | Location type + Location attributes + Putaway/Allocation strategy | 同上 |
| Blue Yonder | Location type + Storage profile + Strategy/Slotting | 同上 |

这验证了综合设计的方向。**真正的增量集中在 9 处**（§3），其中 4 处是 P0/P1 应该补的：

1. 库位**命名模板**与**校验位**（D365 location format / check digit）
2. 库位**负库存开关**、**多货主混放**、**是否参与循环盘点**（D365 profile）
3. **容器类型**（尺寸/容积/承载）与库位允许容器限制（D365 container types）
4. **批次处置码**（可用/不可用 + 分流程锁定）（D365 batch disposition）

其余 5 处（工作池/动态分类、越库、拣货模式、储位热度、位内位置）建议放 P2。

---

## 1. 调研范围与证据

| 产品 | 覆盖重点 | 证据 |
|---|---|---|
| **Microsoft Dynamics 365 SCM（Advanced WMS）** | 库位档案、库位格式、库位指令、工作模板/工作池、容器类型、批次处置码 | 〔官〕learn.microsoft.com，字段级可核 |
| **Manhattan Active Warehouse Management** | 库位属性、动态分配策略（FIFO/FEFO/小量优先/同库位合并）、储位优化 | 〔中〕厂商页面与行业文章，机制层面 |
| **Blue Yonder WMS** | 仓库布局（building/area/location type/zone）、储位智能（需求模式/收货频次/空间利用/巷道） | 〔中〕官方 FAQ 与课程大纲 |
| **FLUX（富勒）** | 库位/库区/循环级别、批次属性、包装、越库、波次（边拣边分/先拣后分）、多货主/多计量单位 | 〔中〕官网与白皮书 |
| **Infor / Körber** | 与上述同构（location type + attributes + strategy），无新增维度 | 〔中〕行业资料 |

> Manhattan / Blue Yonder 的详细字段手册需客户账号，本文只取**机制**层面可公开验证的部分，不臆造字段名。

---

## 2. 各产品关键机制（只列差异点）

### 2.1 D365：库位档案（Location profile）

一个 profile 被多个库位复用，字段分四组〔官〕：

| 组 | 字段 | 我们是否有 |
|---|---|---|
| 通用 | Location format（命名结构：aisle/rack/shelf/bin 分段） | ❌ 只有 code 正则 |
| 通用 | Location type（staging / picking / bulk / bay door） | ✅ `location_class` 的 is_* 标记 |
| 通用 | Use license plate tracking（必须挂 LPN） | ✅ `requires_hu` |
| 通用 | **Allow negative inventory** | ❌ |
| 通用 | Allow mixed items / batches / statuses | ✅ 三个布尔 |
| 通用 | **Prevent multiple owners**（寄售/多货主） | ❌ |
| 通用 | **Allow cycle counting**（是否纳入循环盘点） | ❌ |
| 通用 | **Generate check digit**（库位校验位） | ❌ |
| 通用 | **Allowed container type group** | ❌（无容器类型对象） |
| 通用 | Enable item in location（记录该位放过哪些物料） | ❌（可派生） |
| 通用 | Enable location activity date/time（最后移入/移出） | ❌ |
| 通用 | Enable location status（独立于库存状态的库位状态） | ✅ 用 `inventory_lock` 表达（更严谨） |
| 容量 | Storage unit（按托/箱计） | ⚠️ `max_qty` 太粗 |
| 容量 | Volumetric method（可用尺寸 vs 固定容积） | ❌ |
| 容量 | Usable height / width / depth / volume | ❌ |
| 补货 | **Exceed location capacity** + overflow 数量/百分比 | ❌ |

### 2.2 D365：库位指令（Location directive）

| 机制 | 内容 | 我们的对应 |
|---|---|---|
| 头 | Work order type + Work type（Put/Pick）+ Sequence + Directive code | `warehouse_order_type` + `strategy_sequence` |
| 行 | Sequence / From-To quantity / Unit / Locate quantity / Restrict by unit / **Round up to unit** / Locate packing quantity / **Allow split** | `strategy_sequence_line`（缺数量区间/取整/拆分） |
| 行 | **Scope**（单物料 / 多物料 / 单订单 / 全部） | ❌ |
| 行 | Applicable disposition code（按批次处置码选指令） | ❌ |
| 动作 | Fixed location usage / Allow negative / Batch enabled / **Strategy** | `strategy_type` |
| 工具 | **Acceptance tests**（指令的自动化回归） | ❌（工程实践） |

### 2.3 D365：工作模板 / 工作池 / 越库

| 机制 | 内容 | 我们的对应 |
|---|---|---|
| Work template | 按 work order type 定义行序列（Pick → Put），可设最大行数/分组 | `wave_template.task_split_rule` + `task` |
| Work pool | 工作分组，用于派工与筛选 | P2 `warehouse_order` |
| Dynamic work classification | 按公式动态给工作打分类（如按 zone） | P2（我们按 `work_area` 聚合即可） |
| Work order type = **Cross docking** | 收货直接生成"拣+放"到发运位，跳过上架 | ❌ 未纳入 |

### 2.4 D365：容器类型

- `container type`：尺寸、自重、容积、可堆叠、材质〔中/官〕。
- 库位可限制"允许的容器类型组"；容积计算可基于容器实际尺寸。
- 对应我们：`handling_unit.hu_type` 只有 5 个枚举，**没有规格主数据**。

### 2.5 D365：批次处置码（Batch disposition）

- 处置码状态二值：**Available / Unavailable**〔官〕。
- Unavailable 时按流程分别锁定：主计划、预留、拣货、发运（可逐项调整）。
- 与我们 `stock_status='blocked'` 的区别：处置码是**批次级、分流程**的；我们目前只有库存级三态 + 待建锁码。

### 2.6 Manhattan / Blue Yonder / FLUX 的增量

| 厂商 | 机制 | 价值 |
|---|---|---|
| Manhattan | 动态分配策略：小量优先清位、同库位合并拣货、FIFO/效期、渠道差异化 | 我们的 `strategy_sequence_line.strategy_type` 已覆盖类型，**缺"按渠道/客户差异化"的作用域** |
| Blue Yonder | 储位智能：需求模式、收货频次、空间利用、bin size、行走路径、存储约束 → 可解释建议 | 我们的 `reslot_suggestion`（P2）应补这些因子 |
| FLUX | **循环级别**（velocity class）与 ABC 分列；批次属性；包装；越库；**边拣边分/先拣后分**；多货主；多计量单位；温区/避光 | 循环级别、越库、拣货模式、存储环境四项未覆盖 |
| FLUX | 安全库存/库存预警 | 属计划域，**不纳入 WMS** |

---

## 3. 补充建议（S1–S12）

### P0/P1（建议纳入本轮设计）

| # | 建议 | 具体设计 | 依据 | 优先级 |
|---|---|---|---|---|
| **S1** | 库位命名模板 | 新增 `location_format`：`code, name, segments_json[{seq,label,length,separator}], warehouse_id, status`；建 bin 时按模板生成并校验 | D365 Location format | P1 |
| **S2** | 库位校验位 | `location.check_digit`（1 位）；RF 作业必须回扫校验 | D365 check digit | P1 |
| **S3** | 负库存策略 | `location_class.allow_negative`，**默认 false**；与 `requires_hu` 互斥（D365 同规则） | D365 profile | P0（默认值决策） |
| **S4** | 多货主混放控制 | `location_class.prevent_multiple_owners`；校验用余额的 `owner_party_id` | D365 profile | P1 |
| **S5** | 是否参与循环盘点 | `location_class.cycle_count_enabled`；收货/暂存位设 false | D365 profile | P1 |
| **S6** | 容器类型主数据 | 新增 `container_type`：`code, name, hu_type, length/width/height, tare_weight, max_weight, volume, stackable, status`；`location_class.allowed_container_type_group`；`handling_unit.container_type_id` | D365 container types | P1 |
| **S7** | 库位容积算法 | `location_class` 增 `storage_uom_id`、`usable_height/width/depth`、`usable_volume`、`volumetric_method(dimensions/fixed_volume)` | D365 Dimensions | P1 |
| **S8** | 补货超容策略 | `replenishment_policy` 增 `exceed_capacity(bool)`、`overflow_threshold_type(qty/percent)`、`overflow_value` | D365 Replenishment | P1 |
| **S9** | 指令作用域与数量规则 | `strategy_sequence` 增 `apply_scope(single_item/multi_item/single_order/all)`、`customer_scope`（渠道差异化）；`strategy_sequence_line` 增 `from_qty/to_qty/round_up_uom/allow_split` | D365 directive + Manhattan | P1 |
| **S10** | 批次处置码 | 复用 `lock_code`：`scope=batch` + 新增 `block_planning/block_reservation/block_pick/block_ship` 四个开关；批次可用性由处置码派生，**不新增对象** | D365 disposition | P1 |

### P2（记录，不本轮实施）

| # | 建议 | 说明 |
|---|---|---|
| **S11** | 越库（cross-docking） | `delivery_line.cross_dock=true` + 收货后直接生成"暂存位→发运位"任务，跳过上架；需要与发运计划联动 |
| **S12** | 拣货模式与工作池 | `wave_template.pick_mode(discrete/batch/cluster/zone/pick_sort)`；`work_pool` + 动态工作分类，替代部分 `warehouse_order` 职责 |
| **S13** | 储位热度与优化建议 | `reslot_suggestion` 补因子：`velocity_class`、`receipt_frequency`、`space_utilization`、`travel_cost`、`expected_gain` |
| **S14** | 位内位置 | `handling_unit.position_no`（同一库位多托的位序），仅深位货架需要 |
| **S15** | 指令验收测试 | 业界做法（D365 acceptance tests）：用样例数据回归库位指令，建议作为测试资产而非对象 |

### 明确不采纳

| 项 | 理由 |
|---|---|
| Dock appointment / 月台预约 | R11 已定不做 |
| 3D 装箱、立方体优化、机器人调度 | 超出平台边界 |
| 安全库存/补货点计划 | 属计划域（MRP/DRP），WMS 只消费 |
| 3PL 计费、货主结算 | 非 WMS 主数据 |

---

## 4. 对现有设计文档的增量补丁

### 4.1 主数据文档（`spec-wms-masterdata-foundation`）

在 `location_class` 字段表追加：

```
allow_negative            bool   默认 false
prevent_multiple_owners   bool   默认 false
cycle_count_enabled       bool   默认 true
allowed_container_type_group  string 可空
storage_uom_id            int    可空
usable_height/width/depth number 可空
usable_volume             number 可空
volumetric_method         enum   dimensions / fixed_volume，默认 fixed_volume
```

新增对象：`location_format`、`container_type`。

### 4.2 综合设计文档（`spec-wms-domain-model-synthesis`）

- `strategy_sequence` 增 `apply_scope`、`customer_scope`；行增数量区间/取整/拆分。
- `lock_code` 增四个分流程开关（S10），并明确"处置码 = 批次级锁码"。
- P2 增：越库、拣货模式、工作池。

### 4.3 新增校验规则（续 MD 编号）

| 编号 | 规则 |
|---|---|
| MD-16 | `allow_negative=false` 的库位，过账后余额不得为负 |
| MD-17 | `prevent_multiple_owners=true` 时，同库位不得出现两个非 0 `owner_party_id` |
| MD-18 | `cycle_count_enabled=false` 的库位不得被 `count_template` 选中 |
| MD-19 | `requires_hu=true` 时入库必须带 `hu_id` 且 `container_type_id` 在允许组内 |
| MD-20 | 库位容积校验按 `volumetric_method` 计算，超出即拒绝上架建议 |

---

## 5. 一句话总结

**没有发现"必须推翻现有设计"的新范式**；增量集中在"库位的工程化细节"（命名/校验位/负库存/多货主/容积算法/容器类型）与"批次的可用性分级"（处置码）。这些正是从"能跑通"到"能上生产"之间最容易漏的一层。

---

## Sources

- [Create a location profile – Microsoft Learn](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/tasks/create-location-profile)
- [Configure locations in a WMS-enabled warehouse – Microsoft Learn](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/tasks/configure-locations-wms-enabled-warehouse)
- [Work with location directives – Microsoft Learn](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/create-location-directive)
- [Warehouse configuration overview – Microsoft Learn](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/warehouse-configuration)
- [Control warehouse work by using work templates and location directives – Microsoft Learn](https://learn.microsoft.com/fil-ph/dynamics365/supply-chain/warehousing/control-warehouse-location-directives)
- [Dynamic work classification – Microsoft Learn](https://learn.microsoft.com/fil-ph/dynamics365/supply-chain/warehousing/dynamic-work-classification)
- [Use batch disposition codes – Microsoft Learn](https://learn.microsoft.com/en-us/dynamics365/supply-chain/inventory/batch-disposition-codes)
- [Define inbound warehouse processes based on container types – Microsoft Learn](https://learn.microsoft.com/en-in/dynamicsax-2012/appuser-itpro/define-inbound-warehouse-processes-based-on-container-types)
- [Warehouse layout (location capacity) – Microsoft Learn](https://learn.microsoft.com/is-is/training/modules/work-inventory-management/warehouse-layout)
- [Manhattan – Warehouse stock management: dynamic allocation strategies](https://www.manh.com/en-gb/our-insights/resource-types/articles/warehouse-stock-management-orchestrating-automation-without-losing-control)
- [Blue Yonder – AI-powered WMS FAQ (slotting intelligence)](https://fr.blueyonder.com/resources/blue-yonder-ai-powered-wms-unified-faq)
- [Blue Yonder – 2026.2 Release: Advanced Slotting Visual Heatmaps](https://blueyonder.com/release-announcements/2026-2-release/cognitive-solutions-for-execution)
- [Blue Yonder – Administrator Role: warehouse layouts, location types, zones](https://education.blueyonder.com/subscription-courses/5701-wms-adminstrator-role/)
- [FLUX WMS 产品页（库位/库区/循环级别、批次、包装、越库）](http://www.wms.com.cn/fluxwms)
- [FLUX WMS 白皮书（波次规则、边拣边分/先拣后分）](https://m.book118.com/try_down/917155123030006064.pdf)
