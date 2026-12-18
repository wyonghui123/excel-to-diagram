# 企业级主数据治理与跨域边界实施规格（EM-P0 / EM-P1）

> 状态：已细化，待实施（2026-12-18；v1.1 单一事实规范复核 + 头部产品研究回填）
> 范围：主数据登记元数据、MDM 首批采用、跨域边界裁定、最后一公里接线、变更事件/校验入口统一、治理门禁
> 上游研究：
> - `research-master-data-landscape-2026-12-13.md`（商业主数据全景）
> - `spec-item-master-data-2026-12-13.md` / `spec-mes-masterdata-followup-2026-12-18.md`
> - `spec-tm-masterdata-followup-2026-12-18.md` / `spec-wms-masterdata-followup-2026-12-18.md`
> - `spec-master-data-governance-2026-11-22.md`（MDM-P0/P1 设计）
> - `industry-research-mdm-vendors-deep-dive-2026-11-22.md` / `industry-research-mdm-integration-fusion-2026-11-22.md`（头部产品研究）
> - 2026-12-18「整体研究所有主数据」盘点结论（587 个 schema YAML，`mastered_by` 0、`cde` 0、DQ 8 个规则文件）
> - 2026-12-18「头部产品研究」增量结论（SAP MDG / Oracle EDM / Informatica / Reltio / Semarchy / Workday 等，已回填 §1.5、EM-P1-5/6、EM-P2-4~6）

---

## 0. 实现契约摘要（≤50 行）

```text
1. 本 spec 0 迁移、0 新表、0 新列；只改 schema YAML / core / services / tools / tests / docs。
2. 主数据分类不再依赖 semantics.category；新增 schema 顶层块：
     master_data:
       kind: core | business | reference | configuration
       domain: party | item | location | organization | workforce | finance |
               manufacturing | asset | quality | warehouse | transport | retail |
               procurement | contract | platform_reference | configuration
       owner: <稳定 owner key，如 masterdata.party>
       sharing: tenant | shared
       change_fields: [<可选：触发 masterdata.changed.v1 的字段；缺省=CDE 字段>]
3. 首批登记对象约 76 个（清单见 §2.4，以 schema id 为准，不以文件名为准）；
   所有 master_data 对象必须有 ui_view_config。
4. 首批登记对象必须声明 master_data 块；REQUIRED_FIRST_BATCH 只存 schema id，
   domain/kind/owner/sharing 只在 YAML；registry manifest 由工具生成并可 --check。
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
   - MASTER_DATA_KEY_FIELDS 硬编码改为 master_data.change_fields，修复 tax→tax_code；
   - BO 保存/导入入口校验统一走 business_key_resolver + metadata validator（不复制规则）。
9. 不修改 layering_baseline.json / tenant_raw_sql_baseline.json；
   不实现 MDM-P2 most_frequent、新分发引擎、WMS P2 functional_location/replenishment_policy。
10. 门禁：declaration_gate / schema_lint / validate_ui_view_config /
    sync_schema --check / gen_tenant_tables --check /
    masterdata_registry --check / master_data lint 全部通过（既有基线除外）。
```

---

## 1. 架构审视与边界裁定

### 1.1 单一事实审视（SSOT）

| ID | 单一事实 | 裁定 | 唯一实现/声明 |
|---|---|---|---|
| S1 | 主数据分类与归属 | 唯一真源为 schema 顶层 `master_data` 块；`semantics.category` 只表达对象形态，不作为主数据分类依据；不批量改写历史 category，仅新增/修订对象按形态取值 | `meta/core/masterdata_registry.py` |
| S2 | 组织 | `org`（安全/运营组织）与 `org_unit`（HCM 人事组织，经 `security_org_id` 映射）并存，不合并、不双写；权限/审批读 `org`，人员归属读 `org_unit`/`employee.org_id` | `org.yaml` / `org_unit.yaml` / `employee.yaml` |
| S3 | 组织职能 | `org_functions` 唯一载体；补齐 schema 登记，不新建第二张组织职能表 | `org_functions.yaml`（新增登记） |
| S4 | 门店经营与履约 | `store_profiles` 是 POS/零售经营属性真源；`location_fulfillment_profile` 是履约策略真源；均以 `location_id` 关联，不互相复制经营/履约字段 | 两对象 `master_data.owner` 分别为 `masterdata.retail`、`masterdata.warehouse` |
| S5 | 费率家族 | 四套对象按用途分工、不合并：`rate_table/rate_record/rate_type`（通用定价/运价计算）、`rate_card/rate_card_line`（供应商人员费率卡）、`resource_rate`（资源费率）、`piece_rate_rule`（计件规则）；禁止新建第五套通用费率表 | 各服务只读各自对象 |
| S6 | 技能与派工要求 | `skill` 是技能目录唯一真源；`skill_requirement` 只服务 HCM 岗位/人员资格（scope 不含工序）；工序技能/设备要求唯一真源为 `operation_resource_requirement`（`required_skill_id + min_level`）；人员持证唯一真源为 `person_skill`；`work_definition_operation` 不新增技能等级列 | `operation_resource_requirement.yaml` / `skill_requirement.yaml` |
| S7 | 日历/班次 | `calendar` + `calendar_shift` + `shift` 定义作业日历/班次模板；`resource_availability` 是资源可用性真源；`attendance_shift_pattern`/`employee_shift_assignment` 是员工排班；`store_calendars` 是门店营业日历；对象不合并，跨对象只用 id 弱引用 | 各域对象；调度校验沿用 PE-M7（无日历 fail-open） |
| S8 | 资质家族 | `supplier_qualification`、`carrier_qualification`、HCM `qualification_*` 各自真源；不建通用 qualification 表；到期/预警/停用字段命名与状态语义对齐 | 三域各自 schema + 测试 |
| S9 | 原因码 | `reason_code` 是全局业务原因字典唯一真源（scope 含 production/quality/wms/transport/common）；`lock_code` 等域内硬枚举仅表达域状态，不复制 `reason_code`；自由文本（如 `pause_reason`）只作备注/瞬时状态，不视为主数据维度 | `reason_code.yaml` + `meta/core/reason_code_ref.py` |
| S10 | 审计/事件 | 主数据变更审计继续走既有 `audit`/BO 通用管线；变更事件关键字段以 `master_data.change_fields` 为唯一真源，`master_data_change_service` 不得再维护第二张硬编码 `MASTER_DATA_KEY_FIELDS` 映射 | `master_data_change_service.py`（派生） |
| S11 | 种子/参考值 | 种子真源继续为 `meta/seeds/*.yaml` 或 schema `seeds`；`masterdata_registry` 只是只读清单，不承载任何业务值 | `meta/seeds/` |
| S12 | 跨域读取 | 主数据跨域消费只读服务/解析器，不复制主数据字段到交易表（交易快照按既有 spec 例外：如工单工序快照、检验行快照） | 见 §1.3 服务例外 |
| S13 | 主数据变更事件字段 | `master_data.change_fields` 是事件/分发关键字段唯一真源；缺省=CDE 字段；事件类型 `masterdata.changed.v1` 与载荷五键契约不变 | `meta/services/master_data_change_service.py` |
| S14 | 对象标识 | 一切登记/必填清单/事件映射使用 schema `id`（如文件 `items.yaml` → id `item`，`tax_code.yaml` → id `tax_code`）；文件名仅作路径，禁止按文件名拼对象 id | `meta/core/masterdata_registry.py` |
| S15 | `mastered_by.compose` 可执行性 | `most_recent` 仅在对象实际有 `updated_at`/`modified_at`/`version` 字段时允许（其余 6 个首批对象无该字段，只能用 `tiebreaker_keep_local` 或明确非 `*` 的 source）；lint 强校验，禁止“声明了但永远不命中”的假 compose | `lint_metamodel.py` + schema |
| S16 | 约束与 DQ 分工 | schema constraints/indexes 是写入口硬约束真源；`master_data.dq_rules` / `meta/quality/rules/*.yaml` 是只读观测规则真源（用于周期扫描/外部入口提示），不替代也不重复实现写约束；同一语义不得在服务层再造第三份 | `lint_metamodel.py` + `meta/core/data_quality.py` |
| S17 | 检验计划行选择 | 计划与计划行解析唯一实现为 `work_definition_inspection_resolver`（`resolve_plan_lines_for_operation` + `resolve_plan_lines_for_plan`）；`quality_inspection_service._plan_lines` 必须委托解析器，禁止保留第二份 SQL/排序 | `work_definition_inspection_resolver.py` + `quality_inspection_service.py` |
| S18 | 派工校验 | `resource_assignments` 的写前校验唯一实现为 `validate_assignment`；`ResourceCapabilityGuardInterceptor`（priority 52）只负责 `resource_capabilities`，`ResourceAssignmentGuardInterceptor`（priority 58）只负责 `resource_assignments`；`resource_assignment.yaml` 不新增同义 YAML guards，避免双重校验 | `resource_matching_service.py` + `wiring.py` |
| S19 | 登记派生数据 | `meta/generated/masterdata_registry.json` 是只读派生文件；`REQUIRED_FIRST_BATCH` 只存 id 集合，禁止在代码/工具中为对象硬编码 domain/kind/owner/sharing；§2.4 表仅作评审快照，运行时不解析文档 | `meta/core/masterdata_registry.py` + `meta/tools/masterdata_registry.py` |
| S20 | 组织职能枚举与写入口 | `org_functions.function_type` 值域唯一真源为 `meta/core/org_function.py`，YAML 不复制枚举清单；`org_function_service` 是唯一写入方（`skip_generic_api: true`），`is_primary` 唯一性只在服务层校验 | `meta/core/org_function.py` + `org_function_service.py` |
| S21 | 保存/导入校验入口 | 唯一键/索引校验唯一真源为 `business_key_resolver` + `metadata_driven_validator`/`action_executor`；BO 保存与 Excel 导入必须走同一校验链；`check_duplicates` 仅作为弱查重/预览只读能力，不形成第二套硬约束 | `business_key_resolver.py` + `metadata_driven_validator.py` + `import_export_service.py` |
| S22 | 租户作用域 | 新增主数据服务查询统一复用 `apply_tenant_scope` / `tenant_scoped_query` / `tenant_condition` 或已登记 scoped 包装；不新增裸 SQL 违规 | `tenant_sql_guard.py` / 既有头文件 |

### 1.2 跨域边界裁定表（不合并、只定 owner 与引用方向）

| 边界 | 真实源（owner） | 允许的跨域引用 | 禁止 |
|---|---|---|---|
| 组织 | `org` / `org_unit` 均由 masterdata.organization 主控（见 §2.4） | `org_unit.security_org_id → org`；`employee.org_id → org_unit` | 复制 org 字段到 org_unit |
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
| E4 | `masterdata_registry` / `data_quality` / `master_data_change_service` 读注册表 | 登记清单、DQ 与变更事件映射属只读治理/派生能力；DQ 不阻断写入，登记门禁在 lint 阶段 | 不写业务表、不落新表；变更事件映射只读 schema `master_data`，不回写 YAML |

### 1.4 MDM 审视（M1–M10）

| ID | 现有偏差/风险 | 本 spec 处理 |
|---|---|---|
| M1 | MDM 代码存在但 schema 0 个 `mastered_by`、0 个 `semantics.cde` | 首批 10 个对象强制声明 CDE + `mastered_by`，lint 校验 |
| M2 | DQ 仅 8 个文件 | 首批补 9 个对象规则文件（party 复用），共 10 个首批对象全覆盖 |
| M3 | `semantics.category` 不能识别主数据（`inventory_balance` 标为 master_data） | 以 `master_data.kind` 为准；不要求批量改历史 category；登记清单生成时校验 |
| M4 | 50 个 schema 缺 `ui_view_config`，含 rate_card 等 | 首批对象强制存在；补齐 §2.4 列出的缺口 |
| M5 | `org_functions` 未登记 YAML | 新增 `org_functions.yaml`（含 exempt 理由、deletion_policy、ui） |
| M6 | 主数据模块域与业务域混杂（resource/calendar 在 P06，reason_code 在 P01） | 使用 `master_data.domain` 表达业务主数据域；不改 layering |
| M7 | 跨域同名主数据容易造第二真源 | §1.2 边界裁定 + §3 EM-P1-1 测试/文档校准 |
| M8 | 校验/生命周期最后一公里未接线 | §3 EM-P1-2/3/4 接线，测试锁定 |
| M9 | `master_data_change_service.MASTER_DATA_KEY_FIELDS` 硬编码且含过期实体名 `tax`（schema id 为 `tax_code`），与新增 `master_data` 分类形成双真源 | §1.5 V1 + EM-P1-5：迁移为 `master_data.change_fields`，删除硬编码映射，`tax`→`tax_code` |
| M10 | `_plan_lines` 与 `work_definition_inspection_resolver` 各自实现计划行 SQL/排序/租户条件；`mastered_by` 模板未校验时间戳字段是否存在 | §1.5 V2/V4 + EM-P0-3 / EM-P1-4 收敛为唯一实现 |

### 1.5 单一事实规范复核发现（SSOT Audit，2026-12-18）

| ID | 复核发现（代码/元数据证据） | 风险 | 本 spec 修正 |
|---|---|---|---|
| V1 | `meta/services/master_data_change_service.py` 硬编码 `MASTER_DATA_KEY_FIELDS`（8 个实体），其中键 `tax` 与 schema `id: tax_code` 不一致；且多个旧映射字段在当前 schema 不存在（`customer_account.status/credit_limit/payment_term_id`、`vendor_account.status/payment_term_id`、`item.uom_id`、`tax.rate`），`changed_key_fields` 会静默忽略导致事件实质失效 | 两套分类/关键字段，多个主数据事件字段永不命中；新增主数据对象漏配事件 | 增加 `master_data.change_fields`；覆盖原 8 个实体（含 `uom`，`tax`→`tax_code`）并按当前 schema 校准有效字段；`MASTER_DATA_KEY_FIELDS` 改为从 registry 派生/兼容 facade；EM-P1-5 |
| V2 | 10 个首批 CDE 对象中只有 `employee/resource/work_definition/reason_code` 有 `updated_at`；`party/items(实际 id=item)/location/org/org_unit/equipment` 无 `updated_at` | 统一声明 `compose: [most_recent, ...]` 会永远不命中 `most_recent`，冲突语义虚假 | §2.5 按对象区分 compose；`lint_master_data` 增加“`most_recent` 需存在时间戳字段”校验；EM-P0-1/3 |
| V3 | 旧 spec §2.2/§2.3 写 `REQUIRED_FIRST_BATCH` 与 §2.4 表均列 domain/kind 等；若代码再把映射写入常量即出现第三份真源 | 改一行 YAML 需改代码/文档，易漂移 | 明确 §2.4 仅为评审快照；代码常量只存 id；domain/kind/owner/sharing 唯一真源在 YAML；EM-P0-1/2 |
| V4 | `quality_inspection_service._plan_lines()` 自带一套 `inspection_plan_lines JOIN inspection_characteristics` SQL、排序、租户条件；`work_definition_inspection_resolver` 是另一套查询/排序 | 工序绑定与常规计划行可能返回不同字段/顺序；租户条件分叉 | resolver 新增 `resolve_plan_lines_for_plan(...)`，把字段投影/排序/租户条件收进同一模块；质量服务 `_plan_lines` 委托；EM-P1-4 |
| V5 | `master_data_change_service` 已存在且发布 `masterdata.changed.v1`；新 spec 原未纳入 SSOT/测试范围 | 新增 master_data 分类后事件覆盖不一致 | 纳入 E4/S10/V1/E M-P1-5；保持事件载荷契约与测试回归 |
| V6 | `org_functions` 表无 `tenant_id`、`is_primary` 唯一性在服务层；`function_type` 枚举在 `meta/core/org_function.py` | 若 schema 复制枚举/加通用 API 会形成双写/绕开联动 | §2.4 模板明确 `tenancy: exempt`、`skip_generic_api: true`、不复制枚举、单 writer |
| V7 | `ResourceCapabilityGuardInterceptor` 已存在（priority 52，对象 `resource_capability`）；`resource_assignment.yaml` 当前无 guards；`resource_matching_service.validate_assignment` 已实现全部校验 | 若再加 YAML guard/interceptor 内重写规则会双重校验或优先级漂移 | §1.3 E1/S18：52/58 分离；拦截器只做参数映射，不复制规则；不加同义 YAML guards |
| V8 | `equipment_masterdata_service.record_life_usage` 是唯一 `life_used` 写路径；`production_reporting_service` 无调用 | 寿命投影长期不更新；若报工服务直接 UPDATE 则绕过错误码/预警 | §1.3 E2 + EM-P1-3：报工仅算 delta 并调用服务；表决/阈值/错误码留在服务 |
| V9 | `check_duplicates` 目前主要被 `api/bo/actions.py` 预览端点调用；硬唯一通过 `business_key_resolver` + `metadata_driven_validator`/`action_executor` 校验；两者不是一套调用链 | 头部产品要求写前/导入同一校验；当前可能出现“预览提示但保存/导入行为不一致” | S16/S21 + EM-P1-6：先审计验证 BO 保存与 `import_cascade` 是否都走 `metadata_driven_validator`/action_executor；缺口则收敛调用链，不复制规则、不新建表 |
| V10 | DQ 规则与 schema required/unique 语义有重叠（如 party.yaml） | 若把 DQ 当写校验或反过来会形成两套口径 | 明确 schema=写约束真源、DQ=只读观测真源；DQ 闭集不扩展；EM-P0-3 测试 |
| V11 | 旧 `MASTER_DATA_KEY_FIELDS` 以对象名做键，但 schema id 与文件名不完全一致（`items.yaml`→`item`；`tax_code.yaml`→`tax_code`） | 文件/对象混用导致漏映射或错误键 | S14：所有工具/事件/必填清单按 schema id；测试覆盖 `item`、`tax_code`、`uom` |
| V12 | 新增 `master_data` registry/manifest 与现有 schema 生成物、租户清单生成物并存 | 若各工具自行扫描 YAML/写缓存会不一致 | 统一从 `yaml_loader.load_all_objects()`/registry 读取；manifest 只读派生；不允许工具各自维护对象 Map |

---

## 2. 元数据模型规范

### 2.1 `master_data` 顶层块

```yaml
master_data:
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

约束（`declaration_schema.py` + `lint_metamodel.py` + 测试）：

- 顶层键 `master_data` 只允许这 5 个子键；缺必填键/未知值 → 声明违规；
- `kind`、`domain`、`sharing` 必须命中 `meta/core/masterdata_registry.py` 常量闭集；
- `owner` 必须非空，匹配 `^[a-z][a-z0-9_.-]*$`；
- `change_fields` 若提供必须是非空字符串列表、无重复、均为该对象存在且非 virtual/非主键/非审计时间字段的字段 id；允许包含非 CDE 的业务字段（如 `status`、`org_id`）；缺省时等价于该对象全部 `semantics.cde: true` 字段；
- `sharing: shared` 的表必须命中 `meta/core/tenant_tables_generated.py` 的 `SCHEMA_SHARED_TABLES`（或 schema `tenancy: shared`）；
- `sharing: tenant` 的表不得命中 `SCHEMA_SHARED_TABLES`（`tenancy: exempt` 允许，如 `org_functions`）；
- 声明了 `master_data` 的对象必须有 `ui_view_config`（否则 lint/测试失败）；`skip_generic_api: true` 的对象至少 list + detail；
- `master_data` 块不进入物理 DDL、不新增表列、不影响 API 载荷；
- **所有运行时消费者（registry、变更事件、lint、测试）只读 schema 的 `master_data` 块，不得再建对象→元数据的硬编码映射。**

### 2.2 解析/加载落点

- `meta/core/models.py`：`MetaObject` 增加 `master_data: Dict[str, Any] = field(default_factory=dict)`；
- `meta/core/declaration_schema.py`：
  - `_BO_KEYS` 增加 `"master_data"`；
  - `KNOWN_KEYS['master_data'] = frozenset({"kind", "domain", "owner", "sharing", "change_fields"})`；
  - `validate_declaration` 对 `master_data` 调用 `validate_keys('master_data', ...)`；
- `meta/core/yaml_loader.py::parse_meta_object`：解析 `master_data`（缺省 `{}`；非映射/非法值在加载期报错），并写入 `MetaObject.master_data`；
- `meta/tools/lint_metamodel.py`：`lint_master_data` 增加 registry 校验（见 §2.6），保持 `--master-data` 入口；`lint_master_data` 同时校验 `change_fields` 引用与 `mastered_by.compose` 可执行性；
- `meta/services/master_data_change_service.py`：不直接读原始 YAML 文件，统一经 `meta.core.masterdata_registry` / `yaml_loader` 读取 `MetaObject.master_data.change_fields`；`MASTER_DATA_KEY_FIELDS` 仅作为兼容 facade（由 registry 派生，禁止手写第二份）；拦截器继续只依赖 `is_master_data_entity`/`changed_key_fields`。

### 2.3 登记清单生成物

- 新增 `meta/core/masterdata_registry.py`：
  - 常量：`MASTER_DATA_KINDS`、`MASTER_DATA_DOMAINS`、`MASTER_DATA_SHARINGS`、`REQUIRED_FIRST_BATCH`（**仅** schema id 元组，不含 domain/kind/owner/sharing）；`FIRST_BATCH_IDS` 与 §2.4 快照保持一致但运行时只认 schema 的 `master_data`；
  - `masterdata_change_fields(meta_obj)`：`meta_obj.master_data['change_fields']` 优先；缺省返回 `cde_fields`；
  - `collect_registry(objects)`：按 schema `id` 排序（非文件名），输出每对象 `id/file_name/table_name/kind/domain/owner/sharing/tenancy/ui_view_config/cde_fields/change_fields/dq_rules/mastered_by`；
  - `validate_registry(objects, rules)`：返回违规列表（块缺失、枚举非法、必填对象缺失、shared 不匹配、缺 ui、CDE/mastered_by/DQ 不完整、`change_fields` 非法、对象 id 与文件名错配提示）；
  - 仅提供派生与校验，不保存任何按对象硬编码的元数据 Map。
- 新增 `meta/tools/masterdata_registry.py`：
  - `--generate` 写 `meta/generated/masterdata_registry.json`（无时间戳，确定性排序；字段顺序固定）；
  - `--check` 重新生成后与文件比对，漂移 exit 1；
  - 新增 `meta/generated/masterdata_registry.json` 纳入版本控制。
- 测试不依赖 `masterdata_registry.json` 的绝对时间；JSON 中不写运行时间。
- 文档 §2.4 仅为评审快照；如与 `REQUIRED_FIRST_BATCH`/YAML 不一致，测试报出差异由人改文档，运行时不解析 Markdown。

### 2.4 首批登记对象清单（`REQUIRED_FIRST_BATCH`）

> 所有对象均须新增/补齐 `master_data` 块；`owner` 默认按域；`sharing` 按实际表属性（示例：`reason_code` 为 `shared`；其余默认 `tenant`，以 `SCHEMA_SHARED_TABLES` 为准）。
> **对象标识以 schema `id` 为准**：表中列出的文件名去 `.yaml` 仅用于定位文件，其中 `items.yaml` 的 schema id 是 `item`，`tax_code.yaml` 的 id 是 `tax_code`；`REQUIRED_FIRST_BATCH`/事件/测试必须使用 schema id。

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

**UI 缺口补齐（首批同时修复）**：`rate_card`、`resource_types`、`fulfillment_source_profile`、`inventory_allocation_rule`、`dimension_object_mapping`（以及登记过程中发现的任何 master_data 缺 `ui_view_config` 对象）必须补 `ui_view_config`（至少 list + detail；非 `skip_generic_api` 对象同时补 form 字段）。

**`org_functions.yaml` 登记要求**（复用 v073 已建表，不改表结构）：

```yaml
id: org_functions
name: 组织职能
table_name: org_functions
display_name_field: function_type
tenancy: exempt
tenancy_reason: 经 org_id 按组织隔离（v073 表无 tenant_id，沿用 org 作用域）
skip_generic_api: true
skip_auto_menu: true
master_data:
  kind: business
  domain: organization
  owner: masterdata.organization
  sharing: tenant
fields:
  - id              # integer 主键
  - org_id          # integer 必填 -> org.id（association）
  - function_type   # text 必填；值域真源 meta/core/org_function.py，不在 YAML 复制 enum_values
  - is_primary      # boolean 默认 false；同 org 最多一个主职能（服务层唯一校验）
  - effective_from  # datetime
  - effective_to    # datetime
indexes:
  - idx_org_functions_org   # (org_id)
  - idx_org_functions_type  # (function_type)
  - unique_org_type         # unique (org_id, function_type)
relations:
  - org_functions_to_org    # org_id -> org.id
ui_view_config:
  version: 1
  list: [...]       # 只读登记展示；不开放通用 CRUD form
  detail: [...]
```

### 2.5 首批 MDM 采用：CDE + `mastered_by` + DQ

对以下 10 个对象（对象名按 schema id/文件归属，`items` 的 id=`item`；`REQUIRED_FIRST_BATCH` 用 id）执行：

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
- `master_data.change_fields`：本轮仅在此前已在 `MASTER_DATA_KEY_FIELDS` 的实体上声明以保 parity（见 EM-P1-5），其余首批对象可暂不写，默认按 CDE 生效；
- DQ 规则只用现有闭集 check（`required/unique/range/regex/enum_membership/referential_exists/not_null_rate/xref_snapshot_mismatch`），不得扩展 check 或写自由表达式；
- DQ 是只读扫描，不阻断写入、不改历史数据；`item_uom_conversion` 现有规则保留；schema constraints/indexes 是写入口硬约束真源，DQ 是观测规则，不互相替代；
- 现有 `mastered_by` lint 必须继续通过；不允许声明未标 `semantics.cde: true` 的字段。

### 2.6 元数据门禁与校验规则（`_masterdata_lint` 清单）

`lint_master_data` 在孩子/现有逻辑基础上新增以下断言，全部失败即违规：

| # | 断言 |
|---|---|
| L1 | `master_data` 块存在且为 mapping；未知键失败；`kind/domain/owner/sharing` 合法 |
| L2 | `sharing` 与 schema 租户表真源一致（shared 必须 shared；tenant 不得 shared；exempt 允许） |
| L3 | 声明 `master_data` 的对象必须存在 `ui_view_config`（skip_generic_api 对象至少 list+detail） |
| L4 | `REQUIRED_FIRST_BATCH` 每个 schema id 存在且已声明 `master_data`；对象 id 按 schema id 匹配（非文件名） |
| L5 | 首批 CDE 对象至少 1 个 `semantics.cde: true` 字段、至少 1 条 `mastered_by`、且 `meta/quality/rules/<object>.yaml` 存在且可加载 |
| L6 | `mastered_by`: 字段存在、非 virtual、CDE=true；`compose` 非空、token 闭集、无重复；`source='*'` 时不得以 `source` 开头；`on_conflict` 闭集 |
| L7 | `mastered_by` 使用 `most_recent` 时，schema 必须有 `updated_at`/`modified_at`/`version` 字段（§2.5） |
| L8 | `master_data.change_fields` 若声明：非空无重复、字段存在且非 virtual/非主键/非审计时间字段 |
| L9 | `org_functions.yaml` 必须 `tenancy: exempt` + 非空 `tenancy_reason` + `skip_generic_api: true`；`function_type` 不复制枚举清单（与 `meta/core/org_function.py` 扫描对比） |
| L10 | `REQUIRED_FIRST_BATCH` 与 §2.4 文档快照由测试对比；工具 `--check` 对 manifest 漂移失败；不允许代码为单对象硬编码 domain/kind/owner/sharing |

---

## 3. 待办任务

### 3.1 P0：治理底座（本批必须完成）

#### EM-P0-1 主数据登记元数据与工具
- 文件：`meta/core/models.py`、`meta/core/declaration_schema.py`、`meta/core/yaml_loader.py`、`meta/core/masterdata_registry.py`（新）、`meta/tools/masterdata_registry.py`（新）、`meta/tools/lint_metamodel.py`、`meta/generated/masterdata_registry.json`（生成物）
- 实现 §2.1–§2.3：`master_data` 允许 5 键（含 `change_fields`）；`MetaObject.master_data` 缺省 `{}`；`REQUIRED_FIRST_BATCH` 只存 schema id；registry `collect_registry` 输出含 `id/file_name/change_fields`；`validate_registry` 含 L1–L10（§2.6）；
- `meta/tools/lint_metamodel.py`：`lint_master_data` 增加 L1–L10 校验（registry、change_fields、mastered_by compose 时间戳可执行性、org_functions 特殊约束），接入 `--master-data` 与“运行全部”；
- 新增 `meta/tests/test_masterdata_enterprise_registry.py`：
  - 非法 kind/domain/sharing/owner、非映射 master_data → 失败；
  - `change_fields` 非法字段/重复/virtual/主键字段 → 失败；省略时派生=CDE 字段；
  - `mastered_by` 对无 `updated_at` 对象声明 `most_recent` → lint 失败；有 `updated_at` 对象通过；
  - shared 与 tenancy 不一致 → 失败；`org_functions` exempt 通过；
  - 必填批次缺对象 / 缺 `ui_view_config` → 失败；对象 id 按 schema id 校验（`item` 而非 `items`）；
  - 合法最小对象通过；registry `--generate` 后 `--check` 通过；JSON 无时间戳漂移；代码中无按对象硬编码 domain/kind/owner/sharing（source 扫描断言）。
- 验收：`python -m meta.tools.masterdata_registry --check` exit 0；`python -m meta.tools.lint_metamodel --master-data` 无新增违规。

#### EM-P0-2 首批对象登记 + `org_functions.yaml` + UI 补齐
- 按 §2.4 为约 76 个对象补 `master_data` 块（不改表结构）；对象 id 以 schema `id` 为准（`items.yaml`→`item`）；
- 新增 `meta/schemas/org_functions.yaml`（按 §2.4 模板与 v073 实际列）：`tenancy: exempt` + 理由、`skip_generic_api: true`、`deletion_policy: restrict`、`ui_view_config` list/detail、不复制 `function_type` 枚举清单；
- 补 5 个缺 UI 配置对象的 `ui_view_config`（至少 list+detail；非 skip_generic_api 补 form）；
- 运行 `python -m meta.tools.sync_schema --generate` 与 `--source postgresql`，更新生成 schema 快照；
- 运行 `python tools/gen_tenant_tables.py` 更新租户清单（`org_functions` → exempt），`--check` 确认；
- 测试：断言首批清单对象全部存在 `master_data` 且通过 `validate_ui_view_config`；断言 `org_functions.yaml` 字段与 v073 表列一一对应（不新增表/列）；
- 验收：`validate_ui_view_config` 通过；`sync_schema --check --against snapshot`（SQLite/PG）0 漂移；`gen_tenant_tables --check` 通过；`gen_uid_type_codes --check` 通过；不修改任何 baseline。

#### EM-P0-3 首批 MDM 采用（CDE/mastered_by/DQ）
- 按 §2.5 为 10 个对象补 `semantics.cde: true`、`mastered_by` 与 DQ 规则文件（`meta/quality/rules/<object_id>.yaml`，如 `item.yaml`）；
- `mastered_by` compose 按 §2.5 时间戳规则声明：4 个有 `updated_at` 的对象用 `[most_recent, tiebreaker_keep_local]`；6 个无时间戳对象用 `[tiebreaker_keep_local]`（或非 `*` source + `source` token）；禁止对无时间戳对象声明 `most_recent`；
- 新增测试 `meta/tests/test_masterdata_enterprise_mdm.py`：
  - 10 个对象均有合法 `master_data`/CDE/mastered_by/DQ 文件；compose 与时间戳匹配；
  - `lint_master_data` 返回 0 违规（针对首批集合）；
  - `load_rules()` 能加载全部规则（文件数 8→17），每条 rule 的 `object`/`field` 存在；
  - 内存样例跑 DQ 扫描：只读、报告结构正确、不写业务表；
  - schema 写约束与 DQ 规则语义分离：DQ 不注册到写校验链，约束不注册到 DQ loader；
- 验收：`lint_metamodel --master-data` 无新增违规；DQ 闭集校验通过；`declaration_gate` 不新增失败（既有 expense 基线除外）。

#### EM-P0-4 治理门禁集成
- 将 `python -m meta.tools.masterdata_registry --check` 纳入本 spec 验证流程/CI 说明；
- 确保 `python -m meta.tools.declaration_gate`、`python -m meta.tools.schema_lint` 不新增违规；
- 运行 `python tools/gen_uid_type_codes.py --check`；若有新对象字段受影响，按生成器更新并提交生成物；
- 测试：新增 `meta/tests/test_masterdata_enterprise_gates.py` 或并入 EM-P0-1 测试，断言 registry/JSON/lint/UI config 一致性及 L1–L10 全部失败用例。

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
  - 在首批登记对象上为原有 8 个实体声明 `master_data.change_fields`（**以当前 schema 实际字段为准**，旧映射中不存在的字段不回填）：
    - `party`: `code,name,party_type,status,org_id`
    - `customer_account`: `relation_id,name,tax_classification_id,default_payment_term_id,default_incoterm_code,default_rate_table_id`（旧 `status/credit_limit/payment_term_id` 不存在，校准）
    - `vendor_account`: `relation_id,name,supplier_type,tax_classification_id,default_payment_term_id,default_outsourcing_location_id,invoice_match_mode`（旧 `status` 不存在，校准）
    - `item`（文件 `items.yaml`）: `code,name,item_type,base_uom,item_group_id,status`（旧 `uom_id` 不存在，校准为 `base_uom`）
    - `location`: `code,name,location_type,status,parent_id`
    - `uom`: `code,name,status`
    - `currency`: `code,name,status`
    - `tax_code`（修正旧 `tax` 键）: `code,name,tax_type,direction,tax_treatment,rounding,status`（旧 `rate` 不存在，校准）
  - `master_data_change_service` 通过 `masterdata_registry` / `yaml_loader` 读取对象 `master_data`（惰性缓存，避免每事件重扫 YAML）：
    - `is_master_data_entity(entity)`：仅当对象声明 `master_data` 且有效 `change_fields`（显式或默认 CDE）非空时返回 True；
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
| S1 | EM-P0-1 元数据块/registry/lint | S0 | 纯增量，缺省 `{}`；旧 schema 行为不变 |
| S2 | EM-P0-2 首批登记/org_functions/UI + 生成 schema/tenant list | S1 | 生成物可重生成；org_functions 仅登记不动产表，可删 YAML 回滚 |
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
```

### 3.4 P2：后续路线（本 spec 不实施，登记 backlog）

| ID | 内容 | 说明 |
|---|---|---|
| EM-P2-1 | 全量主数据登记覆盖与对象分类审计 | 在首批之后按域补齐全部主数据 `master_data`；禁止把交易对象登记为主数据；形成覆盖率门禁 |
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
| `spec-master-data-governance-2026-11-22.md` | 采用计划 + 事件字段 | 注记 MDM-P0/P1 能力由本 spec EM-P0 推动首批 schema 采用；FR-006 `MASTER_DATA_KEY_FIELDS` 迁移为 `master_data.change_fields`（事件载荷/类型不变，`tax`→`tax_code`） |
| `research-master-data-landscape-2026-12-13.md` | org_functions 技术债 | 注记 G-B 由 EM-P0-2 补 `org_functions.yaml` 闭合（不改表/服务） |
| `industry-research-mdm-vendors-deep-dive-2026-11-22.md` + `industry-research-mdm-integration-fusion-2026-11-22.md` | 头部产品增量 | 注记本 spec §1.5/EM-P1-5/EM-P1-6/EM-P2-4~6 已吸收变更审批/覆盖留痕、校验入口统一、生效期先行、AI 红线结论 |

---

## 5. 待确认决策（实施前确认，默认值可直接采用）

| ID | 决策点 | 建议默认 | 影响 |
|---|---|---|---|
| D1 | `master_data` 顶层块是否作为唯一分类元数据 | 是；`semantics.category` 不改历史值、不承载主数据分类；`REQUIRED_FIRST_BATCH` 只存 id | EM-P0-1/2 |
| D2 | 首批 10 个 CDE 对象与字段清单 + compose 规则 | 按 §2.5；`most_recent` 仅用于有 `updated_at` 的对象；无时间戳用 `tiebreaker_keep_local`；`item` 使用 schema id | EM-P0-3 |
| D3 | 资源分配拦截器对 update 的校验范围 | 仅调度字段变化时校验；纯 status/source 更新跳过；create 全量校验；与 52 号能力守卫对象不重叠 | EM-P1-2 |
| D4 | 设备寿命自动累计口径 | 仅 `COUNT` 组按本次 `qty_good` 合计取整累计；`TIME` 组手工调用；无设备表 fail-open | EM-P1-3 |
| D5 | 检验计划工序绑定的回退策略 | 传入工序但 resolver 无绑定 → 回退原物料/供应商计划解析；有绑定 → 仅限定绑定 plan；无工序路径也委托 resolver | EM-P1-4 |
| D6 | `org_functions` 的 tenancy 与 UI | `tenancy: exempt` + `skip_generic_api: true`；仅补 registry 展示用 list/detail UI；不复制枚举 | EM-P0-2 |
| D7 | 旧 `MASTER_DATA_KEY_FIELDS` 归属与字段校准 | 迁移到 schema `master_data.change_fields`；旧映射不存在字段按当前 schema 校准（不回填死字段）；旧常量只作派生兼容 facade，禁止手写第二份；`tax`→`tax_code`，事件类型/载荷/幂等键不变 | EM-P1-5 |
| D8 | 保存/导入校验入口统一范围 | 硬唯一统一走 `business_key_resolver` + `metadata_driven_validator`/action_executor；软查重只读提示不阻断；不新增表 | EM-P1-6 |

---

## 6. 全局验收矩阵（DoD）

| ID | 验收条件 | 证据 |
|---|---|---|
| AC-1 | `master_data` 块解析/闭集校验生效；非法块加载/声明失败；旧未声明对象不受影响 | EM-P0-1 测试 |
| AC-2 | 首批约 76 个对象均有合法 `master_data` 且均有 `ui_view_config`；`REQUIRED_FIRST_BATCH` 只存 schema id；registry manifest `--check` 0 漂移 | EM-P0-1/2 测试 + 工具输出 |
| AC-3 | `org_functions.yaml` 登记完成，字段/索引/关系与 v073 表一致，不改表、不加迁移，tenancy exempt 有理由，skip_generic_api 与单 writer/枚举不复制 | schema diff + tenant check + 测试 |
| AC-4 | 首批 10 个对象 CDE/mastered_by/DQ 完整；compose 与时间戳字段匹配（无时间戳对象不声明 most_recent）；`lint_master_data` 对首批无违规；DQ 只读可加载 | EM-P0-3 测试 |
| AC-5 | 首批对象 UI 缺口补齐（至少 5 个已知对象），`validate_ui_view_config` 通过 | EM-P0-2 |
| AC-6 | 跨域 7 组边界文档校准完成；边界测试通过；无对象合并/无新增表 | EM-P1-1 测试 + diff |
| AC-7 | `resource_assignment` BO 拦截器阻断低技能/坏设备/不可用/停机分配，合法通过，update 不自撞，单次调用 validate_assignment；既有资源/技能/D 系列测试通过 | EM-P1-2 测试 |
| AC-8 | 报工 COUNT 设备寿命自动累计且不破坏既有报工；缺失设备/表 fail-open；TIME 不自动累计；报工不直接写 equipment | EM-P1-3 测试 |
| AC-9 | 检验计划解析支持工序绑定；不传参行为不变；缺表/无绑定回退；`_plan_lines` 无重复 SQL 且委托 resolver；既有质量测试通过 | EM-P1-4 测试 |
| AC-10 | `sync_schema --check --against snapshot`（SQLite/PG）0 漂移；`gen_tenant_tables --check`、`gen_uid_type_codes --check`、`validate_ui_view_config` 通过 | 命令输出 |
| AC-11 | `masterdata_registry --check`、`lint_metamodel --master-data`、`declaration_gate`、`schema_lint` 无本 spec 新增违规；L1–L10 已实现测试 | 命令输出 + 测试 |
| AC-12 | 不修改 `layering_baseline.json` / `tenant_raw_sql_baseline.json`；新增代码/文件不产生租户原始 SQL 新违规或分层新违规 | tenant/layering 测试对比 |
| AC-13 | `docs/specs/INDEX.md` 已同步且本 spec 可检索 | `gen_specs_index.py` + diff |
| AC-14 | 测试唯一入口为 `test.py`（禁 pytest，L1）；提交后 `git log --oneline -1` 验证；不 push | 执行记录 |
| AC-15 | `MASTER_DATA_KEY_FIELDS` 硬编码消除；`master_data.change_fields` 驱动变更事件；`item`/`tax_code`/`uom` 事件正确；`masterdata.changed.v1` 载荷/幂等/游标回归通过 | EM-P1-5 测试 + 源码检查 |
| AC-16 | BO 保存与导入硬约束同源（重复 CDE 唯一键同错误拒绝），软查重只提示不阻断；既有导入导出测试通过 | EM-P1-6 测试 |
| AC-17 | 主数据单对象元数据仅存于 YAML；registry/事件/测试均从元数据读取；无手写对象→domain/owner/change_fields 第二映射 | 静态检查 + 测试 |
| AC-18 | SSOT 复核 V1–V12 全部有对应任务/测试；`master_data.change_fields`、校验入口、变更事件与现有 MDM 能力无冲突 | 评审 + 测试 |

---

## 7. 明确不做 / 后续

- 不新增主数据表/列/迁移；不建通用 qualification / rate / reason_code / calendar 合并表；
- 不实现 MDM-P2 `most_frequent`、分布式分发引擎、外部主数据同步；
- 不实现 WMS P2 的 `functional_location`、`replenishment_policy` 扩展字段与 `inventory_locks.serial_id`；
- 不改写历史 `semantics.category`、不修改既有 baseline；
- 不重写资源排程、设备寿命计算引擎、质量检验 P0 规则；本 spec 只补元数据与接线；
- 不实现完整主数据变更审批引擎/覆盖 UI（EM-P2-4 后续）；不统一全对象生效期/批量变更引擎（EM-P2-5 后续）；
- 不做 AI 自动写主数据（EM-P2-6 只做辅助建议与红线约束）。
