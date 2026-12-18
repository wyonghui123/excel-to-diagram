# 企业级主数据治理与跨域边界实施规格（EM-P0 / EM-P1）

> 状态：已细化，待实施（2026-12-18）
> 范围：主数据登记元数据、MDM 首批采用、跨域边界裁定、最后一公里接线、治理门禁
> 上游研究：
> - `research-master-data-landscape-2026-12-13.md`（商业主数据全景）
> - `spec-item-master-data-2026-12-13.md` / `spec-mes-masterdata-followup-2026-12-18.md`
> - `spec-tm-masterdata-followup-2026-12-18.md` / `spec-wms-masterdata-followup-2026-12-18.md`
> - `spec-master-data-governance-2026-11-22.md`（MDM-P0/P1 设计）
> - 2026-12-18「整体研究所有主数据」盘点结论（587 个 schema YAML，`mastered_by` 0、`cde` 0、DQ 8 个规则文件）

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
3. 首批登记对象约 75 个（清单见 §2.4）；所有 master_data 对象必须有 ui_view_config。
4. 首批登记对象必须声明 master_data 块；registry manifest 由工具生成并可 --check。
5. 首批 MDM 采用 10 个对象：party、items、location、org、org_unit、employee、
   equipment、resource、work_definition、reason_code。
   - 每对象至少声明 1 条 mastered_by（字段必须 semantics.cde: true）；
   - 每对象必须存在 meta/quality/rules/<object>.yaml（闭集 check，只读）；
   - CDE 字段清单见 §2.5；mastered_by / DQ 不新增表、不改写历史值。
6. 补登记 org_functions.yaml（复用 v073 既有表，tenancy: exempt，skip_generic_api: true）。
7. 跨域边界只做裁定 + 登记 + 测试，不做对象合并：
   org/org_unit、store_profiles/location_fulfillment_profile、四套 rate、
   skill 三路径、calendar/shift 家族、qualification 家族、reason_code 边界。
8. 最后一公里接线 3 项：
   - resource_assignment BO 写前拦截器（技能 block + 设备 + 可用性/停机）；
   - production_reporting 报工成功路径自动累计设备 COUNT 寿命；
   - quality_inspection_service.resolve_plan 支持 work_definition_operation_id 工序绑定。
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
| S10 | 审计/事件 | 主数据变更审计继续走既有 `audit`/BO 通用管线；新增 BO 拦截器不得绕开审计/权限 | 现有管线 |
| S11 | 种子/参考值 | 种子真源继续为 `meta/seeds/*.yaml` 或 schema `seeds`；`masterdata_registry` 只是只读清单，不承载任何业务值 | `meta/seeds/` |
| S12 | 跨域读取 | 主数据跨域消费只读服务/解析器，不复制主数据字段到交易表（交易快照按既有 spec 例外：如工单工序快照、检验行快照） | 见 §1.3 服务例外 |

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
| E3 | `QualityInspectionService.resolve_plan` 调用 `work_definition_inspection_resolver` | 工序绑定解析需联查 approved 计划与工序/工艺绑定，已有唯一解析器 | 计划行筛选只在 resolver；质量服务只传参/过滤候选 plan_id；不复制 SQL |
| E4 | `masterdata_registry` / `data_quality` 只读扫描 | 登记清单与 DQ 属只读治理报告，不阻断写入（DQ）；登记门禁在 lint 阶段 | 不写业务表、不落新表 |

### 1.4 MDM 审视（M1–M8）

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

---

## 2. 元数据模型规范

### 2.1 `master_data` 顶层块

```yaml
master_data:
  kind: core            # core | business | reference | configuration
  domain: party         # §0 闭集
  owner: masterdata.party
  sharing: tenant       # tenant | shared
```

约束（`declaration_schema.py` + `lint_metamodel.py` + 测试）：

- 顶层键 `master_data` 只允许这 4 个子键；缺键/未知值 → 声明违规；
- `kind`、`domain`、`sharing` 必须命中 `meta/core/masterdata_registry.py` 常量闭集；
- `owner` 必须非空，匹配 `^[a-z][a-z0-9_.-]*$`；
- `sharing: shared` 的表必须命中 `meta/core/tenant_tables_generated.py` 的 `SCHEMA_SHARED_TABLES`（或 schema `tenancy: shared`）；
- `sharing: tenant` 的表不得命中 `SCHEMA_SHARED_TABLES`（`tenancy: exempt` 允许，如 `org_functions`）；
- 声明了 `master_data` 的对象必须有 `ui_view_config`（否则 lint/测试失败）；
- `master_data` 块不进入物理 DDL、不新增表列、不影响 API 载荷。

### 2.2 解析/加载落点

- `meta/core/models.py`：`MetaObject` 增加 `master_data: Dict[str, Any] = field(default_factory=dict)`；
- `meta/core/declaration_schema.py`：
  - `_BO_KEYS` 增加 `"master_data"`；
  - `KNOWN_KEYS['master_data'] = frozenset({"kind", "domain", "owner", "sharing"})`；
  - `validate_declaration` 对 `master_data` 调用 `validate_keys('master_data', ...)`；
- `meta/core/yaml_loader.py::parse_meta_object`：解析 `master_data`（缺省 `{}`；非映射/非法值在加载期报错）；
- `meta/tools/lint_metamodel.py`：`lint_master_data` 增加 registry 校验（见 §2.6），保持 `--master-data` 入口。

### 2.3 登记清单生成物

- 新增 `meta/core/masterdata_registry.py`：
  - 常量：`MASTER_DATA_KINDS`、`MASTER_DATA_DOMAINS`、`MASTER_DATA_SHARINGS`、`REQUIRED_FIRST_BATCH`（§2.4 对象 id 元组）；
  - `collect_registry(objects)`：按 `id` 排序，输出每对象 `id/table_name/kind/domain/owner/sharing/tenancy/ui_view_config/cde_fields/dq_rules/mastered_by`；
  - `validate_registry(objects, rules)`：返回违规列表（块缺失、枚举非法、必填对象缺失、shared 不匹配、缺 ui、CDE/mastered_by/DQ 不完整）。
- 新增 `meta/tools/masterdata_registry.py`：
  - `--generate` 写 `meta/generated/masterdata_registry.json`（无时间戳，确定性排序；字段顺序固定）；
  - `--check` 重新生成后与文件比对，漂移 exit 1；
  - 新增 `meta/generated/masterdata_registry.json` 纳入版本控制。
- 测试不依赖 `masterdata_registry.json` 的绝对时间；JSON 中不写运行时间。

### 2.4 首批登记对象清单（`REQUIRED_FIRST_BATCH`）

> 所有对象均须新增/补齐 `master_data` 块；`owner` 默认按域；`sharing` 按实际表属性（示例：`reason_code` 为 `shared`；其余默认 `tenant`，以 `SCHEMA_SHARED_TABLES` 为准）。

| domain | kind | owner | 对象（schema 文件名去 `.yaml`） |
|---|---|---|---|
| party | core | masterdata.party | `party`、`customer_account`、`vendor_account`、`carrier`、`supplier_qualification` |
| item | core | masterdata.item | `items`、`item_group`、`item_uom_conversion`、`item_barcodes`、`item_listings` |
| location | core/business | masterdata.location | `location`、`location_class`、`location_format`、`container_type`、`lock_code`、`pack_spec` |
| organization | core | masterdata.organization | `org`、`org_unit`、`org_functions`（新增登记）、`position`、`job_family`、`job_grade` |
| workforce | core | masterdata.workforce | `employee` |
| finance | reference/configuration | masterdata.finance | `currency`、`currency_rate`、`tax_code`、`tax_rate`、`payment_term`、`rate_table`、`rate_type`、`rate_record`、`rate_card` |
| manufacturing | core/business | masterdata.manufacturing | `resource`、`resource_group`、`work_definition`、`work_definition_operation`、`operation_resource_requirement`、`process_instruction`、`skill`、`skill_requirement`、`calendar`、`shift`、`calendar_shift` |
| asset | core/business | masterdata.asset | `equipment`、`measuring_point`、`equipment_bom_line` |
| quality | business | masterdata.quality | `inspection_plan`、`inspection_plan_line`、`inspection_characteristic` |
| warehouse | business | masterdata.warehouse | `inventory_policy`、`inventory_allocation_rule`、`fulfillment_source_profile`、`stock_segment_stocking_policy`、`location_fulfillment_profile` |
| transport | business | masterdata.transport | `transport_mode`、`transport_service`、`transport_zone`、`transport_lane`、`transport_equipment_group`、`carrier_capability`、`carrier_qualification`、`delivery_restriction` |
| retail | business | masterdata.retail | `store_profiles`、`store_calendars`、`member_tier`、`promotion_rules` |
| platform_reference | reference/configuration | masterdata.platform | `reason_code`、`document_type`、`number_sequence`、`control_parameter_def`、`resource_types`、`config_rule`、`workflow`、`task_kind_profile`、`dimension_object_mapping` |

**UI 缺口补齐（首批同时修复）**：`rate_card`、`resource_types`、`fulfillment_source_profile`、`inventory_allocation_rule`、`dimension_object_mapping`（以及登记过程中发现的任何 master_data 缺 `ui_view_config` 对象）必须补 `ui_view_config`（至少 list + form/detail 字段）。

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
  - function_type   # text 必填；枚举值真源 meta/core/org_function.py（不复制清单）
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
  list: [...]
  detail: [...]
  form: [...]
```

### 2.5 首批 MDM 采用：CDE + `mastered_by` + DQ

对以下 10 个对象执行：

| 对象 | CDE 字段（`semantics.cde: true`） | 最小 DQ 规则（`meta/quality/rules/<object>.yaml`） |
|---|---|---|
| `party` | `code`、`name` | 复用现有 `party.yaml`：code/name required、code unique |
| `items` | `code`、`name`、`base_uom` | code/name required、code unique |
| `location` | `code`、`name`、`location_class_id` | code/name required、location_class_id required |
| `org` | `code`、`name` | code/name required、code unique |
| `org_unit` | `code`、`name`、`security_org_id` | code/name required、code unique |
| `employee` | `employee_no`、`name`、`org_id`、`position_id` | employee_no/name required、employee_no unique |
| `equipment` | `equipment_no`、`name`、`resource_id` | equipment_no/name required、equipment_no unique |
| `resource` | `code`、`name`、`resource_kind` | code/name required、code unique |
| `work_definition` | `code`、`name`、`revision` | code/name required；revision 为 integer required |
| `reason_code` | `scope`、`code`、`name` | scope/code/name required、scope+code unique |

规则：

- `mastered_by` 每对象至少 1 条有效声明，模板：`source: "*"`, `compose: [most_recent, tiebreaker_keep_local]`, `on_conflict: manual`（身份码 `code`/`employee_no`/`equipment_no` 建议 `on_conflict: reject`）；所有字段必须在 CDE 清单内；
- DQ 规则只用现有闭集 check（`required/unique/range/regex/enum_membership/referential_exists/not_null_rate/xref_snapshot_mismatch`），不得扩展 check 或写自由表达式；
- DQ 是只读扫描，不阻断写入、不改历史数据；`item_uom_conversion` 现有规则保留；
- 现有 `mastered_by` lint 必须继续通过；不允许声明未标 `semantics.cde: true` 的字段。

---

## 3. 待办任务

### 3.1 P0：治理底座（本批必须完成）

#### EM-P0-1 主数据登记元数据与工具
- 文件：`meta/core/models.py`、`meta/core/declaration_schema.py`、`meta/core/yaml_loader.py`、`meta/core/masterdata_registry.py`（新）、`meta/tools/masterdata_registry.py`（新）、`meta/tools/lint_metamodel.py`、`meta/generated/masterdata_registry.json`（生成物）
- 实现 §2.1–§2.3；`REQUIRED_FIRST_BATCH` 常量与 §2.4 一致；
- `lint_master_data` 增加 registry 校验并接入 `--master-data` 与“运行全部”；
- 新增 `meta/tests/test_masterdata_enterprise_registry.py`：
  - 非法 kind/domain/sharing/owner、非映射 master_data → 失败；
  - shared 与 tenancy 不一致 → 失败；
  - 必填批次缺对象 / 缺 `ui_view_config` → 失败；
  - 合法最小对象通过；registry `--generate` 后 `--check` 通过；JSON 无时间戳漂移。
- 验收：`python -m meta.tools.masterdata_registry --check` exit 0；`python -m meta.tools.lint_metamodel --master-data` 无新增违规。

#### EM-P0-2 首批对象登记 + `org_functions.yaml` + UI 补齐
- 按 §2.4 为约 75 个对象补 `master_data` 块（不改表结构）；
- 新增 `meta/schemas/org_functions.yaml`（按 §2.4 模板与 v073 实际列）；
- 补 5 个缺 UI 配置对象的 `ui_view_config`；
- 运行 `python -m meta.tools.sync_schema --generate` 与 `--source postgresql`，更新生成 schema；
- 运行 `python tools/gen_tenant_tables.py` 更新租户清单（org_functions → exempt）；
- 测试：在 registry 测试中断言首批清单对象全部存在 `master_data` 且通过 `validate_ui_view_config`；
- 验收：`validate_ui_view_config` 通过；`sync_schema --check --against snapshot`（SQLite/PG）0 漂移；`gen_tenant_tables --check` 通过；不修改任何 baseline。

#### EM-P0-3 首批 MDM 采用（CDE/mastered_by/DQ）
- 按 §2.5 为 10 个对象补 `semantics.cde: true`、`mastered_by` 与 DQ 规则文件；
- 新增测试 `meta/tests/test_masterdata_enterprise_mdm.py`：
  - 10 个对象均有合法 `master_data`/CDE/mastered_by/DQ 文件；
  - `lint_master_data` 返回 0 违规（针对首批集合）；
  - `load_rules()` 能加载全部规则（文件数 8→17），每条 rule 的 object/field 存在；
  - 内存样例跑 DQ 扫描：只读、报告结构正确、不写业务表；
- 验收：`lint_metamodel --master-data` 无新增违规；DQ 闭集校验通过；`declaration_gate` 不新增失败（既有 expense 基线除外）。

#### EM-P0-4 治理门禁集成
- 将 `python -m meta.tools.masterdata_registry --check` 纳入本 spec 验证流程/CI 说明；
- 确保 `python -m meta.tools.declaration_gate`、`python -m meta.tools.schema_lint` 不新增违规；
- 运行 `python tools/gen_uid_type_codes.py --check`（若新增 schema 无字段影响则保持通过）；
- 测试：新增 `meta/tests/test_masterdata_enterprise_gates.py` 或并入 EM-P0-1 测试，断言 registry/JSON/lint/UI config 一致性。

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
  - `objects=('resource_assignment',)`，`actions=('crud_create','crud_update')`，`guard_priority=58`；
  - create：调用 `validate_assignment(..., skill_policy='block', enforce_equipment=True, enforce_availability=True)`；
  - update：仅当 `work_order_operation_id/resource_id/planned_start/planned_end/planned_qty` 变化时校验，传 `exclude_assignment_id=context.object_id`；仅 `status/source` 变化跳过（避免状态机操作被时间窗校验误拦）；
  - 支持 `context.data_source`（DataSource / sqlite conn）并保留 `validate_assignment` 现有默认兼容行为；
  - 不复制校验规则；异常转 `GuardResult.fail` / 业务错误码与原 `ResourceMatchingError.code` 一致。
- `meta/api/wiring.py` 注册 `ResourceAssignmentGuardInterceptor`（放在 `ResourceCapabilityGuardInterceptor` 之后，明确 priority 避免顺序漂移）；
- 测试 `meta/tests/service/work/test_masterdata_wiring.py`：
  - create 低技能资源 → `SKILL_BELOW_MIN_LEVEL` 阻断；
  - create 过期校准/寿命超限设备 → `EQUIPMENT_CALIBRATION_OVERDUE` / `EQUIPMENT_LIFE_EXCEEDED`；
  - create 班次外/停机 → `ASSIGNMENT_OUTSIDE_AVAILABILITY` / `EQUIPMENT_DOWNTIME_CONFLICT`；
  - 合法 create 成功；update 自身时间窗不误报冲突（exclude self）；仅状态更新跳过；
  - 回归：`meta/tests/service/resource/test_resource_matching_service.py`、`meta/tests/service/skill/test_skill_holding_adapter.py`、`meta/tests/service/work/test_work_execution_d_series.py` 通过。

#### EM-P1-3 报工自动累计设备寿命（COUNT 口径）
- 修改 `meta/services/production_reporting_service.py` 的 `_report` 成功路径（输出写入后、事务内）：
  - 读取 `production_task.resource_id`；无 resource 或 equipment 表/列缺失 → 直接跳过（fail-open，兼容精简夹具）；
  - 对 `equipment.resource_id = task.resource_id` 且配置了 `life_limit`、`life_uom_id` 的设备：
    - 解析 `uoms.uom_groups.code`；仅当组码为 `COUNT` 时自动累计；
    - `delta = int(sum(本次报工行 qty_good 之和))`，`delta >= 1` 才调用 `equipment_masterdata_service.record_life_usage(data_source, equipment_id, delta)`；
    - `TIME` 组或其他组不自动累计（仅保留服务手工接口）；
  - 同一连接/事务内完成；不产生新迁移、不新增字段。
- 测试（并入 `meta/tests/test_masterdata_enterprise_wiring.py` 或 MES followup 测试）：
  - `qty_good=3` 且设备 COUNT/limit=10 → `life_used` +3；
  - 多次报工累计；越过 warn / 达到 limit 返回对应标志；
  - 无资源、无设备、TIME 单位、缺表夹具 → no-op 且不破坏 D 系列既有报工测试；
  - 回归 `test_work_execution_d_series.py`、`test_mes_execution_followup.py` 通过。

#### EM-P1-4 检验计划按工序绑定接入
- 修改 `meta/services/quality_inspection_service.py`：
  - `resolve_plan` 新增可选参数 `work_definition_operation_id=None`；不传时行为与现有一致；
  - 传入时调用 `work_definition_inspection_resolver.resolve_plan_lines_for_operation(self.conn, work_definition_operation_id)`；若返回 `plan_ids` 非空，规划候选限定在 `plan_ids` 中（按原 priority/specificity 排序）；为空则回退原按物料/供应商匹配路径；
  - `_plan_lines(plan_id, work_definition_operation_id=None)`：传入工序时仅取 resolver 的 `operation_lines + definition_lines` 并保持排序；不传则原逻辑不变；
  - `insert_inspection` 增加可选参数 `work_definition_operation_id=None`，透传给 plan/line 解析；不传保持原契约与测试；
  - 缺失 binding 表/列 fail-open（回退原逻辑）。
- 测试：`meta/tests/service/quality/test_inspection_plan_binding.py`（或现有质量测试文件扩展）：
  - 指定工序时只返回绑定到该工序/所属工艺的 approved 计划行，排除其他工序/未批准计划；
  - 不传参数时与既有测试一致；
  - 缺表/空绑定回退不报错；回归相关既有质量测试通过。

### 3.3 P2：后续路线（本 spec 不实施，登记 backlog）

| ID | 内容 | 说明 |
|---|---|---|
| EM-P2-1 | 全量主数据登记覆盖与对象分类审计 | 在首批之后按域补齐全部主数据 `master_data`；禁止把交易对象登记为主数据；形成覆盖率门禁 |
| EM-P2-2 | 主数据生效期/版本/生命周期统一规范 | 明确 `revision`、`valid_from/valid_to`、`effective_from/to`、`status` 的适用对象与默认约定；先规范后 lint，不建通用表 |
| EM-P2-3 | 主数据分发/外部对照闭环 | 扩 `mastered_by`/CDE、`item_xref` alternative_keys、`mapping_profile.lookups`、watermark/分发；含 WMS P2 `functional_location`/`replenishment_policy`、商品 Q2/Q4/Q9/Q10 待决 |

---

## 4. 旧文档校准登记表（EM-P1-1 执行）

| 旧文档 | 修订点 | 注记内容 |
|---|---|---|
| `spec-mes-masterdata-2026-11-24.md` + `spec-mes-masterdata-followup-2026-12-18.md` | 技能/日历/原因码边界 | 增加「EM-P1 边界注记」：工序技能要求真源 `operation_resource_requirement`；HCM `skill_requirement` 不含工序 scope；日历/班次不合并 |
| `spec-tm-masterdata-followup-2026-12-18.md` | 费率家族 | 注记 `rate_card` 为供应商人员费率卡，不是第二套运输 `rate_table` 真源 |
| `spec-wms-masterdata-followup-2026-12-18.md` | 原因码/锁码边界 + backlog | 注记 `lock_code` 为域内硬枚举，不并入全局 `reason_code`；`functional_location`/`replenishment_policy`/`inventory_locks.serial_id` 仍为 P2 backlog |
| `spec-item-master-data-2026-12-13.md` | 门店/listing 边界 + 待决 | 注记 `item_listings` 与 `store_profiles`/`location_fulfillment_profile` 边界；Q2/Q4/Q9/Q10 保持待决 |
| `spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md` + `research-hcm-m0-core-master-data-benchmark-2026-12-08.md` | org/org_unit、skill 边界 | 注记 `org` vs `org_unit` 双轨边界与 `skill`/`skill_requirement` owner |
| `spec-master-data-governance-2026-11-22.md` | 采用计划 | 注记 MDM-P0/P1 能力由本 spec EM-P0 推动首批 schema 采用（不改变原设计） |
| `research-master-data-landscape-2026-12-13.md` | org_functions 技术债 | 注记 G-B 由 EM-P0-2 补 `org_functions.yaml` 闭合（不改表/服务） |

---

## 5. 待确认决策（实施前确认，默认值可直接采用）

| ID | 决策点 | 建议默认 | 影响 |
|---|---|---|---|
| D1 | `master_data` 顶层块是否作为唯一分类元数据 | 是；`semantics.category` 不改历史值、不承载主数据分类 | EM-P0-1/2 |
| D2 | 首批 10 个 CDE 对象与字段清单 | 按 §2.5；新增对象需走评审后扩展 | EM-P0-3 |
| D3 | 资源分配拦截器对 update 的校验范围 | 仅调度字段变化时校验；纯 status/source 更新跳过；create 全量校验 | EM-P1-2 |
| D4 | 设备寿命自动累计口径 | 仅 `COUNT` 组按本次 `qty_good` 合计取整累计；`TIME` 组手工调用；无设备表 fail-open | EM-P1-3 |
| D5 | 检验计划工序绑定的回退策略 | 传入工序但 resolver 无绑定 → 回退原物料/供应商计划解析；有绑定 → 仅限定绑定 plan | EM-P1-4 |
| D6 | `org_functions` 的 tenancy 与 UI | `tenancy: exempt` + `skip_generic_api: true`；仅补 registry 展示用 list/detail UI | EM-P0-2 |

---

## 6. 全局验收矩阵（DoD）

| ID | 验收条件 | 证据 |
|---|---|---|
| AC-1 | `master_data` 块解析/闭集校验生效；非法块加载/声明失败；旧未声明对象不受影响 | EM-P0-1 测试 |
| AC-2 | 首批约 75 个对象均有合法 `master_data` 且均有 `ui_view_config`；registry manifest `--check` 0 漂移 | EM-P0-1/2 测试 + 工具输出 |
| AC-3 | `org_functions.yaml` 登记完成，字段/索引/关系与 v073 表一致，不改表、不加迁移，tenancy exempt 有理由 | schema diff + tenant check |
| AC-4 | 首批 10 个对象 CDE/mastered_by/DQ 完整；`lint_master_data` 对首批无违规；DQ 规则可加载、只读扫描 | EM-P0-3 测试 |
| AC-5 | 首批对象 UI 缺口补齐（至少 5 个已知对象），`validate_ui_view_config` 通过 | EM-P0-2 |
| AC-6 | 跨域 7 组边界文档校准完成；边界测试通过；无对象合并/无新增表 | EM-P1-1 测试 + diff |
| AC-7 | `resource_assignment` BO 拦截器阻断低技能/坏设备/不可用/停机分配，合法通过，update 不自撞；既有资源/技能/D 系列测试通过 | EM-P1-2 测试 |
| AC-8 | 报工 COUNT 设备寿命自动累计且不破坏既有报工；缺失设备/表 fail-open；TIME 不自动累计 | EM-P1-3 测试 |
| AC-9 | 检验计划解析支持工序绑定；不传参行为不变；缺表/无绑定回退；既有质量测试通过 | EM-P1-4 测试 |
| AC-10 | `sync_schema --check --against snapshot`（SQLite/PG）0 漂移；`gen_tenant_tables --check`、`gen_uid_type_codes --check`、`validate_ui_view_config` 通过 | 命令输出 |
| AC-11 | `masterdata_registry --check`、`lint_metamodel --master-data`、`declaration_gate`、`schema_lint` 无本 spec 新增违规 | 命令输出 |
| AC-12 | 不修改 `layering_baseline.json` / `tenant_raw_sql_baseline.json`；新增代码/文件不产生租户原始 SQL 新违规或分层新违规 | tenant/layering 测试对比 |
| AC-13 | `docs/specs/INDEX.md` 已同步且本 spec 可检索 | `gen_specs_index.py` + diff |
| AC-14 | 测试唯一入口为 `test.py`（禁 pytest，L1）；提交后 `git log --oneline -1` 验证；不 push | 执行记录 |

---

## 7. 明确不做 / 后续

- 不新增主数据表/列/迁移；不建通用 qualification / rate / reason_code / calendar 合并表；
- 不实现 MDM-P2 `most_frequent`、分布式分发引擎、外部主数据同步；
- 不实现 WMS P2 的 `functional_location`、`replenishment_policy` 扩展字段与 `inventory_locks.serial_id`；
- 不改写历史 `semantics.category`、不修改既有 baseline；
- 不重写资源排程、设备寿命计算引擎、质量检验 P0 规则；本 spec 只补元数据与接线。
