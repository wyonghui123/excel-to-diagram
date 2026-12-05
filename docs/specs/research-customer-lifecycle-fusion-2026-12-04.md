# Oracle Fusion Cloud 客户生命周期管理研究报告

> 研究对象：Oracle Fusion Cloud 中与"客户生命周期"相关的 Customer Data Management（CDM）、Trading Community Architecture（TCA）客户模型、Receivables 客户账户与信用管理、CX Sales 账户与线索转换、Subscription Management、Fusion Service / Install Base，以及 Unity Data Platform 与 26C 客户信号能力。
> 资料基准：Oracle 官方文档 25A–26D 版、Oracle CX 官方博客（2026-08）、Oracle 官网产品页与 2026 Gartner CDP 报道；少量 11g 文档仅作跨版本参考并在文中标注。
> 说明：本文只陈述可溯源的公开事实，并在第 10 节显式标注资料缺口；未公开的内部表结构与未验证的字段值含义不做推测。

---

## 1. 结论先行

Oracle Fusion 里没有名为 "Customer Lifecycle Management" 的单一模块或单一状态机。公开检索未发现对应产品模块名；它实际是**跨 CX、ERP、订阅、数据治理与 CDP 的一组连续能力**，围绕"客户身份 → 客户关系 → 交易准入 → 持续经营 → 续约扩展 → 休眠退出"展开：

1. **身份与关系分层**：`Party` 是全局身份锚；`Customer Account` 承载我方与该 party 的商务关系；`Sales Account` 是销售侧的 sell-to 视图；`Site` 承载地址与用途。一个 party 可以有多个客户账户，账户之间通过关系与层级共享开票、收货与付款[cite:1][cite:2][cite:8]。
2. **获取段与经营段分离**：CX Sales 管线索（Lead）→ 商机（Opportunity）→ 转换账户（Prospect/Account）；ERP 管财务客户账户、信用、开票与收款。两段通过显式转换接口衔接，而不是同一个对象上的状态流转[cite:6][cite:7]。
3. **数据质量是准入前置**：CDM 在实时录入、批量、导入三个时机查重；重复记录通过合并（Merge）或链接（Link）处置，合并遵循幸存规则（Survivorship Rules）与禁止合并规则（Agreement Rules），支持自动合并（Automerge）与数据管家审批[cite:3][cite:4][cite:26]。
4. **交易准入是硬门禁**：客户档案维护信用额度、容忍度与"纳入信用检查"标志；可用信用 = 信用额度 − 未结余额 − 未结授权。额度不足会触发信用检查或暂挂[cite:16][cite:17][cite:18]。
5. **账户与站点是两层启停**：客户账户、客户站点都有状态，公开业务对象的枚举值为 A/D/I（由 `CODE_STATUS` 查找类型定义）；站点还可以用结束日期使其失效，失效站点不再出现在新交易的 LOV 中[cite:22][cite:23][cite:24]。
6. **订阅是独立生命周期**：订阅状态预定义为 Draft → Pending Approval → Active → Under Amendment → Expired → Closed，Draft 可取消为 Canceled；续约支持自动、手动、不续约三种规则[cite:9][cite:10]。
7. **客户资产有独立存续期**：服务侧安装基座资产状态为 Active / Expired，通过 Customer Asset End Date 结束，而非物理删除[cite:11][cite:12]。
8. **26C 的方向是"生命周期信号 → 受治理动作"**：Account Workspace、续约与交叉销售工作台、Customer Insights Advisor 把用量、采用率、服务升级、账单摩擦、赞助人变更等信号转成续约/扩展/风险处置建议[cite:13]。

对自建平台的启示是：**客户主档、客户状态、信用、合并、订阅、客户资产必须拆成不同对象与状态机**，不能用 `customer_account.status` 一个字段承载全部生命周期语义；且"停用/信用不足"必须是下单与开票前的守卫，而不是列表页筛选条件。

---

## 2. 术语与产品边界

公开资料中，"客户生命周期管理"不是一个具体产品名。按能力块拆解如下：

| 能力块 | 主要载体 | 说明 |
|---|---|---|
| 客户主数据与治理 | Customer Data Management（Organizations / Persons / Groups 工作区） | 客户信息管理、查重、合并/链接、地址验证、数据丰富、层级、审计[cite:3] |
| 交易客户账户 | Receivables（客户账户 / 档案 / 站点 / 关系） | 账户、站点、联系人、账户关系、信用档案与信用检查[cite:1][cite:17] |
| 销售客户视图 | CX Sales（Sales Account / Lead / Opportunity） | 线索资格与转换、销售账户、商机；Prospect 可转换为 Account[cite:6][cite:7][cite:8] |
| 收入与续约 | Subscription Management | 订阅生命周期、修订、续约、终止[cite:9][cite:10] |
| 服务与资产 | Fusion Service / Install Base | 客户资产状态与存续期[cite:11][cite:12] |
| 统一客户画像 | Unity Data Platform（CDP） | 身份解析、去重、画像治理、跨 ERP/CX 的 living profile[cite:14][cite:15] |
| AI / Agentic | 26C 的 Account Workspace、Customer Insights Advisor 等 | 生命周期信号识别续约风险与扩展机会，并给出可解释建议[cite:13] |

需要注意授权边界：CDM 的查重依赖 Enterprise Data Quality（EDQ）服务，需要单独许可；数据丰富（如 D&B）也是独立服务[cite:4][cite:3]。落地前应以当前合同为准。

---

## 3. 客户对象模型（TCA）

### 3.1 五层核心对象

Oracle 官方对客户与 party 结构的定义如下[cite:1]：

| 对象 | 定义 | 关键点 |
|---|---|---|
| Party | 能与其他 party 建立业务关系的实体，可以是组织或个人 | 独立于任何具体业务关系存在；全局身份锚 |
| Customer | 与我方存在销售关系的 party | 销售关系可来自购买产品或谈判条款 |
| Customer Account | 一个 party 与我方之间业务关系的属性集合 | 承载条款与条件；同一 party 可有多个账户（商用、转售、不同业务线、不同采购品类） |
| Site | 用地址描述的一个地点 | Party Site 是 party 实际所在地；Customer/Account Site 是账户上下文中的地址；一个账户可有多个站点 |
| Relationship / Contact | Party 在另一 party 上下文中的角色；代表 party 或账户进行沟通的人 | 关系示例：关联公司、子公司、合作伙伴、员工、联系人；账户关系用于共享开票、收货与付款信息 |

每个 party 只有一个识别地址（identifying address），但可以有多个 party site；账户级与站点级可以各自维护档案与联系人[cite:1]。

### 3.2 Party 与账户是一对多，不是一对一

同一 party 可以有多个客户账户，用于区分：商用采购与转售、不同产品线、不同业务单元、不同采购品类。Party 级可共享档案、信用、地址与联系人；账户级也可以维护独立档案与联系人[cite:1]。这意味着"客户"在 Fusion 中不是一行记录，而是"一个身份 + 多个关系账户"的组合。

### 3.3 Sales Account 与 Customer Account 是两个视图

较早版本的 Sales 实现指南对 Sales Account 的定义是：**客户内部的一个特定 sell-to 实体**，线索与商机挂在 Sales Account 上；一个客户可以有多个 Sales Account；为避免区域分配混乱，每个 Sales Account 只有一个 sell-to 地址，通常由销售团队管理[cite:8]。

CX Sales 的 REST API 用例中同时存在：

- `Convert a Prospect to an Account`（潜在客户转销售账户）；
- `Convert a buying customer into sales account`（把财务客户转为销售账户）；
- `Get information about financial customers`[cite:7]。

这说明 Fusion 的销售账户与财务客户账户是**两个域的对象视图**，跨域通过显式转换/关联完成，而不是天然同一张表。

### 3.4 层级与付款关系

Oracle 预定义三类层级：Customer hierarchy、Trading Community party hierarchy、D&B hierarchy。层级上可配置付款关系[cite:2]：

- **Pay Any**：层级内任一方可为其他方的账户付款；
- **Pay Below**：父方可为自己及所有下级（子、孙……）的交易付款。

此外，账户关系（Account Relationship）用于在两个账户之间共享开票、收货与付款活动[cite:21]（跨版本参考）。因此集团客户的"谁给谁付款"应建模为关系/层级，而不是账户表上的一个 parent_id 字段。

### 3.5 CDM 的客户信息管理面

CDM 的工作区以 Organizations、Persons、Groups 组织客户信息，可维护：档案（profile）、用途分配（usage assignments）、关系、分类、来源系统引用、层级成员、关联记录、账户与联系人[cite:3]。配套能力包括档案历史、活动与备注、敏感信息保护、审计报告、导入/导出与 Round-Trip（CX Sales 与 Fusion Service 实例间搬运账户数据）[cite:3]。较早版本的 Customer Hub 还提供统一的档案选项，集中控制数据治理、查重、清洗与合并请求处理[cite:20]（跨版本参考）。

---

## 4. 生命周期主线

以下是基于公开能力重组的分析框架，不是 Oracle 官方阶段模型。

| 阶段 | 触发 | 关键动作 | 结果状态 |
|---|---|---|---|
| 1. 线索获取 | 市场活动、外部名单、销售自建 | 创建 Lead、接受、资格判定、打分 | Lead 新建 → 已接受 → 已资格 |
| 2. 线索退出/转化 | 确认无机会或确认有潜力 | Retire，或 Convert 为 Opportunity | `Retired` / `Converted`[cite:6] |
| 3. 潜在客户转账户 | 商机推进需要账户主体 | Prospect → Account（CX Sales） | 生成 Sales Account[cite:7] |
| 4. 财务客户建档 | 需要开票/收款/发货 | 建 Party + Customer Account + Site；或从财务客户转销售账户 | 账户与站点可交易[cite:1][cite:7] |
| 5. 数据治理 | 录入、导入、批处理 | 实时/批量查重 → 合并或链接 → 管家审核 → 层级归属 | 主记录（Golden Master）[cite:3][cite:4] |
| 6. 交易准入 | 下单、开票 | 信用档案与信用检查；账户/站点状态校验 | 通过 / 暂挂 / 拒绝[cite:16][cite:17] |
| 7. 持续经营 | 订单、发票、收款、服务 | 开票、收款、催收、服务请求、客户资产登记 | 账户存续、资产 Active[cite:11] |
| 8. 续约与扩展 | 订阅到期、用量变化、服务事件 | 续约、修订、交叉销售/增购 | 订阅续约/扩展/到期[cite:9][cite:10][cite:13] |
| 9. 休眠与退出 | 业务终止、长期无交易、重复合并 | 站点/账户结束日期、状态置为停用、合并去重、归档 | Inactive / 合并后失效[cite:22][cite:23][cite:24] |

"获取段"（阶段 1–3）属于 CRM 范畴；"经营段"（阶段 4–9）才是 ERP 交易平台的主战场。两者共享 party 身份，但状态机不应耦合。

---

## 5. 数据质量：查重、合并与治理

### 5.1 查重的三个时机

CDM 的重复识别覆盖[cite:3][cite:4]：

1. **实时录入**：销售创建客户/联系人时即时提示潜在重复，阻止重复入库；
2. **批量模式**：对库中已有记录或批次文件内部查重；
3. **导入过程**：在导入客户数据时对库中记录与批次内部查重，并可配置匹配规则与重复处置动作。

查重使用 Enterprise Data Quality（EDQ）服务；匹配与清洗在实时与批量执行时由数据质量配置决定[cite:3][cite:4]。具体的匹配配置、导入去重选项与处置动作配置见实施指南[cite:5]。

### 5.2 合并与链接是两种处置

重复识别之后，重复解决有两种方式[cite:4]：

- **Link（链接）**：关联重复记录，但每条记录仍保留自己的唯一标识，在数据注册表中按独立记录处理；
- **Merge（合并）**：把重复记录合并成一条新的主记录，需要决定幸存记录与被删除记录。

合并比链接复杂，需要配置三类规则[cite:4]：

1. **Set Master Record Rules**：从一组重复记录中确定哪条作为主记录；
2. **Set Attribute Value Rules**：确定主记录各属性取值来自哪条记录；
3. 以上两类合称**幸存规则（Survivorship Rules）**；
4. **Agreement Rules**：判断本次合并是否违反禁止合并的条件。

规则可用 Groovy 脚本（Application Composer）或 Oracle Business Rules 配置，并支持从 Business Rules 渐进迁移到 Groovy[cite:4]。

### 5.3 自动合并与请求状态

CDM 提供 Automerge（自动合并，可通过 SOAP Web Service 触发）、重复解决请求的验证/批准/拒绝、拒绝合并请求的管理、已确认重复记录的整合，以及重复解决数据的清除[cite:3]。对账户还可以使用 **Customer Profile Quality Scoring**：给记录打分，取最高分记录作为唯一账户记录，作为合并之外的一种去重方法[cite:4]。

### 5.4 地址验证与数据丰富

CDM 配套 Oracle Address, Email, and Phone Verification，对地址、邮箱、电话做验证与标准化；数据丰富可批量或手工执行，并用 D&B 等第三方数据补充企业与联系人信息[cite:3]。这些能力决定"客户档案是否可信"，应放在客户准入流程中，而不是事后清洗。

### 5.5 层级、审计与敏感信息

- 层级管理有独立工作区，维护客户组/层级成员关系[cite:3]；
- 档案历史可追踪字段变更；审计报告可查看审计轨迹[cite:3]；
- 受保护信息（Protected Information）用于敏感字段的访问控制[cite:3]；
- 客户数据管家角色包括 Customer Data Steward 与 Data Steward Manager[cite:26]。

---

## 6. 状态机与交易门禁

### 6.1 各层状态与机制

| 对象 | 状态/机制 | 交易影响 |
|---|---|---|
| Lead | 新建 → 已接受 → 已资格 → `Converted` / `Retired` | 线索本身不能下单；转化后进入商机[cite:6] |
| Sales Account | 创建、转换、删除；每个账户一个 sell-to 地址 | 线索/商机挂载点[cite:7][cite:8] |
| Party | 全局身份锚，无交易状态 | 不直接参与交易[cite:1] |
| Customer Account | 状态枚举 A/D/I（`CODE_STATUS` 查找类型）；客户档案状态可用户自定义，档案可设生效起止日期 | 决定账户是否可继续交易[cite:19][cite:22] |
| Customer Account Site | 状态枚举 A/D/I；可设结束日期 | 失效站点不出现在新交易 LOV[cite:23][cite:24] |
| Customer Profile | 信用额度、容忍度、纳入信用检查、信用币种、订单金额上限 | 超限触发信用检查/暂挂[cite:16][cite:17] |
| Subscription | Draft → Pending Approval → Active → Under Amendment → Expired → Closed；Draft 可 Canceled | 驱动账单、收入确认与续约[cite:9][cite:10] |
| Customer Asset | Active / Expired；Customer Asset End Date | 服务、维保与续约的基础[cite:11][cite:12] |

### 6.2 信用门禁的计算口径

Receivables 的可用信用公式为[cite:16]：

```text
可用信用 = 信用额度 − 未结余额 − 未结授权总额
```

信用检查的前提是：客户记录存在、计费账户处于活动状态、已建立信用线、账户勾选"Include in Credit Check"；账户上还需维护信用额度、信用币种、订单金额上限[cite:16]。客户档案侧还维护容忍度（可超额度百分比）与汇率类型[cite:17]。

信用管理的完整载体是 **Credit Case Folder（信用案例文件夹）**，包含数据点、建议、审批等环节[cite:18]（该细节来自官方 PDF 目录，正文未逐项核验）。

### 6.3 停用是"两层 + 日期"的组合

客户账户与站点都有状态，站点还可以用结束日期失效。Fusion 把"业务终止日期"与"状态开关"分开表达：站点可由结束日期直接失效，账户则有独立状态与档案生效期。自建平台若只做一个 status，会丢失"何时终止、何时生效"的时间语义。

---

## 7. 客户信号与 Agentic（26C）

Oracle 2026-08 的 CX 26C 发布说明把客户生命周期管理推向"信号驱动"[cite:13]：

- **信号来源**：客户、产品、互动、服务、用量、商务六类信号；
- **Marketing Command Center**：汇总客户与账户机会，Agent 分析信号与空白市场，优先排序续约与交叉销售项目，并展示建议背后的证据；
- **Renewal / Cross-Sell Program Workspaces**：续约团队从用量下降、采用率低、未结升级、账单摩擦、赞助人变更中识别风险；交叉销售团队结合权益、消费、产品覆盖与相似客户模式寻找扩展机会；
- **Buying Group Definition Agent**：持续识别与产品或采购动作相关的干系人；
- **Customer Insights Advisor**：在账户上下文中给出"产品风险"与"下一个产品"建议；
- **Sales Command Center 的 Account Workspace**：按续约、扩展、风险信号优先排序战略客户，生成账户策略并解释建议依据，让销售判断应续约、扩展还是缓释风险；
- **定位变化**：账户管理从周期性复盘转为信号驱动行动，销售聚焦"有实质变化"的账户。

统一画像的底座是 Unity Data Platform：跨设备、渠道、域做身份解析，使用确定性/概率匹配、去重、提升规则与画像治理，把客户、联系人、账户、家庭、购买组、产品、资产等实体连成"living profile"；它不只统一营销数据，还拼接 ERP、财务、供应链数据[cite:14][cite:15][cite:25]。

---

## 8. 实施与集成面

| 维度 | 公开可见能力 | 来源 |
|---|---|---|
| 数据导入/导出 | Import Management、Export Management、Round-Trip（CX Sales ↔ Fusion Service） | [cite:3] |
| 实时接口 | Accounts、Find duplicates、Convert Prospect to Account、Convert buying customer into sales account、Get financial customers | [cite:7] |
| 资产接口 | 客户资产创建/更新，状态 ZCA_ASSET_STATUS（Active、Expired），Customer Asset End Date | [cite:11][cite:12] |
| 数据质量 | 匹配配置、清洗、地址/邮箱/电话验证、D&B 丰富 | [cite:3][cite:4] |
| 安全与审计 | 受保护信息、档案历史、审计报告 | [cite:3] |
| 角色 | Customer Data Steward、Data Steward Manager | [cite:26] |
| 配置 | 匹配规则、幸存规则、禁止合并规则、信用档案、审批流 | [cite:4][cite:17][cite:18] |
| 多业务单元 | 客户账户站点业务对象跨所有业务单元提供明细 | [cite:23] |

一个容易被忽略的集成点是：**财务客户与销售账户之间没有隐式同步**，需要显式转换或关联；同样，客户合并后要确认下游（订单、发票、订阅、资产）是否仍指向幸存记录。

---

## 9. 对自建平台的设计启示（分析）

以下为基于上述事实的分析，不是 Oracle 官方结论。结合本项目现有对象（`party`、`party_relation`、`customer_account`、`customer_sales_org`）给出。

### 9.1 已对齐的部分

| 本项目现状 | 对应 Oracle 概念 | 评价 |
|---|---|---|
| `party` 全局身份锚 | Party | 方向一致，避免把客户信息锁在单一业务关系里 |
| `party_relation(role='customer', le_org_id...)` | Party 角色 / 客户关系 | 用关系层承载"是否为客户"，可支持同一 party 多角色 |
| `customer_account` 挂在 relation 之上 1:1 | Customer Account | 与 TCA 的"关系账户"同构 |
| `customer_sales_org` 逐字段覆盖账户默认值 | 账户 × 组织段的商务条件差异 | 与 Oracle 多账户/多组织思路一致 |

项目当前把"停用"放在 `party_relation.status`（两态瞬时开关），`customer_account` 不重复建 status——这与 Oracle"身份/关系/账户分层"的原则一致，不需要为了"生命周期"把 status 搬回账户表。

### 9.2 生命周期能力缺口与建议

| 能力 | Oracle 做法 | 我方现状 | 建议 |
|---|---|---|---|
| 交易准入守卫 | 账户/站点状态 + 信用检查；失效站点不进入 LOV | 关系层两态开关，订单侧未见统一门禁 | 在订单/发票创建前强制校验客户关系与账户有效；不要只做前端过滤 |
| 账户/站点生效期 | 客户档案可设生效起止日期，站点可 end-date | 无生效期机制 | 若确有"终止日期"诉求，先建独立 `customer_status_history`，不要给 `customer_account` 加孤立的 status 字段 |
| 信用管理 | 信用档案 + 信用案例 + 可用信用公式 | 无 | 独立 `customer_credit_profile`（额度、币种、容忍度、纳入检查）+ `credit_case`；额度占用从订单/发票实时计算 |
| 数据质量 | 实时查重、合并/链接、幸存规则、自动合并、管家 | 无 | P0 先做实时查重（名称/税号/统一社会信用代码）+ 合并申请单；合并保留字段级来源与审批，禁止物理删除 |
| 客户层级与付款关系 | 三类层级 + Pay Any / Pay Below + 账户关系 | 无 | 集团付款关系单独建模为关系/层级对象，不写死 parent_id |
| 订阅与续约 | 独立状态机 + 自动/手动/不续约 | 无 | 订阅对象独立；续约生成新订阅/新订单，不回写旧单；到期作业扫描 |
| 客户资产 | Active/Expired + 结束日期 | 无 | 与订单交付联动建 `customer_asset`，用结束日期退出，不做物理删除 |
| 客户 360 | Unity 身份解析 + living profile | 无 | 先做跨域只读聚合视图（订单、发票、回款、服务），不急于建 CDP |
| 信号与 AI | 26C 续约风险/扩展信号 | 无 | 先在报表层做规则型信号（逾期、用量下降、长期无交易），再考虑模型 |

### 9.3 不建议的做法

1. **不要把"潜在/活跃/休眠/黑名单/信用冻结"塞进一个 status 字段**：这些语义分别属于关系、账户、信用、催收等不同对象，混合后无法审计，也无法设置不同的门禁。
2. **不要用物理删除处理客户退出**：Oracle 用状态、结束日期、合并、归档处理；删除会破坏发票、订阅、资产的历史引用。
3. **不要让"合并"变成 UPDATE 主键**：Oracle 的合并是"识别重复 → 生成合并请求 → 幸存规则选主 → 审批 → 处理"，需要保留被合并记录的映射关系。
4. **不要把销售账户当财务客户账户使用**：两者的地址用途（sell-to vs bill-to/ship-to）、管理团队与状态机不同；若未来做 CRM，应显式转换/关联。

### 9.4 分阶段落地建议

| 阶段 | 范围 | 依赖 |
|---|---|---|
| P0 | 客户关系/账户有效性门禁 + 实时查重 + 合并申请单 | 现有 party/relation/customer_account、订单门禁 |
| P1 | 信用档案 + 可用信用计算 + 信用检查/暂挂 + 催收视图 | P0、发票与回款数据 |
| P2 | 订阅/续约 + 客户资产 + 到期作业 | P0、订单交付、账单 |
| P3 | 客户层级/付款关系 + 客户 360 聚合视图 + 规则型客户信号 | P1–P2、跨域数据 |

---

## 10. 资料缺口与不确定性

1. **"Customer Lifecycle Management" 不是 Oracle 公开的 Fusion 模块名**：本文按能力组合口径重组，阶段模型为分析框架，非官方阶段定义。
2. **客户账户状态的完整值域未公开确认**：业务对象列出 `CODE_STATUS` 枚举 A/D/I，但 A/D/I 的业务含义与是否允许扩展未在公开页面逐一说明；档案状态则标注为用户自定义[cite:19][cite:22][cite:23]。
3. **信用案例细节未逐项核验**：Credit Case Folder 的数据点、建议、审批流程来自官方 PDF 目录[cite:18]，正文未逐页核对；字段级配置需以实际环境为准。
4. **CDM 的合并规则实现细节有限**：幸存规则/禁止合并规则的 Groovy 与 Business Rules 写法、Automerge 的完整触发条件未在公开页面展开[cite:3][cite:4]。
5. **26C AI 能力边界未披露**：可用区域、授权方式、Agent 的具体输入输出未公开[cite:13]。
6. **授权与第三方依赖**：EDQ 查重需独立许可，D&B 丰富、地址验证为第三方/附加服务[cite:3][cite:4]。
7. **量化基准缺失**：未获取可公开验证的实施周期、成本或采用率数据，本文不提供此类数字。
8. **部分对象定义引用较早版本文档**：Sales Account 定义[cite:8]、Customer Hub 配置[cite:20]、账户关系[cite:21]来自 11g 文档，Fusion 当前版本可能已调整 UI 与配置路径，属跨版本参考。

---

## 11. 参考来源

1. [Oracle Fusion Cloud Financials 25D — Customer and Party Structure](https://docs.oracle.com/en/cloud/saas/financials/25d/fairp/customer-and-party-structure.html)
2. [Oracle Fusion Cloud Financials 25D — Customer Hierarchies and Paying Relationships](https://docs.oracle.com/en/cloud/saas/financials/25d/fairp/customer-hierarchies-and-paying-relationships.html)
3. [Oracle Fusion Cloud CX — Using Customer Data Management (CDM)](https://docs.oracle.com/en/cloud/saas/customer-data-management/faudm/using-customer-data-management-cdm.pdf)
4. [Oracle Fusion Cloud CDM — Overview of Duplicate Identification and Resolution](http://docs.oracle.com/en/cloud/saas/customer-data-management/fadir/overview.html)
5. [Oracle Fusion Cloud CX — Implementing Customer Data Management (CDM)](https://docs.oracle.com/en/cloud/saas/customer-data-management/faicd/implementing-customer-data-management-cdm.pdf)
6. [Oracle Fusion Cloud Sales — Lead Conversion](https://docs.oracle.com/en/cloud/saas/sales/fastg/lead-conversion.html)
7. [Oracle Fusion Cloud Sales REST API — Table of Contents（Accounts 用例）](http://docs.oracle.com/en/cloud/saas/sales/faaps/toc.htm)
8. [Oracle Fusion Applications Sales Implementation Guide — Sales Account（跨版本参考）](http://docs.oracle.com/cd/E29597_01/fusionapps.1111/e20373/F438882AN41247.htm)
9. [Oracle Fusion Cloud Subscription Management — What's the Subscription Lifecycle?](https://docs.oracle.com/en/cloud/saas/subscription-management/fasmq/subscription-lifecycle.html)
10. [Oracle Fusion Cloud Subscription Management — Subscription Renewals](http://docs.oracle.com/en/cloud/saas/subscription-management/fasum/subscription-renewals.html)
11. [Oracle Fusion Cloud Sales REST API — Create an Asset（ZCA_ASSET_STATUS）](http://docs.oracle.com/en/cloud/saas/sales/faaps/op-assets-post.html)
12. [Oracle Fusion Cloud SCM 23C REST API — Get One Installed Base Asset（结束日期）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/23c/fasrp/op-installedbaseassets-assetid-get.html)
13. [Oracle CX Blog — Oracle Fusion Cloud CX 26C Innovation: Customer Signals Connect to Enterprise Execution（2026-08-07）](https://blogs.oracle.com/cx/oracle-fusion-cloud-cx-26c-innovation-customer-signals-connect-to-enterprise-execution)
14. [Oracle Unity CDP — 产品页（身份解析与统一画像）](https://www.oracle.com/cx/customer-data-platform/)
15. [Oracle Named a Leader in the 2026 Gartner Magic Quadrant for Customer Data Platforms（2026-04-23）](https://www.oracle.com/news/announcement/oracle-named-a-leader-in-2026-gartner-magic-quadrant-for-customer-data-platform-2026-04-23/)
16. [Oracle Fusion Cloud SCM 25D — Overview of Setting Up Credit Check](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/faiom/overview-of-setting-up-credit-check.html)
17. [Oracle Fusion Cloud Financials 25D — How You Set Up a Customer Profile for Credit Checks](http://docs.oracle.com/en/cloud/saas/financials/25d/fairp/how-you-set-up-a-customer-profile-for-credit-checks.html)
18. [Oracle Fusion Cloud Financials 25C — Using Receivables Credit to Cash（Credit Management）](https://docs.oracle.com/en/cloud/saas/financials/25c/faofc/using-receivables-credit-to-cash.pdf)
19. [Oracle Fusion Cloud Financials 26B — Customer Profile Service Data Object（HzCustProfileFAccountStatus）](http://docs.oracle.com/en/cloud/saas/financials/26b/oeswf/customerprofile-d16539e49746.html)
20. [Oracle Fusion Applications Customer Data Management Implementation Guide — Customer Hub Profile Options（跨版本参考）](http://docs.oracle.com/cd/E29597_01/fusionapps.1111/e20433/F424238AN3A33C.htm)
21. [Oracle Fusion Applications Financials Implementation Guide — Customer Account Relationships（跨版本参考）](http://docs.oracle.com/cd/E29597_01/fusionapps.1111/e20375/F569973AN7A290.htm)
22. [Oracle Fusion Cloud Financials 26C — CustomerAccount Business Object（status 枚举 A/D/I）](http://docs.oracle.com/en/cloud/saas/financials/26c/fabof/bo_oraErpCoreCustomerAccountSetup_CustomerAccount.html)
23. [Oracle Fusion Cloud Financials 26D — CustomerAccountSite Business Object（跨业务单元、status 枚举）](http://docs.oracle.com/en/cloud/saas/financials/26d/fabof/bo_oraErpCoreCustomerAccountSetup_CustomerAccountSite.html)
24. [Oracle Fusion Cloud Financials 25A — Manage Customer Account Sites](http://docs.oracle.com/en/cloud/saas/financials/25a/faufa/manage-customer-account-sites.html)
25. [Oracle Fusion Marketing — Unity Data Platform（lifecycle 信号与画像）](https://www.oracle.com/cx/marketing/)
26. [Oracle Fusion Cloud CX — Implementing Customer Data Management（数据管家角色）](https://docs.oracle.com/cd/G24923_01/trans/F77894-11/implementing-customer-data-management-cdm.pdf)