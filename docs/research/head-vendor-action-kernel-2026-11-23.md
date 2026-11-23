# 头部厂商「动作内核」机制与演进教训

> 日期：2026-11-23 ｜ 定位：P3 Action Kernel（回执/ID 解析/上下文/事务/幂等/状态迁移/守卫/副作用）对标研究
> 方法：优先官方文档；SAP 官方 Help 为 JS 渲染，抓取为空，改用 SAP 官方 GitHub 教程仓库 + 二手资料并逐条标注来源等级。

## ① 摘要

1. 六家头部产品收敛到同一形态：**固定执行管线 + 元数据声明挂载点 + 命名代码单元实现领域逻辑**，没有一家让 DSL 编排管线本身。
2. 声明面只回答「是什么、何时、按什么顺序、谁可以」；「怎么做」始终是代码，且以可寻址的命名单元被引用。
3. 最大代价来自两件事：**隐式顺序**（Salesforce 20 步、ServiceNow 异步乱序）与**执行位置错配**（Dynamics 业务规则在客户端跑）。
4. 成熟做法：同步动作=单事务失败回滚；外部副作用=提交后队列/异步 + 幂等键 + 补偿，而非在事务内直调。
5. 对本项目：P3 应做「固定五/六阶段内核 + 声明仅引用 + 加载期 fail-closed + 标准回执」，不应另造一套动作 DSL。

## ② 逐产品对比

| 产品 | 声明载体 | 运行期执行模型 | 校验/状态机 | 可借鉴点 |
|---|---|---|---|---|
| **SAP RAP** | `.behavior` 文件，绑定根 CDS 视图；声明 CRUD、`lock master/dependent`、`etag master`、`numbering:managed`、determinations/validations/actions、draft | managed：框架统一提供保存序列、锁、ETag、编号；unmanaged：开发者自实现全部 CRUD 与保存 | 行为声明在 BD，逻辑在 ABAP 方法；determination 由数据变化触发，validation 保存前执行 | 把「锁/ETag/编号/草稿」收进内核通用能力，领域只写差异；managed 是默认档 |
| **Salesforce** | Metadata API（对象/校验规则/Flow/触发器元数据）；校验规则为公式声明，Apex 为代码 | 单次保存固定 20 步：前置 Flow→before 触发器→系统+自定义校验→存库未提交→after 触发器→赋值/自动响应/workflow→Flow→提交→post-commit | 校验规则声明式；Apex `addError` 代码式；记录状态靠字段+Flow/审批 | 阶段固定、提交点明确、post-commit 是独立阶段；反例是同事件多触发器与 Flow 顺序「不保证」 |
| **ServiceNow** | 表上的 Business Rule（when/order/condition/script）、Flow Designer 流程、ACL | BR 分 before/after/async/display/query，同表按 order 升序；after 在事务内，async 由调度器另起作业 | 状态=state 字段+choice；ACL 在服务端/Table API 统一拦截；校验写在 before BR | 「when 槽位」比自由钩子可控；官方已劝退经典脚本式规则，新自动化改 Flow Designer |
| **Dynamics 365 / Dataverse** | 表元数据、业务规则（条件/动作）、plug-in 注册步骤、Power Automate | 四阶段：PreValidation（事务外、可取消）→PreOperation（事务内）→核心操作→PostOperation（事务内，可注册异步） | 业务规则声明式（条件+动作+推荐）；服务端强制靠 plug-in；BPF 管阶段 | 阶段即事务边界语义；同一消息可多 step + Execution Order；业务规则「客户端执行」是明确教训 |
| **Odoo / ERPNext(Frappe)** | Odoo：Python 模型类 + DB 内的 Server/Automated Action；Frappe：DocType（DB 元数据）+ controller 钩子 + hooks.py + Workflow | Odoo 覆盖 `create/write/unlink`，ORM 统一权限/约束/缓存；Frappe 固定生命周期钩子 `before_insert→validate→before_save→after_insert→on_submit…` | 校验：Odoo `@api.constrains`/SQL 约束；Frappe `validate()` 抛错；状态机：Frappe Workflow 的 state/transition/allowed role/condition | 生命周期钩子名固定、顺序可预期；Workflow 把「角色+条件」放进迁移声明；DB 内脚本是反例 |
| **Temporal / Camunda** | Temporal：代码即工作流（确定性约束）；Camunda：BPMN 图 + 补偿边界事件 | Temporal 事件历史+重放，副作用必须放 Activity 并可重试；Camunda 令牌推进+作业重试+事件 | 状态机在流程定义；补偿/ Saga 处理长事务 | 编排用「受约束的代码」比纯 DSL 可维护；补偿只属于跨系统长事务，单库同步动作用 DB 回滚 |

## ③ 五个关键结论

**1. 管线阶段必须由内核写死，声明只能在阶段内「挂载与定序」。**
RAP 的 managed 保存序列、D365 的四阶段、Salesforce 的 20 步都是固定骨架；差异只落在槽位内容。Salesforce 官方明确：同一对象同一事件的多个触发器、以及多类 Flow 自动化**执行顺序不保证**——这正是把「阶段」交给配置/实现去决定的代价。P3 若允许声明重排阶段，等于复制该缺陷。

**2. 声明与代码的边界是「what/when/who」对「how」。**
RAP 声明 determination/validation/action 后仍由 ABAP 方法实现；Frappe 声明钩子名、实现在 controller；Odoo 的 Server Action 把 Python 源码存进数据库，直接失去 diff、评审、单测与版本回滚能力。结论：副作用只能引用 `action_ref`，绝不允许内联脚本或表达式做数据转换。

**3. 声明式校验是默认档，代码式是逃生口，但两者必须共用一张注册表。**
Salesforce 的校验规则与 Apex `addError` 能在同一保存流程共存，是因为二者都被平台注册并纳入固定阶段；ServiceNow 的 before BR 与 ACL 也各占明确槽位。反之，Dynamics 业务规则虽「声明式」，官方 FAQ 却写明其**在客户端运行、不在 Dataverse 内执行**，API/导入写入无法被强制——声明式若无服务端执行点，就是假约束。

**4. 事务与幂等是内核契约，不能下放给 handler 自觉。**
D365 用 PreValidation（事务外）/PreOperation（事务内）/PostOperation（事务内、可异步）表达边界；Salesforce 显式区分「存库未提交」与「提交后逻辑」；Temporal 要求 Activity 幂等以承受重试；ServiceNow 官方警告异步 BR 可能乱序、互相覆盖。由此：事务开启/提交、幂等键生成、提交后队列必须由 Kernel 统一持有。

**5. Temporal/Camunda 适合做「跨系统长流程」，不适合当单库动作内核。**
Temporal 的核心是确定性重放，业务分支写成代码并受确定性约束；Camunda 的补偿边界事件/Saga 面向「无法回滚的外部步骤」。把每个 CRUD 动作都塞进 BPMN 或工作流引擎，会带来部署、版本迁移、调试三重成本。合理边界：内核内同步动作走 DB 事务；跨系统编排另接流程引擎，并以 outbox 衔接。

## ④ 对本项目 P3 的 8 条具体启示

1. **固定六阶段**：`resolve → guard → prepare → execute → effect → receipt`，顺序不可声明。现有 `action_runtime` 只声明「阶段内扩展」，不声明阶段本身；Kernel 源码中禁止出现业务对象名。
2. **`action_runtime` 最小新增闭集**：`transitions`、`effects[]`、`idempotency{key,scope}`、`tx: required|none`、`receipt: standard`。`effects` 每项只允许 `{action_ref, on: success|failure, order, async}`，禁止 inline code/表达式。
3. **统一回执 envelope**：handler 只返回 `data`；Kernel 包装 `{ok, code, message, data, warnings, effects[], state, trace_id}`，错误码必须引用枚举（进 `declaration_schema`），禁止 handler 自由文本充当契约。
4. **ID 解析唯一入口放在 prepare**：支持 `id / business_key / ref` 三种入参，解析失败返回 4xx 而非 500；解析结果写入执行上下文，handler 禁止自行拼主键查询。
5. **用户上下文只由 Kernel 注入**：tenant/user/roles/trace 与既有 `org_scope.param_field` 统一，handler 不得读取全局 session；`permission` 校验前移到 guard 阶段并留审计。
6. **transitions 从 `states` 派生并由 Kernel 前置校验**：执行前校验 `(current_state, action_ref)` 合法性；guards 按声明序 fail-fast，回执带 `failed_guard`，保证「为什么被拒」可解释而非仅 403。
7. **effects 分两类**：同事务内按 `order` 升序执行、任一失败整体回滚；外部 HTTP/通知必须 `async` + outbox，提交后执行，幂等键=`action_ref + instance_id + version`。
8. **加载期 fail-closed + 运行期防漂移**：引用不存在的 action/field/state 直接拒绝加载（扩展现有 `platform_check --actions`）；发布时记录元数据 hash，运行期 action 未注册返回 422，不落到 500。

## ⑤ 反模式清单

- **隐式顺序**：靠 order=100 步长约定、同事件多扩展无序（SN/SF 官方均承认）。
- **客户端校验冒充服务端约束**：D365 业务规则不在 Dataverse 内执行，API 写入绕过。
- **元数据与代码双事实源漂移**：Odoo Studio 的 DB 定制升级需专用 upgrade script；Frappe `override_doctype_class` 全量替换、多应用互相覆盖；Odoo 字段与方法同名会静默覆盖。
- **把代码写进配置**：Odoo Server Action 存 Python 源码、公式/表达式膨胀，难测难回滚。
- **事务内调用外部系统**：无幂等、无补偿，失败即半成品。
- **错误模型自由文本**：上层无法程序化处理，只能字符串匹配。
- **过度 DSL**：用 BPMN/工作流引擎承载单库 CRUD，调试与版本迁移成本反超收益。
- **无版本/无回放**：元数据发布覆盖式变更，无法回答「当时为什么这样执行」。

## ⑥ 参考资料

**官方文档（已抓取正文）**
- Salesforce《Triggers and Order of Execution》 https://developer.salesforce.com/docs/atlas.en-us.apexcode.meta/apexcode/apex_triggers_order_of_execution.htm
- Salesforce《Understanding Metadata API》 https://developer.salesforce.com/docs/atlas.en-us.api_meta.meta/api_meta/meta_intro.htm
- Microsoft《Event framework in Dataverse》（四阶段与 Execution Order） https://learn.microsoft.com/en-us/power-apps/developer/data-platform/event-framework
- Microsoft《Create a business rule for a table》（scope 与「客户端执行」FAQ） https://learn.microsoft.com/en-us/power-apps/maker/data-platform/data-platform-create-business-rule
- ServiceNow《Classic Business rules》（when/order/async 乱序警告，官方文档仓库） https://github.com/ServiceNow/ServiceNowDocs/blob/australia/markdown/api-reference/business-rules-classic/c_BusinessRules.md
- ServiceNow《Build logic》（官方开发者指南，BR 使用建议） https://developer.servicenow.com/dev.do#!/guides/xanadu/now-platform/pro-dev-guide/pd-build-logic
- Odoo《ORM API》 https://www.odoo.com/documentation/18.0/developer/reference/backend/orm.html
- Odoo《Actions》（Server/Automated Actions 类型） https://www.odoo.com/documentation/18.0/developer/reference/backend/actions.html
- Odoo《Upgrade a customized database》（noupdate/upgrade script） https://www.odoo.com/documentation/saas-17.2/developer/howtos/upgrade_custom_db.html
- Frappe《Controllers》（生命周期钩子表） https://docs.frappe.io/framework/user/en/basics/doctypes/controllers
- Frappe《Hooks》（`override_doctype_class` 冲突警告） https://docs.frappe.io/framework/user/en/python-api/hooks
- ERPNext《Workflows》（state/transition/role/condition） https://docs.frappe.io/erpnext/v13/user/manual/en/setting-up/workflows
- Temporal《Workflow Definition》（确定性） https://docs.temporal.io/workflow-definition
- Temporal《Core application》（Activity 幂等与重试） https://docs.temporal.io/develop/typescript/core-application
- Camunda《Compensation》 https://docs.camunda.io/docs/next/components/modeler/bpmn/compensation-handler/
- Camunda《Workflow patterns》（Saga/补偿适用边界） https://docs.camunda.io/docs/8.9/components/concepts/workflow-patterns/
- SAP 官方 GitHub 教程（Week3 unit2/unit5：managed、lock、etag、numbering、determinations/validations/actions） https://github.com/SAP-samples/abap-platform-rap-opensap

**二手资料（仅用于补充 SAP 语义）**
- SAP EWM Help《Behaviour Definition in SAP RAP》 https://www.sapewmhelp.com/question-category/rap/page/2/
- SAP Community RAP 专题（官方社区入口） https://pages.community.sap.com/topics/abap/rap
- Odoo 定制升级成本分析（Studio vs 自定义模块） https://www.noordev.com/blog/odoo-customization/

**未获取到官方资料**
- SAP Help 门户 `help.sap.com/docs/abap-cloud/abap-rap/behavior-definition`、`behavior-implementation`：页面为 JS 渲染，抓取返回空，未能取得官方正文；RAP 结论以 SAP 官方 GitHub 教程 + 二手资料交叉验证，managed/unmanaged 细节标注为二手。
- ServiceNow Flow Designer / State Model 官方页面同为 JS 渲染未取得正文；表内 Flow Designer 描述基于官方 Business Rules 文档中「新自动化改用 Workflow Studio」的迁移指引，未逐条验证 Flow 运行时细节。

## 12. 第二轮补充研究（2026-11-23）

> 本节只做对标与建议，不改 spec 结论；若建议与 spec 冲突，以 spec 待评审为准。
> 补第一轮未覆盖的 A–H 方向（Oracle / NetSuite / Workday / Power Platform 细化 / Camunda 细化 / 事件驱动自动化 / AI Agent / ALM 治理），每条结论附官方链接，未取得官方正文的标「待核」。

### 12.1 问题 1：声明与脚本的边界怎么划

| 产品 | 声明面 | 脚本位 | 脚本受什么约束 |
|---|---|---|---|
| **Oracle Fusion** | Application Composer 的对象、字段、校验规则、页面布局；必须在 sandbox 内改 | Groovy「服务器脚本」：validation rules / triggers / object functions | 脚本挂在具体对象元数据下由平台执行；不在活跃 sandbox 内多数功能不可用，改动经 publish 上主线 |
| **NetSuite** | SDF 项目：custom object / 字段 / 脚本部署均为 XML 文件 | SuiteScript 文件被 SDF 对象引用，随项目一起部署 | `project:deploy -v` 先客户端校验；含账号专有值默认拒绝部署；安装脚本在目标账号执行 |
| **Dataverse** | 业务规则、计算/汇总字段、工作流、Custom API 消息定义 | Plug-in / Custom API 背后的代码 | 官方明确「能用声明先用声明，声明不满足才用 plug-in」；同步 plug-in 阻塞事务且有硬超时 |
| **Workday** | BPF 步骤 + 条件规则（可复用、AND/OR）、计算字段 | 无内联脚本位，复杂逻辑走集成/扩展 | 计算字段运行时解析；条件规则必须能用业务对象上的字段表达 |

**结论**：四家都留脚本位，但没有一家把源码**内联**进流程/动作声明；脚本一律是「命名、可寻址、随元数据一起版本化」的单元。我们的 `action_runtime.handler` 已经是脚本位，缺的不是位，而是单元契约：输入/输出 schema、超时、只读边界、执行沙箱。**不建议**做在线 Groovy/JS 编辑——Oracle 的 Groovy 有平台级 sandbox 与 MDS 隔离，我们没有对应能力，开放即等于 Odoo Server Action 反例。

### 12.2 问题 2：动作/流程的版本化与环境晋级，最小可行方案

| 产品 | 机制 | 可提炼的最小要素 |
|---|---|---|
| Oracle | sandbox 隔离改动 → publish 到主线元数据；跨环境靠导出（早期版本为 XML/MDS + ZIP，25C 现行路径**待核**） | 环境隔离 + 显式 publish |
| NetSuite | SDF 项目即可 diff 的文件树；validate → deploy，部署内容由 `deploy.xml` 决定 | 制品 = 文件树 + 校验闸门 |
| Dataverse | 非托管层（开发、入源码管理）→ 导出托管 → 导入测试/生产；层叠：系统层 < 托管层（后装在上）< 非托管层（永远最高） | 不可变制品 + 分层覆盖 |
| ServiceNow | Update Set：一个中小任务一个 set；Complete 后 retrieve / preview / commit；大 set 难评审、易冲突 | 变更批次 + commit 历史 |
| Salesforce | Change Set 先 Validate 再 Deploy；Metadata API `checkOnly` 只校验不落库 | validate 与 deploy 分离 |
| Camunda | 部署生成新版本，运行中实例不自动迁移；8.10 起支持文件级版本 | 版本固定 + 显式迁移 |

**建议（P0）**：最小方案 = 「声明集快照 + 校验闸门 + 指针切换」，不是 transport 容器。
- 每次发布生成 `declaration_set{version, files[{path, sha256}], schema_version, created_at}`，写入后不可变；
- `platform_check --strict` 充当 check-only 闸门；发布只做「切 active 指针」，回滚 = 切回旧指针；
- 版本号 `YYYY.MM.DD-N` 与 git tag 对齐；receipt 记录 `declaration_version`，让运行期能回答「当时按哪版执行」。
- 不做：SAP 式跨系统传输层、Dataverse 式多层覆盖（我们单库单仓，层叠只会增加解释成本）。

### 12.3 问题 3：沙箱试运行 / dry-run / 仿真值不值得做

| 级别 | 做法 | 厂商实例 | 成本 | 建议 |
|---|---|---|---|---|
| L0 静态校验 | 只校验声明与引用完整性 | 我们的 `platform_check`；NetSuite `-v`；Dataverse Solution Checker（**待核**） | 低 | 已有，保持 |
| L1 check-only | 在目标环境完整走一遍校验，不落任何数据 | Salesforce `checkOnly` / `sf project deploy validate`；NetSuite「Validate Project Against Account」 | 低 | **P0 纳入发布闸门** |
| L2 事务内试跑后回滚 | 真执行、强制 rollback，返回「将会发生什么」 | 需自建（Kernel dry_run + savepoint） | 中 | **P1，仅高风险动作** |
| L3 影子/仿真 | 双跑对比、流程仿真 | Camunda 建模期仿真（**待核**）、Oracle sandbox 属环境级隔离而非请求级 | 高 | 不做 |

**建议**：dry-run 必须复用同一 Kernel 代码路径（禁止另写一份校验逻辑，否则必然漂移）；强制 `tx` 回滚，`effects` 中 async 全部跳过，回执带 `dry_run: true`。价值不在「再检查一遍」，而在「让审批人看到将发生什么」。

### 12.4 问题 4：决策表与 12 操作符 Guard DSL 的关系

| 维度 | 单条 guard（现状） | 决策表 |
|---|---|---|
| 表达单元 | 一个 assert，pass/fail | 多规则 × 多输入，含命中策略（first/unique/priority/collect） |
| 典型场景 | 「有效期 ≥ 报价日」 | 「客户等级 × 金额区间 × 区域 → 审批档位」 |
| 厂商 | Workday 条件规则（可复用、AND/OR） | Camunda DMN 决策表；ServiceNow Decision Builder（可先测试再发布新版本） |

**升级信号**（满足任一即考虑）：① 同一 `(action, state)` 下 guards ≥ 8 条且条件互相重叠；② 形态是「多输入选一档」而非单条不变量；③ 业务方要求自己维护规则。
**建议（P2）**：扩为 `guards[].rules[]` + 固定 `hit_policy: first` + 单输出 `{pass, reason}`；12 操作符直接做单元格条件。**不引入 DMN 引擎**：我们要的是可评审的规则表，不是完整类型系统与表达式语言。

### 12.5 问题 5：动作级可观测性

| 指标 | 类型 | 标签 | 回答什么 |
|---|---|---|---|
| `action_executions_total` | counter | action, kind, status(ok/rejected/error) | 失败率、拒绝率 |
| `action_duration_seconds` | histogram | action, kind | P50/P95 耗时 |
| `action_guard_rejections_total` | counter | action, failed_guard | 哪条守卫最常拦 |
| `action_idempotency_hits_total` | counter | action | 重试/重复提交规模 |
| `effect_executions_total` | counter | effect, status, async | 副作用健康度 |
| `action_outbox_backlog` | gauge | topic | 异步积压 |

**厂商做法**：Camunda 暴露 Prometheus 指标（自管 `/actuator/prometheus`，SaaS 有 Cluster Metrics endpoint）；Dataverse 要求 plug-in 通过 ILogger 写 Application Insights；命名遵循 OpenTelemetry 约定（不带单位后缀、避免高基数标签）。
**建议（P1）**：每动作写一条结构化事件到 `action_events`（action_ref、declaration_version、state_before/after、duration、failed_guard、effects），指标由该表聚合派生；`trace_id` 只进日志不进标签；禁止把 `instance_id` 当标签。

### 12.6 问题 6：元数据变更本身要不要审计与审批

| 产品 | 元数据变更记录 | 晋级闸门 |
|---|---|---|
| SAP | 变更须挂 transport request 才能离开开发系统（细节**待核**） | 传输层强制 |
| ServiceNow | Update Set 记录变更集与 commit 历史 | Complete → 评审 → 下一环境 retrieve |
| Salesforce | Setup Audit Trail 记录配置类变更（保留 6 个月，可导出） | Change Set 的 validate/deploy 分离 |
| Dataverse | 解决方案版本与分层可追溯到发布包 | 托管/非托管 + 发布者 |

**建议（P1）**：要审计，但审计对象是「声明集快照」而非逐个 YAML。
- `meta_change_log(id, version, actor, files[{path, sha256, diff_summary}], approved_by, published_at, rollback_of)` 由发布脚本自动写入，不靠人工登记；
- 审批留在 PR 层（已有 git 评审），系统内只保留一条硬闸门：**未审批快照不可置为 active**；不要再造第二套审批工作流；
- 与业务 `audit_log` 明确分工：前者记「谁把哪版声明推上生产」，后者记「谁改了哪条业务数据」。

### 12.7 问题 7：AI Agent 的动作声明，我们缺什么

| 字段 | MCP / OpenAI / Anthropic | Agentforce | 我们 action_runtime |
|---|---|---|---|
| 描述 | `description`（模型据此选工具）；OpenAI `strict:true` 强制遵循 schema | 动作来自 Flow/Apex/prompt/API，带自然语言说明 | 缺（只有 handler 引用） |
| 输入 schema | MCP `inputSchema`；Anthropic `input_schema` | 动作输入映射 | 缺（permission 不是入参契约） |
| 输出 schema | MCP `outputSchema`（可选）；结构化结果 | 输出存变量，可选是否允许 LLM 展示 | 缺 |
| 副作用语义 | `readOnlyHint / destructiveHint / idempotentHint / openWorldHint` | 动作类型区分 | 缺（只有 tx/idempotency） |
| 确认策略 | destructive 提示确认；MCP 用户交互模型要求支持人工介入 | 会话内确认 | 缺 |
| 限流 | 平台侧分级限速（Stripe：live 100/s、sandbox 25/s、单端点 25/s 为业界参照） | — | 缺 |
| 计量/成本 | Joule 托管运行时自带 metering（口径**待核**） | — | 缺 |
| 暴露面 | 工具可被任意 client 调用 | 仅 subagent 内 | 缺（无 UI/agent/webhook 区分） |

**建议（P0/P1）**：`action_runtime` 扩一个**声明闭集**，不含任何逻辑：

```yaml
- name: submit
  description: 提交销售订单（人类与 LLM 共用）
  input_schema: {...}        # JSON Schema，同时生成 OpenAPI / UI / Agent 工具清单
  output_schema: {...}
  side_effect: write         # read_only | write | destructive
  confirmation: none         # none | required
  rate_limit: {per_minute: 60, scope: user}
  timeout_ms: 5000
  exposure: [ui, agent]
```

- `confirmation: required` 必须由 Kernel 在 guard 阶段强制（返回 `E_CONFIRMATION_REQUIRED` + confirm_token），不能只靠前端弹窗——Dynamics 教训：客户端校验即假约束；
- 三个 schema 字段同时是 OpenAPI 与 Agent 工具清单的唯一来源，避免出现第三份契约；
- MCP 官方明确 annotations 只是 hints、默认不可信，因此 `side_effect` 必须由服务端实际行为兜底，不能仅声明。

### 12.8 问题 8：异步长事务与补偿（Saga）

| 能力 | Camunda / Temporal | 我们（outbox + 幂等键） |
|---|---|---|
| 投递保证 | 作业重试 + 状态持久化 | at-least-once + 幂等消费 |
| 版本固定 | 新部署生成新版本，实例不自动迁移 | 无（运行中动作无版本概念） |
| 补偿 | 补偿边界事件 + 补偿处理器，显式声明 | 无，失败靠人工/对账 |
| 编排 | 显式流程定义 + job worker 按 type 订阅 | effects 同事务按 order |

**差距 3 点**：① 执行的声明版本不可追溯；② 外部副作用失败后无自动反向动作；③ 跨动作 saga 无载体。
**建议**：P1 补「执行快照」（receipt + `action_events` 记 `declaration_version`）；P2 补 `effects[].compensation: {action_ref}`，只允许 async effect 声明，语义 = 同幂等键的反向动作。**坚持正向恢复优先**：补偿只用于不可回滚的外部调用（扣款、发运），单库失败继续用事务回滚；不做 BPMN 引擎与任意步骤编排。

### 12.9 缺口 → 优先级 → 落地形态 → spec 章节

| # | 缺口 | 优先级 | 建议落地形态 | spec 章节 |
|---|---|---|---|---|
| 1 | 声明集版本化与 check-only 晋级 | P0 | `declaration_set` 快照 + active 指针 + `platform_check --strict` | §6 / §7 / §9 |
| 2 | 动作描述与输入/输出 schema | P0 | `action_runtime` 增 `description/input_schema/output_schema`，派生 OpenAPI 与 Agent 清单 | §6 |
| 3 | 执行版本可追溯 | P1 | receipt + `action_events` 记 `declaration_version` | §5.1 / §10 |
| 4 | 动作级指标与事件 | P1 | `action_events` 表 + OTel 命名指标派生 | §10 |
| 5 | 元数据变更审计与审批 | P1 | `meta_change_log` + 「未审批快照不可 active」 | §9 |
| 6 | dry-run（L1/L2） | P1 | Kernel `dry_run` + 强制回滚，复用同一代码路径 | §8 |
| 7 | side_effect / confirmation / rate_limit | P1 | `action_runtime` 闭集扩展；confirmation 由 guard 强制 | §6 / §5.3 |
| 8 | 脚本逃生舱规范 | P1 | handler 视为注册单元：schema + 超时 + 只读边界，禁 inline | §4.1 / §5.4 |
| 9 | 决策表升级路径 | P2 | `guards[].rules[]` + first-match 单输出，不引 DMN | §5.3 |
| 10 | 补偿声明 | P2 | `effects[].compensation` 仅 async | §5.4 |
| 11 | OpenAPI 全量由声明生成 | P2 | 从 input/output schema 派生，禁止手写 | spec 尚未定义（并入 §12 开放问题） |

### 12.10 五个最容易做偏的地方

1. dry-run 写成第二套校验逻辑 → 必须复用 Kernel，否则与真实执行漂移。
2. 为「业务可维护」开放在线脚本编辑 → 只开放注册单元（我们无 Oracle 级 sandbox）。
3. 决策表一步做 DMN 全语义（多 hit policy + 类型系统）→ 先 first-match 单输出。
4. 用 `instance_id` 做指标标签 → 高基数打爆时序库，只进日志。
5. 元数据审批再造工作流 → 与 PR 审批双轨，最终无人信；系统只做 active 指针硬闸门。

### 12.11 本轮新增来源

- **Oracle**：[Server Scripts（Groovy 三类脚本）](https://docs.oracle.com/en/cloud/saas/applications-common/24b/oacex/server-scripts.html)、[Groovy Scripting Reference 25C](https://docs.oracle.com/en/cloud/saas/applications-common/25c/cgsac/groovy-scripting-reference.pdf)、[Sandboxes 概览 25C](https://docs.oracle.com/en/cloud/saas/applications-common/25c/oaext/configuring-and-extending-applications.pdf)、[Application Composer 26B](https://docs.oracle.com/en/cloud/saas/applications-common/26b/oacex/configuring-applications-using-application-composer.pdf)、[定制生命周期（XML/MDS 沙箱，11g 旧版）](http://docs.oracle.com/cd/E29597_01/fusionapps.1111/e16691/fa-cust-extend-lifecycle.htm)
- **NetSuite**：[project:deploy](https://docs.cloud.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_156044636320.html)、[账号专有值校验](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_1528397245.html)、[SDF 安装脚本](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_1548438348.html)
- **Workday**：[Business Process Framework](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/business-process-framework.html)、[Calculated Fields](https://doc.workday.com/workday-education/en-us/course-manuals/workday-reporting/calculated-fields.html)、[CF FAQ](https://doc.workday.com/admin-guide/en-us/manage-workday/tenant-configuration/calculated-fields/faq--calculated-fields.html)
- **Power Platform**：[Plug-ins（声明优先官方提示）](https://learn.microsoft.com/en-us/power-apps/developer/data-platform/plug-ins)、[Custom API](https://learn.microsoft.com/en-us/power-apps/developer/data-platform/custom-api)、[业务逻辑选型](https://learn.microsoft.com/en-us/power-apps/maker/data-platform/processes)、[解决方案分层](https://learn.microsoft.com/en-us/power-apps/maker/data-platform/solution-layers)、[解决方案 ALM 概念](https://learn.microsoft.com/en-us/power-platform/alm/solution-concepts-alm)、[解决方案生命周期](https://learn.microsoft.com/en-us/power-apps/maker/data-platform/solutions-overview)
- **ServiceNow**：[Update Set 规划指南（官方文档仓库）](https://raw.githubusercontent.com/ServiceNow/ServiceNowDocs/yokohama/markdown/application-development/system-update-sets/get-started-update-sets.md)、[Decision Builder](https://raw.githubusercontent.com/ServiceNow/ServiceNowDocs/australia/markdown/build-workflows/workflow-studio/exploring-decision-builder.md)、[测试决策表](https://raw.githubusercontent.com/ServiceNow/ServiceNowDocs/australia/markdown/build-workflows/test-decision-table-in-decision-builder.md)、[AI Agent Studio（legacy）](https://www.servicenow.com/docs/r/intelligent-experiences/na-ai-agents.html)
- **Salesforce**：[DeployResult.checkOnly](https://developer.salesforce.com/docs/atlas.en-us.248.0.api_meta.meta/api_meta/meta_deployresult.htm)、[CLI project deploy validate](https://developer.salesforce.com/docs/platform/salesforce-cli-reference/guide/cli_reference_project_deploy_validate.html)、[开发生命周期 PDF（Change Set）](https://resources.docs.salesforce.com/196/latest/en-us/sfdc/pdf/salesforce_development_lifecycle.pdf)、[安全指南 PDF（Setup Audit Trail）](https://resources.docs.salesforce.com/260/latest/en-us/sfdc/pdf/salesforce_security_impl_guide.pdf)、[Agentforce Actions](https://developer.salesforce.com/docs/ai/agentforce/guide/ascript-ref-actions.html)、[Agentforce 动作类型](https://developer.salesforce.com/docs/ai/agentforce/guide/get-started-actions.html)
- **Camunda**：[Job workers（按 type 订阅）](https://docs.camunda.io/docs/components/concepts/job-workers/)、[Service tasks](https://docs.camunda.io/docs/components/modeler/bpmn/service-tasks/)、[8.10 版本化模型](https://docs.camunda.io/docs/reference/announcements-release-notes/8100/whats-new-in-810/)、[DMN 决策表](https://docs.camunda.io/docs/8.9/components/modeler/dmn/decision-table/)、[组件指标](https://docs.camunda.io/docs/self-managed/operational-guides/monitoring/metrics/)
- **事件驱动自动化**：[Shopify Flow 基础（trigger/condition/action）](https://help.shopify.com/en/manual/shopify-flow/getting-started)、[Flow Triggers](https://help.shopify.com/en/manual/shopify-flow/reference/triggers)、[Stripe 幂等键](https://docs.stripe.com/api/idempotent_requests)、[Stripe 限流](https://docs.stripe.com/rate-limits)、[Stripe 错误与重试](https://docs.stripe.com/error-low-level)、[Zuora Workflow（含人工任务）](https://docs.zuora.com/en/zuora-platform/extensibility/workflow/workflow-overview)
- **AI Agent 规范**：[MCP Tools（inputSchema/outputSchema/annotations）](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)、[MCP 工具注解概念（四个 hint）](https://modelcontextprotocol.io/docs/concepts/tools)、[MCP 注解风险说明](https://blog.modelcontextprotocol.io/posts/2026-03-16-tool-annotations/)、[OpenAI Function calling（strict / parallel_tool_calls）](https://platform.openai.com/docs/guides/function-calling)、[Anthropic Tool use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/overview)、[Anthropic Define tools（tool_choice）](https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools)
- **SAP AI / 观测规范**：[Joule Skills 与 Joule Studio](https://architecture.learning.sap.com/docs/golden-path/ai-golden-path/build-and-deliver/joule-skills)、[SAP AI Agent 架构（Joule Studio）](https://architecture.learning.sap.com/docs/ref-arch/219c07)、[OpenTelemetry 指标命名](https://opentelemetry.io/docs/specs/semconv/general/naming/)

**待核清单**
- SAP Change and Transport System（CTS）官方 Help 未抓取成功，transport request 的强制语义仅按业界通识表述，细节待核。
- Oracle 25C 下跨环境迁移定制的现行路径（旧版为 XML/MDS + sandbox 导出 ZIP），以最新文档为准。
- Camunda 8.x 的流程仿真能力与「实例版本固定」原文未取得正文，仅按版本化发布说明推断。
- Dataverse Solution Checker、Joule 的 metering 计量口径、ServiceNow AI Agents 的动作确认/审批细节、Workday Extend 是否提供脚本位：均待核。
