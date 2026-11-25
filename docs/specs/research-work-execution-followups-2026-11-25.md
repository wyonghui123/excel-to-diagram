# 作业层剩余 3 个产品确认点研究（V-3 / 包装装箱 / 分配策略）

> 目的：对 [作业层任务册 §14.10](file:///d:/filework/excel-to-diagram/docs/specs/tasks-wms-work-execution-2026-11-25.md) 列出的 3 个「启用前产品确认点」做头部产品对照，给出**可裁决的结论**与最小对象改动；不新架构、不改已落地对象。
> 方法：复用第一轮研究（[执行模型校准](file:///d:/filework/excel-to-diagram/docs/specs/research-work-execution-leaders-2026-11-23.md)、[二次研究](file:///d:/filework/excel-to-diagram/docs/specs/research-work-execution-secondpass-2026-11-25.md)、[SAP EWM](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-ewm-2026-11-23.md)、[Oracle WM](file:///d:/filework/excel-to-diagram/docs/specs/research-wm-oracle-2026-11-23.md)），本轮只对 3 个点的公开产品文档做核对。
> 对标：Microsoft Dynamics 365 SCM、SAP S/4HANA EWM + PP-PI、Oracle WMS（EBS R12 / WMS Cloud）、Manhattan Active WM。
> 结论先行：**3 点全部可结案**——V-3 补字段与前置条件、包装补 2 张主数据表（归主数据册）、分配维持「不建策略表 + 3 条内建策略」；三点都**不需要在 P1 改代码**。

---

## 0. 一句话结论

| 点 | 结论 |
|---|---|
| V-3 倒冲时点 | **倒冲不是「无预留直接扣」**：D365 与 SAP 都要求物料先拣到/移到生产输入位（D365 生产输入库位、SAP PSA），倒冲只是「何时把已移动量转成消耗」的时点选择。我们 P2 加 `flushing_principle` 四值，`available_at_location` 的前置是**已确认的、目标是 `stocking_role='line_side'` 库位的移动任务**。 |
| 包装主数据与装箱 | 容器与嵌套**已具备**（`container_types` + `handling_units.parent_hu_id` + `handling_unit_items`）；缺的是**每物料的包装层级与数量**（`pack_spec`）。`pack_spec` 归**主数据册**，P2 建；自动选箱/3D 装箱归 P3，B5 只做「按 spec 建议 + 人工确认」。 |
| 自动分配 / 拣选策略 | 头部产品的策略都落在**主数据**（存储类型 / 产品 / 库位指令 / 规则引擎），且「分组 → 分配 → 任务」三层分离。维持 TS-5：不建策略表；P1.5 的 B1 只内建 `fifo / fefo / lifo` + 两个修饰符，规则引擎归 P2 主数据。 |

---

## 1. 结论总表

| 点 | 头部产品一致做法 | 我们的裁决 | 新增/改动对象 | 期次 |
|---|---|---|---|---|
| V-3 倒冲时点 | 四/多时点由**主数据层级**决定（产品 → BOM/配方行 → 工序）；消耗前必须有「拣到线边」的动作 | P1 维持 `supply_type` 推导；P2 加 `flushing_principle`（manual/start/finish/available_at_location），只对 `pull` 生效；`available_at_location` 必须绑定已确认的线边移动 | `work_definition_item_requirement.flushing_principle`（P2，主数据册）；本册只登记口径 | P2 |
| 包装装箱 | 容器类型（容量+外形）→ 容器组（序列+利用率）→ 装箱模板（过滤+策略+混装规则）；EWM 另有包装规格（层级×数量） | 容器/嵌套复用现状；新增 `pack_spec` + `pack_spec_line`（层级×数量）；包装物料复用 `items`；自动 cartonization/3D/SSCC 不做 | `pack_spec`、`pack_spec_line`（主数据册）；`container_types` 补 `outer_*`（P2 可选） | P2 |
| 分配策略 | 策略是存储类型/产品/库位指令上的配置；排序键来自批次（SLED/入库时间）与库位（pick_sequence）；拣选方式（batch/zone/cluster）是执行分组 | 维持不建策略表；B1 内建 `fifo / fefo / lifo` + `prefer_full_hu / clear_location`；批量/分区用 `task_group(pick_batch)` + `wave` 表达；规则引擎/slotting/路径优化不做 | 无（复用 `wave.strategy_sequence_id`、`task_group`、`location_class.pick_sequence`） | P1.5 |

---

## 2. 逐项研究

### 2.1 V-3：倒冲时点（`available_at_location`）

**产品做法**

| 产品 | 机制 | 关键语义 |
|---|---|---|
| D365 | 四种 **flushing principle**：`Manual` / `Start` / `Finish` / `Available at location`；默认值层级 = 已发布产品（默认 `Start`）→ BOM/配方行覆盖 → 与 MES 联用时可按工序开始/完成触发 | `Available at location` = 物料**被登记为已拣给生产**时自动消耗：领料工作完成，或物料已到生产输入库位且需求行已释放给仓库；领料清单由批处理过账。该原则**仅适用于启用 WMS 的产品** |
| SAP EWM | 订单释放 → 组件**预留** → staging 到 **PSA**（线边生产供应区）→ 消耗（显式发货或**倒冲/backflush**）。staging 方式三选：pick parts（按单精确拣）/ release order parts（多单合并领料）/ crate parts（线边低于最小量自动补） | 预留、移库、消耗是三段；倒冲发生在「确认」时，但**前置是组件已 staged 到 PSA**；批次在 staging 或消耗时必须确定 |
| 行业通则 | 「倒冲」= 消耗时点的自动化，不是「跳过拣货」 | 没有任何产品允许「物料还在存储位、无任务、直接扣账」的生产消耗 |

**共同点 / 差异**

- 共同点：① 消耗前必须先把物料移动到线边/生产输入位；② 都需要预留或至少需求行作为依据；③ 时点差异由主数据层级配置，不由事务码硬编码。
- 差异：D365 把「到线边」本身作为一个时点（`Available at location`），SAP 把它拆成「staging 移动」+「倒冲确认」两次动作；D365 允许按工序粒度覆盖，SAP 用 staging 方式（pick/release/crate）表达供应模式。

**我们的裁决**

1. **P1 不改**：继续按 `supply_type` 推导（`pull` → 报工自动 `ISSUE_TO_WO`；`push` → 生成领料任务，见 TS-6）。
2. **P2 加字段**：`work_definition_item_requirement.flushing_principle`，四值 `manual / start / finish / available_at_location`，默认值来源 = 物料 → 需求行覆盖（照 D365 层级，不做到工序级）；仅对 `supply_type='pull'` 生效，`push` 恒为 `manual`。
3. **`available_at_location` 的前置条件（关键裁决）**：
   - 必须存在一条**已确认**的移动任务，源位为存储位、目标位所属 `location_class.stocking_role='line_side'`（或 `is_staging=true`）；
   - 消耗事务的 `source_event_key` 指向该任务（沿用 A8 幂等键），**不允许**无任务、无预留直接扣；
   - 冲减数量 = 该任务实际移动量（不是 BOM 计划量）；差异走 `task_exception(qty_mismatch)`，不静默按计划量补；
   - 批次/序列号在移动确认时确定，倒冲不得改写；冲销只走反向事务（A8 已支持）。
4. **明确不做**：D365 的「工序级 flushing 覆盖」（我们 operation 已在任务层，P2 若需要再加）；SAP 的 crate parts / 看板自动补料（P3）；`available_at_location` 对非 WMS 物料的降级路径（我们统一要求任务，不设旁路）。

**依据强度**：D365 四种原则与 `Available at location` 语义 = 高（Learn 原文）；SAP PSA/backflush 三段 = 高（产品文档与实施指南一致）；「不允许无任务直接扣」= 两家共同约束，高。

---

### 2.2 包装主数据与装箱（`pack_spec` / cartonization）

**产品做法**

| 产品 | 主数据 | 算法/执行 |
|---|---|---|
| SAP EWM | **包装规格（Packaging Specification）**：元素类型 + 层级类型 + 层级集；按「层级 × 数量」描述，如 6 pcs → 1 carton，6 cartons → 1 pallet；用条件技术（产品/条件记录）确定规格；配套**包装物料类型**（Packaging Material Type） | 收货/入库时按规格**自动生成 HU**；包装物料本身是物料主数据的一类 |
| D365 | **容器类型**：两套尺寸——Maximums（容积/内长宽高，供装箱算法用）+ Container dimensions（外长宽高/外形体积，供嵌套与装车用）、皮重、最大净重、属性；**容器组**：容器类型序列 + 利用率%；**装箱模板**：过滤查询 + 容器组 + 装箱策略 + 混装规则 | 三种装箱策略：`Pack into all open containers` / `Pack into current container only` / `Optimized 3D packing`（六向旋转）；打包站可把「工作容器」转换为「打包站容器」（container closing profile），再做称重/贴标 |
| Manhattan / Blue Yonder | 箱型/托盘主数据 | Cartonization 按体积、重量、dim weight 选箱；Load Builder 做托盘/车厢 3D 装载与稳定性约束 |

**我们的现状（已核实 schema）**

| 已有 | 内容 |
|---|---|
| `container_types` | `category`、长/宽/高、`tare_weight`、`max_weight`、`volume`、`stackable`、`is_reusable`、状态 |
| `handling_units` | `container_type_id`、`packaging_item_id`（容器物料）、`parent_hu_id`、`root_hu_id`、毛/皮/净重、体积、`sealed_at / shipped_at / voided_at`、`cycle_no` |
| `handling_unit_items` | `content_type`、`item_id / batch_id / serial_id / child_hu_id`、`qty / uom_id`；唯一约束覆盖「一序列号只在一个 HU」 |
| `location_classes` | `is_staging`、`is_pickable`、`max_hu_count`、`max_qty`、`max_weight`、`usable_volume`、`lcct` 容器限制 |
| 缺失 | 每物料的**包装层级与数量**（几件一箱、几箱一托）、默认容器、包装物料标识；自动选箱 |

**共同点 / 差异**

- 共同点：① 容器是**主数据**，有容量与外形两套尺寸；② 包装层级是「物料 × 层级 × 数量」的树；③ 装箱是**执行动作**（生成/填充 HU），不是库存事务；④ 自动选箱是可选算法，手动装箱永远保留。
- 差异：SAP 的包装规格把「层级数量」做成独立主数据并用条件技术确定；D365 把它拆成容器组 + 装箱模板 + 过滤查询；我们的 `container_type` 更接近 D365，缺 SAP 那层「每物料几件一箱」。

**我们的裁决**

1. **新增 2 张主数据表（归主数据册 P2，不进作业册）**：
   - `pack_spec`：`item_id`、`uom_id`、`is_default`、`valid_from / valid_to`、`status`；唯一 `(item_id, valid_from)`。
   - `pack_spec_line`：`pack_spec_id`、`level_no`、`qty`（本层装多少个下层单位）、`uom_id`、`container_type_id`（可空）、`packaging_item_id`（可空）、`is_leaf`；唯一 `(pack_spec_id, level_no)`。
   - 语义示例：`level_no=1, qty=6, container_type=箱`；`level_no=2, qty=6, container_type=托盘`（即 6 件/箱、6 箱/托）。
2. **包装物料复用 `items`**：`handling_unit.packaging_item_id` 已存在；**不新增 `item_type='packaging'`**（该枚举 `freeze_on_issue`，且容器物理规格已由 `container_types` 表达）。若后续需要成本/消耗区分，加布尔 `is_packaging_material`，不改枚举。
3. **容器类型只补一列组（P2 可选）**：`outer_length / outer_width / outer_height`（外形尺寸），现有 `length/width/height/volume` 明确为**内部可用容量**（对齐 D365 的 Maximums）。仅在 B5 或装车需要嵌套计算时补，B5 可先不补。
4. **B5 的范围收敛**：`wms_pack` 任务 = 按 `pack_spec` 建议容器 + 人工确认 → 写 `hu_transaction(pack/unpack)` + `handling_unit_item`；**同库位装箱不写数量事务**，跨库位先移后装（沿用 §12.1）。打包站 = 目标位属性（`is_staging` / 库位分类），不新建「打包站」对象。
5. **明确不做**：自动 cartonization（按体积/重量选箱）、`Optimized 3D packing`、container build template 的过滤查询与混装规则引擎、SSCC/标签/称重 —— 全部 P3 预留；B5 不做重算或自动拆并。

**依据强度**：SAP 包装规格层级结构 = 高（实施指南 + 配置步骤）；D365 容器类型/组/模板/策略 = 高（Learn 原文）；「装箱不写数量事务」= 与本册 §12.1 一致，内部一致性高。

---

### 2.3 自动分配 / 拣选策略（FIFO/FEFO 之外）

**产品做法**

| 产品 | 策略对象与层级 | 策略值 / 排序键 | 拣选方式 |
|---|---|---|---|
| SAP EWM | 策略定义在**存储类型**（SPRO），**产品级**可覆盖（Warehouse Product Master），批次提供排序键；上层由**存储类型搜索序列**（控制指示符 + 过程类型）决定搜哪些存储类型 | FIFO（最早入库）、LIFO、FEFO（最早到期，需 SLED，缺值降级 FIFO）、固定位、**大数量优先**（整托优先）、**剩余保质期**（满足客户最低剩余期） | 波次 → warehouse order → WT；按存储类型/区组织 |
| D365 | **位置指令**：工作订单类型 + 工作类型（Pick/Put）+ 序列 + 查询 + 行（起止数量、单位、允许拆分、整单元取整、定位包装数量）+ 动作（策略）；分配在波次/订单释放做预留，工作创建时解析库位 | 策略含 `FEFO batch reservation`、`FEFO + Round up to a full LP`、`Consolidate`、`Location aging`、`Empty location with no incoming work`、固定位、按库位/区排序等；尺寸与容量由容器类型约束 | 波次模板 + 工作模板；批量/集群由工作创建方式表达 |
| Oracle WMS | **规则引擎**：pick/putaway 规则按对象（批次/库位/单据/库存）排序与过滤；波次模板选分配方法 | 种子规则：`Rotate stock`（有效期物料 FEFO、其余 FIFO）、`Absolute LIFO`；分配方法 FIFO/LIFO/FEFO；可自定义条件（客户、质量状态） | 波次/拣货批（pick wave）；任务按规则生成 |
| Manhattan | 分配引擎 + slotting（库位优化）独立于波次 | 规则驱动（批次/日期/库位属性/优先级）；支持整箱/拆零、合并 | batch / individual / wave / waveless 同时可用（Order Streaming） |

**共同点 / 差异**

- 共同点：① **三层分离**——分组/释放（wave/order）→ 分配（选批次与库位，产出预留）→ 任务生成与排序（WT/task，pick path）；② 策略是**主数据配置**，不是波次行或任务表字段；③ 排序键来自批次（入库时间/到期日/剩余保质期）与库位（`pick_sequence`、容量、混装规则）；④ 不足量时短拣/拆分，不静默跨策略。
- 差异：SAP 以「存储类型 + 搜索序列」为中心；D365 以「位置指令 + 查询/行」为中心；Oracle 用通用规则引擎；Manhattan 把 slotting 独立成优化服务。**没有一家把策略表挂到波次行上。**

**我们的裁决**

1. **维持 TS-5**：本册不建 `strategy_sequence` / `putaway_rule` / `replenishment_policy`；`wave.strategy_sequence_id` 只做弱引用；策略对象归主数据册。
2. **P1.5 的 B1 只做确定性内建策略**（不建规则引擎）：
   - 策略值：`fifo`（按批次入库时间→库存创建时间）、`fefo`（按 `batches.expiry_date`，为空降级 `fifo`）、`lifo`；
   - 修饰符：`prefer_full_hu`（整箱/整托优先，等价 SAP「大数量优先」）、`clear_location`（清空库位优先，等价 D365/EWM 的清空策略）；
   - 选择来源：`task_kind_profile` 默认 + `wave.strategy_sequence_id` 覆盖（为空 = 默认），**不落到 `wave_line`**；
   - 候选集过滤：`location_class.is_pickable` + 库存状态可用 + 预留可满足 + 混装规则（`allow_mixed_*`）；不足走 AC-04 短拣三分支。
3. **拣选方式不新增对象**：批量/分区/集群 = 执行分组，用 `task_group.group_type='pick_batch'`（已存在）+ `wave` 表达；`wave` 不做「分配量」字段（维持 W-07）。
4. **自动分配是可选动作**：B1 提供 `auto_allocate`（波次释放时执行，写 `inventory_reservation`，不写 `wave_line`）；默认仍可手动选单，两者共用同一分配函数。
5. **明确不做（P1.5–P2）**：可配置规则引擎（条件表/序列行）、slotting/库位优化、路径优化（TSP）、按客户/质量状态的自定义分配、3D 装箱与装车 —— 归主数据册或 P3 优化域。

**依据强度**：SAP 策略清单与层级 = 高（配置文档一致）；D365 位置指令结构与策略 = 高（Learn 原文）；Oracle 种子规则 = 中（R12 实施指南原文，产品仍在用）；Manhattan = 中（厂商文档，用于确认「分配与 slotting 分离」）。

---

## 3. 对任务册 / 规格的最小改动

| 位置 | 改动 |
|---|---|
| §11 V-3 行 | 由「P2 再定」改为「已结案：倒冲前置是线边移动任务；P2 加 `flushing_principle` 四值，`available_at_location` 绑定已确认的 `stocking_role='line_side'` 移动」+ 链接本研究 |
| §14.10 结论 4 | 3 点全部标记「已结案」，链接本研究；不再列为「需产品确认」 |
| §14.10 表 B5 | `pack_spec` 改为「归主数据册 P2；作业册只做 `wms_pack` 执行」；自动 cartonization 标 P3 |
| §14.10 表 B1 | 明确「内建 fifo/fefo/lifo + prefer_full_hu/clear_location；规则引擎不做」 |
| §14.10 表 D1/D2 | `flushing_principle` 标 P2；前置条件引用本研究 §2.1 |
| §14.9 | 新增一条缺口：`location_class.stocking_role='line_side'` 的种子/校验（P2 倒冲前置） |
| G5（`pack_spec`） | 口径不变（P2），补一句「对象归主数据册，包装物料复用 `items`」 |

不新增迁移、不改已落地对象；三点均不阻塞 P1 / P1.5。

---

## 4. 分期与验收建议

| 期 | 动作 | 验收 |
|---|---|---|
| P1 | 无改动 | 现 AC 全绿 |
| P1.5（B1） | 内建 3 策略 + 2 修饰符；`auto_allocate` 写预留；不足走短拣 | 同批次不同到期日 → FEFO 顺序可断言；`prefer_full_hu` 优先整托；`wave_line` 无分配量；S4 超量拒绝 |
| P2（D2） | `flushing_principle` 四值 + 层级默认；`available_at_location` 绑定线边任务 | 未确认线边任务时拒绝倒冲（明确错误码）；倒冲量=移动量；差异开 `qty_mismatch`；冲销走反向事务 |
| P2（B5） | `pack_spec`/`pack_spec_line`（主数据册）+ `wms_pack` 按建议装箱 | 6 pcs→1 箱、6 箱→1 托的层级可建；装箱只写 HU 事件；跨库位先移后装；同库位余额不变 |
| P3 | cartonization / 3D / SSCC / 规则引擎 / slotting | 单独立项，不在本册 |

---

## 5. 仍待验证（不阻塞）

| # | 问题 | 何时确认 | 影响 |
|---|---|---|---|
| 1 | D365 `Available at location` 与「生产输入库位预留」的硬约束细节（预留不足时是否阻止释放） | P2 D2 编码前，用沙箱/文档复核 | 只影响错误码与提示，不动物模型 |
| 2 | SAP 包装规格的「层级集」是否支持分支（同一物料多条并行包装路径） | P2 `pack_spec` 建表前 | 若需要，`pack_spec_line` 加 `path_no`；当前按单链设计 |
| 3 | 各产品「清空库位」策略与「混装限制」的优先顺序 | P2 规则引擎立项时 | 只影响 B1 修饰符排序，不改对象 |

---

## 6. 引用来源

- [D365：Control raw material consumption by using flushing principles](https://learn.microsoft.com/en-us/dynamics365/supply-chain/production-control/flushing-principles)
- [D365：Work with location directives](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/create-location-directive)
- [D365：Containerization（container types / groups / build templates / 3D packing）](https://learn.microsoft.com/en-au/dynamics365/supply-chain/warehousing/wave-containerization)
- [D365：Container packing strategies](https://learn.microsoft.com/fil-ph/dynamics365/supply-chain/warehousing/container-packing-strategy-overview)
- [D365：Pack containers for shipment](https://learn.microsoft.com/fil-ph/dynamics365/supply-chain/warehousing/packing-containers)
- [D365：Packing work and packing station（container closing profile）](https://learn.microsoft.com/en-in/dynamics365/supply-chain/warehousing/packing-work)
- [SAP EWM：Package Specification 配置与层级结构](https://wetechideas.com/2023/01/19/7-package-specification/)
- [SAP EWM：Picking Strategy（FIFO/LIFO/FEFO/固定位/大数量优先/剩余保质期 + 存储类型/产品层级）](https://sap.gugulii.com/docs/s4-ewm/ewm-a03-04/)
- [SAP EWM：Production Supply（PSA、pick parts / release order parts / crate parts、倒冲）](https://mfgtechhub.com/sap/sap-ewm-production-supply/)
- [Oracle WMS：Rules Engine 与种子规则（Rotate stock / Absolute LIFO）](https://docs.oracle.com/cd/E18727_01/doc.121/e13434/T210618T211426.htm)
- [Oracle WMS：Outbound 分配方法（FIFO/LIFO/FEFO）](https://docs.oracle.com/en/cloud/saas/warehouse-management/20c/owmsu/outbound.html)
- [Manhattan：Order Streaming（wave / waveless）](https://www.manh.com/solutions/supply-chain-management-software/warehouse-management/order-streaming)
- [Manhattan：Load Builder（托盘/车厢 3D 装载）](https://www.manh.com/solutions/supply-chain-management-software/warehouse-management/load-builder)
