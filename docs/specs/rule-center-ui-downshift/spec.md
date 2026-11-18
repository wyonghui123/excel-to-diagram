# 规则中心 UI 逻辑下沉与通用化（Spec）

> 状态：待评审
> 日期：2026-11-17
> 关联：`docs/specs/spec-rule-model-2026-11-10.md` §13、`docs/specs/notification-rule-scenario/spec.md`

## 1. 背景与目标

规则中心前端 `src/views/RuleCenterPage.vue` 目前承担了四类本应由后端/元数据承担的职责：

1. 本地筛选 + 本地分页（`filteredRows` / `limit: 500`），后端已返回 `total` 却未使用；
2. 动作可用性判定（`canPublish` / `canRollback` / `canEditConfig`）在前端用历史行 + 目标白名单硬编码推断；
3. P2 动作清单硬编码在 `hasP2Action()`；
4. 通知规则的枚举（事件名 / 渠道 / 收件人 / 去重）在前端与后端三处各自定义。

目标：筛选/分页/动作可用性/枚举全部由后端与视图元数据提供，前端只做渲染。

## 2. 非目标

- 不新增数据表、不改表结构（零 DDL）。
- 不改规则求值 / 投递语义（仅抽取常量真源）。
- 不新增前端测试文件；前端以构建与现有测试回归验证。

## 3. 实现契约摘要（实现期只读本节）

```
后端服务  meta/services/rule_catalog_service.py
  list_rules(...) 新增 6 参数：scope_bo / source_bo / target_bo /
    document_type / line_type / item_group；helper _dimension_value(item, key)
    依次查 item → item['factors'] → item['detail']，键候选 key / key+'_id'
  get_rule(rule_key) 增加 available_actions:
    {edit_config: bool, publish: bool, rollback: bool,
     reasons: {edit_config, publish, rollback}}
  get_view_config() 增加:
    config['notification_options'] = {events, channels, recipient_kinds, dedupe_modes}
    config['tabs'][i]['p2'] = bool(actions & P2_ACTIONS)
  P2_ACTIONS = ('edit','publish','rollback','simulate','view_source')

API  meta/api/rule_center_api.py
  GET /rules: 加 @require_permission('rule_center:read') + 透传 6 个 query 参数

枚举真源  meta/core/notification_contract.py（新建）
  NOTIFICATION_TAG / RECIPIENT_KINDS / DEDUPE_MODES / SUPPRESS_REASONS /
  DEFAULT_CHANNEL / DELIVERY_CHANNELS / RECIPIENT_KIND_LABELS /
  DEDUPE_MODE_LABELS / EVENT_OPTIONS
  以下模块改为从这里导入（不再本地重复定义）：
    meta/services/change_event_dispatcher.py（DELIVERY_CHANNELS）
    meta/core/notification_rule_evaluator.py（4 个常量）
    meta/core/rule_declaration_validator.py（4 个常量 + 渠道/事件闭集）

元数据  meta/schemas/rule_center_view.yaml
  notification 页签 columns: [rule_key, name, rule_type, scope_bo,
    event_name, channels, dedupe, status]
  column_labels 增加 event_name / channels / recipient_kinds / dedupe

前端  src/views/RuleCenterPage.vue
  reload(pageValue?) 使用 tab.filters + limit=pageSize + offset=(page-1)*pageSize
  目录表格 :data="rows"，分页 :total="total"，@current-change / @size-change
  canPublish / canRollback / canEditConfig 改读 detailRow.available_actions
  hasP2Action(tab) → Boolean(tab.p2)

零 DDL；不改 notification_deliveries / 规则求值语义。
```

## 4. 逐项设计

### 4.1 后端筛选下沉（s1）

文件：`meta/services/rule_catalog_service.py`

- 模块级 helper：

```python
def _dimension_value(item, key):
    """维度值取值：顶层 → factors → detail；兼容 `<key>` 与 `<key>_id`。"""
    for source in (item, item.get('factors') or {}, item.get('detail') or {}):
        for candidate in (key, f'{key}_id'):
            value = source.get(candidate)
            if value not in (None, ''):
                return value
    return None
```

- `list_rules()` 新增关键字参数（默认 `None`）：
  `scope_bo, source_bo, target_bo, document_type, line_type, item_group`
- 过滤实现（在既有 `domain/bo/layer` 之后、`keyword` 之前）：

```python
if scope_bo:
    items = [i for i in items if str(i.get('scope_bo') or '') == scope_bo]
for key, value in (('source_bo', source_bo), ('target_bo', target_bo),
                   ('document_type', document_type), ('line_type', line_type),
                   ('item_group', item_group)):
    if value:
        items = [i for i in items
                 if str(_dimension_value(i, key) if _dimension_value(i, key) is not None else '') == value]
```

- 保留既有 `bo`（等价 `scope_bo` 的旧键），不改语义。

### 4.2 API 透传与权限（s2）

文件：`meta/api/rule_center_api.py` `list_rules()`

- 装饰器顺序与 `/health` 一致：`@login_required` 后加 `@require_permission('rule_center:read')`。
- 透传：`scope_bo / source_bo / target_bo / document_type / line_type / item_group` 均取 `args.get(...) or None`。

### 4.3 详情 `available_actions`（s3）

文件：`meta/services/rule_catalog_service.py` `get_rule()`

```python
def _available_actions(self, item):
    from meta.core.rule_targets import target_for_rule_key
    from meta.services.rule_config_publish_service import get_rule_config_publish_service
    actions = {'edit_config': False, 'publish': False, 'rollback': False,
               'reasons': {}}
    target = target_for_rule_key(item['rule_key'])
    actions['edit_config'] = bool(item.get('configurable') and target)
    if not target:
        actions['reasons'] = {'edit_config': 'not_configurable',
                              'publish': 'not_configurable',
                              'rollback': 'not_configurable'}
        return actions
    try:
        history = get_rule_config_publish_service().history(
            target=target, rule_key=item['rule_key'], limit=50)
        rows = history.get('items') or []
    except Exception:
        actions['reasons'] = {'publish': 'unavailable', 'rollback': 'unavailable'}
        return actions
    latest = rows[0] if rows else None
    actions['publish'] = bool(latest and latest.get('action') == 'SAVE'
                              and (latest.get('extra') or {}).get('draft_id'))
    actions['rollback'] = any(r.get('action') == 'PUBLISH' for r in rows)
    if not actions['publish']:
        actions['reasons']['publish'] = 'no_draft'
    if not actions['rollback']:
        actions['reasons']['rollback'] = 'no_published_version'
    return actions
```

- `get_rule()` 返回前 `item['available_actions'] = self._available_actions(item)`。

### 4.4 通知规则 descriptor（s4）

文件：`meta/services/rule_catalog_service.py` `_bo_yaml_descriptors()`

- 当 `notification in tags` 时，`detail` 追加：
  `event_name`、`condition_summary`、`channels`（list）、`recipients`（原样）、
  `recipient_kinds`（`sorted({r.get('kind') for r in recipients})`）、`dedupe`。
- 文件：`meta/schemas/rule_center_view.yaml` 通知页签 columns 与中文名同步（见 §3）。

### 4.5 枚举单真源（s5）

新建 `meta/core/notification_contract.py`：

```python
NOTIFICATION_TAG = 'notification'
RECIPIENT_KINDS = frozenset({'record_owner', 'creator', 'role', 'user', 'followers'})
DEDUPE_MODES = frozenset({'per_event', 'per_recipient'})
SUPPRESS_REASONS = ('no_rule_matched', 'channel_unsupported', 'recipient_unresolved',
                    'duplicate_suppressed', 'rule_disabled')
DEFAULT_CHANNEL = 'in_app'
DELIVERY_CHANNELS = ('in_app', 'webhook', 'im', 'email', 'sms')
RECIPIENT_KIND_LABELS = {...中文名...}
DEDUPE_MODE_LABELS = {'per_event': '按事件去重', 'per_recipient': '按收件人去重'}
EVENT_OPTIONS = tuple(sorted(ALL_EVENTS))  # from meta.core.event_names
```

改造点：

- `change_event_dispatcher.py`：删除本地 `DELIVERY_CHANNELS`，改 `from meta.core.notification_contract import DELIVERY_CHANNELS`。
- `notification_rule_evaluator.py`：删除 5 个本地常量定义，改为从 contract 导入（保留模块级名字，既有引用不破）。
- `rule_declaration_validator.py`：删除重复定义与延迟导入，改从 contract 导入 `NOTIFICATION_TAG / RECIPIENT_KINDS / DEDUPE_MODES / DELIVERY_CHANNELS`。
- `RuleCatalogService.get_view_config()`：注入

```python
config['notification_options'] = {
    'events': list(EVENT_OPTIONS),
    'channels': list(DELIVERY_CHANNELS),
    'recipient_kinds': [{'id': k, 'label': RECIPIENT_KIND_LABELS[k]} for k in sorted(RECIPIENT_KINDS)],
    'dedupe_modes': [{'id': k, 'label': DEDUPE_MODE_LABELS[k]} for k in sorted(DEDUPE_MODES)],
}
```

### 4.6 前端去硬编码（s6）

文件：`src/views/RuleCenterPage.vue`

- `reload(pageValue)`：

```js
const params = {
  limit: pageSize.value,
  offset: (page.value - 1) * pageSize.value,
}
if (tab.sources?.length) params.sources = tab.sources.join(',')
for (const key of tab.filters || []) {
  const value = filters[key]
  if (value !== '' && value !== null && value !== undefined) params[key] = value
}
const response = await listRules(params)
rows.value = response.success ? response.data?.items || [] : []
total.value = response.success ? (response.data?.total ?? 0) : 0
```

- 页码入口：`reload(pageValue)` 首行 `page.value = Number.isInteger(pageValue) && pageValue > 0 ? pageValue : 1`；模板 `@current-change="reload"`、`@size-change="reload"`。
- 目录表格 `:data="rows"`、分页 `:total="total"`；holds / health 分支继续用 `filteredRows` / `pagedRows`（数据源不同，不下沉）。
- `canPublish/canRollback/canEditConfig`：

```js
const availableActions = computed(() => detailRow.value?.available_actions || {})
const canPublish = computed(() => canWriteConfig.value && Boolean(availableActions.value.publish))
const canRollback = computed(() => canWriteConfig.value && Boolean(availableActions.value.rollback))
const canEditConfig = computed(() => canWriteConfig.value && Boolean(availableActions.value.edit_config))
```

- `hasP2Action(tab)` → `return Boolean(tab.p2)`。

## 5. 接口契约

`GET /api/v2/rules` 新增 query：`scope_bo, source_bo, target_bo, document_type, line_type, item_group`（均为精确匹配字符串）。
`GET /api/v2/rules/<rule_key>` 响应新增 `available_actions`（结构见 §4.3）。
`GET /api/v2/rules/view-config` 响应新增 `notification_options` 与 `tabs[].p2`。

## 6. 测试与验证

后端：

- `python d:\filework\test.py --file meta/tests/test_rule_center_api.py`
  - 新增：`test_list_rules_dimension_filters`（monkeypatch `service._collect` 构造 items）
  - 新增：`test_get_rule_available_actions`（configurable 项 + 无草稿 → publish False/reason no_draft）
  - 新增：`test_view_config_notification_options_and_p2`
- `python d:\filework\test.py --file meta/tests/test_rule_center_view_contract.py`
- `python d:\filework\test.py --file meta/tests/test_notification_rule_evaluator.py`
- `python d:\filework\test.py --file meta/tests/test_notification_rule_delivery.py`
- 若存在声明校验测试，另跑其文件。

前端：

- 现有 vitest 全量（如 `npm run test:unit` 不可用则 `npx vitest run`）；不新增测试文件。
- 手工/构建校验：`npm run build` 通过，规则中心页签切换、分页、筛选无回归。

## 7. 风险与回滚

- 权限新增：仅 admin/已授权角色可访问 `GET /rules`；若存在未授权调用方会 403（预期收紧）。
- `available_actions` 依赖 audit_logs 读取失败时降级为 False + reason，不阻断详情。
- 常量迁移若遗漏引用，由通知相关 4 个测试文件覆盖。
- 回滚：按文件粒度 `git revert`；无 DB 迁移。

## 8. 审批

请确认 §3 契约与 §4 设计后执行；执行顺序：s1+s2 → s3 → s4+s5 → s6 → 回归。
