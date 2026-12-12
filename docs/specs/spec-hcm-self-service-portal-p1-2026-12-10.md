# HCM 员工自助门户 P1：资质续期 · 收入/离职证明 · 水印与二维码核验

> v1.2 · 2026-12-10 · 性质：**实现规格（P0 规格 §11 的 P1 细化，不另立方案）**
> 状态：草案（§12 Q1–Q11 为默认决议，待 PM 确认后即可进入编码）
> 修订：v1.2 做「单一事实」与「元数据驱动」两次审查（§1.4/§1.5），收敛文档类型注册表、表单 schema、配置命名与快照边界；据此改写 §0/§1/§2/§3/§4/§5/§7/§9/§10/§11
> 修订：v1.1 增补头部产品对标（§1.1）与通用能力分层（§1.2/§1.3）
> 上游：
> - [员工自助门户 P0 规格 v1.3](spec-hcm-employee-self-service-portal-2026-12-09.md) §11 分期、§13.2 Q1/Q3（水印、二维码核验、电子章、多法人）
> - [门户 P0 任务分解 v1.0](tasks-hcm-self-service-portal-2026-12-09.md) §0 执行契约（DDL / 迁移 / 测试 / 禁止项）
> - [人员信息、资质、外派与外部用工规格 v1.3](spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md) §3.2 资质五表、§14 SS9
> - [PII 加密与访问审计规格](spec-hcm-pii-encryption-access-audit-2026-12-07.md)（L4 脱敏、访问审计）
> - [打印平台规格](spec-print-platform-2026-11-15.md) §5/§6（`print_renderer` 模板、HTML→PDF、水印）
> 范围：开闸 `HR_QUALIFICATION_RENEWAL`；新增收入/离职证明两项；证明文件水印、二维码与公开核验页；证明类型注册表（`person_document_type`）与目录项表单 schema（`payload_schema`）；电子章/电子签端口预留。
> 非范围：PDF 制品切换（能力已具备，见 Q2）、真实电子签对接、薪资计算、经理团队视图、移动端、批量证明、代理审批。

---

## 0. 实现契约摘要（实现期只读本节）

| # | 契约 | 落地方式 |
|---|---|---|
| P1-K1 | P0 契约全部继承 | K2/K3/K5/K8/K11/K13/K14 不得绕过；本规格只做增量，冲突时以 P0 为准 |
| P1-K2 | 一个证明类型 = 一个目录项 = 一个 handler | 证明类型由目录项 `code` 决定，**禁止**用 payload 里的 `cert_type` 二次分流 |
| P1-K3 | 申请意图唯一载体 | 新增 `self_service_request_payload`（一行一申请项，`request_line_id` 唯一）；不写 `service_requests.description`，不写 JSON 到平台表 |
| P1-K4 | 证明编号确定性生成 | `<number_prefix>-<request_no>`（前缀取自 `person_document_type.number_prefix`），同一申请重复履约产出同一编号；**不使用** `DocumentNumberService`（申请单↔证明须一一对应且幂等，分配器会产生第二个编号） |
| P1-K5 | 附件上传是传输而非业务写入 | 新增 `POST /api/v1/self/attachments`，只返回 `storage_key`；业务事实仍只经 `/api/v1/self/requests`（对 P0-K5 的显式增量，见 §9.1） |
| P1-K6 | `verify_code` 一次生成、永不改 | 16 位 Crockford Base32（`secrets`，80 bit），`person_documents.verify_code` 唯一索引；履约时生成，重下载复用 |
| P1-K7 | 水印内容 | 姓名 + 签发日期 + 用途标签，渲染时派生（不落库）；制品 HTML 即内容快照，重下载原样返回同一文件（P1-K23） |
| P1-K8 | 二维码只编码核验 URL | `qrcode`（纯 Python，SVG 工厂）生成内联 SVG，URL = `{document.verify.base_url}/verify/{verify_code}`（控制参数，缺失则拒绝出证）；不依赖第三方二维码服务 |
| P1-K9 | 公开核验端点零 PII | 只返回 `result` / `document_type` / `issue_date` / `issuer`；**禁止**返回姓名、工号、金额、文件内容、身份证 |
| P1-K10 | 电子章只留端口 | P1 定义 `SealProvider`，默认 `none`（不盖章，不生成任何印章图形）；不伪造公章，不预置印章图片 |
| P1-K11 | 离职证明是唯一非在职入口 | 仅 `employees.status='terminated'` 且在窗口期内可用；该上下文只能访问 `HR_EXIT_CERT` 与本人文档，其余目录项一律 422 |
| P1-K12 | 资质续期只新增、不覆盖 | 新增 `qualification_holdings` 行（`status='unverified'`、`verification_status='pending'`、`source='self_report'`）+ `qualification_evidences`；不修改旧行，不自动置 `valid` |
| P1-K13 | 收入证明数据源 fail-closed | 经 `IncomeStatementProvider` 端口取数；P1 只注册 `none`，未配置时目录项 `available=false` 且提交返回 422；金额不落 payload、不落 `person_documents` 字段 |
| P1-K14 | 不新增事件 | 复用 `service.request_submitted/approved/completed`；资质合规读表实时生效（`can_assign`），核验访问写 PII 审计，不引入跨域双写 |
| P1-K15 | 通用能力不得写在 HCM 内 | 渲染、水印、二维码、核验码、公开核验、签章端口一律落 `meta/core` 或 `print_*` / `document_*`（P05/P06，均为 L0）；`self_service_*` 只做领域适配（取数、规则、注册表适配器） |
| P1-K16 | 复用打印平台，不另起渲染器 | HTML 骨架用 `print_renderer.build_document`；PDF 用 `print_renderer.render_pdf`（P1 不启用，见 Q2）；禁止第二套模板引擎或第二套 HTML 拼装 |
| P1-K17 | 公开核验只经注册表端口 | 端点 → `document_verification_service` → `IssuedDocumentRegistry`；P1 适配器由 HCM 提供，底层仍是 `person_documents`；端点不得 import `self_service_*`，不得直查 HCM 表 |
| P1-K18 | 证明模板真源 ＝ 平台打印模板表 | 模板存 `print_templates`（`bo_code='person_document'`、`type_code=document_type_code`），复用 `print_template_service` 的净化/校验/版本/发布与 `print_renderer.render_template()` 渲染；`certificate_templates.py` 只保留**默认模板种子**（首装写 system scope），不做代码内按类型分派；不建独立模板表、不做在线编辑器 |
| P1-K19 | 文档类型单一真源 | 新增元数据对象 `person_document_type`（`code/name/category/number_prefix/validity_months/template_code/is_self_service/status`）；目录项、handler、模板、`person_documents.document_type_code` 一律引用该 `code`；**禁止** Python 常量或目录项另存类型属性 |
| P1-K20 | 表单契约单一真源 | `service_catalog_items.payload_schema`（JSON）是字段清单与字段级校验的唯一声明；后端 `payload_schema.validate` 与 `/self/catalog` 前端渲染同源；handler 只做需查库的跨字段/领域规则 |
| P1-K21 | 申请↔产物单写 | 证明类以 `person_documents.source_request_id`（唯一索引）为唯一权威，`payload.result_ref` 必须为 NULL；仅当产物表无回指列时（资质续期）才写 `result_ref`；同一关联禁止双写 |
| P1-K22 | 配置归属与唯一落点 | 通用能力参数用 `document.*`（`document.seal.provider` / `document.verify.base_url`），HCM 领域参数用 `hcm.*`；默认值只播种在 `control_parameter_defs`，代码不留第二份；限流复用既有常量，不新增参数；环境变量不再作为第二真源 |
| P1-K23 | 快照只写一次 | `document_no` / `expiry_date` / `template_code` / `issued_for_purpose` / `verify_code` 为签发快照（provenance），不重算、不回写、不反向解析；水印文案不落库，渲染时由姓名 + 签发日期 + 用途派生（制品 HTML 即内容快照） |

---

## 1. 现状盘点与依赖

| 能力 | 现状 | P1 需要的增量 |
|---|---|---|
| 目录项真源 `service_catalog_items` | 三条 seed：`HR_PROFILE_CHANGE`(active)、`HR_EMPLOYMENT_CERT`(active)、`HR_QUALIFICATION_RENEWAL`(**inactive**) | v486 置 `HR_QUALIFICATION_RENEWAL` active；新增 `HR_INCOME_CERT`、`HR_EXIT_CERT` |
| handler 映射 `HANDLERS` | 两条；`HR_EMPLOYMENT_CERT` 无 payload、履约直出 HTML；前缀/有效期/模板硬编码在服务函数 | handler 收窄为「目录项 → 文档类型 + 可用性谓词」；类型属性迁到注册表 |
| 文档类型注册 | **无实体码表**：`person_documents.document_type_code` 是自由字符串，`DOC_TYPE_*` 常量散在 Python | 新建元数据对象 `person_document_type`，P1 播种 3 行 |
| 申请表单定义 | 无：变更类规则写在 Python，证照类无 payload | 目录项新增 `payload_schema`（JSON），前后端同源 |
| 申请意图存储 | 变更类写 `person_change_request_lines`；非变更类 payload **当前被丢弃** | 新增 `self_service_request_payload` |
| 资质持有 | `qualification_holdings` + `qualification_evidences` 已建 | 复用，不新增表；续期写入规则见 §4.5 |
| 证明文件 | `person_documents` 已建；P0 只写 `employment_certificate` | 新增 4 列（verify_code / template_code / source_request_id / issued_for_purpose） |
| 下载 | `GET /api/v1/self/requests/<request_id>/documents/<document_id>/download`，校验到「人 + 申请」，未校验文档↔申请 | 增加 `source_request_id` 强归属校验（§7.3） |
| 公开核验 | 无 | 新增公开 blueprint + 前端公开页（`meta.public`） |
| 限流 / 审计 | `meta/services/rate_limiter.py`、`meta/core/pii_access_audit.write_audit` 已可复用 | 直接复用，不新建组件 |
| 多法人路由 | P0 已按 `default_provider_org_id` → `hcm.hr_service_org.<legal_entity_code>` 解析 | **无需改动**（P0 §13.2 Q1 已闭环） |

依赖顺序：`person_document_type` 元数据 → 目录项 `payload_schema` → `self_service_request_payload` 表 → handler 收窄 → 履约分发 → 渲染（水印/二维码）→ 公开核验 → 前端。

### 1.1 头部产品对标（2026-12 检索）

四家头部产品把「员工证明/文书」当作**平台级文档能力**，HCM 只声明“哪种文档、取哪些数据、谁可申请”。

| 产品 | 关键做法（证据要点） | 对本项目的启示 |
|---|---|---|
| **Workday** | `Reference Letters` 由“类别 + 模板”两层组成，模板可按国家、安全组隔离；员工用 `Request Reference Letter` 任务自助发起，生成件归档到 Worker Profile 的 Documents。 | 证明类型、模板、可见范围是三个独立维度；产物必须回写人员档案（对应 `person_documents`）。 |
| **Oracle Fusion HCM** | `Manage Document Types` + `Document Categories`；文档类型可配 `Document Delivery Preferences`（paper / online，可按 legal employer 或 PSU 覆盖）；`Document Records` 承担归档、限制与 flexfield；批量任务自动生成 PDF 并发布到 Document Records。 | 文档类型是配置对象；交付方式（在线/纸质）挂在类型上；归档与保留策略独立于业务流程。 |
| **SAP SuccessFactors** | 原生 Document Generation 支持模板预览、PDF/HTML 输出、邮件发送；ESS 场景（如 Certificate of Employment）由模板生成；生态伙伴（Accenture Document Composer、aconso）补齐 Word 母版、多语言、电子签、入档与保留。 | 渲染与业务解耦；模板、多语言、签章、归档属于文档平台层，HCM 只提供数据与触发点。 |
| **ServiceNow HRSD** | `Document Templates`（HTML/PDF）绑定 HR service，可从 case 生成文档任务；签名类型三种（ServiceNow Sign / DocuSign / Adobe Sign）按模板配置；旧 `HR Document Templates` 已弃用并迁移到新组件。 | 模板 = 文档类型 + 输出格式 + 签名类型；签章是模板级可插拔能力；平台会主动收敛旧组件。 |

对标结论：

1. **文档类型注册、模板与版本、输出格式、交付偏好、签章、归档/保留、核验与可追溯**是四家共同沉淀在文档平台的能力，没有一家把它写在“开证明”这个业务动作里。
2. HCM 侧保留的只有领域语义：证明类型、取数口径、谁可申请、审批链、离职/在职上下文、资质续期规则。
3. 因此本规格把 P1 的证明链路拆成“通用文档能力 + HCM 适配”，而不是在 `employee_self_service_service` 里继续堆渲染与核验。

### 1.2 通用能力与领域能力拆分（结论：大部分是通用能力）

| 能力 | 归属 | 现状 | P1 动作 |
|---|---|---|---|
| HTML 骨架、A4 纸张、页边距、打印 CSS | 通用（P05/L0） | `print_renderer.build_document` 已有 | **复用**，证书不再自写 `<!DOCTYPE html>` |
| HTML→PDF | 通用（P05/L0） | `print_renderer.render_pdf` 已有（Chromium） | P1 不启用（Playwright 仅 dev 依赖，见 Q2） |
| 水印 | 通用（P05/L0） | 仅 `PREVIEW/DRAFT/REPRINT` 固定文案 | 扩展 `watermark_custom` + 平铺样式（通用改动） |
| 二维码 | 通用（L0） | 无 | 新增 `meta/core/document_qr.py`（纯 Python `qrcode`） |
| 核验码 | 通用（L0） | 无 | 新增 `meta/core/document_verify_code.py` |
| 已签发文档核验服务 | 通用（P06/L0） | 无 | 新增 `document_verification_service.py` + `IssuedDocumentRegistry` 端口 |
| 公开核验 HTTP 端点 | 通用（API 层） | 无 | 新增 `public_verify_api.py`，不 import `self_service_*` |
| 附件存储 / 流式下载 | 通用（L0） | `attachment_storage` 已有 | 复用 |
| 编号分配 | 通用（P06/L0） | `document_number_service` 已有 | 证明编号**不用**（P1-K4）；其他文书可继续用 |
| 限流 / PII 审计 | 通用（P06/L0） | `rate_limiter`、`pii_access_audit` 已有 | 复用 |
| 电子签 / 电子章 | 通用（P06/L0，端口） | 无 | 新增 `document_seal.py` + `SealProvider`，默认 `none` |
| 文档类型注册 | 通用（元数据对象） | `document_type` 是销售/采购单据类型（语义不同）；`person_document_type` 仅注释提及、无实体 | P1 新建 `person_document_type`（先服务 HCM，后续域复用 `category` 扩展） |
| 字段级表单/校验 | 通用（L0） | 无通用校验器；规则散在服务函数 | 新增 `meta/core/payload_schema.py`，schema 存目录项 |
| 证明类型 / 取数 / 审批 / 离职窗口 / 资质续期 | **HCM 领域（D10/L1）** | P0 已有部分 | 保留在 `self_service_*`，只做适配 |
| 收入数据 | **HCM 端口** | 无 | `IncomeStatementProvider`（默认 `none`） |

一句话结论：**用户判断成立**——P1 里除“证明种类、取数、审批与离职/资质规则”外，其余（渲染、水印、二维码、核验码、核验页、签章、存储、限流、审计）都是跨域通用能力，应下沉。

### 1.3 目标落位与依赖规则

| 层 | 文件（新增/复用） | 规则 |
|---|---|---|
| 元数据对象 | `meta/schemas/person_document_type.yaml`（新）、`service_catalog_item.yaml`（增 `payload_schema`）、`person_document.yaml`（增 4 列） | 类型属性、表单契约、快照列全部走 YAML；不写 Python 常量 |
| 通用原语 L0 | `meta/core/payload_schema.py`（新）、`meta/core/document_verify_code.py`（新）、`meta/core/document_qr.py`（新）、`meta/services/document_seal.py`（新）、`meta/services/print_renderer.py`（改：`watermark_custom`） | 纯函数/端口；不含 HCM 字段语义；可被任何域 import |
| 通用服务 L0/P06 | `meta/services/document_verification_service.py`（新） | 只经 `IssuedDocumentRegistry` 取数；**不直查** `person_documents` |
| 通用 API | `meta/api/public_verify_api.py`（新） | 只依赖通用服务；未装配注册表时返回 503，不 import HCM |
| HCM 适配 L1/D10 | `meta/services/self_service_handlers.py`、`employee_self_service_service.py`、`person_document_type_registry.py`（新）、`certificate_templates.py`（新）、`person_document_registry.py`（新，实现端口） | 提供绑定、取数、审批、窗口、续期；注册适配器在装配期注入 |

依赖方向：`public_verify_api → document_verification_service → IssuedDocumentRegistry(端口)`；HCM 在 `app_builder` 装配期注册 `PersonDocumentRegistry` 实现。通用层不反向依赖 HCM，HCM 可依赖 L0/L1（P1-K15/K17）。

### 1.4 单一事实（SSOT）规范

判定规则（P1 内所有新增事实按此三条验收）：

1. 一个字段只能有**一个写入者**；其他方只能读或派生。
2. 派生值必须满足其一：可由真源重算，或为**签发时不可变快照**（写明快照理由）。
3. 允许冗余，但必须指定唯一权威，并有断言/索引/测试守住，不得靠约定。

| 事实 | 唯一真源 | 唯一写入者 | 派生 / 快照 | 禁止的第二真源 |
|---|---|---|---|---|
| 可申请项开关 | `service_catalog_items.status` | 目录管理 | — | `list_catalog` 用「handler 是否注册」再隐式过滤（当前缺陷） |
| 申请意图 | `self_service_request_payloads.payload_json` | `employee_self_service_service` | — | 写 `service_requests.description`；payload 内 `cert_type` 二次分流 |
| 表单定义 | `service_catalog_items.payload_schema` | 目录管理 | 前端按同一条记录渲染 | 前端字段常量；Python `payload_rules` 与列并存 |
| 文档类型属性 | `person_document_type`（code/prefix/validity/template/category） | 元数据维护 | 文档行 `document_type_code` 只是引用 | `DOC_TYPE_*` 常量；目录项另存前缀/有效期；模板文件自带前缀 |
| 已签发证明 | `person_documents` 行 + 存储的 HTML 制品 | `_fulfill_certificate` | HTML 制品 = 内容快照 | 另建 `issued_documents` 表；下载时重渲染覆盖 |
| 申请↔产物 | 证明：`person_documents.source_request_id`；无回指列时：`payload.result_ref` | 履约 | — | 同一关联同时写两处 |
| 类型级规则 | `person_document_type.validity_months` 等 | 元数据维护 | 已签发文档的 `expiry_date` 是快照 | 用当前规则回算历史文档 |
| 配置 | `control_parameter_defs` / `control_parameter_values` | 参数管理 | — | 代码默认值副本；同名环境变量 |
| 状态 | `apply_state`（P0-K11） | 状态机 | — | 裸写 `SET status` |
| 核验码 | `person_documents.verify_code` | 履约（一次生成） | — | 另建核验码表；重算 code |

与本规格直接相关的四处收敛：

1. **删 `watermark_text` 列**：它只被写、从不被读（P1 下载不重渲染），且内容可派生，属典型冗余真源。水印在渲染时由「姓名 + 签发日期 + 用途」生成，HTML 制品即快照（P1-K23）。
2. **`result_ref` 与 `source_request_id` 不双写**：证明类只写 `source_request_id`（加唯一索引）；`result_ref` 仅资质续期使用（`qualification_holdings` 无回指列）。契约测试断言证明类 `result_ref IS NULL`。
3. **`list_catalog` 去静默过滤**：active 目录项没有 handler 是**部署缺陷**，应记 `ERROR` 并标记 `available=false`，不得静默消失；提交时返回 `503 SELF_HANDLER_MISSING`。
4. **配置去重**：仅保留一份默认值（`control_parameter_defs`）；`PUBLIC_BASE_URL` 撤销，统一 `document.verify.base_url`。

### 1.5 元数据模型驱动审视

| 新增物 | 是否走元数据 | 落点 | 硬编码禁令 |
|---|---|---|---|
| `person_document_type` 对象 | 是（新对象） | `meta/schemas/person_document_type.yaml` + v486 seed | 禁止用 `enum_value.metadata` 承载前缀/有效期/模板（无约束 JSON、不可索引、无 UI、不可校验） |
| `person_documents` 4 列 | 是（字段声明） | `person_document.yaml`：`semantics` / `ui` / `value_help` / 索引 | 禁止只在迁移里加列而不声明语义（会导致前端与导出泄漏） |
| 表单契约 | 是（JSON 列，`approval_policy` 先例） | `service_catalog_item.payload_schema` | 禁止前端硬编码字段清单；禁止 Python `FieldRule` 与列并存 |
| 用途枚举 `cert_purpose` | 是（`enum_type` + `enum_value`） | v486 seed + `values` 中文化 | 禁止 Python `Enum` / 常量元组 |
| 语言枚举 | 是（字段内联 `enum` 数组） | `payload_schema` 内联 | 两值无独立管理需求，不注册 `enum_type` |
| 类型分类 `category` | 是（对象内联 `enum_values`） | `person_document_type.category` | — |
| 行为参数 | 是（`control_parameter_defs`） | `hcm.*` / `document.*`；`document` 加入 `domain` 内联枚举 | 禁止代码默认值与 `os.environ` 直读作为第二真源 |
| 前缀 / 有效期 / 模板编码 | 是（类型对象列） | `person_document_type` | 禁止按类型写 `if code == ...` 分支或再建参数 |
| 离职窗口判定 / 取数 / 审批链 / 续期写库 | 否（代码） | `self_service_*` | 这是领域行为，不属元数据；但阈值仍需从参数读取 |
| 自助申请列表/详情、档案、福利的列与区块 | 是（Q12，2026-12-12 决议） | 后端 `/self/*` 返回 `list_columns` / `detail_facets` 描述，前端按描述渲染 | 禁止前端继续硬编码列清单（现状 `RequestsView` / `RequestDetailView` / `ProfileView` / `BenefitsView` 均为手写列） |

结论：P1 新增的「对象、字段、枚举、配置」全部有元数据落点；唯一保留在代码里的是**领域行为**（可用性谓词、跨字段校验、履约写库），符合「元数据描述结构，代码描述行为」的边界。

---

## 2. 目录项与 handler 契约

### 2.1 四个目录项（v486 终态）

| code | 名称 | 状态 | 文档类型 `person_document_type.code` | 审批 | 可用性谓词 | 表单 schema |
|---|---|---|---|---|---|---|
| `HR_EMPLOYMENT_CERT` | 在职证明 | active（既有） | `employment_certificate` | HR | 在职 | `purpose` / `purpose_note` / `recipient` / `language` |
| `HR_INCOME_CERT` | 收入证明 | active（新） | `income_certificate` | HR | 在职 **且** provider ≠ `none` | `period_start` / `period_end` / `purpose` / `language` |
| `HR_EXIT_CERT` | 离职证明 | active（新） | `exit_certificate` | HR | `terminated` 且在窗口期 | `purpose` / `language` |
| `HR_QUALIFICATION_RENEWAL` | 资质续期 | **inactive → active** | —（产出持有行，不产 `person_documents`） | HR | 在职 且 存在可选持有 | `holding_id` / `certificate_no` / `issue_date` / `expiry_date` / `level` / `evidence_ref` |

- 目录项只存 `code`、`status`、审批准则与 `payload_schema`；**编号前缀 / 有效期 / 模板编码不落在目录项**，统一从 `person_document_type` 读取（K19）。
- 全部 `requires_approval=1`，审批策略沿用 P0 的 HR 审批链；`default_provider_org_id` 留空，走既有法人控制参数。
- 可用性谓词是**运行时**过滤，`list_catalog` 必须调用（P0-K3 仍是可申请项唯一真源：不可用 ≠ 删除；无 handler ≠ 隐藏，见 §9.1）。

### 2.2 handler 收缩与文档类型注册表

v1.1 的 `FieldRule` / `CertificateSpec` / `payload_rules` 全部撤销：类型属性归注册表，字段校验归 `payload_schema`，handler 只剩「绑定 + 可用性」。

```python
# meta/services/self_service_handlers.py
@dataclass(frozen=True)
class HandlerSpec:
    catalog_code: str
    change_targets: Mapping[str, str] = field(default_factory=dict)
    document_type_code: str = ''      # 非空 = 产证明；指向 person_document_type.code
    def is_available(self, ds, ctx) -> bool: ...

# meta/services/person_document_type_registry.py
@dataclass(frozen=True)
class DocumentTypeSpec:
    code: str
    name: str
    category: str                 # certificate / contract / other
    number_prefix: str
    validity_months: int | None   # None = 长期
    template_code: str            # 基础模板标识，如 employment_certificate.v1
    is_self_service: bool
    status: str

def get_document_type(ds, code: str) -> DocumentTypeSpec: ...   # 未注册或 inactive → 抛错，不静默兜底
```

约束：

- 删除 `DOC_TYPE_EMPLOYMENT_CERTIFICATE` 常量与 `_render_certificate_html` 自写 HTML：类型属性只来自注册表，渲染只来自 `certificate_templates` + 通用 `print_renderer`。
- `person_document_type.code` 全局唯一；`number_prefix` 唯一索引；`template_code` 非空。
- 三层闭合测试：active `HR_*` 目录项 ↔ handler ↔ active `person_document_type`；任一断开即测试失败（替代 v1.1 的两方闭合）。
- 注册表按请求**一次性装载**并复用（与 `control_parameter_service` 同口径），禁止逐行查库。
- `is_self_service=false` 的类型不可被自助目录项引用（防止把 HR 内部文书误开给员工）。

### 2.3 表单 schema（`service_catalog_items.payload_schema`）

字段清单与字段级校验声明在目录项 JSON 列（与 `approval_policy` 同为先例）；后端 `meta/core/payload_schema.validate(payload, schema)` 与 `GET /api/v1/self/catalog` 下发的前端渲染共用同一条记录（K20）。示例（在职证明）：

```json
{
  "version": 1,
  "fields": [
    {"key": "purpose", "label": "用途", "type": "enum", "required": true,
     "enum_type": "cert_purpose", "allow_other": true, "other_key": "purpose_note"},
    {"key": "purpose_note", "label": "用途说明", "type": "string",
     "max_length": 64, "required_when": {"field": "purpose", "eq": "other"}},
    {"key": "recipient", "label": "接收单位", "type": "string", "max_length": 128},
    {"key": "language", "label": "语言", "type": "enum", "enum": ["zh", "en"], "default": "zh"}
  ]
}
```

| 目录项 | 字段（schema 内） | 关键点 |
|---|---|---|
| 在职证明 | `purpose` / `purpose_note` / `recipient` / `language` | `purpose` 引用 `enum_type cert_purpose`；`other` 时 `purpose_note` 必填 |
| 收入证明 | `period_start` / `period_end` / `purpose` / `language` | 日期 `type: date`；跨度与“不晚于当月”是跨字段规则，留 handler |
| 离职证明 | `purpose` / `language` | 同上 |
| 资质续期 | `holding_id` / `certificate_no` / `issue_date` / `expiry_date` / `level` / `evidence_ref` | `holding_id` 为 `type: ref`（`target_bo: qualification_holding`）；`evidence_ref` 带前缀 `pattern` |

校验分两层，边界固定：

1. **schema 层（通用）**：类型、必填、枚举、`max_length`、`pattern`、`required_when`、未知字段丢弃；失败 `422 SELF_<FIELD>_INVALID`。
2. **handler 层（领域）**：跨字段与查库规则——`period_end ≥ period_start` 且跨度 ≤ 12 个月且不晚于当月、`expiry_date > issue_date ≥ 原 issue_date`、`holding_id` 归属、`evidence_ref` 前缀归属、重复持有。

`cert_purpose` 为 `enum_type` + `enum_value`（值：`housing_fund / visa / rental / schooling / background_check / other`，含 `name_en`），由 v486 播种；`language` 为内联 `enum`，不注册 `enum_type`。

### 2.4 新增配置项

| 配置 | 形态 | 默认 | 用途 |
|---|---|---|---|
| `hcm.exit_cert.window_days` | 控制参数（`hcm`） | 365 | 离职证明可申请窗口（`0` 关闭） |
| `hcm.income_cert.provider` | 控制参数（`hcm`） | `none` | 收入来源端口选择；未知值按 `none` |
| `hcm.cert_render.mode` | 控制参数（`hcm`） | `watermark` | HCM 降级开关：`legacy` 回落 P0 纯 HTML（无二维码，仅故障期） |
| `document.seal.provider` | 控制参数（`document`） | `none` | 通用签章端口；`none` 不盖章 |
| `document.verify.base_url` | 控制参数（`document`） | 空 | 核验链接基址；为空拒绝出证（替代环境变量 `PUBLIC_BASE_URL`） |
| `hcm.hr_service_org.<legal_entity_code>` | 控制参数（`hcm`） | 无 | 既有法人 → HR 服务组织映射，P1 不复改 |

- 全部经 `control_parameter_defs` / `control_parameter_values` 由 v486 播种；`document` 需加入 `control_parameter_def.domain` 的内联枚举。
- 代码不留默认值第二份（沿用 `read_bounded_int_param` 约定）；读取失败按参数定义兜底并记 WARN。
- 限流复用 `rate_limiter` 既有阈值，**不新增** `hcm.cert_verify.rate_limit`。
- `PUBLIC_BASE_URL` 撤销：同一事实不得既有环境变量又有控制参数。

---

## 3. 数据模型变更

### 3.1 `person_documents` 新增列（schema YAML + v486 ALTER）

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `verify_code` | varchar(32) | nullable，唯一索引 `uk_person_document_verify_code` | 核验码；非证明类文档为空 |
| `template_code` | varchar(64) | nullable | 已解析的渲染模板快照，如 `employment_certificate.v1.zh`（provenance） |
| `source_request_id` | integer | nullable，**唯一**索引 `uidx_person_document_source_request` | 产出来源申请单；证明类幂等键（K21） |
| `issued_for_purpose` | varchar(64) | nullable | 用途码；`value_help → enum_type cert_purpose`（loose） |

YAML 字段声明（缺一不可，否则前端/导出会泄漏或不可用）：

- `verify_code`：`semantics.data_category: code`、`immutable: true`、`hint: 不参与列表过滤`；`ui.visible: false`。
- `template_code`：`max_length: 64`、`ui.visible: false`；**不设** `value_help`（模板版本随发布前进，引用会失真）。
- `source_request_id`：`semantics.hint: 履约写入且唯一`；`value_help → service_request`（loose，历史空值）；`ui.visible: false`。
- `issued_for_purpose`：`value_help.source.type: enum`、`binding_strength: loose`；`ui.visible: false`。
- **不新增 `watermark_text`**：水印文案可派生且 P1 无重渲染路径；存列会形成姓名副本（第二真源），且不得参与列表/导出/审计取值（§1.4）。

说明：`person_id` 沿用 P0 语义（= `requester_party_id`）；`document_ref` 仍必填（存 HTML key）；`is_sensitive` 对证明类保持 `false`（证明本身可对外出示，水印承担防扩散）。`document_no` / `expiry_date` 为签发快照，只写一次（K23）。

### 3.2 新对象 `self_service_request_payload`（表 `self_service_request_payloads`）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | integer | PK | |
| `request_line_id` | integer | required，**唯一** | 关联 `service_request_lines.id`，一行一 payload |
| `payload_json` | text | required | 提交时校验后的规范化 JSON（键排序、无未知字段） |
| `schema_version` | integer | default 1 | 便于后续字段演进 |
| `result_ref` | varchar(64) | nullable | 履约产物引用；**证明类必须为 NULL**（关联由 `source_request_id` 承载），仅产物表无回指列时使用（如 `qualification_holding:456`） |
| `created_at` / `updated_at` | datetime | | `audit_aspect` |

- 对象声明对齐 `person_change_request_line`：`parent_object: service_request_line`、`hierarchy: {enabled: true, parent_field: request_line_id}`、`deletion_policy.mode: cascade`、`skip_generic_api: true`、`skip_auto_menu: true`、`aspects: [audit_aspect]`。
- `payload_json` 标 `sensitivity: restricted`（含用途、接收单位等个人事务信息）；列表/详情默认不整段回显，只回显白名单字段。
- 不建 `payload` 的通用 API；读写只经 `employee_self_service_service`。

### 3.3 不改的表

`qualification_holdings`、`qualification_evidences`、`service_requests`、`service_request_lines` 一律不改；不新增薪资/收入表（P1-K13）。

### 3.4 迁移 `v486__hcm_self_service_portal_p1.py`

1. `PRAGMA table_info(...)` 守卫式 `ALTER TABLE ... ADD COLUMN`：`person_documents` 4 列、`service_catalog_items.payload_schema`（JSON 文本，nullable）+ 唯一索引 `uk_person_document_verify_code`、`uidx_person_document_source_request`（SQLite 多 NULL 不冲突，无需部分索引）。
2. `INSERT OR IGNORE`：`HR_INCOME_CERT`、`HR_EXIT_CERT`；`UPDATE service_catalog_items SET status='active' WHERE code='HR_QUALIFICATION_RENEWAL' AND status='inactive'`；按 `code` 回填 4 个目录项的 `payload_schema`（已存在且非空则不覆盖）。
3. 元数据 seed：`person_document_types` 3 行（`employment_certificate`/`income_certificate`/`exit_certificate`，含 `number_prefix`、`validity_months`、`template_code`、`category='certificate'`、`is_self_service=1`、`status='active'`）；`enum_type cert_purpose` + 6 个 `enum_value`；`control_parameter_defs` 5 个 + `values`（§2.4）。全部按业务键幂等。
4. 新表由 YAML 生成：先 `python meta/tools/sync_schema.py --generate` → `python tools/gen_tenant_tables.py` → `--check --against snapshot`；迁移内只建索引/种子，不手写建表。
5. 提供 `downgrade`：删两个新目录项、把续期项退回 `inactive`、类型行置 `inactive`、删除 5 个参数定义（已产生的证明与 payload 不删，由人工归档策略处理）。

---

## 4. 提交与履约

### 4.1 `submit_request` 增量

1. `catalog = 目录项`；`handler = get_handler(catalog.code)`；`handler 为空` → `503 SELF_HANDLER_MISSING`（部署缺陷，不静默）；`not handler.is_available(ds, ctx)` → `422 SELF_CATALOG_UNAVAILABLE`。
2. 非变更类：`payload = payload_schema.validate(raw, catalog.payload_schema)`（未知字段丢弃、默认值补齐、键排序）；`INSERT self_service_request_payload(request_line_id, payload_json, schema_version=1)`，与申请单同事务。handler 再跑领域规则（§2.3 第 2 层）。
3. 变更类逻辑保持 P0 不变。
4. 事件仍由共享服务中心统一发布（P0 规格 Q5），payload 不带用户输入原文。

### 4.2 离职上下文（唯一例外入口）

- 新增 `resolve_self_context(ds, user, allow_terminated=False)`；为 `True` 时接受 `employees.status='terminated'`。
- `SelfContext` 增加 `employment_status`；新增 `assert_catalog_allowed(ctx, catalog_code)`：
  - `terminated` → 仅 `HR_EXIT_CERT` 放行，其他目录项 `422 SELF_EXIT_ONLY_CERT`；
  - `active` → `HR_EXIT_CERT` 反向拒绝 `422 SELF_EXIT_REQUIRES_TERMINATED`。
- 窗口期：`hcm.exit_cert.window_days`（默认 365，`0` = 关闭），比较 `date.today() - employees.termination_date`。
- 终止用户的读取面：`GET /self/requests`、`/self/requests/<id>`、`/self/requests/<request_id>/documents/<document_id>/download` 放行（仍按本人过滤）；`/self/profile`、`/self/qualifications` 返回空壳/空列表。

### 4.3 `fulfill_request` 分发

```
handler.document_type_code 非空 → _fulfill_certificate(ctx, request, handler.document_type_code, payload)
catalog_code == 'HR_QUALIFICATION_RENEWAL' → _fulfill_qualification_renewal(ctx, request, payload)
```

- 履约前重读申请状态，仅 `approved` 可履约（P0-K13 同事务语义不变）。
- 幂等：证明类先按 `source_request_id` 查 `person_documents`（唯一索引兜底，冲突即返回既有行），**不查** `result_ref`；资质续期查 `payload.result_ref`。两条路径互斥（K21）。

### 4.4 `_fulfill_certificate`（在职/收入/离职共用）

| 步骤 | 规则 |
|---|---|
| 1. 取数 | 姓名、法人、入职日、离职日（离职证明）；收入证明额外调 `IncomeStatementProvider.fetch()`，`None` → `422 SELF_INCOME_SOURCE_UNAVAILABLE` |
| 2. 类型与编号 | `spec = get_document_type(ds, document_type_code)`；`document_no = f"{spec.number_prefix}-{request_no}"` |
| 3. 核验码 | `verify_code = document_verify_code.new_code()`（通用 L0；16 位，冲突重试 ≤3，仍冲突则报错不降级） |
| 4. 期间 | `expiry_date = issue_date + spec.validity_months`（`None` → 空） |
| 5. 水印 | 渲染时派生 `f"{name} · {issue_date} · {purpose_label}"`（用途名取 `cert_purpose` 枚举 `name`），**不落库** |
| 6. 渲染 | `resolved = f"{spec.template_code}.{payload['language']}"` 取模板产 `body_html`；二维码 SVG 内联其中；通用 `print_renderer.build_document(body_html, title=spec.name, watermark_custom=watermark)` 组装自包含 HTML；`attachment_storage.get_storage().save(...)` |
| 7. 写库 | `person_documents`（`status='active'`、`document_type_code=spec.code`、`source_request_id`、`template_code=resolved`、`issued_for_purpose`、`verify_code`） |
| 8. 回填 | `result_ref` 保持 NULL（K21）；申请置 `completed` |

### 4.5 `_fulfill_qualification_renewal`

1. 重新校验持有归属与日期规则（提交后数据可能变化）。
2. `INSERT qualification_holdings`：`holder_party_id=ctx.party_id`、`holder_ref_id=ctx.employee_id`、复制 `qualification_code`、`status='unverified'`、`verification_status='pending'`、`verification_source='self'`、`source='self_report'`、`next_review_date=expiry_date`。
3. `INSERT qualification_evidences`：`evidence_type='certificate_scan'`、`document_ref=evidence_ref`、`captured_at=now`。
4. 旧持有行**不修改**；到期状态由既有到期作业按 `expiry_date` 推进。
5. `result_ref = f"qualification_holding:{id}"`（唯一允许写 `result_ref` 的路径）；不产 `person_documents`，故不写 `source_request_id`。
6. 审批通过 ≠ 资质核验：`verification_status` 仍由资质模块 HR 核验入口推进（Q6）。

### 4.6 收入来源端口

```python
# meta/services/income_statement_provider.py
@dataclass(frozen=True)
class IncomeStatement:
    monthly_taxable_amount: Decimal
    currency: str
    months: int
    source_ref: str            # 外部系统单据号，仅审计可见

class IncomeStatementProvider(Protocol):
    def fetch(self, ds, *, party_id: int, period_start: date, period_end: date) -> IncomeStatement | None: ...

def get_income_provider(ds) -> IncomeStatementProvider: ...  # 读 hcm.income_cert.provider，未知值按 none
```

- P1 仅实现 `NoneIncomeProvider`；`manual` 在 P1 视为未实现（返回 `none`），避免出现第二份薪资真源。
- 金额只进入渲染上下文，不写 `payload_json`、不写 `person_documents` 字段、不进事件。

---

## 5. 证明文件渲染（复用通用打印/文档能力）

### 5.1 输出形态

- **唯一制品**：自包含 HTML（UTF-8，内联 CSS/SVG，无外链），落 `attachment_storage`；下载接口 `Content-Type: text/html`。
- **骨架复用**：HTML 由 `print_renderer.build_document()` 组装（A4、页边距、打印 CSS、水印挂点），HCM 只提供 `body_html`、标题与水印文案；禁止在 `self_service_*` 里再写一套 `<!DOCTYPE html>`。
- 打印：`@page { size: A4; margin: 18mm }` + `-webkit-print-color-adjust: exact`，浏览器「打印 → 另存为 PDF」为 P1 支持的 PDF 路径（Q2）。
- 模板来源（K18 v1.3）：`person_document_type.template_code` 指向平台 `print_templates.code`（`bo_code='person_document'`、`type_code=document_type_code`）；渲染取该模板**已发布版本**的 `html`/`css`，用 `print_renderer.render_template(html, data)` 填充，入库 `template_code` 记 `code@version` 作为签发快照（P1-K23）。模板文案/样式改动走平台模板的 draft→publish→version 流程，不发版；`certificate_templates.py` 只提供默认种子（system scope 首装写入）。
- 变量白名单：证明专用展示值（员工姓名、脱敏证件号、收入金额文案、用途标签、语言）以只读展示变量 `cert.*` 声明，由履约时 `payload_json` 供值；`derive_variables()` 增可选 `extra_fields` 入参（L0 增量，与 §5.2 的 `watermark_custom` 同批），`validate_template()` 白名单随之包含 `cert.*`。`document_no` 前缀仍取 `person_document_type.number_prefix`。

### 5.2 水印

- P1 对通用 `print_renderer.build_document()` 做一次增量：新增 `watermark_custom` 参数与平铺对角样式（`opacity≈0.08`）；原 `watermark` 枚举（`PREVIEW/DRAFT/REPRINT`）行为不变。
- 文案在渲染时由「姓名 · 签发日期 · 用途标签」派生（不落库、不读 DB 列）；水印层 `aria-hidden="true"`，不覆盖二维码与正文关键字段。
- 该改动属通用层（P05/L0），其他域后续可直接复用，不需要各自实现水印。

### 5.3 二维码

- 通用 `meta/core/document_qr.py::svg_for_url(url)` 用 `qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage)` 生成内联 `<svg>`（约 22mm 见方）；HCM 只传 URL。
- 下方附 `verify_code` 明文与 URL 文本（供无法扫码时手输）。
- URL 基址取控制参数 `document.verify.base_url`（缺失时拒绝出证：`500 SELF_VERIFY_BASE_URL_MISSING`，不生成不可核验的证明）；不再读取环境变量 `PUBLIC_BASE_URL`。
- `qrcode` 为新增纯 Python 依赖（无二进制），加入 `requirements.txt`。

### 5.4 电子章 / 电子签

签名端口落在通用层 `meta/services/document_seal.py`，HCM 只按 `document.seal.provider` 取用：

```python
class SealProvider(Protocol):
    def apply(self, html: bytes, *, document_no: str, issuer_org_id: int) -> bytes: ...

class NoneSealProvider:
    def apply(self, html: bytes, **_: Any) -> bytes: return html

def get_seal_provider(ds) -> SealProvider: ...  # 未知值按 none
```

- 默认 `none`：原样返回；配置 `document.seal.provider` 后可按租户开启。
- 不生成、不内置任何印章图片；接入电子签平台时由其回传盖章后的文件与回执，回执引用写入 `payload_json` 的 `sign_ref`（扩展字段，`schema_version` 升 2 时启用）。

---

## 6. 核验服务与公开端点

### 6.1 核验码

- 通用 `meta/core/document_verify_code.py`：字母表 `0123456789ABCDEFGHJKMNPQRSTVWXYZ`（32 字符），长度 16，`secrets.choice`，理论 80 bit；提供 `new_code()` / `normalize(code)`。
- 仅证明类文档生成；`verify_code` 与文档一一对应，撤销/过期不改码。
- 生成与校验是纯函数，可被其他域复用；`person_documents.verify_code` 只是该能力的 P1 存储落点。

### 6.2 公开端点契约

`GET /api/v1/public/documents/verify/<code>`（无登录、无 Cookie 依赖、`Cache-Control: no-store`）

调用链：`public_verify_bp` → `document_verification_service.verify(code)` → `IssuedDocumentRegistry.find_by_verify_code(code)`。注册表端口由 HCM 在装配期注入（P1 实现读 `person_documents`）；未装配时端点返回 `503 SELF_VERIFY_UNAVAILABLE`，不 import `self_service_*`。

| 场景 | HTTP | 响应体 |
|---|---|---|
| 未命中 | 404 | `{result: "not_found"}` |
| 命中且 `status='active'` 且未过期 | 200 | `{result: "valid", document_type, issue_date, issuer}` |
| `status='expired'` 或 `expiry_date < today` | 200 | `{result: "expired", document_type, issue_date, issuer}` |
| `status in ('revoked','draft')` | 200 | `{result: "invalid", document_type, issue_date, issuer}` |

- 白名单输出字段，禁止透传整行；`issuer` = 签发法人名称（`orgs.name`）。
- 限流：复用 `rate_limiter`，`check_rate_limit(ip, 'docverify')`；未命中时 `record_failed_attempt`，命中时 `record_successful_attempt`；被封禁返回 `429` + `Retry-After`。
- 审计：命中与未命中都调用 `pii_access_audit.write_audit(..., user_id=0, user_name='public', action='document_verify')`，记录 `verify_code_hash`（不存明文码）。
- Blueprint `public_verify_bp` 需在 `app_builder.py` 与 `meta/server.py` 两处注册（与既有 blueprint 注册方式一致）。

### 6.3 前端公开页

- `src/views/public/DocumentVerifyView.vue`，路由 `/verify/:code`，`meta: { public: true, layout: 'blank' }`（现有守卫据此放行）。
- 展示：结果徽标（有效/已过期/无效/未找到）、文档类型、签发日期、签发单位；**不展示**任何个人信息。
- 输入框支持手工输码复核；移动端优先排版。

---

## 7. API 契约

### 7.1 新增

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/api/v1/self/attachments` | 在职/离职员工上传证据扫描件；校验扩展名与 ≤10MB；`storage_key = self/{tenant}/{party_id}/{yyyymm}/{uuid}.{ext}`；返回 `{storage_key}` |
| `GET` | `/api/v1/self/qualifications` | 本人持有列表（`qualification_code`、`name`、`level`、`issue_date`、`expiry_date`、`status`、`days_to_expiry`），只读 |
| `GET` | `/api/v1/public/documents/verify/<code>` | §6.2 |

### 7.2 变更

- `GET /api/v1/self/catalog`：每项返回 `code` / `name` / `available` / `payload_schema`（白名单，剔除内部字段）；前端据此渲染表单与可用态，**不硬编码字段清单**（K20）。
- `POST /api/v1/self/requests`：`payload` 由「仅变更类」放宽到「变更类 + 证明类 + 资质续期」，校验规则见 §2.3。
- `GET /api/v1/self/requests/<id>`：返回 `payload`（白名单字段）、`result_ref`、`documents[]`（含 `verify_code`、`verify_url`、`document_no`）。
- `GET /api/v1/self/requests/<request_id>/documents/<document_id>/download`：沿用 P0 路径；补 `source_request_id` 强校验（§7.3）；`Content-Disposition` 文件名按 `document_type_code + document_no` 生成，不再硬编码 `employment-certificate`。

### 7.3 下载归属强校验（缺陷修复）

P0 已校验「申请属于本人 + 文档属于本人」，但未校验「文档属于该申请」——同一用户可用申请 A 的路径下载自己申请 B 的文档（不泄露他人数据，但破坏追溯与幂等）。P1 收口为：`document.source_request_id` 必须等于路径 `request_id`，且两者都属本人；不满足一律 `404`（不泄露存在性）。历史文档 `source_request_id` 为空时，退回 P0 的人员归属校验，并在响应中标记 `legacy=true`。

---

## 8. 权限与 PII

| 面 | 规则 |
|---|---|
| 自助读 | 一律按 `party_id` 过滤；不因角色放宽 |
| 公开核验 | 零 PII；输出字段白名单；限流 + 审计 |
| 收入金额 | 只在渲染内存中存在；不落库、不进日志、不进事件；P1 默认关闭 |
| 水印姓名 | 不落库：渲染时派生，仅存在于文件内容；详情接口不回显姓名 |
| 附件 | 上传即校验前缀归属；下载仍走受控流式返回（P0 方案，无签名 URL） |
| 审计 | 核验访问写 `pii_access_audit`；证明下载沿用 P0 审计路径 |

---

## 9. 对 P0 契约的增量修订与写入禁令

### 9.1 增量修订（仅此两条）

1. **P0-K5 细化**：业务事实写仍只走 `/api/v1/self/requests`；新增 `/api/v1/self/attachments` 仅承载二进制传输，不产生业务行、不发事件、不入审计业务表（仅记录上传日志）。
2. **P0-K3 细化**：`list_catalog` 去静默过滤——active 目录项一律返回（附 `available = handler 存在 && handler.is_available(...)`）；active 但无 handler 记 `ERROR` 日志并标记 `available=false`，提交该类目录项返回 `503 SELF_HANDLER_MISSING`（部署缺陷暴露，不静默消失）。

### 9.2 写入禁令

| 事实 | 唯一写入者 | 禁止 |
|---|---|---|
| `qualification_holdings` / `qualification_evidences`（自助续期来源） | `employee_self_service_service._fulfill_qualification_renewal` | 门户侧改 `verification_status='verified'`；覆盖旧行；删除证据 |
| `person_documents`（证明类） | `_fulfill_certificate` | 其他服务写 `verify_code` / `source_request_id`；重下载时改写 `template_code` / `issued_for_purpose` / 重新生成编号 |
| `person_document_type` | 元数据维护（YAML + seed） | 目录项、handler、前端另存前缀/有效期/模板；Python `DOC_TYPE_*` 常量 |
| `service_catalog_items.payload_schema` | 目录管理 | 前端硬编码字段清单；代码内 `payload_rules` 与本列并存 |
| 已签发文档注册表（P1 = `person_documents`） | HCM 适配器 `PersonDocumentRegistry`（只读 `find_by_verify_code`） | 通用层直查该表；其他域写 `verify_code` / 状态 |
| `self_service_request_payload` | `employee_self_service_service` | 通用 BO API 直写；用 `description` 存 payload；证明类写 `result_ref`（与 `source_request_id` 双写） |
| 状态字段 | `apply_state`（P0-K11） | 裸写 `SET status`（架构测试拦截） |
| 公开核验读取 | `public_verify_api`（只读） | 任何写操作、返回整行、缓存响应 |

分层：HCM 侧新增文件仍为 `self_service` 前缀（L1/D10/hcm），只允许 import L0/L1；通用侧新增文件以 `document_` 前缀落 P06/L0（`print_renderer` 属既有 P05/L0），`meta/core/document_qr.py` / `document_verify_code.py` 为纯函数；`public_verify_api` 只依赖 `meta/services` 与 `meta/core`，不得 import `self_service_*`。架构测试新增一条：通用层禁止反向依赖 HCM。

---

## 10. 分期与验收

| 阶段 | 内容 | 完成定义 |
|---|---|---|
| P1-0 通用层 | `document_verify_code` / `document_qr` / `payload_schema` / `print_renderer.watermark_custom` / `document_verification_service` + `IssuedDocumentRegistry` 端口 / `document_seal` | 通用单测全绿（码生成与归一化、二维码 SVG、schema 校验、水印 HTML、端口未装配 503）；不 import 任何 HCM 模块 |
| P1-1 数据与契约 | `person_document_type` 对象 + 3 行类型 seed；`self_service_request_payload` 对象；`service_catalog_items.payload_schema`；`person_documents` 4 列；handler 收窄为「绑定 + 可用性」；v486 迁移 | `sync_schema --check` 通过；三层闭合（目录↔handler↔类型）与 schema 单源测试全绿；`grep` 无 `DOC_TYPE_*` 常量 |
| P1-2 证明开具（首个消费者） | 在职/离职证明 schema 与履约、离职上下文、编号/有效期/模板全部取注册表、**调用通用渲染/水印/二维码**、下载归属校验 | 在职与离职两条 E2E 通过；重复履约幂等（`source_request_id`）；`result_ref` 为 NULL；HCM 侧无渲染实现 |
| P1-3 资质续期 | 开闸 `HR_QUALIFICATION_RENEWAL`、续期履约、`GET /self/qualifications`、前端续期入口 | 续期后新持有行 + 证据落库，旧行不变；`result_ref` 单写；资质模块可核验 |
| P1-4 公开核验 | 通用 blueprint + 核验页、HCM 注册表适配器装配、限流与审计、`document.verify.base_url` | 未登录可核验；三态映射与零 PII 断言通过；未装配适配器时 503；基址缺失拒绝出证 |
| P1-5 收入证明（链路） | `IncomeStatementProvider` 端口 + `NoneIncomeProvider` + 目录可用性 fail-closed | provider=`none` 时目录 `available=false`、提交 422；接入 provider 后无需改链路（另立迭代验证） |

**闸门**

- G1：`document.verify.base_url` 已配置（控制参数），否则不允许开启公开核验。
- G2：`person_documents` 存量行 `verify_code` 全为空且不影响既有下载。
- G3：收入证明上线前必须完成薪资数据合规评审（PII/薪酬口径），未通过则维持 `none`。
- G4：通用层（`document_*` / `meta/core/document_*`）不得 import `self_service_*`，由架构测试守住。
- G5：`payload_schema` 单源——后端校验与 `/self/catalog` 下发取同一条记录，前端无字段清单常量。
- G6：SSOT 断言——证明类 `result_ref IS NULL`、`source_request_id` 唯一、`person_documents` 无 `watermark_text` 列。

---

## 11. 测试矩阵

| # | 类型 | 用例 |
|---|---|---|
| 1 | 契约 | 三层闭合：4 个 active `HR_*` 目录项 ↔ handler ↔ active `person_document_type`；`number_prefix` 唯一 |
| 2 | 契约 | `self_service_request_payloads` 由 YAML 生成，`request_line_id` 唯一 |
| 3 | 契约 | `person_document_type` 由 YAML 生成；3 行 seed 可幂等重放；`number_prefix` 唯一索引生效 |
| 4 | 元数据 | 修改类型 `validity_months` / `number_prefix` 后新出证生效，已出证文档不变；全局 `grep` 无 `DOC_TYPE_*` 常量 |
| 5 | 元数据 | `payload_schema` 是唯一表单声明：改 schema 后 422 规则与 `/self/catalog` 响应同步变化 |
| 6 | 提交 | 在职证明：缺 `purpose` → 422；`language=fr` → 422；`other` 缺 `purpose_note` → 422 |
| 7 | 提交 | payload 规范化落库，未知字段被丢弃；一行一 payload |
| 8 | 提交 | `evidence_ref` 前缀非本人 → 422；`holding_id` 非本人 → 403 |
| 9 | 提交 | `period_end < period_start` / 跨度 > 12 个月 / 晚于当月 → 422（handler 层，非 schema 层） |
| 10 | 目录 | active 目录项无 handler：`/self/catalog` 返回 `available=false`（不消失）并记 ERROR；提交返回 503 |
| 11 | 离职 | 在职员工提交 `HR_EXIT_CERT` → 422 |
| 12 | 离职 | `terminated` 员工只能提交 `HR_EXIT_CERT`，其他目录 → 422 |
| 13 | 离职 | 超出 `window_days` → 422；`window_days=0` 时全拒 |
| 14 | 资质 | `issue_date` 早于原值 / 重复 `(holder, code, issue_date)` → 422 |
| 15 | 资质 | 履约新增持有行（unverified/pending/self_report）+ 证据；旧行字段不变 |
| 16 | 资质 | 审批通过同事务履约；重复履约不产生第二行（`result_ref` 幂等且非空） |
| 17 | 证明 | 履约写 4 列；`verify_code` 与 `source_request_id` 唯一约束生效 |
| 18 | 证明 | 证明类 `result_ref IS NULL`（不双写）；同申请重复履约返回既有文档 |
| 19 | 证明 | 编号 `<PREFIX>-<request_no>`；二次下载内容与首次一致（不重渲染） |
| 20 | 证明 | `PRAGMA table_info(person_documents)` 无 `watermark_text` 列；水印只出现在制品 HTML |
| 21 | 收入 | `provider=none`：目录 `available=false` + 提交 422；`fetch()` 返回 `None` → 422 |
| 22 | 核验 | 未知码 404 且计失败；valid/expired/invalid 三态映射正确 |
| 23 | 核验 | 响应体字段白名单断言（无 name/employee_no/金额/内容） |
| 24 | 核验 | 连续未命中触发 IP 封锁 429；命中后计数清零 |
| 25 | 核验 | 命中与未命中均写 `pii_access_audit`，仅存码哈希 |
| 26 | 核验 | 未配置 `document.verify.base_url` → 拒绝出证 500（不产不可核验文件） |
| 27 | 下载 | `source_request_id` 不属于本人或申请未完成 → 404 |
| 28 | 前端 | `/verify/:code` 未登录可访问（`meta.public`）；证明表单按 `payload_schema` 渲染（无字段常量） |
| 29 | 架构 | 无新增裸写 `SET status`；`self_service` 前缀依赖合规；L1 只依赖 L0/L1；通用层不 import HCM |
| 30 | 通用 | `document_verify_code` 字符集/长度/归一化（大小写、易混字符）；冲突重试有上限；`document_qr` 产出合法 `<svg>` 无外链；未装配注册表 → 503 |

执行入口：`python d:\filework\test.py --file <相对路径>`（禁 pytest，L1）。

---

## 12. 决策记录（默认决议，待 PM 确认）

| # | 问题 | 决议 | 理由 / 备选 |
|---|---|---|---|
| Q1 | 收入证明金额来源 | 走 `IncomeStatementProvider` 端口，P1 仅 `none`，目录项 `available=false`（仍展示） | HCM 无薪资表，手工台账会造第二份薪资真源；备选「HR 审批时填写金额」已否决 |
| Q2 | 是否服务端产 PDF | P1 产自包含 HTML + A4 打印样式；PDF 制品切换转 P2 | `print_renderer.render_pdf`（Chromium）已存在，但 Playwright 仅在 `requirements-dev`、生产需额外 Chromium 运行时，且 P0 存量证明为 HTML；备选「P1 直接切 PDF」会同时改依赖、存储与下载契约 |
| Q3 | 水印文案 | 姓名 + 签发日期 + 用途标签，**渲染时派生、不落库** | P0 规格 Q3 要求的三要素；不落 `watermark_text` 避免姓名副本（K23），制品 HTML 即内容快照 |
| Q4 | 电子章 | 只定义 `SealProvider` 端口，默认 `none`，不生成印章图形 | 合同章/公章受法律约束，未接入电子签前不得预置 |
| Q5 | 离职证明窗口 | `hcm.exit_cert.window_days` 默认 365，可配，`0` 关闭 | 离职后仍有证明需求，但无限期开放会扩大数据面 |
| Q6 | 续期后是否自动核验通过 | 否。门户只产 `unverified/pending`，资质模块 HR 核验后置 `verified` | 审批是流程动作，核验是事实认定，二者不可互相替代 |
| Q7 | 是否新建通用 `issued_documents` 注册表 | P1 不新建：以 `person_documents` 作为注册表实现，经 `IssuedDocumentRegistry` 端口对外；出现第二个领域核验需求时再抽表迁移 | 新建表需迁移 P0 存量证明、引入双写与跨域表访问；端口已能隔离依赖，P2 抽表不改调用方 |
| Q8 | 证明模板是否入 DB | **P1 即入 DB**：模板存 `print_templates`，复用 `print_template_service`（净化/校验/版本/发布）+ `render_template()`；`certificate_templates.py` 仅默认种子 | 对标：Oracle BI Publisher、Workday Docs、ServiceNow Document Templates 的模板均在租户内可配置并带 draft/published 版本；代码内模板会让「改抬头 / 加一行字段」都要发版。不另造模板表即守住单轨（2026-12-12 口径修订，撤销「P1 代码内静态模板」） |
| Q9 | 表单字段与校验规则存哪 | 存目录项 `service_catalog_items.payload_schema`（JSON），后端 `payload_schema.validate` 与 `/self/catalog` 同源；handler 只留跨字段/查库规则 | 备选「Python `FieldRule`」会让前端再写一份字段清单，形成两处真源；备选「前端硬编码」在加类型时必须发前端版本 |
| Q10 | 文档类型如何注册 | 新建元数据对象 `person_document_type`（前缀/有效期/模板/分类/用途开关），`document_type_code` 保持字符串 + `value_help` loose 引用 | 备选 `enum_value.metadata`：无约束 JSON、不可索引、无 UI、无法校验，会把类型结构降级为自由文本；备选 Python 常量已被 P0 证明会产生多副本 |
| Q11 | `watermark_text` 是否落库 | 不落库；渲染时派生，制品 HTML 即快照；v1.1 列设计撤销 | 该列只写不读（P1 无重渲染），且保存姓名副本；如未来需要重渲染，应改为按 `source_request_id` 重取人员主数据并留审计 |
| Q12 | 自助端列表/详情是否元数据驱动 | **是**：后端 `/self/*` 返回 `list_columns`（列 code/label/width/format/枚举）与 `detail_facets`（区块、字段组、只读态），前端据描述渲染；P1 先覆盖申请列表与申请详情，档案页与福利页同批迁移 | 现状仅「表单」由 `payload_schema` 驱动，列表/详情/档案/福利为手写列（2026-12-12 盘点）；新增服务（考勤/假期自助）否则必须发版前端。备选「维持手写」在服务数增长后线性膨胀 |

---

## 13. 回滚

| 变更 | 回滚方式 |
|---|---|
| 目录项开闸 | v486 `downgrade`：续期项退回 `inactive`，删除两个新目录项（既有申请保留，详情页显示历史） |
| 类型注册表 | 3 行类型置 `inactive`（已出证文档的 `document_type_code` 是快照，不受影响）；回退前确认无 active 目录项引用 |
| 公开核验 | 移除 blueprint 注册（两处）；前端路由下线；已发证明的核验码保留，恢复后继续可用 |
| 证明渲染 | `hcm.cert_render.mode=legacy` 回落 P0 纯 HTML（无水印/二维码，仅限故障期） |
| 收入证明 | provider 置 `none` 即目录项 `available=false`（仍展示）、提交 422，无需回滚数据 |

---

## 14. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.0 | 2026-12-10 | 首版：P1 三项能力细化；定义 payload 载体、handler 规格扩展、水印/二维码/核验契约、离职上下文、收入 provider 边界、测试矩阵与 6 项决策 |
| v1.1 | 2026-12-10 | 增补 Workday / Oracle Fusion HCM / SAP SuccessFactors / ServiceNow HRSD 对标；明确「通用文档能力（P05/P06，L0）+ HCM 适配（D10/L1）」分层；新增 P1-K15~K18、Q7 注册表收敛、Q8 模板存放；复用既有打印平台（修正 Q2 表述） |
| v1.2 | 2026-12-10 | 增加 SSOT（§1.4）与元数据驱动（§1.5）审查：新增 P1-K19~K23；新建 `person_document_type` 与 `payload_schema`，撤销 `CertificateSpec`/`FieldRule`/`DOC_TYPE_*` 与 `watermark_text` 列；`result_ref`/`source_request_id` 单写；配置改 `document.*` 并撤 `PUBLIC_BASE_URL`；`list_catalog` 去静默过滤；Q9–Q11 |
| v1.3 | 2026-12-12 | 头部产品复核后修订两处：**Q8 改为模板入 DB**（复用 `print_template_service` 存储/校验/版本 + `render_template()`，`certificate_templates.py` 降为默认种子，K18 同步改写，`derive_variables` 增 `extra_fields` 承接 `cert.*` 只读变量）；新增 **Q12 自助列表/详情元数据驱动**（后端 `list_columns`/`detail_facets`），§1.5 增对应行。Q7/Q9/Q10/Q11 维持原决议 |