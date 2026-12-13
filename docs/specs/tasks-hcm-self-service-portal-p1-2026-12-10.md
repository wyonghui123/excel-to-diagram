# 任务分解 — HCM 员工自助门户 P1

> 上游规格：[spec-hcm-self-service-portal-p1-2026-12-10.md](./spec-hcm-self-service-portal-p1-2026-12-10.md) v1.2
> 前置规格：[spec-hcm-self-service-portal-2026-12-09.md](./spec-hcm-self-service-portal-2026-12-09.md)（P0，已落地）
> 状态：**Q7–Q12 已确认（2026-12-12：Q8 改模板入 DB、Q12 新增自助列表/详情元数据驱动）；T1–T12 可开工，T13（`a45312cf`）/ T14（`8a62ea6a`）已交付**；本文只做任务拆分，不含实现。

## 0. 执行契约（每个任务都适用）

1. 测试唯一入口：`python d:\filework\test.py --file <相对路径>`（cwd `d:\filework`，L1）；禁止直接 pytest。
2. 事务内不写自研 SQL 做业务读写，一律经 BO/通用服务；状态只经 `apply_state`（P0-K11）。
3. 通用层（`document_*` / `meta/core/document_*`）不得 import `self_service_*` 或任何 HCM 模块（P1-K15）。
4. 元数据是唯一落点：类型属性进 `person_document_type`、表单进 `payload_schema`、配置进 `control_parameter_defs`；**禁止** `DOC_TYPE_*` 常量、前端字段清单、代码默认值副本（P1-K19/K20/K22）。
5. 申请↔产物单写：证明类只写 `person_documents.source_request_id`，`result_ref` 必须为 NULL；资质续期只写 `result_ref`（P1-K21）。
6. 快照只写一次：`document_no` / `expiry_date` / `template_code` / `issued_for_purpose` / `verify_code` 写入后不重算、不回写；不新增 `watermark_text`（P1-K23）。

每个任务「完成」的通用定义：目标单测/契约测试通过 + 本条涉及的 SSOT/元数据断言通过 + 无新增裸写状态 + 分层基线未破坏。

## 1. 依赖与闸门

| 项 | 内容 | 不满足时 |
|---|---|---|
| Q7 | P1 不新建 `issued_documents`，`person_documents` 即注册表实现 | 需重做 §3/§6 设计，本批任务作废 |
| Q9 | 表单契约存 `service_catalog_items.payload_schema` | 回退方案：Python `FieldRule`，但需放弃前端同源渲染 |
| Q10 | 文档类型用新建元数据对象 `person_document_type` | 回退方案需重新评估（`enum_value.metadata` 无法承载前缀/有效期/模板） |
| Q11 | 水印文案不落库 | 回退需恢复 `watermark_text` 列并纳入 PII 治理 |
| Q8 | 证明模板入 DB：`print_templates` + `print_template_service`（`bo_code='person_document'`、`type_code=document_type_code`） | 回退方案为代码内静态模板，但需放弃租户内改模板与版本快照（不推荐） |
| Q12 | 自助列表/详情由后端 `list_columns` / `detail_facets` 驱动 | 回退方案为前端手写列，新增服务需发前端版本 |
| G1 | `document.verify.base_url` 已配置 | 关闭公开核验，仅出证不带二维码（降级） |
| G3 | 收入证明合规评审通过 | `hcm.income_cert.provider` 维持 `none`，T12 只交付端口 |
| G6 | SSOT 断言可自动化（唯一索引 + 列存在性） | 需补测试基建后再开工 |

## 2. 任务

### T1 元数据对象 `person_document_type`

- 新增 `meta/schemas/person_document_type.yaml`：字段 `code / name / category / number_prefix / validity_months / template_code / is_self_service / status`；`code` 业务键；`number_prefix` 唯一索引；`category` 与 `status` 内联枚举。
- 生成 DDL（`sync_schema --generate` → `gen_tenant_tables.py` → `--check --against snapshot`）。
- 验收：YAML 生成表结构；`number_prefix` 唯一索引存在；`is_self_service=false` 可被校验拒绝引用。
- SSOT/元数据校验点：类型属性只在此对象，全仓 `grep` 无 `DOC_TYPE_*`；`enum_value.metadata` 未被用作类型载体。

### T2 v486 迁移：目录项 schema、字段声明、枚举与参数

- `service_catalog_item.yaml` 增 `payload_schema`（`type: json`，`ui.visible: false`，`semantics.hint` 说明前后端同源）。
- `person_document.yaml` 增 4 列及 `semantics` / `ui` / `value_help`（§3.1），建 `uk_person_document_verify_code`、`uidx_person_document_source_request`。
- v486 seed：3 行 `person_document_types`；4 个目录项 `payload_schema`；`HR_INCOME_CERT` / `HR_EXIT_CERT`；续期项置 active；`enum_type cert_purpose` + 6 值；5 个控制参数（§2.4，含 `document` 加入 `domain` 枚举）。
- 验收：迁移可重复执行（幂等）；`downgrade` 可按 §3.4 回退；`sync_schema --check` 通过。
- SSOT/元数据校验点：4 列均有语义声明（无「只在迁移里加列」）；参数默认值只存在于 `control_parameter_defs`；`PUBLIC_BASE_URL` 全仓移除。

### T3 通用 L0 原语

- `meta/core/document_verify_code.py`：Crockford Base32、16 位、`new_code()` / `normalize()`、排除易混字符。
- `meta/core/document_qr.py`：`svg_for_url(url)`，内联 SVG 无外链。
- `meta/core/payload_schema.py`：`validate(payload, schema)`，支持 `type/required/enum/enum_type/max_length/pattern/required_when/default`，未知字段丢弃，返回规范化 payload。
- `meta/services/print_renderer.py`：新增 `watermark_custom` + 平铺对角样式，原 `watermark` 枚举行为不变。
- `meta/services/document_seal.py`：`SealProvider` 协议 + `NoneSealProvider` + `get_seal_provider(ds)`。
- 验收：通用单测全绿；`qrcode` 入 `requirements.txt`；通用层 import 图不含 HCM。
- SSOT/元数据校验点：原语不内嵌任何 HCM 字段名（`purpose` / `employee` 等）。

### T4 通用核验服务、端口与公开 API

- `meta/services/document_verification_service.py`：`verify(ds, code) -> VerifyResult`；未装配注册表 → 503；三态 `valid / expired / invalid`。
- `IssuedDocumentRegistry` 端口（`find_by_verify_code`），只暴露白名单字段。
- `meta/api/public_verify_api.py`：`GET /api/v1/public/documents/verify/<code>`，零 PII，限流复用 `rate_limiter`，命中/未命中写 `pii_access_audit`（仅码哈希）。
- 验收：未装配 503；响应字段白名单断言；连续未命中 429。
- SSOT/元数据校验点：通用层不直查 `person_documents`；不新建核验码表。

### T5 handler 收窄、三层闭合与目录去静默过滤

- `self_service_handlers.py`：删除 `CertificateSpec` / `FieldRule` / `DOC_TYPE_*` / `_render_certificate_html`；`HandlerSpec` 只留 `catalog_code / change_targets / document_type_code / is_available`。
- 新增 `person_document_type_registry.py`：一次性装载 + `get_document_type()`，未注册/inactive 抛错。
- `employee_self_service_service.list_catalog()`：去 `if code in HANDLERS` 过滤；返回 `available`；无 handler 记 ERROR。
- `submit_request()`：无 handler → `503 SELF_HANDLER_MISSING`。
- 验收：三层闭合契约测试；active 无 handler 不被隐藏。
- SSOT/元数据校验点：目录 `status` 是唯一开闸事实；handler 不再是隐式过滤器。

### T6 提交链路接入表单 schema

- 提交路径改用 `payload_schema.validate(raw, catalog.payload_schema)`；未知字段丢弃、默认值补齐、键排序后写 `self_service_request_payload`。
- handler 只跑领域规则（期间跨度、日期先后、归属、重复持有）。
- `GET /self/catalog` 返回 `payload_schema` 白名单。
- 验收：schema 改一条 → 422 规则与下发表单同步变化（同一条记录）。
- SSOT/元数据校验点：无前端字段常量、无 Python `payload_rules`。

### T7 离职上下文与目录准入

- `resolve_self_context(..., allow_terminated=True)`；`SelfContext.employment_status`；`assert_catalog_allowed()`。
- 窗口期读 `hcm.exit_cert.window_days`（`read_bounded_int_param`，默认 365）。
- 验收：在职/离职双向拦截；超窗口 422；`0` 全拒。
- SSOT/元数据校验点：窗口阈值只来自控制参数，代码无 365 字面量副本。

### T8 证明履约 `_fulfill_certificate`

- 分发按 `handler.document_type_code` 非空；类型属性全取注册表（前缀/有效期/模板/名称）。
- 水印渲染时派生；`build_document(..., watermark_custom=...)`；二维码内联；存 HTML。
- 写库 4 列；`result_ref` 保持 NULL；幂等查 `source_request_id`。
- 验收：T11 用例 17–20 通过；二次下载字节一致；无 `watermark_text` 列。
- SSOT/元数据校验点：HCM 内无 `<!doctype html>`、无编号前缀分支、无第二处 `validity`。

### T9 资质续期履约与读取面

- `_fulfill_qualification_renewal` 按 §4.5；`result_ref` 单写；旧持有行不改。
- `GET /self/qualifications` 只读投影。
- 验收：续期后新增持有行 + 证据；重复履约幂等；`result_ref` 非空且唯一关联。
- SSOT/元数据校验点：`payload_json` 是申请意图唯一真源，不写 `description`。

### T10 下载归属强校验与文件响应

- `document_for_download`：校验 `source_request_id` 属本人、申请已完成、文档属本人；否则 404。
- 响应头 `Content-Type: text/html`、`Content-Disposition` 文件名取类型 `name`。
- 验收：跨申请/他人文档 404；重复下载不重渲染。
- SSOT/元数据校验点：下载不改写快照列。

### T11 前端（schema 渲染 / 核验页 / 续期入口）

- 证明表单按 `/self/catalog` 的 `payload_schema` 渲染，不写字段常量；`other` 联动 `purpose_note`。
- `/verify/:code` 公开页：三态展示 + 白名单字段；不请求受保护 API。
- 续期入口与持有列表。
- 验收：切换 schema 无需改前端；未登录可访问核验页。
- SSOT/元数据校验点：前端无 `EC` / `INC` / `EXIT` 前缀、无有效期数字。

### T12 收入端口、测试收口与索引

- `IncomeStatementProvider` + `NoneIncomeProvider`；目录可用性 fail-closed。
- 跑通 §11 全部 30 条；更新 `docs/specs/INDEX.md`（pre-commit 钩子重生成）。
- 验收：provider=`none` 时目录 `available=false`、提交 422；金额不进 payload/文档/事件。
- SSOT/元数据校验点：不新增薪资表；金额不落库。

### T13 证明模板入库接线（Q8 / K18）

- `certificate_templates.py` 降为**默认种子**：首装写 `print_templates`（`bo_code='person_document'`、`type_code=person_document_type.code`）draft → publish，`template_code` 指向模板 code。
- 平台增量：`derive_variables(bo_code, field_set, extra_fields=...)` 承接 `cert.*` 只读展示变量（姓名/脱敏证件号/收入文案/用途标签/语言），`validate_template()` 白名单同步；与 §5.2 `watermark_custom` 同批落 L0。
- `_fulfill_certificate` 取已发布版本的 `html`/`css` + `render_template()` 渲染，`person_documents.template_code` 记 `code@version` 快照。
- 验收：改 draft 不影响已出证；发布新版本后新出证用新版本且快照可追溯；模板缺失/未发布 → `SELF_TEMPLATE_MISSING`（fail-closed）。
- SSOT/元数据校验点：无 `if document_type_code == ...` 模板分派；模板文案不落代码常量。
- 交付（`a45312cf`）：`person_document.yaml` 增 `print_templates` + `cert.*` 变量；`print_capability` / `print_template_service` 承载存储与发布；`print_renderer` 渲染已发布版本；`certificate_templates.py` 降为默认种子。

### T14 自助列表/详情元数据驱动（Q12）

- 后端：`/self/requests`、`/self/requests/<id>`、`/self/profile`、`/self/benefits/enrollments` 响应增 `list_columns`（code/label/width/format/enum）与 `detail_facets`（区块 → 字段组），由对象 YAML 的 `ui_view_config.list/detail` 派生。
- 前端：`RequestsView` / `RequestDetailView` / `ProfileView` / `BenefitsView` 改为按描述渲染，删除硬编码列；枚举标签复用 `enum` 文案。
- 验收：新增/调整一列只改 YAML 即生效；四页无 `el-table-column prop="..."` 字面常量；既有 11 条自助服务用例不回归。
- SSOT/元数据校验点：列清单不出现第二份真源（无前端列数组、无 Python 列常量）。
- 交付（`8a62ea6a`）：`meta/services/view_meta.py` 从 `ui_view_config` 派生 `list_columns` / `detail_facets`；`DescriptorTable.vue` / `DescriptorFacets.vue` + `src/utils/viewDescriptor.js` 按描述渲染；派生值（`days_to_expiry` / `current_value`）走插槽不进 YAML 列。冒烟（演练账号 `rh_hcm_01` + 一条真实申请）：申请列表表头 = 请求编号/请求标题/优先级/状态/创建时间/操作；详情页分区 = 申请信息（请求编号/请求标题/状态/优先级/需求日期/关闭时间/请求说明）+ 申请明细（行号/目录项/行描述/行状态），三张子表 = 变更（对象/动作/字段/申请值/应用状态）、任务（任务/状态/创建时间/完成时间）、文书（编号/签发日期/到期日期/状态/操作），全部来自后端描述；档案页 facet 11 项 + 四张表均来自描述；福利页两张表同理；无控制台错误（仅空态文案）。

## 3. 建议顺序

`T1 → T2 → T3 → T4 → T5 → T6 → T7 → T8 → T9 → T10 → T11 → T12 → T13 → T14`

- T3/T4 与 T1/T2 可并行（互不依赖，仅共享 §0 契约）。
- T8 依赖 T1/T3/T5；T11 依赖 T6；T12 最后收口。
- **T13 依赖 T8（履约渲染点）与平台 `derive_variables` 增量；T14 与 T13 无文件交集，可并行**。

## 4. 明确不做

- 不新建 `issued_documents`（Q7）。
- 不再新增模板管理后台 / 在线编辑器（Q8 改为复用既有打印模板平台，只做种子与接线）。
- 不切 PDF 制品（Q2）；不接真实电子签/电子章（Q4）。
- 不做 `manual` 收入来源实现、不建薪资表（Q1/K13）。
- 不改 `qualification_holdings` / `service_requests` / `service_request_lines` 表结构（§3.3）。