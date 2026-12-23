# 主数据对象模型单一事实实施规格（Domain SSOT，2026-12-22）

> 状态：已完成（元数据驱动模型 SSOT：MD-META P0/P1/P2 已实施；关系契约独立规格 REL-C P0/P1/P2 已完成；目标依赖独立规格 MD-TARGET/MD-DEP P0/P1/P2 已完成，2026-12-23）
> 范围：主数据对象身份与角色模型、跨对象关系/FK 契约、被引用目标治理边界、主数据与交易对象依赖方向、元数据驱动模型 SSOT 治理（§8 MD-META）
> 非目标：不重做 `master_data_profile`、`masterdata_scope`、registry 等治理元数据（另见上游主数据治理规范）；不物理合并 `org` / `org_unit`（遵循 `spec-org-domain-unification-2026-12-18.md` 与 OD-P4-5 评估结论）；不重写既有业务服务与数据库迁移
> 上游依据：
> - `docs/specs/spec-masterdata-enterprise-followup-2026-12-18.md`
> - `docs/specs/spec-org-domain-unification-2026-12-18.md`
> - `docs/specs/research-org-unit-consolidation-assessment-2026-12-19.md`
> - 当前 schema 关系基线（632 schemas / 105 个主数据对象 / 165 条声明关系）
> 基线提交：`496c8119`（本规格为设计文档，不改运行时代码）

---

## 0. 实现契约摘要（≤50 行）

```text
1. 本规格约束的是对象模型与关系本身，不是 profile/scope/registry 等治理元数据。
   目标：每个业务实体只有一个 canonical 对象；其他对象只能通过明确关系引用它，
   不得复制可漂移的身份字段，不得用同义对象并行承载同一主数据。
2. 身份与角色分层：
   - 外部主体 canonical = party（自然人/法人/组织）；
   - customer_account / vendor_account / carrier / employee / resource 等为角色或账户，
     必须有且只有一个明确的主体引用；
   - 角色对象不得再以 name/code 作为主体真源；确需展示快照必须标注 snapshot 语义；
   - party.merged_into_party_id 合并重定向必须能被所有角色引用解析。
3. 人/账号链固定为：party -> person_profile -> employee（任职角色），
   user 是系统账号并绑定 party；禁止 employee.name / user.display_name 成为独立身份源。
4. 组织模型遵循 OD 规格：org（安全/运营）与 org_unit（HCM 人事）分表并存、不合并；
   法人 canonical = orgs.org_kind='legal_entity'（org_legal_entity 为派生视图）；
   关系名必须与目标类型一致，禁止 org_unit 命名却指向 org。
5. 所有主数据关系必须满足关系契约：
   - cardinality 为合法字符串枚举 N:1 / 1:N / 1:1 / N:N（禁止 YAML 未加引号导致 1:1 -> 61）；
   - target 必须存在；source_field / target_field 必须存在；
   - 多态目标（如 location）必须声明 target_constraint（字段+允许值）；
   - 每个 *_id 外键字段必须有 relations 声明，或字段级 relation_exempt_reason。
6. 主数据只能指向 master / reference / config 主数据；默认方向是交易 -> 主数据。
   主数据反向引用交易对象必须消除，或登记为 reference_kind=evidence_snapshot 的只读例外。
7. 被主数据引用的核心对象（tax_classification、region、storage_condition、
   type_definition、line_type、uom_group、person_profile、address、party_relation、
   expense_category 等）必须明确治理归属：纳入主数据/参考数据目录，或显式豁免并指定 owner。
   悬空关系（category、site）必须补齐目标对象或删除/改名关系。
8. 新增自动化门禁 MD-REL-01..09 / MD-DEP-01 / MD-ID-01，优先接入 schema_lint 或
   masterdata_relation_lint，并由 masterdata_meta_gate 聚合；pre-commit 只阻断本次新增违规，
   存量违规进入带 owner/到期日的基线并清零。
8a. 元数据驱动模型 SSOT（§8 MD-META-01..08）：声明单点（禁止代码硬编码豁免/清单）、
   键→消费者可导入验证、生成物注册表 + 漂移门禁、统一 ssot_lint 报告出口。
9. 分批实施：P0 先修关系契约缺陷与 equipment 等缺失关系、身份角色收敛；
   P1 再处理组织关系对齐、多态 location、product/item 边界与引用目标治理；
   P2 收敛反向交易依赖和历史重复字段。
10. 验收：relation lint 0 新增违规；21 个无关系 FK 对象清零（补齐关系或显式豁免）；
    悬空关系清零；主数据 -> 交易例外仅剩白名单；相关回归测试与 masterdata_meta_gate 全绿。
```

---

## 1. 背景与单一事实定义

### 1.1 为什么要从对象模型而不是元数据层面约束

`master_data_profile`、`masterdata_scope`、registry 已解决“哪些对象被纳管、谁负责、如何变更审计”。但即使对象都登记为主数据，如果对象模型本身存在以下问题，仍然会出现事实不一致：

1. 同一实体在两个对象中各有 `name/code`，两边可独立修改；
2. 一个对象通过字段命名暗示关系，但没有声明关系；
3. 主数据引用不存在的对象或未治理对象；
4. 主数据配置反向依赖交易单据，生命周期互相耦合；
5. 关系声明本身基数、目标、字段错误，校验被静默绕过。

### 1.2 术语

| 术语 | 定义 |
|---|---|
| Canonical object | 某业务概念的权威对象，其他对象只能引用，不得平行复制其身份字段 |
| Identity | “是谁”：party、org/org_unit、item、equipment、location 等 |
| Role / Account | “以什么身份参与业务”：customer_account、vendor_account、carrier、employee、resource 等 |
| Reference data | 被主数据引用的字典/分类/参考实体，如 tax_classification、region、storage_condition |
| Relation contract | 关系声明必须满足的结构与语义约束：目标、字段、基数、目标类型、依赖类别 |
| Polymorphic target | 同一张表承载多个角色/类型（典型：location） |
| Evidence snapshot | 主数据为保留来源凭证而保存的交易实例引用；只读、不可反向驱动主数据生命周期 |

### 1.3 现状审计基线（2026-12-22）

- 主数据对象 105 个，共声明关系 165 条：N:1 160、1:N 3、1:1 1、异常 1。
- 22 个关系目标不是主数据画像对象；其中 `category`、`site` 无对应 schema 对象。
- 21 个主数据对象存在 `*_id` 字段但没有任何 `relations` 声明。
- 至少 6 条主数据对象指向交易/单据对象的反向关系。
- 关系定义缺陷 3 类：
  - `carrier_to_party.cardinality` 为整数 `61`；
  - `supplier_qualification` 的 `category` / `site` 目标不存在；
  - `org_hierarchy_def_to_creator.source_field=created_by` 不在字段列表；
  - `resource_group_to_org_unit` 名为 org_unit 但 `target: org`。

---

## 2. 规范规则

### 2.1 身份与角色分层（MD-ID）

**MD-ID-01（MUST）**：外部主体身份唯一真源为 `party`；`customer_account`、`vendor_account`、`carrier` 等主体角色必须声明到 `party`（或 `party_relation` 并最终解析到 party）的显式关系。

**MD-ID-02（MUST）**：角色对象不得把主体 `name/code` 作为独立可变真源。
- 若 API 需要展示，使用关联查询或派生 DTO；
- 若为性能/审计保留快照，字段必须标注快照语义（如字段描述或 `snapshot_source: party.name`），并且不得反向写回主体；
- lint 对“有主体关系的角色对象同时定义未标注的 `name/code`”告警。

**MD-ID-03（MUST）**：自然人身份链固定为 `party -> person_profile -> employee`：
- `person_profile.party_id` 唯一指向 party；
- `employee.person_profile_id` 必须存在并由 person_profile 解析 party；
- `employee` 不再以自身 `name` 作为外部展示/对账真源；
- `user.party_id` 作为系统账号绑定；`employee.user_id` 为可选的账号关联；
- `project.manager_user_id` 明确为“系统负责人账号”；如需业务负责人，单独使用 employee/组织角色关系。

**MD-ID-04（MUST）**：`resource` 必须声明唯一的主体判别与引用约束：
- 使用 `resource_kind`（employee / equipment / party / contractor_group 等）表达语义；
- 每种 kind 只允许指向对应目标，互斥关系由字段约束或服务校验保证；
- 禁止同时填写多个主体引用而无约束（当前存在 `party_id` / `person_ref` / `external_worker_id` / `transport_equipment_group_id` 并存）。

**MD-ID-05（MUST）**：Party 合并（`party.merged_into_party_id`）必须定义统一解析规则：
- 新引用禁止指向已合并 party；
- 角色对象在合并后通过统一 helper 解析到存活 party；
- 合并不得静默删除角色历史，必须保留可追溯性。

### 2.2 组织模型对齐（MD-ORG）

**MD-ORG-01（MUST）**：遵循 `spec-org-domain-unification-2026-12-18.md`，保留 `org`（安全/运营组织）与 `org_unit`（HCM 人事组织）分表、分型并存，本规格不做物理合并。

**MD-ORG-02（MUST）**：法人 canonical 为 `orgs.org_kind='legal_entity'`；`org_legal_entity` 是派生视图，不得作为可写主数据对象。其他对象引用法人时须明确目标为：
- `org` + `target_constraint: {field: org_kind, values: [legal_entity]}`，或
- 通过带语义说明的机构角色字段引用，禁止依赖未声明视图字段。

**MD-ORG-03（MUST）**：关系名称必须与目标类型一致。`resource_group_to_org_unit` 的 source 为 `org_unit_id`，必须指向 `org_unit` 或按 `org` 语义改名；禁止名实不符。

**MD-ORG-04（MUST）**：管理者引用区分语义，禁止互写：
- 组织负责人：`org_role_assignment` 为业务真源，`org.manager_id` / `org_unit.manager_employee_id` 遵循 OD 规格投影规则；
- 岗位汇报线：`position` / `position_hierarchy_edge`；
- 角色对象中的 `manager_employee_id`（如 store_profile）必须显式指向 employee 并遵守员工生命周期。

### 2.3 物品、产品与位置（MD-ITEM / MD-LOC）

**MD-ITEM-01（MUST）**：`item` 为物品主数据 canonical。`product` 领域定位已于 2026-12-23 细化定案，见 [spec-item-product-boundary-location-2026-12-23.md](spec-item-product-boundary-location-2026-12-23.md) §3 D-IPL-01：扫描确认 `product`（products）实际是平台研发元模型“产品线”（product→version→domain→sub_domain→business_object/service_module），并非销售目录，故采用 **方案 B+ 产品线隔离**（product 独立平台域、不与 item 建 `item_id/product_id` 交叉关系、入向引用白名单 + 命名收敛）。以下早期方案 A/B 仅保留历史记录，其中方案 A“product 作销售目录引用 item_id”前提不成立，不再实施；
- 在决策落定前，任何新模块不得同时以 `product` 与 `item` 建立并行物品引用。

**MD-LOC-01（MUST）**：`location` 作为多态主数据，每个引用它的角色关系必须声明目标类型约束（或由显式角色表约束），例如（细化后修正：本平台 store 是 `warehouse_role='store'` 而非 `location_type` 值；store 建模为 S1 平台决策，非行业普适，见 [spec-item-product-boundary-location-2026-12-23.md](spec-item-product-boundary-location-2026-12-23.md) D-IPL-15 与 [头部产品研究](research-item-product-location-head-products-2026-12-23.md)）：

```yaml
- id: item_listing_to_location
  type: reference
  target: location
  source_field: location_id
  target_field: id
  cardinality: N:1
  target_constraint:
    field: warehouse_role
    value: store
```

**MD-LOC-02（MUST）**：地址模型统一：`address` 为共享地址实体，`party_address` 为 party 地址角色；`location.address_id` 等直连地址必须明确场景（站点/仓库地址），不得再新建第三套地址主数据。

### 2.4 被引用目标的治理边界（MD-TARGET）

**MD-TARGET-01（MUST）**：被主数据引用的核心/参考对象必须落入以下三类之一：
1. 正式主数据/参考数据对象（纳入 `master_data_profile` 与治理 scope）；
2. 系统对象（如 `org_legal_entity` 视图、`key_schema`），必须显式声明不可写/派生属性；
3. 明确豁免对象（登记 owner、原因、到期复核日）。

**MD-TARGET-02（MUST）**：关系目标必须存在。当前两个悬空关系必须在 P0 解决：
- `supplier_qualification_to_category` → `category`
- `supplier_qualification_to_site` → `site`
处理方式只能是：补齐目标 schema、改指向真实对象、或删除/改名关系，不允许保留悬空 target。

**MD-TARGET-03（MUST）**：当前待裁定的被引用核心对象清单：

| 目标对象 | 当前来源数 | 建议处置 |
|---|---:|---|
| `tax_classification` | 4 | 纳入参考/主数据目录（财务/税务域） |
| `region` | 2 | 纳入参考数据（平台/区域） |
| `storage_condition` | 1 | 纳入参考数据（仓储域） |
| `type_definition` | 1 | 纳入配置主数据（文档/类型域） |
| `line_type` | 1 | 纳入配置主数据 |
| `uom_group` | 1 | 纳入参考数据（财务/uom 侧） |
| `person_profile` | 2 | 纳入核心身份对象（与 party 链绑定） |
| `address`、`party_address` | 2+ | 明确地址唯一入口与角色 |
| `party_relation` | 1 | 纳入 party 关系治理 |
| `expense_category` | 1 | 纳入费控配置主数据 |
| `org_legal_entity` | 4 | 按 MD-ORG-02 作为派生视图，引用指向 org + 类型约束 |

### 2.5 主数据与交易依赖方向（MD-DEP）

**MD-DEP-01（MUST）**：默认依赖方向为 `transaction -> master data`；主数据只允许引用 master / reference / configuration 对象。

**MD-DEP-02（MUST）**：主数据不得直接引用交易实例（`business_document`、`business_object` 交易等）。当前须处理的反向边：

| 源对象（主数据/配置） | 目标对象 | 当前语义 | 目标处置 |
|---|---|---|---|
| `promotion_rule` | `promotion` | 促销规则引用促销单据 | 改为 promotion 引用 rule，rule 不持有 promotion_id |
| `rebate_accrual_calendar` | `rebate_accrual` | 返利计提日历引用计提实例 | 计提引用日历/合同，日历去掉 accrual_id |
| `rebate_settlement_calendar` | `rebate_settlement` | 结算日历引用结算单据 | 结算引用日历/合同，日历去掉 settlement_id |
| `supplier_qualification` | `supplier_lifecycle_process` | 资格记录保存来源/撤销流程 | 改为流程引用资格，或降级为带标注的 evidence snapshot |
| `config_rule` | `item_structure` | 配置规则引用结构业务对象 | 确认结构是否为配置对象；若为业务对象则反转引用 |
| `rebate_eligibility` | `key_schema` | 资格引用键定义 | `key_schema` 声明为系统/配置参考对象并纳入目标清单 |

**MD-DEP-03（SHOULD）**：若业务确需从主数据追溯来源单据，使用 `reference_kind: evidence_snapshot` 显式标注，字段只读、不参与业务校验、不因来源单据删除而级联删除；并登记到白名单。

### 2.6 关系契约（MD-REL，需求摘要，细则以独立规格为准）

> 本节只保留需求索引；规则细则、错误码、门禁实现与验收以独立规格 [spec-relation-declaration-contract-2026-12-22.md](spec-relation-declaration-contract-2026-12-22.md) §4（`REL-C-01..14`）为准，冲突时以独立规格 §4 为准。

每条 `relations` 声明必须满足：

| 规则 | 要求 | 当前违规示例 |
|---|---|---|
| MD-REL-01 | `cardinality` 必须是合法字符串枚举（canonical `N:1`/`1:N`/`1:1`/`N:M`；`N:N` 仅旧别名归一），禁止数字/布尔/空 | `carrier_to_party` 为 `61` |
| MD-REL-02 | `target` 必须存在于 schema 对象 | `supplier_qualification -> category/site` |
| MD-REL-03 | `source_field` 必须存在于源对象字段；`target_field` 必须存在于目标对象字段 | `org_hierarchy_def_to_creator.created_by` 不存在 |
| MD-REL-04 | 多态目标必须提供 `target_constraint`（字段+允许值），由服务/DB 校验 | location 全部角色关系目前无约束 |
| MD-REL-05 | 主数据对象的每个 `*_id` 外键字段必须有 `relations` 声明，或字段级 `relation_exempt_reason` | 21 个对象存在未声明 FK 字段 |
| MD-REL-06 | 关系名/语义必须与目标一致；同一 source_field 不得声明冲突目标 | `resource_group_to_org_unit -> org` |
| MD-REL-07 | 角色对象的主体关系必须唯一、显式、可解析 | `customer_account/vendor_account` 未声明 party/party_relation 关系 |
| MD-REL-08 | 关系 id 在对象内唯一、禁止重复声明；跨对象引用统一使用 `<object_id>.<relation_id>` | 建立自动校验，当前未发现重复 |
| MD-REL-09 | 关系目标必须可分类为 master/reference/config/system/document/transaction，供依赖检查使用 | 需要目标对象分类清单/覆盖表 |

**关系 YAML 写法约束**：所有 `cardinality` 值必须加引号；建议在 schema lint 解析前先做类型校验，错误信息给出对象/关系 id。

> 细化独立规格：[spec-relation-declaration-contract-2026-12-22.md](spec-relation-declaration-contract-2026-12-22.md)（`REL-C-01..14`、共享校验内核 `meta/core/relation_contract.py`、P0/P1/P2 分期与验收）。本节 MD-REL-01..09 在独立规格 §10 中映射到具体规则。

---

## 3. 自动化门禁设计

### 3.1 新增检查项

`MD-REL-01..09` 的检查规则与门禁实现统一由独立规格 `REL-C-01..14` 承载（单一共享校验器 `meta/core/relation_contract.py`），本节不再重复定义关系检查项；独立规格未覆盖的领域规则如下：

| 规则 ID | 检查内容 | 级别 |
|---|---|---|
| `MD-DEP-01` | 主数据 → 交易反向边（白名单除外） | ERROR |
| `MD-ID-01` | party 合并/身份链解析检查（服务级单测 + schema 约束） | ERROR |

> 关系声明自身的结构/图/覆盖/执行检查（原 `MD-REL-01..09`）见 [spec-relation-declaration-contract-2026-12-22.md](spec-relation-declaration-contract-2026-12-22.md) §4；`metadata_model_lint` / `masterdata_relation_lint` / `ssot_lint` 均委托该唯一实现，避免两套规则口径。

### 3.2 聚合与基线

- 输出格式与 `schema_lint` 一致；新增检查由 `masterdata_meta_gate` 聚合展示（作为新增 gate 或并入现有 schema lint 段）。
- pre-commit 只校验本次 staged 变更涉及的 schema/service（复用 `--changed-only` 模式）；全量扫描由 `agent_done`/CI 执行。
- 存量问题优先修复，不以冻结基线为长期方案；若短期需基线，每条必须含 `rule_id|object|relation|owner|reason|expire_date`，到期后自动变为 ERROR。
- `agent_done --tests ...` 要求作为交付证据；禁止跳过 hook 或使用 `--no-verify`。

---

## 4. 分阶段实施计划

### P0：关系契约修复 + 身份角色收敛（先止血）

**P0-1 修复关系定义缺陷**
- 给 `carrier_to_party.cardinality` 改正为 `"1:1"`（若语义为单 partner）或 `"N:1"`，并添加 schema_lint 类型测试。
- 修复 `org_hierarchy_def_to_creator.source_field`（补 `created_by` 字段或改为实际字段）。
- `resource_group_to_org_unit` 明确 `target: org_unit` 或改名 `..._to_org`。
- `supplier_qualification` 的 `category` / `site`：确认业务目标，补 schema 或改关系/删关系。
- 补齐 `equipment` 及另外 20 个对象的关系声明（见附录 A.2），每个对象至少有 relation 或 `relation_exempt_reason`。
- 给所有 `cardinality` 引号化/枚举校验，先跑全量清零。

**P0-2 身份与角色关系收敛（先增关系，不破坏兼容）**
- `customer_account` / `vendor_account`：按开放决策 CO-1 落定 `party_id` 或 `party_relation_id` 权威关系；补关系声明和回填脚本入口；`name` 标为展示快照/后续移除，不新增独立写入入口。
- `carrier`：保留角色属性，`code/name` 标 `snapshot_source` 或改由 party 投影；补基数修复后的关系声明。
- `employee/person_profile/user`：补 `employee -> person_profile -> party`、`employee -> user`、`user -> party` 关系和删除/禁写非法旁路；测试身份链解析。
- `resource`：确定 `resource_kind` + typed subject constraint；补关系约束测试。
- 记录 Party 合并解析行为并补服务单测。

**P0 出口标准**
- `masterdata_relation_lint` 0 ERROR；
- `equipment` 等 21 个对象：有 FK 必有 relation 或 exempt_reason（基线 0）；
- 悬空关系 0；`carrier` 基数异常 0；
- 相关 schema/迁移/服务测试通过，`masterdata_meta_gate --strict` 通过。

### P1：组织关系对齐、多态位置、同义对象与引用目标治理

**P1-1 组织关系对齐（不违反 OD 分表决策）**
> 细化独立规格（研究完成 / 待实施）：[spec-org-relation-alignment-2026-12-23.md](spec-org-relation-alignment-2026-12-23.md)
> 规则 ORG-REL-01..05（并入 `ssot_lint` org pack）；任务 ORG-ALIGN-P0/P1/P2；决策 D-ORA-01..08。
- [ ] 依据 OD 规格补齐 `org` / `org_unit` / `org_legal_entity` 引用约束和文档：法人引用统一 `target: org` + `target_constraint(org_kind=legal_entity)`，禁止以 `org_legal_entity` 视图为关系目标；已有 DB FK 显式保留 `enforcement: database` 保证 DDL 零漂移。
- [ ] 补齐真实 `org_unit` 引用（assignment/position）并登记历史名实不符字段（resource_group/招聘四字段等保留 org 目标 + `semantic_role: org_scope` + 修正描述）；新增 `org_scope` 语义角色并迁移 resource/user 的 `home_org_unit` 错标。
- [ ] 组织负责人/岗位汇报线/员工 manager 引用分别按 OD 语义归属，不互写；补齐 `org_role_assignment` 多态关系、投影/快照元数据与守卫；多态引用引入 `discriminator` 关系契约与双目标关系（详见独立规格 §4.3/§4.4）。

**P1-2 物品/产品边界与多态 location**（细化规格：[spec-item-product-boundary-location-2026-12-23.md](spec-item-product-boundary-location-2026-12-23.md)）
- 完成 CO-4 `product` vs `item` 决策并落关系/清理路径（已定案方案 B+：item canonical / product 平台产品线隔离 / 命名收敛 / 入向引用白名单）；
- 为所有指向 location 的角色关系补 `target_constraint`（基线 65 条关系 0 约束，按 location_domain.yaml role profile 全量收口；附录 A.1 之外由 lint 输出）；
- 统一 address / party_address 路径，禁止新增第三套地址主数据（细化：location.address_id 仅 site；见细化规格 D-IPL-12/LOC-REL-06）。

**P1-3 引用目标治理**（细化规格：[spec-masterdata-target-dependency-2026-12-23.md](spec-masterdata-target-dependency-2026-12-23.md)）
- 对附录 A.3 的 10 类 master-like 目标逐项落定：纳入主数据/参考目录（使用 `master_data_onboard --reason ...`）或登记豁免；
- 为 `org_legal_entity` 类型视图、`key_schema` 等系统对象补只读/不可写声明；
- 完成 `category` / `site` 语义对象的最终处置。

### P2：反向交易依赖清理与历史字段收口（细化规格：[spec-masterdata-target-dependency-2026-12-23.md](spec-masterdata-target-dependency-2026-12-23.md)）

- 按 MD-DEP-02 逐项反转或降级 6 条主数据→交易关系；涉及 API/DB 变更需走兼容双读/双写窗口与迁移校验。
- 清除角色对象复制身份字段的写入入口，改为服务投影；如保留快照，补 snapshot 规范与失效逻辑。
- 清理历史 `relation_id` 歧义、未使用的外部 worker/序列号引用等，建立长期回归测试。

---

## 5. 迁移与兼容性要求

1. **组织不做物理合表**：严格遵循 `spec-org-domain-unification-2026-12-18.md`；本规格只补关系/类型约束和投影一致性，不改变权限语义。
2. **先加约束后收口**：所有新 FK/关系先以可空列或显式关系声明落地，回填校验通过后再升级为必填/强约束；禁止直接删列造成历史数据不可解释。
3. **双写窗口**：身份角色字段（name/code/customer_account.relation_id）与反向交易引用在过渡期允许读旧/写新校验，窗口结束前必须有 parity 报告与回滚开关。
4. **合并/归档**：party 合并、角色停用、主数据归档时，所有入向关系必须按统一解析策略处理；禁止留下悬挂引用。
5. **禁止跳过门禁**：任何存量修复必须通过增量/全量 relation lint 与回归测试；不得以 `--no-verify` 绕过。

---

## 6. 验收标准与测试

### 6.1 自动验收命令（预期）

```text
python -m meta.tools.masterdata_relation_lint --strict
python -m meta.tools.schema_lint --json
python -m meta.tools.masterdata_meta_gate --strict
python d:\filework\test.py --root d:\filework\mgi-impl-worktree --file <related tests>
python -m meta.tools.agent_done --root . --tests <related tests> --json test_temp/agent_done.json
```

### 6.2 验收指标

- `MD-REL-01..09` 0 ERROR；
- 主数据对象 `*_id` 外键字段 relation 覆盖率 100%（豁免需 reason + owner）；
- 悬空 target 0；`category` / `site` 有明确 schema 或关系移除；
- 主数据 → 交易反向边 0（白名单除外，且白名单有到期日）；
- 角色对象 name/code 复制违规 0（快照字段必须标注）；
- 身份链解析测试：party 合并、employee/person_profile/user 关联、resource subject 约束通过；
- 组织相关测试遵循 OD 规格且不回归权限语义；
- 所有既有主数据治理门禁（registry/gate/health）保持通过。

---

## 7. 开放决策（需评审确认）

| 编号 | 决策问题 | 备选 | 建议 |
|---|---|---|---|
| CO-1 | `customer_account` / `vendor_account` 主体关系模型 | A: 直接 `party_id` + 可选 `party_relation_id`；B: 仅 `party_relation.role` | 推荐 A：角色账户直接绑定 party，relation 存跨主体关系上下文 |
| CO-2 | 人/账号身份链 | A: party→person_profile→employee，user→party；B: employee 直接 party | 推荐 A；employee 直连 party 仅作兼容投影 |
| CO-3 | `resource` 主体模型 | A: resource_kind + 单主体约束；B: 保留多字段由服务保证 | 推荐 A，先把互斥规则做成可校验约束 |
| CO-4 | `product` 与 `item` 边界 | A: product 为展示/目录引用 item；B: product 为独立业务对象；C: 废弃 product | 推荐 A；先禁止新并行引用 |
| CO-5 | 法人引用目标 | A: target `org` + `org_kind=legal_entity` 约束；B: target `org_legal_entity` 视图 | 遵循 OD：推荐 A，视图只用于查询/DTO |
| CO-6 | `supplier_qualification` 的 `category` / `site` | 补 schema / 改指已有对象 / 删除关系 | 先查业务消费者后定，禁止继续悬空 |
| CO-7 | 主数据→交易 evidence 引用 | A: 全部反转交易侧引用；B: 白名单 + evidence_snapshot | 推荐 A 为主；确实需要审计快照的登记 B |

---

## 8. SSOT 元数据驱动模型审视与细化（MD-META）

### 8.1 模型分层（单一事实）

```text
声明层  meta/schemas/*.yaml（对象/字段/关系/能力/生命周期）+ meta/config/*.yaml（域配置/基线）
   ↓ 唯一解析/校验
契约层  declaration_schema.KNOWN_KEYS + declaration_consumers.CONSUMERS
        + meta/core/relation_contract.py（关系契约，见独立规格）+ 各 DomainPack 规则目录
   ↓ 确定性派生（只读、可重建、不作判定源）
派生层  meta/generated/*（10 个生成物；每个必须有 generator + --check + owner）
   ↓ 单一聚合门禁
门禁层  ssot_lint（org/identity pack + 生成物漂移）→ declaration_gate / pre-commit / agent_done / CI
   ↓ 运行时消费
执行层  yaml_loader → runtime registries / schema_generator / guard_registry / 服务
```

### 8.2 规则目录（MD-META-01..08）

| 规则 | 要求 | 级别 | 初始缺口（2026-12-22，P1/P2 已收口，见 §8.3） |
|---|---|---|---|
| MD-META-01 | **声明单点**：可配置事实（能力开关、口径、关系、豁免）只在声明文件；禁止代码内硬编码业务清单/豁免表 | ERROR | `metadata_model_lint.py` L68-111 四个硬编码字典（`MDM_INTERNAL_EXEMPT` 8、`MDM_MASTERED_BY_EXEMPT` 1、`STATE_MACHINE_EXEMPT` 3、`FOREIGN_KEY_EXEMPT` 18）共 30 条豁免无 owner/到期审计 |
| MD-META-02 | **键→消费者可验证**：`KNOWN_KEYS` 每个键必须有 consumer 且 consumer 引用可解析为可导入符号；`PLANNED` 必须为空；`DOCUMENTATION_ONLY` 显式登记；未知键基线只缩不增并带 owner/expiry | ERROR | `declaration_consumers` 目前只存符号字符串，门禁仅校验非空，未校验符号可导入（可能静默腐化）；`PLANNED={}` 通过；`DOCUMENTATION_ONLY=1`（`doc_effect.reversal_waiver`） |
| MD-META-03 | **生成物注册表**：`meta/generated/**` 每个文件登记到 `meta/config/artifact_registry.yaml`（路径、来源输入、generator、check 命令、owner、`runtime_consumed`、`readonly`）；`ssot_lint` 输出 `artifacts` 段；未登记/缺 check 即 ERROR | ERROR | `meta/generated` 共 10 个文件，仅 `party_merge_registry.json`、`legacy_registry.json` 有专属 hook（另 schema/tenant/uid 产物由其它 hook 覆盖）；其余 8 个虽有 `--check` CLI（`masterdata_registry`、`gen_capability_matrix`、`gen_state_field_matrix`、`rule_catalog`、`rule_data_config_matrix`、`rule_execution_matrix`、`rule_test_matrix`、`gen_expense_ui_config`）但未统一接入 `ssot_lint`/pre-commit |
| MD-META-04 | **派生不作判定源**：生成物只读、可重建；若运行期直接读取生成物（如 `party_merge_registry.json`），必须由漂移门禁保证其与 schema 同步，真源仍是声明层 | ERROR | 生成物多在 `meta/generated`，无统一只读头/注册校验；需与 artifact registry 一并锁定 |
| MD-META-05 | **域 pack 单规则目录**：每个域通过 `DomainPack` 注册并暴露统一规则清单（id/severity/scope/owner/source）；`ssot_lint` 输出 `packs.<name>.rules[]`；新域只注册 pack，禁止另起 lint JSON 口径；pack 规则注册 fail-closed | ERROR | `ssot_lint` 已有 org/identity 两 pack（`checks=8`、`violations=0`），但 pack 只输出 `by_rule` 计数，缺规则元数据（owner/severity/source）；identity 规则仍由 `masterdata_relation_lint` 独立 CLI 承载（按关系契约规格委托结构规则） |
| MD-META-06 | **豁免有载体、可审计、可到期**：豁免不得以匿名 Python 常量存在；统一走声明位（字段/对象键）或带 `owner/expiry` 的集中 registry；每次报告导出豁免台账；同一事实只允许一个豁免载体（边界见关系契约规格 §3.1） | ERROR | 30 条 org 豁免在代码常量中；`org_scope_exemptions.yaml` 已有 reason 但需补 owner/到期字段校验；`relation_exempt_reason` 尚未落地（关系契约规格 P0/P1） |
| MD-META-07 | **枚举/契约常量单点**：关系枚举、`SEMANTIC_ROLES`、taxonomy 等由共享模块或生成目录单点定义；schema/loader/lint/规格引用同一来源，禁止各自维护字面量 | ERROR | 关系枚举按关系契约规格收口到 `relation_contract.py`；`SEMANTIC_ROLES` 目前在 `declaration_schema.py`，需确认 identity/org pack 与文档不各自枚举 |
| MD-META-08 | **报告与门禁单一出口**：`ssot_lint --json` 是元数据 SSOT 唯一聚合报告（`summary` + `packs` + `checks` + `artifacts` + `exemptions`）；`--fast` 与全量规则集合等价（仅跳过有等价 hook 的耗时项）；pre-commit/CI/`agent_done` 消费同一 JSON schema，exit 0 = 零 ERROR | ERROR | full 报告当前字段：`packs=2, checks=8, failed=[], skipped=[], violations=0, check_errors=0`；尚无 `artifacts`/规则元数据/豁免台账；`--fast` 跳过 5 类 artifact 子检查，依赖专属 hook 覆盖，新增生成物若未加 hook 会出现两端都不查的盲区 |

### 8.3 当前基线（2026-12-22 实测）

| 项目 | 结果 |
|---|---|
| `python -m meta.tools.ssot_lint --json` | `ok=true`，`packs=2`，`checks=8`，`violations=0`，`check_errors=0`，`failed=[]`，`skipped=[]`，`profile=full` |
| org pack（L-M1..L-M8） | 17 objects，0 violations；豁免台账 `L-M4=9` / `L-M5=3` / `L-M8=18`（合计 30，全部来自 `metadata_model_lint.py` 硬编码字典） |
| identity pack（IDR-REL-01..08） | 8 规则全部 0 issue |
| `python -m meta.tools.declaration_gate --json` | `yaml=[]`、`consumers=[]`（键白名单/消费者登记当前全绿；但未验证 consumer 符号可导入） |
| 生成物 | `meta/generated` 10 个文件；接入专属 hook 2 个（party_merge_registry、legacy_registry）；8 个仅提供 `--check` CLI 未统一接入门禁 |
| 预先存在的结构关系契约 | 8 个 ssot_lint checks：`ui_view_config`、`declaration_gate`、`org_domain`、`sync_schema`、`tenant_tables`、`uid_type_codes`、`party_merge_registry`、`legacy_registry`；按关系契约规格将新增 `relation_contract` 跨域检查（checks 8→9，packs 保持 2） |

**2026-12-23 进展（关系契约完成后）**

- `ssot_lint --json`：`checks=9, packs=2, violations=0`（新增跨域 `relation_contract`）；`artifacts` 注册 10 个生成物（8 个未接专属 hook）、`rules[]` 元数据已输出。
- `metadata_model_lint` L-M8 已委托 `relation_contract`，18 条 L-M8 硬编码豁免已迁移为字段级 `relation_exempt_reason`；仍存代码豁免 12 条（`MDM_INTERNAL_EXEMPT` 8、`MDM_MASTERED_BY_EXEMPT` 1、`STATE_MACHINE_EXEMPT` 3，属 MD-META-01/06 待迁移项）。
- 豁免台账当前 147 条 = 代码 12（L-M4/L-M5）+ `org_scope_exemptions.yaml` 38 + schema `relation_exempt_reason` 97（含 18 条 L-M8 迁移 + 75 条主数据存量基线 + 4 条未建模目标）；`missing_owner=147`、`missing_expiry=147`，待 MD-META P1 补 `owner/expiry`。
- `masterdata_relation_lint` IDR-REL-01..05 已委托共享内核；枚举常量改为引用 `relation_contract`（MD-META-07 关系部分收口）。
- pre-commit `declaration-gate` / `ssot-lint` 触发范围已覆盖 `relation_contract.py`、`schema_generator.py`、`declarative_guard_interceptor.py`、`artifact_registry.yaml`、`meta/generated/**`。

**2026-12-23 完成（MD-META P1/P2）**

- 统一豁免载体：`meta/core/exemption_registry.py` 校验 `meta/schemas/org_scope_exemptions.yaml`（`exemptions[]` 38 条 ORG_SCOPE + `metadata_exemptions[]` 12 条 L-M4/L-M5），每条强制 `reason/owner/expiry`（未过期 ISO 日期）；字段级 97 条豁免补齐 `relation_exempt_owner/relation_exempt_expiry`，`relation_contract` 对缺治理字段或过期报 `REL-C-11`。
- `metadata_model_lint.py` 3 个硬编码字典已删除；L-M4=9 / L-M5=3 / L-M8=18 豁免全部来自 registry 或字段声明，报告每条均含 owner/expiry。
- `declaration_gate`：consumer 符号逐级导入校验（发现并移除失效 `meta.services.action_executor._enters_posting_state`）；未知键基线命中降级、新未知键报 `DECLARATION_UNKNOWN_KEY`、基线多余指纹输出 `baseline_stale` 提示；接入 registry 校验。当前 `yaml=0, consumers=0, stale=0`。
- 生成物与漂移：10 个生成物均在 `artifact_registry.yaml` 填有 `precommit_hook`（新增 8 个 hook）；8 个 `--check` 命令全部绿（含 `rule_execution_matrix --write/--check`，规则 1699 条；`rule_catalog --check` 同步 `.rule_ids_snapshot.json`）。`ssot_lint` 新增全量 `artifact_drift` 并行检查。
- 单报告出口：`ssot_lint --json` 增加 `schema_version=1/tool=ssot_lint`；全量 `ok=true, packs=2, checks=10`（新增 `artifact_drift`），fast 跳过项与 `.pre-commit-config.yaml` hook 一一对应（`FAST_DELEGATE_HOOKS`），无盲区；`agent_done` 改跑全量 `ssot_lint`。
- 豁免台账当前 147 条 = `org_scope_exemptions.yaml` 50（38+12）+ schema 字段 97；`missing_owner=0, missing_expiry=0, errors=[]`；缺 owner/expiry 时 `ssot_lint` fail-closed。
- 枚举常量：关系枚举/merge policies 单点在 `relation_contract.py`（引用 `party_merge_registry.KNOWN_POLICIES`），`SEMANTIC_ROLES` 单点在 `declaration_schema.py` 并被 identity/org lint 共用；`metadata_model_lint.py` 源码级守卫测试禁止匿名 `*EXEMPT*` 常量。

### 8.4 细化实施（不改运行期业务语义）

**P0（元数据治理报告，不改行为；2026-12-23 已实施）**
- [x] 新增 `meta/config/artifact_registry.yaml`：登记 10 个生成物的输入、generator、check 命令、owner、`runtime_consumed`、`readonly`、`precommit_hook`；`collect_artifact_report` 校验一一对应与命令可解析（`entry_count=10, generated_files=10, unwired=8`）。
- [x] `ssot_lint --json` 增加 `artifacts` 摘要与各 pack `rules[]` 元数据（id/severity/owner/source/count；pack 模块必须声明 `RULE_META`，缺失 fail-closed）；保留既有 `packs/checks/summary` 兼容字段。
- [x] 导出 `exemptions` 豁免台账（P0 初始 68 条；L-M8 迁移后更新为 147 条，按声明载体去重：代码 12 + org_scope 38 + schema `relation_exempt_reason` 97，`missing_owner=147` 待 P1 补齐）；测试 `test_ssot_lint.py` 通过。

**P1（豁免迁移与漂移门禁统一；2026-12-23 已实施）**
- [x] L-M8 硬编码豁免迁移到字段级 `relation_exempt_reason`（与关系契约 P1 同步完成；18 条）。
- [x] 将 `metadata_model_lint.py` 剩余 3 个硬编码字典（`MDM_INTERNAL_EXEMPT` 8 / `MDM_MASTERED_BY_EXEMPT` 1 / `STATE_MACHINE_EXEMPT` 3，共 12 条）迁移到统一载体 `org_scope_exemptions.yaml` 的 `metadata_exemptions[]`（带 `rule/object/field/reason/owner/expiry`）；共 12 条 = L-M4 9（8 条内部对象 + `org_member.master_data_profile`，因 `security_entity` 禁止主数据画像；`org_member.mastered_by` 不再适用）+ L-M5 3；禁止再新增第三套清单。
- [x] 豁免台账补 `owner/expiry`（147 条：`org_scope_exemptions.yaml` 50 条 + 字段 97 条全部带 owner/expiry；missing_owner=0/missing_expiry=0）；`org_scope_exemptions.yaml` 由 `exemption_registry.validate_registry` 校验 owner/到期/重复/过期，`ssot_lint` 与 `declaration_gate` 接入 fail-closed。
- [x] `declaration_gate` 增加 consumer 符号可导入校验（module+attr 解析失败即 ERROR）；未知键基线只缩不增（新未知键 `DECLARATION_UNKNOWN_KEY` ERROR、命中基线降级、基线多余项 `baseline_stale` WARN）。
- [x] `ssot_lint` 新增 `artifact_drift` 检查（并行调用注册表 check 命令）；全部 10 个生成物接入等价 pre-commit hook（新增 `capability-matrix-drift`、`expense-ui-config-drift`、`masterdata-registry-drift`、`rule-catalog-drift`、`rule-data-config-matrix-drift`、`rule-execution-matrix-drift`、`rule-test-matrix-drift`、`state-field-matrix-drift`），`--fast` 跳过项均映射到等价 hook；补故障注入测试（artifact drift/未接 hook/consumer 符号/基线只缩/registry 缺 owner/expiry/ledger fail-closed）。
- [x] 枚举/契约常量收口：关系枚举按关系契约规格落 `relation_contract.py`；`SEMANTIC_ROLES` 单点在 `declaration_schema.py`，identity/org lint 引用同一来源，无重复枚举字面量。

**P2（fail-closed 与单报告出口；2026-12-23 已实施）**
- [x] `ssot_lint`（full/`--fast`）成为唯一元数据聚合报告：`schema_version/tool/summary/packs/checks/artifacts/exemptions/rules`；pre-commit 用 `--fast`、CI/`agent_done` 用全量（`agent_done` 已改全量 `ssot_lint`），退出码 0=零 ERROR；全量 `checks=10, packs=2, violations=0`。
- [x] 代码内不再存在匿名业务清单/豁免常量（3 个字典删除 + 源码守卫测试）；`PLANNED` 为空、`DOCUMENTATION_ONLY` 仅保留显式说明键；运行期读取生成物（`party_merge_registry.json`）有专属 hook + `artifact_drift` 双层漂移保护。
- [x] 全量回归：`test_ssot_lint`、`test_metadata_model_lint`、`test_relation_contract_enforcement`、`test_relation_contract`、`test_agent_done` 及 declaration/relation 套件 + 新增故障注入全绿。

### 8.5 验收与故障注入（补充）

```powershell
python -m meta.tools.ssot_lint --json
python -m meta.tools.declaration_gate --json
python -m meta.tools.metadata_model_lint --json
python d:\filework\test.py --root d:\filework\mgi-impl-worktree --file meta/tests/declaration/test_ssot_lint.py,meta/tests/declaration/test_metadata_model_lint.py
```

| 注入 | 期望 |
|---|---|
| `meta/generated/` 新增文件但未登记 `artifact_registry.yaml` | `ssot_lint` artifacts ERROR，非 0 |
| 生成物与声明源不一致（不跑 generator 直接改生成物） | `artifact_drift`/对应 `--check` 非 0，命令输出指出文件与 generator |
| `declaration_consumers` 指向不存在的 module/函数 | `declaration_gate` ERROR |
| `KNOWN_KEYS` 新增键无 consumer 或只有匿名豁免 | `declaration_gate` ERROR |
| 未知键基线被扩大或仍未登记 | 新未知键报 `DECLARATION_UNKNOWN_KEY`，基线多余项输出 `baseline_stale` WARN |
| 豁免缺 `owner` / `expiry` 或已过期 | `exemption_registry` / `metadata_model_lint`（L-M4/L-M5 不再豁免）/ `relation_contract` REL-C-11 / `ssot_lint` 豁免台账 ERROR |
| 代码中再次出现硬编码豁免字典/对象名单 | 源码守卫测试失败（禁止匿名 `*EXEMPT*` 常量/3 个旧字典名） |
| 新增域 pack 未注册规则清单或规则未在 `rules[]` 暴露 | `ssot_lint` fail-closed ERROR |
| `--fast` 跳过的检查没有等价 pre-commit hook | `artifact_registry` 缺 `precommit_hook` → `ssot_lint` artifacts ERROR；`FAST_DELEGATE_HOOKS` 与 `.pre-commit-config.yaml` 对齐测试失败 |

### 8.6 完成定义（DoD）

- [x] `artifact_registry.yaml` 覆盖 `meta/generated/**` 100%，每条有 generator/check/owner/`runtime_consumed` 声明，`ssot_lint --json` 输出 `artifacts` 且全绿。
- [x] `declaration_gate --json` 校验 consumer 符号可导入，0 error；未知键基线只缩不增。
- [x] `metadata_model_lint.py` 无硬编码豁免字典；org 豁免迁移到声明位/registry 且台账可审计（owner + 到期）。
- [x] `ssot_lint` 两 pack 输出统一 `rules[]` 元数据；新增 `relation_contract` 检查后 `checks=10, packs=2`、0 violation（含新增 `artifact_drift`）。
- [x] pre-commit 与 CI 使用同一 `ssot_lint` 报告 schema，`--fast` 跳过项均有等价 hook 覆盖，无盲区。
- [x] 上述故障注入全部有测试断言，相关回归套件通过。

### 8.5 验收与故障注入（补充）

```powershell
python -m meta.tools.ssot_lint --json
python -m meta.tools.declaration_gate --json
python -m meta.tools.metadata_model_lint --json
python d:\filework\test.py --root d:\filework\mgi-impl-worktree --file meta/tests/declaration/test_ssot_lint.py,meta/tests/declaration/test_metadata_model_lint.py
```

| 注入 | 期望 |
|---|---|
| `meta/generated/` 新增文件但未登记 `artifact_registry.yaml` | `ssot_lint` artifacts ERROR，非 0 |
| 生成物与声明源不一致（不跑 generator 直接改生成物） | `artifact_drift`/对应 `--check` 非 0，命令输出指出文件与 generator |
| `declaration_consumers` 指向不存在的 module/函数 | `declaration_gate` ERROR |
| `KNOWN_KEYS` 新增键无 consumer 或只有匿名豁免 | `declaration_gate` ERROR |
| 代码中再次出现硬编码豁免字典/对象名单 | 守卫测试失败（断言禁止匿名字典清单） |
| 新增域 pack 未注册规则清单或规则未在 `rules[]` 暴露 | `ssot_lint` fail-closed ERROR |
| `--fast` 跳过的 artifact 项没有等价 pre-commit hook | 注册表校验失败（`fast_hook` 字段缺失即 ERROR） |

### 8.6 完成定义（DoD）

- [ ] `artifact_registry.yaml` 覆盖 `meta/generated/**` 100%，每条有 generator/check/owner/`runtime_consumed` 声明，`ssot_lint --json` 输出 `artifacts` 且全绿。
- [ ] `declaration_gate --json` 校验 consumer 符号可导入，0 error；未知键基线只缩不增。
- [ ] `metadata_model_lint.py` 无硬编码豁免字典；org 豁免迁移到声明位/registry 且台账可审计（owner + 到期）。
- [ ] `ssot_lint` 两 pack 输出统一 `rules[]` 元数据；新增 `relation_contract` 检查后 `checks=9, packs=2`、0 violation。
- [ ] pre-commit 与 CI 使用同一 `ssot_lint` 报告 schema，`--fast` 跳过项均有等价 hook 覆盖，无盲区。
- [ ] 上述故障注入全部有测试断言，相关回归套件通过。

---

## 附录 A：现状审计明细（基线 496c8119）

### A.1 关系定义缺陷

| 对象 | 关系 | 问题 |
|---|---|---|
| `carrier` | `carrier_to_party` | `cardinality` 为整数 `61`（YAML `1:1` 未引号） |
| `supplier_qualification` | `supplier_qualification_to_category` | `target: category` 无 schema |
| `supplier_qualification` | `supplier_qualification_to_site` | `target: site` 无 schema |
| `org_hierarchy_def` | `hierarchy_def_to_creator` | `source_field: created_by` 不在字段 |
| `resource_group` | `resource_group_to_org_unit` | 名称/source 指向 org_unit，但 target 为 `org` |

### A.2 有 FK 字段但无任何 relations 声明的 21 个主数据对象

`container_type`、`contract_type`、`equipment`、`equipment_bom_line`、`inventory_allocation_rule`、`location_class`、`measuring_point`、`org_functions`、`org_role_assignment`、`org_unit`、`pack_spec`、`position`、`rate_card`、`rate_record`、`rate_type`、`rebate_contract_type`、`skill_alias`、`skill_external_mapping`、`skill_proficiency_level`、`skill_relation`、`skill_requirement`（其中 `equipment` 最高优先：`org_id/location_id/parent_equipment_id/item_id/serial_number_id/source_receipt_line_id/source_inventory_txn_id/supplier_party_id/resource_id/life_uom_id` 全部无关系声明）。

> 注：以上为脚本扫描结果；实施时逐字段确认哪些是真 FK、哪些是外部引用/快照，并为后者补 `relation_exempt_reason`。

### A.3 关系目标不是主数据画像对象的清单

- **master-like 待治理**：`address`、`tax_classification`、`region`、`storage_condition`、`type_definition`、`line_type`、`uom_group`、`person_profile`、`party_relation`、`expense_category`、`org_legal_entity`（视图）。
- **交易/单据/系统目标**：`promotion`、`rebate_accrual`、`rebate_settlement`、`supplier_lifecycle_process`、`item_structure`、`work_definition_sequence`、`key_schema`、`enum_type`、`rebate_...` 等；按依赖方向规则逐项反转或登记证据快照。
- **不存在目标**：`category`、`site`（P0 必修）。

### A.4 当前反向交易依赖（MD-DEP-02 明细）

`promotion_rule -> promotion`；`rebate_accrual_calendar -> rebate_accrual`；`rebate_settlement_calendar -> rebate_settlement`；`supplier_qualification -> supplier_lifecycle_process`；`config_rule -> item_structure`；`rebate_eligibility -> key_schema`。
