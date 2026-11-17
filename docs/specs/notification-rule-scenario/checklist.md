# Checklist：`notification` 规则场景验收

> 对应 `./spec.md` §9；设计真源 `docs/specs/spec-rule-model-2026-11-10.md` §13。

## 验收项

- [x] R-A13 非法 `event_name / channel / recipient.kind / dedupe / condition` 加载期报错，错误码稳定
- [x] R-A14 trace 出现 `stage=notify` 节点；未发送必有 `suppress_reason`；不落 doc_flow
- [x] R-A15 同一事件两次求值 `dedupe_key` 一致；`_handle_notify` 旧键不变
- [x] R-A16 规则与订阅重叠时规则优先，订阅侧记 `duplicate_suppressed`

## 验证结果（唯一入口 `python d:\filework\test.py --file`）

- [x] `meta/tests/test_notification_rule_scenarios.py` — 10 passed
- [x] `meta/tests/test_notification_rule_evaluator.py` — 12 passed
- [x] `meta/tests/test_notification_rule_wiring.py` — 9 passed
- [x] `meta/tests/test_rule_scenarios_registry.py` — 12 passed
- [x] `meta/tests/test_rule_action_matrix.py` — 27 passed
- [x] `meta/tests/test_rule_declaration_wiring.py` — 7 passed
- [x] `meta/tests/test_rule_center_view_contract.py` — 38 passed
- [x] `meta/tests/test_rule_center_api.py` — passed
- [x] `meta/tests/test_change_event_worker.py` — 19 passed
- [x] `meta/tests/test_rule_engine.py` — 11 passed
- [x] `meta/tests/test_rule_convergence_m1.py` — 11 passed
- [x] `meta/tests/test_rule_trace_inputs_snapshot.py` — 5 passed
- [x] `meta/tests/test_rule_trace_sourcing.py` — 7 passed

## 既有失败修复（与 notification 无关，已顺手修复）

- [x] `test_rule_trace_doc_flow_nodes.py` — 测试传入 `object()` 导致 `ensure_doc_flow_rule_table` 无 `execute`；`_trace()` 内 monkeypatch 为空操作。修复后 4 passed
- [x] `test_change_event_dispatcher_feishu.py::test_deliver_routes_webhook_channel_to_feishu_only_for_feishu_url` — `fake_feishu` 缺 `secret=None` 形参；补齐后 13 passed

## 通盘复查缺口（B 方案已收口，2026-11-17）

- [x] G1（P0）规则收件人投递闭环：`dispatch()` 命中规则后按「收件人×通道」合成投递目标，以 `recipient_key` 落 `notification_deliveries`，复用既有 in_app/webhook 投递链。`test_notification_rule_delivery.py` 3 passed
- [x] G2（P1）抑制指标：`notification_suppressed_total{reason}` 经 `observability.metrics_labeled_inc` 计数（规则命中但 fail-closed 时）
- [x] G3（P1）规则中心「通知」页签已落地：`rule_center_view.yaml` 新增 `notification` 页签（source_tags 归集，不新增载体），页签总数 10→11；`test_rule_center_api` 26 passed、`test_rule_center_view_contract` 38 passed
- [x] G4（P2）收件人事实源已核实：`record_owner`（`owner_id`，回退 `created_by`）/ `creator`（`created_by`）由 CRUD 事件整行 payload 稳定带出；`followers` 无 `follower_ids` 字段事实源，fail-closed 并在 spec §13.4 注明
- [x] G5（P2）dedupe 落地：唯一键改为 `UNIQUE(event_id, recipient_key, channel)`，重复派发命中既有投递行不再新增尝试

## B 方案落地内容（v283）

- [x] `meta/migrations/v283__notification_rule_delivery.py`：原地重建投递表（`subscription_id` 可空 + `recipient_key` / `rule_id` + 新唯一键），幂等，未建表时返回 None 不记录
- [x] `migration_runner.run_change_notification_migration()` 在建表脚本之后追加 v283
- [x] `notification_delivery.yaml` / `generated_schema.sql` 同步新字段
- [x] 回归：message_center_inbox 11、message_center_retry 12、change_event_worker 19、migration_runner 9、feishu 13、metadata_consistency 6、ui_meta_data_source 25、wiring 9、scenarios 10、evaluator 12 全通过
