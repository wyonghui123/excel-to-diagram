# Tasks：`notification` 规则场景（M8-1 ~ M8-4）

> 依赖 spec：`./spec.md`；设计真源：`docs/specs/spec-rule-model-2026-11-10.md` §13
> 执行纪律：文件写入只用 Write/Edit；验证只走 `python d:\filework\test.py --file <path>`；PowerShell 禁 `&&`。

---

## T1（M8-1）注册表 3 处

- [x] `meta/core/rule_scenarios.py`
  - `SCENARIOS` 追加 `notification` 的 `ScenarioSpec`（source=`notification`, handler=`notification`, stage=`notify`, `global_projection=False`）
  - `SOURCE_ORDER` 末尾追加 `'notification'`
  - `SOURCE_CARRIERS['notification'] = 'bo_yaml'`

**完成判据**：`rule_scenarios.validate_registry()` 导入期不抛错；`get_scenario('notification')` 非空。

---

## T2（M8-1）模型与 YAML 解析

- [x] `meta/core/models.py`
  - `MetaRule` 增加 `source_tags: List[str]`
  - `MetaTrigger` 增加 `event_name / channels / recipients / notification_template / dedupe / augment_subscribers`
- [x] `meta/core/yaml_loader.py`
  - `parse_rule()` 注入 `rule.source_tags`
  - `parse_trigger_rule()` 映射 `event_name / channels / recipients / template / dedupe / augment_subscribers`

**完成判据**：`parse_rule({... 'type': 'trigger', 'source_tags': ['notification'], ...})` 字段值正确。

---

## T3（M8-1）加载期校验

- [x] `meta/core/rule_declaration_validator.py`
  - 新增 `validate_notification_rules(objects=None)`
  - 5 个错误码：`RULE_NOTIFICATION_EVENT_UNKNOWN / _CHANNEL_INVALID / _RECIPIENT_KIND_INVALID / _DEDUPE_INVALID / _CONDITION_INVALID`
  - 纳入 `validate_all()`，docstring「九域」→「十域」

**完成判据**：非法值逐项产生对应 `DeclarationError.code`；合法规则零错误。

---

## T4（M8-2）求值器

- [x] 新增 `meta/core/notification_rule_evaluator.py`
  - `NotificationDecision`（含 `to_dict`）
  - `evaluate(event, object_type=None, data_source=None, ...)`：规则筛选 / 治理排序 / 谓词求值 / explain
  - `resolve_recipients()`：5 类 kind + actor 目录校验，空结果 fail-closed
  - `resolve_channels()`、`build_dedupe_key()`、`routing` 输出

**完成判据**：命中规则输出完整 `channels/recipients/template/dedupe_keys`；未命中 `suppress_reason='no_rule_matched'`；收件人为空 `recipient_unresolved` 且 `send=False`。

---

## T5（M8-2）trace 接线

- [x] `meta/core/rule_trace_service.py`
  - `_run_scenario()` 增加 `elif handler == 'notification': return self._notification(...)`
  - 新增 `_notification()`：`stage='notify'`，`detail.routing / suppress_reason / rules`

**完成判据**：通知节点 `stage='notify'`；无事件名时 `decision='skipped'` 且 `skip_reason='event_name_missing'`；不出现 doc_flow 字段。

---

## T6（M8-3）payload 扩展

- [x] `meta/core/rule_dispatcher.py` `_handle_notify()`
  - 旧键 `rule_key/object_type/record_id/message` 原样保留
  - 有值才追加 `event_id/channels/recipients/template/dedupe_key/suppress_reason`

**完成判据**：无新 ctx 时 payload 与现状逐键一致；有新 ctx 时新增键正确。

---

## T7（M8-3 / M8-4）服务与 dispatcher 优先级

- [x] 新增 `meta/services/notification_rule_service.py`
  - `NotificationPlan` + `NotificationRuleService.evaluate / plan / notify_payload`
  - 三层优先级：规则接管（默认）/ `augment_subscribers` 叠加 / 无订阅 `no_subscriber`
  - 重叠 `(channel, user_id)` → `duplicate_suppressed`
- [x] `meta/services/change_event_dispatcher.py`
  - `dispatch()` 中 `_match` 之后接 `NotificationRuleService.plan`，异常降级为原位行为

**完成判据**：无 notification 规则时订阅列表与现状一致；规则命中且默认不叠加时订阅为空；`augment_subscribers=true` 时仅移除重叠项。

---

## T8 测试（3 个文件）

- [x] `meta/tests/test_notification_rule_scenarios.py`
  - 注册表（scenario/source/carrier/trace handler/stage）
  - YAML 解析字段
  - 5 个错误码各 1 例 + 合法 1 例
- [x] `meta/tests/test_notification_rule_evaluator.py`
  - 命中 + explain + routing
  - `no_rule_matched` / `recipient_unresolved` / `rule_disabled`
  - 多渠道 `dedupe_keys`
- [x] `meta/tests/test_notification_rule_wiring.py`
  - 去重键确定性（两次求值一致）
  - `_handle_notify` 旧键不变 + 新键追加
  - 规则优先 / `augment_subscribers` / `duplicate_suppressed`
  - dispatcher 无规则时行为不变

**完成判据**：3 个文件全绿；不新增 `pytest.mark` 例外。

---

## T9 回归验证

```powershell
python d:\filework\test.py --file meta/tests/test_notification_rule_scenarios.py
python d:\filework\test.py --file meta/tests/test_notification_rule_evaluator.py
python d:\filework\test.py --file meta/tests/test_notification_rule_wiring.py
python d:\filework\test.py --file meta/tests/test_rule_scenarios_registry.py
python d:\filework\test.py --file meta/tests/test_rule_action_matrix.py
python d:\filework\test.py --file meta/tests/test_rule_declaration_wiring.py
```

**完成判据**：6 条命令全部通过；失败按 `--failed` 串行复跑确认，不直接 `--all`。

---

## 执行顺序

T1 → T2 → T3 → T8（前半，可先行）→ T4 → T5 → T6 → T7 → T8（后半）→ T9

## 审批门槛

- 本清单需用户批准后开始写代码。
- 若 `role` 表结构与预期不符，按 spec §5.4 的 fail-closed 处理，不扩表、不猜字段。
