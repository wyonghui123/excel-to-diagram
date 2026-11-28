# WMS 主数据与基础数据——实现规格（单一事实 × 元数据驱动）

> 上位设计：[主数据与基础数据深化设计](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-2026-11-23.md) · [域模型综合设计](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-domain-model-synthesis-2026-11-23.md)
> 外部校准：[其他头部 WMS 补充研究](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-other-vendors-2026-11-23.md)
>
> 本文是**可实施契约**：只定"谁拥有事实、字段怎么声明、校验落在哪层"，不重复论证研究结论。
> 所有声明必须落在 `meta/schemas/*.yaml`；不得用动态 DDL、宽表或 JSON 承载核心事实。

---

## 0. 两条硬约束的可执行定义

### 0.1 单一事实（SOT）

> 每个业务事实有且只有一个权威存储；其余出现同一事实的地方，必须**可重算**，且禁止直写。

判定三问（任一为"是"则必须建投影声明，不能双写）：

1. 同一数值/状态是否出现在两张表？
2. 能否由另一处 100% 重算（同事务或定时）？
3. 两处不一致时，谁是裁判？

### 0.2 元数据驱动

| 能力 | 平台机制 | 本规格的用法 |
|---|---|---|
| 对象/字段 | `meta/schemas/*.yaml` | 所有新对象只声明，不写建表脚本 |
| 枚举 | `enum_values` | 禁止在 Python 里维护枚举常量集合 |
| 状态机 | `state_machine`（如 `task.yaml`） | 主数据用 active/inactive；`inventory_lock` 用 active/released/expired |
| 动作/权限 | `actions` + `authorization.permissions` | 释放锁定、激活/停用等全部声明 |
| 组织域 | `org_scope` | 每个对象显式声明 direct / inherited |
| 只读面 | `import_export.auto_crud: false` + read/list 动作 | 投影对象禁止 CRUD |
| 派生字段 | `computed:`（行→头求和）/ `ui.editable: false` | 能用 computed 就用；跨表派生由服务维护 |
| 跨对象校验 | L3 服务 + 错误码 | 平台 DSL 表达不了的，集中在一处服务，不散落 |

**弹性属性边界**（`attribute_definition.yaml` 头注第 5 条，原文约束）：
> 参与计算、需索引、被引用、有生命周期、切权限的属性，一律走物理字段，不进 EAV。

据此：容量、混存、拣货顺序、校验位、容器规格 **全部是物理字段或独立对象**，不得下沉到 `attribute_definition`。

---

## 1. 单一事实矩阵（SOT-01～SOT-15）

| # | 事实 | 唯一权威 | 投影 / 派生 | 直写禁令 | 校验 / 重算 |
|---|---|---|---|---|---|
| SOT-01 | 库存数量 | `inventory_transactions` | `inventory_balances.qty_on_hand` | 余额禁止手改 | 按六维重算；差异巡检 |
| SOT-02 | 已预留量 | `inventory_reservations` | `inventory_balances.qty_reserved` | 余额列禁止手改 | 服务同事务回写 + 重算 |
| SOT-03 | 锁定量 | `inventory_locks` | 可用量（读时扣减） | 不落余额列 | 释放即状态迁移 |
| SOT-04 | 可用量 | 派生 | 无存储 | 禁止存储"可用量"列 | `on_hand - reserved - locked` |
| SOT-05 | 容器位置 | `handling_unit.location_id` | 无 | 只能经搬运服务改 | 必须伴随数量移动（I1） |
| SOT-06 | 容器内容 | `handling_unit_items` | 无 | 只能经装箱/拆箱服务改 | 拆箱=删行；`uq_serial_in_hu` |
| SOT-07 | 序列位置 | `serial_number.current_location_id` | 在箱时由容器派生校验 | 只能经序列服务改 | 与容器位置一致（I2） |
| SOT-08 | 批次数量 | **不应存在** | 余额按 batch 聚合 | `batches.qty` 停写、只读 | 重算一致（AC-05） |
| SOT-09 | 库位层级/深度 | `location.parent_id` | `location.object_level` | 禁止手填 depth | 写入时由父级 +1 派生 |
| SOT-10 | 库位校验位 | `location.code` | `location.check_digit` | 禁止手填 | 按算法重算（AC-10） |
| SOT-11 | 库位行为/容量 | `location_class` | 读时 `COALESCE(location.pick_sequence, class.pick_sequence)` | bin 不重复存容量 | 类改后即时生效 |
| SOT-12 | 作业区成员 | `work_area_locations` | 无（禁止 `location.work_area_id`） | 不建反向列 | N:M 唯一键 |
| SOT-13 | 容器规格 | `container_type` | `handling_unit.hu_type` 保持一致 | 禁止两处各填 | 服务同步 + 校验 |
| SOT-14 | 批次可用性 | `lock_code`（batch 作用域）+ `inventory_locks` | 余额可用量 | 禁止写 `stock_status` | 处置码→锁行 |
| SOT-15 | 波次分配量 | `inventory_reservations` | `wave_line` 读时聚合 | **删除 `wave_line.allocated_qty`** | 聚合校验 |
| SOT-16 | 库存归属组织 | `inventory_balances.org_id` / `inventory_transactions.org_id` | 无 | **`location.org_id` 不得作为归属校验** | 单组织位由 class 策略保证 |
| SOT-17 | 容器所属组织 | `handling_unit.org_id` | 无（内容行无 org） | 一箱只属一个 org | 装箱时校验物料账 org |
| SOT-18 | 作业区归属仓 | `work_area.warehouse_id`（声明域） | 成员仓由 `location` 父链派生 | 成员仓不得另存 | 二者必须相等（MD-27） |
| SOT-19 | 库位资格（可存/可拣/可收/可发） | `location_class` 布尔字段 | 无 | `stocking_role` / `area_type` 不得参与资格判定 | 上架/拣货只看布尔（MD-31） |
| SOT-20 | 作业区组织归属 | `location.org_id`（所属 warehouse，空=共享） | 无（`work_area` 不建 `org_id`） | 作业区不得自带组织列 | 派工/权限按派生值校验（EX-24） |
| SOT-21 | 容器类型 | `container_type`（`category` / `tare_weight` / `max_volume`） | `handling_unit.container_type_id`（实例引用）；`handling_unit.hu_type` 为**派生只读**副本 | `hu_type` 与 `container_type_id` 不得双填不一致；`packaging_item_id`（容器即物料）不得与 `container_type_id` 并存 | 建箱时由类型写 `hu_type`；换类型时重算（MD-22） |
| SOT-22 | 容器物理测量 | 装箱时点快照：皮重取 `container_type`，净重由内容汇总 | `handling_unit.gross/tare/net_weight/volume` 只展示 | 禁止用快照反推或回写 `container_type` | 净重=Σ内容净重；总重=净重+皮重（±容差） |
| SOT-23 | 数量换算 | `uom_conversions.factor`（以 `uom_group_id` 组内基准为单位） | `uoms.uom_group_id`（组归属，非换算值） | `item_uom_conversions` 不得另立一套系数；`pack_spec_line.qty_per_parent` 只做装箱推导 | 同组往返换算偏差 ≤ 容差（AC-22） |
| SOT-24 | 容器层级 | `handling_unit.parent_hu_id` | `root_hu_id`（派生：顶层祖先） | 禁止手填 `root_hu_id`；禁止跨 org 嵌套 | 变更时重算 root；环检测 + 深度上限 |
| SOT-25 | 混装约束（双作用域） | **库位级** = `location_class.allow_mixed_item/batch/status` + `allow_mixed_org` + `prevent_multiple_owners`；**容器级** = `pack_specs.mixing_constraint` | 求值结果派生，不落列 | 两作用域不得各自命名维度；规则层（`asset_rule_codes`）不得复制维度定义，只加严重度/例外；**维度词表唯一真源 = `meta/core/container_rules.py::MIXING_DIMENSIONS`**，spec / 守卫 / 服务均不得列举第二份（MD-34） | 维度值缺失（None/空串）视为**不可比较**，与任何值都冲突 |
| SOT-26 | 库位容量 | `location_class.max_hu_count / max_qty / max_weight`（+ `max_qty_uom_id`） | 无（读时校验） | `location` 不得另存容量列 | 上架/建箱时校验；**P1.5 接线（W8）**，参数默认 `off` |
| SOT-27 | 库位当前占用（派生） | 读时聚合：HU 数 = `handling_units` 中 `location_id=? AND status<>'shipped'` 的行数；重量 = 同集 `Σ net_weight`；数量 = `inventory_balances` 中 `location_id=?` 的 `Σ qty_on_hand` | 无（不落列） | `location` / `location_class` 不得存"当前占用"列；不得用 `warehouse_task`、`handling_unit_items` 估算占用 | 与 SOT-26 配对使用；W8 唯一读取点 |

> 补充：`inventory_count_line.variance_qty` 是派生（`counted - snapshot`），服务维护、`ui.editable:false`；`handling_unit.root_hu_id` 是派生（顶层祖先），`parent_hu_id` 变更服务内重算。
>
> SOT-05 措辞澄清（与作业层 SOT-E23 对齐）：`handling_unit.location_id` 是**实物位置权威**；`inventory_transactions.location_id` 是**库存所在库位权威**。两者不是同一事实，跨库位移动时由 `hu_transaction(move)` 绑定校验一致，不得互相覆盖。

---

## 2. 审视结论（V-01～V-16）

对三份设计文档逐条做"单一事实 + 元数据驱动"审查，裁决如下。

| # | 审视点 | 原设计 | 裁决 | 处理 |
|---|---|---|---|---|
| V-01 | `wave_line.allocated_qty` | 综合设计 §2.2 增列 | **违反 SOT**：与预留重复 | 删除该列；读时聚合 `inventory_reservations` |
| V-02 | `delivery_line.allocated_qty` | 综合设计 §2.2 增列 | 同上 | 删除；同理不落列 |
| V-03 | `batches.qty` | 已有列 | **第二数量源** | 降级为只读投影；停止写入；加巡检 |
| V-04 | `inventory_balance.qty_reserved` | 已有投影 | 合法（已声明），但缺重算 | 补重算与漂移告警 |
| V-05 | `hu.location_id` vs 事务 `location_id` | 两处都记位置 | **不是重复**：容器位置 vs 数量位置 | 用 I1 绑定，不合并 |
| V-06 | `serial.current_location_id` | 独立列 | 合法（个体账），在箱时须等于容器位置 | 加一致性校验 |
| V-07 | `item.batch_tracked` | 缺失 | 主数据真相，必须补 | 新字段（P0） |
| V-08 | 库位容量/混存放 EAV | 曾考虑 `attribute_definition` | **违反平台边界**（参与计算/需索引） | 建 `location_class` 物理对象 |
| V-09 | `location_class.allowed_container_type_group` | 补充研究 S6 用"组" | 引入无必要的第三层 | 改为 N:M 表 `location_class_container_type` |
| V-10 | `stock_status` / `lock` / 处置码 | 三种"不可用" | 职责不同，不得互相写 | 状态=余额事实；锁=叠加限制；处置码=批次级锁码 |
| V-11 | `location.status` vs 临时禁收禁发 | 可能混用 | 生命周期 ≠ 运营管控 | 前者主数据，后者 `inventory_lock` |
| V-12 | `zone` vs `work_area` | 曾想给 zone 加类型 | 结构 ≠ 行为 | zone 不动，work_area 独立 N:M |
| V-13 | `strategy_sequence` vs `lookup_sequence` | 名似 | **禁止复用**（定价键检索） | 新建对象；lint 禁止引用 |
| V-14 | `location_format` vs `code` | 新增模板 | 模板是规则，code 是事实 | 模板只校验/辅助生成，不存"当前编码" |
| V-15 | `lock_code.scope_level` | 与锁行范围字段并存 | 一个是策略，一个是事实 | 保留但明确：scope 只做允许范围校验 |
| V-16 | `pick_sequence` 两处 | class 默认 + location 覆盖 | 合法覆盖模式，需定优先级 | `location` 非空优先，否则 class |
| V-17 | `location.org_id` 被当作库存归属 | 非空即强制等于单据组织 | **违背 S7（账/地分离）**：org 是账的属性，同一库位可放多组织货 | 降级为"可见范围"；隔离策略移到 `location_class.allow_mixed_org`；guards 改为按 class 校验库存 org 混放 |
| V-18 | 混组织没有显式策略 | 空 org 库位静默放行 | 行为不可控 | 新增 `allow_mixed_org`，默认 false；开启者必须 `org_id` 为空（MD-25） |

### 2.1 二次审视：工厂侧对象（2026-11-24，V-19～V-28）

对 §4.1 `warehouse_role`、§4.2 `stocking_role`、§4.6 `work_area`、§4.10 P2 草案逐条做单一事实审查：

| # | 审视点 | 问题 | 裁决 | 处理 |
|---|---|---|---|---|
| V-19 | "同 plant" 缺推导路径 | `work_center.plant_id` 指向 role=plant 的 warehouse，`work_area.warehouse_id` 指向任意 warehouse，未定义如何判同 plant | 本模型一个 facility = 一个 warehouse，**plant 即 warehouse**：同 plant ⇔ `work_center.plant_id = work_area.warehouse_id` | MD-29 补等式；不新增 plant 列 |
| V-20 | `work_area_supply_policy` 与 `replenishment_policy` 重复 | 水位、提前期、触发方式（min/max、Kanban）在既有 `replenishment_policy` 已存在 | **删除独立表**；P2 扩展 `replenishment_policy`（作用域加 work_area、增补给方式/方向/暂存顺序） | §4.10.3 重写 |
| V-21 | 任务作业区双写 | `task_group.work_area_id` 与 `warehouse_task.work_area_id` 可能承载同一事实 | 任务作业区唯一权威 = `warehouse_task.work_area_id`；组上仅为队列默认，**不复制** | 作业层 SOT-E17 |
| V-22 | `warehouse_task.work_area_id` 语义未定 | 可能被理解为源区、目标区或派工区 | 定义为**派工区**；源/目标所属区由 location 派生，不落列 | 作业层 SOT-E18 |
| V-23 | 资格判定出现两个来源 | `is_storable/is_pickable` 与 `stocking_role/area_type` 都可被当成"能不能放" | 资格唯一权威 = `location_class` 布尔；`stocking_role` / `area_type` 只做筛选、排序、派工 | MD-31 |
| V-24 | 作业区组织归属无权威 | `work_area` 无 `org_id`，但 EX-24 要求按 org 校验 | 由所属 warehouse 的 `org_id` 派生（空=共享），作业区不建组织列 | SOT-20 + EX-24 |
| V-25 | 三套优先级 | `work_area.priority`、`putaway_rule.priority`、`strategy_sequence_line.seq` 都可排序 | `work_area.priority` 只用于**同 `area_type` 内**命中顺序；策略选路唯一权威仍是 `strategy_sequence` | §4.6 注 |
| V-26 | 补给来源双字段 | `source_location_class_id` 与 `source_storage_type` 描述同一来源 | 合并后只保留 `from_location_class_id`（复用既有字段），删除 `source_storage_type` | 随 V-20 处理 |
| V-27 | 产能重复计数 | `work_area_resource_groups` 可同时挂父子工作中心 | 只允许挂**叶子**工作中心；父节点产能读时汇总，不落列 | MD-32（P1） |
| V-29 | 容量与能力混为一谈 | 容易把 `resource_capacity`（数量口径）当作 `resource_capability`（资质）的子类 | **确认两者并行**：capability = 技能/资质（skill+level），capacity = 人工工时/设备工时/工装位/载重/体积/场地容量六类；库位容量不新增列，用 facility 资源 + `resource_capacity(facility_capacity)` 表达（P3） | §4.10.1 注 + 不新增 location 容量列 |

### 2.2 三次审视：清单级对标（2026-11-28，V-30～V-35）

对"作业层实际消费的主数据"逐对象核对（对象 × 是否接线 × 是否有 SOT 条目 × 缺口），补裁决：

| # | 审视点 | 问题 | 裁决 | 处理 |
|---|---|---|---|---|
| V-30 | `container_type` 与 `hu_type` | 只写"保持一致"，未定权威；另有 `packaging_item_id` 第三条路径 | 权威 = `container_type`；`hu_type` 派生只读；`packaging_item_id` 仅"容器即物料"场景，与 `container_type_id` 互斥 | SOT-21 |
| V-31 | 容器称重/体积 | `handling_units` 与 `container_types` 都存重量体积，易被当同一事实 | 前者是**装箱时点快照**（展示），后者是**规格**（权威） | SOT-22 |
| V-32 | 数量换算无 SOT | `uom_conversions.factor` 是作业层唯一换算消费点，但矩阵未登记；`qty_per_parent` 边界仅靠 SOT-E26 一句话 | 补 SOT-23；明确 `qty_per_parent` 是装箱推导、非账务换算 | SOT-23 + 强化 SOT-E26 |
| V-33 | 容器层级无 SOT | `parent_hu_id/root_hu_id` 无条目，嵌套深度/跨 org 无约束 | 补 SOT-24；root 派生、深度上限可配、禁止跨 org 嵌套 | SOT-24 |
| V-34 | "不能混合"出现两套权威 | 库位级 `allow_mixed_*`（**全仓无业务消费者，死配置**）与容器级 `mixing_constraint`（装箱时生效）语义未拆分 | 拆为双作用域（存储隔离 vs 同箱分组），共用维度词表；规则层只加严重度 | SOT-25 + DS-06 豁免登记 |
| V-35 | 库位容量是未执行的声明 | `max_hu_count/max_qty/max_weight` 有列无消费者，容量权威"有名无实" | 登记权威归属（SOT-26/27），接线排在 P1.5（W8），参数关闭时不改变现状 | SOT-26 + SOT-27 |

### 2.3 对标头部产品（2026-11-28，V-36～V-43）

对标 SAP EWM / D365 SCM / Manhattan / Oracle WMS Cloud / FLUX / C-WMS 的主数据模型，只记录**我们缺且会造成实质业务缺口**的对象。**未建表对象不占 SOT 编号**，避免出现"纸面权威"。

| # | 缺口对象 | 行业出处 | 缺失后果 | 优先级 |
|---|---|---|---|---|
| V-36 | `dangerous_goods`（物料 × UN 号 / 危险类别 / 隔离组） | SAP EWM、Manhattan、Oracle | 危化品与食品、氧化剂与还原剂无法互斥；"不能混合"只能表达同值分组，表达不了**互斥关系** | P1 |
| V-37 | `storage_conditions`（温度 / 湿度 / 冷藏常温分区） | SAP、D365（location profile） | 冷链与常温可同区存放；保质期策略无物理约束 | P1 |
| V-38 | `strategy_sequences` + `putaway_rules`（搜索顺序 + 条件上架） | SAP（search sequence + strategy）、D365（location directive） | 只能套单一规则，无法表达"固定位→空位→追加"及其优先级；与容量、混装无法联动 | P1 |
| V-39 | 容量校验引擎（列已在 `location_class`） | SAP cap check、D365 location profile | 见 V-35；超重超容静默放行 | P1.5（W8，参数默认 off） |
| V-40 | `replenishment_policies` | Oracle、Manhattan、SAP | 拣货面靠人工补货 | P2 |
| V-41 | `warehouse_order_types`（单据/流程类型驱动） | SAP（WOCR）、D365（work template/class/pool） | 不同单据无法走不同作业步骤与确认规则 | P2 |
| V-42 | 劳动力标准（任务类型 × 工时） | Manhattan、Blue Yonder | 无产能基准，排班/KPI 无依据 | P2 |
| V-43 | 批次处置状态（available/quarantine/unavailable 生命周期） | D365 batch disposition | 只有 `lock_code` 单层锁，无法表达质检流程中的状态迁移 | P2 |

**建模方式差异（保留我们方案，但需补约束）**

| 差异 | 行业做法 | 我们做法 | 需补的约束 |
|---|---|---|---|
| 空间层级 | Storage Type → Section → Bin（或 zone → profile → location）三级 | `location` + `location_class` 两级 | 不新增层级；ABC/周转分区用 `location_class` 分类 + `work_area` 表达，禁止塞进容量字段（SOT-11/26） |
| 混装 | 存储类型/位置档案级 mixing rule，含"物料组 × 物料组"互斥 | 声明式同值分组（SOT-25） | 互斥关系（不等即冲突）待 V-36 落表；在此之前只能表达"同值"不能表达"互斥" |
| 包装与容器 | HU 类型 ↔ 包装规格强绑定，建箱取默认尺寸重量 | `pack_specs` 与 `container_type` 无关联 | 建箱默认皮重/体积取自 `container_type`（SOT-22）；绑定关系待 P2 |

> 落地计划（任务卡 / 批次 / 迁移号 / 验收命令）统一见作业层 spec [§15 实施计划](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-impl-2026-11-23.md#L866)，本文只保留权威定义，避免两份计划漂移。

---

## 3. 元数据驱动合规规则（DS-01～DS-10）

| # | 规则 | 落地 |
|---|---|---|
| DS-01 | 新对象一律 yaml 声明；禁止迁移里手写 CREATE TABLE（种子数据除外） | 迁移只做 v 号登记与种子 |
| DS-02 | 枚举只出现在 `enum_values`；服务引用枚举常量必须从元数据读取 | 禁止 `STATUSES = [...]` |
| DS-03 | 状态机必须声明 `state_machine`；服务只调用通用迁移器 | 禁止 if/elif 改状态 |
| DS-04 | 有权限的动作用 `actions` 声明；权限码 `<object>:<verb>` | 禁止在路由里硬编码 |
| DS-05 | 组织域显式声明 `org_scope`；跨组织校验在 L3 | 不默认直通 |
| DS-06 | JSON 只允许出现在"策略参数"（`strategy_sequence_line.params_json`），且必须有参数 schema 注册表 | 核心事实禁止 JSON |
| DS-07 | 派生字段声明 `ui.editable:false`；可求和的用 `computed`，跨表的由服务维护 | 禁止双写 |
| DS-08 | 只读投影对象声明 `import_export.auto_crud:false` + read/list | 禁止导入写账 |
| DS-09 | 跨对象规则集中到一个服务文件，错误码统一登记 | 禁止散落在各 API |
| DS-10 | 每个新对象必须带 `semantics`（meaning/category/aliases/display） | 保证元数据完整 |

> **DS-06 显式豁免登记**（每条例外必须在此表留名，不得就地开洞）：
>
> | 位置 | 内容 | 豁免理由 | 版本约束 |
> |---|---|---|---|
> | `pack_specs.mixing_constraint` | 维度名列表，如 `["batch_id","org_id"]` | 声明式分组键，非核心事实；规范化会引出 N:M 维度表而与 `location_class` 的 `allow_mixed_*` 重复 | schema 名 `mixing_constraint_v1`；维度名必须属于 `MIXING_DIMENSIONS`（SOT-25），服务启动时校验 |

---

## 4. 对象规格

> 字段表为**定稿**；`id/created_at` 等技术字段按平台惯例省略。所有对象 `aspects: [audit_aspect]`、`deletion_policy.mode: restrict`（`inventory_lock` 亦 restrict，释放走状态）。

### 4.1 `location`（改造，P0）

| 字段 | 类型 | 必填 | 默认 | 约束/说明 |
|---|---|---|---|---|
| `location_class_id` | int | 否 | — | 仅 `location_type='bin'` 可填；引用 `location_class` |
| `pick_sequence` | int | 否 | — | bin 级覆盖；为空取 class 默认 |
| `check_digit` | string(2) | 否 | — | 派生自 `code`；只读 |
| `last_in_at` | datetime | 否 | — | 最近移入；服务写（P2） |
| `last_out_at` | datetime | 否 | — | 最近移出；服务写（P2） |
| `warehouse_role` | enum | 否 | — | 仅 `location_type='warehouse'` 可填：plant/storage/dc/store；空视为 storage |

- `object_level` 改为**派生**：写入时由父级 +1；对外只读。
- `org_id`（既有字段）语义收敛为**可见范围**：仅服务 `org_scope` 权限与列表过滤，**不作为库存归属、不作为可入可出校验**；库存归属只看账（`inventory_balances.org_id`）。
- 唯一键/索引：沿用 `code` 唯一；新增 `idx_locations_class (location_class_id)`。
- 动作：沿用 activate/deactivate；新增 `location_generate_code`（按模板，P1，仅预览不落库）。
- `deletion_policy.restrict_on` 增补：`locations` 本身被 `inventory_balances/inventory_transactions` 引用（已有）。
- `warehouse_role`（P1）只表达"这个仓库在工厂网络里扮演什么角色"（plant=工厂节点 / storage=存储 / dc=配送中心 / store=门店仓），**不改变 location 树结构与交易能力**；工作中心（`resource_group.group_kind='work_center'`）若声明 `location_id`，其派生仓库必须与所服务作业区同仓（MD-29）。见 [SAP 工厂内主数据研究 §8](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-factory-masterdata-2026-11-24.md)。

### 4.2 `location_class`（新建，P0）

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `code` | string(30) | 是 | — | 唯一 |
| `name` | string(60) | 是 | — | — |
| `is_storable` | bool | 是 | true | 可存 |
| `is_pickable` | bool | 是 | false | 可拣 |
| `is_receiving` | bool | 是 | false | 可收货过账 |
| `is_staging` | bool | 是 | false | 发运暂存 |
| `stocking_role` | enum | 是 | storage | storage / line_side / consignment / quarantine；**Storage Location / Subinventory 的过渡表达**（P1 不建 subinventory） |
| `hu_policy` | enum | 是 | optional | optional/required/forbidden；替代 `requires_hu` |
| `allow_negative` | bool | 是 | **false** | 与 `hu_policy=required` 互斥（MD-21） |
| `allow_mixed_item` | bool | 是 | false | 混物料 |
| `allow_mixed_batch` | bool | 是 | false | 混批次 |
| `allow_mixed_status` | bool | 是 | false | 混状态 |
| `prevent_multiple_owners` | bool | 是 | false | 禁止多货主同置 |
| `allow_mixed_org` | bool | 是 | **false** | 允许同库位多库存组织共存；开启要求 `location.org_id` 为空（MD-25） |
| `cycle_count_enabled` | bool | 是 | true | 是否可被盘点模板选中 |
| `max_hu_count` | int | 否 | — | 容器数上限 |
| `max_qty` / `max_qty_uom_id` | number / int | 否 | — | 件数上限 |
| `max_weight` / `weight_uom_id` | number / int | 否 | — | 承重上限 |
| `storage_uom_id` | int | 否 | — | 容量计量单位（托/箱） |
| `volumetric_method` | enum | 是 | fixed_volume | dimensions / fixed_volume |
| `usable_height/width/depth` | number | 否 | — | 仅 dimensions 模式 |
| `usable_volume` | number | 否 | — | 仅 fixed_volume 模式 |
| `pick_sequence` | int | 否 | — | 默认拣货顺序 |
| `status` | enum | 是 | active | active/inactive |

- `stocking_role`（P1）只用于上架/补货/盘点策略筛选与报表口径，**不参与**可存/可拣判定（后者看 `is_storable/is_pickable`），也不改变 `location_type`。`line_side` 对应 SAP PSA / Fusion 线边子库存，`quarantine` 对应质检隔离区；未来若拆出独立 `storage_location` 对象，本字段作为迁移映射依据。
- 唯一键：`code`；索引：`(status)`、`(is_pickable, status)`、`(stocking_role, status)`。
- `org_scope`：`org_id` 可空（空=平台模板，可被任意 org 引用）。
- 动作：`activate` / `deactivate`。
- 删除：被 `locations.location_class_id` 引用时 restrict。

### 4.3 `location_class_container_type`（新建，P1）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `location_class_id` | int | 是 | 引用 class |
| `container_type_id` | int | 是 | 引用 container_type |

- 唯一键：`(location_class_id, container_type_id)`；索引：`(container_type_id)`。
- 语义：为空 = 不限制容器类型（默认开放）。

### 4.4 `location_format` + `location_format_segment`（新建，P1）

`location_format`：`code(30) 唯一, name(60), warehouse_id(int 可空=全局), status`。

`location_format_segment`：`format_id, seq(int), label(30), length(int), separator(1 可空), pad_char(1 默认 '0')`；唯一键 `(format_id, seq)`。

- 作用：校验既有 `code`、辅助生成候选编码；**不存储"当前编码"**（V-14）。
- 动作：`preview_generate`（入参为各段取值或区间，返回候选清单，不落库）。

### 4.5 `container_type`（新建，P1）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` / `name` | string | 是 | code 唯一 |
| `category` | enum | 是 | pallet/carton/bin/container/other（与 `hu_type` 同值域；`handling_unit.hu_type` 实际枚举为 `bin`，非 `tote`） |
| `length/width/height` + `dimension_uom_id` | number / int | 否 | 外廓尺寸 |
| `tare_weight` + `weight_uom_id` | number / int | 否 | 自重 |
| `max_weight` | number | 否 | 承载 |
| `volume` + `volume_uom_id` | number / int | 否 | 容积 |
| `stackable` | bool | 是 | 默认 true |
| `is_reusable` | bool | 是 | 默认 false |
| `status` | enum | 是 | active/inactive |

- `handling_unit` 增 `container_type_id`（可空）；设置时服务校验 `hu_type == container_type.category`（MD-22）。
- 唯一键：`code`；索引：`(category, status)`。

### 4.6 `work_area` + `work_area_locations`（新建，P1）

`work_area`（**行为聚合**，不是结构节点）：

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `code` | string(30) | 是 | — | 仓内唯一 |
| `name` | string(60) | 是 | — | 显示名 |
| `warehouse_id` | int | 是 | — | 引用 `location` 且 `location_type='warehouse'`；**不扩到 site** |
| `area_type` | enum | 是 | — | pick / putaway / replenish / count / quarantine / line_side / vas / staging |
| `priority` | int | 是 | 100 | 策略命中顺序（小者优先） |
| `status` | enum | 是 | active | active/inactive |
| `description` | text | 否 | — | 备注 |

`work_area_locations`：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `work_area_id` | int | 是 | 引用 `work_area` |
| `location_id` | int | 是 | 引用 `location`（bin 或 zone 均可） |

- 唯一键：`work_area` 为 `(warehouse_id, code)`；`work_area_locations` 为 `(work_area_id, location_id)`。
- 索引：`work_area (warehouse_id, area_type, status)`、`work_area_locations (location_id)`。
- 一个 bin 可属多个作业区（拣货区 + 盘点区）；成员库位派生的 warehouse 必须等于 `work_area.warehouse_id`（MD-27）。
- **禁止** `location.work_area_id` 反向列（SOT-12 / MD-28）。
- 删除：`work_area` 被 `work_area_locations` / `warehouse_task` / `task_group` 引用时 restrict；动作 `activate` / `deactivate`。
- **scope 已定（SAP+Fusion 校准）**：`warehouse_id` 保持必填（SAP Activity Area / PSA 均属单一 Warehouse Number）；线边/VAS/暂存统一用 `area_type` 表达，仍属单仓；工厂产能走统一资源模型 `resource_group(group_kind='work_center')`，不把 work_area 扩到 site。见 [SAP 工厂内主数据研究 §8](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-factory-masterdata-2026-11-24.md)。
- `priority` 只用于**同 `area_type` 内**多个作业区的命中顺序；上架/拣货/补货的选路规则唯一权威仍是 `strategy_sequence`（经 `putaway_rule` / `warehouse_order_type` 引用），不得在服务里另写一套排序（V-25）。
- 作业区**不建 `org_id`**：组织归属由所属 warehouse 的 `org_id` 派生（空=共享，SOT-20）。
- `area_type` / `stocking_role` 不决定"能不能放、能不能拣"；资格判定只看 `location_class` 布尔（SOT-19 / MD-31）。

### 4.7 `lock_code` + `inventory_lock`（新建，P1）

`lock_code`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `code` / `name` | string | code 唯一 |
| `scope_level` | enum | org/warehouse/location/hu/item/batch；**仅作允许范围校验**（V-15） |
| `block_planning` / `block_reservation` / `block_pick` / `block_ship` | bool | 分流程锁定（S10） |
| `block_receipt` / `block_count` | bool | 收货/盘点锁定 |
| `status` | enum | active/inactive |

`inventory_lock`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `lock_code_id` | int | 必填 |
| `org_id` | int | 必填 |
| `item_id` / `batch_id` / `location_id` / `hu_id` / `serial_id` | int | 可空；**至少一个非空**（MD-23） |
| `qty` | number | 可空；空=该范围全部 |
| `reason` | string(200) | 必填 |
| `source_doc_type` / `source_doc_id` | string / int | 可空（召回单/质检单） |
| `status` | enum | active/released/expired |
| `locked_at` / `released_at` | datetime | 服务写 |

- 状态机：`active → released`、`active → expired`；终态不可回退。
- 动作：`release`（权限 `inventory_lock:update`）。
- 索引：`(org_id,item_id,status)`、`(batch_id,status)`、`(location_id,status)`、`(hu_id,status)`。
- 禁止改 `stock_status`（SOT-14）。

### 4.8 `items`（改造，P0/P1）

| 字段 | 类型 | 必填 | 默认 | 优先级 |
|---|---|---|---|---|
| `batch_tracked` | bool | 是 | false | **P0** |
| `shelf_life_days` | int | 否 | — | P1 |
| `abc_class` | enum(A/B/C) | 否 | — | P1 |
| `volume` | number | 否 | — | P1 |

- `batch_tracked` 切换为 true 时：若存量存在无批次余额，拒绝（MD-24）。
- `abc_class` 与 FLUX"循环级别"合并，不另建字段。

### 4.9 `handling_unit`（改造，P1）

| 字段 | 类型 | 说明 |
|---|---|---|
| `container_type_id` | int | 可空；与 `hu_type` 一致（MD-22） |

- `root_hu_id` 标注为派生只读；`parent_hu_id` 保持 immutable（合箱走新建外层）。

### 4.10 工厂侧对象（P2 草案，本期不建表）

> 依据：[SAP 工厂内主数据研究 §8](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-factory-masterdata-2026-11-24.md) · [Fusion 工厂内主数据研究 §5](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-factory-masterdata-2026-11-24.md)。
> 本期只落 §4.1（`warehouse_role`）、§4.2（`stocking_role`）、§4.6（`work_area`）与 §4.10.2（`work_area_resource_groups`）；`functional_location` 与 `replenishment_policy` 扩展仅登记字段与约束，**不写 yaml、不建表、不出现在迁移**。

**分界**：`work_area` 管**空间与流动**（哪些 bin 归一个作业动作），工作中心管**产能与成本**（机器/人/线体、工时、成本中心）。两者正交，禁止合并成一张表。

> **C1 裁决（2026-11-24）**：**不再新建 `work_center` 表**。统一资源模型已用 `resource_group.group_kind='work_center'` 表达工作中心，且 `work_order_operation.resource_group_id` 已按此口径实现（见 [work_order_operation.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/work_order_operation.yaml)）。本节只保留字段映射与关系表，避免两套工作中心。

#### 4.10.1 工作中心：并入统一资源模型（不建表）

| 原草案字段 | 落点 | 说明 |
|---|---|---|
| `code` / `name` | `resource_groups.code` / `name` | 编码在组织内唯一 |
| `plant_id` | `resource_groups.location_id` | 指向 `location_type='warehouse'`；是否限 `warehouse_role='plant'` 由业务开关决定 |
| `category`（machine/labor/machine_labor/line） | **不落列** | 由成员资源的 `resource_kind` 组合 + `resource_capability` 表达 |
| `capacity_per_shift` / `capacity_uom_id` | `resource_capacities` | `capacity_category`（labor_hours / machine_hours / tool_count / vehicle_weight / vehicle_volume / facility_capacity）+ `capacity_uom_id` + 有效期 |
| `shift_calendar_id` | `resource_groups.calendar_id` | 与资源、库位共用日历 |
| `cost_center` | `resource_groups.cost_center_id` | 成本归属 |
| `parent_work_center_id` | `resource_groups.parent_group_id` | 单父树，深度 ≤ 10 |
| `status` | `resource_groups.status` | 只影响可选性，不写库存事务 |

- **容量与能力分离**：`resource_capacity` 管数量约束（六类口径），`resource_capability` 管资质（skill + level）；**容量不是能力的一种**（V-29）。
- 库位容量不新增列；需要时用"停在库位的 facility 资源 + `resource_capacity(facility_capacity)`"表达（P3）。

#### 4.10.2 `work_area_resource_groups`（P1 已建）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `work_area_id` | int | 是 | 引用 `work_area` |
| `resource_group_id` | int | 是 | 引用 `resource_group` 且 `group_kind='work_center'` |

- 唯一键 `(work_area_id, resource_group_id)`；索引 `(resource_group_id)`。
- 语义 = SAP PSA 的"服务多个工作中心"：一个线边补给区可服务多个工作中心，一个工作中心也可由多个补给区服务。
- 约束：只挂**叶子**工作中心（MD-32）；工作中心声明了 `location_id` 时须与作业区同仓（MD-29）。

#### 4.10.3 线边补给：扩展 `replenishment_policy`（P2，不新建表）

> **V-20 裁决**：`work_area_supply_policy` 撤销。水位、提前期、触发方式已存在于既有 `replenishment_policy`（`min_qty/max_qty/trigger_type/qty_rule`），再建一表即双写。

线边补给在 `replenishment_policy` 上扩展：

| 新增字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `target_type` | enum | 是 | `location`（默认，现状）/ `work_area` |
| `target_work_area_id` | int | 否 | `target_type=work_area` 时必填，替代 `pick_location_id` |
| `supply_method` | enum | 否 | staged / kanban / direct / pick_and_go（原 supply_type 1–4） |
| `flow_direction` | enum | 是 | issue（仓→线边）/ receipt（线边→成品区）/ both |
| `staging_sequence` | int | 否 | 暂存位顺序（PICK+GO 用） |

- 水位/提前期/触发仍只存 `replenishment_policy` 原有字段；来源只存既有 `from_location_class_id`（**删除 `source_storage_type`**，V-26）。
- 唯一约束：同一目标（`pick_location_id` 或 `target_work_area_id`）+ 同一物料/物料组只能有一条策略；`warehouse_id` 由目标派生，不参与额外判定。
- 线边库存不计 WIP（Infor 口径），投入生产时由发料/倒冲过账。

#### 4.10.4 危险品与存储条件（草案，本期不建表；优先级见 V-36 / V-37）

> 依据：V-36 / V-37（对标 SAP EWM、D365 location profile、Manhattan）。
> 这两项是当前**无法表达**的语义：`mixing_constraint` 只能表达"同值分组"，表达不了"互斥"（如氧化剂 vs 还原剂）；`items.shelf_life_days` 只是天数，没有温湿度分区约束。

**`dangerous_goods`（与 `items` 1:1，P2）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `item_id` | int | 是 | 唯一键；一物料一条 |
| `un_no` | text | 否 | UN 编号 |
| `hazard_class` | text | 是 | 危险类别（如 3 / 8 / 9） |
| `packing_group` | text | 否 | I / II / III |
| `segregation_group` | text | 是 | 隔离组；**同库位/同箱时与不同隔离组互斥** |
| `storage_condition_id` | int | 否 | 引用 `storage_conditions` |

**`storage_conditions`（P2）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` / `name` | text | 是 | 如 AMBIENT / CHILLED / FROZEN |
| `temp_min` / `temp_max` | real | 否 | 摄氏度区间 |
| `humidity_max` | real | 否 | 相对湿度上限 |
| `zone_flag` | text | 否 | 分区标识，供 `location_class` 引用 |

**约束（登记，P2 生效）**

- 互斥语义是**不等即冲突**，与 SOT-25 的"同值分组"不同：同一容器/库位内 `segregation_group` 必须全相同，或按配置矩阵放行。
- 归属：`dangerous_goods` 属**物料域**（与 `items` 1:1）；`storage_conditions` 属**库位域**（`location_class` 引用），物料侧只做引用。
- 不新增第三套"混合"语义：危险品互斥是 SOT-25 的**增强维度**，接线时并入同一守卫，不另建规则引擎。

> P2 迁移注意：两表均**不在** P1 迁移清单内。

> P2 迁移注意：`functional_location` 与 `replenishment_policy` 的上述扩展字段均**不在** P1 迁移清单内；`work_area_resource_groups` 已在 P1 迁移清单（替代原 `work_area_work_centers`）；若未来新增 Storage Location 独立对象，`location_class.stocking_role` 是其迁移映射来源。

---

## 5. 校验分层

| 层 | 承载 | 规则 |
|---|---|---|
| DB | 唯一键、部分唯一、CHECK | 幂等键、`uq_serial_in_hu`、`qty>0` |
| yaml | `constraints`（numeric_range/pattern/conditional_required） | 单字段范围、格式、条件必填 |
| L3 服务 | 跨对象规则 | MD-01～MD-24、I1～I9 |
| 巡检 | 重算比对 | SOT-01/02/03/08/15 的漂移 |

新增规则（续 MD 编号）：

| 编号 | 规则 | 层 |
|---|---|---|
| MD-16 | `allow_negative=false` 库位过账后余额不得为负 | L3 |
| MD-17 | `prevent_multiple_owners=true` 时同置不得有两个非 0 货主 | L3 |
| MD-18 | `cycle_count_enabled=false` 不得被盘点模板选中 | L3 |
| MD-19 | `hu_policy=required` 的入库必须带 `hu_id` | L3 |
| MD-20 | 容积校验按 `volumetric_method` 计算 | L3 |
| MD-21 | `allow_negative=true` 与 `hu_policy=required` 互斥 | yaml `conditional` + L3 |
| MD-26 | `hu_policy=forbidden` 的库位进入 HU 必须自动拆包 | L3 |
| MD-22 | `handling_unit.hu_type` 必须等于 `container_type.category` | L3 |
| MD-23 | `inventory_lock` 至少一个范围字段非空 | L3 守卫（`inventory_lock_requires_scope`；平台无跨字段 CHECK 声明能力） |
| MD-24 | `item.batch_tracked` 置 true 前不得存在无批次余额 | L3 |
| MD-25 | `allow_mixed_org=true` 的库位必须 `org_id` 为空；`allow_mixed_org=false` 时同库位不得出现第二个 org 的库存 | L3 |
| MD-33 | 装箱/收货入箱时，物料账 `org_id` 必须等于容器 `handling_unit.org_id`（一箱一组织；原编号重复的第二个 MD-26） | L3 |
| MD-27 | `work_area_locations.location_id` 沿父链派生的 warehouse 必须等于 `work_area.warehouse_id`，否则拒绝（`WORK_AREA_CROSS_WAREHOUSE`） | L3 |
| MD-28 | 任何表禁止新增 `location.work_area_id` 反向列；成员关系只存 `work_area_locations` | DDL review + lint |
| MD-29 | 工作中心（`resource_group.group_kind='work_center'`）若声明 `location_id`，其派生仓库必须等于所服务作业区的 `warehouse_id`；父子工作中心亦须同仓（P1 生效） | L3（守卫 `work_area_resource_group_same_warehouse`） |
| MD-30 | `location.warehouse_role` 仅 `location_type='warehouse'` 可填，其他类型必须为空；`stocking_role` 不参与可存/可拣判定 | yaml `conditional` + L3 |
| MD-31 | 可存/可拣/可收/可发只由 `location_class` 布尔决定；`stocking_role` / `area_type` 只能作筛选条件，不得作为过账放行依据 | L3 |
| MD-32 | `work_area_resource_groups` 只能引用 `group_kind='work_center'` 且无子节点的资源组；父节点产能读时汇总，不落列（P1 生效） | L3（守卫 `work_area_resource_group_is_leaf_work_center`） |
| MD-34 | 混装双作用域：库位级只看 `location_class.allow_mixed_*` / `prevent_multiple_owners`，容器级只看 `pack_specs.mixing_constraint`；维度名必须属于 `MIXING_DIMENSIONS`（SOT-25，唯一真源），规则层（`asset_rule_codes`）只可加严重度，不得复制维度定义；维度值缺失按"不可比较"处理 | L3 + 对齐守卫 |
| MD-35 | 库位容量：上架/建箱前按 `location_class.max_hu_count/max_qty/max_weight` 校验，占用取 SOT-27 派生值；`location` 不得另存容量列（**P1.5 W8 接线**，参数默认 `off`） | L3（P1.5） |
| MD-36 | 容器嵌套：`parent_hu_id` 不得形成环、不得跨 `org_id`、深度不超过参数 `hu_max_nesting_depth`；`root_hu_id` 由服务重算，禁止手填（SOT-24） | L3（守卫 `hu_nesting_cycle_free` / `hu_nesting_same_org`） |

---

## 6. 验收（AC-01～AC-16、AC-21～AC-25）

| # | 用例 | 通过标准 |
|---|---|---|
| AC-01 | 余额重算 | 任意时点 `Σ in - Σ out == qty_on_hand`（六维），零差异 |
| AC-02 | 预留重算 | `qty_reserved == Σ(active 预留未核销)`，零差异 |
| AC-03 | 搬箱绑定 | 只改 `hu.location_id` 不写数量移动 → 拒绝（`HU_MOVE_WITHOUT_TX`） |
| AC-04 | 拆箱再装箱 | 拆箱删除内容行后，同一序列号可装入新容器，无唯一冲突 |
| AC-05 | 批次数量只读 | 直接更新 `batches.qty` → 拒绝；重算值与余额一致 |
| AC-06 | 负库存 | `allow_negative=false` 时超发拒绝 |
| AC-07 | 多货主混放 | 配置禁止后，第二货主入库拒绝 |
| AC-08 | 循环盘点范围 | 关闭库位不出现在模板生成结果 |
| AC-09 | 容器类型 | 不在允许组内的容器入库拒绝 |
| AC-10 | 编码与校验位 | 改 `location.code` 后 `check_digit` 自动重算；RF 回扫错误拒绝 |
| AC-11 | 多组织同库位 | `allow_mixed_org=true` 的共享库位可同时存在两个 org 的余额；`false` 时第二个 org 入库被拒；同一 HU 混 org 被拒（MD-33） |
| AC-12 | 作业区跨仓成员 | 把其他仓的 bin 加入 `work_area_locations` → 拒绝（`WORK_AREA_CROSS_WAREHOUSE`） |
| AC-13 | 作业区多归属 | 同一 bin 同时加入拣货区与盘点区，两类任务均能命中，无唯一键冲突 |
| AC-14 | 仓库角色与过渡字段 | 非 warehouse 行填 `warehouse_role` → 拒绝；`stocking_role=line_side` 的 bin 可正常收货/上架，可存可拣仍由布尔字段决定 |
| AC-15 | 线边补给单一事实 | 线边水位/提前期只存在于 `replenishment_policy`；不存在并行的 supply_policy 表或第二份水位字段 |
| AC-16 | 资格判定单源 | 把 `stocking_role` 改为 line_side、或把 bin 圈入暂存作业区，不改变其 `is_storable/is_pickable` 判定结果 |
| AC-21 | 容器类型单源（SOT-21） | 手改 `hu_type` 与 `container_type_id` 不一致 → 拒绝（MD-22）；同时填 `packaging_item_id` 与 `container_type_id` → 拒绝 |
| AC-22 | 换算单源（SOT-23） | 只改 `uom_conversions.factor` 即改变作业层换算结果；改 `pack_spec_line.qty_per_parent` 不影响账务数量 |
| AC-23 | 容器嵌套（SOT-24） | 构造环（A→B→A）或跨 org 嵌套 → 拒绝；`root_hu_id` 手改被服务重算覆盖 |
| AC-24 | 混装双作用域（SOT-25） | 库位级 `allow_mixed_batch=false` 与容器级 `mixing_constraint=["batch_id"]` 独立生效；在 `mixing_constraint` 中写入词表外维度名 → 启动校验失败 |
| AC-25 | 容量声明未生效不影响现状（SOT-26/27、MD-35） | W8 参数为 `off` 时，超 `max_hu_count` 上架**不拦截、零查询**（保持零行为突变）；切 `warn` 写轨迹放行；切 `block` 才拦截 |

---

## 7. 迁移 / 种子 / 回滚

| # | 内容 | 说明 |
|---|---|---|
| M1 | `location_classes` + `locations.location_class_id/pick_sequence/check_digit` | 空值兼容 |
| M2 | `items.batch_tracked` | 默认 false |
| M3 | 种子：6 个库位分类 | RECEIVING/PICK/RESERVE/STAGING/QUARANTINE/RETURNS |
| M4 | `work_areas` / `work_area_locations` | `warehouse_id` 必填；`area_type` 八值 |
| M5 | `lock_codes` / `inventory_locks` | 种子：QUALITY/RECALL/CUSTOMER_HOLD |
| M6 | `container_types` / `location_class_container_type` + `handling_units.container_type_id` | — |
| M7 | `location_formats` / `location_format_segments` | — |
| M8 | `items.shelf_life_days/abc_class/volume` | — |
| M9 | org 口径迁移 | 按余额回填：同一 location 存在多 org 余额 → `allow_mixed_org=true`；仅单 org 且 `locations.org_id` 非空 → false。随后把 receipt/transfer/issue 三处"库位 org == 单据 org"改为"按 class 混放策略校验" |
| M10 | `locations.warehouse_role` + `location_classes.stocking_role` | 均空/默认 storage 兼容；`warehouse_role` 仅回填既有 warehouse 行，其余为 NULL |

> P2 对象（`work_center` / `work_area_work_centers`）与 `replenishment_policy` 的 P2 扩展字段**不进本清单**。

**回滚**：均为新增列/新增表，回滚只做"停用对象 + 保留列"；不删列、不删表（避免历史值断裂）。

---

## 8. 必须拍板的三件事

| # | 决策 | 建议 | 不定的后果 |
|---|---|---|---|
| D1 | `batches.qty` 是否立即停写 | **立即停写**，改为只读投影 | 双数量源长期漂移 |
| D2 | `location.org_id` 的定位 | **不是库存归属**：收敛为可见范围；混组织由 `location_class.allow_mixed_org` 控制，默认禁止 | 两套归属互相打架，多组织同库位无法表达 |
| D3 | `pick_sequence` 覆盖优先级 | **location 非空优先** | 报表排序不一致 |

> **2026-11-24 已定（SAP + Fusion 校准，不再列为待拍板）**：`work_area.warehouse_id` 保持必填、不做 site/warehouse 双级；线边/VAS/暂存用 `area_type`，不新建 site 级作业区；产能与成本另建 `work_center`（P2）；Storage Location 由 `location_class.stocking_role` 过渡，P1 不建 subinventory。详见 [SAP 研究 §8](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-factory-masterdata-2026-11-24.md) 与本文 §4.10。
>
> **二次审视（V-19～V-28）已并入**：plant 即 warehouse（同 plant ⇔ `work_center.plant_id = work_area.warehouse_id`）；`work_area_supply_policy` 撤销并合并进 `replenishment_policy`；资格判定唯一权威为 `location_class` 布尔。未新增待拍板事项。

---

## 9. 实施计划（Stage A / B / C）

> 状态：**Stage A、B、C 均已落地（2026-11-24）**。
> 落地方式统一为「YAML 声明 + `sync_schema` 同步」，不新增手写 migration（见 §0.2 / M1～M10）。

### 9.0 通用命令与闸门

```powershell
# 在 d:\filework\excel-to-diagram 下执行
python -m meta.tools.sync_schema --generate                    # 重算 DDL 快照
python -m meta.tools.sync_schema --check --against snapshot    # 闸门：必须「合计: 0」
python d:\filework\test.py --file meta/tests/<target>.py       # 测试唯一入口（L1）
```

- **声明变更必须过 `--check --against snapshot` 归零**，否则视为未落地。
- 写库（`--apply` / `--execute`）前先跑 `--diff` 看清单，且**不在共享 dev 库盲执行**；Stage C 落地前按 M1～M10 逐条确认空值兼容与回填口径。
- 本次已修前置缺陷：`meta/core/schema_generator.py::parse_column_definition` 的 `_NON_COLUMN_PREFIXES` 由无边界 `startswith` 改为词边界判定，避免 `check_digit` 这类以 `CHECK`/`UNIQUE` 开头的**列名**被误判为表级约束而丢列（否则 `--check` 恒报 `locations.check_digit` 缺失）。

### 9.1 Stage A（P0，已完成）

| 交付 | 文件 | 验收 |
|---|---|---|
| `location_class` 新建 | `meta/schemas/location_class.yaml` | `--check` 0 漂移；表 `location_classes` 生成，含唯一索引 `idx_location_class_code` + `(status)` / `(is_pickable,status)` / `(stocking_role,status)` |
| `location` 扩展 | `meta/schemas/location.yaml` | 新增 `location_class_id` / `pick_sequence` / `check_digit` / `warehouse_role` + 2 守卫 + 2 索引 + 关系 |
| `items.batch_tracked` | `meta/schemas/items.yaml` | 布尔、默认 false、可空 |
| 守卫实现 | `meta/core/guard_registry.py` | `location_class_requires_bin` / `warehouse_role_requires_warehouse` / `location_class_policy_invariants`（MD-21 / MD-30） |
| 测试 | `meta/tests/test_masterdata_location_class.py` | **6/6 通过** |

### 9.2 Stage B（P1，已完成）

| 交付 | 文件 | 验收 |
|---|---|---|
| `work_area` 新建 | `meta/schemas/work_area.yaml` | `warehouse_id` 必填、`area_type` 八值、`priority` 默认 100、**不建 `org_id`**；`uq_work_area_code(warehouse_id, code)`、`idx_work_area_type(warehouse_id, area_type, status)` |
| `work_area_locations` 新建 | `meta/schemas/work_area_locations.yaml` | `uq_work_area_location(work_area_id, location_id)`、`idx_work_area_location_location(location_id)`、`skip_auto_menu` |
| 守卫实现 | `meta/core/guard_registry.py` | `work_area_warehouse_is_warehouse`（warehouse_id 必须是 `location_type='warehouse'`）、`work_area_member_same_warehouse`（沿 `parent_id` 上溯取派生仓库，MD-27） |
| 测试 | `meta/tests/test_masterdata_work_area.py` | **7/7 通过**（含禁反向列 MD-28 断言、跨仓/不存在/局部更新分支） |

- 成员守卫采用 **fail-open**：`locations` / `work_areas` 表缺失（精简夹具）时放行；仅当链路可判定且不一致才拒绝。
- 删除保护只登记现有引用（`work_area_locations.work_area_id`）；`warehouse_task` / `task_group` 的 restrict 待工作执行域建表后追加。

### 9.3 Stage C（P1，已完成）

| # | 交付 | 主文件 | 关键约束 |
|---|---|---|---|
| C1 | `container_type` 新建 | `meta/schemas/container_type.yaml` | `category` 与 `handling_unit.hu_type` 同枚举；唯一 `code`；索引 `(category, status)` |
| C2 | `handling_unit.container_type_id` | `meta/schemas/handling_unit.yaml` | 可空；守卫校验 `hu_type == container_type.category`（MD-22） |
| C3 | `location_class_container_type` 新建 | `meta/schemas/location_class_container_type.yaml` | 组合唯一；restrict 两端 |
| C4 | `location_format` + `location_format_segment` 新建 | 两个 yaml | 段类型枚举 / 顺序唯一；编码生成规则只读 |
| C5 | `items` P1 字段 | `meta/schemas/items.yaml` | `shelf_life_days` / `abc_class`(A/B/C) / `volume` |
| C6 | `lock_code` + `inventory_lock` 新建 | 两个 yaml | `inventory_lock` 至少一个范围非空（MD-23）；状态机 `active→released/expired` |
| C7 | 守卫补充 | `meta/core/guard_registry.py` | MD-24（`batch_tracked` 开启前库存须全部带批次）/ MD-25（`allow_mixed_org=true` 要求库位 `org_id` 为空） |
| C8 | 测试 | `meta/tests/test_masterdata_stage_c.py` | 声明 + 守卫双段，逐条对应 AC |

**落地取证（2026-11-24）**
- 新增表 6 张：`container_types` / `location_class_container_types` / `location_formats` / `location_format_segments` / `lock_codes` / `inventory_locks`；新列：`handling_units.container_type_id`、`items.shelf_life_days|abc_class|volume`。
- 新增守卫 5 个：`warehouse_reference_is_warehouse`（通用，`warehouse_field` 可配）、`container_type_matches_hu_type`、`inventory_lock_requires_scope`、`items_batch_tracked_requires_batches`、`mixed_org_class_requires_null_location_org`。
- `python tools/gen_tenant_tables.py` 已重新生成租户分类，`test_tenant_classification.py` **10/10 通过**。
- `--check --against snapshot` 合计 0 漂移；`test_masterdata_stage_c.py` **14/14 通过**。Stage A/B/C 三份测试合计 27 条全绿。

**Stage C 出口条件**：`--check --against snapshot` 0 漂移；Stage A/B/C 三个测试文件全绿；M1～M10 逐条标注「已落地 / 延后」，延后项必须写明原因与承接阶段。

### 9.4 二次核查结论（2026-11-24）

**本轮补漏（已落地并回归）**

| 补漏项 | 规格依据 | 落点 |
|---|---|---|
| `items.batch_tracked` 由可空改为**必填**（默认 false） | §4.8 字段表「必填=是」 | `meta/schemas/items.yaml` |
| `location.object_level`、`handling_unit.root_hu_id` 补 `derived + readonly`（服务派生，禁手编） | §4.1 / §4.9 | 两个 YAML 的 `semantics` |
| 6 个主数据对象补 UI **三态**（`list` / `form` / `detail`） | meta-ui-view-config.md | location_class / work_area / container_type / location_format / lock_code / inventory_lock |
| 4 个从属对象补 `list` / `form` / `detail`（否则父详情内的子列表与抽屉无法渲染） | meta-ui-view-config.md | work_area_locations / location_class_container_type / location_format_segment / inventory_lock |
| 主数据对象补 `category_config` 权限码（`<bo>:create|update|delete`） | 同规则「权限码双段式」 | 6 个对象 |
| 索引名 `idx_location_class` → `idx_locations_class` 对齐规格 | §4.1 | `location.yaml` |
| 规格自身修正：`container_type.category` 枚举 `tote` → `bin`（与 `hu_type` 实际值域一致） | §4.5 / §4.9 | 本文 §4.5 |
| 规格自身修正：重复编号的第二个 MD-26 改为 **MD-33**，并同步 AC-11 | §6 / §7 | 本文 §6、§7 |
| 规格自身修正：MD-23「yaml + DB CHECK」改为「L3 守卫」（平台无跨字段 CHECK 声明能力） | §6 | 本文 §6 |

**明确延后（属运行时/服务层，YAML 层不能承载，已登记承接方）**

| 项 | 规格依据 | 承接 |
|---|---|---|
| `check_digit` 变更后自动重算 + RF 回扫校验 | AC-10 | 库位服务 CRUD hook |
| `location_generate_code` / `location_format.preview_generate` 动作（仅预览不落库） | §4.1 / §4.4 | 后端自定义 action（当前不声明无实现的 endpoint） |
| AC-09 不在允许组内的容器入库拒绝 | §4.3 | 收货 / 上架服务 |
| AC-11(b) `allow_mixed_org=false` 时第二个 org 入库拒绝（MD-25 后半句） | §4.2 | 库存事务校验 |
| MD-33 同一 HU 混 org 拒绝 | §4.9 | 装箱 / 收货服务 |
| 原 MD-26 `hu_policy=forbidden` 库位进入 HU 自动拆包 | §4.2 | 收货 / 装箱服务 |
| MD-28 全表 lint（当前仅有测试断言 `location` 无反向列） | §6 | CI lint 脚本 |
| `warehouse_task` / `task_group` 的 restrict 追加（表尚未建） | §4.6 | 工作执行域建表后 |
| `inventory_lock.serial_id` 外键（序列号域未建表） | §4.7 | 序列号域建表后 |

**未做的动作**：未执行 `--apply/--execute` 写开发库；`.schema_version.json` 基线保持原样，待批准后统一同步。


