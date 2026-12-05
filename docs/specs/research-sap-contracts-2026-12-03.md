# SAP 合同管理（Contract Management）深度研究（2026-12-03）

> 目的：补齐 Oracle Fusion 之外的第二个头部 ERP 对标样本，回答「SAP 如何组织合同能力」，并映射到本项目 L0–L5 分层与现有合同 BO。
> 范围：SAP S/4HANA 运营合同（采购合同 / 销售合同 / 计划协议）、SAP Ariba Contracts 战略合同（Contract Workspace）、合同与采购/销售/开票/项目的接缝；不展开 SAP CLM 全部行业扩展。
> 来源口径：优先 `sap.com` 与 `support.ariba.com`（SAP 官方产品页 / 官方支持知识库）。**SAP Help Portal（help.sap.com）页面为 JS 渲染，本次抓取返回空**，因此涉及 S/4HANA 字段级/事务码级细节标注为【基本确定】，落地前需按目标版本复核。标注 **【确定】/【基本确定】/【未找到官方来源】** 区分证据强度。

---

## 0. 结论先行

1. **SAP 的合同能力是「两层模型」而不是一个模块**：**Ariba Contracts 管战略/法务合同**（合同工作区、条款库、模板、谈判、签署），**S/4HANA 管运营合同**（采购合同、销售合同、计划协议），二者通过 CIG（Cloud Integration Gateway）把采购合同/计划协议下发到 S/4HANA【确定】。
2. **S/4HANA 的合同本质是「框架协议（outline agreement）」**：采购侧分 **数量合同（quantity contract）** 与 **价值合同（value contract）**，销售侧同样是数量合同/价值合同 + 计划协议（scheduling agreement）【基本确定】。
3. **运营合同的价值在「释放（release）」**：合同本身不产生收货/发货，必须由后续 PO / 销售订单 / 计划协议行去「释放」合同数量或金额，系统按合同累计已释放量/额【基本确定】。
4. **Ariba 合同工作区有 7 个状态**：Draft / Pending / Published / Expired / On Hold / Closed / Draft Amendment【确定】。
5. **Ariba 的修订按「修订类型」区分**：Renewal / Amendment / Administrative / Termination / Price Update；其中 **Administrative 不产生新版本、仍保持 Published**【确定】。
6. **模板与合同工作区是「版本化」关系**：修订时可选择是否升级到最新已发布模板，由 ICM 参数 `Application.ACM.EnableTemplateVersionUpgrade` / `AskBeforeTemplateVersionUpgrade` 控制【确定】。
7. **条款治理 = 条款库 + 合同条款（contract terms）+ 条件（conditions）+ 条款组装**：条款可批量上传/下载，条件可与条款关联，满足条件时自动加入 Main Agreement 或 Contract Addendum【确定】。
8. **签署是独立任务**：Ariba 工作区内有 Signature task，可集成 DocuSign，签署信封状态可在工作区查看【确定】。
9. **合同合规（contract compliance）是运营合同的落地抓手**：采购合同/计划协议下发后形成合同合规条目，采购申请/订单按合同价格与条款校验【确定】。
10. **对本平台**：现有 `sales_contract` / `purchase_contract` **已经完整实现了 SAP 意义上的「运营合同 + 释放」闭环**，不是缺口：合同行 `measure=quantity/value` 二选一口径、`released_qty/remaining_qty` 与 `released_amount/remaining_amount` 由 `doc_flow` 视图派生、订单行通过 `contract_line_id` 引用合同行、销售/采购守卫（`ContractGuardBase` + `SalesContractGuardService` / `PurchaseContractGuardService`）在下单时校验超释放、金额上限、价格一致性与有效期【确定】。真正缺的是 **Ariba 那一层战略合同**（条款库/模板/修订类型/工作区状态/电子签）以及少量运营增强（计划协议、Billing Plan、价格有效期）。因此落地重点不是「补释放闭环」，而是「按需补战略层与运营增强」（详见 §12–§13）。

| # | 结论 | 对本项目的直接影响 |
|---|---|---|
| C1 | 战略合同与运营合同分层 | 合同域需区分「合同内容治理」与「合同执行」两条能力 |
| C2 | 运营合同 = 框架协议 + 释放 | **已具备**：合同行 `released_* / remaining_*` 由 `doc_flow` 派生，订单行挂 `contract_line_id` |
| C3 | 数量合同 / 价值合同是两种计量口径 | **已具备**：合同行 `measure=quantity/value` 二选一 |
| C4 | Ariba 状态 7 态 | 可作为「战略合同工作区」状态机参考，不宜直接套到运营合同 |
| C5 | 修订按类型区分 | 战略层待补：区分 Administrative（不改版本）与 Amendment（改版本） |
| C6 | 模板版本化 | 战略层待补：合同模板独立版本轴 |
| C7 | 条款库 + 条件 + 组装 | 战略层待补：条款是主数据 + 规则，不是合同表里的一个文本字段 |
| C8 | 签署独立 | 战略层待补：审批与签署解耦 |
| C9 | 合同合规校验 | **已具备**：`ContractGuardBase` + 销售/采购守卫在下单时校验余额、价格、有效期 |
| C10 | 先运营、后战略 | 释放闭环已完成；剩余顺序：运营增强（计划协议/Billing Plan/价格有效期）→ 条款/修订 → 战略 CLM |

---

## 1. 能力地图：SAP 的两层合同模型

| 层次 | 产品 | 典型对象 | 主要用户 | 核心价值 |
|---|---|---|---|---|
| 战略/法务合同 | **SAP Ariba Contracts** | Contract Workspace、Contract Template、Clause Library、Contract Terms、Main Agreement / Addendum | 法务、采购、销售运营 | 合同创建、谈判、条款治理、审批、签署、归档【确定】 |
| 运营合同 | **SAP S/4HANA** | Purchase Contract（outline agreement）、Sales Contract、Scheduling Agreement | 采购员、销售、计划 | 合同作为框架协议，被 PO / 销售订单 / 计划行释放执行【基本确定】 |

### 1.1 两层如何衔接

```
Ariba Contracts（战略）
  Contract Workspace（条款/模板/审批/签署）
        │  CIG 集成（4AZ / 4B0）
        ▼
S/4HANA（运营）
  Purchase Contract / Scheduling Agreement
        │  释放（release）
        ▼
  Purchase Order / Sales Order / Delivery / Invoice
```

- Ariba 可把 **purchase contract / scheduling agreement** 发送到 S/4HANA Cloud【确定】（4AZ：Contract Management with SAP Ariba Contracts；4B0：Contract for Central Procurement）。
- 集成支持行项目层级、lean-service 行；**计划协议不支持 lean-service**【确定】。
- Ariba 侧报错可回显到合同工作区，便于定位 ERP 集成失败【确定】。

> 关键判断：**SAP 没有让一套合同表同时承担「法务条款治理」和「采购执行」**。战略合同在 Ariba，运营合同在 ERP，通过接口同步「已谈定的商务条款」。这正是本项目需要先想清楚的分层问题。

### 1.2 两层合同的关系与流程（分析）

**一句话：战略层「谈条款、定文本、走签署」，运营层「定价格、控额度、放执行」，两层的交接点是「已发布的合同版本」，不是同一张表。**

#### 1.2.1 职责边界

| 维度 | Ariba 战略合同层 | S/4HANA 运营合同层 |
|---|---|---|
| 管什么 | 合同文本、条款、模板、谈判、审批、签署、归档 | 价格条件、目标量/额、已释放量/额、有效期、释放到 PO/订单 |
| 不管什么 | 不直接承载 PO 释放与收货 | 不承载条款库、红线、谈判与电子签 |
| 主数据 | 条款库（Clause Library）、合同模板、合同条款 | 供应商/客户、物料、价格条件、采购/销售组织 |
| 事实源（SSOT） | **合同文本与条款** | **商务执行数据（价格、target、released）** |
| 生命周期粒度 | 工作区状态 7 态 + 修订类型 | 单据状态（draft/active/closed/terminated）+ 行释放累计 |

#### 1.2.2 同步边界（关键：单向为主）

```
谈判完成 → 工作区 Published（含最终文本/条款/价格）
        │  只下发「已谈定的商务条款」：供应商、有效期、行、价格条件、target
        ▼
S/4HANA 采购合同 / 计划协议（运营合同生效，开始可被释放）
        │  执行期只累计 released，不回写文本
        ▼
PO / 销售订单 / 交货 / 发票
```

- **下发方向**：Ariba → S/4HANA 为主（purchase contract / scheduling agreement）；S/4HANA 也可导入既有采购合同形成「合规合同」条目【确定】。
- **回传方向**：执行结果（released 量/额）留在 ERP，**不反向修改合同文本**；只有修订/续约才再次从战略层下发新版本【基本确定】。
- **失败处理**：Ariba 侧报错可回显到合同工作区，便于定位 ERP 集成失败【确定】；运营合同未成功创建前，业务不应释放。

#### 1.2.3 生命周期交接与回写

| 阶段 | 战略层动作 | 运营层动作 | 交接物 |
|---|---|---|---|
| 起草 | 模板 + 条款组装 + 条件 | 无 | — |
| 审批/签署 | 工作区审批 + Signature task | 无 | 已签署版本 |
| 发布 | Published | 接收并创建/更新运营合同 | 商务条款 + 价格条件 + target |
| 执行 | 只读 | 订单释放、累计 released | released 量/额（留在 ERP） |
| 修订 | Amendment → Draft Amendment → 新版本 | 接收新版本，调整 target/价格 | 新版本条款与价格 |
| 续约 | Renewal | 新合同或延期 | 有效期 + 新 target |
| 终止 | Termination | 运营合同 terminated，剩余量报废 | 终止状态 |

- **Administrative 修订不产生新版本、运营层无需变更**；**Amendment/Renewal 才触发运营层同步**——这是两层之间最容易被忽略的边界【确定】。
- **价格更新（Price Update）** 是独立修订类型，只改价格不动文本，需明确是否同步到运营合同价格条件【确定】。

#### 1.2.4 对本平台的结论

本平台**没有做两层**，而是把「运营合同 + 释放」做在一层里，并用 `type_definitions` + 合同行 `measure` 覆盖了数量/价值口径。这是合理的简化：

- 释放闭环（target/released/remaining + 下单引用 + 超释放拦截）**已实现**，不需要补【确定】。
- 缺的是战略层的「合同内容治理」：条款库、模板、修订类型、工作区状态、电子签——这些可以**增量补在现有合同 BO 上**（加 `contract_clause` / `contract_template` / `revision_type`），**不需要重建两层**。
- 若未来真接 Ariba/SAP，只需在 L0 增加「战略合同 → 运营合同」的集成适配，把已发布版本映射为现有 `purchase_contract` / `sales_contract`，释放逻辑不用动。

---

## 2. S/4HANA 运营合同：采购合同（Outline Agreement）

### 2.1 合同类型

| 类型 | 计量口径 | 典型场景 |
|---|---|---|
| Quantity Contract（数量合同） | 约定总数量，按数量释放【基本确定】 | 原材料、标准件长期采购 |
| Value Contract（价值合同） | 约定总金额，按金额释放【基本确定】 | 服务、品类繁杂、金额约束优先 |
| Scheduling Agreement（计划协议） | 约定长期供货 + 计划行（schedule lines）【基本确定】 | 汽车、电子、重复制造，按日/周/月排产 |

> 数量合同与价值合同都是「框架」，本身不触发收货；真正的收货来自释放后的 PO 或计划行【基本确定】。

### 2.2 关键字段（逻辑）

| 字段 | 说明 |
|---|---|
| Contract Type | 合同类型（决定数量/价值口径）【基本确定】 |
| Vendor / Purchasing Org / Company Code / Plant | 采购组织与法人范围【基本确定】 |
| Validity Start / End | 有效期【基本确定】 |
| Target Quantity / Target Value | 合同上限（数量或金额）【基本确定】 |
| Released Quantity / Released Value | 已释放量/额【基本确定】 |
| Conditions / Pricing | 合同价格条件，释放时带出【基本确定】 |
| Item Category | 行项目类别（标准、服务、寄售等）【基本确定】 |
| Release Order | 是否允许/要求 release order【基本确定】 |
| Incoterms / Payment Terms | 贸易与付款条款【基本确定】 |

### 2.3 释放（Release）机制

- 创建 PO 时引用合同行，系统把 PO 数量/金额累计回合同【基本确定】。
- 支持 **Contract Release Order**：从合同直接生成释放单【基本确定】。
- 合同可配置「必须走 release order」或「允许直接引用」【基本确定】。
- 超释放（超过 target quantity/value）是否允许由配置/审批控制【基本确定】。

### 2.4 与 Ariba 的差异

| 维度 | S/4HANA 采购合同 | Ariba Contract Workspace |
|---|---|---|
| 定位 | 运营执行框架【基本确定】 | 战略/法务合同全生命周期【确定】 |
| 条款 | 以合同文本/附件为主【基本确定】 | 条款库 + 条款组装 + 条件【确定】 |
| 审批 | 走 PO/合同审批策略【基本确定】 | 工作区任务与审批流【确定】 |
| 签署 | 通常线下/附件【基本确定】 | Signature task + DocuSign【确定】 |
| 修订 | 直接改合同或新建【基本确定】 | 修订类型 + Draft Amendment + 版本【确定】 |
| 金额/数量控制 | Target + Released 累计【基本确定】 | 合同条款/行项目价格有效期与合规【确定】 |

---

## 3. S/4HANA 运营合同：销售合同

### 3.1 合同类型

| 类型 | 说明 |
|---|---|
| Quantity Contract（数量合同） | 约定客户在有效期内采购的总数量【基本确定】 |
| Value Contract（价值合同） | 约定客户在有效期内的总金额【基本确定】 |
| Scheduling Agreement（计划协议） | 客户计划行驱动发货，可直接生成交货，不必先建销售订单【基本确定】 |

### 3.2 执行方式

- 销售订单引用合同行进行「释放」，系统累计已释放数量/金额【基本确定】。
- 计划协议按 schedule line 直接生成交货单（outbound delivery）【基本确定】。
- 合同价格通过 pricing procedure 带入后续订单/交货/开票【基本确定】。
- 合同可作为开票计划（billing plan）的来源之一【基本确定】。

### 3.3 与项目/服务的衔接

- 服务合同/项目合同通常通过 **Service Contract** 或 **Project Billing** 承载，而不是标准销售合同【基本确定】。
- 项目计费依赖 WBS/项目 + billing plan + 收入确认规则【基本确定】。
- 若需要「里程碑开票」，SAP 侧通常用 billing plan 的 milestone 行，而不是在合同行上直接挂里程碑【基本确定】。

---

## 4. Ariba 战略合同：Contract Workspace

### 4.1 合同工作区的构成

| 组成 | 说明 |
|---|---|
| Contract Attributes | 合同属性（类型、双方、金额、有效期、负责人等）【确定】 |
| Documents | 主协议（Main Agreement）、补充协议（Addendum）、附件【确定】 |
| Tasks / Phases | 合同流程任务与阶段（可重复阶段）【确定】 |
| Team | 合同团队与角色权限【确定】 |
| Approval Flow | 审批流【确定】 |
| Signature Tasks | 签署任务（可集成 DocuSign）【确定】 |
| Contract Terms | 合同条款（可从条款库/模板/寻源问题带入）【确定】 |
| Line Items | 合同行项目（价格、有效期、数量）【基本确定】 |
| Conditions | 条件，可驱动条款自动加入文档【确定】 |

### 4.2 模板（Contract Template）

- 模板定义合同的默认结构：文档、条款、任务、团队、审批【确定】。
- 模板必须**发布（publish）**后才能用于创建工作区；若模板内组装文档未生成，发布会告警/受阻【确定】。
- 模板有版本；修订工作区时可选择升级到最新已发布版本【确定】。
- 模板升级会替换工作区内所有组装文档（含已定稿文档）——这是高风险操作，需要权限与提示【确定】。
- **Termination 类型的修订不允许模板升级**【确定】。

### 4.3 合同工作区状态

| 状态 | 含义 |
|---|---|
| Draft | 草稿，尚未最终确定【确定】 |
| Pending | 已提交/待生效（生效日期在未来）【确定】 |
| Published | 已发布、当前有效【确定】 |
| Expired | 超过到期日【确定】 |
| On Hold | 暂停（仅未发布工作区可设置）【确定】 |
| Closed | 已关闭（人工或计划任务）【确定】 |
| Draft Amendment | 修订草稿（已发起修订、尚未重新发布）【确定】 |

> 注意：Ariba 的 `Published` 对应「已生效」，`Pending` 是「已批准但未到生效日」，这与 ERP 的 `Active` 不完全等价【基本确定】。

---

## 5. 生命周期与状态机对比

### 5.1 Ariba 合同工作区

```
Draft → Pending → Published → Expired
                    │  ├→ On Hold → Published
                    │  ├→ Closed
                    │  └→ Draft Amendment → Published（新版本）
```

| 动作 | 起始 | 目标 | 说明 |
|---|---|---|---|
| Submit / Approve | Draft | Pending / Published | 审批通过后按生效日进入 Pending 或 Published【基本确定】 |
| Publish | Draft Amendment | Published | 修订后重新发布【确定】 |
| Amend | Published | Draft Amendment | 选择修订类型【确定】 |
| Renewal | Published | Draft Amendment | 改生效/到期日与提醒【确定】 |
| Administrative | Published | Published | 改非合同要素，不产生新版本【确定】 |
| Termination | Published | Draft Amendment | 提前终止，改到期日与提醒【确定】 |
| Price Update | Published | Draft Amendment | 仅启用行项目文档时可见【确定】 |
| Hold / Release Hold | Published ↔ On Hold | 对应状态 | 仅未发布工作区可设置 Hold【确定】 |
| Close | Published | Closed | 人工或计划任务【确定】 |
| Expire | Published | Expired | 到期计划任务【确定】 |

### 5.2 S/4HANA 运营合同

| 阶段 | 说明 |
|---|---|
| Created | 合同创建，未生效【基本确定】 |
| Released / Active | 合同可用于释放（PO/销售订单引用）【基本确定】 |
| Closed / Deleted | 合同关闭或删除（受依赖检查）【基本确定】 |

> 对比结论：**Ariba 状态机面向「文档与审批」，S/4HANA 状态机面向「可用性与释放」**。本项目若同时需要两者，应使用两套状态字段或两层对象，避免一个 status 字段承载两种语义。

---

## 6. 版本、修订与续约

### 6.1 Ariba 修订类型

| 修订类型 | 是否产生新版本 | 典型用途 |
|---|---|---|
| Renewal | 是【基本确定】 | 延长有效期、调整提醒【确定】 |
| Amendment | 是【基本确定】 | 修改合同任何部分【确定】 |
| Administrative | **否**，保持 Published【确定】 | 加团队成员、补附件、改描述【确定】 |
| Termination | 是【基本确定】 | 提前终止【确定】 |
| Price Update | 是【基本确定】 | 行项目价格更新（需启用行项目文档）【确定】 |

### 6.2 续约

- Ariba 支持 **auto renewal**：配置了自动续约且有剩余续约次数时，到期日即「自动续约日」，每次续约更新到期日【确定】。
- 关闭/到期时通知行为不同：Closed 不发到期通知；Expired 仅保留通知任务【确定】。
- 到期后仍可通过 Amendment 修订（2019 版本起允许直接对 Expired 发起 Amendment）【确定】。

### 6.3 与 Fusion 的差异

| 维度 | Oracle Fusion | SAP |
|---|---|---|
| 修订入口 | Amend → Under amendment | Amend → Draft Amendment，且选类型【确定】 |
| 无版本修订 | 支持（Allow amendment without versioning） | Administrative 修订不产生新版本【确定】 |
| 续约 | Automatic / Manual / Do not renew | Auto renewal + 续约次数【确定】 |
| 旧版本查询 | 仅 History | 模板/工作区版本 + 修订历史【基本确定】 |

---

## 7. 条款库、模板与条款组装

### 7.1 条款库（Clause Library）

| 能力 | 说明 |
|---|---|
| 条款维护 | 条款文本、分类、适用条件【确定】 |
| 批量上传/下载 | 管理员可用 Excel 批量导入条款与规则，也可导出修改后回传【确定】 |
| 条款与条件关联 | 条件满足时条款自动加入 Main Agreement / Addendum【确定】 |
| 条款与品类关联 | 通过 Category Attribute Hierarchy 把寻源问题/合同条款绑定到品类【确定】 |
| 条款作为文档属性 | 合同条款可作为主协议/补充协议的文档属性【确定】 |

### 7.2 合同条款（Contract Terms）

- 寻源事件中的问题与供应商答案可复制到合同工作区，成为合同条款【确定】。
- 合同条款可在模板或独立工作区中作为条件使用【确定】。
- 条款可来自：条款库、模板、寻源、手工录入【确定】。

### 7.3 条款组装（Assembly）

- 模板 + 条款 + 条件 → 组装文档（Main Agreement / Addendum）【确定】。
- 条件与条款关联后，满足条件自动插入条款，减少人工漏项【确定】。
- 支持红线（redlining）与逐条接受/拒绝修改【确定】。
- 复杂文本能力可由 **SAP Ariba Contract Intelligence by Icertis** 提供（合同智能/条款抽取）【确定】。

### 7.4 与本项目的映射

| SAP 能力 | 建议落点 | 说明 |
|---|---|---|
| 条款库 | L2 主数据 | 条款是配置型主数据 |
| 条款模板 + 组装 | L2 + L0 渲染 | 模板结构 + 文档生成 |
| 条件驱动条款 | L1 规则 | 规则引擎/条件表达式 |
| 合同条款快照 | L4 合同 | 审批时冻结条款内容 |
| 红线/协商 | 暂不做 | 需要文档协同能力，成本高 |

---

## 8. 审批与签署

### 8.1 审批

- Ariba 合同工作区支持任务/阶段与审批流；审批人可并行/串行【基本确定】。
- 审批历史可打印为一页摘要，供线下签署使用【确定】。
- 模板可预置审批流与团队角色【确定】。

### 8.2 签署

| 能力 | 说明 |
|---|---|
| Signature Task | 工作区内的签署任务【确定】 |
| DocuSign | 集成后从工作区直接发送签署，签署完成自动回到同一工作区【确定】 |
| 信封状态 | 可在工作区查看 DocuSign 信封状态，无需登录 DocuSign【确定】 |
| 线下签署 | 打印审批摘要/合同文本后线下签署【确定】 |

> 设计含义：**签署是任务，不是状态**。合同可以处于 Published 但仍有未完成签署任务；是否允许「未签先生效」由业务配置决定【基本确定】。

---

## 9. 履约、释放与合同合规

### 9.1 S/4HANA 采购侧

- 合同 → PO 引用 → 累计释放量/额【基本确定】。
- 计划协议 → schedule line → 收货/交货【基本确定】。
- 合同可作为货源清单/配额安排的来源【基本确定】。
- 合同价格通过条件技术带入 PO【基本确定】。

### 9.2 S/4HANA 销售侧

- 合同 → 销售订单引用 → 累计释放量/额【基本确定】。
- 计划协议 → 交货单，跳过销售订单【基本确定】。
- 合同价格通过 pricing procedure 带入订单/开票【基本确定】。

### 9.3 合同合规（Contract Compliance）

- Ariba 侧可对采购合同形成 **contract compliance** 条目，采购申请/订单按合同价格与条款校验【确定】。
- 合同行项目的价格有效期可设置到期提醒，提醒合同负责人续价【确定】。
- 商品价格可配置 **escalation clause**（原材料价格波动调整），并与关联合同同步【确定】。

> 这是「合同不是签完就结束」的关键：**合同要能约束后续交易**。本项目现有采购合同的 `amount_limit` / `min_release_amount` / `over_release_mode` 已经具备这一方向的雏形。

---

## 10. 计费、收入与项目合同

### 10.1 销售侧开票

- 销售合同/计划协议的价格进入开票（billing）【基本确定】。
- 开票计划（billing plan）可按日期/里程碑分期【基本确定】。
- 收入确认由财务模块按规则执行（与开票解耦）【基本确定】。

### 10.2 项目计费

| 能力 | 说明 |
|---|---|
| Billing Plan | 项目/合同的计费计划，按期间或里程碑【基本确定】 |
| Revenue Recognition | 按完工百分比/事件确认收入【基本确定】 |
| 资源相关计费 | 服务工时/费用转开票【基本确定】 |
| 跨公司代码 | 公司间项目计费需配置【基本确定】 |

### 10.3 服务合同

- S/4HANA Service 的服务合同支持服务项目、计费计划、续约【基本确定】。
- 服务合同与销售合同不是同一对象，但都可进入开票【基本确定】。

### 10.4 与 Fusion 的差异

| 维度 | Oracle Fusion | SAP |
|---|---|---|
| 开票计划 | Bill Plan（可跨行复用）【确定】 | Billing Plan（按合同/项目）【基本确定】 |
| 收入计划 | Revenue Plan（独立对象）【确定】 | 收入确认规则（财务侧）【基本确定】 |
| 计费控制 | Hard / Soft limit【确定】 | 合同 target + 释放累计 + 开票校验【基本确定】 |
| 里程碑 | 独立里程碑对象，审批触发计费【确定】 | Billing plan 里程碑行【基本确定】 |

---

## 11. 集成点

| 集成对象 | 方向 | 说明 |
|---|---|---|
| Ariba Contracts → S/4HANA | 合同下发 | 采购合同/计划协议经 CIG 下发（4AZ / 4B0）【确定】 |
| S/4HANA → Ariba | 合同导入 | 可从 S/4HANA 导入采购合同形成合规合同【确定】 |
| DocuSign | 签署 | 工作区发送/回写签署状态【确定】 |
| SAP Ariba Contract Intelligence by Icertis | 合同智能 | 条款抽取、组装、红线能力【确定】 |
| SAP Enterprise Contract Assembly（BTP） | 合同组装 | 模板/文本块/虚拟文档组装【基本确定】 |
| S/4HANA Purchasing | 履约 | 合同 → PO / 计划协议【基本确定】 |
| S/4HANA Sales | 履约 | 合同 → 销售订单 / 交货【基本确定】 |
| S/4HANA Billing / FI | 计费收入 | 开票计划、收入确认【基本确定】 |
| Condition Contract（Settlement） | 返利 | 返利结算独立于销售/采购合同【基本确定】 |

---

## 12. 与本平台 L0–L5 的映射与差距

### 12.1 分层归属建议

| 能力 | 建议层 | 理由 |
|---|---|---|
| 合同头/行/释放/履约/计费 | **L4 商务履约** | 直接产生商务承诺与执行单据 |
| 合同类型、条款库、条款模板 | **L2 主数据** | 配置型主数据，被 L4 引用 |
| 审批流、条件规则、通知 | **L1 业务平台** | 流程与规则能力 |
| 编号、文档渲染、电子签适配、集成 | **L0 技术平台** | 通用技术能力 |
| 合同合规校验（价格/条款/余额） | **L5 横切** | 被采购/销售调用，不依赖 L3/L4 |

> 依赖方向遵循现有铁律：L4 可依赖 L0–L2 + L5；L2 不依赖 L4；L5 不依赖 L3/L4。

### 12.2 现有 BO 能力盘点

| BO | 已有能力 | 缺口 |
|---|---|---|
| `sales_contract` | 四态（draft/active/closed/terminated）、编号、审批金额口径、org 范围、服务层不变量【确定】 | 无 Pending / Expired / On Hold / Draft Amendment；无修订类型；无合同模板/条款 |
| `sales_contract_line` | 行类型、物料、数量、价格、税、`billing_method`（fixed_price / time_and_material / milestone）、服务起止日、`measure` 二选一、已释放/余量（doc_flow 派生）【确定】 | 无 Billing Plan；无价格有效期 |
| `sales_contract_schedule` | 期次区间、期次量/比例、期次量/比例二选一校验【确定】 | 无期次状态；无发票关联；无续约 |
| `purchase_contract` | 四态 + activate/approve/close/terminate/reopen、`amount_limit` / `min_release_amount` / `over_release_mode`（激活冻结）、`previous_contract_id`、`source_negotiation_id`【确定】 | 无合同模板；无条款；无修订版本；无战略工作区 |
| `purchase_contract_line` | 行类型、物料、数量、价格、税、`measure=quantity/value`、released/remaining 四派生项【确定】 | 无独立 release order 单据（释放直接落 PO）；无价格有效期 |
| `purchase_contract_schedule` | 期次区间、期次量/比例、`milestone_type`、期次状态、发票关联【确定】 | 无计划协议（schedule line） |
| `rebate_contract` | 返利合同【确定】 | 与主合同体系未打通【基本确定】 |

### 12.3 差距清单

| # | 差距 | 影响 | 优先级 |
|---|---|---|---|
| G1 | 无合同模板与条款绑定（类型只到 `type_definitions`） | 合同文本不可治理 | P1 |
| G2 | 无战略合同工作区（审批/签署/版本一体） | 对标 Ariba 全生命周期需自建或集成 | P2 |
| G3 | 无价格有效期与续价提醒 | 合同价过期仍可用 | P1 |
| G4 | 状态机不完整（Pending / Expired / On Hold / Draft Amendment） | 生命周期与通知不可控 | P1 |
| G5 | 无修订类型（Renewal / Amendment / Administrative / Termination / Price） | 修订粒度粗，无法区分是否产生新版本 | P1 |
| G6 | 无条款库/模板/条款快照 | 合同内容不可治理 | P1 |
| G7 | 无独立 release order 单据（释放直接落 PO / 订单行） | 长协分批释放的对账粒度不足 | P2 |
| G8 | 无计划协议/计划行 | 重复制造/长协场景无法承载 | P2 |
| G9 | 无 Billing Plan 与收入确认衔接 | 合同无法驱动分期开票 | P2 |
| G10 | 无电子签适配 | 签署靠线下 | P2 |
| G11 | 无合同模板版本化 | 模板升级不可控 | P2 |
| G12 | 无合同智能（条款抽取/红线） | 人工审阅成本高 | P3 |

### 12.4 设计建议（关键取舍）

1. **释放闭环已完成，不要重复建设**：现有「`measure` 口径 + doc_flow 派生 released/remaining + 下单引用 + 守卫拦截」就是 SAP 运营合同的核心；下一步只补战略层最小集（条款快照 + 修订类型）【建议】。
2. **合同类型扩展现有 `type_definitions`**：增加 `contract_category`（quantity/value）、`intent`、`allow_release`、`requires_signature`，避免新建平行枚举【建议】。
3. **维持单一口径上限**：每行只用 `measure` 二选一（quantity 或 value），不要同时维护数量与金额双上限——双上限会产生冲突判定【建议】。
4. **释放记录已单据化**：释放由 `doc_flow_edges` 边承载（来源单据、数量/金额、时间、冲销），不是只更新累计字段；保持该范式，不要退回物理累计列【建议】。
5. **状态机分层**：运营合同用「可用性状态」（draft/active/closed/terminated），若未来引入战略合同工作区，单独建「工作区状态」（draft/pending/published/expired/on hold/closed/draft amendment）【建议】。
6. **修订类型显式化**：至少区分 Administrative（不改版本）与 Amendment（改版本），避免所有修订都产生新版本【建议】。
7. **条款快照落库**：合同生效时冻结条款文本，条款库后续变更不影响已生效合同【建议】。
8. **合规校验已前置，继续扩面**：下单时的余额/价格/有效期校验已由守卫实现；后续只需补「价格有效期」与「条款必选」【建议】。
9. **计划协议后置**：计划协议（schedule line）复杂度高，等长协/重复制造场景明确后再做【建议】。
10. **电子签用适配层**：不把 DocuSign 字段写进合同表，用 `signature_request` 适配对象隔离供应商【建议】。

---

## 13. 分期落地建议

### 第一期（P0，已完成）：运营合同闭环

- 数量/价值口径：合同行 `measure=quantity/value` 二选一 ✅
- 已释放/剩余：`released_qty / remaining_qty / released_amount / remaining_amount` 由 doc_flow 派生 ✅
- 释放记录 + 下单引用合同 + 超释放控制：`contract_line_release` / `purchase_contract_line_release` 边 + 守卫 ✅
- 合同合规校验（余额、价格、有效期、币种、客户/组织一致）✅

### 第二期（P1）：战略层最小集

- 条款快照（合同生效时冻结条款文本）与条款库最小集【P1】。
- 修订类型（Administrative / Amendment / Renewal / Termination / Price Update）【P1】。
- 价格有效期与续价提醒【P1】。
- 状态补齐（Pending / Expired / On Hold）与到期通知【P1】。

### 第三期（P2）：战略合同与集成

- 合同工作区（文档、任务、团队、审批、签署）【P2】。
- 模板版本化与升级控制【P2】。
- 电子签适配（DocuSign）【P2】。
- 计划协议 / 计划行【P2】。
- 合同智能（条款抽取/红线）【P3】。

---

## 14. 待核实与来源可达性说明

### 14.1 来源可达性

| 来源 | 可达性 | 影响 |
|---|---|---|
| `sap.com` 产品页 | 可抓取【确定】 | 能力级证据 |
| `support.ariba.com` 知识库 | 可抓取【确定】 | 状态、修订、模板、条款、签署等细节 |
| `help.sap.com` Help Portal | **抓取返回空（JS 渲染）**【确定】 | S/4HANA 字段级/事务码级细节无法直接取证 |
| `api.sap.com` Business Accelerator Hub | **抓取返回空（JS 渲染）**【确定】 | OData 字段级证据缺失 |

### 14.2 待核实项

| # | 待核实项 | 说明 |
|---|---|---|
| T1 | S/4HANA 采购合同/销售合同的精确文档类型与事务码 | 需在目标版本 Help Portal/系统内确认【基本确定】 |
| T2 | 数量合同/价值合同的超释放控制点 | 是硬阻止还是审批放行，需按版本确认【基本确定】 |
| T3 | 计划协议是否可直接开票 | 通常先交货后开票，需确认【基本确定】 |
| T4 | Ariba Published 与 Pending 的精确迁移条件 | 取决于生效日与审批完成时点【基本确定】 |
| T5 | 模板升级对已定稿文档的替换范围 | 官方说明「所有组装文档被替换」，需评估合规风险【确定】 |
| T6 | 条款库与条件表达式的完整语法 | 需查 Ariba 配置文档【未找到官方来源】 |
| T7 | 项目计费与收入确认的具体配置 | 依赖 S/4HANA 版本与财务模块【基本确定】 |
| T8 | Condition Contract（返利）与合同的关系 | 返利结算是独立对象，需与合同域划清边界【基本确定】 |

**范围边界**：

- 本文不展开 Ariba Sourcing、Ariba Buying、Ariba Network 的完整流程。
- 本文不展开 S/4HANA 条件技术（pricing procedure）的配置细节。
- 本文不评价 SAP 与 Oracle 的优劣，只抽取可落地的对象与流程约束。

---

## 附录：来源

**SAP 官方产品页**

- https://www.sap.com/products/spend-management/contract-management-software.html
- https://www.sap.com/products/erp/s4hana/features/procurement.html
- https://www.sap.com/products/erp/s4hana/features/sales.html

**SAP Ariba 官方支持知识库（support.ariba.com）**

- https://support.ariba.com/item/view/KB0399019 （合同工作区状态）
- https://support.ariba.com/item/view/138760 （Closed 与 Expired 的区别）
- https://support.ariba.com/item/view/80995 （如何修订合同工作区 / 修订类型）
- https://support.ariba.com/item/view/143796 （修订时升级模板版本）
- https://support.ariba.com/item/view/182569 （2019 Contracts 功能：条款库、条件、DocuSign 等）
- https://support.ariba.com/item/view/195871_en （Ariba → S/4HANA 采购合同/计划协议集成）
- https://support.ariba.com/item/view/185760 （Purchasing Contract Outline Agreement 集成 SC-9154）
- https://support.ariba.com/item/view/199972 （模板升级对组装文档的影响）
- https://support.ariba.com/item/view/203137 （从 S/4HANA 导入采购合同）
- https://support.ariba.com/item/view/178843 （启用 DocuSign）

**SAP Help Portal（本次不可直接抓取，仅登记参考）**

- https://help.sap.com/viewer/7a107e5958ff44d8b5e671be81ce4551/cloud/en-US/7bdf55d671ea101493dec357f3f79541.html （Contract Status）
- https://help.sap.com/viewer/sap_ariba_whats_new/25521e31e1dc4a89bffd9516026269f8.html （Ariba What's New）