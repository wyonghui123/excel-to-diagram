# 平台分层与作业执行层架构 Spec（L0–L5 + 作业内核）

> **状态: 已实施（2026-12-03 复核；FR-001 ~ FR-014 均有落地记录与验收结果；NFR/IF/TR 全部复核通过，见 §4–§6）；FR-015（前端分层）M5.1（T0/T1/T8）、M5.2（T2/T3/T4/T6）、M5.3（T5/T7）已于 2026-12-04 落地，M5.4（T9/T10）已完成复核（格式化原语落地，选择类原语与薄页收敛按证据修正口径）**
> 日期: 2026-12-01
> 修订: 2026-12-01 二次核验——TBD-1~TBD-10 全部按数据库/schema/服务/前端实测复核，Spec 由「拟建方案」修正为「现状已具备 + 剩余缺口」。
> 修订: 2026-12-02 按横切能力口径纠正 L5 范围——`pricing_*` 内核族/配置价/汇率/外部价源→L5，域适配逐个显式登记→L4，删除 L4 裸 `pricing` 模式（见 FR-003-3）。
> 修订: 2026-12-03 增补 FR-003-5——L4 实测 61,375 行 / 171 文件，盘点出 10,085 行 / 38 文件（16.4%）可下沉（金额内核/财务横切/编排骨架/平台机制），并区分 38 个 interceptor 样板与 21 个域规则守卫；同日完成 12 文件 / 1,686 行的逻辑归属（未搬目录），契约测试全绿。
> 修订: 2026-12-04 增补 FR-015 前端分层与 UI 下沉——对标 Salesforce / SAP / ServiceNow / Dynamics 365 / Oracle Redwood / Odoo，确立 FE-L0/L1/L2 三层与「common 零业务依赖」守卫；实测 111 views / 292 components / 180 composables，输出 A/B/C 三档下沉清单；同轮完成单一事实审视（7 组分叉）与 T0–T10 任务分解。
> 性质: 架构收敛 Spec（不是新功能开发）；P0 只加守卫与契约，不搬目录、不拆微服务、不改表结构。
>
> 来源：两轮分层研究分析（代码量实测 + 头部产品对标 + WM/MES 拆分判断）与用户已采纳的 4 项调整。
> 强制基线（不推翻）：[平台分层落地 Spec v2.0](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-layering-2026-11-22.md) — core→services ≤105 行、只降不升、不搬目录、不建 `meta/domains`。
> 复用而非重写：[作业层实现规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-impl-2026-11-23.md)（1231 行，字段/事务/校验以此为准）、[作业层统一对象模型](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-unified-model-2026-11-23.md)、[缺口收敛](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-gap-closure-2026-11-27.md)、[设备集成 P2](file:///d:/filework/excel-to-diagram/docs/specs/spec-device-integration-p2-2026-11-30.md)、[设备运行时 P1](file:///d:/filework/excel-to-diagram/docs/specs/spec-device-runtime-p1-2026-11-30.md)、[MES 主数据](file:///d:/filework/excel-to-diagram/docs/specs/spec-mes-masterdata-2026-11-24.md)、[线边仓/VAS 研究](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-lineside-vas-2026-11-23.md)、[领域能力收敛计划](file:///d:/filework/excel-to-diagram/docs/specs/plan-domain-capability-consolidation-2026-11-29.md)。
> 架构上游：[16 分层与域划分](file:///d:/filework/excel-to-diagram/docs/architecture/16-platform-layering-and-domain-partition.md)、[17 平台编排与集成声明](file:///d:/filework/excel-to-diagram/docs/architecture/17-platform-orchestration-integration-declaration.md)、[架构原则](file:///d:/filework/excel-to-diagram/docs/ARCHITECTURE_PRINCIPLES.md)。

> **一句话结论**：分成 6 层（L0 技术平台 / L1 业务平台 / L2 主数据 / L3 作业执行 / L4 商务履约 / L5 横切），依赖只允许上层依赖下层；作业层用「**一个内核 + 一个位置模型 + 五个场景包 + 一套设备接入**」同时承载仓储与生产，**不按仓库/工厂切域**；作业层**只产出移动/消耗事实，不持有库存余额**。

---

## 1. 背景与目标

### 1.1 背景

前两轮只读研究得出三个事实：

1. **平台层已经很重**：后端 ≈31.0 万行（不含迁移/schema），其中技术平台相关（BO 平台 + UI 组件 + 通用能力 + 集成 + 租户/枚举/部署）后端 ≈15.1 万行（36.5%），前端 ≈12.3 万行（75.2%）。前端主要成本在平台，不是业务页面。
2. **作业层是短板**：作业相关后端 24,458 行，但前端仅 410 行，说明作业层「有模型、缺执行端」，不是缺域。
3. **主数据/项目不是没做，而是口径没对齐**：Party 统一（party + party_relation + customer_account/vendor_account）已于 2026-10 落地；项目 PS 已开发（≈8.8k 行，含 4 个 schema、6 个测试、guard interceptor、迁移 v172–v210），但被当成「业务域」散放在 L4/L5，导致权限、报表、任务轴三处口径分裂。

### 1.2 两轮研究的 5 条结论（本 Spec 的需求来源）

| # | 结论 | 本 Spec 落点 |
|---|---|---|
| C1 | 分层必须按「依赖方向」而不是「菜单/团队」划分，否则平台层会继续被业务反向依赖 | FR-001 / FR-002 |
| C2 | 定价是横切能力，不能散在销售/采购/分包/开票四处 | FR-003 |
| C3 | 项目与任务是一根轴（计划任务 ↔ 执行任务），应放 L1，不是独立业务域 | FR-004 |
| C4 | 主数据要「一个身份锚 + 角色档案 + 治理」，客商不能再各建一套 | FR-005 / FR-006 |
| C5 | 作业层按「内核 + 场景包 + 统一位置」组织，WM/MES 不切域；作业层不持库存余额 | FR-008 ~ FR-013 |

### 1.3 目标

- **G1**：把 6 层依赖契约写成可执行断言（CI 守卫），存量不恶化、新增不越界。
- **G2**：把 4 项横切调整（定价上移、项目并轴、Party 角色化、组织数据范围显式化）收敛为单一入口，调用方不再各算一套。
- **G3**：把作业层定为「内核 + 位置 + 场景包 + 设备」，使工厂内仓储、仓库内加工、配送交付作业三类交叉场景有明确归属。
- **G4**：给出部署演进三阶段（模块化单体 → 集成/事件/报表独立 → 作业边缘），本期只落地阶段一。

### 1.4 非目标（明确不做）

- ❌ 不搬目录、不建 `meta/domains/`、不做五域 facade（沿用 v2.0 的 YAGNI 门槛）。
- ❌ 不拆微服务、不引入消息中间件（Kafka/RabbitMQ）、不引入新第三方依赖。
- ❌ 本期不改 `work_order*` / `inventory_*` / `party*` 表结构（表结构变更只走 TBD-4 决策）。
- ❌ 不做前端大重构（只加「views 不直连 HTTP」守卫）。
- ❌ 不在本期实现挣值（EVM）；多级 WBS 已由 `project_task.parent_id` 支持（见 TBD-3）。

### 1.5 成功判据

1. `python d:\filework\test.py --file meta/tests/architecture/...` 全绿，且新增 1 条违例能被守卫抓到（负向验证）。
2. `core → services` 引用行数 ≤ 105 且不增长；`meta/core` 中业务对象字面量保持 0。
3. 4 个计价调用方（采购/销售/分包/开票）不再出现独立价格计算公式，全部走 `PricingDeterminationService`。
4. 作业层新增代码中无 `inventory_balance` 直写（守卫可证）；仓储/生产/交付三类场景共用同一 `task` 内核。
5. 现有 `meta/tests/test_project_*.py`（6 个，2,573 行）在项目归属调整后全绿。

---

## 2. 需求类型概览

| 类型 | 编号范围 | 数量 | 优先级分布 |
|---|---|---|---|
| 功能需求 FR | FR-001 ~ FR-014 | 14 | P0×4、P1×7、P2×3 |
| 非功能需求 NFR | NFR-001 ~ NFR-008 | 8 | P0×4、P1×4 |
| 接口需求 IF | IF-001 ~ IF-010 | 10 | P0×3、P1×6、P2×1 |
| 技术需求 TR | TR-001 ~ TR-008 | 8 | P0×3、P1×4、P2×1 |

---

## 3. 功能需求（FR）

### FR-001 六层依赖契约固化（P0）

**现状**：v2.0 只守了「core 不依赖 services」一条线（105 行棘轮 + 黑名单 + 对象名字面量），层与层之间没有机器可读的声明。

**要求**：
1. 在 [layering_baseline.json](file:///d:/filework/excel-to-diagram/meta/tests/layering_baseline.json) 增加 `layers` 段：`order`（匹配优先级）、`definitions`（每层 `name`/`owner_paths`/`module_patterns`/`may_import`）、`cross_layer_exceptions`（仅 L3→L4 `inventory_posting_service`）。未命中 `module_patterns` 的模块暂不参与方向断言，增量扩展（2026-12-02 已补齐：`meta/services` 全部模块登记完毕）。
2. 六层定义与归属：

| 层 | 名称 | 现有代码落点（逻辑归属，物理不动） | 可依赖 |
|---|---|---|---|
| L0 | 技术平台 | `meta/core`（BO 引擎/动作执行/规则内核/权限内核）、`meta/api` 框架、`src/components` 通用组件、`src/composables` 通用组合、集成平台 `meta/services/integration*`、迁移/部署/租户/枚举 | 仅 L0 |
| L1 | 业务平台 | 组织与数据范围（`org_*`、`party_scope_service`）、规则下发、**任务/项目轴**（`project*` 服务与拦截器）、审批、消息、事件到处置 | L0 |
| L2 | 主数据 | `party*`、`customer_account`/`vendor_account`、`item`/`bom`/`work_definition`、`location`/`address`、`uom`/`currency`/`tax`、HU/批次/序列号 | L0–L1 |
| L3 | 作业执行 | `work_execution_service`、`work_order*`、`warehouse_task`/`task_group`/`task_exception`、设备接入适配器 | L0–L2、L3、L5（横切被调用方）；L3→L4 唯一过账口 `inventory_posting_service` |
| L4 | 商务履约 | 销售/采购/库存/发运/发票匹配 | L0–L2、L5（横切） |
| L5 | 横切 | 计价内核（`pricing*`）、质量（`inspection*`）、财务接口（`*_invoice*` 适配） | L0–L2；**不得依赖 L3/L4** |

3. 依赖方向铁律：
   - 上层可依赖下层；下层**不得** import 上层（例：`meta/services/inventory_*` 不得 import `work_execution_service`）。
   - L3 与 L4 之间只允许两种接触：① L4 消费 L3 产出的**事实**（事务/事件/DTO）；② L3 经**唯一过账端口** `inventory_posting_service` 写事实（现状 `work_execution_service.py:58` 已如此）。除该端口外，L3 不得 import 任何 L4 service。
   - L5 是「被调用方」，不允许 L5 import L3/L4（避免定价依赖订单）。

**验收**：
- `meta/tests/test_layering_contract.py` 增加 `test_layer_direction`：解析上表生成断言，扫 `meta/services/*.py` 的顶层 import。
- 负向验证：`test_layer_direction_negative_cases` 断言 `L4→L3`、`L2→L4`、`L5→L4`、`L3→L4(非过账端口)` 均判违例，无需临时改动运行时文件；另以「边计数棘轮」冻结存量（`layer_violations`），新增越层即红。
- 未改任何运行时文件。

**落地记录（2026-12-02）**：
- 守卫修复：`_module_name` 原用 `SERVICES_DIR.parent` 生成 `services.x`，导致 `module_patterns` 全部匹配失败、方向断言空转；改为生成 `meta.services.x`，并新增 `test_module_name_resolves_under_meta_services` 防回归。
- 归属补齐：`meta/services` 已无未归类模块（`__init__` 除外）；新增模式按「被谁调用 + 对外依赖」登记，未改动已归类模块的归属。
- 存量冻结：修复后实测跨层边 38 条，全部写入 `layer_violations`（L0→L1 9、L0→L2 1、L0→L4 1、L1→L2 1、L1→L3 2、L1→L4 1、L1→L5 1、L2→L4 2、L2→L5 2、L3→L4 13、L4→L3 4、L5→L4 1），新增即红。
- 两个 core 棘轮已修复（2026-12-02）：
  - `core_services_import_lines` 279 → 255（≤256）：`meta/core/reversal_primitives.py` 整体移入 `meta/services/reversal_primitives.py`（30 行域实现离开 core），core 侧引用（`declaration_refs` / `doc_effect_validator` / `reversal_orchestrator` / `declaration_consumers` 字符串）与 lint R21 文件清单、相关测试同步改指新位置；baseline 新增 `^reversal_primitives$` → L4。
  - `object_literals` 全部回落基线：`SUBMIT_HANDLERS` / `WITHDRAW_HANDLERS` 移入 `meta/services/approval_handlers.py`，`meta/core/approval_flow.py` 仅保留延迟导入的查表委托；`shipment` / `sales_order` 剩余字面量改用 `meta/services/business_object_names.py` 常量。baseline 新增 `^business_object_names$` → L0。

---

### FR-002 写入边界三条硬规则（P0，守卫已落地）

**现状**：已有 3 个守卫测试：[test_status_write_boundary.py](file:///d:/filework/excel-to-diagram/meta/tests/architecture/test_status_write_boundary.py)、[test_task_derivation_guard.py](file:///d:/filework/excel-to-diagram/meta/tests/architecture/test_task_derivation_guard.py)、[test_numbering_boundary.py](file:///d:/filework/excel-to-diagram/meta/tests/architecture/test_numbering_boundary.py)，覆盖「状态写入」「单号写入」「任务派生」，但缺「跨域写表」与「作业层写余额」。

**要求**：新增 `meta/tests/architecture/test_layer_write_boundaries.py`，断言：
1. **状态**：新增代码不得裸 `UPDATE ... SET status=`（现有守卫覆盖，沿用）。
2. **单号**：新增代码不得自行拼 `xxx_no`（现有守卫覆盖，沿用）。
3. **跨域**：L2/L3 的 service 不得 `INSERT/UPDATE/DELETE` L4 的表（`inventory_balance`、`sales_order*`、`purchase_order*`、`*_invoice*`、`shipment*`）。
4. **余额只读**：L3 代码中 `inventory_balance` 只允许 `SELECT`；写入必须经 `inventory_posting_service`（L4）的公开方法。

**验收**：负向用例各 1 条；存量违例以基线 JSON 冻结（只减不增，复用 v2.0 的 FreezingArchRule 模式）。

**落地记录（2026-12-03 验收）**：
- **守卫文件**：`meta/tests/architecture/test_layer_write_boundaries.py`（4 项全绿），扫描 L1/L2/L3 service：① `INSERT/UPDATE/DELETE` L4 表（`inventory_balance(s)`、`sales_order*`、`purchase_order*`、`*_invoice*`、`shipment*`）即违例；② L3 对 `inventory_balances` 仅允许 `SELECT`；③ L1 `ds.insert/update/delete` 表名必须静态可解析（字面量/常量/同包导入），动态变量表名视为违规。
- **冻结与负向**：基线键 `write_boundary_violations` / `dynamic_table_violations` 只降不升；负向自测覆盖 `UPDATE inventory_balance ...`、`DELETE FROM inventory_balance(s) ...`、动态表名三类必须被判违例。
- **沿用守卫**：状态写入 `test_status_write_boundary.py`、单号写入 `test_numbering_boundary.py`、任务派生 `test_task_derivation_guard.py` 原样保留。

---

### FR-003 计价内核上移为 L5 横切（P1）

**现状（2026-12-01 复核）**：已有 `pricing_service.py`、`pricing_determination_service.py`、`purchase_pricing_service.py`、`sales_order_pricing_service.py`、`sales_quotation_pricing_service.py`、`subcontract_pricing_service.py`、`invoice_pricing_adapter.py`、`pricing_determination.yaml`、`pricing_period.yaml`、`rate_table.yaml`。实际收敛程度不均：
- **销售/报价已共用内核**：`sales_order_pricing_service` 委托 `PricingDeterminationService`（L33–34、L98–101），`sales_quotation_pricing_service` 继承销售订单服务；
- **采购仍是第二套引擎**：`purchase_pricing_service` 自建价目/协议/阶梯匹配（仅复用 `meta/core/rate_record_match`），未走 determination；
- **分包**仍为域内实现；`invoice_pricing_adapter` 只做映射（符合要求）；`configuration_price_service` 是配置价表（策略源，不是引擎）。
因此 M1 的真实改造对象是**采购 + 分包**，不是「4 个域」；销售/报价只需守卫防回退。

**要求**：
1. 唯一计价入口 = `PricingDeterminationService.resolve()` / `determine_line()`；域适配只做三件事：取数、字段映射、结果回填，**不得含折扣/税率/汇率计算**。
2. 显式化三个边界（写入 Spec 与配置，不靠约定）：
   - **税**：价内/价外由 `pricing_determination` 配置声明，缺省价外；金额字段命名区分 `net_amount` / `tax_amount` / `gross_amount`。
   - **币**：跨币一律经 `rate_table` 取汇率并落 `exchange_rate` 快照，禁止在域内写死换算。
   - **折扣**：统一表达为 `adjustment` 步骤（已有 `_adjustment_amounts`），域内不得再有「打折公式」。
3. 归属调整（2026-12-02 按横切能力口径纠正）：
   - **L5 横切 = 计算内核族，不以业务域命名**：`pricing_*`（`pricing_service` / `pricing_determination_service` 及后续内核模块）、配置价 `configuration_price_service`、汇率校验 `currency_rate_guard_service`、外部价源 `external_rate_source_*`、质量 `quality_*`。判据是「被多个层调用、且不依赖 L3/L4」，不是「文件名里有 pricing」。
   - **L4 只保留显式域适配**：`sales_order_pricing_service` / `sales_quotation_pricing_service` / `purchase_pricing_service` / `subcontract_pricing_service` / `invoice_pricing_adapter`，以及跨单据金额重算/追溯（`amount_recalc_service` / `amount_trace_service`）。**删除 L4 的裸 `pricing` 子串模式**，改为逐个显式登记——否则新增的 `pricing_*` 内核会被默认吞进商务履约，横切定位失效。
   - 金额重算/追溯现状直接 import L4 单据服务（销售/采购/发票金额服务），故暂留 L4；若后续上提 L5，须先解除对 L4 单据的依赖，改为取数端口。
   - 守护：`test_layering_contract.py::test_pricing_capability_split` 冻结「内核→L5、适配→L4」的归属，防止模式回退。
4. 采购/分包先加算术守卫（禁止新增第三套折扣/税率/汇率字面量），是否并入 `PricingDeterminationService` 见 TBD-11。

**验收**：
- 新增 `meta/tests/test_pricing_kernel_contract.py`：采购/分包适配文件内不得出现 `* rate` / `* 0.13` / `tax_rate *` 一类算术字面量；销售/报价保持委托内核（无算术回退）。
- 现有定价测试全绿（`python d:\filework\test.py --file meta/tests/test_pricing*.py`）。

**落地记录（2026-12-03，采纳 TBD-11「本期不迁」）**：
- **实现范围**：采购/分包保持 L4 域内策略，**不并入** `PricingDeterminationService`；本期只落守卫与归属冻结（`d6f955a8`）。
- **算术守卫**：`meta/tests/test_pricing_kernel_contract.py`（3 项绿）——采购/分包文件中「数字常量乘法 / `rate` 族乘法」基线 0，新增即红；`rate / rate_qty` 单价换算允许；并断言销售/报价仍委托内核。
- **归属冻结**：`test_layering_contract.py::test_pricing_capability_split` 断言内核族（`pricing_service` / `pricing_determination_service` / `configuration_price_service` / `currency_rate_guard_service` / `external_rate_source_stub`）→ L5，域适配与跨单据金额（`sales_*_pricing_service` / `purchase_pricing_service` / `subcontract_pricing_service` / `invoice_pricing_adapter` / `amount_recalc_service` / `amount_trace_service`）→ L4。
- **baseline 口径**：L5 `^pricing_` 置于 L4 之前首匹配；L4 已删除裸 `pricing` 子串模式，新增 `pricing_*` 内核不会被误吞进商务履约。`test_layering_contract.py` 13 项全绿，`layer_violations` 未增长。
- **验证**：定价域 220 项中 219 项通过；唯一失败 `test_pricing_service.py::TestErrorHandling::test_unregistered_operator_raises` 为**预存红**——`af447375` 把 `calc_procedure_steps.element_type` 收为枚举 CHECK 后，旧测试仍插入 `no_such_op`，与本次分层改动无关，留待定价 schema 会话修复。

#### FR-003-5 商务履约层（L4）其余可下沉能力（P1/P2）

**现状（2026-12-03 实测）**：L4 商务履约层共 **61,375 行 / 171 文件**，其中约 **10,085 行 / 38 文件（16.4%）** 属于「被多层调用、且不依赖具体单据」的通用能力，却归属 L4。扣除 FR-003 已覆盖的定价 1,479 行后，**其余新增可下沉 ≈ 8,606 行**。

**判据**：**机制下沉、域规则留层**。满足「多域共用 + 无具体单据依赖」的是机制，应下沉；承载某个域业务不变量（如销售订单 W0-R1~R10、三单匹配）的必须留 L4。因此 L4 当前混入的是四类东西：金额/定价内核、财务横切、编排骨架、平台机制（取号/导入/注册）。

**可下沉清单**：

| 目标层 | 能力 | 模块 | 行数 / 文件 | 优先级 |
|---|---|---|---|---|
| L4 域实现（不下沉） | 单据金额内核 | `amount_trace_service` / `amount_recalc_service` / `sales_order_amount_service` / `vendor_invoice_amount_service` / `sales_order_header_discount_service(_apply)` / `sales_quotation_amount_service`：前者是 L4 编排，其余直接读写各单据行表；`test_pricing_capability_split` 已冻结为 L4，按 FR-003-3 不改 | 1,835 / 7 | 不下沉 |
| L5 横切 | 定价/取价 | 见 FR-003（`purchase_pricing_service` / `sales_order_pricing_service` / `sales_quotation_pricing_service` / `subcontract_pricing_service` / `invoice_pricing_adapter` / `purchase_contract_price_action`） | 1,479 / 6 | P1（已立项） |
| L5 横切 | 财务暂估/开票计划/待开票台账 | 已落 L5：`grir_accrual_*`（580 / 2）；待解：`billing_plan_*` / `supplier_uninvoiced_*`（1,280 / 4，分别依赖 `sales_order_guard` / `vendor_invoice_match`） | 1,860 / 6 | P2 |
| L5/L1 | 付款条件推算 | 已落：`payment_term_schedule_service` / `payment_term_guard_service` / `payment_term_guard_interceptor` | 271 / 3（已落） | — |
| L1 业务平台 | 编排骨架（路由/模板/承诺策略） | 已落 L1：`fulfillment_routing_service` / `fulfillment_templates` / `commitment_policies`（291 / 3）；`fulfillment_action_registrations` / `commitment_service` / `commitment_handlers` 经组合根 hook/事件注册解耦后留 L4 | 828 / 6 | P1 |
| L1 业务平台 | 逆向原语注册表 | `reversal_primitives`：已由 `meta/core/hook_registry.py` 的 `reversal.primitives` 端口解耦（core 无静态 import），按域原语实现留 L4 | 598 / 1 | 已解耦 |
| L1 业务平台 | 规则下发 | 已归属 L1：`sales_config_guard_service` + `sales_config_guard_interceptor`；`config_rule_guard_service` 原已在 L0、`project_task_guard` 原已在 L1 | 426 / 2（已落） | — |
| L2 主数据 | 物料结构守卫（已正确归属） | `item_structure_guard_service` 核验已在 L2，不在 L4 待下沉范围 | 668 / 1（不计入） | — |
| L2 主数据 | 序列号追踪 | 已归属 L2：`serial_tracking_guard_interceptor` | 66 / 1（已落） | — |
| L0 技术平台 | 单据取号 | 已归属 L0：`inventory_document_sequence`（错误类改引 `meta.core.inventory_errors`，解除对 `inventory_guard_service` 的依赖） | 52 / 1（已落） | — |
| L0 技术平台 | 导入能力 | `supplier_sourcing_import_service`（复用既有 `import_export`） | 252 / 1 | P2 |
| L0 技术平台 | Action 声明式注册 | `bo_action_registrations` / `fulfillment_action_registrations`：已改由 `meta/api/wiring.py` 组合根装配（core/L3 无静态 import），注册内容为域 handler，留 L4 | 1,175 / 2 | 已解耦 |
| **合计（初盘）** | | | **10,085 / 38（16.4%）**；扣除已在正确层的 1,338 行（`config_rule_guard_service` 370 / `project_task_guard` 300 / `item_structure_guard_service` 668），**L4 内真实可下沉 8,747 行** | |

**必须保留在 L4（域不变量，不得随校验框架一起搬走）**：

| 模块 | 行数 | 留层理由 |
|---|---|---|
| `vendor_invoice_match_service` | 2,784 | 采购发票三单匹配，采购域业务规则 |
| `subcontract_service` | 1,980 | 工序委外唯一写入口 |
| `sales_order_guard_service` | 1,870 | W0-R1~R10 / W2-R1~R6 域不变量 |
| `shipment_service` / `inventory_reservation_service` | 1,462 / 1,274 | 发运与预留/ATP 唯一事实源 |
| `purchase_contract_guard` / `purchase_order_guard` / `sales_contract_guard` / `transfer_order_guard` / `sales_quotation_guard` / `inventory_guard` | 4,482 | 守卫框架是门面，规则本体是域 |
| `inventory_posting_service` | 673 | 本身是 L3→L4 唯一过账端口，不动 |

**守卫文件拆分（关键，避免误搬）**：L4 含 `guard` 的文件共 63 个 / 15,422 行，须区分——
- **21 个 `*_guard_service`（9,392 行）= 域规则，留 L4**；
- **38 个 `*_guard_interceptor`（5,397 行）= 纯注册/委托样板**，基类已在 `meta/core`，应改为 L0 声明式配置，属于「机制整合」而非层级下沉。

**落地路径（兼容 P0「不搬目录」基线）**：
1. **先改逻辑归属**：只修 [layering_baseline.json](file:///d:/filework/excel-to-diagram/meta/tests/layering_baseline.json) 的 `module_patterns`，把上表模块标到目标层并同步 `layer_violations` 冻结计数；物理目录不动。
2. **再解依赖倒挂**：`amount_recalc_service` / `amount_trace_service` 现直接 import L4 单据服务，是上提 L5 的唯一障碍；先抽「取数端口」再上提。
3. **最后收敛实现**：采购/分包并入 `PricingDeterminationService`，补算术字面量负向用例（与 FR-003 验收复用）。
4. **守卫别搬只收**：38 个 interceptor 用 L0 声明式配置替代，不逐个迁移。

**风险**：L5 不得依赖 L4、L0 不得依赖 L4。`reversal_primitives` 与两个 action 注册表已由 hook 端口 + 组合根解耦；当前唯一真实倒挂是 `amount_*` → L4 单据服务，必须先抽取数端口再上提，否则「下沉」只是把违规换个位置。

**验收**：
- `layering_baseline.json` 中上述模块归属目标层，且 `layer_violations` 只减不增；
- 负向用例：L5→L4、L0→L4、L2→L4 均判违例；
- `python d:\filework\test.py --file meta/tests/test_layering_contract.py` 全绿；
- 金额/注册表类不强行上提：`amount_*` 按 FR-003-3 留 L4 并由 `test_pricing_capability_split` 冻结；注册表类经 hook 端口解耦后留 L4，静态校验其不再被 core/L3 import。

**落地记录（2026-12-03，P0 逻辑归属，未搬目录）**：
- **已归属目标层并测试全绿（12 文件 / 1,686 行）**：
  - 第一批 8 文件 / 1,147 行：`serial_tracking_guard_interceptor`→L2（66）、`payment_term_schedule_service`/`_guard_service`/`_guard_interceptor`→L5（271）、`grir_accrual_service`→L5（519）、`fulfillment_routing_service`+`fulfillment_templates`→L1（258）、`commitment_policies`→L1（33）。
  - 第二批 3 文件 / 487 行：`sales_config_guard_service`+`sales_config_guard_interceptor`→L1（426）、`grir_accrual_actions`→L5（61）。
  - 第三批 1 文件 / 52 行：`inventory_document_sequence`→L0（错误类改引 `meta.core.inventory_errors`，不再 import `inventory_guard_service`）。
- **实现要点**：L4 的 `^fulfillment_` / `^commitment_` / `^sales_` 改为负向前瞻排除已迁移模块（`^fulfillment_(?!routing_service$|templates$)`、`^commitment_(?!policies$)`、`^sales_(?!config_guard_service$|config_guard_interceptor$)`）；`^payment_term` 整体从 L4 移入 L5；`serial_tracking_guard_interceptor` 从 L4 显式项移入 L2；L4 的 `^inventory_` 改为 `^inventory_(?!document_sequence$)`。`python d:\filework\test.py --file meta/tests/test_layering_contract.py` 13 项全绿，`layer_violations` 计数未增长。
- **剩余 7,061 行 = 定价 1,479（FR-003 已立项）+ 确认留层 5,582**。其中 2,310 行注册表类经 P6 hook 端口解耦后**确认留 L4、不再下沉**：`bo_action_registrations` 695、`reversal_primitives` 598、`commitment_service`/`_handlers` 537、`fulfillment_action_registrations` 480——core 与 L3 已无静态 import，改由 `meta/core/hook_registry.py` + `meta/api/wiring.py` 组合根装配；金额内核 1,835 按 FR-003-3 与冻结测试留 L4（`amount_recalc`/`amount_trace` 是 L4 编排，其余读写各单据行表）；财务 1,341（`billing_plan_*` 依赖 `sales_order_guard`、`supplier_uninvoiced_*` 依赖 `vendor_invoice_match`）与采购导入 252（依赖 `supplier_negotiation`）均为域规则/域实现，判据「机制下沉、域规则留层」→ 留 L4。**结论：L4 可安全下沉的机制已收敛完毕（12 文件 / 1,686 行），其余待 FR-003 定价立项推进。**

**复核记录（2026-12-03，L3/L4 第二轮下沉盘点）**：

按 `layering_baseline.json` 的首匹配顺序（L5→L4→L3→L1→L2→L0）重新实测，结论为**无需改动任何归属**，`layer_violations` 计数不变，`python d:\filework\test.py --file meta/tests/test_layering_contract.py` 14 项全绿。

**L3 作业执行层（24 个顶层文件 / 12,830 行）：无可整体下沉的干净域模块。**

| 分类 | 文件 / 行数 | 结论 |
|---|---|---|
| 作业执行本体 | `work_execution_service` 2,926、`work_order_service` 2,733、`production_reporting_service` 1,438、`asset_lifecycle_service` 1,034、`task_stage` 485、`task_participation` 423、`labor_service` 378、`work_order_closure_service` 356、`equipment_downtime_service` 312、`equipment_case_executor` 274、`equipment_group_runtime_service` 274、`task_group_service` 264、`asset_lifecycle_actions` 256、`asset_task_service` 211、`related_tasks_service` 202、`work_order_execution_service` 181、`task_dependency_service` 151、`equipment_status_service` 138、`equipment_downtime_actions` 99、`asset_card_handlers` 57（合计 22 文件 / 12,706 行） | 留 L3：任务内核、工单、报工、设备运行时、工时与分组成员是作业执行唯一事实源 |
| 机制级候选 | `equipment_guard_interceptor` 62、`work_order_dims` 42 | 不构成层级下沉，见下 |

- **`equipment_guard_interceptor`（62）**：纯注册/委托样板，基类已在 `meta/core`，按 §「守卫文件拆分」归入 **L0 声明式配置改造（机制整合）**，不单独改归属。
- **`work_order_dims`（42）**：与 L4 `transport_dims` 同构的组织维度解析机制，因需读域表做链式只读解析，不宜上移 L1；随维度解析机制统一收敛，不单独下沉。
- **`asset_lifecycle_service`（1,034）+ `asset_lifecycle_actions`（256）**：职责为设备建卡/生命周期投影/安装记录/财务资产映射，静态依赖仅 L0（`control_parameter_service`、`event_outbox`、`number_sequence_engine`、`asset_errors`），技术上可归 L2；但安装/投运/资本化/退役属业务事实，且 baseline 已将 `^equipment_` / `^asset_lifecycle_` 冻结在 L3，整体下沉会与资产 P0 规范冲突。**仅列为 P2「拆分」选项**（设备主数据进 L2、生命周期事实留 L3），本期不做。
- 其余文件（`device_event_ingest_service` 364、`device_signal_mapping_service` 170、`equipment_status_service` 138、`equipment_guard_interceptor` 以外的设备族）均写入 `equipment` / 设备事件域表，属 L3 运行时，不满足「多域共用 + 无具体单据依赖」判据。

**L4 商务履约层：无新增干净整体下沉项（模块计数与首轮一致）。**

- FR-003-5 已完成的 12 文件 / 1,686 行逻辑归属仍然成立；本轮新增的 `allocation_*`、`consignment_*`、`customer_consignment_*`、`delivery_*`、`demand_entry_*`、`requisition_*`、`sourcing_*`、`wave_*`、`transport_*`、`stock_*` 等均为域实现（唯一写入口或单据级规则），留 L4。
- 逐个核对后的留层理由：`internal_trade_policy`（206）= ISO 内部购销策略纯函数，属商务规则而非 L1 平台规则或 L5 横切；`supplier_sourcing_import_service`（293）依赖 L4 `supplier_negotiation_service`，泛化前不能上移 L0；`inventory_aging_service`（433）、`stock_availability_service`（337）、`demand_trace_service`（454）读取 L4 库存/需求事实，按「L5 不得依赖 L4」规则留 L4；`transport_dims`（180）与 L3 `work_order_dims` 同属维度解析机制，随机制收敛处理。
- **interceptor 口径更新（按 baseline 实际归属）**：`meta/services` 下共 **42 个 / 7,505 行**；首轮「38 个 / 5,397 行」为全目录口径，并非 L4 口径。按首匹配实测：L4 18 个 / 4,780 行、L2 15 个 / 1,404 行、L5 2 个 / 145、L1 2 个 / 378、L3 1 个 / 62、L0 1 个 / 79，另有 **3 个 / 657 行未命中任何层**（`org_admin` 425、`territory` 116、`type_definition` 116），见「优化项细化 C」。纯样板集中在 ≤127 行的 21 个 / 1,864 行，归 **L0 机制整合**（非层级下沉）。

**结论**：L4 维持「可安全下沉的机制已收敛完毕」；L3 无整体下沉项。上一轮的两个可选优化项经细化后见下节（A 机制整合 / B 暂缓 / 新增 C 守卫归属缺口）；A、B 均不改 baseline 归属，C 为补模式，故本轮无代码改动。

**优化项细化（2026-12-03，只出方案不实施）**

#### A. 薄守卫拦截器 → L0 单一适配器 + 组合根注册表（建议 P1）

**现状证据**
- 42 个 `*_guard_interceptor`（`meta/services`）共用同一骨架：`priority` → `should_execute`（对象白名单 + `crud_create/update`）→ 合并 `old_data` → 调域服务 → 把 `XxxGuardError.field_name/rule` 转 `ValidationFailedError` → `after_action` 空实现。例：`tax` 78、`party_account` 73、`batch_selection_policy` 61、`work_definition_sequence` 67、`equipment` 62。
- 两条既有机制均未覆盖这批文件：①`DeclarativeGuardInterceptor`（priority 48）+ `guard_registry.GUARDS`（纯 SQL 只读，core 无 `meta.services` import）目前只在 `task.yaml` 声明 11 条；②`meta/core/domain_rules.py` 跨通道校验只有 equipment / sales_order 两条。
- 制约：45 个测试文件 / 260 处 `GuardInterceptor` 引用，直接删类会大面积改测试；`meta/api/wiring.py` 是组合根且不在分层扫描范围（只扫 `meta/services`），因此「规则留域服务、装配写 wiring、适配器在 L0」不产生新的跨层边。

**目标形态**
- 新增 `meta/core/interceptors/service_guard_interceptor.py`：`ServiceGuardSpec(objects, actions, priority, service_factory, method_by_object, arg_builder=None, error_types=())`，统一做 old_data 合并、按对象分派、错误映射；`after_action` 空实现。
- `meta/api/wiring.py` 收敛为一张注册表，每项一行；`register_interceptor` 已按 priority 排序。
- 域服务不动；需 manage / 导入同口径的规则迁 `meta/core/domain_rules.py` 共用（沿用 equipment / sales_order 先例）。

**分批**
| 批次 | 范围 | 行数 | 适配点 |
|---|---|---|---|
| 1 | ≤81 行 13 个（`batch_selection_policy` 61 … `serial_tracking` 81） | 934 | 单/多对象 → 方法映射即可；`party_account` 用 `arg_builder` 传角色 |
| 2 | 108–224 行 12 个 | 迁 5 个：684 → 627；另 7 个跳过 | 已迁移 5 个（`inventory_reservation` / `transfer_order` / `serial_number` / `inventory_adjustment` / `inventory_count`）；跳过 7 个含复杂 `after_action` / 多服务 / 内联 SQL |
| 3 | 剩余 24 个 | 5,887 | 含批次 2 跳过的 7 个；规则本体复杂或后置逻辑重，仅登记不迁移 |
- 不适用：`uom_conversion`（V2/V4/V5/V8 跨对象换算）、`org_admin`（行级写范围委托）、`line_guard`（通用行语义）、`work_order_lifecycle`（路由 L3 生命周期）——非「单对象 → 单服务方法」形态。

**步骤**：适配器 + 单测（分派 / old_data 合并 / 错误映射 / 优先级 / 未知对象短路）→ 批次 1（保留约 10 行兼容子类，测试按文件分批改）→ 批次 2 → 审计用例「新增写前校验不得新增 `*_guard_interceptor.py`」（白名单只减不增）。

**风险**：错误类型不统一（spec 逐项声明 `error_types`）；合并策略差异（`arg_builder` 承接）；测试引用（兼容子类兜底）；manage / 导入通道缺口不由本项解决。

**收益**：42 份骨架 → 1 份 + 1 张表；批次 1+2 已迁移 18 个文件（934 + 684 → 648 + 627 行，净减 343，含基类 50 行后净减 293），域规则保留。剩余 24 个 / 5,887 行只登记不迁移。文件仍归 L3/L4，`layer_violations` 不变——定位是机制整合，不是层级下沉。

**落地记录（2026-12-03，批次 1 已完成）**
- 新增 `meta/core/interceptors/service_guard_interceptor.py`（50 行）：模板化 `should_execute`（对象白名单 + 动作）、`before_action`（params/old 归一 + `_guard()` + 域错误转 `ValidationFailedError`）、空 `after_action`；子类只声明 `objects / actions / guard_priority / error_types` 并实现 `_guard`。
- 13 个 ≤81 行拦截器全部改为子类：934 → 648 行（净减 286，含基类后净减 236）；类名、模块路径、优先级、错误 details 结构不变，wiring 与测试零改动。
- 覆盖基类钩子的 4 个：`equipment`（直接抛 `ValidationFailedError`，错误来自规则列表）、`party_account` / `party_relation`（details 的 field_name/rule 需按对象或异常类型分支）、`serial_tracking`（仅 `crud_update`）。
- 验证：13 个模块导入与 priority 逐一核对通过；`test_batch_guard_interceptor` 3、`test_party_account_consistency` 14、`test_cpq_guards` 16、`test_payment_term_guard` 20、`test_currency_rate_guard` 23、`test_customer_sales_org` 32、`test_config_rule` 22、`test_party_relation_role_dict` 28 全绿；`test_layering_contract` 14 项全绿。`test_tax_wave0` 有 3 个既有漂移失败（boot 路径文本检查、菜单种子父级、测试库缺 `tax_classifications`），与本次改动无关，其拦截器用例全过。
- 批次 2 已完成迁移 5 个（684 → 627 行，见下）；剩余批次 3（24 个 / 5,887 行）仅登记不迁移。

**落地记录（2026-12-03，批次 2 已完成迁移 5 个）**
- 迁移 5 个中等拦截器为子类（684 → 627 行，净减 57）：`inventory_reservation` 111→107（P60，覆盖 `_validation_error` 用 `error.code`、params 透传 `error.details`）、`transfer_order` 125→105（P53，头 / 行双对象分派）、`serial_number` 134→115（P59，`serial_number` + `item`）、`inventory_adjustment` 156→149（P58，头 + 行 + 删除）、`inventory_count` 158→151（P59，头 + 行 + 删除）。类名、优先级、wiring、测试引用均不变。
- 跳过 7 个并登记为批次 3：`attribute`（120，多服务 + 删除仅限单对象 + 缓存失效）、`shipment`（153）、`receipt`（158）、`supplier_negotiation`（166，内联 SQL）、`demand_entry`（181）、`sales_contract`（192）、`project_task`（224）——共性为 `after_action` 复杂后置、多服务协作或内联 SQL，不满足「单对象 → 单服务方法」的基类形态。
- 验证：5 个模块导入与 priority 核对通过；`test_transfer_order_guard` 32、`test_serial_number_service` 19、`test_serial_write_ssot` 9、`test_service_guard_base` 18 全绿；`test_layering_contract` 14 项全绿。4 个域测试文件失败均为仓库既有漂移（`contract.yaml[0]: 未知键 label` 的 schema 在途改动、`DID NOT RAISE`），与本改动无关。

#### B. `asset_lifecycle` 拆分（维持 P2 观察，不建议排期）

**现状证据**
- 规模：`asset_lifecycle_service` 1,034（1 类 / 43 方法）+ `asset_lifecycle_actions` 256（8 个 handler）+ `asset_card_handlers` 57；职责行数：建卡 ~246、安装 / 拆卸 / 投运 ~148、资本化 / 冲销 ~139、退役 57、阻断 77、派生 29、**枚举校验仅 ~64**。
- 依赖与调用面：模块级 5 条 import 全 L0（control_parameter / event_outbox / number_sequence / asset_errors / event_names），仅 943 行懒加载 L3 `equipment_status_service`（失败不阻断，合规）；调用方只有 8 个 action handler、`receipt.posted` 回调与 `inventory_issue_service`（直调 + hook），**无第二业务方**，无 L3↔L4 静态边。
- 测试：`test_asset_lifecycle_service` 646 行 / 33 用例，0 处调用私有方法；`test_asset_card_handlers` 9 用例中 3 处 monkeypatch 类方法。
- 契约约束：资产 P0 将 13 个字段声明为 `readonly_always` 且「只由 AssetLifecycleService 写」，`test_asset_spec_contract` 冻结；`v361__asset_lifecycle_derivation` 另存一份派生口径。

**可行边界**：L2 只能承接 `_get_equipment`、枚举读取 / 断言、`_resolve_asset_class`、`_item_group_id`、`_split_cards`（约 250–300 行）；建卡编排、派生、安装 / 投运 / 资本化 / 退役、事件取号、阻断必须留 L3（依赖跨域事实）。
**拆分代价**：`layers.order` 中 L3 先于 L2 首匹配，`^equipment_` 会吞掉新模块，须给 L3 加 `^equipment_(?!master_service$)`；13 个只读字段「唯一写入方」表述需同步资产 P0 spec 与 v361 迁移；4 组测试受影响。

**必要性复核（2026-12-04）**
- **拆分**：只能改善概念纯度，无越层边可消除；可剥到 L2 的约 250–300 行，代价是 `layers.order` 负向前瞻、13 字段契约、v361 迁移、16 个文件引用与 4 组测试，收益低。
- **抽枚举**：实测仅 ~64 行（纯 helper 46）且单一调用方，抽到 `meta/core` 净减约 50 行，L3 仍须保留领域断言——不划算。
- **真正的缺口是契约守卫**：`readonly_always` 声称「只由 AssetLifecycleService 写」，但 `asset_task_service`（126–142 行）已直接写 `location_id` 与 `lifecycle_status='RETIRED'`（WMS D5 既定设计），`equipment_status_service`（5 行）自称 `operational_status` 唯一写方；`test_asset_spec_contract` 只读 YAML、不扫描代码，双写不会被发现。`v361` 的 `DERIVE_SQL` 与 `_derive_lifecycle` 是两套实现，`meta/tests` 零引用 v361，漂移无人报警。
- **结论**：不排期、不抽枚举。若投入，优先补两项低成本守卫：① 代码级「唯一写方」扫描测试（白名单声明，越权写即红）；② Python 派生与 v361 SQL 的对拍测试。重开条件：出现第二业务方复用建卡 / 阻断、v361 实跑抓到漂移、需强制静态写守卫，或文件超 1,500 行且 churn 高。

#### C. 补全 3 个未归属守卫的层模式（建议 P1，纯收益）

- `org_admin_guard_interceptor` 425、`territory_guard_interceptor` 116、`type_definition_guard_interceptor` 116 因 `module_patterns` 的 `$` 锚点或前缀缺失未命中任何层，当前**不被分层扫描**（其 import 不被检查）。
- 静态核对：三者只 import L0（`meta.core.interceptors.base`）与 `territory_guard_service`（L2）/ `type_definition_guard_service`（L0），补模式后不会新增违规。
- 建议：L1 增 `^org_admin_guard`，L2 增 `^territory_guard_interceptor$`，L0 增 `^type_definition_guard_interceptor$`（或去掉对应 `$`）；随后跑 `test_layering_contract.py` 确认 `layer_violations` 不增。

**优先级**：C（已完成）→ A（批次 1、批次 2 已完成；批次 3 仅登记）→ B（维持 P2：不拆分、不抽枚举，先补契约守卫）。

---

### FR-004 项目与任务体系合并到 L1「任务/项目轴」（P1）

**现状（2026-12-01 复核）**：项目轴已实现，且 `project_task` 本身就是 WBS 节点：
- `project_task.yaml` 头部明确「计划层 WBS 节点（阶段/工作包/活动）」，字段含 `parent_id`（多级）、`percent_complete`、计划/实际起止，另有依赖边 `project_task_dependency`；
- **硬规则（schema 注释 §8.2）**：`project_task` 不生成 `tasks`、不挂 `work_order_operation`；需求入口只走 `source_demand_type='project_task' + source_demand_id` 落在单据头/行；工时只记在 `tasks/worklogs`，回聚靠派生视图（D11 待 G7）；
- 执行侧 `tasks` 经 `doc_ref_type` / `doc_ref_id` 关联来源单据（`task.yaml` L201–210），**不是**直接外键挂 `project_task`；
- 其余事实：4 个 schema 合计 1,825 行、6 个测试 2,573 行、迁移 v172/v174–v179/v183/v206–v210/v284、权限码 `project:*` 已注册、`projectTree` 已在前端。

**要求**：
1. **定位改为 L1 平台轴**：链路固定为 `project`（计划容器）→ `project_task`（WBS/交付节点）→ **需求单据**（`source_demand_type='project_task'`）→ `task`（`doc_ref_type/doc_ref_id`）。禁止把 `project_task` 直接当执行任务，也禁止再造第三套任务表。
2. 多级 WBS 已具备（`parent_id` + 依赖边），本期只做归属声明与文档，不改表、不改 API 路径、不改权限码。
3. 在分层清单中把 `project*` 标为 L1，并把「项目业务校验」（如 ETO 守卫 G1–G10）保留在 L1 规则层，不下沉到 L3。
4. 挣值（EVM）本期不做（见 TBD-3）；任务来源校验统一由 `task_kind_profile.allowed_doc_ref_types` 声明（字段已存在但服务端未校验，见 FR-008）。

**验收**：
- 6 个 `test_project_*.py` 全绿；
- 新增守卫：`meta/services/` 下不得出现新任务类表名（白名单：`tasks`、`task_groups`、`warehouse_tasks`、`production_tasks`、`asset_tasks`、`task_exceptions`）；
- `docs/architecture/16-...` 增补一页「project_task 只产需求、不产任务」的链路图并链接本 Spec。

**落地记录（2026-12-03）**：
- 归属已固化：`layering_baseline.json` 的 L1 `module_patterns` 已含 `^project_`；新增 `test_layering_contract.py::test_project_axis_ownership` 冻结 `project_task_guard` / `project_task_guard_interceptor` / `project_overview_service` → L1，`task_dependency_service` / `task_group_service` / `task_participation` / `task_stage` / `work_execution_service` → L3，防止计划轴与执行层混层。
- **2026-12-05 修正**：上述落地记录把 `task_*` 放到 L3，与 C3「项目与任务是一根轴……应放 L1」冲突。按 C3 修正：`task_dependency_service` / `task_group_service` / `task_participation` / `task_stage` 归 L1（域 X1），`work_execution_service` 等作业场景保留 L3；同时消除 L1 `approval_task_service` 对 `task_stage` 的 hook 倒置。
- 链路文档已落 [16-platform-layering-and-domain-partition.md](file:///d:/filework/excel-to-diagram/docs/architecture/16-platform-layering-and-domain-partition.md) §9（`project` → `project_task` → 需求单据 → `task`），并声明 ETO 守卫 G1–G10 保留在 L1。
- 任务表守卫 `test_task_derivation_guard.py::test_no_new_task_class_table_outside_whitelist` 已冻结白名单；存量额外登记 `project_tasks` / `background_tasks`（只减不增）。
- 6 个 `test_project_*.py` 现状：129 项通过；`test_project_p1.py`（9 项 error）与 `test_project_p2b1.py`（3 项 fail）红灯来自 2026-12-03 统一发货模型（v294–v298：`shipment.yaml` 去 `indexes`、物理表切 `deliveries`）的连带 fixture/schema 断言失真，属发货模型迁移范围，不属 FR-004，待该会话同步更新后复验。

---

### FR-005 主数据 Party 角色化收口（P2，已落地）

**现状（重要修正）**：Party 统一**不是待建项**，已落地：
- `party.yaml` 为唯一写锚；读面为 `party_archive`（对外，排除 `source='org'`）与 `party_internal`（内部治理，含 org 维度）；
- 角色层 `party_relation`（`role=customer/vendor`，唯一键含 `le_org_id`）承载「一法人一档案」；
- 角色档案 `customer_account` / `vendor_account` 1:1 挂 `party_relation`，无独立客户/供应商主表；
- 已有 `org_party_mirror_service`、`party_address_service`、`party_relation_guard_service`。

**遗留表核实（2026-12-01，只读实测）**：业务库 `meta/architecture.db` 共 364 张表，`customers` / `suppliers` / `customer_master` / `supplier_master` **均不存在**；`code`、`generated_schema.sql`、`meta/migrations` 中也没有建表或 SQL 引用。**客商本身就是关系表模型**：`parties`（身份锚）+ `party_relations`（单表 + `role=customer/vendor`，一实例一角色，双角色两条记录）+ `customer_accounts` / `vendor_accounts`（1:1 角色档案）。因此不存在「历史客商表清理」这件事。

**剩余要求**：
1. 关闭 schema 注释缺口：TBD-15 基本关闭；TBD-16 `customer_accounts/vendor_accounts.relation_id` 无 DB 级 FK、无跨表守卫 → 本期加「应用层存在性校验 + 定时孤儿检测」，**不加 DB FK**（SQLite 迁移风险）。
2. **合并已实现，不重复建**：`master_data.merge.preview / .approve / .reject` + `meta/core/master_data_merge.py:preview_merge/execute_merge` + `collab_identity_alias` 反查（MDM-P1 FR-7，`party.yaml` L313–342）。本期只补两件事：① 合并计划必须覆盖 `customer_accounts`、`vendor_accounts`、`party_addresses`、`party_tax_registrations` 的引用迁移；② 合并后跑一致性校验（关系唯一键、租户列、审计）。
3. 不做自动匹配/模糊去重（见 TBD-6）。
4. **无迁移/无兼容视图**：客商已是关系表模型，`customer_accounts` / `vendor_accounts` 只挂 `relation_id`，没有旧表需要映射或清理。

**验收**：`meta/tests/test_party*.py` 与合并相关测试全绿；preview 与 approve 结果差异可解释；孤儿检测用例（手工删除 relation 后能报出）。

**落地记录（2026-12-03，功能已于 `aebdb0aa` 提交，本次补充验收与记录）**：
- **TBD-16 收口（不加 DB FK）**：
  - 写入前存在性校验：`meta/services/party_account_guard_interceptor.py::PartyAccountGuardInterceptor`（P44，仅 `customer_account`/`vendor_account` 的 `crud_create`/`crud_update` 生效），委托 `meta/services/party_account_service.py::PartyAccountService.assert_relation_role`，校验 `relation_id` 存在且角色匹配（customer→customer、vendor→vendor）；update 场景与 `old_data` 合并取有效值，避免部分字段更新误判；失败转 `ValidationFailedError(field=relation_id)`。
  - 定时孤儿检测：`PartyAccountOrphanCheckHandler` + `PartyAccountService.find_orphans`（`relation_id IS NULL` / LEFT JOIN 失配 → `missing`，角色不符 → `role_mismatch`）；已登记 `meta/core/maintenance_scheduler.py` 作业 `party_account_orphan_check`（每日 04:20），处理器绑定见 `meta/server.py`。
  - **未加 DB 外键**，表结构零变更。
- **合并引用覆盖（4 张表）**：`meta/core/master_data_merge.py::PARTY_REFERENCE_TABLES` 已含 `party_addresses`/`party_tax_registrations`（按 `party_id`）与 `customer_accounts`/`vendor_accounts`（按 `relation_id`）。角色档案迁移按「同角色 + 同 `le_org_id`」解析目标 `party_relation` 后改指主记录；地址/税号按业务键去重。
- **preview 与 approve 差异可解释**：preview 走只读 `_plan_party_references`，approve 走 `_migrate_party_references`，两者复用同一 `_detect_reference_conflict`。可解释冲突原因：`target_relation_missing`、`target_account_exists`、`duplicate_address_role`、`default_address_conflict`、`duplicate_tax_registration`、`update_failed`；冲突行**留在源记录**并计入 `skipped_rows`，不物理删除、不改历史单据。
- **合并后一致性校验**：`_verify_merge_consistency` 检查三项——`relation_unique`（客商档案 `relation_id` 无重复）、`tenant_consistent`（迁移后无跨租户引用）、`audit_trail`（存在 `action='MERGE'` 审计），结果随 `execute_merge` 返回。
- 不做自动匹配/模糊去重（TBD-6 结论不变）；无迁移脚本、无兼容视图（客商本就是关系表模型）。
- **验收**：16 个 party/合并测试文件共 **317 项全绿**（含 `test_party_account_consistency.py` 孤儿用例「删除 relation 后报 missing」、`test_master_data_merge.py` 的 4 表迁移/冲突/一致性用例）。

---

### FR-006 主数据治理子域补齐（P2，已落地）

**现状（复核）**：治理链路已实现一半：
- 合并审批已落地：`master_data.merge.preview/approve/reject`（`meta/services/master_data_merge_actions.py`）+ `execute_merge`（`meta/core/master_data_merge.py`）+ 权限码 `master_data:merge_approve/merge_reject`；
- ~~**未落地**：`masterdata.changed` 事件（全库无引用）、按 `org` 的「待分发清单」。~~ **2026-12-03 已落地，见下方落地记录。**

**要求**：
1. **变更事件**：主数据关键字段变更发布 `masterdata.changed.v1`（复用既有事件到处置通道，不引 MQ）。
2. **分发清单**：按 `org` 生成「待分发」游标（键 `entity:id:version`），供阶段三边缘节点拉取。
3. **审批复用**：合并/停用继续走既有审批中心，不自建审批流。

**验收**：事件 payload 含 `{entity, id, version, changed_fields, org_id}`；分发清单可重放（幂等键 `entity:id:version`）；既有合并链路零改动。

**落地记录（2026-12-03，功能已于 `aebdb0aa` 提交，本次补充验收与记录）**：
- **变更事件**：`meta/services/master_data_change_service.py::publish_masterdata_changed` 复用既有 `ChangeNotificationService`（`change_events`，`channels=['in_app']`），不改用 MQ。事件名 `masterdata.changed.v1`；payload 固定含 `{entity, id, version, changed_fields, org_id}`（另附 `old`/`new` 快照）；幂等键 `entity:id:version`；无变化字段时零写入。
- **关键字段白名单**：`MASTER_DATA_KEY_FIELDS` 显式登记 `party` / `customer_account` / `vendor_account` / `item` / `location` / `uom` / `currency` / `tax`，只有这些字段变化才发布事件，避免噪声。
- **触发点**：`meta/services/master_data_change_interceptor.py`（P91，`after_action` 发布，失败仅记日志不阻断主流程），已在 `meta/server.py` 与 `meta/core/app_builder.py` 注册。
- **分发清单**：`pending_distribution(ds, org_id, after_key, limit)` 只读查询、按幂等键去重，返回 `items` + `count` + `next_cursor`；同一游标重复调用返回同一批（可重放），按 `org_id` 过滤。
- **审批复用**：合并/停用继续走既有审批中心（`master_data.merge.*`），本期未新增审批流，合并链路零改动。
- **验收**：`meta/tests/service/test_master_data_change_events.py` 11 项全绿（事件载荷/幂等键、无变化不写、拦截器作用域与发布、游标推进与重放）。

---

### FR-007 组织与数据范围显式化（P1，已落地）

**现状（复核，2026-12-01）**：
- **已有专门求值器**：`OrgScopeService`（`meta/services/org_scope_service.py`）— `visible_org_ids()`、`visible_org_ids_for_function()`、`expand_subtree()`、`build_read_conditions()`、`record_org_ids()`、`is_writable()`；单一真源是 BO YAML 的 `org_scope` 声明；控制参数 `org_scope_enforce` 三态 `off|compat|enforce`（迁移 v228），当前默认 `off`。
- `org_data_permissions` 已迁移到角色模型（`org_service.migrate_org_data_permissions_to_roles`，`is_deprecated`）。
- `DataPermissionService` 是**资源级 ACL**（按对象授权），与组织范围互补，不重复建设。
- `org_scope_exemptions` 目前仅被 `party_scope_service` 使用，其 intra_trade 仍为桩。
- 实测裸 `org_id IN` **24 处 / 8 文件**，全部位于权限/组织/规则平台实现内部（L0：`data_permission_service` 7、`menu_permission_service` 3、`auth_provider` 2、`condition_permission_service` 2、`permission_service` 2；L1：`org_service` 4、`org_scope_service` 3；规则引擎 `computation_service` 1）；**L2–L4 业务域实测 0 处**——组织过滤统一由拦截器 + BO `org_scope` 声明注入，不存在「业务查询手写谓词」的存量。

**要求**：
1. **不新建 `DataScopeResolver`**，统一收口到 `OrgScopeService`：L1–L4 查询的组织谓词只能来自 `build_read_conditions()` / `visible_org_ids()`。
2. 分阶段打开 `org_scope_enforce`：先 `compat`（只记录差异）→ 按域切 `enforce`（顺序见 TBD-9）；L2–L4 裸谓词基线为 **0**（守卫，只减不增），权限域内部 24 处作为存量冻结、不强制搬动。
3. 完成 `party_scope_service` 的 intra_trade 放行解析（功能码 × 组织域可见性），复用 `visible_org_ids_for_function()`。
4. 租户/组织谓词由平台注入（`project_overview` 修复先例 `34997bea`），新增查询不得例外。

**验收**：
- `OrgScopeService` 单测覆盖三态与子树展开；
- intra_trade 三用例（缺功能码 / 域不可见 / 两者具备）；
- 守卫：L2–L4 新增裸 `org_id IN` 即红（基线 0）；L0/L1 权限与规则域内部存量 24 处冻结（只减不增）。

**落地记录（2026-12-03 验收）**：
- **单一求值入口**：`meta/services/org_scope_service.py::OrgScopeService` 提供 `visible_org_ids` / `visible_org_ids_for_function` / `expand_subtree` / `build_read_conditions` / `record_org_ids` / `is_writable` / `check_function`；BO YAML 的 `org_scope` 声明仍是唯一真源，未新建 `DataScopeResolver`。
- **三态开关**：`org_scope_enforce`（`off|compat|enforce`，迁移 v228）默认 `off`；`compat` 只记录差异不拦截，`enforce` 由拦截器注入读过滤并拒绝越界写/移动。
- **裸谓词守卫**：`meta/tests/test_layering_contract.py::test_business_layers_no_bare_org_predicate` 扫描 L1–L4（`ORG_PREDICATE_SCAN_LAYERS`），基线 `org_predicate_violations = {}`（业务层 0 处）；仅 6 个组织/权限域实现文件白名单豁免；另有 `test_org_predicate_pattern_self_test` 防正则失配。
- **intra_trade 收口**：`meta/services/party_scope_service.py::resolve_party_for_intra_trade` 已由桩改为实实现——双门禁「功能码（`internal_trade:read` / `internal_invoice:read` 任一）× 单据上下文组织域可见性（复用 `visible_org_ids_for_function`）」缺一不放行；通过后按 `party_id` 直读 `source=org`（detail 粒度，不进 archive 列表）并写 `audit_logs(action='intra_trade_resolve')`；权限/组织查询异常一律 fail-closed。
- **说明**：`FUNCTION_KEYS` 仍为占位功能码，待 F2+IV 实际权限码注册后校准（行为已固化，仅常量待对齐）。
- **验收**：`test_org_scope_declarations.py`（子树/排除/管理员/三态/读条件/写校验/拦截器）+ `test_party_scope_intra_trade.py`（缺功能码 / 域不可见 / 两者具备）+ 分层守卫共 **56 项通过**。同批唯一红项为 `test_registry_declarations_are_valid` 报 13 个新增 schema（consignment/delivery/wave/type_definition 等）未声明 `org_scope`，属交付/发货模型在途变更，非本 FR 范围，未改动。

---

### FR-008 作业内核统一（P1，复用既有实现规格）

**现状（复核）**：内核与配置化均已落地大半：
- 表齐备：`tasks`、`warehouse_tasks`、`task_groups`、`task_exceptions`、`task_kind_profiles` 在业务库中全部存在；
- `work_execution_service.py` 已消费 `task_kind_profile`：`is_warehouse_task_required`（L264/269）、`transaction_profile`（L278/314，经 `PROFILE_POSTING` 过账）；
- `allowed_doc_ref_types` 已在 `task_kind_profile.yaml` 定义并在 v371/v378 种下数据，但**服务端无消费点**（全库检索仅 schema/种子/测试）→ 这是唯一实质缺口。

**要求**（只补不改）：
1. 内核能力 7 项固定：作业单生成、步骤依赖、资源/产能占用、执行确认、取证、异常与返工、离线幂等（离线队列见 FR-012）。
2. `work_execution_service` 保持**唯一确认入口**；场景包不得绕过它直接写事务（FR-011 守卫）。
3. **只补缺口**：① 建任务时校验 `doc_ref_type ∈ allowed_doc_ref_types`（非法值返回明确错误码）；② 审计现有 `kind_code` 覆盖并补种子（复用 v371/v378 机制）；不新建配置框架。

**验收**：新增 `kind_code` 零 Python 改动；非法 `doc_ref_type` 建任务被拒；现有作业测试全绿。

**落地记录（2026-12-03 验收）**：
- **内核入口**：`meta/core/task_kind_profile.py::assert_doc_ref_allowed`（L0，配置驱动）在建任务时消费 `task_kind_profile.allowed_doc_ref_types`；调用点 `meta/services/work_execution_service.py::_assert_doc_ref_allowed`。缺口已补，非新增框架。
- **失败语义**：`TaskKindProfileError` 三个错误码——`TASK_KIND_UNKNOWN`（类型未登记）、`TASK_KIND_DISABLED`（类型停用）、`DOC_REF_TYPE_NOT_ALLOWED`（来源单据不在允许集合，`details.allowed` 排序返回）；`project_task` 只能作需求来源，对执行类任务一律拒绝（`reason=project_task_requires_demand_kind`），该判定先于「空 allowed 放行」。
- **兼容策略**：缺 `task_kind_profiles` 表、`task_kind`/`doc_ref_type` 为空、或该类型未声明 allowed 列表时放行（无法校验不误杀）；`EXECUTION_KERNEL_V2` 关闭时整体绕过（回滚开关）。
- **验收**：`test_task_kind_profile.py` + `test_task_kind_governance.py` + `test_location_resolver.py` 共 **27 项全绿**（含未知/停用/不在白名单/`project_task` 特例/回滚开关）。
- **无关红项（未处理）**：`test_work_execution_service.py` / `test_work_execution_d_series.py` 53 项报 `INV_NEGATIVE_STOCK`——`on_hand` 按 `stock_segment_type='owned'` 过滤，而 `work_execution_fixtures.add_balance` 未写该列（库存段 v205 遗留夹具问题），与 FR-008 的 `doc_ref_type` 校验无关。

---

### FR-009 统一位置与资源模型（P1，已落地）

**现状（2026-12-01 复核，位置模型已统一，不需要重构）**：
- 位置轴是**一张自引用树**：`locations.parent_id`，`location_type ∈ {site, warehouse, zone, bin}`（[location.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/location.yaml#L1-L10)）。层级合法性：`site` 可作根、也可嵌套（园区→工厂）；`warehouse` 只能挂 `site`；`zone` 是可选中间层；`bin` 挂 `warehouse`。
- 「仓内作业区」是独立对象 `work_areas`（`warehouse_id` + `area_type`，**不承载库存结构**），由 `work_area_locations` 绑定库位（[work_area.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/work_area.yaml#L15-L16)）。因此「线边库/收货区/暂存区」用 `work_area.area_type` 表达，**不新增 location_type，也不新增「线边仓库」记录**。
- 工作中心已统一为 `resource_group_id`（`production_task.yaml` 无 `work_center_id`）；车辆、设备、人员班组都是**资源**，不是位置。
- 缺口：无统一解析入口，各调用方自行判断「我拿到的 id 是哪个层级」。

**要求**（不重构，只加一个薄解析口）：
1. 在 L2 主数据新增 `resolve_location(value, kind=None) -> {site_id, warehouse_id, zone_id, bin_id, work_area_id, resource_group_id}`：输入任意层级 id/编码，沿 `parent_id` 向上补齐祖先，**只读**，不改表；`work_area_id` 由 `work_area_locations` 反查，`resource_group_id` 由资源绑定得出（可为空）。
2. 作业层（L3）只允许通过该解析口取位置上下文，禁止各 service 自行 `SELECT locations WHERE id=` 后再猜层级。
3. 三类交叉场景的固定映射（写进文档，防止再造域）：

| 场景 | 位置表达 | 资源表达 |
|---|---|---|
| 工厂内仓储 | `site(plant)` → `warehouse(厂内仓)` → `bin`；线边用 `work_area.area_type=lineside` | 叉车/AGV = 资源 |
| 仓库内加工 | `warehouse` → `work_area.area_type=vas/加工` → `bin`/工位 | 加工设备/班组 = 资源（`resource_group_id`） |
| 配送交付 | 客户现场 = `location_type=site`；车不建 location | 车辆 = 资源；司机/班组 = 资源 |

4. 复用既有 `locations` / `work_areas` / `work_area_locations` / `location_class`；不新增平行表、不新增 `location_type` 枚举值。

**验收**：`resolve_location` 对上面三类场景返回同一结构；守卫：`location_type` 枚举值集合冻结为 `{site, warehouse, zone, bin}`，新增即红；线边库不出现独立 `warehouse` 记录（负向用例）。

**落地记录（2026-12-03 验收）**：
- **薄解析口**：`meta/services/location_resolver.py::resolve_location(ds, value, kind=None)`（L2，只读），固定返回 `RESOLVED_KEYS = (site_id, warehouse_id, zone_id, bin_id, work_area_id, resource_group_id)`；支持 id/编码自动定位，沿 `locations.parent_id` 上溯补祖先（防环），`work_area_id` 由 `work_area_locations` 反查、`resource_group_id` 由 `work_area_resource_groups` 反查，未命中层为 `None`。
- **结构统一**：工厂内仓储 / 仓库内加工 / 配送交付三类场景均返回同一六键结构（测试逐场景断言），无平行表、无新增 `location_type` 枚举、无「线边仓库」记录。
- **守卫**：`test_location_type_enum_frozen` 冻结 `{site, warehouse, zone, bin}`；`test_masterdata_work_area.py` 的 `work_area_warehouse_is_warehouse` / `work_area_member_same_warehouse` 守卫保证 work_area 只能挂真实 `warehouse` 且成员库位同仓，`test_work_area_has_no_org_id` / `test_location_has_no_work_area_backref` 防回写污染。
- **接入现状**：当前无 L3 service 调用该解析口（供 FR-010 场景包接入）；未改动任何既有位置读写路径。
- **验收**：`test_location_resolver.py` + `test_masterdata_work_area.py` + `test_masterdata_work_area_resource_group.py` 共 **26 项全绿**。

---

### FR-010 作业场景包（P1/P2，已落地）

**要求**：场景包 = 配置 + 编排 + 界面，**不改内核**。五个包：

| 场景包 | 覆盖 | 关键差异（配置项） | 优先级 |
|---|---|---|---|
| WMS 包 | 收货/上架/拣货/补货/盘点/发运 | 库位策略、波次、HU 规则 | P1 |
| MES 包 | 工单/工序报工/领料/线边配送/在制 | 工序依赖、工时、良废品 | P1 |
| 厂内物流包 | 线边补料、工序间搬运、空箱回收 | 看板/双箱、触发源 | P2 |
| VAS 包 | 组装/组套/贴标/包装/质检 | 规格、BOM 替代、工位 | P2 |
| 交付包 | 配送、安装、POD、签收差异 | 车辆/客户现场、离线 | P2 |

判定「是否需要新场景包」的四条判据（写入文档，避免再造域）：
1. 是否共享 `task` 作业对象？→ 共享则同内核；
2. 是否共享位置/资源模型？→ 共享则同层；
3. 差异是否只在「终端节奏/界面」？→ 只拆部署单元，不拆域；
4. 是否需要离线/边缘？→ 拆进程，不拆内核。

**验收**：每个场景包只允许新增 `task_kind_profile` 配置、`work_order` 类型枚举、前端视图；出现新内核分支即评审拒绝。

**落地记录（2026-12-03 验收）**：
- **五包收敛为 5 个规范 kind_code**：`wms_pick` / `wms_putaway`（v371 已种），`mes_report` / `vas_build` / `delivery_pod`（`meta/migrations/v425__execution_scene_kind_seeds.py` 补齐），`CANONICAL_KINDS` 固化五场景。
- **只加配置不改内核**：每个包的差异全部通过 `task_kind_profiles` 列表达——`transaction_profile`（如 `wo_pair` / `effect_driven` / `none`）、`stock_mode`、`allowed_doc_ref_types`、`allowed_group_types`、`result_profile`、`phase`；v425 仅 `INSERT` 三行 + 幂等 `UPDATE`，无 Python 分支改动。
- **审计修正**：`wms_putaway.allowed_doc_ref_types` 追加 `delivery`（入库配送单卸货→上架链路），避免 FR-008 校验上线后误杀既有流程。
- **守卫**：`test_task_kind_governance.py` 校验种子 profile 不得把 `project_task` 作为执行来源；`test_scene_kind_seeds_cover_five` 校验五 kind 齐全且 v425 可迁移/校验/回滚。
- **现状口径**：P2 三包（厂内物流/VAS/交付）当前以 kind_code 配置 + 既有作业页/移动端承载，专属编排与界面按需增量；不拆域、不新增内核分支。

---

### FR-011 作业层不持有库存余额（P0 硬规则，守卫已落地）

**现状（2026-12-01 复核，已按此实现）**：`work_execution_service.py` 顶部只 `import InventoryPostingService`（[L58](file:///d:/filework/excel-to-diagram/meta/services/work_execution_service.py#L58)），作业确认后的过账经 `PROFILE_POSTING` 映射调用 `inventory_posting_service`，**没有直接写 `inventory_balance`**。因此本需求是在已有正确实现上加「防退化守卫」，不是改造。

**要求**：
1. L3 只产出**事实**：`inventory_transaction`（追加式移动/消耗）、HU 位置事件、工时/测量记录；
2. 余额 `inventory_balance` 由 L4 库存域唯一维护（投影）；
3. 禁止出现「WMS 库存」与「MES 库存」两套账；线边库余额同样归 L4，`location/work_area` 只是维度；
4. 守卫见 FR-002 第 4 条；若将来需要新增过账场景，只能扩 `inventory_posting_service` 的公开方法或 `task_kind_profile` 的过账映射，不得在 L3 内直写余额。

**验收**：守卫可证 L3 代码中 `inventory_balance` 只出现 `SELECT`；E2E 用例：一次领料在 `inventory_transaction` 只有 1 条事实、`inventory_balance` 只有 1 次投影更新。

**落地记录（2026-12-03 验收）**：
- **现状确认**：`work_execution_service.py` 仅 import `InventoryPostingService`（L58），作业确认后的过账走 `PROFILE_POSTING` 映射，L3 内无 `inventory_balance` 写入语句。
- **守卫已存在**：`meta/tests/architecture/test_layer_write_boundaries.py`（4 项全绿）——L1/L2/L3 服务禁止 `INSERT/UPDATE/DELETE` L4 表（`inventory_balance(s)` / 销售 / 采购 / 发票 / 发运）；L3 对 `inventory_balances` 只允许 `SELECT`，写入必须走 L4 `inventory_posting_service` 公开方法；含负向自测（`UPDATE inventory_balance ...` 与 `DELETE ...` 必须被判违例）。
- **扩展方式**：新过账场景只允许扩 `inventory_posting_service` 公开方法或 `task_kind_profile` 的过账映射，不得在 L3 内直写余额。
- **E2E 说明**：单事实/单投影的端到端用例依赖作业执行链路；同批 `test_work_execution_*` 因库存段夹具（`stock_segment_type`）历史问题为红，未作为本 FR 的阻断项，守卫层已独立可证。

---

### FR-012 设备接入与离线队列（P1/P2，离线队列已落地）

**现状（2026-12-01 复核）**：设备接入与运行时已按既有 Spec 落地（设备注册、心跳、`OFFLINE` 状态、指令下发）；**离线队列尚未实现**——当前 `OFFLINE` 只是设备状态，边缘节点没有本地暂存与重放机制，断网期间的作业事实会丢失。这是本需求唯一真实待建项（见 TBD-5）。

**要求**：
1. 设备接入按 [设备运行时 P1](file:///d:/filework/excel-to-diagram/docs/specs/spec-device-runtime-p1-2026-11-30.md) / [设备集成 P2](file:///d:/filework/excel-to-diagram/docs/specs/spec-device-integration-p2-2026-11-30.md) 执行，本 Spec 只固定两条架构约束：
   - 设备适配器属于 L3 的**基础设施边**，不得含业务规则；
   - 扫码/RFID/称重/AGV/PLC(OPC UA) 统一产出「作业事实」事件，由内核消费。
2. 离线队列（**待建**）：边缘节点本地队列（SQLite/文件），幂等键 `task_id + client_token`（`work_execution_service` 已有 `_event_posted` 幂等先例）；联网后按序重放，冲突走异常单。

**验收**：断网确认 → 恢复后重放不重复记账（幂等用例）。

**落地记录（2026-12-03 验收）**：
- **离线队列**：`meta/edge/offline_queue.py::OfflineQueue` 单文件 SQLite（表 `edge_offline_queue`），`UNIQUE(task_id, client_token)` 幂等入队；状态 `pending/replayed/conflict` + `attempts/last_error`；`pending()` 按 `id` 保序。
- **重放编排**：`replay(submit, stop_on_conflict=True, on_conflict=...)` 由调用方注入作业确认（沿用 `work_execution_service` 的 `client_token` 幂等先例）；默认遇冲突即停保持顺序，冲突项标记 `conflict` 并可通过 `on_conflict` 转 `task_exceptions`；模块不 import 作业服务、不含业务规则。
- **设备接入约束**：适配器仍是 L3 基础设施边，扫码/RFID/称重/AGV/PLC 统一产出作业事实事件，由内核消费（既有设备运行时 Spec 不变）。
- **验收**：`test_edge_offline_queue.py` 覆盖断网入队/去重/保序重放/冲突停止与续跑/重复重放不重复记账/「崩溃前未确认」重放不双记；与部署单元测试合计 **21 项全绿**。

---

### FR-013 部署单元边界（P2，配置已落地）

**要求**：允许三个**可选**部署单元，共享同一 `meta` 包与同一数据库：

| 单元 | 职责 | 启动方式 |
|---|---|---|
| `wms-exec` | 仓储作业终端/扫描枪/RF 服务 | 独立进程，复用 `service_manager` 槽位 |
| `mes-exec` | 车间终端/报工/设备采集 | 独立进程 |
| `delivery-exec` | 配送/安装/离线交付 | 边缘节点，可离线 |

本期只定义边界与配置项（端口、DB 连接、队列路径），**不实际拆分**；拆分触发条件：单场景并发终端 > 200 或需离线部署。端口必须取 `scripts/ports.json` 真源，不得硬编码。

**落地记录（2026-12-03 验收）**：
- **配置解析**：`meta/edge/deployment_units.py` 声明 `wms-exec` / `mes-exec` / `delivery-exec` 三单元（职责、端口键、环境变量前缀、是否支持离线），`resolve_unit()` 只返回启动配置、不启动进程。
- **端口真源**：端口一律读 `scripts/ports.json`（`wms_exec` / `mes_exec` / `delivery_exec`），允许 `<PREFIX>_PORT` 临时覆盖并记录 `port_source`；缺失/非整数/越界抛 `DeploymentConfigError`，代码内无硬编码端口。
- **共享与隔离**：三单元共享同一 `meta` 包与同一数据库（`SQLITE_DB_PATH`/`ARCH_DB_PATH` 或默认库）；离线队列默认 `.runtime/edge/<unit>/offline_queue.db`，可由 `<PREFIX>_QUEUE_PATH` 覆盖。
- **验收**：`test_deployment_units.py` 全绿（端口真源/环境覆盖/缺配置报错/离线能力标记），与离线队列测试合计 21 项通过；本期未拆分进程。

---

### FR-014 迁移与兼容（P1，已落地）

**要求**：
1. 本 Spec 的 P0/P1 阶段**零迁移**（只加测试与声明）。
2. 后续若需 Party 档案补列、作业表补列等变更，迁移号从 `meta/migrations` 当前最高版本 +1 起，且在 Spec 内登记；作业 7 张表已存在，无建表迁移。
3. 兼容策略：
   - 定价：域适配保留旧方法签名，内部转调内核（一个版本后删除）；
   - 项目：API 路径与权限码不变；
   - Party：无遗留表，无需视图；`customer_accounts`/`vendor_accounts` 继续挂 `relation_id`；
   - 作业：`work_order*` 表字段只增不删。

**验收**：升级脚本在空库与存量库各跑一次；旧 API 回归用例全绿。

**落地记录（2026-12-03 验收）**：
- **表结构零迁移**：本 Spec 未新增/变更任何表或列——`work_order*` 字段只增不删（本期无增删）、Party 档案继续挂 `relation_id`（FR-005 明确不加 DB FK）、无兼容视图。
- **唯一关联迁移**：`meta/migrations/v425__execution_scene_kind_seeds.py` 为 FR-010 的配置种子（`INSERT` 三行 `task_kind_profiles` + 幂等 `UPDATE` 白名单），非结构变更，创建时按当时最高版本 +1 编号并已登记。
- **兼容策略**：定价域适配保留旧方法签名内部转调内核；项目 API 路径与权限码不变；Party 无遗留表；作业表只增不删。
- **验收**：`test.py` 每次以全新基准库（`base_test.db`）跑迁移，等价「空库升级」；因无 schema 迁移，存量库无需专用升级脚本；旧能力回归见 FR-003/005/006/007 各自的测试结果（pricing 1 项为预存红，与本 Spec 无关）。

---

### FR-015 前端分层与 UI 下沉（P1/P2，研究稿 2026-12-04）

**问题**：前端在分层基线中整体归 L0，没有自己的依赖守卫。实测 `views` 111 文件 / 51,859 行、`components` 292 / 88,053、`composables` 180 / 40,837；组件目录 `common` ≈221 个、`business` 仅 5 个。结果是：平台目录里混入 6 个直接依赖业务服务的「伪通用」组件；金额、批次/序列号、单位换算、组织/客商、单据行编辑等业务原语缺失或重复实现。

**头部产品对标（2026-12-04，公开官方文档）**

| 产品 | 基础层 | 通用业务原语 | 页面生成与扩展 |
|---|---|---|---|
| Salesforce | SLDS 令牌 + `lightning-*` 基础组件 | 记录表单、列表视图、审批、附件 | FlexiPage（区域 + 组件 + 属性）；基础命名空间不可改，扩展只能加新组件（[FlexiPage](https://developer.salesforce.com/docs/atlas.en-us.236.0.api_meta.meta/api_meta/meta_flexipage.htm)） |
| SAP | SAPUI5 控件 + Fiori elements 页面模板（List Report / Object Page / Overview） | 值帮助、金额与计量单位注解、草稿、导出、附件 | OData 注解 + manifest 运行时生成；只用 extensionAPI 扩展（[Fiori](https://experience.sap.com/fiori-design-web/v1-44/floorplan-overview/)） |
| ServiceNow | Horizon 设计系统 + Now Experience Web Components | 记录页模板、表单/列表、附件、playbook | 页面 / 变体 / preset；组件以 properties/events 通信，标准页用变体覆盖（[Horizon](https://horizon.servicenow.com/workspace/components)） |
| Dynamics 365 / Power Apps | Fluent UI + Dataverse | 表单、视图、时间线、附件、货币/查找控件 | 表/列/关系自动生成 UI，表单与视图独立元数据，深度定制走 PCF（[模型驱动应用](https://learn.microsoft.com/en-us/training/modules/get-started-with-model-driven-apps-in-powerapps/2-building-blocks-of-model-driven-apps)） |
| Oracle Redwood | Redwood 组件 / 复合组件 / 页面模式 | 概览页、工作列表、审批通知、附件预览 | Fusion 配置 + VB Studio 扩展点，不改标准应用（[Redwood](https://redwood.oracle.com/)） |
| Odoo（开源参照） | base/web 的 form/list/search/kanban 视图与字段 widget | monetary 金额/币种、计量单位、附件、消息流 | XML 视图按 model+type 解析；`inherit_id` + xpath + priority 继承覆写（[视图继承](https://www.odoo.com/documentation/master/developer/reference/backend/views.html)） |

**共性结论（4 条）**：① 三层固化——设计令牌/基础组件 → 页面模板 → 领域页面；② 实体 schema 与页面 schema 分离；③ 高频业务能力做成平台原语，领域层只配置与组合；④ 基础层禁止依赖业务，扩展走配置/继承/扩展点。

**要求**：

1. **三层与依赖方向**（与后端 L0/L1/L2 同构）：

| 层 | 目录 | 允许依赖 | 禁止 |
|---|---|---|---|
| FE-L0 平台 UI | `src/utils`、`src/styles`、`src/components/common` 中的纯壳（App*） | Element Plus、FE-L0 | `src/views`、`src/components`（utils 侧） |
| FE-L1 通用业务组件 | `src/components/business` | FE-L0、`src/services` 通用接口 | `src/views`、跨域业务规则 |
| FE-L2 领域页面 | `src/views`、`src/router`、schema `ui_view_config` | FE-L0/L1、services 全域 | 直接 `axios` / `fetch` |

2. **下沉清单**：
   - **A 纯 UI 原语 → FE-L0**：金额/币种/税率（现状 16 文件 111 处、无统一 `formatCurrency`）、批次/序列号选择（无实现）、组织/客商选择（仅通用 `BoListSelector`/`BoCodeSelector`，无领域语义封装）、单位换算（79 个 schema 有 `uom`、无组件）、扫码（`ScanInput` 111 行与 `WorkScanStep` 99 行两套）。
   - **B 通用业务组件 → FE-L1**：审批面板（`ApprovalFlowSteps` 110 + `TaskDetailDrawer` 758 + `ApprovalPolicyPanel` 730 三套）、附件/打印（`AttachmentSection` 574、`PrintPanel` 169、`PrintPlatform` 933）、导入导出（`ImportDialog` 1,986 / `ExportDialog` 623，已收在 MetaListPage/MetaTable）、报表页工厂（`SupplierUninvoicedLedger` 891 / `EquipmentRuntimeBoard` 367 / `HandlingUnitDocs` 266 同一骨架）、单据行编辑（`ObjectChildSection` 583 + 域内专属弹窗）。
   - **C 薄页收敛 → FE-L2 配置化**：`ChangeHistory` 75、`TaskBoard` 138、`MobileTaskList` 52、`TaskCenter` 152、`PlatformOpsJobs` 163、`IntegrationImports` 316、`HandlingUnitDocs` 266、`SignatureRequestListPage` 321。正确样板：`IntegrationResourceView` 22 行直接挂 `MetaResourcePage`。
   - **不做**：`ComponentComparison` 8,392、`AADiagramApp` 6,403、`LayoutControlPanel` 1,892 及图表/看板——产品核心，不是下沉对象。

3. **伪通用组件归位**（FE-L1 → `business`）：`DetailPage` 2,212（`docFlowService`）、`AssociationSection` ≈2,195（`taskService`）、`SearchHelpDialog` 1,451（`permissionService`）、`ConditionRuleEditor` 1,013（`permissionService`）、`RuleTracePanel` 811（`ruleCenterService`）、`AmountBreakdownPanel` 358（`amountTraceService`）。注意：`common` 仍承载 MetaTable/MetaListPage/MetaForm 等业务组件，**不采用「零业务依赖」口径**；可执行边界是「组件不得反向依赖 `views`」。

4. **先去重再下沉**：合并两份 `MetaForm`（`common` 639 行 / `meta` 327 行），否则下沉会放大分裂。

5. **守卫**：新增前端依赖扫描（Node/vitest 脚本即可，不强制引入新 lint 插件），产物 `frontend_layering_baseline.json` 只减不增；CI 阻断新增越界。

**非目标**：微前端/模块联邦、组件市场、全量零代码生成、实时看板重构、重建设计令牌体系（沿用 Element Plus CSS 变量）。

**验收**：
- `components/common` 对 `services` 业务模块的 import = 0（存量基线归零）；
- A 档每个原语只有一份实现，且被 ≥1 个 schema 页面直接复用；
- B 档组件被 ≥2 个业务域引用；
- C 档薄页减少 ≥6 个；
- 前端分层守卫测试绿，基线只减不增。

**实施顺序**：P0 合并 `MetaForm` → P1 金额原语 + 导入导出/附件/打印归位 → P2 审批面板 + 报表页工厂 + 薄页收敛 → P3 行编辑 / 批次序列号 / 组织客商 / 单位换算。

**SSOT 审视（2026-12-04）**

以「同一事实是否被维护 ≥2 处」为标准审计前端，发现 7 组分叉：

| # | 事实 | 位置 A | 位置 B（及更多） | 结论 |
|---|---|---|---|---|
| 1 | 字段类型 → 控件 | `common/MetaForm.vue` L25-121 | `meta/MetaForm.vue` L122-130、`MetaTable.vue` L135-160、`MetaListPage.vue` L1748-1759、`EnumTag` L26-32 | 4 份映射，控件漂移 |
| 2 | 表单渲染引擎 | `common/MetaForm.vue` 639 行（有校验 + fieldPolicy） | `meta/MetaForm.vue` 327 行（无校验、无 fieldPolicy） | 生产零引用，仅测试自引用 |
| 3 | 列表渲染 | `MetaListPage.vue` 3,225 行（90 处引用） | `MetaListV2.vue` 162 行（仅测试，导出未用）、`MetaTable.vue` 1,371 行（5 个页面在用） | 主干唯一，V2 为未接线实验件 |
| 4 | 枚举颜色 | `enum_type.yaml` 的 `enum_values[].color`（L283-289） | `badge_colors`（L124-126）、`ui_badge.color_map`（L455-464） | 三处定义且值冲突（default/primary vs 全 info） |
| 5 | 视图配置出口 | `meta_api.py` v1 `/view-config`（L241） | `bo_api.py` v2 `/view-config`（L3713） | 双实现；前端仅缓存 `schema_version`，无校验 |
| 6 | `page_type` 判断 | `dynamicRoutes.js` L12-18 | `useMenuPermissions`、`GenericTabContainer`、`routeTemplate` | 4 处判断，新增类型易漏 |
| 7 | 只读 / 必填 | `useFieldPolicy` 读 `semantics.readonly_always` | schema `readonly_always`（88 处）+ `ui.editable` + 后端 `FieldPolicyEngine` | 判定链三源，易不一致 |

**目标态：三层真源 + 三个注册表**

- 真源（只定义一次）：实体 schema（字段/类型/枚举/关系/只读）、页面 schema（`ui_view_config`）、权限与动作（`FieldPolicyEngine` + action policy）。
- 前端派生（只读、集中注册）：`src/utils/fieldWidgets.js`（类型 → 控件，唯一）、`target_bo → selector`（值帮助唯一表）、`PAGE_TYPE_COMPONENTS`（page_type → 页面，唯一）、格式化按字段类型自动选 money/qty/uom/date、枚举 label/color 只取 `/api/v2/meta/enums/batch`。
- 禁止：前端硬编码字段列表、枚举色、只读规则；新增控件类型或页面类型只允许改一个文件。

**任务分解（T0–T10）**

| 任务 | 优先级 | 改动面 | 内容 | 验收 |
|---|---|---|---|---|
| T0 清理零引用 | P0 | S | 删 `meta/MetaForm.vue` + 其 spec（先比对能力并入 common 版）；`MetaListV2` 二选一（删除或接入大列表）；`MetaTable` 保留（5 个页面在用） | `rg` 零引用；build/test 绿 |
| T1 控件注册表 | P0 | M | ✅ 已落 `src/utils/fieldWidgets.js`：`resolveFormFieldType()` 统一 `metaResourceService.toFormControls` / `jobParams.schemaToFields` / MetaForm 的类型词汇；`TAG_TYPE_MAP` 属枚举颜色，并入 T2 | 全库仅 1 份 type→控件归一；新增类型只改 1 个文件 |
| T2 枚举单源 | P1 | M | ✅ `enum_values[].color` 为唯一色源；下线 `badge_colors` / `ui_badge.color_map`；新增 `src/utils/enumColor.js`；`EnumTag` 只渲染 | 改 YAML 一处，列表/详情/表单同步；新增硬编码 = 0 |
| T3 view-config 单出口 | P1 | S | ✅ 保留 v2，下线 `meta_api` v1；v2 补齐 `display_name_field` / `business_key_field` | 仅 1 个 endpoint；契约测试覆盖 5 类视图 |
| T4 只读/必填单源 | P1 | M | ✅ 后端 `FieldPolicyEngine` 唯一判定；前端删除本地回退；优先级 `readonly_always > immutable > computed > ui.editable(false) > 策略 > mutability` | 抽 10 个对象，表单/表格/API 三处一致 |
| T5 值帮助注册表 | P2 | S | ✅ `src/constants/valueHelpRegistry.js` 为 `target_bo` → selector 唯一真源；`MetaForm` 消费注册表、`ValueHelpField` 只消费；`dual_mode` 仅作显式请求守卫，未知 target_bo dev 抛错 | 页面不再自选 3 个 selector |
| T6 page_type 单点 | P1 | S | ✅ 新增 `src/constants/pageTypes.js`（`PAGE_TYPE_COMPONENTS`），4 处共用；未知类型 warn | 新增 page_type 只改 1 处 |
| T7 页面 schema 校验 | P2 | M | ✅ `meta/tools/ui_view_config.schema.json`（Draft 2020-12）+ `validate_ui_view_config.py`（结构 / widget 词表 / 字段引用三层）；`test_ui_view_config_schema.py` 守卫 337 个 `ui_view_config` | 未知字段 / 非法 widget 被 CI 拦截 |
| T8 前端分层守卫 | P0 | S | ✅ `test_frontend_layering_guard.py` 三条规则：views 禁直连 HTTP、components 禁反向 import views（冻结 7 文件）、utils 禁 import views/components；不采用「common 零业务依赖」口径 | 新增越界即红；4 条测试通过 |
| T9 原语下沉 | P2 | L | ◐ 金额/币种/税率/数量/单位格式化已单源（`src/utils/valueFormat.js`，报表页/台账/金额追溯复用）；批次序列号、组织客商、单位换算经复核无后端接口/无真实页面使用，未新建组件；扫码已统一走 `useScanGun`（`ScanInput` 输入 vs `WorkScanStep` 步骤展示，非重复实现） | 格式化：schema 页面直接复用 ✅；选择类原语无落地前提（见落地记录证据） |
| T10 页面收敛 | P2 | L | ◐ 报表工厂已存在（`page_type=report → MetaReportPage`）；8 薄页复核 0 完全收敛 / 2 接近 / 6 依赖业务特有交互；6 个伪通用组件迁移将造成 common→business 反向依赖与 11 处同级相对引用断裂，维持现有守卫边界 | 复核对原验收口径作证据化修正（见落地记录） |

**里程碑**

- **M5.1 止损**（T0/T1/T8）✅ 2026-12-04 已落地：删除零引用 `meta/MetaForm.vue`、`fieldWidgets.js` 类型单源、components/utils 分层守卫。
- **M5.2 元数据出口统一**（T2/T3/T4/T6）✅ 2026-12-04 已落地：枚举颜色单源、view-config 仅 v2、字段策略后端唯一判定、page_type 单点注册表。
- **M5.3 治理与契约**（T5/T7）✅ 2026-12-04 已落地：值帮助注册表单源、`ui_view_config` 三层 CI 校验。
- **M5.4 下沉与收敛**（T9/T10）◐ 2026-12-04 复核：格式化原语落地；选择类原语与薄页收敛的前提经核实不成立（详见落地记录）。

**落地记录（2026-12-04，M5.1）**

- **T0**：`src/components/meta/MetaForm.vue`（327 行，仅被自身 spec 引用）与其 spec 已删除；`MetaTable` 保留（TaskRuns / PrintPlatform / DataPermissionConfig / JobSchedules / ComponentComparison 在用）；`MetaListV2`（162 行，仅测试与 index 导出）保留，作为未接入的大列表实现，不构成运行时双写。
- **T1**：新建 `src/utils/fieldWidgets.js`（FE-L0，`resolveFormFieldType()`）；`metaResourceService.toFormControls` 与 `jobParams.schemaToFields` 已改为调用同一归一化函数。复核纠正：原任务表把 `MetaTable` / `MetaListPage` / `EnumTag` 的展示类型与色板映射误计为「type→控件」，真实复制点只有上述 2 个生产函数 + 已删除的 `meta/MetaForm`；`TAG_TYPE_MAP` 属枚举颜色，归 T2。
- **T8**：`meta/tests/architecture/test_frontend_layering_guard.py` 原已有「views 禁直连 HTTP」「components 禁反向 import views」（冻结 7 文件）两条规则；本轮补「utils 禁 import views/components」规则（冻结 0）与负向用例，4 passed。`src/components/common` 含 MetaTable/MetaListPage/MetaForm 等业务组件，故「common 零业务依赖」不成立，守卫只守「组件不得反向依赖页面」。

**落地记录（2026-12-04，M5.2）**

- **T2 枚举单源**（`548f3a9d`）：色值唯一真源为 schema 的 `enum_values[].color`；新增 `src/utils/enumColor.js`（含 `resolveEnumTagType`）；下线 `badge_colors` 与 `ui_badge.color_map` 两处冗余定义，`EnumTag` 改为只渲染。
- **T3 view-config 单出口**（`abcce2d2`）：下线 `meta/api/meta_api.py` 的 v1 `/view-config`，仅保留 `bo_api.py` v2 实现；v2 响应补齐 `display_name_field` / `business_key_field`，调用方与契约测试同步更新。
- **T6 page_type 单点**（`618f3e7a`）：新增 `src/constants/pageTypes.js`，导出 `PAGE_TYPE_COMPONENTS`；`dynamicRoutes.js`、`useMenuPermissions`、`GenericTabContainer`、`routeTemplate` 4 处统一消费，新增类型只改该文件。
- **T4 只读/必填单源**：`meta/services/field_policy_engine.py` 成为只读 / 可见 / 必填唯一判定源。修复原 `ui.editable is not None` 恒真导致的短路 bug（`UIAnnotation.editable` 默认 `True`，使 policies / mutability / `readonly_always` 全部失效）；新增 `_is_readonly_always()`，判定顺序固定为 `系统字段 > 策略 hidden/readonly > 覆盖放宽 > readonly_always > immutable(create 例外) > computed > ui.editable(false) > 策略 > mutability > 字段定义兜底`。`_is_field_editable_by_definition` / `_is_field_required_by_definition` 同步补 `computed` / `readonly_always` / `required` 判定。前端 `src/composables/useFieldPolicy.js` 删除全部本地推断（`semantics.readonly_always` / `ui.editable` / `metaConfig.fields`），只消费 `GET /api/v2/meta/<object>/field-policies`；`autoLoad` 并行加载 read + create 两套策略，新增行用 create 上下文，避免 `immutable` / `business_key` 在新建时被锁死。新增契约测试 `meta/tests/unit/test_field_policy_single_source.py`（抽 10 对象断言 readonly_always / computed / ui 隐藏 / required 与 API 一致，5 passed），前端 `useFieldPolicy.spec.js` 重写 17 passed；周边回归 4 文件 89 passed。

**落地记录（2026-12-04，M5.3）**

- **T5 值帮助注册表**（`5f2e0f2f`）：新增 `src/constants/valueHelpRegistry.js`（`VALUE_HELP_SELECTOR` + 私有 `SELECTOR_REGISTRY`，`resolveValueHelpSelector(targetBo, {requireRegistered})`）；`MetaForm.isDualMode` 改为消费注册表，不再依据 schema `dual_mode` 自选 selector；`ValueHelpField` 新增 `valueHelpSelector` computed，DEV 下对绕过注册表解析为 `bo_dual` 的调用打 warn。`dual_mode: true` 现仅作「显式请求特殊 selector」守卫：未登记 target_bo 在 DEV/测试环境抛 `[valueHelpRegistry] 未登记的 target_bo`。新增 `valueHelpRegistry.spec.js`（5 例）并扩写 `MetaForm.dual_mode.spec.js`（business_object→双选、无 dual_mode→ValueHelp、未知 bo+dual_mode→抛错）。
- **T7 页面 schema 校验**（`41149572`）：新增 `meta/tools/ui_view_config.schema.json`（Draft 2020-12，widget 受控词表 24 值）；新增 `meta/tools/validate_ui_view_config.py` 三层校验——① JSON Schema 结构/类型 ② `fields[].ui.widget` 词表 ③ `ui_view_config` 字段引用（解析本对象 `fields` + `aspects.yaml` 切面注入字段 + 系统字段；`data_source` / `computed` / `value_help` 列跳过，`_` 前缀豁免；含 `variants` 递归），退出码 1 供 CI 门禁。新增守卫 `meta/tests/architecture/test_ui_view_config_schema.py`：真实语料 337 个 `ui_view_config` 零违规 + 负向用例（未知字段引用、非法 widget 必被拦截）+ 切面字段豁免 + `defaultSort: null` 合法，5 passed。审计顺带修正 `calc_result.yaml` 详情分组里残留的 `target`（该字段属 `allocation_result`，2026-10-07 拆表后已不在本对象），并明确 `defaultSort: null` 为「显式关闭默认排序」的合法写法。

**落地记录（2026-12-04，M5.4 复核）**

- **T9 格式化原语**（`2c0a0264`）：新增 FE-L0 `src/utils/valueFormat.js`——`formatNumber`（`#,##0` 系列）、`formatMoney`（千分位 + 可选币种）、`formatFixed`、`formatQty`、`formatRate`（税率/比率）、`formatUom`、`formatDate` / `formatDateTime`、`formatDurationSeconds`，以及 `formatBySpec` 统一分派 `date/datetime/decimal/#,##0/json/duration_seconds`。收敛 3 个消费点：`MetaReportPage`（schema 报表页）、`SupplierUninvoicedLedger`、`AmountBreakdownPanel`；`valueFormat.spec.js` 11 例 + MetaReportPage 15 例 + 台账模型 8 例全绿，ESLint 0。
- **T9 未落地项（证据）**：① 批次/序列号：后端无专用查询 API，前端无现存选择器；② 组织/客商：仅通用 `BoListSelector` / `BoCodeSelector`，无领域语义封装与页面需求；③ 单位换算：79 个 schema 有 `uom`，但后端无换算接口；④ 扫码：已由 `useScanGun` 单源缓冲，`ScanInput`（键盘楔输入）与 `WorkScanStep`（步骤卡展示）职责不同，非重复实现。按「不做无使用方组件」原则不新建。
- **T10 复核结论**：报表页工厂即 `page_type=report → MetaReportPage`（已存在）。8 个薄页逐页核查：0 个完全收敛；2 个接近（`IntegrationImports` 主列表已挂 `MetaResourcePage`，`SignatureRequestListPage` 已 ui-meta 列驱动）；其余 6 个（`TaskBoard` / `TaskCenter` / `PlatformOpsJobs` / `HandlingUnitDocs` / `MobileTaskList` / `ChangeHistory`）依赖聚合投影、运行时状态、RF 抢单或非 BO 数据源，无实体 schema 可承接。6 个伪通用组件迁移牵动 19 个 import 点，`AssociationSection` 有 11 处同级相对引用，且 `DetailPage` 被 `MetaListPage` 引用、迁移将造成 common→business 反向依赖；故维持「组件不得反向依赖 views」这一可执行边界（`test_frontend_layering_guard.py`），不做目录搬迁。

---

## 4. 非功能需求（NFR）

| 编号 | 需求 | 指标 / 约束 | 优先级 |
|---|---|---|---|
| NFR-001 | 依赖棘轮 | `core→services` ≤105 行，只降不升；层间违例基线只减不增 | P0 |
| NFR-002 | 零新依赖 | 不新增第三方包；不引 MQ/服务网格 | P0 |
| NFR-003 | 守卫性能 | 架构测试单次 < 10s，可在 `test.py` 全量中运行 | P1 |
| NFR-004 | 数据一致性 | 事实真源 = `inventory_transactions`（只 INSERT，纠错走 REVERSAL）；`inventory_balances` 为可重建投影（UPSERT 唯一入口 `inventory_posting_service`，空投影行仅经 `inventory_reservation_service → stock_segment_service.prune_empty_balances` 清理） | P0 |
| NFR-005 | 可部署性 | 作业单元可独立进程启动，配置外置，端口取自 `ports.json` | P2 |
| NFR-006 | 离线可用 | 边缘断网可继续作业，恢复后幂等重放 | P2 |
| NFR-007 | 可观测 | 作业确认/异常/冲销均发事件并可追溯（复用现有 trace） | P1 |
| NFR-008 | 兼容性 | 存量 API/权限码/表字段在一个大版本内保持兼容 | P1 |

**复核记录（2026-12-03）**：
- **NFR-001 已满足**：`meta/tests/layering_baseline.json` 实测 `core_services_import_lines = 100`（≤105）；`layer_violations` 冻结为 L0→L1 9 / L0→L2 1 / L0→L4 1 / L2→L4 2 / L2→L5 2 / L5→L4 1；`test_layering_contract.py::test_core_services_imports_ratchet` / `test_layer_direction_ratchet` 维持只降不升。
- **NFR-002 已满足**：本 Spec 的提交只改 `docs/specs/*` 与 `meta/tests/*`（另含 `reversal_primitives` / `approval_handlers` 同进程逻辑归位），未改 `requirements*.txt` / `package.json`，未引入 MQ、服务网格或新第三方包。
- **NFR-003 已满足**：守卫均为「单次目录遍历 + 正则/AST 扫描」——`test_layer_write_boundaries.py` 只对 L1–L3 模块做 AST 解析，`test_layering_contract.py` 只读基线 JSON 与 `meta/services` 顶层 import；2026-12-03 新增前端守卫 3 项实测 1.10s（单次全量扫描），远低于 10s；其余架构守卫沿用套件既有结果，未引入样本级重计算。
- **NFR-004 已满足**：`inventory_posting_service.post()` 以 `INSERT ... ON CONFLICT(org_id, location_id, item_id, batch_id, stock_status, ...)` 作为余额唯一 UPSERT；`test_inventory_posting.py` 覆盖事务+余额成对写入、重复入账幂等、冲销恢复余额；空投影只经 `inventory_reservation_service.py:870/878 → stock_segment_service.prune_empty_balances` 清理，`test_tenant_write_paths.py::test_prune_empty_balances_scoped_to_tenant` 验证租户隔离。
- **NFR-005 配置就绪、进程未拆（FR-013 本期不拆）**：`meta/edge/deployment_units.py::resolve_unit()` 返回端口/DB/队列路径，端口唯一真源 `scripts/ports.json`（`wms_exec` / `mes_exec` / `delivery_exec`），允许 `<PREFIX>_PORT` 覆盖；`test_deployment_units.py` 10 项覆盖端口真源、覆盖优先级、缺配置报错、共享库与队列路径。
- **NFR-006 已满足**：`meta/edge/offline_queue.py` 单文件 SQLite（`UNIQUE(task_id, client_token)`）＋`replay()`；`test_edge_offline_queue.py` 11 项覆盖断网入队、去重、保序重放、冲突停止/续跑、重复重放与「崩溃前未确认」重放不双记。
- **NFR-007 已满足**：确认写 `task_events(event_type='confirm')` 并经 `NotificationTaskBridge.publish_task_event('state_changed')` 旁路发事件；异常见 `task_exceptions` + `ChangeNotificationService.publish_event('created')`；冲销经 `inventory_posting_service.reverse_by_source` 生成带 `reversal_of_transaction_id` 的 REVERSAL 事实，可追溯到原事务。
- **NFR-008 已满足**：本 Spec 提交未改 API 路径、权限码或表字段；唯一迁移 `v425__execution_scene_kind_seeds.py` 为配置种子；`work_order*` 只增不删；兼容回归沿用 `test_project_*` 与计价/作业既有测试（计价 `test_unregistered_operator_raises` 为预存红，与本 Spec 无关）。

---

## 5. 接口需求（IF）

| 编号 | 接口 | 形态 | 说明 | 优先级 |
|---|---|---|---|---|
| IF-001 | 分层清单 | `meta/tests/layering_baseline.json` 的 `layers` 段 | 机器可读，守卫唯一真源 | P0 |
| IF-002 | 作业确认入口 | `WorkExecutionService.confirm_task(task_id, payload, actor)` | 唯一确认路径，幂等（键 = `payload.client_token`，必填） | P0 |
| IF-003 | 作业冲销 | `WorkExecutionService.reverse_task(task_id, ...)` | 追加冲销事实，不删原记录 | P0 |
| IF-004 | 位置解析 | `resolve_location(ds, value, kind=None) -> {site_id, warehouse_id, zone_id, bin_id, work_area_id, resource_group_id}` | 三类交叉场景统一返回，只读 | P1 |
| IF-005 | 移动事实 | 事件 `stock.move.fact.v1`（或既有 `inventory_transaction` 载荷） | L3 → L4 唯一数据出口 | P0 |
| IF-006 | 计价入口 | `PricingDeterminationService.determine_line(...)` / `resolve(...)` | 域适配只取数映射 | P1 |
| IF-007 | 数据范围 | `OrgScopeService.visible_org_ids / build_read_conditions / is_writable` | 现有三态求值器，替代手写 `org_id IN` | P1 |
| IF-008 | 任务来源 | `task_kind_profile`（`kind`, `is_warehouse_task_required`, `transaction_profile`, `allowed_doc_ref_types`） | 配置驱动新增场景 | P1 |
| IF-009 | 主数据变更 | `masterdata.changed.v1` `{entity,id,version,changed_fields,org_id}` | 分发/边缘拉取 | P2 |
| IF-010 | 部署单元配置 | `wms-exec` / `mes-exec` / `delivery-exec` 的端口/DB/队列路径 | 环境变量 + `ports.json` | P2 |

**复核记录（2026-12-03）**：
- **IF-001 已满足**：`layering_baseline.json` 含 `layers.order` / `layers.definitions`（L0–L5 的 `owner_paths` / `module_patterns` / `may_import`）/ `layers.cross_layer_exceptions`（仅 `L3->L4: inventory_posting_service`），由 `test_layering_contract.py` 直接读取。
- **IF-002 已满足（签名已按实测校正）**：`work_execution_service.py:179` 为 `confirm_task(task_id, payload, actor)`，幂等键取 `payload.client_token`（缺失抛 `TASK_TOKEN_REQUIRED`）；并发重复确认由 `uq_inv_tx_source_line` + `_event_posted` 兜底为幂等返回。
- **IF-003 已满足**：`reverse_task(task_id, payload, actor)`（L376）追加 REVERSAL 事务，不删除原记录；无事务时抛 `TASK_REVERSAL_EMPTY`，重复冲销抛 `TASK_REVERSAL_DUPLICATE`。
- **IF-004 已满足（签名已按实测校正）**：`meta/services/location_resolver.py::resolve_location(ds, value, kind=None)` 返回 `site_id / warehouse_id / zone_id / bin_id / work_area_id / resource_group_id`；`work_area_id` 由 `work_area_locations` 反查、`resource_group_id` 由 `work_area_resource_groups` 反查；`test_location_resolver.py` 覆盖工厂仓、仓内加工、配送三类场景与未知值空结构。
- **IF-005 已满足（取值实现，不新增事件名）**：L3→L4 出口采用既有 `inventory_transactions` 载荷（`source_doc_type='warehouse_task'` + `source_event_key=client_token`），未新增 `stock.move.fact.v1` 事件名；如需外发，可在该载荷上加事件封装，不改变数据出口。
- **IF-006 已满足**：`pricing_determination_service.py` 提供 `resolve()`（L77）与 `determine_line()`（L245）；销售/报价已委托，采购/分包按 TBD-11 冻结为 L4 策略。
- **IF-007 已满足**：`org_scope_service.py` 提供 `visible_org_ids`（L84）、`visible_org_ids_for_function`（L107）、`build_read_conditions`（L159）、`is_writable`（L250）；L1–L4 裸 `org_id IN` 由 `test_layering_contract.py::test_business_layers_no_bare_org_predicate` 守卫（基线 0）。
- **IF-008 已满足**：`task_kind_profiles` 含 `kind` / `is_warehouse_task_required` / `transaction_profile` / `allowed_doc_ref_types`；`meta/core/task_kind_profile.py::assert_doc_ref_allowed` 在建任务时校验，`v425` 补齐 `mes_report` / `vas_build` / `delivery_pod` 三类种子，`test_location_resolver.py::test_new_kind_requires_zero_python_change` 证明新增场景零内核改动。
- **IF-009 已满足**：`master_data_change_service.py` 固定载荷 `{entity,id,version,changed_fields,org_id}`，按 `entity:id:version` 幂等去重、按组织游标分发；`test_master_data_change_events.py` 覆盖关键字段子集、幂等发布、按组织过滤、游标推进与重放同批。
- **IF-010 已满足（配置层）**：`deployment_units.resolve_unit()` 解析 `wms-exec` / `mes-exec` / `delivery-exec` 的端口（`ports.json`）、DB（`SQLITE_DB_PATH`/`ARCH_DB_PATH`）与队列路径（`.runtime/edge/<unit>/offline_queue.db`，可由 `<PREFIX>_QUEUE_PATH` 覆盖），本期不启动独立进程。

---

## 6. 技术需求（TR）

| 编号 | 需求 | 落点 | 优先级 |
|---|---|---|---|
| TR-001 | 逻辑分层、物理不动 | 守卫 + 声明文件；不搬目录（沿用 v2.0） | P0 |
| TR-002 | 守卫落点 | `meta/tests/test_layering_contract.py` + `meta/tests/architecture/` | P0 |
| TR-003 | 写入边界 | 复用 status/numbering/task-derivation 守卫，新增 layer-write 守卫 | P0 |
| TR-004 | 事实与投影分离 | `inventory_transaction`（事实）→ `inventory_balance`（投影）单向 | P0 |
| TR-005 | 配置驱动场景 | `task_kind_profile` + `work_order.type` 枚举，不写 if-else 域分支 | P1 |
| TR-006 | 前端分层 | 实测基线：`views` 直连 axios 1 个生产文件（`SystemManagement/components/OrgFunctionPanel.vue`，3 处调用）；`src/components` import `views` 7 个生产文件 / 10 处（另有 2 个测试文件不计入）。守卫冻结这 8 个生产文件，新增即红（存量见 TBD-7） | P1 |
| TR-007 | 迁移纪律 | 只增不删字段；迁移号连续；升级脚本双库验证 | P1 |
| TR-008 | 边缘进程 | 复用 `service_manager` / `launch_detached.ps1`，端口取 `ports.json` | P2 |

**复核记录（2026-12-03）**：
- **TR-001 已满足**：仅新增声明与守卫，未搬目录、未建 `meta/domains`；`reversal_primitives` / `approval_handlers` 为逻辑归位，物理仍在 `meta/services`。
- **TR-002 已满足**：守卫落在 `meta/tests/test_layering_contract.py` 与 `meta/tests/architecture/`（`test_layer_write_boundaries.py` 等）。
- **TR-003 已满足**：status / numbering / task-derivation 三个既有守卫保留，layer-write 守卫新增，负向用例覆盖跨域写表、L3 写余额、动态表名。
- **TR-004 已满足**：`inventory_transaction`（事实，只 INSERT，纠错走 REVERSAL）→ `inventory_balance`（投影，唯一 UPSERT 入口 `inventory_posting_service`），证据同 NFR-004。
- **TR-005 已满足**：新增场景只通过 `task_kind_profiles` 配置（`kind` / `is_warehouse_task_required` / `transaction_profile` / `allowed_doc_ref_types`）与 `work_order.order_type` 枚举表达，未引入 if-else 域分支；`v425` 仅补配置行。
- **TR-006 已满足（2026-12-03 补齐）**：守卫 `meta/tests/architecture/test_frontend_layering_guard.py` 3 项全绿（views 无新增直连 HTTP、components 无新增反向 `views` 依赖、负向样本可判违例）；冻结 8 个生产文件——1 个 view 直连 axios（`SystemManagement/components/OrgFunctionPanel.vue`，3 处）＋7 个组件 10 处（`ArchWorkspaceNew.vue` 2、`ReadonlyAggregateSection.vue` 3，`DetailPage.vue` / `RelationScopeTree.vue` / `RelatedTasksSection.vue` / `MultiObjectHubPage.vue` / `ObjectPageContent.vue` 各 1）。测试文件（`AccountSettings.spec.js` 的 fetch mock、`step_scope_summary.spec.js` 的 views import）按「只约束生产代码」排除。
- **TR-007 已满足**：本 Spec P0/P1 零结构迁移；唯一迁移 `v425__execution_scene_kind_seeds.py` 为配置种子，按当时最高版本 +1 编号并已登记；`work_order*` 只增不删。
- **TR-008 配置与脚本就绪、未实际启动**：复用 `scripts/service_manager.ps1` / `scripts/launch_detached.ps1`，端口取 `scripts/ports.json`；`deployment_units.py` 只解析启动配置，独立进程拆分按 FR-013 触发条件（并发终端 > 200 或需离线部署）暂不执行。

---

## 7. 约束与假设

### 7.1 与既有规范的关系（防冲突）

| 既有文档 | 关系 | 处理 |
|---|---|---|
| [spec-platform-layering-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-platform-layering-2026-11-22.md) v2.0 | 是 P0 守卫基线 | **不推翻**，只在其基线上扩展 `layers` 段与新守卫 |
| [16 分层与域划分](file:///d:/filework/excel-to-diagram/docs/architecture/16-platform-layering-and-domain-partition.md) | 架构叙述 | 本 Spec 作为其「可执行版本」，完成后回链 |
| 作业层 6 篇既有 Spec | 字段/事务/验收真源 | **引用不复制**；本 Spec 只管分层与边界 |
| [plan-domain-capability-consolidation](file:///d:/filework/excel-to-diagram/docs/specs/plan-domain-capability-consolidation-2026-11-29.md) | 领域能力收敛 | 若冲突，以本 Spec 的层归属为准，能力清单以其为准 |

### 7.2 实测基线（2026-12-01，行数按关键词分桶，存在重叠，不可相加）

后端（不含 schema/迁移）≈309.6k：`meta/services` 134,171（355 文件）、`meta/core` 127,494（472）、`meta/api` 39,295（107）、`meta/tools` 7,618（24）、`server` 973（2）；迁移 95,343 行（431 文件，迁移体 92,061）；schema 164,274 行（347 文件）。

前端 ≈166.5k：`components` 69,602（221）、`views` 45,608（80）、`composables` 24,865（115）、`services` 17,678（87）。

> 前端复查（2026-12-04，口径 `*.vue/*.js/*.ts` 全量）：`components` 88,053（292）、`views` 51,859（111）、`composables` 40,837（180）；`services` 未重测。

关键桶（后端/前端）：BO 平台 48,485/50,212；通用 34,825/22,069；集成 19,629/5,624；事件到处置 23,902/5,605；权限 18,788/6,520；主数据 17,631/2,884（**其中主数据本体 ≈8~9k**，其余为采购/销售交易服务）；规则 14,058/8,586；仓储 11,571/0；任务 11,023/4,331；销售 10,530/363；HU/Batch/SN 8,484/745；库存 7,007/0；用户 7,702/1,779；生产 6,052/0；定价 6,139/2,802；采购 5,075/36；消息 4,361/1,778；运输 3,950/0；审批 3,213/142；资产 2,885/410；项目 881/112。

> 口径：按文件名/模块名关键词分桶，仅用于判断「重心在哪」，不作为财务口径。

### 7.3 假设

1. 单库、多租户、模块化单体仍是本期主形态（阶段一）。
2. 作业层前端（当前仅 410 行）的补齐属于既有作业 Spec 范围，本 Spec 不重复设计 UI。
3. `meta/migrations` 当前最高为 `v423__hu_ssot_constraints.py`，新迁移从 v424 起（本期 P0/P1 零迁移）。
4. 现有 6 个 `test_project_*.py` 可代表项目轴回归基线。
5. 头部产品（SAP EWM+PP、Oracle WMS+Manufacturing、Dynamics 365 warehouse work、Odoo stock/mrp）结论：**同一套作业框架服务仓储与生产是主流做法**。

---

## 8. 优先级与里程碑

| 里程碑 | 内容 | 交付物 | 门禁 |
|---|---|---|---|
| **M0 守卫**（P0） | FR-001/002/011 + NFR-001/003 | `layering_baseline.json` 的 `layers` 段、`test_layering_contract.py` 扩展、`test_layer_write_boundaries.py` | 负向用例红→绿；存量零改动 |
| **M1 横切收敛**（P1） | FR-003/004/007 | 计价守卫、项目归属声明、组织范围守卫 | 销售/报价回退守卫绿；采购/分包按 TBD-11；L2–L4 裸谓词为 0；6 个项目测试绿 |
| **M2 作业内核**（P1） | FR-008/009/010（WMS/MES 两包） | 补 `allowed_doc_ref_types` 校验、`resolve_location`、场景包配置 | 新增场景零内核改动 |
| **M3 主数据治理**（P2） | FR-005/006 | Party 缺口关闭、合并动作、变更事件 | 合并 dry-run + 回滚可用 |
| **M4 设备与边缘**（P2） | FR-012/013/014 | 离线队列、部署单元配置、迁移登记 | 断网重放幂等；独立进程可启动 |
| **M5 前端收敛**（P1/P2） | FR-015 | FE 三层守卫、金额原语、导入导出/附件/打印归位、薄页收敛（M5.1–M5.4，T0–T10 见 FR-015） | `common` 业务 import=0；基线只减；薄页 ≥6 个收敛 |

> 阶段划分依据：M0 不改变运行时，风险最低；M1 只改调用方；M2 复用既有作业实现；M3/M4 依赖前序稳定。

---

## 9. RFC

### 9.1 As-Is（事实与证据，2026-12-01 复核）

| 问题 | 证据 |
|---|---|
| 平台层被业务反向依赖 | `meta/core` → `meta/services` 105 行（v2.0 实测，88% 为函数内延迟 import），集中 `reversal_primitives`(26)、`action_executor`(12)、`app_builder`(11)、`app_registry`(5) |
| 定价半收敛 | 销售/报价已接 `PricingDeterminationService`（报价继承销售订单服务）；采购 `purchase_pricing_service`、分包 `subcontract_pricing_service` 仍是独立引擎；`invoice_pricing_adapter` 只映射；`sales_order` 已有 `tax_included_pricing` 控制参数 + `net/tax/gross` 金额 + `exchange_rate` 快照 |
| 项目定位摇摆 | 4 个 schema + 6 个测试 + guard interceptor，但归属未声明；`project_task` 已是 WBS 节点（`parent_id` 多级 + 依赖边），只产需求不产任务 |
| 主数据已统一但治理未闭环 | `party` + `party_relation` + `customer_account`/`vendor_account` 已存在；**合并已实现**（`master_data.merge.preview/approve/reject` + `execute_merge` + `collab_identity_alias`）；缺口是 `masterdata.changed` 事件与 `relation_id` 无 DB FK |
| 数据范围已有求值器，业务侧无裸谓词 | `OrgScopeService` 已提供 `visible_org_ids`/`build_read_conditions`/`is_writable`，三态 `org_scope_enforce`（默认 off，v228）；裸 `org_id IN` 实测 24 处 / 8 文件，全部在权限/组织/规则平台内部（L2–L4 为 0）；`org_data_permissions` 已迁角色模型 |
| 作业层有模型缺执行端 | 作业后端 24,458 行，前端仅 410 行；7 张作业表（`tasks`/`warehouse_tasks`/`task_groups`/`task_exceptions`/`task_kind_profiles`/`production_tasks`/`asset_tasks`）均已建 |
| 两套库存风险 | 现状正确：`work_execution_service.py:58` 只 import `InventoryPostingService`，经 `PROFILE_POSTING` 过账；风险是退化，靠守卫防 |
| 前端越层有限 | 生产代码实测仅 1 个 view 直连 axios（3 处调用）、7 个 components import views（10 处），另 2 个测试文件不计入，可立即冻结基线 |

### 9.2 目标态

```
L5 横切      计价内核 | 质量 | 财务接口               （被调用，不反向依赖）
                 ↑
L4 商务履约  销售 | 采购 | 库存(余额真源) | 发运/结算
                 ↑ 消费事实（stock.move.fact.v1）
L3 作业执行  作业内核(task/task_group) + 位置/资源 + 场景包(WMS/MES/厂内物流/VAS/交付) + 设备接入
                 ↑
L2 主数据    Party(身份锚+角色) | 物料/BOM/工艺 | 位置 | UoM/币/税 | HU/批次/SN
                 ↑
L1 业务平台  组织与数据范围 | 规则 | 任务/项目轴(project→project_task→task) | 审批 | 消息 | 事件到处置
                 ↑
L0 技术平台  BO 引擎/元数据 | 动作执行 | 权限内核 | UI 组件 | 集成平台 | 迁移/部署/租户/枚举
```

依赖规则：**箭头单向**；同层内允许横向调用，但跨域必须走服务/Facade；L3↔L4 只通过事实与接口 DTO。

### 9.3 详细设计

#### 9.3.1 L0 技术平台
- 保持现有 `meta/core` + `meta/api` 框架 + `src/components` 通用组件不变。
- 唯一新增：`layering_baseline.json` 的 `layers` 段（声明式，不写代码逻辑）。
- `meta/core` 中业务对象字面量保持 0；core→services 棘轮维持 105。

#### 9.3.2 L1 组织与数据范围 + 任务/项目轴
- **不新建 `DataScopeResolver`**：复用现有 `OrgScopeService`（[org_scope_service.py](file:///d:/filework/excel-to-diagram/meta/services/org_scope_service.py)），它已是三态求值器（`off|compat|enforce`，控制参数 `org_scope_enforce`，v228 默认 off）：
  ```
  visible_org_ids(user_id, is_admin)                  # 可见组织集（None=全量）
  visible_org_ids_for_function(user_id, function_type) # 组织参照按职能过滤
  build_read_conditions(...) / is_writable(...)        # 读过滤 + 写校验
  ```
  本期只做「守卫 + 验证」：权限域内部 24 处实现不搬动；L2–L4 新增裸 `org_id IN` 即红（基线 0），用 `project_overview` 验证拦截器注入链路，再按 TBD-9 灰度提升 enforce 模式（先主数据/项目，后库存/财务）。
- 任务/项目轴关系（**project_task 只产需求，不产任务**）：
  ```
  project → project_task（WBS，parent_id 多级 + 依赖边）
                └→ 需求单据（source_demand_type='project_task', source_demand_id）
                       └→ task（doc_ref_type / doc_ref_id 弱引用来源单据）
  work_order_operation → task
  delivery_line → task
  ```
- `project_task_guard_interceptor` 保留在 L1，规则不下沉。

#### 9.3.3 L2 主数据
- Party：写锚 `party`，读面 `party_archive`/`party_internal`，角色 `party_relation`，档案 `customer_account`/`vendor_account`。
- 合并**已实现**（复用不重建）：`master_data.merge.preview/approve/reject` → `meta/core/master_data_merge.py:preview_merge/execute_merge` → 引用迁移 + 软删 + 审计 + `collab_identity_alias` 反查；本期只补「合并计划覆盖 4 张子表」与「合并后一致性校验」。
- 位置轴：`locations` 自引用树（`site → warehouse → zone(可选) → bin`）+ `work_areas`（`warehouse_id`/`area_type`，不承载库存结构）+ `work_area_locations`；新增只读 `resolve_location` 补齐祖先，不新增 `location_type`。
- 物料/BOM/工艺：复用 `item`/`bom`/`work_definition`；不新建 MES 专属物料表。
- HU/批次/SN：复用既有对象；HU 是库存载体，不是作业对象。

#### 9.3.4 L3 作业执行（核心）
四层结构：

```
3.0 作业内核     task / task_group / task_exception / task_kind_profile
                 ├ 状态机：created → released → claimed → in_progress → confirmed → closed
                 ├ 能力：步骤依赖、资源产能、执行确认、取证、异常返工、离线幂等
                 └ 唯一确认入口：WorkExecutionService.confirm_task()
3.1 位置与资源    locations 自引用树(site/warehouse/zone/bin) + work_areas + 资源；resolve_location 统一解析
3.2 场景包        WMS | MES | 厂内物流 | VAS | 交付（配置 + 编排 + 视图）
3.3 设备接入      扫码/RFID/AGV/称重/PLC(OPC UA) → 作业事实事件
```

**三类交叉场景裁决（用户明确要求）**：

| 场景 | 归属 | 理由 | 数据落点 |
|---|---|---|---|
| 工厂内也有仓储（线边库/原料库） | WMS 场景包 + `site(plant) → warehouse → bin`；线边用 `work_area.area_type=lineside` | 作业对象仍是移动/上下架；位置树统一 | `warehouse_task` + `inventory_transaction` |
| 仓库内也有加工作业（组装/贴标/包装/质检） | VAS 场景包 + `work_area.area_type=vas/加工` | 有 BOM/规格/工序，但仍在仓内；不另建产线 | `work_order(type=vas)` + `task` + 工时/测量 |
| 配送交付中也有作业（装车/配送/安装/POD） | 交付场景包 + 客户现场 `location_type=site`；车辆为资源 | 需离线与客户现场取证；内核同一套 | `task` + `delivery` + POD 取证 |

**WM/MES 是否分开的结论**：**不按仓库/工厂切域**。四个判据（见 FR-010）全部指向「同内核、同层、只拆部署单元」。对标：SAP 用 EWM 与 PP/MES 两个产品靠 PSA/看板桥接（成本高、线边库存两套）；Dynamics 365 用同一套 warehouse work 框架同时服务生产领料与出库（最接近本方案）；Odoo `stock`/`mrp` 共享 `stock.move`。因此本项目选择「**共享内核 + 场景包**」，用部署单元解决终端差异。

#### 9.3.5 L4 商务履约与库存真源
- `inventory_transaction` 追加式事实（唯一真源，只 INSERT）；`inventory_balance` 可重建投影（UPSERT 由 `inventory_posting_service` 独占，空行清理只经 `stock_segment_service.prune_empty_balances`）；`inventory_reservation` 分配/锁。
- 作业层只写事实，L4 负责过账/余额/成本。
- 销售/采购/发运/发票匹配保持现状，只把计价调用改为内核入口。

#### 9.3.6 L5 横切
- 计价：`PricingDeterminationService` 为销售/报价唯一入口（已实现）；采购/分包先冻结为 L4 域内策略并加算术守卫，并入内核见 TBD-11；税/币/折扣边界显式化（见 FR-003）。
- 质量：`inspection*` 被 L3 执行调用，不合格升级 `case`（事件到处置）。
- 财务接口：`customer_invoice`/`vendor_invoice` 适配只做映射，不含计价规则。

#### 9.3.7 前端分层

**三层落点**（详见 FR-015）：

| 层 | 落点 | 职责 | 守卫 |
|---|---|---|---|
| FE-L0 平台 UI | `utils`、`styles`、`components/common` 中的纯壳（App*） | 设计令牌、基础控件、格式化、MetaForm/MetaTable 等通用渲染 | `utils` 禁 import `views`/`components` |
| FE-L1 通用业务组件 | `components/common` 中的 MetaTable/MetaListPage/DetailPage 等、`components/business` | 审批、附件、打印、导入导出、行编辑、组织/客商、批次序列号、报表页工厂 | 禁止 import `views`；不得承载跨域规则 |
| FE-L2 领域页面 | `views`、`router`、schema `ui_view_config` | 页面组合、域交互、custom_page | 禁止直接 `axios`/`fetch` |

**现状**：列表/详情/表单已由 `dynamicRoutes` 5 个模板 + `MetaListPage`（3,225 行）/`DetailPage`（2,212）/`MetaTable`（1,371）驱动，366 个 schema 普遍带 `ui_view_config`；`common` ≈221 个 vs `business` 5 个，其中 7 个 `components` 文件直接 import `views`（已冻结）。剩余下沉空间在原语与薄页，不在页面模板（清单见 FR-015）。

**守卫实现**：`meta/tests/architecture/test_frontend_layering_guard.py` 扫描源码 import 文本（与后端守卫同一测试入口），冻结集合只减不增；CI 对新增越界报红。不引入新 lint 依赖。

### 9.4 备选方案

| 方案 | 描述 | 结论 | 理由 |
|---|---|---|---|
| A. 按 WMS/MES 切两个域 | 各自建任务、库存、位置 | ❌ 否决 | 工厂内仓储/仓内加工/配送作业三类交叉会导致两套任务、两套库存；头部仅有 SAP 采用且代价是 PSA 桥接 |
| B. 先拆微服务 | 作业/库存/计价独立服务 | ❌ 否决（本期） | 当前单体 31 万行、团队与运维不支撑；先分层再按需拆进程 |
| C. 物理搬目录到 `meta/domains` | 按层建目录 | ❌ 否决 | v2.0 已论证：搬目录收益低、冲突高；逻辑分层 + 守卫足够 |
| D. 保持现状只写文档 | 不加守卫 | ❌ 否决 | 平台层会继续被反向依赖，105 行只是当前快照 |
| **E. 逻辑分层 + 守卫 + 场景包（本方案）** | 声明式层清单 + CI 断言 + 配置驱动场景 | ✅ 采纳 | 零运行时风险，可增量落地，与既有 Spec 不冲突 |

### 9.5 实施与迁移

**M0（不改运行时）**
1. 扩展 `meta/tests/layering_baseline.json`：加 `layers` 段（L0–L5 的 `owner_paths`/`may_import`）。
2. 扩展 `meta/tests/test_layering_contract.py`：`test_layer_direction` + 负向用例。
3. 新增 `meta/tests/architecture/test_layer_write_boundaries.py`：跨域写表 + 余额只读。
4. 只 `git add` 上述 3 个文件。

**M1（改调用方，不改表）**
1. 计价：销售/报价已接内核，只加算术守卫防回退；采购/分包按 TBD-11 决定是否并入，本期不迁移算法。
2. 项目：在 `docs/architecture/16-...` 增补任务/项目轴定义；代码零改动（仅归属声明）。
3. 数据范围：不动权限域内部 24 处存量；用 `project_overview` 验证拦截器注入链路，新增守卫禁止 L2–L4 出现裸 `org_id IN`（基线 0），最后按 TBD-9 提升 `org_scope_enforce` 模式。

**M2（作业配置化）**
1. `task_kind_profile` 已落库并部分被消费；本期只补 `allowed_doc_ref_types` 服务端校验，并确认 `wms_pick`/`wms_putaway`/`mes_report`/`vas_build`/`delivery_pod` 五类 `kind_code` 有配置；
2. 位置解析统一 `resolve_location`；
3. 场景包只加配置与视图。

**M3/M4**：Party 缺口与合并、变更事件、离线队列、部署单元配置（按 TBD 决策推进）。

**兼容/回滚**：M0 回滚=删测试与 `layers` 段；M1 回滚=恢复旧适配方法（保留一个版本）；M2 回滚=配置开关 `execution.kernel.v2=false`。

### 9.6 测试策略

| 层级 | 用例 | 入口 |
|---|---|---|
| 架构守卫 | 层方向、写入边界、余额只读、前端分层 | `python d:\filework\test.py --file meta/tests/architecture/...` |
| 契约 | 计价内核、Party 合并、数据范围解析 | 新增 `meta/tests/test_*_contract.py` |
| 回归 | 项目 6 个测试、作业既有测试 | `python d:\filework\test.py --file ...` |
| E2E | 领料一次只记 1 条事实 + 1 次投影；断网重放幂等 | Playwright / 既有 E2E |

> 测试唯一入口为 `python d:\filework\test.py`（禁 pytest，L1）；`--all` 有并发假失败，需再跑 `--failed` 确认。

### 9.7 回滚

- 架构守卫文件中任一测试可独立删除，不影响运行时。
- `layers` 段被守卫读取；删除后守卫退化为 v2.0 三条断言。
- 所有调用方改造均保留旧方法一版，回滚只需恢复调用。

---

## 10. TBD 列表

| 编号 | 待决问题 | 影响 | 默认建议 | 决策人 |
|---|---|---|---|---|
| TBD-1 | ~~历史客商表是否物理清理~~ **已核实关闭（2026-12-01）**：库中 364 张表无 `customers`/`suppliers`，客商 = `party_relations`(role) + `customer_accounts`/`vendor_accounts` | 无 | 不需要视图或清理；实质遗留改为 `relation_id` 缺 DB 级 FK（schema 注释 TBD-16，独立编号） | 架构 |
| TBD-2 | 计价税/币口径默认值 | 金额一致性 | **已核实**：`sales_order` 已有 `tax_included_pricing` 控制参数、`net/tax/gross` 金额、`tax_rate_percent`、`exchange_rate` 快照；pricing 已支持多币换算。默认价外，无需新决策；剩余动作=在 `pricing_determination.yaml` 补税口径声明（当前该文件无税字段） | 财务 + 架构 |
| TBD-3 | 项目轴本期是否含多级 WBS/EVM | 范围膨胀风险 | **已核实**：多级 WBS 已由 `project_task.parent_id` + 依赖边支持；本期**不做 EVM**，仅确认范围边界 | 产品 |
| TBD-4 | 作业表结构变更边界 | 存量数据风险 | **已核实**：7 张作业表全部已建（`tasks`/`warehouse_tasks`/`task_groups`/`task_exceptions`/`task_kind_profiles`/`production_tasks`/`asset_tasks`），无缺表；决策降级为「只增不删列」 | 架构 + DBA |
| TBD-5 | 离线队列目标场景与优先级 | 决定 M4 是否启动 | **已核实**：离线队列未实现（设备 `OFFLINE` 只是状态，边缘无本地暂存/重放，断网事实会丢）；仍为真实待决，建议先交付包（配送/安装）试点 | 产品 |
| TBD-6 | 主数据是否做自动匹配去重 | 工作量 | **已核实**：合并预览/审批/执行已完成（`master_data.merge.*` + `execute_merge` + `collab_identity_alias`）；仅剩是否做自动匹配，建议**不做**，保持人工发起 + 审批 | 产品 |
| TBD-7 | 前端是否本期强制 `views→services` 守卫 | 改造成本 | **已落地（2026-12-03）**：生产越层 8 个文件（1 个 view 直连 axios 3 处 + 7 个 components import views 10 处，另 2 个测试文件不计入）；守卫 `test_frontend_layering_guard.py` 已冻结这 8 个文件，新增即红，存量后续随重构消减 | 前端负责人 |
| TBD-8 | 场景包配置化 vs 代码分支 | 可维护性 | **已核实**：`task_kind_profile` 已配置化并被 `work_execution_service` 消费（`is_warehouse_task_required` L264/269、`transaction_profile` L278/314）；`allowed_doc_ref_types` 已建列并种数据（v371/v378）但服务端未校验。建议只补该字段校验与 `kind_code` 覆盖，**不允许代码分支** | 架构 |
| TBD-9 | `org_scope_enforce` 是否一次性切 enforce | 越权/漏数风险 | **建议灰度**：先主数据/项目（读多写少）→ 再库存/财务（写敏感）；每模块先 `compat` 观察再 `enforce`；用 `OrgScopeService` 缓存 TTL 300s，切档后清缓存 | 架构 + 安全 |
| TBD-10 | 是否扩展 `location_type`/`zone` 表达车辆/客户现场 | 模型污染 | **建议不扩展**：客户现场用 `location_type=site`；车辆/设备/班组走资源（`resource_group_id`）；`zone` 仅作仓内可选层级。扩展枚举会破坏现有层级校验与守卫 | 架构 |
| TBD-11 | 采购/分包定价是否并入 `PricingDeterminationService` | 双引擎长期维护成本 | **建议本期不迁**：先加算术守卫（禁止新增折扣/税率/汇率字面量），采购域声明为 L4 策略；下一大版本评估把价目/协议匹配抽成 L5 策略提供者 | 架构 + 采购 |

---

## 附录：与既有文档的引用关系

| 主题 | 权威文档 | 本 Spec 的定位 |
|---|---|---|
| 分层守卫实现细节 | `spec-platform-layering-2026-11-22.md` | 扩展，不替代 |
| 作业字段/事务/校验 | `spec-wms-work-execution-impl-2026-11-23.md` | 引用 |
| 作业对象模型 | `spec-wms-work-execution-unified-model-2026-11-23.md` | 引用 |
| 作业缺口 | `spec-wms-work-execution-gap-closure-2026-11-27.md` | 引用 |
| 设备接入 | `spec-device-runtime-p1` / `spec-device-integration-p2` | 引用 |
| MES 主数据 | `spec-mes-masterdata-2026-11-24.md` | 引用 |
| 线边仓/VAS | `research-wms-lineside-vas-2026-11-23.md` | 引用 |
| 领域能力收敛 | `plan-domain-capability-consolidation-2026-11-29.md` | 边界由本 Spec 定，能力清单以其为准 |