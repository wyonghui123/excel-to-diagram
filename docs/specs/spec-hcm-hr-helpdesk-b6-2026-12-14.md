# HCM B6 HR 工单（HR Help Desk）规格

- 版本：v1.10（2026-12-17）
- 状态：已落码（2026-12-17 回填）——T1–T10 全部落码，提交 `8bef7fbd`…`1aa6232c`（T1 `v569` / T3 `v571` 迁移）；测试实际路径与命名见 T10 与 §11
- 范围：HCM Phase B6「HR 工单」——员工问询/事务异常/投诉申诉的受理、处理、SLA、知识库与满意度
- 对标依据：[research-hcm-hr-helpdesk-b6-2026-12-14.md](research-hcm-hr-helpdesk-b6-2026-12-14.md)（Oracle Fusion Help Desk / Workday Help，16 条来源）
- 上游：[roadmap-hcm-2026-12-10.md](roadmap-hcm-2026-12-10.md) B6；平台既有 [Case 规格](spec-platform-case-2026-11-19/spec.md)、[共享服务中心对象模型](spec-shared-service-center-object-model-2026-10-31.md)
- 定位：**复用平台 `case` 内核，只补 HR 受理配置、消息层、知识库与自助入口**；不新增工单头对象、不新建任务/审批模型

---

## §0 决策摘要（进入落码前已拍板）

| # | 决策 | 结论 |
|---|---|---|
| D-B6-01 | 工单头 | **复用 `case` + `case_type`**，不建 `hr_ticket`；HR 类型以 `case_type.domain='hr'` 识别（同步在 `case_type.domain` 枚举中新增 `hr`） |
| D-B6-02 | 事务类请求 | 证明开具/信息变更等继续走 `service_request` + 目录项；case 只承载问询/异常/投诉/申诉 |
| D-B6-03 | 服务组/队列 | `case_type.code` + `case.org_id` + `owner_user_id`；队列 = 「未分配 + 类型 + 组织」既有筛选，不建 queue 对象 |
| D-B6-04 | 消息层 | 新增通用 `case_message`（`visibility=PUBLIC/INTERNAL`），员工回复与内部备注**分域存储** |
| D-B6-05 | 知识库 | 新增 `kb_article`；分类用枚举 `kb_article_category`，不建分类表；工单关联复用 `case_link` |
| D-B6-06 | SLA | `case.due_at` 表示解决时限；新增可选 `first_response_due_at` / `first_responded_at` 表示首响；**改派不重置**；期限在建单时固化 |
| D-B6-07 | On Hold | 复用 `holds(object_type='case')`；一期**只暂停提醒，不自动延长 due**（需延长由主管手工改期） |
| D-B6-08 | 机密工单 | `case.confidential`（布尔，默认 false），仅 `case:view_confidential` 可读，禁止跨组共享 |
| D-B6-09 | 满意度 | `case.csat_score` / `csat_comment` / `csat_submitted_at`，解决后一次提交，不建问卷引擎 |
| D-B6-10 | 渠道 | 一期仅门户（员工自助 + HR 代理建单）；不做邮件入站、IM、Assistant、SMS |
| D-B6-11 | 任务与审批 | 处理动作复用 `tasks`（升级/审批时才生成），不建 `hr_task`；工单本身不生成任务 |
| D-B6-12 | 状态机 | `case.status` 用平台固定枚举；HR 业务阶段放 `case.stage`，由 `case_type.stages` 配置，二者一致性由 `CaseService` 统一 |
| D-B6-13 | 自动关闭/重开 | `case_type.config.close_after_days`（默认 7）自动关闭；`reopen_days`（默认 7）内可重开 |
| D-B6-14 | 知识关联 | 「相关文章」按同分类取已发布 3 篇；不做语义推荐；工单引用文章写 `case_link(relation='knowledge_article', object_type='kb_article')`（`case_link.relation` 枚举同步新增该值） |
| D-B6-15 | CSAT/报表口径 | 首响/解决是否超时由时间戳运行时计算（不落超时布尔列）；FCR/自助解决率**不做** |
| D-B6-16 | AI 就绪总原则 | 一期**不做 AI 功能**，但知识库必须做成「可被机器安全消费的政策对象」：稳定 ID、版本、内容 hash、Markdown、可下推敏感级、有效期、反馈事件、来源留痕（见 [KB AI 研究](research-hcm-kb-agentic-ai-2026-12-14.md)） |
| D-B6-17 | 知识敏感级 | `kb_article.sensitivity ∈ {PUBLIC, INTERNAL, HR_ONLY, CONFIDENTIAL}`，**检索 SQL 前置过滤**，不允许只做 UI 遮蔽；员工侧仅 `PUBLIC/INTERNAL` |
| D-B6-18 | 反馈事件化 | 新增 `kb_article_feedback`（`helpful` / `reason_code` / `query_text` / `source`）；文章上有用性计数改为读时聚合，不落可写汇总列 |
| D-B6-19 | 内容溯源 | 新增 `content_hash` / `reviewed_by` / `reviewed_at` / `ai_generated`（默认 false，先留字段）；`summary` 必填且要求「一句话结论 + 适用范围」 |
| D-B6-20 | AI 红线 | 不做向量库/GraphRAG/agent runtime/自动发布；二期 RAG 必须「带引用、权限前置、supervised 执行」；**AI 不输出录用/晋升/绩效等雇佣决策建议**（EU AI Act 高风险边界） |
| D-B6-21 | 权限归属 | 权限码必须挂在真实对象上：统一用 `case:*` / `kb_article:*` / `case_message:*`，**不引入虚构的 `hr_case` 对象权限** |
| D-B6-22 | 渠道单一事实 | 请求人 = `case.opened_by`；渠道 = 新增 `case.channel`（枚举 `case_channel`）；**不再用 `source_object_type` 或 `remark` JSON 表达渠道/请求人** |
| D-B6-23 | 分类单一事实 | 工单分类 = `case.reason_code`，取值由 `case_type.reason_enum_type_id` 约束；`case_type.config.kb_category` 声明「工单类型 → 文章分类」映射；**不再有建单 `category_code` 入参** |
| D-B6-24 | 配置单一事实 | 每个 HR 类型的 SLA/关闭/重开口径只写在 `case_type.config`（建单时固化到 `due_at`/`first_response_due_at`）；全局参数只保留扫描间隔与 CSAT 总开关，**不设第二套默认值** |
| D-B6-25 | 单一写入口 | 状态/阶段/责任人/解决/关闭/重开/CSAT/SLA 时间戳只能由 `CaseService` 或 HR 动作写入；列表内联编辑禁用这些字段（见 §2.8） |
| D-B6-26 | 元数据声明位置 | 字段/枚举/权限/动作/UI 声明在 BO YAML；表/列/索引/业务种子行（`case_type`）在迁移；**同一事实不得在 YAML 与迁移各写一份**（见 §7.1） |
| D-B6-27 | 通用页面与入口 | **不建 HR 专用页面、路由或页面组件**：工单工作台复用通用 `case` 对象页，知识库管理复用通用 `kb_article` 对象页，员工帮助中心是通用自助页。菜单入口由 BO `ui_view_config.menu` 声明经既有 `MenuAutoGenerator` 生成（**不手写菜单 SQL**）；域入口（如“HR 服务台 / HR 工单”）只是同一 `case` 通用页面的**预设视图**（按 `case_type.domain`/类型码筛选），入口名称是菜单数据而非代码分支（见 §5.1） |
| D-B6-28 | 元数据驱动 UI 单一事实 | 列/筛选/详情分区/动作展示/标记/内联编辑白名单只来自 `ui_view_config`；动作可用性（`enabled/reason`）只来自 `case_type.config.allowed_actions` + `HelpdeskService.available_actions`（员工侧由自助 API 下发）；可建单类型与推荐分类只来自 `case_type` 行及 `case_type.config.kb_category`；前端**不硬编码 `domain='hr'`、状态、分类、可见性**，不维护第二份 UI 白名单 |
| D-B6-29 | 自助入口通用 | `/self/help`、`/self/help/cases` 是通用自助帮助中心（按登录人隔离、仅 PUBLIC 消息），不是 HR 专属页；入口展示名/可建类型/分类来自菜单声明与 `case_type` 配置，其他内部服务台新增 `case_type` 后可直接复用同一自助界面 |

---

## §1 背景与目标

### 1.1 现状基线（代码核实）

| 能力 | 现状 | 复用方式 |
|---|---|---|
| 工单头 | `case`：`case_no` / `case_type_id`+`case_type_code` / `source_*` / `title` / `description` / `reason_code` / `severity` / `status` / `stage` / `owner_user_id` / `org_id` / `detected_at` / `opened_at`+`opened_by` / `due_at` / `resolved_*` / `closed_*` / `close_code` / `resolution_note` / `reopen_count` / `parent_case_id` | 直接复用；只加可选字段（见 §2.2） |
| 类型配置 | `case_type`：`code` / `domain` / `stages` / `default_severity` / `allowed_action_codes` / `approval_rules` / `due_days` / `action_due_days` / `verification_days` / `close_requires_verification` / `config` | 新增 HR 类型行；SLA/关闭/重开口径放 `config` JSON |
| 处置动作 | `case_action`（提出→审批→执行→完成，`executor_key` 指领域执行器） | 复杂处置（如补偿、改薪）走 `case_action`；普通回复/分派不走 |
| 任务/审批 | `tasks`：`type`/`status`/`priority`/`executor_type`/`due_at`/`sla` | 升级、审批、超期催办复用 |
| 附件 | `attachment_links` | `target_type='case'` / `'case_message'` / `'kb_article'` |
| 自助门户 | `self_service_api.py`：`/api/v1/self/catalog|requests|profile|benefits|attachments` | 新增 `/api/v1/self/help/*`，沿用 `_current_context` 与鉴权 |
| 知识库 | **无** | 新增 `kb_article` |
| 工单对话 | **无** | 新增 `case_message` |

### 1.2 对标结论（详见研究稿）

- Fusion：My Help 门户 + HR Service Requests（HRHD/ISR 隔离）+ Entitlements 的 First Response / Resolution 双里程碑 + 复用 B2B Service Knowledge。
- Workday：Case Management（单一 solver、状态+子状态、On Hold 暂停 SLA、7 天重开）+ Knowledge Management（草稿→评审→发布→过期）+ Domain 级权限与机密隔离 + CSAT。
- 共同最小闭环：主题必填、两级分类、严重度、来源、单一责任人、双 SLA、回复/内部备注分域、知识库生命周期、解决后满意度。

### 1.3 目标

1. 员工在自助门户完成「搜知识 → 建单 → 对话 → 关闭/重开 → 满意度」闭环。
2. HR 代理在工作台完成「队列认领 → 回复/内部备注 → 分派/升级 → 解决/关闭」，全程受权限与组织范围约束。
3. 知识库支持草稿/评审/发布/过期与有用性反馈，工单可引用文章。
4. 事务类请求仍走 `service_request`，不产生第二套请求模型。

### 1.4 不做（一期）

- 邮件入站/出站线程、IM/Assistant/SMS、Omnichannel 排队与坐席容量。
- 第二套工单/任务/审批模型；自建 BI；知识 AI 翻译/摘要。
- FCR、自助解决率（deflection）对外口径。
- 知识库 AI（问答/摘要/翻译/自动打标）与 agent 执行工单动作（二期按 research-hcm-kb-agentic-ai 路线再评估）。
- 候选人/外部非员工受理（B6 仅在职员工与 HR 代理）。

---

## §2 对象模型与单一事实源

### 2.1 复用与新增矩阵

| 实体 | 动作 | 说明 |
|---|---|---|
| `case` | **扩展**（可选字段） | 唯一工单头；HR 类型 `case_type.domain='hr'` |
| `case_type` | **配置** | 新增 HR 类型种子；SLA/关闭/重开/CSAT 放 `config` |
| `case_message` | **新增** | 员工可见回复与内部备注分域 |
| `kb_article` | **新增** | 知识文章 + 生命周期 + 反馈事件（有用率读时聚合） |
| `case_link` | **复用** | 工单 ↔ 知识文章 / 事务请求；`relation='knowledge_article'` / `'service_request'` |
| `case_action` | **复用** | 需要审批或领域执行的处置（补偿、改薪等） |
| `tasks` | **复用** | 升级/审批/催办任务 |
| `holds` | **复用** | On Hold 表达 |
| `attachment_links` | **复用** | 工单、消息、文章附件 |
| `service_request` | **复用** | 目录化事务请求，不合并 |

### 2.2 `case` 扩展字段（全部可空，其他域零行为变化）

| 字段 | 类型 | 语义 |
|---|---|---|
| `confidential` | boolean，默认 false | 机密工单；仅授权代理人可见 |
| `channel` | string(16) | 建单渠道 `PORTAL` / `AGENT`（枚举 `case_channel`）；请求人统一看 `opened_by` |
| `first_response_due_at` | datetime | 首次响应到期（建单时按 `case_type.config.first_response_hours` 计算并固化） |
| `first_responded_at` | datetime | 首个员工可见的代理人回复时间（只写一次） |
| `csat_score` | integer 1–5 | 满意度分值（解决后一次提交） |
| `csat_comment` | text | 满意度备注 |
| `csat_submitted_at` | datetime | 满意度提交时间 |

> 不新增 `sla_breached` 布尔列：首响/解决是否超时一律由时间戳比较运行时得出，避免双源。
>
> **T1 落码口径（2026-12-14）**：`confidential` / `kb_article.ai_generated` /
> `kb_article_feedback.helpful` 在 YAML 用 `integer` 0/1 承载（平台 schema lint
> LINT-6：新增 `boolean` 字段必须 `is_` 前缀；与 B2 `recontact_allowed` 同口径），
> 物理列仍是 `INTEGER`，语义与字段名不变；枚举字段统一补
> `value_help.source {type: enum, enum_type_id}` 以过 LINT-2（值集仍内联声明）。

### 2.3 `case_message`（新增）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键 |
| `case_id` | integer FK `cases.id` | 所属工单，`ON DELETE CASCADE` |
| `visibility` | string(16) | `PUBLIC`（员工可见）/ `INTERNAL`（内部备注），默认 `PUBLIC` |
| `direction` | string(16) | `EMPLOYEE` / `AGENT` / `SYSTEM` |
| `body` | text | 消息正文（必填） |
| `author_user_id` | string(64) | 作者用户 id（系统消息可为空） |
| `author_name` | string(120) | 作者名快照 |
| `created_at` | datetime | 创建时间 |
| `updated_at` | datetime | 更新时间（一期不开放编辑，保留字段） |

约束与索引：
- 索引 `idx_case_messages_case (case_id, created_at)`。
- `INTERNAL` 消息**不得**出现在自助 API、员工详情、任何员工可见导出/通知中；过滤在服务层与 API 层双重执行。
- 消息不改变 `case.status`；员工回复可将 `case.stage` 从 `waiting_employee` 回到 `in_progress`（服务层统一）。

### 2.4 `kb_article`（新增）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键 |
| `article_no` | string(32) | 编号，`number_sequences` 前缀 `KB`，唯一 |
| `title` | string(200) | 标题（必填） |
| `summary` | string(300) | 摘要（必填，发布时校验；要求「一句话结论 + 适用范围」，供列表/搜索/未来 AI 引用） |
| `body` | text | 正文（Markdown 子集；标题层级即未来 chunk 边界） |
| `category_code` | string(40) | 分类，枚举 `kb_article_category` |
| `sensitivity` | string(16) | `PUBLIC` / `INTERNAL` / `HR_ONLY` / `CONFIDENTIAL`，默认 `INTERNAL`；**检索前置过滤** |
| `status` | string(16) | `draft` / `in_review` / `published` / `archived` |
| `version` | integer | 版本号（每次发布 +1） |
| `content_hash` | string(64) | 正文字符串 hash（去重/重嵌入/审计） |
| `owner_user_id` | string(64) | 文章负责人 |
| `published_at` | datetime | 发布时间 |
| `expires_at` | datetime | 过期时间（到期提醒负责人复核） |
| `last_reviewed_at` | datetime | 最近复核时间 |
| `reviewed_by` | string(64) | 最近一次发布/复核人 |
| `ai_generated` | boolean | 是否 AI 生成/改写（默认 false，一期只留字段） |
| `view_count` | integer | 浏览计数（默认 0，缓存口径，可重建） |
| `created_at` / `updated_at` | datetime | 审计 |

约束与索引：
- `title` / `summary` 必填；`status='published'` 时 `published_at` 必填、`category_code` 必填、`summary` 非空。
- 索引 `idx_kb_articles_status_category (status, category_code, updated_at)`、`idx_kb_articles_expires (expires_at)`。
- 员工侧只返回 `status='published' AND sensitivity IN ('PUBLIC','INTERNAL') AND (expires_at IS NULL OR expires_at > now)`；该条件必须出现在检索 SQL，而非前端过滤。

#### 2.4.1 `kb_article_feedback`（新增）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键 |
| `article_id` | integer FK `kb_articles.id` | 文章，`ON DELETE CASCADE` |
| `helpful` | boolean | 有用/无用 |
| `reason_code` | string(32) | 枚举 `kb_feedback_reason`（内容过时/不适用/看不懂/找不到/其他） |
| `query_text` | string(300) | 用户当时的搜索词或问题原文（缺口挖掘原料，允许为空） |
| `source` | string(16) | `SEARCH` / `ARTICLE` / `CASE` |
| `user_id` | string(64) | 反馈人（可空） |
| `created_at` | datetime | 时间 |

约束：同一用户同一文章同一天只计一次（服务层幂等）；文章列表的有用率由本表**读时聚合**，不写回文章计数。

> `kb_article.view_count` 是浏览计数缓存，允许重建，不作为任何业务判定依据；有用率、反馈原因分布一律从 `kb_article_feedback` 聚合。

### 2.5 枚举（新增）

| 枚举 | 值 | 用途 |
|---|---|---|
| `kb_article_category` | `POLICY` 政策制度 / `BENEFITS` 福利 / `PAYROLL` 薪酬 / `ATTENDANCE` 考勤假期 / `TRAINING` 培训 / `OTHER` 其他 | 文章分类；工单类型到文章分类的映射见 `case_type.config.kb_category` |
| `kb_article_status` | `draft` / `in_review` / `published` / `archived` | 文章生命周期 |
| `kb_article_sensitivity` | `PUBLIC` 全员 / `INTERNAL` 内部员工 / `HR_ONLY` HR 专用 / `CONFIDENTIAL` HR 主管 | 检索前置权限标签 |
| `kb_feedback_reason` | `OUTDATED` 内容过时 / `NOT_APPLICABLE` 不适用 / `UNCLEAR` 看不懂 / `NOT_FOUND` 找不到 / `OTHER` 其他 | 反馈原因 |
| `kb_feedback_source` | `SEARCH` / `ARTICLE` / `CASE` | 反馈来源 |
| `case_channel` | `PORTAL` / `AGENT` / `IMPORT` / `API` | 建单来源，写入 `case.channel`（唯一渠道事实） |

> **声明方式**：字段级封闭集合（`kb_article_*` / `kb_feedback_*` / `case_channel` / `case_message.visibility|direction`）一律在 BO YAML 用内联 `enum_values`，不注册全局 `enum_type`、不写迁移种子；仅「可由管理员增删」的字典（如 `case_type.reason_enum_type_id` 指向的 HR 原因字典、`close_codes`）才用 `enum_type` 表。

### 2.6 状态机与阶段

`case.status`（平台固定，不扩展）：
`draft → open → in_progress → resolved → closed`，旁路 `cancelled`。

HR 阶段（`case.stage`，由 `case_type.stages` 声明）：

| stage | 语义 | 进入条件 | 离开 |
|---|---|---|---|
| `triage` | 待分诊 | 建单 | 认领/分派 → `assigned` |
| `assigned` | 已分派 | 有 `owner_user_id` | 首条代理人回复 → `in_progress` |
| `in_progress` | 处理中 | 代理处理 | 解决 → `resolved`；等待员工 → `waiting_employee` |
| `waiting_employee` | 待员工回复 | 代理请求补充信息 | 员工回复 → `in_progress` |
| `resolved` | 已解决 | 填写 `resolution_note` + `close_code`（若类型要求） | 自动/手工关闭 → `closed`；员工重开 → `in_progress` |

规则：
- **阶段与动作由元数据约束**：`case_type.stages` 声明阶段及顺序，`case_type.config.allowed_actions` 声明服务台允许的 BO 动作；`case_type.allowed_action_codes` 只承载 `case_action` 执行器码（服务台无处置动作 → 恒为空，避免 lint L12 误判）；服务层只按声明校验，**不在代码里维护第二张阶段/动作白名单**。HR 类型的 `stages` 必须按 `triage → assigned → in_progress → waiting_employee → resolved` 顺序声明（lint 校验）。
- **关闭原因由元数据约束**：`case_type.config.close_codes` 声明该类型可用的关闭原因；`case.close_code` 必须命中该列表（`close_requires_verification` 时必填）。
- `status='resolved'` 必须伴随 `resolved_at`、`resolved_by`；`closed` 必须伴随 `closed_at`、`closed_by`。
- 重开：`resolved_at` 在 `case_type.config.reopen_days`（默认 7）内且 `reopen_count < 3`；重开清空 `resolved_*` / `closed_*`，`reopen_count += 1`，`status='in_progress'`，`stage='in_progress'`。
- 自动关闭：`resolved_at + close_after_days < now` → `closed`（系统操作人 `system`），幂等。
- 取消：仅员工在 `draft/open` 且未被认领时允许。

### 2.7 编号、渠道与租户

- `case.case_no` 复用平台编号；`kb_article.article_no` 由 `number_sequences` 生成（前缀 `KB`，宽度 6）。
- **请求人**：`case.opened_by`（唯一事实）；员工自助与代理建单都写该字段，不再用 `source_object_type` 表达请求人。
- **渠道**：`case.channel ∈ {PORTAL, AGENT}`（枚举 `case_channel`），唯一渠道事实；不从 `remark` 或 `source_object_type` 反推。
- **分类**：`case.reason_code` 由 `case_type.reason_enum_type_id` 约束；文章分类映射写在 `case_type.config.kb_category`，不在服务端硬编码。
- 租户隔离沿用平台 `tenant_id` 机制；新增表必须带租户列与索引，见 §7。

### 2.8 单一写入口与派生口径

| 事实 | 唯一写入口 | 读侧/派生 |
|---|---|---|
| `case.status` / `stage` | `CaseService`（HR 动作只调用） | UI 只读徽标；列表内联编辑禁用 |
| `owner_user_id` / `org_id` | `claim` / `assign` 动作 | 队列视图只读 |
| `first_response_due_at` / `due_at` | 建单时按 `case_type.config` 固化（`CaseService`） | 超时一律时间戳比较 |
| `first_responded_at` | 首条代理人 PUBLIC 消息（只写一次） | 不可编辑 |
| `resolved_*` / `closed_*` | `helpdesk_resolve` / `helpdesk_close` / 自动关闭作业 | 不可编辑 |
| `reopen_count` | `helpdesk_reopen` / 员工重开（仅 +1） | 只读 |
| `csat_*` | CSAT 提交接口（一次） | 报表只读 |
| `kb_article.version` / `published_at` / `reviewed_*` | 发布/归档动作（`kb_article_service`） | 正文编辑仅限 `draft/in_review` |
| `kb_article.view_count` | 详情读取（缓存，可重建） | 不作为业务判定 |
| 有用率/反馈分布 | 无（只写 `kb_article_feedback` 事件） | 读时聚合 |
| 列表内联编辑 | 仅 `title` / `description` / `severity` 等非状态字段（按 `case.yaml` 声明） | 状态/阶段/责任人/时间戳一律走动作 |
| 页面列/筛选/详情分区/动作展示/标记 | `ui_view_config`（BO YAML） | ui-meta 下发；页面不硬编码 |
| 动作可用性 `enabled/reason` | `case_type.config.allowed_actions` + `HelpdeskService.available_actions` | 前端只渲染，不自行判断状态 |
| 菜单入口/视图预设 | BO `ui_view_config.menu` 声明（生成器产出菜单，不手写 SQL）；域入口预设按 `case_type.domain`/类型码筛选 | 菜单权限控制可见；不复制页面/路由 |

---

## §3 服务与流程

### 3.1 服务拆分

| 服务 | 职责 |
|---|---|
| `meta/services/helpdesk.py` | 建单、回复、内部备注、分派/认领、升级、解决、关闭、重开、CSAT、SLA 扫描 |
| `meta/services/kb_article_service.py` | 文章创建/提交评审/发布/归档、反馈事件、搜索、可见性策略 |
| `CaseService`（既有） | 状态/阶段流转、权限校验、审计；HR 服务只调用不绕过 |

### 3.2 建单

输入：`title`、`case_type_code`、`description`、`severity`（可选）、`reason_code`（可选，取值由 `case_type.reason_enum_type_id` 约束）、附件、`confidential`（员工不可自设，默认 false）。

边界：员工自助建单（`/api/v1/self/help/cases`）不接受 `severity` / `confidential` / `owner_user_id` / `channel`，由服务强制 `channel='PORTAL'`、`confidential=false`、请求人=当前用户并忽略越权字段；代理建单可按元数据传 `severity`、`owner_user_id`。

步骤：
1. 校验服务台 profile（`case_type.config` 含 `first_response_hours`，**不按 `domain='hr'` 硬编码**——HR 只是 `case_type.domain='hr'` 的一类服务台数据）、`status='active'`、当前用户具备该类型 eligibility（`case_type.config.eligible_org_types` 可选）。
2. 创建 `case`：`status='open'`、`stage='triage'`、`opened_by=当前用户`、`channel='PORTAL'`（代理建单为 `AGENT`）、`org_id` 取用户主组织。
3. 固化 SLA：`first_response_due_at = now + case_type.config.first_response_hours`（工作时间日历）；`due_at = now + case_type.due_days`。**只在此刻计算一次，后续配置变更不影响存量**。
4. 写首条 `case_message(visibility=PUBLIC, direction=EMPLOYEE, body=description)`。
5. 通知队列（按 `case_type` + `org_id` 找代理组；无组则通知 HR 管理员）。

### 3.3 回复与首响

- 代理人回复：写 `case_message(visibility=PUBLIC, direction=AGENT)`；若 `first_responded_at` 为空 → 写入当前时间（**只写一次**）；`stage` 从 `assigned`/`waiting_employee` → `in_progress`。
- 内部备注：写 `case_message(visibility=INTERNAL, direction=AGENT)`，不触发首响、不通知员工。
- 员工回复：写 `case_message(visibility=PUBLIC, direction=EMPLOYEE)`；`stage` 从 `waiting_employee` → `in_progress`；通知责任人。
- 模板：一期用 `case_type.config.reply_templates`（`[{code,title,body}]`），服务端变量替换仅允许 `{{employee_name}}`/`{{case_no}}`/`{{hr_owner}}`，不做模板设计器。

### 3.4 分派、认领、升级

- 认领：`owner_user_id` 为空 → 当前代理；`stage='assigned'`；写审计。
- 分派：需 `case:assign`；改 `owner_user_id` + `org_id`（可选）；**不重算** `first_response_due_at` / `due_at`（D-B6-06）。
- 升级：需 `case:escalate`；提升 `severity`、通知上级、可选创建 `task(type='hr_escalation')` 指向责任人；不改变 SLA 时间戳。
- 动作可用性一律由 `case_type.config.allowed_actions` + `HelpdeskService.available_actions` 下发，前端不自行判断状态。

### 3.5 解决、关闭、重开

- 解决：需 `case:process`；校验 `resolution_note` 非空、`close_code` 命中 `case_type.config.close_codes`（`close_requires_verification` 时必填）；写 `resolved_at/by`、`status='resolved'`、`stage='resolved'`；触发 CSAT 邀请作业。
- 关闭：手工（`case:close`）或自动（作业）；写 `closed_at/by`、`status='closed'`。
- 重开：员工/代理在窗口内可重开（`case:reopen` 或本人）；校验见 §2.6；写 `reopen_count += 1` 并清空解决/关闭字段。

### 3.6 CSAT

- 触发：`status='resolved'` 且 `case_type.config.csat_enabled=true` 且全局参数 `HR_CSAT_ENABLED` 非 false，且 `csat_submitted_at IS NULL`、未挂起、`resolved_at + 1 天 <= now` → 发一次邀请（事件 `case.csat_invited`，payload `case_id/case_no/opened_by/resolved_at`；去重键 `case:{id}:csat`）。
- 提交：员工在门户对本人 case 提交 `csat_score`(1–5) + 可选 comment；`csat_submitted_at` 非空后拒绝重复提交。
- 口径：仅已解决/已关闭可提交；**不**做对外 FCR 口径。

### 3.7 SLA 扫描作业

`hr_helpdesk_sla_scan`（作业 `v571__hcm_hr_helpdesk_jobs`，执行器 `case.helpdesk_sla_scan` → `HelpdeskService.scan_sla`，cron `*/15 * * * *`，播种默认 disabled；扫描间隔控制参数 `HR_SLA_SCAN_MINUTES`，默认 15）：
1. **首响超期**：`first_response_due_at <= now` 且 `first_responded_at IS NULL` 且 `status IN (open,in_progress)` 且未挂起 → 发 `case.overdue`（`kind='first_response'`，去重键 `case:{id}:first_response`）。
2. **解决超期**：`due_at <= now` 且 `status IN (open,in_progress)` 且未挂起 → 发 `case.overdue`（`kind='resolution'`，去重键 `case:{id}:resolution`）。
3. **自动关闭**：`status='resolved'` 且未挂起 且 `resolved_at + case_type.config.close_after_days <= now` → 调 `CaseService.close_case(actor=system)`；关闭门禁不满足（`CaseError`）跳过不阻塞扫描。
4. **CSAT 邀请**：见 §3.6。

落码口径（v1.6）：
- 去重**复用平台 `event_outbox.dedupe_key`**（唯一部分索引 `ux_outbox_dedupe`），不新建 `notification_dedupe` 表；键已存在即跳过，单次扫描幂等。
- 挂起判定读 `holds` 表（`tenant_id=? AND object_type='case' AND record_id=? AND released_at IS NULL`）；挂起期间跳过超期通知、自动关闭与 CSAT 邀请。
- 仅 `case_type.config` 含 `first_response_hours` 的服务台类型参与扫描，非服务台类型跳过。
- `scan_sla(now=None, actor='system', commit=True)` 返回 `{first_response_overdue, resolution_overdue, auto_closed, csat_invited}` 四组 case_id 列表。
- 作业失败不阻断下一次。SLA/关闭天数只从 `case_type.config` 读取，**不存在全局默认值兜底**。

### 3.8 知识库

- 生命周期：`draft → in_review → published → archived`；`in_review → draft` 可退回；发布时 `published_at=now`、`version += 1`。
- 权限：`kb_article:manage` 可建/改草稿；`kb_article:publish` 可发布/归档；员工只读已发布。
- 搜索：标题/摘要/正文/分类关键词（`ILIKE`，上限 50 条）；**SQL 前置** `status='published'` + `sensitivity IN ('PUBLIC','INTERNAL')` + 未过期。可见性条件只在 `kb_article_service.visible_articles_query(role)` 一处实现，API/详情/推荐全部调用同一函数。
- 反馈：`POST /self/help/articles/<id>/feedback {helpful, reason_code?, query_text?, source}` → 写 `kb_article_feedback` 事件；同日同人同文去重；文章列表的有用率读时聚合。
- 关联：工单详情可「引用文章」→ 写 `case_link(relation='knowledge_article', object_type='kb_article', object_id=<id>)`；文章详情展示「被哪些工单引用」仅 HR 可见。
- 推荐：建单页按 `case_type.config.kb_category` 映射的文章分类取已发布 3 篇；不做语义推荐；一期不建向量/图谱。

### 3.9 事务类请求边界

- 证明开具、信息变更、福利参保等目录化请求继续走 `service_request`（`/api/v1/self/requests`）。
- 员工从帮助中心跳转目录；需要跟进的工单可 `case_link` 关联 `service_request`，不复制状态。

---

## §4 接口

### 4.1 员工自助（`self_service_api.py` 扩展）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/self/help/articles?q=&category=&limit=` | 搜索已发布文章（`sensitivity IN (PUBLIC, INTERNAL)`，未过期） |
| GET | `/api/v1/self/help/articles/<id>` | 文章详情（浏览数 +1） |
| POST | `/api/v1/self/help/articles/<id>/feedback` | 反馈事件：`{helpful, reason_code?, query_text?, source}` |
| POST | `/api/v1/self/help/cases` | 建单（title/type/description/reason_code/attachments） |
| GET | `/api/v1/self/help/cases` | 我的工单（仅本人；不含 INTERNAL） |
| GET | `/api/v1/self/help/cases/<id>` | 工单详情 + PUBLIC 消息时间线 + CSAT 状态 |
| POST | `/api/v1/self/help/cases/<id>/messages` | 员工回复（PUBLIC） |
| POST | `/api/v1/self/help/cases/<id>/close` | 员工关闭（resolved 后） |
| POST | `/api/v1/self/help/cases/<id>/reopen` | 员工重开（窗口内） |
| POST | `/api/v1/self/help/cases/<id>/csat` | 提交满意度（一次） |

约束：所有接口按当前登录人过滤；任何 `INTERNAL` 消息不得序列化；附件走既有 `/api/v1/self/attachments`。

### 4.2 HR 代理（BO 既有端点 + 动作）

- 列表/详情：`/api/v2/bo/case`（筛选 `case_type_code` / `status` / `owner_user_id` / `confidential`）。
- 动作（在 `case.yaml` 声明，并加入每个 HR `case_type.config.allowed_actions`）：
  - `claim`（认领）、`assign`（分派，入参 `owner_user_id`/`org_id`）、`escalate`（升级，入参 `severity`/`reason`）
  - `helpdesk_resolve`（解决，入参 `resolution_note`/`close_code`）、`helpdesk_close`、`helpdesk_reopen`
- 消息：`/api/v2/bo/case_message` 受 `case_message:create` 保护；内部备注需 `case_message:read_internal`。

---

## §5 UI（通用页面，元数据驱动）

| 页面（通用形态） | 形态 | 要点 |
|---|---|---|
| 员工帮助中心 `/self/help` | 自助页（通用自助能力） | 搜索框 + 分类 + 热门文章 + 建单入口（展示名由菜单/配置提供，当前 HR 为「联系 HR」）；建单前展示同分类 3 篇推荐 |
| 我的工单 `/self/help/cases` | 自助列表 | 状态/时间线/未读；`views` 只声明 `table`（不引入看板） |
| 工单详情（员工） | 自助详情 | PUBLIC 消息时间线、附件、关闭/重开、CSAT（一次）；可用动作来自自助 API 的 `available_actions` |
| 通用 `case` 列表（工单工作台） | `case` 对象列表（`ui_view_config`） | 筛选：类型/状态/责任人/机密/超期；标记：我的队列、首响超期、解决超期；动作：认领/分派/升级/解决/关闭；示例入口“HR 服务台 / HR 工单”只是预设视图 |
| 通用 `case` 详情（代理） | `case` 详情 | 基本信息、消息时间线（PUBLIC/INTERNAL 分栏）、SLA 倒计时、关联知识/事务、处置动作、审计 |
| 通用 `kb_article` 列表/详情 | `kb_article` 对象页 | 状态筛选、过期提醒标记；动作：提交评审/发布/归档；预览；反馈聚合/原因展示 |

UI 约束：
- 复用 `MetaListPage` / `DetailPage` / `attachment` 组件；**不新增 HR 专用页面/路由/页面组件**（D-B6-27）。
- **内联编辑白名单**：仅 `title` / `description` / `severity`（按 `case.yaml` 声明）；`status` / `stage` / `owner_user_id` / `confidential` / SLA 与解决时间戳一律只能通过动作修改。
- 员工侧消息渲染必须走服务层已过滤的数据，前端不再按 `visibility` 过滤（避免泄露双保险失效）。
- 状态徽标用既有枚举 badge；SLA 倒计时用既有 `countdown` renderer（`due_at` / `first_response_due_at`）。
- 筛选/标记/动作/列全部来自 `ui_view_config`，动作可用性来自 `available_actions`（服务端计算）；页面不硬编码 `domain='hr'`、HR 状态或分类列表（D-B6-28）。
- 菜单入口由 `ui_view_config.menu` 声明生成，不写死 HR 页面分支；入口可见性走菜单权限。

### 5.1 入口通用化（元数据驱动）

| 入口示例 | 指向（同一份通用实现） | 唯一声明位置 | 约束 |
|---|---|---|---|
| 服务台 / 工单处理（展示名可用“HR 服务台”“HR 工单”） | 通用 `case` 列表/详情页的**预设视图**：筛选 `case_type.domain='hr'` 或类型码集合 | BO `ui_view_config.menu`（名称/路径/图标/权限/预设筛选）+ `case_type.domain` 数据 | 不复制页面/路由；未来 IT/财务/行政新增 `case_type.domain` 与预设即可复用 |
| 知识库 / 知识库管理 | 通用 `kb_article` 列表/详情页 | `kb_article.yaml` 的 `ui_view_config.menu` + `kb_article:*` 权限 | 不绑定 HR；分类映射仅由 `case_type.config.kb_category` 数据驱动 |
| 帮助中心（员工自助） | 通用 `/self/help`、`/self/help/cases` 等自助路由 | 自助入口/菜单声明 + 登录人上下文；可建类型来自服务台 `case_type` | 通用自助能力，不写死 HR 分支（D-B6-29） |

入口通用化规则：
- **菜单/入口是数据，不是代码分支**：名称、排序、图标、权限、默认筛选（预设视图）只声明一次，由生成器/菜单权限下发；迁移不手写菜单 SQL。
- **页面只有一套**：`case` 列表/详情、`kb_article` 列表/详情、员工自助帮助中心各一份实现。
- **域差异只在数据层**：`case_type` 行（`domain`/`stages`/`config`）与 `kb_article` 内容/分类；前端/服务端不得新增 `domain='hr'` 特判或 HR 专属组件/白名单。
- 若 T6 需要“按域筛选入口”，在通用 `case` 列表增加基于 `case_type.domain` 的筛选参数/预设配置，而不是复制一套 HR 列表页。

---

## §6 权限与数据范围

| 权限码 | 授予 | 作用 |
|---|---|---|
| `case:read` | HR 代理 | 读 HR 域 case（受组织范围约束） |
| `case:process` | HR 代理 | 回复/内部备注/解决 |
| `case:assign` | HR 主管 | 分派/改派 |
| `case:escalate` | HR 主管 | 升级 |
| `case:close` | HR 主管/系统 | 关闭 |
| `case:reopen` | 员工（本人）/HR 代理 | 重开 |
| `case:view_confidential` | HR 主管 | 读机密工单 |
| `kb_article:read` | 全员 | 读已发布文章 |
| `kb_article:manage` | HR 知识管理员 | 建/改草稿、提交评审 |
| `kb_article:publish` | HR 知识管理员 | 发布/归档 |
| `case_message:read` | 工单可见人 | 读 PUBLIC 消息 |
| `case_message:create` | 员工（本人）/HR 代理 | 写消息/内部备注 |
| `case_message:read_internal` | HR 代理 | 读内部备注 |

> **v1.4 通用化**：上表是「服务台 profile」的授权口径，权限码本身域无关——
> `resolve`/`close`/`reopen` 直接复用平台既有 `case:resolve`/`case:close`/`case:reopen`，
> 不再造 `*_hr` 专用码；IT/财务/行政服务台接入只需新增 `case_type` 行并复用同一组权限。

数据范围：
- 员工：`opened_by = 当前用户`，且不返回 `INTERNAL`。
- 服务台代理（当前授权口径为 `case_type.domain='hr'`）：按服务台域/类型授权 + `org_scope`；`confidential=true` 需额外 `case:view_confidential`；未来其他域接入沿用同一口径按 domain 扩权，不改权限码。
- 跨组织协作：仅通过分派显式授权，不做默认全局可见。
- 权限码随对象声明：`case:*` 写 `case.yaml` 的 `seeds.permissions`，`kb_article:*` / `case_message:*` 各自写对应 BO YAML；迁移只做镜像落库，一致性由 A-18 契约测试断言。

---

## §7 迁移与播种

| # | 内容 |
|---|---|
| 1 | `case` 加列：`confidential` / `channel` / `first_response_due_at` / `first_responded_at` / `csat_score` / `csat_comment` / `csat_submitted_at`（全部可空，带默认值），索引 `idx_cases_first_response (status, first_response_due_at)` |
| 2 | 新表 `case_messages`（租户列 + 索引 `(case_id, created_at)`），`case_id` 外键 `ON DELETE CASCADE` |
| 3 | 新表 `kb_articles`（租户列 + 两个索引），`article_no` 唯一；含 `sensitivity` / `content_hash` / `reviewed_by` / `reviewed_at` / `ai_generated` |
| 4 | 新表 `kb_article_feedback`（租户列 + 索引 `(article_id, created_at)`） |
| 5 | 字段级枚举：`kb_article_category` / `kb_article_status` / `kb_article_sensitivity` / `kb_feedback_reason` / `kb_feedback_source` / `case_channel` 均以 **BO YAML 内联 `enum_values`** 声明，**不写迁移种子** |
| 6 | 权限：§6 的 11 个权限码写各自 BO YAML 的 `permissions`（`case.yaml` / `kb_article.yaml` / `case_message.yaml`），迁移不重复声明 |
| 7 | 控制参数：仅 `HR_SLA_SCAN_MINUTES=15`、`HR_CSAT_ENABLED=true`（总开关）；SLA/关闭/重开/首响天数**只在 `case_type.config`**，不设全局默认 |
| 8 | `case_type` 业务种子（迁移）：`HR_POLICY_INQUIRY` / `HR_TRANSACTION_ISSUE` / `HR_COMPLAINT` / `HR_CASE_APPEAL`；`domain='hr'`、`stages` 按 §2.6、`allowed_action_codes` 为空、`config.allowed_actions` 含 6 个动作、`config` 含 `first_response_hours` / `close_after_days` / `reopen_days` / `csat_enabled` / `close_codes` / `kb_category` / `eligible_org_types` |
| 9 | 平台枚举扩展：`case_type.domain` 新增 `hr`；`case_link.relation` 新增 `knowledge_article`；同步 lint 白名单（两者均在 YAML 内联枚举中声明） |
| 10 | 编号：`number_sequences` 前缀 `KB`（迁移种子）；菜单：由 BO `ui_view_config.menu` 声明经既有 `MenuAutoGenerator` 产出（不手写菜单 SQL）；域入口（如 HR 服务台/HR 工单）只是通用 `case` 页面的预设视图，不建 HR 专用页面/路由 |
| 11 | 快照：执行 `sync_schema --generate` 更新 `generated_schema.sql`，迁移与快照同提交 |

### 7.1 声明位置矩阵（防止双写）

| 事实 | 唯一声明位置 | 同步机制 |
|---|---|---|
| 字段、字段枚举值、权限、动作、`ui_view_config` | `meta/schemas/case.yaml` / `kb_article.yaml` / `case_message.yaml` | loader 读取；ui-meta 下发 |
| 表、列、索引、外键 | 迁移脚本 | `sync_schema --generate` 生成快照 |
| `case_type` 业务行、控制参数、`number_sequences` | 迁移种子 | 迁移执行 + 契约测试 |
| 可管理字典（HR 原因、关闭原因） | `enum_type` 表种子 | `case_type.reason_enum_type_id` / `config.close_codes` 引用 |
| 阶段顺序、动作可用性、SLA 天数、分类映射 | `case_type.stages` / `allowed_action_codes` / `config` | lint 校验 + 服务读取 |
| 知识可见性策略 | `kb_article_service.visible_articles_query(role)` 单一函数 | 单测断言；API/详情/推荐共用 |
| 页面列/筛选/详情分区/动作展示/标记/内联编辑白名单 | BO `ui_view_config`（`case.yaml` / `kb_article.yaml`） | loader 读取；ui-meta 下发；页面不硬编码 |
| 动作可用性（`enabled/reason`） | `case_type.config.allowed_actions` + `HelpdeskService.available_actions`（员工侧复用同一判定） | API 下发；前端只渲染 |
| 菜单入口（名称/路径/图标/权限/预设筛选） | BO `ui_view_config.menu` 声明（生成器产出；不手写菜单 SQL） | 菜单权限控制可见；域入口预设按 `case_type.domain`/类型码筛选 |
| 可建单类型 / 工单→文章分类映射 | `case_type` 业务行 + `case_type.config.kb_category`（迁移种子） | 服务/API 读取；不在代码或菜单里硬编码 |

> 禁止：同一字段既在 YAML 又在迁移里定义；服务层维护第二份阶段/动作/分类/可见性白名单；`case.remark` 承载结构化业务事实；为 HR 复制专用页面/路由/组件或写死 `domain='hr'`；手写菜单 SQL 或把入口名称/预设筛选写进前端常量。

---

## §8 验收

| ID | 场景 | 断言 |
|---|---|---|
| A-1 | 员工建单 | `case` 落库：`domain='hr'`、`status='open'`、`stage='triage'`、`opened_by=当前用户`、`channel='PORTAL'`、首条 PUBLIC 消息、首响/解决时限已固化 |
| A-2 | 首次响应 | 第一条代理人 PUBLIC 回复写 `first_responded_at`；第二条不覆盖 |
| A-3 | 改派 | 改 `owner_user_id` 后 `first_response_due_at` / `due_at` 不变 |
| A-4 | 可见性 | 员工列表/详情仅本人；`INTERNAL` 消息不出现在任何自助接口/导出/通知 |
| A-5 | 自动关闭 | `resolved_at + close_after_days < now` 的工单被关闭；重复扫描幂等 |
| A-6 | 重开 | 窗口内重开成功且 `reopen_count+1`；超窗/超次数拒绝；解决/关闭字段被清空 |
| A-7 | CSAT | 1–5 一次提交；重复提交拒绝；未解决不可提交；可按分数聚合 |
| A-8 | 知识生命周期 | `draft→in_review→published→archived` 合法；无 `kb_article:publish` 不能发布；发布 `version+1`、写 `published_at` |
| A-9 | 文章搜索 | 只返回 `published + sensitivity∈(PUBLIC,INTERNAL) + 未过期`；`HR_ONLY/CONFIDENTIAL` 与草稿不可见 |
| A-10 | 文章关联 | 工单引用文章写 `case_link(relation='knowledge_article', object_type='kb_article')`；不重复插入 |
| A-11 | SLA 扫描 | 首响/解决超期各通知一次（去重键生效）；挂起期间不提醒；作业幂等 |
| A-12 | 机密工单 | 无 `case:view_confidential` 不可见；机密工单不可跨组共享 |
| A-13 | 事务边界 | 证明/信息变更仍走 `service_request`，既定契约测试不回归 |
| A-14 | UI 契约 | 通用 `case` / `kb_article` 页面的 list/detail/actions/filters/markers 与 `ui_view_config` 一致；动作可用性来自 `available_actions`；员工侧无内部备注入口；无 HR 专用页面/路由/页面组件 |
| A-15 | 权限与租户 | 权限矩阵逐条断言；新增表租户隔离查询不出跨租户数据 |
| A-16 | 迁移契约 | 迁移建表/加列与 `generated_schema.sql` 快照一致；`tolerance` 门禁通过 |
| A-17 | AI 就绪契约 | `kb_article` 的 `sensitivity` 过滤发生在检索 SQL；`kb_article_feedback` 事件含原因码/查询原文且同日去重；`content_hash`/`reviewed_by`/`ai_generated` 可读写；发布必须非空 `summary` 与有效 `sensitivity`；员工侧永不返回 `HR_ONLY/CONFIDENTIAL` |
| A-18 | 元数据单一事实 | 权限只在 BO YAML、表/列只在迁移、`case_type` 只在迁移种子；`case_type.config` 通过 lint（键/类型/阶段顺序/动作/close_codes/kb_category）；代码中不存在第二份阶段/分类/可见性白名单；服务/前端不存在 `domain='hr'` 的建单或页面特判 |
| A-19 | 通用入口与元数据驱动 UI | 菜单入口由 BO `ui_view_config.menu` 声明生成（无手写菜单 SQL）；“HR 服务台/HR 工单/知识库/帮助中心”均指向同一套通用页面/自助能力，HR 仅为预设视图/入口展示名；列/筛选/详情分区/动作展示只来自 `ui_view_config`，动作可用性只来自 `available_actions`，可建单类型/推荐分类只来自 `case_type` 数据；前端无硬编码 `domain='hr'`、HR 状态或分类列表 |

---

## §9 里程碑

| # | 范围 | 主要文件 | 验收 |
|---|---|---|---|
| T1 | 对象与元数据 | BO YAML：`case.yaml`（字段/渠道/权限/6 动作/列表与详情配置）、新增 `case_message.yaml` / `kb_article.yaml` / `kb_article_feedback.yaml`；迁移：表/列/索引/业务种子；`case_type.domain` + `case_link.relation` 枚举扩展；快照 | A-1/A-16/A-17/A-18 |
| T2 | HR 服务内核 | `meta/services/helpdesk.py`：建单/回复/首响/内部备注/分派/认领/升级/解决/关闭/重开/CSAT | A-2/A-3/A-6/A-7 |
| T3 | SLA 与作业 | `hr_helpdesk_sla_scan`（首响/解决超期、自动关闭、CSAT 邀请、去重） | A-5/A-11 |
| T4 | 员工自助 API | `meta/api/self_service_api.py` 新增 `/self/help/*`，内部备注双重过滤 | A-1/A-4/A-7/A-9 |
| T5 | 知识库服务 | `meta/services/kb_article_service.py`：生命周期/检索前置权限过滤/反馈事件/聚合/关联 | A-8/A-9/A-10/A-17 |
| T6 | 通用 `case` 工作台 UI | 复用 `MetaListPage`/`DetailPage`，由 `ui_view_config` 驱动列表/详情/动作/标记；消息时间线组件 + 内部备注分栏；可选域预设视图（HR 入口仅菜单预设，不建专用页面/路由） | A-14/A-19 |
| T7 | 通用员工帮助中心 UI | 自助帮助中心、我的工单、详情/CSAT；入口文案/可建类型/分类来自配置与服务下发，不写死 HR | A-1/A-4/A-7/A-14/A-19 |
| T8 | 通用 `kb_article` 管理 UI | 列表/详情由 YAML 驱动；发布/归档动作、过期标记、反馈聚合/原因查看 | A-8/A-14/A-17/A-19 |
| T9 | 种子与配置 | 4 个 HR `case_type`（stages/allowed_action_codes/config）、知识分类映射、菜单入口（由 BO `ui_view_config.menu` 声明生成，不手写菜单 SQL；含可选 HR 预设视图）、`HR_SLA_SCAN_MINUTES` / `HR_CSAT_ENABLED` | A-1/A-14/A-18/A-19 |
| T10 | 契约与回归 | `meta/tests/service/case/test_helpdesk_service.py`、`meta/tests/api/test_self_help_api.py`（原规划名 `test_hr_helpdesk_self_service.py`）、`meta/tests/service/case/test_kb_article.py`（含 AI 就绪与权限过滤）、`meta/tests/api/test_ui_helpdesk_contracts.py`、`meta/tests/api/test_helpdesk_metadata_contract.py`（config lint/声明位置）、迁移测试 `test_v569_hr_helpdesk_metadata.py` / `test_v571_hr_helpdesk_jobs.py`、前端 vitest | A-1–A-18 |

---

## §10 风险与开放问题

| 风险 | 应对 |
|---|---|
| 平台 `case` 被其他域使用，加列/加动作可能影响既有契约 | 字段全部可空 + 默认值；动作仅新增；跑 case 既有契约与 tolerance 门禁 |
| `case.status` 无 `waiting_employee` | 用 `stage='waiting_employee'` 表达，不扩展平台固定状态枚举 |
| 员工/内部消息泄露 | 服务层过滤 + 自助 API 白名单序列化 + 契约测试断言 INTERNAL 永不出现 |
| On Hold 不延长 due 与 Workday 不一致 | 一期明示偏差；如业务要求，二期在 `holds` 释放时按挂起时长顺延并留审计 |
| 工作时间日历能力不确定 | 一期用 `case_type.config.work_calendar`（`MON_FRI_9_18`）简化计算；接入平台班次日历另立任务 |
| 「队列」无对象 | 先用 `case_type + org_id + owner_user_id IS NULL` 队列视图；出现多队列/路由规则需求时再评审 queue 对象 |
| 知识内容治理 | 发布权限 + 过期提醒 + `last_reviewed_at`；不做复杂审批流 |
| `case_type.config` 是无 schema 的 JSON，易变成第二套 DSL | lint 校验允许键/类型/阶段顺序/动作/`close_codes`/`kb_category`；服务端只读已知键，未知键告警 |
| 迁移与 YAML 双写 | §7.1 声明位置矩阵 + A-18 契约测试；PR 检查同一字段不得两处声明 |

---

## §11 测试与门禁

- 后端：`python d:\filework\test.py --file meta/tests/service/case/test_helpdesk_service.py,meta/tests/api/test_self_help_api.py,meta/tests/service/case/test_kb_article.py,meta/tests/api/test_ui_helpdesk_contracts.py,meta/tests/api/test_helpdesk_metadata_contract.py`
- 迁移/快照：`python d:\filework\test.py --file meta/tests/migrations/test_v569_hr_helpdesk_metadata.py,meta/tests/migrations/test_v571_hr_helpdesk_jobs.py`（或仓库既有 tolerance 门禁）
- 前端：`npx vitest run src/views/self/__tests__/selfHelpViews.spec.js src/components/business/HelpCenter/__tests__/HelpCenterPanels.spec.js src/components/business/HelpCenterDrawer/__tests__/HelpCenterDrawer.spec.js`
- 数据边界：租户 SQL 门禁、PII 默认掩码、权限矩阵逐条断言。

---

## §12 变更记录

| 版本 | 日期 | 说明 |
|---|---|---|
| v1.0 | 2026-12-14 | 首版：复用 `case`/`case_type`，新增 `case_message` / `kb_article`；确认 SLA/队列/机密/消息/知识/CSAT 口径（D-B6-01…15） |
| v1.1 | 2026-12-14 | 引入「AI 就绪」约束（D-B6-16…20）：`sensitivity` 检索前置过滤、`content_hash`/`reviewed_by`/`ai_generated`、`kb_article_feedback` 事件化、A-17 验收；依据 [KB + 智能体 AI 研究](research-hcm-kb-agentic-ai-2026-12-14.md) |
| v1.2 | 2026-12-14 | 单一事实/元数据驱动修订（D-B6-21…26）：权限归真实对象（`case:*`）、渠道/请求人/分类唯一事实、`case_type.config` 无第二套默认、单一写入口、声明位置矩阵、`case_link.relation='knowledge_article'`、`case_type.domain` 增 `hr`、A-18 元数据契约 |
| v1.5 | 2026-12-15 | T2 落码：`meta/services/helpdesk.py`（建单/消息/首响/认领/分派/升级/解决/关闭/重开/CSAT/available_actions）+ `CaseService.begin_processing/set_stage/resume_case`；动作白名单从 `allowed_action_codes` 迁到 `config.allowed_actions`（前者只承载 case_action 执行器码，服务台恒为空以过 lint L12）；首响/解决时限在建单时固化，改派不重算 |
| v1.4 | 2026-12-15 | 服务台内核通用化：动作改域中性 `case.claim/assign/escalate/helpdesk_resolve/helpdesk_close/helpdesk_reopen`，服务改 `meta/services/helpdesk_service:HelpdeskService`（HR 只是 `case_type.domain='hr'` profile）；权限改为 `case:process/assign/escalate/view_confidential` + 复用 `case:resolve/close/reopen`，删除全部 `*_hr` 专用码；IT/财务/行政服务台可直接复用同一动作与权限 |
| v1.3 | 2026-12-14 | T1 落码：BO YAML（`case` 字段/权限/6 动作/UI、`case_message`、`kb_article`、`kb_article_feedback`）+ 迁移 `v569`（3 表/7 列/4 条索引/4 个 HR `case_type`/3 个原因枚举/2 参数/KB 序列/13 权限镜像）+ 快照与能力矩阵重生成；布尔以 0/1 integer 承载、枚举补 `value_help`（平台 lint 口径） |
| v1.6 | 2026-12-15 | T3 落码：`HelpdeskService.scan_sla`（首响/解决超期、自动关闭、CSAT 邀请；去重复用 `event_outbox.dedupe_key`，键 `case:{id}:first_response|resolution|csat`；挂起读 `holds` 跳过；非服务台类型跳过）、新增事件 `case.csat_invited`、动作 `case.helpdesk_sla_scan`、作业迁移 `v571__hcm_hr_helpdesk_jobs`（`hr_helpdesk_sla_scan`，cron `*/15 * * * *`，默认 disabled） |
| v1.7 | 2026-12-15 | T5 落码：`kb_article_service.KbArticleService` 真实实现（生命周期 `create_article/update_article/submit_review/return_to_draft/publish/archive`；可见性唯一出口 `visible_articles_query(role)` SQL 前置；搜索/详情/推荐；反馈事件 `submit_feedback` 同日同人同文去重 + `feedback_stats` 读时聚合；`link_case_article`/`cited_by_cases` 复用 `case_link(relation='knowledge_article')`；枚举合法值读 BO 声明）+ 分层基线登记 `helpdesk`/`kb_article_service`（L1/X1）与 `kb_article*` schema 域归属 |
| v1.8 | 2026-12-15 | T4 落码：`self_service_api.py` 新增 `/api/v1/self/help/*` 10 个端点（文章搜索/详情/反馈、建单/我的工单/详情/回复/关闭/重开/CSAT），错误码映射 404/403/409/400；`HelpdeskService` 增员工自助边界方法（`employee_open_ticket` 强制 PORTAL/请求人=当前用户/非机密、`list_my_cases` 仅本人、`employee_case_detail` PUBLIC 双重过滤 + CSAT/可用动作、`employee_post_message/close/reopen/submit_csat` 先校验归属） |
| v1.9 | 2026-12-15 | 单一事实/元数据模型驱动审视：新增 D-B6-27/28/29（通用页面与入口、UI 单一事实、自助入口通用）；§5 改通用页面口径并新增 §5.1 入口通用化（菜单入口=数据+生成器、HR 入口只是 `case` 预设视图）；§3.2 建单校验改为服务台 profile 而非硬编码 `domain='hr'`；§2.8/§7.1 增补 UI/动作可用性/菜单入口/可建类型声明位置与禁止项；T6–T9 口径收敛、A-14 更新、新增 A-19 |
| v1.10 | 2026-12-17 | 状态回填：题头标注 T1–T10 全部落码；T10 与 §11 测试路径/命名按实际文件核对回填（`service/hr/` → `service/case/`，`test_hr_helpdesk_self_service.py` → `test_self_help_api.py`，补迁移测试与前端 vitest 实际路径） |
