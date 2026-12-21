# 运输域（TM）规则模型 —— 对象/流程审视与实现方案（v2 细化）

> 关联：
> - `docs/specs/spec-production-operations-rule-model-2026-11-28.md`（已验证的「RULES 单一来源 + 参数分档 + 留痕」范式，本方案直接复用）
> - `docs/specs/spec-wms-transport-execution-c1-c6-2026-11-25.md`（C1-C6 预约/交接/发运链路）
> - `docs/specs/spec-transport-foundation-p1-2026-11-24.md`（运输主数据 / 运价复用定价引擎）
> - 对标研究：`research-sap-tm-2026-11-24.md`、`research-fusion-tms-2026-11-24.md`、`research-tms-leaders-p1-2026-11-24.md`、`research-transport-execution-vendors-2026-11-24.md`、`research-wm-oracle-2026-11-23.md`
> - 改造对象：`transport_appointment_service.py` / `transport_execution_service.py` / `shipment_service.py` / `transfer_shipment_service.py` / `guard_registry.py`
>
> **版本说明**：v1 为对标驱动；v2 逐条核对代码与 `meta/schemas` 后修正 11 处事实偏差（§0.2），并按「有无数据载体」重排分期。行号基于 2026-11-28 快照，实施时以方法名为准。

---

## 0. 契约摘要

| 项 | 约定 |
|---|---|
| 目标 | 运输域（主数据 / 预约 / 执行 / 交接 / 发运 / 结算）纳入与生产域同构的「RULES 单一来源 + 参数分档 + 留痕」 |
| 前置 | **P0：先完成规则码入册 + 参数落库 + 组织维度解析 + 测试基座**，否则接线会产出第二份默认值与裸错误码 |
| 不改 | 表结构（DDL）、`transport_*.yaml`、库存/发运事务语义、`rule_traces.decision` 枚举、**各域既有错误类** |
| 新增规则码 | **34 个**判定类（P1 8 / P2 13 / P3 13，见 §3.3）；入参/格式校验类不入册 |
| 新增参数码 | **15 个**，定义与默认值只写 `asset_rule_params.PARAMETERS`；**P0 只播种 P1/P2 消费的 7 个**，其余 8 个随 P3 落地 |
| 决策值域 | 保持 `allow / block / override / skip`；「需审批」用 `override` + 审批任务表达，不新增枚举 |
| 软约束/罚分 | 头部产品的「软约束 + 惩罚系数」**不在本期实现**（需扩 `RULES` 结构与 trace 载体），列 P3 设计项，**不预先登记参数** |
| 默认值 | 新增开关默认 `off` / 维持现状，上线零行为突变 |
| 迁移编号 | `v400`（目录已有 `v398` 双号：`v398__production_rule_parameters_seed.py` 与 `v398__subcontract_schema_columns.py`） |
| 测试入口 | `python d:\filework\test.py --file <绝对路径>`（禁 pytest，铁律 L1） |

---

## 0.1 单一事实矩阵（审视结论）

| 事实域 | 唯一真源（代码） | 当前违反 | 收敛阶段 |
|---|---|---|---|
| 规则码 | `asset_rule_codes.RULES` | TM 四服务 ~30 个裸错误码 + 9 条 guard，零入册 | P0-1 |
| 规则键格式 | `meta/core/rule_keys.py` | TM 无规则键 | P0-1 |
| 判定值域 | `rule_trace.DECISIONS` + `decision_for` | TM 无 trace、无 severity 映射 | P1 |
| 参数默认值 | `asset_rule_params.PARAMETERS` + `typed_default` | 仅 `transfer_over_ship_percent` 一个散装参数（`transfer_order_service.TOLERANCE_SHIP_PARAM`） | P0-2 |
| 参数可配置性 | `control_parameter_defs`（迁移播种） | TM 参数无迁移则用户不可配 | P0-2 |
| 组织维度 | `work_order_dims.dims_for_work_order`（生产域） | TM 无 `dims_for_shipment` | P0-3 |
| 状态词 | 各服务常量（`TRANSITIONS` / `STATUS_*`） | 无共享模块；`shipment` 与 `transfer_shipment` 各自一套 | P1（只登记，不强拆） |
| 数量口径 | `shipment_delivery_line.qty` / `transfer_shipment_delivery_line.qty` 事实行 | `billed_qty` 与 `qty` 易混用；**无签收数量列** | P3（需 DDL） |

**结论**：TM 是「规则孤岛」——所有判定硬编码且无留痕，横向审计（谁在什么参数下被放行/拦截）不可得。先补 P0 基座，再按「有无数据载体」排序接线。

---

## 0.2 v1 → v2 事实修正（直接影响分期与接线）

| # | v1 说法 | 代码事实（2026-11-28） | 修正后处置 |
|---|---|---|---|
| 1 | 交接差异容差可 P2 落地 | `transport_handovers` 只有 `discrepancy_code`，**无任何数量/差异量列** | 规则无法落地 → P3 + 建列 |
| 2 | 签收差异容差可 P2 落地 | `shipment_delivery_line` 只有 `qty` / `billed_qty`，**无签收/实收数量列** | P3 + 建列 |
| 3 | 组合不相容 / 温控匹配 P2 | `item`、`shipment*`、`resource` **均无危险品/温控字段**（全仓仅 `incoterm.insurance_cover`） | P3 + 主数据扩展（**2026-12-18 TM 主数据 followup 校准（MD-T7）**：既有 `dangerous_goods` + `items.storage_condition_id → storage_conditions`，不重复建列） |
| 4 | 承运商保险过期 P2 | `carrier` 表**无保险/资质有效期字段** | P3 + 建列 |
| 5 | `TM_APPOINTMENT_DUPLICATE` = 同单证+交接类型重复 | 现状 `APPOINTMENT_NO_DUPLICATE` 只校验 **`appointment_no` 唯一**（yaml 唯一索引 `uq_transport_appointments_no`） | 拆为两码：`_DUPLICATE`(P1，预约号) + `_DOC_DUPLICATED`(P2，同单证) |
| 6 | 封条要求「非外协装车」 | 现状 `record_handover`：`carrier_ownership='external'` 且 `seal_no` 为空才拦截（外协更严） | 文案纠正为「外协装车必须封条」 |
| 7 | 门容量用门资源容量 | `resources` 只有 `capacity_per_day` / `capacity_units`（UOM 计量，**不是时段预约数**） | P2 只做「同时段并行预约数上限」参数；日容量对账另立 P3 |
| 8 | 最低收费无数据载体 | `rate_type` 已有 `lower_limit` / `upper_limit` / `mandatory` / `lookup_sequence_id`；`pricing_service` 已读取上下限 | G8 三码**数据就绪**，P3 接线（缺的只是运费单入口）（**2026-12-18 TM 主数据 followup 校准（MD-T5）**：最低收费唯一真源为 `RT_MIN_FREIGHT` 记录；`lower_limit/upper_limit` 不作第二套最低收费） |
| 9 | 组织维度「优先取单证 org_id」 | 仅 `transport_appointments.org_id` 存在；`shipment` / `transfer_shipment` / `transport_handovers` **均无 org_id** | 解析链按 §5 修正；`carrier` 维度也只有 `carrier_name` 文本，无 `carrier_party_id` |
| 10 | G10「guard 入册 8 码」 | `GuardResult.fail(message, field_name, rule='')` 支持 `rule`，但 9 条 TM guard **全部用默认 `GUARD_VIOLATION`** | 改 `rule=` 属**错误响应行为变更** → 列为待决 D3，P2 且需前端文案映射 |
| 11 | 迁移编号「当前最大 +1」 | 存在 `v398` 双号冲突 | 固定 `v400`，并在 P0-2 验收中加「编号唯一性」检查 |

---

## 1. 对象与流程盘点（列级事实）

| 环节 | 表（`meta/schemas`） | 关键列（与本方案相关） | 服务入口 | 现有规则（精确码） | 缺口 |
|---|---|---|---|---|---|
| 主数据 | `carrier` / `carrier_external_code` / `carrier_transport_mode` / `transport_lane` / `transport_service` / `transport_mode` | `carrier` 无资质/保险列；`carrier_external_code.is_primary` | `meta/core/guard_registry.py`（9 条 `@register`） | `GUARD_VIOLATION`（全部共用）；`GUARD_CONSUMED_EXCEEDED` | 无逐 guard 规则码、无 trace |
| 预约 | `transport_appointments` | `appointment_no`(唯一)、`doc_ref_type/doc_ref_id`、`handover_type`、`dock_resource_id`、`scheduled_start_at`、`scheduled_end_at`(可空)、`status`、`org_id` | `transport_appointment_service.py`：`create` L79 / `confirm` / `check_in` / `complete` / `cancel` / `reschedule` L151 / `change_dock` L174 / `_apply` L201 | `APPOINTMENT_STATUS_INVALID`、`_TIME_INVALID`、`_NO_DUPLICATE`、`_FIELD_REQUIRED`、`_HANDOVER_TYPE_INVALID`、`_CANCEL_REASON_REQUIRED` | **无时段冲突、无容量、无同单证重复校验**；索引 `idx_appointments_dock_time(dock_resource_id, scheduled_start_at)` 已存在可复用 |
| 执行 / 交接 | `transport_handovers` | `doc_ref_type/doc_ref_id`、`handover_type`、`seq`、`appointment_id`、`actual_*`、`seal_no`、`discrepancy_code`、**无数量列** | `transport_execution_service.py`：`assert_load_allowed` L107 / `record_handover` L125 / `reconcile_handovers` L199 | `HANDOVER_*` 5 码、`LOAD_STAGE_INCOMPLETE`、`LOAD_SEAL_REQUIRED`、`HANDOVER_DISCREPANCY_INVALID`、`PUTAWAY_*`、`TRIP_*` | 无差异数量载体、无差异容差 |
| 发运（销售） | `shipment` / `shipment_delivery_line` | `delivery_no`、`order_id`、`ship_from_location_id`、`carrier_name`(文本)、`status`；行 `qty` / `billed_qty` | `shipment_service.py`：`create_shipment` L171 / `release` / `stage` / `ship_confirm` L287 / `_assert_not_exceed` L1440 | `DN_*` 约 12 码（`DN_STATE_INVALID`、`DN_QTY_EXCEED`、`DN_EMPTY`、`DN_SCHEDULE_INVALID`…） | 超发是**硬拦**、无容差；无签收数量 |
| 发运（调拨） | `transfer_shipment` / `transfer_shipment_delivery_line` | `shipment_no`、`transfer_order_id`、`carrier_name`、`status`(draft/posted/cancelled) | `transfer_shipment_service.py`：create / post（L279 状态校验）/ `TRS_*` | `TRS_STATE_INVALID`、`TRS_SHIP_QTY_EXCEEDED` L217、`TRS_ORDER_NOT_RELEASED`… 共 6 码 | 超发容差在**上游调拨单**（`transfer_over_ship_percent`），本服务硬拦 |
| 运价 | `rate_table` / `rate_record` / `rate_type` | `rate_record.priority`、`rate_type.lower_limit/upper_limit/mandatory/lookup_sequence_id`、`rate_class` | `pricing_service.py`（通用定价引擎，运输复用） | 无规则码；上下限已读取 | 无运费单/结算单，运费审计无入口 |
| 结算 | **无 `freight_order` / `freight_settlement` 表** | — | 无 | — | 空白（仅 seeds 费率声明） |

**三个结构性缺口**（对标后确认）：
1. **组合不相容**（危险品×配载、温控×货类）：无货类/温控主数据，规则无处附着。
2. **资源冲突**（月台时段重叠、门容量、锁门）：预约表有 `org_id` 与 dock/time 索引，但零校验逻辑。
3. **金额侧容差**（三单匹配、金额/重量容差）：无运费单载体；`rate_type` 上下限是唯一可用锚点。

---

## 2. 分档语义

### 2.1 四类运行模式（复用生产域）

| 模式 | 判定结果 | 留痕 decision | 行为 |
|---|---|---|---|
| `off` | 不判定 | 不写 | 维持现状 |
| `warn` | 记录并放行 | `override` | 判定点内联 `trace_code` |
| `warn + approval_required` | 需审批放行 | `override` | 落 trace + 创建审批任务；审批通过前阻断入账 |
| `block` | 拒绝对应动作 | `block` | 抛既有域错误类（`code`/`rule` = 入册码）；事务回滚后补写轨迹 |

> **不新增 `decision` 值**：`rule_traces.decision` 有 CHECK 约束（`allow/block/override/skip`），新增 `approval` 需改 YAML+DDL，本方案禁止。

### 2.2 软约束（P3，仅立设计不实施）

头部产品的软约束 + 惩罚系数（SAP VSR `research-sap-tm:193`〔中〕；OTM Planning Parameter Set `research-fusion-tms:245-249`〔高〕）用于装载优化与承运商选择。本平台 `RULES` 无 `penalty_weight` 字段、`rule_traces` 无罚分列，落地需扩结构 + 迁移。因此：
- P3 之前，软约束一律降级为 `warn`（只留痕，不参与优化打分）；
- P3 时单独出「罚分模型」评审，**不在 `PARAMETERS` 预登记 `penalty_weight`**（避免死参数）。

---

## 3. 规则码总表

### 3.0 登记契约（每个入册码必须填全）

| 字段 | 口径 |
|---|---|
| `code` | `TM_*` 常量，定义在 `asset_rule_codes.py` |
| `rule_key` | 只经 `rule_keys` helper 生成；来源按 §3.1 分配 |
| `severity` | `block` / `warn`；`warn` 由 `decision_for` 映射为 `override` |
| `message` | **逐字对齐现有文案**（前端只换码不换文案，见 §10） |
| `object_type` | 与表名一致：`transport_appointment` / `transport_handover` / `shipment` / `transfer_shipment` / 主数据 BO id |
| 接线点 | 具体到「文件 + 方法」，见 §6.4 |

### 3.1 规则键来源分配（禁止一律塞 `state_machine`）

`rule_scenarios.SOURCE_ORDER` 已登记来源：`bo_yaml / doc_flow / approval / control_parameter / line_type / state_machine / numbering / validation / notification / integration / reverse_contract`；另注册场景来源 `sourcing`。

| 规则族 | 来源 | 生成式 |
|---|---|---|
| 状态迁移 | `state_machine` | `state_machine_key('transport_appointment' / 'shipment' / 'transfer_shipment' / 'transport_handover')` |
| 参数驱动（容差/开关） | `control_parameter` | `control_parameter_key(PARAM_TM_*)` |
| 主数据 guard | `bo_yaml`（`validation` 的载体） | `bo_yaml_key('<bo_id>', '<guard_name>')` |
| 承运商资质/配额 | `sourcing` | `sourcing_key('carrier_eligibility' / 'carrier_business_share')` |
| 费率/单证结构性规则 | `bo_yaml` | `bo_yaml_key('rate_type', ...)` / `bo_yaml_key('shipment', ...)` |

> `bo_yaml_key` 的 `bo_id` 以对应 schema 的 BO id 为准（`carrier.yaml` / `transport_lane.yaml` / `transport_service.yaml` / `rate_type.yaml` / `shipment.yaml`）。

### 3.2 G1 状态机类（severity=block）

| 码 | 触发条件 | 现状位置 | 阶段 |
|---|---|---|---|
| `TM_APPOINTMENT_STATE_INVALID` | 迁移不在 `requested→confirmed→checked_in→completed`、`requested/confirmed/checked_in→cancelled` | `transport_appointment_service._apply` L201 / `_assert_editable` L224 | P1 |
| `TM_HANDOVER_SEQ_INVALID` | `seq < 1`（现状）；连续性校验为**新增**，见 D4 | `transport_execution_service.record_handover` L140 | P1 |
| `TM_SHIPMENT_STATE_INVALID` | 发运单状态迁移非法 | `shipment_service` `DN_STATE_INVALID`（15 处） | P2 |
| `TM_TRANSFER_STATE_INVALID` | 非 `draft→posted/cancelled` | `transfer_shipment_service` `TRS_STATE_INVALID` L282 | P2 |

### 3.3 G2 预约资源类（本期最大缺口）

| 码 | 默认 | 触发条件 | 现状 | 阶段 |
|---|---|---|---|---|
| `TM_APPOINTMENT_TIME_INVALID` | block | `scheduled_end_at < scheduled_start_at`（现状是严格小于，等长窗口放行，见 D1） | `create` L97 / `reschedule` L160 | P1 |
| `TM_APPOINTMENT_DUPLICATE` | block | `appointment_no` 已存在 | `create` L102 | P1 |
| `TM_APPOINTMENT_WINDOW_CONFLICT` | 按 `appointment_conflict_mode`（默认 off） | 同 `dock_resource_id` 且时段重叠，且状态 ∈ `requested/confirmed/checked_in` | **无实现** | P1 |
| `TM_APPOINTMENT_DOC_DUPLICATED` | 按 `appointment_conflict_mode` | 同 `doc_ref_type + doc_ref_id + handover_type` 已有非取消预约 | **无实现** | P2 |
| `TM_DOCK_CAPACITY_EXCEEDED` | 按 `dock_capacity_mode`（默认 off） | 时段内并行预约数 > `dock_capacity_per_slot` | **无实现** | P2 |

**时段重叠判定（含可空结束时间）**：

```
重叠 ⇔ A.start < COALESCE(B.end, B.start) + window
      AND B.start < COALESCE(A.end, A.start) + window
```
- `end_at` 为空视为「单点预约」（即刻占用 `start_at`），与 `_TIME_INVALID` 现状一致；
- `window_minutes` 前后各放宽 N 分钟，避免相邻预约误判；
- 查询走 `idx_appointments_dock_time(dock_resource_id, scheduled_start_at)`，只取 `status IN ('requested','confirmed','checked_in')` 且 `id <> 自身`。

### 3.4 G3 装载 / 交接类

| 码 | 默认 | 触发条件 | 现状 | 阶段 |
|---|---|---|---|---|
| `TM_LOAD_STAGE_INCOMPLETE` | block | 集货/装车阶段未完成即装车 | `assert_load_allowed` L107 / `LOAD_STAGE_INCOMPLETE` | P1 |
| `TM_LOAD_SEAL_REQUIRED` | 按 `seal_required`（默认 true，维持现状） | **外协**装车（`carrier_ownership='external'`）缺 `seal_no` | `record_handover` L155 | P1 |
| `TM_HANDOVER_DISCREPANCY_INVALID` | 按 `discrepancy_reason_required`（默认 true） | `discrepancy_code` 非空但不在字典（现状）；「有差异必须填码」需数量载体，见 §7 | `record_handover` L162 / `_assert_discrepancy_code` | P1（仅字典校验） |
| `TM_HANDOVER_DISCREPANCY_TOLERANCE` | 按 `discrepancy_tolerance_pct` | 交接差异量超容差 | **无数据载体** | P3（需建列） |

### 3.5 G4 组合不相容类（P3：需主数据扩展）

| 码 | 默认 | 触发条件 | 对标证据 |
|---|---|---|---|
| `TM_LOAD_INCOMPATIBLE` | 按 `incompatibility_enforced`（默认 false） | 同载具/同车存在不相容货类对（危险品混装、混存限制） | SAP:175〔中〕/ WM:116〔高〕 |
| `TM_TEMP_CONTROL_MISMATCH` | block | 温控要求与载具/线路温控能力不匹配 | OTM:102〔高〕 |

> 前置缺失：货类无危险品标识、`resource` 无温控能力字段 → 归入 §7 数据载体缺口。

### 3.6 G5 寻源 / 配额类（P3）

| 码 | 默认 | 触发条件 | 对标证据 |
|---|---|---|---|
| `TM_CARRIER_NOT_ELIGIBLE` | block | 承运商保险过期/资质缺失仍被选中 | L:57〔高〕 |
| `TM_REBID_THRESHOLD_EXCEEDED` | 按 `rebid_max_attempts`（0=不限） | 再招标次数超阈值；`rebid_auto_fallback=true` 时改投次优 | OTM:164〔高〕 |
| `TM_QUOTA_SHARE_DEVIATION` | warn | 实际分配偏离 Business Share 超阈值 | SAP:105,195〔中〕 |

> `rule_key` 走 `sourcing_key`；资质/保险载体 = 新建 `carrier_qualification` 子表，**不给 `carrier` 加列**（§7-3）。

### 3.7 G6 数量 / 金额容差类

| 码 | 默认 | 触发条件 | 现状 | 阶段 |
|---|---|---|---|---|
| `TM_SHIP_QTY_OVER_TOLERANCE` | 按 `ship_over_tolerance_pct`（默认 0） | 发运量超剩余可交付量 × (1+pct/100) | `shipment._assert_not_exceed` L1440 **硬拦**；`transfer_over_ship_percent` 在上游调拨单**软放行** | P2 |
| `TM_POD_QTY_DIFF_TOLERANCE` | 按 `pod_diff_tolerance_pct`（默认 0） | 签收数量与发运数量差异超容差 | **无签收数量列** | P3（需建列） |
| `TM_FREIGHT_AMOUNT_TOLERANCE` | 按 `freight_amount_tolerance_pct` / `_abs` | 运费单金额偏离合同费率超容差（任一超限） | **无运费单表** | P3（需建表） |

**超发统一方案（P2）**：
1. `_assert_not_exceed` 由 `@staticmethod` 改为实例方法（需读参数）；
2. 允许上限 = `remaining × (1 + pct/100)`，两处调用（L351、L1435）统一；
3. `transfer_over_ship_percent` **迁入** `asset.transport.ship_over_tolerance_pct`：v400 复制现有 `control_parameter_values` 行 → 停用旧 def → `transfer_order_service` 改读新参数（见 D2）；
4. 默认 `0` 时与现状逐字节一致（`pct=0` ⇒ 上限 = remaining）。

### 3.8 G7 变更重算类（P3）

| 码 | 默认 | 触发条件 | 对标证据 |
|---|---|---|---|
| `TM_CHANGE_REPLAN_REQUIRED` | 按 `change_replan_mode`（默认 off） | 已计划单证的关键字段（数量/目的地/时间窗）变更后未重跑计划 | SAP:164 / OTM:317〔中/高〕 |

### 3.9 G8 计费顺序类（P3：数据已就绪，缺运费单入口）

| 码 | 默认 | 触发条件 | 可用载体 |
|---|---|---|---|
| `TM_RATE_SEQUENCE_INVALID` | block | 百分比型附加费排在基价之前（`rate_class` + `lookup_sequence_id` 语义非法） | `rate_type.rate_class` / `lookup_sequence_id` |
| `TM_MIN_CHARGE_VIOLATED` | warn | 计算金额低于 `rate_type.lower_limit` 且未按最低收费取值 | `rate_type.lower_limit`（`pricing_service` 已读取）（**2026-12-18 TM 主数据 followup 校准（MD-T5）**：最低收费真源改为 `RT_MIN_FREIGHT` 记录与 `TransportPricingService` 比对；`lower_limit/upper_limit` 不作第二套最低收费） |
| `TM_RATE_MISSING` | block | 合同/线路/方式无适用 `rate_record` | `pricing_service` 查找结果为空 |

### 3.10 G9 单证合规类（P3）

| 码 | 默认 | 触发条件 | 对标证据 |
|---|---|---|---|
| `TM_DOC_NOT_PRINTABLE` | block（阻断打印，不阻断过账） | 危险品/温控单证校验失败（ADR/IATA/IMDG 缺项） | OTM:162〔高〕 |

### 3.11 G10 主数据单点校验（P2，行为可变，见 D3）

| 码 | guard name | 现有文案（`GuardResult.fail` 第二参前） |
|---|---|---|
| `TM_CARRIER_PARTY_INVALID` | `carrier_party_is_organization` | 承运商 party 必须为组织 |
| `TM_CARRIER_EXTERNAL_CODE_PRIMARY` | `carrier_external_code_primary` | 主标识冲突 |
| `TM_CARRIER_SCAC_DUPLICATE` | `carrier_scac_unique` | SCAC 已存在 |
| `TM_CARRIER_MODE_UNSUPPORTED` | `carrier_transport_mode_supported` | 承运商未声明该运输方式 |
| `TM_LANE_ENDPOINT_INVALID` | `transport_lane_endpoints_valid` + `transport_lane_endpoint_code_exists` | 端点层级/编码非法 |
| `TM_LANE_MODE_MISMATCH` | `transport_lane_service_mode_matches` | 线路服务与运输方式不匹配 |
| `TM_LANE_DUPLICATE` | `transport_lane_no_duplicate` | 线路重复 |
| `TM_SERVICE_TRANSIT_INVALID` | `transport_service_transit_valid` | 时效服务 transit 值非法 |

> 9 条 guard 对应 8 个码（两条端点 guard 合并）。改法：`GuardResult.fail(msg, field, rule=TM_XXX)`，**校验时机与文案不变**，只把 `rule` 从 `GUARD_VIOLATION` 细化为入册码。

### 3.12 阶段汇总

| 阶段 | 数量 | 码 |
|---|---|---|
| P1 | 8 | G1 2 + G2 3 + G3 3 |
| P2 | 13 | G1 2 + G2 2 + G6 1 + G10 8 |
| P3 | 13 | G3 1 + G4 2 + G5 3 + G6 2 + G7 1 + G8 3 + G9 1 |
| 合计 | **34** | — |

---

## 4. 参数总表

> 约束（已核对 `control_parameter_def.yaml`）：
> - `domain` 枚举只有 `sales / procurement / inventory / tolerance / platform / demand / billing`，**没有 `transport`**；阈值类用 `tolerance`，开关/模式类用 `platform`。
> - `value_type` 支持 `bool / enum / int / decimal / string / ref`；但 `asset_rule_params.typed_default` **不支持 `enum`**（会抛错），模式参数一律用 `string`（与生产域 `tolerance_mode` 一致）。
> - 参数码前缀 `asset.transport.*` 只用于命名分区，`domain` 仍取上表既有值。

### 4.1 P0 播种（7 个，P1/P2 消费）

| 参数码 | 类型 | 默认 | domain | 作用规则 |
|---|---|---|---|---|
| `asset.transport.appointment_conflict_mode` | string | `off` | tolerance | G2 时段冲突 / 同单证重复（off/warn/block） |
| `asset.transport.appointment_window_minutes` | int | `0` | tolerance | G2 冲突判定前后放宽分钟数 |
| `asset.transport.seal_required` | bool | `true` | platform | G3 外协装车封条强制（置 false 才豁免） |
| `asset.transport.discrepancy_reason_required` | bool | `true` | platform | G3 差异码字典校验开关 |
| `asset.transport.dock_capacity_mode` | string | `off` | tolerance | G2 并行预约数上限模式 |
| `asset.transport.dock_capacity_per_slot` | int | `0` | tolerance | G2 时段内并行预约数上限（0=不限制） |
| `asset.transport.ship_over_tolerance_pct` | decimal | `0` | tolerance | G6 超发容差（吸收 `transfer_over_ship_percent`） |

### 4.2 P3 预留（8 个，随规则落地再播种，避免死参数）

| 参数码 | 类型 | 默认 | domain | 依赖 |
|---|---|---|---|---|
| `asset.transport.discrepancy_tolerance_pct` | decimal | `0` | tolerance | §7-1 建列 |
| `asset.transport.pod_diff_tolerance_pct` | decimal | `0` | tolerance | §7-2 建列 |
| `asset.transport.freight_amount_tolerance_pct` | decimal | `0` | tolerance | §7-4 建表 |
| `asset.transport.freight_amount_tolerance_abs` | decimal | `0` | tolerance | §7-4 建表 |
| `asset.transport.rebid_max_attempts` | int | `0` | platform | §7-3 建列 |
| `asset.transport.rebid_auto_fallback` | bool | `false` | platform | §7-3 建列 |
| `asset.transport.incompatibility_enforced` | bool | `false` | platform | §7-5 主数据扩展 |
| `asset.transport.change_replan_mode` | string | `off` | platform | 计划重跑入口 |

> `penalty_weight` **不登记**（见 §2.2），P3 罚分模型评审时随结构扩展一起加。

---

## 5. 维度与读取方案

### 5.1 组织维度解析链（修正 v1 错误）

| 对象 | 是否有 `org_id` | 解析链（自上而下，首个命中即停） |
|---|---|---|
| `transport_appointments` | **有** | 直取 `org_id` |
| `shipment` | 无 | `ship_from_location_id → locations.org_id` → `order_id → sales_orders.org_id` |
| `transfer_shipment` | 无 | `transfer_order_id → transfer_orders.from_org_id` |
| `transport_handovers` | 无 | `appointment_id → transport_appointments.org_id` → `actual_dock_resource_id → resources.org_id` |
| 主数据 guard | `carrier` 无 org_id；`transport_lane`/`resources` 有 | 读全局值（不传 dims） |

### 5.2 模块契约

```
meta/services/transport_dims.py
    dims_for_shipment(ds, *, appointment=None, shipment=None,
                      transfer_shipment=None, handover=None) -> dict
```

- 只产出 `{'org_id': int}`（`parameter_reader` 支持的四维之一）；
- 解析失败/记录缺失/字段为空 → 返回 `{}`，**不抛错**（与生产域 `dims_for_work_order` 同构）；
- 禁止在此处扩展 `carrier_id/lane_id` 维度（§5.3）。

### 5.3 未支持的维度

| 维度 | 现状 | 方案 |
|---|---|---|
| `document_type_id` / `line_type_id` | `parameter_reader` 支持 | 预约/发运可直接传，无需扩展 |
| `carrier_id` / `transport_mode_id` / `lane_id` | **不支持**，且 `shipment` 只有 `carrier_name` 文本 | P2 单独评审 `control_parameter_*` 维度模型；未通过前一律读全局值，**不做静默降级** |

**读取约定**：`read_parameter(ds, PARAM_X, typed_default(PARAM_X), dims)`；非法模式值按 `off` 处理并 WARNING 日志（与生产域 `_tolerance_mode` 一致）。

---

## 6. 接线方案

### 6.1 错误类适配（不新建、不统一）

四个域各有错误类，构造签名不同，**保持原样**，只把 `code` / `rule` 换成入册码：

| 域 | 类 | 构造 | 入册码落点 |
|---|---|---|---|
| 预约 | `AppointmentError` | `(code, message, details=None)` | `code` |
| 执行/交接 | `TransportExecutionError` | `(code, message, details=None)` | `code` |
| 发运 | `ShipmentError` | `(message, field_name='', rule='')` | `rule` |
| 调拨发运 | `TransferShipmentError` | `(message, field_name='', rule='')` | `rule` |
| 主数据 guard | `GuardResult.fail` | `(message, field_name='', rule='')` | `rule` |

> 生产域用 `InventoryError`；TM **不迁移错误类**（前端/接口拦截器按域分别处理），只在 `details` 或 `rule` 中暴露入册码，保证「同一判定码在 trace 与错误响应中一致」。

### 6.2 事务与轨迹时序（block 必须回滚后补写）

```
入口（create / reschedule / record_handover / ship_confirm / post）
  └─ trace_id = uuid4().hex
     └─ try:
            with ds.transaction():
                _do(..., trace_id)          # warn 判定在此内联 trace_code
        except <本域 Error> as error:
            _trace_after_rollback(error, trace_id)   # 传 blocked=True
            raise
```

- `trace_code` 写在事务内 → block 时随事务回滚丢失，故必须回滚后补写（与生产域 `_trace_after_rollback` 同构）；
- `blocked=True` 用于容差类码（`severity=warn` 但运行时被拦截）；
- `rule_traces.object_type` 用表名，`object_id` 用被拦对象主键（int 列）。

### 6.3 参数分档

统一 `_mode_for(code, dims) -> 'off'|'warn'|'block'`：读参数、去空格小写、非法值回退 `off` 并 `logger.warning`。TM 四个服务各自私有实现（不跨模块共享服务方法），但**默认值一律 `typed_default`**。

### 6.4 精确接线点

| 规则 | 文件 | 方法 / 位置 |
|---|---|---|
| `TM_APPOINTMENT_TIME_INVALID` / `_DUPLICATE` | `transport_appointment_service.py` | `create` L95-106（既有校验顺序不变） |
| `TM_APPOINTMENT_WINDOW_CONFLICT` / `_DOC_DUPLICATED` | 同上 | `create`：唯一性校验后、`INSERT` 前；`reschedule` L166 事务内、`change_dock` L178 事务内 |
| `TM_APPOINTMENT_STATE_INVALID` | 同上 | `_apply` L206、`_assert_editable` L227 |
| `TM_HANDOVER_SEQ_INVALID` | `transport_execution_service.py` | `record_handover` L141 |
| `TM_LOAD_STAGE_INCOMPLETE` | 同上 | `assert_load_allowed` L107（内部所有 raise 点） |
| `TM_LOAD_SEAL_REQUIRED` | 同上 | `record_handover` L155-160 |
| `TM_HANDOVER_DISCREPANCY_INVALID` | 同上 | `record_handover` L162-164 + `_assert_discrepancy_code` |
| `TM_SHIP_QTY_OVER_TOLERANCE` | `shipment_service.py` | `_assert_not_exceed` L1440（改实例方法），调用点 L351 / L1435 |
| `TM_SHIPMENT_STATE_INVALID` | 同上 | 全部 `rule='DN_STATE_INVALID'` 的 raise（15 处，建议集中到一个 `_state_error()`） |
| `TM_TRANSFER_STATE_INVALID` | `transfer_shipment_service.py` | `post` L279-282 |
| G10 8 码 | `meta/core/guard_registry.py` | 9 个 `@register` 函数内 `GuardResult.fail(...)` |

---

## 7. 数据载体缺口（必须先扩模型，不能靠规则硬实现）

| # | 规则 | 缺什么 | 最小改动 | 建议阶段 |
|---|---|---|---|---|
| 1 | `TM_HANDOVER_DISCREPANCY_TOLERANCE` | 交接差异数量列 | `transport_handovers` 增 `discrepancy_qty`（decimal, nullable） | P3 |
| 2 | `TM_POD_QTY_DIFF_TOLERANCE` | 签收/实收数量列 | `shipment_delivery_line` 增 `received_qty`（或独立 POD 表） | P3 |
| 3 | `TM_CARRIER_NOT_ELIGIBLE` / G5 | 承运商资质与保险有效期 | **新建 `carrier_qualification` 子表**（`carrier_id + qualification_type + cert_no + valid_from + valid_to + status`），仿 `resource_capability`（**2026-12-18 TM 主数据 followup 校准（MD-T7）**：由 MD-T7 落地，字段以 followup spec MD-T7 为准） | P3 |
| 4 | `TM_FREIGHT_AMOUNT_TOLERANCE` / G8 | 运费单与结算单 | 新建 `freight_order` / `freight_settlement` | P3 |
| 5 | `TM_LOAD_INCOMPATIBLE` / `TM_TEMP_CONTROL_MISMATCH` | 货类危险品标识、载具温控能力 | `item` 增 hazard class；`resource` 增 temp capability（或扩展 resource 属性）（**2026-12-18 TM 主数据 followup 校准（MD-T7）**：既有 `dangerous_goods` + `items.storage_condition_id → storage_conditions`，不重复建列） | P3 |
| 6 | G2 日容量 | 预约数 vs `capacity_per_day`（UOM 计量）的折算规则 | 先定折算口径，再决定是否用现有列 | P3 |

> 结论：**P1/P2 的 21 条规则全部落在既有列上，零 DDL**；P3 的 13 条里有 9 条依赖上表扩展，因此 P3 必须先立「TM 数据模型扩展」子 spec。

---

## 8. 分期任务

### P0 基座（无行为变更，必须先做）

| 任务 | 产出 | 验收 |
|---|---|---|
| P0-1 规则码入册 | `asset_rule_codes.py` 追加 34 码；`rule_key` 按 §3.1 来源生成 | `test_rule_trace.py` 注册完整性通过；`RULES` 内无字面量拼接 |
| P0-2 参数登记 + 迁移 | `asset_rule_params.py` 追加 15 参数（仅 7 个播种）；`v400__transport_rule_parameters_seed.py`（幂等、`verify`、`rollback`，照 `v398` 模板） | 迁移重复执行无 `[NEW]`；编号唯一；`typed_default` 往返一致 |
| P0-3 维度解析 | `meta/services/transport_dims.py::dims_for_shipment` | 单测：四条解析链各 1 例；全失败返回 `{}` 不抛错 |
| P0-4 测试基座 | TM 规则夹具（预约/月台/交接/发运行）+ `test_transport_rule_model.py` 骨架 | 文件可被 `test.py --file` 收集 |

### P1 高风险接线（默认 off，行为零突变）

1. 预约：`TM_APPOINTMENT_STATE_INVALID` / `_TIME_INVALID` / `_DUPLICATE` / `_WINDOW_CONFLICT`
2. 执行：`TM_HANDOVER_SEQ_INVALID` / `TM_LOAD_STAGE_INCOMPLETE` / `TM_LOAD_SEAL_REQUIRED` / `TM_HANDOVER_DISCREPANCY_INVALID`
3. 验收：`test_transport_execution.py` 全绿；新增冲突/状态用例 ≥8 例；全部 `off` 下与改造前行为一致

### P2 容差与主数据

1. `TM_SHIP_QTY_OVER_TOLERANCE`（吸收 `transfer_over_ship_percent`，默认 0 保持一致）
2. `TM_DOCK_CAPACITY_EXCEEDED` / `TM_APPOINTMENT_DOC_DUPLICATED`
3. `TM_SHIPMENT_STATE_INVALID` / `TM_TRANSFER_STATE_INVALID`
4. G10 8 码（`GuardResult.fail(rule=...)`）+ 前端文案映射
5. `carrier/lane/mode` 维度扩展评审——**独立评审通过后才实施**

### P3 依赖模型扩展

1. 先立「TM 数据模型扩展」子 spec（§7 的 1/2/3/4/5/6）
2. 再接线 G3 剩余 1 条 / G4 / G5 / G6 剩余 2 条 / G7 / G8 / G9
3. 软约束罚分模型（需扩 `RULES` + trace 载体）

---

## 9. 测试清单

| 文件 | 类型 | 覆盖 |
|---|---|---|
| `meta/tests/service/test_transport_rule_model.py` | 新增 | 34 码注册完整性；默认 off 不触发；参数分档正反例（off/warn/block）；`rule_traces` 断言 |
| `meta/tests/service/test_transport_execution.py` | 既有回归 | 预约状态机、封条豁免、交接幂等、上架前置、逆向 |
| `meta/tests/service/test_shipment_service.py` | 既有回归 | `DN_QTY_EXCEED` 边界（容差 0 时行为不变） |
| `meta/tests/test_transport_carrier.py` / `test_transport_lane.py` | 既有回归 | 9 条主数据 guard |
| `meta/tests/test_transport_pricing_reuse.py` | 既有回归 | 运价复用（G8 接线后回归） |
| `meta/tests/service/test_rule_trace.py` | 既有回归 | `RULES` 完整性、severity→decision、`blocked` 覆盖 |

**新增必测场景**：

| 场景 | 例数 | 阶段 |
|---|---|---|
| 同月台时段重叠：off 放行 / warn 留痕 / block 拒绝 | 3 | P1 |
| `end_at` 为空视为单点：重叠仍能命中 | 1 | P1 |
| 前后 N 分钟窗口容差不误判相邻预约 | 1 | P1 |
| 自身改窗不与自己冲突（排除 `id`） | 1 | P1 |
| 同单证重复预约（开关） | 2 | P2 |
| 并行预约数超上限 | 2 | P2 |
| 超发容差：0 拒绝 / 5% 放行 / 超 5% 拒绝 | 3 | P2 |
| 主数据 guard `rule` 细化后错误码 | 8 | P2 |
| 交接差异容差（依赖建列） | 2 | P3 |

---

## 10. 待决项（实施前需拍板）

| ID | 议题 | 选项 | 倾向 |
|---|---|---|---|
| D1 | 等长窗口（`end_at == start_at`）是否视为非法 | a) 维持现状放行 b) 收紧为非法 | a（零行为突变），冲突检测已能覆盖 |
| D2 | `transfer_over_ship_percent` 如何吸收 | a) 迁移并双写 b) 新参数默认 0 时回退读旧参数 c) 直接废弃旧参数 | **a**：v400 复制 `control_parameter_values` → 停用旧 def → 调用方改读新参数；可回滚 |
| D3 | G10 guard 是否改 `rule` | a) 只入册不改 rule（零风险，规则中心无细分） b) 改 `rule=TM_*` + 前端映射 | b，放 P2；若不改则 G10 仅登记不接线 |
| D4 | `TM_HANDOVER_SEQ_INVALID` 是否加连续性校验 | a) 只保留 `seq>=1` b) 增加「同单证同类型 seq 连续」 | a（P1）；b 列 P2 增强 |
| D5 | `shipment` 组织解析回退链 | a) 只 `ship_from_location_id` b) 再加 `order_id → sales_orders.org_id` | b（多一档回退，仍返回 `{}` 兜底） |

---

## 11. 风险与未取证项

| 项 | 说明 | 处置 |
|---|---|---|
| 参数维度扩展 | `carrier/lane/mode` 需改 `control_parameter_defs/values` 模型，且 `shipment` 无 `carrier_party_id` | P2 独立评审，未通过前只读全局值（**2026-12-18 TM 主数据 followup 校准（MD-T9）**：`carrier_id/lane_id` 不进入 `control_parameter_value` 规则维度；规则侧走 `TransportMasterdataService.get_carrier_eligibility`；本期不建 `carrier_lanes`） |
| 软约束罚分 | `RULES` 无 `penalty_weight`、trace 无罚分列 | 列 P3 设计，不预登记参数 |
| `decision` 枚举 | 已确认仅 4 值，新增 `approval` 需改 YAML+DDL | 不新增，用 override + 审批任务 |
| 迁移编号 | 已存在 `v398` 双号 | 固定 `v400`；P0-2 验收加编号唯一性检查 |
| 错误类分裂 | TM 四服务错误类签名不一致 | 不统一（避免大面积改前端）；只统一「码来源」 |
| 回归风险 | G10 改 `rule` 后前端错误提示变化 | 文案逐条对齐；D3 未通过则不改 |
| **未取证**（不据此入册） | 司机工时 HOS、封条校验细则、POD 例外码字典、EM 事件集、Manhattan/BY constraint set | 留 TODO，取得一手资料后另立 spec |

---

## 12. 验收标准（整体）

1. 默认配置（全部 `off` / 维持现状）下，§9 六个既有测试文件全绿，行为零突变。
2. 34 个入册码在 `RULES` 中恰好一条，`rule_key` 可被 `rule_keys.split_key` 解析，且来源符合 §3.1。
3. `PARAMETERS` 中参数码唯一；P0 播种 7 个、P3 预留 8 个可从代码默认值推导；迁移幂等、编号唯一。
4. 任一 warn/block 判定都能在 `rule_traces` 检索到 `trace_id + rule_key + decision + object_id`；block 轨迹在事务回滚后仍存在。
5. 服务层无裸错误码（TM 范围内）、无 `decision=` 字面量、无参数默认值字面量。
6. P1/P2 零 DDL；P3 的 DDL 改动只出现在「TM 数据模型扩展」子 spec 中。
