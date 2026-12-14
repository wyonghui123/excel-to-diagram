# HCM B6 HR 工单（HR Help Desk）规格

- 版本：v1.1（2026-12-14）
- 范围：HCM Phase B6「HR 工单」——员工问询/事务异常/投诉申诉的受理、处理、SLA、知识库与满意度
- 对标依据：[research-hcm-hr-helpdesk-b6-2026-12-14.md](research-hcm-hr-helpdesk-b6-2026-12-14.md)（Oracle Fusion Help Desk / Workday Help，16 条来源）
- 上游：[roadmap-hcm-2026-12-10.md](roadmap-hcm-2026-12-10.md) B6；平台既有 [Case 规格](spec-platform-case-2026-11-19/spec.md)、[共享服务中心对象模型](spec-shared-service-center-object-model-2026-10-31.md)
- 定位：**复用平台 `case` 内核，只补 HR 受理配置、消息层、知识库与自助入口**；不新增工单头对象、不新建任务/审批模型

---

## §0 决策摘要（进入落码前已拍板）

| # | 决策 | 结论 |
|---|---|---|
| D-B6-01 | 工单头 | **复用 `case` + `case_type`**，不建 `hr_ticket`；HR 类型以 `case_type.domain='hr'` 识别 |
| D-B6-02 | 事务类请求 | 证明开具/信息变更等继续走 `service_request` + 目录项；case 只承载问询/异常/投诉/申诉 |
| D-B6-03 | 服务组/队列 | `case_type.code` + `case.org_id` + `owner_user_id`；队列 = 「未分配 + 类型 + 组织」既有筛选，不建 queue 对象 |
| D-B6-04 | 消息层 | 新增通用 `case_message`（`visibility=PUBLIC/INTERNAL`），员工回复与内部备注**分域存储** |
| D-B6-05 | 知识库 | 新增 `kb_article`；分类用枚举 `kb_article_category`，不建分类表；工单关联复用 `case_link` |
| D-B6-06 | SLA | `case.due_at` 表示解决时限；新增可选 `first_response_due_at` / `first_responded_at` 表示首响；**改派不重置** |
| D-B6-07 | On Hold | 复用 `holds(object_type='case')`；一期**只暂停提醒，不自动延长 due**（需延长由主管手工改期） |
| D-B6-08 | 机密工单 | `case.confidential`（布尔，默认 false），仅 `hr_case:view_confidential` 可读，禁止跨组共享 |
| D-B6-09 | 满意度 | `case.csat_score` / `csat_comment` / `csat_submitted_at`，解决后一次提交，不建问卷引擎 |
| D-B6-10 | 渠道 | 一期仅门户（员工自助 + HR 代理建单）；不做邮件入站、IM、Assistant、SMS |
| D-B6-11 | 任务与审批 | 处理动作复用 `tasks`（升级/审批时才生成），不建 `hr_task`；工单本身不生成任务 |
| D-B6-12 | 状态机 | `case.status` 用平台固定枚举；HR 业务阶段放 `case.stage`，由 `case_type.stages` 配置，二者一致性由 `CaseService` 统一 |
| D-B6-13 | 自动关闭/重开 | `case_type.config.close_after_days`（默认 7）自动关闭；`reopen_days`（默认 7）内可重开 |
| D-B6-14 | 知识关联 | 「相关文章」按同分类取已发布 3 篇；不做语义推荐；工单引用文章写 `case_link(relation='kb_article')` |
| D-B6-15 | CSAT/报表口径 | 首响/解决是否超时由时间戳运行时计算（不落超时布尔列）；FCR/自助解决率**不做** |
| D-B6-16 | AI 就绪总原则 | 一期**不做 AI 功能**，但知识库必须做成「可被机器安全消费的政策对象」：稳定 ID、版本、内容 hash、Markdown、可下推敏感级、有效期、反馈事件、来源留痕（见 [KB AI 研究](research-hcm-kb-agentic-ai-2026-12-14.md)） |
| D-B6-17 | 知识敏感级 | `kb_article.sensitivity ∈ {PUBLIC, INTERNAL, HR_ONLY, CONFIDENTIAL}`，**检索 SQL 前置过滤**，不允许只做 UI 遮蔽；员工侧仅 `PUBLIC/INTERNAL` |
| D-B6-18 | 反馈事件化 | 新增 `kb_article_feedback`（`helpful` / `reason_code` / `query_text` / `source`）；文章上有用性计数改为读时聚合，不落可写汇总列 |
| D-B6-19 | 内容溯源 | 新增 `content_hash` / `reviewed_by` / `reviewed_at` / `ai_generated`（默认 false，先留字段）；`summary` 必填且要求「一句话结论 + 适用范围」 |
| D-B6-20 | AI 红线 | 不做向量库/GraphRAG/agent runtime/自动发布；二期 RAG 必须「带引用、权限前置、supervised 执行」；**AI 不输出录用/晋升/绩效等雇佣决策建议**（EU AI Act 高风险边界） |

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
| `kb_article` | **新增** | 知识文章 + 生命周期 + 有用性计数 |
| `case_link` | **复用** | 工单 ↔ 知识文章 / 事务请求；`relation='kb_article'` / `'service_request'` |
| `case_action` | **复用** | 需要审批或领域执行的处置（补偿、改薪等） |
| `tasks` | **复用** | 升级/审批/催办任务 |
| `holds` | **复用** | On Hold 表达 |
| `attachment_links` | **复用** | 工单、消息、文章附件 |
| `service_request` | **复用** | 目录化事务请求，不合并 |

### 2.2 `case` 扩展字段（全部可空，其他域零行为变化）

| 字段 | 类型 | 语义 |
|---|---|---|
| `confidential` | boolean，默认 false | 机密工单；仅授权代理人可见 |
| `first_response_due_at` | datetime | 首次响应到期（建单/分派时按 `case_type.config.first_response_hours` 计算） |
| `first_responded_at` | datetime | 首个员工可见的代理人回复时间（只写一次） |
| `csat_score` | integer 1–5 | 满意度分值（解决后一次提交） |
| `csat_comment` | text | 满意度备注 |
| `csat_submitted_at` | datetime | 满意度提交时间 |

> 不新增 `sla_breached` 布尔列：首响/解决是否超时一律由时间戳比较运行时得出，避免双源。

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

### 2.5 枚举（新增）

| 枚举 | 值 | 用途 |
|---|---|---|
| `kb_article_category` | `POLICY` 政策制度 / `BENEFITS` 福利 / `PAYROLL` 薪酬 / `ATTENDANCE` 考勤假期 / `TRAINING` 培训 / `OTHER` 其他 | 文章分类、工单分类联动 |
| `kb_article_status` | `draft` / `in_review` / `published` / `archived` | 文章生命周期 |
| `kb_article_sensitivity` | `PUBLIC` 全员 / `INTERNAL` 内部员工 / `HR_ONLY` HR 专用 / `CONFIDENTIAL` HR 主管 | 检索前置权限标签 |
| `kb_feedback_reason` | `OUTDATED` 内容过时 / `NOT_APPLICABLE` 不适用 / `UNCLEAR` 看不懂 / `NOT_FOUND` 找不到 / `OTHER` 其他 | 反馈原因 |
| `kb_feedback_source` | `SEARCH` / `ARTICLE` / `CASE` | 反馈来源 |
| `case_channel` | `PORTAL` / `AGENT` / `IMPORT` / `API` | 建单来源（写入 `case.remark` 结构化前缀或 `source_object_type`，见 §2.7） |

> `case_message.visibility` / `direction` 用字段内联 `enum_values`，不注册全局枚举，避免与平台其他域耦合。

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
- `status='resolved'` 必须伴随 `resolved_at`、`resolved_by`；`closed` 必须伴随 `closed_at`、`closed_by`。
- 重开：`resolved_at` 在 `case_type.config.reopen_days`（默认 7）内且 `reopen_count < 3`；重开清空 `resolved_*` / `closed_*`，`reopen_count += 1`，`status='in_progress'`，`stage='in_progress'`。
- 自动关闭：`resolved_at + close_after_days < now` → `closed`（系统操作人 `system`），幂等。
- 取消：仅员工在 `draft/open` 且未被认领时允许。

### 2.7 编号、来源与租户

- `case.case_no` 复用平台编号；`kb_article.article_no` 由 `number_sequences` 生成（前缀 `KB`，宽度 6）。
- 建单来源：`case.source_object_type='employee'` + `source_object_id=<user_id>` 表示员工自助；代理人建单 `source_object_type='hr_agent'`；渠道细分写 `case.remark` 的 JSON 前缀 `{"channel":"PORTAL"}`（不新增列）。
- 租户隔离沿用平台 `tenant_id` 机制；新增表必须带租户列与索引，见 §7。

---

## §3 服务与流程

### 3.1 服务拆分

| 服务 | 职责 |
|---|---|
| `meta/services/hr_helpdesk_service.py` | 建单、回复、内部备注、分派/认领、升级、解决、关闭、重开、CSAT、SLA 扫描 |
| `meta/services/kb_article_service.py` | 文章创建/提交评审/发布/归档、有用性投票、搜索 |
| `CaseService`（既有） | 状态/阶段流转、权限校验、审计；HR 服务只调用不绕过 |

### 3.2 建单

输入：`title`、`case_type_code`、`description`、`severity`（可选）、`category_code`（可选，映射文章分类）、附件、`confidential`（员工不可自设，默认 false）。
步骤：
1. 校验 `case_type.domain='hr'`、`status='active'`、当前用户具备该类型 eligibility（`case_type.config.eligible_org_types` 可选）。
2. 创建 `case`：`status='open'`、`stage='triage'`、`opened_by=当前用户`、`source_object_type='employee'`、`org_id` 取用户主组织。
3. 计算 SLA：`first_response_due_at = now + first_response_hours`（工作时间日历）；`due_at = now + due_days`。
4. 写首条 `case_message(visibility=PUBLIC, direction=EMPLOYEE, body=description)`。
5. 通知队列（按 `case_type` + `org_id` 找代理组；无组则通知 HR 管理员）。

### 3.3 回复与首响

- 代理人回复：写 `case_message(visibility=PUBLIC, direction=AGENT)`；若 `first_responded_at` 为空 → 写入当前时间（**只写一次**）；`stage` 从 `assigned`/`waiting_employee` → `in_progress`。
- 内部备注：写 `case_message(visibility=INTERNAL, direction=AGENT)`，不触发首响、不通知员工。
- 员工回复：写 `case_message(visibility=PUBLIC, direction=EMPLOYEE)`；`stage` 从 `waiting_employee` → `in_progress`；通知责任人。
- 模板：一期用 `case_type.config.reply_templates`（`[{code,title,body}]`），服务端变量替换仅允许 `{{employee_name}}`/`{{case_no}}`/`{{hr_owner}}`，不做模板设计器。

### 3.4 分派、认领、升级

- 认领：`owner_user_id` 为空 → 当前代理；`stage='assigned'`；写审计。
- 分派：需 `hr_case:assign`；改 `owner_user_id` + `org_id`（可选）；**不重算** `first_response_due_at` / `due_at`（D-B6-06）。
- 升级：需 `hr_case:escalate`；提升 `severity`、通知上级、可选创建 `task(type='hr_escalation')` 指向责任人；不改变 SLA 时间戳。

### 3.5 解决、关闭、重开

- 解决：需 `hr_case:process`；校验 `resolution_note` 非空、`close_code` 按 `case_type.is_close_code_required`；写 `resolved_at/by`、`status='resolved'`、`stage='resolved'`；触发 CSAT 邀请作业。
- 关闭：手工（`hr_case:close`）或自动（作业）；写 `closed_at/by`、`status='closed'`。
- 重开：员工/代理在窗口内可重开；校验见 §2.6；写 `reopen_count += 1` 并清空解决/关闭字段。

### 3.6 CSAT

- 触发：`status='resolved'` 且 `case_type.config.csat_enabled=true`，解决后 1 天发送一次邀请（通知去重键 `case:{id}:csat`）。
- 提交：员工在门户对本人 case 提交 `csat_score`(1–5) + 可选 comment；`csat_submitted_at` 非空后拒绝重复提交。
- 口径：仅已解决/已关闭可提交；**不**做对外 FCR 口径。

### 3.7 SLA 扫描作业

`hr_helpdesk_sla_scan`（平台调度，间隔取控制参数 `HR_SLA_SCAN_MINUTES`，默认 15）：
1. **首响超期**：`first_response_due_at < now` 且 `first_responded_at IS NULL` 且 `status IN (open,in_progress)` 且未挂起 → 通知责任人/主管（去重键 `case:{id}:first_response`）。
2. **解决超期**：`due_at < now` 且 `status NOT IN (resolved,closed,cancelled)` → 通知责任人/主管（去重键 `case:{id}:resolution`）。
3. **自动关闭**：`status='resolved'` 且 `resolved_at + close_after_days < now` → 调 `CaseService.close(system)`。
4. **CSAT 邀请**：见 §3.6。
要求：单次扫描幂等；通知去重落 `notification_dedupe`/消息中心既有机制；作业失败不阻断下一次。

### 3.8 知识库

- 生命周期：`draft → in_review → published → archived`；`in_review → draft` 可退回；发布时 `published_at=now`、`version += 1`。
- 权限：`kb_article:manage` 可建/改草稿；`kb_article:publish` 可发布/归档；员工只读已发布。
- 搜索：标题/摘要/正文/分类关键词（`ILIKE`，上限 50 条）；**SQL 前置** `status='published'` + `sensitivity IN ('PUBLIC','INTERNAL')` + 未过期。
- 反馈：`POST /self/help/articles/<id>/feedback {helpful, reason_code?, query_text?, source}` → 写 `kb_article_feedback` 事件；同日同人同文去重；文章列表的有用率读时聚合。
- 关联：工单详情可「引用文章」→ 写 `case_link(relation='kb_article', object_type='kb_article', object_id=<id>)`；文章详情展示「被哪些工单引用」仅 HR 可见。
- 推荐：建单页按 `category_code` 取已发布 3 篇；不做语义推荐；一期不建向量/图谱。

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
| POST | `/api/v1/self/help/cases` | 建单（title/type/description/attachments） |
| GET | `/api/v1/self/help/cases` | 我的工单（仅本人；不含 INTERNAL） |
| GET | `/api/v1/self/help/cases/<id>` | 工单详情 + PUBLIC 消息时间线 + CSAT 状态 |
| POST | `/api/v1/self/help/cases/<id>/messages` | 员工回复（PUBLIC） |
| POST | `/api/v1/self/help/cases/<id>/close` | 员工关闭（resolved 后） |
| POST | `/api/v1/self/help/cases/<id>/reopen` | 员工重开（窗口内） |
| POST | `/api/v1/self/help/cases/<id>/csat` | 提交满意度（一次） |

约束：所有接口按当前登录人过滤；任何 `INTERNAL` 消息不得序列化；附件走既有 `/api/v1/self/attachments`。

### 4.2 HR 代理（BO 既有端点 + 动作）

- 列表/详情：`/api/v2/bo/case`（筛选 `case_type_code` / `status` / `owner_user_id` / `confidential`）。
- 动作（`case` 上新增）：
  - `hr_claim`（认领）、`hr_assign`（分派，入参 `owner_user_id`/`org_id`）、`hr_escalate`（升级，入参 `severity`/`reason`）
  - `hr_resolve`（解决，入参 `resolution_note`/`close_code`）、`hr_close`、`hr_reopen`
- 消息：`/api/v2/bo/case_message` 受 `case_message:create` 保护；内部备注需 `case_message:read_internal`。

---

## §5 UI

| 页面 | 形态 | 要点 |
|---|---|---|
| 员工帮助中心 `/self/help` | 自助页 | 搜索框 + 分类 + 热门文章 + 「联系 HR」建单入口；建单前展示同分类 3 篇推荐 |
| 我的工单 `/self/help/cases` | 自助列表 | 状态/时间线/未读；`views` 只声明 `table`（不引入看板） |
| 工单详情（员工） | 自助详情 | PUBLIC 消息时间线、附件、关闭/重开、CSAT（一次） |
| HR 工单工作台 | `case` 对象列表（`ui_view_config`） | 筛选：类型/状态/责任人/机密/超期；标记：我的队列、首响超期、解决超期；动作：认领/分派/升级/解决/关闭 |
| 工单详情（HR） | `case` 详情 | 基本信息、消息时间线（PUBLIC/INTERNAL 分栏）、SLA 倒计时、关联知识/事务、处置动作、审计 |
| 知识库管理 | `kb_article` 对象列表/详情 | 状态筛选、过期提醒标记；动作：提交评审/发布/归档；预览 |

UI 约束：
- 复用 `MetaListPage` / `DetailPage` / `attachment` 组件；不新增页面形态。
- 员工侧消息渲染必须走服务层已过滤的数据，前端不再按 `visibility` 过滤（避免泄露双保险失效）。
- 状态徽标用既有枚举 badge；SLA 倒计时用既有 `countdown` renderer（`due_at` / `first_response_due_at`）。

---

## §6 权限与数据范围

| 权限码 | 授予 | 作用 |
|---|---|---|
| `hr_case:agent_read` | HR 代理 | 读 HR 域 case（受组织范围约束） |
| `hr_case:process` | HR 代理 | 回复/内部备注/解决 |
| `hr_case:assign` | HR 主管 | 分派/改派 |
| `hr_case:escalate` | HR 主管 | 升级 |
| `hr_case:close` | HR 主管/系统 | 关闭 |
| `hr_case:reopen` | 员工（本人）/HR 代理 | 重开 |
| `hr_case:view_confidential` | HR 主管 | 读机密工单 |
| `kb_article:read` | 全员 | 读已发布文章 |
| `kb_article:manage` | HR 知识管理员 | 建/改草稿、提交评审 |
| `kb_article:publish` | HR 知识管理员 | 发布/归档 |
| `case_message:read_internal` | HR 代理 | 读内部备注 |

数据范围：
- 员工：`opened_by = 当前用户`，且不返回 `INTERNAL`。
- HR 代理：`case_type.domain='hr'` + `org_scope`；`confidential=true` 需额外 `hr_case:view_confidential`。
- 跨组织协作：仅通过分派显式授权，不做默认全局可见。

---

## §7 迁移与播种

| # | 内容 |
|---|---|
| 1 | `case` 加列：`confidential` / `first_response_due_at` / `first_responded_at` / `csat_score` / `csat_comment` / `csat_submitted_at`（全部可空，带默认值），索引 `idx_cases_first_response (status, first_response_due_at)` |
| 2 | 新表 `case_messages`（租户列 + 索引 `(case_id, created_at)`），`case_id` 外键 `ON DELETE CASCADE` |
| 3 | 新表 `kb_articles`（租户列 + 两个索引），`article_no` 唯一；含 `sensitivity` / `content_hash` / `reviewed_by` / `reviewed_at` / `ai_generated` |
| 4 | 新表 `kb_article_feedback`（租户列 + 索引 `(article_id, created_at)`） |
| 5 | 枚举：`kb_article_category` / `kb_article_status` / `kb_article_sensitivity` / `kb_feedback_reason` / `kb_feedback_source` / `case_channel` |
| 6 | 权限：§6 的 11 个权限码，按 HR 代理/主管/知识管理员/全员分组 |
| 7 | 控制参数：`HR_SLA_SCAN_MINUTES=15`、`HR_DEFAULT_FIRST_RESPONSE_HOURS=8`、`HR_DEFAULT_CLOSE_AFTER_DAYS=7`、`HR_DEFAULT_REOPEN_DAYS=7`、`HR_CSAT_ENABLED=true` |
| 8 | `case_type` 种子：`HR_POLICY_INQUIRY`（政策咨询）、`HR_TRANSACTION_ISSUE`（事务异常）、`HR_COMPLAINT`（投诉建议）、`HR_CASE_APPEAL`（争议申诉）；`domain='hr'`，`stages` 按 §2.6，`config` 写首响/关闭/重开/CSAT/模板 |
| 9 | 编号：`number_sequences` 前缀 `KB`（文章）；`case` 复用既有编号 |
| 10 | 菜单：员工「帮助中心」、HR「工单工作台」「知识库」；通过 BO YAML 声明，不手写菜单 SQL |
| 11 | 快照：执行 `sync_schema --generate` 更新 `generated_schema.sql`，迁移与快照同提交 |

---

## §8 验收

| ID | 场景 | 断言 |
|---|---|---|
| A-1 | 员工建单 | `case` 落库：`domain='hr'`、`status='open'`、`stage='triage'`、`source_object_type='employee'`、首条 PUBLIC 消息、首响/解决时限已计算 |
| A-2 | 首次响应 | 第一条代理人 PUBLIC 回复写 `first_responded_at`；第二条不覆盖 |
| A-3 | 改派 | 改 `owner_user_id` 后 `first_response_due_at` / `due_at` 不变 |
| A-4 | 可见性 | 员工列表/详情仅本人；`INTERNAL` 消息不出现在任何自助接口/导出/通知 |
| A-5 | 自动关闭 | `resolved_at + close_after_days < now` 的工单被关闭；重复扫描幂等 |
| A-6 | 重开 | 窗口内重开成功且 `reopen_count+1`；超窗/超次数拒绝；解决/关闭字段被清空 |
| A-7 | CSAT | 1–5 一次提交；重复提交拒绝；未解决不可提交；可按分数聚合 |
| A-8 | 知识生命周期 | `draft→in_review→published→archived` 合法；无 `kb_article:publish` 不能发布；发布 `version+1`、写 `published_at` |
| A-9 | 文章搜索 | 只返回 `published + sensitivity∈(PUBLIC,INTERNAL) + 未过期`；`HR_ONLY/CONFIDENTIAL` 与草稿不可见 |
| A-10 | 文章关联 | 工单引用文章写 `case_link(relation='kb_article')`；不重复插入 |
| A-11 | SLA 扫描 | 首响/解决超期各通知一次（去重键生效）；挂起期间不提醒；作业幂等 |
| A-12 | 机密工单 | 无 `hr_case:view_confidential` 不可见；机密工单不可跨组共享 |
| A-13 | 事务边界 | 证明/信息变更仍走 `service_request`，既定契约测试不回归 |
| A-14 | UI 契约 | `case` / `kb_article` 的 list/detail/actions/filters/markers 与规格一致；员工侧无内部备注入口 |
| A-15 | 权限与租户 | 权限矩阵逐条断言；新增表租户隔离查询不出跨租户数据 |
| A-16 | 迁移契约 | 迁移建表/加列与 `generated_schema.sql` 快照一致；`tolerance` 门禁通过 |
| A-17 | AI 就绪契约 | `kb_article` 的 `sensitivity` 过滤发生在检索 SQL；`kb_article_feedback` 事件含原因码/查询原文且同日去重；`content_hash`/`reviewed_by`/`ai_generated` 可读写；发布必须非空 `summary` 与有效 `sensitivity`；员工侧永不返回 `HR_ONLY/CONFIDENTIAL` |

---

## §9 里程碑

| # | 范围 | 主要文件 | 验收 |
|---|---|---|---|
| T1 | 对象与迁移 | `meta/schemas/case.yaml`（加列）、新增 `case_message.yaml` / `kb_article.yaml` / `kb_article_feedback.yaml`、迁移（表/列/枚举/权限/参数/编号）、快照 | A-1/A-16/A-17 |
| T2 | HR 服务内核 | `meta/services/hr_helpdesk_service.py`：建单/回复/首响/内部备注/分派/认领/升级/解决/关闭/重开/CSAT | A-2/A-3/A-6/A-7 |
| T3 | SLA 与作业 | `hr_helpdesk_sla_scan`（首响/解决超期、自动关闭、CSAT 邀请、去重） | A-5/A-11 |
| T4 | 员工自助 API | `meta/api/self_service_api.py` 新增 `/self/help/*`，内部备注双重过滤 | A-1/A-4/A-7/A-9 |
| T5 | 知识库服务 | `meta/services/kb_article_service.py`：生命周期/检索前置权限过滤/反馈事件/聚合/关联 | A-8/A-9/A-10/A-17 |
| T6 | HR 工作台 UI | `case` 的 `ui_view_config`（列表/详情/动作/标记）+ 消息时间线 + 内部备注分栏 | A-14 |
| T7 | 员工帮助中心 UI | 自助帮助中心、我的工单、详情/CSAT | A-1/A-4/A-7/A-14 |
| T8 | 知识库管理 UI | `kb_article` 列表/详情/发布/归档/过期标记/反馈原因查看 | A-8/A-14/A-17 |
| T9 | 种子与菜单 | 4 个 HR case_type、知识分类、菜单、控制参数默认值 | A-1/A-14 |
| T10 | 契约与回归 | `test_hr_helpdesk_service.py`、`test_hr_helpdesk_self_service.py`、`test_kb_article.py`（含 AI 就绪与权限过滤）、`test_ui_helpdesk_contracts.py`、前端 vitest | A-1–A-17 |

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

---

## §11 测试与门禁

- 后端：`python d:\filework\test.py --file meta/tests/service/hr/test_hr_helpdesk_service.py,meta/tests/api/test_hr_helpdesk_self_service.py,meta/tests/service/hr/test_kb_article.py,meta/tests/api/test_ui_helpdesk_contracts.py`
- 迁移/快照：`python d:\filework\test.py --file meta/tests/migrations`（或仓库既有 tolerance 门禁）
- 前端：`npx vitest run src/views/self/__tests__ src/components/business/HelpCenter/__tests__`（按 T7/T8 实际路径）
- 数据边界：租户 SQL 门禁、PII 默认掩码、权限矩阵逐条断言。

---

## §12 变更记录

| 版本 | 日期 | 说明 |
|---|---|---|
| v1.0 | 2026-12-14 | 首版：复用 `case`/`case_type`，新增 `case_message` / `kb_article`；确认 SLA/队列/机密/消息/知识/CSAT 口径（D-B6-01…15） |
| v1.1 | 2026-12-14 | 引入「AI 就绪」约束（D-B6-16…20）：`sensitivity` 检索前置过滤、`content_hash`/`reviewed_by`/`ai_generated`、`kb_article_feedback` 事件化、A-17 验收；依据 [KB + 智能体 AI 研究](research-hcm-kb-agentic-ai-2026-12-14.md) |
