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

---

## P1 - 零售主线待办（2026-12-15）

> 来源：R5 实现复核（commit `9a781a4c`，spec `spec-retail-module-scope-2026-12-13.md` §4.4.7 / §12.7.13）+ 头部产品对标 + R1–R6 主线审计。

| # | 事项 | 现状 | 目标 | 依赖 |
|---|------|------|------|------|
| R-1 | 退款事实与平台统一支付域（L1）衔接 | R5 退款落 `retail_payments(direction='out', retail_return_id, original_payment_id)`；本仓尚无 L1 `credit_note` / `refund_execution` 表与服务（`sales_order_refund_service` 仅以 hook `refund.l1_port` 预留） | 明确 `retail_payments` 是 L1 支付域在门店侧的账本 / 适配器；L1 落地后零售退款转发或对账同步，避免双账 | 平台 L1 支付域方案拍板 |
| R-2 | 退货「实收 / 检验」两步 | R5 单步：录单 → 按行 `inventory_disposition` 过账；`retail_return_lines` 无实收 / 拒收列 | **D-R97 已裁定：不新增退货行列**；实收 / 拒收 / 检验真源 = `receipt_lines`（`delivery_lines.arrived_qty/rejected_qty/rejection_*`），如需两步走 `receipts` 到货 / 检验流程，退货侧只读投影 | 门店业务确认是否需要待检区（实现走 D-R91 写锚点） |
| R-3 | R5 开放项（二期评估） | spec §12.7.13 J 列 4 项；v0.25 已裁定 3 项：退款执行 / 重试状态不落 `retail_payments`（D-R95，归 L1 支付域或 `tasks`）、线上单口径见 D-R98（R-7）、税务红冲属发票域（零售只出交易 / 退货事实）；会员反查转 R-14、一退多新单转 R-15 | 仅剩税务红冲对接方案待评估；不阻塞现行 R5 | 财务 / 发票域确认 |
| R-4 | POS 集成契约与 OpenAPI 漂移 | `docs/api/retail-pos-openapi-draft.yaml` 仅 R0 五路径，`/retail/price-eval` 与已实现 `GET /retail/prices` 不一致；缺 `GET /stores/{id}`、`GET /returns/returnable-lines`、`POST /returns/{id}/post|reverse`、`GET /returns/{id}` 与日结 5 端点（create / reconcile / close / get / payments） | **D-R96**：以 `retail_api.py` 注册路由为唯一真源，同步 OpenAPI 草稿 + spec §6.1，并加漂移门禁测试（文档路径必须在路由中存在、实现端点必须登记） | 无（R4–R6 已实现） |
| R-5 | 零售端到端 E2E 缺失 | spec §12.5 要求「开班 → 交易 → 支付 → 盲关 → 日结」E2E，`tests/e2e/` 无 retail 用例；R5 退货过账 / 冲正也无 E2E | 补一条端到端用例（含多支付 + 退货） | 测试环境 / 端口槽位 |
| R-6 | R6 多钱箱场景待放开 | `store_day_closes` 按 D-R61 阻断「每 closed 班次恰一条钱箱记录」；`cash_drawer_sessions` 允许多次开关但 `opening_float` 均取 `start_amount`，多箱会重复扣备用金 | 业务确认需多箱时，按 spec §12.7.11 注改 R1.5：后一箱 `opening_float = 前一箱 closing_count` 后放开阻断 | 业务确认 |
| R-7 | 线上单退货引用口径 | spec §7.1 R5 行要求「R5 开工前定」；现实现只引用 `retail_transaction_lines` | **D-R98 已冻结**：已生成 `retail_transaction`（`channel='online_pickup'`）的退货统一引用原交易行；未生成交易前的线上单退货走 `sales_order` 退货链；`retail_returns(_lines)` 不加 `sales_order_line_id`，跨域用 `external_order_ref` 追溯 | 待补一条线上 pickup 退货断言（产品知会即可） |
| R-8 | R4–R6 声明契约测试缺位 | `test_retail_declarations.py` 只覆盖 R1 与 promotions（R3.1）；R4/R5/R6 的 `actions[] == action_runtime[]`、权限前缀 `retail:*` 无专门断言（仅全局 `declaration_gate` 兜底） | 改元数据遍历式：扫描全部零售域 YAML（`retail_*` / `store_*` / `promotions`）自动断言动作 / 运行时 / 守卫 / 权限，禁止手写表名清单 | 无（低优先级） |
| R-9 | **P0** 处置过账绕过元数据写锚点 | `retail_return_posting.py` L101-114 直接 `insert('receipts'/'receipt_lines')`、L202/L204 直接 `update(..., 'reversed')`；二者是只读视图（`write_anchor: purchase_receipt_delivery(_line)`），真实库不可写；`inventory_issues` 也绕过 `InventoryIssueService`，直接改状态与红字单口径冲突；单测 L67/L72 自建物理表假绿 | 按 **D-R91** 改走 `ReceiptService` / `InventoryIssueService`；为 `retail_return` 登记合法来源通道并同步 `receipts`/`receipt_lines` 视图过滤；测试夹具改真实 schema（禁止伪表） | 需确认平台收 / 发服务准入（`delivery.doc_type` / `source_doc_type`） |
| R-10 | **P0** 目标库存状态编码在 remark | `retail_return_posting.py` L93-95 / L140 将 `disposition`、`stock_status` 写入 `remark` 文本；`delivery_line` 无结构化目标库存状态 | 按 **D-R92** 在元数据增加结构化字段（目标库存状态 / 处置），下游过账按字段消费，禁止解析 remark | 随 R-9 一并改 |
| R-11 | **P0** 多行退货幂等按表头去重丢行 | docstring 称键含 `source_line_id`，`_find_doc` 仅按 `(source_doc_type, source_doc_id)`；同处置第 2 行被 `duplicate=True` 吞掉；与 `inventory_issue`「一单多行」约束冲突 | 按 **D-R93**：表头唯一 + 明细按 `source_line_id` 幂等；同处置合并多行、不同目标状态分单；补多行（≥2 同处置 + 混合处置）过账测试 | 随 R-9 一并改 |
| R-12 | **P0** 超窗判定双实现双时钟 | 视图 `v_retail_returnable_lines.window_ok` 用 UTC `julianday('now')`（v575 L342）；`create_return` V5 用本地 `date.today()`（`retail_return_service.py` L960-974）；跨零点时段展示与判定可分歧，回填 / 离线按今天而非营业日 | 按 **D-R94** 收敛为唯一判定（营业日 `business_date` + 门店时区 / 日切），投影与创建 / 审批共用 | 无（P0 可并行） |
| R-13 | **P1** 退款状态 `reversed` 死枚举与双语义 | `retail_payments.status` 含 `registered/reversed`，但反冲由冲正退货单负额 `out` 行表达，无代码写 `reversed`；视图 / 日结只认 `registered` | 按 **D-R95** 保留补偿式（负额行），清理或注明 `reversed` 不用于支付行；L1 落地时执行状态归 L1 / `tasks` | 无 |
| R-14 | **P2** 会员反查缺索引与查询端点 | `member_ref` 在 `retail_transactions.yaml` 声明且可搜索，但 v568 无索引、无按会员列交易的只读端点 | 补 `ix_retail_transaction_member`（或与门店 / 日期组合索引）+ 只读查询端点（复用元数据搜索），不往退货表冗余会员列 | 无（低优先级） |
| R-15 | **P2** 换货 1:1 元数据锁定 | `exchange_transaction_id` + `uq_retail_return_exchange_txn` 唯一索引 + 服务冲突校验三处一致锁定 1:1 | 按 **D-R99** 维持 1:1；若业务要一退多新单，新建关联表（每个新交易行最多引用一次），不改头 / 行多值 | 产品确认 |

> 状态（v0.26，2026-12-15）：**R-9 / R-10 / R-11 / R-12 已修复并验证**（迁移 `v576__retail_return_inventory_align.py` + `retail_return_posting.py` + `retail_return_service.py`；测试 `test_retail_return_service.py` 30、`test_v576_retail_return_inventory_align.py` 2、R5 API 5 / 守卫 7 / 枚举 37、R6 日结 18 全绿；详见 spec §12.7.14 D）。
>
> 状态（v0.27，2026-12-15）：**R-4 / R-5 / R-7 / R-8 / R-13 / R-14 已完成并验证**——R-4 OpenAPI 重写 + `test_retail_api_contract.py` 漂移门禁；R-5 `test_retail_full_flow_e2e.py` 全链路 E2E（顺带修复 R6 日结两处 `float/Decimal` 混算）；R-7 线上 pickup 退货断言；R-8 `test_retail_declarations.py` 元数据遍历式；R-13 `status` 注明 `reversed` 预留；R-14 索引 `ix_retail_transaction_member`（v577）+ `GET /retail/transactions?member_ref=`。**无需业务决策项已清零**，剩余仅需决策项：R-1 / R-2 / R-3 / R-6 / R-15。
>
> 研究结论（2026-12-15，头部产品对标，已冻结）：
> - **R-1 / R-3 → 转入「零售 × 财务」联合待办**：退款执行/清分与红冲发票分别属 L1 支付域与发票/税务域；零售只登记事实与引用（`retail_payments(out)`、`retail_returns`），待财务域定义 `credit_note/refund_execution`、红冲发票接口后做适配；联合契约点 = 状态归属/回写、支付流水映射、贷项&红字发票引用键、对账口径。
> - **R-2 → 关闭（默认单步）**：纯 POS 头部均单步处置；R5 已有 `restock/repair→receipt(inspection)/scrap→issue(blocked)`；仅出现「门店待检区/集中质检」触发条件时走 `receipt_lines` 到货/拒收链路，不新增退货行列。
> - **R-6 → 延后（条件触发）**：Oracle Xstore 支持单台双钱箱，D365 每硬件配置 2 钱箱/共享钱箱，Shopify 2026 现金管理转向「钱箱为中心、多设备共享」。触发条件：共享收银台 / 双钱箱 / 多设备共用一个钱箱；届时将钱箱实体从班次解耦（首箱取 `start_amount`，后续继承上一箱 `closing_count`，R6 改按钱箱校验）。
> - **R-15 → 关闭**：头部主流 1:1（Shopify / SAP ARM / D365 一退换生成一张新单；Square / Lightspeed 同车结算）；一对多由多次部分退货各自 1:1 实现（Oracle OMS），维持 D-R99。
>
> 逆向 / 异常处理研究缺口（2026-12-15，待排期）：
> - **R-16（P1）退货冲正非原子 + 已过账库存单无法冲销**：`reverse_return` 先提交「原单→reversed + 冲正单 approved」，再调 `post_return`；`reverse_disposition._cancel_doc` 对非草稿库存单据（已 posted/issued）抛原生 `ValueError` → API 未捕获（500），且原单已 reversed、冲正单停在 approved，重试 `reverse` 命中 `RETAIL_RETURN_REVERSAL_CONFLICT` 卡死。建议：建单+过账同一事务或失败补偿；`_cancel_doc` 转 `RetailError` 409 稳定码；已过账库存单据走库存域冲销/明确阻断流程；`reverse` 幂等重放（已有冲正单且 posted 直接回放，approved 续过账）。
> - **R-17（P1）敏感动作审计未闭环（D-R18 / D-R22）**：POS API 直调服务，`retail_api.py` 与 retail/store 服务均无 `audit_log` 写入；手工改价、作废/冲正、手工开钱箱、无原单/跨店退货、盲关后补录等缺「谁/何时/哪台设备/原值→新值」四要素审计。建议：API 统一审计装饰器/复用 `action_audit`，敏感动作补审计断言。
> - **R-18（P1）离线差额调整（D-R30 / §6.1-5）未实现**：交易无 `is_offline` 标记，`submit/sync` 不重算服务端价、不落 `source='adjustment'` 折扣行/待确认任务；仅 R5 退货有 `is_offline` 且强制审批。建议：补交易离线标记 + 恢复时价差校验（成交价权威、差额落 adjustment + task），跑「断网→改价→恢复」验收。
> - **R-19（P1/P2）自动待审退货未进审批中心任务**：`create_return` 命中审批直接写 `pending_approval`（不建 `ApprovalTaskService` 任务）；`submit_approval` 对 pending 早退 `task_id=None`，审批任务只在 draft→pending 路径创建；`approve/reject` 不关闭任务。建议：建单需审时同步建审批任务，approve/reject 关闭任务。
> - **R-20（P2）日结后调整仅有任务、无结构化调整凭证**：R4 `late_settlement` 与 R5 `adjustment` 均只建 `tasks`；D-R20/§6.1-7 要求「调整凭证 + 待办任务」，与 R6「不新建凭证表/不生成总账分录」（D-R62/D-R64）存在张力；建议与 R-1 财务域一并裁决调整凭证承载。
> - **R-21（P2）错误分类/HTTP 契约未统一**：API 响应无 `error_class`（VALIDATION/CONFLICT/TRANSIENT/AUTH）；`_txn_status`/`_return_status` 各自映射、无 503 `TRANSIENT`，原生异常可能 500；建议统一错误包与状态映射并补契约测试。
> - **R-22（P2）作废时未 issued 库存出库单未清理**：`retail_posting.reverse_transaction` 对非 issued 出库单直接 `skipped=True`（视为无需冲正），若过账停在 draft/submitted/approved，作废后残留库存单据；建议取消/关闭未 issued 草稿单或明确留痕。
> - **R-23（P2，归 R-1 财务协同）退款执行失败/重试无状态**：`retail_payments(out)` 过账即写 `registered`，无外部退款失败/重试/挂账状态与任务；现金/日结按已退处理，实际退款失败不可见；随 L1 支付域统一。
>
> 以上 R-16…R-23 已在 spec §12.7.15（v0.28）细化为 **D-R100–D-R108** + 6 条流程 + 验收映射 + 实施顺序：P1 第一批 R-16/R-17/R-19 → 第二批 R-18（迁移预留 `v578`）/R-21 → 第三批 R-22 与随 R-1 财务域的 R-20/R-23。
>
> 实现方案与任务已按 SSOT × 元数据模型审视细化（spec §12.7.16，v0.29）：
> - **单一事实源约束**：错误映射集中 `retail_common.ERROR_CLASS_HTTP` 单入口；审计复用平台 `audit_logs`/`write_business_audit`（不直接 INSERT、不建零售审计表）；幂等复用平台 `meta.core.idempotency` + `task_idempotency`（不建新表）；离线白名单/阈值/时长走控制参数单一清单；折扣新增 `affects_total` 备忘标记（价差 adjustment 行不参与三账）；审批复用 `ApprovalTaskService` + `approval_request_id`（不新增字段）；库存冲正只走 `ReceiptService`/`InventoryIssueService`；任务抽 `retail_tasks.ensure_task`；退款执行状态归 L1。
> - **T1（P1，R-16，已完成）** 退货冲正原子化 + 库存领域反向（`ReceiptService`/`InventoryIssueService`，409 稳定码，回滚/幂等/续过账）——验证：`test_retail_return_service.py` 新增回滚/续过账/领域 reverse 用例、`test_retail_return_api.py` 409 非 500、`test_retail_full_flow_e2e.py` 冲正回滚+成功路径
> - **T2（P1，R-17，已完成）** 敏感动作审计四要素（`retail_audit.py` 薄封装 + 覆盖清单 + 审计测试）——验证：`test_retail_audit.py`（固定 `extra_data` 键、退货全生命周期、审计失败不影响业务、交易手工改价/折扣审计）
> - **T3（P1，R-19，已完成）** 退货审批任务闭环（create_return 同事务建任务 + `approval_request_id` + approve/reject 关任务）——验证：`test_retail_return_approval.py`（建单建任务/origin_key/幂等提交/approve-reject 关任务/失败回滚/免审不建任务）
> - **T4（P1，R-18）** 离线标记/白名单/价差 + 迁移 `v578`（`retail_transactions.is_offline`、`retail_transaction_discounts.affects_total`、4 个参数）
> - **T5（P1，R-21）** 统一错误分类契约（`error_class/retryable` + 单一错误响应，删两套端点映射）
> - **T6（P1，D-R108）** 幂等键统一（复用平台 `idempotency`/`task_idempotency` 装饰器 + `retail.require_idempotency_key` 灰度）
> - **T7（P2，R-22）** 交易作废库存草稿单清理（4 状态映射 + `stock_docs` 回执）
> - **T8（P2，R-20/R-23，随 R-1）** 调整任务契约 + 退款失败投影/stub 入口
> - 实施顺序：P1-1 T1+T2+T3（无迁移）→ P1-2 T4+T5+T6（仅 T4 迁移 `v578`）→ P2 T7+T8；每批独立提交，门禁+回归按 spec §12.7.16 D。

---

## P1 - B2C 电商模块研究（2026-12-15）

> 研究稿：`docs/specs/research-b2c-ecommerce-module-2026-12-15.md`（v0.2：v0.1 通用 B2C + **§11 全部在第三方电商平台售卖的收缩方案**；未冻结 D-E1…D-E12 / D-E13…D-E20）。

| # | 结论/事项 | 说明 | 状态/下一步 |
|---|---|---|---|
| E-0 | B2C 电商定位 | 独立 `domain=ecommerce`（渠道交易域），不是零售购物车插件、不是 OMS 履约子系统；订单/库存/履约/退货/财务事实复用平台既有对象 | 已形成研究结论 |
| E-1 | 平台可复用底座 | `sales_orders(channel=ecommerce + order_source/source_order_no 幂等)`、item 主数据（items/变体/类目/属性/条码）、`rate_table/pricing_determination`、`promotions*`（已有 channel/7 规则类型）、`inventory_*`、OMS/履约、集成模块（连接/投递/staging/task_runs）、tasks/approval/audit/PII | 已盘清 |
| E-2 | 核心缺口 | 渠道店铺与授权、渠道货品发布映射、购物车/结算、优惠券与订单级促销分摊（不要建第二套引擎）、渠道订单扩展/售后同步、在线支付/退款编排（与 L1 联合）、B2C 会员/积分/储值（与 B2B CRM 分离） | v0.1 通用缺口（平台模式已收缩，见 E-6/E-11） |
| E-3 | 建议切口 | 先做「B2C 交易中台 + 渠道接入 API」；不做自研前端装修/CMS/支付通道/清结算/推荐/客服 IM/第二套库存订单 | 待评审冻结 D-E1…D-E12 |
| E-4 | 分期建议 | E0 裁决 → E1 自营交易最小闭环（店铺/渠道货品/购物车/结算/下单/支付适配/预占/履约入口）→ E2 券+会员 → E3 第三方平台接入 → E4 售后/财务对账/储值 → E5 内容/私域扩展 | v0.1 通用分期（平台模式按 E-11 P0–P3） |
| E-5 | 关键待裁决 | v0.1 Q1–Q10（前端/支付/会员/渠道优先级/促销归属等） | 需产品/财务/销售域共同拍板 |
| E-6 | **场景收窄（v0.2 §11）** | 若全部在第三方平台售卖：砍掉自营前端/购物车/结算/支付网关/平台会员/平台券/内容；模块收缩为「平台电商订单中台 / 电商 ERP 接入层」，新表从 15–18 张降至核心 6–9 张（channel_shop / inbound_event / order_raw / order_ext / listing / processing_rule / after_sale / delivery_restriction / settlement_bill） | 已形成研究结论（§11） |
| E-7 | 平台模式头部对照 | 国内：聚水潭/旺店通/万里牛/管易云·吉客云/快麦/跨境 ERP；海外：Linnworks/ChannelAdvisor/Shopify Marketplace Connect/Salesforce OMS；平台标准：淘宝奇门+聚石塔 RDS、京东沧海/数据推送、抖店服务商、拼多多、微信小程序发货信息管理 | 10 条共性见 §11.3 |
| E-8 | 平台模式核心能力结论 | ①原始平台单 vs 系统销售单分层（`channel_order_raw` staging，数量账只在 `sales_orders`）；②平台状态与内部状态分离配置化；③审单/拦截/拆合单/赠品/路由统一规则引擎（`order_processing_rule`）；④共享库存池+缓冲/阈值下架/配额防超卖；⑤拆合单落履约行/包裹血缘不改订单行；⑥售后池+策略+退货/入库/退款/拦截闭环；⑦电子面单/快递路由/停发/时效合规；⑧平台账单对账与订单/SKU利润为一等公民 | 待冻结 D-E13…D-E20 |
| E-9 | 平台模式分期 | P0 单平台纵向闭环（授权+原始单+映射+转 sales_orders+地址 PII+错误任务）→ P1 审单/拦截/拆合单/库存同步/电子面单/停发/轨迹预警 → P2 售后闭环+平台账单对账+利润 → P3 多平台复制/3PL/跨境/私域 | 已细化任务卡（见 E-11 §7） |
| E-10 | 平台模式待裁决 | Q1 首平台/峰值；Q2 自研 vs 服务商/聚石塔/奇门；Q3 库存池/缓冲/配额；Q4 仓/门店/3PL/面单/优选；Q5 售后策略/退款拦截；Q6 对账深度/利润/凭证；Q7 会员客服评价是否不做；Q8 商品映射 vs 刊登；Q9 跨境；Q10 PII/原始报文留存 | 需产品/平台/财务/运营共同拍板（spec §9 已给默认值） |
| E-11 | Spec 细化 | `docs/specs/spec-b2c-ecommerce-module-scope-2026-12-15.md`（**v0.5**，平台售卖模式）：9 张新表字段级契约（`channel_shop`/`channel_inbound_event`/`channel_order_raw`/`channel_order_ext`/`channel_listing`/`delivery_restriction`/`channel_after_sale`/`channel_settlement_bill(_line)`）、状态映射白名单、规则扩展契约（复用全渠道 `order_processing_rule`/`rule_hit_log`）、库存同步防超卖公式、面单/发货回传、售后闭环、账单对账、适配 SPI/API/事件/错误码、权限 PII 审计、P0–P3 任务卡与 DoD、Q1–Q10 默认验收；v0.2 对齐、v0.3 头部缺口、v0.4 单一事实审视（§2.12）、**v0.5 元数据模型驱动审视与实现方案（§11：YAML 落点/枚举/触发器/迁移重排 P0=v581/P1=v583/P2=v585/任务卡文件清单）** | 待评审冻结（D-E13…D-E20、Q1–Q10 默认值）；迁移分配以 §11.2 为准（P0=v581 早于全渠道 O4=v586） |
| E-12 | 头部产品补充研究 | `docs/specs/research-omnichannel-b2c-benchmark-gap-2026-12-15.md`（v0.1）：对照头部产品识别 12 项规格缺口（承诺重算/短拣替代、BOPIS 时段 curbside、RMA 退货物流举证、承运商能力、揽收超时虚假发货、发票上传、隐私号续期、客服操作矩阵、会员归属门店、预售、黑名单/改价），高/中优先已按 v0.3 回写两份 spec（不新增表，复用 `delivery_slot`/`carrier_capability`） | 待评审确认；黑名单/改价等列范围外/P3 |

> 下一步：评审冻结 `spec-b2c-ecommerce-module-scope-2026-12-15.md`（v0.1 平台售卖模式）的 D-E13…D-E20 与 §9 Q1–Q10 默认值；按 §7.1 P0-0 选定 1 个主销平台/试点店铺/资质形态/仓配面单组合，随后 P0（`v584` 五表 + 适配 SPI 骨架 + 入站收件箱/原始单/映射转 `sales_orders`）开发；与全渠道 spec 对齐规则白名单（`order_processing_rule` 归全渠道）、`omni_atp_service` 库存上报与售后策略/账单财务口径。

---

## P1 - 全渠道（Omnichannel / Unified Commerce）研究（2026-12-15）

> 研究稿：`docs/specs/research-omnichannel-retail-2026-12-15.md`（v0.1：统一库存/ATP · 门店履约 · 通退通换 · 会员 OneID · 结算与治理；未冻结 D-O1…D-O15）。

| # | 结论/事项 | 说明 | 状态/下一步 |
|---|---|---|---|
| O-0 | 定位 | 全渠道不是新交易系统，是跨域能力层：策略配置 + 编排 + 读模型；不建 omni_orders/omni_inventory/omni_member 第二套事实 | 已形成研究结论 |
| O-1 | 平台已有底座 | 零售 R1–R6；OMS 统一架构（BOPIS/门店发货/BORIS G8/配额 G5/换货 G7/G1–G10/T23–T30）；`fulfillment_pickup`；`inventory_reservation/lock/allocation_rules/quota_ledger`；`cases`/`service_request`/`holds`/`tasks`/`approval`；集成模块 | 已盘清 |
| O-2 | 核心缺口（8 块） | ①门店履约档案与产能；②ATP/四层库存策略（展示锁/缓冲/配额/软硬锁/离线优先/校准）；③门店履约作业与任务；④BORIS/通退通换策略与两条退货链编排；⑤会员 OneID/权益（无 C 端会员域）；⑥结算/业绩归属/分账；⑦离线 POS（retail T4 v578 未落地）；⑧即时零售/O2O 适配 + 统一视图/KPI/客服 | 已细化 spec（见 O-9） |
| O-3 | 头部对照 | 国际：Shopify（Unified Commerce/POS/Store Fulfillment/BOPIS）、Salesforce（Commerce+OMS+OCI 统一库存/档案）、Manhattan Active Omni（ActiveOrder/ActiveStore）、Oracle（Xstore+OROMS 订单主记录/60+旅程）、Dynamics 365 Commerce（跨法人内部订单/门店履约）、OneStock BORIS；国内：有赞连锁八大通/全渠道会员通、微盟、万里牛（四层库存/软硬锁/五维路由/三类门店履约/五类防超卖/分润）、旺店通一盘货、美团牵牛花/思迅聚合外卖；研究：McKinsey 跨渠道库存池、TU/e BOPS/BORS 换货留存 | 10 条收敛见 §2.4 |
| O-4 | 一盘货操作口径 | 四层库存解耦（实物在架→展示/物理锁→渠道专属配额→ATP）+ 动态安全缓冲 + 软锁/硬锁 + 离线 POS 物理成交优先（时间戳仲裁）+ 盘点校准；门店履约需「ATP/承诺 + 路由 + 门店作业」三件套 | 待冻结 D-O3/D-O4/D-O5 |
| O-5 | 售后口径 | BORIS（线上买门店退）优先（TU/e 证明提升换货/留存）；`cases`/服务请求做售后入口与仲裁记录；执行复用销售退货/`retail_returns`/库存回补/退款；按原渠道退款路径策略化，不强并退货表；换货=退货+替换单（G7） | 待冻结 D-O6/D-O7 |
| O-6 | 会员/结算/离线 | 会员 OneID：官方渠道+手机号/unionid 归并，单点积分等级账本，平台能力矩阵，储值二期；结算/业绩归属归财务域+规则配置（平台佣金/门店归属/导购/加盟内部结算/配送费补贴）；离线 POS 先交付 retail T4 | 待冻结 D-O8/D-O10/D-O11/D-O13 |
| O-7 | 分期建议 | O0 裁决试点 → O1 门店档案+共享库存/ATP → O2 门店履约（ship-from-store+BOPIS）→ O3 BORIS 售后 → O4 会员 OneID+统一视图/客服 → O5 结算/业绩归属/对账 → O6 即时零售/BISRO/离线深化/预测补货 | 推荐 1 区域+1–2 直营门店先试点 |
| O-8 | 待裁决 Q1–Q12 | 场景与门店角色/共享范围/履约旅程优先级/即时零售是否做/BORIS 规则/会员渠道与归并键/价格一致性/结算归属/离线 POS/数据权限/统一视图客服/试点 KPI | 需业务/财务/门店/平台方共同拍板 |
| O-9 | Spec 细化 | `docs/specs/spec-omnichannel-module-scope-2026-12-15.md`（**v0.5**）：11 张新表字段级契约（`location_fulfillment_profile`/`inventory_policy`/`order_processing_rule`+`rule_hit_log` + 会员 7 表）、状态机与 6 条旅程、四层库存/ATP 公式与 5 维路由、锁生命周期/离线仲裁、售后策略、规则 DSL、权限/PII/审计矩阵、API/事件/错误码、O0–O6 任务卡与 DoD、Q1–Q12 默认验收；v0.2 对齐、v0.3 头部缺口、v0.4 单一事实审视（§1.6）、**v0.5 元数据模型驱动审视与实现方案（§11：YAML 落点/枚举/部分唯一索引/只追加触发器/迁移重排 O1=v580 O2=v582 O3=v584 O4=v586/任务卡文件清单）** | 待评审冻结（D-O1…D-O15、Q1–Q12 默认值）；迁移分配以 §11.2 为准（O4=v586 晚于 B2C P0=v581；retail T4 v578 已过期需另占） |
| O-10 | 头部产品补充研究 | 共享 `docs/specs/research-omnichannel-b2c-benchmark-gap-2026-12-15.md`（v0.1）：12 项缺口与回写映射；高/中优先已回写本 spec v0.3 | 待评审确认；范围外项（评价/客服 IM/跨境等）保持不做 |

> 下一步：评审冻结 `spec-omnichannel-module-scope-2026-12-15.md`（v0.1）的 D-O1…D-O15 与 §9 Q1–Q12 默认值，按 O0 确认试点区域/1–2 直营门店/履约旅程/售后旅程/KPI 基线；随后 O1（`v580` 四表 + 策略匹配/刷新 + ATP/锁生命周期 + 门店档案）开发。与 OMS G1–G10/T23–T30 对齐不重复对象；B2C 适配器与财务 L1（支付/退款/结算）为 O2/O3/O5 跨模块依赖。
