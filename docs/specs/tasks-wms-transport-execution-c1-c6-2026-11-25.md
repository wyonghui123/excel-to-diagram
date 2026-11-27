# 运输执行 C1–C6 任务清单

> 规格：`docs/specs/spec-wms-transport-execution-c1-c6-2026-11-25.md`（决定版）
> 测试入口：`python d:\filework\test.py --file <相对路径>`（禁 pytest）

## 交付任务

- [x] T1 新建 `meta/schemas/transport_appointment.yaml`（含 audit_aspect / skip_generic_api / 3 索引）
- [x] T2 新建 `meta/migrations/v375__transport_appointment_enums.py`（appointment_status 5 值）
- [x] T3 生成快照：`sync_schema --generate` + `--check --against snapshot` 0 漂移（未对 dev 库全量 execute，快照为测试真源）
- [x] T4 新建 `meta/services/transport_appointment_service.py`
- [x] T5 新建 `meta/services/transport_execution_service.py`
- [x] T6 新建 `meta/tests/shared/transport_execution_fixtures.py`
- [x] T7 新建 `meta/tests/service/test_transport_execution.py`（11 用例全绿）
- [x] T8 跑新增测试（11）+ 5 个回归（18/14/16/15/11）+ `schema_lint` 全绿
- [x] T9 更新任务册 §5 C1–C6 勾选与证据
- [x] T10 `[pm-authorized]` 提交（80bfb003）

## 验收门禁

| 项 | 通过条件 |
|---|---|
| Schema | `sync_schema --check --against snapshot` 0 漂移 |
| 迁移 | v375 `--verify` PASS；可回滚 |
| 测试 | 新增 11 用例全绿；回归全绿 |
| Lint | `schema_lint` 0 违规 |
| 约束 | 0 手改生成物；0 裸 DML 在测试正文；交接 0 任务 / 0 库存事务 |
