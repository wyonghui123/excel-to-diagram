# 设备集成层（P2）实现规格：共享内核 + 接入契约

> 版本 v1.0 · 2026-11-30 · 状态：已实现并提交（commit 6a617be0，迁移 v415）
> 定位：**平台级设备集成层（ISA-95 L3 共享内核）**，WMS 与生产共用；P2 只交付共享内核 + 契约，不交付协议驱动。
> 前序：[设备运行时 P1（停机台账 + 状态机）](file:///d:/filework/excel-to-diagram/docs/specs/spec-device-runtime-p1-2026-11-30.md)（**必须先合入**，迁移 v414）
> 上游研究：[仓库自动化 / PLC 集成层](file:///d:/filework/excel-to-diagram/docs/specs/research-warehouse-automation-integration-2026-11-30.md) §7 / 附录 B / 附录 C
> 立项裁决：R1 平台级立项（非 WMS 子项）；R2 适配器按客户项目顺序接入；R3 `equipment_kind` 覆盖生产设备。

---

## 0. 实现契约摘要（≤50 行，实现期只读本节）

**目标**：让设备能「接进来」——连接（元数据）→ 信号映射 → 幂等入站 → 停机/读数落库；任务与层级归约共用一套内核。

**前提**：P1 已合入（`equipment_downtimes`、`EquipmentStatusService`、迁移 v414）。

**新增对象（3 表）**
1. `device_signal_mapping`（`device_signal_mappings`）：`(connection_id, tag)` → 设备/测量点/工位。
2. `device_event`（`device_events`）：入站幂等回执 + 拒收留痕，**不存原始报文全文**。
3. `automation_task`（`automation_tasks`）：设备可执行指令，7 态，`task_no` 为对外幂等键。

**字段扩展**
| 对象 | 字段 | 说明 |
|---|---|---|
| `equipment` | `equipment_kind` | 可空枚举，11 值（含 R3 的 ROBOT/INSPECTION/PACKAGING） |
| `resource_group` | `work_center_kind` | 可空枚举（process_cell/production_unit/production_line/storage_zone），仅分类，不参与计算 |
| `reason_codes` | `is_system` | 系统码标记（`UNATTRIBUTED` 置 1；选择器默认过滤） |
| `integration_connection` | `channel_type` | UI options 扩 `mqtt / opcua`（**仅元数据**） |

**状态集合（`automation_task.status`）**
`CREATED / DISPATCHED / ACCEPTED / IN_PROGRESS / COMPLETED / FAILED / CANCELLED`

**幂等键**
- 入站事件：`(connection_id, event_id)` 唯一；
- 外部任务：`(external_system, external_ref)` 唯一（两者非空时）；
- 我方下发：`task_no` 唯一且不可改。

**入站端点**
`POST /api/v2/device/events`（DOWNTIME_START / DOWNTIME_END / MEASUREMENT）
`POST /api/v2/device/tasks`（外部建单）、`POST /api/v2/device/tasks/<task_no>/events`（状态回报）

**产线归约（只读派生，不落表）**
`GET /api/v2/equipment-runtime/groups/<group_id>/kpi?from&to`：子设备停机区间**并集**，禁止相加。

**硬约束**
- 无映射 → 拒收（422 `UNMAPPED_SIGNAL`）且写 `device_event(status=REJECTED)`。
- 同一 `event_id` 重投 → 不重复处理，返回首次回执（`duplicate=true`）。
- `source='IOT'` 只允许入站通道写入；人工动作仍拒绝（沿用 P1 D7 的「人工侧」语义）。
- `automation_task.status` 唯一写入口 `AutomationTaskService`；入站回报只调它。
- 不建 `production_line`、不建第二套设备表/停机表；差异只用 `equipment_kind` + 适配器表达。
- 不做 MQTT/OPC UA 客户端、不做调度算法、不做阈值告警（P3）。
- 新增迁移号：**v415**；新表不写 DDL，新增列幂等 `ALTER`。

**交付清单**
3 个 YAML + 3 处字段扩展 + 1 处 UI 选项 → v415 → 4 个服务 → 1 个新 API 文件 + 1 个扩展 → 3 个 action handler → 2 个前端页签/卡片 → 7 个测试文件。

---

## 1. 背景与证据链

| 事实 | 证据 |
|---|---|
| 连接对象已有渠道/方向/端点/认证，但无设备协议通道 | `meta/schemas/integration_connection.yaml` L44-60（channel_type: webhook/rest/file/b2b）、L130-156（endpoint/auth_type） |
| 无信号映射对象 | 全仓无 `device_signal_mapping`；`measurement_record` 仅按 `measuring_point_id + characteristic_id` 记录 |
| 无设备入站 API | `meta/api/integration_module_api.py` 只有连接/投递/导入/跨实例入站（L754 `/api/v2/collab/inbound`） |
| 入站暂存表职责已占位 | `meta/schemas/collab_inbound_hold.yaml` L1-11：「唯一保存待处理原始报文的表，按 object_type 通用」 |
| 已有点位主数据 | `meta/schemas/measuring_point.yaml`：`object_type/object_id + characteristic_id + unit_id + 上下限` |
| 读数来源已含 IOT | `meta/schemas/measurement_record.yaml` L369-404（source=IOT、source_ref=设备报文 id） |
| 设备唯一资源链路 | `equipment.resource_id`（`equipment.yaml` L806-812）→ `resource_group_members(group_id, resource_id)` |
| 工作中心即资源组 | `resource_group.yaml` L5：「`work_center` 是 group_kind 的取值，不建独立表」；L502 `is_bottleneck` |
| 任务已有先例（生产） | `production_task.yaml` L176-203（`resource_id` + `resource_group_id`，禁用 `work_center_id`） |
| 字典播种/幂等 ALTER 范式 | `v391__work_order_permit_dictionary.py` L63-90；`v383__measurement_record_process_spec.py` L1-55 |
| 迁移号已到 v413 | `meta/migrations/v4*.py` 实况：v400–v413 已占用 |

结论：平台已有「统一资源 + 统一设备 + 参数采集 + 生产任务」四件套，P2 只补「连接通道 / 信号映射 / 幂等入站 / 设备子类型 / 自动化任务 / 层级归约 / 未归因」七件事。

---

## 2. 范围与非范围

### 2.1 在范围内（A1–A7）

| # | 交付 | 本切片做到 | 明确不做 |
|---|---|---|---|
| A1 | 连接通道扩展 | `channel_type` 增加 `mqtt / opcua`（复用 `endpoint` + `auth_type/auth_config`；topic 全路径存 `tag`） | 不写 MQTT / OPC UA 客户端；不新增连接表列 |
| A2 | 信号映射 | `(connection_id, tag)` 唯一；映射到设备 / 测量点 / 工位；质量码与单位 | 不做点位自动发现 / 批量导入 |
| A3 | IoT 入站 API | `event_id` 幂等；停机开/关 + 参数读数落库；无映射拒收留痕 | 不做文件/SFTP、不做批量 |
| A4 | 设备子类型 | `equipment_kind` 11 值枚举，可空 | 不建 8 张设备实体表 |
| A5 | 自动化任务 | 独立对象 + 7 态 + 外部单号幂等 + 失败可重试 | 不做调度 / 路径规划 / 交通管制 |
| A6 | 产线级停机归约 | 子设备区间并集 → `resource_group` 可用率 + 瓶颈提示 | 不做班次日历、不做 OEE 损失桶 |
| A7 | 未归因停机 | 使用 P1 已播种的 `UNATTRIBUTED`；人工选择器过滤 | 不做自动原因推断 |

### 2.2 不在范围内

- PackML / OPC UA / VDA 5050 / Sparkplug B 生产适配器（R2：按客户项目顺序接入）。
- 状态事件（`STATE`）写入 `operational_status`：P1 已定唯一派生函数；PLC 状态证据留到 P3 适配器，经 `EquipmentStatusService` 评估。
- 阈值穿越事件、warning/action 两级告警、自动开维护工单（P3）。
- 任务调度算法、路径规划、设备指派策略（WCS 职责）。
- 原始报文持久化（由客户网关承担；平台只留归一化摘要）。
- `work_center_kind` 的业务计算用途（P2 只做分类与筛选）。

---

## 3. 数据模型

### 3.1 `device_signal_mapping`（表 `device_signal_mappings`）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int | 是 | 主键 |
| `connection_id` | int | 是 | 真 FK `integration_connection.id`（restrict） |
| `tag` | string(200) | 是 | 外部点位/主题路径（`LINE1.CV01.BLOCK`） |
| `tag_kind` | string(20) | 是 | `MEASUREMENT / DOWNTIME`（`STATE` 预留，P2 不可选），默认 `MEASUREMENT` |
| `equipment_id` | int | 否 | 真 FK `equipment.id`（restrict） |
| `measuring_point_id` | int | 否 | 弱引用 `measuring_points.id` |
| `resource_id` | int | 否 | 工位（弱引用 `resources.id`） |
| `uom_id` | int | 否 | 原始单位覆盖（空 = 取测量点单位） |
| `is_active` | boolean | 是 | 默认 true |
| `note` | string(500) | 否 | 备注 |
| `created_at` / `updated_at` | datetime | — | `audit_aspect` |

**索引**：`uk_device_signal_connection_tag(connection_id, tag)`；`ix_device_signal_equipment(equipment_id)`；`ix_device_signal_active(is_active)`。

**不变量（服务守卫）**

| 编号 | 不变量 | 错误码 |
|---|---|---|
| M1 | `equipment_id / measuring_point_id / resource_id` 至少一个非空 | `DEVICE_MAPPING_TARGET_REQUIRED` |
| M2 | `tag_kind='MEASUREMENT'` ⇒ `measuring_point_id` 必填 | `DEVICE_MAPPING_POINT_REQUIRED` |
| M3 | `tag_kind='DOWNTIME'` ⇒ `equipment_id` 必填 | `DEVICE_MAPPING_EQUIPMENT_REQUIRED` |
| M4 | `connection_id` 必须启用且方向含 inbound/both | `DEVICE_CONNECTION_DIRECTION_DENIED` |

### 3.2 `device_event`（表 `device_events`）

> 定位：**入站幂等回执 + 异常留痕**。不是「入站暂存」（暂存职责仍归 `collab_inbound_hold`），不存原始报文全文。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int | 是 | 主键 |
| `event_id` | string(64) | 是 | 外部事件唯一 ID（网关生成） |
| `connection_id` | int | 是 | 来源连接 |
| `mapping_id` | int | 否 | 命中的映射（拒收可为空） |
| `event_type` | string(24) | 是 | `DOWNTIME_START / DOWNTIME_END / MEASUREMENT / TASK_EVENT`（`STATE` 预留，P2 拒收） |
| `equipment_id` | int | 否 | 解析出的设备 |
| `occurred_at` | datetime | 是 | 事件发生时刻（业务时间） |
| `quality_code` | string(16) | 否 | `GOOD / BAD / UNCERTAIN` |
| `payload` | json | 否 | 归一化摘要（≤4KB，脱敏后） |
| `status` | string(16) | 是 | `APPLIED / REJECTED` |
| `error_code` | string(40) | 否 | 拒收原因 |
| `target_object` | string(40) | 否 | `equipment_downtime / measurement_record / automation_task` |
| `target_id` | int | 否 | 目标行 id |
| `created_at` | datetime | 是 | 入库时间 |

**索引**：`uk_device_event_connection_event(connection_id, event_id)` 唯一；`ix_device_event_equipment_time(equipment_id, occurred_at)`；`ix_device_event_status_time(status, occurred_at)`。

**不变量**

| 编号 | 不变量 | 错误码 |
|---|---|---|
| E1 | `(connection_id, event_id)` 唯一；重复不入新行 | 返回首次回执 `duplicate=true`（HTTP 200） |
| E2 | `event_id` 空/超长/含控制字符 → 拒收 | `EVENT_ID_INVALID`（422） |
| E3 | 无启用映射 → 拒收并落 REJECTED | `UNMAPPED_SIGNAL`（422） |
| E4 | `event_type='STATE'` P2 不支持；`TASK_EVENT` 仅由任务回报端点写入，事件端点拒收 | `EVENT_TYPE_NOT_ENABLED`（422） |
| E5 | `occurred_at` 超前 `now + 5min` → 拒收 | `EVENT_TIME_INVALID`（422） |
| E6 | 业务应用失败（停机守卫等）→ 落 REJECTED + 原错误码 | 原错误码（409/422） |

### 3.3 `automation_task`（表 `automation_tasks`）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int | 是 | 主键 |
| `task_no` | string(32) | 是 | 平台编号，唯一、不可改；序列 `AUTOMATION_TASK_NO` = `AT-{DATE:yyyymmdd}-{SEQ:5}`（编号引擎只支持小写日期段） |
| `task_type` | string(20) | 是 | `MOVE / RETRIEVE / STORE / SORT / CHARGE / PROCESS / OTHER`，默认 `MOVE` |
| `equipment_id` | int | 否 | 执行设备（空 = 设备组/未指派） |
| `external_system` | string(40) | 否 | `WCS / MES / PLC / WMS / OTHER` |
| `external_ref` | string(64) | 否 | 外部单号（幂等键之一） |
| `status` | string(16) | 是 | 7 态，默认 `CREATED` |
| `payload` | json | 否 | 设备私有字段（**禁放业务可查询字段**） |
| `is_retryable` | boolean | 是 | 默认 false |
| `attempt_count` | int | 是 | 默认 0；每次 `dispatch/retry` +1 |
| `fail_reason_code` | string(30) | 否 | `reason_codes`（`scope='automation_task'`、`category='exception'`）快照 |
| `dispatched_at` / `accepted_at` / `started_at` / `completed_at` | datetime | 否 | 状态时点 |
| `source_ref` | string(64) | 否 | 业务来源引用（`production_task:123` / `work_order:9`） |
| `note` | string(500) | 否 | 备注 |
| `created_at` / `updated_at` | datetime | — | `audit_aspect` |

> `started_at` 是对研究最小字段集的 1 处补充：IN_PROGRESS 超时与任务时效报表需要时点，不允许用 `updated_at` 冒充。

**索引**：`uk_automation_task_no(task_no)`；`uk_automation_task_external(external_system, external_ref)`（SQLite 唯一索引允许多个 NULL）；`ix_automation_task_status_created(status, created_at)`；`ix_automation_task_equipment_status(equipment_id, status)`；`ix_automation_task_source_ref(source_ref)`。

**不变量**

| 编号 | 不变量 | 错误码 |
|---|---|---|
| T1 | `task_no` 不可改；无物理删除（`deletion_policy.mode=restrict`） | — |
| T2 | 状态只能经 `AutomationTaskService` 写；非法转换拒绝 | `AUTOMATION_TASK_TRANSITION_INVALID` |
| T3 | `COMPLETED / CANCELLED` 终态不可再转（`FAILED` 仅允许 `retry`） | 同上 |
| T4 | `dispatch` 要求 `equipment_id` 或 `external_system` 至少一个 | `AUTOMATION_TASK_TARGET_REQUIRED` |
| T5 | `fail` 必须有 `fail_reason_code` | `AUTOMATION_TASK_FAIL_REASON_REQUIRED` |
| T6 | `retry` 要求 `is_retryable=true` 且 `attempt_count < max_attempts`（配置默认 3） | `AUTOMATION_TASK_NOT_RETRYABLE` |
| T7 | 外部单号重复创建 → 返回既有任务（`duplicate=true`），不新建 | — |
| T8 | `source_ref` 只读；不复制来源单据状态 | — |

### 3.4 `equipment.equipment_kind`（扩展）

`equipment.yaml` 在 `asset_class` 之后新增可空枚举（`enum_type_id: equipment_kind`）：

`CONVEYOR / ASRS / SHUTTLE / SORTER / LIFT / AGV_AMR / AUTOSTORE / ROBOT / INSPECTION / PACKAGING / OTHER`

- 可空；仅 `asset_class='PRODUCTION'` 时**建议**填（服务提示，不硬约束）。
- 不参与任何状态机；只做分类、筛选、适配器路由。
- 生产与仓储共用：`PACKAGING` 同时服务产线包装与仓内复核打包。

### 3.5 `reason_codes` 扩展：`is_system` + `automation_task` scope

1. `reason_code.yaml` 新增字段 `is_system`（boolean，默认 false，只读：`immutable: true` + `ui.readOnly: true`）。
2. `scope` 枚举增加 `automation_task / 自动化任务`；`equipment / 设备` 由 P1 已加，不重复。
3. 系统码标记：`UPDATE reason_codes SET is_system=1 WHERE scope='equipment' AND code='UNATTRIBUTED'`（幂等）。
4. 人工选择器口径：原因码 options 按 `is_system=0` 过滤；字典维护页仍可见（治理需要），`UNATTRIBUTED` 行标注「系统专用」。
   - 实现现状：P2 未新增独立 options 端点（交付清单不含），当前无原因码选择器 UI 消费；过滤规则在停机关闭/任务失败选择器接入时于查询条件落地。
5. 任务失败原因种子（`scope='automation_task'`, `category='exception'`）：

| code | name |
|---|---|
| `EQUIPMENT_FAULT` | 设备故障 |
| `TASK_TIMEOUT` | 任务超时 |
| `TARGET_OCCUPIED` | 目标位占用 |
| `PATH_BLOCKED` | 路径阻塞 |
| `ITEM_MISSING` | 物料缺失 |
| `OTHER` | 其他 |

### 3.6 `resource_group.work_center_kind`（可裁剪）

`resource_group.yaml` 新增可空枚举（`enum_type_id: resource_group_work_center_kind`）：
`process_cell / production_unit / production_line / storage_zone`

- 只做分类/筛选，**不参与归约计算**（归约只认成员关系）。
- 不把 `production_line` 加进 `group_kind`（ISA-95：产线是 Work Center 的类型，不是并列层级）。
- 若评审要求压缩批次，可整项裁剪（§11 B4 标记为可裁剪），不影响 A1–A7 其他交付。

### 3.7 `integration_connection.channel_type`（仅 UI 选项）

- `channel_type` 是 `ui.options` 字符串选择器，**没有 `enum_type_id`、不做 DB 枚举播种**（避免第二真源，见 §12 P1）。
- 选项扩为：`webhook / rest / file / b2b / mqtt / opcua`；`description` 同步补「mqtt/opcua 仅登记连接元数据，驱动由客户项目适配器实现」。
- 字段复用：MQTT Broker URL、OPC UA Endpoint URL 存 `endpoint`；认证存 `auth_type/auth_config`；主题/节点路径存 `device_signal_mapping.tag`；签名与重放窗口复用 `signature_tolerance_seconds`。
- **不新增连接表列**；P2 不建 mqtt/opcua 客户端。

---

## 4. 状态机：`automation_task`

### 4.1 转换表（唯一入口 `AutomationTaskService`）

| 触发 | from | to | 副作用 |
|---|---|---|---|
| 建单（内部/外部） | — | `CREATED` | 取号；外部建单先查 `(external_system, external_ref)` |
| `dispatch` | `CREATED` | `DISPATCHED` | `dispatched_at=now`；`attempt_count+1` |
| 设备/外部系统受理 | `DISPATCHED` | `ACCEPTED` | `accepted_at=now` |
| 开始执行 | `ACCEPTED` | `IN_PROGRESS` | `started_at=now` |
| 执行完成 | `IN_PROGRESS` | `COMPLETED` | `completed_at=now` |
| 执行失败 | `DISPATCHED/ACCEPTED/IN_PROGRESS` | `FAILED` | `completed_at=now` + `fail_reason_code` |
| 取消 | `CREATED/DISPATCHED/ACCEPTED/IN_PROGRESS` | `CANCELLED` | `completed_at=now` |
| `retry` | `FAILED` | `DISPATCHED` | 清 `fail_reason_code/completed_at`；`attempt_count+1` |

### 4.2 幂等与并发

- 状态回报携带 `task_no`（或 `external_system + external_ref`）：同一回报重复到达时，若目标状态 = 当前状态 → `skipped='same_status'`（HTTP 200），不重复写审计。
- 回报携带 `event_id` 时，同时写 `device_event` 回执（`event_type='TASK_EVENT'`、`target_object='automation_task'`、`target_id=task.id`），保证重投不重复处理。
- 状态写入一律 `_apply()` 单点；不 commit，事务由调用方持有。

---

## 5. 服务设计

### 5.1 `meta/services/device_signal_mapping_service.py`

```python
class DeviceMappingError(ValueError): ...

class DeviceSignalMappingService:
    def resolve(self, connection_id: int, tag: str) -> dict   # 命中 is_active=1；未命中抛 UNMAPPED_SIGNAL
    def validate(self, payload: dict) -> dict                 # M1-M4
    def invalidate(self, connection_id: int | None = None)    # 清进程内缓存
```

- 映射为配置数据，CRUD 走通用 BO；本服务只提供解析 + 不变量校验。
- 解析结果缓存（`(connection_id, tag)` → mapping），进程内 LRU，写操作后 `invalidate()`；不做跨进程缓存。

### 5.2 `meta/services/device_event_ingest_service.py`

```python
class DeviceIngestError(ValueError):
    def __init__(self, code, message, status=422, details=None): ...

class DeviceEventIngestService:
    def ingest(self, connection_code: str, body: dict) -> dict
```

处理顺序（固定）：

1. 连接解析：`code` 存在、`enabled=1`、`direction ∈ (inbound, both)` → 否则 `DEVICE_CONNECTION_DIRECTION_DENIED`。
2. 校验 `event_id / event_type / occurred_at`（E2/E5）；`STATE` → E4。
3. **幂等**：查 `(connection_id, event_id)`；命中直接返回首次回执（`duplicate=True`，不再处理）。
4. 映射解析：`(connection_id, tag)` 未命中 → 落 `device_event(REJECTED, UNMAPPED_SIGNAL)` + 422。
5. **抢占回执**：同一事务 `INSERT device_events(status='APPLIED')`；唯一键冲突 → 读既有回执返回 `duplicate=True`（并发重投也只处理一次）。
6. **业务应用**（`SAVEPOINT biz` 内）：失败 → `ROLLBACK TO biz`，把回执改为 `status='REJECTED'` + `error_code`，**提交后**返回 4xx（回执必须留痕，不能随业务回滚）。
   - `DOWNTIME_START`：`EquipmentDowntimeService.open(equipment_id, source='IOT', start_at=occurred_at, reason_code=body.reason_code or 'UNATTRIBUTED')`；`target_object='equipment_downtime'`。
   - `DOWNTIME_END`：取该设备进行中停机；无 → REJECTED `NO_OPEN_DOWNTIME`；有 → `close(end_at=occurred_at, reason_code=body.reason_code or 该停机现有原因 or 'UNATTRIBUTED')`，**显式传值**以满足 D4。
   - `MEASUREMENT`：用映射的测量点（`object_type/object_id/characteristic_id/uom_id`）写 `measurement_record`，`source='IOT'`、`source_ref=event_id`、`observed_at=occurred_at`；`target_object='measurement_record'`。
7. **成功**：回填 `target_object/target_id`，提交；返回 `{'event_id','status','target_object','target_id','duplicate','error_code'}`。

### 5.3 `meta/services/automation_task_service.py`

```python
class AutomationTaskService:
    def create(self, payload: dict, *, external: bool = False) -> dict
    def dispatch(self, task_id: int) -> dict
    def accept(self, task_id: int) -> dict
    def start(self, task_id: int) -> dict
    def complete(self, task_id: int) -> dict
    def fail(self, task_id: int, fail_reason_code: str) -> dict
    def cancel(self, task_id: int) -> dict
    def retry(self, task_id: int) -> dict
    def report(self, task_no: str, to_status: str, *, reason_code=None,
               occurred_at=None, event_id=None) -> dict   # 入站回报统一入口
```

- `create(external=True)`：先按 `(external_system, external_ref)` 查重，命中返回既有任务；否则取号插入。
- 所有转换先查当前状态，非法 → `AUTOMATION_TASK_TRANSITION_INVALID`；同状态 → `skipped`。
- `max_attempts` 读取配置 `device_integration.task_max_attempts`（默认 3）。

### 5.4 `meta/services/equipment_group_runtime_service.py`

```python
class EquipmentGroupRuntimeService:
    def kpi(self, group_id: int, start, end) -> dict
    def descendants(self, group_id: int) -> list[int]   # 设备 id 集合
```

- `descendants`：BFS `resource_group.parent_group_id` + `resource_group_members`，`membership_mode` 决定用 children 还是 members；`visited` 集合防环；深度上限 8。
- 设备映射：`resource_group_members.resource_id → equipment.resource_id`（唯一索引），忽略非在役设备。
- 区间并集：取窗口内所有 `unplanned` 停机（P1 表），裁剪到 `[start, end]`，按 `start_at` 排序后合并重叠，`union_minutes = Σ 合并后区间`。
- `bottleneck`：按子组/设备分别算并集，取最大者；`is_bottleneck=1` 只作展示提示，不作为计算依据。
- 响应：`observed_minutes / unplanned_minutes / unplanned_events / mttr_minutes / mtbf_minutes / unplanned_availability_pct / bottleneck / formula_version='p2_group'`。
  - `mttr_minutes = unplanned_minutes / unplanned_events`（事件数取合并后区间数）；
  - `mtbf_minutes = (observed_minutes - unplanned_minutes) / unplanned_events`；
  - `unplanned_events = 0` 时两项均返回 `null`（不返回 0，避免误读）。
- **不落聚合表**：所有值读时派生；`observed_minutes = (end-start)/60`，7×24 口径（无班次日历）。

### 5.5 P1 服务的 2 处修改

| 文件 | 修改 |
|---|---|
| `equipment_downtime_service.py` | D7 语义收窄：`source='IOT'` 允许**内部入站通道**传入（新增私有参数 `_system=True`）；人工 action 仍拒收。`reason_code` 缺省时由入站服务填 `UNATTRIBUTED`，服务本身不改默认值。 |
| `equipment_status_service.py` | 不改逻辑；`DOWNTIME_STATUS_MAP` 与 `recompute()` 由入站停机复用。 |

> 设备状态唯一写入口不变：入站只写停机事实，状态仍由 `EquipmentStatusService.recompute()` 派生。

---

## 6. 入站 API 与幂等

### 6.1 `POST /api/v2/device/events`

**认证**：`X-Connection-Code` + `X-Timestamp` + `X-Signature`（HMAC-SHA256(body, secret)，复用 `signature_tolerance_seconds`，默认 300s）。

**请求体**

```json
{
  "event_id": "gw01-20261130-000123",
  "event_type": "DOWNTIME_START",
  "tag": "LINE1.CV01.BLOCK",
  "occurred_at": "2026-11-30T10:15:00+08:00",
  "quality": "GOOD",
  "reason_code": "UNATTRIBUTED",
  "value": null,
  "payload": {"plc": "S7-1500", "block_code": "E1042"}
}
```

- `MEASUREMENT` 用 `value`（数值或文本）；`DOWNTIME_*` 忽略 `value`。
- 幂等键：`(connection_id, event_id)`；重复请求返回 `200 {duplicate: true, ...首次回执}`。
- 无映射：`422 {error_code: "UNMAPPED_SIGNAL"}`，同时 `device_events` 留 REJECTED 行。
- 未带 `reason_code` 的停机事件：服务端填 `UNATTRIBUTED`（D4 满足）；人工补原因走 P1 关闭动作或看板编辑。

### 6.2 任务端点

| 端点 | 用途 | 幂等 |
|---|---|---|
| `POST /api/v2/device/tasks` | 外部系统建单（`external_system + external_ref`） | 命中已有 → `duplicate=true` |
| `POST /api/v2/device/tasks/<task_no>/events` | 状态回报（`accepted/started/completed/failed`） | 同状态 → `skipped`；带 `event_id` → 回执去重 |

### 6.3 错误码与 HTTP

| 错误码 | HTTP | 场景 |
|---|---|---|
| `DEVICE_CONNECTION_DIRECTION_DENIED` | 403 | 连接禁用或方向不符 |
| `UNMAPPED_SIGNAL` | 422 | tag 无启用映射 |
| `EVENT_ID_INVALID` | 422 | event_id 空/非法 |
| `EVENT_TIME_INVALID` | 422 | occurred_at 超前 5 分钟 |
| `EVENT_TYPE_NOT_ENABLED` | 422 | STATE 等未启用类型；事件端点收到 TASK_EVENT |
| `DEVICE_MAPPING_*` | 422 | 映射保存校验（M1–M3） |
| `NO_OPEN_DOWNTIME` | 409 | 结束事件但无进行中停机 |
| `EQUIPMENT_DOWNTIME_*` | 409 | 沿用 P1 停机守卫错误码 |
| `AUTOMATION_TASK_*` | 409/422 | 任务转换/校验错误 |

---

## 7. 动作与权限

### 7.1 动作（`automation_task.yaml` → `action_runtime`）

| action_ref | handler | permission | 输入 |
|---|---|---|---|
| `automation_task.dispatch` | `meta.services.automation_task_actions:dispatch_handler` | `automation_task:dispatch` | `id` |
| `automation_task.cancel` | `...:cancel_handler` | `automation_task:cancel` | `id` |
| `automation_task.retry` | `...:retry_handler` | `automation_task:retry` | `id` |

### 7.2 权限（单段式 `{bo}:{action}`，字面量）

`automation_task:read/create/update/dispatch/cancel/retry`、`device_signal_mapping:read/create/update`、`equipment_runtime:read`（P1 已有，组看板复用）。

### 7.3 前端

| 页面 | 内容 |
|---|---|
| 信号映射列表 | BO 默认列表/表单（`ui_view_config` 三态齐全）；列：连接、tag、类型、设备、测量点、启用 |
| 自动化任务列表 | BO 默认列表；状态筛选、失败原因、重试/取消按钮（按权限） |
| 产线可用率卡片 | 挂 P1 设备看板：可选 `resource_group` + 时间窗 → 并集可用率 + 瓶颈子节点 |

---

## 8. 迁移 v415

文件：`meta/migrations/v415__device_integration_p2.py`

| 步骤 | 内容 | 幂等策略 |
|---|---|---|
| 1 | 幂等 `ALTER`：`equipment.equipment_kind`、`resource_groups.work_center_kind`、`reason_codes.is_system`（默认 0） | `PRAGMA table_info` 逐列判断（v383 范式） |
| 2 | 新表 `device_signal_mappings / device_events / automation_tasks` + 索引 | 由 YAML 经 `schema_generator` 推导（新库快照 + 老库同步），迁移不写 DDL |
| 3 | 枚举播种：`equipment_kind`（11）、`reason_code_scope.automation_task`、`resource_group_work_center_kind`（4） | 枚举类型/值存在即 `[SYNC]`（v391 范式） |
| 4 | 原因码播种：`automation_task` 6 条失败原因；`UNATTRIBUTED` 置 `is_system=1` | `(scope, code)` 存在即跳过 / UPDATE |
| 5 | 权限：`automation_task:read/create/update/dispatch/cancel/retry`、`device_signal_mapping:read/create/update` | 查 `permissions.code` 再补 |
| 6 | 菜单：`automation-task`、`device-signal-mapping`（挂 `system` 分组；平台无独立「集成」分组）+ `menu_permissions` | 存在即 `[SYNC]`；管理员角色授权 |
| 7 | 序列：`AUTOMATION_TASK_NO` 由 YAML `seeds.numbering` 声明，引擎按需建行 | 引擎幂等 |

- `verify()`：3 列存在、3 张表存在、枚举值与 YAML 逐字一致、6 条任务原因码齐全、`UNATTRIBUTED.is_system=1`、菜单启用、权限存在。
- `rollback()`：删本次播种的枚举值/原因码/菜单/权限；新增列与表不回滚（SQLite 限制，返回 False 并提示「需重建」）。
- 迁移后**直查 DB 取证**（脚本输出不算）。

---

## 9. 测试计划

| 文件 | 用例 |
|---|---|
| `meta/tests/service/test_device_signal_mapping_service.py` | ① 命中/未命中 ② M1 无目标被拒 ③ M2/M3 类型-目标不匹配被拒 ④ 连接方向不符被拒 ⑤ 缓存失效后新值生效 |
| `meta/tests/service/test_device_event_ingest_service.py` | ① 重投同一 `event_id` 返回 duplicate 且不重复写停机 ② 无映射落 REJECTED ③ DOWNTIME_START 自动开 `UNATTRIBUTED` ④ DOWNTIME_END 无进行中 → `NO_OPEN_DOWNTIME` ⑤ MEASUREMENT 写 `measurement_record` 且 `source_ref=event_id` ⑥ `STATE` 拒收 ⑦ 时间超前拒收 |
| `meta/tests/service/test_automation_task_service.py` | ① 7 态全路径 ② 非法转换被拒 ③ `external_ref` 重投返回既有任务 ④ fail 缺原因被拒 ⑤ retry 检查 is_retryable/attempt_count ⑥ 终态不可转 |
| `meta/tests/api/test_device_ingest_api.py` | ① 签名错误 401 ② 方向不符 403 ③ 无映射 422 且留痕 ④ 重投 200 duplicate ⑤ 任务建单/回报幂等 |
| `meta/tests/service/test_equipment_group_runtime_service.py` | ① 两子设备重叠区间只算一次（并集） ② 非重叠相加 ③ 窗口裁剪 ④ 父组含子组（防环） ⑤ 空成员返回零值而非异常 |
| `meta/tests/migrations/test_v415_device_integration.py` | ① 二次执行幂等 ② 3 列/3 表/枚举/原因码齐全 ③ `UNATTRIBUTED.is_system=1` |
| `meta/tests/service/test_equipment_kind_compat.py` | `asset_class='PRODUCTION'` 未填 `equipment_kind` 只提示不拒绝；枚举值加载校验 |

统一入口（禁 pytest）：

```
python d:\filework\test.py --file meta/tests/service/test_device_signal_mapping_service.py
python d:\filework\test.py --file meta/tests/service/test_device_event_ingest_service.py
python d:\filework\test.py --file meta/tests/service/test_automation_task_service.py
python d:\filework\test.py --file meta/tests/api/test_device_ingest_api.py
python d:\filework\test.py --file meta/tests/service/test_equipment_group_runtime_service.py
python d:\filework\test.py --file meta/tests/migrations/test_v415_device_integration.py
python d:\filework\test.py --file meta/tests/service/test_equipment_kind_compat.py
```

回归（触及设备/字典/集成）：`test_schema_single_source.py`、`test_schema_enum_consistency.py`、`test_service_style_guard.py`、`test_integration_api.py`、`test_asset_lifecycle_service.py`、`test_status_write_boundary.py`、P1 的 4 个测试文件。

---

## 10. 验收标准

1. **黄金链路**（研究 §7 口径）：一条输送线堵塞 → 网关 `POST /device/events`（DOWNTIME_START）→ 映射到设备 → 自动开 `UNATTRIBUTED` 停机 → 状态变 `DOWN` → 人工补原因关闭 → 产线可用率变化。全链路 1 个测试 + 1 次手工验收。
2. 同一 `event_id` 重投 10 次：`device_events` 仍 1 行，停机仍 1 条。
3. 无映射 tag：返回 422 且 `device_events` 有 REJECTED 行（可查询）。
4. `automation_task` 7 态全路径可走通；`external_ref` 重投不新建。
5. 产线归约：两条子设备重叠 30min 的停机，产线停机计 30min（不是 60min）。
6. 枚举/原因码/表结构 `verify()` 通过，且二次执行迁移 DB 终态一致。
7. 全仓 `operational_status` 仍只有 1 个写入口（P1 扫描用例继续通过）。

---

## 11. 交付批次（建议提交拆分）

| 批次 | 内容 | 可独立验收 |
|---|---|---|
| B1 数据层 | 3 个 YAML + 2 处字段扩展 + `reason_codes.is_system` + v415 | 迁移 verify 通过 |
| B2 入站内核 | `DeviceSignalMappingService` + `DeviceEventIngestService` + P1 D7 收窄 + `POST /device/events` | 黄金链路 1–3 条 |
| B3 任务内核 | `AutomationTaskService` + 动作 handler + 2 个任务端点 | 任务 7 态 + 幂等 |
| B4 层级归约 | `EquipmentGroupRuntimeService` + group KPI 端点 + 看板卡片（`work_center_kind` 可裁剪） | 并集算法用例 |
| B5 前端与收尾 | 两个 BO 列表页签 + 权限/菜单 + 回归 | 全量验收 |

---

## 12. 单一事实规范审视（SSOT）

### 12.1 事实所有权矩阵

| # | 事实 | 唯一真源 | 唯一写入方 | 存储形态 |
|---|---|---|---|---|
| G1 | 连接配置 | `integration_connection` | 集成模块 API | 表 |
| G2 | 信号映射 | `device_signal_mappings` | 通用 BO（校验服务） | 表 |
| G3 | 入站事件是否已处理 | `device_events(connection_id, event_id)` | `DeviceEventIngestService` | 表（唯一索引） |
| G4 | 停机事实 | `equipment_downtimes`（P1） | `EquipmentDowntimeService` | 表 |
| G5 | 设备运行状态 | 派生（P1 F7） | `EquipmentStatusService` | 物化列 |
| G6 | 任务状态 | `automation_tasks.status` | `AutomationTaskService` | 列 |
| G7 | 外部任务身份 | `(external_system, external_ref)` | 同上 | 唯一索引 |
| G8 | 设备子类型 | `equipment.equipment_kind`（枚举 = YAML） | 通用 BO | 列 + 枚举 |
| G9 | 工作中心分类 | `resource_groups.work_center_kind` | 通用 BO | 列 + 枚举 |
| G10 | 产线可用率 | 读时派生（G4 区间并集） | 无 | 不落库 |
| G11 | 原因字典 | `reason_codes`（scope 枚举 = YAML） | 迁移播种 / 后台维护 | 表 + 枚举 |
| G12 | 原始报文 | 客户网关 | 平台外 | 不落平台 |

### 12.2 多源冲突与裁决

| 编号 | 问题 | 后果 | 裁决 |
|---|---|---|---|
| P1 | `channel_type` 是 UI options，不是 DB 枚举 | 若再建 enum_type 会出现两个真源 | 只扩 `ui.options` + `description`；**不建枚举类型、不播种** |
| P2 | 平台已有「入站暂存」表 | 再建一张原始报文表职责重叠 | `device_events` 只存**归一化摘要 + 回执状态**，明文报文归网关；字段命名避开 `raw_*` |
| P3 | `UNATTRIBUTED` 需要「人工不展示」但字典无 `is_system` | 靠前端硬过滤会漏 | 加 `reason_codes.is_system`；options 接口默认过滤；字典页可见并标注 |
| P4 | `payload` JSON 易变成影子列 | 业务查询依赖 JSON 后无法治理 | `payload` 只放设备私有字段；可查询字段必须建列（评审 checklist 项） |
| P5 | PLC 状态事件是否直接写 `operational_status` | 破坏 P1 唯一写入口 | P2 拒收 `STATE`；P3 适配器只能经 `EquipmentStatusService` 评估后写入 |
| P6 | 产线归约要不要落聚合表 | 双写 + 重算漂移 | **不落表**，读时派生；`formula_version` 回显 |
| P7 | `external_ref` 与 `task_no` 都像幂等键 | 口径混用 | `task_no` = 我方对外幂等键（下发）；`(external_system, external_ref)` = 外部来单去重键 |
| P8 | `work_center_kind` 与 `group_kind` 并存 | 概念重叠 | `group_kind` 表「是什么组」，`work_center_kind` 表「哪种工作中心」；不把产线加进 `group_kind` |
| P9 | 设备事件与停机/读数双写 | 部分成功导致事实不一致 | 回执与业务同事务；失败补偿为 REJECTED（保留错误码） |
| P10 | 组树可能成环 | BFS 死循环 | `visited` + 深度上限 8，超限抛 `GROUP_HIERARCHY_CYCLE` |

---

## 13. 评审项（默认值已采纳，2026-11-30）

> 下列 6 项按建议值直接进入实现；如评审需要变更，只影响对应批次，不阻塞骨架。

| # | 问题 | 采纳值 |
|---|---|---|
| P2-Q1 | `task_type` 是否包含生产语义（`PROCESS`） | 含；`MOVE/RETRIEVE/STORE/SORT/CHARGE/PROCESS/OTHER`，包装暂归 `OTHER` 或 `PROCESS` |
| P2-Q2 | `fail_reason_code` 复用 `reason_codes` 还是独立枚举 | 复用（新增 scope `automation_task`），与 P1 停机原因同规 |
| P2-Q3 | P2 是否开放外部建单/状态回报端点 | 开放（否则 `external_ref` 无消费方），限 `automation_task:*` 权限 |
| P2-Q4 | `device_events.payload` 是否保留摘要 | 保留 ≤4KB 脱敏摘要；原文不落平台 |
| P2-Q5 | 组可用率是否 P2 出前端卡片 | 出只读卡片，挂 P1 看板；不出趋势图 |
| P2-Q6 | `work_center_kind` 是否本批交付 | 建议本批（1 字段 + 1 枚举），若压缩批次可裁剪 |