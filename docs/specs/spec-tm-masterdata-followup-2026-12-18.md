# 运输管理（TM）主数据待办实施规格（MD-T1～MD-T10）

> 状态：待实施（Draft，2026-12-18 细化版）
> 日期：2026-12-18
> 研究输入：
> - 头部产品（2026）：[research-tms-masterdata-leaders-2026-12-18.md](research-tms-masterdata-leaders-2026-12-18.md)
> - 既有研究：[research-sap-tm-2026-11-24.md](research-sap-tm-2026-11-24.md)、[research-fusion-tms-2026-11-24.md](research-fusion-tms-2026-11-24.md)、[research-tms-leaders-p1-2026-11-24.md](research-tms-leaders-p1-2026-11-24.md)
> - 既有规格：[spec-transport-foundation-p1-2026-11-24.md](spec-transport-foundation-p1-2026-11-24.md)、[spec-transport-freight-order-impl-2026-11-24.md](spec-transport-freight-order-impl-2026-11-24.md)、[spec-tm-rule-model-2026-11-28.md](spec-tm-rule-model-2026-11-28.md)、[spec-wms-transport-execution-c1-c6-2026-11-25.md](spec-wms-transport-execution-c1-c6-2026-11-25.md)

---

## 0. 实现契约摘要（≤50 行）

| 项 | 约定 |
|---|---|
| 现状基线 | P1 已实现 `carriers` / `carrier_external_codes` / `carrier_transport_modes` / `transport_modes` / `transport_services` / `transport_lanes`、location 4 字段、`KS_TRANSPORT`/`LK_TRANSPORT` + 5 个运费类 `rate_type`（因子 `carrier_id`/`lane_id` 已入库） |
| 核心问题 | `transport_modes` 无种子；计划 `freight_order` 与结算单 `freight_orders` 撞名；承运商存在 `carrier.id`/`party.id`/`carrier_name` 三轨；zone/postal 自由编码；运价缺最低收费/有效期聚合/适配器；预约/交接引用无 relations |
| 本轮范围 | MD-T1～MD-T10：种子、命名裁定、引用收敛、区域/线路闭环、运价主数据补齐、设备组、资质、关系元数据、读取服务、治理门禁 |
| 明确不做 | `carrier_lanes`/routing guide 新表；承运商公共网络/招标/份额分配；Distance/Duration Matrix 独立对象；月台预约重构；结算重写；AI 协议抽取；`items`/`resource` 重复造危险品/温控列 |
| 单一事实 | `transport_modes` → `meta/seeds/tm_masterdata.yaml`；承运商主键 → `carriers.id`（party 只作关联）；区域/线路解析 → 唯一 helper；最低收费 → `RT_MIN_FREIGHT` 记录；有效期聚合 → 唯一 helper；计划表名 → `transport_freight_*` |
| 既有对象校准 | `carrier_capability.table_name = carrier_capability`（单数）；`transport_handovers` 实际列为 `actual_dock_resource_id` / `actual_vehicle_resource_id` / `actual_trailer_resource_id` / `actual_driver_resource_id`，**无 org_id**；`dangerous_goods` + `items.storage_condition_id` 已存在 |
| 守卫原则 | 只读；空值放行；目标表缺失 fail-open（旧库/精简夹具）；新增守卫必须在 `meta/core/guard_registry.py` 注册并在 YAML 声明；遵循 P1 决定 **不新增 rate_* 守卫**（`test_removed_transport_rate_guards_absent`） |
| 迁移原则 | 当前最高 `v613__wms_masterdata_seeds.py`；本规格用 `v614`～`v619`；每个迁移含 `migrate_conn/verify_conn/rollback/migrate_pg`；DDL 探测只用 `meta/migrations/_migration_schema.py` 助手；幂等 + 可回滚 + PG shim |
| 测试入口 | `python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/test_tm_masterdata_followup.py`（禁 pytest，L1）；新增测试集中在 `test_tm_masterdata_followup.py`，同步更新 `test_transport_p1.py` |
| 新增错误码 | 服务层仅 `RATE_RECORD_PERIOD_OVERLAP`(422) 入 `error_codes` + 消息目录；其余沿用 `asset_rule_codes.py` 既有 `TM_*`/`GUARD_VIOLATION` |

---

## 1. 背景与复核事实

1. **P1 已实现事实**（不重复造）：
   - `transport_modes` 已有枚举 `mode_group ∈ {truck, rail, air, ocean, parcel, intermodal}`、`status ∈ {active, inactive}`；
   - `transport_lanes` 端点层级 `location/postal3/postal5/city/state/country/zone`，守卫 4 条：`transport_lane_endpoints_valid`、`transport_lane_endpoint_code_exists`、`transport_lane_service_mode_matches`、`transport_lane_no_duplicate`；
   - `guard_registry.py` 的 `_check_endpoint_code` 注释明确“postal3/postal5/zone：P1 接受自由编码，字典与校验 P2”；
   - `carrier_capability`（v471，表名单数）字段 `carrier_name(required)/service_level/capability/effective_from/effective_to/status`，唯一索引 `(carrier_name, service_level, capability, effective_from)`；
   - `freight_orders` / `freight_order_lines` 是运费结算单（`freight_no/delivery_id/carrier_party_id/carrier_name/...`，relations 仅 org/delivery）；`freight_unit`、`freight_order_stop` 不存在；
   - `transport_handovers` 字段实际为 `appointment_id/actual_dock_resource_id/actual_carrier_party_id/actual_vehicle_resource_id/actual_trailer_resource_id/actual_driver_resource_id` 等，**无 org_id、无 relations**；`transport_appointments` 有 `org_id/dock_resource_id` 但**无 relations**；
   - `rate_tables`（无有效期列）、`rate_records`（`keys` JSON，`valid_from/valid_to`，relations 为空）、`rate_types`（5 个运费类）；`PRICE_STD` 销售过程步骤绑定 `RT_LIST_PRICE`；`Meta/` 无 `TransportPricingService`；
   - `meta/services/transport_dims.py` 明确只解析 `org_id`，不解析 `carrier_id`/`lane_id`；
   - `dangerous_goods`（`item_id/un_no/hazard_class`）与 `storage_conditions` + `items.storage_condition_id` 已存在（规则模型 §7 表 3 的“无字段”结论已过时）。
2. **2026 头部产品研究结论**：承运商主数据 = 主键 + 外部标识 + 合规资质 + 绩效/认证；区域/邮编/设备组可聚合；费率与执行路由同源 + 生效期治理。详见研究文档。

---

## 2. 通用实施规范

### 2.1 Schema/YAML

- 新对象：`aspects: [audit_aspect]`，字段带 `db_column`/`semantics`/`ui`/`value_help` 按仓库既有风格；主数据对象（`transport_zone`、`transport_equipment_group`、`carrier_qualification`）**不加 `org_id`**（沿用 P1 §2.11 全局主数据口径；`carrier_qualification` 归属 `carrier_id`）。
- 引用字段优先声明 `relations`（`type: reference`, `target`, `source_field`, `target_field`, `cardinality`），能用 id FK 的由 `sync_schema --generate` 生成 DDL FK；code 型引用（`delivery_restriction.service_code`、`transport_zone_members.member_code`）只声明 relation + 通用守卫，不生成 DDL FK。
- 每次 YAML 改动后必须执行：`python -m meta.tools.sync_schema --generate`（SQLite）、`python -m meta.tools.sync_schema --generate --source postgresql`（PG）、`python -m meta.tools.declaration_gate`、`python -m meta.tools.schema_lint`、`python tools/gen_tenant_tables.py --check`、`python tools/gen_uid_type_codes.py --check`、`python -m meta.tools.validate_ui_view_config`。
- 新增分层模块命名必须匹配既有 `layering_baseline.json` 模式（`transport_*` 服务与 `meta/core/transport*` 已有先例）；**不得修改 `layering_baseline.json`**。

### 2.2 守卫约定

- 位置：`meta/core/guard_registry.py`，`@register('<name>')`；YAML `guards:` 声明 `name/actions/params`。
- 错误：`GuardResult.fail(message, field_name)` 默认 `GUARD_VIOLATION`（不新增 rule 码，避免改响应契约）；需要定位参数错误时文案带字段值。
- fail-open：查询目标表缺失（`_load_one` 返回 `None`）直接 `pass_()`；空值由元数据可空性负责放行。
- 查询统一用 `_load_one(ctx, sql, params)` / `_load_rows`（guard_registry 内现有 helper），禁止在这些守卫内写库。
- 定时/日期比较统一 ISO `YYYY-MM-DD` 字符串或 `time.strftime('%Y-%m-%d')`，与既有 `carrier_capability` 读窗口口径一致（闭区间）。

### 2.3 迁移约定（v614～v619）

- 模板同 `meta/migrations/v613__wms_masterdata_seeds.py`：`MIGRATION_NAME`、`MARKER`、`migrate_conn(conn) -> bool`、`verify_conn(conn) -> bool`、`rollback(conn)`、`migrate(db_path, skip_backup=False)` 包装（`BEGIN IMMEDIATE`/commit/rollback）、`upgrade = migrate`、`migrate_pg = run_pg_migration_conn`。
- 表/列探测只用 `meta/migrations/_migration_schema.py`：`has_table`、`table_columns`、`index_names`、`index_sqls`、`table_sql`、`object_names`；**不得**在迁移文件出现 SQLite 专有词元（PG 兼容静态检查）。
- 种子迁移只读 `meta/seeds/*.yaml`（单源），不在迁移里重复业务值。
- 回滚：只撤销本迁移创建/新增的列值/索引/表/种子行，且不删除被业务引用的行；无法安全回滚的索引保留并在 `rollback` 打印原因。
- 每个迁移测试覆盖：重复执行幂等、`verify_conn=True`、回滚后无残留/业务引用时不误删、PG shim 入口可调用。

### 2.4 测试夹具

- 新测试文件 `meta/tests/test_masterdata_wms_followup.py` 同级新增 `meta/tests/test_tm_masterdata_followup.py`；用 `sqlite3.connect(':memory:')` + `meta.tests.shared.schema_subset.create_tables(conn, tables)` 建最小真实表，或 `_StubSource`（参考 `test_transport_p1.py`）；SQLiteAdapter / guard context 参考 `test_masterdata_wms_followup.py`。
- 可按任务切分为 `pytest.mark.unit`；需要 DB 跑迁移的用例用临时文件 db（`tmp_path` / `tempfile`）并以 `migrate_conn(conn)` 直接测。
- 所有测试必须经统一入口运行（L1），不得直接 `pytest`。

---

## 3. 待办任务（MD-T1～MD-T10）

### MD-T1 运输方式种子与迁移（P0）

**目标**：新库迁移后 8 个默认 `transport_modes` 存在；业务配置不再依赖手工补 mode。

**落点文件**
- 新增 `meta/seeds/tm_masterdata.yaml`
- 新增 `meta/core/tm_masterdata_seed.py`
- 新增 `meta/migrations/v614__tm_masterdata_seeds.py`
- 新增 `meta/tests/test_tm_masterdata_followup.py`（MD-T1 用例先落，后续任务追加；并更新旧 `test_transport_p1.py` 相关断言）

**种子文件契约**
```yaml
domain: tm_masterdata
tenant_id: 1
records:
  transport_mode:
    - {code: TL,       name: 公路整车, mode_group: truck,      status: active, sort_order: 10, description: 整车公路运输}
    - {code: LTL,      name: 公路零担, mode_group: truck,      status: active, sort_order: 20, description: 零担公路运输}
    - {code: PARCEL,   name: 包裹快递, mode_group: parcel,     status: active, sort_order: 30, description: 小件/快递}
    - {code: RAIL,     name: 铁路,     mode_group: rail,       status: active, sort_order: 40, description: 铁路运输}
    - {code: AIR,      name: 航空,     mode_group: air,        status: active, sort_order: 50, description: 航空货运}
    - {code: OCEAN,    name: 海运,     mode_group: ocean,      status: active, sort_order: 60, description: 海运整箱/拼箱}
    - {code: DRAYAGE,  name: 集卡短驳, mode_group: truck,      status: active, sort_order: 70, description: 港到仓短驳}
    - {code: INTERMODAL, name: 多式联运, mode_group: intermodal, status: active, sort_order: 80, description: 两种及以上方式联运}
```

**Loader 契约（`meta/core/tm_masterdata_seed.py`）**
- `TABLE_BY_OBJECT = {'transport_mode': 'transport_modes'}`
- `load_tm_masterdata_seed() -> dict`（读 YAML，缓存可选；返回原始 dict）
- `get_records(object_name: str) -> list[dict]`（未知对象抛 `KeyError` 或返回 `[]` 需固定：建议 `KeyError`，测试断言）
- `get_tenant_id() -> int`（缺省 1）
- `validate_seed_against_schemas() -> list[str]`：校验 `transport_modes` 列存在、所有记录字段在 schema 有声明、`mode_group`/`status` 命中 `transport_mode.yaml` 枚举、`code` 非空且清单内唯一；返回错误文本列表（空 = 通过）。不查库，只读 schema/seed，供迁移与门禁共用。

**迁移契约（v614）**
- `migrate_conn`：`transport_modes` 表缺失打印 `[SKIP]` 不失败；遍历清单，按 `WHERE tenant_id=? AND code=?` 存在跳过（不覆盖已有自定义行）；插入时写 `tenant_id`，若有 `created_by` 写 `MARKER='migration:v614'`，`created_at` 用 `now_str()`；打印 `[v614] 新增种子行 N`。
- `verify_conn`：先 `validate_seed_against_schemas()` 非空即失败；再逐条查 `(tenant_id, code)` 并比对 `name/mode_group/status/sort_order/description`（忽略 `created_at/updated_at`）；返回 bool。
- `rollback(conn)`：仅删已写入 `created_by=MARKER` 且字段仍等于清单值且**未被引用**的行（若 `transport_modes` 无 `created_by` 列则跳过并打印，不按 code 盲删用户自定义行；引用表：`carrier_transport_modes.transport_mode_id`、`transport_services.transport_mode_id`、`transport_lanes.transport_mode_id`；表不存在视为无引用）；被引用跳过并打印。
- `migrate_pg`：委托 `meta.migrations._pg_migration_shim.run_pg_migration_conn`。
- 旧 spec 校准：在 `spec-transport-foundation-p1` 头部加修订注记（§2.11 的 seed 落点由 `pricing.yaml` 改为 `meta/seeds/tm_masterdata.yaml`；`pricing.yaml` 继续只管理 rate_type/factor/key_schema/lookup_sequence）。

**测试用例**
1. `test_tm_seed_manifest_matches_schema`: 8 条、code 集合、mode_group/status 均命中 YAML 枚举；`validate_seed_against_schemas()==[]`。
2. `test_tm_seed_loader_unknown_object`: 未知 object 抛 `KeyError`。
3. `test_v614_idempotent_and_verify`: 新建最小库（含 `transport_modes` 表 + tenant/audit 列）跑两次 `migrate_conn`，第二次无新增、`verify_conn=True`。
4. `test_v614_does_not_overwrite_custom`: 预置 `TL` 自定义名称，迁移后保持原值。
5. `test_v614_rollback_respects_reference`: 建 `carrier_transport_modes` 并引用 `TL`，rollback 后 `TL` 保留、其余删除；无引用时全部删除。

**验收**：空库迁移后可立即创建引用 active mode 的 `transport_services` / `transport_lanes` / `carrier_transport_modes`；`test_transport_p1.py` 原 5 个 rate_type 断言不回归。

---

### MD-T2 `freight_order` 命名与计划产物边界裁定（P0，契约先行）

**目标**：固定“结算单 = `freight_orders`，计划单 = `transport_freight_*`”的命名，不新增业务表、不改结算逻辑。

**改名对照（写入旧 spec 头部校准区块）**

| 旧计划名（spec-transport-freight-order-impl） | 新名（生效） |
|---|---|
| `freight_units` / BO `freight_unit` | `transport_freight_units` / BO `transport_freight_unit` |
| `freight_orders`（计划） / BO `freight_order` | `transport_freight_orders` / BO `transport_freight_order` |
| `freight_order_stops` / BO `freight_order_stop` | `transport_freight_order_stops` / BO `transport_freight_order_stop` |
| `freight_order_lines`（计划） / BO `freight_order_line` | `transport_freight_order_lines` / BO `transport_freight_order_line` |

**落点**
- 修订 `docs/specs/spec-transport-freight-order-impl-2026-11-24.md`：头部追加“2026-12-18 命名校准（MD-T2）”，正文对象/表名按上表替换；保留历史说明但不再作为实施依据。
- 修订 `spec-tm-rule-model`、`spec-wms-transport-execution-c1-c6` 中 `freight_order_stop_id` → `transport_freight_order_stop_id` 的引用注记。
- `meta/schemas/freight_order.yaml`、`freight_order_line.yaml`、`freight_order_service.py`、`freight_order_actions.py` **不动**。

**验收**
- `meta/schemas` 下不存在 `freight_unit.yaml` / `freight_order_stop.yaml` / `freight_order_line` 计划语义文件；
- 旧计划 spec 改名表存在；
- `python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/test_tm_masterdata_followup.py` 中的静态断言：
  - `test_plan_freight_names_reserved`: 读取 schema 目录无上述计划表名；
  - `test_settlement_freight_order_unchanged`: `freight_order.yaml` 表名仍为 `freight_orders`、含 `freight_no`/`delivery_id`。
- MD-T10 lint 固化“禁止新增 `freight_order_stop*` 表名”。

---

### MD-T3 承运商身份收敛与引用回填（P1）

**目标**：所有承运商运营引用可追溯到 `carriers.id`；`carrier_name` 只做快照/兼容读；新增写入拒绝仅有名称。

**3-1 `carrier_capability`（OMS v471，表名 `carrier_capability`）**
- YAML 改动：
  - `semantics.business_key: [carrier_id, service_level, capability, effective_from]`；
  - 新增字段 `carrier_id`：integer、nullable true、`db_column: carrier_id`、`description: 承运商主键（业务键；旧行可空仅兼容）`、semantics display association target carrier、`ui.widget: select` + relation carrier；
  - `carrier_name`：改为 `nullable: true`，description 改为“承运商名称快照（仅展示/兼容旧查询，禁止用于匹配业务键）”；
  - 索引：替换 `uq_carrier_capability` → `uq_carrier_capability_carrier` fields `[carrier_id, service_level, capability, effective_from]` unique true；新增非唯一 `idx_carrier_capability_name` fields `[carrier_name, service_level]`；
  - relations：新增 `carrier_capability_to_carrier`（`target: carrier`, `source_field: carrier_id`, `target_field: id`, `cardinality: N:1`）；
  - guards：新增 `carrier_capability_carrier_ref` actions `[crud_create, crud_update]`。
- 守卫行为 `carrier_capability_carrier_ref`：
  - 取 `carrier_id = ctx.effective_data.get('carrier_id')`；
  - 若为空：create 直接 fail（field `carrier_id`，“必须选择承运商主数据”）；update 仅当旧数据也为空且只改非承运商字段时放行？**统一**：任何 create/update 的 effective 数据 `carrier_id` 为空都 fail（存量旧行如需改其他字段先回填，迁移已提供回填与报告）；但旧库无 `carriers` 表时 fail-open；
  - 查询 `SELECT id, name, status FROM carriers WHERE id = ?`（`_load_one`；返回 `None` 表缺失→pass；空→fail field carrier_id）；
  - `carrier_name` 非空且 != `row['name']` → fail field `carrier_name`；
  - create 且 `row['status'] != 'active'` → fail field carrier_id。
- `delivery_change_service._require_carrier_capability` 修改：
  - 用 MD-T9 `resolve_carrier(carrier_name=...)` 解析唯一承运商（仅 active 唯一命中才算命中；否则 `cid=None`）；
  - `cid` 存在：先查 `carrier_id=cid` 的 active 行；若无，再查 `carrier_id IS NULL AND carrier_name=?` 的 legacy 行（通过 `self.ds.find`/tenant guardian 或两条查询合并，保持异常兜底 `[]`）；
  - `cid` 不存在：保持原 `carrier_name` 查询（fail-closed 语义不变：缺配置即不可拦截）；
  - 生效窗口闭区间逻辑不变。
- 迁移 v615 中的 capability 部分：
  - 加列（`table_columns` 缺失则 `ALTER TABLE carrier_capability ADD COLUMN carrier_id INTEGER`）；
  - 回填 SQL 语义：对每个 `carrier_name`，查 `SELECT id, name FROM carriers WHERE name = ? AND status = 'active'`；仅唯一命中回填 `carrier_id`，并把 `carrier_name` 规范为 `carriers.name`；多命中/无命中保持 null（不阻断），统计输出；
  - 索引重建：删除旧唯一索引 `uq_carrier_capability`（存在才删），创建 `uq_carrier_capability_carrier` 与 `idx_carrier_capability_name`（SQLite/PG 均用通用 `CREATE [UNIQUE] INDEX IF NOT EXISTS`；PG 索引名全局唯一，必要时前缀表名）；
  - verify：`carrier_capability` 中 `carrier_id IS NOT NULL` 的行必须能在 `carriers.id` 找到且 `carrier_name` 为空或等于 `carriers.name`；表缺失跳过。

**3-2 `freight_orders`（结算单）**
- YAML：
  - 字段 `carrier_id`（integer nullable，semantics association carrier，ui select relation carrier，fieldGroup 承运商）；
  - relations 追加 `freight_order_to_carrier`（`carrier_id → carrier.id`）、`freight_order_to_carrier_party`（`carrier_party_id → party.id`）；
  - 索引 `idx_freight_order_carrier` fields `[carrier_id]`；
  - guards 追加 `freight_order_carrier_ref` actions `[crud_create, crud_update]`：`carrier_id` 非空时校验 carrier 存在；若 `carrier_party_id` 也非空，校验 `carrier.party_id == carrier_party_id`；`carrier_name` 非空且不与 `carrier.name` 一致 fail（空则放行快照可由服务填）；表缺失 fail-open。
- 服务 `meta/services/freight_order_service.py`（构造入口 `create`/`create_from_delivery`，并在 header 更新路径统一处理）：
  - 从 `delivery_id` 或 payload 取 `carrier_party_id`；用 `SELECT id, name FROM carriers WHERE party_id = ?`（唯一）解析 `carrier_id`；
  - 若 `carrier_id` 未给且有唯一解析：填入；`carrier_name` 为空或与承运商名不同时同步为 `carriers.name`（写入前以 service 为准，避免守卫拒绝）；
  - `create_from_delivery` 从 delivery 的 `carrier_name` 唯一匹配 active carrier 回填（找不到则保持 null，不阻断结算）。
- 迁移 v615 的 freight 部分：
  - `freight_orders` 加 `carrier_id` 列（缺失才加）；
  - 按 `carriers.party_id = freight_orders.carrier_party_id`（唯一）回填；无 party 或非承运商 party 保持 null；
  - 建 `idx_freight_order_carrier`；verify 校验 `carrier_id` 存在且 party 一致（若两列均非空）。

**3-3 `transport_handovers`（实际承运交接）**
- YAML：
  - 字段新增 `actual_carrier_id`（integer nullable，db_column `actual_carrier_id`，semantics association carrier，ui select relation carrier）；
  - relations 新增 `transport_handover_to_carrier`（`actual_carrier_id → carrier.id`）与 MD-T8 的其它 relations；
  - guards 新增 `transport_handover_carrier_ref`：`actual_carrier_id` 非空校验 exists；若 `actual_carrier_party_id` 非空校验 `carrier.party_id` 一致（允许 carrier 缺失时以下游 party 为准？**不允许**：carrier 记录存在才校验，不存在 fail field `actual_carrier_id`；表缺失 fail-open）。
- 服务 `transport_execution_service.record_handover`：
  - 入参 `actual_carrier_party_id` 若对应唯一 carrier（`carriers.party_id=?`），自动填 `actual_carrier_id`；
  - 无 carrier 记录的外部临时承运商保持 `actual_carrier_id=NULL`；`actual_carrier_party_id` 仍写 party（若传）。
- 迁移 v615：加列；按 party→carrier 唯一回填 `actual_carrier_id`；verify 存在性。

**3-4 单据侧 `shipments` / `deliveries` / `transfer_shipments`**
- YAML：三张表各加 `carrier_id`（integer nullable，association carrier）+ relation `*_to_carrier`（`carrier_id → carrier.id`, N:1）+ 索引 `idx_*_carrier`；保留 `carrier_name` 原字段（快照）。
- 写入服务：
  - `shipment_service.create_shipment` / 更新入口：接受 `carrier_id` 或 `carrier_name`；若给 carrier_id 校验/同步 name 快照；若只给 name，调用 `resolve_carrier(carrier_name=...)` 唯一命中则填 carrier_id，否则允许保留文本（外部临时承运商）但不参与主数据匹配；
  - `delivery` 写入（OMS/交付创建路径）：同上，`carrier_name` 保留 OMS 通道文本，若唯一命中则填 `carrier_id`；
  - `transfer_shipment_service.create` / post 前：同上；
  - 不在本任务强制非空 `carrier_id`（外部承运商/旧数据兼容；新写仅名称不匹配时只存快照并记录）。
- 迁移 v615：三表加列；按 `carrier_name = carriers.name` 且 **唯一 active** 回填 `carrier_id`；不匹配保持 null；verify 仅验证 non-null 引用存在。

**3-5 运价一致性 helper**
- 在 `meta/services/transport_masterdata_service.py`（或 MD-T5 模块，避免重复；建议放 `transport_pricing_service.py` 或 masterdata service，并在另一处 import；规格指定放 `transport_masterdata_service.py`）提供：
  - `resolve_carrier_for_party(ds, party_id) -> Optional[dict]`（`carriers.party_id=?` 唯一 active）
  - `validate_rate_carrier_party_consistency(ds, rate_table_party_id, carrier_id) -> None/raise`：若 `rate_table_party_id` 非空且能按 `carriers.party_id` 唯一解析到 carrier，则 `carrier_id` 必须等于该 carrier.id；若 `rate_table_party_id` 为空（内部通用协议）则放行；无法解析（party 不是承运商）时不阻断（返回 None）。
  - 语义：`rate_tables.party_id` 存的是 party.id（承运商对应 party），`slot_keys.carrier_id` 是 `carriers.id`，校验的是 `carrier.party_id == party_id` 且 `carrier.id == carrier_id`。

**迁移 v615 总契约**
- 文件 `meta/migrations/v615__tm_carrier_ref_convergence.py`；依次处理上述 6 张表（每表缺表跳过）；回填使用参数化 SQL；输出每表回填/未匹配统计；`verify_conn` 汇总所有 non-null 引用合法性 + 索引存在；`rollback(conn)` 只删除本迁移创建的索引，**保留新增列与回填数据**（这些表为 C 类业务表无 `created_by`，无法区分回填值与用户后续写入，盲删会丢数据）；迁移注释、`verify` 与测试均固化该策略。

**测试用例**
1. `test_carrier_capability_schema_and_guard`: 新字段/索引/relation/guard 声明；无 carrier_id create 拒绝；active carrier 通过；名称不一致拒绝；不存在 carrier 拒绝；表缺失 fail-open。
2. `test_delivery_change_reads_by_carrier_id_with_legacy_fallback`: stub ds 验证先 carrier_id、后 legacy name 查询；生效窗口边界。
3. `test_v615_backfill_carrier_refs`: 最小库建 carriers + carrier_capability（旧结构）+ freight_orders + transport_handovers + shipments/deliveries/transfer_shipments；预置唯一/重复名称与 party；跑 `migrate_conn` 两次幂等；断言回填规则、`verify_conn=True`、重复名不误回填。
4. `test_freight_order_carrier_ref_guard`: carrier/party 不一致拒绝、名称不一致拒绝、合法通过。
5. `test_validate_rate_carrier_party_consistency`: 匹配/不一致/内部通用/非承运商 party 四种分支。
6. `test_handover_and_doc_carrier_id_fields`: schema/relations 声明及生成 DDL FK（新库）断言。

**验收**：无 `carrier_name` 作为唯一业务键（除旧 unique 索引删除）；`shipment/delivery/transfer` 新写可带 `carrier_id`；`freight_orders` 结算回归通过。

---

### MD-T4 区域/线路端点主数据闭环（P1）

**目标**：补 `transport_zone` 与成员、升级 lane 端点校验与有效期、提供唯一线路解析 helper；不新增 `carrier_lanes`（Q4 决议）。

**4-1 新对象 `transport_zone`（表 `transport_zones`）**
| 字段 | 类型/约束 | 说明 |
|---|---|---|
| `id` | integer PK | 技术主键 |
| `code` | string(40), required, unique | 区域编码（lane 端点 `level=zone` 的 code） |
| `name` | string(120), required | 名称 |
| `zone_type` | string(20), required, default `custom`, enum `postal_cluster/region_cluster/location_cluster/custom` | 区域类型 |
| `status` | string(20), required, default `active`, enum `active/inactive` | 状态 |
| `description` | text, nullable | 说明 |

- 索引 `uq_transport_zone_code (code)`、`idx_transport_zone_status (status)`；`deletion_policy.cascade_delete: [transport_zone_members]`；`guards: transport_zone_code_trimmed`（可选：code trim 后非空；如不做则 code required 即可；本规格要求守卫 `transport_zone_member_code_exists` 已覆盖成员）。

**4-2 新对象 `transport_zone_member`（表 `transport_zone_members`）**
| 字段 | 类型/约束 | 说明 |
|---|---|---|
| `id` | integer PK | 技术主键 |
| `zone_id` | integer, required | relation → `transport_zone.id`，FK cascade delete；索引 `idx_transport_zone_member_zone` |
| `member_level` | string(20), required, enum `postal3/postal5/city/state/country/location` | 与 lane 端点层级同值域，不允许 `zone` 嵌套 |
| `member_code` | string(80), required | 层级对应编码（postal 3/5 位；city/state/country 为 region code；location 为 location code） |
| `note` | string(200), nullable | 说明 |

- 唯一索引 `uq_transport_zone_member (zone_id, member_level, member_code)`；查询索引 `idx_transport_zone_member_lookup (member_level, member_code)`；
- 守卫 `transport_zone_member_code_exists` actions `[crud_create, crud_update]`：
  - `postal3`: `re.match(r'^\d{3}$', code)`；`postal5`: `^\d{5}$`；
  - `city/state/country`: 查 `regions`（表 `regions`，列 `code`，需校验 active? regions 无 status? 只校验存在；表缺失 fail-open）；
  - `location`: 查 `locations.code`（存在即可，启用状态不强制）；
  - 失败 field `member_code`；
- 守卫 `transport_zone_member_no_overlap` actions `[crud_create, crud_update]`：
  - 仅当 `member_level/member_code` 非空；查同一 `(member_level, member_code)` 是否出现在其他 `zone_id` 且其 zone `status='active'`；
  - 新写入/更新时若存在冲突 → fail field `member_code`；`transport_zones` 表缺失 fail-open；
  - 注意更新同一行排除自身 id。

**4-3 `transport_lanes` 扩展**
- YAML：新增字段 `valid_from`（date nullable，柱名 `valid_from`）、`valid_to`（date nullable）；`semantics.business_key` 追加 `[valid_from, valid_to]` 或不改（实施时若 metadata 校验要求 business_key 唯一性字段存在即可保持原值；建议追加避免语义漂移）；索引 `idx_lane_validity (transport_mode_id, valid_from, valid_to)`；
- 新守卫 `transport_lane_period_valid` actions `[crud_create, crud_update]`：两端都填且 `valid_from > valid_to` → fail field `valid_to`；
- 升级 `transport_lane_no_duplicate`：同 `(from_level, from_code, to_level, to_code, transport_mode_id)` 且 `service_id` 相等（null 视为相等）且 **有效期区间重叠**（`[valid_from, valid_to]` 闭区间；null 视为 -∞/+∞）才拒绝；不重叠允许；更新排除自身；
- 升级 `transport_lane_endpoint_code_exists`（`_check_endpoint_code`）：
  - `postal3` 格式 `^\d{3}$`，`postal5` 格式 `^\d{5}$`，格式错误 fail 对应 `from_code/to_code`；
  - `zone`: 查 `transport_zones` 中 `code=? AND status='active'`；表缺失 fail-open；不存在 fail；
  - `city/state/country` 维持 `regions` 校验；`location` 维持 `locations` 启用校验；
- 端点解析 helper `resolve_transport_lane`（在 `meta/services/transport_masterdata_service.py`，见 MD-T9）：
  - 输入 `from_location_id`, `to_location_id`；读取每个 location 的候选 `(level, code)`：
    - `location`: locations.code
    - `postal5`: address.postal_code 若长度=5；`postal3`: address.postal_code 前 3 位（长度≥3）
    - `city`: address.city_id → regions.code (level=city)；`state`: address.province_id → regions.code（level=province）；`country`: address.country_id → regions.code（level=country）；若 `locations.address_id` 为空则跳过这些候选；
    - `zone`: 通过 `transport_zone_members` active zone 成员匹配上述任一候选（含 location），得到该 zone 的 code；
  - 优先级权重固定常量：`location=1, postal5=2, postal3=3, city=4, state=5, zone=6, country=7`；
  - 对所有 from 候选 × to 候选查 active lane（有效期内，on_date 默认当前日；`service_id` 可选过滤；端点匹配 level+code+mode；`valid_from IS NULL OR <= date`、`valid_to IS NULL OR >= date`）；选择 `(rank(from)+rank(to), rank(from), rank(to), lane.id)` 最小者（稳定 tie-break；等价实现需测试固定向量）；
  - 无候选返回 `None`；SQL 走 tenant 护栏 wrapper 或参数化只读查询（表缺失/无数据返回 None，不抛错）。
- 不建 `carrier_lanes` 的决议写入旧 `spec-tm-rule-model` Q4 注记。

**迁移 v616**
- 文件 `meta/migrations/v616__transport_zones_and_lane_period.py`；建 `transport_zones`、`transport_zone_members`（表不存在才建，DDL 与 generated_schema 一致，仅 SQLite 用 `sqlite_ddl_with_autoincrement`）；`transport_lanes` 加 `valid_from/valid_to`；建索引；verify 检查两张表存在 + 列存在 + 索引存在；rollback 仅删本迁移新增两张表与 lane 两列（SQLite 需重建表含 drop column 兼容方案：若列已有数据则打印跳过并保留，测试按策略断言）；PG 入口委托。

**测试用例**
1. `test_transport_zone_schemas_declared`: 字段/索引/relations/guards/删除策略。
2. `test_zone_member_guards`: postal 格式、region/location 存在、跨 active zone 重叠、inactive zone 不参与重叠、更新自身不误报、表缺失 fail-open。
3. `test_lane_endpoint_guard_upgraded`: zone 不存在拒绝、inactive zone 拒绝、postal 格式错误拒绝；保留原 location/region 用例（更新 `test_transport_p1.py` 的 `_StubSource` 支持 zones 查询）。
4. `test_lane_period_and_duplicate`: `valid_from>valid_to` 拒绝；同端点+mode+service 重叠拒绝（含 null 开放区间）；不重叠允许；不同 service 允许。
5. `test_resolve_transport_lane_priority`: 7 级固定向量（location 击败 postal5、postal5 击败 zone、过期线路不命中、tie-break 固定、无匹配 None）。

**验收**：`test_transport_p1.py` 全绿（含 zone/postal 新断言）；`generated_schema.sql` 出现 `transport_zones`/`transport_zone_members` 及 FK/索引。

---

### MD-T5 运价主数据补齐与最小取价适配器（P1）

**目标**：落实 P1 遗留 G1/G2/G4，同时遵守 D10“运价复用定价引擎、不新增 rate 守卫”。

**5-1 种子扩展（`meta/seeds/pricing.yaml`）**
- 新增 `rate_type`：
  - `RT_MIN_FREIGHT`：`rate_class: freight`、`calc_type: fixed`、`rate_source: rate_record`、`lookup_sequence: {bo: lookup_sequence, code: LK_TRANSPORT}`、`mandatory: false`、`statistical: false`、`sign: "+"`、`description: 最低收费存档记录`；
- 新增 `calc_procedure`（`procedure_type: pricing`、`result_semantic: price`）：
  - `PRICE_TRANSPORT`：步骤 seq 10..50 分别为 `element_type: formula` + `rate_type: {bo: rate_type, code: RT_FREIGHT|RT_FUEL|RT_WAITING|RT_LIFTING|RT_ACCESSORIAL}` + `params: {expr: lookup_amount}`；seq 90 `element_type: round` + `params: {mode: round, digits: 2}`；
  - `PRICE_MIN_FREIGHT`：seq 10 `formula` + `rate_type: RT_MIN_FREIGHT` + `params: {expr: lookup_amount}`；seq 20 `round` digits 2。
- 说明：不扩展 `calc_procedure_step.element_type` 枚举（不加 floor 算子）；最低收费由 `TransportPricingService` 通过独立 `RT_MIN_FREIGHT` 记录与 min-only 过程取数后比较，等价 floor；记录此校准到 P1 G2。
- 新增迁移 `v617__tm_pricing_masterdata_seeds.py`：只播种 `RT_MIN_FREIGHT` 与上述两个 `calc_procedure`/步骤（若 `pricing.yaml` 播种主流程已覆盖，则 verify 只校验存在）；幂等按 `code`，verify 比对；rollback 只删未被 `rate_records`/`pricing_determinations` 引用的本迁移行；结构与 v613/v614 一致；PG 入口。

**5-2 有效期聚合与重叠校验（遵守 D10：不新增 guard_registry 守卫）**
- 在 `meta/services/transport_pricing_service.py` 实现：
  - `get_rate_table_effective_range(ds, rate_table_id) -> Tuple[Optional[str], Optional[str]]`：`SELECT MIN(valid_from), MAX(valid_to) FROM rate_records WHERE rate_table_id=?`（tenant 护栏；空表返回 `(None, None)`；null 视为开放端保持 null）；
  - `assert_rate_record_period_valid(ds, payload, exclude_id=None) -> None`：
    - 必填 `rate_table_id`, `rate_type_id`, `keys`；`valid_from <= valid_to`（两者都有时）；
    - 查询同表同 `rate_type_id` 且 `status='active'` 的现有记录（排除 `exclude_id`）；把 `keys` 规范化（`json.dumps(json.loads(keys), sort_keys=True, separators=(',',':'))`，兼容 dict/str）；同 `key_schema_id` + 同规范化 keys + 有效期区间重叠（闭开 `[from, to)`？P1 §2.9 与 pricing 引擎使用“含下不含上”`[valid_from, valid_to)`，**统一按 `[from, to)`**：`from < existing_to` 且 `existing_from < to`，null=±∞）→ 抛 `TransportPricingError('RATE_RECORD_PERIOD_OVERLAP', ...)`；
  - `save_rate_record(payload, record_id=None)`：先调 `assert_rate_record_period_valid`，再创建/更新（走既有 CRUD/service，不绕开表结构）；运输费率维护接口只走本方法；
  - 风险登记：通用 `rate_record` 元数据 CRUD 仍可绕过本校验（遵守 P1 D10 暂不改平台守卫）；在 `spec-tm-rule-model`/本 spec 风险表记录，并由 MD-T10 lint 检查运输相关文档/代码不得新增 `rate_record_no_overlap` 守卫。
- 错误码登记：`RATE_RECORD_PERIOD_OVERLAP` 加入 `meta/core/error_codes.py` + 消息目录（`message_catalog --check` 通过）。

**5-3 `TransportPricingService`（`meta/services/transport_pricing_service.py`）**
- 类：`TransportPricingError(ValueError)`，属性 `code`、`field_name`（参考 `FreightOrderError` 风格）；
- 构造 `__init__(self, data_source)`；
- 公开方法：
  - `price(self, context: Dict[str, Any]) -> Dict[str, Any]`，context 必填键：
    - `org_id/doc`（可选仅回传）、`carrier_id` 或 `carrier_party_id`、`lane_id`（必需，必须是 active lane 且日期有效）、`transport_mode_id`（若缺失从 lane 取）、`service_id`（可选，若传必须匹配 lane.service_id）、`service_date`（ISO）、`currency`（必需）、`base`（计费基数，默认 `1.0`；如传 `chargeable_weight` 则由调用方明确）、`shipment/document` 可选用于 trace 透传；
  - `resolve_rate_table(self, carrier, currency, on_date) -> Dict`：候选 `rate_tables` 条件 `status='approved'`、`currency=?`、`COALESCE(type,'agreement')='agreement'`；优先 `party_id = carrier.party_id`，次选 `party_id IS NULL`；按 `id ASC` 顺序逐个尝试取价；无表或全部无命中抛 `TransportPricingError('TM_RATE_MISSING', ...)`；
  - `_slots(carrier_id, lane_id) -> list[dict]`：查 `lookup_sequences` 中 `code='LK_TRANSPORT'` 的 `steps`（用 `tenant_scoped_query`/既有 normalize；或复用 `PricingService._slot_keys_for`），按 slot 的 `key_schema.key_fields` = `['carrier_id','lane_id']` 组 `[{'carrier_id': ..., 'lane_id': ...}]`；任一键缺失抛 `TM_RATE_MISSING`（或字段错误）；
  - 取价流程：
    1. 用 MD-T9 `resolve_carrier` 解析 carrier（接受 carrier_id/carrier_party_id；若均无抛 `TM_RATE_MISSING`）；用 MD-T4/MD-T9 校验 lane active + 日期有效 + mode 一致；`services` 可选校验；
    2. 解析 `service_date` 日期与 currency；调用 `validate_rate_carrier_party_consistency(ds, table.party_id, carrier.id)`；
    3. `PricingService(self.ds).price_line(process_code='PRICE_TRANSPORT', rate_table_id=table['id'], slot_keys=slots, base=base, sequence_code='LK_TRANSPORT', valid_on=service_date, persist=False)`；捕获 `PricingError`/`ResolutionError`/`CalculationError` → 转 `TransportPricingError('TM_RATE_MISSING'|'TM_RATE_SEQUENCE_INVALID')`；
    4. 必须确认 **`RT_FREIGHT` 步骤实际命中**（看 `price_line` 返回的 `step_results`/`traces`；如引擎主查表 `hit_ids` 在混合 `rate_class` 下不能等价表达，则适配器在调用前用 `PricingService.load_candidates(rate_table_id, rate_type_id=RT_FREIGHT.id, valid_on=service_date)` + lookup 或独立 `PRICE_FREIGHT_ONLY` 判定存在性）；未命中则试下一张表，最终 `TM_RATE_MISSING`；附加费未命中按 0 处理；
    5. min charge：调用 `price_line(process_code='PRICE_MIN_FREIGHT', rate_table_id=table['id'], slot_keys=slots, base=base, sequence_code='LK_TRANSPORT', valid_on=service_date, persist=False)`；仅当 `RT_MIN_FREIGHT` 实际命中（`hit_ids` 非空）且 `net_amount > base_total` 时追加调整行 `{rate_type: 'RT_MIN_FREIGHT', amount: round(min - base_total, 2), kind: 'min_charge_adjustment'}`；
    6. 返回 `{carrier_id, lane_id, rate_table_id, currency, service_date, slot_keys, lines: [{rate_type, amount, ...}], base_amount, min_charge_applied, total, result}`（`result` 保留 `price_line` 原始输出供 trace，金额保留 2 位）；
  - `explain(self, document_type, document_id, document_line_id=None)`：直接委托 `PricingService.explain`（可选，不新增明细表）。
- `delivery_restriction.service_code` 校验：
  - YAML 增 relation `delivery_restriction_to_service`：`type: reference`, `target: transport_service`, `source_field: service_code`, `target_field: code`, `cardinality: N:1`；
  - `guards` 增 `relation_target_exists`，`params: {relation_id: delivery_restriction_to_service}`，actions `[crud_create, crud_update]`；
  - 注意 `relation_target_exists` 已支持 `target_field=code`（SQL `SELECT 1 FROM transport_services WHERE code = ? LIMIT 1`；空值放行；表缺失 fail-open）。

**测试用例**
1. `test_pricing_seed_transport_min_and_procedures`: `RT_MIN_FREIGHT` 及 `PRICE_TRANSPORT`/`PRICE_MIN_FREIGHT` 记录存在、步骤顺序/表达式正确；旧 `test_seed_declares_transport_rate_types` 5 类型仍通过。
2. `test_v617_idempotent_verify_rollback`: 临时库播种与回滚引用保护。
3. `test_rate_record_period_overlap_validation`: `[2026-01-01,2026-07-01)` vs `[2026-06-01,2026-12-31)` 拒绝（`RATE_RECORD_PERIOD_OVERLAP`）；相邻 `[..,2026-07-01)` / `[2026-07-01,..)` 允许；不同 keys/type/table 允许；null 边界开放区间正确；`keys` 为 dict/字符串两种输入等价。
4. `test_transport_pricing_service_quote`: 用 in-memory 真实表（含 rate_tables/rate_records/rate_types/calc_procedure/steps/lookup）或 stub PricingService 注入；验证：正常 base+fuel 合计；min 调整追加；base≥min 不追加；缺 rate 表/无命中 `TM_RATE_MISSING`；party/carrier 不一致拒绝。
5. `test_delivery_restriction_service_code_guard`: 存在 service_code 通过、不存在拒绝、空放行、表缺失 fail-open。
6. `test_no_rate_guard_added`: `test_transport_p1.py` 既有 `test_removed_transport_rate_guards_absent` 不回归；新增测试断言 `RATE_RECORD_PERIOD_OVERLAP` 在 error_codes 且无名为 `rate_record_no_overlap` 的注册守卫。

**验收**：`price()` 对同一上下文可重复调用（纯计算+可选外部 persist 由调用方决定）；返回明细可追溯；`RATE_RECORD_PERIOD_OVERLAP` 消息目录检查通过。

---

### MD-T6 设备组主数据与资源关联（P2）

**目标**：建独立设备组主数据，供规划/费率/装载约束使用；不把车型塞进 `container_type` 或 `resource` 临时字段。

**新对象 `transport_equipment_group`（表 `transport_equipment_groups`）**
| 字段 | 类型/约束 | 说明 |
|---|---|---|
| `code` | string(40), required, unique | 设备组编码（如 DRY_VAN_28FT） |
| `name` | string(120), required | 名称 |
| `transport_mode_id` | integer, nullable, relation → transport_mode.id, index `idx_te_group_mode` | 适用运输方式（空 = 通用） |
| `status` | string(20), required, default active, enum active/inactive | 状态 |
| `max_weight` | number, nullable | 最大载重，>0 校验；单位 `weight_uom_id` |
| `max_volume` | number, nullable | 最大容积，>0；单位 `volume_uom_id` |
| `usable_length` / `usable_width` / `usable_height` | number, nullable | 可用内尺寸，>0；长度单位 `length_uom_id` |
| `weight_uom_id` / `volume_uom_id` / `length_uom_id` | integer, nullable, relation → `uom`（按 `items.yaml`/`uoms` 既有列与 relation 写法复用） | 计量单位 |
| `temperature_controlled` | boolean, required, default false | 是否温控设备 |
| `temperature_min` / `temperature_max` | number, nullable | 温控下限/上限（℃；`min <= max`） |
| `description` | text, nullable | 说明 |

- 索引：`uq_te_group_code (code)`、`idx_te_group_mode (transport_mode_id, status)`；`deletion_policy: restrict`（`restrict_on` 追加 `{table: resources, foreign_key: transport_equipment_group_id, message: 设备组被资源引用，不能删除}`，按既有 YAML 形状书写）；
- 守卫 `transport_equipment_group_values_valid` actions `[crud_create, crud_update]`：所有非空容量/尺寸 > 0；`temperature_min <= temperature_max`；`temperature_controlled=true` 时至少设置 `temperature_min` 或 `temperature_max` 之一（或两者都空允许？**要求至少一端非空**，与 storage_condition 一致性口径；若业务需要“全温区”用两端都填极值；测试断言）；失败字段对应。
- `resources` 表新增 `transport_equipment_group_id`（integer nullable，relation `resource_to_transport_equipment_group` target `transport_equipment_group` source_field `transport_equipment_group_id` target_field id cardinality N:1，索引 `idx_resource_equipment_group`）；不加守卫强制仅 vehicle（资源角色由业务维护）。

**迁移 v618**
- 文件 `meta/migrations/v618__transport_equipment_groups.py`：建表 + 索引；`resources` 加列；verify 检查表/列/索引；rollback 仅删表/列（列有其他数据时按策略保留并打印）；PG 入口。

**测试用例**
1. `test_equipment_group_schema_declared`: 字段/索引/relations/fk/guards/restrict_on 声明。
2. `test_equipment_group_guards`: 负容量/零尺寸拒绝、温控缺值拒绝、min>max 拒绝、合法通过、空值放行。
3. `test_resource_equipment_group_column`: resource 字段与 relation 声明、迁移幂等/verify。

**指标对齐**：OTM Equipment Group 必填 effective weight / profile、SAP 车厢容量/隔舱、Transporeon 多设备细分（冷藏/Mega/Jumbo/Long-truck）由 `max_weight/max_volume/usable_*/temperature_*` 与 `transport_mode_id` 承载；装载决策规则后续单独接入。

---

### MD-T7 承运商资质/合规主数据（P2）

**目标**：落实规则模型 §7-3 的 `carrier_qualification`，提供有效期/暂停查询，支撑后续 `TM_CARRIER_NOT_ELIGIBLE`。

**新对象 `carrier_qualification`（表 `carrier_qualifications`）**
| 字段 | 类型/约束 | 说明 |
|---|---|---|
| `carrier_id` | integer, required, relation → `carrier.id`, N:1, index `idx_cq_carrier` | 承运商 |
| `qualification_type` | string(30), required, enum `insurance/business_license/hazmat/iso/gdp/other` | 资质类型；新类型改枚举+迁移，不硬编码 |
| `cert_no` | string(80), nullable | 证书/保单号 |
| `valid_from` | date, nullable | 生效起（含） |
| `valid_to` | date, nullable | 生效止（含；空=长期） |
| `status` | string(20), required, default active, enum `active/suspended/revoked` | 资质状态 |
| `description` | text, nullable | 说明 |

- 索引：`idx_cq_carrier (carrier_id)`、`idx_cq_lookup (carrier_id, qualification_type, status, valid_to)`、唯一 `uq_cq_cert (carrier_id, qualification_type, cert_no)`（nullable cert_no 多行由数据库 null 语义允许；如需防重复空号则由服务校验）；
- 守卫：
  - `carrier_qualification_carrier_ref` actions `[crud_create, crud_update]`：`carrier_id` 必填且存在（表缺失 fail-open）；`carrier_qualification` 不挂 org；
  - `carrier_qualification_period_valid`：两端都有且 `valid_from > valid_to` → fail field `valid_to`；
  - `carrier_qualification_enum_valid` 可由元数据 enum 负责，不额外建守卫（保持 schema 声明为准）。
- 读取 helper（MD-T9 `TransportMasterdataService.get_carrier_eligibility`）：
  - 输入 `carrier_id`, `on_date=None`（默认今日 ISO）, `required_types=None`（None = 仅查是否存在过期/暂停；传入集合则校验每个 type 至少一条有效记录）；
  - 判定单条有效：`status='active'` 且 `(valid_from IS NULL OR valid_from <= on_date)` 且 `(valid_to IS NULL OR valid_to >= on_date)`（闭区间，与 carrier_capability 一致）；
  - 返回 `{'eligible': bool, 'checked': [...], 'missing_types': [...], 'expired': [...], 'not_yet_valid': [...], 'suspended_or_revoked': [...]}`（过期/未生效/停用分别列出；`required_types` 为 None 且无任何 active 资质时 eligible ？**定义**：`required_types is None` 时只要求没有 expired/suspended/revoked 阻断项时 eligible=True 且返回 `'has_any': bool`；实施以测试固定，避免歧义；建议 required_types 默认空 tuple 表示“不要求具体资质”，仅当存在 suspended/revoked 或传了 required_types 缺有效时 eligible=False；过期记录不影响 eligible 除非 required_types 要求该类型且无其他有效替代）。

**迁移 v619**
- 建表 + 索引；verify 存在性；rollback 仅删表（若有数据保留? 新表由本迁移创建，回滚可删；打印计数）；PG 入口。

**测试用例**
1. `test_carrier_qualification_schema_declared`: 字段/枚举/索引/relations/guards。
2. `test_carrier_qualification_guards`: 缺 carrier / 不存在 carrier 拒绝（表缺失放行）、period 反转拒绝。
3. `test_carrier_eligibility_windows`: 有效期内 active→eligible；过期/未生效/暂停/撤销分别归类；边界 `valid_to` 当天有效；required_types 多类型：缺类型/过期无替代→eligible=False；同类型两条（一条过期、一条有效）→eligible=True。

---

### MD-T8 元数据引用关系补齐（P2）

**目标**：让预约/交接/结算的引用由元数据声明并被 Fact/FK/guard 统一消费；不改业务主流程。

**关系清单（精确字段名）**
| 对象 | 新增 relations |
|---|---|
| `transport_appointment`（`transport_appointments`） | `transport_appointment_to_org`（`org_id → org.id`）、`transport_appointment_to_dock_resource`（`dock_resource_id → resource.id`） |
| `transport_handover`（`transport_handovers`） | `transport_handover_to_appointment`（`appointment_id → transport_appointment.id`）、`transport_handover_to_dock_resource`（`actual_dock_resource_id → resource.id`）、`transport_handover_to_carrier_party`（`actual_carrier_party_id → party.id`）、`transport_handover_to_vehicle_resource`（`actual_vehicle_resource_id → resource.id`）、`transport_handover_to_trailer_resource`（`actual_trailer_resource_id → resource.id`）、`transport_handover_to_driver_resource`（`actual_driver_resource_id → resource.id`）；`transport_handover_to_carrier`（`actual_carrier_id → carrier.id`，MD-T3 已建） |
| `freight_order`（`freight_orders`） | `freight_order_to_carrier_party`（`carrier_party_id → party.id`）；`freight_order_to_carrier`（`carrier_id → carrier.id`，MD-T3 已建） |
| `delivery_restriction` | `delivery_restriction_to_service`（`service_code → transport_service.code`，MD-T5 已建）；原有 `delivery_restriction_carrier` 保留 |

- 所有 id 型 relation 的 guards 声明 `relation_target_exists`（`params: {relation_id: <上面的 relation id>}`，`actions: [crud_create, crud_update]`）；`delivery_restriction_to_service` 的守卫已在 MD-T5 声明，不重复声明。
- `transport_appointment.doc_ref_type/doc_ref_id` 为多态引用，登记为 lint 白名单例外；`transport_handover.doc_ref_type/doc_ref_id` 同理。
- 不新增迁移：relations/guards 为元数据；新库由 `sync_schema --generate` 生成 FK；旧库（缺 FK）由运行时守卫兜底；不重建旧表。

**测试用例**
1. `test_tm_relations_declared`: 逐项断言 relations 名称/source_field/target/target_field/cardinality 与 guard 声明。
2. `test_relation_target_exists_guards`: 对 appointment.dock_resource_id、handover.actual_driver_resource_id/existing appointment、freight_order.carrier_party_id 各测：不存在拒绝、空放行、表缺失 fail-open、存在通过（用 `_StubSource` 或真实最小 db，与 `test_masterdata_wms_followup.py` 的 relation 守卫测试同构）。
3. `test_generated_schema_fk_for_tm_relations`: 读取 `generated_schema.sql`，断言 `transport_handovers`/`transport_appointments`/`freight_orders` CREATE TABLE 含对应 `REFERENCES` 子句（id 型 relation）。

---

### MD-T9 主数据读取服务、状态过滤与规则口径统一（P2）

**目标**：TM 主数据读取收口到一个服务；所有状态/有效期/唯一解析规则只写一处；固定规则维度决策。

**服务 `meta/services/transport_masterdata_service.py`**
```python
class TransportMasterdataService:
    def __init__(self, data_source): ...
    def get_active_mode(self, *, mode_id=None, code=None) -> Optional[Dict]
    def resolve_carrier(self, *, carrier_id=None, party_id=None,
                        carrier_name=None, require_active=True) -> Optional[Dict]
    def resolve_service(self, *, service_id=None, code=None,
                        require_active=True, on_date=None) -> Optional[Dict]
    def resolve_lane(self, *, from_location_id, to_location_id,
                     transport_mode_id, on_date=None, service_id=None) -> Optional[Dict]
    def get_equipment_group(self, *, group_id=None, code=None,
                            require_active=True) -> Optional[Dict]
    def get_carrier_eligibility(self, carrier_id, on_date=None,
                                required_types=None) -> Dict
    def assert_carrier_supports_mode(self, carrier_id, mode_id) -> None  # 不支持抛 ValueError
```
- 解析/状态规则：
  - 全部查询带 tenant 护栏：优先 `tenant_scoped_query`（来自 `meta.core.tenant_sql_guard`），或使用既有 tenant-aware data_source API；禁止新增未被现状护栏识别的裸 SQL（`test_tenant_paths_all` 新文件 0 违规）。
  - `resolve_carrier` 顺序：`carrier_id`（传了就必须命中，否则 None）→ `party_id`（`carriers.party_id=?` 唯一）→ `carrier_name`（`carriers.name=?` 唯一且 active；多命中/无命中 → None）；`require_active=True` 仅接受 `status='active'`；查询列返回 `id, code, name, party_id, status, time_zone, network_ref`。
  - `get_active_mode`：by id 或 code，`status='active'`。
  - `resolve_service`：by id/code，`status='active'`；若传 on_date 且未来可能扩展日历不校验（本期无 service 有效期列，不假装校验）。
  - `resolve_lane`：MD-T4 契约；返回 lane dict（含 `id/from_level/from_code/to_level/to_code/transport_mode_id/service_id/valid_from/valid_to`）。
  - `get_equipment_group`：by id/code，`status='active'`。
  - `assert_carrier_supports_mode`：查 `carrier_transport_modes`（该表无 `status` 列，只查 `carrier_id=? AND transport_mode_id=?` 是否存在；表缺失按无支持处理或 fail-open？**读取契约**：表缺失抛 `ValueError` 前先由调用方决定；本 helper 表缺失返回支持=通过并 WARNING，与旧库兼容；存在但无记录抛 `ValueError`）；不支持抛 `ValueError`（不新增错误码），测试断言异常类型与文案关键字。
- 服务消费者改造（避免双实现）：
  - `delivery_change_service._require_carrier_capability` 用 `resolve_carrier`；
  - `transport_execution_service.record_handover` 用 `resolve_carrier(party_id=...)` 回填 `actual_carrier_id`；
  - `freight_order_service` 用 `resolve_carrier(party_id=...)`；
  - `shipment_service`/`delivery`/`transfer_shipment_service` 用 `resolve_carrier(carrier_name=...)`（或 carrier_id 直接校验存在）；
  - `TransportPricingService` 用 `resolve_carrier`/`resolve_lane`/`get_active_mode`。
- 规则参数口径：
  - `meta/services/transport_dims.py` docstring 更新：明确“carrier_id/lane_id 维度已在 `factor_catalogs`（运价键）存在，但**不进入 `control_parameter_value` 规则参数维度**；规则侧承运商维度校验走 `get_carrier_eligibility` 与既有规则服务”。
  - 新增测试断言：`transport_dims` 无 `carrier_id`/`lane_id` 输出键（用既有函数返回值断言 `set(result.keys()) <= {'org_id'}`，不改行为）；`spec-tm-rule-model` §11 追加该决议注记。

**测试用例**
1. `test_masterdata_service_carrier_resolution`: carrier_id 优先；party_id 唯一；名称唯一 active；多/无命中 None；inactive 拒绝（require_active）。
2. `test_masterdata_service_mode_service_equipment`: active/inactive 过滤；code/id 查询；缺失返回 None。
3. `test_carrier_supports_mode`: 有记录通过/无记录抛错（用最小表或 stub）。
4. `test_masterdata_service_tenant_safe`: 用 `SQLiteAdapter` 内存库 + tenant_id 表验证 tenant 过滤（或直接用 tenant guard 测试基线）；新文件无护栏违规。
5. `test_transport_dims_contract_unchanged`: `dims_for_shipment` 仅返回 org_id 维度（引用既有 fixture）。

---

### MD-T10 治理门禁、lint 与迁移运行手册（P2 收口）

**目标**：防止口径回退；固化验收与发布步骤。

**`meta/tools/tm_masterdata_lint.py`（仿 `wms_masterdata_lint.py`：`run_lint(root) -> list[dict]` + CLI 非 0 退出）**
规则：
1. `carrier_name` 不得作为场景主数据/能力/结算/单据的 `semantics.business_key` 或唯一索引字段：检查对象列表 `{'carrier_capability','freight_order','shipment','delivery','transfer_shipment'}` 的 YAML `business_key`/`indexes[unique]`/`fields` 名称不含仅 `carrier_name` 的业务键（`carrier_name` 可出现在非唯一索引/快照字段）；`carrier_capability` 必须含 `carrier_id` 字段与 relation。
2. 运输主数据表（`carriers`, `carrier_external_codes`, `carrier_transport_modes`, `transport_modes`, `transport_services`, `transport_lanes`, `transport_zones`, `transport_zone_members`, `transport_equipment_groups`, `transport_appointments`, `transport_handovers`, `freight_orders`, `freight_order_lines`, `carrier_qualifications`, `carrier_capability`）中以 `_id` 结尾的字段必须有 `relations` 声明，白名单：`doc_ref_id`、`appointment_id`（T8 已声明）等；生成 checklist 输出到 lint 结果。
3. `transport_zone_member` 的 `member_level` 枚举不得新增 `zone`（禁止嵌套）；`transport_lanes` 端点层级枚举必须与 zone member 层级同集合（除 zone→location 映射关系；写测试断言集合差集）。
4. 计划表名围栏：`meta/schemas` 中不得出现表名 `freight_order_stops` / 计划语义的 `freight_order_lines` 新定义（仅允许结算单 `freight_orders`/`freight_order_lines` 现有 YAML）；任何新计划对象须以 `transport_freight_` 前缀。
5. `transport_modes` seed 校验：调用 `meta.core.tm_masterdata_seed.validate_seed_against_schemas()` 必须为空；`meta/seeds/tm_masterdata.yaml` 存在且含 8 条。
6. `delivery_restriction.yaml` 必须存在 `delivery_restriction_to_service` relation + `relation_target_exists` guard（params.relation_id 对应）。
7. `generated_schema.sql` 不得含未加 relation 的 transport 主数据 `_id` 字段（通过 YAML 侧检查已足够；此条可选校验生成物与 YAML 一致）。

**`meta/tools/tm_masterdata_health.py`（或 `meta/services/transport_masterdata_health.py` + CLI）**
- 输出 JSON（`--json`）或表格：
  - `carrier_capability_missing_carrier_id`
  - `freight_orders_missing_carrier_id`
  - `transport_handovers_missing_actual_carrier_id`
  - `shipments_missing_carrier_id` / `deliveries_missing_carrier_id` / `transfer_shipments_missing_carrier_id`
  - `delivery_restrictions_bad_service_code`
  - `carrier_capability_legacy_unmatched`
- 表缺失计数返回 `null` 或跳过，不抛错；`--strict` 下任一 > 0 返回非 0；默认只报告返回 0（运行手册用）。
- 仅读 tenant 1 或 current tenant（参数 `--tenant`），SQL 走 tenant guard 可识别 wrapper 或只读 param；避免租户护栏红线。

**测试**
1. `test_tm_masterdata_lint_ok`: 当前仓库 `run_lint(root)==[]`。
2. `test_tm_masterdata_lint_catches_violations`: 在临时目录复制最小 schema 夹具备份，构造：carrier_capability 以 name 为唯一键、缺 carrier_id relation、delivery_restriction 丢 guard、出现 `freight_order_stop.yaml`、seed 缺一条 → 断言 lint 报错且定位到对象。
3. `test_tm_masterdata_health_counts`: 内存/临时 db 预置未回填数据与坏 service_code，断言计数正确、表缺失不抛错、`--strict` 退出码 1。
4. `test_tm_old_spec_amendments`: 读取旧计划 spec 头部含“命名校准”与 `transport_freight_orders` 等关键字（防止文档回退；若旧 spec 修改在 MD-T2 已做）。

**旧 spec 校准清单（实施时逐条改头部注记，不改历史结论正文）**
- `spec-transport-foundation-p1`：
  - §2.11 seed 落点 → `meta/seeds/tm_masterdata.yaml`；
  - G1/G2/G4 状态更新：G1 由 MD-T5 聚合 helper 落地，G2 由 `RT_MIN_FREIGHT` + 适配器比较落地（不扩 floor 算子），G4 由 `TransportPricingService` 落地；G5 继续生效；
  - zone/postal P2 标记“由 MD-T4 落地”。
- `spec-transport-freight-order-impl`：MD-T2 改名表与引用。
- `spec-tm-rule-model`：
  - §7 表 3 “item/resource 无危险品/温控字段”更正为 `dangerous_goods` + `items.storage_condition_id → storage_conditions` 已具备；`carrier_qualification` 标注由 MD-T7 落地；
  - §11/Q4 维度与 `carrier_lanes` 决议（MD-T9 不扩 rule dims；不建 `carrier_lanes`）。
- `spec-oms-supply-chain-unified-architecture-2026-12-06`：`carrier_capability` 增补 `carrier_id` 业务键与读路径说明。

**运行手册（dev/生产发布顺序）**
1. `python -m meta.tools.sync_schema --generate` 与 `--generate --source postgresql`（检查输出包含新表/列/FK/索引）；运行 `python -m meta.tools.declaration_gate`、`schema_lint`、`validate_ui_view_config`；`python tools/gen_tenant_tables.py --check`、`gen_uid_type_codes.py --check`、`python -m meta.tools.message_catalog --check`（或仓库实际模块名，实施时读取 tools 目录确认）。
2. 迁移顺序：v614 → v615 → v616 → v617 → v618 → v619（每个 `migrate` 幂等；先备份 DB；PG 用 `run_pg_migration_conn` 路径）。
3. 运行 `python -m meta.tools.tm_masterdata_lint`（应为空）与 `tm_masterdata_health --json`；确认未回填/悬空计数在容忍范围再开启业务写入。
4. 测试：
   - `python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/test_tm_masterdata_followup.py,meta/tests/test_transport_p1.py`
   - 回归：`meta/tests/test_transport_p1.py`、`meta/tests/service/pricing/`（定价引擎）、`freight_order` 结算测试、OMS `delivery_change` 测试、`test_tenant_paths_all.py`、`test_layering_contract.py`、迁移幂等矩阵。
   - 门禁：`python scripts/lint_tests.py --changed --fail-on medium`。
5. 观测告警：`carrier_capability_missing_carrier_id`、`delivery_restrictions_bad_service_code` 趋势归零；`RT_MIN_FREIGHT` 每租户只能由迁移创建默认记录（用户自定义费率记录不算）。
6. 回滚：按迁移反向 v619→v614；v615 回滚只删索引（列/回填保留，见 MD-T3 说明）；代码回退需同时回滚生成产物与种子索引。

---

## 4. 实施顺序与依赖

```
MD-T1 (seed) ──────────────────────────────┐
MD-T2 (命名契约) ──────────────────────────┤
MD-T3 (carrier_id 收敛/回填/helper) ───────┼──> MD-T5 (用 consistency helper)
MD-T4 (zone + lane + resolver) ───────────┼──> MD-T9 (合并读取服务)
MD-T6 (equipment group) ──────────────────┤
MD-T7 (carrier qualification) ────────────┘
MD-T8 (relations/guards) ─────────────────> MD-T10 (lint/health/runbook/旧spec注记)
```

交付切片：
- **切片 A（P0）**：MD-T1 + MD-T2；
- **切片 B（P1）**：MD-T3 + MD-T4 + MD-T5；
- **切片 C（P2）**：MD-T6 + MD-T7 + MD-T8 + MD-T9 + MD-T10。

## 5. 风险与已知限制

| 风险/限制 | 处置 |
|---|---|
| MD-T5 通用 `rate_record` CRUD 仍可绕过 service 层重叠校验（遵守 P1 D10 不新增 rate 守卫） | 文档明确，运输维护接口只走 `TransportPricingService.save_rate_record`；如需平台级强门禁，后续单独立项评估拦截器/守卫并更新 `test_removed_transport_rate_guards_absent` |
| MD-T3 v615 rollback 无法区分回填值与用户后续写入值 | 规定回滚保留列与回填值，仅删索引；verify/健康检查持续报告遗留 null；迁移注释与测试固化 |
| `carrier_capability` 改为 `carrier_id` 后旧调用只发 `carrier_name` 会失败 | 迁移/服务先回填，OMS 读路径双查；外部调用方按 guard 错误提示升级；本 spec MD-T10 同步更新 OMS 架构文档 |
| `transport_zone_member` 禁止跨 active zone 重复成员 | 限制表达力但保证解析唯一；研究中的 OTM 允许区域重叠，本平台 MVP 选择确定性优先，若业务需要重叠需另立解析规则（不在本期） |
| MD-T5 新增 `PRICE_TRANSPORT`/`PRICE_MIN_FREIGHT` 种子与旧 `pricing_seed` 基线数量断言 | 实施时更新 `test_pricing_seed` / `test_transport_p1.py` 基线并保留旧 5 类型断言 |
| MD-T4 postal3/postal5 按数字邮编校验（`^\d{3}$`/`^\d{5}$`） | 覆盖国内/数字邮编场景；如业务需要字母数字国际邮编，另立变更放宽正则并更新守卫测试，不在本期预埋 |

## 6. 全局验收矩阵

| 验收项 | 命令/测试 |
|---|---|
| 种子/Schema 对齐 | `test_tm_masterdata_followup.py` + `tm_masterdata_lint` |
| 迁移幂等/verify/rollback/PG 入口 | `test_v614/v615/v616/v617/v618/v619` + `test_migration_idempotency_matrix.py` |
| 守卫/字段/关系声明 | `test_transport_p1.py`（更新）+ `declaration_gate` + `schema_lint` |
| 生成产物 | `sync_schema --generate`（SQLite/PG）+ `gen_tenant_tables --check` + `gen_uid_type_codes --check` |
| 租户护栏 | `test_tenant_paths_all.py`（新文件 0 违规，不改 baseline） |
| 分层契约 | `test_layering_contract.py`（不改 `layering_baseline.json`） |
| 定价/结算/OMS 回归 | `test_transport_p1.py`、`meta/tests/service/pricing/`、`*freight_order*`、`*delivery_change*`、`test_oms_*` |
| 测试门禁 | `python scripts/lint_tests.py --changed --fail-on medium` |
