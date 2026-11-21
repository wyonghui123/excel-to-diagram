# 智能体时代的多租户架构：行业深度研究（2026-11）

> 版本：v1.1（2026-11-21）
> 定位：对 `spec-tenant-model-2026-11-17` 系列的补充研究。前提变化为「AI 智能体成为主要开发与运维执行者」，用于校验我们此前形成的两条结论：
> ① 默认按客户 Silo，Pool 只在平台化场景启用；
> ② 两层边界（实例=客户，租户=生态内小主体，组织=租户内部门）。
> 上游：[spec.md](./spec.md)（租户模型主结论）、[industry-research.md](./industry-research.md)（2026-11-19 智能体视角的三档模型）、[spec-low-invasiveness.md](./spec-low-invasiveness.md)（低侵入方案）。
> 方法：公开资料网络调研（官方文档为主，厂商研究/学术/媒体为辅），证据分级见 §2。
> 补充：v1.1 追加第二轮调研（§5.1）——前沿论文与 AI 原生（agent-first）公司，回应「第一轮证据偏向传统上市公司」的问题。
> 第三轮（头部平台一手架构：Shopify/Salesforce/ServiceNow/Google/AWS/Microsoft 等）见 [industry-research-platform-giants-2026-11-21.md](./industry-research-platform-giants-2026-11-21.md)，该文修正了本文 TL;DR 第 1 条的表述范围，并给出「tenant ≈ ServiceNow domain」的正名。

---

## 1. 结论摘要（TL;DR）

1. **行业并不以「一客户一实例」为默认。** AWS SaaS Lens、Azure 多租户指南、Salesforce 等主流实践仍是「共享平台 + 强制隔离」，Silo 用于合规、噪声邻居、超大客户等特定诉求。我们此前把「默认 Silo」表述为普遍结论，**需要修正为项目特定策略**。
2. **智能体时代的趋势不是「实例膨胀」，而是「隔离下沉」**：数据库行级安全、策略即代码（Cedar/OPA）、会话级沙箱、工具通道默认只读。AI 原生公司的切法更彻底：**控制面共享、执行面一会话一沙箱、数据面按租户硬分区**。
3. **但「智能体放大边界失效的爆炸半径」被多方证据支持**：AI 辅助交付速度与架构级缺陷同增，人工评审已不是可靠的最后闸门。因此**机器强制**成为必需项。
4. **对本项目的修正结论**：在「手写 SQL + SQLite + 租户强制层尚未建成」的现实下，客户边界默认 Silo 是**补偿性控制**（用物理边界替代尚不存在的强制层），不是行业终态；应设定回迁 Pool 的退出条件。tenant 仍应降为**产品线级开关**，只服务「平台化 + 海量小主体 + 高标准化」形态。
5. **新增维度（此前讨论遗漏）**：智能体自身的隔离也要设计——工具权限按租户收敛、记忆/上下文按租户分命名空间、迁移与部署通道默认 plan-only。共享 agent 平台在生产可行，但前提是运行时作用域被强制校验。
6. **第二轮（AI 原生公司）的关键反证**：Lovable CVE-2025-48757 中，AI 生成的应用系统性漏配 Supabase RLS，约 170 个项目可被匿名读取全表（CVSS 9.3）。这说明「Pool + RLS」在 AI 生成代码下**默认失效**，安全必须由平台强制默认（Supabase 事后用 Event Trigger 强制建表即开 RLS）。同时，未见任何 AI 原生公司声明「按客户 Silo 为默认」；dedicated / single-tenant 是**企业档溢价能力**（Devin、Neon、Glean、Retool）。

---

## 2. 证据分级

| 级别 | 含义 | 使用方式 |
|---|---|---|
| A | 官方文档 / 标准 / 同行评审论文 | 作为架构结论的主要依据 |
| B | 厂商工程博客 / 厂商研究报告 | 作为趋势与案例依据，注意利益相关 |
| C | 二手媒体 / 单一当事人叙述 / 未独立复核 | 只作佐证，不作结论基础 |
| D | 本文推断 | 明确标注，不冒充证据 |

---

## 3. 智能体作为开发主体

| 证据 | 级别 | 核心结论 | 对我们的意义 |
|---|---|---|---|
| Veracode《Spring 2026 GenAI 代码安全》 | B | 两代模型后安全率仍约 55%，45% 任务引入 OWASP 类缺陷，而语法正确率 95%+ | 代码「能跑」与「边界正确」是两件事，agent 不会自带租户谓词意识 |
| Apiiro（Fortune 50 数据） | B | AI 辅助团队交付快约 4 倍、安全问题约 10 倍，缺陷从语法级转向架构级 | 跨租户边界正属架构级缺陷，提效收益要按隔离缺陷单独计价 |
| DORA 2025《Balancing AI tensions》 | A/B | 90% 开发者用 AI，信任度低；吞吐上升同时交付不稳定性上升 | 「人工看 diff」不再是可靠闸门，门禁必须前移为可执行策略 |
| CockroachDB 多租户 agent 安全博客 | B | 边界失效会进入 agent 推理链并被跨工具执行；列举 Agentforce ForcedLeak、ServiceNow 低权 agent 外泄、Salesloft/Drift 影响 700+ 组织 | Pool 形态下 RLS 是底线要求；也说明「共享 agent」需要作用域强制 |
| — | C | 公开渠道**未找到**「agent 生成代码漏写 tenant 谓词导致跨租户泄漏」的独立复盘 | 我们的 P0 属于此类，但行业尚无公开同类案例，不能宣称「已被行业验证」 |

**推断（D）**：在缺少强制层时，agent 的产出量会把「漏一个谓词」的概率从偶发变成常态；这与我们 T7 审计中「静态扫描 427 处、收口后仍有扫不到的 f-string/动态表名」的观察一致。

---

## 4. 智能体作为运维主体

| 证据 | 级别 | 核心结论 | 对我们的意义 |
|---|---|---|---|
| AWS Kiro 13 小时中断（2025-12，媒体报道） | C | agent 对资源「删除并重建」，数秒删除、13 小时恢复；官方定性为权限配置与用户错误 | 防误连不能靠 agent 自觉，要靠凭据本身没有跨环境/删库权限 |
| Azure Deployment Stacks deny settings | A | denyDelete / denyWriteAndDelete 可锁定整栈资源，但**只管控制面，不管数据面** | 锁得住实例不被误删，锁不住库内全表 UPDATE；数据面仍需迁移策略 |
| Atlas 破坏性变更策略 | A | destructive 分析器默认开启，plan 阶段拦截 DROP；`for_each` 可将同一迁移展开到 N 个库 | 「单制品 + 实例清单 + 全量迁移」已商品化，不需要自研编排器 |
| Terraform MCP server | A | 默认只读，需显式开启才允许 apply；另有 auto_approve、is_destroy 开关 | 给 agent 的 IaC 通道默认 plan-only，apply 走审批——可直接照搬的范式 |
| Azure 多租户部署 stamps / bin packing | A | 按容量把若干租户打包进一个 stamp，接近上限再开新 stamp | 业界的「扩容」是 cell 化，不是一客户一实例；印证 Silo 非默认 |

**结论**：智能体运维的核心风险是「误连 + 误删 + 全表写」，对应的成熟手段是**权限收敛 + 默认 plan-only + 破坏性变更拦截**，三者都与拓扑无关，可先于拓扑落地。

---

## 5. Pool / Bridge / Silo 的 2026 演进

| 证据 | 级别 | 核心结论 |
|---|---|---|
| AWS SaaS Lens「Targeted isolation」 | A | silo / pool / bridge **按微服务分别选择**；bridge 是现实而非折中；隔离级别由数据监管属性与规模决定 |
| Salesforce BYOP 多租户 agent 平台（7K+ 会话） | B | 共享平台，tenant + session id 编入存储键，每次读写校验边界，平台开销约 5ms/请求，100+ 工程师自助发布 |
| Azure stamps / bin packing | A | 共享部署单元 + 容量打包，是主流扩容路径 |
| Forrester（TalosCon 2026） | B | 「主权」是架构属性，受监管企业偏好私有部署，支撑特定客户走 Silo |

**与我们结论冲突的部分（必须记录）**：

- 「默认一客户一实例」**不是**行业共识，且未找到「外层按客户 Silo、内层按产品线 Pool」的公开案例；公开案例多为反向两层：**共享控制面 + 按租户隔离数据与执行**。
- 因此第 1 节把「默认 Silo」定性为**项目特定补偿策略**；若未来宣称「行业最佳实践」，属于过度外推。

### 5.1 第二轮：前沿论文与 AI 原生公司（2026-11-21 补充）

> 说明：第一轮证据以传统上市公司为主，本节补充学术论文与 agent-first 公司，用于检验「隔离单元」是否被重新定义。

| 证据 | 级别 | 核心结论 | 对我们的意义 |
|---|---|---|---|
| MemLeak（arXiv 2610.04195） | A（预印本） | 共享向量库 + metadata 软归属时，同团队检索偶然泄漏 70–100%，对抗构造记忆 top-k 命中 90–100% | 记忆必须按租户**硬分区**，tenant_id 过滤不够 |
| RAG 非前缀 KV cache 侧信道（arXiv 2606.21842） | A（预印本） | agent 可探测他人缓存块；防御是把缓存绑定到租户加密命名空间 | 租户边界要覆盖推理基础设施，不止数据库 |
| XOXO 跨源上下文投毒（arXiv 2503.14281） | A（预印本） | 11 个模型、5 类任务平均 75.72% 攻击成功率，编码助手会采纳恶意上下文 | agent 读入的仓库/网页是不可信输入，需来源隔离 |
| AI 生成代码大规模实证（arXiv 2510.26103） | A（预印本） | 7,703 个标注 AI 生成文件中 CodeQL 检出 4,241 个问题；**未按「缺租户谓词」分类** | 只能作间接证据，不能替代我们自己的门禁 |
| OWASP LLM08:2025（向量与嵌入弱点） | A | 跨租户向量检索、嵌入反转、投毒被列为独立风险；LLM06 要求显式禁止跨租户访问 | 向量层已被视为租户边界本身 |
| Lovable CVE-2025-48757 | B（安全厂商博客） | AI 生成应用普遍缺 Supabase RLS，公开 anon key 可直读全表；约 170 个项目受影响，CVSS 9.3 | **「agent 漏租户过滤」的首个规模化实证**，与我们的 P0 同构 |
| Supabase 2025 安全复盘 | A（厂商） | 整改为建表默认开 RLS，并用 Postgres Event Trigger 强制迁移建表开启 | 平台默认 + 数据库触发器，比文档提醒有效 |
| Cursor Cloud Agent 安全 | A（文档） | 每 agent 独立 Firecracker microVM，非共享进程沙箱；与生产不同 AWS 账户 | 隔离单元是 **agent VM**，不是 tenant |
| Devin 企业部署 | A（文档） | 标准版每 session 一个隔离容器；企业版单租户 VPC + PrivateLink | 「一租户一部署」是**付费档能力**，Silo 有真实需求 |
| Replit 安全架构 | A（文档） | 原文「microVM 是隔离边界，容器不是」；每项目独立环境，开发/生产库分离 | 以项目为隔离单元，靠平台自动化而非人工 |
| E2B / OpenAI Sandbox Agents | A（文档） | 每 session 一个硬件隔离 microVM；企业可 BYOC 把数据面放进自有云账户；控制面（循环/审批/追踪）与执行面分离 | **共享控制面 + 物理隔离数据面**是最可落地的折中 |
| Sierra / Temporal 多租户 | A（文档） | Sierra 每客户独立 workspace、知识库不跨公司共享；Temporal 明示三档：共享 Namespace+按租户 Task Queue / 按域分 Namespace / 一租户一 Namespace | 编排层已把「隔离档位」产品化，可直接映射实例/租户两层 |
| Neon 多租户 | B | HIPAA 场景一客户一 project；同时提供 RLS + JWT tenant_id 方案 | 同一厂商按合规等级给两种形态，正是两层模式的现实版 |

**本节对结论的影响**：

1. **隔离单元被重新定义**：第一轮说「隔离下沉到数据库/会话」；AI 原生公司更彻底——**执行面一会话一沙箱，数据面一租户一命名空间**。这与我们的两层边界不冲突，但补上了「agent 运行环境」这一层。
2. **「Pool + RLS 照做即可」被部分推翻**：Lovable CVE 证明 AI 生成的 RLS 默认不可靠，主流做法是**平台强制默认 + 生成器护栏**（Supabase 用 Event Trigger 兜底），而不是写进文档要求开发者记得。
3. **Silo 未被淘汰，但定位更清楚**：没有 AI 原生公司把 Silo 当默认；dedicated / single-tenant 是**企业档溢价**（Devin、Glean、Neon、Retool）。这正好对应我们「客户边界默认 Silo 是补偿性控制，企业/合规诉求是终态 Silo」的划分。
4. **未找到「按客户 Silo 为默认」的 AI 原生公司公开表述**——这条反向证据必须保留，避免我们把项目策略包装成行业趋势。

---

## 6. 智能体自身的隔离（此前讨论遗漏）

| 证据 | 级别 | 核心结论 | 对我们的意义 |
|---|---|---|---|
| AWS AgentCore Runtime | A | 每个 session 独立 microVM（Firecracker），CPU/内存/文件系统隔离，结束即销毁 | agent 执行环境隔离已商品化；数据面隔离仍要自己做 |
| MemLeak（arXiv，共享向量库多租户记忆） | A | 仅靠余弦相似度即可召回他人记忆，无需攻击 | 记忆/上下文必须按租户分命名空间，不能只靠检索阈值 |
| AWS Agentic AI Lens AGENTSEC02-BP01 | A | Cedar 在网关对每次工具调用默认拒绝，条件可引用 JWT 的 tenant 标识；先 LOG_ONLY 再 enforce；写操作强制 HITL | 「策略即代码 + 默认拒绝 + 先观测后强制」的官方参考实现 |
| Thoughtworks Technology Radar | B | 沙箱应成为 agent 执行的默认形态 | 与我们「工具通道默认只读」的判断一致 |

---

## 7. 结论校验：哪些成立、哪些修正

| 我们此前的表述 | 判定 | 修正后表述 |
|---|---|---|
| 「默认按客户 Silo」 | **修正** | 项目特定补偿策略：因强制隔离层缺失而采用；不是行业普遍默认 |
| 「同构 Silo 对 AI 更安全」 | **部分成立** | 成立，但安全性来自「边界物理化」，代价是运维一致性；行业方向是让共享平台的强制层达到同等安全 |
| 「Pool 只在平台化（经销商/供应商网络）时才有价值」 | **修正** | 平台化是最强动机，但不是唯一；标准化 SaaS 在强制层成熟时同样适用 Pool。真正条件是：产品标准化 + 主体规模 + 隔离成熟度 + 跨主体网络价值 |
| 「智能体只需理解一个 instance」 | **成立但有前提** | 前提是单制品、同构部署；并且 agent 自身（工具、记忆、会话）也需按租户隔离 |
| 「tenant 应降为产品线级开关」 | **成立（增强）** | 得到证据支持：`silo/pool/bridge` 本就按服务/产品线选择，而非平台全局一刀切 |
| 「实例清单 / 漂移 / 迁移编排是前置」 | **成立（增强）** | 行业已有商品化组件（Atlas for_each、Deployment Stacks、stamps），可直接采用，不必自研 |
| 「Pool + RLS 是行业主流，照做即可」 | **修正** | AI 生成代码下 RLS 默认不可靠（Lovable CVE）；主流是「平台强制默认 + 生成器护栏」，不是文档提醒 |
| 「agent 原生公司会更倾向 Silo」 | **否定** | 未见默认 Silo；隔离单元是会话沙箱，dedicated 只出现在企业档 |
| 「缺少 agent 漏租户过滤的公开案例」 | **修正** | Lovable CVE-2025-48757 是规模化实证（安全厂商口径，漏洞本身可独立验证） |

---

## 8. 修正后的决策框架

### 8.1 三个前置变量

1. **产品标准化度**：个性化越少，越适合 Pool。
2. **隔离强制层成熟度**：RLS 等价能力、数据访问收口、静态门禁、策略网关——越成熟，越适合 Pool。
3. **主体规模与网络效应**：数量越大、跨主体统一管控价值越高，越适合 Pool。

### 8.2 决策顺序

```
主体是否有独立数据归属 / 生命周期 / 合同？
├─ 否 → org（不是租户）
└─ 是
   ├─ 需要独立部署 / 数据驻留 / 独立备份 SLA / 超大客户？
   │    └─ 是 → 独立实例（Silo，终态）
   └─ 否
      ├─ 强制隔离层是否成熟（RLS/收口/门禁/策略）？
      │    ├─ 是 → 同实例 tenant（Pool，行业默认路径）
      │    └─ 否 → 独立实例（Silo，补偿性控制，设退出条件）
      └─ 数量少且有定制 → 独立实例
```

### 8.3 「补偿性 Silo」的退出条件（建议）

任一产品线同时满足以下条件，可评估从 Silo 回迁 Pool：

- 数据访问收口完成：裸 SQL 清零或全部走守卫；写入强制归属，无 `DEFAULT` 兜底；
- 静态门禁上线：新增 SQL 缺租户谓词即 CI 失败；
- 两租户隔离回归成为 Definition of Done，并连续 90 天无隔离缺陷；
- 迁移与部署已有单制品 + 实例清单 + 漂移检测能力（回迁时同样需要）。

---

## 9. 对本项目的落地建议

> 能力清单、分期与验收标准见 [infrastructure-roadmap-2026-11-21.md](./infrastructure-roadmap-2026-11-21.md)。

| 期 | 动作 | 依据 |
|---|---|---|
| P0 | 修寻源 5 张表的租户归属，解除「读时派生」阻塞；不因架构讨论延期 | TODOS P0；§3 推断 |
| P0 | 给 agent 的运维通道默认 plan-only（部署/迁移），apply 需审批 | Terraform MCP、Agentic AI Lens |
| P1 | 迁移编排采用商品化能力（Atlas 风格 `for_each` 或等价实现）+ 破坏性变更拦截 | Atlas、Deployment Stacks |
| P1 | tenant 降为产品线级开关：核心 ERP 单实例 + org；网络平台形态才启用 tenant | §5 SaaS Lens targeted isolation |
| P1 | 数据面强制层：适配器收口 + 静态门禁 + 两租户回归 | §3、§7 |
| P1 | 生成器/模板即护栏：新建表默认启用租户约束，新服务脚手架自带作用域对象 | §5.1 Supabase / Bolt |
| P2 | agent 侧隔离：工具权限按租户、记忆命名空间、会话沙箱；策略先 LOG_ONLY 再 enforce | §6 |
| P2 | agent 执行面：一会话一沙箱；记忆/向量库按租户硬分区（非 metadata 过滤） | §5.1 MemLeak / Cursor / OpenAI |
| P2 | 按产品线评估「补偿性 Silo → Pool」回迁 | §8.3 |

---

## 10. 未证实与风险提示

- 「agent 漏写租户谓词导致跨租户泄漏」在 2026-11 前的独立复盘很少；Lovable CVE-2025-48757 是目前最接近的规模化案例（安全厂商披露，非同行评审）。本项目 P0 属同构风险，可作内部样本，但不宜宣称与 CVE 完全同类。
- Agentforce / ServiceNow / Salesloft 事件细节来自厂商与安全公司披露，未经独立复核（C 级）。
- 静态门禁（Semgrep/CodeQL 自定义租户规则）的**实际拦截率无公开数据**；需在本项目内自建基线度量。
- RLS 并非「开了就零成本」：有实测显示错误的函数易变性声明会把 11ms 放大到 1877ms（失去索引）。引入 RLS 必须纳入 SQL 审核与压测。
- 本文不构成「撤销 tenant」的依据；恰恰相反，证据支持「隔离下沉 + 机器强制」，而非移除隔离维度。
- Lovable CVE 的「170 个项目 / CVSS 9.3」来自安全厂商博客，非官方统计；漏洞本身可独立验证。
- arXiv 预印本（MemLeak、KV cache 侧信道、XOXO、AI 代码实证）未经同行评审，方向可信但数值需保留。
- Cursor / Devin / Replit / E2B 的隔离描述只覆盖**代码执行面**，不等于数据层租户隔离。
- Bolt.new 的 WebContainers 只在浏览器内隔离，数据库/后端仍共享 Supabase，常被误读为「全栈隔离」。

---

## 11. 来源

1. Veracode, Spring 2026 GenAI Code Security — https://www.veracode.com/blog/spring-2026-genai-code-security
2. Apiiro, AI coding assistants: 4x velocity, 10x vulnerabilities — https://apiiro.com/blog/4x-velocity-10x-vulnerabilities-ai-coding-assistants-are-shipping-more-risks/
3. DORA 2025, Balancing AI tensions — https://dora.dev/insights/balancing-ai-tensions/
4. CockroachDB, Multi-tenant AI agents: isolation starts at the database — https://www.cockroachlabs.com/blog/multi-tenant-ai-agents-why-data-isolation-starts-at-the-database/
5. Docker blog, Coding agent horror stories: the 13-hour AWS outage — https://www.docker.com/blog/coding-agent-horror-stories-the-13-hour-aws-outage/
6. Microsoft Learn, Azure Deployment Stacks — https://learn.microsoft.com/en-us/azure/azure-resource-manager/bicep/deployment-stacks
7. Atlas, Destructive change policy — https://atlasgo.io/guides/destructive-change-policy
8. HashiCorp, Terraform MCP server reference — https://developer.hashicorp.com/terraform/mcp-server/reference
9. Microsoft Learn, Multi-tenant deployment stamps — https://learn.microsoft.com/en-us/azure/architecture/guide/multitenant/approaches/deployment-configuration
10. AWS Well-Architected SaaS Lens, Targeted isolation — https://docs.aws.amazon.com/wellarchitected/latest/saas-lens/targeted-isolation.html
11. Salesforce Engineering, Multi-tenant AI agent platform (7K+ sessions) — https://engineering.salesforce.com/building-a-multi-tenant-ai-agent-platform-handling-7k-sessions-without-cross-team-interference/
12. AWS Well-Architected Agentic AI Lens, AGENTSEC02-BP01 — https://docs.aws.amazon.com/wellarchitected/latest/agentic-ai-lens/agentsec02-bp01.html
13. AWS Bedrock AgentCore Runtime, session isolation — https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-how-it-works.html
14. MemLeak: Multi-tenant memory leakage in agent systems (arXiv) — https://arxiv.org/html/2610.04195
15. Intermac, Row Level Security in PostgreSQL: cost analysis — https://intermac.dev/en/journal/2026-10-01-row-level-security-in-postgresql-can-cost-nothing-or-cost
16. Forrester, TalosCon 2026: preserve choice — https://www.forrester.com/blogs/taloscon-2026-the-winning-ai-strategy-is-to-preserve-choice/
17. CNCF, 2026 forecast: the autonomous enterprise — https://www.cncf.io/blog/2026/01/23/the-autonomous-enterprise-and-the-four-pillars-of-platform-control-2026-forecast/
18. Thoughtworks Technology Radar — https://www.thoughtworks.com/en-us/radar/techniques
19. Gartner, 40% enterprise apps with task-specific agents by 2026 — https://www.gartner.com/en/newsroom/press-releases/2025-08-26-gartner-predicts-40-percent-of-enterprise-apps-will-feature-task-specific-ai-agents-by-2026-up-from-less-than-5-percent-in-2025

### 第二轮补充（2026-11-21）

20. MemLeak: Multi-tenant memory leakage in agent systems (arXiv 2610.04195) — https://arxiv.org/abs/2610.04195
21. RAG non-prefix KV cache side channel (arXiv 2606.21842) — https://arxiv.org/abs/2606.21842
22. XOXO: Cross-source context poisoning (arXiv 2503.14281) — https://arxiv.org/abs/2503.14281
23. Large-scale empirical study of AI-generated code (arXiv 2510.26103) — https://arxiv.org/abs/2510.26103
24. OWASP LLM08:2025, Vector and embedding weaknesses — https://genai.owasp.org/llmrisk/llm08-excessive-agency/
25. Cursor, Cloud Agent security — https://cursor.com/docs/cloud-agent/security
26. Devin, Enterprise deployment overview — https://docs.devin.ai/enterprise/deployment/overview
27. Replit, Security architecture — https://docs.replit.com/build/code/security
28. E2B — https://e2b.dev/index.md
29. Sierra platform — https://sierra.ai/platform
30. GuardLayer, Lovable RLS vulnerability CVE-2025-48757 — https://www.guardlayer.io/blog/lovable-rls-vulnerability-cve-2025-48757
31. Supabase, Security 2025 retrospective — https://supabase.com/blog/supabase-security-2025-retro
32. Neon, HIPAA multi-tenancy for B2B SaaS — https://neon.com/blog/hipaa-multitenancy-b2b-saas
33. Temporal, Multi-tenant patterns — https://docs.temporal.io/production-deployment/multi-tenant-patterns
34. OpenAI, Sandbox agents — https://developers.openai.com/api/docs/guides/agents/sandboxes
