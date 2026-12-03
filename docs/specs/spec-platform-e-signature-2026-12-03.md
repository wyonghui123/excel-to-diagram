# 平台级电子签署 Spec（E-Signature）

> 版本：v1.1（草案）｜ 状态：草案（待评审后进入 M0）
> v1.1 修订：能力真源分工（D-ES-13）、外部托管签署（D-ES-14）、元数据路由（D-ES-15）、合规/部署字段、限频契约、附录 A/B 审视
> 前置已实现：[平台级附件对象 Spec](./spec-platform-attachment-2026-11-13.md)（`attachments` / `attachment_links`，迁移 v269）
> 同构参照：[平台级文档抽取 Spec](./spec-platform-document-extraction-2026-12-02.md)（profile 驱动 + targets 适配器，已交付 `e188ac01`）
> 定位：把"电子签署"沉淀为**与厂商无关的平台能力**——平台自建编排与证据，CA / 实名 / 时间戳 / 存证**外购**。
> 证据等级：`C` = 仓内代码已核实；`S` = SAP；`F` = Oracle Fusion；`DV` = D365；`R` = Rossum / Coupa；`D` = 本 Spec 决策

---

## 0. 结论先行

### 0.1 一句话结论

电子签署是**附件与业务单据之间的旁挂编排能力**，不是新单据域：平台维护中立的「签署请求 / 参与方 / 任务 / 文件 / 事件」模型，**由 provider 适配器对接任意厂商**；`attachments` 保持不可变原件，签署后生成**新附件**回挂 BO，**绝不覆盖原文件、绝不自动盖章**。

平台自建的是**编排与证据链**；**资质不可自建**（CA 证书、实名核身、可信时间戳、司法存证必须外购持牌服务）。

```
业务单据(BO)              签署编排（本 Spec）                        厂商(provider)
purchase_contract ──► [profile 场景] ──► signature_requests
      ▲                       │                ├─ participants（谁签）
      │                       │                ├─ tasks（按序签）
      │                       │                ├─ documents（哈希冻结）
      │                       │                └─ events（append-only 真源）
      └── 回写状态/新附件 ◄── signature_targets ◄── 回调(幂等) ◄── e签宝 / 法大大 / DocuSign / DocuSeal
```

### 0.2 能力边界（核心决策）

| 类别 | 内容 | 归属 |
|---|---|---|
| **不可自建** | CA 数字证书、实名核身（人脸/视频）、可信时间戳、司法存证与出证 | 外购持牌服务，平台只做调用与留痕 |
| **必须自建** | 领域模型、顺序/并行编排、事件溯源、证据包组织、provider 适配、BO 挂载 | 本 Spec，构成可复用资产 |

判定标准：**接入第二家厂商时，若 L0/L1/L4 无需改任何代码、只新增一个 adapter 文件，本能力即算建成。**

### 0.3 Decision Log

| ID | 决策 | 备选 | 理由 |
|---|---|---|---|
| **D-ES-01** | 中立领域模型 + provider 适配器注册表 | 直连单一厂商 | 与 `targets/` 同构（`C`）；直连会把厂商状态机写进业务代码，换厂商等于重写 |
| **D-ES-02** | `signature_events` 为**唯一事实源**（append-only），`status` 为物化快照 | 只存 status 字段 | 厂商回调会重投/乱序；无事件表无法重建状态与举证 |
| **D-ES-03** | 签署文件**内容寻址**：提交时冻结 `sha256_before`，签署后生成新附件并记录 `sha256_after` | 覆盖原附件 | 违反附件不可变（D-AT-01）；覆盖后证据链断裂 |
| **D-ES-04** | 回调幂等键 = `UNIQUE(provider_id, provider_event_id)` | 按 request_id 去重 | 厂商对同一事件多次推送；按请求去重会吞掉后续合法事件 |
| **D-ES-05** | 签署场景 profile 化（YAML 唯一真源），与 `document_profiles` 同构 | 场景硬编码 | 枚举/必填/顺序变更不应改代码；沿用已交付的加载与 fail-fast 校验 |
| **D-ES-06** | 认证等级平台固化枚举 `none/sms/password/face/video/ca_cert`，场景可要求下限 | 各厂商自定义字符串 | 跨厂商可比；适配器负责映射到厂商具体方式 |
| **D-ES-07** | **禁止自动签署 / 自动盖章**，必须人工触达签署方 | 自动签 | 自动盖章无法证明"签署时独占控制"（《电子签名法》第 13 条） |
| **D-ES-08** | 签署件回写 = 新建 `attachments` + `attachment_links`，不修改 BO 主表字段 | 直接把签署状态写到 BO 列 | 签署是旁挂事实；BO 只接收状态与附件引用，避免污染单据模型 |
| **D-ES-09** | 服务商凭证只存 `credential_ref`（密钥引用），不落明文 | 加密存 DB 明文列 | 密钥轮换与最小权限；DB 泄露不等于凭证泄露 |
| **D-ES-10** | 同一文档不允许并行存在两个未终结签署请求 | 允许多请求并行 | 并行签署会产生互斥的"最终版本"，举证时无法确定效力 |
| **D-ES-11** | 证据包异步生成、独立存储、可离线校验 | 实时拼装返回 | 证据包含多文件 + 证书链，实时拼装会打满 API 线程 |
| **D-ES-12** | P1 只做"发起—签署—回写"闭环，不做合同模板库与条款管理 | 一次做 CLM | CLM 是独立域（版本、条款、义务），与签署编排耦合会拖慢交付 |
| **D-ES-13** | 能力事实源唯一在 `adapter.capabilities()`；DB 的 `capabilities_json` 只是**租户启用的子集** | 两处各存一份完整能力清单 | 两处都叫"真源"必然漂移；代码事实与配置事实职责不同，启动时校验子集关系 |
| **D-ES-14** | BO 在 Oracle/SAP 内时用 `origin='external'`，平台**只同步不发起** | 平台再发起一次 | Oracle 仅支持 DocuSign/OneSpan（`F`），双发起会产生两份互斥的最终版本 |
| **D-ES-15** | 场景 → provider 路由由 profile + provider 元数据匹配（§5.4） | 代码内厂商白名单 | 白名单是第二份真源；换厂商需改代码，违背适配器抽象 |

### 0.4 不采纳

| # | 不采纳项 | 理由 |
|---|---|---|
| N-ES-01 | 平台自建 CA / 自签证书对外出具 | 不满足"可靠电子签名"要件，无法律效力，且需牌照 |
| N-ES-02 | 把签署状态塞进 `attachments.description` 或 BO 的 JSON 列 | 无法按参与方/任务追溯，无法生成证据包 |
| N-ES-03 | 外部签署人建平台账号 | 外部方无租户身份；用一次性签名链接 token 即可，避免账号治理成本 |
| N-ES-04 | 用轮询替代回调 | 轮询延迟高、厂商限频；回调 + 兜底轮询（仅补偿）才是正解 |
| N-ES-05 | 事件表可 UPDATE / DELETE | 破坏事件溯源；只允许 INSERT，纠错用补偿事件 |
| N-ES-06 | 签署完成后允许业务侧覆盖文件 | 证据链断裂；只能追加新版本 |

---

## 1. 定位与边界

### 1.1 定位

`signature_request` 是**业务单据的签署编排对象**：输入是 BO + 附件 + 场景 profile，输出是签署后的新附件、状态与证据包。与既有对象的关系：

| 层 | 对象 | 生命周期 |
|---|---|---|
| 业务单据 | 任意 BO（`purchase_contract`、`purchase_order` 等） | 由业务域管理；签署只回写状态与新附件 |
| 签署编排 | `signature_requests` 及其子表 | 可撤回、可重发；终结后不可变 |
| 原始件 | `attachments` | 不可变；签署不修改它 |
| 签署件 | 新建 `attachments` 行 | 与原始件并列，通过 `attachment_links` 回挂 BO |
| 证据 | `signature_evidence_bundles` | 只读，可重复下载，不重新生成 |

### 1.2 明确不做（P1）

| 不做 | 归属 |
|---|---|
| 合同模板库、条款版本、义务跟踪 | CLM 域（P2 评估） |
| 印章制作、印章权限审批 | 厂商侧或既有主数据 |
| 签名笔迹/印章真伪鉴定 | 合规鉴定服务 |
| 批量签署、批量催办 | P2 |
| 多轮变更签署（改条款再签） | P2（P1 用"撤回 + 新建请求"） |
| 签署方身份入库（外部联系人主数据） | P2 |
| 自动盖章 / 定时自动签署 | 永久不做（D-ES-07） |

### 1.3 头部对标（仅取与本 Spec 相关机制）

| 产品 | 关键机制 | 本平台取舍 |
|---|---|---|
| **DocuSign** | 信封（Envelope）+ 收件人角色 + 顺序路由 + 证书完成记录（CoC）+ Connect webhook | 采纳"请求/参与方/任务/事件"四层与完成证书；不做 CLM |
| **Adobe Acrobat Sign** | 工作流 + 认证等级（邮箱/密码/电话/KBA/政府 ID）+ 审计报告 | 采纳认证等级枚举（D-ES-06）；KBA 归入 `password` 映射 |
| **e签宝 / 法大大** | 签署场景模板 + 意愿认证（短信/人脸/视频双录）+ 存证报告 | 采纳"场景配置认证下限"；存证/出证作为外购能力 |
| **Oracle Fusion** | 采购单据内建 DocuSign；Enterprise Contracts 支持 DocuSign/OneSpan | 证明"签署是旁挂"；本平台不自建 ERP 内嵌通道 |
| **SAP Ariba Contracts** | DocuSign / Adobe Sign（REST + OAuth），合同为锚点 | 采纳 OAuth 凭证引用（D-ES-09）；不做 Ariba 专有对象 |

### 1.4 与既有能力的边界

| 能力 | 已有实现 | 本 Spec 关系 |
|---|---|---|
| 附件上传/下载/多态链接 | `attachment_api.py`、`v269`、`attachment_links(target_type,target_id)` | 复用；签署件写新附件行 |
| 权限断言 | `attachment_service.assert_attachment_access` | 复用；签署权限随 BO |
| 元数据驱动 | `meta/schemas/*.yaml` → `generated_schema.sql` | 新增 7 个 schema YAML，DDL 由生成器产出 |
| profile 加载与校验 | `document_extraction/profile.py` | 同构复刻为 `signature/profile.py`，不抽公共基类（两域字段差异大，过早抽象） |
| 适配器注册表 | `document_extraction/targets/__init__.py` | 同构复刻为 `signature/providers/__init__.py` |
| 审批流 | 既有 approval workflow | 签署前置条件：`scene.require_approved=true` 时校验审批通过 |
| 异步任务 | 既有后台任务基础设施 | 证据包生成与兜底轮询复用 |
| 多租户 | `tenant_sql_guard` / `current_tenant_id` | 全部表带 `tenant_id`，provider 配置租户隔离 |

---

## 2. 对象模型

### 2.1 对象清单

| # | 对象 | 表 | 角色 | 可变性 |
|---|---|---|---|---|
| 1 | `signature_provider` | `signature_providers` | 厂商配置（租户级） | 可编辑 |
| 2 | `signature_request` | `signature_requests` | 签署请求（头） | draft 可编辑，提交后仅状态流转 |
| 3 | `signature_participant` | `signature_participants` | 参与方（谁签、什么角色） | draft 可编辑 |
| 4 | `signature_task` | `signature_tasks` | 签署任务（一参与方 × 一文件的动作） | 仅状态流转 |
| 5 | `signature_document` | `signature_documents` | 签署文件版本与哈希 | 提交后不可变 |
| 6 | `signature_event` | `signature_events` | 事件流（真源） | **仅 INSERT** |
| 7 | `signature_evidence_bundle` | `signature_evidence_bundles` | 证据包 | 生成后只读 |

### 2.2 `signature_providers`（厂商配置）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键 |
| `code` | string(40) | 租户内唯一，如 `esign_cn` / `fadada` / `docusign` / `docuseal` |
| `name` | string(100) | 展示名 |
| `adapter` | string(60) | 适配器注册表键，必须已注册（fail-fast） |
| `endpoint` | string(300) | API 基址 |
| `credential_ref` | string(200) | 密钥引用（如密钥管理服务路径），**禁止明文** |
| `capabilities_json` | text | **租户启用的能力子集**（`evidence` / `batch` / `remind` / `embedded`），必须 ⊆ `adapter.capabilities()` |
| `compliance_json` | text | 合规声明：`cn_ca` / `gm_algorithm` / `onsite_evidence` / `private_deploy` |
| `region` | string(20) | 数据驻留区域（如 `CN` / `US` / `EU`），用于出境合规判断 |
| `deployment` | string(20) | `cloud` / `private` / `hybrid`，与场景约束匹配 |
| `is_active` | integer | 启停 |
| `tenant_id` | integer | 租户 |

约束：`UNIQUE(tenant_id, code)`；`adapter` 必须在 `providers.available()` 中；`capabilities_json` 必须是 `adapter.capabilities()` 的子集，**超集即启动失败**（D-ES-13）。

> 真源分工：**厂商实际能做什么 = `adapter.capabilities()`（代码事实）**；**租户允许用哪些 = `capabilities_json`（配置事实）**。平台不维护第三份能力清单。

### 2.3 `signature_requests`（签署请求）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键 |
| `request_no` | string(32) | 平台签署编号，`UNIQUE(tenant_id, request_no)` |
| `scene` | string(60) | profile 场景键（如 `purchase_contract`） |
| `origin` | string(20) | `platform`（平台发起）/ `external`（Oracle/SAP 托管，仅同步结果，见 §4.6.1） |
| `business_object_type` | string(60) | 挂载 BO 类型（必须已登记 BO 注册表，禁止自由字符串） |
| `business_object_id` | integer | 挂载 BO 主键 |
| `provider_id` | integer | 厂商 |
| `provider_request_id` | string(128) | 厂商侧 ID，`UNIQUE(provider_id, provider_request_id)` |
| `subject` | string(200) | 签署主题 |
| `status` | string(20) | 物化状态（见 §4.1） |
| `auth_level_required` | string(20) | 场景要求的最低认证等级 |
| `expires_at` | datetime | 到期时间 |
| `submitted_at` | datetime | 提交时间（文件哈希冻结点） |
| `completed_at` | datetime | 全部签署完成时间 |
| `idempotency_key` | string(64) | 业务方幂等键，`UNIQUE(tenant_id, idempotency_key)` |
| `requested_by` | string(80) | 发起人 |
| `remark` | string(500) | 备注 |
| `tenant_id` | integer | 租户 |

### 2.4 `signature_participants`（参与方）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键 |
| `request_id` | integer | 所属请求 |
| `role` | string(20) | `signer` / `approver` / `witness` / `cc` |
| `party_type` | string(20) | `internal_user` / `supplier_contact` / `customer_contact` / `external_email` |
| `party_ref_id` | integer | 内部用户或联系人 ID（`external_email` 可空） |
| `display_name` | string(100) | 展示名 |
| `email` | string(200) | 邮箱（发送签署链接） |
| `mobile` | string(40) | 手机（短信/人脸认证） |
| `auth_level` | string(20) | 本参与方要求等级，不得低于请求的 `auth_level_required` |
| `order_no` | integer | 签署顺序（并行填同一序号） |
| `tenant_id` | integer | 租户 |

约束：同一 `request_id` 下 `(role, email)` 唯一；`auth_level` 排序校验在服务层。

### 2.5 `signature_tasks`（签署任务）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键 |
| `request_id` | integer | 所属请求 |
| `participant_id` | integer | 参与方 |
| `document_id` | integer | 目标文件 |
| `action` | string(20) | `sign` / `approve` / `view` |
| `seq` | integer | 执行序号（并行同序号） |
| `status` | string(20) | 见 §4.2 |
| `provider_task_id` | string(128) | 厂商侧任务 ID |
| `access_token_hash` | string(64) | 外部签署链接 token 哈希（不落明文） |
| `token_expires_at` | datetime | 链接过期 |
| `sent_at` / `viewed_at` / `signed_at` / `declined_at` | datetime | 节点时间 |
| `decline_reason` | string(200) | 拒绝原因 |
| `sign_ip` | string(64) | 签署 IP（证据） |
| `sign_user_agent` | string(300) | 签署 UA（证据） |
| `tenant_id` | integer | 租户 |

约束：`UNIQUE(request_id, participant_id, document_id, action)`。

### 2.6 `signature_documents`（签署文件）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键 |
| `request_id` | integer | 所属请求 |
| `version_no` | integer | 版本（同一文档可追加签署版本） |
| `source_attachment_id` | integer | 待签原始附件 |
| `file_name` | string(300) | 文件名 |
| `mime_type` | string(100) | 类型 |
| `sha256_before` | string(64) | 提交时冻结哈希 |
| `sha256_after` | string(64) | 签署后哈希 |
| `signed_attachment_id` | integer | 签署后新附件 ID |
| `status` | string(20) | `pending` / `signed` / `failed` |
| `page_count` | integer | 页数 |
| `tenant_id` | integer | 租户 |

约束：`UNIQUE(request_id, source_attachment_id, version_no)`。

### 2.7 `signature_events`（事件流，唯一事实源）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 自增主键（同时作为事件序号） |
| `request_id` | integer | 所属请求 |
| `task_id` | integer | 相关任务（可空） |
| `provider_id` | integer | 厂商（平台自身事件可空） |
| `event_type` | string(40) | 见 §4.3 |
| `provider_event_id` | string(128) | 厂商事件 ID（幂等键） |
| `source` | string(20) | `platform` / `callback` / `poll` / `manual` |
| `occurred_at` | datetime | 事件发生时间（厂商时间优先） |
| `payload_json` | text | 原始载荷 |
| `payload_hash` | string(64) | 载荷哈希 |
| `prev_hash` | string(64) | 链上前一事件哈希 |
| `event_hash` | string(64) | `sha256(prev_hash + payload_hash + occurred_at)` |
| `tenant_id` | integer | 租户 |

约束：`UNIQUE(provider_id, provider_event_id)`（`provider_id` 为空时用 `source='platform'` + 业务键）；**禁止 UPDATE / DELETE**（DB 触发器或服务层双保险）。

### 2.8 `signature_evidence_bundles`（证据包）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键 |
| `request_id` | integer | 所属请求 |
| `status` | string(20) | `pending` / `generating` / `ready` / `failed` |
| `attachment_id` | integer | 证据包文件（zip） |
| `manifest_json` | text | 文件清单 + 每项 sha256 + 事件范围 |
| `sha256` | string(64) | 证据包整体哈希 |
| `generated_at` | datetime | 生成时间 |
| `tenant_id` | integer | 租户 |

证据包内容固定为：签署后文件、原始文件哈希、参与方与认证记录、事件流全量、证书链（厂商提供）、时间戳凭据（外购）。

---

## 3. 关系

```
signature_providers 1 ──< N signature_requests
signature_requests  1 ──< N signature_participants
signature_requests  1 ──< N signature_tasks >── 1 signature_participants
signature_requests  1 ──< N signature_documents
signature_tasks     N >── 1 signature_documents
signature_requests  1 ──< N signature_events
signature_requests  1 ──< N signature_evidence_bundles（通常 1 个 ready）

BO（任意）1 ──< N signature_requests      （business_object_type + business_object_id）
attachments 1 ──< N signature_documents   （source_attachment_id / signed_attachment_id）
attachments N ──< N attachment_links      （签署件回挂 BO，复用既有链接表）
```

| 关系 | 基数 | 规则 |
|---|---|---|
| 请求 → 参与方 | 1:N | 至少 1 个 `signer`，否则不可提交 |
| 请求 → 任务 | 1:N | 任务数 = 参与方 × 需其处理的文件 |
| 请求 → 事件 | 1:N | 只增不改；状态由事件重放得出 |
| 请求 → 证据包 | 1:N | 允许重生成（换版本），历史保留 |
| BO → 请求 | 1:N | 同一文档不允许并行两个未终结请求（D-ES-10） |

---

## 4. 状态机与逻辑

### 4.1 请求状态机

```
draft ──submit──► pending ──首个任务 sent──► in_progress ──全部完成──► completed
  │                  │                            │
  │                  ├──任一 declined────────────► declined
  │                  ├──到期─────────────────────► expired
  │                  ├──发起人撤回───────────────► cancelled
  │                  └──厂商异常且重试耗尽───────► failed
  └──删除（仅 draft）──► （物理删除，不落事件）
```

| 当前 | 事件 | 目标 | 守卫 |
|---|---|---|---|
| draft | submit | pending | 参与方 ≥1 signer；文件已冻结哈希；provider 可用；`scene.require_approved` 时审批已通过 |
| pending | task.sent | in_progress | 存在已发送任务 |
| in_progress | task.signed（全部） | completed | 所有 `sign`/`approve` 任务为终态且无 declined |
| pending/in_progress | task.declined | declined | 任一 signer 拒绝 |
| pending/in_progress | expire | expired | `now > expires_at` |
| pending/in_progress | cancel | cancelled | 发起人或管理员 |
| 任意终态 | * | 不变 | 终态不可逆，只能新建请求 |

### 4.2 任务状态机

```
pending ──send──► sent ──view──► viewed ──sign──► signed
   │               │                │
   │               ├──decline──────► declined
   │               └──expire───────► expired
   └──skip（同组他人拒绝/顺序前序未完成不适用）──► skipped
```

守卫：顺序模式下，`seq` 更大的任务必须等前序 `signed` 才能 `send`；并行组内互不影响。

### 4.3 事件类型

| event_type | source | 含义 | 幂等键 |
|---|---|---|---|
| `request.created` | platform | 请求创建 | request_id |
| `request.submitted` | platform | 提交（冻结哈希） | request_id + submitted_at |
| `task.sent` | callback/poll | 签署链接已发出 | provider_event_id |
| `task.viewed` | callback | 签署方已查看 | provider_event_id |
| `task.signed` | callback | 已签署 | provider_event_id |
| `task.declined` | callback | 拒绝签署 | provider_event_id |
| `task.expired` | poll/manual | 链接过期 | provider_event_id |
| `request.completed` | platform | 全部完成 | request_id + completed_at |
| `request.cancelled` | platform | 撤回 | request_id + cancelled_at |
| `evidence.ready` | platform | 证据包生成完成 | bundle_id |
| `evidence.failed` | platform | 证据包生成失败 | bundle_id + attempt |

### 4.4 回调处理逻辑（幂等）

```
1. 校验签名/时间戳（adapter.verify_callback）——失败 → 401，不落库
2. 解析为统一 CallbackEvent{provider_event_id, event_type, task_ref, occurred_at, raw}
3. INSERT signature_events：
   - 唯一约束冲突 → 视为重复投递，直接 200（不重放副作用）
4. 事件落库成功后，才更新任务/请求状态（物化）
5. 请求进入终态 → 触发 target 回写 + 证据包生成（异步）
6. 任一步失败 → 事件保留，进入补偿队列重放（事件是事实，状态可重建）
```

关键点：**先落事件，再改状态**。状态更新失败不影响事实留存，重放即可修复。

### 4.5 状态重建与对账

- 提供 `rebuild_status(request_id)`：按 `signature_events` 顺序重放，覆盖物化状态，用于修复漂移。
- 兜底轮询：仅对 `pending/in_progress` 且超过 N 分钟无事件的请求，调用 `adapter.query_status`，产生的差异以 `source=poll` 落事件。
- 对账任务：每日比对"事件推导状态"与"物化状态"，不一致则告警并自动重建。

### 4.6 业务挂载逻辑

| 阶段 | 动作 | 实现 |
|---|---|---|
| 发起前 | 校验 BO 存在、状态允许签署（由 `signature_targets` 提供 `can_start`）、用户有 BO 权限 | target adapter |
| 提交时 | 冻结文件哈希；一个 BO + 文档不允许并行未终结请求 | 服务层查询 |
| 完成后 | 回写 BO（状态字段 / 关联签署件附件） | target adapter `on_completed` |
| 撤回/过期 | 回写 BO 状态为可重发 | target adapter `on_cancelled` |

`signature_targets`（与 `targets/` 同构）契约：

```python
class SignatureTarget:
    NAME: str  # 对应 business_object_type
    def can_start(self, ds, bo_id, *, tenant_id) -> bool: ...
    def on_completed(self, ds, bo_id, request, *, tenant_id) -> None: ...
    def on_cancelled(self, ds, bo_id, request, *, tenant_id) -> None: ...
```

P1 只实现 `purchase_contract`（若该 BO 未落地则先实现 `purchase_order` 作为首个试点）。

#### 4.6.1 外部系统托管签署（`origin = external`）

当 BO 位于 Oracle Fusion Enterprise Contracts / SAP Ariba Contracts 时，签署由 ERP 内建通道发起，平台**只同步结果，不发起、不催办、不撤回**：

| 阶段 | 平台动作 | 禁止 |
|---|---|---|
| 导入 | 接收 ERP 推送的请求与签署件，落 `origin='external'` + `source='external'` 事件 | 调用 `create_request` / `remind` / `cancel` |
| 更新 | 按 ERP 事件追加事件流，重算状态 | 反向写回 ERP 的签署状态 |
| 完成后 | 签署件写入 `attachments` 并回挂 BO | 二次生成签署件 |

适配器对 `origin='external'` 的请求必须抛 `NotSupported`，从模型层杜绝误发起。理由：Oracle 的 `Solution Provider` 仅 DocuSign / OneSpan（`F`），平台再发起一次会产生两份互斥的最终版本（D-ES-14）。

### 4.7 权限

| 操作 | 主体 | 断言 |
|---|---|---|
| 创建 / 编辑 draft / 撤回 | BO 有 update 权限的用户 | 复用 BO 权限 |
| 查看请求 / 证据包 | BO 有 read 权限的用户 | 复用 BO 权限 |
| 外部签署 | 持有效签名链接 token 的参与方 | token 哈希比对 + 未过期 + 任务未终结 |
| 重新生成证据包 | 管理员 | 角色断言 |
| 配置 provider | 平台管理员 | 独立权限点 |

外部签署人**不建账号**（N-ES-03），token 一次性、可撤销、带过期。

---

## 5. Profile 与适配器契约

### 5.1 签署场景 profile（YAML 唯一真源）

目录：`meta/config/signature_profiles/`，与 `document_profiles` 同构（加载 fail-fast）。

```yaml
version: 1
scene: purchase_contract
business_object: purchase_contract   # 必须已登记 BO 注册表
jurisdiction: CN                     # 辖区约束，决定合规硬门槛
deployment: any                      # any | cloud | private
require_approved: true               # 发起前需审批通过
auth_level: face                     # 场景默认认证等级（参与方未声明时继承）
expiry_days: 15
evidence: required                   # required | optional
participants:
  - role: signer
    party_type: internal_user
    order_no: 1
    auth_level: face
  - role: signer
    party_type: supplier_contact
    order_no: 2
    auth_level: ca_cert              # 可高于场景默认，不可低于
documents:
  - source: bo_attachment            # bo_attachment | generated
    attachment_role: contract
```

校验项（fail-fast）：`scene` 唯一；`business_object` 必须已登记 BO 注册表且有对应 `SignatureTarget`；`jurisdiction` 在枚举内；`deployment` ∈ {`any`,`cloud`,`private`}；`auth_level` 在枚举内；参与者至少一个 `signer`；`order_no` 连续；`source` 合法；**参与方 `auth_level` 只能 ≥ 场景值**（唯一继承规则，不存在第二套默认值）。

### 5.2 Provider 适配器契约

目录：`meta/services/signature/providers/`，注册表 `get_provider(name)`。

```python
class SignatureProviderAdapter:
    NAME: str
    def capabilities(self) -> set[str]: ...          # 能力事实源：evidence / remind / batch / embedded
    def rate_limit(self) -> RateLimit: ...           # per_hour / burst_per_30s / retry_after
    def create_request(self, ds, request, participants, documents, *, tenant_id) -> str: ...
    def cancel_request(self, ds, request, *, tenant_id) -> None: ...
    def remind(self, ds, request, *, tenant_id) -> None: ...
    def query_status(self, ds, request, *, tenant_id) -> list[CallbackEvent]: ...
    def download_signed(self, ds, request, document, *, tenant_id) -> bytes: ...
    def download_evidence(self, ds, request, *, tenant_id) -> bytes | None: ...
    def verify_callback(self, headers, body) -> CallbackEvent: ...
```

- `capabilities()` 是**能力唯一真源**；DB 的 `capabilities_json` 只能是其子集（D-ES-13）。
- 未声明 `evidence` 时，平台证据包降级为"自建清单 + 厂商回执"，并在包内标注缺失项。
- `rate_limit()` 驱动退避：收到 429 时按 `retry_after` 退避，禁止无界重试（参考 DocuSign 3000/h、burst 500/30s，`F`）。
- 对 `origin='external'` 的请求，`create_request` / `remind` / `cancel_request` 必须抛 `NotSupported`。

### 5.3 认证等级映射

平台枚举 → 厂商方式由 adapter 内部映射，例如：

| 平台 | e签宝 | 法大大 | DocuSign |
|---|---|---|---|
| `sms` | 短信验证码 | 短信 | Access Code |
| `face` | 人脸识别 | 人脸 | ID Verification |
| `video` | 视频双录 | 视频双录 | —（不支持则拒绝该场景） |
| `ca_cert` | 数字证书 | 数字证书 | Digital Certificate |

场景要求某等级而厂商不支持 → 创建时 fail-fast，**不静默降级**。映射表是 adapter 私有事实，平台侧不复制、不落库。

### 5.4 场景 → Provider 匹配（元数据驱动路由）

匹配顺序固定，任一步不满足即 fail-fast，**禁止回退到"任意可用厂商"**（D-ES-15）：

| 序 | 条件 | 数据来源 |
|---|---|---|
| 1 | `is_active=1` 且 `region` 满足数据出境要求 | `signature_providers` |
| 2 | `jurisdiction=CN` 时须声明 `cn_ca` + `gm_algorithm` | `compliance_json` |
| 3 | `deployment` 约束匹配（`private` 场景不得路由纯 SaaS） | `deployment` |
| 4 | provider 能力 ⊇ 场景所需能力 | `capabilities_json` ⊆ `adapter.capabilities()` |
| 5 | 支持场景要求的最高 `auth_level` | adapter 映射表 |
| 6 | 限频满足场景 SLA | `adapter.rate_limit()` |

匹配结果在 `submit` 时固化到 `signature_requests.provider_id`；后续配置变更只影响新请求，不追溯已提交请求（避免状态漂移）。

---

## 6. API 端点（`signature_bp`）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/signature_requests` | 创建 draft（含幂等键） |
| PATCH | `/api/v1/signature_requests/{id}` | 编辑 draft |
| POST | `/api/v1/signature_requests/{id}/submit` | 提交，冻结哈希，下发厂商 |
| POST | `/api/v1/signature_requests/{id}/cancel` | 撤回 |
| POST | `/api/v1/signature_requests/{id}/remind` | 催办 |
| GET | `/api/v1/signature_requests/{id}` | 详情（含参与方/任务/文件/事件摘要） |
| GET | `/api/v1/signature_requests` | 按 BO 查询列表 |
| POST | `/api/v1/signature_requests/{id}/evidence` | 异步生成证据包 |
| GET | `/api/v1/signature_evidence/{id}/download` | 下载证据包 |
| POST | `/api/v1/signature_requests/import` | 导入外部托管签署（`origin='external'`，Oracle/SAP 推送） |
| POST | `/api/v1/signature_callbacks/{provider_code}` | 厂商回调入口（免登录，验签） |
| GET | `/api/v1/signature/sign/{token}` | 外部签署页（token 校验） |
| POST | `/api/v1/signature/sign/{token}` | 提交签署动作 |

不注册通用 CRUD（`skip_generic_api: true`），与抽取对象一致。

---

## 7. 一致性与事务

| 场景 | 规则 |
|---|---|
| 创建请求 | 单事务：request + participants + tasks（draft 态）；不调厂商 |
| 提交 | 先冻结文件哈希（事务内），再事务外调厂商；厂商成功后回写 `provider_request_id` + 落 `request.submitted` 事件 |
| 厂商调用失败 | 状态保持 pending，记录失败事件，允许重试；**不得**出现"平台已提交、厂商无记录"的静默态 |
| 回调 | 事件 INSERT 与状态更新分两步；事件成功即返回 200 |
| 回写 BO | 在 `request.completed` 事件落库后异步执行，失败可重试（幂等） |
| 证据包 | 独立异步任务，基于事件快照生成，不阻塞主流程 |

并发：提交使用 `SELECT ... WHERE status='draft'` 条件更新，避免双击重复提交；回调靠唯一约束兜底。

---

## 8. 非功能与合规

| 项 | 要求 |
|---|---|
| 多租户 | 全部表带 `tenant_id`；provider 配置租户隔离；跨租户不可见 |
| 密钥 | `credential_ref` 指向密钥管理，不落明文（D-ES-09） |
| 审计 | 复用 `audit_aspect`；`signature_events` 额外承担业务审计 |
| 留痕 | 签署 IP / UA / 认证方式 / 证书序列号全部入证据包 |
| 时限 | 签署链接默认 15 天过期，可配置；过期需新建请求 |
| 数据出境 | 选境外 provider 时须评估数据出境合规，配置层标注 `region` |
| 法律效力 | 平台只保证"流程与证据完整"；**效力由所接 CA/存证服务决定**，合同中须明确 provider |

---

## 9. 分期与验收

### 9.1 分期

| 期 | 范围 | 交付物 |
|---|---|---|
| **P0** | 对象模型 + 单 provider 适配器 + 回调幂等 + 状态重建 | 7 个 schema YAML、`signature/providers/`、`signature/service.py`、`signature_bp` |
| **P1** | profile 场景化 + 证据包 + `purchase_contract` target + 外部签署页 | `signature_profiles/*.yaml`、证据包生成、签名链接页 |
| **P2** | 第二 provider 接入验证抽象 + 批量 + 催办 + 对账任务 | 第二 adapter、批量端点、对账 job |

### 9.2 验收标准

| # | 标准 | 判定 |
|---|---|---|
| A-ES-01 | 回调重复投递 100 次，状态与事件数不变 | 自动化测试 |
| A-ES-02 | 删除物化状态后 `rebuild_status` 可完全恢复 | 自动化测试 |
| A-ES-03 | 接入第二 provider 仅新增 adapter 文件，L0/L1/L4 零改动 | 代码审查 |
| A-ES-04 | 证据包可离线校验：文件哈希与 manifest 一致、事件链哈希连续 | 校验脚本 |
| A-ES-05 | 签署后原始附件字节不变（哈希一致） | 自动化测试 |
| A-ES-06 | 同一文档并发创建两个请求，第二个被拒绝 | 自动化测试 |
| A-ES-07 | 场景要求 `video` 而 provider 不支持时创建失败并给出明确错误 | 自动化测试 |
| A-ES-08 | `capabilities_json` 超出 `adapter.capabilities()` 时启动失败 | 自动化测试 |
| A-ES-09 | 境内场景（`jurisdiction=CN`）无 `cn_ca` 的 provider 被拒绝路由 | 自动化测试 |
| A-ES-10 | `origin='external'` 请求调用发起/催办接口时抛 `NotSupported` | 自动化测试 |
| A-ES-11 | 删除物化状态后按事件重放，`status` 与 `provider_id` 完全恢复 | 自动化测试 |

### 9.3 测试落点

- `meta/tests/service/test_signature_model.py`（对象与关系）
- `meta/tests/service/test_signature_callback.py`（幂等 / 乱序 / 重放）
- `meta/tests/service/test_signature_evidence.py`（证据包完整性）
- `meta/tests/service/test_signature_profile.py`（profile 校验与枚举 parity）
- 统一入口：`python d:\filework\test.py --file <path>`（禁 pytest，L1）

---

## 10. 风险与未决

| # | 风险 / 未决 | 处置 |
|---|---|---|
| R-ES-01 | 首个试点 BO 未定（`purchase_contract` 是否已落地） | M0 前确认；未落地则用 `purchase_order` 试点 |
| R-ES-02 | 厂商回调验签方式差异大（HMAC / 证书 / 时间戳） | 由 adapter `verify_callback` 收敛，平台不感知 |
| R-ES-03 | 境外 provider 的数据出境合规 | 已由 `region` + `deployment` 字段与 §5.4 路由约束处置 |
| R-ES-04 | 签署页前端工作量被低估 | P1 先用厂商托管签署页（embedded/hosted），自建页 P2 |
| R-ES-05 | 事件表长期膨胀 | 按月分区（SQLite 不支持则归档到冷表），P2 |
| R-ES-06 | 与审批流的双状态机耦合 | 只做"审批通过"单向校验，不反向驱动审批 |

---

## 附录 A：单一事实审视

### A.1 真源 / 副本 / 派生

| 事实 | 唯一真源 | 副本或派生 | 一致性机制 |
|---|---|---|---|
| 签署过程发生了什么 | `signature_events`（append-only） | `signature_requests.status` / `signature_tasks.status`（物化快照） | `rebuild_status()` 重放；每日对账 |
| 待签 / 已签文件的字节 | `attachments`（内容寻址） | `signature_documents` 只存元数据与哈希引用 | 哈希校验；签署件为新行 |
| 场景该怎么签 | `signature_profiles/*.yaml` | profile 加载后的内存对象（可清缓存） | 启动 fail-fast；`clear_cache()` |
| 厂商实际能做什么 | `adapter.capabilities()`（代码事实） | `capabilities_json`（租户启用子集） | 启动校验子集关系，超集失败 |
| 认证方式如何映射 | adapter 私有映射表（代码事实） | 无 | 平台不复制、不落库 |
| 参与方是谁 | `signature_participants` | 证据包 manifest 中的快照 | 证据包只读，明确标注"派生" |
| BO 是否可签 | `signature_targets.can_start()`（代码事实） | 无 | 不落库布尔值 |
| 场景用哪个厂商 | `signature_requests.provider_id`（submit 时固化） | — | 后续配置变更不追溯 |

### A.2 明确禁止的"第二真源"

| 禁止项 | 原因 |
|---|---|
| 在 BO 主表存 `signature_status` 并当作独立状态判断依据 | 与事件流双写必漂移；BO 只能存**展示用快照**，且由事件回写 |
| profile 与 DB 各存一份场景定义 | 场景真源只能是 YAML |
| adapter 与 DB 各存一份完整能力清单 | DB 只能是子集开关（D-ES-13） |
| 代码内维护厂商白名单 | 路由由元数据匹配（D-ES-15） |
| 证据包 manifest 重新计算哈希后不复核源文件 | manifest 是派生快照，生成时必须从源文件校验一次 |

### A.3 判断标准

> 任意一处状态被删除后，能否仅凭"事件流 + 附件字节 + YAML"完整恢复？能，则单一事实成立。

---

## 附录 B：元数据模型驱动审视

| 检查项 | 现状 | 结论 / 动作 |
|---|---|---|
| 表定义来源 | 本 Spec 仅给字段语义 | 7 张表必须落 `meta/schemas/signature_*.yaml`，DDL 由生成器产出，**禁手写 CREATE TABLE** |
| 表名解析 | 正文出现 `signature_requests` 字面量 | 代码统一走 `MetadataResolver.table_name('signature_request', ...)` |
| 枚举 parity | 认证等级 / 状态 / 事件类型 | `signature/constants.py` 与 schema YAML 的 `ui.options` 做 parity 测试（复用抽取的测试模式） |
| BO 挂载类型 | `business_object_type` 为字符串 | 必须校验已登记 BO 注册表，禁止自由字符串 |
| API 端点声明 | 本 Spec §6 | 落 schema 的 `api` 段（`skip_generic_api: true`），不另手写路由清单 |
| 权限点 | 本 Spec §4.7 | 落 schema `permissions` 段；"配置 provider"为独立权限点 |
| profile 复用 | 与 `document_profiles` 同构 | 复用加载与 fail-fast 风格，但**不抽公共基类**：两域字段差异大，抽象只会引入条件分支 |
| 多租户 | 全部表带 `tenant_id` | schema 生成器统一注入；查询走 `tenant_condition` |
| 场景路由 | §5.4 | 由 profile + provider 元数据匹配，禁止代码内硬编码 |

**元数据驱动的验收口径**：

| 变更 | 允许的改动范围 | 不允许 |
|---|---|---|
| 新增签署场景 | 新增一个 `signature_profiles/*.yaml` | 改服务层 if/else |
| 新增厂商 | 新增一个 adapter 文件 + 一行 `signature_providers` 配置 | 改 L0/L1/L4 业务代码 |
| 调整认证等级要求 | 改 YAML 字段 | 改常量或数据库 |
| 新增可签 BO | 新增一个 `SignatureTarget` + BO 注册表登记 | 在签署服务里写 BO 特判 |