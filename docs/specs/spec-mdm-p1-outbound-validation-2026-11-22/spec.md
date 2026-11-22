# Spec：MDM-P1 ④ 出站统一校验（FR-5）

> 上游真源：`docs/specs/spec-tenant-model-2026-11-17/spec-master-data-governance-2026-11-22.md`
> §3.4 / §4.5 FR-5 / AC-MDM-15 / AC-MDM-16 / §8 落点 #8。
> 本文件把 FR-5 落成可实现、可验证的最小切片；不新增表、不新增列、不新增迁移。

---

## 0. 实现契约摘要（决策已经拍板）

```
声明      ：DQ 规则 YAML（meta/quality/rules/*.yaml，severity=error）+ schema 必填字段
校验器    ：meta/core/outbound_validation.py::validate_outbound(ds, event) -> {ok, violations[]}
调用点    ：ChangeEventDispatcher.dispatch() 最前端（匹配订阅 / 生成投递行之前）
失败后果  ：① 零 notification_deliveries 行（原事件）② 原事件 status=failed,
             status_reason=outbound_validation_failed ③ 写 1 条异常事件
             change_events(event_type=mdm.outbound_validation_failed)，payload 内
             business_state=disputed + violations ④ 无 force/skip/bypass 参数
校验性质  ：只读（仅 SELECT / ds.find / ds.query），不改业务表、不改水位
不做      ：新增表/列/迁移；把 change_events 当水位；改 constraint_engine 语义
```

### 决策 D-1：`disputed` 落在异常事件 payload，不落在业务行

FR-5 要求「校验只读，不修改业务数据」，因此**不能**把业务对象 status 改成 disputed；
`change_events.status` 的 CHECK 只有 `pending/processing/delivered/failed`（见
`meta/schemas/generated_schema.sql` L653），也不新增枚举。沿用 D5 与
`collab_receiver._write_exception`（L513-587）的既有口径：**异常事件 payload 带
`business_state='disputed'`** 即为「对象进入 disputed 可查」，不新建表/列。

### 决策 D-2：异常事件本身不再被校验（防递归）

异常事件 `mdm.outbound_validation_failed` 的 `object_type` 仍是被校验对象，
若再次走校验会再次失败并无限写事件。校验器内维护
`EXEMPT_EVENT_TYPES = {'collab.inbound_exception', 'mdm.outbound_validation_failed'}`，
按 **event_type** 豁免（不是对象白名单，不违反 AC-MDM-14）。

### 决策 D-3：基础设施异常 fail-open，校验结论 fail-closed

- 规则加载失败、`registry_get` 不可用、对象表不存在、记录查不到 → 记 warning 并放行
  （保护存量非 MDM 事件与旧库；与 dispatcher「fail-open」总约束一致）。
- 规则**已成功求值且不通过** → 严格阻断，无参数可绕过。

---

## 1. 新增 `meta/core/outbound_validation.py`

```python
EXEMPT_EVENT_TYPES = frozenset({'collab.inbound_exception',
                                'mdm.outbound_validation_failed'})

@dataclass
class OutboundViolation:
    source: str      # 'dq' | 'schema'
    rule_id: str     # DQ 规则 id；schema 违约为空串
    field: str       # 字段 id（不是 db_column）
    message: str

@dataclass
class OutboundValidationResult:
    ok: bool
    violations: List[OutboundViolation]
    def as_dict(self) -> dict   # {'ok', 'violations': [...]}

def validate_outbound(ds, event, *, rules=None, registry_get=None
                      ) -> OutboundValidationResult
```

`validate_outbound` 流程：

1. `event_type in EXEMPT_EVENT_TYPES` → `ok=True`。
2. 取 `object_type`、`object_id`（`event['object_id']`）；缺失 → `ok=True`。
3. `registry_get`（默认 `meta.get_meta_object`）取 MetaObject；取不到 → `ok=True`。
4. 规则来源：`rules` 显式传入则过滤 `severity=='error' and object==object_type`；
   否则 `data_quality.load_rules()` 读同一批 YAML，进程内按
   `(path, mtime, size)` 签名缓存（dispatch 是逐事件调用，避免每事件重读 3 个 YAML）。
5. 取记录：`ds.find(meta_obj.table_name, filters={'id': object_id}, limit=1)`；
   取不到且 `event` 有 `uid` 时按 `uid` 再试；仍取不到 → `ok=True`。
6. 逐条 DQ error 规则做**单记录**求值（复用闭集语义，不新建规则库）：
   `required / unique / regex / range / enum_membership / referential_exists /
   xref_snapshot_mismatch`；`not_null_rate` 是聚合规则，单记录不适用 → 跳过（文档注明）。
7. schema 必填：`meta_obj.fields` 中 `required and not computed and not default` 的字段，
   记录值为 `None/''` → violation（`source='schema'`）。
8. 返回结果；**全程只读**。

`unique` 单记录实现：按 `rule.params.group + [db_column]` 同值计数，排除自身
`id != object_id`；`xref_snapshot_mismatch` 复用 DQ 的 `NOT EXISTS` 条件与 `exempt`
语义，仅限定到当前记录。

---

## 2. 修改 `meta/services/change_event_dispatcher.py`

| 位置 | 改动 |
|---|---|
| 常量区 | 新增 `STATUS_REASON_OUTBOUND_VALIDATION = 'outbound_validation_failed'` |
| `dispatch()` L209 起，`stats` 初始化后 | `if not self._outbound_gate(event_id, event): return stats`（全零 stats） |
| 新增方法 | `_outbound_gate(event_id, event) -> bool` |
| 新增方法 | `_record_outbound_dispute(event_id, event, result) -> None` |

`_outbound_gate`：

```
ds 为空 → True
event_type 在 outbound_validation.EXEMPT_EVENT_TYPES → True
try: result = validate_outbound(self.ds, event)
except Exception: logger.warning(...); return True          # D-3 fail-open
if result.ok: return True
try: self._record_outbound_dispute(event_id, event, result)
except Exception: logger.warning(...)                       # 证据写失败不阻断判定
self._mark(event_id, STATUS_FAILED, STATUS_REASON_OUTBOUND_VALIDATION)
return False
```

`_record_outbound_dispute`：

- 去重：查 `change_events` 中 `(object_type, object_id, event_type=mdm.outbound_validation_failed)`，
  解析 payload，若已存在 `source_event_id == event_id` 则直接返回（重复派发不重复留证）。
- 写证据：`ChangeNotificationService(self.ds).publish_event(ChangeEventRequest(
  object_type=event['object_type'], object_id=event['object_id'],
  event_type=OUTBOUND_VALIDATION_FAILED,
  payload={'business_state': 'disputed', 'source_event_id': event_id,
           'source_event_type': event.get('event_type'),
           'violations': result.as_dict()['violations'],
           'checked_at': datetime.now().isoformat()},
  channels=['in_app'], force=True))`（函数内 import，避免循环依赖）。

注意：异常事件走正常发布链，可能按订阅/规则产生它自己的 in_app 投递行；
**原事件**的 `notification_deliveries` 行数为 0，这是 AC-MDM-15 的判定口径。

---

## 3. 修改 `meta/core/event_names.py`

新增平台保留事件常量并登记：

```python
MDM_OUTBOUND_VALIDATION_FAILED = 'mdm.outbound_validation_failed'
ALL_EVENTS = frozenset({... 原集合 ..., MDM_OUTBOUND_VALIDATION_FAILED})
```

`outbound_validation.py` 与 dispatcher 均从该常量取值，不写字面量。

---

## 4. 测试 `meta/tests/test_outbound_validation.py`

沿用 `meta/tests/test_data_quality.py` 的临时库/注入口径；用例：

| # | 断言 |
|---|---|
| 1 | `required` 规则 + 空值记录 → `ok=False`，violation.rule_id 正确 |
| 2 | 合格记录 → `ok=True`，零 violations |
| 3 | `unique`：同 code 两行 → 目标记录违规；仅自身一行 → 通过 |
| 4 | schema 必填字段为空 → `source='schema'` violation |
| 5 | 只读：校验前后 `SELECT *` 行内容与行数完全一致 |
| 6 | dispatcher 集成：失败记录 `dispatch()` → 原事件 event_id 零投递行；`change_events` 出现 `mdm.outbound_validation_failed` 且 payload `business_state=disputed`；原事件 `status=failed`、`status_reason=outbound_validation_failed` |
| 7 | 重复 `dispatch()` 同一失败事件 → 异常事件仍只有 1 条 |
| 8 | 派发 `mdm.outbound_validation_failed` 事件 → 不触发校验、不递归 |
| 9 | `inspect.signature(validate_outbound)` 无 `force/skip/bypass` 参数（无绕过入口） |

---

## 5. 验证步骤

```powershell
python d:\filework\test.py --file meta\tests\test_outbound_validation.py
python d:\filework\test.py --file meta\tests\test_data_quality.py
python d:\filework\test.py --file meta\tests\test_change_event_worker.py
python d:\filework\test.py --file meta\tests\test_change_event_dispatcher_feishu.py
python d:\filework\test.py --file meta\tests\test_message_center_inbox.py
python d:\filework\test.py --file meta\tests\test_message_center_retry.py
python d:\filework\test.py --file meta\tests\test_integration_route_delivery.py
```

（若 `test_delivery_watermark.py` 存在则一并跑；禁 pytest。）

## 6. 批准门

- 只暂存本切片 4 个文件（新增 3、修改 2：`outbound_validation.py`、
  `test_outbound_validation.py`、本 spec/tasks 之外的 3 个源码文件）。
- **未经用户确认不 commit**；不 stash / 不触碰 `meta/tools/declaration_gate.py`
  与他人未提交文档、`MagicMock/`、`public/docs/**/*.mp4` 删除项。
