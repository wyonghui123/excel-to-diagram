# 主数据引用目标治理与反向交易依赖收口规格（细化）

> 状态：研究完成 / 待实施（v1.0，2026-12-23）
> 父规格：[spec-masterdata-domain-ssot-2026-12-22.md](spec-masterdata-domain-ssot-2026-12-22.md) §2.4（MD-TARGET-01..03）、§2.5（MD-DEP-01..03）、§4 P1-3 / P2、附录 A.3 / A.4
> 上游依据：
> - [spec-masterdata-identity-role-ssot-2026-12-22.md](spec-masterdata-identity-role-ssot-2026-12-22.md)（v1.6 已实施：snapshot_source / merge registry / 读路径 helper）
> - [spec-item-product-boundary-location-2026-12-23.md](spec-item-product-boundary-location-2026-12-23.md)（reference_profile / target_constraint / 单一事实派生链）
> - [spec-org-relation-alignment-2026-12-23.md](spec-org-relation-alignment-2026-12-23.md)（org_legal_entity 派生视图约束）
> - [spec-relation-declaration-contract-2026-12-22.md](spec-relation-declaration-contract-2026-12-22.md)（REL-C-01..14 关系契约与覆盖）
> - 本轮全量 `meta/schemas/*.yaml`、`meta/config/*.yaml`、`meta/tools/*.py`、`meta/core/*.py`、`meta/services/*.py` 扫描（基线 commit `c552fee0`，2026-12-23）
> 范围：附录 A.3 的 10 类 master-like 目标对象治理落定、系统对象只读/派生声明、`category`/`site` 最终处置、6 条主数据→交易反向边的反转/降级/定性、`reference_kind: evidence_snapshot` 契约、白名单与双写窗口、P2 历史字段收口（快照失效与未使用弱引用）
> 非目标：不重做 `master_data_profile` / `masterdata_scope` / registry 等既有治理元数据；不重写身份角色规格已完成的 relation_id/merge 工作；不物理合并对象；不新增 DB 外键（除新建参考表自身）；不改变交易单据业务语义；不引入第三套地址模型

---

## 0. 实现契约摘要（≤50 行）

```text
1. 本规格收口父规格剩余两项：P1-3 引用目标治理（MD-TARGET-01..03）与
   P2 反向交易依赖/历史字段收口（MD-DEP-01..03）。
2. 被主数据引用的对象必须落入三类之一（MD-TARGET-01）：
   a) 正式主数据/参考/配置对象：schema 顶层 master_data_profile（kind/domain/owner/sharing）
      + masterdata_scope.required_first_batch + masterdata_classification 决策账本；
   b) 系统对象：schema 顶层新增键 system_object（role=derived_view|system_reference），
      显式只读/派生/写手声明；
   c) 豁免：meta/config/masterdata_target_exemptions.yaml 登记 owner/reason/expires_on。
3. 新增顶层元数据键 system_object（D-MTD-02）：
   {role, readonly, derived_from, constraint, owner, write_owner, reason}
   · derived_view：只读派生视图（org_legal_entity、line_type），必须 derived_from 且
     不得 auto_crud / 不得被写入；
   · system_reference：系统参考对象（key_schema），写入仅限 write_owner 域，
     不纳入主数据画像但必须可被 MD-TARGET 分类。
   与既有 write_owners.readonly 必须一致（metadata_model_lint 校验）。
4. 目标对象落定（P1-3，全部用 masterdata_onboard --reason 写账本）：
   tax_classification=reference/finance；region=reference/platform_reference/shared；
   storage_condition=reference/warehouse；type_definition=configuration/platform_reference；
   uom_group=reference/finance；expense_category=configuration/finance；
   person_profile=core/party；party_relation=core/party；address=reference/platform_reference；
   party_address=business/party；org_legal_entity=system_object(derived_view org)；
   line_type=system_object(derived_view type_definition)；key_schema=system_object(system_reference)。
   注：line_type 为主 spec 表格「纳入配置主数据」的修正——它是 type_definitions 的视图切片，
   不可独立写入，真实配置主数据是 type_definition，按 D-MTD-07 记录偏离。
5. 悬空关系清零（MD-TARGET-02）：
   · supplier_qualification.site_id → location + reference_profile supplier_site
     （业务消费者 quality.qualification.scope_map.sites 语义即供应商站点）；
   · supplier_qualification.category_id → 新建参考主数据对象 qualification_category
     （reference/quality/masterdata.quality/tenant），存量值迁移映射；
   · 删除两字段 relation_exempt_* 豁免（原到期 2027-06-30）与旧悬空 relations。
6. 依赖方向（MD-DEP-01）：主数据只能引用 master/reference/configuration；
   主数据 → 交易对象一律 ERROR，唯一例外是 reference_kind: evidence_snapshot。
7. evidence_snapshot 契约（D-MTD-03，MD-DEP-02）：
   关系新增键 reference_kind（值仅 evidence_snapshot），必须同时满足：
   enforcement != database；on_delete: set_null（字段 nullable）；字段 readonly；
   不声明业务校验型 role_constraint；登记 meta/config/masterdata_reverse_dependency_whitelist.yaml
   （owner/reason/expires_on，过期即 ERROR）；不因来源删除级联删除。
8. 6 条反向边处置（P2，D-MTD-04）：
   ① promotion_rule→promotion：反转，新增交易侧绑定对象 promotion_rule_binding
     （promotion_id × promotion_rule_id），删 promotion_rules.promotion_id 与关系；
   ② rebate_accrual_calendar→rebate_accrual：反转，rebate_accrual 增 calendar_id 回填；
   ③ rebate_settlement_calendar→rebate_settlement：settlement 已有 calendar_id，
     直接删日历侧 settlement_id/关系/索引；
   ④ supplier_qualification→supplier_lifecycle_process：降级 evidence_snapshot
     （source_process_id / revoked_by_process_id 只读追溯，白名单）；
   ⑤ config_rule→item_structure：item_structure 定性为 configuration 主数据
     （configuration/item/masterdata.item/tenant），配置→配置合法，不反转；
   ⑥ rebate_eligibility→key_schema：key_schema 声明 system_object(system_reference)，
     纳入目标分类，不反转。
9. 新增门禁 pack masterdata_target（meta/core/masterdata_target_contract.py）：
   MD-TARGET-01..04 + MD-DEP-01..03，注册进 ssot_lint DOMAIN_PACKS / REQUIRED_PACK_IDS，
   由 masterdata_meta_gate 聚合；pre-commit 只阻断新增违规，存量入基线清零。
10. 双写窗口（§6）：每条反转边登记 meta/config/migration_windows.yaml
    （mode/rollback_switch/parity_query/expires_on），窗口结束前必须 parity 报告全绿；
    禁止跳过门禁（--no-verify）。
11. P2 历史字段收口（D-MTD-08）：
    · 角色对象身份快照（customer_account/vendor_account/carrier/employee 等）：
      写入口已由身份规格收口，本轮补 snapshot_source.invalidation
      （read_through | on_write | ttl）与统一刷新服务入口 + parity 审计；
    · 复核 resource.external_worker_id 等未使用弱引用：保留则补精确豁免/关系，
      无消费者则登记 legacy_registry 并删除；
    · 建立长期回归测试（目标分类/方向/快照一致性）。
12. 验收：悬空 target 0；未分类目标 0；主数据→交易例外仅白名单内 evidence_snapshot；
    category/site 豁免清零；MD-TARGET/MD-DEP 0 ERROR；masterdata_meta_gate --strict 通过；
    相关回归测试全绿。
```

---

## 1. 研究方法与证据基线

1. **主规格约束核对**：父规格 §2.4/§2.5 定义规则，§4 P1-3/P2 定义任务，§5 定义迁移约束（先加约束后收口、双写窗口、合并/归档统一解析、禁跳门禁），§6 定义验收指标。
2. **全量 schema 扫描**（基线 `c552fee0`）：
   - 105 个带 `master_data_profile` 的 schema 为现状基线；确认以下目标**无** profile：`tax_classification`、`region`、`storage_condition`、`type_definition`、`uom_group`、`expense_category`、`person_profile`、`party_relation`、`address`、`party_address`、`line_type`、`org_legal_entity`、`key_schema`、`item_structure`。
   - 6 条反向边逐一读取源/目标 schema 与引用服务（见 §2.2）。
   - `category` / `site` 无对应 schema；业务消费者 `meta/services/quality_qualification_service.py` 使用 `quality.qualification.scope_map`（groups: item_group_id→category_id；sites: supplier_site_id→site_id）。
3. **元数据契约能力核对**：
   - `meta/core/declaration_schema.py`：顶层 `KNOWN_KEYS` 已含 `master_data_profile`、`write_owners`、`legacy_registry`、`parity_registry`、`reference_profile` 等；`write_owners` 允许键含 `table/fields/group/owner/entrypoints/allowed_entrypoints/readonly/reason`；`relation_item` 允许键含 `enforcement/role_constraint/target_constraint/merge_policy/discriminator`，**无 `reference_kind`**；字段级 `snapshot_source` 允许键 `{object, field, via, sync}`。
   - `meta/core/relation_contract.py`：`RELATION_KEYS` 封闭集合与 `declaration_schema.relation_item` 同口径，无 `reference_kind`；`enforcement` 枚举 `database|application|virtual`；`on_delete` 枚举 `set_null|restrict|cascade`。
   - `meta/core/models.py` / `meta/core/yaml_loader.py`：已解析 `master_data_profile`、`write_owners`、`snapshot_source`、`reference_profile` 等；无 `system_object` / `reference_kind` 解析。
   - `meta/core/legacy_registry.py`、`meta/core/org_relation_contract.py`、`meta/core/item_location_contract.py`：已有 `write_owners` / `legacy_registry` / `parity_registry` 声明与 pack 校验先例。
   - 治理工具：`meta/tools/masterdata_onboard.py`（`--kind --domain --owner --reason [--decision-ref] [--sharing]`，写 `masterdata_scope.required_first_batch` + `masterdata_classification` 账本 + 重生成 `masterdata_registry.json`）；`meta/tools/masterdata_meta_gate.py`（MG-01..07）；`meta/tools/ssot_lint.py`（`DOMAIN_PACKS` + `REQUIRED_PACK_IDS = ('org','identity','item_location')`）；`meta/tools/masterdata_relation_lint.py --strict`。
   - 位置域：`meta/config/location_domain.yaml` 已注册 `supplier_site`（`location_type=supplier_site`）与 `site`（`location_type=site`）profile；`meta/config/masterdata_scope.yaml` 已有 domains（含 quality / item / finance / warehouse / platform_reference / configuration 等），无需新增域。

---

## 2. 现状分析

### 2.1 目标对象分类现状（附录 A.3）

| 目标对象 | 类型/写入特征 | profile | 被引用来源（摘要） | 现状问题 |
|---|---|---|---|---|
| `tax_classification` | 普通可写表 | 无 | 4 处（财务/税务域主数据） | 未纳管、无 owner |
| `region` | 普通可写表 | 无 | 2 处（平台区域） | 未纳管、无 owner |
| `storage_condition` | 普通可写表 | 无 | 1 处（仓储域） | 未纳管 |
| `type_definition` | 普通可写表（文档/行类型定义源） | 无 | 1 处 + `line_type` 视图底层 | 未纳管 |
| `line_type` | `object_type: view`（type_definitions 切片）、`auto_crud: false` | 无 | 1 处 | 不可写视图，不能作为配置主数据表纳管 |
| `uom_group` | 普通可写表 | 无 | 1 处（uom 分组） | 未纳管 |
| `person_profile` | 1:1 party 扩展表 | 无 | 2 处（身份链） | 身份核心对象未纳管 |
| `party_relation` | 关系实例表（party1×party2×role） | 无 | 1 处 | 身份关系核心对象未纳管 |
| `address` | 共享地址库（只存"地"） | 无 | 2+ 处（location/party_address） | 地址唯一入口未纳管 |
| `party_address` | party×address×role 桥接表 | 无 | 2+ 处 | 地址角色入口未纳管 |
| `expense_category` | 费控分类表 | 无 | 1 处 | 未纳管 |
| `org_legal_entity` | `object_type: view`（orgs 切片）、`auto_crud: false` | 无 | 4 处 value_help/展示 | 派生视图，无只读/派生声明 |
| `key_schema` | `semantics.category: system_entity`、`table_name: key_schemas` | 无 | `rebate_eligibility`（+pricing/rate_record 域内使用） | 系统参考对象无声明，且被反向边引用 |

### 2.2 6 条反向交易边现状

| # | 源对象（主数据/配置） | 关系/字段 | 目标对象（交易/系统） | 关键证据 |
|---|---|---|---|---|
| ① | `promotion_rule`（business/retail/masterdata.retail） | `promotion_id`（required）+ relation `promotion_rule_to_promotion` | `promotion`（business_document，有审批/发布/撤销状态机） | `promotion_rules.yaml` L40-110、L320-363；`promotion_service.list_rules(promotion_id)` 返回多条（promotion→rules 1:N）；`promotion` 无 rule 字段 |
| ② | `rebate_accrual_calendar` | `accrual_id` + relation `rebate_accrual_calendar_to_accrual`（L341-348）+ 索引 | `rebate_accrual`（交易计提实例） | 日历唯一索引 `(contract_id, period_code)`，`accrual_id` 仅普通索引；`rebate_accrual` 无 `calendar_id`（有 `contract_id` + period） |
| ③ | `rebate_settlement_calendar` | `settlement_id` + relation（L379）+ 索引 | `rebate_settlement` | `rebate_settlement.yaml` L92 已有 `calendar_id` 及到日历关系 → 反转成本最低 |
| ④ | `supplier_qualification` | `source_process_id`（required）、`revoked_by_process_id` → `supplier_lifecycle_process` | `supplier_lifecycle_process`（business_document，自身不引用 qualification） | 资格记录保存来源/撤销流程追溯；profile 已在 L483 |
| ⑤ | `config_rule`（owner=masterdata.platform、domain=platform_reference） | relation L241 target `item_structure` | `item_structure`（business_object，含 status/valid_from/valid_to，被 configuration / purchase_order_line / production_version 引用） | `configuration.yaml` L389 也引用 `item_structure`（配置结果→配置结构，合法） |
| ⑥ | `rebate_eligibility` | relation L319 target `key_schema` | `key_schema`（system_entity） | `key_schema` 无 profile / write_owners / auto_crud 声明 |

### 2.3 `category` / `site` 现状

- `supplier_qualification.yaml` 仍保留字段 `category_id`（required，L106-108）与 `site_id`（nullable，L144-147），字段元数据带 `relation_exempt_reason: '资格范围品类目标对象未建模，暂以外部引用保存'`、`relation_exempt_owner: domain-owner`、`relation_exempt_expiry: '2027-06-30'`；relations 中已无这两条（悬空关系已删），但索引仍含 `category_id` / `site_id`。
- 业务消费者：`meta/services/quality_qualification_service.py` 通过参数 `quality.qualification.scope_map` 将 `item_group_id → qualification.category_id`、`supplier_site_id → qualification.site_id` 做范围判定。
- 无 `category` / 采购资质类别 schema（`Glob *categor*.yaml` 仅 `expense_category.yaml`；`item_group` 为物料组，非资质类别）。
- `meta/config/location_domain.yaml`：`site` = `location_type in [site]`；`supplier_site` = `location_type in [supplier_site]`。结合 scope_map 语义，`supplier_qualification.site_id` 指向的是供应商站点（`supplier_site`），而非内部 `site`。

### 2.4 契约与工具缺口

1. **无系统对象声明键**：`org_legal_entity`、`line_type` 只有 `object_type: view` + `auto_crud: false`，`key_schema` 只有 `semantics.category: system_entity`；MD-TARGET 无法机器判定"已分类"。
2. **无 `reference_kind`**：`RELATION_KEYS` / `relation_item` 封闭集合不含该键；`evidence_snapshot` 只存在于主 spec 文字。
3. **无目标分类/方向门禁**：`ssot_lint` 现有 3 个 pack（org / identity / item_location），没有 `masterdata_target` pack；`masterdata_relation_lint` 只校验关系结构，不校验"目标是否已分类"与"主数据→交易方向"。
4. **无豁免/白名单配置**：MD-TARGET-01 第三类豁免与 MD-DEP-03 白名单均无机器真源。
5. **无快照失效规范**：`snapshot_source` 仅 `{object, field, via, sync}` 元数据（如 `customer_account.name`、`carrier.code/name` 标注 `via relation_id/party_id, sync: materialized`），无 `invalidation` 声明与统一刷新入口；`meta/services` 中无消费 `snapshot_source` 的刷新服务。
6. **未使用弱引用**：`resource.external_worker_id`（关系 `resource_to_external_worker`）等外部引用在扫描中无明确业务消费者，需在 P2 复核清理。

---

## 3. 决策记录

| 决策 | 结论 | 理由 |
|---|---|---|
| D-MTD-01 | 目标对象三分类机器化：`master_data_profile`（正式对象）/ `system_object`（系统对象）/ `masterdata_target_exemptions.yaml`（豁免）；三者互斥且必须命中其一 | 父规格 MD-TARGET-01 的直接落地；避免"口头分类" |
| D-MTD-02 | 新增顶层元数据键 `system_object: {role, readonly, derived_from, constraint, owner, write_owner, reason}`；`role ∈ {derived_view, system_reference}`；与 `write_owners.readonly` 必须一致 | 视图/系统参考对象不能加 `master_data_profile`（会误导主数据治理/UI/导入），需要独立、可校验的声明键 |
| D-MTD-03 | 关系新增键 `reference_kind`，值仅 `evidence_snapshot`；强制结构约束（`enforcement != database`、`on_delete: set_null`、nullable、字段 readonly、白名单登记 owner/reason/expires_on） | 把 MD-DEP-03 从文字变成可校验契约，防止"降级"变成永久反向后门 |
| D-MTD-04 | 6 条反向边逐条处置：①②反转、③直接收口、④降级 evidence_snapshot、⑤定性 `item_structure` 为配置主数据、⑥声明 `key_schema` 为 system_reference | 每条边按"交易→主数据"默认方向与最小改动原则定案 |
| D-MTD-05 | `promotion_rule → promotion` 反转采用新增交易侧绑定对象 `promotion_rule_binding`（promotion_id × promotion_rule_id，N:M），不把多规则塞进 promotion 单列 | 现状 promotion→rules 为 1:N 且促销活动可能复用规则；单列 `rule_id` 无法承载多规则，绑定对象方向为交易→主数据，合法且可扩展 |
| D-MTD-06 | `rebate_accrual` 新增 `calendar_id`（nullable→回填→必填，application 约束）完成②反转；③直接删日历侧 `settlement_id`（结算单已有 `calendar_id`） | 与结算单既有结构对齐，保持"实例引用日历"同一语义 |
| D-MTD-07 | `line_type` 归 `system_object(derived_view, derived_from: type_definition)`，偏离父规格 §2.4 表格"纳入配置主数据"的文字；`type_definition` 才纳入 configuration profile | `line_type` 是 `type_definitions` 的视图切片、`auto_crud: false`，不可独立写入；记录偏离避免两个对象平行承载同一配置 |
| D-MTD-08 | P2 快照收口：`snapshot_source` 增加 `invalidation: read_through \| on_write \| ttl`（可选 `ttl_seconds`），并新增统一刷新服务入口 `meta/services/masterdata_snapshot_service.py`；未消费的弱引用（如 `resource.external_worker_id`）无消费者则登记 `legacy_registry` 并删除，有消费者则补精确关系/豁免 | 父规格 P2 要求"补 snapshot 规范与失效逻辑、清理未使用引用" |
| D-MTD-09 | `supplier_qualification.site_id` 指向 `location` + `reference_profile: supplier_site`（列名保留 `site_id` 兼容）；`category_id` 新建参考对象 `qualification_category`（reference/quality/masterdata.quality/tenant） | scope_map 语义为供应商站点与资质品类；保留列名降低 API/DDL 破坏 |
| D-MTD-10 | 豁免与白名单统一放 `meta/config/`：`masterdata_target_exemptions.yaml`（目标豁免）、`masterdata_reverse_dependency_whitelist.yaml`（evidence_snapshot 白名单）、`migration_windows.yaml`（双写窗口）；均由 pack 校验 owner/reason/expires_on | 元数据单点声明，禁止 Python 硬编码清单（父规格 MD-META 红线） |
| D-MTD-11 | 门禁以独立 ssot pack `masterdata_target` 实现（`meta/core/masterdata_target_contract.py`），注册进 `ssot_lint.DOMAIN_PACKS` 与 `REQUIRED_PACK_IDS`，并由 `masterdata_meta_gate` 聚合；pre-commit 只阻断新增违规 | 与 org / identity / item_location 同构，避免塞进已有 pack 造成规则耦合 |
| D-MTD-12 | 父规格 §2.4 表格与附录 A.3 不删改历史文字，仅在本细化规格 §4.2/§9 给出最终定案并在父规格 P1-3/P2 处补链接 | 保留审计轨迹，冲突时以本规格 §4 为准 |

---

## 4. 契约与规则设计

### 4.1 元数据契约扩展

#### 4.1.1 顶层键 `system_object`（D-MTD-02）

```yaml
system_object:
  role: derived_view            # derived_view | system_reference（必填）
  readonly: true                # derived_view 必须 true；system_reference 可为 false
  derived_from: org             # role=derived_view 必填（源对象 id）
  constraint:                   # 可选：视图切片条件（字段+值）
    field: org_kind
    value: legal_entity
  owner: masterdata.platform    # 治理 owner（必填）
  write_owner: pricing          # 可选：role=system_reference 且 readonly=false 时必填
  reason: "orgs 的 legal_entity 切片视图，不可写"   # 必填，≥8 字符
```

允许键（`declaration_schema.KNOWN_KEYS['system_object']`）：
`role, readonly, derived_from, constraint, owner, write_owner, reason`。

约束：
- `role=derived_view`：`readonly` 必须为 `true`；`derived_from` 必须存在且为已注册 schema；`constraint` 若存在则 `{field, value|values}`；对象必须 `object_type: view` 或 `auto_crud: false`；不得同时有 `master_data_profile`。
- `role=system_reference`：对象不得 `object_type: view`；若 `readonly=false` 必须提供 `write_owner`；若声明 `write_owners` 则 `readonly` 必须一致。
- 三分类互斥：`master_data_profile`、`system_object`、`masterdata_target_exemptions` 不得同时命中同一对象。

改动清单：
| 文件 | 改动 |
|---|---|
| `meta/core/declaration_schema.py` | `KNOWN_KEYS` 增加 `system_object`；新增 `'system_object'` 键集合校验；字段 `snapshot_source` 允许键增加 `invalidation`、`ttl_seconds` |
| `meta/core/models.py` | `MetaObject` 增加 `system_object: Dict[str, Any]` |
| `meta/core/yaml_loader.py` | 解析 `system_object` 与 `snapshot_source.invalidation` |
| `meta/core/relation_contract.py` | `RELATION_KEYS` 与 `relation_item` 增加 `reference_kind`；新增枚举校验 `REFERENCE_KIND_VALUES = ('evidence_snapshot',)` |
| `meta/tools/metadata_model_lint.py` | 新增 `L-M9`（system_object 结构与一致性）、`L-M10`（三分类互斥） |
| `meta/tools/masterdata_meta_gate.py` | 聚合新 pack 与 system_object 声明检查（MG-08） |

#### 4.1.2 关系键 `reference_kind: evidence_snapshot`（D-MTD-03）

```yaml
- id: supplier_qualification_to_source_process
  type: reference
  target: supplier_lifecycle_process
  source_field: source_process_id
  target_field: id
  cardinality: N:1
  enforcement: application
  on_delete: set_null
  reference_kind: evidence_snapshot
  description: "来源流程证据快照（只读追溯，不参与业务校验，不随流程删除）"
```

强制约束（MD-DEP-02）：
1. `enforcement` 不得为 `database`（`application` 或 `virtual`）；
2. `on_delete` 必须 `set_null`，`cascade_delete` 必须为 false/缺省；源字段必须 nullable；
3. 源字段元数据必须 `readonly: true`（禁止业务更新写回）；
4. 不得声明业务校验型 `role_constraint`；`target_constraint` 仅允许展示过滤语义（若存在不得阻断写入）；
5. 必须命中白名单 `meta/config/masterdata_reverse_dependency_whitelist.yaml` 条目（source_object + relation + target 精确匹配），条目含 `owner`、`reason`（≥8 字符）、`expires_on`（未过期）；
6. 目标对象必须存在且为交易/单据对象；来源对象必须为已 profile 的主数据/配置对象。

#### 4.1.3 配置草案

`meta/config/masterdata_reverse_dependency_whitelist.yaml`：

```yaml
version: 1
# evidence_snapshot 白名单唯一真源（MD-DEP-03）
entries:
  - id: sq_to_supplier_lifecycle_process
    source_object: supplier_qualification
    relation: supplier_qualification_to_supplier_lifecycle_process
    target: supplier_lifecycle_process
    reference_kind: evidence_snapshot
    owner: masterdata.quality
    reason: "资格记录的来源/撤销流程仅作审计追溯，不反向驱动资格生命周期"
    expires_on: 2027-06-30
```

`meta/config/masterdata_target_exemptions.yaml`：

```yaml
version: 1
# MD-TARGET-01 第三类：明确豁免对象（必须 owner + reason + 到期复核日）
entries: []
# 示例：
# - object: some_legacy_lookup
#   owner: masterdata.platform
#   reason: "仅历史只读展示，无写入入口"
#   expires_on: 2027-06-30
```

`meta/config/migration_windows.yaml`：

```yaml
version: 1
windows:
  - id: md_dep_promotion_rule_reverse
    edge: promotion_rule -> promotion
    mode: dual_write          # dual_write | dual_read | closed
    rollback_switch: md_dep_promotion_rule_reverse
    parity_query: "SELECT COUNT(*) ..."
    owner: masterdata.retail
    expires_on: 2027-03-31
```

### 4.2 目标对象处置矩阵（P1-3 定案）

| 目标对象 | 分类 | kind / domain / owner / sharing | 说明与动作 |
|---|---|---|---|
| `tax_classification` | profile | reference / finance / masterdata.finance / tenant | `masterdata_onboard --reason ...` |
| `region` | profile | reference / platform_reference / masterdata.platform / shared | 平台共享区域字典（先例：`reason_code` shared） |
| `storage_condition` | profile | reference / warehouse / masterdata.warehouse / tenant | 仓储参考数据 |
| `type_definition` | profile | configuration / platform_reference / masterdata.platform / tenant | 文档/类型定义源 |
| `line_type` | system_object | role=derived_view, derived_from=type_definition, readonly=true, owner=masterdata.platform | 视图切片，不可写（D-MTD-07 偏离记录） |
| `uom_group` | profile | reference / finance / masterdata.finance / tenant | 与 `uom`（reference/finance）同域 |
| `expense_category` | profile | configuration / finance / masterdata.finance / tenant | 费控配置主数据 |
| `person_profile` | profile | core / party / masterdata.party / tenant | 身份链核心（与 party 1:1） |
| `party_relation` | profile | core / party / masterdata.party / tenant | party 关系实例核心 |
| `address` | profile | reference / platform_reference / masterdata.platform / tenant | 共享地址实体（唯一"地"入口，MD-LOC-02） |
| `party_address` | profile | business / party / masterdata.party / tenant | party 地址角色桥接（唯一角色入口） |
| `org_legal_entity` | system_object | role=derived_view, derived_from=org, constraint `{field: org_kind, value: legal_entity}`, readonly=true, owner=masterdata.organization | 遵循 MD-ORG-02，关系不得以其为目标 |
| `key_schema` | system_object | role=system_reference, readonly=false, write_owner=pricing, owner=masterdata.platform | 定价匹配键系统对象；主数据侧只读引用 |
| `item_structure` | profile | configuration / item / masterdata.item / tenant | ⑤ 的定性前提：配置结构主数据 |

所有 profile 对象必须走 `python -m meta.tools.masterdata_onboard ... --reason "..."` 写入 `meta/config/masterdata_scope.yaml` 与 `meta/config/masterdata_classification.yaml` 决策账本，并重生成 `meta/generated/masterdata_registry.json`；不得手改配置。

### 4.3 反向边处置（P2 定案）

#### ① `promotion_rule -> promotion`：反转（D-MTD-05）

- 新增交易侧绑定对象 `promotion_rule_binding`（`meta/schemas/promotion_rule_binding.yaml`，表 `promotion_rule_bindings`）：
  - 字段：`id, tenant_id, promotion_id (required), promotion_rule_id (required), priority, status, created_at/updated_at...`；
  - 唯一索引 `(tenant_id, promotion_id, promotion_rule_id)`；
  - relations：`promotion_rule_binding_to_promotion`（→ promotion，business_document）、`promotion_rule_binding_to_rule`（→ promotion_rule，N:1，application）；
  - 方向：交易侧绑定 → 主数据规则，合法。
- `promotion_rules.yaml`：删除 `promotion_id` 字段、relation、索引、value_help（`target_bo: promotion`）。
- 服务改造：`promotion_service.list_rules(promotion_id)` 改为经 binding 查询；`store_clearance_service` / `retail_transaction_service` 中读取 `promotion_id` 的路径统一改走 binding 或 promotion 侧 helper。
- 迁移与双写：`migration_windows.yaml` 条目 `md_dep_promotion_rule_reverse`：阶段 1 建表 + 回填（`INSERT ... SELECT promotion_id, id FROM promotion_rules WHERE promotion_id IS NOT NULL`）+ 双写 binding；阶段 2 读切 binding（dual_read 对比）；阶段 3 parity 全绿后删 `promotion_rules.promotion_id` 列（先 `legacy_registry` 标记 `legacy_readonly`）。

#### ② `rebate_accrual_calendar -> rebate_accrual`：反转（D-MTD-06）

- `rebate_accrual` 新增 `calendar_id`（nullable → 回填 → 必填），relation `rebate_accrual_to_calendar`（target `rebate_accrual_calendar`，cardinality N:1，enforcement application）；回填按 `(contract_id, period)` 匹配日历 `(contract_id, period_code)`。
- `rebate_accrual_calendar`：删除 `accrual_id` 字段、relation `rebate_accrual_calendar_to_accrual`（L341-348）、索引 `idx_...accrual_id`。
- 服务改造：`rebate_*_service` 中按 `accrual_id` 反查日历的逻辑改为读 `rebate_accrual.calendar_id`。
- 双写窗口 `md_dep_rebate_accrual_reverse`：双写 `rebate_accrual.calendar_id` 与旧 `accrual_id` → parity（每条 accrual 的 calendar_id 与旧 calendar.accrual_id 一致）→ 删旧列。

#### ③ `rebate_settlement_calendar -> rebate_settlement`：直接收口（D-MTD-06）

- `rebate_settlement` 已有 `calendar_id`（L92）及关系 → 无需反转。
- `rebate_settlement_calendar`：删除 `settlement_id` 字段、relation（L379）、索引；服务停止写入日历侧 `settlement_id`。
- 双写窗口 `md_dep_rebate_settlement_reverse`：仅 dual_read 校验 `rebate_settlement.calendar_id` 与旧日历侧 `settlement_id` 双向一致，随后删列。

#### ④ `supplier_qualification -> supplier_lifecycle_process`：降级 evidence_snapshot

- `source_process_id`：由 required 改为 nullable（字段保留，元数据 `readonly: true`、`snapshot_source` 或 `reference_kind` 语义由关系承载）；
- `revoked_by_process_id`：保持 nullable、`readonly: true`；
- 两条 relation 加 `reference_kind: evidence_snapshot`、`enforcement: application`、`on_delete: set_null`；
- 登记白名单 `sq_to_supplier_lifecycle_process`（owner masterdata.quality，expires_on 2027-06-30）；
- 删除服务中对来源流程的必填校验/级联逻辑（若有）；流程删除后资格记录保留且字段置空。

#### ⑤ `config_rule -> item_structure`：定性配置主数据，不反转

- `item_structure` 增加 `master_data_profile: {kind: configuration, domain: item, owner: masterdata.item, sharing: tenant}`（走 onboard 账本）；
- `config_rule -> item_structure` 变为配置→配置，合法；`configuration -> item_structure` 保持合法；
- 若后续确认 `item_structure` 为交易结果对象，再按 MD-DEP-02 反转（当前证据：含 status/valid_from/valid_to、被 configuration 主数据引用，定性为配置主数据）。

#### ⑥ `rebate_eligibility -> key_schema`：系统对象分类，不反转

- `key_schema` 声明 `system_object`（role=system_reference, readonly=false, write_owner=pricing, owner=masterdata.platform）；
- `rebate_eligibility -> key_schema` 命中 MD-TARGET-01 第二类，合法；
- 关系保持 `enforcement: application`（不新增 DB FK）。

### 4.4 `category` / `site` 处置（D-MTD-09）

#### site

- `supplier_qualification.yaml`：
  - 字段 `site_id`（保留列名）：移除 `relation_exempt_reason/owner/expiry`，增加 `reference_profile: supplier_site`（引用 `meta/config/location_domain.yaml` 已注册 profile）；
  - relation：`supplier_qualification_to_supplier_site`（target `location`，source_field `site_id`，target_field `id`，cardinality N:1，`enforcement: application`，`target_constraint: {field: location_type, value: supplier_site}`，与 profile 一致）；
  - 索引 `idx_...site_id` 保留。
- 服务：`quality_qualification_service` 的 scope_map `sites` 校验改读 location 的 `location_type=supplier_site`（已有语义一致，补充守卫/测试）。

#### category

- 新建参考主数据对象 `meta/schemas/qualification_category.yaml`：
  - `id: qualification_category`，`name: 资质品类`，`table_name: qualification_categories`；
  - 字段：`id, tenant_id, code (required, unique per tenant), name (required), description, status, sort_order, created_at/updated_at...`；
  - `master_data_profile: {kind: reference, domain: quality, owner: masterdata.quality, sharing: tenant}`（onboard 账本）；
  - 索引：unique `(tenant_id, code)`；relations：无（或租户内无外键）。
- `supplier_qualification.yaml`：
  - 字段 `category_id`（保留列名）：移除 `relation_exempt_*`；增加 relation `supplier_qualification_to_category`（target `qualification_category`，N:1，enforcement application）；
  - 索引保留。
- 迁移：
  1. 建表 + 从存量 `supplier_qualifications.category_id` 去重值与 `scope_map.groups` 中的 category_id 生成 `qualification_categories`（`code='QC-%s' % old_id`，`name='资质品类 %s' % old_id`），输出映射表 `migration_map.json` 供业务补名；
  2. 对不在映射中的非空 `category_id` 建 `LEGACY-<id>` 记录并列入 parity 待清理清单；
  3. 启用 relation 校验（application），删除 `relation_exempt_*` 字段元数据；
  4. 门禁 MD-TARGET-02 校验：`supplier_qualification` 无 `relation_exempt_*`、无悬空 target、所有非空 `category_id` 命中 `qualification_categories.id`。

### 4.5 规则与门禁（D-MTD-11）

新 pack：`id='masterdata_target'`，`module='meta.core.masterdata_target_contract'`，`runner='_run_masterdata_target_pack'`，`inputs='root'`，注册进 `DOMAIN_PACKS` 与 `REQUIRED_PACK_IDS`。

| 规则 | 级别 | 检查内容 | 数据来源 |
|---|---|---|---|
| MD-TARGET-01 | ERROR | 每个被主数据/配置对象引用的 target 必须命中三分类之一：`master_data_profile` / `system_object` / `masterdata_target_exemptions`（且豁免未过期）；未分类即 ERROR | schemas + exemptions 配置 |
| MD-TARGET-02 | ERROR | 悬空 target 必须为 0（target 必须存在）；`supplier_qualification` 不得残留 `relation_exempt_*` 的 category/site 豁免；category/site 关系必须指向真实对象并满足约束 | schemas + relation lint 输出 |
| MD-TARGET-03 | ERROR | `system_object` 声明完整性：role 合法、derived_view 必须 readonly+derived_from 存在+constraint 结构合法、system_reference 非只读必须有 write_owner、不得与 master_data_profile 并存、与 write_owners.readonly 一致、不得被写入入口声明（auto_crud/actions） | schemas |
| MD-TARGET-04 | ERROR | 豁免登记有效性：owner/reason(≥8)/expires_on 必填且未过期；豁免对象不得新增入向关系（存量豁免只减不增，新增即 ERROR） | exemptions 配置 + schemas |
| MD-DEP-01 | ERROR | 依赖方向：`master_data_profile` 对象的关系 target 若为 `business_document`/交易型 `business_object`（非配置/参考/主数据），必须为 `reference_kind: evidence_snapshot`，否则 ERROR | schemas + 对象分类（bo_category/semantics） |
| MD-DEP-02 | ERROR | `reference_kind: evidence_snapshot` 结构合法性：enforcement != database、on_delete=set_null、cascade_delete 否、字段 nullable 且 readonly、无业务型 role_constraint、白名单条目精确匹配且 owner/reason/expires_on 有效未过期 | schemas + whitelist 配置 |
| MD-DEP-03 | ERROR | 反向边清零：6 条已知边必须为"已反转/已收口/已降级/已定性"状态（以静态检查：源对象不得再有指向交易对象的普通关系；白名单条目必须对应真实 evidence_snapshot 关系；`migration_windows` 窗口过期未关闭即 ERROR） | schemas + whitelist + migration_windows |

实现要点：
- 规则元数据 `RULES` / `RULE_META` / `RULE_TITLES` / `ERROR_CODES` 与 org / item_location pack 同构；结构化 issue（object/relation/field/target/code/severity/message/hint）。
- `masterdata_meta_gate` 增加 MG-08 聚合 `ssot_lint` 的 `masterdata_target` pack 结果；pre-commit 仅阻断新增违规（存量入 `meta/config/masterdata_target_baseline.json` 带 owner/到期日，只降不升）。
- `ssot_lint` fast 模式对齐 `.pre-commit-config.yaml` 的 hook id（`masterdata-target`）。

### 4.6 单一事实元数据驱动派生链

```text
schema（master_data_profile / system_object / relations.reference_kind / snapshot_source）
  + meta/config/masterdata_scope.yaml（词表 + required_first_batch）
  + meta/config/masterdata_classification.yaml（决策账本）
  + meta/config/masterdata_target_exemptions.yaml（豁免）
  + meta/config/masterdata_reverse_dependency_whitelist.yaml（白名单）
  + meta/config/migration_windows.yaml（双写窗口）
        │
        ├─ meta/core/masterdata_target_contract.py → 规则/issue（供 ssot_lint pack）
        ├─ meta/core/declaration_schema.py / yaml_loader.py → 解析与结构校验
        ├─ meta/tools/masterdata_meta_gate.py → MG-08 聚合
        ├─ meta/tools/masterdata_relation_lint.py → 关系结构复用（不重复实现）
        ├─ meta/generated/masterdata_registry.json（onboard 重生成）
        └─ 服务/测试：promotion_service / rebate_*_service / quality_qualification_service /
           masterdata_snapshot_service / 回归测试，全部读同一元数据，不另写清单
```

禁止：在 Python 中硬编码"哪些对象是系统对象 / 哪些边是白名单 / 哪些是豁免"；所有判断经统一 resolver（`meta/core/masterdata_target_contract.py` 暴露 `classify_target()` / `is_system_object()` / `is_whitelisted()`）。

### 4.7 P2 历史字段收口契约（D-MTD-08）

1. **快照失效/刷新**：
   - `snapshot_source` 允许键扩展：`{object, field, via, sync, invalidation, ttl_seconds}`；`invalidation ∈ {read_through, on_write, ttl}`；
     - `read_through`：读路径实时解析主体（推荐用于 name/code 展示）；
     - `on_write`：主体写入时同事务/事件刷新快照；
     - `ttl`：定期刷新（需 `ttl_seconds`）。
   - 新增 `meta/services/masterdata_snapshot_service.py`：提供 `refresh_snapshot(object, id)` 与批量刷新入口；读取 schema `snapshot_source` 元数据驱动，不硬编码对象清单；提供 parity 审计（快照 vs 主体当前值）。
   - 现有标注对象（`customer_account.name`、`carrier.code/name`、`vendor_account.name`、`employee.name` 等）逐个补 `invalidation`；写入口已由身份规格收口，本轮只补刷新/失效与审计。
2. **未使用弱引用清理**：
   - `resource.external_worker_id` 及 relation `resource_to_external_worker`：扫描 `meta/services`、`meta/api` 消费者；无消费者 → `legacy_registry` 标记 `legacy_readonly` 并删除列/关系（按父规格"先登记后删除"）；有消费者 → 补精确关系/豁免与测试。
   - `work_definition_sequence`、序列号等其它外部引用按同一流程复核（列入 §9 附录 D 清单，逐项在 P2 出结论）。
3. **长期回归测试**：`meta/tests/` 新增 `test_masterdata_target_contract.py`（三分类/悬空/豁免/白名单/窗口）与 `test_masterdata_snapshot_contract.py`（invalidation/刷新/parity），纳入 `test.py` 回归集。

---

## 5. 实施任务

### P0：元数据契约 + 目标治理落定

- [ ] P0-1 `declaration_schema.py` / `models.py` / `yaml_loader.py` / `relation_contract.py` 扩展 `system_object`、`reference_kind`、`snapshot_source.invalidation`；`metadata_model_lint` 增加 L-M9/L-M10。
- [ ] P0-2 新建 `meta/core/masterdata_target_contract.py`（三分类 resolver + MD-TARGET-01..04 / MD-DEP-01..03）；注册 `ssot_lint.DOMAIN_PACKS['masterdata_target']` 与 `REQUIRED_PACK_IDS`；`masterdata_meta_gate` 聚合 MG-08；`.pre-commit-config.yaml` 增加 hook。
- [ ] P0-3 新建配置文件：`masterdata_target_exemptions.yaml`（空表起步）、`masterdata_reverse_dependency_whitelist.yaml`（先登记 ④）、`migration_windows.yaml`（空表起步）。
- [ ] P0-4 10 个 profile 目标用 `masterdata_onboard --reason ...` 落账本（§4.2）；重生成 `masterdata_registry.json`。
- [ ] P0-5 3 个 system_object 声明：`org_legal_entity`（derived_view org + constraint）、`line_type`（derived_view type_definition）、`key_schema`（system_reference + write_owner pricing）。
- [ ] P0-6 `supplier_qualification` category/site：site→location(supplier_site) 关系与 `reference_profile`；新建 `qualification_category` schema + 迁移映射；删除 `relation_exempt_*` 与旧悬空残留；`item_structure` 加 profile（⑤ 前提）。
- [ ] P0 出口：`ssot_lint --strict` 的 masterdata_target pack 0 ERROR（存量基线除外且已登记）；`masterdata_relation_lint --strict` 0 ERROR；`schema_lint --json` 通过；`masterdata_meta_gate --strict` 通过；`gen_specs_index` 无漂移。

### P1：反向边收口（双写窗口）

- [ ] P1-1 ④ `supplier_qualification` 两条 relation 降级 evidence_snapshot + 白名单 + 字段 readonly/nullable + 服务校验调整。
- [ ] P1-2 ③ `rebate_settlement_calendar` 删 `settlement_id`/relation/索引 + dual_read parity 窗口 + 服务停止写入。
- [ ] P1-3 ② `rebate_accrual` 增 `calendar_id` + 回填 + 关系 + 删日历侧 `accrual_id`/relation/索引 + 双写窗口。
- [ ] P1-4 ① 新增 `promotion_rule_binding` schema + 回填 + `promotion_rules` 删 `promotion_id`/relation/索引 + 服务切换 + 双写窗口。
- [ ] P1-5 ⑤ `config_rule` 无需改（`item_structure` 已在 P0-6 定性）；确认 `configuration -> item_structure` 合法。
- [ ] P1 出口：MD-DEP-01..03 0 ERROR；`migration_windows.yaml` 中所有窗口已 closed 或带有效 expires_on；parity 报告归档 `test_temp/`。

### P2：历史字段收口与长期回归

- [ ] P2-1 快照 `invalidation` 标注补齐 + `masterdata_snapshot_service.py` 刷新/审计 + 测试。
- [ ] P2-2 `resource.external_worker_id` 等未使用弱引用复核：无消费者登记 `legacy_registry` 并删除；有消费者补关系/豁免。
- [ ] P2-3 长期回归测试 `test_masterdata_target_contract.py` / `test_masterdata_snapshot_contract.py`；基线清零。
- [ ] P2 出口：父规格 §6 验收指标全部达成；父规格状态更新为"已完成"。

---

## 6. DDL / 兼容性 / 生成物

### 6.1 DDL 与迁移

| 变更 | 表/对象 | 兼容策略 |
|---|---|---|
| 新建 `promotion_rule_bindings` | 交易侧绑定 | 先建表→回填→双写→双读→删旧列 |
| `rebate_accruals.calendar_id` | 计提实例 | nullable→回填→必填（application）→删日历侧 `accrual_id` |
| `rebate_settlement_calendars.settlement_id` 删除 | 日历 | dual_read 窗口后删列 |
| 新建 `qualification_categories` | 参考主数据 | 建表→映射回填→启用 relation→删豁免 |
| `supplier_qualifications.source_process_id` 放宽 nullable | 资格记录 | 仅放宽约束，不删列 |
| `promotion_rules.promotion_id` 删除 | 促销规则 | 双写窗口 parity 后删列，先 `legacy_registry` 标记 |

所有 DDL 由 schema 生成器推导（`sync_schema`），禁止手写 SQL 迁移；schema 变更后跑 `python -m meta.tools.sync_schema --check --against snapshot` 与 `schema_lint --json`。

### 6.2 双写窗口与回滚

- 每条反转边在 `meta/config/migration_windows.yaml` 登记：`mode`（dual_write / dual_read / closed）、`rollback_switch`（控制参数名，供服务读取切换旧/新路径）、`parity_query`、`owner`、`expires_on`。
- 服务通过统一 helper 读取窗口配置（禁止各服务硬编码开关名）；窗口过期未 closed 由 MD-DEP-03 报 ERROR。
- 回滚：将 `mode` 置回 `dual_write` 并恢复旧列读取；因旧列在 closed 前不删除，回滚无损。

### 6.3 生成物

| 生成物 | 生成命令 | 校验 |
|---|---|---|
| `meta/generated/masterdata_registry.json` | `python -m meta.tools.masterdata_onboard ...` | `masterdata_meta_gate` |
| `meta/config/masterdata_scope.yaml` / `masterdata_classification.yaml` | 同上（工具写入，不手改） | `masterdata_meta_gate` |
| `meta/generated/schema_snapshot` / DDL | `python -m meta.tools.sync_schema` | `sync_schema --check --against snapshot` |
| `docs/specs/INDEX.md` | `python scripts/gen_specs_index.py` | pre-commit |
| 规则目录（如启用） | `python -m meta.tools.rule_catalog --write` | pre-commit |

---

## 7. 故障注入与测试矩阵

| # | 场景 | 预期 | 覆盖规则 |
|---|---|---|---|
| 1 | 主数据 relation target 未分类（无 profile/system_object/豁免） | MD-TARGET-01 ERROR | pack 单测 |
| 2 | relation target 不存在（悬空） | MD-TARGET-02 ERROR | 回归 |
| 3 | `supplier_qualification` 残留 `relation_exempt_reason` | MD-TARGET-02 ERROR | 回归 |
| 4 | `system_object.role=derived_view` 但 `readonly=false` | MD-TARGET-03 / L-M9 ERROR | 结构单测 |
| 5 | `derived_view` 缺 `derived_from` 或指向不存在对象 | MD-TARGET-03 ERROR | 结构单测 |
| 6 | 对象同时声明 `master_data_profile` 与 `system_object` | MD-TARGET-03 / L-M10 ERROR | 结构单测 |
| 7 | `system_object` 与 `write_owners.readonly` 冲突 | MD-TARGET-03 ERROR | 结构单测 |
| 8 | 豁免缺 owner/reason 或 expires_on 已过期 | MD-TARGET-04 ERROR | 单测 |
| 9 | 对豁免对象新增入向关系 | MD-TARGET-04 ERROR | 单测 |
| 10 | 主数据 relation target 为 business_document 且非 evidence_snapshot | MD-DEP-01 ERROR | pack 单测 |
| 11 | evidence_snapshot 声明 `enforcement: database` 或 `on_delete: cascade` | MD-DEP-02 ERROR | 单测 |
| 12 | evidence_snapshot 字段非 nullable 或未标 readonly | MD-DEP-02 ERROR | 单测 |
| 13 | evidence_snapshot 未登记白名单 / 白名单过期 | MD-DEP-02 ERROR | 单测 |
| 14 | 白名单条目指向不存在的关系或 target 不匹配 | MD-DEP-03 ERROR | 单测 |
| 15 | `migration_windows` 条目过期未 closed | MD-DEP-03 ERROR | 单测 |
| 16 | 反向边回填后 parity 不一致（promotion / accrual / settlement） | parity 脚本非零退出，阻断删列 | 迁移测试 |
| 17 | `rebate_settlement.calendar_id` 与旧日历 `settlement_id` 不一致 | dual_read parity 报错 | 迁移测试 |
| 18 | `supplier_lifecycle_process` 删除后 `supplier_qualification.source_process_id` 置空、资格保留 | 无级联删除、只读追溯 | 服务测试 |
| 19 | `qualification_category` 迁移：存量 category_id 全部命中映射；未知值生成 `LEGACY-<id>` 并列入 parity | 映射完整、门禁通过 | 迁移测试 |
| 20 | `site_id` 指向 `location_type != supplier_site` | target_constraint/守卫拒绝 | 守卫测试 |
| 21 | 快照 `invalidation=on_write` 主体改名后快照刷新；`ttl` 超期刷新；parity 一致 | 刷新服务测试 | 单测 |
| 22 | 未使用弱引用（external_worker_id）清理后无残留引用 | 静态扫描 0 引用 | 回归 |

---

## 8. 验收标准与命令

```text
python -m meta.tools.ssot_lint --strict
python -m meta.tools.masterdata_relation_lint --strict
python -m meta.tools.schema_lint --json
python -m meta.tools.masterdata_meta_gate --strict
python -m meta.tools.sync_schema --check --against snapshot
python -m meta.tools.declaration_gate
python d:\filework\test.py --root d:\filework\mgi-impl-worktree --file meta/tests/...（新增/受影响测试）
python scripts/gen_specs_index.py --check
```

验收指标：
- 悬空 target = 0；未分类目标 = 0（或仅剩带 owner/到期日的豁免且未过期）；
- 主数据→交易例外仅剩白名单内 evidence_snapshot（初始 1 条：④）；
- `supplier_qualification` 无 `relation_exempt_*`；category/site 关系指向真实对象；
- MD-TARGET-01..04 / MD-DEP-01..03 0 ERROR（基线清零）；
- 6 条反向边全部闭环（①反转、②反转、③收口、④降级、⑤定性、⑥分类）；
- 双写窗口全部 closed 或带有效 expires_on，parity 报告归档；
- `masterdata_meta_gate --strict`、`ssot_lint --strict`、`schema_lint --json` 通过；相关回归测试全绿。

---

## 9. 附录

### A. 目标对象处置全表（汇总）

见 §4.2。另：`org_legal_entity` 在 P1-1 组织关系规格中已明确关系目标统一 `target: org` + `target_constraint(org_kind=legal_entity)`；本规格仅补 `system_object` 声明，不新增以其为目标的 relation。

### B. 反向边处置全表（汇总）

| # | 边 | 处置 | 窗口 id | 关键变更 |
|---|---|---|---|---|
| ① | `promotion_rule -> promotion` | 反转（binding） | `md_dep_promotion_rule_reverse` | 新增 `promotion_rule_binding`；删 `promotion_rules.promotion_id` |
| ② | `rebate_accrual_calendar -> rebate_accrual` | 反转 | `md_dep_rebate_accrual_reverse` | `rebate_accrual.calendar_id`；删日历侧 `accrual_id` |
| ③ | `rebate_settlement_calendar -> rebate_settlement` | 直接收口 | `md_dep_rebate_settlement_reverse` | 删日历侧 `settlement_id`（settlement 已有 calendar_id） |
| ④ | `supplier_qualification -> supplier_lifecycle_process` | 降级 evidence_snapshot | 无（白名单） | 字段 readonly/nullable + 关系加 reference_kind + 白名单 |
| ⑤ | `config_rule -> item_structure` | 定性配置主数据 | 无 | `item_structure` 加 profile（configuration/item/masterdata.item/tenant） |
| ⑥ | `rebate_eligibility -> key_schema` | 系统对象分类 | 无 | `key_schema` 声明 system_object(system_reference) |

### C. `qualification_category` schema 草案

```yaml
id: qualification_category
name: 资质品类
table_name: qualification_categories
description: 供应商资质范围品类（参考主数据）
display_name_field: name
aspects: [audit_aspect]
master_data_profile:
  kind: reference
  domain: quality
  owner: masterdata.quality
  sharing: tenant
fields:
  - id: id
    type: uuid
    primary_key: true
  - id: tenant_id
    type: string
  - id: code
    type: string
    required: true
    unique: true
  - id: name
    type: string
    required: true
  - id: description
    type: text
  - id: status
    type: string
    default: active
  - id: sort_order
    type: integer
indexes:
  - id: uidx_qualification_category_tenant_code
    fields: [tenant_id, code]
    unique: true
relations: []
```

### D. 开放项（实施前需确认）

1. `qualification_category` 的 `code` 生成规则（`QC-<old_id>` 仅迁移占位，业务命名由 quality 域 owner 补齐）与 UI 菜单/权限码归属。
2. `promotion_rule_binding` 是否需要 `priority`/生效期字段（当前草案仅 priority + status，按促销域确认）。
3. `migration_windows.yaml` 中 `rollback_switch` 的控制参数读取入口（沿用 `meta/core/parameter_reader.py` 还是新建配置读取 helper），P1-1 前定案。
4. `resource.external_worker_id` 与 `work_definition_sequence` 等弱引用的业务消费者确认清单（P2-2 扫描输出后逐项落结论）。
5. `snapshot_source.invalidation` 对既有快照对象的默认值（建议存量未声明者默认 `on_write`，新对象默认 `read_through`），实施前与身份规格 owner 对齐。
