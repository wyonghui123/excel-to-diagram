# 流程声明式进入与规则模型研究

> 版本 v1.0 · 2026-11-22 · 性质：只读调研
> 目的：回答三个问题——① 其他流程如何"声明配置后进入"；② 是否依赖 item 控制参数；③ 平台还有哪些规则模型可复用。
> 结论先行：**平台没有统一规则引擎，而是 6+ 个规则族，每族有自己的作用域、排序和"无命中"语义。质量检验不应再造第七套，而应选对族并显式声明命中口径。**

---

## 0. 关键发现

1. **唯一通用流程入口是 workflow**：`trigger_kind = manual/schedule/event/api`，`trigger_expr` 声明事件/条件/cron；事件是**扫描最新版本后异步起 Run**，不适合收货同事务建检。
2. **规则族各自为政**：控制参数、行类型、供应来源、履约路由、审批、批次选择、配置规则、holds、通知、集成路由、doc_flow 各有命中逻辑。
3. **`specificity_rank` 方向不统一**：控制参数/行类型按 **ASC**（小者优先）；发票定价适配器与规则中心目录按 **DESC**（大者优先）。同名不同义，质量必须写死自己的口径。
4. **"无命中"语义有四种**：控制参数回落默认值；审批无命中=不审批；履约路由无命中=报错；批次策略无命中=默认谓词。不能混用。
5. **`inspection_required` 实际不存在**：仓库里只有 `item_attribute_values` 注释举例，没有 attribute_definitions 种子或代码读取；真正存在的是 `items.serial_tracked / require_on_receipt / require_on_issue`。
6. **holds 是"是否挂起"的唯一事实源**：不落 `hold_state`，靠 `EXISTS(holds WHERE released_at IS NULL)` 派生，部分唯一索引兜底。
7. **规则中心只覆盖 6 源**：bo_yaml/validation、control_parameter、line_type、doc_flow、approval、sourcing；state_machine/numbering 未接入 trace；发布流只支持 control_parameter 与 line_type。
8. **没有批次受控的 item 标志**：只有序列标志；批次受控是"写入 batch_id"的数据事实，不是物料开关。

---

## 1. 流程入口的六种形态

| 形态 | 代表机制 | 如何进入 | 同步性 | 适合质量检验吗 |
|---|---|---|---|---|
| A. 事件触发 | workflow `trigger_kind=event`；notification；integration_route；doc_flow | 事件名 + `when` 条件命中 → 起 Run/发通知/发集成 | 异步扫描 | 不适合收货建检；适合 CAPA/通知 |
| B. 路由判定 | fulfillment_routing_rule | 匹配键 + priority → `workflow_key` → `start_run` | 同步 | 可借鉴"规则→流程键"，但检验不需要 |
| C. 审批判定 | approval_policy + DocumentApprovalResolver | 条件命中 → 生成审批任务；无命中=不审批 | 同步 | 适合计划审批 P1 |
| D. 策略/参数 | control_parameter、line_type、config_rule | 按作用域+具体度取一个值/行类型 | 同步 | 适合 `no_plan_policy`，不适合选计划 |
| E. 闸门/挂起 | holds、batch_selection_policy、item flags | 存在 active hold/状态不符 → 阻断或过滤 | 同步 | 直接复用 |
| F. 文档流约束 | doc_flow | 声明数量/单据边 → 校验或触发事件 | 同步 | 可约束检验单来源，不需要 |

---

## 2. 各规则族明细

### 2.1 控制参数（control_parameter）

- 载体：`control_parameter_defs` + `control_parameter_values`。
- 维度：`org_id / document_type_id / line_type_id / item_group_id`（`rule_scenarios.py:65-72`）。
- 选择：候选按 `(specificity_rank, id)` **升序**，首个命中获胜；无命中回落 `default_value`（`control_parameter_service.py:9`、`:238-264`）。
- 特点：**解析结果会快照到单据**，避免运行期漂移。
- 适用：行为开关、容差、策略默认值。
- 不适用：按 item/supplier 精确选择（维度没有 item/supplier，只有 item_group）。

### 2.2 行类型确定（line_type）

- 维度：`document_type_id + item_group_id`；`specificity_rank` 升序（`line_type_service.py:8`、`:179`）。
- 输出：`line_type_id`，决定行行为。
- 与质量关系：可用来决定收货行/检验行的业务类型，但不决定"是否检验"。

### 2.3 供应来源（sourcing）

- 载体：`sourcing_rule` + `sourcing_rule_assignment` + 行过滤/选取。
- 维度：目标组织、item、item_group、用途、评估日期；assignment 的 `specificity_rank` 表达"item > group > 全局"（`sourcing_rule_assignment.yaml:131`）。
- 选择：作用域 + 生效期 + 具体度；规则中心 trace 支持 assignment/filter/select 三段解释（`rule_scenarios.py:106-118`）。
- 启示：这是"作用域 + 具体度 + 生效期"最完整的规则族，质量计划可直接借鉴其 assignment 结构。

### 2.4 履约路由（fulfillment_routing）

- 匹配键：`item_type / procurement_type / delivery_mode / site_id`；空值=通配。
- 选择：`ORDER BY priority ASC, id ASC`，首个命中；无命中取 `is_default`；再没有就报错（`fulfillment_routing_service.py:81-105`、`:117-138`）。
- 输出：`workflow_key`，随后 `start_run`（`:55-79`）。
- 启示：**规则只负责选流程键，不负责执行**；质量计划也可只负责选计划，执行留给领域服务。

### 2.5 审批策略（approval）

- 选择：条件命中后按 `priority DESC, effective_from DESC, id DESC` 排序（`document_approval_service.py:240-265`）。
- 无命中：**不审批**；`approval_enabled` 控制参数可按组织整体绕过。
- 快照：审批策略会快照到单据，避免审批中途换规则。
- 启示：质量计划审批 P1 可直接复用，不必自建审批表；P0 用状态+权限即可。

### 2.6 批次选择策略（batch_selection_policy）

- 作用域：`scope_type + scope_ref`；策略有 `priority`。
- 默认谓词：`quality_status='unrestricted' AND status!='closed'`；`allow_blocked` 才放开 `blocked/inspection`，`closed` 永远排除（`batch_selection_service.py:9-20`、`:106-137`）。
- 启示：抽检取样**不能直接用默认批次选择**（会排除 inspection 批次），需要专用取样查询；这也是"质量状态进入规则"的现成先例。

### 2.7 配置规则（config_rule / config_rule_term）

- 绑定 `item_structure_version`；规则类型 `require/bind/exclude/negate/default/condition`；有 `priority` 与 `severity`。
- 由 `config_rule_guard_interceptor` 在结构保存时执行。
- 启示：适合"物料结构必须包含/禁止某类组件"，不适合流程进入；质量不要借用。

### 2.8 holds（挂起）

- `object_type + record_id + rule_key`；active = `released_at IS NULL`；部分唯一索引 `uq_holds_active` 幂等（`rule_hold_service.py:1-20`、`:51-67`）。
- 没有规则表：`rule_key` 由调用方给出（如 `quality.blocked`）。
- 启示：质量冻结可复用 holds 做"多原因挂起"，但 P0 三值状态已够；P1 再引入，避免双事实。

### 2.9 通知与集成路由

- notification 场景因子：`object_type / event_name / org_id`；trace_policy=all（`rule_scenarios.py:121-128`）。
- integration_route 场景因子：`event_name / object_type / connection_id`；all 命中（`:133-141`）。
- 载体：BO YAML 的 `trigger` 规则 + `source_tags`；订阅表 `change_subscription` 有 `event_types / filter_condition / webhook_url / enabled`。
- 启示：检验拒收后的通知/CAPA 触发应走这里，不要在检验服务里硬编码收件人。

### 2.10 doc_flow / 状态机 / 编号

- doc_flow：声明单据数量/边约束，校验时可 `start_runs_for_event`（`doc_flow_service.py:338-339`）。
- state_machine/numbering：声明在 BO YAML；规则中心标记为只读来源，未接入 trace（`rule_catalog_service.py:1-14`）。
- 启示：检验单状态/编号继续用 schema，不要接规则中心；规则中心只做"可解释"展示 P1。

### 2.11 其他域规则

| 规则 | 载体 | 口径 | 与质量关系 |
|---|---|---|---|
| 定价 | `pricing_determination` | 组织/单据类型 + `specificity_rank` **DESC** | 无关；但证明同名方向可相反 |
| 数据权限 | `permission_rule` / `data_permission_rules` | 条件 JSON + 资源类型；deny 优先 | 质量检验权限沿用它 |
| SLA | `sla_coverage_rule` | coverage + severity + channel + seq | 无关 |
| 税 | `tax_rate` / `tax_code` | 税率表，不是规则引擎 | 无关 |
| 分配 | `allocation_rule` + `allocation_result` | basis/group/target | 无关 |
| 需求分配 | `demand_allocation` | 分配结果/明细 | 无关 |

---

## 3. item 控制参数现状

### 3.1 真正存在的 item 标志

| 字段 | 位置 | 含义 | 质量可用性 |
|---|---|---|---|
| `serial_tracked` | `items.yaml:648-662` | 是否序列受控 | 决定检验范围是序列还是数量 |
| `require_on_receipt` | `items.yaml:663-676` | 收货是否必须录序列 | 不是"必须检验"，不能混用 |
| `require_on_issue` | `items.yaml:677-690` | 发料是否必须录序列 | 不是质量闸门 |
| `inspection_required` | **不存在** | 仅 `item_attribute_values.yaml:51` 注释举例 | 必须新增或种子化 |

**没有 `lot_tracked`**：批次受控没有 item 开关，靠是否写 `batch_id` 表达。质量触发不能写成 `if item.lot_tracked`。

### 3.2 item_attribute_values 能力

- 结构：`item_id + attr_code + org_id + value_text/number/boolean/date/datetime`（字段见 `item_attribute_values.yaml:64-263`）。
- 层级：`parent_object: item`；`org_id` 为空 = L0 全局默认，非空 = L2 组织覆盖（`:168-173`）。
- **没有 category 层**：不能按物料分类设默认值；分类维度要靠检验计划或另建规则。
- 唯一键：`item + attr_code (+ org)` 语义（物理唯一键 `attr_code` 与 `attribute_id` 并存，应用层校验一致）。
- 现状：表存在但**没有 `inspection_required` 定义/取值**；谁都可以写，等于没有事实源。

### 3.3 建议

1. **P0 增加物理列 `items.inspection_required`**（与 `serial_tracked` 同级），收货查询直接可索引；不要用 EAV 承担高频核心开关。
2. 若不允许 DDL：在 `attribute_definitions` 增 `inspection_required`（boolean），并在 item_attribute_values 增 L0 默认行 + 例外行；读取必须走统一 attribute service，禁止散落 SQL。
3. 明确语义分层：
   - `inspection_required`：**是否必须检验**（item 内在要求）。
   - `inspection_plan`：**怎么检**（方法/规格/范围）。
   - `no_plan_policy`：**没有计划时怎么办**（block/warn/skip）。
4. 不要用 `require_on_receipt` 代替 `inspection_required`：前者是序列录入要求，后者是质量要求。

---

## 4. 质量检验应该采用哪种进入方式

### 4.1 结论

| 环节 | 采用机制 | 不采用 | 理由 |
|---|---|---|---|
| 收货建检 | **ReceiptService 同事务直接钩子** + item flag + plan scope + control parameter | workflow event | 事件是异步扫描，破坏同事务回滚 |
| 计划匹配 | **领域表 `inspection_plan`**（scope + priority + 具体度） | 通用规则引擎 | 计划有领域语义（规格/快照/版本），不是纯路由 |
| 无计划策略 | **control_parameter** `quality.inspection.no_plan_policy` | 硬编码 | 可按 org/item_group 配置 |
| 计划审批 | P0 状态+权限；P1 `approval_policy`/task | 自建审批表 | 平台已有审批族 |
| 拒收后动作 | P1 workflow event / notification / integration_route | 检验服务硬编码 | 事件消费者可配置 |
| 质量冻结 | P0 三值状态；P1 holds | 双写 `hold_state` | holds 是唯一挂起事实 |
| 检验→议题 | 领域服务 + `case.source_object` | 规则表 | 一对一，不需要规则 |
| 计划可解释性 | P1 规则中心 source adapter（trace/simulate） | P0 发布流 | 发布流只支持 control_parameter/line_type |

### 4.2 计划匹配的命中口径（必须写死）

建议与 sourcing/control parameter 对齐，而不是与 approval 对齐：

```
作用域优先级（数值越小越优先）：
  10  item + org + supplier + site
  20  item + org + supplier
  30  item + org
  40  item_category + org + supplier + site
  50  item_category + org
  60  org（默认计划）
同分排序：priority ASC, version DESC, id ASC
无命中：按 no_plan_policy（block/warn/skip），不静默放行
```

- 如果引入 `effective_from/to`，必须参与匹配；否则删除，避免"存了不用"的第二事实。
- 命中结果写入检验单快照：`plan_id/plan_version/priority/specificity_rank/matched_reason/policy_value`，供审计解释。
- 所有方向常量集中在 `quality_rule_policy.py` 或 schema 注释，禁止各服务自行解释 `specificity_rank`。

### 4.3 与现有规则族的关系

```
item.inspection_required  ──┐
inspection_plan(scope)     ──┼─→ 建检决策 ─→ 检验单
control_parameter(policy)  ──┘

拒收 ─→ case（领域服务）
     └→ workflow event / notification（P1，可配置）
冻结 ─→ batch/serial quality_status（P0）/ holds（P1）
```

**不要**把建检决策放进 workflow event，也不要把计划匹配搬进控制参数。三层职责分开，才是单一事实。

---

## 5. 规则模型治理建议

1. **建立命中口径矩阵**（一页）：每个规则族声明作用域、排序方向、无命中语义、是否快照、是否可发布、是否可 trace。质量计划新增一行，避免"又一个方向"。
2. **统一常量**：`specificity_rank` 的方向必须按族声明；建议新增枚举 `RankDirection.ASC/DESC`，禁止裸比较。
3. **规则中心只做读侧**：质量计划 P1 注册 source adapter，提供候选集/命中解释/试算；P0 不接入，避免为可解释性改造核心事务。
4. **发布流克制**：只有控制参数/行类型支持 publish；质量计划变更继续走状态机+审计，不强行接发布流。
5. **快照优先**：凡是"进入时选择"的规则（计划、策略、审批），都要在单据上快照；运行期不再回查，防止规则变更影响在途单。
6. **无命中必须显式**：block/warn/skip 三选一，并在单据/日志留痕；禁止默认放行。

---

## 6. 对 P0 实现方案的增量修改

| # | 修改 | 原因 |
|---|---|---|
| A1 | `items` 增 `inspection_required` 物理列（或种子化 attr） | 当前不存在，规格假设落空 |
| A2 | 计划匹配显式 `priority + specificity_rank`，写死 ASC | 平台方向不一致 |
| A3 | 检验单快照 `matched_reason/policy_value` | 可解释、可审计 |
| A4 | 收货建检继续同事务直钩 | workflow event 异步，破坏回滚 |
| A5 | `no_plan_policy` 用 control_parameter（org + item_group） | 现成能力，不新造 |
| A6 | P0 不接规则中心；P1 再做 trace/simulate adapter | 发布流不支持新源 |
| A7 | 冻结只写 quality_status；holds 留 P1 | 避免双事实 |
| A8 | 计划不引入未参与匹配的生效期 | 防止第二事实源 |

---

## 7. 待验证（T0 追加）

1. `items` 是否允许新增物理列；若不允许，attribute seed 的审批/迁移路径。
2. `attribute_definitions` 是否支持 boolean + 默认值/L0 行；读取服务是否统一。
3. `control_parameter_values` 的 `document_type_id` 对库存/收货单据是否可用；不可用则只按 org + item_group。
4. workflow event 是否可能在同一事务内同步触发（若可，仍不建议用于建检）。
5. `specificity_rank` 在现有表是否有 CHECK 约束/默认值；质量新表是否可独立定义。
6. 规则中心 source adapter 的注册成本（P1 预估）。

---

## 8. 来源（代码）

- [workflow.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/workflow.yaml#L50-L60)
- [workflow_trigger.py](file:///d:/filework/excel-to-diagram/meta/core/workflow_trigger.py#L160-L219)
- [rule_scenarios.py](file:///d:/filework/excel-to-diagram/meta/core/rule_scenarios.py#L56-L142)
- [rule_keys.py](file:///d:/filework/excel-to-diagram/meta/core/rule_keys.py#L28-L33)
- [control_parameter_service.py](file:///d:/filework/excel-to-diagram/meta/services/control_parameter_service.py#L238-L264)
- [line_type_service.py](file:///d:/filework/excel-to-diagram/meta/services/line_type_service.py#L179)
- [fulfillment_routing_service.py](file:///d:/filework/excel-to-diagram/meta/services/fulfillment_routing_service.py#L81-L138)
- [document_approval_service.py](file:///d:/filework/excel-to-diagram/meta/services/document_approval_service.py#L240-L265)
- [batch_selection_service.py](file:///d:/filework/excel-to-diagram/meta/services/batch_selection_service.py#L9-L20)
- [rule_hold_service.py](file:///d:/filework/excel-to-diagram/meta/services/rule_hold_service.py#L1-L20)
- [rule_catalog_service.py](file:///d:/filework/excel-to-diagram/meta/services/rule_catalog_service.py#L1-L14)
- [rule_config_publish_service.py](file:///d:/filework/excel-to-diagram/meta/services/rule_config_publish_service.py#L1-L12)
- [items.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/items.yaml#L648-L690)
- [item_attribute_values.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/item_attribute_values.yaml#L156-L173)
