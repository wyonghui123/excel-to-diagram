# 设备运行时切片（P1）实现规格：停机台账 + 运行状态机

> 版本 v1.2 · 2026-11-30 · 状态：待评审（未实现、未提交）
> v1.1：新增附录 B（单一事实规范审视 + 实现级细化）；§13 三项已裁决，与附录 B 冲突时以 B 为准。
> v1.2：迁移号 v400 → **v414**（v400–v413 已被占用）；§5.1 增系统原因码 `UNATTRIBUTED`；附录 B8 三条已裁决并落定。
> 上游研究：[设备层集成待办：头部产品对标研究](file:///d:/filework/excel-to-diagram/docs/specs/research-device-layer-integration-vendors-2026-11-30.md) §2/§3/§10
> 上游计划：[plan-work-order-closure-2026-11-28.md](file:///d:/filework/excel-to-diagram/docs/specs/plan-work-order-closure-2026-11-28.md)（设备层/IoT 单独立项）
> 资产域承诺：[plan-asset-management-p0-implementation-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/plan-asset-management-p0-implementation-2026-11-22.md) L631-634（P1 补 `equipment_downtime`）

---

## 0. 实现契约摘要（≤50 行，实现期只读本节）

**目标**：让「设备停机」成为可统计的事实，让 `equipment.operational_status` 有唯一写入方。

**新增对象**
1. `equipment_downtime`（表 `equipment_downtimes`）：停机事件流。`end_at IS NULL` = 进行中。
2. `equipment_status_service`：`operational_status` 唯一写入方，按事实重算。
3. `equipment_runtime_api`：只读看板 / KPI 聚合接口。

**状态集合**（扩 `equipment.operational_status`，共 6 态）
`RUNNING / IDLE / SETUP / DOWN / MAINTENANCE / OFFLINE`

**停机类型 → 状态映射**
| downtime_type | 状态 |
|---|---|
| `unplanned` | `DOWN` |
| `changeover` | `SETUP` |
| `planned` | `MAINTENANCE` |

**重算优先级**（`resolve()` 从高到低）
`OFFLINE`（生命周期不在 INSTALLED/IN_SERVICE，或已退役）> 进行中停机映射态 > `IDLE`
`RUNNING` 只由报工成功直接写入，不参与 resolve（P1 不做定时器）。

**硬约束**
- 同一设备同时最多 1 条进行中停机（服务守卫 + 部分唯一索引不可用时的等价校验）。
- 停机区间不得重叠；`end_at >= start_at`。
- 关闭后不可改 `start_at/end_at/downtime_type`；不允许物理删除。
- 原因码复用 `reason_codes`（新增 `scope='equipment'`），不做新枚举。
- `source='IOT'` 在 P1 只允许枚举存在，写入一律拒绝（P2 接入契约再开放）。
- 不为设备层新增身份；不自动开维护工单；时长不落存储列。
- 新增迁移号：**v414**；不写 DDL（由 YAML 推导）。

**交付清单**
YAML(`equipment_downtime` + `equipment` 扩枚举/动作/页签) → v414 → 2 个服务 → 3 个 action handler → 1 个 API → 1 个前端只读看板 → 4 个测试文件。

---

## 1. 背景与证据链

| 事实 | 证据 |
|---|---|
| 停机目前只有占位追溯，无实体 | `meta/services/case_executors/maintenance.py` L12-16、L159-176（返回 `note: P0 只做追溯记录`） |
| `operational_status` 无运行时写入方 | `meta/services/asset_lifecycle_service.py` 仅在创建/退役时置 `None`；`meta/schemas/equipment.yaml` L230-262 标注为投影 |
| 枚举只有 4 态 | `equipment.yaml` L238-250（RUNNING/IDLE/DOWN/MAINTENANCE） |
| 生产任务有执行资源，可反查设备 | `meta/schemas/production_task.yaml` L176-186（`resource_id`）；`equipment.yaml` L806-812（`resource_id` 唯一） |
| 原因码字典已存在且含 `downtime` 分类 | `meta/schemas/reason_code.yaml` L67-110（scope 枚举）、L165-167（category=downtime） |
| 动作运行期声明范式 | `equipment.yaml` L1181-1320（`action_runtime` + handler + `input_schema`） |

头部结论（详见研究报告）：停机是事件流（Fiix/Limble/MaintainX 事件 + 原因码 + MTTR/MTBF）；运行状态是受控状态机（PackML/ISA-TR88）；超差与越限先记录后动作。

---

## 2. 范围与非范围

### 2.1 在范围内
1. `equipment_downtime` 业务对象（YAML + 表 + UI 配置）。
2. 停机开/关服务 + 区间与唯一性守卫。
3. `operational_status` 6 态状态机 + 唯一写入方 + 事件驱动重算。
4. 原因码 `scope='equipment'` 新值 + 停机原因种子。
5. 设备详情「停机历史」页签（只读）+ 设备动作「报停机 / 结束停机」。
6. 只读看板接口 + 看板页面（当前状态 / 进行中停机 / 区间停机分钟 / MTTR / MTBF / 可用率）。
7. 退役 → `OFFLINE` 钩子；报工成功 → `RUNNING` 机会性钩子。
8. `record_downtime` case 动作改为真实写停机事件。

### 2.2 不在范围内（明确不做）
- OPC UA / MQTT 驱动、网关、`device_signal_mapping`（P2 接入契约切片，研究见 [仓库自动化 / PLC 集成层](file:///d:/filework/excel-to-diagram/docs/specs/research-warehouse-automation-integration-2026-11-30.md) §7）。
- `source='IOT'` 的写入通道与幂等入库 API。
- 阈值穿越事件、warning/action 两级告警、自动开维护工单（P3）。
- `work_center` / `work_unit` 新实体与 ISA-95 层级补全（P2）。
- 班次日历、OEE 损失桶、计划停机窗口主数据。
- 定时器/后台任务自动把 `RUNNING` 降为 `IDLE`。

---

## 3. 数据模型：`equipment_downtime`

### 3.1 字段（`meta/schemas/equipment_downtime.yaml`）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int | 是 | 主键 |
| `downtime_no` | string(32) | 是 | 业务编号，唯一、不可改；序列 `EQUIPMENT_DOWNTIME_NO` = `ED-{DATE:yyyyMMdd}-{SEQ:4}` |
| `equipment_id` | int | 是 | 设备引用（真 FK，restrict） |
| `start_at` | datetime | 是 | 停机开始（事实，关闭后不可改） |
| `end_at` | datetime | 否 | 空 = 进行中 |
| `downtime_type` | string(20) | 是 | `unplanned / changeover / planned`，默认 `unplanned` |
| `reason_code_id` | int | 否 | 原因码引用（弱引用 `reason_codes.id`） |
| `reason_code` | string(30) | 否 | 原因码快照（`reason_codes.code`） |
| `reason_name` | string(100) | 否 | 原因名称快照（报表免 join；字典改名不回写） |
| `source` | string(16) | 是 | `MANUAL / WORK_ORDER / IOT`，默认 `MANUAL`；P1 拒收 `IOT` |
| `work_order_id` | int | 否 | 关联维保工单（真 FK 可空，restrict） |
| `comment` | string(500) | 否 | 备注 |
| `created_at` / `updated_at` | datetime | — | `audit_aspect` 维护 |

**不落字段**：`duration_minutes`、`is_open`、`status` —— 全部由区间派生（与「水位只读派生」一致）。

### 3.2 索引

| 索引 | 字段 | 唯一 | 用途 |
|---|---|---|---|
| `uk_equipment_downtime_no` | `downtime_no` | 是 | 业务编号 |
| `ix_equipment_downtime_equip_start` | `equipment_id, start_at` | 否 | 按设备倒序列表 / 区间查询 |
| `ix_equipment_downtime_equip_end` | `equipment_id, end_at` | 否 | 进行中（`end_at IS NULL`）扫描 |
| `ix_equipment_downtime_type_start` | `downtime_type, start_at` | 否 | 看板按类型聚合 |

> 平台索引无法表达 `WHERE end_at IS NULL` 的部分唯一约束，**「同时最多一条进行中」由服务守卫落地**（与 `equipment_installations` 的处理同规）。

### 3.3 不变量（服务守卫）

| 编号 | 不变量 | 违反时错误码 |
|---|---|---|
| D1 | 同一设备最多 1 条 `end_at IS NULL` | `EQUIPMENT_DOWNTIME_ALREADY_OPEN` |
| D2 | 同设备区间不重叠：`new.start < old.end` 且 `new.end > old.start` | `EQUIPMENT_DOWNTIME_OVERLAP` |
| D3 | `end_at >= start_at` | `EQUIPMENT_DOWNTIME_TIME_INVALID` |
| D4 | 关闭时 `unplanned` / `planned` 必须有原因码；`changeover` 可空 | `EQUIPMENT_DOWNTIME_REASON_REQUIRED` |
| D5 | 已关闭记录不可再关闭、不可改事实字段 | `EQUIPMENT_DOWNTIME_CLOSED` |
| D6 | 禁止物理删除（`deletion_policy.mode = restrict`，无 delete 动作） | — |
| D7 | `source='IOT'` 在 P1 拒收 | `EQUIPMENT_DOWNTIME_SOURCE_UNSUPPORTED` |
| D8 | 设备生命周期为 `RETIRED/SCRAPPED` 时不得新开停机 | `EQUIPMENT_DOWNTIME_EQUIPMENT_RETIRED` |

---

## 4. 状态机：`operational_status`

### 4.1 状态集合（YAML 扩枚举）

| 值 | 标签 | 颜色 | 语义 |
|---|---|---|---|
| `RUNNING` | 运行 | success | 正在生产（报工写入） |
| `IDLE` | 空闲 | info | 可生产但无任务（默认回退态） |
| `SETUP` | 换型 | warning | 换型/调试停机 |
| `DOWN` | 停机 | danger | 非计划停机 |
| `MAINTENANCE` | 维保中 | warning | 计划保养 / 维修 |
| `OFFLINE` | 离线 | info | 库存/草稿/已退役，不参与可用率 |

### 4.2 转换表（全部经 `EquipmentStatusService`）

| 触发 | 目标 | source_ref |
|---|---|---|
| 开停机 `unplanned` | `DOWN` | `equipment_downtime:<id>` |
| 开停机 `changeover` | `SETUP` | 同上 |
| 开停机 `planned` | `MAINTENANCE` | 同上 |
| 关停机 | `resolve()`（→ `IDLE` / `OFFLINE`） | 同上 |
| 设备退役/报废 | `OFFLINE` | `equipment:<id>` |
| 报工成功且能反查设备 | `RUNNING` | `production_task:<id>`（仅在无进行中停机时） |
| 手动修正 | `IDLE` / `OFFLINE` 白名单 | `manual` |

`resolve()` 优先级：`OFFLINE` > 进行中停机映射态 > `IDLE`。**`RUNNING` 不参与 resolve**（避免无定时器时状态抖动）。

### 4.3 唯一写入方与审计

- 唯一写库点：`EquipmentStatusService._apply()` → `ds.update('equipment', id, {'operational_status': ...})`，不单独 commit。
- 转换审计复用 `equipment` 的 `audit_aspect`（`update.fields: changed_only`），`audit_log` 即转换日志，**P1 不新增状态日志表**。
- 目标状态与现值相同：不写库，返回 `{'skipped': 'same_status'}`（幂等）。
- 已退役设备：除 `OFFLINE` 外的目标一律跳过并返回 `{'skipped': 'equipment_offline'}`。

---

## 5. 原因码：复用 `reason_codes`

### 5.1 改动

1. `reason_code.yaml` 的 `scope.enum_values` 增加 `equipment / 设备`（`value_help.enum_type_id = reason_code_scope`）。
2. 迁移 v414 向 `enum_types/enum_values` 幂等播种 `equipment`，与 YAML 完全一致（LINT-2 口径）。
3. 停机原因种子（`scope='equipment'`, `category='downtime'`，`(scope, code)` 幂等）：

| code | name |
|---|---|
| `EQUIP_FAILURE` | 设备故障 |
| `TOOL_FAILURE` | 工装/模具故障 |
| `MATERIAL_SHORTAGE` | 缺料 |
| `CHANGEOVER` | 换型/调试 |
| `NO_OPERATOR` | 无操作员 |
| `PLANNED_MAINT` | 计划保养 |
| `UTILITY_OUTAGE` | 水电气异常 |
| `OTHER` | 其他 |
| `UNATTRIBUTED` | 未归因（系统专用） |

> `UNATTRIBUTED` 为**系统原因码**（2026-11-30 裁决 Q4）：仅 PLC/IoT 自动事件或系统自动关闭时写入，人工选择器不展示。
> D4 不变——关闭时仍要求原因码，系统自动填 `UNATTRIBUTED` 即满足；`attributed` 由 `reason_code != 'UNATTRIBUTED'` 派生，**不落列、零逻辑改动**。
> P1 只播种该行；UI 过滤（`is_system`）随 P2 入站通道一起交付（见 P2 spec §3.5）。

### 5.2 引用规则

- 写库时同时落 `reason_code_id` + `reason_code` + `reason_name` 快照（与业务表「code 快照」口径一致）。
- 原因码停用不影响历史引用；新建/关闭时按 `is_active=1` 过滤。

---

## 6. 服务设计

### 6.1 `meta/services/equipment_downtime_service.py`

```python
class EquipmentRuntimeError(ValueError):
    def __init__(self, code: str, message: str, details: dict | None = None): ...

class EquipmentDowntimeService:
    def __init__(self, data_source=None): ...
    def open(self, equipment_id, *, downtime_type='unplanned', start_at=None,
             reason_code=None, work_order_id=None, source='MANUAL',
             comment=None) -> dict
    def close(self, downtime_id, *, end_at=None, reason_code=None,
              comment=None) -> dict
    def list_open(self, equipment_id=None, org_id=None) -> list[dict]
```

- `open`：校验 D1/D2/D3/D7/D8 → 取号（`NumberSequenceEngine`，事务外）→ `ds.insert` → 调 `EquipmentStatusService.recompute` → 返回记录（含 `id/downtime_no`）。
- `close`：校验 D3/D4/D5 → `ds.update` 写 `end_at`（与原因码快照）→ `recompute`。
- 幂等：`close` 对已关闭记录返回 `EQUIPMENT_DOWNTIME_CLOSED`；`open` 对已存在进行中记录返回 `EQUIPMENT_DOWNTIME_ALREADY_OPEN`（不静默复用，避免误并两段停机）。

### 6.2 `meta/services/equipment_status_service.py`

```python
STATUS_VALUES = ('RUNNING', 'IDLE', 'SETUP', 'DOWN', 'MAINTENANCE', 'OFFLINE')
DOWNTIME_STATUS_MAP = {'unplanned': 'DOWN', 'changeover': 'SETUP', 'planned': 'MAINTENANCE'}

class EquipmentStatusService:
    def resolve(self, equipment_id) -> str
    def recompute(self, equipment_id) -> dict          # resolve + apply
    def transition(self, equipment_id, to_status, *, source, source_ref=None,
                   occurred_at=None) -> dict
```

- `resolve`：读 `equipment.lifecycle_status` + 进行中停机，按 §4.2 优先级返回。
- `recompute`：`transition(..., to_status=resolve(...))`，保留「同状态跳过」语义。
- `transition` 写库后返回 `{'equipment_id', 'from_status', 'to_status', 'skipped'}`。

### 6.3 钩子接线

| 位置 | 改动 |
|---|---|
| `meta/services/asset_lifecycle_service.py` 退役/报废成功处 | 调 `recompute`（→ `OFFLINE`） |
| `meta/services/production_reporting_service.py` `_report` 成功分支 | 由 `production_task.resource_id` 反查 `equipment.resource_id`，若有匹配且无进行中停机 → `transition('RUNNING')`；异常只记 warning |
| `meta/services/case_executors/maintenance.py` `_RecordDowntimeExecutor` | 改为调用 `EquipmentDowntimeService.open(source='WORK_ORDER', reason_code=..., work_order_id=...)`，删除「P0 只做追溯」注释与占位返回 |

> 钩子一律在调用方事务内执行、不自行 commit；失败不得回滚主业务（`try/except` + `logger.warning`），除停机服务自身的守卫错误需上抛。

---

## 7. API 与动作

### 7.1 动作（`equipment.yaml` → `action_runtime`）

| action_ref | handler | permission | 输入 |
|---|---|---|---|
| `equipment.open_downtime` | `meta.services.equipment_runtime_actions:open_downtime_handler` | `equipment:update` | `equipment_id`, `downtime_type`, `start_at?`, `reason_code?`, `work_order_id?`, `comment?` |
| `equipment.close_downtime` | `...:close_downtime_handler` | `equipment:update` | `equipment_id`（自动取进行中那条）, `end_at?`, `reason_code?`, `comment?` |
| `equipment.set_status` | `...:set_status_handler` | `equipment:update` | `equipment_id`, `operational_status ∈ {IDLE, OFFLINE}`, `comment` |

`set_status` 限制：存在进行中停机时禁止把状态改为非停机映射态；非退役设备禁止改 `OFFLINE`。

### 7.2 只读接口 `meta/api/equipment_runtime_api.py`

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v2/equipment-runtime/board?org_id=&from=&to=` | `equipment_runtime:read` | 按设备一行：当前状态、进行中停机、区间停机分钟、事件数、MTTR、MTBF、可用率 |
| GET | `/api/v2/equipment-runtime/kpi?equipment_id=&from=&to=` | `equipment_runtime:read` | 单设备 KPI |

**KPI 公式**（`from/to` 默认当月；进行中事件按 `min(now, to)` 截断；事件区间裁剪到窗口）：

```
downtime_minutes   = Σ clip(end,start,from,to)
unplanned_minutes  = Σ 同上 where downtime_type='unplanned'
planned_minutes    = Σ 同上 where downtime_type='planned'
changeover_minutes = Σ 同上 where downtime_type='changeover'
event_count        = 窗口内事件数
mttr_minutes       = unplanned_minutes / unplanned_events   (0 事件 → null)
mtbf_minutes       = (observed_minutes - unplanned_minutes) / unplanned_events (0 → null)
availability_pct   = 1 - unplanned_minutes / observed_minutes (observed ≤ 0 → null)
observed_minutes   = to - from
```

> 不用「运行时长」分母：P1 无可靠运行时长来源，用「非计划停机占比」表达可用率，口径在响应里回显 `formula_version='p1'`。

### 7.3 前端

| 位置 | 内容 |
|---|---|
| `equipment.yaml` `ui_view_config.detail.child_sections` | 新增 `equipment_downtime` 页签「停机历史」，`enableDetail: true`、`enableAutoCrud: false`（写入只能走动作） |
| `equipment.yaml` `detail.actions` | 「报停机」「结束停机」按钮，perm `equipment:update` |
| `equipment_downtime.yaml` `ui_view_config` | list（编号/设备/开始/结束/类型/原因/来源/工单）、form（只读字段 + 说明）、detail（字段页）三态齐全 |
| 新页面 `src/views/EquipmentRuntimeBoard.vue` | 只读看板：状态徽标 + 进行中停机时长 + 本月停机分钟 + MTTR/MTBF + 可用率；带 org/日期筛选 |
| 菜单 `equipment-runtime-board` | 「资产管理 → 设备运行时」，perm `equipment_runtime:read`，由 v414 幂等插入 |

---

## 8. 迁移 v414

文件：`meta/migrations/v414__equipment_runtime_p1.py`

| 步骤 | 内容 | 幂等策略 |
|---|---|---|
| 1 | `enum_types` + `enum_values` 播种 `reason_code_scope.equipment` | 存在即 `[SYNC]` |
| 2 | `reason_codes` 播种 8 条停机原因（`scope='equipment'`, `category='downtime'`；7 条业务 + 系统码 `UNATTRIBUTED`，不含 `CHANGEOVER`） | `(scope, code)` 存在即跳过 |
| 3 | `permissions` 补 `equipment_runtime:read`（BO 动作权限由 `ensure_crud_actions` 生成，先查表再补） | 查 `permissions.code` |
| 4 | `menus` 插入 `equipment-runtime-board` + `menu_permissions` | 存在即 `[SYNC]` |

- **不写 DDL**：表结构由 `equipment_downtime.yaml` 经 `schema_generator` 推导（新库快照 + 老库 DDL 同步）。
- `verify()`：断言枚举值存在、8 条原因码齐全、菜单启用、权限存在；`rollback()` 仅删除本次播种的枚举/原因码/菜单，不动业务数据。
- 迁移后必须直查 DB 验证（脚本打印不算取证）。

---

## 9. 测试计划

| 文件 | 用例 |
|---|---|
| `meta/tests/services/test_equipment_downtime_service.py` | ① 开停机生成 `downtime_no` 且状态→DOWN ② D1 重复开被拒 ③ D2 区间重叠被拒 ④ `changeover/planned` → SETUP/MAINTENANCE ⑤ 关闭写 `end_at` 且状态→IDLE ⑥ 二次关闭被拒（D5）⑦ 关闭后改 `start_at` 被拒 ⑧ `source='IOT'` 被拒（D7）⑨ 关闭缺原因码被拒（D4） |
| `meta/tests/services/test_equipment_status_service.py` | ① 优先级：进行中停机时 `recompute` 不被 IDLE 覆盖 ② 退役→OFFLINE ③ 已退役设备 `transition` 跳过 ④ 同状态幂等 `skipped` ⑤ 报工折叠钩子不改有停机设备 |
| `meta/tests/api/test_equipment_runtime_api.py` | ① 两段停机（已关闭）KPI 分钟数/MTTR/MTBF/可用率断言 ② 进行中事件按 `now` 截断 ③ 0 事件返回 `null` 而非 0 ④ 无权限 403 |
| `meta/tests/services/test_case_maintenance_downtime.py` | `record_downtime` 真实落 `equipment_downtimes`（source=WORK_ORDER），重复执行幂等 |

统一入口（禁 pytest）：

```
python d:\filework\test.py --file meta/tests/services/test_equipment_downtime_service.py
python d:\filework\test.py --file meta/tests/services/test_equipment_status_service.py
python d:\filework\test.py --file meta/tests/api/test_equipment_runtime_api.py
python d:\filework\test.py --file meta/tests/services/test_case_maintenance_downtime.py
```

回归（改动触及资产/报工/case）：`test_asset_lifecycle_service.py`、`test_production_reporting_service.py`、`test_case_maintenance_executors.py`、`test_service_style_guard.py`、`test_schema_registry.py`。

---

## 10. 验收标准

- [ ] `equipment_downtime` 表由 YAML 推导生成，字段/索引与 §3 一致。
- [ ] 6 态枚举生效，`equipment` 详情可读可筛。
- [ ] 开/关停机后 `operational_status` 立即正确，`audit_log` 有转换记录。
- [ ] 同一设备并发开停机只有 1 条成功（D1），区间重叠被拒（D2）。
- [ ] 退役设备自动 `OFFLINE`；报工不改有停机/退役设备的状态。
- [ ] 看板接口 KPI 与手算一致（含进行中截断、0 事件 null）。
- [ ] `record_downtime` 不再返回占位 note，真实写入事件。
- [ ] 全部新增测试 + 5 个回归文件通过；无 `pytest` 直调。
- [ ] 迁移连跑两次终态一致；`verify()` PASS。
- [ ] 未改动 `meta/tools/declaration_gate.py`、`MagicMock/`、`public/docs/**/*.mp4`。
- [ ] 未在未经确认前 commit。

---

## 11. 风险与回滚

| 风险 | 等级 | 缓解 |
|---|---|---|
| 新增表/枚举属 schema 变更 | 🟡 | YAML 单一真源 + v414 幂等；旧库增量 DDL 由生成器执行，先本地库演练 |
| 报工钩子影响主事务 | 🟡 | 钩子只做 best-effort `try/except` + warning，不抛错、不 commit |
| 状态被多个钩子反复重算 | 🟢 | 单一写入方 + 同状态跳过；`RUNNING` 不参与 resolve |
| 看板查询慢 | 🟢 | `(equipment_id, start_at)` 索引 + 窗口裁剪；P1 不做物化 |
| 回滚 | — | 回退 YAML/代码；v414 `rollback()` 删枚举/原因码/菜单；停机表保留（无业务回滚需求，数据可留待重放） |

---

## 12. 实现顺序（建议提交拆分）

| 批次 | 内容 |
|---|---|
| B1 | `equipment_downtime.yaml` + `equipment.yaml` 扩枚举/页签/动作声明 + `reason_code.yaml` 加 scope |
| B2 | v414 迁移（枚举/原因码/权限/菜单）+ 生成表验证 |
| B3 | `equipment_status_service.py` + `equipment_downtime_service.py` + 服务测试 |
| B4 | `equipment_runtime_actions.py` + `record_downtime` 改造 + case 测试 |
| B5 | `equipment_runtime_api.py` + KPI 测试 |
| B6 | `EquipmentRuntimeBoard.vue` + `equipment_downtime` UI 配置 |
| B7 | 回归 + 验收 |

---

## 13. 待确认项（评审时定）

1. 看板是否 P1 就出页面，还是先只交 API（本文按「出页面」写，若砍掉则 B6 删、验收对应条目移除）。
2. 停机原因种子 8 条是否接受，还是留空由业务自建。
3. `planned` 停机是否算入「可用率」分母外（当前公式只扣 `unplanned`），若业务要求「计划停机也扣」需改公式为 `1 - (unplanned+planned)/observed`。

> 以上三项已于 2026-11-30 按头部产品取证并裁决（见 `research-device-layer-integration-vendors-2026-11-30.md` 附录 A 与本文附录 B §B7）。

---

## 附录 B：单一事实规范审视 + 实现级细化（v1.1 生效）

### B0 效力与覆盖

附录 B 与 §3–§13 冲突时**以 B 为准**。被覆盖条款：

| 原文位置 | 调整 |
|---|---|
| §3.1 字段表 | 新增 `operational_status_at`（设备侧）；`equipment_downtime` 字段不变 |
| §3.3 不变量 | 新增 D9（source/work_order 互证）、D10（changeover 原因可空、其余必填） |
| §4.2 转换表 | `RUNNING` 改为**参与 resolve**（优先级低于停机），并加 12h 老化兜底 |
| §4.3 唯一写入方 | 补 `operational_status_at` 同写；补「不走 `apply_projection` 的理由」 |
| §6.2 服务签名 | 补 `rebuild()`、`RUNNING_STALE_HOURS`；`resolve()` 改为纯函数 |
| §7.2 KPI 响应 | 补 `planned_minutes / changeover_minutes / unplanned_minutes`，指标更名 |
| §8 迁移 v414 | 「不写 DDL」限定为**新表**；新增列必须幂等 `ALTER TABLE`（v383 范式） |
| §9 测试 | 新增 5 条 SSOT 专项用例 |
| §13 | 三项已裁决，见 §B7 |

### B1 事实所有权矩阵（每条事实只有一个真源）

| # | 事实 | 唯一真源 | 唯一写入方 | 存储形态 | 一致性保证 |
|---|---|---|---|---|---|
| F1 | 设备生命周期 | `equipment.lifecycle_status` | `asset_lifecycle_service` | 列 | 既有规则；本切片只读 |
| F2 | 停机区间 | `equipment_downtimes.start_at / end_at` | `EquipmentDowntimeService` | 列 | D2 不重叠 + D3 时序 |
| F3 | 停机分类 | `equipment_downtimes.downtime_type` | 同上 | 列 | 枚举 3 值；**原因码不重复表达分类** |
| F4 | 停机原因 | `reason_code_id`（引用）+ `reason_code/reason_name`（写入时冻结） | 同上 | 列 + 快照 | 字典改删不回写；快照只读 |
| F5 | 原因码字典 | `reason_codes`（业务行）；scope 枚举 = `reason_code.yaml` | 迁移播种 / 后台维护 | 表 + 枚举 | `(scope, code)` 唯一；YAML 与播种值逐字一致 |
| F6 | 停机编号 | `downtime_no` | `NumberSequenceEngine`（事务外取号） | 列 | 唯一索引；序列配置 = YAML `seeds.numbering` |
| F7 | 运行状态 | **派生**：`lifecycle_status` + 进行中停机 + 报工事实 | `EquipmentStatusService._apply()` | 物化缓存列 `operational_status` | 单入口；`rebuild()` 可全量重建 |
| F8 | 状态写入时间 | `equipment.operational_status_at` | `_apply()` | 列 | 仅状态变化时刷新；用于 12h 老化 |
| F9 | 报工发生 | `production_tasks` 报工记录 | 既有报工服务 | 不复制 | 设备侧只读反查 `equipment.resource_id` |
| F10 | 可用率 / MTTR / MTBF | 读时派生（F2 的区间） | 无 | 不落库 | 响应回显 `formula_version` |
| F11 | 转换审计 | `audit_logs` | `audit_aspect` | 表 | 不新增状态日志表 |
| F12 | 菜单 / 权限 | `menus / menu_permissions / permissions` | v414 幂等播种 | 表 | 迁移是唯一入口 |
| F13 | 备注 / 来源 | `comment / source` | 停机服务 | 列 | D9 约束 source 与 work_order_id |
| F14 | 关联工单 | `work_order_id` | 停机服务 | 列 | D9 互证；不复制工单状态 |

### B2 多源冲突与裁决（审视结论）

| 编号 | 问题 | 后果 | 裁决 |
|---|---|---|---|
| S1 | `RUNNING` 由报工写入，却又不参与 `resolve()`，形成两个状态来源 | 报工后无事件则永久 RUNNING（事实漂移） | **RUNNING 参与 resolve**：优先级 `OFFLINE > 停机映射态 > RUNNING > IDLE`；`operational_status_at` 超 `RUNNING_STALE_HOURS=12` 自动降为 `IDLE`（仅兜底，正常由报工完成事件回落） |
| S2 | `downtime_type=changeover` 与 `reason_code=CHANGEOVER` 同时表达换型 | 同一事实两处定义，统计会双算 | **删除 `CHANGEOVER` 原因种子**；换型只认 `downtime_type`；D10 规定 `changeover` 原因可空 |
| S3 | `source='WORK_ORDER'` 但 `work_order_id` 为空可写入 | 来源与关联互相矛盾 | D9：`WORK_ORDER` 必须有 `work_order_id`（缺则抛 `EQUIPMENT_DOWNTIME_SOURCE_MISMATCH`）；**`MANUAL` 带 `work_order_id` 时服务自动归一为 `WORK_ORDER`**（不拒绝，2026-11-30 裁决 B8-3） |
| S4 | 关闭时传新原因会覆盖开启时原因 | 同一停机两个原因版本 | 仅当开启时原因为空才允许补；否则抛 `EQUIPMENT_DOWNTIME_REASON_LOCKED` |
| S5 | `created_at` 与 `start_at` 都可当「停机时间」 | KPI 口径漂移 | 业务计算**只准** `start_at/end_at`；`created_at` 归审计（用例断言） |
| S6 | `operational_status` 未走平台 `apply_projection` | 疑似第二套投影机制 | **不适用**：框架前提是「子表状态列 + 单因子归约」；本域是生命周期 + 时间性停机 + 报工三类事实联合，且需要 TTL。以「唯一派生函数 + 唯一写入口 + AST 扫描用例」等价保证，并在模块 docstring 写明理由 |
| S7 | 「v414 不写 DDL」与新增列矛盾 | 存量库缺列，服务报错 | 修正为：**新表**由 `generated_schema.sql` 建；**新增列**在 v414 幂等 `ALTER TABLE`（照抄 v383 范式：逐列判断 + 新库由快照生成 + 服务层兜底） |
| S8 | 权限码 `equipment_runtime:read` 只播种 `permissions` 不绑菜单 | 菜单不可见 | v414 同时写 `menus` 与 `menu_permissions`；权限码用字面量（禁 `.format` 拼接，避免门禁漏检） |
| S9 | scope 枚举在 YAML 与 v414 双写 | 值不一致 | YAML 为枚举真源；verify 比对 `enum_values` 的 code 集合与 YAML 完全相等 |
| S10 | 同一设备「进行中」与「区间重叠」两条守卫 | 重复校验、错误码选择不一 | D1 先查（`end_at IS NULL`），D2 只在 D1 通过后查；D1 命中不报 D2 |

### B3 落地设计（可直接编码）

**B3.1 字段增量**

`equipment.yaml` 新增（`ui.editable: false`、`readonly_always: true`、不进表单）：

```
- id: operational_status_at
  name: 状态变更时间
  type: datetime
  db_column: operational_status_at
  nullable: true
  description: 运行状态最近一次写入时间（投影辅助，用于 RUNNING 老化兜底）
```

**B3.2 常量**

```python
STATUS_VALUES = ('RUNNING', 'IDLE', 'SETUP', 'DOWN', 'MAINTENANCE', 'OFFLINE')
RUNNABLE_LIFECYCLE = ('INSTALLED', 'IN_SERVICE')
DOWNTIME_STATUS_MAP = {'unplanned': 'DOWN', 'changeover': 'SETUP', 'planned': 'MAINTENANCE'}
RUNNING_STALE_HOURS = 12          # 仅兜底：报工完成事件丢失时防永久 RUNNING
MANUAL_TARGETS = ('IDLE', 'OFFLINE')
```

**B3.3 `resolve()`（纯函数，无副作用）**

```python
def resolve(self, equipment_id) -> str:
    eq = self._load(equipment_id)                    # 缺行 → EQUIPMENT_NOT_FOUND
    if eq['lifecycle_status'] not in RUNNABLE_LIFECYCLE:
        return 'OFFLINE'
    open_row = self._latest_open(equipment_id)        # WHERE end_at IS NULL LIMIT 1
    if open_row:
        return DOWNTIME_STATUS_MAP[open_row['downtime_type']]
    if eq['operational_status'] == 'RUNNING' and not self._stale(eq):
        return 'RUNNING'
    return 'IDLE'
```

`_stale()`：`operational_status_at` 为空或距今 > `RUNNING_STALE_HOURS` 即 stale。

**B3.4 `_apply()`（唯一写库点）**

```python
def _apply(self, equipment_id, to_status, source, source_ref=None) -> dict:
    cur = ds.query('equipment', id=equipment_id, fields='operational_status')
    if cur == to_status:
        return {'skipped': 'same_status'}            # 不刷新 status_at
    ds.update('equipment', equipment_id, {
        'operational_status': to_status,
        'operational_status_at': now_str(),
    })
```

- 只有 `to_status` 变化才写；同值不刷时间（否则老化失效）。
- 不 commit；事务由调用方持有。

**B3.5 守卫执行顺序（固定，避免读放大）**

`open()`：`equipment 存在` → `D8 生命周期可运行` → `D7 source != IOT` → `D9 source/work_order 互证（MANUAL 带 work_order_id 自动归一为 WORK_ORDER）` → `D3 start_at <= now` → `D1 无进行中` → `D2 区间不重叠` → `D4 原因规则（unplanned/planned 必填）` → 取号（事务外）→ `insert` → `recompute` → 返回
`close()`：`记录存在` → `D5 未关闭` → `D3 end_at >= start_at` → `D4/D10` → `S4 原因锁定` → `update(end_at + 原因快照)` → `recompute`

**B3.6 错误码增量**

`EQUIPMENT_NOT_FOUND`、`EQUIPMENT_DOWNTIME_SOURCE_MISMATCH`（仅 `WORK_ORDER` 缺 `work_order_id` 时）、`EQUIPMENT_DOWNTIME_REASON_LOCKED`；其余沿用 §3.3。

**B3.7 文件级清单**

| 动作 | 文件 | 要点 |
|---|---|---|
| 新增 | `meta/schemas/equipment_downtime.yaml` | 表 `equipment_downtimes`；4 索引；`seeds.numbering` 加 `EQUIPMENT_DOWNTIME_NO` |
| 改 | `meta/schemas/equipment.yaml` | 6 态枚举 + `operational_status_at` + 「停机历史」child_section + 3 个 `action_runtime` |
| 改 | `meta/schemas/reason_code.yaml` | `scope` 加 `equipment / 设备` |
| 新增 | `meta/migrations/v414__equipment_runtime_p1.py` | 枚举/原因码（8 条 = 7 业务 + `UNATTRIBUTED`，去 `CHANGEOVER`）/权限/菜单/**幂等 ALTER** |
| 新增 | `meta/services/equipment_status_service.py` | 常量 + `resolve/recompute/transition/rebuild/_apply` |
| 新增 | `meta/services/equipment_downtime_service.py` | `open/close/list_open` + `EquipmentRuntimeError` |
| 新增 | `meta/services/equipment_runtime_actions.py` | 3 个 handler（字面量权限码） |
| 新增 | `meta/services/equipment_runtime_api.py` | board / kpi 两个只读聚合 |
| 改 | `meta/services/asset_lifecycle_service.py` | 退役/报废成功后 `recompute`（try/except） |
| 改 | `meta/services/production_reporting_service.py` | 报工成功 → `transition('RUNNING')`（best-effort） |
| 改 | `meta/services/case_executors/maintenance.py` | `record_downtime` 真写（`source='WORK_ORDER'`） |
| 新增 | `src/views/EquipmentRuntimeBoard.vue` | 4 卡 + 进行中列表；标注「7×24 日历口径，非 OEE」 |

**B3.8 KPI 响应（覆盖 §7.2）**

```json
{
  "from": "...", "to": "...", "equipment_id": 1,
  "observed_minutes": 1440, "unplanned_minutes": 120,
  "planned_minutes": 60, "changeover_minutes": 30,
  "unplanned_events": 2, "mttr_minutes": 60, "mtbf_minutes": 660,
  "unplanned_availability_pct": 91.67, "formula_version": "p1"
}
```

`unplanned_availability_pct = 1 - unplanned/observed`（`observed <= 0` → null）；`mtbf = (observed - unplanned)/events`（events=0 → null）。指标命名去掉「availability」歧义，禁止前端自行改名。

### B4 测试增量（在 §9 基础上）

| 用例 | 断言 |
|---|---|
| `test_status_single_writer_scan` | AST 扫描 `meta/services`：`operational_status` 写入只出现在 `equipment_status_service.py`（与 `asset_lifecycle_service.py` 创建期置 None） |
| `test_resolve_running_stale_falls_back` | `RUNNING` + `status_at` 超 12h → `resolve()=='IDLE'`；`recompute` 写回 |
| `test_reason_snapshot_not_backfilled` | 字典改名后历史行 `reason_name` 不变 |
| `test_kpi_ignores_created_at` | 补录场景（`created_at` 晚于 `start_at`）KPI 仍按 `start_at` 计 |
| `test_rebuild_is_idempotent` | 连续两次 `rebuild()` 结果一致，且与逐条 `recompute` 相同 |
| `test_open_source_mismatch` | `source='WORK_ORDER'` 无 `work_order_id` → 抛错且不落行 |
| `test_close_reason_locked` | 已有原因再传不同原因 → `REASON_LOCKED` |

### B5 验收增量

1. 存量库执行 v414 后 `equipment.operational_status_at` 列存在，且 `verify` 通过。
2. `operational_status` 全仓只有 1 个写入口（扫描用例为证）。
3. 看板 KPI 三项分钟数之和不超过 `observed_minutes`，且 `formula_version='p1'` 回显。

### B6 批次修订

B2 增加「`operational_status_at` 幂等 ALTER + verify 列检查」；B3 增加 `RUNNING_STALE_HOURS`、`rebuild()` 与 3 条 SSOT 用例；其余批次不变。

### B7 §13 裁决（已定）

1. **看板 P1 出页面**：只读 4 卡 + 进行中列表，不做趋势/损耗桶（第二梯队 CMMS 均「录入即看板」）。
2. **原因种子保留 8 条**（删 `CHANGEOVER` 后 7 条业务原因 + 系统码 `UNATTRIBUTED`），定位为「可删可改的启动数据」，不构成字典契约。
3. **`planned` 不计入分母外**：指标更名「非计划可用率」，响应回显三块分钟数；OEE 口径（分母换计划生产时间、扣换型）留到接班次日历后。

### B8 原待确认项（3 条，已于 2026-11-30 裁决）

| # | 问题 | 裁决 | 落地 |
|---|---|---|---|
| 1 | `RUNNING_STALE_HOURS=12` 是否接受 | **接受** | 做成配置项 `equipment_runtime.running_stale_hours`（默认 12），常量只作缺省值；仅兜底，不改变正常报工回落路径 |
| 2 | `MANUAL_TARGETS` 是否只允许 `IDLE/OFFLINE` | **是** | 人工动作只允许 `IDLE/OFFLINE`；`RUNNING` 仅由报工/入站事件写入，`SETUP/DOWN/MAINTENANCE` 仅由停机事实派生 |
| 3 | `source='MANUAL'` 带 `work_order_id` 时拒绝还是归一 | **归一为 `WORK_ORDER`**（不拒绝） | `open()` 检测到 `source=MANUAL` 且 `work_order_id` 非空 → 自动改写 `source='WORK_ORDER'` 并按 D9 校验；仅 `source='WORK_ORDER'` 缺 `work_order_id` 时抛 `EQUIPMENT_DOWNTIME_SOURCE_MISMATCH` |
