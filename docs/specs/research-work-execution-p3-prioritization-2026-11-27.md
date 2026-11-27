# 作业层剩余 P3 与可选项：头部产品研究与优先级细化

> 目的：对作业层剩余 8 项（3D/SSCC、RF/移动端、策略表、保质期窗口、打印/WS、`container_types.outer_*`、`pack_spec_line.path_no`、AC-07 余额 `stock_status` 投影断言）做头部产品对照，输出**可裁决的优先级**与触发条件。
> 方法：沿用既有研究口径（[后续 3 点研究](file:///d:/filework/excel-to-diagram/docs/specs/research-work-execution-followups-2026-11-25.md)、[二次研究](file:///d:/filework/excel-to-diagram/docs/specs/research-work-execution-secondpass-2026-11-25.md)、[包装规格厂商研究](file:///d:/filework/excel-to-diagram/docs/specs/research-pack-spec-vendors-2026-11-26.md)、[波次模板 spec](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-wave-template-2026-11-26.md)），本轮只补公开产品文档与代码事实核对，不新架构。
> 对标：SAP S/4HANA EWM（RF/PPF/包装规格/HU）、Microsoft Dynamics 365 SCM（容器化/SSCC/移动应用/标签布局）、Oracle Fusion Cloud WMS（波次分配/规则）、Manhattan Active WM（Cartonization/Load Builder）、GS1（SSCC 标准）。
> 状态：研究结论（仅文档），不改代码、不建表、不提交。
> 结论先行：`path_no` **删除**；3D 与规则引擎 **不做/P4**；**P3-A** = 保质期窗口、WS 作业事件、AC-07 断言；**P3-B** = RF 最小可用、SSCC、标签打印、策略枚举；`outer_*` **随依赖 P4**。

---

## 0. 结论速览

| # | 事项 | 头部产品一致做法 | 我们的裁决 | 期次 | 成本 |
|---|---|---|---|---|---|
| 1 | SSCC / 物流标签 | 独立编号序列 + GS1 AI(00) + 校验位，绑定 HU，装箱/发运时打印 | **只做编号生成**（18 位 + 校验位 + HU 字段）；标签模板归打印度 | P3-B | 低 |
| 2 | 3D 装箱 / 装车 | D365 三档策略（全开容器/当前容器/Optimized 3D）；Manhattan Load Builder 车厢 3D | **不做**（需物料尺寸数据治理 + 算法，ROI 窄） | P4/不做 | 高 |
| 3 | RF / 移动端 | D365 原生仓库应用；SAP EWM RF 框架 + 排序规则；任务驱动、服务端权威 | **做最小可用**：移动端任务列表 + 扫码 + 确认/异常，不做原生 App、不做本地扣减 | P3-B（价值最高） | 中高 |
| 4 | 策略表 / 规则引擎 | SAP 存储类型搜索序列；D365 位置指令；Oracle 规则引擎 + 二次排序 | **不建策略表/引擎**；只在 B1 扩枚举（`lefo`、数量序、库位序） | 枚举 P3-B / 引擎不做 | 低 / 高 |
| 5 | 保质期窗口 | 头部产品放在**物料/批次属性 + 分配过滤**，不是波次模板字段 | 保留 `wave_template.min_remaining_shelf_life_days`，P3 在候选集过滤；补物料级下限 | P3-A | 低 |
| 6 | 打印 / WS | 打印：D365 文档路由 + 标签布局、SAP PPF；WS：事件驱动看板 | WS 先做（复用平台事件通道）；打印后做（标签模板 + 打印路由） | WS P3-A / 打印 P3-B | 低 / 中 |
| 7 | `container_types.outer_*` | D365 明确区分「内部可用尺寸（Maximums）」与「外形尺寸」 | 字段便宜但**当前无消费方**，随嵌套/装车需求再加 | P4（随依赖） | 极低 |
| 8 | `pack_spec_line.path_no` | 无任何产品有「装箱路径号」；嵌套用层级/父层级表达 | **删除候选**；层级已由 `level + parent_level + qty_per_parent` 表达 | 不做 | — |
| 9 | AC-07 余额 `stock_status` 投影 | 库存余额按状态维度记账是行业通例 | 补**投影断言**（纯测试，零产品改动） | P3-A（随 B3） | 极低 |

---

## 1. 优先级口径

| 级别 | 定义 | 进入条件 |
|---|---|---|
| **P3-A** | 低成本、可独立交付、直接补运行闭环或测试可信度 | 无前置阻塞，或前置已在 P2 落地 |
| **P3-B** | 有明确业务触发才做，中等以上成本 | 触发条件成立（见各项） |
| **P4** | 优化域，需专门立项与数据治理 | 业务量/客户要求达到阈值 |
| **不做** | 与现有模型重复、ROI 为负、或无产品先例 | — |

评分：价值 1–5（运行/合规价值），成本 1–5（5 = 最高），依赖 = 开工前必须存在的对象/数据。

---

## 2. 逐项研究

### 2.1 SSCC 与物流标签（从「3D/SSCC」中拆出）

**现状（已核实）**
- `handling_units` 有 `container_type_id / parent_hu_id / root_hu_id / sealed_at / shipped_at`，**无 SSCC 字段**。
- 全仓无 `sscc` 字样（`meta/schemas` 检索 0 命中），无编号序列、无校验位生成、无标签打印。
- `container_types` 只有内部尺寸（`length/width/height/volume`），无外形尺寸。

**头部做法**

| 产品 | 机制 | 关键点 |
|---|---|---|
| D365 | 编号序列扩展支持 **GS1 前缀 + 校验位（mod 10）**，可为 SSCC / 牌照 ID / 波次标签 ID 建独立序列；标签布局在「文档路由 → 标签布局」，由工作模板中的 `Print` 步骤决定打印时点，可从移动端菜单项触发 | 编号与打印**解耦**：序列只产出号，打印由文档路由 + 布局决定 |
| SAP EWM | HU 的标识号即 SSCC；包装时按编号范围分配，标签通过 **PPF（Post Processing Framework）** 输出，可在仓库监控里手工重打 | 编号随 HU 创建/包装产生；打印是动作，可重放 |
| GS1 | SSCC = **18 位数字**（扩展位 1 + 厂商前缀 + 序列参考 + 校验位），物流标签上以 **AI(00)** 表示，同一 AI 标签上只能出现一次 | 校验位与唯一性由**赋号方**负责 |

**差距**
- 缺「号」：无 SSCC 编号序列、无校验位算法、HU 无字段。
- 缺「签」：无标签布局/打印路由/重打入口。
- 有「载体」：HU 模型、包装执行（B5）、发运单据已具备。

**裁决**
1. **SSCC 编号 = P3-B，低风险独立项**：编号序列配置（前缀/长度/校验位）+ `handling_units.sscc`（唯一，按租户）+ 包装确认时赋号。不做 GS1 条码渲染，只保证「号正确、唯一、可打印」。
2. **标签打印 = 另一项 P3-B**（见 §2.6）：SSCC 只是标签上的一个字段；先有号再有签，避免把两件事捆成一个里程碑。
3. **不做**：GS1 XML/ASN 报文、EPCIS、RFID。

**价值/成本/依赖/风险**：价值 4（客户/承运商合规）、成本 2、依赖 B5 包装执行 + 打印；风险 = 厂商前缀与校验位实现错误会导致标签被客户拒收 → 必须有单测覆盖校验位算法与唯一约束。

**触发条件**：首个客户/承运商要求 ASN 或物流标签携带 SSCC；或需要托盘贴标出库。

---

### 2.2 3D 装箱 / 装车

**现状**：无物料三维尺寸字段（`items` 无长宽高/重量约束用于装箱）、无装箱算法、无装车模型；`pack_spec` 只表达层级×数量。

**头部做法**
- D365：打包策略三档 —— 全部开箱装入 / 只装当前箱 / **Optimized 3D packing**（六向旋转）；仍标注为预览能力，且有容器组利用率、混装约束、打包站转换。
- Manhattan：Cartonization 按体积/重量/dim weight 选箱（案例：纸箱用量 −10%、填充物 −20%）；Load Builder 做托盘/车厢立方优化与设备约束。
- 共同点：3D 依赖**可靠的物料尺寸与重量主数据**，且是「发运/包裹」场景的优化，不是仓库作业的必需能力。

**差距**：数据（尺寸/重量/堆叠约束）与算法都缺；即便上算法，主数据缺失会让结果不可信。

**裁决**
- **P4 / 默认不做**：只有在「包裹发运量大 + 运费按体积重计费 + 物料尺寸数据完整」三者同时成立时才立项。
- 短期替代：`pack_spec` 建议容器 + 人工确认（B5 已定），不做自动选箱。
- 明确不做：六向旋转、混装约束求解、车厢装载图。

**触发条件**：年包裹量达到需按体积重优化运费的规模，且 `items` 尺寸完整率 > 90%。

---

### 2.3 RF / 移动端

**现状**
- 已有：确认载荷契约（[A9 契约](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-confirm-payload-contract-2026-11-26.md)）、服务端权威校验、任务/异常/事务模型、任务列表视图（PC）。
- 缺失：面向手持终端的**执行页面**（大按钮、扫码输入、逐项校验、离线队列重放）、按 `task_kind_profile` 推导必扫项的 UI 呈现。

**头部做法**

| 产品 | 形态 | 要点 |
|---|---|---|
| D365 | **Warehouse Management 移动应用**（原生），菜单项驱动；扫牌照/工作 ID 进入流程；异常在流程内处理 | 任务驱动、逐步校验、扫错即时报错（Invalid license plate） |
| SAP EWM | **RF 框架**：RF 屏幕 + 强制校验字段；任务在 RF 上的呈现顺序由**排序规则**（按库位/巷道）决定，而非单据号 | 排序规则独立于任务创建规则；服务端决定顺序 |
| Manhattan | 任务驱动移动端 + 波次无波次（waveless） | 同一套任务模型多端消费 |

**差距**：不是「能不能确认」，而是「操作员能不能在终端上高效确认」；PC 表单在仓库现场不可用。

**裁决**
1. **P3-B，但价值最高**：若 P3 只做一个大项，选它。
2. 范围收敛为「最小可用」：
   - 移动端任务列表（按 `work_area` / 指派 / 优先级）+ 任务详情；
   - 扫码输入：库位、HU、物料、批次、序列号（必扫项来自 `task_kind_profile` + 物料开关）；
   - 确认/异常：复用 A9 载荷与现有服务，**不新增服务端语义**；
   - 离线：只缓存未提交确认，按 `client_token` 重放，禁止本地扣减。
3. **不做**：原生 App 打包、离线主数据同步、语音拣选、RF 排序规则配置（先按库位 `pick_sequence` 固定排序）。
4. 前置：P2/P3 的任务模型稳定（B1/B2/B3 已交付）；无新增 schema。

**价值/成本/依赖/风险**：价值 5、成本 4、依赖 A9/A12 与前端框架；风险 = 扫码容错与网络抖动 → 沿用 `client_token` 幂等与服务端校验，前端不做乐观扣减。

**触发条件**：首个真实仓库上线、操作员使用手持终端（而非办公室 PC）；或现有 PC 确认被现场投诉效率。

---

### 2.4 策略表 / 规则引擎

**现状**：`wave.strategy_sequence_id` 弱引用；B1 内建 `fefo / fifo / lifo` + `prefer_full_hu / clear_location`；无策略表、无条件表、无规则引擎。

**头部做法**
- SAP EWM：**存储类型搜索序列**（控制指示符 + 过程类型）→ 存储类型序列 → 存取策略；策略是独立主数据，可产品级覆盖。
- D365：**位置指令**（工作订单类型 + 工作类型 + 序列 + 查询 + 行 + 策略），策略含 FEFO/整托取整/合并/库位老化等。
- Oracle WMS：波次模板选**分配方法**（FIFO/LIFO/FEFO/LEFO + 数量/库位序），并支持**二次排序**（如 FEFO + 数量降序）。
- Manhattan：分配引擎 + slotting 独立于波次。

**共同点**：排序键不超过「批次日期 + 数量 + 库位序」三类组合；真正的规则引擎只在多仓、多客户、多货主场景才需要。

**差距**：我们缺的**不是引擎，而是几个便宜的排序枚举**（LEFO、数量升降序、库位序）；建条件表/规则引擎的收益在单仓场景接近零。

**裁决**
1. **P3-B（低成本部分）**：在 B1 的策略枚举里扩 `lefo`、`qty_desc / qty_asc`、`location_seq`，并支持「主排序 + 次排序」两个字段；不建表，不引 DSL。
2. **规则引擎 / 策略表 = 不做**（维持 TS-5）：触发条件是「≥3 个仓且策略需按客户/质量状态/货主组合，且枚举无法表达」——预计长期不触发。
3. slotting / 路径优化（TSP）不做。

**价值/成本/依赖/风险**：枚举 价值 3 / 成本 2；引擎 价值 2 / 成本 5。风险 = 枚举膨胀后分支难测 → 用表驱动（常量映射）而非 if 链。

**触发条件（枚举）**：第 2 个仓的策略与首仓不同（如要求 LEFO 或数量优先），或客户投诉「整托未优先」。

---

### 2.5 保质期窗口（波次 / 分配）

**现状（已核实）**
- `wave_template.min_remaining_shelf_life_days` 字段已建并快照到 `wave`，**P3 启用**。
- `batches.expiry_date` 存在；`items` 只有 `shelf_life_days`，**无**物料级 `min_remaining_shelf_life_days`。
- 分配候选集当前无窗口过滤（`_candidate_balances`）。

**头部做法**

| 产品 | 落点 | 语义 |
|---|---|---|
| D365 | 物料「保质期天数 / 可售天数」+ 批次预留 **FEFO**；主计划按保质期算覆盖 | 窗口是**物料属性 + 分配算法**，不是波次字段 |
| Oracle WMS | 波次模板选分配方法（FIFO/LIFO/FEFO/LEFO），FEFO 按「Priority Date / Expiry Date」升序；二次排序支持数量/库位 | 窗口由**批次到期日**驱动，模板只选排序 |
| SAP EWM | 批次 SLED + FEFO 策略；剩余保质期校验放在出库/发运环节 | 同上，过滤发生在分配/出库校验 |

**差距**：头部产品普遍没有「波次级最小剩余保质期」这个字段；我们把它放在 `wave_template` 是**更严的配置**，可用但需明确语义。

**裁决**
1. **P3-A，低成本**：分配时在候选集加过滤 `batch.expiry_date >= date(now) + N`；`expiry_date` 为 NULL **视为不满足**（与 spec 一致）；`N=0/空` 不过滤。
2. **冲突取更严**：波次级与物料级同时存在时 `max(波次窗口, 物料窗口)`；物料级下限由 p7 效期主数据补 `items.min_remaining_shelf_life_days`（**不在本册建**）。
3. **过滤与排序分离**：窗口是 `WHERE`，`allocation_mode` 是 `ORDER BY`，不得互相替代（spec §12 已定）。
4. 不做：客户级/订单级窗口、按剩余百分比（75%）而非天数、自动降级到「让步接收」审批流。

**价值/成本/依赖/风险**：价值 4（食品/医药合规）、成本 2、依赖 p7（`items.shelf_life_days` / `batch.expiry_date` 数据质量）；风险 = `expiry_date` 大量为空会导致「全被过滤」→ 需在分配结果为 0 时给出明确错误码，而不是静默短拣。

**触发条件**：首个食品/医药客户要求「剩余保质期 ≥ N 天」；或 FEFO 分配出现临近到期批次被投诉。

---

### 2.6 打印 / WS（事件推送）

**现状**
- 平台级：`WebSocketManager`、`change_event_dispatcher`、通知订阅、webhook 均存在；canonical 事件类型为 `created/updated/deleted/state_changed`。
- 作业层：未登记作业专用事件口径（任务创建/开始/完成/异常），也无打印/标签服务。

**头部做法**
- 打印：D365「文档路由 + 标签布局 + 工作模板 Print 步骤 + 移动端打印菜单项」，支持备用打印机与重打；SAP EWM 用 PPF 在 HU 动作/仓库监控触发打印并可重放。
- WS/事件：头部产品都是事件驱动看板（任务状态、异常、设备），不是轮询。

**差距**
- WS：通道已有，缺「作业事件语义 + 订阅口径 + 前端刷新」。
- 打印：缺标签模板、打印路由、重打入口；硬件（ZPL/PDF）未接。

**裁决**
1. **WS = P3-A（低成本）**：作业层只做三件事——① 任务状态变更广播 `warehouse_task.state_changed`；② 异常创建广播 `task_exception.created`；③ 看板/列表订阅刷新。复用现有 canonical 事件与订阅机制，不新建通道。
2. **打印 = P3-B**：先做「浏览器打印/PDF 标签」（库位标签、HU 标签），再做打印机路由与重打；不做 ZPL 直连、不做打印机池管理。
3. 打印依赖 SSCC（§2.1）与 HU 包装（B5）；无 SSCC 时先打内部 HU 号。

**价值/成本/依赖/风险**：WS 价值 3 / 成本 2；打印 价值 4 / 成本 3。风险 = 事件风暴（批量确认时逐任务广播）→ 合并/节流；打印 = 标签尺寸与客户模板差异 → 模板参数化。

**触发条件**：WS —— 控制塔/现场看板需要秒级状态；打印 —— 首次需要库位/HU/发货标签。

---

### 2.7 `container_types.outer_*`（外包装尺寸）

**现状（已核实）**：`container_types` 字段为 `length/width/height/dimension_uom_id/volume`，语义是**内部可用容量**；无 `outer_length/outer_width/outer_height`。

**头部做法**：D365 容器类型明确两套尺寸 —— **Maximums**（内部可用，供装箱判断）与 **Container dimensions**（外形，供嵌套/装车占位）；SAP HU 记录尺寸/体积；Manhattan Load Builder 用外形做立方优化。

**差距**：缺外形尺寸，导致「箱套箱」「托盘占位」「装车体积」不可计算。

**裁决**
- **P4，随依赖**：字段成本极低（3 列 + UOM），但**当前无消费方**（B5 只按 spec 建议容器，不做嵌套体积校验）。
- 进入条件：B5 需要嵌套体积校验，或装车/发运需要占位体积；届时一并补 `outer_*` + 语义注释（现有 `length/width/height` 明确为内部）。
- **不提前建**：避免出现「字段存在但无人读」的假能力。

**触发条件**：B5 装箱需要校验「子箱能否放入父箱」，或发运需要按外体积估算装载。

---

### 2.8 `pack_spec_line.path_no`（装箱路径号）

**现状（已核实）**：`pack_spec_lines` 已有 `level`、`parent_level`、`container_type_id`、`uom_id`、`qty_per_parent`，唯一键 `(pack_spec_id, level, parent_level, container_type_id, ...)`，足以表达树形嵌套。

**头部做法**
- D365：嵌套容器用「容器构建模板 + Base query type = Container + 容器组」表达，**没有路径号**；装箱顺序由策略与容器组顺序决定。
- SAP EWM：包装规格用「层级类型 + 层级集」，同样**没有路径号**。
- 拣货路径（pick path）是另一个域：SAP EWM 用 RF 排序规则，Manhattan 用 pick path/slotting，与包装规格无关。

**裁决**
- **不做（删除候选）**：`path_no` 与 `level/parent_level` 语义重复；若未来需要拣货路径，落点是任务排序（`pick_sequence` / RF 排序），不是 `pack_spec_line`。
- 文档回写：把该候选从「可选项」移到「已否决」，并写明理由，避免反复讨论。

---

### 2.9 AC-07 余额 `stock_status` 投影断言

**现状（已核实）**：AC-07 当前断言 `STS_OUT/STS_IN` 事务对与任务事件；`test_non_move_execution.py` 明确注释「AC-07 全链留 P2」，**未断言** `inventory_balances` 按 `stock_status` 投影后的结果。

**头部做法**：SAP 按库存类别（unrestricted / blocked / quality）分账；D365 按库存状态维度记账；余额必须能按状态查询，否则质检/冻结库存会污染可用量。

**差距**：不是产品能力缺口（`STS_*` + `category='status'` 已有），而是**测试可信度缺口** —— 事务写对了但投影错了不会被发现。

**裁决**
- **P3-A（纯测试，零产品改动）**：在 AC-07 用例补断言 —— ① `STS_OUT` 后源状态余额减少、目标状态余额增加；② 总量不变；③ 可用量（unrestricted）随之变化。
- 与 B3 验收同批交付，不单独立项。

**触发条件**：无（随 B3 立即做）。

---

## 3. 总排序与建议批次

| 排序 | 事项 | 价值 | 成本 | 依赖 | 期次 |
|---|---|---|---|---|---|
| 1 | AC-07 `stock_status` 投影断言 | 3 | 1 | B3 事务 | P3-A |
| 2 | 保质期窗口过滤 | 4 | 2 | p7 效期数据 | P3-A |
| 3 | WS 作业事件推送 | 3 | 2 | 事件通道（已有） | P3-A |
| 4 | 策略枚举扩展（LEFO/数量/库位序） | 3 | 2 | B1 | P3-B |
| 5 | RF/移动端最小可用 | 5 | 4 | A9/A12 + 前端 | P3-B |
| 6 | SSCC 编号 | 4 | 2 | B5 + HU | P3-B |
| 7 | 标签打印（浏览器/PDF 优先） | 4 | 3 | SSCC + 模板 | P3-B |
| 8 | `container_types.outer_*` | 2 | 1 | 嵌套/装车需求 | P4（随依赖） |
| 9 | 3D 装箱 / 装车 | 2 | 5 | 尺寸主数据治理 | P4/不做 |
| 10 | 规则引擎 / 策略表 | 2 | 5 | ≥3 仓且枚举不可表达 | 不做 |
| 11 | `pack_spec_line.path_no` | 0 | — | — | 不做（删除） |

**建议批次**

1. **批 0（随 P2/B3 收尾）**：AC-07 断言（测试）。
2. **批 1（P3-A，小步快跑）**：保质期窗口过滤 → WS 作业事件 → 策略枚举扩展。
3. **批 2（P3-B，有触发才启动）**：RF 最小可用（若现场有终端则提前到批 1 之后）→ SSCC 编号 → 标签打印。
4. **批 3（P4）**：`outer_*`（随嵌套需求）→ 3D（业务量达标才立项）；规则引擎不排期。

**与现阶段的边界**：以上全部不阻塞当前 P2（`flushing_principle` / 波次 / 包装）交付；批 0 只需在 B3 测试文件里加断言。

---

## 4. 需要回写的最小文档改动（待 PM 确认后执行）

| 位置 | 改动 |
|---|---|
| 任务册 §14.10 表 | 3D/SSCC 拆成两行（SSCC P3-B、3D P4）；`path_no` 标「已否决」；`outer_*` 标「P4 随依赖」 |
| 任务册 §14.10 建议顺序 | 补「P3-A 批 1：保质期窗口 / WS / 策略枚举；P3-B 批 2：RF / SSCC / 打印」 |
| `spec-wms-wave-template` §4 | 补一句「P3 过滤实现时，`expiry_date NULL` 视为不满足，且需返回明确空分配原因」 |
| B5 `pack_spec` 行 | 补一句「`path_no` 不建；嵌套用 `level + parent_level`」 |
| AC-07 | 补「余额 `stock_status` 投影断言随 B3 交付」 |

---

## 5. 引用来源

- D365 编号序列扩展（SSCC / GS1 前缀与校验位）— https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/configure-number-sequence-extensions
- D365 牌照标签布局与打印（文档路由 / 工作模板 Print 步骤）— https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/print-license-plate-labels-using-label-layouts
- D365 容器化（容器组 / 构建模板 / 装箱策略 / 嵌套）— https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/wave-containerization
- D365 装箱策略概览（含 Optimized 3D packing）— https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/container-packing-strategy-overview
- D365 移动设备菜单项（扫码 / 牌照校验）— https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/configure-mobile-devices-warehouse
- D365 仓库应用创建转移单（扫牌照）— https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/create-transfer-order-from-warehouse-app
- D365 有限保质期主计划（FEFO / 可售天数）— https://learn.microsoft.com/en-us/dynamics365/supply-chain/master-planning/planning-optimization/shelf-life
- SAP EWM 全部表单与标签经 PPF 打印（HU 标签 / 仓库监控重打）— https://ewmwiki.com/index.php/home/30-all-ewm-form-label-print-through-ppf
- SAP EWM RF 屏幕任务排序规则 — https://mdpgroup.com/en/blog/how-to-use-sort-rules-for-warehouse-task-in-the-rf-screen/
- Oracle WMS 波次模板分配方法（FIFO/LIFO/FEFO/LEFO 定义）— https://docs.oracle.com/en/cloud/saas/warehouse-management/26c/owmol/optional-step-additional-configuration-parameters.html
- Oracle WMS 二次排序（FEFO + 数量降序）— https://docs.oracle.com/en/cloud/saas/warehouse-management/24d/owmol/secondary-allocation-method.html
- Oracle WMS 拣货规则排序条件（FEFO）— http://docs.oracle.com/cd/E18727-01/doc.121/e13433/T211976T317866.htm
- Manhattan Load Builder（托盘/车厢立方优化）— https://www.manh.com/solutions/supply-chain-management-software/warehouse-management/load-builder
- Manhattan Cartonization 案例（纸箱 −10% / 填充物 −20%）— https://www.manh.com/resources/case-study/simon-schuster-improves-labor-productivity-reduces-overtime-hours
- D365 嵌套容器化说明（模板 / 层级）— https://www.dynamicssquare.com/blog/dynamics-365-nested-containerization/
- GS1 物流标签指南（SSCC AI(00)、18 位结构）— https://www.gs1.org/standards/gs1-logistic-label-guideline/1-3
- GS1 US SSCC 入门（扩展位 + 前缀 + 序列 + 校验位）— https://www.gs1us.org/content/dam/gs1us/documents/industries-insights/standards/An-Introduction-to-the-Serial-Shipping-Container-Code-SSCC.pdf
