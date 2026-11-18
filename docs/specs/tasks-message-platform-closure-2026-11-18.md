# 任务清单：消息平台 P0/P1/P2 收口（2026-11-18）

> 依据：`spec-message-platform-change-event-2026-11-14.md` §16
> 提交纪律：只 add 本任务文件；三个提交均带 `[pm-authorized]`；每次提交后 `git log --oneline -1` 验证。

## T1 — P0 MessageRecorder 接入 BO 结果边界

- [x] `meta/core/bo_framework.py`
  - [x] `execute()` 内定义 `_finish(result)`，覆盖事务分支、非事务分支、6 个异常分支的 `return`
  - [x] 新增 `_record_result_messages(...)`：`result.errors` → `MessageRecorder.record(...)`，
        `transaction_id=context.transaction_id`、`source='validation'`、fail-open
  - [x] 新增模块级 `_error_to_message(error)`：`required/conditional_required → VAL-0001`，
        其余 → `VAL-0002`，保留原始 text
- [x] 新增 `meta/tests/test_bo_message_recording.py`（映射 / 落库 / fail-open）
- [x] 验证：`python d:\filework\test.py --file meta/tests/test_bo_message_recording.py,meta/tests/test_message_occurrences.py` → 14 passed
- [x] 提交：`feat(message): P0 MessageRecorder 接入 BO 结果边界 [pm-authorized]` → ef3090dc

## T2 — P1 alert_service 桥接消息平台

- [x] `meta/core/alert_service.py`
  - [x] 新增 `_bridge_message(group, status)`：`publish_event(force=True, object_type='system_alert', object_id=0)`
        幂等键 `alert:{fingerprint}:{status}:{int(first_seen)}`
  - [x] `report()` 新分组（count==1）/恢复后再出现 → open；`resolve()` → resolved（重复 resolve 不再发布）
  - [x] 开关 `ALERT_MESSAGE_BRIDGE`（默认 1）；异常吞掉；飞书直发保留
- [x] 新增 `meta/tests/test_alert_service_bridge.py`（首次 / 重复 / resolve / 恢复 / 异常降级 / 开关）
- [x] 验证：`python d:\filework\test.py --file meta/tests/test_alert_service_bridge.py,meta/tests/test_alert_service.py` → 19 passed
- [x] 提交：`feat(alert): P1 告警桥接消息平台事件链 [pm-authorized]` → 2d64696b

## T3 — P2 测试发送 / 可用订阅 / 过期文档

- [x] `docs/specs/spec-message-platform-change-event-2026-11-14.md`
  - [x] §14.4 补边界声明：测试发送为连通性探针，不写 occurrence/delivery/inbox
  - [x] API 表 `/subscriptions/available` 行改为「由 `GET /api/v1/meta/objects` 替代」
- [x] `meta/tests/test_notification_subscription_test.py`：新增用例固定「测试发送后不写消息/投递数据」
- [x] `meta/docs/CHANGE_EVENT_RETENTION.md`：保留期改为 180 天 + 每日 03:00 归档；`retention_until` 已进 schema；勾选清单（2026-11-18）
- [x] 验证：`python d:\filework\test.py --file meta/tests/test_notification_api.py,meta/tests/test_notification_subscription_test.py` → 21 passed
- [x] 提交：`docs(message): P2 测试发送边界与保留期文档纠偏 [pm-authorized]`
