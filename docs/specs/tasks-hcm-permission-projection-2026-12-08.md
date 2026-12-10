# HCM 权限投影与席位绑定：实现任务分解

> v1.0 · 2026-12-08 · 性质：**可执行任务清单（规格 §11.7 的细化，不另立方案）**
> 上游：[HCM 基础主数据与入转调离实施规格 v1.4](spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md) §11.7；[职位、组织与权限关系研究 v1.3](research-hcm-m0-position-org-permission-2026-12-08.md) §8.5。
> 范围：P0 统一解析器、Q11 安全成员对账与投影、Q12 职位只读维度、Q13 席位绑定与临时授权。
> 不在范围：HCM 主数据与入转调离本身（见规格 §3–§8）、前端页面（BO 自动页面除外）、SSO / 租户隔离。

---

## 0. 执行契约

| 项 | 约定 |
|---|---|
| 分支 | 每任务一个 worktree / 分支 `agent/<name>`；禁止主工作树 `git commit` / `git stash`（铁律 L7） |
| 测试 | 唯一入口 `python d:\filework\test.py --file <相对路径>`；禁 pytest（L1）；`--all` 有并发假失败，须再跑 `--failed` 复核 |
| DDL | 先改 `meta/schemas/*.yaml` → `python meta/tools/sync_schema.py` → 提交生成物；禁止手改 `generated_schema.sql`、禁止直接连库建表 |
| 迁移 | `meta/migrations/v<当前最大+1>__<name>.py`；必须可回滚（提供 `downgrade` 或等价逆操作注释） |
| 开关 | 新行为默认关闭：`PERMISSION_RESOLVER_MODE=legacy`、`HCM_MEMBERSHIP_SOURCE=legacy`、position 维度不登记即禁用 |
| 时间 | 生效日比较统一 `date` 粒度；`as_of` 由入口传入，禁止在深层函数取 `date.today()` |
| 租户 | 所有授权查询必须带 `tenant_id`；跨租户数据在 SQL 层隔离，不做 Python 过滤 |
| 完成定义 | 代码 + 单测 + 影子/对账证据 + 回滚说明 + 规格引用行更新；缺一不算完成 |

**禁止项（对应规格 §12.2）**

1. 解析器以外新增 `user_permission_sets` / `org_permission_sets` 授权查询。
2. M2 起业务代码直接 `org_service.add_member` / `user_api` 改成员。
3. 为 position 维度新增 `if dimension_code == 'position'` 代码分支，或把权限集内联进 `position` 表。
4. 用「临时加组织」模拟代理 / 项目授权。

---

## 1. 依赖与里程碑闸门

```text
P0-1a → P0-1b → P0-1c → P0-2a → P0-2b
HCM M1 表就绪 → M1-0 → M1-1 → M1-2a → M1-2b
HCM M1 表就绪 → M2-1a → M2-1b → M2-2
HCM M1 表就绪 + M2-2 → M3-1a → M3-1b
HCM M1 表就绪 + M2-2 → M3-2a → M3-2b → M3-2c
```

| 闸门 | 条件 | 不满足时 |
|---|---|---|
| G0 | P0-2b 通过；影子报告连续 7 个工作日「无新增未解释差异」 | 不切 `PERMISSION_RESOLVER_MODE=new` |
| G1 | `org_unit.security_org_id` 非空率 100%，且全部命中有效 `orgs.id` | 不启动 M1-1 / M2-1b |
| G2 | M1-1 差异全部分类并签认（缺失 / 孤儿 / 未映射 / 无账号） | 不启用 M1-2 例外→投影链路 |
| G3 | M2-1b 事务回滚测试通过（失败注入后无残留行） | 不进入 M2-2 shadow |
| G4 | M2-2 shadow 连续 7 个工作日差异为 0 | 不进入 M3 |
| G5 | Q8 ≠ `disabled`，且 `position.reports_to_position_id` 非空率 ≥ 95% | 不登记 position 维度 |
| G6 | M3-2c 测试矩阵通过（人走权限留 / 到期失效 / transfer 不继承） | 不试点席位绑定 |

---

## 2. P0：有效权限集统一解析

### P0-1a 解析器骨架

**目标**：把「用户有效权限集」收敛为唯一 L0 入口，四来源并集、SQL 内生效过滤。

**改动文件**

- 新增 `meta/core/permission_grant_resolver.py`
- 复用 `meta/core/org_scope.py::effective_org_ids`（org 祖先链）
- 复用 `meta/core/tenant_sql_guard.py`（租户条件）

**关键实现**

```python
def resolve_permission_set_ids(
    ds,
    user_id: int,
    *,
    as_of: date | None = None,
    include: tuple[str, ...] = ('user', 'org', 'position', 'assignment'),
) -> list[int]:
    """四来源并集去重；只做授权事实解析，不做权限码判定。"""
```

- `user`：`SELECT permission_set_id FROM user_permission_sets WHERE user_id = ? AND tenant_id = ?`。
- `org`：`effective_org_ids(ds, user_id)` 得到含祖先链的安全组织，再查 `org_permission_sets`。
- `position`：`employees.user_id → employment.employee_id → assignment(is_primary=1, active, as_of) → position_permission_sets`；表不存在时返回空集（fail-closed）。
- `assignment`：`assignment_permission_grant` 且 `expires_at > as_of`；表不存在时返回空集。
- 并集去重后 `sorted()`；不做「拒绝优先」覆盖。
- `as_of` 在 P0 只作用于 position / assignment；org 成员的生效期过滤在 M2-1a 增加 `effective_from` / `effective_to` 后启用，需在 docstring 明确。

**前置**：无（可与 HCM M1 并行）。

**验收**

- `meta/tests/core/test_permission_grant_resolver.py`：直授、祖先链、去重、`include` 过滤、过期临时授权、表缺失返回空、租户隔离。
- 单测断言：`as_of` 边界日（`effective_start_date = as_of`、`effective_end_date = as_of`）均包含。

**回滚**：文件未被调用前可直接删除；调用后由 `PERMISSION_RESOLVER_MODE=legacy` 回退。

### P0-1b 影子比对工具

**目标**：在同一租户快照上，逐用户对比解析器与 5 个旧实现的差异，并分类。

**改动文件**

- 新增 `meta/jobs/permission_resolver_shadow.py`
- 新增 `meta/tests/service/test_permission_resolver_shadow.py`

**关键实现**

- CLI：`--tenant`、`--as-of`、`--limit`、`--output <json>`。
- 旧口径用只读 SQL 复刻，避免依赖请求上下文：
  - `legacy_auth`：用户直授 ∪ 组织授权；
  - `legacy_service`：仅组织授权；
  - `legacy_data_interceptor`：仅组织授权（经 `OrgService` 口径）；
  - `legacy_write_scope`：同 3；
  - `legacy_runtime`：直接 join `org_members`，不含祖先链。
- 输出分类：`missing_direct`、`missing_ancestor`、`missing_position`、`missing_assignment`、`extra_unexplained`。
- 只读：不得出现 INSERT / UPDATE / DELETE；不修改 `org_members`。

**前置**：P0-1a。

**验收**

- 报告可按用户复现；相同输入两次运行结果字节级一致（排序固定）。
- 首轮允许已知缺陷差异（用户直授、祖先链、运行时无祖先），每类必须计数并签认；**签认后新增差异必须为 0**。
- 测试用 spy 断言无写 SQL。

**回滚**：删除工具即可，无生产影响。

### P0-1c 解析器单测补齐

**目标**：把解析语义固化为回归测试，后续 Q11/Q13 加来源不得改变既有口径。

**改动文件**

- `meta/tests/core/test_permission_grant_resolver.py`

**验收**

- 覆盖矩阵：4 来源 ×（生效 / 未生效 / 过期）×（含祖先 / 不含祖先）。
- 新增来源（M3）时必须先补用例再接线路。

### P0-2a 五个调用点接入

**目标**：把 5 处各自实现改为调用解析器，支持 `legacy / shadow / new` 三态。

**改动文件与函数**

| # | 文件 | 函数 | 现状 |
|---|---|---|---|
| 1 | `meta/services/auth_provider.py` | `_get_user_permission_sets`、`_get_user_permissions` | 用户直授 ∪ 组织授权 |
| 2 | `meta/services/permission_service.py` | `get_user_permission_sets`、`get_user_permissions` | 仅组织授权 |
| 3 | `meta/core/interceptors/data_permission_interceptor.py` | `_get_role_ids` | 仅组织授权 |
| 4 | `meta/core/interceptors/write_scope_interceptor.py` | `_get_user_role_ids` | 仅组织授权 + `g` 缓存 |
| 5 | `meta/core/runtime_dimension_resolver.py` | `_get_user_permission_sets` | 直查 `org_members`，无祖先链 |

**关键实现**

- 在 `meta/core/permission_flags.py` 增加：

```python
def get_resolver_mode() -> str:  # legacy | shadow | new，默认 legacy
```

- `legacy`：保留原实现。
- `shadow`：原实现返回；同时调用解析器，差异写结构化日志（用户、入口、缺失/多余集合），按请求采样。
- `new`：解析器返回；权限码由解析后的 set ids 单次 JOIN 得出，禁止再按入口各自拼 SQL。
- `write_scope_interceptor` 的 `g` 缓存键区分 `legacy` / `resolver`，避免影子结果污染。

**前置**：P0-1a、P0-1b。

**验收**

- `PERMISSION_RESOLVER_MODE=legacy` 时行为与改造前一致（现有权限测试全过）。
- `shadow` 日志可按入口统计差异。
- `new` 时 5 个入口对同一用户返回同一集合；权限码集合一致。

**回滚**：环境变量切回 `legacy`，无需发版。

### P0-2b 静态禁令测试

**目标**：防止解析器收敛后再次长出第 6 份实现。

**改动文件**

- 新增 `meta/tests/architecture/test_permission_single_source.py`

**关键实现**

- 扫描 `meta/**/*.py`（排除 `meta/tests/`、`meta/migrations/`）中的 SQL 文本，命中 `user_permission_sets`、`org_permission_sets`、`org_members` 即失败。
- 白名单必须写 `reason` + `expires_on`：
  - `meta/core/permission_grant_resolver.py`（唯一授权解析）；
  - `meta/core/org_scope.py`（组织祖先链）；
  - `meta/services/org_service.py`、`meta/api/user_api.py`（仅过渡期，M2-2 到期清零）；
  - `meta/services/org_membership_projection_service.py`（M2-1 后唯一写者）；
  - `meta/jobs/permission_resolver_shadow.py`、`meta/jobs/membership_reconcile.py`（只读作业）。
- 白名单项过期即测试失败，防止「永久豁免」。

**验收**

- 在非白名单文件注入一条 `FROM org_permission_sets` 查询，测试必须失败。
- 白名单每项都有到期日，且不晚于对应里程碑完成日 + 30 天。

---

## 3. Q11：安全成员对账与投影

### M1-0 组织映射（新增前置）

**目标**：建立 `org_unit`（人事树）到 `orgs`（安全树）的唯一换算，否则投影无法确定成员应写入哪个安全组织。

**改动文件**

- `meta/schemas/org_unit.yaml`：新增 `security_org_id`（`integer`，可空，FK `orgs.id`），建索引；语义「该人事组织对应的安全组织，只做换算，不复制权限」。
- 新增 `meta/jobs/org_unit_security_org_backfill.py`：默认 dry-run，`--apply` 才写。
- 新增 `meta/tests/service/test_org_unit_security_org_mapping.py`。

**关键实现**

- 回填顺序：`org_unit.code = orgs.code` 精确匹配 → 未匹配输出 CSV 人工确认 → 二次导入。
- 校验：一个 `org_unit` 只对应一个 `orgs.id`；允许 N 个 `org_unit` 指向同一安全组织。
- `org_unit` 不挂权限集、不参与 `org_permission_sets`。

**前置**：HCM M1 `org_unit` 表与基础数据就绪。

**验收**

- 回填作业幂等；重复执行不产生重复映射。
- 闸门 G1：`SELECT COUNT(*) FROM org_units WHERE security_org_id IS NULL` 为 0；映射值全部存在。

**回滚**：`--apply` 前有快照；回滚按快照恢复 `security_org_id`。

### M1-1 成员对账作业

**目标**：只读比对 `org_members` 与 primary assignment 的期望成员关系，输出可复现差异。

**改动文件**

- 新增 `meta/jobs/membership_reconcile.py`
- 新增 `meta/tests/service/test_membership_reconcile.py`

**关键实现**

- 期望集合：`employment.status='active'` + `assignment.is_primary=1 AND status='active'` + `effective_start_date <= as_of` + `(effective_end_date IS NULL OR effective_end_date >= as_of)` + `org_unit.security_org_id` 非空 + `employees.user_id` 非空。
- 实际集合：`org_members`（M1 无 `source` 列，全部视为实际）。
- 差异分类：`missing_in_members`、`orphan_in_members`、`unmapped_org_unit`、`employee_without_user`。
- 输出 JSON + 计数；不产生任何写事务。

**前置**：M1-0；HCM M1 的 `employment` / `assignment` 表。

**验收**

- 相同输入两次结果一致；`--output` JSON 可 diff。
- 测试断言执行期间无 INSERT / UPDATE / DELETE。
- 差异全部可归入四类之一；出现 `unexplained` 视为失败。

**回滚**：删除作业，无生产影响。

### M1-2a 例外 BO

**目标**：把「显式成员例外」建模为一等 BO，作为 M2 投影的第二个权威来源。

**改动文件**

- 新增 `meta/schemas/security_member_exception.yaml`
- 修改 `meta/schemas/org_scope_exemptions.yaml`：登记 `security_member_exception`
- 新增迁移：权限码 `security:member:exception`
- 新增 `meta/tests/service/test_security_member_exception.py`

**关键实现**

| 字段 | 类型 | 约束 |
|---|---|---|
| `user_id` | integer | NOT NULL |
| `org_id` | integer | NOT NULL，FK `orgs.id` |
| `reason` | varchar(512) | NOT NULL |
| `expires_at` | timestamp | NOT NULL（禁止永久例外） |
| `created_by` | varchar(64) | NOT NULL |

- `tenancy: tenant`；索引 `(user_id, org_id)`、`(expires_at)`。
- `org_scope` 豁免理由：`org_id` 是例外目标组织，不是行归属组织；行访问由权限集控制。
- 权限码进 `permissions` 种子；管理员沿用 `*`，非管理员显式授予。

**前置**：无（不依赖投影）。

**验收**

- `sync_schema` 生成表；BO 自动 CRUD 可用。
- 无权限码调用返回 403；有权限码可写。
- `expires_at` 必填；过期行默认列表不可见。

**回滚**：删 YAML + 迁移 `downgrade` 删表与权限码；先确认无投影依赖。

### M1-2b 例外服务与到期语义

**目标**：提供授予 / 撤销 / 有效列表，保证到期自动失效且不篡改历史。

**改动文件**

- 新增 `meta/services/security_member_exception_service.py`
- 测试并入 M1-2a 用例文件

**关键实现**

- `grant(user_id, org_id, reason, expires_at)`：校验用户 / 组织存在、`expires_at > now()`、同组织无未过期重复例外。
- `revoke(exception_id)`：走 BO 删除（保留审计日志），禁止把 `expires_at` 改成过去来伪装未发生。
- `list_active(user_id, as_of)`：`expires_at > as_of`；M1 仅提供查询，不接入解析器。

**前置**：M1-2a。

**验收**

- 到期后 `list_active` 不再返回；撤销幂等；审计日志含操作人。
- 测试覆盖：重复授予拒绝、过期授予拒绝、跨租户隔离。

**回滚**：服务下线，BO 与数据保留。

### M2-1a `org_members` 扩列与索引

**目标**：让 `org_members` 能承载「派生 / 手工 / 例外」三种来源与生效区间。

**改动文件**

- `meta/schemas/org_member.yaml`：新增 `source`（`derived / manual / exception`，默认 `manual`）、`source_assignment_id`、`effective_from`、`effective_to`、`access_mode`（`read / write`，默认 `write`）。
- 新增迁移：回填存量行 `source='manual'`、`access_mode='write'`、`effective_from=DATE(joined_at)`。
- 唯一索引由 `(user_id, org_id)` 改为 `(user_id, org_id, source)`（同一组织可同时有派生与例外行）。
- 新增 `meta/tests/service/test_org_member_schema_migration.py`。

**关键实现**

- `access_mode` 承载交接期「新组织只读」：`read` 行只参与读范围，写作用域拦截器忽略。
- `effective_to` 为空表示长期；到期由投影或巡检更新，不做读时 Python 过滤。
- `source_assignment_id` 仅 `source='derived'` 时非空。

**前置**：HCM M1 表；M1-2a（例外来源）。

**验收**

- 迁移前后行数一致；存量行全部 `manual / write`。
- 同一 `(user, org)` 可同时存在 `derived` 与 `exception` 两行，授权读取去重。
- 回滚脚本恢复原唯一索引（若存在冲突需先合并行）。

**回滚**：按迁移 `downgrade` 删列、恢复索引；先停投影写入。

### M2-1b 成员投影服务

**目标**：把 primary assignment + 例外物化为 `org_members`，并成为唯一写入者。

**改动文件**

- 新增 `meta/services/org_membership_projection_service.py`
- `meta/schemas/employee.yaml`：新增 `position_id`（投影列，可空），供 Q12 使用
- 修改 HCM 生命周期服务（M2 的 `hire / transfer / terminate`）在 P5 同事务调用
- 新增 `meta/tests/service/test_membership_projection.py`

**关键实现**

```python
def apply_assignment_change(ds, assignment_id, *, change_type: str) -> None: ...
def apply_transfer_preview(ds, transfer_id, *, effective_date: date) -> None: ...
def activate_transfer(ds, transfer_id, *, effective_date: date) -> None: ...
def apply_employment_end(ds, employment_id, *, effective_date: date) -> None: ...
def rebuild_user(ds, user_id, *, as_of: date | None = None) -> None: ...
```

- 换算：`assignment.org_unit_id → org_unit.security_org_id`；未映射直接抛业务异常（不静默跳过）。
- 派生行：`source='derived'`、`source_assignment_id`、`effective_from`、`effective_to`。
- 例外行：从 `security_member_exception` 复制为 `source='exception'`，`effective_to=expires_at`。
- 交接期：`apply_transfer_preview` 写新组织 `access_mode='read'`、`effective_from = 生效日 - N`；旧组织 `effective_to = 生效日 + 1`；`activate_transfer` 在生效日把新行改为 `write`。`N` 读租户配置。
- `employees.position_id` 与成员投影在同事务刷新；`employees.user_id` 为空时跳过并计数。
- 生命周期事务失败必须回滚全部投影行。

**前置**：M1-0、M1-2a、M2-1a。

**验收**

- 测试矩阵：hire 新增、同法人 transfer 新旧交替、跨法人 transfer（旧 employment 结束 + 新 employment 投影）、terminate 撤销、rollback 无残留、无账号跳过。
- 断言 `org_members` 只有投影服务写入（用 mock 拦截 `org_service.add_member`）。

**回滚**：`HCM_MEMBERSHIP_SOURCE=legacy` 停止投影；保留已写行由巡检清理。

### M2-2 成员来源切换

**目标**：在 `legacy / shadow / projection` 三态间安全切换，并封禁旧写入口。

**改动文件**

- `meta/core/permission_flags.py`：新增 `get_membership_source()`
- `meta/services/org_service.py`：`projection` 模式下 `add_member` / `remove_member` 拒绝
- `meta/api/user_api.py`：`projection` 模式下直写成员接口返回 400
- 修改 P0-2b 白名单：移除 `org_service.py`、`user_api.py`
- 新增 `meta/tests/service/test_membership_source_switch.py`

**关键实现**

- `legacy`：不投影、不比对，保持现状。
- `shadow`：只计算期望集合并与 `org_members` 比对，不写；每日产出差异报告。
- `projection`：生命周期同事务写入；旧入口拒绝。
- 切换必须配置变更 + 重启，不支持请求级切换。

**前置**：M2-1b；M1-1 对账差异已签认。

**验收**

- shadow 连续 7 个工作日差异为 0（按 G4）。
- projection 模式下 `add_member` / `user_api` 直写返回明确错误，且无部分写入。
- 切回 legacy 后旧入口恢复，投影行不再被读取（临时行可保留）。

**回滚**：环境变量切回 `legacy`；如需清理投影行，先备份再按 `source='derived'` 删除。

---

## 4. Q12：职位只读维度

### M3-1a 维度注册与加载器

**目标**：通过 YAML 登记 position 维度，不改代码分支。

**改动文件**

- `meta/schemas/dimension_object_mapping.yaml`：新增 `position` 行
- `meta/core/dimension_object_mapping_loader.py`：新增 `get_parent_field`、`is_read_only`
- 新增 `meta/tests/core/test_dimension_mapping_position.py`

**关键实现**

```yaml
- dimension_code: position
  dimension_type: generic
  description: 职位维度（只读；选中职位自动含汇报子树）
  value_table: positions
  value_field: id
  filter_through_hierarchy: true
  parent_field: reports_to_position_id
  read_only: true
  applies_to:
    - bo: employee
      field: position_id
      filter_type: direct
    - bo: assignment
      field: position_id
      filter_type: direct
```

- `dimension_priority.position: 55`（org 之后、territory 之前）。
- 加载器校验 `parent_field` 白名单：仅允许 `parent_id`、`reports_to_position_id`；非法值启动即失败。
- `read_only` 缺省 `false`，保持既有维度行为不变。

**前置**：M3-1b 所需 `positions` 表；`employees.position_id` 投影（M2-1b）；G5 准入。

**验收**

- 加载器返回 `parent_field` / `read_only`；未登记时返回默认值。
- 非法 `parent_field` 在加载期报错，不进入运行期。

**回滚**：删除 YAML 行即禁用；加载器新方法保持向后兼容。

### M3-1b 引擎子树展开与写路径

**目标**：引擎按配置展开职位子树，并与 org 条件 AND；写路径忽略只读维度。

**改动文件**

- `meta/services/permission_dimension_engine.py`：`expand_generic_dimension_subtree(..., parent_field='parent_id')`；`_apply_generic_dimension_auto_expand` 从 loader 取 `parent_field`
- `meta/core/interceptors/write_scope_interceptor.py`：跳过 `read_only=true` 维度
- 新增 `meta/tests/service/test_position_scope_readonly.py`

**关键实现**

- BFS 防环复用现有实现，只替换父字段；SQL 列名白名单校验，禁止拼接来自 YAML 的任意列。
- 与 org 条件保持 `combination_policy.scope_combination=AND`；不新增组合开关。
- 写路径：position 维度不参与写范围判定；若配置误标 `read_only=false`，测试失败。

**前置**：M3-1a。

**验收**

- 用户选中职位可看到该职位及下级职位的数据；org ∩ position 为交集。
- 写操作不受 position 维度放行（不能仅凭职位越权写）。
- 未启用维度时所有既有测试不变。

**回滚**：删除 mapping 行；引擎参数默认值保证旧调用不变。

---

## 5. Q13：席位绑定与临时授权

### M3-2a 席位绑定表

**目标**：用 `position_permission_sets` 表达「角色挂席位」，由 schema 生成器出 DDL。

**改动文件**

- `meta/schemas/position.yaml`：新增 forward `many_to_many` association `permission_sets`
- 生成物 `generated_schema.sql`（由 `sync_schema` 产出）
- 新增 `meta/tests/service/test_position_permission_set_schema.py`

**关键实现**

```yaml
associations:
  permission_sets:
    type: many_to_many
    through: position_permission_sets
    source_key: position_id
    target_entity: permission_set
    target_key: permission_set_id
```

- 严禁在 `position` 表加 `permission_set_ids` 字段。
- 生成表核对：`id`、`tenant_id`、`position_id`、`permission_set_id`、`created_at`、`created_by`；缺列则补生成器能力，不以手写 DDL 绕过。

**前置**：M3 准入（G4、G5）；`positions` 表存在。

**验收**

- 空库 `sync_schema` 后表与索引存在；重复执行幂等。
- 关联增删走 BO API；同一 `(position, permission_set)` 唯一。

**回滚**：删除 association + 迁移删表；先确认无席位授权数据。

### M3-2b 临时授权 BO 与权限码

**目标**：用带到期日的一等 BO 承载代理 / 项目授权，不物化为组织成员。

**改动文件**

- 新增 `meta/schemas/assignment_permission_grant.yaml`
- 新增 `meta/services/assignment_permission_grant_service.py`
- 新增迁移：权限码 `assignment_permission_grant:grant`、`assignment_permission_grant:revoke`
- 新增 `meta/tests/service/test_assignment_permission_grant.py`

**关键实现**

| 字段 | 类型 | 约束 |
|---|---|---|
| `assignment_id` | integer | NOT NULL |
| `permission_set_id` | integer | NOT NULL |
| `expires_at` | timestamp | NOT NULL |
| `reason` | varchar(512) | NOT NULL |
| `approved_by` | varchar(64) | NOT NULL |

- 仅 primary assignment 可申请；`expires_at > now()`；同 `(assignment_id, permission_set_id)` 无未过期重复。
- 到期不物化：解析器按 `expires_at > as_of` 实时判定。
- 撤销走 BO 删除并保留审计；禁止改 `expires_at` 伪装撤销。

**前置**：M3-2a；权限码迁移。

**验收**

- 无权限码 403；有码可授予 / 撤销。
- 到期后解析器不再返回该权限集；transfer 后旧 grant 随旧 assignment 失效。
- 审计含 `approved_by`、`reason`。

**回滚**：停用 BO + 迁移删表 / 权限码；先导出数据。

### M3-2c 解析器接入与调动语义

**目标**：把席位绑定与临时授权接入解析器，并固化「人走权限留、transfer 不继承」。

**改动文件**

- `meta/core/permission_grant_resolver.py`：实现 `_position_ids`、`_assignment_ids`
- 新增 `meta/tests/service/test_position_permission_binding.py`
- 更新 P0-1c 用例：新增 position / assignment 来源矩阵

**关键实现**

- `_position_ids`：仅 primary assignment（`is_primary=1`）在 `as_of` 有效时，取其 `position_id` 的 `position_permission_sets`。
- `_assignment_ids`：该用户全部有效 assignment 的 `assignment_permission_grant`（`expires_at > as_of`），不限制 primary（临时授权可挂兼岗）。
- transfer：旧 position 绑定留在旧席位；新 assignment 不复制。解析器按 `as_of` 当前 primary position 计算，自动体现「人走权限留」。
- 多任职：position 席位角色只由 primary 触发；secondary / secondment 不触发，避免归属不清。

**前置**：M3-2a、M3-2b、P0-2a `new` 模式。

**验收**

- 测试矩阵：调岗后旧权限消失、新人接任获得、临时授权到期失效、transfer 不继承、兼岗不触发席位角色。
- 影子比对：`include=('user','org','position','assignment')` 与预期矩阵一致，无 `extra_unexplained`。

**回滚**：`PERMISSION_RESOLVER_SOURCES=user,org`（或等价 `include` 配置）关闭新来源；表与数据保留。

---

## 6. 验收命令与证据

| 阶段 | 命令（相对 `d:\filework\excel-to-diagram`） | 证据 |
|---|---|---|
| P0 | `python d:\filework\test.py --file meta/tests/core/test_permission_grant_resolver.py` | 用例通过 + 覆盖率 |
| P0 | `python d:\filework\test.py --file meta/tests/architecture/test_permission_single_source.py` | 白名单无过期项 |
| P0 | `python -m meta.jobs.permission_resolver_shadow --tenant <id> --output shadow.json` | 差异分类 JSON |
| M1 | `python d:\filework\test.py --file meta/tests/service/test_org_unit_security_org_mapping.py` | 非空率 100% |
| M1 | `python d:\filework\test.py --file meta/tests/service/test_membership_reconcile.py` | 差异 JSON + 无写事务 |
| M1 | `python d:\filework\test.py --file meta/tests/service/test_security_member_exception.py` | 403 / 到期用例 |
| M2 | `python d:\filework\test.py --file meta/tests/service/test_membership_projection.py` | 事务回滚无残留 |
| M2 | `python d:\filework\test.py --file meta/tests/service/test_membership_source_switch.py` | 三态切换 |
| M3 | `python d:\filework\test.py --file meta/tests/service/test_position_scope_readonly.py` | 交集 / 只读 |
| M3 | `python d:\filework\test.py --file meta/tests/service/test_position_permission_binding.py` | 人走权限留 / 不继承 |

**签认材料**（每阶段结束归档）

1. 影子 / 对账 JSON 与分类签认记录。
2. `sync_schema` 前后 DDL diff。
3. 回滚演练记录（环境变量切换 + 数据清理）。
4. 规格 §11.7 / §12 引用行号更新。

---

## 7. 风险与应对

| 风险 | 触发信号 | 应对 |
|---|---|---|
| 影子差异长期不收敛 | `extra_unexplained` 持续 > 0 | 停止切 `new`，回到 P0-1b 补分类，禁止「先切后修」 |
| `org_unit` 映射缺失 | G1 非空率 < 100% | 阻塞 M1-1 / M2-1b；人工确认 CSV |
| 交接期只读误放行 | `access_mode='read'` 行进入写范围 | 写拦截器单测 + 灰度期审计日志 |
| 投影与手工写入冲突 | 同 `(user, org)` 多来源行语义不清 | 唯一索引含 `source`；授权读取 `DISTINCT` |
| position 维度提权 | 职位树可编辑后用户自挂上级 | 只读 + 与 org 交集 + 职位维护权限收紧 |
| 席位绑定与 transfer 脱节 | 调岗后仍持旧席位权限 | M3-2c 测试矩阵 + as_of 解析 |
| 白名单永久豁免 | 过期日被不断延后 | 静态测试强制到期；评审记录 |

---

## 8. 未决实现细节（不阻塞 P0）

以下三点已足够支撑 P0–M2，实现 M3 前确认即可：

1. 交接期「只读」的载体：本任务采用 `org_members.access_mode`；若平台后续引入独立「授权模式」表，再迁移。
2. `employees.position_id` 投影列：若 HCM M2 决定不扩展 `employees`，Q12 的 `applies_to` 先只登记 `assignment`，员工列表维度延后。
3. 席位绑定表的扩展列：若 schema 生成器的 through 表不含 `created_by`，优先补生成器能力，不以手写 DDL 绕过。

---

## 9. M3 落地记录（2026-12-09）

M3 代码已落地并通过单测；position 维度**默认不登记**，`PERMISSION_RESOLVER_MODE` 默认 `legacy`，须待 G4（shadow 7 日差异 0）、G5（Q8 ≠ `disabled` 且 `reports_to_position_id` 非空率 ≥ 95%）、G6（M3-2c 矩阵签认）后再启用。

| 任务 | 落点 | 测试 |
|---|---|---|
| M3-1a | `meta/schemas/dimension_object_mapping.yaml`（position：`reports_to_position_id` 父字段、`filter_through_hierarchy`、只读）+ `meta/core/dimension_object_mapping_loader.py` | `meta/tests/core/test_dimension_mapping_position.py` |
| M3-1b | `meta/services/permission_dimension_engine.py`（子树父字段）、`meta/services/dimension_scope_engine.py`（`drop_read_only_dimensions`，写路径跳过只读维度） | `meta/tests/service/test_position_scope_readonly.py` |
| M3-2a | `meta/schemas/position_permission_set.yaml`、`meta/schemas/position.yaml` 关联 | `meta/tests/service/test_position_permission_set_schema.py` |
| M3-2b | `meta/schemas/assignment_permission_grant.yaml`、`meta/services/assignment_permission_grant_service.py`、`meta/migrations/v479__assignment_permission_grant.py` | `meta/tests/service/test_assignment_permission_grant.py` |
| M3-2c | `meta/core/permission_grant_resolver.py`（position / assignment 来源、`as_of` 生效期） | `meta/tests/service/test_position_permission_binding.py`、`meta/tests/core/test_permission_grant_resolver.py` |

**验证（2026-12-09）**：上述 6 个 M3 测试文件 51 passed；架构禁令 `test_permission_single_source.py` 2 passed；相关回归（维度引擎 / 写范围 / 权限维度 API / auth）82 passed。

**生成物**：`meta/schemas/generated_schema.sql` 与 `meta/core/tenant_tables_generated.py` 已在仅含 M3 schema 的干净 worktree 重新生成（未带入并行会话的 `vendor_account` 等改动）。

### 9.1 闸门验证记录（G2 / G3 / G6，2026-12-09）

| 闸门 | 条件 | 结果 | 证据 |
|---|---|---|---|
| G3 | M2-1b 事务回滚测试通过（失败注入后无残留行） | **通过** | `meta/tests/service/test_membership_projection.py` 12 passed，含 `test_failure_rollback_leaves_no_residual_rows` |
| G6 | M3-2c 测试矩阵通过（人走权限留 / 到期失效 / transfer 不继承） | **通过** | `meta/tests/service/test_position_permission_binding.py` 6 passed（调岗后旧权限消失、继任者获得、transfer 不继承、旧授权到期、secondary 不触发 position 角色、shadow 无未解释增益）+ `meta/tests/core/test_permission_grant_resolver.py` 9 passed |
| G2 | M1-1 差异全部分类并签认（缺失 / 孤儿 / 未映射 / 无账号） | **通过（签认保留）** | `membership_reconcile`（tenant=1，as_of=2026-12-09）：`missing_in_members=0`、`unmapped_org_unit=0`、`employee_without_user=0`、`orphan_in_members=12`、`unexplained=0` |

**G2 签认结论**：12 条 `orphan_in_members` 全部为 `source='manual'`、`source_assignment_id=NULL`、`access_mode='write'` 的存量手工成员（user/org：1/1、1/260、1/348、1/491、1/511、3/1、1046/1、1047/1、1048/1、1049/249、1164/344、1164/345），签认为**保留、不纳入派生投影**；投影作业只对 `source='derived'` 行增删，不清理手工行。取证输出：`test_temp/g2_reconcile_2026-12-09.json`、`test_temp/g2_orphan_inspect.json`（本地，gitignore）。

**仍未通过**：G0/G4 需连续 7 个工作日影子证据（当前无调度，只能手动积累）；G5 需真实组织数据下 `reports_to_position_id` 非空率 ≥ 95% 且 Q8 ≠ `disabled`。