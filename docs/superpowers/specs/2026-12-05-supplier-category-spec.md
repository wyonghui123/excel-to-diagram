# 供应商分类与品类管理规格草案

> **版本**：v0.1 | **日期**：2026-12-05 | **状态**：草案（仅对象与规则，未实现）
>
> **上游研究**：本会话「供应商分类和品类」头部产品研究（SAP Ariba / Oracle Fusion / Coupa / JAGGAER / Ivalua / GEP / Zycus / 甄云 / 企企通 / 金蝶 / 用友；公开资料 2026-12）
>
> **关联规格**：
> - [供应商生命周期管理规格](2026-12-05-supplier-lifecycle-spec.md)（阶段、临时供应商、下游闸门）
> - [供应商生命周期头部研究](../../specs/research-supplier-lifecycle-landscape-2026-12-05.md)
> - 平台分层执行内核、规则模型（`rules` 派生自 `transitions`）
>
> **范围**：品类主数据（树）、供应商×品类授权（ASL）、分类轴、下游闸门、派生分级。
> **非目标**：品类策略寻源执行、招投标算法、 spend 立方体、外部标准全量导入、品类经理绩效考核。

---

## 0. 实现契约摘要（实现期只读本节）

1. **两个新对象**：`supplier_category`（品类树，独立主数据）+ `vendor_category`（供应商×品类授权，ASL）。
2. **一条映射**：`item_groups.supplier_category_id`（可空 FK）建立「物料组 → 采购品类」唯一映射；物料经 `item.item_group_id` 派生品类。
3. **分类与分级分离**：`supplier_type` 等是**分类轴**（存储）；A/B/C、Kraljic、绩效、风险是**分级**（派生投影，不落列）。
4. **ASL 是唯一授权真源**：供应商能否在某品类供货，只经 `VendorCategoryService.is_authorized()` 单点判定（`status='approved'` + 有效期 + 供应商 `lifecycle_stage`）；禁止调用方自行拼条件，禁止在 `vendor_account` 加品类数组或在单据上复制授权。
5. **ASL 六态**：`pending → approved → suspended → approved`；`approved/suspended → expired`；任意 → `revoked`；`rejected/expired/revoked → pending`（重新申请）。
6. **有效期与临时期对齐**：临时授权上限的**真源是 `party_relation.temporary_valid_to`**；ASL 的 `valid_to` 只是受限期镜像，仅当供应商当前阶段为 `temporary` 时施加约束。供应商转 `qualified` 时由服务重设 ASL 有效期；到期回 `prospective` 时临时 ASL 置 `expired`。`source` 只记录来源，不参与资格判定。
7. **供应商黑名单/退出级联**：`blacklisted` / `exited` 触发该供应商全部 ASL `revoke`；`suspend` 触发 `suspend`。反向不自动恢复，`resume` 后 ASL 保持 `suspended`，需重新审批。
8. **闸门只卡新承诺**：采购订单、采购合同、寻源授标提交时校验 ASL；收货、发票、付款不受影响。初期 `warn`，验证后 `enforce`（参数 `supplier.category.gate_mode`）。
9. **品类策略只能收紧**：策略求值顺序固定为「平台硬红线（生命周期）→ 品类策略 → ASL 状态」，冲突取最严；品类字段不能放开临时供应商禁合同等平台红线。
10. **元数据驱动**：阶段/迁移/动作/权限/枚举全部在 YAML；`transitions` 为运行时唯一真源，`rules` 派生；动作动词登记到 `_transition_actions.yaml`；服务只做编排与前置校验。
11. **写保护**：`supplier_category.status`、`vendor_category.status/valid_*` 只能经动作修改，通用 CRUD 直改拒绝（新增守卫拦截器，优先级 46）。
12. **迁移 v470**：两张新表 + `item_groups` 一列；全部可空/有默认，无存量回填。
13. **历史可复现**：提交时的授权结论写入授权事件日志（`vendor_category_authorization_event`），作为「当时是否已授权」的唯一历史真源；单据不加快照列。完整真源归属见 §10。

---

## 1. 结论与设计决策

### 1.1 头部产品共性（研究结论）

| 结论 | 证据（产品） | 本方案落点 |
|---|---|---|
| 分类（是什么）与分级（多重要）分离 | Coupa 供应商分级、Oracle 供应商分类、SAP 供应商等级 | `supplier_type` 存储；A/B/C、Kraljic 派生 |
| 品类是独立主数据，不是供应商属性 | Ariba commodity、Oracle category、Coupa commodity、甄云品类 | 独立 `supplier_category` 树 |
| 品类树与物料分类可以不同 | Oracle browsing category vs item category | `supplier_category` 与 `item_group` 分离，仅建立映射 |
| 供应商×品类是带状态的授权关系 | Oracle ASL、Ariba qualification by commodity、Coupa supplier-commodity | `vendor_category`（ASL） |
| 品类层级不限层，父类隐含子类 | Oracle category hierarchy | 树形 `parent_id` + 物化 `path` + 默认最大 4 层（可配） |
| 标准品类编码需要映射 | UNSPSC / eCl@ss / GS1 GPC / NAICS | P1 `supplier_category_mapping` |
| 品类策略驱动寻源与合同 | Ariba category strategy、Coupa category | P1 品类策略字段；P0 仅两个硬开关 |

### 1.2 三个容易混淆的概念

| 概念 | 定义 | 存储 |
|---|---|---|
| **供应商类型（分类）** | 供应商主体性质与供应范围，如制造商/贸易商/服务商 | `vendor_account.supplier_type`（P0）、`supply_scope`（P2） |
| **采购品类（品类）** | 企业采购支出的分类树，如「IT > 硬件 > 服务器」 | `supplier_category` |
| **供应商分级（分级）** | 对某供应商重要度/绩效/风险的量化分档，如 A/B/C、杠杆/战略 | **派生，不落列** |

> 反例：把「战略供应商」做成 `supplier_category` 节点，或把「A 级」做成 `vendor_account` 字段。两者都会与品类/绩效真源冲突。

### 1.3 为什么不复用 `item_type` / `item_group`

**结论：不复用，只建立映射。** 现有物料侧字段回答的是「这个物料是什么」，采购品类回答的是「这笔支出由谁管理、谁有资格供货」，两者不是同一事实。

| 现有字段 | 实际语义 | 能否承载采购品类 | 原因 |
|---|---|---|---|
| `items.item_type` | 物料**本体性质**：`goods` / `service` | 否 | 只是一个取值维度；服务类物料可能落在多个采购品类（如 IT 服务、保洁服务、工程服务） |
| `items.item_group_id` + `item_group` 树 | 物料**归类**：按材质/工艺/用途分组，服务于库存、资产、费用判定 | 否 | 树的划分口径面向物料主数据，可能按材质/工艺，而采购品类按支出与供应市场划分；且 `item_group` 已承担 `default_charge_basis` / `default_asset_category_code` 等财务语义，混入采购治理会让物料主数据背两套职责 |
| `item_group.parent_id` | 物料组的层级 | 否 | 层级口径不同：物料组可有 5 层材质分类，采购品类通常 3–4 层支出分类，父类含义不一致 |
| `purchase_order_line.item_id` | 单据行 | 否 | 单据只能引用，不能反向定义品类；更不能存「已授权」 |

**复用的四个后果**：

1. **口径混用**：采购分析按支出分类，库存/资产按物料属性分类，混在一棵树后无法同时满足两种报表。
2. **治理耦合**：物料主数据调整一个物料组，会改变供应商授权范围和已提交单据的品类归属。
3. **基数不匹配**：供应商×品类是多对多授权；物料组是物料主数据上的单值归类，无法表达「一个供应商只被批准其中两个物料组」。
4. **历史失真**：物料组后续调整会回溯改变历史单据的品类，除非在单据上做快照，从而引入第二真源。

**研究依据**：Oracle 明确区分 item category（物料目录浏览）与 procurement category（采购品类）；Ariba 用 commodity 管理供应商资质与支出，与物料主数据分离；Coupa 的 commodity 同样独立于 item category。上一轮头部产品研究已覆盖该结论。

**唯一连接方式**（本 spec 采用）：

```
items.item_group_id ──→ item_groups.supplier_category_id ──→ supplier_categories
```

- 一个物料组最多归一个采购品类；一个品类可覆盖多个物料组；允许物料组未分类（`NULL`）。
- `item_type='service'` 只作为**创建品类时的默认建议**（建议 `category_type='service'`），不做运行时派生，也不覆盖人工选择。
- 禁止在 `items` 上再加 `supplier_category_id`，否则与物料组映射形成两个品类来源。

---

## 2. 概念模型

```mermaid
erDiagram
    party ||--o{ party_relation : "身份→关系"
    party_relation ||--o| vendor_account : "vendor 档案"
    party_relation ||--o{ vendor_category : "ASL"
    supplier_category ||--o{ vendor_category : "被授权"
    supplier_category ||--o{ supplier_category : "父子"
    supplier_category ||--o{ item_group : "品类映射"
    item_group ||--o{ items : "物料归组"
    purchase_order_line }o--|| items : "下单物料"
    supplier_category ||--o{ supplier_category_mapping : "外部标准映射(P1)"
```

关键路径：

```
采购订单行 → item_id → item.item_group_id → item_group.supplier_category_id
          → vendor_category(vendor_relation_id, supplier_category_id)
```

**单一事实**：单据不保存「供应商有哪个品类」的副本；提交时按上述路径实时求值，命中不到则按 `gate_mode` 处理（warn 放行并提示 / enforce 拒绝）。

---

## 3. 对象定义

### 3.1 `supplier_category`（采购品类）

| 项 | 值 |
|---|---|
| 表名 | `supplier_categories` |
| 显示名 | 采购品类 |
| 定位 | 独立树形主数据，被 ASL、物料组、品类策略引用 |
| 组织范围 | `global`（集团统一品类树；法人差异由 ASL 的 `vendor_relation_id.le_org_id` 表达） |
| 删除策略 | `restrict`（有子节点 / 有 ASL / 有物料组映射时禁止删除，只能停用） |
| 审计 | 全量启用（create/update/delete/associate/dissociate） |
| 显示字段 | `name` |

**字段**

| 字段 | 类型 | 必填 | 唯一 | 说明 |
|---|---|---|---|---|
| `id` | integer | 是 | 是 | 技术主键 |
| `code` | string(50) | 是 | 是 | 品类编码，`^[A-Za-z0-9][A-Za-z0-9_\-]*$`，创建后不可改 |
| `name` | string(100) | 是 | 否 | 品类名称 |
| `parent_id` | integer | 否 | 否 | 父品类；空 = 根节点 |
| `path` | string(500) | 是 | 否 | 物化路径，段值取各级 `code`（如 `/IT/HW/SRV/`）；**层级 = 路径段数，不单独落列**；由写前派生钩子维护，禁止人工写 |
| `status` | string | 是 | 否 | `active` / `inactive`，默认 `active` |
| `category_type` | string | 是 | 否 | `direct`（直接物料）/ `indirect`（间接采购）/ `service`（服务）/ `capex`（资本支出） |
| `is_contract_required` | boolean | 是 | 否 | 该品类新承诺必须挂采购合同；默认 `false` |
| `is_temporary_vendor_allowed` | boolean | 是 | 否 | 是否允许临时供应商供货；默认 `true` |
| `category_manager_employee_id` | integer | 否 | 否 | 品类经理（P1 启用审批流） |
| `description` | text | 否 | 否 | 说明 |
| `created_at` / `updated_at` | datetime | 是 | 否 | 平台审计字段 |

**索引**

- `UNIQUE(code)`
- `INDEX(parent_id)`
- `INDEX(status, category_type)`
- `INDEX(path)`（前缀查询用）

**YAML 骨架（示意，不是最终文件）**

```yaml
id: supplier_category
name: 采购品类
table_name: supplier_categories
display_name_field: name
aspects: [audit_aspect]

org_scope:
  mode: global

deletion_policy:
  mode: restrict
  restrict_on:
    - {table: supplier_categories, foreign_key: parent_id, message: 存在子品类}
    - {table: vendor_categories, foreign_key: supplier_category_id, message: 存在供应商品类授权}
    - {table: item_groups, foreign_key: supplier_category_id, message: 存在物料组映射}

fields:
  - {id: code, type: string, required: true, unique: true, max_length: 50, semantics: {business_key: true, immutable: true}}
  - {id: name, type: string, required: true, max_length: 100}
  - {id: parent_id, type: integer, required: false}
  - {id: path, type: string, required: true, max_length: 500, semantics: {readonly: true}}
  - id: status
    type: string
    required: true
    default: active
    enum_values:
      - {value: active, label: 启用, is_initial: true}
      - {value: inactive, label: 停用}
  - id: category_type
    type: string
    required: true
    enum_values:
      - {value: direct, label: 直接物料, is_initial: true}
      - {value: indirect, label: 间接采购}
      - {value: service, label: 服务}
      - {value: capex, label: 资本支出}
  - {id: is_contract_required, type: boolean, required: true, default: false}
  - {id: is_temporary_vendor_allowed, type: boolean, required: true, default: true}

transitions:
  # 复用平台标准动作，无需在 _transition_actions.yaml 新增动词
  - {action: activate,   from: [inactive], to: active}
  - {action: deactivate, from: [active],   to: inactive}
```

> `activate` / `deactivate` 是平台标准动作；`path` 的维护不通过 `transitions`，而是由 `SupplierCategoryService` 在写入钩子中重算（SC-R04）。

### 3.2 `vendor_category`（供应商品类授权 / ASL）

| 项 | 值 |
|---|---|
| 表名 | `vendor_categories` |
| 显示名 | 供应商品类授权 |
| 定位 | 供应商（关系行）× 品类的带状态授权关系；ASL 唯一真源 |
| 组织范围 | 随 `vendor_relation_id`（`party_relation.le_org_id`），不单独设 `org_scope` |
| 删除策略 | 服务级 `restrict`：ASL 无下游外键，`restrict_on` 留空；仅 `pending/rejected/revoked` 可物理删除，生效态必须走 `revoke`（VC-R14） |
| 审计 | 全量启用；`status` 变更必须记录原因 |
| 显示字段 | 由前端拼接「供应商名 / 品类名」 |

**字段**

| 字段 | 类型 | 必填 | 唯一 | 说明 |
|---|---|---|---|---|
| `id` | integer | 是 | 是 | 技术主键 |
| `vendor_relation_id` | integer | 是 | 联合 | 指向 `party_relations.id`，且 `role='vendor'` |
| `supplier_category_id` | integer | 是 | 联合 | 指向 `supplier_categories.id` |
| `status` | string | 是 | 否 | `pending/approved/suspended/expired/revoked/rejected`，默认 `pending` |
| `valid_from` | date | 是 | 否 | 生效日，默认当日 |
| `valid_to` | date | 否 | 否 | 失效日；空 = 长期。临时授权时不得晚于 `party_relation.temporary_valid_to`（受限期镜像，由生命周期服务同步，禁止独立延长） |
| `source` | string | 是 | 否 | `manual` / `sourcing` / `qualification` / `temporary_grant` / `import` |
| `is_preferred` | boolean | 是 | 否 | 首选供应商标记，默认 `false`（P1 参与分配） |
| `status_reason` | string(500) | 否 | 否 | 最近一次状态变更原因（挂起/拒绝/撤销必填） |
| `approved_by` | integer | 否 | 否 | 审批人（employee） |
| `approved_at` | datetime | 否 | 否 | 审批时间 |
| `remark` | string(500) | 否 | 否 | 备注 |
| `created_at` / `updated_at` | datetime | 是 | 否 | 平台审计字段 |

**唯一与索引**

- `UNIQUE(vendor_relation_id, supplier_category_id)`：同一供应商同一品类只有一条授权记录，禁止重复建档（重新申请复用原行）。
- `INDEX(supplier_category_id, status)`
- `INDEX(vendor_relation_id, status)`
- `INDEX(status, valid_to)`（到期扫描）
- `INDEX(status, is_preferred)`

**YAML 骨架（示意）**

```yaml
id: vendor_category
name: 供应商品类授权
table_name: vendor_categories
display_name_field: supplier_category_id
aspects: [audit_aspect]

deletion_policy:
  mode: restrict
  # ASL 无下游外键；删除限制由 VendorCategoryService 实施（VC-R14），故此处刻意为空
  restrict_on: []

fields:
  - {id: vendor_relation_id, type: integer, required: true}
  - {id: supplier_category_id, type: integer, required: true}
  - id: status
    type: string
    required: true
    default: pending
    enum_values:
      - {value: pending, label: 待审批, is_initial: true, category: active}
      - {value: approved, label: 已批准, category: active}
      - {value: suspended, label: 已挂起, category: inactive}
      - {value: expired, label: 已过期, category: inactive}
      - {value: revoked, label: 已撤销, category: inactive}
      - {value: rejected, label: 已拒绝, category: inactive}
  - {id: valid_from, type: date, required: true}
  - {id: valid_to, type: date, required: false}
  - id: source
    type: string
    required: true
    enum_values:
      - {value: manual, label: 人工授权, is_initial: true}
      - {value: sourcing, label: 寻源结果}
      - {value: qualification, label: 准入带入}
      - {value: temporary_grant, label: 临时授权}
      - {value: import, label: 批量导入}
  - {id: is_preferred, type: boolean, required: true, default: false}
  - {id: status_reason, type: string, max_length: 500}
  - {id: approved_by, type: integer}
  - {id: approved_at, type: datetime}

transitions:
  # 运行时唯一真源；前端状态按钮读 transitions API。若补 rules 只能是派生镜像。
  - {from: pending,  to: approved,  action: approve, reason_required: false}
  - {from: pending,  to: rejected,  action: reject,  reason_required: true}
  - {from: approved, to: suspended, action: suspend, reason_required: true}
  - {from: suspended, to: approved, action: resume, reason_required: true}
  - {from: approved, to: expired,  action: expire}
  - {from: suspended, to: expired, action: expire}
  - {from: pending,  to: revoked,  action: revoke, reason_required: true}
  - {from: approved, to: revoked,  action: revoke, reason_required: true}
  - {from: suspended, to: revoked, action: revoke, reason_required: true}
  - {from: expired,  to: revoked,  action: revoke, reason_required: true}
  - {from: rejected, to: pending,  action: reapply}
  - {from: expired,  to: pending,  action: reapply}
  - {from: revoked,  to: pending,  action: reapply}
```

> 动作动词（`approve/reject/suspend/resume/expire/revoke/reapply`）必须登记到 `meta/schemas/_transition_actions.yaml`，`action_ref` 形如 `vendor_category:approve`；`activate/deactivate` 使用平台标准动作 id 作为 `permission`。

### 3.3 `supplier_category_mapping`（外部标准映射，P1）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键 |
| `supplier_category_id` | integer | 指向品类 |
| `standard` | string | `unspsc` / `eclass` / `gs1_gpc` / `naics` / `legacy_erp` |
| `external_code` | string | 外部编码 |
| `external_name` | string | 外部名称快照 |

- `UNIQUE(standard, external_code)`：一个外部码只能映射到一个内部品类（避免重复归类）。
- 允许一个内部品类映射多个外部码。
- **单一事实约束**：该映射只用于分类对标/导入建议，**不参与闸门求值**；物料归属品类仍以 `item_group.supplier_category_id` 为唯一路径，避免同一物料出现两条品类来源。
- P0 不建表，不阻塞主流程；导入/对标时再启用。

### 3.4 既有对象的最小扩展

| 对象 | 变更 | 阶段 | 理由 |
|---|---|---|---|
| `item_group` | 新增 `supplier_category_id`（integer，可空，`FK → supplier_categories.id`） | P0 | 唯一映射路径 `item → item_group → supplier_category`；不引入联表 |
| `item_group` | 索引 `INDEX(supplier_category_id)` | P0 | 品类反查物料组 |
| `vendor_account` | 新增 `supplier_type`（`manufacturer/trader/agent/service_provider/individual`，**可空 = 未分类**，不设默认值） | P0 | 分类轴；原 `vendor_type` 已删除，不复用同名；不用默认值伪造事实 |
| `vendor_account` | 新增 `supply_scope`（`local/regional/national/global`，可空） | P2 | 供应范围；避免与品类混用 |

**规则**：`item_group.supplier_category_id` 只能指向 `active` 品类；品类停用后，既有映射保留（历史可读），但不得新增/改为该品类。

### 3.5 `vendor_category_authorization_event`（提交授权事件，append-only）

| 项 | 值 |
|---|---|
| 表名 | `vendor_category_authorization_events` |
| 显示名 | 供应商品类授权判定事件 |
| 定位 | 闸门每次判定写一条；「提交时是否已授权」的唯一历史真源（GATE-R11） |
| 写入 | 只允许 INSERT；禁止 UPDATE / DELETE；不提供通用 CRUD 写入口（`skip_generic_api: true`） |
| 审计 | 关闭（事件本身即审计）；随单据事务提交，单据回滚则事件一并回滚 |
| 保留 | 与单据同期保留；归档策略另行定义 |

**字段**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 自增主键（事件序号） |
| `vendor_relation_id` | integer | 是 | 被判定供应商关系 |
| `supplier_category_id` | integer | 否 | 求值到的品类；物料未映射品类时为空（`SUPPLIER_CATEGORY_MISSING`） |
| `asl_id` | integer | 否 | 命中的 ASL 行；无 ASL 时为空 |
| `decision` | string | 是 | `allow` / `warn` / `deny`（按当时 `gate_mode` 与实际判定） |
| `reason_code` | string(64) | 否 | 拒绝/告警错误码，如 `VENDOR_CATEGORY_NOT_APPROVED`；放行时为空 |
| `gate_mode` | string | 是 | 判定时生效的全局 `off/warn/enforce` |
| `as_of` | date | 是 | 判定基准日 |
| `document_type` | string(40) | 是 | `purchase_order` / `purchase_contract` / `supplier_award` |
| `document_id` | integer | 否 | 单据主键（草稿提交时可能尚未落库） |
| `document_no` | string(64) | 否 | 单据号 |
| `document_line_id` | integer | 否 | 单据行；头级判定时为空 |
| `item_id` | integer | 否 | 触发判定的物料；头级或合同行无物料时为空 |
| `org_id` | integer | 否 | 单据组织（用于解释法人匹配结果） |
| `created_at` | datetime | 是 | 事件时间 |

**索引**

- `INDEX(vendor_relation_id, supplier_category_id, as_of)`
- `INDEX(document_type, document_no)`
- `INDEX(created_at)`

**YAML 要点（示意）**

```yaml
id: vendor_category_authorization_event
name: 供应商品类授权判定事件
table_name: vendor_category_authorization_events
skip_generic_api: true

semantics:
  meaning: 提交时品类授权判定记录
  category: auxiliary

audit:
  enabled: false

deletion_policy:
  mode: restrict
  restrict_on: []
```

> **单一事实**：单据不存「已授权」快照列；历史复现只读本事件表。本表不参与运行时判定，判定仍走 ASL 当前状态（GATE-R09）。

### 3.6 派生分级（不是对象）

| 分级 | 输入 | 输出 | 存储 |
|---|---|---|---|
| ABC / 花费分层 | 近 12 个月采购金额 | `A/B/C` | 否，读模型 |
| Kraljic 象限 | 花费金额 + 供应风险 | `strategic/leverage/bottleneck/non_critical` | 否，读模型 |
| 绩效等级 | 交付、质量、价格、服务评分 | `A/B/C/D` | 否，读模型（绩效对象 P2） |
| 风险等级 | 资质到期、黑名单、财务/合规信号 | `low/medium/high` | 否，读模型 |

**契约**：`SupplierSegmentationService.get_segmentation(vendor_relation_id)` 返回上述四类结果；不得新增 `vendor_account.tier` / `kraljic` 等列，避免与计算口径漂移。

---

## 4. 规则清单

> 强制点缩写：**DB** = 唯一索引/外键；**SVC** = 服务前置校验；**IFC** = 守卫拦截器；**GATE** = 下游闸门；**JOB** = 定时作业；**SEG** = 派生读模型。

### 4.1 品类树规则（SC）

| ID | 规则 | 强制点 | 错误码 | 验收 |
|---|---|---|---|---|
| SC-R01 | `code` 全局唯一且不可修改 | DB + SVC | `SUPPLIER_CATEGORY_CODE_DUPLICATE` | 重复创建/改码被拒 |
| SC-R02 | 父子关系禁止成环：`parent_id` 不能是自己或自己的后代 | SVC | `SUPPLIER_CATEGORY_TREE_CYCLE` | 把自己挂到自己子孙下被拒 |
| SC-R03 | 层级上限默认 4，参数 `supplier.category.max_depth` 可调；超限拒绝 | SVC | `SUPPLIER_CATEGORY_DEPTH_EXCEEDED` | 第 5 层创建被拒 |
| SC-R04 | `path` 是树位置唯一真源，由服务在 create/update/移动时重算，客户端传值忽略；层级由 `path` 段数派生，不落列 | SVC | — | 手工篡改无效；移动父节点后子孙 `path` 同步更新 |
| SC-R05 | 父品类必须为 `active`；父停用时不得新增/激活子品类 | SVC | `SUPPLIER_CATEGORY_PARENT_INACTIVE` | 停用父下新建子被拒 |
| SC-R06 | 停用父品类时，若存在 `active` 子品类，拒绝停用 | SVC | `SUPPLIER_CATEGORY_HAS_ACTIVE_CHILDREN` | 先停子再停父 |
| SC-R07 | 停用品类不级联改 ASL；只阻止**新**ASL、新承诺，既有 ASL 保留但闸门拒绝 | SVC + GATE | `SUPPLIER_CATEGORY_INACTIVE` | 停用后旧单据可结算，新 PO 被拒 |
| SC-R08 | 删除限制：存在子品类 / ASL / 物料组映射时禁止删除，只能停用；不按「历史单据」判断（单据不存品类，无法判定） | DB + SVC | `SUPPLIER_CATEGORY_IN_USE` | 有引用时删除被拒 |
| SC-R09 | `category_type` 创建后可改，但已有 ASL 时修改需二次确认并记审计 | SVC | — | 审计可见变更前后值 |
| SC-R10 | `is_contract_required=true` 时，该品类新采购订单必须关联已生效采购合同（P1 启用） | GATE | `SUPPLIER_CATEGORY_CONTRACT_REQUIRED` | P0 仅存字段不拦截 |

### 4.2 供应商品类授权规则（VC）

| ID | 规则 | 强制点 | 错误码 | 验收 |
|---|---|---|---|---|
| VC-R01 | `(vendor_relation_id, supplier_category_id)` 唯一；重复创建返回既有行并提示走 `reapply` | DB + SVC | `VENDOR_CATEGORY_DUPLICATE` | 同供应商同品类不能两条 |
| VC-R02 | `vendor_relation_id` 必须存在且 `role='vendor'`；customer 关系拒绝 | SVC | `VENDOR_CATEGORY_VENDOR_ONLY` | 挂客户关系被拒 |
| VC-R03 | 供应商阶段只允许 `qualified` / `temporary` 申请或批准 ASL；`registered/prospective/suspended/blacklisted/exited` 拒绝 | SVC | `VENDOR_CATEGORY_VENDOR_STAGE_INVALID` | 潜在供应商申请被拒 |
| VC-R04 | `valid_from` 必填、默认当日；`valid_to` 可空；`valid_from <= valid_to` | SVC | `VENDOR_CATEGORY_VALIDITY_INVALID` | 倒挂日期被拒 |
| VC-R05 | **仅当供应商当前 `lifecycle_stage='temporary'`** 时施加临时窗口：ASL 的 `valid_from/valid_to` 必须落在 `party_relation.temporary_valid_from/to` 内。转 `qualified` 后由服务重设有效期，不再受旧窗口约束；`source` 只记来源，不作为判定依据 | SVC | `VENDOR_CATEGORY_VALIDITY_INVALID` | 临时阶段超窗被拒；转合格后不受旧窗限制 |
| VC-R06 | 品类 `is_temporary_vendor_allowed=false` 时，禁止为临时供应商批准该品类 ASL | SVC | `VENDOR_CATEGORY_TEMPORARY_FORBIDDEN` | 临时供应商申请被拒 |
| VC-R07 | 品类 `status='inactive'` 时，禁止新建或批准 ASL | SVC | `SUPPLIER_CATEGORY_INACTIVE` | 停用品类不能授权 |
| VC-R08 | 仅 `pending → approved/rejected` 可审批；审批人不得为空（服务端从会话注入） | SVC | `VENDOR_CATEGORY_APPROVAL_FORBIDDEN` | 非 pending 审批被拒 |
| VC-R09 | `suspended/rejected/revoked` 必须填写 `status_reason`；`approved` 时清空挂起原因 | SVC | `VENDOR_CATEGORY_REASON_REQUIRED` | 无原因挂起被拒 |
| VC-R10 | `valid_to < 当日` 的记录不得批准；已在 `approved` 的按 JOB 过期 | SVC + JOB | `VENDOR_CATEGORY_EXPIRED` | 过期日审批被拒 |
| VC-R11 | `revoked` 后不可直接恢复，只能 `reapply → pending` 重新审批 | SVC（状态机） | `VENDOR_CATEGORY_INVALID_TRANSITION` | revoked 直接 resume 被拒 |
| VC-R12 | `status/valid_from/valid_to/approved_by/approved_at` 只能经动作变更，通用 CRUD 直改拒绝 | IFC | `VENDOR_CATEGORY_PROTECTED_FIELD` | PATCH 直改状态被拒 |
| VC-R13 | 首选作用域 = 「品类 + 法人」；同一作用域只有一条 `is_preferred=true`。法人来自 `vendor_relation.le_org_id`，不在本表冗余，由服务 join 校验（不做全局部分唯一索引；P1 启用） | SVC | `VENDOR_CATEGORY_PREFERRED_DUPLICATE` | 同法人同品类第二条首选被拒；不同法人可各有一个首选 |
| VC-R14 | ASL 无下游外键，`deletion_policy.restrict_on` 刻意留空；只有 `pending/rejected/revoked` 可物理删除，`approved/suspended/expired` 必须先 `revoke`；供应商存在 `approved` ASL 时禁止删除 `vendor_account` | SVC | `VENDOR_CATEGORY_IN_USE` | 非法删除被拒；删除限制由服务而非数据库外键实施 |
| VC-R15 | 每次状态变更记录审计（操作人、前后状态、原因、时间） | 审计 | — | 审计可追溯到勾稽 |

### 4.3 与供应商生命周期的联动（LINK）

| ID | 规则 | 强制点 | 错误码 | 验收 |
|---|---|---|---|---|
| LINK-R01 | 供应商 `suspend` 成功后，其全部 `approved` ASL 置 `suspended`，原因 `vendor_suspended`；`pending` 保持原状（审批时按 VC-R03 阶段校验自然被拒） | SVC（生命周期服务回调） | — | 挂起后已批 ASL 不可用，待批行不被伪造成挂起 |
| LINK-R02 | 供应商 `blacklist` / `exit` 成功后，其全部未终态 ASL 置 `revoked`，原因 `vendor_blacklisted/vendor_exited` | SVC | — | 黑名单后 ASL 全撤销 |
| LINK-R03 | 供应商 `resume` 后，ASL **不自动恢复**；保持 `suspended`，需品类负责人重新 `resume` 审批 | SVC（明确不做） | — | resume 供应商后 ASL 仍不可用 |
| LINK-R04 | 供应商离开 `temporary` 时按**当前阶段**处理临时 ASL：转 `qualified` → 服务重设 `valid_to`（清空=长期或按审批决定），状态保持 `approved`；到期回 `prospective` → 置 `expired`。`source` 保持 `temporary_grant` 仅用于溯源，不改写 | SVC | — | 转合格后不受旧临时窗限制；到期后临时 ASL 失效 |
| LINK-R05 | 供应商 `reapply` 回到 `registered` 时，不恢复任何历史 ASL | SVC | — | 再准入需重新授权 |
| LINK-R06 | 联动写入必须复用 `VendorCategoryService` 动作，不得直接 `UPDATE status` | 代码守卫 | — | 层守卫/状态投影检查通过 |

### 4.4 下游闸门规则（GATE）

| ID | 规则 | 作用对象 | 错误码 |
|---|---|---|---|
| GATE-R01 | 提交/确认新承诺时，按 `item → item_group → supplier_category` 求品类；找不到品类时按 `gate_mode`：`off` 放行、`warn` 放行并提示、`enforce` 拒绝 | 采购订单、采购合同、寻源授标 | `SUPPLIER_CATEGORY_MISSING` |
| GATE-R02 | 供应商在该品类必须有 `status='approved'` 且 `valid_from <= 当日 <= valid_to（或空）` 的 ASL | 同上 | `VENDOR_CATEGORY_NOT_APPROVED` |
| GATE-R03 | 品类必须 `active`；停用品类拒绝新承诺 | 同上 | `SUPPLIER_CATEGORY_INACTIVE` |
| GATE-R04 | 供应商阶段必须为 `qualified` 或 `temporary`（沿用生命周期闸门）；临时供应商仍禁合同/授标转合同 | 同上 | `SUPPLIER_TEMPORARY_CONTRACT_FORBIDDEN` |
| GATE-R05 | 一张单据多行多品类时，逐行校验；任一行不满足即整单拒绝（enforce） | 同上 | 首个失败行错误码 |
| GATE-R06 | 草稿不校验；提交/确认时校验；已提交单据改供应商需重新校验 | 同上 | — |
| GATE-R07 | 收货、发票、付款、寄售结算不校验 ASL，仅沿用生命周期既有规则 | 结算类 | — |
| GATE-R08 | 闸门只读 ASL，不得在单据上持久化「已授权」布尔值；历史复现统一走 GATE-R11 的授权事件日志 | 实现约束 | — |
| GATE-R09 | **唯一判定入口**：所有调用方必须经 `VendorCategoryService.is_authorized(vendor_relation_id, category_id, on_date)`；返回 `{decision, reason, as_of, asl_id}`；禁止单据/服务自行查表拼「status + 有效期 + 阶段」 | 实现约束 | — |
| GATE-R10 | **策略求值顺序**固定：平台硬红线（生命周期，如临时禁合同）→ 品类策略（`is_contract_required` / `is_temporary_vendor_allowed`，只能收紧）→ ASL 状态；同层冲突取最严。`gate_mode` 仅全局，不做品类级覆盖 | 实现约束 | — |
| GATE-R11 | 每次提交判定写一条授权事件：`vendor_relation_id`、`supplier_category_id`、`asl_id`、`decision`、`reason`、`as_of`、单据类型与单号；该事件是「提交时是否已授权」的唯一历史真源 | 事件日志 | — |

**参数**

| 参数 | 取值 | 默认 | 说明 |
|---|---|---|---|
| `supplier.category.gate_mode` | `off/warn/enforce` | `warn` | 分阶段上线 |
| `supplier.category.gate_objects` | JSON 数组 | `["purchase_order","purchase_contract","supplier_award"]` | 可关闭个别单据 |
| `supplier.category.max_depth` | int | `4` | 品类树层级上限 |

### 4.5 派生分级规则（SEG）

| ID | 规则 | 说明 |
|---|---|---|
| SEG-R01 | 分级结果只经 `SupplierSegmentationService` 输出，不写库、不复制到 `vendor_account` | 避免口径漂移 |
| SEG-R02 | ABC 分层按近 12 个月采购金额降序累计：A ≤ 80%、B ≤ 95%、其余 C；无交易 = `unrated` | 参数可配 |
| SEG-R03 | Kraljic 象限按「花费分位 × 供应风险分位」计算；风险输入缺失时返回 `unknown`，不得猜测 | 缺数据不造数 |
| SEG-R04 | 绩效等级只消费绩效对象结果；绩效对象不存在时返回 `null` | P2 |
| SEG-R05 | 所有分级输出必须带 `as_of` 日期与计算版本号，便于复现 | 可审计 |

### 4.6 元数据驱动与实现约束（MD）

| ID | 规则 |
|---|---|
| MD-R01 | 状态机以 `transitions` 为运行时唯一真源；`rules` 由生成器派生，禁止手写重复规则 |
| MD-R02 | 每个动作动词登记 `_transition_actions.yaml`；`action_ref` 为 `<object>:<verb>` |
| MD-R03 | 新增文件：`meta/schemas/supplier_category.yaml`、`meta/schemas/vendor_category.yaml`、`meta/schemas/vendor_category_authorization_event.yaml`；迁移 `meta/migrations/v470__supplier_category_and_asl.py` |
| MD-R04 | 服务：`supplier_category_service.py`（树操作/校验）、`vendor_category_service.py`（授权/状态/联动） |
| MD-R05 | 守卫：`SupplierCategoryGuardInterceptor`（保护 path/status）、`VendorCategoryGuardInterceptor`（保护 status/valid/审批字段），优先级 46 |
| MD-R06 | 枚举 `vendor_category_status`、`supplier_category_type` 走字典（`enum_type` + `enum_value`），`is_system=1` 保护预置值 |
| MD-R07 | 权限码：`supplier_category:view/create/update/delete/activate/deactivate`；`vendor_category:view/create/update/delete/approve/reject/suspend/resume/revoke/expire` |
| MD-R08 | 菜单：品类树单独菜单；ASL 作为供应商档案子分区（`child_sections`），不单独建菜单 |
| MD-R09 | 不改 `purchase_order_line` / `purchase_contract` 表结构；闸门实时求值；历史口径只走 GATE-R11 授权事件，不加快照列（确需性能优化时另立迁移并登记第二真源豁免） |
| MD-R10 | 单位/日期/空值处理复用 `meta/core/coercion.py`；控制参数读取复用 `parameter_reader.py`，不新写 helper |

### 4.7 作业规则（JOB）

| ID | 规则 |
|---|---|
| JOB-R01 | 新增 `vendor_category_expiry` 日作业，cron `40 5 * * *`；扫描 `approved/suspended` 且 `valid_to < 当日` 的 ASL，置 `expired` |
| JOB-R02 | 到期作业幂等：重复执行不产生第二条过期记录；原因写 `expired_by_job` |
| JOB-R03 | 到期前预警参数 `supplier.category.expiry_warn_days`（默认 30），输出临期清单，不自动续期 |
| JOB-R04 | 作业失败逐行记录，不整批回滚；返回 `{run_date, expired, expiring, failed}` |
| JOB-R05 | 作业只改 ASL，不改供应商阶段；临时供应商到期仍由生命周期作业处理 |

---

## 5. 错误码汇总

| 错误码 | 触发 | 提示 |
|---|---|---|
| `SUPPLIER_CATEGORY_CODE_DUPLICATE` | 编码重复 | 品类编码已存在 |
| `SUPPLIER_CATEGORY_TREE_CYCLE` | 父子成环 | 不能将品类挂到自身或子品类下 |
| `SUPPLIER_CATEGORY_DEPTH_EXCEEDED` | 超层级 | 品类层级超过上限 |
| `SUPPLIER_CATEGORY_PARENT_INACTIVE` | 父停用 | 父品类已停用，不能新增子品类 |
| `SUPPLIER_CATEGORY_HAS_ACTIVE_CHILDREN` | 停用有子 | 请先停用子品类 |
| `SUPPLIER_CATEGORY_IN_USE` | 删除被引用 | 品类已被引用，请改为停用 |
| `SUPPLIER_CATEGORY_INACTIVE` | 停用品类被使用 | 品类已停用，不能用于新承诺 |
| `SUPPLIER_CATEGORY_MISSING` | 物料未映射品类 | 物料未归入采购品类 |
| `SUPPLIER_CATEGORY_CONTRACT_REQUIRED` | 需合同未挂 | 该品类必须关联采购合同 |
| `VENDOR_CATEGORY_DUPLICATE` | 重复授权 | 该供应商已存在此品类授权 |
| `VENDOR_CATEGORY_VENDOR_ONLY` | 非供应商关系 | 仅供应商关系可授权品类 |
| `VENDOR_CATEGORY_VENDOR_STAGE_INVALID` | 阶段不允许 | 当前供应商阶段不能申请品类授权 |
| `VENDOR_CATEGORY_VALIDITY_INVALID` | 日期非法 | 有效期不合法或超出临时授权期限 |
| `VENDOR_CATEGORY_TEMPORARY_FORBIDDEN` | 品类禁临时 | 该品类不允许临时供应商供货 |
| `VENDOR_CATEGORY_APPROVAL_FORBIDDEN` | 审批状态非法 | 当前状态不可审批 |
| `VENDOR_CATEGORY_REASON_REQUIRED` | 缺原因 | 请填写变更原因 |
| `VENDOR_CATEGORY_EXPIRED` | 已过期 | 品类授权已过期 |
| `VENDOR_CATEGORY_NOT_APPROVED` | 无授权 | 供应商未获得该品类授权 |
| `VENDOR_CATEGORY_PROTECTED_FIELD` | 直改字段 | 该字段只能通过审批动作修改 |
| `VENDOR_CATEGORY_INVALID_TRANSITION` | 非法迁移 | 不允许的状态流转 |
| `VENDOR_CATEGORY_IN_USE` | 删除被引用 | 授权已被引用，请撤销而非删除 |
| `VENDOR_CATEGORY_PREFERRED_DUPLICATE` | 首选重复 | 同一品类只能有一个首选供应商 |

---

## 6. 迁移与兼容

### 6.1 v470 迁移内容

1. 建 `supplier_categories` 表 + 4 个索引。
2. 建 `vendor_categories` 表 + 唯一索引 + 4 个索引。
3. 建 `vendor_category_authorization_events` 表（append-only）+ 3 个索引。
4. `item_groups` 增加 `supplier_category_id`（可空）+ 索引。
5. `vendor_accounts` 增加 `supplier_type`（可空，**无默认值**；旧行保持未分类）。
6. 无存量回填；`supplier_type` 保持 `NULL` = 未分类（不设默认值）。

### 6.2 兼容策略

| 场景 | 行为 |
|---|---|
| 未建品类树 | 闸门 `warn` 模式放行，日志提示；不阻断业务 |
| 物料组未映射品类 | 同上，`SUPPLIER_CATEGORY_MISSING` 仅告警 |
| 已有供应商无 ASL | 不自动补；通过导入或人工授权补齐 |
| 品类停用 | 新承诺拒绝，历史单据与结算不受影响 |
| ASL 过期 | 新承诺拒绝，历史单据不受影响 |

### 6.3 上线顺序

1. 迁移 + 对象上线（无闸门）。
2. 导入品类树与物料组映射。
3. 补录/导入存量 ASL。
4. `gate_mode=warn` 运行观察，统计未命中清单。
5. 补齐后切 `enforce`。

---

## 7. 测试计划（实现期）

| 层级 | 用例 |
|---|---|
| 迁移 | v470 migrate/verify/幂等/缺表/rollback |
| 品类服务 | 创建/改码拒绝/成环/超层/父子停用/移动重算 path/删除限制 |
| ASL 服务 | 重复授权/非供应商/阶段非法/日期倒挂/临时窗口/停用品类/审批权限/原因必填/revoke 后 reapply |
| 联动 | suspend→ASL suspended；blacklist/exit→revoked；resume 不自动恢复；temporary 到期→ASL expired |
| 闸门 | 有授权放行/无授权 warn 与 enforce/停用品类/临时供应商合同/多行任一失败/结算类豁免 |
| 作业 | 到期置 expired/幂等/临期清单/逐行失败 |
| 元数据 | transitions 无重复边、action_ref 合法、rules 与 transitions 一致、权限码生成 |
| 守卫 | 直改 status/valid_to 被拒 |

测试入口：`python d:\filework\test.py --single <path>`，环境变量按 worktree 约定设置。

---

## 8. 分期

| 阶段 | 内容 |
|---|---|
| **P0** | `supplier_category`、`vendor_category`、`item_group.supplier_category_id`、`vendor_account.supplier_type`、ASL 状态机与守卫、闸门 warn、到期作业 |
| **P1** | 外部标准映射、品类经理与审批流、`is_contract_required` 拦截、首选供应商与分配、品类策略字段 |
| **P2** | 多品类层级视图、供应范围、ABC/Kraljic/绩效/风险读模型、品类花费分析 |

---

## 9. 待决问题

| # | 问题 | 建议 |
|---|---|---|
| Q1 | 品类树是否允许法人差异（同一集团不同法人品类不同） | P0 全局单一树；若业务要求，P2 增加 `org_id` 维度并改唯一键 |
| Q2 | `item_group` 一个组能否映射多个采购品类 | P0 单值 FK（一个组一个品类）；多对多需求出现时改映射表 |
| Q3 | ASL 是否绑定 site（供应商地点） | P0 不绑；地点级授权 P2，与 `vendor_sites` 联动 |
| Q4 | 临时供应商是否自动生成 ASL | 建议在 `grant_temporary` 时由服务按品类参数自动生成 `source='temporary_grant'`，减少人工补录 |
| Q5 | 品类停用是否级联挂起 ASL | 建议不级联，只由闸门拒绝；避免停用品类造成大面积状态变更 |
| Q6 | `supplier_type` 枚举是否需要行业扩展 | 走字典，允许扩展；预置值 `is_system=1` 保护 |

---

## 10. 单一事实（SSOT）审查

### 10.1 判定原则

一个事实只允许有一个**可写真源**；派生值可以有多个读取副本，但必须满足：

1. **单向派生**：副本只能由真源计算/同步，不能反向写回，也不能人工编辑。
2. **单点判定**：跨对象的组合结论（如「能否下单」）必须收敛到一个服务方法，禁止调用方各自拼条件。
3. **历史可复现**：当前态与历史态分离；历史证明以事件日志为准，不用当前状态倒推。
4. **冲突有序**：多策略同时作用时，优先级固定且只能收紧，不能互相覆盖。
5. **默认值不造事实**：缺数据就留空/未分类，不用默认值填充成看似真实的结论。

### 10.2 事实归属表

| # | 事实 | 唯一真源 | 派生 / 镜像 | 消费方 | 禁止写法 |
|---|---|---|---|---|---|
| 1 | 供应商当前生命周期阶段 | `party_relation.lifecycle_stage` | `party_relation.status`（派生投影） | ASL 审批、闸门 | 下游读 `status` 判断资格；在单据复制阶段 |
| 2 | 品类能否用于新承诺 | `supplier_category.status` | — | 闸门、ASL 审批 | 各处复制 `category_active` 布尔；停用级联改 ASL |
| 3 | 供应商在某品类是否获授权 | `vendor_category.status` + `valid_from/valid_to` | 无 | `is_authorized()`、列表展示 | 在 `vendor_account` 存品类数组；单据存「已授权」布尔 |
| 4 | 临时授权期限上限 | `party_relation.temporary_valid_from/to` | `vendor_category.valid_to`（仅临时期镜像） | 生命周期服务、ASL 服务 | ASL 独立延长临时授权；用 `source` 反推当前是否临时 |
| 5 | 授权来源 | `vendor_category.source` | — | 溯源、联动定位 | 把 `source` 当作当前资格判定依据 |
| 6 | 品类树位置与层级 | `supplier_category.path` | `level = path 段数`（不落列） | 树展示、深度校验 | 同时维护 `level` 与 `path` 两个可写字段 |
| 7 | 物料归属品类 | `item_group.supplier_category_id` | — | 闸门求值 | 用外部标准映射参与闸门；在物料上再存品类 |
| 8 | 品类策略 | `supplier_category.is_contract_required` / `is_temporary_vendor_allowed` | — | 闸门 | 品类级覆盖全局闸门模式 |
| 9 | 首选供应商 | `vendor_category.is_preferred`（作用域=品类+法人） | — | P1 分配 | 全局首选唯一索引；冗余 `le_org_id` |
| 10 | 当前阻塞原因 | `vendor_category.status_reason`（当前态投影） | — | 列表/详情展示 | 把字段当历史记录；历史以审计为准 |
| 11 | 审批人与审批时间 | `vendor_category.approved_by/approved_at`（当前态镜像） | — | 展示/校验 | 作为合规唯一证据；历史以审计为准 |
| 12 | 供应商分级 | `SupplierSegmentationService` 读模型 | — | 报表/策略 | 在 `vendor_account` 加 `tier/kraljic` 列 |
| 13 | 提交时是否已授权 | 授权事件日志（GATE-R11） | — | 审计、争议复核 | 用当前 ASL 反推历史；在单据加快照列 |
| 14 | 供应商类型（分类轴） | `vendor_account.supplier_type`（按法人角色） | — | 分类统计 | 默认填 `trader`；把集团属性写进单法人档案 |

### 10.3 本次审视发现并已修订的问题

| # | 原问题 | 修订 |
|---|---|---|
| S1 | `level` 与 `path` 同时可写，描述同一树位置 | 删除 `level` 列，层级由 `path` 段数派生；SC-R03/R04、MD-R05 同步 |
| S2 | ASL `valid_to` 与 `party_relation.temporary_valid_to` 双时间真源，续期会漂移 | 明确临时上限真源为 `party_relation`；ASL 为镜像；VC-R05 改为按当前阶段判定 |
| S3 | 契约摘要写「离开 temporary 自动 suspend」，LINK-R04 写「到期 expired」，互相矛盾 | 统一：到期回 `prospective` → `expired`；转 `qualified` → 重设有效期并保持 `approved` |
| S4 | `source='temporary_grant'` 被用来判断当前是否临时，转合格后会误判 | `source` 只记来源；判定改用 `lifecycle_stage`；LINK-R04 明示不改写 `source` |
| S5 | `supplier_type` 默认 `trader` 会把未分类供应商伪造成贸易商 | 改为可空 = 未分类，不设默认值 |
| S6 | VC-R13 要求「同品类唯一首选」，但作用域应是品类+法人；加 `le_org_id` 又会复制关系行属性 | 改为服务 join `vendor_relation.le_org_id` 校验，不建全局唯一索引、不冗余法人 |
| S7 | `deletion_policy.restrict_on=[]` 与 VC-R14「被引用禁止删除」矛盾 | 明确 ASL 无下游外键，删除限制由服务实施；仅非生效态可删 |
| S8 | SC-R08 声称「历史单据引用」阻止删除，但单据不存品类，无法判定 | 删除该项；仅按子品类/ASL/物料组映射限制 |
| S9 | 闸门条件散落在各单据，容易演化出多套判定 | 新增 GATE-R09 单点 `is_authorized()`；GATE-R10 固定策略优先级 |
| S10 | 历史授权无真源，撤销后用当前状态倒推会失真 | 新增 GATE-R11 授权事件日志，作为提交时授权的唯一历史证明 |
| S11 | 外部标准映射若参与闸门，与物料组映射形成两条品类来源 | §3.3 明确映射只用于对标/导入，不参与闸门 |
| S12 | `status_reason` / `approved_by` 与审计日志看似双份 | 明确其为当前态投影；历史变更以审计日志为唯一真源 |
| S13 | LINK-R01 把 `pending` ASL 也改成 `suspended`，属于伪造状态 | 只挂起 `approved`；`pending` 保持原状，审批时按阶段校验拒绝 |

### 10.4 实现期必须守住的检查项

| 检查 | 方式 |
|---|---|
| 除 `VendorCategoryService` 外，不得直接查询 `vendor_categories` 做资格判断 | 代码评审 + lint 规则（白名单文件） |
| 不得直接写 `supplier_category.status` / `vendor_category.status/valid_*` | 守卫拦截器 + 测试「PATCH 直改被拒」 |
| ASL 状态变更必须走动作并落审计；联动写入复用服务方法 | 单测覆盖 LINK-R01~R06 |
| 授权事件与单据提交同事务，失败一起回滚 | 集成测试 |
| `path` 移动后子孙路径一致；层级由路径派生 | 树移动用例 |
| 跨法人首选互不干扰；同法人第二首选被拒 | VC-R13 用例 |
| `temporary → qualified` 后 ASL 不再受旧临时窗限制 | LINK-R04 用例 |
| 停用品类不级联改 ASL，但新承诺被拒 | SC-R07 + GATE 用例 |
| 结算类单据不受 ASL 影响 | GATE-R07 回归 |