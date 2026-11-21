# 租户模型与多租户隔离方案（Spec）

> 状态：P0 已完成（契约冻结）/ P1 已完成（结构与迁移，临时库验证）/ P2 已完成（强制隔离）/ P2 补充项 G1–G6 已实现（2026-11-18，待全量回归）
> 日期：2026-11-17
> 关联文档：
> - `docs/spec_权限体系升级/13_organization_model_integration.md` §5.0（tenant 层既有草案）与 §4（A+B 形态）
> - `docs/ENTERPRISE_PLATFORM_CAPABILITY_PLANNING.md`（缺口 2：多租户隔离 MISSING）
> - `docs/TODO_LONGTERM.md` 7.3（多租户隔离层）
> - `docs/platform/MULTI_PRODUCT_PLATFORM_ROADMAP.md`（应用轴 vs 租户轴、G7 库命名二维）
> - `docs/specs/spec-print-platform-2026-11-15.md`（print scope_type）
> - `docs/specs/spec-tenant-model-2026-11-17/industry-research.md`（行业头部产品租户模型对标）
> - `docs/specs/spec-tenant-model-2026-11-17/industry-research-agent-era-2026-11-21.md`（智能体作为开发/运维主体的趋势校验；修正"默认 Silo"为项目特定补偿策略）
> - `docs/specs/spec-tenant-model-2026-11-17/infrastructure-roadmap-2026-11-21.md`（隔离与多实例运维的基础设施路线图、分期与验收标准）
> - `docs/specs/spec-tenant-model-2026-11-17/infrastructure-deep-design-2026-11-21.md`（威胁模型、不变量、方案取舍与 ADR 的深入设计）
> - `docs/specs/spec-tenant-model-2026-11-17/industry-research-platform-giants-2026-11-21.md`（第三轮：Shopify/Salesforce/ServiceNow/Google 等 11 家头部平台一手架构对照；tenant≈domain 正名）
> - `docs/specs/spec-tenant-model-2026-11-17/architecture-rebaseline-2026-11-21.md`（**重新定基**：三问题解耦 + 四条原理；取代路线图的条目排序）
> - `docs/specs/spec-tenant-model-2026-11-17/infrastructure-items-industry-evidence-2026-11-21.md`（逐条基础设施项的一手行业对照与判定）
> - `docs/specs/spec-tenant-model-2026-11-17/sqlite-migration-feasibility-2026-11-21.md`（搬迁可行性实测：停机窗口、审计增量覆盖）
> - `docs/specs/spec-tenant-model-2026-11-17/tenant-shard-out-runbook-2026-11-21.md`（单租户拆出 runbook：前置、冻结、对账、回滚）
> - `docs/specs/spec-tenant-model-2026-11-17/db-native-multitenancy-2026-11-21.md`（数据库原生 Pool/Silo 能力与「上层无感」三档；PG RLS / Oracle App Containers 对照）
> - `docs/specs/spec-tenant-model-2026-11-17/cross-instance-process-design-2026-11-21.md`（流程跨实例/跨租户拆分：契约在开发期、绑定在部署期）
> - `docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md`（跨实例对象身份与协作规范：uid 格式 / exchangeable / 验收标准）

---

## 0. 结论摘要（TL;DR）

1. **现状不是"多租户"，也不只是"完全没做"**：`tenant_id` 只真实存在于属性字典域的 4 张表（`attribute_definitions` / `attribute_scopes` / `batch_attribute_values` / `party_attribute_values`），语义是"平台层（0）vs 租户私有层（N）"，**不是业务数据隔离**。业务单据表、用户表、组织表、附件/通知/打印/审计表均无 `tenant_id`。
2. **当前真正的隔离轴是 `org`**：`orgs.parent_id`（内部组织树）+ `org_data_permissions`（含 `inherit_to_children`）+ `DataPermissionInterceptor`。`org_scope` 已废弃，**外部伙伴不由 org 承载**，而由 `parties` + `party_relations`（客户/供应商角色 + 法人域）承载。org 是租户内业务实体，不能替代租户边界。
3. **推荐方案：共享库（Pool）+ 行级 `tenant_id` 强制隔离**，理由：SQLite 无 schema 隔离能力、单实例部署、已有统一拦截器链可挂强制谓词、已有属性域"平台 vs 租户"分层习惯可复用；Silo（一租户一库文件）仅作为后续大客户部署选项，通过数据源路径解析预留，不在本期实现。
4. **关键设计取舍**：`tenant_id = 0` 保留给"平台层"（与属性字典一致且不可登录），业务租户从 **1（self）** 开始；本期元数据与权限"定义"仍平台级共享，只隔离业务数据与身份数据；管理员**不跨租户**。
5. **强制点必须落在框架层而非业务代码**：`TenantIsolationInterceptor`（查询注入 + 写入强制/校验 + 结果复核）＋ `meta/core/tenancy.py` 表分类清单＋静态扫描测试（防 raw SQL 绕过）。仅靠 DataPermissionInterceptor 不够：它对 admin 直接 return，且很多服务层走 raw SQL。
6. **行业对标验证了该路线**：Salesforce（元数据内核按 Org ID 每次查询强制）、Atlassian（Tenant Context Service）、Workday（OMS 按 tenant 隔离）都是"共享基础设施 + 查询层强制租户上下文"；Dataverse 的 Environment、SAP Private 属独立环境思路，代价是迁移与跨租户报表成本。详见 `industry-research.md`。
7. **部署与集成单独成为控制面**：应用/实例/放置/合同/外部系统按 §3.7 建模（一实例可装多应用、跨实例靠全局 `global_id`）；控制面是独立 bounded context，不进业务 YAML；按 §3.8 的单一事实矩阵与 R1–R3 收敛——派生项不落库、类型字段引用元数据、schema 由单一真源生成。

---

## 1. 现状盘点（带证据）

### 1.1 架构与请求链路

- 前端 Vue3（3006）/ 后端 Flask + Waitress + SQLite（3010），元数据 YAML 驱动（`meta/schemas/*.yaml`），快照 `meta/schemas/generated_schema.sql` 由 `meta/tools/sync_schema.py` 生成并在 CI 校验（`.github/workflows/schema-check.yml`、`meta/tools/sync_schema.py:34,334`）。
- 认证：httpOnly cookie，`meta/api/auth_api.py:235` 仅写 `session['user_id'] = row[0]`；**会话中没有租户维度**。
- 动作链路：`meta/core/bo_framework.py:131-138` `set_user_context()` 维护 `_user_context`（user_id/user_name/ip/trace_id），`:174-180` 以 `**self._user_context` 构造 `ActionContext`；`meta/core/action_executor.py:1196-1202` 另有一条构造路径。`ActionContext` 字段（`meta/core/action_context.py:69-75`）无 `tenant_id`。
- 拦截器：`PermissionInterceptor → DataPermissionInterceptor → …`（`meta/core/app_builder.py:206,237`；`meta/server.py:524,554`）。

### 1.2 `tenant_id` 的真实分布（全仓仅 4 张业务表 + 若干占位）

| 位置 | 事实 | 语义 |
|---|---|---|
| `generated_schema.sql:145-163` `attribute_definitions` | `tenant_id INTEGER NOT NULL DEFAULT 0` | 0=平台级定义，N=租户私有定义 |
| `generated_schema.sql:166-172` `attribute_scopes` | 同上 | 作用域也分层 |
| `generated_schema.sql:245-249` `batch_attribute_values` | 同上 | 值行带租户 |
| `generated_schema.sql:2099-2103` `party_attribute_values` | 同上 | 值行带租户 |
| 索引 | `:4690` `(tenant_id, code)` 唯一；`:4695` `(tenant_id, attribute_id, scope_type, scope_ref)` 唯一；`:4724`、`:5217` 值表唯一 | 已按租户分层建键 |
| 解析逻辑 | `meta/core/attribute_provider.py:8-9` 注释明确"item_attribute_values 无 tenant_id，有 org_id"；`:199-230` 查询 `tenant_id IN (0, ?)` 且租户层优先；`:360-381` 定义加载同口径 | 运行时已实现"平台兜底、租户覆盖" |
| 写入校验 | 测试 `meta/tests/test_attribute_dictionary.py:457-461` 断言 `attribute_tenant_mismatch` | 已有越租户写入拒绝的先例 |
| 审计/系统字段 | `meta/services/audit_service.py:676-679` 与 `meta/core/system_field_loader.py:29` 把 `tenant_id` 排除 | 视为机械字段 |
| 其他占位 | `meta/core/task_handler.py:23`、`meta/core/enums/interfaces.py:28` 有可选 `tenant_id` 参数；`meta/core/action_executor.py:374` 在变量插值中排除 `tenant_id` | 预留但未贯通 |

**结论**：属性域的 `tenant_id` 是"配置分层键"，可直接复用为租户键；但**没有任何业务单据/主数据表带它**，也没有 `tenants` 表（`generated_schema.sql` 中不存在 `CREATE TABLE tenants`）。

### 1.3 现有的"类租户"隔离轴：org + 数据权限

- `orgs`（`generated_schema.sql:2011-2026`）：`code UNIQUE`、`org_type(department/team/division/company)`、`org_scope(internal/external)`、`parent_id`（组织树）。
- `org_data_permissions`（`:2029-2037`）：`org_id + resource_type + resource_id + permission_level + inherit_to_children`。
- `users`（`:4180-4202`）：有 `primary_org_id`，**无 tenant_id**；`username UNIQUE`。
- `DataPermissionInterceptor.before_action`（`meta/core/interceptors/data_permission_interceptor.py:245-303`）：
  - 只处理查询动作；`AUTH_ENABLED` 关闭或 `_is_admin(context)` 为真时**直接 return**；
  - 通过 `context.extra['query_conditions'].append({'type':'raw','expr':…,'params':[…]})` 注入 AND 条件（`:351-357`）；
  - 双路径：legacy 维度范围（`permission_set_dimension_scopes`）与 feature flag `effective_intents_enabled`（`:260-268`，`permission_set_effective_intents`）。
- `WriteScopeInterceptor`（`meta/core/interceptors/write_scope_interceptor.py:396`）只覆盖写动作。
- RLS 模块（`rls/enforce.py:1-22,80-122`）：YAML 规则 + 角色行过滤，设计为"可选集成、0 改现有拦截器"，**默认未接入主链路**。

**结论**：org 是租户内的数据范围轴，不能当租户边界；DataPermissionInterceptor 的"admin 直通"语义与租户硬边界冲突，租户过滤必须在它之前独立执行。

### 1.4 配置与平台能力的 scope 现状

- 打印模板：`meta/schemas/print_template.yaml:113-122` 有 `scope_type`（默认 `system`，描述 `system / tenant / org`）与 `scope_id`；服务层 `meta/services/print_template_service.py:324,448` 已接收/回填 scope；前端 `PrintPlatform.vue` 已有 系统/租户/组织 文案。**但 tenant 分支未按当前租户解析**。
- 控制参数：`meta/schemas/control_parameter_value.yaml:6-17` 的维度是 `org_id/document_type_id/line_type_id/item_group_id`，按 specificity 首命中；**无 tenant 维度**（tenant 应作为硬前置过滤而非具体度）。
- 附件/通知/打印运行/审计：`attachment*.yaml`、`notification_delivery.yaml`、`print_run.yaml`、`print_binding.yaml` 均无 `tenant_id`；`change_event_dispatcher.py:12` 的 `tenant_access_token` 是飞书应用 token，与多租户无关。

### 1.5 文档中已有的租户设计

- `docs/spec_权限体系升级/13_organization_model_integration.md:148-155`：`tenant.yaml(id, code, name, tenant_type(platform/self/customer))`；业务数据表带 `tenant_id`；未启用时唯一 self 租户兜底；`:377-390` 明确 `tenant`（隔离容器）与 `org`（业务实体）分开，A=单 self 租户、B=多客户租户，跨租户关系走 `org_relationship`。
- `docs/ENTERPRISE_PLATFORM_CAPABILITY_PLANNING.md:139-147`：多租户隔离列为缺口 2，当前"单租户架构，所有数据在同一数据库实例"。
- `docs/TODO_LONGTERM.md:157`：7.3 多租户隔离层（sub_domain/team/scene）3d，优先级中。
- `docs/platform/MULTI_PRODUCT_PLATFORM_ROADMAP.md:249`：行业按租户切、我们按应用切；`:261` G7：库命名应预留 `<tenant>/<app>` 二维。

### 1.6 差距清单（已实现 / 占位 / 缺失）

| 能力 | 状态 | 说明 |
|---|---|---|
| 租户实体表 | 缺失 | 无 `tenants` 表、无租户生命周期 |
| 业务数据行级隔离 | 缺失 | 业务表无 `tenant_id` |
| 会话/上下文租户 | 缺失 | session 只有 user_id |
| 强制过滤点 | 部分 | 有拦截器链与 raw 条件注入机制，但无租户谓词、admin 直通 |
| 配置分层 | 部分 | 属性字典已支持 0/N；打印 scope 占位；控制参数无 tenant |
| 平台能力隔离 | 缺失 | 附件/通知/任务/事件/审计无租户 |
| 跨租户协同 | 设计有 | `org_relationship` 概念，未实现 |
| 迁移/运维 | 缺失 | 无租户 provisioning、无配额/计费 |
| 文档 | 部分 | §5.0 有草案，缺落地设计（本文补） |

### 1.7 行业对标结论（详见 `industry-research.md`）

| 产品 | 租户单元 | 隔离实现 | 对本项目的启示 |
|---|---|---|---|
| Salesforce | Org | 元数据内核按 Org ID **每次查询**强制 | 租户过滤必须在框架层每查询生效 |
| SAP S/4HANA Cloud | Tenant/Client | Public 逻辑隔离 / Private 专属环境 | tenant 0 可作参考租户（类比 client 000） |
| ServiceNow | Instance(+Domain) | 实例隔离；域分离连 join 都要加域条件 | 只过滤主表必漏，join/关联必须覆盖 |
| Microsoft Dataverse | Environment | 环境独立库 + Business Unit + Role | "身份租户"与"数据环境"可分离 |
| Oracle NetSuite | Account | Account → Subsidiary 树 | 租户内多法人用 org 树，不要当租户 |
| Workday | Tenant | OMS 隔离；user 只属一个 tenant | `users.tenant_id` 一对一绑定 |
| Atlassian | Tenant context | TCS 集中租户上下文 | `ActionContext.tenant_id` 即轻量 TCS |
| AWS SaaS Lens | 逻辑租户 | Pool/Bridge/Silo；pooled 必须运行时作用域 | 本项目 Pool + 附件可 Bridge |
| 用友 BIP | 租户 | 共享平台 + 数据隔离 + **租户群** | 跨租户协作需独立能力域 |
| 金蝶星瀚 | 租户 | 集团/子公司独立租户 + 协同平台 | 主数据分发是 P4 需求 |
| 飞书 | tenant_key | 企业唯一标识 + tenant_access_token | 外部租户映射到内部 tenant_id |

**共性反模式**：把组织当租户、只加字段不做强制过滤、只过滤主表漏 join、保留全局唯一键、元数据过早按租户分叉、异步链路无租户上下文、运维跨租户无审计（详见 §10.2）。

---

## 2. 目标与非目标

### 2.1 目标

1. 定义可落地的租户实体、隔离键与生命周期（平台/本企业/客户三类租户）。
2. 业务数据（主数据、单据、扩展值、附件、通知、审计、打印、任务、事件）按 `tenant_id` 硬隔离，**默认拒绝跨租户**。
3. 复用现有拦截器链与元数据体系，**不重写权限系统**；租户过滤与 org 数据范围是 AND 关系。
4. 现有库平滑升级：存量数据全部归入 `self` 租户（id=1），零停机、可回滚（加列不删列）。
5. 给出分阶段计划与可执行的验证/防回归措施（含 raw SQL 绕过检测）。

### 2.2 非目标（本期不做）

- 租户级元数据覆盖（同一 BO 不同租户不同字段/表单）——列为 P4 backlog。
- 租户级权限"定义"隔离（每租户独立角色/权限集）——P1 仍平台共享，仅分配关系按租户收口。
- 配额、计费、租户自助开通门户、Silo 一租户一库的实际部署。
- 跨租户业务网络（`org_relationship` 跨 tenant 的显式共享规则）。
- 替换 SQLite / 引入行级数据库安全策略（Postgres RLS）。
- **跨云多活、跨云数据同步与跨云灾备**：本期"多云"只到"部署单元可落在任一云、按实例/区域拆分"这一层，不做同一租户跨云双写或自动切换（详见 §3.7.7）。
- **外部异构系统接入**（SAP/EDI/第三方 WMS/TMS/银行/税控）：本期只做模型预留，P5 独立立项（详见 §3.7.8）。

---

## 3. 概念模型与命名（决策）

### 3.1 三个维度不可混用

| 概念 | 角色 | 表 | 示例 |
|---|---|---|---|
| `tenant` | **隔离容器**（数据边界） | `tenants` | 平台、本企业、客户 A |
| `org` | 租户内的**业务实体**（组织树/法人/部门） | `orgs`（新增 `tenant_id`） | 供应链事业部、华东工厂 |
| `domain/sub_domain` | **元数据分类**（业务领域） | `domains`/`sub_domains` | 销售、采购 |

对齐 SAP：Client(isolation) vs Company Code(org)；Salesforce：Org(tenant) vs Account(org)。禁止把 org 当租户，也禁止把 tenant 塞进 org 树。

### 3.2 租户类型与 ID 约定

- `tenant_type`：`platform`（平台层，保留能力域如公共属性字典/平台元数据）、`self`（本企业，默认业务租户）、`customer`（外部客户租户，形态 B）。
- **`tenant_id = 0` 恒定表示平台层**（与属性字典 `tenant_id=0` 完全一致），该行存在于 `tenants` 表但不允许登录。
- **业务租户从 1 开始**；首个 `self` 租户固定 `id = 1`，存量数据全部回填 1。
- 属性域 4 张表**沿用原语义**：0=平台共享定义，1=本企业私有定义，N=租户私有；本期迁移**不改动**这 4 张表的数据。
- 会话/上下文中的租户：`session['tenant_id']`、`ActionContext.tenant_id`、`g.tenant_id`，类型均为 int。
- tenant 0 类比 SAP client 000 / 参考租户：只承载平台模板、公共字典与平台运维，**不可登录、不承载业务单据**。
- 外部租户标识（如飞书 `tenant_key`）通过集成凭据表映射为内部 `tenant_id`（`external_tenant_key → tenant_id`），不得在集成层另建租户概念；现有 `tenant_access_token` 是外部租户凭证，不是本项目租户身份。

### 3.3 A/B 形态

- 形态 A（当前）：只有 `self` 租户；客户/供应商由 `parties` 承载（外部记录 `source` 为空，经 `party_archive` 对外），并通过 `party_relations`（role=customer|vendor、`le_org_id` 法人域）与我方 `org` 建立关系。`orgs.org_scope` 已废弃，**不得再用 `org(org_scope='external')` 表达外部伙伴**。
- 形态 B（未来）：客户升级为 `customer` 租户，拥有独立 org 树/用户/数据；跨租户关系由 `org_relationship` 显式建模（P4）。
- 同一套代码，差别只是 `tenants` 行数与登录映射。

### 3.4 租户环境（本期只预留）

行业标配是"生产租户 + 沙箱/实施租户"（Salesforce Sandbox、Dataverse Environment、Workday Implementation Tenant、SAP Client Copy）。本期**不建环境表**，只做设计预留：
- `tenants` 后续可扩展 `environment` 字段或"环境租户成对"模型，且不破坏现有唯一键设计；
- 元数据/打印模板发布未来可先落沙箱租户验证，再发布生产；
- 任何环境能力都不得绕过 tenant 边界。

### 3.5 网络型业务（营销网络 / 多级供应）的建模边界

**结论：营销网络与多级供应用"单 tenant + 多级 org/party 网络"，不用"每级一个 tenant"。** 依据见 `industry-research.md` §5（SAP Commerce B2B Unit、Adobe Commerce Company Hierarchy、Shopify Company/Location、commercetools Business Unit、NetSuite Subsidiary、Dynamics 365 Customer Hierarchy）。

| 网络要素 | 承载者 | 本期是否改动 |
|---|---|---|
| 我方内部组织（事业部/大区/工厂/销售组织） | `orgs` + `org_functions` | 仅加 `tenant_id` |
| 外部伙伴（经销商/供应商/承运商） | `parties`（`source` 为空）+ `party_archive` | 仅加 `tenant_id` |
| 客户/供应商角色与法人域 | `party_relations`（`role`、`le_org_id`） | 仅加 `tenant_id` |
| 伙伴层级分组 | `party_groups`（`parent_id` + `role_scope`） | 仅加 `tenant_id` |
| 层级可见性 | `org_data_permissions.inherit_to_children` | 沿用 |
| 多级供应路径（我方→一级→二级） | 后续新增独立关系实体 | 本期不做 |

**升格为 tenant 的 4 条硬判据**（满足任一）：① 独立登录域/管理员/密码策略；② 独立订阅与计费主体；③ 独立元数据/工作流定制；④ 数据主权或强合规隔离要求。

**禁止**：把经销商塞进 `orgs`；为每个层级节点开 tenant（会丢失统一价目/库存/信用与合并报表）。多级供应路径不复用 `orgs.parent_id`。

### 3.6 部署层次：instance / tenant / org 不是同一条线

| 层 | 概念 | 本项目 | 与 tenant 的关系 |
|---|---|---|---|
| 基础设施 | Region / AZ / 云账号 / 主机 | 单机或容器 + 反向代理 | 与租户无关 |
| **部署单元** | **Instance**：一次运行的进程 + 一份代码 + 一份存储 | Flask + Waitress + SQLite 单实例 | **Pool: 1 instance : N tenant；Silo: 1 : 1** |
| **隔离单元** | **Tenant**：数据与合同边界 | `tenants` + 行级 `tenant_id` | — |
| 域内组织 | Org / Party | `orgs` / `parties` | 1 : N |
| 环境 | prod / sandbox | 本期不建 | **与 tenant 正交**，是租户的平行副本 |

三条口径：
- **instance 是运行时/发布概念，tenant 是数据/合同概念**：两者是映射关系（1:N 或 1:1），不是天然父子。
- **"instance 在 tenant 上一层"只在 Pool 下成立**；Silo 下 instance 与 tenant 1:1（ServiceNow 式"一客户一实例"），此时说"instance 就是 tenant"也成立。
- **环境不是层级，是平行副本**（Salesforce Sandbox = Org 的副本；Dataverse Environment 同理）。多环境不改变 tenant 边界。

本项目本期：**单 instance、多 tenant、单 DB（Pool）**；Silo 仅预留为"每租户一个 DB 文件"，届时 1 instance 承载 N 个 DB 文件仍属 Pool 变体，真正的一租户一实例不在本期范围。

### 3.7 部署拓扑与跨实例 / 跨租户集成

**四个概念，别压成一个**：

| 概念 | 说明 | 基数 |
|---|---|---|
| Application（应用） | WMS / ERP / … 的能力包（元数据包 + 版本） | 1 应用 : N 实例（多对多） |
| Instance（部署实例） | **平台版本**的一次运行（进程 + 存储 + 端点），可安装多个应用 | 1 实例 : N 租户（Pool） |
| Tenant（租户） | 数据与合同边界；**可被放置到多个实例**（多应用） | 1 租户 : N 放置 |
| Placement（放置/订阅） | `tenant × application × instance` + 有效期 + 状态 | 多对多 |

用户示例的正确表达：

| instance | platform_version | 已安装应用（instance_applications） | 放置的租户 |
|---|---|---|---|
| inst-1 | 2026.11 | WMS 1.4 | A, B |
| inst-2 | 2026.11 | ERP 2.1 | C |

若 A 也要用 ERP：新增放置 `(A, ERP, inst-2)`，**A 的 tenant_id 不变**，不是"A 变成另一个租户"。
若后续把 ERP 装到 inst-1（同一平台版本），只需新增 `instance_applications` 行，放置改指向 inst-1，租户数据不动。

**控制面 vs 数据面**：
- 控制面（platform tenant 0 或独立小库）：`applications` / `instances` / `instance_applications` / `tenants` / `tenant_placements` / `integration_contracts`。
- 数据面（每个 instance）：业务数据只带 `tenant_id`；**instance 不是行级过滤维度**，只是放置属性。

**集成分两类，语义不同**：

| 类型 | 例子 | 语义 | 实现 |
|---|---|---|---|
| 同租户跨应用 | A 的 WMS ↔ A 的 ERP | 租户内集成 | 全局 `tenant_id` + 业务键；API / 事件 |
| 跨租户协作 | A 的 WMS ↔ B 的 WMS（调拨） | 显式跨租户 | `integration_contract` + 授权 + 审计（P4 租户群） |

同一 instance 内 vs 跨 instance，只改变传输方式（本地调用 vs HTTP/消息），**不改变隔离语义**。

**三条红线**：
1. 隔离仍按 `tenant_id`；禁止用 `instance_id` 做业务行范围。
2. 应用能力用 placement/entitlement 表达；禁止把 `app` 写成 `tenants` 的字段。
3. 租户标识跨实例必须唯一：推荐 `tenants.global_id`（UUID），本地自增 `id` 只在本 instance 内有效；禁止用本地 id 做跨实例外键。

本期：单 instance 不受影响；**P1 建 `tenants` 时预留 `global_id`**；控制面表与部署调度放 P4（T4.10）。

#### 3.7.1 对象关系

```
applications 1 ── N instance_applications N ── 1 instances
applications 1 ── N tenant_placements N ── 1 tenants
instances    1 ── N tenant_placements
tenant_placements ── integration_contracts
                     (source: tenant × application → target: tenant × application)
```

- 控制面对象：`platform_releases` / `app_packages` / `metadata_packages`（不可变包，版本真源）＋ `applications` / `instances` / `instance_applications` / `tenants` / `tenant_placements` / `integration_contracts` / `key_mappings`
- 数据面对象（每 instance）：`integration_outbox` / `integration_inbox`
- `instances` 只描述"一次部署"（平台版本、区域、端点）；**装了哪些应用由 `instance_applications` 表达**，不写死在实例上。

#### 3.7.2 控制面对象字段

**`applications`（应用目录）**

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | — |
| `code` | VARCHAR(30) | UNIQUE | `wms` / `erp` / `scm` |
| `name` | VARCHAR(100) | NOT NULL | 显示名 |
| `category` | VARCHAR(30) | NOT NULL | warehouse / erp / supply_chain |
| `current_version` | VARCHAR(30) | NOT NULL | 当前稳定版本 |
| `min_supported_version` | VARCHAR(30) | NOT NULL | 低于此版本不允许新放置 |
| `status` | VARCHAR(20) | active / deprecated | — |

**`instances`（部署实例）**

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | — |
| `code` | VARCHAR(60) | UNIQUE | `inst-cn-01` |
| `platform_version` | VARCHAR(30) | NOT NULL | 平台代码基线版本（不是应用版本） |
| `region` | VARCHAR(30) | NOT NULL | 数据驻留区域 |
| `endpoint` | VARCHAR(200) | NOT NULL | 内部/外部基址 |
| `deployment_mode` | VARCHAR(20) | pool / bridge / silo | 与 ADR-1 对齐 |
| `storage_ref` | VARCHAR(200) | NOT NULL | DB 路径/DSN，**不下发前端** |
| `capacity_tenants` | INTEGER | NULL | 容量上限，用于调度 |
| `status` | VARCHAR(20) | provisioning / active / degraded / offline / retired | — |
| `last_heartbeat_at` | DATETIME | NULL | 健康与漂移检测 |
| `config_hash` | VARCHAR(64) | NULL | 版本/配置漂移比对 |

索引：`uk_instances_code(code)`、`idx_instances_status(status)`

**`instance_applications`（实例已安装应用）**

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | — |
| `instance_id` | INTEGER | FK → instances | — |
| `application_id` | INTEGER | FK → applications | — |
| `version` | VARCHAR(30) | NOT NULL | 该应用在此实例的实际版本 |
| `installed_at` | DATETIME | NOT NULL | — |
| `status` | VARCHAR(20) | active / disabled / upgrading | — |

约束：`UNIQUE(instance_id, application_id)`；放置前校验"应用已安装且版本 >= `min_supported_version`"。
行业依据：Dynamics 365 多应用环境、SAP EWM Embedded（同系统）都是"一部署多应用"，见 industry-research.md §6。

**不可变包（版本真源，只增不改）**

| 对象 | 关键字段 | 说明 |
|---|---|---|
| `platform_releases` | `id`、`version`、`git_sha`、`schema_version`、`package_hash`、`released_at` | 一次平台发布 |
| `app_packages` | `id`、`application_id`、`version`、`package_hash`、`min_platform_version`、`released_at` | 应用包 |
| `metadata_packages` | `id`、`version`、`scope (platform/app)`、`package_hash`、`based_on`、`released_at` | 元数据包，可叠加 |

规则：三者只增不改；`instances.platform_version`、`instance_applications.version`、`placement.metadata_version` 只是**引用/hash 快照**，运行期不得修改包内容（R3）。

**`tenants`（全局注册表；每个 instance 保留本地镜像）**

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | **本地 id，仅本 instance 有效** |
| `global_id` | CHAR(26) | UNIQUE NOT NULL | **ULID，跨实例唯一身份** |
| `code` | VARCHAR(60) | UNIQUE | 业务编码 |
| `name` | VARCHAR(200) | NOT NULL | — |
| `tenant_type` | VARCHAR(20) | platform / self / customer / partner | — |
| `status` | VARCHAR(20) | provisioning / active / suspended / closed | — |
| `region` | VARCHAR(30) | NOT NULL | 数据驻留（权威） |
| `allowed_regions` | VARCHAR(200) | NOT NULL | 允许放置的区域码，逗号分隔；放置时强校验 |
| `parent_tenant_id` | INTEGER | FK → tenants, NULL | 主归属（单亲）；多归属/经销商网络用 `tenant_groups`（§3.7.9） |
| `billing_ref` | VARCHAR(100) | NULL | 计费主体引用（非凭证） |

**`tenant_placements`（放置/订阅）**

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | — |
| `tenant_id` | INTEGER | FK → tenants | — |
| `application_id` | INTEGER | FK → applications | — |
| `instance_id` | INTEGER | FK → instances | — |
| `scope_type` | VARCHAR(20) | NOT NULL DEFAULT 'default' | default / region / org |
| `scope_ref` | VARCHAR(60) | NOT NULL DEFAULT '' | 区域码或 org_id（default 时为空串） |
| `metadata_version` | VARCHAR(30) | NULL | 该放置绑定的元数据/配置版本 |
| `config_snapshot_ref` | VARCHAR(100) | NULL | 配置快照引用（发布/回滚用） |
| `status` | VARCHAR(20) | provisioning / active / migrating / suspended / decommissioned | — |
| `effective_from` | DATETIME | NOT NULL | 生效时间 |
| `effective_to` | DATETIME | NULL | 迁移/退订截止 |
| `plan_code` | VARCHAR(30) | NULL | 版本/套餐 |
| `quota_json` | TEXT | NULL | 配额快照（权威见 `subscriptions`/`entitlements`，§3.8.1） |

约束：`UNIQUE(tenant_id, application_id, scope_type, scope_ref) WHERE status='active'`（部分唯一索引）；迁移期允许 `migrating` 与 `active` 并存。

**`integration_contracts`（集成合同）**

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | — |
| `code` | VARCHAR(60) | UNIQUE | 合同编码 |
| `scope_type` | VARCHAR(30) | intra_tenant_cross_app / cross_tenant | 两类语义 |
| `source_tenant_id` / `source_application_id` | INTEGER | FK | 发起侧 |
| `target_tenant_id` / `target_application_id` | INTEGER | FK | 接收侧 |
| `direction` | VARCHAR(20) | one_way / two_way | — |
| `object_types` | TEXT | JSON 数组 | item / inventory / transfer_order / purchase_order |
| `protocol` | VARCHAR(20) | rest / event / file | — |
| `auth_mode` | VARCHAR(20) | api_key / oauth2 / signed_jwt / mtls | — |
| `credential_ref` | VARCHAR(100) | NOT NULL | 密钥引用，**不存明文凭证** |
| `runtime_kind` | VARCHAR(20) | embedded / ipaas / esb / none | 运行时由谁执行（§3.7.10） |
| `runtime_ref` | VARCHAR(120) | NULL | iPaaS flow / API 标识 |
| `runtime_version` | VARCHAR(30) | NULL | 运行时版本，与合同版本对齐 |
| `runtime_region` | VARCHAR(30) | NULL | 运行时区域，须在 `allowed_regions` 内 |
| `status` | VARCHAR(20) | draft / active / suspended / revoked | — |
| `approved_by_source` / `approved_by_target` | VARCHAR(100) | NULL | 跨租户必须双方审批 |
| `effective_from` / `effective_to` | DATETIME | — | — |

约束：`scope_type='cross_tenant' ⇒ source_tenant_id <> target_tenant_id`；`UNIQUE(source_tenant_id, target_tenant_id, source_application_id, target_application_id, scope_type)`。

**`key_mappings`（跨系统业务键映射；合并原 `external_key_map` 与 `external_identifiers`）**

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | PK | — |
| `tenant_id` | INTEGER | FK → tenants | 映射只在租户内有效 |
| `entity_type` | VARCHAR(30) | NOT NULL | **引用元数据对象类型**（R2），禁止自由文本 |
| `system_kind` | VARCHAR(20) | internal_app / external_system | 对方类型 |
| `system_ref` | VARCHAR(60) | NOT NULL | 应用 `code` 或 `external_systems.code` |
| `external_key` | VARCHAR(100) | NOT NULL | 对方系统内的业务键 |
| `internal_id` | INTEGER | NULL | 我方业务行 id（**仅本实例有效**，不跨实例外键） |
| `direction` | VARCHAR(20) | inbound / outbound | 映射建立方向 |
| `status` | VARCHAR(20) | active / inactive | — |

约束：`UNIQUE(tenant_id, entity_type, system_kind, system_ref, external_key)`。**跨系统不 join 本地 PK，只认业务键**；同一事实只此一张表，禁止双写。

#### 3.7.3 数据面对象（每 instance）

| 表 | 关键字段 | 作用 |
|---|---|---|
| `integration_outbox` | `tenant_id`、`contract_id`、`message_type`、`payload`、`idempotency_key` UNIQUE、`status`、`attempts`、`next_retry_at` | 至少一次投递，失败重试 |
| `integration_inbox` | `tenant_id`、`contract_id`、`external_message_id`、`idempotency_key` UNIQUE、`payload`、`status`、`received_at` | 幂等消费，防重复入账 |

#### 3.7.4 不变量（实现与评审共用）

1. 一个租户对同一应用**只能有一个 active placement**；迁移期用 `migrating` 并存，切换后旧行置 `decommissioned`。
2. `cross_tenant` 合同必须双方审批，且 source ≠ target；单方直连视为越权。
3. **业务行只认本地 `tenant_id`**；**集成报文只认 `global_id`**。
4. `instance_id` 只用于路由与放置，**永远不参与业务行过滤**。
5. 跨应用关联只走 `key_mappings` 的业务键，禁止用两边自增 PK 对齐。
6. 放置前校验：`instance_applications` 中存在该应用且 `version >= application.min_supported_version`。
7. 跨实例入站请求必须携带签名声明（`global_id` + `application` + `contract_id` + scopes），实例侧校验合同状态为 `active`。

#### 3.7.5 典型流转：A 同时使用 WMS + ERP

1. **开通**：全局注册 `A（global_id=01H...）` → 放置 `(A, WMS, inst-1)`、`(A, ERP, inst-2)` → 两个实例各自建立本地租户镜像（同一 `global_id`、各自本地 `id`）。
2. **同租户跨应用**：合同 `intra_tenant_cross_app`，`(A,WMS) → (A,ERP)`；仓库/物料走 `key_mappings` 对齐。
3. **跨租户协作**：合同 `cross_tenant`，`(A,WMS) → (B,WMS)`，双方审批 + 审计。
4. **迁移实例**：`(A, WMS, inst-1)` 置 `migrating`，新放置 `(A, WMS, inst-1b)` 置 `provisioning`，数据迁移完成后旧行 `decommissioned`。

#### 3.7.6 与本期 P1 的接口

- `tenants` 本期即增加 `global_id CHAR(26) UNIQUE`、`region`、`parent_tenant_id`（见 §5.1），避免 P4 重建。
- 控制面表**不进本期业务库**；P4 建议独立 `control.db`（实例停机时仍可查放置关系）。
- 业务表仍然只加 `tenant_id INTEGER`，**不加** `global_id` / `instance_id`。

#### 3.7.7 "多云"口径：可移植部署 ≠ 跨云多活

| 能力 | 本期是否支持 | 说明 |
|---|---|---|
| 同一套代码部署到任意云（云厂商无关） | **是** | Flask + Waitress + SQLite，无云厂商 SDK 绑定 |
| 多实例、多区域部署（实例带 `region`） | **是（模型支持）** | 控制面 `instances.region` + 放置按实例解析 |
| 同一租户跨实例使用多应用（A 的 WMS/ERP 分属不同云） | **是（应用层集成）** | 走 `integration_contracts` + outbox/inbox，不做 DB 复制 |
| 同一租户跨云双写 / 多活 | **否** | SQLite 单写；无分布式事务、无冲突合并 |
| 跨云数据同步 / 灾备切换 | **否** | 无跨云复制、无自动故障转移 |
| 云原生托管能力（对象存储、KMS、消息队列） | **部分** | 附件当前是本地 FS；`credential_ref` 只是引用，未接 KMS |

三条结论：
1. **对外口径**：支持"多实例 / 多区域部署，可按需落在不同云"，**不支持"同一租户跨云多活"**。
2. 跨云集成的可靠边界是**应用层合同**（至少一次 + 幂等），不是数据库层；跨云延迟与合规需按租户 `region` 评估。
3. 若客户要求跨云灾备，属于 P5 级改造：对象存储抽象、消息中间件、KMS、SQLite → Postgres/分布式库、IaC 与流量切换，均不在本期。

#### 3.7.8 外部异构系统接入（P5，模型预留）

**结论：现有对象能表达"我方实例之间"的集成，不能直接表达外部异构系统。** 骨架可复用，但要补三层：**对方身份、协议/格式适配、键与对账**。

| 缺口 | 现状 | 需要补 |
|---|---|---|
| 对方身份 | 合同两侧必须是 `tenants` / `applications` 里的行 | `external_systems` 注册表 + 合同的 `source_kind / target_kind` |
| 协议 | 仅 rest / event / file | 增 soap / sftp / as2 / mq / edi / db-cdc |
| 报文格式 | 默认我方 JSON | `payload_format` + `integration_mappings`（canonical ↔ external） |
| 键对齐 | `key_mappings` 目前只覆盖我方应用之间 | 扩展 `system_kind='external_system'`，一张表统一（A7） |
| 可靠性 | 仅 `idempotency_key` | `external_message_id` / `correlation_id` / `sequence_no` / ack（如 EDI 997） |
| 治理 | 合同审批 | 证书与轮换、IP 白名单、限流、SLA、对账与差异处理 |

**最小预留（与既有集成模块对齐，不另起一套）**：

| 需求 | 复用（已有） | 扩展 | 新增 |
|---|---|---|---|
| 外部系统身份 | — | `integration_connection.external_system_id` | `external_systems`（业务身份） |
| 端点/协议/认证/重试 | `integration_connection`（channel_type/direction/endpoint/auth_type/secret_ref/timeout_ms/retry_max） | `tenant_id`、`owner_scope (platform\|tenant)`、`scope_org_id`、`credential_expires_at/last_rotated_at/rotation_owner` | 无（**不建 external_endpoints / credentials**） |
| 合同 | — | `integration_contracts` + parties + versions | 合同 |
| 订阅/编排 | `change_subscriptions`（已含 `connection_id`） | 增 `contract_id` | 无 |
| 出站投递 | `change_events` + `notification_deliveries` | 增 `contract_id`、`external_message_id`、`correlation_id`、`sequence_no`、`partition_key`、`payload_format`、`mapping_version` | 无（**不建 outbox**） |
| 批量入站 | `import_staging_rows` + `task_runs` | 按需加 `contract_id` | 无 |
| 单条/事件入站 | — | — | `integration_inbound_messages`（deliveries 的键是 event+subscription，装不下入站） |
| 映射 | `doc_flow` 三钩子（condition/transform/lookup_ref） | `mapping_ref` + `mapping_version`（发布哈希） | 无（**不建 integration_mappings**） |
| 外部键 | `key_mappings` | `system_kind='external_system'` | `key_mappings`（我方独有） |

**四条原则**：

- **内部 canonical 模型不变**，外部差异全部收敛到 adapter/mapping，禁止污染业务表。
- 外部系统视为**跨信任边界**，合同 + 审批 + 审计与 `cross_tenant` 同级。
- **禁止外部系统直连数据库或直查业务表**，只允许端点级 API / 文件 / 消息。
- 典型接入形态：SAP（OData / IDoc / RFC）、EDI（X12 / EDIFACT + AS2 / SFTP）、物流/银行/税控（REST / SFTP / 文件）、第三方 WMS/TMS（REST）。

本期不做，P5 独立立项；P4 建表按上述字段预留。行业对标（Salesforce Named Credential/External Data Source、ServiceNow IntegrationHub/Remote Tables、Dataverse 虚拟表、SAP 通信系统/通信场景、NetSuite `externalId`）一致：**外部系统必须是独立一等对象**，见 industry-research.md §7。

#### 3.7.9 对象模型评审：遗漏与补充

**A. 必须在 P4 建表前定（否则二次迁移）**

| # | 遗漏 | 不补的后果 | 补充 |
|---|---|---|---|
| A1 | **跨实例用户身份** | A 在 inst-1/inst-2 各有一行 `users`，SSO、权限、审计对不上 | `identity_providers` + `user_identities(global_user_id, instance_id, local_user_id, idp_subject)` |
| A2 | **放置多作用域** | A 在两个区域各一个 WMS 会被 `UNIQUE(tenant, app)` 挡住 | 已加 `scope_type + scope_ref`，唯一键改为 `(tenant, app, scope_type, scope_ref)` |
| A3 | **放置未绑元数据版本** | 元数据驱动平台，租户可能跑不同元数据版本，无法灰度/回滚 | 已加 `metadata_version`、`config_snapshot_ref` |
| A4 | **驻留一致性** | `tenants.region` 与 `instances.region` 冲突时无校验 | 放置时强校验；`tenants.allowed_regions` |
| A5 | **合同无版本** | 改字段即改语义，无法灰度和回滚 | `integration_contract_versions(contract_id, scope_hash, approved_by, effective_from)` |
| A6 | **凭证无生命周期** | `credential_ref` 只是字符串，证书过期/轮换无管理 | `credentials(provider, ref, expires_at, rotation_owner, last_rotated_at)` |
| A7 | **键映射两套** | `external_key_map` 与 `external_identifiers` 语义重叠，双写不一致 | 合并为 `key_mappings(system_kind, system_ref, entity_type, external_key, internal_id)` |
| A8 | **运维/支持访问无载体** | "平台运维通道"只有文字，无时限授权与审计 | `support_access_grants(tenant_id, operator, reason, expires_at, approved_by)` |
| A9 | **合同只支持两方** | 分销/广播是 1→N，两列 FK 表达不了 | `integration_contract_parties(contract_id, side, party_kind, tenant_id, application_id, external_system_id)` |

**B. P4 运维配套（控制面跑通后再加）**

| # | 遗漏 | 补充 |
|---|---|---|
| B1 | 死信与重放 | `integration_dlq` + `replay_requests` |
| B2 | 大文件/报文外置 | `payload_ref` + `file_transfers(checksum, size, ack_status)` |
| B3 | 顺序与分区 | outbox/inbox 增 `partition_key`（tenant + entity） |
| B4 | 对账 | `integration_reconciliations(period, matched, diff, status)` |
| B5 | 套餐与用量 | `plans`、`subscriptions`、`usage_records` |
| B6 | 租户群多归属 | `tenant_groups` + `tenant_group_members(role)`；`parent_tenant_id` 只作主归属 |
| B7 | 环境配对 | `env_pairs(prod_instance_id, sandbox_instance_id)`；placement 增 `environment` |
| B8 | 应用兼容矩阵 | `application_compatibility(platform_version, app_version, schema_version)` |

**C. 明确 P5 不做**：租户级备份/恢复与逻辑导出快照、数据保留与法务保留、BYOK/KMS、外部数据虚拟化（Remote Tables 式）。

**D. 评审结论**：A 类 9 项必须在 P4 建表前落定；B 类不预先全建，控制面先跑通"放置 + 合同 + 键映射"，其余按需增量迁移。A2/A3 本轮已直接修正到 `tenant_placements`。

### 3.7.10 与集成平台（iPaaS / ESB）的分工

**结论：业务合同归我们，运行时归集成平台。** 不自建 iPaaS，也不把合同交给 iPaaS。

#### 归属矩阵

| 我们的对象 | 集成平台对应 | 权威方 | 规则 |
|---|---|---|---|
| `integration_contracts` | 无对应（flow/API 不是业务合同） | **我们** | flow 必须引用 `contract_id` |
| `integration_contract_parties` | flow 参与者 | 我们 | — |
| `external_systems` | Connection / System | 我们（业务身份） | iPaaS 存连接实现，`platform_ref` 回指 |
| `external_endpoints` / `credentials` | Connector / Connection / Secret | **iPaaS + 密钥系统** | 我们只存 `endpoint_ref`，禁止复制凭证 |
| `integration_mappings` | DataWeave / Mapping / Transform | 共享 | 语义我们定，实现 iPaaS 做，版本对齐 |
| `key_mappings` | 无 | **我们** | 业务主数据键，iPaaS 不建第二份 |
| `outbox` / `inbox` | MQ / flow run history | embedded 时我们；ipaas 时平台 | 二选一，不双写 |
| DLQ / retry | iPaaS 原生 | **iPaaS** | 我们只读告警并做业务对账 |
| `integration_reconciliations` | 无 | **我们** | 技术成功率 ≠ 业务对账率 |

#### 三种模式

| 模式 | 适用 | 合同 | 运行时 |
|---|---|---|---|
| `embedded` | 同实例应用间 | 我们 | 自建 outbox/inbox + adapter |
| `hybrid`（推荐） | 跨实例/跨云/外部异构 | 我们 | iPaaS flow + 回调确认 |
| `external_only` | 临时试点 | **仍须建合同** | iPaaS；不推荐长期，缺业务审计 |

#### 五条硬规则

1. **合同先于 flow**：`draft` → 部署 flow → 回写 `runtime_ref/runtime_version` → `active`；回滚时两者同步。
2. **租户上下文必须透传**：flow 入参强制带 `global_id` + `contract_id`；**禁止 iPaaS 维护租户清单**。
3. **canonical 契约化**：由 BO YAML 导出 JSON Schema（版本化）供 iPaaS 消费；映射引用 `object_type + field_id`（R2）。
4. **幂等键由业务生成**：iPaaS 只传 `idempotency_key` / `external_message_id`，不重造、不改写。
5. **驻留一致**：iPaaS runtime/agent 区域必须落在 `tenants.allowed_regions`；接内网用 Cloud Connector / MID Server 类 agent，不开放数据库。

#### 反模式

- 业务库里存 flow 脚本、连接串；
- iPaaS 里硬编码租户列表；
- 键映射两边各一份；
- flow 改版不通知合同（版本漂移）；
- 把 iPaaS 当日志/审计的唯一来源。

### 3.7.11 与自建集成模块的对象对齐（2026-11-15 spec）

既有 `spec-integration-module-2026-11-15.md` 与 `plan-integration-p1p2-2026-11-16.md` §6 已定：连接 `integration_connection`、订阅 `change_subscriptions`、事件 `change_events`、投递 `notification_deliveries`、导入 staging `import_staging_rows`（批次 = `task_runs`）、映射 `doc_flow` 三钩子、Package（P2）。**本节以既有对象为准，新方案只做扩展与少量新增。**

| 新方案原设想 | 既有对象 | 决定 |
|---|---|---|
| `external_endpoints` / `credentials` | `integration_connection` | **合并**：只扩展，不新建 |
| `integration_outbox` | `change_events` + `notification_deliveries` | **复用**：事件是事实，投递是实例 |
| `integration_inbox`（批量） | `import_staging_rows` | 复用 |
| `integration_inbox`（单条） | — | 新增 `integration_inbound_messages` |
| `integration_mappings` | `doc_flow` 三钩子 | **不新建**；映射版本取发布哈希 |
| `external_systems` | — | 新增（业务身份，连接指向它） |
| `integration_contracts` | `change_subscriptions` | 合同在上、订阅在下（contract 1:N subscription） |
| `key_mappings` | — | 新增（无重叠） |

**三层关系**：合同（业务：谁↔谁、对象范围、审批）→ 订阅（事件 + 对象 + 条件）→ 连接（端点 + 认证 + 重试）。投递实例只引用订阅与连接，不反向承载业务语义。

**租户化改造（P1 必须同步，否则集成层漏隔离）**：

- 四张既有表加 `tenant_id`：`integration_connection` / `change_subscriptions` / `notification_deliveries` / `import_staging_rows`；唯一键改 `(tenant_id, code)` 等。
- `integration_connection` 增 `owner_scope (platform|tenant)`：平台共享连接 `tenant_id=0`，租户连接 `tenant_id=N`；**不设 org 所有权**。
- 增 `scope_org_id`（可用范围）：NULL = 全租户可用；非空 = 仅该 org 子树可用（与 `org_data_permissions.inherit_to_children` 同源判断）。org 管理员只能"选用"连接，不能编辑端点与凭证。
- 连接与外部系统都带 `region`，与放置校验同源。

**不要做**：重建第二套事件/投递表；把 flow 脚本或连接串存进业务库；前端继续硬编码枚举（plan §6.2 已列为漂移）。

#### 3.7.12 部署形态分层与定制边界（2026-11-17 评审结论）

**两条架构原则**

1. **部署分层，不是二选一**：Pool 为默认形态（SMB / 中型客户），Silo 作为大客户与合规档（每租户一个 db 文件，复用 `resolve_tenant_db()`）。`instance` 与 `tenant` 始终 1:N；"一企业一实例"只是部署形态，不改变对象模型，也不取消 `tenant_id`。
2. **定制在边缘，核心不 fork**：客户差异通过元数据配置、属性字典、扩展表、插件包、规则/agent 配置表达；**禁止按客户修改核心 schema**。AI 生成物只允许写入扩展层（属性值、规则、集成映射、agent 配置），不得生成核心 DDL。

**升 Silo 的判定（任一成立即可，不需全满足）**

| 判据 | 说明 |
|---|---|
| 合规 / 数据驻留 | 合同或监管要求物理隔离 |
| 容量 / 吞吐 | 单租户数据量或写入吞吐超出共享库承载 |
| 独立升级窗口 | 客户要求与平台版本解耦 |
| SLA 物理隔离 | 合同明确要求专属实例 |

**反模式**：为单客户改核心表、按客户复制仓库开长期分支、按客户分叉唯一键或字段语义。

#### 3.7.13 定制表达方式优先级

| 层级 | 手段 | 可升级性 | 适用 |
|---|---|---|---|
| 1 | 元数据配置（表单/视图/流程/打印） | 高 | 绝大多数差异 |
| 2 | 属性字典（`tenant_id` 分层） | 高 | 字段级扩展 |
| 3 | 扩展表 / 插件包 | 中 | 领域独有实体与逻辑 |
| 4 | 集成映射 / 规则 / agent 配置 | 高 | 外部系统与 AI 场景 |
| — | 修改核心 schema | **禁止** | 不可升级，不做 |

结论：AI 降低了"生成定制"的成本，没有降低"维护分叉"的成本；因此定制越多的客户，越需要第 1–4 层而不是第 5 层。

### 3.8 对象模型规范：单一事实与元数据驱动

对象划分成立，但**事实归属未收敛**：多处同一事实存两份（区域、版本、套餐、身份、键映射），且控制面存在硬编码枚举与自由字符串引用。以下规范是 P4 建表评审门槛。

#### 3.8.1 事实归属矩阵（SSOT）

| 事实 | 唯一权威 | 派生/投影（不得当真相） | 约束 |
|---|---|---|---|
| 租户归属区域 | `tenants.region` + `allowed_regions` | 放置区域由 `instance.region` 派生 | 放置时强校验，不落库 |
| 部署版本 | `platform_releases`（新增，不可变） | `instances.platform_version` 只读快照 | 发布时写入 |
| 应用版本 | `app_packages`（不可变包） | `instance_applications.version` | 来自部署清单 |
| 元数据版本 | `metadata_packages`（不可变包 + hash） | `placement.metadata_version` / `config_snapshot_ref` | 只引用 hash |
| 租户有效状态 | `tenants.status` + placement/instance | 有效状态 = min(三者) 计算 | **不落库** |
| 订阅/套餐 | `subscriptions`（B5） | `placement.plan_code` | 由订阅派生，禁止手改 |
| 用户租户归属 | `user_identities` + 成员关系（A1） | 各实例 `users.tenant_id` | 本地为投影 |
| 组织身份 | `orgs`（内部）/ `parties`（外部） | `party_archive` / `party_internal` 视图 | 视图只读 |
| 外部键 | `key_mappings`（A7） | 报文中的键 | 单表，禁止双写 |
| 业务当前值 | 业务表行 | `outbox.payload` 是发送时快照 | 报文不得回写业务 |
| 审计 | `audit_logs`（不可变） | `change_events` 是业务事件流 | 职责分离，不互为副本 |
| 键序列 | 各实例 `number_sequences` | 全局业务键 = 租户前缀 + 本地序列 | 不跨实例共用序列 |

#### 3.8.2 三条硬规范

- **R1 派生不落库**：可计算的（有效状态、放置区域、权限继承结果、套餐生效值）不存第二份；为性能落库必须带 `derived_from` 与重算任务，且可全量重建。
- **R2 引用元数据，不引用字符串**：`*_type` / `entity_type` / `resource_type` 必须引用元数据对象类型（`object_definitions`），禁止自由文本，否则 UI、校验、映射三处必然漂移。
- **R3 单一 schema 真源**：业务 schema 仍由 YAML → `generated_schema.sql`；控制面 schema 由 migrations → 快照生成；两侧都要有"定义 vs 快照"一致性测试，禁止手改 DDL。

#### 3.8.3 元数据驱动审视（控制面）

| 问题 | 现状 | 规范 |
|---|---|---|
| 枚举硬编码 | `tenant_type` / `scope_type` / `system_type` / `protocol` 用 CHECK | 改为字典/元数据，CHECK 仅兜底 |
| 控制面元数据归属 | 平台内核裸表；集成配置面已 YAML（`integration_connection` 等） | **分层**：平台内核（releases/instances/tenants/placements）不进业务 YAML；集成配置面（connection/subscription/delivery/import）**必须**走 YAML（plan §6.3） |
| canonical schema 手工 | `doc_flow` 映射用自由路径 | canonical 由 BO YAML 派生；映射引用 `object_type + field_id` |
| 套餐/配额 JSON | `quota_json` 无校验、不可查询 | `plans` + `entitlements` + `overrides`，JSON 仅作快照 |
| 作用域自由串 | 原 `scope_key` | 已改 `scope_type (region/org) + scope_ref` |
| 合同类型 flat enum | 仅两类 | 改 `party_kind + direction` 组合（A9） |

#### 3.8.4 结论

- 不需要新增"大对象"，需要**收敛事实归属**：12 条事实各指定唯一权威，派生项标明"不可当真相"。
- 控制面与业务面共享"声明式 + 版本化 + 可校验"规范；**平台内核**不共享业务 schema/YAML，**集成配置面**仍按既有 `spec-bo-metadata-single-source` / plan §6.3 走 YAML 单源。
- R1–R3 作为 P4 建表评审门槛：不满足不合并。

---

## 4. 隔离级别选型（ADR）

### ADR-1 采用共享库 + 行级 `tenant_id`（Pool）

| 选项 | 适用条件 | 本项目评估 |
|---|---|---|
| **Pool：单库 + tenant_id** | 多租户 SaaS 主流；运维成本低；可跨租户汇总 | **选用**：SQLite 无 schema；已有元数据/拦截器；租户量级小 |
| Bridge：按租户分 schema | Postgres/MySQL | 不适用（SQLite 无 schema） |
| Silo：一租户一库 | 强合规、大客户 | 本期不做；通过 `meta/core/tenancy.py` 的 `resolve_tenant_db(tenant_id)` 预留（默认返回主库），未来可切 |
| DB 文件级 Silo | 单实例小规模 | 备选：`tenant_id → db_path` 映射，代价是迁移×N、跨租户报表难 |

**决策**：Pool 为默认；`DataSource` 获取路径集中到租户解析函数，为将来 Silo 留缝，但本期不实现。

**行业验证**：Salesforce / Atlassian / Workday 均为 Pool + 查询层强制上下文；Dataverse 的 Environment、SAP Private Edition 属独立环境思路，代价是迁移×N 与跨租户报表困难。AWS SaaS Lens 用 Pool/Bridge/Silo 描述同一取舍，本项目附件存储后续可走 Bridge（元数据共享、文件按租户隔离）。

### ADR-2 隔离是硬边界，不是权限

- 管理员（`is_admin`）**不豁免**租户过滤；平台运维跨租户需显式"平台操作通道"（P3，审计留痕）。
- 读跨租户：返回 **404/空集**（不暴露存在性），不返回 403。
- 写跨租户：返回 403 + `code='tenant_mismatch'`（与 `attribute_tenant_mismatch` 命名对齐）。
- 租户过滤与 org 数据范围、visibility/owner 条件是 **AND** 叠加，顺序：tenant → 数据范围 → visibility/owner。

### ADR-3 元数据与权限定义本期平台共享

- YAML 元模型、`versions/domains/sub_domains/service_modules/business_objects/fields/relationships/menus`、权限集/权限定义：**不加 tenant_id**，平台级共享。
- 租户差异只体现在：数据行、身份/组织、分配关系、平台能力运行数据。
- 理由：控制爆炸半径；避免 schema 生成器与权限推导大改；租户级元数据列为 P4。
- 配置覆盖口径统一为 `platform(0) 默认 < tenant 覆盖 < org/组织覆盖`：属性字典（0/N）、打印 `scope_type`、控制参数维度都按此顺序解释。
- 反模式：不要为每个租户复制整套元数据（Salesforce 每 Org 独立 metadata 的升级代价），本项目坚持"平台共享 + 租户覆盖"。

### ADR-4 唯一键策略

- **P1 直接重建复合唯一键 `(tenant_id, <原唯一列>)`**，不做"先全局后复合"两阶段（§12 决策 5）。
- 现状核对：唯一键有两种形态——命名唯一索引（`CREATE UNIQUE INDEX ...`）与**列内联 `UNIQUE`**（如 `code VARCHAR(60) UNIQUE NOT NULL`）。前者 `DROP INDEX + CREATE UNIQUE INDEX` 即可；后者 SQLite 无法 `DROP CONSTRAINT`，必须走 12 步表重建（2026-11-17 实测 61 张 TENANT_SCOPED 表）。
- 部分唯一索引（`CREATE UNIQUE INDEX ... WHERE ...`）保留 `WHERE`，只在键首列追加 `tenant_id`。
- 重建期间置 `PRAGMA legacy_alter_table=ON`：避免 `RENAME` 时校验全库视图；仓内存在依赖未迁移表（如 `doc_flow_edges`）的历史视图，空库/旧库会直接报错。
- 迁移先按 `(tenant_id, 原唯一列)` 分组查重（`HAVING COUNT(*) > 1`），有重复即中止并输出清单，不静默丢约束。
- 新建表一律直接建复合唯一键。

---

## 5. 数据模型设计

### 5.1 `tenants` 表（新增 `meta/schemas/tenant.yaml`）

```
tenants:
  id              INTEGER PK AUTOINCREMENT
  global_id       CHAR(26)  UNIQUE NOT NULL        # ULID，跨实例唯一身份（§3.7）
  code            VARCHAR(60)  UNIQUE NOT NULL     # platform / self / 客户编码
  name            VARCHAR(200) NOT NULL
  tenant_type     VARCHAR(20)  NOT NULL CHECK (platform|self|customer|partner)
  status          VARCHAR(20)  NOT NULL DEFAULT 'active'
                  CHECK (provisioning|active|inactive|suspended|closed)
  environment     VARCHAR(20)  NOT NULL DEFAULT 'production' # 预留：production / sandbox / implementation（P4）
  region          VARCHAR(30)  NOT NULL DEFAULT 'cn-east'   # 数据驻留（权威，§3.8.1）
  allowed_regions VARCHAR(200) NOT NULL DEFAULT 'cn-east'   # 允许放置的区域，逗号分隔
  parent_tenant_id INTEGER NULL                    # 主归属（单亲）；多归属用 tenant_groups（§3.7.9 B6）
  description     TEXT
  created_at / updated_at / created_by / updated_by
索引：uk_tenants_code(code)、uk_tenants_global_id(global_id)、idx_tenants_type_status(tenant_type, status)
种子：(0,'platform','平台',platform,'active')、(1,'self','本企业',self,'active')，global_id 由迁移生成 ULID
```

### 5.2 表分类（唯一真源：`meta/core/tenancy.py`）

三类互斥、必须全覆盖（测试强制）：

1. **TENANT_SCOPED（新增 `tenant_id NOT NULL DEFAULT 1`）**
   - 身份与组织：`users`、`orgs`、`org_members`、`org_functions`、`org_data_permissions`、`party*`（业务伙伴作为租户内实体）、`addresses`/联系人等主数据。
   - 业务/主数据/单据：`semantics.category ∈ {business_entity, master_data, document, transaction, business_config}` 的全部实例表（`sales_orders`、`purchase_orders`、`items`、`batches`、`work_orders`…）。
   - 平台能力运行数据：`attachments`、`attachment_links`、`notification_*`、`print_templates`、`print_bindings`、`print_runs`、`job_*`、`audit_logs`、`change_events`、`document_flows`、`number_sequences`（键模板计数）。
2. **PLATFORM（不加）**：`tenants`、元数据定义（`versions`、`domains`、`sub_domains`、`service_modules`、`business_objects`、`fields`、`relationships`、`menus`、`permissions`、`permission_sets`、`role_dimension_scopes` 等定义侧）、`schema_version`、迁移登记表。
3. **EXEMPT / 特殊既有语义（不改数据）**：`attribute_definitions`、`attribute_scopes`、`batch_attribute_values`、`party_attribute_values`（0=平台 / N=租户）；`item_attribute_values`（仅有 `org_id`，登记为技术债，P3 统一）。

> 分类不得散落在各文件：实现为 `TENANT_SCOPED_TABLES` / `PLATFORM_TABLES` / `EXEMPT_TABLES` 三个常量集合 + `is_tenant_scoped()`，并由测试对 `generated_schema.sql` 做全覆盖校验（新增表未分类即失败）。

### 5.3 迁移 `meta/migrations/vNNN__tenant_foundation.py`

- 版本号取实施时现有最大版本 +1（当前最大 `v285`，预计 `v286`；多人并行时以实际最大值为准，避免撞号）。
- 步骤：
  1. `CREATE TABLE IF NOT EXISTS tenants` + 种子 0/1。
  2. 对每个 TENANT_SCOPED 表：`PRAGMA table_info` 判存在 → `ALTER TABLE ... ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1`；`CREATE INDEX IF NOT EXISTS idx_<table>_tenant ON <table>(tenant_id)`。
  3. 唯一键改复合：命名唯一索引 `DROP INDEX + CREATE UNIQUE INDEX (tenant_id, 原列)`；含列内联 `UNIQUE` 的表走 12 步重建（2026-11-17 实测 61 张）；重建时 `PRAGMA legacy_alter_table=ON`，先查重再重建。
  4. 审计/事件表额外补 `tenant_id` 索引组合（`(tenant_id, created_at)`）。
  5. 不改动 4 张属性表；不回填 0。
- 幂等：全部 `IF NOT EXISTS`/`PRAGMA` 守卫；重复执行不报错（复合索引首列已是 `tenant_id` 时跳过）。
- 运维开关：`--dry-run` 只打印待加列/待重建/待改唯一键数量；`--verify` 做迁移后自检（种子、列、索引首列）。
- 回滚：加列不做物理回滚（SQLite 旧版不支持 DROP COLUMN）；回滚手段 = 迁移前备份 DB + 恢复；代码侧通过 `TENANT_ENFORCE_ENABLED` 开关降级为"只写不筛"（见 §6.4）。

### 5.4 元数据生成器配合（`meta/tools/sync_schema.py`）

- 新增可选顶层键 `tenancy: tenant | platform | exempt`；缺省规则：`semantics.category` 属业务类→`tenant`，定义/元数据类→`platform`，4 张属性表显式 `exempt`。
- 生成 `generated_schema.sql` 时为 `tenant` 表输出 `tenant_id INTEGER NOT NULL DEFAULT 1` 与租户索引；更新 `.schema_version.json`；CI 的 schema-check 继续守住 YAML↔快照一致。
- 与迁移的关系：**生成器负责"新库结构"，迁移负责"存量库升级"**，两者必须输出一致（分类测试校验列存在）。

### 5.5 配置类表的租户化

| 表 | 处理 |
|---|---|
| `print_templates` / `print_bindings` / `print_runs` | 加 `tenant_id`；`scope_type='tenant'` 时 `scope_id = tenant_id`；解析顺序：租户内 tenant-scope → 租户内 system-scope → 合成默认版式 |
| `control_parameter_values` | 加 `tenant_id` 作为**硬前置过滤**（不属于 specificity 维度）；租户内再按 org/document_type/line_type/item_group 首命中 |
| `attribute_*` | 沿用 0/N；`AttributeProvider(tenant_id=当前租户)` 由上下文注入（当前构造参数已有，接线即可） |
| `configuration` / `installed_apps` | `installed_apps` 属应用安装拓扑，暂平台级；`configuration` 实例数据按业务类处理（见分类测试裁决） |

---

## 6. 强制隔离执行设计

### 6.1 三层防线

1. **会话层**：登录时解析 `users.tenant_id` 写入 `session['tenant_id']`；请求进入 API 时写 `g.tenant_id`；`dev-login` 同路径。
2. **框架层**：`TenantIsolationInterceptor` 在链首、`DataPermissionInterceptor` 之前执行：
   - 查询动作：若 `object_type` 属 TENANT_SCOPED → 向 `context.extra['tenant_conditions']` 追加 `{'type':'raw','expr':'tenant_id = ?','params':[tenant_id]}`，由持久化层渲染为顶层 AND。**不得写入 `query_conditions`**：该集合会被 DataPermission 的 owner OR 例外包覆成 `(perm) OR owner=me`，导致租户谓词失效。
   - 写动作：`create` 强制 `data['tenant_id'] = tenant_id`（忽略/覆盖客户端值）；`update/delete` 校验 `old_data['tenant_id'] == tenant_id`，不符 → 403 `tenant_mismatch`。
   - 读单条：`old_data` 预取路径同样校验；不符按"不存在"处理（404）。
   - 非 TENANT_SCOPED / EXEMPT 表：跳过（EXEMPT 由服务层自行按 0/N 处理）。
   - 平台租户（`tenant_id=0`）仅允许平台专用 API 使用，普通会话不可持有。
3. **数据访问层**：`meta/core/tenant_sql_guard.py` 提供 `apply_tenant_scope(sql, params=None, table=None, tenant_id=None, data_source=None)`（含 `has_tenant_column` 列探针，旧库/最小测试库自动跳过），供服务层 raw SQL 使用；静态测试锁定基线只减不增（当前 431）。写入路径另有单一收口：`SQLDataSource.insert` 在表含 `tenant_id` 且调用方未显式给值时自动落当前租户。

### 6.2 关键接线点（精确文件）

| 文件 | 变更 |
|---|---|
| `meta/core/action_context.py:69-75` | 新增 `tenant_id: Optional[int] = None` |
| `meta/core/bo_framework.py:131-138` | `set_user_context(..., tenant_id=None)` 写入 `_user_context`；`:174-180` 构造 `ActionContext` 时透传 |
| `meta/core/action_executor.py:1196-1202` | 构造 `ActionContext` 时传 `tenant_id`；`:2710-2716` 级联上下文继承 |
| `meta/api/bo_api.py`、`org_api.py`、`permission_set_api.py`、`role_api.py`、`user_group_api.py` | `_set_user_context()` 无需显式传参：`set_user_context` 在 `tenant_id=None` 时自动按 g→session→1 解析 |
| `meta/api/auth_api.py:235` | 登录成功后 `SELECT tenant_id FROM users WHERE id=?` → `session['tenant_id']`；`/dev-login` 同路径 |
| 新增 `meta/core/tenant_context.py` | `current_tenant_id()`（g→session→默认 1）、`resolve_user_tenant(user_id)`、`is_platform_tenant()` |
| 新增 `meta/core/tenancy.py` | 表分类常量 + `is_tenant_scoped()` + `resolve_tenant_db()`（P1 恒返回主库） |
| 新增 `meta/core/interceptors/tenant_isolation_interceptor.py` | 上述拦截器；`priority` 必须小于 `DataPermissionInterceptor.priority` |
| `meta/core/interceptors/__init__.py:15-34` | 导出注册 |
| `meta/core/app_builder.py:206-237`、`meta/server.py:524-554` | 在 DataPermissionInterceptor **之前**注册（两处都要，避免测试/生产不一致） |

### 6.3 raw SQL 绕过治理

- 现状：`meta` 下 `SELECT … FROM` 出现 94 处（抽样 20 文件），含 `meta/api/special_routes_api.py:81-360`、`meta/api/bo_api.py:734,2266,2443,2688-2774`、`meta/services/*`。
- 规则：
  - 新增/修改 raw SQL 访问 TENANT_SCOPED 表 → 必须显式 `tenant_id = ?`，优先用 `tenant_sql_guard`。
  - 静态测试扫描 `meta/services`、`meta/api` 中 "FROM <tenant 表>" 且 SQL 字符串内无 `tenant_id` 的位置，维护基线常量并只减不增（P2 目标清零）。
  - 元数据/平台表查询允许豁免，需登记 allowlist。

### 6.4 开关与灰度

- `TENANT_ENFORCE_ENABLED`（默认 true；测试/迁移期可关）：关闭时只做写入打标与结果复核日志，不做查询注入，便于定位回归。
- 开关读取统一在 `meta/core/tenant_context.is_enforce_enabled()`（拦截器与 API 共用），并经 `/login`、`/dev-login`、`/me`、`/session/tenant` 的 `tenant_enforce_enabled` 字段下发前端。
- 不得散落硬编码。

### 6.5 ADR：租户单一事实与收口（2026-11-18）

**决策**：租户不做「最底层 SQL 自动改写 + 上层彻底无感」，改为 **「上下文单一事实 + 每条访问路径唯一收口」**。

- **上下文单一事实**：`current_tenant_id()` 是唯一解析入口，优先级 `tenant_scope()` ContextVar → `g.tenant_id` → `session['tenant_id']` → 默认 1。任何层不得自行读 session/env 拼租户。
- **收口点**：
  1. 结构化读写（BO/registry）：`TenantIsolationInterceptor` + `persistence_interceptor`（已实现）。
  2. 写入（含审计/事件/服务直写）：`SQLDataSource.insert` 自动落 `tenant_id`（列探针存在才写；显式值优先）。
  3. raw 读 SQL：`apply_tenant_scope` + AST 基线（431，只减不增）；不做 SQL 自动改写。
  4. 异步边界：`AsyncAuditWriter.submit(tenant_id=...)` 在请求线程捕获，worker 内 `tenant_scope` 恢复；缺失时落默认 1 并告警。
- **必须显式感知、不得无感的边界**：认证/登录（租户未确定前）、平台运维（租户 0 跨租户操作）、后台 job/cron、迁移/DDL、跨租户报表。
- **为何不在 DB 层全自动**：SQLite 无 RLS；SQL 含 JOIN/别名/EXISTS/动态表名，自动改写不可靠；平台表/登录/迁移需 bypass；异步线程无请求上下文，静默默认 1 会造成越权或串数据。
- **验证**：`test_tenant_isolation.py` 覆盖开关解析、`tenant_scope` 嵌套还原、`tenant_status` 缺表降级、insert 自动落值与显式值优先。

---

## 7. 与现有权限、配置、平台能力的关系

### 7.1 权限

- 关系 = **AND**：`tenant_id = 当前租户 AND (维度范围) AND (visibility/owner) AND (数据权限规则)`。
- 不改变 `PermissionInterceptor` 的资源-动作判定；不改变权限集定义；分配关系（`org_members`、用户-权限集）随租户打标。
- `effective_intents_enabled` 新旧双路径都必须在租户过滤**之后**生效；测试覆盖两条路径。
- `rls/` 模块保持可选；若未来启用，租户谓词仍是外层硬条件，不被 YAML 规则覆盖。

### 7.2 组织

- `orgs` 及组织相关表加 `tenant_id`；组织树只在租户内展开（`parent_id` 不跨租户）。
- `org_data_permissions.inherit_to_children` 语义不变，但继承不得跨租户（校验 `child.tenant_id == parent.tenant_id`）。
- 跨租户协同（形态 B）只通过 `org_relationship` 显式建立，且不自动放开行级可见性（P4）。

### 7.3 平台能力

| 能力 | 本期要求 |
|---|---|
| 附件 | `attachments/attachment_links` 打标；存储路径按租户分目录；下载校验租户 |
| 通知/消息 | 订阅者、投递记录按租户；dispatcher 只投同租户订阅者 |
| 打印 | 模板/绑定/运行记录按租户；`scope_type='tenant'` 解析当前租户 |
| 任务/作业 | 任务定义与执行记录按租户；调度上下文带 tenant，禁止跨租户聚合 |
| 审计/事件 | `audit_logs`、`change_events` 打标；查询默认按租户；平台运维查询需平台通道 |
| 键模板/编号 | 计数按租户隔离（`UNIQUE(tenant_id, template_code, …)`） |
| 属性 | 4 张表沿用 0/N；`item_attribute_values` 登记为后续统一项 |
| 集成/外部租户 | 飞书等外部 `tenant_key` 映射到内部 `tenant_id`（集成凭据表存映射）；外部 webhook 必须解析出内部租户后才允许落库 |

---

## 8. 迁移、兼容与回滚

1. **数据归属**：存量全部视为 `self` 租户（1）；平台层字典保持 0。
2. **加列顺序**：先 `tenants`，再身份/组织，再业务表，再平台能力表；每步幂等，可分批发布。
3. **生成器与迁移一致性**：`sync_schema.py` 重新生成快照后，CI schema-check 必须通过；分类测试校验"每张表都有 tenant_id 或明确豁免"。
4. **开关**：`TENANT_ENFORCE_ENABLED` 默认开启；上线首日可按租户/环境灰度关闭排查。
5. **回滚**：代码回退 + 迁移前 DB 快照恢复；加列保留不影响旧代码（旧代码 SELECT * 需确认列兼容，按现有 `SELECT` 显式列习惯评估）。
6. **不兼容点**：
   - 管理员不再跨租户（行为变化，需公告）。
   - 全局唯一键在跨租户重复时仍冲突（P1 已知限制）。
   - 属性域 `tenant_id` 存在两种语义（0=平台层 / 业务租户 1..N），代码必须经由常量与注释区分，禁止魔法数字。

---

## 9. 分阶段实施

| 阶段 | 内容 | 退出标准 |
|---|---|---|
| **P0 契约冻结** | 本文 + `meta/core/tenancy.py` 分类常量 + 分类测试 + raw SQL 基线清单 | 分类测试通过；新增表未分类即失败；无行为变更 |
| **P1 结构与迁移** | `tenant.yaml`、`vNNN__tenant_foundation.py`、`sync_schema.py` tenancy 支持、种子 0/1 | `test.py --all` 通过；迁移幂等；存量数据全部 `tenant_id=1` |
| **P2 强制隔离** | 上下文/session 贯通、`TenantIsolationInterceptor`、注册顺序、写校验、raw SQL 治理、最小 UI（租户徽标 + 切换器 + 错误页） | 跨租户读写测试全绿；admin 也被隔离；绕过扫描基线归零或只减 |
| **P3 能力域覆盖** | 打印、控制参数、附件、通知、任务、审计/事件、键模板 | 各域隔离用例通过；平台能力无跨租户泄漏 |
| **P4 运营与演进** | 平台运维通道、租户开通/停用、租户级元数据与权限、Silo 解析、配额计费、跨租户协同 | 独立立项评审 |

**发布批次（评审口径）**：批次 1 = P0 + P1（零行为变更，可先上线）；批次 2 = P2（行为变更，独立观察窗口）；批次 3 = P3。P4 不排期。

---

## 10. 风险与取舍

| # | 风险 | 影响 | 缓解 |
|---|---|---|---|
| R1 | **raw SQL 绕过**（94 处） | 跨租户泄漏 | 分类 + 静态扫描基线只减不增 + `tenant_sql_guard`；P2 清零 |
| R2 | **admin 直通**语义变化 | 运维习惯改变 | 显式平台通道 + 审计；文档与 UI 提示 |
| R3 | 全局唯一键（username/org code） | 跨租户同编码冲突 | P1 直接改复合唯一键；内联 `UNIQUE` 走 12 步重建 |
| R4 | 生成器/迁移漂移 | 新库有列、旧库无列 | CI schema-check + 分类测试 + 启动自检 |
| R5 | SQLite 单写者与锁 | 多租户并发写入瓶颈 | 短期维持；中期评估 Silo/Postgres；租户过滤减少扫描面 |
| R6 | 属性域双语义混淆 | 错把 0 当业务租户 | 常量集中 + lint 禁止魔法数字 + 注释 |
| R7 | 后台任务/Webhook 无租户上下文 | 跨租户推送/聚合 | 任务与事件强制带 tenant_id；dispatcher 过滤 |
| R8 | 附件物理路径未分区 | 文件层泄漏 | 路径按 tenant 分目录 + 下载双校验 |
| R9 | 租户级元数据诉求提前到来 | 返工 | P4 预留 `tenancy` 键与覆盖机制，不在 P1 硬编码 |
| R10 | 迁移期间并行开发撞版本号 | 迁移冲突 | 实施时取最大版本 +1；迁移文件单责任人 |

### 10.2 行业反模式检查表（评审用）

- A1 用 org 当 tenant（唯一键/管理员/附件路径/集成凭证无法隔离）
- A2 只加 `tenant_id` 不做强制过滤（raw SQL、报表、导出、定时任务、Webhook）
- A3 依赖前端过滤或开发者自觉
- A4 只过滤主表、漏 join/关联查询
- A5 保留全局唯一键（跨租户同编码冲突）
- A6 元数据过早按租户分叉
- A7 异步链路无租户上下文
- A8 平台运维跨租户无审计

---

## 11. 验证方案

### 11.1 自动化（唯一入口，禁 pytest）

```powershell
python d:\filework\test.py --failed
python d:\filework\test.py --all         # 并行有假失败，须再跑 --failed 串行确认
```

新增测试（`meta/tests/`）：

1. `test_tenant_classification.py`：解析 `generated_schema.sql` 全部 `CREATE TABLE`，断言 ∈ 三类集合且互斥；断言 TENANT_SCOPED 表在库中确有 `tenant_id`。
2. `test_tenant_migration.py`：空库/存量库各跑一次迁移，断言幂等、种子 0/1、存量行 `tenant_id=1`、4 张属性表未被改写。
3. `test_tenant_isolation.py`：
   - 查询注入：租户 1 用户看不到租户 2 行；admin 同样不可见；
   - 读单条跨租户 → 404；
   - create 客户端伪造 `tenant_id=2` → 落库为 1；
   - update/delete 跨租户 → 403 `tenant_mismatch`；
   - 拦截器顺序在 DataPermissionInterceptor 之前；
   - `effective_intents_enabled` 开/关两路径均隔离。
4. `test_tenant_raw_sql_guard.py`：扫描基线只减不增；allowlist 变更需书面理由。
5. 平台能力域用例：打印 scope=tenant 命中、控制参数租户前置过滤、附件/通知/审计/任务各自隔离。

### 11.2 手工验收

```powershell
python scripts/service_manager.py doctor
powershell -File scripts/service_manager.ps1 status
```

- 两个租户账号（1 与 2）dev-login，分别列表/详情/导出/打印/附件下载，确认互不可见、同编码主数据可共存（P2 后）。
- 平台运维账号切换租户（P3）时审计留痕。
- 关闭 `TENANT_ENFORCE_ENABLED` 验证降级路径不报错但记录告警。

### 11.3 静态与 CI

- `python meta/tools/sync_schema.py --check`（快照漂移）；
- 现有 `.github/workflows/schema-check.yml` 继续生效；
- 新增 lint：`meta/services`、`meta/api` 中"租户表 raw SQL 无 tenant_id"检查。

---

## 12. 需批准事项（Approval Checklist）

1. **隔离级别**：确认采用 Pool（共享库 + 行级 tenant_id），Silo 仅预留（§4 ADR-1）。
2. **ID 语义**：确认 `0 = 平台层（不可登录）`、`1 = self 本企业`，属性域 4 张表不改语义（§3.2）。
3. **元数据/权限定义本期平台共享**，租户级覆盖进 P4（§4 ADR-3）。
4. **管理员不跨租户**，平台运维通道放 P4（§4 ADR-2）。
5. **唯一键**：**P1 直接重建复合唯一键 `(tenant_id, code)`**，不做"先全局后复合"两阶段（§4 ADR-4；命名唯一索引 `DROP INDEX + CREATE UNIQUE INDEX`，列内联 `UNIQUE` 走 12 步表重建）。
6. **实施范围**：**P0+P1 先合并上线（开关关）→ P2 独立观察窗口 → P3**（§9 发布批次）。
7. **租户环境**：是否接受"生产/沙箱租户"放到 P4（行业标配，但本期只预留）。
8. **跨租户协作**：是否确认"租户群/主数据分发"独立立项，不纳入 P1–P3。
9. **网络型业务边界**：确认营销网络/多级供应按"单 tenant + 多级 org/party 网络"实现，伙伴升格 tenant 仅按 4 条硬判据（§3.5）。
10. **部署拓扑口径**：模型采用 `instances` + `instance_applications` 多对多（一实例可装多应用），**不写死"1 实例 = 1 应用"**；本期 WMS/ERP 仍建议各起一个实例（升级节奏、SQLite 单写、故障域），但这是运维选择而非模型约束（§3.7、industry-research.md §6）。
11. **控制面分层定位**：平台内核（`platform_releases` / `instances` / `tenants` / `placements`）为独立 bounded context，不进业务 YAML；**集成配置面**（`integration_connection` / `change_subscriptions` / `notification_deliveries` / `import_staging_rows`）必须继续 YAML 元数据驱动（既有 spec 已如此，plan §6.3）；两层共享"声明式 + 版本化 + 可校验"规范（§3.7.11、§3.8.3）。
12. **单一事实门槛**：确认 §3.8.1 事实归属矩阵与 R1–R3 作为 P4 建表评审门槛——派生项不落库、类型字段引用元数据、控制面 schema 由 migrations 生成快照（§3.8）。
13. **跨实例用户身份**：确认 `user_identities` + `identity_providers` 为权威，各实例 `users` 为投影（A1，§3.7.9）。
14. **合同N方化**：确认合同侧由两列 FK 改为 `integration_contract_parties` 子表，支持 1→N 分销/广播（A9，§3.7.9）。
15. **集成平台分工**：确认"业务合同归平台、运行时归 iPaaS"的 hybrid 模式；合同绑定 `runtime_ref/runtime_version`，iPaaS 不维护租户清单、不复制键映射与凭证（§3.7.10）。
16. **连接所有权两级**：确认 `integration_connection.owner_scope` 只到 platform|tenant，**不做 org 所有权**；org 差异用 `scope_org_id`（可用范围，NULL=全租户）表达，org 管理员只能选用、不能改端点与凭证（§3.7.11）。
17. **用户跨租户归属**：确认本期 `users.tenant_id` 单归属（对齐 Workday），**不建 `tenant_members`**；`TenantSwitcher` 仅平台运维通过 `support_access_grants`（P4）使用，普通用户看不到切换器；若未来需"一人多租户"，新增成员表并升级为 P4 独立决策（§3.7.9、§13.2）。
18. **部署形态分层**：Pool 默认、Silo 为大客户/合规档（每租户一 db 文件）；"一企业一实例"是部署选择，不取消 tenant，Silo 实现放 P4（§3.7.12）。
19. **定制边界**：客户差异只走元数据/属性字典/扩展表/插件/规则与 agent 配置，**禁止按客户改核心 schema**；AI 生成物不得产出核心 DDL（§3.7.13）。

### 12.1 决策分级（评审用）

| 级别 | 决策项 | 说明 |
|---|---|---|
| **阻断 P0/P1** | 1 隔离级别、2 ID 语义、3 元数据共享范围、5 唯一键、11 控制面分层、12 单一事实门槛 | 不定就无法建表/写分类 |
| **阻断 P2** | 4 管理员边界、6 实施范围、13 跨实例身份、16 连接所有权、17 用户跨租户归属 | 不定就无法开隔离开关 |
| **可后置 P4** | 7 环境、8 跨租户协作、9 网络边界、10 部署拓扑、14 合同 N 方化、15 集成平台分工、18 Silo 落地 | 不影响本期结构（19 为长期治理约束，非排期项） |

### 12.2 建议结论（评审建议，待批准）

| # | 建议 | 一句话理由 |
|---|---|---|
| 1 | Pool 为唯一实现，Silo 只留 `resolve_tenant_db()` 缝 | SQLite 单写 + 已有拦截器链，Silo 代价远大于收益 |
| 2 | 0=platform、1=self、2..N=customer；常量集中在 `tenancy.py` | 与属性域 `tenant_id IN (0,?)` 完全兼容，禁止裸写 1 |
| 3 | 元数据平台共享；客户字段定制走属性字典 | 提前分叉会让生成器/缓存/升级同时复杂化 |
| 4 | admin 不跨租户，P2 即实现；运维通道 P4 | 现 `DataPermissionInterceptor` 对 admin 直通是最大破口 |
| 5 | P1 直接建复合唯一键 | 全局唯一会让租户间同编码冲突；命名索引可重建，内联 `UNIQUE` 走 12 步表重建 |
| 6 | P0+P1 先上线，P2 独立窗口 | P0/P1 零行为变更，可安全合并 |
| 7 | 环境放 P4，`tenants` 预留 `environment` 列 | 预留列避免以后改唯一键 |
| 8 | 租户群/主数据分发独立立项 | 属独立产品线能力，不能塞进 P1–P3 |
| 9 | 单 tenant + 多级 org/party 网络；判据加优先序 | 独立登录域/订阅计费任一成立即可升格 |
| 10 | `instances` + `instance_applications` 多对多 | 单应用是运维选择，不是模型约束 |
| 11 | 平台内核只由 migrations 出快照，不接业务 YAML；CI 断言 | 两套生成器会造成同表双真源（违反 R3） |
| 12 | 事实归属声明写入建表 PR 必填项 | 矩阵只写在文档不构成闸门 |
| 13 | `user_identities` 权威、实例 `users` 为投影，键 `(provider, external_subject)` | 键口径先定，避免 `users` 二次分叉 |
| 14 | 合同用 `integration_contract_parties` 子表，主表只留 owner+状态 | 避免两列 FK 的 NULL 语义与迁移成本 |
| 15 | hybrid 分工；iPaaS 不持租户清单/凭证明文；包只带 `secret_ref` | 责任边界清晰，凭证不离开平台 |
| 16 | `owner_scope` 只到 platform\|tenant；`scope_org_id` 是可用范围 | 不引入第三权限轴；非 owner 改端点/凭证 → 403 |
| 17 | `users.tenant_id` 单归属，不建 `tenant_members` | 一人多租户会放大权限/审计/缓存复杂度 |

---

## 13. UI 细化方案

### 13.1 设计原则

- **租户是上下文，不是页面参数**：URL 不带 tenant，前端不发 `X-Tenant-Id`；
- **单套 UI 多租户**：不为租户复制菜单/路由，差异靠元数据 + 权限 + 配置；
- **切换即重载**：切换后重新拉 bootstrap（元数据/权限/字典/菜单），清空业务缓存；
- **不暴露存在性**：跨租户资源统一 404/403，不提示"属于其他租户"。

### 13.2 组件与路由

| 组件/页面 | 位置 | 职责 | 权限 |
|---|---|---|---|
| `TenantBadge` | 全局头部 | 显示当前租户名 + 编码 tooltip | 所有登录用户 |
| `TenantSwitcher` | 头部（仅平台运维） | 切换租户 → 重写 session → 重拉 bootstrap | 平台运维（`support_access_grants`，P4）；本期普通用户不渲染（决策 17） |
| 租户选择页 | 登录后 | 平台运维登录且未指定租户时选择 | 平台运维 |
| `PlatformConsole` | `/platform/*` | 租户、放置、合同、外部系统、连接、身份映射 | `platform_admin`（服务端判定） |
| `TenantAdmin` | `/settings/*` | 租户档案、组织树、成员角色、连接订阅、审计 | 租户管理员；org 管理员仅子树 |
| 业务页面 | 现有路由 | **零改动**，不接收 tenant 参数 | 由服务端上下文决定 |
| 合同审批页 | `/platform/contracts/{id}` | 双方确认、版本 diff、生效时间 | 合同相关方 |
| 跨租户共享页（P4） | `/shared/*` | 显式"来源租户"列 + 横幅标识 | 合同授权方 |

### 13.3 状态与数据流

- 前端 store：`{ current, available, switching, bootstrapVersion }`；`bootstrap` 缓存键含 `tenant_id + user_id + meta_version`；
- 切换流程：`POST /api/v1/session/tenant` → 返回新 bootstrap → 失效缓存 → 保持当前 path（无权限则回首页）；
- 请求层：不带租户头；`403 tenant_mismatch` 统一拦截 → 刷新 bootstrap + 提示；
- 路由守卫：仅 `/platform/*` 校验平台管理员；业务路由不校验租户（服务端为准）；
- 多标签页：`BroadcastChannel('tenant')` 广播切换，其他标签页刷新数据；
- 深链接：带资源 id 的跨租户链接 → 404 页面，**不得**回退到"同 id 其他租户"。

### 13.4 错误态与空态

| 场景 | 展示 |
|---|---|
| 跨租户访问 | 404（不区分"不存在"与"无权"） |
| 租户停用 | 全屏提示 + 联系管理员；不允许切换绕过 |
| 放置未就绪 | 功能入口置灰 + "该应用未在当前实例开通" |
| 元数据版本不匹配 | 提示刷新/等待升级，不静默降级 |
| 隔离开关关闭（降级） | 顶部黄色横幅"租户隔离未启用" |

### 13.5 与现有页面兼容

- 现有列表/详情/导入向导零改动，仅新增头部组件与错误页；
- 导入向导显示当前租户，**禁止跨租户导入**；
- 打印/导出页眉变量：`tenant.name` / `tenant.code`（P3）；
- 附件下载失败统一 403 文案，不回显对象归属。

### 13.6 UI 验收

1. 普通用户看不到切换器（仅平台运维可见）；
2. 平台运维切换后菜单/字典/权限即时变化；
3. 跨租户深链接返回 404；
4. 切换时存在未保存表单 → 二次确认；
5. 多标签页同步切换；
6. `/platform/*` 仅平台管理员可见；
7. 隔离开关关闭时横幅提示且功能可用；
8. 打印/导出页眉含租户信息。

---

## 14. 实现细化方案

### 14.1 文件级改动（按阶段）

| 阶段 | 文件 | 改动 |
|---|---|---|
| P0 | `meta/core/tenancy.py`（新） | 三类表集合常量 + 判定函数 |
| P0 | `meta/tests/test_tenant_classification.py` | 快照全表分类断言 |
| P1 | `meta/schemas/tenant.yaml`（新） | 租户元数据（含 global_id/region/allowed_regions） |
| P1 | `meta/migrations/v286__tenant_foundation.py` | 建表 + 核心表加列/索引 + 种子 0/1 |
| P1 | `meta/tools/sync_schema.py` | 读 `tenancy` 生成列/索引；`--check` 漂移阻断 |
| P2 | `meta/core/tenant_context.py`（新） | 唯一入口 `get_current_tenant_id()` |
| P2 | `meta/core/interceptors/tenant_isolation_interceptor.py`（新） | 无上下文拒绝、写校验、注入条件 |
| P2 | `meta/core/action_context.py` / `bo_framework.py` / `action_executor.py` | 贯通 `tenant_id` |
| P2 | `meta/core/app_builder.py` / `meta/server.py` | 注册在 `DataPermissionInterceptor` 之前 |
| P2 | `meta/api/auth_api.py` 与各 API `_set_user_context` | 登录写 session、切换接口 |
| P3 | `print_template_service.py` / 控制参数 / 属性 / 附件 / 通知 / 审计 / 键模板 | 各域租户前置过滤 |
| P4 | 控制面表 + 集成四表租户化（T4.14） | 见 §3.7 |

### 14.2 请求生命周期

1. session 取 `user_id` + `tenant_id`（登录写入，切换接口重写）；
2. `tenant_context` 解析 → `TenantContext(tenant_id, platform_admin?)`；
3. `ActionContext` 注入 `tenant_id`；
4. `TenantIsolationInterceptor`（最前）：无上下文 → 403；写请求伪造 tenant → 覆盖；
5. `DataPermissionInterceptor`（其后）：org 范围过滤；
6. BO 层自动补 `tenant_id`；raw SQL 走 `tenant_sql_guard`；
7. 响应与审计携带 `tenant_id`。

### 14.3 实现约束

- 只允许 `get_current_tenant_id()` 取租户，**禁止从 query/body/header 读取**；
- 拦截器顺序在 `app_builder` 固化，并有测试断言顺序；
- admin 不豁免租户；平台运维走 `support_access_grants`（P4，带时限与审计）；
- YAML `tenancy` 与生成 SQL 同源，`sync_schema.py --check` 失败即阻断合并；
- `TENANT_ENFORCE_ENABLED` 默认 false；P2 合并后按实例打开；关闭时写 `tenant_bypass` 告警。

### 14.4 测试矩阵

| 层级 | 用例 | 入口 |
|---|---|---|
| 单元 | 分类、上下文、拦截器条件、SQL guard | `test.py --file` |
| 集成 | 双租户可见性、admin、伪造写入、跨租户 404/403、开关两路径 | `test.py --file` |
| E2E | 切换器、深链接、错误页、多标签同步 | Playwright（既有 e2e） |
| 性能 | 关键列表 `EXPLAIN` 走 `(tenant_id, ...)` 索引 | 手工脚本 |
| 静态 | schema 漂移、raw SQL 基线只减不增、拦截器顺序断言 | CI |

### 14.5 发布与回滚

- 顺序：**迁移（结构）→ 代码（开关 off）→ 打开开关 → 观察 → 清理基线**；
- 回滚：先关开关（不改 schema）；列保留向前兼容，回滚脚本只回数据不删列；
- 监控：无租户上下文请求数、`tenant_mismatch` 次数、跨租户告警、开关状态。

### 14.6 依赖顺序

P0 无依赖 → P1 依赖分类 → P2 依赖 P1 → P3 依赖 P2 → P4 独立立项（控制面/集成/租户群）。
