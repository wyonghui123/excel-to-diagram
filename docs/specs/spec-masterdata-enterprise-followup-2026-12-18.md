# 企业级主数据治理与跨域边界实施规格（EM-P0 / EM-P1）

> 状态：已实施（2026-12-18，分支 `after-sales-main`；实施校准与偏差见 §8）
> 状态历史：已细化，待实施（2026-12-18；v1.2 单一事实规范复核 + 头部产品研究回填 + 元数据模型驱动审视）
> 范围：主数据登记元数据、MDM 首批采用、跨域边界裁定、最后一公里接线、变更事件/校验入口统一、治理门禁
> 上游研究：
> - `research-master-data-landscape-2026-12-13.md`（商业主数据全景）
> - `spec-item-master-data-2026-12-13.md` / `spec-mes-masterdata-followup-2026-12-18.md`
> - `spec-tm-masterdata-followup-2026-12-18.md` / `spec-wms-masterdata-followup-2026-12-18.md`
> - `spec-master-data-governance-2026-11-22.md`（MDM-P0/P1 设计）
> - `industry-research-mdm-vendors-deep-dive-2026-11-22.md` / `industry-research-mdm-integration-fusion-2026-11-22.md`（头部产品研究）
> - 2026-12-18「整体研究所有主数据」盘点结论（587 个 schema YAML，`mastered_by` 0、`cde` 0、DQ 8 个规则文件）
> - 2026-12-18「头部产品研究」增量结论（SAP MDG / Oracle EDM / Informatica / Reltio / Semarchy / Workday 等，已回填 §1.5、EM-P1-5/6、EM-P2-4~6）
> - 2026-12-18「元数据模型驱动审视」结论（bo_capabilities/bo_category 关系、范围配置外置、schema API 暴露、L9/L11 泛化，已回填 §1.6、§2.1/§2.3/§2.6、EM-P0-1/2/4）

---

## 0. 实现契约摘要（≤50 行）

```text
1. 本 spec 0 迁移、0 新表、0 新列；只改 schema YAML / core / services / tools / tests / docs。
2. 主数据分类不再依赖 semantics.category；新增 schema 顶层块：
     master_data_profile:
       kind: core | business | reference | configuration
       domain: party | item | location | organization | workforce | finance |
               manufacturing | asset | quality | warehouse | transport | retail |
               procurement | contract | platform_reference | configuration
       owner: <稳定 owner key，如 masterdata.party>
       sharing: tenant | shared
       change_fields: [<可选：触发 masterdata.changed.v1 的字段；缺省=CDE 字段>]
3. 首批登记对象以 `meta/config/masterdata_scope.yaml` 的 `required_first_batch` 为准
   （2026-12-18 评审时为约 76 个，2026-12-22 已扩至 105 个；§2.4 为历史快照）；
   所有 master_data_profile 对象必须有 ui_view_config（无占位符）。
4. 治理画像是 schema 顶层 master_data_profile（运行时唯一真源），与 bo_capabilities/bo_category 正交；
   首批范围/词表在 meta/config/masterdata_scope.yaml（只列 schema id）；
   domain/kind/owner/sharing 只在 schema YAML；registry manifest 由工具生成并可 --check。
5. 首批 MDM 采用 10 个对象：party、item（文件 items.yaml）、location、org、org_unit、
   employee、equipment、resource、work_definition、reason_code。
   - 每对象至少声明 1 条 mastered_by（字段必须 semantics.cde: true）；
   - compose 必须可执行：有 updated_at/modified_at/version 才可用 most_recent，
     缺时间戳对象只能用 tiebreaker_keep_local（或明确非 * 的 source）；
   - 每对象必须存在 meta/quality/rules/<object>.yaml（闭集 check，只读）；
   - CDE 字段清单见 §2.5；mastered_by / DQ 不新增表、不改写历史值。
6. 补登记 org_functions.yaml（复用 v073 既有表，tenancy: exempt，skip_generic_api: true；
   function_type 枚举值真源仍为 meta/core/org_function.py，YAML 不复制枚举清单）。
7. 跨域边界只做裁定 + 登记 + 测试，不做对象合并：
   org/org_unit、store_profiles/location_fulfillment_profile、四套 rate、
   skill 三路径、calendar/shift 家族、qualification 家族、reason_code 边界。
8. 最后一公里接线 3 项 + SSOT 收口 2 项：
   - resource_assignment BO 写前拦截器（技能 block + 设备 + 可用性/停机）；
   - production_reporting 报工成功路径自动累计设备 COUNT 寿命；
   - quality_inspection_service 计划/计划行解析全部委托 work_definition_inspection_resolver；
   - MASTER_DATA_KEY_FIELDS 硬编码改为 master_data_profile.change_fields，修复 tax→tax_code；
   - 修正 inventory_balance 的 semantics.category（master_data→fact），审计同类 category；
   - BO 保存/导入入口校验统一走 business_key_resolver + metadata validator（不复制规则）。
9. 不修改 layering_baseline.json / tenant_raw_sql_baseline.json；
   不实现 MDM-P2 most_frequent、新分发引擎、WMS P2 functional_location/replenishment_policy。
10. 门禁：declaration_gate / schema_lint / validate_ui_view_config /
    sync_schema --check / gen_tenant_tables --check / gen_capability_matrix --check /
    masterdata_registry --check / lint_master_data 全部通过（既有基线除外）。
```

---

## 1. 架构审视与边界裁定

### 1.1 单一事实审视（SSOT）

| ID | 单一事实 | 裁定 | 唯一实现/声明 |
|---|---|---|---|
| S1 | 主数据分类与归属 | 治理画像唯一真源为 schema 顶层 `master_data_profile` 块；`semantics.category` + `bo_capabilities.yaml` 是 BO 能力类型真源，两者正交；除纠正明显误标（`inventory_balance`：master_data→fact）外不批量改写历史 category | `meta/core/masterdata_registry.py` + `meta/config/bo_capabilities.yaml` |
| S2 | 组织 | `org`（安全/运营组织）与 `org_unit`（HCM 人事组织，经 `security_org_id` 映射）并存，不合并、不双写；权限/审批读 `org`，人事组织归属读 `assignment.org_unit_id`（`org_unit`）；`employee.org_id` 保持法人雇主语义（指向 `org`），不等于人事组织 | `org.yaml` / `org_unit.yaml` / `employee.yaml` / `assignment.yaml` |
| S3 | 组织职能 | `org_functions` 唯一载体；补齐 schema 登记，不新建第二张组织职能表 | `org_functions.yaml`（新增登记） |
| S4 | 门店经营与履约 | `store_profiles` 是 POS/零售经营属性真源；`location_fulfillment_profile` 是履约策略真源；均以 `location_id` 关联，不互相复制经营/履约字段 | 两对象 `master_data_profile.owner` 分别为 `masterdata.retail`、`masterdata.warehouse` |
| S5 | 费率家族 | 四套对象按用途分工、不合并：`rate_table/rate_record/rate_type`（通用定价/运价计算）、`rate_card/rate_card_line`（供应商人员费率卡）、`resource_rate`（资源费率）、`piece_rate_rule`（计件规则）；禁止新建第五套通用费率表 | 各服务只读各自对象 |
| S6 | 技能与派工要求 | `skill` 是技能目录唯一真源；`skill_requirement` 只服务 HCM 岗位/人员资格（scope 不含工序）；工序技能/设备要求唯一真源为 `operation_resource_requirement`（`required_skill_id + min_level`）；人员持证唯一真源为 `person_skill`；`work_definition_operation` 不新增技能等级列 | `operation_resource_requirement.yaml` / `skill_requirement.yaml` |
| S7 | 日历/班次 | `calendar` + `calendar_shift` + `shift` 定义作业日历/班次模板；`resource_availability` 是资源可用性真源；`attendance_shift_pattern`/`employee_shift_assignment` 是员工排班；`store_calendars` 是门店营业日历；对象不合并，跨对象只用 id 弱引用 | 各域对象；调度校验沿用 PE-M7（无日历 fail-open） |
| S8 | 资质家族 | `supplier_qualification`、`carrier_qualification`、HCM `qualification_*` 各自真源；不建通用 qualification 表；到期/预警/停用字段命名与状态语义对齐 | 三域各自 schema + 测试 |
| S9 | 原因码 | `reason_code` 是全局业务原因字典唯一真源（scope 含 production/quality/wms/transport/common）；`lock_code` 等域内硬枚举仅表达域状态，不复制 `reason_code`；自由文本（如 `pause_reason`）只作备注/瞬时状态，不视为主数据维度 | `reason_code.yaml` + `meta/core/reason_code_ref.py` |
| S10 | 审计/事件 | 主数据变更审计继续走既有 `audit`/BO 通用管线；变更事件关键字段以 `master_data_profile.change_fields` 为唯一真源，`master_data_change_service` 不得再维护第二张硬编码 `MASTER_DATA_KEY_FIELDS` 映射 | `master_data_change_service.py`（派生） |
| S11 | 种子/参考值 | 种子真源继续为 `meta/seeds/*.yaml` 或 schema `seeds`；`masterdata_registry` 只是只读清单，不承载任何业务值 | `meta/seeds/` |
| S12 | 跨域读取 | 主数据跨域消费只读服务/解析器，不复制主数据字段到交易表（交易快照按既有 spec 例外：如工单工序快照、检验行快照） | 见 §1.3 服务例外 |
| S13 | 主数据变更事件字段 | `master_data_profile.change_fields` 是事件/分发关键字段唯一真源；缺省=CDE 字段；事件类型 `masterdata.changed.v1` 与载荷五键契约不变 | `meta/services/master_data_change_service.py` |
| S14 | 对象标识 | 一切登记/必填清单/事件映射使用 schema `id`（如文件 `items.yaml` → id `item`，`tax_code.yaml` → id `tax_code`）；文件名仅作路径，禁止按文件名拼对象 id | `meta/core/masterdata_registry.py` |
| S15 | `mastered_by.compose` 可执行性 | `most_recent` 仅在对象实际有 `updated_at`/`modified_at`/`version` 字段时允许（其余 6 个首批对象无该字段，只能用 `tiebreaker_keep_local` 或明确非 `*` 的 source）；lint 强校验，禁止“声明了但永远不命中”的假 compose | `lint_metamodel.py` + schema |
| S16 | 约束与 DQ 分工 | schema constraints/indexes 是写入口硬约束真源；`meta/quality/rules/*.yaml` 是只读观测规则真源（用于周期扫描/外部入口提示），不替代也不重复实现写约束；同一语义不得在服务层再造第三份；`master_data_profile` 不复制 DQ 规则 | `lint_metamodel.py` + `meta/core/data_quality.py` |
| S17 | 检验计划行选择 | 计划与计划行解析唯一实现为 `work_definition_inspection_resolver`（`resolve_plan_lines_for_operation` + `resolve_plan_lines_for_plan`）；`quality_inspection_service._plan_lines` 必须委托解析器，禁止保留第二份 SQL/排序 | `work_definition_inspection_resolver.py` + `quality_inspection_service.py` |
| S18 | 派工校验 | `resource_assignments` 的写前校验唯一实现为 `validate_assignment`；`ResourceCapabilityGuardInterceptor`（priority 52）只负责 `resource_capabilities`，`ResourceAssignmentGuardInterceptor`（priority 58）只负责 `resource_assignments`；`resource_assignment.yaml` 不新增同义 YAML guards，避免双重校验 | `resource_matching_service.py` + `wiring.py` |
| S19 | 登记派生数据 | `meta/generated/masterdata_registry.json` 是只读派生文件；范围/词表唯一声明在 `meta/config/masterdata_scope.yaml`（`required_first_batch` 只存 schema id）；禁止代码/工具为对象硬编码 domain/kind/owner/sharing；§2.4 表仅作评审快照，不被测试/运行时解析 | `meta/config/masterdata_scope.yaml` + `meta/core/masterdata_registry.py` + `meta/tools/masterdata_registry.py` |
| S20 | 组织职能枚举与写入口 | `org_functions.function_type` 值域唯一真源为 `meta/core/org_function.py`，YAML 不复制枚举清单；`org_function_service` 是唯一写入方（`skip_generic_api: true`），`is_primary` 唯一性只在服务层校验 | `meta/core/org_function.py` + `org_function_service.py` |
| S21 | 保存/导入校验入口 | 唯一键/索引校验唯一真源为 `business_key_resolver` + `metadata_driven_validator`/`action_executor`；BO 保存与 Excel 导入必须走同一校验链；`check_duplicates` 仅作为弱查重/预览只读能力，不形成第二套硬约束 | `business_key_resolver.py` + `metadata_driven_validator.py` + `import_export_service.py` |
| S22 | 租户作用域 | 新增主数据服务查询统一复用 `apply_tenant_scope` / `tenant_scoped_query` / `tenant_condition` 或已登记 scoped 包装；不新增裸 SQL 违规 | `tenant_sql_guard.py` / 既有头文件 |

### 1.2 跨域边界裁定表（不合并、只定 owner 与引用方向）

| 边界 | 真实源（owner） | 允许的跨域引用 | 禁止 |
|---|---|---|---|
| 组织 | `org` / `org_unit` 均由 masterdata.organization 主控（见 §2.4） | `org_unit.security_org_id → org`；`assignment.org_unit_id → org_unit`；`employee.org_id → org`（法人雇主） | 复制 org 字段到 org_unit；把 `employee.org_id` 当作人事组织 |
| 门店档案 | `store_profiles`（masterdata.retail） / `location_fulfillment_profile`（masterdata.warehouse） | 均引用 `location.location_id`；跨读通过服务 | 两表互相同步/复制字段 |
| 费率 | 见 S5 | 交易行引用 `rate_record/rate_card_line/resource_rate/piece_rate_rule` 的 id | 新建通用 `rate_*` 表或跨表写第二份费率 |
| 技能 | 见 S6 | MES 派工读 `operation_resource_requirement` + `person_skill`/`skill` | 在 `skill_requirement` 增加 operation scope 或复制 `min_level` |
| 日历/班次 | 见 S7 | 资源/员工/门店分别引用对应日历/班次 id | 合并为通用 `shift` 单表或复制日期区间到交易表 |
| 资质 | 见 S8 | 各域内引用各自 qualification 对象 | 建通用 qualification 表或跨域复制到期日 |
| 原因码 | `reason_code`（masterdata.platform，shared） | 业务表弱引用 `reason_code.code` + scope 校验 | 新建第二张全局原因码表；把域内状态码混入全局字典 |

### 1.3 服务层例外登记（必须逐条遵守）

| ID | 服务/拦截器 | 允许存在的理由 | 唯一性约束 |
|---|---|---|---|
| E1 | `ResourceAssignmentGuardInterceptor`（`meta/services/resource_matching_service.py`） | BO 写前拦截需要跨表校验技能、设备校准/寿命、班次/可用性/停机，无法用单表 YAML guard 表达 | `validate_assignment` 仍是唯一校验实现；拦截器只做参数映射与调用；不得复制规则 |
| E2 | `ProductionReportingService._report` 调用 `equipment_masterdata_service.record_life_usage` | 报工事务内累计设备寿命，需在同一事务读取 task/output/equipment | 只调用 `record_life_usage`；寿命累计算法/错误码只在 `equipment_masterdata_service`；仅 COUNT 组自动累计 |
| E3 | `QualityInspectionService.resolve_plan` / `_plan_lines` 调用 `work_definition_inspection_resolver` | 工序绑定解析需联查 approved 计划与工序/工艺绑定；无工序时也需要同一计划行投影，已有唯一解析器 | `resolve_plan_lines_for_operation` 与 `resolve_plan_lines_for_plan` 是唯一实现；质量服务只传参/过滤和委托；禁止复制 SQL/排序/租户条件 |
| E4 | `masterdata_registry` / `data_quality` / `master_data_change_service` 读注册表 | 登记清单、DQ 与变更事件映射属只读治理/派生能力；DQ 不阻断写入，登记门禁在 lint 阶段 | 不写业务表、不落新表；变更事件映射只读 schema `master_data_profile`，不回写 YAML |

### 1.4 MDM 审视（M1–M10）

| ID | 现有偏差/风险 | 本 spec 处理 |
|---|---|---|
| M1 | MDM 代码存在但 schema 0 个 `mastered_by`、0 个 `semantics.cde` | 首批 10 个对象强制声明 CDE + `mastered_by`，lint 校验 |
| M2 | DQ 仅 8 个文件 | 首批补 9 个对象规则文件（party 复用），共 10 个首批对象全覆盖 |
| M3 | `semantics.category` 不能识别主数据（`inventory_balance` 标为 master_data，且 BO 能力模型误判为类型 master_data） | 分类以 `master_data_profile` 为治理画像；`bo_capabilities` 仍是能力真源；修正明显误标（`inventory_balance`→`fact`）并审计 23 个 category=master_data 对象 |
| M4 | 50 个 schema 缺 `ui_view_config`，含 rate_card 等 | 首批对象强制存在；补齐 §2.4 列出的缺口；禁止 `[...]` 占位 |
| M5 | `org_functions` 未登记 YAML | 新增 `org_functions.yaml`（含 exempt 理由、deletion_policy、ui） |
| M6 | 主数据模块域与业务域混杂（resource/calendar 在 P06，reason_code 在 P01） | 使用 `master_data_profile.domain` 表达业务主数据域；不改 layering |
| M7 | 跨域同名主数据容易造第二真源 | §1.2 边界裁定 + §3 EM-P1-1 测试/文档校准 |
| M8 | 校验/生命周期最后一公里未接线 | §3 EM-P1-2/3/4 接线，测试锁定 |
| M9 | `master_data_change_service.MASTER_DATA_KEY_FIELDS` 硬编码且含过期实体名 `tax`（schema id 为 `tax_code`），与新增 `master_data_profile` 分类形成双真源 | §1.5 V1 + EM-P1-5：迁移为 `master_data_profile.change_fields`，删除硬编码映射，`tax`→`tax_code` |
| M10 | `_plan_lines` 与 `work_definition_inspection_resolver` 各自实现计划行 SQL/排序/租户条件；`mastered_by` 模板未校验时间戳字段是否存在 | §1.5 V2/V4 + EM-P0-3 / EM-P1-4 收敛为唯一实现 |

### 1.5 单一事实规范复核发现（SSOT Audit，2026-12-18）

| ID | 复核发现（代码/元数据证据） | 风险 | 本 spec 修正 |
|---|---|---|---|
| V1 | `meta/services/master_data_change_service.py` 硬编码 `MASTER_DATA_KEY_FIELDS`（8 个实体），其中键 `tax` 与 schema `id: tax_code` 不一致；且多个旧映射字段在当前 schema 不存在（`customer_account.status/credit_limit/payment_term_id`、`vendor_account.status/payment_term_id`、`item.uom_id`、`tax.rate`），`changed_key_fields` 会静默忽略导致事件实质失效 | 两套分类/关键字段，多个主数据事件字段永不命中；新增主数据对象漏配事件 | 增加 `master_data_profile.change_fields`；覆盖原 8 个实体（含 `uom`，`tax`→`tax_code`）并按当前 schema 校准有效字段；`MASTER_DATA_KEY_FIELDS` 改为从 registry 派生/兼容 facade；EM-P1-5 |
| V2 | 10 个首批 CDE 对象中只有 `employee/resource/work_definition/reason_code` 有 `updated_at`；`party/items(实际 id=item)/location/org/org_unit/equipment` 无 `updated_at` | 统一声明 `compose: [most_recent, ...]` 会永远不命中 `most_recent`，冲突语义虚假 | §2.5 按对象区分 compose；`lint_master_data` 增加“`most_recent` 需存在时间戳字段”校验；EM-P0-1/3 |
| V3 | 旧 spec 把 `REQUIRED_FIRST_BATCH` 与词表放代码常量，且 §2.4 表列 domain/kind 等；若代码再存映射即出现多份真源 | 改一行 YAML/新增域需改代码/文档，易漂移 | 已由 MDS3 进一步升级：词表+范围移到 `meta/config/masterdata_scope.yaml`；§2.4 仅评审快照且不被测试解析；domain/kind/owner/sharing 唯一真源在 YAML；EM-P0-1/2 |
| V4 | `quality_inspection_service._plan_lines()` 自带一套 `inspection_plan_lines JOIN inspection_characteristics` SQL、排序、租户条件；`work_definition_inspection_resolver` 是另一套查询/排序 | 工序绑定与常规计划行可能返回不同字段/顺序；租户条件分叉 | resolver 新增 `resolve_plan_lines_for_plan(...)`，把字段投影/排序/租户条件收进同一模块；质量服务 `_plan_lines` 委托；EM-P1-4 |
| V5 | `master_data_change_service` 已存在且发布 `masterdata.changed.v1`；新 spec 原未纳入 SSOT/测试范围 | 新增主数据治理画像后事件覆盖不一致 | 纳入 E4/S10/V1/EM-P1-5；保持事件载荷契约与测试回归 |
| V6 | `org_functions` 表无 `tenant_id`、`is_primary` 唯一性在服务层；`function_type` 枚举在 `meta/core/org_function.py` | 若 schema 复制枚举/加通用 API 会形成双写/绕开联动 | §2.4 模板明确 `tenancy: exempt`、`skip_generic_api: true`、不复制枚举、单 writer |
| V7 | `ResourceCapabilityGuardInterceptor` 已存在（priority 52，对象 `resource_capability`）；`resource_assignment.yaml` 当前无 guards；`resource_matching_service.validate_assignment` 已实现全部校验 | 若再加 YAML guard/interceptor 内重写规则会双重校验或优先级漂移 | §1.3 E1/S18：52/58 分离；拦截器只做参数映射，不复制规则；不加同义 YAML guards |
| V8 | `equipment_masterdata_service.record_life_usage` 是唯一 `life_used` 写路径；`production_reporting_service` 无调用 | 寿命投影长期不更新；若报工服务直接 UPDATE 则绕过错误码/预警 | §1.3 E2 + EM-P1-3：报工仅算 delta 并调用服务；表决/阈值/错误码留在服务 |
| V9 | `check_duplicates` 目前主要被 `api/bo/actions.py` 预览端点调用；硬唯一通过 `business_key_resolver` + `metadata_driven_validator`/`action_executor` 校验；两者不是一套调用链 | 头部产品要求写前/导入同一校验；当前可能出现“预览提示但保存/导入行为不一致” | S16/S21 + EM-P1-6：先审计验证 BO 保存与 `import_cascade` 是否都走 `metadata_driven_validator`/action_executor；缺口则收敛调用链，不复制规则、不新建表 |
| V10 | DQ 规则与 schema required/unique 语义有重叠（如 party.yaml） | 若把 DQ 当写校验或反过来会形成两套口径 | 明确 schema=写约束真源、DQ=只读观测真源；DQ 闭集不扩展；EM-P0-3 测试 |
| V11 | 旧 `MASTER_DATA_KEY_FIELDS` 以对象名做键，但 schema id 与文件名不完全一致（`items.yaml`→`item`；`tax_code.yaml`→`tax_code`） | 文件/对象混用导致漏映射或错误键 | S14：所有工具/事件/必填清单按 schema id；测试覆盖 `item`、`tax_code`、`uom` |
| V12 | 新增 `master_data_profile` registry/manifest 与现有 schema 生成物、租户清单生成物并存 | 若各工具自行扫描 YAML/写缓存会不一致 | 统一从 `yaml_loader.load_all_objects()`/registry 读取；manifest 只读派生；不允许工具各自维护对象 Map |

### 1.6 元数据模型驱动审视（MDS1–MDS12，2026-12-18）

> 审视基准：模型/能力分类与规则应尽量来自声明式元数据与同一生成器，不在 Python 复制规则或对象清单；运行时能力、治理分类、写校验、DQ、派生清单各守其位。

| ID | 审视发现 | 风险 | 修正落点 |
|---|---|---|---|
| MDS1 | 平台已有 `meta/config/bo_capabilities.yaml` → `bo_category`/BO 能力类型模型，`categories: [core_entity, master_data]` 已定义 `master_data` 类型能力（events=change、允许状态 active/inactive、generic_crud allowed）；`MetaObject` 也已有 `is_master_data()`（基于 `bo_category`）与 `mastered_by` 字段 | 新块若也叫 `master_data` 且声称“主数据分类唯一真源”，会与既有 BO 类型/能力模型冲突；实现者可能误以为 profile 授权 generic CRUD/events | 顶层块改名为 `master_data_profile`（治理画像）；明确与 `bo_category`/`is_master_data()` 正交、不参与 BO 能力推导；新增 `MetaObject.is_masterdata_governed()`；lint L11 校验能力类型兼容（§2.6） |
| MDS2 | `inventory_balance.yaml` 的 `semantics.category: master_data` 经 `bo_capabilities.yaml` 解析为类型 `master_data`，意味着允许通用 CRUD、`events=change` 且仅 active/inactive 状态；但它是库存余额事实 | 元数据驱动的 BO 能力模型会错误授权交易事实；同类错误会污染能力矩阵/脚手架检查器 | 新增 task 修正 `inventory_balance` → `semantics.category: fact`（类型 `transaction`）；审计 23 个 `semantics.category=master_data` 对象；重生成并检查 `bo_capability_matrix.yaml` |
| MDS3 | 原计划把 `kinds/domains/sharings/required_first_batch` 写成 `meta/core/masterdata_registry.py` 代码常量 | 新增主数据域/范围需改 Python；代码成为第二真源，违反“新增类型只改元数据”的平台约定（参见 `bo_capabilities.yaml` 顶部注释） | 新增声明式配置 `meta/config/masterdata_scope.yaml`（`version/kinds/domains/sharings/required_first_batch`）；代码只加载/校验配置，不再含域清单/对象 id 常量；§2.4 仅文档快照 |
| MDS4 | 新元数据若只落入 dataclass + lint，前端/元数据接口/导出看不到 | 模型驱动的 UI/工具无法消费 profile；只有后端知道 | `MetaObject.master_data_profile` 解析 + `declaration_schema` 识别 + `bo_framework._build_schema` 输出 `master_data_profile` + registry 派生；测试覆盖 schema API 输出 |
| MDS5 | 旧 §2.6 L10/测试计划要求“与 §2.4 Markdown 表对比” | 让文档成为机器真源，改动 Markdown 会破坏测试；与元数据驱动相反 | 机器真源固定为 YAML profile + `masterdata_scope.yaml` + 生成 manifest；§2.4 由人评审；测试不解析 Markdown，L10 改为 config/manifest/源码无硬编码检查 |
| MDS6 | 旧 §2.6 L9 以 `org_functions` 对象名做特殊 lint | 对象特殊逻辑藏在通用 lint，新增同类对象需改代码 | L9 改为通用断言：`tenancy: exempt` ⇒ 非空 `tenancy_reason`；`skip_generic_api: true` ⇒ ui 至少 list+detail；`org_functions` 表列/枚举一致性放对象级测试；`org_functions.yaml` 补全 `semantics.category: master_data`、字段语义/UI（不用占位符） |
| MDS7 | E1 资源分配写前校验是跨表服务规则，平台当前无“声明式 service guard 绑定”语法；若为它新增顶层 `dispatch_validation` 元数据块会扩出第二套 grammar | 为元数据驱动而造新语法，框架/文档/工具成本大于收益，且可能与 `guards` 混淆 | 保持 E1 服务例外（S18/E1）；不新增 `dispatch_validation` 元数据块；校验规则唯一在 `validate_assignment`；仅用测试锁定 wiring 注册与策略参数 |
| MDS8 | 主数据变更事件字段原先由代码字典维护（已由 V1/EM-P1-5 发现） | 规则不在模型内 | `master_data_profile.change_fields` 驱动；缺省 = CDE；事件服务为只读消费者 |
| MDS9 | 存在 4 种校验层次（field constraints/indexes、YAML guards、服务拦截器/服务规则、只读 DQ rules） | 规则若放错层会重复实现或绕过；元数据驱动要求规则归属清晰 | §2.1/§2.5/§1.3 固化分层：单表硬约束在字段/indexes；单表跨字段/枚举一致性在 YAML guards；跨表写前校验在服务例外 E1/E2/E3；DQ 只读观测在 `quality/rules`；禁止跨层复制 |
| MDS10 | 原 `org_functions.yaml` 模板只给字段名注释和 `ui_view_config: [...]` 占位 | 元数据不完整会导致无法通过 `validate_ui_view_config`/能力矩阵/审计要求；运行时靠猜 | 模板按平台已有 schema 补齐 `semantics`、字段 `type/required/description/semantics/ui`、`deletion_policy`、`ui_view_config` list/detail（按 `validate_ui_view_config` 规则）；禁止占位符 |
| MDS11 | 新增 profile 块/修正 category/新增 org_functions 会改变生成物（schema DDL 快照、租户清单、能力矩阵、registry manifest） | 生成物漂移或手工改生成文件 | 明确生成器顺序：`sync_schema --generate`（SQLite/PG）→ `gen_tenant_tables` → `gen_uid_type_codes` → `gen_capability_matrix --generate` → `masterdata_registry --generate`；全部 `--check` 0 漂移；不手改生成物 |
| MDS12 | 头部产品要求的审批/生效期/AI 治理若都塞入本轮元数据块，会扩 grammar 且偏离本轮 0 迁移 | 过度建模、spec 失焦 | 本轮只引入 `master_data_profile` 与 `masterdata_scope.yaml` 两个声明面；审批/生效期/AI 留 EM-P2-4~6 独立评估，不新增元数据键 |

---

## 2. 元数据模型规范

### 2.1 `master_data_profile` 顶层块

```yaml
master_data_profile:
  kind: core            # core | business | reference | configuration
  domain: party         # §0 闭集
  owner: masterdata.party
  sharing: tenant       # tenant | shared
  change_fields:         # 可选；省略时默认取该对象 cde_fields
    - code
    - name
    - status
    - org_id
```

> **元数据定位（MDS1）**：`master_data_profile` 只是主数据**治理画像**；BO 运行能力类型仍唯一由 `semantics.category` + `bo_capabilities.yaml` → `bo_category` 决定，`MetaObject.is_master_data()` 语义不变。profile 不授权/禁止 generic CRUD、不改变状态机、不改变 BO 事件类型；`org_functions` 等对象需显式保持两者一致（§2.6 L11）。

声明式范围配置 `meta/config/masterdata_scope.yaml`（机器真源，替代代码常量；`masterdata_registry` 加载并校验）：

```yaml
version: 1
kinds: [core, business, reference, configuration]
domains: [party, item, location, organization, workforce, finance, manufacturing,
          asset, quality, warehouse, transport, retail, procurement, contract,
          platform_reference, configuration]
sharings: [tenant, shared]
required_first_batch:   # 仅 schema id，不含 domain/kind/owner/sharing
  - party
  - item
  # ... 与 §2.4 对象集合一致（由 §2.4 评审后录入一次，此后以本配置为机器真源）
```

约束（`declaration_schema.py` + `lint_metamodel.py` + 测试）：

- 顶层键 `master_data_profile` 只允许 5 个子键 `kind/domain/owner/sharing/change_fields`；缺必填键/未知值 → 声明违规；
- `kind`、`domain`、`sharing` 必须命中 `meta/config/masterdata_scope.yaml` 闭集（代码不内联词表）；
- `required_first_batch` 只存 schema id；`masterdata_registry` 从配置读取并校验；§2.4 仅评审快照，运行时/测试不解析 Markdown；
- `change_fields` 若提供必须是非空字符串列表、无重复、均为该对象存在且非 virtual/非主键/非审计时间字段的字段 id；允许包含非 CDE 的业务字段（如 `status`、`org_id`）；缺省时等价于该对象全部 `semantics.cde: true` 字段；
- `sharing: shared` 的表必须命中 `meta/core/tenant_tables_generated.py` 的 `SCHEMA_SHARED_TABLES`（或 schema `tenancy: shared`）；
- `sharing: tenant` 的表不得命中 `SCHEMA_SHARED_TABLES`（`tenancy: exempt` 允许，如 `org_functions`）；
- 声明了 `master_data_profile` 的对象必须有 `ui_view_config`（否则 lint/测试失败）；`skip_generic_api: true` 的对象至少 list + detail，且**不得**出现 `[...]` 占位；
- `master_data_profile` 块不进入物理 DDL、不新增表列、不改变既有 API 业务载荷；但元数据 schema 输出（`bo_framework._build_schema`）必须包含该块（只读治理信息）；
- **所有运行时消费者（registry、变更事件、lint、schema 元数据、测试）只读 schema 的 `master_data_profile` 块，不得再建对象→元数据的硬编码映射。**

### 2.2 解析/加载落点

- `meta/core/models.py`：`MetaObject` 增加 `master_data_profile: Dict[str, Any] = field(default_factory=dict)`（**不改**既有 `bo_category` / `is_master_data()` 能力语义；新增 `is_masterdata_governed()` 读取 profile；字段命名避免与方法冲突）；
- `meta/core/declaration_schema.py`：
  - `_BO_KEYS` 增加 `"master_data_profile"`；
  - `KNOWN_KEYS['master_data_profile'] = frozenset({"kind", "domain", "owner", "sharing", "change_fields"})`；
  - `validate_declaration` 对 `master_data_profile` 调用 `validate_keys('master_data_profile', ...)`；
- `meta/core/yaml_loader.py::parse_meta_object`：解析 `master_data_profile`（缺省 `{}`；非映射/非法值在加载期报错），并写入 `MetaObject.master_data_profile`；
- `meta/core/bo_framework.py::_build_schema`：schema 元数据输出增加 `master_data_profile`（只读原样块，与 `bo_category` 并列），确保前端/元数据接口/导出可见；
- `meta/tools/lint_metamodel.py`：`lint_master_data` 增加 registry 校验（见 §2.6），保持 `--master-data` 入口；`lint_master_data` 同时校验 `change_fields` 引用与 `mastered_by.compose` 可执行性；
- `meta/services/master_data_change_service.py`：不直接读原始 YAML 文件，统一经 `meta.core.masterdata_registry` / `yaml_loader` 读取 `MetaObject.master_data_profile['change_fields']`；`MASTER_DATA_KEY_FIELDS` 仅作为兼容 facade（由 registry 派生，禁止手写第二份）；拦截器继续只依赖 `is_master_data_entity`/`changed_key_fields`。

### 2.3 登记清单生成物

- 新增声明式配置 `meta/config/masterdata_scope.yaml`（MDS3）：`version/kinds/domains/sharings/required_first_batch`；`required_first_batch` **仅** schema id，不含 domain/kind/owner/sharing；由加载器校验非空/无重复/字段类型，非法配置直接报错；
- 新增 `meta/core/masterdata_registry.py`：
  - `load_scope_config()`：读取并校验 `meta/config/masterdata_scope.yaml`；暴露 `kinds/domains/sharings/required_first_batch`（**不再有代码内联词表或对象常量**）；
  - `masterdata_change_fields(meta_obj)`：`meta_obj.master_data_profile['change_fields']` 优先；缺省返回 `cde_fields`；
  - `collect_registry(objects, scope)`：按 schema `id` 排序（非文件名），输出每对象 `id/file_name/table_name/bo_category/bo_type/kind/domain/owner/sharing/tenancy/ui_view_config/cde_fields/change_fields/dq_rules/mastered_by`；
  - `validate_registry(objects, rules, scope)`：返回违规列表（块缺失、枚举非法、必填对象缺失、shared 不匹配、缺 ui、CDE/mastered_by/DQ 不完整、`change_fields` 非法、对象 id 与文件名错配提示、`master_data_profile` 的 BO 类型不兼容）；
  - 仅提供派生与校验，不保存任何按对象硬编码的元数据 Map。
- 新增 `meta/tools/masterdata_registry.py`：
  - `--generate` 写 `meta/generated/masterdata_registry.json`（无时间戳，确定性排序；字段顺序固定）；
  - `--check` 重新生成后与文件比对，漂移 exit 1；同时校验 scope 配置合法；
  - 新增 `meta/generated/masterdata_registry.json` 纳入版本控制。
- 测试不依赖 `masterdata_registry.json` 的绝对时间；JSON 中不写运行时间。
- 文档 §2.4 仅为评审快照；**不被测试/工具解析**；机器真源为 YAML profile + `masterdata_scope.yaml`，人工评审变更后同步表格。

### 2.4 首批登记对象清单（`masterdata_scope.yaml.required_first_batch`；文档评审快照）

> 所有对象均须新增/补齐 `master_data_profile` 块；`owner` 默认按域；`sharing` 按实际表属性（示例：`reason_code` 为 `shared`；其余默认 `tenant`，以 `SCHEMA_SHARED_TABLES` 为准）。
> **对象标识以 schema `id` 为准**：表中列出的文件名去 `.yaml` 仅用于定位文件，其中 `items.yaml` 的 schema id 是 `item`，`tax_code.yaml` 的 id 是 `tax_code`；`masterdata_scope.yaml.required_first_batch`/事件/测试必须使用 schema id。

| domain | kind | owner | 对象（schema 文件名去 `.yaml`；括号内为 id 差异） |
|---|---|---|---|
| party | core | masterdata.party | `party`、`customer_account`、`vendor_account`、`carrier`、`supplier_qualification` |
| item | core | masterdata.item | `items`（id=`item`）、`item_group`、`item_uom_conversion`、`item_barcodes`、`item_listings` |
| location | core/business | masterdata.location | `location`、`location_class`、`location_format`、`container_type`、`lock_code`、`pack_spec` |
| organization | core | masterdata.organization | `org`、`org_unit`、`org_functions`（新增登记）、`position`、`job_family`、`job_grade` |
| workforce | core | masterdata.workforce | `employee` |
| finance | reference/configuration | masterdata.finance | `uom`、`currency`、`currency_rate`、`tax_code`、`tax_rate`、`payment_term`、`rate_table`、`rate_type`、`rate_record`、`rate_card` |
| manufacturing | core/business | masterdata.manufacturing | `resource`、`resource_group`、`work_definition`、`work_definition_operation`、`operation_resource_requirement`、`process_instruction`、`skill`、`skill_requirement`、`calendar`、`shift`、`calendar_shift` |
| asset | core/business | masterdata.asset | `equipment`、`measuring_point`、`equipment_bom_line` |
| quality | business | masterdata.quality | `inspection_plan`、`inspection_plan_line`、`inspection_characteristic` |
| warehouse | business | masterdata.warehouse | `inventory_policy`、`inventory_allocation_rule`、`fulfillment_source_profile`、`stock_segment_stocking_policy`、`location_fulfillment_profile` |
| transport | business | masterdata.transport | `transport_mode`、`transport_service`、`transport_zone`、`transport_lane`、`transport_equipment_group`、`carrier_capability`、`carrier_qualification`、`delivery_restriction` |
| retail | business | masterdata.retail | `store_profiles`、`store_calendars`、`member_tier`、`promotion_rules` |
| platform_reference | reference/configuration | masterdata.platform | `reason_code`、`document_type`、`number_sequence`、`control_parameter_def`、`resource_types`、`config_rule`、`workflow`、`task_kind_profile`、`dimension_object_mapping` |

**UI 缺口补齐（首批同时修复）**：`rate_card`、`resource_types`、`fulfillment_source_profile`、`inventory_allocation_rule`、`dimension_object_mapping`（以及登记过程中发现的任何 `master_data_profile` 缺 `ui_view_config` 对象）必须补 `ui_view_config`（至少 list + detail；非 `skip_generic_api` 对象同时补 form 字段；不得用 `[...]` 占位）。

**`org_functions.yaml` 登记要求**（复用 v073 已建表，不改表结构）：

```yaml
id: org_functions
name: 组织职能
table_name: org_functions
description: 组织承担的业务职能（org_id + function_type + 生效区间）
display_name_field: function_type
semantics:
  meaning: 组织职能
  category: master_data   # 与 bo_capabilities 的 master_data 类型一致；不授权 generic CRUD（skip_generic_api）
  aliases: [组织职能, org function]
tenancy: exempt
tenancy_reason: 经 org_id 按组织隔离（v073 表无 tenant_id，沿用 org 作用域）
skip_generic_api: true
skip_auto_menu: true
deletion_policy:
  id: restrict
  mode: restrict
master_data_profile:
  kind: business
  domain: organization
  owner: masterdata.organization
  sharing: tenant
# 字段必须完整声明 type/db_column/description/semantics/ui；禁止仅写 id 注释：
fields:
  - id: id
    name: ID
    type: integer
    db_column: id
    required: true
    unique: true
    description: 技术主键
    semantics: {primary_key: true, meaning: 自增主键}
  - id: org_id
    name: 组织
    type: integer
    db_column: org_id
    required: true
    description: 所属组织
    semantics:
      meaning: 组织引用
      display: {type: association, target_type: org, display_field: name}
    value_help:
      source: {type: bo, target_bo: org, value_field: id, display_field: name}
    ui: {widget: select, relation: org}
  - id: function_type
    name: 职能类型
    type: string
    db_column: function_type
    required: true
    description: 组织职能；值域真源 meta/core/org_function.py，YAML 不复制 enum_values
    semantics: {meaning: 组织业务职能}
    ui: {widget: text}
  - id: is_primary
    name: 主职能
    type: boolean
    db_column: is_primary
    default: false
    description: 同一组织最多一个主职能（服务层唯一校验，不在本表建部分唯一索引）
    semantics: {meaning: 是否主职能}
    ui: {widget: switch}
  - id: effective_from
    name: 生效开始
    type: datetime
    db_column: effective_from
    description: 生效开始时间
    semantics: {meaning: 生效起}
    ui: {widget: datetime}
  - id: effective_to
    name: 生效结束
    type: datetime
    db_column: effective_to
    description: 生效结束时间（含边界由服务口径决定）
    semantics: {meaning: 生效止}
    ui: {widget: datetime}
indexes:
  - {id: idx_org_functions_org, columns: [org_id]}
  - {id: idx_org_functions_type, columns: [function_type]}
  - {id: unique_org_type, columns: [org_id, function_type], unique: true}
relations:
  - org_functions_to_org    # org_id -> org.id
ui_view_config:
  version: 1
  list:
    columns: [org_id, function_type, is_primary, effective_from, effective_to]
  detail:
    tabs:
      - id: basic
        label: 基本信息
        fields: [org_id, function_type, is_primary, effective_from, effective_to]
```

> 说明：YAML 中 `type/db_column/索引/UI` 的具体形状以仓库现有声明校验器为准（实现时先复制 `org_unit.yaml` 同构写法并通过 `validate_ui_view_config`/schema lint）；禁止保留 `[...]` 占位。

### 2.5 首批 MDM 采用：CDE + `mastered_by` + DQ

对以下 10 个对象（对象名按 schema id/文件归属，`items` 的 id=`item`；`masterdata_scope.yaml.required_first_batch` 用 id）执行：

| 对象 | CDE 字段（`semantics.cde: true`） | 最小 DQ 规则（`meta/quality/rules/<object>.yaml`） | 时间戳字段（决定 compose） |
|---|---|---|---|
| `party` | `code`、`name` | 复用现有 `party.yaml`：code/name required、code unique | 无 |
| `item`（文件 `items.yaml`） | `code`、`name`、`base_uom` | code/name required、code unique | 无 |
| `location` | `code`、`name`、`location_class_id` | code/name required、location_class_id required | 无 |
| `org` | `code`、`name` | code/name required、code unique | 无 |
| `org_unit` | `code`、`name`、`security_org_id` | code/name required、code unique | 无 |
| `employee` | `employee_no`、`name`、`org_id`、`position_id` | employee_no/name required、employee_no unique | `updated_at` |
| `equipment` | `equipment_no`、`name`、`resource_id` | equipment_no/name required、equipment_no unique | 无 |
| `resource` | `code`、`name`、`resource_kind` | code/name required、code unique | `updated_at` |
| `work_definition` | `code`、`name`、`revision` | code/name required；revision 为 integer required | `updated_at` |
| `reason_code` | `scope`、`code`、`name` | scope/code/name required、scope+code unique | `updated_at` |

> DQ 规则文件名使用 **schema id**（例如 `meta/quality/rules/item.yaml` 而非 `items.yaml`，rule.object 同 id）；文件总数由 8 增至 17。

规则：

- `mastered_by` 每对象至少 1 条有效声明；`compose` 必须可执行：
  - 有 `updated_at`（或 `modified_at`/`version`）的对象：`source: "*"`, `compose: [most_recent, tiebreaker_keep_local]`, `on_conflict: manual`（身份码 `code`/`employee_no`/`equipment_no` 建议 `reject`）；
  - 无时间戳字段的对象（`party`、`item`、`location`、`org`、`org_unit`、`equipment`）：`compose: [tiebreaker_keep_local]`（或具体非 `*` 的 source + `[source, tiebreaker_keep_local]`，仅当来源实例可明确）；**禁止声明 `most_recent`**；`on_conflict` 身份码用 `reject`、非身份 CDE 用 `manual`；
  - 所有 `mastered_by` 字段必须在 CDE 清单内；`lint_master_data` 新增校验：`most_recent` token 至少要求对象存在 `updated_at`/`modified_at`/`version` 之一，否则报违规；
- `master_data_profile.change_fields`：本轮仅在此前已在 `MASTER_DATA_KEY_FIELDS` 的实体上声明以保 parity（见 EM-P1-5），其余首批对象可暂不写，默认按 CDE 生效；
- DQ 规则只用现有闭集 check（`required/unique/range/regex/enum_membership/referential_exists/not_null_rate/xref_snapshot_mismatch`），不得扩展 check 或写自由表达式；
- DQ 是只读扫描，不阻断写入、不改历史数据；`item_uom_conversion` 现有规则保留；schema constraints/indexes 是写入口硬约束真源，DQ 是观测规则，不互相替代；
- 现有 `mastered_by` lint 必须继续通过；不允许声明未标 `semantics.cde: true` 的字段。

### 2.6 元数据门禁与校验规则（`_masterdata_lint` 清单）

`lint_master_data` 在孩子/现有逻辑基础上新增以下断言，全部失败即违规：

| # | 断言 |
|---|---|
| L1 | `master_data_profile` 块存在且为 mapping；未知键失败；`kind/domain/owner/sharing` 合法 |
| L2 | `sharing` 与 schema 租户表真源一致（shared 必须 shared；tenant 不得 shared；exempt 允许） |
| L3 | 声明 `master_data_profile` 的对象必须存在 `ui_view_config`（skip_generic_api 对象至少 list+detail） |
| L4 | `masterdata_scope.yaml.required_first_batch` 每个 schema id 存在且已声明 `master_data_profile`；对象 id 按 schema id 匹配（非文件名） |
| L5 | 首批 CDE 对象至少 1 个 `semantics.cde: true` 字段、至少 1 条 `mastered_by`、且 `meta/quality/rules/<schema_id>.yaml` 存在且可加载 |
| L6 | `mastered_by`: 字段存在、非 virtual、CDE=true；`compose` 非空、token 闭集、无重复；`source='*'` 时不得以 `source` 开头；`on_conflict` 闭集 |
| L7 | `mastered_by` 使用 `most_recent` 时，schema 必须有 `updated_at`/`modified_at`/`version` 字段（§2.5） |
| L8 | `master_data_profile.change_fields` 若声明：非空无重复、字段存在且非 virtual/非主键/非审计时间字段 |
| L9 | **通用声明一致性（不出现对象名硬编码）**：`tenancy: exempt` 必须有非空 `tenancy_reason`；`skip_generic_api: true` 必须有 `ui_view_config` 且至少 list+detail；声明 `master_data_profile` 时 `ui_view_config` 不得含 `[...]` 占位/空字段表；`org_functions` 表列/枚举不复制等对象级一致性放专门测试 |
| L10 | 范围/词表只来自 `meta/config/masterdata_scope.yaml`；`masterdata_registry --check` 对 manifest 漂移/配置非法失败；**不解析 §2.4 Markdown**；不允许代码/工具为单对象硬编码 domain/kind/owner/sharing/change_fields |
| L11 | **能力模型一致性（MDS1/MDS2）**：`master_data_profile` 对象必须能被 `bo_capabilities.yaml` 解析出合法 BO 类型，且类型不得为 `transaction` 或 `support`；仅声明 profile 不改变 `bo_category`/`is_master_data()`/能力矩阵；若语义实际是事务事实（如 `inventory_balance`）必须修正其 `semantics.category` 而不是登记为 profile |

---

## 3. 待办任务

### 3.1 P0：治理底座（本批必须完成）

#### EM-P0-1 主数据登记元数据与工具
- 文件：`meta/config/masterdata_scope.yaml`（新）、`meta/core/models.py`、`meta/core/declaration_schema.py`、`meta/core/yaml_loader.py`、`meta/core/bo_framework.py`、`meta/core/masterdata_registry.py`（新）、`meta/tools/masterdata_registry.py`（新）、`meta/tools/lint_metamodel.py`、`meta/generated/masterdata_registry.json`（生成物）
- 实现 §2.1–§2.3：
  - `meta/config/masterdata_scope.yaml` 声明词表 + `required_first_batch`（仅 schema id）；代码无内联词表/对象 id 常量；
  - `master_data_profile` 允许 5 键（含 `change_fields`）；`MetaObject.master_data_profile` 缺省 `{}`；保留 `is_master_data()`（能力语义），新增 `is_masterdata_governed()`；
  - `bo_framework._build_schema` 输出 `master_data_profile`（只读展示，与 `bo_category` 并列）；
  - `load_scope_config()` 校验配置（version/列表非空/无重复/类型）；`collect_registry` 输出含 `id/file_name/bo_category/bo_type/change_fields`；`validate_registry` 含 L1–L11（§2.6）；
- `meta/tools/lint_metamodel.py`：`lint_master_data` 增加 L1–L11（配置驱动、generic exempt/skip_generic_api 规则、能力类型兼容、change_fields、compose 时间戳可执行性），接入 `--master-data` 与“运行全部”；
- 新增 `meta/tests/test_masterdata_enterprise_registry.py`：
  - scope 配置缺失/非法词表/重复 id/对象 id 不存在 → 失败；配置为唯一机器范围真源；
  - 非法 kind/domain/sharing/owner、非映射 profile → 失败；
  - `change_fields` 非法字段/重复/virtual/主键字段 → 失败；省略时派生=CDE 字段；
  - `mastered_by` 对无 `updated_at` 对象声明 `most_recent` → lint 失败；有 `updated_at` 对象通过；
  - shared 与 tenancy 不一致 → 失败；通用 `tenancy: exempt`/`skip_generic_api` 规则通过，`org_functions` 不触发对象名特判；
  - 必填批次缺对象 / 缺 `ui_view_config` / UI 含占位符 → 失败；对象 id 按 schema id 校验（`item` 而非 `items`）；
  - `meta_data` schema API（`_build_schema` / 元数据接口）输出包含 `master_data_profile`；`is_master_data()` 行为不受 profile 影响；
  - L11：transaction/support 类型对象登记 profile → 失败；合法 master_data/config/document_* 类型通过；
  - 合法最小对象通过；registry `--generate` 后 `--check` 通过；JSON 无时间戳漂移；源码中无按对象硬编码 domain/kind/owner/sharing/change_fields（source 扫描断言）。
- 验收：`python -m meta.tools.masterdata_registry --check` exit 0；`python -m meta.tools.lint_metamodel --master-data` 无新增违规。

#### EM-P0-2 首批对象登记 + `org_functions.yaml` + UI 补齐 + category 清理
- 按 §2.4 为约 76 个对象补 `master_data_profile` 块（不改表结构）；对象 id 以 schema `id` 为准（`items.yaml`→`item`）；
- 新增 `meta/schemas/org_functions.yaml`（按 §2.4 完整模板与 v073 实际列）：`semantics.category: master_data`（与能力类型一致）、`tenancy: exempt` + 理由、`skip_generic_api: true`、`deletion_policy: restrict`、完整字段 semantics/ui、`ui_view_config` list/detail（无 `[...]` 占位）、不复制 `function_type` 枚举清单；
- 补 5 个缺 UI 配置对象的 `ui_view_config`（至少 list+detail；非 skip_generic_api 补 form；无占位符）；
- **元数据/能力一致性清理（MDS2）**：
  - 审计 `semantics.category: master_data` 的 23 个对象；将 `inventory_balance` 改为 `semantics.category: fact`（类型 `transaction`，只追加/只读），核对其相关测试/前端只读语义；
  - 对首批 76 个对象检查 `bo_capabilities.yaml` 解析类型：必须存在且不为 `transaction`/`support`（L11）；`work_definition_operation`/`process_instruction`/`inspection_plan_line` 等允许保持 `document_line` 类型（能力仍由 bo_capabilities 决定，profile 不改写类型）；
- 生成器按序执行（MDS11）：
  1. `python -m meta.tools.sync_schema --generate` 与 `--source postgresql`
  2. `python tools/gen_tenant_tables.py`（`org_functions` → exempt）
  3. `python tools/gen_uid_type_codes.py`（按需生成）
  4. `python -m meta.tools.gen_capability_matrix --generate`（category 修复后矩阵）
  5. `python -m meta.tools.masterdata_registry --generate`
- 测试：断言首批对象存在 `master_data_profile` 且通过 `validate_ui_view_config`；`org_functions.yaml` 字段与 v073 表列一一对应且不新增表/列；`inventory_balance` 类型为 transaction/只读且不再被能力矩阵计为 master_data；生成物 `--check` 全部一致；
- 验收：`validate_ui_view_config` 通过；`sync_schema --check --against snapshot`（SQLite/PG）0 漂移；`gen_tenant_tables --check`、`gen_uid_type_codes --check`、`gen_capability_matrix --check`、`masterdata_registry --check` 通过；不修改任何 baseline。

#### EM-P0-3 首批 MDM 采用（CDE/mastered_by/DQ）
- 按 §2.5 为 10 个对象补 `semantics.cde: true`、`mastered_by` 与 DQ 规则文件（`meta/quality/rules/<schema_id>.yaml`，如 `item.yaml`）；
- `mastered_by` compose 按 §2.5 时间戳规则声明：4 个有 `updated_at` 的对象用 `[most_recent, tiebreaker_keep_local]`；6 个无时间戳对象用 `[tiebreaker_keep_local]`（或非 `*` source + `source` token）；禁止对无时间戳对象声明 `most_recent`；
- 新增测试 `meta/tests/test_masterdata_enterprise_mdm.py`：
  - 10 个对象均有合法 `master_data_profile`/CDE/mastered_by/DQ 文件；compose 与时间戳匹配；
  - `lint_master_data` 返回 0 违规（针对首批集合）；
  - `load_rules()` 能加载全部规则（文件数 8→17），每条 rule 的 `object`/`field` 存在；
  - 内存样例跑 DQ 扫描：只读、报告结构正确、不写业务表；
  - schema 写约束与 DQ 规则语义分离：DQ 不注册到写校验链，约束不注册到 DQ loader；
- 验收：`lint_metamodel --master-data` 无新增违规；DQ 闭集校验通过；`declaration_gate` 不新增失败（既有 expense 基线除外）。

#### EM-P0-4 治理门禁集成
- 将 `python -m meta.tools.masterdata_registry --check` 纳入本 spec 验证流程/CI 说明；
- 确保 `python -m meta.tools.declaration_gate`、`python -m meta.tools.schema_lint` 不新增违规；
- 运行 `python tools/gen_uid_type_codes.py --check`、`python -m meta.tools.gen_capability_matrix --check`；生成物必须一致；
- 测试：新增 `meta/tests/test_masterdata_enterprise_gates.py` 或并入 EM-P0-1 测试，断言 registry/JSON/lint/UI config/能力矩阵/schema API 一致性及 L1–L11 全部失败用例。

### 3.2 P1：跨域边界与最后一公里接线

#### EM-P1-1 跨域边界文档校准 + 边界测试
- 按 §4 校准登记表在旧文档头部/目标章节添加修订注记（不重写历史结论）；
- 新增 `meta/tests/test_masterdata_enterprise_boundaries.py`：
  - `org_functions.yaml` 登记存在，`tenancy: exempt` + `skip_generic_api: true`；
  - `skill_requirement.scope_type` 枚举不含 `work_definition_operation`/工序 scope，`operation_resource_requirement` 存在 `required_skill_id`/`min_level`，`work_definition_operation` 无技能等级字段；
  - 四套 rate 对象各自存在且无跨表外键/重复字段名（至少断言 registry owner/domain 与对象清单）；
  - `store_profiles`、`location_fulfillment_profile` 均含 `location_id` 且无同名业务字段复制（用 schema 字段交集白名单断言）；
  - `reason_code` 是唯一 global reason 字典（无新增 `*_reason_code` 平级字典表）。
- 验收：测试通过；文档 diff 只含注记。

#### EM-P1-2 资源分配 BO 写前拦截器
- 在 `meta/services/resource_matching_service.py` 新增 `ResourceAssignmentGuardInterceptor(ServiceGuardInterceptor)`：
  - `objects=('resource_assignment',)`，`actions=('crud_create','crud_update')`，`guard_priority=58`；既有 `ResourceCapabilityGuardInterceptor`（priority 52）只负责 `resource_capabilities`，两者对象不重叠；
  - create：调用 `validate_assignment(..., skill_policy='block', enforce_equipment=True, enforce_availability=True)`；
  - update：仅当 `work_order_operation_id/resource_id/planned_start/planned_end/planned_qty` 变化时校验，传 `exclude_assignment_id=context.object_id`；仅 `status/source` 变化跳过（避免状态机操作被时间窗校验误拦）；
  - 支持 `context.data_source`（DataSource / sqlite conn）并保留 `validate_assignment` 现有默认兼容行为；若 DataSource 无 raw execute，则经 `meta/core/data_source_access` 适配一次性连接，禁止另写查询/校验；
  - **不复制校验规则**；异常转 `GuardResult.fail` / 业务错误码与 `ResourceMatchingError.code` 一致；**`resource_assignment.yaml` 不新增同义 YAML guards**；
- `meta/api/wiring.py` 在 `ResourceCapabilityGuardInterceptor` 注册后注册 `ResourceAssignmentGuardInterceptor`，并在注释写明优先级 58 及“不重复校验”依据；
- 测试 `meta/tests/service/work/test_masterdata_wiring.py`：
  - create 低技能资源 → `SKILL_BELOW_MIN_LEVEL` 阻断；
  - create 过期校准/寿命超限设备 → `EQUIPMENT_CALIBRATION_OVERDUE` / `EQUIPMENT_LIFE_EXCEEDED`；
  - create 班次外/停机 → `ASSIGNMENT_OUTSIDE_AVAILABILITY` / `EQUIPMENT_DOWNTIME_CONFLICT`；
  - 合法 create 成功；update 自身时间窗不误报冲突（exclude self）；仅状态更新跳过；
  - 断言同一次 create 只调用一次 `validate_assignment`（防止 YAML guard/interceptor 双校验）；
  - 回归：`meta/tests/service/resource/test_resource_matching_service.py`、`meta/tests/service/skill/test_skill_holding_adapter.py`、`meta/tests/service/work/test_work_execution_d_series.py` 通过。

#### EM-P1-3 报工自动累计设备寿命（COUNT 口径）
- 修改 `meta/services/production_reporting_service.py` 的 `_report` 成功路径（输出写入后、事务内）：
  - 读取 `production_task.resource_id`；无 resource 或 equipment 表/列缺失 → 直接跳过（fail-open，兼容精简夹具）；
  - 对 `equipment.resource_id = task.resource_id` 且配置了 `life_limit`、`life_uom_id` 的设备：
    - 解析 `uoms.uom_groups.code`；仅当组码为 `COUNT` 时自动累计；
    - `delta = int(sum(本次报工行 qty_good 之和))`，`delta >= 1` 才调用 `equipment_masterdata_service.record_life_usage(data_source, equipment_id, delta)`；
    - `TIME` 组或其他组不自动累计（仅保留服务手工接口）；
    - 报工服务不直接执行任何 `equipment` UPDATE；唯一写路径是 `record_life_usage`（S18/E2）；
  - 同一连接/事务内完成；不产生新迁移、不新增字段；设备更新失败按事务语义处理，缺表/缺列 fail-open。
- 测试（并入 `meta/tests/test_masterdata_enterprise_wiring.py` 或 MES followup 测试）：
  - `qty_good=3` 且设备 COUNT/limit=10 → `life_used` +3；
  - 多次报工累计；越过 warn / 达到 limit 返回对应标志；
  - 无资源、无设备、TIME 单位、缺表夹具 → no-op 且不破坏 D 系列既有报工测试；
  - 断言 production_reporting_service 无直接 equipment 写 SQL（代码/测试护栏）；
  - 回归 `test_work_execution_d_series.py`、`test_mes_execution_followup.py` 通过。

#### EM-P1-4 检验计划按工序绑定接入（解析唯一实现）
- 文件：`meta/services/work_definition_inspection_resolver.py`、`meta/services/quality_inspection_service.py`
- `work_definition_inspection_resolver` 增加共享查询契约（唯一 SQL/排序/租户条件实现）：
  - 保留 `resolve_plan_lines_for_operation(data_source, work_definition_operation_id)`：返回 `work_definition_id/operation_id/operation_lines/definition_lines/plan_ids`；仅 `inspection_plans.status='approved'`；`operation_lines` + `definition_lines` 排序 `(plan_id, line_no, id)`；
  - 新增 `resolve_plan_lines_for_plan(data_source, plan_id, work_definition_operation_id=None)`：返回该 plan 的计划行投影（字段包含既有 `_plan_lines` 的 `line_no/characteristic_id/override_*/uom_id/is_required/characteristic_code/characteristic_name/data_type/severity/target_value/lower_limit/upper_limit/default_uom_id`）；传 operation 时按工序/所属工艺绑定过滤，不传时返回该 plan 全部行；排序 `line_no`；内部复用同一行投影 helper 与租户 scoped 查询；
  - 缺表/缺列 fail-open 返回空列表；不引入裸 SQL（沿用 scoped helper 或 tenant_condition，通过 tenant 门禁）。
- `QualityInspectionService`：
  - `resolve_plan` 新增可选 `work_definition_operation_id=None`；不传保持现有行为；传入时调用 `resolve_plan_lines_for_operation(self.conn, ...)`，若 `plan_ids` 非空，候选限定在 `plan_ids` 中（保持原 priority/specificity 排序）；为空回退原按物料/供应商匹配路径；
  - `_plan_lines(plan_id, work_definition_operation_id=None)` 改为**薄委托**：调用 `resolve_plan_lines_for_plan(self.conn, plan_id, work_definition_operation_id)`；删除本地重复 SQL/JOIN/排序/租户条件（保留 `_snapshot_lines` 等后续转换逻辑）；
  - `insert_inspection` 增加可选参数 `work_definition_operation_id=None`，透传给 plan/line 解析；不传保持原契约与测试；缺失 binding 表 fail-open。
- 测试：`meta/tests/service/quality/test_inspection_plan_binding.py`（或现有质量测试文件扩展）：
  - 指定工序时只返回绑定到该工序/所属工艺的 approved 计划行，排除其他工序/未批准计划；
  - 不传参数时与既有测试一致；缺表/空绑定回退不报错；
  - 断言 `QualityInspectionService._plan_lines` 不再包含 `inspection_plan_lines` JOIN SQL（源代码扫描/行为测试），所有输出经 resolver；
  - 回归相关既有质量测试通过；租户门禁无新增违规。

#### EM-P1-5 主数据变更事件字段统一（消除硬编码映射）
- 文件：`meta/services/master_data_change_service.py`、`meta/services/master_data_change_interceptor.py`、相关 schema YAML、`meta/core/masterdata_registry.py`
- 将 `MASTER_DATA_KEY_FIELDS` 硬编码映射收敛：
  - 在首批登记对象上为原有 8 个实体声明 `master_data_profile.change_fields`（**以当前 schema 实际字段为准**，旧映射中不存在的字段不回填）：
    - `party`: `code,name,party_type,status,org_id`
    - `customer_account`: `relation_id,name,tax_classification_id,default_payment_term_id,default_incoterm_code,default_rate_table_id`（旧 `status/credit_limit/payment_term_id` 不存在，校准）
    - `vendor_account`: `relation_id,name,supplier_type,tax_classification_id,default_payment_term_id,default_outsourcing_location_id,invoice_match_mode`（旧 `status` 不存在，校准）
    - `item`（文件 `items.yaml`）: `code,name,item_type,base_uom,item_group_id,status`（旧 `uom_id` 不存在，校准为 `base_uom`）
    - `location`: `code,name,location_type,status,parent_id`
    - `uom`: `code,name,status`
    - `currency`: `code,name,status`
    - `tax_code`（修正旧 `tax` 键）: `code,name,tax_type,direction,tax_treatment,rounding,status`（旧 `rate` 不存在，校准）
  - `master_data_change_service` 通过 `masterdata_registry` / `yaml_loader` 读取对象 `master_data_profile`（惰性缓存，避免每事件重扫 YAML）：
    - `is_master_data_entity(entity)`：仅当对象声明 `master_data_profile` 且有效 `change_fields`（显式或默认 CDE）非空时返回 True；
    - `changed_key_fields(entity, old, new)`：只读取 schema 元数据派生的 `change_fields`，不再打印/维护第二份字段清单；
    - 清理手写 `MASTER_DATA_KEY_FIELDS` 字典字面量；如保留同名符号，只能是惰性只读映射视图（由元数据派生），测试/源码扫描确认无手写字面量；
  - 事件类型 `masterdata.changed.v1`、载荷五键 `{entity,id,version,changed_fields,org_id}`、幂等键 `entity:id:version`、`pending_distribution` 游标/去重语义**保持不变**；
  - 修正 `tax` → `tax_code` 后同步受影响测试/调用（旧事件若存在历史消费者须提供映射说明但不写第二份规则）。
- 测试：
  - `test_master_data_change_events.py` 回归通过；
  - 新增测试断言 8 个实体从 schema metadata 派生出的 `change_fields` 与期望一致；`item`、`tax_code`、`uom` 均能产生事件；非主数据/未声明对象不产生事件；修改 schema `change_fields` 无需改 Python 即生效；`MASTER_DATA_KEY_FIELDS` 不再是手写字典（源码扫描/反射检查）。
- 验收：事件回归通过；registry `change_fields` 与元数据一致；无第二份硬编码对象映射。

#### EM-P1-6 保存/导入校验入口统一（头部产品校验前置落地）
- 文件：`meta/api/bo/actions.py`、`meta/core/metadata_driven_validator.py`、`meta/core/action_executor.py`、`meta/services/import_export_service.py`、`meta/core/master_data.py`
- 目标：确认并收敛写入口，不新增表/不复制规则：
  - **硬约束**：BO 新建/更新与 `ImportExportService.import_cascade` 的行写入必须统一经 `business_key_resolver` + `metadata_driven_validator`（或 `action_executor` 同一校验链）；新增 `meta/tests/test_masterdata_enterprise_validation.py` 断言重复 CDE 唯一键（如 `party.code`、`item.code`、`tax_code.code`）在保存和导入两路径均被同一错误码/来源拒绝；若现有导入路径未走该链，则改为逐行经 action_executor/validator 写入，不另写 SQL 唯一判断；
  - **软查重**：`check_duplicates`（`lookup`/弱键）保持只读预览，不允许绕过硬约束；若导入结果当前无重复提示，可在导入结果增加 `duplicate_warning` 计数（只读、不阻断、不落表），复用 `check_duplicates` 与同一 `business_key_resolver`；
  - `mastered_by`/CDE 声明不影响普通写入；不改变现有权限/错误码契约（除修正 `tax`→`tax_code` 外）。
- 测试：保存/导入重复硬键拒绝；合法写入通过；弱键仅提示不阻断；既有 import/export 测试回归通过；无新增裸 SQL 违规。
- 验收：两路径校验同源；测试证明不会出现“预览 block、导入仍写入”或“保存 block、导入绕过”。

### 3.3 实施切片顺序与回滚策略

按依赖顺序分片提交（每片可独立回滚；**0 DB 迁移**）：

| 切片 | 内容 | 依赖 | 回滚/兼容 |
|---|---|---|---|
| S0 | 确认 D1–D7 | — | 不改代码 |
| S1 | EM-P0-1 元数据配置/块/registry/lint/API 暴露 | S0 | 纯增量，缺省 `{}`；旧 schema 行为不变；`masterdata_scope.yaml` 可回退 |
| S2 | EM-P0-2 首批登记/org_functions/UI + inventory_balance category 修正 + 生成 schema/tenant/capability/registry | S1 | 生成物可重生成；org_functions 仅登记不动产表，可删 YAML 回滚；category 修正随 EM-P0-2 整片回退 |
| S3 | EM-P0-3 首批 CDE/mastered_by/DQ | S1/S2 | 规则只读、无 DB 改动；若 lint 失败回退对应字段/规则 YAML |
| S4 | EM-P1-5 change_fields + 事件映射统一 | S1/S2 | 兼容 facade 兜底；可回退服务与 YAML 同片 |
| S5 | EM-P1-1 边界文档/测试 | S2 | 文档注记可回退 |
| S6 | EM-P1-2 分配拦截器 | S1 | 取消 wiring 注册即回滚；validate_assignment 默认兼容不变 |
| S7 | EM-P1-3 报工寿命累计 | S1 | 删除 hook 即回滚；无 schema/表变更 |
| S8 | EM-P1-4 检验解析唯一化 | S1 | `work_definition_operation_id=None` 保持旧行为；可回退委托修复 |
| S9 | EM-P1-6 校验入口统一 + 全量门禁/提交 | S1–S8 | 仅改调用链/测试，不改表；回退调用链即可 |

每片完成的固定验证命令（统一使用 `test.py`，禁 pytest L1）：

```powershell
python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/test_masterdata_enterprise_registry.py
python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/test_masterdata_enterprise_mdm.py
python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/test_masterdata_enterprise_boundaries.py
python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/service/work/test_masterdata_wiring.py
python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/service/master/test_master_data_change_events.py
python -m meta.tools.masterdata_registry --check
python -m meta.tools.lint_metamodel --master-data
python -m meta.tools.gen_capability_matrix --check
```

### 3.4 P2：后续路线（本 spec 不实施，登记 backlog）

| ID | 内容 | 说明 |
|---|---|---|
| EM-P2-1 | 全量主数据登记覆盖与对象分类审计 | 在首批之后按域补齐全部主数据 `master_data_profile`；禁止把交易对象登记为主数据；形成覆盖率门禁 |
| EM-P2-2 | 主数据生效期/版本/生命周期统一规范 | 明确 `revision`、`valid_from/valid_to`、`effective_from/to`、`status` 的适用对象与默认约定；先规范后 lint，不建通用表 |
| EM-P2-3 | 主数据分发/外部对照闭环 | 扩 `mastered_by`/CDE、`item_xref` alternative_keys、`mapping_profile.lookups`、watermark/分发；含 WMS P2 `functional_location`/`replenishment_policy`、商品 Q2/Q4/Q9/Q10 待决 |
| EM-P2-4 | 主数据变更审批 + 人工覆盖留痕（头部产品回填：SAP MDG CR / Semarchy override） | 复用既有 approval/audit/task，不建新表；为首批 CDE 对象登记变更审批模板，冲突人工覆盖记录“规则建议/人工值/理由/操作人”；评估通过后再写独立 spec |
| EM-P2-5 | 生效期/未来生效/批量变更先行对象（头部产品回填：Workday/Manhattan） | 仅对已有生效字段对象（`rate_record`、`location_fulfillment_profile`、`transport_lane`、`employee`、`org_unit` 等）先定语义/校验，不统一加列；批量变更后续按域评估 |
| EM-P2-6 | AI 辅助主数据治理红线（头部产品回填：Reltio FERN / Informatica AI / Ataccama） | 仅允许 AI 做 DQ 分诊/变更摘要/候选匹配建议；**禁止自动写入主数据**，必须人工确认+审计可回滚；暂不实现，列入后续研究 |

---

## 4. 旧文档校准登记表（EM-P1-1 执行）

| 旧文档 | 修订点 | 注记内容 |
|---|---|---|
| `spec-mes-masterdata-2026-11-24.md` + `spec-mes-masterdata-followup-2026-12-18.md` | 技能/日历/原因码边界 | 增加「EM-P1 边界注记」：工序技能要求真源 `operation_resource_requirement`；HCM `skill_requirement` 不含工序 scope；日历/班次不合并 |
| `spec-tm-masterdata-followup-2026-12-18.md` | 费率家族 | 注记 `rate_card` 为供应商人员费率卡，不是第二套运输 `rate_table` 真源 |
| `spec-wms-masterdata-followup-2026-12-18.md` | 原因码/锁码边界 + backlog | 注记 `lock_code` 为域内硬枚举，不并入全局 `reason_code`；`functional_location`/`replenishment_policy`/`inventory_locks.serial_id` 仍为 P2 backlog |
| `spec-item-master-data-2026-12-13.md` | 门店/listing 边界 + 待决 | 注记 `item_listings` 与 `store_profiles`/`location_fulfillment_profile` 边界；Q2/Q4/Q9/Q10 保持待决 |
| `spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md` + `research-hcm-m0-core-master-data-benchmark-2026-12-08.md` | org/org_unit、skill 边界 | 注记 `org` vs `org_unit` 双轨边界与 `skill`/`skill_requirement` owner |
| `spec-master-data-governance-2026-11-22.md` | 采用计划 + 事件字段 | 注记 MDM-P0/P1 能力由本 spec EM-P0 推动首批 schema 采用；FR-006 `MASTER_DATA_KEY_FIELDS` 迁移为 `master_data_profile.change_fields`（事件载荷/类型不变，`tax`→`tax_code`） |
| `research-master-data-landscape-2026-12-13.md` | org_functions 技术债 | 注记 G-B 由 EM-P0-2 补 `org_functions.yaml` 闭合（不改表/服务） |
| `industry-research-mdm-vendors-deep-dive-2026-11-22.md` + `industry-research-mdm-integration-fusion-2026-11-22.md` | 头部产品增量 | 注记本 spec §1.5/EM-P1-5/EM-P1-6/EM-P2-4~6 已吸收变更审批/覆盖留痕、校验入口统一、生效期先行、AI 红线结论 |

---

## 5. 待确认决策（实施前确认，默认值可直接采用）

| ID | 决策点 | 建议默认 | 影响 |
|---|---|---|---|
| D1 | `master_data_profile` 治理画像与范围配置 | 是；`master_data_profile` 只表达治理画像，不改变 `bo_category`/`is_master_data()`；`meta/config/masterdata_scope.yaml` 承载词表与 `required_first_batch`（只存 id）；仅修正 `inventory_balance` 等明显 category 误标 | EM-P0-1/2 |
| D2 | 首批 10 个 CDE 对象与字段清单 + compose 规则 | 按 §2.5；`most_recent` 仅用于有 `updated_at` 的对象；无时间戳用 `tiebreaker_keep_local`；`item` 使用 schema id | EM-P0-3 |
| D3 | 资源分配拦截器对 update 的校验范围 | 仅调度字段变化时校验；纯 status/source 更新跳过；create 全量校验；与 52 号能力守卫对象不重叠 | EM-P1-2 |
| D4 | 设备寿命自动累计口径 | 仅 `COUNT` 组按本次 `qty_good` 合计取整累计；`TIME` 组手工调用；无设备表 fail-open | EM-P1-3 |
| D5 | 检验计划工序绑定的回退策略 | 传入工序但 resolver 无绑定 → 回退原物料/供应商计划解析；有绑定 → 仅限定绑定 plan；无工序路径也委托 resolver | EM-P1-4 |
| D6 | `org_functions` 的 tenancy 与 UI | `tenancy: exempt` + `skip_generic_api: true`；仅补 registry 展示用 list/detail UI；不复制枚举 | EM-P0-2 |
| D7 | 旧 `MASTER_DATA_KEY_FIELDS` 归属与字段校准 | 迁移到 schema `master_data_profile.change_fields`；旧映射不存在字段按当前 schema 校准（不回填死字段）；旧常量只作派生兼容 facade，禁止手写第二份；`tax`→`tax_code`，事件类型/载荷/幂等键不变 | EM-P1-5 |
| D8 | 保存/导入校验入口统一范围 | 硬唯一统一走 `business_key_resolver` + `metadata_driven_validator`/action_executor；软查重只读提示不阻断；不新增表 | EM-P1-6 |

---

## 6. 全局验收矩阵（DoD）

| ID | 验收条件 | 证据 |
|---|---|---|
| AC-1 | `master_data_profile` 块解析/闭集校验生效；非法块加载/声明失败；旧未声明对象不受影响 | EM-P0-1 测试 |
| AC-2 | 首批约 76 个对象均有合法 `master_data_profile` 且均有 `ui_view_config`（无占位符）；`masterdata_scope.yaml` 为唯一范围/词表真源且 `required_first_batch` 只存 schema id；registry manifest `--check` 0 漂移 | EM-P0-1/2 测试 + 工具输出 |
| AC-3 | `org_functions.yaml` 登记完成，字段/索引/关系与 v073 表一致，不改表、不加迁移，tenancy exempt 有理由，skip_generic_api 与单 writer/枚举不复制 | schema diff + tenant check + 测试 |
| AC-4 | 首批 10 个对象 CDE/mastered_by/DQ 完整；compose 与时间戳字段匹配（无时间戳对象不声明 most_recent）；`lint_master_data` 对首批无违规；DQ 只读可加载 | EM-P0-3 测试 |
| AC-5 | 首批对象 UI 缺口补齐（至少 5 个已知对象），`validate_ui_view_config` 通过 | EM-P0-2 |
| AC-6 | 跨域 7 组边界文档校准完成；边界测试通过；无对象合并/无新增表 | EM-P1-1 测试 + diff |
| AC-7 | `resource_assignment` BO 拦截器阻断低技能/坏设备/不可用/停机分配，合法通过，update 不自撞，单次调用 validate_assignment；既有资源/技能/D 系列测试通过 | EM-P1-2 测试 |
| AC-8 | 报工 COUNT 设备寿命自动累计且不破坏既有报工；缺失设备/表 fail-open；TIME 不自动累计；报工不直接写 equipment | EM-P1-3 测试 |
| AC-9 | 检验计划解析支持工序绑定；不传参行为不变；缺表/无绑定回退；`_plan_lines` 无重复 SQL 且委托 resolver；既有质量测试通过 | EM-P1-4 测试 |
| AC-10 | `sync_schema --check --against snapshot`（SQLite/PG）0 漂移；`gen_tenant_tables --check`、`gen_uid_type_codes --check`、`validate_ui_view_config` 通过 | 命令输出 |
| AC-11 | `masterdata_registry --check`、`lint_metamodel --master-data`、`declaration_gate`、`schema_lint` 无本 spec 新增违规；L1–L11 已实现测试；`gen_capability_matrix --check` 通过 | 命令输出 + 测试 |
| AC-12 | 不修改 `layering_baseline.json` / `tenant_raw_sql_baseline.json`；新增代码/文件不产生租户原始 SQL 新违规或分层新违规 | tenant/layering 测试对比 |
| AC-13 | `docs/specs/INDEX.md` 已同步且本 spec 可检索 | `gen_specs_index.py` + diff |
| AC-14 | 测试唯一入口为 `test.py`（禁 pytest，L1）；提交后 `git log --oneline -1` 验证；不 push | 执行记录 |
| AC-15 | `MASTER_DATA_KEY_FIELDS` 硬编码消除；`master_data_profile.change_fields` 驱动变更事件；`item`/`tax_code`/`uom` 事件正确；`masterdata.changed.v1` 载荷/幂等/游标回归通过 | EM-P1-5 测试 + 源码检查 |
| AC-16 | BO 保存与导入硬约束同源（重复 CDE 唯一键同错误拒绝），软查重只提示不阻断；既有导入导出测试通过 | EM-P1-6 测试 |
| AC-17 | 主数据单对象元数据仅存于 YAML；registry/事件/测试均从元数据读取；无手写对象→domain/owner/change_fields 第二映射 | 静态检查 + 测试 |
| AC-18 | SSOT 复核 V1–V12 全部有对应任务/测试；`master_data_profile.change_fields`、校验入口、变更事件与现有 MDM 能力无冲突 | 评审 + 测试 |
| AC-19 | 元数据模型驱动复核 MDS1–MDS12 全部落地：profile 与 bo_capabilities 正交、`inventory_balance` 修正为 transaction、范围/词表来自 `masterdata_scope.yaml`、schema API 暴露 profile、lint L9 无对象名特判、L11 拒绝 transaction/support 对象、`gen_capability_matrix --check` 通过、无新增声明式 service-guard 语法 | EM-P0-1/2/4 测试 + 命令输出 |

---

## 7. 明确不做 / 后续

- 不新增主数据表/列/迁移；不建通用 qualification / rate / reason_code / calendar 合并表；
- 不实现 MDM-P2 `most_frequent`、分布式分发引擎、外部主数据同步；
- 不实现 WMS P2 的 `functional_location`、`replenishment_policy` 扩展字段与 `inventory_locks.serial_id`；
- 不改写历史 `semantics.category`、不修改既有 baseline；
- 不重写资源排程、设备寿命计算引擎、质量检验 P0 规则；本 spec 只补元数据与接线；
- 不实现完整主数据变更审批引擎/覆盖 UI（EM-P2-4 后续）；不统一全对象生效期/批量变更引擎（EM-P2-5 后续）；
- 不做 AI 自动写主数据（EM-P2-6 只做辅助建议与红线约束）；
- 不新增声明式 service guard 语法 / `dispatch_validation` 元数据块（E1 保持服务例外）；
- 不修改 `bo_capabilities.yaml` 类型模型，不让 `master_data_profile` 驱动 BO 运行能力/通用 CRUD/状态机；不做运行时热改模型。

---

## 8. 实施校准与偏差登记（2026-12-18 实施期）

### 8.1 关键结果

- **首批登记 74 个对象**（registry 对象数 = `masterdata_scope.required_first_batch` 74）：§2.4 清单 76 个减去 2 个纯配置文档（见 8.2）；`item` id 取 `items.yaml` 的 `item`，`item_barcode`/`item_listing`/`store_calendar`/`store_profile`/`promotion_rule` 等按 schema id 登记；74 个对象均有 `master_data_profile` 与 `ui_view_config`。
- **`org_functions.yaml`** 已登记：`id/org_id/function_type/is_primary/effective_from/effective_to` 与 v073 表列一致；`tenancy: exempt` + `tenancy_reason`，`skip_generic_api: true`，`deletion_policy` 映射 `mode: restrict`，`ui_view_config` list/detail；`function_type` 枚举仍唯一来自 `meta/core/org_function.py`，未复制到 YAML；未新增表/列。
- **MDM 首批 10 对象**：`party/item/location/org/org_unit/employee/equipment/resource/work_definition/reason_code` 均已补 `semantics.cde`、`mastered_by`、`master_data_profile.change_fields`（按需）与 DQ 规则文件（新增 9 个 + 既有 `party.yaml`，共 17 个文件；`load_rules()` 全部可加载）。`compose` 可执行性：`employee/resource/work_definition/reason_code` 使用 `[most_recent, tiebreaker_keep_local]`；其余 6 对象使用 `[tiebreaker_keep_local]`（注意 `audit_aspect` 注入的 `updated_at` 为 virtual 字段，不计为持久化时间戳）。`on_conflict` 使用闭集 `reject/accept_with_flag/manual`（身份代码字段 `reject`，其余 CDE `manual`）。
- **UI 缺口**：补齐 `rate_card`、`fulfillment_source_profile`、`inventory_allocation_rule`，并修复实施中发现的 `skill_requirement`、`workflow`（共 5 个 BO 对象）；`resource_types`、`dimension_object_mapping` 为纯配置文档，不属 BO，见 8.2。
- **category 审计**：`inventory_balance` `semantics.category: master_data → fact`（新增 `fact` 语义别名，类型 `transaction` 只读）；其余 category=master_data 对象保持历史分类不改写，治理画像由 `master_data_profile` 表达。为满足 L11（profile 对象 BO 类型不得为 `transaction`/`support`），校准 3 处能力类型：`org` `security_entity → core_entity`、`equipment_bom_line` `auxiliary → business_document_line`、`rate_table/rate_record/rate_type` `system_entity → business_config`；`rate_card` 保持 `business_object`（合法文档头类型）。
- **0 新表/0 新列/0 迁移**：`org` 改为 `core_entity` 后生成器不再新增 uid 列——将 `orgs` 加入 `UID_DENYLIST` 并重新生成 `uid_type_codes`（`gen_uid_type_codes --check` 通过）；`sync_schema` 生成物仅含既有对象索引自动推导（`idx_inventory_allocation_rules_priority`）与 `org_functions` 登记表/索引（表已存在于 v073，未新增迁移）。
- **L9/L11 与声明消费者**：`lint_master_data` 的 `tenancy: exempt`/`skip_generic_api` 检查限定在已登记 profile 对象（避免历史 schema 批量报错），`org_functions` 不依赖对象名特判；`MetaObject` 增加只读 `tenancy_reason`；`declaration_consumers` 登记 `master_data_profile` 及其 5 个子键消费者，`declaration_gate` 不新增未登记键。

### 8.2 偏差（需评审确认）

1. **`resource_types.yaml` / `dimension_object_mapping.yaml` 未登记**：两者是字典/映射型配置文档（无顶层 `id`/表/generic BO），挂载 `master_data_profile`/`ui_view_config` 会破坏现有权限维度解析器（`dimension_object_mapping` 还会触发无效索引生成）；为保持「0 迁移/不改消费者」将其移出 `required_first_batch` 与 registry（76→74），UI 缺口按 BO 对象口径为 5 个已补齐对象（含实施中新发现的 2 个）。后续如要纳入需单独改造其消费方并立 spec。
2. **报工设备资源取数校准**：`tasks` 表无 `resource_id` 列，任务调度资源在 `production_tasks.resource_id`；`_report` 在调用 `_accumulate_equipment_life` 时以 `task.resource_id` 优先、缺省回退 `production_tasks.resource_id`（不新增列）。
3. **检验计划绑定查询租户限定**：`inspection_plan_lines` 与 `inspection_plans` 均有 `tenant_id`，JOIN 查询不能使用非限定 `apply_tenant_scope`；resolver 改为按别名 `l.`/`p.` 使用 `tenant_condition`（DataSource 路径仍走 `tenant_scoped_query`），避免真实 schema 上的 `ambiguous column name: tenant_id`，同时保持精简夹具兼容。
4. **既有基线**：`schema_lint` 仍为 6 处既有 `carrier_qualification/transport_*` LINT-2 基线；`declaration_gate` 仍为 19 处既有 `expense_*` 基线（未登记消费者 0）；`layering_baseline.json`、`tenant_raw_sql_baseline.json` 未修改。
5. **org / org_unit / employee 引用口径校准**：§1.1 S2 与 §1.2 原写 `employee.org_id → org_unit` 与既有统一模型不符；依据 `spec-unified-resource-model-2026-11-01` FR-015、`spec-hcm-core-master-data-hire-transfer-exit-2026-12-08` M1/M2 与 `employee.yaml`/`assignment.yaml`，`employee.org_id` 是法人雇主（指向 `org`），人事组织归属是 `assignment.org_unit_id → org_unit`，权限投影映射走 `assignment.org_unit_id → org_unit.security_org_id → org`；本次仅校准文档与边界测试，不改表结构。另记：旧统一资源模型 FR-013 的 `resource_group.org_unit_id` 早于 HCM `org_unit` 表，其目标仍是 `org`（部门/团队级 org），与 HCM `org_unit` 同名不同表，后续若启用 `membership_source=org_unit` 需先明确口径。

### 8.3 新增/更新测试与验证

- 新增：`meta/tests/test_masterdata_enterprise_registry.py`、`test_masterdata_enterprise_mdm.py`、`test_masterdata_enterprise_boundaries.py`、`test_masterdata_enterprise_gates.py`、`test_masterdata_enterprise_validation.py`、`meta/tests/service/work/test_masterdata_wiring.py`、`meta/tests/service/quality/test_inspection_plan_binding.py`。
- 更新：`meta/tests/service/data/test_data_quality.py`（规则对象子集加入新增 9 个 DQ 对象）；11 份旧文档增加 EM-P1 边界注记；`docs/specs/INDEX.md` 由 `scripts/gen_specs_index.py` 同步。
- 验证命令（唯一入口 `test.py`，L1）：上述 7 个新测试文件 + `test_master_data_change_events.py`/`test_master_data.py`/`test_quality_inspection_service.py`/`test_resource_matching_service.py`/`test_work_execution_d_series.py`/`test_mes_execution_followup.py`/`test_data_quality.py` 全部通过；`python -m meta.tools.masterdata_registry --check`、`python -m meta.tools.lint_metamodel --master-data`、`validate_ui_view_config`、`gen_capability_matrix --check`、`gen_tenant_tables --check`、`gen_uid_type_codes --check` 通过；`sync_schema --check --against snapshot` 0 漂移（schema_lint 既有 6 处基线导致整体 exit 1，非本 spec 引入）。
