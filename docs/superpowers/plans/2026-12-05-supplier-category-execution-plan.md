# 供应商分类与品类执行方案（元数据驱动）

> **版本**：v1.0 | **日期**：2026-12-05 | **状态**：待执行
>
> **上游规格**：[供应商分类与品类规格](../specs/2026-12-05-supplier-category-spec.md)（v0.1，含 §10 SSOT 审查）
>
> **上游规格**：[供应商生命周期管理规格](../specs/2026-12-05-supplier-lifecycle-spec.md)
>
> **工作树**：`d:\filework\crm-worktree`，分支 `crm-main`（禁止在主工作树提交）
>
> **测试入口**：`python d:\filework\test.py --single <path>`（禁 pytest）；跑子集前设 `TEST_PROJECT_ROOT` / `TEST_ENTRY` / `AGENT_PORT`

---

## 0. 元数据模型驱动审视结论

### 0.1 哪些事实放 YAML，哪些必须写代码

| 事实 | 唯一载体 | 依据 |
|---|---|---|
| 对象、表名、字段、必填、默认值、最大长度 | `meta/schemas/*.yaml` | 平台对象注册表由 YAML 生成；手写 DDL 只做迁移补丁 |
| 状态枚举与标签 | YAML `enum_values`（`is_initial` / `category`） | 状态语义、投影、前端选项同源 |
| 状态迁移边 | YAML `transitions` | **运行时唯一真源**；前端状态按钮直接读 transitions API。若补 `rules`（旧规则引擎/自动化才需要），只能是派生镜像且必须与 transitions 一一对应（`platform_check` 校验），不得出现 transitions 中没有的边 |
| 动作权限 | `transitions[].permission` + 菜单 `include_actions` | 权限码由初始化脚本从声明派生 |
| 删除限制（子节点 / ASL / 物料组映射） | `deletion_policy.restrict_on` | 平台删除守卫统一执行 |
| 唯一与查询索引（含部分唯一） | YAML `indexes` | 与建表 DDL 同源 |
| 菜单 / 子表 | `ui_view_config.menu` + `child_sections` | `init_menu_permissions.py` 统一播种 |
| 树不变量：成环、深度、path 重算 | **代码**（`SupplierCategoryService`） | 依赖运行时全表遍历，YAML 无法表达图约束 |
| 跨对象业务校验：关系角色、供应商阶段、品类状态、临时窗口 | **代码**（`VendorCategoryService`） | 条件跨 3 张表且有顺序，声明式规则无法表达「只能收紧」 |
| 唯一授权判定 | **代码**（`VendorCategoryService.is_authorized`） | GATE-R09 单点；任何声明式副本都会形成第二真源 |
| 提交时授权结论 | **代码**（INSERT 授权事件） | 需与单据同事务写入，且只增不改 |
| 定时到期扫描 | **代码**（`meta/jobs` + handler + `DEFAULT_JOBS`） | 调度器不读 YAML |

### 0.2 关键设计决策（实现期必须遵守）

| # | 决策 | 理由 |
|---|---|---|
| D1 | `supplier_category.path` 段值取各级 `code`（如 `/IT/HW/SRV/`），由 `ComputedFieldHandler` 写前派生 | `id` 在 INSERT 前不可得，写后补写只能覆盖 bo_api；`code` 全局唯一且不可改（SC-R01），写前派生可同时覆盖 bo_api / manage_api / Excel 导入 |
| D2 | 移动父节点后，子孙 `path` 由 `SupplierCategoryService.rebuild_subtree(node_id)` 重算 | 派生钩子只处理当前行；重挂必须递归更新 |
| D3 | 写保护用守卫拦截器（优先级 46），不靠前端 | 通用 CRUD 不经过业务服务，只有拦截器在写前统一阻断 |
| D4 | 闸门判定统一收口到 `SupplierCategoryGateService.check_document()`，内部逐行调用 `is_authorized()` | 避免 PO / 合同 / 授标各写一套条件（GATE-R09） |
| D5 | `warn` 模式写事件并放行；`enforce` 模式写事件后抛错（事务回滚，事件不落库） | 事件语义是「提交时的授权结论」；被拒提交不算成立的历史 |
| D6 | 生命周期级联硬失败（同事务） | 黑名单/退出后若 ASL 未撤销，会留下可利用的授权；一致性优先于可用性 |
| D7 | 新守卫统一挂在 `is_module_enabled('party')` 块内，与生命周期守卫同处注册 | 品类与 ASL 依赖客商模型；模块关闭时不应半启用 |

### 0.3 禁止的反模式

1. 让 YAML `rules` 与 `transitions` 不一致（多出或缺少边；`platform_check` 会失败）。新对象不强制写 `rules`。
2. 同一 `(state_field, from, to)` 声明两条边（`test_no_duplicate_edges` 会失败）。
3. 服务里直接 `UPDATE vendor_categories SET status=...`（必须走 `VendorCategoryService` 动作）。
4. 在 `purchase_order_lines` / `purchase_contract_lines` 增加「已授权」列或快照列。
5. 调用方自行拼 `status='approved' AND valid_to...`（只能调 `is_authorized()`）。
6. 在 `items` 上新增 `supplier_category_id`（必须经 `item_group` 映射）。
7. 用 `source='temporary_grant'` 判断当前是否临时（必须读 `party_relation.lifecycle_stage`）。
8. 给 `vendor_accounts.supplier_type` 设默认值（未分类必须是 `NULL`）。

---

## 1. 范围与分期

| 阶段 | 交付 | 闸门 |
|---|---|---|
| P0 | 品类树、ASL、物料组映射、提交闸门、授权事件、到期作业 | 默认 `warn` |
| P1 | 品类策略字段生效（`is_contract_required`）、首选供应商分配、外部标准映射表 | `enforce` |
| P2 | 派生分级读模型（ABC / Kraljic / 绩效 / 风险）、`supply_scope` | 不影响闸门 |

**非目标**：品类策略寻源执行、招投标算法、spend 立方体、外部标准全量导入、品类经理绩效。

---

## 2. 对象与字段契约

> 字段全集见 spec §3；本节只列实现必须固定的契约点。

### 2.1 `supplier_category`

- 表 `supplier_categories`；`org_scope.mode: global`；`deletion_policy.mode: restrict`。
- `path`：`required: true`，`semantics.readonly: true`；写前派生（D1），客户端传值被覆盖。
- 迁移时**不建 `level` 列**；层级 = `path.strip('/').split('/')` 的长度。
- 状态迁移（需补 `permission`）：

```yaml
transitions:
  - {action: activate,   from: [inactive], to: active,   permission: activate}
  - {action: deactivate, from: [active],   to: inactive, permission: deactivate}
```

- 删除限制：

```yaml
deletion_policy:
  mode: restrict
  restrict_on:
    - {table: supplier_categories, foreign_key: parent_id, message: 存在子品类}
    - {table: vendor_categories, foreign_key: supplier_category_id, message: 存在供应商品类授权}
    - {table: item_groups, foreign_key: supplier_category_id, message: 存在物料组映射}
```

### 2.2 `vendor_category`（ASL）

- 唯一：`UNIQUE(vendor_relation_id, supplier_category_id)`。
- 索引：`(supplier_category_id, status)`、`(vendor_relation_id, status)`、`(status, valid_to)`、`(status, is_preferred)`。
- 13 条迁移边按 spec §3.2；实现时每条补 `permission`：

| 动作 | 边 | 权限码 |
|---|---|---|
| `approve` | pending → approved | `vendor_category:approve` |
| `reject` | pending → rejected | `vendor_category:reject` |
| `suspend` | approved → suspended | `vendor_category:suspend` |
| `resume` | suspended → approved | `vendor_category:resume` |
| `expire` | approved/suspended → expired | `vendor_category:expire` |
| `revoke` | pending/approved/suspended/expired → revoked | `vendor_category:revoke` |
| `reapply` | rejected/expired/revoked → pending | `vendor_category:create` |

- `valid_from` 服务默认当日；`source` 默认 `manual`。
- **首选唯一性不做 DB 部分唯一索引**：作用域是「品类 + 法人」，法人来自 `vendor_relation.le_org_id`，由 `VendorCategoryService` join 校验（VC-R13）。

### 2.3 `vendor_category_authorization_event`

- 表 `vendor_category_authorization_events`；`skip_generic_api: true`；`audit.enabled: false`。
- 只允许 INSERT；无 `transitions`；`deletion_policy.restrict_on: []`。
- 字段：`vendor_relation_id`、`supplier_category_id?`、`asl_id?`、`decision`、`reason_code?`、`gate_mode`、`as_of`、`document_type`、`document_id?`、`document_no?`、`document_line_id?`、`item_id?`、`org_id?`、`created_at`。
- 索引：`(vendor_relation_id, supplier_category_id, as_of)`、`(document_type, document_no)`、`(created_at)`。

### 2.4 既有对象扩展

| 对象 | 变更 | 规则 |
|---|---|---|
| `item_group` | 新增 `supplier_category_id`（integer，可空）+ 索引 | 一个物料组最多一个品类；**新增/改挂时品类必须 `active`**（SC-R07）；既有映射允许继续指向已停用品类（历史可读） |
| `vendor_account` | 新增 `supplier_type`（string，可空，枚举 `manufacturer/trader/agent/service_provider/individual`） | **无默认值**；旧行 `NULL` = 未分类 |
| `vendor_account` | `child_sections` 增加「品类授权」子表 | 绑定 `vendor_category`，按 `relation_id` 过滤 |

### 2.5 枚举与字典

| 枚举 | 字典键 | 播种方式 |
|---|---|---|
| `supplier_category_category`（`direct/indirect/service/capex`） | `supplier_category_type` | `meta/scripts/migrate_enums.py` 新增 seed 函数 |
| `vendor_category_status`（六态） | `vendor_category_status` | 同上 |
| `vendor_category_source`（五值） | `vendor_category_source` | 同上 |

YAML 侧保留 `enum_values` 作为运行时真源，同时用 `value_help.source.enum_type_id` 暴露给前端选项；`is_system=1`。

### 2.6 动作动词

在 `meta/schemas/_transition_actions.yaml` 的供应商品类段补：

```yaml
transition_verbs:
  # ... 现有动词 ...
  # ── 供应商品类（新增）──
  - revoke   # _standard_actions 已有同名标准动作，但 vendor_category:revoke 需动词登记
  - expire
```

> `approve / reject / suspend / resume / reapply / create` 已在 `transition_verbs`；`activate / deactivate` 已在 `_standard_actions.yaml`，直接作为 `permission` 使用，不重复登记动词。

---

## 3. 分层实现方案

### 3.1 调用栈

```
bo_api / manage_api / import
        │
        ├─ SupplierCategoryGuardInterceptor (46) ── SupplierCategoryService
        ├─ VendorCategoryGuardInterceptor (46) ─── VendorCategoryService
        └─ ComputedFieldHandler: derive_supplier_category_path
                                 │
purchase_order_guard_service ────┤
purchase_contract_guard_service ─┼─ SupplierCategoryGateService ── VendorCategoryService.is_authorized
supplier_award_service ──────────┘                                   │
                                                                     └─ INSERT 授权事件

supplier_lifecycle_service._apply（状态迁移成功后）
        └─ VendorCategoryService.on_vendor_stage_changed
```

### 3.2 `SupplierCategoryService`（`meta/services/supplier_category_service.py`）

| 方法 | 职责 | 关键校验 |
|---|---|---|
| `create(data)` | 建节点；算 path；校验父/深度 | SC-R01/R03/R05 |
| `update(data)` | 改 name/type/flags；父变更走 `move` | SC-R01（code 不改）、SC-R05 |
| `move(node_id, new_parent_id)` | 重挂 + 重算子孙 path | SC-R02 成环、SC-R03 深度 |
| `activate(node_id)` / `deactivate(node_id)` | 走状态动作 | SC-R05、SC-R06 |
| `delete(node_id)` | 删除前置校验 | SC-R07/删除限制（DB + 服务双保险） |
| `rebuild_subtree(node_id)` | 递归重算 path | D2 |
| `compute_path(parent_id, code)` | 写前派生入口 | 父不存在 → 根路径 |

- 成环判定：沿 `parent_id` 向上遍历，命中自身即 `SUPPLIER_CATEGORY_TREE_CYCLE`。
- 深度判定：父 path 段数 + 1 > `supplier.category.max_depth`（默认 4）→ `SUPPLIER_CATEGORY_DEPTH_EXCEEDED`。
- 派生钩子只算 path，不做业务校验（导入路径不经过拦截器；校验限制见 §8）。

### 3.3 `VendorCategoryService`（`meta/services/vendor_category_service.py`）

| 方法 | 职责 | 规则 |
|---|---|---|
| `create(data, actor)` | 建 ASL（pending） | VC-R01/R02/R03/R04/R05/R06/R07 |
| `approve(id, actor)` / `reject(id, reason, actor)` | 审批 | VC-R08/R09/R10 |
| `suspend(id, reason, actor)` / `resume(id, reason, actor)` | 挂起 / 恢复 | VC-R09 |
| `revoke(id, reason, actor)` | 撤销 | VC-R11 |
| `expire(id, reason='expired_by_job')` | 到期 | JOB-R02 |
| `reapply(id)` | 回 pending | VC-R11 |
| `delete(id)` | 物理删除 | 仅 pending/rejected/revoked，否则 `VENDOR_CATEGORY_IN_USE` |
| `is_authorized(vendor_relation_id, category_id, on_date, context=None)` | **唯一判定入口**（P1 用 `context.document_type / has_contract` 评估 `is_contract_required`） | GATE-R09/R10 |
| `on_vendor_stage_changed(relation_id, from_stage, to_stage, reason)` | 生命周期级联 | LINK-R01~R06 |
| `check_preferred(relation_id, category_id, exclude_id)` | 首选唯一 | VC-R13 |
| `expire_due(on_date)` | 批量到期 | JOB-R01~R04 |

**`is_authorized()` 返回契约**

```python
{
    'decision': 'allow' | 'deny',
    'reason': None | 'SUPPLIER_CATEGORY_INACTIVE' | 'VENDOR_CATEGORY_VENDOR_STAGE_INVALID'
              | 'VENDOR_CATEGORY_TEMPORARY_FORBIDDEN' | 'VENDOR_CATEGORY_NOT_APPROVED'
              | 'VENDOR_CATEGORY_EXPIRED' | 'SUPPLIER_CATEGORY_CONTRACT_REQUIRED',
    'as_of': date,
    'asl_id': int | None,
    'supplier_category_id': int | None,
}
```

求值顺序固定（GATE-R10）：供应商阶段 → 品类状态（含 `is_temporary_vendor_allowed`）→ ASL 状态与有效期。任一环节失败即 `deny`，不继续放宽。

**生命周期级联映射**

| 事件 | ASL 动作 | 规则 |
|---|---|---|
| `→ suspended` | `approved → suspended`（原因 `vendor_suspended`） | LINK-R01 |
| `→ blacklisted` / `→ exited` | 未终态 → `revoked`（原因 `vendor_blacklisted` / `vendor_exited`） | LINK-R02 |
| `temporary → qualified` | `source='temporary_grant'` 且 `approved`：清空 `valid_to`（或按审批值），状态不变 | LINK-R04 |
| `temporary → prospective`（到期） | `source='temporary_grant'` 且 `approved/suspended` → `expired` | LINK-R04 |
| `→ registered`（reapply） | 不动作 | LINK-R05 |
| `suspended → qualified`（resume） | 不自动恢复 ASL | LINK-R03 |

### 3.4 守卫拦截器

| 拦截器 | objects | 受管动作 | 规则 |
|---|---|---|---|
| `SupplierCategoryGuardInterceptor` | `supplier_category` | create/update/delete | 忽略客户端 `path`（由派生钩子覆写）；成环/深度/父停用校验；停用有活跃子拒绝；删除走限制检查；`after_action` 重算 path / 重挂重算子树 |
| `VendorCategoryGuardInterceptor` | `vendor_category` | create/update/delete | 阻断直改 `status/valid_from/valid_to/approved_by/approved_at`；删除仅非生效态；创建走同一校验函数 |

- 优先级 46，注册在 `meta/api/wiring.py` 的 `is_module_enabled('party')` 块内。
- `ServiceGuardInterceptor.actions` 默认只含 `crud_create/crud_update`；两个子类必须显式声明 `actions = ('crud_create', 'crud_update', 'crud_delete')`，否则删除限制不生效。
- **单一实现**：拦截器与 Service 共用同一校验函数（模块级 `validate_*`），禁止在两处各写一份条件。
- 状态字段保护一律抛 `VENDOR_CATEGORY_PROTECTED_FIELD` / `SUPPLIER_CATEGORY_*`，由 `ValidationFailedError` 透出。

### 3.5 闸门

**`SupplierCategoryGateService`**（`meta/services/supplier_category_gate_service.py`）

```python
check_document(*, document_type, document_no, document_id=None,
               party_id, org_id, lines, actor=None) -> dict
```

执行步骤：

1. 用 `meta/core/parameter_reader.read_parameter(ds, 'supplier.category.gate_mode', 'warn')` 读灰度；`off` → 直接返回（不查、不写事件）。
2. 用 `read_parameter(ds, 'supplier.category.gate_objects', [...])` 读适用范围；当前单据类型不在列表 → 跳过。
3. 用 `SupplierGateService.resolve_vendor_relation(party_id, org_id)` 解析 ASL 的 `vendor_relation_id`（新增公开方法，复用现有 `_resolve_stage`）；解析不到 → 跳过（供应商必填由单据自身兜底）。
4. 逐行求品类：`item_id → items.item_group_id → item_groups.supplier_category_id`；无物料或无映射 → `SUPPLIER_CATEGORY_MISSING`。
5. 调 `is_authorized(vendor_relation_id, category_id, as_of)`。
6. 写一条 `vendor_category_authorization_event`：
   - `allow` → `decision='allow'`
   - `deny` + `warn` → `decision='warn'`
   - `deny` + `enforce` → `decision='deny'`，记录首个失败行后抛 `SupplierGateError`
7. `warn` 汇总返回 `{'warnings': [...], 'checked': n}`，由调用方决定是否落日志。

**接线点**

| 文档 | 文件 | 位置 | 取行方式 |
|---|---|---|---|
| 采购订单 | `meta/services/purchase_order_guard_service.py` | 状态迁到 `submitted/confirmed` 的校验处（`_require_vendor` 之后） | `SELECT id, item_id FROM purchase_order_lines WHERE order_id=?` |
| 采购合同 | `meta/services/purchase_contract_guard_service.py` | `validate_write` 内现有供应商闸门调用之后 | `SELECT id, item_id FROM purchase_contract_lines WHERE contract_id=?` |
| 寻源授标 | `meta/services/supplier_award_service.py` | `_require_award_supplier_gate` | 已加载的 `response_rows` 取 `item_id`；按 party 分组逐行 |

- `SupplierGateService.check_can_commit()` 返回值增加 `relation_id` / `le_org_id`，供品类闸门直接复用，避免二次解析。
- 结算类单据（收货/发票/付款/寄售）不接线（GATE-R07）。

### 3.6 生命周期联动

在 `SupplierLifecycleService._apply()` 的 `apply_state` 成功之后、返回之前调用：

```python
if new_stage != old_stage:
    VendorCategoryService(self.ds).on_vendor_stage_changed(
        relation_id=row['id'], from_stage=old_stage, to_stage=new_stage,
        reason=reason or '')
```

- 必须在同一事务内；异常向上抛（D6）。
- 避免循环导入：在方法内局部导入 `VendorCategoryService`。
- `grant_temporary` / `renew_temporary` / `expire_temporary_relations` 复用 `_apply`，自动覆盖临时到期与转合格场景。

### 3.7 作业 / handler / 注册

| 项 | 落点 |
|---|---|
| 作业函数 | `meta/jobs/supplier_category_jobs.py::run_vendor_category_expiry(now=None, data_source=None)` |
| handler | `meta/handlers/supplier_category_handlers.py::VendorCategoryExpiryHandler`（返回 `TaskResult`） |
| 服务注册 | `meta/server.py` 的 handler dict 增加 `'vendor_category_expiry'` |
| 调度 | `meta/core/maintenance_scheduler.py` 的 `DEFAULT_JOBS` 增加 cron `'40 5 * * *'` |
| 临期清单 | 作业返回 `{run_date, expired, expiring, failed}`；`expiring` 受 `supplier.category.expiry_warn_days` 控制 |

### 3.8 菜单与权限

- `supplier_category`：独立主数据菜单（`ui_view_config.menu` + `init_menu_permissions.py::system_menus`），`include_actions: [create, update, delete, activate, deactivate, export]`。
- `vendor_category`：不建顶级菜单；作为 `vendor_account` 的 `child_sections` 子表，`include_actions: [create, update, delete, approve, reject, suspend, resume, revoke, reapply]`。
- 授权事件表 `skip_generic_api: true`，不生成菜单与权限。

### 3.9 迁移 `v470__supplier_category_and_asl.py`

1. 运行 `python -m meta.tools.sync_schema --generate`，从 `generated_schema.sql` 复制三张新表 DDL。
2. 迁移内用 `CREATE TABLE IF NOT EXISTS` + `CREATE INDEX IF NOT EXISTS` 幂等建表；`item_groups` / `vendor_accounts` 用 `ALTER TABLE` 加列（先查 `PRAGMA table_info` 判存）。
3. 断言三张表存在；缺失时提示先跑 `sync_schema --generate` 并中止。
4. `migrate/verify/rollback` 三件套；`rollback` 仅删新增列与三张新表（数据丢失需显式确认）。
5. 不写入业务种子数据；标杆数据走导入。

---

## 4. 文件级改动清单

| 文件 | 变更 | 任务 |
|---|---|---|
| `meta/schemas/supplier_category.yaml` | 新建 | T0-1 |
| `meta/schemas/vendor_category.yaml` | 新建 | T0-2 |
| `meta/schemas/vendor_category_authorization_event.yaml` | 新建 | T0-3 |
| `meta/schemas/item_group.yaml` | 加 `supplier_category_id` + 索引 | T0-4 |
| `meta/schemas/vendor_account.yaml` | 加 `supplier_type` + 子表声明 | T0-4 |
| `meta/schemas/_transition_actions.yaml` | 加 `revoke` / `expire` | T0-5 |
| `meta/scripts/migrate_enums.py` | 加 3 个字典 seed | T0-5 |
| `meta/migrations/v470__supplier_category_and_asl.py` | 新建 | T0-6 |
| `meta/scripts/init_menu_permissions.py` | 加品类菜单 | T0-6 |
| `meta/services/supplier_category_service.py` | 新建 | T1-1 |
| `meta/services/supplier_category_guard_interceptor.py` | 新建 | T1-2 |
| `meta/services/vendor_category_service.py` | 新建 | T2-1/2 |
| `meta/services/vendor_category_guard_interceptor.py` | 新建 | T2-3 |
| `meta/services/supplier_gate_service.py` | 增加 `resolve_vendor_relation()`，返回值带 `relation_id` | T3-1 |
| `meta/services/supplier_category_gate_service.py` | 新建 | T3-2 |
| `meta/services/purchase_order_guard_service.py` | 接线 | T3-3 |
| `meta/services/purchase_contract_guard_service.py` | 接线 | T3-3 |
| `meta/services/supplier_award_service.py` | 接线 | T3-3 |
| `meta/services/supplier_lifecycle_service.py` | 增加级联钩子调用 | T2-4 |
| `meta/jobs/supplier_category_jobs.py` | 新建 | T3-4 |
| `meta/handlers/supplier_category_handlers.py` | 新建 | T3-4 |
| `meta/server.py` | 注册 handler | T3-4 |
| `meta/core/maintenance_scheduler.py` | 注册 cron | T3-4 |
| `meta/api/wiring.py` | 注册 2 个拦截器 + path 派生钩子 | T1-3 / T2-3 |
| `meta/tests/service/test_supplier_category.py` | 新建 | T1-4 |
| `meta/tests/service/test_vendor_category.py` | 新建 | T2-5 |
| `meta/tests/service/test_supplier_category_gate.py` | 新建 | T3-5 |
| `meta/tests/service/test_supplier_category_jobs.py` | 新建 | T3-5 |
| `meta/tests/migrations/test_v470_supplier_category.py` | 新建 | T0-6 |
| `meta/tests/service/test_supplier_lifecycle.py` | 扩展级联用例 | T2-5 |

---

## 5. 任务分解

### W0 元数据与迁移（阻塞全部后续）

| ID | 任务 | 产物 | 依赖 | 验收 |
|---|---|---|---|---|
| T0-1 | 写 `supplier_category.yaml` | 字段、枚举、索引、`transitions`、删除限制、菜单声明 | — | `sync_schema --generate` 无 diff 错误；`test_no_duplicate_edges` 通过 |
| T0-2 | 写 `vendor_category.yaml` | 六态、13 条边（含 `permission`）、唯一/索引、子表声明 | — | 同上；`test_state_semantics_lint` 不新增失败 |
| T0-3 | 写授权事件 YAML | append-only、无 transitions、`skip_generic_api` | — | `sync_schema --generate` 生成表；`test_state_semantics_lint.py` 不新增失败 |
| T0-4 | 扩展 `item_group` / `vendor_account` | 两个可空列 + 索引 + 子表 | — | 生成 DDL 含新列；旧行读正常 |
| T0-5 | 动作与字典 | `_transition_actions.yaml` + `migrate_enums.py` | T0-2 | 动作池 lint 通过；字典可查且 `is_system=1` |
| T0-6 | v470 + 菜单 | 幂等迁移、`verify`、菜单/权限 | T0-1~T0-5 | `test_v470_supplier_category` 全绿；菜单初始化后可见品类菜单 |

### W1 品类树

| ID | 任务 | 产物 | 依赖 | 验收 |
|---|---|---|---|---|
| T1-1 | `SupplierCategoryService` | create/update/move/activate/deactivate/delete/rebuild_subtree | T0 | `test_supplier_category`：成环、超深、父停用、停用有子、删除被引用、path 重算 |
| T1-2 | 守卫拦截器 | 写保护 + after_action 重算 | T1-1 | PATCH `path` 被忽略/拒绝；移动后子孙 path 更新 |
| T1-3 | 派生钩子 + 接线 | `derive_supplier_category_path` 注册 | T1-1 | 新建根/子节点 path 正确；导入路径同样正确 |
| T1-4 | 服务测试 | 覆盖 SC-R01~R07 | T1-1~T1-3 | `--single` 通过 |

### W2 ASL 与生命周期联动

| ID | 任务 | 产物 | 依赖 | 验收 |
|---|---|---|---|---|
| T2-1 | `VendorCategoryService` 基础 | create/approve/reject/suspend/resume/revoke/expire/reapply/delete | T0 | 六态全部边可用；非法边报 `VENDOR_CATEGORY_INVALID_TRANSITION` |
| T2-2 | `is_authorized()` + 首选校验 | 单点判定、VC-R13 | T2-1 | 阶段/品类/ASL 三层顺序与返回码正确 |
| T2-3 | 守卫拦截器 + 接线 | 受保护字段、子表 | T2-1 | 直改状态被拒；子表按 relation 过滤 |
| T2-4 | 生命周期级联 | `on_vendor_stage_changed` + `_apply` 调用 + `sync_stage_mismatches()` | T2-1 | LINK-R01~R06 用例通过；级联失败整单回滚 |
| T2-5 | 测试 | ASL + 级联 + 首选 | T2-2~T2-4 | `test_vendor_category` / 扩展 `test_supplier_lifecycle` 通过 |

### W3 闸门、事件与作业

| ID | 任务 | 产物 | 依赖 | 验收 |
|---|---|---|---|---|
| T3-1 | 关系解析复用 | `resolve_vendor_relation()`，`check_can_commit` 返回值带 `relation_id` | T2-2 | 现有 `test_supplier_gate` 不回归 |
| T3-2 | `SupplierCategoryGateService` | 逐行判定 + 事件写入 + warn/enforce | T2-2/T3-1 | 多行多品类；首个失败行；`off` 不写事件 |
| T3-3 | 三单据接线 | PO / 合同 / 授标 | T3-2 | 草稿不校验；提交校验；结算类不受影响 |
| T3-4 | 到期作业 + handler + 注册 | 日作业、`TaskResult`、cron | T2-1 | 重复执行幂等；临期清单；失败逐行记录 |
| T3-5 | 测试 | 闸门 11 条 + 作业 5 条 | T3-3/T3-4 | `test_supplier_category_gate` / `test_supplier_category_jobs` 通过 |

### W4 分级与上线（P2）

| ID | 任务 | 产物 | 验收 |
|---|---|---|---|
| T4-1 | `SupplierSegmentationService` | ABC / Kraljic / 绩效 / 风险只读投影 | 只读，不落库；单测覆盖边界 |
| T4-2 | 上线脚本 | 品类树导入、物料组映射、存量 ASL 补录模板 | 导入幂等、可回滚 |
| T4-3 | 灰度 | `warn` 运行统计 → 补齐 → `enforce` | 未命中清单可导出；切 enforce 有记录 |

---

## 6. 测试矩阵

| 主题 | 用例要点 | 文件 |
|---|---|---|
| 品类树 | 成环、4 层上限、父停用、停用有活跃子、path 派生与重挂 | `test_supplier_category.py` |
| 删除限制 | 有子 / 有 ASL / 有物料组映射 | 同上 |
| ASL 状态机 | 13 条边 + 非法边 + 原因必填 + 审批人注入 | `test_vendor_category.py` |
| 日期与临时窗口 | 倒挂、超临时窗、转合格后不受旧窗、到期审批拒绝 | 同上 |
| 唯一与首选 | 重复授权复用；同法人第二首选拒绝；跨法人互不影响 | 同上 |
| 生命周期级联 | suspend / blacklist / exit / temporary→qualified / temporary→prospective / resume | `test_supplier_lifecycle.py` |
| 判定单点 | 阶段 → 品类 → ASL 顺序；停用品类；无 ASL；过期 | `test_vendor_category.py` |
| 闸门 | 三单据、多行、首个失败行、warn/enforce/off、gate_objects | `test_supplier_category_gate.py` |
| 事件 | 每次判定一条；enforce 回滚不落库；字段完整 | 同上 |
| 作业 | 幂等、逐行失败、临期参数、返回结构 | `test_supplier_category_jobs.py` |
| 迁移 | 建表/列/索引、重复执行、verify、rollback | `test_v470_supplier_category.py` |
| 回归 | 现有供应商闸门、生命周期、PO/合同/授标守卫 | `test_supplier_gate.py` / `test_purchase_order_guard.py` 等 |

---

## 7. 执行顺序与提交切分

1. **提交 1**：W0 全部（YAML + 动作 + 字典 + v470 + 菜单）。
2. **提交 2**：W1（品类树服务 + 拦截器 + 派生钩子 + 测试）。
3. **提交 3**：W2（ASL 服务 + 守卫 + 生命周期级联 + 测试）。
4. **提交 4**：W3（关系解析 + 闸门 + 三单据接线 + 作业 + 测试）。
5. **提交 5**：W4（分级读模型 + 上线脚本，P2 可延后）。

每个提交前：

```powershell
python d:\filework\test.py --single meta/tests/service/<目标测试>.py
python d:\filework\test.py --failed   # 收尾确认
```

---

## 8. 风险、限制与回滚

| 风险 | 处理 |
|---|---|
| `ComputedFieldHandler` 派生覆盖 `_do_create/_do_update`（含 manage_api / 导入），但拦截器的**业务校验**只在 bo_framework 链上生效，manage_api 与导入绕过 | path 派生仍正确；成环/深度/停用等业务校验依赖导入脚本先校验（架构限制，文档标注） |
| 重挂父节点在导入路径不触发子树重算 | 导入不执行移动；提供 `SupplierCategoryService.rebuild_subtree` 与运维命令 |
| 生命周期历史回填/导入不经 `_apply`，不会触发 ASL 级联 | 回填脚本末尾调用 `VendorCategoryService.sync_stage_mismatches()`；或在回填后执行一次级联修复作业 |
| `enforce` 拒绝时事件随事务回滚，无「被拒尝试」历史 | 设计如此；被拒尝试由请求日志/审计另行观察 |
| 级联失败导致黑名单/退出动作失败 | 同事务一致性优先；失败原因返回给调用方，修复 ASL 后重试 |
| 品类停用后存量 ASL 仍 `approved` | 闸门按品类状态拒绝新承诺；存量 ASL 由品类负责人逐个撤销 |
| 回滚 | 先 `gate_mode=off` → 停作业 → 执行 v470 `rollback`（仅删新表/新列，业务数据需先导出） |