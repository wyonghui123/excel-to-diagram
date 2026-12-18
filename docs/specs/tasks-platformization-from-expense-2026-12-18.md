# 平台化改造清单（源自费控 BO P0/P1 实践）

> 版本：v0.1 ｜ 日期：2026-12-18 ｜ 状态：待评审
> 来源：[spec-finance-expense-control-2026-12-18.md](./spec-finance-expense-control-2026-12-18.md) 的实现复盘
> 定位：把费控域已验证、但当前落在 BO 服务内的通用能力，按「复用现有平台 → 补齐平台通用件 → 跨域验证」三批收敛。
> 约束：不新增第二套真源；优先扩展现有平台服务；BO 状态图/字段/规则类型留在 YAML 或领域层；不跨 Agent 改动未授权文件。

> **实施状态（2026-12-18）**：Wave 1 P0（PF-01 ~ PF-07）已首轮落地，新增平台模块 `meta/core/domain_error.py`、`meta/core/domain_repo.py`、`meta/core/action_handler.py`、`meta/services/document_state_service.py`、`meta/services/approval_workflow_service.py`、`meta/services/sod_service.py`，并新增回归 `meta/tests/service/expense/test_platformization_p0.py`（8 passed）。
> 首轮边界：① PF-01 已接入 claim/request/advance/payment/budget/policy/card_transaction 主状态迁移，顶层 `transitions` 与 `rules` 仍需后续合并为单一声明（当前以测试保证顶层边均被 rules 覆盖）；② PF-02 已统一审批人解析与任务门面，费控审批策略继续由费控政策规则承载，未强行切换 `DocumentApprovalResolver`；③ PF-05 审计封装暂保持 `audit_logs` 现有列语义，后续再评估迁移到 `AuditService` 契约；④ Wave 2（PF-08 ~ PF-17）与 Wave 3（PF-14 ~ PF-16）已由下方状态块记录落地情况。

> **Wave 2 实施状态（2026-12-18）**：P1（PF-08 ~ PF-13、PF-17）已首轮落地，新增平台模块 `meta/services/policy_engine_service.py`、`meta/services/review_finding_service.py`、`meta/services/automation_governance_service.py`、`meta/services/verification_adapter.py`、`meta/services/data_scope_resolver.py`、`meta/migrations/_seed_helper.py`，并新增回归 `meta/tests/service/expense/test_platformization_p1.py`（11 passed）。
> 边界与遗留：① PF-08 规则求值器注册表不内置费控规则类型；费控 `expense_policy_service` 仅注册维度/范围匹配并委托平台引擎；② PF-09 边界结论：平台既有 `exception_queue` / `hu_exceptions` 属于集成/领域异常队列，不与审核 finding 合并写入；跨域验证前不新增第二套 finding 表，由 `FindingSpec` 绑定 `expense_compliance_findings`，处理动作/守卫/审计/幂等/投影回调上收平台服务；③ PF-10 自动化模式与阈值唯一读取 `control_parameter_defs`，金额/类别白名单与抽检比例唯一由政策规则承载，决策台账复用 `audit_logs` 结构化 new_value（含输入快照/规则命中/结果/抽检/人工复核要求），随机源可注入；④ PF-11 Provider 协议与幂等验真存储已平台化，费控仍仅引用 `attachment_id` 及验真元数据，`receipt_status` 由投影重算；⑤ PF-13 v603/v604 枚举/权限/控制参数/菜单 seed 与 verify/rollback 共用 `_seed_helper`，保持迁移语义不变；⑥ PF-17 预算 YAML 已补 `action_runtime`（CRUD/activate/close），费控业务动作路由改为 `require_action_permission` 读取 YAML 声明权限，预算页列/标签/枚举/动作标签与显隐改为消费由 YAML 生成并校验的 `src/generated/expenseViewMetadata.json`；标准 CRUD/只读路由仍保留 `require_permission`，静态定制页路由与菜单一致性以测试校验（未改为动态生成路由）。

> **Wave 3 实施状态（2026-12-18）**：P2（PF-14 ~ PF-16）平台通用件已落地并完成通用 Provider 测试与费控回归，新增平台模块 `meta/services/budget_limit_service.py`、`meta/services/external_transaction_service.py`、`meta/services/summary_report_service.py`，并新增回归 `meta/tests/service/expense/test_platformization_p2.py`（3 passed）。边界：① PF-14 平台不新增通用预算表，费控预算表仍为唯一定义源，用量由 `ExpenseBudgetUsageProvider` 动态聚合；② PF-15 不新增流水表，费控卡流水通过 `ExternalTransactionSpec` 绑定现有表并复用导入去重、状态动作与认领守卫框架；③ PF-16 报表聚合统一经 `SummaryReportService` + `DataScopeResolver`，费控 `team_summary` 响应结构保持不变；④ 跨域（采购/项目/资金）真实消费者接入仍需后续由对应域验证后再抽象扩展。

---

## 0. 总览

| 批次 | 编号 | 能力 | 类型 | 费控现状（证据） | 目标落点 |
|---|---|---|---|---|---|
| P0 | PF-01 | 单据状态流转 | 复用/收口 | `_transition` 手写于 [expense_advance_service.py](../../meta/services/expense_advance_service.py#L128)，另见 claim/card/payment | `DocumentStateService.transition()` |
| P0 | PF-02 | 审批闸门与任务 | 复用/收口 | `_create_approval_task` 两处重复（[expense_service.py](../../meta/services/expense_service.py#L918)、[expense_advance_service.py](../../meta/services/expense_advance_service.py#L86)），经理查找自写 | `DocumentApprovalGate` + `ApprovalTaskService` + 审批人路由 |
| P0 | PF-03 | 单据取号 | 复用现有 | `_fallback_no` 多处重复，手工拼前缀 | `DocumentNumberService.allocate_or_fallback` |
| P0 | PF-04 | Action handler 模板 | 复用现有 | 5 个服务各写 `_handler_ds/_handler_actor/_run_handler`（共 14 处） | `action_runtime_loader` 通用执行 / 平台 handler 装饰器 |
| P0 | PF-05 | 领域服务基础封装 | 收口 | `expense_common.py` 内混装租户/审计/outbox/参数/汇率/舍入 | 平台 `DomainServiceSupport` / repository helper |
| P0 | PF-06 | 错误码与 HTTP 映射 | 收口 | `expense_common.ERROR_HTTP`、`error_mapping`、API `_ERROR_STATUS` 三处维护 | 平台 `DomainError` + 错误注册表 |
| P0 | PF-07 | SoD 职责分离 | 新增通用件 | `_sod_check` 在 [expense_advance_service.py](../../meta/services/expense_advance_service.py#L108) 自写 | 平台 `sod_service.assert_separated()` |
| P1 | PF-08 | 政策规则引擎 + 快照 | 新增通用件 | `expense_policy_service` 规则匹配、优先级、生效期、快照冻结 | 平台 `PolicyEngineService` + 可插拔规则求值器 |
| P1 | PF-09 | 合规发现/审核动作框架 | 新增通用件 | `expense_compliance_finding` + `waive/short_pay/adjust/return/reject/recheck` + 投影 | 平台 `ReviewFindingService`（或与 exception_queue 合流） |
| P1 | PF-10 | AI 辅助审核与自动化治理 | 新增通用件 | [expense_ai_review_service.py](../../meta/services/expense_ai_review_service.py) 的 `suggest/half_auto/full_auto`、抽检、AI 草稿 | 平台 `AutomationGovernanceService` |
| P1 | PF-11 | 外部票据/OCR/验真适配 | 扩展平台 | [expense_document_service.py](../../meta/services/expense_document_service.py) 幂等验真、指纹查重、OCR 建议 | 扩展 attachment / document extraction 平台域 |
| P1 | PF-12 | 数据范围解析 | 新增通用件 | `team_summary` + `_actor_employee_id` 自行推导经理/组织范围 | 平台 `DataScopeResolver` |
| P1 | PF-13 | 迁移元数据种子 helper | 新增通用件 | v603/v604 重复枚举/权限/菜单/控制参数/verify/rollback 样板 | 迁移公共 seed helper 或 YAML 生成 seed SQL |
| P1 | PF-17 | 元数据声明覆盖与 UI/权限驱动 | 收口/扩展 | claim 权限/API/migration 各写一份；budget 无 action_runtime；预算页/路由与 ui_view_config/菜单并存 | YAML 动作/权限/UI 单源 + 通用执行器/渲染器 |
| P2 | PF-14 | 动态预算/额度预检 | 新增通用件（跨域验证） | [expense_budget_service.py](../../meta/services/expense_budget_service.py) 动态用量 + block/warn 预检 | 平台 `BudgetLimitService` + 用量 Provider 协议 |
| P2 | PF-15 | 外部流水导入/认领/核销 | 新增通用件（跨域验证） | [expense_card_service.py](../../meta/services/expense_card_service.py) 幂等导入、唯一认领、争议/冲正 | 平台 `ExternalTransactionService` |
| P2 | PF-16 | 通用汇总报表聚合 | 新增通用件（跨域验证） | `team_summary` 手写聚合 SQL 与响应结构 | 平台通用 summary/report 查询框架 |

**批次纪律**

- Wave 1（PF-01 ~ PF-07）：先消除费控当前最明显的重复，不改业务口径。
- Wave 2（PF-08 ~ PF-13）：补齐跨 BO 高复用框架；每项先沉淀接口与测试，再迁移费控消费者。
- Wave 3（PF-14 ~ PF-16）：需至少一个其他域（采购/项目/资金）共同验证后再平台化，避免过度平台化。
- 关联平台既有规范：[spec-domain-platformization-2026-11-22.md](./spec-domain-platformization-2026-11-22.md)、[spec-platform-common-capabilities-2026-11-16.md](./spec-platform-common-capabilities-2026-11-16.md)、[spec-platform-document-extraction-2026-12-02.md](./spec-platform-document-extraction-2026-12-02.md)、[spec-platform-attachment-2026-11-13.md](./spec-platform-attachment-2026-11-13.md)。本清单不得与既有平台的决策重复或冲突。

### 0.1 单一事实（SSOT）红线

1. **设计期配置唯一真源 = BO YAML**：状态图、字段、枚举、动作/权限、编号、审批声明、UI 配置只在 YAML 声明一次；`generated_schema.sql`、`tenant_tables_generated.py`、`uid_type_codes.yaml`、schema 基线、迁移动态 seed 均由生成器产出或由 lint 校验与 YAML 一致。服务、API、前端、测试不得各自维护第二份状态白名单、权限字符串、枚举常量或 seed 常量。
2. **运行时业务配置只进一处 DB 表/注册表并保留版本与快照**：优先级固定为「单据已冻结快照/实例 > 组织控制参数 > 元数据默认值」；默认值只在 `control_parameter_defs`（YAML seed 生成）定义一次，代码字面量只允许作为“表缺失时的测试兜底”，不得成为第二份业务默认值。同一开关不得同时存在于控制参数、政策规则、YAML、服务默认值多处。
3. **事实与投影分离**：业务事实表（报销/申请/预支/流水/验真/finding/决策台账）只由唯一领域服务事务写入；派生字段/单据缓存状态（汇总金额、预支余额、`approval_status`、`receipt_status` 等）只能由单一投影服务写入，并提供 rebuild/verify 校验，不允许反向覆盖事实表。用量类数据（预算）保持动态聚合，不落 `used/reserved` 计数器。
4. **复用既有平台入口，不另造同名机制**：状态 → `state_machine_loader` + `bo_framework`/状态服务；审批 → `DocumentApprovalResolver`/`DocumentApprovalGate` + `ApprovalTaskService`；取号 → `DocumentNumberService`；动作 → `action_runtime_loader`/`action_audit`；附件/抽取/验真 → attachment / document extraction 平台域；参数 → `ControlParameterResolver`；审计/事件 → `AuditService`/`event_outbox`；数据范围 → `DataScopeResolver`（PF-12 建设）。禁止新增平行审批、状态、审计、异常队列或预算表。

### 0.2 事实归属矩阵

| 事实 | 唯一真源 | 读取/写入约束 | 禁止 |
|---|---|---|---|
| 状态图 / 字段 / 枚举 / 动作权限 / 编号 / UI | BO YAML | 仅 loader / generator / 通用执行器消费 | 服务/API/前端手工维护副本 |
| 控制参数定义与默认值 | `control_parameter_defs`（YAML seed 生成） | 统一经 `ControlParameterResolver` 读取 | 服务代码字面量第二份默认值 |
| 运行时政策 / 规则 / 治理配置 / 预算 / 卡片配置 | 对应领域配置表（版本化 + 提交快照冻结） | 配置服务唯一写；单据引用快照 | 同一开关在控制参数/政策规则/YAML 重复表达 |
| 单据事实（报销/申请/预支/流水/验真/finding/决策台账） | 各自事实表 | 唯一领域服务事务写入 | 由投影/报表反写事实表；平行第二套 finding/异常表 |
| 派生字段（汇总金额、预支余额、票据状态、审批缓存） | 由事实表聚合/投影 | 单一投影服务写 + rebuild/verify；可重算校验 | 多处服务各自 UPDATE；把缓存当事实源 |
| 预算用量 | 源单据动态聚合 | 只读计算 | 持久化 `used/reserved` 计数器（缓存只能重建且非真源） |
| 审批任务 | `tasks`（`ApprovalTaskService` 唯一写） | 任务服务统一生命周期；`approval_status` 仅缓存 | 另建审批任务表或用单据状态代替任务真源 |
| AI 建议 / 自动化决策 | findings + 唯一自动化决策台账 | AI 只写建议/finding/draft；治理服务写决策并审计 | AI 直接改单据状态/金额；多份“自动化结论”字段无来源 |
| 迁移种子 / DDL / 索引 / schema 基线 | YAML 经生成器产出 | 迁移消费生成结果或 verify 校验 | 迁移、测试、基线各手工维护一份 |
| 数据范围 / 员工层级 | 平台员工/组织数据 + `DataScopeResolver` | 解析器统一读取 | 业务服务自写经理链/组织子树 SQL |

---

## 1. P0：复用现有平台、消除重复实现（Wave 1）

### PF-01 统一单据状态流转服务

- [ ] **现状**
  - 费控各服务自行实现状态跃迁、乐观锁、写审计/事件、关闭审批任务；同一模式散落在 claim/request/advance/payment/card_transaction。
  - 平台已有 [state_machine_loader.py](../../meta/core/state_machine_loader.py#L29-L45) 读取 BO YAML 的 `states` 与 `state_transition` 规则；已有 `action_runtime_loader` 的 `framework_update/service_action/require_status` 能力。
- [ ] **目标**
  - 平台提供唯一状态写入入口，按 YAML 声明校验迁移，拒绝硬编码 `allowed_from`。
  - **状态迁移唯一真源**：收敛 7 个费控 YAML 顶层 `transitions:` 与 `rules[type=state_transition]` 双声明（二选一，或由 loader/lint 强制逐项一致）；服务与测试不再维护状态白名单常量。
  - 接口草案（扩展现有 `bo_framework` 状态执行入口，或新 `meta/services/document_state_service.py`；不新建平行状态表）：
    ```python
    def transition(ds, object_type: str, record_id: int, action: str, actor=None, *,
                   expected_version: int | None = None,
                   patch: dict | None = None,
                   reason: str | None = None) -> dict:
        """按 YAML 迁移边校验 → 乐观锁更新 → 写审计 → 发 outbox → 按声明关闭审批任务。"""
    ```
    - 是否发事件、是否关闭审批、只读/字段守卫均由 YAML 状态策略 / `action_runtime` 声明驱动，**调用点不传行为开关**。
  - 失败统一抛平台状态错误（含 `from_state/to_state/action`），映射 409；未声明迁移边按 fail-closed。
  - 审批任务关闭复用 `ApprovalTaskService.close_open_tasks`。
- [ ] **涉及改造点**
  - `expense_service` 的 claim 状态变更、`expense_advance_service` 的 request/advance、`expense_card_service` 的卡与流水动作、`expense_payment_service` 的付款状态。
  - 状态图本身仍只保留在各自 BO YAML 的一处声明中。
- [ ] **验收**
  - 费控服务不再出现手写 `_transition` / 状态白名单 / 直接 `UPDATE ... SET status=`；全部经状态服务按 YAML 迁移边驱动。
  - 状态迁移声明仅一处（或 lint 校验 `transitions` 与 `rules` 完全一致）；无调用点 `emit_event/close_approval` 行为开关。
  - 并发版本冲突返回 409 且不产生审计/事件副作用。
  - 新增状态服务单测：合法/非法迁移、版本冲突、审计与 outbox 各一条、审批任务关闭。

### PF-02 审批闸门、审批任务与审批人路由统一

- [ ] **现状**
  - 平台已有 [DocumentApprovalResolver](../../meta/services/document_approval_service.py#L69-L80)、[DocumentApprovalGate](../../meta/services/document_approval_gate.py#L38-L98)、[ApprovalTaskService](../../meta/services/approval_task_service.py#L34-L44)。
  - 费控仍自行写 `_employee_manager`、`_create_approval_task`，未走策略解析与统一的审批人路由；审批岗（如财务审核）与经理审批的任务生命周期各自拼接。
- [ ] **目标**
  - **不新增第三套提交服务**：扩展现有 `DocumentApprovalGate` / `DocumentApprovalResolver` + `ApprovalTaskService` 完成提交解析策略 → 选择审批人 → 幂等建任务 → 返回快照；审批/驳回/撤回/关闭走统一任务服务。
  - **区分两层政策的唯一真源**：平台审批策略（谁审/几级/路由，YAML `approval:` + 审批策略表）与费控业务政策（是否需审计/限额/票据要求，费控政策规则）各自唯一，不互相复制条件与阈值。
  - 审批人路由支持可插拔类型：直属经理（含经理链）、指定员工/角色、组织负责人、财务审核岗等；候选取值来源可配置，不在业务服务里硬编码 `manager_employee_id` SQL。
  - 多阶段审批（经理初审 → 财务审核）映射为策略步骤/候选池；费控专属“政策审计所需”仍由费控业务判定，但其结果接入平台任务生命周期。
  - 保持 `origin_key` 幂等与 `policy_snapshot` 冻结语义；任务真源固定为 `tasks`（`ApprovalTaskService` 唯一写），单据 `approval_status` 仅作投影缓存。
- [ ] **涉及改造点**
  - 费控 claim/request/advance 提交审批入口；`expense_service._create_approval_task`、`expense_advance_service._create_approval_task`。
  - 复用 `ApprovalTaskService.create_task/close_open_tasks`，删除两套重复实现。
- [ ] **验收**
  - 选择“命中费控审批策略且需要经理审批”的样本，任务创建与快照字段与现有 P0/P1 行为一致。
  - 仓库无新增 `ApprovalSubmitService` 平行实现或审批任务表；单据 `approval_status` 可由 `tasks` 重算校验。
  - 平台审批策略与费控业务政策无重复配置的阈值/审批人条件。
  - 重复提交/并发提交不产生重复在途任务。
  - 审批通过/驳回/撤回/取消均关闭未结任务；审批人路由单测覆盖经理链、角色、指定人、空审批人降级。

### PF-03 单据取号统一

- [ ] **现状**
  - 平台已有 [DocumentNumberService.allocate_for / allocate_or_fallback](../../meta/services/document_number_service.py#L169-L211)。
  - 费控服务自行拼前缀和兜底编号（如 `expense_advance_service._fallback_no`）。
- [ ] **目标**
  - 取号统一走 `DocumentNumberService`，由 BO YAML `document.numbering` 或 `type_definitions` 驱动前缀/日期戳/流水；兜底策略收进服务，业务服务不感知。
  - 明确取号在事务外的约束与失败降级规则。
- [ ] **涉及改造点**
  - `expense_service`、`expense_advance_service` 等编号生成调用点。
- [ ] **验收**
  - 费控不再出现手写编号前缀拼接或 `_fallback_no`。
  - 取号失败/重试/多租户序号隔离测试通过；现有编号格式保持不变。

### PF-04 Action runtime handler 收口

- [ ] **现状**
  - `_handler_ds/_handler_actor/_run_handler` 在 5 个费控服务共 14 处重复；每个 handler 都做参数提取、事务、错误转换。
  - 平台已有 [action_runtime_loader.py](../../meta/core/action_runtime_loader.py#L1-L63)：支持 `service/method/arg_map/error_map`、`approval_only`、`require_status`、`framework_update` 等声明；已有 [action_audit.py](../../meta/core/action_audit.py#L47)。
- [ ] **目标**
  - 优先在 BO YAML `action_runtime` 中声明 `service/method/arg_map/error_map`，由平台通用执行器调用服务，不再每服务写 handler 模板。
  - 若必须写 handler，使用平台统一装饰器/上下文对象（`meta/core/action_handler.py` 草案），统一提供 data_source、actor、context 解析与异常映射。
  - **动作声明覆盖与权限单源**：所有对外动作（含标准 CRUD 及预算 activate/close）在 YAML `action_runtime` 声明；权限种子由 YAML 生成/校验，API 路由鉴权从动作注册表读取，不再手写重复权限字符串（详见 PF-17）。
  - 审计统一走 `action_audit.write_action_audit`，不在每个 handler 里重复写审计字段。
- [ ] **涉及改造点**
  - `expense_service.py`、`expense_advance_service.py`、`expense_card_service.py`、`expense_document_service.py`、`expense_payment_service.py`、`expense_policy_service.py` 的 handler 注册。
- [ ] **验收**
  - 费控不再自定义 `_handler_ds/_run_handler` 模板；动作权限、状态前置校验、错误码与现有 API 测试一致。
  - lint 校验所有暴露动作存在 `action_runtime` 声明，`actions.permission ↔ seeds.permissions ↔ 实际鉴权` 一致。
  - 新增 1 个通用执行器测试覆盖 arg_map 缺参、业务错误映射、审计去重。

### PF-05 领域服务基础封装平台化

- [ ] **现状**
  - `expense_common.py` 中混装了通用能力：租户过滤查询、行插入/更新、审计、outbox 事件、控制参数取值、汇率、金额舍入。
  - 新 BO 参照费控实现时会复制同类封装，形成多套语义；部分调用需确认是否绕过平台 `AuditService` 与事件出口约定。
- [ ] **目标**
  - 平台提供轻量 `DomainServiceSupport`（或 `meta/core/domain_repo.py`）：
    - `fetch_all(ds, sql, params, table)` / `fetch_one` / `insert_row` / `update_row`（统一租户列与时间戳）；
    - `audit(...)` 委托现有 `AuditService`，事件统一经 `event_outbox`；
    - `get_param(...)` 委托 `ControlParameterResolver`；
    - `round_money / fx_rate / base_currency` 作为平台通用财务辅助（若平台已有同类实现则复用，不新建）。
  - 费控 `expense_common.py` 只保留费控专属常量与辅助（状态集合、金额分配辅助等）。
- [ ] **验收**
  - 通用函数仅存在平台一处；费控无直接重复的审计/outbox/租户封装。
  - 审计字段、脱敏、事件名称与现有一致；P0/P1 回归测试通过。

### PF-06 错误码与 HTTP 状态映射统一

- [ ] **现状**
  - 同一错误码映射维护在 `expense_common.ERROR_HTTP`、`meta/core/error_mapping.py`、`meta/api/expense_api.py` 的 `_ERROR_STATUS`，容易漏改。
- [ ] **目标**
  - 平台统一领域错误基类与注册表，例如：
    ```python
    class DomainError(Exception):
        code: str
        http_status: int = 400
        details: dict = {}
    ```
  - 每个领域模块在一处注册 code → HTTP 状态/消息模板；API 层统一捕获，禁止各 API 文件自建 `_ERROR_STATUS`。
  - 保留现有错误码文本与 HTTP 状态，不破坏前端提示。
- [ ] **验收**
  - 费控现有全部错误码（申请/预支/核销/卡/预算/票据/AI 等）映射结果不变。
  - 新增一个错误码只需改一处；API 测试覆盖 400/403/404/409 代表场景。

### PF-07 SoD 职责分离检查通用化

- [ ] **现状**
  - `expense_advance_service._sod_check` 自写申请人与审批/审计人不得同人的判断；其他 BO 审批动作也会需要。
- [ ] **目标**
  - 平台提供 `meta/services/sod_service.py`：
    ```python
    def assert_separated(ds, *, subject_employee_id, actor, rule_code: str, context=None) -> None
    ```
  - 支持按角色/组织扩展规则，违规抛平台错误（可映射 403），并记录审计。
- [ ] **验收**
  - 费控审批/审计/付款等关键动作接入统一 SoD；原 P0/P1 用例中同人拦截行为不变。

---

## 2. P1：补齐跨 BO 通用框架（Wave 2）

### PF-08 政策规则引擎 + 快照

- [ ] **现状**
  - 费控 `expense_policy_service` 自行实现政策匹配（范围、优先级、生效期）、规则类型求值与提交快照冻结。
  - 平台已有 `policy_snapshot.py`、`rule_decisions.py`、`rule_catalog_service.py`、`rule_simulate_service.py` 等基础件，但缺少统一“业务政策 → 规则求值 → 提交冻结”服务。
- [ ] **目标**
  - 平台 `PolicyEngineService`：复用现有 `policy_snapshot.py`、`rule_decisions.py`、`rule_catalog_service.py`、`rule_simulate_service.py`，负责政策头（生效期、范围、优先级、版本）、规则求值器注册表、求值结果与快照冻结；不新建第二套规则目录/快照真源。
  - 规则求值器协议：
    ```python
    class RuleEvaluator(Protocol):
        rule_type: str
        def evaluate(self, ds, policy, rule, context) -> RuleResult: ...
    ```
  - 费控提供限额/票据/重复/跨场景等求值器，平台不内置费用业务类型；AI 生成的政策只能落 `draft`，不得直接生效。
  - **配置归属唯一**：默认阈值/开关只在 `control_parameter_defs`（YAML seed）定义一次；政策规则只承载可配置业务条件；自动化模式/置信度/抽检比例归属 PF-10 指定的唯一承载方，不在控制参数、政策规则、代码字面量重复表达。
- [ ] **验收**
  - 政策匹配优先级、生效期边界、快照冻结后政策变更不回溯行为与现有测试一致。
  - 新增一个非费控模拟规则求值器可注册运行，证明无费控硬编码依赖。
  - lint 校验控制参数默认值仅在元数据/seed 一处、服务读取均走 Resolver；无重复阈值/开关定义。

### PF-09 合规发现 / 审核动作框架

- [ ] **现状**
  - 费控 `expense_compliance_finding` 承载 finding 类型、严重级别、幂等、处理动作（waive/short_pay/return/reject/adjust/recheck）、投影到行字段与票据状态。
  - 平台有审批任务与异常处理相关表（`exception_queue`/`hu_exceptions` 等），需确认边界，避免形成第二套异常队列。
- [ ] **目标**
  - 先做边界评审并形成决策记录：通用“审核发现/处理动作”与 `exception_queue` 是合流还是分层适配；**未决策不得落新表**，最终只保留一套 finding/exception 事实。
  - 平台 `ReviewFindingService`：
    - finding 模型：`source(manual/ai/system)`、`code`、`severity(block/warn/short_pay/audit)`、`evidence_json`、`confidence`、`idempotency_key`、`resolved_at`；
    - 动作框架：权限、理由、审计、幂等、状态回写与可注册的投影回调；
    - finding 是审核结论的唯一真源；对单据行/汇总金额的修正由投影回调调用业务投影服务完成，finding 服务本身不直接 UPDATE 业务字段，也不硬编码费用字段。
- [ ] **验收**
  - 费控合规发现与现有投影行为（`receipt_status`、行审计结果、短付金额）一致；投影可由 finding 事实重算校验。
  - 同一事实重复写入不产生重复 finding；waive/short_pay/return 动作具备权限与审计记录。
  - 仓库中不存在并行两套未说明边界的 finding/exception 写入口。

### PF-10 AI 辅助审核与自动化治理框架

- [ ] **现状**
  - 费控 `expense_ai_review_service` 实现建议（`source=ai`、confidence/evidence）、`automation_mode`（suggest/half_auto/full_auto）、auto_approve 限额/类别、抽检规则、决策写 `audit_logs`、AI 政策草稿生成。
  - 边界口径已明确：AI 只产生建议/发现/草稿，不直接写业务结果；自动审批由平台治理规则决策并留痕。
- [ ] **目标**
  - 平台 `AutomationGovernanceService`：
    - **配置唯一归属**：模式、置信度阈值、金额/类别/风险白名单、抽检规则与比例，二选一承载——① 作为 PF-08 政策规则的求值器配置；② 独立治理配置表；不得在控制参数、政策规则、YAML、服务字面量多处重复定义。默认值只来自 `control_parameter_defs`（YAML seed）。
    - 决策记录：唯一决策台账（输入快照、规则命中、结果、是否抽检、人工复核状态），并写审计；各展示/查询口径从台账投影，不另存无来源的结论字段；
    - AI 接口契约：仅输出建议/finding/draft，不允许直接调用业务提交/审批写入。
  - 费控保留具体 AI 审核维度（发票、重复、差旅标准等）与输出映射。
- [ ] **验收**
  - 现有费控自动化用例全部通过：suggest 不改状态、half_auto/full_auto 决策留痕、抽检命中转 `audit_pending`、AI 不改变状态。
  - 抽检随机性测试采用可注入随机源，保证可复现。
  - 配置项只有一个真实写入来源；lint 校验控制参数/政策规则/服务默认值无同义重复；决策台账可重建展示口径。

### PF-11 外部票据 / OCR / 验真适配层

- [ ] **现状**
  - 费控 `expense_document_service` 直读 `attachment_extractions` 与字段表，按 `(attachment_id, verification_type, provider)` 幂等 upsert，生成失败/重复指纹 finding 并回写票据状态。
  - 平台已有 `attachment_service`、`attachment_storage`、文档抽取相关能力（见 `spec-platform-document-extraction-2026-12-02.md`）；**附件/抽取结果以平台表为唯一真源**，费控验真表只引用 `attachment_id` 与结果，不复制抽取原文。
- [ ] **目标**
  - 在平台附件/文档抽取域增加通用适配：
    - Provider 协议：`verify(attachment_id, verification_type, options) -> VerificationResult`；
    - 幂等键、指纹计算（文件/发票字段）、结果存储与 finding 投影回调；
    - OCR/抽取建议按 BO 声明映射到字段，不在 BO 服务里解析表结构。
  - 费控只提供发票相关字段映射与业务投影；票据投影状态（如 `receipt_status`）必须可由验真结果 + finding 重算修复。
- [ ] **验收**
  - 验真幂等、失败 finding 自动创建、重试成功自动解决、重复指纹查重行为与现有用例一致。
  - 非费控 BO 可用假 Provider 走通同一验真入口。
  - 无复制抽取原文/附件字节到费控表；投影状态与事实源重算一致。

### PF-12 数据范围解析器

- [ ] **现状**
  - `expense_service.team_summary` 与 API `_actor_employee_id` 自行推导当前操作人、员工、经理与组织范围。
  - 平台存在多套数据范围机制（`org_data_permissions`、`employee_data_scope`、`permission_set_dimension_scope`），口径不统一。
- [ ] **目标**
  - 平台 `DataScopeResolver`：`actor -> employee -> manager chain / org subtree` 统一解析，提供 `visible_employee_ids(actor, permission, object_type)` 等查询；复用/收敛现有数据范围配置，不新建第四套权限表。
  - `team_summary` 改为接收解析后的范围，不再自行查员工/经理 SQL。
- [ ] **验收**
  - 当前费控团队视图/经理可见范围结果不变；切换操作人、无员工绑定、跨组织场景测试通过。
  - 数据范围只存在一个入口服务；费控 API 无重复 actor 推导逻辑。

### PF-13 迁移元数据种子 helper

- [ ] **现状**
  - v603/v604 迁移重复编写枚举类型、权限种子、菜单（含 `menu_permissions` 按 `menu_code` 兼容旧库）、控制参数、verify/rollback 样板；约数百行同构代码，且容易与实际 `architecture.db` 偏差。
  - schema 基线快照需手工选择性更新，易与生成物漂移。
- [ ] **目标**
  - **设计期唯一真源固定为 BO YAML**：枚举、权限、菜单、编号、控制参数定义/默认值、DDL/索引/基线均由生成器从 YAML 产出，或由 lint/verify 校验与 YAML 一致；迁移只消费生成结果或校验结果，不再手写第二份设计常量。
  - 平台迁移工具提供可复用 helper：
    - `ensure_enum_types` / `ensure_permissions` / `ensure_menu` / `ensure_control_params`；
    - 统一 idempotent、verify、rollback 模式（包含 legacy 库缺列兼容策略）；
    - 提供标准迁移测试夹具模板与「YAML ↔ seed ↔ 生成物」漂移校验。
  - 与现有 schema 生成/基线更新工具打通，取消选择性同步脚本。
- [ ] **验收**
  - 新建一个纯元数据 BO 迁移的样板代码显著减少，且 migrate → verify → rollback → migrate 幂等通过（含旧库副本）。
  - v603/v604 语义不变，现有迁移测试与契约测试通过。
  - 漂移 lint 覆盖：YAML 枚举/权限/控制参数 ↔ 迁移 seed ↔ 生成物/基线，任何一处手工改动能被检出。

### PF-17 BO 元数据声明覆盖与元数据驱动 UI/权限

- [ ] **现状**
  - `expense_claim` 已在 YAML `action_runtime` 声明动作与权限，但 API 路由再次硬编码 `@require_permission`，迁移 `PERMISSION_CODES` 与 YAML `seeds.permissions` 再写一份；`expense_budget` 的 [expense_budget.yaml](../../meta/schemas/expense_budget.yaml#L421-L468) 仅声明了权限与 `ui_view_config`，动作/CRUD/close 未进 `action_runtime`。
  - [ExpenseBudgetsView.vue](../../src/views/expense/ExpenseBudgetsView.vue) 手写列/按钮/标签/权限判断，与 YAML `ui_view_config` 并存；前端路由在 [business.js](../../src/router/modules/business.js) 手写，同时 v604 seed 菜单。
- [ ] **目标**
  - **动作/权限单源**：YAML `actions` + `action_runtime` + `seeds.permissions` 为设计期唯一真源；权限种子由 YAML 生成/校验，API 鉴权由动作注册表/统一鉴权器读取，不在路由手写权限字符串；所有对外动作（含预算 CRUD/activate/close）均有 `action_runtime` 声明。
  - **接口元数据驱动**：标准 CRUD/动作优先走平台通用 BO API 与通用执行器；自定义 API 只保留非动作型端点（预算用量、团队汇总、助手问答、OCR 建议、批量导出等）。
  - **UI/路由元数据驱动**：列表/表单/详情优先复用平台元数据渲染器；若平台渲染器能力不足，先补最小声明消费，定制页面的列/字段/动作/权限必须从 `ui_view_config`/动作元数据读取；菜单与路由单一来源（菜单元数据生成路由或路由自动投影菜单）。
  - 契约测试中的对象/枚举/权限/DDL 期望清单由 YAML/规格生成或校验，不维护第四份手工常量。
- [ ] **验收**
  - lint 通过：所有暴露业务动作均存在 `action_runtime` 声明且权限一致；迁移权限/菜单/枚举 seeds 与 YAML 一致。
  - 费控预算页/列表的列、字段、按钮权限来自元数据或与元数据同源；菜单和路由无重复手工维护。
  - 新增一个 BO 动作无需同时改 YAML、迁移 seed、API 装饰器、前端按钮四处；自定义 API 路由清单仅剩非动作型端点。

---

## 3. P2：需跨域验证后再平台化（Wave 3）

### PF-14 动态预算 / 额度预检框架

- [ ] **现状**
  - `expense_budget_service` 不存 used/reserved 列，`compute_usage` 动态聚合已批报销行 + 在途/已批申请估算（排除预支申请）；`check_claim/check_request` 做 block/warn 预检。
- [ ] **目标**
  - 先与采购承诺（`commitment_service`）、项目预算、编制等场景对齐，确认是否共需“额度定义 + 动态用量 Provider + 事务内预检”。
  - 平台 `BudgetLimitService`：
    - 额度定义（维度、期间、限额、币种、控制级别）；
    - `UsageProvider` 协议由业务域实现动态用量查询；
    - `check()` 返回 `{available, used, pending, severity, violations}`，关键写入路径支持事务内防超限。
  - **预算定义唯一真源**：若平台新增通用预算表，`expense_budgets` 只能作为适配配置或整体迁移，禁止两表同时生效；控制级别默认值只在元数据/控制参数定义一处。
  - 费控预算表可作为费控配置适配层，平台不接管费用业务语义；用量始终由源单据动态聚合，不落 `used/reserved` 计数器（若未来引入缓存，只能作为可从源单据重建的投影）。
- [ ] **验收**
  - 与现有费控预算用例一致：动态用量口径、blocking 抛 `expense_budget_exceeded`、warning 不阻断、关停/编辑不串账。
  - 至少一个非费控 Provider 接入模拟验证；不扩展为完整预算编制/调整/结转系统（除非另立 spec）。
  - 仓库仅一套生效预算定义来源；无 `used/reserved` 持久化列。

### PF-15 外部流水导入 / 匹配 / 认领 / 核销框架

- [ ] **现状**
  - `expense_card_service`：按 `(provider, transaction_ref)` 幂等导入；匹配/认领/忽略/争议/冲正；`matched_line_id` 唯一认领；与报销行双向同步。
- [ ] **目标**
  - 抽象平台外部流水服务：导入批次与适配 Provider、幂等去重、匹配规则、认领唯一约束、状态机（无归属/已认领/忽略/争议/冲正）、审计。
  - 对外提供“流水 → 业务单据”认领端口，费控只实现卡片流水与报销行的投影。
- [ ] **验收**
  - 重投幂等、同一流水不可重复认领、反向冲正释放联动、忽略/争议留痕；费控现有卡流水用例全部通过。

### PF-16 通用汇总报表聚合

- [ ] **现状**
  - `team_summary` 为费控手写多条聚合 SQL 与响应结构。
- [ ] **目标**
  - 在数据范围解析统一（PF-12）后，评估平台通用 summary 查询框架：按 BO 元数据白名单维度分组、统一分页/权限过滤/指标注入；员工/组织/经理范围统一从 `DataScopeResolver` 获取，不复制数据范围 SQL；避免为每个 BO 复制聚合 SQL。
- [ ] **验收**
  - 费控团队视图响应字段、口径和权限范围不变；同构查询可由元数据配置生成。
  - 报表代码不含自写员工层级/组织子树/数据范围过滤逻辑。

---

## 4. 保持 BO 专属（不要平台化）

- [ ] 费用金额归一（原币/基准币、数量×单价重算、舍入口径 `ROUND_HALF_UP`）。
- [ ] 费用分摊规则（分摊合计必须等于行 `approved_amount`、默认 100% 分摊）。
- [ ] 资金性质（`employee_personal/corporate_card/corporate_paid`）、发卡行/员工分账与零应付跳过付款。
- [ ] 预支核销业务规则（核销上限 ≤ 预支余额且 ≤ 员工净应付、付款指令重同步）。
- [ ] 费控专属规则类型（差标、票据要求、里程、餐补等）与具体政策维度；规则求值器留在费控域。
- [ ] 报销/申请/预支/卡/流水/票据核验的状态图、字段、权限码、菜单与前端页面（保留在 BO YAML 与领域页面）。
- [ ] 费控专属报表指标与审计动作组合。

---

## 5. 推荐实施顺序与批次门禁

### Wave 1（P0）

1. PF-01 状态流转（其他 P0 依赖它）
2. PF-02 审批闸门与任务
3. PF-03 取号、PF-04 action handler、PF-05 基础封装、PF-06 错误码（可并行）
4. PF-07 SoD

### Wave 2（P1）

1. PF-13 迁移 seed helper（先减少后续改动成本）
2. PF-09 合规发现/审核（先与 exception_queue 边界评审）
3. PF-08 政策规则引擎
4. PF-10 AI 自动化治理（依赖 PF-08/PF-09 的决策与 finding 接口）
5. PF-11 文档验真/OCR 适配
6. PF-12 数据范围解析
7. PF-17 元数据声明覆盖与 UI/权限驱动（可与 PF-13 并行启动）

### Wave 3（P2）

1. PF-14 预算/额度（先与采购/项目域确认）
2. PF-15 流水匹配/认领（先与资金/银行流水域确认）
3. PF-16 通用汇总报表（依赖 PF-12 落地后评估）

### 每批必须验证

- [ ] 元数据契约：`python d:\filework\test.py --file meta/tests/api/test_expense_metadata_contract.py`
- [ ] 迁移测试：`python d:\filework\test.py --file meta/tests/migrations/test_v604_finance_expense_p1.py`（新增迁移同理）
- [ ] 费控 P0 服务回归：`python d:\filework\test.py --file meta/tests/service/expense/test_expense_services.py`
- [ ] 费控 P1 服务回归：`python d:\filework\test.py --file meta/tests/service/expense/test_expense_p1_services.py`
- [ ] API 回归：`python d:\filework\test.py --file meta/tests/api/test_expense_api.py`
- [ ] 前端预算页回归：`npx vitest run src/views/expense/__tests__/ExpenseBudgetsView.spec.js`
- [ ] schema 生成物与基线仅费控相关对象无差异；lint 通过。
- [ ] 旧库副本迁移 verify 通过。
- [ ] 不引入新的 `pytest` 直跑、不触碰其他 Agent 未提交文件。

### 元数据驱动固定检查（每个 PF 项验收必填）

- [ ] **声明覆盖**：涉及的状态、动作、权限、字段、编号、UI 均在 BO YAML 声明并被真实消费；无死声明、无未声明实现（标准 CRUD/动作走通用执行器，自定义 API 仅限非动作型端点）。
- [ ] **唯一真源**：设计期配置只来自 YAML + 生成物；运行时配置只来自一处 DB 表/Resolver；默认值只在 `control_parameter_defs`（YAML seed）定义，无代码第二份字面默认值。
- [ ] **唯一写入者**：事实表/任务表/finding 表只有一个服务入口写；派生字段只有投影服务写，附 rebuild/verify 校验；单据缓存状态（如 `approval_status`、`receipt_status`）可由事实重算。
- [ ] **一致性与快照 lint**：`transitions ↔ rules`、`actions.permission ↔ seeds.permissions ↔ 实际鉴权`、`YAML ↔ 迁移 seed ↔ 生成物/基线`、`控制参数定义 ↔ seed ↔ 服务读取` 均通过一致性检查；运行时政策/治理配置具备版本与快照冻结语义。

---

## 6. 风险与边界

| 风险 | 处置 |
|---|---|
| 平台化后形成第二套真源（状态/审批/审计/异常） | 每项先确认复用入口：`state_machine_loader`、`DocumentApprovalResolver/Gate`、`ApprovalTaskService`、`DocumentNumberService`、`action_audit`、`attachment_service`；禁止另造同名机制 |
| 审批/状态图语义被平台默认值覆盖 | 平台只读取 BO YAML 声明；未声明时 fail-closed 或保留现有行为并显式报警 |
| finding 框架与 `exception_queue` 重复 | PF-09 实施前先做边界决策（合流或一层适配），未决策不得落表 |
| 预算平台化范围膨胀 | 仅做“额度定义 + 动态用量 + 预检”；完整预算编制/调整/结转不在本清单范围，如需另立 spec |
| AI 越权写业务数据 | 平台契约限制 AI 只写建议/finding/draft；自动审批由治理服务记录决策并审计；保留抽检与人工复核 |
| 平台化改动影响费控既有行为 | 每个 PF 项先加契约/单测，再迁移消费者；每批跑全量费控 P0/P1 与迁移回归 |
| 迁移 seed 与实际 `architecture.db` 漂移 | PF-13 统一 seed helper + 验证命令；在真实库迁移前不把 `check_permission_consistency` 失败归因于平台化改动 |
