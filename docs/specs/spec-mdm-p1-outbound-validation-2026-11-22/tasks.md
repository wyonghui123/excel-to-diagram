# Tasks：MDM-P1 ④ 出站统一校验（FR-5）

> 执行顺序固定；每步完成后立即勾选。提交前必须获得用户明确同意。

## T1 校验器骨架
- [x] 新建 `meta/core/outbound_validation.py`：`OutboundViolation` / `OutboundValidationResult` /
      `EXEMPT_EVENT_TYPES` / `validate_outbound(ds, event, *, rules=None, registry_get=None)`。
- [x] 规则加载复用 `meta.core.data_quality.load_rules()`，进程内按文件签名缓存。

## T2 单记录检查器
- [x] 实现 `required / unique / regex / range / enum_membership /
      referential_exists / xref_snapshot_mismatch` 的单记录求值；`not_null_rate` 跳过并注明。
- [x] schema 必填：`required and not computed and not default`，空值记 `source='schema'`。
- [x] 确认全程只读（无 insert/update/delete）。

## T3 事件词表
- [x] `meta/core/event_names.py` 新增 `MDM_OUTBOUND_VALIDATION_FAILED` 并登记 `ALL_EVENTS`。

## T4 dispatcher 接入
- [x] `STATUS_REASON_OUTBOUND_VALIDATION = 'outbound_validation_failed'`。
- [x] `dispatch()` 开头调用 `_outbound_gate`；失败返回全零 stats。
- [x] 新增 `_outbound_gate`（fail-open 基础设施异常 / fail-closed 校验结论）。
- [x] 新增 `_record_outbound_dispute`（去重 + payload `business_state=disputed` + violations）。
- [x] 失败时 `_mark(event_id, STATUS_FAILED, STATUS_REASON_OUTBOUND_VALIDATION)`。

## T5 测试
- [x] 新建 `meta/tests/test_outbound_validation.py`，覆盖 spec §4 的 9 条用例（实际 9 个测试函数）。

## T6 验证
- [x] `python d:\filework\test.py --file meta\tests\test_outbound_validation.py`（9 passed）
- [x] 回归：`test_data_quality.py`(20) / `test_change_event_worker.py`(19) /
      `test_change_event_dispatcher_feishu.py`(13) / `test_message_center_inbox.py`(11) /
      `test_message_center_retry.py`(18) / `test_integration_route_delivery.py`(3)
- [x] `test_delivery_watermark.py` 回归（12 passed）。

## T7 汇报与批准
- [x] 输出改动清单 + 测试结果。
- [ ] 询问用户是否提交；**未确认不 commit**，只 `git add` 本切片文件。

## T8 单一事实复审补齐（2026-11-22 追加）
- [x] 事件展示名：`EVENT_TYPE_LABELS` + zh/en i18n 新增 `mdm.outbound_validation_failed`。
- [x] `collab_identity_alias.yaml` 注明辅助表不生成菜单。
- [x] 新增 `meta/migrations/v352__seed_mdm_permissions.py`（6 条权限码，`INSERT OR IGNORE` 幂等）。
- [x] `bo_action_registrations.py` 合并审批权限码改为字面量（门禁 R1 声明位 D 可静态识别）。
- [x] 新增 `meta/tests/migrations/test_v352_seed_mdm_permissions.py`（3 passed）。
- [x] 回归：`test_outbound_validation.py`(10) / `test_migrations_contracts.py`(24) /
      `test_master_data_merge.py`(12) / `test_v351_collab_identity_alias.py`(1)。
- [x] 门禁复核：迁移后 `collab_identity_alias:*` 与 `master_data:merge_*` 不再出现在 `errors.not_seeded`。
