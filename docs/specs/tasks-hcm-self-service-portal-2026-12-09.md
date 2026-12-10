# HCM 员工自助与审批门户：实现任务分解

> v1.0 · 2026-12-09 · 性质：**可执行任务清单（规格 §10 的细化，不另立方案）**
> 上游：[HCM 员工自助与审批门户实现规格 v1.3](spec-hcm-employee-self-service-portal-2026-12-09.md) §4 / §8 / §10 / §12；[HCM 基础主数据与入转调离实施规格 v1.4](spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md) §8。
> 范围（P0）：我的信息（只读 + 掩码）、我的申请、撤销、联系方式 / 家庭信息变更、在职证明、消息入口。
> 不在范围：P1 敏感变更（证件 / 银行卡，PII 加密）、收入 / 离职证明、资质续期激活、转岗 / 离职入口；P2 经理团队视图、我的旅程、移动端适配、批量证明；任何视觉设计稿。

---

## 0. 执行契约

| 项 | 约定 |
|---|---|
| 分支 | 每任务一个 worktree / 分支 `agent/<name>`；禁止主工作树 `git commit` / `git stash`（L7） |
| 测试 | 唯一入口 `python d:\filework\test.py --file <相对路径>`；禁 pytest（L1）；`--all` 有并发假失败，须再跑 `--failed` 复核 |
| DDL | 先改 `meta/schemas/*.yaml` → `python -m meta.tools.sync_schema --generate` → `python tools/gen_tenant_tables.py` → 提交生成物；禁止手改 `generated_schema.sql` / `tenant_tables_generated.py`，禁止直连库建表 |
| 迁移 | `meta/migrations/v483__hcm_self_service_portal.py`（当前最大 v482）；只做数据 seed 与幂等回填，**不改表结构**（表由生成物下发）；提供 `downgrade` 或等价逆操作注释 |
| 元数据 | 新对象顶层键必须命中 `meta/core/declaration_schema.py` 的 `_BO_KEYS`；字段类型 / 可写性经 `get_meta_object(object_type)` 读取，禁止硬编码字段清单 |
| 租户 | `meta/services/` / `meta/api/` 的 raw SQL 必须带 `tenant_id`（`tenant_sql_guard`）；跨租户在 SQL 层隔离 |
| 完成定义 | 代码 + 单测 + 契约测试 + 回滚说明 + 规格引用行更新；缺一不算完成 |

**禁止项**

1. 手写 `CREATE TABLE` / 手改生成物 / 绕过 `sync_schema` 直连库。
2. 门户任何端点产生 `UPDATE service_requests SET status`；status 只由状态机与 `decision_actions` 变更（K11）。
3. 明细表存旧值、掩码值或字段类型；旧值读 `target_id` 受控行（K12）。
4. 服务层硬编码人员字段名 / 类型 / 枚举，替代 `get_meta_object`。
5. 为 `person_change_request_line` 暴露通用 CRUD 写入口（`skip_generic_api` 必须为 true）。
6. 在 `ApprovalFlow.decide` 内加业务分支；履约只挂 `after_action`。
7. 给 `HR_*` 目录项配置 `seeds.permissions`，把内部子表下发给角色。

---

## 1. 依赖与闸门

```text
T1 → T2 → T3a → T3b → T4 → T5 → T6 → T7
T1 ─────────────────────────→ T5（路由启用前提：对象已注册）
```

| 闸门 | 条件 | 不满足时 |
|---|---|---|
| G0 | `sync_schema --generate` 后 `--check --against snapshot` 无 Drift；`git diff --stat` 只含新 schema、2 个生成物、迁移、契约测试 | 不进入 T2 |
| G1 | handler ↔ 目录项双向闭合测试通过（active `HR_*` 均有 handler；handler 均有 active 目录项；白名单字段在 schema 中存在且可写） | 不进入 T4 |
| G2 | 履约失败注入测试通过：审批决策回滚、任务仍待办、人员表无残留（K13） | 不进入 T5 |
| G3 | 越权矩阵通过：无 party 403 / 非在职 403 / 多主职 409 / 他人请求 404 / 目录项停用拒单 | 不上线 |
| G4 | 前端 P0 四页可完成「查看信息 → 发起变更 → 查看进度 → 下载证明」主流程 | 不宣布 P0 完成 |

---

## 2. T1 元数据对象与契约骨架

**目标**：用纯 YAML 获得 `person_change_request_lines` 的 DDL、索引、租户列、审计与子表归属；同时固定字段契约。

**改动文件**

- 新增 `meta/schemas/person_change_request_line.yaml`
- 生成 `meta/schemas/generated_schema.sql`、`meta/core/tenant_tables_generated.py`
- 新增 `meta/tests/architecture/test_self_service_contract.py`

**关键实现**

- 顶层声明（只使用白名单内键）：`id`、`name`、`table_name: person_change_request_lines`、`parent_object: service_request_line`、`skip_generic_api: true`、`skip_auto_menu: true`、`aspects: [audit_aspect]`、`deletion_policy: {mode: cascade}`、`hierarchy: {enabled: true, parent_field: request_line_id}`、`semantics`、`fields`、`indexes`。
- 字段严格取规格 §4.2：`request_line_id`（required，`semantics.parent_key: request_line_id`）、`seq`、`target_object`、`target_id`、`change_action`、`field_name`、`new_value`、`base_version`、`apply_status`（default `pending`）、`applied_at`、`remark`。
- 3 个枚举内联 `enum_values`（`target_object` / `change_action` / `apply_status`），不注册 `enum_types`，不改 `meta/scripts/migrate_enums.py`。
- 索引：`UNIQUE (request_line_id, seq)`、`(request_line_id, apply_status)`。
- 不声明 `seeds.permissions`、不声明 `routes`、不绑定菜单。

**生成与校验（顺序固定）**

```powershell
python -m meta.tools.sync_schema --generate
python tools/gen_tenant_tables.py
python -m meta.tools.sync_schema --check --against snapshot
git diff --stat
```

**验收**

- `python d:\filework\test.py --file meta/tests/architecture/test_self_service_contract.py`
- 断言：字段集合与 §4.2 一致；`skip_generic_api` / `skip_auto_menu` 为 true；`parent_object == service_request_line`；枚举为内联；生成物含 `tenant_id` 与两个索引；对象加载无 `declaration_schema` 未知键告警。
- 手工确认：`GET /api/v1/bo/person_change_request_line` 返回 404 `GENERIC_API_DISABLED`。

**回滚**：删除 YAML 与生成物重新生成；无存量数据依赖。

---

## 3. T2 迁移与目录 seed

**目标**：登记 3 个目录项与文档类型码值，按 `code` 幂等，不覆盖人工调整。

**改动文件**

- 新增 `meta/migrations/v483__hcm_self_service_portal.py`
- 新增 `meta/tests/service/test_self_service_seed.py`

**关键实现**

- 目录项写入 `service_catalog_items`，列只用既有字段：`code`、`name`、`status`、`default_priority`、`requires_approval`、`approval_policy`、`description`；`default_provider_org_id` 留空（提交时按 §10.5 三级回落解析）。
- `INSERT OR IGNORE`（或 `WHERE NOT EXISTS` 按 `code` 判重），不更新已存在行的名称 / 排序 / 审批策略。
- 三条：
  - `HR_PROFILE_CHANGE` · active · `requires_approval: true`
  - `HR_EMPLOYMENT_CERT` · active · `requires_approval: true`
  - `HR_QUALIFICATION_RENEWAL` · inactive（P1 占位，便于灰度开闸）
- `employment_certificate`：仓库中 `person_document_type` **无实体码表**（仅注释提及）。P0 在 `meta/services/self_service_handlers.py` 登记常量 `DOC_TYPE_EMPLOYMENT_CERTIFICATE = 'employment_certificate'`；迁移只在码表存在时补该码值，不存在则跳过并留注释，不新建码表。
- `downgrade`：按 `code` 删除三条目录项；不动业务数据。

**验收**

- `python d:\filework\test.py --file meta/tests/service/test_self_service_seed.py`
- 断言：重复执行两次后行数不变；名称被人工改过后重跑不被覆盖；`inactive` 项不出现在 `/catalog` 可见集。
- 直接查库验证（不信任脚本自报）：

```sql
SELECT code, status, requires_approval FROM service_catalog_items
WHERE code IN ('HR_PROFILE_CHANGE','HR_EMPLOYMENT_CERT','HR_QUALIFICATION_RENEWAL');
```

**回滚**：执行 `downgrade`，历史请求保留。

---

## 4. T3 服务层

### T3a 身份解析与只读投影

**目标**：唯一身份入口 + 我的信息只读（含掩码），≤7 条 SQL。

**改动文件**

- 新增 `meta/services/employee_self_service_service.py`
- 新增 `meta/tests/service/test_employee_self_service_service.py`

**关键实现**

- `resolve_self_context(user_id) -> SelfContext`：`users.party_id` 空 → 403 `SELF_NO_PARTY`；无 active employment → 403 `SELF_NOT_EMPLOYED`；主职 assignment 非唯一 → 409 `SELF_ASSIGNMENT_AMBIGUOUS`；不静默择一。
- `profile_snapshot(ctx)`：`person_profile` 1 次 + contacts / dependents / identifications 各 1 次 + `compliance_overview` + `qualification_holdings`，禁止 N+1；掩码集中一层；L2 掩码、L3 不出现（复用 `person_document.semantics.pii.reveal_permission` 口径）。
- 所有查询带 `tenant_id`；字段读取走 `get_meta_object` / `MetadataResolver`。
- 模块必须命中 `meta/tests/layering_baseline.json` 的 layers 与 domains，否则守卫失败。

**验收**

- 单测：四类身份边界（403/403/409/正常）；SQL 计数断言 ≤7；L2/L3 字段断言；租户隔离。
- `python d:\filework\test.py --file meta/tests/service/test_employee_self_service_service.py`

**回滚**：模块未被路由调用前可删除；调用后由目录项 `inactive` 停入口。

### T3b 提交 / 撤销 / 履约与 handler

**目标**：三条写入路径就位；handler 与目录项双向闭合。

**改动文件**

- `meta/services/employee_self_service_service.py`（补 `submit_request` / `cancel_request` / `fulfill_request`）
- 新增 `meta/services/self_service_handlers.py`
- 补 `meta/tests/architecture/test_self_service_contract.py`（闭合自检）

**关键实现**

- `submit_request(ctx, catalog_code, payload)`：身份已由 API 传入 ctx（服务内禁止二次解析）；校验目录项 active + `payload` 字段白名单 + `target_object` 允许集；建 `service_requests` 头 + `service_request_lines` 行 + `person_change_request_lines` 明细（deep insert `children`）；`request_no` 走既有 `_allocate_on_create`；按 `requires_approval` 建审批任务；写 outbox。全有或全无，422 定位到具体字段。
- `cancel_request(ctx, request_id)`：归属校验（不符 404）；仅 `draft / submitted` 且任务未决；状态机拒绝即 409；不写明细。
- `fulfill_request(request_id)`：按 handler 执行（见下）；明细 `applied` + `applied_at`；幂等键 `request_line_id + seq`；`base_version` 失配整单回滚。
- handler 注册表：`{catalog_code: handler}`，每个 handler 声明 `target_object` 允许集、可写字段白名单、履约函数；P0 只有 `HR_PROFILE_CHANGE`、`HR_EMPLOYMENT_CERT`。
- `HR_PROFILE_CHANGE`：`person_contact` / `dependent`，update = 结束旧行（`effective_end_date = 生效日 - 1`）+ 插新行；create 直插；生效日 `max(审批通过日, 请求期望日)`；同表多变更只结尾一次。
- `HR_EMPLOYMENT_CERT`：写 `person_documents`（`document_type_code = DOC_TYPE_EMPLOYMENT_CERTIFICATE`），文件落对象存储并回填 `document_id`；开具日 = 审批通过日。
- 明细 `apply_status` 仅 `pending / applied / failed`；`rejected / cancelled` 由请求头派生，不写明细。

**验收**

- 单测：发起（头 + 行 + 明细 + 任务）；撤销边界；幂等重放；`base_version` 失配整单回滚；`payload` 越界字段被拒。
- 契约测试：handler ↔ 目录项双向；白名单字段在对应 schema 中存在且可写。
- `python d:\filework\test.py --file meta/tests/service/test_employee_self_service_service.py`
- `python d:\filework\test.py --file meta/tests/architecture/test_self_service_contract.py`

**回滚**：目录项 `inactive` 停止新申请；已建请求保留。

---

## 5. T4 审批履约接线

**目标**：审批通过后在同一事务内履约，失败整体回滚，任务保持待办。

**改动文件**

- 新增 `meta/services/self_service_fulfill_interceptor.py`
- 修改 `meta/api/wiring.py`（拦截器注册，~L220）
- 补 `meta/tests/service/test_self_service_fulfill.py`

**关键实现**

- 仅实现 `after_action`：`service_requests.status → approved` 时调 `fulfill_request(request_id)`，成功后经状态机 `complete` 动作置 `completed`。
- 同款参考 `meta/services/demand_entry_guard_interceptor.py:86`；不修改 `ApprovalFlow.decide`，不改 `decision_effect.py`。
- 任一步异常向上抛，不吞错；事务回滚，`tasks` 保持待办。
- 幂等：重复回调按 `request_line_id + seq` 跳过已 `applied` 明细。

**验收**

- 单测：通过 → 人员表新序列 + 明细 `applied`；驳回 → `rejected` 且无写入；失败注入 → 决策回滚 + 任务待办 + 无残留（G2）。
- `python d:\filework\test.py --file meta/tests/service/test_self_service_fulfill.py`

**回滚**：从 `wiring.py` 移除注册即停止履约（历史单据保留，人工补录）。

---

## 6. T5 HTTP API 与三处接线

**目标**：`/api/v1/self/*` 可用，鉴权只 `login_required`。

**改动文件**

- 新增 `meta/api/self_service_api.py`（`Blueprint('self_service')`，路由写全路径）
- 修改 `meta/server.py`（import ~L221 / 注册块 ~L1135）
- 修改 `meta/core/app_builder.py::with_blueprints`（~L407）
- 修改 `meta/api/wiring.py`（拦截器已在 T4）
- 补 `meta/tests/api/test_self_service_api.py`

**端点**

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/self/catalog` | 目录可见项（active） |
| GET | `/api/v1/self/profile` | 我的信息（≤7 SQL，掩码） |
| GET | `/api/v1/self/requests` | 键集分页（`id` 倒序），命中 `idx_service_request_status_requester` |
| POST | `/api/v1/self/requests` | 提交申请（全有或全无） |
| GET | `/api/v1/self/requests/<id>` | 归属不符返 404；头 + 行 + 明细 + 任务摘要 + 文档 |
| POST | `/api/v1/self/requests/<id>/cancel` | 撤销 |
| GET | `/api/v1/self/requests/<id>/documents/<document_id>/download` | 校验归属后签临时 URL，不代理文件流 |

**关键实现**

- 只挂 `login_required`（`meta/services/auth_middleware.py:40`），不用 `require_permission`，**不**登记 `SELF_SERVICE_WHITELIST`（该白名单语义是跳过权限码校验）。
- 入口解析 `ctx` 一次并下传；服务内禁止二次解析（测试计数断言）。
- 明细前值按 `target_id` 批量取，不逐行查。

**验收**

- 越权矩阵：无 party 403 / 非在职 403 / 多主职 409 / 他人请求 404 / 停用目录项拒单（G3）。
- 断言门户不产生 `UPDATE service_requests SET status`。
- `python d:\filework\test.py --file meta/tests/api/test_self_service_api.py`

**回滚**：移除 blueprint 注册（三处任一缺失即 404，可用于快速下线）。

---

## 7. T6 前端 P0

**目标**：四页可完成主流程；菜单由 `GET /self/catalog` 决定。

**改动文件**

- 新增 `src/views/self-service/ProfileView.vue`、`RequestsView.vue`、`RequestDetailView.vue`、`RequestCreateView.vue`
- 新增 `src/router/modules/selfService.js`
- 修改 `src/router/index.js`（挂载模块）
- 修改 `src/utils/api.js`（7 个端点封装）

**关键实现**

- Vue 3 + JS（非 TS），复用 `src/utils/httpClient.js` 与现有组件。
- 提交后禁用按钮；服务端 60s `payload_hash` 去重（§10.8），前端不重复建幂等键。
- 明细展示前值来自 `target_id` 受控行（不缓存快照）；`rejected / cancelled` 从请求头状态展示，不读明细。
- 目录为空时不显示入口。

**验收**

- 手工走查：查看信息 → 发起联系方式变更 → 查看进度 → 审批通过后查看新生效序列 → 下载在职证明。
- 前端构建通过；不新增全局样式覆盖。

**回滚**：移除路由模块与菜单入口；后端目录项 `inactive` 同步关闭。

---

## 8. T7 测试与验收收口

**目标**：规格 §12 的 19 项全部落到测试文件，命令可复现。

| # | 场景 | 测试文件 |
|---|---|---|
| 1 | 无 `party_id` / 非在职 | `test_employee_self_service_service.py` |
| 2 | 请求他人 `person_id` / 申请 ID | `test_self_service_api.py` |
| 3 | `GET /profile` 字段分级 | `test_employee_self_service_service.py` |
| 4 | 外部人员访问自助 | `test_self_service_api.py` |
| 5 | 发起联系方式变更 | `test_employee_self_service_service.py` |
| 6 | 审批通过履约 | `test_self_service_fulfill.py` |
| 7 | 审批驳回 | `test_self_service_fulfill.py` |
| 8 | 重复审批回调 | `test_self_service_fulfill.py` |
| 9 | 撤销边界 | `test_employee_self_service_service.py` |
| 10 | 在职证明 + 他人下载 | `test_self_service_fulfill.py` / `test_self_service_api.py` |
| 11 | 目录项停用 | `test_self_service_api.py` |
| 12 | `payload` 越界字段 | `test_employee_self_service_service.py` |
| 13 | 状态写入路径 | `test_self_service_api.py`（SQL 断言） |
| 14 | 履约原子性 | `test_self_service_fulfill.py` |
| 15 | 旧值不落快照 | `test_self_service_contract.py` / `test_self_service_api.py` |
| 16 | handler 闭合 | `test_self_service_contract.py` |
| 17 | 身份边界 | `test_employee_self_service_service.py` |
| 18 | 事件脱敏 | `test_self_service_contract.py` |
| 19 | 并发冲突 | `test_employee_self_service_service.py` |

**事件常量**

- 在 `meta/core/event_names.py` 登记 5 个 `service.request_*` 常量与汇总集合；payload 只带业务键，不含 `new_value` 与任何人员字段；经 outbox 发布。

**命令汇总**

```powershell
python d:\filework\test.py --file meta/tests/architecture/test_self_service_contract.py
python d:\filework\test.py --file meta/tests/service/test_self_service_seed.py
python d:\filework\test.py --file meta/tests/service/test_employee_self_service_service.py
python d:\filework\test.py --file meta/tests/service/test_self_service_fulfill.py
python d:\filework\test.py --file meta/tests/api/test_self_service_api.py
python d:\filework\test.py --failed
```

**验收**

- 五组测试全绿；`--failed` 复核无新增失败。
- 架构护栏：`layering_baseline.json` 命中、`test_tenant_raw_sql_guard.py` 无新增违规、`test_service_style_guard.py` 无新增违规。
- G4 手工走查通过。

---

## 9. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.0 | 2026-12-09 | 初版：按规格 v1.3 §10 拆出 T1–T7，含依赖闸门 G0–G4、19 项测试矩阵映射与命令汇总 |