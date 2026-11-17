# Spec：`notification` 规则场景落地（M8-1 ~ M8-4）

> **状态**：待批准（Spec Mode）
> **设计真源**：`docs/specs/spec-rule-model-2026-11-10.md` §13（v1.4）
> **本文件职责**：把 §13 落成**可直接执行**的改动清单（文件 / 函数 / 契约 / 验证）。
> **不新增**：`RuleType`、`notification_rules` 表、第二套通知系统。

---

## 1. 结论与边界

`notification` 是 `change_events` 的**消费侧路由规则**：回答「要不要发、发给谁、走哪个渠道、用哪套文案」，只产出 `NotificationDecision`，不接管投递重试。

| 本期做 | 本期不做（明确边界） |
|---|---|
| 规则注册（3 处）+ BO YAML 解析 + 5 项加载期校验 | 新增投递表 / 新渠道实现 |
| `NotificationDecision` + explain + trace `notify` 节点 | 模板规则化（模板仍是内容资产） |
| 收件人解析（actor 目录 / 角色）、渠道、模板、去重键 | 渠道级自定义重试策略 |
| `_handle_notify` payload 只增键 | 改写 `event_outbox` 重试 / 死信 |
| 与 `change_subscriptions` 三层优先级（规则优先，订阅记 `duplicate_suppressed`） | 规则收件人走全新投递存储（复用既有注入通道） |

**投递边界**：L1 规则命中后，`ChangeEventDispatcher.dispatch()` 按「收件人×通道」合成投递目标（无订阅行），以 `recipient_key`（规则收件人 `user:<id>` / 订阅 `sub:<id>`）落既有 `notification_deliveries`，复用 in_app / webhook 投递链（v283 原地扩展唯一键，不新建表）。`_handle_notify` 仍是规则动作链的注入通道，两者共用同一套路由结果。

---

## 2. 注册表改动（M8-1）

文件：`meta/core/rule_scenarios.py`，仅 3 处增量。

1) `SCENARIOS` 末尾追加：

```python
ScenarioSpec(
    scenario='notification', source='notification',
    semantic_class='action', semantic_type='notification',
    legacy_rule_type='trigger', trace_policy='all',
    factor_keys=('object_type', 'event_name', 'org_id'),
    instrumented=True, configurable=False, publishable=False,
    stage='notify', handler='notification', global_projection=False,
)
```

2) `SOURCE_ORDER` 末尾追加 `'notification'`。

3) `SOURCE_CARRIERS['notification'] = 'bo_yaml'`。

派生量（`SOURCES / TRACE_SCENARIOS / TRACE_STAGES / TRACE_SCENARIO_HANDLERS / DIMENSION_FIELDS`）不手写，自动随注册表更新。

---

## 3. 模型与解析（M8-1）

### 3.1 `meta/core/models.py`

`MetaRule` 增加（通用）：

```python
source_tags: List[str] = field(default_factory=list)   # 逻辑归属（如 notification / validation）
```

`MetaTrigger` 增加（仅 notification 规则使用，未声明则保持默认）：

```python
event_name: str = ""
channels: List[str] = field(default_factory=list)
recipients: List[Dict[str, Any]] = field(default_factory=list)
notification_template: str = ""      # YAML key: template
dedupe: str = ""
augment_subscribers: bool = False    # TBD-15：默认不叠加自订阅者
```

### 3.2 `meta/core/yaml_loader.py`

- `parse_rule()`：在 `rule.depends_on = ...` 之后增加
  `rule.source_tags = [str(t) for t in (data.get("source_tags") or []) if str(t).strip()]`。
- `parse_trigger_rule()`：把以下 YAML 键映射到新字段：
  `event_name`、`channels`、`recipients`（仅保留 dict 项）、`template`→`notification_template`、`dedupe`（小写）、`augment_subscribers`（bool）。

---

## 4. 加载期校验（M8-1）

文件：`meta/core/rule_declaration_validator.py`，新增 `validate_notification_rules(objects=None)` 并纳入 `validate_all()`（九域 → 十域）。

只校验 `source_tags` 含 `notification` 的规则：

| 检查 | 规则 | 错误码 |
|---|---|---|
| `event_name` | 非空且 ∈ `meta.core.event_names.ALL_EVENTS` | `RULE_NOTIFICATION_EVENT_UNKNOWN` |
| `channels` | 每项 ⊆ `change_event_dispatcher.DELIVERY_CHANNELS`（函数内延迟导入，避免 core→services 顶层依赖） | `RULE_NOTIFICATION_CHANNEL_INVALID` |
| `recipients[].kind` | ∈ `{record_owner, creator, role, user, followers}`；`role`/`user` 必须有 `ref` | `RULE_NOTIFICATION_RECIPIENT_KIND_INVALID` |
| `dedupe` | 空值按 `per_recipient`；非空 ∈ `{per_event, per_recipient}` | `RULE_NOTIFICATION_DEDUPE_INVALID` |
| `condition` | `condition_converter.validate_condition_text` 可完整解析（禁止运行时静默丢条件） | `RULE_NOTIFICATION_CONDITION_INVALID` |

`template` 缺失**不报错**：运行期回退为事件名 + 平台默认文案（§13.4 的 warning 语义，不阻断加载）。

---

## 5. 求值器（M8-2）

新文件：`meta/core/notification_rule_evaluator.py`。

### 5.1 常量

```python
NOTIFICATION_TAG = 'notification'
RECIPIENT_KINDS = frozenset({'record_owner', 'creator', 'role', 'user', 'followers'})
DEDUPE_MODES = frozenset({'per_event', 'per_recipient'})
SUPPRESS_REASONS = ('no_rule_matched', 'channel_unsupported',
                    'recipient_unresolved', 'duplicate_suppressed', 'rule_disabled')
DEFAULT_CHANNEL = 'in_app'
```

### 5.2 契约

```python
@dataclass
class NotificationDecision:
    matched: bool
    send: bool
    rule_key: str
    channels: List[str]
    recipients: List[Dict[str, Any]]   # [{'kind','ref','user_ids'}]
    template: str
    dedupe_key: str
    dedupe_keys: List[str]             # 多渠道展开（首项 = dedupe_key）
    suppress_reason: Optional[str]
    augment_subscribers: bool
    explain: List[Dict[str, Any]]      # rule_hit: field/op/expected/actual/passed
    routing: Dict[str, Any]            # channels/recipients/template/dedupe_key
    evaluations: List[Dict[str, Any]]  # trace 用：每条规则 status
```

`to_dict()` 输出上述字段；`send=False` 时 `suppress_reason` 必填。

### 5.3 规则选取

- 从 `meta.core.models.registry.get(object_type).rules` 过滤：`rule_type == TRIGGER` 且 `'notification' in source_tags`。
- 事件匹配：`rule.event_name == event['event_name']`（兼容 `event_type`）。
- 治理排序：`priority DESC, effective_from DESC, id DESC`；取首条命中（`hit_policy=first`）。
- `enabled=False` → 记 `rule_disabled`；`effective_from/effective_to` 不满足 → 跳过并记入 `evaluations`。
- 条件求值：`validate_condition_text(rule.condition)` → 原子列表 → 转为 `rule_predicate.evaluate` 的节点（`field_id / operator / value_number|value_text|value_json`），输出 explain。
- 条件解析失败（运行期兜底）：视为不命中，`suppress_reason='no_rule_matched'`，不抛断业务。

### 5.4 收件人解析（fail-closed，TBD-16）

| kind | 解析 |
|---|---|
| `record_owner` | `record['owner_id']`，回退 `record['created_by']` |
| `creator` | `record['created_by']` |
| `user` | `recipients[].ref` 转 int |
| `role` | `roles.code = ref` → `user_roles` → `users.status='active'`；表缺失/查询失败 → 空 |
| `followers` | `record['follower_ids']`（list） |

- 每个 user_id 经 `actor_directory.resolve_actor_optional` 校验存在性；不存在则丢弃。
- 全部 `user_ids` 为空 → `send=False`、`suppress_reason='recipient_unresolved'`，**禁止回退管理员**。
- 输出保持输入顺序，用户级去重。

### 5.5 渠道与去重

- 渠道：`rule.channels` 非空 → 用之；否则模板 `channels`；仍无 → `['in_app']`。
- 去重键：字面量 `f"{event_id}:{channel}:{recipient_key}:{template}"`，`recipient_key = user:<id>`；
  `dedupe='per_event'` 时省略 `recipient_key` 段。多渠道 → `dedupe_keys[]`，`dedupe_key` 取首项。

---

## 6. trace 接线（M8-2）

文件：`meta/core/rule_trace_service.py`。

1) `_run_scenario()` 的 if/elif 链新增：

```python
elif handler == 'notification':
    return self._notification(object_type, record, factors, data_source, started)
```

> 必须补此分支：否则 `else` 会落到 `_doc_flow`，通知场景被静默按单据流求值（§13.3 已知坑）。

2) 新增 `_notification(...)`：

- 事件名取 `factors.get('event_name') or record.get('event_name')`。
- 缺失事件名 → `_envelope('notification', 'skipped', reason='event_name_missing', stage='notify', skip_reason='event_name_missing', detail={'rules': [...]}, factors={...})`。
- 有事件名 → 调 `evaluate(...)`，输出：
  - `decision='matched'`（send=True）/ `'not_matched'`（未命中）/ `'skipped'`（命中但被抑制）
  - `stage='notify'`
  - `detail={'routing': {...}, 'suppress_reason': ..., 'rules': evaluations}`
- 断言不出现 doc_flow 语义字段（`detail.rules[].source_bo` 等）。

---

## 7. `_handle_notify` payload 扩展（M8-3）

文件：`meta/core/rule_dispatcher.py`，`_handle_notify()`。

保留现有 4 键 `rule_key / object_type / record_id / message` 不变，**仅在 ctx 提供时追加**：

```python
for key in ('event_id', 'channels', 'recipients', 'template',
            'dedupe_key', 'suppress_reason'):
    value = ctx.get(key)
    if value not in (None, '', [], {}):
        payload[key] = value
```

---

## 8. 服务与 dispatcher 接线（M8-3 / M8-4）

新文件：`meta/services/notification_rule_service.py`。

```python
@dataclass
class NotificationPlan:
    rule_matched: bool
    send: bool
    suppress_reason: Optional[str]
    augment_subscribers: bool
    subscriptions: List[Dict[str, Any]]      # 过滤后交给 dispatcher 的订阅
    duplicate_suppressed: List[Dict[str, Any]]  # [{'channel','user_id','reason'}]
    decision: NotificationDecision
```

`NotificationRuleService(data_source)`：

- `evaluate(event, subscriptions=())` → `NotificationDecision`（模板查询注入 `notification_template_service.get_template`，失败 fail-open 到事件名）。
- `plan(event, subscriptions=())`：
  - 未命中 → 保留订阅；无订阅 → `suppress_reason='no_subscriber'`（L3）。
  - 命中但不发送（如 `recipient_unresolved`）→ 订阅置空（规则接管 + fail-closed）。
  - 命中且 `augment_subscribers=False`（默认）→ 订阅置空；与规则 `(channel, user_id)` 重叠的订阅记 `duplicate_suppressed`。
  - 命中且 `augment_subscribers=True` → 保留订阅，重叠项记 `duplicate_suppressed` 并从投递列表移除。
- `notify_payload(decision, event)` → 供 `_handle_notify` 的 ctx（旧键 + 新键）。

`meta/services/change_event_dispatcher.py` 的 `dispatch()`：在 `subscriptions = self._match(event)` 之后插入（异常一律降级为原位行为）：

```python
try:
    from meta.services.notification_rule_service import NotificationRuleService
    plan = NotificationRuleService(self.ds).plan(event, subscriptions)
    if plan.rule_matched:
        subscriptions = plan.subscriptions
except Exception as exc:
    logger.warning("[change_event] notification rule plan failed: %s", exc)
```

无 notification 规则时 `rule_matched=False`，订阅列表不变 → 存量行为零变化。

---

## 9. 验收与验证

| 编号 | 验收 |
|---|---|
| R-A13 | 非法 `event_name / channel / recipient.kind / dedupe / condition` 加载期报错，错误码稳定 |
| R-A14 | trace 出现 `stage=notify` 节点；未发送必有 `suppress_reason`；不落 doc_flow |
| R-A15 | 同一事件两次 `evaluate` 的 `dedupe_key` 完全一致；`_handle_notify` 旧键不变 |
| R-A16 | 规则与订阅重叠时规则优先，订阅侧记 `duplicate_suppressed` |

验证命令（唯一入口，禁 pytest 直跑）：

```powershell
python d:\filework\test.py --file meta/tests/test_notification_rule_scenarios.py
python d:\filework\test.py --file meta/tests/test_notification_rule_evaluator.py
python d:\filework\test.py --file meta/tests/test_notification_rule_wiring.py
```

回归（必跑，覆盖注册表派生与既有规则加载）：

```powershell
python d:\filework\test.py --file meta/tests/test_rule_scenarios_registry.py
python d:\filework\test.py --file meta/tests/test_rule_action_matrix.py
python d:\filework\test.py --file meta/tests/test_rule_declaration_wiring.py
```

---

## 10. 风险与回滚

| 风险 | 处置 |
|---|---|
| `rule_trace_service` 漏补 elif → 通知被当 doc_flow | 本方案把该分支列为 R-A14 必测项；测试断言 `stage=notify` 且 detail 无 `source_bo` |
| 新增 `source_tags` 影响既有规则解析 | 默认空列表；既有 YAML 无该键 → 行为不变；回归 `test_rule_declaration_wiring` |
| dispatcher 钩子影响存量投递 | 无规则时 `rule_matched=False`，不改订阅列表；异常降级 |
| 角色表结构差异导致解析失败 | 查询异常 → 空收件人 → `recipient_unresolved`（fail-closed，不误发） |

回滚：按文件还原上述 8 处改动；新增文件删除即可，无 DDL、无数据迁移。
