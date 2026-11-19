# 行业头部产品租户模型研究（Tenant Model Benchmark）

> 用途：为 `docs/specs/spec-tenant-model-2026-11-17/spec.md` 提供对标依据与取舍证据
> 日期：2026-11-17
> 方法：优先官方架构/安全文档（P0）；厂商方案页（P1，标注 single-source）；社区/第三方仅作补充
> 证据等级：`[CONFIRMED]` 官方文档直述 / `[MAJORITY]` 多来源一致 / `[SINGLE-SOURCE]` 单一来源（含厂商自述）/ `[UNVERIFIED]` 未验证

---

## 1. 结论先行

1. **头部产品的"租户"几乎都是硬隔离容器，而不是组织节点**：Salesforce 的 Org、Workday 的 tenant、NetSuite 的 Account、Dataverse 的 Environment、飞书的 `tenant_key`、Atlassian 的 tenant context。组织/法人/事业部是租户**内部**的数据范围维度（Role Hierarchy、Business Unit、Subsidiary、Supervisory Org、SAP 组织单元）。
2. **主流实现是"共享基础设施 + 查询层强制租户上下文"（Pool）**：Salesforce 由元数据内核在**每一次查询**上按 org ID 分区；Atlassian 用 Tenant Context Service 统一注入；Workday 用 OMS 按 tenant 隔离对象。物理隔离（Silo/独立实例）只用于私有化或强合规场景。
3. **"加字段"不等于"隔离"**：ServiceNow 的 domain separation 连 join 查询都要显式加 domain 条件（`glide.sys.domain.include_domain_condition_on_join`）；AWS SaaS Lens 明确指出 pooled 函数必须在**运行时**做隔离作用域。这与本项目 raw SQL 绕过风险完全对应。
4. **配置与元数据普遍是分层覆盖**：平台默认 → 租户配置 → 组织/子公司覆盖（SAP customizing、NetSuite subsidiary settings、Workday tenant config）。但**元数据本体通常按租户整体隔离**（Salesforce 每 Org 独立 metadata），本项目的元数据平台共享属于更保守的选择，应明确为阶段性取舍。
5. **跨租户协作是显式建模，不是"少加一个过滤条件"**：用友"租户群"、金蝶"多租户协同平台"、ServiceNow 父子域、Salesforce 跨 Org 连接器，都证明跨租户是独立能力域。
6. **租户生命周期与环境是标配**：Salesforce sandbox、Dataverse environments、Workday implementation tenant、SAP client copy——生产/测试/实施租户的分层不是可选项，而是发布安全的一部分。

---

## 2. 产品逐一分析

### 2.1 Salesforce（Pool + 元数据内核强制）

| 维度 | 事实 |
|---|---|
| 租户定义 | 一个 **Org** 即一个租户；共享服务器/数据库/应用代码 [CONFIRMED] |
| 隔离实现 | 共享的元数据驱动内核按 **organization ID** 分区每个 org 的数据与元数据；**每次查询**都强制隔离，不依赖人工维护的配置 [CONFIRMED] |
| 租户内数据范围 | Org-Wide Defaults（OWD）定基线，Role Hierarchy 纵向放开，Sharing Rules 横向放开 [CONFIRMED] |
| 元数据 | 每 Org 独立 metadata（对象/字段/权限/布局），通过包（Package）分发 [MAJORITY] |
| 环境 | Sandbox 复制生产元数据/部分数据用于测试；Scratch Org 用于开发 [MAJORITY] |
| 跨租户 | Org 之间默认不可见；协作需 Salesforce-to-Salesforce / 外部连接器 [MAJORITY] |

**可借鉴**：租户过滤必须做在"每次查询"的框架层（与我们的 `TenantIsolationInterceptor` 同构）；租户内再用 org/角色树做范围。
**不可照搬**：每租户独立元数据会带来升级与发布成本，本项目应保持元数据平台共享（ADR-3）。

### 2.2 SAP（S/4HANA Cloud Public/Private + BTP + SuccessFactors）

| 维度 | 事实 |
|---|---|
| 隔离形态 | Public Edition：多租户 SaaS，客户间逻辑隔离、共享应用层；Private Edition：专属系统环境 [MAJORITY]（厂商/合作方文档） |
| 传统技术隔离 | ABAP 体系以 **client（MANDT）** 做同系统内逻辑隔离，client 000 为参考/模板 client [MAJORITY] |
| 业务组织 | Company Code / Plant / Sales Organization / Purchase Organization / Controlling Area 等组织单元是租户内业务维度 [MAJORITY] |
| 平台侧 | SAP BTP Cloud SDK 默认以 **tenant + user aware** 方式工作（destination 按 tenant 缓存等）[CONFIRMED] |
| 配置 | 按 client/租户做 customizing；版本按季度统一升级，客户不可跳过 [MAJORITY] |
| 人力云 | SuccessFactors 每个客户有独立 instance（租户），内部再按 Legal Entity / Business Unit / Department 分层 [MAJORITY] |

**可借鉴**："client 000"式的**参考租户**概念——平台层（tenant 0）保存模板/公共字典，不承载业务数据；配置按租户覆盖。
**不可照搬**：多产品线各自一套租户/实例模型，对本项目过重。

### 2.3 ServiceNow（实例级租户 + 可选子租户域）

| 维度 | 事实 |
|---|---|
| 基础形态 | 每个客户一个 instance（单租户实例）；MSP 等场景在**一个实例内**用 Domain Separation 划分子租户 [CONFIRMED 官方课程/社区] |
| Domain 模型 | 又称 Sub-Tenant Platform Architecture；支持**层级化**域与父子域、跨租户聚合视图 [CONFIRMED] |
| 查询强制 | 域隔离必须作用到查询，包括 dot-walk/join：`glide.sys.domain.include_domain_condition_on_join` 控制是否给 join 加域条件 [CONFIRMED] |
| 应用隔离 | Scoped App + namespace，避免应用间冲突 [MAJORITY] |

**可借鉴**：租户过滤必须覆盖 join/关联查询，而不能只过滤主表（对我们 raw SQL 与关联查询治理的直接警示）。
**不可照搬**：域分离是"实例内可选能力"，默认仍是实例级隔离；本项目直接做统一 tenant 行级隔离更简单。

### 2.4 Microsoft Dataverse / Power Platform（环境即安全边界）

| 维度 | 事实 |
|---|---|
| 身份边界 | Azure AD tenant 是身份与许可的根基；所有调用经单一 tenant 认证 [CONFIRMED 官方 PDF] |
| 数据边界 | **Environment 是 Dataverse 的安全边界**；每个环境有独立数据库与表元数据 [CONFIRMED] |
| 环境内 | 每库有唯一根 Business Unit；子 BU 划分用户与数据安全边界；配合 Security Role 的 ownership-based 安全 [CONFIRMED] |
| 多环境 | 开发/测试/生产按 environment 区分；环境组与 DLP 策略治理 [MAJORITY] |
| 跨环境 | 解决方案（Solution）打包迁移元数据，而非共享运行时 [MAJORITY] |

**可借鉴**：**"身份租户"与"数据环境"分离**：登录身份属于平台，业务数据按环境/租户边界隔离；环境也是发布单元。
**不可照搬**：环境级独立数据库（Silo-lite）对 SQLite 单库成本过高；可借鉴其"环境=发布单元"思想，放到 P4。

### 2.5 Oracle NetSuite（Account 即租户，Subsidiary 即组织）

| 维度 | 事实 |
|---|---|
| 租户定义 | 一个 NetSuite Account 即一个客户实例/租户 [MAJORITY] |
| 组织模型 | OneWorld 在**单 Account 内**管理多个 Subsidiary（独立法人）的层级树，根节点为顶层母公司 [CONFIRMED] |
| 法人属性 | 每个 Subsidiary 有独立税辖（nexus）与本位币，按区域/国家/全球汇总 [CONFIRMED] |
| 交易边界 | 支持跨子公司交易；但退货等操作**不能跨子公司** [CONFIRMED] |
| 配置 | 子公司级设置覆盖账户级默认（币种、税、科目等）[MAJORITY] |

**可借鉴**：租户内"多法人/多组织"用树 + 每节点属性（币种/税/地点），这正是本项目 `orgs` + `org_scope` + 未来多币种的方向；跨组织操作要显式允许，而不是默认放开。
**不可照搬**：把 Subsidiary 当租户会导致税/币种/合规边界混入数据权限。

### 2.6 Workday（tenant + OMS + 安全组）

| 维度 | 事实 |
|---|---|
| 租户定义 | 多租户 SaaS；**每个 user ID 只属于一个 tenant**，访问时以 tenant 为上下文 [CONFIRMED 官方 datasheet] |
| 隔离实现 | 通过 Workday Object Management Server（OMS）隔离各客户 tenant 的应用数据 [CONFIRMED] |
| 租户内组织 | Supervisory Organization / Company Hierarchy / Region / Location 等 [MAJORITY] |
| 权限 | Security Group（role-based / user-based / 约束型与非约束型 / intersection），按组织/目标约束 [CONFIRMED] |
| 环境 | 生产 + 实施租户（implementation tenant）+ 预览/沙箱 [MAJORITY] |

**可借鉴**：`user → tenant` 的一对一绑定（本项目 `users.tenant_id`）；安全组"约束/交集"模型可映射到现有 permission set + org 数据范围。
**不可照搬**：Workday 的组织模型（supervisory org）以人事为核心，本项目以业务组织为核心。

### 2.7 Atlassian（Tenant Context Service）

| 维度 | 事实 |
|---|---|
| 租户定义 | Jira/Confluence Cloud 的逻辑租户（site/tenant context）[CONFIRMED] |
| 隔离实现 | **Tenant Context Service（TCS）** 集中存储每个 tenant 的唯一 ID；应用代码与 TCS 共同保证每个请求"只看本租户视图"、静态数据逻辑隔离 [CONFIRMED] |
| 租户内 | 项目/空间权限、组织（Organizations）用于 B2B 协作 [MAJORITY] |
| 企业形态 | Enterprise 计划下多 site + 统一身份/审计 [MAJORITY] |

**可借鉴**：**集中式 tenant context** 是最贴近本项目的实现：`ActionContext.tenant_id` + 拦截器 + 数据源守卫，等价于轻量 TCS。多 site 对应"多租户 + 统一身份"。
**不可照搬**：仅靠应用代码约定（无数据层守卫）在 raw SQL 场景下不可靠。

### 2.8 AWS SaaS Lens（Pool / Bridge / Silo 方法论）

| 维度 | 事实 |
|---|---|
| 三种模型 | Pool（共享）、Silo（全栈隔离，每租户独立 VPC/栈）、Bridge（混合，按微服务选择）[CONFIRMED] |
| 关键约束 | pooled 函数使用跨租户的宽执行角色时，**必须在运行时实现隔离作用域**；否则跨租户访问 [CONFIRMED] |
| 选型驱动 | 数据合规等级、噪声邻居、成本、分层（tiering）[CONFIRMED] |
| 运维 | 租户上下文传播、指标打租户标签、按租户限流/配额 [MAJORITY] |

**可借鉴**：本项目 = Pool + 少量 Bridge（附件存储/大客户后续 Silo）；"运行时隔离作用域"就是我们的拦截器+SQL 守卫。
**不可照搬**：完整 SaaS Lens 的可观测性/计费体系超出本期范围。

### 2.9 用友 BIP（多租户 + 租户群）

| 维度 | 事实 |
|---|---|
| 隔离形态 | 多租户、多数据中心；不同企业共用平台底层但**数据完全隔离**（"公寓楼"比喻）[SINGLE-SOURCE 厂商] |
| 社会化商业 | 每个企业租户内数据隔离与业务独立，同时可通过**结成租户群**实现企业间数据共享、业务协作与交易协同 [SINGLE-SOURCE 厂商] |
| 组织 | 租户内多组织/法人/业务单元，组织权限与流程可跨企业边界（社会化模型）[SINGLE-SOURCE] |

**可借鉴**："租户群"是跨租户协作的明确产品化形态；本项目 P4 的 `org_relationship` 应升级为"租户关系 + 组织关系"两层。
**不可照搬**：社会化商业模型的跨企业主数据分发复杂度高，本期不做。

### 2.10 金蝶（星瀚双层 ERP：集团/子公司独立租户 + 协同平台）

| 维度 | 事实 |
|---|---|
| 租户形态 | 集团与子公司**各自运行在独立租户**中；通过"多租户协同平台"实现主数据统一管控与分发 [SINGLE-SOURCE 厂商] |
| 协同内容 | 总部统一定义物料/客户/供应商/组织等主数据，按范围分发到板块/公司，自动查重 [SINGLE-SOURCE] |
| 组织 | 租户内多组织/核算主体；双层 ERP 把"集团管控"和"子公司自治"拆到不同租户 [SINGLE-SOURCE] |

**可借鉴**：集团型客户的"多租户 + 主数据分发"是真实需求；本项目应先做租户隔离，再考虑主数据分发（P4）。
**不可照搬**：独立租户 per 子公司意味着跨租户报表/合并复杂，需产品级方案。

### 2.11 飞书开放平台（tenant_key：企业即租户）

| 维度 | 事实 |
|---|---|
| 租户标识 | `tenant_key` 是租户在飞书上的唯一标识，一个 `tenant_key` 对应唯一企业，也可作为租户在应用内的唯一标识 [CONFIRMED 官方] |
| 凭证 | `tenant_access_token` 代表应用在**某租户内**的身份；`user_access_token` 代表用户身份 [CONFIRMED] |
| 资源隔离 | 应用云空间（tenant_access_token）与个人云空间（user_access_token）分离 [CONFIRMED] |
| 获取方式 | 企业安装应用时事件推送，或用户登录授权时返回 [CONFIRMED] |

**可借鉴**：本项目 `integration_credential_service` 已在用 `tenant_access_token`，说明"外部租户标识"已存在；新增内部 tenant 时应保存 `external_tenant_key → tenant_id` 映射，避免集成层另建一套租户概念。
**不可照搬**：飞书只提供租户标识与凭证，不提供业务数据模型。

---

## 3. 横向对比表

| 产品 | 租户单元 | 层级模型 | 隔离实现 | 租户内范围 | 配置/元数据 | 跨租户 | 环境/沙箱 |
|---|---|---|---|---|---|---|---|
| Salesforce | Org | Org → Role Hierarchy | 元数据内核按 Org ID 每次查询强制 | OWD + Role + Sharing | 每 Org 独立 metadata | 连接器 | Sandbox/Scratch |
| SAP S/4HANA Cloud | Tenant/Client | Client → Company Code/Plant/Sales Org | Public 逻辑隔离；Private 专属环境 | 组织单元 + 权限 | 按 client customizing | 需集成 | Client copy |
| ServiceNow | Instance（+ Domain） | Instance → Domain 父子 | 实例隔离；域分离需查询/join 条件 | Domain + ACL/Role | Scoped App | 父子域聚合 | Sub-prod instance |
| Dataverse | Environment | Azure AD tenant → Environment → BU | 环境独立库 + BU + Security Role | BU/ownership | Solution 打包 | 跨环境解决方案 | 多 Environment |
| NetSuite | Account | Account → Subsidiary 树 | 实例/账户隔离 | Subsidiary + 角色 | Subsidiary 级设置 | 跨子公司交易（有限制） | Sandbox |
| Workday | Tenant | Tenant → Supervisory Org 等 | OMS 按 tenant 隔离 | Security Group（约束/交集） | Tenant 配置 | 受限 | Implementation/Preview |
| Atlassian | Tenant context（site） | Site → Project/Space | TCS 集中租户上下文 + 代码 | 项目/空间权限 | 每 site 配置 | Organizations/Enterprise | 多 site |
| AWS SaaS | 逻辑租户 | Pool/Bridge/Silo | 运行时作用域 / 独立栈 | 应用自定义 | 应用自定义 | 应用自定义 | 独立环境 |
| 用友 BIP | 租户 | 租户 → 组织/法人 | 共享平台 + 数据隔离 | 组织权限 | 租户配置 | **租户群** | 多数据中心 |
| 金蝶星瀚 | 租户 | 集团/子公司独立租户 | 独立租户 + 协同平台 | 组织/核算主体 | 租户配置 | **多租户协同/主数据分发** | 独立租户 |
| 飞书 | tenant_key（企业） | 企业 → 部门 | tenant_access_token 作用域 | 部门/用户 | 应用配置 | 外部企业授权 | 测试企业 |

---

## 4. 行业模式与反模式

### 4.1 可复用模式（Pattern）

- **P1 租户是硬边界，组织是软范围**：租户过滤不可被管理员/业务角色豁免；组织树只在租户内展开。
- **P2 查询层强制 + 集中上下文**：租户上下文集中维护（TCS/OMS/kernel），并在**每次查询、join、导出、异步任务**上生效。
- **P3 配置三层覆盖**：平台默认（tenant 0/参考租户）→ 租户覆盖 → 组织覆盖；冲突按"最具体生效"。
- **P4 身份绑定**：一个用户属于且仅属于一个租户（Workday 明确）；平台运维走独立通道。
- **P5 显式跨租户**：需要共享时必须建模（租户群/协同平台/连接器/父子域），并单独授权与审计。
- **P6 环境分层**：生产/沙箱/实施租户，元数据发布先沙箱验证。
- **P7 租户生命周期**：状态（active/suspended）、开通、停用、数据导出、配额分层。

### 4.2 反模式（Anti-pattern）

- **A1 用组织当租户**：导致唯一键、管理员、附件路径、集成凭证无法隔离（NetSuite 的 Subsidiary 不是 Account）。
- **A2 只加 `tenant_id` 不做强制过滤**：raw SQL、报表、导出、定时任务、Webhook 是泄漏高发区（AWS SaaS Lens 的运行时作用域警示）。
- **A3 依赖前端或开发者自觉**：前端过滤可绕过；服务层漏一处即泄漏。
- **A4 只过滤主表不过滤关联/join**：ServiceNow 专门提供 join 域条件开关，说明这是普遍坑。
- **A5 保留全局唯一键**：跨租户同编码（客户/物料/组织）必然冲突。
- **A6 元数据过早按租户分叉**：升级/发布/回归成本指数上升；先平台共享 + 租户配置覆盖。
- **A7 异步链路没有租户上下文**：事件、任务、消息、集成、文件处理最容易跨租户。
- **A8 平台运维跨租户无审计**：必须"可跨但留痕"，而不是"管理员默认全可见"。

---

## 5. 专题：营销网络 / 多级供应——用 org 还是 tenant？

### 5.1 先把两个"多级"拆开

| 维度 | 营销网络 / 多级供应 | 多租户 SaaS |
|---|---|---|
| 主体 | **同一运营主体**的合作伙伴网络 | **不同客户**（法人/订阅方） |
| 目的 | 定价、库存、审批、归属、向上汇总 | 数据不可互见 |
| 行业默认载体 | 组织层级 / 业务伙伴层级 | tenant（Org / Account / Environment） |
| 失效后果 | 业务口径错（价格、归属、合并） | 数据泄露（安全事件） |

两者是**正交的两个轴**：org/party 解决"网络层级"，tenant 解决"客户隔离"。把经销商做成 tenant 会丢掉统一主数据与合并报表；把客户做成 org 会击穿隔离边界。

### 5.2 行业中采用组织/伙伴层级建模的产品（官方证据）

| 产品 | 层级对象 | 层级承载的能力 | tenant 承载什么 |
|---|---|---|---|
| SAP S/4HANA | 公司代码 / 销售组织 / 工厂 / 采购组织 / 利润中心（多套并行的组织视图） | Business Partner 父子关系；销售区域、公司代码层差异化 | Client（MANDT） |
| SAP Commerce Cloud（B2B） | 组织单元树 + 用户组 + 采购限额 | Buyer/Approver 分层；限额与预算按单元继承 | 一个电商实例/站点 |
| SAP Business Network（Ariba） | 父账户 → 子账户 | 父账户统一管理多个子账户的信息 | 账户本身 |
| NetSuite OneWorld | Account → Subsidiary 树 | 多级法人 roll-up 到根；合并报表；多子公司客户层级 | Account |
| Dynamics 365 Commerce | 客户层级（customer hierarchy） | B2B 伙伴组织 + 层级管理员 + 审批流；目录按层级可见 | Dataverse Environment |
| Adobe Commerce | Company → parent/child 公司层级 + Shared Catalog | 母子公司、采购组、公司级目录与价格 | 一个 Commerce 实例 |
| commercetools | Business Unit：Company → Division，**最多 5 层**，单公司最多 4000 个 Division | 继承 stores / associates / orders；Associate 角色 | Project（tenant） |
| Shopify Plus B2B | Company → Company Location（单公司最多 10,000 个） | 地点级目录、付款条款、结账设置 | Shop（tenant） |
| Salesforce | Org → Role Hierarchy + Account（父子公司）层级 | 账号父子、伙伴 PRM（伙伴自有 Org 时走连接器） | Org |

### 5.3 这些产品为什么不为"每一级"开租户

1. **层级节点需要共享主数据**：商品、价目表、库存、信用必须在树内直接可见；跨 tenant 共享要另建分发管道（用友租户群/金蝶主数据分发），成本远高于树内继承。
2. **层级节点需要向上汇总**：区域业绩、合并报表依赖树形 roll-up（NetSuite 明确 Subsidiary 树汇总到根）。
3. **层级节点通常不是独立订阅主体**：没有独立管理员、独立元数据、独立计费。
4. **层级深度与节点数是业务参数**：commercetools 5 层 / 4000 Division、Shopify 1 万 Location——用 tenant 承载这个基数不可运维。
5. **权限语义是"树内可见性"而不是"隔离"**：可见范围可由父节点下放（对应本项目 `org_data_permissions.inherit_to_children`）。

### 5.4 什么时候才应升级为 tenant（4 条硬判据）

满足任一条即应升格：
1. 需要**独立登录域 / 独立管理员 / 独立密码策略**；
2. 是**独立订阅与计费主体**（客户付费签合同）；
3. 需要**独立元数据/字段/工作流定制**，且不接受平台统一升级节奏；
4. 有**数据主权/合规**要求：其他客户、甚至平台运营业务人员都不可见。

行业实例：金蝶星瀚"集团/子公司独立租户 + 多租户协同平台"、Salesforce PRM 中伙伴自有 Org + 连接器、Dataverse 每客户一个 Environment。

**Salesforce 的 Org 为什么天然满足这四条**：Org 本身就是订阅单元（独立 edition/席位/续费）、管理单元（独立管理员、My Domain 与登录策略/SSO）、元数据单元（独立对象/字段/Flow，靠 package 分发）、合规单元（可选 Hyperforce 区域，如法兰克福 GDPR / 弗吉尼亚）。同时它只是**逻辑租户**——共享内核按 Org ID 每次查询强制，并非一 Org 一库。渠道网络层级则用 Account 父子层级 + Role Hierarchy + Sharing Rules/Sharing Set + Experience Cloud 伙伴社区承载，**不新开 Org**。因此判别口径可简化为：**该节点是不是独立付费客户**。

### 5.5 对本项目的结论（写死口径）

**营销网络 / 多级供应 = 单 tenant 内多级网络**，各要素的承载者：

| 网络要素 | 承载者 | 现状 |
|---|---|---|
| 我方内部组织（事业部/大区/工厂/销售组织） | `orgs` + `org_functions`（sales / legal_entity / management_unit） | ✅ 已有 |
| 外部伙伴身份（经销商/供应商/承运商） | `parties`（外部记录 `source` 为空）+ `party_archive` | ✅ 已有 |
| 客户/供应商关系与法人域 | `party_relations`（role、le_org_id、唯一键四元组） | ✅ 已有 |
| 伙伴层级分组 | `party_groups`（`parent_id` + `role_scope`） | ✅ 已有 |
| 层级可见性 | `org_data_permissions.inherit_to_children` | ✅ 已有 |

两条禁止：
- **不要把经销商塞进 `orgs`**：`orgs.org_scope` 已废弃，schema 注释明确"org 不承载内外部档案分域，外部对手由 party 承载"；`party_archive` 视图按 `source` 排除内部组织。
- **不要为每个层级节点开 tenant**：会丢掉统一价目/库存/信用与合并报表，并让网络层级受租户生命周期约束。

待补能力（不进本期 P0–P3）：伙伴多级树的"按层级继承价格/返利/可见性"规则；多级供应路径（我方 → 一级 → 二级）建议新增独立关系实体，**不复用 `orgs.parent_id`**。

### 5.6 需同步修正的文档口径

Spec §3.3 原写"客户/供应商以 `org(org_scope='external')` 挂在本租户内"，与代码不一致（`org_scope` 已废弃）。正确表述：客户/供应商由 `parties` 承载，经 `party_relations` 与我方 `org`（`le_org_id`）建立角色关系。

---

## 6. 专题：应用 / 实例 / 租户的部署粒度

**结论：行业主流不是"1 实例 = 1 应用"。** 应用/模块通常被视为部署内的"可安装包 + 许可项"，同一实例/租户可承载多个应用；是否拆实例是**运维决策**（升级节奏、负载、合规、故障域），不是领域模型约束。

### 6.1 证据

| 产品 | 部署单元 | 一部署多应用 | 机制 / 证据 |
|---|---|---|---|
| Dynamics 365 | Environment | 是 | 官方环境策略明确 "multiple-app environment"：一个生产环境同时装 Sales + Customer Insights - Journeys；应用由管理中心安装到环境 |
| ServiceNow | Instance | 是 | 同一实例内多 scoped app，应用作用域互相隔离；Domain Separation 还在单实例内做子租户 |
| NetSuite | Account | 是 | SuiteCommerce 与财务、订单、库存、CRM 同账户，共享一套数据 |
| SAP S/4HANA | System（SID） | 是 | EWM 可 Embedded（与 ERP 同系统同库），也可 Decentralized（独立系统 + CIF/RFC）；两种都被定义为"部署与运营模式选择" |
| Salesforce | Org | 是（按 license） | 同一 Org 可持多个产品许可证（`UserLicense` 含多产品类型）；B2C Commerce 一个 realm 可挂多 site |
| 本项目 | Instance | **建议支持** | 模型用 `instance_applications` 多对多，部署时再决定拆不拆 |

### 6.2 什么情况才拆实例（行业共识）

- **独立升级/生命周期**：SAP 明确 "decentralized EWM 适合独立 lifecycle"；
- **工作负载隔离**：仓库吞吐与 ERP 负载互不拖累；
- **一套应用服务多个 ERP**：decentralized EWM 可连多个 ERP；
- **数据驻留/合规**：Salesforce 按区域开多个 Org；
- **故障域隔离**：一个应用升级不波及另一个。

### 6.3 对本项目的结论

- 模型：`instances`（平台版本 + 区域 + 端点）+ `instance_applications`（已装应用 + 版本）+ `tenant_placements`（租户 × 应用 → 实例），**不写死 1:1**。
- 部署：本期 WMS / ERP 仍可各起一个实例（升级节奏、SQLite 单写锁、故障域），但这是**运维选择**，模型保留合并可能。
- 评审口径：淘汰"1 实例 = 1 应用"的固定假设，改为"实例可装多应用，放置按应用解析到实例"。

## 7. 专题：外部异构系统接入

**结论：头部产品都把"外部系统"建模为独立的一等对象（连接/端点/数据源），不塞进 tenant 或 application；差异由 adapter/connector 消化，外部键显式建模。**

### 7.1 证据

| 产品 | 外部系统对象 | 机制 | 对我们模型的映射 |
|---|---|---|---|
| Salesforce | `NamedCredential`（端点 + 认证一体）、`ExternalDataSource`（外部数据连接） | Callout 用命名凭证；External Objects 经 OData 访问外部数据 | `external_systems` + `external_endpoints` |
| ServiceNow | External Data Source + IntegrationHub spoke；Remote Tables | 预置/自定义 spoke 连接；Remote Tables 不导入即可查看外部数据 | 合同 external 侧 + adapter |
| Dataverse | 虚拟表 + Data Provider + Data Source（存连接参数） | OData v4 provider 直接 CRUD 外部数据 | `integration_mappings` + endpoint |
| SAP S/4HANA | Communication System + Communication Arrangement + Communication Scenario | 外部系统登记为通信系统，按场景（如 `SAP_COM_0002`）授权 | `external_systems` + 合同 |
| NetSuite | `externalId`（外部数据库外键）+ `upsertList` | 外部 ID 可直接替代内部 ID 查询/更新；按外部 ID 幂等 upsert | `external_identifiers` + inbox 幂等 |

### 7.2 共性模式

1. **外部系统是独立对象**：不是 tenant，也不是 application；存端点、认证、证书、区域。
2. **协议差异由 connector/adapter 消化**：MuleSoft、IntegrationHub、SAP CPI、Dataverse Data Provider 都是这一层。
3. **外部键是显式字段**：NetSuite `externalId`、SAP 业务伙伴编号、Dataverse alternate key，并直接用于幂等/upsert。
4. **外部数据可虚拟化不落库**：Remote Tables / External Objects / Virtual Tables；本期不做，仅预留。
5. **治理是合同级**：命名凭证、证书轮换、IP 白名单、场景授权、审计。

### 7.3 对我们的确认

Spec §3.7.8 列的 6 项缺口（身份、协议、格式、键、可靠性、治理）与行业对象一一对应，**预留方案成立**；并应把 `external_systems` 做成与 `applications` **平级的一等对象**，而不是合同上的几个字符串字段。

## 8. 对本项目（excel-to-diagram）的映射与修订建议

| 行业结论 | 本项目现状 | 建议（已并入 Spec） |
|---|---|---|
| P1 租户硬边界 | 仅有 org 数据权限；admin 直通 | 新增 `TenantIsolationInterceptor` 前置于数据权限；admin 不豁免；平台租户 0 走运维通道 |
| P2 查询层强制 | 拦截器可注入 raw 条件；94 处 raw SQL | 拦截器 + `tenant_sql_guard` + 静态扫描基线只减不增；覆盖 join/导出/异步 |
| P3 配置三层 | 属性字典 0/N；打印 scope 占位；控制参数按 org/类型 | 明确 `platform(0) < tenant < org` 覆盖顺序；控制参数先按 tenant 硬过滤 |
| P4 身份绑定 | session 仅 user_id；`users` 无 tenant_id | `users.tenant_id` + `session['tenant_id']` + `ActionContext.tenant_id`；平台租户不可登录 |
| P5 显式跨租户 | `org_relationship` 概念 | P4 升级为"租户关系 + 组织关系"；租户群/主数据分发单独立项 |
| P6 环境分层 | 有 schema 版本/打印草稿发布，无租户环境 | P4 预留"租户环境（生产/沙箱）"，先不建表 |
| P7 生命周期 | 无 tenants 表 | `tenants.status` + 开通/停用/导出（P4）；停用即拒绝登录 |
| 飞书 tenant_key | 集成凭证已用 `tenant_access_token` | 增加 `external_tenant_key → tenant_id` 映射（P3 集成域） |
| A5 全局唯一键 | users.username / orgs.code 全局唯一 | P1 保留 + 命名约定；P2 重建复合唯一 |
| A6 元数据分叉 | 元数据平台共享 | 维持平台共享，租户级覆盖放 P4，避免过早分叉 |
| A8 运维审计 | 审计模块已有 | 平台运维通道强制审计留痕（P4） |

### 6.1 与既有 Spec 的差异点（需在评审中确认）

1. **新增"租户环境（生产/沙箱）"概念**：行业标配，但本期只预留、不实现（P4）。
2. **新增"平台运维租户/平台通道"定位**：tenant 0 = 参考/模板租户（类比 SAP client 000、Salesforce 无业务数据的模板 Org），不可登录、不承载业务数据。
3. **新增"租户群/跨租户协同"表述**：`org_relationship` 不足以表达租户级协作，P4 需两层模型。
4. **明确配置覆盖优先级**：`platform(0) < tenant < org`，与属性字典/打印 scope/控制参数统一口径。
5. **补充反模式清单**：作为评审 checklist，防止实施期退回"只加字段"。
6. **修正 §3.3 网络建模口径**：外部伙伴由 `parties` 承载（`org_scope` 已废弃），不是 `org(org_scope='external')`（见 §5.6）。

---

## 9. 证据与来源

> 抓取时间：2026-11-17；以下为搜索命中的官方/一手页面，部分结论来自同域多页交叉。

- Salesforce Architects — Trust / Multi-Tenant Security：https://architect.salesforce.com/docs/architect/well-architected/guide/trust.html
- Salesforce Architects — Platform Sharing Architecture：https://architect.salesforce.com/docs/architect/fundamentals/guide/platform-sharing-architecture.html
- Salesforce Architects — Platform Multitenant Architecture：https://architect.salesforce.com/docs/architect/ko-kr/fundamentals/guide/platform-multitenant-architecture
- ServiceNow Developers — Domain Separation 课程：https://developer.servicenow.com/print_page.do?category=courses&identifier=app_store_learnv2_domainseparation_xanadu_domain_separation&module=course&release=xanadu
- ServiceNow Docs — 域分离 join 条件：https://www.servicenow.com/docs/r/platform-security/instance-security-hardening-settings/sc-apply-domain-separation.html
- ServiceNow Community — Domain Separation 定义：https://www.servicenow.com/community/developer-articles/servicenow-domain-separation/ta-p/3310031
- Microsoft Learn — Dataverse ownership-based security / Business Units：https://learn.microsoft.com/en-us/power-platform/admin/wp-security-cds
- Microsoft — Dataverse security & scenarios（PDF，tenant/environment 边界）：https://download.microsoft.com/download/9/e/d/9edefa88-50a0-4900-97f4-815bca5a7cb8/Dataverse-security-and-scenarios.pdf
- SAP Cloud SDK — Multitenancy：https://sap.github.io/cloud-sdk/docs/java/overview-cloud-sdk-for-java
- SAP S/4HANA Cloud Public vs Private（合作方部署指南）：https://www.savictech.com/insights/sap-s4hana-cloud-private-edition-vs-public-edition-deployment-guide/
- Oracle NetSuite Help — Subsidiary / OneWorld：https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N3203206.html
- Oracle NetSuite Help — OneWorld Overview：https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N266701.html
- Workday — Security and data privacy datasheet（多租户/OMS/tenant 绑定）：https://www.workday.com/content/dam/web/se/documents/datasheets/datasheet-workday-security-se.pdf
- Workday Docs — Security Group Configuration：https://doc.workday.com/workday-education/en-us/course-manuals/security-for-administrators/security-group-configuration-and-constraints.html
- Atlassian — Cloud architecture / Tenant separation（TCS）：https://www.atlassian.com/trust/reliability/cloud-architecture-and-operational-practices
- AWS — SaaS Lens, Silo/Pool/Bridge：https://docs.aws.amazon.com/pdfs/wellarchitected/latest/saas-lens/wellarchitected-saas-lens.pdf
- AWS — Preventing cross-tenant access：https://docs.aws.amazon.com/zh_tw/wellarchitected/latest/saas-lens/preventing-cross-tenant-access.html
- 用友 BIP — 多租户与租户群：https://www.yonyou.com/news/3765 、 https://www.yonyou.com/news/3707
- 金蝶 — 双层 ERP / 多租户协同：https://www.kingdee.com/resources/articles/1446093408312729153
- 飞书开放平台 — tenant_key 术语：https://open.feishu.cn/document/server-docs/api-call-guide/terminology?lang=zh-CN
- 飞书开放平台 — 获取 tenant_access_token：https://open.feishu.cn/document/ukTMukTMukTM/uMTNz4yM1MjLzUzM?lang=zh-CN

**§5 专题（组织/伙伴层级建模）**

- commercetools Docs — Business Units: Company and Division（5 层上限 / 4000 Division）：https://docs.commercetools.com/learning-model-b2b-commerce/model-buyer-organizations/business-units-company-and-division
- commercetools Docs — Limits（层级与 Associates 上限）：https://docs.commercetools.com/api/limits
- SAP Spartacus Docs — B2B Organization Overview（Buyer/Approver 角色）：https://sap.github.io/spartacus-docs/3.x/b2b-commerce-organization-overview/
- SAP Spartacus Docs — Purchasing Limits（限额按层级/角色分配）：https://sap.github.io/spartacus-docs/b2b-purchasing-limits/
- SAP Business Network（Ariba）— 父/子账户关系：https://support.ariba.com/item/view/KB0396661_ko
- Adobe — B2B commerce optimization（Company accounts / parent-child / buying groups）：https://business.adobe.com/products/commerce/b2b-commerce-optimization.html
- Adobe Experience League — Commerce B2B 指南（公司层级 / 共享目录）：https://experienceleague.adobe.com/zh-hant/docs/commerce-admin/b2b/guide-overview
- Shopify Help — Creating and managing B2B companies（Company → Location，1 万地点 / 25 目录）：https://help.shopify.com/en/manual/b2b/companies/creating-companies
- Oracle NetSuite Help — Subsidiaries in OneWorld（法人树 roll-up）：https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N268563.html
- Oracle NetSuite Help — Consolidated Reporting in OneWorld：https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N278654.html
- Microsoft Learn — Manage B2B partners using customer hierarchies：https://learn.microsoft.com/zh-cn/dynamics365/commerce/b2b/partners-customer-hierarchies
- Microsoft Learn — Commerce catalogs for B2B sites（客户层级绑定目录）：https://learn.microsoft.com/en-us/dynamics365/commerce/catalogs-b2b-sites

**§6 专题（应用 / 实例 / 租户的部署粒度）**

- Microsoft Learn — Dynamics 365 环境策略（"multiple-app environment"）：https://learn.microsoft.com/en-us/dynamics365/guidance/implementation-guide/environment-strategy-guidance-product
- Microsoft Learn — Manage Dynamics 365 apps that run on Dataverse（应用安装到环境）：https://learn.microsoft.com/en-us/power-platform/admin/manage-apps
- ServiceNow Community — Understanding Application Scope（单实例多 scoped app）：https://www.servicenow.com/community/developer-articles/understanding-application-scope-on-the-now-platform-whitepaper/ta-p/2326214
- ServiceNow Docs — Domain Separation（单实例内子租户）：https://www.servicenow.com/docs/r/platform-security/instance-security-hardening-settings/sc-apply-domain-separation.html
- NetSuite — What is NetSuite ERP（SuiteCommerce 与财务/订单/库存/CRM 同账户）：https://www.netsuite.com/portal/resource/articles/erp/what-is-netsuite.shtml
- Deloitte — SAP EWM Deployment Options（Embedded vs Decentralized 是部署/运营模式选择）：https://www.deloitte.com/content/dam/assets-zone2/de/de/docs/alliances/sap/Deloitte_Deployment%20options%20EWM.pdf
- SAP S/4HANA — Embedded vs Decentralized EWM（同系统同库 vs 独立系统 + CIF/RFC）：https://www.qinlox.eu/en/sap-solutions/sap-warehouse-management/sap-ewm/embedded-vs-decentralized-sap-ewm
- Salesforce Developers — UserLicense（一个 Org 多产品许可类型）：https://developer.salesforce.com/docs/atlas.en-us.230.0.object_reference.meta/object_reference/sforce_api_objects_userlicense.htm

**§7 专题（外部异构系统接入）**

- Salesforce Developers — NamedCredential（端点 + 认证一体）：https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_namedcredential.htm
- Salesforce Developers — ExternalDataSource（外部数据连接元数据）：https://developer.salesforce.com/docs/atlas.en-us.206.0.api_meta.meta/api_meta/meta_externaldatasource.htm
- ServiceNow — Integration Hub（spokes / Remote Tables）：https://www.servicenow.com/uk/products/integration-hub.html
- Microsoft Learn — Virtual tables, data providers, and data sources：https://learn.microsoft.com/en-us/power-apps/developer/data-platform/virtual-entities/get-started-ve
- Zuora Docs — Create a communication arrangement in S/4HANA public cloud（Communication System / Scenario）：https://docs.zuora.com/en/zuora-platform/integration/integration-hub/zuora-connector-for-sap/sap_billing/configure-s4hana-public-cloud/create-a-communication-arrangement-in-s4hana-public-cloud
- Oracle NetSuite Help — Using External IDs：https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_156334828635.html
- Oracle NetSuite Help — External IDs Overview（外部数据库外键）：https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N3433806.html
- Oracle NetSuite Help — upsertList（按外部 ID 幂等 upsert）：https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_0203101639.html

---

## 10. 第三轮复审（2026-11-19）：智能体全参与下的 Pool vs Silo

> 前两轮分别回答了"选哪种租户模型"（第一轮，§1–§8）与"部署粒度/应用与实例关系"（第二轮，§6、spec.md 决策 18）。
> 本轮只回答一个问题：**当编码、运维、排障、升级都由智能体深度参与时，默认形态是否仍然是 Pool？**

### 10.1 复审前提

智能体参与的四类动作，对租户拓扑的敏感点完全不同：

| 动作 | 关心什么 | 判据 |
|---|---|---|
| Coding | 能否一次读全 schema、本地复现、跑静态检查 | 上下文可得性、单一真源 |
| Ops | 启停/扩容/备份/回滚的步数与漂移 | 部署单元数量、编排复杂度 |
| Troubleshooting | 能否快速定位"哪个租户、哪条 SQL、影响多少行" | 上下文传播、爆炸半径、可观测性 |
| Upgrade | 迁移次数、回滚粒度、灰度能力 | 迁移×N 成本、canary 能力 |

### 10.2 三档模型在智能体视角下的评分（5 最优）

| 维度 | Pool（共享库 + tenant_id） | Bridge（关键域独立，如附件） | Silo（一租户一库/实例） |
|---|---|---|---|
| 智能体上下文可得性 | 5：单 schema、单文件，Grep/本地复现直接可用 | 4 | 2：N 份 schema 漂移，先解决"路由到哪个库" |
| 变更爆炸半径 | 2：一次错误迁移/漏谓词影响全部租户 | 3 | 5：错误影响 ≤ 1 租户 |
| 故障定位效率 | 4：一条 SQL 可跨租户比对（需权限约束） | 4 | 2：先选对库，跨租户比对要靠 ATTACH/汇总层 |
| 升级与迁移成本 | 5：一次迁移、一次验证 | 4 | 1：迁移×N、验证×N、易漂移 |
| 运行成本 / 噪声隔离 | 3：SQLite 单写者是全局瓶颈 | 3 | 3：写锁按库拆开，但容量/备份×N |
| 合规 / 合同弹性 | 2 | 4 | 5 |

**加权结论**：在本项目当前规模（SQLite 单实例、SMB/中型客户为主、智能体高频改代码）下，**Pool 在上下文可得性与迁移成本上的优势，大于 Silo 在爆炸半径上的优势**；Silo 的代价（fleet sprawl、per-tenant migrations、per-tenant capacity）恰好是智能体最不擅长的重复性运维。

### 10.3 行业证据（2026 视角）

1. **AWS SaaS Lens 的 Pool/Bridge/Silo 仍是事实标准**，且 2026 年 Bedrock AgentCore 的"多租户智能体"直接复用了同一组模式：silo 为每租户维护独立 skill（定制最强、维护成本最高），pool 共享 skill，bridge 共享流程 + 运行时调租户专属逻辑。结论与本项目一致：**拓扑选择不因"是否用智能体"而改变，改变的是护栏要求。**
2. **智能体时代的隔离文章**（LLM-era isolation patterns）明确：silo 换取的是"最强物理隔离"，代价是 fleet sprawl、per-tenant migrations、per-tenant capacity；pool 的风险点是"运行时作用域必须强制"，而不是字段有没有加。
3. **智能体运维的行业做法是"限制环境"而不是"换拓扑"**：Azure SRE Agent 给每个客户独立沙箱、独立数据库、独立凭据与最小权限 RBAC，并用结构化 API 隔断直接文件/进程访问；Oracle 与 2026 年的 least-privilege/RLS 论文主张用**事务级权限降级 + 行级安全**在数据库层兜底，而不是依赖应用代码自觉。
4. **智能体会写坏数据**已被当成一等风险：Prisma 8 在运行时中间件里把 `deleteWithoutWhere` 等模式直接判为 error；ballast-pg 在 agent loop 内预测迁移的锁等待与爆炸半径，让智能体在被人工看到之前自行改写不安全变更。这意味着**"机器强制的安全边界"比"物理隔离"更能决定事故率**。
5. **迁移治理**趋向 Database-as-Code：以 schema registry/DDL 历史为单一真源，智能体只负责提出 expand/contract 步骤、标注锁风险、生成分批回填，生产脚本必须人工复核。单真源在 Pool 下天然成立，在 Silo 下需要额外的漂移检测。
6. **反例**：ServiceNow 式"一客户一实例"与 Dataverse 式"一环境一库"都成立，但都配套了重量级的实例编排、升级编排与成本模型；这与本项目"单实例 + SQLite"的现实不匹配。

### 10.4 关键判断

1. **物理隔离不能替代谓词正确性**。Silo 只是把"漏一个 `tenant_id`"的后果从 N 个租户缩到 1 个租户；只要仍存在手写 SQL 与动态表名，错误依旧会发生，且路由错库时会变成新的跨租户渠道。
2. **智能体放大了 Pool 的两面性**：读上下文更容易（单 schema、单文件、Grep 即全貌），写错一次的影响面也更大。因此**决定成败的是护栏，而不是拓扑**。
3. **本周实测印证了这一点**：静态扫描曾发现 427 处 raw SQL 未带租户谓词；本轮已收口 6 个模块约 35 张表，但静态口径仍扫不到 f-string、动态表名与 INSERT/UPDATE。这类缺口在智能体高频产出代码时会持续增长。
4. **结论：保持 Pool 为默认，Bridge 保留（附件/对象存储按租户前缀），Silo 不进入本期**；把资源投入到"agent-grade guardrails"，而不是提前拆实例。

### 10.5 落地清单：把隔离做成智能体可安全操作的系统

| 层 | 措施 | 状态 |
|---|---|---|
| 运行时（读） | `tenant_condition` / `apply_tenant_scope` 列探针收口；后续在 DataSource 层做 RLS 式兜底 | 进行中（6 模块已收口） |
| 运行时（写） | 写前校验 `old_data['tenant_id']`；INSERT 强制覆盖租户；动态表名同样注入谓词 | 已完成拦截器，动态 SQL 待补 |
| 静态护栏 | 升级口径：动态表名、f-string、INSERT/UPDATE/UPDATE-DELETE 计数，基线只减不增 | 待办 G1 |
| 智能体运维 | 默认只读副本排障；生产写操作 dry-run + 影响行数上限 + 租户白名单（canary tenant）；独立最小权限账号 | 待建 |
| 迁移 | expand/contract + schema registry 单一真源 + 锁风险检查 + 每步可回滚 | 部分具备（生成器/快照） |
| 可观测性 | 日志、Trace、慢查询统一带 `tenant_id`；跨租户访问单独审计 | 部分具备（审计表） |
| 发布 | 指定 canary 租户（建议 tenant 1）先验收，再全量 | 待建 |

### 10.6 升级 Silo 的触发条件（量化，任一成立）

1. 合同/合规要求物理隔离（数据驻留、审计隔离）。
2. 单租户数据量或写入占比超过阈值（建议：单租户 > 40% 写入或 > 20 GB）。
3. 发生一次已确认的跨租户泄漏事故，且根因无法用谓词/护栏消除。
4. 大客户要求独立备份/独立恢复 SLA。

升级路径已预留：`meta/core/tenancy.resolve_tenant_db(tenant_id)`（当前恒返回主库）+ 附件按租户前缀，先走 Bridge（附件/大对象），再评估整库 Silo。

### 10.7 与既有决策的关系

- **决策 18 不变**：Pool 默认、Silo 为 P4 大客户/合规档。
- **新增约束**：在智能体参与 coding/ops 的前提下，P2 收尾必须包含"护栏口径升级（G1）"与"智能体运维最小权限规范"，否则 Pool 的爆炸半径风险不可接受。
- **新增结论**：不因智能体参与而改用 Silo；改为把隔离能力做成**机器强制**（拦截器 + SQL 守卫 + 静态护栏 + 数据库层兜底）。

**本轮来源（2026-11-19 抓取）**

- AWS — Building multi-tenant agents with Amazon Bedrock AgentCore（silo/pool/bridge）：https://aws.amazon.com/blogs/machine-learning/building-multi-tenant-agents-with-amazon-bedrock-agentcore/
- Multi-Tenant AI Agent Platforms: Isolation Patterns for the LLM Era：https://niteagent.com/blog/multi-tenant-agent-platform-architecture-2026/
- Multi-Tenant Agent Architectures: Serving Many Customers from One Platform：https://www.padiso.ai/blog/multi-tenant-agent-architectures-serving-customers
- Multi-Tenant SaaS Architecture: Models and Tradeoffs (2026)：https://www.apex-logic.net/news/multi-tenant-saas-architecture-2026
- Database-as-Code: Multi-Tenant Schema Migrations (2026)：https://newsletters.techbytes.app/posts/database-as-code-multi-tenant-schema-migrations-2026/
- Prisma — Don't Let Your AI Agent Delete Your Production Database：https://www.prisma.io/blog/stop-your-ai-agent-dropping-your-database
- Prisma 8 Early Access（迁移历史即 git 历史）：https://www.prisma.io/blog/prisma-next-early-access-write-your-contract-prompt-your-agent-ship-your-app
- ballast-pg — Load-aware migration safety for the AI-agent era：https://www.npmjs.com/package/ballast-pg
- Microsoft Learn — Security overview for Azure SRE Agent（per-customer isolation）：https://learn.microsoft.com/en-in/azure/sre-agent/security-overview
- Azure SRE Agent — Restricting the environment：https://commandline.microsoft.com/azure-sre-agent-restricting-environment-ai-safety/
- Securing AI Agent with Least Privilege Connection Pooling Guardrails（RLS/事务级降权）：https://www.thinkmind.org/articles/securware_2026_1_20_38002.pdf
- Oracle — Deep Data Security Technical Brief（least privilege for AI agents）：https://www.oracle.com/a/ocom/docs/security/deep-data-security-technical-brief.pdf
