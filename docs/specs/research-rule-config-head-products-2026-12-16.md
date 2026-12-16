# 领域规则配置头部产品研究（聚焦规则生命周期与执行治理）

> 日期：2026-12-16｜类型：竞品 / 行业对标研究
> 关联：`spec-domain-rule-config-completion-2026-12-15.md`（一期 B0–B7）、`spec-domain-rule-config-completion-p2-2026-12-15.md`（二期 B8–B13，含二次 SSOT 审视）、`research-platform-modeling-head-products-2026-11-21.md`、`research-yaml-config-boundary.md`
> 方法：先复盘最近三轮规则相关分析与优化的一手数据，再对照头部产品的官方文档/博客（Salesforce、ServiceNow、SAP、Microsoft、Workday、Odoo、用友、金蝶、Camunda），最后落到我方定位与三期建议。所有外部结论附来源，无法证实的标注「未证实」。

---

## 0. 结论摘要

1. **三轮做的是同一件事的三个阶段：从「声明一致」→「SSOT 止血」→「覆盖度与门禁补盲」。** 方向与头部产品一致：把规则当元数据制品（Salesforce Metadata Types、金蝶 KDDM、用友统一元数据），用加载/发布期 fail-closed 门禁守住一致性。这块我们已经接近头部做法的"形"。
2. **真正的差距不在规则类型数量，而在「规则执行内核 + 生命周期治理」。** 头部产品的规则是**独立可寻址、可版本化、可测试、可传输、可审计、可生效期管理**的资产（Salesforce ValidationRule/Flow、SAP BRF+ function+transport、Workday Condition Rule、DMN decision table）；我们目前规则内嵌在对象 YAML 的 `rules`/`transitions`/`approval` 中，既没有规则级 ID/版本，也没有变更审计、生效期、模拟与影响分析。
3. **最大的结构性风险是"声明一套、执行一套"。** 二次 SSOT 审视的全量 `platform_check --all` 暴露 1032 个问题（ERROR 386），其中 `table_const` 221、`raw_sql` 79、`raw_write` 12 都是服务层绕过声明层的硬编码/裸写。头部产品用统一运行时（Flow runtime / GlideRecord business rule / BRF+ / BPF）从机制上收口；我们必须把"规则运行时单点化 + 旁路检测"作为三期 P0，否则覆盖度再高也只是"文档覆盖率"。
4. **头部产品已经把"配置变更"当生产发布来治理：预检（validate-only）→ 质量门（quality gates）→ 传输/部署 → 回滚。** Salesforce 的 validate-only/quick deploy/DevOps Center 自动触发 Apex/Flow/Code Analyzer 测试；SAP 的传输请求 + BRF+ package；ServiceNow 从 Update Sets 迁到 Git/now-sdk，并明确"实例上就地修复会被下次 Git 部署覆盖"。我们已有迁移 `verify/rollback` 与全新库验证，还缺配置级 diff/影响面分析、发布审批与存量/新建库等价性检验。
5. **扩展性要走"分层 clean core"，而不是让租户改核心。** 用友的四类扩展（数据/页面/业务规则/API）、金蝶"允许流程配置可修改"的元数据开关、SAP Clean Core 分层、ServiceNow scoped app 接管全局记录的合并风险，共同指向：L1 参数 → L2 扩展（自定义字段/规则/审批节点）→ L3 受控插件；每层允许覆盖什么、如何审计与合并，必须在规则模型里先定义。
6. **AI 不会取代规则引擎，反而放大声明式规则的价值。** Odoo 20 官方明确 AI server action「不自动强制业务规则，必须自带校验」；Camunda 主张用确定性 DMN 决策表 + 显式升级 + 全量审计来治理智能体。我们的 YAML 规则天然是 AI 执行动作的 guardrail。三期可做的是"AI 提变更建议（diff + 影响分析 + 审批）→ 人审批 → 门禁发布"，而不是让 AI 直接改规则。
7. **建议三期聚焦 4 件事**：① 规则执行旁路治理（存量分域清零 + 新增阻断）；② 规则编目与变更治理（规则 ID/版本/diff/审计/生效期/发布门禁）；③ 规则测试矩阵与模拟（YAML→用例自动生成、dry-run、影响面）；④ 租户扩展分层与规则设计器。决策表/条件规则复用与 AI 受控作为 P2。

---

## 1. 最近三轮规则分析与优化复盘

### 1.1 三轮对照

| 轮次 | 载体 | 范围与方法 | 关键动作 | 暴露的问题本质 |
|---|---|---|---|---|
| 一期（B0–B7） | `spec-domain-rule-config-completion-2026-12-15.md` | 527 schema 全量扫描 + 4 门禁基线（`lint_metamodel --all` / `platform_check` 5 项 / `declaration_gate` / 临时库 `bo_completeness`） | 将已声明配置的一致性补齐到门禁全绿（状态字段策略初版、PII 声明、taxonomy/单据/取号残余清理、种子与迁移） | **声明漂移**：YAML 声明与能力矩阵/门禁口径不一致；门禁覆盖不到的地方长期基线豁免 |
| 二次 SSOT 审视（B8a） | 同上 §1.1 | 元数据模型驱动二次审视：`platform_check --all`（1032 问题，ERROR 386/WARN 646）+ 22 项 SSOT 棘轮/边界守卫 + 生成物一致性 + 元数据完整性 | 删除 `retail_return_service` 本地 `TRANSITIONS`、自拼 IN 改 `in_clause`、`_mark_voided` 走 `apply_state`；修 `case`/`payslip` loader `[S1]`、`shipment` org_scope、终态出边；生成物漂移延后到 B13 | **服务层绕开元数据**：`table_const` 221、`raw_sql` 79、`raw_write` 12；棘轮只能防新增，不能清存量；配置与执行两套逻辑 |
| 二期（B8–B13） | `spec-domain-rule-config-completion-p2-2026-12-15.md` | 覆盖度（字段策略 72/72、taxonomy 清零、单据画像、取号单源、逆向/审批/删除/校验/动作 reason）+ 6 类门禁盲区守卫 + 全新库 v580–v584 验证 | B8 状态策略覆盖；B9 行级 transitions/主数据 status_enum/`process_instance` 重分类；B10 14 单据画像 + 14 schema 顶层 `states` 修 S1；B11 `document.numbering` 单源；B12 `deletion_policy`/审批/trigger/reason/`doc_effect`；B13 13 守卫测试 + `v584` 种子收口 + `v582` 正则修复 + `bo_completeness` chain org_scope 修复 + matrix 按 tracked 重生成 | **门禁盲区 + 初始化链路缺口**：静态声明补齐后，仍存在"规则声明了但没人强制""全新库种子不全""迁移校验误判"；且规则仍无版本/审计/生效期/模拟 |

### 1.2 当前规则资产盘点（按 `meta/schemas/*.yaml` 扫描，2026-12-16）

| 维度 | 数据 |
|---|---|
| 对象声明 | 540 个 YAML（527 个含 `semantics`，其余 13 个为并行 WIP/无分类） |
| 分类分布 | `business_document` 78、`business_object` 69、`business_document_line` 66、`transactional` 31、`master_data` 17、`configuration` 7 等 |
| 状态机/策略 | `state_field_policies` 72；`states` 84；顶层 `transitions` 125；`rules[type=state_transition]` 468 条 |
| 单据画像 | `document` 105（`state_field` 99、`business_date_field` 46、`number_field` 37、`numbering` 31、`line_object` 28、`document_type_field` 4） |
| 取号 | 顶层 `numbering` 13 + `document.numbering` 31（B11 后单源） |
| 校验/审批/删除 | 顶层 `validations` 1；`rules[type=validation]` 10；`approval` 27；`deletion_policy` 417；`doc_effect` 17；`actions` 80 个对象 |

**判断**：声明层"有"已经不缺，缺的是**规则作为一等资产的可治理性**（编目、版本、执行、审计、测试、生效期）。

---

## 2. 进一步分析：从三轮经验抽出的 7 条结构性洞察

1. **"覆盖度门禁"解决的是完备性，"执行单点"才解决一致性。** 一期/二期把声明补齐到门禁全绿，但二次审视证明服务层可以自己拼 SQL、自己写 status、自己维护 TRANSITIONS 表。头部产品不靠"每个域自觉调用规则"，而是把入口收口（Flow runtime、GlideRecord business rule、BRF+、BPF）。→ 三期应把规则执行入口单点化，并把 `table_const/raw_sql/raw_write` 从"存量债"变成"新增即阻断"的架构约束。
2. **规则应该是独立实体，而非对象 YAML 的附属段落。** 头部产品每条规则可单独检索/测试/部署/审计：Salesforce 的 `ValidationRule`/`Flow` 是独立 Metadata Type；SAP BRF+ 是独立 function，放在 package 里走 transport；Workday 的 Condition Rule 建一次可被多流程复用；DMN 决策表可版本化独立部署。我们的 `rules` 内嵌对象，导致同一条规则无法被引用、复用、追踪变更历史。
3. **失败要 fail-closed，且分 error/warning 分级。** 头部共性：Odoo 未知字段 `ParseError`、Salesforce 部署期编译公式、ServiceNow scope 不匹配阻断 commit、Camunda 网关无命中产生 incident、金蝶发布校验分 error/warning。我们的 `loader S1`、`lint_metamodel`、`declaration_gate` 已同向，但发布/迁移/种子链的 fail-closed 仍靠测试兜底（v584 才补齐）。
4. **配置变更 = 生产发布，必须有预检、门禁、回滚。** Salesforce validate-only + quick deploy + DevOps Center quality gates；SAP 传输请求/BRF+ package；ServiceNow 从 Update Set 到 Git 后，明确"在实例上就地修复会被下一次部署覆盖，必须回开发实例修正再提交"。我们已有迁移 `verify/rollback`、`platform_check`、`fresh DB` 验证，但缺少**规则级 diff、影响面（blast radius）、发布审批号、前后向兼容检查**。
5. **"全新库可重建"与"存量库可升级"是同一枚硬币的两面。** v584 的 20 权限 + 4 菜单种子收口、v582 的校验误判修复说明：初始化与迁移链也是规则交付的一部分。头部产品的配置传输/种子机制（SAP transport、Salesforce metadata deploy、Workday configure）均把"新环境可重建"作为一等能力。下一步应增加"fresh vs upgraded 等价性"检查。
6. **扩展性必须分层，且每层明确"能不能覆盖核心规则"。** 用友四类扩展、金蝶实体元数据开关"允许流程配置可修改"、SAP Clean Core 分层、ServiceNow scoped app 接管全局记录后的升级跳过/合并风险，都在处理同一个问题：客户差异不能侵蚀核心 SSOT。我们的多租户与并行 WIP 已出现"脏文件/未跟踪 schema 侵蚀生成物"的苗头（B8a/B13 均需刻意过滤 WIP），若不先定义租户覆盖边界，未来会更严重。
7. **AI 是规则引擎的消费者，不是替代品。** Odoo 20 明言 AI server action 不自动强制业务规则；Camunda 用 DMN 做确定性决策、用 BPMN 错误事件捕获 AI 歧义、用审计记录每次动作。→ 我们的规则资产应作为未来 AI 执行的护栏与解释来源；AI 只能产出"规则变更提案"，经门禁与人工审批后生效。

---

## 3. 头部产品研究

### 3.1 对标框架（7 维）

| 维度 | 关注点 |
|---|---|
| ① 元数据载体 | 对象/字段/规则是代码、YAML/XML、还是数据库记录？单一真源在哪？ |
| ② 规则表达力 | 校验、状态机、审批/路由、取号、字段锁定、删除策略、权限/租户、决策表 |
| ③ 执行与确定性 | 何时执行（加载/保存/提交/异步）、顺序与事务、幂等、是否可绕过 |
| ④ 生命周期治理 | 版本、diff、传输/部署、环境隔离、审批、回滚、生效期、审计 |
| ⑤ 扩展模型 | 无代码/低代码/代码分层；点扩展 vs fork/overlay；clean core 边界 |
| ⑥ 验证与测试 | validate-only、自动测试、质量门、模拟/dry-run、回归 |
| ⑦ 可观测与 AI 治理 | 审计证据、可解释、AI 受控接入 |

### 3.2 产品要点卡

#### Salesforce（元数据即制品的标杆）
- 载体：200+ Metadata Types（CustomObject、ValidationRule、Flow、PermissionSet、Profile、Layout 等），均可 deploy/retrieve/版本化。
- 治理：source-driven（SFDX）+ Metadata API 部署最佳实践（validate-only 预演、quick deploy）；DevOps Center 在流水线内建 quality gates，可自动触发 Apex/Flow/Code Analyzer 测试套件。
- 借鉴：配置即代码 + 预检 + 流水线质量门；规则独立可寻址；权限/字段级安全与配置同源。
- 局限：自动化（Flow）易蔓延；Governor 限制；配置复杂度靠架构纪律约束。

#### ServiceNow（记录式配置 → 源码化迁移）
- 载体：表/字段/业务规则/UI Policy/ACL/Flow Designer；配置以记录形式存 DB。
- 治理：正从 Update Sets 迁向 now-sdk（`.now.ts` 定义表/业务规则/ACL/Flow）+ Git；官方指南强调：接管全局记录后成为 customer-owned，升级会跳过并需人工解决；**若在实例上就地解决合并，下次 Git 部署会回退**，必须回开发实例修正再提交。
- 借鉴：配置分叉的代价与处置流程（禁止实例就地修复）；scope 隔离；测试与部署一体化。
- 局限：记录级合并冲突、客户端 UI Policy 可被绕过。

#### SAP S/4HANA + BTP（Clean Core + 决策规则传输）
- 载体：配置（Customizing/IMG）与扩展分离；核心规则经 BRF+ Decision Table/Function 表达并挂在 package 上走传输请求（transport）。
- 治理：Clean Core 分层（核心未修改 / 关键用户扩展 / 旁路 BTP 扩展）；流程侧采用 Flexible Workflow（应用内审批）+ SAP Build Process Automation（跨系统编排）混合。
- 反模式警示：不要在审批流里镜像组织架构；应锚定角色/阈值/例外，用 BRF+ 做动态决策，并在实施前做审计模拟。
- 借鉴：规则作为可传输对象；"确定性决策 + 配置分层"；审批规则参数化而非人员化。

#### Microsoft Dynamics 365 F&O + Power Platform（工作流 + 事件 + 统一治理）
- 载体：标准工作流（审批）+ Power Automate 连接业务事件（Workflow 事件按启动/完成等分类）；扩展走 extension 而非 overlayering。
- 治理：Power Platform 管理环境、强制策略、Dataverse 审计日志、Purview 敏感度标签与留存策略。
- 借鉴：业务事件作为规则触发总线；环境级策略 + 数据合规纵深（分类/标签/审计）。
- 局限：规则逻辑跨 X++/Power Automate/标准工作流，需额外治理避免碎片化。

#### Workday（流程即配置，条件规则可复用）
- 载体：Business Process Framework 配置审批/路由；Condition Rule 可复用，含 Entry Conditions、Validation Conditions、While Running Conditions（仅审批链）。
- 治理：配置而非定制；条件规则沉淀在业务对象上下文，可被多流程复用；安全组与审计内建。
- 借鉴：审批/路由规则抽成可复用条件规则（对应我们的 DMN/条件规则方向）；条件在步骤级明确"进入/校验/进行中"三种语义；校验条件只在 Initiation/Action 步骤生效。
- 局限：流程外复杂业务规则仍需计算字段/扩展配合。

#### Odoo（开源，灵活但规则分散）
- 载体：Python 模型约束/服务动作 + 自动化规则；规则往往落在代码与数据中。
- 治理：开源模块生态；数据 XML `noupdate` 做种子；Odoo 20 官方明确 AI server action **不自动强制业务规则/合法性检查**，必须由脚本自带校验与保护。
- 借鉴（反证）：规则不被平台强制就容易被绕过；AI 自动化更需要声明式 guardrail。

#### 用友 BIP / YonBuilder（国内元数据驱动 + 扩展体系）
- 载体：统一元数据规范、多租户模型驱动；业务对象层面定义编码规则、业务流、打印、交易类型、唯一性校验；低代码可视化建模。
- 扩展：原厂应用支持数据扩展、页面扩展、业务规则扩展（不改核心）。
- 借鉴：对象级规则开关齐全（编码/唯一性/交易类型）；扩展四分层清晰；多租户从建模层内建。
- 局限：平台学习成本高；公开治理细节有限（部分未证实）。

#### 金蝶云苍穹（KDDM 动态领域模型）
- 载体：以元数据描述业务对象、布局、规则、流程；模型资产化（可视化、可治理、可复用）。
- 规则配置：界面规则、业务规则、操作校验规则；流程遵循 BPMN 2.0，做流程建模/运行/监控全生命周期。
- 治理细节：实体元数据字段功能控制中提供「允许流程配置可修改」开关，关闭时工作流里该字段锁定不可改（与我们 `field_policies`/`state_field_policies` 同构）。
- 借鉴：规则与字段可编辑性的元数据开关；发布期校验分级；模型资产治理表述。
- 局限：复杂逻辑仍需插件；规则可治理粒度取决于元数据覆盖。

#### Camunda 8 / DMN（规则/决策治理的专业参照）
- 载体：BPMN 流程 + DMN 决策表（FEEL 无副作用），XML 进 Git。
- 治理：Governance 作为平台属性——流程编排、AI 代理行为、每次动作审计三位一体；用确定性决策表判断是否需要 AI、用错误/边界事件捕获歧义、任务由确定性工作流定义。
- 借鉴：决策表作为独立可版本化规则资产；"确定性规则优先、AI 在护栏内"的架构。

### 3.3 对标矩阵（◎强 ○中 △弱 / —不适用）

| 能力 | Salesforce | ServiceNow | SAP | D365 | Workday | Odoo | 用友BIP | 金蝶苍穹 | Camunda | 我方现状 |
|---|---|---|---|---|---|---|---|---|---|---|
| 元数据单一真源 | ◎ | ○ | ○（配置+扩展双轨） | ○ | ◎ | ○（代码模型） | ◎ | ◎ | ○（XML） | ◎ YAML SSOT（声明层） |
| 声明式校验规则 | ◎ | ○ | ○（BRF+） | ○ | ◎ | △（Python） | ○ | ◎ | ◎ DMN | ○ 仅 10 条 `rules.validation`，主要靠服务 |
| 状态机/生命周期 | ○（Record Type/Flow） | ○ | ○（Flexible Workflow） | ○ | ○（BPF） | △ | ○ | ○（BPMN） | ◎ BPMN | ○ 468 条规则 + `states`/`transitions` 声明 |
| 审批/条件规则复用 | ○（Flow/Approval） | ○ | ◎（BRF+） | ○ | ◎（Condition Rule） | △ | ○ | ○ | ◎（DMN） | ○ 27 对象 `approval`，但未抽成可复用条件规则 |
| 编号/取号单源 | ○ | ○ | ◎ | ○ | ◎ | ○ | ◎ | ◎ | — | ◎ B11 已迁入 `document.numbering` |
| 字段/状态级锁定 | ◎（FLS/校验） | ○（ACL/UI Policy） | ○ | ○ | ○ | ○ | ○ | ◎（元数据开关） | — | ◎ 72 对象 `state_field_policies` |
| 删除/引用策略 | ○（主从/级联） | ○（引用） | ○ | ○ | ○ | ○ | ○ | ○ | — | ◎ 417 对象 `deletion_policy` |
| 权限/租户隔离 | ◎ | ◎ | ◎ | ◎ | ◎ | ○ | ◎ | ◎ | ○ | ○ 权限/租户已有，行级数据权限未做 |
| 规则版本/diff/审计 | ◎（Metadata API/Git） | ○（Git/now-sdk 迁移中） | ◎（transport/BRF+ package） | ◎（模型/解决方案） | ◎（配置历史） | ○（Git） | ○（制品盘） | ◎（部署包） | ◎（Git+版本） | △ 仅 Git 历史，无规则级 ID/版本/审计 |
| 环境部署/回滚 | ◎ | ◎ | ◎ | ◎ | ◎ | ○ | ○ | ◎ | ○ | ○ 迁移 verify/rollback + fresh DB 验证；缺配置级 diff/审批 |
| 预检/质量门/测试左移 | ◎ | ○ | ◎（ATC/传输） | ◎（兼容性检查） | ◎ | △ | ○ | ◎（发布校验） | ○ | ○ 门禁+13 守卫+100 回归；缺规则级测试自动生成/模拟 |
| 全新环境可重建 | ◎ | ◎ | ◎ | ◎ | ◎ | ○ | ○ | ◎ | ○ | ◎ B13 fresh DB 0 ERROR（v580–v584） |
| 规则变更生效期/灰度 | ○（Flow 版本） | △ | ○（传输批次） | ○ | ◎（生效日期） | △ | ○ | ○ | ○ | △ 缺 |
| 影响面分析/dry-run | ○（依赖/预检） | △ | ○（审计模拟） | ○ | ○ | △ | — | 未证实 | ○（决策表测试） | △ 缺 |
| 扩展分层（不改核心） | ○（解锁包/扩展点） | ○（scoped） | ◎（Clean Core） | ◎（extension） | ◎（配置优先） | ○ | ◎（四类扩展） | ◎（KDDM 扩展） | ○ | △ 未定义租户覆盖边界 |
| 可视化规则/流程设计器 | ◎ | ◎ | ◎ | ◎ | ◎ | ○ | ◎ | ◎ | ◎ | △ 仅 YAML + 通用页面 |
| AI 在规则护栏内执行 | ○（Agentforce/Shield） | ○ | ○（Joule/BTP） | ○ | ○ | △（明确不强制） | ○ | 未证实 | ◎（DMN+guardrails） | — 尚未接入 |

---

## 4. 我方定位与差距分级

**已具备且可称为长板（不弱于同规模自研平台）**：
- 声明层覆盖面与一致性：540 YAML 全量加载 0 错误、`lint_metamodel --all` 0 violation、`platform_check` ERROR 0、`declaration_gate` 0/0。
- 规则种类齐全：状态机/字段策略/单据画像/取号/审批/删除/校验/动作 reason/doc_effect/权限菜单声明。
- 门禁与防回归：6 类盲区守卫（含 synthetic 反向失败验证）+ 全新库自动迁移验证（v580–v584）+ 生成物按 tracked schema 重建。
- 这些与 Salesforce 的"Metadata + 门禁"、金蝶的"发布期校验分级"、用友的"对象级规则开关"同向，且我们的文档化/可测试程度在自研平台中偏上。

**差距分级**：
- **P0（不补就会被"门禁全绿"误导）**
  1. 规则执行旁路：`table_const` 221 / `raw_sql` 79 / `raw_write` 12（ERROR 386 的主体），先做 top 域（retail_return/retail_transaction/employee_lifecycle_support/benefit_plan 等），新增即阻断。
  2. 规则资产编目与变更治理：规则 ID/归属/版本/diff/审计/生效期；发布门禁加入 fresh vs upgrade 等价性与影响面清单。
- **P1（决定规则能否规模化维护）**
  3. 规则测试矩阵自动生成（正/反/边界/绕过/租户/审批路径），接入 `test.py`。
  4. 规则模拟器（给定对象+动作+用户+租户 → 输出命中校验、状态迁移、审批路径、取号、字段锁定、删除限制）。
  5. 租户扩展分层：L1 参数 / L2 自定义字段与规则 / L3 插件；租户覆盖的审计与合并策略。
- **P2（体验与差异化）**
  6. 条件规则/决策表复用（Workday Condition Rule、DMN 思路），先把审批路由与校验条件抽成可复用规则。
  7. 可视化规则/审批设计器 + 自然语言转规则草案（必须走门禁与人工审批）。
  8. AI 受控接入：规则解释、变更提案（diff + 影响面）、运行时审计证据。

---

## 5. 三期候选路线（供 spec 立项参考）

| 优先级 | 工作项 | 内容 | 出口条件（建议） |
|---|---|---|---|
| P0-1 | 规则执行收口 | 规则运行时单点入口（状态迁移/校验/编号/字段锁定/删除）；服务层旁路检测（`table_const`/`raw_sql`/`raw_write` 新增阻断）；存量按域清零或登记到期豁免 | 常规 `platform_check` 仍 ERROR 0；全量 `--all` 中三类错误递减并冻结新增；不新增基线豁免 |
| P0-2 | 规则编目与变更治理 | 规则唯一 ID/负责人；配置 diff 与影响面报告（引用对象/种子/服务/测试/迁移）；发布门禁补"fresh vs upgrade 等价"；变更记录可查询 | 任一 schema 改动可输出影响面清单；发布前必过等价性门；回滚路径可演练 |
| P1-1 | 规则测试自动矩阵 | 由 YAML 生成正向/反向/边界/绕过用例，按域分批接入 `test.py`；同步治理慢用例 duration baseline | 新增/修改规则自动有对应失败用例；`--failed` 串行可复现 |
| P1-2 | 规则模拟/dry-run | 输入对象+动作+用户+租户，输出规则命中与决策解释（复用服务层真实解释器，非另写一套） | 模拟结果与实际执行一致；可用于审批前预演与排障 |
| P1-3 | 租户扩展分层 | 定义 L1/L2/L3 边界，明确哪些规则允许租户覆盖、如何审计/合并/回滚 | 租户覆盖不修改核心 YAML；升级不丢失租户扩展 |
| P2-1 | 条件规则/决策表 | 审批候选、校验触发、路由条件可复用；必要时引入决策表结构 | 重复条件收敛，审批/校验声明更短且可测试 |
| P2-2 | 设计器与 AI 提案 | 可视化规则/审批编辑；AI 仅产出规则 diff 草案 + 影响面，经门禁与审批发布 | AI 不直接改生效规则；所有提案可追溯、可回滚 |

---

## 6. 反模式清单（来自头部实践与我们的三轮教训）

1. **禁止"实例/主分支就地修复"**：ServiceNow 明确会覆盖/回退；我们的对应纪律是修复必须走源码 + 迁移 + 门禁，不在库上手工改后当完成（"脚本报已清理"必须查 DB 验证）。
2. **禁止声明与执行两套逻辑**：B8a 的 `retail_return_service` 本地 `TRANSITIONS` 就是反例；新增规则必须先确认运行时真的消费。
3. **禁止在审批流里硬编码人员/组织架构镜像**：用角色/阈值/例外 + 动态决策（SAP 反模式）。
4. **禁止为过门禁新增豁免**：三期延续"基线只减不增"；`task.yaml` 并行 WIP 等脏文件不得混入提交。
5. **禁止放任规则表达式带副作用**：DMN 的价值在零 I/O；我们的规则若含写操作，必须移到服务/动作层。
6. **禁止让 AI 绕过规则**：Odoo 20 的反面教材；AI 执行动作前必须过确定性规则与权限，且留审计证据。

---

## 7. 来源

**内部文档**
- [Spec：领域层规则配置补齐（一期）](file:///d:/filework/excel-to-diagram/docs/specs/spec-domain-rule-config-completion-2026-12-15.md)
- [Spec：领域层规则配置补齐二期（含二次 SSOT 审视 §1.1）](file:///d:/filework/excel-to-diagram/docs/specs/spec-domain-rule-config-completion-p2-2026-12-15.md)
- [业务建模平台头部产品研究（2026-11-21）](file:///d:/filework/excel-to-diagram/docs/specs/research-platform-modeling-head-products-2026-11-21.md)
- [YAML 配置与运行时配置边界研究](file:///d:/filework/excel-to-diagram/docs/specs/research-yaml-config-boundary.md)

**外部资料（访问日期 2026-12-16）**
- [Salesforce Metadata Type](https://salesforcedictionary.com/terms/metadata-type)
- [Master Metadata API Deployments with Best Practices](https://developer.salesforce.com/blogs/2025/10/master-metadata-api-deployments-with-best-practices)
- [Shift Left Natively: Testing and Quality Gates in DevOps Center](https://developer.salesforce.com/blogs/2026/08/shift-left-natively-testing-and-quality-gates-in-devops-center)
- [Salesforce Well-Architected: Operational Excellence](https://architect.salesforce.com/docs/architect/well-architected/guide/operational-excellence.html)
- [ServiceNow SDK SDLC Guide](https://servicenow.github.io/sdk/guides/sdlc-guide)
- [From Update Sets to Source Code: now-sdk](https://www.servicenow.com/community/servicenow-ide-sdk-and-fluent/from-update-sets-to-source-code-getting-started-with-now-sdk/m-p/3625930)
- [SAP Clean Core Strategy and Overview](https://assets.dm.ux.sap.com/sap-btp-customer-value-network-global/pdfs/cleancore.pdf)
- [SAP Workflow and Process Orchestration Patterns](https://sapexpert.ai/reports/2026-03-09-sap-workflow-and-process-orchestration-patterns-complete-technical-guide/)
- [Clean Core Without Dogma](https://www.qorelo.com/insights/clean-core-without-dogma-decisions-teams-get-right)
- [SAP BRF+ Decision Table Transport / Package](https://support.sophistex.com/extended-change-management/guides/1210207279761849/)
- [Dynamics 365 Workflow Business Events](https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/dev-itpro/business-events/business-events-workflow)
- [Secure development with Power Platform](https://www.microsoft.com/en-us/power-platform/blog/2026/01/26/breaking-down-the-facts-about-secure-development-with-power-platform/)
- [Workday Business Process Framework](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/business-process-framework.html)
- [Workday Business Process Configuration — Condition Rules](https://doc.workday.com/workday-education/en-us/course-manuals/student-for-administrators/business-process-configuration.html)
- [Odoo AI Server Actions](https://www.odoo.com/documentation/20.0/applications/productivity/ai/server-actions.html)
- [用友 BIP iuap 平台](https://mks.yybip.com/group1/M00/0A/29/CgoRC2XvFTqAJxZcASjJ1yIuQFE265.pdf)
- [YonBIP 社区文档：可视化应用扩展](https://c2.yonyoucloud.com/iuap-hc-client/ucf-wh/client/index.html#/detail/KSHYYGJ2?nodeId=7e58ba50-c760-485b-9d10-d7d5b34e01f0&productline=CommunityDoc&type=enableDoc&localeHelp=zh_CN)
- [用友 iuap 元数据驱动架构（InfoQ）](https://xie.infoq.cn/article/a935d9a881cc6d61dc2802dde)
- [金蝶云·苍穹开发服务云（KDDM）](https://m.kingdee.com/products/cosmic_development_services.html)
- [金蝶云·苍穹流程服务云（BPMN 2.0）](https://www.kingdee.com.hk/products/cosmic-platform/cosmic-process-service/)
- [金蝶云社区：工作流字段编辑性管控说明](https://club.kdcloud.com/knowledge/863379196436491008)
- [金蝶云优惠开发知识地图：规则配置](https://dev.kingdee.com/cusdevwiki)
- [Camunda AI Governance & Process Governance](https://camunda.com/platform/governance/)
- [Camunda Guardrails and Best Practices for Agentic Orchestration](https://camunda.com/fr/blog/2026/01/guardrails-and-best-practices-for-agentic-orchestration/)

---

## 8. 数据驱动业务规则（定价 / 寻源 / 参数）头部对标（2026-12-16 补充）

> 对应新 spec：`spec-rule-data-config-governance-2026-12-16.md`（D1–D6）。本节只研究「配置主数据表表达的规则」在头部产品中的治理方式。

### 8.1 产品要点

**SAP S/4HANA Sales —— 条件技术（Condition Technique）**
- 四层配置分离：条件类型（condition type）→ 访问序列（access sequence，有序条件表）→ 条件记录（condition record，维度键 + 有效期日期区间）→ 定价过程（pricing procedure，有序步骤），再由定价过程确定（sales org / customer 等）绑定到单据。
- 典型排障路径：条件记录失效常见原因依次是“条件表关键字段与单据不匹配 / 有效期未覆盖定价日期 / 条件表不在访问序列中 / 条件类型不在已确定的定价过程”。说明**命中可解释/可追踪**是头等能力（事务内定价分析可逐步骤追踪）。
- 支持条件排斥（condition exclusion）、阶梯（scales）、组条件、VOFM 公式扩展；有效期 `31.12.9999` 表示无实际到期日。
- 采购侧（MM）同样用条件技术（价格条件、有效期、数量阶梯、供应商层级、多步计算模式）。

**SAP S/4HANA 寻源 —— Source List / Quota Arrangement**
- 配额安排（quota arrangement）优先级最高；源清单（source list）次之，按物料 + 工厂 + 有效期限定允许/禁止的来源；信息记录提供价格与条件。
- 源清单的 MRP 指示符：空 = 仅手工采购、`1` = MRP 可自动分配、`2` = 固定源（MRP 只用该供应商，不考虑其他源）——「固定源」是一种显式的规则覆盖，需谨慎使用。
- 治理启示：作用域（物料 + 工厂）+ 有效期 + 优先级 + 固定覆盖必须可校验、可解释。

**Oracle Fusion Cloud Pricing / Advanced Pricing**
- Pricing 采用 Profiles / Segments / Strategies 组合；定价算法（pricing algorithms）以**有序步骤**描述过程，可复制、编辑、重用、调整顺序。
- 变更流程内置**版本（Create versions）→ 测试（test）→ 发布（publish）**：先验证再发布修改，而不是直接改生产生效配置。
- 修饰符（modifiers）分桶计算，Null bucket 最后应用且始终基于 list price；当价目表/修饰符冲突不可兼容时，按**限定符属性优先级（1 最高）**归并。
- 治理启示：过程/策略的顺序是第一等公民；冲突解决需明确优先级；版本化 + 测试 + 发布是标准动作。

**Microsoft Dynamics 365 SCM —— 贸易协议 / 采购政策 / 多源策略**
- 贸易协议并发（concurrence）解决方式可配置：开启 `find next` 则检查所有适用价格取最低价；否则按「价格属性组合等级（rank）」高者优先——即**显式声明 tie-break 规则**，而非依赖存储顺序。
- 贸易协议按 3×3（客户/供应商维度 × 物料维度：Table > Group > All）严格优先级解析；采购政策按 Global → Department → Company 的优先级顺序应用。
- 多源策略（multisource policies）按供应商设置百分比拆分，再分配到产品——来源规则可含“比例分配”而非仅单选。
- 治理启示：维度特异性（rank）是最常用且最直观的冲突消解手段；企业级策略常有多级覆盖顺序。

### 8.2 跨产品共性（6 条）

1. **多层分解**：确定（determination）→ 过程（procedure/strategy）→ 序列（access sequence/steps）→ 记录（condition record / row），每层稳定标识、显式顺序。
2. **确定性冲突解决**：优先级/特异性 rank + 明确 tie-break（最低价 / rank 高者 / 先命中）；不允许“取决于扫描顺序”的歧义。
3. **生效期与状态是一等公民**：有效期区间 + 生命周期（draft → active → inactive）；历史单据不受后续变更影响；停用≠删除。
4. **平台模板与租户配置分离**：标准/模板只插缺省，客户覆盖不反向污染标准（Clean Core 思想）。
5. **可解释/可追踪**：命中路径追踪（哪个键、哪张表、哪个有效期、哪一步命中）是标准排障能力。
6. **变更受控**：版本、测试/模拟、发布、审计与回滚；高敏感配置（价格/汇率）通常有额外审批或版本留痕。

### 8.3 对我方的映射与取舍

| 头部能力 | 我方现状 | 本 spec 对应 | 取舍 |
|---|---|---|---|
| 多层分解（determination→procedure→sequence→record） | 已有对应表：`pricing_determinations` 直接引用 `calc_procedure` / `lookup_sequence` / `rate_table` | D1 清单登记维度键/排序/生效字段 | 不改表结构，不重造四层模型 |
| 冲突消解（rank / 最低价 / 优先级顺序） | `seq`、`specificity_rank` 字段存在，无专门守卫 | D4 命中唯一性与确定性用例 | 只收紧歧义与确定性，不改既有业务优先级语义 |
| 生效期 + 生命周期 | 表已有 `valid_from/to` 或 `effectivity_start/end` 与 `status(draft/active/inactive)` | D4 生效期/状态守卫；D5 变更审计 | 暂不在本 spec 为其他对象新加状态迁移规则（需同步规则编目/矩阵，列 D6 评估） |
| 模板/租户分离、升级不覆盖 | B21 已做控制参数等四表；定价/寻源种子未核查 | D3 种子修正 + 升级保留客户值回归 | 沿 B21 同口径，不新增租户模型 |
| 命中追踪/定价分析 | 无统一追踪输出 | D4 确定性测试 + D6 影响面（可选） | 轻量补测即可，不建 SAP 式分析事务 |
| 版本 → 测试 → 发布 | 无在线发布流水线 | D5 审计 + D6 评估 | 不排期实现；保留 draft→active 手工流程 |

### 8.4 补充来源（访问日期 2026-12-16）

- [SAP PRESS: Pricing for SAP S/4HANA Sales — Configuration, Determination, Troubleshooting](https://www.sap-press.com/online-courses/pricing-for-sap-s4hana-sales-configuration-determination-and-troubleshooting/)
- [SAP PRESS: Pricing and the Condition Technique in SAP ERP — TOC](https://www.sap-press.com/pricing-and-the-condition-technique-in-sap-erp_4173/toc/2184)
- [Key User Training: SAP SD Pricing Determination — The Condition Technique](https://keyusertraining.com/en/sap-sd-pricing-determination/)
- [SAP MM Price Condition](https://sap.gugulii.com/docs/s4-mm/mm-a06-04/)
- [SAP MM Source List（MRP 指示符）](https://sap.gugulii.com/docs/s4-mm/mm-a06-02/)
- [Info Record, Source List and Quota — S/4HANA 源确定优先级](https://allabouts4hana.com/info-record-source-list-and-quota/)
- [SAP SD 条件技术排障（有效期/访问序列/定价过程）](https://www.cmt.de/sap/preisfindung-vertrieb/)
- [Oracle Cloud SCM: Order to Cash — Define Pricing Algorithms（版本/测试/发布）](https://www.oracle.com/webfolder/technetwork/tutorials/tutorial/cloud/r11/rcd/r11_scm_order_to_cash_rcd.htm)
- [Oracle Fusion Cloud SCM Administering Pricing（Profiles/Segments/Strategies）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25b/faupr/administering-pricing.pdf)
- [Oracle Advanced Pricing Implementation Guide — Modifier Buckets](https://docs.oracle.com/cd/E18727_01/doc.121/e13428/T327893T327903.htm)
- [Oracle Advanced Pricing Implementation Guide — Precedence](https://docs.oracle.com/cd/E18727_01/doc.121/e13428/T327893T327908.htm)
- [Dynamics 365: Sales trade agreement prices（并发规则/价格属性等级）](https://learn.microsoft.com/en-us/dynamics365/supply-chain/unified-pricing-management/upm-sales-trade-agreement-prices)
- [Dynamics 365: Source products from multiple vendors（多源策略）](https://learn.microsoft.com/en-nz/dynamics365/supply-chain/master-planning/source-from-multiple-vendors)
- [Dynamics 365: Purchasing policies overview（Global→Department→Company 优先级）](https://learn.microsoft.com/en-us/dynamics365/supply-chain/procurement/purchase-policies)
