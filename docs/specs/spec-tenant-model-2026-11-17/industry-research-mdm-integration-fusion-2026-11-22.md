# 主数据管理（MDM）与集成融合：头部产品研究

> [EM-P1 边界注记 2026-12-18]（spec-masterdata-enterprise-followup-2026-12-18）：本 spec §1.5 / EM-P1-5 / EM-P1-6 / EM-P2-4~6 已吸收头部产品变更审批/覆盖留痕、校验入口统一、生效期先行、AI 红线结论；不改写下方研究结论。

> 2026-11-22。回答两个问题：① 主数据管理（MDM）的头部产品把问题拆成哪几块，各自怎么解；
> ② MDM 与集成平台（iPaaS / 跨实例协作）正在如何「融合」，我方该吸收哪一部分、拒绝哪一部分。
>
> 前置：[roadmap S8–S11](./spec-cross-instance-roadmap-2026-11-22.md)（场景矩阵与既有契约）、
> [S1–S7 spec](./spec-cross-instance-collaboration-2026-11-21.md)（uid / exchangeable / 入站）、
> [S9 直连 spec](./spec-b2b-direct-connect-2026-11-22.md)、
> [研究：平台巨头](./industry-research-platform-giants-2026-11-21.md)、
> [研究：垂直场景](./industry-research-vertical-scenarios-2026-11-22.md)。
> 复用仓内证据：[research-fusion-integration-2026-11-15.md](../research-fusion-integration-2026-11-15.md)（六家 ERP/iPaaS 集成架构）、
> [plan-integration-p1p2-2026-11-16.md](../plan-integration-p1p2-2026-11-16.md)（映射编辑器与重试/DLQ）。
>
> **本文只做研究与映射，不改 roadmap / spec 契约。** 结论里给出的「建议」需另行评审后再进 spec。
> 证据分级沿用 [roadmap 研究 §1](./industry-research-cross-instance-roadmap-2026-11-22.md#1-研究方法与证据分级)：A 官方、B 二手、C `[待复核]`。

## 0. 结论先行

1. **MDM 的能力可以被拆成 8 块**（建模 / 编码 / 身份解析 / 黄金记录 / 层级与参考数据 / 生命周期治理 / 分发订阅 / 质量可观测）。
   头部产品没有一家在每块都强；差异主要在第 3、4 块（匹配与 survivorship）和第 7 块（分发）。
2. **「融合」的第一层含义是 MDM 被并入集成平台**：Informatica 把 MDM / IDQ / 集成 / 目录做进 IDMC 一个平台；
   SAP 的 MDG 通过 BTP Integration Suite 分发；Oracle 把 EDM（层级/参考数据）挂在 Fusion 云旁。
   头部共识是「MDM 不再是一个孤立产品，而是集成平台上的一个能力域」。
3. **第二层含义是「可组合 MDM」**：Reltio / Semarchy / Profisee / Syncari / Stibo 都强调「按域增量上线、
   不做推倒重建、嵌进现有栈（Snowflake / Fabric / Power BI）」。这与我方「元数据驱动 + 不建新平台」的路线同向。
4. **融合的第三层含义是「主数据与集成共用一套身份」**：所有头部厂商的 crosswalk（外部 ID → 主 ID）
   都是唯一约束 + 命名空间隔离。我方 `collab_identity_alias` 正是这张 crosswalk，**不应再建第二套 ID 系统**。
5. **五种实现风格是行业公认的切分轴**：registry（只存 ID 与匹配键）/ consolidation（周期清洗出黄金记录）/
   coexistence（hub 管部分属性、源系统继续写）/ centralized（hub 唯一写入）。头部结论是
   **先 registry、按域演进到 coexistence，很少一步到 centralized**。
6. **字段级自动合并（survivorship）在跨系统场景是可选项，不是必选项**。Informatica / Reltio 都提供属性级信任分与
   survivorship 规则，但那是「同一组织内多源并存」的场景；**跨信任边界的 B2B 协作仍停在整单受理 / 拒绝 / 争议**，
   与我方 S8 §2.7「不做字段级合并」的既有决策一致。
7. **匹配引擎（match）是 MDM 里最贵、最难复用的一块**：确定性规则（唯一键、税号、外部码）覆盖 80% 场景，
   概率/ML 匹配（Fellegi–Sunter、Reltio FERN、Informatica CLARIE）需要标注数据与调参。
   我方 P0 只应做确定性查重 + 「先查后建」，模糊匹配留到 P2 且必须有数据支撑。
8. **层级管理有一个反面教材**：Oracle Fusion Cloud EDM 把「维度 → 节点类型 → 层级集 → 节点集 → 视图」
   做成通用引擎，能力极强、学习成本也极高。我方已有 `parent_object` / `hierarchy` / `item_group` / `party_group`，
   **不应再引入第二套层级抽象**。
9. **分发（distribution）的头部形态是「发布-订阅 + 增量水位 + key mapping」**，不是「每天全量推一遍」。
   我方 S8 场景 K（主数据主控方）+ S10 别名表已覆盖这个形状，缺的只是「增量水位」与「分发结果可观测」。
10. **MDM 与集成的边界必须写死**：MDM 不承载业务报文，集成平台不定义主数据语义。我方已有的
    「双方直连、不做报文 hub」应当原样延伸到 MDM：**主数据也不经中心实例存储转发**。
11. **我方主数据底座比预期完整**：元模型（业务键 / 编码规则 / 语义分类）+ 属性字典（定义/范围/值/提升）+
    `party`（档案/关系/税号/地址/分组）+ `item`（外部标识/单位换算/结构/属性）+ 层级对象，
    已经覆盖 M1/M2/M5 的大部分。真正的缺口在 M3 的合并流程、M6 的治理队列、M8 的质量规则。
12. **建议的最小增量不是「建 MDM 模块」**，而是三件事：① 把 `collab_identity_alias` 定位成唯一 crosswalk；
    ② 在 schema 里声明「主控方 + 关键数据元素（CDE）」，让治理可校验；③ 用既有 `constraint_engine` + `change_events`
    做 DQ 闭环，不新建质量引擎。

## 1. 研究方法与证据分级

| 级别 | 含义 | 本文用法 |
|---|---|---|
| A | 官方文档 / 官方白皮书 / 官方产品页 | 直接作为结论依据，附链接 |
| B | 厂商对比页 / 咨询机构文章 / 社区实践 | 标注 [B]，不作为验收依据 |
| C | 未取证推断 | 标 `[待复核]`，不进入建议 |

研究对象分三组：MDM 专业厂商（Informatica、Reltio、Stibo、Semarchy、Profisee、IBM）、
ERP 内嵌 MDM（SAP MDG、Oracle Fusion + EDM）、集成/可组合新势力（Syncari、Boomi/MuleSoft 生态里的映射能力）。
**只描述能力形态，不引用易变的配额与价格。**

## 2. 「fusion」的两种解读

| 解读 | 内容 | 本文处理 |
|---|---|---|
| **F1 融合（MDM × 集成）** | MDM 能力并入 iPaaS / 数据平台；主数据与集成共用身份、映射、事件、对账 | §3–§4 主体 |
| **F2 Oracle Fusion Cloud** | Oracle ERP/HCM/SCM 套件内的主数据实践（FBDI 导入批次、EDM 层级、去重配置） | §5 单列，作为「ERP 内嵌 MDM」样本 |

两者不可混用：F1 是架构趋势，F2 是具体产品。下文凡提「fusion 融合」均指 F1。

## 3. 头部产品能力解剖

### 3.1 五种实现风格（行业公认的切分轴）

| 风格 | hub 存什么 | 源系统角色 | 写入权 | 典型诉求 | 代价 |
|---|---|---|---|---|---|
| **Registry** | 仅 ID、匹配键、最小元数据 | 仍是 system of record | 源系统 | 快速统一「谁是谁」 | 无黄金记录、查询要回源 |
| **Consolidation** | 完整属性 + 黄金记录 | 继续写，hub 周期清洗 | 源系统 | 报表 / 合规 / 分析 | 非实时、差异需解释 |
| **Coexistence** | 部分属性主控 + crosswalk | 部分域继续写 | 分域 | 渐进治理 | 归属边界要写清 |
| **Centralized** | 全部主数据 | 降为消费者 | hub | 强一致、强治理 | 迁移重、单点 |
| **Federated / 虚拟化** | 只存索引与查询计划 | 全部保留 | 源系统 | 数据不搬迁 | 性能与语义一致性差 |

依据：McKinsey 的 registry / consolidation / centralized 三分 [B]，Informatica 的四模式文章 [A/B]，
Bluestonex 的四风格总结 [B]。五家 MDM 厂商的产品默认都支持 registry 与 consolidation，coexistence 最常被当作落地路径。

**对我方的含义**：我方是「多实例、每实例自带完整业务库」的形态，天然属于 **registry + coexistence**：
- 身份（uid）与别名（crosswalk）跨实例共享 → registry；
- 主数据属性按域由某个实例主控（如物料主控在集团、客商主控在各法人）→ coexistence；
- **不做 centralized**：把主数据集中到一个实例，等于把「双方直连」改成「中心 hub」，与既有决策冲突。

### 3.2 能力分解与厂商对照

| # | 能力块 | 关键问题 | Informatica | SAP MDG | Reltio | Semarchy / Profisee | Oracle Fusion + EDM |
|---|---|---|---|---|---|---|---|
| M1 | 建模 | 实体/属性/关系/多域/扩展属性 | 业务实体 + 字段组 | 域特定 BO + 复用 | 多域动态模型 | 低代码模型 | Fusion 对象 + EDM 维度 |
| M2 | 编码与业务键 | 编码规则、唯一键、先查后建 | 序列 + 唯一约束 | 编号范围 | 主键 + 外部 ID | 业务键 | 序列 + 导入校验 |
| M3 | 身份解析 | 匹配、去重、合并/拆分、crosswalk | Match/Merge + 交叉引用 | 匹配策略 + ID mapping | FERN（规则 + LLM） | 规则匹配 + 交叉引用 | 导入批次去重 + 注册表去重 |
| M4 | 黄金记录 | survivorship、信任分、unmerge | 属性级信任分 + 策略 | 最佳记录 + 合并 | 动态 survivorship | 规则化 survivorship | 以源为准（弱化 golden record） |
| M5 | 层级与参考数据 | 多层级、替代层级、码表 | 层级 + 参考数据 | 层级 + 自定义码表 | 关系图 + RDM | RDM 内建 | EDM 维度/视图（最强） |
| M6 | 生命周期治理 | 申请-审批-生效-停用、stewardship | 工作流 + 任务 | 变更请求 + 工作流 | 工作流 + 队列 | 工作流 | Fusion 审批 + 导入批次 |
| M7 | 分发订阅 | publish/subscribe、增量、key mapping | 发布作业 + 消息 | 分发 + 关键值映射 | 实时双向同步 | 集成/API | 导入 + 分发 |
| M8 | 质量与可观测 | DQ 规则、评分、血缘、审计 | IDQ 集成 | 质量规则 + 监控 | 连续质量 + 血缘 | 质量仪表盘 | 导入报告 + 审计 |

读法：表里只标「有没有这一块」，不比较强弱。**没有任何一家在 M3/M4 同时做到「强」且「跨信任边界可用」。**

### 3.3 身份解析：crosswalk 是共同底座

| 产品 | 交叉引用（crosswalk）形态 | 唯一性/命名空间 | 合并后旧 ID |
|---|---|---|---|
| Informatica MDM | 交叉引用记录（源系统 + 源主键 → 主记录） | 每源系统独立命名空间 | 保留交叉引用，可 unmerge |
| SAP MDG | 关键值映射（key mapping）/ ID mapping | 按对象 + 系统 | 保留映射，变更走流程 |
| Reltio | 实体 + 关系 + 源记录 | 实体级 + 源级 | 保留源记录，可拆分 |
| Oracle Fusion | 导入批次 + 注册表去重 + 交叉引用 | 按对象 + 来源 | 需人工处理重复 |
| 我方（规划） | `collab_identity_alias`（`external_ref` / `uid_alias`） | `(alias_type, scope, alias_normalized)` 唯一 | `uid_alias` 墓碑 + 一层解析 |

**结论**：crosswalk 的形态高度一致——「命名空间 + 归一化 + 唯一约束 + 保留旧值」。
我方 roadmap §3.1 的设计与头部一致，**不需要新增第二种别名表**。已有 `item_xref`（物料 × 伙伴 × 角色）、
`party_tax_registration`（税号）应被视为「业务语义的强标识」，与 `collab_identity_alias` 分工：
- 业务列（`item_xref` / 税号）：参与业务查询与展示；
- 别名表：只做「外部值 → uid」的解析与冲突仲裁，不复制业务字段。

### 3.4 黄金记录与 survivorship：为什么我方不做字段级合并

头部产品在「同一组织、多源并存」时确实做属性级 survivorship：
- Informatica：属性级信任分（来源可信度、时效、质量），策略含 decay / min / max 等；合并后可 unmerge；
- Reltio：动态 survivorship，按「不同团队/场景」给不同视图；
- SAP MDG：最佳记录（best record）+ 合并。

但这些都是**同一租户内、有统一治理主体**的场景。跨信任边界时：
- Salesforce 跨 Org、Ariba 买卖双方、Peppol 四角模型都停在整单受理 / 拒绝 / 争议；
- 字段级合并只出现在同一数据库内的 CRM 去重（Duplicate Rules），不能跨边界。

**对我方的含义**：
1. 保留 roadmap §2.7 的「整单裁决，不做字段级合并」——这不是能力不足，而是与行业边界一致；
2. 若要缓解「整单裁决太粗」，正确做法是**声明字段主控方（field ownership）**：
   某字段只认某个实例的值，冲突时按主控方裁决，而不是算信任分；
3. 字段主控方应写在元数据里（schema 声明），**不建 `md_ownership` 表**——否则就是第二份字段清单。

### 3.5 主数据分发：发布-订阅 + 增量水位 + key mapping

| 产品 | 分发形态 | 幂等/水位 | 失败处理 |
|---|---|---|---|
| SAP MDG | 分发（distribution）作业，按对象/目标系统 | 变更指针 + 重跑 | 失败重试 + 监控 |
| Informatica | 发布作业 / 消息 | 批次 + crosswalk | 失败重跑，可 unmerge |
| Reltio | 实时双向同步 | 实体版本 + 事件 | 冲突进队列 |
| Stibo | DaaS 输出到 Fabric/OneLake | 快照 + 增量 | 依赖平台调度 |
| 我方（已有+规划） | S8 场景 K：主数据主控方 → 订阅方 | `uid + doc_version` | `disputed` / 争议队列 |

**缺口**：我方有「单条主数据变更的投递」，但缺「按对象的分发水位」——
即「某订阅方已经同步到哪个版本」。头部做法是存一个水位（游标），而不是靠对端自己比对全量。
建议 P1 用 `notification_deliveries` 的聚合视图推导水位，**不新建水位表**；只有推导不可行时才落表。

### 3.6 层级与参考数据：一个反面教材

Oracle Fusion Cloud EDM 的抽象是：

```
应用 → 维度（Product / Entity / Account …）
     → 数据链：节点类型（node type）→ 层级集（hierarchy set）→ 节点集（node set）→ 视图（viewpoint）
     → 替代层级（alternate hierarchy）、节点级属性、事务历史、节点链接
```

这套模型能表达「同一实体在不同报表口径下的多套层级」，但代价是：建模人必须先理解 5 个抽象，
配置量极大，业务用户无法自助。**我方不应引入 viewpoints。**

我方已有的层级能力：
- `parent_object` + `hierarchy`（`parent_field`）：对象内父子；
- `item_group` / `party_group` / `item_structure`：分类与结构；
- `hierarchy_loader`：组织/维度层级的读取。

结论：**层级只保留「一个父字段 + 分类对象」，替代层级用「多个分类对象」表达，不做通用视图引擎。**

参考数据（国家、币种、单位、状态码）在我方已由 `enum` 类型 + `attribute_definition` + `uom` / `currency` 承载。
头部把 RDM 单列，是因为他们要管「跨系统码表映射」；我方这部分由 S10 的 `lookups`（码表命中失败即拒绝）承担，
**不需要单独的 RDM 模块**。

### 3.7 质量与治理闭环

| 环节 | 头部形态 | 我方可用件 |
|---|---|---|
| 规则声明 | 规则库（非空/格式/值域/跨字段/跨对象） | `constraint_engine` + `record_validations` + schema 声明 |
| 执行 | 保存时校验 + 批量扫描（job） | 既有校验 + `maintenance_scheduler` |
| 结果 | 质量分、问题清单、责任人 | `job_run_store` + `metrics_store`（可导出，不落新表） |
| 闭环 | 任务分派 → 修正 → 复检 | 审批框架 + `change_events` + 告警 |
| 可观测 | 质量趋势、血缘 | `observability` + `audit` |

**关键判断**：MDM 的「质量」在我方不需要新引擎，需要的是**规则声明的位置**。
建议在 schema 增加一个 `data_quality:` 块（声明式，含 CDE 清单与规则引用），由既有校验器消费；
若评审认为 schema 变重，则退化为「独立 YAML 规则文件 + lint」，仍不建表。

## 4. MDM 与集成平台的融合形态

### 4.1 平台内聚（大厂路线）

| 厂商 | 融合方式 | 我方对应 |
|---|---|---|
| Informatica | MDM / IDQ / 集成 / 目录同一平台（IDMC），共享元数据与运行面 | 我方元模型即共享元数据，`integration_connection` 即运行面 |
| SAP | MDG 管治理，BTP Integration Suite 管传输与映射 | 我方 `collab_*` 管治理与协议，`integration_connection.mapping_profile` 管映射 |
| Oracle | Fusion 管业务对象，EDM 管层级/参考数据，FBDI 管批量导入 | 我方 BO 引擎管对象，`item_group`/`party_group` 管分类，导入走既有导入通道 |

共同点：**治理平面与传输平面分离，但共用同一份对象/字段定义**。我方已经具备这个结构，
需要守住的是「不出现第二份字段清单」（roadmap §9 已有此风险项）。

### 4.2 可组合 MDM（新势力路线）

- **Reltio**：多域 + FERN（规则 + LLM 匹配）+ 动态 survivorship + 实时双向集成 + 预制行业包（velocity packs）；
- **Semarchy**：低代码多域 + 内建 RDM，SaaS / Snowflake 原生；
- **Profisee**：Microsoft 生态原生（Fabric workload、Power BI），强调「不搬迁数据」；
- **Syncari**：Agentic MDM，按域增量上线，「orchestrate one domain, prove value, expand」；
- **Stibo**：MDM 作为 Fabric 上的 workload，通过 DaaS 输出。

可组合 MDM 的四条主张，与我方路线的对照：

| 主张 | 我方现状 | 结论 |
|---|---|---|
| 按域增量上线，不推倒重建 | 按对象/波次交付（W0–W6） | 已符合 |
| 嵌进现有栈，不建新平台 | 元模型 + 既有 BO 引擎 | 已符合 |
| 主数据即数据产品（可被订阅） | `uid` + `exchangeable` + `field_sets` | 已符合 |
| 治理与集成共用身份 | `collab_identity_alias`（规划） | 需在 W3 落地时守住 |

### 4.3 事件驱动 / API-first

头部把主数据变更做成事件（而非轮询全量）：变更 → 事件 → 订阅方按游标消费。
我方已有 `change_events` + `notification_deliveries` + `event_outbox`，
**MDM 事件不需要新通道**，只需要约定「主数据对象的事件 payload 取 `field_sets.export_min`」。

### 4.4 边界：MDM 也不做 hub

S11 已定「业务报文不经第三方实例」。MDM 侧同理：
- 主数据**不从中心转发**给第三方，只由「主控实例 → 订阅实例」直连；
- 轻目录只存「谁是某域主控方 + 端点 + 公钥指纹」，不存主数据本体。

## 5. Oracle Fusion Cloud：ERP 内嵌 MDM 的样本（F2）

| 能力 | Oracle Fusion 做法 | 对我们的启发 |
|---|---|---|
| 批量导入 | FBDI（CSV 模板）+ 导入批次；错误报告；只重跑被拒记录 | 我方导入应保留「批次 + 只重跑失败行」的口径 |
| 去重 | 导入前「批次内查重」+ 注册表去重（命中去重配置则拒绝或标记） | 「先查后建」应是**平台级默认**，不是每个对象各写一遍 |
| 匹配配置 | 按对象配置匹配规则（Match Configuration），What-If 分析预览 | 匹配规则是配置而非代码；我方 P0 只做确定性规则 |
| 层级/参考数据 | EDM：维度/视图/替代层级 | 只借「替代层级」概念，不借抽象（§3.6） |
| 治理 | 审批工作流 + 职责分离 | 复用既有审批框架 |
| 分发 | 导入后由下游各自拉取/订阅 | 对应 S8 场景 K |

Oracle 的教训：**去重与导入是同一个入口**。我方如果只在「新建」时查重、在「导入」时不查，
就会出现「页面建不出来、Excel 导得进去」的漏洞。这条应写进验收。

## 6. 对我方的映射

### 6.1 已经具备的（不需要新建）

| 能力 | 现有承载 | 证据 |
|---|---|---|
| 对象/字段/关系建模 | `meta/schemas/*.yaml` + `MetaObject` | [models.py](../../../meta/core/models.py) |
| 业务键与唯一性 | `semantics.business_key` + 唯一索引 + `business_key_resolver.py` | `items.yaml` / `party.yaml` |
| 编码规则 | `key_template` + `number_sequence_engine.py` | `party.yaml` L194–197 |
| 扩展属性 | `attribute_definition` / `attribute_scope` / `*_attribute_values` / 提升通道 | 属性字典四层 |
| 往来单位主数据 | `party` / `party_archive` / `party_relation` / `party_tax_registration` / `party_address` / `party_group` | F1–F4 系列 |
| 物料主数据 | `items` / `item_xref` / `item_uom_conversion` / `item_structure` / `item_group` | item 族 |
| 参考数据 | `enum` 类型、`uom` / `uom_group` / `currency` / `currency_rate` | — |
| 身份（跨实例） | `uid` + `exchangeable` + `uid_scope` | S1–S3 |
| 变更事件 | `change_events` / `event_outbox` / 通知规则 | 既有 |
| 映射 | `integration_connection.mapping_profile`（W3 规划） | roadmap §3.2 |
| 别名/crosswalk | `collab_identity_alias`（W3 规划） | roadmap §3.1 |
| 审批/生命周期 | `approval_meta_loader` / 生命周期动作 / `document_lifecycle` | 既有 |

### 6.2 缺口矩阵

| # | 能力 | 头部形态 | 我方现状 | 结论 | 落点 |
|---|---|---|---|---|---|
| M1 | 建模 | 多域动态模型 | 已具备，且比多数厂商更贴近业务 | **复用** | — |
| M2 | 编码/业务键 | 序列 + 唯一 | 已具备 | **复用**；补「先查后建」统一入口 | 平台 CRUD 拦截器 |
| M3a | crosswalk | 命名空间 + 唯一 | 规划中 | **按 W3 落地，不新增表** | `collab_identity_alias` |
| M3b | 确定性查重 | 唯一键 / 税号 / 外部码 | 唯一键有；税号/外部码未纳入查重提示 | **P0 增加「新建前查重提示」** | 查询端点 + UI 提示 |
| M3c | 模糊/概率匹配 | Fellegi–Sunter、LLM | 无 | **P2 评审**，先积累标注数据 | 独立服务，不进核心 |
| M3d | 合并/拆分流程 | merge / unmerge + 墓碑 | 仅规划墓碑别名 | **P1 做合并流程**（整单合并，不做字段级） | 审批 + 别名表 |
| M4 | 黄金记录/survivorship | 属性级信任分 | 明确不做 | **不做**；改「字段主控方声明」 | schema 声明 |
| M5a | 层级 | 通用视图引擎 | 父子字段 + 分类对象 | **不做通用引擎**；需要时多建分类对象 | — |
| M5b | 参考数据 | 独立 RDM | `enum` + `uom`/`currency` + lookups | **复用**；不建 RDM 模块 | — |
| M6 | 治理队列/SLA | stewardship 任务 | 审批框架有，队列无 | **P1 用视图 + 告警拼装**，不建任务表 | `change_events` + 告警 |
| M7a | 分发 | 发布-订阅 | S8 场景 K | **复用** | — |
| M7b | 增量水位 | 游标 | 无 | **P1 由投递表聚合推导** | `notification_deliveries` |
| M8a | 质量规则 | 规则库 | `constraint_engine` + 校验 | **复用**；规则声明位置待定 | schema `data_quality:` 或独立 YAML |
| M8b | 质量评分 | 质量分 + 趋势 | 无 | **P1 每日快照 + 导出**，不落表 | `metrics_store` / 文件 |
| M8c | 血缘/审计 | 端到端血缘 | 审计有，血缘弱 | **不做血缘图**；用 `source_doc_no` + 别名反查代替 | — |

### 6.3 三条设计决断（建议，需评审）

1. **单一身份层**：`uid` 是对象身份，`business_key` 是业务身份，`collab_identity_alias` 是外部身份。
   三者分工固定，任何新需求只能往这三处挂，不得新开「主数据 ID」。
2. **不做字段级合并，但允许字段主控**：冲突裁决单位是整单；若确需细化，只在 schema 声明
   「该字段以某实例为准」，由受理逻辑读声明裁决。声明是元数据，不是表。
3. **规则即元数据**：查重、DQ、映射键、字段主控都从元数据读取；代码里不出现对象清单/字段清单
   （roadmap §12「全局完成定义」第 3 条已要求）。

## 7. 建议的分期与「明确不做」

| 期 | 内容 | 是否新增表 | 前置 |
|---|---|---|---|
| **MDM-P0**（并入 W3） | crosswalk 落地；「先查后建」统一查重入口（新建与导入同一套规则）；schema 声明 `mastered_by`（字段主控方） | 否（复用 W3 别名表） | W2 |
| **MDM-P1**（W6 后） | 合并/拆分流程（整单）；分发增量水位（投递表推导）；DQ 规则声明 + 每日评分快照 + 差异告警 | 否（规则放 YAML / 现有表） | MDM-P0、W6 |
| **MDM-P2**（评审后） | 模糊/概率匹配；stewardship 队列；字段级 survivorship（若业务提出） | 视评审 | P1 + 标注数据 |

**明确不做**：
- 不做集中式 MDM hub（主数据不经中心实例存储转发）；
- 不做字段级自动合并 / 信任分模型；
- 不做通用层级视图引擎（Oracle EDM 式）；
- 不做独立 RDM 模块（码表走枚举 + lookups）；
- 不做血缘图 / 数据目录；
- 不做模糊匹配服务进核心链路（只能旁路，且 P2 起评）；
- 不新建「主数据 ID」体系。

## 8. 验收建议（若采纳，可转成 AC）

| ID | 可观测断言 |
|---|---|
| AC-M1 | 新建物料/客商时，若业务键或（已登记的）税号/外部码命中既有记录 → 返回可读的重复提示（含命中记录 uid），不产生第二条记录 |
| AC-M2 | 导入与页面新建走同一查重规则：同一批数据分别走两条路径，重复判定结果一致 |
| AC-M3 | `external_ref` 与 `uid_alias` 共存时，解析只走一层；解析不到不静默回落，返回 `unresolved` |
| AC-M4 | 合并两条主数据：被合并方进入 `retired` 状态且保留别名；原 uid 反查能定位到主记录；单据引用不断链 |
| AC-M5 | schema 未声明 `mastered_by` 的对象，跨实例冲突仍按整单 `disputed`；声明后按声明裁决，且不读代码内清单 |
| AC-M6 | 分发水位可由投递记录推导：给定订阅方与对象类型，能算出「已同步到的最大 `doc_version`」，无新增表 |
| AC-M7 | DQ 扫描为只读：跑 3 次结果一致，业务表行数不变；差异只体现在报告与告警 |

## 9. 风险与对策

| 风险 | 对策 |
|---|---|
| 把 MDM 做成第二个平台 | 能力只能挂在三处（uid / business_key / alias）；新增表需证明不可复用 |
| 「先查后建」变成阻塞 | 查重只提示 + 允许显式确认覆盖（审计留痕），不做硬阻断（税号等强键除外） |
| 合并流程破坏历史单据 | 合并只改别名与状态，不改历史行；历史读快照 |
| 字段主控方声明漂移 | 声明进 schema，CI 校验；代码不维护第二份清单 |
| DQ 规则散落 | 规则只允许两处：schema 声明 / 独立 YAML；禁止写死在服务里 |
| 匹配引擎过早引入 | P2 起评，前置条件：≥ 1 万条真实主数据 + 标注样本 |

## 10. 待决问题

| 问题 | 建议 |
|---|---|
| 「先查后建」的判定键取哪些 | 业务键（强）+ 税号/外部码（强）+ 名称归一化（弱，仅提示） |
| DQ 规则放 schema 还是独立 YAML | 先独立 YAML（不加重 schema），稳定后再迁入 schema |
| 合并是否需要审批 | 需要；复用既有审批，不新建流程引擎 |
| 分发水位是否落表 | 先推导；若查询成本高再落表（届时需证明不可复用） |
| P2 匹配是否引入 LLM | 不在 P2 默认范围；先规则 + 相似度，LLM 需单独评审 |
| 主控方声明粒度 | 对象级 + 字段级两层；字段级只允许声明在 CDE 上（不是所有字段） |

## 11. 来源

- Informatica：MDM 集成架构四模式 [A/B] <https://www.informatica.com/resources/articles/mdm-integration-architecture.html>
- Informatica：Intelligent MDM SaaS（match/merge/survivorship）[A] <https://www.informatica.com/in/resources/data-sheets/intelligent-mdm-saas.html>
- Informatica：MDM SaaS 设计文档（survivorship 说明）[A] <https://www.informatica.com/content/dam/informatica-cxp/informatica-gateway-partner-portal/documents/MDM%20SaaS%20Technical%20Design%20Document%20Example.pdf>
- Informatica：多域 MDM 信任框架 [A] <https://www.informaticaworld.com/content/dam/informatica-com/en/collateral/data-sheet/multidomain-mdm-saas-on-google-cloud-platform_data-sheet_4560en.pdf>
- Informatica：MDM 实施风格对照 [A/B] <https://www.informatica.com/resources/articles/mdm-implementation.html>
- McKinsey：MDM 三种模型（registry / consolidation / centralized）[B] <https://www.mckinsey.com/capabilities/tech-and-ai/our-insights/master-data-management-the-key-to-getting-more-from-your-data>
- Bluestonex：MDM 四种风格 [B] <https://bluestonex.com/knowledge-bank/4-styles-of-mdm-implementation/>
- Reltio：多域 MDM 与 FERN [A] <https://www.reltio.com/products/multidomain-mdm/>
- Reltio：Context Intelligence Platform（动态 survivorship / RDM）[A] <https://www.reltio.com/context-intelligence-platform/>
- SAP：Master Data Governance 持续质量白皮书 [A] <https://d1da7yrcucvk6m.cloudfront.net/sites/572/media/1024632_2023-04-25_Sustained_Data_Quality_with_SAP_MDG.pdf>
- SAPinsider：SAP BTP / Integration Suite 与 MDG 关系 [B] <https://sapinsider.org/wp-content/uploads/2023/10/Raphael-1_March-20_1130-1210_Cheng_7-Reasons-for-SAP-BTP-with-RISE-implementation.pdf>
- Oracle：Fusion Cloud EDM 数据对象与数据链 [A] <https://docs.oracle.com/en/cloud/saas/enterprise-data-management-cloud/dmcaa/data_objects_chain_100xd75a1707.html>
- Oracle：EDM 作为主数据基础 [A] <https://www.oracle.com/a/ocom/docs/applications/performance-management/enterprise-data-management-trusted-data-foundation-for-enterprise-ai.pdf>
- Oracle：客户导入批次去重 [A] <http://docs.oracle.com/en/cloud/saas/financials/24d/fairp/example-of-a-data-import-batch-for-customers-and-consumers.html>
- Oracle：Fusion 注册表去重与 What-If [A] <https://docs.oracle.com/cd/E25054_01/fusionapps.1111/e20385/F459079AN2CA72.htm>
- Oracle：FBDI 最佳实践与失败重跑 [A] <https://docs.oracle.com/en/cloud/saas/procurement/25b/fainp/prc-file-based-data-import-fbdi.html>
- IBM：Match 360 演进为 IBM MDM [A] <https://www.ibm.com/jp-ja/new/announcements/from-match-360-to-ibm-master-data-management-a-new-era-begins>
- Syncari：可组合 / Agentic MDM [B] <https://syncari.com/blog/inside-syncari-a-deep-dive-into-multi-domain-orchestration/>
- Semarchy：MDM 方案对比 [B] <https://semarchy.com/blog/top-master-data-management-solutions-compared/>
- Profisee：MDM 工具对比 [B] <https://profisee.com/30-best-master-data-management-tools/>
- Microsoft：Purview 与 Profisee MDM [A/B] <https://learn.microsoft.com/en-nz/purview/data-governance-master-data-management-profisee>
- Microsoft：Stibo MDM on Fabric [A] <https://blog.fabric.microsoft.com/en-ca/blog/how-stibo-systems-mdm-powers-trusted-data-for-analytics-and-ai-in-microsoft-fabric-preview>
- 亿信华辰：一客多码 / 一商多码 / 一物多码治理 [B] <https://www.esensoft.com:444/industry-news/data-governance-67265.html>
- 腾讯云：客户/供应商/物料主数据统一实践（先查后建）[B] <https://cloud.tencent.com/developer/article/2594668>
- 华为云：一物多码与主数据判定标准 [B] <https://bbs.huaweicloud.com/blogs/ef25abaf69884743a52c084050a91a41>
- TopQuadrant：参考数据与主数据的差别 [B] <https://www.topquadrant.com/resources/reference-data-management-master-data-management/>
- 实体解析（Fellegi–Sunter 概率匹配）[B] <https://performalytic.com/blog/entity-resolution-ai/>
