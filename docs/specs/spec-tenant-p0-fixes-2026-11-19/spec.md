# 租户化 P0 缺口修复 Spec（2026-11-19）

> 范围：仅修复 **P0（安全 / 数据错误）** 五类读写路径的租户隔离缺口。
> 依据：`docs/specs/spec-tenant-model-2026-11-17/spec.md` §6.1/§6.4/§6.5；
> 运行时工具：`meta/core/tenant_context.py`、`meta/core/tenant_sql_guard.py`。
> 不在本轮：431 处 raw SQL 全面收口、外部租户映射、shadow/enforce 灰度、附件 P1/P2 后端。

---

## 1. 统一契约（所有条目共用）

| 约定 | 取值 |
|---|---|
| 租户来源 | `meta.core.tenant_context.current_tenant_id()`（无上下文默认 1） |
| 显式覆盖 | 函数参数 `tenant_id=None`；`None` 时才调用 `current_tenant_id()` |
| 列探针 | `meta.core.tenant_sql_guard.has_tenant_column(ds, table)`（带库路径缓存） |
| 谓词拼装 | `tenant_condition(table, ds, tenant_id, column_prefix)` → `(cond, params)` |
| 降级开关 | `TENANT_ENFORCE_ENABLED=0` 时 `tenant_condition` 返回空 ⇒ 行为与今天一致 |
| 兼容旧库/最小测试库 | 表无 `tenant_id` 列 ⇒ 谓词为空、写入不带列（探针兜底） |
| 写路径 | 插入前探针；有列则显式写 `tenant_id`，无列则保持原 INSERT 列清单 |
| 失败语义 | 跨租户读取一律表现为「不存在」：查询无行 → 既有 404/None 分支，不新增错误码 |

不引入新开关、不新增迁移（v286 已给所有 TENANT_SCOPED 表加列并改为复合唯一键）。

---

## 2. A. 迁移 profile 读取（数据错误）

文件：[profile.py](file:///d:/filework/excel-to-diagram/meta/core/migration/profile.py#L171-L190)

- `_load_profile_row(data_source, object_type, profile_name, version, tenant_id=None)`
  - `tid = tenant_id if tenant_id is not None else current_tenant_id()`（函数内 import，避免 Flask 依赖）；
  - WHERE 首项改为 `tenant_id = ?`，params 首项 `int(tid)`；
  - 其余逻辑（ORDER BY version DESC LIMIT 1、缺表回退派生）不变。
- `load_profile(..., tenant_id: Optional[int] = None)` 透传到 `_load_profile_row`。
- 与已租户化的 `upsert_profile/list_profiles/get_profile_record/delete_profile` 口径一致。

验收：tenant 2 写入同 `(object_type, profile_name, version)` 后，tenant 1 `load_profile` 仍读到 tenant 1 行（或无行→派生），不触发他租户 `TARGET_DRIFT`。

---

## 3. B. 附件域（安全：跨租户下载 / 挂接）

### 3.1 字节存储（storage key 加租户段）

文件：[attachment_storage.py](file:///d:/filework/excel-to-diagram/meta/services/attachment_storage.py)

- `KEY_RE` 扩为 `^(?:tenants/\d+/)?attachments/\d{4}/\d{2}/[0-9a-f]{2}/[0-9a-f]{64}$`（兼容存量 key）。
- `FsStorage._key(digest, tenant_id)` → `tenants/<tid>/attachments/yyyy/mm/xx/<sha>`；`tenant_id=None` 时取 `current_tenant_id()`。
- `StorageBackend.save(..., tenant_id=None)`；`FsStorage.save` 透传到 `_key`。`DbStorage/S3Storage` 签名同步（仍抛 NotImplemented）。
- `collect_orphans` 扫描范围：`root/attachments`（存量）+ `root/tenants/*/attachments`（新布局），key 仍取 `relative_to(root).as_posix()`。

### 3.2 服务层读写

文件：[attachment_service.py](file:///d:/filework/excel-to-diagram/meta/services/attachment_service.py)

新增内部 helper（模块级，非公共 API）：

```
def _tid(tenant_id=None): return int(tenant_id) if tenant_id is not None else current_tenant_id()
def _tcond(table, tenant_id=None, prefix=''): return tenant_condition(table, _ds(), tenant_id, prefix)
```

按表 + 谓词改造：

| 函数 | 改动 |
|---|---|
| `_get_attachment` / `_get_link` | WHERE 追加 `tenant_condition('attachments'/'attachment_links')` |
| `_active_link_count` / `_next_seq` | JOIN 上追加 `l.tenant_id = ?`（`_tcond(LINK_TABLE, prefix='l.')`） |
| `_dedupe_check` | 两条查重 SQL 追加 `l.tenant_id` 谓词 |
| `_assert_target_exists` | 目标表追加 `tenant_condition(table)`（非租户表自动为空） |
| `list_by_target` | `l.` 谓词 |
| `unlink` / `delete_attachment` | 依赖已租户化的 `_get_link/_get_attachment` + 引用计数加 `l.` 谓词 |
| `open_content` | 两条链接查询（按目标 / 全量）加 `l.` 谓词 |
| `_insert_attachment` | `has_tenant_column(ds,'attachments')` 为真时 INSERT 列表加 `tenant_id` |
| `_insert_link` | 同上（`attachment_links`） |
| `upload_and_link` | 取一次 `tid`；`storage.save(..., tenant_id=tid)`；payload 带 `tenant_id: tid` |

`_cleanup_blob` 保持全局 `storage_key` 计数（key 已含租户段，不会误删他租户）。

验收：
1. tenant 2 上传 → key 落在 `tenants/2/...`，DB `tenant_id=2`；
2. tenant 1 用该 attachment_id 调 `open_content` / `delete_attachment` / `list_by_target` → 404 / 空列表，不泄露字节；
3. 存量 `attachments/...` key 的附件仍可下载（KEY_RE 兼容）。

---

## 4. C. 单号序列（数据错误：串号）

文件：[document_number_service.py](file:///d:/filework/excel-to-diagram/meta/services/document_number_service.py)

1. `_resolve_sequence_id` 的 fallback 分支（第 179-181 行）：
   `SELECT id FROM number_sequences WHERE code = ? AND tenant_id = ? ORDER BY id LIMIT 1`
   → 无租户行时再回落 `SELECT id FROM number_sequences WHERE code = ? AND tenant_id = 1 LIMIT 1`（存量模板，只读复用）。
2. `_SEQUENCE_SQL` 保持按 id 取（id 已由租户解析得到），追加 `tenant_id` 到 SELECT 便于断言。
3. 分配状态键隔离（[number_sequence_engine.py](file:///d:/filework/excel-to-diagram/meta/core/number_sequence_engine.py#L234-L236)）：
   `sequence_key` 前缀 `t<tid>:` **仅当 tid != 1**；tenant 1 保留旧键，避免存量单号回绕碰撞。
4. `_assert_unique`（第 313 行）：`tenant_condition(table)` 追加到唯一性校验（目标单表为租户表时）。

验收：tenant 1/2 各自 `allocate_for` 同一 `code` → 各自序号从 1 起、互不影响；tenant 2 外部单号恰好等于 tenant 1 已用单号时不被判重。

---

## 5. D. 控制参数（数据错误：串配置）

文件：[control_parameter_service.py](file:///d:/filework/excel-to-diagram/meta/services/control_parameter_service.py)

1. SQL 改为按租户 + 兜底：
   - `DEF_SQL = "... WHERE status='active' AND tenant_id IN (?, ?)"`，参数 `(tid, 1)`；
   - `VALUE_SQL` / `DRAFT_VALUE_SQL` 同理（各 + `AND tenant_id IN (?, ?)`）。
   - 若表无 `tenant_id` 列（旧库/桩）→ 保持旧 SQL 单参数执行（`has_tenant_column` 探针）。
2. 装载期优先本租户：`_ensure_loaded` 对 def 以 `code` 去重时，`tid` 行覆盖 `tenant_id=1` 行（新加载顺序：先 1 后 tid，或按 `tenant_id` 排序后逐个 setdefault）。
3. 缓存键：`self._cache_tenant` 记录上一次装载的 `tid`；`resolve*`/`explain`/`candidates` 入口检测 `tid` 变化 → 自动 `invalidate()` 重装（后台线程用 `tenant_scope()` 切租户也生效）。
4. `invalidate()` 同时清 `_cache_tenant`。

验收：tenant 2 的 def/value 覆盖 tenant 1；tenant 2 无定义时读 tenant 1 模板值；同一 resolver 实例在两个 `tenant_scope` 下解析互不污染。

---

## 6. E. 打印模板作用域（安全：跨租户模板可见）

文件：[print_template_service.py](file:///d:/filework/excel-to-diagram/meta/services/print_template_service.py#L319-L346)、[print_service.py](file:///d:/filework/excel-to-diagram/meta/services/print_service.py#L202-L236)

1. `create_draft(..., scope_type='tenant', scope_id=None)` → `scope_id = str(current_tenant_id())`；显式传入则尊重。
2. `resolve_template(..., scope_type=None, scope_id=None)`：`scope_type == 'tenant'` 且 `scope_id` 为空时补 `str(current_tenant_id())`。
3. `print_repository` 读路径（`get_template` / `get_template_by_code` / `list_templates`）追加 `tenant_condition('print_templates', ds)`；`insert_template` 在有列时写 `tenant_id`。写入方调用点无需改签名（仓库层内部取 `current_tenant_id()`）。

验收：tenant 2 建 tenant 作用域模板，tenant 1 `list_templates/get_template` 不可见，`resolve_template` 不回退到他租户模板。

---

## 7. 验证与交付

- 单测命令（唯一入口）：`python d:\filework\test.py --file <abs1>,<abs2>,...`
- 新增/补充用例文件：
  - `meta/tests/test_migration_profile_tenant.py`（A）
  - `meta/tests/test_attachment_tenant_scope.py`（B，含 storage key + 跨租户 404）
  - `meta/tests/test_document_number_tenant.py`（C）
  - `meta/tests/test_control_parameter_tenant.py`（D）
  - `meta/tests/test_print_template_tenant.py`（E）
- 回归：`test_migration_profile_derive.py`、`test_migration_profile_cli.py`、`test_attachment_*`、`test_document_number_service.py`、`test_control_parameter*`、`test_print_*`。
- 提交：按 A / B / C+D+E 三笔，`[pm-authorized]` 前缀，主工作树，不含 `uploads/`。
- 回滚：全部为「多一个 WHERE 谓词 / 多一列写入」，`TENANT_ENFORCE_ENABLED=0` 可一键回到旧行为；无 schema 变更、无数据迁移。

## 8. 明确不做（本轮）

- 431 处 raw SQL 全量收口、跨租户映射表、shadow → enforce 灰度编排；
- 附件 P1（DB 后端）/ P2（对象存储）多租户实现；
- 迁移 profile 的 `import` 执行链改造（已通过 `load_profile` 收口）。
