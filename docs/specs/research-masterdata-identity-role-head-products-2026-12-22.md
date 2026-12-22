# 研究：主数据身份与角色分层 —— 头部产品对标（2026-12-22）

> 状态：研究完成（输入到 MD-ID 规范细化；实现决策见待办）
> 范围：party、customer_account / vendor_account、carrier、employee / person_profile / user、resource 主体约束、party 合并解析
> 对标产品：SAP S/4HANA（Business Partner）、Oracle Fusion/EBS TCA + Supplier Management、Microsoft Dynamics 365 Finance & Operations、Workday、MDM（Informatica / IBM / Reltio 类）
> 对应规格：`docs/specs/spec-masterdata-domain-ssot-2026-12-22.md` §2.1 MD-ID、§7 CO-1/CO-2/CO-3/CO-7

---

## 0. 研究结论摘要

1. **头部产品的共同底座几乎一致：身份（Identity）与角色/账户（Role / Account）分层。**
   - identity 层只保存“是谁”及跨角色共享属性；
   - role/account 层保存“以什么身份参与业务”及场景属性（销售区域、采购组织、结算条款、联系方式角色等）；
   - 同一自然人或组织可以同时是客户、供应商、承运商、员工、联系人，且**不应复制多份姓名/证件**。
2. **客户与供应商账户不是身份，而是业务关系账户。**
   - Oracle 明确区分 Party（身份）→ Party Usage/Role（用途）→ Customer Account（业务关系条款）；
   - SAP 以 Business Partner 为唯一对象，Customer/Vendor 是 BP Role（FLCU00/FLCU01、FLVN00/FLVN01），角色数据按公司代码/销售组织/采购组织挂接；
   - D365 F&O 以 `DirPartyTable` 为 Party 核心，客户/供应商/员工/联系人都是 Party 角色记录，同一 Party 可拥有多角色。
3. **员工 / 人员档案 / 系统用户是三个不同概念，不应合成一个对象，也不应复制身份字段。**
   - D365 F&O：Worker 是 Party 的 Worker 角色记录，User 是安全账号，两者通过 Person 关联（实现上常见 `DirPersonUser` 桥接 `HcmWorker.Person` 与 `UserInfo.Id`）；
   - Workday：Person 的 Universal ID 跨角色保持不变，Worker 是员工/外包人员的统一工作对象，Supplier 与 Customer 是独立管理域；系统账号与人员档案分开；
   - 共同模式：`Party/Person`（身份）→ `Worker/Employee`（任职角色）→ `User`（系统账号）三者是显式关系，不是字段覆盖/互相替代。
4. **Resource 是“可排程资源角色”，不是新的身份主体。**
   - D365 F&O 的 Operations Resource 明确是 machine/tool/worker/facility/vendor/location 等可执行活动的资源类型；Vendor Resource 需关联 Vendor Account，Human Resource 关联 Worker；
   - D365 CE 的 Resource 是 User 或 Facility/Equipment，并带独立 Calendar/Site；
   - 结论：Resource 应保存产能/日历/技能等角色属性，并通过 `resource_kind` + 唯一主体关系指向 Employee / Equipment / Vendor Account / Location 等 canonical 主体，不应再存一份人员/设备信息。
5. **Party 合并必须是一等治理流程，且核心合并必须覆盖角色与交易重定向。**
   - D365 F&O：合并 Party 时把角色分配、交易、地址、联系人均重定向到存活 Party；被合并 Party 标记 inactive 并保留审计历史；跨法人多个 Vendor Account 可共享同一 Party 并在确认重复后合并 party ID；
   - Oracle：TCA Party Merge 只合并 Party 数据，Supplier 实体还有额外信息与采购订单/发票等交易，因此不能把 TCA merge 当成完整 Supplier 合并；需要分域处理；
   - MDM 产品：匹配/疑似重复 → 人工 steward 审核 → 属性级 survivorship（按来源/字段选择）→ 审计/回滚或不可逆策略。
   - 结论：`party.merged_into_party_id` 一个字段远远不够，需要 alias/redirect + 角色重定向 + 交易归属策略 + 写入拦截 + 审计/回滚约定。

---

## 1. 逐产品对象模型拆解

### 1.1 SAP S/4HANA：Business Partner（BP）+ Role

**模型要点**

- BP 是集中主记录，分类为 Person / Organization / Group；一个 BP 可作为客户、供应商、员工、银行、经纪人等多角色。
- Customer / Vendor 不再是独立身份对象，而是 BP 的角色：
  - `000000` Business Partner General：客户端层通用数据；
  - `FLCU00` FI Customer / `FLCU01` SD Customer；
  - `FLVN00` FI Vendor / `FLVN01` MM Vendor；
  - Employee 同样通过 BP 相关角色/关系接入。
- 角色数据按组织维度分层：FI 角色挂公司代码（LFB1/KNB1），销售角色挂销售组织，采购角色挂采购组织；角色视图是业务上下文数据，不复制 BP 身份。
- 旧客户/供应商表（KNA1/LFA1 等）通过 CVI（Customer-Vendor Integration）同步到 BP；迁移/合并时要求地址等关键字段严格一致，否则同步/合并会被拒绝。
- BP Relationships 表达联系人/员工/共享关系等主体间关系；Contact Person 是关联到组织 BP 的人员，同时自身也是可独立存在的 BP。

**对本项目的启示**

- 身份唯一：`party` 承担 SAP BP General 的职责；`customer_account` / `vendor_account` 是角色/账户视图，不应保存独立 name/code。
- 角色数据带组织上下文（公司代码/销售组织/采购组织）应在账户/角色层，不下沉到 party。
- 角色间关系（如 supplier 与 employee 共享同一 party、联系人可独立成 party）应由关系表/party_relation 表达，不应复制。
- CVI 的教训：**多表并存期必须有强一致性 gate**；合并/同步前关键字段必须一致，不能靠“后写覆盖”。

### 1.2 Oracle Fusion/EBS：TCA Party → Usage/Role → Account / Supplier

**模型要点**

- TCA 核心对象：
  - `Party`：Person / Organization / Group 身份；`HZ_PARTIES` 只存 identity 数据，不存角色专属/交易数据；
  - `Party Usage` / Party Role：party 的用途/角色（customer、supplier、prospect 等）；
  - `Party Site`：party 使用的地址/站点；
  - `Customer Account`：party 与其他 party 的业务关系属性（条款、开票/收款设置等），不是新身份；
  - `Supplier`：Supplier Management 建立在 TCA 之上，supplier 也是 party，但 supplier 实体会叠加供应商专属数据、站点、采购交易等扩展。
- 地址/站点：party 可挂多个 site（账单、收货、开票等用途），location 通过 party site 与 party 关联。
- 合并：TCA 提供 party 重复识别与 merge 框架；但 Oracle 文档明确提醒 **TCA party merge 只合并 party 关联数据，supplier 还有额外实体信息与交易（PO/Invoice 等）**，因此供应商合并需要额外的供应商域处理。

**对本项目的启示**

- 我们的 `party` 对应 `HZ_PARTIES` 身份层，但当前 `customer_account/vendor_account` 的 `name`、未声明的 `relation_id` 违反“identity only”原则。
- `customer_account` 应定义为一个业务关系/账户角色（可绑定 party + 条款/税务/付款/价目表等账户属性）；`vendor_account` 同理。
- 供应商/承运商扩展数据在角色/账户层，不应回写 party 身份。
- 合并设计必须明确“party core merge ≠ supplier/customer account merge”；账户余额、信用、交易、站点要按域处理，不能承诺一个按钮全合并。

### 1.3 Microsoft Dynamics 365 F&O：Party 超类型 + Role + Global Address Book

**模型要点**

- `DirPartyTable` 是通用 Party（person/organization 超类型）；子类型 `DirPerson` / `DirOrganization` 存类型专属属性，公共字段来自 `DirPartyTable`。
- Party 可扮演多个角色：Worker、Customer、Vendor、Contact 等，角色由环境和目的决定。
- Global Address Book（GAB）：集中管理 party 名称、语言、联系人、地址；改一处，所有使用处生效。
- Party 关系：联系人作为 person party 通过角色挂到组织 party；Worker party 挂 HR Worker 记录；同一 Person 可以是某组织联系人，也可以在其他组织成为供应商联系人/员工。
- Worker 与 User 是两对象：
  - Worker 关联 Person（Party 的 person 超类型）及 HR 雇佣记录；
  - User 是登录/安全账号；
  - 两者通过 Person 桥接（常见 `DirPersonUser`：Worker.Person = DirPersonUser.PersonParty，DirPersonUser.User = UserInfo.Id）。
- 跨法人 Vendor：同一供应商可在多个法人下建独立 Vendor Account，但共享同一个 Party；确认重复后可合并 party ID。
- Merge：
  - 选择存活记录，合并其他 Party 信息；
  - 角色分配迁移到存活 Party，交易、地址、联系人重定向；
  - 被合并 Party 标记 inactive 并保留审计历史；
  - 存在不能合并的场景（业务约束/关联关系），且 merge 通常难以撤销，需谨慎。

**对本项目的启示**

- `party` + 类型扩展（person_profile 承担 person 扩展，org/org_unit 承担 organization 扩展）+ role/account 模型与我们的方向一致。
- `employee` 的 `name` 应是 party/person 的投影，不应独立写；`user` 与 `employee` 应通过明确桥接关系，不应在 employee 里直接持有可写身份字段。
- 合并需要：角色迁移、交易/地址/联系人重定向、tombstone + audit、源记录 inactive；不能只写 `merged_into_party_id` 而不改查询路径。

### 1.4 Workday：Person / Worker / Supplier / Customer 分域

**模型要点**

- Workday HCM 以 `Worker` 为核心业务对象，涵盖 Employee 与 Contingent Worker；Worker 上导航到职位、薪酬、福利等。
- Person 具有跨角色稳定的 Universal ID；一个 person 可以拥有不同角色，但身份标识不因角色变化而改变。
- Workday 存在 “Worker with Account Only” 等类型，说明“有系统账号”与“有雇佣/任职记录”可分离。
- Supplier 由 Supplier Management 独立管理；Customer Accounts 由财务域管理，支持把 Workers 分配给 Customer 并赋予角色（客户团队联系人）。
- 结论：员工/外包人员、供应商、客户不是一张大表的简单 flag，而是不同管理域，但共享人员身份时应保持 Person ID 不漂移。

**对本项目的启示**

- `party/person_profile` 可承担 Workday Person 的“跨角色稳定身份”语义；
- `employee` 可承担 Worker 角色（正式员工/外包/临时工可由 employment_type 区分）；
- 供应商/客户账户与员工是不同域，允许同 party 多角色，但关系要显式；
- User 账号独立存在，允许 account-only/服务账号，但应绑定 party（或明确的非人类 principal 类型）。

### 1.5 MDM 产品：Match / Merge / Survivorship

**模型要点**

- Informatica / IBM MDM 等多域 MDM 强调：
  - 匹配/疑似重复（suspect duplicate）先进入审核流程，不直接覆盖；
  - 合并时按字段/来源配置 survivorship（黄金记录来源规则）；
  - 合并操作要有 steward 审批、审计与可追溯（部分产品支持 unmerge/lineage）；
  - 黄金记录与源系统记录是“跨系统实体解析”，不是简单重命名主键。

**对本项目的启示**

- Party 合并接口应区分“匹配建议”和“实际合并”；合并前展示影响面（角色数、交易数、地址、用户、资源）；
- 采用字段级 survivorship：例如法定名称以 party/注册源为准，地址按来源/验证级别，联系方式按最新验证；
- 记录 merge operation log（who/when/from/to/redirected counts），支持回滚/重放（至少在合并后的核算/审计要求内）。

---

## 2. 横向对比表

| 维度 | SAP S/4HANA | Oracle TCA / Supplier | Dynamics 365 F&O | Workday | 我们的目标 |
|---|---|---|---|---|---|
| 身份 canonical | Business Partner | Party (`HZ_PARTIES`) | `DirPartyTable` + DirPerson/DirOrganization | Person（Universal ID）+ Worker | `party`（person_profile 为自然人扩展） |
| 客户/供应商 | BP Role（FLCU/FLVN 系列，带销售/采购/公司代码上下文） | Party Usage + Customer Account；Supplier 为 TCA 上扩展实体 | Customer/Vendor 角色记录，可多法人 | Customer Accounts 独立财务域 | `customer_account` / `vendor_account` 角色账户，强制 party 关系 |
| 承运商 | BP + 角色/组织上下文 | Supplier/TCA 角色 + 模块扩展 | Vendor/角色记录 | 业务域对象 | `carrier` 角色，party_id 唯一主体，不复制 code/name |
| 员工/人员 | BP 员工角色 + 用户关联 | Person Party + HCM Employee | Worker Party + DirPersonUser + UserInfo | Worker + Person Universal ID + 账号 | `party → person_profile → employee`；`user` 独立绑定 party |
| Resource | 工作中心/能力/资源（制造/项目） | 项目/制造资源模型 | Operations Resource（Worker/Equipment/Vendor/Location 等） | Worker/供应商等资源通过组织或业务对象调度 | `resource` 为可排程角色，resource_kind + 单主体约束 |
| 重复合并 | BP 去重 + CVI 同步/合并约束 | TCA Party Merge + Supplier 独立处理 | Party merge：角色/交易/地址/联系人重定向，inactive+audit | 业务域内合并/变更流程 | party merge：alias + 全角色重定向 + 事务归属策略 + 写入拦截 + 审计 |
| 关键教训 | 角色上下文挂接，不复制身份；多表一致性需 gate | account ≠ party；merge 分域处理 | Party 超类型 + 角色 + 明确 User 桥接 | Person ID 跨角色稳定；Supplier/Customer/Worker 分域 | 与上述对齐，并补我们缺的关系声明/约束 |

---

## 3. 针对 MD-ID 规范的细化建议

### 3.1 身份层（party）

- `party` 仅保存：party_type、canonical code/name、状态、合并指向、组织归属等跨角色属性；
- 名称/编号只允许一个 canonical 写入入口（party 服务）；角色读模型通过关联查询/缓存投影；
- `party_type` 与子类型：person 走 `person_profile` 扩展，organization 走 `org`/`org_unit`/外部组织扩展（与 OD 规格对齐）；
- party 合并：
  - 引入 `party_merge_operation`（或等价审计对象）：source_party_id, target_party_id, status, executed_by, executed_at, affected_counts, rollback_token/evidence；
  - 合并后 source 标记 inactive，`merged_into_party_id = target`；
  - 所有读取接口统一解析 alias（helper `resolve_party(party_id)`）；所有写入接口拒绝向 source 写入；
  - 角色/账户关系、联系方式、用户、资源引用、交易归属逐域定义 redirect 策略，不允许“只改 party 表其余不管”。

### 3.2 角色/账户层（customer_account / vendor_account / carrier）

- 必选：`party_id`（或经 `party_relation` 可解析到唯一 party 的关系），并加唯一/索引约束（按租户、账户类型/组织上下文定义唯一键）；
- 禁止：角色对象复制 `name` / `code` 作为可独立修改真源；如需列表/搜索性能缓存，必须：
  - 标注 `snapshot_source: party.name` 或只读投影字段；
  - 在 party 名称变更时由同事务/事件同步，不接受人工独立编辑；
  - `vendor_account` / `customer_account` 的 `relation_id` 必须变成显式关系（推荐直接 `party_id` + 可选 `party_relation_id`；若一个 account 对应多 party，需拆成账户-参与方关系表）。
- `carrier`：承运商角色属性（运输能力/默认币种/时区/网络引用）；`party_id` 唯一关系，去掉或投影 `code/name`。
- 站点/地址：客户/供应商地址经 account site/party site 角色关联 `address`，不要把地址字符串直接复制进 account。

### 3.3 人员与系统账号（person_profile / employee / user）

目标链（推荐）：

```text
party (identity)
  └─ person_profile (1:1 natural-person extension, party_id unique)
       └─ employee (employment/worker role, person_profile_id required)
user (security principal, party_id required) ← optional employee.user_id / 或 userId 桥接
```

规则：
- `employee.name` 只能是 party.name 的显示快照（只读/派生），不能独立更新；
- `user` 与 `employee` 分离：没有员工记录的账号（服务账号、外部 collaborator）应能存在，但必须绑定 party 或标记为 system principal；
- 账号绑定关系允许多账号绑定同一 party（SSO/迁移/临时账号），但要有主账号/状态管理，并在 party merge 时迁移/禁用源 party 的账号；
- `project.manager_user_id` 语义保持系统负责人；若需要业务负责人字段，应单独定义指向 employee/position 的关系并写清语义（与 OD 的 org_role_assignment 不冲突）。

### 3.4 Resource 主体约束

`resource` 是“可排程角色/产能对象”，不是身份主体；候选模型：

| resource_kind | 唯一主体关系 | 备注 |
|---|---|---|
| employee | `employee_id -> employee` | 人员资源 |
| equipment | `equipment_id -> equipment` | 设备/资产资源 |
| vendor | `vendor_account_id -> vendor_account` | 外协/外包，采购侧关联 |
| location | `location_id -> location` | 场地/工位/仓库资源 |
| facility/area | `location_id`（带目标类型约束） | 与 location 合并还是分角色需定 |
| external_worker | `party_id` 或 `external_worker_id` 明确唯一模型 | 禁止与 employee 双填 |

- 一行 resource 必须由 `resource_kind` 决定且仅允许对应单一主体字段非空（数据库 CHECK 或服务层强校验 + 迁移校验）；
- 原有 `party_id/person_ref/external_worker_id/transport_equipment_group_id` 作为历史兼容字段逐项收敛，未确认前需登记关系声明与约束；
- 产能、日历、技能等保留在 resource 角色上，不回写 employee/equipment。

### 3.5 Party 合并解析（推荐状态机与重定向矩阵）

```text
detected(suspect duplicate)
  → proposed(merge plan + affected counts)
  → approved
  → executed(alias + roles/addresses/contacts/accounts redirected, source inactive, audit)
  → rolled_back (若产品/审计要求支持；否则标记 irreversible + 备份证据)
```

重定向矩阵（至少覆盖）：

| 引用类型 | 合并动作 | 约束 |
|---|---|---|
| party_role / account / carrier | 指向 survivor；保留角色/账户历史与业务键；重复角色合并策略按域确认 | account 条款/余额不可机械合并，需域服务审批 |
| person_profile / employee | person_profile 合并或指向 survivor；employee 网关解析 party | employee 历史雇佣记录保留 |
| user | 保留唯一主账号或将 source 账号停用并映射 audit | 禁止直接删除登录审计 |
| resource | 主体引用迁移到 survivor 对应 employee/vendor | 与 resource_kind 一致 |
| party_relation / party_address | 合并重复关系，按唯一键去重 | 记录合并前后快照 |
| 交易（订单/发票/合同等） | 按域策略保留原记录并重定向查询/余额汇总，不修改历史凭证号 | 先定义财务/审计规则 |

- 必须提供 `resolve_party_id` 统一解析；所有查询/写入通过 helper，不允许各模块自行判断 `merged_into_party_id`。
- 合并前检测阻塞：存在冲突角色/多法人账户/未结算交易/重复主账号等应阻断并给出原因。
- 合并操作写审计事件（复用通用审计/事件模型），保留可重放证据。

---

## 4. 更新的开放决策建议

| 决策 | 头部实践倾向 | 建议落定 |
|---|---|---|
| CO-1 customer/vendor account 主体关系 | Oracle account 是关系属性；SAP/D365 角色挂 party | 直接 `party_id` 必填 + 可选 `party_relation_id`；`relation_id` 语义明确为 party_relation 或废弃 |
| CO-2 人/账号链 | D365/Workday 均拆 Person/Worker/User | `party → person_profile → employee`；`user.party_id` 绑定；employee 名称投影 |
| CO-3 resource 主体约束 | D365 Operations Resource 分类型关联 Worker/Equipment/Vendor/Facility | `resource_kind` + 单主体约束；禁止多主体字段并行 |
| CO-5 法人引用 | D365/OD：Party 组织 + 法人角色/视图 | 维持 OD 规格：`org` + `org_kind=legal_entity`，`org_legal_entity` 派生视图只读 |
| CO-7 合并/证据引用 | D365 merge 重定向 + Oracle 分域处理 + MDM steward | 合并必须分域重定向；证据引用只读白名单 |

---

## 5. 验收与测试建议（供 MD-ID 实施）

- **关系契约测试**：
  - customer_account/vendor_account 必须有指向 party/party_relation 的显式关系；
  - employee → person_profile → party、user → party 关系可解析；
  - carrier.party_id 关系基数合法且 name/code 标记 snapshot/移除；
  - resource_kind 与主体字段互斥约束覆盖各 kind；
- **party merge 仿真测试**：
  - 构造 party A/B，各自拥有 account、employee、user、resource、party_relation、address；
  - 执行 merge(A→B)：断言所有角色/账号/资源可解析到 B，A 不可再写入，审计记录完整，交易查询重定向符合域策略；
  - 构造阻塞场景（多法人账户余额/未结交易/冲突唯一键）断言拒绝合并并返回原因；
- **数据质量/去重**：接入名称/税号/地址相似度疑似重复清单，先审批后合并；合并前后有影响面报告。

---

## 6. 结论

- 头部产品并没有试图用一个“超级表/超级对象”解决所有身份问题，而是统一采用：
  **Party/Person 身份底座 + 角色/账户扩展 + 独立系统账号 + 可排程资源角色 + 分域 merge/redirect**。
- 我们当前最需要修的不是再加字段，而是：
  1. 让 `customer_account/vendor_account/carrier` 显式、唯一地连到 `party`，消除 name/code 双源；
  2. 固定 `party → person_profile → employee` 与 `user → party` 两条链；
  3. 把 `resource` 收敛为带 `resource_kind` 的单主体可排程角色；
  4. 把 party merge 从单字段升级为 alias + 全角色重定向 + 写入拦截 + 审计的分域流程。

---

## 7. 参考来源（2026-12-22 检索）

- SAP Business Partner 概念与角色（公开培训资料）：[SAP BP 概念解析](http://www.ais.nptu.edu.tw/ais/1142_materials/SAP_BP%E6%A6%82%E5%BF%B5%E8%A7%A3%E6%9E%90_20260405.pdf)、[SAP Business Partner in S/4HANA: BP Transaction, Roles and CVI Explained](https://keyusertraining.com/en/sap-s4-hana-business-partner-unleash-your-power/)、[Mastering SAP S/4HANA Business Partner (BP)](https://www.saptutorials.in/sap-business-partner-in-s4hana-guide/)
- SAP S/4HANA 迁移合并与地址一致性：[Merging Master Data in the S/4HANA Migration](https://blog.adesso-bc.com/en/merging-master-data-in-the-s-4hana-migration/)
- Oracle TCA 对象模型与 Customer Account 定义：
  - [Overview of Displaying Customer Details on Sales Orders](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faiom/overview-of-displaying-customer-details-on-sales-orders.html)
  - [Oracle Fusion Applications Financials Implementation Guide - Customer / Customer Account](http://docs.oracle.com/cd/E29597_01/fusionapps.1111/e20375/F569973AN7A290.htm)
  - [Oracle Trading Community Architecture Reference Guide - party](http://docs.oracle.com/cd/E18727_01/doc.121/e13569/T169891T169900.htm)
  - [HZ_PARTIES Table in Oracle Fusion](https://www.datafusing.com/hz-parties-table-in-oracle-fusion/)
- Oracle Supplier Management 与 TCA 合并边界：
  - [Oracle Supplier Management User's Guide - Managing Supplier Data Quality](https://docs.oracle.com/cd/E18727_01/doc.121/e16534/T553530T553542.htm)
  - [Oracle Supplier Management Implementation and Administration Guide - TCA Overview](https://docs.oracle.com/cd/E18727_01/doc.121/e16533/T553628T553638.htm)
- Dynamics 365 F&O Party / Global Address Book / Worker-User / Merge：
  - [Party and global address book](https://learn.microsoft.com/fil-ph/dynamics365/fin-ops-core/dev-itpro/data-entities/dual-write/party-gab)
  - [Super types and sub types](https://learn.microsoft.com/zh-cn/dynamics365/fin-ops-core/dev-itpro/data-entities/support-super-type-sub-type)
  - [Address books FAQ - merge party records](https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/fin-ops/organization-administration/qa-address-books?toc=%2Fdynamics365%2Fsupply-chain%2Ftoc.json)
  - [Set up vendor accounts - merge party IDs across legal entities](https://learn.microsoft.com/en-us/dynamics365/supply-chain/procurement/set-up-vendor-accounts)
  - [Purchase Requisition Employee not linked - Worker role + User association](https://learn.microsoft.com/en-us/troubleshoot/dynamics-365/supply-chain/procurement/purchase-requisition-employee-not-linked)
  - [Dynamics 365 F&O Operations resources](https://learn.microsoft.com/fil-ph/dynamics365/supply-chain/production-control/operations-resources)
  - [Dynamics 365 Customer Engagement Resource entities](https://learn.microsoft.com/en-us/dynamics365/customerengagement/on-premises/developer/resource-entities?view=op-9-1)
- Workday：
  - [Understanding Workday Reporting Relationships](https://doc.workday.com/admin-guide/en-us/reporting-and-analytics/workday-reporting-concepts/concept--understanding-workday-reporting-relations.html)
  - [Workday Customer Accounts Setup Considerations](https://doc.workday.com/admin-guide/en-us/financial-management/customer-accounts/zju1677799791288.html)
  - [Workday Suppliers (Procure to Pay)](https://doc.workday.com/workday-education/en-us/course-manuals/procure-to-pay-for-administrators/suppliers.html)
  - [Workday Worker types / Worker with account only](http://docs.oracle.com/en/cloud/paas/access-governance/wittt/)
- MDM 匹配/合并/存活规则：
  - [Comprehensive Overview of Data Survivorship in MDM SaaS](https://www.informatica.com/content/dam/informatica-cxp/techtuesdays-slides-pdf/Comprehensive%20Overview%20of%20Data%20Survivorship%20in%20MDM%20SaaS.pdf)
  - [IBM InfoSphere MDM Server Best Practices - Suspect Duplicate Processing](https://public.dhe.ibm.com/software/dw/data/bestpractices/MDMS-SDP.pdf)
