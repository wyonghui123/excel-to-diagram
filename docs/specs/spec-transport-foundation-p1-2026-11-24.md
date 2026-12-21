# 运输域基础主数据 P1 实施规格（承运商 / 方式 / 线路时效 / 运价）

> 版本 v1.1 · 2026-11-24 · 状态：待评审（未改代码、未动 schema、未提交）
> 上游依据：[Oracle Fusion TMS 研究 §6](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-tms-2026-11-24.md)（AS-T02/T04/T07）、[SAP TM 研究 §6](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-tm-2026-11-24.md)（AS-S01～AS-S12）、[主数据规格 §4.10](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-impl-2026-11-23.md)（C1 裁决）。
> 外部确认：[头部 TMS 产品对照](file:///d:/filework/excel-to-diagram/docs/specs/research-tms-leaders-p1-2026-11-24.md)（Manhattan / Blue Yonder / Descartes / Alpega / Transporeon / E2open），v1.1 已采纳其 R1–R5。

---

## 0. 范围与关键裁决

**P1 目标**：让「查得到承运商 → 配得出线路与时效 → 报得出价 → 选得出承运商」跑通。只做主数据，**不做**计划优化、招标、结算、运费稽核。

**P1 交付**：6 张新表 + 2 处既有对象扩展（`rate_tables.party_id`、`locations` 4 字段）。

| # | 对象 | 表 | 类别 |
|---|---|---|---|
| 1 | 承运商 | `carriers` | 主数据 |
| 2 | 承运商外部编码 | `carrier_external_codes` | 从属（1:N） |
| 3 | 承运商运输方式 | `carrier_transport_modes` | 从属（M:N） |
| 4 | 运输方式 | `transport_modes` | 配置 |
| 5 | 时效服务 | `transport_services` | 主数据 |
| 6 | 运输线路 | `transport_lanes` | 主数据 |
| 7 | 运价三件套 | 复用 `rate_types` / `rate_tables` / `rate_records` | 复用（`rate_tables` 加 `party_id`） |
| 8 | 库位地理位 | `locations` +4 字段 | 扩展 |

**十条裁决**（带 ★ 的为 v1.1 外部研究后新增/调整，D10 为执行期强制修正）

- **D1 承运商 = 身份 + 档案**：`carrier.party_id` 1:1 指向 `party`（身份、地址、开票信息留在 party），承运商只存 `code` / 默认币种 / 时区 / 网络引用 / 状态。与 E2open、Descartes 等独立 Carrier 对象一致；与 OTM「SP=Location」、SAP「BP+角色」各有取舍。
- ★ **D1b 外部编码不做单列**：SCAC / DOT# / EDI 编码进 `carrier_external_codes`，同一承运商可多编码。SCAC 不能当业务主键（无编码或多编码的场景真实存在）。
- **D2 时效做成轻服务，不挂承运商**：`transport_service(code, transit_days, cutoff_time, calendar_id)`，可绑定承运商，也可做通用档；`transport_lane.service_id` 可空。不做 OTM 式算法引擎。
- **D3 运价复用条件技术，两层表达**：协议头 = `rate_tables(type='agreement', party_id=承运商)`；价目行 = `rate_records(keys={carrier_id,lane_id}, rate_type_id=费用类型, scale=阶梯)`。P1 只做买付侧；附加费通过 `rate_class='discount_surcharge'` 的 `rate_type` 表达，指数联动放 P2。
- ★ **D4 线路端点是「层级 + 编码」**：`from_level/from_code` + `to_level/to_code`，层级七类 `location / postal3 / postal5 / city / state / country / zone`。不再硬绑 `location` 外键——否则「华东→华南」「200→310」这类区域价无法表达。`location` 层级由守卫校验编码存在；postal/zone 字典放 P2。
- **D5 地理位补在 location 上**：`latitude` / `longitude` / `geo_precision` / `time_zone`，**经纬度可空**（距离可由外部引擎算）；国家与邮编复用 `address`，不重复建字段。
- **D6 复用通用对象**：`party` / `address` / `calendar` / `currency` / `uom` / `region` / `location` / `resource` / `handling_unit` 不复制、不改语义。
- **D7 方式与设备分离**：P1 只建 `transport_modes`；车型/容量走 P2 的 `transport_equipment_groups`。**不复用 `container_type`**。
- **D8 不动 shipment**：现有 `shipment` 是交货单，承运商仍是文本；P2 再改 `carrier_id` FK 并保留文本快照。
- ★ **D9 作业层只复用、不改写**：装运单元 = `handling_unit`，装/卸点 = `location`，待运区 = `work_area(area_type='staging')`，月台门 = `resource(resource_kind='facility', resource_role='dock_door')`；运输域不新建位置、载具、任务对象。接口细则见 §3。
- ★ **D10 运价复用定价引擎（执行期修正）**：库里已有条件技术家族 `rate_types` / `rate_tables` / `rate_records` / `factor_catalogs` / `key_schemas` / `lookup_sequences` / `pricing_determinations`，且已被采购取价（`purchase_pricing_service`）复用。运输运价**直接复用**：费用类型 = `rate_type(rate_class='freight'|'discount_surcharge')`，协议头 = `rate_table(type='agreement', party_id=承运商)`，价目行 = `rate_record(keys={carrier_id,lane_id}, scale=阶梯)`。仅给 `rate_tables` 加通用 `party_id`；不建任何 `transport_*` 运价表。原「分表」方案已撤回，详见 §2.7–2.9。

**非目标**：设备组/车型容量、承运商服务区域、招标与 spot bid、运费匹配与结算、计划优化、预约与月台排程、共享费率库多合同复用、在线招标工作流。

---

## 1. 对象关系

```
party(身份) 1──1 carriers ──1:N── carrier_external_codes（SCAC/DOT/EDI）
                 │
                 ├──N:M── transport_modes
                 └──1:N── transport_services ──N:1 transport_modes
                              │
                        transport_lanes（层级+编码端点）──N:1 transport_modes
                              │
                 carriers 1──N rate_tables(type=agreement, party_id) ──1:N── rate_records(keys: carrier_id, lane_id)
                                                                              │
                                                              rate_type / currency
```

- 一条 lane 可被多个协议的 rate_record 引用（不同承运商、不同合同共用线路）。
- 承运商能跑哪些方式由 `carrier_transport_modes` 声明；service 与运价协议必须落在已声明的方式内。
- 费用类型是 `rate_type` 配置，`rate_record` 只引用，不复制名称与单位。

---

## 2. 对象定义

### 2.1 `carrier` / `carriers`（主数据）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int | 是 | 主键 |
| `party_id` | int | 是 | FK `parties`，1:1；party 必须是 organization |
| `code` | string(30) | 是 | 承运商编码，全局唯一 |
| `name` | string(60) | 否 | 展示名；空 = 读时取 `party.name`（读时默认口径） |
| `default_currency_id` | int | 否 | FK `currencies`；**仅作新建协议的表单默认值**，计价币种一律以 `rate_table.currency` 为准 |
| `time_zone` | string(40) | 否 | IANA 名称，承运商运营时区（E2open 同口径） |
| `network_ref` | string(60) | 否 | 外部网络/门户标识，供未来接入承运商网络 |
| `status` | enum | 是 | active / inactive |
| `description` | string(255) | 否 | — |
| 审计 5 字段 | — | — | created_at / updated_at / created_by / updated_by / version |

- 唯一：`uq_carrier_party(party_id)`、`uq_carrier_code(code)`。
- 索引：`idx_carriers_status(status)`、`idx_carriers_network(network_ref)`。
- UI：list `code / name / default_currency_id / status`；form 三段「基本信息 / 联系方式 / 业务配置」；detail 四 tab「基本信息 / 外部编码 / 运输方式 / 运价协议」。
- 权限：`carrier:create|update|delete`。

### 2.2 `carrier_external_code` / `carrier_external_codes`（从属 1:N）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int | 是 | 主键 |
| `carrier_id` | int | 是 | FK `carriers`，级联删除 |
| `code_type` | enum | 是 | scac / dot / edi / other |
| `code_value` | string(30) | 是 | 编码值；`scac` 非空时全局唯一 |
| `is_primary` | boolean | 是 | 默认 false；同一承运商同类型最多一个主编码 |
| 审计 2 字段 | — | — | created_at / updated_at |

- 唯一：`uq_carrier_external_code(carrier_id, code_type, code_value)`。
- SCAC 全局唯一由守卫 `carrier_scac_unique` 保证——schema 生成器不支持部分索引（无 `where` 语法），不落"仅 scac"的索引。
- UI：`skip_auto_menu: true`，承运商 detail 的「外部编码」tab。
- 无独立权限码，随载体。

### 2.3 `carrier_transport_mode` / `carrier_transport_modes`（从属 M:N）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int | 是 | 主键 |
| `carrier_id` | int | 是 | FK `carriers`，级联删除 |
| `transport_mode_id` | int | 是 | FK `transport_modes`，restrict |
| 审计 2 字段 | — | — | created_at / updated_at |

- 唯一 `uq_carrier_transport_mode(carrier_id, transport_mode_id)`；索引 `idx_ctm_mode(transport_mode_id)`。
- UI：`skip_auto_menu: true`，挂在承运商 detail 的「运输方式」tab。

### 2.4 `transport_mode` / `transport_modes`（配置）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int | 是 | 主键 |
| `code` | string(20) | 是 | 全局唯一：TL / LTL / PARCEL / RAIL / AIR / OCEAN / DRAYAGE / INTERMODAL |
| `name` | string(60) | 是 | — |
| `mode_group` | enum | 是 | truck / rail / air / ocean / parcel / intermodal |
| `status` | enum | 是 | active / inactive |
| `sort_order` | int | 否 | 默认 100 |
| `description` | string(255) | 否 | — |

- 唯一 `uq_transport_mode_code(code)`；索引 `idx_transport_modes_group(mode_group, status)`。
- 权限：`transport_mode:create|update|delete`。

### 2.5 `transport_service` / `transport_services`（主数据）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int | 是 | 主键 |
| `code` | string(30) | 是 | 全局唯一：STD / EXP / NEXT_DAY |
| `name` | string(60) | 是 | 展示名，可含服务等级语义 |
| `transport_mode_id` | int | 是 | FK `transport_modes`，restrict |
| `carrier_id` | int | 否 | FK `carriers`；空 = 通用档 |
| `transit_days` | int | 是 | ≥ 0 |
| `transit_hours` | int | 否 | 0–23 |
| `cutoff_time` | string(5) | 否 | `HH:MM` |
| `calendar_id` | int | 否 | FK `calendars` |
| `status` | enum | 是 | active / inactive |
| `description` | string(255) | 否 | — |

- 唯一 `uq_transport_service_code(code)`；索引 `idx_ts_mode(transport_mode_id)`、`idx_ts_carrier(carrier_id)`。
- 守卫：承运商非空时，必须已声明该运输方式；时效数值合法。
- 权限：`transport_service:create|update|delete`。

### 2.6 `transport_lane` / `transport_lanes`（主数据）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | int | 是 | 主键 |
| `code` | string(30) | 否 | 可读编码；非空唯一 |
| `from_level` | enum | 是 | location / postal3 / postal5 / city / state / country / zone |
| `from_code` | string(40) | 是 | 层级编码：location→库位编码；city/state/country→区域编码；postal/zone→编码 |
| `to_level` | enum | 是 | 同上 |
| `to_code` | string(40) | 是 | 同上 |
| `transport_mode_id` | int | 是 | FK `transport_modes`，restrict |
| `distance_km` | numeric(10,1) | 否 | ≥ 0；空 = 由外部距离源计算 |
| `distance_source` | enum | 否 | lookup / estimate / external / manual；有距离时必填 |
| `service_id` | int | 否 | FK `transport_services` |
| `status` | enum | 是 | active / inactive |
| `description` | string(255) | 否 | — |

- 唯一：`code`（非空唯一）；端点唯一由守卫 `transport_lane_no_duplicate` 保证。
- 索引：`idx_lane_from(from_level, from_code)`、`idx_lane_to(to_level, to_code)`、`idx_lane_mode(transport_mode_id)`。
- 守卫：端点编码非空且起止不相同；`level=location` 时编码必须在 `locations.code` 存在；`level=city/state/country` 时必须在 `regions.code` 存在（postal/zone 的字典校验 P2 开启）；service 方式一致；同端点 + 同方式不重复。
  > **2026-12-18 TM 主数据 followup 校准（MD-T4）**：`postal3/postal5` 格式校验与 `zone` 编码存在性校验已由 MD-T4 补齐（`transport_zones/transport_zone_members` + `_check_endpoint_code`）；同端点重复判定按有效期闭区间重叠收紧。
- **距离唯一口径**：`distance_source='external'` 时 `distance_km` 必须为空，P1 不缓存外部距离计算结果；`lookup/estimate/manual` 才允许落值。
- 权限：`transport_lane:create|update|delete`。

### 2.7 运价三件套：复用定价引擎（不新建表）

**结论（D10）**：运输采购运价不建新表，复用 pricing 条件技术。原计划的 `charge_types` / `rate_offerings` / `rate_records` 与既有 `rate_types` / `rate_tables` / `rate_records` 撞名，且该引擎已被采购取价复用（`purchase_pricing_service`），分表会造成同一概念两套结构。

| 运输概念 | 复用载体 | 关键字段 |
|---|---|---|
| 费用类型（FREIGHT/FUEL/…） | `rate_types` | `rate_class ∈ {freight, discount_surcharge}`、`calc_type`、`rate_source=rate_record`、`lookup_sequence=LK_TRANSPORT` |
| 运价协议头（承运商 × 币种） | `rate_tables` | `type='agreement'`、`party_id=承运商`、`currency`、`status ∈ {draft, approved}` |
| 线路价目行 | `rate_records` | `keys={carrier_id, lane_id}`、`rate_type_id`、`rate/value`、`scale` 阶梯、`valid_from/to`、`priority`、`status` |
| 承运商 / 线路维度 | `factor_catalogs` + `key_schemas` | 因子 `carrier_id`、`lane_id`；`KS_TRANSPORT` |
| 查找序列 | `lookup_sequences` | `LK_TRANSPORT` |

已落地的引擎侧改动：

- `rate_tables.party_id`（通用「协议对方」，可空，真外键 → `party`），索引 `idx_rate_table_party`。
- 种子 `meta/seeds/pricing.yaml` 新增 2 个因子、`KS_TRANSPORT`、`LK_TRANSPORT`、5 个运费类 `rate_type`。
- 运输方式不重复落库：由 `rate_records.keys.lane_id → transport_lanes.transport_mode_id` 派生。

未关闭项（P2 前必须处理）：

- **G1 协议有效期**：`rate_tables` 无 `valid_from/valid_to`；协议有效期 = 其记录区间的聚合（`MIN(valid_from)` / `MAX(valid_to)`），不加第二事实源。若业务要求协议头独立有效期，再按通用列提案。
- **G2 最低收费**：`calc_procedure_executor` 无 `max(computed, min)` 算子；P1 只存档（用独立 `RT_MIN_FREIGHT` 记录 + `priority` 表达），P2 新增 `floor` 算子后再计算。
- **G3 阶梯单位**：阶梯走 `rate_unit` + `rate_qty` + `scale`，单位取 `uoms`，不再有 `default_uom_id` 文案。
- **G4 取价适配器**：P1 不建；P2 新增 `TransportPricingService`（照 `purchase_pricing_service` 模式），从 shipment / lane 上下文填 `slot_keys`。
  > **2026-12-18 TM 主数据 followup 校准（MD-T5）**：G1 由 `transport_pricing_service.get_rate_table_effective_range`（有效期聚合 helper）落地；G2 校准为 `RT_MIN_FREIGHT` 记录 + `TransportPricingService` 比对（不扩 `calc_procedure_step` 算子）；G4 由 `TransportPricingService` 落地。
- **G5 三方匹配**：线路端点仍是 `transport_lanes` 的层级 + 编码，不参与取价键；取价只用归一后的 `lane_id`。

### 2.8 `rate_tables` 扩展：party_id

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `party_id` | int | 否 | 协议对方 party（销售=客户 / 采购=供应商 / 运输=承运商）；空 = 内部通用 |

- 真外键 `rate_table_to_party`；索引 `idx_rate_table_party`。
- 不新增运输专用列：承运商、运输方式、线路都不进 `rate_tables`。

### 2.9 运价记录：由 `rate_records` 承载

- 键：`key_schema_id = KS_TRANSPORT`，`keys = {"carrier_id": …, "lane_id": …}`。
- 费用类型：`rate_type_id` 指向 `RT_FREIGHT / RT_FUEL / RT_WAITING / RT_LIFTING / RT_ACCESSORIAL`。
- 阶梯：`scale [{from,to,rate}]` + `scale_semantic`（整单取档 / 逐档累进），`scale_divisor` 支持区间归集。
- 有效期：记录级 `valid_from/valid_to`；同键同类型不重叠由写入服务保证（P2 适配器 / 守卫）。
- 精度：`rate` / `value` 为 float（REAL）；P2 如需定点金额再引入定点类型。
- 归属：`rate_records` 是 C 类运行数据，**不播种**（种子口径明确禁止声明 rate_record）。

### 2.10 `location` 扩展（4 字段）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `latitude` | numeric(9,6) | 否 | −90～90 |
| `longitude` | numeric(9,6) | 否 | −180～180 |
| `geo_precision` | enum | 否 | rooftop / street / postal / city / region；有经纬度时必填 |
| `time_zone` | string(40) | 否 | IANA 名称 |

- 国家 / 邮编不在 location 上重复建字段，统一走 `address`。
- 守卫 `location_geo_consistency`：经纬度成对、范围合法、`geo_precision` 与坐标联动。

### 2.11 共同规则（所有 P1 表适用）

| 规则 | 内容 |
|---|---|
| 归属与隔离 | 9 张表均**不设 `org_id`**，与 `uoms` / `currencies` 同为全局主数据；未来若需组织隔离，统一加列，不在个别表试点 |
| 删除语义 | 被引用主数据（carrier / transport_mode / transport_service / transport_lane）用 `restrict`；从属表（carrier_external_codes / carrier_transport_modes）用 `cascade`；运价复用 `rate_tables`，沿用引擎既有删除策略 |
| 状态与时间 | `status` 只表达流程（draft/active/inactive）；时间有效性只由 `valid_from/valid_to` 表达；`expired` 一律读时派生 |
| 配置种子 | `transport_modes` 与运费类 `rate_type` 的初始值走 `meta/seeds/pricing.yaml` 迁移种子，不写成代码枚举；业务新增只加数据<br>**2026-12-18 TM 主数据 followup 校准（MD-T1）**：`transport_modes` 初始值改由 `meta/seeds/tm_masterdata.yaml` + 迁移 `v649__tm_masterdata_seeds` 播种；`pricing.yaml` 仅保留 `rate_type`/`factor_catalog`/`key_schema`/`lookup_sequence` |
| 展示名 | `carrier.name` 是可选业务简称，读取用 `COALESCE(carrier.name, party.name)`；party 改名立即反映到未覆盖的展示 |
| 审计 | 全部 `aspects: [audit_aspect]`；从属表也保留 created_at / updated_at |

---

## 3. 与作业层主数据的接口（重点）

> 本节回答「运输主数据落下时，和 location / work_area / 工作中心 / HU / task 到底怎么接」。规则一律是**复用 + 单向引用**，运输域不反向改写作业层字段。

### 3.1 作业层对象在运输域中的角色

| 作业层对象 | 运输域角色 | 使用方式 | 禁止 |
|---|---|---|---|
| `location`（site/warehouse/zone/bin） | 取送货点、装/卸点、门的物理位置 | lane 端点用 `from_code = locations.code`（`code` 全局唯一，已确认） | 不新建 `transport_location`；不给库位加"是否取送点"布尔 |
| `work_area`（`staging` / `line_side` / `pick`） | 待运集货区、装车备货区 | 通过 `work_area_locations` 关联库位；装车任务按 area 派工 | 不用 work_area 代替 lane 端点 |
| `resource`（`facility`） | 月台门 | `resource_role='dock_door'`，`location_id` 指向暂存/月台区域 | 不新建 `dock_door` 主表；不在 TMS 侧复制门 |
| `resource`（`person` / `vehicle`） | **自有**司机与车辆 | 资质走 `resource_capability`，载重/体积走 `resource_capacity` | 不把外部承运商车辆建成 resource |
| `resource_group`（`work_center`） | 装车/卸货作业中心 | 与 `work_area` 通过 `work_area_resource_groups` 关联 | 不新建 work_center 表（C1 裁决） |
| `handling_unit` + `handling_unit_item` | Ship Unit（装载与计费单元） | 计费重量取 `gross_weight`，体积取 `volume`，单位取 `uom_id` | 不新建 `ship_unit` 表；不复制 HU 重量到运价行 |
| `container_type` | 托盘/箱型（包装层） | 与 HU 的 `hu_type` 同值域、由守卫校验 | 不用它表达车型/车厢 |
| `task` / `warehouse_task` | 装车、卸车、移库作业 | 只引用 `hu_id` / `from-to_location_id` / `work_area_id` | 任务不写运费、不写运价 |
| `calendar` / `calendar_shift` | 承运商取件窗、仓库作业时间 | 两套日历分别引用，见 §3.5 | 不合并成一张"运输日历" |

### 3.2 端点解析规则（`from_level='location'`）

1. **编码口径**：`from_code` / `to_code` 直接存 `locations.code`；`locations.code` 有全局唯一索引，无需再带 `warehouse_id`。
2. **允许的类型**：`site` / `warehouse` / `zone` / `bin` 均可作为端点；**不要求**是 bin（工厂大门、月台区、VAS 区都能取送）。
3. **状态校验**：端点库位必须 `status='active'`；停用库位不允许新建/修改 lane（守卫 `transport_lane_endpoint_code_exists`）。
4. **不做自动回退**：`location` 端点找不到时不自动降级到 `city`/`region`；请显式建对应层级的 lane。回退匹配放 P2 的 routing guide。
5. **`warehouse_role` 不参与匹配**：它只用于报价分组统计，不改变 lane 的命中规则。

### 3.3 月台与暂存（P1 只定接口，不做排程）

- **门的唯一表示**：`resource` + `resource_kind='facility'` + `resource_role='dock_door'`；`location_id` 指向门所属的暂存/月台区域（location 树保持纯空间语义）。
- **位置的唯一表达**：门在哪个位置只看 `resource.location_id`；`work_area_locations` 只表达"这个门所在区域属于哪个作业区"，**不得**作为门位置的第二来源。
- **门的产能**：用 `resource_capacity`（`capacity_category='facility_capacity'`，如"每小时可装车数"），不新建门产能表。
- **待运流**：`work_area(area_type='staging')` 集货 → 装车任务把 HU 从 staging 移到门所在位置 → `hu_transaction` 记位置变更。
- **时间窗归属**：`transport_service.calendar_id` 只表达**承运商取件窗**；仓库作业时间仍取 `location.calendar_id` / `work_area` 关联日历。两者冲突时以仓库日历为作业约束、以服务日历为承诺窗，不互相覆盖。
- **P2 契约**：`transport_appointment(carrier_id, dock_resource_id, window_start, window_end, freight_order_stop_id)` 直接引用门资源与停靠点，不再建门主数据。

### 3.4 HU 作为 Ship Unit

| 规则 | 说明 |
|---|---|
| 可装状态 | HU 必须处于在库/可装状态（以 `hu_status` 枚举为准），且 `location_id` 指向 staging 或门区 |
| 计费重量 | 优先 `handling_unit.gross_weight`；为空时回退 `handling_unit_item` 汇总或 `items` 主数据 |
| 计费体积 | 优先 `handling_unit.volume`；为空时按 item 体积 × 数量 |
| 单位 | 统一取 HU 的 `uom_id`，换算到 `rate_record.rate_unit` 后计价 |
| 位置一致性 | 装车任务完成后 HU 位置只能由 `hu_transaction` 改变；运价计算**只读** HU，不写 HU |
| 层级 | 嵌套 HU（pallet → carton）按 `root_hu_id` 汇总，费用只算根 HU，避免重复计费 |

### 3.5 日历分工

| 日历字段 | 语义 | 冲突处理 |
|---|---|---|
| `transport_service.calendar_id` | 承运商取件/送达窗口 | 作为承诺窗，不改变仓库可作业时间 |
| `locations.calendar_id` | 该库位/站点的作业时间 | 装车任务的实际可执行窗 |
| `resource_group.calendar_id` | 作业中心班次 | 人力/设备可用性 |

**规则**：报价与 ETA 用服务日历；任务排程用库位/工作中心日历；两者相交处由 P2 的 appointment 求交集，P1 不实现。

### 3.6 自有资源 vs 承运商资源

- **自有车队**：司机 = `resource(kind='person')` + `employee`；车辆 = `resource(kind='vehicle')` + `resource_capacity`（载重/体积）。内部承运也要建 `carrier` 档案（`party` 指向内部组织），否则运价与结算没有统一入口。
- **外部承运商**：只建 `party` + `carrier`，**不建** vehicle/person 资源；P2 的 `transport_equipment_groups` 只描述车型，不描述具体车辆。
- **判定口径**："自营/外协"唯一判据是 `carrier.party_id` 是否命中 `party_internal`（内部组织视图），不在 resource 上加 `is_external`，也不靠 `party_type` 猜测。

### 3.7 作业层不变量（测试必须覆盖）

| # | 不变量 |
|---|---|
| IV-1 | HU 的当前位置只由 `handling_unit.location_id` 表达，运输域不缓存位置 |
| IV-2 | lane 端点只引用 `locations.code` / `regions.code`，不引用 HU、不引用 task |
| IV-3 | 装车/卸车任务不携带运价字段；运价只在 `rate_records`（`KS_TRANSPORT` 键）维护 |
| IV-4 | 门只存在一份（resource），TMS 侧无 door 主数据 |
| IV-5 | 车型/容量不进 `container_type`；`container_type` 仍是托盘/箱型 |
| IV-6 | 服务日历与仓库日历互不覆盖，交叉只在 P2 appointment 求交 |
| IV-7 | 计费重量/体积只在计算时读取 HU/item，不落库到 `rate_record` |

## 4. 守卫清单（P1 新增 10 个）

| 守卫 | 作用对象 | 规则 | 失败字段 |
|---|---|---|---|
| `carrier_party_is_organization` | carrier | party 存在、`party_type='organization'`、未被其它 carrier 占用 | party_id |
| `carrier_external_code_primary` | carrier_external_code | 同承运商同类型最多一个 `is_primary=true` | is_primary |
| `carrier_scac_unique` | carrier_external_code | `code_type='scac'` 时 `code_value` 全局唯一 | code_value |
| `carrier_transport_mode_supported` | transport_service / transport_lane | 承运商已声明该方式（运价协议复用同一守卫声明点） | transport_mode_id |
| `transport_service_transit_valid` | transport_service | days ≥ 0；hours 0–23；cutoff 为 `HH:MM` | transit_days |
| `transport_lane_endpoints_valid` | transport_lane | 编码非空；起止不相同；层级在枚举内 | from_code |
| `transport_lane_endpoint_code_exists` | transport_lane | `location`→`locations.code` 且 `status='active'`；`city/state/country`→`regions.code` | from_code |
| `transport_lane_service_mode_matches` | transport_lane | service 非空时方式一致 | service_id |
| `transport_lane_no_duplicate` | transport_lane | 同端点（level+code）+ 同方式仅一条 | from_code |
| （运价复用） | rate_record | 不新增守卫：`rate_record` 是 C 类运行数据，写入约束由 P2 `TransportPricingService` 承担 | — |
| `location_geo_consistency` | location | 经纬度成对、范围合法、precision 联动 | latitude |

> 缺表 / 精简夹具统一 fail-open（与既有 `_load_one` 口径一致）。

---

## 5. 分阶段实施

### Stage A：承运商与方式

1. `transport_modes`（配置）
2. `carriers` + 守卫 `carrier_party_is_organization`
3. `carrier_external_codes` + 守卫 `carrier_external_code_primary`、`carrier_scac_unique`
4. `carrier_transport_modes`
5. 测试 `test_transport_carrier.py`

**验收**：0 schema 漂移；承运商可挂多编码且 SCAC 唯一；UI 三态与权限码齐全；租户分类重生成。

### Stage B：地理位 + 时效 + 线路

1. `locations` 加 4 字段 + `location_geo_consistency`
2. `transport_services` + `transport_service_transit_valid`、`carrier_transport_mode_supported`
3. `transport_lanes` + 4 个守卫
4. 测试 `test_transport_lane.py`

**验收**：区域价（city→city）与点对点价（location→location）都能建；重复线路被拒；location 编码不存在被拒。

### Stage C：运价（已按 D10 改为复用，完成）

1. 撤回独立三表（`transport_charge_types` / `transport_rate_offerings` / `transport_rate_records` 及 4 个守卫）。
2. `rate_tables` 增加 `party_id`（通用协议对方）+ 真外键 + 索引 `idx_rate_table_party`。
3. 种子 `meta/seeds/pricing.yaml`：2 因子（`carrier_id` / `lane_id`）、`KS_TRANSPORT`、`LK_TRANSPORT`、5 个运费类 `rate_type`。
4. 测试 `test_transport_pricing_reuse.py`（8/8）；`test_pricing_seed.py` 基线更新（20/20）；回归线路/承运商/租户/菜单/BO 分类/元数据（12+10+10+5+19+6 全绿）。
5. schema 0 漂移；租户分类重生成。

**部署待办**：种子相对共享 dev 库仍有 9 条新增声明（5 rate_type + 2 因子 + key_schema + lookup_sequence），发布时执行 `python -m meta.core.pricing_seed --emit-migration` 生成迁移，不在本地共享库直接 `--apply`。

**验收**：运价不再有独立表；协议头能绑定承运商；线路/承运商可作为取价键；阶梯、有效期、币种、优先级由引擎原生承载；P2 只需补 `TransportPricingService` 与最低收费算子。

### 统一验证命令

```powershell
python -m meta.tools.sync_schema --generate
python -m meta.tools.sync_schema --check --against snapshot
python tools/gen_tenant_tables.py
python d:\filework\test.py --file meta/tests/test_transport_carrier.py
python d:\filework\test.py --file meta/tests/test_transport_lane.py
python d:\filework\test.py --file meta/tests/test_transport_rate.py
```

**总体验收 AC**

| # | 验收项 |
|---|---|
| AC-1 | 9 张表 + location 4 字段全部由 YAML 生成，无手写迁移 |
| AC-2 | 0 schema 漂移；`tenant_tables_generated.py` 已重生成 |
| AC-3 | 14 个守卫全部注册，且有正反用例 |
| AC-4 | 6 个主数据对象有 UI 三态与权限码；3 个从属对象 `skip_auto_menu` |
| AC-5 | 未修改 `shipment` / 库存事务 / 计划逻辑 |
| AC-6 | 现有主数据回归全绿（租户分类、菜单、BO 分类、元数据一致性） |
| AC-7 | §3.7 的 7 条作业层不变量各有一条测试或 schema 断言（禁止新增位置/载具/门/车型对象） |

---

## 6. 外部产品对照（已回填）

| 议题 | OTM 26C | SAP TM | 其它头部（E2open / Descartes / Manhattan / BY / Alpega / Transporeon） | 本规格 |
|---|---|---|---|---|
| 承运商形态 | SP = 特殊 Location | BP + 角色 | 独立 Carrier 档案（E2open、Descartes、Manhattan、BY、Alpega 一致） | party 身份 + carrier 档案 + 多外部编码（采纳 R1） |
| 时效归属 | Rate Service（算法） | Lane 时长 / 时刻表 | 无独立对象；时效在档案或合同名（Descartes / E2open） | 轻量 `transport_service`（采纳 R4） |
| 端点粒度 | 11 类层级打分 | Location / Zone / 邮编 | Descartes 7 类、E2open 6 类，均不要求绑库位 | 层级 + 编码 7 类（采纳 R2） |
| 距离 | 独立 Rate Distance | Lane 字段 | Descartes 外部引擎、E2open 合同选距离源 | lane 可选，`distance_source` 可配 |
| 运价层次 | Offering + Record | 5 层 | 3 段：合同 → 费率行 → 附加费（E2open/Descartes） | Offering + Record + ChargeType；含阶梯与最低收费（采纳 R3） |
| 设备/车型 | Equipment Group | Equipment Group / Truck Type | mode 与 equipment 两套取值域（MercuryGate 佐证） | 不在 P1，P2 建 `transport_equipment_groups` |
| 月台/时间窗 | Dock Manager（26C） | EWM DAS / Yard / BN | Descartes 独立模块、Alpega Smart Booking | 不并入 P1（采纳 R5） |

**研究给出的 3 条明确不跟进**：在线招标/寻源、共享费率库多合同复用、承运商门户与 AI Agent。

---

## 7. 开放问题

| # | 问题 | 当前处理 |
|---|---|---|
| Q1 | 卖付侧（sell-side）报价 | P2，P1 只做买付 |
| Q2 | postal / zone 字典与校验 | 字段已支持，字典与校验 P2（2026-12-18 TM 主数据 followup 校准：MD-T4 已补齐 zone/zone_member 主数据与端点校验） |
| Q3 | 燃油附加费按指数联动 | P2，先用 `per_percent` 固定比例 |
| Q4 | 承运商服务区域（哪些 lane 可用） | P2，`carrier_lanes` 或 routing guide |
| Q5 | 设备组 / 车型容量 | P2，`transport_equipment_groups` |
| Q6 | 多币种换算与汇率源 | P1 只存报价币种，换算后移 |

---

## 8. 与既有规格的边界

- **不改 shipment**：P2 才把 `carrier_name` 改为 `carrier_id` 并保留文本快照。
- **不复用 container_type 表达车型**：P2 建 `transport_equipment_groups`。
- **月台/门**：只建一份，位于 WMS —— `resource(kind='facility', resource_role='dock_door')`；TMS 只存取送时间窗，P2 预约直接引用该资源。
- **工作中心**：复用 `resource_group(group_kind='work_center')`，不新建。

---

## 9. 单一事实审计（2026-11-24）

审查口径：每条事实只能有一个写入方；派生值不落库；同一语义不在两张表各存一份；时间有效性与状态不互相替代。

| # | 发现 | 严重度 | 处理 |
|---|---|---|---|
| A1 | `carrier_external_codes` 原计划用"仅 scac"的部分唯一索引，生成器不支持 `where` | 高 | 改为守卫 `carrier_scac_unique`，索引只保留 composite unique |
| A2 | `rate_record.priority` 与"同 offering + lane + charge_type 不重叠"互相矛盾 | 高 | 删除 `priority`；P1 用不重叠保证唯一，P2 若要覆盖再引入优先级 |
| A3 | `rate_offering.status` 含 `expired`，与 `valid_to` 重复表达 | 中 | 状态收敛为 draft/active/inactive；`expired` 读时派生 |
| A4 | 计价基准同时存在 `charge_type.calc_base` 与 `rate_record.rate_basis` | 中 | 明确 record 为唯一计价口径；charge_type 仅是默认模板 |
| A5 | 计价单位可能"charge_type 默认 + record 覆盖"双写 | 中 | P1 不允许覆盖，单位唯一取 `charge_type.default_uom_id` |
| A6 | 门的物理位置同时可由 `resource.location_id` 与 `work_area_locations` 表达 | 中 | 位置只看 `resource.location_id`；work_area 成员关系只服务派工 |
| A7 | "自营/外协"靠"内部组织"口头判断，未定义判定源 | 中 | 唯一判据：`carrier.party_id` 命中 `party_internal` 视图 |
| A8 | `carrier.default_currency_id` 与 `offering.currency_id` 都像币种事实 | 中 | offering 为唯一计价币种；carrier 字段仅表单默认值 |
| A9 | `shipment.carrier_name` 文本与 `carrier` 主数据构成临时双源 | 中 | P1 明确不新增写入方；P2 收敛为 `carrier_id` + 文本快照 |
| A10 | `carrier.name` 可空回退 `party.name`，存在"两个名字"歧义 | 低 | 定义为**可选业务简称**，读取 `COALESCE(carrier.name, party.name)`；写清优先级 |
| A11 | 外部距离源与 `distance_km` 可能同时有值 | 低 | `distance_source='external'` 时强制 `distance_km` 为空，P1 不缓存 |
| A12 | 新表是否按组织隔离未声明 | 低 | 与 `uoms`/`currencies` 一致：全局主数据，不设 `org_id`，未来统一加列 |
| A13 | 原计划的 `charge_types` / `rate_offerings` / `rate_records` 与既有条件技术家族**表名和对象 ID 双重撞车**，且引擎已被采购取价复用 | 高 | 按 D10 全面复用：`rate_type` / `rate_table(+party_id)` / `rate_record` + factor/key_schema/lookup 种子；撤回独立三表；测试 `test_transport_pricing_reuse.py` 固化「禁止重复建运价表」 |

**已确认合规（无需改动）**

- `container_type` 与车型分离；月台门只建 resource 一份；工作中心不建表；HU 位置只由 `handling_unit.location_id` + `hu_transaction` 维护。
- `transport_lane.transport_mode_id` 与 `transport_service.transport_mode_id` 是两个实体的真实属性，通过守卫保持一致，不属于重复存储。
- `rate_record.valid_from/valid_to` 为空时按协议记录区间聚合处理，不是第二个事实源。

**遗留风险（已接受）**

1. `shipment.carrier_name` 在 P2 前仍是第二来源——P1 不读写它，风险受控。
2. `carrier.name` 是覆盖式简称，party 改名后旧简称会保留——属于业务预期，不是数据缺陷。
3. `postal3/postal5/zone` 端点 P1 接受自由编码且不做字典校验——P2 补字典后再收紧。
   > **2026-12-18 TM 主数据 followup 校准（MD-T4）**：P1 自由编码暂缓已结束：postal3/postal5 做格式校验，zone 查 active `transport_zones` 字典。

---

## 10. 附录 A（P2 预留）：`freight_order`（TO）关系设计

> **2026-12-18 TM 主数据 followup 校准（MD-T2）**：本附录计划产物名统一改用 `transport_freight_*` 前缀并生效：
> `freight_order` → `transport_freight_order`、`freight_order_stop` → `transport_freight_order_stop`、
> `freight_unit` → `transport_freight_unit`、`freight_order_line` → `transport_freight_order_line`、
> `freight_order_stop_id` → `transport_freight_order_stop_id`；与结算单 `freight_orders` / `freight_order_lines` 区分。旧名仅作历史对照。

> 命名：口语的「TO / 运输订单」统一为 **`freight_order`（FO）**，与 §3.3 的 `freight_order_id` 一致，并避免与既有 `shipments`（交货单）冲突。
> 定位：计划 / 调度结果的**唯一载体**。不是交货单、不是 WMS 任务、不写库存账。
> 实现规格（字段 / 守卫 / 测试）：[运输计划产物实现规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-transport-freight-order-impl-2026-11-24.md)。

### 10.1 四张表

**`freight_order`（头）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | PK |
| `order_no` | string(30) | 是 | 唯一 |
| `status` | string(20) | 是 | draft / planned / tendered / accepted / assigned / dispatched / in_transit / completed / cancelled |
| `carrier_party_id` | integer | 是 | 承运商主体；自营用内部组织，外协用外部组织（判定见 §3.6） |
| `mode_id` | integer | 否 | `transport_modes` |
| `vehicle_resource_id` | integer | 否 | 自有车辆，`resource_kind='vehicle'` |
| `driver_resource_id` | integer | 否 | 自有司机，`kind='person'` + `role='driver'` |
| `rate_table_id` | integer | 否 | 协议头，仅审计用 |
| `currency_id` | integer | 否 | 计价币种 |
| `tender_status` | string(20) | 否 | not_invited / invited / responded / awarded / declined；自有运力为空 |
| `note` | string(255) | 否 | 备注 |

不存：计划起止（由 stop 聚合）、总金额（结算域）。

**`freight_order_stop`（停靠）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | PK |
| `freight_order_id` | integer | 是 | 头 |
| `seq` | integer | 是 | 停靠顺序；`(freight_order_id, seq)` 唯一 |
| `stop_type` | string(20) | 是 | pickup / delivery / both |
| `location_id` | integer | 是 | 取送点 |
| `party_id` | integer | 否 | 供应商/客户 |
| `dock_resource_id` | integer | 否 | 门，`kind='facility'`、`role='dock_door'` |
| `planned_arrival_at` | datetime | 否 | 计划到达 |
| `planned_departure_at` | datetime | 否 | 计划离开 |
| `estimated_arrival_at` | datetime | 否 | 预计到达 |
| `actual_arrival_at` | datetime | 否 | 实际到达 |
| `actual_departure_at` | datetime | 否 | 实际离开 |
| `actual_source` | string(20) | 否 | wms_handover / transport_event / manual |

**`freight_unit`（计划单元）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | PK |
| `unit_no` | string(30) | 是 | 唯一 |
| `demand_ref_type` | string(50) | 是 | delivery_line / shipment_line / transfer_order_line |
| `demand_ref_id` | integer | 是 | 需求行 |
| `item_id` | integer | 是 | 物料 |
| `qty` | number | 是 | 可计划数量 |
| `uom_id` | integer | 是 | 单位 |
| `hu_id` | integer | 否 | 对应 ship unit / HU |
| `gross_weight` | number | 否 | 计划毛重 |
| `gross_volume` | number | 否 | 计划体积 |
| `splittable` | boolean | 是 | 是否允许拆到多车/多段 |
| `is_cancelled` | boolean | 是 | 默认 false；取消的计划单元不参与计划池（**不落 status**，计划态读时聚合） |
| `parent_unit_id` | integer | 否 | 拆分来源 |
| `created_at` | datetime | 是 | 创建时间 |

**`freight_order_line`（行）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | PK |
| `freight_order_id` | integer | 是 | 头 |
| `line_no` | integer | 是 | `(freight_order_id, line_no)` 唯一 |
| `freight_unit_id` | integer | 是 | 计划单元 |
| `qty` | number | 是 | 分配到本行的数量 |
| `pickup_stop_id` | integer | 是 | 取货停靠 |
| `delivery_stop_id` | integer | 是 | 送货停靠 |
| `rate_record_id` | integer | 否 | 命中的运价行 |

### 10.2 关系与基数

| 关系 | 基数 | 实现 | 说明 |
|---|---|---|---|
| FO → stop | 1:N | `stop.freight_order_id` | 至少 2 个（取 + 送） |
| FO → line | 1:N | `line.freight_order_id` | 一票多行 |
| line → pickup / delivery stop | N:1 | `pickup_stop_id` / `delivery_stop_id` | 两个 stop 可被多行复用 |
| 需求行 → freight_unit | 1:N | `unit.demand_ref_type/id` | 一行可拆多个 FU（按数量/HU） |
| freight_unit → line | 1:N | `line.freight_unit_id` | 一个 FU 可分配到多个 FO 行（拆车/分段），合计 ≤ FU 数量 |
| line → 需求行 | 间接 | 经 `freight_unit` | **不直接挂需求行**，避免双源 |
| FO → carrier | N:1 | `carrier_party_id` | 自营/外协都由 carrier 承载 |
| FO → resource(vehicle/person) | N:0..1 | `vehicle_/driver_resource_id` | 仅自有运力 |
| stop → resource(dock_door) | N:0..1 | `dock_resource_id` | 门 |
| stop → transport_appointment | 1:N | `appointment.freight_order_stop_id` | 改约保留历史，`is_current` 唯一 |
| stop → transport_handover | 1:N | `handover.freight_order_stop_id`（可空） | 仓库停靠的装卸活动 |
| FO → task_group(transport_trip) | 1:0..1 | `task_group.doc_ref_type='freight_order'` | 自有趟次编排 |
| FO → rate_table | N:0..1 | `rate_table_id` | 协议头 |
| line → rate_record | N:0..1 | `rate_record_id` | 命中价目 |

### 10.3 与现有对象的口径

| 现有对象 | 关系 | 口径 |
|---|---|---|
| `deliveries`（交付单）/ `shipments`（交货单）/ `transfer_orders` | 需求来源 | **经 `freight_unit.demand_ref` 关联**；FO 头不加外键 |
| `handling_unit` | 装载单元 | `freight_unit.hu_id`；毛重/体积规划时取 HU，落 FU 快照 |
| `locations` | 取送点 | 只在 stop 上；FO 头不存位置 |
| `work_area(staging)` | 集货区 | 由 stop.location 经 `work_area_locations` 派生，不落列 |
| `resource` | 车/司机/门 | 复用，不新建 |
| `carrier` / `party_internal` | 承运商与自营判定 | 唯一判据：`carrier.party_id` 命中内部组织视图 |
| `rate_table` / `rate_record` | 运价 | 可空；仅审计与预估，不参与结算 |
| `inventory_transaction` | 库存 | **无直接关系**；由需求单据的收货/发运动作产生 |
| `task` / `task_group` | 仓内执行 | 任务仍引用需求单据；FO 只经 trip group 关联 |
| `transport_appointment` | 月台预约 | 挂 stop，不挂头 |
| `transport_handover` | 装卸活动 | 挂 stop（可空）；权威事实仍是 handover |
| `demand_trace_link` / `doc_flow_edges` | 追溯 | 记录需求行 ↔ FO 行、FO ↔ 任务/事件的边 |

### 10.4 单一事实规则

| # | 规则 |
|---|---|
| S-FO1 | FO 是计划/调度结果的唯一载体；禁止把 `planned_*` 写回 deliveries / shipments / transfer_orders |
| S-FO2 | 停靠顺序唯一 = `stop.seq`；行上不存顺序 |
| S-FO3 | 需求归属 = `line.demand_ref`；FO 头不存 `delivery_id` |
| S-FO4 | 承运商唯一 = `carrier_party_id`；自营/外协由 `party_internal` 判定，不在 resource 上加标记 |
| S-FO5 | 车辆/司机在 FO 头；stop 不重复存 |
| S-FO6 | 实际时间：仓库停靠以 `transport_handover` 为权威；非仓库停靠以运输事件为权威；`stop.actual_*` 是投影 |
| S-FO7 | 门 = `stop.dock_resource_id`；位置只看 `location_id` |
| S-FO8 | 重量/体积：FU 存计划快照，结算取 HU；不做第二套计价事实 |
| S-FO9 | **`freight_unit` 是计划单元，`freight_order_line` 是分配**；需求行只挂 FU，FO 行不直接挂需求行 |
| S-FO10 | FO 不写库存事务、不改需求单据状态 |

### 10.5 生命周期与事件流

```
需求行 → FO(draft) → stops/lines → planned
   ├─ 外协：tendered → accepted → dispatched
   └─ 自有：assigned（车+司机）→ dispatched
→ in_transit → completed
任意非终态 → cancelled
```

- `dispatched` → 向 WMS 发布 ETA 与停靠顺序（只读）。
- `transport_handover` 完成 → 回填 `stop.actual_*`（投影，不反向覆盖 handover）。
- **重计划**：旧 FO 置 `cancelled`，新建 FO；WMS 任务与交接因只引用需求单据而不受影响。

### 10.6 校验

| # | 规则 |
|---|---|
| FO-01 | 至少 2 个 stop（场内摆渡可配置 1，`stop_type='both'`） |
| FO-02 | `line.pickup_stop.seq < line.delivery_stop.seq` |
| FO-03 | 自有：`vehicle_resource_id` + `driver_resource_id` 必填；外协：`carrier_party_id` 必填，车辆/司机可空 |
| FO-04 | `stop.location_id` 必须 active；`seq` 唯一 |
| FO-05 | 状态只经动作迁移，不跳 `dispatched` 直接 `completed` |
| FO-06 | 不写 `inventory_transaction` / `hu_transaction` |
| FO-07 | 同一 stop 的 appointment 只允许 1 条 `is_current` |
| FO-08 | FU 被分配数量合计 ≤ FU `qty`；计划态读时聚合，不落列 |
| FO-09 | 外协 tender 中标后 `planned_arrival_at` 冻结；变更走改约或重计划 |

### 10.7 裁定结果

1. 场内摆渡 1 个 stop：**保持 ≥2**，仅场内摆渡可配置 1（`stop_type='both'`）。
2. `planned_weight/volume`：**落 FU 快照**（规划时点不可回算）。
3. 外协 tender：**独立轴** `tender_status`，不塞 `status`。
4. 分段运输：**P3 引入 `freight_order_segment`**（逐段承运商）。

### 10.8 二次研究校准（2026-11-24）

| 结论 | 证据 | 对附录的修订 |
|---|---|---|
| **计划单元必须独立**：需求行可拆成多个可计划单元，且可跨车/跨段拆分 | OTM `Order Release` 是独立对象（可独立于 order base 创建，至少含 1 ship unit 或行）；ship unit 有 `Splittable` 标记（[Oracle Order Management](http://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/configuration/setting_up_otm/order_management.htm)、[Order Release Ship Unit](http://docs.oracle.com/en/cloud/saas/transportation/24c/otmol/planning/order_manager/order_release_ship_unit_detail.htm)）〔高〕 | 新增 `freight_unit`；FO 行改为「分配」 |
| 装载单元 = ship unit / HU，带毛重/体积 | OTM「Lines vs Ship Units」：已知包装用 ship unit（托盘毛重/体积）（[Order Management Overview](https://docs.oracle.com/en/cloud/saas/transportation/25a/otmol/assets/docs/order_management_guide.pdf)）〔高〕 | FU 挂 `hu_id` + 毛重/体积快照 |
| 停靠三套时间；计划时间在 tender 响应后冻结 | OTM Shipment Stop：planned 在收到 tender 响应后固定，仅计划员可改；estimated 随时更新；actual 单独记录（[Shipment Stop Details](http://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/planning/shipment_manager/multi_create_shipments/shipment_stop_dtail.htm)）〔高〕 | 新增 FO-09 |
| tender 是独立状态/中标记录 | SAP TM 在 FO 上写 `Awarded Carrier`、`Award Status`（[Tendering in SAP TM](https://metinvest.digital/en/page/how-to-tendering-sap-tm)）〔中〕 | FO 增 `tender_status` |
| 多段可逐段换承运商 | D365 Route plan 的 segment 各自指定承运商，hub 可为换载点（[Plan freight routes](https://learn.microsoft.com/en-us/dynamics365/supply-chain/transportation/plan-freight-transportation-routes-multiple-stops)）〔高〕；SAP FO 有 stage〔中〕 | 分段延到 P3 |
| 路线模板与执行实例分离 | D365 `Route plan`（模板）vs `Load`（实例）〔高〕 | 只建实例，P2 不做模板 |

**结论**：原「不建 FU」判断不成立，已改为 **FU（计划单元）+ FO 行（分配）** 两层；其余 4 项按上表裁定。
