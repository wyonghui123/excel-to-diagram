# 运输管理（TM）主数据待办实施规格（MD-T1～MD-T10）

> 状态：待实施（Draft）
> 日期：2026-12-18
> 研究输入：
> - 头部产品（2026）：[research-tms-masterdata-leaders-2026-12-18.md](research-tms-masterdata-leaders-2026-12-18.md)
> - 既有研究：[research-sap-tm-2026-11-24.md](research-sap-tm-2026-11-24.md)、[research-fusion-tms-2026-11-24.md](research-fusion-tms-2026-11-24.md)、[research-tms-leaders-p1-2026-11-24.md](research-tms-leaders-p1-2026-11-24.md)
> - 既有规格：[spec-transport-foundation-p1-2026-11-24.md](spec-transport-foundation-p1-2026-11-24.md)、[spec-transport-freight-order-impl-2026-11-24.md](spec-transport-freight-order-impl-2026-11-24.md)、[spec-tm-rule-model-2026-11-28.md](spec-tm-rule-model-2026-11-28.md)、[spec-wms-transport-execution-c1-c6-2026-11-25.md](spec-wms-transport-execution-c1-c6-2026-11-25.md)

---

## 0. 背景与边界

### 0.1 复核既有 spec 后的事实结论

1. **P1 主数据已实现**：`carriers` / `carrier_external_codes` / `carrier_transport_modes` / `transport_modes` / `transport_services` / `transport_lanes`、location 四字段（lat/lng/geo_precision/time_zone）、运价复用定价引擎（`rate_types`/`rate_tables`/`rate_records`）、月台/交接复用 `resource`/`calendar`。对应守卫在 `meta/core/guard_registry.py`（`carrier_*`、`transport_lane_*`、`location_geo_consistency`）。
2. **P1 遗留的口子与代码事实一致**：
   - `transport_modes` 只有 schema/权限，**仓库内无种子/迁移数据**（`meta/seeds/pricing.yaml` 无 transport_mode 记录）；
   - `transport_lane_endpoint_code_exists` 对 `postal3/postal5/zone` 明确注释“P1 接受自由编码，字典与校验 P2”；
   - `carrier_capability`（OMS v471）以 `carrier_name` 文本为业务键，无 `carrier_id`/relations；
   - `freight_orders` 是运费结算单（`delivery_id` + 金额/发票匹配），与 `spec-transport-freight-order-impl` 中计划产物 `freight_order` 同名；`freight_unit`/`freight_order_stop` 在代码与 schema 中均不存在；
   - `transport_appointments` / `transport_handovers` 无 `relations` 声明；`delivery_restrictions.service_code` 是自由文本；
   - 定价缺 `RT_MIN_FREIGHT` 种子、`rate_tables` 无有效期列、无 `TransportPricingService` 适配器、无 `rate_record` 同键有效期重叠守卫；
   - 规则模型 §7 称“item/resource 无危险品/温控字段”已过时：现有 `dangerous_goods`（`item_id/un_no/hazard_class`）与 `items.storage_condition_id → storage_conditions`，**禁止重复建列**。
3. **研究结论**（详见研究文档）：头部产品（SAP TM / Oracle OTM / Manhattan / Blue Yonder / E2open / Transporeon / Descartes / Alpega）的 2026 共同点是：承运商主键唯一 + 外部标识/合规资质、区域/邮编/设备组可聚合主数据、费率与执行路由同源、生效期批量治理。本规格只补这些“单一事实”基础，不做寻源/招标/3D 装载/VRP/月台预约重构/结算重写。

### 0.2 范围

- 做：MD-T1～MD-T10（种子、命名裁定、承运商引用收敛、区域/线路闭环、运价主数据补齐、设备组、承运商资质、引用关系元数据、读取服务/规则口径、治理门禁）。
- 不做：`carrier_lanes` / routing guide 新表（Q4 决策：沿用 `transport_services` + `transport_lanes` + 运价协议表达；P2 开工再评审）；承运商公共网络/招标；Distance/Duration Matrix 独立对象；AI 协议抽取；多级分包。
- 迁移版本：当前最高 `v613__wms_masterdata_seeds.py`，本规格迁移从 `v614` 起递增；新迁移必须含 `migrate_conn` / `verify_conn` / `rollback` / `migrate_pg`，遵循现有迁移模板。
- 元数据门禁：所有 YAML 改动必须过 `sync_schema --generate`（SQLite + `--source postgresql`）、`declaration_gate`、`schema_lint`、`gen_tenant_tables --check`、`gen_uid_type_codes --check`；新增守卫必须注册 `guard_registry` 且过声明门禁。

### 0.3 新增错误码（仅服务层；守卫失败沿用 GUARD_VIOLATION + field/rule）

| 错误码 | HTTP | 含义 |
|---|---|---|
| `RATE_RECORD_PERIOD_OVERLAP` | 422 | 同费率表 + 同报价键 + 同计费类型/区间，有效期区间重叠（MD-T5） |

> 已有 TM 错误码沿用 `meta/core/asset_rule_codes.py`：`TM_RATE_MISSING`、`TM_MIN_CHARGE_VIOLATED`、`TM_RATE_SEQUENCE_INVALID`、`TM_CARRIER_NOT_ELIGIBLE` 等，不重复造码。

---

## 1. 单一事实与元数据模型驱动审视（R1–R8）

| # | 风险 | 后果 | 本规格约束 |
|---|---|---|---|
| R1 | `transport_modes` 默认值散落在文档/迁移常量 | 新库空表、枚举漂移 | 单一清单 `meta/seeds/tm_masterdata.yaml` + loader 校验 schema 枚举；迁移只读清单（MD-T1） |
| R2 | `carrier_name` 文本被当业务键/匹配键 | 改名即失配、跨租户串数据 | 主数据/能力/结算/交接以 `carrier_id`（或 party 关系）为准，name 仅快照；lint 门禁（MD-T3/MD-T10） |
| R3 | 区域/邮编/Zone 端点自由编码，无层级解析 | 线路命中不确定、费率无法下沉 | 新增 `transport_zones` 成员主数据 + 端点字典守卫 + 解析优先级唯一实现（MD-T4） |
| R4 | 计划 `freight_order` 与结算 `freight_orders` 同名 | 新表冲突/语义混淆 | MD-T2 先裁定计划表名 `transport_freight_*` 并修订旧 spec，再允许 P2 编码 |
| R5 | 运价有效期/最低收费/适配器口径各写一套 | 取价不一致、对账失败 | 有效期聚合与重叠校验单实现；最低收费用既有 `RT_MIN_FREIGHT` 记录；适配器只做上下文映射不复写计算器（MD-T5） |
| R6 | 资质/设备组/温度能力重复建在 items/resource | 与既有 `dangerous_goods`/`storage_condition`/`resource_capability` 分裂 | 危险品/温控直接引用既有对象；只新增 `transport_equipment_groups` 与 `carrier_qualification` 两张主数据（MD-T6/MD-T7） |
| R7 | 预约/交接/结算引用无 relations 声明 | 无 FK/无守卫/审计断链 | 引用关系必须声明 YAML `relations` 或 code 型 relation + 通用守卫；生成 DDL FK（MD-T8） |
| R8 | 策略/状态过滤（active/inactive）散落 `if` | 失效承运商/方式仍被选中 | `transport_masterdata_service` 统一读取/解析/资格查询，策略表以 schema 枚举为 key 并在测试断言（MD-T9） |

---

## 2. 待办任务（MD-T1～MD-T10）

### MD-T1 运输方式种子与迁移（P0）

**目标**：`transport_modes` 有唯一默认清单并随迁移幂等落库，空库可立即配置承运商方式关联、时效服务、线路。

**设计**
- 新增 `meta/seeds/tm_masterdata.yaml`（`domain: tm_masterdata`、`tenant_id: 1`、`records.transport_mode`），8 条默认方式：

  | code | name | mode_group | sort_order | status |
  |---|---|---|---|---|
  | `TL` | 公路整车 | `truck` | 10 | `active` |
  | `LTL` | 公路零担 | `truck` | 20 | `active` |
  | `PARCEL` | 包裹快递 | `parcel` | 30 | `active` |
  | `RAIL` | 铁路 | `rail` | 40 | `active` |
  | `AIR` | 航空 | `air` | 50 | `active` |
  | `OCEAN` | 海运 | `ocean` | 60 | `active` |
  | `DRAYAGE` | 集卡短驳 | `truck` | 70 | `active` |
  | `INTERMODAL` | 多式联运 | `intermodal` | 80 | `active` |

- 新增 `meta/core/tm_masterdata_seed.py`：`load_tm_masterdata_seed()`、`get_records(object_name)`、`validate_seed_against_schemas()`（字段存在性、`mode_group`/`status` 枚举、必填校验；问题列表返回）。
- 新增 `meta/migrations/v614__tm_masterdata_seeds.py`：
  - `migrate_conn`：按 `(tenant_id, code)` 存在则跳过（**不覆盖已有自定义行**），插入其余记录，写入 `created_by='migration:v614'`（若列存在）；
  - `verify_conn`：先跑 `validate_seed_against_schemas()` 再逐字段比对 tenant 1 行值；
  - `rollback`：只删除 `created_by='migration:v614'` 且值未被改过、且未被 `carrier_transport_modes` / `transport_services` / `transport_lanes` 引用的行；
  - `migrate_pg`：委托 `run_pg_migration_conn`。
- 校准旧 spec：`spec-transport-foundation-p1 §2.11` 原写“transport_modes 初始值走 meta/seeds/pricing.yaml”；本规格改为 TM 专用 `tm_masterdata.yaml`（`pricing.yaml` 继续只管费率类型/因子/查找序列）。在该旧 spec 头部追加修订引用。

**验收/测试**
- `test_tm_masterdata_followup.py`：清单 8 条、code 集合、`mode_group` 命中 `transport_mode.yaml` 枚举；迁移重复执行幂等；已有同码自定义行不被覆盖；被 `transport_services` 引用的 mode 回滚不删除；`verify_conn=True`。
- 空库迁移后可通过 `transport_mode_id` 建 `transport_services` 与 `transport_lanes`。

---

### MD-T2 `freight_order` 命名与计划产物边界裁定（P0，前置契约）

**目标**：消除“运费结算单 `freight_orders`”与“计划运输单”命名冲突，给 P2 计划对象预留唯一命名，避免后续实现撞表/撞 BO id。

**裁定（本规格生效）**
- 既有 `freight_orders` / `freight_order_lines` 语义 = **运费结算单**（`freight_order` / `freight_order_line`），保持表名、API、权限、测试不动。
- 计划/执行侧（原 `spec-transport-freight-order-impl`）对象更名如下，**旧规格同步修订**：
  - `freight_units` → `transport_freight_units`（BO `transport_freight_unit`）
  - `freight_orders`（计划）→ `transport_freight_orders`（BO `transport_freight_order`）
  - `freight_order_stops` → `transport_freight_order_stops`（BO `transport_freight_order_stop`）
  - `freight_order_lines`（计划）→ `transport_freight_order_lines`（BO `transport_freight_order_line`）
- `transport_appointments` 后续引用计划站点时使用 `transport_freight_order_stop_id`（原 `freight_order_stop_id` 作废）。
- 结算单与计划单关联留待 P2 实现时在 `transport_freight_orders` 或结算单上增加可空外键，本任务不新增任何业务表。

**落点**
- 修订 `docs/specs/spec-transport-freight-order-impl-2026-11-24.md`（头部加“2026-12-18 命名校准”区块与改名表；正文相关对象/表名替换）。
- 修订 `spec-tm-rule-model`、`spec-wms-transport-execution-c1-c6` 中涉及 `freight_order_stop_id` 的引用说明（保留历史，但标注新名）。
- 本任务不改 `meta/schemas/freight_order.yaml` 与 `freight_order_line.yaml`。

**验收**
- 全仓 schema/代码中不存在计划命名的 `freight_order_stops`、`freight_unit(s)` 表；
- 旧计划 spec 的改名对照表存在且与新名一致；结算单回归 `test_freight_order*` 全绿；
- MD-T10 lint 增加“禁止新增 `freight_order_stop*` 表名”规则。

---

### MD-T3 承运商身份收敛与引用回填（P1）

**目标**：运营事实/能力/结算/交接统一用 `carrier_id`（或明确的 party 关系），`carrier_name` 只做快照；新增能力写接口不再允许只填名称。

**设计**
1. `carrier_capability`（OMS v471）
   - 增加 `carrier_id`（integer, nullable，relation → `carrier`，N:1）；保留 `carrier_name` 为快照（显示/兼容旧查询）。
   - 迁移 `v615__tm_carrier_ref_convergence.py`：
     - `carrier_capability.carrier_id` 加列；按 `carrier_name = carriers.name` 且**唯一命中**回填；多命中/无命中保持 null 并记录报告（不阻断迁移）；
     - 回填时把 `carrier_name` 规范为 `carriers.name`。
   - 守卫 `carrier_capability_carrier_ref`（actions: create/update）：
     - create 必须提供可解析的 `carrier_id`（或 `carrier_name` 唯一命中 active carrier 时由服务回填）；无唯一命中拒绝；
     - `carrier_id` 必须存在；若同时给了 `carrier_name` 且与 `carrier.name` 不一致，拒绝（保持快照同源）；
     - `carrier_capability` 业务键/唯一索引从 `carrier_name` 维度切到 `(org_id, carrier_id, service/region...)`（按原 YAML 实际唯一键调整，旧行 null 不参与唯一冲突；迁移先回填再加唯一索引）。
   - 服务 `delivery_change_service` 与路由能力读取：优先按 `carrier_id` 查，兼容旧行 `carrier_id IS NULL AND carrier_name = ?`；日志/报表输出剩余未回填计数。
2. `freight_orders`（结算单）
   - 增加 `carrier_id` nullable + relation `freight_order_to_carrier`；新增 relation `freight_order_to_carrier_party`（`carrier_party_id → party`）。
   - 迁移按 `carriers.party_id = freight_orders.carrier_party_id` 回填 `carrier_id`；无 carrier 记录的 party 保持 null（允许非承运商供应商/个人结算）。
   - 写入点（结算单创建/更新服务）：当 `carrier_party_id` 对应承运商且 `carrier_id` 为空时填充；`carrier_id` 与 `carrier_party_id` 同填时校验 `carrier.party_id` 一致；`carrier_name` 快照同源。
3. `transport_handovers`
   - 增加 `actual_carrier_id` nullable + relation `transport_handover_to_carrier`；保留 `actual_carrier_party_id` 并补 relation 到 `party`。
   - 迁移按 party→carrier 唯一映射回填；交接登记服务在 party 是承运商时回填；外部临时承运商 party 无 carrier 记录允许 null。
4. `shipments` / `deliveries` / `transfer_orders`（若有 carrier_name 字段）
   - 增加 `carrier_id` nullable + relation → `carrier`；保留 `carrier_name` 快照。
   - 迁移按 `carrier_name = carriers.name` 唯一命中回填；写入服务（shipment / delivery / transfer）接受 `carrier_id` 或唯一名称解析，填充 `carrier_id` 并同步 name 快照；不再新增只写 name 的路径。
5. 运价一致性辅助
   - 新增 `validate_rate_carrier_party_consistency(ds, rate_table_party_id, slot_keys)`：若 `rate_tables.party_id` 对应唯一 carrier，则 `slot_keys.carrier_id` 必须等于该 carrier.id（否则报字段错误）；供 MD-T5 适配器与写入校验调用。

**验收/测试**
- 迁移幂等/verify/rollback（rollback 只删新增列值并删除列/索引，需 SQLite 兼容方案按仓库既有迁移方式处理）；
- `carrier_capability`：无 carrier/非唯一名称 create 拒绝；有 carrier 通过；名称不一致拒绝；旧行 null 兼容读取；
- `freight_orders`：party→carrier 回填；校验 `carrier_id.party_id == carrier_party_id`；handover 回填；
- 唯一名称无法匹配时迁移不失败且 health 输出未匹配数量。

---

### MD-T4 区域/线路端点主数据闭环（P1）

**目标**：补 P2 承诺的 zone/postal 字典与线路有效期，提供唯一线路解析 helper。

**设计**
1. 新对象 `transport_zone`（表 `transport_zones`）：
   - 字段：`code`（唯一）、`name`、`zone_type`（枚举 `postal_cluster|region_cluster|location_cluster|custom`）、`status`（`active|inactive`）、`description`；audit_aspect；删除 restrict。
2. 新对象 `transport_zone_member`（表 `transport_zone_members`）：
   - 字段：`zone_id`（FK cascade delete）、`member_level`（枚举 `postal3|postal5|city|state|country|location`，与 lane 端点层级一致，不含 `zone` 嵌套）、`member_code`、`note`；
   - 唯一索引 `(zone_id, member_level, member_code)`；索引 `(member_level, member_code)`；
   - 守卫 `transport_zone_member_no_overlap`：同一 `(member_level, member_code)` 不允许同时属于两个 active zone（创建/更新时校验，失败字段 `member_code`），保证解析唯一；
   - 守卫 `transport_zone_member_code_exists`：`postal3` 匹配 `^\d{3}$`、`postal5` 匹配 `^\d{5}$`；`city/state/country` 必须在 `regions` 对应 level 存在（复用 region 查询）；`location` 必须在 `locations` 存在。
3. `transport_lanes` 扩展：
   - 新增 `valid_from` / `valid_to`（date/datetime，nullable，开放区间）；守卫 `transport_lane_period_valid`（`valid_from <= valid_to`）；
   - 升级 `transport_lane_no_duplicate`：同端点 + 同 mode + 同 service（null 视为相等）下，有效期区间重叠才拒绝；不重叠允许（`[from, to)` 语义，null 视为无穷）；
   - 升级 `transport_lane_endpoint_code_exists`：`zone` 必须在 active `transport_zones` 存在；`postal3/postal5` 格式校验；`city/state/country` 维持 `regions`；`location` 维持 `locations`。
4. 线路解析 helper（写入 `meta/services/transport_masterdata_service.py` 或 `transport_lane_service.py`，模块名匹配 `^transport` 不改 baseline）：
   - `resolve_transport_lane(ds, from_location_id, to_location_id, transport_mode_id, on_date=None, service_id=None)`；
   - 端点候选优先级唯一常量表：`location > postal5 > postal3 > city > state > zone > country`；`zone` 通过 member 匹配 location 的 postal/city/state/country；两侧候选组合按“双方最小 rank 之和”排序，取最优，再按 `(valid_from desc, id)` 稳定 tie-break；无匹配返回 `None`；
   - 只读取 active lane 且 `on_date` 在有效期区间内。
5. 明确不在本期新增 `carrier_lanes`（Q4）。

**迁移**：`v616__transport_zones_and_lane_period.py` 建两张表 + `transport_lanes` 加 `valid_from/valid_to`（规范表已有列则跳过；按仓库迁移 `_migration_schema` helper）。

**验收/测试**
- 现有 `test_transport_p1.py` 中 zone/postal 自由编码用例改为先建 zone 再通过；非法 postal 格式/不存在 zone 拒绝；
- zone 成员重叠拒绝；跨 zone 不重复解析；lane 不同有效期允许、重叠拒绝、过期线路不命中；
- 解析 helper 覆盖 7 级优先级与 tie-break 固定向量；不产生 N+1 以外多余查询（单次 helper 调用）。

---

### MD-T5 运价主数据补齐与最小取价适配器（P1）

**目标**：把 `spec-transport-foundation-p1` 标注 P1/P2 的 G1/G2/G4 落地到可比对、可测试的口径。

**设计**
1. 最低收费：`meta/seeds/pricing.yaml` 增加 `RT_MIN_FREIGHT` 一条（`rate_class='freight'`，`calc_type='fixed'`，`calc_procedure='transport_amount'`，`mandatory=false`，`statistical=false`，`lookup_sequence='LK_TRANSPORT'`，`status='active'`）；新增迁移 `v617__tm_pricing_masterdata_seeds.py` 幂等播种（verify/rollback，结构复用 T1 模式）。
2. 有效期与重叠：
   - 不新增 `rate_tables` 有效期列（遵守既有 G1 决定），以 `rate_records.valid_from/valid_to` 聚合为协议有效期；
   - `get_rate_table_effective_range(ds, rate_table_id) -> (min_from, max_to)`（空表返回 `(None, None)`）；
   - 写入服务/守卫 `rate_record_no_period_overlap`：同一 `rate_table_id` + 同 `rate_type_id` + 同 `lookup_keys`（规范化 JSON/排序后）且有效期 `[from,to)` 重叠 → 拒绝，错误码 `RATE_RECORD_PERIOD_OVERLAP`；需要覆盖 create/update，并在 `rate_record` 服务写路径统一调用（先查再插，冲突抛稳定错误）。
3. 承运商与 party 一致性：调用 MD-T3 `validate_rate_carrier_party_consistency`；写入/取价时 `rate_tables.party_id` 与 `slot_keys.carrier_id` 必须一致。
4. `TransportPricingService`（`meta/services/transport_pricing_service.py`）：
   - 只做**运输上下文 → 既有定价引擎入参**的映射与最低收费处理，**不复写**定价计算：构造 `slot_keys`（carrier_id、lane_id、service_id、transport_mode_id、shipment_date、currency、org_id 等），调用既有定价取价/计算入口（实施时以 `meta/services/pricing_service.py` 现有公开 API 为准，不直接抄计算逻辑）；
   - 输入校验：缺 carrier/lane/service/mode 或日期非法拒绝；参数 `TM_RATE_MISSING`/`TM_RATE_SEQUENCE_INVALID` 沿用；
   - 最低收费：先算基础运费行集（`RT_FREIGHT` + 已配置附加费），若存在命中 `RT_MIN_FREIGHT` 记录且基础运费 < `min_amount`，追加一条 `rate_type=RT_MIN_FREIGHT`、金额为差额的调整行（标注 `kind='min_charge_adjustment'`）；不重复计固定费；输出明细可追溯；
   - 返回结构：`{carrier_id, currency, lines: [{rate_type, rate_record_id, amount, ...}], total, min_charge_applied, slot_keys}`。
5. `delivery_restrictions.service_code` 一致性：给 `delivery_restriction.yaml` 增加 relation `delivery_restriction_to_service`（`target: transport_service`、`source_field: service_code`、`target_field: code`），并在 `guards` 声明通用 `relation_target_exists`（`params.relation_id: delivery_restriction_to_service`）；错误走 GUARD_VIOLATION + field `service_code`。

**验收/测试**
- 种子 RT_MIN_FREIGHT 存在且不重复；旧 `test_transport_p1`/`test_pricing*` 回归；
- 重叠区间：同键同类型 `[2026-01-01,2026-07-01)` + `[2026-06-01,2026-12-31)` 拒绝并返回 `RATE_RECORD_PERIOD_OVERLAP`；相邻 `[..,07-01)` 与 `[07-01,..)` 允许；不同键/不同类型允许；
- 适配器：给定 tables/records + lane/service/carrier 上下文，返回 base + fuel + min adjustment；基础运费高于 min 不追加；缺费率返回 `TM_RATE_MISSING`；party/carrier 不一致拒绝；
- `delivery_restrictions.service_code` 不存在时创建被守卫拒绝（关系 target_field=code，不生成 DDL FK，仅运行时守卫）。

---

### MD-T6 设备组主数据与资源关联（P2，头部对标重点）

**目标**：对标 OTM Equipment Group / SAP Equipment / Transporeon 设备指数，建立独立设备组主数据，供规划筛选、费率键与装载约束复用。

**设计**
- 新对象 `transport_equipment_group`（表 `transport_equipment_groups`）：
  - `code`（唯一）、`name`、`transport_mode_id`（nullable relation → `transport_mode`）、`status`（`active|inactive`）、
  - 容量：`max_weight`、`max_volume`、`usable_length`、`usable_width`、`usable_height`（numeric nullable，正数校验）、UoM 字段遵循 `items` 既有 UoM 引用模式（`weight_uom_id`/`volume_uom_id`/`length_uom_id` 按仓库既有 `uom` 主数据引用方式复用，不硬编码 kg/m³）；
  - 温控：`temperature_controlled`（boolean default false）、`temperature_min`、`temperature_max`（numeric nullable，摄氏度；校验 `temperature_controlled=true` 时 at least one 区间与 min<=max；温度要求语义引用 `storage_conditions.temp_min/temp_max` 口径，不重造温区表）；
  - `description`、audit_aspect；删除 restrict。
- 守卫：`transport_equipment_group_values_valid`（容量>0；`temperature_min <= temperature_max`；启用温控时区间或控制类型非空）。
- `resource` 增加可空 `transport_equipment_group_id`（relation → `transport_equipment_group`），自有车辆/挂车资源可归属设备组；不修改 `resource_capacity` 既有语义。
- 加载/读取 helper：`get_equipment_group(ds, id_or_code)`（MD-T9 服务统一提供）。
- 迁移 `v618__transport_equipment_groups.py`：建表 + `resources` 加列 + 索引（按既有 `_migration_schema` 能力）。

**验收/测试**
- schema/守卫测试：负容量拒绝、温控区间反转拒绝、缺温控值拒绝、合法通过；
- 生成 DDL 存在 `transport_equipment_groups` 与 `resources.transport_equipment_group_id` FK（新库）；
- 资源挂设备组后读取 helper 返回完整容量/温控；旧 `resource` 功能回归不回归。

---

### MD-T7 承运商资质/合规主数据（P2）

**目标**：落实规则模型 §7-3 预留的 `carrier_qualification` 子表与 `TM_CARRIER_NOT_ELIGIBLE` 前置数据。

**设计**
- 新对象 `carrier_qualification`（表 `carrier_qualifications`），按 `spec-tm-rule-model` P3 字段最小集：
  - `carrier_id`（required，relation → `carrier`，N:1）
  - `qualification_type`（required；枚举 `insurance|business_license|hazmat|iso|gdp|other`，新增类型走枚举扩展，不硬编码分支）
  - `cert_no`（string，nullable 视类型）
  - `valid_from` / `valid_to`（date/datetime，nullable，`valid_from <= valid_to` 守卫 `carrier_qualification_period_valid`）
  - `status`（枚举 `active|suspended|revoked`，默认 active）
  - `description`、audit_aspect；删除 restrict。
- 唯一/防重：同一 carrier + qualification_type + cert_no（非空）唯一索引（unaccent 不需要，按原值）；guard `carrier_qualification_no_duplicate_active`（同 carrier+type 多条 active 允许仅当业务允许？按头部实践允许保险多份不同 cert_no，因此唯一键限定 cert_no，不限制同类型多条有效期不重叠；如加不重叠规则则同 `(carrier, type, cert_no)` 有效期不重叠）。
- 读取 helper（`transport_masterdata_service`）：`get_carrier_eligibility(ds, carrier_id, on_date, required_types=None) -> {eligible, missing_types, expired_items, suspended_items}`；`on_date` 落在 `[valid_from, valid_to]` 且 status=active；过期/暂停/缺失全部列出；供规则执行 `TM_CARRIER_NOT_ELIGIBLE` 使用（不直接改规则引擎）。
- 迁移 `v619__carrier_qualifications.py` 建表 + 索引。

**验收/测试**
- schema/守卫：非法枚举拒绝、`valid_from>valid_to` 拒绝、无 carrier 拒绝、重复 cert_no 拒绝；
- eligibility：有效期内且 active → eligible；过期/未生效/暂停/缺失分别命中列表；`required_types` 多类型校验；边界日 `valid_to` 当天有效（含端点口径写明）。

---

### MD-T8 元数据引用关系补齐（P2）

**目标**：补齐预约/交接/结算/OMS 限制等对象缺失的 `relations` 声明，让 FK、值帮助、审计与通用守卫统一由元数据驱动。

**设计**
- `transport_appointments` 增 relations：`transport_appointment_to_org`（`org_id → org`）、`transport_appointment_to_dock_resource`（`dock_resource_id → resource`）。
- `transport_handovers` 增 relations：`transport_handover_to_org`、`transport_handover_to_dock_resource`、`transport_handover_to_carrier_party`（`actual_carrier_party_id → party`）、`transport_handover_to_vehicle_resource`（`vehicle_resource_id → resource`）、`transport_handover_to_driver_resource`（`driver_resource_id → resource`）；`actual_carrier_id` relation 由 MD-T3 增加。
- `freight_orders` 增 `freight_order_to_carrier_party`（`carrier_party_id → party`）；`freight_order_to_carrier` 由 MD-T3 增加。
- 通用守卫 `relation_target_exists`（WM followup 已实现）复用为上述 id 型 relation 的消费守卫：在对应 YAML `guards` 中按需声明（`crud_create/crud_update`，`params.relation_id`），空值放行；表缺失的旧库 fail-open；`delivery_restriction.service_code` 的 code 型 relation 见 MD-T5。
- 对已有非法/悬空数据的兼容：守卫仅拦截新写入/更新；迁移不强制清脏数据，health 报告列出悬空计数。
- 无需新增迁移（relations/guards 为元数据；新库 `sync_schema --generate` 生成 FK；旧库依赖运行时守卫）。

**验收/测试**
- schema 声明断言：上述 relations/guard 存在；`sync_schema` 生成 DDL 含对应 FK（新库）；
- 守卫测试：不存在 resource/party/org 时拒绝且字段正确；空值放行；表缺失旧库放行（no-op 契约）；
- 旧有 `test_transport_p1.py`/C1-C6 测试回归。

---

### MD-T9 主数据读取服务、状态过滤与规则口径统一（P2）

**目标**：所有 TM 主数据读取收口到单一 service，避免各服务自己拼 SQL/判状态；固定 rule 维度决策。

**设计**
- 新增 `meta/services/transport_masterdata_service.py`（模块名匹配 `^transport` 分层模式，不加 baseline）：
  - `get_active_mode(ds, mode_id|code)`
  - `resolve_carrier(ds, carrier_id=None, party_id=None, carrier_name=None, require_active=True)`（名称仅兼容旧输入，必须唯一命中 active carrier，否则返回 None / 抛错由调用方决定）
  - `resolve_service(ds, service_id|code, require_active=True)`
  - `resolve_lane(...)`（MD-T4）
  - `get_equipment_group(...)`（MD-T6）
  - `get_carrier_eligibility(...)`（MD-T7）
  - 所有读取按 `status='active'` 过滤；`transport_modes` 额外要求 `carrier_transport_modes` 支持检查 helper `assert_carrier_supports_mode(ds, carrier_id, mode_id)`（复用已有 guard 规则，SQL 一份）。
- 规则参数口径：明确 **`carrier_id`/`lane_id` 暂不进入 `control_parameter_value` 维度**（维持 `transport_dims` 全局读）；在 `spec-tm-rule-model` §11 追加“TM 主数据 followup 结论：维度扩展延后，carrier 资质/配额规则通过 `get_carrier_eligibility` + sourcing 规则读取器实现”。新增测试断言 `transport_dims` 不支持的维度列表包含 `carrier_id/lane_id`，防止静默写入。
- SQL 租户护栏：service 内所有 raw SQL 走 `tenant_scoped_query/execute` 或护栏可识别 wrapper；新文件 tenant guard 计数为 0（`tenant_paths_all` 门禁）。

**验收/测试**
- 单测覆盖 active/inactive 拒绝、唯一名称解析、mode 支持校验、eligibility 组合；
- 新 service 的 tenant guard 扫描 0 违规；`test_tm_masterdata_followup.py` 通过；
- `transport_dims` 维度断言通过。

---

### MD-T10 治理门禁、lint 与迁移运行手册（P2，验收门禁）

**目标**：防止主数据口径回退；让 MD-T1～T9 可回归、可上线。

**设计**
- 新增 `meta/tools/tm_masterdata_lint.py`（仿 `meta/tools/wms_masterdata_lint.py`，`run_lint(root)` + CLI）：
  1. `carrier_name` 不得作为 transport master/capability/settlement 的业务键或唯一键（`business_key`、唯一索引、guard 判重中不能只依赖 name；允许作为快照字段）；
  2. transport 主数据表中以 `_id` 结尾的引用字段必须有 `relations` 声明（白名单：多态 `doc_ref_id` / 无 FK 的历史审计列显式登记在 lint 白名单并注明原因）；
  3. `generated_schema.sql` 不得出现计划名 `freight_order_stops`/`freight_order_lines` 之外的新增 `freight_order_*` 计划表；计划对象必须 `transport_freight_*`（MD-T2）；
  4. `delivery_restrictions.service_code` 必须保留 relation + `relation_target_exists` guard；
  5. `transport_modes` seed 清单必须与 `transport_mode.yaml` 枚举一致（复用 loader 校验）。
- 新增 `meta/tools/tm_masterdata_health.py`（或 service 内 CLI）：输出移动后未回填计数（`carrier_capability.carrier_id IS NULL`、`freight_orders.carrier_id IS NULL`、`transport_handovers.actual_carrier_id IS NULL`、`delivery_restrictions` 引用不存在的 service_code 数量等），返回非 0 仅当配置显式 `--strict`。
- 测试：`meta/tests/test_tm_masterdata_followup.py` 覆盖 MD-T1/T3/T4/T5/T6/T7/T8/T9/T10；更新 `meta/tests/test_transport_p1.py` 中 zone/postal 用例；新增 lint 的合法/违规夹具测试。
- 运行手册（dev/生产发布顺序）：
  1. `python -m meta.tools.sync_schema --generate` 与 `--generate --source postgresql`，检查 `generated_schema.sql`/`generated_schema_pg.sql` 包含新表/列/FK；
  2. 按版本顺序执行 v614 → v619（均幂等 + verify），再跑 `tm_masterdata_health --json`；
  3. `declaration_gate` / `schema_lint` / `wms_masterdata_lint` / `tm_masterdata_lint` / `gen_tenant_tables --check` / `gen_uid_type_codes --check` / `message_catalog --check`；
  4. 测试：`python D:/filework/test.py --root <worktree> --file meta/tests/test_tm_masterdata_followup.py,meta/tests/test_transport_p1.py,...`（禁 pytest，L1）；业务回归覆盖 `transport_*`、`pricing`、`oms`、`freight_order`（结算）、`delivery_restriction`；
  5. 观测：未回填 carrier 名称数量、悬空引用数量、RT_MIN_FREIGHT 是否仅一条 active；不达标不阻断读，但阻断新写（守卫）。
- 旧 spec 校准清单（实施时同步修改头部区块，不重写历史正文）：
  - `spec-transport-foundation-p1`：§2.11 seed 落点改为 `tm_masterdata.yaml`；§2.5/2.6 zone/postal P2 标记为“由 MD-T4 完成”；§2.13 `freight_order` 命名引用 MD-T2。
  - `spec-transport-freight-order-impl`：对象/表名按 MD-T2 全量更名；scope 不变。
  - `spec-tm-rule-model`：§7 表 3 的“item 无危险品/温控字段”更正为已有 `dangerous_goods` + `items.storage_condition_id`；§7-3 `carrier_qualification` 标注由 MD-T7 落地；§11 维度决策写入 MD-T9 结论。
  - `spec-oms-supply-chain-unified-architecture-2026-12-06`：`carrier_capability` 业务键/字段说明按 MD-T3 增补 `carrier_id`。
- 不修改 `layering_baseline.json`；新模块命名满足分层/领域模式。

**验收**
- lint 正常仓库 `[]`；违规夹具（carrier_name 唯一键、缺 relation、错表名、丢 guard）返回非空；
- `tm_masterdata_health` 对样例库返回未回填/悬空计数；
- 全部测试与元数据门禁通过，工作树干净提交。

---

## 3. 实施顺序与依赖

```
MD-T1 (seed) ─┬─> MD-T5 (pricing seed/adapter，依赖 T3 一致性 helper)
MD-T2 (命名) ─┤
MD-T3 (carrier_id 收敛) ─┬─> MD-T8 (relations/guards)
                          ├─> MD-T9 (读取服务/eligibility 依赖 T7)
MD-T4 (zone/lane) ────────┘
MD-T6 (equipment group) ──> MD-T9
MD-T7 (qualification) ───> MD-T9
MD-T10 (lint/health/runbook) 最后收口
```

建议交付切片：
- **切片 A（P0）**：MD-T1 + MD-T2（可立即解除空表与命名冲突）；
- **切片 B（P1）**：MD-T3 + MD-T4 + MD-T5（引用/区域线路/运价主数据）；
- **切片 C（P2）**：MD-T6 + MD-T7 + MD-T8 + MD-T9 + MD-T10。

## 4. 全局测试与验收矩阵

| 验收项 | 测试/命令 |
|---|---|
| 种子清单/Schema 对齐 | `test_tm_masterdata_followup.py` + `tm_masterdata_lint` |
| 迁移幂等/verify/rollback/PG 入口 | `test_migration_idempotency_matrix.py` + 新迁移单测 |
| 守卫/字段/关系声明 | `test_transport_p1.py`（更新）+ `declaration_gate` + `schema_lint` |
| 生成产物 | `sync_schema --generate`（SQLite/PG）+ `gen_tenant_tables --check` + `gen_uid_type_codes --check` |
| 租户护栏 | `test_tenant_paths_all.py` 新文件 0 违规（不改 baseline） |
| 租户/分层契约 | `test_layering_contract.py` |
| 定价/结算/OMS 回归 | `test_transport_p1`、`test_*pricing*`、`test_*freight_order*`、`test_*delivery_restriction*` |
| 测试门禁 | `python scripts/lint_tests.py --changed --fail-on medium` |
