# 质量模块 · 主数据研究（研究 v1.0，2026-12-20）

> 状态：**研究 v1.0（只读盘点，未改代码、未写库）**；实现规格见 [spec-quality-master-data-2026-12-20.md](spec-quality-master-data-2026-12-20.md)（质量模块主数据启用与治理实施规格 v1.2，待确认；v1.2 完成 MD 元数据模型驱动细化）。
> 关联规格：[spec-quality-inspection-p0-2026-11-21.md](spec-quality-inspection-p0-2026-11-21.md)（质量检验 P0 实现版 v3.3）、[tasks-quality-inspection-p0-2026-11-22.md](tasks-quality-inspection-p0-2026-11-22.md)、[research-quality-post-inspection-2026-11-21.md](research-quality-post-inspection-2026-11-21.md)、[research-quality-flow-delivery-relations-2026-11-22.md](research-quality-flow-delivery-relations-2026-11-22.md)、[research-qms-products-benchmark-2026-11-21.md](research-qms-products-benchmark-2026-11-21.md)、[research-fusion-quality-2026-11-21.md](research-fusion-quality-2026-11-21.md)；格式参照 [research-b2c-master-data-2026-12-20.md](research-b2c-master-data-2026-12-20.md)。
> 取证方式：① 只读查询 `meta/architecture.db`（`mode=ro`，2026-12-20，未写库）；② 读 `meta/schemas/inspection*.yaml`、`meta/services/quality_*.py`、`meta/api/quality_inspection_api.py`、`meta/migrations/v344__quality_inspection_seed.py` / `v344a__items_inspection_required.py` / `v615__shared_service_quality_phase2b.py`、`meta/scripts/init_menu_permissions.py`；③ 读既有 `docs/specs/*`。未重新抓取外部对标资料。
> 边界：只回答「质量模块主数据**已有什么、处于什么成熟度、缺什么、单一事实冲突在哪、先补什么**」；不写 DDL、不预估工时。建表/改表仍走 YAML 真源 → `sync_schema --generate` → 迁移。

---

## 0. 结论先行

1. **对象齐备、但真正的主数据只有 1 个，配置型主数据 1 组**：质量 P0 的 5 个对象里，只有 `inspection_characteristics`（检验项，「测什么」）是**全局主数据**；`inspection_plans` + `inspection_plan_lines`（检验计划，「按什么规则检」）是**组织级规则/配置型主数据**（有审批状态机与版本）；`inspections` / `inspection_lines` 是交易单据，不是主数据。其余直接依赖的主数据全部由**共享域**拥有：`items`（含 `inspection_required` 开关）、`uoms`、`orgs`、`item_groups`、`equipment`、`party`（供应商法人）、`locations`（含 `supplier_site` 型地点）、`case_types(QUALITY)`、枚举/控制参数/单据类型与编号序列。**不需要另起质量主数据大域。**
2. **建模完成度 ≠ 运行成熟度**：只读实库（2026-12-20）显示质量域 5 张表**全 0 行**（`inspection_characteristics` / `inspection_plans` / `inspection_plan_lines` / `inspections` / `inspection_lines`）；同库 `items` 51 条但 **`inspection_required` 全为 0**、`batches` 0、`serial_numbers` 0（`items.batch_tracked/serial_tracked` 也全 0）——**没有任何物料会触发检验，质量链路未启用**。
3. **迁移已落库，但「种子被后置菜单脚本覆盖」**：`v344`（质量种子）、`v344a`（`items.inspection_required`）均为 SUCCESS（2026-11-23 05:17:57），`v615`（SSC 质检计划）SUCCESS（2026-12-20）；枚举（`quality_inspection_mode` / `quality_no_plan_policy`）、控制参数（`quality.inspection.mode`=`inherit`、`quality.inspection.no_plan_policy`=`block`）、头类型 `QPL_STD` / `QIN_STD`、编号序列 `QPL` / `QIN`、`case_type=QUALITY`、9 条 `quality_*` 权限**都在库**。但 v344 的 3 条菜单（`quality-characteristics` / `quality-inspection-plans` / `quality-inspections`，路径 `/quality/characteristics` 等，要求 `quality_*` 权限）**不在库中**；库内现存的是 `init_menu_permissions.py`（v434 起）定义的 3 条旧菜单（`inspection-management` / `inspection-plan-management` / `inspection-characteristic-management`，路径 `/quality/inspection*`，`show_in_sidebar=0`，要求旧 `inspection*` 权限）。原因：v344 菜单 code 未登记进 `init_menu_permissions.py` 的保留名单（PROTECTED），被 stale 清理步骤删除。
4. **单一事实冲突集中 4 处**（详见 §4）：
   - **权限/菜单双轨（最严重）**：schema 与 `quality_inspection_api.py` 校验 `quality_*`（9 条）；菜单与权限集（查看者/编辑者）绑定旧 `inspection*` / `inspection_plan*` / `inspection_characteristic*` / `inspection_line*` / `inspection_plan_line*`（共 20 条）。默认权限集「查看者」「编辑者」中 `quality_*` 仅分配了 `read` / `create`，**其余 7 条（`record`/`complete`/`cancel`/`override_release`/`quality_plan:manage`/`approve`/`quality_characteristic:manage`）仅由「系统管理员」的 `*` 通配覆盖**；菜单要求的旧权限与 API 校验的新权限不重合 → 按菜单授权点进去 403，按新权限授权则看不到菜单。
   - **菜单双轨**：v344 菜单（新路径、新权限、`show_in_sidebar=1`）与 `init_menu_permissions.py` 菜单（旧路径、旧权限、`show_in_sidebar=0`）两套并存于代码，库内只剩旧的一套。
   - **触发口径三处提及**：`items.inspection_required`（物理列，v344a，服务实际读取 `items.inspection_required`） vs `quality.inspection.mode`（`inherit/force_on/force_off`） vs v344a 注释/规格提到的 `item_attribute_values.inspection_required`（旧通用属性位）。需在文档层明确唯一真源 = `items.inspection_required`（控制参数 override 叠加），避免后续误读属性位。
   - **类别引用漂移**：`inspection_plan.item_category_id` 描述写「平台暂无独立类别对象」（逻辑引用），实际已有 `item_groups`（3 行）且 `resolve_plan` 已按 `item_category_id` 匹配、`items.item_group_id` 存在，但 plan 上无 relation/value_help，未绑定到 `item_groups`。
5. **主数据接线缺口（P1）**：无质量基线种子（`meta/scripts` 无质量主数据种子脚本）；无检验项/计划样例；物料检验开关与批次/序列质量载体全空；`supplier_site_id` 为逻辑引用（`vendor_account.yaml` 明确不建 supplier_site 对象，供应商地点用 `locations.location_type='supplier_site'`），当前 `locations` 5 条无 `supplier_site` 类型，plan 上无选择器/校验；`case_type=QUALITY` 的 `reason_enum_type_id` / `defect_enum_type_id` 均为空（无缺陷代码目录，P1 边界）；`supplier_qualification`（0 行，v450 投影）与 HCM `qualification_*`（0 行）均不与质量检验联动（分属采购/人事域）。
6. **建议优先级**：
   - **P0（不改 DDL，种子/对齐类）**：① 收敛权限/菜单双轨到 `quality_*` 单源（9 条权限进权限集、菜单与 API 同源、v344 菜单 code 登记保留名单或删旧菜单）；② 补一套可重复执行的质量主数据基线种子（检验项 + 检验计划 + 演示物料 `inspection_required=1`，参照 S15/S16 种子模式）+ 测试；③ 描述/口径对齐（`items.inspection_required` 唯一真源、`item_category_id` → `item_groups`）。
   - **P1**：④ `supplier_site_id` / `item_category_id` 的 value_help 与校验（绑定 `locations(location_type='supplier_site')` / `item_groups`）；⑤ 质量与供应商资质/设备校准主数据的联动评估；⑥ 缺陷代码/UD 目录与 `QUALITY` 议题的 reason/defect 枚举（沿用 P0 spec P1 边界）；⑦ 抽样策略主数据（`inspection_level`/AQL，P1/P2 预留）。
   - **P2**：⑧ 质量文档/培训/审计类合规主数据（本平台走制造执行型 QM，不照搬 QMS 合规套件，默认不做）；⑨ 供应商记分卡/质量绩效类派生指标（派生数据，非主数据）。
   - **明确不做**：不新建质量主数据大域；不把 `inspections` / `inspection_lines` 当主数据；不在质量侧复制 `items` / `uoms` / `orgs` / `party` / `locations` 主档；不建 `supplier_site` 独立对象；不把 SSC `service_quality_plans`（服务质检计划，v615，0 行，共享服务域）与制造质量 `inspection_plans` 合并（同名「质检计划」不同域）。

---

## 1. 范围与判定口径

**纳入（质量模块自有 + 直接依赖的主数据/配置）**

| 分组 | 对象（表） | 归属域 / 性质 |
|---|---|---|
| 检验项（自有主数据） | `inspection_characteristics` | 质量域；全局主数据（`org_scope: global`，`code` 唯一），4 数据类型 / 规格上下限 / 单位 / 严重度 / 启停 |
| 检验计划（自有配置型主数据） | `inspection_plans`、`inspection_plan_lines` | 质量域；组织级规则（`draft/approved/on_hold/obsolete` + `approved_scope_key` 唯一生效范围），引用检验项并做规格覆盖 |
| 物料检验开关（共享主数据字段） | `items.inspection_required`（v344a 物理列） | 商品主数据（质量模块只读消费） |
| 计划适用对象（共享引用） | `items`、`item_groups`（`item_category_id` 逻辑引用）、`equipment`、`party`（`supplier_id`）、`locations`（`supplier_site_id` 逻辑引用） | 商品/资产/往来方/地点主数据 |
| 计量与组织（共享引用） | `uoms`、`orgs` | 共享基础主数据 |
| 质量结果/处置载体（参考数据） | `case_types`（`QUALITY`）、枚举 `quality_inspection_mode` / `quality_no_plan_policy`、控制参数 `quality.inspection.mode` / `quality.inspection.no_plan_policy`、单据类型 `QPL_STD` / `QIN_STD`、序列 `QPL` / `QIN` | 平台配置 / 参考数据 |
| 物料质量状态载体（交易状态，边界确认） | `batches.quality_status`、`serial_numbers.quality_status`（`unrestricted / inspection / blocked`） | 库存批次/序列主档上的状态字段，质量模块只做 `inspection → unrestricted|blocked` 联动 |

**不纳入**：`inspections` / `inspection_lines`（交易单据与行）；`cases` / `case_actions`（议题事实）；`supplier_qualification`（采购供应商资质投影，另属采购域）；`qualification_defs/requirements/verifications/evidences/holdings`（HCM 员工资质，另属人事域）；`service_quality_plans`（共享服务中心质检计划，SSC 域，v615）；`equipment` 校准/保养记录（维护/资产域，仅把 `equipment_id` 作为 `inspection_plan` 锚点引用）。

---

## 2. 现状盘点（2026-12-20，只读）

### 2.1 建模 / 服务 / API / 测试覆盖

| 对象（表） | Schema | 字段数（含技术字段） | 服务 | API | 测试（代表） |
|---|---|---:|---|---|---|
| `inspection_characteristics` | `inspection_characteristic.yaml`（global 主数据；`data_type` numeric/text/boolean/date；`severity` critical/major/minor；`status` active/inactive；删除 restrict：被计划行/检验行引用不可删，只能停用） | 13 | `quality_inspection_service.py`（计划/检验为主，检验项走通用对象 CRUD + 服务校验） | 通用对象 API（schema `authorization` 全用 `quality_characteristic:manage`） | `test_quality_schema_contract.py`、`test_quality_inspection_service.py` |
| `inspection_plans` | `inspection_plan.yaml`（`inspection_type` receiving/inventory/production(P1)；`org_scope: direct` + 库存职能；`approved_scope_key` 唯一；守卫：draft/approved/on_hold/obsolete 只读守卫 + approve/hold/resume/obsolete 动作） | 17 | `quality_inspection_service.py`（`approve_plan` / `hold_plan` / `obsolete_plan` / `assert_plan_editable` / `resolve_plan`） | 通用对象 API + 计划动作（`quality_plan:manage` / `quality_plan:approve`） | 同上 + `test_quality_inspection_api.py` |
| `inspection_plan_lines` | `inspection_plan_line.yaml`（`org_scope` 链式继承计划；`characteristic_id` 仅 draft 可改；覆盖值 target/lower/upper/uom/is_required 为空=继承） | 9 | 同上（`_plan_lines` / `_snapshot_lines`） | 通用对象 API | `test_quality_schema_contract.py`、`test_quality_inspection_service.py` |
| `inspections` / `inspection_lines`（非主数据，仅边界确认） | `inspection.yaml`（`skip_auto_menu: true`）、`inspection_line.yaml` | — | `quality_inspection_service.py`（`create_from_receipt` / `create_manual` / `start` / `save_results` / `complete` / `cancel`） | `quality_inspection_api.py`（8 路由：列表/详情/from-receipt/手工建/start/results/complete/cancel，均校验 `quality_inspection:*`） | `test_quality_inspection_service.py`、`test_quality_inspection_api.py`、`test_quality_gate.py`、`test_quality_decision.py`、`tests/e2e/test_quality_inspection_e2e.py`、`tests/service/receipt/test_receipt_quality_hook.py`、`tests/service/subcontract/test_subcontract_receipt_quality.py` |
| 迁移/种子（`v344` / `v344a` / `v615`） | 迁移脚本 | — | — | — | `tests/service/migration/test_migration_v300s_all.py`（v344/v344a 断言）、`tests/service/shared_service/test_ssc_phase2b_quality.py` |

> 口径：`resolve_plan` 匹配条件 = `status='approved' AND org_id AND inspection_type` + 物料/类别/设备三选一 + 供应商/供应商地点/设备可选收紧；排序 `(priority ASC, specificity_rank ASC, id ASC)`，`specificity_rank` 1（设备+物料+供应商地点）…8（物料类别）。`quality.inspection.mode` 默认 `inherit` 读取 `items.inspection_required`；`quality.inspection.no_plan_policy` 默认 `block`。

### 2.2 实库行数快照（`meta/architecture.db`，`mode=ro`，2026-12-20）

| 对象（表） | 行数 | 说明 |
|---|---:|---|
| `inspection_characteristics` | 0 | 检验项主数据为空（无基线目录） |
| `inspection_plans` / `inspection_plan_lines` | 0 / 0 | 无任何已批准检验计划 |
| `inspections` / `inspection_lines` | 0 / 0 | 质量单据从未产生 |
| `items` | 51 | 全部 `inspection_required=0`、`batch_tracked=0`、`serial_tracked=0`（无法触发检验/闸门） |
| `batches` / `serial_numbers` | 0 / 0 | 质量状态载体为空（`quality_status` 无数据可验） |
| `item_groups` | 3 | `FEIG1` / 子组 `TEST` / `SUBCONTRACT_FEE`；可作 `item_category_id` 候选但未绑定 |
| `equipment` | 1 | `SCN-EQ-KIT-001`（org_id=1），可作为设备锚点演示 |
| `locations` | 5 | `warehouse` 2 / `site` 1 / `zone` 1 / `bin` 1；**无 `supplier_site` 类型** |
| `party_relations` | 16 | `vendor` 6 / `customer` 10；`inspection_plan.supplier_id` 可挂 |
| `uoms` | 14 | 检验项单位引用可用 |
| `case_types`（`QUALITY`） | 15 条中 1 条 | `QUALITY` active；`reason_enum_type_id` / `defect_enum_type_id` 均为空 |
| `cases` / `case_actions` | 0 / 0 | 无质量议题 |
| `supplier_qualification` | 0 | 采购供应商资质投影（v450 已 SUCCESS） |
| `qualification_defs/requirements/verifications/evidences/holdings` | 0（5 表） | HCM 资质（与质量模块无接线） |
| `service_quality_plans` | 0 | SSC 共享服务质检计划（v615 已 SUCCESS，无种子） |

### 2.3 种子 / 权限 / 菜单 / 迁移落库

| 项 | 现状 | 结论 |
|---|---|---|
| 迁移记录 | `v344__quality_inspection_seed.py` SUCCESS（2026-11-23 05:17:57）、`v344a__items_inspection_required.py` SUCCESS（同刻）、`v615__shared_service_quality_phase2b.py` SUCCESS（2026-12-20 12:07:23）；全库终态 SUCCESS 615 / FAILED 1（既有 v493）/ SUPERSEDED 6，最新 `v631__feature_flag_overrides.py`（2026-12-20 12:07:29） | 质量种子与列迁移均已执行 |
| 枚举 | `quality_inspection_mode`（inherit/force_on/force_off）、`quality_no_plan_policy`（block/warn/skip）均存在 | 已落库 |
| 控制参数 | `quality.inspection.mode`=`inherit`、`quality.inspection.no_plan_policy`=`block`（各 1 条 def + 1 条全局值，domain=`inventory`） | 已落库 |
| 单据类型 / 编号 | `QPL_STD`（序列 35）、`QIN_STD`（序列 36），`scope_bo=quality_inspection`；`QPL` / `QIN` 序列存在 | 已落库 |
| `case_type=QUALITY` | active，`source_object_types=[inspection, receipt, delivery]`，`allowed_action_codes=[use_as_is, rework, scrap, return, pending_mrb]`，`liability_mode=optional`，`reason_enum_type_id` / `defect_enum_type_id` 为 **null** | 已落库；无原因/缺陷代码目录（P1 边界） |
| 权限（新） | `quality_characteristic:manage`、`quality_plan:manage` / `approve`、`quality_inspection:read` / `create` / `record` / `complete` / `cancel` / `override_release` 共 9 条 | 已落库 |
| 权限（旧） | `inspection:*`、`inspection_line:*`、`inspection_plan:*`、`inspection_plan_line:*`、`inspection_characteristic:*` 各 4 条（共 20 条） | 并存，来自通用对象/旧菜单维护链 |
| 权限集分配 | 「查看者」：旧 5 条 read + `quality_inspection:read`；「编辑者」：旧 create/read/update 15 条 + `quality_inspection:create` / `read`；**其余 7 条 `quality_*` 在默认权限集（查看者/编辑者）中未分配，仅「系统管理员」以 `*` 通配覆盖** | 权限双轨，按新权限无法完成录入/判定/审批/放行（除系统管理员） |
| 菜单 | 库内：`quality-management`（顶层，sidebar=1）、`inspection-management`（`/quality/inspection`）、`inspection-plan-management`（`/quality/inspection-plan`）、`inspection-characteristic-management`（`/quality/inspection-characteristic`），后 3 条 sidebar=0、required_permissions 为旧 `inspection*` 权限；**v344 的 3 条菜单（`quality-characteristics` / `quality-inspection-plans` / `quality-inspections`）不在库** | 菜单双轨；v344 菜单被 `init_menu_permissions.py` stale 清理（code 未进保留名单） |
| 种子脚本 | `meta/scripts` 下无质量主数据种子脚本（仅 `init_menu_permissions.py`/`migrate_enums.py` 提及 quality） | 缺一套可重复的质量主数据基线种子（参照 S15/S16 模式） |

---

## 3. 质量主数据对象角色与成熟度矩阵

| 成熟度维度 | 检验项 `inspection_characteristics` | 检验计划 `inspection_plans` + `_lines` | 物料检验开关 `items.inspection_required` | 共享引用（orgs / items / item_groups / equipment / party / locations） | `case_type=QUALITY` + 枚举/控制参数/编号 |
|---|---|---|---|---|---|
| Schema 真源 | ✅ 有（global、code 唯一、删除 restrict、启停动作） | ✅ 有（4 状态 + approved_scope_key 唯一 + 4 条只读守卫 + 4 个动作） | ✅ 有（`items.yaml` 物理列，索引 `idx_items_inspection_required`） | ✅ 均有 schema（`item_groups`/`equipment`/`party`/`locations`/`uoms`/`orgs`） | ✅ 已种子落库（v344） |
| 服务层 | ◐ 无独立 service，走通用对象 CRUD + 校验；被计划/检验引用 | ✅ `quality_inspection_service`（approve/hold/obsolete/resolve_plan/snapshot） | ✅ `QualityInspectionService` 读取（`create_from_receipt`） | ✅ 各自域已建 | ✅ `quality_case_executors`（QUALITY 动作 no-op 留痕） |
| API | ✅ 通用对象 API（`quality_characteristic:manage`） | ✅ 通用对象 API + 计划动作 | —（主数据维护用商品 API） | 各自域 | — |
| 权限/菜单 | 权限 ✅ / 菜单存在于 v344 但已不在库 ❌ | 权限 ✅ / 菜单缺失 ❌ | 无独立权限（随 `items`） | 各自域 | 权限 ✅ / 菜单缺失 |
| 初始种子 | ❌ 无（0 行） | ❌ 无（0 行） | ❌ 51 条全 0 | 有基础数据：items 51 / item_groups 3 / equipment 1 / party vendor 6 / uoms 14 / locations 5 | ✅ 有（枚举/参数/头类型/序列/case_type） |
| 实库数据 | 0 | 0 | 0 | 有（见 §2.2） | 有配置，无运行数据 |
| 消费链路 | `inspection_plan_lines.characteristic_id`、`inspection_lines.characteristic_id`（快照） | `resolve_plan`（收货/库存检验建单）→ 快照到检验行 | `create_from_receipt` 判定是否建检；`quality.inspection.mode` override | 计划匹配键（org/item/category/equipment/supplier/site） | 控制参数决定「无计划策略」；`QUALITY` 承载拒收追溯议题 |

> 结论：**建模/服务/测试是「已建好」状态，主数据是「未启用」状态**；断点在种子（检验项/计划/物料开关）与权限/菜单双轨，不在表结构。

---

## 4. 单一事实（SS）审视

| # | 冲突 / 关注点 | 证据 | 影响 | 建议口径 |
|---|---|---|---|---|
| SS-1 | **权限双轨**：schema/API 用 `quality_*`（9 条），菜单/权限集用旧 `inspection*`（20 条） | `inspection_characteristic.yaml#L22-L29`、`inspection_plan.yaml#L39-L49`、`quality_inspection_api.py#L41-L45`、库内权限集（查看者/编辑者）、`init_menu_permissions.py#L3066-L3132` | 菜单可见≠接口可调；`record/complete/cancel/override_release/quality_plan:manage/approve/quality_characteristic:manage` 7 条在默认权限集（查看者/编辑者）无人持有，仅系统管理员通配覆盖 | `quality_*` 为唯一权限真源；旧 `inspection*` 权限退场或仅作兼容映射；补齐权限集分配 |
| SS-2 | **菜单双轨**：v344 菜单（新路径/新权限/sidebar=1）vs `init_menu_permissions.py` 菜单（旧路径/旧权限/sidebar=0） | `v344__quality_inspection_seed.py#L104-L142`；`init_menu_permissions.py#L3064-L3132`（保护名单 `#L82-L93` 无 quality 菜单 code） | 库内质量菜单被清理/替换，前端入口与规格不一致 | 二选一：v344 菜单 code 进保留名单或迁移补登；删除/对齐旧菜单，统一路径与权限 |
| SS-3 | **检验触发口径**：`items.inspection_required` 物理列 vs `quality.inspection.mode` 控制参数 vs `item_attribute_values.inspection_required` 旧属性位 | `v344a__items_inspection_required.py#L1-L13`（注释提及属性位）；`quality_inspection_service.py#L646`（实际读 `items.inspection_required`）；控制参数库值 `inherit` | 文档/实现对「豁免/强检」真源表述不一 | 唯一真源 = `items.inspection_required`（主数据） + `quality.inspection.mode`（组织级覆盖）；属性位不参与，在字段描述中明示 |
| SS-4 | **物料类别引用**：`inspection_plan.item_category_id` 写「平台暂无独立类别对象」，实际有 `item_groups` 且 `resolve_plan` 已按该字段匹配 | `inspection_plan.yaml#L198-L208`；`quality_inspection_service.py#L215-L226`（类别匹配）；库内 `item_groups=3` | 描述漂移、字段无 relation/value_help，运营无法选类别 | 明确 `item_category_id` → `item_groups.id`（如口径确认），补 value_help/校验并修订描述 |
| SS-5 | **供应商地点引用**：`supplier_site_id` 为无约束逻辑引用；`vendor_account.yaml` 明确不建 supplier_site 对象，地点用 `locations.location_type='supplier_site'` | `inspection_plan.yaml#L265-L272`；`vendor_account.yaml#L21/L39`（设计说明）；库内 `locations` 无 `supplier_site` 行 | 计划填了 site 也选不到/配不出，匹配条件形同虚设 | 维持“地点 = locations(`location_type='supplier_site'`)”单一真源；plan 侧补 value_help 与来源校验 |
| SS-6 | **质量状态载体**：`batches.quality_status` / `serial_numbers.quality_status` 为唯一真源；非批次/序列物料无法拦截（spec D10） | P0 spec §0-3、§1.3；库内 `batches=0` / `serial_numbers=0` / `batch_tracked=0` / `serial_tracked=0` | 质量闸门无法在实库演示/验证 | 保持单一真源；基线种子需选批次/序列管理物料才能跑通闸门 |
| SS-7 | **资质主数据同名异域**：`supplier_qualification`（采购，v450 投影）与 `qualification_*`（HCM）均与质量检验无接线 | 库内均 0 行；`inspection_plan` 只引用 `party` / `locations` | 易被误当作质量模块主数据 | 边界写清：质量 P0 不消费资质；联动放 P1/P2 |

---

## 5. 缺口与优先级建议

| 优先级 | 缺口 | 现状 | 建议动作（研究结论，不在此实施） |
|---|---|---|---|
| **P0** | 权限/菜单双轨 | 9 条 `quality_*` 中 7 条未分配给默认权限集（仅系统管理员 `*` 通配覆盖）；菜单要求旧权限；v344 菜单已丢 | 收敛为 `quality_*` 单源：迁移/种子补权限集分配、对齐菜单（code/path/required_permissions/show_in_sidebar），v344 菜单 code 进 `init_menu_permissions` 保留名单；补架构守护测试 |
| **P0** | 无质量主数据基线种子 | 检验项 0、计划 0、`items.inspection_required` 全 0 | 新增可重复执行种子脚本（参照 S15/S16）：3–5 个检验项（覆盖 numeric/text/boolean/date）、1–2 个已批准计划（含行覆盖）、1+ 个演示物料 `inspection_required=1`（如可拦截需批次/序列管理）；配测试 |
| **P0** | `supplier_site_id` 无可选来源 | `locations` 5 条无 `supplier_site`；plan 无 value_help | 种子/或运营先建 1 个 `supplier_site` 地点样例；plan 字段补 value_help 指向 `locations(location_type='supplier_site')` 并校验与 `supplier_id` 一致 |
| **P1** | `item_category_id` 描述漂移、无绑定 | 描述称「暂无类别对象」；实际 `item_groups=3` | 明确 `item_category_id` → `item_groups` 口径，补 value_help/校验，修订字段描述 |
| **P1** | `case_type=QUALITY` 无原因/缺陷代码目录 | `reason_enum_type_id` / `defect_enum_type_id` 为空 | 沿用 P0 spec 的 P1 边界：新增原因/缺陷代码枚举（UD 目录）并绑定 `QUALITY` |
| **P1** | 资质/设备校准主数据与质量未联动 | `supplier_qualification` 0、`qualification_*` 0、`equipment` 仅 1 | 评估「供应商资质到期 → 计划/收货提示」「设备锚点校准到期」联动，归采购/资产域主数据，不在质量侧建表 |
| **P2** | 抽样策略主数据 | P0 仅全检；字段预留 `sampling_method` 等 | `inspection_level`/AQL 共享主数据（P1/P2，预留不建表） |
| **P2** | 合规型 QMS 主数据（文档/培训/审计） | 现状无，且 spec 明确不照搬 | 默认不做；确需时单独评估 |
| **不做** | 质量大域重建 / 复制共享主档 / 合并 SSC 质检计划 | — | 明确排除（见 §1 不纳入） |

---

## 6. 与既有规格的关系与下一步

- P0 实施任务 `T1–T10` 已交付建模/服务/测试与 v344/v344a 迁移；本研究的结论是**其后的主数据启用与治理**问题，不改 P0 规格的状态机/判定/闸门语义。
- 建议下一步（候选，排序即优先级，不预估工时）：
  - `T-QM1`（P0）：质量权限/菜单单源收敛（`quality_*` 进权限集、菜单与 API 对齐、v344 菜单保留名单/旧菜单清理）+ 守护测试。
  - `T-QM2`（P0）：质量主数据基线种子脚本（检验项 + 计划 + 演示物料开关，可重复执行）+ 测试。
  - `T-QM3`（P0/P1）：种子内补 `supplier_site` 地点样例；plan 的 `supplier_site_id` 校验/value_help。
  - `T-QM4`（P1）：`item_category_id` → `item_groups` 口径与 value_help；`QUALITY` 原因/缺陷枚举。
- 若需要修订 P0 spec 或新增实施 spec，建议单独评审后开 `spec-quality-master-data-*`，不混入本只读研究文档。

---

## 7. 取证清单（只读）

- 数据库：`meta/architecture.db`（SQLite `mode=ro`），查询表：`inspection_characteristics`、`inspection_plans`、`inspection_plan_lines`、`inspections`、`inspection_lines`、`items`、`item_groups`、`batches`、`serial_numbers`、`equipment`、`locations`、`party_relations`、`uoms`、`cases`、`case_types`、`case_actions`、`supplier_qualification`、`qualification_defs/requirements/verifications/evidences/holdings`、`service_quality_plans`、`schema_migrations`、`enum_types`、`enum_values`、`control_parameter_defs`、`control_parameter_values`、`permissions`、`permission_sets`、`permission_set_permissions`、`menus`、`number_sequences`、`document_types`、`type_definitions`。
- 文件：`meta/schemas/inspection_characteristic.yaml`、`inspection_plan.yaml`、`inspection_plan_line.yaml`、`inspection_line.yaml`、`inspection.yaml`、`items.yaml`（inspection_required）、`vendor_account.yaml`（supplier_site 说明）；`meta/services/quality_inspection_service.py`、`quality_gate_service.py`、`quality_decision.py`、`quality_rollup.py`、`quality_case_executors.py`；`meta/api/quality_inspection_api.py`；`meta/migrations/v344__quality_inspection_seed.py`、`v344a__items_inspection_required.py`、`v615__shared_service_quality_phase2b.py`；`meta/scripts/init_menu_permissions.py`。
- 测试清单：`meta/tests/service/quality/test_quality_schema_contract.py`、`test_quality_inspection_service.py`、`test_quality_gate.py`、`test_quality_decision.py`、`meta/tests/api/test_quality_inspection_api.py`、`meta/tests/e2e/test_quality_inspection_e2e.py`、`meta/tests/service/receipt/test_receipt_quality_hook.py`、`meta/tests/service/subcontract/test_subcontract_receipt_quality.py`、`meta/tests/service/migration/test_migration_v300s_all.py`、`meta/tests/shared/quality_fixtures.py`。
- 临时只读查询脚本已清理，未对 `architecture.db` 做任何写入。
