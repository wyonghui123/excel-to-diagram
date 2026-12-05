# 全球头部 CRM 产品研究报告

> 研究对象：Microsoft Dynamics 365 Sales、SAP Sales Cloud（SAP CX）、HubSpot CRM、Zoho CRM。
> 目的：补齐国内 9 家 + Oracle Fusion CX + Salesforce 之外的样本，用来校准 `spec-crm-platform-2026-12-04.md` 的三个【待定】与若干边界决策。
> 资料基准：Microsoft Learn、SAP 官网产品页、HubSpot 开发者文档/官方新闻、Zoho 官方帮助中心；访问日期均为 **2026-12-04**。
> 标注约定：**[官方]** = 厂商官方文档可直接核验；**[第三方]** = 集成商/媒体资料，未获厂商确认；**[未核验]** = 本次未抓到官方原文，仅列现象不据此下结论；**[建议]** = 本文对自建平台的分析。

---

## 1. 结论先行

1. **「报价—订单—发票」是否在 CRM 内，取决于厂商的客群与后端能力，不存在统一答案**。Dynamics 365 Sales 内置 Quote/Order/Invoice 三张表，但启用 dual-write 后**发票改由 Supply Chain Management 创建并同步回 CRM，CRM 侧只读且隐藏「创建发票」按钮**[cite:1][cite:2]；SAP Sales Cloud 的报价审批后**在 S/4HANA 生成后续销售订单**，订单、发票、信用、销售合同都回读 ERP[cite:7][cite:8][cite:9]；HubSpot 的 Invoice/Payment 是**电商收款凭证**，不是应收账款[cite:10][cite:12]；Zoho 的 Quotes/Sales Orders/Invoices 是 SMB 的一体化轻财务[cite:18][cite:21]。
2. **合同不是国际 CRM 的标准对象**。Dynamics 365 Sales、HubSpot、Zoho CRM 均无「合同」标准模块[cite:1][cite:10][cite:18]；SAP 的销售合同留在 S/4HANA，CRM 只做实时展示[cite:9]。这直接支持我们的判断：CRM 侧合同只承载商务承诺，履约合同应在 ERP。
3. **商机「status × stage」双字段是行业主流，且比单字段更安全**。Dynamics 365 商机同时有 `statecode`（Open/Won/Lost）+ `statuscode` + 业务流程阶段（BPF stage）；赢单/输单后记录**只读，必须 reactivate 才能再编辑**[cite:4]。HubSpot 则用 pipeline + stage 单层模型[cite:10]。单层模型在 SMB 够用，在需要「阶段回退 + 终态锁定」的场景会缺一层。
4. **阶段允许回退，但只允许「上一步/下一步」的受控回退**。Dynamics 365 官方明确：更新业务流程实例时**只应移动到下一阶段或上一阶段**，不允许跳阶[cite:6]。这给我们的 stage 回退规则提供了可落地的默认值：单步回退 + 权限 + 原因。
5. **线索资格化会强制查重，且查重失败可以直接阻断转化**。Dynamics 365 在资格化时创建 Account/Contact/Opportunity，并检查重复的账户/联系人，弹窗让用户「选择已有记录」或「继续新建」；若组织启用了重复检测规则，**存在重复线索时不允许资格化**[cite:5]。我们的 `crm_lead` 目前只有 converted_* 字段，缺「转已有客户」与幂等约束。
6. **数据权限的四档分级被两家产品分别验证**。Dynamics 365 的安全角色按 **User / Business Unit / Parent-Child Business Unit / Organization** 四档授予访问级别，业务部门为树形[cite:3]；HubSpot 是 **Owned only / Team only / Everything** 三档，按 owner 属性判定[cite:14]。我们的 `self / department / department_tree / organization` 四档与 D365 完全同构，保留。
7. **对 spec 最重要的修订只有三条**：①回款从「核销」降级为「到账登记」；②合同对象收紧为「只到生效/终止，不进入履约」；③商机补「单步回退 + 终态锁定 + 显式重开」三条规则。其余 7 个对象与关系原语维持不变。

---

## 2. 四家产品定位对照

| 维度 | Dynamics 365 Sales | SAP Sales Cloud | HubSpot CRM | Zoho CRM |
|---|---|---|---|---|
| 定位 | 中大型企业销售自动化，Dataverse/Power Platform 底座[cite:3] | 中大型 B2B，Sales Cloud V2，与 S/4HANA 紧耦合[cite:7] | 成长型企业 inbound + 商务一体化[cite:10] | SMB 到中型，模块化 + 低代码[cite:16][cite:17] |
| 对象扩展 | Dataverse 自定义表 + 解决方案 ALM[cite:3] | 标准对象 + 关键用户扩展（未核验） | 自定义对象（Enterprise 版）[cite:10] | 自定义模块（Standard/Custom Modules）[cite:17] |
| 订单归属 | CRM 有 Order 表；dual-write 下由 SCM 履约，发票在 SCM 创建[cite:1][cite:2] | 订单在 S/4HANA，CRM 回读状态[cite:8][cite:9] | Orders = 电商购买记录，非 B2B 销售订单[cite:10] | CRM 内置 Sales Orders 模块[cite:18] |
| 发票归属 | CRM 有 Invoice 表；dual-write 下只读同步[cite:2] | S/4HANA 开具，CRM 实时展示[cite:9] | Invoice 0-53 + Payments，偏电商收款[cite:10][cite:12] | CRM 内置 Invoices；总账在 Zoho Books |
| 合同对象 | 无标准合同表[cite:1] | S/4HANA 销售合同，CRM 只读展示[cite:9] | 无合同对象，用 Quote 承载[cite:10] | 无合同标准模块[cite:18] |
| 权限模型 | 记录归属 + BU 树 + 安全角色 + 字段安全配置文件 + 团队/共享[cite:3] | 业务角色 + 组织单元（未核验） | Permission Set + Team + Owned/Team/Everything[cite:13][cite:14] | 角色 + 简档 + 字段级 + 数据共享规则[cite:19][cite:20] |
| AI | Copilot（未核验） | Joule + 自治销售 Agent[cite:7] | Breeze Assistant + Breeze Agents[cite:15] | Zia / Zia Agents（厂商声明） |

---

## 3. 对象模型与实体归属

### 3.1 四家标准对象清单（只列官方可核验）

| 对象 | Dynamics 365 Sales | SAP Sales Cloud | HubSpot | Zoho CRM |
|---|---|---|---|---|
| 线索 | Lead[cite:5] | Lead（未核验） | Leads `0-136`[cite:10] | Leads[cite:18] |
| 客户 | Account（Sales Account）[cite:1] | Account（+ S/4 客户）[cite:9] | Companies `0-2`[cite:10] | Accounts[cite:18] |
| 联系人 | Contact[cite:5] | Contact（未核验） | Contacts `0-1`[cite:10] | Contacts[cite:18] |
| 商机 | Opportunity[cite:4] | Opportunity[cite:7] | Deals `0-3`[cite:10] | Deals[cite:18] |
| 商机/报价行 | Opportunity Product / Quote Detail[cite:1] | 报价行（未核验） | Line items `0-8`[cite:10] | Quotes 明细[cite:18] |
| 报价 | Quote + Quote Detail + Quote Close[cite:1] | Sales Quote[cite:8] | Quotes `0-14`[cite:11] | Quotes[cite:18] |
| 订单 | Order (SalesOrder) + Order Detail[cite:1] | Sales Order 在 S/4HANA[cite:8] | Orders `0-123`（电商）[cite:10] | Sales Orders[cite:18] |
| 发票 | Invoice + Invoice Detail[cite:1] | S/4HANA 发票（回读）[cite:9] | Invoices `0-53`[cite:12] | Invoices[cite:18] |
| 收款 | 无（应收在 Finance） | 无（应收在 S/4 AR） | Payments `0-101`[cite:10] | 无（在 Zoho Books） |
| 活动 | Task/PhoneCall/Email/Appointment + regarding 多态 | Activity / Visit（未核验） | Calls/Emails/Meetings/Notes/Tasks[cite:10] | Tasks/Events/Calls[cite:18] |
| 工单 | Case（Customer Service） | Service Ticket（未核验） | Tickets `0-5`[cite:10] | Cases[cite:18] |
| 价格 | Product + Price List[cite:1] | Product/Price List（S/4 同步）[cite:9] | Products `0-7`[cite:10] | Products / Price Books[cite:18] |
| 自定义 | Dataverse 自定义表[cite:3] | 扩展字段（未核验） | Custom objects（Enterprise）[cite:10] | Custom Modules[cite:17] |

### 3.2 关键归属判断

| 判断 | 证据 | 对 spec 的含义 |
|---|---|---|
| 报价属于 CRM | 四家全部在 CRM 内建 Quote[cite:1][cite:8][cite:11][cite:18] | `crm_quotes` 维持 |
| 订单可以「在 CRM 有实体、事实源在 ERP」 | D365 有 Order 表但 dual-write 下由 SCM 履约[cite:2]；SAP 订单在 S/4[cite:8] | 本平台不新建订单、复用 `sales_order` 成立；但需明确 CRM 不维护履约状态 |
| 发票在企业级应归 ERP | D365 dual-write 把「创建发票」移回 SCM，CRM 页面只读[cite:2]；SAP 发票在 S/4[cite:9] | 维持复用 `customer_invoice`，CRM 只读 |
| 回款/收款不是 CRM 标准对象 | D365/SAP/Zoho CRM 均无；HubSpot Payments 是电商收款[cite:10] | `crm_collections` 只能做「登记」，不能做「核销」 |
| 合同在 CRM 中普遍缺失 | D365/HubSpot/Zoho 无合同模块；SAP 合同在 S/4[cite:9] | `contract` 只做商务承诺，履约合同留在 ERP |

---

## 4. 三条核心流程

### 4.1 线索资格化 / 转化

**Dynamics 365（官方）**：
- 资格化（Qualify）一次动作创建 **Account + Contact + Opportunity**；
- 创建前检查重复账户/联系人，弹窗二选一：**选择已有记录** 或 **继续新建**；
- 若启用重复检测规则，**存在重复线索时直接不允许资格化**[cite:5]。

**HubSpot**：Leads 是独立对象 `0-136`，与 Contacts 分离，通过生命周期阶段与联系人衔接[cite:10]。
**Zoho**：Leads 是标准模块，转化后进入 Accounts/Contacts/Deals[cite:16][cite:18]。

**[建议] 对 `crm_lead` 的修订**：
1. 增加「转为已有客户」路径，不能只支持新建；
2. 转化动作必须幂等：同一线索重复点击只产生一组结果（用 `converted_*` 非空即锁定）；
3. 查重前置到「创建线索」与「转化」两个时点；
4. 转化后线索状态锁定，只允许查看，不允许改回未转化（需要重开则走新线索）。

### 4.2 商机阶段：能否回退

| 产品 | 模型 | 回退规则 | 终态 |
|---|---|---|---|
| Dynamics 365 | `statecode`（Open/Won/Lost）+ `statuscode` + BPF stage[cite:4] | BPF 只允许移动到**上一阶段或下一阶段**，禁止跳阶[cite:6] | Won/Lost 后记录只读，须 **reactivate** 才能编辑[cite:4] |
| HubSpot | Pipeline + Stage 单层[cite:10] | 阶段是属性，默认可直接改（未核验是否有回退限制） | 无强制只读（未核验） |
| Zoho | Deals 的 Stage 字段 + 销售流程（未核验） | 属性可改，通常靠布局规则约束 | 赢单/输单后靠规则限制（未核验） |
| SAP | Guided Selling + 阶段（产品页）[cite:7] | 由引导式销售流程约束（未核验） | 未核验 |

**[建议] 商机状态机规则（替代 spec 现有单句「status + stage」）**：

```text
status: open → won / lost / abandoned
stage : qualify → develop → propose → negotiate → close
规则：
1) stage 只能前进一格或回退一格，禁止跳阶（对齐 D365 BPF）[cite:6]
2) 回退需要权限 crm_opportunity:regress_stage + 必填原因 + 写审计
3) status 进入 won/lost 后，stage/金额/预计成交日只读；重开必须走 reopen 动作并留痕
4) 赢单转订单/合同时，由显式动作关闭商机（D365 允许转化后选择关闭商机）[cite:1]
5) 禁止由订单/合同状态「隐式回写」商机；只允许显式动作触发
```

> 结论：**双字段合理，保留**；需要补的是「回退权限 + 终态锁定 + 重开动作」，而不是把两个字段合并。

### 4.3 报价 → 订单 → 发票

| 产品 | 报价生命周期 | 转订单 | 发票 |
|---|---|---|---|
| Dynamics 365 | 草稿 → 激活（已呈交客户）→ 关闭（转订单或未成交）；可修订版本；关闭时生成 Quote Close 活动[cite:1] | 报价转订单时可选择**保持商机打开或关闭商机**；订单履约后关闭并置 fulfilled[cite:1] | 订单开票生成 Invoice；dual-write 下改由 SCM 创建并同步，CRM 只读[cite:2] |
| SAP Sales Cloud | 报价审批后生成后续订单[cite:8] | 在 **S/4HANA 创建销售订单**，订单号回写 CRM 作为外部 ID[cite:8]；订单状态回读[cite:9] | 发票、信用敞口、销售合同由 S/4 实时提供[cite:9] |
| HubSpot | Quote 是给买方的定价信息，可关联 Contact/Company/Deal/Line item[cite:11] | 无 B2B 销售订单；Orders 是电商购买[cite:10] | Invoice 可直接生成并向买方收款，Payment 挂在发票/支付链接上[cite:10][cite:12] |
| Zoho | 报价一键转 Sales Order 或 Invoice[cite:21] | CRM 内置 Sales Orders[cite:18] | CRM 内置 Invoices；财务在 Zoho Books |

**[建议] 报价状态机对齐 D365**：

| 当前 spec | 建议 |
|---|---|
| `quote_no, version_no, status` | 保留，但 status 明确为 `draft / active / closed_won / closed_lost / superseded` |
| 多版本靠 version_no | 增加版本链：新版本生成时旧版本置 `superseded`，并记录 `supersedes_id` |
| 无关闭活动 | 关闭报价时写一条 `crm_activities(type='quote_close')`，与 D365 Quote Close 对齐[cite:1] |
| 无「转订单」痕迹 | 转订单时记录 `converted_order_id`（指向 `sales_order`），并保留报价只读 |

---

## 5. 权限模型对照

| 层 | Dynamics 365 | HubSpot | Zoho | 本平台映射 |
|---|---|---|---|---|
| 对象/功能权限 | Security Role = 权限集合，可多角色叠加[cite:3] | Permission Set + 用户类型（Super Admin/Admin/User）[cite:13] | Profile（简档）+ Role（角色）[cite:20] | `{bo}:{action}` 权限码 |
| 记录归属 | Organization-owned 或 User/Team-owned[cite:3] | 记录有 Owner 属性[cite:14] | 记录默认私有，归属人 + 上级可见[cite:19] | `owner_user_id` + `org_id` |
| 数据范围 | User / Business Unit / Parent-Child BU / Organization 四档[cite:3] | Owned only / Team only / Everything 三档[cite:14] | 数据共享规则按角色/组扩展[cite:19] | `self / department / department_tree / organization` |
| 字段级 | Field Security Profile，组织级生效[cite:3] | 字段级权限（未逐条核验） | Field Level Security[cite:20] | `field_permission_checker` |
| 团队/共享 | Owner Team / Access Team / 手动共享[cite:3] | Teams + 记录共享（未核验） | 组 + 共享规则[cite:19] | 暂不需要，保持四档 |

**结论**：四档数据权限不是我们发明的，D365 的四个 access level 与之一一对应；HubSpot 只是把 `department_tree` 省略成三档。**维持四档**。团队共享属于「例外机制」，本平台第一阶段不引入，避免权限模型复杂化。

---

## 6. 回款 / 收款是否属于 CRM

| 产品 | 是否有回款对象 | 实际归属 |
|---|---|---|
| Dynamics 365 Sales | 无 | 应收账款、收款核销在 Finance（F&O） |
| SAP Sales Cloud | 无 | 应收在 S/4HANA AR；CRM 只展示信用敞口[cite:9] |
| HubSpot | 有 Payments `0-101` | 电商场景的收款记录，不是 AR 核销[cite:10] |
| Zoho CRM | 无 | 收款/总账在 Zoho Books |
| 国内厂商（销售易/纷享等） | 有回款对象 | 与中国企业「回款考核」管理习惯相关（见 `research-cn-crm-2026-12-04.md`） |

**[建议] 修订**：
1. `crm_collection_plans`（回款计划）保留：它是销售承诺的一部分，属于 CRM。
2. `crm_collections` 从「登记 + 核销」降级为「**到账登记**」：只记录日期、金额、流水号、对应合同/订单，不做发票匹配、不做账龄、不做坏账。
3. 核销结果由财务系统回写为只读字段（`finance_settled_amount` / `finance_settle_status`），CRM 不产生核销凭证。
4. 若财务系统短期无法回写，CRM 只显示「已登记未核销」，不得自行判定「已核销」。

---

## 7. 元数据与低代码配置能力

| 产品 | 配置对象 | 扩展方式 | 天花板 | 风险 |
|---|---|---|---|---|
| Dynamics 365 | 表、列、窗体、视图、BPF、安全角色均为元数据，装入 Solution 做 ALM[cite:3] | Power Apps 低代码 + 插件/自定义 API | 很高 | 自定义表膨胀、Solution 分层冲突 |
| SAP Sales Cloud | 标准对象 + 关键用户扩展（未核验） | SAP Build / BTP 扩展（未核验） | 高 | 升级兼容性、需要 BTP 技能 |
| HubSpot | 属性、Pipeline、自定义对象（Enterprise）[cite:10] | 工作流 + 自定义对象 + API | 中 | 自定义对象仅企业版；报表受对象限制 |
| Zoho | 模块、字段、布局、自定义模块[cite:17] | 工作流 + Deluge 脚本 | 中 | 脚本可维护性差、跨模块事务弱 |
| 本平台 | YAML `meta/schemas/*.yaml` + `ui_view_config` + `menu.yaml` | 只改配置，不写 Vue 页面 | 中高（受关系原语限制） | 需限制自定义对象数量与命名 |

**[建议]**：我们的 YAML 元数据路线与 D365 的「表即元数据」最接近，但要加两条护栏：
1. **自定义对象配额**：CRM 域新增对象不超过 7 个（本 spec 已定），后续扩展优先加字段不加对象；
2. **命名前缀强制** `crm_`，避免与 `receipt`（收货单）等既有表语义冲突。

---

## 8. AI / Agent 能力（只记录可核验的定位）

| 产品 | AI 形态 | 依据 |
|---|---|---|
| Dynamics 365 Sales | Copilot（本次未核验具体能力） | — |
| SAP Sales Cloud | Joule copilot + 自治 Agent，覆盖线索资格化、商机管理、会议准备、报价创建、管道风险分析[cite:7] | 官方产品页 |
| HubSpot | Breeze Assistant（Copilot）+ Breeze Agents（自治），Fall 2026 发布[cite:15] | 官方新闻 |
| Zoho | Zia + Zia Agents（厂商声明，未独立验证） | 厂商页面 |

**[建议]**：AI 不进 P0–P2。等 CRM 对象、权限、审计稳定后，再以「只读建议 + 人工确认」的方式接入（例如商机风险提示、跟进摘要），不直接让 Agent 写业务单据。

---

## 9. 对 `spec-crm-platform-2026-12-04.md` 的修订建议

### 9.1 维持（已被外部样本验证）

| 编号 | spec 条目 | 验证来源 |
|---|---|---|
| M1 | 复用 `party` + `customer_account`，不新建客户表 | D365 区分 Sales Account 与 Financial Account[cite:1][cite:9] |
| M2 | 7 个新对象的最小集 | 四家标准对象均围绕 Lead/Account/Contact/Opportunity/Quote/Activity/Case[cite:10][cite:18] |
| M3 | 关系原语仅 `reference` / `parent_child` | 与 D365 的 lookup / 主从、HubSpot association 同构[cite:10] |
| M4 | 数据权限四档 | 与 D365 四个 access level 一一对应[cite:3] |
| M5 | 活动多态 `related_object_type/id` | 与 D365 activity 的 regarding 多态一致[cite:1] |
| M6 | 报价多版本 + 唯一有效版本 | D365 报价可修订、激活、关闭[cite:1] |
| M7 | 发票复用 `customer_invoice`，CRM 不建发票 | D365 dual-write 下发票在 SCM 创建、CRM 只读[cite:2] |

### 9.2 修改（需要改 spec 正文）

| 编号 | 原条目 | 修订为 | 理由 |
|---|---|---|---|
| C1 | `crm_collections` = 登记 + 核销 | **只做到账登记**；核销/账龄/坏账在财务；核销字段只读回写 | D365/SAP/Zoho 均无回款对象；HubSpot Payments 非 AR[cite:10] |
| C2 | `contract` 复用为销售合同 | 明确 `contract` **只到生效/终止**，不承载履约、发货、开票；与 `sales_contract` 仅用 `contract_link` 追踪，禁止字段同步 | D365/HubSpot/Zoho 无合同模块；SAP 合同在 S/4[cite:9] |
| C3 | 商机 `status + stage` 双字段 | 保留，但补：单步回退（权限+原因+审计）、终态只读、显式 reopen、显式关闭 | D365 BPF 只允许相邻阶段，Won/Lost 只读需 reactivate[cite:4][cite:6] |
| C4 | 报价状态 `draft/active/closed` | 增加 `superseded` 与 `supersedes_id`；关闭写 `quote_close` 活动；转订单记录 `converted_order_id` | 对齐 D365 Quote Close 与版本链[cite:1] |
| C5 | 线索转化只写 `converted_*` | 增加「转已有客户」路径 + 转化幂等 + 转化后锁定；查重前置 | D365 资格化支持选已有账户，重复线索可阻断转化[cite:5] |
| C6 | 订单「不新建，复用 `sales_order`」 | 维持不新建，但增加约束：CRM **只读**订单履约状态；`sales_order` 的金额/状态以 ERP 为事实源 | D365 Order 表存在但履约在 SCM；SAP 订单在 S/4[cite:2][cite:8] |

### 9.3 新增（spec 未覆盖）

| 编号 | 新增项 | 说明 |
|---|---|---|
| N1 | 查重规则 | 线索/客户/联系人：统一社会信用代码 + 名称 + 手机/邮箱；创建与转化两个时点触发 |
| N2 | 阶段回退审计 | 商机 stage 变更写历史（或 `crm_activities(type='stage_change')`），含 from/to/原因/操作人 |
| N3 | 权限码补充 | `crm_opportunity:regress_stage`、`crm_quote:revise`、`crm_lead:convert`、`crm_collection:register`（不含 settle） |
| N4 | 报价版本链字段 | `supersedes_id`、`superseded_by_id` |
| N5 | 转化动作记录 | `conversion_mode`（create_new / attach_existing）+ 转化时间/操作人 |
| N6 | 回款财务回写字段 | `finance_settled_amount`、`finance_settle_status`（只读） |

### 9.4 不建议照抄

| 不抄的项 | 原因 |
|---|---|
| D365 的 Order / Invoice 实体 | 本平台已有 `sales_order` / `customer_invoice`，再建一套会造成双事实源 |
| HubSpot 的 Orders | 语义是电商购买记录，不是 B2B 销售订单[cite:10] |
| Zoho 把 Purchase Orders 放进 CRM | 采购不属于 CRM 域[cite:18] |
| D365 的多层 BPF | 平台只有一层状态机；多层会显著增加实现复杂度 |
| HubSpot 的单层 stage | 缺少终态锁定与回退控制，不适合需要审计的 B2B 场景 |

### 9.5 三个【待定】的结论

| 待定项 | 结论 | 依据 |
|---|---|---|
| ① `contract` vs `sales_contract` 边界 | **维持双对象**，但把 `contract` 收紧为「商务合同（只到生效/终止）」，`sales_contract` 为「履约合同」，用 `contract_link(link_role='fulfillment')` 1:1 追踪，禁止字段同步 | 国际产品普遍不在 CRM 建履约合同[cite:9] |
| ② 回款是否属 CRM | **属于 CRM 的只有「计划 + 到账登记」**，核销不属 CRM | D365/SAP/Zoho 均无回款对象[cite:10] |
| ③ 商机 status × stage 双字段 | **合理，保留**；补单步回退、终态锁定、显式重开三条规则 | D365 state/status/BPF 三层并用，Won/Lost 只读[cite:4][cite:6] |

---

## 10. 资料缺口（必须诚实标注）

1. **SAP Sales Cloud 的对象级帮助文档本次未抓到**（`help.sap.com` 返回空）。第 3 节 SAP 列的对象名来自产品页与集成商资料，`[第三方]` 部分未获厂商确认；权限模型、V2 扩展能力均为 `[未核验]`。
2. **Dynamics 365 的 Copilot 具体能力**本次未核验，仅列为厂商定位。
3. **HubSpot 的 stage 回退限制**未核验；本文只说「属性可改」，不据此断言允许回退。
4. **Zoho 的 Zia Agents** 为厂商声明，未独立验证。
5. Dynamics 365 订单在 dual-write 下的主数据方向，本文只确认了「发票在 SCM 创建并同步回 CRM」这一条官方事实；订单方向的细节未展开。

---

## 11. 来源

| 编号 | 来源 | URL | 类型 |
|---|---|---|---|
| 1 | Microsoft Learn — Quote, order, and invoice tables（2026-05-01 更新） | https://learn.microsoft.com/en-us/dynamics365/sales/developer/quote-order-invoice-entities | 官方 |
| 2 | Microsoft Learn — Prospect-to-cash in dual-write | https://learn.microsoft.com/en-ca/dynamics365/fin-ops-core/fin-ops/data-entities/dual-write-prospect-to-cash | 官方 |
| 3 | Microsoft Learn — Secure customer engagement apps | https://learn.microsoft.com/en-gb/dynamics365/guidance/implementation-guide/security-strategy-product-ce | 官方 |
| 4 | Microsoft Learn — Opportunity table/entity reference | https://learn.microsoft.com/en-us/dynamics365/developer/reference/entities/opportunity | 官方 |
| 5 | Microsoft Learn — Lead management FAQs | https://learn.microsoft.com/en-us/dynamics365/sales/faq-lead | 官方 |
| 6 | Microsoft Learn — Work with business process flows using code（stage navigation） | https://learn.microsoft.com/en-us/dynamics365/customerengagement/on-premises/developer/model-business-process-flows | 官方 |
| 7 | SAP — SAP Sales Cloud 产品页 | https://www.sap.com/products/crm/sales-cloud.html | 官方 |
| 8 | Spadoom — Sales Cloud V2 Sales Orders to S/4HANA Public Cloud | https://www.spadoom.com/en/blog/sales-cloud-v2-sales-order-s4hana-public-cloud/ | 第三方 |
| 9 | Spadoom — Sales Cloud V2 + S/4HANA Integration Architecture | https://www.spadoom.com/en/blog/sap-sales-cloud-v2-s4hana-public-cloud-integration-architecture/ | 第三方 |
| 10 | HubSpot — Understanding the CRM APIs（对象与 type ID） | https://developers.hubspot.com/docs/guides/crm/understanding-the-crm | 官方 |
| 11 | HubSpot — Quotes API | https://developers.hubspot.com/docs/api-reference/latest/crm/objects/quotes/guide | 官方 |
| 12 | HubSpot — Invoice object definition | https://developers.hubspot.com/docs/api-reference/latest/crm/objects/invoices/object-definition | 官方 |
| 13 | HubSpot — User permissions 产品页 | https://www.hubspot.com/products/user-permissions | 官方 |
| 14 | HubSpot Blog — Granting user permissions（Owned/Team/Everything） | https://blog.hubspot.com/customers/user-role-permissions | 官方博客 |
| 15 | HubSpot — Fall 2026 Spotlight（Breeze） | https://www.hubspot.com/company-news/fall-26-spotlight | 官方 |
| 16 | Zoho — Understand your CRM Account（Modules） | https://help.zoho.com/portal/en/kb/crm/getting-started/introduction-to-zoho-crm/articles/understand-crm-account | 官方 |
| 17 | Zoho — Creating Custom Modules | https://help.zoho.com/portal/en/kb/crm/customize-crm-account/customizing-modules/articles/customize-modules | 官方 |
| 18 | Zoho — Get Records API（标准模块清单） | https://www.zoho.com/crm/developer/docs/api/v2/get-records.html | 官方 |
| 19 | Zoho — Setting up Data Sharing Rules | https://help.zoho.com/portal/en/kb/crm/security-control/manage-data-sharing/articles/data-sharing-rules | 官方 |
| 20 | Zoho — 基于角色的安全性（角色/简档/字段级） | https://www.zoho.com.cn/crm/role-based-security.html | 官方 |
| 21 | Zoho — Understand CRM Account（旧版：报价一键转订单/发票） | https://help.zoho.com/portal/en/kb/crm-help-old/getting-started/articles/old-understand-crm-account | 官方 |