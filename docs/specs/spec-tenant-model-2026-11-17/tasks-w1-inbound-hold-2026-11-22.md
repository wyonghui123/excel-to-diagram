# W1 任务清单：S8-P0 入站暂存

> 上游：[spec-w1-inbound-hold-2026-11-22.md](./spec-w1-inbound-hold-2026-11-22.md)
> 完成口径：每个任务都必须跑对应验证命令并留证据（输出摘要/行数），不得以「代码已写」代替验证。

| ID | 任务 | 改动文件 | 验证 | 状态 |
|---|---|---|---|---|
| [x] T1-0 | 基线回归 | — | `test.py --file meta/tests/test_collab_*.py`（86 passed） | 完成 |
| [x] T1-1 | 新增表 YAML + 重生成快照 | `meta/schemas/collab_inbound_hold.yaml`、`meta/schemas/generated_schema.sql` | `--check --against snapshot`：表/列/类型/CHECK 合计 0 差异，EXIT=0 | 完成 |
| [x] T1-2 | 策略闭集加 `hold` | `meta/core/collab_policy.py` | `test_collab_policy.py` 全绿 | 完成 |
| [x] T1-3 | 新增暂存领域模块 | `meta/core/collab_hold.py` | create/list/replay/discard/expire 用例全绿 | 完成 |
| [x] T1-4 | 接收端 hold 分支 | `meta/core/collab_receiver.py`、`meta/core/collaboration_port.py` | AC-31 用例全绿 | 完成 |
| [x] T1-5 | 过期异常事件（复用去重） | `meta/core/collab_receiver.py`（抽 `exception_exists`）、`meta/core/collab_hold.py` | AC-34 用例：扫描两次仍 1 条 | 完成 |
| [x] T1-6 | API 三端点 | `meta/api/integration_module_api.py` | `api/test_collab_holds_api.py` 6 passed | 完成 |
| [x] T1-7 | 每日过期作业 | `meta/handlers/collab_handlers.py`、`meta/core/maintenance_scheduler.py`、`meta/server.py` | `test_maintenance_scheduler.py` 全绿 | 完成 |
| [x] T1-8 | 迁移 v345 | `meta/migrations/v345__inbound_hold.py` | 连跑两次幂等 + `verify()` OK | 完成 |
| [x] T1-9 | 回写状态 | roadmap §12 进度、本表 | 文档自查 | 完成 |
| [x] T1-10 | UI 运行面 + 列表鉴权 | `meta/schemas/collab_inbound_hold.yaml`（`ui_view_config`）、`meta/scripts/init_menu_permissions.py`、`src/router/modules/system.js`、`meta/api/integration_module_api.py` | `api/test_ui_meta_data_source.py` + `api/test_collab_holds_api.py` + `test_integration_metadata_consistency.py`（40 passed） | 完成 |

## 执行顺序

T1-1 → T1-2 → T1-3 → T1-4 → T1-5 → T1-8 → T1-6 → T1-7 → T1-10 → T1-9

## 收尾验证（一次性）

```
python -m meta.tools.sync_schema --generate
python -m meta.tools.sync_schema --check --against snapshot
python d:\filework\test.py --file meta/tests/test_collab_hold.py,meta/tests/test_collab_policy.py,meta/tests/test_collab_receiver.py,meta/tests/test_maintenance_scheduler.py --force
python d:\filework\test.py --file meta/tests/api/test_ui_meta_data_source.py,meta/tests/api/test_collab_holds_api.py,meta/tests/test_integration_metadata_consistency.py --force
```

## 提交

不自动提交。工作树当前含其他任务未提交改动，提交需 PM 授权并按显式路径加入。
