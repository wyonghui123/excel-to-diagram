# 平台分层与业务域划分

> 版本：v1.0（2026-11-22）
> 状态：提案（待评审）
> 读者：平台内核维护者、领域服务开发者、架构评审
> 关联：
> - **分层声明唯一真源**：`meta/tests/layering_baseline.json` 的 `layers` 段（6 层 L0–L5，见 `docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md` FR-001；与本文 v1.0 的 L0–L4 旧定义冲突时，以真源为准）
> - `docs/ARCHITECTURE_PRINCIPLES.md`（元数据驱动 4 层旧定义，本文是其演进版）
> - `docs/specs/research-platform-modeling-head-products-2026-11-21.md`（22 个平台建模能力横向研究）
> - `docs/specs/spec-domain-platformization-2026-11-22.md`（声明式 defaults / validations / guards）
> - `docs/specs/spec-platform-case-2026-11-19/spec-k9-service-case-draft.md`（case 体系定位）

---

## 0. 结论摘要

1. **需要分层，但不能把「层」和「域」排进同一根栈。** 当前把「业务建模层 / 流程编排层 / 技术平台层 / 执行作业层 / 履约层 / 商务层 / 财务层」并列，会得出「财务依赖仓储」「内核依赖领域」这类错误依赖。
2. 正确模型是 **两轴 + 两横切**：
   - 纵轴（依赖只向下）：`L0 技术基座 → L1 元模型与声明 → L2 通用运行时 → L3 领域 → L4 接入`；
   - 横轴（同层内分区）：`D1 商务 / D2 采购 / D3 履约 / D4 执行作业 / D5 财务`；
   - 横切能力：`C1 流程编排与协同`、`C2 平台治理与交付`。
3. **当前最大的架构问题是依赖方向反了**：`meta/core` 直接 import `meta/services`，实测规模以 `meta/tests/layering_baseline.json` 的 `core_services_import_lines` 为准（计数棘轮，只减不增），不做手工计数。行业产品（Salesforce、Dataverse）都把「内核解释元数据」与「领域实现」分开，内核通过注册表/契约扩展，而不是反向 import。
4. **编排是横切能力，不是某一层。** Salesforce Flow、ServiceNow Flow Designer、Power Automate 都把编排做成平台能力，跨应用复用；SAP 则把审批放在应用层 + BTP。我们的 `doc_flow / workflow / task / notification / case` 已经具备零件，缺统一入口与边界。
5. 落地顺序（已按价值裁剪）：**依赖守卫（已落地）→ 依赖反转（触发式）→ 域边界（按需）→ 编排收口（延后）**。不做目录大搬迁，不做五域全量 facade。
6. 落地细化（任务、验收、白名单治理、过度分层风险 R1–R12）见 `docs/specs/spec-platform-layering-2026-11-22.md`。

---

## 1. 术语约定

| 术语 | 定义 | 判断标准 |
|---|---|---|
| **层（Layer）** | 依赖方向上有序的抽象级别 | 上层可依赖下层，下层不得依赖上层 |
| **域（Domain）** | 同一层内按业务语义划分的分区 | 域之间不得直接依赖，只能走受控通道 |
| **横切（Cross-cutting）** | 被多个层/域使用、但不属于任何单一域的能力 | 只依赖下层契约，不被下层反向依赖 |
| **内核（Kernel）** | 解释元数据、提供通用写读路径的运行时 | 不含任何具体对象名（如 `sales_order`） |
| **声明（Declaration）** | YAML 中对字段/默认值/校验/守卫/单据流的描述 | 代码是声明的解释器，不为单个对象写特化分支 |

> 判定口诀：**改一处会不会被迫改另一处**。会，就是分层/分域没做好；不会，才是边界成立。

---

## 2. 现状基线（2026-11-22）

### 2.1 规模

| 目录 | 规模 | 实际角色 |
|---|---|---|
| `meta/schemas` | 280 个 YAML | 元数据与声明（单一事实源） |
| `meta/core` | 404 个 .py | 内核，但混入业务注入 |
| `meta/services` | 324 个 .py | 领域服务 + 部分平台能力，平铺 |
| `meta/api` | 98 个 .py | 接入层 |
| `meta/tools` | 15 个 .py | 建模脚手架 |

### 2.2 已有近似分层

`ARCHITECTURE_PRINCIPLES.md` 定义 4 层：元数据层（YAML）→ 元模型层（models / yaml_loader）→ 服务层（`core` + `services` 合称）→ API 层。

问题：把内核与领域合成一层，等于宣布「内核可以依赖领域」，与元数据驱动的前提矛盾。

### 2.3 已证实的分层违规

| 违规 | 证据 | 影响 |
|---|---|---|
| 内核反向依赖领域 | `meta/core/app_builder.py` 12 处 import `meta/services`（view_config、action 注册、审计、附件） | 内核无法独立演进；新域接入要改内核 |
| 同上 | `action_executor.py` L29-L34 直接 import 层级校验、修订服务；L311/L1140/L1613/L1902 等运行期 import | 执行器承载了领域语义 |
| 领域平铺、跨域直连 | `receipt → transfer_order_guard`、`shipment → receipt` 一类调用 | 改财务/仓储会波及履约 |
| 通用层混入对象特化 | `bo_api.py` 曾含 322 行 sales_order 专用默认值（2026-11-22 已删除） | 每加一个对象就膨胀一次 |
| 协同能力分散 | `doc_flow_schema/registry/service`、`workflow.yaml`、`workflow_run.yaml`、`notification_delivery.yaml`、`approval_task_service.py` 各自为政 | 没有统一编排入口，事件多处触发 |

### 2.4 已具备的「差异化」能力

- `doc_flow` + 池声明：跨单据流转的**声明式**建模。行业头部（SAP Document Flow、Oracle、D365）都是应用层预置，没有声明式原语（见头部产品研究 §0 第 4 条）。
- 声明式 `defaults / validations / guards`：2026-11-22 已打通普通保存、批量、深插入三条写路径。
- `case` 体系：`cases / case_lines / case_actions / case_links`，可承接服务案例与 GRC 案例。

---

## 3. 行业对标

### 3.1 六个平台的「内核 / 元数据 / 编排 / 扩展」定位

| 平台 | 元数据与运行时 | 编排归属 | 扩展治理 | 可借鉴 | 不照搬 |
|---|---|---|---|---|---|
| **Salesforce** | 元数据（UDD）与业务数据（MT_Data）分离，多租户 kernel 解释元数据 | Flow / Approval 的定义本身是元数据，属内核 | 托管包 namespace + Metadata API + AppExchange 版本化 | 内核与租户元数据彻底分离，三方独立演进 | 单表 flex column，牺牲类型与索引 |
| **ServiceNow** | `sys_dictionary` 驱动单表 + 表继承，无独立 kernel 名 | Flow Designer 是平台能力，跨应用 | Scoped App 命名空间 `x_公司_应用`，跨 scope 需显式授权 | 统一表模型 + scope 硬隔离 | global scope 遗留通道靠约定 |
| **SAP S/4HANA** | RAP：CDS 视图 → Behavior Definition → Service Binding；运行时是 ABAP 平台 | 审批在应用层 Flexible Workflow + BTP，不在内核 | Clean Core 三层扩展；只允许 Released API | 按消费者裁剪的投影视图契约 | Tier2 wrapper 长期成技术债 |
| **Oracle NetSuite** | 记录/字段元数据 + SuiteScript；定制分账号级与 SuiteApp | SuiteFlow 是平台级工作流引擎 | SDF 文件化，dev/sandbox/prod；第三方仅 API | 声明文件化，天然可版本控制 | 脚本级配额导致性能不可预测 |
| **Dynamics 365 / Power Platform** | Dataverse `EntityDefinitions/Attributes` 存元数据，平台即运行时 | Power Automate + BPF 属平台服务 | Solution 分层、managed/unmanaged、publisher 前缀、缺依赖拒装 | 分层依赖图支持回滚升级 | 「最后导入胜出」覆盖语义难推理；双写紧耦合 |
| **Odoo** | ORM 模型即元数据，`__manifest__.py` depends 组合，base 为底座 | Automation Rules 属 Studio 应用层 | 模块依赖 + 语义版本 + migrations；无强制沙箱 | depends 显式依赖图、可叠加继承 | 源码级 `_inherit` 无硬隔离 |

> 扩展阅读：`docs/specs/research-platform-modeling-head-products-2026-11-21.md` 覆盖 22 个平台，本文只取与「分层」直接相关的 6 个。

### 3.2 五条共识

1. **元数据与运行时分离**是元数据驱动平台的前提（Salesforce、SAP、Dataverse 均如此）。
2. **编排是平台能力**（Salesforce Flow、ServiceNow Flow Designer、Power Automate），跨应用复用，而不是塞进某个业务域。
3. **扩展必须有边界**：namespace（Salesforce/ServiceNow）、Released API（SAP）、Solution 依赖校验（Power Platform）。三者都在防「领域污染内核」。
4. **依赖在发布/加载期校验**，而不是运行期才发现（Odoo 未知字段 ParseError、Power Platform 缺依赖拒装）。
5. **领域划分是横向的**：SAP 的模块、D365 的应用、Odoo 的模块都不构成垂直调用栈，跨域靠单据流/事件。

### 3.3 两条反例

- **Odoo 的源码级继承**：方便但无硬隔离，任何模块可改任何模块，导致升级断裂。我们的 `meta/core → meta/services` 直接 import 属于同一类问题。
- **D365 双写**：双向同步语义难推理。对应到我们，禁止两个域互相写对方表，跨域只能走单据流派生或事件。

---

## 4. 目标分层

### 4.1 纵轴（依赖只向下）

```
L4 接入层        meta/api/*、view_config、前端渲染、导入导出
                 ↓ 只能调用 facade + kernel
L3 领域层        D1 商务 / D2 采购 / D3 履约 / D4 执行作业 / D5 财务
                 ↓ 只能调用 L2 契约
L2 通用运行时    BO 框架、action 执行、规则引擎、查询、深插入、取号、doc_flow 引擎
                 ↓
L1 元模型与声明  schemas、models、yaml_loader、declaration_schema、
                 defaults/validations/guards 声明器
                 ↓
L0 技术基座      datasource、transaction、tenant、审计存储、日志、SQL 安全
```

| 层 | 职责 | 包含（现状模块） | 禁止 |
|---|---|---|---|
| L0 | 与业务无关的技术能力 | `datasource.py`、`db_path.py`、`tenant_sql_guard.py`、`sql_utils`、`table_name_validator` | 出现对象名、字段名 |
| L1 | 解释 YAML，产出元模型 | `yaml_loader.py`、`models.py`、`declaration_schema.py`、`defaults_resolver.py`、`record_validations.py`、`guard_registry.py` | 发起写库（除加载期建表） |
| L2 | 通用读写与规则执行 | `bo_framework.py`、`action_executor.py`、`action_dispatcher.py`、`deep_insert_engine.py`、`query_spec.py`、`computed_field_query.py`、`number_sequence_engine.py`、`doc_flow_registry.py` | 出现 `sales_order` 一类特化分支；import 领域服务 |
| L3 | 业务语义与用例 | `meta/services` 中按域归属的服务 | 反向依赖 L4；跨域直接 import |
| L4 | 协议适配与呈现 | `meta/api/*`、`view_config_service`、前端 | 承载业务规则 |

### 4.2 横轴（同层内分区）

| 域 | 范围 | 代表对象/服务 | 跨域输出 |
|---|---|---|---|
| D0 平台基础 | 组织、用户、权限、审计、号码序列、附件、单据流定义 | `org*`、`user*`、`permission*`、`number_sequence`、`audit_log`、`doc_flow_*` | 被所有域使用，不得依赖任何业务域 |
| D1 商务 | 销售订单/合同/价格/客户/需求 | `sales_order*`、`sales_contract*`、`*price*`、`customer*` | 订单 → 履约 |
| D2 采购 | 采购订单/合同/供应商 | `purchase_order*`、`purchase_contract*`、`supplier*` | 采购单 → 履约（收货） |
| D3 履约 | 收发货、交付、调拨、质检、生产工单、开票触发 | `receipt*`、`shipment*`、`delivery*`、`transfer_order*`、`inspection*`、`work_order*` | 库存事务、应收应付 |
| D4 执行作业 | 仓库/库位/容器/批次/序列号、工序/报工 | `warehouse`、`location`、`handling_unit*`、`batches`、`process_instruction`、`production_version` | 库存变化事实 |
| D5 财务 | 应收应付、发票匹配、结算、汇率、成本 | `customer_invoice*`、`vendor_invoice*`、`payment_term*`、`currency_rate`、结算单 | 被 D1/D2/D3 依赖，不得反向依赖 |

**域间只允许三条通道**：
1. **声明**：`schemas` 的 `doc_flow` 池声明（推荐，可校验）；
2. **事件**：`doc_flow.created` 一类领域事件，由 C1 分发；
3. **端口**：L2 中定义的 Protocol / 注册表接口，由下游域实现。

禁止：跨域直接 `from meta.services.<other_domain> import ...`；禁止两域互写对方表。

### 4.3 横切能力

| 横切 | 职责 | 现状零件 | 边界 |
|---|---|---|---|
| **C1 流程编排与协同** | 工作流、任务、审批、事件、通知、case（工单/案例）、单据流派生 | `workflow.yaml`、`workflow_run.yaml`、`doc_flow_service.py`、`approval_task_service.py`、`notification_delivery.yaml`、`cases*` | 只依赖 L2 契约 + 注册的 handler；不 import 具体领域服务 |
| **C2 平台治理与交付** | 权限、租户、审计、迁移、部署、升级、集成网关、运维 | `permission_gate`、`tenant_sql_guard`、`migrations`、`scripts/`、CI | 不属于运行时依赖栈；可调用一切，但不被运行时调用（除显式钩子） |

> case 的归属：按 K9 草案，`cases / case_lines / case_actions / case_links` 是**域无关的协同原语**，归 C1；服务案例、GRC 案例只是 `case_type` + 链接，不在 D3 里再造一套。

---

## 5. 依赖规则（可机检）

| # | 规则 | 检查方式 |
|---|---|---|
| R1 | `kernel`（L0-L2）不得 import `domains` / `orchestration` / `api` | 扫描 `meta/core` 的 `from meta.services` / `from meta.api` |
| R2 | 域之间不得直接 import | 维护「域 → 文件前缀」映射，扫描 `meta/services` 跨域 import |
| R3 | `orchestration` 只依赖 L2 契约与注册表 | 扫描 `meta/orchestration`（或现目录）的 import |
| R4 | `api` 只依赖 facade + kernel | 扫描 `meta/api` 是否 import 域内实现文件（非 facade） |
| R5 | `schemas` 不 import 代码；跨对象只用 id/ref | YAML 静态检查（已有 declaration gate 扩展） |

**检查落地**：`meta/tests/test_layering_contract.py` + `layering_baseline.json` 已实现**计数棘轮**——`core → services` 基线取自 `layering_baseline.json` 的 `core_services_import_lines`，只减不增（实测变小自动收缩），另加域黑名单与业务对象字面量守卫；不做逐条白名单。

---

## 6. 迁移路线

### 阶段 1：依赖守卫（已落地）
- `test_layering_contract.py` + `layering_baseline.json`：core→services 基线见 `layering_baseline.json::core_services_import_lines`，只减不增，实测变小自动收缩；
- 域黑名单：不得新增引用收发货 / 调拨 / 库存过账 / 两张发票服务；
- 业务对象字面量按对象冻结，新增即失败；
- 不做逐条白名单（逐条豁免没有实际约束力）。

### 阶段 1.5：简单守卫声明化（已试点）
- 已迁移两处纯状态判定，服务层重复分支同步删除：`purchase_order_line` 增删行仅草稿父单（R-PO-6）、`purchase_order` 仅草稿可删（R-PO-13）；
- 保持既有 API 错误码：`parent_state_is_draft` / `record_state_is_draft` 的 `rule` 支持字符串或按动作映射（`{crud_create: ..., crud_delete: ...}`）；
- 两条约束：① 同一对象内守卫名不可重复声明（加载期 S3 报错），按动作区分错误码应使用 `rule` 映射而非重复声明；② 不得对 `crud_update` 整行封禁——已确认订单仍需允许行状态变更（行取消 → 分配冲销）；
- 覆盖面对齐：声明式守卫与采购守卫拦截器同处 bo_api 写路径，删除服务层重复判定不产生覆盖缺口（manage_api / Excel 导入原本就绕过拦截器链）。

### 阶段 2：依赖反转（触发式，不立专项）
- 仅在下次改动内核时，把 `app_builder.py` 的 11 处注入改为 `register_runtime_pack()`；
- 不设「降到个位数」目标：`reversal_primitives` 是跨域编排，正确出路是未来迁 C1，而不是在内核里重写。

### 阶段 3：域边界（砍掉全量 facade）
- 不新建 5 个 facade：`api` 的 110 个服务引用中约半数为平台能力，建 facade 只会产生转发层；
- 仅当出现「跨域 + ≥2 个消费者」时，才为该域抽 facade。

### 阶段 4：编排收口（延后）
- 不搬 `meta/orchestration` 目录，不重写事件总线；
- 保留现有 `doc_flow / workflow / task / notification` 入口，先靠声明校验防遗漏。

### 风险与对策

| 风险 | 对策 |
|---|---|
| 白名单变成永久豁免 | 白名单条目必须带 issue 编号与到期日 |
| facade 变成转发层空壳 | facade 只允许组合用例，不允许暴露内部类型 |
| 目录搬迁引发大规模冲突 | 阶段 3 先不搬文件，用 facade + 映射表，迁移按域独立提交 |
| 与其它 Agent 并行改同一域 | 每阶段开始前 `git status` + `git worktree list`，按域切分任务 |

---

## 7. 决策记录（ADR 摘要）

| ADR | 决策 | 理由 | 替代方案与否决原因 |
|---|---|---|---|
| ADR-1 | 业务域横向分区，不做垂直业务栈 | 跨域单据流（订单→发货→开票→收款）无法用垂直栈表达 | 垂直栈会导致 D1 依赖 D3 依赖 D5，变更传播极差 |
| ADR-2 | 编排作为横切 C1，不归任何域 | Salesforce / ServiceNow / Power Automate 均如此；同一审批要服务多个域 | 放进履约域会导致其他域无法复用 |
| ADR-3 | 内核通过注册表依赖反转 | 现网 `core → services` 直接 import 台账（见 baseline）已证明会腐化 | 继续逐条白名单豁免会使内核无法独立演进 |
| ADR-4 | 域间只走「声明 / 事件 / 端口」三通道 | 对齐 doc_flow 差异化和头部产品的 loose coupling | 直接服务调用会形成隐式双向依赖 |
| ADR-5 | 不追求「一份知识只写一处」 | 头部 22 个平台无一做到（见研究 §0） | 过度追求会引入不可维护的生成器 |

---

## 8. 待确认

1. `shipment` / `receipt` 的视图写锚（`shipment_delivery` / `purchase_receipt_delivery`）归 D3 履约，还是 D4 执行作业？当前按「单据语义 → D3」处理。
2. 生产域拆分：`work_order`（履约 D3）与 `process_instruction` / 报工（执行 D4）的边界需业务确认。
3. 集成能力：技术集成（EDI / 网关）归 C2；业务单据流归 C1，是否需要在 YAML 增加 `integration` 声明段待定。

---

## 9. 项目与任务轴：`project_task` 只产需求、不产任务（2026-12-01 增补）

> 归属声明，不改变运行时行为。依据：`docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md` FR-004。

链路固定为：

```mermaid
flowchart LR
  P[project<br/>计划容器] --> PT[project_task<br/>WBS/交付节点]
  PT -->|source_demand_type=project_task| D[需求单据<br/>销售/采购/生产需求]
  D --> T[task<br/>doc_ref_type/doc_ref_id]
  T --> W[work_execution<br/>worklog]
```

约束：

1. `project*` 归 **L1**（计划与规则层），禁止下沉到 L3 执行层；ETO 守卫 G1–G10 保留在 L1。
2. `project_task` 是 WBS 节点：不生成 `tasks`、不挂 `work_order_operation`；需求入口只走 `source_demand_type='project_task' + source_demand_id`。
3. `tasks` 通过 `doc_ref_type` / `doc_ref_id` 关联来源单据，不直接外键挂 `project_task`；工时只记在 `tasks/worklogs`。
4. 不新建第三套任务表（白名单：`tasks`、`task_groups`、`warehouse_tasks`、`production_tasks`、`asset_tasks`、`task_exceptions`）；来源白名单由 `task_kind_profile.allowed_doc_ref_types` 声明（服务端校验见 FR-008）。
5. 挣值（EVM）本期不做（TBD-3）。

---

## 附录 A：现有模块 → 层映射（首批）

| 模块 | 层/横切 | 备注 |
|---|---|---|
| `datasource.py` / `db_path.py` / `tenant_sql_guard.py` | L0 | 无业务语义 |
| `yaml_loader.py` / `models.py` / `declaration_schema.py` | L1 | 元模型 |
| `defaults_resolver.py` / `record_validations.py` / `guard_registry.py` | L1 | 声明消费器 |
| `bo_framework.py` / `action_executor.py` / `deep_insert_engine.py` | L2 | 通用运行时 |
| `query_spec.py` / `computed_field_query.py` | L2 | 查询 |
| `number_sequence_engine.py` | L2 | 取号 |
| `doc_flow_schema.py` / `doc_flow_registry.py` | L2 | 边表与池声明 |
| `doc_flow_service.py` | C1 | 派生、追溯、事件 |
| `approval_task_service.py` | C1 | 任务/审批 |
| `notification_*` / `change_notification_service.py` | C1 | 通知 |
| `cases*`（对象 + 服务） | C1 | 域无关案例 |
| `shipment_service.py` / `receipt_service.py` | D3 | 履约 |
| `inventory_*` / `handling_unit*` / `batches*` / `location` | D4 | 执行作业（部分在 D3 履约里，需逐项确认） |
| `*invoice*` / `payment_term*` / `currency_rate*` / 结算 | D5 | 财务 |
| `meta/api/*` | L4 | 接入 |
| `scripts/service_manager.*` / `migrations` / CI | C2 | 交付运维 |

## 附录 B：白名单治理

- 白名单文件：`meta/tests/layering_whitelist.json`（新增）；
- 每条格式：`{"from": "meta/core/app_builder.py", "to": "meta/services/view_config_service.py", "reason": "...", "owner": "...", "expires": "YYYY-MM-DD"}`；
- 到期未清理 → 测试失败（与 `excel-to-diagram` 的 worktree ≤7 天规则同思路）。
