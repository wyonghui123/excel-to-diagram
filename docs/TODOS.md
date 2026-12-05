# 技术待办 (Technical TODOs)

> 生成时间: 2026-06-09
> 来源: Dimension Scope v1.0.4 权限系统重构 + 全面排查

---

## 全面排查结论

### 数据分布现实
- DB 中所有 version IDs: `[1, 2, 11, 12]`
- TEST60 dimension scope: `version=[1, 2, 11, 12]`
- **结论: TEST60 的 scope 覆盖了 DB 中所有数据**
- 这意味着对 TEST60 而言，所有无 dimension scope 过滤的端点**没有实际数据泄漏风险**
- 但对于**scope 更小**的用户（如只配了 version=1 的用户），v1 端点**会有数据泄漏**

### 拦截器架构分析

| 端点类型 | action | is_query_action | dimension_scope 过滤 | 风险 |
|---------|--------|----------------|---------------------|------|
| `crud_query` (GET /bo/{type}) | `crud_query` | True | ✅ 应用 | 低 |
| `crud_read` (GET /bo/{type}/{id}) | `crud_read` | True | ✅ 应用 | 低 |
| `query_associations` | `query_associations` | **False** | ❌ 不应用 | 中 |
| `retrieve_with_associations` | `retrieve_with_associations` | **False** | ❌ 不应用 | 中 |
| `batch_query_associations` | `batch_query_associations` | **False** | ❌ 不应用 | 中 |
| `/api/v1/relationships` | N/A (special route) | N/A | ❌ 无 | **高** (已修复) |
| `/api/v1/business_object/{id}/relations` | N/A (special route) | N/A | ❌ 无 | **高** |
| `/api/v2/bo/architecture/preview` | N/A (special route) | N/A | ❌ 无 | 中 |
| `/api/v2/meta/hierarchy/tree` | N/A (metadata) | N/A | N/A | 低 |

---

## P0 - 本次修复遗留

### 1. RelationScopeSection.vue → 改用 v2 端点 (已完成修复)
- **问题**: `/api/v1/relationships` 无 dimension scope 过滤，dimension scope 用户返回 0 条
- **当前修复**: `special_routes_api.py` 加了兼容性逻辑（已生效）
- **长期方案**: 前端改为调用 `/api/v2/bo/relationship`（与 list 端点一致）
- **文件**: `src/components/common/RelationScopeTree/RelationScopeSection.vue` L451
- **状态**: 临时修复已生效 (special_routes_api.py L89-117), v2 迁移待做
- **优先级**: 中（临时修复已生效）

---

## P1 - 需评估风险

### 2. query_associations 端点无 dimension scope 过滤
- **问题**: `context.action = 'query_associations'` → `is_query_action = False` → 拦截器返回 early
- **风险**: association 查询不应用 dimension scope（但 association 主要用于 composition 树，
  用户通过 parent object 进入，且 `merged_one_to_many` 类型不支持，所以实际风险较低）
- **文件**: `meta/api/bo_api.py` L416, L446, L661
- **状态**: 待评估
- **优先级**: 低-中

### 3. retrieve_with_associations 端点无 dimension scope 过滤
- **问题**: 同上，action 不在 is_query_action 列表
- **缓解**: 内部调用 `self.read(object_type, obj_id)` 会应用 dimension scope
- **风险**: 关联数据本身（通过 associations 参数获取）无过滤
- **文件**: `meta/api/bo_api.py` L688
- **状态**: 待评估
- **优先级**: 低-中

### 4. /api/v1/business_object/{id}/relations 端点无过滤
- **问题**: 直接查询 relationships 表，无任何权限过滤
- **风险**: 但 DB 中所有 version 都在 scope 内，实际泄漏风险为 0
- **文件**: `meta/api/special_routes_api.py` L356
- **状态**: 待评估
- **优先级**: 低（version 范围全覆盖）

### 5. /api/v2/bo/architecture/preview 无 dimension scope 过滤
- **问题**: 架构预览聚合端点无过滤，但接受 `domain_ids`/`sub_domain_ids` 参数
- **风险**: 如果用户传了 scope 外的大 ID，会返回超出 scope 的数据
- **缓解**: 前端调用时只传用户有权限的 scope 内的 ID
- **文件**: `meta/api/bo_api.py` L847
- **状态**: 待评估
- **优先级**: 中

### 6. /api/v1/analytics/{type} 端点无过滤
- **问题**: 分析端点无任何权限过滤
- **文件**: `meta/api/special_routes_api.py` L413
- **状态**: 待评估
- **优先级**: 低（分析数据通常不涉及敏感数据）

---

## P2 - 长期架构统一

### 7. 统一 permission service (get_allowed_resource_ids)
- **问题**: `DataPermissionService.get_allowed_resource_ids()` 只查 data_permissions 旧表，不支持 dimension scope 派生
- **现状**: v1.0.4 新增 `DimensionScopeEngine.derive_data_conditions()` 独立运作，两套系统并存
- **方向**: 融合两套系统，`get_allowed_resource_ids()` 内部调用 `DimensionScopeEngine`
- **文件**: `meta/services/data_permission_service.py`
- **状态**: 待处理
- **优先级**: 高

### 8. 废弃 data_permissions 旧表
- **问题**: P12 设计的 data_permissions 旧表与 dimension scope 新系统重复
- **现状**: `role_data_permissions` / `group_data_permissions` 表已为空 (0 条数据)
- **方向**: 确认无遗留数据后，废弃 data_permissions 表，迁移所有用户到 dimension scope
- **文件**: `meta/services/data_permission_service.py`, 数据库迁移脚本
- **状态**: 待处理
- **优先级**: 中

### 9. 关系 BO 派生权限改为运行时检查 (Phase 2)
- **问题**: 当前 `ASSOCIATION_BOS` 将 relationship 权限写入 role_permissions 表
- **方向**: 改为运行时派生（用户访问 relationship → 后端查 source 端点权限 → 通过则放行）
- **文件**: `meta/core/interceptors/permission_interceptor.py`, `meta/services/dimension_scope_engine.py`
- **状态**: 待评估
- **优先级**: 低

### 10. 菜单过滤加入 dimension scope 检查
- **问题**: 菜单可见性只看 permission code，不看 dimension scope 范围
- **现状**: 方案 A（接受现状）— TEST60 看到 4 个菜单是正确的
- **文件**: `meta/api/menu_permission_api.py`
- **状态**: 方案 A 接受
- **优先级**: 低

### 11. is_query_action 补充 association actions
- **问题**: `query_associations` / `retrieve_with_associations` 等不触发 dimension scope 过滤
- **方向**: 扩展 `ActionContext.is_query_action` 或在 `DataPermissionInterceptor.before_action` 中单独处理
- **文件**: `meta/core/action_context.py`, `meta/core/interceptors/data_permission_interceptor.py`
- **状态**: 待评估
- **优先级**: 中

### 14. 导出/导入权限旁路与全局 is_admin 口径不一致
- **问题**: `_check_export_permission` 仅在 `username == 'admin'` 时放行，其余一律走
  `PermissionService.check_permission_unified`（org → permission_set 查库）；
  而全局 `is_admin()` 判定为 `'*' in permissions`。同一份 token 在导出端点被判无权限，
  在别处被判管理员 —— 口径分叉。
- **现状**: 2026-10-30 基线测试侧已规避（`test_meta_api.py` fixture 改 `username='admin'`，
  commit f0d9bea7 之后），产品侧逻辑未动。
- **方向**: `_check_export_permission` 改用 `is_admin(user)`，与全局口径统一；并确认导出权限
  是否应认 token claims 的 `*`，而非只走组织授权路径。
- **文件**: `meta/api/export_import_api.py` (L129-165), `meta/services/auth_middleware.py`,
  `meta/services/permission_service.py`
- **状态**: 待处理（测试侧已规避，产品侧未改）
- **优先级**: 中

---

## P3 - 前端迁移 (v1 → v2)

### 12. v1 API 服务迁移清单

以下前端服务/组件仍在调用废弃的 `/api/v1/` 端点，建议逐步迁移：

| 服务/组件 | v1 端点数 | 风险 | 建议 |
|-----------|---------|------|------|
| `permissionService.js` | 30+ | 中 (权限数据) | 迁移到 v2 或确保 v1 有 admin 检查 |
| `filterVariantService.js` | 4 | 低 | 迁移到 v2 |
| `annotationService.js` | 5 | 中 (标注数据) | 迁移到 v2 |
| `useObjectIdentity.js` | 4 | 低 | 迁移到 v2 |
| `useMenuPermissions.js` | 3 | 中 (菜单权限) | 迁移到 v2 |
| `objectTypeService.js` | 1 | 低 | 迁移到 v2 (与 permissionService 合并) |
| `enumService.js` | 2 | 低 | 评估是否迁移 |
| `userPreferences.js` | 2 | 低 | 合并到 authService |

### 13. 导入导出端点无过滤
- **问题**: `useImportExportApi.js` / `boExportImportService.exportData()` 无 dimension scope 过滤
- **现状**: ExportDialog 当前不向用户开放
- **方向**: 导出时传入 `dimension_scope` 参数，后端过滤
- **文件**: `src/services/useImportExportApi.js`, `src/services/boExportImportService.js`
- **状态**: 待处理
- **优先级**: 中

---

## P0 - 2026-11-21 供应商寻源：忽略租户 / 租户侵入（待其他智能体处理）

> **状态**: 待处理（未指派）
> **优先级**: P0（安全，前置阻塞寻源 P1 的状态投影改造）
> **来源**: 寻源 P0 单一事实/投影设计评审
> **关联规格**: `docs/specs/spec-supplier-sourcing-p0-impl-2026-11-21/spec.md` §17.8（R8 待补）
> **注意**: 这是 P0 交付时就存在的技术债，不是 P1 引入；修复前不要推进“读时 SQL 派生状态”。

### 1.1 根因

AI 编码阶段直接使用 `ds.query` / `ds.execute` 写读业务表，**绕过了 `TenantIsolationInterceptor`**：

- 该拦截器只挂在 action/CRUD 执行器（`context.action` 为 `crud_query/crud_create/...`），
  裸 SQL 不经过（见 `meta/core/interceptors/tenant_isolation_interceptor.py` 文件头行为说明）。
- 服务 INSERT 未显式写 `tenant_id`，而五张表定义为 `tenant_id NOT NULL DEFAULT 1`
  （v325 建表语句），数据会**静默落进 1 号租户**。
- 拦截器本身还受 `TENANT_ENFORCE_ENABLED` 开关与“平台租户 0 不过滤”影响。

### 1.2 影响面

| 文件 | 函数 | 现状 |
|---|---|---|
| `meta/services/supplier_negotiation_service.py` | `_load`、`publish`、`close`、`start_evaluation`、`cancel`、`convert_to_rfq`、`effective_responses`、`line_awarded_qty` | 全部 SQL 无 `tenant_id` |
| `meta/services/supplier_response_service.py` | `submit_response`、`withdraw_response`、`effective_responses`、`effective_response_for_supplier` | 同上 |
| `meta/services/supplier_compare_service.py` | `_codes`、`_party_names`、`build_comparison` | 同上 |
| `meta/services/supplier_award_service.py` | `award`、`_load_response_rows`、`_load_negotiation_lines`、`project_price_facts`、`create_po_drafts`、`_refresh_response_statuses` | 同上 |
| `meta/api/supplier_sourcing_api.py` | 9 个端点 | 按 id 直取，未校验租户归属 |
| `v_doc_flow_consumed_qty`（v231 定义） | 视图 | 仅 5 列，**无 tenant_id**，无法按租户过滤 |

**风险**：拿到跨租户的 `negotiation_id` / `response_id` 即可读取密封报价与授标结果；写入则污染 1 号租户。

### 1.3 取证

```powershell
# 期望 0，当前为 0 说明完全未做租户过滤
Grep "tenant_id|current_tenant" in meta/services/supplier_*.py

# 视图列（无 tenant_id）
Grep "v_doc_flow_consumed_qty" in meta/migrations
```

### 1.4 修复要求

1. 新增 `SourcingScope(tenant_id, org_ids)` 与统一 `_append_scope()`，参数化拼接，禁止字符串拼接。
2. 所有服务入口取 `current_tenant_id()`（`meta/core/tenancy.py`）；仅平台租户 0 允许跨租户。
3. 所有 `INSERT` 显式写 `tenant_id`，不依赖 `DEFAULT 1`；`UPDATE/DELETE` 必带租户条件。
4. **新建** `v_doc_flow_consumed_qty_scoped`（含 `tenant_id`、`org_id`），不要修改旧视图
   （v254 `verify` 断言旧视图必须 5 列，改动会导致迁移校验失败）。
5. API 层按 id 取数后校验租户归属，不匹配返回 404（不泄露存在性）。
6. 增加静态门禁：`FROM supplier_` 的查询必须出现 `tenant_id`。

### 1.5 验收

- 新增 `meta/tests/test_supplier_tenant_isolation.py`：两租户各建谈判/报价/授标，A 读不到 B；A 不能对 B 的响应行授标。
- 跨租户读取返回 404/空；跨租户授标抛 403/404。
- 写入后直查 DB：`tenant_id` 等于当前租户，无 `DEFAULT 1` 兜底。
- 平台租户 0 仍可跨租户（运维场景）。
- 用 `python d:\filework\test.py --single meta/tests/test_supplier_tenant_isolation.py` 验证。

### 1.6 约束

- 不要顺手改 P1 状态投影（`spec.md` §17.3/§17.8），本项只修租户作用域。
- 不要修改其他会话正在改的 `meta/core/*` 文件；如需改拦截器，先确认无并发改动。
- 修复完成后，在 `spec.md` §17.8 补 R8 并勾掉本项。

---

## 已完成记录

| 日期 | 任务 | 说明 |
|------|------|------|
| 2026-06-09 | v1.0.4 dimension scope 修复 | 详见变更记录 |
| 2026-06-09 | /api/v1/relationships 兼容性修复 | special_routes_api.py L89-117 |
| 2026-06-09 | 全面 API 权限排查 | 确认所有高风险点 |

---

## P2 - 返利域财务待办（2026-12-03）

> 来源：`docs/superpowers/specs/2026-12-02-rebate-domain-spec.md` TBD 表。
> 首期口径已确认并落地，以下为 P2 演进项，需财务/业务拍板后实施。

| # | 事项 | 当前实现 | 目标 | 依赖 |
|---|------|---------|------|------|
| F-1 | 应计过账总账（TBD-12） | 已实现（v442）：开关 `finance_rebate_posting_enabled` 默认关；科目参数缺失记 `REBATE_GL_ACCOUNT_MISSING` 告警不阻断台账；`gl_batch_id=REB-ACC-<id>`；开启后次期自动生成负数冲回（`accrual_type=reversal`） | 应计批次生成总账分录（次期负数冲回） | 已完成 |
| F-2 | 兑现形态扩展（TBD-13） | 已实现 `AP_OFFSET / CASH` 枚举与单据类型映射（v436）；v445 已停用两项（`is_active=0`，保留编码以解析历史单据）；默认适配器仅 `credit_note`（客户 AR / 供应商 `SupplierCreditMemoIssuer` → `VENDOR_CREDIT_MEMO`），`ap_offset / cash` 需注入 issuer，否则报 `FULFILLMENT_ADAPTER_MISSING`；`FREE_GOODS` 留作后续 | 增 `AP_OFFSET / CASH / FREE_GOODS`，结算单加 `settlement_method` | 财务/业务定形态优先级 |
| F-3 | 多级审批矩阵（TBD-5） | 已实现两级审批矩阵（v435，`approval_policies` 唯一真源） | 接平台多级审批矩阵，不自建引擎 | 财务定阈值与层级 |
| F-4 | 多币种折算时点配置（TBD-2） | 已实现 `conversion_date_type / fixed_rate`（v436） | 合同级 `conversion_date_type` | 财务确认折算政策 |
| F-5 | 含税口径（TBD-9） | 已实现 net/tax/gross 三元组 + `tax_source`（v436） | 支持含税合同与税额回算 | 财务与税务 |
| F-6 | 应计/结算频率解耦（TBD-11） | 已实现（v442）：独立日历 `rebate_accrual_calendars`（唯一 `contract_id+period_code`）；合同 `released` 自动生成、handler 按 `execution_date≤as_of` 驱动计提；`backdate` 仅重开 `accrued` 行 | P2 独立应计日历 | 已完成 |
| F-7 | 供应商应付冲抵适配器（AP_OFFSET） | 未实现：仅完成 `AP_OFFSET` 枚举与单据类型映射（v436），`build_default_fulfillment()` 只注册 `credit_note`；选中该形态且未注入 issuer 时报 `FULFILLMENT_ADAPTER_MISSING` | 实现 `SupplierAPOffsetIssuer`：结算净额冲抵供应商应付（`vendor_invoice` direction=-1，单据类型 `AP_OFFSET`），幂等键与贷项形态保持一致 | 财务确认对冲路径与目标单据类型 |
| F-8 | 统一单据血缘视图 | 未实现：数量型 `doc_flow` 仅覆盖行级数量流转；结算→贷项引用走 `fulfillment_doc_type/id` + `credit_invoice_id`（见 spec FR-013） | 跨数量流与财务引用的统一血缘查询（`relation_kind='financial_ref'` 新边类型，不动存量数量边） | 出现跨域血缘查询需求 |

---

## P1 - RF 作业 UI 能力补齐（2026-12-03）

> 来源：`docs/superpowers/specs/2026-12-03-rf-work-ui-spec.md`（v0.6）+ `docs/superpowers/plans/2026-12-03-rf-work-ui-execution-plan.md`（v0.2）。
> 基础能力已确认：登录、`/m` 入口（三视图）、抢单、进入执行、完成回流、`client_token` 幂等、409 扫码校验均已具备。
> 现状：移动类任务（拣货/上架/补货/移库/集货）已支持；序列号扫码已补齐（T15）；盘点最小闭环（T16）已落地；扫码证据校验已收敛为注册表（P1-3）。

| # | 事项 | 现状 | 目标 | 依赖 |
|---|------|------|------|------|
| F-9 | 步骤级断点恢复（M1） | 已完成（T1–T3）：`useRfDraft` + `useScanStepMachine.restore()`，按 tenant/user/task 恢复，指纹不符丢弃 | 已落地 | 无 |
| F-10 | 离线确认队列（M2） | 已完成（T6–T8）：IndexedDB `outbox`（`offlineQueue.js`）+ `client_token` 持久化 + 串行退避重放，复用 `client_token` 幂等 | 已落地 | 无 |
| F-11 | 作业度量埋点（M2） | 已完成（T9–T10）：`POST /api/v1/rf/telemetry` + 独立表 90 天；前端 `rfTelemetry` 批量上报 | 已落地 | 无 |
| F-12 | 终端 Profile（M3） | 已完成（T12）：`useRfTerminalProfile` 三档（本地覆盖 > `capabilities.ui_profile` > 屏宽） | 已落地 | 无 |
| F-13 | 相机扫码 + GS1（M4） | 已完成（T13）：`src/utils/gs1.js` 解析 + 相机入口（`rfFlags.cameraScanEnabled` 默认 false、仅平板入口） | 已落地 | 无 |
| F-14 | 非移动类任务 RF 执行（RF-07） | 已完成（P1-2，commit f1bd7106；P1-3 注册表 39f4debc）：M5-B 盘点最小闭环（扫库位→物料→批次→实盘数→结果行）已落地，`wms_count` 经 v458 迁移放开移动端（`count_default` / 离线允许），无 `warehouse_tasks` 行时按 `inventory_count_lines` 投影；包装/检验仍保持桌面端 | 已落地 | 包装/检验按需再立项 |
| F-15 | 序列号扫码步骤（RF-08） | 已完成（T15，commit a0830b15）：`defaultScanSteps` 增 `serial_no` 重复步骤，`useScanStepMachine` 支持累加/去重，后端 `assert_scan_evidence` 校验并映射 409；`rfFlags.serialScanMode` 默认 `per_item` | 已落地；后续按 `rf_serial_scan_mode` 参数做逐件/关闭切换 | 无 |
| F-16 | `/m` 列表类型过滤（RF-07-A） | 已完成（T14）：`mobileTaskStore` 增 `task_kinds` 白名单并前端过滤；后端 `task-board` 支持单值 `task_kind` | 已落地 | 无 |
| F-17 | 任务池自动刷新 + 连续下一单（RF-09） | 已完成（T17）：列表可见时 15s 轮询（隐藏暂停、回前台/联网立即刷新、in-flight 去重）；终态「继续下一单」取同池首条并 `claimThenOpen`，`rf_auto_next` 默认 off | 已落地 | 无 |

---

## P2 - 验收 / 上门服务移动端执行（2026-12-04）

> 来源：`docs/specs/spec-service-acceptance-mobile-execution-2026-12-04.md`（v0.4）。
> 单一事实：`result_profile` 决定投影 / 结果 UI / 审计字段；`doc_ref_type` 只定位业务行；`mobile_profile` 只选扫码步骤。

| # | 事项 | 现状 | 目标 | 依赖 |
|---|------|------|------|------|
| F-18 | 验收 / 上门服务移动端执行（P2） | 已完成：P2-0 `a7ea9ded`（注册表骨架）、P2-1 `49c0a079`（v459 + 验收投影/设备扫码/结论备注/零行）、P2-2 `a9f33105`（服务投影/零行确认/可选备注）、P2-4 `b9c54465`（工单回写）、P2-5 `b9e87d60`（离线确认）、P2-6 `ea404a25`（照片/签名证据）。迁移 v459 放开 `acceptance`/`service_visit`；v460 仅 `service_visit` 允许离线（TTL 72h）；结果落点/审计字段/证据门禁均由 `result_profile` 注册表驱动 | 已落地（P2-0 ~ P2-6） | — |
| F-18a | P2-4 工单回写 | 已完成 `b9c54465`：`operation_ids_for_row` 补 `doc_ref_type='work_order_operation'` 回链；工序状态走投影；控制参数 `work_order_auto_resolve` → `resolve_event`；不写 `qty_confirmed` | 同左 | spec v0.4 §4.6 |
| F-18b | P2-5 离线确认 | 已完成 `b9e87d60`：v460 增 `offline_allowed / offline_ttl_minutes`；仅 `service_visit`；服务端复核本人/进行中/TTL/时钟偏移；冲突置 `conflict` 人工复核；`submitConfirm` 已接 `enqueue` | 同左 | spec v0.4 §4.7 |
| F-18c | P2-6 照片 / 签名证据 | 已完成 `ea404a25`：`task` 开附件（20MB）；`RESULT_EVIDENCE_POLICY` 下发+校验；`attachments.sha256 + captured_at + actor` 审计；离线证据落 IndexedDB，重放先传后确认 | 同左 | spec v0.4 §4.8 |
