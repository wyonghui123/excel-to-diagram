# P2：验收 / 上门服务移动端执行规范（单一事实 + 元数据模型驱动）

- 状态：已实施 v0.4（P2-0 ~ P2-6 全部落地）
- 日期：2026-12-04
- 关联：
  - [spec-unified-task-mobile-execution-2026-12-04.md](./spec-unified-task-mobile-execution-2026-12-04.md)（P1 母规范，I1–I6 继续有效）
  - `meta/services/work_execution_service.py`（`RESULT_LANDING` / `SCAN_VALIDATORS` / `_confirm_acceptance` / `_confirm_service_visit`）
  - `meta/api/wms_mobile_api.py`（`work_detail`）
  - `docs/TODOS.md` F-18

## 0. 实现契约摘要（≤50 行，实现期只读这里）

1. 复用现有 kind，不新建任务表：`acceptance`（`acceptance_result`）、`service_visit`（`service_result`）。
2. 迁移 v459 只改终端元数据：两 kind `mobile_enabled=1`；`acceptance → acceptance_default`，`service_visit → service_default`；两者 `offline_allowed=0`。
3. **所有分派改注册表，主流程零 if-kind**：
   - 投影：`WORK_PROJECTIONS[result_profile]`（asset / count / acceptance / service 四键）；
   - 扫码：`SCAN_CONTEXTS[doc_ref_type]`（WT 默认 / count / acceptance / service）；
   - 结果 UI：`result_entry`（由 `WORK_PROJECTIONS[result_profile]` 的 loader 生成）；
   - 结果审计：`RESULT_EVENT_FIELDS[result_profile]`。
4. **单一事实**：`result_profile` 是「这类任务怎么确认、怎么展示、结果落哪里」的唯一键；`doc_ref_type` 只用于定位业务行；`mobile_profile` 只用于选扫码步骤。
5. 验收结论枚举真源 = `equipment_installations.commission_result` CHECK（`PASS|CONDITIONAL|FAIL`）；后端常量 `ACCEPTANCE_RESULTS` 与之镜像，drift 测试守门；前端只渲染后端下发的 options。
6. 备注规则单点：`CONCLUSION_NOTE_REQUIRED={'CONDITIONAL','FAIL'}`；后端强校验（`TASK_NOTE_REQUIRED` 422），前端由 `result_entry.note_required_for` 驱动禁用态。
7. **零行契约**：`acceptance_result / service_result` 属于 `RESULT_ONLY_PROFILES`，确认可 `lines=[]`；移动端不再伪造 `{seq:1,qty:1}`。其余 profile 仍要求 ≥1 行。
8. 验收扫码：`scan_targets={'equipment':{required:true}}`；新增 `_validate_equipment` 注册进 `SCAN_VALIDATORS`，`ACCEPTANCE_SCAN_ORDER=('equipment',)`。
9. 服务扫码：`scan_targets={}`；无备件行进 `task_events` 结果行，任务 `done`，`note` 按 `RESULT_EVENT_FIELDS` 持久化。
10. **fail-closed**：未知 `mobile_profile` / `result_entry.kind` / `scan_targets` 键 / `result_profile` 一律拒绝或 409，禁止回退到数量确认路径。
11. 验收以「P1 三 kind 不回归 + 两 kind 移动闭环 + drift 测试全绿」为准；`delivery`、服务备件扫码 UI、客户确认单打印不在本期。
12. **工单回写唯一入口**：任务→工序解析只用 `operation_ids_for_row`（`line_refs` ∪ `doc_ref_type='work_order_operation'` 的 `doc_ref_id`）；工序状态仍由 `work_order_operation_status` 投影写；服务/验收确认**不写** `qty_confirmed`（生产报工投影独占）。
13. **工单自动完成可配置**：控制参数 `work_order_auto_resolve`（默认 true）；工序全部终态时只调用 `work_order_service.resolve_event`，禁止直写 `work_orders.status`（保护 R-ST-5/6/7）。
14. **离线唯一门禁**：`task_kind_profiles.is_offline_allowed`（仅 `service_visit`）+ `offline_ttl_minutes`（默认 4320）；队列复用 `offlineQueue.js`；服务端复核本人/进行中/TTL；冲突服务端赢，队列标 `conflict` 人工复核。
15. **证据唯一门禁**：`RESULT_EVIDENCE_POLICY[result_profile]` 下发到 `result_entry.evidence` 并用于后端校验；`task.yaml` 开 `attachment`；审计只认 `attachments.sha256 + captured_at + actor`，不认客户端自报 hash。

---

## 1. 目标与非目标

### 1.1 目标

- 验收（`acceptance`）与上门服务（`service_visit`）可在手持端完成最小闭环：看到业务对象 → 提交结论/完成 → 任务 `done` + 可审计结果。
- 新增终端类型的成本 = 1 条迁移 + 1 个注册项；执行内核、确认主流程、错误码映射不发生 if-kind 分支。
- 消除 P2 中任何「不在真源里的影子事实」：伪确认行、前端硬编码枚举、只写不存的结果字段。

### 1.2 非目标

- `delivery` 验收：`ACCEPTANCE_TARGETS` 未定义结论列，本期不接，继续 `TASK_ACCEPTANCE_TARGET_UNSUPPORTED`。
- 服务备件扫码/出库 UI：`ISSUE_TO_WO` 能力保留，移动端不做备件步骤。
- 服务完成后回写 `work_order_operations.status / qty_confirmed`、离线确认、照片/签名证据：v0.4 起纳入本期，见 §6 P2-4 ~ P2-6。
- 客户确认单打印、第三方 CA 电子签章：不做；签名以手写位图 + 服务端哈希/时间/actor 留痕（§4.8）。

## 2. 现状事实（代码证据）

| 事实 | 位置 |
|---|---|
| `acceptance`：`acceptance_result` / `none` / 允许 `equipment_installation, delivery` / phase=P1 | `v371__work_execution_seeds.py` |
| `service_visit`：`service_result` / `wo_pair` / 允许 `work_order_operation` / phase=P2 | 同上 |
| 验收落点仅 `equipment_installation`：`commission_result / commission_note / commissioned_at` | `ACCEPTANCE_TARGETS` |
| 验收缺结论 → `TASK_CONCLUSION_REQUIRED`；目标不支持 → `TASK_ACCEPTANCE_TARGET_UNSUPPORTED`；0 事务 | `_confirm_acceptance` |
| 服务仅备件行（`item_id + qty>0`）出 `ISSUE_TO_WO`；无备件行返回 `[]` | `_confirm_service_visit` |
| 确认一律要求 `lines` 非空（`TASK_LINE_REQUIRED`） | `_confirm_task` |
| 结果行只持久化 `client_token / result_profile / doc_ref_type`，**不存 conclusion/note** | `_write_confirm_event` |
| 扫码证据：`wt` 存在走通用；否则 `_count_line_facts` 命中原盘点，未命中即 `TASK_WT_REQUIRED` | `assert_scan_evidence` |
| 扫码证据强制要求 `location_code + item_code`（对验收/服务不成立） | 同上 |
| `work_detail` 非 WT 分支按 doc_ref 顺序判断 count → asset → 409 | `wms_mobile_api.py` |
| 后端 profile 域 `none/wms_default/count_default/asset_default/service_default` | `KNOWN_MOBILE_PROFILES` |
| 前端 provider 仅 `wms_default/asset_default/count_default` | `stepProviders.js` |
| 工序状态回写已实现，但 `operation_ids_for_row` 只读 `line_refs`，`doc_ref_type='work_order_operation'` 的服务任务不触发 | `operation_status_projection.py` + `work_execution_service._recompute_operation_status` |
| `work_order_operations.qty_confirmed` 唯一写入口 = 生产报工投影（`production_tasks.qty_good` 合计） | `production_reporting_service._refresh_operation_qty_confirmed` |
| `resolve_event` 是服务工单状态/里程碑的唯一推进入口（R-ST-5/6/7） | `work_order_service.resolve_event` |
| Outbox 底座已存在（200 条 / 8KB / 7 天 / 退避 / 401 中止）；`MobileLayout` + `OutboxSheet` 已挂；`submitConfirm` 仍直连 API，无 `enqueue` 调用 | `offlineQueue.js`、`MobileLayout.vue`、`mobileTaskStore.js` |
| `execution.offline_allowed` 已下发，前端未消费；`is_offline_allowed` 无后端确认侧消费 | `wms_mobile_api.execution_profile`、`mobileTaskStore.js` |
| `task.yaml` 未声明 `attachment`；`work_order.yaml` 已开（20MB）；`attachments.sha256` 存在 | 两份 schema + `attachment_service.py` |

## 3. 单一事实与元数据注册表（SSOT）

> 判据：每个事实只有一个写入口；其余位置只读取/投影；重复词表必须有 drift 守门测试。

| # | 事实 | 唯一真源（写入口） | 读取 / 投影方 | 防漂移 |
|---|---|---|---|---|
| S1 | 任务与物理行关联 | `tasks.doc_ref_type/doc_ref_id` | `SCAN_CONTEXTS`、`WORK_PROJECTIONS` | 未知 doc_ref → 409，无兜底 |
| S2 | 终端准入 | `task_kind_profiles.is_mobile_enabled` | `/tasks/board?mobile=1`、`work_detail.execution` | P1 既有测试 |
| S3 | 扫码步骤模板 | `task_kind_profiles.mobile_profile`（DB 只存键） | 前端 `stepProviders`；后端 `KNOWN_MOBILE_PROFILES` | 前后端各注册表 + 新增键双测；未知 = fail-closed |
| S4 | 结果落点与结果 UI | `task_kind_profiles.result_profile` | `RESULT_LANDING`（服务）、`WORK_PROJECTIONS`（loader 生成 `result_entry`） | 未知 profile → 409；四类投影各有回归测试 |
| S5 | 扫码对象与必填性 | `SCAN_VALIDATORS`（对象词表）+ `SCAN_CONTEXTS[doc_ref].required`（任务级必填） | `work.scan_targets` 由同一份 `SCAN_CONTEXTS` 生成 | 测试断言 `scan_targets.keys ⊆ SCAN_VALIDATORS.keys` |
| S6 | 验收结论枚举 | DB CHECK `commission_result` | 后端 `ACCEPTANCE_RESULTS` → `work.result_entry.options` → 前端渲染 | drift 测试解析 schema，断言集合相等 |
| S7 | 备注必填规则 | `CONCLUSION_NOTE_REQUIRED`（后端常量） | `_confirm_acceptance` 校验 + `note_required_for` 下发 | 两处同源引用，不写字面量 |
| S8 | 确认行需求 | `RESULT_ONLY_PROFILES`（按 `result_profile`） | `_confirm_task` 的 `lines` 校验 | 每个 profile 的分支测试（空行/必行各一） |
| S9 | 结果审计字段 | `RESULT_EVENT_FIELDS`（按 `result_profile`） | `_write_confirm_event` 白名单写入 `task_events.payload` | 单测断言 payload 含字段且不含敏感键 |
| S10 | 结论写单据列 | `ACCEPTANCE_TARGETS[(table, result_col, note_col, at_col)]` | `_confirm_acceptance` | 既有单测 |
| S11 | 任务 → 工序解析 | `operation_ids_for_row`（`line_refs` ∪ `doc_ref_type='work_order_operation'` 的 `doc_ref_id`） | `_recompute_operation_status`、后续数量投影 | doc_ref-only 用例；未知类型不写 |
| S12 | 工序完工数量 | `production_reporting_service`（生产报工投影） | `work_order_operations.qty_confirmed` 只读展示 | 断言移动确认后 qty 不变 |
| S13 | 工单自动完成 | 控制参数 `work_order_auto_resolve`（默认 true） | `work_order_service.resolve_event`（service_events） | 参数开/关、非服务单、已 resolved 幂等 |
| S14 | 离线准入与时效 | `task_kind_profiles.is_offline_allowed` + `offline_ttl_minutes`（v460） | `execution_profile` → `execution.offline_*`；服务端复核 | 非 `service_visit` 恒 off；前后端 TTL 同源 |
| S15 | 证据门禁 | `RESULT_EVIDENCE_POLICY[result_profile]`（code registry） | `result_entry.evidence` 下发 + `_assert_evidence` 校验 | 下发与校验共用同一 dict；未知 profile 拒绝 |
| S16 | 证据审计字段 | `task_events.payload.result.evidence`（白名单：`attachment_id/kind/sha256/captured_at`） | `_write_confirm_event` | payload 白名单测试；`sha256` 取自 `attachments` 表 |

**明确拒绝的影子事实**：

- 移动端伪造 `{seq:1,qty:1}` 以满足 `TASK_LINE_REQUIRED`（改 S8）。
- 前端硬编码 `PASS/CONDITIONAL/FAIL`（改读 `result_entry.options`）。
- 在 `MobileTaskExecute` 里再按 `task_kind` 判断（只按 `result_entry.kind` 注册表）。
- 结论/备注只回显不落库（改 S9）。
- 服务/验收确认写 `work_order_operations.qty_confirmed`（数量唯一写入口是生产报工投影，改 S12）。
- 前端硬编码「服务必须签名 / 验收必须拍照」（改读 `result_entry.evidence`，S15）。
- 离线照片以 base64 塞进 8KB 队列 payload（改本地 Blob 暂存，联网先传附件再确认）。
- 客户端自报 `sha256` 当审计依据（只认 `attachments.sha256`，S16）。
- 离线回放冲突时客户端覆盖服务端（服务端赢，队列标 `conflict` 人工复核）。

## 4. 设计

### 4.1 元数据迁移 v459

文件：`meta/migrations/v459__service_acceptance_mobile.py`

| kind | is_mobile_enabled | mobile_profile | is_offline_allowed |
|---|---|---|---|
| `acceptance` | 1 | `acceptance_default` | 0 |
| `service_visit` | 1 | `service_default` | 0 |

- 幂等；前置校验两行存在且 `result_profile` 分别为 `acceptance_result / service_result`。
- 断言 `mobile_enabled=1 ⇒ mobile_profile != 'none'`；回滚恢复 `(0,'none',0)`。
- `KNOWN_MOBILE_PROFILES` 增加 `acceptance_default`；`task_kind_profile.yaml` 说明同步。
- 迁移测试同时断言：`task_kind_profiles` 中所有非 none 的 `mobile_profile` 均在后端域内（S3 守门）。

### 4.2 投影注册表（`meta/api/wms_mobile_api.py`）

```python
WORK_PROJECTIONS = {
    'asset_result':       _load_asset_work,
    'count_variance':     _load_count_work,
    'acceptance_result':  _load_acceptance_work,
    'service_result':     _load_service_work,
}
# work_detail：profile = load_profile(task_kind)
# loader = WORK_PROJECTIONS.get(profile.result_profile)
# loader 返回 None 或未注册 → 409 TASK_NOT_WORK_TASK；不再按 doc_ref 顺序 if/elif
```

- 未注册但 `mobile_enabled=1` 的 profile → 500/409 明确报错（配置错误暴露，不静默降级）。
- P1 的 asset/count 投影迁入注册表，行为与响应字段保持不变（回归测试守门）。

**验收投影 `_load_acceptance_work`**（`doc_ref_type` 必须为 `equipment_installation`，否则 None）

```json
{
  "kind": "acceptance", "seq": 1,
  "doc": {"type": "equipment_installation", "id": 12,
          "equipment_no": "EQ-0007", "equipment_name": "立体库堆垛机",
          "installed_at": "2026-12-01 09:00:00"},
  "item": null,
  "location": {"id": 3, "code": "LOC9"},
  "qty_planned": null, "qty_confirmed": 0.0, "qty_remaining": null,
  "result_entry": {
    "kind": "conclusion", "field": "conclusion",
    "options": ["PASS", "CONDITIONAL", "FAIL"],
    "note_field": "note", "note_required_for": ["CONDITIONAL", "FAIL"]
  }
}
```

- 数据：`equipment_installations` JOIN `equipment` JOIN `locations`；`location` 为安装位置（中性键，不冒充 from/to）。
- `scan_targets` 由 `SCAN_CONTEXTS['equipment_installation']` 生成：`{'equipment': {'required': True}}`。

**服务投影 `_load_service_work`**（`doc_ref_type` 必须为 `work_order_operation`，否则 None）

```json
{
  "kind": "service_visit", "seq": 1,
  "doc": {"type": "work_order_operation", "id": 88,
          "work_order_no": "WO-2026-0012", "operation_name": "现场调试",
          "status": "running", "planned_duration_minutes": 120},
  "item": null, "location": null,
  "qty_planned": null, "qty_confirmed": 0.0, "qty_remaining": null,
  "result_entry": {"kind": "completion", "note_field": "note"}
}
```

- 数据：`work_order_operations` JOIN `work_orders`；如工单挂 `equipment_id` 且设备有 `location_id`，填 `location`，否则 `null`。
- `scan_targets = {}`。

### 4.3 扫码上下文与校验器（`work_execution_service.py`）

把现有 `wt / count` 二分支收敛为注册表，主流程只做一次查表：

```python
SCAN_CONTEXTS = {
    'inventory_count_line': ScanContext(load=_count_scan_facts,
                                        order=('location','item','batch'),
                                        required=('location_code','item_code'),
                                        check_expiry=False, check_stock=False),
    'equipment_installation': ScanContext(load=_acceptance_scan_facts,
                                          order=('equipment',),
                                          required=('equipment_code',),
                                          check_expiry=False, check_stock=False),
    'work_order_operation': ScanContext(load=_service_scan_facts,
                                        order=(), required=(),
                                        check_expiry=False, check_stock=False),
}
# wt 存在 → 默认 ScanContext（现有 SCAN_ORDER/必填/效期/冻结语义不变）
```

- 新增 `_validate_equipment`：比对 `equipment.equipment_no` ↔ `equipment_code`；缺码 → `TASK_SCAN_EVIDENCE_INCOMPLETE`(422)，不符 → `TASK_SCAN_EQUIPMENT_MISMATCH`(409)。
- `SCAN_ORDER` 追加 `'equipment'`；`scan_targets` 与 `required` 由同一 `SCAN_CONTEXTS` 生成（S5）。
- 服务上下文 `required=()`：允许不带 `scan_evidence`；若显式提供，则按空顺序校验并返回空证据（不产生影子通过）。
- 未注册 doc_ref 且无 WT → 409 `TASK_SCAN_CONTEXT_UNSUPPORTED`（新增错误码，替代现在的 `TASK_WT_REQUIRED` 误报）。

### 4.4 确认契约

1. **零行**（S8）：`_confirm_task` 的 `lines` 校验改为
   `if not lines and result_profile not in RESULT_ONLY_PROFILES: raise TASK_LINE_REQUIRED`。
   `RESULT_ONLY_PROFILES = frozenset({'acceptance_result', 'service_result'})`。
   - 验收：结论已写单据，行无业务含义，移动端传 `lines=[]`。
   - 服务：无备件时行无业务含义；带备件时仍按行过账（现有逻辑不动）。
2. **验收备注**（S7）：`conclusion ∈ ACCEPTANCE_RESULTS`；`conclusion in CONCLUSION_NOTE_REQUIRED and not note` → `TASK_NOTE_REQUIRED`(422)。错误码同时加入 `ERROR_HTTP`。
3. **结果审计**（S9）：

```python
RESULT_EVENT_FIELDS = {
    'acceptance_result': ('conclusion', 'note'),
    'service_result': ('note',),
}
# _write_confirm_event 的 snapshot 增加
#   'result': {k: payload.get(k) for k in RESULT_EVENT_FIELDS.get(result_profile, ())}
```

- `task_events.payload` 因此成为结果事实的可审计真源；未列字段不写（白名单）。

### 4.5 前端

- `stepProviders.js`：新增 `acceptance_default → acceptanceScanSteps`、`service_default → serviceScanSteps`（后者返回 `[]`，显式注册，不做缺省放行）。
- 新增 `resultEntryProviders.js`：`{conclusion: ..., completion: ...}`；`resolveResultEntry(kind)` 未知返回 `null`。
- `MobileTaskExecute.vue`：
  - 结果区分派：`result_entry.kind` → `resultEntryProviders`；**未注册直接禁用确认并提示**（fail-closed），不回退数量路径。
  - `conclusion`：渲染后端 `options`；`note_required_for` 命中时未填备注禁用；提交 `{lines: [], conclusion, note, scan_evidence}`。
  - `completion`：展示 `doc` + 备注；提交 `{lines: [], note}`。
  - 两分支都不执行数量默认值 / 短拣异常 / 库存状态逻辑。

### 4.6 工单回写（P2-4）

**4.6.1 工序状态（补齐 doc_ref 回链）**

`operation_ids_for_row(row)` 收敛为唯一解析函数：

```python
def operation_ids_for_row(row):
    ids = _as_ids(_load_json(row.get('line_refs')))
    if str(row.get('doc_ref_type') or '') == 'work_order_operation':
        ids.append(row.get('doc_ref_id'))
    return _dedupe(ids)
```

- 仍由 `_set_task_status → _recompute_operation_status → apply_projection('work_order_operation_status')` 写；不新增第二条写路径。
- 服务任务（`doc_ref_type='work_order_operation'`、`line_refs=[]`）也能回写工序状态。
- 既有 `line_refs` 行为不变（生产/委外回归测试守门）。

**4.6.2 完工数量（明确不写）**

- `work_order_operations.qty_confirmed` 的唯一写入口保持 `production_reporting_service._refresh_operation_qty_confirmed`（= `production_tasks.qty_good` 合计）。
- 验收/服务确认 `lines=[]`，无数量语义，**禁止**在 `_confirm_acceptance` / `_confirm_service_visit` 内 UPDATE 该列。
- 未来若需通用数量投影：新增注册式 `operation_qty`（value projection + SUM reducer），复用 `operation_ids_for_row`，仍不在确认主流程写列。

**4.6.3 工单自动完成（可配置）**

- 控制参数：`work_order_auto_resolve`（bool，默认 `true`），经 `ControlParameterResolver` 读取；缺定义/缺值时按默认开（仅该开关 fail-open，其余校验仍 fail-closed）。
- 服务族常量：`SERVICE_ORDER_TYPES = ('service', 'repair', 'install', 'maintenance')`，与 `work_order.yaml` 注释同源；drift 测试断言四值均在 `order_type.enum_values`。
- 触发点：`_recompute_operation_status` 在 `apply_projection` 之后调用 `_maybe_auto_resolve(operation_ids, actor)`（同一事务，调用方已持事务）。

```
ops = SELECT id, work_order_id, status FROM work_order_operations WHERE id IN (...)
for wo_id in distinct(work_order_id):
    wo = SELECT status, order_type FROM work_orders WHERE id = ?
    if not auto_resolve: continue
    if wo.order_type not in SERVICE_ORDER_TYPES: continue
    if wo.status in ('Resolved', 'Closed', 'Cancelled'): continue
    all_ops = SELECT status FROM work_order_operations WHERE work_order_id = ?
    if all(s in ('completed', 'cancelled') for s in all_ops) and 'completed' in all_ops:
        work_order_service.resolve_event(wo_id, occurred_at=now, actor=actor)
```

- `resolve_event` 内部已幂等（`already_resolved`）并按 R-ST-5/6/7 推进；本方法**不直写** `work_orders.status`、不直写 `sla_milestones`。
- 自动完成失败不阻断确认主流程：捕获异常写 `logger.warning` + trace，工序状态投影已完成，工单可人工/重放推进。

### 4.7 离线确认（P2-5）

**4.7.1 元数据（v460）**

| kind | is_offline_allowed | offline_ttl_minutes |
|---|---|---|
| `service_visit` | 1 | 4320（72h） |
| 其余（含 `acceptance`） | 0 | 4320（不生效） |

- `task_kind_profile.yaml` 增 `offline_ttl_minutes`（integer，default 4320，min 60，max 10080）。
- `execution_profile` 下发 `offline_allowed` + `offline_ttl_minutes`；`_EXECUTION_DEFAULT` 同步补 `offline_ttl_minutes: 0`。
- 前端只读下发值，不写死 kind 名单。

**4.7.2 前端接线（复用现成 Outbox）**

`mobileTaskStore.submitConfirm`：

```js
const offline = execution.value?.offline_allowed && execution.value?.offline_ttl_minutes > 0
const res = await confirmTask(taskId.value, payload)
if (res?.success) { /* 原逻辑 */ }
if (offline && (navigator.onLine === false || isTransportFailure(res))) {
  const opId = await getOfflineQueue().enqueue({
    taskId: taskId.value,
    kind: 'confirm',
    ttlMs: execution.value.offline_ttl_minutes * 60_000,
    payload: { ...payload, client_token, client_created_at: new Date().toISOString() },
  })
  return opId ? { ok: true, queued: true } : { ok: false, error: ... }
}
return { ok: false, error: normalizeError(res, '确认失败') }
```

- `offline_allowed=false` 时断网直接失败，不入队（fail-closed）。
- `useOnlineStatus` 已有联网重放；`OutboxSheet` 增加 `conflict` 状态展示与「刷新任务 / 丢弃」。
- 重放仍复用 `client_token` 幂等；`client_created_at` 只用于时效复核与审计。

**4.7.3 队列扩展（`offlineQueue.js`）**

- `enqueue` 接受 `ttlMs`，记录 `expiresAt = createdAt + min(ttlMs, OFFLINE_TTL_MS)`；prune/replay 按记录 `expiresAt` 判过期（缺省回退全局 7 天）。
- 新增终态 `conflict`：409 且错误码 ∈ `OFFLINE_CONFLICT_CODES`（`TASK_OFFLINE_CONFLICT` / `TASK_STATUS_INVALID` / `TASK_ALREADY_COMPLETED` / 结论冲突）→ `status='conflict'`，不自动重试、不计入 pending。
- `summary()` 增 `conflict`；仅用户手动 `replay({force:true})` 才重试。

**4.7.4 服务端复核（`_confirm_task` 前置）**

请求含 `client_created_at` 即视为离线回放，依次校验（任一失败不进入业务分支）：

| 校验 | 失败错误码 | HTTP |
|---|---|---|
| `profile.is_offline_allowed` | `TASK_OFFLINE_NOT_ALLOWED` | 422 |
| `task.executor_assignee == actor` | `TASK_OFFLINE_NOT_OWNER` | 403 |
| `task.status ∈ ('claimed', 'in_progress')` | `TASK_OFFLINE_STATUS_INVALID` | 409 |
| `client_created_at ≤ now + 5min` | `TASK_OFFLINE_CLOCK_SKEW` | 409 |
| `now - client_created_at ≤ offline_ttl_minutes` | `TASK_OFFLINE_EXPIRED` | 422 |

- 冲突（任务已 done/cancelled、结论已写且不同）→ `TASK_OFFLINE_CONFLICT`(409)，客户端置 `conflict`；**服务端状态不改**。
- 审计双时间：`task_events.payload.result.client_created_at`（客户端）+ `task_events.created_at`（服务端接收），actor 为确认人。

### 4.8 照片 / 签名证据（P2-6）

**4.8.1 附件能力声明**

`meta/schemas/task.yaml` 增：

```yaml
attachment:
  enabled: true
  max_size_mb: 20
```

- 与 `work_order.yaml` 同口径；strict 模式下 `target_type='task'` 放行；drift 测试断言 `resolve_target_spec('task').enabled`。

**4.8.2 门禁注册表（唯一真源）**

```python
RESULT_EVIDENCE_POLICY = {
    'acceptance_result': {'photo': {'min': 1, 'max': 6}, 'signature': {'required': False}},
    'service_result':    {'photo': {'min': 0, 'max': 6}, 'signature': {'required': True}},
}
```

- 两条 loader 在 `result_entry` 增 `evidence: RESULT_EVIDENCE_POLICY[result_profile]`（原样下发，前端不重复定义）。
- 未注册 profile：提交 `evidence` 非空 → 409 `TASK_EVIDENCE_UNSUPPORTED`；空则通过。
- 提交契约：`evidence: [{'attachment_id': 101, 'kind': 'photo'|'signature'}]`（signature 恰好 1；photo ≤ max）。

**4.8.3 校验（确认前统一执行）**

`_assert_evidence(task_id, profile, payload)` 进入 `_confirm_task`，位于 `RESULT_LANDING` 分发前：

1. `photo` 数量 < min → `TASK_EVIDENCE_REQUIRED`(422)；> max → `TASK_EVIDENCE_TOO_MANY`(422)。
2. `signature.required` 且缺 → `TASK_EVIDENCE_REQUIRED`(422)。
3. 每个 `attachment_id`：存在、`target_type='task'`、`target_id=task_id`、`mime_type` 允许（`image/*`）、`sha256` 非空；否则 `TASK_EVIDENCE_INVALID`(422)。
4. 同一附件不得被其它任务/其它确认复用（按 `target_id` 唯一）。
5. 未知 `kind` / 重复 `attachment_id` → `TASK_EVIDENCE_INVALID`(422)。

**4.8.4 审计与离线补传**

- `_write_confirm_event` 的 `snapshot.result.evidence` 只写白名单：`[{attachment_id, kind, sha256, captured_at}]`；`sha256` 从 `attachments` 表读取，**不采用**客户端提交值。
- `captured_at` 取客户端拍摄时间（缺省 = `client_created_at` / 服务端接收时间）；actor 取确认人；`task_events.created_at` 为服务端接收时间，形成「内容哈希 + 拍摄时间 + 操作人 + 接收时间」四元组。
- 签名：前端 canvas 导出 PNG（≤2MB）作为 `kind='signature'` 附件；依据《电子签名法》以「专有控制 + 改动可发现」落地，不接 CA。
- 离线证据：照片/签名 Blob 存本地（IndexedDB `rf-offline` 新增 `evidence` store），联网后**先** `POST /attachments` 上传拿到 `attachment_id`，**再**发送/重放确认；队列 payload 只存附件 id 引用，不存二进制。

## 5. 不变式（在 I1–I6 上追加）

- **I7**：验收确认只改业务单据结论列，`inventory_transactions` 与 `warehouse_tasks` 零新增。
- **I8**：服务确认无备件行时，必须写 1 条含 `RESULT_EVENT_FIELDS` 白名单字段的结果行，任务 `done`。
- **I9**：`mobile_profile`、`result_entry.kind`、`scan_targets` 键、`result_profile` 任一未注册 → fail-closed，不得降级为其他确认形态。
- **I10**：业务枚举（结论、备注规则、结果字段）不得在前端或 API 层重复定义；前端只消费 `result_entry` 下发值。
- **I11**：任务 → 工序解析只有一个函数 `operation_ids_for_row`；工序状态只能由 `work_order_operation_status` 投影写入。
- **I12**：服务/验收确认不得写 `work_order_operations.qty_confirmed`；数量唯一写入口 = 生产报工投影。
- **I13**：工单状态与 SLA 里程碑只能由 `work_order_service`（service_events）推进；自动完成调用 `resolve_event`，禁止直写 `work_orders.status` / `sla_milestones`。
- **I14**：离线准入只由 `task_kind_profiles.is_offline_allowed` 决定；离线回放必须服务端复核（本人/进行中/TTL）；冲突服务端赢，客户端不得覆盖。
- **I15**：证据门禁只由 `RESULT_EVIDENCE_POLICY` 决定；审计以 `attachments.sha256 + captured_at + actor` 为准，客户端自报 hash 无效。

## 6. 分阶段与完成定义

| 阶段 | 内容 | 完成标志 |
|---|---|---|
| P2-0 | 注册表骨架（SCAN_CONTEXTS / WORK_PROJECTIONS / RESULT_ONLY_PROFILES / RESULT_EVENT_FIELDS）+ P1 回归 | P1 asset/count 测试全绿，行为零变化 |
| P2-1 | v459 + 验收投影 + 设备扫码 + 结论/备注 + 零行 | `PASS/CONDITIONAL/FAIL` 用例全绿；0 库存事务；drift 测试绿 |
| P2-2 | 服务投影 + provider + 完成提交 + 结果字段持久化 | 无备件 `done` + 结果行含 `note`；备件 `ISSUE_TO_WO` 回归不破 |
| P2-3 | 文档收尾（TODOS F-18、spec 状态、实施记录） | 无新增红测（既有 `INV_NEGATIVE_STOCK` 除外） |
| P2-4 | 工单回写：`operation_ids_for_row` 补 doc_ref；`work_order_auto_resolve` 参数 + `_maybe_auto_resolve` | doc_ref-only 服务任务确认后 `operations.status=completed`；全部工序终态且参数开 → 工单 resolved；参数关/非服务单/已 resolved 不变；`qty_confirmed` 不变 |
| P2-5 | 离线确认：v460（`offline_ttl_minutes`）+ execution 下发 + 队列接线 + Outbox conflict + 服务端复核 | 断网服务确认入队 → 联网重放成功且幂等；非 `service_visit` 断网直接报错；>72h 拒绝；冲突置 `conflict` 不自动重试 |
| P2-6 | 证据：`task.yaml` 附件 + `RESULT_EVIDENCE_POLICY` + `_assert_evidence` + 审计 + 离线补传 | 验收缺照片 422、服务缺签名 422；成功确认后 `payload.result.evidence` 含 `sha256/captured_at`；离线拍照联网先传后确认 |

## 7. 测试与验收

**后端**（`python d:\filework\test.py --file ...`）

1. 迁移：放开 / 幂等 / 回滚 / 前置缺失 / profile 域守门（S3）。
2. `test_wms_mobile_api.py`：
   - 验收投影（doc / options / note_required_for / scan_targets / execution）；
   - 服务投影（doc / 空 scan_targets / execution）；
   - `scan_targets.keys ⊆ SCAN_VALIDATORS.keys`（S5）；
   - 设备证据：匹配 / 不符 / 缺码 / 服务无证据可用。
3. `test_wms_task_confirm_api.py`：
   - 验收 `PASS` 写单据、`_txn_count==0`、`lines=[]` 成功；
   - `FAIL` 无备注 → `TASK_NOTE_REQUIRED`，单据未改；
   - `CONDITIONAL` 带备注成功；`delivery` → `TASK_ACCEPTANCE_TARGET_UNSUPPORTED`；
   - 服务 `lines=[]` → `done` + 1 结果行且 payload 含 `note`；带备件 → `ISSUE_TO_WO` 1 条；
   - 非 `RESULT_ONLY_PROFILES`（如 `wms_pick`）`lines=[]` 仍 `TASK_LINE_REQUIRED`。
4. drift：解析 `meta/schemas/generated_schema.sql`，断言 `commission_result` CHECK 集合 == `ACCEPTANCE_RESULTS`（S6）。

**前端**（`npm run test:run -- <spec>`）

5. `acceptanceScanSteps.spec.js`：匹配 / 大小写 / 不符 / 无设备返回空。
6. `stepProviders.spec.js`：两个新 profile 注册；未知仍 `null`。
7. `resultEntryProviders.spec.js`：`conclusion/completion` 解析；未知 `null`（fail-closed）。

**门禁**

8. `grep -r "MOBILE_TASK_KINDS" src/` 无结果；`MobileTaskExecute` 内无 `task_kind` 判断。
9. DB 中无非 none 的 `mobile_profile` 落在 `KNOWN_MOBILE_PROFILES` 之外；`mobile_enabled=1` 行 profile 均非 none。
10. P2-4 工单回写（`test_work_execution_d_series.py`）：
    - `operation_ids_for_row`：`line_refs` / doc_ref-only / 两者重复去重；
    - doc_ref-only 服务任务确认 → `work_order_operations.status=completed`；
    - 全部工序终态 + 参数开 → `work_orders.status=Resolved` 且 `service_events` 1 条；
    - 参数关 / 非服务工单 / 已 resolved → 状态不变（幂等）；
    - 确认前后 `qty_confirmed` 相等。
11. P2-5 离线（`test_wms_task_confirm_api.py`）：
    - 非允许 profile 带 `client_created_at` → `TASK_OFFLINE_NOT_ALLOWED`；
    - 非本人 → `TASK_OFFLINE_NOT_OWNER`；任务已完成 → `TASK_OFFLINE_STATUS_INVALID`；
    - 超 TTL → `TASK_OFFLINE_EXPIRED`；未来 >5min → `TASK_OFFLINE_CLOCK_SKEW`；
    - 同 `client_token` 重放 2 次 → 1 条结果（幂等）；
    - 结论冲突 → `TASK_OFFLINE_CONFLICT`，任务/工单状态不变。
12. P2-6 证据（`test_wms_task_confirm_api.py`）：
    - 验收无照片 → `TASK_EVIDENCE_REQUIRED`；7 张 → `TASK_EVIDENCE_TOO_MANY`；
    - 服务无签名 → `TASK_EVIDENCE_REQUIRED`；
    - 跨任务附件 / 非 image / 未知 kind / 重复 id → `TASK_EVIDENCE_INVALID`；
    - 成功：`task_events.payload.result.evidence[*].sha256` == `attachments.sha256`，且含 `captured_at`。
13. 下发（`test_wms_mobile_api.py`）：`execution.offline_allowed/offline_ttl_minutes`；`result_entry.evidence` 与 `RESULT_EVIDENCE_POLICY` 相等。
14. 迁移 v460：仅 `service_visit` allowed=1；TTL 默认 4320；回滚归零；`task.yaml` 附件 drift（`resolve_target_spec('task').enabled`）。
15. 前端：`offlineQueue.spec.js`（ttlMs / conflict / 去重）、`mobileTaskStore.spec.js`（允许→入队；不允许→不入队）、`OutboxSheet.spec.js`（conflict 文案 / 刷新任务 / 丢弃）、`EvidenceCapture.spec.js`（照片 1–6、签名必填）。

## 8. 风险与待决

| # | 事项 | 建议 / 待决 |
|---|---|---|
| R1 | `delivery` 验收无结论列 | 本期不接；接入需先定义落点（新 target 注册项） |
| R2 | 服务完成后工序状态回写 | 已决（P2-4）：`operation_ids_for_row` 补 doc_ref 回链，状态走投影；`qty_confirmed` 仍归生产报工（I11/I12） |
| R3 | 服务离线 | 已决（P2-5）：仅 `service_visit` 开放、72h、服务端复核本人/进行中/TTL；冲突服务端赢（I14） |
| R4 | 验收必扫设备是否过重 | 默认必扫；产品否决时仅把 `SCAN_CONTEXTS[...].required` 置空，校验器保留 |
| R5 | 零行契约用代码常量还是新列 | 本期用 `RESULT_ONLY_PROFILES`（不改 schema）；若要求策略全在 DB，后续迁移加 `require_lines` 列并迁移该常量 |
| R6 | 服务上下文 `required=()` 是否接受任意证据 | 提供即按注册表校验；未注册键忽略并在测试中固化，避免前端以为必扫 |
| R7 | 自动完成与 SLA 规则冲突 | 只调用 `resolve_event`，不直写状态/里程碑；参数 `work_order_auto_resolve` 可关（I13） |
| R8 | 离线客户端时钟不可信 | 服务端容忍 ≤5min 未来；过期拒绝；审计记录客户端 + 服务端双时间（§4.7.4） |
| R9 | 照片体积 / 现场流量 | 复用附件 20MB 上限；前端上传前压缩到 ≤2MB；离线只存 Blob，不塞队列 payload |
| R10 | 签名法律效力 | 手写位图 + 服务端 hash/时间/actor；不接 CA，法务需要时再评估 |

## 9. 附：改动面清单（预计）

- 新增：`meta/migrations/v459__service_acceptance_mobile.py` + 迁移测试。
- 修改：`work_execution_service.py`（`SCAN_CONTEXTS`、`_validate_equipment`、`RESULT_ONLY_PROFILES`、`RESULT_EVENT_FIELDS`、备注规则）、`wms_mobile_api.py`（`WORK_PROJECTIONS` + 两条 loader）、`wms_task_confirm_api.py`（profile 域 + 错误码）、`MobileTaskExecute.vue`、`stepProviders.js`、`resultEntryProviders.js`、`task_kind_profile.yaml`、`TODOS.md`。
- 新增前端：`acceptanceScanSteps.js`、`serviceScanSteps.js` + 各自 spec。
- 新增（P2-5/P2-6）：`meta/migrations/v460__service_visit_offline.py` + 迁移测试；`src/services/offlineDb.js`（统一 DB `rf-offline` v2：outbox + evidence store）、`offlineEvidence.js`（证据 Blob 落 IndexedDB）+ spec。
- 修改（P2-4~P2-6）：`work_execution_service.py`（`operation_ids_for_row`、`_maybe_auto_resolve`、`RESULT_EVIDENCE_POLICY`、`_assert_evidence`、`_write_confirm_event`、离线复核）、`wms_mobile_api.py`（`execution.offline_*`、`result_entry.evidence`）、`wms_task_confirm_api.py`（新错误码映射）、`attachment_service.py`（`max_size_mb` 兼容 uuid 目标）、`task_kind_profile.yaml`、`task.yaml`、`offlineQueue.js`、`mobileTaskStore.js`、`wmsTaskAdapter.js`、`OutboxSheet.vue`、`MobileTaskExecute.vue`、`TODOS.md`。
- 新增前端（P2-6）：`src/components/mobile/EvidenceCapture.vue` + `EvidenceCapture.spec.js`、`OutboxSheet.spec.js`。
- 不触碰：库存过账链路、`warehouse_tasks` 语义、P1 三 kind 的对外响应字段、生产报工的 `qty_confirmed` 写入口。

## 10. 实施记录

| 阶段 | commit | 关键落地 |
|---|---|---|
| P2-0 | `a7ea9ded` | `RESULT_ONLY_PROFILES` / `RESULT_EVENT_FIELDS` / `RESULT_LANDING` / `WORK_PROJECTIONS` / `SCAN_CONTEXTS` 注册表骨架，P1 零行为变化 |
| P2-1 | `49c0a079` | v459 放开 `acceptance` / `service_visit`；验收投影 + 设备扫码 + 结论/备注强校验 + 零行；17 文件 |
| P2-2 | `a9f33105` | 服务投影（`completion`）+ 零行确认 + 可选备注审计 + `_use_production_reporting` 按 `result_profile=operation_qty` 分流；16 文件 |
| P2-3 | 本文档 | TODOS F-18、spec 状态、实施记录 |
| P2-4 | `b9c54465` | 工单回写：`operation_ids_for_row` 补 `doc_ref_type='work_order_operation'` 回链 + `work_order_auto_resolve` 控制参数 + `_maybe_auto_resolve` 走 `resolve_event`；不写 `qty_confirmed` |
| P2-5 | `b9e87d60` | v460 `service_visit` 离线（`offline_allowed / offline_ttl_minutes`）+ 服务端复核（本人/进行中/TTL/时钟偏移）+ 入队/冲突终态 + Outbox 冲突操作 |
| P2-6 | `ea404a25` | `task.yaml` 附件白名单（20MB）+ `RESULT_EVIDENCE_POLICY` / `_assert_evidence`（验收照片 1-6、服务签名必填）+ 审计 sha256 取服务端附件表 + 离线证据 store 与「先传后确认」重放（23 文件） |

测试（P2-4 ~ P2-6 收尾时实测）：
- 后端：`test_wms_task_confirm_api.py` 45 passed（含 P2-5 离线复核、P2-6 证据校验）；`test_attachment.py` 10 passed；`test_work_execution_metadata_ssot.py` 8 passed；P2-4 工单回写用例位于 `test_work_execution_d_series.py`；v460 迁移测试通过。
- 前端：`offlineQueue.spec.js` / `mobileTaskStore.spec.js` / `wmsTaskAdapter.spec.js` / `EvidenceCapture.spec.js` / `OutboxSheet.spec.js` 全绿。

补充（P2 收尾）：
- S5 词表守门：`TestScanTargetsVocabulary` 覆盖 wms / count / acceptance / service 四类投影，`scan_targets` 键（`handling_unit → hu` 别名后）必须 ⊆ `SCAN_VALIDATORS`。
- S8 反向守卫：非 `RESULT_ONLY_PROFILES` 的 `wms_pick` 零行仍 422 `TASK_LINE_REQUIRED`，且零库存事务。
- I9 fail-closed：`MobileTaskExecute.vue` 新增 `resultKindUnsupported`（未知 `result_entry.kind` 禁用扫码/确认并提示），不再回退数量录入路径。

## 11. 变更记录

- v0.4（2026-12-05）：纳入 P2-4 ~ P2-6——工单回写（doc_ref 回链 + 可配置自动完成，不写 `qty_confirmed`）、离线确认（仅 `service_visit` / 72h / 服务端复核 / Outbox `conflict`）、照片与签名证据（`task` 附件 + `RESULT_EVIDENCE_POLICY` + sha256/时间/actor 审计 + 离线补传）；新增 S11–S16 / I11–I15 / R7–R10。
- v0.3（2026-12-04）：P2-3 文档收尾（TODOS F-18、实施记录）。
- v0.2（2026-12-04）：按「单一事实 + 元数据模型驱动」审视后细化——新增 §3 SSOT 表与影子事实清单；投影/扫码/结果 UI 全部改注册表；新增零行契约、`RESULT_EVENT_FIELDS` 结果持久化、结论枚举 drift 测试、scan_targets 词表守门；未知形态改为 fail-closed。
- v0.1（2026-12-04）：初稿（迁移 v459 + 两投影 + 设备扫码 + 结论/完成 UI）。