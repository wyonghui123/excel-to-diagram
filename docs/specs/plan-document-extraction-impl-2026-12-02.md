# 平台级文档抽取 / OCR 实现方案与任务分解

> 版本：v1.1 ｜ 日期：2026-12-02 ｜ 状态：已实现（M0~M6 完成；迁移号同步为 v430）
> 上游 Spec：[spec-platform-document-extraction-2026-12-02.md](./spec-platform-document-extraction-2026-12-02.md)（v1.3；本方案同步 13 项修正：SSOT 10 项 + 元数据合规 3 项）
> 前置已落地：`attachments` / `attachment_links`（v269）、`vendor_invoice`（v253 / v259）
> 证据等级沿用 Spec：`C` 仓内代码已核实 ｜ `S`/`F`/`DV`/`R`/`K`/`Y`/`A` 外部对标 ｜ `D` 本方案决策
> 约束：**P1 不新增菜单、不改既有表结构、不动 `doc_flow` / `match_status`、只生成 `vendor_invoice` 草稿。**

---

## 0. 结论先行

1. **SSOT 审视结论**：Spec v1.0 的方向成立，但有 **10 处会产生"双真源"或与代码事实冲突**，必须先裁决再动手（§3）。其中 3 处属于"照 Spec 写会直接跑不通"：
   - 上传服务把 `xml` 列入 `BLOCKED_EXTENSIONS`，通道①与 zip 内 XML 全部被拦；
   - 供应商/组织税号在 `party.tax_no` **不存在**，唯一真源是 `party_tax_registrations.registration_number`；
   - 红字票若直接 `BO.create` 生成 `credit_memo` 草稿，`reversal_of_invoice_id` 与行级 `invoice_line_id` 无法建立，红字边写不出来。
2. **实现形态**：新增 `meta/services/document_extraction/` 包（解析器纯函数 + 队列 + 草稿服务），新增 `meta/api/extraction_api.py` 与 2 个 YAML + `v430` 迁移（`v429` 已被 `sales_order_approval` 占用）；上传钩子只加 1 处（commit 之后、return 之前），worker 只在两个进程入口启动。
3. **关键边界**：AP 占用唯一认 `draft_target_id`；`used_by_*` 只服务非 AP 域（报销），P1 不写；抽取 YAML 声明 `tenancy: tenant`，由生成器自动追加 `tenant_id INTEGER NOT NULL DEFAULT 1`（与 `attachments` 实际 DDL 一致，见 C-04），租户过滤由 `tenant_condition()` 按列存在与否生效，授权仍回到附件链接目标。
4. **里程碑**：M0 契约冻结 → (M1 解析 ∥ M2 队列与 API) → M3 发票池与门禁 → M4 草稿映射 → M5 前端 → M6 验收。M0 不完成，其余全部阻塞。

---

## 1. 现行代码落点核实（C）

| # | 事实 | 位置 | 对方案的约束 |
|---|---|---|---|
| C-01 | 上传扩展名黑名单含 `xml`；MIME 黑名单含 `text/xml`、`application/xml` | [attachment_service.py](file:///d:/filework/excel-to-diagram/meta/services/attachment_service.py#L56-L80) | 必须做 **category 感知的允许例外**，否则通道①不可用 |
| C-02 | `_assert_extension(file_name)` 无 category 参数；`_guess_mime`、`_assert_magic` 与之串行 | [attachment_service.py](file:///d:/filework/excel-to-diagram/meta/services/attachment_service.py#L298-L330) | 三个函数同批改签名，避免只放行一处仍被后置校验拦下 |
| C-03 | `upload_and_link` 事务外落盘、事务内 insert，commit 后返回 | [attachment_service.py](file:///d:/filework/excel-to-diagram/meta/services/attachment_service.py#L439-L544) | 自动排队钩子放在 **commit 之后、return 之前**；`try/except` 吞异常 |
| C-04 | `attachments` / `attachment_links` 生成 DDL 末尾均为 `tenant_id INTEGER NOT NULL DEFAULT 1`（由 YAML `tenancy: tenant` 自动追加） | [generated_schema.sql](file:///d:/filework/excel-to-diagram/meta/schemas/generated_schema.sql#L155-L193) | 抽取 YAML 必须声明 `tenancy: tenant`，`tenant_id` 由生成器追加、唯一索引自动补前导列；租户/权限口径仍复用"附件 → active link → 目标对象"，不新增独立授权 |
| C-05 | 数据库 tenancy 由 `current_tenant_id()` + `tenant_condition()` 按列存在与否生效 | [attachment_service.py](file:///d:/filework/excel-to-diagram/meta/services/attachment_service.py#L130-L162) | 抽取查询不写死租户条件，避免与附件口径分叉 |
| C-06 | 供应商税号链路：`party_tax_registrations.registration_number` → `parties` → 关系 → `vendor_accounts` | [party_tax_registration.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/party_tax_registration.yaml) | 税号解析唯一入口 `resolvers.resolve_tax_registration()` |
| C-07 | `normalize_supplier_invoice_no` 是公共函数，可复用 | [vendor_invoice_match_service.py](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L435) | `identity.py` 直接 import，禁止另写归一化 |
| C-08 | `find_duplicate` 只查 `status IN ('submitted','posted')`，**不含 draft** | [vendor_invoice_match_service.py](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L1444) | 池级/建草稿前查重必须**另查草稿**，否则可重复建草稿 |
| C-09 | `create_red_document` 从原票复制生成 **posted** 红字，要求原票行有 `invoice_line_id` | [vendor_invoice_match_service.py](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L2730) | 不能用于抽取草稿；P1 红字**不建草稿**（§3 第 7 条） |
| C-10 | `DataSource.transaction()` 无 write_queue 时执行 `BEGIN IMMEDIATE`，支持嵌套 | [datasource.py](file:///d:/filework/excel-to-diagram/meta/core/datasource.py)、[sql_adapters.py](file:///d:/filework/excel-to-diagram/meta/core/sql_adapters.py) | 队列认领与"建草稿 + 回写 `draft_target_id`"都靠它做原子性 |
| C-11 | `bo.create` 在调用方已处于事务时不重复包裹；`bo_api.create` 在事务外先取号 | [bo_framework.py](file:///d:/filework/excel-to-diagram/meta/core/bo_framework.py)、[bo_api.py](file:///d:/filework/excel-to-diagram/meta/api/bo_api.py) | 草稿服务必须**先 `DocumentNumberService.allocate_for`，再进事务 `bo.create`**，否则号段被事务回滚 |
| C-12 | 单据类型码：`VENDOR_INVOICE`（默认，direction=1）、`VENDOR_CREDIT_MEMO`、`VENDOR_DEBIT_MEMO`、`VENDOR_INVOICE_CANCEL` | [v253__vendor_invoice_type_seed.py](file:///d:/filework/excel-to-diagram/meta/migrations/v253__vendor_invoice_type_seed.py#L45-L97) | 类型映射常量只允许这 4 个码；P1 只写前两个 |
| C-13 | `vendor_invoice` 的 `supplier_invoice_no` 可空；`document_category` / `direction` 需显式写入 | [vendor_invoice.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/vendor_invoice.yaml) | 草稿 payload 必须显式带 `document_type_id`，由类型行派生 category/direction，**不重复存推断结果** |
| C-14 | 行表金额列名为 `net_amount` / `tax_amount` / `gross_amount`，必填含 `price_includes_tax`、`allocated_charge_amount` | [vendor_invoice_line.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/vendor_invoice_line.yaml) | 映射表按真实列名，不按 Spec 的 `line_*` 命名 |
| C-15 | 迁移目录自动扫描；实施时 v429 已被 `sales_order_approval` 占用 | [migration_registry.py](file:///d:/filework/excel-to-diagram/meta/tools/migration_registry.py) | 新迁移落为 `v430__document_extraction.py` |
| C-16 | Boostrap 写入型迁移的 DDL 与 `generated_schema.sql` **逐字一致** | [v269__platform_attachment.py](file:///d:/filework/excel-to-diagram/meta/migrations/v269__platform_attachment.py#L17-L39) | 先改 YAML → `--generate` → 从产物复制 DDL 到迁移 |
| C-17 | 前端附件分区行操作在表格右侧列；服务层为 `src/services/attachmentService.js` | [AttachmentSection.vue](file:///d:/filework/excel-to-diagram/src/components/common/ObjectPage/AttachmentSection.vue#L106-L121)、[attachmentService.js](file:///d:/filework/excel-to-diagram/src/services/attachmentService.js#L17) | 新增"识别结果"入口 + `src/services/extractionService.js`，不改附件服务签名 |
| C-18 | 测试环境开关统一收口 `env_flags.py` | [env_flags.py](file:///d:/filework/excel-to-diagram/meta/tests/shared/env_flags.py) | 新增 `EXTRACTION_WORKER_ENABLED=0`、`EXTRACTION_OCR_ENABLED=0` |
| C-19 | 仓内**无**异步 job 基础设施（`spec-unified-async-job` 未实现） | Spec §1.4 | 队列必须自带，禁止依赖未落地设施 |
| C-20 | 扫描 PDF 无文本层时需要**栅格化**才能 OCR；`pdfplumber` 不提供渲染 | 依赖事实 | 新增 `pypdfium2`；PDF 文本层探测失败 → 渲染 → OCR |

---

## 2. SSOT 审视矩阵

> 判据：一个事实只允许一个写入方、一个读取入口；派生值不落库或只落一处。

| # | 事实 | 唯一真源 | 唯一写入方 | 读取方 | 冲突/重复风险 | 强制手段 |
|---|---|---|---|---|---|---|
| S-01 | 文件内容指纹 | `attachments.sha256` | 上传服务（一次性、不可变） | 抽取入队时**快照**到 `attachment_sha256` | worker 重新计算导致与附件不一致 | 抽取只读快照，禁止在子进程重算 |
| S-02 | 抽取任务状态 | `attachment_extractions.status` | 仅队列（claim/回收/重试）与 worker（终态） | API、UI、指标 | API 直接改状态造成并发双写 | API 只允许 `POST cancel` 走队列函数；状态变更全部集中在 `queue.py` |
| S-03 | 处置（入池归属） | `attachment_extractions.disposition` + `disposition_reason` | `pool.py` 单一评估函数 | API、UI 建草稿入口 | 各校验分支各写一次，终值不确定 | 只在 `finalize()` 调用一次 `evaluate_disposition()`；其余模块只读 |
| S-04 | 发票幂等身份 | `invoice_identity` | `identity.py` 在 finalize 时写 | 查重、查验缓存、一票一用 | UI/查验各自拼接 | 只暴露 `build_invoice_identity()`，禁止内联拼接 |
| S-05 | 查验结论 | `verify_status` + `verify_result_json` + `verified_at` + `verify_channel` | `compliance.record_verification()` 单写口，同事务 fan-out 到同 `invoice_identity` 的全部行 | 建草稿门禁、UI | 每行各写一份 → 同票多结论 | 以 `invoice_identity` 为键一次性更新，返回受影响行数 |
| S-06 | 草稿占用（AP 域） | `draft_target_type` + `draft_target_id` | `draft_service` 建草稿同事务回写 | 重复建草稿拦截、UI | 用 `used_by_*` 兼做 AP 占用 → 双真源 | AP 只认 `draft_target_id`；`used_by_*` P1 不写 |
| S-07 | 非 AP 占用（报销域） | `used_by_type` / `used_by_id` | P2 报销接入方 | P2 | P1 提前写会与 `draft_target_id` 冲突 | P1 保持 NULL，写入门禁留 P2 |
| S-08 | 购买方组织 | `buyer_org_id` | `resolvers.resolve_org_by_tax_no()` | 草稿 `org_id`、V-DE-12 | 用名称模糊匹配 | 只按 `party_tax_registrations.registration_number` 精确命中，0/多命中留空 |
| S-09 | 供应商账户 | `supplier_account_id` / `supplier_party_id` | `resolvers.resolve_supplier_by_tax_no()` | 草稿头、查重 | 同名多供应商错挂 | 精确命中唯一才填；否则留空由人必选（D-DE-10） |
| S-10 | 内部发票号 | `vendor_invoices.invoice_no` | `DocumentNumberService.allocate_for` | 全局 | 抽取层自己拼号/写号 | 草稿 payload **不含** `invoice_no`；号在事务外先取 |
| S-11 | 单据类别/方向 | `type_definitions` 行（`document_type_id` 指向） | 迁移种子（只读） | 草稿、列表 | `extraction` 再存一份 direction 会漂移 | 抽取只存 `doc_subtype` 与推断证据；category/direction 由类型行派生 |
| S-12 | 整体置信度 | `confidence_avg` | `confidence.compute_avg()` 在 finalize 写一次 | UI、指标 | 前端再算一遍 | 前端只展示，不重算 |
| S-13 | 解析期告警 | `warnings_json` | 解析器返回、worker 落库 | UI | 与建草稿预检告警混用 | 预检告警**不落库**，`GET /extractions/{id}` 实时计算返回 `precheck` |
| S-14 | 引擎与版本 | `engine` + `engine_version` | 调度器在入队时写 | 幂等键、指标分组 | 重试改版本导致幂等失效 | `force` 必须携带新 `engine_version`，否则复用既有行 |
| S-15 | 字段原值 vs 修正值 | `raw_json`（原值） + `field_value`（现值） + `corrected_at` | 解析写两者；人工只写 `field_value` | UI、草稿映射 | 修正覆盖原值不可回溯 | 修正接口只更新 `field_value`/`corrected_by`/`corrected_at`，`raw_json` 只读 |
| S-16 | 歧义标记 | `attachment_extraction_fields.is_ambiguous` | 解析器写 | V-DE-16 门禁 | 存进 `raw_json` 后无法清除 → 永久阻断 | 人工修正该字段时置 0（同事务） |
| S-17 | 字段来源（票面/推断） | `is_inferred` | 解析器/推断器写 | UI 标注"推断值" | 用文案前缀污染 `field_value` | 独立布尔列，不拼字符串 |
| S-18 | 跳过原因 | `status='skipped'` + `disposition='unsupported'` + `disposition_reason` | 入队预分类 / 辖区门禁 | UI、指标 | Spec 用了 `skipped` 但枚举没有 | DDL 补 `skipped`；索引 `WHERE` 不含它 |
| S-19 | 行金额 | 票面行值 | 解析器写字段行；草稿映射读字段行 | 草稿行 | 草稿层按数量×单价重算导致与票面不符 | 映射优先取票面 `line_net/tax/gross`，仅缺失时回算 |
| S-20 | 单据数量/页码 | `page_count` | 解析器 | UI | 前端数页 | 只读 |

---

## 3. 裁决：Spec 必须同步修正的 13 条（R-01~R-10 → Spec v1.1；R-11~R-13 → Spec v1.2）

| # | Spec 位置 | 问题 | 裁决（本方案执行口径） |
|---|---|---|---|
| R-01 | §4.1 DDL | `status` 枚举缺 `skipped`，但 §5.1 已使用 | 补 `skipped`；`uq_extraction_dedup` 的 `WHERE` 保持 `queued/running/succeeded`（skipped 不占幂等位） |
| R-02 | §4.1 DDL | `disposition` 有 `reason=overseas_jurisdiction` 但无列可落 | 新增 `disposition_reason VARCHAR(60)` |
| R-03 | §4.1 DDL + §6.3 V-DE-16 | 歧义标记只存 `raw_json`，人工修正后不可清除，永久阻断 | 字段表新增 `is_ambiguous`；门禁条件改为「存在 `is_ambiguous=1 AND corrected_at IS NULL` 的字段」；修正时同事务置 0 |
| R-04 | §4.1 DDL | 未区分"票面值/推断值" | 字段表新增 `is_inferred INTEGER NOT NULL DEFAULT 0` |
| R-05 | §6.1 头映射 | 写"税号精确命中 `vendor_account`（或 `party.tax_no`）"——两者都无 `tax_no` 列 | 改为唯一入口：`party_tax_registrations.registration_number` → `parties` → 关系 → `vendor_accounts` / `organizations` |
| R-06 | §6.1 / §4.4 | 抽取字段 `invoice_no` 与 `vendor_invoices.invoice_no`（内部号）同名 | 抽取字段键改为 `supplier_invoice_no`，与目标列同名；内部号永不由抽取写入 |
| R-07 | §6.1 / FR-DE-016 / V-DE-11 | 红字票生成 `credit_memo` 草稿无法建立 `reversal_of_invoice_id` / 行级 `invoice_line_id`（C-09） | P1 红字：仍推断为 `credit_memo` + `direction=-1`，但**不提供建草稿**（`409 red_invoice_manual_flow`），引导走既有红字流程 |
| R-08 | §3 上传白名单 | `attachment_service` 黑名单拦 `xml`/`text/xml`（C-01） | 改为 category 感知白名单：仅当 `category ∈ {invoice, invoice_image, invoice_xml, invoice_ofd}` 才放行 xml/ofd/zip；同批加 XXE 禁用与 zip 炸弹防护 |
| R-09 | §6.3 V-DE-07 | 一票一用/重复建草稿依赖 `find_duplicate`，但它不含 draft（C-08） | 预检查重必须覆盖 `vendor_invoices` 全部非作废状态 + 池内 `succeeded` 行，按 `supplier_account_id + normalized(supplier_invoice_no)` 比对 |
| R-10 | §8 幂等 5 场景 | "重复识别"会新插一行；查验每行各写一份 | 重复识别命中幂等键 → **更新原行**（attempts/时间戳/结果），不新插；`force` 必须换 `engine_version`；查验按 `invoice_identity` 单事务 fan-out |

> 另有两项实现期新增，不改 Spec 正文但写入本方案：
> - **OCR 栅格化**：扫描 PDF 需 `pypdfium2` 渲染（C-20），`requirements.txt` 由 3 个依赖变 4 个。
> - **预检告警不落库**：`warnings_json` 只存解析期告警（S-13）。

### 3.1 元数据合规补充修正（R-11 ~ R-13）

> 本节来自"元数据模型驱动"规范审视：凡无法由 YAML 声明、或声明后与生成产物不一致的结构，一律视为不可实现，必须回改 Spec。

| # | Spec 位置 | 问题 | 裁决 |
|---|---|---|---|
| R-11 | §4.1 / §4.3 | `line_no` 允许 NULL，唯一索引写成 `IFNULL(line_no, 0)` 表达式索引；YAML `indexes` 只支持列名，**表达式索引无法由生成器产出** | `line_no INTEGER NOT NULL DEFAULT 0`（头字段=0，行字段=1..N）；索引改成普通列 `(extraction_id, field_key, line_no)`，可完全由 YAML 生成 |
| R-12 | §4.1 / §4.3 | 手写 DDL 缺 `tenant_id` 与系统列，且未说明与 `generated_schema.sql` 的关系 | YAML 声明 `tenancy: tenant` + `aspects: [audit_aspect]`，`tenant_id`/`created_by`/`updated_by` 由生成器产出；§4.1 降级为"业务列草案"，最终 DDL 以生成产物为准 |
| R-13 | §4.1 | `uq_extraction_dedup` 为带 `WHERE status IN (...)` 的部分唯一索引，迁移与 YAML 必须同源 | YAML 用 `type: partial` + `condition` 声明；迁移逐字复制生成产物中的 `CREATE UNIQUE INDEX ... WHERE ...`，不自写 |

---

## 4. 目标结构与文件清单

```
meta/services/document_extraction/          # 新包，唯一对外门面 __init__.py
├── __init__.py          # enqueue_for_attachment / run_once / record_verification / create_draft
├── constants.py         # 字段键、状态、处置、错误码、类型码映射、票种白名单、置信度权重
├── types.py             # ParsedField / ParseResult / PrecheckResult (dataclass)
├── gate.py              # 上传是否候选（扩展名+MIME+category+链接目标）
├── router.py            # 魔数嗅探 → PDF 文本层探测 → zip 容器 → 通道决策
├── archive.py           # zip 电子凭证包安全解包（路径穿越/炸弹/成员数/大小上限）
├── engine.py            # 引擎注册表：名称 → (parse_callable, version())
├── identity.py          # build_invoice_identity + 复用 normalize_supplier_invoice_no
├── classifier.py        # 票种 / 辖区 / 标准推断 + 证据（写 raw_json.inference）
├── resolvers.py         # 税号→组织/供应商、币种、物料、单位（精确命中）
├── confidence.py        # 加权 confidence_avg + 解析期 warnings 归集
├── pool.py              # evaluate_disposition()（唯一处置写入口）
├── compliance.py        # 查验登记/导入、辖区/白名单门禁、按 identity fan-out
├── draft_service.py     # precheck（V-DE-01..16）→ 映射 → 事务建草稿
├── queue.py             # enqueue / claim / reclaim_stale / retry / cancel
├── worker.py            # 线程循环 + 子进程投递 + join(120) + 孤儿回收
├── child.py             # 子进程入口：只解析、只 stdout 返回 JSON，不连 DB
└── parsers/
    ├── base.py          # 解析器协议 + bbox 归一化工具
    ├── xml_cn.py        # 数电票 XML（禁 DTD/外部实体）
    ├── ofd_cn.py        # OFD（zip + OFD.xml + Content.xml 文本块）
    ├── pdf_text.py      # pdfplumber 文本层 + 标签锚点
    └── ocr_cn.py        # pypdfium2 渲染 + RapidOCR（懒加载）

meta/api/extraction_api.py                 # 新蓝图，10 个端点（§5.2）
meta/schemas/attachment_extraction.yaml     # 头表（含 ui_view_config 三态，不建菜单）
meta/schemas/attachment_extraction_field.yaml
meta/migrations/v430__document_extraction.py
meta/tests/service/test_extraction_*.py  # 新增测试（§7）
src/services/extractionService.js
src/components/common/ObjectPage/AttachmentExtractionDrawer.vue
```

**依赖方向（硬约束）**：`parsers/*` 与 `child.py` 不得 import `meta.services.*`、不得触 DB；`api → 包门面 → queue/draft/compliance`；`queue` 不 import `api`。

**改动既有文件（仅 6 处）**：

| 文件 | 改动 | 风险控制 |
|---|---|---|
| [attachment_service.py](file:///d:/filework/excel-to-diagram/meta/services/attachment_service.py#L298-L330) | `_assert_extension/_guess_mime/_assert_magic` 增加 `category` 参数与允许集 | 默认行为不变；非发票分类仍拒 xml |
| [attachment_service.py](file:///d:/filework/excel-to-diagram/meta/services/attachment_service.py#L539-L544) | commit 后调用 `enqueue_for_attachment`，异常吞掉并记日志 | 抽取失败绝不影响上传响应 |
| `meta/core/app_builder.py` | 注册 `extraction_bp` | 无菜单、无权限种子 |
| `dev.py` / `waitress_server.py` | `EXTRACTION_WORKER_ENABLED` 为真时启动 worker | 测试默认 0，不会起线程 |
| `requirements.txt` | + `pdfplumber` / `rapidocr` / `onnxruntime` / `pypdfium2` | 懒加载，缺包时电子票通道仍可用 |
| `meta/tests/shared/env_flags.py` | + `EXTRACTION_WORKER_ENABLED` / `EXTRACTION_OCR_ENABLED` | 统一开关 |

---

## 5. 契约

### 5.1 表结构（相对 Spec 的增补）

在 Spec §4.1 基础上只加 3 列、改 1 处枚举：

```
attachment_extractions.status              -- 增加 skipped
attachment_extractions.disposition_reason  -- VARCHAR(60)，reason 枚举见 constants
attachment_extraction_fields.is_inferred  -- INTEGER NOT NULL DEFAULT 0
attachment_extraction_fields.is_ambiguous -- INTEGER NOT NULL DEFAULT 0
```

索引沿用 Spec §4.3（已含 `ix_extraction_disposition(disposition, created_at)`）。`tenant_id` 由生成器按 `tenancy: tenant` 自动追加在列末尾（C-04）；租户表的唯一索引会自动补 `tenant_id` 前导列（[schema_generator.py](file:///d:/filework/excel-to-diagram/meta/core/schema_generator.py#L785-L788)），因此 `uq_extraction_dedup` / `uq_extraction_field` 的实际索引定义**以生成产物为准**，迁移 DDL 不手写列序。

### 5.2 API 契约

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| POST | `/api/v1/attachments/{id}/extractions` | 附件任一 active link 的 `update` | 幂等入队；返回 202 + `{extraction_id, status}`；已存在同键成功行 → 200 返回既有 |
| GET | `/api/v1/attachments/{id}/extractions` | 任一 link 的 `read` | 该附件抽取历史（倒序） |
| GET | `/api/v1/extractions/metrics` | 登录用户 | 指标聚合（M6 T6-1）：总量/成功率/通道/耗时 P50-P95/失败码 Top/STP；`date_from`/`date_to` 可选 |
| GET | `/api/v1/extractions/{id}` | 同上（经 attachment 反查） | 头信息 + `precheck`（实时计算，不落库） |
| GET | `/api/v1/extractions/{id}/fields` | 同上 | 字段行（含 `is_ambiguous` / `is_inferred` / bbox） |
| PATCH | `/api/v1/extractions/{id}/fields/{field_id}` | `update` | 写 `field_value` + `corrected_by/at`；同事务清 `is_ambiguous` |
| POST | `/api/v1/extractions/{id}/cancel` | `update` | 仅 `queued` 可取消 |
| POST | `/api/v1/extractions/{id}/verification` | `update` | 人工登记查验结果；按 `invoice_identity` fan-out |
| POST | `/api/v1/extractions/verification/import` | `update` | 批量导入（CSV/JSON），逐行返回成功/失败原因 |
| POST | `/api/v1/extractions/{id}/draft` | `update` | 预检 → 建草稿 → 回写；红字 409 |

统一错误体：`{code, message, details}`。错误码（`constants.ERROR_CODES`）：`extraction_not_ready`、`verification_required`、`verification_failed`、`verification_fields_missing`、`jurisdiction_unsupported`、`buyer_unresolved`、`supplier_unresolved`、`tax_no_invalid`、`ambiguous_value`、`amount_mismatch`、`red_invoice_manual_flow`、`duplicate_invoice`、`draft_already_created`。

### 5.3 队列契约

- 入队：`INSERT ... status='queued'`，`attempts=0`，`engine/engine_version` 由 `engine.py` 给出。（以下为伪 SQL；实现一律走 `ds.insert` / `ds.update`，禁裸写，见 §10.4）
- 认领：`DataSource.transaction()`（`BEGIN IMMEDIATE`）内 `SELECT ... WHERE status='queued' ORDER BY created_at LIMIT 1` → `UPDATE ... SET status='running', started_at=?`。
- 回收：`running AND started_at < now-10min` → `attempts>=3 ? failed : queued`。
- 重试：`timeout/crash` 可重试；`bad_xml/unreadable/no_text/page_limit` 直接 `failed`。
- 子进程：`join(120)`；超时 `terminate()` → 5s → `kill()`；只接受 stdout JSON（大小上限 8MB），stderr 只入日志。
- 停机：`stop(timeout=5)` 设置停止标志，让在跑子进程自然结束，不写终态。

### 5.4 配置项（env，全部有安全默认）

| 变量 | 默认 | 说明 |
|---|---|---|
| `EXTRACTION_WORKER_ENABLED` | 生产/开发 `1`，测试 `0` | 是否启动 worker 线程 |
| `EXTRACTION_POLL_INTERVAL` | `2` | 轮询秒数 |
| `EXTRACTION_TIMEOUT_SEC` | `120` | 子进程硬超时 |
| `EXTRACTION_MAX_ATTEMPTS` | `3` | 重试上限 |
| `EXTRACTION_OCR_ENABLED` | `1` | 关掉后扫描件走 `no_text → failed` |
| `AUTO_CREATE_DRAFT_THRESHOLD` | `null`（关） | 非空时仅对 `confidence_avg >= 阈值` 且全门禁通过者自动建草稿（P1 未实现，P2 落地） |
| `EXTRACTION_MAX_PAGES` | `20` | 超限 → `page_limit` |

### 5.5 权限模型

- 读：附件存在任一 `status='active'` 链接，且用户对该 `(target_type,target_id)` 有 `read`。
- 写（入队/取消/修正/查验/建草稿）：同链接目标需 `update`。
- 无链接附件（孤儿）：仅 `uploaded_by` 本人可读写。
- 不新增权限码、不新增矩阵行（与 `attachment` 资源模型一致）。

---

## 6. 里程碑与任务

> 每项任务标注：依赖 → 交付 → 验收信号。测试统一入口 `python d:\filework\test.py --file <path>`。

### M0 契约冻结与骨架（阻塞项，先做）

| ID | 任务 | 文件 | 依赖 | 验收信号 |
|---|---|---|---|---|
| T0-1 | 常量与数据类型冻结（字段键、状态、处置、错误码、类型码映射、置信度权重） | `constants.py`、`types.py` | — | 单测覆盖全部枚举唯一性与类型码映射 |
| T0-2 | 两个 YAML（`tenancy: tenant`、`aspects: [audit_aspect]`、`resource.inherit_owner: false`、`ui_view_config.skip_auto_menu: true`、`skip_generic_api: true`、`ui_view_config` 三态、`indexes` 含 partial unique）+ `--generate` | `meta/schemas/attachment_extraction.yaml`、`attachment_extraction_field.yaml`、`generated_schema.sql` | T0-1 | `python -m meta.tools.sync_schema --generate` 后 `git diff` 仅新增两表与索引；`--check` 退出码 0；`test.py --file meta/tests/declaration/test_declaration_gate_full.py`、`--file meta/tests/_yaml_driver/test_yaml_driven_constraints.py` 全绿 |
| T0-3 | 迁移 v430：逐字复制生成 DDL + 索引 + 幂等 verify | `meta/migrations/v430__document_extraction.py` | T0-2 | 迁移 DDL 与 `generated_schema.sql` 逐字一致（含 `tenant_id`、索引租户前导列）；upgrade 建表、重复执行不报错、downgrade 删表；`sync_schema --check --against db` 无新增 LINT / 漂移项 |
| T0-4 | 测试开关 | `meta/tests/shared/env_flags.py` | — | 测试进程内 `EXTRACTION_WORKER_ENABLED=0` |
| T0-5 | 资源登记与枚举内联（见 §10.3） | `meta/services/resource_inheritance_engine.py`、两个 YAML | T0-2 | `RESOURCE_METADATA_MAP` 仅新增 1 条；`resource_types.yaml` / `bo_capabilities.yaml` / `effects.yaml` 无新增条目；`test_attachment_metadata_ssot.py` 全绿 |

**M0 DoD**：`python d:\filework\test.py --file meta/tests/migrations/test_document_extraction_migration.py` 全绿；`sync_schema --check` 无新增 LINT / 漂移项（存量漂移基线 = 他人未迁移的列与 CHECK，非本次引入）；声明门禁两条测试全绿（见 §10.5）。

### M1 通道路由与解析器（可与 M2 并行）

| ID | 任务 | 文件 | 依赖 | 验收信号 |
|---|---|---|---|---|
| T1-1 | 上传白名单 category 感知（含 XXE/zip 防护） | `attachment_service.py` + `gate.py` | M0 | 单测：发票分类可传 xml/ofd/zip；其他分类仍 415；`.xml` 改名扫描件仍被内容探测拒 |
| T1-2 | 通道路由（魔数 → PDF 文本层 → zip → 决策） | `router.py` | T1-1 | 6 个样本（xml/ofd/文本 pdf/扫描 pdf/jpg/zip）路由正确 |
| T1-3 | zip 电子凭证包安全解包 | `archive.py` | T1-2 | 路径穿越、成员数超限、解压比 >100 全部拒绝 |
| T1-4 | 数电票 XML 解析（禁 DTD） | `parsers/xml_cn.py` | T1-2 | 标准样本头/行字段全对；含 `<!DOCTYPE` 样本拒绝 |
| T1-5 | OFD 解析 | `parsers/ofd_cn.py` | T1-2 | 文本块抽取正确、bbox 归一化在 0..1 |
| T1-6 | PDF 文本层解析 | `parsers/pdf_text.py` | T1-2 | 文本型数电票 PDF ≥ 95% 字段命中 |
| T1-7 | OCR（渲染 + RapidOCR 懒加载） | `parsers/ocr_cn.py` | T1-2 | `EXTRACTION_OCR_ENABLED=0` 时 skip 不失败；开启时扫描样本出字段与 bbox |
| T1-8 | 票种/辖区/标准推断 + 证据 | `classifier.py` | T1-4~T1-7 | 红字样本 → credit_memo/direction=-1；境外样本 → unsupported |

**M1 DoD**：每个通道 ≥ 3 个 fixture；解析器单测不触 DB、不依赖网络。

### M2 队列与 API（可与 M1 并行）

| ID | 任务 | 文件 | 依赖 | 验收信号 |
|---|---|---|---|---|
| T2-1 | 队列（入队/认领/回收/重试/取消） | `queue.py` | M0 | 并发两 worker 认领同一行只有 1 个成功；10min 回收；attempts=3 → failed |
| T2-2 | worker + 子进程（超时杀进程、stdout 限额） | `worker.py`、`child.py` | T2-1 | 模拟死循环子进程 120s 被杀；stderr 不入库 |
| T2-3 | 启动接线（env 门控） | `dev.py`、`waitress_server.py` | T2-2 | 测试环境不起线程；开发环境启动日志可见 |
| T2-4 | 10 个 API 端点（含 M6 指标查询）+ 权限 | `meta/api/extraction_api.py`、`app_builder.py` | T2-1 | 无链接用户 403；有 read 无 update 者写操作 403 |
| T2-5 | 上传钩子（commit 后入队） | `attachment_service.py` | T2-2 | 注入 enqueue 异常时上传仍 200；非发票分类不入队 |

**M2 DoD**：上传 → 自动出现 queued → worker 处理 → succeeded 全链路测试通过。

### M3 发票池与门禁

| ID | 任务 | 文件 | 依赖 | 验收信号 |
|---|---|---|---|---|
| T3-1 | `invoice_identity`（复用归一化函数） | `identity.py` | M1 | CN 数电票/纸票同票不同格式 → 同 identity |
| T3-2 | 税号解析（组织/供应商/币种/物料/单位） | `resolvers.py` | M0 | 0/1/多命中三态；多命中留空不猜 |
| T3-3 | 处置评估（5 态 + reason） | `pool.py` | T3-1、T3-2 | 非本组织→excluded；境外→unsupported+overseas_jurisdiction；白名单外→unsupported |
| T3-4 | 查验登记/导入 + 按 identity fan-out | `compliance.py` | T3-1 | 同票两条抽取记录一次登记后状态一致；导入逐行返回原因 |

**M3 DoD**：`test_extraction_pool.py`、`test_extraction_compliance.py` 全绿；处置只有一个写入口（代码检索确认）。

### M4 草稿映射

| ID | 任务 | 文件 | 依赖 | 验收信号 |
|---|---|---|---|---|
| T4-1 | 置信度与告警 | `confidence.py` | M1 | 权重与缺失按 0 计；warnings 去重 |
| T4-2 | 预检 V-DE-01..16（含草稿查重、歧义、红字） | `draft_service.py` | M3 | 16 条门禁逐条单测；重复草稿返回 `duplicate_invoice` |
| T4-3 | 事务建草稿 + 回写 | `draft_service.py` | T4-2 | 号在事务外取；建单失败不消耗可回滚号段；`draft_target_id` 与草稿同事务 |
| T4-4 | 红字策略 | `draft_service.py` | T4-2 | 红字请求 409 `red_invoice_manual_flow`，不建任何单 |

**M4 DoD**：XML 样本建草稿后头/行字段与票面逐项一致；重复调用返回既有 `draft_target_id`。

### M5 前端

| ID | 任务 | 文件 | 依赖 | 验收信号 |
|---|---|---|---|---|
| T5-1 | API 客户端 | `src/services/extractionService.js` | M2 | 9 个方法齐全，错误码可透出 |
| T5-2 | 抽取抽屉（字段+置信度+bbox 高亮+修正+查验+建草稿+失败态+轮询） | `AttachmentExtractionDrawer.vue` | T5-1、M4 | 失败态可重试；低置信度高亮；修正后歧义标记消失 |
| T5-3 | 附件分区入口 | `AttachmentSection.vue` | T5-2 | 发票分类附件出现"识别结果"；只读模式隐藏写操作 |

**M5 DoD**：手工 smoke 4 条（成功/失败/低置信度/红字）；不支持 OCR 的环境无报错。

### M6 验收与收口

| ID | 任务 | 依赖 | 验收信号 |
|---|---|---|---|
| T6-1 | 指标查询（通道分布、成功率、直通率、平均耗时、失败码 Top） | M2~M4 | 用现有查询口径出数，不建新表 |
| T6-2 | Spec v1.2 修正同步 + `gen_specs_index.py` | M0~M4 | 索引刷新，两文档无矛盾项 |
| T6-3 | 全量回归 | 全部 | `python d:\filework\test.py --all` 后 `--failed` 串行确认 |

---

## 7. 验收信号与测试文件映射（Spec §9）

| Spec 验收项 | 测试文件（已落地） | 关键断言 |
|---|---|---|
| XML / OFD 字段准确率 ≥ 99% | `meta/tests/service/test_extraction_parsers_xml_ofd.py` | fixture 逐字段比对 |
| PDF 文本层 ≥ 95% | `meta/tests/service/test_extraction_parsers_pdf.py` | 头字段命中率 |
| 扫描件 ≥ 85% | `meta/tests/service/test_extraction_parsers_ocr.py` | 关键 5 字段（号码/税号/价税合计/日期/币种） |
| 直通率 ≥ 50% | `meta/tests/service/test_extraction_metrics.py` | 样本集统计（非单测门槛） |
| 幂等 5 场景 | `test_extraction_queue.py`（重复识别）、`test_extraction_draft.py`（建草稿）、`test_extraction_compliance.py`（查验复用） | 重复上传/识别/升级/建草稿/查验 |
| 队列与重试 | `meta/tests/service/test_extraction_queue.py` | 认领唯一、回收、上限 |
| 16 条门禁 | `meta/tests/service/test_extraction_draft.py` | 每条一个用例 |
| 头/行映射 | `meta/tests/service/test_extraction_draft.py` | 列名与金额逐项 |
| 处置与组织归属 | `meta/tests/service/test_extraction_pool.py` | 5 态 + 3 类 reason |
| 查验与辖区 | `test_extraction_compliance.py`、`test_extraction_gate.py` | fan-out、mismatch/voided 阻断、境外 unsupported |
| 迁移 | `meta/tests/migrations/test_document_extraction_migration.py` | up/down/重放 |
| 上传白名单 | `meta/tests/service/test_extraction_router.py` | xml 例外仅限发票分类 |
| 权限 | `meta/tests/service/test_extraction_api.py` | read/update/孤儿三态 |
| YAML 声明门禁 | `meta/tests/declaration/test_declaration_gate_full.py`、`meta/tests/_yaml_driver/test_yaml_driven_constraints.py` | 全量 0 ERROR；unique→索引 |
| 写路径合规 | `meta/tests/service/test_service_style_guard.py` | 状态写入无裸 SQL |

---

## 8. 并行与关键路径

```
M0 ──┬── M1（解析，独立 fixture）──┐
     └── M2（队列/API）────────────┴── M3 ── M4 ── M5 ── M6
```

- 可并行：M1 与 M2 无共享写点（M1 只动解析器与上传 gate 参数，M2 只动队列/API/启动接线）；T1-1 与 T2-4 无文件重叠。
- 串行闸口：M0 的 YAML/迁移 → M3（依赖字段键）→ M4（依赖处置与查验）→ M5（依赖真实 API）。
- 关键路径长度由 M3→M4 决定：`resolvers` 与 `precheck` 的字段键一旦改动，会同时冲击解析器、映射和前端，故 T0-1 必须一次性冻结。

## 9. 风险与逃生

| 风险 | 触发信号 | 逃生 |
|---|---|---|
| OCR 依赖装不上（onnxruntime 平台包） | 启动日志导入失败 | `EXTRACTION_OCR_ENABLED=0`，电子票通道照常；扫描件走 `no_text` |
| 大文件拖垮 worker | 单票耗时 > 120s | 超时杀进程 + 失败码 `timeout`，不阻塞队列 |
| 同票多附件重复建草稿 | `duplicate_invoice` 未触发 | 预检双查（`vendor_invoices` 全状态 + 池），并以 `draft_target_id` 兜底 |
| 号段被误消耗 | 自动建草稿开启 | 默认 `AUTO_CREATE_DRAFT_THRESHOLD=null`；P1 仅人工一键 |
| 红字错建 | 出现 `credit_memo` 草稿 | 服务层硬拒（409），不依赖前端隐藏 |
| XML 恶意样本 | 上传含 DTD 实体 | 解析器禁 DTD；上传侧 zip 炸弹/路径穿越校验 |
| 迁移与生成 schema 漂移 | `sync_schema --check` 失败 | 迁移 DDL 必须从生成产物复制；CI 校验 |

---

## 10. 元数据模型驱动合规（硬约束）

> 规范真源：`.trae/rules/meta-model-schema-sync.md`、`scenarios/5-development/meta-ui-view-config.md`、`meta-menu-retirement.md`。
> 判据：**凡不能由 YAML 声明、或声明后与生成产物不一致的结构，视为不可实现**，先改 Spec 再写代码。

### 10.1 六条不可违背

| # | 约束 | 落点 | 违反后果 |
|---|---|---|---|
| 1 | YAML 是唯一真源；禁手改 `generated_schema.sql`、禁直改 DB | `meta/schemas/*.yaml` | 下次 `--generate` 覆盖，或 drift 检查失败 |
| 2 | 改结构只走 `--generate` → `--check`；迁移 DDL 从生成产物逐字复制 | `sync_schema.py`、`v430` | 新库/存量库结构分叉 |
| 3 | 顶层键与字段类型必须在白名单内 | `declaration_schema._BO_KEYS`、`yaml_loader` | 加载即 ERROR（未知键/未知类型） |
| 4 | 租户表靠 `tenancy: tenant` 自动追加 `tenant_id`；唯一索引自动补前导列 | `schema_generator.py` | 手写 `tenant_id` → 与生成器重复列 |
| 5 | 行/抽屉对象不建菜单：`ui_view_config.skip_auto_menu: true`，且不声明 `routes`/`list` | `menu_auto_generator.py` | 自动生成多余菜单，违反"不新增菜单" |
| 6 | 状态类写入不得在服务层裸写 SQL | `platform_check.collect_raw_sql` | 新增直写即 ERROR，阻断发布闸门 |

### 10.2 最小合规 YAML 骨架

```yaml
# meta/schemas/attachment_extraction.yaml
id: attachment_extraction
name: 附件抽取记录
table_name: attachment_extractions
resource: {type: independent, inherit_owner: false}   # 不产生授权矩阵行，权限随附件链接目标（镜像 attachment）
semantics: {meaning: 附件抽取记录, category: auxiliary, aliases: [附件抽取, Extraction]}
aspects: [audit_aspect]        # 自动产出 created_by / updated_by；updated_at 为 virtual 不落库
tenancy: tenant                # 自动产出 tenant_id INTEGER NOT NULL DEFAULT 1
skip_generic_api: true         # 只走 extraction_api 的 10 个端点
deletion_policy: {mode: restrict, restrict_on: [], cascade_delete: []}
audit:
  enabled: true
  create: {enabled: true, fields: all}
  update: {enabled: true, fields: changed_only}
fields:
  - {id: id, name: ID, type: integer, db_column: id, required: true, unique: true}
  - {id: attachment_id, name: 附件, type: integer, db_column: attachment_id, required: true}
  - {id: attachment_sha256, name: 附件指纹, type: string, db_column: attachment_sha256, required: true, max_length: 64}
  # …其余业务列按 Spec §4.1，类型只用 string / integer / float / datetime / text / json
indexes:
  - fields: [attachment_sha256, doc_type, engine, engine_version]
    unique: true
    type: partial
    condition: "status IN ('queued','running','succeeded')"
    name: uq_extraction_dedup
  - {fields: [attachment_id, created_at], name: ix_extraction_attachment}
  - {fields: [status, created_at], name: ix_extraction_queue}
  - {fields: [invoice_identity], name: ix_extraction_identity}
  - {fields: [disposition, created_at], name: ix_extraction_disposition}
ui_view_config:
  skip_auto_menu: true         # 菜单开关在 ui_view_config 内（menu_auto_generator 只读这里）
  list:
    title: 抽取记录
    columns: [{field: attachment_id}, {field: status}, {field: disposition}]
  form:
    title: 抽取记录
    sections: [{title: 基本信息, columns: [{fields: [attachment_id, status, disposition]}]}]
  detail:
    layout: tabs
    title: "抽取 #{record.id}"
    tabs: [{id: basic, label: 基本信息, type: fields, fields: [attachment_id, status, disposition]}]
```

```yaml
# meta/schemas/attachment_extraction_field.yaml（要点）
id: attachment_extraction_field
table_name: attachment_extraction_fields
resource: {type: independent, inherit_owner: false}
semantics: {meaning: 附件抽取字段, category: auxiliary}
aspects: [audit_aspect]
tenancy: tenant
skip_generic_api: true
fields:
  - {id: id, name: ID, type: integer, db_column: id, required: true, unique: true}
  - {id: extraction_id, name: 抽取记录, type: integer, db_column: extraction_id, required: true}
  - {id: line_no, name: 行号, type: integer, db_column: line_no, required: true, default: 0}  # 头字段=0（R-11）
indexes:
  - {fields: [extraction_id, field_key, line_no], unique: true, name: uq_extraction_field}
  - {fields: [field_key], name: ix_extraction_field_key}
ui_view_config:
  skip_auto_menu: true
  list: {title: 字段, columns: [{field: field_key}, {field: line_no}]}
  form: {title: 字段, sections: [{title: 基本信息, columns: [{fields: [field_key, line_no]}]}]}
  detail: {layout: tabs, title: "字段 #{record.id}", tabs: [{id: basic, label: 基本信息, type: fields, fields: [field_key, line_no]}]}
```

注意事项：
- `status` / `disposition` / `verify_status` 的取值写在字段 `ui.options` 内联枚举，**不新增 `enum_types` 码表**、不新增 `resource_types.yaml` 条目。
- `routes`、`list`（顶层列表配置）不声明：无菜单即无消费者（前端动态路由只读菜单表）。
- 表达式索引不可用（R-11）；部分索引用 `type: partial` + `condition` 表达。

### 10.3 登记点清单（全量，不多不少）

| 位置 | 动作 | 校验 |
|---|---|---|
| `meta/schemas/` | 新增 2 个 YAML（唯一真源；`resource: {type: independent, inherit_owner: false}`） | `test_declaration_gate_full.py` 全量 0 ERROR |
| `meta/schemas/generated_schema.sql` | 仅由 `--generate` 变更 | `git diff` 只有新增两表/索引 |
| `meta/migrations/v430__document_extraction.py` | 逐字复制生成 DDL（含 `tenant_id`） | 迁移测试 + `--check --against db` |
| `RESOURCE_METADATA_MAP` | 新增 1 条：`'attachment_extraction': {'type': RESOURCE_INDEPENDENT, 'table': 'attachment_extractions'}`，注释"权限随附件链接目标" | `test_service_style_guard.py`、资源登记测试 |
| `resource_types.yaml` | **不登记** | `test_attachment_metadata_ssot.py` 断言不存在 |
| `bo_capabilities.yaml` / `effects.yaml` | **不登记**（无对象级能力/副作用） | 声明门禁 |
| `meta/tests/shared/env_flags.py` | 新增 2 个开关 | 测试进程内 worker 不启动 |
| 前端菜单/路由 | **零改动** | 无菜单、无路由 |

### 10.4 写路径合规（避免 raw_sql 门禁 ERROR）

`platform_check` 对服务层方法内的 `INSERT INTO` / `UPDATE ... SET` 直写（未调用 `apply_state` / `MetaRepository` / `AuditService`）判 ERROR；`NON_DOCUMENT_STATUS_TABLES` 例外不含抽取表。因此：

| 场景 | 合规写法 |
|---|---|
| 入队 / 认领 / 回收 / 重试 / 取消（单表状态） | `ds.insert('attachment_extractions', {...})`、`ds.update('attachment_extractions', id, {...})`（满足 `test_service_style_guard`） |
| 需要审计留痕的状态迁移 | `MetaRepository` / `AuditService`（命中 `AUDIT_AWARE_CALLS`） |
| 建草稿 + 回写 `draft_target_id` | `DataSource.transaction()` 内 `ds.update(...)`，与 `bo.create` 同事务 |
| 禁止 | 模块级拼接 `UPDATE attachment_extractions SET status=...` 字符串 |

### 10.5 命令与门禁（M0 必须全绿）

```powershell
# cwd = d:\filework\excel-to-diagram
python -m meta.tools.sync_schema --generate
python -m meta.tools.sync_schema --check                  # 期望 0
python -m meta.tools.sync_schema --check --against db     # 期望 0（库已迁移后）
python -m meta.tools.platform_check --schema
python -m meta.tools.platform_check --raw-sql

python d:\filework\test.py --file meta/tests/declaration/test_declaration_gate_full.py
python d:\filework\test.py --file meta/tests/_yaml_driver/test_yaml_driven_constraints.py
python d:\filework\test.py --file meta/tests/migrations/test_document_extraction_migration.py
python d:\filework\test.py --file meta/tests/service/test_attachment_metadata_ssot.py
python d:\filework\test.py --file meta/tests/service/test_service_style_guard.py
```

期望：`--check` 退出码 0；`platform_check` 两条均无新增 ERROR（raw_sql 只允许既有基线项）；5 个测试文件全绿。