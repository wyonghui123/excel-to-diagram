# 包装规格（pack_spec / pack_spec_line）细化规格

> 依据：任务册 B5（P2 主数据册，登记不实现）、SOT-E26、[research-pack-spec-vendors-2026-11-26.md](file:///d:/filework/excel-to-diagram/docs/specs/research-pack-spec-vendors-2026-11-26.md)。
> 状态：**已落地（2026-11-27）**。`pack_spec` / `pack_spec_line` 已建表，装箱在 `_confirm_pack` 实现（见 §7）。归属**主数据册**，作业层册不建。
> 关联：`container_type`（已建，主数据 P1）、`uom_conversion`（已建）、`handling_unit`（已建）、`wms_pack`（作业层 B3 已交付，P2 引用本 spec）。

---

## 0. 结论摘要

1. `pack_spec` = 包装**层级规格**（「层级 × 数量 × 容器类型」），唯一权威是 `pack_spec_line`（SOT-E26）。
2. **复用不重建**：`container_type`（容器物理规格）已建，`pack_spec_line` 只引用 `container_type_id`；`handling_unit`（实物容器）是运行时实例，`pack_spec` 是配置模板。
3. **混装约束是独立维度**（D365 补的坑）：`pack_spec.mixing_constraint`（哪些字段值变化即换箱），原 B5 未覆盖。
4. **3D 装箱归 P3**：P2 只做确定性装箱（按层级×数量×容器），`optimized_3d` 登记 P3。
5. 唯一权威边界：**`pack_spec_line.qty_per_parent`（装箱）≠ `uom_conversion.factor`（账务换算）**，二者不得互相推导（SOT-E26 展开，见 §4）。

---

## 1. 边界与归属

| 项 | 口径 |
|---|---|
| 归属 | 主数据册 P2（任务册 B5）；作业层册只登记 |
| 复用 | `container_type`（物理容器规格）、`uom_conversion`（交易单位换算）、`handling_unit`（实物容器）均已建 |
| 不建 | `container_group`（D365 的选箱顺序，P2 用 `pack_spec_line.level` 序列内联表达，暂不单建）；3D 装箱引擎 |
| 触发 | `wms_pack` 任务（作业层 B3）P2 引用 `pack_spec` 执行装箱，产出 `handling_unit` |

---

## 2. 对象定义（P2）

### 2.1 `pack_spec`（包装规格头）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | PK |
| `code` | string(40) | 是 | 规格编码，唯一（如 `PKG_STD_PALLET`） |
| `name` | string(120) | 是 | 名称 |
| `item_id` | integer | 否 | 适用物料（空 = 通用规格，如「标准托盘规格」） |
| `status` | string(20) | 是 | `draft / active / inactive` |
| `mixing_constraint` | json | 否 | 混装约束：值变化即换箱的字段维度，如 `["customer_id","batch_id"]`；空 = 不限制 |
| `remark` | string(255) | 否 | 备注 |

### 2.2 `pack_spec_line`（包装层级行）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | PK |
| `pack_spec_id` | integer | 是 | 所属规格 |
| `level` | integer | 是 | 层级序号（1 = 最内层物品，向外递增） |
| `parent_level` | integer | 否 | 父层级（嵌套；`level=1` 为空） |
| `container_type_id` | integer | 否 | 该层容器类型（引用 `container_type`；`level=1` 为空 = 物品本身非容器） |
| `uom_id` | integer | 是 | 该层计量单位 |
| `qty_per_parent` | number | 是 | 每个父层容器装多少本级单位（如 12 件/箱、50 箱/托）；`level=1` 恒 1 |

**示例**（标准托盘规格）：`level=1` 物品（uom=EA，qty=1）→ `level=2` 纸箱（container_type=CTN_S，uom=CASE，qty_per_parent=12）→ `level=3` 托盘（container_type=PLT_1200，uom=PAL，qty_per_parent=50）。

**唯一键**：`(pack_spec_id, level)`；索引 `(container_type_id)`、`(item_id)`。

---

## 3. 与现有对象关系（权威分工）

| 对象 | 权威 | pack_spec 关系 |
|---|---|---|
| `container_type` | 容器**物理规格**（尺寸/承重/容积） | `pack_spec_line.container_type_id` 只引用，**不复制尺寸/承重** |
| `uom_conversion` | **交易单位换算**（账务） | 不引用；与 `qty_per_parent` 语义分离（§4.1） |
| `handling_unit` | **实物容器**（运行时实例：hu_no/location/status） | `wms_pack` 按 spec 装箱产出 HU，spec 自身无实例状态 |
| `wms_pack` | 作业动作（B3） | P2 引用 `pack_spec` 执行装箱，结果落 `handling_unit` + `task_events` |

---

## 4. 单一事实审视（SOT-E26 展开）

### 4.1 核心冲突：「几件一箱」双源

| 源 | 语义 | 消费方 | 权威 |
|---|---|---|---|
| `pack_spec_line.qty_per_parent` | **物理装箱层级**（12 件装 1 箱） | 装箱作业（`wms_pack`） | ✅ 装箱唯一权威 |
| `uom_conversion.factor` | **交易单位换算**（1 箱 = 12 件，账务） | 过账 / 库存 UOM 换算 | ✅ 换算唯一权威 |

**裁定**：二者**不得互相推导**（SOT-E26）。`wms_pack` 装箱读 `pack_spec_line.qty_per_parent`，过账换算读 `uom_conversion.factor`。若二者同时配置且数值冲突，**运行时告警不静默覆盖**（由作业确认入口校验，`PACK_SPEC_UOM_MISMATCH`）。

### 4.2 其余裁定

| 事实 | 唯一权威 | 派生/引用 | 禁止 |
|---|---|---|---|
| 容器物理规格 | `container_type` | `pack_spec_line.container_type_id` 引用 | `pack_spec` 复制尺寸/承重 |
| 实物容器 | `handling_unit` | `wms_pack` 产出 | `pack_spec` 存容器实例状态 |
| 包装层级 | `pack_spec_line`（level + qty_per_parent） | 无 | `uom_conversion` 推导层级 |
| 混装约束 | `pack_spec.mixing_constraint` | `wms_pack` 装箱时换箱依据 | 装箱代码内硬编码 |

### 4.3 需回写主规格

- SOT-E26 原文「`pack_spec_line`（主数据：层级×数量×容器）」已覆盖；本 spec 补「混装约束」维度与「qty_per_parent vs factor」的双源裁定，P2 落地时回写 SOT-E26 一句话。

---

## 5. 迁移位次与装箱服务（P2）

**已建表（2026-11-26）**：`pack_spec.yaml` + `pack_spec_line.yaml`（schema_lint 全绿）。

1. ✅ `meta/schemas/pack_spec.yaml` + `pack_spec_line.yaml`（主数据册）。
2. ✅ 枚举 `pack_spec_status` = `draft / active / inactive`。
3. ✅ `wms_pack` 装箱服务（见 §5.1，已落地 2026-11-27：`WorkExecutionService._confirm_pack` + `v382` 迁 result_profile + `test_pack_spec_execution.py`）。

### 5.1 装箱服务设计（wms_pack 按 spec 装箱，P2）

**关联方式**：`wms_pack` 任务创建时 `task.inputs.pack_spec_id` 引用 `pack_spec`（配置引用，非物理事实，符合 SOT-E4；空 = 无装箱，保持现有 `result_profile='none'` 行为）。

**装箱算法**（确定性、从内到外、向上取整）：
- level 1（物品）不产 HU（物品非容器）；
- level k（k≥2）容器数量 = ceil(qty / Π(qty_per_parent[2..k]))；
- 示例：qty=120 件，level2=12 件/箱 → 10 箱；level3=50 箱/托 → 1 托。

**HU 嵌套创建**：按层级建 `handling_unit`（level2 箱 → level3 托父子嵌套），`container_type_id` 取自 `pack_spec_line`。

**qty_per_parent 校验**：装箱读 `pack_spec_line.qty_per_parent`，账务换算读 `uom_conversion.factor`；同「几件一箱」两处冲突 → `PACK_SPEC_UOM_MISMATCH` 告警，不静默覆盖（SOT-E26）。

**混装约束**：`mixing_constraint` 声明字段（如 customer_id），装箱时同容器该字段值必须一致，值变化即换新容器（对应 D365 mixing constraints）。

---

## 6. 验收（P2 落地时）

| # | 验收 |
|---|---|
| 1 | `pack_spec_line` 层级唯一键 `(pack_spec_id, level)`；`container_type_id` 引用存在性校验 |
| 2 | `wms_pack` 按 spec 装箱产出嵌套 `handling_unit`（12 件/箱 → 50 箱/托） |
| 3 | `qty_per_parent` 与 `uom_conversion.factor` 冲突 → `PACK_SPEC_UOM_MISMATCH` 告警，不静默覆盖 |
| 4 | `pack_spec` 不复制 `container_type` 尺寸/承重（schema_lint 无冗余字段） |
| 5 | 混装约束生效：`mixing_constraint=['customer_id']` 时不同客户不共箱 |
| 6 | `optimized_3d` 无落点（P3 登记），P2 装箱确定性、可重算 |

---

## 7. 本阶段产出

- [x] 头部产品研究：[research-pack-spec-vendors-2026-11-26.md](file:///d:/filework/excel-to-diagram/docs/specs/research-pack-spec-vendors-2026-11-26.md)。
- [x] 本 spec：对象字段 / 权威分工 / 单一事实审视（SOT-E26 展开）/ 迁移位次。
- [x] 建表（2026-11-26）：`pack_spec.yaml` + `pack_spec_line.yaml`（schema_lint 全绿）。
- [x] 装箱服务（2026-11-27）：`_confirm_pack` 按 spec 产出嵌套 `handling_unit` + `PACK_SPEC_UOM_MISMATCH` 告警 + 混装约束 + 测试（见 §5.1 / §6）。
