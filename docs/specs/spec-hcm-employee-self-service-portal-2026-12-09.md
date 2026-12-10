# HCM 员工自助与审批门户：实施规格

> v1.3 · 2026-12-09 · 性质：**实现规格（M3-4）**
> 状态：已评审（Q1–Q7 于 2026-12-09 认可，见 §13；§10 已按单一事实与元数据模型驱动双重审视细化，任务分解见 [tasks-hcm-self-service-portal](tasks-hcm-self-service-portal-2026-12-09.md)）
> 上游：
> - [HCM 基础主数据与入转调离](spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md) §8 M3 第 4 项
> - [人员资质 / 流动性 / 外部用工](spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md) §3.1 / §14 SS23
> - [PII 加密与访问审计](spec-hcm-pii-encryption-access-audit-2026-12-07.md)
> - [共享服务中心对象模型](spec-shared-service-center-object-model-2026-10-31.md)（`service_request` / `service_catalog_item`）
> - 既有实现：`meta/api/task_inbox_api.py`（统一收件箱）、`approval_task_service`、`process_instance_service`、`notification_inbox_service`
> 范围：员工侧自助视图（本人档案、资质、合规状态）、HR 服务目录申请、证明开具、我的申请进度、敏感字段查看申请、消息入口。
> 非范围：新审批引擎、新流程引擎、薪资条、招聘 ATS、排班、经理团队视图（P2）、外部人员自助（SS23 禁止）。

---

## 0. 实现契约摘要（实现期只读本节）

| # | 契约 | 落地方式 |
|---|---|---|
| K1 | 门户是**入口层**，不是第二套审批 / 流程引擎 | 审批复用 `tasks(type='approval')` 与现成收件箱；流程只对转岗 / 离职复用 `process_instances`；门户不建待办表 |
| K2 | 申请单唯一真源 = `service_requests` + `service_request_lines` | 员工申请统一落共享服务请求；不新建 `hr_request` 头表，不复制状态机 |
| K3 | 可申请项唯一真源 = `service_catalog_items` | HR 目录以 `HR_*` 编码 seed；`requires_approval` / `approval_policy` 决定是否走审批 |
| K4 | 档案变更字段级明细 = 唯一新表 `person_change_request_lines` | 一行一个字段变更（对象 / 字段 / 新值 / 并发令牌），挂 `service_request_lines`；旧值不落表，履约后由服务写人员事实表 |
| K5 | 自助视图只读聚合，写操作只走申请 | `GET /self/*` 只读；不存在「员工直接 PATCH 业务表」的通道 |
| K6 | 请求人身份由登录态解析 | `users.party_id` → 在职 `employee`；`requester_party_id` 不接受客户端传入，客服端伪造即 403 |
| K7 | 字段分级与掩码复用 PII 规范 | L1 自见明文 / L2 掩码（末四位）/ L3 不返回；查看 L2 / L3 走既有 `pii_reveal_request` 审批 |
| K8 | 履约按目录编码分发，单一入口 | `employee_self_service_service.fulfill()` 内注册表：`HR_PROFILE_CHANGE` / `HR_EMPLOYMENT_CERT`；门户外不写人员表 |
| K9 | 状态唯一真源 = `service_requests.status` | 门户与消息不缓存状态；「我的申请」按 `requester_party_id` 直查 |
| K10 | 外部人员与系统账号禁止自助 | `external_worker` 无员工角色（SS23）；`user.party_id` 为空或非在职员工直接拒绝 |
| K11 | 申请状态只有状态机可写 | 提交走 BO `crud_update`（状态机校验）、审批走 `decision_actions`（`{bo}.approve` / `{bo}.reject` 由 `generic_action` 落库）；门户服务不得 `UPDATE service_requests SET status` |
| K12 | 旧值不落快照 | 变更前值读 `target_id` 指向的受控行（生效型表按 `effective_end_date` 取当日有效行），不在明细表存第二份；掩码在读取时计算 |
| K13 | 审批通过 ⇒ 已履约 | 履约在审批决策同一事务内执行；失败则决策回滚，任务保持待办，不允许出现「已批准但未写人员表」 |
| K14 | handler 与目录项双向闭合 | active 的 `HR_*` 目录项必须有履约 handler，handler 必须有对应 active 目录项；缺一即为启动自检/测试失败 |

---

## 1. 定位：与既有审批入口的关系

### 1.1 已有能力（直接复用，不重建）

| 能力 | 既有实现 | 门户如何使用 |
|---|---|---|
| 审批任务 | `tasks(type='approval')` + `approval_task_service` + `/api/v1/task-inbox` | 审批人仍在统一收件箱处理，门户不新增审批视图 |
| 审批对象注册 | `service_request.yaml` 的 `approval: {table: service_requests}` | 提交申请即按既有策略生成审批任务 |
| 流程状态机 | `process_instances.state`（`process_instance_service`） | 仅转岗 / 离职入口（P1）创建流程实例，复用 M2 四命令 |
| 服务目录 / 请求 | `service_catalog_items` / `service_requests` / `service_request_lines` | 员工申请的唯一载体 |
| 消息 | `notification_inbox_service` + `notification_delivery` | 门户「消息」直接复用，不建站内信表 |
| 敏感字段查看 | `pii_reveal_request_service`（申请存 `person_documents`，`doc_ref_type=person_pii_reveal_request`） | L2 / L3 字段查看申请复用 |
| 人员事实表 | `person_profile` / `person_contacts` / `dependents` / `person_bank_accounts` / `person_identifications` / `person_documents` / `qualification_holdings` / 合规子域 | 只读聚合；变更由履约服务写 |

### 1.2 门户新增的增量

| 增量 | 说明 | 为何不能只靠审批中心 |
|---|---|---|
| 员工侧入口 | 「我要办理」目录、申请表单、我的申请 | 收件箱只服务审批人，不提供发起 |
| 本人数据视图 | 档案 / 资质 / 合规状态聚合，按字段分级裁剪 | 审批中心不展示个人档案，也不解决本人可见范围 |
| 申请 → 业务动作 | 目录编码 → 校验 → 人员表生效 / 证明文件生成 | 审批只给结论，不产生人事事实 |
| 结果回显与通知 | 待补件、驳回原因、已完成、撤销 | 审批侧只有待办角标 |

### 1.3 明确不做

- 不新建 `approval_*` / `todo_*` 表；不复制 `tasks` 状态机。
- 不把 `process_instance` 当作申请单：无雇佣变更的申请（联系方式、证明）不进流程实例。
- 不对员工开放 `service_requests` 通用写接口：所有写经 `/api/v1/self/requests`，字段白名单在服务层强制。

---

## 2. 角色与可见范围

| 角色 | 能力 | 判定 |
|---|---|---|
| 员工（本人） | 查看本人档案 / 资质 / 合规；发起目录内申请；查看与撤销本人申请；下载本人证明 | 登录用户 `party_id` → 在职 `employee` |
| 审批人 / HR | 在统一收件箱处理审批；履约由服务自动执行，必要时人工补件 | 既有审批策略与角色，不在本文展开 |
| 经理 | 团队视图（P2） | `assignment.reports_to_position_id` 生效后另行立项 |
| 外部人员 | **无自助权限** | SS23；接口层返回 403，前端不展示入口 |
| 系统 / 服务账号 | **无自助权限** | `user.party_id` 为空即拒绝 |

---

## 3. 领域模型

```text
service_catalog_items（HR_* 目录项：是否需审批 / 审批策略 / 默认承接组织）
        │
service_requests（申请头：requester_party_id + status）
        ├── service_request_lines（申请项：catalog_item_id）
        └── person_change_request_lines（仅档案变更：字段级 diff）
                 │
        tasks(type='approval')  ← 统一收件箱
                 │
        employee_self_service_service.fulfill()
                 ├── HR_PROFILE_CHANGE  → person_contacts / dependents / person_profile（生效日新序列）
                 ├── HR_EMPLOYMENT_CERT → person_documents（证明文件）
                 └── HR_QUALIFICATION_RENEWAL（P1）→ qualification_holdings（待验证）
```

---

## 4. 数据模型

### 4.1 复用对象（不新增列）

| 对象 | 表 | 门户用途 | 写入方 |
|---|---|---|---|
| 服务目录项 | `service_catalog_items` | HR 可申请清单 | 元数据 CRUD / seed |
| 服务请求 | `service_requests` | 申请头（`requester_party_id` = 本人 party） | `employee_self_service_service` |
| 服务请求行 | `service_request_lines` | 申请项（`catalog_item_id`） | 同上 |
| 审批任务 | `tasks` | 审批 / 待办 | `approval_task_service` |
| 证明文件 | `person_documents` | 在职证明等 | `employee_self_service_service` |
| 消息 | `notification_inbox` / `notification_deliveries` | 结果通知 | `notification_*` |
| 敏感查看 | PII 揭示申请（`person_documents` + `doc_ref_type=person_pii_reveal_request`） | L2 / L3 查看申请 | `pii_reveal_request_service` |

### 4.2 新增：`person_change_request_lines`（档案变更明细）

> 仅承载「档案变更类」申请；证明开具不产生明细行。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| request_line_id | int | NOT NULL | FK `service_request_lines.id`（申请项行） |
| seq | int | NOT NULL | 行内序号（1 / 2 …），仅表达顺序 |
| target_object | varchar(32) | NOT NULL | `person_profile / person_contact / dependent`（枚举 `person_change_target`；P1 扩银行卡 / 证件） |
| target_id | int | NULL | 受控行 ID；空 = 新增 |
| change_action | varchar(16) | NOT NULL | `create / update`（P0；`delete` 因前值无法追溯，留 P1 并另加归档列） |
| field_name | varchar(64) | NULL | 字段名；`create` 时为空 |
| new_value | text | NULL | 变更意图值；敏感字段按 PII 规范加密（P1） |
| base_version | int | NULL | 并发令牌：提交时 `target_id` 行的 `version`，仅用于履约冲突检测，不展示 |
| apply_status | varchar(16) | NOT NULL DEFAULT 'pending' | `pending / applied / failed`（枚举 `person_change_apply_status`） |
| applied_at | datetime | NULL | 履约写入完成时间 |
| remark | varchar(256) | NULL | |

唯一：`UNIQUE (tenant_id, request_line_id, seq)`；索引：`(request_line_id, apply_status)`。

**单一事实取舍（相对 v1.1 删除 6 列 / 5 组）**

| 删除列 | 原因 | 替代来源 |
|---|---|---|
| `request_id` / `line_no` | 与 `service_request_lines` 重复编号 | `request_line_id` 外键；请求头经行表两跳可得 |
| `person_id` | 恒等于请求头 `requester_party_id` | `service_request_lines → service_requests.requester_party_id`（提交时服务层强制相等） |
| `old_value_masked` | 旧值是受控行的既有事实 | 读 `target_id` 行 + 读取时掩码；delete 不开放规避「删后无据」 |
| `new_value_masked` | 掩码可由 `new_value` 派生 | 读取时经 PII 掩码函数生成，避免两列漂移 |
| `value_type` | 字段类型属元数据 | `meta/schemas/*.yaml` 按 `target_object + field_name` 解析 |

`apply_status` 只保留三种：`rejected / cancelled` 由请求头状态派生（K9），不再落第二套状态。

约束（服务层强制，不落库）：
1. `change_action=update` 时 `target_id` / `field_name` 必填；
2. 字段白名单按目录项配置（P0：`person_contact` 的联系方式与地址、`dependent` 家庭信息）；
3. 敏感对象（`person_bank_account` / `person_identification`）在 P0 **不开放**，P1 起走加密列；
4. `target_object` 必须是该目录项 handler 声明支持的集合，越界即 422。

### 4.3 目录项 seed（`service_catalog_items`）

| code | 名称 | requires_approval | P0 | 履约 handler |
|---|---|---|---|---|
| `HR_PROFILE_CHANGE` | 个人信息变更 | 是（直属主管 + HR） | ✅ | 写 `person_*`（生效日新序列） |
| `HR_EMPLOYMENT_CERT` | 在职 / 离职 / 收入证明 | 是（HR） | ✅ | 生成 `person_documents` |
| `HR_QUALIFICATION_RENEWAL` | 资质续期 | 是（HR） | P1 | 新增 `qualification_holdings`（待验证） |

seed 口径：`status=active`、`default_priority=medium`、`provider_org_id` 取 HR 服务组织（Q1）；审批策略快照写 `approval_policy`，不新增策略表。

---

## 5. 接口契约

前缀 `/api/v1/self`，全部要求登录态；响应字段按 §7 分级裁剪。

鉴权口径：只挂 `login_required`，**不**使用 `require_permission`，**不**登记进 `meta/services/auth_middleware.py` 的 `SELF_SERVICE_WHITELIST`（该表是精确路径匹配且语义为「跳过权限码校验」，无法覆盖 `/api/v1/self/<id>` 这类带参路径）。自助边界由服务层身份判定强制，前端菜单显隐只作体验，不作安全依据。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/profile` | 本人档案聚合：基础信息、联系方式、家庭、证件（掩码）、银行卡（掩码）、文档、资质、合规概览 |
| GET | `/profile/compliance` | 合规概览（复用 `compliance_overview`，剔除 `restriction_note` / `document_id`） |
| GET | `/catalog` | 可申请项（仅 active 且对员工开放的目录项） |
| POST | `/requests` | 发起申请：`{catalog_code, payload, expected_date?}`；档案变更的 `payload` 为字段数组 |
| GET | `/requests` | 我的申请（按登录人 `party_id` 过滤；支持 `status` / 分页） |
| GET | `/requests/{id}` | 申请详情：状态、审批进度（只读任务摘要）、变更行、产出文档 |
| POST | `/requests/{id}/cancel` | 撤销：仅 `draft / submitted`；已批准由 HR 走驳回 |
| GET | `/requests/{id}/documents/{document_id}/download` | 下载本人证明文件；校验文档归属 |
| POST | `/pii-reveal` | L2 / L3 字段查看申请（P1，复用既有服务） |
| GET | `/tasks` | 我的入职 / 离职旅程任务（P1，读 `journey_tasks`） |
| GET | `/notifications` | 消息（复用 `notification_inbox_service`，本前缀只做转发） |

### 5.1 发起申请流程

1. 解析登录态：`user.party_id` → 在职 `employee`；失败 403。
2. 校验目录项：`status=active` 且允许员工申请。
3. 按 `catalog_code` 校验 `payload`（字段白名单 / 类型 / 必填）。
4. 创建 `service_requests`：`requester_party_id=本人`、`requester_org_id=主任职组织`（Q1）、`provider_org_id=目录默认承接组织`、`title` 由目录模板生成。
5. 创建 `service_request_lines`；档案变更同时写 `person_change_request_lines`（`pending`）。
6. `requires_approval` → 生成审批任务；否则直接履约。
7. 发 `service.request_submitted` 事件。

### 5.2 审批结果回调 → 履约

| 审批结果 | 动作 |
|---|---|
| 通过 | 审批 decision action 置 `approved` → 同一事务内 `fulfill()` 写人员事实 / 生成文档 → `completed`；变更行 `apply_status=applied` + `applied_at` |
| 驳回 | `status=rejected`；变更行不写（`rejected` 由请求头派生）；保留历史，不物理删除 |
| 撤销 | `status=cancelled`；变更行不写（`cancelled` 由请求头派生） |

履约要求：
- 所有人员表写入走生效日机制（`effective_start_date` = 审批通过日或申请指定生效日，`effective_sequence` 递增）；不覆盖历史行。
- 幂等：以 `request_line_id + seq` 去重，重复回调直接返回已应用结果，不重复写入。
- 证明文件：生成后登记 `person_documents`（`document_type` = 证明类型，`is_sensitive` 按类型），文档下载继续走既有掩码与审计。

---

## 6. 前端结构

| 页面 | 路由 | 内容 |
|---|---|---|
| 我的信息 | `/self-service/profile` | 分区展示档案 / 资质 / 合规；掩码字段 + 查看按钮 |
| 我要办理 | `/self-service/catalog` | HR 目录卡片；点击进入申请表单 |
| 我的申请 | `/self-service/requests` | 状态筛选、进度、撤销、产出文档下载 |
| 消息 | `/self-service/notifications` | 复用消息组件 |
| 审批（不新建） | 既有 TaskCenter | 审批人仍从统一收件箱进入 |

组件约束：
- `MaskedField`（L2 末四位 + 查看申请入口）、`SectionCard`、`RequestTimeline` 三个通用组件，避免每页重复实现。
- 外部人员与无 `party_id` 账号不渲染自助菜单。

---

## 7. 权限与隐私

| 级别 | 字段示例 | 自助视图 |
|---|---|---|
| L1 自见 | 姓名、工号、组织、职位、联系方式、家庭关系 | 明文 |
| L2 敏感 | 银行卡号、证件号、证照编号 | 掩码（末四位）；查看需 `pii_reveal` 审批 |
| L3 高敏 | 健康检查限制说明、薪酬、绩效 | P0 不返回；按既有角色单独授权 |

规则：
1. 所有 `GET /self/*` 强制 `person_id = 当前 party`，忽略任何客户端 `person_id` 参数。
2. 下载文档校验 `person_documents.person_id` 归属，越权返回 404（不泄露存在性）。
3. 申请详情中的审批人意见按角色裁剪；不返回审批策略内部字段。
4. 所有自助写操作以 `service_requests` 为载体留痕（谁、何时、申请什么），敏感查看另记访问审计。

---

## 8. 事件

新增 5 个事件，按 Q5 结论归共享服务中心契约（publisher = 服务层 `employee_self_service_service`，经 `meta/core/event_outbox.py::enqueue_event` 与业务同事务写入）：

| 事件 | payload 最小字段 | 订阅方 |
|---|---|---|
| `service.request_submitted` | `request_id, request_no, catalog_code, requester_party_id, submitted_at` | 审批 / 通知 |
| `service.request_approved` | `request_id, catalog_code, approved_at` | 履约 / 通知 |
| `service.request_rejected` | `request_id, catalog_code, rejected_at, reason_code` | 通知 |
| `service.request_completed` | `request_id, catalog_code, completed_at, document_id?` | 通知 / 下游 |
| `service.request_cancelled` | `request_id, cancelled_at` | 通知 |

落地位置：
- 常量登记 `meta/core/event_names.py`（与 `PROCESS_INSTANCE_CREATED` 同段），并加入汇总集合；
- 发布只经 outbox（不直接调用订阅方），保证「状态落库」与「事件可见」的原子性；
- HCM 侧只订阅，不反向写 `service_requests`。

约束：事件只带业务键与状态，不带档案字段值；`new_value` / 人员表任何字段不得进入 payload（契约测试断言键白名单）。

---

## 9. 单一事实审计

### 9.1 事实清单（唯一生产者）

| # | 事实 | 唯一生产者 | 唯一读取路径 | 写入禁令 |
|---|---|---|---|---|
| F1 | 申请状态 | 状态机：提交 = BO `crud_update`；审批 = `decision_actions`（`generic_action`）；完成 = `fulfill()` 经 BO 更新 | `service_requests.status` | 门户 API 禁止直写 status；前端 / 审批任务不得回写 |
| F2 | 申请项 | `employee_self_service_service` 建 `service_request_lines` | 行表 `catalog_item_id` | 前端不得传行 ID / 行号 |
| F3 | 变更意图 | 提交时写 `person_change_request_lines`；履约后仅 `apply_status / applied_at` 可变 | 明细表 | 不得用 `description` 存 JSON 替代；已 applied 行不可改值 |
| F4 | 人员档案值 | `fulfill()` 写 `person_*`（生效型表按新序列） | `person_*` 表 | 门户 / 审批任务直接 PATCH |
| F5 | 变更前值 | `target_id` 指向的受控行 | 该行字段（读取时掩码） | 明细表复制旧值 |
| F6 | 生效日 | `fulfill()` 解析并写入人员表 | 人员表 `effective_start_date` | 明细表存生效日；请求头 `expected_date` 只作输入 |
| F7 | 证明文件 | `fulfill()` 写 `person_documents` | `person_documents`（`document_type_code`） | 门户自建文件表 / 临时目录长期存放 |
| F8 | 审批待办 | `approval_task_service` 建 `tasks(type=approval)` | `tasks` + 统一收件箱 | 门户自建待办表；门户改任务状态 |
| F9 | 可申请项 | `service_catalog_items`（配置） | 目录表 | 前端硬编码申请类型；handler 反向写目录 |
| F10 | 身份映射 | 账号 `users.party_id`（账号→人员唯一入口） | `resolve_self_context()` | 端点自行读 `users` / `employees` |
| F11 | 组织归属 | 任职 `assignment.org_unit_id`（提交时快照入 `requester_org_id`） | 请求头快照只读 | 用快照反推组织现状；门户改组织 |
| F12 | 合规状态 | `compliance_overview`（派生） | 只调该聚合 | 门户自行拼合规表 |
| F13 | 消息 | `notification_inbox_service` | `notification_inbox` / `notification_deliveries` | 门户建站内信表；缓存已读状态 |
| F14 | 事件 | `enqueue_event`（outbox） | outbox → 订阅方 | 服务内直接调用订阅方；事件携带档案值 |

### 9.2 重复事实裁决（审视结论）

| 疑似重复 | 裁决 | 依据 |
|---|---|---|
| `service_requests.status` vs `tasks.status` | 各自独立：任务状态表达「审批进展」，单据状态表达「业务结论」；门户进度条只读任务摘要，不回写 | 既有审批引擎职责边界 |
| `service_requests.status` vs `person_change_request_lines.apply_status` | 明细只保留 `pending / applied / failed`；`rejected / cancelled` 由请求头派生 | K9；减少双状态机 |
| `new_value` vs 人员表实际值 | 前者是「意图」，后者是「事实」；履约后两者可不同（HR 改值），以人员表为准，差异记审计 | K12 反向：只读事实 |
| `old_value_masked` vs 人员表现值 | 删除旧值列，读 `target_id` 行 | 生效型表保留历史行，旧值可追溯 |
| `value_type` vs schema 元数据 | 删除，按 `target_object + field_name` 解析 | 元数据是字段类型唯一真源 |
| `person_id`（明细） vs 请求头 `requester_party_id` | 删除，服务层强制两者相等并派生 | 白名单只允许本人 |
| `person_documents` 与请求详情里的「产出文档」 | 请求详情只 join 展示，不存 `document_id` 副本 | 避免文件表与请求双向引用 |
| 目录项 `approval_policy` vs YAML `approval:` 块 | 策略步骤只来自目录项快照；YAML 只声明「表名 + approve/reject 动作」，两者不重叠 | 职责：谁审批 vs 允许哪些决策动作 |

### 9.3 派生视图（禁止落表）

| 派生项 | 计算方式 |
|---|---|
| 申请进度 | `tasks` 按 `context_object` 关联，只读摘要 |
| 明细被拒 / 取消 | 请求头状态 + `apply_status` 推导 |
| 证明列表 | `person_documents` 按 `person_id + document_type_code` 过滤 |
| 合规概览 | `compliance_overview(person_id)` |
| 可申请项 | `service_catalog_items` where `status=active` 且 code 有 handler |

---

## 10. 实现方案（模块 · 事务 · 读写路径 · 灰度）

### 10.1 模块落点

| 层 | 文件 | 职责 |
|---|---|---|
| 数据 | `meta/schemas/person_change_request_line.yaml` | 新 BO：`parent_object: service_request_line`、`hierarchy.parent_field: request_line_id`、`skip_generic_api: true`、`skip_auto_menu: true`、`deletion_policy: cascade`（写入只能经服务层） |
| 迁移 | `meta/migrations/v483__hcm_self_service_portal.py` | 建表 + 索引 + 目录 seed + `person_document_type` 增 `employment_certificate` 码值 |
| 服务 | `meta/services/employee_self_service_service.py` | `resolve_self_context / submit_request / cancel_request / fulfill_request / profile_snapshot` |
| 服务 | `meta/services/self_service_handlers.py` | `{catalog_code: handler}`；handler 声明支持的 `target_object`、字段白名单、履行动作 |
| 拦截 | `meta/services/self_service_fulfill_interceptor.py` | `after_action`：`service_requests.status → approved` 时调 `fulfill_request` |
| API | `meta/api/self_service_api.py` | `Blueprint('self_service')`，路由写全路径 |
| 接线 | `meta/server.py`（import ~L221 / 注册块 ~L1135）、`meta/core/app_builder.py::with_blueprints`（~L407）、`meta/api/wiring.py`（拦截器注册 ~L220） | 三处缺一即 404 |
| 事件 | `meta/core/event_names.py` | 5 个常量 + 汇总集合 |
| 测试 | `meta/tests/service/test_employee_self_service_service.py`、`meta/tests/api/test_self_service_api.py`、`meta/tests/architecture/test_self_service_contract.py` | 见 §12 |
| 前端 | `src/views/self-service/*.vue`、`src/router/modules/selfService.js`、`src/utils/api.js` | 复用 Vue 3 + 现有 HTTP 封装；菜单由 `GET /catalog` 决定 |

新增服务模块必须命中 `meta/tests/layering_baseline.json` 的 layers/domains，未命中即失败（沿用现有架构护栏）。

### 10.2 事务边界

| 流程 | 事务范围 | 失败策略 |
|---|---|---|
| 提交 `POST /requests` | 身份解析（只读）→ 目录 / 白名单校验 → 建头 + 行 + 明细 → 依 `requires_approval` 建审批任务 → outbox | 全有或全无，不产生 draft 孤儿；422 定位到具体字段 |
| 审批通过 | `tasks` 决策 + `status→approved` + `after_action` 履约（人员表 / 文档 / 明细）+ `status→completed` + outbox | 同一事务；履约异常整体回滚，任务保持待办并返回 409/500；**不吞错**（K13） |
| 撤销 | `status→cancelled` + outbox（明细不写） | 仅 `draft / submitted` 且任务未决；状态机拒绝即 409 |

实现注意：
1. 审批落库走 `decision_effect.py` → `generic_action.make_handler`，不在 `ApprovalFlow.decide` 内加业务分支；
2. 履约挂在 `demand_entry_guard_interceptor` 同款 `after_action` 扩展点（`meta/services/demand_entry_guard_interceptor.py:86`），由 `meta/api/wiring.py` 注册；
3. `service_request.yaml` 的 `transitions`（L467–492）已含 `submit / approve / reject / complete / cancel`，其中 `approved → completed` 为 `action: complete`，履约改状态走该动作即可；无需改状态机，也不新增第二套状态。

### 10.3 读写路径

| 端点 | 查询 | 约束 |
|---|---|---|
| `GET /profile` | 1 次 `person_profile` + contacts / dependents / identifications 各 1 次 + `compliance_overview` + `qualification_holdings` | ≤ 7 条 SQL，禁 N+1；掩码集中一层 |
| `GET /requests` | `service_requests` where `requester_party_id = ctx.party_id`，命中既有 `idx_service_request_status_requester (status, requester_party_id)` | 键集分页（`id` 倒序），不 `COUNT` 全表 |
| `GET /requests/{id}` | 头 → 校验归属（不符返 404 而非 403，避免枚举）→ 行 + 明细 + 任务摘要 + 文档 | 明细前值按 `target_id` 批量取，不逐行查 |
| `POST /requests/{id}/cancel` | 只读校验状态与任务 | 见 10.2 |
| `GET /requests/{id}/documents/{document_id}/download` | `person_documents` 校验归属 → 签临时 URL | 不代理文件流 |

写入路径只有 3 个：`submit_request` / `cancel_request` / `fulfill_request`（内部）；其余端点只读。

### 10.4 身份解析（唯一入口）

`resolve_self_context(user_id) -> SelfContext{party_id, employee_id, primary_assignment_id, org_unit_id, legal_entity_id}`：

1. `users.party_id` 为空 → 403 `SELF_NO_PARTY`（外部人员 / 系统账号同路径，K10）；
2. `party → employment(status=active)` 无记录 → 403 `SELF_NOT_EMPLOYED`；
3. `employment → assignment(is_primary=true, status=active)` 非唯一 → 409 `SELF_ASSIGNMENT_AMBIGUOUS`（不静默择一）；
4. 组织取该任职 `org_unit_id`，法人取 `employment.legal_entity_id`。

API 入口解析一次并向服务传 ctx；服务内部禁止二次解析（测试用计数断言只解析一次）。

### 10.5 目录 seed 与 handler 闭合

- 迁移按 `code` `INSERT OR IGNORE`，不覆盖人工调整过的名称 / 排序 / 审批策略；
- `provider_org_id` 解析顺序：目录项 `default_provider_org_id` → 参数 `hcm.hr_service_org.<legal_entity_code>` → `org_unit_type=hr_service` 且 `legal_entity_id` 匹配的唯一 active 组织；全空 → 提交 422 `PROVIDER_ORG_UNRESOLVED`（不跨法人兜底）；
- 自检测试（architecture）：① 每个 active `HR_*` 目录项都有 handler；② 每个 handler 都有对应 active 目录项；③ handler 白名单字段在对应 schema 中真实存在且可写。

### 10.6 履约细节（P0 两个 handler）

| handler | 写什么 | 生效日规则 |
|---|---|---|
| `HR_PROFILE_CHANGE` | `person_contact` / `dependent`：update = 结束旧行（`effective_end_date = 生效日-1`）+ 插入新行；create = 直接插新行 | `max(审批通过日, 请求期望日)`；同表多变更只结尾一次 |
| `HR_EMPLOYMENT_CERT` | `person_documents`：`document_type_code='employment_certificate'`，文件落对象存储，回填 `document_id` | 开具日 = 审批通过日；有效期默认 12 个月（模板可配） |

冲突处理：明细 `base_version` 与 `target_id` 行当前 `version` 不一致 → 整单回滚，转「HR 人工」待办，不静默覆盖。P0 不做部分成功：要么整单 `completed`，要么保持 `approved` + 人工待办。

### 10.7 灰度与回滚

- 灰度单位 = 目录项：`service_catalog_items.status` 即开关，天然按租户隔离，不新增全局 flag；
- 前端菜单由 `GET /catalog` 是否为空决定；
- 回滚：目录项置 `inactive` 即刻停止新申请，历史请求 / 文档保留；代码回滚无需数据迁移（无独立头表）；
- 修复入口：履约失败单可幂等重放 `fulfill_request(request_id)`。

### 10.8 并发与重复提交

- 同一 `target_id + field_name` 两条在途申请：后通过者 `base_version` 不匹配 → 整单回滚 + 人工；
- 重复点击：前端提交后禁用；服务端对 `(requester_party_id, catalog_code, payload_hash)` 60s 内返回既有 `draft` 请求（不新建幂等键表）。

### 10.9 元数据模型驱动落地

> 真源：`meta/core/declaration_schema.py:40-106`（顶层键白名单）、`meta/core/yaml_loader.py:3831-3990`（解析）、`meta/core/schema_generator.py:506-527`（`tenant_id` / `uid` / 唯一键生成）。

**能力边界**

| 能力 | 纯元数据可获得 | 必须写代码 |
|---|---|---|
| DDL / 索引 / 租户列 / 唯一键 | ✅ `fields` + `indexes` + `semantics`，由 `sync_schema` 生成 | — |
| 通用 CRUD / 审计 | ✅ 默认自动；本对象用 `skip_generic_api: true` 关闭路由，审计仍生效 | — |
| 子表归属 | ✅ `parent_object` + `hierarchy.parent_field`；deep insert `children` 键 = `person_change_request_line` | — |
| 枚举 | ✅ 内联 `enum_values`（3 个枚举均内联，不建 `enum_types`） | — |
| 关联展示 | ✅ `relations` + `value_help` | — |
| 菜单 | ✅ `skip_auto_menu: true`，门户入口由 `/self/catalog` 驱动 | — |
| 字段类型 / 可写性 | ✅ `get_meta_object(object_type)` / `MetadataResolver` | 禁止代码硬编码字段名与类型 |
| 业务校验、掩码、聚合、履约 | ❌ | 服务层 |

**YAML 声明要点（草案，T1 落地）**

```yaml
id: person_change_request_line
table_name: person_change_request_lines
parent_object: service_request_line
skip_generic_api: true
skip_auto_menu: true
aspects: [audit_aspect]
deletion_policy: {mode: cascade}
hierarchy: {enabled: true, parent_field: request_line_id}
semantics: {category: business_document_line, meaning: 档案变更明细}
fields:
  - {id: request_line_id, type: integer, required: true, semantics: {parent_key: request_line_id}}
  - {id: seq, type: integer, required: true}
  - {id: target_object, type: string, required: true, enum_values: [person_profile, person_contact, dependent]}
  - {id: change_action, type: string, required: true, enum_values: [create, update]}
  - {id: apply_status, type: string, required: true, default: pending, enum_values: [pending, applied, failed]}
  # 其余字段见 §4.2
indexes:
  - {fields: [request_line_id, seq], unique: true}
  - {fields: [request_line_id, apply_status]}
```

**枚举策略**：3 个枚举只在本对象使用，内联即满足渲染与过滤；不注册 `enum_types`（无 HR 枚举管理页），因此不改 `meta/scripts/migrate_enums.py`。

**生成与校验（顺序固定）**

1. `python -m meta.tools.sync_schema --generate` → 更新 `meta/schemas/generated_schema.sql`（含 `tenant_id` / 唯一键）
2. `python tools/gen_tenant_tables.py` → 更新 `meta/core/tenant_tables_generated.py`（新表 +1）
3. `python -m meta.tools.sync_schema --check --against snapshot` → 必须无 Drift
4. `git diff --stat` 只应出现：新 schema、2 个生成物、迁移、契约测试

**暴露面控制**：`skip_generic_api: true` 使 `/api/v1/bo/person_change_request_line` 返回 404 `GENERIC_API_DISABLED`，且不生成 agent 工具（`meta/api/bo_api.py`）；写入唯一入口是 `employee_self_service_service`。不配置 `seeds.permissions`，避免把内部子表下发给角色。

**禁止**：手写 `CREATE TABLE`、手改 `generated_schema.sql` 或 `tenant_tables_generated.py`、在服务里拼字段名清单替代 `get_meta_object`。

## 11. 分期

| 阶段 | 内容 | 完成标准 |
|---|---|---|
| P0 | 我的信息（只读 + 掩码）、我的申请、撤销、联系方式 / 家庭信息变更、在职证明、消息入口 | 越权 403；变更审批通过后生效日新序列；证明可下载且归属校验 |
| P1 | 证件 / 银行卡变更（PII 加密）、收入 / 离职证明、资质续期、转岗 / 离职入口（复用 M2 命令 + `process_instances`）、L2 查看申请 | 敏感字段全链路加密；转岗 / 离职走既有流程 |
| P2 | 经理团队视图、我的旅程任务、移动端适配、批量证明 | 汇报链口径明确后启动 |

---

## 12. 测试矩阵

| # | 场景 | 断言 |
|---|---|---|
| 1 | 无 `party_id` / 非在职账号访问 | 403，且无任何人员数据返回 |
| 2 | 请求他人 `person_id` / 他人申请 ID | 403 / 404，不泄露存在性 |
| 3 | `GET /profile` 字段分级 | L2 掩码、L3 不出现 |
| 4 | 外部人员访问自助 | 403（SS23） |
| 5 | 发起联系方式变更 | 生成 `service_request` + 变更行 + 审批任务 |
| 6 | 审批通过履约 | 人员表新增生效序列，旧行保留；变更行 `applied` |
| 7 | 审批驳回 | 状态 `rejected`；人员表无写入；变更行不写（`rejected` 由请求头派生） |
| 8 | 重复审批回调 | 幂等，不重复写入 |
| 9 | 撤销 | 仅 `draft / submitted` 可撤销 |
| 10 | 在职证明 | `person_documents` 生成；他人下载 404 |
| 11 | 目录项停用 | `/catalog` 不返回，直接提交被拒 |
| 12 | `payload` 越界字段 | 白名单外字段被拒（如直接改 `employee` 状态） |
| 13 | 状态写入路径 | 门户所有端点均不产生 `UPDATE service_requests SET status`；status 只由状态机 / decision action 变更 |
| 14 | 履约原子性 | 履约中途抛错 → 审批决策回滚，任务仍待办，人员表无残留（K13） |
| 15 | 旧值不落快照 | 明细表无旧值列；详情页前值来自 `target_id` 行；行被改动后前值随事实变化 |
| 16 | handler 闭合 | active `HR_*` 目录项无 handler → 契约测试失败；handler 字段白名单与 schema 不符 → 失败 |
| 17 | 身份边界 | `party_id` 空 / 无 active employment / 多主职 分别 403 / 403 / 409；不静默择一 |
| 18 | 事件脱敏 | 5 个事件 payload 键与白名单完全一致，不含 `new_value` 与任何人员字段 |
| 19 | 并发冲突 | 同字段两条在途申请，后者 `base_version` 失配 → 整单回滚 + 人工待办 |

---

## 13. 头部产品对标与待定项建议

### 13.1 对标矩阵

> 结论来源：Workday / SAP SuccessFactors / Oracle Fusion HCM / ServiceNow HRSD 的公开产品能力与本项目既有研究（[Oracle Fusion 与 Workday 对标](research-oracle-fusion-vs-workday-hcm-2026-12-05.md)）。产品差异只取与门户边界相关的部分。

| 能力 | Workday | SuccessFactors | Oracle Fusion HCM | ServiceNow HRSD | 本方案 |
|---|---|---|---|---|---|
| 申请载体 | Business Process（自助变更即流程） | EC Self-Service + Workflow | Personal Information 自助页 + 审批流 | HR Service Catalog + HR Case | `service_requests` + 目录项 |
| 审批路由 | 按 BP 策略（主管 / HR / 自定义） | 按 workflow + RBP | 按 BPM Worklist 层级 | 按审批流 + assignment group | `tasks(type=approval)` + `approval_policy` |
| 待办入口 | My Tasks（统一任务） | To-Do / 通知 | BPM Worklist | Employee Center 统一入口 | 统一收件箱 `/task-inbox` |
| 证明开具 | 美国常走 The Work Number 第三方核验；信件走文档生成 | Document Management / Document Generation 模板 | Document Records + BI Publisher 模板 | Document Templates + 电子签 | `person_documents` + PDF |
| 敏感变更 | 银行账户变更需审批，薪酬侧校验 | 审批 + 字段权限 + 加密 | 审批 + 薪酬校验 | HR Case 人工处理 | P1，PII 加密 |
| 经理视图 | My Team 核心能力 | Team Overview | My Team | Manager Hub | P2 |
| 代理 / 委派 | 支持 | 支持 | 支持 | 支持 | 未定义（Q7） |
| 多国适配 | 按国家/法人配置 | 国家化字段与流程 | 按法人/国家 | 按 location/country 队列 | 按法人路由（Q1） |

### 13.2 Q1–Q7 建议结论

| # | 决策 | 对标结论 | 建议（可定稿） |
|---|---|---|---|
| Q1 | 请求方 / 承接方组织 | 四家均按「法人 / 国家 / 服务组」路由，不按员工个人所在团队路由 | `requester_org_id` = 主任职 `assignment` 的组织；`provider_org_id` = 按 `employment` 法人 / 国家解析的 HR 服务组织（目录项 `default_provider_org_id` 优先，缺省回落配置）。新增配置项「按法人维护 HR 服务组织」，跨法人不串用 |
| Q2 | 目录项 seed | 目录内容属配置，产品升级不覆盖客户改动（Workday BP 模板、ServiceNow 目录内容包同理） | 迁移只做幂等 seed（`INSERT OR IGNORE`），不提供升级重刷；`HR_*` 编码视为 handler 契约，改名需迁移兼容。业务侧后续经元数据 CRUD 维护，不加 `system_seed` 列 |
| Q3 | 证明文件生成 | Oracle / SF 均为「模板 + 文档记录」；Workday 美国走第三方核验；国内产品普遍内置盖章与二维码 | P0：HTML→PDF + 模板编码 + 文件编号；**P1 必补**：下载水印（姓名 + 时间 + 用途）、二维码核验页（只返回「真/假 + 类型」，不返回个人信息）、电子章 / 电子签对接。证明模板纳入 `document_type` 配置 |
| Q4 | 敏感变更是否 P0 开放 | 四家均需审批 + 薪酬或 HR 复核，没有「员工直改即生效」 | 保持 P1，并增加防诈控制：①变更结果通知旧手机号 / 邮箱；②次个发薪周期生效；③薪酬复核人必审；④前后值掩码回显；⑤全量访问审计。缺一项不上线 |
| Q5 | 事件命名与归属 | 产品侧为流程状态事件；平台侧宜由共享服务中心统一发布 | 5 个 `service.request_*` 事件注册到共享服务中心契约（publisher = `service_center`），HCM 只订阅；payload 只带业务键，不带档案值。不建议合并为粗粒度 `state_changed`，避免下游丢语义 |
| Q6 | 经理视图汇报链 | 四家均为核心能力，但都以「任职汇报关系」为准 | P2 启动；数据源 = active `assignment.reports_to_position_id`；非空率不足时页面提示「数据不完整」而非阻断。推广前先用 G5 口径做只读灰度 |
| Q7 | 代理审批（新增） | 四家均支持委派 / 代理，是请假、证明类的高频需求 | P2；复用 `tasks` 的 assignee 转派能力，增加代理关系表前先确认 `tasks` 是否已有 delegate 字段；若无需新增字段，仅在 P2 做代理选择与到期失效 |

### 13.3 由对标新增的约束

1. **路由按法人**：`provider_org_id` 解析必须能解释「同一员工在不同法人下的 HR 服务组织不同」；P0 用配置，P1 支持多法人。
2. **证明可核验**：对外证明必须有可验证标识，否则无法替代线下盖章件；二维码核验页放 P1，但不改变 P0 模板结构（预留 `verify_code`）。
3. **敏感变更防诈**：银行 / 证件变更的核心风险是账号盗用后改收款账户，审批本身不足，必须有旧联系方式通知与生效延迟。
4. **代理是审批侧能力**：代理审批不应进门户服务目录，避免与 `tasks` 转派形成双真源。

---

## 14. 变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-09 | v1.3 | 按元数据模型驱动审视：新增 §10.9（BO 能力边界、YAML 要点、枚举内联、生成物校验顺序、`skip_generic_api` 暴露面控制）；确认 `service_request.transitions` 已含 `approve / complete / cancel`（L467–492），履约无需改状态机；任务分解落到 [tasks-hcm-self-service-portal](tasks-hcm-self-service-portal-2026-12-09.md) |
| 2026-12-09 | v1.2 | Q1–Q7 认可；按单一事实规范审视：明细表删除 6 个派生列（`request_id` / `line_no` / `person_id` / `old_value_masked` / `new_value_masked` / `value_type`）、`apply_status` 收敛为三态、改用 `request_line_id + seq`；补 K11–K14（状态单写口 / 旧值不落快照 / 履约与审批同事务 / handler 闭合）；新增 §10 实现方案（模块落点、事务边界、读写路径、身份解析、seed、履约、灰度、并发），§9 重写为事实清单 + 重复事实裁决；测试矩阵扩至 19 项 |
| 2026-12-09 | v1.1 | 补头部产品对标（Workday / SuccessFactors / Oracle Fusion HCM / ServiceNow HRSD）；Q1–Q6 给出建议结论，新增 Q7 代理审批；补充「按法人路由 / 证明可核验 / 敏感变更防诈」三条约束 |
| 2026-12-09 | v1.0 | 首版：确定「复用申请 / 审批 / 消息，仅新增档案变更明细表」的门户边界；P0/P1/P2 分期与 12 项测试矩阵 |