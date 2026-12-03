# 跨层收敛细化方案：L3↔L4 与 L0→领域服务（2026-12-03）

> 前置：`spec-platform-l1-governance-2026-12-03` FR-003 已完成（L1→L2/L3/L4/L5 = 0，提交 `472623a9`）。
> 本文件是**可执行的细化方案**，仍不改运行时行为；M4/M5 不在范围内。
> 实测口径：`meta/tests/layering_baseline.json` + 2026-12-03 全量边扫描。

## 0. 进度

| 阶段 | 状态 | 结果 |
|---|---|---|
| P1 错误类型下沉 | ✅ 2026-12-03 | 新增 `meta/core/inventory_errors.py`；`inventory_guard_service` 再导出；4 条 L3→L4 guard 边消除（13→9）；layering 12、inventory_posting 26、location_resolver 12 全绿 |
| P2 库存/分包端口 | ✅ 2026-12-03 | 新增 `meta/core/inventory_constants.py` + `meta/api/wiring.py`；4 个 hook（reservation/availability/sequence/subcontract）；L3→L4 9→1（剩 `commitment_handlers`）；layering 12、hook_registry 5 全绿 |
| P3 L4→L3 + 订阅反转 | ✅ 2026-12-03 | 新增 `meta/core/asset_errors.py`；`work.order_service` / `asset.lifecycle` 端口；`asset_card_handlers` 订阅移至组合根；**L3↔L4 = 0**；layering 13、hook_registry 5、asset_card 9、asset_lifecycle 33、transport 11、inventory_issue 25、fulfillment_actions 17 全绿 |
| P4 常量 + 组合根 | ✅ 2026-12-03 | 新增 `meta/core/document_status.py`（receipt/shipment 再导出）；域守卫清单与 BO/履约动作注册收口到 `meta/api/wiring.py`（`register_domain_interceptors` / `register_bo_actions`），`server.create_app` 与 `app_builder.with_interceptors` 共用；`core_services_import_lines` 251→246；layering 13、hook_registry 8、app_builder 22 全绿 |
| P5a 销售域拦截器下沉 | ✅ 2026-12-03 | `sales_order/quotation/contract/config_guard_interceptor` 迁至 `meta/services`（层判定落 L4）；wiring 与 10 个测试 import 同步；`core_services_import_lines` 246→225；layering 13、hook_registry 8、sales_order_guard 116 全绿 |
| P5b 采购域下沉 + 性能护栏 | ✅ 2026-12-03 | `purchase_order/purchase_contract/consignment/supplier_negotiation_guard_interceptor` 迁至 `meta/services`（L4）；`register_domain_interceptors` 增加幂等守卫（防链翻倍），新增 `test_interceptor_contract.py` 守卫 `should_execute` 无 IO；`core_services_import_lines` 225→215；layering 13、hook_registry 9、consignment_guards 10 全绿 |
| P5c-1 单据守卫下沉 | ✅ 2026-12-03 | `receipt/shipment/transfer_order_guard_interceptor` 迁至 `meta/services`（L4）；wiring 与 `test_shipment_guard_interceptor` import 同步；`core_services_import_lines` 215→209；layering 13、shipment_guard 19 全绿 |
| P5c-2 发票/库存/需求守卫下沉 | ✅ 2026-12-03 | `customer_invoice/vendor_invoice/internal_iso/demand_entry/inventory_adjustment/inventory_count/inventory_reservation_guard_interceptor` 迁至 `meta/services`（L4）；wiring 与 7 个测试 import 同步；`core_services_import_lines` 209→199；layering 13 全绿（customer_invoice 17 个失败为既有 `contract.yaml[0]: 未知键 label` 环境阻塞，注册路径用例已通过） |
| P5c-3 主数据守卫下沉 | ✅ 2026-12-03 | `party_relation/party_account/attribute/serial_number/batch/batch_selection_policy/work_definition/work_definition_sequence/uom_conversion/tax_guard_interceptor` 迁至 `meta/services`（L2）；wiring 与 9 个测试 import 同步；`core_services_import_lines` 199→185；layering 13、batch_guard 3 全绿 |
| P5c-4 配置/结构/设备守卫下沉 | ✅ 2026-12-03 | `sourcing/payment_term/item_structure/process_instruction/config_rule/configuration/type_definition/equipment_guard_interceptor` 迁至 `meta/services`（按前缀落 L4/L2/L0/未归类）；wiring 与 7 个测试 import 同步；`core_services_import_lines` 185→176；layering 13、hook/interceptor 契约 10、本批 7 文件 357 全绿 |
| P5c-5 序列号/汇率守卫下沉 | ✅ 2026-12-03 | `serial_tracking_guard_interceptor`（L4）、`currency_rate_guard_interceptor`（L5）迁至 `meta/services`，并在 `layers` 声明补充两条 module_patterns；wiring 与 `test_currency_rate_guard` import 同步；`core_services_import_lines` 176→174；layering 13、currency_rate_guard 23、hook/interceptor 契约 10 全绿 |
| P6 编排端口 | ✅ 2026-12-03 | `meta/api/wiring.py` 新增 `register_orchestration_ports`（`sourcing.service` / `vendor_invoice.consumed_qty` / `reversal.primitives` / `posting.ledger`），并与库存/工作资产端口一同在模块导入时装配；`rule_trace_service`、`rule_atoms`、`reversal_orchestrator`、`doc_effect_validator`、`declaration_refs`、`posting_stage`、`document_lifecycle` 改为 `get_hook` 延迟解析；`core_services_import_lines` 174→166，`present_blacklisted_modules` 6→0；单元测试经 `meta/tests/conftest.py` 显式导入组合根；layering 13 与 posting/reversal/rule 相关 167 项中 149 通过（18 项为既有 `contract.yaml[0]: 未知键 label` 环境阻塞） |
| P6b 任务守卫下沉 | ✅ 2026-12-03 | `project_task_guard_interceptor` 迁至 `meta/services`（L1），对 L3 工单/L4 预留改用 hook（新增 `work.order_errors` 模块端口）；wiring、任务链治理测试与 2 个服务测试 import 同步；`core_services_import_lines` 166→161；layering 13、task_kind 治理、work_order_mts、sales_order_line_project_task 共 43 全绿 |
| P7a 组织/主数据守卫下沉 | ✅ 2026-12-03 | `org_scope/org_admin_guard/org_party_mirror/territory_guard/customer_sales_org_guard/master_data_change` 拦截器迁至 `meta/services`；装配收口为 `wiring.register_org_scope_interceptor` / `register_org_party_mirror_interceptor` / `register_master_data_change_interceptor`，`app_builder` 与 `server` 保持原位顺序；6 个测试 import 同步；`core_services_import_lines` 161→152；layering 13、本批域测试 184 与 hook/app_builder/契约 32 全绿 |
| P7b 真实跨层 hook 化 | ✅ 2026-12-03 | `wiring.register_extension_ports` 注册 `approval/change/notification/message/org/revision/rule/document_approval/line_type/subcontract/state` 共 18 个端口；`alert_service`、`change_event_emitter`、`collab_hold/receiver`、`change_event_interceptor`、`app_registry`、`bo_framework`、`decision_effect`、`task_tick`、`bo_action_registry`、`value_help_providers`、`data_permission/write_scope/audit_interceptor`、`action_executor`、`approval_flow`、`rule_dispatcher`、`rule_explainer`、`rule_trace_service`、`task_control`、`task_event_schema`、`task_state_machine`、`task_withdraw` 改为 `get_hook` 延迟解析；`RevisionError` 下沉 `meta/core/revision_errors.py`；`core_services_import_lines` 152→124；layering 13、审计/参数/规则 160 与 hook/app_builder/契约 52 全绿 |
| P7c L0 平台模块归位 | ✅ 2026-12-03 | `audit_service / field_masking_service / action_audit / control_parameter_service / chain_owner_resolver / async_audit_writer` 物理迁至 `meta/core`，旧 `meta/services` 路径留 `sys.modules` 兼容壳（两路径同一模块对象，monkeypatch/私有名兼容）；core 侧 25 处引用改 `meta.core.*`，外部 80+ 处引用经壳继续有效；`core_services_import_lines` 124→**100**（L0 92 + 未归类 8：`query.computed_*` 5、`database_service` 1、`default_resolvers` 1、`project_task_guard` 1），越过 ≤105；layering 13、审计/参数/规则 160 与 hook/app_builder/契约 52 全绿 |

> **≤105 口径（2026-12-03 已确认）**：`core_services_import_lines` 统计 `meta/core` 内全部
> `from/import meta.services` 物理行，**包含指向 L0 平台模块的行**。P7a 时 152 行 = L0 平台
> 118 行 + 真实跨层 34 行；P7b 消掉真实跨层（→124），P7c 归位 6 个 L0 平台模块（→100 = L0 92
> + 未归类 8）。未归类 8 行为既有口径边界（`query` 子包前缀匹配失败等），无需继续下沉。

> `test_inventory_reservation_service` 有 1 个既有失败（`INV_HARD_PEG_CONFLICT` 未触发，
> 日志显示 `on_hand<=0`），与本次仅移动异常类无关；同一库存余额不可见问题也出现在
> 未改动的 `test_non_move_execution`（`current 0.0`）。
>
> **P2 环境阻塞**：`test_work_order_service` / `test_work_order_permit` 的失败均为
> `TransitionError: contract.yaml[0]: 未知键 label`——另一个会话改动的契约 YAML 与当前
> `transition_engine` 不兼容，与本批 hook 改动无关；这些文件中的非状态机用例已通过。

## 1. 关键前提（本方案成立的基础）

1. **两个启动路径必须同步**：`meta/server.py::create_app` 与
   `meta/core/app_builder.py::build/with_interceptors` 各自注册拦截器，
   代码注释已标注“缺任一启动路径都会静默失效”。
2. **组合根唯一化**：新增 `meta/api/wiring.py`（不在 `meta/services` 扫描范围，
   也不在 `meta/core` 棘轮范围），承载“导入上层模块 + 注册拦截器/hook”。
   两个启动路径都只调用它，避免双份清单漂移。
3. **hook 可注册任意对象**：`register_hook(name, impl)` 支持类/函数/模块；
   本方案优先注册**服务类**（`get_hook(name)(ds)`），比逐个函数 hook 改动更小。
4. **先做零行为项**：共享错误类型下沉、常量上移、L0 规则直调，再动编排。

## 2. Part A：L3↔L4 收敛（17 条）

### A0 共享错误类型下沉（零行为，最高性价比）

`InventoryError` 与 `INV_*` 常量定义在 L4 `inventory_guard_service.py`，
但被 L3 服务与 L0 拦截器广泛使用（约 40 个文件）。把它下沉到 L0：

- 新建 `meta/core/inventory_errors.py`：迁入 `InventoryError`、`INV_ORG_REQUIRED` … `INV_COUNT_BLOCKED`。
- `inventory_guard_service` 改为 `from meta.core.inventory_errors import *` 并继续再导出（兼容存量 import）。
- `ALL_STATUSES` 留在 L4（仅 L4 内部使用）。
- 改造 L3 与 L0 的 import 源为 L0。

**直接消除的边（4 条）**：
`asset_task_service`、`production_reporting_service`、`task_dependency_service`、
`work_execution_service`（仅 guard 部分）→ `inventory_guard_service`。
同时消除 L0 拦截器对 `inventory_guard_service` 的 4 处依赖。

### A1 库存/分包服务端口（service-class hook）

在 `meta/api/wiring.py` 统一注册（L4 提供实现）：

```python
from meta.services.inventory_reservation_service import InventoryReservationService
from meta.services.stock_availability_service import StockAvailabilityService
from meta.services.inventory_document_sequence import next_document_no
from meta.services.subcontract_service import SubcontractService

register_hook('inventory.reservation', InventoryReservationService)   # 类
register_hook('inventory.availability', StockAvailabilityService)    # 类
register_hook('inventory.sequence', next_document_no)                # 函数
register_hook('subcontract.service', SubcontractService)             # 类
```

L3 调用点替换（`get_hook('...')` 延迟解析）：

| 文件 | 现状 | 改法 |
|---|---|---|
| `work_execution_service.py:64` | `InventoryReservationService` | `get_hook('inventory.reservation')` |
| `work_order_service.py:902/1953/2634` | 预留同步 / 组织回退 / 释放 | 同上 |
| `work_order_dims.py:30` | 预留服务 | 同上 |
| `work_order_closure_service.py:263` | `SubcontractService` | `get_hook('subcontract.service')` |

覆盖 10 条 L3→L4。若确认 `inventory_guard_service` 为纯校验（不写库），
可把校验器下沉 L1/L0，而不是再开 `inventory.guard` hook；实施前先核对。

### A2 订阅注册表反转（asset_card_handlers ↔ commitment_handlers）

现状：L3 `asset_card_handlers` 为了 `commitment_handlers.register('receipt.posted', …)`
而 import L4。

改法（二选一，推荐①）：
1. 复用 L0 `hook_registry` 作为事件订阅表：L3 导入时
   `register_hook('event.receipt.posted', _handle_receipt_posted)`，
   L4 分发处 `get_hook('event.receipt.posted')(...)`。
2. 把 `commitment_handlers.register` 提升为 L0 通用 `meta/core/handler_registry.py`。

### A3 L4→L3 收敛（4 条）

| 文件 | 现状 | 改法（零/低行为差异） |
|---|---|---|
| `transport_execution_service.py:298` | 调 `WorkExecutionService.assert_doc_ref_allowed` | **直调 L0** `meta.core.task_kind_profile.assert_doc_ref_allowed(self.ds, 'wms_putaway', doc_ref_type)`；A0 后错误类型也来自 L0 |
| `fulfillment_action_registrations.py:63` | 构造 `WorkOrderService` | `get_hook('work.order_service')(ds)`（L3 注册类） |
| `inventory_issue_service.py:41` | `AssetLifecycleService` | `get_hook('asset.lifecycle')(self.ds)` |
| `receipt/posting_mixin.py:421` | 侧效应 import `asset_card_handlers` | 删除该 import；在 `meta/api/wiring.py` 统一导入 L3 订阅模块，或改走 A2 的订阅表 |

### A4 清零与守卫

- `layering_baseline.json` 删除 `L3->L4`、`L4->L3` 键。
- 在 `meta/tests/test_layering_contract.py` 追加 `test_l3_l4_cross_layer_edges_zero`
  （与 M3 的 L1 守卫同构，不新建文件）。

## 3. Part B：L0→领域服务细化（255 行）

### B1 域拦截器下沉（主体，L4≈58 行 / 31 文件；L2≈24 行；L1≈39 行）

机制：
1. 把 `meta/core/interceptors/<domain>_guard_interceptor.py` 迁到 `meta/services/`
   对应命名，让层判定自动落到归属层：
   - `sales_*` / `purchase_*` / `receipt_*` / `shipment_*` / `transfer_order_*` /
     `customer_invoice_*` / `vendor_invoice_*` / `inventory_*` / `internal_iso_*` / `sourcing_*` → **L4**
   - `party_*` / `attribute_*` / `serial_number_*` / `batch_*` / `configuration_*` /
     `work_definition_*` / `uom_*` / `tax_*` → **L2**
   - `org_*` / `approval_*` / `project_task_*` → **L1**
   - `equipment_guard_interceptor` → **L3**
   - `currency_rate_guard_interceptor` → **L5**
2. L0 只保留 `Interceptor` 基类 + 纯技术拦截器（Context/Persistence/Audit/Lock/Query/Tenant…）。
3. 删除 `meta/core/interceptors/__init__.py` 中的域拦截器导出。
4. `meta/api/wiring.py` 负责 import 并 `bo_framework.register_interceptor(...)`；
   `server.create_app` 与 `app_builder.with_interceptors` 都调用它。
5. 每迁一个域：删除 `core_services_import_lines` 对应行，跑该域守卫测试。
6. ~~例外：`project_task_guard_interceptor` 暂留 `meta/core`。~~
   ✅ 已随 P6b 完成：改为 `get_hook('work.order_service')` /
   `get_hook('inventory.reservation')` / 新增 `work.order_errors`（模块，
   提供 `WorkOrderError` 与 `STATUS_CLOSED`），文件迁至 `meta/services`（L1）。

### B2 常量上移（零行为）

`serial_tracking_guard_interceptor` 读 `receipt_service.STATUS_POSTED` /
`shipment_service.STATUS_SHIPPED` → 上移到 `meta/core/document_status.py`；
该拦截器整体迁 L4（它同时依赖 receipt/shipment）。

### B3 编排端口

| 现状 | 端口 |
|---|---|
| `document_lifecycle` / `posting_stage` → `inventory_posting_service` | `posting.ledger` |
| `rule_atoms` → `vendor_invoice_match_service` | `vendor_invoice.consumed_qty` |
| `task_control` → `subcontract_service` | `subcontract.service`（复用 A1） |
| `reversal_orchestrator` / `doc_effect_validator` / `declaration_refs` → `reversal_primitives` | `reversal.primitives` |
| `rule_trace_service` → `sourcing_service` | `sourcing.service` |
| `internal_iso_guard_interceptor` → `internal_iso_pairing_service` | 随 B1 迁 L4，无需 hook |

### B4 注册模块归组合根

`app_builder`/`metadata_contract` 对 `bo_action_registrations`、`fulfillment_action_registrations`
的 import 属于装配：迁到 `meta/api/wiring.py`，`meta/core` 只保留注册表 API。

### B5 验收

- `core_services_import_lines`：255 → **≤105**（现有目标）。
- `present_blacklisted_modules`：6 项清零。
- 每个域迁移后，其守卫/契约测试全绿。

## 4. 分阶段落地（每阶段独立可回滚）

| 阶段 | 内容 | 预期消除 | 验证 |
|---|---|---|---|
| P1 | A0 错误类型下沉 + 4 条 guard 边 | L3→L4 4 条 | 作业执行/库存测试 |
| P2 | A1 服务端口（reservation/availability/sequence/subcontract） | L3→L4 10 条 | 工单/作业/过账测试 |
| P3 | A3 + A2（含 transport 直调 L0） | L4→L3 4 条 + 订阅边 | 配送/上架/资产/回执测试 |
| P4 | B2 常量 + B4 组合根 | core 棘轮首批下降 | 契约/启动冒烟 |
| P5+ | B1 按域逐批下沉（sales → purchase → inventory → masterdata → org） | core L4/L2/L1 逐批 | 各域守卫测试 |
| P6 | B3 编排端口 | 其余 core→domain | 全量架构守卫 |

每阶段收尾跑：

```powershell
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\test_layering_contract.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\architecture\test_case_executor_registry.py
python d:\filework\test.py --file d:\filework\excel-to-diagram\meta\tests\architecture\test_layer_write_boundaries.py
```

## 5. 通用机制沉淀

1. **hook 命名**：`<domain>.<capability>`；可注册类/函数/模块。
2. **唯一组合根**：`meta/api/wiring.py`，`server.create_app` 与 `app_builder.with_interceptors` 共用。
3. **注册判重**：动作/执行器按 `(case_type_code, action_code)`，禁止全局 code 判重
   （已有 `test_case_executor_registry.py` 守卫）。
4. **未注册即失败**：`HookNotRegistered` 必须显式报错，不静默降级。
5. **守卫口径**：每清零一层/一域，就把该范围加入“零容忍”测试；其余用棘轮冻结。

## 6. 风险与待确认

- **双启动路径**：漏改 `app_builder` 会静默丢拦截器；P4 必须加启动冒烟测试
  （两个入口各建一次 app，断言拦截器数量一致）。
- **hook 注册时机**：必须在首个请求前完成；统一放在 `meta/api/wiring.py` 顶层。
- **错误类型下沉**：`InventoryError` 迁移需保留 `inventory_guard_service` 的再导出，
  避免 40 个存量 import 一次性改动。
- **inventory_guard_service 是否纯校验**：若纯校验，优先下沉而非 hook。
- **拦截器迁移顺序**：按域小步迁移，每步单独 PR，避免一次性改 31 个文件。

## 7. 附：L0→L4 文件清单（实测 31 个，含处置）

**组合根 / 注册（B4）**：`core/app_builder.py`、`core/metadata_contract.py`
**文档效果 / 生命周期（B3）**：`core/document_lifecycle.py`、`core/posting_stage.py`、
`core/doc_effect_validator.py`、`core/declaration_refs.py`、`core/reversal_orchestrator.py`、
`core/task_control.py`
**规则 / 追溯（B3）**：`core/rule_atoms.py`、`core/rule_trace_service.py`
**领域拦截器（B1/B2）**：
`interceptors/sales_order_guard_interceptor.py`、`sales_quotation_guard_interceptor.py`、
`sales_contract_guard_interceptor.py`、`sales_config_guard_interceptor.py`、
`purchase_order_guard_interceptor.py`、`purchase_contract_guard_interceptor.py`、
`receipt_guard_interceptor.py`、`shipment_guard_interceptor.py`、
`serial_tracking_guard_interceptor.py`、`transfer_order_guard_interceptor.py`、
`vendor_invoice_guard_interceptor.py`、`customer_invoice_guard_interceptor.py`、
`internal_iso_guard_interceptor.py`、`consignment_guard_interceptor.py`、
`demand_entry_guard_interceptor.py`、`inventory_adjustment_guard_interceptor.py`、
`inventory_count_guard_interceptor.py`、`inventory_reservation_guard_interceptor.py`、
`payment_term_guard_interceptor.py`、`project_task_guard_interceptor.py`、
`sourcing_guard_interceptor.py`
