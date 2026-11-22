# 资产域「不复用对象」二次复核

> 版本 v1.0 · 2026-11-22 · 性质：只读研究 + 设计复核（不含代码改动、不提交）
> 关联：[资产域统一模型 v0.2](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-management-domain-model-2026-11-22.md)、[EAM 横向研究](file:///d:/filework/excel-to-diagram/docs/specs/research-eam-vendors-benchmark-2026-11-22.md)
> 目的：对 v0.2 中判定「不复用 / 条件复用」的每个对象做**二次确认**——给出字段/口径证据、复用成本、不复用成本与再评估触发条件，避免「一句不复用」掩盖重复建设。

---

## 0. 复核结论摘要

| # | 对象 | v0.2 判定 | 二次复核结论 | 变化 |
|---|---|---|---|---|
| 1 | `service_request` | 不复用 | **维持不复用**，但定义「service_request → notification」桥接；触发条件明确 | 补充桥接 |
| 2 | `task` / `task_run` / `task_template` | 不复用 | **维持不复用**；但审批复用 `tasks(type=approval)` | 明确审批用法 |
| 3 | `hierarchies` | 不复用 | **维持不复用**（元模型层，非业务数据） | 无 |
| 4 | `item_group` | 不复用为设备分类 | **维持不复用**；P1 `asset_group` 复制其树形形态 | 无 |
| 5 | `item_structure` | 未评估 | **改判：复用**为「设计 BOM / 备件清单模板」；`equipment_bom_line` 只做实际装配（as-maintained） | **改** |
| 6 | `inspection_characteristic` | 未评估 | **改判：条件复用**（P1 作为量纲/上下限/精度库）；`measuring_point` P0 保留自有字段 | **改** |
| 7 | `inspection_plan` | 仅引用 | **维持仅引用**（PM 检验任务引用，不合并测量点） | 无 |
| 8 | `transfer_order` | 未评估 | **改判：条件复用**（序列化且挂物料的设备跨地点调拨，P2） | **改** |
| 9 | `batches` / `handling_unit` | 未评估 | **维持不复用**；散装/批次资产另案 | 无 |
| 10 | `employee` vs `resource` | 都复用 | **维持分工**：employee = 人事主数据，resource = 可调度身份 | 无 |
| 11 | `org_legal_entity` | 未评估 | **改判：财务衔接必须用法人面**，不用裸 `org` | **改** |
| 12 | `type_definition` | 不复用为资产/通知类型 | **维持**：`document_category` 必填，语义是单据类型 | 无 |
| 13 | `sla_*` / `attachment*` / `project*` / `inventory_*` / `purchase_*` | 复用 | **维持复用** | 无 |

> 结论：**4 项改判**（item_structure、inspection_characteristic、transfer_order、org_legal_entity），**8 项维持**。改判全部是「扩大复用」，没有新增表。

---

## 1. 复核方法（5 个判据）

一个对象能否被复用，不能只看「名字像」，逐项过 5 个判据：

| 判据 | 问题 | 不通过的含义 |
|---|---|---|
| C1 语义 | 对象的**业务定义**是否就是目标概念？ | 名称相似但定义不同 → 复用会让对象承担双重语义 |
| C2 行模型 | 子行的粒度/类型是否一致？ | 行类型不同 → 要么改枚举污染，要么加分支 |
| C3 状态机 | 生命周期是否兼容？ | 状态集差异大 → 需要在复用对象上开分支状态机 |
| C4 约束 | 唯一键、必填、归属校验是否冲突？ | 冲突 → 每次写入都要打补丁 |
| C5 跨域耦合 | 复用是否引入不该有的域间依赖？ | 是 → 一个域改动会震到另一个域 |

---

## 2. 逐项复核

### 2.1 `service_request`（维持不复用）

**证据**：

- 定位是「**事件型需求单（服务型共享）**」，与 `requisition`（承诺型）同属需求层。
- 头字段：`request_no`、`title`、`status`、`priority`、`requester_org_id`、`provider_org_id`、`requester_party_id`、`need_date`。**没有 `object_type` / `object_id`，没有设备/位置锚点**。
- 生命周期：`draft → submitted → approved → completed → closed`，另有 `rejected` / `cancelled`；审批复用 `tasks(type=approval)`。
- 行：`service_request_line.line_type ∈ {goods, service}`，goods 要求 `item_id + qty`，service 要求 `catalog_item_id`。

**判据结果**：

| C1 语义 | C2 行模型 | C3 状态 | C4 约束 | C5 耦合 |
|---|---|---|---|---|
| 部分（都是"请求"） | **不通过**（goods/service vs 故障/原因/措施） | **不通过**（审批流 vs 报修流） | 不通过（双组织必填，内部报修常单组织） | 中（服务域 ↔ 运维域） |

**结论**：维持不复用。若强行复用，需要：① 行枚举从 2 值扩到 6 值；② 状态机分叉；③ 加设备锚点与故障行；④ 放宽双组织必填——等于把通知塞进服务单，两边都变脏。

**桥接**：客户报修 → `service_request`（服务域）→ 审批/受理 → 生成 `maintenance_notification`（运维域）→ 转 `work_order`。反向不建。

**再评估触发**：平台决定做「统一需求中心」（所有需求单一张头）时，再评估合并；届时以 `document_type` + `source_object` 两列作为合并成本。

### 2.2 `task` / `task_run` / `task_template`（维持不复用）

**证据**：

- `task` 定位：「统一任务实例（11 态唯一状态列；executor 为维度；**对业务对象仅弱引用**）」，字段含 `workflow_run_id`、`workflow_node_id`、`parent_task_id`、`executor_type`、`assign_policy`、`due_at`、`sla`。
- `task_template` 定位：「**Workflow 静态节点定义**」，明确「平台机制对象——不进通用 BO CRUD / agent 工具 / 自动菜单」。
- `task` 状态只能经任务引擎状态机迁移（`requires_state_machine` 拦截）。

**判据结果**：C2/C3/C4 全部不通过——它是**流程编排任务**，不是「设备上要做的一道工序」；弱引用无法承载工序-设备-物料-工时的强关系。

**结论**：维持不复用。维修工序用 `work_order_operation`；审批用 `tasks(type=approval)`（这是它正确的位置）。

### 2.3 `hierarchies`（维持不复用）

**证据**：文件头写明是「**层级结构元模型**」，用于树形导航、过滤参数、面包屑、上下文字段派生；权威内容是 `hierarchy_scopes`（导航范围规则），不是业务数据行。

**结论**：维持不复用。设备/位置的业务树分别落在 `location.parent_id` 与 `equipment.parent_equipment_id`；`asset_system`（M2）是业务 N:M 视图，也不应塞进 `hierarchies`。

### 2.4 `item_group`（维持不复用为设备分类）

**证据**：`item_group` 是「item 族分类对象」，被 `items.item_group_id` 引用，承载分类级默认与（挂起的）会计属性；树形 + status。

**判据**：C1 不通过（物料分类 ≠ 设备分类）；C5 不通过（设备分类要驱动故障码适用范围、PM 模板、criticality，塞进 item_group 会让物料域承担资产语义）。

**结论**：维持不复用。P1 的 `asset_group` 直接复制其形态（`code/name/parent_id/status` + activate/deactivate），保持平台一致，而不是共享一张表。

### 2.5 `item_structure`（**改判：复用**）

**证据**：

- `item_structure` 是「物料结构（BOM）头」，一版结构 = `(item_id, usage, alternative_no, revision)`；有生效版本唯一性（同一日期仅一个 active）。
- 头注释：「一期只有 `usage=production` 参与展开；**其余用途可存不启用**」。
- 行对象 `item_structure_line` 承载组件、数量、损耗等。

**判据**：C1 通过（设计 BOM 就是"这台型号由哪些件组成"）；C4 通过（按物料+版本，正是模板语义）；C5 可接受（物料域提供模板，资产域只读引用）。

**改判**：把「备件清单 / 标准装配结构」拆成两层：

| 层 | 承载对象 | 说明 |
|---|---|---|
| 设计层（as-designed） | **`item_structure`（复用）** | 型号级标准 BOM；维修备件清单可用 `usage='maintenance'` 存（不参与生产展开） |
| 实例层（as-maintained） | `equipment_bom_line`（新） | 单台设备实际装配：装了什么序列号、换过什么件、当前在位/历史 |

**收益**：不再为「标准备件清单」建模板表；`equipment_bom_line` 只存差异与更换记录，数据量小。
**约束**：`equipment_bom_line.item_id` 应能在所引用 `item_structure` 中找到（若设备挂了物料且有结构）；差异件需 `deviation_reason`。

### 2.6 `inspection_characteristic`（**改判：条件复用**）

**证据**：

- `inspection_characteristic` 是全局主数据：「定义**测什么**——数据类型（numeric/text/boolean/date）、目标值、规格上下限、单位、精度、是否必填、严重度」。
- `measuring_point` 需要：`code`、`category`（测量/计数器）、`unit`、`direction`、`lower_limit/upper_limit`。

**重叠**：单位、上下限、精度、数据类型四项完全重叠；不重叠的是「对象锚点、方向、计数器语义、时间序列」。

**判据**：C1 部分通过（都是"被测量的量"）；C2/C3 不冲突（characteristic 无状态机，只有 active/inactive）；C5 中（质量域 ↔ 运维域，但都是"测量定义"）。

**改判**：分两步走——

- **P0**：`measuring_point` 保留自有 `unit / lower_limit / upper_limit / direction`，不引外键（避免运维域被质量域阻塞）。
- **P1**：`measuring_point.characteristic_id` 可空引用 `inspection_characteristic`；填了则以 characteristic 的量纲/上下限为准，`measuring_point` 只保留方向与计数器语义。收益是「同一测点既做点检又做质量抽检」时口径统一。

**不复用的部分**：`inspection_plan` 仍是质量检验计划（按 item/supplier 适用范围 + 审批 + 版本），不被测量点复用；PM 的「检验」任务只引用它。

### 2.7 `transfer_order`（**改判：条件复用**）

**证据**：`transfer_order_line` 已有 `item_id`（强制 goods）、`qty`、**`serial_no`**、`hu_no/hu_type`、`qty_shipped/qty_received`。

**判据**：C1 通过（跨地点移动物品）；C4 部分不通过（`item_id` 必填，无物料设施无法走）。

**改判**：**条件复用（P2）**——「有物料、按序列管理的设备」在库内/跨库/跨站点调拨，可复用 `transfer_order`（`qty=1` + `serial_no`），并把结果回写 `equipment_installation`；「无物料的设施/建筑」不适用，仍走安装使用期。

**注意**：设备调拨不是库存数量事务（除非设备同时是库存品）；复用调拨单只借它的**单据流程与审批**，库存事务仍按 `item.serial_tracked` 决定是否记账。

### 2.8 `batches` / `handling_unit`（维持不复用）

- `batches`：批次是**同质物料的号段**，设备的身份是单件（serial）。散装/计量型资产（油罐、气瓶组）若要管理，应按「容器 + 批次 + 测量点」另案，不把 batch 当资产。
- `handling_unit`：包装/容器（托盘、箱），不是资产。

### 2.9 `employee` vs `resource`（维持分工）

- `employee`：人事主数据（人员属性、组织归属）。
- `resource`：可调度身份，`resource_kind` 含 person/equipment/vehicle/tool/site/vendor，带 calendar/capacity/rate。
- 结论：报修人/负责人用 `employee`；派工/工时用 `resource`（`person_ref` 关联 employee）。不把 employee 直接当派工资源，也不把 resource 当人事主数据。

### 2.10 `org_legal_entity`（**改判：财务衔接用法人面**）

**证据**：`org_legal_entity` 是「法人主体面」，谓词取 `org_functions` 中具备 `legal_entity` 职能的 org；文件明确「直接 target_bo: org 会让下拉返回全部组织（部门/测试组）」。

**判据**：C4 不通过——`asset_financial_link` 若用裸 `org_id`，法人归属会被部门/团队污染。

**改判**：`asset_financial_link` 增加 `legal_entity_org_id`（引用 `org_legal_entity` 面），用于财务同步的法人归属；`equipment.org_id` 仍是运维组织，两者不混。

### 2.11 `type_definition`（维持不复用为资产/通知类型）

**证据**：`type_definition` 的 `header` 层要求 `document_category` 必填、`line` 层要求 `line_category` 必填；定位是「单据类型 / 行类型的统一载体」。

**结论**：设备分类、通知类型、故障类型都不是「单据类型」，用 `enum_type` + `attribute_definition` 更贴切；只有工单/通知作为**单据**时，其类型才可走 `type_definition`。

### 2.12 已确认复用的对象（维持）

`sla_coverage/rule/milestone`（响应/修复时限）、`attachment/attachment_link/document_type/document_serial_link`（文档）、`project/project_task`（大修 WBS）、`inventory_*`/`purchase_*`（备件与来源）、`calendar/shift`（排程）、`address`（位置地址）、`serial_number/serial_transaction`（实物身份与事件账）、`resource_group`/`operation_resource_requirement`（工作中心与资源要求）、`attribute_definition`（扩展属性）、`event_outbox`（事件）。

---

## 3. 对 v0.2 的增量修订（R1–R8）

| # | 修订 | 影响章节 | 优先级 |
|---|---|---|---|
| R1 | `equipment_bom_line` 明确为 **as-maintained**（实际装配 + 更换历史）；标准 BOM/备件清单复用 `item_structure`（`usage='maintenance'`） | 对象清单 / 5.2 | P0 |
| R2 | `measuring_point` P0 保留自有量纲字段；P1 加可空 `characteristic_id` 引用 `inspection_characteristic` | 5.4 / P1 | P1 |
| R3 | `asset_financial_link` 增加 `legal_entity_org_id`（法人面），与 `equipment.org_id`（运维组织）分离 | 5.10 | P0 |
| R4 | 明确 `transfer_order` 条件复用：有物料 + 序列化设备调拨（P2）；无物料设施不走调拨 | 4.4 / P2 | P2 |
| R5 | 明确 `service_request → maintenance_notification` 单向桥接，不合并 | 5.7 / 4.4 | P0 |
| R6 | 明确审批复用 `tasks(type=approval)`，不新建审批表 | 2 / 9 | P0 |
| R7 | `item_group` 不复用；P1 `asset_group` 复制其树形形态（code/name/parent/status） | 4.4 / P1 | P1 |
| R8 | 复核 5 判据写入设计评审模板，后续新增对象复用判断按此执行 | 本文 §1 | — |

---

## 4. 再评估触发条件（写进待决问题）

| 对象 | 触发条件 | 届时动作 |
|---|---|---|
| `service_request` | 平台启动「统一需求中心」 | 评估 `document_type + source_object_type/id` 合并 |
| `inspection_characteristic` | 同一测点需要同时服务点检与质量抽检 | 落 `measuring_point.characteristic_id` |
| `transfer_order` | 出现跨站点设备调拨需求且设备挂物料 | 以 `serial_no` 接入调拨行 |
| `task` | 维修需要人工审批节点 | 只复用 `tasks(type=approval)`，不碰执行任务 |
| `item_structure` | 设备 BOM 需要型号级标准件清单 | 以 `usage='maintenance'` 建结构，不建新模板表 |

---

## 5. 证据清单

| 对象 | 文件 | 关键证据 |
|---|---|---|
| `service_request` | `meta/schemas/service_request.yaml` | 头注释①–⑤；状态 draft→submitted→approved→completed→closed；行 line_type goods/service |
| `task` | `meta/schemas/task.yaml` | 「对业务对象仅弱引用」；`workflow_run_id` / `workflow_node_id`；11 态 |
| `task_template` | `meta/schemas/task_template.yaml` | 「Workflow 静态节点定义」「平台机制对象」 |
| `hierarchies` | `meta/schemas/hierarchies.yaml` | 文件头「层级结构元模型」，用于导航/过滤/面包屑 |
| `item_group` | `meta/schemas/item_group.yaml` | 「item 族分类对象」，被 `items.item_group_id` 引用 |
| `item_structure` | `meta/schemas/item_structure.yaml` | 版本键 `(item_id, usage, alternative_no, revision)`；「其余用途可存不启用」 |
| `inspection_characteristic` | `meta/schemas/inspection_characteristic.yaml` | 全局主数据；data_type 四值；target/lower/upper/uom/precision |
| `inspection_plan` | `meta/schemas/inspection_plan.yaml` | 适用范围 item/category/supplier + 审批 + 版本 |
| `transfer_order_line` | `meta/schemas/transfer_order_line.yaml` | `item_id` 必填 goods；`serial_no`、`hu_no`、`qty_shipped/received` |
| `org_legal_entity` | `meta/schemas/org_legal_entity.yaml` | 法人面谓词读 `org_functions`；裸 org 会返回部门/测试组 |
| `type_definition` | `meta/schemas/type_definition.yaml` | header 必填 `document_category`，line 必填 `line_category` |
| `batches` / `handling_unit` | `meta/schemas/batches.yaml` / `handling_unit.yaml` | 批次 = 同质物料号段；HU = 包装容器 |
| `resource` / `employee` | `meta/schemas/resource.yaml` / `employee.yaml` | resource_kind 六类；employee 为人事主数据 |
