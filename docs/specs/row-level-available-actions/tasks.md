# 行级 available_actions 下沉（批次三）— 任务清单

> 依据：`./spec.md`（已定稿，无待确认项）
> 状态：已实施（2026-11-17）
> 约束：不改 `POST /actions/evaluate`；不改按钮布局；不做动作级 i18n。

## [x] T1 后端判定模块（新文件）

文件：`meta/services/row_action_availability.py`

- `ROW_ACTION_POSITIONS = {'row', 'inline'}`
- `ROW_ACTION_IDS = {'edit', 'delete', 'view', 'detail'}`
- `SYSTEM_ROW_REASON = 'system_record'`，`MAX_ROW_ACTIONS = 8`
- `collect_row_actions(meta_obj) -> list[dict]`
  - 读 `ui_view_config.list.actions`，为空再读 `list_config.actions`（与 `ActionPolicy._load_from_meta_object` 同路径）
  - 过滤：`position ∈ ROW_ACTION_POSITIONS` 或 `id/key ∈ ROW_ACTION_IDS`
  - id 归一化小写去重，保持声明顺序，截断 `MAX_ROW_ACTIONS`
- `is_system_record(object_type, record) -> bool`
  - `record.is_system is True` / `record.system_value is True`
  - `object_type == 'enum_type' and record.get('category') == 'system'`
- `attach_available_actions(meta_obj, items, *, object_type, permission_checker, condition_evaluator, data_source, records=None) -> None`
  - 步骤：取 ids → 取 actions → 任一为空直接 return（不写字段）
  - 记录读取：优先用传入 `records`；否则一次 `data_source.find(meta_obj.table_name, {'id__in': ids})`
  - `create_action_policy(meta_obj).evaluate_batch(ids, actions, permission_checker, condition_evaluator, records)`
  - 逐行深拷贝 verdict；`is_system_record` 为真时仅把仍 `enabled=true` 的 `edit/delete` 覆盖为
    `{enabled: false, reason: 'system_record', required_permission: 原值}`（单调 true→false）
  - 就地写 `item['available_actions']`；整体 `try/except` 只 `logger.warning`，不抛

验证：`python -m compileall meta/services/row_action_availability.py`（语法）+ T5 单测。

## [x] T2 列表接口接入

文件：`meta/api/bo_api.py`

- 新增模块内函数 `_attach_inline_actions(object_type, items)`：
  - `user = _get_current_user_safe()`；非 dict / 无 `user_id|id` → 直接 return（不伪造）
  - `meta_obj = registry.get(object_type)`；空 → return
  - 调 `attach_available_actions(..., permission_checker=_eval_permission_checker(user_id), condition_evaluator=_eval_condition_evaluator(), data_source=_get_data_source())`
  - 外层 `try/except` + `logger.warning`，绝不改变列表 200
- `query_bo`（`:1216`）两处调用，均在 `mask_records` 之后：
  - list 分支：`:1298` 后 → `_attach_inline_actions(object_type, raw_data)`
  - dict 分支：`:1313` 后 → `_attach_inline_actions(object_type, result.data['items'])`

验证：T5 测试 + 手工用 `curl.exe` 查一个声明了行级动作的对象（`task_run` / `integration_connection`）。

## [x] T3 前端列表消费

文件：`src/composables/useMetaList.js`

- 新增模块内纯函数 `_extractInlineAvailability(items)`：任一行 `available_actions` 为非数组对象即返回 `{ [String(id)]: dict }`，否则 `null`
- `loadList` 成功分支（`:581`）：
  - `const inline = _extractInlineAvailability(data.value)`
  - `inline` → `actionAvailability.value = inline; actionEvalFailed.value = false`
  - 否则 `void refreshActionAvailability()`（旧后端兼容）
- `getRowActions`（`:1086`）：
  - 保留 `resolveVerdict`
  - `checkPermission`：verdict 命中 → `verdict.enabled === true`；**未命中 → `_checkPermission(action)`**（不再因 availability 存在而直接 false）
  - `checkCondition`：本行有 verdict 才跳过本地条件；否则仍本地求值
- `refreshActionAvailability` 不变（跨页/兜底通道保留）

验证：`npx vitest run src/composables/__tests__/useMetaList.action_availability.spec.js` + T6 新用例。

## [x] T4 前端策略收口 + 文案

文件：`src/services/actionPolicyService.js`

- `canPerformAction` 开头：`const verdict = row?.available_actions?.[normalizeActionKey(action)]`；命中 → `{ allowed: !!verdict.enabled, reason: verdict.reason || '' }`
- 现有函数体原样改名为 `_legacyCanPerformAction`，未命中时调用
- `filterByRowPolicy` / 导出签名不变

文件：`src/components/meta/ActionBar.vue`

- `REASON_TEXT` 增 `system_record: '系统内置数据，不可修改或删除'`

验证：`npx vitest run src/services/__tests__/actionPolicyService.spec.js`。

## [x] T5 后端测试

文件：新增 `meta/tests/api/test_bo_list_available_actions.py`（fixture 对齐 `test_action_evaluate_batch.py`）

1. 有 `edit` 权限 → `enabled=true`、`reason=''`
2. 无 `delete` 权限 → `enabled=false`、`reason='no_permission'`
3. 对象 `mutability=locked` → `readonly_object`
4. `is_system=true` 行 → `edit/delete` 均为 `system_record`
5. 条件不满足 → `precondition_false`
6. `evaluate_batch` 抛异常（monkeypatch）→ 200 且响应无 `available_actions` 键
7. 对象未声明行级动作 → 响应无 `available_actions` 键

运行：`python d:\filework\test.py --file meta/tests/api/test_bo_list_available_actions.py`

## [x] T6 前端测试 + 构建

- `src/services/__tests__/actionPolicyService.spec.js`：+2 例（字段命中优先 / 缺失回退本地）
- 新增 `src/composables/__tests__/useMetaList.inlineActions.spec.js`：
  - 响应带字段 → `boService.evaluateActions` 未被调用
  - 响应不带字段 → 被调用一次
  - 带字段但某 action 无 verdict → 回退 `_checkPermission`（不误禁用）
- 回归：`npx vitest run src/composables/__tests__/useMetaList.action_availability.spec.js src/services/__tests__/actionPolicyService.spec.js`
- `npm run build`

## 手工验收

1. 列表行按钮与改前一致；系统内置行 tooltip 文案正确。
2. 新后端：列表加载后无 `/actions/evaluate` 请求；旧后端仍回退发出。
3. 跨页勾选批量删除，可用性与后端 403 一致。
4. 行级动作对象 200 行首屏无可感知变慢。

## 回滚

- 后端：移除 `query_bo` 两处 `_attach_inline_actions` 调用即可。
- 前端：`_legacyCanPerformAction` 保留一个版本周期；`loadList` 去掉 inline 分支即回到 evaluate。

## 明确不做

- 不加 `?_with_actions=0` 开关（spec §9 结论 1）
- 不支持 `code='system'` 之类的第 4 类系统行判定
- 不为详情端点补 `available_actions`（后续独立 spec）
