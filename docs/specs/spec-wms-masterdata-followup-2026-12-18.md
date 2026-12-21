# WM 主数据待办细化 Spec（2026-12-18）

> [EM-P1 边界注记 2026-12-18]（spec-masterdata-enterprise-followup-2026-12-18）：`lock_code` 为域内硬枚举，不并入全局 `reason_code`；`functional_location`/`replenishment_policy`/`inventory_locks.serial_id` 仍为 P2 backlog；`location_fulfillment_profile` 为履约策略真源，`store_profiles` 为零售经营属性真源，均引用 `location.location_id`。

> 状态：已实施（2026-12-18，分支 `wm-masterdata-main`；实施校准见 §5 与 MD-F7）
> 来源：
> - [spec-wms-masterdata-foundation-impl-2026-11-23.md](spec-wms-masterdata-foundation-impl-2026-11-23.md) §9.4「本次不做（明确延后）」
> - [spec-wms-masterdata-foundation-2026-11-23.md](spec-wms-masterdata-foundation-2026-11-23.md) SOT / MD / AC
> - 2026-12-18 WM 主数据研究结论
>
> 目标：把「已声明未执行」的主数据约束补成可运行、可测试、可审计的服务层能力，不改变一期已落地的对象结构与零行为突变原则。
> 非目标：不新增主数据对象，不重写库存账/作业任务模型，不实现 P2 的 `functional_location` / `replenishment_policy` 扩展字段。

---

## 0. 实现契约摘要（≤50 行）

- **不改既有 DDL 语义**：本轮 10 项待办中仅 `inventory_locks.serial_id` 可补外键声明；其余只加服务层校验、YAML action、种子数据、lint/测试，不动表结构、不加容量/占用列。
- **单源原则**：库位行为/容量只读 `location_class`；混组织只读 `allow_mixed_org`；HU 规格只读 `container_type`；作业区成员只走 `work_area_locations`；容量占用按 SOT-27 读时聚合，禁止落列或用任务行估算。
- **入口统一**：新增共享服务 `meta/services/location_masterdata_service.py`（因分层守卫 L2/D09 要求模块名匹配 `^location`，从初稿 `wms_masterdata_service.py` 更名，未放宽 `layering_baseline.json`），提供 `compute_location_check_digit`、`render_location_format`、`location_format_preview_generate`、`location_generate_code`、`verify_location_scan`、`assert_location_org_allowed`、`assert_hu_line_org`、`validate_container_type_allowed`、`get_location_hu_policy`、`get_location_occupancy` 等纯函数/服务函数；现有 `handling_unit_service.py` / `work_execution_service.py` / `inventory_posting_service.py` 路径统一复用，禁止各写一份。
- **action 声明**：引擎编码预览使用 BO YAML `actions` + `action_runtime` 声明，路径统一 `/api/v2/action/<object>.<action>`，走 `bo_action_registry` 契约校验（input/output schema、idempotent、permission）。
- **参数（已由既有 W8 实现承担）**：容量校验参数键沿用既有单一 manifest `meta/core/asset_rule_params.py` 的 `asset.wms.location_capacity_mode`（取值 `off | warn | block`，默认 `off`），不重复新增 `wms.location_capacity_check_mode`；读取走既有 `_rule_mode`/参数 manifest，非法值按 `off` 处理并告警。
- **错误码**：全部登记 `meta/core/error_codes.py` + 消息目录；HTTP 422 用于业务拒绝，404 用于格式/对象不存在。
- **兼容历史数据**：历史 `locations.check_digit` 为空时，RF 扫码校验降级放行并记审计，不阻断上线；下次写入自动补算。
- **种子数据（单源）**：播种清单只维护一份 `meta/seeds/wms_masterdata.yaml`（参考 `meta/seeds/pricing.yaml` 的声明式记录）；迁移、`verify`、测试全部读取同一清单，禁止在迁移代码/测试/文档各抄一份值。迁移只负责把清单按 `tenant_id + code` 幂等写入（已存在则跳过），必须提供 `verify` / `rollback` / `migrate_pg`；`verify` 还需校验清单字段值均命中对应 BO YAML 的字段/枚举声明。
- **派生字段元数据**：`location.check_digit` 的 YAML `semantics` 必须准确声明 `derived: true` + `readonly: true`（去掉与之冲突的 `immutable: true`），使通用保存/导入/UI 统一忽略手填值；派生算法只保留一个实现（`mod97_2`），写入 hook、生成预览、RF 校验、测试全部复用。
- **行为策略注册**：`hu_policy` / `allow_mixed_org` / 容量字段的规则读取必须来自 `location_class` 元数据；服务内以策略注册表（`HU_POLICY_STRATEGIES`，key 为声明的枚举值）分发，测试断言 key 集合与 YAML 枚举一致，避免散落 `if` 复制口径。占用口径只保留一个 SOT-27 helper（`location_masterdata_service.get_location_occupancy`），`work_execution_service._location_occupancy` 委托调用。
- **禁止**：不改 `inventory_balances` 以通过容量/混组织校验；不写 `stock_status` 代替锁定；不新增 `location.work_area_id`；不为了校验绕过 `handling_unit_service` 直接删除 HU 行。
- **测试入口**：只允许 `python d:\filework\test.py --root <worktree> --file <测试文件>`；新增用例放 `meta/tests/test_masterdata_wms_followup.py`（或并入 `test_masterdata_wms.py`），并跑原有 `test_masterdata_wms.py` 回归。
- **元数据门禁**：改 YAML 后必须过 `sync_schema --generate`、`gen_tenant_tables --check`、`gen_uid_type_codes --check`、`schema_lint`、`declaration_gate`、`validate_ui_view_config`、`lint_tests`、分层守卫。

### 0.1 新增错误码清单（统一登记）

| 错误码 | HTTP | 触发 |
|---|---|---|
| `LOCATION_FORMAT_NOT_FOUND` | 404 | 未找到匹配的库位编码格式 |
| `LOCATION_FORMAT_VALUE_INVALID` | 422 | 分段取值缺失/超长/含非法字符 |
| `LOCATION_GENERATE_LIMIT_EXCEEDED` | 422 | 预览生成数量超上限（>50） |
| `LOCATION_SCAN_MISMATCH` | 422 | RF 回扫库位编码与 `check_digit` 不匹配 |
| `LOCATION_CONTAINER_TYPE_NOT_ALLOWED` | 422 | 容器类型不在 `location_class_container_types` 允许组 |
| `CONTAINER_TYPE_INACTIVE` | 422 | 容器类型已停用/不存在 |
| `LOCATION_ORG_MISMATCH` | 422 | 非混组织库位与库存/单据组织不一致 |
| `LOCATION_MIXED_ORG_FORBIDDEN` | 422 | `allow_mixed_org=false` 的库位出现第二个 org 库存 |
| `HU_MIXED_ORG_FORBIDDEN` | 422 | 同一 HU 混装不同 org 的库存 |
| `HU_AUTO_UNPACK_FAILED` | 422 | `hu_policy=forbidden` 库位自动拆包失败（事务回滚） |
| `LOCATION_CAPACITY_EXCEEDED` | 422 | 投影占用超出 `location_class` 容量上限（仅 `block` 模式） |
| `UOM_CONVERSION_MISSING` | 422 | 容量比对所需 UoM 换算缺失（仅 `block` 模式；`warn` 记录痕迹放行） |

> 实施说明：以上错误码已全部登记 `meta/core/error_codes.py` 与 `meta/messages/message_catalog.yaml`。既有 W8 容量实现当前抛 `LOC_CAPACITY_EXCEEDED`（`asset_rule_codes.py`），本轮不改既有契约以免破坏既有测试；`LOCATION_CAPACITY_EXCEEDED` / `UOM_CONVERSION_MISSING` 代码已登记，供后续统一替换。

---

## 1. 待办任务总览

| 编号 | 待办 | 优先级 | 关联 SOT / MD / AC | 类型 |
|---|---|---|---|---|
| MD-F1 | 库位分类与锁定代码种子数据（M3/M5） | P0 | §7 M3/M5 | 迁移/种子 |
| MD-F2 | `check_digit` 自动重算 + RF 回扫校验 | P1 | SOT-10 / AC-10 | 服务/拦截器 |
| MD-F3 | 库位编码生成预览动作（`location.generate_code` / `location_format.preview_generate`） | P1 | §4.1 / §4.4 | action/服务 |
| MD-F4 | 容器类型允许组入库校验 | P1 | AC-09 | 服务层 |
| MD-F5 | 混组织入库/装箱校验（库位 + HU） | P1 | MD-25 / MD-33 / AC-11 | 服务层 |
| MD-F6 | `hu_policy=forbidden` 库位自动拆包 | P1 | MD-26 | 服务层 |
| MD-F7 | 库位容量 W8 接线（P1.5，默认 `off`） | P1.5 | SOT-26/27 / MD-35 / AC-25 | 服务层 |
| MD-F8 | MD-28 静态 lint + `warehouse_tasks` / `task_groups` restrict_on | P1 | MD-28 | lint/元数据 |
| MD-F9 | `inventory_locks.serial_id` 外键补齐 | P2 | §4.7 | schema/守卫 |
| MD-F10 | 开发库同步与回归验证 Runbook | P1 | §7 / 交付 | 操作规范 |

建议实施顺序：**F1 → F2 → F3 → F4 → F5 → F6 → F7 → F8 → F9 → F10**。F2/F3 无业务数据依赖，可并行；F4/F5/F6/F7 共享 `handling_unit_service` / 上架路径，建议同一分支串行避免互相踩踏。

---

## 2. 分项任务详述

### MD-F1 种子数据：库位分类 + 锁定代码

**文件/迁移**
- **单源清单**：新增 `meta/seeds/wms_masterdata.yaml`（结构：`domain: wms_masterdata`、`tenant_id: 1`、`records.location_class[]`、`records.lock_code[]`），本文下表是清单的评审基线；实际值只在 YAML 中维护一份。
- 新增迁移：`meta/migrations/vNNN__wms_masterdata_seeds.py`（版本取实施时最新 +1；文件结构对齐既有迁移：`MIGRATION_NAME`、`migrate_conn`、`migrate_pg`、`verify_conn`、`rollback`），通过共享 loader（参考 `meta/core/pricing_seed.py`）读取上述清单。
- 依赖表：`location_classes`、`lock_codes`；按 `tenant_id + code` 幂等插入，已存在不覆盖；种子字段值必须是 BO 声明中存在的枚举/合法类型（`verify` 校验，防止清单与 BO YAML 漂移）。

**6 个库位分类（`location_classes`）**

| code | name | is_storable | is_pickable | is_receiving | is_staging | hu_policy | allow_mixed_org | cycle_count_enabled | stocking_role | status |
|---|---|---|---|---|---|---|---|---|---|---|
| `RECEIVING` | 收货区 | 1 | 0 | 1 | 0 | optional | 0 | 0 | storage | active |
| `PICK` | 拣货区 | 1 | 1 | 0 | 0 | optional | 0 | 1 | storage | active |
| `RESERVE` | 储备区 | 1 | 0 | 0 | 0 | optional | 0 | 1 | storage | active |
| `STAGING` | 暂存区 | 1 | 0 | 0 | 1 | optional | 0 | 0 | storage | active |
| `QUARANTINE` | 隔离区 | 1 | 0 | 0 | 0 | optional | 0 | 0 | quarantine | active |
| `RETURNS` | 退货区 | 1 | 0 | 1 | 0 | optional | 0 | 0 | storage | active |

- 所有行：`org_id = NULL`、容量三字段与 `storage_uom_id/weight_uom_id/max_qty_uom_id = NULL`、`allow_negative=0`、`is_capacity_override=0`；未列字段用列默认值。
- `location_class_policy_invariants` 守卫必须能通过（`allow_negative=1` 与 `hu_policy=required` 互斥等）。

**3 个锁定代码（`lock_codes`）**

| code | name | scope_level | block_planning | block_reservation | block_pick | block_ship | block_receipt | block_count | status |
|---|---|---|---|---|---|---|---|---|---|
| `QUALITY` | 质保锁定 | batch | 1 | 1 | 1 | 1 | 0 | 1 | active |
| `RECALL` | 召回锁定 | batch | 1 | 1 | 1 | 1 | 1 | 0 | active |
| `CUSTOMER_HOLD` | 客户冻结 | item | 1 | 1 | 1 | 1 | 0 | 0 | active |

**验收/测试**
- 重复执行 `migrate_conn` 不产生重复行；`verify_conn` 检查 6+3 行且关键字段匹配；`rollback` 仅删除本迁移播种且无业务引用的行（有引用则保留并报告）。
- 测试断言不覆盖租户 2 已有同名记录。

---

### MD-F2 `check_digit` 自动重算 + RF 回扫校验

**算法（本次固化，不得后续漂移）**
- `compute_location_check_digit(code)`：
  1. `normalized = str(code).strip().upper()`
  2. `total = Σ ((i + 1) * ord(ch))`（i 从 0 开始）
  3. 返回两位十进制字符串：`f"{total % 97:02d}"`
- 固定测试向量：`WH01 → "86"`（`(87*1+72*2+48*3+49*4)=571, 571%97=86`）、`A-01 → "10"`（`495%97=10`）；实现与测试共用同一函数。
  - 校准说明：初稿笔误将 `WH01` 写成 `"41"`，与同节公式冲突；以公式与可复核算术为准修正为 `"86"`。

**写入路径**
- 新增持久化拦截器（或等价统一写入 hook，放置在 `meta/core/interceptors` / 现有 persistence interceptor 注册链），仅在 `locations` 新增/修改且 `code` 发生变化时回写 `check_digit`：
  - 忽略请求 payload 里手填的 `check_digit`，始终以 `code` 重算覆盖；
  - `code` 未变且已有 `check_digit` 时不重复写；`code` 置空非法由既有 pattern 校验拦截；
  - 兼容迁移前历史空值：已有行首次更新其他字段时补算并写回，不要求全表回填任务（可选提供幂等回填脚本，但不在启动时全表扫描）。
- 同步修正 `location.yaml` 中 `check_digit` 的元数据：
  - `description`: “派生自 code（算法 mod97_2），服务写入、只读”；
  - `semantics`: `derived: true`、`readonly: true`、`unique: false`；**移除 `immutable: true`**（它表达“写入后不可变”，与 code 变更需重算冲突）；
  - `ui.widget`: 保持 `input` + `readonly: true`，不得接受手填。
- 文档/算法标识统一为 `mod97_2`，实现函数只允许 `location_masterdata_service.compute_location_check_digit` 一份；禁止在 YAML 表达式、前端或迁移中复写公式。

**RF 回扫**
- 在 `location_masterdata_service` 提供 `verify_location_scan(ds, scanned_code, expected_location=None)`：
  - 输入格式接受 `code`（仅匹配库存编码）或 `code + check_digit`（拼接，不要求分隔符）；去首尾空白、统一大写后比较；
  - 若 `expected_location` 提供：当 `stored check_digit` 非空时，比对扫码尾部两位与 `stored check_digit`，不一致抛 `LOCATION_SCAN_MISMATCH(422)`；
  - 若历史行 `check_digit` 为空：放行，写入 `audit_logs`（`object_type='location'`, `action='scan_legacy_check_digit'`）一次并继续；
  - 扫码值多于 code 尾部的两位但不匹配视为错误；不泄露额外库位信息。
- 在 RF 移动/作业入口（现有移动端库位扫码解析处）调用该 helper；如当前无统一 RF 库位扫码入口，先新增 `POST /api/v2/action/location.validate_scan`（YAML `action_runtime` 声明，permission `location:read`，idempotent=true，governance=none）供前端调用。

**验收/测试**
- AC-10：新建/更新 `code` 后 `check_digit` 自动变化；手填 `check_digit` 无效；扫码拼接正确通过；尾数错误 `LOCATION_SCAN_MISMATCH(422)`；历史空值放行并写审计。
- 测试覆盖 create、update code、import/批量保存（若存在）三条入口；同函数测试固定向量。

---

### MD-F3 库位编码生成预览动作

**YAML 声明（`location.yaml` / `location_format.yaml`）**
- `location.yaml` 增加：
  - `actions`：`id: location_generate_code`, `method: POST`, `path: "/api/v2/action/location.generate_code"`, `action_ref: location.generate_code`, permission `location:create`。
  - `action_runtime`：handler `meta.services.location_masterdata_service:location_generate_code_action_handler`，`governance: none`，`idempotent: true`（只读预览，无审计写）。
- `location_format.yaml` 增加：
  - `actions`：`id: location_preview_generate`, `method: POST`, `path: "/api/v2/action/location_format.preview_generate"`, `action_ref: location_format.preview_generate`, permission `location:create`。
  - `action_runtime`：handler `meta.services.location_masterdata_service:location_format_preview_generate_action_handler`。

**输入 / 输出契约**
- 共同输入（JSON object）：
  ```json
  {
    "format_id": 1,
    "format_code": "BIN_4SEG",
    "warehouse_id": 12,
    "values": {"A": "01", "R": "02", "C": "03", "L": "04"},
    "count": 1
  }
  ```
  - `format_id` / `format_code` 二选一；都缺时按 `warehouse_id` 查专属格式，再回退 `warehouse_id IS NULL` 的全局格式；仍无则 `LOCATION_FORMAT_NOT_FOUND(404)`。
  - `values` 键支持分段 `label` 或字符串化的 `seq`；缺失/超长/非法字符 → `LOCATION_FORMAT_VALUE_INVALID(422)`；`count` 默认 1、范围 1..50，超限 `LOCATION_GENERATE_LIMIT_EXCEEDED(422)`。
- 生成算法：按 `location_format_segments.seq` 升序拼接；每段先按 `pad_char`（空则空格/0，按 schema 默认）左补齐至 `length`（若 length 为 0 不补齐），超长报错；段间用 `separator` 连接；返回候选列表 `[{code, check_digit, segments: [{seq, label, value}]}]`。
  - `check_digit` 复用 MD-F2 算法随候选返回，方便前端预览；
  - 不因 `locations.code` 已存在而失败，可选在返回项标记 `exists: true/false`（只读查询），但绝不写库。
- 职责分层（避免两套生成逻辑和跨对象耦合）：
  - 纯渲染函数 `render_location_format(format_row, segments, values)` 只做模板拼接/补位/校验，**不访问数据库**；
  - `location_format.preview_generate` 只读格式定义并调用纯渲染函数，不查询 `locations`，返回 `{format, candidates}`；
  - `location.generate_code` 在纯渲染结果上追加 `exists` 冲突标记（`locations.code` 只读查询），返回 `{format, candidates:[{code, check_digit, exists, segments}]}`；
  - 两个 action handler 只做入参解析/权限转交/输出包装，业务规则全部在共享 service。
- 输出统一 `{format: {id, code, warehouse_id}, candidates: [...]}`；`count > 1` 时若 `values` 中的数值段需要递增不在本规格自动推演，仅原样返回同一候选集合（去重），避免擅自解释业务流水号。

**验收/测试**
- 调用前后 `locations` 行数不变；格式缺失、段值超长、count 超限分别返回对应错误码；仓库专属格式优先于全局；`check_digit` 与 F2 一致；无权限返回 403。

---

### MD-F4 容器类型允许组入库校验

**规则**
- 目标库位（或作业库位）存在 `location_class_id` 且该类在 `location_class_container_types` 有任意行时，进入该库位的 HU 的 `container_type_id` 必须命中允许组。
- 无任何行 = 不限制（兼容存量）；`container_type_id` 为空的历史/散货不校验。
- 容器类型必须存在且 `status='active'`，否则 `CONTAINER_TYPE_INACTIVE(422)`；不命中允许组 → `LOCATION_CONTAINER_TYPE_NOT_ALLOWED(422)`，错误详情带 `location_class_id`、`container_type_id`、`allowed_container_type_ids`。

**接入点**
- `handling_unit_service.py`：建 HU/改 `container_type_id`/放置位置（`location_id` 变更）前调用共享 `validate_container_type_allowed(ds, location_id, container_type_id)`。
- `work_execution_service.py`：上架确认/装箱路径（已有 `_pack_hu_type` 读取类型处）调用同一函数，避免仅拦其中一条路径。
- 不修改容器白名单对象结构；如库位未挂 class，直接通过。

**验收/测试**
- AC-09：允许组内通过；组外拒绝（建箱/上架）；无白名单通过；停用类型拒绝；错误码/详情字段断言。

---

### MD-F5 混组织入库 / 装箱校验（库位 + HU）

**现状**
- `work_execution_service.py` 已有按 `location_class.allow_mixed_item/batch/org` 的混放校验（L99-101、L1224 附近）；本轮**不重复造轮子**，抽取为共享 helper 并补齐 receipt/transfer/posting/装箱其他入口。

**库位级规则**（`assert_location_org_allowed(ds, location_id, org_id)`）
1. 读库位对应 `location_class`；无 class：跳过混组织校验（保持兼容）。
2. `allow_mixed_org=true`：允许任何 org（库位自身 `org_id` 必须为空，由既有守卫保证）；不做额外余额查询。
3. `allow_mixed_org=false`：
   - `location.org_id` 非空且 ≠ `org_id` → `LOCATION_ORG_MISMATCH(422)`；
   - 查 `inventory_balances` 同 `location_id` 下其他 org 且 `(qty_on_hand > 0 OR qty_reserved > 0)` 的记录（忽略全 0 行）→ 存在则 `LOCATION_MIXED_ORG_FORBIDDEN(422)`。
4. 调用点：收货过账/上架确认/调拨出入库/发料过账/库存调整过账（至少覆盖 receipt、transfer、inventory posting、work_execution putaway）；统一在写余额前校验，报错不得留下部分写入。
5. 现有 `work_execution_service` 中 `allow_mixed_item/batch/org` 的重复逻辑改为调用 `location_masterdata_service` 的 helper，保持原错误语义不回退。

**HU 级规则（MD-33）**
- 装箱/收货入箱时，每个内容行对应库存/物料的 `org_id` 必须等于 `handling_unit.org_id`；不等 → `HU_MIXED_ORG_FORBIDDEN(422)`。
- 接入 `handling_unit_service.py` 装箱/加内容行路径；已存在跨 org 嵌套守卫（MD-36）保持不变。

**验收/测试**
- AC-11：共享库位（`allow_mixed_org=true`, `location.org_id=NULL`）可同时存在两个 org 余额；`allow_mixed_org=false` 同库位第二 org 入库拒绝（覆盖至少入库 + 上架两个入口）；余额清零后允许其他 org（忽略零行）；同一 HU 混 org 拒绝；无 class 库位兼容放行。

---

### MD-F6 `hu_policy=forbidden` 库位自动拆包

**规则**
- 当 HU 被移动到/上架到 `location_class.hu_policy='forbidden'` 的库位（含库位无 class 则不触发）时：
  1. 在事务内调用 `handling_unit_service` 的拆箱能力拆出全部内容，内容落到目标库位的散货库存；
  2. 拆箱产生的库存/交易记录必须走平台既有搬运/过账服务，不允许直接删除 `handling_unit_items` 或裸改余额；
  3. 原 HU 按拆箱服务既有终态处理（不新增状态枚举），写审计 `audit_logs`（`object_type='handling_unit'`, `action='auto_unpack'`, 含 `location_id`、`consumed_qty`）；
  4. 拆箱失败则整个事务回滚，返回 `HU_AUTO_UNPACK_FAILED(422)`，不得把 HU 留在 forbidden 库位上。
- 触发点覆盖 `handling_unit_service` 位置变更与 `work_execution_service` 上架确认；若 `hu_policy=required` 的现有收货/上架拦截已有实现，保持并补测试（不重复实现）。
- 空 HU 移入 forbidden 库位：视为无需拆包，但须记录审计并保持/关闭容器状态一致（按 `handling_unit_service` 现有空箱处置）。

**验收/测试**
- MD-26：有内容 HU 进 forbidden 库位后被拆包，目标库位散货余额正确、HU 内容行清空/终态正确、审计存在；拆箱被 mock 抛错时事务回滚且返回错误码；`optional`/`required` 库位行为不变。

---

### MD-F7 库位容量校验 W8 接线（P1.5，由既有实现承担）

**实施校准（2026-12-18）**
- 现状：`work_execution_service.py` 已实现 W7/W8/W10 守卫（`_check_capacity` / `_location_occupancy` / `_rule_mode`，测试见 `test_wms_dg_storage.py` 等），本轮不再新建第二套容量校验或重复参数：
  - 参数沿用既有单一 manifest `meta/core/asset_rule_params.py` 的 `asset.wms.location_capacity_mode`（与混装 `asset.wms.location_mixing_mode` 同源；取值 `off | warn | block`，默认 `off`），R8「参数选项/默认值单源」已满足；
  - 占用聚合本轮抽取为共享 helper `location_masterdata_service.get_location_occupancy(ds, location_id)`（含 `get_location_loose_volume`，SOT-27/SOT-35），`WorkExecutionService._location_occupancy/_loose_volume` 仅委托调用，不落占用列；
  - 既有实现覆盖：根 HU 计数/重量/体积、`inventory_balances.qty_on_hand` 数量、UoM 换算（`uom_conversions.factor`）、`off` 零业务查询（参数读取后直接返回）、`warn` 轨迹放行、`block` 拒绝、`max_hu_count/max_qty/max_weight/usable_volume` 四维、等于上限允许。
- 与初稿差异：不接受新的 `wms.location_capacity_check_mode` 参数名；容量拒绝码沿用既有 `LOC_CAPACITY_EXCEEDED`（`asset_rule_codes.py`），避免改动既有契约与测试。

**验收/测试**
- AC-25 已由既有 `test_wms_dg_storage.py` / `work_execution_service` 用例覆盖；本轮回归该组用例保持全绿，并新增 `get_location_occupancy` 委托不改变既有返回结构。

---

### MD-F8 MD-28 静态 lint + 任务表 restrict_on

**MD-28 lint（元数据驱动，不维护硬编码表白名单）**
- 新增轻量检查（可在 `meta/tests/test_masterdata_wms_followup.py` 中体现，并附可执行入口 `python -m meta.tools.wms_masterdata_lint`）：
  1. `meta/schemas/location.yaml` 不得声明字段 `work_area_id`，且 `generated_schema.sql` 的 `locations` 表列不得出现 `work_area_id`；
  2. 反向扫描所有 `meta/schemas/*.yaml` 中 `db_column == work_area_id` 的字段：该 BO 必须同时在 YAML 中声明对 `work_area` 的合法 relation/foreign_key（由 schema 元数据自动判定，不再在 lint 代码里枚举 `warehouse_tasks/task_groups/...` 白名单）；未声明关系即失败；
  3. 唯一保留的显式拒绝是 `location`（针对 MD-28 的反向列禁令），并在检查代码中写明对应规则号。
- 检查失败退出码非 0，输出违规文件名/字段；新增合法引用表只需补 YAML relation 声明即可通过，无需改 lint 代码。

**`warehouse_tasks` / `task_groups` restrict_on**
- 在 `meta/schemas/warehouse_task.yaml` 与 `meta/schemas/task_group.yaml` 的 `deletion_policy.restrict_on` 追加：
  - `table: work_areas`, `foreign_key: work_area_id`, 中文提示“该作业区被作业任务引用，请先处理任务后再删除”。
- 若当前 schema 的 `deletion_policy` 不是 `restrict`，改为 `restrict` 并保留原有 `cascade_delete: []`；不改业务列。
- 修改后跑 `sync_schema --generate` / `gen_tenant_tables --check` / `declaration_gate` / `schema_lint`。

**验收/测试**
- lint 通过当前仓库；构造临时 schema/字段 `work_area_id` 在 `locations` 时 lint 失败；`task_group.yaml`/`warehouse_task.yaml` restrict_on 包含 `work_areas`；原有 `test_masterdata_wms.py` 全通过。

---

### MD-F9 `inventory_locks.serial_id` 外键补齐

**现状确认**
- `serial_numbers` 表已落地（`meta/schemas/serial_number.yaml`, `table_name: serial_numbers`），上一轮“序列号域未建表”前置已解除，本项可做。

**实施**
- **元数据是唯一事实**：在 `inventory_lock.yaml` 中为 `serial_id` 声明外键/引用关系（按 schema_generator 现有 FK 写法，参考 `inventory_locks.lock_code_id` 行）；生成 DDL 应包含 `REFERENCES serial_numbers(id)`；关系目标从 `serial_number.yaml` 的 `table_name`/主键声明解析，不在代码硬编码 `serial_numbers`。
- 若平台 DDL 外键在 SQLite 建表迁移/旧库中不能直接补列约束：服务层守卫只做**同一份 YAML 声明驱动**的存在性/同租户校验（由声明提取规则生成，不手写第二套字段规则），并登记 guard_registry；不得因为补 FK 破坏旧库启动。测试以 YAML 声明为断言源，不复制字段名清单。
- 关系/展示按既有 `inventory_lock.yaml` 字段定义补全；不修改 `inventory_locks` 既有列名与可空策略。

**验收/测试**
- `serial_id` 为空允许；填不存在 serial 拒绝/写库失败；填存在 serial 通过；`serial_id` 字段仍可空且不改变原有 `inventory_lock_requires_scope` 守卫；生成 schema 与元数据检查通过。

---

### MD-F10 开发库同步与验证 Runbook

**原则**
- 所有 schema/种子/校验改动先在独立 worktree / 私有槽验证；不直接对共享 3010 服务执行 sync/迁移，不用主工作树脏文件。
- 需要写开发库的步骤必须先向用户/PM 申请授权，按项目迁移规范执行并留存 verify 输出。

**实施后验证清单**
1. 元数据：`python tools/gen_tenant_tables.py --check`、`python tools/gen_uid_type_codes.py --check`、`python -m meta.tools.validate_ui_view_config --root .`、`python -m meta.tools.declaration_gate`、`python -m meta.tools.schema_lint`、`python scripts/lint_tests.py`（或项目现行 lint 入口）。
2. 分层/契约：`meta/tests/test_layering_contract.py`、`meta/tests/service/metadata/test_metadata_contract.py`、迁移契约测试（包含 PG 兼容静态检查 / `migrate_pg` 存在性）。
3. 业务测试：`python d:\filework\test.py --root <wt> --file meta/tests/test_masterdata_wms.py,meta/tests/test_masterdata_wms_followup.py`，失败按 `--failed` 串行复跑。
4. 开发库（获授权后）：执行新迁移 → `verify` 确认 6 个库位分类、3 个锁定代码、既有参数 `asset.wms.location_capacity_mode=off` 存在；`resolve_location` 回归；抽查 `locations.check_digit` 回填不被强制全表扫描。
5. 回滚：代码可用参数/开关回退（容量默认 off）；种子回滚只删无业务引用行；禁止 drop 列/表。

---

## 3. 交付验收（DoD）

- [ ] MD-F1～MD-F9 均有对应实现 + 单测；错误码全部登记 error_codes + message catalog。
- [ ] 原有 `meta/tests/test_masterdata_wms.py` 全通过；新增 follow-up 测试覆盖 AC-09/10/11/25 与各错误分支。
- [ ] `off` 容量模式零查询、零行为突变（AC-25）；历史空 check_digit 兼容放行。
- [ ] 未新增 `location.work_area_id` 或占用/容量落列；未修改 `layering_baseline.json` 放宽门禁。
- [ ] 元数据生成物与门禁全部通过；迁移具备幂等/verify/rollback/migrate_pg。
- [ ] 工作日志/提交说明标明未执行开发库 apply 或已获授权执行。

## 4. 待确认决策（实施前/中确认）

| ID | 决策点 | 建议默认 | 影响 |
|---|---|---|---|
| Q-F1 | check_digit 算法公式 | 本 spec §MD-F2 的 `mod 97` 两位十进制 | 上线后不可改；影响 RF/打印标签 |
| Q-F2 | 容量 UoM 换算缺失时的行为 | `warn` 审计放行；`block` 抛 `UOM_CONVERSION_MISSING` | 避免口径不明导致误拦截 |
| Q-F3 | 自动拆包后原 HU 终态命名 | 复用 `handling_unit_service` 现有拆箱终态，不新增枚举 | 影响审计/报表查询 |
| Q-F4 | 种子数据租户范围 | 仅默认租户 1；多租户由部署初始化脚本按同一模板复制 | 影响上线初始化 |
| Q-F5 | `location.generate_code` 预览权限 | `location:create`（预览服务于新建） | 影响前端按钮权限展示 |

---

## 5. 单一事实（SOT）与元数据模型驱动审视记录（2026-12-18）

审视对象：本 spec 初稿（MD-F1～F10）。原则：**对象/字段/枚举/关系/默认值/开关在元数据（YAML/种子清单/参数定义）中只定义一次；服务代码只实现规则算法与组合，不得复制元数据清单。**

| # | 初稿问题 | 风险 | 修订（已并入正文） |
|---|---|---|---|
| R1 | 种子值写在迁移/文档/测试多处 | 三处漂移，校验口径与库值不一致 | 新增单源 `meta/seeds/wms_masterdata.yaml`；迁移/verify/测试共用 loader；`verify` 对照 BO YAML 校验枚举与字段合法性（MD-F1） |
| R2 | `location.check_digit` 元数据 `immutable: true` 与"code 变更需重算"语义冲突 | 通用保存层/UI 误判不可写，派生逻辑绕过元数据 | 改为 `derived: true` + `readonly: true`，移除 `immutable`；算法 id `mod97_2` 仅保留一个实现，写 hook/预览/RF/测试复用（MD-F2） |
| R3 | 两个编码生成 action 共用逻辑但未拆纯函数，且 `location_format` 预览耦合 `locations` | 两套逻辑漂移、跨对象隐式耦合 | 拆分纯渲染 `render_location_format`（无 DB）；`location_format.preview_generate` 只读格式定义；`location.generate_code` 追加 `exists`；handler 只做参数/权限包装（MD-F3） |
| R4 | 混组织/混放既有逻辑在 `work_execution_service`，新规则易再复制 | 同规则两套错误分支/口径漂移 | 统一 `location_masterdata_service` helper，现有逻辑改为调用方，覆盖入库/调拨/过账/上架（MD-F5） |
| R5 | 容量占用聚合散落各调用方、UoM 换算可能硬编码 kg | 口径不一致、换算重复实现 | 占用只读 SOT-27 单 helper `location_masterdata_service.get_location_occupancy`（`work_execution_service` 委托调用）；UoM 换算沿用既有 `uom_conversions.factor` 实现；既有模式行为 `off/warn/block` 不重复造轮（MD-F7） |
| R6 | MD-28 lint 硬编码表白名单 | 新增合法引用表要改代码，白名单变第二事实源 | 改为扫描 YAML `db_column=work_area_id` 必须同时声明对 `work_area` 的 relation/FK；仅对 `location` 保留规则号明确的显式拒绝（MD-F8） |
| R7 | `inventory_lock.serial_id` 的 FK 与兜底守卫各写一份字段规则 | DDL 与守卫漂移 | FK 声明为唯一事实（目标表从 `serial_number.yaml` 解析）；守卫仅由 YAML 声明派生兜底（MD-F9） |
| R8 | 参数选项/默认值靠迁移常量与注释复制；hu_policy 策略与 YAML 枚举脱节 | 可选值漂移、非法值行为不一致 | 参数定义沿用单一 manifest `meta/core/asset_rule_params.py`（`asset.wms.location_capacity_mode`）；`HU_POLICY_STRATEGIES` 以 `location_class.hu_policy` 枚举为 key 并在测试断言 key 集合与 YAML 一致（MD-F7） |

**明确保留在代码（不强行元数据化）的部分**
- 业务算法本身：`mod97_2` 校验位计算、编码渲染顺序、容量比较（`projected > limit`）、混组织判断步骤；
- 错误码与消息契约：以 `meta/core/error_codes.py` + 消息目录为唯一注册源（上文错误表仅为评审清单，实现不得反写两套）；
- 策略分发表：必须 **以元数据枚举值/字段名为 key** 注册（例如 `hu_policy` 的 `optional/required/forbidden`），禁止把枚举值硬编码成分支后与 YAML 脱节；新增枚举值未注册策略时应在测试中显式失败/告警。

**审视结论**：修订后本 spec 的对象结构、字段语义、枚举/字典、种子数据、参数选项、关系与约束白名单均收敛到元数据/单源清单；服务层只保留算法与策略组合，满足单一事实与元数据模型驱动要求。实施评审时以本节 R1–R8 作为 checklist 逐项确认。
