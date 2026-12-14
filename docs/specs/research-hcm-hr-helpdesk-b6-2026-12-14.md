# HCM B6 HR 工单：Oracle Fusion Help Desk / Workday Help 对标研究

> 日期：2026-12-14｜性质：**研究稿（对标 + 落点建议）**，不含 DDL / 接口签名
> 用途：为 HCM Phase B6「HR 工单」的规格边界与最小对象模型提供依据
> 方法：厂商官方文档优先（标记【官方】），产品页/社区为旁证（【旁证】），检索不到的标【未验证】；访问日期均为 2026-12-14
> 上游：[HCM 路线图](roadmap-hcm-2026-12-10.md) B6 行、[平台 Case 规格](spec-platform-case-2026-11-19/spec.md)、[共享服务中心对象模型](spec-shared-service-center-object-model-2026-10-31.md)

---

## §0 结论先行

1. **不要新建 `hr_ticket` 头对象**。平台已有 [`case`](../../meta/schemas/case.yaml)（编号 / 类型 / 严重度 / 责任人 / 时限 / 解决 / 重开 / 来源多态）与 [`case_type`](../../meta/schemas/case_type.yaml)（`due_days` / `stages` / `allowed_action_codes` / `approval_rules`），B6 应把「HR 问询」做成 **case_type 配置 + 自助入口**，而不是第二套工单模型。
2. **事务类请求不要塞进 case**。证明开具、信息变更等目录化请求继续走既有 [`service_request`](../../meta/schemas/service_request.yaml) + [`service_catalog_item`](../../meta/schemas/service_catalog_item.yaml)；case 与 service_request 用来源/关联表达，不合并实体。
3. **两家产品的共同最小闭环**：主题必填、两级分类、严重度、来源、**单一责任人**、状态+子状态、首次响应/解决双 SLA（按工作时间日历）、员工可见回复与内部备注分域、知识库「草稿→评审→发布→过期」、解决后满意度。
4. **本平台真正缺的是三块**：① HR 受理配置（case_type 的 HR 类型 + 服务组/队列口径）；② 知识库对象（`kb_article`）；③ 工单消息层（员工回复 / 内部备注分域）。其余（任务、审批、附件、通知、审计、组织范围）全部复用。
5. **一期明确不做**：全渠道（SMS/社交/数字助手/Omnichannel 排队与坐席容量）、自建 BI、FCR/自助解决率承诺（两家均无官方公式）、知识文章 AI 翻译/摘要。
6. **需要拍板的两处平台级改动**：SLA 双指标的时间戳落在 `case`（可选字段）还是独立 `case_sla`；「队列/服务组」用 `case_type + org_id` 还是新增 `queue_code`。建议前者落在 `case` 可选字段、后者先用 `case_type + org_id + owner_user_id`，不新建队列对象。

---

## §1 本平台现状基线（代码核实）

| 能力 | 现状 | 依据 |
|---|---|---|
| 工单头 | 已有平台级 `case`：`case_no` / `case_type_id`+`case_type_code` / `source_object_type`+`source_object_id` / `title` / `description` / `severity` / `status` / `stage` / `owner_user_id` / `org_id` / `detected_at` / `opened_at`+`opened_by` / `due_at` / `resolved_at`+`resolved_by` / `closed_at`+`closed_by` / `close_code` / `resolution_note` / `root_cause` / `reopen_count` / `parent_case_id` / `external_ref` | [case.yaml](../../meta/schemas/case.yaml) |
| 类型配置 | 已有 `case_type`：`code` / `domain` / `source_object_types` / `default_severity` / `stages` / `reason_enum_type_id` / `allowed_action_codes` / `approval_action_codes` / `approval_rules` / `due_days` / `action_due_days` / `verification_days` / `close_requires_verification` | [case_type.yaml](../../meta/schemas/case_type.yaml) |
| 处置动作 | 已有 `case_action`：动作提出→审批→执行→完成，`executor_key` 指领域执行器；审批复用 `tasks(type=approval)` | [case_action.yaml](../../meta/schemas/case_action.yaml) |
| 关联 | 已有 `case_link`（relation / object_type / object_id / direction），来源与父子不重复落此表 | [case_link.yaml](../../meta/schemas/case_link.yaml) |
| 任务 / 审批 | 已有 `tasks`：`type` / `status` / `priority` / `executor_type` / `due_at` / `sla`(json) | [task.yaml](../../meta/schemas/task.yaml) |
| 附件 / 通知 | 复用 `attachment_links`、消息中心（`notification_*` / `message_occurrence` 仅系统消息） | 平台既有能力 |
| 自助门户 | 已有 `self_service_api.py`：目录、我的请求、详情、取消、附件、福利、工资条 | `meta/api/self_service_api.py` |
| 目录化请求 | 已有 `service_request`（双组织、目录项、审批、完成/关闭）+ `service_request_line` | [service_request.yaml](../../meta/schemas/service_request.yaml) |
| 知识库 | **无** | 全仓无 `kb_*` / `knowledge*` 对象 |
| 工单消息 | **无独立对象**；`case_action.remark` 与 `case.resolution_note` 不能承载双向对话与内部备注分域 | — |
| 队列/服务组 | **无队列对象**；`case` 只有 `owner_user_id` + `org_id`，列表标记提供「我的队列」过滤 | [case.yaml](../../meta/schemas/case.yaml#L724-L744) |

**判断**：B6 的增量应集中在「知识库 + 消息层 + HR case_type 配置 + 自助入口」，而不是重建工单内核。

---

## §2 产品定位

### 2.1 Oracle Fusion Cloud HCM

- 正式名称 **Human Resources Help Desk**（HR Help Desk），Redwood 版本泛化为 **Help Desk** offering，含 **HR Service Requests** 与 **Internal Service Requests** 两种 usage；HR 请求用独立 stripe 码 **HRHD**，其他内部请求用 **ISR**，用于隔离敏感 HR 数据【官方】[2]。
- 员工入口 **My Help**（搜知识 / 我的请求 / 建请求）；代理人侧为请求工作区（队列与分配、里程碑、Action Plan、知识检索、与请求人消息、跨部门协作）【官方】[2]。
- 支持员工、合同工、非员工（nonworkers）【官方】[2]。
- 与 B2C Service/RightNow：官方未声明同源；但知识库按 **B2B Service Knowledge Management** 实施、OTBI 主题域在 CRM/Help Desk 命名空间、角色为 HR Help Desk Agent/Manager/Administrator，说明复用 Fusion Service 的 SR / Knowledge / 队列 / OTBI 基础设施【官方】[2][6][7]；RightNow → Fusion Help Desk 的迁移案例属路径旁证【旁证】[16]。

### 2.2 Workday

- 正式名称 **Workday Help**，包含 **Case Management**（员工在 Help Center 建 case，solver 在 **Help Case Workspace** 处理）与 **Knowledge Management**（内部文章，经 Search / Assistant 检索）【官方】[10]。
- 归类 HCM → **HCM Innovation Services**，启用需先配置 People Experience【官方】[10][12]。
- 建单渠道含 Workday Help（桌面/移动）、**Assistant**、**Slack**、**Microsoft Teams**、**Email**，以及业务流程的 Service 步骤自动建单【官方】[11]。
- **Journeys 与 Help 的联动未在文档中找到**，二者为并列员工体验能力【未验证】。

---

## §3 对象模型（官方可证实部分）

| 维度 | Oracle Fusion Help Desk | Workday Help |
|---|---|---|
| 工单头 | 请求：**Subject（必填）**、Severity（Low/Medium/High，管理员设默认、员工可改）、Category、Product Group、**Primary Point of Contact（默认建单人）**、Installed Base Asset（维护场景）、Detailed Description、附件/URL【官方】[3]；另有队列/分配、里程碑、Outcome/Resolution、Action Plan【官方】[2] | Case：**case ID（可配规则）**、category + type（如 Benefits→Pensions/Health Insurance）、**confidential 标记**、flags（≤20 启用）、labels/label categories（≤100 启用）、**status + substatus（≤10 启用）**、service team、**case solver（同一时刻仅 1 人）**、follow-up date、case linking、来源（可作路由条件）、questionnaire；右侧上下文最多 15 字段【官方】[11][12] |
| 沟通 | 请求下消息线程 + 邮件线程（预览/外发显示 email thread），附件/URL 挂请求【官方】[2][3] | **case replies** 与 **internal notes** 分安全域（Help Case Messages / Help Case Internal Notes），支持附件、Workday 链接、模板消息（动态字段、文章、任务、附件，按服务组分权）【官方】[11][12] |
| 知识 | 复用 B2B Service Knowledge（文章、locale、外发邮件 KM 深链）【官方】[2][6] | 原生文章：草稿→作者协作评审→发布→过期归档；版本控制、发布/失效日期、到期前提醒作者、自动归档；附件类型白名单；读者评论反馈；相关文章自动关联（最多 3 篇、不可手工指定）【官方】[13] |
| SLA | **Service Entitlements / Coverages + Milestones**；开箱 **First Response Metric** 与 **Resolution Metric**，可改到期日、代理人标记完成【官方】[5]；可按规则自动套用，支持自定义里程碑【官方】[2] | **SLA metric + SLA schedule**（按服务组运营时间、时区、周末节假日）；可对服务组停用 SLA；**On Hold 暂停 SLA**；改派不重置计时【官方】[12] |
| 权限 | RBAC + 数据安全策略 + **HRHD/ISR 隔离** + 联系人搜索限制【官方】[2] | Domain 级：Help Case Data / Messages / Internal Notes / Process: Help Cases / View: Confidential Help Cases / Self-Service: Help Case Management；租户可选「代理人看全部或仅本服务组」；**机密 case 不可跨组共享**；Service Center Representatives 不能访问 case management【官方】[11][12] |

---

## §4 生命周期与路由

### 4.1 状态机

- Workday 默认：**New / In Progress / On Hold / Canceled / Resolved**，可加 substatus；**On Hold 暂停 SLA**；解决后超过 *Case Close Time in Days* 自动关闭；可开「所有者在解决后 7 天内重开」，超 7 天视为关闭，外部 owner 不可重开；解决前可配置 **case validations** 强制填字段；建单前可挂 questionnaire【官方】[11][12]。
- Oracle：状态可配置（Manage Service Request Statuses）；解决→员工关闭；OTBI 提供 reopen rate，说明存在重开语义；自动关闭天数按分类【官方】[2][7]（自动关闭为旁证口径）。

### 4.2 路由与分配

- Workday：**Create Case Routing Rule**（location / type / category / source / description 等）→ **Maintain Case Routing** 生效；未命中进默认服务组；**Evaluate Case Routing Rules** 可试跑；另有 eligibility rules 控制谁能建哪类 case【官方】[10][12]。
- Oracle：**Work Assignment + Assignment Mappings + Assignment Rules**，仅支持 Matching 模式；含 Omnichannel 与「防止低优先级饥饿」机制；SmartText、Action Plans、Outcomes/Resolutions、Adaptive Intelligence 请求分类辅助路由【官方】[2]。

---

## §5 渠道与自助

| 能力 | Oracle | Workday |
|---|---|---|
| 员工入口 | My Help（搜知识、建单、跟踪、消息、关闭）【官方】[3][4] | Workday Help Center（桌面/移动）【官方】[11] |
| 其他渠道 | Email Channel（独立启用）、Digital Assistant、SMS/社交（产品数据表）、Slack/Teams 内部协作【官方】[1][2] | Assistant、Slack、Teams、Email（可为无账号外部人开单/沟通）、业务流程 Service 步骤自动建单【官方】[11] |
| 自助防呆 | 知识库检索、邮件外链 KM、Digital Assistant【官方】[2] | 建单前 **case suggestions**（文章/外部网页/Learning/任务）+ 推荐文章；文章文内可直接建 case【官方】[11][12][14] |
| 多语言 | Manage Knowledge Locales / 默认知识 locale【官方】[2] | 文章 AI 翻译 25 种语言，翻译版作为新版本【官方】[13] |
| 满意度 | 请求解决后发送满意度调查，问卷类型含 **HR Help Desk Request**【官方】[9] | **Case Satisfaction Survey**（2024R2），按 case type 配置，响应可报表【官方】[15] |

---

## §6 分析口径

- Oracle OTBI 主题域：Help Desk - HR Service Requests Real Time、Internal Service Requests、Queue Resources（23C 新增，队列负载）、Inbound Messages、Omnichannel Events、Case Management、SmartText Usages【官方】[7][8]。
- Oracle 官方业务问题即指标口径：解决时长月度对比、**转派率与转派原因**、**reopen rate**、aging profile、**未分配超 1 天数量**、**代理处停留超 24 小时数量**、当前 open 严重请求与升级数、队列/资源分配耗时（仅首次分配）【官方】[7]。
- Workday 标准报表：**Help SLA Passed vs Failed**、**Help SLA Performance**（近 30 天开案）、View Open Cases by Status and Service Team / by Case Type / by Category、Case History、View Cases for Worker、Evaluate Help Case Management Configuration；知识侧 **Help Article Performance**（浏览量、Helpfulness %、负面反馈），文章指标窗口为近 30 天【官方】[11][13]。
- **FCR 与自助解决率（deflection）两家均无明确官方公式**：Workday 只把 deflection 作为收益描述，Oracle 未列出【未验证】。若自研要出这两个指标，必须先自定义口径并注明。

---

## §7 明确边界与限制（官方可证实）

- Workday：一个 case 只能一名 case solver；Service Center Representatives 不能访问 case management；外部 owner 不能重开超 7 天；迁移只支持活跃 case，保留备注/评论但不保留自定义标签；机密 case 不可跨组共享；flags ≤20、label categories ≤100、substatus ≤10、右侧上下文 ≤15 字段；文章相关文章不可手工指定、最多 3 篇【官方】[11][12][13]。
- Oracle：Help Desk 与 Internal Help Desk 多数特性需分别配置；部分邮件设置任务仅在启用 Email Communication Channel 后出现；分配仅支持 Matching 模式【官方】[2]。附件大小上限、Help Desk 知识文章审批流在检索到的文档中未见明确数值/流程【未验证】。

---

## §8 对自研 B6 的落点建议

### 8.1 必须（一期闭环）

| # | 能力 | 落点（复用优先） |
|---|---|---|
| 1 | 工单头：编号、主题必填、两级分类、严重度、来源、关联员工、服务组、**单一责任人**、状态+子状态 | **复用 `case` + `case_type`**；`case_type.code` 增加 HR 类型（如 `HR_INQUIRY` / `HR_COMPLAINT` / `HR_CASE_APPEAL`）；`severity` 复用；`source_object_type='employee'` 或 `hr_case_source` 枚举；服务组先用 `org_id` + `owner_user_id`，不新建队列对象 |
| 2 | 状态机：New / In Progress / On Hold / Resolved / Closed / Canceled + 子状态 | `case.status` + `case.stage` 由 `case_type.stages` 配置；**On Hold 暂停 SLA** 用 `holds(object_type='case')` 或状态判定；解决后 N 天自动关闭、7 天内可重开用服务/作业实现（`reopen_count` 已有） |
| 3 | 双 SLA：首次响应 + 解决，按工作时间日历，改派不重置 | `case_type.due_days` 已有「解决」口径；**首次响应**需新增可选字段（建议 `first_response_due_at` / `first_responded_at`，或独立 `case_sla`）；工作时间日历复用平台日历/班次能力；**改派不改 due** |
| 4 | 权限三档：员工仅本人、代理人按服务组/队列、机密工单 | `case` 现有 `case:read/create/update` 过宽；建议增加 **HR 代理人权限码**（如 `case:process_hr`）+ `case_type` 过滤 + `org_scope`；机密用 `case.confidential`（新增可选布尔）或 `case_type` 机密标记；内部备注单独安全域 |
| 5 | 消息层：员工可见回复 / 内部备注分域，附件、模板 | **新建 `case_message`**（`case_id` / `visibility`(PUBLIC/INTERNAL) / `direction` / `body` / `author_user_id` / `created_at` / 附件走 `attachment_links`）；模板一期用 `message_catalog` 或 `case_type` 配置文本，不做模板设计器 |
| 6 | 知识库：文章 + 分类 + 草稿/评审/发布/过期 + 反馈 + 工单关联 | **新建 `kb_article`**（`article_no` / `title` / `summary` / `body` / `category_code` / `status` / `published_at` / `expires_at` / `owner_user_id` / `version` / `helpful_yes` / `helpful_no`）；分类用枚举 `kb_article_category`，不建分类表；工单关联复用 `case_link(object_type='kb_article')`；「相关文章」一期按同分类取 3 篇，不做自动语义关联 |
| 7 | 员工自助入口 | 复用 `self_service_api.py` 模式：新增「帮助中心」页（文章搜索 + 我的工单 + 建单）；建单必填校验走 `case_type` 配置；不新建门户 |
| 8 | 满意度 | 一期在 `case` 上加 `csat_score` / `csat_comment` / `csat_submitted_at`（解决/关闭后可填一次），不建问卷引擎 |

### 8.2 可选（数据质量/效率）

1. **建单前问卷**（`case_type` 配 `intake_questions`）与 **解决前必填校验**（`case_type.close_requires_verification` 已有类似能力，扩展为必填字段集）。
2. **路由规则试跑**：`case_type` + 规则表达式 + dry-run 结果，不做黑盒自动分配。
3. **知识推荐**：建单时按 `case_type` / 关键词取 2–3 篇；文章内容里可直接建单。
4. **CSAT 报表**与文章 Helpfulness 指标；工单量、SLA 达成率、平均处理时长、重开率、Top 分类五张固定报表。
5. **邮件入站**：仅在确认有真实需求时做（Oracle 也是独立开关），一期可用「邮件通知 + 门户回复」替代双向邮件线程。

### 8.3 不做（一期）

- 全渠道（SMS / 社交 / 数字助手 / Omnichannel 排队、坐席容量、在线状态）。
- 自建 BI / 数仓；只做平台报表/视图。
- FCR、自助解决率对外承诺（口径未统一）。
- 知识文章 AI 翻译/摘要、模板设计器、复杂审批设计器。
- 第二套工单/任务模型：处理动作与审批继续复用 `tasks`，不建 `hr_task`。

---

## §9 对比总表

| 维度 | Oracle Fusion Help Desk | Workday Help | 本平台建议 |
|---|---|---|---|
| 头对象 | 请求 + 队列 + 里程碑 + Action Plan + Outcome | Case + 分类/类型 + flag/label + 服务组 + 单一 solver | 复用 `case` + `case_type` |
| 消息 | 消息线程 + 邮件线程 | replies / internal notes 分域 | 新增 `case_message`（两档可见性） |
| SLA | Entitlements + First Response / Resolution 里程碑 | SLA metric + schedule；On Hold 暂停 | `case` 可选双时间戳 + 工作日历 |
| 知识库 | B2B Service Knowledge（locale、KM 深链） | 原生文章（版本/发布/过期/反馈/翻译） | 新增 `kb_article`（最小生命周期） |
| 渠道 | 门户、Email、Assistant、SMS/社交、Slack/Teams | Help Center、Assistant、Slack/Teams、Email、自动建单 | 门户 + 邮件通知；其余不做 |
| 分析 | OTBI 主题域 + 队列资源 + reopen rate | 标准报表 + SLA/文章性能 | 固定报表 5 张 |
| 权限 | RBAC + HRHD/ISR 隔离 + 数据安全 | Domain 级 + 服务组 + 机密隔离 | `case` 权限 + HR 代理人码 + 机密标记 |

---

## §10 待确认（进入 B6 spec 前）

1. **SLA 双指标落在哪**：`case` 可选字段（推荐）vs 独立 `case_sla` 表；影响平台 `case` 的通用性与迁移。
2. **服务组/队列口径**：`case_type + org_id + owner_user_id`（推荐一期）vs 新增 `queue` 对象；后者会引入第二套分配模型。
3. **机密工单**：新增 `case.confidential`（推荐）vs 用 `case_type` 机密标记；前者可单条升级。
4. **消息层命名**：通用 `case_message`（推荐，可被其他域复用）vs HR 专属 `hr_case_message`。
5. **知识库分类**：枚举 `kb_article_category`（推荐一期）vs 分类对象（二期需要层级/权限时再升级）。
6. **CSAT**：`case` 字段（推荐一期）vs 问卷引擎。

---

## §11 研究缺口（后续补证）

- Oracle：请求状态枚举完整值、附件大小上限、Help Desk 知识文章审批流。
- Workday：Help Dashboard 具体指标清单、deflection 计算口径、Journeys 与 Help 的官方联动说明。

---

## 来源（访问日期 2026-12-14）

1. Oracle HR Help Desk Datasheet — https://www.oracle.com/human-capital-management/hr-help-desk-datasheet/
2. Oracle *Implementing Help Desk*（F77890-10）— https://docs.oracle.com/cd/G17387_01/trans/F77890-10/implementing-help-desk.pdf
3. Oracle *Using Help Desk*：Create Help Desk Request — https://docs.oracle.com/en/cloud/saas/fusion-service/faurd/create-help-desk-request.html
4. Oracle *Using Help Desk*：Request Details Page — https://docs.oracle.com/en/cloud/saas/fusion-service/faurd/help-desk-request-details-page.html
5. Oracle *Using Help Desk*：Update Milestones — https://docs.oracle.com/en/cloud/saas/fusion-service/faurd/update-milestones.html
6. Oracle *Implementing Help Desk*：Implement Knowledge — https://docs.oracle.com/en/cloud/saas/fusion-service/farhd/implement-knowledge-for-help-desk.html
7. Oracle OTBI：Help Desk - HR Service Requests Real Time — https://docs.oracle.com/en/cloud/saas/sales/faoec/Help-Desk--HR-Service-Requests-Real-Time-SA-22.html
8. Oracle Help Desk Cloud 23C What's New — https://www.oracle.com/webfolder/technetwork/tutorials/tutorial/cloud/r13/wn/helpdesk/releases/23C/23C-helpdesk-wn.htm
9. Oracle 26A B2B Service What's New：Help Desk surveys — http://docs.oracle.com/en/cloud/saas/readiness/service/26a/bsvc-26a/26A-b2b-service-wn-f43393.htm
10. Workday *Concept: Workday Help* — https://doc.workday.com/admin-guide/en-us/human-capital-management/hcm-innovation-services/workday-help/concept--workday-help.html
11. Workday *Setup Considerations: Case Management* — https://doc.workday.com/admin-guide/en-us/human-capital-management/hcm-innovation-services/workday-help/case-management/hot1559060224551.html
12. Workday *Steps: Set Up Case Management* — https://doc.workday.com/admin-guide/en-us/human-capital-management/hcm-innovation-services/workday-help/case-management/syz1562672658215.html
13. Workday *Concept: Knowledge Management* — https://doc.workday.com/admin-guide/en-us/human-capital-management/hcm-innovation-services/workday-help/knowledge-management/pcp1603232719464.html
14. Workday Help Datasheet — https://www1.workday.com/content/dam/web/en-us/documents/datasheets/enus-hcm-da-workday-help.pdf
15. Workday *Set Up Case Satisfaction Surveys* — https://doc.workday.com/admin-guide/en-us/human-capital-management/hcm-innovation-services/workday-help/case-management/set-up-case-satisfaction-surveys.html
16. Cloud Customer Connect：RightNow → Fusion Help Desk（社区旁证）— https://community.oracle.com/customerconnect/categories/help-desk/p64
