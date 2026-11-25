# WMS 主数据与基础数据深化设计

> 上位文档：[WMS 域模型综合设计](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-domain-model-synthesis-2026-11-23.md)
> 实现规格（SOT × 元数据驱动审查后的定稿）：[主数据与基础数据实现规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-impl-2026-11-23.md)
> 研究输入：[Oracle 全景](file:///d:/filework/excel-to-diagram/docs/specs/research-wm-oracle-2026-11-23.md) · [Fusion 深入](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-wms-deep-dive-2026-11-23.md) · [SAP EWM](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-ewm-2026-11-23.md)
>
> 本文只做两件事：**① 把主数据（场地/仓库/区域/bin）说清；② 把基础数据（库存模型/HU/批次/序列）的账理清。**
> 所有现状描述均来自仓库 schema 实际内容；建议部分标 P0/P1/P2。

---

## 0. 一句话结论

**主数据缺的是"行为层"，基础数据缺的是"绑定不变量"。**

- 主数据：`location` 只有结构树（site/warehouse/zone/bin），没有容量、没有混存规则、没有拣货顺序、没有"能不能拣/能不能存"→ 上架、补货、拣货三条链路都缺共同前置。
- 基础数据：`inventory_transaction / inventory_balance / inventory_reservation / hu_transaction / serial_number` 五张账各自成立，但**缺"搬箱必须搬货、搬序列号必须搬位置"的强制绑定**，否则箱子在 B 库位、数量账在 A 库位。

---

## 1. 主数据：场地 / 仓库 / 区域 / bin

### 1.1 现状核查（`location.yaml`）

| 项 | 现状 | 评价 |
|---|---|---|
| 结构 | 统一自引用树，`location_type ∈ {site, warehouse, zone, bin}` | 够用；层级合法性靠服务校验 |
| 深度 | `object_level` 1–8 | 与 `max_depth: 10` 不一致，需以其中一个为准 |
| 归属 | `org_id` 可空（空=共享/未归属） | **定位错误**：org 是库存（账）的属性，不是库位属性；现字段应降级为"可见范围"，库位归属校验会挡住多组织同库位 |
| 物理属性 | **无**容积/承重/温区/混存/拣货顺序 | 文件头已注明"待 W12 机制补齐" |
| 行为属性 | **无**"可存/可拣/必须装箱" | 同上 |
| 生命周期 | `status ∈ {active, inactive}`，动作 activate/deactivate | 正确但**不能表达"临时禁收/禁发"** |
| 删除 | 统一 restrict | 合理 |
| 引用 | site 可挂 `address_id` / `calendar_id` | 只到 site 级，仓库级作业日历缺失 |

### 1.2 三层语义必须拆开（本文最重要的辨析）

"库位类型"在三个不同层面上被混用，必须拆：

| 层 | 回答的问题 | 现状 | 建议载体 |
|---|---|---|---|
| **结构类型** | 它在树里是哪一级？ | `location.location_type` | **保持不动**（site/warehouse/zone/bin） |
| **行为分类** | 它能干什么？可存/可拣/可收/可发/必须装箱？ | 缺失 | `location_class`（新建） |
| **物理能力** | 它能装多少？多重？什么温区？能不能混？ | 缺失 | `location_class`（容量/混存字段） |

**反例**：把 `location_type` 扩成 `pick_bin / reserve_bin / staging`。一旦这样做：
- 一个 bin 无法同时是"存储位"和"拣货位"（SAP 的 Storage Type 与拣货区是正交的）；
- 结构校验（bin 必须挂 warehouse）与行为校验纠缠；
- 已有报表/树视图全部失效。

### 1.3 区域（zone）≠ 作业区（work_area）

这两个概念在中文里都叫"区域"，必须分开：

| | `zone`（现有） | `work_area`（新建） |
|---|---|---|
| 本质 | **空间**中间层，树的一个节点 | **行为**聚合，独立对象 |
| 基数 | 一个 bin 只有**一个**父 zone | 一个 bin 可属于**多个**作业区 |
| 用途 | 报表分组、按片区找库位 | 任务分派、拣货路径聚合、盘点范围 |
| 例子 | "A 区" | "拣货区" + "盘点区"（同一个 bin 可同时在两个区） |
| 依据 | 现有 schema | SAP Activity Area / Oracle Task Zone（R21） |

**结论**：不要用 `location_type='zone'` 冒充作业区；也不要给 zone 加 `area_type` 枚举——那会让"一个 bin 只能属于一种作业"。

> Fusion 对照（[工厂内主数据研究](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-factory-masterdata-2026-11-24.md)）：制造的 Work Area 属于 **plant（工厂）** 级、下挂 Work Center；WMS 的 Work Area 属于 **facility** 级、只做活动/人力分组。两者都不是 location 字段，且层级高于仓库。
> SAP 校准（[SAP 工厂内主数据研究](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-factory-masterdata-2026-11-24.md)）：Activity Area / PSA 始终属于单一 Warehouse Number，生产产能由 **Work Center（plant 级）** 承担。故 `work_area.warehouse_id` 保持必填，线边/VAS 用 `area_type`，产能另建 `work_center`。

**最终口径（2026-11-24，已定）**：不做 site/warehouse 双级；`area_type` 八值（pick / putaway / replenish / count / quarantine / line_side / vas / staging）；产能与成本另建 `work_center`（P2，plant 级）；线边补给不新建对象，扩展既有 `replenishment_policy`（P2）。字段与约束以 [主数据实现规格 §4.6 / §4.10](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-impl-2026-11-23.md) 为准，本节只留结论。

### 1.4 bin 的物理与行为属性（`location_class` 细化）

设计为**可复用的分类模板**，1:N 挂到 bin，而不是给每个 bin 重复填字段。

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `code` | string(30) | 是 | — | 分类编码（如 `PICK_FACE` / `RESERVE`） |
| `name` | string(60) | 是 | — | 显示名 |
| `is_storable` | boolean | 是 | true | 允许存放库存 |
| `is_pickable` | boolean | 是 | false | 允许作为拣货源 |
| `is_receiving` | boolean | 是 | false | 收货暂存位（可过账收货） |
| `is_staging` | boolean | 是 | false | 发运暂存/打包位 |
| `stocking_role` | enum | 是 | storage | storage / line_side / consignment / quarantine；Storage Location / Subinventory 的过渡表达，只用于策略筛选与报表，不参与可存/可拣判定 |
| `hu_policy` | enum | 是 | optional | optional=HU/散货均可；required=只允许 HU（散货禁入）；forbidden=不允许 HU（进入自动拆包）。**替代原 `requires_hu` 布尔** |
| `allow_mixed_item` | boolean | 是 | false | 允许混物料 |
| `allow_mixed_batch` | boolean | 是 | false | 允许混批次 |
| `allow_mixed_status` | boolean | 是 | false | 允许混库存状态 |
| `allow_mixed_org` | boolean | 是 | false | 允许同库位多库存组织；开启要求库位 `org_id` 为空 |
| `max_hu_count` | integer | 否 | — | 最大容器数（整箱仓最实用） |
| `max_qty` + `max_qty_uom_id` | number / int | 否 | — | 件数上限（仅单物料位有意义） |
| `max_weight` + `weight_uom_id` | number / int | 否 | — | 承重上限 |
| `max_volume` + `volume_uom_id` | number / int | 否 | — | 容积上限（依赖 item.volume，见 §2.7 缺口） |
| `pick_sequence` | integer | 否 | — | 拣货顺序（同区内排序） |
| `status` | enum | 是 | active | active/inactive |
| `description` | text | 否 | — | 备注 |

**容量校验的现实约束**（诚实说明）：
- `max_qty` 只适合"一位一料"；混存位不要配。
- `max_volume` 目前**无法算**——`items` 没有 `volume` 字段（只有 net/gross_weight）。要落容积校验，必须先给 item 补体积（P1）。
- P0 只做 `max_hu_count` + `max_weight` + 混存三布尔，足够支撑上架建议。

### 1.5 库位"停用"与"临时禁收禁发"必须分开

| 诉求 | 正确机制 | 错误做法 |
|---|---|---|
| 这个 bin 不再使用（主数据退役） | `location.status=inactive` | — |
| 这个 bin 今天在盘点，禁止动账 | `inventory_count.posting_block=1`（已有） | 改 status |
| 这个 bin 货架维修，禁止入/出 | `inventory_lock`（按 location 锁，P1） | 改 status |
| 这个 bin 只准出不准入 | `inventory_lock` 的 `block_receipt=1` | 加新 status 枚举 |

**理由**：`status` 是主数据生命周期，被单据引用后不可随意切换；临时管控必须是有起止时间、有原因、有操作人的**事件**。

### 1.6 编码与层级规则

| 规则 | 内容 | 校验点 |
|---|---|---|
| 编码唯一 | `location.code` 全局唯一（现有索引） | DB 唯一索引 |
| 编码格式 | `^[A-Za-z0-9][A-Za-z0-9_\-]*$`（现有 pattern） | 字段约束 |
| 层级合法 | site→site；warehouse→site；zone→warehouse；bin→warehouse 或 zone | 建表/更新服务（W12 已拍） |
| 深度一致 | `object_level` 由父级 +1 派生，不手填 | 服务层写入前计算 |
| org 继承 | **不做库存归属校验**；`org_id` 仅表示可见范围，默认沿用父级，服务层只用于权限/展示 | 服务层校验（新增） |
| 命名建议 | `SITE-WH-ZONE-BIN` 分段，如 `SH01-WH01-A-01-02-03` | key_template（可选） |

### 1.7 主数据初始化顺序（建仓 SOP）

```
1. address / calendar（site 依赖）
2. location(site)          ← 挂地址、日历、org（可空）
3. org（库存组织）
4. location(warehouse)     ← 必须挂 site；org 可空，仅作可见范围
5. location_class          ← 先建分类模板（PICK/RESERVE/STAGING/RECEIVING/QUARANTINE）
6. location(zone)          ← 可选中间层
7. location(bin)           ← 挂 warehouse/zone + location_class；org 可空，仅作可见范围
8. work_area + work_area_locations   ← 按作业类型圈 bin
9. lock_code（质量/召回/客户专用）   ← 选配
```

---

## 2. 基础数据：库存模型

### 2.1 四本账（先分清"量"和"物"）

| 账 | 对象 | 记什么 | 是否真相 |
|---|---|---|---|
| **数量真相** | `inventory_transactions` | 每一次 in/out，追加式 | ✅ 唯一真相 |
| **数量投影** | `inventory_balances` | 当前在手 + 已预留 | ❌ 可重建 |
| **占用** | `inventory_reservations` | 需求占用的数量（硬/软） | ✅ 预留的真相 |
| **限制** | `inventory_locks`（待建） | 不可用/不可出的原因 | ✅ 锁的真相 |
| **物的账** | `hu_transactions` / `handling_unit_items` | 箱在哪、箱里有什么 | ✅ 容器真相（不是数量真相） |
| **个体账** | `serial_number` | 每个序列号在哪、什么状态 | ✅ 个体真相 |

> 关键：**HU 和序列号是"物"的账，参与数量账的方式已修订**（2026-11-24 采纳 B′）：`inventory_balances` 增 `hu_id`（可 0），有 HU 的库存以 HU 为身份，无 HU 散货以库位为身份。详见 §2.2 与 [HU 作为库存载体](file:///d:/filework/excel-to-diagram/docs/specs/research-hu-as-stock-carrier-2026-11-24.md)。

### 2.2 余额粒度与空值哨兵（现状，需守住）

唯一键（`inventory_balance.yaml` 头注）：
```
兜底（散货）：(org_id, location_id, item_id, batch_id, stock_status,
              stock_segment_type, project_id, project_task_id,
              sales_order_line_id, owner_party_id) WHERE hu_id = 0
容器（有 HU）：(org_id, hu_id, item_id, batch_id, stock_status,
              stock_segment_type, project_id, project_task_id,
              sales_order_line_id, owner_party_id) WHERE hu_id > 0
```
- 无值列一律用 **`0` 哨兵**，不用 NULL（SQLite 唯一约束特性）。
- **已采纳 B′（2026-11-24）**：新增 `hu_id`（默认 0）；有 HU 的库存以 HU 为身份，`location_id` 是 HU 位置的投影；无 HU 的散货仍以库位为身份。
- 两条唯一索引用**部分索引**（`WHERE hu_id = 0` / `WHERE hu_id > 0`），避免散货在同一库位冲突。
- ❌ 不含 `serial_id`（序列号是物的账，不是数量键）。
- 在途量不进余额：由调拨单 `qty_shipped - qty_received` 派生。

> 影响：有 HU 的移库只更新 `handling_units.location_id` 与余额 `location_id` 投影，**不再写 MOVE 对**；无 HU 散货仍走 `MOVE_OUT/MOVE_IN`。详见 [HU 作为库存载体 §3.1/§7](file:///d:/filework/excel-to-diagram/docs/specs/research-hu-as-stock-carrier-2026-11-24.md)。

### 2.3 可用量口径（唯一定义，所有界面/服务引用这一条）

```
可用量 = qty_on_hand
       - qty_reserved            （inventory_balances.qty_reserved，预留投影）
       - qty_locked              （inventory_locks 汇总，P1 前视为 0）
```
约束：
- `qty_reserved` 只能由预留服务回写，禁止直接 UPDATE。
- `qty_locked` 不修改 `stock_status`；锁是"叠加的限制"，不是"状态"。
- 只有 `stock_status='unrestricted'` 的数量可参与可用量计算。

### 2.4 库存状态（3 态的边界）

| 状态 | 含义 | 谁会把货放进来 |
|---|---|---|
| `unrestricted` | 可用 | 正常收货、上架、调整 |
| `inspection` | 检验中 | 收货待检、质检转出 |
| `blocked` | 冻结 | 质量判定、召回、客户退货待判 |

**现状缺口**：`inventory_transaction.stock_status` 的字段说明写明"日常过账只允许 unrestricted，期初可导入三种"。也就是说：

- 收货直接进 `inspection` **当前无法记账**（除非期初）。
- 检验完成 `inspection → unrestricted` 也**没有对应的移动类型**。

**建议（P1）**：新增一对状态转移移动类型 `STS_OUT` / `STS_IN`（`category='adjustment'`，同库位、同数量、不同 `stock_status`），配对记账，复用现有 `(source_event_key, source_line_id)` 幂等键（`:out` / `:in`）。这样"状态转移"仍是事务，不需要改余额键。

### 2.5 批次与序列号

| 项 | 现状 | 问题 / 建议 |
|---|---|---|
| `batches` 字段 | `batch_no, item_id, org_id, qty, qty_uom_id, parent_batch_id, status, quality_status, source, produced_at, expiry_date, potency_pct, grade_code` | 字段够用 |
| `batches.qty` | 批次级数量汇总 | **第二数量源**，会与余额漂移 → 建议降级为投影，或明确"只读派生" |
| `items` 批次管控 | **无 `batch_tracked`** | 重大缺口：只能靠"用户填不填 batch_id"隐式决定，导致同一物料部分有批次/部分无批次，余额键分裂 |
| `items` 序列管控 | `serial_tracked` 存在，且有 `require_on_receipt/require_on_issue` | 可用；建议与批次同风格补 `serial_issue_only` 等（P2） |
| `items` 效期 | **无 `shelf_life_days`** | FEFO 只能靠 `batch.expiry_date`，无保质期主数据则收货时无法推算/预警 |
| `items` ABC | **无 `abc_class`** | 盘点模板按 ABC 选品（R9）无法实现 |
| `serial_number` | `serial_no, item_id, org_id, batch_id, current_location_id, usage_status, quality_status, shipped_at, scrapped_at, parent_serial_id` | `current_location_id` 是"个体账"的锚，必须与数量账同步 |

**建议补齐（P0/P1）**：

| 字段 | 对象 | 优先级 | 理由 |
|---|---|---|---|
| `batch_tracked` (bool) | `items` | **P0** | 决定收货/上架是否强制批次；余额键稳定性 |
| `shelf_life_days` (int, 可空) | `items` | P1 | FEFO、收货效期校验 |
| `abc_class` (A/B/C, 可空) | `items` | P1 | 盘点频率、储位策略 |
| `volume` (number, 可空) | `items` | P1 | 库位容积校验的前置 |

### 2.6 五张账的绑定不变量（本文最需要落地的部分）

| # | 不变量 | 违反后果 | 落点 |
|---|---|---|---|
| **I1** | 改 `handling_unit.location_id` 必须同时产生数量移动（同一 service 事务） | 箱在 B、账在 A | `handling_unit_service` |
| **I2** | 改 `serial_number.current_location_id` 必须同时有数量移动或收发货事务 | 序列号位置失真 | 序列服务 |
| **I3** | 同库位 HU 内容 material 汇总 ≤ 该库位余额（差额=散货） | 箱内数量超过账面 | 对账查询/校验服务 |
| **I4** | `content_type='hu'` 行 `qty` 恒 0，不参与汇总 | 父子重复计数 | 已有约束（`ck_hu_item_content`） |
| **I5** | 一个序列号同一时点只在一个容器（`uq_serial_in_hu` 全局部分唯一） | 一物多箱 | DB 索引（已有） |
| **I6** | 拆箱必须**删除**内容行，不能软删/留历史，否则序列号无法再装箱 | 装箱报唯一冲突 | `handling_unit_service` |
| **I7** | `sealed` 的 HU 必须有 `location_id`；`open` 可空 | 已封箱不知在哪 | 已有注释，需服务强制 |
| **I8** | `parent_hu_id` 不可变；合箱=新建外层 HU + 子 HU 作为内容行 | 容器树被改写、历史断裂 | schema 已 `immutable`，需明确操作路径 |
| **I9** | `root_hu_id` 必须等于顶层祖先 id（自身顶层时=自身 id） | 树查询错乱 | 建箱子服务 |

> I6 是当前 schema 的一个**隐性陷阱**：`handling_unit_items` 是"当前态投影"，但唯一索引是全局的。若把内容行当历史保留，序列号永远无法重新装箱。必须在服务层规定：拆箱 = DELETE 内容行 + 写 `hu_transactions(unpack)`。

### 2.7 HU 模型细化（基于现有 schema）

| 维度 | 现状 | 说明 |
|---|---|---|
| 唯一性 | `(org_id, hu_no)` | 组织内容器号唯一；跨组织复制结构 |
| 嵌套 | 单父 `parent_hu_id` + 冗余 `root_hu_id`，禁止 DAG | 合箱不改父，另建外层 |
| 内容 | `content_type ∈ {material, packaging, hu}` | material 才能挂 batch/serial；hu 行 qty=0 |
| 状态 | planned/open/sealed/in_transit/shipped/void | 转移由 service 控制，见下 |
| 重量体积 | `gross/tare/net_weight, volume, uom_id` | **录入值，不自动汇总**（H7） |
| 复用 | `is_reusable` + `cycle_no` | 周转箱场景 |
| 事件 | `hu_transactions.txn_type` 12 种（create/pack/unpack/move/consolidate/split/seal/unseal/ship/reverse/reuse/void） | 事件是真相，主档是投影 |
| 与库存 | **不挂余额**；`location_id` 与数量账靠 I1 对齐 | H5 |

**状态机（与 schema transitions 对齐）**：

```
planned ──?──> open ──seal──> sealed ──ship──> in_transit ──receive──> shipped
                 ↑            │  ↑                                          │
                 └──unseal────┘  └──────────────unship──────────────────────┘
open/sealed/in_transit ──void──> void
open/sealed/in_transit ──merge─> void（被合并方）
```

- `sealed → sealed` 允许重复封箱（幂等）。
- `shipped` 不能直接 void，必须先 `unship` 回 `sealed`。
- `void` 终态，`qh` 内容行应清空（服务层）。

### 2.8 对账清单（可直接写成巡检 SQL 思路）

| 对账项 | 期望 | 定位 |
|---|---|---|
| 余额 vs 事务 | `Σ in - Σ out = qty_on_hand`（按六维键） | `inventory_transactions` ↔ `inventory_balances` |
| 预留 vs 余额 | `Σ active reservation.qty_reserved - qty_fulfilled = qty_reserved` | `inventory_reservations` ↔ `inventory_balances` |
| HU vs 余额 | 按库位聚合 HU material ≤ 余额（序列管控物料应相等） | `handling_unit_items` ↔ `inventory_balances` |
| 序列 vs 库位 | `serial.current_location_id` = 所在 HU 的 `location_id`（若在箱内） | `serial_number` ↔ `handling_unit` |
| 批次汇总 | `batches.qty` 若保留，应等于该批次余额合计 | `batches` ↔ `inventory_balances` |
| 在途 | 不出现于余额；等于调拨行未收量 | `transfer_order_line` |

---

## 3. 细化对象设计（可直接落 schema）

### 3.1 ER（主数据 + 基础数据）

```mermaid
erDiagram
    location ||--o{ location : parent
    location_class ||--o{ location : classifies
    work_area ||--o{ work_area_locations : contains
    location ||--o{ work_area_locations : belongs
    location ||--o{ inventory_balance : holds
    item ||--o{ inventory_balance : of
    batch ||--o{ inventory_balance : of
    inventory_transaction }o--|| location : at
    inventory_reservation }o--|| location : at
    lock_code ||--o{ inventory_lock : applied
    inventory_lock }o--o| location : on
    handling_unit }o--|| location : at
    handling_unit ||--o{ handling_unit_item : contains
    handling_unit ||--o{ hu_transaction : moves
    item ||--o{ handling_unit_item : content
    serial_number }o--o| handling_unit_item : packed
    serial_number }o--o| location : current
```

### 3.2 `location` 增字段（P0）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `location_class_id` | integer | 否（bin 建议必填） | 引用 `location_class`；非 bin 恒空 |
| `pick_sequence` | integer | 否 | bin 级覆盖分类默认拣货顺序 |

> 不加容量字段：容量在 `location_class` 上统一维护；个别 bin 的例外（如"这个角落只能放 2 托"）P2 再考虑覆盖表，避免一上来就三张表。

### 3.3 `location_class`（P0，完整字段见 §1.4）

索引：`code` 唯一；`status`；`is_pickable`。

### 3.4 `work_area` / `work_area_locations`（P1）

| 对象 | 字段 |
|---|---|
| `work_area` | `id, code(30, 仓内唯一), name(60), warehouse_id(必填, 引用 location 且 type=warehouse), area_type(pick/putaway/replenish/count/quarantine/line_side/vas/staging), priority(int, 默认 100), status, description` |
| `work_area_locations` | `id, work_area_id, location_id`，唯一键 `(work_area_id, location_id)`，索引 `(location_id)` |

- 成员库位必须与 `work_area` 同仓；禁止 `location.work_area_id` 反向列。
- 产能/成本（`work_center`）属 P2 草案；线边补给扩展既有 `replenishment_policy`，不新建表，见实现规格 §4.10。

### 3.5 `lock_code` / `inventory_lock`（P1）

| 对象 | 字段 |
|---|---|
| `lock_code` | `id, code(30), name(60), lock_scope(org/warehouse/location/hu/item/batch), block_issue(bool), block_receipt(bool), block_count(bool), status` |
| `inventory_lock` | `id, lock_code_id, org_id, item_id(可空), batch_id(可空), location_id(可空), hu_id(可空), serial_id(可空), qty(可空=全部), source_doc_type/id(可空), reason(200), status(active/released), locked_at, released_at, created_by` |

约束：
- 至少一个范围字段非空（item/batch/location/hu/serial）。
- `qty` 为空表示锁该范围全部数量；非空则不得超过可用量。
- 释放是状态迁移，不删除行。

### 3.6 `items` 增字段（见 §2.5）

`batch_tracked`(P0)、`shelf_life_days`(P1)、`abc_class`(P1)、`volume`(P1)。

---

## 4. 校验规则编号（供服务层与测试引用）

| 编号 | 规则 | 错误码建议 |
|---|---|---|
| MD-01 | bin 必须挂 warehouse 或 zone；zone 必须挂 warehouse | `LOC_LEVEL_INVALID` |
| MD-02 | `object_level` = 父级 + 1；根为 1 | `LOC_LEVEL_MISMATCH` |
| MD-03 | 子节点 `org_id` ∈ {父 org_id, 空}（跨组织需白名单） | `LOC_ORG_MISMATCH` |
| MD-04 | 只有 `location_type='bin'` 可挂 `location_class_id` | `LOC_CLASS_ON_NON_BIN` |
| MD-05 | 库存过账目标库位的 `location_class.is_storable` 必须为 true | `LOC_NOT_STORABLE` |
| MD-06 | 收货过账库位必须 `is_receiving=true` | `LOC_NOT_RECEIVING` |
| MD-07 | 拣货源库位必须 `is_pickable=true` | `LOC_NOT_PICKABLE` |
| MD-08 | `hu_policy=required` 的库位禁止散货入库 | `LOC_HU_REQUIRED` |
| MD-09 | 混存校验：物料/批次/状态不得违反 `allow_mixed_*` | `LOC_MIX_FORBIDDEN` |
| MD-10 | 容量校验：`max_hu_count` / `max_weight` / `max_volume` 不得超限 | `LOC_CAPACITY_EXCEEDED` |
| MD-11 | `item.batch_tracked=true` 时，收货/调整必须有 `batch_id` | `BATCH_REQUIRED` |
| MD-12 | `item.serial_tracked=true` 时，数量必须能整除序列号数 | `SERIAL_QTY_MISMATCH` |
| MD-13 | 序列号 `current_location_id` 必须等于所在 HU 的 `location_id` | `SERIAL_LOC_DRIFT`（I2/I5） |
| MD-14 | HU 移动必须伴随同库位对的数量移动 | `HU_MOVE_WITHOUT_TX`（I1） |
| MD-15 | 库存过账到 `inactive` 库位、或存在 active `inventory_lock` 时必须拒绝 | `LOC_NOT_AVAILABLE` |

---

## 5. 迁移与种子清单

| # | 变更 | 类型 | 优先级 |
|---|---|---|---|
| M1 | 新建 `location_classes` 表；`locations.location_class_id/pick_sequence` | 迁移 | P0 |
| M2 | `items.batch_tracked`（默认 false，存量不受影响） | 迁移 | P0 |
| M3 | 种子：6 个默认库位分类（RECEIVING/PICK/RESERVE/STAGING/QUARANTINE/RETURNS） | 种子 | P0 |
| M4 | 新建 `work_areas` / `work_area_locations` | 迁移 | P1 |
| M5 | 新建 `lock_codes` / `inventory_locks` | 迁移 | P1 |
| M6 | `items.shelf_life_days / abc_class / volume` | 迁移 | P1 |
| M7 | 种子：锁码（QUALITY/RECALL/CUSTOMER_HOLD）、移动类型 `STS_OUT/STS_IN` | 种子 | P1 |
| M8 | 服务不变量 I1–I9 + 校验 MD-01–MD-15 | 代码 | P0/P1 |

**存量兼容**：
- `location_class_id` 可空 → 存量 bin 不受影响；新收货校验只对配置了分类的库位生效（灰度），或一次性回填默认分类。
- `items.batch_tracked` 默认 false → 现有物料行为不变。
- 新表不挂自动菜单（`skip_auto_menu` 视需要），先走配置页。

---

## 6. 开放问题

| # | 问题 | 建议 | 影响 |
|---|---|---|---|
| Q1 | 仓库及以下 `org_id` 是否强制 | **不强制**：`location.org_id` 仅作可见范围；混组织由 `allow_mixed_org` 控制 | 库存组织是账的属性，不是库位外键 |
| Q2 | 是否补 `item.batch_tracked` | **补** | 不补则余额键无法稳定 |
| Q3 | `batches.qty` 保留还是废弃 | 降级为只读投影 | 否则永远两套数量 |
| Q4 | 收货待检是否支持 | P1 补 `STS_*` 移动类型 | 不支持则质检只能线下 |
| Q5 | 是否允许散货（不装箱） | 允许（`hu_policy=optional/forbidden` 的库位） | 否则小件仓无法用 |
| Q6 | `object_level` 上限 8 vs `max_depth` 10 | 统一为 8 | 文档不一致 |
| Q7 | 序列号是否允许脱离 HU 存在 | 允许（散序列），但 `current_location_id` 必须同步 | 强绑会卡住小件 |
| Q8 | 容积校验是否值得做 | 补 `item.volume` 后再做 | 无体积字段时只能校验重量/箱数 |
| Q9 | 是否引入虚拟 HU | **不引入**；用 `hu_policy` 三态替代，虚拟 HU 仅迁移占位 | 见 [HU 与散货共存决策](file:///d:/filework/excel-to-diagram/docs/specs/research-hu-count-reservation-policy-2026-11-24.md) |

---

## 7. 与综合设计的关系

| 综合设计中的对象 | 本文的细化 |
|---|---|
| `location_class` | §1.4 完整字段 + §3.3 |
| `work_area` / `work_area_locations` | §1.3 辨析 + §3.4 |
| `lock_code` / `inventory_lock` | §3.5 |
| 库存模型 / HU | §2 四本账 + I1–I9 + 对账清单 |
| `task` 中的源/目标库位 | 依赖 MD-05–MD-10 的库位校验 |
| 盘点 | `posting_block` 与 `inventory_lock` 的分工（§1.5） |

---

## 8. 外部产品校准（D365 / Manhattan / Blue Yonder / FLUX）

详见 [其他头部 WMS 补充研究](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-other-vendors-2026-11-23.md)。三家产品的"库位档案三件套"与本文结构同构，增量集中在以下 9 项：

| # | 增量 | 落点 | 优先级 |
|---|---|---|---|
| S1 | 库位命名模板（分段/长度/分隔符，按模板建 bin） | 新对象 `location_format` | P1 |
| S2 | 库位校验位（RF 回扫确认） | `location.check_digit` | P1 |
| S3 | 负库存开关（默认禁止，且与必须挂箱互斥） | `location_class.allow_negative` | P0（策略） |
| S4 | 多货主混放控制 | `location_class.prevent_multiple_owners` | P1 |
| S5 | 是否参与循环盘点 | `location_class.cycle_count_enabled` | P1 |
| S6 | 容器类型主数据（尺寸/自重/容积/可堆叠） | 新对象 `container_type` + `location_class.allowed_container_type_group` | P1 |
| S7 | 容积算法（可用尺寸 vs 固定容积） | `location_class` 增 `storage_uom_id / usable_h·w·d / usable_volume / volumetric_method` | P1 |
| S8 | 补货超容策略（数量/百分比阈值） | `replenishment_policy` 增 `exceed_capacity / overflow_*` | P1 |
| S9 | 库位指令作用域（单品/多品/单订单/全部）与数量区间、取整、允许拆分 | `strategy_sequence.apply_scope` + 行字段 | P1 |

批次侧新增一条：**批次处置码**（可用/不可用 + 分流程锁定）不新建对象，复用到 `lock_code`（`scope=batch` + `block_planning/block_reservation/block_pick/block_ship`），与 §3.5 合并。

新增校验：MD-16 禁止负库存；MD-17 多货主混放；MD-18 循环盘点范围；MD-19 容器类型允许组；MD-20 容积校验。
