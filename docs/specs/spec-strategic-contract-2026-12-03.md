# 战略合同层 Spec（Strategic Contract Layer）

> 版本：v1.6（草案）｜ 状态：草案（待评审后进入 M0）
> v1.6 修订（P2 收尾 + 发起签署联动）：新增 §8.10「P2 服务契约与假设」——条款条件触发（`strategic_contract_clause_triggers.py` + `meta/seeds/strategic_contract_clause_triggers.yaml`）、红线比对（`strategic_contract_redline.py`）、条款级检索/风险看板（`strategic_contract_clause_insight.py`）；发布门禁并入触发条款、条款快照按上一 published 版本定级偏离；§13.1 P2 置 ✅；不新增表结构 / 迁移 / 权限码。另补发起签署链路：BO Action `contract.request_signature` + `meta/services/strategic_contract_signature.py` + `meta/config/signature_profiles/strategic_contract.yaml` 场景档案 + `meta/services/signature/targets/strategic_contract.py` 回写适配器（回写 `contract_versions.signed_at`）；发布服务仍只做签署门禁查询、不主动创建 `signature_request`；证据：发起签署 14 passed / 目标适配器 8 passed / 签署档案 16 passed。
> v1.4 修订（命名统一 + 剩余实现细化）：① 动作命名统一为 `reject`（原 `return_for_edit`）与 `expire`（原 `mark_expired`），依据 Oracle Fusion `Reject`/`Expire`、SAP Ariba `Expire` 及平台 `change_request`/`purchase_order`/`rebate_contract` 惯例，YAML `action_ref` 与 Spec 同步；② §8.9 新增「剩余实现契约」（模块 / 入口 / 事务 / 幂等 / 回执）；③ §13.1 新增实现状态与剩余工作清单；④ §18 新增头部产品对标摘要。
> v1.3 修订（实现对齐）：① partial unique index 可由 YAML `indexes.type: partial + condition` 生成，撤销 §11.1/§16.4 的迁移例外；② §15.2 动作样例改为平台实际键名 `action_ref` / `governance: audit` / handler 必填 `reason`，并补 `submit_amendment`；③ §15.3 `contract_version` 状态对齐实现 5 态；④ `tenant_id` 由平台 tenancy 注入，YAML 不再手写；⑤ §11.2 索引名对齐生成值 `idx_*_contract_strategic`；⑥ `contract_types` 增加 `number_sequence_id`，`numbering.type_table` 指向物理表名。
> v1.2 修订：新增 §15「元数据实现映射（YAML 单一事实）」与 §16「单一事实审视清单」；明确 `contract_type` 采用配置对象模式（D-SC-12）、YAML 先行 + 生成 DDL（D-SC-13）、`transitions` 为动作级迁移唯一真源（D-SC-14）；§11.1 改为「YAML → 生成 DDL → 迁移搬运」
> v1.1 修订：续约改为「新合同 + `previous_contract_id`」（D-SC-09）；`contract_obligation` 降为 P2 并按合同类型开关（D-SC-10）；PriceUpdate 明确不产出版本（D-SC-11）；补充服务契约、领域事件、错误码、种子矩阵与验收项
> 前置已实现：[平台级附件 Spec](./spec-platform-attachment-2026-11-13.md)（`attachments` / `attachment_links`，v269）、[平台级电子签署 Spec](./spec-platform-e-signature-2026-12-03.md)（`signature_*`）
> 运营层现状：[销售合同对象模型](./spec-sales-contract-object-model-2026-11-15.md)、[采购合同 Wave B](./spec-purchase-contract-wave-b-2026-11-17.md)
> 定位：在现有运营合同（销售/采购合同 + `doc_flow` 释放）之上，补一层**合同内容与版本治理**；不替代、不重写释放链路。

---

## 0. 结论先行

### 0.1 一句话结论

战略合同层只解决三件事：**合同文本与条款可治理、版本可追溯、类型规则可自动执行**。价格、目标量/额、released/remaining、订单释放与超量守卫仍全部留在运营合同层，战略层不承接任何释放语义。

### 0.2 能力边界

| 类别 | 内容 | 归属 |
|---|---|---|
| **本 Spec 自建** | 合同类型规则、模板与版本、条款库、合同主档、合同版本、条款快照、修订分流、战略↔运营关联 | 新增对象与编排 |
| **直接复用** | 审批流、电子签署编排（`signature_request`）、附件与签署件回挂（`attachments` / `attachment_links`）、审计（`audit_aspect`）、编号序列、组织权限 | 现有平台能力 |
| **保持在运营层** | 合同行、`measure` 口径、released/remaining、`doc_flow_edges`、`ContractGuardBase` 守卫、订单/发票执行 | 现有销售/采购合同 |
| **明确不做** | Ariba 式谈判工作区、条款智能、红线自动比对、外部律师协作、合同文本在线协同编辑 | P2 之后再评估 |

### 0.3 Decision Log

| ID | 决策 | 备选 | 理由 |
|---|---|---|---|
| **D-SC-01** | 两层：`contract`（战略）+ 现有 `sales_contract` / `purchase_contract`（运营） | 把所有合同合并成一张表 | 合并会迫使运营合同承担条款与版本语义，且破坏已验证的释放链路 |
| **D-SC-02** | 新建 `contract_type` 承载行为规则 | 扩展通用 `type_definitions` | `type_definitions` 是通用字典，不应混入“是否可释放/是否必须签”等业务行为 |
| **D-SC-03** | 条款库版本化 + 发布时快照 | 合同直接引用条款主数据 | 条款库变更会导致已生效合同“文本漂移”，无法举证当时版本 |
| **D-SC-04** | `contract_version` 发布后不可变 | 允许原地编辑 | 版本不可变是修订、续约、举证的前提 |
| **D-SC-05** | 修订四类分流（Administrative / Amendment / Termination / PriceUpdate），续约不在修订内 | 所有变更一个动作 | 仅 Amendment 产生新版本；续约是合同级动作，由新合同承载（D-SC-09） |
| **D-SC-06** | 纯文书合同 = `contract` 的一种类型，不建 `document_contract` | 单独建文书合同对象 | NDA/合作协议与销售/采购合同共享“版本 + 条款 + 签署 + 归档”，只有“是否挂运营合同”不同 |
| **D-SC-07** | 战略层只记录合同金额，不做释放 | 在战略层再建一套额度累计 | 释放唯一事实源是运营层 `v_doc_flow_consumed_*`，重复会造成双账 |
| **D-SC-08** | 同步以“已发布版本”为单位，且以战略→运营单向为主 | 双向实时同步 | 运营执行结果不回写合同文本；只有修订/续约触发再次下发 |
| **D-SC-09** | 续约 = **新合同** + `previous_contract_id` 关联旧合同；旧合同置 `renewed` | 同一合同下追加新版本 | Ironclad / Agiloft / Conga 均为新合同 + Parent Contract；每次续约需独立审批与独立签署，版本无法承载新的签署主体与举证 |
| **D-SC-10** | `contract_obligation` 为 P2，且由 `contract_type.is_obligation_enabled` 开关控制 | v1 全量上线 / 完全不做 | CLM 线 6/7 有义务跟踪，采购套件线明确不做；只有法务/服务类合同需要，按类型开关避免全量负担 |
| **D-SC-11** | PriceUpdate 只更新价格条件并同步运营层，**不产出版本、不重签** | 当作 Amendment 建新版本 | 价格是运营层执行口径；改价不改变法律文本，建版本会造成无意义版本噪音 |
| **D-SC-12** | `contract_type` 采用「配置对象」模式（同 `rebate_contract_type`），不复用 `type_definitions` | 扩 `type_definitions`（`scope_bo='contract'`） | 本表承载 `is_auto_renew / renewal_term_months / is_obligation_enabled / approval_route_id` 等**创建时下沉、运行时不回读**的行为配置；`type_definitions` 边界明确「只回答是什么类型，不回答怎么执行」。为避免第二事实源：`type_definitions` 不新增 `scope_bo='contract'` 行；`contract.numbering.type_table` 指向 `contract_type` |
| **D-SC-13** | YAML 先行：11 个对象以 `meta/schemas/*.yaml` 为唯一事实源，DDL 由 `sync_schema --generate` 推导，迁移只逐字搬运生成结果 | 迁移手写 DDL | 与 v437 同一做法；手写 DDL 会与 YAML 形成两份事实源，`drift_check` 也会持续告警 |
| **D-SC-14** | `transitions` 是动作级迁移的唯一真源；`rules` 只声明条件守卫，不重复声明同一迁移 | `transitions` + `rules: state_transition` 双写 | 双写会在两处产生可漂移的 from/to；`purchase_contract.yaml` 的并存属历史写法，新对象不再沿用 |
| **D-SC-15** | 错误码集中在单一模块 + i18n key，Spec §8.8 表仅作文档 | 错误码散落在服务、YAML、前端文案 | 一处定义、多处引用，避免同一错误在不同层出现不同文案与码值 |
| **D-SC-16** | 允许登记「YAML 表达不了」的例外（部分唯一索引 / 快照不可变 / 到期 job / 跨对象门禁），但必须有索引或服务守卫兜底并列入机检 | 把例外藏在服务代码里不登记 | 例外可见、可审计；否则服务层就成了隐形的第二事实源 |

---

## 1. 术语与定位

| 术语 | 含义 |
|---|---|
| 战略合同 | `contract`，管文本、条款、版本、签署、归档 |
| 运营合同 | `sales_contract` / `purchase_contract`，管价格、目标量/额、释放、履约 |
| 生效版本 | `contract_version.status = published` 且有效期覆盖当天 |
| 条款快照 | 发布时从条款库复制到版本内的不可变文本 |
| 运营关联 | `contract_link`，战略合同与运营合同/订单的挂接关系 |
| 续约 | Renewal，新建战略合同 + `previous_contract_id`；不产生版本，不修改旧合同文本 |

判定标准：**条款库改一次、运营合同改一次价，都不应导致另一层的既有数据被覆盖。**

---

## 2. 对象总览

| 层 | 对象 | 表 | 定位 |
|---|---|---|---|
| 主数据 | `contract_type` | `contract_types` | 类型 + 行为规则 |
| 主数据 | `contract_template` | `contract_templates` | 模板头 |
| 主数据 | `contract_template_version` | `contract_template_versions` | 模板版本 |
| 主数据 | `contract_template_clause` | `contract_template_clauses` | 模板版本包含的条款 |
| 主数据 | `contract_clause` | `contract_clauses` | 条款库（版本化） |
| 业务 | `contract` | `contracts` | 战略合同主档 |
| 业务 | `contract_version` | `contract_versions` | 合同版本（不可变） |
| 业务 | `contract_clause_snapshot` | `contract_clause_snapshots` | 版本内条款快照 |
| 业务 | `contract_revision` | `contract_revisions` | 修订单 |
| 业务 | `contract_link` | `contract_links` | 战略 ↔ 运营关联 |
| 业务（P2） | `contract_obligation` | `contract_obligations` | 义务/里程碑；按 `contract_type.is_obligation_enabled` 开关 |

所有表：`tenant_id` 必填并参与唯一键；业务表带 `audit_aspect`。

---

## 3. 主数据

### 3.1 `contract_type`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| id | integer | 是 | - | 主键 |
| code | string(40) | 是 | - | 类型编码，租户内唯一 |
| name | string(120) | 是 | - | 类型名称 |
| category | string(20) | 是 | - | `sales` / `purchase` / `legal` / `general` |
| is_allow_release | boolean | 是 | false | 是否允许挂运营合同并释放 |
| requires_signature | boolean | 是 | true | 是否必须签署完成才可发布 |
| default_template_id | integer | 否 | - | 默认模板 |
| approval_route_id | integer | 否 | - | 默认审批路由 |
| required_clause_codes | json | 否 | [] | 强制条款编码集合 |
| renewal_remind_days | integer | 是 | 60 | 到期前提醒天数 |
| is_auto_renew | boolean | 是 | false | 是否自动续约（到期生成续约草稿，**不自动发布**） |
| renewal_term_months | integer | 否 | 12 | 续约默认时长（月） |
| is_obligation_enabled | boolean | 是 | false | 是否启用义务跟踪（P2）；建议仅 legal / service 类型开启 |
| retention_years | integer | 是 | 10 | 归档保留年限 |
| status | string(20) | 是 | active | `active` / `inactive` |
| tenant_id | integer | 是 | - | 租户 |

约束：`UNIQUE(tenant_id, code)`。

**单一事实判定（D-SC-12）**：本对象与 `rebate_contract_type.yaml` 同构——都是「类型配置对象」，由 `numbering.type_table` + `type_field` 挂到业务单据上，类型自带默认值在创建时**下沉**，运行时不回读。**不**在 `type_definitions` 中新增 `scope_bo='contract'` 行，避免同一「合同类型」在两处可维护。与 `type_definitions` 的分工是：需要单据取号 / 审批 / 权限治理的**事务单据**（销售订单、采购订单、销售/采购合同）用 `type_definitions`；需要携带一整套默认行为配置的**配置型对象**（返利合同、战略合同）用专属类型表。

### 3.2 `contract_template` / `contract_template_version`

`contract_templates`：`id、code、name、contract_type_id、status(draft/active/retired)、current_version_id、tenant_id`；`UNIQUE(tenant_id, code)`。

`contract_template_versions`：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| template_id | integer | 是 | 所属模板 |
| version_no | integer | 是 | 版本号，同模板内唯一 |
| attachment_id | integer | 是 | 模板正文附件 |
| effective_from / effective_to | date | 是/否 | 生效区间 |
| status | string(20) | 是 | `draft` / `published` / `retired` |
| published_at / published_by | datetime / integer | 否 | 发布信息 |

约束：`UNIQUE(template_id, version_no)`。

`contract_template_clauses`：`template_version_id、clause_id、clause_version_no、is_required(bool)、sort_no`；`UNIQUE(template_version_id, clause_id)`。

模板升级策略：只影响新建合同；已建合同记录 `source_template_version_id`，不追溯替换。

### 3.3 `contract_clause`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| clause_code | string(40) | 是 | 条款编码，同一编码多版本 |
| title | string(200) | 是 | 条款标题 |
| category_code | string(40) | 否 | 条款分类（字典） |
| body_text | text | 是 | 条款正文 |
| version_no | integer | 是 | 条款版本号 |
| effective_from / effective_to | date | 是/否 | 生效区间 |
| is_mandatory | boolean | 是 | 是否强制条款 |
| status | string(20) | 是 | `draft` / `active` / `retired` |
| tenant_id | integer | 是 | 租户 |

约束：`UNIQUE(tenant_id, clause_code, version_no)`；同编码的 `effective_from` 不得重叠。

### 3.4 相对方（不新建主数据）

- `category=sales` 使用 `customer_id`；
- `category=purchase` 使用 `supplier_id`；
- `category=legal/general` 允许 `counterparty_type=other` + `counterparty_name` 自由文本；
- 后续需要统一视图时再建 `contract_party`，不在本期。

---

## 4. 业务对象

### 4.1 `contract`（战略合同主档）

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| id | integer | 是 | - | 主键 |
| contract_no | string(40) | 是 | - | 独立序列取号，发布后不可改 |
| title | string(240) | 是 | - | 合同名称 |
| contract_type_id | integer | 是 | - | 合同类型 |
| counterparty_type | string(20) | 是 | - | `customer` / `supplier` / `other` |
| customer_id / supplier_id | integer | 否 | - | 相对方 |
| counterparty_name | string(200) | 否 | - | 自由文本相对方（`other` 时必填） |
| org_id | integer | 是 | - | 归属组织 |
| owner_id | integer | 是 | - | 合同负责人 |
| currency_id | integer | 是 | - | 币种 |
| amount | number(18,2) | 否 | 0 | 合同金额（仅记录，不做释放） |
| effective_from | date | 是 | - | 合同生效日 |
| effective_to | date | 否 | - | 合同到期日；空 = 开口 |
| status | string(24) | 是 | draft | 见 §6 |
| current_version_id | integer | 否 | - | 当前生效版本 |
| source_template_version_id | integer | 否 | - | 来源模板版本 |
| previous_contract_id | integer | 否 | - | 续约前合同（仅续约生成的新合同填） |
| source_system | string(40) | 否 | - | 外部来源（`sap` / `oracle` / `coupa`；空 = 本地） |
| external_ref | string(80) | 否 | - | 外部系统合同号，仅集成场景 |
| is_signature_required | boolean | 是 | true | 是否必须签署 |
| archived_at | datetime | 否 | - | 归档时间 |
| terminated_at / terminated_reason | datetime / string(400) | 否 | - | 终止信息 |
| tenant_id | integer | 是 | - | 租户 |

约束：`UNIQUE(tenant_id, contract_no)`；`UNIQUE(tenant_id, source_system, external_ref) WHERE external_ref IS NOT NULL`；`effective_to >= effective_from`；`previous_contract_id != id`；`status != draft` 时禁止删除（只能终止/归档）。

### 4.2 `contract_version`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| contract_id | integer | 是 | 所属合同 |
| version_no | integer | 是 | 版本号 |
| revision_id | integer | 否 | 产生本版的修订单 |
| status | string(20) | 是 | `draft` / `pending` / `published` / `superseded` / `terminated` |
| effective_from / effective_to | date | 是/否 | 本版有效期 |
| main_attachment_id | integer | 是 | 本版正文附件 |
| content_hash | string(64) | 是 | 正文 sha256 |
| change_summary | string(400) | 否 | 变更说明 |
| published_at / published_by | datetime / integer | 否 | 发布信息 |
| signed_at | datetime | 否 | 签署完成时间 |
| tenant_id | integer | 是 | 租户 |

约束：`UNIQUE(contract_id, version_no)`；**部分唯一索引** `UNIQUE(contract_id) WHERE status='published'`，保证同合同仅一个生效版本。

### 4.3 `contract_clause_snapshot`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| version_id | integer | 是 | 所属版本 |
| clause_id | integer | 是 | 来源条款 |
| clause_code | string(40) | 是 | 条款编码（冗余，便于检索） |
| clause_version_no | integer | 是 | 来源条款版本 |
| title | string(200) | 是 | 快照标题 |
| body_text | text | 是 | 快照正文（发布时复制） |
| is_mandatory | boolean | 是 | 是否强制 |
| deviation_level | string(12) | 是 | `none` / `minor` / `major` |
| text_hash | string(64) | 是 | 正文哈希 |
| accepted_by / accepted_at | integer / datetime | 否 | 偏离接受 |
| tenant_id | integer | 是 | 租户 |

约束：`UNIQUE(version_id, clause_code)`；`published` 后禁止 UPDATE/DELETE。

### 4.4 `contract_revision`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| contract_id | integer | 是 | 所属合同 |
| revision_type | string(24) | 是 | `administrative` / `amendment` / `termination` / `price_update`（续约不在此表，见 D-SC-09） |
| from_version_id | integer | 否 | 修订前版本 |
| to_version_id | integer | 否 | 修订后版本；仅 `amendment` 必填 |
| payload_json | json | 否 | 结构化变更内容（改价/改期/改条款差异） |
| reason | string(400) | 是 | 修订原因 |
| effective_date | date | 是 | 生效日 |
| requested_by | integer | 是 | 发起人 |
| approved_by / approved_at | integer / datetime | 否 | 审批信息 |
| status | string(20) | 是 | 见 §6 |
| applied_at | datetime | 否 | 修订落库时间 |
| tenant_id | integer | 是 | 租户 |

约束：`amendment` 必须填 `to_version_id`；`administrative` / `termination` / `price_update` 必须为空；版本引用必须属于同一 `contract_id`。

### 4.5 `contract_link`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| contract_id | integer | 是 | 战略合同 |
| target_bo | string(40) | 是 | `sales_contract` / `purchase_contract` / `sales_order` / `purchase_order` |
| target_id | integer | 是 | 目标单据 |
| link_role | string(20) | 是 | `execution`（运营合同）/ `reference`（订单引用）/ `amendment_target`（修订目标）；与 `contract_link_role` 枚举一致 |
| synced_version_id | integer | 否 | 已同步版本 |
| sync_status | string(20) | 是 | `pending` / `synced` / `failed` / `out_of_sync` |
| sync_error | string(400) | 否 | 最近失败原因 |
| sync_attempts | integer | 是 | 重试次数，默认 0 |
| last_synced_at | datetime | 否 | 最近同步时间 |
| tenant_id | integer | 是 | 租户 |

约束：`UNIQUE(tenant_id, contract_id, target_bo, target_id)`。

### 4.6 `contract_obligation`（P2）

仅当 `contract_type.is_obligation_enabled = true` 时允许创建；不影响合同状态机。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| contract_id | integer | 是 | 所属合同 |
| obligation_type | string(24) | 是 | `payment` / `delivery` / `insurance` / `report` / `sla` |
| title | string(200) | 是 | 义务描述 |
| due_date | date | 是 | 到期日 |
| amount | number(18,2) | 否 | 金额型义务 |
| responsible_id | integer | 是 | 责任人 |
| status | string(16) | 是 | `pending` / `done` / `overdue` / `waived` |
| source_snapshot_id | integer | 否 | 来源条款快照（可追溯） |
| completed_at | datetime | 否 | 完成时间 |
| tenant_id | integer | 是 | 租户 |

约束：`due_date >= contract.effective_from`；到期未完成的由定时任务置 `overdue`；P2 上线前该表仅建表不启用。

---

## 5. 关系

```
contract_type 1 ── N contract
contract_template 1 ── N contract_template_version 1 ── N contract_template_clause N ── 1 contract_clause
contract 1 ── N contract_version 1 ── N contract_clause_snapshot N ── 1 contract_clause
contract 1 ── N contract_revision
contract 1 ── N contract            （自关联，previous_contract_id 形成续约链）
contract 1 ── N contract_link N ── 1 (sales_contract | purchase_contract | order)
contract 1 ── N signature_request            （多态，business_object_type='contract'）
contract_version 1 ── N attachment_link      （正文 / 签署件）
contract 1 ── N contract_obligation          （P2）
sales_contracts.strategic_contract_id ── N:1 contracts
purchase_contracts.strategic_contract_id ── N:1 contracts
```

一个战略合同可关联多个运营合同（如按组织/期间拆分）；一个运营合同最多归属一个战略合同。

---

## 6. 状态机

### 6.1 `contract`

```
draft → pending → published → expired / terminated / closed / renewed
        ↓
      draft（审批驳回）
draft → cancelled
                    ↕ on_hold
published → draft_amendment → pending → published（仅 Amendment 产生新版本）
```

| 迁移 | 触发 | 守卫 |
|---|---|---|
| draft → pending | 提交审批 | 类型/相对方/日期/正文齐备 |
| pending → published | 审批通过 + 签署完成（如需） | S-02 发布门禁 |
| published → on_hold | 暂停执行 | 需审批；不改变版本 |
| on_hold → published | 恢复 | 版本仍有效 |
| published → draft_amendment | 发起 Amendment | 生成修订单（续约不走此路径） |
| draft_amendment → pending | 提交修订审批 | 修改内容齐备 |
| published → terminated | 终止审批通过 | 原因与生效日必填 |
| published / on_hold → expired | 到期任务（`expire`） | 无生效版本覆盖当天（暂停中合同到期不再阻塞在 `on_hold`） |
| expired → closed | 归档关闭 | 手工；已发布合同须先终止或到期（关闭审批流未实现，暂不开放 `published → closed`） |
| pending → draft | 审批驳回（`reject`） | 记录驳回原因 |
| draft → cancelled | 放弃草稿 | 仅 `draft` 可取消 |
| published / expired → renewed | 续约生成新合同 | 新合同创建成功且写入 `previous_contract_id` |

### 6.2 `contract_version`

```
draft → pending → published → superseded
                     └→ terminated
```

### 6.3 `contract_revision`

```
draft → submitted → approved → applied
                 └→ rejected
        └→ cancelled
```

---

## 7. 业务规则

| ID | 规则 | 验收方式 |
|---|---|---|
| **S-01** | 同一合同任一时刻只有一个 `published` 且覆盖当天的版本 | 部分唯一索引 + 并发发布测试 |
| **S-02** | 发布门禁：审批通过 + 需签则签署完成 + 强制条款齐全 + 金额/日期合法 | 逐项缺失均应拒绝发布 |
| **S-03** | `published` 版本的条款快照禁止修改；条款库变更不影响快照 | 改条款库后重读快照文本不变 |
| **S-04** | 仅 Amendment 建新版本；Administrative / Termination / PriceUpdate 均不建版本、不改 `current_version_id` | 四类修订分支测试 |
| **S-05** | 只有 `published` 且生效的战略合同才能被运营合同引用；运营合同激活时校验 | 未发布引用应失败 |
| **S-06** | 战略层不承接 released；释放量/额仍由运营层 `doc_flow` 计算 | 发布前后 released 数值不变 |
| **S-07** | 新版本发布时旧版本置 `superseded`；在途订单按旧版本，新订单按新版本 | 在途订单不受影响 |
| **S-08** | `terminated` 后禁止新建运营合同/释放；在途订单是否允许完成由类型规则决定 | 终止后创建被拒 |
| **S-09** | 条款/模板仅法务角色可维护；合同编辑限 owner；跨组织按 `org_scope` | 越权用例 |
| **S-10** | 续约 = 新建合同（复制相对方/类型/模板，写 `previous_contract_id`），旧合同置 `renewed`；到期前按 `renewal_remind_days` 提醒 | 续约生成新合同、旧合同 `renewed`、续约链可追溯 |
| **S-11** | `contract_no` 发布后不可改；仅 `draft` 可删除 | 更新被拒 |
| **S-12** | `contract_link` 幂等；同步失败不阻塞战略合同发布 | 重复同步/失败重试测试 |
| **S-13** | 续约新合同必须重新审批；`requires_signature=true` 时须重新签署；旧合同置 `renewed` 后不得再被新运营合同引用 | 续约后引用旧合同应失败 |
| **S-14** | 仅 `contract_type.is_obligation_enabled=true` 的合同可创建义务；默认 false | 未开启类型创建义务被拒 |
| **S-15** | PriceUpdate 只写 `payload_json` 并同步运营合同价格，不产生版本、不触发重签 | 改价后版本数与 `current_version_id` 不变 |

---

## 8. 服务编排

### 8.1 发布（ContractPublishService）

1. 加载合同与草稿版本，执行 S-02 门禁；
2. 按 `contract_type.required_clause_codes` 校验强制条款；
3. 生成 `contract_version`（`pending → published`）；
4. 逐条写 `contract_clause_snapshot`（复制文本、计算 `text_hash`）；
5. 冻结正文附件，写 `content_hash`；
6. 旧版本置 `superseded`，更新 `contract.current_version_id`；
7. 写审计事件，投递“合同已发布”领域事件（运营下发由订阅方处理）。

### 8.2 签署联动

- 发布前按 `is_signature_required` 创建 `signature_request`：`business_object_type='contract'`、`business_object_id=contract.id`，原始件为当前版本正文；
- 回调完成后：写 `signature_request` 状态、签署件通过 `attachment_links` 回挂合同、回写 `contract_version.signed_at`；
- 未签不得发布；签署失败/拒签时版本停留 `pending`。

### 8.3 运营下发（ContractLinkService）

| 场景 | 行为 |
|---|---|
| 发布成功且 `is_allow_release=true` | 对**已存在并引用该战略合同**的运营合同写回 `strategic_contract_id`，并 upsert `contract_link(link_role=execution, sync_status=synced)` |
| 不自动创建运营合同 | 运营合同必填字段（`sales_org_id` / `customer_account_id` / `contract_date` 等）与战略合同无一一映射，本期不臆造；登记为 D-SC-16 例外 |
| 无对应运营合同 | 返回 `skipped=no_operational_contract`，不建空 link（`target_id` 非空）；业务创建运营合同后调用 `sync` / `retry` |
| 下发失败 | `sync_status=failed`，记录原因，支持重试；战略合同保持 `published` |
| 修订发布 | 相关 link 置 `out_of_sync`，按需重新下发；不自动改在途订单 |

复制字段白名单：相对方、币种、有效期、合同金额（参考）、约定价格；**不复制**行、`measure`、released/remaining。

### 8.4 修订（ContractRevisionService）

| 类型 | 是否建版本 | 是否重审 | 是否重签 | 是否同步运营层 | 其他 |
|---|---|---|---|---|---|
| Administrative | 否 | 否 | 否 | 否 | 仅审计，状态保持 `published` |
| Amendment | 是 | 是 | 条款实质变更时 | 是（置 `out_of_sync`） | 旧版 `superseded` |
| Termination | 否 | 是 | 否 | 可选（联动终止运营合同） | 置 `terminated` |
| PriceUpdate | 否 | 否 | 否 | 是（价格条件） | 只写 `payload_json`，不产生版本 |
| Renewal | —（由新合同承载） | 是（新合同） | 是（新合同） | 是（新合同重新下发） | 旧合同置 `renewed`，写 `previous_contract_id` |

### 8.5 续约（ContractRenewalService）

1. 校验 `contract.status ∈ {published, expired}` 且 `contract_type` 允许续约；
2. 复制 header（相对方、币种、`org_id`、`owner_id`、类型、`source_template_version_id`）与当前版本条款快照为草稿；
3. 新合同重新取 `contract_no`，写 `previous_contract_id`，`effective_from` 默认取旧合同到期次日（可改）；
4. 旧合同置 `renewed`，写审计；
5. 新合同走独立审批 / 签署 / 发布，发布后按 §8.3 下发运营层；
6. 续约链查询用 `WITH RECURSIVE` 沿 `previous_contract_id` 回溯，禁止跨租户。

### 8.6 义务（ContractObligationService，P2）

- 门禁：`contract_type.is_obligation_enabled=true` 且合同为 `published`；
- 生成：发布时可从条款快照的义务标记生成，也可手工创建；
- 状态：`pending → done / waived`；到期未完成由定时任务置 `overdue`；
- 义务只写审计，**不影响合同状态机与版本**。

### 8.7 领域事件

| 事件 | 触发点 | 载荷关键字段 |
|---|---|---|
| `contract.published` | 版本发布成功 | `contract_id`、`version_id`、`version_no`、`content_hash` |
| `contract.version_superseded` | 旧版本被替换 | `contract_id`、`old_version_id`、`new_version_id` |
| `contract.renewed` | 续约新合同发布 | `old_contract_id`、`new_contract_id` |
| `contract.terminated` | 终止生效 | `contract_id`、`effective_date`、`reason` |
| `contract.link_synced` / `contract.link_failed` | 运营下发结果 | `contract_id`、`target_bo`、`target_id`、`sync_status` |
| `contract.obligation_due` | 义务到期（P2） | `obligation_id`、`due_date` |

事件载荷只含标识与版本引用，**不含条款正文**；正文按附件/快照权限读取。

### 8.8 错误码

| code | 场景 | 返回 |
|---|---|---|
| `SC_PUBLISH_GATE_APPROVAL` | 审批未通过 | 422 + 缺失项 |
| `SC_PUBLISH_GATE_SIGNATURE` | 需签未签 | 422 |
| `SC_PUBLISH_GATE_CLAUSE` | 缺强制条款 | 422 + 缺失条款编码 |
| `SC_PUBLISH_GATE_INVALID` | 金额/日期不合法（S-02 第四项） | 422 + `field` |
| `SC_VERSION_IMMUTABLE` | 修改已发布版本/快照 | 409 |
| `SC_CONTRACT_NOT_PUBLISHED` | 运营合同引用未发布战略合同 | 422 |
| `SC_REVISION_TYPE_MISMATCH` | 修订类型与产物不符（如 PriceUpdate 带版本） | 422 |
| `SC_RENEWAL_STATE_INVALID` | 非 `published`/`expired` 发起续约 | 422 |
| `SC_OBLIGATION_DISABLED` | 类型未开启义务 | 422 |
| `SC_TENANT_FORBIDDEN` | 跨租户引用 | 403 |
| `SC_VERSION_CONFLICT` | 并发发布触发部分唯一索引冲突 | 409 |
| `SC_SNAPSHOT_WRITE_FAILED` | 条款快照写入失败 | 500 + `version_id` / `clause_code` |
| `SC_REVISION_STATE_INVALID` | 修订单状态不允许当前操作 | 422 |
| `SC_LINK_SYNC_FAILED` | 运营下发失败 | 502 + `link_id` |
| `SC_EXPIRY_STATE_INVALID` | 到期任务遇到非 `published` 合同 | 409（job 记失败） |
| `SC_OBLIGATION_STATE_INVALID` | 义务状态不允许完成/豁免 | 422 |
| `SC_NUMBER_ALLOCATE_FAILED` | 续约/新建取号失败 | 503 |

### 8.9 剩余实现契约（v1.4 细化）

> §8.1–§8.6 描述行为；本节把尚未实现的部分收敛到「模块 / 入口 / 事务 / 幂等 / 回执」，作为后续实现的验收边界。所有服务统一抛 `ContractError`（§8.8 code）或返回结构化回执，不抛裸异常。

| 服务 | 模块 | 入口 | 事务与幂等 | 失败回执 |
|---|---|---|---|---|
| 发布 | `meta/services/strategic_contract_publish.py` | `ContractPublishService(ds=None, framework=None).publish(contract_id, version_id=None)` | 单事务：门禁 → 旧版 `superseded` → 版本 `pending→published` → 写快照 → 更新 `current_version_id`（部分唯一索引要求先替代旧版，语义与 §8.1 等价）；按 `(contract_id, version_id)` CAS 防并发；事务提交后 best-effort 调 `ContractLinkService.sync`（返回 `link_sync`，异常降级 `{skipped, reason:'sync_failed'}`，不阻塞发布） | `SC_PUBLISH_GATE_*` / `SC_VERSION_IMMUTABLE` / `SC_VERSION_CONFLICT` |
| 发起签署 | `meta/services/strategic_contract_signature.py`<br>`meta/config/signature_profiles/strategic_contract.yaml`<br>`meta/services/signature/targets/strategic_contract.py` | `ContractSignatureService(ds=None, create_draft=None).request(contract_id, participants, documents=None, *, idempotency_key=None, requested_by=None)`；BO Action `contract.request_signature` | 仅 `pending` 可发起；`is_signature_required=false` 返回 `{skipped:true, reason:'signature_not_required'}`；原始件取当前版本 `main_attachment_id`（修订期取最新 `pending` 版本），调用方可显式传 `documents` 覆盖；参与方由调用方提供，不编造联系人；幂等由 `signature_requests.idempotency_key` 承载（默认关闭，可显式传入）；创建后合同状态不变，S-02 仍以 `completed` 为准；签署完成由 target 适配器回写 `contract_versions.signed_at` | `SC_SIGNATURE_STATE_INVALID` / `SC_VERSION_NOT_FOUND` / `SC_ERR_INVALID_ARGUMENT` |
| 修订 | `meta/services/strategic_contract_revision.py` | `.start(contract_id, revision_type, payload=None)`；`.apply(revision_id)` | `start` 只建修订单并把合同置 `draft_amendment`；`apply` 按类型分支（§8.4），仅 Amendment 建版本 | `SC_REVISION_TYPE_MISMATCH` / `SC_REVISION_STATE_INVALID` |
| 运营下发 | `meta/services/strategic_contract_link.py` | `.sync(contract_id, target_bo=None, targets=None)`；`.retry(link_id)` | 按 `uq_contract_link` 幂等；未发布或不在生效区间拒绝（AC-06 / S-05：`effective_from/effective_to` 已填才校验，缺失放行）、`is_allow_release=false` 跳过（AC-07）；失败写 `sync_status=failed` + `sync_error` + `sync_attempts`，不阻塞发布 | `SC_LINK_SYNC_FAILED` / `SC_CONTRACT_NOT_EFFECTIVE` |
| 到期 / 提醒 / 自动续约 | `meta/jobs/strategic_contract_jobs.py`<br>`meta/handlers/strategic_contract_handlers.py` | `run_expiry(now=None)`；`run_reminders(now=None)`；`run_auto_renew(now=None)`；handler 同名注册 | 逐合同 CAS 调 `expire`；`is_auto_renew` 仅生成 `draft` 新合同（`previous_contract_id`），不自动发布，旧合同 `renewed` ⇒ 重复调用天然幂等；`run_reminders` 只产出到期清单（含 `days_left`），触达由通知订阅方消费；三作业已注册 `maintenance_scheduler.DEFAULT_JOBS`（cron 可运维调整）并在 `meta/server.py` 接线 | `SC_EXPIRY_STATE_INVALID` / `SC_RENEWAL_STATE_INVALID` |
| 义务（P2） | `meta/services/strategic_contract_obligation.py` | `.create(contract_id, payload)`；`.complete(id)`；`.waive(id)`；`run_overdue(now=None)` | 门禁 `is_obligation_enabled=true` 且合同 `published`；逾期由 job 写入 | `SC_OBLIGATION_DISABLED` / `SC_OBLIGATION_STATE_INVALID` |
| 错误码 | `meta/core/contract_errors.py` | `ContractError(code, message, details=None)` + `ContractErrorCode` 常量 | 单一来源（D-SC-15），服务只引用常量 | — |

实现约束：

- 状态迁移一律走 `meta.core.state_action.apply_state`，禁止服务内直写 `status`；只有「建版本 / 建合同 / 下发」这类跨对象写动才用 `framework.execute`。
- 每个服务方法返回 `{success, code?, message?, data?}`；批量 job 返回 `{scanned, changed, failed: [{id, code}]}`。
- 发布门禁读取口径：审批取 `tasks(type='approval', doc_ref_type='contract', doc_ref_id=contract_id)` 最新一条 `status='done'`（无任务视为免审批）；签署取 `signature_requests.status='completed'`；强制条款取 `contract_type.required_clause_codes` 与 §8.10 条件触发编码的并集，再与版本条款编码集合比对。
- 每个服务完成后补一个契约测试文件 + 对应 AC 用例；测试入口固定 `python d:\filework\test.py --file ...`（L1）。

## 8.10 P2 服务契约与假设（v1.6）

> P2 三项能力未在 v1.4 给出方法签名，按「服务层最小实现 + 不改表结构」落地；
> 规则配置默认空，条款编码由业务提供，不虚构。

| 能力 | 模块 / 配置 | 入口 | 语义与假设 |
|---|---|---|---|
| 条款条件触发 | `meta/services/strategic_contract_clause_triggers.py`<br>`meta/seeds/strategic_contract_clause_triggers.yaml` | `load_rules(path=None)`；`evaluate(contract, rules)`；`triggered_clause_codes(contract, rules=None)` | 规则形状 `{id, when:{field, op, value}, required_clause_codes:[...]}`；`op ∈ >= > <= < == != in`；字段缺失或值为 `None` 不触发；命中编码与合同类型静态强制条款取并集后由发布门禁统一校验；非法规则跳过并 warning，配置缺失降级为空（不阻断发布） |
| 红线比对 | `meta/services/strategic_contract_redline.py` | `diff(base_text, target_text)`；`compare_versions(ds, contract_id, version_id=None)`；`max_level(levels)` | 字符级 `difflib.SequenceMatcher`；`change_ratio = 变更字符数 / max(len(base), len(target), 1)`；`ratio=0 → none`，`≤0.1 → minor`，`>0.1 → major`；`compare_versions` 按 `clause_code` 对比目标版本与上一 `published` 版本快照，新增/删除整段即 major；无上一版本时全部 none |
| 条款级检索 / 风险看板 | `meta/services/strategic_contract_clause_insight.py` | `search_clauses(ds, keyword=None, status=None, limit=50, offset=0)`；`search_snapshots(ds, keyword=None, contract_id=None, deviation_level=None, limit=50, offset=0)`；`risk_dashboard(ds, tenant_id=None)` | 纯只读 SQL；快照检索联表带出 `contract_no / contract_title`；看板返回 `clause_count / snapshot_count / deviation_distribution{none,minor,major} / mandatory_with_deviation / top_risky_clauses / contracts_with_major`；`limit` 上限 500 |

落地影响：

- 发布时 `_clause_candidates` 以「上一 published 版本同编码正文」为基线计算 `deviation_level`，首次发布保持 `none`（既有契约测试不变）。
- `_gate_clauses` 的必需编码 = 静态 `required_clause_codes` ∪ 条件触发编码，缺任一即 `SC_PUBLISH_GATE_CLAUSE`；触发配置为空时行为与 v1.5 完全一致。
- 三项均为服务层能力：不新增表 / 迁移 / 权限码 / 路由；检索与看板由后续页面按需接线。

---

## 9. 权限与数据范围

| 角色 | 权限 |
|---|---|
| `legal_admin` | 维护条款库、模板、合同类型规则 |
| `legal_counsel` | 审阅/审批合同、接受条款偏离 |
| `contract_owner` | 起草/编辑本人合同、发起审批与签署 |
| `approver` | 按审批路由审批 |
| `signatory` | 签署 |
| `auditor` | 只读全量 + 审计日志 |

- 合同业务数据按 `org_scope`（`org_id`）控制；
- 条款库/模板租户内共享，可选全局共享库（后续）；
- 所有状态迁移写审计；快照表发布后只读。

### 9.1 动作级权限矩阵

| 动作 | `legal_admin` | `legal_counsel` | `contract_owner` | `approver` | `signatory` | `auditor` |
|---|---|---|---|---|---|---|
| 维护条款/模板/类型 | ✓ | - | - | - | - | - |
| 起草/编辑草稿 | ✓ | ✓ | 本人 | - | - | - |
| 发布 | - | ✓ | - | - | - | - |
| 发起修订 | ✓ | ✓ | 本人 | - | - | - |
| 续约 | ✓ | ✓ | 本人 | - | - | - |
| 终止 | - | ✓ | - | - | - | - |
| 签署 | - | - | - | - | ✓ | - |
| 义务维护（P2） | ✓ | ✓ | 本人 | - | - | - |
| 只读/审计 | ✓ | ✓ | 本人 | - | - | ✓ |

---

## 10. 与运营层的边界

| 事项 | 战略层 | 运营层 |
|---|---|---|
| 合同文本/条款 | SSOT | 只读引用 |
| 版本/修订 | SSOT | 记录 `synced_version_id` |
| 价格条件 | 约定价格（参考） | 执行价格（SSOT） |
| 目标量/额 | 不持有 | `contract_qty` / `contract_amount` + `measure` |
| released/remaining | 不持有 | `doc_flow` 视图派生 |
| 超量/超额守卫 | 不参与 | `ContractGuardBase` |
| 订单/发票执行 | 不参与 | 现有链路 |
| 续约 | 新建战略合同 + `previous_contract_id` | 重新挂接或新建运营合同 |

**回归要求**：本 Spec 落地不得改变现有释放与守卫行为；`strategic_contract_id` 为空时，运营合同行为与今天完全一致。

---

## 11. 迁移计划

> 编号落地时按主干最大号 +1（当前主干存在 v299 多文件并行，禁止直接复用号段）。

### 11.1 建表方式：YAML 先行，迁移只搬运生成的 DDL

> 平台口径：表结构以 `meta/schemas/*.yaml` 为唯一事实源，DDL 由 `meta.tools.sync_schema --generate` 推导（v437 迁移头注释即「DDL 与 `generated_schema.sql` 逐字一致」）。本 Spec 沿用同一做法，迁移不手写列定义。

固定顺序（不可颠倒）：① 落 11 个 YAML（清单见 §15.1）→ ② `sync_schema --generate` → ③ `sync_schema --diff` 确认无意外漂移 → ④ 迁移逐字复制生成段 → ⑤ `drift_check` + `lint_metamodel` 取证。

`vNNN__strategic_contract_core.py` 新建表：

1. `contract_types`
2. `contract_templates`
3. `contract_template_versions`
4. `contract_template_clauses`
5. `contract_clauses`
6. `contracts`
7. `contract_versions`
8. `contract_clause_snapshots`
9. `contract_revisions`
10. `contract_links`
11. `contract_obligations`（P2，可与本期同迁移建表但不启用）

索引/约束：

- `uq_contract_type_code(tenant_id, code)`
- `uq_contract_no(tenant_id, contract_no)`
- `uq_contract_version(contract_id, version_no)`
- `uq_contract_version_published(contract_id) WHERE status='published'`
- `uq_contract_clause(tenant_id, clause_code, version_no)`
- `uq_clause_snapshot(version_id, clause_code)`
- `uq_contract_link(tenant_id, contract_id, target_bo, target_id)`
- `uq_contract_external_ref(tenant_id, source_system, external_ref) WHERE external_ref IS NOT NULL`
- `idx_contracts_previous(previous_contract_id)`
- `idx_contracts_status_effective(status, effective_to)`
- `idx_contract_obligations_due(status, due_date)`
- `idx_contract_versions_contract(contract_id)`
- `idx_contract_links_target(target_bo, target_id)`

部分唯一索引同样由 YAML 单一生成：`indexes` 支持 `type: partial` + `condition`（生成器输出 `CREATE UNIQUE INDEX ... WHERE <condition>`），因此 `uq_contract_version_published`、`uq_contract_external_ref` 无需在迁移中手写，§16.4 的对应例外已撤销。

```yaml
indexes:
  - name: uq_contract_version_published
    fields: [contract_id]
    unique: true
    type: partial
    condition: "status = 'published'"
```

### 11.2 `vNNN__strategic_contract_links.py`

- `ALTER TABLE sales_contracts ADD COLUMN strategic_contract_id INTEGER NULL REFERENCES contracts(id)`；
- `ALTER TABLE purchase_contracts ADD COLUMN strategic_contract_id INTEGER NULL REFERENCES contracts(id)`；
- 建索引 `idx_sales_contract_strategic`、`idx_purchase_contract_strategic`（与生成 DDL 的实际命名一致，单数 `contract`）；
- 回滚：删除索引与列（SQLite 需重建表，按项目迁移惯例处理）。

### 11.3 `vNNN__strategic_contract_seed.py`

种子合同类型（仅 `tenant_id=1`，按 `code` 判重幂等）：

| code | category | is_allow_release | is_signature_required | is_obligation_enabled |
|---|---|---|---|---|
| sales | sales | true | true | false |
| purchase | purchase | true | true | false |
| service_frame | purchase | true | true | true |
| nda | legal | false | true | false |
| cooperation | legal | false | true | false |
| lease | general | false | true | true |
| labor | general | false | true | true |

---

## 12. 验收标准

| ID | 标准 |
|---|---|
| **AC-01** | 发布后生成唯一 `published` 版本，条款快照文本与条款库当前文本一致 |
| **AC-02** | 修改条款库后，已发布版本的快照文本不变 |
| **AC-03** | 审批未过 / 未签署 / 缺强制条款，三者任一存在时发布被拒并返回明细 |
| **AC-04** | Administrative 修订不产生新版本，`current_version_id` 不变 |
| **AC-05** | Amendment 修订发布后旧版 `superseded`，相关 `contract_link` 置 `out_of_sync` |
| **AC-06** | 未发布的战略合同不能被运营合同引用；运营合同激活校验失败 |
| **AC-07** | `is_allow_release=false` 的纯文书合同可发布、可签署、可归档，不产生运营合同 |
| **AC-08** | `strategic_contract_id` 为空时，销售/采购合同的释放与守卫行为与改造前完全一致（回归） |
| **AC-09** | 并发发布同一合同仅一个成功，另一个因唯一索引失败并给出可读错误 |
| **AC-10** | 跨租户不可见、不可引用；所有列表/详情带租户谓词 |
| **AC-11** | 所有状态迁移与快照写入可在审计日志追溯 |
| **AC-12** | 续约生成新合同并写 `previous_contract_id`，旧合同置 `renewed`；通过自关联可回溯完整续约链 |
| **AC-13** | PriceUpdate 后 `contract_version` 数量与 `current_version_id` 不变，运营合同价格已更新 |
| **AC-14** | `is_obligation_enabled=false` 的类型创建义务被拒；开启后可生成并按期置 `overdue` |
| **AC-15** | 外部集成合同按 `UNIQUE(tenant_id, source_system, external_ref)` 幂等导入，重复导入不产生新合同 |

---

## 13. 分期

| 期 | 范围 |
|---|---|
| **P0** | `contract` + `contract_version` + `contract_clause_snapshot` + `contract_link`；发布/签署/运营挂接最小闭环 |
| **P1** | `contract_type` 规则、模板与版本、条款库、四类修订、续约（新合同）、到期提醒 |
| **P2** | `contract_obligation`（仅 `is_obligation_enabled` 类型）、条款条件触发、红线比对、条款级检索与风险看板 |

### 13.1 实现状态与剩余工作（v1.6）

| 状态 | 内容 | 证据 / 说明 |
|---|---|---|
| ✅ 已完成 | 11 个 YAML；`generated_schema.sql`；v438 建表/索引、v439 链接列、v440 16 枚举 + 7 类型种子、v441 编号/权限/菜单（52 权限码）、v443 `contract_sync_status.out_of_sync`、v444 布尔列 `is_` 前缀重命名；`action_runtime` 覆盖合同主档/版本/修订/模板/义务；`contract.renew` handler；`meta/core/contract_errors.py` 错误码单一来源；`ContractPublishService` 发布服务（S-02 四项门禁 + 条款快照 + 旧版替代 + `current_version_id` + 提交后 best-effort 下发）；`ContractRevisionService` 四类修订分流；`ContractLinkService` 运营下发（发现/写回/幂等/重试）；`meta/jobs/strategic_contract_jobs.py` 到期/提醒/自动续约 job；`ContractObligationService` 义务创建/完成/豁免/逾期；`ContractSignatureService` 发起签署（`contract.request_signature` + 场景档案 `strategic_contract` + `contract` 签署回写适配器）；`strategic_contract_clause_triggers.py` 条款条件触发（并入发布门禁）；`strategic_contract_redline.py` 红线比对；`strategic_contract_clause_insight.py` 条款检索/风险看板 | 迁移 5 passed、动作 6 passed、发布 20 passed、修订 17 passed、下发 20 passed、job + handler 11 passed、发起签署 14 passed、签署目标 8 passed、签署档案 16 passed、义务 12 passed、条款触发 8 passed、红线比对 8 passed、条款检索/看板 6 passed（发布 + 三新文件 42 passed）；`ContractLinkService` 已补 S-05 生效区间校验、三作业已注册维护调度器；示例条款夹具 6 passed（含检索/快照租户隔离）；lint `[actions] 27/0`、`[permissions] 43/0`、field-policies 0 |
| ⏳ P1 未实现 | —（P1 已全部实现） | 契约见 §8.9 |
| ✅ 已完成 | P2：条款条件触发、条款级检索/看板、红线比对（契约见 §8.10） | 条款触发 8 passed、红线比对 8 passed、条款检索/看板 6 passed |
| 🚫 业务数据阻塞（测试已解锁） | 生产条款库正文与模板内容仍需业务提供；测试使用 Common Paper Mutual NDA v1.0（CC BY 4.0）中文改写示例（`meta/tests/fixtures/strategic_contract_clause_examples.yaml`，EXAMPLE ONLY），不进入生产 seed | 生产数据需业务提供 `clause_code + body_text + 模板正文` |

实现顺序（每步独立可验收）：

1. ✅ `meta/core/contract_errors.py` + 发布门禁契约测试（AC-01/03/09）；
2. ✅ 发布服务（版本 / 快照 / 旧版替代）+ 签署联动（AC-02/05/11）；
3. ✅ 修订服务（四类分流，AC-04/13/15；17 passed，含 administrative apply 幂等）；
4. ✅ 运营下发服务（幂等 / 失败重试 / S-05 生效区间，AC-05/06/08；20 passed）；
5. ✅ 到期（含 `on_hold` 到期收敛）/ 提醒 / 自动续约 / 义务逾期 job + handler 并注册维护调度器（AC-12 + 到期用例）；
6. ✅ 义务 P2（AC-14；12 passed）；
7. ✅ P2 条款条件触发 / 红线比对 / 条款检索看板（不新增表结构；发布 + 三新文件 42 passed）；
8. ✅ 示例条款夹具（EXAMPLE ONLY）：完整性 + 触发 / 红线 / 检索看板 6 passed；v443 枚举迁移幂等测试补齐。
9. ✅ 发起签署联动（AC-02/11）：`contract.request_signature` + `strategic_contract` 场景档案 + `contract` 回写适配器（回写 `signed_at`）；14 + 8 + 16 passed。

---

## 14. 风险与未决

| 风险/未决 | 处置 |
|---|---|
| 两层造成数据重复 | 复制字段白名单，价格/释放仍单点；战略层金额仅参考 |
| 修订期间在途订单 | 明确旧版本继续服务在途，新版本只约束新订单 |
| 运营下发失败 | `contract_link` 记录失败并可重试，不阻塞发布 |
| 条款库版本重叠 | 迁移加唯一约束 + 服务层校验生效区间 |
| 纯文书合同相对方标准化 | 本期允许自由文本，后续再评估统一 `contract_party` |
| 与未来 Ariba/Coupa 集成 | 只需在 L0 增加“外部已发布版本 → `contract` + `contract_version`”适配器，释放链路不动；`source_system + external_ref` 保证幂等 |
| 续约链断链 | `previous_contract_id` 自关联 + 发布时校验旧合同状态；禁止跨租户/跨类型续约 |
| PriceUpdate 与运营层价格漂移 | 修订成功即置 `contract_link.out_of_sync`，失败可重试；运营层价格仍是执行 SSOT |

---

## 15. 元数据实现映射（YAML 单一事实）

> 结论：本章的 11 个对象**不新增任何「第二事实源」**。表结构、字段、状态机、动作、权限、可表达的校验全部落在 `meta/schemas/*.yaml`；Python 只保留 YAML 表达不了的跨对象不变量（逐条登记于 §16）。落地顺序固定为 **YAML → 生成 DDL → 迁移搬运 → 种子**（D-SC-13）。

### 15.1 文件清单与映射

| # | YAML 文件 | `id` / `table_name` | 关键顶层键 | 说明 |
|---|---|---|---|---|
| 1 | `contract_type.yaml` | `contract_type` / `contract_types` | `alternative_keys`、`states`、`transitions`、`indexes`、`ui_view_config` | 类型配置对象；默认值下沉；自身不取号 |
| 2 | `contract_template.yaml` | `contract_template` / `contract_templates` | `states`、`transitions`、`deletion_policy`、`indexes` | 模板主档 |
| 3 | `contract_template_version.yaml` | `contract_template_version` / `contract_template_versions` | `states`、`transitions`、`rules`、`deletion_policy` | 版本；`published` 后不可变 |
| 4 | `contract_template_clause.yaml` | `contract_template_clause` / `contract_template_clauses` | `indexes`（无状态机） | 模板-条款明细（顺序 / 是否强制） |
| 5 | `contract_clause.yaml` | `contract_clause` / `contract_clauses` | `alternative_keys`、`states`、`transitions`、`indexes` | 条款库（按版本号并行） |
| 6 | `contract.yaml` | `contract` / `contracts` | `document`、`aspects`、`org_scope`、`numbering`、`states`、`transitions`、`approval`、`rules`、`indexes`、`action_runtime`、`ui_view_config` | 合同头（主档，唯一有 `document`） |
| 7 | `contract_version.yaml` | `contract_version` / `contract_versions` | `states`、`transitions`、`rules`、`deletion_policy`、`indexes` | 版本不可变 |
| 8 | `contract_clause_snapshot.yaml` | `contract_clause_snapshot` / `contract_clause_snapshots` | `deletion_policy: restrict`、`indexes` | 只读快照（无状态机） |
| 9 | `contract_revision.yaml` | `contract_revision` / `contract_revisions` | `states`、`transitions`、`action_runtime`、`indexes` | 修订单 |
| 10 | `contract_link.yaml` | `contract_link` / `contract_links` | `alternative_keys`（唯一键）、`indexes`、`ui_view_config` | 运营下发链接；`sync_status` 是字段枚举，不做状态机 |
| 11 | `contract_obligation.yaml` | `contract_obligation` / `contract_obligations` | `states`、`transitions`、`rules`、`indexes` | P2；按 `contract_type.is_obligation_enabled` 启用 |

### 15.2 `contract.yaml` 关键声明

```yaml
id: contract
name: 战略合同
table_name: contracts
display_name_field: contract_no
aspects: [audit_aspect]

document:
  number_field: contract_no
  business_date_field: effective_from
  state_field: status

org_scope:
  mode: direct
  field: org_id
  write_check: true

numbering:
  no_field: contract_no
  date_field: effective_from
  type_table: contract_types         # 物理表名；取号门面按物理表查询 number_sequence_id
  type_field: contract_type_id       # D-SC-12：不指向 type_definitions

states:
  - {code: draft,           label: 草稿,   category: initial, seq: 1}
  - {code: pending,         label: 审批中, seq: 2}
  - {code: published,       label: 已发布, seq: 3}
  - {code: on_hold,         label: 暂停,   seq: 4}
  - {code: draft_amendment, label: 修订中, seq: 5}
  - {code: expired,         label: 已到期, seq: 6}
  - {code: closed,          label: 已关闭, seq: 7}
  - {code: renewed,         label: 已续约, category: terminal, seq: 8}
  - {code: terminated,      label: 已终止, category: terminal, seq: 9}
  - {code: cancelled,       label: 已取消, category: terminal, seq: 10}

# 动作级迁移的唯一真源（D-SC-14）；rules 不再重复声明同一迁移
transitions:
  - {action: submit,          from: [draft],                      to: pending,         permission: "contract:submit"}
  - {action: publish,         from: [pending],                    to: published,       permission: "contract:publish"}
  - {action: reject,          from: [pending],                    to: draft,           permission: "contract:approve"}
  - {action: hold,            from: [published],                  to: on_hold,         permission: "contract:hold"}
  - {action: resume,          from: [on_hold],                    to: published,       permission: "contract:hold"}
  - {action: start_amendment, from: [published],                  to: draft_amendment, permission: "contract:amend"}
  - {action: terminate,       from: [published, on_hold],         to: terminated,      permission: "contract:terminate"}
  - {action: close,           from: [published, expired],         to: closed,          permission: "contract:close"}
  - {action: expire,          from: [published, on_hold],         to: expired,         permission: "contract:system"}
  - {action: renew,           from: [published, expired],         to: renewed,         permission: "contract:renew"}
  - {action: cancel,          from: [draft],                      to: cancelled,       permission: "contract:cancel"}

# 审批注册唯一真源 = approval_meta_loader；类型差异化路由读 contract_type.approval_route_id
approval:
  table: contracts
  amount_fields: [amount]

# 只放字段级条件守卫；跨对象规则（S-02/S-05/S-08/S-13）留在服务层（见 §16.2）
rules:
  - id: sc_effective_range
    type: validation
    trigger: [before_save]
    condition: "effective_to is not null and effective_to < effective_from"
    message: 合同到期日不得早于生效日
  - id: sc_terminate_reason
    type: validation
    trigger: [before_update]
    condition: "status == 'terminated' and (terminated_reason is null or terminated_reason == '')"
    message: 终止必须填写原因

# 业务动作声明：键名以平台 action_runtime_loader 为准（action_ref / permission /
# governance / idempotent / handler / reason / input_schema / output_schema）。
# 纯状态迁移不写 handler；需要跨对象写入的动作必须写 handler + reason。
action_runtime:
  - action_ref: contract.submit
    permission: "contract:submit"
    governance: audit
    idempotent: true
  - action_ref: contract.request_signature
    handler: "meta.services.strategic_contract_signature:request_signature_handler"
    permission: "contract:submit"
    governance: audit
    idempotent: false
    reason: "需按当前版本正文（main_attachment_id）与调用方提供的签署参与方创建 signature_request，无法由通用状态推进完成"
  - action_ref: contract.publish
    handler: "meta.services.strategic_contract_publish:publish_handler"
    permission: "contract:publish"
    governance: audit
    idempotent: false
    reason: "发布需执行 S-02 门禁（审批/签署/强制条款/金额日期）并联动版本、条款快照与 current_version_id，无法由通用状态推进完成"
  - action_ref: contract.reject
    permission: "contract:approve"
    governance: audit
    idempotent: true
  - action_ref: contract.expire
    permission: "contract:system"
    governance: audit
    idempotent: true
  - action_ref: contract.start_amendment
    permission: "contract:amend"
    governance: audit
    idempotent: true
  - action_ref: contract.submit_amendment
    permission: "contract:amend"
    governance: audit
    idempotent: true
  - action_ref: contract.terminate
    permission: "contract:terminate"
    governance: audit
    idempotent: true
  - action_ref: contract.renew
    handler: "meta.services.strategic_contract_actions:renew_handler"
    permission: "contract:renew"
    governance: audit
    idempotent: false
    reason: "续约需新建合同（复制头 + 取号 + previous_contract_id）并联动旧合同状态，无法由通用状态推进完成"
    input_schema:
      type: object
      properties:
        id: {type: integer}
        effective_from: {type: string, format: date}
        effective_to: {type: string, format: date}
    output_schema:
      type: object
      properties:
        old_contract_id: {type: integer}
        new_contract_id: {type: integer}
        contract_no: {type: string}
```

> `governance` 为单值枚举（`audit` / `none`），不是对象；需要审批时由 `approval` 段与 `contract_type.approval_route_id` 决定，不在动作上重复声明 `require_approval`。

`ui_view_config` 按「列表 / 表单 / 详情」三态完整声明；详情页固定聚合 facets：版本、条款、修订、运营下发链接、义务（`is_obligation_enabled=true` 时显示）。

### 15.3 其余对象声明要点

- `contract_type`：`states` 仅 `active / inactive`；`transitions` 仅启用/停用；字段 `is_auto_renew / renewal_term_months / is_obligation_enabled / approval_route_id / is_signature_required / is_allow_release / number_sequence_id` 是**创建时下沉**的配置，运行时由 `contract` 上的快照列/服务读取，不再回查类型。`number_sequence_id` 指向 `number_sequences.id`，是 `contract.numbering` 取号链路的前置字段（`type_table: contract_types` 按物理表查询本列）。
- `contract_clause`：`alternative_keys` = `(tenant_id, clause_code, version_no)`；`states` = `draft / active / retired`；停用用 `retired`，不物理删除。
- `contract_version`：`states` = `draft / pending / published / superseded / terminated`（5 态，与 §4.2 / §6.2 对齐）；`transitions` = `submit(draft→pending)`、`publish(pending→published)`、`supersede(published→superseded)`、`terminate(published→terminated)`；`superseded / terminated` 出边为空；`deletion_policy: restrict`。
- `contract_clause_snapshot`：无状态机；仅 `insert`，`update/delete` 由服务守卫拒绝（YAML 表达不了，登记 §16.4）。
- `contract_revision`：`states` = `draft / submitted / approved / applied / rejected / cancelled`；`applied` 为终态；动作 `apply` 在 `action_runtime` 声明。
- `contract_link`：不做状态机；`sync_status` 用 `enum_type`；唯一性由 `uq_contract_link` 保证，重复同步按唯一键幂等。
- `contract_obligation`：`states` = `pending / done / overdue / waived`；`overdue` 由定时任务写入（YAML 表达不了，服务/job 兜底）。

### 15.4 字段、Value Help 与 Aspect 落点

- 所有引用字段用 `value_help.source.type: bo`（`party / contract_type / contract_template / contract_clause / org / user`），展示字段显式声明 `display_field`。
- 所有有限选项用 `enum_type` + `value_help.source.type: enum`，**禁止**为新对象使用 `enum_values` 内联（`purchase_contract.yaml` 中的 `enum_values` 属历史写法，不作新范式依据）。
- 业务对象统一 `aspects: [audit_aspect]`，由 Aspect 注入 `created_at / updated_at / created_by / updated_by`，字段列表不重复声明这四列。
- `tenant_id` 由平台 `tenancy` / `audit_aspect` 自动注入（建表 DDL 与读写链路均不手写），YAML 字段清单中**不声明** `tenant_id`；所有唯一索引仍带 `tenant_id` 前缀。
- 只配置例外：`ui.visible / editable / export_visible / import_visible` 默认 true，仅声明 `false` 或业务键只读。

### 15.5 动作与权限

- 标准 CRUD 由 `_standard_actions.yaml` 提供，不在本对象重复声明；业务动作（`submit / publish / reject / terminate / hold / resume / cancel / start_amendment / submit_amendment / expire / renew / apply`）在 `action_runtime` 声明。
- 命名口径（v1.4）：审批驳回统一用 `reject`（`pending → draft`），到期任务统一用 `expire`（`published` / `on_hold → expired`）；不得再使用 `return_for_edit` / `mark_expired`。
- `permission` 一律单段 `{bo}:{action}`，与 §9.1 动作矩阵一一对应；角色到权限点的绑定走权限集，**不写进服务代码**。
- 数据范围统一由 `org_scope` 推导，`contract_version / snapshot / revision / link / obligation` 通过父对象继承，不单独配 `org_scope`。

### 15.6 菜单与种子落点

- 独立菜单：`contract` 主档一席；`contract_version / snapshot / revision / link / obligation` 收进详情 facets，不建菜单；`contract_type / contract_template / contract_clause` 归「合同配置」菜单（法务可见）。
- 菜单与权限点由 `init_menu_permissions.py` 声明，存量环境用一次性退役迁移对齐；不在迁移里重复写菜单定义。
- 种子只写业务主数据（§11.3 的 7 个类型 + 条款 + 模板），按 `code` 判重幂等；**不写** schema 默认值、不写示例合同。

---

## 16. 单一事实审视清单

### 16.1 事实源冲突审计

| # | 事实项 | 潜在第二事实源 | 处置结论 | 机检手段 |
|---|---|---|---|---|
| SF-01 | 合同类型 | `contract_type` vs `type_definitions(scope_bo='contract')` | 保留 `contract_type`（D-SC-02/12）；`type_definitions` **不新增** contract scope；`numbering.type_table=contract_types`（物理表名，取号读 `contract_types.number_sequence_id`） | `lint_metamodel` + 断言无 `scope_bo='contract'` 行 |
| SF-02 | 状态 | YAML `states` vs 服务里的状态字面量 | `states` + `transitions` 为唯一；服务统一调用迁移执行器，禁止 `if status == 'xxx'` 业务分支 | 迁移执行器单测 + 代码检索 |
| SF-03 | 迁移声明 | `transitions` vs `rules: state_transition` 双写 | `transitions` 唯一；`rules` 只做条件守卫（D-SC-14） | `lint_metamodel` 检查同一 from/to 是否重复 |
| SF-04 | 15 条业务规则 | 多个层各实现一遍 | 每条规则登记唯一执行层（§16.2） | 评审 + 对应用例 |
| SF-05 | 错误码 | Spec 表 / 服务常量 / 前端文案 | 单一模块 `meta/core/contract_errors.py` 常量 + i18n key；Spec §8.8 仅文档（D-SC-15） | 服务只抛常量断言 |
| SF-06 | 类型默认值 | `contract_type` 默认 / 服务默认 / 字段 `default` | 类型默认**只在创建时下沉**，运行时不回读；字段 `default` 只表达字段级不可变默认 | `rebate_contract` 同构校验 |
| SF-07 | 枚举值 | `enum_values` vs `enum_type` | 新对象一律 `enum_type` + `value_help` | `lint_metamodel` |
| SF-08 | 审批 | BO `approval:` vs 服务内阈值 | `approval_meta_loader` 唯一；类型路由读 `contract_type.approval_route_id` | 审批注册快照测试 |
| SF-09 | 权限 | YAML `permission` vs 代码权限串 | 唯一来源 = YAML 动作声明；权限码单段 | 动作矩阵对拍 |
| SF-10 | 表结构 / DDL | YAML vs 迁移手写 | `sync_schema --generate` 生成，迁移逐字搬运（D-SC-13） | `drift_check` + `sync_schema --diff` |
| SF-11 | 部分唯一索引 | YAML `indexes` 是否支持 `WHERE` | 已支持 `type: partial` + `condition`，由生成 DDL 输出 `WHERE`，无需迁移例外 | `drift_check` + 生成 DDL 断言含 `WHERE` |
| SF-12 | 种子 | seed vs schema 默认值 | seed 只写业务主数据，按 `code` 幂等 | 重复执行幂等测试 |
| SF-13 | 菜单 | init 脚本 vs 存量 DB | 声明在 `init_menu_permissions.py`，存量用退役迁移 | 菜单快照测试 |
| SF-14 | 快照只读 | YAML 无法表达禁 `UPDATE/DELETE` | 服务守卫 + AC-02/AC-09 回归 | 服务层单测 |
| SF-15 | 续约链 | 战略 `contracts.previous_contract_id` vs 运营合同同名 | 语义各归各表：战略=续约链，运营=`purchase/sales_contracts`=续签链；禁止跨表共用视图/外键 | schema 评审 |
| SF-16 | 动作命名 | Spec 文案 vs YAML `action_ref` | 统一为 `reject` / `expire`（对齐头部产品与平台惯例）；禁止 `return_for_edit` / `mark_expired` | `lint_metamodel` actions + 全仓检索 |

### 16.2 规则执行层归属（S-01 ~ S-15）

| 规则 | 唯一执行层 | 落点 |
|---|---|---|
| S-01 | 部分唯一索引 + 服务并发 | `uq_contract_version_published`；发布事务唯一键冲突转可读错误 |
| S-02 | 服务（跨对象门禁） | `publish` 前校验审批 / 签署 / 强制条款 / 金额日期 |
| S-03 | 服务（只读守卫） | 快照仓储禁止 `update / delete` |
| S-04 | YAML `rules` + 服务分支 | `revision_type` 枚举；`rules` 校验 `to_version_id` 仅 Amendment 必填 |
| S-05 | 服务（跨对象） | 域内已实现：`ContractLinkService.sync/retry` 校验 `published` 且处于生效区间（`SC_CONTRACT_NOT_EFFECTIVE`）；销售/采购合同**激活**入口的守卫待对应域接线（跨域改动，需协作） |
| S-06 | 架构约束（不落字段） | 用例断言发布前后 `released` 数值不变 |
| S-07 | 服务（发布事务） | 新版本发布时旧 `published` 置 `superseded` |
| S-08 | YAML `transitions` + 服务 | `terminated` 出边为空；运营侧创建校验 |
| S-09 | YAML `permission` + `org_scope` | `actions` 权限；数据范围由 `org_scope` |
| S-10 | 服务编排 | `renew` 动作：复制相对方/类型/模板 + 写 `previous_contract_id` |
| S-11 | YAML `semantics.immutable` + `deletability` + 服务 | `contract_no` 只读；仅 `draft` 可删 |
| S-12 | DB 唯一索引 + 服务重试 | `uq_contract_link`；`sync_attempts / sync_error` |
| S-13 | 服务编排 | 续约新合同重走审批/签署；旧合同置 `renewed` |
| S-14 | YAML `rules` + 服务 | 创建义务前校验 `contract_type.is_obligation_enabled` |
| S-15 | 服务编排 | PriceUpdate 只写 `payload_json`，不建版本 |

### 16.3 落地门禁（每步可取证）

```bash
python -m meta.tools.sync_schema --generate
python -m meta.tools.sync_schema --diff
python -m meta.tools.lint_metamodel
python -m meta.tools.drift_check
python d:\filework\test.py --file meta/tests/<contract 相关用例>
python scripts/gen_specs_index.py
```

### 16.4 YAML 不可表达例外登记

| 例外 | 为何 YAML 表达不了 | 兜底 | 机检 |
|---|---|---|---|
| 快照禁改 / 版本禁改 | YAML 无「禁止 UPDATE/DELETE」原语 | 服务守卫 + 仓储只读 | AC-02 / AC-09 |
| 到期 `expired`、义务 `overdue` | 时间驱动，非人触发 | 定时任务调用迁移执行器 | job 用例 |
| 发布门禁（S-02 / S-05 / S-13） | 跨对象聚合校验 | 服务编排 | AC-03 / AC-06 |
| 类型默认下沉时机 | 创建时一次性复制 | 服务在 create 时快照 `contract_type` | 创建用例断言 |
| 续约链跨类型 / 跨租户校验 | 自关联跨行约束 | 服务校验 | AC-10 |

### 16.5 单一事实 / 元数据模型审视记录（v1.5，2026-12-03）

以 `lint_metamodel --all` + `sync_schema --check --against snapshot` 对契约域做一次规范审视，发现并修正 4 处偏离（均为最小修正，不重写）：

| # | 偏离 | 规范依据 | 修正 | 取证 |
|---|---|---|---|---|
| A-01 | 7 个 boolean 字段缺 `is_` 前缀：`contract_types.allow_release / requires_signature / auto_renew / obligation_enabled`、`contracts.signature_required`、`contract_clauses.mandatory`、`contract_template_clauses.required` | LINT-6（boolean 必须以 `is_` 前缀） | 同步改 YAML 字段 `id/db_column` + 服务读取键 + 测试夹具；新增 **v444** 幂等 `RENAME COLUMN`，v438/v440 保持冻结 | `lint_metamodel` 无 LINT-6；`v444` 用例断言 7 列新名、旧名消失、可重复执行与回滚；`sync_schema --check --against snapshot` 0 drift |
| A-02 | `contract_obligation` 的 create/complete/waive handler 未被声明，动作引擎不可达（死代码） | §15.5（业务动作在 `action_runtime` 声明） | 在 YAML 补 4 条 `action_runtime`：`create/complete/waive` 带 handler，`mark_overdue` 仅 `contract_obligation:system` 权限 | 声明测试 `test_handlers_are_importable` 通过；义务 12 passed |
| A-03 | v441 只落了 CRUD 与部分 transition 权限，12 个 transition 权限码缺失（transition-only 不会自动派生） | SF-09（权限唯一来源 = YAML 动作声明） | v441 `PERMISSIONS` 40 → 52，补齐 `contract:system`、`contract_type:activate/deactivate`、`contract_template:activate/retire/version_publish/version_retire`、`contract_version:submit/supersede`、`contract_revision:submit/cancel`、`contract_obligation:system` | 迁移用例按 `len(PERMISSIONS)` 断言 52 落库并授权 |
| A-04 | 文档字段名与 YAML/DDL 漂移（`signature_required`、`obligation_enabled`、`allow_release`、`auto_renew`、`mandatory`、`required(bool)`） | D-SC-13（YAML 为唯一事实源） | 本 Spec 字段表与正文统一改为 `is_` 前缀；`run_auto_renew` / `allow_release_disabled` 等标识符不改 | 全仓检索旧列名仅存于 v438/v440 冻结迁移与 v444 重命名清单 |

> 已知无关失败：`test_action_registration_ratchet.py` 的 `bo_action_registrations.py` 行数基线（834）低于 HEAD（840），由其他分支提交 `472623a9` 引入，与契约域改动无关，未在本轮修改。

---

## 17. 仓内依据

- 释放与守卫：[contract_guard.py](../meta/core/contract_guard.py)
- 销售合同行派生口径：[sales_contract_line.yaml](../meta/schemas/sales_contract_line.yaml)
- 采购合同数量/价值口径：[purchase_contract_line.yaml](../meta/schemas/purchase_contract_line.yaml)
- 类型配置对象范式：[rebate_contract_type.yaml](../meta/schemas/rebate_contract_type.yaml)、[rebate_contract.yaml](../meta/schemas/rebate_contract.yaml)
- 统一类型主数据（边界参照）：[type_definition.yaml](../meta/schemas/type_definition.yaml)
- YAML 单一事实与元数据规范：[02-yaml-conventions-v2.md](../architecture/02-yaml-conventions-v2.md)、[01-principles.md](../architecture/01-principles.md)
- 附件多态挂接：[attachment_link.yaml](../meta/schemas/attachment_link.yaml)
- 电子签署：[signature_request.yaml](../meta/schemas/signature_request.yaml)、[spec-platform-e-signature-2026-12-03.md](./spec-platform-e-signature-2026-12-03.md)
- 合同链接迁移：`v278__sales_contract_links.py`、`v287__purchase_contract_links.py`
- YAML 先行迁移范式：`v437__e_signature.py`（DDL 与 `generated_schema.sql` 逐字一致）

---

## 18. 头部产品对标摘要（v1.4）

> 本节只收录影响本 Spec 决策的结论；完整证据与官方链接见 4 份研究文档（访问日期 2026-12-03）。

| 结论 | 头部产品证据 | 对本 Spec 的落点 |
|---|---|---|
| 审批驳回统一命名 `reject`，回到草稿/修订草稿 | Oracle Fusion 动作 `Reject`：Pending approval → Draft / Under amendment【确定】；平台 `change_request` / `purchase_order` / `inspection` 同用 `reject` | §6.1 / §15.5：`pending → draft` 动作名 `reject` |
| 到期统一命名 `expire`，进入终态 `expired` | Oracle Fusion `Expire`：Active → Expired【基本确定】；SAP Ariba `Expire`：Published → Expired【确定】；`rebate_contract` 同用 `expire` | §6.1 / §15.5：`published → expired` 动作名 `expire` |
| 续约 = 新合同 + 关联旧合同 | Ironclad 续约「creates a new contract and record」；Agiloft `Create Related Contract` + `Parent Contract ID`【确定】 | D-SC-09 / §8.5（已实现 handler） |
| 自动续约不产生新记录 | Ironclad auto-renewal「does not create a new contract or a new record」【确定】；Agiloft 到期按是否存在关联续约合同自动置 `Expired` / `Renewed` | §8.9 `run_auto_renew` 仅生成草稿新合同；到期状态由关联关系推导 |
| CLM 不承接额度释放 | Icertis / Conga / Sirion / Agiloft / Ironclad / DocuSign / LinkSquares 均无 release / consumption 语义 | D-SC-07 / §10 边界不变 |
| 义务独立建模且按类型开关 | CLM 7 家均有义务/里程碑；Sirion、Icertis 最深 | D-SC-10 / §8.6 P2 |

来源：[CLM 专项研究](./research-clm-specialists-2026-12-03.md)、[SAP 合同研究](./research-sap-contracts-2026-12-03.md)、[Oracle Fusion 合同研究](./research-fusion-contracts-2026-12-03.md)、[采购套件合同研究](./research-procurement-suite-contracts-2026-12-03.md)。