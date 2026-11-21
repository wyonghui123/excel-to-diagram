# 业务建模平台头部产品研究（平台建模能力横向对比）

> 版本：v1.0（2026-11-21）
> 目的：为 `spec-platform-modeling-capability-2026-11-21` 的 C1–C10 提供外部依据，回答三个问题：
> 1) 「声明 + 平台 + 薄领域层」这条路，头部产品各自走到哪一步？
> 2) 哪些机制值得借鉴，哪些是公开反例？
> 3) 我们的 doc_flow / 谓词原子 / seeds 是否只是「重复造轮子」，还是确有差异化空间？
>
> 方法：三路并行检索官方文档（22 个平台），每条结论附来源；无法从官方文档证实的标注「未证实」。
> 范围：只比较**建模机制**，不比较业务功能覆盖。

---

## 0. 结论摘要

1. **没有任何一家做到「一份知识只写一处」**。最接近的是 Odoo（模型唯一真源，视图引用自动校验）与 Salesforce（元数据即制品）；SAP RAP 实际是三处（CDS + BDEF + 实现类），D365 是两处（AOT + 扩展类）。→ 目标应是**第二写点只能引用、不能重定义**，而非消灭代码。
2. **fail-closed 是平台成熟度的分水岭**，且几乎都落在「加载/发布期」而非运行期：Odoo 未知字段 `ParseError`、Salesforce 部署编译、Power Platform 缺依赖导入失败、ServiceNow scope 不匹配阻断 commit、Camunda 网关无命中 incident、金蝶苍穹发布校验分级。→ 我们的 C0/C1 与头部一致，应补「error/warning 分级 + 存量白名单」。
3. **规则与副作用分离做得最干净的是 DMN**：FEEL 表达式零 I/O、无副作用，写操作只能进 service / external task；Foundry 用 `action types` 收敛写入口。→ 我们的 `exists` / `edge_consumed` 是**受控只读谓词**，方向正确，但需在 spec 中显式禁止规则表达式内的写操作。
4. **跨单据流转（document flow）没有任何一家做成声明式建模能力**：SAP/Oracle/D365 的 document flow 是应用层预置，Salesforce/Dataverse 只到对象关系。→ 我们的 `doc_flow` + 池声明是**真实差异化**，前提是它必须声明化、可校验（不能退化成 Python 字典）。
5. **中国厂商强在低门槛建模，弱在元数据治理**：发布期校验（苍穹）值得学，「复制应用即发布」不值得学。

---

## 1. 产品 × 六维对照总表

> ◎强 ○中 △弱 —未证实。SAP/Oracle/D365/NetSuite 属「预置应用 + 扩展」，Salesforce/Dataverse/Foundry 属「元数据制品」，SaaS 表单系无独立元模型。

| 平台 | ①对象/上下游 | ②状态/守卫 | ③规则/副作用 | ④校验/版本/种子 | ⑤UI 派生 | ⑥已知局限 |
|---|---|---|---|---|---|---|
| SAP S/4HANA RAP | ◎ CDS + composition/association，BDEF 声明行为 | △ 无状态机 DSL；validation 由 ABAP 实现，激活期 Problems 拦截（逐字规则未证实） | ◎ determination/action/side effects 声明 + ABAP 实现；Released API + ATC 划边界 | ◎ 激活即校验 + 传输请求；△ 无通用种子机制（未证实） | ◎ Fiori elements 注解驱动 | 扩展等级 D(noAPI) 升级不稳；clean core 约束强 |
| Oracle Fusion | ◎ Application Composer 自定义对象 + 主从 | △ Groovy 触发器/校验（运行期） | ○ Groovy + 对象工作流；沙箱发布隔离 | ○ 沙箱验证后发布；未知字段报错未证实 | ◎ 页面布局声明式 + BI Publisher | 不能删除标准/自定义对象；递归导航报错 |
| D365 F&O | ◎ AOT 表/EDT/关系为元数据 | △ 校验写在 X++/事件，无独立 DSL | ◎ CoC/事件/工作流，全 X++ | ◎ 模型→包→可部署包；兼容性检查器拦截破坏性变更；DIXF 导初始数据 | ○ 表单设计器声明式；SSRS 需开发 | 多扩展包 CoC 同方法执行顺序不确定；overlayering 已禁 |
| Dataverse | ◎ 表 + 1:N/N:N 声明式 | ○ 业务规则（条件-动作），可停用 | ○ Power Automate / C# 插件 / JS | ◎ 解决方案分层、SolutionPackager；配置迁移工具导种子 | ◎ 模型驱动表单/视图 | 单表 150 条业务规则上限；层叠依赖删除困难 |
| Salesforce | ◎ Object Manager 全元数据 | ○ 校验规则=公式+消息，部署期编译 | ◎ Flow / Apex / 平台事件 | ◎ Metadata API / SFDX / 解锁包；CMDT 随包部署作种子 | ◎ Lightning 页面/记录类型；复杂交互 LWC | Governor 限制；自动化依赖蔓延 |
| NetSuite | ◎ SuiteBuilder 自定义记录 + 父子 | ◎ SuiteFlow 状态/转移/条件/动作（最接近可视化状态机） | ○ SuiteScript 2.x 用户事件 + 工作流 | ○ SDF + SuiteBundler；对象依赖需手工声明 | ○ 表单/列表布局声明式 + SuiteAnalytics | 治理单元超限直接终止脚本 |
| Odoo | ◎ Python 模型 + 关系字段（代码） | △ 无状态机 DSL；selection + 约束 | △ Server/Automated Action 内嵌 Python | ◎ **视图引用未知字段 → 安装/升级 ParseError**；manifest 版本；data XML `noupdate` 做种子 | ○ 视图 XML 声明式（form/list/kanban） | 视图继承 xpath 易随版本断裂；约束靠代码 |
| ServiceNow | ○ 记录式配置（表/字段/引用存 DB） | ○ state 为 choice；守卫散在 UI Policy/BR/ACL | △ 声明条件 + 全权 JS（GlideRecord） | ○ Update Set 记录级易冲突；scope 不匹配阻断 commit | ◎ dictionary 派生 form/list/报表 | Update Set 冲突；UI Policy 客户端可绕过 |
| Camunda 8 / Flowable | △ 只声明流程，业务数据弱类型 | ◎ BPMN 真 token 状态机；网关无命中 incident | ◎ DMN 决策表 + FEEL 零 I/O；写操作只能 service/external task | △ XML 进 Git，无迁移能力 | △ 无 | BPMN 不宜表达业务规则（Flowable 官方建议用 DMN） |
| Mendix | ◎ Domain Model | △ before-commit 不写不校验（fail-open） | ○ microflow / rules | ○ 整模型版本化，部署包不可拆 | ○ 页面手搭 + 模板 | microflow 膨胀 = 可视化脚本 |
| OutSystems | ◎ Entity Model | △ 同 Mendix | ○ Server Actions | ○ 模型版本化 | ○ 手搭 + 模板 | 同 Mendix |
| Palantir Foundry | ◎ Ontology：object/link types | ◎ action types 校验（写入口收敛） | ◎ functions + actions | ○ 分支/打包；SDK 仅读时强制行/列权限 | ○ Workshop | — |
| Appian | ◎ 记录类型 + 关系 | ○ | ○ 声明 + SAIL 表达式 | ◎ 应用包 + 依赖 | ◎ | — |
| Power Apps / Automate | ◎ Dataverse 表 + 关系 | ○ 业务规则可停用 | ○ Power Fx / 连接器 | ◎ solution 分层 + 依赖校验 | ◎ model-driven | delegation 限制 |
| Retool | △ 无对象模型 | △ | △ 纯 JS；code-executor 限额沙箱 | △ 无 | △ 全手写 | 并发限额 |
| 金蝶苍穹 KDDM | ◎ 元数据全栈（28 类模型 / 624 元素），插件约 20% | ○ 单据状态 + 操作绑定；发布期校验分级 error/warning | ○ 配置 + Java 插件（反写插件） | ◎ 部署包 / 镜像 / 预置配置包；安装包须带基础应用 | ◎ PC/移动/手持同模型，账表派生 | 复杂逻辑仍需插件 |
| 金蝶星空 BOS | ◎ 对象 + 单据转换（跨级携带/反写） | ○ 状态 + 操作 | ○ 配置 + Java | ◎ 部署包跨地域发布 | ◎ | 老架构 |
| 用友 YonBIP / YonBuilder | ◎ 对象建模 + 枚举/特征/语义模型 | ○ 业务流 | ○ 四类扩展（数据/页面/流程&规则/API） | ◎ 制品盘；迁移须先迁建模数据，否则引用校验失败 | ◎ JSON UI 元数据（MDF） | 学习成本 |
| 浪潮 UBML | ◎「模型即元数据」全栈 | ○ 规则表达式 | ○ 模型即代码（生成源码） | 未证实 | ◎ | 生态弱 |
| 钉钉宜搭 | △ 表单 + 关联 | △ 流程节点 | △ JS 校验 | △ 模板复制 | ○ | 免费版单表 1 万条 |
| 简道云 | △ 表单 + 关联 | △ 提交校验 | △ 公式/数据助手 | △ 复制 | ○ | 数据流输出上限 100 万条 |
| 明道云 | △ 工作表 + 关联 | ○ 业务规则 | ○ JS/Python 代码块（10s 超时、批量≤200） | 未证实 | ○ | 行数分级限制 |
| 轻流 / 泛微 / 致远 | △ 表单 + 建模引擎 | △/○ 流程节点/30 种审批 | △/○ Q-Robot / Groovy / 未证实 | 未证实 | ○/◎ | 重实施（泛微） |

---

## 2. 六维深挖

### 2.1 对象与上下游：三派分化

| 流派 | 代表 | 特征 | 对我们的含义 |
|---|---|---|---|
| **预置应用 + 扩展** | SAP / Oracle / D365 / NetSuite | 标准对象预置，客户只扩展；声明多用于 UI 与关系 | 我们的对象规模更像这一派，但声明方式应学第二派 |
| **元数据即制品** | Salesforce / Dataverse / Foundry | 对象/字段/关系全是元数据，可 diff、可打包 | 这是我们声明层应走的路线 |
| **运行时表单配置** | 宜搭 / 简道云 / 明道云 / 轻流 | 无独立元模型，配置存库，无版本/迁移概念 | 不可作为长期治理参照 |

**关键差距**：跨单据流转（订单→发货→开票→收款）在三派中**都没有建模层原语**——SAP 的 Document Flow、Oracle 的流程、NetSuite 的 SuiteFlow 都是应用预置。这正是我们 `doc_flow` 的潜在差异化。

### 2.2 状态机与守卫：fail-closed 分水岭

**硬失败（加载/发布期）**
- Odoo：视图引用未知字段 → `ParseError`（安装/升级即失败）。
- Salesforce：校验规则公式在部署时编译，非法即失败。
- Power Platform：解决方案缺依赖 → 导入失败。
- ServiceNow：scope 不匹配 → 阻断 commit。
- Camunda：排他网关无命中条件 → 运行时 incident（接近 fail-closed）。
- 金蝶苍穹：保存/发布时执行内置 + 自定义校验，错误分 `error / warning / systemError`。

**静默/可绕过（fail-open）**
- Mendix：before-commit 校验不写就不校验。
- Oracle Fusion：Groovy 运行期才触发。
- Dataverse：业务规则可停用。
- ServiceNow：UI Policy 在客户端可绕过，真正的守卫要落在 ACL/BR。

**对我们的裁决**：C0/C1 的「未知键 ERROR」方向正确；建议学苍穹做**分级**（`ERROR` 阻断新对象、`WARN` 存量白名单），避免一刀切导致 269 个 YAML 同时爆红。

### 2.3 规则与副作用：DMN 是唯一严格范式

- DMN/FEEL：**零 I/O、无副作用**，只对内存数据求值；写操作只能进 service / external task。可解释性最好（命中行 + 输入输出可回放）。
- Foundry：`Objects.search().where(...)` 提供受控读，**写入口收敛到 action types**（参数校验 + submission criteria）。
- Mendix：retrieve + XPath 约束。
- ServiceNow：condition 里可直接用 GlideRecord 查库（细节未证实 ACL 是否默认生效）——**能查库但不可解释、不可静态检查**。

**对我们 `exists` / `edge_consumed` 的定位**：
- 比 DMN 强：可跨表查询（DMN 只能内存）。
- 比 ServiceNow 强：白名单 + 租户谓词 + explain 明细 + 参数绑定。
- 需要补的约束：**规则表达式内禁止写操作**；原子只读；explain 可回放。写操作只能走 action/管线（与 Foundry action types 一致）。

### 2.4 元数据治理：单一发布单元 + 依赖闭包

| 能力 | 头部做法 | 我们的现状 |
|---|---|---|
| 未知配置项 | Odoo ParseError / Salesforce 部署编译 | 静默忽略（C0/C1 待补） |
| 引用完整性 | Power Platform 依赖校验 / 用友迁移前引用校验 | 部分（池/守卫名），BO/字段引用未校验（C0 待补） |
| 版本化 | Salesforce Metadata API / D365 模型包 | YAML 在 Git，可 diff |
| 打包发布 | 苍穹安装包须带基础应用 / 用友制品盘 | seeds 生成 create-only 迁移（C8） |
| 种子数据 | Salesforce CMDT 随包 / Odoo data XML `noupdate` | 手写迁移 804 行（C8 待补） |
| 破坏性变更 | D365 兼容性检查器 / SAP ATC | 无（P2 建议） |

**反例**：Dataverse 多层 solution layering（卸载/依赖排障极复杂）——我们应做**单层声明包 + 显式覆盖白名单**。

### 2.5 UI 与报表派生

- 派生度最高：Power Apps model-driven（表定义直接生成表单/视图）、ServiceNow（dictionary → form/list/report）、金蝶苍穹（同一模型供 PC/移动/手持，账表由模型派生）。
- 中等：Appian、Foundry Workshop、Mendix/OutSystems（页面手搭 + 模板）。
- 低：Odoo（视图 XML 需手写）、Retool（全手写）。
- 共性：**派生结果都允许显式覆盖，且显式优先**。→ C9 的「detail 可派生 + 显式覆盖」与头部一致。

### 2.6 公开局限（选摘）

- SAP：扩展等级 D（noAPI）升级不稳定，clean core 约束强。
- D365：多个扩展包对同一方法的 CoC 执行顺序不确定；overlayering 已被禁止。
- Dataverse：单表 150 条业务规则上限；层叠依赖删除困难。
- Salesforce：Governor 限制；自动化（Flow/Trigger）依赖蔓延后难排查。
- ServiceNow：Update Set 记录级冲突；scope 不一致直接阻断。
- Mendix/OutSystems：microflow 膨胀 = 「画出来的 Java」。
- Camunda/Flowable：BPMN 不适合表达业务规则（官方建议改用 DMN）。
- 金蝶/明道/简道云：复杂逻辑仍需插件/代码块，且有超时、批量、行数上限。

---

## 3. 对 C1–C10 的逐项裁决

| 能力 | 外部依据 | 裁决 | 修订建议 |
|---|---|---|---|
| C1 声明闸门 | Odoo ParseError、Salesforce 部署编译、苍穹发布校验、Power Platform 依赖校验 | **采纳并加强** | 增加 **引用完整性**（object_id / field_id / pool / guard / primitive 悬空即 `ERROR`）；分级 `ERROR`/`WARN`（存量白名单） |
| C2 doc_flow 池 | 无同类产品（SAP/Oracle 的 flow 是应用层） | **保留并声明化** | 这是差异化能力；但必须 YAML 声明 + 启动期汇总，否则优势退化为负债 |
| C3 单据管线 | 苍穹「模型+插件」、D365「元数据+类型化扩展」 | **采纳** | 管线为 L2，领域只留 4 个类型化钩子（与 D365 扩展类同构） |
| C4 正向过账原语 | SAP determination/action 声明 + 实现；DMN 副作用外置 | **采纳** | 原语注册表 fail-closed；过账 entry 生成可回放 |
| C5 守卫泛化 + 原子 | NetSuite SuiteFlow guards、Camunda/DMN、Foundry action types、task.yaml 既有 fail-closed | **采纳并收窄** | 增补：规则表达式**禁止写操作**；原子只读 + explain 可回放；写入口统一走 action |
| C6 states 契约 | 苍穹状态+操作绑定、SuiteFlow | **采纳** | 保留现有 S1 校验，补形态校验（并入 C0） |
| C7 document profile | Salesforce 元数据即契约、D365 元数据为真源 | **采纳** | 12 字段全部登记消费方（并入 C1 的消费者表） |
| C8 seeds | Salesforce CMDT 随包、Odoo `noupdate`、苍穹/用友「单一发布单元」 | **采纳并升级** | P2 引入「声明包」：元数据 + 种子 + 脚本同包，依赖闭包校验；**不做**多层 layering |
| C9 UI 派生 | Power Apps/ServiceNow/苍穹 派生 + 显式覆盖 | **采纳** | 显式覆盖优先，与头部一致 |
| C10 报表复用 | ServiceNow dictionary、苍穹账表派生 | **采纳** | 先复用 `InventoryAgingService`，再谈声明式报表 |

---

## 4. 研究带来的 3 条新增建议（已回写 spec）

1. **S1 引用完整性（C1 增强）**：不只校验「未知键」，还要校验「键值指向的对象/字段/池/守卫/原语是否存在」。依据：Odoo、Power Platform、用友。
2. **S2 规则纯净性（C5 增强）**：`validation / constraint` 表达式禁止 I/O 与写操作；`exists` / `edge_consumed` 定位为受控只读原子（白名单 + 租户隔离 + explain）；写操作只能走 action 或单据管线。依据：DMN FEEL 零 I/O、Foundry action types。
3. **S3 单一发布单元（C8 增强）**：元数据 + 种子 + 脚本同包发布，依赖闭包校验；明确拒绝 Dataverse 式多层 layering。依据：Salesforce unlocked package、苍穹安装包须带基础应用、用友制品盘。

---

## 5. 明确不照搬的 6 条（反例清单）

| # | 反例 | 原因 |
|---|---|---|
| 1 | Dataverse 多层 solution layering | 叠加导致卸载与依赖排障极复杂；单层包 + 覆盖白名单更可控 |
| 2 | 无类型内嵌脚本（Groovy / Server Action / Flow / Update Set） | 不可单测、不可静态检查、不可解释；应改为类型化扩展点 |
| 3 | 记录级部署单元（Update Set） | 粒度太细，并发即冲突；文件级 diff + 整包更稳 |
| 4 | microflow / 画布式逻辑沉淀 | 一大就变成「画出来的 Java」；守卫优先原子/表达式 |
| 5 | 用 BPMN 表达业务规则 | Flowable 官方都建议改用 DMN；流程与决策应分离 |
| 6 | 「复制应用即发布」 | 无 schema 版本与迁移脚本，跨环境升级必冲突 |

---

## 6. 与既有文档的关系

| 文档 | 关系 |
|---|---|
| `spec-platform-modeling-capability-2026-11-21.md` | 本研究的直接消费者（C1–C10 + S1–S3） |
| `analysis-head-product-model-comparison.md` | 对象模型（ORM/字段/关系）层面的对比；本文件补「平台能力」层 |
| `spec-metadata-driven-backend-research.md` | 早期元数据后端调研；本文件给出更新的一手来源 |
| `spec-platform-metadata-behavior-capabilities-2026-11-18.md` | seeds 契约上游；本文件补「单一发布单元」的外部依据 |
| `spec-rule-model-business-consolidation-2026-11-20.md` | 规则原子上游；本文件补「规则纯净性」的外部依据 |

---

## 7. 来源索引

### 7.1 欧美 ERP / CRM

- SAP RAP：https://help.sap.com/docs/abap-cloud/abap-rap/abap-restful-application-programming-model ；BDEF 说明：https://www.sapewmhelp.com/question/behaviour-definition-in-sap-rap/ ；Clean Core/Released API：https://abap2ui5.github.io/insights/33-when-the-api-is-not-released/
- Oracle Application Composer：https://docs.oracle.com/cd/G12028_01/trans/F97243-01/configuring-applications-using-application-composer.pdf
- D365 扩展：https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/dev-itpro/extensibility/extensibility-home-page ；模型/包：https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/dev-itpro/dev-tools/models ；CoC：https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/dev-itpro/extensibility/method-wrapping-coc
- Dataverse 业务规则：https://learn.microsoft.com/en-us/power-apps/maker/data-platform/data-platform-create-business-rule ；解决方案打包：https://learn.microsoft.com/en-us/power-platform/alm/solution-packager-tool ；依赖删除：https://learn.microsoft.com/en-us/power-platform/alm/removing-dependencies
- Salesforce：ValidationRule https://developer.salesforce.com/docs/atlas.en-us.api_meta.meta/api_meta/meta_validationformulas.htm ；CMDT https://developer.salesforce.com/docs/atlas.en-us.api_meta.meta/api_meta/meta_custommetadata.htm ；Governor Limits https://developer.salesforce.com/docs/atlas.en-us.apexcode.meta/apexcode/apex_gov_limits.htm
- NetSuite：SuiteFlow http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/chapter_4068260113.html ；SDF/Bundler http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/chapter_N3364150.html ；治理 http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/chapter_N3917921.html
- Odoo：视图 https://www.odoo.com/documentation/18.0/developer/reference/user_interface/view_records.html ；数据文件/noupdate https://www.odoo.com/documentation/18.0/developer/reference/backend/data.html ；Actions https://www.odoo.com/documentation/18.0/developer/reference/backend/actions.html ；ParseError 案例 https://www.odoo.com/sl_SI/forum/pomoc-1/module-upgrade-fails-with-parseerror-in-xml-300065

### 7.2 工作流 / 低代码 / 本体

- ServiceNow：部署/Update Set https://www.servicenow.com/docs/fr-FR/bundle/yokohama-application-development/page/build/professional-developer-guide/concept/deploy-your-app.html ；scope 阻断 commit https://support.servicenow.com/kb?id=kb_article_view&sysparm_article=KB0743551 ；Business Rules SDK https://servicenow.github.io/sdk/4.7.1/guides/business-rule-guide ；ACL 执行顺序讨论 https://www.servicenow.com/community/platform-privacy-security-forum/clarification-on-acl-and-security-data-filter-execution-order/td-p/3574934
- Camunda：FEEL 表达式 https://docs.camunda.io/docs/8.9/components/concepts/expressions/ ；DMN https://docs.camunda.io/docs/8.8/components/modeler/dmn/
- Flowable：Business Rule Task vs DMN https://documentation.flowable.com/latest/reactmodel/bpmn/reference/business-rule-task
- Mendix：Microflow https://docs.mendix.com/refguide/microflow/ ；Event Handlers https://docs.mendix.com/refguide7/event-handlers/
- Palantir Foundry：Ontology https://www.palantir.com/docs/foundry/ontology/overview ；Ontology SDK（仅读时强制）https://www.palantir.com/docs/foundry/ontology-sdk ；Functions https://www.palantir.com/docs/zh/foundry/functions/foo-getting-started
- Power Platform 治理：https://learn.microsoft.com/en-us/power-platform/admin/governance-considerations
- Retool：Workflow limits https://docs.retool.com/4.34/workflows/concepts/limits ；code-executor 限额 https://docs.retool.com/4.34/self-hosted/self-managed/guides/configure-code-executor-limits

### 7.3 中国厂商

- 金蝶苍穹 KDDM：https://m.kingdee.com/products/cosmic_development_services.html ；单据状态 https://help.open.kingdee.com/dokuwiki/doku.php?id=%E5%8D%95%E6%8D%AE%E7%8A%B6%E6%80%81 ；发布校验插件 https://vip.kingdee.com/article/901423041736367104 ；反写插件 https://club.kdcloud.com/knowledge/407846501101321728 ；安装包 https://appmarket.kingdee.com/index/document/index/668807461042561024 ；预置配置包 https://vip.kingdee.com/knowledge/specialDetail/498499310078866688
- 金蝶云星空 BOS：https://help.open.kingdee.com/dokuwiki/doku.php?id=bos%E5%B9%B3%E5%8F%B0
- 用友 YonBIP 对象建模：https://c2.yonyoucloud.com/iuap-hc-client/ucf-wh/client/index.html#/detail/YYGJSJBCZ1 ；MDF：https://bip-pre.yonyoucloud.com/iuap-yonbuilder-designer/ucf-wh/docs-mdf/mdf/index.html#/introduce/01-mdf-framework-introduce ；YonBuilder：https://www.yonyou.com/developer/developer/ ；迁移规范：https://c2.yonyoucloud.com/iuap-hc-client/ucf-wh/client/index.html#/detail/KKGF1
- 浪潮 UBML：https://gitee.com/ubml/ubml-standard/blob/master/docs/design/overview.md ；inBuilder：https://haiyue.inspur.com/ecloud/cp/gs_igix/gs_cloudcp/lcinbuilderddmpt/index.html
- 明道云：代码块 https://help.mingdao.com/workflow/node-code-block/ ；数字限制 https://help.mingdao.com/faq/numbers/ ；业务规则 https://help.mingdao.com/worksheet/business-rule/
- 简道云：数据流上限 https://hc.jiandaoyun.com/doc/11240
- 宜搭：https://www.aliyun.com/product/yida ；表单校验 https://help.dingtalk.io/zh/yida/form/snftao
- 泛微 e-builder：https://www.weaver.com.cn/subpage/aboutus/news/news-detail.html?id=29276 ；复杂逻辑与脚本 https://www.weaver.com.cn/subpage/aboutus/news/news-detail.html?id=29205
- 致远 CAP：http://open.seeyon.com/book/cap/capying-yong-ping-tai.html
- 轻流：https://help-center.qingflow.com/docs/outline/zlszfuc8m3/

---

## 8. CHANGELOG

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.0 | 2026-11-21 | 初稿：22 平台 × 6 维对照、C1–C10 裁决、S1–S3 建议、6 条反例 |
