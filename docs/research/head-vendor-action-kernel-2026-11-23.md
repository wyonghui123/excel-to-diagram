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
