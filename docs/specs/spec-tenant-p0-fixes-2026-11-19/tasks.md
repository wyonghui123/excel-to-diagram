# 租户化 P0 修复 Tasks（2026-11-19）

> 执行顺序 = A → B → C → D → E → 回归 → 提交。每项完成即跑对应测试。

## A. 迁移 profile 读取
- [x] `meta/core/migration/profile.py`：`_load_profile_row` 增加 `tenant_id` 参数 + WHERE 首项 `tenant_id = ?`（默认 `current_tenant_id()`）
- [x] `load_profile` 增加 `tenant_id: Optional[int] = None` 透传
- [x] 新增 `meta/tests/test_migration_profile_tenant.py`：两租户同键隔离读取
- [x] 回归 `test_migration_profile_derive.py` / `test_migration_profile_cli.py`

## B. 附件域
- [x] `attachment_storage.py`：`KEY_RE` 兼容租户前缀；`_key/_path_for/save` 带 `tenant_id`
- [x] `attachment_storage.py`：`collect_orphans` 扫描 `attachments/` + `tenants/*/attachments/`
- [x] `attachment_service.py`：`_tid/_tcond` helper；`_get_attachment`/`_get_link`/`_active_link_count`/`_next_seq`/`_dedupe_check`/`_assert_target_exists`/`list_by_target`/`open_content`/`unlink`/`delete_attachment` 加谓词
- [x] `attachment_service.py`：`_insert_attachment`/`_insert_link` 按列探针写 `tenant_id`；`upload_and_link` 把 `tenant_id` 传给 `storage.save`
- [x] 新增 `meta/tests/test_attachment_tenant_scope.py`：key 前缀、跨租户 404、存量 key 兼容
- [x] 回归 `test_attachment_*`

## C. 单号序列
- [x] `document_number_service.py`：`_resolve_sequence_id` fallback 按 `tenant_id` 取，缺失回落 tenant 1 模板
- [x] `_assert_unique` 加 `tenant_condition`
- [x] `number_sequence_engine.py`：`sequence_key` 在 `tid != 1` 时加 `t<tid>:` 前缀
- [x] 新增 `meta/tests/test_document_number_tenant.py`
- [x] 回归 `test_document_number_service.py`

## D. 控制参数
- [x] `control_parameter_service.py`：三条 SQL 按租户（`IN (?, ?)`）+ 无列兜底
- [x] 装载优先级：本租户覆盖 tenant 1；缓存按租户重置
- [x] 新增 `meta/tests/test_control_parameter_tenant.py`
- [x] 回归 `test_control_parameter*`

## E. 打印模板
- [x] `print_template_service.create_draft`：`scope_type='tenant'` 且无 `scope_id` → `current_tenant_id()`
- [x] `print_service.resolve_template`：同上补 `scope_id`
- [x] `print_repository`：`get_template/get_template_by_code/list_templates` 加 `tenant_condition('print_templates')`；`insert_template` 写 `tenant_id`
- [x] 新增 `meta/tests/test_print_template_tenant.py`
- [x] 回归 `test_print_*`

## 收尾
- [x] 合并回归：`python d:\filework\test.py --file <本轮全部相关文件>`（145 passed）
- [x] 提交 A：`d5a070db [pm-authorized] fix(migration): profile 读取按租户隔离`
- [x] 提交 B：`028a4f00 [pm-authorized] fix(attachment): 附件字节与元数据按租户隔离`
- [x] 提交 C+D+E：`0d330fdd [pm-authorized] fix(tenant): 单号/控制参数/打印模板读取租户收口`
- [x] `git log --oneline -1` + `git status --short` 验证（仅余他人未提交的 delivery spec）
