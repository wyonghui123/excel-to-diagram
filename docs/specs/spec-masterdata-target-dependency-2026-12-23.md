# 主数据引用目标治理与反向交易依赖收口规格（细化）

> 状态：已完成（P0/P1/P2 已实施，2026-12-23；v1.2，按「单一事实与元数据规范」两轮重审修订，见 §2.5/§2.6 与 §3 D-MTD-13..27）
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
1. 收口父规格剩余两项：P1-3 引用目标治理（MD-TARGET-01..03）与 P2 反向交易依赖/历史字段收口（MD-DEP-01..03）。
2. 被主数据引用的对象必须命中三分类（MD-TARGET-01）：a) master_data_profile（kind/domain/owner/
   sharing）+ required_first_batch + classification 账本；b) 系统对象 system_object；
   c) 豁免 masterdata_target_domain.yaml#exemptions（owner/reason/expires_on/decision_ref）。
3. system_object 键（D-MTD-02/D-MTD-15）：{role, derived_from, constraint, owner, write_owner, reason}；
   derived_view（org_legal_entity/line_type）只读、derived_from/constraint 与 view_definition/
   base_objects 一致；system_reference（key_schema）写入仅限 write_owner 域；
   readonly 不落键、由统一 resolver 派生，write_owners 存在时校验一致（单一事实）。
4. 元数据键必须登记消费者（D-MTD-14/D-MTD-21）：system_object(.role 等) / reference_kind /
   snapshot_source.invalidation 登记 declaration_consumers；补登既有 snapshot_source；
   gate 做 KNOWN_KEYS↔CONSUMERS 双向完备校验（缺一即失败）。
5. 目标对象落定（P1-3，走 masterdata_onboard --reason 写账本）：
   tax_classification=reference/finance；region=reference/platform_reference/shared；
   storage_condition=reference/warehouse；type_definition=configuration/platform_reference；
   uom_group=reference/finance；expense_category=configuration/finance；person_profile=core/party；
   party_relation=core/party；address=reference/platform_reference；party_address=business/party；
   org_legal_entity=system_object(derived_view org)；line_type=system_object(derived_view
   type_definition，修正父规格文字 D-MTD-07)；key_schema=system_object(system_reference)。
6. 悬空关系清零（MD-TARGET-02）：supplier_qualification.site_id 字段只声明
   reference_profile: supplier_site（profile 唯一真源 location_domain.yaml，禁止内联值域 D-MTD-18）；
   category_id → 新建参考对象 qualification_category（reference/quality/masterdata.quality/tenant）
   + 存量迁移映射；删除两字段 relation_exempt_*（原到期 2027-06-30）与旧悬空 relations。
7. 依赖方向（MD-DEP-01）：主数据只引用 master/reference/configuration；主数据→交易对象 ERROR，
   唯一例外 reference_kind: evidence_snapshot。
8. evidence_snapshot（D-MTD-03/D-MTD-17，MD-DEP-02）：结构约束单点在 relation_contract
   （enforcement != database、on_delete: set_null、nullable+readonly、无业务型 role_constraint），
   pack 复用不重复实现；策略层校验命中 evidence_snapshots 配置条目；不级联删除。
9. 6 条反向边（P2，D-MTD-04）：① promotion_rule→promotion 反转（新增交易侧
   promotion_rule_binding，仅外键+priority/status）；② rebate_accrual_calendar→rebate_accrual
   反转（rebate_accrual 增 calendar_id）；③ rebate_settlement_calendar→rebate_settlement 直接删
   日历侧 settlement_id（settlement 已有 calendar_id）；④ supplier_qualification→
   supplier_lifecycle_process 先评估反转，仅合规留痕才降级 evidence_snapshot（D-MTD-24）；
   ⑤ item_structure 定性 configuration 主数据（configuration/item/masterdata.item/tenant），
   不反转；⑥ key_schema 声明 system_object，不反转。
10. 单一配置真源（D-MTD-13/D-MTD-22）：meta/config/masterdata_target_domain.yaml 承载 exemptions /
    evidence_snapshots / migration_windows / snapshot_defaults（version+封闭键+条目 decision_ref），
    由 masterdata_target_contract 统一解析；禁止另写清单或默认值。
11. 新门禁 pack masterdata_target（meta/core/masterdata_target_contract.py）：MD-TARGET-01..05 +
    MD-DEP-01..03；不硬编码已知边清单；生成物 masterdata_target_graph.json 供规则/影响分析消费
    （D-MTD-20）；到期前 30/60 天 WARN + masterdata_target_report.json（D-MTD-23）；
    masterdata_meta_gate 仅聚合 pack 输出（MG-08）；存量入 masterdata_baselines.yaml（D-MTD-16）。
12. 双写窗口：条目声明 legacy/new 引用 + mode + rollback_switch + parity_metrics + archive_path
    + owner/expires_on；parity 由 legacy_registry/关系元数据派生参数化检查，禁止手写 SQL；
    rollback_switch 统一走 meta/core/parameter_reader.py（D-MTD-26/D-MTD-27）。
13. P2 历史字段（D-MTD-08）：snapshot_source 增 invalidation（默认值由 snapshot_defaults 声明）；
    新增 masterdata_snapshot_service（登记消费者）；复核 resource.external_worker_id 等弱引用；建长期回归测试。
14. 验收：悬空 target 0；未分类目标 0；主数据→交易例外仅 evidence_snapshots；category/site
    豁免清零；location_domain profile 无僵尸（MD-TARGET-05）；MD-TARGET/MD-DEP 0 ERROR；
    masterdata_meta_gate --strict 与 declaration gate 通过。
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

### 2.5 单一事实与元数据规范审视发现（v1.1）

按父规格「单一事实元数据模型驱动」红线（声明单点、键→消费者可导入、生成物注册表+漂移门禁、禁止平行清单/SQL/默认值）复审初稿 v1.0，发现并修订如下：

| # | 初稿问题 | 违反原则 | 修订 |
|---|---|---|---|
| F1 | `site_id` 同时写 `reference_profile: supplier_site` 与 relation `target_constraint: {field: location_type, value: supplier_site}` | 值域双写；LOC-REL-01 禁止内联值域，profile 唯一真源 `location_domain.yaml`（先例：`vendor_account.yaml` L362） | 只保留字段 `reference_profile`；relation 由 resolver 派生校验（D-MTD-18） |
| F2 | 新增键 `system_object`、`reference_kind`、`snapshot_source.invalidation` 未登记消费者 | 元数据键必须注册 consumers 并可导入验证；当前 `snapshot_source` 亦未登记（存量缺口） | 登记 `declaration_consumers.CONSUMERS` + declaration gate/consumer 测试（D-MTD-14） |
| F3 | `system_object.readonly` 与 `write_owners.readonly` 双写同一事实 | 同一事实两处声明、靠校验维持一致 | `system_object` 不落 `readonly`，resolver 派生；`write_owners` 存在时校验一致（D-MTD-15） |
| F4 | 新建 `masterdata_target_baseline.json` | 已有统一基线 `meta/config/masterdata_baselines.yaml`（key/owner/reason/expires_on/approved_by/decision_ref + growth_issues 只减不增） | 复用既有基线并新增 `masterdata_target` 段，禁止平行基线（D-MTD-16） |
| F5 | 新建 3 份配置文件（exemptions/whitelist/migration_windows） | 现有域策略惯例为单文件（`location_domain.yaml`/`org_domain.yaml`/`identity_domain.yaml`）；`snapshot` 默认值若写代码则成隐式真源 | 合并为 `masterdata_target_domain.yaml`（含 `snapshot_defaults`），统一 resolver（D-MTD-13） |
| F6 | `migration_windows.parity_query` 在 YAML 内写 SQL 字符串 | 违反 item_location 先例「自动生成只读参数化检查，不手写重复 parity SQL」 | 窗口只声明 edge/legacy 引用+mode+rollback_switch；parity 由 `legacy_registry`/关系元数据派生（D-MTD-16） |
| F7 | MD-DEP-03 在规则代码中列「6 条已知边」 | 禁止代码硬编码清单 | 规则改为通用方向+配置白名单+窗口有效性；6 条边仅是 P1 迁移任务（D-MTD-17） |
| F8 | pack 与 `masterdata_meta_gate` 可能各自实现同一校验 | 同一规则两处实现 | 结构约束单点在 `relation_contract`/`declaration_schema`；pack 只做策略层并复用输出；gate 只聚合（D-MTD-17） |
| F9 | `qualification_category` 草案手写公共列/唯一性/权限，未提权限种子 | 新 profile 对象漏权限种子会触发 MG-04（`masterdata_baselines.yaml` 已有 pack_spec 先例） | 草案只列业务字段，公共列/aspects/权限种子/菜单/DDL/registry 由既有模板与 `masterdata_onboard` 派生（D-MTD-19） |
| F10 | `system_object.constraint` 与对象 `view_definition`/`base_objects` 可能双写 | 视图切片定义两处真源 | resolver 校验 `derived_from`/`constraint` 与视图元数据一致（D-MTD-18） |

### 2.6 第二轮审视发现（v1.2，结合头部产品对标）

> 输入：[research-masterdata-target-governance-head-products-2026-12-23.md](research-masterdata-target-governance-head-products-2026-12-23.md) §3 R-1..R-10。

| # | 问题 | 违反原则 | 修订 |
|---|---|---|---|
| F11 | 目标依赖关系无统一生成物，规则、影响分析、测试各自重算 | 依赖图应单点派生（dbt lineage / CMDB 关系图） | 新增生成物 `meta/generated/masterdata_target_graph.json` + 漂移门禁，规则只消费它（D-MTD-20） |
| F12 | 消费者登记只要求“新键补登”，存量键漏登不会被发现（`snapshot_source` 即先例） | 键→消费者必须双向可验证 | declaration gate 做 `KNOWN_KEYS ↔ CONSUMERS` 双向完备校验（D-MTD-21） |
| F13 | 域策略条目只要求 owner/reason/expires_on，缺审批依据（基线已有 `decision_ref`） | 同一治理语义两套字段要求 | `masterdata_target_domain.yaml` 所有条目统一必填 `decision_ref`（D-MTD-22） |
| F14 | 到期治理只在过期后 ERROR，无到期前预警与汇总视图 | 头部产品均为到期前提示 + 健康看板 | 到期前 30/60 天 WARN；新增 `masterdata_target_report.json` 健康报告生成物（D-MTD-23） |
| F15 | ④ `supplier_qualification -> supplier_lifecycle_process` 直接定为 evidence_snapshot，未先评估反转 | 快照应是最后手段，否则反向边永久化 | P1-1 先评估反转（流程 → 资格），仅合规留痕才降级快照（D-MTD-24） |
| F16 | `location_domain.yaml` 的 profile 无“被引用/存在性”闭合校验，可能出现僵尸 profile 或引用不存在 profile | 声明单点需闭合校验 | 新增 MD-TARGET-05：被引用 profile 必须存在，且每个 profile 至少被一条关系/字段引用（D-MTD-25） |
| F17 | 双写窗口只校验存在性/过期，缺 parity 指标、归档与 closed 关闭动作；旧字段窗口期可能仍可写 | 迁移窗口必须可度量、可回滚、到期真关闭 | 窗口强制 `parity_metrics`/`archive_path`；closed 条件含旧列删除 + `legacy_registry` 清理；窗口期旧字段 `legacy_readonly` 且无写入入口（D-MTD-26） |
| F18 | `rollback_switch` 读取入口未定（附录 D 第 3 项），存在各服务各写读取逻辑的风险 | 控制参数应单点读取 | 统一走 `meta/core/parameter_reader.py`（项目既有控制参数单点），关闭该开放项（D-MTD-27） |

---

## 3. 决策记录

| 决策 | 结论 | 理由 |
|---|---|---|
| D-MTD-01 | 目标对象三分类机器化：`master_data_profile`（正式对象）/ `system_object`（系统对象）/ `meta/config/masterdata_target_domain.yaml#exemptions`（豁免）；三者互斥且必须命中其一 | 父规格 MD-TARGET-01 的直接落地；避免"口头分类" |
| D-MTD-02 | 新增顶层元数据键 `system_object: {role, derived_from, constraint, owner, write_owner, reason}`；`role ∈ {derived_view, system_reference}`；`readonly` 不落键、由 resolver 派生（D-MTD-15） | 视图/系统参考对象不能加 `master_data_profile`（会误导主数据治理/UI/导入），需要独立、可校验的声明键 |
| D-MTD-03 | 关系新增键 `reference_kind`，值仅 `evidence_snapshot`；结构约束单点在 `relation_contract`（`enforcement != database`、`on_delete: set_null`、nullable、字段 readonly、无业务型 `role_constraint`），策略层由 pack 校验 `masterdata_target_domain.yaml#evidence_snapshots` 命中/未过期（D-MTD-17） | 把 MD-DEP-03 从文字变成可校验契约，防止"降级"变成永久反向后门 |
| D-MTD-04 | 6 条反向边逐条处置：①②反转、③直接收口、④降级 evidence_snapshot、⑤定性 `item_structure` 为配置主数据、⑥声明 `key_schema` 为 system_reference | 每条边按"交易→主数据"默认方向与最小改动原则定案 |
| D-MTD-05 | `promotion_rule → promotion` 反转采用新增交易侧绑定对象 `promotion_rule_binding`（promotion_id × promotion_rule_id，N:M），不把多规则塞进 promotion 单列 | 现状 promotion→rules 为 1:N 且促销活动可能复用规则；单列 `rule_id` 无法承载多规则，绑定对象方向为交易→主数据，合法且可扩展 |
| D-MTD-06 | `rebate_accrual` 新增 `calendar_id`（nullable→回填→必填，application 约束）完成②反转；③直接删日历侧 `settlement_id`（结算单已有 `calendar_id`） | 与结算单既有结构对齐，保持"实例引用日历"同一语义 |
| D-MTD-07 | `line_type` 归 `system_object(derived_view, derived_from: type_definition)`，偏离父规格 §2.4 表格"纳入配置主数据"的文字；`type_definition` 才纳入 configuration profile | `line_type` 是 `type_definitions` 的视图切片、`auto_crud: false`，不可独立写入；记录偏离避免两个对象平行承载同一配置 |
| D-MTD-08 | P2 快照收口：`snapshot_source` 增加 `invalidation: read_through \| on_write \| ttl`（可选 `ttl_seconds`），并新增统一刷新服务入口 `meta/services/masterdata_snapshot_service.py`；未消费的弱引用（如 `resource.external_worker_id`）无消费者则登记 `legacy_registry` 并删除，有消费者则补精确关系/豁免 | 父规格 P2 要求"补 snapshot 规范与失效逻辑、清理未使用引用" |
| D-MTD-09 | `supplier_qualification.site_id` 指向 `location` + `reference_profile: supplier_site`（列名保留 `site_id` 兼容）；`category_id` 新建参考对象 `qualification_category`（reference/quality/masterdata.quality/tenant） | scope_map 语义为供应商站点与资质品类；保留列名降低 API/DDL 破坏 |
| D-MTD-10 | （被 D-MTD-13 合并）豁免与白名单统一放 `meta/config/`，最终合并为单文件 `masterdata_target_domain.yaml`；均由 pack 校验 owner/reason/expires_on | 元数据单点声明，禁止 Python 硬编码清单（父规格 MD-META 红线）；保留本行作审计轨迹 |
| D-MTD-11 | 门禁以独立 ssot pack `masterdata_target` 实现（`meta/core/masterdata_target_contract.py`），注册进 `ssot_lint.DOMAIN_PACKS` 与 `REQUIRED_PACK_IDS`，并由 `masterdata_meta_gate` 聚合；pre-commit 只阻断新增违规 | 与 org / identity / item_location 同构，避免塞进已有 pack 造成规则耦合 |
| D-MTD-12 | 父规格 §2.4 表格与附录 A.3 不删改历史文字，仅在本细化规格 §4.2/§9 给出最终定案并在父规格 P1-3/P2 处补链接 | 保留审计轨迹，冲突时以本规格 §4 为准 |
| D-MTD-13 | 配置合并为单文件 `meta/config/masterdata_target_domain.yaml`（`exemptions` / `evidence_snapshots` / `migration_windows` / `snapshot_defaults`），由 `masterdata_target_contract` 统一解析 | 对齐既有域策略单文件惯例；`snapshot` 默认值入配置而非代码隐式真源 |
| D-MTD-14 | 新元数据键必须登记 `meta/core/declaration_consumers.py` 的 `CONSUMERS` 并补 declaration gate/consumer 测试；同时补登既有 `snapshot_source` | 元数据键→消费者可导入验证是父规格 MD-META 红线 |
| D-MTD-15 | `system_object` 不落 `readonly` 键；由 resolver 派生（`derived_view`⇒true；`system_reference`⇒无 `write_owner` 时 true），对象存在 `write_owners` 时校验一致 | 消除同一事实两处声明；`write_owners` 继续作为表级写入口元数据 |
| D-MTD-16 | 存量基线复用 `meta/config/masterdata_baselines.yaml`（新增 `masterdata_target` 段，含 approved_by/decision_ref，只减不增）；parity 检查由 `legacy_registry`/关系元数据自动派生，禁止配置内写 SQL | 禁止平行基线/手写 parity SQL，复用既有 growth_issues 机制 |
| D-MTD-17 | 职责分层：结构约束单点在 `relation_contract`/`declaration_schema`；pack 只做策略层（目标分类/方向/白名单/窗口）并复用结构校验输出；`masterdata_meta_gate` 仅聚合 pack 输出；规则不硬编码已知边清单 | 避免同一规则多处实现、避免硬编码清单 |
| D-MTD-18 | `site_id` 仅字段声明 `reference_profile: supplier_site`，relation 不内联 `target_constraint` 值域（resolver 派生校验）；`system_object.derived_from`/`constraint` 必须与对象 `view_definition`/`base_objects` 一致 | 值域/视图定义单一真源，禁止双写 |
| D-MTD-19 | 新 profile 对象（如 `qualification_category`）治理生成物必须完整：schema 模板（业务字段）+ `masterdata_onboard` 账本 + 权限种子/菜单 + registry/DDL 生成；MG-04 缺权限种子不允许合入 | 新 profile 对象缺权限种子会直接触发 MG-04（`pack_spec` 存量先例） |
| D-MTD-20 | 新增生成物 `meta/generated/masterdata_target_graph.json`（节点：object→分类/owner/readonly 派生值；边：source→target、cardinality、enforcement、reference_kind、是否 evidence_snapshot、窗口状态），由 `masterdata_target_contract` 生成，注册进生成物注册表并加漂移门禁；MD-TARGET-01 / MD-DEP-01..03 与影响分析只消费该图 | 依赖图单点派生（dbt lineage / CMDB 关系图），避免规则与测试各自重算导致漂移 |
| D-MTD-21 | declaration gate 增加双向完备校验：`KNOWN_KEYS`（含嵌套键）⊆ 有消费者，且 `CONSUMERS` 中引用的键 ⊆ `KNOWN_KEYS`；缺一即失败 | 只要求“新键补登”无法发现存量漏登（`snapshot_source` 即实例） |
| D-MTD-22 | `masterdata_target_domain.yaml` 所有条目（exemptions / evidence_snapshots / migration_windows）统一必填 `decision_ref`，与 `masterdata_baselines.yaml` 审批字段同构；文件带 `version: 1` 且键封闭 | 同一治理语义两套字段要求；reason 不能自证 |
| D-MTD-23 | 到期治理分级：`expires_on` 前 30/60 天输出 WARN，过期后 ERROR；新增生成物 `meta/generated/masterdata_target_report.json`（分类计数、未分类、即将到期、未消费键、开放窗口）供门禁与评审共用 | 头部产品（CMDB health / EDM validation report）均前移预警并出单页报告 |
| D-MTD-24 | ④ 处置顺序：先评估把 `supplier_lifecycle_process` 改为引用 `supplier_qualification`（反转）的可行性；仅当合规要求保留来源单据时才降级 evidence_snapshot；若降级，字段不得参与业务校验/写路径 | 快照是最后手段（Reltio Interaction / SAP 单据流方向） |
| D-MTD-25 | 新增 MD-TARGET-05（ERROR）：`reference_profile` 必须存在于 `location_domain.yaml`，且 `location_domain.yaml` 每个 profile 至少被一条关系/字段引用（禁止僵尸 profile）；本校验单点在 pack，`location_domain` 校验器复用同一函数 | 声明单点需闭合校验，防僵尸/悬空 profile |
| D-MTD-26 | 双写窗口条目强制 `parity_metrics`（如行数一致/空值/孤儿数）与 `archive_path`；`closed` 前必须满足：旧列已删除、`legacy_registry` 条目已移除、parity 报告已归档；窗口期旧字段 `legacy_readonly` 且无写入入口（静态校验 auto_crud/actions 与 service 写入点） | 迁移窗口必须可度量、可回滚、到期真关闭（S/4 cockpit / EDM validation） |
| D-MTD-27 | `rollback_switch` 统一通过 `meta/core/parameter_reader.py` 读取，窗口读取接口由 `masterdata_target_contract` 暴露；禁止各服务自行读取参数或硬编码开关名 | 控制参数单点读取（附录 D 第 3 项关闭） |

---

## 4. 契约与规则设计

### 4.1 元数据契约扩展

#### 4.1.1 顶层键 `system_object`（D-MTD-02 / D-MTD-15）

```yaml
system_object:
  role: derived_view            # derived_view | system_reference（必填）
  derived_from: org             # role=derived_view 必填（源对象 id，须与 view_definition/base_objects 一致）
  constraint:                   # 可选：视图切片条件（字段+值，须与源对象字段枚举一致）
    field: org_kind
    value: legal_entity
  owner: masterdata.organization # 治理 owner（必填）
  # write_owner: pricing        # 仅 role=system_reference 且允许写入时填写（决定 readonly 派生值）
  reason: "orgs 的 legal_entity 切片视图，不可写"   # 必填，≥8 字符
```

允许键（`declaration_schema.KNOWN_KEYS['system_object']`）：
`role, derived_from, constraint, owner, write_owner, reason`。
**不落 `readonly` 键**（D-MTD-15）：只读性由统一 resolver 派生——`derived_view` ⇒ `readonly=true`；`system_reference` ⇒ `readonly = (write_owner is None)`。对象若另有 `write_owners`，resolver 校验 `write_owners.readonly` 与派生值一致（`write_owners` 继续作为表级写入口元数据真源）。

约束：
- `role=derived_view`：`derived_from` 必须存在且为已注册 schema；`constraint` 若存在则 `{field, value|values}` 且字段/枚举值必须存在于源对象 schema；`derived_from`/`constraint` 必须与对象既有 `view_definition`/`base_objects` 一致（D-MTD-18，视图定义单一真源）；对象必须 `object_type: view` 或 `auto_crud: false`；不得同时有 `master_data_profile`。
- `role=system_reference`：对象不得 `object_type: view`；非只读（即需要写入）时必须提供 `write_owner`。
- 三分类互斥：`master_data_profile`、`system_object`、`masterdata_target_domain.yaml#exemptions` 不得同时命中同一对象。

改动清单：
| 文件 | 改动 |
|---|---|
| `meta/core/declaration_schema.py` | `KNOWN_KEYS` 增加 `system_object`；新增 `'system_object'` 键集合校验；字段 `snapshot_source` 允许键增加 `invalidation`、`ttl_seconds` |
| `meta/core/models.py` | `MetaObject` 增加 `system_object: Dict[str, Any]` |
| `meta/core/yaml_loader.py` | 解析 `system_object` 与 `snapshot_source.invalidation` |
| `meta/core/declaration_consumers.py` | 登记 `system_object` / `system_object.role` / `system_object.derived_from` / `system_object.constraint` / `system_object.owner` / `system_object.write_owner` / `reference_kind` / `snapshot_source` / `snapshot_source.invalidation` 的消费者（resolver、metadata_model_lint、target pack、snapshot service） |
| `meta/core/relation_contract.py` | `RELATION_KEYS` 与 `relation_item` 增加 `reference_kind`；新增枚举校验 `REFERENCE_KIND_VALUES = ('evidence_snapshot',)`；evidence_snapshot 结构约束在此单点实现 |
| `meta/core/masterdata_target_contract.py` | 统一 resolver：`classify_target()` / `is_system_object()` / `is_readonly()` / `is_whitelisted()` / `load_domain_config()`；只读派生与视图一致性校验 |
| `meta/tools/metadata_model_lint.py` | 新增 `L-M9`（system_object 结构与一致性）、`L-M10`（三分类互斥）；复用 resolver，不另写判断 |
| `meta/tools/masterdata_meta_gate.py` | 仅聚合新 pack 输出（MG-08），不重复实现规则 |
| `meta/tests/...` | declaration gate / consumer 可导入测试覆盖上述新键（D-MTD-14） |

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

职责分层（D-MTD-17）：
- **结构约束（单点）**：`meta/core/relation_contract.py` 校验 `reference_kind` 枚举与结构（第 1–4 条），`declaration_schema` 校验键合法性；pack 直接复用其输出，不重复实现。
- **策略约束（pack）**：MD-DEP-02 校验第 5–6 条（配置白名单命中/过期、目标与来源对象分类）。
- **语义边界**：`reference_kind: evidence_snapshot` 是**关系级来源单据追溯**；`snapshot_source` 是**字段级身份展示快照**（主体 name/code 投影），二者不是同一事实，不得互相替代或互写。

强制约束（MD-DEP-02）：
1. `enforcement` 不得为 `database`（`application` 或 `virtual`）；
2. `on_delete` 必须 `set_null`，`cascade_delete` 必须为 false/缺省；源字段必须 nullable；
3. 源字段元数据必须 `readonly: true`（禁止业务更新写回）；
4. 不得声明业务校验型 `role_constraint`；`target_constraint` 仅允许展示过滤语义（若存在不得阻断写入）；
5. 必须命中 `meta/config/masterdata_target_domain.yaml#evidence_snapshots` 条目（source_object + relation + target 精确匹配），条目含 `owner`、`reason`（≥8 字符）、`expires_on`（未过期）、`decision_ref`（D-MTD-22）；
6. 目标对象必须存在且为交易/单据对象；来源对象必须为已 profile 的主数据/配置对象。

#### 4.1.3 单一域策略配置（D-MTD-13）

`meta/config/masterdata_target_domain.yaml`（唯一真源，由 `masterdata_target_contract.load_domain_config()` 统一解析；禁止再建平行配置文件，禁止在 Python/服务/测试中硬编码）：

```yaml
version: 1
# MD-TARGET-01 第三类：对象级豁免（owner + reason + 到期复核日）
exemptions: []
# 示例：
# - object: some_legacy_lookup
#   owner: masterdata.platform
#   reason: "仅历史只读展示，无写入入口"
#   expires_on: 2027-06-30
#   decision_ref: "D-XXX"

# MD-DEP-03：evidence_snapshot 白名单（source_object + relation + target 精确匹配）
evidence_snapshots:
  - id: sq_to_supplier_lifecycle_process
    source_object: supplier_qualification
    relation: supplier_qualification_to_supplier_lifecycle_process
    target: supplier_lifecycle_process
    reference_kind: evidence_snapshot
    owner: masterdata.quality
    reason: "资格记录的来源/撤销流程仅作审计追溯，不反向驱动资格生命周期"
    expires_on: 2027-06-30
    decision_ref: "D-MTD-04/D-MTD-24"

# 双写窗口：只声明 legacy 字段引用与开关，不写 SQL；parity 由 legacy_registry/关系元数据派生
migration_windows: []
# 示例：
# - id: md_dep_promotion_rule_reverse
#   legacy_ref: promotion_rule.promotion_id
#   new_ref: promotion_rule_binding.(promotion_id, promotion_rule_id)
#   mode: dual_write          # dual_write | dual_read | closed
#   rollback_switch: md_dep_promotion_rule_reverse   # 经 parameter_reader 读取（D-MTD-27）
#   parity_metrics: [row_count_diff, null_new_ref, orphan_legacy]   # D-MTD-26
#   archive_path: test_temp/parity/md_dep_promotion_rule_reverse.json
#   owner: masterdata.retail
#   expires_on: 2027-03-31
#   decision_ref: "D-MTD-05"

# snapshot_source.invalidation 缺省策略（不写代码隐式默认）
snapshot_defaults:
  existing_objects: on_write    # 存量已标注快照对象
  new_objects: read_through     # 新增快照对象
```

配置自身校验（`masterdata_target_contract`）：条目键封闭集合校验；`owner`/`reason`(≥8)/`expires_on`/`decision_ref` 必填（D-MTD-22）；`legacy_ref`/`new_ref` 必须指向真实 schema 字段/关系；`rollback_switch` 命名规则 `md_dep_*` 且读取入口唯一为 `meta/core/parameter_reader.py`（D-MTD-27）；`migration_windows` 条目必填 `parity_metrics`/`archive_path`，`mode=closed` 时校验旧列已删、`legacy_registry` 条目已移除、归档报告存在（D-MTD-26）；`expires_on` 前 30/60 天 WARN、过期后 ERROR（D-MTD-23）。

### 4.2 目标对象处置矩阵（P1-3 定案）

| 目标对象 | 分类 | kind / domain / owner / sharing | 说明与动作 |
|---|---|---|---|
| `tax_classification` | profile | reference / finance / masterdata.finance / tenant | `masterdata_onboard --reason ...` |
| `region` | profile | reference / platform_reference / masterdata.platform / shared | 平台共享区域字典（先例：`reason_code` shared） |
| `storage_condition` | profile | reference / warehouse / masterdata.warehouse / tenant | 仓储参考数据 |
| `type_definition` | profile | configuration / platform_reference / masterdata.platform / tenant | 文档/类型定义源 |
| `line_type` | system_object | role=derived_view, derived_from=type_definition, owner=masterdata.platform（readonly 由 resolver 派生为 true，不落键） | 视图切片，不可写（D-MTD-07 偏离记录） |
| `uom_group` | profile | reference / finance / masterdata.finance / tenant | 与 `uom`（reference/finance）同域 |
| `expense_category` | profile | configuration / finance / masterdata.finance / tenant | 费控配置主数据 |
| `person_profile` | profile | core / party / masterdata.party / tenant | 身份链核心（与 party 1:1） |
| `party_relation` | profile | core / party / masterdata.party / tenant | party 关系实例核心 |
| `address` | profile | reference / platform_reference / masterdata.platform / tenant | 共享地址实体（唯一"地"入口，MD-LOC-02） |
| `party_address` | profile | business / party / masterdata.party / tenant | party 地址角色桥接（唯一角色入口） |
| `org_legal_entity` | system_object | role=derived_view, derived_from=org, constraint `{field: org_kind, value: legal_entity}`, owner=masterdata.organization（readonly 派生为 true） | 遵循 MD-ORG-02，关系不得以其为目标 |
| `key_schema` | system_object | role=system_reference, write_owner=pricing, owner=masterdata.platform（存在 write_owner ⇒ readonly 派生为 false） | 定价匹配键系统对象；主数据侧只读引用 |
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
- 迁移与双写：`meta/config/masterdata_target_domain.yaml#migration_windows` 条目 `md_dep_promotion_rule_reverse`：阶段 1 建表 + 回填（`INSERT ... SELECT promotion_id, id FROM promotion_rules WHERE promotion_id IS NOT NULL`）+ 双写 binding；阶段 2 读切 binding（dual_read 对比）；阶段 3 parity 全绿后删 `promotion_rules.promotion_id` 列（先 `legacy_registry` 标记 `legacy_readonly`）。

#### ② `rebate_accrual_calendar -> rebate_accrual`：反转（D-MTD-06）

- `rebate_accrual` 新增 `calendar_id`（nullable → 回填 → 必填），relation `rebate_accrual_to_calendar`（target `rebate_accrual_calendar`，cardinality N:1，enforcement application）；回填按 `(contract_id, period)` 匹配日历 `(contract_id, period_code)`。
- `rebate_accrual_calendar`：删除 `accrual_id` 字段、relation `rebate_accrual_calendar_to_accrual`（L341-348）、索引 `idx_...accrual_id`。
- 服务改造：`rebate_*_service` 中按 `accrual_id` 反查日历的逻辑改为读 `rebate_accrual.calendar_id`。
- 双写窗口 `md_dep_rebate_accrual_reverse`：双写 `rebate_accrual.calendar_id` 与旧 `accrual_id` → parity（每条 accrual 的 calendar_id 与旧 calendar.accrual_id 一致）→ 删旧列。

#### ③ `rebate_settlement_calendar -> rebate_settlement`：直接收口（D-MTD-06）

- `rebate_settlement` 已有 `calendar_id`（L92）及关系 → 无需反转。
- `rebate_settlement_calendar`：删除 `settlement_id` 字段、relation（L379）、索引；服务停止写入日历侧 `settlement_id`。
- 双写窗口 `md_dep_rebate_settlement_reverse`：仅 dual_read 校验 `rebate_settlement.calendar_id` 与旧日历侧 `settlement_id` 双向一致，随后删列。

#### ④ `supplier_qualification -> supplier_lifecycle_process`：先评估反转，其次降级 evidence_snapshot（D-MTD-24）

- **先决评估（P1-1 第一步）**：确认 `supplier_lifecycle_process` 能否反向引用 `supplier_qualification`（流程是交易/单据侧，持有 `qualification_id`，资格侧两字段与两条 relation 直接删除）；若流程状态机/合规留痕要求"资格记录自证来源流程"，再进入下面的快照方案，并在决策账本记录评估结论。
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

- `key_schema` 声明 `system_object`（role=system_reference, write_owner=pricing, owner=masterdata.platform；readonly 由 resolver 派生为 false）；
- `rebate_eligibility -> key_schema` 命中 MD-TARGET-01 第二类，合法；
- 关系保持 `enforcement: application`（不新增 DB FK）。

### 4.4 `category` / `site` 处置（D-MTD-09）

#### site

- `supplier_qualification.yaml`：
  - 字段 `site_id`（保留列名）：移除 `relation_exempt_reason/owner/expiry`，**只增加** `reference_profile: supplier_site`（引用 `meta/config/location_domain.yaml` 已注册 profile；先例 `vendor_account.yaml` L362）；
  - relation：`supplier_qualification_to_supplier_site`（target `location`，source_field `site_id`，target_field `id`，cardinality N:1，`enforcement: application`）；**不内联 `target_constraint` 值域**——由统一 resolver 从字段 `reference_profile` 派生校验，值域唯一真源在 `location_domain.yaml`（D-MTD-18）；
  - 索引 `idx_...site_id` 保留。
- 服务：`quality_qualification_service` 的 scope_map `sites` 校验改读 location 的 `location_type=supplier_site`（已有语义一致，补充守卫/测试）。
- 闭合校验（D-MTD-25，MD-TARGET-05）：`supplier_site` 必须存在于 `location_domain.yaml`，且该文件每个 profile 至少被一条关系/字段引用（防僵尸 profile）。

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
| MD-TARGET-01 | ERROR | 每个被主数据/配置对象引用的 target 必须命中三分类之一：`master_data_profile` / `system_object` / `masterdata_target_domain.yaml#exemptions`（且豁免未过期）；未分类即 ERROR | schemas + domain config |
| MD-TARGET-02 | ERROR | 悬空 target 必须为 0（target 必须存在）；`supplier_qualification` 不得残留 `relation_exempt_*` 的 category/site 豁免；category/site 关系必须指向真实对象，且 site 字段命中 `reference_profile` 校验（resolver 派生，不内联值域） | schemas + relation lint 输出 |
| MD-TARGET-03 | ERROR | `system_object` 声明完整性（复用 resolver）：role 合法、derived_view 的 derived_from 存在且与 view_definition/base_objects 一致、constraint 字段/枚举存在于源对象、system_reference 非只读必须有 write_owner、不得与 master_data_profile 并存、派生 readonly 与 `write_owners.readonly` 一致、不得声明写入入口（auto_crud/actions） | schemas |
| MD-TARGET-04 | ERROR（到期前 WARN） | 豁免登记有效性：owner/reason(≥8)/expires_on/decision_ref 必填；过期即 ERROR，到期前 30/60 天 WARN（D-MTD-23）；豁免对象不得新增入向关系（存量豁免只减不增，新增即 ERROR） | domain config + schemas |
| MD-TARGET-05 | ERROR | 值域/profile 闭合（D-MTD-25）：被 `reference_profile` 引用的 profile 必须存在于 `location_domain.yaml`；`location_domain.yaml` 每个 profile 至少被一条关系/字段引用（无僵尸 profile）；同一校验函数供 `location_domain` 校验器复用 | schemas + location_domain.yaml |
| MD-DEP-01 | ERROR | 依赖方向：`master_data_profile` 对象的关系 target 若为 `business_document`/交易型 `business_object`（非配置/参考/主数据），必须为 `reference_kind: evidence_snapshot`，否则 ERROR | schemas + 对象分类（bo_category/semantics） |
| MD-DEP-02 | ERROR | evidence_snapshot 策略校验：命中 `evidence_snapshots` 配置条目（source_object+relation+target 精确匹配，owner/reason/expires_on 有效未过期）；目标/来源对象分类正确。结构约束复用 `relation_contract` 单点校验结果（enforcement != database、on_delete=set_null、nullable+readonly、无业务型 role_constraint），pack 不重复实现 | schemas + domain config + relation_contract 输出 |
| MD-DEP-03 | ERROR（到期前 WARN） | 窗口与配置一致性（通用规则，**不硬编码已知边清单**）：所有主数据→交易边均为 evidence_snapshot 且已入配置；`evidence_snapshots` 条目必须对应真实 evidence_snapshot 关系；`migration_windows` 条目引用的 legacy/new 字段/关系必须存在、必填 `parity_metrics`/`archive_path`/`decision_ref`、窗口期 legacy 字段仍标记 `legacy_registry` 且为 `legacy_readonly`（无写入入口，D-MTD-26）、`mode=closed` 时必须旧列已删 + legacy_registry 条目已移除 + 归档报告存在、过期未 closed 即 ERROR；`rollback_switch` 命名合法且经 `parameter_reader` 读取（D-MTD-27） | schemas + domain config + legacy_registry |

实现要点：
- 规则元数据 `RULES` / `RULE_META` / `RULE_TITLES` / `ERROR_CODES` 与 org / item_location pack 同构；结构化 issue（object/relation/field/target/code/severity/message/hint）；规则目录经 `python -m meta.tools.rule_catalog --write` 生成并漂移校验。
- 依赖图与报告（D-MTD-20/D-MTD-23）：`masterdata_target_contract` 生成 `meta/generated/masterdata_target_graph.json`（节点+边+分类+派生 readonly+窗口状态）与 `meta/generated/masterdata_target_report.json`（分类计数/未分类/即将到期/未消费键/开放窗口）；规则与影响分析只消费图，生成物进注册表并由 `ssot_lint` 漂移门禁校验；报告只读汇总，不参与规则判定（判定仍逐条从图/元数据计算）。
- 职责分层（D-MTD-17）：结构约束单点在 `relation_contract` / `declaration_schema`；pack 只做策略层（目标分类/方向/配置命中/窗口有效性/profile 闭合）并复用结构校验输出；`masterdata_meta_gate` 仅聚合 `ssot_lint` 的 `masterdata_target` pack 结果（MG-08），不重复实现。
- 控制参数（D-MTD-27）：`rollback_switch` 统一经 `meta/core/parameter_reader.py` 读取，窗口读取接口由 `masterdata_target_contract` 暴露；服务不得自行读取参数或硬编码开关名。
- 存量基线（D-MTD-16）：复用 `meta/config/masterdata_baselines.yaml`，新增 `masterdata_target` 段（条目字段 `key/owner/reason/expires_on/approved_by/decision_ref`，与既有 gate 段同构），沿用 `growth_issues` 只减不增；**禁止新建平行基线文件**。
- `ssot_lint` fast 模式对齐 `.pre-commit-config.yaml` 的 hook id（`masterdata-target`）。

### 4.6 单一事实元数据驱动派生链

```text
schema（master_data_profile / system_object / relations.reference_kind / snapshot_source）
  + meta/config/masterdata_scope.yaml（词表 + required_first_batch）
  + meta/config/masterdata_classification.yaml（决策账本）
  + meta/config/masterdata_target_domain.yaml（exemptions / evidence_snapshots /
    migration_windows / snapshot_defaults）
        │
        ├─ meta/core/masterdata_target_contract.py → 统一 resolver + 策略规则/issue（供 ssot_lint pack）
        ├─ meta/core/declaration_schema.py / yaml_loader.py / declaration_consumers.py
        │    → 解析、结构校验、键→消费者可导入验证
        ├─ meta/core/relation_contract.py → evidence_snapshot 结构约束（单点）
        ├─ meta/tools/masterdata_meta_gate.py → MG-08 仅聚合 pack 输出
        ├─ meta/tools/masterdata_relation_lint.py → 关系结构复用（不重复实现）
        ├─ meta/config/masterdata_baselines.yaml（masterdata_target 段，只减不增）
        ├─ meta/core/parameter_reader.py（rollback_switch 唯一读取入口，D-MTD-27）
        ├─ meta/generated/masterdata_registry.json（onboard 重生成）
        ├─ meta/generated/masterdata_target_graph.json（依赖图生成物，D-MTD-20，规则/影响分析消费）
        ├─ meta/generated/masterdata_target_report.json（治理健康报告，D-MTD-23）
        └─ 服务/测试：promotion_service / rebate_*_service / quality_qualification_service /
           masterdata_snapshot_service / 回归测试，全部读同一元数据/resolver，不另写清单或默认值
```

禁止：在 Python 中硬编码"哪些对象是系统对象 / 哪些边是白名单 / 哪些是豁免 / 快照默认策略"；所有判断经统一 resolver（`meta/core/masterdata_target_contract.py` 暴露 `classify_target()` / `is_system_object()` / `is_readonly()` / `is_whitelisted()` / `load_domain_config()`）。

### 4.7 P2 历史字段收口契约（D-MTD-08）

1. **快照失效/刷新**：
   - `snapshot_source` 允许键扩展：`{object, field, via, sync, invalidation, ttl_seconds}`；`invalidation ∈ {read_through, on_write, ttl}`；未声明时的缺省值由 `masterdata_target_domain.yaml#snapshot_defaults` 提供（不写代码隐式默认）；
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

- [x] P0-1 `declaration_schema.py` / `models.py` / `yaml_loader.py` / `relation_contract.py` 扩展 `system_object`、`reference_kind`、`snapshot_source.invalidation`；**`declaration_consumers.py` 登记全部新键消费者（并补登既有 `snapshot_source`）**；declaration gate 增加 `KNOWN_KEYS ↔ CONSUMERS` 双向完备校验（D-MTD-21）；`metadata_model_lint` 增加 L-M9/L-M10；补 declaration gate/consumer 测试。
- [x] P0-2 新建 `meta/core/masterdata_target_contract.py`（统一 resolver + 配置解析/校验 + 策略层 MD-TARGET-01..05 / MD-DEP-01..03，复用 `relation_contract` 结构校验输出）；生成 `meta/generated/masterdata_target_graph.json` 与 `masterdata_target_report.json` 并进生成物注册表/漂移门禁（D-MTD-20/23）；暴露窗口读取接口（内部走 `parameter_reader`，D-MTD-27）；注册 `ssot_lint.DOMAIN_PACKS['masterdata_target']` 与 `REQUIRED_PACK_IDS`；`masterdata_meta_gate` 仅聚合 MG-08；`.pre-commit-config.yaml` 增加 hook；`rule_catalog --write` 更新。
- [x] P0-3 新建单一配置 `meta/config/masterdata_target_domain.yaml`（`version: 1` / `exemptions: []` / `evidence_snapshots` 先登记 ④（含 `decision_ref`）/ `migration_windows: []` / `snapshot_defaults`）；条目统一 `decision_ref`（D-MTD-22）；不新建三份分散文件。
- [x] P0-4 10 个 profile 目标用 `masterdata_onboard --reason ...` 落账本（§4.2）；重生成 `masterdata_registry.json`；**新建 profile 对象（`qualification_category`）必须同时补齐权限种子/菜单（MG-04）**，按既有 reference schema 模板生成公共列/aspects，不手写 DDL。
- [x] P0-5 3 个 system_object 声明：`org_legal_entity`（derived_view org + constraint，与 view_definition 一致）、`line_type`（derived_view type_definition）、`key_schema`（system_reference + write_owner pricing）；不写 `readonly` 键。
- [x] P0-6 `supplier_qualification` category/site：site 字段只加 `reference_profile: supplier_site` + relation（不内联 target_constraint）；新建 `qualification_category` schema + 迁移映射；删除 `relation_exempt_*` 与旧悬空残留；`item_structure` 加 profile（⑤ 前提，写决策账本说明 reclassification）。
- [x] P0 出口：`ssot_lint --strict` 的 masterdata_target pack 0 ERROR（存量入 `masterdata_baselines.yaml` 的 `masterdata_target` 段且已登记）；`masterdata_relation_lint --strict` 0 ERROR；`schema_lint --json` 通过；`masterdata_meta_gate --strict` 通过；`declaration_gate` 通过（含双向完备）；`masterdata_target_graph.json`/`masterdata_target_report.json` 无漂移；`gen_specs_index` 无漂移。

### P1：反向边收口（双写窗口）

- [x] P1-1 ④ 先评估反转（`supplier_lifecycle_process` → `supplier_qualification`）并记录结论；若需保留快照，再执行 `supplier_qualification` 两条 relation 降级 evidence_snapshot + `evidence_snapshots` 配置（含 `decision_ref`）+ 字段 readonly/nullable + 服务校验调整（D-MTD-24）。
- [x] P1-2 ③ `rebate_settlement_calendar` 删 `settlement_id`/relation/索引 + dual_read parity 窗口（`parity_metrics`/`archive_path` 登记，parity 由元数据派生）+ 服务停止写入。
- [x] P1-3 ② `rebate_accrual` 增 `calendar_id` + 回填 + 关系 + 删日历侧 `accrual_id`/relation/索引 + 双写窗口（含 `parity_metrics`/`archive_path`）。
- [x] P1-4 ① 新增 `promotion_rule_binding` schema（仅外键+priority/status，不复制规则字段）+ 回填 + `promotion_rules` 删 `promotion_id`/relation/索引 + 服务切换 + 双写窗口（含 `parity_metrics`/`archive_path`）。
- [x] P1-5 ⑤ `config_rule` 无需改（`item_structure` 已在 P0-6 定性）；确认 `configuration -> item_structure` 合法。
- [x] P1 出口：MD-DEP-01..03 0 ERROR；`masterdata_target_domain.yaml#migration_windows` 中所有窗口已 closed（旧列已删 + legacy_registry 已清 + 报告已归档）或带有效 expires_on；`masterdata_target_report.json` 无过期 WARN 未处理。

### P2：历史字段收口与长期回归

- [x] P2-1 快照 `invalidation` 标注补齐（缺省取 `snapshot_defaults`）+ `masterdata_snapshot_service.py` 刷新/审计（登记为消费者）+ 测试。
- [x] P2-2 `resource.external_worker_id` 等未使用弱引用复核：无消费者登记 `legacy_registry` 并删除；有消费者补关系/豁免。
- [x] P2-3 长期回归测试 `test_masterdata_target_contract.py` / `test_masterdata_snapshot_contract.py`（含图/报告漂移、双向消费者完备、profile 闭合）；`masterdata_baselines.yaml` 中 `masterdata_target` 段清零。
- [x] P2 出口：父规格 §6 验收指标全部达成；父规格状态更新为"已完成"。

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

- 每条反转边在 `meta/config/masterdata_target_domain.yaml#migration_windows` 登记：`legacy_ref`（旧字段引用，对应 `legacy_registry` 条目）、`new_ref`（新关系/字段）、`mode`（dual_write / dual_read / closed）、`rollback_switch`（控制参数名，经 `parameter_reader` 读取）、`parity_metrics`（如 `[row_count_diff, null_new_ref, orphan_legacy]`）、`archive_path`、`owner`、`expires_on`、`decision_ref`；**不写 SQL**——parity 检查由 `legacy_registry`/关系元数据自动派生参数化检查（D-MTD-16/D-MTD-26）。
- 服务通过统一 helper（`masterdata_target_contract` 暴露的窗口读取接口，内部走 `meta/core/parameter_reader.py`）读取窗口配置（禁止各服务硬编码开关名或自行读参数，D-MTD-27）；窗口过期未 closed 由 MD-DEP-03 报 ERROR，到期前 30/60 天 WARN（D-MTD-23）。
- 窗口期旧字段必须 `legacy_readonly` 且无写入入口（静态校验 auto_crud/actions 与 service 写入点，D-MTD-26）。
- 关闭条件（`mode: closed` 一次性校验）：旧列已删除 + `legacy_registry` 条目已移除 + parity 报告已归档到 `archive_path`；不满足即 ERROR。
- 回滚：将 `mode` 置回 `dual_write` 并恢复旧列读取；因旧列在 closed 前不删除，回滚无损。

### 6.3 生成物

| 生成物 | 生成命令 | 校验 |
|---|---|---|
| `meta/generated/masterdata_registry.json` | `python -m meta.tools.masterdata_onboard ...` | `masterdata_meta_gate` |
| `meta/config/masterdata_scope.yaml` / `masterdata_classification.yaml` | 同上（工具写入，不手改） | `masterdata_meta_gate` |
| 权限种子/菜单（新建 profile 对象） | 既有权限生成流程（MG-04 校验） | `masterdata_meta_gate` |
| `meta/generated/schema_snapshot` / DDL | `python -m meta.tools.sync_schema` | `sync_schema --check --against snapshot` |
| `docs/specs/INDEX.md` | `python scripts/gen_specs_index.py` | pre-commit |
| 规则目录（必做，规则元数据唯一真源） | `python -m meta.tools.rule_catalog --write` | pre-commit / 漂移检查 |
| 基线（复用，不新建） | `meta/config/masterdata_baselines.yaml` 手工登记 `masterdata_target` 段（含 approved_by/decision_ref） | `masterdata_meta_gate` growth_issues |
| 目标依赖图 | `python -m meta.tools.masterdata_target_contract --emit-graph`（或 pack 生成钩子） | `ssot_lint` 漂移门禁（D-MTD-20） |
| 治理健康报告 | `python -m meta.tools.masterdata_target_contract --emit-report` | `ssot_lint` 漂移门禁（D-MTD-23） |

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
| 23 | 新增元数据键未登记 `declaration_consumers` | declaration gate / consumer 测试失败 | D-MTD-14 |
| 24 | `system_object` 声明 `readonly` 键 / 与 `write_owners.readonly` 冲突 | 键集合或一致性校验 ERROR（resolver 派生） | D-MTD-15 |
| 25 | `derived_from`/`constraint` 与视图 `view_definition`/`base_objects` 不一致 | MD-TARGET-03 / L-M9 ERROR | D-MTD-18 |
| 26 | `site_id` 字段有 `reference_profile` 但 relation 内联 `target_constraint` 值域 | 关系契约 ERROR（禁止内联值域） | D-MTD-18 |
| 27 | 配置条目缺 owner/reason/expires_on 或 `legacy_ref` 指向不存在字段 | 配置校验 ERROR（不静默忽略） | D-MTD-13/16 |
| 28 | 新建 profile 对象缺权限种子/菜单 | `masterdata_meta_gate` MG-04 ERROR | D-MTD-19 |
| 29 | 依赖图生成物与元数据不一致（手改图或新增关系未重生成） | `ssot_lint` 漂移门禁失败 | D-MTD-20 |
| 30 | `CONSUMERS` 漏登任一 `KNOWN_KEYS`（含存量 `snapshot_source`）或登记不存在的键 | declaration gate 失败 | D-MTD-21 |
| 31 | 域策略条目缺 `decision_ref` | 配置校验 ERROR | D-MTD-22 |
| 32 | 豁免/白名单/窗口在 30/60 天内到期；过期未处理 | 分别 WARN / ERROR，报告列出 | D-MTD-23 |
| 33 | `reference_profile` 指向不存在 profile；`location_domain.yaml` 存在无人引用的 profile | MD-TARGET-05 ERROR | D-MTD-25 |
| 34 | `migration_windows` 缺 `parity_metrics`/`archive_path`；`mode=closed` 但旧列/legacy_registry 未清；窗口期旧字段仍有写入入口 | MD-DEP-03 ERROR | D-MTD-26 |
| 35 | `rollback_switch` 未经 `parameter_reader` 读取（静态扫描服务代码） | 静态扫描/评审失败 | D-MTD-27 |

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
- 主数据→交易例外仅剩 `masterdata_target_domain.yaml#evidence_snapshots` 条目（初始 1 条：④）；
- `supplier_qualification` 无 `relation_exempt_*`；category/site 关系指向真实对象；site 仅字段 `reference_profile`（无内联值域）；
- MD-TARGET-01..05 / MD-DEP-01..03 0 ERROR（`masterdata_baselines.yaml` 的 `masterdata_target` 段清零）；
- `masterdata_target_graph.json` / `masterdata_target_report.json` 生成物与元数据一致（漂移门禁通过），报告中无未处理到期 WARN；
- `KNOWN_KEYS ↔ CONSUMERS` 双向完备；所有域策略条目带 `decision_ref`；`location_domain.yaml` 无僵尸 profile；
- 6 条反向边全部闭环（①反转、②反转、③收口、④降级、⑤定性、⑥分类）；
- 双写窗口全部 closed 或带有效 expires_on，parity 报告归档；
- `masterdata_meta_gate --strict`、`ssot_lint --strict`、`schema_lint --json`、`declaration_gate` 通过；相关回归测试全绿。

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

### C. `qualification_category` schema 草案（业务字段，按 D-MTD-19）

```yaml
id: qualification_category
name: 资质品类
table_name: qualification_categories
description: 供应商资质范围品类（参考主数据）
display_name_field: name
master_data_profile:
  kind: reference
  domain: quality
  owner: masterdata.quality
  sharing: tenant
fields:
  - id: code
    type: string
    required: true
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
relations: []
```

> 公共列（`id` / `tenant_id` / `created_at` / `updated_at` / `created_by` / `updated_by` 等）、`aspects`、唯一索引 `(tenant_id, code)`、DDL、权限种子（`qualification_category:{read,list,create,update,delete}`）、菜单与生成物注册表条目均由既有 reference schema 模板与 `masterdata_onboard` 生成器派生，不在本草案手写（避免公共列/索引/权限三处声明）；生成后用 `pack_spec` 同款 MG-04 检查确认无缺种子。

### D. 开放项（实施前需确认）

1. `qualification_category` 的 `code` 生成规则（`QC-<old_id>` 仅迁移占位，业务命名由 quality 域 owner 补齐）与 UI 菜单/权限码归属（权限码由生成器派生，归属 domain owner 确认）。
2. `promotion_rule_binding` 是否需要 `priority`/生效期字段（当前草案仅 priority + status，按促销域确认）。
3. `resource.external_worker_id` 与 `work_definition_sequence` 等弱引用的业务消费者确认清单（P2-2 扫描输出后逐项落结论）。
4. `masterdata_target_domain.yaml` 的配置条目校验是否只由 `masterdata_target_contract` 承担，还是同时补一份 JSON Schema 供 IDE 校验（倾向只由 pack 校验，避免两份真源；实施前确认）。
5. `snapshot_defaults`（`existing_objects: on_write` / `new_objects: read_through`）落地时对既有对象是否需一次性回填声明，还是仅由 resolver 在读取时按缺省值解析（倾向后者，避免批量改 schema）。
6. ④ 反转评估结论（`supplier_lifecycle_process` 是否可持有 `qualification_id`）由 quality 域 owner 在 P1-1 前确认，并写入决策账本（D-MTD-24）。
