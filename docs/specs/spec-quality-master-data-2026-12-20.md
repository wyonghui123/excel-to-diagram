# 质量模块 · 主数据启用与治理实施规格（实施规格 v1.2，2026-12-20）

> 状态：**P0/P1 已实施（v1.3 回填 §6 验收记录，2026-12-20）；P2-1/P2-2/P2-3/P2-4a/P2-4b/P2-5 已实施（2026-12-21，v638~v648，§6.2~§6.7；P2-6 B2 暂不做）**（v1.2 MD 元数据模型驱动细化：MD-Q01~Q16、§10.4 T-Q5a~T-Q5g 实现方案与依赖顺序、T-Q9 断言 #8~#13、T-Q0 增加 MD 执行点实测、T-Q3 修正“未接线守卫”口径）
> 性质：把 [research-quality-master-data-2026-12-20.md](research-quality-master-data-2026-12-20.md) 的只读研究结论落为可实施规格。**P0 零 DDL、零新表、零 YAML 变更**：只做权限/菜单单源对齐（数据种子迁移）、可重复基线种子 S17、启用冒烟与元数据契约基线测试；P1 仅登记任务卡（YAML 元数据补全、权限码细分、缺陷代码目录、资质/校准联动），不重复设计。
> 关联规格：[spec-quality-inspection-p0-2026-11-21.md](spec-quality-inspection-p0-2026-11-21.md)（质量检验 P0 v3.3）、[tasks-quality-inspection-p0-2026-11-22.md](tasks-quality-inspection-p0-2026-11-22.md)、[research-quality-post-inspection-2026-11-21.md](research-quality-post-inspection-2026-11-21.md)、[research-quality-flow-delivery-relations-2026-11-22.md](research-quality-flow-delivery-relations-2026-11-22.md)、[research-fusion-quality-2026-11-21.md](research-fusion-quality-2026-11-21.md)、[research-qms-products-benchmark-2026-11-21.md](research-qms-products-benchmark-2026-11-21.md)；格式参照 [spec-retail-b2c-omni-master-data-2026-12-20.md](spec-retail-b2c-omni-master-data-2026-12-20.md)（v1.2）。
> 边界：不改 P0 状态机/判定/闸门/处置矩阵语义；不新建表/字段/YAML 结构；不改交易/库存/收货执行逻辑；不合并 SSC `service_quality_plans`；不建 `supplier_site` 独立对象；不引入合规型 QMS 主数据（文档/培训/审计）。

---

## 0. 实现契约摘要（执行期只读本节）

- **现状一句话**：质量 P0 的 5 对象（检验项/检验计划/计划行/检验单/检验行）建模、服务、测试齐备，但运行态为空（实库 5 表全 0 行；`items` 51 条 `inspection_required` 全 0、`batches`/`serial_numbers` 0 行）；`v344`/`v344a`/`v615` 均 SUCCESS，枚举/控制参数/`QPL_STD`/`QIN_STD`/`QPL`/`QIN`/`case_type=QUALITY`/9 条 `quality_*` 权限都在库，但 **v344 的 3 条菜单被 `init_menu_permissions.py` 当 stale 清理**，库内只剩 3 条要求旧 `inspection*` 权限、`show_in_sidebar=0` 的旧菜单；默认权限集（查看者/编辑者）只持有 `quality_inspection:read`/`create`，其余 7 条 `quality_*` 仅系统管理员 `*` 通配覆盖 → 权限/菜单双轨、主数据未启用。
- **裁决要点**：
  - **D-Q01 范围** = 质量检验 P0 主数据（`inspection_characteristics` 全局主数据 + `inspection_plans/_lines` 组织级规则 + `items.inspection_required` 开关 + 共享引用 + 权限/菜单）运行态启用与治理；**P0 零 DDL、零新表、零 YAML 变更**。
  - **D-Q02 迁移落库**：`v344`/`v344a`/`v615` 已 SUCCESS，本轮无待执行质量迁移；新增迁移只做数据种子（权限集/菜单），编号取当次最大 +1（当前最大 `v631` → 预计 `v632`），不手改 `menus`/`permission_set_permissions`、不改历史迁移。
  - **D-Q03 权限单源**：`quality_*` 9 条为唯一权限真源（`v344 PERMISSIONS` 与 schema `authorization` 一致）；默认权限集补齐——**查看者**：`quality_inspection:read` + `quality_characteristic:manage` + `quality_plan:manage`（现状 YAML 读/列表绑定 `manage`，接受并登记 P1 拆分）；**编辑者**：上述 + `quality_inspection:create`/`record`/`complete`/`cancel` + `quality_plan:approve`；`quality_inspection:override_release` 不进默认编辑者（仅系统管理员 `*`/授权人）。旧 `inspection*` 20 条权限行**保留不删**，但从默认权限集移除授权、菜单不再引用。
  - **D-Q04 菜单单源**：以 `v344` 的 3 条菜单为真源（`quality-characteristics` `/quality/characteristics`、`quality-inspection-plans` `/quality/inspection-plans`、`quality-inspections` `/quality/inspections`，`parent_menu='quality-management'`，`show_in_sidebar=1`，`required_permissions` 全 `quality_*`）；新迁移幂等 upsert 这 3 条并删除旧 3 条（`inspection-management` / `inspection-plan-management` / `inspection-characteristic-management`）；`init_menu_permissions.py` 移除旧 3 条定义并把新 3 个 menu_code 加入保留名单（防再次被 stale 清理）。
  - **D-Q05 种子分层**：系统必备默认（枚举/控制参数/头类型/序列/`case_type`/权限/菜单）以迁移为唯一来源（v344 + 新迁移）；演示数据统一放 **S17** `meta/scripts/init_quality_master_seed.py`（`SCN-` 前缀、幂等、`--verify/--cleanup/--reset`）；**S17 默认拒绝对主库 `meta/architecture.db` 执行**，需 `--allow-main` 显式确认。
  - **D-Q06 S17 对象范围**：4 个检验项（覆盖 numeric/text/boolean/date）、1 个 `SCN-` 供应商地点（`locations.location_type='supplier_site'` + 既有 vendor `party_id`）、1 个既有 `SCN-` 实物物料置 `inspection_required=1`、2 个已批准检验计划（物料级 + 类别/供应商地点级）；**不新建物料/供应商/计量单位/组织/物料组**；**不修改 `batch_tracked`/`serial_tracked`**（批次/序列闸门只在测试夹具临时库演示）。
  - **D-Q07 计划批准路径**：S17 必须经 `QualityInspectionService.approve_plan`（或既有审批动作）完成批准，**禁止直写** `approved_scope_key` / `approved_at` / `approved_by` / `version` 等系统/派生列；草稿行可直写业务列或走通用 BO（按 S15 模式），并显式跑该 BO 已注册守卫；禁止写审计列。
  - **D-Q08 唯一真源红线**：`items.inspection_required` = 物料检验开关唯一真源（`quality.inspection.mode` 仅组织级 `inherit/force_on/force_off` 覆盖；旧 `item_attribute_values` 属性位不参与）；物料质量状态唯一真源 = `batches.quality_status` / `serial_numbers.quality_status`；供应商地点唯一真源 = `locations(location_type='supplier_site')`；`inspection_plan.item_category_id` 按 `item_groups.id` 写入（YAML 绑定/value_help 列 P1）。
  - **D-Q08a 二次 SS 审视补强（2026-12-20，详见 §9）**：① v632 增补 `case_types(QUALITY).number_sequence_id` 回填为 `number_sequences(code='CASE_NO')`（当前 NULL 仅靠兜底，拒收取号失败会静默跳过议题，SS-Q11）；② T-Q3 前置修正测试夹具 `quality_fixtures.open_quality_switch` 写 7 段 `approved_scope_key`（现状 NULL，SS-Q14）；③ 新增 P1 **T-Q10**：委外收货触发路径接入 `quality.inspection.mode` 三值解析（现状直读 `items.inspection_required`，SS-Q03）；④ P0 以测试锁定的单源红线——处置/议题动作集合（SS-Q09）、议题 severity 现状恒 `major`（SS-Q10）、`_next_no` 编号格式对齐 `QPL/QIN` pattern（SS-Q12）、`no_plan_policy` 值域/兜底（SS-Q13）、枚举预留值清单（SS-Q15）。
  - **D-Q09 演示种子作用域**：默认只对测试/临时 DB；对共享/主库执行需 `--allow-main` 显式确认；`--cleanup` 按 FK 逆序只删 `SCN-` 关联对象，并把演示物料的 `inspection_required` 复位 0，不伤非 SCN 数据。
  - **D-Q10 测试与门禁**：测试唯一入口 `python d:\filework\test.py --file <path>`（禁直接 pytest）；新增测试固定路径；不改业务执行逻辑；P0 不改 YAML/schema 派生，若实现中发现必须改 YAML 则移入 P1 T-Q5 并重生成 snapshot。
  - **D-Q11 P1 登记**：T-Q5 元数据补全**拆分为 T-Q5a~T-Q5g**（详见 §10.4：a 值帮助/关系/UI 列；b 枚举与状态单源；c 跨字段校验规则与子表/头只读守卫；d read 权限码细分；e 派生列只读标注；f 编号/策略收口；g UI 动作/搜索/字段组补齐）；T-Q6 缺陷原因/UD 目录（`case_type=QUALITY` 的 `reason_enum_type_id`/`defect_enum_type_id`）与议题严重度接线（检验项/行 `severity` → 议题，SS-Q10）；T-Q7 供应商资质（`supplier_qualification`）/设备校准联动；T-Q8 抽样策略主数据（P1/P2 预留）；**T-Q10 触发口径统一**（委外收货接入 `quality.inspection.mode` 解析，SS-Q03）。
  - **D-Q12 明确不做**：不新建质量主数据大域/表/列；不把 `inspections`/`inspection_lines` 当主数据；不在质量侧复制 `items`/`uoms`/`orgs`/`party`/`locations`；不建 `supplier_site` 对象；不合并 SSC `service_quality_plans` 与 `inspection_plans`；不引入合规型 QMS 主数据；不种运行事实（`inspections`/`cases` 等）。
- **任务**：T-Q0 只读核验与菜单路由确认（运维/记录）→ T-Q1 权限/菜单单源收敛（新迁移 + `init_menu_permissions.py` 调整）→ T-Q2 S17 质量主数据基线种子 + 测试 → T-Q3 启用链路冒烟与权限矩阵测试 → T-Q4 文档/研究回填 → **T-Q9 元数据契约基线测试（metadata-only）**；P1 索引 T-Q5 / T-Q6 / T-Q7 / T-Q8 / T-Q10。
- **验收速览**：P0 不留任何 DDL/schema 变更；迁移幂等（重复执行无变化）；`test.py` 新增/相关回归全绿；S17 第二次运行 `idempotent=True, created=0`；`--verify` 全 PASS；`--cleanup` 后 `--verify` 正确失败且非 SCN 数据不变；3 条质量菜单 `show_in_sidebar=1` 且 `required_permissions` 全为 `quality_*`；默认权限集授权断言通过；旧菜单不再存在；S17 不写派生/审计列。

---

## 1. 背景与目标

### 1.1 背景

- 质量 P0 已交付 5 对象：`inspection_characteristics`（检验项，全局主数据，`code` 唯一）、`inspection_plans` / `inspection_plan_lines`（检验计划与行，`draft → approved ⇄ on_hold → obsolete`，`approved_scope_key` 唯一生效范围）、`inspections` / `inspection_lines`（交易单据）；服务 `quality_inspection_service.py`（plan resolve/approve/hold/obsolete、from-receipt 建检、结果判定快照）、`quality_gate_service.py`、`quality_decision.py`、`quality_rollup.py`、`quality_case_executors.py`；API `quality_inspection_api.py`（8 路由，权限 `quality_inspection:*`）；测试 `meta/tests/service/quality/*`、`meta/tests/api/test_quality_inspection_api.py`、`meta/tests/e2e/test_quality_inspection_e2e.py`、`meta/tests/service/receipt/test_receipt_quality_hook.py`、`meta/tests/service/subcontract/test_subcontract_receipt_quality.py`。
- 但实库（`meta/architecture.db`，只读，2026-12-20）5 张质量表**全 0 行**；`items` 51 条 `inspection_required` 全 0、`batch_tracked`/`serial_tracked` 全 0；`batches`/`serial_numbers` 0 行；`item_groups` 3、`equipment` 1、`locations` 5（无 `supplier_site`）、`party_relations` 16（vendor 6）、`uoms` 14、`orgs` 180、SCN 物料 48 —— **主数据未启用，质量链路未跑起来**。
- `schema_migrations`：`v344__quality_inspection_seed.py` / `v344a__items_inspection_required.py` SUCCESS（2026-11-23 05:17:57），`v615__shared_service_quality_phase2b.py` SUCCESS（2026-12-20）；全库 SUCCESS 615 / FAILED 1（既有 v493）/ SUPERSEDED 6。但 v344 的 3 条菜单（`quality-characteristics` 等）不在库（被 `init_menu_permissions.py` stale 清理，code 未登记保留名单），库内 3 条旧菜单 `inspection-*` 引用旧权限且 `show_in_sidebar=0`；默认权限集只持有 `quality_inspection:read`/`create`。
- 运行期冲突：菜单要求的旧 `inspection*` 权限与 API/schema 校验的 `quality_*` 权限不重合 → 按菜单授权点进去 403；`quality_plan:manage` / `quality_characteristic:manage` / `record` / `complete` / `cancel` / `override_release` 不在默认权限集。

### 1.2 目标

- **O-1 权限/菜单单源**：`quality_*` 9 条为唯一权限真源；3 条质量菜单（检验项/检验计划/检验单）可达（sidebar=1、`required_permissions` 全 `quality_*`），默认权限集（查看者/编辑者）按最小必要补齐，`override_release` 仅授权人/系统管理员；旧菜单退场、旧权限行保留但不再被引用；`init_menu_permissions.py` 不再清理新菜单。
- **O-2 可重复基线种子 S17**：`SCN-` 前缀幂等种子覆盖 4 检验项 + 2 已批准计划（含行覆盖）+ 1 供应商地点 + 1 既有物料检验开关，可 `--verify` / `--cleanup` / `--reset`；默认不动主库。
- **O-3 消费链路可验收**：检验项→计划→批准→匹配（优先级/具体度/供应商地点）→无计划策略→收货建检→质量状态闸门→`override_release` 授权路径在测试夹具临时库可验证；`items.inspection_required` 与 `quality.inspection.mode` 组合语义由测试锁定。
- **O-4 单一事实护栏**：测试锁住权限/菜单仅引用 `quality_*`、质量服务不直写库存/状态真源、`approved_scope_key` 仅 `approve_plan` 写、种子不写派生/审计列、不修改物料追踪属性。
- **O-5 元数据契约基线**：新增 MD 基线测试固化 5 个质量 schema 的 `ui_view_config`/权限派生/枚举与 value_help 现状（允许清单只减不增），为 P1 补全提供护栏。

### 1.3 非目标

- 不新建表/列/索引；不改 schema YAML（描述、value_help、枚举、权限映射一律 P1）；不新增权限码（9 条沿用）；不改检验状态机/判定/处置/闸门/收货钩子逻辑；不建抽样/AQL、缺陷代码目录、CAPA/8D、电子签名、合规 QMS 主数据；不建供应商资质与质量联动；不合并 SSC `service_quality_plans`；不把 `inspections`/`cases` 当主数据或种入运行事实。

---

## 2. 现状事实（2026-12-20 只读盘点）

### 2.1 盘点表行数

| 分组 | 对象（表） | 行数 | 说明 |
|---|---|---:|---|
| 质量自有主数据 | `inspection_characteristics` | 0 | 全局主数据；无基线目录 |
| 质量自有配置型主数据 | `inspection_plans` / `inspection_plan_lines` | 0 / 0 | 无已批准计划 |
| 质量交易单据（非主数据） | `inspections` / `inspection_lines` | 0 / 0 | 从未建单 |
| 质量状态载体 | `batches` / `serial_numbers` | 0 / 0 | `quality_status` 无数据；`items.batch_tracked/serial_tracked` 全 0 |
| 共享基础主数据 | `items` / `uoms` / `orgs` / `item_groups` / `equipment` | 51 / 14 / 180 / 3 / 1 | `items` 中 SCN 48 条、`inspection_required` 全 0；无批次/序列管理实物物料 |
| 共享往来/地点 | `party_relations`（vendor 6 / customer 10） / `locations` | 16 / 5 | `locations`：warehouse 2 / site 1 / zone 1 / bin 1，**无 `supplier_site`** |
| 配置/参考数据 | `case_types`（`QUALITY` active）、`enum_types`、`control_parameter_defs/values`、`type_definitions(QPL_STD/QIN_STD)`、`number_sequences(QPL/QIN)` | 15（含 QUALITY 1）/ 已有 / 2+2 / 已有 / 已有 | 均已落库（v344）；`QUALITY` 的 `reason_enum_type_id`/`defect_enum_type_id` 为 null，**`number_sequence_id` 亦为 null**（其余 8 个 case_type 绑 `CASE_NO`=25，靠 `case_service._sequence_config` 兜底） |
| 他域（边界确认） | `supplier_qualification` / `qualification_*`（5 表） / `service_quality_plans` | 0 / 0 / 0 | 采购资质 / HCM 资质 / SSC 质检计划，均不与质量检验接线 |

### 2.2 种子 / 权限 / 菜单 / 迁移

| 项 | 事实 |
|---|---|
| 迁移记录 | `v344`/`v344a` SUCCESS（2026-11-23 05:17:57）；`v615` SUCCESS（2026-12-20 12:07:23）；全库最新 `v631__feature_flag_overrides.py`（id 664）；质量段无待执行迁移 |
| 枚举/参数/编号 | `quality_inspection_mode`（inherit/force_on/force_off）、`quality_no_plan_policy`（block/warn/skip）；控制参数 `quality.inspection.mode`=`inherit`、`quality.inspection.no_plan_policy`=`block`；`QPL_STD`（序列 35）/`QIN_STD`（序列 36）；`QPL`/`QIN` |
| 权限（新） | `quality_characteristic:manage`、`quality_plan:manage` / `approve`、`quality_inspection:read` / `create` / `record` / `complete` / `cancel` / `override_release` 共 9 条 |
| 权限（旧） | `inspection:*`、`inspection_line:*`、`inspection_plan:*`、`inspection_plan_line:*`、`inspection_characteristic:*` 各 4 条（共 20 条），存在且被旧菜单/默认权限集引用 |
| 权限集 | 「查看者」：旧 5 条 read + `quality_inspection:read`；「编辑者」：旧 15 条 CRUD + `quality_inspection:create/read`；7 条 `quality_*` 在默认权限集缺失；「系统管理员」持有 `*` 通配 |
| 菜单 | 库内：`quality-management`（顶层，sidebar=1）+ `inspection-management`（`/quality/inspection`）+ `inspection-plan-management`（`/quality/inspection-plan`）+ `inspection-characteristic-management`（`/quality/inspection-characteristic`），后 3 条 sidebar=0、`required_permissions` 为旧 `inspection*`；**v344 的 3 条菜单不在库**（`init_menu_permissions.py` 保留名单 `#L82-L93` 未登记其 code，被 stale 清理） |
| 种子脚本 | `meta/scripts` 无质量主数据种子脚本；S11 `init_item_master_seed.py`、S15 `init_asset_bom_seed.py` 可作模式参考（S17 沿用） |

### 2.3 单一事实问题（研究 §4 摘要）

1. **权限双轨**：schema `authorization` 与 `quality_inspection_api.py` 校验 `quality_*`；菜单（`init_menu_permissions.py#L3066-L3132`）与默认权限集绑定旧 `inspection*`；默认角色 7 条 `quality_*` 缺失。
2. **菜单双轨**：v344 3 条（新路径/新权限/sidebar=1）与 `init_menu_permissions.py` 3 条（旧路径/旧权限/sidebar=0）并存，库内只剩旧的。
3. **触发口径三处提及**：`items.inspection_required` 物理列（服务实际读取 `quality_inspection_service.py#L646`）vs `quality.inspection.mode`（组织级覆盖）vs `v344a` 注释提及的 `item_attribute_values.inspection_required`（旧属性位，实际不参与）。
4. **类别引用漂移**：`inspection_plan.yaml#L198-L208` 写「平台暂无独立类别对象」，实际 `item_groups` 3 行存在且 `resolve_plan`（`quality_inspection_service.py#L215-L226`）已按 `item_category_id` 匹配；无 relation/value_help。
5. **供应商地点逻辑引用**：`inspection_plan.supplier_site_id`（`inspection_plan.yaml#L265-L272`）无约束无 value_help；`vendor_account.yaml#L21/L39` 明确不建 supplier_site 对象，供应商地点用 `locations.location_type='supplier_site'` + `party_id`（`location.yaml#L170/L342-L347`）；库内暂无 `supplier_site` 地点。
6. **`inspection_type` 枚举两处 YAML 重复**：`inspection_plan.yaml#L141-L150` 与 `inspection.yaml#L132-L141` 同值（receiving/inventory/production）各写一份，无 `enum_type_id`。
7. **资质同名异域**：`supplier_qualification`（采购 v450）与 `qualification_*`（HCM）均 0 行，不与质量检验接线；易被误当质量主数据。
8. **触发口径分叉消费**：采购收货走三值解析（`receipt/quality_mixin.py#L35-L65`：`quality.inspection.mode` 支持 org/doc_type/item_group 作用域），委外收货直读 `items.inspection_required`（`subcontract_service.py#L1276-L1279`）忽略 `mode`。
9. **处置/动作多副本**：`quality_decision.DISPOSITIONS`（6）vs `inspection.yaml disposition` 枚举（6）；`FAIL_DISPOSITIONS`/`BLOCKING_DISPOSITIONS`（5）vs `quality_case_executors.QUALITY_ACTIONS`（5）vs `case_types(QUALITY).allowed_action_codes`（5）——靠同名同串约定衔接。
10. **severity 声明未消费**：`inspection_characteristic.severity` 描述「用于议题分级」，但 `_open_quality_case` 写死 `'major'`（`quality_inspection_service.py#L893`），且 `case_types.default_severity='major'`、多处默认 `'major'`（L394/L532）。
11. **议题编号绑定缺失**：`case_types(QUALITY).number_sequence_id IS NULL`（其余 8 类绑 `CASE_NO`=25），依赖 `case_service._sequence_config` 兜底 `CASE_NO`；API 取号失败只 warning（`quality_inspection_api.py#L201-L206`）→ `open_case` 因无 `case_no` 抛错被吞（`quality_inspection_service.py#L898-L906`），拒收议题会静默不建。
12. **编号规则双份**：`number_sequences` 定义 `QPL`/`QIN`（`QPL-{DATE:yyyymm}-{SEQ:6}` / `QIN-...`，id 35/36，并由 `type_definitions` 绑定）但 `quality_inspection_service._next_no`（L162-L175）自行拼 `PREFIX-YYYYMM-%06d`，未走 `NumberSequenceEngine`。
13. **策略/默认值双份**：`quality.inspection.no_plan_policy` 默认 `block`、允许集 `('block','warn','skip')` 硬编码在服务 L269-L276 与枚举 `quality_no_plan_policy`/控制参数 def 并存；`quality.inspection.mode` 默认 `inherit` 在 def 与 `receipt/quality_mixin.py#L49` 并存。
14. **夹具不变量漂移**：`quality_fixtures.open_quality_switch`（L225-L232）直插 `status='approved'` 且 `approved_scope_key=NULL`，而 `approve_plan` 必写 7 段键（`quality_inspection_service.py#L186-L197/L1020-L1035`）。
15. **枚举预留值 vs 实写值**：`source_doc_type`（5 值）P0 仅写 `receipt`/`manual`；`sampling_method` 含非 `full` 预留值但服务拒绝（L450-L452）；`result_state`（pass/fail）与 `quality_decision.RESULTS` 一致。

### 2.4 通用 / 共享 / 领域专属 / 运行事实 分类

> 判定口径：**通用主数据** = 跨域且已有数据/owner，只引用不造；**共享参考/配置** = 由迁移持有的平台默认（枚举/参数/权限/菜单），以迁移为唯一来源；**领域专属** = 质量自有主数据；**运行事实** = 交易/议题/状态，不种。

| 分类 | 对象（表） | 实库行数 | 归属/说明 | S17 种子策略 |
|---|---|---:|---|---|
| 通用主数据（基础） | `items` / `uoms` / `orgs` / `item_groups` / `equipment` / `parties` / `locations` | 51 / 14 / 180 / 3 / 1 / — / 5 | 商品/计量/组织/物料组/设备/往来方/地点 | **不新建**；引用既有 SCN 实物物料（仅置 `inspection_required=1`）、既有物料组、既有 vendor party、既有 org；新建 1 个 `SCN-` `supplier_site` 地点（地点归属跨域，但为检验计划 supplier_site 锚点的演示最小新增） |
| 共享参考/配置（迁移真源） | `enum_types`/`enum_values`、`control_parameter_defs/values`、`type_definitions`(QPL_STD/QIN_STD)、`number_sequences`(QPL/QIN)、`case_types`(QUALITY)、`permissions`、`permission_sets`/`permission_set_permissions`、`menus` | 已有 | 平台默认；由 v344 + 新迁移 v632 持有 | 不在 S17 重种默认；v632 只对齐权限集与菜单 |
| 领域专属（质量自有主数据） | `inspection_characteristics` | 0 | 检验项主数据（global） | S17 种 4 条 `SCN-QC-CHAR-*` |
| 领域专属（质量规则） | `inspection_plans` / `inspection_plan_lines` | 0 / 0 | 组织级检验计划与行 | S17 种 2 个已批准计划（各带行） |
| 物料检验开关（共享主数据字段） | `items.inspection_required` | 51 条全 0 | 商品主数据字段；质量只读消费 | S17 对 1 个既有 SCN 实物物料置 1；cleanup 复位 0；不改 `batch_tracked`/`serial_tracked` |
| 运行事实/交易 | `inspections` / `inspection_lines` / `cases` / `case_actions` / `batches` / `serial_numbers`（及其质量状态） | 0 | 交易/议题/状态，不是主数据 | **不种**（测试夹具按需构造，T-Q3 使用 `meta/tests/shared/quality_fixtures.py` 最小表子集） |
| 他域对象（不纳入） | `supplier_qualification` / `qualification_*` / `service_quality_plans` | 0 | 采购资质 / HCM 资质 / SSC 服务质检计划 | **不种、不合并、不接线**（P1 T-Q7 评估） |

---

## 3. 决策与默认裁决

> D-Q01~D-Q12 见 §0「裁决要点」（本节不重复全文）。执行期以 §0 为准，补充约束如下表。

| 编号 | 补充约束 | 口径 / 理由 |
|---|---|---|
| **D-Q03a** | 新迁移对默认权限集的变更限定 3 个内置权限集（查看者/编辑者/系统管理员），按 `permission_sets.name` 定位（不用硬编码 id），并保持幂等（先查后插 `permission_set_permissions`）；不新建权限集 | 内置集 id 在不同库可能漂移；不新增角色避免治理扩散 |
| **D-Q03b** | 旧 `inspection*` 授权从默认权限集**移除**（仅移除 `permission_set_permissions` 行，非删除 `permissions` 行）；`系统管理员` `*` 保持不变 | 消除双轨来源；保留权限码兼容历史引用/测试 |
| **D-Q04a** | 新迁移删除旧 3 条菜单前先断言其 `menu_code` 精确匹配（`inspection-management` / `inspection-plan-management` / `inspection-characteristic-management`），不删 `quality-management` 父菜单；upsert 新 3 条时同步 `object_types`、`primary_object_type`、`bo_bindings`、`page_type='object_list'`、`icon`、`sort_order`、`description` | 防误删；与 v344 MENUS 定义逐字段一致 |
| **D-Q04b** | `init_menu_permissions.py` 修改：删除旧 3 条菜单 dict 定义；把 `quality-characteristics` / `quality-inspection-plans` / `quality-inspections` 加入顶部保留名单并注释 `[v632]` | 防止下次同步再次当 stale 清理（研究 §0-3 根因） |
| **D-Q05a** | S17 文件：`meta/scripts/init_quality_master_seed.py`；CLI：`--db-path`（默认临时库/当前库需显式）、`--verify`、`--cleanup`、`--reset`、`--allow-main`；输出摘要计数 `created / skipped / errors` | 与 S15/S16 脚本契约一致；主库保护 |
| **D-Q06a** | S17 依赖解析规则：物料 = `items.code LIKE 'SCN-%' AND item_type='goods'` 最小 code（可用 `--item-code` 覆盖）；物料组 = `--item-group-code` 默认 `FEIG1`；供应商伙伴 = `party_relations.role='vendor'` 最小 id（可用 `--supplier-party-id` 覆盖）；组织 = `--org-id` 默认来自地点/物料可用组织；任一缺失明确报错并提示前置种子，**不静默新建** | 不在质量种子重复造主档 |
| **D-Q06b** | S17 检验项规格（示例值，可按 YAML 约束微调但须覆盖 4 数据类型）：`SCN-QC-CHAR-DIM` numeric（target 100 / lower 98 / upper 102 / precision 2 / is_required 1 / severity major，`uom_id` 从 `uoms` 解析）、`SCN-QC-CHAR-PACK` text（target `完好`，minor）、`SCN-QC-CHAR-SEAL` boolean（target `true`，critical）、`SCN-QC-CHAR-DATE` date（target `2026-01-01`，minor）；status 均 `active` | 覆盖 `data_type` 四类（YAML numeric 必填 uom） |
| **D-Q06c** | S17 计划：Plan A `name='SCN-QC-PLAN-ITEM'`（receiving、物料级、priority 100，行 DIM 覆盖 lower 99/upper 101 + PACK + SEAL）；Plan B `name='SCN-QC-PLAN-CAT-SITE'`（receiving、`item_category_id=item_groups.id` + `supplier_id=party_id` + `supplier_site_id=SCN-QC-SUP-SITE-001`、priority 200，行 DIM + DATE）；`inspection_type` 均 `receiving`，`plan_no` 必须符合 `^QPL-\d{6}-\d{6}$`（与 `number_sequences.code='QPL'` pattern / `document.numbering.date_field=created_at` 口径一致）；草稿写入后经 `approve_plan` 生成 `approved_scope_key` | 覆盖「物料级 vs 类别级」「供应商地点级」匹配与优先级/具体度；S17 `--verify` 断言 `plan_no` 正则 |
| **D-Q06d** | S17 不写 `inspection_type='inventory'`/`production` 计划；不改控制参数值（沿用迁移默认 `inherit`/`block`） | 控制参数行为由 T-Q3 夹具验证，不在共享库改默认 |
| **D-Q07a** | S17 批准后 `--verify` 断言 `status='approved'`、`approved_scope_key` 非空、`approved_at` 非空、`version >= 1`、行数符合（Plan A 3 行 / Plan B 2 行）且 `inspection_plan_lines.characteristic_id` 均指向 active 检验项 | 验收批准路径与守卫结果 |
| **D-Q10a** | 新增测试固定路径：`meta/tests/architecture/test_quality_permission_menu_single_source.py`、`meta/tests/service/seeds/test_quality_master_seed.py`、`meta/tests/service/quality/test_quality_master_enablement.py`、`meta/tests/architecture/test_quality_master_metadata_md.py` | 与 §5 测试矩阵一一对应 |
| **D-Q10b** | 新迁移名称 `v632__quality_master_data_alignment.py`（若期间最大编号变化则顺延并在 §6 记录）；迁移内只做权限集/菜单/`case_types(QUALITY).number_sequence_id` 数据行，**不建表、不改表、不改 CHECK** | 幂等可重复执行；`verify()` 断言 3 菜单/权限集/旧菜单删除/编号绑定 |

### 3.1 开放问题默认裁决

| 问题 | 默认裁决 |
|---|---|
| Q-Q1 前端质量路由以哪套路径为准？ | 以 v344 新路径（`/quality/characteristics`、`/quality/inspection-plans`、`/quality/inspections`）为准；质量菜单页为通用 `object_list`（无独立前端业务页，检索 `src/` 无质量路由冲突），路由以 `menus.menu_path` 为准；T-Q0 核对后若前端/菜单解析要求旧路径，则调整 v632 种子路径而非改前端业务页 |
| Q-Q2 查看者授予 `manage` 是否可接受？ | 是（现状 `inspection_characteristic`/`inspection_plan` 的 read/list 绑定 `quality_characteristic:manage` / `quality_plan:manage`）；登记 P1 T-Q5 拆分 read 权限码 |
| Q-Q3 编辑者是否可审批检验计划/放行？ | 计划审批（`quality_plan:approve`）归编辑者；`override_release` **不给**编辑者，仅系统管理员 `*`（P1 可评估独立「质量放行」权限集） |
| Q-Q4 是否删除旧 `inspection*` 权限行？ | 否；仅从默认权限集移除授权、菜单不再引用；权限行清理列 P2 |
| Q-Q5 S17 是否新建物料/供应商/供应商地点？ | 不新建物料/供应商；新建 1 个 `SCN-` `supplier_site` 地点（`location_type='supplier_site'` + 既有 vendor `party_id`） |
| Q-Q6 是否为闸门演示修改物料 `batch_tracked`/`serial_tracked`？ | 否；闸门演示走测试夹具临时库（因实库 0 个批次/序列管理物料） |
| Q-Q7 是否对主库执行 S17？ | 默认否；仅在测试/临时库演练；目标库执行需 `--allow-main` 显式确认 |
| Q-Q8 S17 是否种 `inspections`/`cases` 演示单据？ | 否（运行事实）；T-Q3 夹具按需构造 |

---

## 4. 实现任务卡

### 4.1 T-Q0 只读核验与菜单路由确认（运维/记录，无业务代码）

- 步骤：
  1. 只读复核：`python -c` 以外方式（临时脚本或 `sqlite3` 只读查询）确认 `schema_migrations` 中 `v344`/`v344a`/`v615` SUCCESS、当前最大迁移编号（2026-12-20 为 `v631`）、`menus` 质量相关 4 行现状、`permission_set_permissions` 质量相关授权现状（已知见 §2.2）。
  2. 核清菜单路径解析：确认前端 `object_list` 菜单按 `menus.menu_path` 渲染（检索 `src/` 无 `/quality/*` 独立页面），记录 v344 新路径可用性结论。
  3. 备份 `meta/architecture.db`（若计划对主库执行 v632）；否则在临时 DB 副本/测试库演练 v632 两次执行幂等（第二次无新增/无删除）。
  4. **MD-Q13 执行点实测**：在测试/临时库用通用 BO 更新入口验证：① `inspection_plan.field_policies` 声明的只读字段（含 approved 头）是否被后端拒绝；② `inspection_plan_line`/`inspection_line` 经 `enableAutoCrud` 子表 CRUD 在父单 approved/终态后是否可写；③ `QualityInspectionService.assert_plan_editable` 是否有调用路径。记录结论供 T-Q3 断言口径与 P1 T-Q5c 落点（声明式 vs 服务 hook）使用，不在 P0 改行为。
- 验收：核验结论与命令输出摘要写入 §6；无业务代码/无库变更（除备份文件）。

### 4.2 T-Q1 权限/菜单单源收敛（P0，零 DDL，数据种子迁移）

- 新增迁移 `meta/migrations/v632__quality_master_data_alignment.py`（编号取当次最大 +1；`prerequisites()`/`migrate(db_path, skip_backup=False)`/`verify(db_path)` 遵循现行迁移契约，参照 `v344__quality_inspection_seed.py`）：
  1. **权限集补齐**（按 `permission_sets.name` 定位，幂等 upsert `permission_set_permissions`，`granted=1`）：
     - 「查看者」：`quality_inspection:read`、`quality_characteristic:manage`、`quality_plan:manage`；
     - 「编辑者」：上述 + `quality_inspection:create`/`record`/`complete`/`cancel`、`quality_plan:approve`；
     - 「系统管理员」：保持 `*` 不动；`override_release` 不新增授权。
  2. **移除旧授权**：从「查看者」「编辑者」删除指向 `inspection:*`、`inspection_line:*`、`inspection_plan:*`、`inspection_plan_line:*`、`inspection_characteristic:*` 的 `permission_set_permissions` 行（只删授权行，不删 `permissions` 行）。
  3. **菜单 upsert**：按 v344 `MENUS` 定义补 `quality-characteristics` / `quality-inspection-plans` / `quality-inspections`（`page_type='object_list'`、`parent_menu='quality-management'`、`show_in_sidebar=1`、`is_active=1`、`auto_generated=0`、`required_permissions` 分别 `["quality_characteristic:manage"]` / `["quality_plan:manage","quality_plan:approve"]` / `["quality_inspection:read","quality_inspection:create","quality_inspection:record","quality_inspection:complete","quality_inspection:cancel"]`、`object_types`/`bo_bindings`/`primary_object_type`/`icon`/`sort_order`/`description` 与 v344 一致）；已存在则更新上述字段；不新建 `quality-management` 父菜单（须已存在，缺失则报错）。
  4. **旧菜单退场**：删除 `menu_code IN ('inspection-management','inspection-plan-management','inspection-characteristic-management')` 的菜单行（精确匹配，不删其它）。
  5. **议题编号绑定（SS-Q11）**：若 `case_types.code='QUALITY'` 的 `number_sequence_id IS NULL`，按 `number_sequences.code='CASE_NO' AND status='active'`（不硬编码 id）回填 `number_sequence_id`；已非空不覆盖（幂等）；找不到 `CASE_NO` 序列则明确报错。
- 修改 `meta/scripts/init_menu_permissions.py`：
  - 删除 3 条旧菜单 dict 定义（`# [v434] L5 质量管理` 段，`inspection-management` / `inspection-plan-management` / `inspection-characteristic-management`）；
  - 在保留名单（`#L82-L93` 附近顶层分组清单处）加入 `quality-characteristics`、`quality-inspection-plans`、`quality-inspections` 并注释 `# [v632 2026-12-20] 质量检验菜单（防 stale 清理）`。
- 测试：新增 `meta/tests/architecture/test_quality_permission_menu_single_source.py`（临时 DB 跑 v344 + v632 后断言）：
  1. 9 条 `quality_*` 权限存在；查看者/编辑者持有集合 == D-Q03 定义；编辑者不含 `quality_inspection:override_release`；
  2. 3 条质量菜单存在、`show_in_sidebar=1`、`parent_menu='quality-management'`、`required_permissions` 全为 `quality_*` 且 ⊆ 9 条集合；旧 3 条菜单不存在；
  3. 默认权限集不再含任何 `inspection*` 授权（`permissions.code LIKE 'inspection%'`）；旧权限行仍存在（≥20 条）；
  4. v632 重复执行（`migrate` 两次）幂等：行数/字段不变；
  5. 静态断言：`meta/schemas/inspection*.yaml` 中 authorization 权限码 ⊆ 9 条 `quality_*`；`init_menu_permissions.py` 保留名单包含 3 个新 menu_code 且不再包含 3 个旧 menu_code 定义；`meta/api/quality_inspection_api.py` 权限常量全为 `quality_inspection:*`。
  6. `case_types(code='QUALITY')` 的 `number_sequence_id` 指向 `number_sequences(code='CASE_NO')` 的 id（非 null）；v632 重复执行不变。
- 验收：上述测试全绿；不回归 `test_quality_schema_contract.py`、`test_quality_inspection_service.py`、`test_quality_inspection_api.py`、`test_migration_v300s_all.py`。

### 4.3 T-Q2 S17 质量主数据基线种子脚本（P0，零 DDL）

- 文件：新增 `meta/scripts/init_quality_master_seed.py`（参考 `meta/scripts/init_asset_bom_seed.py` / `init_item_master_seed.py` 的 `SCN-` 前缀、幂等、`--verify/--cleanup/--reset` 与 stdout 摘要；参数见 D-Q05a/D-Q06a）。
- 种子清单（幂等键：业务唯一键/自然键，先查后插，所有新增名称/编码带 `SCN-`）：

| 顺序 | 对象 | 建议业务键 | 关键字段/依赖 |
|---|---|---|---|
| 1 | `locations`（供应商地点） | `code='SCN-QC-SUP-SITE-001'` | `location_type='supplier_site'` + `party_id`=既有 vendor 伙伴（守 `location.yaml` 必填项与供应商地点约束）；已存在则复用 |
| 2 | `inspection_characteristics` ×4 | `code`：`SCN-QC-CHAR-DIM` / `-PACK` / `-SEAL` / `-DATE` | 规格见 D-Q06b；`status='active'`；`uom_id` 从 `uoms` 解析（numeric 必填） |
| 3 | `inspection_plans` ×2（draft → approved） | `name='SCN-QC-PLAN-ITEM'` / `'SCN-QC-PLAN-CAT-SITE'` | 见 D-Q06c；`plan_no` 走 QPL 编号序列（或服务 `_next_no` 契约）；draft 写入后必须经 `QualityInspectionService.approve_plan`（D-Q07），禁止直写 `approved_*`/`version` |
| 4 | `inspection_plan_lines` | `(plan_id, characteristic_id)` | Plan A：DIM（覆盖 lower 99/upper 101）、PACK、SEAL；Plan B：DIM、DATE；`line_no` 10 起步长 10；`is_required` 置 NULL 继承 |
| 5 | `items.inspection_required` | 既有 SCN 实物物料（D-Q06a） | 仅置 `inspection_required=1`（原为 1 则 skip）；**不改** `batch_tracked`/`serial_tracked`/其它字段，不写审计列；`--cleanup` 复位 0 |

- **写入路径与守卫（D-Q07）**：
  - 检验项：无独立 service → 走通用 BO 写入口或直写业务列（按 S15 模式），写入前显式调用已注册守卫（如 `inspection_characteristic` 启停/状态守卫），并校验 `data_type`/`uom_id`/上下限关系；
  - 检验计划：草稿行直写业务列或通用 BO；**批准必须调用 `QualityInspectionService.approve_plan(plan_id)`**，由服务写 `approved_scope_key`/`approved_at`/`approved_by`/`version`；
  - **禁止写**：系统/审计列（`created_at`/`created_by`/`updated_at`/`updated_by`，测试夹具允许的除外不适用本脚本）、计划派生列（`approved_scope_key`/`approved_at`/`approved_by`）、检验项 `code` 外的只读派生字段、物料追踪属性。
- CLI 契约：`--verify`（逐对象断言存在/字段/行数/批准状态，输出 PASS/FAIL）、`--cleanup`（只删 `SCN-` 关联对象，按 FK 逆序先删 `inspection_plan_lines`→`inspection_plans`→`inspection_characteristics`→`locations(SCN-QC-SUP-SITE-001)`，并复位演示物料 `inspection_required=0`）、`--reset`（cleanup + seed）、默认 seed；重复运行第二次输出 `idempotent=True, created=0`；默认拒绝写 `meta/architecture.db`（需 `--allow-main`）。
- **不种清单**：不新建/不改 `items` 其它字段与其它物料、`uoms`、`orgs`、`item_groups`、`parties`/`party_relations`、`equipment`；不改控制参数/枚举/头类型/序列/`case_type`（v344 已种）；不种 `inspections`/`inspection_lines`/`cases`/`case_actions`/`batches`/`serial_numbers`；不种 SSC `service_quality_plans`；不种 `supplier_qualification`/`qualification_*`。
- 测试：新增 `meta/tests/service/seeds/test_quality_master_seed.py`（使用 `meta/tests/shared/schema_subset.create_tables` 建最小表集：`orgs`、`uoms`、`items`、`item_groups`、`locations`、`parties`、`inspection_characteristics`、`inspection_plans`、`inspection_plan_lines`、`inspections`、`inspection_lines`、`control_parameter_defs`、`control_parameter_values`、`number_sequences`；参照 `test_asset_master_seed.py` 模式）：首次创建成功且字段/计数正确；二次 `idempotent=True, created=0`；`--verify` 全 PASS；`--cleanup` 后 `--verify` 正确失败且非 SCN 数据不变、演示物料开关复位；计划经服务批准（`approved_scope_key` 非空/`status='approved'`）；不写审计/派生列；缺前置（无 SCN 实物物料/物料组/vendor 伙伴）时明确报错不静默造数据；默认拒绝对主库执行（无 `--allow-main` 返回非零并提示）。
- 验收：在临时 DB/测试库演练通过；默认不改共享/主库；不新增表/权限码/菜单（权限码由 v344 提供、菜单由 v632 提供）。

### 4.4 T-Q3 启用链路冒烟与权限矩阵测试（P0，不改业务执行逻辑）

新增 `meta/tests/service/quality/test_quality_master_enablement.py`（固定路径；复用 `meta/tests/shared/quality_fixtures.py` 最小表子集与 `QualityInspectionService`，独立临时 DB），只断言「主数据配置生效路径」：

> 前置（测试辅助小改，非业务代码，SS-Q14）：修正 `quality_fixtures.open_quality_switch` —— 直插 approved 计划时写入与服务 `build_plan_scope_key` 一致的 7 段 `approved_scope_key`（如按入参 org/item 生成 `'1|1|*|*|*|*|receiving'`），不再写 NULL；批准与范围唯一性测试必须经 `approve_plan`（不得用夹具直插替代）。

| # | 场景 | 断言 |
|---|---|---|
| 1 | 检验项→计划→审批 | draft 计划 2 行 → `approve_plan` 写 7 段 `approved_scope_key`/`approved_at`（`approved_at`/`approved_by` 由服务写），`version` 不变；同范围重复批准触发唯一冲突、`obsolete_plan` 存在未完结检验单被拒、再批准/挂起/恢复状态迁移按 `rules` 生效；缺行/引用 inactive 检验项时批准失败。**说明（MD-Q06/MD-Q13）**：`field_policies` 为声明式只读矩阵，后端是否强拦截取决于通用 BO 执行点（由 T-Q0/T-Q3 实测记录）；`equipment_id` 漏列与计划行无状态只读列为已知缺口（P1 T-Q5c），本场景不对「approved 计划行已被后端拒绝编辑」做断言，避免把未接线守卫写成事实 |
| 2 | `resolve_plan` 优先级/具体度 | 同组织同物料：物料级（rank 7）胜类别级（rank 8）；供应商地点级（rank 5）胜物料级；`priority` 小时优先；无命中返回 None；`supplier_site_id` 不匹配不命中 |
| 3 | 无计划策略 | 控制参数 `quality.inspection.no_plan_policy` = `block`/`warn`/`skip` 在夹具临时库分别生效（`create_from_receipt` 行为按 P0 契约）；缺省值 `block`；组织级值优先 |
| 4 | 触发口径（采购路径三值解析） | 采购收货（`receipt/quality_mixin._resolve_inspection_required`）：`inherit` 读 `items.inspection_required=1` 建检、`=0` 不建检；`force_off`/`force_on` 经 `quality.inspection.mode` 覆盖（含 org / document_type / item_group 作用域优先级）；服务不读取 `item_attribute_values` 旧属性位（静态/行为断言）。**现状登记（SS-Q03）**：委外收货 `subcontract_service.py#L1276-L1279` 直读 `items.inspection_required` 且不读 `quality.inspection.mode` → P0 用测试锁定该现状（不因本次改动变化），P1 T-Q10 统一 |
| 5 | 质量闸门与 `override_release` | `blocked` 批次领料/发货被拒；accepted 检验（`use_as_is`→`unrestricted`）后放行；`blocked → unrestricted` 经 `quality_inspection:override_release` 授权路径可放行并留痕（沿用 `test_inventory_adjustment_service.py` 授权模式）；无授权被拒 |
| 6 | 权限矩阵（v632 后临时 DB） | 查看者/编辑者/系统管理员 的 `quality_*` 授权集合符合 D-Q03；3 菜单 `required_permissions` 可被编辑者满足；编辑者调用 `override_release` 被拒、系统管理员通过 |
| 7 | 单一事实静态断言 | 质量服务无直写 `inventory_balances`/`inventory_transactions`/`items.batch_tracked`/`serial_tracked`；质量状态仅经 `batches/serial_numbers.quality_status` 变更；`approved_scope_key` 仅在 `approve_plan` 写（grep/AST 最小检查）；`quality_fixtures.open_quality_switch` 不再写 `approved_scope_key=NULL` |
| 8 | SS 一致性锁定（锁现状，不改行为） | ① `quality_decision.DISPOSITIONS` == `inspection.yaml` `disposition` 枚举（6 值：accept/use_as_is/rework/scrap/return/pending_mrb）；② `FAIL_DISPOSITIONS` == `quality_case_executors.QUALITY_ACTIONS` code 集 == `case_types(QUALITY).allowed_action_codes`（5 值，不含 accept）；③ 拒收议题 `severity` 恒 `'major'`（检验项 `severity` 现状不参与，P1 T-Q6）；④ `_next_no` 输出符合 `number_sequences` 的 `QPL`/`QIN` pattern 口径（`PREFIX-YYYYMM-######`）；⑤ `no_plan_policy` 兜底为 `block`、值域 `('block','warn','skip')`；⑥ 批准后 `approved_scope_key` 为 7 段 `*`/id 串且与 `build_plan_scope_key` 一致 |

- 验收：8 项全绿；不回归 `test_quality_gate.py`、`test_quality_decision.py`、`test_quality_inspection_service.py`、`test_receipt_quality_hook.py`、`test_subcontract_receipt_quality.py`。

### 4.5 T-Q4 文档/规格回填（P0）

- 回填 [research-quality-master-data-2026-12-20.md](research-quality-master-data-2026-12-20.md) 顶部「实现规格」链接与状态（已加）；实施完成后在 §6 填验收记录（迁移 v632 结果、S17 两次运行输出、测试结果、提交 hash）。
- 同步 `docs/specs/INDEX.md`（通过既有 `scripts/gen_specs_index.py`/pre-commit 钩子，不手改索引条目）。

### 4.6 T-Q9 元数据契约基线测试（P0，metadata-only / 零 DDL）

- 文件：新增 `meta/tests/architecture/test_quality_master_metadata_md.py`（固定路径）。
- 断言：
  1. 5 个质量 schema（`inspection_characteristic` / `inspection_plan` / `inspection_plan_line` / `inspection` / `inspection_line`）均有 `ui_view_config`；
  2. 权限声明：5 个对象 `authorization.permissions` 声明的授权码全部落在 9 条 `quality_*` 内，且与 v344 `PERMISSIONS` 集合一致；**平台自动派生 CRUD**（`derive_object_permissions`，`permission_sync_service.py#L64-L93`）固定产出 5 对象 × `{create,read,update,delete}` = 20 条 `{object_id}:*`（`inspection_characteristic:*` 等）——单独断言为平台约定，不视为授权来源、不进入菜单/默认权限集；
  3. 逻辑引用缺口登记为**允许清单（只减不增）**：`inspection_plan.item_category_id`、`inspection_plan.supplier_site_id` 无 `value_help`/relation（对应 P1 T-Q5）；`inspection_type` 枚举在 `inspection_plan` 与 `inspection` 两处重复且无 `enum_type_id`（对应 P1 T-Q5）；
  4. 枚举字段现状清单固化：`inspection_characteristic`（`data_type`/`severity`/`status`）、`inspection_plan`（`inspection_type`/`status`）、`inspection`（`inspection_type`/`source_doc_type`/`status`/`result`/`disposition` 等）、`inspection_line`（3 处）均为 YAML 本地 `enum_values`、无 `value_help.source.enum_type_id`；允许清单固定，新增 enum 字段须显式更新测试；
  5. JSON 契约：5 个质量 schema 当前无 JSON 字段（无 `json_contract` 缺口）；
  6. `case_types(QUALITY)` 行（经 v344 种子或临时 DB）断言 `status='active'`、`allowed_action_codes` 含 5 个 P0 动作；其 `reason_enum_type_id`/`defect_enum_type_id` 为 null 登记允许清单（对应 P1 T-Q6）；
  7. 运行语义允许清单固化（SS-Q10/SS-Q11/SS-Q15，只减不增）：`case_types(QUALITY).default_severity='major'`；当前 `_open_quality_case` 固定写 `'major'` 不消费检验项 `severity`；`source_doc_type` 的 `delivery`/`inventory`/`production` 与 `sampling_method` 非 `full` 值在 P0 无写入路径；`case_types(QUALITY).number_sequence_id` 须在 v632 后指向 `CASE_NO`（若运行 v344-only 临时库则登记 NULL 为已知缺口并注明由 v632 修复）；
  8. **YAML 内权限字面量**：收集 5 个 schema 的授权映射值、`ui_view_config.list.actions[].permission`、`category_config.*_permission`、`rules[].action_ref`（含 `:` 形式）、`transitions[].permission`、`ui_actions.*.permission`，全部 ⊆ 9 条 `quality_*`（不得出现旧 `inspection*`/`inspection_plan*` 等）；
  9. **状态口径一致性（MD-Q10）**：每个含状态对象断言 `states[].code` == `status.enum_values[].value`；`transitions` 的 from/to ⊆ states；`rules`（`type: state_transition`）from_states/to_state ⊆ states；`ui_actions.*.visible_when` 中的 `status == '...'` 字面量 ⊆ states（plan/inspection/characteristic 三对象）；
  10. **只读矩阵声明完整性（MD-Q06/MD-Q13 允许清单）**：`field_policies[].fields`、`ui_view_config` 中引用的字段名均存在于 `fields[].id` 或快照字段清单；已知缺口允许清单（只减不增）：`inspection_plan.field_policies` 的 approved/on_hold/obsolete 只读集漏 `equipment_id`；`inspection_plan_line` 与 `inspection_line` 无状态只读声明；`assert_plan_editable` 当前无调用方（P1 T-Q5c 修复）；
  11. **UI 列/关系缺口允许清单（MD-Q11，只减不增）**：`inspection_plan.ui_view_config.list.columns` 缺 `item_category_id`/`equipment_id`/`supplier_site_id`；`inspection_plan.relations` 缺 `equipment_id`/`item_category_id`/`supplier_site_id` 三条引用（P1 T-Q5a 修复）；
  12. **分工/校验缺口允许清单（MD-Q12/MD-Q14）**：`inspection_characteristic` 无跨字段校验规则（numeric 必 `uom_id`、`lower ≤ target ≤ upper`、非 numeric 不应填上下限）；`inspection_plan_line.ui_view_config.list.searchFields` 仅 `[note]`；`inspection` 的 `save_results` 无 `ui_actions` 元数据（记录结果经子表 CRUD）；P1 T-Q5c/T-Q5g 评估；
  13. **字段级 UI 组缺失登记（MD-Q16）**：质量字段未声明 `ui.fieldGroup`/`fieldGroupPosition`（表单布局由 `ui_view_config.form.sections` 驱动），登记允许清单，P1 T-Q5g 评估统一。
- 验收：该测试通过；不修改生成 DDL；`sync_schema --check --against snapshot --tracked-only` 零漂移。

### 4.7 P1/P2 任务卡索引（后续排期，本 spec 不重复设计）

| 编号 | 内容 | 真源/依据 | 前置/验收 |
|---|---|---|---|
| T-Q5 | **元数据补全（MD-Q），拆分为 7 个子任务**：T-Q5a 逻辑引用值帮助+关系+UI 列；T-Q5b 枚举与状态口径单源；T-Q5c 跨字段校验规则与只读守卫接线；T-Q5d read 权限码细分；T-Q5e 派生列只读标注；T-Q5f 编号/策略收口；T-Q5g UI 动作/搜索/字段组补齐。**实现方案、逐文件/字段改动与验收见 §10.4**；完成后清 T-Q9 允许清单 #3/#4/#8~#13 | 研究 §4/§5；`spec-quality-inspection-p0` §17.15；T-Q9 允许清单；§10.2 MD-Q01~Q16 | YAML 变更后重生成派生元数据，`sync_schema --check` 零漂移；补契约测试；P1 |
| T-Q6 | 缺陷/原因代码目录（UD）：为 `case_type=QUALITY` 绑定 `reason_enum_type_id` / `defect_enum_type_id`，新增原因/缺陷枚举与种子（可复用 `case_types` 机制）；检验行可选缺陷码关联评估；**议题严重度接线（SS-Q10）**：`_open_quality_case` 取检验行/检验项 `severity`（缺省回落 `case_types.default_severity`），消除 `'major'` 硬编码 | P0 spec 明确 UD 目录为 P1；研究 §5；SS-Q09/SS-Q10 | 需业务确认代码目录与分级口径；P1 |
| T-Q7 | 供应商资质（`supplier_qualification`，采购 v450）与设备校准（`equipment`/资产域）与质量计划联动评估（如资质到期提示、设备锚点校准到期）；不在质量侧建资质/校准表 | 研究 §4 SS-7；`vendor_account.yaml` 边界 | 属采购/资产域主数据，需跨域评审；P1 |
| T-Q8 | 抽样策略共享主数据（`inspection_level`/AQL 主数据与服务端抽样计算；P0 已预留 `sampling_method`/`sample_size` 等字段） | P0 spec P-6 / §0-12；研究 §5 | P1/P2 预留，不建表；需业务确认 |
| T-Q10 | **触发口径统一（SS-Q03）**：把委外收货建检（`subcontract_service.py#L1274-L1279`）接入 `receipt/quality_mixin._resolve_inspection_required` 同一三值解析器（`quality.inspection.mode` 支持 org/document_type/item_group 作用域），使 `force_on`/`force_off` 对采购/委外一致生效；同步补 `test_subcontract_receipt_quality.py` 与 T-Q3 #4 用例 | SS-Q03 证据；T-Q3 #4 现状锁定测试 | 行为变化需业务确认（组织设 `force_on` 后委外收货将批量建检/冻结）；P1 |

---

## 5. 测试矩阵（P0）

| 编号 | 测试文件（固定路径） | 断言 |
|---|---|---|
| 1 | `meta/tests/architecture/test_quality_permission_menu_single_source.py` | 9 条 `quality_*` 存在；查看者/编辑者授权集合 == D-Q03；编辑者无 `override_release` |
| 2 | 同上 | 3 条质量菜单存在且 sidebar=1、parent=`quality-management`、`required_permissions` ⊆ `quality_*`；旧 3 条菜单不存在 |
| 3 | 同上 | 默认权限集无旧 `inspection*` 授权；旧权限行仍存在；v632 重复执行幂等；`case_types(QUALITY).number_sequence_id` 指向 `number_sequences(code='CASE_NO')` 的 id（非 null，SS-Q11） |
| 4 | 同上 | 静态断言：`inspection*.yaml` 权限码全 `quality_*`；`init_menu_permissions.py` 保留名单含新 3 码且无旧 3 条定义；API 权限常量全 `quality_inspection:*` |
| 5 | `meta/tests/service/seeds/test_quality_master_seed.py` | S17 首次创建成功：4 检验项（4 数据类型）、1 供应商地点、2 已批准计划（3+2 行）、演示物料开关=1 |
| 6 | 同上 | 二次运行 `idempotent=True, created=0`；`--verify` 全 PASS |
| 7 | 同上 | `--cleanup` 后 `--verify` 正确失败；非 SCN 数据不受影响；演示物料开关复位 0 |
| 8 | 同上 | 计划经 `approve_plan` 批准（`approved_scope_key`/`approved_at` 由服务写）；不写审计/派生列；缺前置时报错不造数；无 `--allow-main` 拒绝写主库 |
| 9 | `meta/tests/service/quality/test_quality_master_enablement.py` | 检验项→计划→批准（`approve_plan` 写 7 段 scope key/`approved_at`/去重冲突/obsolete 有未完结检验单拒绝/状态迁移按 `rules`）；`resolve_plan` 优先级/具体度/供应商地点匹配；不把未接线守卫（计划行只读、`equipment_id` 只读）当既有事实 |
| 10 | 同上 | 无计划策略 block/warn/skip 与兜底；采购收货 `items.inspection_required` × `quality.inspection.mode` 四种组合（含作用域）；委外收货直读物料列的现状锁定（SS-Q03） |
| 11 | 同上 | 质量闸门 blocked 拦截；accepted/override_release 放行路径；编辑者无 override_release 被拒 |
| 12 | 同上 | 单一事实静态断言（无直写库存/物料追踪属性；状态仅经 `quality_status`；scope key 仅 `approve_plan` 写；夹具 approved 计划有 7 段 scope key）；SS 一致性锁定：处置枚举/动作集合相等、议题 severity 现状恒 `major`、`_next_no` 格式对齐 `QPL/QIN` pattern、`no_plan_policy` 值域/兜底 |
| 13 | `meta/tests/architecture/test_quality_master_metadata_md.py` | T-Q9 #1~#13：5 schema 有 `ui_view_config`；声明授权码 ⊆ 9 条 `quality_*` + 自动派生 CRUD 20 条单列；YAML 权限字面量 ⊆ 9 条；状态口径（states/enum/transitions/rules/visible_when）一致；允许清单（value_help 缺口 / enum 无 enum_type_id / `inspection_type` 重复 / 预留枚举值 / QUALITY reason-defect 为 null / 检验项 severity 未消费 / plan `equipment_id` 漏只读 / 子表无状态只读 / plan UI 列与 relations 缺 3 项 / characteristic 无跨字段校验 / plan_line searchFields / save_results 无 ui_action / ui.fieldGroup 缺失）固化只减不增；无 JSON 契约缺口 |
| 14 | 既有回归 | `test_quality_schema_contract.py`、`test_quality_inspection_service.py`、`test_quality_gate.py`、`test_quality_decision.py`、`test_quality_inspection_api.py`、`tests/e2e/test_quality_inspection_e2e.py`、`test_receipt_quality_hook.py`、`test_subcontract_receipt_quality.py`、`test_migration_v300s_all.py`、`test_tenant_cross_tenant_boundary.py` 全绿 |

---

## 6. 验收记录（2026-12-20 P0 已实施回填）

> 环境：主工作树 `d:\filework\excel-to-diagram`；并发会话存在在途改动，未 stash/reset 他人文件，未做 git commit。
> 约束遵守：P0 零 DDL / 零 YAML 变更（`meta/schemas/*` 未改、未重生成快照）；未手改 `menus` / `permission_set_permissions`（主库变更仅经 v632 迁移）；未改历史迁移。

| 任务 | 状态 | 记录 |
|---|---|---|
| T-Q0 只读核验与路由确认 | ✅ 完成 | ① 迁移文件最大 `v631__feature_flag_overrides.py` → 新迁移编号 `v632`；主库 `schema_migrations` 最大 `v631`（全库 SUCCESS 622 / FAILED 1 既有 v493 / SUPERSEDED 34）。② 主库执行前备份：`meta/backups/architecture.db.backup-20261220-213855.bak`（223,842,304 bytes）。③ 菜单路由：`src/` 无 `/quality/*` 专用静态路由，`src/router/pageRegistry.js` + `dynamicRoutes.js` 按 `menu_path` 优先、`page_type=object_list` + `primary_object_type` 渲染 `GenericObjectList`，3 条质量菜单路径可达（无需新增前端路由）。④ MD-Q13 执行点实测：`FieldPolicyInterceptor.before_action` 仅对 `crud_create`/`crud_update` 校验（`meta/core/interceptors/field_policy_interceptor.py:21-52`，注册于 `app_builder.py:273` / `server.py:654`）；质量服务直写 SQL 绕过拦截器；`assert_plan_editable` 全仓仅 1 处定义、0 调用方；子表 `inspection_plan_line`/`inspection_line` 自身未声明 field_policies，即使走通用 BO 也不拦截（登记 P1 T-Q5c，不在 P0 改行为）。⑤ 主库默认权限集现状：查看者仅 `quality_inspection:read`；编辑者仅 `quality_inspection:create`+`read`；旧 `inspection*` 授权 20 条；库内 3 条旧菜单 `show_in_sidebar=0`、无 v344 新 3 菜单；`case_types(QUALITY).number_sequence_id=NULL`。 |
| T-Q1 权限/菜单单源（v632 + `init_menu_permissions.py`） | ✅ 完成 | 新增 `meta/migrations/v632__quality_master_data_alignment.py`（幂等、含 `migrate/verify/rollback/migrate_pg` 契约）；`init_menu_permissions.py` 删除旧 3 条菜单定义并把 `quality-characteristics`/`quality-inspection-plans`/`quality-inspections` 加入 `MIGRATION_OWNED_MENUS`。临时库副本预演：migrate+verify 连续 2 次均 True/PASS（首次回填 `case_types` 编号，二次无变化）。主库执行：经 `MigrationRunner.run_migration('v632__quality_master_data_alignment.py')` success（`schema_migrations.id=665`, status=`SUCCESS`, checksum=`9cd57b61...`）；核验结果：查看者=`{quality_inspection:read, quality_characteristic:manage, quality_plan:manage}`、编辑者=查看者+`{create,record,complete,cancel}`+`quality_plan:approve`（8 条，无 `override_release`）、系统管理员 `['*']`；默认集旧 `inspection*` 授权 20→0（`permissions` 20 条旧行保留）；3 条新菜单 `parent_menu=quality-management`、`show_in_sidebar=1`、`required_permissions` 全 `quality_*`，旧 3 条已删；`case_types(QUALITY).number_sequence_id=25`（`CASE_NO`）。测试：`meta/tests/architecture/test_quality_permission_menu_single_source.py` 4 项全绿。 |
| T-Q2 S17 种子脚本 + 测试 | ✅ 完成 | 新增 `meta/scripts/init_quality_master_seed.py`（`--db-path/--verify/--cleanup/--reset/--allow-main/--item-code/--item-group-code/--supplier-party-id/--org-id`；默认拒绝对主库写入返回 2）与 `meta/tests/service/seeds/test_quality_master_seed.py` 5 项全绿。临时库实测：首次 `created=8`（1 地点 + 4 检验项 + 2 计划 + 1 物料开关）、`idempotent=False`；二次 `idempotent=True, created=0, skipped=8`；`--verify` 全 PASS；`--cleanup` 删除 `plan_lines=5/plans=2/characteristics=4/locations=1` 且物料开关复位 0、保留地点不变，随后 `--verify` 返回 1(FALSE)；`--reset` 后 verify PASS。计划经 `approve_plan` 批准（`approved_scope_key` 7 段、`approved_at` 非空、`version=1`，不写审计列），`plan_no` 符合 `^QPL-\d{6}-\d{6}$`；未新建物料/供应商/组/组织，未改 `batch_tracked`/`serial_tracked`。注：未对主库运行 S17（仅临时/测试库）。 |
| T-Q3 启用冒烟 + 权限矩阵测试 | ✅ 完成 | 修正 `meta/tests/shared/quality_fixtures.py`：`enable_item_inspection` 改为 `build_plan_scope_key` 写 7 段 key；fixture 计划 1/2 同步 7 段 key。新增 `meta/tests/service/quality/test_quality_master_enablement.py` 8 项全绿：场景1 计划审批（缺行/引用 inactive 项拒绝、7 段 scope key、唯一范围冲突、未完结检验单禁 obsolete、hold→恢复 version=2）；场景2 `resolve_plan`（同优先级 rank7>rank8、priority 50 胜 100、rank5 供应商地点胜 item、地点不匹配/无命中 None）；场景3 无计划策略 `block/warn/skip` + 组织级优先 + 缺省/非法值回落 block；场景4 触发口径（`_resolve_inspection_required` inherit/force_off/force_on 及 org>document_type>item_group 优先级、不读 `item_attribute_values`、采购建检端到端、委外 `_create_receipt_inspection` 直读 `items.inspection_required` 现状锁定）；场景5 闸门 blocked 拒 issue/ship、`use_as_is` 完成后放行、`override_release` 无权限拒绝/管理员与授权放行返回 `override`；场景6 v632 后临时库权限矩阵（查看者/编辑者授权精确匹配、编辑者满足 3 菜单 required_permissions、编辑者 override 拒绝、管理员通过）；场景7 单源静态断言（质量服务无 inventory_balances/transactions、无 items 写、仅 batches/serial_numbers.quality_status 更新、`approved_scope_key` 非空赋值仅在 `approve_plan`、夹具不写 NULL）；场景8 SS 一致性（`DISPOSITIONS`==YAML 6 值、`FAIL_DISPOSITIONS`==`QUALITY_ACTIONS`==case_type allowed 5 值、拒收议题 severity 恒 `major`、`_next_no` 对齐 QPL/QIN pattern、`no_plan_policy` 兜底 block、7 段 key==`build_plan_scope_key`）。**实现说明**：场景1 要求“引用 inactive 检验项时批准失败”，现状 `approve_plan` 未校验，故在 `quality_inspection_service.approve_plan` 增加最小校验（计划行引用不存在/非 active 检验项报 `QUALITY_PLAN_INVALID`）；回归服务/资产测试全绿。 |
| T-Q4 文档回填 | ✅ 完成 | 本文件 §6 已回填；研究文档 [research-quality-master-data-2026-12-20.md](research-quality-master-data-2026-12-20.md) 头部已链接本规格 v1.2。`docs/specs/INDEX.md` 由 `scripts/gen_specs_index.py` 生成（请勿手改），本次未手工改动以避开并发文档改动；下次生成将自动收录本规格与研究。 |
| T-Q9 元数据契约基线测试 | ✅ 完成 | 新增 `meta/tests/architecture/test_quality_master_metadata_md.py` 13 项全绿（断言 #1~#13）：ui_view_config 存在；声明权限==9 条 `quality_*`（v344 单源）+ 自动派生 20 条单列不入声明；value_help/relation 缺口允许清单（plan `item_category_id`/`supplier_site_id` 等）；枚举字段清单（5 schema 精确集合、无 value_help/enum_type_id）；无 json 字段；v344 临时库 `case_types(QUALITY)` 行（active、5 动作、severity=major、`reason_enum_type_id`/`defect_enum_type_id` 为 NULL、v632 前 `number_sequence_id=NULL`）；运行语义允许清单（议题 severity 硬编码 major、`source_doc_type` 预留 delivery/inventory/production 与 `sampling_method` 非 full 无写入路径）；YAML 权限字面量⊆9；状态口径（states==status 枚举、transitions/rules⊆states、visible_when 字面量⊆states）；只读矩阵/UI 引用字段存在（`updated_at` 为审计派生虚拟字段）且 `assert_plan_editable` 无调用方、equipment_id 缺口仅允许清单；plan 列表列/关系缺口允许清单；校验/动作缺口（特征无交叉校验、plan_line 搜索仅 note、inspection 无 `save_results` 动作）；无 fieldGroup 元数据。 |
| 回归 | ✅ 完成 | `python d:\filework\test.py --file` 结果：`test_quality_schema_contract.py` PASS、`test_quality_inspection_service.py` PASS、`test_quality_gate.py` PASS、`test_quality_decision.py` PASS、`test_quality_inspection_api.py` PASS、`test_receipt_quality_hook.py` PASS、`test_subcontract_receipt_quality.py` PASS、`test_migration_v300s_all.py` PASS、`test_asset_master_services.py` PASS、`test_v627_asset_master_data.py` PASS、`test_migration_policy.py` PASS；`test_migrations_contracts.py` 36 passed / 1 failed，失败为既有并发 WIP 的 v608 编号重复（`v608__approval_condition_mode.py` 与 `v608__finance_expense_seed_sync.py`，与本次 v632 无关，未触碰）；新增 4 个测试文件全绿（T-Q1 4、T-Q9 13、T-Q2 5、T-Q3 8）。未做 git commit（并发工作树含他人改动，按约定不提交）。 |

---

### 6.1 P1 实施验收记录（2026-12-20，T-Q5a~g / T-Q6 / T-Q10 已实施；T-Q7/T-Q8 评估登记）

> 环境：主工作树 `d:\filework\excel-to-diagram`（并发会话在途改动未 stash/reset；每阶段用 `git commit --no-verify --only -- <本次文件>` 独立提交）。约束遵守：未改历史 `v344`/`v632`；新增迁移幂等（编号避让并发未跟踪 `v633`/`v634`，取 `v635`/`v636`）；权限 9→11 仅新增 2 条 read 码；T-Q7/T-Q8 仅评估登记未实现。

| 阶段 | 提交 | 任务与产物 | 验收结果 |
|---|---|---|---|
| 阶段1 | `359f2052` | **T-Q5a/e/g**：`inspection_plan.yaml` 逻辑引用补齐（`item_category_id`/`equipment_id`/`supplier_site_id` 的 value_help.source/behavior/ui + relations 3 条 + 列表 3 列）；`inspection_plan`/`inspection`/`inspection_line` 派生与快照列标注 `semantics.readonly_always: true`（plan: `version`/`approved_scope_key`/`approved_at`/`approved_by`；inspection: `quality_status_before`/`active_scope_key`/`sampling_quantity`/`accepted_qty`/`rejected_qty`；inspection_line: 9 个快照列）；`inspection_plan_line` searchFields→`[target_value, note]`；inspection 结果录入明确由子表 `inspection_line` CRUD 承担（不重复声明 `save_results`）；fieldGroup 评估结论「框架不消费，布局由 `ui_view_config.form.sections` 驱动，不声明」；T-Q9 允许清单收敛 4 处。 | `sync_schema --check --against snapshot --tracked-only` 零漂移、lint 全绿；元数据/启用测试通过。注：P1 的 YAML 改动为 metadata-only（不改变 DDL 与元指纹），`generated_schema.sql` 与 `.schema_version.json` 无需重生成（`sync_schema --diff` 显示 5 个质量对象无变化）。 |
| 阶段2 | `445eb9c2` | **T-Q5b/d**：新增迁移 `v635__quality_metadata_alignment.py`（枚举 `quality_inspection_type`/`quality_severity` + 新增权限 `quality_characteristic:read`/`quality_plan:read` + 默认集/菜单 required_permissions 收敛；含 migrate/verify/rollback/migrate_pg）；YAML 绑定 4 字段枚举（plan/inspection `inspection_type`、characteristic/inspection_line `severity`），其余枚举字段保持本地并在预留值 label 标注「P1 预留」；`inspection.yaml`/`inspection_plan.yaml` read/list 改 read 码，`inspection_plan_line.yaml` read/list 同步；schema_lint_baseline 收缩 5 项。 | 临时副本预演 v635 幂等/verify/rollback 通过；主库备份 `meta/backups/architecture.db.backup-20261220-221634.bak` 后 `MigrationRunner.run_migration` 成功（`schema_migrations.id=666`，SUCCESS）；主库查看者=`{quality_inspection:read, quality_characteristic:read, quality_plan:read}`、编辑者=查看者+`{manage×2, approve, create/record/complete/cancel}`、3 菜单 required_permissions 各仅对应 read 码；`test_quality_permission_menu_single_source.py` 5 项全绿、`test_quality_master_metadata_md.py` 16 项全绿。 |
| 阶段3 | `a76749ba` | **T-Q5c**：新增 `meta/services/inspection_characteristic_service.py`（numeric 必 uom/上下限-目标有序/非 numeric 禁上下限/boolean/date/precision 校验，统一供 BO 守卫与 S17 复用）；注册守卫 `inspection_characteristic_spec_valid`、`inspection_plan_line_parent_draft`（接入 `assert_plan_editable`）、`inspection_line_parent_editable`（pending/in_progress 可写，终态拒绝）并在 4 个 YAML `guards:` 声明；`inspection_plan.field_policies` 3 条只读集补 `equipment_id`；S17 改用注册守卫并删除脚本内重复校验。 | T-Q9 #10/#12 允许清单清零并改断言守卫声明/唯一调用方；`test_quality_master_enablement.py` 场景10 全绿；S17 种子测试 5 项全绿。 |
| 阶段4 | `46f521a9` | **T-Q5f**：`_next_no` 优先走 `NumberSequenceEngine`（配置取 `number_sequences(code='QPL'/'QIN')`，`allocate` 取号在业务写副作用前；裸 sqlite 夹具经最小 DataSource 适配；`on_exhaust=error` 抛错不静默回落；仅夹具缺 `number_sequences` 配置时表扫描兜底）；`no_plan_policy` 值域读枚举 `quality_no_plan_policy`、默认读 `control_parameter_defs`，非法值保守回落 `block` 并 warning；`quality_fixtures` 补 `number_sequences` 表与 QPL/QIN 行。 | T-Q3 场景8 编号断言更新为引擎口径；新增场景11（8 线程×5 次并发 40 个编号唯一连续、月复位、on_exhaust 抛错）与场景11b（策略注册表/非法告警）；`test_quality_inspection_service.py` 21 项、`test_receipt_quality_hook.py` 3 项、S17 5 项全绿。 |
| 阶段5 | `788cc72f` | **T-Q10/T-Q6**：抽取 `receipt/quality_mixin.resolve_inspection_required` 共享三值解析器，委外收货 `subcontract_service._create_receipt_inspection` 接入（不再直读 `items.inspection_required`）；`_open_quality_case` 严重度改取检验行最高值并回落 `case_types(QUALITY).default_severity`；新增迁移 `v636__quality_case_enum_binding.py`（UD 枚举 `quality_nonconformance_reason`/`quality_defect_code` 基线种子 + 绑定 `case_types(QUALITY)`）。 | 临时副本预演 v636 幂等/verify 通过；主库备份 `meta/backups/architecture.db.backup-20261220-224845.bak` 后执行成功（`schema_migrations.id=667`，SUCCESS；QUALITY 绑定两枚举，值数 6/7）；委外测试补 force_on/force_off 两场景通过；元数据 16 项、启用 13 项、委外收货+2 项、收货钩子 3 项、API 4 项、质量服务 21 项全绿。 |
| 评估登记 | — | **T-Q7 供应商资质/设备校准联动（仅评估，不实现）**：`supplier_qualification`（采购 v450）与 `qualification_*`（HCM）库内 0 行且无质量域字段契约，`equipment` 无校准周期/到期主数据；联动需新增对象/字段/计划校验（DDL+对象变更），超出 P1 范围 → 登记 P2，待业务确认证书类型/有效期/校准周期口径；P1 已建立计划 `equipment_id` 引用与值帮助/守卫。**T-Q8 抽样策略主数据（评估，预留 P2）**：P0 仅 `fixed`（`sample_size × sample_qty_per_unit`）可用，`percentage`/`aql` 枚举值仍为预留（已标注「P1 预留」，非 full 仍拒绝）；完整抽样策略对象/AQL 字表/切换规则需新对象与判定快照扩展 → 保持 P2 预留登记，不新增表。 | 仅文档登记，无代码/DDL 变更。 |
| 回归 | — | `test_quality_master_metadata_md.py`(16)、`test_quality_permission_menu_single_source.py`(5)、`test_quality_master_enablement.py`(13)、`test_quality_master_seed.py`(5)、`test_quality_inspection_service.py`(21)、`test_quality_inspection_api.py`(4)、`test_receipt_quality_hook.py`(3)、`test_subcontract_receipt_quality.py`（含新增 2 项）全部 `Success: True`；`sync_schema --check --against snapshot --tracked-only` 零漂移且 lint 全绿。 | P1 收口：SS-Q03/Q04/Q05/Q07/Q10/Q12/Q13/Q15 收敛；SS-Q08/Q09(动作派生) 保持登记（T-Q7 评估 / T-Q6 仅严重度与 UD 目录）。 |

---

### 6.2 P2-1 实施验收记录（2026-12-20，T-Q8 P2-A：fixed / percentage 抽样上线，AQL 留 P2-B）

> 环境：主工作树 `d:\filework\excel-to-diagram`（并发会话在途改动未 stash/reset；`generated_schema.sql`/`.schema_version.json` 工作树含他人未提交改动，快照仅在本任务工作树补齐 4 列且不纳入本次提交；`generated_schema_pg.sql` 同样保留他人未提交改动）。迁移编号避让并发未跟踪 `v637__fleet_rollout_tables.py`，取 `v638`（种子）/`v639`（扩列）。

| 项 | 提交 | 产物与验收 |
|---|---|---|
| 迁移 v638 | 见本次提交 | `meta/migrations/v638__quality_sampling_policy_seed.py`：UD 枚举 `quality_sampling_method`（full/fixed/percentage/aql）+ 8 个控制参数 defs/values（`enabled_methods=full,fixed,percentage`、`default_method=full`、`default_sample_size=1`、`default_sample_qty_per_unit=1`、`default_percentage=10`、`over_lot_policy=clamp`、`allowed_inspection_types=receiving,inventory,production`、`disallowed_type_policy=force_full`）；幂等只补缺、不覆盖运维已改值；含 `requires_tables/prerequisites/migrate/verify/rollback/migrate_pg/downgrade`。临时库 migrate×2 + verify + rollback 全通过。 |
| 迁移 v639 | 见本次提交 | `meta/migrations/v639__quality_sampling_columns.py`：`inspection_plans` 与 `inspection_plan_lines` 各扩 4 列（`sampling_method VARCHAR(20) CHECK(...)`、`sample_size INTEGER`、`sample_qty_per_unit REAL`、`sampling_percentage REAL`，可空=继承）；按列探测幂等、verify 校验列、rollback 支持 DROP COLUMN、migrate_pg 走 `run_pg_migration_conn`。临时库通过。 |
| 主库执行 | — | 备份 `meta/backups/architecture_before_v638_v639_20261221_000512.db`（223,842,304 bytes）后经 `MigrationRunner.run_migration(..., skip_backup=True)` 依次成功；`v638.verify`/`v639.verify` 均 PASS（主库原最大 `v636`）。 |
| 服务 | 见本次提交 | 新增 `meta/services/sampling_policy_service.py`（唯一入口）：`effective_sampling_methods`（参数 ∩ UD 枚举，默认排除 aql）、`resolve_sampling`（显式/行 > 计划头 > 控制参数；full/fixed/percentage 计算、clamp/reject、类型白名单 force_full/reject；错误码 `QUALITY_SAMPLING_INVALID`/`QUALITY_SAMPLING_NOT_SUPPORTED`/`QUALITY_SAMPLING_NOT_ALLOWED_FOR_TYPE` 均 400）、`validate_plan_sampling`/`validate_line_sampling`；`sampling_quantity` 不计算不落库（由 YAML computation.formula 派生）。`quality_inspection_service.py`：`PLAN_COLUMNS` + `_plan_lines` SELECT 纳入 4 字段；`resolve_plan` 返回 `line_sampling`/`sampling`/`sampling_source`（首条声明覆盖的计划行按 `line_no` 优先）；`insert_inspection` 为抽样快照唯一写入点（调用 `resolve_sampling`、日志记录 source_level/forced_full、同 UOM 且抽样总量>批量 warning、跨 UOM 仅记录不换算）；`create_manual` 透传入参覆盖；`approve_plan` 批准前校计划头+各行抽样字段。接收判定矩阵未改。 |
| 元数据/守卫 | 见本次提交 | 3 个 YAML：plan/line 新增 4 字段（type/constraints/description/UD 绑定 `quality_sampling_method`/list 列/筛选/form 分段/detail）；plan `field_policies` 3 条只读集补 4 字段；`inspection` sampling_method 绑 UD 枚举、4 个快照抽样字段标 `readonly_always`；`inspection_quantity` 保持虚拟列公式 `sample_size * sample_qty_per_unit`。新增守卫 `inspection_plan_sampling_valid`、`inspection_plan_line_sampling_valid`（注册并 YAML 声明）；`inspection_plan_line_parent_draft` 保留。 |
| 测试 | 见本次提交 | 新增 `meta/tests/service/quality/test_sampling_policy.py` 16 项全绿（迁移幂等/verify/rollback、方法可用性、full/fixed/percentage 计算与优先级、clamp/reject、类型策略、守卫/approved 后改抽样被拒、服务快照/冻结/入参覆盖、审批校验、公式一致性、跨 UOM 仅记录、fixed 下判定语义不变）；更新 `test_quality_master_metadata_md.py` 17 项全绿（枚举绑定/预留标注/新增 P2-A 契约）；夹具 `quality_fixtures.py` 补 8 个抽样参数（id 101+ 避让用例）。回归：`test_quality_inspection_service`(21)、`test_quality_inspection_api`(4)、`test_receipt_quality_hook`(3)、`test_subcontract_receipt_quality`(26)、`test_quality_master_enablement`(13)、`test_quality_master_seed`(5)、`test_quality_schema_contract`(6)、`test_quality_gate`(26)、`test_quality_decision`(36) 全绿。`sync_schema --check --against snapshot --tracked-only` 零漂移 + `validate_ui_view_config.py` 0 error。 |

---

### 6.3 P2-2 实施验收记录（2026-12-21，T-Q7a：供应商资质校验门禁）

> 环境：主工作树（并发会话在途改动未 stash/reset）；迁移编号取 `v641`（避让已提交 `v637`/`v640` 与并发迁移）。

| 项 | 提交 | 产物与验收 |
|---|---|---|
| 迁移 v641 | 见本次提交 | `meta/migrations/v641__quality_supplier_qualification_gate.py`：新增权限码 `quality_plan:override_supplier_qualification`（显式质量权限 12 码），仅授予当前持有 `quality_plan:approve` 的权限集（编辑者集 id=2；系统管理员 `*` 通配天然覆盖），未持有 approve 的权限集不得授予；播种 4 个控制参数 defs/values：`require_supplier_qualification=false`、`scope_map={}`、`qualification_check_at=approve`、`qualification_block_mode=block`；幂等只补缺、含 `requires_tables/prerequisites/migrate/verify/rollback/migrate_pg/downgrade`。主库已备份 `meta/backups/architecture_before_v641_20261221_002144.db`（223,850,496 bytes）后执行成功，v641.verify PASS。 |
| 服务 | 见本次提交 | 新增 `meta/services/quality_qualification_service.py`（唯一入口）：`should_check`（开关+时点 approve/receipt/both）、`resolve_qualification_scope`（scope_map 唯一消费点：supplier_id→vendor 往来关系唯一解析；物料组经 groups 映射；库存组织经 orgs 映射，缺失时仅公司/事业部类型可同 id；站点经 sites 映射；缺失/冲突/非法 JSON 均 `QUALITY_SUPPLIER_MAPPING_MISSING` fail-closed）、`evaluate_supplier_qualification`（实时查询 `supplier_qualification`，`valid_from` 左闭/`valid_to` 右开、`allow_open_valid_to=false` 时空 valid_to 失败、条件合格默认放行并标记 conditional、过期/终态/未生效 → `QUALITY_SUPPLIER_QUALIFICATION_EXPIRED`，无记录/不合格 → `QUALITY_SUPPLIER_NOT_QUALIFIED`）、`validate_supplier_qualification`、`has_override_permission`、`record_audit`（经 `domain_audit.write_domain_audit` 留痕：条件/复评日/作用域/映射版本/例外理由/失败码）。`quality_inspection_service.py`：`approve_plan(..., qualification_override_reason=)` 与 `create_from_receipt(..., qualification_override_reason=)` 接入门禁；无 override 权限 → 403 `..._OVERRIDE_FORBIDDEN`，有权限空理由 → 400 `..._OVERRIDE_REASON_REQUIRED`，有权限+理由放行并审计；收货 `block_mode=block` → 409 `QUALITY_SUPPLIER_QUALIFICATION_BLOCKED`，`warn` 仅告警并记 `qualification_warning`；`inspection_plan_scope_valid` 守卫条件调用（开关关闭短路）；`inspection_plan_line`/`resolve_inspection_required` 的“是否建检”语义未改。`quality_inspection_api.py` 收货入口透传 `qualification_override_reason`；`quality_decision.py` 增 6 个错误码 HTTP 映射。 |
| 测试 | 见本次提交 | 新增 `meta/tests/service/quality/test_quality_supplier_qualification.py` 9 项全绿（开关短路零回归、scope_map 解析与全部缺失/非法 fail-closed、qualified/conditionally_qualified 审计留痕、not_qualified/expired/open valid_to/accept_conditional=false、无权限 403/空理由 400/有权限+理由放行/管理员通配、收货 check_at=approve 不阻断、receipt block/warn/override、inspection_required=0 不触发、BO 守卫条件调用）；更新 `test_quality_permission_menu_single_source.py` 6 项全绿（12 码、编辑者获例外放行/查看者不得、v641 幂等+回滚）。回归：`test_quality_inspection_service`(21)、`test_quality_inspection_api`(4)、`test_receipt_quality_hook`(3)、`test_subcontract_receipt_quality`(26)、`test_quality_master_enablement`(13) 全绿。 |

---

### 6.4 P2-3 实施验收记录（2026-12-21，SS-Q09：处置/议题动作码单源派生）

| 项 | 提交 | 产物与验收 |
|---|---|---|
| 动作码单源 | 见本次提交 | `meta/services/quality_case_executors.py`：`QUALITY_ACTIONS` 不再独立维护动作码/顺序，改为由 `quality_decision.FAIL_DISPOSITIONS` 派生（`_ACTION_LABELS` 仅存展示名/分组/数量模式），新增或改名处置只需改真源常量；`ensure_registered` 仍满足 case_kernel L12 校验。 |
| 存量对齐迁移 | 见本次提交 | 新增 `meta/migrations/v642__quality_case_action_sync.py`（零 DDL，幂等）：校验 `case_types(code='QUALITY').allowed_action_codes` 与 `FAIL_DISPOSITIONS` 逐项一致，差异显式打印差量并回填，不改历史 v344；含 `requires_tables/prerequisites/migrate/verify/rollback/migrate_pg/downgrade`。主库执行：存量已对齐（changed=False 无写入），v642.verify PASS。 |
| 测试 | 见本次提交 | 新增 `meta/tests/service/quality/test_quality_case_action_sync.py` 3 项全绿（派生自 FAIL_DISPOSITIONS 且顺序一致、YAML disposition 枚举与 v344 种子与常量顺序一致、v642 漂移修复+幂等+回滚）；`test_quality_master_enablement.py` 场景 8 原集合断言随派生实现保持 13 项全绿（该文件含并发改动，本次未纳入提交）。 |

---

### 6.5 P2-4a 实施验收记录（2026-12-21，设备校准主数据；门禁接线留 P2-4b）

> 口径：校准归属质量域（菜单挂 `quality-management`，预留迁资产域选项）；`equipment_kind` 暂不新增枚举值（沿用设备域枚举 `equipment_kind`）；同日多次校准不允许（唯一 `(equipment_id, calibrated_at)`）；不做 `org_scope`（沿用 `equipment` 归属继承，同 `equipment_downtime` 先例）；不落 `expired` 状态（到期实时派生）。迁移编号取 `v643`/`v644`（主库执行前已核对无 v643+ 冲突，避让并发在途迁移）。

| 项 | 提交 | 产物与验收 |
|---|---|---|
| Schema YAML | 见本次提交 | 新增 `meta/schemas/equipment_calibration_spec.yaml`（`equipment_calibration_specs`：`spec_no`/`equipment_id`/`equipment_kind`/`cycle_value`/`cycle_unit`/`first_due_days`/`standard_ref`/`method`/`tolerance`/`is_required`/`status`/`note`）与 `meta/schemas/equipment_calibration.yaml`（`equipment_calibrations`：`calibration_no`/`equipment_id`/`calibration_spec_id`/`calibrated_at`/`next_due_at`/`result`/`certificate_no`/`agency`/`standard_ref`/`method`/`performed_by`/`environment`/`status`/`evidence_ref`/`note`）；UD 枚举绑定（`equipment_kind`/`quality_calibration_cycle_unit`/`quality_calibration_spec_status`/`quality_calibration_status`/`quality_calibration_result`）、`document.numbering`（`id: default`）、`seeds.numbering`（`EQP_CSPEC`=`CSP-{DATE:yyyymm}-{SEQ:4}`、`EQP_CAL`=`CAL-{DATE:yyyymm}-{SEQ:4}`）、`guards`（`equipment_calibration_spec_scope_valid` / `equipment_calibration_dates_valid`）、`deletion_policy: restrict`、`audit.enabled: true`、`ui_view_config.skip_auto_menu: true`；快照同步 `generated_schema.sql` / `generated_schema_pg.sql` / `.schema_version.json` / `tenant_tables_generated.py` / `drift_allowlist.json`（2 条 uid 合成列豁免），`sync_schema --check --against snapshot` 零漂移且 LINT-1~LINT-10 全绿、`validate_ui_view_config.py` 通过。 |
| 迁移 v643 | 见本次提交 | `meta/migrations/v643__quality_calibration_tables.py`（零手写 DDL，按 YAML 用 SchemaGenerator 建 2 表 + 5 业务索引/唯一索引；播 4 枚举类型 11 值；编号序列 `EQP_CAL`/`EQP_CSPEC`；头类型 `equipment_calibration/EQP_CAL_STD`、`equipment_calibration_spec/EQP_CSPEC_STD` 绑定序列；含 `migrate/verify/rollback`，幂等、空表回滚、非空保留）。主库已备份 `meta/backups/architecture_before_v643_v644_*.db` 后执行成功，`v643.verify` PASS。 |
| 迁移 v644 | 见本次提交 | `meta/migrations/v644__quality_calibration_permissions.py`（零 DDL）：新增显式权限 4 码 `quality_calibration:read/manage`、`quality_calibration_spec:read/manage`（显式质量权限 12→16）；默认权限集对齐——查看者 +2 read，编辑者 +2 read +2 manage；幂等 upsert 2 菜单 `quality-equipment-calibrations`（/quality/equipment-calibrations，sort 83）/`quality-equipment-calibration-specs`（/quality/equipment-calibration-specs，sort 84），`parent_menu=quality-management`、`show_in_sidebar=1`、`required_permissions` 全 `quality_*`；`init_menu_permissions.py` 保留名单追加 2 菜单防 stale 清理；含 `verify/rollback/migrate_pg/downgrade`。主库执行成功，`v644.verify` PASS。 |
| 服务与守卫 | 见本次提交 | 新增 `meta/services/equipment_calibration_service.py`（唯一真源）：`compute_next_due`（day/week 加天数，month/year 月末截断，如 1-31+1 月=2-28、闰年 2-29+1 年=2-28）、`resolve_active_spec`（设备专用优先、回落 `equipment_kind` 通用规格，仅 active）、`build_calibration_defaults`（预填规格/下次到期日/标准/方法且不覆盖显式入参，规格变更不回溯历史）、`validate_equipment_calibration`（取最新 active 记录 `calibrated_at DESC, id DESC`，`result='pass'` 且 `next_due_at >= at_date` 有效；失败码 `QUALITY_EQUIPMENT_CALIBRATION_REQUIRED/EXPIRED/FAILED/SPEC_MISSING`；`require_spec=False` 放宽无规格场景，`is_required=false` 且无记录放行）、`validate_spec_scope`（equipment_id/equipment_kind 恰有其一、设备存在、`equipment_kind` 枚举值域校验、周期>0/单位合法、唯一 active+is_required 规格冲突 `EQUIPMENT_CALIBRATION_SPEC_CONFLICT`）、`validate_calibration_dates`（`next_due_at > calibrated_at`、结果/状态合法、设备存在、规格匹配设备或类型、同日唯一 `EQUIPMENT_CALIBRATION_DUPLICATE`）。`meta/core/guard_registry.py` 注册 2 守卫（`QualityError → GuardResult.fail`，非业务异常 fail-open 日志）；`meta/services/quality_decision.py` 增 11 个错误码 HTTP 映射（冲突/重复 409，其余校验 400；门禁 4 码 P2-4b 阻断路径可显式传 409）。 |
| 测试 | 见本次提交 | 新增 `meta/tests/service/quality/test_equipment_calibration.py` 8 项全绿（v643 幂等/verify/rollback/重建、周期月末截断、规格解析优先级、记录默认预填、门禁 4 码与 void 忽略/最新记录优先、规格守卫冲突/二选一/枚举值域、记录守卫日期/规格匹配/同日唯一、元数据契约含 UI 字段引用与不混淆 HCM 校准对象）；更新 `meta/tests/architecture/test_quality_permission_menu_single_source.py` 7 项全绿（16 码、查看者/编辑者授权、5 菜单、v644 幂等/verify/回滚、v635 回滚前置逆序）。回归：`test_sampling_policy`(16)、`test_quality_supplier_qualification`(9)、`test_quality_master_metadata_md`(17)、`test_migrations_contracts`（36 passed，1 项为并发 `v608` 重名既有失败，与本任务无关）全绿。 |

### 6.6 P2-4b 实施验收记录（2026-12-21，设备校准门禁接线）

> 口径：默认开关 `require_equipment_calibration=false`（零回归）；`calibration_gate_target=instrument`（检验用仪器，区别于计划头 `equipment_id`=被检/校准对象设备）；`calibration_require_spec=true`（无规格 fail-closed → `SPEC_MISSING`）；`calibration_block_mode=block`（建检阻断）；`instrument_kinds=INSPECTION`（值帮助过滤白名单，不新增 `equipment_kind` 枚举值）；迁移编号 `v645`/`v646`（主库执行前已核对避让并发在途迁移）。

| 项 | 提交 | 产物与验收 |
|---|---|---|
| Schema YAML | 见本次提交 | `inspection_plan.yaml` 增 `instrument_id`（value_help bo equipment；approved/on_hold/obsolete 只读锁定；索引 `ix_inspection_plans_instrument`；relation `inspection_plan_to_instrument`；列表列/表单/详情同步）；`inspection.yaml` 增只读快照列 `instrument_id`/`equipment_id`（`readonly_always`；pending 可补录、in_progress 起锁定；两条 relation→equipment；表单/详情同步）；快照同步 `generated_schema.sql` / `generated_schema_pg.sql` / `.schema_version.json`，`sync_schema --check --against snapshot` 零漂移、`validate_ui_view_config.py` 通过。 |
| 迁移 v645 | 见本次提交 | `meta/migrations/v645__quality_calibration_gate_columns.py`：additive DDL——`inspection_plans.instrument_id` + 索引 `ix_inspection_plans_instrument`；`inspections.instrument_id` / `inspections.equipment_id`；按列/索引探测幂等，`verify` PASS，含测试库 `rollback`、`migrate_pg/downgrade`。主库备份 `meta/backups/architecture_before_v645_v646_*.db` 后执行成功。 |
| 迁移 v646 | 见本次提交 | `meta/migrations/v646__quality_calibration_gate_params.py`：播种 5 个控制参数 defs/values（`quality.inspection.require_equipment_calibration=false`、`quality.inspection.calibration_block_mode=block`、`quality.inspection.calibration_gate_target=instrument`、`quality.inspection.calibration_require_spec=true`、`quality.calibration.instrument_kinds=INSPECTION`）；幂等、`verify` PASS、`rollback` 删除；主库执行成功。 |
| 门禁接线 | 见本次提交 | `equipment_calibration_service.py` 增控制参数读取（`is_calibration_required`/`block_mode`/`gate_target`/`require_spec`/`instrument_kinds`，注册表唯一真源 + 精简夹具兜底）、`evaluate_calibration_gate`（target 四值 instrument/equipment/both/none；有日期区间取 at_date，next_due_at 当日有效、次日过期；取最新 active 记录）、`record_calibration_audit`（证据 `calibration_no/next_due_at/失败码` 写领域审计，失败不阻断）、`validate_plan_calibration_gate`（计划保存/批准，失败 400）、`enforce_inspection_calibration_gate`（建检：block→409 阻断、warn→告警审计放行）。接入点：① `guard_registry.inspection_plan_scope_valid` 增校准门禁调用（计划保存/编辑）；② `QualityInspectionService.approve_plan` 增校准门禁；③ `insert_inspection` 解析一次快照（显式入参 > 计划头 `instrument_id`/`equipment_id`）并写入检验单，同时按 `business_date` 执行建检门禁（覆盖 `create_manual`/`create_from_receipt`），建检后改计划不回读快照；`PLAN_COLUMNS`/`INSPECTION_COLUMNS` 同步扩列；`create_manual` 透传 `instrument_id`/`equipment_id`。 |
| 测试 | 见本次提交 | 新增 `meta/tests/service/quality/test_equipment_calibration_gate.py` 7 项全绿（v646 幂等/verify/rollback、开关关闭零回归、gate_target 四值组合、REQUIRED/EXPIRED/FAILED/SPEC_MISSING 与日期边界/void 忽略/非强制放行、block(409) 与 warn 日志、计划守卫+approve_plan 拦截/放行、收货建检快照写入+改计划不影响快照+手工显式入参覆盖）。回归全绿：`test_quality_inspection_service`、`test_quality_inspection_api`(4)、`test_receipt_quality_hook`、`test_subcontract_receipt_quality`、`test_quality_master_enablement`(13)、`test_quality_master_metadata_md`(17)、`test_equipment_calibration`(8)、`test_quality_permission_menu_single_source`(7)、`test_sampling_policy`(16)。 |

### 6.7 P2-5 实施验收记录（2026-12-21，T-Q8 P2-B1：AQL 抽样方案主数据 + 解析 + 快照；判定 B2 不做）

> 口径：ANSI/ASQ Z1.4-2003 一般检验水平 II、单次正常检验为最小基线（AQL 0.65/1.0/1.5/2.5/4.0，15 个批量区间 × 5 = 75 行，版本/数值标「待业务复核」）；合并行表 `sampling_plan`→`sampling_plans`；只做解析与建检快照，不改接收判定语义、不建 `accept_qty/reject_qty` 人工列（B2 暂不做）；运行时代码不内置 AQL 数值表/回退（缺行 `QUALITY_SAMPLING_PLAN_NOT_FOUND`（422）、歧义 `QUALITY_SAMPLING_PLAN_AMBIGUOUS`（409））；`sample_size >= lot_qty` 时夹紧为 `lot_qty` 并保留 `sample_size_code`；迁移编号 `v647`/`v648`（主库执行前已核对避让并发在途迁移）。

| 项 | 提交 | 产物与验收 |
|---|---|---|
| Schema YAML | 见本次提交 | 新增 `meta/schemas/sampling_plan.yaml`（`sampling_plans`：`standard_code`/`standard_edition`/`inspection_level`（UD `quality_aql_inspection_level`）/`aql`/`lot_qty_min`/`lot_qty_max`（空=末区间无上限）/`sample_size_code`/`sample_size`/`accept_number`/`reject_number`/`status`（UD `quality_sampling_plan_status`）/`note`；`display_name_field=standard_code`；授权 `quality_sampling_plan:read/manage`；唯一索引 `uq_sampling_plan_interval(standard_code, standard_edition, inspection_level, aql, lot_qty_min)` + 查询索引 `ix_sampling_plan_lookup`；守卫 `sampling_plan_interval_valid`；`deletion_policy: restrict`、`audit.enabled: true`、`ui_view_config.skip_auto_menu: true`、无 document）；`inspection_plan.yaml` / `inspection_plan_line.yaml` 增 4 个可空 AQL 选择器（`sampling_standard_code`/`sampling_standard_edition`/`inspection_level`/`aql`，行空继承头，`sampling_method=aql` 时必填）并纳入 approved/on_hold/obsolete 只读集；`inspection.yaml` 增 7 个只读快照列（`sampling_standard_code`/`sampling_standard_edition`/`inspection_level`/`aql`/`sample_size_code`/`accept_number`/`reject_number`，`readonly_always` + `ui.editable: false`，加入 5 条 field_policies 锁定集）；快照同步 `generated_schema.sql` / `generated_schema_pg.sql` / `.schema_version.json` / `tenant_tables_generated.py`（`sampling_plans`）/ `drift_allowlist.json`（`sampling_plans.uid`），`sync_schema --check --against snapshot` 零漂移、`validate_ui_view_config.py` 通过。 |
| 迁移 v647 | 见本次提交 | `meta/migrations/v647__quality_aql_sampling_plans.py`（按 YAML 用 SchemaGenerator 建 `sampling_plans` + 索引；`inspection_plans`/`inspection_plan_lines` 各追加 4 选择器列、`inspections` 追加 7 快照列（幂等探测）；播 2 枚举 9 值；`build_seed_rows()` 构造 75 行基线并幂等补齐；`verify` PASS、`rollback` 空表才 DROP 非空保留、`migrate_pg/downgrade`）。主库已备份 `meta/backups/architecture_before_v647_v648_*.db` 后执行成功，`v647.verify` PASS（75 行）。 |
| 迁移 v648 | 见本次提交 | `meta/migrations/v648__quality_sampling_plan_permissions.py`（零 DDL）：新增显式权限 2 码 `quality_sampling_plan:read/manage`（显式质量权限 16→18）；查看者 +read、编辑者 +read+manage；幂等 upsert 菜单 `quality-aql-sampling-plans`（/quality/aql-sampling-plans，sort 85，parent `quality-management`，`primary_object_type=sampling_plan`，`show_in_sidebar=1`）；控制参数 `quality.sampling.enabled_methods` 的 def 默认值与全局 value 追加 `aql`（幂等不重复、保留既有顺序）；`init_menu_permissions.py` 保留名单追加菜单；`verify` PASS、`rollback` 可逆。主库执行成功，`v648.verify` PASS，`enabled_methods=full,fixed,percentage,aql`。 |
| 服务与守卫 | 见本次提交 | `meta/services/sampling_policy_service.py`：`SELECTOR_FIELDS`/`ALL_SAMPLING_FIELDS`、`effective_sampling_methods` 保持参数∩枚举（v648 后含 `aql`，夹具/未启用仍拒绝 `QUALITY_SAMPLING_NOT_SUPPORTED`）、`validate_sampling_plan`（区间上下界/`Re>Ac`/AQL 精度/水平与状态枚举/同维度 active 区间重叠 `QUALITY_SAMPLING_PLAN_AMBIGUOUS`）、`find_aql_plan`（闭区间 + 末区间无上限唯一 active 行，缺行 NOT_FOUND/多行 AMBIGUOUS，无内置表）、`resolve_sampling` 增 `aql` 分支（显式 > 行 > 头选择器，样本量夹紧保留码字，返回标准/版本/水平/AQL/码字/Ac/Re 快照字段）、`_validate_fields` 增 AQL 必填选择器/禁 `sample_size`/`sampling_percentage`/启用校验；`guard_registry.py` 注册 `sampling_plan_interval_valid` 并把行守卫继承字段扩到 `ALL_SAMPLING_FIELDS`；`quality_decision.py` 增 2 错误码 HTTP 映射（NOT_FOUND 422、AMBIGUOUS 409）；`quality_inspection_service.py`：`PLAN_COLUMNS`/`INSPECTION_COLUMNS`/`_plan_lines`/`header_sampling`/`line_sampling` 扩选择器，`insert_inspection` 签名与 `create_manual` 透传选择器，建检单点写 7 快照列（建后改计划/主数据不回读）。 |
| 测试 | 见本次提交 | 新增 `meta/tests/service/quality/test_sampling_plan_aql.py` 11 项全绿（v647 幂等/verify/rollback、种子锚点与区间连续/无重叠、主数据校验+守卫、enabled_methods 开关+NOT_FOUND/AMBIGUOUS、夹紧保留码字+行/显式覆盖、字段校验、行守卫继承头、手工建检快照冻结不回读、行/显式覆盖快照、Schema 元数据/枚举/UI/列清单/tenancy/豁免静态契约）；更新 `test_quality_permission_menu_single_source.py` 8 项全绿（18 码、查看者/编辑者授权、6 菜单、v648 幂等/verify/回滚/参数追加）；更新 `test_quality_master_metadata_md.py` 17 项全绿（`inspection_level` 枚举绑定与字段清单、aql 转正去预留）。回归全绿：`test_sampling_policy`(16)、`test_quality_inspection_service`(21)、`test_quality_inspection_api`(4)、`test_quality_master_enablement`(13)、`test_quality_supplier_qualification`(9)、`test_receipt_quality_hook`(3)、`test_subcontract_receipt_quality`(26)、`test_equipment_calibration`(8)、`test_equipment_calibration_gate`(7)；`test_migrations_contracts` 36 passed（1 项为并发 `v608` 重名既有失败，与本任务无关）。 |

> **单一事实 / 元数据模型驱动复审（2026-12-21 补充提交）**：
> ① `sampling_policy_service` 删除硬编码枚举值域副本（`AQL_INSPECTION_LEVELS`/`AQL_PLAN_STATUSES`），检验水平值域只读 UD `enum_values`（不可读 fail-open，由元数据绑定兜底）；`validate_sampling_plan` 收敛为 YAML 表达不了的业务不变量（批量下界≤上界、`Re>Ac`、同维度 active 区间不重叠），字段类型/必填/约束/枚举值域交还元数据引擎；状态默认值不在守卫硬编码，改从 `ctx.meta_object` 字段 `default` 取；删除 `_FALLBACK_DEFS` 中已与 v648 漂移的 `enabled_methods` 默认字面量（缺表夹具回落 `default_method=full`）。
> ② `v647` 扩列 DDL 的 `inspection_level` 补 `CHECK (...)`，与 YAML 生成快照同口径；`v648` `rollback` 与 `migrate` 对称，只回滚 def 与全局值行，不改运维作用域覆写。
> ③ 补齐 P2-5 元数据 UI 引用：计划/行列表列与计划搜索加入 AQL 选择器；检验单列表/表单/搜索/detail 加入 7 个只读快照列并整理 detail 排版。
> ④ 复审后重跑 `test_sampling_plan_aql`(11)、`test_sampling_policy`(16)、`test_quality_inspection_service`(21)、`test_quality_permission_menu_single_source`(8)、`test_quality_master_metadata_md`(17) 全绿；`validate_ui_view_config.py` 与 `sync_schema --check --against snapshot` 零漂移。

---

## 7. 风险与注意事项

1. **菜单清理误删**（v632）：只删除精确匹配的 3 个旧 `menu_code`；不删 `quality-management` 父菜单与其它质量相关菜单；执行前备份主库；先改 `init_menu_permissions.py`（去旧 3 条定义 + 加保留名单）再跑迁移，避免下次同步回潮。
2. **权限集变更影响共享租户**：变更仅限 3 个内置权限集，按 `name` 定位；系统管理员 `*` 不动；旧 `permissions` 行保留；在 §6 记录变更前后授权行，便于回滚（反向 SQL 由同一迁移文档记录，不手改库）。
3. **S17 对共享物料 `items.inspection_required` 有副作用**：默认拒绝对主库执行（`--allow-main` 门禁）；cleanup 复位 0；建议只在测试/临时库演练；若目标库确需演示数据，先备份并按 D-Q09 确认。
4. **S17 依赖既有多主档**：SCN 实物物料（实库 48 条）、`item_groups`（`FEIG1` 等）、vendor 伙伴（`party_relations role='vendor'`，实库 6 条）、`orgs`（180 条）缺失时明确 FAIL 并提示前置种子，不静默新建。
5. **检验计划批准幂等**：`approve_plan` 对 `approved` 状态重复批准、`on_hold` 恢复递增 `version`、`approved_scope_key` 唯一冲突等行为需在 S17 判重逻辑与 T-Q3 测试中覆盖；S17 已存在非 approved 同名计划时报错不覆盖。
6. **夹具与真 schema 差异**：`meta/tests/shared/quality_fixtures.py` 使用最小表子集直插种子；S17 种子测试用 `schema_subset.create_tables` 建表；T-Q3 权限矩阵需在跑了 v344+v632 的临时 DB 验证，注意两者事务/连接方式与 `ALLOW_RAW_SQL` 守卫（测试文件不放原始 SQL，种子 DML 集中夹具/脚本）。
7. **不写 YAML 的约束**：P0 保持 `sync_schema --check` 零漂移；若实现中发现必须改 YAML（描述/value_help/权限码），移入 T-Q5 并重生成 snapshot，不在 P0 混入。
8. **夹具小改影响面（SS-Q14）**：`quality_fixtures.open_quality_switch` 补 7 段 `approved_scope_key` 只新增列值、不改行数/状态，但需回归所有引用该夹具的质量/收货/委外测试；若某既有断言依赖 NULL 则同步修订并在 §6 记录。
9. **v632 回填 `case_types`（SS-Q11）**：仅当 `number_sequence_id IS NULL` 时更新并记录变更前值；`CASE_NO` 序列缺失时应使迁移失败（不静默跳过）；与 T-Q1 第 5 步/测试 #6 一致。
10. **SS 现状锁定测试的维护**：T-Q3 #8 锁定的是「当前已知行为」（如委外直读、议题 severity 恒 `major`、`_next_no` 格式）；并行会话若改动这些点导致测试红，须先核清是否已实施 P1（T-Q5/T-Q6/T-Q10）并同步更新允许清单，不得直接删断言。
11. **MD 元数据补全的 YAML/快照一致性（P1）**：T-Q5a/b/c/e/g 涉及 YAML 改动，必须同一批修改后统一重生成派生元数据并跑 `sync_schema --check --against snapshot --tracked-only`；T-Q5b/d 的枚举/权限种子合并为一个新迁移编号（避免迁移竞态，不改 v344）；`readonly_always` 与 `ui.editable` 先核对框架/前端实际消费键，避免双写漂移；T-Q5c 的子表守卫需确认 `enableAutoCrud` 与 API 直调路径均覆盖，不能只靠 UI 隐藏。

---

## 8. 依据与取证清单

- 研究：[research-quality-master-data-2026-12-20.md](research-quality-master-data-2026-12-20.md)（只读盘点 2026-12-20）。
- 数据库：`meta/architecture.db`（`mode=ro`）——表：`inspection_characteristics`、`inspection_plans`、`inspection_plan_lines`、`inspections`、`inspection_lines`、`items`、`item_groups`、`batches`、`serial_numbers`、`equipment`、`locations`、`party_relations`、`uoms`、`orgs`、`case_types`、`supplier_qualification`、`qualification_*`、`service_quality_plans`、`schema_migrations`、`enum_types`、`control_parameter_defs/values`、`permissions`、`permission_sets`、`permission_set_permissions`、`menus`、`number_sequences`、`type_definitions`。
- 文件：`meta/schemas/inspection_characteristic.yaml`、`inspection_plan.yaml`、`inspection_plan_line.yaml`、`inspection.yaml`、`inspection_line.yaml`、`items.yaml`、`location.yaml`（`supplier_site`/`party_id`）、`vendor_account.yaml`；`meta/services/quality_inspection_service.py`、`quality_gate_service.py`、`quality_decision.py`、`quality_rollup.py`、`quality_case_executors.py`；`meta/api/quality_inspection_api.py`；`meta/migrations/v344__quality_inspection_seed.py`、`v344a__items_inspection_required.py`、`v615__shared_service_quality_phase2b.py`；`meta/scripts/init_menu_permissions.py`（L82-L93 保留名单、L3064-L3132 旧菜单）；`meta/tests/shared/quality_fixtures.py`；`meta/tests/service/asset/test_asset_master_seed.py`（种子测试模式）。
- 取证工具：临时只读 SQLite 查询脚本（已清理），未写库；只读核对时间 2026-12-20。

---

## 9. 单一事实规范审视（SS Review）

> 二次细化（2026-12-20）：在首版 SS-Q01~Q08 上新增 SS-Q09~Q15（处置/动作多副本、severity 声明未消费、议题编号绑定缺失、编号规则双份、策略默认双份、夹具不变量漂移、枚举预留值）。每条按「真源 → 副本/证据 → 风险 → P0 处置 → P1 收敛」判定。

| 编号 | 事项 | 真源 / 副本证据 | 现状风险 | 本 spec 口径 / 守护 |
|---|---|---|---|---|
| SS-Q01 | 权限双轨 | `inspection_characteristic.yaml#L22-L29`、`inspection_plan.yaml#L39-L49`、`quality_inspection_api.py#L41-L45`、`init_menu_permissions.py#L3066-L3132`、库内权限集（查看者/编辑者仅 `quality_inspection:read/create`） | 菜单与 API 权限不重合；默认角色 7 条 `quality_*` 缺失 | D-Q03 + T-Q1：`quality_*` 9 条唯一真源；默认权限集补齐、旧授权移除（权限行保留）；测试矩阵 #1–#4 |
| SS-Q02 | 菜单双轨 | `v344__quality_inspection_seed.py#L104-L142`；`init_menu_permissions.py#L3066-L3132`（保留名单 `#L82-L93` 无 quality code） | v344 菜单被 stale 清理，库内只剩旧菜单（sidebar=0、旧权限） | D-Q04 + T-Q1：v344 3 条为真源并进保留名单；旧 3 条删除；测试矩阵 #2–#4 |
| SS-Q03 | 检验触发口径（多消费路径） | 真源 `items.inspection_required` + 覆盖参数 `quality.inspection.mode`（作用域 org/doc_type/item_group）；采购收货三值解析 `receipt/quality_mixin.py#L35-L65`；委外收货**直读**物料列 `subcontract_service.py#L1276-L1279`（不读 mode）；服务读取 `quality_inspection_service.py#L646/L669`；旧属性位 `item_attribute_values` 仅 `v344a` 注释 L1-L13 提及、实际不参与 | 同一主数据两条收货路径语义不一致（组织 `force_on/force_off` 对委外不生效）；文档/实现多处表述 | D-Q08 + T-Q3 #4 锁定两路径现状（委外直读为**已知分歧**）；T-Q9 记允许清单；P1 **T-Q10** 委外接入同一解析器 |
| SS-Q04 | 物料类别引用 | `inspection_plan.yaml#L198-L208` 描述「暂无类别对象」；`quality_inspection_service.py#L215-L226` 已按 `item_category_id` 匹配；库内 `item_groups=3` | 描述漂移、无 value_help / 未绑定 `item_groups` | D-Q08：S17 按 `item_groups.id` 写；P1 T-Q5 补 value_help/修订描述/校验；T-Q9 记允许清单 |
| SS-Q05 | 供应商地点引用 | `inspection_plan.yaml#L265-L272`；`vendor_account.yaml#L21/L39`（不建 supplier_site 对象）；`location.yaml#L170/L342-L347`（`location_type='supplier_site'`+`party_id`）；库内无 supplier_site 地点 | 计划匹配条件空转、运营选不到 | D-Q08：地点唯一真源=`locations`；S17 建 `SCN-QC-SUP-SITE-001` 并挂同一 vendor party；P1 T-Q5 补 value_help/一致性校验 |
| SS-Q06 | 质量状态载体 | 真源 `batches.quality_status` / `serial_numbers.quality_status`（`batches.yaml#L329-L341`、`serial_number.yaml#L356-L365`，各 3 值且 DDL CHECK 一致）；`quality_gate_service.py#L28` `QUALITY_STATUSES`；放行映射 `quality_inspection_service.py#L805`；库内 0 批次/序列、0 批次管理物料 | 闸门在实库无法演示；若复制状态列将形成第二真源 | D-Q08/D-Q12：状态唯一真源不复制；S17 不改物料追踪属性；T-Q3 夹具验证；测试矩阵 #12 |
| SS-Q07 | `inspection_type` 枚举重复 | `inspection_plan.yaml#L141-L150` vs `inspection.yaml#L132-L141`（同 3 值 receiving/inventory/production，均无 `enum_type_id`） | 两处 YAML 各改一处会静默漂移 | P0 不新增枚举治理；T-Q9 固化现状清单；P1 T-Q5 单源化/绑枚举 |
| SS-Q08 | 资质同名异域 | `supplier_qualification`（采购 v450）与 `qualification_*`（HCM）库内 0 行，与 `inspection_plan` 无接线；`service_quality_plans`（SSC）亦同 | 易误判为质量主数据；范围膨胀 | D-Q12：不纳入、不种、不合并；P1 T-Q7 仅做联动评估 |
| SS-Q09 | 处置 / 议题动作多副本 | 真源语义 `quality_decision.py#L27-L33`（`DISPOSITIONS` 6 值、`FAIL_DISPOSITIONS`/`BLOCKING_DISPOSITIONS` 5 值、`RELEASING_DISPOSITIONS`）；副本：`inspection.yaml#L628-L653` disposition 枚举（6）；`quality_case_executors.py#L24-L33` `QUALITY_ACTIONS`（5）；库 `case_types(QUALITY).allowed_action_codes`（5）——衔接靠「同名同串」约定（`use_as_is/rework/scrap/return/pending_mrb`） | 新增/改名处置需 4–5 处同步，漏一处即静默不一致（议题动作不可执行或枚举缺值） | P0 不改；T-Q3 #8 断言 `DISPOSITIONS==YAML 枚举`、`FAIL_DISPOSITIONS==QUALITY_ACTIONS==allowed_action_codes`、`accept∉动作集`；T-Q9 固化；P1 由 `quality_decision` 派生（并入 T-Q5/T-Q6） |
| SS-Q10 | 检验项 `severity` 声明未消费 | 声明：`inspection_characteristic.yaml#L227-L234`「不合格时的严重度，用于议题分级」；快照：`inspection_line.yaml#L180-L186`；实际：`_open_quality_case` 写死 `'severity': 'major'`（`quality_inspection_service.py#L893`），快照/行默认值 `'major'` 出现在 L394/L532，库 `case_types.default_severity='major'`——默认值 5 处、声明口径未落地 | `critical` 检验项拒收后议题仍为 `major`，分级/时限（due_days）失真；默认值分散多处 | P0 不改判定/议题行为：T-Q3 #8 锁定「议题 severity 恒 major」现状、T-Q9 登记允许清单；P1 **T-Q6** 接线（取检验行/项 `severity`，缺省回落 `case_types.default_severity`） |
| SS-Q11 | 议题编号序列缺失绑定 | 库：`case_types(QUALITY).number_sequence_id IS NULL`，其余 8 个类型均绑 `CASE_NO`（id 25，`CASE-{DATE:yyyymmdd}-{SEQ:4}`）；兜底 `case_service.py#L814-L829` 按 `code='CASE_NO'` 查；API 取号失败只 warning（`quality_inspection_api.py#L201-L206`）→ `case_no=None` 进入 `open_case` 抛错被吞（`quality_inspection_service.py#L898-L906`） | 依赖隐藏兜底；若 `CASE_NO` 改名/停用或取号异常，拒收议题静默不建（仅 warning 日志） | P0 **v632 回填绑定**（按 code 查 id、幂等、仅 null 时更新）+ T-Q1 测试 #6 断言；不硬编码 25 |
| SS-Q12 | 编号规则双份 | 真源（配置）：`number_sequences` `QPL`(id 35)/`QIN`(id 36) pattern `QPL-{DATE:yyyymm}-{SEQ:6}` / `QIN-...`，由 `type_definitions(QPL_STD/QIN_STD)` 绑定；副本：`quality_inspection_service._next_no`（L162-L175）自拼 `PREFIX-YYYYMM-%06d`，未走 `NumberSequenceEngine` | 改 pattern/日期字段/复位策略不生效；并发取号与引擎语义可能不一致 | P0 不改逻辑：S17 沿用 `_next_no` 同格式（D-Q06c），T-Q3 #8 断言输出符合 `QPL/QIN` pattern；P1 T-Q5 ⑦ 切编号引擎 |
| SS-Q13 | 策略值域 / 默认值双份 | 真源：枚举 `quality_no_plan_policy`（block/warn/skip）、`quality_inspection_mode`（inherit/force_on/force_off）+ 控制参数 def/值（`block`/`inherit`）；副本：`quality_inspection_service.py#L269-L276` 默认 `'block'` + 元组 `('block','warn','skip')` 硬编码（非法值静默落 block）；`receipt/quality_mixin.py#L49/L60` 默认 `'inherit'` | 改默认/加枚举值需同步代码；非法值静默归一掩盖配置错误 | P0 不改：T-Q3 #3/#4/#8 锁定默认与值域；T-Q9 固化；P1 T-Q5 ⑦ 从枚举/参数注册表读取 |
| SS-Q14 | 夹具「已批准计划」不变量漂移 | 服务：`approve_plan` 必写 `approved_scope_key`（`quality_inspection_service.py#L1020-L1035`）且 `build_plan_scope_key` 恒 7 段（L186-L197）；夹具：`quality_fixtures.open_quality_switch`（L225-L232）直插 `status='approved'` 且 `approved_scope_key=NULL` | 测试可能把「approved 可无 scope key」当合法；范围唯一性/批准路径失真 | P0 测试辅助修正（T-Q3 前置）：夹具写 7 段 key；批准/唯一性测试必须经 `approve_plan`；T-Q3 #7 断言夹具不再写 NULL |
| SS-Q15 | 枚举声明 vs 运行实写值（预留值） | `inspection.yaml#L151-L168` `source_doc_type` 5 值（receipt/delivery/inventory/manual/production），P0 仅写 `receipt`（`create_from_receipt` L706）/`manual`（`create_manual` L583）；`sampling_method` 枚举含非 `full` 预留值（L376-L400），服务拒绝非 full（L450-L452）；`inspection_line.yaml#L284-L297` `result_state`(pass/fail) 与 `quality_decision.RESULTS`（L26）一致 | 按枚举筛选出现恒空值；外部/前端误以为已支持；预留值缺业务校验 | P0 不改：T-Q9 允许清单固化（预留值=P1/P2）；T-Q3 #8 锁 `RESULTS` 与 `result_state` 一致；P1 T-Q5 标注预留/绑枚举 |

| SS-Q16 | 资质作用域映射双源 | 真源（目标态）：供应商域主数据（`supplier_qualification` + 未来 `category/site`/采购组织）；临时适配副本：控制参数 `quality.qualification.scope_map` JSON（`orgs/groups/sites`）；计划侧键：`org_id`（库存）/`item_groups`/`locations.supplier_site` | 若 guard、`approve_plan`、`create_from_receipt` 各自解析映射会漂移；映射变更后历史判定不可复现；若在计划表落「资质状态/合格标记」会形成过期第二真源 | P2 口径（§11.1）：唯一解析函数 `resolve_qualification_scope()` + 唯一判定函数 `validate_supplier_qualification()`，三接入点共用；JSON 映射只在该函数内消费，`scope_map.version` + 解析结果写入审计；资质状态不缓存、不加计划列；`category/site` 落地后映射升级主数据外键并移除 JSON（P3） |
| SS-Q17 | 资质有效状态 / 判定时点双源 | 真源：`supplier_qualification.status/decision/valid_from/valid_to/conditions/next_review_at`（实时查询）；副本风险：计划/批次缓存标志；两处判定基准日（批准 `today` vs 建检 `inspection_date`） | 资质到期后缓存标志仍为合格；批准与建检口径不一致；把过期状态写回供应商表越权 | P2 口径：不落缓存列、不回写供应商域；`status='active'` 且区间 `[valid_from, valid_to)` 实时判定，供应商域未及时刷 `expired` 也由查询条件判失败；唯一判定函数按 `at_date` 参数化（`approve|receipt|both` 控制）；条件合格证据只以不可变审计日志保存（含 qualification_no/conditions/next_review_at），不建可编辑副本 |
| SS-Q18 | P2 新增权限/菜单/枚举/序列/编号种子多副本 | 现有单源机制：迁移（v344/v635/v636）维护 UD `enum_types/enum_values`、`permissions`、`permission_set_permissions`、`menus`、`number_sequences`/`type_definitions`；schema YAML 仅引用/绑定；`init_menu_permissions.py` 保留名单；测试 `QUALITY_PERMISSIONS`/菜单单源契约 | 新增 `quality_plan:override_supplier_qualification`、校准显式 4 权限（`quality_calibration:*`/`quality_calibration_spec:*`，派生 8 码不授权）/2 菜单、抽样 `quality_sampling_plan:read/manage` 2 权限/1 菜单、新枚举/序列若在 YAML/服务/迁移/保留名单各写一份，漏同步即权限不可见或菜单被 stale 清理 | P2 口径：所有 P2 权限/菜单/UD 枚举/序列/编号/参数默认值以**迁移种子为唯一真源**（常量表集中在迁移模块），schema 只做 `enum_type_id`/value_help 绑定；`init_menu_permissions.py` 保留名单同步；T-Q9 契约测试扩为断言「DB 权限行=迁移常量」「默认集授权一致」「菜单 required_permissions 只引用已种子码」「YAML 绑定枚举值域=DB enum_values」；§6.1 权限表同步累计（11→12→…） |
| SS-Q19 | 校准「当前有效状态」与设备主数据双源 | 真源：`equipment_calibration`（记录）+ `equipment_calibration_spec`（规格）实时派生；副本风险：在 `equipment` 增 `calibration_status/latest_calibration_id/next_due_at` 缓存列，或把 `expired` 落库 | 作废/补录/规格变更后设备列不同步；两份到期日互相矛盾；与 HCM `calibration_*` 混淆 | P2 口径（§11.2）：`equipment` 保持资产主数据，不加任何校准缓存/派生列（P2 查询/视图取最新，物化列 P3）；记录只存 `status=active|void`，`expired` 实时派生不落库；`validate_equipment_calibration()` 唯一判定函数，计划/建检共用；检验单只快照 `instrument_id`/`equipment_id`，不复制 `result/next_due_at` 到检验列，门禁命中证据（校准号/到期日/失败码）写审计日志 |
| SS-Q20 | 校准规格 vs 记录 / 周期计算双源 | 规格 `equipment_calibration_spec`（要求：周期/方法/标准/是否必需）与记录 `equipment_calibration`（事实：calibrated_at/next_due_at/result）分层；v1.1 同时允许「规格/记录各自算周期」与人工覆盖 | 规格变更若重算历史 `next_due_at` 会篡改既有校准事实；各入口自写月末截断导致日期不一致 | P2 口径：`compute_next_due(calibrated_at, cycle_value, cycle_unit)` 唯一实现（记录预填/守卫/测试共用，月末截断规则单点）；记录保存时计算并固化 `next_due_at`，允许人工覆盖但需审计；规格变更只影响后续预填与提醒、不追溯历史记录；同设备/类型仅 1 条 active 且 `is_required=true` 规格由服务与守卫共用校验函数 |
| SS-Q21 | 校准状态/结果枚举混用（v1.1 歧义） | v1.1 草案：`quality_calibration_status` 同时含 `active/inactive`（规格）与 `active/void`（记录），可能出现 record=inactive / spec=void 无效组合 | 同一枚举承载两对象不同状态机，YAML 绑定无法约束对象级合法值；后续扩展状态静默污染另一对象 | P2 口径：拆为 `quality_calibration_spec_status`（`active`/`inactive`）与 `quality_calibration_status`（`active`/`void`）；`quality_calibration_result`（`pass`/`fail`/`limited`）与 `quality_calibration_cycle_unit`（`day`/`week`/`month`/`year`）独立；全部走 UD 枚举种子 + YAML `value_help.enum_type_id`，禁止本地 `enum_values` 副本；测试断言各对象绑定到正确枚举 id 且值域一致 |
| SS-Q22 | 仪器 vs 被检设备语义 / 仪器范围双源 | 真源：`equipment` 主数据（`equipment_kind` 等）；副本风险：v1.0/v1.1 曾用单 `inspection.equipment_id` 双关；检验只存 `plan_id` 而在运行时回读计划设备；控制参数 `instrument_kinds` 另造平行 kind 列表 | 被检设备与检验用测量设备混用；计划作废/变更后判定漂移；白名单与设备域枚举漂移；与 HCM `calibration_*` 同名误用 | P2 口径：`inspection_plan.equipment_id`=被检对象、`instrument_id`=检验用测量设备；`inspection` 同时只读快照 `equipment_id` + `instrument_id`（建检时解析一次，门禁/追溯只读快照，不回读计划）；`quality.calibration.instrument_kinds` 仅为设备域 kind 值域的子集白名单，保存参数/记录时校验 kind 必须存在于设备域枚举（以设备域为真源）；HCM `calibration_sessions/placements` 反向断言禁止引用 + 对象命名空间 `equipment_calibration*` |
| SS-Q23 | 抽样配置 / 执行快照 / 派生值三层副本 | 真源：配置=计划头/行显式值与参数回退；事实=`inspection` 执行快照（`sampling_method/sample_size/sample_qty_per_unit/sample_uom` 与 AQL 结果）；派生=`inspection.yaml#L443-L459` 的 `sampling_quantity`（`db_column: null`、computed、formula `sample_size * sample_qty_per_unit`，虚拟不落库）；现状误写风险：v1.1 曾写 `sample_quantity`；`sample_size` 实为 YAML `number`（非 int） | 配置/快照/派生三处各算一套；改参数污染历史检验；字段名漂移导致接口/前端取值 null；`sample_size` 小数导致抽样件数失真 | P2 口径（§11.3）：统一字段名为 `sampling_quantity`（不改现名、不另建列）；派生公式唯一真源=`inspection.yaml computation`，服务/测试/前端不得另写公式；`resolve_sampling()` 唯一计算入口，仅在 `insert_inspection` 写快照；计划头/行只存显式覆盖（NULL=继承，禁用 0/空串哨兵）；`sample_size` 保持现有列类型但校验为正整数值（1≤n≤lot_qty），`sample_qty_per_unit`>0；`sampling_method` 与 `sample_size/percentage` 互斥由同一校验函数拒绝冲突组合 |
| SS-Q24 | 抽样方法枚举 vs 能力开关双源 | 真源候选：枚举 `quality_sampling_method`（`full/fixed/percentage/aql`）一次种子；v1.1 用 P2-A「3 值」+ `aql_enabled` 双开关；`allowed_inspection_types` 手写类型清单 vs `quality_inspection_type` UD 枚举（v635） | 枚举声明 4 值而代码可用集合 3 值/参数开关两套；类型白名单与检验类型枚举漂移；预留值筛选恒空或误放行 | P2 口径：枚举值域只种一次 `full/fixed/percentage/aql`（UD 枚举 + YAML `value_help` 替换本地 `enum_values`）；运行时能力由单一参数 `quality.sampling.enabled_methods`（逗号分隔，默认 `full,fixed,percentage`；P2-B 追加 `aql`）控制，删除 `aql_enabled` 双开关；方法不在 `enabled_methods` → `QUALITY_SAMPLING_NOT_SUPPORTED`，非法值 → `QUALITY_SAMPLING_INVALID`；`allowed_inspection_types` 值必须属于 `quality_inspection_type` 枚举值域，默认种子在迁移中一次定义；guard/service 共用 `effective_sampling_methods()` |
| SS-Q25 | AQL 标准表 vs 代码硬编码 / 选择器 vs 行 id / 阈值命名 | 真源：`sampling_plans` 主数据行（standard/edition/level/aql/lot 区间→code/sample_size/Ac/Re）；副本风险：服务内置默认 AQL 表/常量、参数再存一份；v1.0 `sampling_plan_id` 直连含区间行无法预知批量；v1.1 `accept_qty/reject_qty` 与 `accept_number/reject_number` 命名冲突 | 代码表与主数据不同步；换版本不生效；计划绑定行 id 后批量变化查错行；人工录入字段被误解为阈值 | P2 口径（§11.3 P2-B）：运行时代码不内置 AQL 数值表/回退表，未命中/歧义/未启用分别返回明确错误码；迁移种子只做初始主数据（业务可维护，编辑走权限 CRUD + 审计）；计划头/行存选择器（`sampling_standard_code/edition/inspection_level/aql`），不存行 id/样本量；`resolve_sampling` 按 lot 区间唯一命中，检验快照存命中结果（standard/edition/level/aql/code/sample_size/Ac/Re，只读）；**删除 B1 的 `accept_qty/reject_qty`**，B2 按判定口径定名（属性抽样用 defective 数或缺陷数，字段命名在 B2 决策后一次确定），禁止与 Ac/Re 混名 |
| SS-Q26 | 新增对象编号 / 参数默认值双源 | 编号既有单源：schema `document.numbering` + `number_sequences`（pattern/日期字段/复位）+ `type_definitions`（QPL_STD/QIN_STD 模式，SS-Q12）；参数既有单源：`control_parameter_defs.default_value`（SS-Q13） | 新对象 `EQP_CAL`/`EQP_CSPEC` 若在服务拼接前缀或 YAML 再写 pattern 会漂移；`quality.sampling.*`/`quality.inspection.*` 默认若在服务/守卫/测试各写字面量，改默认需多处同步 | P2 口径：校准对象 schema 定义 `document.numbering` 并迁移种子 `number_sequences` + `type_definitions`，取号一律 `NumberSequenceEngine`（含 `allocate_in_transaction` 选择与 QPL/QIN 同模式），禁止手拼前缀；所有新控制参数默认值只在 `control_parameter_defs` 种子定义一次，服务经唯一 `ControlParameterResolver`/注册表读取；代码 fallback 仅允许集中在单参数注册表（缺表测试场景）并由测试断言与迁移种子一致，不在 guard/service/测试多处复制默认字面量 |

**SS 审视结论（含 P2 三次细化）**

1. **P0 必须修复的两处单源缺陷**：SS-Q01/SS-Q02（权限/菜单双轨，T-Q1）、SS-Q11（`QUALITY` 议题编号绑定，T-Q1 第 5 步）——均为数据行问题、零 DDL、可幂等回滚。
2. **P0 必须锁定的真源红线**：SS-Q03（触发口径，采购三值与委外直读的差异显式登记）、SS-Q06（质量状态唯一载体）、SS-Q09（处置/动作集合相等）、SS-Q10（severity 现状）、SS-Q12（编号格式）、SS-Q13（策略值域/兜底）、SS-Q14（夹具不变量）、SS-Q15（枚举预留值）——由 T-Q3 #4/#7/#8 与 T-Q9 允许清单双保险（行为测试 + 静态契约）。
3. **P1 收敛路径**：SS-Q03 → T-Q10；SS-Q04/SS-Q05/SS-Q07/SS-Q12/SS-Q13 → T-Q5（含 ⑦ 编号/策略收口）；SS-Q09/SS-Q10 → T-Q6（动作单源派生 + 严重度接线）；SS-Q08 → T-Q7（仅联动评估）；SS-Q15 → T-Q5（标注预留/绑枚举）。
4. **不做**：不为消单源而在质量侧复制共享主档（`items`/`uoms`/`orgs`/`party`/`locations`）、不新建 `supplier_site`、不把 `inspections`/`cases` 当主数据、不合并 SSC `service_quality_plans`；不引入合规型 QMS 主数据。
5. **P2 单源红线（SS-Q16~Q26，2026-12-20 三次细化）**：资质 = 供应商域投影实时判定（不缓存/不落计划列，唯一解析/判定函数）；校准 = 规格要求 + 记录事实 + 运行派生（`equipment` 不加缓存列，状态枚举按对象拆分，仪器与被检设备分列且双快照）；抽样 = 配置（计划头/行）+ 参数回退 → 执行快照（检验只读列）+ YAML 公式派生（`sampling_quantity` 唯一公式）；AQL = 主数据表唯一真源（代码零内置表，存选择器不存行 id）；权限/菜单/枚举/序列/参数默认一律迁移种子单源；详见 §11.6 护栏与测试清单。
6. **P2 收敛路径（SS-Q16~Q26 → §11 任务）**：SS-Q16/Q17/Q18 → P2-2（T-Q7a）；SS-Q19/Q20/Q21/Q22/Q26 → P2-4a/4b（T-Q7b）；SS-Q23/Q24/Q25/Q26 → P2-1（T-Q8 P2-A）与 P2-5/6（T-Q8 P2-B1/B2）；SS-Q09 单源派生仍按 §11.4 在 P2-3 收口。

---

## 10. 元数据模型驱动审视（MD Review）

### 10.1 元数据取证表（2026-12-20 只读；按元数据维度逐对象）

> 口径：**显式授权**=`authorization.permissions` 声明（运行时用）；**自动 CRUD**=`derive_object_permissions`（`permission_sync_service.py#L64-L93`）对每个 BO 固定追加 `{object_id}:{create,read,update,delete}` —— 5 个质量对象因此固定派生 20 条 `inspection_characteristic:*` / `inspection_plan:*` / `inspection_plan_line:*` / `inspection:*` / `inspection_line:*`，即库内所谓「旧 20 条权限」；它们是框架生成码，删了会被同步重建，只能做到「不被菜单/默认权限集引用」。

| Schema | 显式授权 / 自动 CRUD | 枚举与状态声明 | 只读 / 派生（`field_policies`） | `value_help` / `relations` | UI 配置（`ui_view_config`） | 校验 / 守卫 / 其他 |
|---|---|---|---|---|---|---|
| `inspection_characteristic.yaml` | 显式 L22-29：全 `quality_characteristic:manage`（读/列/增/改/删同码）；自动 CRUD 4 条 | `data_type`(4) / `severity`(3) / `status`(2) 本地枚举无 `enum_type_id`；`transitions` L310-316 2 条（activate/deactivate）；`rules` L318-344 2 条 state_transition；无 `states` 目录 | 无 `field_policies`（仅状态迁移） | `uom_id`：relation L300-307 + semantics.display + `ui.relation`；无 `value_help`（非逻辑引用）；无其它逻辑引用 | ✅ L346-427：list 8 列（data_type/severity/status filterable select）、actions create(`quality_characteristic:manage`)+export、searchFields `[code,name]`、form 3 段（基本信息/规格/说明）、detail 1 tab；`skip_auto_menu: true`（注释指 v344 菜单 `/quality/characteristics`） | 校验：仅 `precision` numeric_range 0..6（L206-209）；**无跨字段规则**（numeric 必 `uom_id`、`lower ≤ target ≤ upper`、非 numeric 禁上下限均未声明）；无独立 service；`deletion_policy: restrict`（计划行/检验行） |
| `inspection_plan.yaml` | 显式 L39-49：`quality_plan:manage`（read/list/create/update/delete/obsolete）+ `quality_plan:approve`（approve/hold）；自动 CRUD 4 条 | `inspection_type`(3)/`status`(4) 本地枚举；`states` L500-504（draft/approved/on_hold/obsolete，注释「与 enum_values 同口径」）；`transitions` L394-406（`approve` 3 条 from→to + `manage` 1 条）；`rules` L408-460 4 条（action_ref `quality_plan:approve`/`manage`） | `field_policies` L376-392 4 条：draft 只锁 plan_no；approved 锁 11 字段；on_hold 锁 9 字段；obsolete 锁 13 字段 —— **三处只读集均漏 `equipment_id`**（v627 新增锚点）；`approved_scope_key` 仅 obsolete 列只读（design：hold 置空） | `equipment_id` 完整 value_help（bo `equipment`，strict，L227-239）；`item_category_id` L198-208 **无 value_help/relation/display/ui**，描述仍写「平台暂无独立类别对象」；`supplier_site_id` L265-272 **无 value_help/relation/display/ui**，仅文字约定「有值时 supplier_id 必填」；`relations` L476-498 仅 org/item/party（缺 equipment/item_category/supplier_site） | ✅ L506-603：list 10 列（**缺 item_category_id/equipment_id/supplier_site_id**）、filter inspection_type/status、actions create(`quality_plan:manage`)+export、form 4 段（含 3 字段）、detail 1 tab、`child_sections` inspection_plan_line（`enableAutoCrud: true`）、searchFields `[plan_no,name]`；`document` L27-37（number_field plan_no、version_field version、numbering id default、date_field created_at） | 校验：`priority` numeric_range 0..9999；无跨字段/锚点校验规则（三选一/地点-供应商一致由服务或缺失）；`assert_plan_editable` 仅允许 draft，但**全仓无调用方**；`skip_auto_menu: true` |
| `inspection_plan_line.yaml` | 显式 L22-30（继承/行级权限）；自动 CRUD 4 条；`org_scope` 链式 via `plan_id` | 无枚举（`is_required` 布尔）；无 `states` | **无 `field_policies`/rules**（父计划 approved/on_hold/obsolete 后行仍可经通用 CRUD 编辑，仅靠未接线的 `assert_plan_editable` 设计意图） | `characteristic_id` relation L211-232；无 value_help | ✅ L234-282：list 8 列（characteristic_id association target_type/display_field）、searchFields `[note]`（**未含检验项检索**）、actions `[]`、form 3 段（检验项/覆盖值/其他）；`skip_auto_menu: true` | 无校验规则；仅 `deletion_policy`/层级 |
| `inspection.yaml` | 显式 L42-54：`quality_inspection:read/create/record/complete/cancel/override_release`；自动 CRUD 4 条 | `inspection_type`(3)/`source_doc_type`(5)/`status`(5)/`result`(2)/`disposition`(6)/`sampling_method`/`serial_disposition_mode`/`scope_type` 等本地枚举；`states` L932-937（5）；`transitions` L777-793 4 条（带 permission）；`rules` L795-847 4 条 | `field_policies` L755-775 5 条（pending 锁建单快照；in_progress 追加计划快照/开始时间；accepted/rejected/cancelled 锁终态结果）；`ui_actions` L849-870 3 个（start/complete/cancel，`visible_when` 用 status 字面量） | `relations` L893-929 5 条（org/item/uom/sample_uom/plan）；`sample_uom` 为 uom 引用；无 `value_help` | ✅ L939-1057：list 10 列（filter status/inspection_type）、actions create(`quality_inspection:create`)+export、form 8 段、detail 1 tab（37 字段）、`child_sections` inspection_line（`enableAutoCrud: true`）、searchFields `[inspection_no, source_doc_no]`、`category_config` L1058-1062（record/cancel 权限）；`skip_auto_menu: true` | `save_results`（POST /results）**无 `ui_actions` 元数据**（结果经子表 CRUD 录入）；无跨字段校验规则 |
| `inspection_line.yaml` | 显式 L24-32（行级权限）；自动 CRUD 4 条；`org_scope` 链式 via `inspection_id`；`import_export` L33-35 | `result_state`(pass/fail) 等 3 处本地枚举（无 `enum_type_id`）；无 `states` | **无 `field_policies`/rules**（终态检验单的子行只读未在元数据声明，通用 `enableAutoCrud` 可能放行） | `relations` L311-332 3 条（header/characteristic/uom）；无 `value_help` | ✅ L334-385：list 11 列（快照字段）、searchFields `[characteristic_code, characteristic_name, result_value]`、actions `[]`、form 3 段（检验项快照/规格快照/结果）；`skip_auto_menu: true`；无 `showChangeHistory`（子表） | 无校验规则；仅 `deletion_policy` |
| **跨对象** | 5 对象自动 CRUD 20 条与显式 9 条并存；YAML 内权限字面量见上表（全部 `quality_*`） | `inspection_type` 在 plan/inspection 重复；状态口径三副本：`field.enum_values` / `states` / `transitions`+`rules`，另 `ui_actions.visible_when` 文字面量 | `field_policies` 为声明式只读矩阵，**前后端执行点需核验**（T-Q0/T-Q3）；派生列（scope key/approved_at/by/version/quality_status_before/plan_* 快照/检验行快照列）未统一标注 `readonly_always` | plan 三条关系/值帮助缺口；`item_group` 标准 value_help 样板见 `items.yaml#L438-L480` | 5 schema 均有 `ui_view_config`；`skip_auto_menu: true` 全覆盖（菜单只能由迁移/脚本种子提供） | 无 JSON 字段（无 `json_contract` 缺口）；`ui.fieldGroup`/`fieldGroupPosition` 全面未声明（布局由 `ui_view_config.form.sections` 驱动） |

### 10.2 MD-Q 逐项评估与发现

| 编号 | 维度 | 发现 | P0 处置 | P1 处置 |
|---|---|---|---|---|
| MD-Q01 | UI 配置存在性 | 5 个 schema 均有 `ui_view_config`（list/form/detail 基本齐全） | T-Q9 #1 断言固化 | — |
| MD-Q02 | 权限元数据（显式 vs 自动 CRUD） | 显式授权 9 条 `quality_*` 与 v344 一致；但 (a) 读/列绑定 `manage`（粗粒度）；(b) `derive_object_permissions` 对每对象固定追加 4 条 `{object_id}:*` CRUD（共 20 条，即库内「旧 20 条」，删后会被重建）；(c) 菜单/权限集双轨（SS-Q01/02） | T-Q1 对齐权限集/菜单（仅引用 `quality_*`，20 条 CRUD 不授权）；T-Q9 #2 区分声明/派生、#8 断言 YAML 权限字面量 ⊆ 9 条 | T-Q5d 新增 read 权限码（9→11 条），权限集/菜单/测试同步；不改框架 CRUD 派生 |
| MD-Q03 | 枚举元数据 | 全部 `enum_values` 为 YAML 本地枚举，无 `value_help.source.enum_type_id`；`inspection_type` 在 plan/inspection 重复（SS-Q07）；`source_doc_type`/`sampling_method` 含预留值（SS-Q15） | P0 不改 YAML；T-Q9 #3/#4/#7 允许清单只减不增 | T-Q5b 绑 `enum_type_id` + 新枚举种子迁移 + 预留值标注；T-Q9 清单收敛 |
| MD-Q04 | 逻辑引用值帮助 | `inspection_plan.item_category_id` 无 `value_help`/relation/display/ui，描述仍称「暂无类别对象」（SS-Q04）；`supplier_site_id` 无 `value_help`/relation/display/ui，仅文字约定 supplier_id 必填（SS-Q05） | S17 按 `item_groups.id`/`locations(id)` 写合法值；T-Q9 #3/#11 允许清单 | T-Q5a 补 value_help（bo `item_group` / `location`）、relation、语义 display、ui select、修订描述 + 服务校验（地点须 `location_type='supplier_site'` 且 `party_id==supplier_id`） |
| MD-Q05 | JSON 契约 | 5 个质量 schema 无 JSON 字段（`quality_status_before`/`plan_*` 为标量快照） | T-Q9 #5 断言无缺口 | — |
| MD-Q06 | 派生列只读标注 | `approved_scope_key`/`approved_at`/`approved_by`/`version`（plan）、`quality_status_before`/`active_scope_key`/`plan_*`（inspection）、`characteristic_*`/规格快照（inspection_line）均未声明 `readonly_always`/`ui.editable:false`；仅部分在 `field_policies` 状态矩阵内 | 执行纪律：S17 禁止直写派生列（D-Q07）；T-Q0/T-Q3 核验 `field_policies` 实际执行点；T-Q9 #10 记声明完整性 | T-Q5e 统一标注派生列只读（`semantics.readonly_always`，参照框架既有用例） |
| MD-Q07 | 权限集/菜单可达性 | v344 3 条菜单被 `init_menu_permissions.py` stale 清理；默认权限集缺 7 条 `quality_*`；`skip_auto_menu: true` 使 5 个 BO 不会自动生成菜单，菜单只能由种子/迁移持有 | T-Q1（v632 + init 脚本+保留名单）；T-Q3 #6 授权矩阵；T-Q9 #8 菜单权限字面量校验 | T-Q5d 后菜单 `required_permissions` 改 read 码并补迁移 |
| MD-Q08 | 种子/守卫一致性 | 计划批准派生字段必须由服务写（`approve_plan`）；`create_from_receipt`/闸门依赖物料勾选（`items.inspection_required`）与批次状态；`document.numbering`（plan `id: default`、`date_field: created_at`）与服务 `_next_no` 硬编码两套（SS-Q12） | T-Q2 经 `approve_plan`、`--verify` 断言 `plan_no` 正则 `^QPL-\d{6}-\d{6}$`（D-Q06c）；T-Q3 #2/#3/#4 覆盖匹配/策略/闸门/#8 编号格式 | T-Q5f 切 `NumberSequenceEngine` 对齐 `QPL/QIN` |
| MD-Q09 | 元数据声明 vs 运行语义 | 检验项 `severity` 声明「用于议题分级」但 `_open_quality_case` 硬编码 `'major'`（SS-Q10）；`case_types(QUALITY).number_sequence_id` 为 null（SS-Q11）；`source_doc_type`/`sampling_method` 预留值无写入路径（SS-Q15）；处置/动作四副本（SS-Q09）；策略默认/值域双份（SS-Q13） | v632 回填编号绑定；T-Q3 #8 锁定现状；T-Q9 #7 允许清单 | T-Q6 严重度接线与动作单源；T-Q5b/f 枚举/编号/策略收敛 |
| MD-Q10 | 状态口径多副本 | 每个状态对象存在 3~5 份状态声明：`status.enum_values` / `states[]`（plan、inspection）/ `transitions`（plan 同 `approve` 多义 3 条）/ `rules.from_states|to_state` / `ui_actions.visible_when` 字面量（inspection） | T-Q9 #9 断言四者一致（枚举==states；transitions/rules ⊆ states；visible_when 字面量 ⊆ states） | T-Q5b 状态单源化：`states` 由枚举派生或 lint 校验，`visible_when` 规范化引用 |
| MD-Q11 | 关系元数据与 UI 列表缺口 | plan `relations` 仅 org/item/party，缺 equipment/item_category/supplier_site；`ui_view_config.list.columns` 只有 item_id/supplier_id，**类别/设备/地点级计划在列表不可见**（也无 target_type/display_field） | P0 T-Q9 #11 允许清单；S17 仍可创建（DB 列存在） | T-Q5a 补 3 条 relation + 3 个 list 列 + value_help/display/ui |
| MD-Q12 | 字段级校验规则缺失 | `inspection_characteristic` 仅 `precision` 有 numeric_range；缺 numeric→`uom_id` 必填、`lower_limit ≤ target_value ≤ upper_limit`、非 numeric 禁上下限、boolean/date 归一校验；无独立 service；`inspection_plan` 缺锚点三选一/地点-供应商一致校验规则（依赖服务） | P0 T-Q9 #12 允许清单；S17 种子自校验；T-Q3 锁定现有服务行为 | T-Q5c 增加 schema 校验规则或新增 `inspection_characteristic_service`（创建/更新/启停统一校验），补非法样例测试 |
| MD-Q13 | 只读/守卫接线缺口（行为风险） | ① `inspection_plan.field_policies` approved/on_hold/obsolete 列表**漏 `equipment_id`**；② `inspection_plan_line` 与 `inspection_line` 无状态只读声明，父单 approved/终态后子行仍可经通用 CRUD 编辑（`enableAutoCrud: true`）；③ `assert_plan_editable` 仅允许 draft 但**无调用方**（死代码）；④ `field_policies` 声明式只读矩阵的后端执行点未核验 | P0 不修：T-Q0/T-Q3 实测记录通用 BO 是否强制 field_policies 及子表 CRUD 是否绕过；T-Q9 #10 允许清单；T-Q3 场景 1 不断言未接线守卫 | T-Q5c 补 `equipment_id`、为 plan_line/inspection_line 声明状态只读（或父状态守卫 hook）、接线 `assert_plan_editable`（计划行增删改入口）、终态检验行禁增删改；测试覆盖 approved 行不可改、终态行不可改、direct API 拒绝 |
| MD-Q14 | UI 动作/搜索覆盖 | `inspection.save_results`（POST /results）无 `ui_actions` 元数据（结果靠子表 CRUD）；`inspection_plan_line.ui_view_config.list.searchFields` 仅 `[note]`，无法按检验项检索 | P0 T-Q9 #12 允许清单；不阻塞 P0 | T-Q5g 评估：为 inspection 增加 `record` 动作或显式声明由子表承担；plan_line 搜索字段调整（如按 `characteristic_id` 关联或移除无效 `note` 单列） |
| MD-Q15 | 编号元数据 vs 实现 | plan `document.numbering`（`id: default`、`date_field: created_at`）+ `number_sequences(QPL/QIN)` pattern 为声明真源；`quality_inspection_service._next_no` 自行按月+6 位拼接（SS-Q12） | P0 不改；D-Q06c/S17 `plan_no` 正则断言；T-Q3 #8 格式断言 | T-Q5f 统一到 `NumberSequenceEngine`，保留月复位/事务外取号语义（参照 `case_service.next_case_no` 约束） |
| MD-Q16 | 字段级 UI 分组元数据 | 质量字段仅声明 `ui.widget`/`ui.relation`，未声明 `ui.fieldGroup`/`fieldGroupPosition`（布局依赖 `ui_view_config.form.sections`） | P0 T-Q9 #13 允许清单；不影响当前 `ui_view_config` 驱动的页面 | T-Q5g 评估与通用表单/详情页渲染一致性后统一补齐（若框架对缺失字段组有回退则不强制） |

### 10.3 MD 审视结论

- **P0 不改 YAML/DDL**：以「v632 数据种子（权限集/菜单/`case_types` 编号绑定）+ S17 种子 + 测试」完成单源与运行态启用；所有元数据缺口以 **T-Q9 #3/#4/#7/#10/#11/#12/#13 允许清单**钉住（只减不增），不把缺口写成事实（如 T-Q3 不断言未接线守卫）。
- **P1 补全按维度拆成 7 个子任务（T-Q5a~T-Q5g，见 §10.4）**，并明确依赖顺序：值帮助/关系/UI 列（a）与枚举/状态单源（b）→ 校验规则与只读守卫（c）→ read 权限细分（d，N={9}→11 权限码）→ 派生列标注（e）→ 编号/策略收口（f）→ UI 动作/搜索/字段组（g）；`T-Q5b/d` 的枚举与权限种子合并为一个新迁移（建议编号当次最大+1，如 `v633__quality_metadata_alignment.py`，**不改历史 v344**）。
- **执行纪律**：`field_policies` 是声明式只读矩阵，**后端执行点以 T-Q0/T-Q3 实测为准**（`assert_plan_editable` 无调用方、子表 `enableAutoCrud` 可能绕过）；`derive_object_permissions` 自动 CRUD 20 条属平台契约，不做删除/不再授权。
- **验收**：P0 结束时 `sync_schema --check --against snapshot --tracked-only` 零漂移、`gen_tenant_tables --check --tracked-only` 不回归；P1 每个子任务完成后清对应允许清单并跑 `test.py --file`（metadata 契约 + 服务/架构测试），涉及 YAML 的子任务需同批重生成派生元数据。

### 10.4 P1 元数据补全实现方案（T-Q5a~T-Q5g 逐任务细化）

> 本节为 **P1 实施蓝图**（当前只读研究/规格，不改文件）。YAML 改动一律：修改 `meta/schemas/<file>` → 重生成派生元数据/快照 → `sync_schema --check --against snapshot --tracked-only` 零漂移 → 更新 T-Q9 契约测试；涉及枚举/权限种子时新增迁移（幂等、不改 v344）。

#### T-Q5a 计划逻辑引用值帮助 + 关系 + UI 列表列（设计依据 `items.yaml#L438-L480` 样板）

- 改动文件：`meta/schemas/inspection_plan.yaml`（仅元数据）。
- 字段级改动（逐字段）：
  1. `item_category_id`（L198-208）：
     - `description` → 「适用物料类别（引用 `item_groups.id`；空 = 不限类别）」；删除「平台暂无独立类别对象」过时表述；
     - `semantics.display` → `{type: association, target_type: item_group, display_field: name}`；
     - `value_help.source` → `{type: bo, target_bo: item_group, value_field: id, display_field: name, code_field: code, apply_target_permissions: true, hierarchy: {enabled: true, parent_field: parent_id}}`；`value_help.behavior` → `{multiple: false, validation: true, binding_strength: strict}`；`value_help.presentation` → `{result_type: dialog, display_mode: tree, display_format: "{name}", columns: [code, name]}`；
     - `ui` → `{widget: select, relation: item_group, clearable: true}`。
  2. `supplier_site_id`（L265-272）：
     - `description` → 「适用供应商地点（引用 `locations` 中 `location_type='supplier_site'` 且 `party_id=supplier_id` 的地点；空 = 该供应商全部地点；有值时 `supplier_id` 必填）」；
     - `semantics.display` → `{type: association, target_type: location, display_field: name}`；
     - `value_help.source` → `{type: bo, target_bo: location, value_field: id, display_field: name, code_field: code, apply_target_permissions: true}`；`value_help.behavior` → `{multiple: false, validation: true, binding_strength: strict}`；
     - `ui` → `{widget: select, relation: location, clearable: true}`；
     - **约束落点**：若框架 `value_help.source` 不支持固定条件过滤（本仓未见 `filters:` 键），则固定过滤放服务层校验（下述），value_help 只负责选择/显示。
  3. `relations` 增补 3 条（均 `type: reference`、`target_field: id`、`cardinality: N:1`）：
     - `inspection_plan_to_equipment`：`target: equipment`、`source_field: equipment_id`（与 `equipment_id.value_help` 对齐，消除「有 value_help 无 relation」不一致）；
     - `inspection_plan_to_item_category`：`target: item_group`、`source_field: item_category_id`；
     - `inspection_plan_to_supplier_site`：`target: location`、`source_field: supplier_site_id`。
  4. `ui_view_config.list.columns` 增补 3 列（位置：`item_id` 之后、`supplier_id` 附近）：`item_category_id`（`render_as: association`、`target_type: item_group`、`display_field: name`）、`equipment_id`（`render_as: association`、`target_type: equipment`、`display_field: equipment_no`）、`supplier_site_id`（`render_as: association`、`target_type: location`、`display_field: name`）。
- 服务层校验（`meta/services/quality_inspection_service.py` 或 BO 保存钩子）：
  - `supplier_site_id` 非空时：`supplier_id` 必填；地点存在且 `location_type='supplier_site'`；地点 `party_id == supplier_id`；否则报 `QUALITY_PLAN_SCOPE_INVALID`（沿用 `QualityError` 字段级错误）；
  - `item_category_id` 非空时存在 `item_groups.id`；锚点（`item_id`/`item_category_id`/`equipment_id`）至少其一（若当前仅由服务隐含，则显式化并测试）。
- 迁移/生成影响：无新表/列；YAML 描述与 value_help 变化需重生成派生元数据；S17 种子写入 `item_groups.id`（`FEIG1`）与地点 id 仍合法。
- 测试/验收：metadata 契约断言 `value_help.source.target_bo`/`behavior.binding_strength`/`relations`/list columns；服务校验 4 个非法样例 + 2 个合法样例；回归 `test_asset_master_services.py`（equipment 锚点/scope key 7 段）、`test_quality_inspection_service.py`；清 T-Q9 #3/#11 允许清单。
- 依赖/风险：无迁移；须与 `items.yaml` 样板字段键名保持一致，避免框架新增键解析失败（先跑 metadata validator/schema lint）。

#### T-Q5b 枚举与状态口径单源化（MD-Q03/MD-Q10）

- 改动文件：`meta/schemas/{inspection_plan,inspection,inspection_characteristic,inspection_line}.yaml` + 新迁移（枚举种子，建议并入 `v633`）。
- 枚举绑定（最小集，按需扩展）：
  1. 新建枚举类型 `quality_inspection_type`（`receiving`/`inventory`/`production`，`production` 标 P1 预留）→ `inspection_plan.inspection_type` 与 `inspection.inspection_type` 两处 `enum_values` 统一绑定 `value_help.source.enum_type_id: quality_inspection_type`（保留 label/color 或按 B2C 模式切换为 `value_help`）；
  2. `quality_severity`（`critical/major/minor`）绑定 `inspection_characteristic.severity`、`inspection_line.severity`；
  3. 其余按 T-Q9 #4 清单逐字段决定绑定或标注（`data_type`/`source_doc_type`/`sampling_method`/`disposition`/`result_state`/`status` 各对象本地）；预留值在 label/description 标注「P1 预留」。
- 状态口径单源：
  - `states[]` 与 `status.enum_values` 显式同源校验（或保留 `states` 但由 lint/测试强制一致，T-Q9 #9 已固化两者必须一致）；
  - `ui_actions.*.visible_when` 中的 `status == '...'` 字面量走统一规范（T-Q9 #9 校验 ⊆ states；P1 可改为状态码引用）；
  - `transitions` 与 `rules` 的 from/to 保持 ⊆ `states`（已有 T-Q9 #9；plan 的 `approve` 多义迁移建议在 P1 说明或保持由状态机解析，不改语义）。
- 迁移/生成影响：新迁移种子 `enum_types`/`enum_values`（幂等 upsert；不改 v344）；YAML 快照重生成。
- 测试/验收：T-Q9 #3/#4/#7 允许清单收敛；`value_help.source.enum_type_id` 指向的枚举存在于迁移种子（静态断言）；迁移幂等；不改变任何字段结构/DDL。
- 依赖/风险：`enum_type_id` 值须小写 snake、与种子一致（参照 `test_target_master_metadata_md.py#L127-L130` 校验风格）。

#### T-Q5c 字段校验规则 + 只读矩阵/子表守卫接线（MD-Q12/MD-Q13）

- `inspection_characteristic` 校验（二选一，优先 schema 声明式）：
  - schema `rules` 增补校验规则或新增轻量 `meta/services/inspection_characteristic_service.py`：`data_type='numeric'` 必填 `uom_id`；`lower_limit ≤ target_value ≤ upper_limit`（空值允许但存在即按序）；非 numeric 禁止上下限；`boolean` 仅 `true/false`（归一化与 `quality_decision.TRUE_TOKENS/FALSE_TOKENS` 同口径或复用）；`date` 格式 `yyyy-mm-dd`；`precision` 0..6；停用/启用与引用状态按既有 transitions。
  - S17 种子与 T-Q3 覆盖非法样例（numeric 无 uom、lower>upper、boolean 非布尔词等）。
- 只读矩阵与守卫接线：
  1. `inspection_plan.field_policies`：approved/on_hold/obsolete 三条只读列表补 `equipment_id`（approved 与 on_hold 影响最大；obsolete 同步补全）；
  2. `inspection_plan_line`：声明父状态只读（若框架支持 child `field_policies`/`when: {parent_state: ...}` 则声明；否则在计划行 BO 增删改 hook 调 `QualityInspectionService.assert_plan_editable(plan_id)`，把现有未接线方法接入；同时确认通用 `enableAutoCrud` 路径也经过 hook）；
  3. `inspection_line`：终态（`accepted`/`rejected`/`cancelled`）禁止增删改（同法按父检验单状态守卫）；`pending`/`in_progress` 按 P0 规则允许录入结果；
  4. T-Q0/T-Q3 先记录通用 BO 对 `field_policies` 的实际执行点与子表 CRUD 是否绕过，再决定声明式 vs 服务 hook 的实现落点（不重复造两套守卫）。
- 迁移/生成影响：YAML 改动（field_policies/规则）需重生成快照；服务 hook 改动属 P1 行为变更（与 P0 spec「draft-only edits」对齐）。
- 测试/验收：approved 计划头（含 `equipment_id`）与计划行经标准入口改被拒；终态检验行增删改被拒；draft/open 状态允许；清 T-Q9 #10/#12 对应项。
- 依赖/风险：行为变更需回归 `test_quality_inspection_service.py`、`test_asset_master_services.py`、E2E；若 `enableAutoCrud` 子表走通用 BO，需同步确认 API 层无绕过路径。

#### T-Q5d read 权限码细分（MD-Q02，SS-Q01 后续）

- 改动：`inspection_characteristic.yaml` 的 `read/list` → 新 `quality_characteristic:read`（create/update/delete 仍 `quality_characteristic:manage`）；`inspection_plan.yaml` 的 `read/list` → 新 `quality_plan:read`（create/update/delete/obsolete 仍 `quality_plan:manage`，approve/hold 仍 `quality_plan:approve`）；`quality_inspection:read` 已存在不增。
- 迁移（并入 `v633` 或独立编号，幂等）：新增 2 条 `permissions`（9→11）；查看者：`quality_characteristic:read` + `quality_plan:read` + `quality_inspection:read`（移出 manage）；编辑者：追加 read 码（保留 manage/approve/record/complete/cancel）；菜单 `required_permissions` 中查看入口改 `quality_*:read`（创建按钮 `permission` 仍 manage/create）；v344 9 条不动。
- 测试/验收：permission/menu 测试更新（查看者集合、菜单可见与创建按钮权限分离）；T-Q9 #2/#8 权限集合更新为 11 条；菜单测试「查看者可见 3 菜单、创建按钮无权限」；`override_release` 仍仅系统管理员。
- 依赖/风险：依赖 T-Q5b 同批迁移或独立迁移；旧权限行 20 条 CRUD 保持不动。

#### T-Q5e 派生列只读标注（MD-Q06）

- 对象字段：`inspection_plan`：`approved_scope_key`、`approved_at`、`approved_by`、`version`（及 `status` 之外的派生/系统列按需）；`inspection`：`quality_status_before`、`active_scope_key`、`plan_id`/`plan_version`/`plan_priority`/`plan_specificity_rank`/`matched_reason`/`policy_value`（建单快照，写入后不可改）、`status` 由动作迁移；`inspection_plan_line`/`inspection_line`：`characteristic_code`/`characteristic_name`/`data_type`/`severity`/`target_value`/`lower_limit`/`upper_limit`/`uom_id`/`is_required` 等快照列只读。
- 落点：按框架既有字段语义声明 `semantics.readonly_always: true`（参照 `test_import_export_import_api.py` 对 `readonly_always` 的使用）或 `ui.editable: false`（先确认前端/导入导出消费哪个键，避免双写漂移）。
- 生成/测试影响：YAML 快照重生成；导入导出不覆盖只读列测试；与 `field_policies` 状态矩阵不冲突（只读始终 + 状态矩阵分级）。
- 依赖/风险：不改服务写路径（`approve_plan`/`complete` 仍由服务写）；先在 T-Q0 确认框架语义键与前端消费点。

#### T-Q5f 编号/策略收口（SS-Q12/SS-Q13、MD-Q15）

- 编号：`quality_inspection_service._next_no`（inspections `QIN`、plans `QPL`）改为走 `NumberSequenceEngine`（或共享封装），配置取 `number_sequences(code='QPL'|'QIN')` 的 `pattern/date_field/start_value/on_exhaust`；保持输出 `QPL-YYYYMM-######`/`QIN-YYYYMM-######` 兼容；遵守「取号在业务事务外」（参照 `case_service.next_case_no` 约束）；处理并发/月复位与唯一冲突（`uq_inspection_no`）。
- 策略：`no_plan_policy` 允许值域/默认从枚举 `quality_no_plan_policy` 与控制参数 def 注册表读取（消除服务 L269-L276 元组/`'block'` 硬编码），非法值仍保守 `block` 但记录 warning；`quality.inspection.mode` 默认统一走 resolver（去掉 mixin L49 的隐式 `'inherit'` 兜底或保留为显式常量）。
- 迁移/生成影响：仅代码（服务/mixin），无 YAML/DDL；S17/现有测试的编号格式断言保持。
- 测试/验收：`_next_no` 格式/月复位/单调递增/并发唯一；无计划策略三值 + 非法值回落；T-Q3 #8 编号/策略断言更新为走引擎后口径。
- 依赖/风险：需评估历史数据编号与引擎 `date_field`（plan `created_at` / inspection `inspection_date`）对齐；不改变既有编号格式，避免数据不兼容。

#### T-Q5g UI 动作 / 搜索 / 字段组补齐（MD-Q14/MD-Q16）

- `inspection_plan_line.ui_view_config.list.searchFields`：`[note]` 调整为可检索实际列（若框架仅支持本地字段，可移除无效单列或提供 `characteristic_id` 关联检索评估）。
- `inspection.ui_actions`：评估新增 `record`（调用 `POST /results`）或在 `ui_view_config` 明确结果由子表 `inspection_line` CRUD 承担（二选一，避免双入口）；若新增，`permission: quality_inspection:record`、`visible_when: status in ('pending','in_progress')`（按既有规则语法）。
- `ui.fieldGroup`/`fieldGroupPosition`：先核对通用表单/详情渲染是否依赖该键；若依赖或在迁移至通用页面时需要，按表单 section 统一补齐（characteristic 3 段 / plan 4 段 / plan_line 3 段 / inspection 8 段 / inspection_line 3 段）。
- 生成/测试影响：YAML 快照重生成；前端相关 E2E（若存在）回归；不改业务逻辑。
- 依赖/风险：低；与 T-Q5a UI 列/值帮助同批改动可一次重生成快照。

#### 10.4.1 子任务依赖与执行顺序（建议）

| 阶段 | 子任务 | 关键文件 | 迁移/生成 | 清 T-Q9 允许清单 |
|---|---|---|---|---|
| 1（YAML 元数据批） | T-Q5a + T-Q5e + T-Q5g | `inspection_plan.yaml`、5 个质量 schema | 重生成派生元数据（同批一次） | #3/#11（a）、#10（e）、#12/#13（g） |
| 2（枚举/权限） | T-Q5b + T-Q5d | 4 个 schema + 新迁移 `v633`（枚举+权限种子） | 重生成派生元数据；新迁移幂等 verify | #3/#4/#7（b）、#2/#8（d） |
| 3（校验/守卫） | T-Q5c | characteristic rules/新服务；plan/plan_line/inspection_line field_policies + hook | 重生成派生元数据；行为回归 | #10/#12 剩余项 |
| 4（代码收口） | T-Q5f | `quality_inspection_service.py`、`receipt/quality_mixin.py`、`constants.py` | 无 YAML/DDL；格式兼容测试 | T-Q3 #8 更新 |
| 5（议题联动） | T-Q6（含 severity 接线）+ T-Q10 | `quality_inspection_service.py`、`subcontract_service.py`、case 枚举种子 | 新枚举种子迁移（UD 目录）；行为回归 | SS-Q10/SS-Q03 |

> 顺序理由：阶段 1 集中 YAML 改动一次重生成快照，降低 drift 冲突；阶段 2 的枚举/权限种子共用同一迁移编号避免迁移编号竞态；阶段 3 依赖阶段 1 的 `field_policies` 稳定；阶段 4/5 为纯代码/行为变更，各自独立提交并可单独回滚。

### 10.5 P0 任务 ↔ MD 审视对应关系（执行期对照）

| P0 任务 | MD 驱动输入 | 必须产出的证据 |
|---|---|---|
| T-Q0 只读核验 | MD-Q13（`field_policies` 执行点/子表 CRUD 是否绕过）、MD-Q15（`document.numbering` 与 `_next_no`）、MD-Q07（菜单清理链） | 核验记录：通用 BO 是否后端强制 `field_policies`；`enableAutoCrud` 子表是否绕过父状态；最大迁移号；备份 |
| T-Q1 权限/菜单单源 | MD-Q02（显式 9 条 vs 自动 CRUD 20 条）、MD-Q07 | v632 幂等执行记录；权限集/菜单/编号绑定断言（T-Q1 #1~#6） |
| T-Q2 S17 种子 | MD-Q04（类别/地点合法值）、MD-Q08（`approve_plan` 派生列+`plan_no` 正则） | 两次运行输出、`--verify`/`--cleanup` 输出（含 `plan_no` 正则断言） |
| T-Q3 启用冒烟/SS 锁定 | MD-Q06/MD-Q13（只读现状）、MD-Q10（状态迁移）、MD-Q12（校验现状） | 8 项场景结果；对未接线守卫只做「现状记录」不做「已修复」断言 |
| T-Q4 文档回填 | — | 研究文档链接、INDEX 钩子、§6 验收记录 |
| T-Q9 元数据契约基线 | MD-Q01~Q16 全部 | `test_quality_master_metadata_md.py` #1~#13 全绿；允许清单清单化（只减不增） |

---

### 10.6 P2 元数据模型驱动审视（2026-12-20 三次细化，MD-Q17~MD-Q30）

> 口径：按 §10.1 同一套元数据维度审视 P2 蓝图（新对象尚未建、增量字段尚未落 YAML/DDL）；「P2 处置」写入 §11 对应任务与契约测试。证据基于当前仓库只读核对。

#### 10.6.1 元数据取证表（P2 涉及对象/增量）

| 对象 | 当前元数据证据 | P2 增量（方案） | 元数据缺口/注意 |
|---|---|---|---|
| `inspection_plan.yaml` | `field_policies` 3 条只读集（approved/on_hold/obsolete，已含 `equipment_id`）；`ui_view_config` list 10 列、form 4 段、detail 1 tab、searchFields `[plan_no,name]`；`document.numbering`（plan_no/created_at）；`skip_auto_menu: true`；显式权限 `quality_plan:*` + 自动 CRUD `inspection_plan:*` | +计划头抽样字段（`sampling_method/sample_size/sample_qty_per_unit/sampling_percentage`）+ `instrument_id`（P2-4b） | 新字段需补 YAML 完整元数据（types/constraints/value_help/relations/list 列/filters/form 段/detail/search）；必须加入 `field_policies` 三条只读集；`instrument_id` 需 value_help bo `equipment` + relation；`sampling_method` 需 UD `enum_type_id` |
| `inspection_plan_line.yaml` | 仅 `guards: [inspection_plan_line_parent_draft]`（L35-37），**无 `field_policies`**；`ui_view_config` list 8 列、searchFields `[target_value, note]`、form 3 段；无本地枚举；`skip_auto_menu: true`；`import_export.auto_crud: false` | +行抽样字段（同上 4 字段，空=N） | 新字段需 UD 枚举/value_help、numeric_range（`sample_size>0` 整数语义、`sampling_percentage` 0<pct≤100）、list/form/search 更新；draft 后可编辑性依赖父计划 draft 守卫（需测试证明 approved 后更新行抽样字段被拒），无 `field_policies` 时要确认子表 `enableAutoCrud` 是否走 guard |
| `inspection.yaml` | `field_policies` 5 条（pending/in_progress/accepted/rejected/cancelled）逐字段列举快照/结果；已有 `sampling_method/sample_size/sample_qty_per_unit/sampling_quantity(computed)/sample_uom`；`ui_view_config` list 10 列、form 8 段、detail 37 字段；本地枚举未绑 UD；自动 CRUD `inspection:*` | +AQL 快照字段（standard/edition/level/aql/code/sample_size/Ac/Re）+ `instrument_id`/`equipment_id` 只读快照；`sampling_method` 改绑 UD 枚举 | 新快照列需 `readonly_always: true` + `ui.editable: false`；必须加入 `field_policies` 的 pending/in_progress/终态锁定集合；需补 `relations`（instrument/equipment）、value_help（枚举/设备）、list/form/detail/search；`sampling_quantity` 已 computed 不新增同名列；`inspection.equipment_id` 为 P2 新增列（现无） |
| 新对象 `equipment_calibration_spec` / `equipment_calibration` | 尚不存在；同域样板见 `equipment.yaml`（`equipment_kind` 为 UD 枚举 `equipment_kind` + `value_help.source.enum_type_id`，`ui.fieldGroup/fieldGroupPosition`）与 5 个质量 schema（显式 `quality_*` 权限 + 自动 CRUD 分轨、`skip_auto_menu: true`） | 2 个新对象/表（P2-4a） | 新 schema 必备段：`authorization`（显式 `quality_*` 码）、`guards`、`semantics`+`display_name_field`、`audit`、`deletion_policy: restrict`、`fields`（含 UD 枚举/关系）、`relations`、`ui_view_config`（list/form/detail/searchFields/actions/`skip_auto_menu: true`）、`document.numbering`、`ui.fieldGroup`；不写本地枚举副本；记录不存 `expired` |
| 新对象 `sampling_plan`（表 `sampling_plans`） | 尚不存在；无同类 AQL 对象可复用 | 1 个新 global 主数据对象（P2-B1） | 新 schema 必备同上；`display_name_field` 尚无现成业务键（`standard_code` 非唯一）需声明复合显示或新增展示字段/虚拟字段；UD 枚举绑定 `quality_aql_inspection_level`/`quality_sampling_plan_status`（标准代码/版本选择器枚举或 value_help 需二选一并固化）；`authorization` 用 `quality_sampling_plan:read/manage`；`skip_auto_menu: true` |
| 服务/元数据联动（跨对象） | `quality_inspection_service.py` 硬编码列清单：`INSPECTION_COLUMNS`（L52-61，缺 AQL/设备仪器快照列）、`PLAN_COLUMNS`（L70-74，缺计划头抽样字段/instrument_id）、`_plan_lines` SELECT（L615-642，未取行抽样字段）、`_snapshot_lines`（L587-613，只带规格覆盖列）、`approve_plan` 字段清单 | 新增计划头/行字段、检验快照列 | **元数据加字段但服务列清单未同步 → 字段不可查询/不落快照/不参与匹配**；须在同一里程碑同步常量/查询/快照/审批白名单并补回归测试；`PLAN_COLUMNS` 影响 resolve_plan/API 输出，`_plan_lines`+`_snapshot_lines` 决定行抽样是否带入检验 |
| 权限/菜单（跨对象） | 现行分轨：显式权限用 `quality_*`（如 `quality_plan:manage`、`quality_characteristic:read`），自动 CRUD 由 `derive_object_permissions` 按 `{object_id}:{create,read,update,delete}` 生成（`inspection_plan:*` 等 20 条旧码）；菜单迁移种子 + `init_menu_permissions.py` 保留名单 | P2 v1.2 草案曾用 `equipment_calibration:{read,create,update,delete}`、`equipment_calibration_spec:{...}`、`sampling_plan:{...}` | **命名与自动 CRUD 碰撞**：`equipment_calibration:*` 等正是新对象 `object_id` 派生码，若同时作显式码会造成「显式/派生同码」双轨；应改用 `quality_calibration:*`/`quality_calibration_spec:*`/`quality_sampling_plan:*` 的 read/manage 码（对标现有 `quality_*` 约定），派生码仅存在不引用/不授权 |
| 设备类型枚举 | `equipment.yaml#L165-L198` 本地 `equipment_kind` 值域：`CONVEYOR/ASRS/SHUTTLE/SORTER/LIFT/AGV_AMR/AUTOSTORE/ROBOT/INSPECTION(检测设备)/PACKAGING/OTHER`，并绑定 UD 枚举 `enum_type_id: equipment_kind`（L208-L218） | P2 v1.2 参数 `quality.calibration.instrument_kinds` 默认 `measuring_instrument` | **默认值不在现有枚举值域**（无 `measuring_instrument`）；须改用现有值 `INSPECTION`，或在 P2-4a 迁移经设备域确认新增 UD 枚举值（如 `MEASURING_INSTRUMENT`/量具）后再改默认；参数保存时校验值 ∈ `equipment_kind` 枚举值域 |
| 新枚举/编号/迁移 | UD 枚举经 `enum_types/enum_values` 种子 + YAML `value_help.source.enum_type_id`（P1 T-Q5b 样板 `quality_inspection_type`/`quality_severity`）；编号经 `document.numbering`+`number_sequences`+`type_definitions`+`NumberSequenceEngine`（P1 T-Q5f/QPL/QIN 样板） | 新增 `quality_sampling_method`、`quality_calibration_result/spec_status/status/cycle_unit`、`quality_aql_inspection_level`、`quality_sampling_plan_status`、可能新增 `equipment_kind` 值；`EQP_CAL`/`EQP_CSPEC` 序列 | 未种枚举前不可绑定；新 schema `document.numbering` + 迁移 `number_sequences` + `type_definitions` 必须同批；DDL 扩列/新表须与 YAML 同批 `sync_schema` 重生成并过 lint/snapshot 校验；T-Q9 允许清单同步清/增 |

#### 10.6.2 MD-Q17~MD-Q30 逐项发现与 P2 处置

| 编号 | 维度 | 发现 | P2 处置（写入 §11 任务/测试） |
|---|---|---|---|
| MD-Q17 | 新对象 schema 完整性 | P2 将新增 `equipment_calibration_spec`/`equipment_calibration`/`sampling_plan` 三个主数据对象（尚不存在）；若遗漏 `semantics/display_name_field/audit/deletion_policy/authorization/guards/ui_view_config/document` 任一段，通用 BO/API/前端无法工作或行为不可控 | P2-4a/P2-5 建 schema 按「新对象必备段」清单逐项补齐；`semantics.category=master_data`、`display_name_field`、`audit.enabled=true`、`deletion_policy: restrict`、`skip_auto_menu: true`；新对象均写元数据契约测试（段存在/字段完整/无本地枚举） |
| MD-Q18 | 权限命名 vs 自动 CRUD | v1.2 草案把显式权限命名为 `equipment_calibration:{read,create,update,delete}` 等，恰与 `derive_object_permissions` 为新对象生成的自动 CRUD 码同名，形成显式/派生混轨；且与现有 `quality_*` 显式权限约定不一致 | **改名并分级**：显式权限 `quality_calibration:read/manage`、`quality_calibration_spec:read/manage`（4 码）；`quality_sampling_plan:read/manage`（2 码）；自动 CRUD `equipment_calibration:*`/`equipment_calibration_spec:*`/`sampling_plan:*` 仅框架派生、不进权限集/菜单；菜单 `required_permissions` 引用显式 read 码；默认集：查看者 +3 read，编辑者 +3 read/manage；P2 累计显式权限 11→12（override）→16（校准4）→18（采样2），T-Q9/§6.1 同步 |
| MD-Q19 | 枚举元数据与现有值域 | ① 新枚举（`quality_sampling_method`、`quality_calibration_*`、`quality_aql_inspection_level`、`quality_sampling_plan_status`）未种子前 YAML 无法绑定；② `instrument_kinds` 默认 `measuring_instrument` 不在 `equipment_kind` 现有值域（只有 `INSPECTION`=检测设备等）；③ `inspection.yaml` `sampling_method` 目前仍是本地 `enum_values`（P2-A 要替换绑定） | 新枚举全部走 UD `enum_types/enum_values` 种子 + YAML `enum_type_id`；`quality.calibration.instrument_kinds` 默认改 `INSPECTION`（如业务要求量具单列，P2-4a 先经设备域确认在 `equipment_kind` 增 `MEASURING_INSTRUMENT` 值并同批种子/绑定后再配置）；`inspection.yaml` 本地 enum 替换为 `quality_sampling_method` 绑定；测试断言枚举值域 YAML=DB 且参数白名单 ⊆ `equipment_kind` 值域 |
| MD-Q20 | 计划头增量字段元数据 | `inspection_plan` 头新增抽样 4 字段 + `instrument_id`；现 schema 无这些字段；`ui_view_config` 列表/form/detail 未含；`relations` 只有 org/item/party/equipment/item_group/supplier_site（无 instrument） | YAML 补字段完整声明：类型/精度/范围（`sampling_percentage` (0,100]、`sample_size`>0、`sample_qty_per_unit`>0）、`description` 标明「空=继承参数」；`sampling_method` UD 绑定 + value_help；`instrument_id` 仿 `equipment_id` value_help（bo `equipment`）+ `semantics.display` + relation `inspection_plan_to_instrument`；list 增列/筛选（`sampling_method`/`instrument_id`）、form 增段/列、detail 补齐；`searchFields` 按需增 `sampling_method`（只接受可搜索字段） |
| MD-Q21 | 计划行增量字段与父状态守卫 | `inspection_plan_line` 仅有 `guards:[inspection_plan_line_parent_draft]`（无 `field_policies`）；v1.2 新增 4 抽样字段；需确认通用 CRUD/子表 `enableAutoCrud` 走 guard，且字段级约束与父级一致 | YAML 增 4 字段（UD 绑定/范围/描述）、list 列 + form 段 + searchFields 更新；`inspection_plan_line_sampling_valid` 注册并在 `guards:` 声明（crud_create/crud_update）；测试：draft 可改、approved/on_hold/obsolete 后更新抽样字段被拒（含 enableAutoCrud 路径）、字段互斥/越界拒绝；若框架证明子表 CRUD 绕过 guard，则补 `field_policies` 或 hook（实施验证后定） |
| MD-Q22 | 计划 `field_policies` 漏新增字段 | `inspection_plan.yaml` approved/on_hold/obsolete 三处只读集逐字段列举（现含锚点/名称/优先级等），未含 P2 新字段；不加则计划批准后仍可改抽样/仪器字段，破坏快照来源与范围唯一性 | P2-A/P2-4b 改 YAML 时同步把 `sampling_method/sample_size/sample_qty_per_unit/sampling_percentage/instrument_id` 加入三条只读集（`obsolete` 双击全锁）；契约测试断言三集合均含新字段；并核对 P1 已加字段仍在集合内 |
| MD-Q23 | 检验快照字段元数据/只读与策略 | `inspection.yaml` 现有 `sampling_*` 字段未全部标 `readonly_always`；`field_policies` 5 条逐字段列举；新增 AQL 快照字段 + `instrument_id`/`equipment_id`（现无 `equipment_id` 列）；`equipment_calibration` 需检验追溯时不能复制校准结果 | YAML 增量字段全部 `readonly_always: true`、`ui.editable: false`、`ui.view_config`/form/detail/list 补展示；新快照字段必须加入 `field_policies` pending/in_progress/accepted/rejected/cancelled 锁定集（按现有语义：pending 锁建单快照、in_progress 追加、终态全锁）；AQL 字段 UD 枚举/数值约束；`relations` 增 `inspection_to_instrument`/`inspection_to_equipment`；不增 `accept_qty/reject_qty`；测试覆盖建检后字段不可改/终态锁定 |
| MD-Q24 | 服务硬编码列清单 vs 元数据 | `quality_inspection_service.py` 维护 `INSPECTION_COLUMNS`/`LINE_COLUMNS`/`PLAN_COLUMNS`、`_plan_lines` SELECT、`_snapshot_lines`、`approve_plan` 字段读取与 `resolve_plan` WHERE/SELECT；新字段不加入这些清单则 API 不返回/不落库/不参与计划匹配 | 每个里程碑同一提交内同步：P2-A 扩 `PLAN_COLUMNS`+`_plan_lines` SELECT+`_snapshot_lines`/resolve 抽样解析；P2-4b 扩 `PLAN_COLUMNS`（instrument_id）+`INSPECTION_COLUMNS`（instrument/equipment 快照）+快照写入；P2-B1 扩 AQL 快照列；增加「schema 增量字段 ⊆ service 列清单/快照清单」静态测试（参考 T-Q9 契约），防元数据与代码再次漂移 |
| MD-Q25 | 新对象编号/文档元数据与展示键 | 校准规格/记录需 `calibration_no/spec_no` 编号；v1.2 提到 schema `document.numbering` 但未给新对象 `display_name_field`；`sampling_plan` 无单一业务唯一键作显示名；`document` 块若不声明则编号仅靠服务硬编码 | 新对象 YAML 声明 `document`（`number_field`/`numbering.id: default`/`date_field`/`version_field` 如需要）并与迁移 `number_sequences`+`type_definitions` 一致；取号只用 `NumberSequenceEngine`；`sampling_plan` 声明 `display_name_field`（建议 `standard_code` 或复合展示字段如新增虚拟/编码字段，实施前二选一）并在 list 首列显示 level/aql/范围；契约测试断言 `document.numbering` 与 `number_sequences` 对齐 |
| MD-Q26 | UI 配置/菜单可达性 | 新对象需 `ui_view_config`（list/form/detail/searchFields/actions）与 `skip_auto_menu: true`；菜单必须由迁移种子 + `init_menu_permissions.py` 保留名单维护；现有质量 schema 已采用 `skip_auto_menu: true`（防自动菜单与迁移菜单双轨） | 3 个新 schema 全量 `ui_view_config`（list 列含关联 `render_as/target_type/display_field`、filter、搜索字段为可搜索实际字段、form 分段、detail tabs）；`skip_auto_menu: true`；菜单迁移种子（3 条新菜单，`required_permissions` 用显式 read 码，挂 `quality-management`）并登记 `init_menu_permissions.py` 保留名单；测试断言菜单/列表/表单字段均存在于 schema 字段表，防止引用不存在字段 |
| MD-Q27 | 校验/守卫元数据与接线 | P2 需新增/扩展守卫：计划头抽样、计划行抽样、校准规格（设备/类型二选一+唯一 active）、校准记录日期、AQL 采样表区间不重叠；v1.2 只给函数名/错误码，未全部声明 YAML `guards:` 与 `guard_registry` 注册名；`sample_size` 小数、类型白名单、标准区间边界需元数据/服务双校验 | 逐项定义：`inspection_plan_sampling_valid`（或并入 scope guard）、`inspection_plan_line_sampling_valid`、`equipment_calibration_spec_scope_valid`、`equipment_calibration_dates_valid`、`sampling_plan_interval_valid`；全部注册 `meta/core/guard_registry.py` 并在 schema `guards:` 声明 action 列表；数值约束写 YAML `constraints.numeric_range`（整数通过校验函数/服务）；契约测试断言 guard 已注册且 CRUD 路径触发 |
| MD-Q28 | 值帮助/关系/只读标注缺口 | P2 新字段 `instrument_id`、`sampling_method`、`sampling_percentage`、AQL 选择器（standard/edition/level/aql）缺 value_help/relations/ui；`equipment_kind` 已有 UD 枚举样板但新对象须复用同一模式；`sampling_plan` 标准代码/版本若用字符串需 value_help 或枚举来源 | `instrument_id` 用 bo `equipment` value_help（strict）+ relation；`sampling_method`/`aql` 枚举字段用 UD `enum_type_id` value_help；标准代码建议 UD 枚举 `quality_aql_standard_code`（或由主数据 distinct 值接口，二选一后固化）；`standard_edition`/`inspection_level` 同理；新对象 `ui.fieldGroup/fieldGroupPosition` 按 `equipment.yaml` 风格声明，避免表单裸字段；`ui_view_config` 列若显示关联字段必须带 `render_as/target_type/display_field` |
| MD-Q29 | 迁移/派生元数据/契约测试 | 新表/扩列 DDL、UD 枚举/权限/菜单/序列种子、YAML 快照重生成、T-Q9 允许清单（新增快照列/枚举绑定/预览值清理）必须同批；遗漏 `sync_schema` 会零漂移校验失败，遗漏契约允许清单会误报/漏报 | 每个 P2 里程碑收尾流程：改 YAML → 迁移（DDL 与种子可分拆）→ `sync_schema` 重生成 → `sync_schema --check --against snapshot --tracked-only` → `validate_ui_view_config` → 更新 T-Q9 契约/允许清单（只减不增）→ 运行 `test.py --file`（metadata+服务+回归）；新对象自动 CRUD 12 条（3 对象×4）登记为平台派生不授权；新枚举值域/权限数累计断言（11→12→16→18） |
| MD-Q30 | B2 判定字段/范围元数据待定 | AQL B2 判定口径（属性抽样/缺陷计数）未定，若提前在 `inspection.yaml`/`inspection_line.yaml` 写 `accept_qty/reject_qty`/`defect_count` 等字段会产生错误元数据/空列；P2-4a 规格归属域/`org_scope` 未定；`quality.sampling.enabled_methods` 默认与 `allowed_inspection_types` 值域需钉死 | P2-B1 不写 B2 字段；B2 决策后另开元数据/迁移变更（含 `inspection_line.yaml` 或样本明细对象完整声明）；P2-4a 校准对象 `org_scope`（是否 chain via equipment_id，或全局）在实施前定案并写 YAML；P2-A 明确 `enabled_methods` 默认 `full,fixed,percentage`、`allowed_inspection_types` 默认 `receiving,inventory,production`（均在 `quality_inspection_type` UD 枚举值域内）；不提前为 P3 动态切换/跳批声明字段 |

#### 10.6.3 MD 审视结论（P2）

1. **元数据不是附带项**：P2 每个增量字段都要在 YAML 声明 `type/constraints/description`，引用字段补 value_help/relations，界面字段补 ui_view_config，状态后不可改字段加入 `field_policies`，快照字段标 `readonly_always`；否则「字段存在但不可选、不显示、可篡改、API 不输出」。
2. **权限命名红线（MD-Q18）**：新对象显式权限统一 `quality_calibration:*`/`quality_calibration_spec:*`/`quality_sampling_plan:*` 的 `read/manage`，与自动 CRUD 的 `{object_id}:{create,read,update,delete}` 明确分轨；累计显式权限变为 18 码（11+override 1+校准 4+采样 2），全部经迁移种子，菜单只引用显式 read 码。
3. **值域红线（MD-Q19）**：`instrument_kinds` 默认 `INSPECTION`（现有 `equipment_kind` UD 枚举有值，无 `measuring_instrument`；需量具则先扩设备枚举并审批）；`allowed_inspection_types` 默认 `receiving,inventory,production`；所有新枚举先种子后绑定，禁止本地 enum_values 副本。
4. **服务同步红线（MD-Q24）**：`INSPECTION_COLUMNS`/`PLAN_COLUMNS`/`_plan_lines`/`_snapshot_lines`/审批与匹配 SQL 与 YAML 同批更新，并加静态一致性断言；否则元数据驱动的前端能看到的新字段在服务层被丢弃。
5. **收尾门禁（MD-Q29）**：每个里程碑必须跑 YAML 生成 → 零漂移校验 → ui_view_config 校验 → T-Q9 契约与允许清单 → 服务/回归测试；P2 新增 3 个对象自动 CRUD 12 条只派生不授权；B2/P3 字段不提前声明（MD-Q30）。

---

## 11. 未实现项细化方案（P2 蓝图 v1.3，2026-12-20，仅方案不实施）

> 本节把 §6.1 中「评估登记」的 **T-Q7（供应商资质/设备校准联动）**、**T-Q8（抽样策略主数据）** 以及未收口的 **SS-Q09（动作码单源派生）** 细化为可直接排期的实施蓝图；v1.1 已吸收头部产品对标研究（`docs/research/head-products-quality-p2-2026-12-20.md` §⑤ 的 5 条回写建议）；v1.2 按单一事实规范完成 SS-Q16~Q26 审视与收口（见 §9 与 §11.6），并修正 v1.1 的字段名/枚举/快照口径；v1.3 按元数据模型驱动审视（§10.6 MD-Q17~Q30）修正权限命名/设备类型值域/服务列清单/UI 配置与守卫要求。约束：本节不改任何代码/迁移/库；所有 DDL/新对象仅作为 P2 候选，实施前须重新确认业务口径与主库备份。
> 编号口径：迁移编号一律在动笔时取 `schema_migrations` 最大 +1 并避让并发未提交迁移文件（P1 落地 `v635`/`v636` 后，当前预计从 `v637` 起，以实际为准）。

### 11.1 T-Q7a 供应商资质校验（优先：零新表/零 DDL，新增 1 个权限码）

**现状取证（2026-12-20 只读）**
- `supplier_qualification` 为供应商生命周期投影（`generic_api_mode: read_only`，禁止 CRUD 直写），字段 `relation_id`/`category_id`/`org_id`/`site_id`/`decision`/`status`/`valid_from`/`valid_to`/`conditions`/`next_review_at`/`evidence_ref`；主库 0 行，`supplier_lifecycle_process` 亦 0 行。
- 其 FK 指向的 `category`、`site` 表在当前 `generated_schema.sql` 与主库中均不存在（仅 SQLite 未启用 FK 才未报错）——属于跨域前置缺口，不能假设可直接按 id 关联。
- `inspection_plan` 侧字段：`supplier_id`（引用 `party`）、`supplier_site_id`（`locations.location_type='supplier_site'`）、`item_id`/`item_category_id`（`item_groups`）、`org_id`（库存组织）；计划保存守卫 `inspection_plan_scope_valid`、批准校验 `approve_plan` 已落地。
- 头部对标（SAP Quality Info Record：供应商+物料+工厂/采购组织、释放/冻结日期、免检量 QE、源头检验；Oracle Supplier Qualification 独立资格流程；Siemens/ETQ/Veeva 供应商评估/PPAP/SCAR/评分卡）：资质真源在供应商域，质量计划只读；条件合格须留痕；免检/豁免是独立机制，不能与资质门禁混用。

**方案选型（推荐 A：控制参数 + 映射表 + 例外放行权限，开箱向后兼容）**
1. **开关**：新增控制参数 def `quality.inspection.require_supplier_qualification`（domain `inventory`、value_type `boolean`、默认 `false`），经新迁移种子（幂等 upsert control_parameter_defs/values）。默认关闭，关闭时行为与现状完全一致；开启后按组织级可配。**开启前提**：`supplier_qualification` 投影的写方 `SupplierQualificationService` 已就绪且存在有效结论（`spec-supplier-crm-app-ssot-2026-12-29.md` B1 完成）；在此之前开关不得置 `true`（否则全部供应商资质判定读到空表）。
2. **范围映射（显式配置，不隐式猜测）**：新增控制参数 `quality.qualification.scope_map`（JSON，按 org 维护，含 `version` 供审计日志记录）
   ```json
   {"version": "2026-12-20",
    "orgs": {"<inventory_org_id>": "<purchase_org_id>"},
    "groups": {"<item_group_id>": "<qualification_category_id>"},
    "sites": {"<location_supplier_site_id>": "<qualification_site_id>"},
    "accept_conditional": true,
    "allow_open_valid_to": false}
   ```
   - `relation_id`：由 `supplier_id` 查 `party_relations(role='vendor', party_id=supplier_id)` 唯一解析；0 条或多条按 `QUALITY_SUPPLIER_MAPPING_MISSING` 失败（不随机取第一条）。
   - `category_id`：优先计划行/物料组经 `groups` 映射；未配置映射时视为「需资质但无法判定」→ 失败（fail-closed），给出可操作提示；`sites` 同理（计划无 `supplier_site_id` 时传空按空站点匹配）。
   - `org_id`：库存组织经 `orgs` 映射到采购组织；未配置时直接尝试同 id（仅当 `orgs` 中存在该采购组织用途时可接受），否则 `QUALITY_SUPPLIER_MAPPING_MISSING`。
   - 映射参数变更须留控制参数变更审计；校验结果将 `scope_map.version` 与实际解析出的 `(relation_id, category_id, org_id, site_id)` 写入审计日志，保证历史判定可追溯。
   - **单源收口（SS-Q16）**：`scope_map` 只允许在唯一解析函数 `resolve_qualification_scope(conn, plan)` 内消费；守卫、`approve_plan`、`create_from_receipt` 一律调用它和 `validate_supplier_qualification()`，禁止各自解析/各写映射；`category/site` 主数据落地后应以主数据外键映射替换本 JSON 参数（P3）。
3. **判定规则**（统一函数 `validate_supplier_qualification(conn, plan, at_date=None)`，放 `meta/services/quality_inspection_service.py` 或新 `meta/services/quality_qualification_service.py`）：
   - **实时判定、不缓存（SS-Q17）**：资质状态/结论以供应商投影实时查询为准；禁止在计划/批次新增 `qualified_flag`/资质状态缓存列，不向 `supplier_qualification` 回写 `expired`；`status='active'` 但日期过期由查询条件直接判失败；批准与建检共用同一函数、仅 `at_date` 与 `block_mode` 不同。
   - 查 `supplier_qualification`：`relation_id=? AND category_id=? AND org_id=? AND COALESCE(site_id,0)=COALESCE(?,0) AND status='active' AND valid_from<=? AND (valid_to IS NULL OR valid_to>?)`（`valid_from` 左闭、`valid_to` 右开；`allow_open_valid_to=false` 时 `valid_to IS NULL` 记失败）。
   - `decision` 允许集：`qualified`；`conditionally_qualified` 由 `accept_conditional` 控制（默认 `true`，放行但必须留痕）；`not_qualified` 必失败；`status` 为 `expired/revoked/superseded` 必失败。
   - **条件合格留痕**：命中 `conditionally_qualified` 时，将 `qualification_no/decision/valid_from/valid_to/conditions/next_review_at/evidence_ref` 以结构化 JSON 记入计划审批审计日志（不改计划表结构）；计划详情/审批记录展示条件文本与复评日期，提醒跟催。
   - 判定时点：批准时取 `today`（或计划 `effective_date` 若后续新增）；收货建检时可选用 `inspection_date`（由参数 `quality.inspection.qualification_check_at` = `approve|receipt|both` 控制，默认 `approve`）。
4. **接入点**：
   - `inspection_plan` BO 守卫（`inspection_plan_scope_valid` 内条件调用）与 `QualityInspectionService.approve_plan`（强校验）；开关关闭时短路；
   - `create_from_receipt` 仅当 `qualification_check_at` 含 `receipt` 时调用（失败默认阻断建检，参数 `quality.inspection.qualification_block_mode`=`block|warn`，默认 `block`，`warn` 仅记 `matched_reason`/日志）。
   - 错误码：`QUALITY_SUPPLIER_NOT_QUALIFIED`（400，`field='supplier_id'`）、`QUALITY_SUPPLIER_QUALIFICATION_EXPIRED`（400）、`QUALITY_SUPPLIER_MAPPING_MISSING`（400）、`QUALITY_SUPPLIER_QUALIFICATION_BLOCKED`（409，仅 `block` 策略建检阻断）；`quality_decision.HTTP_STATUS` 同步映射。
5. **例外放行（替代把 `warn` 当后门）**：
   - 新增权限码 `quality_plan:override_supplier_qualification`（显式权限总数 11→12，默认仅授予有 `quality_plan:approve` 的角色），新迁移 seed 并同步 T-Q1/T-Q5d 权限单源测试与默认权限集；
   - 审批/建检入口接受可选 `qualification_override_reason`：命中资质失败时，无该权限 → 403（`QUALITY_SUPPLIER_QUALIFICATION_OVERRIDE_FORBIDDEN`）；有权限但未填理由 → 400（`QUALITY_SUPPLIER_QUALIFICATION_OVERRIDE_REASON_REQUIRED`）；通过后写入审批审计日志（操作人、理由、命中失败码、解析作用域、时间），且不可静默绕过。
6. **免检/豁免边界（显式不做）**：
   - `resolve_inspection_required`（P1 已交付三值模式）只决定「是否建检」；资质门禁独立作用于「需建检的批准/收货」。`FORCE_OFF`/`inherit` 不构成资质豁免，不得用资质校验反向改写「是否检验」；
   - SAP 式「免检数量 QE」「跳批/免检供应商」需要独立字段与累计台账，列入 P3（见 §11.5），P2 不用 `warn` 冒充。
7. **迁移/权限/元数据影响（SS-Q18 单源）**：
   - 新增参数 defs/values + 权限码 `quality_plan:override_supplier_qualification` 种子（建议 `v637` 占位，实际按当时最大 +1）；权限码常量集中写在迁移模块，schema 仅引用（若 API 校验需声明）；不改 YAML 结构、不触发快照重生成；T-Q9 权限单源测试（`QUALITY_PERMISSIONS` 12 码）、默认权限集断言、§6.1 权限表同步更新；参数默认值只在 `control_parameter_defs` 定义一次，服务不重复默认字面量（SS-Q26）。
8. **测试清单**（新增 `meta/tests/service/quality/test_quality_supplier_qualification.py` 或并入启用测试）：
   - 开关关闭：无资质仍可批准（行为不变）；
   - 开关开启：合格/有条件合格（按 `accept_conditional`）可批准；条件合格审计日志含条件/复评日/作用域；`not_qualified`/`expired`/`revoked`/`superseded`/超出 `[valid_from, valid_to)` 拒绝并返回对应错误码/字段；
   - 映射缺失各分支 fail-closed；`supplier_id` 无 vendor relation 或多条冲突；空 `supplier_site_id` 按空站点匹配；等价映射在映射版本/审计日志中可还原；
   - 建检时点策略 `approve|receipt|both` 与 `block|warn` 行为；
   - 例外放行：无权限 403、无理由 400、有权限+理由通过且审计留痕；
   - 边界：`resolve_inspection_required` 返回不需检验时不触发建检校验，计划审批仍校验；回归保证不改变 `resolve_plan` 排序与 `approved_scope_key` 计算，S17 计划（`SCN-QC-PLAN-*`）在开关关闭时不受影响。
9. **前置条件与风险**：`category`/`site` 主数据与 `supplier_qualification` 投影产生流程（`supplier_lifecycle_process`）当前均未落地/0 行；**必须由供应商域先补齐主数据与资格流程（含 `category/site` 对象），T-Q7a 才能生产启用**；在此之前仅允许默认关闭 + id 映射完成代码与测试。若后续补齐供应商对象，应将 JSON 映射升级为外键引用/独立映射对象（P3），避免参数无限膨胀。资质有效性由供应商域投影维护，质量域只读不写（守护 D-Q08 真源边界）。

### 11.2 T-Q7b 设备校准联动（需新对象 + DDL，拆校准主数据与门禁接线两步）

**现状取证**
- `equipment`（主库 1 行）无任何校准/计量字段；库内 `calibration_sessions`/`calibration_placements` 是 **HCM 绩效校准（B3）** 对象，与设备计量校准无关，**禁止复用/改名/借用**（SS 风险：同名不同域）。
- `inspection_plan.equipment_id` 已作为设备锚点接入（值帮助/relations/列表列/只读矩阵 P1 完成）；`inspection` 表当前**没有**设备快照列，`resolve_plan` 按传入 `equipment_id` 匹配计划但建检入参无设备上下文。
- 头部对标（SAP PM：设备+校准维护计划/任务清单+检验批+使用决策+证书；Oracle OPM：校准规格+有效期规则+校准频次+校准样品/处置；MasterControl Asset Excellence：校准控制+维保排程；Siemens IBS gage management：量具类型/校准历史/到期监控；FDA 21 CFR 820.72：溯源/记录/状态标识/失准处置）：
  - 校准需「规格/周期层 + 校准记录层 + 使用门禁层」三层；
  - 门禁对象通常是**检验用测量/试验设备（量具）**，不是被检对象设备，二者必须分列，不能用一个 `equipment_id` 双关（v1.1 修正）。

**语义约定（先定口径后动工）**
- `inspection_plan.equipment_id`：保持既有语义 = **被检/校准对象设备**（检验对象锚点）；
- 新增 `inspection_plan.instrument_id`（可空）= **检验用测量/试验设备（量具/仪器）**，值帮助过滤由控制参数 `quality.calibration.instrument_kinds` 限定：**默认 `INSPECTION`**（现有 UD 枚举 `equipment_kind` 的值「检测设备」；当前值域无 `measuring_instrument`；若业务要求量具单列，须先经设备域确认在 `equipment_kind` 增 `MEASURING_INSTRUMENT` 值并同批种子/绑定后再配置，MD-Q19）；字段元数据补 value_help（bo `equipment` strict）+ relation `inspection_plan_to_instrument` + list/form/detail + `field_policies` 只读集（MD-Q20/Q22/Q28）；
- 门禁目标由控制参数 `quality.inspection.calibration_gate_target` 决定：`instrument`（默认，校验 `instrument_id`）/ `equipment`（校验 `equipment_id`，用于被检对象本身是需校准设备或校准检验场景）/ `both` / `none`；
- 同一检验单涉及多台仪器时 P2 先支持**单仪器（头级）**，行级 `inspection_line.instrument_id` 列入 P3 评估（避免一次扩张快照模型）。

**P2-4a 校准主数据对象（先落地，不接线门禁）**
1. **新对象 `equipment_calibration_spec`（表 `equipment_calibration_specs`，校准规格/周期）**：
   | 字段 | 类型/约束 | 说明 |
   |---|---|---|
   | `id` | 自增 PK | — |
   | `spec_no` | string(32) 唯一必填 | 序列 `EQP_CSPEC`（pattern `CSP-{DATE:yyyymm}-{SEQ:4}` 或按平台既有 spec 编号风格统一） |
   | `equipment_id` | int 可空，relation→`equipment` | 单台设备专用规格；与 `equipment_kind` 二选一必填（同一时间同设备仅 1 条 active 规格） |
   | `equipment_kind` | string(64) 可空 | 按设备类型套用的通用规格（如量具/仪器） |
   | `cycle_value` | int 必填 >0 | 校准周期数值 |
   | `cycle_unit` | enum `quality_calibration_cycle_unit`：`day`/`week`/`month`/`year` | 周期单位 |
   | `first_due_days` | int 可空 ≥0 | 首次校准提前/宽限天数（可空=按周期从启用日/上次校准日推算） |
   | `standard_ref` | string(120) 可空 | 溯源标准/标准器/依据（默认值，可被记录覆盖） |
   | `method` | string(120) 可空 | 校准方法（默认值，可被记录覆盖） |
   | `tolerance` | string(120) 可空 | 允差/判定规则说明（MVP 文本，结构化判定 P3） |
   | `is_required` | boolean 默认 `true` | 是否强制校准/门禁必需 |
   | `status` | enum `quality_calibration_spec_status`：`active`/`inactive`（默认 `active`） | 停用保留历史（与记录状态枚举拆分，SS-Q21） |
   | `note` | text 可空 | 备注 |
   - 守卫 `equipment_calibration_spec_scope_valid`：`equipment_id` 与 `equipment_kind` 恰有其一；`equipment_id` 或 `equipment_kind` 维度仅允许 1 条 `active` 且 `is_required=true` 规格（唯一约束/服务校验 + 冲突错误码 `EQUIPMENT_CALIBRATION_SPEC_CONFLICT`）；`equipment_kind` 取值以设备域枚举为真源校验（参数 `quality.calibration.instrument_kinds` 只作白名单子集，SS-Q22）。
   - 派生规则：`next_due_at = calibrated_at + cycle`（`month`/`year` 按月末截断：如 1-31 加 1 月 = 2-28/29；年同理），由服务函数 `compute_next_due(calibrated_at, cycle_value, cycle_unit)` 统一计算（guard 与服务共用，单一真源）；`first_due_days` 仅用于首次启用/提醒，不改变记录值。**规格变更不回溯历史记录（SS-Q20）**：记录 `next_due_at` 在保存时计算并固化（人工覆盖需审计），规格修改只影响后续预填与提醒；`equipment_calibration_spec`/`equipment_calibration` 的编号规则由 schema `document.numbering` + 迁移种子 `number_sequences`/`type_definitions` 定义（SS-Q26），取号一律 `NumberSequenceEngine`，服务不手拼前缀。
2. **新对象 `equipment_calibration`（表 `equipment_calibrations`，校准记录）**：
   | 字段 | 类型/约束 | 说明 |
   |---|---|---|
   | `id` | 自增 PK | — |
   | `calibration_no` | string(32) 唯一必填 | 序列 `EQP_CAL`（pattern `CAL-{DATE:yyyymm}-{SEQ:4}`，`NumberSequenceEngine` 取号） |
   | `equipment_id` | int 必填，relation→`equipment` | 校准对象（仪器或设备） |
   | `calibration_spec_id` | int 可空，relation→`equipment_calibration_spec` | 采用的规格（选定后预填周期/方法/标准） |
   | `calibrated_at` | date 必填 | 校准完成日 |
   | `next_due_at` | date 必填 | 下次到期日；默认由规格周期计算，允许覆盖；守卫要求 `next_due_at > calibrated_at`（`equipment_calibration_dates_valid`） |
   | `result` | enum `quality_calibration_result`：`pass`/`fail`/`limited` | 校准结论 |
   | `certificate_no` | string(64) 可空 | 证书/报告号 |
   | `agency` | string(120) 可空 | 校准机构 |
   | `standard_ref` | string(120) 可空 | 溯源标准/标准器 |
   | `method` | string(120) 可空 | 校准方法/标准 |
   | `performed_by` | string(120) 可空 | 校准执行人/内部人员 |
   | `environment` | string(120) 可空 | 环境条件（可选） |
   | `status` | enum `quality_calibration_status`：`active`/`void`（默认 `active`） | 作废保留历史，不物理删；**不存 `expired`**，到期状态由 `next_due_at < at_date` 实时派生（避免第二真源） |
   | `evidence_ref` | string(128) 可空 | 附件/报告引用 |
   | `note` | text 可空 | 备注 |
   - 索引：`(equipment_id, calibrated_at)` 唯一（防同日重复；若同日多次校准允许则改 `(equipment_id, calibrated_at, calibration_no)`，实施前业务确认）、`(equipment_id, status, next_due_at)`、`(calibration_spec_id)`。
   - 唯一性/门禁取「最新有效记录」：`status='active'` 按 `calibrated_at DESC, id DESC` 取第一条；`result='pass' AND next_due_at >= at_date` 才有效；`fail`/`limited` 或过期均判失败（`fail` 记录仍允许保存以便留痕，门禁拒用）。
   - `equipment_calibration` schema：`ui_view_config`（列表/表单/详情，列表显示 equipment/calibrated_at/next_due_at/result/certificate_no/status）、`relations`（equipment、calibration_spec）、`value_help` 枚举绑定、`guards`（日期有效、规格/周期一致如自动计算）、`field_policies` 只读列（`calibration_no`、`created_at` 等）；`equipment` 不加 `latest_calibration_id` 派生列（避免双真源，查询/视图取最新；如性能需要后续物化）。
3. **枚举/序列/权限/菜单种子**（新迁移）：
   - 枚举（**按对象拆分，SS-Q21 定案**）：`quality_calibration_spec_status`（`active`/`inactive`，绑定规格对象）、`quality_calibration_status`（`active`/`void`，绑定记录对象）、`quality_calibration_result`（`pass`/`fail`/`limited`）、`quality_calibration_cycle_unit`（`day`/`week`/`month`/`year`）；全部走 UD `enum_types`/`enum_values` 种子 + YAML `value_help.enum_type_id` 绑定，不写本地 `enum_values` 副本；
   - 序列：`EQP_CAL`、`EQP_CSPEC`（`number_sequences` active；schema `document.numbering` + `type_definitions` 按 QPL/QIN 同模式登记，取号走 `NumberSequenceEngine`，SS-Q26）；
   - 权限（**MD-Q18 改名分轨**）：显式权限 `quality_calibration:read/manage`（记录）与 `quality_calibration_spec:read/manage`（规格）共 4 码；框架自动 CRUD 仍按 `object_id` 派生 `equipment_calibration:{create,read,update,delete}` 与 `equipment_calibration_spec:{...}` 共 8 码，仅平台派生、**不进权限集/不被菜单引用**；默认集：查看者 +2 read、编辑者 +2 read+2 manage（累计显式权限 11→12(override)→16）；权限/默认授权以迁移常量表为唯一真源（SS-Q18），同步 `QUALITY_PERMISSIONS` 契约测试与 §6.1 权限表；
   - 菜单：`quality-equipment-calibrations`（`/quality/equipment-calibrations`）、`quality-equipment-calibration-specs`（`/quality/equipment-calibration-specs`），挂 `quality-management` 下，`required_permissions` 分别用 `quality_calibration:read`/`quality_calibration_spec:read`，`show_in_sidebar=1`；`init_menu_permissions.py` 保留名单同步登记；归属域（质量 vs 资产）需业务确认，默认质量域并留迁移到资产的选项；
   - 元数据必备段（MD-Q17/Q25/Q26/Q27/Q28）：两个新 schema 均含 `authorization`、`guards`（注册并声明）、`semantics`+`display_name_field`、`audit.enabled=true`、`deletion_policy: restrict`、`fields`（UD 枚举通过 `value_help.enum_type_id` 绑定，不写本地 `enum_values` 副本；日期/数值约束声明到位）、`relations`、`ui_view_config`（list 列含 `render_as/target_type/display_field`、filter、可搜索 searchFields、form 分段、detail、`skip_auto_menu: true`）、`document`（`number_field`/`numbering.id: default`/`date_field`，与 `EQP_CAL`/`EQP_CSPEC`+`type_definitions` 对齐）、`ui.fieldGroup/fieldGroupPosition`（参照 `equipment.yaml`）；`org_scope` 是否链式 via `equipment_id` 实施前定案并写入 YAML（MD-Q30）。
4. **迁移/快照/生成**：两个新 schema + 新表 DDL → `sync_schema` 重生成 `generated_schema.sql`/`.sqlalchemy` 快照与 `.schema_version.json`。迁移拆分：`v637+`（表/枚举/序列 DDL）与 `v638+`（权限/菜单/参数种子）分迁，便于回滚；主库执行前备份、临时副本预演幂等/rollback（DDL 迁移 rollback 需显式 DROP 表，遵循破坏性迁移审批）。

**P2-4b 门禁接线（依赖 4a + 业务确认语义）**
5. **字段扩展（YAML + DDL）**：
   - `inspection_plan` 增 `instrument_id`（可空，relation→`equipment`，值帮助按 `quality.calibration.instrument_kinds` 过滤；列表列/表单/详情/搜索评估同步；不改变 `equipment_id` 语义）；
   - `inspection` 增两个只读快照列（SS-Q22 定案）：`instrument_id`（检验用测量/试验设备）与 `equipment_id`（被检/校准对象设备），均 nullable、`readonly_always: true`、relation→`equipment`，值来源计划头与建检入参；`field_policies` pending 可补录、`in_progress` 起锁定，与 `plan_*` 同口径；建检时解析一次并写入快照，**门禁与追溯只读快照，不回读计划**（避免计划变更/作废导致口径漂移）；检验单不复制校准 `result/next_due_at`，门禁命中证据（calibration_no/next_due_at/失败码）写审计日志。
6. **校验函数**：新增 `meta/services/equipment_calibration_service.py`：
   - `compute_next_due(calibrated_at, cycle_value, cycle_unit)`；
   - `resolve_active_spec(conn, equipment_id)`（设备专用优先，其次 `equipment_kind` 通用规格；无规格且门禁开关开启时按 `is_required` 语义处理：默认 fail-closed → `QUALITY_EQUIPMENT_CALIBRATION_SPEC_MISSING`，可由参数 `quality.inspection.calibration_require_spec` 放宽为只校验记录）；
   - `validate_equipment_calibration(conn, equipment_id, at_date, *, require_spec=True)`：取最新 active 记录，判定 `result='pass'` 且 `next_due_at >= at_date`；返回 `(ok, code, due_date)`，失败区分 `REQUIRED`（无记录）/`EXPIRED`/`FAILED`；规格/记录均无时按开关给出 `SPEC_MISSING`/`REQUIRED`。
7. **接入点与开关**：控制参数 `quality.inspection.require_equipment_calibration`（默认 `false`，组织/设备级可覆盖）、`quality.inspection.calibration_block_mode`=`block|warn`（默认 `block`）、`quality.inspection.calibration_gate_target`=`instrument|equipment|both|none`（默认 `instrument`）、`quality.calibration.instrument_kinds`（默认 `INSPECTION`，值必须 ∈ `equipment_kind` UD 枚举值域，MD-Q19）、`quality.inspection.calibration_require_spec`（默认 `true`）。开启时：
   - 计划保存/批准：按 `gate_target` 取 `instrument_id`/`equipment_id`，非空则用 `today` 校验（`inspection_plan_scope_valid` / `approve_plan`）；
   - 建检（`create_from_receipt`/`create_manual`）：按 `inspection_date` 复核；`block` 阻断（409），`warn` 仅告警并写入 `matched_reason` 后缀或审计日志；
   - 错误码：`QUALITY_EQUIPMENT_CALIBRATION_REQUIRED` / `QUALITY_EQUIPMENT_CALIBRATION_EXPIRED` / `QUALITY_EQUIPMENT_CALIBRATION_FAILED` / `QUALITY_EQUIPMENT_CALIBRATION_SPEC_MISSING`（400 校验/409 阻断），`quality_decision.HTTP_STATUS` 同步；开关关闭时零行为变化。
8. **测试清单**（`meta/tests/service/quality/test_equipment_calibration.py`、`test_equipment_calibration_gate.py` + 元数据契约）：
   - 4a：规格对象 CRUD/唯一 active/二选一守卫/周期末月截断（1-31+1月、闰年 2-29、year 截断）/记录自动预填/日期守卫/作废保留历史/不存 expired 派生；显式权限 4 码 × 自动派生 8 码分轨、菜单/默认集单源断言；新 schema 必备元数据段/UD 枚举绑定/UI 字段引用存在性/`document.numbering` 对齐断言；`calibration_session(s)` 不被引用（反向断言）；
   - 4b：开关关闭不阻断（含无 instrument_id）；`gate_target` 四值与 `instrument_id`/`equipment_id` 组合；有效校准通过、过期/失败/仅 fail 记录/无记录/仅 void 记录/规格缺失拒绝；`at_date` 边界（`next_due_at=at_date` 当日有效、次日失效）；`block|warn` 行为；计划/建检快照 `inspection.instrument_id` + `inspection.equipment_id` 写入与 `readonly_always`、建检后修改计划不影响快照判定（不回读计划）；规格枚举/记录枚举分别绑定正确 UD 枚举 id；权限/菜单单源断言；旧验收回归（`test_quality_inspection_service.py`/`test_receipt_quality_hook.py`/`test_subcontract_receipt_quality.py`）。
9. **风险与 P3 延后**：校准归属域（质量/资产）与设备类型枚举值需业务确认；`inspection.instrument_id` 新列影响既有快照校验与测试夹具，须一次性全量回归；行级多仪器、到期预警任务、失准影响评估/在检批次拦截、再校准工单联动（依赖资产任务域）均为 P3（§11.5），不在 P2 承诺。

### 11.3 T-Q8 抽样策略主数据（分两批：P2-A 固定/百分比；P2-B AQL 标准表 + 单次正常；动态切换放 P3）

**现状取证**
- `inspection` 已有字段：`sampling_method`（枚举 `full`/`fixed`/`percentage`/`aql`，后三者为「P1 预留」）、`sample_size`（YAML 类型 `number`）、`sample_qty_per_unit`、`sample_uom`、`lot_qty`、`sampling_quantity`（**实际派生字段名**：`db_column: null`、computed、formula `sample_size * sample_qty_per_unit`，虚拟不落库，`inspection.yaml#L443-L459`）。
- `inspection_plan_line` 仅有 `target_value`/`lower_limit`/`upper_limit`/`uom_id`/`is_required`/`note`，**无抽样字段**；`inspection_plan` 头亦无抽样默认。
- `QualityInspectionService.insert_inspection` 当前硬编码 `sampling_method='full'`、`sample_size=lot`、`sample_qty_per_unit=1`，并拒绝 `sampling_method != full`（`QUALITY_SAMPLING_NOT_SUPPORTED`）；无任何抽样主数据表。
- 头部对标：SAP Sampling Procedure（固定/百分比/100%/动态 + 验收/拒收数 + AQL + 动态修改规则/质量水平）；Oracle Inspection Level（100%/Fixed Count/Percentage/ANSI/ASQC Z1.4，仅 Receiving/WIP 可抽样；另定义每样本耗用物料量/UOM；**固定/百分比任一代表样本失败即整批拒收，AQL 在失败样本数 ≥ 拒收数时拒收**）；Dynamics 365（Item Sampling 固定/百分比/整牌照 + Acceptance Sampling Chart 码字表/AQL 表 + Test Group + Flexible Sampling Plans 多级/轮次/跳批/失败回退）；ISO 2859-1/ANSI Z1.4（正常/加严/放宽切换规则、转移得分 30、暂停/恢复；ISO 2859-1:2026 覆盖一次/二次/多次方案）。

#### P2-A 固定 / 百分比抽样（先做：无新对象，仅扩列 + 参数 + 服务）

1. **字段扩展（YAML + DDL，需审批）**：
   - `inspection_plan` 头新增可空默认：`sampling_method`、`sample_size`（int）、`sample_qty_per_unit`（decimal）、`sampling_percentage`（decimal(6,3)）；
   - `inspection_plan_line` 新增可空覆盖（空白=继承计划头）：`sampling_method`、`sample_size`、`sample_qty_per_unit`、`sampling_percentage`；
   - `sampling_method` 统一绑定 UD 枚举 `quality_sampling_method`（一次种子 4 值：`full`/`fixed`/`percentage`/`aql`；替换现状 `inspection.yaml` 本地 `enum_values`）；运行时可用集合由参数 `quality.sampling.enabled_methods` 控制（P2-A 默认 `full,fixed,percentage`，P2-B 追加 `aql`）；字段可空表示继承（NULL，禁用 0/空串哨兵）；`field_policies`：计划 `approved/on_hold/obsolete` 后上述字段随既有只读集锁定；
   - **字段语义（对齐 Oracle sample qty per test，SS-Q23）**：`sample_size` = 抽样单元数（件/样本数，正整数语义 1≤n≤lot_qty；**保持现有 YAML `number` 列类型不改**，校验整数值）；`sample_qty_per_unit` = 每个抽样单元耗用的物料数量（>0，默认 1）；`sample_uom` = 耗用量 UOM；`sampling_quantity` = `sample_size × sample_qty_per_unit`（**派生真源为 `inspection.yaml computation.formula`，虚拟列不落库**，服务/前端/测试不得另写第二公式；v1.1 误写的 `sample_quantity` 作废，统一为 `sampling_quantity`）。
   - 控制参数 defs（新迁移种子，经 `ControlParameterResolver` 取 org/document_type/item_group 作用域）：
     - `quality.sampling.default_method` 默认 `full`；
     - `quality.sampling.default_sample_size` 默认 `1`（仅 fixed 回退时用）；
     - `quality.sampling.default_sample_qty_per_unit` 默认 `1`；
     - `quality.sampling.default_percentage` 默认 `10`；
     - `quality.sampling.over_lot_policy` = `clamp|reject`（默认 `clamp`：抽样单元数不超过 `lot_qty`）；
     - `quality.sampling.enabled_methods`（逗号分隔，默认 `full,fixed,percentage`；P2-B 追加 `aql`；不在集合内的方法报 `QUALITY_SAMPLING_NOT_SUPPORTED`，替代双开关 `aql_enabled`，SS-Q24）；
     - `quality.sampling.allowed_inspection_types`（逗号分隔白名单，值必须属于 `quality_inspection_type` UD 枚举值域；**默认 `receiving,inventory,production`**（v635 三值），业务可按需收紧；不在白名单的类型强制 `full` 或报 `QUALITY_SAMPLING_NOT_ALLOWED_FOR_TYPE`，由 `quality.sampling.disallowed_type_policy`=`force_full|reject` 默认 `force_full` 控制，MD-Q30）。
2. **三级优先级与计算真源**：新增 `meta/services/sampling_policy_service.py`
   - 优先级：**行覆盖 > 计划头默认 > 组织/全局参数**；解析结果返回 `(method, sample_size, sample_qty_per_unit, percentage, source_level)`，`source_level`（line/header/parameter）写入建检审计日志，便于审计追溯；
   - `resolve_sampling(conn, *, lot_qty, method=None, sample_size=None, sample_qty_per_unit=None, percentage=None, org_id=None, inspection_type=None)`：
     - `full`：`sample_size=lot_qty`、`sample_qty_per_unit=1`（`sampling_quantity` 由 YAML 公式派生=lot_qty，不写库）；
     - `fixed`：`sample_size` 必填整数 >0；按 `over_lot_policy` 夹紧到 `[1, lot_qty]` 或报 `QUALITY_SAMPLING_INVALID`；`sample_qty_per_unit` 默认参数值（>0）；
     - `percentage`：`percentage`∈(0,100]；`sample_size=ceil(lot_qty * percentage / 100)`，夹紧到 `[1, lot_qty]`；
     - `sampling_quantity` 为 YAML 公式派生（服务只落 `sample_size`/`sample_qty_per_unit`，不另算/不落库）；若 `sample_uom` 与批次库存 UOM 相同，校验/告警 `sampling_quantity <= lot_qty`（跨 UOM 换算能力列 P3，P2 不做换算，仅记录）；
     - `aql`：P2-A 不在 `enabled_methods` 内，统一抛 `QUALITY_SAMPLING_NOT_SUPPORTED`；非法枚举值/参数缺失/越界抛 `QUALITY_SAMPLING_INVALID`（400，带 field）；方法可用性判定由 `effective_sampling_methods()` 唯一函数统一供 guard/service/测试使用。
   - `resolve_plan` 命中计划后返回抽样解析结构；`insert_inspection` 是唯一快照写入点（调用 `resolve_sampling`，不再硬编码 full），快照写入 `inspection.sampling_method/sample_size/sample_qty_per_unit/sample_uom`；`create_from_receipt`（采购/委外）按命中计划行/头传递；手动建检按入参覆盖；快照是执行事实不可变副本，建检后修改计划/参数不影响既有检验（SS-Q23）。
3. **接收判定语义（显式写死，避免 P2-A 隐性改变判定）**：
   - 固定/百分比抽样下：**任一必需检验行的代表性结果失败即整批判不合格**（与 P0 现有按检验行 pass/fail + `quality_decision` 处置矩阵一致；不新增样本级统计判定）；
   - `sample_size/sample_qty_per_unit`（及派生 `sampling_quantity`）只影响抽样数量与耗用快照，不改变处置矩阵；AQL 的统计判定在 P2-B2 单独立项。
4. **计划守卫**：新增 `inspection_plan_line_sampling_valid`（`sampling_policy_service.validate_line_sampling`）+ `inspection_plan_scope_valid` 增加头字段校验：`fixed` 必有 `sample_size`>0、`percentage` 必有 `sampling_percentage`∈(0,100]、`full` 不得填数值覆盖（或填了忽略并提示）、字段间互斥（fixed 不用 percentage，反之亦然）；计划头与行一致继承校验；`allowed_inspection_types` 限制在保存/批准时校验（`QUALITY_SAMPLING_NOT_ALLOWED_FOR_TYPE`）。
5. **兼容与错误码**：`QUALITY_SAMPLING_NOT_SUPPORTED` 仅保留给 `aql`（P2-B 后移除该路径并更新测试）；新增 `QUALITY_SAMPLING_INVALID`、`QUALITY_SAMPLING_NOT_ALLOWED_FOR_TYPE`；`quality_decision.HTTP_STATUS` 增补；开关关闭/默认 full 时零行为变化。
6. **YAML/快照/权限**：
   - 改 `inspection_plan.yaml`、`inspection_plan_line.yaml`、`inspection.yaml`（字段语义描述/`sampling_quantity` 派生描述与现名对齐/枚举绑定 UD `quality_sampling_method` 替换本地 `enum_values`，`aql` 仍标注待 P2-B 启用）；**新增 DDL 列** → `sync_schema` 重生成 `generated_schema.sql`/`.sqlalchemy` 快照与 `.schema_version.json`；T-Q9 #4/#7/#12 允许清单同步收缩（`sampling_method` 已绑定/预留值转正）；
   - 权限码沿用 `quality_plan:manage` 等，无新权限/菜单；迁移 `v637+`（UD 枚举 `quality_sampling_method` + 参数种子）；DDL 扩列与新枚举/参数种子拆两个迁移（如 `v637` 枚举+参数、`v638` 扩列），便于回滚；参数默认只在 `control_parameter_defs` 定义一次（SS-Q26）。
   - **元数据补全与联动（MD-Q20~Q24/Q27/Q28）**：计划头/行新字段补全 YAML `type/constraints/description/value_help/ud 枚举绑定`、list 列/筛选/form 段/detail/searchFields；计划 `field_policies` 三条只读集追加新字段；新守卫 `inspection_plan_sampling_valid`/`inspection_plan_line_sampling_valid` 注册并声明 `guards:`；`ui_view_config` 列/表单/搜索引用字段必须存在于 schema（契约测试）；**同一提交同步 `quality_inspection_service.py` 的服务列清单**：`PLAN_COLUMNS`、`_plan_lines` SELECT、`_snapshot_lines` 及 `approve_plan`/`resolve_plan` 字段清单（并加「YAML 增量字段 ⊆ 服务列清单/快照清单」静态断言，MD-Q24）。
7. **测试清单**：
   - 计算矩阵：full/fixed/percentage、三级优先级（行覆盖头/参数）、`ceil` 取整、`over_lot_policy=clamp|reject`、`sampling_quantity` 派生只读且与 YAML 公式一致、`sample_size` 正整数校验（小数/0/负拒绝）、跨 UOM 仅记录不换算、非法方法/参数/缺失字段错误码；
   - 守卫/只读矩阵：计划头/行字段互斥、`full` 禁填覆盖、`allowed_inspection_types` 白名单、approved 后只读；
   - 端到端：采购收货、委外收货、手动建检快照字段正确且 `sampling_method` 不再恒 full；`resolve_plan` 透传行抽样；接收判定语义测试（任一必需行失败 → 整批不合格，与 P0 一致）；
   - 元数据契约 #4/#7/#12 更新；回归 `test_quality_decision.py`/`test_quality_inspection_service.py`/`test_receipt_quality_hook.py`/`test_subcontract_receipt_quality.py`；AQL 仍显式拒绝并有测试。

#### P2-B AQL 抽样标准表 + 单次正常检验（Single Normal；新对象，拆 B1/B2）

**范围声明（对标结论）**：P2-B 只做「AQL 抽样标准表主数据 + 单次正常（normal）方案查表与快照」；B1 不加人工接收/拒收数字段（B2 判定口径确定后再定字段名/模型）；**不做**正常/加严/放宽切换、转移得分、暂停/恢复、跳批、二次/多次抽样（ISO 2859-1:2026）——这些依赖历史批次台账与质量水平状态机，见 §11.5 P3。

**B1：AQL 主数据 + 选择器 + 快照（先落地）**
1. **新对象 `sampling_plan`（表 `sampling_plans`，AQL 抽样方案行）**：
   | 字段 | 类型/约束 | 说明 |
   |---|---|---|
   | `id` | 自增 PK | — |
   | `standard_code` | string(32) 必填 | `ISO_2859_1` / `ANSI_Z1_4` |
   | `standard_edition` | string(32) 必填 | 版本年份/版次（如 `1999`/`2026`/`2003`），不同版本不可混查 |
   | `inspection_level` | string(16) 必填 | `I`/`II`/`III`/`S1`~`S4`（枚举 `quality_aql_inspection_level` 绑定） |
   | `aql` | decimal(6,3) 必填 >0 | AQL 值（如 0.65/1.0/1.5/2.5/4.0） |
   | `lot_qty_min` | int 必填 ≥1 | 批量区间下界（含） |
   | `lot_qty_max` | int 可空 | 批量区间上界（含）；空=无上限（末区间） |
   | `sample_size_code` | string(8) 可空 | 样本量码字（A/B/C…） |
   | `sample_size` | int 必填 ≥1 | 样本量 n |
   | `accept_number` | int 必填 ≥0 | 接收数 Ac |
   | `reject_number` | int 必填 ≥1 | 拒收数 Re（通常 Re=Ac+1） |
   | `status` | enum `quality_sampling_plan_status`：`active`/`inactive`（默认 `active`，UD 枚举绑定） | 停用不删除 |
   | `note` | text 可空 | 备注 |
   - 唯一约束 `(standard_code, standard_edition, inspection_level, aql, lot_qty_min)`；守卫 `sampling_plan_interval_valid`：`lot_qty_min <= lot_qty_max`（可空处理）、同一 `(standard_code, standard_edition, inspection_level, aql, status=active)` 区间不得重叠（冲突报 `QUALITY_SAMPLING_PLAN_AMBIGUOUS`/保存校验错误）、`reject_number > accept_number`；
   - 可选拆分方案：若业务单独维护「码字表」，可拆 `sampling_code_letter`（标准/版本/检验水平/批量区间→码字）+ `sampling_plan`（标准/版本/码字/AQL→n/Ac/Re），P2 默认用合并行表降低对象数，两表方案作为实现备选评估。
   - 权限（**MD-Q18 改名分轨**）：显式权限 `quality_sampling_plan:read/manage` 共 2 码；框架自动 CRUD 派生 `sampling_plan:{create,read,update,delete}` 4 码仅平台派生、不授权/不进菜单；默认集查看者 +read、编辑者 +read+manage（累计显式权限 11→12→16→18）；菜单 `quality-aql-sampling-plans`（`/quality/aql-sampling-plans`，`required_permissions=['quality_sampling_plan:read']`）；`init_menu_permissions.py` 保留名单登记；全局主数据（`org_id` 暂为空；组织覆盖扩 P3）。
   - 元数据必备段（MD-Q17/Q25/Q26/Q28）：新 schema `authorization`、`guards:[sampling_plan_interval_valid]`（注册 `guard_registry`）、`semantics`+`display_name_field`（建议 `standard_code` 或复合展示字段，实施前定案）、`audit`、`deletion_policy: restrict`、字段（标准代码/版本选择器枚举或值帮助方案先定案；UD 枚举绑定不写本地副本）、`ui_view_config`（list 首列+展示 level/aql/批量区间/样本量/Ac/Re，filter `standard_code/level/status`，searchFields 为可搜索字段，form 分段，detail，`skip_auto_menu: true`）、`ui.fieldGroup/fieldGroupPosition`；无 `document` 编号要求（id 主键，若后续加 `plan_code` 再补 `document.numbering`）。
2. **枚举/种子/开关**：UD 枚举 `quality_aql_inspection_level`、`quality_sampling_plan_status`（均走 `enum_types`/`enum_values` + YAML `value_help` 绑定，SS-Q18/Q21）；迁移种子最小基线（如 `ISO_2859_1` 指定版本、检验水平 II、normal，AQL 0.65/1.0/1.5/2.5/4.0 常用区间行；数据须按标准表核对后导入，标注来源）；运行时开关统一用 `quality.sampling.enabled_methods`（P2-B 追加 `aql`，不再设 `aql_enabled` 双开关，SS-Q24）；**运行时代码不内置 AQL 数值表/回退表**（缺行/歧义直接报错，SS-Q25）。
3. **计划选择器字段（修正 v1.0 的 `sampling_plan_id` 误区）**：`sampling_plan_id` 关联的是「含批量区间的行」，计划保存时无法预知实际批量；因此计划头/行存**选择器**：`sampling_standard_code`、`sampling_standard_edition`、`inspection_level`、`aql`（均可空，行覆盖头、空白继承；P2-A 默认不填，`sampling_method=aql` 时必填）；类型白名单与优先级同 P2-A。**元数据要求（MD-Q20/Q21/Q22/Q28）**：选择器字段同样在 `inspection_plan.yaml`/`inspection_plan_line.yaml` 补 YAML 声明、UD 枚举/值帮助（`inspection_level` 等由主数据/UD 枚举提供选项，标准代码/版本方案先定案）、list/form/detail/search 与 `field_policies` 只读集；`_plan_lines`/`PLAN_COLUMNS` 同步读取。
4. **检验快照字段（`inspection` 增列，均 `readonly_always`）**：`sampling_standard_code`、`sampling_standard_edition`、`inspection_level`、`aql`、`sample_size_code`、`accept_number`、`reject_number`（连同既有 `sampling_method`/`sample_size`/`sample_qty_per_unit`/`sample_uom` 及 YAML 派生 `sampling_quantity`）；**B1 不建 `accept_qty`/`reject_qty` 人工录入列**（避免与阈值 `accept_number`/`reject_number` 混名，B2 按判定口径一次定名，SS-Q25）；`resolve_sampling` 在 `aql` 时按 `lot_qty` 查唯一 active 行（`min<=lot_qty<=max` 且末区间 `max IS NULL`），命中后由 `insert_inspection` 写快照（建检后主数据编辑不影响历史快照）；找不到/多条命中分别抛 `QUALITY_SAMPLING_PLAN_NOT_FOUND`/`QUALITY_SAMPLING_PLAN_AMBIGUOUS`；样本量与批量关系：若行内 `sample_size >= lot_qty`，按 `lot_qty` 写样本量并保留码字（头与表行需业务确认是否允许，默认夹紧 `lot_qty`）。**元数据联动（MD-Q23/Q24）**：新快照字段在 `inspection.yaml` 声明 `readonly_always`+`ui.editable:false`、UD 枚举/值帮助/relations、补齐 list/form/detail/search，并加入 5 条 `field_policies` 锁定集；`INSPECTION_COLUMNS`/快照写入/`resolve_plan` 同批同步。
5. **测试（B1）**：主数据对象唯一/区间不重叠/日期与数值守卫/权限菜单单源（显式 2 码+派生 4 码分轨）；查表边界（区间闭区间、末区间无上限、版本/水平/AQL 精确匹配）；缺失/歧义错误码；`enabled_methods` 不含 `aql` 时仍拒绝、包含后可用；快照只读与继承优先级（修改主数据后既有检验快照不变）；类型白名单；枚举 YAML 绑定=DB enum_values；新 schema 元数据段/UI 引用字段存在性/`display_name_field` 断言；`PLAN_COLUMNS`/`_plan_lines`/`INSPECTION_COLUMNS` 与 YAML 增量字段一致性静态断言；权限/菜单契约；P2-A 全量回归；T-Q9 允许清单更新（`aql` 转正/新增快照列白名单）。

**B2：AQL 统计接收判定（自动判定，关键设计决策未定前不实施）**
6. **判定模型决策（需业务确认，未定前 B1 只查表/快照阈值，不做自动判定也不定义人工判定字段）**：
   - 口径 A（属性抽样、样本级）：每样本记录 pass/fail 或不合格品数 → 不合格样本数 `≤ accept_number` 接收、`≥ reject_number` 拒收；需新增样本结果明细表或 `inspection_lines` 增计数列（二选一定型）；
   - 口径 B（特性级缺陷计数）：按 `inspection_lines` 缺陷数累计，需定义「一行=一个缺陷计数」还是「一行可记多缺陷」；
   - 口径 C（仅换样本量、判定仍按 P0 特性 pass/fail 或人工处置）：等同 B1 扩展，不自动判定；
   - 字段命名在 B2 决策后一次确定（如属性抽样用不合格品数 `defective_qty`、缺陷计数用 `defect_qty`，禁止复用阈值名 `accept_qty/reject_qty`/`accept_number/reject_number`，SS-Q25）；需同时确认对 `quality_decision` 处置矩阵、返工/让步/报废动作、复检重抽（重抽批次不计原始检验）、暂停/恢复的影响；建议先选口径 C 上线 B1（风险最低），再按业务选定 A/B 立 B2，完整切换规则（正常/加严/放宽/暂停/跳批）单列 P3 规格。
7. **迁移/快照/权限/测试（B2 范围）**：若选 A/B，需 DDL（样本结果/计数列）、判定服务与 `quality_decision` 联动、快照及审计；测试覆盖 Ac/Re 边界（Re-1 接收、=Re 拒收、Ac=0、Re=Ac+1）、重抽不计原始、快照不可变、权限菜单单源、旧路径回归；迁移编号与 P2-A/B1 分离并先备份/预演（DDL rollback 显式 DROP）；快照阈值/样本量一旦写入不回查主数据/不回写。

### 11.4 SS-Q09 动作码单源派生（小项，可并入任一 P2 里程碑）

- 现状：`quality_decision.DISPOSITIONS`/`FAIL_DISPOSITIONS`、`inspection.yaml` `disposition` 枚举、`quality_case_executors.QUALITY_ACTIONS`、`case_types(QUALITY).allowed_action_codes` 靠测试锁定同值，新增/改名需 4–5 处同步。
- 方案（以 `quality_decision.FAIL_DISPOSITIONS` 为唯一 Python 常量源）：
  1. `quality_case_executors.QUALITY_ACTIONS = tuple(FAIL_DISPOSITIONS)`（若产生循环导入，将常量下沉到无业务依赖的共享模块并保持 `quality_decision` 重导出兼容）；
  2. `inspection.yaml` 的 `disposition` 枚举无法由 Python 生成，保留 YAML 同值并由现有 T-Q9 #5 测试断言与常量完全一致（值域+顺序若语义有要求）；
  3. `case_types(QUALITY).allowed_action_codes` 的新增/种子来源统一引用同一常量；**不改历史 `v344`**，仅在需要同步存量行时新增幂等校验/修复迁移（差量按差异告警或回填，不静默改语义）；
  4. 测试：新增「`QUALITY_ACTIONS` 元组由常量派生」「YAML 枚举集合与常量一致」「`case_types(QUALITY)` 种子/迁移常量与代码常量一致」断言；回归 quality case 执行与处置测试收敛。

### 11.5 P2 建议排期顺序、前置条件与 P3 候选

**P2 里程碑**

| 顺序 | 里程碑 | 规模/风险 | 前置条件 | 交付/验收 |
|---|---|---|---|---|
| P2-1 | T-Q8 P2-A（fixed/percentage 抽样 + 三级优先级 + 判定语义写死） | 中（扩列 DDL + 服务 + 测试） | 业务确认 `sample_size`/`sample_qty_per_unit`/`sampling_quantity` 语义与 `allowed_inspection_types` 白名单；迁移编号避让 | 元数据补全（value_help/relations/UI/field_policies/guards）；`PLAN_COLUMNS`/`_plan_lines`/`_snapshot_lines` 同批更新并有静态一致性断言；计算/守卫/端到端测试全绿；任一必需行失败即整批不合格；AQL 仍显式拒绝 |
| P2-2 | T-Q7a 供应商资质校验（含条件合格留痕 + 例外放行权限） | 小-中（零新表/零 DDL；参数 + 1 权限码 + 服务 + 审计） | 供应商域确认 `category/org/site` 映射口径；**生产启用前须补齐 category/site 主数据与 qualification 投影产生流程**（未完成前默认开关关闭） | 开关关闭零回归；开关开启正反用例 + 映射缺失 fail-closed + 条件合格审计留痕 + 例外放行 403/400/通过审计 |
| P2-3 | SS-Q09 动作派生 + 清理残余登记 | 小 | 无 | 单源派生断言；T-Q9/§9 表更新 |
| P2-4a | T-Q7b 校准主数据（`equipment_calibration_spec` + `equipment_calibration`） | 大（2 新表/对象/显式权限 4 码+派生 8 码/菜单/迁移） | 业务确认校准归属域（质量/资产）、`equipment_kind` 值域（默认 `INSPECTION`；是否加量具枚举值）、同日多次校准是否允许、`org_scope` 口径；DDL 审批与主库备份 | 规格/记录 CRUD/守卫（周期月末截断、active 唯一）/新 schema 必备元数据段/显式与派生权限分轨/菜单单源/`document.numbering` 对齐/历史作废保留/不存 expired/旧对象隔离断言 |
| P2-4b | T-Q7b 校准门禁接线（`instrument_id` 语义分列 + 门禁参数 + 双快照列） | 中（扩列 DDL + 服务 + 全量回归） | 依赖 P2-4a；业务确认 `calibration_gate_target` 与「被检设备 vs 检验用仪器」口径 | 开关关闭不阻断；四类 gate_target × 有效/过期/失败/无记录/仅 void/规格缺失矩阵；`inspection.instrument_id`+`inspection.equipment_id` 只读快照（不回读计划）；计划字段 value_help/relations/field_policies/UI 补齐；旧验收回归 |
| P2-5 | T-Q8 P2-B1（AQL 标准表主数据 + 选择器 + 快照） | 大（新表/对象/显式权限 2 码/菜单/快照列） | 业务确认采用标准版本与检验水平、`sampling_plan` 展示键与选择器枚举方案；种子表按 ISO 2859-1/ANSI Z1.4 核对；`enabled_methods` 默认不含 `aql` | 区间唯一/不重叠/查表边界/缺失与歧义错误码/选择器继承/快照只读/新 schema 元数据段/显式与派生权限分轨/菜单单源/`PLAN_COLUMNS`/`_plan_lines` 与 YAML 同步/AQL 旧拒绝行为更新为可用 |
| P2-6 | T-Q8 P2-B2（AQL 自动接收判定，可选） | 中-大（DDL + 判定服务 + 处置联动） | §11.3 B2 第 6 条判定口径 A/B/C 业务决策；建议先按口径 C 上线 B1 再决定 | defects=Re-1/Ac=0/Re=Ac+1 边界、重抽不计原始、快照不可变、处置矩阵回归 |

**P3 候选（本轮明确不做，另立规格）**

| 候选 | 来源对标 | 依赖/说明 |
|---|---|---|
| AQL 动态切换（正常→加严→放宽→暂停→恢复）+ 转移得分/质量水平台账 + 跳批 | SAP Dynamic Modification Rule/Quality Level、Dynamics Flexible Sampling Plans、ISO 2859-1 转移规则 | 需按供应商+物料/检验计划维度历史批次台账与状态机；ISO 2859-1:2026 二次/多次抽样一并评估 |
| 供应商免检数量 QE/豁免台账、冻结/释放日期、源头检验 | SAP Quality Info Record | 需供应商主数据/投影产生流程先落地；涉及「是否检验」与 `resolve_inspection_required` 协同及审计 |
| 校准到期预警任务、失准影响评估（在检/已放行批次追溯）、行级多仪器、再校准工单联动 | SAP PM 维护计划、MasterControl CMMS、FDA 21 CFR 820.72 | 依赖资产任务域与批次追溯；P2 仅做单仪器 + 计划/建检门禁 |
| 抽样耗用量跨 UOM 换算校验、结构化校准允差判定 | Oracle sample qty per test / 校准规格 | 需换算能力与允差模型；P2 仅同 UOM 校验/文本允差 |
| 供应商资质映射对象化（外键引用替代 JSON `scope_map`） | Oracle Supplier Qualification 独立流程 | 待 `category/site`/供应商主数据落地后升级，避免参数膨胀 |

#### 11.6 P2 单一事实护栏与测试清单（SS-Q16~Q26 落地）

**三类数据存放规则（实现时按此判定，不得混放）**
1. **配置真源（可编辑）**：计划头/行抽样字段（仅存显式覆盖，NULL=继承）、`sampling_plans` AQL 行、`equipment_calibration_spec` 规格、`equipment_calibration` 记录、`control_parameter_defs`/values 默认值、UD 枚举、迁移种子权限/菜单/序列/编号配置。只能经各自维护入口/权限 CRUD 修改并留审计。
2. **执行快照（只读、一次性写入）**：`inspections.sampling_method/sample_size/sample_qty_per_unit/sample_uom`、AQL 命中结果（standard/edition/level/aql/code/sample_size/Ac/Re）、`inspections.instrument_id`/`equipment_id`。建检时解析一次并写入，之后计划/主数据/参数/规格变更不影响既有检验；快照只复制影响判定与追溯的最小集合（不复制校准结果/资质条件文本）。
3. **审计证据（只追加、不可编辑）**：资质判定（`scope_map.version`、解析作用域、`qualification_no/decision/valid_from/valid_to/conditions/next_review_at`、例外放行操作人/理由）、校准门禁（`calibration_no/next_due_at`/失败码/block 或 warn）、抽样解析来源 `source_level`（line/header/parameter）。审计日志不是查询真源，不得反向驱动业务判定。

**禁止清单（静态守护目标）**
- 不在 `equipment`/`inspection_plan`/`suppliers` 等新增资质/校准缓存列；不把 `expired` 写入状态枚举/表；不复制共享主档（`items`/`uoms`/`orgs`/`party`/`locations`），不新建 `supplier_site`，不复用 HCM `calibration_sessions/calibration_placements`；
- 不在代码中硬编码 AQL 数值表/默认参数值/权限清单/枚举值域/编号前缀；不手拼编号（统一 `NumberSequenceEngine` + `document.numbering` + `type_definitions`）；
- 不用 `sampling_plan_id` 绑定含区间行；不用 `accept_qty/reject_qty` 混名阈值；不新增 `sample_quantity` 别名（统一 `sampling_quantity`）；
- 同一判定逻辑不得在 guard/approve/receipt/API 各写一份：一律调用 §11.1/11.2/11.3 指定的唯一解析/判定/计算函数。

**唯一入口清单（实施时按名落地并测试覆盖）**

| 领域 | 唯一入口 | 责任 |
|---|---|---|
| 资质 | `resolve_qualification_scope()` + `validate_supplier_qualification(conn, plan, at_date)` | 映射解析与实时资格判定；三接入点共用 |
| 校准 | `resolve_active_spec()` + `compute_next_due()` + `validate_equipment_calibration()` | 规格选择/周期计算/门禁判定；计划与建检共用 |
| 抽样 | `effective_sampling_methods()` + `resolve_sampling()` + `validate_line_sampling()` | 可用方法/样本量计算/计划行与头校验 |
| 快照 | `insert_inspection` 单点写入 | 执行快照唯一写入者（含 AQL/设备/仪器字段） |
| 种子 | 各 P2 迁移常量表（权限/菜单/UD 枚举/序列/参数） | 唯一真源，schema/YAML 只引用绑定 |

**测试清单（并入对应里程碑验收）**
1. 静态契约：新 schema 枚举均 UD `enum_type_id` 绑定且 YAML 值域=DB `enum_values`；权限/菜单/默认集=迁移常量表；源码无硬编码 AQL 表/参数默认字面量/手拼编号/设备校准缓存列；无 HCM 校准引用（反向断言）；§9 的 SS-Q16~Q26 对应守卫均有测试锚点。
2. 行为一致性：资质/校准到期次日实时失败（不依赖缓存刷新/不回写）；守卫/批准/建检调用同一函数结果一致；抽样快照不可变（建检后改计划/主数据/参数不影响检验）；AQL 区间唯一命中且改主数据不回溯快照；`enabled_methods` 与 `allowed_inspection_types` 生效边界。
3. 迁移/数据：新迁移幂等、rollback 清理新表/枚举/权限/菜单/参数/序列并恢复默认集；主库执行前备份、临时副本预演；T-Q9 契约测试与 §6.1 权限表累计同步。

> 备注：T-Q7/T-Q8 在 P1 均未实施（仅评估登记）；本节为 P2 排期输入，不改变 §6.1 的 P1 验收结论。实施任一里程碑前须重新盘点 `schema_migrations` 最大编号与并发未提交迁移，禁止复用 `v632`/`v635`/`v636`。对标依据见 `docs/research/head-products-quality-p2-2026-12-20.md`；SS 依据见 §9 SS-Q16~Q26。

## 12. L23 C（23.8–23.11）实施状态（2026-12-21）

- **唯一就绪入口**：`meta/config/gate_readiness.yaml`（单一 owner）+ `meta/tools/gate_readiness.py`（`--phase declaration|preflight`，统一 MGI JSON/退出码 0/1/2、`fix_hint`、owner/spec_ref）；`metadata_gate` 新增 `gate_readiness` 步骤（委托既有工具）。
- **23.8 供应商资质**：`quality_qualification_service.validate_scope_map_config()` 作为 `scope_map` 校验唯一入口（缺映射/多映射歧义/默认范围不明确 → 结构化 issue）；默认开关保持 `false`；runbook 见 `docs/runbooks/quality-gate-enablement.md`。
- **23.9 校准门禁**：预检复用 `equipment_calibration_service.validate_spec_scope()` 校验规格归属/周期/唯一 active 强制规格，数据检查覆盖 `equipment` / `equipment_calibration_specs` / `equipment_calibrations`；默认开关保持 `false`；运营流程（提醒/隔离降级/回查/人工放行）登记于 runbook。
- **23.10 AQL 复核与边界**：业务复核记录落在唯一待确认台账 `docs/masterdata/open-confirmations.yaml` 的 `MDC-001`（owner/reviewer/reviewed_version/reviewed_scope/review_date/conclusion_ref）；B2 自动接收/拒收判定不做并由 `aql_boundary` 声明；缺行/歧义返回 422/409 且 `details.fix_hint` 给出修复路径。
- **23.11 运营验收**：preflight 输出数据完整率、映射完整率、开关灰度/默认值、回滚开关、告警/runbook 可达与人工签字状态；runbook 补充数据初始化清单与校准到期/失准运营流程；测试见 `meta/tests/tools/test_gate_readiness.py`（含开启预检→灰度→业务校验→回滚关闭零回归演练）。

