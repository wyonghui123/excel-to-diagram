# W1 实施规格：S8-P0 入站暂存（hold / replay / discard / expire）

> 版本 v1.1（2026-11-22，补 UI 运行面接入与列表鉴权）
> 上游契约：[spec-cross-instance-roadmap-2026-11-22.md](./spec-cross-instance-roadmap-2026-11-22.md) §2（S8）、§12 W1。
> 本文只覆盖 **W1 一个波次**，把 roadmap 的契约落成可执行改动；行业论证、S9–S11 不在本文范围。
> 迁移号：**v345**（已核实 `v344` / `v344a` 占用）。

## 0. 已核实事实（本轮读码结论）

| # | 事实 | 位置 |
|---|---|---|
| 1 | 最新迁移为 `v344a__items_inspection_required.py`，`v345` 可用 | `meta/migrations/` |
| 2 | `collab_policy.ACTIONS = ('accept', 'reject')`，`validate()` 已是保存期唯一校验 | `meta/core/collab_policy.py` |
| 3 | `_receive()` 顺序：动作→对象→uid→策略→租户→白名单→lines→`_filter_payload`→`tenant_scope`→`_upsert`→`_sync_lines` | `meta/core/collab_receiver.py` L115-197 |
| 4 | `SendResult(transport_ack, business_state, receipt_id, detail)`；`BUSINESS_STATES` 已含 `in_progress` 但无同名常量 | `meta/core/collaboration_port.py` L31-40 |
| 5 | `_record_exception` 只对 `disputed/rejected` 写事件；`held` 返回 `in_progress` 自然不会写事件 | `meta/core/collab_receiver.py` L439-451 |
| 6 | 数据源已提供 `insert/find/update/execute/commit` | `meta/core/sql_adapters.py` |
| 7 | `tenancy: tenant` 由 schema_generator 自动追加 `tenant_id`；`uid` 仅对单据头/主数据自动追加（auxiliary 不追加，须显式声明） | `meta/core/schema_generator.py` L457-489 |
| 8 | 运维作业由 `DEFAULT_JOBS` 内嵌 cron，handler 在 `meta/handlers/*` 实现后于 `server.py` 注册；测试不锁作业总数 | `meta/core/maintenance_scheduler.py`、`meta/tests/test_maintenance_scheduler.py` |
| 9 | 基线：5 个 collab 测试文件 **86 passed** | `test.py --file meta/tests/test_collab_*.py` |

## 1. 范围

| 做 | 不做 |
|---|---|
| `inbound_policy.action=hold` 暂存原始报文 | 自动重排乱序报文 |
| 人工 replay / discard，幂等 | 字段级合并 |
| TTL 7 天过期 + 异常事件 | 多跳转发 / 新回执表 |
| 列表/重放/丢弃三个端点 | 自动重排乱序报文 |
| 前端运行面：菜单 + 列表 + 行内重放/丢弃 | 批量重放 / 报文编辑器 |
| 暂存列表仅管理员可读 | 普通用户自助查看暂存报文 |

## 2. 数据模型（唯一新表）

表 `collab_inbound_hold`（YAML 先行，`generic_api_mode: disabled`、`tenancy: tenant`、菜单 `integration-collab-holds`）：

| 列 | 类型 | 约束/说明 |
|---|---|---|
| `id` | integer | PK |
| `connection_id` | integer | 来源连接 |
| `peer_message_id` | string(128) | 对端传输 ID |
| `uid` | string(40) | 报文对象 uid（显式声明，auxiliary 不自动加） |
| `object_type` | string(64) | `MetaObject.id` |
| `doc_version` | integer | 报文版本 |
| `payload` | text | 原始报文（信封 `{"action","payload"}`：action 为重放必需） |
| `payload_hash` | string(64) | 规范化 JSON 的 sha256 |
| `status` | string(20) | `holding / replayed / discarded / expired` |
| `reason` | string(200) | `policy_hold / manual` |
| `received_at` | datetime | 入站时刻 |
| `expires_at` | datetime | 默认 `received_at + 7d` |
| `replayed_at` | datetime | 重放时刻 |
| `last_error` | text | 重放失败原因 |

索引：`(connection_id, peer_message_id)` **unique**（重复入站不落第二行）；`(status, expires_at)`；`(uid, doc_version)`。

**单一事实**：不再建投递/回执/暂存副本表；payload 只在此表存一份。

## 3. 实现决策（逐文件）

### 3.1 新增 `meta/schemas/collab_inbound_hold.yaml`

按上表声明字段与三条索引；`semantics.category: auxiliary`；`module: integration`；`ui_view_config` 见 §3.9。执行 `python -m meta.tools.sync_schema --generate` 重生成 `meta/schemas/generated_schema.sql`。

### 3.2 修改 `meta/core/collab_policy.py`

- `ACTIONS = ('accept', 'reject', 'hold')`；
- 模块 docstring 的「不做（S8 增量）」段改为：`hold` 已纳入，`ack/on_stale/on_conflict` 仍拒绝；
- 其余保存期规则不变（`hold` 与 `lines` 可组合：先校验 lines 再暂存）。

### 3.3 新增 `meta/core/collab_hold.py`

常量：`TABLE='collab_inbound_hold'`、`STATUS_HOLDING/REPLAYED/DISCARDED/EXPIRED`、`TTL_DAYS=7`、`REASON_POLICY_HOLD='policy_hold'`。

函数（全部无 Flask 依赖）：

| 函数 | 语义 |
|---|---|
| `payload_hash(payload) -> str` | `json.dumps(sort_keys=True, separators=(',', ':'), ensure_ascii=False)` 的 sha256 |
| `create(ds, *, connection_id, peer_message_id, uid, object_type, doc_version, action, payload, tenant_id, reason, ttl_days=7) -> dict` | 先按 `(tenant_id, connection_id, peer_message_id)` 查重；存在即返回既有行（`created=False`）；同 ID 不同哈希置 `conflict=True`（不覆盖，调用方判 `disputed/replay_conflict`）；否则插入 `status=holding` |
| `get(ds, hold_id) -> Optional[dict]` | 单行读取 |
| `list_holds(ds, *, status=None, connection_id=None, uid=None, page=1, page_size=20) -> (items, total)` | 过滤 + `id DESC` 分页 |
| `replay(ds, hold_id, receiver, *, tenant_id) -> dict` | 非 `holding` 直接返回首次结论（幂等）；`holding` 时由信封重建 `OutboundDocument` 调 `receiver.receive(..., allow_hold=False)`（人工重放显式绕过 hold 策略，仍执行行规则与字段校验）；`accepted` → 置 `replayed + replayed_at`；否则保持 `holding` 并写 `last_error` |
| `discard(ds, hold_id) -> dict` | `holding` → `discarded`；其余原样返回（幂等） |
| `expire(ds, *, now=None) -> dict` | 取 `status=holding AND expires_at<=now`，逐条置 `expired`，并写 1 条 `collab.inbound_exception`（`reason=hold_expired`），返回 `{'expired': n}` |

`expire` 的事件写入复用 `collab_receiver` 的异常事件实现：把 `ServiceInboundReceiver._exception_exists` 抽为模块级 `exception_exists(ds, uid, doc_version, reason, sender)`，方法改为委托；`expire` 调 `ChangeNotificationService.publish_event`（`force=True`、`channels=['in_app']`、`tenant_scope` 包裹），保证与 S7 异常同构且 7 天去重。

### 3.4 修改 `meta/core/collab_receiver.py`

在 `with tenant_scope(tenant_id):` 内、`_upsert` 之前插入：

```python
if policy is not None and policy.get('action') == 'hold':
    from meta.core import collab_hold
    row = collab_hold.create(
        self._ds,
        connection_id=int(getattr(context, 'connection_id', 0) or 0),
        peer_message_id=str(context.message_id or document.message_id or ''),
        uid=document.uid, object_type=meta_object.id,
        doc_version=int(document.doc_version or 0),
        payload=dict(document.payload or {}), tenant_id=tenant_id,
        reason=collab_hold.REASON_POLICY_HOLD)
    return SendResult(TRANSPORT_RECEIVED, BUSINESS_IN_PROGRESS,
                      document.uid,
                      'held: %s' % row.get('id'))
```

- 不写业务表、不写 `change_events`；
- `lines` 的 `require/forbid` 与结构校验已在前面执行，符合「先校验再暂存」；
- 新增 `BUSINESS_IN_PROGRESS = 'in_progress'` 到 `meta/core/collaboration_port.py` 并导入使用。

### 3.5 修改 `meta/api/integration_module_api.py`

| 方法 | 路径 | 行为 |
|---|---|---|
| GET | `/api/v2/integrations/collab/holds` | 参数 `status/connection_id/uid/page/page_size`；返回 `{items,total}`（与 `list_deliveries` 同形状）；`_require_admin()`（行内含完整报文，与同族端点同门槛） |
| POST | `/api/v2/integrations/collab/holds/<int:hold_id>/replay` | `_require_admin()`；`ds` 与 `_collab_receiver` 必须就绪（否则 500）；调用 `collab_hold.replay` |
| POST | `/api/v2/integrations/collab/holds/<int:hold_id>/discard` | `_require_admin()`；调用 `discard` |

`replay` 的 `InboundContext` 取 hold 行的 `connection_id`、`object_type` 对应连接行的 `tenant_id`、`peer_message_id`。
`replay` / `discard` 各写一条应用日志（`id / status / detail`）作为操作留痕；行内 `status / replayed_at / last_error` 是业务事实，不额外写 `audit_logs`（与 `notification_deliveries` 现状一致）。

### 3.6 新增 `meta/handlers/collab_handlers.py`

`CollabHoldExpireHandler`：`execute(params, context)` → `collab_hold.expire(context['data_source'])`，返回 `{'success': True, 'expired': n}`；异常由调度器统一记账。

### 3.7 修改 `meta/core/maintenance_scheduler.py` + `meta/server.py`

- `DEFAULT_JOBS` 追加 `{'code': 'collab_hold_expire', 'handler': 'collab_hold_expire', 'schedule': '0 3 * * *', 'trigger_mode': 'cron', 'enabled': True}`；
- `server.py` 的 `_maintenance_handlers` 追加 `'collab_hold_expire': CollabHoldExpireHandler()`，并 import。

### 3.8 新增 `meta/migrations/v345__inbound_hold.py`

照 v338 模板：`MIGRATION_NAME='v345__inbound_hold'`；`CREATE TABLE IF NOT EXISTS collab_inbound_hold(...)` + `CREATE UNIQUE INDEX IF NOT EXISTS uq_inbound_hold_message ON collab_inbound_hold(tenant_id, connection_id, peer_message_id)` + 两条普通索引；`verify()` 断言表与索引存在。DDL 与 YAML 同构，由 `sync_schema --check --against snapshot` 兜底防漂移。

### 3.9 UI 运行面接入（2026-11-22 补充）

复用 `notification_delivery` 的运行面范式，三处成对声明（任一处缺失即不显示或启动报错）：

| 文件 | 改动 |
|---|---|
| `meta/schemas/collab_inbound_hold.yaml` | `ui_view_config`：`skip_auto_menu: true`；`menu`（`integration-collab-holds` / 入站暂存 / `/system/integration-collab-holds` / `Timer` / `#8b5cf6` / `sort_order: 59` / `parent: system`）；`list`（`data_source.url=/api/v2/integrations/collab/holds`、`items_path: data.items`、行内 `replay`/`discard` 动作、`enabled_when.status in [holding]`）；`form` / `detail` 三态同备 |
| `meta/scripts/init_menu_permissions.py` | `system_menus` 追加 `integration-collab-holds`（`page_type: custom_page`、无 BO 绑定、`required_permissions: ['*']`）——YAML 声明了 menu code 而此处无条目会 `raise ValueError` |
| `src/router/modules/system.js` | 追加 `/system/integration-collab-holds`，复用 `IntegrationResourceView.vue`，`meta.requiresAdmin: true` + `integrationResource.objectType: 'collab_inbound_hold'` |

菜单展示字段只写 YAML；菜单声明哈希覆盖全部 schema yaml 字节，新增 `ui_view_config` 会自动触发一次全量同步，无需 bump `_SYNC_DECLARATION_VERSION`。

## 4. 验收断言（AC-31～AC-36）

| AC | 断言 |
|---|---|
| AC-31 | 策略 `action=hold`：业务表 0 行、`change_events` 0 条、hold 行 `status=holding` 且 `payload_hash` 与报文一致；同报文二次入站不新增 hold 行 |
| AC-32 | replay：业务表按 uid 落库、hold → `replayed`；二次 replay 返回首次结论且不重复写库 |
| AC-33 | discard：hold → `discarded`，业务表仍 0 行；二次 discard 幂等 |
| AC-34 | 过期：`expires_at` 已过的 holding → `expired`，且仅 1 条 `collab.inbound_exception(reason=hold_expired)`；再次扫描不再写第二条 |
| AC-35 | 保存期策略：`action=hold` 通过 `collab_policy.validate`，未知 action 仍 400 |
| AC-36 | UI 契约：`collab_inbound_hold.yaml` 声明 `data_source` 且 ui-meta 返回同源配置、不注入默认动作；菜单 `integration-collab-holds` 在 YAML 与 `init_menu_permissions.py` 双向存在；GET 列表非管理员 403 |

## 5. 验证命令

```
python -m meta.tools.sync_schema --generate
python -m meta.tools.sync_schema --check --against snapshot
python d:\filework\test.py --file meta/tests/test_collab_hold.py,meta/tests/test_collab_policy.py,meta/tests/test_collab_receiver.py,meta/tests/test_maintenance_scheduler.py --force
python d:\filework\test.py --file meta/tests/api/test_ui_meta_data_source.py,meta/tests/api/test_collab_holds_api.py,meta/tests/test_integration_metadata_consistency.py --force
```

## 6. 风险与回滚

- 新增表 + 只加策略闭集值，不改既有取值 → 存量连接默认行为不变；
- 迁移与建表均幂等；回滚只需停用 cron 作业（`enabled=False`）并保留表（数据可人工导出）；
- 不在主工作树提交（当前工作树含他任务未提交改动），改动留待 PM 授权后按显式路径提交。

## 7. 待批准

批准后按 [tasks-w1-inbound-hold-2026-11-22.md](./tasks-w1-inbound-hold-2026-11-22.md) 顺序执行。
