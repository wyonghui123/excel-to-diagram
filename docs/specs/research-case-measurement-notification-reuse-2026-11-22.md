# Case / Measurement / Notification 复用可行性复核

> 版本 v1.0 · 2026-11-22 · 性质：只读研究 + 设计裁决（不含代码改动、不提交）
> 关联：[资产域统一模型 v0.2](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-management-domain-model-2026-11-22.md)、[不复用对象二次复核](file:///d:/filework/excel-to-diagram/docs/specs/research-asset-reuse-second-review-2026-11-22.md)
> 回答三个问题：① `failure_event` 能否复用平台 `case`？② `measurement` 能否通用到资产以外的服务？③ `notification` 能否复用平台层事件？

---

## 0. 结论

| 问题 | 结论 | 净影响 |
|---|---|---|
| `failure_event` | **复用平台 `cases`**（`case_type=MAINT_FAILURE`）；`failure_catalog` 复用 `enum_type/enum_value`（支持 `parent_code` 层级） | 少建 2 张表 |
| `notification` | **复用平台 `cases`**（`case_type=MAINT_NOTIFICATION`）作为业务通知；转工单走 `case_actions` 执行器；**投递**复用 `notification_delivery` | 少建 2 张表 |
| `measurement` | **可以通用**：定义层复用 `inspection_characteristic`（P1），观测层建通用 `measurement_record(subject_type/subject_id)`；判断层留在 `inspection_line`，不合并 | 更名 1 张表，不增表 |

P0 新表：**15 → 11 张 + 1 个只读视图**。

平台「事件」其实有三层，只有第一层能承载业务通知：

| 层 | 对象 | 语义 | 能否当通知 |
|---|---|---|---|
| 业务事件对象 | `cases` / `case_type` / `case_line` / `case_action` | 问题/风险/事件 → 责任方 → 处置 → 闭环 | **能**（通知、故障事件都用它） |
| 技术事件传输 | `change_event` / `event_outbox` / `service_event` | 变更日志 / 领域事件投递 / 服务 SLA 事件流 | 不能（只做传输与审计） |
| 投递与消息 | `notification_delivery` / `message_occurrence` | 通道投递账本 / 校验与界面消息历史 | 不能（只做发送与提示） |

---

## 1. Q1：`failure_event` 复用 `cases`

### 1.1 平台 `cases` 已有能力（证据）

- 头注释：「平台级 Case（cases）——『问题 / 风险 / 事件』的统一头对象。任意业务对象通过 `source_object_type + source_object_id` 多态挂接」。
- 字段：`case_no`、`case_type_id`、`case_type_code`、`source_object_type/id/doc_no`、`title`、`description`、`reason_code`、`reason_text`、`severity(minor/major/critical)`、`status(draft/open/in_progress/resolved/closed/cancelled)`、`stage`、`liability_party_type/id`、`owner_user_id`、`org_id`、`detected_at`、`opened_at/by`、`due_at`、`resolved_at/by`、`closed_at/by`、`close_code`、`resolution_note`、`root_cause`、`containment_summary`、`reopen_count`、`parent_case_id`。
- 行 `case_lines`：`item_id`、`uom`、`qty_affected`、`amount`、`lot_no`、`serial_no`、`hu_no`、`location_id`、`defect_code`、`defect_text`。
- 动作 `case_actions`：`action_code`、`action_group(disposition/containment/corrective/preventive/verification/other)`、`status(proposed→approval_pending→approved→executing→executed/failed/cancelled)`、`approval_task_id`、`executor_key`、`executed_at`、`external_ref`、`result`。
- 关联 `case_links`：`relation(counterparty_document/finance_document/claim/inventory_txn/service_request/other)`。
- 类型 `case_types`：`domain(quality/delivery/service/audit/compliance/generic)`、`source_object_types`、`reason_enum_type_id`、`defect_enum_type_id`、`allowed_action_codes`、`due_days`、`close_requires_verification`、`close_evidence_required`。

### 1.2 字段映射

| `failure_event` 原设计 | 复用 `cases` 后 |
|---|---|
| `equipment_id` | `source_object_type='equipment'` + `source_object_id` |
| `work_order_id` | `case_actions.external_ref`（转单动作）+ `case_links(relation='work_order')` |
| `started_at` | `detected_at`（业务日期）/ `opened_at` |
| `ended_at` | `resolved_at` |
| `downtime_minutes` | P0 用 `resolved_at − detected_at`；精确停机用 `case_actions(action_code='RECORD_DOWNTIME', qty=分钟)` 或 P1 加通用 `impact_minutes` |
| `damage_code` | `case_lines.defect_code` |
| `cause_code` | `cases.reason_code` / `root_cause` |
| `action_code` | `case_actions.action_code` |
| `is_downtime` | `case_type` 决定；或 `case_actions` 的 `result` 标记 |

### 1.3 `failure_catalog` 复用 `enum_type/enum_value`

`enum_value` 文件头写明「支持多维枚举值和**层级枚举**」，字段含 `parent_code`。因此 4 级故障/原因/措施树 = 3 个 `enum_type`（`FAULT_DAMAGE` / `FAULT_CAUSE` / `FAULT_ACTION`）+ 层级 `enum_value`，通过 `case_types.reason_enum_type_id` / `defect_enum_type_id` 绑定，无需新表。

### 1.4 需要的配置改动（非新表）

- `case_types.domain` 枚举加 `maintenance`（现为 quality/delivery/service/audit/compliance/generic）。
- `case_links.relation` 枚举加 `work_order`。
- 种子两条 `case_type`：`MAINT_FAILURE`（来源 equipment/location，缺陷码=FAULT_DAMAGE，原因码=FAULT_CAUSE，动作含 CREATE_WORK_ORDER）、`MAINT_NOTIFICATION`（报修）。
- 执行器注册 `create_work_order`（`executor_key` 指向工单创建服务）。

### 1.5 粒度裁决

- **一设备一 case**：`cases.source_object_id` 只能指一个对象，事件粒度与 MTBF 口径一致。
- 多设备同时故障 → 多个 case 用 `parent_case_id` 汇总，不用一张 case 挂多设备。
- 受影响物料/批次/库位 → `case_lines`（已有 `item/lot/serial/hu/location`）。

### 1.6 结论

**复用 `cases`，删除 `failure_event` 与 `failure_catalog` 两张新表。** 代价是两处枚举扩展 + 一组 case_type 种子；收益是故障、报修、质量、交付事件共用同一套闭环、审批、责任方与时限。

---

## 2. Q2：`measurement` 通用化

### 2.1 平台现状（不要重复造）

| 对象 | 角色 | 边界 |
|---|---|---|
| `inspection_characteristic` | 全局测量定义：data_type(numeric/text/boolean/date)、target、lower/upper、uom、precision、required、severity | 无 org，跨域可复用 |
| `inspection_plan` / `inspection_plan_line` | 检验计划（按物料/供应商/类别 + 审批 + 版本） | 决定「何时检、检哪些项」 |
| `inspection` / `inspection_line` | 检验执行与结果 | **观测 + 判定**（合格/不合格/处置） |
| `control_parameter_def` / `value` | 行为参数与阈值（domain、value_type、tolerance_direction/basis、按维度取值） | 配置，不是观测 |
| `serial_transaction` | 序列状态事件 | 身份流转，不是测量 |

**没有任何通用「测量观测」对象**；测量能力目前散在 `inspection_line`（质量）与 `control_parameter_value`（阈值配置）。

### 2.2 三层拆分

```
定义层  inspection_characteristic（P1 复用）—— 测什么、单位、上下限、精度
观测层  measurement_record（新，多态）—— 谁在什么时间测到多少
判断层  inspection_line / measuring_point 阈值 / case —— 合格与否、报警、处置
```

- 观测层字段：`subject_type`（EQUIPMENT / LOCATION / ITEM / LOT / SUPPLIER / ORDER / WORK_ORDER / RESOURCE）、`subject_id`、`characteristic_id`（P1 可空）、`value_num` / `value_text`、`uom_id`、`observed_at`、`source(MANUAL/IOT/INSPECTION/WORK_ORDER)`、`source_ref`、`is_rollover`、`logical_value`（仅计数器）。
- 计数器语义仅在 `subject_type=EQUIPMENT` 且 `category=COUNTER` 时启用；其他 subject 只做观测。
- 判断层不合并：`inspection_line` 保留判定与处置；`measuring_point` 保留上下限报警；报警/异常生成 `cases`。

### 2.3 可服务的域

| 域 | 用法 |
|---|---|
| 资产/设备 | 里程、运行小时、温度、振动（计数器 + 测点） |
| 质量 | 检验行可引用 `measurement_record`（P1），但判定仍写 `inspection_line` |
| 生产 | 过程参数、SPC 采样（只读观测，阈值走 `control_parameter`） |
| 能源/环境 | 电表、水表、排放（subject_type 扩展即可） |
| 服务 | 响应时长、SLA 实测值（一般直接由事件时间戳计算，不入测量） |

### 2.4 约束（防止变成垃圾抽屉）

1. 必须有 `characteristic_id` 或 `measuring_point_id` 之一（不能裸录值）。
2. 幂等键：`(subject_type, subject_id, definition_id, observed_at, source_ref)`。
3. 判断字段一律不落本表（合格/不合格、报警级别、处置）。
4. `logical_value` / `is_rollover` 仅计数器允许；其他 subject 填了即拒。
5. 质量检验结果不得改写成 measurement 再回写 inspection，避免双写。

### 2.5 结论

**测量可以通用**，但通用的是「观测」，不是「判定」。P0 只启用 `subject_type=EQUIPMENT/LOCATION`；P1 再开质量/生产/能源。对象建议命名 `measurement_record`（原名 `measurement_document` 会被误解为过账单据）。

---

## 3. Q3：`notification` 与平台事件

### 3.1 平台六个「事件/通知」对象的真实语义

| 对象 | 证据 | 裁决 |
|---|---|---|
| `cases` | 「问题/风险/事件统一头对象」，多态来源、责任方、闭环、时限、审批 | **业务通知复用它** |
| `change_event` | 字段级变更日志（source_type/source_id + 变更前后） | 审计，不复用 |
| `event_outbox` | 领域事件同事务入队、至少一次投递 | 传输，不复用 |
| `service_event` | 服务域 append-only 事件流，驱动 SLA 里程碑 | 服务域专用，不复用 |
| `notification_delivery` | 「一个 事件 × 订阅 × 通道 一行」，重试状态机、收据 | **投递复用它** |
| `message_occurrence` | 校验/规则/导入/动作产生的消息历史（E/W/I/S） | 界面消息，不复用 |

### 3.2 报修通知的映射

| 通知字段 | 复用后 |
|---|---|
| `notification_no` | `cases.case_no`（NumberSequence CASE_NO） |
| `notification_type` | `case_type_id`（MAINT_NOTIFICATION） |
| `object_type/id` | `source_object_type/id`（equipment / location） |
| `priority` | `severity`（minor/major/critical） |
| `reported_at` / `reported_by` | `detected_at` / `opened_by` |
| `description` | `title` + `description` |
| 行 DAMAGE | `case_lines.defect_code` |
| 行 CAUSE | `cases.reason_code` / `root_cause` |
| 行 ACTIVITY / TASK | `case_actions.action_code`（action_group=corrective/preventive） |
| `order_id` | 转单动作 `case_actions.external_ref` + `case_links(relation='work_order')` |
| 提醒推送（邮件/站内信） | `notification_delivery`（订阅 `cases` 事件） |

### 3.3 结论

**通知复用 `cases`，投递复用 `notification_delivery`，删除 `maintenance_notification` 与 `notification_line`。**
绝不能把业务通知建成 `change_event` / `message_occurrence`（它们分别是变更审计与界面消息）；也不要把 `cases` 当投递表（发送失败重试在 `notification_delivery`）。

---

## 4. 对 spec 的影响

| 章节 | 修订 |
|---|---|
| §0 D8 / D12 | 通知与故障事件改为复用平台 `cases`；故障码改为复用 `enum_type` 层级 |
| §2 架构 | BC2 移除 notification / failure 两组，改为 `cases`（复用）+ `enum_type`（复用） |
| §3 对象清单 | 删 4 行（`maintenance_notification` / `notification_line` / `failure_catalog` / `failure_event`）；加 `cases` / `case_type` / `case_line` / `case_action` 复用行；`measurement_document` → `measurement_record` |
| §4.4 复用矩阵 | 新增 `cases` 家族与 `notification_delivery`；`service_request` 桥接改为「→ case → 工单」 |
| §5.7 / §5.9 | 改为映射表（见本文 1.2 / 3.2） |
| §6 不变量 | 通知状态改为 case 状态；故障码层级改为 enum 层级；新增 case_type 来源约束 |
| §7.4 / §7.7 | 报修与故障流程改为 case 驱动 |
| §8.2 | 通知状态 → case 状态 |
| §11 P0 | 删除 4 张表，加入 case_type 种子与 `measurement_record` |

---

## 5. 待决

| # | 问题 | 影响 |
|---|---|---|
| Q15 | 停机分钟用 `resolved_at − detected_at`，还是加通用 `cases.impact_minutes`？ | MTTR 精度 |
| Q16 | 多设备同一事件：多个 case + parent_case，还是未来给 case_lines 加 equipment 锚点？ | 事件粒度与报表 |
| Q17 | 质量 `inspection_line` 是否引用 `measurement_record`，还是保持独立？ | 避免双写 |
| Q18 | 报修 SLA 用 `cases.due_at`，还是再接 `sla_coverage`？ | 响应时限口径 |
| Q19 | `measurement_record` 的 subject 首批只开 EQUIPMENT/LOCATION？ | P0 范围 |
