# Oracle Fusion Cloud SCM 供应链编排机制研究

> 研究日期：2026-12-12 ｜ 版本：**v2（2026-12-12 细化：新增 §11 逐环节对标、§12 修订与补齐清单）** ｜ 版本基线：Fusion Cloud SCM 26C/26D（供应编排与订单编排）、11g R1（DOO 渊源）
> 目的：为「MTO 履约编排」对标研究提供外部参照，明确 Fusion 的编排范式、状态与异常模型，以及本项目已有能力与缺口。
> 证据等级：`[CONFIRMED]` 官方文档 ≥2 处一致；`[SINGLE-SOURCE]` 单处官方文档；`[P3]` 社区/培训资料。

---

## 1. 执行摘要

1. **两级编排分工**：订单编排（Order Management 的 orchestration process）负责「如何履约交付给客户」；供应编排（Supply Chain Orchestration，SCO）负责「如何把供应造出来」。两者之间通过**供应请求 / 供应订单**解耦，订单编排不直接创建采购单、工单、调拨单 [cite:2][cite:3]。
2. **SCO 的主链是五步**：接收请求 → 变换并指派编排进程 → 编排供应订单 → 通信（调用履约系统 Web 服务并回传变更） → 履约与关闭 [cite:3]。
3. **编排进程（orchestration process）承载四项职责**：过程计划（process planning，按任务时长排起止日期）、变更管理（change management）、跟踪（tracking：步骤/执行单据/整体状态）、异常处理（exception） [cite:3][cite:4]。
4. **流程族是预置的、可改不可造的**：back-to-back（make / buy / transfer）、drop ship、调拨、合同制造、寄售；每族由预置 Composite 承载，通过**指派规则**把供应订单挂到某个进程 [cite:5][cite:6]。
5. **变更与异常是一等公民**：供应不足/超量时先**锁行**、再**另寻源**，找不到才创建 exception 并通知上游；异常可在「Manage Supply Exception Requests」处理、修复后**重新提交供应订单** [cite:4]。
6. **挂起按任务粒度**：hold 不是整单开关，而是按编排进程中的任务（如 schedule 全部步骤）定位 [cite:9]。
7. 历史渊源：Fusion 的编排范式来自 DOO（Distributed Order Orchestration）——**分解（decomposition）→ 编排订单 / 履约行（fulfillment line）→ 指派编排进程 → 任务层（task layer）调服务** [cite:10][cite:11]。

---

## 2. 概念分层：谁编排谁

| 层 | 负责对象 | 产出 | 不负责 |
|---|---|---|---|
| 订单编排（Order Management） | 销售订单行 → 履约行 | 履约计划（排程、预留、发运、开票等任务的序列） | 不创建供应（采购/工单/调拨）[cite:2] |
| 供应编排（SCO） | 供应请求 → 供应订单 | 采购单 / 工单 / 调拨单的创建、变更、关闭 | 不负责对客户交付发运 [cite:3] |

- 订单编排把「供不上」的诉求**下推**为供应请求（supply request），SCO 再把请求**变换**为供应订单（supply order）并执行 [cite:2][cite:3]。
- 文档明确：供应订单的编排进程与业务规则「由 Oracle 预置优化」，用于创建和管理**在库供应**的采购单/工单/调拨单 [cite:2]。

**对本项目的含义**：`work_order`（工单）在我们的模型里同时承担「客户交付单元」与「供应制造单元」两职；Fusion 在概念上把它们拆成销售订单行（demand）与供应订单（supply）。这是**后续若引入多来源供应（自制/外购/调拨）时必须先做的概念拆分**，否则闸口、对账、发运三处会持续共用同一行数据。

---

## 3. 五步主链

`how-supply-orchestration-works` 给出的标准流水 [cite:3]：

| 步骤 | 内容 | 关键机制 |
|---|---|---|
| 1 接收请求 | Planning Central、Order Promising + Order Management、Inventory（min-max）、FBDI | 多个来源的请求合并为**一套数据**再起流程 |
| 2 变换与指派 | 供应订单默认与富化规则、执行单据创建规则、指派规则 | 属性映射/改写（优先级、供应商、币种）；决定用调拨单还是采购单 |
| 3 编排供应订单 | 进程内的步骤创建供应并做履约任务 | 过程计划 + 变更管理 + 跟踪 |
| 4 通信 | 按履约系统生成 XML，调用 Web 服务；接收回传状态 | 回传的状态/数量变化进入变更管理 |
| 5 履约与关闭 | 制造、采购、仓库各自履约；订单发运后**关闭供应订单** | 关闭动作由「发运完成」触发 [cite:5] |

back-to-back 的 make 流示例：请求 → 供应订单 → 交 Inventory 的 Materials Management **建工单** → 生产 → 监控履约会用到哪些组件与在库情况 [cite:5]。

---

## 4. 编排进程的四项职责

| 职责 | 文档口径 | 反面（没有它会怎样） |
|---|---|---|
| Process planning | 按每个任务的时长确定各步骤起止日期，从而给整体排程 [cite:3] | 任务只能串行即时执行，无法给出承诺日期 |
| Change management | 识别供需变化并调整，使数量与日期平衡；预置规则免配置 [cite:4] | 手工改单，易超供或欠供 |
| Tracking | 跟踪每步进度、执行单据状态、整体进程状态 [cite:3] | 上游只能靠人问，无 360 视图 |
| Exception | 差异无法消化时创建异常并通知履约系统/计划员 [cite:4] | 差异静默丢失（正是我们在 P2-d 修掉的缺陷类型） |

变更的**标准处置序列**（官方示例：供方把 100 减到 75）[cite:4]：

1. **锁行**（防止继续被改）；
2. 为该缺口**另寻供应源**；
3. 找到 → 建新的履约单据并回写；找不到 → **创建 exception** 并通知；
4. 人工在「Manage Supply Exception Requests」处置，**修复后重新提交**供应订单 [cite:4]。

---

## 5. 预置流程族与 Composite

| 流程族 | 说明 | Composite（预置） |
|---|---|---|
| Back-to-Back | 需求与供应建议合并后按需造/买/调，直连单一需求 | `DOS_DosOrchB2BPurchaseProcessComposite`、`…B2BTransfer…`、`…B2BMake…`、`…B2BATP…` [cite:6] |
| Contract Manufacturing | 合同制造组织承接 make / p2p | `DOS_DosOrchB2BContractMfgProcessComposite`、`DOS_DosOrchP2PContractMfgProcessComposite` [cite:6] |
| Simple Buy / Make / Transfer | 由计划发起的单动作请求 | `DOS_DosOrchSimple{Buy|Make|Transfer}{Create|Update|Cancel}ProcessComposite` [cite:6] |
| Drop Ship | 供应商直发客户，采购单带直发指令 [cite:4] | 预置（文档未列 Composite 名）`[SINGLE-SOURCE]` |
| 寄售 / 调拨 | 寄售库存、跨组织调拨 | 预置 [cite:4] |

- 预置流程**可修改**以适配实施要求，但流程族本身不是客户自造 [cite:4]。
- 「用 Composite 计划供应」= 以**定时进程**周期性运行各编排进程 [cite:6]；这与我们 P2-g 用 `job`（cron）驱动对账、再派生处理任务的思路同构。

---

## 6. DOO 渊源：分解 → 履约行 → 编排进程

11g 的 DOO 定义仍然能解释今天的行为模型 [cite:10][cite:11]：

- **Decomposition**：按产品转换规则把销售订单拆成「可履约的逻辑块」，生成**编排订单（orchestration order）**——由编排订单行与**履约行（fulfillment line）**构成 [cite:10][cite:11]。
- **分组与指派**：履约行按组指派给某个编排进程，得到逐步的履约计划 [cite:10]。
- **编排**：编排进程给出**步骤序列**，以及前向/后向计划、变更补偿方式、可见状态集 [cite:10]。
- **任务层（task layer）**：进程对履约系统的调用通过 TL 服务完成；进程定义同时包含计划细节、变更管理参数与工作台可见状态 `[P3]` [cite:12]。
- 拆分（split）只在 model 层允许，并按比例级联到子履约行 [cite:11]。

**对本项目的含义（v2 细化修订）**：我们**有**显式履约行实体 —— `fulfillment_orders` / `fulfillment_order_lines`（`meta/migrations/v164__fulfillment_orders_foundation.py:30-35`）。头状态是**派生值**（全行 pending → draft；allocated/released → planned；任一行 rejected → exception …，见 `meta/schemas/fulfillment_order.yaml:376-408`），行才是真状态机（`pending → allocated → released → picked_up/fulfilled`，见 `meta/schemas/fulfillment_order_line.yaml:846-853`）。
缺的**不是**履约行实体，而是行上的**步骤序列绑定**：Fusion 的履约行携带「这一行按哪套步骤履约」，我们的步骤只存在于模板（`meta/services/fulfillment_templates.py`），且模板实例（`workflow_runs`）与履约行没有在生产链路建立关联。

---

## 7. 状态、挂起与错误

- **挂起是任务粒度的**：对销售订单按 hold name 指定「挂在编排进程的哪个位置」，例如 `SCHLD_ALL` = 挂住所有排程步骤 [cite:9]；hold 也会挂在订单行或履约行上 [cite:9]。文档示例的进程任务序列是 **Schedule → Reserve → Ship → Invoice** [cite:9]。
- **变更卡住的状态**：自定义编排进程在补偿阶段调外部系统时，订单可能停在 **Change Pending**（运维层面的已知症状，需在进程里去掉预留步骤规避）[cite:13]。
- **状态可见性属于进程定义的一部分**（哪些状态在工作台可见）`[P3]` [cite:12]。

**对本项目的含义**：我们的挂起/阻断目前是「工单状态 + 闸口 reasons」，粒度是**整单**（`gate=block` 即整体不可发运）。若要达到 Fusion 的粒度，需要「按动作/按步骤」的阻断声明，而不是在每个 handler 里 `if` 判定——这与我们 P2-g 刚建立的「策略表唯一声明」方向一致，是自然的下一步。

---

## 8. 代价与约束（常被忽略的部分）

- 编排进程**不能绕过**：供应单据的数量/日期变更应由编排处理，直改单据会让「供需平衡」判断失真 [cite:4]。
- 异常处理仍是**人工闭环**（Manage Supply Exception Requests + 重新提交），自动化只到「找到替代源」为止 [cite:4]。
- 预置流程族的定制需要发布/部署编排进程（培训材料提到 release & deploy）`[P3]` [cite:12]，意味着**改动成本高于配置成本**。

---

## 9. 与本项目 MTO 履约编排的对标

| Fusion 概念 | 本项目对应物 | 状态 |
|---|---|---|
| 供应订单（supply order） | `work_orders`（`order_type=production`，`source_demand_type/ids` 指向需求） | 已有，但与需求同表混用 |
| 编排进程步骤 | `fulfillment_templates` 已声明四套步骤序列（stock：pick→ship→deliver；mto：produce→pick→ship→deliver；service：dispatch→onsite→confirm→close；mixed：ship→deliver→install→accept） | 声明有、运行未接线：`start_fulfillment_run` 仅被 tests 与 `meta/tools` 引用，`meta/api` 无入口 |
| Process planning | `jobs`（cron 驱动的 `mto_tri_reconcile_daily`） | 部分：有计划作业，无任务时长/排程模型 |
| Change management | `work_order_completion.gate_decision` + `GATE_REASONS` 策略表 | 部分：单点判定，无「锁行→另寻源→回写」链 |
| Tracking（360 视图） | `deliveries/delivery_lines` posted_qty + 对账 `items/by_attribution` | 部分：有口径，无跨单据 360 视图 |
| Exception + resubmit | `wo.not_ready_to_ship` 事件 + `mto_tri:*` 派生 `wms_count` 任务 | 部分：有派生任务，无「另寻源/重提交」动作 |
| Hold（任务粒度） | 整单闸口 `gate=block` / 工单状态 | 缺：无按步骤/按动作的 hold |
| Firm link（需求↔供应强绑定） | `deliveries.source_doc_type/source_doc_id` | 已有（按工单绑定） |
| Close（发运后关供应单） | 关单门禁 `WO_CLOSE_COMPLETION_SHORT` | 已有，语义等价 |

### 9.1 差距清单（按投入产出排序）

1. **编排步骤元数据化**：把「工单 → 完工入库 → 发运 → 开票」的步骤序列写成声明（如 `orchestration_flow.yaml`），执行器按声明推进；现有 `action_runtime` 只声明单动作，没有「序列 + 前后置条件」。收益：新增流程族（外购/调拨）不必改执行器。
2. **按步骤的 hold**：把阻断从「整单 gate」下沉为「步骤级 hold（含原因码与释放条件）」，与 P2-g 的策略表合并为同一张声明表。
3. **变更管理的最小闭环**：完工不足/超发时，先按「锁行 → 找替代源（改派工单/拆单）→ 不行则 exception」实现三分支；当前我们只有「报差异 + 派生任务」。
4. **异常重提交**：`wms_count` 任务完成后应能**重跑对账并回写**，而不是只关闭任务；否则异常闭环缺失最后一跳。
5. **供应请求与供应订单解耦**：若引入外购/调拨，需要独立的需求→供应转换层（当前 `work_order` 兼任两者）。
6. **360 视图**：以只读派生（不做新实体）提供「需求单 → 工单 → 完工入库 → 发运 → 发票」链路视图。

### 9.2 不建议照搬的部分

- 预置 Composite 式的「进程即代码/流程引擎」：我们的 `action_runtime` + `jobs` 已能覆盖，引入 BPMN/流程引擎会制造第二套执行事实（与 P2-g 的单一事实源原则冲突）。
- Oracle 的异常人工池（Manage Supply Exception Requests）：我们的 `tasks` 已承担人工闭环，再建异常池会重复。

---

## 10. 结论

1. Fusion 的编排价值不在「流程引擎」，而在**三层分离**：需求（订单编排）/ 供应（SCO）/ 执行（制造、采购、库存）+ 编排进程的**四项职责**（计划、变更、跟踪、异常）[cite:3][cite:4]。
2. 我们当前的 MTO 链条在**口径与闸口**上已对齐（P2-d/P2-g），真正的差距集中在**步骤级声明、hold 粒度、变更三分支、异常重提交**四点。
3. 推荐演进顺序：**先接线（`start_fulfillment_run` 入口，§12.2 P0）** → 步骤元数据化（1）→ 步骤级 hold（2）→ 异常重提交（4）。这三项都在现有 `action_runtime` / `jobs` / `tasks` 之上增量实现，无需新执行引擎。接线之所以在元数据之前，是因为模板目前无任何生产调用点，不先接线就无法验证元数据是否够用。

---

## 11. 逐环节细化对标（v2，2026-12-12 追加）

> 本节把「零售 / 电商 / 2B / 上门 / 发运 / 转运 / 拣货 / 生产完成 / 供应商-客户发货 / 到货 / 验收 / 仓内 / 开票 / 退货」拆成 13 个环节，逐项对照官方机制与本项目实现。
> 判定口径：**对等**（能力与语义都成立）/ **声明有·运行缺**（代码齐但无生产调用点或未接线）/ **缺**（无实体或无机制）。

### 11.1 Fusion 编排步骤的声明结构（全文最关键的一条）

`ShipOrderGenericProcess` 的六步 [cite:14]：

| 步骤 | 服务 | 作用 |
|---|---|---|
| 100 Schedule | Create Scheduling | 按销售订单交期生成排程 |
| 200 Create Reservation | Create Inventory Reservation | 预留库存，避免他单占用 |
| 300 Create Shipment Request | Create Shipping | 生成运输计划（承运商按时送达） |
| 400 Wait for Shipment Advice | Wait for Shipment | **等待**承运商送达确认（异步回执） |
| 500 Create Invoice | Create Billing Lines | 生成应收计费行 |
| 600 Wait for Invoice | Wait for Billing | **等待** Receivables 确认开票完成 |

每一步都要声明三件事 [cite:14]：**依赖**（是否分支、分支条件）、**计划**（默认前置时长、按条件设前置时长的业务规则、期望的履约系统状态、哪一步算完成）、**变更管理**（更新/取消消息用哪个任务服务、按条件的处理业务规则）。状态值按进程配置映射（`SCHEDULED` vs `FULFILLMENT_SCHEDULED` 并存）[cite:14]。

⇒ **这三件事是「步骤元数据」的最小完备集**。本项目四套模板只声明了 step 名 + 顺序（`fulfillment_templates.py:80-148`），没有前置时长、期望状态、完成判定步、变更处理规则 —— 这是「模板」与「编排进程」的实质差距。

### 11.2 13 个环节对照

| # | 环节 | Fusion 机制（证据） | 本项目实现（证据） | 判定 |
|---|---|---|---|---|
| 1 | 订单接入（零售/电商/2B） | FBDI Order Import Template / REST API / OM Extensions，由 `Import Sales Orders` 计划进程导入；**Fusion 自身也不内置 POS/电商**，靠源系统接入 [cite:28][cite:29] | `sales_order.yaml:1726` 有 `channel`（`b2b/retail/ecommerce`）、`order_source`、`source_order_no` 唯一索引做幂等；全库无 shopify/taobao/jd/POS 适配器 | 对等（模型齐、接入同为外部责任） |
| 2 | 履约通道分派 | 订单编排按 flow 分支（ship / pickup / onsite 等），分支条件写在步骤依赖里 [cite:14] | `fulfillment_type` 四值（delivery/pickup/onsite/remote）+ `meta/core/fulfillment_source_profile.py:39-44` `CHANNEL_BY_FULFILLMENT_TYPE={delivery:ship, pickup:pickup, onsite:onsite, remote:remote}`；`INBOUND_FORBIDDEN_CHANNELS=('ship','pickup')` 阻入库方向误用 | 对等（通道有，分支靠 if 而非声明） |
| 3 | 编排执行（步骤推进） | 进程按 100→600 顺序执行，`Monitor Order Fulfillment` 看每个 fulfillment task 的状态与 **jeopardy（风险）** [cite:15] | `wf-fulfill-stock`=pick→ship→deliver、`mto`=produce→pick→ship→deliver、`service`=dispatch→onsite→confirm→close、`mixed`=ship→deliver→install→accept；`workflow_engine.advance_run/execute_task` 齐备，但**无 API/业务调用点** | 声明有·运行缺（最优先补齐项） |
| 4 | 承诺与寻源 | GOP：先消耗现有供应再建新供应（ATP Time Fence 可反转）；分配规则按客户/组织/区域/需求类给百分比；寻源规则指定 make/buy/transfer 与最优地点；CTP 消耗物料/产能/供应商 [cite:19][cite:20][cite:21] | `fulfillment_sourcing_service.decide()` 规则链：单点满足整单→可用量充足→时效→成本→拆单收益；候选来自 `stock_availability_service.eligible_locations`；决策全量写 `audit_logs` 可回放 | 缺承诺层（无 ATP/CTP/分配百分比/承诺日期） |
| 5 | 预留 | Step 200 Create Reservation [cite:14] | `apply_decision` 经 `create_fulfillment_lines` 建行后按行写预留，不直接动余额 | 对等 |
| 6 | 拣货 / 波次 | Create Pick Wave → Confirm Pick Slips；释放后发运行状态变 `released to warehouse`；可设 `automatically ship on manual pick confirm` [cite:16][cite:17] | `work_execution_service` 内 `PickTaskService`(L515) / `WaveService`(L1007) + `wave_allocation_service` 分配预留；波次→拣货→发运的跨对象串联只在模板里以 `shipment.pick` 单点出现 | 能力有·串联缺（无 `released to warehouse` 中间态） |
| 7 | 发运 / 交付 | Ship confirm = 全部行装车即 `confirmed`；`closed` 是终态且**不可重开**（confirmed 可重开）；ship confirm rule 决定必做任务与单据 [cite:18]；第三方物流走 Shipment Advice 异步消息 | `shipment_service`：`draft→released→staged→shipped→delivered→closed`（+cancelled/reversed），`ship_confirm()`→`_post_issue_inventory()` 过账出库+在途；`delivery_action_service` 用 doc_type 统一七动作（release/confirm_dispatched/confirm_received/confirm_posted/close/cancel/reverse） | 对等（且门面更统一）；缺 step 400 式「等第三方回执」 |
| 8 | 到货 / 验收 | 收货 → Put Away（目的地=Inventory 时自动更新库存）[cite:32]；收货参数勾选 `Use quality inspection plan` 后走 QM 抽样（如 10%）；inline 检验**一个样本不合格则整批拒收** [cite:22][cite:23]；处置：返工/报废/RTV [cite:22 同源处置] | `receipt_service`（门面+14 Mixin，`lifecycle_mixin.confirm_posted→post` 为过账点）；`quality_inspection_service.create_inspection`（无检验点直接放行）→ `release_inspection_result` 写 `batches.quality_status`；`stock_query_predicates.batch_eligibility` 只放 `unrestricted` | 对等（门禁更硬）；缺显式 Put Away 步与 RTV 处置动作 |
| 9 | 生产完工 | 工序交易报 Complete/Reject/Scrap；**undercompletion 容差**让欠产工单仍可置 Completed 并打 `Undercompleted` 标记；末工序被欠产时只能 reverse to ready [cite:24]；拒收量处置 Scrap / Reverse to Ready [cite:25] | `work_order:create_completion_receipt` → 仅草稿（`meta/services/work_order_fulfillment_actions.py:66`）；完工批次默认 `quality_status='inspection'`；关单门禁 `WO_CLOSE_COMPLETION_SHORT`，`receipt_short` 策略已从 warn 收紧为 **block**（P2-g） | 对等（口径更严）；缺容差参数化（当前欠产一律阻断，无「容差内自动完工」）与工序级 scrap/reject 处置 |
| 10 | 转运 / 调拨 | 调拨单 + in-transit shipment（甚至可脱离 TO/PO 独立建在途发运）；在途按寄售/账龄规则处理 [cite:33] | `transfer_order` 仅 `draft→released→closed`（无 in_transit 态）；`transfer_shipment.post()` 过账；在途语义靠 `stocking_type='transit'`（`stocking_type_policy.py:24,47`，不计入盘点/可用） | 单据有·在途语义弱（无在途台账、无调拨编排） |
| 11 | 上门 / 现场服务 | Field Service Debrief：装机配件→物料发放事务，退件→物料退回事务 [cite:30]；Service Logistics 管现场备件库位、退件回中心仓、坏件维修返修 [cite:31] | `onsite` 由工单驱动（`work_order.dispatch/onsite/confirm/close`，`fulfillment_action_registrations.py`）；`service_request` 仅受理（`case_service.py:500`），`service_event.yaml` **只有 schema 无写入服务** | 执行有·备件闭环缺（无服务车库存/退件/返修） |
| 12 | 退货 / RMA | RMA 基于原单（须 closed 或 partially closed）；创建时**自动在 Receiving 生成 RMA 记录、在 Shipping 生成发运**；退货单必须经业务规则/扩展/Web 服务指派编排进程，且只能用 `ItemCategoryCode` 属性 [cite:26][cite:27] | 销售退货 = 销售订单的逆向动作（`create_sales_return_handler` / `request_refund_handler` / `receipt_actions.receive_sales_return`）；`fulfillment_source_profile.SOURCE_OBJECT_TYPES` 含 `sales_return`；无 RMA 主对象、无逆向物流、无退货编排指派 | 缺（三段散落在原单上，无主对象） |
| 13 | 开票 / 结算 | Step 500 Create Invoice + **Step 600 Wait for Invoice**（等 AR 回执）[cite:14] | `customer_invoice`：`draft→issued→sent→partially_paid→paid→void`，`billing_method=contract/milestone/on_delivery`；无 GL 凭证/总账过账；三方对账作业 `mto_tri_reconcile` 默认 `paused` + `diagnostics_mode=shadow` | 单据对等·闭环缺（无「等 AR 回执」步、无财务过账） |

### 11.3 由细化对比得出的三个结构性结论

1. **我们的强项在「口径与门禁」，弱项在「步骤运行态」**。数量口径（完工量/发运量/收货量/可用量）已在 P2-d/P2-g 收敛为单一函数，质检与关单门禁比 Fusion 更硬（Fusion 用容差放行，我们直接 block）；但 Fusion 的每步「前置时长 / 期望状态 / 完成判定」在我们这里不存在，导致无法回答「这单卡在第几步、预计何时完成」。
2. **模板已备但没有生产入口，是当前最大的单点缺口**。四套 `workflow_key` 的步骤序列与 `workflow_engine` 执行器都在，缺的是「履约单建单后触发 `start_fulfillment_run`」这一根线；这也是 §9.1 第 1 条（步骤元数据化）之前必须补的前置。
3. **零售 / 电商的缺口不在模型，而在接入**。Fusion 同样不内置 POS/电商，靠 FBDI/REST 导入；我们有 `channel` + `order_source` + `source_order_no` 幂等键，可直接承接。真正的缺口是**退货（RMA 主对象）与服务备件闭环**，这两项 Fusion 有独立对象（Receiving 的 RMA 记录、Service Logistics 的备件库位），我们连实体都没有。

---

## 12. 修订与补齐清单（v2）

### 12.1 本次修订（更正 v1 的两处判断）

| 位置 | v1 判断 | v2 更正（含证据） |
|---|---|---|
| §6 末段 | 「没有一层显式的 fulfillment line 实体」 | **错**。`fulfillment_orders` / `fulfillment_order_lines` 自 v164 即存在；头状态派生、行状态机在 `fulfillment_order_line.yaml:846-853`。缺的是「行 ↔ 步骤序列」的绑定 |
| §9 表格「编排进程步骤」行 | 「步骤顺序靠状态机而非进程定义」 | **不准确**。步骤序列已在 `fulfillment_templates.py:80-148` 声明为四套模板；问题是 `start_fulfillment_run` 无 API/业务调用点，「编排未跑」而非「未声明」 |

### 12.2 补齐顺序（按依赖关系，不按工作量）

> P0 两项已细化为实现规格：[spec-fulfillment-orchestration-wiring-2026-12-12.md](spec-fulfillment-orchestration-wiring-2026-12-12.md)（M1 接线 / M2 步骤元数据化）。
> P1 四项（步骤级 hold / 欠产容差 / shipment advice 等待步 / 变更三分支 + F4 迁 YAML）已细化为：[spec-fulfillment-orchestration-p1-2026-12-12.md](spec-fulfillment-orchestration-p1-2026-12-12.md)。

| 优先级 | 事项 | 落点 | 依赖关系 |
|---|---|---|---|
| P0 | 履约单建单后触发 `start_fulfillment_run`（补 API + 建单钩子） | `meta/api` 新路由 + `fulfillment_order_service.create_fulfillment_order` 尾部 | 无；解锁后面全部 |
| P0 | 步骤元数据化：把四套模板的步骤从 `py` 常量搬到声明（前置时长 / 期望状态 / 完成判定步 / 变更处理规则） | `meta/schemas/` 新增 `orchestration_flow.yaml` 或 `fulfillment_workflow*.yaml` | 依赖上一条（先有入口才验证得了） |
| P1 | 步骤级 hold（原因码 + 释放条件），与 P2-g 策略表合并为同一张声明表 | `work_order_completion` 策略表扩展 | 依赖步骤元数据化 |
| P1 | 欠产容差参数化：`receipt_short` 从「一律 block」升级为「按物料/工单类型给容差，容差内自动完工 + 打 undercompleted 标记」 | `fulfillment_completion_shadow_service` / `WO_CLOSE_COMPLETION_SHORT` | 与 Fusion `Undercompleted` 语义对齐 |
| P1 | shipment advice 等待步（第三方物流/TMS 异步回执） | 发运模板新增 wait 步 + `delivery_action_service` 回执动作 | 独立 |
| P2 | RMA 主对象（退货单：原单引用 + 收货记录 + 逆向发运 + 指派编排） | 新 schema + `sales_return` 从「订单内动作」升为独立单据 | 与环节 12 缺口直接对应 |
| P2 | 服务备件闭环（服务车 `service_van` 已在 stocking_type 里，但无退件/返修/备件库位流转） | `service_request` ↔ `stocking_type='service_van'` ↔ 退货区 | 与环节 11 对应 |
| P2 | 调拨在途台账（当前只靠 `stocking_type='transit'` 隐式表达） | `transfer_shipment` 增在途视图或 `delivery_ledger` 扩展 | 与环节 10 对应 |

### 12.3 仍不建议照搬

- Fusion 的 Composite 流程引擎与「进程即部署物」：`action_runtime` + `jobs` 足够，引入会造第二套执行事实。
- Fusion 的人工异常池（Manage Supply Exception Requests）：`tasks` 已承担人工闭环。
- **新增不建议项**：Fusion 的「每进程一套自定义状态值映射」[cite:14]。我们四套状态机风格已不统一（shipment 小写、work_order 首字母大写、transfer_shipment draft/posted），再引入「按进程映射状态」会让状态变成三套坐标。应反向收敛为统一状态词表，而不是扩展映射能力。

---

## 13. P1 四项的机制细化（v3，2026-12-12 追加）

> 本节只做「官方机制 → 可落地语义」的抽取，供 P1 设计规格引用；不含本项目实现方案。落地规格见 [spec-fulfillment-orchestration-p1-2026-12-12.md](spec-fulfillment-orchestration-p1-2026-12-12.md)。

### 13.1 步骤级 Hold（task-granularity）

| 机制 | 官方口径 | 证据 |
|---|---|---|
| 位置声明 | `Hold Name` 指定挂在编排进程的哪一步：`SCHLD_ALL` / `RESRV_ALL` / `SHIP_ALL` / `INVOICE_ALL`；也可按具体任务（如 `HOLD CREATE INVOICE` 挂 Create Billing Lines） | [cite:9] |
| 挂载对象 | 订单头 / 订单行 / 履约行（拆行后可只挂其中一条 fulfillment line）；**头 hold 会对全部订单行生效** | [cite:9] |
| 在途任务三态 | 开启 `Hold Tasks In Progress` 后：① 进程尚未到达该步 → 继续跑到该步**之前**停住；② 该步正在执行 → 立即停，并向正在处理的履约系统**发 hold 请求**；③ 该步已越过 → hold 只记录、不影响流程（"as if the hold doesn't exist"） | [cite:9][cite:34] |
| 释放 | 按 hold name + release reason 释放；**头 hold 必须在头上释放**，只释放行会残留、流程不恢复；可同时存在多个 hold，需逐个释放 | [cite:9] |
| 与变更互斥 | 补偿中的任务不可被 hold；建议等 `Compensation Completed` 事件后再挂 hold | [cite:35] |
| 可观测 | `View Hold Details` 列出所有在 hold 的 fulfillment task：谁挂、为什么（hold code）、何时挂 | [cite:9] |

⇒ 关键语义：hold 是**声明在步骤上的「停点」**，运行时按「未到达 / 正在跑 / 已越过」三态分派，而不是简单把整单置为阻塞。

### 13.2 变更处理六步（Change Order）

官方序列 [cite:36]：`Receive → Constrained? → Transform → Delta? → Hold Current Task → Merge → Compensate → Send Update`。

| 步骤 | 语义要点 | 对本项目的含义 |
|---|---|---|
| Constrained? | 处理约束（谁可改 / 可改什么 / 何时可改）；**先判抬头**（closed 直接全拒，避免无谓处理），任一订单行不满足即整单拒绝 | 变更入口需要 `processing constraint` 等价物，且失败是「整单拒绝」而非逐行部分成功 |
| Delta? | 只有声明为 change attribute 的属性参与比对；比对以**每步运行态快照**为依据，产出「哪些步骤需补偿」 | 需要「步骤运行态 + 变更属性集」两个输入，才能算受影响步骤 |
| Hold Current Task | 存在 delta 时，向**当前正在执行的履约系统**发 stop 请求；对端拒绝（例如已发运）则终止变更，改走退货 | 变更不是本地事务，而是「先冻结在途步骤 → 再改」；拒绝必须有明确出口（退货） |
| Compensate | 每步声明 compensation pattern：`Cancel + Create`（Redo）/ `Update` / 整单取消时用 LIFO；正序补偿默认 FIFO；完成后回到变更前所处的同一步 | 这正是 `change.on_update_action` / `on_cancel_action` 的上位概念——**按步声明补偿动作**，不是整单一个动作 |
| 承载不了 | 原进程无法容纳变更 → 取消原进程、**启动新进程** | 换 workflow_key（如 stock→mto）时应「结束旧 run + 起新 run」，不能原地改 steps |

已知症状：补偿阶段调外部系统时订单可能停在 `Change Pending`，需在进程里去掉预留步骤规避 [cite:13]。

### 13.3 欠产容差（Undercompletion）

| 机制 | 官方口径 | 证据 |
|---|---|---|
| 容差类型 | `percent`（百分比）或 `quantity`（数量），字段 `UndercomplToleranceValue`；离散制造按数量、流程制造按批次数量 | [cite:37][cite:38] |
| 容差内完工 | 完工量 < 工单量但在容差内 + 勾选 undercomplete → 工单直接置 `completed`，抬头打 `UnderCompletedFlag=true`；**之后仍可继续报完工入库** | [cite:37][cite:38] |
| 容差外 | 不勾选/超出容差 → 工单**保持 released**，不允许完工关单 | [cite:37] |
| 末工序 | 末工序欠产只能 `Reverse to Ready`（不能直接按完工处理） | [cite:24] |

⇒ 关键语义：容差是**放行完工关单**的参数（不是放宽发运），且放行后必须留 `undercompleted` 标记与「可继续补完工」的通道。

### 13.4 Wait-for-Advice 步形状

`Wait for Shipment` / `Wait for Billing` 是编排进程里的**等待步**：向外部系统发出请求后停在等待态，回执（advice）到达才推进 [cite:14]；期间该步的耗时计入 `jeopardy` 判定 [cite:15]。
官方文档未给出统一的「等待超时阈值」条款 —— 超时策略需本项目自行定义（建议：超时进 `jeopardy=high` + 派生人工任务，而不是把 step 置 failed）。

---

## Sources

- [cite:1] [Oracle Fusion Cloud SCM — Using Supply Chain Orchestration (26B, PDF)](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauco/using-supply-chain-orchestration.pdf)
- [cite:2] [Using Supply Chain Orchestration 23B（供应订单 vs 订单编排）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/23b/fauco/using-supply-chain-orchestration.pdf)
- [cite:3] [How Supply Chain Orchestration Works（26C）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fauco/how-supply-orchestration-works.html)
- [cite:4] [Overview of Supply Chain Orchestration（26C：变更管理与异常）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fauco/overview-of-supply-orchestration.html)
- [cite:5] [Use Supply Chain Orchestration in Your Back-to-Back Flows（26C）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fauco/how-orchestration-processes-back-to-back-flows.html)
- [cite:6] [Use Composites to Plan Supply（26C）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fauco/scheduled-processes-that-plan-supply-for-orchestration.html)
- [cite:7] [Using Manufacturing — Back-to-Back（26C）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/23b/faumf/overview-of-manufacturing-in-supply-chain-management-business.html)
- [cite:8] [Using Order Management 24B（编排进程执行履约任务）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24b/fauom/using-order-management.pdf)
- [cite:9] [Use Holds to Temporarily Stop Processing（25D）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/fauom/use-holds-to-temporarily-stop-processing.html)
- [cite:10] [Fusion Applications Order Orchestration Implementation Guide 11g（Decomposition / 编排进程）](http://docs.oracle.com/cd/E28271_01/fusionapps.1111/e20386/F476421AN310E7.htm)
- [cite:11] [Fusion Order Fulfillment, Order Orchestration Guide 11g（编排订单与履约行、拆分）](https://www.oracle.com/technetwork/fusion-apps/orderorchestrationguide-e22707-01-1514572.pdf)
- [cite:12] [iBizSoft — Distributed Order Orchestration Basic Setups（Task Layer，P3）](https://www.ibizsoftinc.com/blog/distributed-order-orchestration-basic-setups/)
- [cite:13] [Implementing Order Management — Troubleshoot Downstream Fulfillment（Change Pending）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/23b/faiom/troubleshoot-problems-in-downstream-fulfillment.html)

### v2 细化新增（2026-12-12）

- [cite:14] [Overview of Orchestration Processes（26D；ShipOrderGenericProcess 六步 + 步骤的依赖/计划/变更管理/状态映射）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26d/faiom/orchestration-processes.html)
- [cite:15] [Monitor Order Fulfillment（26A；编排计划、fulfillment task 状态、jeopardy）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26a/fauom/monitor-order-fulfillment.html)
- [cite:16] [How the Reserve, Pick, and Confirm Shipments Process Works（23D）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/23d/faims/how-the-reserve-pick-and-confirm-shipments-process-works.html)
- [cite:17] [Using Inventory Management（25B PDF；Create Pick Wave / Confirm Pick Slips / Create Outbound Shipment Request）](https://docs.oracle.com/cd/G31366_01/trans/G26527-01/using-inventory-management.pdf)
- [cite:18] [Shipments（24A；ship confirm=confirmed、closed 终态不可重开）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24a/famlo/shipments.html)
- [cite:19] [Using Order Promising（26B；先消耗现有供应、ATP Time Fence）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fascp/using-order-promising.pdf)
- [cite:20] [Set Up Promising Rules and Sourcing Rules for Order Management（26A；make/buy/transfer、最优地点）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26a/faiom/set-up-promising-rules-and-sourcing-rules-for-order-management.html)
- [cite:21] [Using Order Promising（24A PDF；Allocation Rule 按客户/组织/区域/需求类分配供应）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24a/fascp/using-order-promising.pdf)
- [cite:22] [Using Quality Management（25D；Use quality inspection plan 参数、抽样检验）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/fauqm/using-quality-management.pdf)
- [cite:23] [Inline Inspection: Worked Example（26D；任一样本不合格→整批拒收）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26d/fauqm/inline-inspection-worked-example.html)
- [cite:24] [How You Report Operation Transactions（25C；undercompletion 容差与 Undercompleted 标记）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faumf/how-you-report-operation-transactions.html)
- [cite:25] [Perform Disposition of Rejected Quantities for a Work Order Operation（25B；Scrap / Reverse to Ready）](http://docs.oracle.com/en/cloud/saas/readiness/scm/25b/mfg25b/25B-mfg-wn-f36807.htm)
- [cite:26] [Return Material Authorization（24B；RMA 自动在 Receiving 建记录、Shipping 建发运）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24b/famlo/return-material-authorization.html)
- [cite:27] [Guidelines for Processing Return Orders（26D；退货单须由 BR/扩展/WS 指派编排进程，用 ItemCategoryCode）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26d/faiom/guidelines-for-processing-return-orders.html)
- [cite:28] [Overview of Importing Orders Into Order Management（26C；Order Import Template / REST API）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faiom/overview-of-importing-orders-into-order-management.html)
- [cite:29] [Guidelines for Using REST API, Web Services, and FBDI（25C；Import Sales Orders 计划进程）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faiom/guidelines-for-using-web-services-to-integrate-order-management.html)
- [cite:30] [Working with Debriefing（Field Service；配件→物料发放、退件→物料退回）](http://docs.oracle.com/en/cloud/saas/field-service/faaca/c-use-debrief-plug-in.html)
- [cite:31] [Service Logistics — Features（25C；现场备件库位、退件回中心仓、坏件维修返修）](http://docs.oracle.com/en/cloud/saas/service-logistics/25c/fasul/features.html)
- [cite:32] [Put Aways（24A；目的地为 Inventory 时自动更新库存）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24a/famli/put-aways.html)
- [cite:33] [Collect and Plan In-Transit Shipments Without Reference to Transfer Orders or Purchase Orders（24D）](http://docs.oracle.com/en/cloud/saas/readiness/scm/24d/order24d/24D-order-mgmt-wn-f34087.htm)

### v3 细化新增（2026-12-12）

- [cite:34] [Use Holds to Temporarily Stop Processing（26D；hold name 位置、在途任务三态、头/行/履约行粒度、Hold Details）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26d/fauom/use-holds-to-temporarily-stop-processing.html)
- [cite:35] [Guidelines for Setting Up Holds on Sales Orders（26C；补偿中的任务不可 hold，需等 Compensation Completed）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faiom/guidelines-for-setting-up-holds-on-sales-orders.html)
- [cite:36] [Overview of Managing Change That Occurs During Order Fulfillment（26C；六步序列、processing constraint、delta、hold current task、compensation pattern、Change Pending）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faiom/overview-of-managing-change-that-occurs-during-order-fulfillment.html)
- [cite:37] [How Supply Planning Considers Additional Work Order Status（25B；undercompletion tolerance 与 Undercompleted）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25b/fausp/how-supply-planning-considers-additional-work-order-status.html)
- [cite:38] [REST API for Oracle Fusion Cloud SCM — Get all work orders（`UnderCompletedFlag` / `UndercomplToleranceValue`）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fasrp/op-workorders-get.html)