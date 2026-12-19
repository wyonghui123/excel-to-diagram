# 研究：AI Coding 迭代与通用功能 / 行业包 / 客户化 / 开发 / 配置 / 主数据多分层及迁移部署方案（2026-12-19）

> 状态：行业研究（输入 ADR-0003、spec §15.15、L20/L21 后续设计）
> 范围：头部产品的分层扩展/包/迁移部署模型；AI coding agent 迭代工作流与治理；映射到本项目的通用功能、行业包、客户化、开发扩展、配置、主数据与交易数据分层。
> 方法：官方产品文档优先；AI coding 参考 GitHub Copilot coding agent、Claude Code 官方文档与实践指南；SAP/Salesforce/Microsoft/ServiceNow/Oracle/NetSuite 官方资料交叉验证。

---

## 1. 研究问题

1. 头部产品如何区分“通用产品核心 / 行业或伙伴方案包 / 客户化配置 / 开发扩展 / 主数据 / 交易数据”？
2. 各层如何打包、依赖、升级、覆盖、回滚？哪些进 Managed/Unlocked/Managed Solution/Customizing Package/Seed？
3. 如何分层迁移部署（部署顺序、dry-run/compare、幂等、冲突策略、不删除语义、依赖图）？
4. AI coding agent 在产业界如何迭代代码：任务边界、隔离环境、草稿 PR、人类审批、CI/安全扫描、验证器（tests/spec）如何嵌入？
5. 本项目应如何设计“层感知”的 AI coding 迭代与迁移部署流水线，避免 AI 跨层破坏边界/双真源/绕过门禁？

---

## 2. 行业产品分层与包模型对照

### 2.1 SAP：Clean Core 与三层扩展

SAP Clean Core 核心思想：标准化 vs 差异化分离、升级就绪、避免修改核心（Avoidance / Decoupling / Governance）。

| 层级 | SAP 机制 | 关键约束 |
|---|---|---|
| 平台/核心 | S/4HANA 标准业务对象/流程 | 尽量不改核心；升级就绪 |
| Tier 1 On-stack Key User | 内置 Key User 扩展（如自定义字段） | 贴近核心、随核心升级 |
| Tier 1 On-stack Developer | 云端 ABAP（ABAP Cloud）开发扩展 | 仅 released objects/APIs，升级稳定 |
| Tier 1 Side-by-Side | SAP BTP 扩展/新应用，经 API 连接核心 | 松耦合、跨系统、独立 CI/CD、多租户伙伴 SaaS |
| Tier 3 Classic ABAP | 经典扩展（非 ABAP Cloud） | **非 Clean Core**，不推荐作为云标准 |

启示：**核心保持清洁；客户化优先声明式/Key User；复杂逻辑走受控开发扩展（on-stack 或 side-by-side），不把客户脚本注入核心。**

### 2.2 Salesforce：Managed / Unlocked / Change Set 与依赖包

- **元数据是统一包载体**：Change Sets、Metadata API、Unlocked Packages、Managed Packages；
- **Unlocked Package**：内部业务应用的元数据容器，可跨 org 部署、升级、追踪；
- **Managed Package**：面向分发，有 manageability rules（发布者可限制订阅方修改哪些组件）；
- **包依赖**：`sfdx-project.json` 声明 dependencies；安装/升级按依赖顺序校验，缺少依赖版本则失败；
- **订阅方可编辑性**：`Package2` 中 `Unlocked` = developer-controlled / subscriber-editable；`Managed` = developer-managed / subscriber-managed；
- **部署**：`package install` 指定 04t 版本 ID；CLI/package 升级与删除组件受包类型/权限约束。

启示：**行业包/方案包应是版本化、带依赖、带命名空间/发布者的受管容器；客户化在包之上以可编辑层/扩展点存在，不能直接改发布包内容。**

### 2.3 Microsoft Dynamics 365：Solutions 分层与 Managed Properties

- **System Solution**：系统标准组件，等价于所有组织都有的托管基础；
- **Managed Solutions**：安装在系统解决方案之上，可修改可自定义组件或新增组件；多个 managed 按安装顺序叠加，后安装的可自定义在先安装的组件之上；
- **Unmanaged customizations**：位于所有 managed 之上，租户/组织自定义；
- **Managed Properties**：发布者可限制订阅方对组件做哪些自定义；
- **Unmanaged Solution 导入风险**：会覆盖已有自定义项，且无法通过卸载移除组件；
- **ALM**：多个开发环境并行维护 v1 补丁与 v2，通过 unmanaged 变更传播、发布后轮换开发环境。

启示：**明确“基础托管层 → 行业/伙伴托管包 → 客户未托管自定义层”的层叠顺序（后安装/上层覆盖下层），并用托管属性/权限限制客户可改范围；客户层不能反向污染标准/行业包。**

### 2.4 ServiceNow：Scoped Application + Update Sets

- 类型：**Update Sets** 记录 `sys_metadata` 下的配置（表单、字段、业务规则、策略、流程、ACL 等），**不含** incident/user 等业务数据；
- 跨实例：standard 使用 Update Sets；可将 update set 打包进 **Scoped Application** 通过 AppRepo 分发；
- 流程：开发实例 complete → 目标实例 retrieve → **preview/处理 collisions** → commit；
- Application Scope 控制元数据归属，变更自动进入当前应用 scope 的默认 update set。

启示：**配置元数据与业务数据物理/逻辑分离；每个配置对象有明确 application scope/所有者；跨实例部署有预览/冲突处理/提交确认。**

### 2.5 Oracle Fusion：FSM Configuration Package（轻量 Export/Import）

- Configuration Package（`.zip`）：导出 offering / functional area / implementation project 下的 setup tasks + 关联 business objects + setup 数据；
- Scope values 过滤导出范围；Comparison Reports/Setup Data Reports 预览/复核；
- 导入语义：目标不存在则 create；包不存在而目标存在**不删除**；两边不同则 update；相同则跳过；
- 依赖：按 task 顺序导入，部分基础 BO 固定优先；排除前置 BO 可能导致失败；
- 约束：仅 setup data、XML/CSV、不能混用不同 export/import method（offering/functional area 约束）。

启示：**配置传输是轻量 Export/Import Package（不是 SAP CTS 式传输请求/landscape/TMS）；必须有 scope 过滤、依赖顺序、compare/dry-run、结果/错误日志、默认不删除与显式冲突策略。**

### 2.6 NetSuite：Customization Bundle vs Configuration Bundle

- **Customization Bundle**：自定义对象（字段、记录、脚本、角色/页签等）；
- **Configuration Bundle**：Company Preferences/Features/Other Lists 等设置；安装是**复制设置**而非新建对象实例；
- 目标已有数据时有 **Replace / Merge / Preserve** 数据策略；
- Bundle 可分 private / shared / public。

启示：**配置字典/设置（复制设置、保留/合并策略）与自定义对象（安装新对象）不是同一种包语义；必须按内容域区分应用策略。**

### 2.7 行业/方案包里有没有配置？——有，但组合方式因产品而异

**结论：行业/方案包通常同时包含“代码/元数据/扩展 + 配置基线/模板”，是复合交付物；但物理包是否允许混装，各产品做法不同。**

| 产品 | 行业/方案包里的配置证据 | 物理打包方式 |
|---|---|---|
| SAP | SAP Best Practices / 行业方案提供预配置业务流程、数据模型、监管逻辑及各类模板（主数据、表格等）；行业方案以预配置内容为基线，而非仅代码 | 预配置内容通过 scope/best practices 激活/传输；与 Clean Core 扩展分层配合，行业内容作为标准化基线 |
| Salesforce | Custom Metadata Types 及其记录可被打包进 Managed/Unlocked Package；升级时可按 manageability rules 更新；订阅方能否编辑/删除由发布者规则决定 | **同一 metadata 包可同时包含代码与配置元数据**；“配置即元数据”，但受 manageability rules 限制 |
| Dynamics 365 | Managed Solution 可包含组件定义、环境变量定义、连接引用等；环境特定值单独维护（definition 随包走，value 留在环境） | **Managed Solution 内混合业务对象/流程/配置定义**；环境相关值分离，managed 分层叠加 |
| ServiceNow | Scoped Application 的 metadata 包含 tables、fields、forms、UI policies、business rules、ACLs、workflows 等配置记录 | **应用包 = 代码/脚本 + 配置元数据**；业务数据不在 sys_metadata |
| NetSuite | Configuration Bundle 包含 setup/configuration objects（设置参数、启用特性、公司偏好等）；Customization Bundle 包含自定义对象/脚本 | **官方明确禁止一个 bundle 同时包含 customization 与 configuration 对象**；两者需作为两个独立 bundle 创建和分发（Managed Bundle 不适用于 configuration bundle） |
| Oracle Fusion | FSM Configuration Package 导出 setup tasks + business objects + setup 数据，属于配置包；应用/行业交付还包含代码与功能范围 | 配置数据通过 Configuration Package `.zip` 导出/导入，代码/平台对象另行交付；**配置与代码交付分轨** |

**综合判断：**

1. **概念上：行业/方案包是复合包**，通常包含：
   - 行业代码/元数据/扩展（对象、字段、流程、扩展、受控 hooks/插件）；
   - 行业配置基线/模板（类型字典、编号、控制参数、转单/复制控制规则、决策表/变体、字段策略等预配置）；
   - 可选主数据种子模板/示例（如会计科目表、主数据模板、测试脚本）；
   - 不含客户真实主数据与交易数据。
2. **实现上：应按 component 类型分策略**，而不是假定“一个包格式通吃”：
   - Salesforce/ServiceNow/Dynamics 允许同一 metadata/solution/app 包内混装代码与配置；
   - NetSuite 强制拆分为 customization bundle + configuration bundle；
   - Oracle 用 setup configuration package + 代码/应用版本分轨；
   - 我方建议采用“**逻辑行业包（复合 manifest）+ 物理 component 分类型**”：行业包可声明代码/元数据、customizing（`type_dictionary`/`doc_conversion`/`rule_model` 等）、可选主数据种子模板；各 component 按自身 apply/升级策略应用，不强塞一个事务。
3. **层叠与覆盖关系**：
   - 优先级：**平台默认 < 行业包基线 < 租户客户化覆盖**；
   - 行业包安装/升级写入/更新基线（按 component 策略，规则类走 draft→activate）；租户已覆盖的配置不能被静默覆盖，需显式冲突策略/保留租户修改；
   - 客户化覆盖不回写行业包；行业包升级不应删除租户新增配置；
   - 主数据模板属于种子，不覆盖租户真实主数据，走独立 seed 轨。

---

## 3. 综合分层蓝图（对齐我方）

| 层 | 名称 | 内容示例（我方） | 谁改 | 变更方式 | 交付/迁移 | 升级/回滚 |
|---|---|---|---|---|---|---|
| L0 | 平台/通用产品核心 | BO/schema/owner、规则引擎、通用服务/UI、系统迁移脚本 | 产品研发（代码） | 代码 PR + 测试/audit/schema 门禁 | 应用版本 + `.bip`/代码迁移 | 标准升级；禁止租户改核心表/脚本 |
| L1 | 行业/伙伴方案包 | **复合内容**：行业代码/元数据/扩展 + 行业配置基线（类型字典、编号、控制参数、Document Conversion、决策表/变体等模板/默认值）+ 可选主数据种子模板/示例 | 产品/行业团队/伙伴（托管发布） | 版本化行业包 + 依赖/发布校验；component 分类型 apply（代码走代码发布/受控扩展；配置走自定义包/模板；主数据种子走独立 seed） | 行业包（复合 manifest）+ `.bip`/代码包/配置包组件；NetSuite 式强拆时拆成独立 customization/config bundle | 托管升级/补丁；**行业基线更新不静默覆盖租户已覆盖配置**；客户覆盖不回写行业包 |
| L2 | 客户化配置（Customizing） | `type_definitions`、编号、`control_parameter_value`、`line_type_assignment`、`doc_flow_rule`/Document Conversion、决策表/命名决策/变体 | 租户管理员/顾问 | 声明式配置 + 发布/包导入；位于平台默认/行业基线之上 | Customizing Package（轻量 export/import）或 UI 配置 | 平台默认 < 行业基线 < 租户覆盖；保留租户修改；显式冲突；不自动删除 |
| L3 | 开发扩展 | 受控扩展 manifest/hook/插件、on-stack/side-by-side 代码扩展、VOFM 式例程 | 开发/伙伴（代码） | 代码 PR/CI/评审/版本发布 | 代码或扩展包（非租户自传脚本） | 版本锁定/接口兼容/灰度；不能被客户化配置包覆盖 |
| L4 | 主数据种子 vs 主数据 | 租户基线模板 vs 客户真实主数据（客户/物料/仓库等） | 顾问/业务 | 种子模板/导入任务 + 业务维护 | 独立 Seed/导入轨（非配置包） | 幂等 upsert/冲突策略；不随配置升级覆盖业务主数据 |
| L5 | 交易数据/运行数据 | 单据、`doc_flow_edges`、库存、财务记录 | 业务运行 | 业务流程/API | 备份/DR/迁移项目（非包） | 不参与配置包发布/回滚 |

**边界原则：**

1. **包类型按层/内容域划分，不搞一个万能包**：核心交付、行业包、客户化配置包、开发扩展包、主数据种子、交易数据各有所有者/apply 策略；
2. **客户化声明式优先**（Clean Core / Key User）；复杂逻辑走受控开发扩展，不由租户上传脚本；
3. **层叠顺序明确**：核心/托管基础 → 行业/伙伴托管包 → 客户化配置/未托管层；后层不能修改前层发布物，只能扩展/覆盖允许自定义的组件；
4. **配置 vs 开发**：配置包只含声明式元数据/规则/设置；代码扩展单独版本化/评审/发布，不能被配置包夹带；
5. **主数据/交易数据不是配置**：主数据走独立 seed/导入与 MDM 流程；交易数据和 `doc_flow_edges` 只走备份/迁移/重放，不进配置包。

---

## 4. 分层迁移与部署方案

### 4.1 推荐部署流水线

```text
阶段 0：发布前校验（spec/contract/audit/schema lint/migration roundtrip/package contract/tenant isolation）
阶段 1：L0 平台/代码部署（schema migration + code deploy + feature flag + health check）
阶段 2：L1 行业/方案包安装/升级（依赖检查 + managed/versioned 组件 + compare/dry-run）
阶段 3：L2 客户化配置包（scope 过滤 + plan/compare → 依赖顺序 apply）
         依赖顺序建议：type_dictionary → numbering/control_parameter → line_type_assignment/doc_conversion → rule_model
阶段 4：L4 主数据种子/初始导入（独立轨；业务键/幂等/冲突策略/行级错误）
阶段 5：业务切换/验证（Comparison/Setup Data Reports、健康检查、审计、回滚预案）
```

### 4.2 各层升级/回滚语义

| 层 | 默认导入/升级语义 | 删除策略 | 回滚/恢复 |
|---|---|---|---|
| L0 代码/schema | 版本化迁移（SQLite/PG 对齐、roundtrip/幂等） | 只由迁移脚本显式处理 | 迁移回滚/应用版本回退/备份 |
| L1 行业包 | 托管包版本升级，依赖版本校验，发布前 compare | 按托管包升级规则 | 回退到上一包版本/卸载（若允许） |
| L2 客户化配置 | 默认 create/update，保留租户修改；显式冲突策略（Replace/Merge/Preserve） | **默认不自动删除**目标多余记录 | 配置审计/上一版本快照/重新应用旧包；规则包 draft→activate/rollback |
| L4 主数据 | 独立导入：业务键幂等 upsert、冲突策略、行级错误 | 显式清理策略（非包默认） | 业务备份/反向导入/审计 |
| L5 交易数据 | 不走包；备份/ket等特点 | 不走配置升级 | 备份/事务补偿/DR |

### 4.3 校验门禁（AI 时代更需自动化）

- **L0**：单测/契约测试、schema lint、migration roundtrip、`rule_model_audit --strict`、不绕过测试/不弱化断言；
- **L1/L2**：包 manifest/版本/hash/依赖环校验、dry-run/compare 零写入、同/跨租户隔离、apply 结果与错误明细、幂等重放、不自动删除、冲突策略断言；
- **L4**：种子 dry-run、业务键/引用校验、幂等与冲突、行级错误汇总、与主数据/编号/定价依赖顺序；
- **跨层**：禁止配置包写 L0 表/代码/L3 扩展；禁止主数据/交易数据混入配置包；禁止租户上传脚本。

---

## 5. AI Coding 迭代：行业工作流与治理

### 5.1 GitHub Copilot coding agent

- 任务方式：将 issue/任务交给 agent（GitHub/IDE/MCP 发起），agent 在云端隔离的 GitHub Actions 环境探索仓库、改代码、跑测试、开 **draft PR**；
- 安全边界：只能推送到自己创建的分支（不直接推 main/受保护分支）；不能自己批准/合并 PR；GitHub Actions workflow 需有写权限的人批准后运行；互联网访问受白名单限制；
- 自动化质量：对新建代码做 CodeQL/secret scanning/依赖漏洞检查（GitHub Advisory Database）；
- 适合范围：well-scoped、low-to-medium complexity 的 bug fix/小功能/重构/测试/文档；边界与审批由 branch protection/approval gates 控制。

### 5.2 Claude Code / AI-native SDLC 官方实践

- **先验证器后编码**：给 agent 明确的测试/类型检查/lint/单个测试命令/期望输出，让 agent 自己验证；
- **探索 → 计划 → 实现**：先研究/Plan，再执行，避免直接写错；
- **上下文管理**：上下文窗口是核心资源，大范围探索交子代理/隔离会话，必要时压缩/新会话；
- **PR 循环**：agent 开 PR → CI 跑测试/检查 → 评审意见 `@claude` 修复 → 直到 green 等人工审批；可用自定义 slash command/标准命令固化组织规范（如 `/migrate-db`、`/add-feature`）；
- 组织落地：把项目规范、测试命令、迁移/门禁封装为可复用命令/规则，减少每个任务的提示漂移。

### 5.3 对“层感知 AI Coding 迭代”的建议

1. **Spec/契约先行**：每次迭代先更新 spec/ADR/owner 契约与验收命令；AI 只读契约摘要执行，避免猜测跨层语义；
2. **隔离工作区**：worktree/agent 分支 + 独立端口/DB；AI 不直接推 main、不直接改共享/生产数据；产物为 PR/补丁；
3. **分层任务 & 分层产物**：
   - L0 代码/迁移：改 owner/schema/迁移/编译/测试，跑全套门禁；
   - L1 行业包：改包 manifest/适配器/组件校验，跑依赖/升级/包 roundtrip；
   - L2 客户化：只生成配置包/模板/契约测试，**不直接改租户 DB**；通过 dry-run/compare + apply 验证；
   - L3 扩展：独立代码模块/扩展 manifest，版本/兼容测试，禁止配置包夹带代码；
   - L4 主数据：生成种子/导入脚本/校验，独立导入轨；
4. **验证器优先**：仓库内固化 `test`/`schema lint`/`migration roundtrip`/`audit strict`/`package roundtrip`/`tenant isolation`/`frontend test`/`eslint` 命令；AI 必须跑真实命令并贴证据；禁止修改/删除测试、audit 基线或弱化断言来“通过”；
5. **评审与门禁**：draft PR → CI → 人工评审 → 必要的 security/secret/dependency 扫描；AI 可自动修 PR 评论/CI 失败直到 green，但合并权归人；
6. **上线/回滚**：沿用 §4 分层流水线；先 dry-run/compare、staging/租户灰度、审计/健康检查，保留每层独立回滚策略；
7. **评估基线（AI 迭代回归）**：
   - 契约/元数据：schema/owner/audit strict 不漂移；
   - 迁移：SQLite/PG roundtrip、迁移幂等/回滚；
   - 包：export→validate→import roundtrip、依赖环/版本/哈希、跨租户隔离；
   - 运行期：决策表/转单/字段策略/golden 用例；性能与安全基线；
   - 文档一致性：spec/ADR/TODO/状态行同步（可由 audit/check 校验）。

### 5.4 AI Coding 风险控制清单

- 不得绕过来 specs/ADR 自创第二套字段/词表/动作矩阵/策略引擎；
- 不得让 AI 直接写生产 DB、直接跑 destructive SQL、删除/篡改审计记录；
- 不得在配置包/租户配置中引入任意脚本（公式/过滤必须走声明式表达式 owner）；
- 不得跨层合并 PR 掩盖边界破坏；跨层变更拆分为独立 PR/迁移步骤；
- 不得将 AI 生成的示例当契约；契约来自 owner/schema/spec 与测试。

---

## 6. 对本项目的落地建议（Backlog 候选）

| 编号 | 建议 | 依赖/优先级 |
|---|---|---|
| AI-L0 | 新增“分层与变更模式”ADR：固定 L0-L5 分层、各层 Owner/允许变更方式/交付与升级语义、行业包复合交付（代码+配置基线+可选主数据模板）与“平台默认 < 行业基线 < 租户覆盖”优先级，作为所有练习/审计的单一真源 | P1，先做 |
| AI-L1 | `rule_model_audit` 增设分层守卫：检查配置包/服务不得引用 L0 内部表/代码、不得把 `doc_flow_edges`/主数据纳入配置包、前端/服务无第二份层清单 | 依赖 AI-L0 |
| AI-L2 | 固化“AI coding 迭代验收命令集”（layer-aware test harness）：schema/audit/migration/package/tenant isolation/前端/ESLint，一条命令输出结果供 agent 自证 | P1 |
| AI-L3 | Customizing Package 组件契约（ADR-0003）与种子/compare/dry-run 最小 owner 原型；按 Fusion 语义 create/update/no-delete/conflict | 依赖 CD-4 触发门禁 |
| AI-L4 | 主数据种子与配置包物理/入口隔离：独立 manifest/导入服务/行级错误/冲突策略，禁止主数据进入 Customizing Package | P2 |
| AI-L5 | AI 扩展治理：受控扩展 manifest/hook 版本兼容矩阵、启动 bootstrap 健康检查、代码评审/安全扫描入口与租户不可上传脚本断言 | 依赖 M10a 已有基础 |
| AI-L6 | 行业包复合模型：行业包 manifest 支持多 component（code/extensions + customizing baseline + 可选 master data seed template）；定义“平台默认 < 行业基线 < 租户覆盖”覆盖解析与行业包升级保留策略；首选逻辑复合 + 物理分类型，避免一个包格式通吃 | 依赖 AI-L0；行业包立项时实施 |
| AI-L7 | 升级预览与兼容性评估：统一 predicted_disposition（insert/update/skip/preserve/manual_merge/revert）+ 冲突优先级/审阅状态；N-1 升级/回滚/迁移 roundtrip/租户覆盖保留测试集；dry-run 零写入报告 | P1/P2，依赖 AI-L0/CD-4 契约 |
| AI-L8 | 发布列车与升级策略：核心版本化/expand-contract/feature flag；行业包 managed 发布者控制、push/pull 升级、弃用窗口；Update/Upgrade/Stage 升级模式与回滚手册 | P2，依赖 AI-L0；行业包/多租户触发后实施 |

---

## 7. 补充研究：通用、行业、客户分层持续迭代能力（2026-12-19）

### 7.1 头部产品的持续迭代/升级机制

| 产品 | 持续迭代关键机制 | 对分层的启示 |
|---|---|---|
| SAP Clean Core | 核心保持标准/升级稳定；Key User/Developer/Side-by-Side 扩展分层；released APIs/objects 作为稳定契约；side-by-side 适合频繁直通发布 | 核心变更必须高门槛/版本化；高频差异化放外层（side-by-side/扩展），不 fork 核心 |
| Salesforce | Package Version 版本化；Managed Package 支持 **Push Upgrade** 自动推送订阅方升级（也支持手动安装拉取）；**manageability rules** 决定组件升级是否可更新、订阅方能否删除/编辑 | 发布者/行业层可推送小版本升级，但必须有组件级可更新/可编辑规则和依赖版本约束 |
| Dynamics 365 | 版本号单调（高版本已安装后不能再导低版本）；Managed 导入支持 **Update（不删组件）**、**Upgrade（新层覆盖并删除新版本不再包含的组件）**、**Stage for Upgrade（先导入暂停，等数据迁移后再完成）**；Managed Properties 限制客户可改范围；回退旧版本可覆盖定义但不会删除新版本新增组件 | 升级应有明确模式：安全 Update / 破坏性 Upgrade / 先迁移再切换 Stage；回滚需考虑新组件残留；不能只靠删除 |
| ServiceNow | **Upgrade Preview** 预测升级变更：Predicted Insert/Update/Skip/Reverted/Manual Merge；因客户定制而 **Skip** 以保护客户修改；冲突按优先级（1-5）分类，支持 reviewed/retained/reverted 状态；升级计划可逐条审阅 | 升级前必须做 **dry-run/compare + 预测处置**；保护客户定制、冲突分级、可审阅/可回退 |
| Oracle Fusion | 季度更新可预测排期（先测试 cadence，约两周后生产 cadence；月度维护包基于季度更新）；FSM Configuration Package 支持 Scope/Comparison Reports；feature opt-in 不自动导入；建议源/目标同 release level；未修改的 ready-to-use 数据不导出 | 核心采用固定发布列车 + 测试先行；配置/定制迁移独立、可比较、显式 opt-in；环境 release 对齐 |
| NetSuite | Bundle 更新前有 **Preview Bundle Update** 检查冲突并选择处理；Managed Bundle 由发布者从源账号推送自动更新，目标用户不能自行更新；非 managed bundle 需手动更新 | 行业/伙伴包区分 managed（发布者控升级）与 customer-editable；升级必须预览冲突，自动更新权在发布者 |

### 7.2 综合能力模型（持续迭代六件套）

1. **不可变版本 + 单调版本 + 依赖约束**：已发布版本不可就地改；新版本单调递增；依赖/兼容矩阵显式声明；高版本不可回退为低版本安装。
2. **层感知变更策略**：
   - L0 核心：强兼容/扩展点/released contracts，避免破坏性变更，必须破坏时走版本化兼容层/迁移；
   - L1 行业包：发布者控版本，组件级 managed properties/可编辑范围，支持推送/拉取升级与弃用窗口；
   - L2 客户化：客户覆盖受保护，升级不静默覆盖/删除，冲突显式处理；
   - L3 扩展：版本兼容矩阵、灰度/并排运行、弃用周期；
   - L4 主数据：独立迁移/校验/对账，不随包升级覆盖。
3. **升级预览（Upgrade Preview / Compare）**：升级前计算预测处置：
   - `insert`（新增）、`update`（更新基线）、`skip`（因租户覆盖而跳过）、`revert`（放弃客户修改回基线，需显式审批）、`manual_merge`（需人工合并）、`preserve`（保留租户新增）；
   - 冲突分级/优先级、审阅状态、逐条详情、可下载报告；**dry-run 零写入**。
4. **安全升级模式**：
   - `Update` 型（只做兼容增量，不删除）；
   - `Upgrade` 型（新层覆盖，删除新版本不再包含的组件，需显式确认/迁移计划）；
   - `Stage` 型（先导入暂停/数据迁移/校验，再手动完成切换）；
   - 回滚策略：上一版本快照/双版本并存/回退覆盖；默认不自动删除租户新增。
5. **发布列车 + 渐进交付**：
   - 核心/行业包固定 cadence（如核心季度/双月，行业包对齐或滞后兼容）；
   - 测试→试点租户/金丝雀→生产；feature flag/opt-in 与默认关闭；
   - 升级后健康检查、审计/对账、漂移检测；
   - 弃用政策（N/N-1 兼容窗口、usage/影响分析、公告与迁移向导）。
6. **可验证与可审计**：
   - 升级/迁移先 dry-run/compare 再 apply，apply 出逐组件结果/错误/审计；
   - 兼容性测试（N-1 升级到 N、回滚、迁移 roundtrip、租户覆盖保留、预测处置）；
   - 记录计划/结果/审批/回滚证据，便于问题定位与合规。

### 7.3 对我方方案的增补建议

1. **升级预览模型**：Customizing Package / 行业包 / 核心迁移统一支持 `predicted_disposition`（insert/update/skip/preserve/manual_merge/revert）与冲突优先级/审阅状态；空跑零写入、结果可导出；
2. **行业包升级策略**：引入发布者控制与组件级可编辑/可更新规则（类似 Salesforce manageability / Dynamics managed properties / NetSuite managed bundle）；明确 push vs pull 升级、弃用窗口、升级模式（Update/Upgrade/Stage）；
3. **核心发布列车**：L0 采用版本化迁移 + expand-contract/兼容层；对外/扩展点发布稳定契约；feature flag/opt-in；测试 cadence → 试点租户 → 生产；
4. **覆盖保留与回滚**：租户覆盖 `skip` 默认保留；`revert`/删除必须显式审批；不自动删除；回滚覆盖旧定义但保留新增组件残留需审计/清理计划；
5. **AI 迭代增补**：AI 生成/更新迁移与 N-1 兼容测试、升级预览 diff、冲突摘要；不得自动执行 `revert/delete`；升级/回滚命令须人工审批。

---

## 8. 开放决策点

1. 行业/方案包采用“托管层 + 客户化上层”还是“仅配置包 + 模板”；与 `.bip` 应用包/未来 Customizing Package 的层级边界需 ADR 固化；
2. L3 开发扩展的载体：项目内受控扩展注册表 vs side-by-side 服务/插件；是否允许伙伴交付独立代码包及签名/版本矩阵；
3. 主数据种子模板与租户真实主数据的边界与冲突策略（是否允许 Replace 策略、谁有权执行）；
4. AI coding 是否引入强制 PR 模板/变更层级声明/自动评估报告（如必须列出改动层、验收命令、回滚方案）；
5. Customizing Package 的物理格式（zip 内 JSON/CSV/XML 选型）与组件版本兼容策略。

---

## 9. 来源

- SAP Clean Core Strategy and Overview（官方 PPT）：https://assets.dm.ux.sap.com/sap-btp-customer-value-network-global/pdfs/cleancore.pdf
- SAP ABAP Cloud / Developer extensibility deep dive（公开资料）：https://d1da7yrcucvk6m.cloudfront.net/sites/572/media/2888677_Melanie_Lauber_-_SBN_-_Clean_core_level_A_development_deep_dive.pdf
- SAP Best Practices for SAP S/4HANA Cloud（公开资料）：https://media-01.imu.nl/storage/scheer-nederland.nl/3029/sap-s4hana-cloud-2105-release-info.pdf
- SAP GROW 行业预配置介绍（SAP 官方）：https://www.sap.cn/products/erp/grow.html
- Salesforce Components Available in Second-Generation Managed Packages（官方）：https://developer.salesforce.com/docs/platform/pkg2-dev/guide/packaging-packageable-components.html
- Salesforce Custom Metadata Types Implementation Guide（官方）：https://resources.docs.salesforce.com/248/latest/en-us/sfdc/pdf/custom_metadata_types_impl_guide.pdf
- Microsoft Dynamics 365 Best practices for ALM（官方）：https://learn.microsoft.com/en-us/dynamics365/guidance/implementation-guide/application-lifecycle-management-product
- ServiceNow ServiceNow metadata in applications（官方）：https://www.servicenow.com/docs/r/australia/application-development/servicenow-metadata-in-applications.html
- ServiceNow Define application metadata with ServiceNow Fluent（官方）：https://www.servicenow.com/docs/r/yokohama/application-development/servicenow-sdk/define-metadata-code-fluent-sdk.html
- NetSuite Step 1 Bundle Basics（官方，明确 configuration/customization bundle 不可混装）：https://docs.cloud.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N3372533.html
- Salesforce What's an Unlocked Package?（官方）：https://developer.salesforce.com/docs/platform/sfdx-dev/guide/sfdx-dev-unlocked-pkg-whats-a-package.html
- Salesforce Project Configuration File for Unlocked Packages（官方）：https://developer.salesforce.com/docs/platform/sfdx-dev/guide/sfdx-dev-unlocked-pkg-config-file.html
- Salesforce CLI package install（官方）：https://developer.salesforce.com/docs/platform/salesforce-cli-reference/guide/cli_reference_package_install.html
- Salesforce Package2 Tooling API（官方）：https://developer.salesforce.com/docs/atlas.en-us.230.0.api_tooling.meta/api_tooling/tooling_api_objects_package2.htm
- Microsoft Dynamics 365 Introduction to solutions（官方）：https://learn.microsoft.com/en-us/dynamics365/customerengagement/on-premises/developer/introduction-solutions?view=op-9-1
- Microsoft Dynamics 365 Use solutions（官方）：https://learn.microsoft.com/en-us/dynamics365/customerengagement/on-premises/customize/solutions-overview?view=op-9-1
- Microsoft Dynamics 365 ALM best practices（官方）：https://learn.microsoft.com/fil-ph/dynamics365/guidance/implementation-guide/application-lifecycle-management-product
- ServiceNow Deployment Options（官方）：https://www.servicenow.com/docs/r/zurich/application-development/vc-and-deployment.html
- Oracle Fusion Cloud Key Information About Setup Data Export and Import Processes 26C（官方）：https://docs.oracle.com/en/cloud/saas/applications-common/26c/oafsm/key-information-about-setup-data-export-and-import-processes.html
- Oracle Fusion Cloud SCM & Manufacturing Functional Setup Manager 26C（官方）：http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faips/scm-functional-setup-manager.html
- NetSuite SuiteBundler Step 3 Select Objects（官方）：https://docs.cloud.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N3373513.html
- NetSuite SuiteBundler overview（官方）：https://www.netsuite.com.sg/portal/sg/platform/developer/suitebundler.shtml
- GitHub Copilot coding agent 101（GitHub 官方博客）：https://github.blog/ai-and-ml/github-copilot/github-copilot-coding-agent-101-getting-started-with-agentic-workflows-on-github/
- GitHub Copilot: Meet the new coding agent（GitHub 官方博客）：https://github.blog/news-insights/product-news/github-copilot-meet-the-new-coding-agent/
- GitHub Changelog: Copilot coding agent automatically validates code security and quality（官方）：https://github.blog/changelog/2025-10-28-copilot-coding-agent-now-automatically-validates-code-security-and-quality/
- Microsoft Learn: Summary - GitHub Copilot code agent（官方）：https://learn.microsoft.com/en-au/training/modules/github-copilot-code-agent/7-summary
- Claude Code Best Practices（Anthropic 官方文档）：https://docs.anthropic.com/en/docs/claude-code/best-practices
- The AI-native SDLC playbook（Anthropic 官方）：https://claude.com/resources/articles/the-ai-native-sdlc-playbook
- Scaling Agentic Coding Across Your Organization（Anthropic 官方资料）：https://resources.anthropic.com/hubfs/Scaling%20agentic%20coding%20across%20your%20organization.pdf
- Salesforce Push Package Upgrades to Subscribers（官方）：https://developer.salesforce.com/docs/platform/pkg1-dev/guide/push-upgrade-intro.html
- Salesforce Scheduling Push Upgrades（官方）：https://developer.salesforce.com/docs/atlas.en-us.264.0.pkg1_dev.meta/pkg1_dev/push_upgrade_scheduling.htm
- Microsoft Learn: Release process — Dynamics 365 ALM（官方）：https://learn.microsoft.com/en-us/training/modules/application-lifecycle-management-architect/5-release?ns-enrollment-type=Collection
- Microsoft Learn: Maintain managed solutions（官方）：https://learn.microsoft.com/fil-ph/dynamics365/customerengagement/on-premises/developer/maintain-managed-solutions?view=op-9-0
- ServiceNow Upgrade Preview / Preview predicted changes（官方）：https://www.servicenow.com/docs/r/platform-administration/upgrade-center/uc-previewed-changes.html?contentId=Fmyo_DYjqS%7Et74yuHt4GfQ
- ServiceNow Explore Upgrade Preview in Upgrade Console（官方）：https://www.servicenow.com/docs/r/platform-administration/upgrade-management/um-upgrade-preview-explore.html?contentId=1icbaK5e8AxkVpF_iW8wYg
- Oracle Fusion Cloud Quarterly Update: Preparation and Testing Recommendations Guide 26B（官方）：https://docs.oracle.com/en/cloud/saas/transportation/26b/otmpt/quarterly-update-preparation-and-testing-recommendations-guide.pdf
- NetSuite Resolving Conflicting Objects（官方）：https://docs.cloud.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N3394371.html
- NetSuite Installed Bundle Updates（官方）：http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N3397927.html
