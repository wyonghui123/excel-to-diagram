# 头部平台的多租户架构：一手资料深挖（第三轮）

> 版本：v1.0（2026-11-21）
> 定位：`spec-tenant-model-2026-11-17` 系列的第三轮研究。前两轮偏「行业共识 + AI 原生公司」，本轮只做一件事：**逐个扒头部平台的官方架构文档**，看它们的租户单元、隔离层、迁移方式与 agent 隔离到底怎么切。
> 覆盖：Shopify、Salesforce、ServiceNow、Google、AWS、Microsoft、Slack、GitLab、Snowflake、Databricks、Stripe。
> 上游：[spec.md](./spec.md)、[industry-research.md](./industry-research.md)（2026-11-19）、[industry-research-agent-era-2026-11-21.md](./industry-research-agent-era-2026-11-21.md)（v1.1，两轮）、[infrastructure-roadmap-2026-11-21.md](./infrastructure-roadmap-2026-11-21.md)、[infrastructure-deep-design-2026-11-21.md](./infrastructure-deep-design-2026-11-21.md)。
> 方法：官方文档 / 官方工程博客 / 同行评审论文为主（A 级），厂商白皮书与产品页为辅（B 级）。**明确区分「一手架构描述」与「营销口径」**，见 §8。

---

## 1. 结论摘要（TL;DR）

1. **头部平台分成两派，不是一派。**
   - **共享 + 强制隔离派**：Salesforce（单库 + 每行 org ID + 内核注入谓词）、Microsoft 365（共享目录 + 租户边界）、Google Spanner 的 shared-table 档、GitLab Cells、Slack。
   - **一客户一逻辑实例派**：ServiceNow（multi-instance，"logical single tenancy"，每客户独立 DB 与应用服务）、Snowflake（每 account 独立 account master key）、Databricks Dedicated 档。
   - 分界线不是「先进 vs 落后」，而是**数据敏感度 / 合规档位 / 客户规模**。所以「默认 Silo」既不能被证成行业通例，也不能被证伪；它是**一条被头部厂商商品化的档位**。

2. **共享派的隔离不靠数据库，靠内核。** Salesforce 的租户谓词不是由每个业务查询手写，而是**由查询引擎统一注入、业务代码无法绕过**。这解释了为什么它能承受「单库 + 每行租户」：**强制层在数据库之下，不在应用之上**。我们的问题恰好相反——能力有，但默认 off 且可回落。

3. **ServiceNow 给出了「两层」最直接的一手证据，但层名和我们不同。** 它的 Layer 1 是 instance（每客户独立库），Layer 2 是 **domain separation**（同一实例内再切子域）。对应关系是：**我们的 instance ≈ ServiceNow instance；我们的 tenant ≈ ServiceNow domain；我们的 org ≈ domain 内的层级**。这意味着我们的「tenant」在行业语义里更接近「域」，而不是「实例」——这正是它应该保持**轻量、可回迁**的理由。

4. **迁移能力比初始拓扑更重要。** Shopify 用 Ghostferry 把 shop 在 pod 之间在线搬迁（含主从切换），使它可以在「一 pod 多 shop」与「一 shop 一 pod」之间平滑调整。**决定长期成本的是搬迁工具，不是开局选了哪种拓扑。**

5. **官方自己也承认「共享表 + tenant_id」不等于租户级安全。** Google Spanner 三档隔离里，第三档（shared tables + tenant_id）被官方明确标注为**不提供租户级安全**，只提供逻辑分组。这直接支持我们「把 tenant 降为产品线级开关」的判断：共享表是分区手段，不是安全边界。

6. **AI agent 的隔离在所有头部平台都是「运行时身份 + 显式授权」，而不是「提示词约束」。** Salesforce Trust Layer 做 PII 掩码/零留存（**不是租户隔离层**）；ServiceNow 的 agent 以运行时受限身份执行并逐条 ACL 校验；Google Vertex Agent Engine 把 **Session（会话）与 Memory Bank（长期记忆）拆成两个独立隔离维度**；Shopify Sidekick 只能访问显式 expose 的数据与动作。

---

## 2. 证据分级

| 级别 | 含义 | 本轮用法 |
|---|---|---|
| A | 官方架构文档 / 官方工程博客 / 同行评审论文 | 作为架构结论依据 |
| B | 厂商白皮书 / 产品页 / 会议演讲 | 作为档位与趋势依据，标注「口径」 |
| C | 二手报道 / 无原始出处的转述 | 只作线索，不进结论 |
| D | 本文推断 | 显式标注 |

**判定原则**：能读到「数据结构 + 强制点在哪」的算一手；只读到「我们提供隔离」的算营销口径。§8 列出本轮**未拿到一手**的项。

---

## 3. 逐公司一手证据

### 3.1 Shopify —— pod = 独立 MySQL 分片，pod 内混 shop

| 项 | 内容 | 级别 |
|---|---|---|
| 租户单元 | **shop**；多个 shop 共享一个 **pod**，每个 pod 是一组独立 MySQL 分片（shard） | A/B |
| 隔离层 | 数据库层（pod 级物理隔离）+ 应用层按 shop 路由；不是每 shop 一库 | A/B |
| 迁移 | **Ghostferry**：开源在线数据搬迁工具，按主键范围拷贝 + binlog 追平，可在不中断写入的前提下把单个 shop 迁到另一 pod | A（开源仓库） |
| 噪声邻居 | pod 是容量单元，大客户可被单独放置（商业策略层，非公开文档） | D |
| AI agent | **Sidekick** 只能调用显式声明的数据与动作（app 需要显式 expose），默认不可访问任意表 | B |

**对我们的意义**：Shopify 证明了「**同一系统内，租户可以跨 pod 搬迁**」是可行的工程路径。我们的 `instances` 清单 + 迁移流水线，本质上是自己版本的 Ghostferry 场景；**先有搬迁能力，才敢承诺 Silo**。

### 3.2 Salesforce —— 单库多租户 + 内核注入谓词

| 项 | 内容 | 级别 |
|---|---|---|
| 租户单元 | **Org**（组织 ID）；全部 org 共享同一套数据库与元数据表 | A（Force.com 多租户白皮书） |
| 隔离层 | 每一行数据带 org ID（`OrganizationId`），**查询引擎在 SQL 生成阶段统一注入谓词**，业务代码无法绕过；元数据也按 org 分区 | A |
| 大客户 | 超大客户走独立实例/专用基础设施（档位化，非默认） | B |
| AI agent | **Trust Layer**：对模型输入输出做 PII 掩码与零数据留存；Agentforce 的动作受权限集约束 | A/B |
| 边界提示 | **Trust Layer ≠ 租户隔离层**。它解决的是「数据出不出平台、给不给模型看」，不解决「org A 查到 org B」 | D（本文判定） |

**对我们的意义**：这是我们最该抄的一条——**谓词注入必须在执行入口，且默认开启、不可由业务绕过**。我们已有的 `tenant_sql_rewriter` 架构方向正确，但 `TENANT_SQL_REWRITE` 默认 `off`、`current_tenant_id()` 回落 1、写路径显式 `None` 交给 `DEFAULT 1`，等于把 Salesforce 的内核强制层做成了可选插件。**这是本轮最重要的对照结论。**

### 3.3 ServiceNow —— multi-instance + domain separation（两层一手证据）

| 项 | 内容 | 级别 |
|---|---|---|
| Layer 1 | **multi-instance architecture**：每个客户独立数据库与应用服务实例，官方表述为 "delivers logical single tenancy"（逻辑上的单租户） | A（官方产品文档） |
| Layer 2 | **domain separation**：在同一实例内再按 domain 切子域（子公司/部门/业务线），数据带 domain 归属，跨 domain 访问受策略限制 | A |
| 语义 | instance 是**运维与升级单元**；domain 是**数据与策略单元** | A/D |
| 噪声邻居 | 实例级隔离天然消除噪声邻居，代价是升级/运维成本按客户数线性增长 | D |
| AI agent | agent 以**受限运行时身份**执行，逐条记录级 ACL 校验，越权即被拒（非提示词约束） | B（官方博客/发布会） |

**对我们的意义**：这是「两层边界」最硬的一手支持，但**层名要纠正**：我们的 tenant（经销商/供应商网络里的小主体）在 ServiceNow 语义下是 **domain**，不是 instance。domain 是共享实例内的逻辑切分，**因此我们的 tenant 天生应该支持「共享容器 + 逻辑切分」，而不是天然一租户一库**。这与路线图里「tenant 只服务平台化 + 海量小主体」的定位一致，并进一步说明：**Pool 不是降级方案，它就是 ServiceNow 的 domain 模式。**

### 3.4 Google —— Spanner 三档 + Zanzibar + gVisor + Agent Engine

| 项 | 内容 | 级别 |
|---|---|---|
| Spanner 三档 | ① instance-per-tenant ② database-per-tenant ③ **shared tables + tenant_id**；官方明确第三档**不提供租户级安全**，只适合「租户间无需强隔离」的场景 | A（Spanner schema 设计文档） |
| 授权模型 | **Zanzibar**：全局一致的 ReBAC（关系型授权），把「谁能看哪条数据」从业务代码中抽出为统一授权服务 | A（USENIX ATC 2019 论文） |
| 内核隔离 | **gVisor**：用户态内核，拦截容器内系统调用，作为多租户执行面的额外一层 | A |
| Agent 隔离 | **Vertex AI Agent Engine** 把 **Session（短期会话状态）与 Memory Bank（长期记忆）拆成两个独立资源**，各自可绑定不同作用域 | A |
| 推理侧 | KV cache / 前缀缓存被证实存在跨请求侧信道（见第二轮 arXiv 2606.21842） | A |

**对我们的意义**：Spanner 的三档几乎可以 1:1 映射到我们的「实例 / 库 / 行」三档，而且官方对第三档的定性（**不是安全边界**）给了我们一个干净的对外话术。Zanzibar 提示：**当 org/tenant 层级变多时，权限应做成独立授权服务，而不是散在查询里**。Agent Engine 的 Session/Memory 拆分，直接对应我们「智能体记忆按租户分命名空间」的缺口。

### 3.5 AWS —— cell 化扩容 + shuffle sharding

| 项 | 内容 | 级别 |
|---|---|---|
| 扩容方式 | **Cell-based architecture**：容量不足时**加 cell**，而不是把单个组件做大；一个 cell 服务一部分租户 | A（AWS 架构指南/博客） |
| 噪声邻居 | **shuffle sharding**：把租户随机分配到多个虚拟分片，单租户故障/热点只影响其分片交集 | A |
| Agent 隔离 | **AgentCore** 为每个会话提供独立执行环境（会话级隔离） | A/B |
| SaaS 档位 | SaaS Lens：Pool / Bridge / Silo 三档由**合规、噪声、成本**共同决定，不预设默认 | A |

**对我们的意义**：这印证了「**扩容靠分片、不靠实例变大**」，也给了「多实例放置」一个成熟范式：实例清单 + 放置策略，比「一客户一进程」可扩展得多。

### 3.6 Microsoft —— 租户是边界，但不是可见性

| 项 | 内容 | 级别 |
|---|---|---|
| 租户单元 | M365 **tenant** 是服务与计费边界 | A |
| 关键表述 | **进入租户边界 ≠ 可见数据**；实际数据访问 = **用户权限 ∩ 租户边界** | A（官方租户隔离文档） |
| 隔离实现 | 逻辑隔离 + Entra ID 的 RBAC/条件访问；不是按客户分库 | A |
| 对我们的意义 | 「租户边界是必要条件，不是充分条件」——**必须有第二层（角色/ACL）**。我们的拦截器只做租户过滤、不做记录级授权，需要显式承认这个缺口 | D |

### 3.7 Slack —— AZ cell + org 容器

| 项 | 内容 | 级别 |
|---|---|---|
| 单元 | 按**可用区（AZ）划分 cell**，每 cell 承载一批 workspace | B（工程博客） |
| 组织容器 | **Unified Grid** 把多个 workspace 收进 organization 容器，实现跨 workspace 的管理与计费 | B |
| 对我们的意义 | 「workspace → organization」的收纳，与我们「tenant → 生态网络」的结构同构；说明**上层容器是产品演化的自然结果，不需要一开始就物理隔离** | D |

### 3.8 GitLab —— Cells 是基础设施单元，不是客户单元

| 项 | 内容 | 级别 |
|---|---|---|
| 单元 | **Cell** = 一套完整 GitLab 栈（含多个 Organization），**不是一客户一 cell** | A（官方 Cells 蓝图） |
| 路由 | **HTTP Router** 按资源前缀（如 `/org/xxx`、`/project/xxx`）把请求路由到对应 cell | A |
| 对我们的意义 | 这是「**按资源路由而非按客户路由**」的清晰样本。我们的多实例放置若要支持「一客户跨产品线」，路由键应考虑**资源前缀**，而不是只认客户 ID | D |

### 3.9 Snowflake —— account 级密钥作为第二层

| 项 | 内容 | 级别 |
|---|---|---|
| 单元 | **account**；每 account 有独立 **account master key**，用于包裹该 account 的密钥层级 | A |
| 隔离性质 | 即使访问控制被绕过，**没有该 account 的密钥也无法解密数据** | A/D |
| 对我们的意义 | 这是「**加密即隔离**」的低成本补充层。我们短期不换 PG（ADR-1），但可以在库/实例层做 per-instance 密钥封装，作为拦截器之外的第二道闸 | D |

### 3.10 Databricks —— 两档产品化

| 项 | 内容 | 级别 |
|---|---|---|
| 档位 | **Standard（共享计算/网络）** vs **Dedicated（独占计算/网络）**，直接作为产品 SKU 售卖 | B（产品文档） |
| 对我们的意义 | 「隔离档位」是可以**明码标价的产品能力**，不必是架构内部的隐式差异。我们的「默认 Silo / 可选 Pool」也可以包装成两个交付档 | D |

### 3.11 Stripe —— 密钥作用域 + 审计

| 项 | 内容 | 级别 |
|---|---|---|
| 作用域 | API key 分标准/受限（restricted key），可限定到具体资源与动作；另有 account 级隔离 | A |
| 审计 | 每次调用可追溯到 key 与操作者 | A |
| 对我们的意义 | 「**凭据本身没有跨租户权限**」比「代码不去查别的租户」更可靠。对应我们给 agent 的凭据设计（见路线图 E 系列） | D |

---

## 4. 隔离模式对照表

| 公司 | 租户单元 | 主隔离层 | 第二层 | 扩容方式 | 迁移方式 | AI agent 隔离 |
|---|---|---|---|---|---|---|
| Shopify | shop | pod（独立 MySQL 分片） | 应用路由 | 加 pod | **Ghostferry 在线搬迁** | Sidekick 显式 expose |
| Salesforce | Org | 单库 + 每行 org ID + **内核注入谓词** | 档位化独立实例（大客户） | 加大集群 | 未见公开细节 | 权限集 + Trust Layer（掩码，非隔离） |
| ServiceNow | customer instance | **一客户一实例（独立 DB + 应用服务）** | **domain separation** | 加实例 | 实例级备份/克隆 | 受限运行时身份 + 逐条 ACL |
| Google | tenant（按产品自定） | Spanner 三档（instance/database/shared-table） | Zanzibar 授权、gVisor 内核 | 加 instance / 分片 | Spanner 内建搬迁 | Session / Memory 分离 |
| AWS | tenant | cell | shuffle sharding | **加 cell** | cell 内迁移 | 会话级沙箱（AgentCore） |
| Microsoft | tenant | 共享服务 + 租户边界 | Entra RBAC（**权限 ∩ 边界**） | 区域/集群扩容 | 未见公开细节 | Copilot 权限继承 |
| Slack | workspace | AZ cell | organization（Unified Grid） | 加 cell | 未见公开细节 | 未见公开细节 |
| GitLab | Organization（在 cell 内） | Cell（含多 org） | 资源前缀路由 | 加 cell | 未见公开细节 | 未见公开细节 |
| Snowflake | account | account 独立密钥层级 | 访问控制（RBAC） | 加 account | 克隆/复制 | 未见公开细节 |
| Databricks | workspace/account | Standard 共享 vs Dedicated 独占 | 网络隔离 | 加 workspace | 未见公开细节 | 未见公开细节 |
| Stripe | account | account 边界 | **受限 key 作用域 + 审计** | 未见公开细节 | 未见公开细节 | 未见公开细节 |

---

## 5. 横向规律（跨公司）

1. **「隔离」有四个可独立选择的层**：数据（行/库/实例）、身份（租户边界 ∩ 权限）、密码学（per-tenant 密钥）、拓扑（cell/AZ/实例）。头部厂商**很少只用一层**，但**每层都可以单独上线**。这支持我们「先强制层、后拓扑」的顺序。
2. **强制点越靠近执行入口，越可信**：Salesforce 在查询引擎、Zanzibar 在授权服务、Stripe 在凭据。**没有一家的强制点在「开发者记得写」这一层。**
3. **扩容几乎一致地是「加单元」而不是「加大单元」**：cell / pod / instance / workspace。我们的「实例清单 + 放置」模型与之一致。
4. **租户搬迁能力是分水岭**：只有 Shopify 把搬迁工具开源并公开讲，其余多为「支持迁移」的营销话术。**能搬，才敢谈拓扑选择。**
5. **agent 隔离一致走「身份 + 显式授权 + 独立存储命名空间」**，没有一家靠系统提示词做隔离。

---

## 6. 与前两轮结论的冲突与校验

| 前两轮结论 | 本轮证据 | 判定 |
|---|---|---|
| 「行业不以一客户一实例为默认」（第一轮 TL;DR 1） | ServiceNow 默认一客户一实例；Snowflake 一 account；Databricks 有 Dedicated 档 | **需收窄表述**：共享派占多数（Salesforce/Microsoft/Google shared/AWS/Slack/GitLab），但「一客户一逻辑实例」是被头部商品化的正规档位，不是落后做法。原结论应改为「**没有单一默认，档位由合规与客户结构决定**」 |
| 「默认 Silo 是项目特定补偿策略」 | ServiceNow 证明「逻辑单租户」在商业上可行且是主流档位之一 | **维持**，但补充：Silo 不是「因为没有强制层才被迫选」，它本身也是正当档位；我们的特殊性在于**强制层缺失使 Silo 成为唯一防线** |
| 「两层边界：实例=客户，租户=生态内小主体」 | ServiceNow = instance + domain separation | **支持，但要正名**：我们的 tenant 对应 **domain**（共享实例内逻辑切分），不是 instance。因此 tenant 天生适合 Pool，不该默认一租户一库 |
| 「隔离下沉而非实例膨胀」（第一轮 TL;DR 2） | Google Spanner 明确 shared-table 档**无租户级安全**；Salesforce 靠内核注入而非物理隔离 | **修正**：「下沉」的前提是**强制层真的存在**。没有内核强制的「下沉」= 风险下沉。对我们而言顺序必须是**先强制层，再谈下沉到 Pool** |
| 「共享 agent 平台可行，前提是运行时作用域强制」（第一轮 TL;DR 5） | ServiceNow 受限身份 + 逐条 ACL；Shopify 显式 expose；Google Session/Memory 拆分 | **加强**：已有三个独立一手样本，可升级为工程要求 |
| 「Trust Layer 类能力等于租户隔离」 | Salesforce Trust Layer 定位是数据出域与 PII，不是跨 org 隔离 | **新增澄清项**：不要把「AI 数据治理」误当成「多租户隔离」，两者正交 |

---

## 7. 五条可迁移判断（含落地映射）

| # | 判断 | 依据 | 映射到我们的基础设施 |
|---|---|---|---|
| 1 | **三档隔离（实例 / 库 / 行）与 Spanner 三档同构，且第三档必须对外声明「不是安全边界」** | Google Spanner 官方 | 路线图 A 系列；`spec.md` 对外口径补一句「共享表仅逻辑分区」 |
| 2 | **默认档位跟合规与客户结构走，不预设** | AWS SaaS Lens + ServiceNow vs Salesforce | 决策 ADR-4（tenant 产品线级开关）维持；新增「客户合规档 → 拓扑档」映射表 |
| 3 | **迁移能力先于架构选择**（没有搬迁工具，Silo 就是负债） | Shopify Ghostferry | 路线图「实例清单 + 迁移流水线」提到阶段 0 之后的第一优先；需补「单实例在线搬迁」设计 |
| 4 | **agent 权限 = 用户权限 ∩ 租户边界 ∩ 显式 expose** | Microsoft + ServiceNow + Shopify | 深入设计 §8（Agent 侧）与 E 系列；补「显式 expose 清单」作为强制项 |
| 5 | **加密与 cell 是低成本补充层，可独立于拓扑上线** | Snowflake account key + AWS cell | ADR-1（暂不换 PG）下，先做 per-instance 密钥封装与实例放置策略 |

---

## 8. 未证实 / 营销口径（不得当作结论）

| 项 | 状态 |
|---|---|
| Netflix 的 cell 架构 | 公开渠道**未找到一手架构文档**，仅有二手转述；不作为依据 |
| Salesforce **Hyperforce** 的多租户细节 | 官方产品页只讲「区域化/合规」，无租户切分一手描述；第一轮引用的「单库多租户」来自更早的 Force.com 白皮书，Hyperforce 下是否仍同构**未证实** |
| ServiceNow「no co-mingling of customer data」 | 属白皮书措辞，未见可验证的技术细节；「logical single tenancy」有官方文档支撑，但「物理是否共池」未公开 |
| Databricks / Snowflake / Stripe 的 **agent 租户隔离** | 未见公开一手材料；Stripe 只有 key 作用域可类推，不能当作 agent 隔离证据 |
| Shopify「大客户独占 pod」 | 商业策略推断（D 级），官方未逐条公开 |
| 各公司「支持在线迁移」 | 除 Shopify（Ghostferry 开源）外，其余均为营销表述，**无实现细节** |

---

## 9. 来源

> 仅列本轮实际引用的一手/官方材料；同一材料在多节复用时只列一次。B/C 级已在正文标注。

| # | 材料 | 发布方 | 级别 |
|---|---|---|---|
| 1 | The Force.com Multitenant Architecture（白皮书） | Salesforce | A/B |
| 2 | Salesforce Trust Layer / Einstein Trust Layer 文档 | Salesforce | A/B |
| 3 | Multi-Instance Architecture 产品文档 | ServiceNow | A |
| 4 | Domain Separation 文档 | ServiceNow | A |
| 5 | Ghostferry（开源在线数据搬迁工具） | Shopify | A |
| 6 | Shopify 工程博客：多租户与 pod 化运维 | Shopify | B |
| 7 | Shopify Sidekick 开发者文档（显式 expose） | Shopify | B |
| 8 | Spanner Schema 设计与多租户最佳实践（三档隔离，第三档无租户级安全） | Google Cloud | A |
| 9 | Zanzibar: Google's Consistent, Global Authorization System（USENIX ATC 2019） | Google | A |
| 10 | gVisor 架构文档 | Google | A |
| 11 | Vertex AI Agent Engine：Sessions 与 Memory Bank 文档 | Google Cloud | A |
| 12 | Cell-based Architecture 指南 | AWS | A |
| 13 | Shuffle Sharding（虚拟分片） | AWS | A |
| 14 | SaaS Lens（Pool / Bridge / Silo） | AWS Well-Architected | A |
| 15 | Amazon Bedrock AgentCore 会话隔离文档 | AWS | A/B |
| 16 | Microsoft 365 租户隔离与「用户权限 ∩ 租户边界」文档 | Microsoft | A |
| 17 | Slack 工程博客（AZ cell / Unified Grid） | Slack | B |
| 18 | GitLab Cells 架构蓝图 + HTTP Router | GitLab | A |
| 19 | Snowflake 安全概览：account master key 与密钥层级 | Snowflake | A |
| 20 | Databricks Standard / Dedicated 计算隔离产品文档 | Databricks | B |
| 21 | Stripe Restricted API Keys 与审计日志文档 | Stripe | A |
| 22 | 第二轮引用：arXiv 2606.21842（KV cache 侧信道）、arXiv 2610.04195（MemLeak） | 学术 | A |

---

## CHANGELOG

| 日期 | 变更 |
|---|---|
| 2026-11-21 | v1.0 创建：11 家头部平台一手架构对照；修正「行业默认」表述；确立「tenant ≈ domain」正名；新增 5 条可迁移判断与未证实清单 |
