# Oracle Fusion 与 Salesforce 的「零售」能力研究（订单寻源 · 门店履约 · 零售执行）

> 目的：回答三个问题——
> ① Oracle 的「零售」到底落在哪条产品线上（Fusion SCM 还是 Oracle Retail Suite），各自管什么；
> ② Salesforce 的 OMS / Omnichannel Inventory / 零售执行三块，在「订单 → 寻源 → 履约 → 变更」上与 Fusion 是同构还是分叉；
> ③ 它们的机制对本项目（履约编排 P0/P1 + 任务模型 + ATP 只读端点 P2）有哪些**可直接采纳**的补充、哪些**应明确不采纳**。
> 方法：只核对官方公开资料（`docs.oracle.com`、`developer.salesforce.com`、`help.salesforce.com`、厂商产品页），不引二手测评；每条结论标置信度，检索不到的显式记入 §9 缺口，**不用推断填补**。
> 结论先行：三条线收敛到**同一骨架**——「订单行 → 履约行（拆单）→ 寻源定位置 → 编排步骤 → 挂起/变更/异常」；差异只在**寻源规则的表达方式**与**执行粒度**。**没有一条推翻本项目 P0/P1/P2 的既有决策**，但有四条机制值得采纳（§7 第 1–3、5 条），另有四条应明确写入「不采纳」（§8）。

---

## 1. 结论总表

| # | 结论 | 对本项目的作用 | 置信度 |
|---|---|---|---|
| C1 | 三家都是**两段式**：订单行（order line）→ 履约行（fulfillment line / FulfillmentOrder），履约行才是执行与状态的最小单位 | 支撑 P1「步骤级」模型，不必引入第三层 | 高 |
| C2 | 拆单后**父状态不由最后一条决定**，而按 **split priority** 取「优先级最高的任务状态」 | 我们 `status_reducers` 缺这个概念，见 §7-2 | 高（Oracle 文档有明例） |
| C3 | 寻源规则的表达方式三家不同：Fusion = 全局 sourcing rules + assignment sets；Oracle Retail = broker 规则 + 加权；Salesforce = routing flow + `Location.Priority`（2026 新增 cost-based） | 我们**缺「候选位置集 + 排序键」声明**，这是最大机制 gap，见 §7-1 | 高 / 中 |
| C4 | 承诺分三模式：可用量搜索 / 交期推算 / 无限可用；零售常用第一种。Fusion 的 source promising 还能在供给不足时**排产或采购**以满足承诺 | 我们 ATP 只做第一种，后两种与「承诺时造供给」**明确不做**，见 §8 | 高（26B / Promising 文档） |
| C5 | 挂起粒度是**拆分后的单条履约行**，不是订单 | 支撑 P1「步骤级 hold」，无需订单级 hold | 高 |
| C6 | 变更处理是「约束校验 → 变换 → 已完成步骤**补偿（compensation）** → Change Pending → 事件」，**不是回滚** | 我们 P1 变更三分支缺 compensation 语义，见 §7-4 | 高 |
| C7 | Salesforce 把变更做成**原子 API**（Change Order Summary API，API 66.0 GA），且跨「未履约 / 履约中 / 已履约」三段会拆成多条 ChangeOrder | 支撑我们「三分支分别落账 + 幂等键」的设计，不需要合并成一个总变更单 | 高 / 中 |
| C8 | Omnichannel Inventory 用 **LocationGroup** 提供聚合可用量，并允许**组级预占、再落到具体位置** | 与我们 org/location + 只读 ATP 一致；「组级预占再分解」我们不建 | 高 / 中 |
| C9 | 门店是**可履约位置**：Oracle Retail 用 `fulfillment_type=PICKUP` + Store Connect；Salesforce 用三类 fulfillment type + delivery group | 我们缺「履约方式 ship / pickup / drop-ship」维度，见 §7-3 | 高 / 中 |
| C10 | **虚拟位置（virtual location）** 承载「不真实存在但可履约」的来源（如直发聚合） | 仅在集团级寻源时才需要，本册不建 | 中 |
| C11 | 零售执行（Consumer Goods Cloud：拜访 / 审计 / 陈列 / 拍照 / 派任务）与我们 `tasks` + 认领 + SLA + 收件箱**同构** | 不需要为「门店作业」新建对象族 | 高 |
| C12 | 三家都把**异常落成任务/事件**，没有独立「异常池」 | 支撑我们复用 `tasks`，反对新建异常池 | 中高 |

---

## 2. 先厘清：三个「零售」不是一回事

| 线 | 代表产品 | 管什么 | 不管什么 |
|---|---|---|---|
| Oracle Fusion Cloud SCM | Order Management / Inventory / Order Promising | 订单编排进程、承诺与寻源规则、拆单、挂起、变更补偿、发运 | 门店 POS、门店端作业界面 |
| Oracle Retail OMS Suite | Order Orchestration Cloud Service（**Routing Engine** / Supplier Direct Fulfillment / **Store Connect**） | 跨仓跨店的**分布式订单路由**、门店履约门户、供应商直发 | 财务、制造 |
| Salesforce | Order Management + Omnichannel Inventory + Commerce Cloud + Consumer Goods Cloud（Retail Execution） | 订单摘要/履约订单模型、路由 Flow、库存聚合与预占、门店拜访与陈列审计 | 生产制造、仓储作业执行 |

**读法**：把「Oracle Retail 的 broker 能力」记到「Fusion SCM」头上，是这类对标最常见的错误。Fusion 的强项是**编排进程 + 补偿**，Oracle Retail 的强项是**寻源排序规则**，Salesforce 的强项是**模型原子性 + 库存聚合**。三者互补，不是三个版本的同一种东西。

---

## 3. Oracle Fusion SCM：编排与承诺

### 3.1 承诺（Order Promising）

| 机制 | 说明 | 置信度 |
|---|---|---|
| Promising Mode 三选一 | **Supply Chain Availability Search**（按供应链可用量搜）/ **Lead Time Based**（按交期推算）/ **Infinite Availability Based**（恒可用）；配置模型默认建议第一种，back-to-back 流程强制第一种 | 高 |
| 替代料（Similar Item） | 承诺时可用「相似物料」替换；**若本位置供给足够则优先消耗本位置、不替代** | 高 |
| 寻源来源 | 由**全局 sourcing rules** 决定用哪个库存组织/仓来供货；先按更细的 assignment level 匹配，匹配不到退到全局 | 高 |
| Source promising 可造供给 | 26B 起，供给不足时可在 source promising 里**排产或采购**以满足承诺日期（非 back-to-back 物料） | 高 |

### 3.2 编排与拆单（对本项目最关键的一条）

- 拆单（split order line）后，Order Management 会为**同一条订单行生成多个 fulfillment task 实例**。
- **编排进程的状态 = 各拆分行任务状态中 split priority 最高的那个**。官方例子：一条拆成两个 Schedule 任务，一个 `Complete`（split priority=3）、一个 `Pending`（split priority=2），则编排进程状态取 **`Pending`**。

> 这条与我们 `status_reducers` 的「父状态只经投影框架写」是同一套思路，差别只在于**优先级表**：我们现在按业务语义归约，Fusion 按显式 split priority 数字归约。

### 3.3 挂起与变更

| 机制 | 语义 | 置信度 |
|---|---|---|
| Hold 到履约行 | 可只挂「拆分后的某一条履约行」，不必挂整单 | 高 |
| 变更六步 | 约束校验（某约束不允许 → 整单拒绝）→ 变换（transform）→ 已完成任务置「变更前状态」→ 进程置 **Change Pending** → 各调整任务跑完 → 置正常状态 | 高 |
| 补偿与事件 | 变更不是回滚：对有副作用的已完成步骤做**补偿**；补偿完成或补偿出错都发事件 | 高 |

### 3.4 对零售的落点

Fusion 靠**履约行属性**承载「门店自提 / 门店发货 / 供应商直发」，而不是靠单独的订单类型。这意味着「履约方式」是一个**行级属性**，不是流程分支——与我们「步骤序列声明在模板里」的做法可以拼在一起。

---

## 4. Oracle Retail OMS Suite：真正为零售设计的寻源

### 4.1 Routing Engine（分布式订单 broker）

| 机制 | 说明 | 置信度 |
|---|---|---|
| 标准 brokering 准则 | **邻近度（proximity）→ 位置优先级 → 在手数量 → 最后派单时间 → 销售速度排名**；顺序由 Preferences 决定，可用 override 按「系统 / 订单类型 / 加急承运商」覆盖 | 高 |
| 加权 brokering | 勾选 `Use Weighted Brokering Rules` 后改用加权规则，而非标准准则 | 高 |
| zone fulfillment | 按国家 / 州 / 邮编前缀划 zone，指定**主位置** + **备选位置**（主位置缺货时用备选） | 高（glossary） |
| PICKUP 与 locate items | `locate items` 响应用于给客户**选提货门店**；`fulfillment_type=PICKUP` 时不受 group shipment 标志影响 | 中高 |
| 虚拟位置 | 不代表真实地点，用于承载聚合性来源 | 中 |

### 4.2 三个模块的分工

| 模块 | 职责 |
|---|---|
| Routing Engine | 判企业级可用量、选最优位置（自动或给候选清单）、跨企业建单、通知位置 |
| Supplier Direct Fulfillment | 供应商 Web 门户：共享 PO 与发运信息，简化直发 |
| Store Connect | 门店端 Web 门户：店员处理与履约全渠道订单 |

> **读法**：零售寻源的第一排序键是「**距离**」，不是「成本」；成本化是 2026 年才出现的新趋势（见 §5.2）。

---

## 5. Salesforce：OMS + Omnichannel Inventory + 零售执行

### 5.1 订单模型（三段）

```
OrderSummary（订单摘要：明细 / 交付组 delivery group / 订单级与行级调整 / 税）
   └── FulfillmentOrder（履约订单：按交付组与位置拆分）
          └── FulfillmentOrderLine（履约行）
```

- 每个订单 = 一个 order summary + 一组关联记录；履约按 **delivery group + 位置**拆成多条 FulfillmentOrder（置信度：高）。
- Fulfillment Type 有**三类固定大类**（可自定义具体类型，但每个大类至少挂一个类型）；类型决定该履约订单用哪种履约方式（置信度：高）。
- 外部供应商回 **ASN** 后，OMS 依 ASN 建 shipment 记录并把履约订单置 `Fulfilled`，或置 `Cancelled`（置信度：高）。

### 5.2 路由

| 机制 | 说明 | 置信度 |
|---|---|---|
| Routing Flow | 由 Flow 决定履约位置并创建 FulfillmentOrder；路由逻辑主要配置在 Flow 里 | 高 |
| Location.Priority | 同等条件下按位置 `Priority` 数值排序，**数值越小越优先**（需手工在 Object Manager 配 picklist 值） | 高 |
| Cost-Based Order Routing | Dreamforce '26 公布，**GA 2026-09**：评估所有可履约位置，选**满足承诺前提下 cost-to-serve 最小**的那个 | 高（官方产品页） |

### 5.3 Omnichannel Inventory（OCI）

| 机制 | 说明 | 置信度 |
|---|---|---|
| Location / LocationGroup | Location = 具体库存来源（仓、门店）；LocationGroup = 相关位置聚合（地理区域 / 同品牌 / 同店面），**组库存 = 组内各位置之和** | 高 |
| 组级预占 | OCI 可**在组级为订单建预占**，再按需把预占**分配到组内一个或多个位置** | 高 |
| 可用量 API | 按 **group** 或按 **多个 location** 查多 SKU 可用量；另有 deltas 变更流 | 高 |

> **组级预占再落位置**，是 OCI 与我们差别最大的一处：我们的预占端口是「直接落到具体 location」。这不构成缺陷（我们的粒度更保守、fail-closed 更清晰），但要在「集团级寻源」时才会真正遇到差异。

### 5.4 变更与售后

| 机制 | 说明 | 置信度 |
|---|---|---|
| Change Order Summary API | API 66.0 **GA**；**单次请求原子修改** order summary 及其关联实体（未履约明细、交付组、订单/行级调整、税、自定义字段） | 高 |
| 变更动作分列 | 下单与「取消 / 退货 / 调整明细 / 换货」各自独立 API；Change Order Summary 位于「下单」与这四者之间 | 高 |
| 分段拆 ChangeOrder | 一次 adjust 若横跨「未履约 / 履约中 / 已履约」三段，会分别生成 ChangeOrder（第三方资料，官方未直接确认） | 中低 |
| 退货 / 换货 | 有独立 Return Order / RMA 与 exchange API 族 | 高（目录可见） |

### 5.5 零售执行（Consumer Goods Cloud · Retail Execution）

- 能力：**门店拜访计划（territory-mapped routes）**、**门店审计与问卷**（动态问题、活动相关拍照、条件审计、促销合规）、**陈列合规（planogram：排面数、缺货、货架份额）**、Einstein Vision 视觉稽核、**门店任务下发**。
- **同构判断**：拜访 = 任务；审计 = 表单/检查项；planogram = 检查项标准；拍照 = 附件；问题升级 = 任务派发。这五件我们 `tasks` + 状态机 + SLA + 收件箱 + 参与/委托已经覆盖，**不需要新的对象族**（置信度：中高）。

---

## 6. 同一问题，三家的答案

| 问题 | Fusion SCM | Oracle Retail OMS | Salesforce |
|---|---|---|---|
| 执行最小单位 | 履约行（fulfillment line） | 订单行 / 履约行 | FulfillmentOrderLine |
| 拆单后的父状态 | 按 **split priority** 取最高 | 未检索到公开规则 | 未检索到公开规则（第三方称按段拆 ChangeOrder） |
| 寻源输入 | 全局 sourcing rules + assignment sets | broker 规则 + zone + 虚拟位置 | routing flow + `Location.Priority` |
| 寻源排序键 | 规则优先级（非距离） | 邻近 → 优先级 → 在手 → 最后派单 → 销售速度 | 优先级；2026 起可 cost-to-serve |
| 承诺模式 | 可用量搜索 / 交期推算 / 无限可用（+ 可造供给） | 库存可用性 + 提货门店选择 | 可用量（group / 多位置），deltas 流 |
| 挂起粒度 | 履约行 | 未检索到（Store Connect 侧按单） | 未检索到（按履约订单状态） |
| 变更语义 | 补偿（compensation）+ Change Pending | 未检索到 | 原子 API + 分段 ChangeOrder |
| 门店履约 | 行级履约方式 | Store Connect + PICKUP | 三类 fulfillment type + delivery group |
| 供应商直发 | 采购/直发供给 | Supplier Direct Fulfillment（门户） | 外部 provider + ASN |
| 作业任务化 | 供应异常请求 | 未检索到 | 门店拜访/审计任务 |

---

## 7. 与本项目的差距（按投入产出排序）

1. **候选位置集 + 排序键的声明结构（最高价值）**
   我们现在是「步骤序列声明在模板里」，但**没有「这条履约行可以从哪些位置履约、按什么键排序」的声明**。三家的做法都证明这不是流程分支，而是一张**规则表**：Fusion（sourcing rules + assignment sets）、Oracle Retail（broker 准则 + zone）、Salesforce（routing flow + Location.Priority）。落点建议：在履约模板旁加一张 `sourcing_policy` 声明（候选位置集 + 排序键列表），执行器只做「取值 → 排序 → 取首个可行」，**不内嵌规则代码**。
2. **split priority 归约（低成本、高一致性）**
   在 `status_reducers` 里为「拆单场景」显式引入优先级表，父状态取优先级最高者；这与现有投影框架完全兼容，不需要改写入路径。Fusion 的官方例子已经把语义写死，我们照抄数字语义即可。
3. **履约方式维度（低成本口径）**
   `ship / pickup / drop-ship` 作为履约行属性，而不是新增订单类型或新增步骤族。三家一致证明它是**行级属性**。
4. **补偿（compensation）语义（中成本）**
   我们 P1 的变更三分支目前是「取消 / 改量 / 改址」，缺「已完成步骤的补偿动作」。Fusion 的六步链路给出了最小形状：**约束校验 → 变换 → 标记变更前状态 → Change Pending → 补偿执行 → 事件**。建议在 P3 引入「每步可声明的 compensation action」，禁止回滚式实现。
5. **virtual location（仅在集团级寻源时需要）**
   若将来做「集团多法人 + 供应商直发聚合」的寻源，需要一个「非真实地点」的占位。当前不建，记入不支持清单。
6. **组级预占再落位置（不建）**
   我们预占直接落 location，比 OCI 更保守；引入两级预占会破坏 P2「只读不占用」的边界，不采纳。
7. **cost-to-serve 寻源（不做）**
   需要成本模型（运费、包装、门店人力），超出当前边界；且与「单一事实源、零计算」相冲突。

---

## 8. 明确不采纳（连同理由）

| 不采纳项 | 理由 |
|---|---|
| 承诺时**排产 / 采购**（Fusion source promising） | 承诺 = 只读判定；在承诺环节造供给会把「查询」变成「写事务」，与 P2 D35 直接冲突 |
| **无限可用** 承诺模式 | 零售场景会造成超卖；我们 fail-closed |
| 订单级 hold | 三家都下沉到履约行/步骤，订单级会制造第二套阻断事实 |
| 变更「回滚」实现 | 与事件账冲突（回滚会产生无法解释的历史）；只做补偿 + 新事件 |
| 独立「异常池」 | 我们 `tasks` 已承担人工闭环，新建池会重复 |
| 用 BPMN / 流程引擎承载寻源规则 | 会产生第二套执行事实，与 P0「元数据驱动」冲突；规则表 + 排序函数足够 |

---

## 9. 缺口（未检索到公开资料 / 待验证）

1. **Fusion 自身是否有门店 POS 履约**：目前检索到的门店能力全在 Oracle Retail 线（Xstore / Store Connect），Fusion SCM 侧未见门店端；**不可推断 Fusion 具备门店履约**。
2. **Salesforce OMS 的拆单父状态归约规则**：官方文档未见 split priority 式说明；第三方称按「未履约 / 履约中 / 已履约」分段建 ChangeOrder，**置信度中低**。
3. **OCI「组级预占再落位置」的失败回退语义**：组内位置预占失败时是否回退到组级、是否重选位置，未检索到。
4. **Cost-Based Order Routing 的成本要素清单**：仅知「最小化 cost-to-serve」，具体包含哪些成本项（运费/包装/人力/退货概率）未见公开明细。
5. **Consumer Goods Cloud 的「任务超时回收」**：只见任务下发与升级，未见与「认领超时回收」对应的机制；若后续要对标 P2-A，需另找资料。
6. **Oracle Retail 的挂起粒度**：Parsing 到的文档集中在寻源与门店门户，未见「行级 hold」的公开说明。

---

## 10. 结论

1. 「零售」在本项目语境里真正需要吸收的只有三件：**候选位置 + 排序键的声明**、**拆单父状态的优先级归约**、**履约方式作为行级属性**。三者都是**口径/声明层**的补充，不新增执行引擎、不新增服务文件。
2. Fusion 教会我们的是**补偿而非回滚**；Oracle Retail 教会我们的是**寻源是规则表且第一键是邻近**；Salesforce 教会我们的是**变更原子化 + 库存聚合口径**。
3. 三条线都没有推翻 P0（元数据驱动）、P1（步骤级 hold / 三分支）、P2（只读 ATP、原样透传）的任何决策；相反，C5 与 C8 分别给 P1 的 hold 粒度与 P2 的只读边界提供了外部佐证。

---

## Sources

- [Oracle Fusion Cloud SCM — Create Promising Rules for Configuration Models (26A)](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26a/faiom/create-promising-rules-for-configured-items.html)
- [Oracle Fusion Cloud SCM — Implementing Order Management (26C TOC)](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faiom/toc.htm)
- [Oracle Fusion Cloud SCM — Using Order Promising 26A (PDF)](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26a/fascp/using-order-promising.pdf)
- [Oracle Fusion Cloud SCM — See How Promising Estimates Availability (26C)](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fascp/determine-how-order-promising-gets-and-estimates-availability.html)
- [Oracle 26B Readiness — Schedule Order Lines for Make or Buy Supply in Source Promising](https://docs.oracle.com/en/cloud/saas/readiness/scm/26b/order26b/26B-order-mgmt-wn-f42966.htm)
- [Oracle Fusion Cloud SCM — What's a Split Order Line (26C)](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fauom/fulfillment-line-splits.html)
- [Oracle Fusion Cloud SCM — How Order Management Processes Change Orders (26C)](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fauom/how-order-management-processes-change-orders.html)
- [Oracle Fusion Cloud SCM — Overview of Managing Change That Occurs During Order Fulfillment (26C)](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faiom/overview-of-managing-change-that-occurs-during-order-fulfillment.html)
- [Oracle Fusion Cloud SCM — Use Holds to Temporarily Stop Processing (26C)](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fauom/use-holds-to-temporarily-stop-processing.html)
- [Oracle 25B Readiness — Redwood: Split Lines When You View or Search Orders](http://docs.oracle.com/en/cloud/saas/readiness/scm/25b/order25b/25B-order-mgmt-wn-f36841.htm)
- [Oracle Retail Order Orchestration Cloud Service Online Help 25.2.301.0 (PDF)](https://docs.oracle.com/en/industries/retail/retail-oms-suite-cloud/25.2.301.0/roboh/G26376_03.pdf)
- [Oracle Retail Order Orchestration Cloud Service Online Help 24.1.101.0 (PDF)](https://docs.oracle.com/en/industries/retail/retail-oms-suite-cloud/24.1.101.0/roboh/F84894_04.pdf)
- [Oracle Retail Order Broker Cloud — Locations Menu](http://docs.oracle.com/en/industries/retail/retail-order-broker-cloud/23.1.101.0/roboh/Locations_menu.htm)
- [Oracle Retail Order Broker Cloud — Locate overview (Location Selection)](http://docs.oracle.com/cd/F44483_01/orob/pdf/191/locate_help/CWLocate_online_help/Locate_overview/Locate_overview.htm)
- [Oracle Retail Order Broker Cloud — Glossary (zone fulfillment)](http://docs.oracle.com/en/industries/retail/retail-order-broker-cloud/22.2.301.0/roboh/glossary.htm)
- [Oracle Retail Xstore Point of Service（官方产品页）](https://engage.oracle.com/xstore-point-service)
- [Oracle Retail Stores and Omnichannel（官方产品页）](https://www.oracle.com/retail/omnichannel/)
- [Salesforce Order Management Developer Guide (PDF, v262)](https://resources.docs.salesforce.com/262/latest/en-us/sfdc/pdf/order_management_developer_guide_html.pdf)
- [Salesforce Order Management Implementation Guide (PDF, v226)](https://resources.docs.salesforce.com/226/latest/en-us/sfdc/pdf/salesforce_order_management_implementation_guide.pdf)
- [Salesforce — Change Order Summary API（Developer Guide）](https://developer.salesforce.com/docs/commerce/salesforce-order-management/guide/order-management-change-order-summary-api.html)
- [Salesforce — LocationGroup Object Reference](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_locationgroup.htm)
- [Salesforce — Inventory Availability (OCI) B2C Commerce API](https://developer.salesforce.com/docs/commerce/commerce-api/references/inventory-availability)
- [Salesforce — Omnichannel Inventory Implementation Guide (PDF, v252)](https://resources.docs.salesforce.com/252/latest/en-us/sfdc/pdf/salesforce_omnichannel_inventory_implementation_guide.pdf)
- [Salesforce Help — 使用 Omnichannel Inventory 进行库存管理](https://help.salesforce.com/s/articleView?id=cc.b2c_inventory_management_omnichannel_inventory.htm&language=zh_CN&type=5)
- [Salesforce — Order Management Routing Package（Location Priority）](https://resources.docs.salesforce.com/rel1/doc/en-us/static/pdf/DOMRoutingPackage.pdf)
- [Salesforce — Commerce Cloud Innovations, Dreamforce '26 (Cost-Based Order Routing)](https://www.salesforce.com/commerce/innovations/)
- [Salesforce — Best Retail Execution Software for Consumer Goods（官方产品页）](https://www.salesforce.com/consumer-goods/retail-execution-software/)
- [Salesforce — Introducing Consumer Goods Cloud（官方博客）](https://www.salesforce.com/blog/introducing-consumer-goods-cloud/)
- [Salesforce — Retail API 参考（PDF, v260）](https://resources.docs.salesforce.com/260/latest/en-us/sfdc/pdf/retail_api.pdf)