# 行业对标：平台 + 应用 + 多实例部署

> **文档定位**：对 [MULTI_PRODUCT_PLATFORM_ROADMAP.md](./MULTI_PRODUCT_PLATFORM_ROADMAP.md) 的方案做**外部校验**——把我们的每个关键设计决策，放到行业头部产品（Salesforce / ServiceNow / Microsoft Power Platform / SAP / Odoo）与云厂商参考架构（AWS SaaS Lens）中对照，回答三个问题：
>
> 1. 哪些决策**行业已验证**（可以放心）；
> 2. 哪些是**行业公认的坑**而我们尚未处理（必须补）；
> 3. 哪些是**我们独有的权衡**（需要说清理由，否则未来会被质疑）。
>
> **本文不改动方案**，只产出结论与差距清单。修正动作汇总在 §6。

---

## 一、对标对象与选择理由

| 对标对象 | 为什么选它 |
|---------|-----------|
| **Salesforce Platform** | "平台 + 第三方应用（AppExchange）"最成熟的商业实现：managed package、namespace、push upgrade、Platform Events |
| **ServiceNow** | 与我们的形态**最接近**：单一平台 + scoped application + Store 分发；且其核心卖点就是"**升级安全**"（upgrade-safe development） |
| **Microsoft Power Platform** | 托管/非托管解决方案的**层叠（solution layering）**模型，是"多应用共存于同一环境"最系统的设计 |
| **SAP（BTP / S/4HANA Cloud）** | 多租户与单租户**同一产品双形态**（多租户 vs single tenant edition）；client/mandant 与传输（transport）体系 |
| **Odoo** | "一库一租户 + 模块化应用"的开源标杆；多库路由（`--db-filter`）与模块升级脚本 |
| **AWS SaaS Lens / 多租户架构指南** | 厂商中立的**隔离模型词汇表**（Silo / Bridge / Pool），用于定位我们的选择 |

> 说明：本文结论以**厂商官方文档**为主（Salesforce Developer Docs / Microsoft Learn / ServiceNow Docs / SAP Architecture Center / AWS Docs），社区文章仅用于补充"实践中怎么用"。

---

## 二、八个维度的逐项对标

### 2.1 数据隔离模型

**行业做法**

| 产品 | 隔离粒度 | 模型 |
|------|---------|------|
| Salesforce | 共享 schema + org 隔离（多租户共享） | Pool |
| ServiceNow | **单实例单库** + Domain Separation（域/行级） | Pool |
| SAP S/4HANA Cloud（公有云） | **每个客户独立数据库实例**（HANA MDC tenant database） | Silo |
| Odoo | 一租户一库（`--db-filter` 路由）；同库多公司用行级规则 | Silo / Pool 两态 |
| AWS SaaS Lens 参考 | Silo（每租户一套）/ Bridge（每租户一 schema）/ Pool（共享表 + `tenant_id` + RLS） | 三模型 |

行业共识（AWS 指南 + 2026 年实践文章）：**约 70% 的 SaaS 走 Pool（共享库 + RLS）**；Silo 只在合规硬约束（HIPAA BAA / PCI L1 / 数据主权）或单租户负载需要时使用；**混合（Bridge）= 标准层 pooled + 企业层 siloed**，是当前主流落地形态。

**我们的做法**：`platform.db`（平台表）+ `data/<app_id>.db`（每应用一库）——Q4 已决策"双库并存"。

**判定：⚠️ 维度不同，需要说清**

行业切分的维度是**租户（客户）**；我们切分的维度是**应用（产品模块）**。二者**不是同一个轴**。行业里"平台 + 应用"场景反而**几乎都选同一个库**：

- ServiceNow：scoped app 的表与平台表**同库**（`x_<scope>_*` 前缀区分）；
- Salesforce：自定义对象与标准对象**同 schema**；
- Microsoft Dataverse：所有 solution 的表在**同一个 Dataverse 环境**内。

**这说明"同库多应用"完全可行且更简单。** 我们选"一应用一库"的真实理由不是隔离，而是 **Type 3（应用可独立部署成自己的 instance）**——即把**部署拓扑的切分点提前编码进数据层**。

> **必须写进方案的一句话**：我们的应用库服务的是**"可独立部署"**，不是**"多租户隔离"**。二者未来会叠加：若平台 SaaS 化，库的数量将变成 **应用数 × 租户数**（每租户每应用一库）。库的命名、创建/销毁生命周期、备份策略都必须按这个矩阵设计——**现在只需在方案里预留命名规则**（如 `<tenant>/<app>.db` 或 `<app>@<tenant>.db`），成本极低，返工成本极高。

---

### 2.2 应用封装与命名空间

**行业做法（高度一致）**

| 产品 | 命名空间机制 | 强制程度 |
|------|-------------|---------|
| Salesforce | namespace prefix；组件名自动带前缀（`ns__Obj__c`）；2GP 允许**多包共享同一 namespace** 并显式声明包间依赖 | 平台强制 |
| ServiceNow | scope `x_<company>_<app>`（≤18 字符）；**表名必须以 scope 前缀开头**；**build 期校验，不合规直接构建失败** | 构建期强制 |
| Microsoft | publisher prefix（`prefix_`），建表时指定 | 平台强制 |

**我们的做法**：`permission_namespace`（= `app_id`）+ 路由前缀 `/api/v1/apps/<app_id>` + 路由冲突检测。

**判定：❌ 缺"表名命名空间"**

我们有**权限**命名空间、**路由**命名空间，但**表名没有应用前缀**。行业三家**全部**强制表名前缀，ServiceNow 甚至在构建期就阻断不合规命名。后果很具体：两个应用各定义 `item` / `status` 这类通用名，就会**撞表**——而我们当前只有路由冲突检测（`_route_signature`），没有表名冲突检测。

**建议补充**：
1. `app.yaml` 声明 `table_prefix`（默认 = `app_id`），应用 BO 物理表名强制加前缀；
2. `build_app.py` 构建期校验（对齐 ServiceNow 的"构建失败而非运行期静默"）；
3. `register_apps()` 增加**表名冲突检测**（与路由冲突检测并列）。

> **注意代价**：加前缀会让平台侧通用能力（列表/详情/查询）需要通过元数据映射物理表名——我们的 BO 框架本就以元数据驱动，映射层已存在，改动可控。

---

### 2.3 应用包格式与制品

**行业做法**

| 产品 | 制品 | 事实源 |
|------|------|--------|
| Salesforce | 包版本（CLI 构建） | **Git 源码**（source-driven） |
| Microsoft | solution **zip**，但提供 SolutionPackager **拆成 XML** 便于源码管理 | 源码（unpacked） |
| ServiceNow | update set XML / Store app | 实例（builder instance） |
| Odoo | Python 模块目录 | Git 源码 |

**我们的做法**：`.bip` = zip（`manifest.json` + 应用目录）+ **逐文件 sha256**；`app.yaml` 为唯一事实源。

**判定：✅ 与行业一致，且有一处更强**

- 一致点："源码是事实源 + zip 是分发制品"是行业共识（Microsoft 甚至专门做 pack/unpack 让 zip 可入源码库）；
- 更强点：**逐文件 sha256 校验**。行业 solution zip 通常无校验和（Salesforce/ServiceNow 依赖平台侧签名与审核）。

**可补（低优先）**：包签名（vendor 身份）——行业由平台侧签名 + 人工审核保证来源可信；我们是内部平台，可后置。

---

### 2.4 安装 / 升级 / 卸载生命周期

**行业做法（三条硬规则）**

1. **删除不可传递**（ServiceNow 明确记录）：已发布应用中的"删除"**不会**随后续版本传递到订阅方实例。作者必须用"清空引用字段"等替代手法。
2. **卸载有依赖保护**（Microsoft）：solution 组件被其他 solution 依赖时，**运行时跟踪依赖并阻止卸载**。
3. **行为版本锁定**（Salesforce）：每个包有 `apiVersion`；平台改变默认语义（如 v67.0 起 Apex 默认改为 user mode）时，**旧版本包保持旧行为**。另有 push upgrade（ISV 主动推送升级到订阅方）、patch version、ancestor 版本决定可升级路径。

**我们的做法**：停机升级（Phase 1）→ 蓝绿（Phase 2）；卸载默认保留数据（`--purge-files` 才删目录）。

**判定：❌ 三条都有缺口**

| 缺口 | 行业规则 | 我们的现状 | 后果 |
|------|---------|-----------|------|
| **删除语义** | 删除不随版本传递 | 未定义 | 应用 v2 删掉一个字段/BO 时，安装 v2 若自动 DROP 列 → **丢数据**；若不删 → 元数据与物理表不一致 |
| **卸载依赖保护** | 有反向依赖则禁止卸载 | 只有 `dependencies` 声明，**无反向依赖检查** | 卸载 TMS 后 WMS 静默坏掉 |
| **行为版本锁定** | per-package apiVersion | 只有 `platform.min_version/max_version`（**准入校验**，非行为锁定） | 平台升级改变默认语义时，已装应用行为突变（Salesforce 正是为此引入 apiVersion） |

**建议补充**：
1. **"删除即废弃"语义**：应用升级时，移除的 BO/字段**只标记废弃**（元数据层 `deprecated: true`），**不物理删除**；物理清理走独立的、显式的管理操作。这与 §2.7 的 expand-contract 天然一致。
2. **卸载前置反向依赖检查**：`installed_apps` 表已有 `app_id` + `bo_ids`，据此可算出反向依赖；有依赖则拒绝卸载并给出明确提示。
3. **`platform.api_version`（应用声明 + 平台按版本选择兼容行为）**：Phase 1 只需在 `app.yaml` 预留字段并记录到 `installed_apps`；真正实现行为兼容层放 Phase 2/3。

---

### 2.5 应用依赖与平台版本约束

**行业做法**：Salesforce 2GP 显式声明包依赖 + ancestor 版本；Microsoft 运行时跟踪依赖；ServiceNow Store 应用有依赖声明。

**我们的做法**：`dependencies: [{app, min_version, optional}]` + `platform: {min_version, max_version}`。

**判定：✅ 设计方向一致，❌ 缺执行**

声明机制与行业对齐，但**"声明"到"执行"之间缺两步**：① 安装时校验依赖是否满足（版本区间）；② 卸载时反向依赖检查（见 2.4）。

---

### 2.6 跨应用 / 跨边界集成

**行业做法**：**Transactional Outbox 是标准答案**，无争议。

- 核心：outbox 记录与业务写**在同一数据库事务**内提交；独立 relay 进程读取未发布行并投递；
- 投递语义：**至少一次**（relay 在"已投递未标记"间崩溃会重投）⇒ **消费端必须幂等**（用事件唯一 ID 去重）；
- relay 两种实现：**轮询**（简单、延迟 = 轮询间隔）与 **CDC / 日志尾部读取**（Debezium 等，亚秒级、无轮询开销）；
- 工程细节（行业公认）：outbox 表 PK 单调递增**保序**、`published_at IS NULL` 建索引、已发布行按 TTL 清理。

**我们的做法**：§6.14 outbox + Dispatcher + 幂等消费 + 事件契约；且已识别"SQLite WAL 下跨库事务不保证原子"⇒ 事件必须与业务写同库同事务。

**判定：✅ 完全一致，且我们识别了关键约束**

我们选的方向与行业标准答案**逐条对应**，且"事件与业务写同库同事务"正是 outbox 的本质要求。

**唯一需要显式接受的取舍**：行业建议"**先轮询，规模上来再上 CDC**"。但 **SQLite 没有成熟的 WAL 尾部读取生态**（Debezium 不支持 SQLite）⇒ **我们只有轮询这一条路**。建议在 §6.14 明确写出："本项目不做 CDC，投递延迟 = 轮询间隔"，并把轮询间隔、批量大小、outbox 表清理策略列为可调参数。

---

### 2.7 部署拓扑与零停机升级

**行业做法**：零停机 schema 演进有**两派**，且行业共识是**先 expand-contract，蓝绿留作特例**。

| | Expand-Contract（并行变更） | Blue-Green |
|---|---|---|
| 基础设施 | 单库 | **两套完整环境** |
| 回滚 | 瞬时（旧结构仍在） | 瞬时（切路由） |
| 数据同步 | **不需要** | **必需**（且是难点：数据库会持续写入，需复制 + 追平） |
| 适用 | 列级增量变更、大表、持续交付 | 跨 DB 版本迁移、与大规模应用重写耦合的原子切换 |

行业明确的建议：**"默认 expand-contract；blue-green 用于需要原子切换、且能承受两套环境的场景"**；对**数据库**做蓝绿最难的不是切换，而是**状态同步**。

**我们的做法**：Q2 决策 = 停机升级（Phase 1）→ **蓝绿部署**（Phase 2 首项 V2-1）；**方案中没有 expand-contract**。

**判定：❌ 这是本次对标中最重要的缺口**

我们的路径**跳过了行业公认的中间层**。具体风险：我们是 SQLite 单机部署，蓝绿意味着**整库复制 + 双向追平**——对一个持续写入的 SQLite 库，这需要自建复制机制，成本与风险都远高于 expand-contract，而收益只是"省下数秒重启"。

**建议修正 Q2 的落地路径**（决策目标不变，改实现顺序）：

| 阶段 | 原方案 | 建议修正 |
|------|--------|---------|
| Phase 1 | 停机升级 | **停机升级 + 应用迁移脚本必须"向后兼容两个版本"**（即 expand-contract 的纪律） |
| Phase 2 | 蓝绿部署 | **先做 expand-contract 工具化**（迁移脚本分 expand/migrate/contract 三阶段，平台校验阶段顺序）；蓝绿保留给"跨引擎 / 跨大版本"场景 |
| Phase 3 | 热加载（评估项） | 不变 |

> 这样改的收益：Phase 1 起就获得"**任一时刻旧代码与新 schema 兼容**"的性质 ⇒ 升级失败可直接回滚代码而不动数据，**不依赖两套环境**。蓝绿从"必须做的基础设施"降为"特定场景的工具"。

---

### 2.8 权限、可见性与治理

**行业做法**

| 机制 | 行业实现 |
|------|---------|
| **应用间默认不可见** | ServiceNow：scoped app 的表/脚本/API **默认对其他 scope 不可见**；跨 scope 访问必须**显式授权**（表上的 `accessibleFrom` / `callerAccess` + `sys_scope_privilege` 授权记录） |
| **构建期强制规范** | ServiceNow：命名/前缀不合规 → **build 失败**（而非运行期静默出错） |
| **许可（Licensing）** | Salesforce：**平台不强制**，由包作者自己实现（`UserInfo.isCurrentUserLicensed(ns)`），平台只提供 API |
| **升级安全** | ServiceNow 的核心价值主张：scoped app + 命名规则 + 不可删除语义，共同保证**平台升级不破坏应用** |

**我们的做法**：`permission_namespace` + `product_binding`（fixed/multi）+ `allowed_platform_modules`（白名单阻断越界 import）。

**判定：⚠️ 方向对，但缺"应用间可见性"这一层**

`allowed_platform_modules` 白名单是**应用 → 平台**方向的约束（做得好，行业少见），但**应用 ↔ 应用**方向没有约束：A 应用可以直接读 B 应用的 BO，平台不会拦。ServiceNow 的模型是"默认拒绝 + 显式授权"。

**建议**：
- Phase 1：把"应用间默认不可访问"写成**规范**（`dependencies` 声明了才能访问），暂不强制；
- Phase 2：引入**跨应用访问授权表**（对齐 `sys_scope_privilege`），默认拒绝、显式授予。

---

### 2.9 共享主数据层的归属（v1.30 新增：Material / Location 该放哪一层）

**问题**：`Material`（物料/产品主数据）与 `Location`（仓库/库位）不属于任何单个应用（WMS / TMS / 采购 / 生产都要用），也不该进技术平台层。行业是否在"技术平台 ↔ 业务应用"之间设一个**共享主数据层**？

**行业做法**

| 维度 | 行业实现 |
|------|---------|
| **逻辑分层，物理不拆** | SAP 有明确的**跨应用组件（CA）**，MDG 挂在其下（`CA-MDG`，Material 域 `CA-MDG-APP-MM`）；但 S/4 自身的 Material / Business Partner **就住在核心**，MDG 只是**治理层**（运行态数据仍回核心）。ServiceNow 用 **CSDM Foundation 域**承载"被其他域引用的基础数据"，且 Foundation **明确包含 Location**。Dataverse 被定位为 "business data platform"。Odoo 没有"层"概念，而是**被依赖模块**（`stock` / `product`，靠 manifest `depends` 共享） |
| **单一写者** | 全部厂商都是单写者：SAP 经 **Change Request** 写入核心/MDG；Oracle 由 **Item Master Org** 唯一写入、其他 org 只做分配引用；D365 **明确单向**（F&O → Dataverse），官方"不建议"双向 |
| **跨模块读取** | 主流一律**同库直接读**：SAP 固定表名跨模块共享（`MARA`(client) → `MARC`(plant) → `MARD`(storage location)）；Oracle 同库 `MTL_*` + KFF；Odoo 同 schema ORM `many2one` / `_inherit`；Salesforce 单库 SOQL JOIN。**唯一跨物理边界的是 D365 dual-write**，代价是**每消费方一份副本 + 映射维护**，靠 integration key / alternate key 对齐 |
| **标识契约** | **代理键 + 语义键双层**是通行做法：Oracle Item = `INVENTORY_ITEM_ID` + **System Items KFF**；Locator = `INVENTORY_LOCATION_ID` + **Stock Locators KFF**；SAP = 内部号 + **`MATNR`**；Salesforce / NetSuite 用 **External ID** 支持确定性 upsert |
| **生命周期** | SAP：Change Request + **Edition**（版本快照）+ **Validity Period** + Delete Flag；Odoo：`active=False` 停用而非删除 ⇒ **"停用/删除即废弃、物理列保留"是通行纪律** |
| **何时升级为独立实例** | 只在**跨系统集成 / 独立交付 / 外部权威源**时发生：SAP **MDI** 把主数据集中为 hub（event log + distribution model，异步近实时）；**Federated MDG** = 核心 MDG + 应用 MDG **两层独立实例**。⇒ **没有厂商因为"被多个应用共享"就把主数据拆成独立服务** |

**判定：✅ 该设"逻辑层"，但不该立即拆"独立实例"**

- 头部产品的**运行态**主数据**全部与消费方同库/同进程**（SAP / Oracle / Odoo / Salesforce / ServiceNow / NetSuite 无例外）；所谓"独立层"是**逻辑归属与治理**上的分层（CA / CSDM Foundation / 被依赖模块 / Dataverse），不是物理上的新运行时。
- 真正触发物理拆分的是**跨边界**：跨系统、跨交付、外部权威源 ⇒ 对应 SAP MDI / Federated MDG / D365 dual-write。这与我们 roadmap 里 PoC 3 的**触发式启动**写法同构。

**与我们硬约束的对照**

| 我们的约束 | 与行业的关系 | 结论 |
|---|---|---|
| 每应用独立库、**跨库不 JOIN / 不建外键** | 行业主流是**同库共享**（SAP/Oracle/Odoo/Salesforce 全体）。但注意：**SQLite `ATTACH` 在单连接内技术上支持跨库 JOIN** ⇒ 该约束是**边界纪律**（为多实例可拆分），**不是技术限制** | ⚠️ 保留纪律，但须写明它**是策略选择**而非能力缺失 |
| 跨应用读 = `ATTACH` **只读视图** | D365 dual-write 是**物理副本**（复制延迟 + 映射维护）；`ATTACH` 只读视图是**同进程实时读、零复制** ⇒ 一致性上**等价于主流同库直读** | ✅ 一致性等价；差别只在"多实例时失效" ⇒ Type 2 足够 |
| 跨应用写 = 事件 + 最终一致（outbox + 幂等） | 与 SAP **MDI**（event log + distribution model + 幂等消费）、D365 dual-write（异步 + replay/catch-up）**完全同构** | ✅ 保留 |
| **表名无应用前缀会静默冲突**（v1.27 实测） | 全部厂商都有命名空间做法（SAP 靠 `MANDT` + 固定表名、Odoo 同 schema **继承而非覆盖**、Salesforce 元数据命名空间、ServiceNow scope 前缀） | ❌ **我们独有的缺口**：`table_prefix` 必须在主数据落地**之前**实现 |

**仓库 vs 库位：分属两层，不应同级**

| 厂商 | 仓库的归属 | 库位的归属 |
|---|---|---|
| SAP | **`Plant` = 组织单位**；Storage Location 是 Plant 下 IM 的**最低组织单位** | `Storage Bin` 是 WM/EWM 内最低层（**主数据**，仅 WM/EWM 激活时存在） |
| Oracle | **`Inventory Org`（即仓库/DC）= 组织单位**（映射 1 business unit / legal entity / ledger） | `Subinventory` / `Locator` 在其下；**`INV_ITEM_LOCATIONS` 的键 = `INVENTORY_LOCATION_ID + ORGANIZATION_ID`** ⇒ locator id **仅在 org 内唯一**，单独按 id 关联会**静默跨 org** |
| Odoo | `stock.warehouse` = location 树的**视图节点**（组织语义） | `stock.location` = 统一模型（含库位） |
| NetSuite | `location` = **分类 + 角色访问限制**（Role 只能看指定 Location） | 同 record 模型 |
| ServiceNow | Location 归 **CSDM Foundation**（跨产品基础数据） | — |

**结论**：
1. **仓库 = 组织/权限维度**（与 `Plant` / `Inventory Org` / Legal Entity 同级），**权限命名空间挂仓库级**；没有任何厂商把"仓库"做成某个业务应用的私有主数据表。
2. **库位 = 仓库下的主数据**，**必须带复合键**（对齐 Oracle：`location_id + warehouse_id`）—— 单独按 id 关联会**静默串仓**。
3. 落地形态：一张 `Location` 主数据表 + `location_type ∈ {WAREHOUSE, BIN}`；`WAREHOUSE` 行**双身份**（既是主数据、又被组织/权限层引用），`BIN` 行 `parent_warehouse_id` 必填。**SAP Business ByDesign 即如此**（Location 在 Supply Chain Design Master Data 维护，同时 3PL 仓库 site 建在 Organization Structure，带 Valid From/To）。

**来源**：SAP MDG Operations Guide（ACH `CA-MDG`）、SAP Architecture Center《Master Data Integration 参考架构》、SAP EWM 组织单位文档、`MARA`→`MARC`→`MARD` 表层级；Oracle *Inventory Organization Parameters*（`MASTER_ORGANIZATION_ID`）、`INV_ITEM_LOCATIONS`、Key Flexfields（MSTK / MTLL）；Odoo 官方 manifest `depends` 与 `stock_warehouses` 文档；Salesforce 多租户平台架构 + External ID upsert 集成模式；ServiceNow CSDM 101 Primer；Microsoft Learn dual-write overview / product mapping；NetSuite `location` 与 role 访问限制。
> ⚠️ 二手来源待一手确认：SAP MDG 的 Change Request / Edition / Validity Period 细节、Federated MDG 两层实例、ByD 的 Location 双身份、NetSuite `externalId`（每 record 仅 1 个、大小写不敏感）。

---

### 2.10 外部系统执行的集成契约（v1.34 新增：`external_systems` 字段依据）

`app.yaml` 的 `external_systems:` 段（roadmap §6.2.5）表达"能力由外部系统执行 + 集成契约"。本节对标头部产品对同一问题的表达，结论：**方向、幂等、降级三项被证据支持；`protocol` / `master_data_owner` / `degradation` 三处需修正**（三处均已实现）。

| 产品 | 执行归属 | 接口 / 方向 | 主数据 golden source | 幂等 / 对账 | 断连降级 |
|---|---|---|---|---|---|
| SAP S/4HANA（EWM 家族） | embedded EWM＝内部；decentralized EWM＝混合（EWM 管仓位级执行，ERP `IM` 管评估/财务库存）；外部 WMS 时 SAP 只保留 `IM` 记账 | CIF（qRFC）+ IDoc/DRF，双向 | ERP 为物料/客户/供应商源，下发 EWM | qRFC 队列失败重处理；库存回写 `IM` 对账 | queue（队列重放）；block 无产品机制 |
| D365 SCM | 混合：仓库级 `Use warehouse management processes` 决定该仓是否由 WMS 执行；WMS-only 模式仅执行、订单/财务在外部 ERP | data entity 报文 + business event，双向（inbound/outbound shipment order message） | 可指定 `Product master source system` —— **每类主数据只能有一个外部系统负责** | `MessageId` 逐条处理 + 消息版本化；队列态 Queued/Processed/Canceled/Failed，可重排队 | queue（默认 1 分钟批重试）+ 对账报表 |
| Oracle Fusion WMS / WMS Cloud | 混合：WMS 独立执行；`facility` + Parent/Child company 支持 3PL | REST/HTTPS、SFTP 文件，双向；ERP 走预置集成 | item/location/supplier/company 由 ERP 定义后入 WMS | output interface 错误回写 + resend；未见显式幂等键 | queue（interface 记录保留/重发）+ 库存汇总定时核对 |
| Siemens Opcenter Execution | 外部执行（相对 ERP）：MES 管工单执行/在制/质量，ERP 管订单与成本 | 与 SAP 双向：工单/数量下发，报工/质检回传 | ERP 主数据；按 site 部署 + 全局模板（design once, deploy anywhere） | 未找到官方证据 | 未找到官方证据 |
| SAP TM | 混合：TM 执行运输计划/执行/结算，承运商/3PL 是外部执行方 | embedded 同库；decentralized 走 qRFC/IDoc（第三方证据） | ERP 主数据 + TM 自有业务伙伴/资源 | 未找到官方证据 | 未找到官方证据 |

**被证据支持的设计**

1. `direction ∈ {inbound, outbound, both}`：D365 的 inbound/outbound shipment order message 与 Oracle 的 inbound/outbound interface 分类直接对应。
2. 外部业务键必填（实现字段名 `external_key_field`）：D365 按 `MessageId` 逐条处理且消息不可变版本化；Oracle 以 interface 记录 + resend 兜底。行业没有"不声明幂等"的成功集成。
3. "未声明 = 零影响"：所有厂商的外部执行都是**按仓库/站点/设施**选择性启用，未启用即完全走内部流程。

**需修正的三处（三处均已实现，实现见 roadmap §6.2.5 (4)）**

1. ✅ **`protocol` 混了传输与报文格式**：行业里 IDoc 是**报文格式**（transport 是 qRFC/消息队列），另有 SFTP 批量文件、REST/business event。已拆为 `transport` + `format`。**取值未采用本文建议的 `{api, event, queue, bus}`**，而是直接复用运行期 `integration_connection` 的既有词汇 `transport ∈ {rest, webhook, file, b2b}` + `format ∈ {json, xml, csv, idoc}` —— 理由是连接行为已有单一事实，再引入第三套词汇会制造新的映射层。
2. ✅ **`master_data_owner` 单值 —— 二次复核推翻此前的"按主数据类型拆分"建议**。官方证据的实际粒度是**源系统**，不是主数据类型：D365 只有 `Product master source system`（"只有一个源系统可标记为产品主数据维护方"），customer / vendor / warehouse **没有**各自的 source 字段（[setup](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/wms-only-mode-setup)、[exchange data](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/wms-only-mode-exchange-data)）；Oracle 用 `Item Master Organization` 统一定义 item 再分配到 inventory organization（[Item Organizations](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faipr/item-organizations.html)）。真正"逐属性"的是 MDM（IBM：每个属性只能有 MDM 或源系统之一，[官方](https://www.ibm.com/docs/en/imdm/11.5?topic=mdm-before-you-implement-hybrid)），属于我们这一层之下的粒度。
   ⇒ **结论**：`master_data_owner` 保持单值（与 D365/Oracle 一致，不引入主数据类型映射表）。被三家同时证实的真正缺口是**执行 ≠ 库存真相**：D365 WMS-only 用 Non-valuated + `Warehouse inventory owner` + "Create source system on-hand inventory" 对账；Oracle 明确外部 WMS 的 on-hand 是 source of truth、Oracle Inventory 只保留汇总余额并对其对齐（[Synchronizing Inventory Balances](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faips/inv-synchronizing-inventory-balances.html)）；SAP 用 `/SCWM/ERP_STOCKCHECK` 库存比较对账（**二手**）。
   ⇒ **方案（已实现）**：新增 `inventory_truth_owner ∈ {internal, external, shared}`，缺省继承 `master_data_owner`；解析期即物化该值，下游不再二次推导（词汇直接复用常量别名，不写第二份字面量）。

3. ✅ **`degradation` 缺对账组合 —— 已核定并实现**：**没有任何厂商**提供 `continue / queue / block` 这类显式枚举（最接近的是投递保证 QoS `Best Effort / Exactly Once / EOIO` 与 `reconnect / reconnect-forever` 策略），因此本字段是**业务策略声明**，不是从产品里抄来的能力开关。但"排队必配对账"有强证据：SAP 架构指引明确要求 *bounded retries + reconcile accepted messages with completed business operations*（[SAP reference architecture](https://architecture.learning.sap.com/docs/ref-arch/6501d5)）；Oracle 25C 有 Reconciliation Workbench、26C 有 Inventory Discrepancies（[官方](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmol/inventory-discrepency-in-reconciliation-workbench.html)）；反例是 **D365 message processor 自身没有跨系统对账**，只有 Queued/Processed/Failed + 重排与消息日志 —— 说明对账不能假定消息中心自带，必须显式声明。
   ⇒ **方案（已实现）**：`degradation ∈ {continue, queue, queue_with_reconciliation, block}`；新增可选 `reconciliation: {frequency: realtime | hourly | shift | daily, carrier: report | api | file}`，其中 `direction` 与 `source_of_truth` **分别继承** `direction` 与 `inventory_truth_owner`（在 reconciliation 内重复声明会直接报错）。`queue_with_reconciliation` 与 `reconciliation` **双向成对**校验，缺一或多一均启动期失败。`block` 保留但标注为**业务策略**。

#### 2.10.1 其他厂商复核（v1.35 新增：执行类产品 + 集成平台）

> 目的：验证「`master_data_owner` 单值 / `external_key_field` 命名 / `degradation` 四值」在 SAP / D365 / Oracle 之外是否仍成立。

| 厂商 | 启用粒度 | 主数据 / 库存真相 | 可靠性机制 | 对我们的结论 |
|---|---|---|---|---|
| Infor CloudSuite WMS | **设施级**（enterprise / DC / warehouse facility，操作前必须选层） | item 企业级创建、仓库级可覆盖（cycle class / 上架策略）；host 接口由 `ERPINTERFACE` 等系统设置开关 | 事件生成 XML 写 **transmit log**；事务导出到 host | 启用粒度属激活轴，不进 `external_systems` |
| NetSuite WMS | **Location 级**（账户开关 + `Use Warehouse Management` / `Use Bins`） | 无 host ERP：WMS 是 SuiteApp，事务实时更新 NetSuite 库存 ⇒ **库存真相 = 自身** | 无外部队列 / 重放 | 补上 `inventory_truth_owner=internal` 的实证 |
| Manhattan Active WM | 未取到（docs.manh.com 需登录） | 未取到 | 未取到 | 证据缺口，不作事实引用 |
| Blue Yonder | **site 级** | 未取到 | 失败消息**自动重处理**（automated reprocessing）、按 site/vendor 可配、状态可见 | "失败消息重处理"是产品机制 |
| Körber | 仅营销页 | 无 | 无 | 不引用 |
| MuleSoft | — | — | 无 QoS 枚举；**Reconnection Strategy** None / Standard / **Forever**（frequency / count / **failsDeployment**）；MQ 声明 **at-least-once**、FIFO 保序；**DLQ + max redelivery** | 断连三态是**派生**，不是厂商的一等枚举 |
| Boomi | — | — | **Connection + Operation** 两件套；Try/Catch（Retry 0–5，失败可继续或终止）；**Dead Letter Queue + Rerun Document** | 同上；重放是文档级操作 |
| Workday | — | **Integration System**＝与外部系统的租户级定义；(System ID, Integration ID) 为**两段作用域键** | 无 DLQ 官方文档 | 幂等键必须**带作用域**，与 `external_identifiers` 的 (system_ref, external_key) 同构 |

**四条结论**

1. **确认**：`master_data_owner` 保持单值 + 新增 `inventory_truth_owner` 不变；NetSuite 补上 `internal` 分支实证（WMS 内嵌、库存真相即自身）。
2. **确认并强化**：`external_key_field` **不**改名为 `idempotency_key`。Workday 的 (System ID, Integration ID) 与 Salesforce External ID（唯一性需另加 `Unique`，多匹配返回 300）都说明业务键必须**带作用域、唯一性由存储保证** —— 这正是 `external_identifiers` 的 `UNIQUE(tenant_id, entity_type, system_kind, system_ref, external_key)`。叫 idempotency 会与消息层去重（Message ID / DLQ 重放）混为一谈。
3. **不新增** `delivery_guarantee` / `retry` 字段。证据只支持「投递保证 + 重试 + 对账」是**运行时**拆法，而 `continue / queue / block` 是**业务意图**；本期声明段无消费方，提前加字段等于固化未接线的语义。改为记录派生口径：`continue → Best Effort`、`queue → 持久化队列 + bounded retry`、`queue_with_reconciliation → 前者 + 对账作业`、`block → 策略性阻断（非传输层能力）`。
4. **不新增** `enablement_scope`。Infor / NetSuite / Blue Yonder / D365 确实都按设施 / 站点 / location 开关，但该维度已由 `app_activation(scope_type, scope_id)` 承担（roadmap §6.2.5 (5)）；放进 `external_systems` 会形成第二个 scope 事实。

**证据缺口**：Manhattan（官方文档需登录）、Körber（仅营销页）、Blue Yonder 的主数据与对账、Workday 的 DLQ —— 均未取到官方原文，禁止当作已证实结论引用。

**来源（官方优先）**
- [D365：仓库配置（Use warehouse management processes）](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/warehouse-configuration)
- [D365：WMS-only 模式与外部 ERP](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/wms-only-mode-external-erp)
- [D365：WMS-only 主数据交换（每类主数据唯一源系统）](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/wms-only-mode-exchange-data)
- [D365：消息处理器（队列状态/重排）](https://learn.microsoft.com/en-us/dynamics365/supply-chain/message-processor/message-processor)
- [Oracle Fusion WMS：集成类型（inbound/outbound）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/faips/wm-overview-of-integration-types.html)
- [Oracle WMS Cloud：父子公司与 facility](https://docs.oracle.com/en/cloud/saas/warehouse-management/21c/owmcg/system-overview.html)
- [SAP EWM 产品页（embedded / decentralized）](https://www.sap.com/products/scm/extended-warehouse-management.html)
- [Siemens：design once, deploy anywhere](https://blogs.sw.siemens.com/opcenter/why-your-mes-mom-is-the-foundation-for-industrial-ai-success/)

> ⚠️ 二手来源待一手确认：SAP decentralized EWM 的 qRFC 错误处理与库存对账细则（CIF/qRFC 分工为第三方资料）、SAP TM 组织单元与集成机制、Opcenter/Manhattan 的幂等与断连降级（均未找到官方文本）。

### 2.11 部署拓扑对象（v1.34 新增：环境 / 实例 / 实例内隔离）

问题：外部执行能力挂在"哪个部署单元"上，必须先定义拓扑对象。本节对标头部产品**描述部署拓扑时用的对象**，并明确区分业务组织对象。

| 产品 | 环境层 | 实例层 | 实例内隔离层 | 明确的业务对象反例 |
|---|---|---|---|---|
| SAP ERP / S/4HANA | Landscape（DEV/QAS/PRD）；S/4HANA Cloud 3SL：starter/development/test/production | System（SID，独立 DB） | **Client（Mandant）**：System 内自带主数据/用户的封闭单元 | Company code、plant、storage location |
| SAP BTP | Subaccount（常拆 dev/test/prod） | Global account → Directory → Subaccount | 各服务自带 org/space/tenant | —（官方 Account Model 正文未取得，标注为**未验证**） |
| Dynamics 365 | Environment：Production / Sandbox / Trial / Developer；LCS Tier 1=开发 VM、Tier 2+=沙箱 | Environment ≈ Instance（1 租户 1 生产实例） | Dataverse 库 + business unit / security role | **Legal entity / operating unit** 属组织模型 |
| Oracle Fusion Cloud | Production / Test / Development(ATE) / Demo | Fusion environment（一套应用实例，绑 tenancy/region/identity domain） | OCI compartment + Identity domain + 库内 schema | WMS Cloud 的 **company（父子）/ facility** |
| Salesforce | Sandbox：Developer / Developer Pro / Partial Copy / Full；Scratch Org | **Org**（生产与沙箱是不同 Org） | 无第三层（要隔离就再开 Org） | Account、Business Unit |
| Workday | Production / Sandbox / Sandbox Preview；Implementation Tenant | **Tenant**（唯一 URL，库内安全隔离） | 同 tenant 内 company / supervisory org（业务） | Company、Supervisory Organization |
| ServiceNow | Instance：DEV/TEST/STAGE/UAT/PROD | 每客户独立 instance | **Domain Separation**（单实例内逻辑 domain 承载多租户） | Department、Location、CI |
| NetSuite | Production / Sandbox / Release Preview / Development | **Account**（独立库，可 refresh 覆盖） | 无独立隔离层（靠多 account） | Subsidiary、Location、Class |
| Siemens Opcenter | 部署环境按项目惯例 | 中央安装承载多 plant | 多 plant 数据可见性隔离 | Site/Area/Line/Work Center 是执行组织（Enterprise→Site 层级**未取到官方原文**） |
| Kubernetes（参照） | 无原生"环境"对象（namespace/label 约定） | Cluster | **Namespace**（名作用域、配额） | Node / 团队标签不是隔离边界 |

**六条结论**

1. **最小拓扑集 = 环境 → 实例 → 实例内命名空间**。K8s 证明"环境"可以只是约定而非对象；实例（唯一地址 + 独立库）与隔离层不可省。
2. **"环境"与"租户"常由同一对象承载**：SAP Client（同一 System 内既隔离数据又当 100/200/300）、Salesforce Org/Sandbox、Workday Tenant、NetSuite Account。反例是 ServiceNow（instance 承载环境、domain 承载租户）与 SAP BTP（subaccount 承载环境、global account 承载合同）。
3. **实例内隔离四式**：client（SAP）/ domain（ServiceNow）/ namespace（K8s）/ schema-or-database（自研与多数 SaaS）。SaaS 偏好独立实例/独立库，因为 refresh/clone 以库为单位。
4. **SaaS 与自建决定粒度**：SaaS 的"环境"= 再开实例 + 克隆刷新（成本低）；自建 SAP 新建 System 需重装、Client Copy 近零成本 ⇒ 环境落在 client。**拓扑粒度由复制成本模型决定**，不是审美。
5. **业务组织混入拓扑的后果**：法人/工厂/仓库随组织重组而变，一旦成为部署单元或隔离开关，会导致部署单元爆炸、跨法人合并报表断裂、权限与主数据迁移强耦合、"一实例多工厂"不可行（Opcenter 在应用层用 multi-plant 解决）。
6. **对本平台的映射建议**：只需 4 个拓扑对象 —— `environment`（标签，不做隔离）、`instance`（唯一 id + host/端口 + DB 根 + 版本）、`tenant/client`（库内分区键或独立库；SaaS 化前可不建）、`app_namespace`（单实例多应用的挂载点）。DB schema 只是 tenant 的实现映射；部署模板是制品；**legal entity / plant / warehouse 一律不进拓扑模型**。

**本仓库现状对照（如实记录）**

| 拓扑层 | 现状 | 缺口 |
|---|---|---|
| 环境 | [deploy_topology.yaml](../../tools/config/deploy_topology.yaml) 的 target 名（staging/prod/dev/preview）+ `DeployTarget` | 环境无显式对象，仅作 target 名/标签 |
| 实例 | **无显式对象**：事实上的实例 = 端口（`scripts/ports.json` / `.runtime/port_registry.json`）+ `deploy_root` + `db_path` | 缺 `instances:` 段（roadmap §2.1 L2 已标注）；Type 1/2/3 靠人记端口组合 |
| 实例内 | `installed_apps`（platform.db）+ `ENABLED_APPS` + `APP_DB_ROUTING`（库形态）+ `table_prefix` | 无 tenant/client 层（当前单租户假设） |
| 应用装载 | `deploy_topology.yaml` 的 `apps:` 列表（SSOT，未登记的 app 文件 resolve 直接报错） | 应用与实例的关系只在部署配置里，未进领域模型 |

> 结论：**不要**为"外部执行/启用维度"新建拓扑对象；现有缺口是**实例对象缺失**（实例仍是端口+目录的隐式组合），这是 Type 3 的前置条件，与 `app_activation` 无关。

**来源（官方优先）**
- [SAP S/4HANA Cloud 3SL（starter/development/test/production）](https://assets.dm.ux.sap.com/bo-sap-innovation-summit-bolivia/pdfs/demopod_saps4hana_sap_summit_bolivia_saps4hanacloud_ste_customer.pdf)
- [D365：环境类型与层级（LCS）](https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/dev-itpro/get-started/service-description)
- [Power Platform：Environments 概述](https://learn.microsoft.com/en-us/power-platform/admin/environments-overview)
- [D365：组织与组织层级（legal entity 属业务模型）](https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/fin-ops/organization-administration/organizations-organizational-hierarchies)
- [Oracle Fusion Applications：规划 environment](https://docs.oracle.com/en-us/iaas/Content/fusion-applications/plan-environment.htm)
- [Salesforce：基础（Org 概念）](https://resources.docs.salesforce.com/200/11/en-us/sfdc/pdf/basics.pdf)
- [Salesforce：Scratch Org](https://developer.salesforce.com/docs/atlas.en-us.sfdx_dev.meta/sfdx_dev/sfdx_dev_scratch_orgs.htm)
- [Workday：Tenants and Tools（tenant 类型）](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/workday-tenants-and-tools.html)
- [ServiceNow：Domain Separation](https://www.servicenow.com/docs/r/zurich/platform-security/bp-what-is-domain-separation.html)
- [NetSuite：Account 类型（Production/Sandbox/Release Preview）](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/subsect_1121105332.html)
- [Kubernetes：Namespaces](https://kubernetes.io/docs/concepts/overview/working-with-objects/namespaces/)

> ⚠️ 未取得官方原文：SAP Client 定义与 BTP Account Model（help.sap.com 动态页面）、Opcenter Enterprise→Site 层级。Client 编号 100/200/300 的惯例为第三方资料。

---

## 三、三个最重要的发现

### 发现 1（认知修正）：我们切分的轴与行业不同

行业按**租户**切数据；我们按**应用**切数据。这不是对错问题，但必须**明确写下理由**：我们的应用库服务的是"**可独立部署成 instance**"，不是"多租户隔离"。

**必须同时预留的**：库的命名规则要能扩展到 `<tenant>/<app>` 二维矩阵，否则未来 SaaS 化时库命名会成为硬约束。

### 发现 2（最大缺口）：缺少"升级安全"的完整机制

ServiceNow 把"**平台升级不破坏已装应用**"当作整个应用生态的立身之本，靠三件事实现：**scoped 命名 + 构建期强制 + 删除不可传递**。

我们的方案有 `platform.min_version/max_version`（准入校验），但缺：**表名命名空间**（2.2）、**删除语义**（2.4）、**行为版本锁定**（2.4）。这三项恰好是 ServiceNow 那三件事的对应物。

> **为什么这条最重要**：应用生态一旦有第三方参与，"平台升级把应用搞坏"是最致命的信任损失；而这三个机制**在 Phase 1 补充的成本最低**（都是规范 + 校验，不是架构改造），越晚补越贵。

### 发现 3（路径修正）：零停机应走 expand-contract，而非直接蓝绿

行业共识是"默认 expand-contract，蓝绿是特例"。我们跳过 expand-contract 直接规划蓝绿，对 SQLite 单机而言成本/风险倒挂。**决策目标（零停机）不变，只改实现顺序。**

---

## 四、行业已验证、我们可以放心的决策

| 我们的决策 | 行业对应 | 结论 |
|-----------|---------|------|
| `.bip` = zip + manifest，`app.yaml` 为事实源 | Microsoft solution zip + SolutionPackager；Salesforce source-driven | ✅ 一致（且我们多了逐文件 sha256） |
| outbox + 幂等消费 + 事件契约（§6.14） | Transactional Outbox（行业标准答案） | ✅ 完全一致 |
| 事件与业务写**同库同事务** | outbox 的本质要求 | ✅ 正确且关键 |
| 应用间依赖声明（`dependencies`） | Salesforce 2GP / ServiceNow Store | ✅ 方向一致（缺执行，见 2.5） |
| `allowed_platform_modules` 白名单 | 无直接对应（行业多用命名空间隔离） | ✅ **我们更严格** |
| 停机升级（Phase 1） | 行业普遍接受的起步形态 | ✅ 合理 |
| 卸载默认保留数据 | Microsoft 卸载回退、ServiceNow 删除不可传递 | ✅ 方向一致（行业更偏"保守不删"） |
| 多拓扑分层（Type 1-4） | AWS Bridge 模型（标准层 pooled + 企业层 siloed） | ✅ 思想一致 |
| 停用 `sql_maintenance_scheduler` 等死代码的判断 | — | ✅ 与本次对标无关，但减少了一份"看起来该有其实没跑"的机制 |

---

## 五、差距清单（按优先级）

| # | 差距 | 优先级 | 建议落点 | 成本量级 |
|---|------|-------|---------|---------|
| **G1** | **无 expand-contract 纪律**（直接规划蓝绿） | **P0** | 修正 §6.10 升级策略 + §6.11 工作量 | 规范为主，工具化 1-2 人天 |
| **G2** | **无表名命名空间**（应用间可撞表） | **P0** | §6.2 `app.yaml` 增 `table_prefix` + 构建期校验 + `register_apps` 表名冲突检测 | 2-3 人天 |
| **G3** | **删除语义未定义**（升级删字段可能丢数据） | **P0** | §6.10 增"删除即废弃"规则 | 1 人天（规范）+ 迁移执行器改造 |
| **G4** | **卸载无反向依赖检查** | P1 | `app_installer.uninstall_app` 前置检查 | 0.5 人天 |
| **G5** | **无应用间可见性约束** | P1 | Phase 1 写规范；Phase 2 授权表 | 规范 0.5d / 实现 3-5d |
| **G6** | **安装时不校验依赖版本区间** | P1 | `install_app` 校验 `dependencies` | 1 人天 |
| **G7** | **库命名未预留"租户 × 应用"二维** | P1 | §6.1 目录结构 + `db_path.get_app_db_path` 签名预留 | 0.5 人天 |
| **G8** | **无 per-app 行为版本锁定（apiVersion）** | P2 | `app.yaml` 预留字段 + `installed_apps` 记录；实现放 Phase 2/3 | 预留 0.5d |
| **G9** | **outbox 只能轮询（SQLite 无 CDC 生态）** | P2 | §6.14 明确写出该取舍 + 参数化 | 0.5 人天 |
| **G10** | **无包签名 / vendor 身份** | P3 | 内部平台可后置 | — |

> **P0 三项（G1/G2/G3）合计约 4-6 人天**，且**都是规范 + 校验类改动**，不动架构。建议在 Phase 1 开工前一次性补入方案。

---

## 六、对现有方案的修正建议（具体到章节）

| 章节 | 修正内容 | 对应差距 |
|------|---------|---------|
| §1.3 / §6.1 | 增一句：**应用库服务"可独立部署"，不是"多租户隔离"**；库命名预留 `<tenant>/<app>` 二维 | G7 |
| §6.2 `app.yaml` | 新增 `table_prefix`（默认 = app_id）；新增 `platform.api_version`（预留） | G2、G8 |
| §6.2.1 边界约定 | 补"**应用间默认不可访问**，声明了 `dependencies` 才可访问" | G5 |
| §6.10 升级策略 | **改写**：Phase 1 停机升级 + **应用迁移必须向后兼容两版本（expand-contract 纪律）**；Phase 2 先做 expand-contract 工具化，蓝绿降为"跨引擎/跨大版本"场景；新增"**删除即废弃**"规则 | G1、G3 |
| §6.12 验收清单 | 新增：升级后旧版本代码仍可运行；应用删除字段后数据未丢失；两应用同名表不冲突 | G1、G2、G3 |
| §6.14 事件机制 | 明确"**不做 CDC，投递延迟 = 轮询间隔**"及可调参数 | G9 |
| §6.11 工作量 | 增列 G1~G3（约 4-6 人天）；蓝绿相关工作量重估 | G1 |
| §9 风险 | 新增 R18「平台升级破坏已装应用」（ServiceNow 三大机制对应的缺失）；R19「应用间撞表」 | G2、G3 |
| 附录 A | 增列本文档 | — |

---

## 七、结论

1. **核心方向经行业验证，不需要推翻**：元数据驱动 + 应用包 + outbox 事件 + 多拓扑分层，与头部产品的做法一致；`allowed_platform_modules` 白名单甚至比行业更严格。
2. **两处需要"补课"**：**升级安全**（表名命名空间 / 删除语义 / 行为版本）与**零停机路径**（expand-contract 优先）。这两处都不是架构问题，而是**规范与校验的缺失**——现在补最便宜。
3. **一处需要"说清"**：我们按**应用**切库、行业按**租户**切库。理由充分（服务独立部署），但必须写进方案，并预留"租户 × 应用"的库命名空间，否则未来 SaaS 化会撞上硬约束。

---

## 附录：来源

**数据隔离模型**
- [The building blocks of multi-tenant SaaS architecture for ISVs — AWS](https://aws.amazon.com/isv/resources/building-blocks-of-multi-tenant/)
- [Guidance for Multi-Tenant Architectures on AWS（Silo / Bridge / Pool 三模型）](https://docs.aws.amazon.com/solutions/multi-tenant-architectures-on-aws/)
- [Implementing managed PostgreSQL for multi-tenant SaaS applications on AWS](https://docs.aws.eu/prescriptive-guidance/latest/saas-multitenant-managed-postgresql/saas-multitenant-managed-postgresql.pdf)
- [Multi-Tenant vs Single-Tenant SaaS Architecture: A 2026 Decision Guide](https://www.marsdevs.com/compare/multi-tenant-vs-single-tenant-saas)
- [Multi-Tenant ERP — Architecture and Practical Implications](https://erp-software.org/en/glossary/multi-tenant-erp/)

**Salesforce**
- [Second-Generation Managed Packaging Developer Guide](https://resources.docs.salesforce.com/latest/latest/en-us/sfdc/pdf/pkg2_dev.pdf)
- [Add Components to Managed Packages（namespace prefix）](https://developer.salesforce.com/docs/platform/lwc/guide/use-packaging-add.html)
- [Managed 2GP with Package Migrations Is Now Generally Available（包间依赖、namespace 共享、ancestor 版本）](https://developer.salesforce.com/blogs/2023/05/move-to-managed-2gp-with-package-migrations)
- [SOAP API Developer Guide（API 版本支持策略与行为锁定）](https://resources.docs.salesforce.com/latest/latest/en-us/sfdc/pdf/apex_api.pdf)
- [Summer '26 Release Architect Highlights（v67.0 行为变更与包版本影响）](https://www.salesforce.com/blog/summer-26-release-architect-highlights/)
- [Release Notes for ISVs in Summer '24（API 版本退役）](https://developer.salesforce.com/blogs/2024/06/release-notes-for-isvs-in-summer-24)

**ServiceNow**
- [Tables, Columns, and Relationships Guide（scope 前缀、build 期强制校验）](https://servicenow.github.io/sdk/4.8.1/guides/table-guide)
- [Application Naming Convention（scope 命名规则与 18 字符限制）](https://www.servicenow.com/community/developer-articles/application-naming-convention/ta-p/3551785)
- [Publishing Your App（删除不可随版本传递）](https://www.timothywoodruff.com/pdfs/handbook-exports/publishing-your-servicenow-app.pdf)
- [Request domain separation（域分离模型）](http://raw.githubusercontent.com/ServiceNow/ServiceNowDocs/australia/markdown/platform-security/t_ActivateDomainSeparation.md)
- [Upgrade Plan Overview and FAQ（批量升级已装应用）](https://support.servicenow.com/kb?id=kb_article_view&sysparm_article=KB1271313)
- [Help with System properties（cross-scope access / sys_scope_privilege）](https://www.servicenow.com/community/developer-forum/help-with-system-properties/m-p/3512573)

**Microsoft Power Platform**
- [Solution layers（托管/非托管层叠与合并行为）](https://learn.microsoft.com/en-us/power-apps/maker/data-platform/solution-layers)
- [Solutions overview（solution 依赖跟踪、卸载保护）](https://learn.microsoft.com/fil-ph/training/modules/developer-tools-extend/solution-packager)
- [Create a solution（publisher / prefix）](https://learn.microsoft.com/en-us/power-apps/maker/data-platform/create-solution)

**SAP**
- [Tenant Model on SAP BTP（provider/consumer subaccount、订阅生命周期）](https://architecture.learning.sap.com/docs/ref-arch/a5c409)
- [Multitenant SaaS Application using CAP（租户隔离与逻辑分离）](https://architecture.learning.sap.com/docs/ref-arch/d31bedf420)
- [SAP Document AI（按数据形态分层隔离：HANA tenant / PG schema / 对象存储）](https://architecture.learning.sap.com/docs/ref-arch/LcR6Senh)
- [SAP S/4HANA Cloud 多租户隔离实现（HANA MDC 独立数据库实例）](https://blog.csdn.net/i042416/article/details/153730665)

**Odoo**
- [Odoo Multi-Tenant Architecture（共享库 dbfilter / 独立实例 / 容器三种方案对比）](https://oec.sh/blog/odoo-multi-tenant-architecture)
- [Upgrade a customized database（自定义模块升级与升级脚本）](https://www.odoo.com/documentation/master/developer/howtos/upgrade_custom_db.html)
- [Odoo 升级文档（滚动升级、自定义模块必须先适配目标版本）](https://www.odoo.com/documentation/saas-16.3/es/administration/upgrade.html)

**Transactional Outbox / 幂等消费**
- [Implement the Transactional Outbox pattern — Microsoft Azure Architecture Center](https://learn.microsoft.com/uk-ua/azure/architecture/databases/guide/transactional-out-box-cosmos)
- [Transactional Outbox Pattern（at-least-once、幂等消费、轮询 vs CDC）](https://www.sysdesai.com/learn/data-management-patterns/transactional-outbox)
- [outbox_pattern（outbox 表设计、清理与常见坑）](https://chanjunren.github.io/docs/zettelkasten/backend/databases/fundamentals/outbox_pattern)

**零停机迁移**
- [Database Migration Strategies: Big-Bang, Expand/Contract & Beyond](https://blogs.reliablepenguin.com/2025/11/20/database-migration-strategies-big-bang-expand-contract-beyond)
- [Zero-Downtime Database Migrations: Patterns That Actually Work（expand-contract 三阶段与批量回填）](https://pavanrangani.com/blog/zero-downtime-database-migrations-patterns)
- [Expand-Contract Pattern vs Blue-Green Deployment for PostgreSQL Schema Migrations（两派适用场景对比）](https://mvpfactory.io/blog/expand-contract-pattern-vs-blue-green-deployment-for-postgresql-schema)
- [How to Modernize Legacy Systems Without Downtime](https://snowmanlabs.com/insights/modernize-legacy-systems-without-downtime)

**外部执行与集成契约（§2.10）**
- [Microsoft Learn：Warehouse configuration（Use warehouse management processes）](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/warehouse-configuration)
- [Microsoft Learn：WMS only mode for outbound warehouse processes](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/wms-only-mode-external-erp)
- [Microsoft Learn：Exchange data between WMS and an external ERP（Product master source system）](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/wms-only-mode-exchange-data)
- [Microsoft Learn：Message processor（Queued / Processed / Failed、重排）](https://learn.microsoft.com/en-us/dynamics365/supply-chain/message-processor/message-processor)
- [Oracle Fusion Cloud WMS：Overview of Integration Types（inbound / outbound）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/faips/wm-overview-of-integration-types.html)
- [Oracle WMS Cloud：System Overview（parent/child company、facility）](https://docs.oracle.com/en/cloud/saas/warehouse-management/21c/owmcg/system-overview.html)
- [SAP：Extended Warehouse Management（embedded vs decentralized）](https://www.sap.com/products/scm/extended-warehouse-management.html)
- [Siemens：Design once, deploy anywhere（Opcenter）](https://blogs.sw.siemens.com/opcenter/why-your-mes-mom-is-the-foundation-for-industrial-ai-success/)
- [第三方：SAP CIF / qRFC 在 ERP-EWM 集成中的分工](https://sapinsider.org/developing-an-sap-to-sap-ewm-integration-strategy/)
- [Microsoft Learn：WMS-only 源系统设置（只有 Product master source system）](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/wms-only-mode-setup)
- [Oracle：Item Organizations（Item Master Organization）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faipr/item-organizations.html)
- [Oracle：Synchronizing Inventory Balances（外部 WMS 为 on-hand source of truth）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faips/inv-synchronizing-inventory-balances.html)
- [Oracle：Reconciliation Workbench - Inventory Discrepancies](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmol/inventory-discrepency-in-reconciliation-workbench.html)
- [IBM MDM：逐属性 system of record（粒度参考）](https://www.ibm.com/docs/en/imdm/11.5?topic=mdm-before-you-implement-hybrid)
- [SAP 参考架构：bounded retries + reconcile accepted messages](https://architecture.learning.sap.com/docs/ref-arch/6501d5)
- [SAP Integration Suite：QoS（Best Effort / Exactly Once / EOIO）](https://help.sap.com/docs/integration-suite/sap-integration-suite/quality-of-service-exactly-once-in-order)
- [Enterprise Integration Patterns：store-and-forward](https://www.enterpriseintegrationpatterns.com/patterns/messaging/Introduction.html)
- [Infor CloudSuite WMS：企业级与仓库级 item master](https://docs.infor.com/wms/11.5.x/en-us/sceolh/eqt1612893957074.html)
- [Infor CloudSuite WMS：多设施层级（enterprise / DC / warehouse facility）](https://docs.infor.com/wms/2023.x/en-us/useradminlib/sceintroug/etl1612894191876.html)
- [Infor CloudSuite WMS：系统设置（ERPINTERFACE / GENMESSAGEATEVENT）](https://docs.infor.com/wms/2022.x/en-us/useradminlib_op/sceconfigug/configuration/system_settings_help.html)
- [NetSuite WMS：仓库管理功能启用（账户级）](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_156399385061.html)
- [NetSuite：Location 的 Use Warehouse Management / Use Bins](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_1541433484.html)
- [Blue Yonder：失败消息自动重处理（按 site/vendor 配置）](https://blueyonder.com/release-announcements/december-2024-release/details)
- [MuleSoft：Reconnection Strategy（None / Standard / Forever）](https://docs.mulesoft.com/mule-runtime/4.9/reconnection-strategy-about)
- [MuleSoft：Anypoint MQ 队列（at-least-once、FIFO、DLQ）](https://docs.mulesoft.com/mq/mq-queues)
- [Boomi：Connector 组件（Connection + Operation）](https://help.boomi.com/docs/Atomsphere/Integration/Process%20building/c-atm-Connector_components_55b55bc9-f372-46a3-9832-a3c284d2e6d7)
- [Boomi：Try/Catch（Retry Count / Failure Trigger）](https://help.boomi.com/docs/Atomsphere/Integration/Process%20building/r-atm-Try_Catch_shape_7b3dd8df-426e-4ed7-824a-40cc0b5dc68d)
- [Workday：Integration System 术语定义](https://doc.workday.com/admin-guide/en-us/payroll/glossary/full-glossary-of-terms.html)
- [Salesforce：Upsert 与 External ID（多匹配返回 300）](https://developer.salesforce.com/docs/platform/api-rest/guide/resources-sobject-upsert-patch.html)
- [ServiceNow：Connection / Credential / Alias](https://www.servicenow.com/docs/r/australia/platform-security/connections-and-credentials/credentials-connections-alias.html)

**部署拓扑对象（§2.11）**
- [SAP S/4HANA Cloud 3-system landscape 材料](https://assets.dm.ux.sap.com/bo-sap-innovation-summit-bolivia/pdfs/demopod_saps4hana_sap_summit_bolivia_saps4hanacloud_ste_customer.pdf)
- [Microsoft Learn：Dynamics 365 服务描述（环境与部署层级）](https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/dev-itpro/get-started/service-description)
- [Power Platform：Environments overview](https://learn.microsoft.com/en-us/power-platform/admin/environments-overview)
- [Microsoft Learn：Organizations and organizational hierarchies（legal entity 属业务模型）](https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/fin-ops/organization-administration/organizations-organizational-hierarchies)
- [Oracle：Plan an environment for Fusion Applications](https://docs.oracle.com/en-us/iaas/Content/fusion-applications/plan-environment.htm)
- [Salesforce：Basics（Org）](https://resources.docs.salesforce.com/200/11/en-us/sfdc/pdf/basics.pdf)
- [Salesforce：Scratch Orgs](https://developer.salesforce.com/docs/atlas.en-us.sfdx_dev.meta/sfdx_dev/sfdx_dev_scratch_orgs.htm)
- [Workday：Tenants and Tools](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/workday-tenants-and-tools.html)
- [ServiceNow：Domain Separation](https://www.servicenow.com/docs/r/zurich/platform-security/bp-what-is-domain-separation.html)
- [NetSuite：Account types（Production / Sandbox / Release Preview）](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/subsect_1121105332.html)
- [Kubernetes：Namespaces](https://kubernetes.io/docs/concepts/overview/working-with-objects/namespaces/)
