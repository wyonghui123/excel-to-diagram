# 供应商生命周期管理规格草案

> **版本**：v0.3 | **日期**：2026-12-05 | **状态**：草案（P0/P1 已交付；P2-03 / P2-04 细化待评审）
>
> **上游研究**：[头部产品供应商生命周期管理能力横向研究](../../specs/research-supplier-lifecycle-landscape-2026-12-05.md)（SAP Ariba SLP、SAP S/4HANA BP、Oracle Fusion SLP、Coupa、金蝶云·星瀚、甄云 SRM、用友 BIP、企企通，S1–S24）
>
> **关联规格**：供应商门户（注册/变更审批）、采购订单对象模型、返利域 Spec（结算豁免口径可复用）、平台分层执行内核
>
> **范围**：注册/准入 → 合格 → 合作 → 暂停/冻结 → 黑名单 → 退出 → 再准入；含资质、分级/绩效（P2）、下游单据控制。
> **非目标**：供应商门户 UI 细节、招投标算法、外部征信数据采购、履约过程中的质量/交付执行。
>
> **本文回答**：生命周期状态放在哪一层、有哪几个态、谁能改、改完如何卡下游、先做什么、如何平滑迁移。

---

## 历史对象（已废弃）

> **[DEPRECATED 2026-12-29]** 以下旧准入聚合根无生产写方，保留表结构与 v450 FK（不 DROP、不删迁移）：
> `supplier_lifecycle_process`、`supplier_process_participant`、`supplier_form_template`、
> `supplier_form_template_version`、`supplier_form_response`、`supplier_form_answer`。
>
> **替代**：证书 `supplier_certificate` + 资格结论 `supplier_qualification`（SASS B1）。
> 口径依据：`docs/specs/spec-supplier-crm-app-ssot-2026-12-29.md`（B5 / D-SS-5）。

---

## 实现契约摘要（实现期只读本节）

1. **阶段落在关系层，不上 party**：新增 `party_relation.lifecycle_stage`（仅 `role='vendor'` 使用），`party` 只做身份锚。
2. **双轴**：`lifecycle_stage` 是业务真源；`party_relation.status` 对 vendor 为派生投影（`qualified/temporary→active`，其余→`inactive`），对 customer 保持人工 `active/inactive`，`customer` 的 `lifecycle_stage` 恒为 `NULL`。
3. **七态（P2 起）**：`registered → prospective → temporary → qualified ⇄ suspended`；`temporary → prospective`（到期/撤销）；任意 → `blacklisted` → `exited`；`exited → registered`（再准入）。P0/P1 交付时为六态，P2 增加 `temporary`（§4.7）。
4. **写保护**：vendor 关系的 `lifecycle_stage` / `status` 只能经动作修改，通用 CRUD 直改一律拒绝（`SupplierLifecycleGuardInterceptor`，优先级约 46）。
5. **下游只卡新承诺**：`purchase_order`、`purchase_contract`、寻源授标在提交/确认时校验阶段；收货、发票、付款等结算类不受 `suspended/exited` 阻断。
6. **黑名单是 party 级**：独立对象 `supplier_blacklist`，防止同主体换法人/换档案重进；到期只解除黑名单，不自动恢复 `qualified`。
7. **P0**：状态机写保护 + 下游承诺闸门 + 停用/退出前置校验 + `vendor_account.restrict_on` 补齐 + 合同 `supplier_account_id` 外键。
8. **P1**：准入审批、资质类型/证书 + 有效期、暂停/恢复/退出/再准入、party 级黑名单。
9. **P2**：绩效评估与分级、临时供应商与有效期（第七态，§4.7）、site 薄绑定与生效期（§4.6）、风险雷达。
10. **迁移**：新增列可空；`vendor+active→qualified`、`vendor+inactive→suspended`、`customer→NULL`；先 `warn` 后 `enforce`（配置开关 `supplier.lifecycle.enforcement`）。
11. **单一事实**：阶段只在 `party_relation.lifecycle_stage` 声明；下游不得复制阶段列，只读投影后的 `status` 或调用 `SupplierGateService`（SSOT 审查见 §3.5）。
12. **元数据驱动**：阶段、迁移、动作、权限、枚举全部在 YAML 声明，`rules` 为迁移真源，服务只做编排与前置校验；落地清单见 §3.6。

---

## 0. 结论摘要

1. **现状只有「一个开关」**：`party_relation.status` 仅 `active/inactive`，`vendor_account` 无状态、无生效期，无法表达「已登记但未准入」「合格但暂停」「黑名单」「退出」等真实业务态。
2. **头部产品无一使用单布尔值**：Oracle 用 `prospective / spend authorized` + PO Hold，SAP 用中央/公司代码/采购组织三级冻结，金蝶用 6 态 + 单据管控模型。结论：**生命周期阶段与可用性开关必须分离**（研究稿 §0.1、§10.1）。
3. **资格 ≠ 交易资格**：`prospective` 只能寻源/资质评估，不能发生财务交易；准入未通过不等于停用（Oracle S6/S7、金蝶 S15）。
4. **冻结/黑名单/退出是三个不同层级**：`suspended` 是可恢复中间态；`blacklisted` 是 party 级重手段且到期不自动恢复；`exited` 是关系终止但可再准入。
5. **下游只卡「新承诺」**：停用/退出/黑名单不得阻断既有收货、发票、付款，否则会造成财务断链（研究稿 §0.6、SAP S5）。
6. **P0 的实质是把现有漏洞补上**：当前停用无前置校验、合同完全不校验供应商状态、PO 仅在 `submitted/confirmed` 校验且不按法人匹配、发票/寻源零校验、通用 CRUD 可绕过状态机。
7. **不引入第二套真源**：不做 `vendor_account.status`，不复刻阶段列到下游；统一由 `party_relation` + 派生 `status` + 守卫服务提供判断。

---

## 1. 背景与现状审计

### 1.1 三层客商模型（现状）

```
party（身份锚，party_archive）
  └─ party_relation（关系层，role=customer/vendor；唯一键含 le_org_id 法人）
       └─ vendor_account（供应商档案，1:1 挂在 vendor 关系上）
       └─ customer_account（客户档案，1:1 挂在 customer 关系上）
```

- `party_relation` 唯一键 = `(party1_id, party2_id, role, le_org_id)` 部分唯一索引（`le_org_id IS NOT NULL`），见 [party_relation.yaml](../../../meta/schemas/party_relation.yaml) L393–397。
- `le_org_id` 是法人粒度，注释已明确「停用 = 该法人范围内冻结/复通」，同一对手在不同法人各行独立启停（L32–38、L462–466）。
- `vendor_account.relation_id` 为 1:1 关系引用（[vendor_account.yaml](../../../meta/schemas/vendor_account.yaml) L119–125），无 `status`、无生效期；`deletion_policy.restrict_on` 为空 `[]`（L71–76），但注释错误声称「零引用方」。

### 1.2 已核实缺口（带文件/行号）

| # | 缺口 | 证据 |
|---|---|---|
| G1 | 关系层只有 `active/inactive` 两态，无阶段、无原因、无审计轨迹 | [party_relation.yaml](../../../meta/schemas/party_relation.yaml) L364–382、L468–474 |
| G2 | 停用无前置校验：有在途承诺/未结清单据也能停用 | `PartyRelationGuardInterceptor`（优先级 43）只校验镜像/角色/唯一性，不校验状态；[wiring.py](../../../meta/api/wiring.py) 域守卫装配 |
| G3 | 供应商档案可挂非 vendor 或已停用的关系 | `PartyAccountGuardInterceptor`（优先级 44）仅校验 `relation_id` 存在性 + 角色匹配 |
| G4 | 通用 CRUD 可直改 `status`，绕过状态机 | [bo_status_interceptor.py](../../../meta/core/interceptors/bo_status_interceptor.py) 只发状态变更事件，不阻断 |
| G5 | PO 仅在提交/确认校验，草稿不校验；且不按法人匹配、不查黑名单/档案 | [purchase_order_guard_service.py](../../../meta/services/purchase_order_guard_service.py) `_require_vendor` L334–343 → `_vendor_relation_exists` L986–994（`role='vendor' AND COALESCE(status,'active')='active'`） |
| G6 | 采购合同完全不校验供应商状态 | [purchase_contract.yaml](../../../meta/schemas/purchase_contract.yaml) `supplier_account_id` L227、transitions L968 起，无任何供应商校验 |
| G7 | 供应商发票不校验供应商状态 | [vendor_invoice.yaml](../../../meta/schemas/vendor_invoice.yaml) `supplier_account_id` L387（NOT NULL） |
| G8 | 寻源邀请不校验供应商阶段 | [supplier_negotiation_supplier.yaml](../../../meta/schemas/supplier_negotiation_supplier.yaml) `vendor_account_id` L109、`invitation_status` L123–136 |
| G9 | `vendor_account` 删除无反向约束 | [vendor_account.yaml](../../../meta/schemas/vendor_account.yaml) L71–76 |
| G10 | `purchase_contracts.supplier_account_id` 有列无外键 | [generated_schema.sql](../../../meta/schemas/generated_schema.sql) 列在 L4805；FK 仅在 `purchase_orders` L4961、`supplier_negotiation_suppliers` L7013、`vendor_invoices` L7972 |
| G11 | 无资质、无黑名单、无准入单、无分级/评估对象 | 已确认 schema 目录不存在 `supplier_blacklist` / `supplier_assessment*`；资质证书对象实现名为 `supplier_certificate`（表 `supplier_qualifications`）；旧对象 `supplier_qualification`（v450，单数）是**资格结论投影**（`generic_api_mode: read_only`，唯一生产写方 = `SupplierQualificationService`，见 `docs/specs/spec-supplier-crm-app-ssot-2026-12-29.md` B1） |

其他引用 `supplier_account_id` 的对象（`consignment_settlement`、`consignment_consumption`、`purchase_receipt_delivery`、`receipt`、`sourcing_rule_line`、`supplier_response`、`employee`、`equipment`）属于结算/历史引用，本 spec 只把它们纳入 `vendor_account.restrict_on` 清单，不改其行为。

### 1.3 头部产品对标摘要

> 详细证据与来源见[研究稿](../../specs/research-supplier-lifecycle-landscape-2026-12-05.md) §1–§9。

| 维度 | 头部做法 | 本方案 |
|---|---|---|
| 阶段与开关 | Oracle `prospective/spend authorized` + `ACTIVE/INACTIVE` + PO Hold；SAP 三级冻结；金蝶 6 态 | 双轴：`lifecycle_stage` + 派生 `status` |
| 准入 | 注册 → 审核 → 潜在 → 合格（Coupa S12、金蝶 S15、用友 S20） | `registered → prospective → qualified` |
| 冻结 | Oracle PO Hold、SAP 冻结只阻新交易、用友冻结/解冻 | `suspended` 可恢复，只卡新承诺 |
| 黑名单 | 甄云集团级、用友黑/白名单、金蝶失效 | `supplier_blacklist` party 级 |
| 资质 | Ariba 到期/复评、企企通有效注册时间、用友有效期检查 | 资质证书对象 + 有效期 + 到期预警 |
| 退出/再准入 | 金蝶退出/失效可再准入、Oracle 重新注册 | `exited → registered` |
| 粒度 | 公司代码/采购 BU/site/组织 | 沿用 `party_relation.le_org_id` 法人粒度 |
| 下游 | 只阻新 PO，既有发票可结算 | 承诺类拦截、结算类豁免（§7） |

---

## 2. 目标 / 非目标 / 术语

### 2.1 目标

1. 建立可表达「登记/潜在/合格/暂停/黑名单/退出」的供应商生命周期状态机。
2. 让所有「新承诺」类单据在写入时统一受生命周期约束，且不破坏既有结算链路。
3. 把资质有效期与准入结果绑定，资质失效不得保持 `qualified`。
4. 黑名单落到 party 级，防止换法人/换档案重进。
5. 支持退出后再准入，生命周期成环。

### 2.2 非目标

- 不重构 `party` / `party_relation` / `vendor_account` 三层结构。
- 不新建供应商门户（已有门户 spec 承接，本 spec 只定义审批结果如何驱动状态）。
- 不做招投标算法、外部征信、AI 审资质。
- 不做履约执行（质检、交付考核）本身，只消费其结果（P2）。

### 2.3 术语

| 术语 | 含义 |
|---|---|
| 阶段（stage） | 供应商在生命周期中的业务位置，落在 `party_relation.lifecycle_stage` |
| 可用性（status） | 下游既有闸门消费的 `active/inactive`，vendor 由阶段派生 |
| 承诺类单据 | 会产生新采购义务的单据：采购订单、采购合同、寻源授标 |
| 结算类单据 | 对既有义务进行履约结算的单据：收货、供应商发票、付款、寄售结算 |
| 准入 | 从 `prospective` 转为 `qualified` 的审批与资质校验过程 |
| 再准入 | 从 `exited` 回到 `registered` 后重新走准入 |

---

## 3. 领域模型

### 3.1 双轴模型

| 轴 | 字段 | 真源 | 适用角色 | 维护方式 |
|---|---|---|---|---|
| 业务阶段 | `party_relation.lifecycle_stage` | **唯一真源** | 仅 `vendor` | 只能经动作迁移 |
| 可用性 | `party_relation.status` | vendor 为派生；customer 为人工 | 两者 | vendor 由阶段投影；customer 人工 `activate/deactivate` |

**派生规则（vendor）**：

```
lifecycle_stage in ('qualified', 'temporary') → status = 'active'
lifecycle_stage in (其余五态)                 → status = 'inactive'
lifecycle_stage IS NULL                       → 保持人工 status（迁移前存量行）
```

- 投影在动作迁移成功后同步写入，禁止业务代码直接写 vendor 的 `status`。
- customer 关系 `lifecycle_stage` 恒为 `NULL`，继续使用现有 `activate/deactivate`。

### 3.2 七态状态机（P2 起）

```mermaid
stateDiagram-v2
    [*] --> registered: 注册/建档
    registered --> prospective: approve_registration
    prospective --> temporary: grant_temporary（限时授权）
    prospective --> qualified: qualify（准入+资质）
    temporary --> qualified: qualify（提前完成准入）
    temporary --> prospective: revoke_temporary（撤销/到期共用边）
    temporary --> suspended: suspend
    suspended --> temporary: resume（临时未到期）
    suspended --> prospective: resume（临时已到期）
    qualified --> suspended: suspend
    suspended --> qualified: resume
    qualified --> exited: exit
    temporary --> exited: exit
    suspended --> exited: exit
    prospective --> exited: exit
    registered --> exited: exit
    qualified --> blacklisted: blacklist
    temporary --> blacklisted: blacklist
    suspended --> blacklisted: blacklist
    prospective --> blacklisted: blacklist
    blacklisted --> exited: exit / 到期解除
    exited --> registered: reapply（再准入）
```

| 状态 | 含义 | 主数据可见 | 可寻源 | 可交易 |
|---|---|---|---|---|
| `registered` | 已注册，待审核 | 否 | 否 | 否 |
| `prospective` | 潜在，审核通过 | 否 | 是 | 否 |
| `temporary` | 临时授权，限时交易（§4.7） | 是（标记） | 是 | 是（有效期内；禁合同，见 §4.7.5） |
| `qualified` | 合格，准入通过 | 是 | 是 | 是 |
| `suspended` | 暂停/冻结，可恢复 | 是 | 可配置（默认是） | 否（仅结算类继续） |
| `blacklisted` | 黑名单，party 级 | 是（标记） | 否 | 否（结算类在途见 §7/Q5） |
| `exited` | 已退出，可再准入 | 是（标记） | 否 | 否（仅结算类继续） |

**迁移约束**：

- `registered → prospective` 必须存在已审批通过的准入单。
- `prospective → qualified` 必须所有「准入强制资质」在有效期内。
- `prospective → temporary` 需 `grant_temporary`：`temporary_valid_to` 必填、`valid_from ≤ valid_to` 且 `valid_to ≥ 当日`，原因必填。
- `temporary → qualified` 走正常 `qualify` 并清空临时期；`temporary` 到期只能回 `prospective`，**不得**自动转 `qualified`。
- `temporary` 到期不阻断在途收货 / 发票 / 付款；新承诺立即按 `prospective` 处理。
- `suspended` 恢复时按临时期判定：未到期回 `temporary`，已到期回 `prospective`；无临时期回 `qualified`。
- `suspended → qualified` 需 `resume` 动作并记录原因。
- 任意 → `blacklisted` 需 party 级黑名单记录；`blacklisted → qualified` **不允许**，必须先 `exit` 再 `reapply`。
- `blacklisted` 到期只解除黑名单记录，状态转为 `exited`，不自动回 `qualified`。

### 3.3 状态 × 业务动作矩阵

| 业务动作 | registered | prospective | temporary | qualified | suspended | blacklisted | exited |
|---|---|---|---|---|---|---|---|
| 维护档案 / 上传资质 | 允许 | 允许 | 允许 | 允许 | 允许 | 允许（只读优先） | 允许 |
| 提交准入 | 允许 | — | — | — | — | — | 允许（再准入） |
| 寻源邀请 / 投标 | 拒绝 | 允许 | 允许 | 允许 | 允许（可配置） | 拒绝 | 拒绝 |
| 采购订单（新承诺） | 拒绝 | 拒绝 | 允许（有效期内） | 允许 | 拒绝 | 拒绝 | 拒绝 |
| 采购合同（新承诺） | 拒绝 | 拒绝 | 拒绝（Q16） | 允许 | 拒绝 | 拒绝 | 拒绝 |
| 寻源授标转合同 | 拒绝 | 拒绝 | 拒绝（Q16） | 允许 | 拒绝 | 拒绝 | 拒绝 |
| 收货 / 入库 | 拒绝 | 拒绝 | 允许 | 允许 | 允许 | 在途允许 | 在途允许 |
| 供应商发票 | 拒绝 | 拒绝 | 允许 | 允许 | 允许 | 在途允许（付款另控） | 在途允许 |
| 付款 | 拒绝 | 拒绝 | 允许 | 允许 | 允许 | 需人工审批（Q5） | 允许 |
| 寄售结算 / 消耗 | 拒绝 | 拒绝 | 允许 | 允许 | 允许 | 在途允许 | 在途允许 |

> 原则：**承诺类按阶段硬卡，`temporary` 仅放行 PO 与结算类，合同 / 授标转合同仍按 `qualified`；结算类只豁免 `suspended/exited`；`blacklisted` 的付款边界见 Q5。**

### 3.4 对象总览（目标态）

| 层 | 对象 | 分类 | 状态 | 复用/新建 |
|---|---|---|---|---|
| 关系 | `party_relation` | 既有 | 新增 `lifecycle_stage` + 临时期 `temporary_valid_from/to` | 扩展 |
| 档案 | `vendor_account` | 既有 | 无状态（阶段在关系层） | 扩展约束 |
| 配置 | `supplier_qualification_type` | `configuration` | active/inactive | P1 新建 |
| 主数据 | `supplier_certificate`（表 `supplier_qualifications`） | `master_data` | valid/expiring/expired | P1 新建（结论投影另见 v450 `supplier_qualification`） |
| 主数据 | `supplier_blacklist` | `master_data` | active/released/expired | P1 新建 |
| 单据 | `supplier_onboarding` | `transactional` | draft/submitted/approved/rejected | P1 新建 |
| 配置 | `supplier_assessment_template` | `configuration` | active/inactive | P2 新建 |
| 单据 | `supplier_assessment` | `transactional` | draft/scored/closed | P2 新建 |
| 主数据 | `vendor_site` | `master_data` | status active/inactive + 生效期读时派生 | P2 新建（薄绑定） |

### 3.5 单一事实（SSOT）规范审视

本 spec 遵循「一个语义只有一个声明处」。下表为强制约定，实现期不得新增未登记的真源。

| 语义 | 唯一真源 | 禁止的重复声明 |
|---|---|---|
| 业务阶段 | `party_relation.lifecycle_stage`（仅 `role='vendor'`） | `vendor_account.status`、下游单据阶段列、`supplier_onboarding` 上的阶段字段 |
| 供应商可用性 | vendor 由 `lifecycle_stage` 投影；customer 为 `party_relation.status` 人工维护 | vendor 独立维护 `status` 真源；档案层 `status` |
| 阶段 → 可用性投影 | 阶段动作服务单点写入 `status`（`qualified/temporary→active`，其余→`inactive`） | 各业务代码各自写 `status`；以 `status` 反推阶段 |
| 临时有效期 | `party_relation.temporary_valid_from/to`（仅 `stage='temporary'` 有效） | 独立临时授权表；`is_temporary` 布尔；下游单据存过期日 |
| 黑名单事实 | `supplier_blacklist`（party 级，`status=active` 为命中判定） | 关系行 `lifecycle_stage='blacklisted'` 作为判定源；档案 `is_blacklisted` 布尔列 |
| 黑名单 → 阶段 | `blacklist` 动作投影阶段；到期任务投影为 `exited` | 业务代码直接写 `lifecycle_stage='blacklisted'` |
| 准入过程 | `supplier_onboarding`（状态 + 审批留痕） | 关系行存 `approved_by/approved_at` 作为审批真源 |
| 资质有效性（证书事实） | `supplier_certificate.status` + `valid_to`（表 `supplier_qualifications`） | 关系行存 `qualification_ok/is_qualified`；档案存证书文本 |
| 资格结论 | `supplier_qualification`（v450 投影，唯一写方 = `SupplierQualificationService`） | 质量域 / 员工合规各自再存一份结论；无写方却把投影当真源 |
| 资质挂载点 | `supplier_certificate.party_relation_id`（Q3 定后唯一） | 同时挂 `vendor_account_id` 形成双挂 |
| site 身份与地址 | `locations(location_type='supplier_site')` 的 `code` / `address_id` / `party_id` | `vendor_site` 复制编码/地址；另建第二套 site 树 |
| site 档案绑定 | `vendor_site(party_relation_id, location_id)` 单行 | `vendor_account` 内嵌 site 明细；同 relation 同 location 多行 |
| 默认 site | `vendor_account.default_outsourcing_location_id`（既有 SS13） | `vendor_site.is_default` 形成第二默认真源 |
| 阶段变更留痕 | `lifecycle_changed_at/by/reason/reason_code` | 另建并行「阶段历史」表之前不重复；事件日志只做审计副本 |
| 原因码 | 各动作写入 `lifecycle_reason_code`；黑名单动作以 `supplier_blacklist.reason_code` 为准，关系行仅快照 | 两处互为真源 |
| 法人解析 | `resolve_legal_entity(org_id)` 单点 | 下游各自实现 org→legal_entity 上溯 |
| 下游约束 | `SupplierGateService` 单点判定 | 各服务复制阶段判断 SQL/规则 |
| 灰度开关 | `supplier.lifecycle.enforcement`（全局默认 + 按对象覆盖，按固定优先级解析） | 各服务读不同配置键 |
| 枚举 | 平台字典（`value_help`）为动态真源，YAML `enum_values` 仅静态回退，字典 seed 走 `migrate_enums.py`（不在 `meta/core/models_enums.py` 另建 Python 枚举） | 代码裸字符串、前端硬编码枚举 |
| 状态迁移声明 | 顶层 `transitions` 为运行时单一真源（`load_transitions` 只读它），`rules` 须可由 `transitions` 派生（`platform_check` 校验）；新增迁移两处同步 | `rules` 与 `transitions` 各写一套且不一致 |
| 对象语义分类 | 现有对象用 `semantics.category`；新增对象补 `bo_category` 受控枚举，二者不混用 | 自造分类值；把 `bo_category` 与 `semantics.category` 当同一枚举 |
| 展示用阶段/资质状态 | 视图/查询派生（`v_vendor_account_lifecycle`） | `vendor_account` 新增派生存储列 |
| 单据上的法人快照 | 执行快照（如 `purchase_legal_entity_id`），只回放不改写 | 以快照反推关系层 `le_org_id` |

**判定规则**：

1. 可由其他字段推导的值只保留推导源；派生值可以是「投影缓存」，但必须单点写入且明确标注。
2. 两处互相引用时，声明唯一起源方向，另一侧仅作回填/快照，不参与再判定。
3. 下游只读 `SupplierGateService` 结果或派生 `status`，不得复制阶段判断逻辑，也不得在单据上落阶段列。

**落地检查（可静态校验）**：

- 全仓搜索 `lifecycle_stage` 写入点：只允许阶段动作服务与迁移脚本，其他命中即违规。
- 全仓搜索 `party_relations` 的 `UPDATE ... status`：除 customer 的 `activate/deactivate` 与阶段投影单点外不得命中。
- 下游涉及供应商的 `WHERE ... status` 查询：迁移期允许读派生列，终态必须走 `SupplierGateService`。
- 新对象禁止出现 `is_qualified` / `is_blacklisted` / `stage` 等冗余布尔或重复枚举列。

**残差风险与处置**：

- `party_relation.status` 同一列承载两种语义（customer 真源 / vendor 投影）。当前为兼容下游既有闸门保留物化投影；若后续统一改为视图计算，登记 Q11。
- 黑名单「记录」与关系「阶段」同时存在，属「事实 + 投影」关系而非双真源；必须保证只由 `blacklist` / 到期任务写阶段。

### 3.6 元数据模型驱动审视

平台的对象、字段、状态、动作、权限、视图均以 `meta/schemas/*.yaml` 声明为准，服务层只承载计算与编排。本 spec 逐项检查如下（现状依据：`party_relation.yaml`、`vendor_account.yaml`、`crm_opportunity.yaml`）。

| 检查项 | 平台规范 | 本 spec 处置 |
|---|---|---|
| 分类与语义配对 | `bo_category`（transactional/master_data/analytical/configuration）与 `semantics.category`（core_entity/business_document/business_object/relationship…）分别取受控枚举 | 现有 `party_relation` 为 `relationship`、`vendor_account` 为 `core_entity`；新增对象按受控枚举补齐，不混用 |
| 字段语义 | 字段需 `semantics.meaning`；可筛字段补 `filterable/filter_type/filter_label`；录入补 `ui.widget` | `lifecycle_stage` 补 `meaning` + `filterable` + `filter_type: enum`；原因码补 `ui.widget: select` |
| 状态枚举 | `enum_values` 内联作静态回退 + `value_help` 指向平台字典作动态真源；字典 seed 走 `migrate_enums.py` | 七态（P2 起）按双轨声明；不新增 `models_enums` Python 枚举（避免三处声明） |
| 状态迁移 | 顶层 `transitions` 为运行时真源（`load_transitions`），`rules`（`type: state_transition`）为派生产物，`platform_check` 校验两者一致 | 七条既有迁移 + 本次新增边在 `transitions` 与 `rules` 同步声明 |
| 动作声明 | 简单迁移由 `rules` 派生按钮；复杂动作需 `actions` + `action_runtime`（`action_ref/service/method/arg_map/success_message`） | `qualify/suspend/resume/exit/blacklist/reapply` 走 `action_runtime`（含前置校验与 `status` 投影）；`approve_registration` 可纯迁移 |
| 权限码 | `{object}:{verb}`（现有 `vendor_account:create`、`crm_opportunity:reopen`） | 阶段动作统一 `party_relation:{verb}`；准入单 `supplier_onboarding:{submit|approve|reject}`（修正 §6.3） |
| 关系与外键 | `relations` 声明 `target/source_field/target_field/cardinality`，物理 FK 由生成器落到 `generated_schema.sql` | `supplier_certificate.party_relation_id → party_relations`；`purchase_contracts.supplier_account_id` 补 FK |
| 删除策略 | 主数据 `deletion_policy: restrict`，`restrict_on` 逐表声明 `table/foreign_key/message` | `vendor_account` 补齐 12 张表；新对象按引用方声明 |
| 审计 | 主数据挂 `aspects: [audit_aspect]` | `vendor_account` 已有；`supplier_certificate` / `supplier_blacklist` 挂同一 aspect |
| 派生值 | 派生值走视图/查询，不建存储列 | `v_vendor_account_lifecycle` 提供阶段与资质状态，不落列 |
| 日期窗口派生 | 平台计算字段仅支持 count / 聚合类，无日期表达式（`computed_field_query.py`）；`semantics.formula` 为预留扩展点 | site `effective_status` 走视图 `v_vendor_site_effective`，不声明 `computed: true`（§4.6.7） |
| 单据编号 | 单据用 `number_range` 生成编号 | `supplier_onboarding` 用独立 `number_range` |
| 单据副作用 | 过账/冲回用 `doc_effect`（参照 `grir_accrual_run` 原语不落表） | 准入单不产生账务，无需 `doc_effect` |
| 菜单 | 不自动挂菜单（`skip_auto_menu: true` / 动作不自动挂菜单） | 阶段按钮随 `rules` 生成，不自动挂独立菜单 |
| 视图配置 | 列表列/动作在 `ui_view_config` 声明，缺列不会自动回退 | `lifecycle_stage` 补列表列与筛选 |

**落地清单**：

| 对象 | schema 文件 | 关键声明 |
|---|---|---|
| `party_relation` | `party_relation.yaml`（改） | 字段（含临时期）+ `enum_values`/`value_help`（七态）+ 9 条 `rules` + `action_runtime` + 索引 `(role, lifecycle_stage)`、`(lifecycle_stage, temporary_valid_to)` |
| `vendor_account` | `vendor_account.yaml`（改） | `deletion_policy.restrict_on` 补齐；不加阶段/状态列 |
| `supplier_qualification_type` | 新建 | `configuration` + `semantics.category: business_config` |
| `supplier_certificate`（表 `supplier_qualifications`） | 新建 | `master_data` + `core_entity` + `audit_aspect` + `attachment` 引用 + `deletion_policy`（旧 `supplier_qualification` 结论投影保留，写方 = `SupplierQualificationService`） |
| `supplier_blacklist` | 新建（建议 `party_blocklist`） | `master_data` + `core_entity`，`party_id` 引用 |
| `supplier_onboarding` | 新建 | `transactional` + `business_document` + `number_range` + `actions`/`action_runtime` |
| `supplier_assessment*` | P2 新建 | `transactional` + `business_document` |

> **修正项**：§6.3 原权限码 `supplier:lifecycle:*` 与平台 `{object}:{verb}` 约定不符，已统一为 `party_relation:*`；`registered→prospective` 的常规触发权限保留在准入单 `supplier_onboarding:approve`。

---

## 4. 数据模型变更

### 4.1 `party_relation` 扩展

在 [party_relation.yaml](../../../meta/schemas/party_relation.yaml) 增加字段（全部可空，避免迁移阻塞）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `lifecycle_stage` | string / enum | 七态（P2 起）；仅 `role='vendor'` 有值，customer 为 `NULL` |
| `temporary_valid_from` | date | 临时授权起始日（含当日）；仅 `stage='temporary'` 有效 |
| `temporary_valid_to` | date | 临时授权截止日（含当日）；`temporary` 必填，不允许长期临时 |
| `lifecycle_changed_at` | datetime | 最近一次阶段变更时间 |
| `lifecycle_changed_by` | text | 操作人 |
| `lifecycle_reason` | text | 变更原因（暂停/黑名单/退出必填） |
| `lifecycle_reason_code` | string | 原因码，供报表与规则复用 |

同步修改：

- `transitions` 为运行时唯一真源，`rules` 由 `transitions` 派生。为 `lifecycle_stage` 声明：`approve_registration` / `qualify` / `grant_temporary` / `renew_temporary`（`temporary` 自环）/ `revoke_temporary` / `resume` / `resume_temporary` / `resume_expired` / `suspend` / `blacklist` / `exit` / `reapply`；`expire_temporary_relations` 不单独建边，日任务复用 `revoke_temporary`。`renew_temporary` 虽为同态动作，仍按自环声明，保证 `rules` 可派生、按钮链完整；现有 `activate/deactivate` 继续作用于 `status`（仅 customer 或过渡期）。
- `rules` 增加对应 `state_transition` 声明与 `ui_hints`，动作权限码见 §6.3。
- 新增索引 `(role, lifecycle_stage)` 便于准入与闸门查询；新增 `(lifecycle_stage, temporary_valid_to)` 供到期任务扫描。
- 校验：`role='customer'` 时 `lifecycle_stage` 必须为空；`role='vendor'` 时禁止通用 CRUD 写入（只允许动作）；`stage='temporary'` 必须同时具备合法临时期，离开 `temporary` 时清空。

### 4.2 `vendor_account` 扩展

- 不新增 `status`（避免与关系层双真源）。
- 不新增任何阶段/资质相关存储列；列表与详情所需阶段、资质状态由视图 `v_vendor_account_lifecycle` 派生（见 §3.5）。
- 补齐 `deletion_policy.restrict_on`（当前为空，见 [vendor_account.yaml](../../../meta/schemas/vendor_account.yaml) L71–76），至少包含：

```yaml
deletion_policy:
  mode: restrict
  restrict_on:
    - table: purchase_orders
      foreign_key: supplier_account_id
    - table: purchase_contracts
      foreign_key: supplier_account_id
    - table: vendor_invoices
      foreign_key: supplier_account_id
    - table: supplier_negotiation_suppliers
      foreign_key: vendor_account_id
    - table: consignment_settlements
      foreign_key: supplier_account_id
    - table: consignment_consumptions
      foreign_key: supplier_account_id
    - table: purchase_receipt_deliveries
      foreign_key: supplier_account_id
    - table: receipts
      foreign_key: supplier_account_id
    - table: sourcing_rule_lines
      foreign_key: supplier_account_id
    - table: supplier_responses
      foreign_key: supplier_account_id
    - table: employees
      foreign_key: supplier_account_id
    - table: equipments
      foreign_key: supplier_account_id
```

- 同名注释需修正：`vendor_account` 绝非「零引用方」。

### 4.3 外键补齐

- `purchase_contracts.supplier_account_id` 增加外键 → `vendor_accounts(id)`，与 PO/发票/寻源对齐（当前仅列无 FK，见 [generated_schema.sql](../../../meta/schemas/generated_schema.sql) L4805 vs L4961/L7013/L7972）。
- 该变更走 schema 生成器，需回归 `generated_schema.sql` 与迁移脚本，避免手改 DDL。

### 4.4 P1 新增对象

#### 4.4.1 `supplier_qualification_type`（配置）

| 字段 | 类型 | 说明 |
|---|---|---|
| `code` / `name` | text | 资质类型（营业执照、开户许可、行业认证…） |
| `is_required_for_qualify` | bool | 是否为准入强制项 |
| `validity_months` | int | 默认有效期（可空=长期） |
| `reminder_days` | int | 到期预警提前天数 |
| `is_attachment_required` | bool | 是否必须上传附件 |
| `status` | enum | active/inactive |

#### 4.4.2 `supplier_certificate`（资质证书主数据，表 `supplier_qualifications`）

> 命名说明（2026-12-29）：本对象实现名为 `supplier_certificate` / 表 `supplier_qualifications`（复数），
> 承载证书事实（证书号、资质类型、有效期、附件、状态）；原 v450 已存在同名旧对象 `supplier_qualification`（单数）
> 为**资格结论投影**（decision + scope + 有效期，`read_only`），其唯一生产写方为 `SupplierQualificationService`
> （见 `docs/specs/spec-supplier-crm-app-ssot-2026-12-29.md` B1）。下文字段为证书事实字段。

| 字段 | 类型 | 说明 |
|---|---|---|
| `party_relation_id` | text | 挂法人关系（与档案同粒度） |
| `qualification_type_id` | text | 资质类型 |
| `cert_no` | text | 证书编号 |
| `valid_from` / `valid_to` | date | 有效期 |
| `attachment_id` | text | 复用平台 `attachment` 对象 |
| `status` | enum | valid / expiring / expired |
| `verified_by` / `verified_at` | text / datetime | 审核留痕 |

#### 4.4.3 `supplier_blacklist`（主数据，party 级）

| 字段 | 类型 | 说明 |
|---|---|---|
| `party_id` | text | **party 级**，不是关系级 |
| `scope` | enum | group / legal_entity |
| `le_org_id` | text | `scope=legal_entity` 时必填 |
| `reason_code` / `reason` | text | 原因 |
| `effective_from` / `effective_to` | date | 生效期；`effective_to` 为空=永久 |
| `status` | enum | active / released / expired |
| `released_by` / `released_at` / `release_reason` | text | 解除留痕 |

#### 4.4.4 `supplier_onboarding`（准入单，P1）

| 字段 | 类型 | 说明 |
|---|---|---|
| `party_relation_id` | text | 目标关系 |
| `onboarding_type` | enum | initial / requalify / readmit |
| `status` | enum | draft / submitted / approved / rejected |
| `submitted_by` / `submitted_at` | text / datetime | 提交留痕 |
| `approved_by` / `approved_at` | text / datetime | 审批留痕 |
| `checklist_json` | text | 资质核对快照（只读证据，不作真源） |

> 准入单审批通过 → 调 `qualify` 动作；审批驳回 → 保持 `prospective` 或回 `registered`（由配置决定，见 Q1）。

### 4.5 P2 新增对象

- `supplier_assessment_template` / `supplier_assessment`：绩效评估模板与评分单，结果可驱动 `suspended` 或降级建议。
- `vendor_site`：site 薄绑定档案与生效期，模型与规则见 §4.6（P2-04）。
- 分级：优先复用现有 `party_group` 或新增 `supplier_segment`，待 Q7 定。

### 4.6 供应商 site 档案与生效期（FR-P2-04 细化）

#### 4.6.1 结论：薄绑定，不建第二套 site 主数据

- site 的身份、编码、地址继续由 `locations(location_type='supplier_site')` 承载：已有 `party_id`（归属供应商）、`address_id`、`calendar_id`，编码规则 `VS-<供应商编码>-<两位序号>`，`location.code` 全局唯一（委外 spec SS18）。
- 新增对象 `vendor_site` 只承载「关系 × 地点」的档案属性与生效期，即 1 行绑定 = `party_relation_id + location_id`。方案对比：
  - A（新建完整 `vendor_site` 主数据）：与 `locations.supplier_site` 双真源，地址/编码重复，否决。
  - B（在 `vendor_account` 内嵌 site 行）：档案表承载集合，破坏 1:1，且 site 粒度与法人档案粒度不同，否决。
  - C（身份复用 + 薄绑定）：本方案，site 不复制身份字段，只补充关系级属性与生效期。

#### 4.6.2 模型（`vendor_sites`）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 技术主键 |
| `party_relation_id` | integer | 是 | 挂 `party_relation(role='vendor')`，与 `vendor_account` 同粒度（含 `le_org_id`） |
| `location_id` | integer | 是 | 指向 `locations`；服务层校验 `location_type='supplier_site'` 且 `locations.party_id` = 该关系对手 party |
| `site_type` | string(40) | 否 | `factory / warehouse / office / receiving`（用途分类，枚举走平台字典） |
| `valid_from` | date | 是 | 生效起始日（含当日） |
| `valid_to` | date | 否 | 生效截止日（含当日）；空 = 长期 |
| `status` | string | 是 | `active / inactive`，默认 `active`。**手工启停瞬时生效**，到期不改此列 |
| `contact_name` | string(100) | 否 | site 级联系人 |
| `contact_phone` | string(50) | 否 | site 级联系电话 |
| `contact_email` | string(200) | 否 | site 级联系邮箱 |

**明确不建**：

- 不建 `code`：统一用 `locations.code`，避免同一 site 两个编码。
- 不建 `address_id`：统一用 `locations.address_id`。
- 不建 `is_default`：默认 site 的唯一真源是 `vendor_account.default_outsourcing_location_id`（既有 SS13）。
- 不建 `is_po_allowed` / `is_receipt_allowed`：一期无消费者；确需按用途收窄时随 Q15 的 `site_type` 扩展，不再加平行布尔。

#### 4.6.3 规则

1. 唯一键 `(party_relation_id, location_id)`；同一 location 可被同一 party 的不同法人关系各绑一行（法人独立档案），但不得跨 party 绑定。
2. `effective_status` 为**读时派生**，不落列：`status='inactive'` → `inactive`；`today < valid_from` → `scheduled`；`today > valid_to` → `expired`；否则 `active`。
3. `valid_from > valid_to` 在服务层拒绝；一期同一绑定只允许单区间（多版本见 Q14）。
4. site 启停或到期**不回写** `party_relation.lifecycle_stage` / `status`；关系是否可用仍以关系层为唯一准绳。
5. 下游只卡新承诺：新建 PO / 合同 / 收货选择 site 时要求 `effective_status='active'` 且关系阶段合格；既有单据快照不回改。灰度复用 `supplier.lifecycle.enforcement`。
6. 黑名单为 party 级、资质为 relation 级，二者均**不下沉** site。
7. 默认 site 只由 `vendor_account.default_outsourcing_location_id` 维护；解析时校验该 location 存在对应 `vendor_site` 且 `effective_status='active'`。
8. `deletion_policy.mode: restrict`：接入 site 字段的 PO / 合同 / 收货 / 交货单逐表声明 `restrict_on`。

#### 4.6.4 验收标准

| ID | 验收 |
|---|---|
| AC1 | 同一 `(party_relation_id, location_id)` 重复创建被拒（DB 唯一索引 + 服务前置校验） |
| AC2 | `effective_status` 四态在边界日（昨天 / 今天 / 明天、`valid_to` 当日）判定正确；`status='inactive'` 恒为 `inactive` |
| AC3 | `effective_status != 'active'` 时新建 PO / 合同 / 收货被拒；`enforcement=warn` 时放行并记录告警 |
| AC4 | `location_type != 'supplier_site'` 或 `locations.party_id` 与关系对手不一致时拒绝写入 |
| AC5 | 全仓不存在 `vendor_site.is_default`；默认 site 行为与现状（`vendor_account` 字段）一致 |
| AC6 | 未回填时现有供应商流程不受影响；回填脚本按「relation × 默认地点」生成 1 行且可重复执行 |

#### 4.6.5 实施拆分

1. schema：新增 `meta/schemas/vendor_site.yaml`（字段、enum、`value_help`、`rules`、`deletion_policy`、`audit_aspect`），生成表。
2. service：`vendor_site_service`（绑定校验、`effective_status` 视图/查询、默认 site 解析复用 `vendor_account` 字段）。
3. 消费点：PO / 合同 / 收货的 site 选择与闸门（共用 `SupplierGateService`）。
4. 回填：由 `vendor_account.default_outsourcing_location_id` 生成首行 `vendor_site`，幂等。
5. UI：列表 / 表单 / 详情 + `activate` / `deactivate` 动作。
6. 文档：修订 `vendor_account.yaml` L39–41 的「不建 site / 不建生效期」裁定，与本小节对齐。

#### 4.6.6 单一事实源（SSOT）审视

| 语义 | 唯一真源 | 本设计处置 | 结论 |
|---|---|---|---|
| site 身份 / 编码 / 地址 | `locations(location_type='supplier_site')` | `vendor_site` 仅存 `location_id`，不复制 `code` / `address_id` | 通过 |
| site 档案属性与生效期 | `vendor_site` | 一行绑定一处有效，无第二承载 | 通过 |
| 默认 site | `vendor_account.default_outsourcing_location_id` | 删除原拟的 `vendor_site.is_default` | 修正后通过 |
| site 启停 | `vendor_site.status`（手工真源） | `effective_status` 仅派生，不落列 | 通过 |
| 关系生命周期 | `party_relation.lifecycle_stage` | site 不写回关系 | 通过 |
| 黑名单 / 资质 | `supplier_blacklist`（party）/ `supplier_certificate`（relation，表 `supplier_qualifications`） | 不下沉 site | 通过 |
| 单据上的 site 引用 | 单据快照字段（新建时固化） | 不回放、不以快照反推绑定 | 通过 |

**残差风险**：`locations.party_id` 是 party 级，`vendor_site.party_relation_id` 是法人级，二者可能因数据维护不一致而错配；由服务层绑定校验（AC4）单点兜底，不在 `locations` 上加关系级字段。

#### 4.6.7 元数据模型驱动审视

**平台取证**：

- 计算字段的 schema 声明为 `storage: virtual` + `computed: true` + `computation.type`，支持矩阵只有 `count_relations / count_children / sum_field / avg_field / max_field / min_field`（`meta/core/computed_field_query.py`，未知类型抛 `ComputationNotSupportedError`）。
- 行级 `computed_fields`（`meta/core/computed_fields.py`）只做明细聚合，不含日期窗口表达式。
- 查询侧 `semantics.formula` 提供器为预留扩展点（`meta/core/query_field_providers.py` 注释自述「简化实现，留作扩展点」），不可作生产派生。
- 状态迁移与动作已由 YAML 驱动：`rules(type: state_transition)` + `transitions` + `action_runtime` 在 `party_relation.yaml` 等对象中为既有范式。

**逐项核对**：

| 能力 | 平台现状 | 本设计处置 | 结论 |
|---|---|---|---|
| 字段 / 枚举 / 必填 / 长度 | YAML 声明 | 全字段落在 `vendor_site.yaml`；`site_type` / `status` 用枚举 + `value_help`，seed 注册 `migrate_enums.py` | 符合 |
| 启停动作与权限 | `rules` + `action_runtime` | `activate` / `deactivate` 用状态迁移声明，权限码 `vendor_site:activate|deactivate` | 符合 |
| 删除约束 / 审计 | `deletion_policy` / `audit_aspect` | 逐表 `restrict_on` + 审计切面 | 符合 |
| UI 列表 / 表单 / 详情 | `ui_view_config` | 由 schema 字段 `ui` 声明驱动，不写死前端 | 符合 |
| 生效期派生 | 无日期窗口计算类型 | `effective_status` 走视图 `v_vendor_site_effective`，YAML 只声明只读虚拟展示，不写 `computed: true` | 部分符合（登记 Q13） |
| 按 `effective_status` 筛选 | 计算字段仅支持聚合类 | 视图列 + 查询层扩展；P2 初期可仅详情展示 | 需扩展（Q13） |

**不符合项与修正建议**：

1. `effective_status` **不得**声明为 `computed: true` + `computation`：平台无日期窗口类型，注册时会触发校验失败（422 / `ComputationNotSupportedError`）；改用视图 `v_vendor_site_effective`，服务单点读取。
2. 不新增 `is_default`、`is_po_allowed`、`is_receipt_allowed` 等未接线字段（「无消费者的字段是负债」，同 `vendor_account` 既有裁定）。
3. `status` 用枚举而非布尔：布尔会触发 LINT-6（`is_` 前缀）且无法直接由 `rules` 状态迁移驱动。
4. 平台后续若支持 formula 表达式，再将视图列迁移为 `storage: virtual + computation.formula`，本期不预埋（Q13）。

### 4.7 临时供应商与有效期（FR-P2-03 细化）

#### 4.7.1 结论：新增第七态 `temporary`，有效期落在关系行

对标结论：金蝶等产品把「临时」作为与「潜在 / 合格」并列的供应商状态（研究 §5.1），临时状态可采购、入库、退货、应付，到期自动回潜在。本平台沿用该语义，新增第七态 `temporary`，把「有效期」作为关系行的两个日期字段，不新建对象、不加布尔标记。

| 方案 | 做法 | 结论 |
|---|---|---|
| A. 第七态（推荐） | `lifecycle_stage='temporary'` + `temporary_valid_from/to` | 阶段仍是可用性唯一真源；到期是显式迁移；闸门矩阵可枚举；与对标一致 |
| B. `qualified` + 临时标记 | 阶段保持 `qualified`，另存 `is_temporary` + 日期，到期任务降级 | 合格与临时混淆；合同/授标闸门需再读标记形成双判定；若后续转正式合格，到期任务可能误降级，还要记录「合格来源」 |
| C. 独立授权对象、阶段不变 | 新建 `supplier_temporary_authorization`，阶段仍 `prospective` | 阶段与交易资格分叉（显示潜在但可交易），违反 §3.5「阶段是可用性唯一真源」；若回写 `status` 又破坏投影规则 |

代价：六态扩七态，需同步更新枚举、投影、闸门矩阵与 P0/P1 既有测试（影响清单见 §4.7.8）。

#### 4.7.2 模型

`party_relation` 新增两个可空日期列（不新建表）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `temporary_valid_from` | date | 仅 `stage='temporary'` | 临时授权起始日（含当日），`grant_temporary` 默认当日 |
| `temporary_valid_to` | date | 仅 `stage='temporary'` | 临时授权截止日（含当日）；**必填，不允许长期临时** |

- 原因复用 `lifecycle_reason` / `lifecycle_reason_code`；操作人/时间复用 `lifecycle_changed_*`；历史由 `audit_aspect` 留痕。
- 不新增 `is_temporary` 布尔、`temporary_status` 存储列、`supplier_temporary_*` 表、剩余天数存储列。
- 离开 `temporary`（`qualify` / `revoke` / `expire` / `blacklist` / `exit`）必须清空两个日期；`suspend` 保留日期，用于 `resume` 判定。

#### 4.7.3 状态机增量

```mermaid
stateDiagram-v2
    prospective --> temporary: grant_temporary
    temporary --> qualified: qualify
    temporary --> prospective: revoke_temporary（撤销/到期共用边）
    temporary --> suspended: suspend
    suspended --> temporary: resume（未到期）
    suspended --> prospective: resume（已到期）
    temporary --> blacklisted: blacklist
    temporary --> exited: exit
```

- `grant_temporary` 只允许从 `prospective` 出发；`qualified` 不能再降为临时，`registered / suspended / blacklisted / exited` 不可直接授权。
- `renew_temporary` 是 `temporary → temporary` 的同态动作，只改 `temporary_valid_to`（必须大于原值且 ≥ 当日）。平台允许自环边，故仍按 `transitions` 声明自环（`extra_fields` 带日期），以保证 `rules` 可派生、UI 按钮不缺链；服务在动作入口做日期比较校验。
- `expire_temporary_relations` 由日任务调用服务执行，复用 `revoke_temporary` 边，不暴露页面按钮。
- `resume` 目标按临时期判定：有 `temporary_valid_to` 且未到期 → `temporary`；已到期 → `prospective`；无临时期 → `qualified`。目标动态无法用 YAML `applies_when` 表达（平台仅允许 `business_document` 且只支持等值/集合条件，不支持日期比较），故声明三条边 `resume`（`suspended→qualified`）、`resume_temporary`（`suspended→temporary`）、`resume_expired`（`suspended→prospective`）；后两条 `ui_hints.hidden: true`，由服务按日期选择，页面只保留一个「恢复」按钮。

#### 4.7.4 规则

1. **必须有到期日**：`temporary` 不允许空 `temporary_valid_to`；需要长期交易应走 `qualify`。
2. **日期合法**：`valid_from ≤ valid_to`，且 `grant` 时 `valid_to ≥ 当日`；`renew` 后 `valid_to` 必须大于原值。
3. **阶段投影**：`temporary` 与 `qualified` 一样投影 `status='active'`；由阶段动作服务单点写入（§3.5）。
4. **闸门防滞后**：即使日任务尚未把过期临时关系转回 `prospective`，`SupplierGateService` 读到 `stage='temporary'` 且 `today > temporary_valid_to` 时必须按 `prospective` 处理新承诺，并返回 `SUPPLIER_TEMPORARY_EXPIRED`。
5. **到期不回合格**：到期只回 `prospective`；不得因到期自动 `qualify`。
6. **在途不受阻**：到期不阻断在途收货 / 发票 / 付款 / 寄售结算；只阻断新承诺（PO、合同、授标转合同）。
7. **临时不签合同**：默认禁止临时供应商新建采购合同与授标转合同（Q16 可调整）；PO 与结算类允许。
8. **到期任务幂等**：按 `stage='temporary' AND today > temporary_valid_to` 扫描，逐条 CAS 迁移；重复执行不报错、不重复写阶段。
9. **到期提醒**：日任务附带 `expiring` 清单（`temporary_valid_to - today ≤ N`），`N` 读 `supplier.temporary.expiry_warn_days`，默认 7；只返回清单，不内建通知通道。
10. **黑名单/退出清空临时期**：`blacklist` / `exit` 从 `temporary` 出发时清空日期，黑名单到期仍按既有规则转 `exited`，不回 `temporary`。

#### 4.7.5 闸门矩阵增量

| 业务动作 | `temporary` |
|---|---|
| 寻源邀请 / 投标 | 允许 |
| 采购订单（新承诺） | 允许（有效期内） |
| 采购合同（新承诺） | 拒绝（`SUPPLIER_TEMPORARY_CONTRACT_FORBIDDEN`，Q16） |
| 寻源授标转合同 | 拒绝（同上） |
| 收货 / 入库 | 允许 |
| 供应商发票 | 允许 |
| 付款 | 允许 |
| 寄售结算 / 消耗 | 允许 |

> 取舍：临时授权是「限时交易」，不是「限时合格」；合同与授标转合同会产生产期外的长期承诺，默认不放行。若业务确需临时签合同，按 Q16 以配置或审批放行，不改阶段语义。

#### 4.7.6 验收标准

| # | 场景 | 期望 |
|---|---|---|
| AC-1 | 潜在供应商 `grant_temporary`，有效期合法 | 阶段 `temporary`、`status=active`；可建 PO / 收货 / 发票 / 付款 |
| AC-2 | `grant_temporary` 缺 `valid_to` 或日期倒置 | 拒绝，`SUPPLIER_TEMPORARY_VALIDITY_INVALID` |
| AC-3 | 临时供应商新建采购合同 / 授标转合同 | 拒绝，`SUPPLIER_TEMPORARY_CONTRACT_FORBIDDEN` |
| AC-4 | 有效期末日（`today = valid_to`）建 PO | 允许（截止日含当日） |
| AC-5 | 有效期末日次日、日任务未跑时建 PO | 拒绝，`SUPPLIER_TEMPORARY_EXPIRED` |
| AC-6 | 日任务处理后 | 阶段 `prospective`、临时期清空；在途收货 / 付款继续 |
| AC-7 | 临时关系 `suspend` 后未到期 `resume` | 回 `temporary`；已到期 `resume` 回 `prospective` |
| AC-8 | 临时关系 `revoke_temporary` | 回 `prospective`、日期清空、原因留痕 |
| AC-9 | `renew_temporary` 延长有效期 | 阶段不变，新 `valid_to` 生效并留痕 |
| AC-10 | 尝试把临时关系直接改为 `qualified` 或直改日期 | 拒绝，走动作；直改返回 `SUPPLIER_LIFECYCLE_WRITE_FORBIDDEN` |
| AC-11 | 临时到期 | 只回 `prospective`，不得自动变 `qualified` |
| AC-12 | 非 `prospective` 发起 `grant_temporary` | 拒绝，`SUPPLIER_LIFECYCLE_TRANSITION_INVALID` |

#### 4.7.7 实施拆分

1. **枚举与状态机**：`party_relation.yaml` 的 `lifecycle_stage` 增 `temporary` + `value_help`；`migrate_enums.py` 追加 `temporary`。不新增 `models_enums` Python 枚举（当前 `lifecycle_stage` 以字符串常量在服务中使用；再加 Python 枚举会形成 YAML / 字典 / 代码三处声明，违背 §4.7.8）。补 `grant_temporary` / `renew_temporary`（自环）/ `revoke_temporary` / 三条 `resume` 变体的 `transitions`，再由其派生 `rules`；到期复用 `revoke_temporary` 不另建边；并在 `_transition_actions.yaml` 登记新动词。
2. **字段与动作**：`party_relation.yaml` 增 `temporary_valid_from/to`；`action_runtime` 增 `grant_temporary` / `renew_temporary` / `revoke_temporary`；索引补 `(lifecycle_stage, temporary_valid_to)`。
3. **服务**：`SupplierLifecycleService` 增 `grant_temporary` / `renew_temporary` / `revoke_temporary` / `expire_temporary_relations` / `expiring_temporary_relations`；投影规则改为 `qualified/temporary→active`；`resume` 按临时期选择三条声明边之一；离开 `temporary` 的迁移统一清空日期（`suspend` 除外）。
4. **到期任务**：在 `meta/jobs/supplier_lifecycle_jobs.py` 增 `run_temporary_expiry(now=None, data_source=None)`（与 P1 黑名单/资质到期作业同签名），注册运维调度器；幂等 + CAS。
5. **闸门**：`SupplierGateService` 阶段矩阵加 `temporary`；新承诺前校验 `today ≤ temporary_valid_to`；新增错误码（§6.5）。
6. **迁移**：新增 `v469__party_relation_temporary_validity.py`（两个可空列 + 索引），枚举 seed 走 `migrate_enums.py`；无存量回填。
7. **UI**：供应商关系详情展示阶段、临时期、剩余天数（查询派生，不落列）；按阶段显示 `授权临时 / 续期 / 撤销` 按钮并绑权限码；列表筛选支持 `temporary`；不新增独立菜单。
8. **测试**：服务（grant/renew/revoke/expire/resume 分支）、任务（到期、提醒、幂等）、闸门（PO 放行 / 合同拒绝 / 过期防滞后）、schema 守卫（直改拒绝）、P0/P1 六态用例更新为七态。
9. **文档**：本节、§3 状态机/矩阵/SSOT/元数据审视、§6 闸门与权限、§7 下游矩阵、§10 验收同步；P0/P1 交付说明标注「六态，P2 扩为七态」。

#### 4.7.8 单一事实源（SSOT）审视

| 语义 | 唯一真源 | 禁止的重复声明 | 残差风险 / 处置 |
|---|---|---|---|
| 是否临时 | `party_relation.lifecycle_stage='temporary'` | `is_temporary` 布尔；`vendor_account.temporary`；下游单据阶段列 | 无 |
| 临时有效期 | `party_relation.temporary_valid_from/to` | 独立授权表；下游单据存过期日；`temporary_status` 存储列 | 续期覆盖旧值，历史只在审计；频繁续期再评估 Q18 |
| 到期事实 | `stage` + `valid_to` 派生；日任务只收敛数据 | 另建「到期记录」作为第二真源 | 任务滞后由闸门日期校验兜底（§4.7.4-4） |
| 阶段 → 可用性 | `status` 单点投影（`qualified/temporary→active`） | 各业务自行判断 `lifecycle_stage` | §3.5 投影规则随本改动更新 |
| 交易边界 | `SupplierGateService` | 各单据服务复制阶段/日期判断 | 合同边界默认值见 Q16 |
| 临时原因 | `lifecycle_reason` / `lifecycle_reason_code`（`temporary_expired` / `temporary_revoked`） | 独立原因枚举表 | 报表按原因码聚合 |
| 阶段历史 | `audit_aspect` + `lifecycle_changed_*` | 另建并行阶段历史表 | 续期历史依赖审计；Q18 |

**判定**：`temporary` 不是「合格 + 标记」的派生值，而是与 `qualified` 并列的阶段事实；临时期只在 `temporary` 阶段有语义，其他阶段必须为空。阶段与临时期同表同行，避免跨表双写。

#### 4.7.9 元数据模型驱动审视

| 能力 | 平台现状 | 本设计处置 | 结论 |
|---|---|---|---|
| 枚举与字典 | `enum_values` + `value_help` + `migrate_enums.py` | 七态枚举双轨声明；`temporary` seed 注册 | 符合 |
| 状态迁移 | `transitions` 为运行时真源（`rules` 派生） | `grant_temporary` / `revoke_temporary` / `renew_temporary`（自环）/ 三条 `resume` 变体均声明在 `transitions`；到期作业复用 `revoke_temporary`，不新增边 | 符合（续期不伪造语义；`resume` 动态目标用三条声明边表达） |
| 字段与必填 | YAML 字段声明 | 两个日期字段可空；`stage='temporary'` 时的条件必填由服务守卫校验 | 部分符合（平台无条件必填） |
| 日期窗口 | 无窗口计算类型 | 到期判定与剩余天数由服务/查询派生，不写 `computed: true` | 部分符合（同 §4.6 Q13） |
| 权限 | `{object}:{verb}` | `party_relation:grant_temporary|renew_temporary|revoke_temporary` | 符合 |
| UI | `ui_view_config` / `ui_hints` | 关系详情 + 阶段按钮；列表筛选；不挂独立菜单 | 符合 |
| 索引 | `indexes` 声明 | `(role, lifecycle_stage)` + `(lifecycle_stage, temporary_valid_to)` | 符合 |
| 审计 | `audit_aspect` | 阶段与日期变更留痕；续期历史由审计承载 | 符合 |
| 删除约束 | `deletion_policy` | 不新建对象，无需新增 | 不适用 |

**不符合项与修正**：

1. 平台 `transition_engine` 允许自环边：`renew_temporary` 声明 `temporary→temporary`，`extra_fields` 更新到期日，服务入口做“新值 > 原值且 ≥ 当日”校验；`revoke_temporary` 与到期共用同一 `temporary→prospective` 边（到期任务以 `reason_code='temporary_expired'` 调用），避免同边多动作。
2. 条件必填（仅 `stage='temporary'` 要求日期）不能用 YAML 表达：由 `SupplierLifecycleService.grant_temporary` 在动作入口校验，并由 `SupplierLifecycleGuardInterceptor` 把 `temporary_valid_from/to` 纳入保护字段（直写一律拒绝）。
3. 剩余天数与「即将到期」不得落存储列，统一由查询/任务派生，避免与日期双真源。
4. 新增 `temporary` 会改变 P0/P1 已交付的六态断言与闸门矩阵，属显式破坏性扩展；P2 实施时须一次性更新枚举、服务、闸门与测试，不做兼容分支。

---

## 5. 功能需求

### 5.1 P0（先堵漏，最小可用）

| ID | 需求 | 验收 |
|---|---|---|
| FR-P0-01 | `party_relation` 新增 `lifecycle_stage` 及审计字段，vendor 才能赋值 | customer 写入 `lifecycle_stage` 被拒 |
| FR-P0-02 | `SupplierLifecycleGuardInterceptor` 拦截 vendor 的 `lifecycle_stage` / `status` 直改，只允许动作 | 通用 CRUD 改 stage/status 返回明确错误码 |
| FR-P0-03 | 阶段迁移成功后按派生规则同步 `status` | `qualify` 后 `status=active`；`suspend` 后 `status=inactive` |
| FR-P0-04 | 采购订单在 `submitted/confirmed` 校验供应商为 `qualified` 且与 `org_id` 法人匹配 | `suspended/blacklisted/exited/prospective/registered` 提交被拒 |
| FR-P0-05 | 采购合同在提交/激活时校验供应商阶段（当前完全缺失） | 非合格供应商合同无法激活 |
| FR-P0-06 | 寻源授标转合同前校验阶段 | 非合格供应商无法授标转合同 |
| FR-P0-07 | `vendor_account` 创建/更新校验 `relation_id` 必须为 `role='vendor'` 且非 `inactive` | 挂错关系返回 `VENDOR_ACCOUNT_RELATION_INVALID` |
| FR-P0-08 | 停用关系前置校验：存在未关闭承诺类单据时拒绝 `deactivate`/`suspend` | 有未关闭 PO/合同时返回 `SUPPLIER_HAS_OPEN_COMMITMENTS` |
| FR-P0-09 | 补齐 `vendor_account.deletion_policy.restrict_on` | 有引用时删除被拒 |
| FR-P0-10 | 补 `purchase_contracts.supplier_account_id` 外键 | 非法档案 id 写入失败 |
| FR-P0-11 | 提供 `supplier.lifecycle.enforcement = warn / enforce` 开关 | `warn` 只告警不阻断，`enforce` 阻断 |

### 5.2 P1（准入与全生命周期）

| ID | 需求 | 验收 |
|---|---|---|
| FR-P1-01 | 准入单 `supplier_onboarding`：提交 → 审批 → 驱动 `registered→prospective→qualified` | 审批通过后阶段正确，且留痕 |
| FR-P1-02 | 资质类型与证书对象，准入时校验强制资质有效期 | 强制资质过期无法 `qualify` |
| FR-P1-03 | 资质到期预警与自动标记 `expiring/expired` | 到期前 N 天生成待办；过期后关系标记待复评 |
| FR-P1-04 | `suspend` / `resume` 动作 + 原因码 | 暂停后新承诺被拒、结算继续；恢复后新承诺恢复 |
| FR-P1-05 | `exit` 动作 + 前置校验（未结清承诺/发票） | 有未结清单据时拒绝退出或要求强制原因 |
| FR-P1-06 | party 级黑名单 `supplier_blacklist`，支持集团/法人范围 | 同 party 其他法人/档案同步受限 |
| FR-P1-07 | 黑名单到期自动 `released`，状态转 `exited`，不自动回 `qualified` | 到期后阶段为 `exited` |
| FR-P1-08 | 再准入 `exited → registered`，必须新建准入单 | 无准入单不能直接回 `qualified` |
| FR-P1-09 | 阶段变更审计与列表筛选（按阶段/黑名单） | 列表可按阶段筛选、可查变更历史 |

### 5.3 P2（增强）

| ID | 需求 |
|---|---|
| FR-P2-01 | 绩效评估模板与评分，结果可建议 `suspend`/降级 |
| FR-P2-02 | 供应商分级（战略/优选/合格/待淘汰）与品类分类 |
| FR-P2-03 | 临时供应商（第七态 `temporary` + 有效期，到期回退 `prospective`，详见 §4.7） |
| FR-P2-04 | site 级档案与生效期（薄绑定模型，详见 §4.6） |
| FR-P2-05 | 长期无交易自动降级策略（可配置） |
| FR-P2-06 | 外部风险雷达/征信接入 |

---

## 6. 守卫与闸门设计

### 6.1 三层防线

```
写前守卫（Interceptor） → 动作前置校验（Action Guard） → 下游硬闸（Gate Service）
```

| 层 | 载体 | 职责 |
|---|---|---|
| 写前守卫 | `SupplierLifecycleGuardInterceptor`（优先级约 46，接在 `PartyAccountGuardInterceptor` 之后） | 阻止 vendor 的 stage/status 直改；校验 customer 不得有 stage |
| 动作前置 | 各动作的 `guards` / 服务校验 | `qualify` 校验资质；`suspend/exit` 校验在途单据；`blacklist` 校验 party |
| 下游硬闸 | `SupplierGateService` | 承诺类单据提交/确认时统一查询阶段并拦截 |

### 6.2 `SupplierLifecycleGuardInterceptor`

- 作用对象：`party_relation`、`vendor_account`。
- 规则：
  1. `party_relation.role='customer'` 且写入 `lifecycle_stage` 非空 → 拒绝。
  2. `party_relation.role='vendor'` 且本次写入修改 `lifecycle_stage` 或 `status`，但无对应动作标记 → 拒绝。
  3. `vendor_account` 写入 `relation_id` 时校验目标关系为 `vendor` 且阶段非 `blacklisted/exited`（`inactive` 按 enforcement 模式处理）。
- 与既有拦截器顺序：`PartyRelationGuardInterceptor`(43) → `PartyAccountGuardInterceptor`(44) → 本拦截器(46)。禁止调整前两者优先级。

### 6.3 动作与权限码

| 动作 | 权限码 | 允许状态 |
|---|---|---|
| `approve_registration` | `party_relation:approve_registration`（常规由 `supplier_onboarding:approve` 触发） | registered |
| `grant_temporary` | `party_relation:grant_temporary` | prospective |
| `renew_temporary` | `party_relation:renew_temporary` | temporary |
| `revoke_temporary` | `party_relation:revoke_temporary` | temporary |
| `qualify` | `party_relation:qualify` | prospective / temporary |
| `suspend` | `party_relation:suspend` | qualified / temporary |
| `resume` | `party_relation:resume` | suspended |
| `blacklist` | `party_relation:blacklist` | registered/prospective/temporary/qualified/suspended |
| `exit` | `party_relation:exit` | registered/prospective/temporary/qualified/suspended/blacklisted |
| `reapply` | `party_relation:reapply` | exited |

### 6.4 `SupplierGateService`

```python
# 伪代码（实现期落在 meta/services/supplier_gate_service.py）
def check_can_commit(party_id, account_id, org_id, context) -> GateResult:
    # 1) 解析法人：org_id → resolve_legal_entity → le_org_id
    # 2) 查 party 级黑名单（active）→ deny
    # 3) 查该法人下 vendor 关系 lifecycle_stage
    # 4) qualified → allow；temporary → 有效期内 allow（PO/结算），合同类 deny，
    #    过期（today > temporary_valid_to）按 prospective 处理（防日任务滞后）
    # 5) suspended/blacklisted/exited/registered/prospective → deny（附原因码）
    # 6) enforcement=warn 时把 deny 降级为 warn
```

- 复用 `resolve_legal_entity`（[purchase_order_guard_service.py](../../../meta/services/purchase_order_guard_service.py) L234–246 已有实现）。
- 结果含 `reason_code`、`stage`、`blacklist_id`，便于前端提示。
- 禁止在本服务内写库；只读。

### 6.5 错误码

| 错误码 | 含义 |
|---|---|
| `SUPPLIER_NOT_QUALIFIED` | 供应商未达合格阶段 |
| `SUPPLIER_SUSPENDED` | 供应商已暂停 |
| `SUPPLIER_BLACKLISTED` | 供应商在黑名单 |
| `SUPPLIER_EXITED` | 供应商已退出 |
| `SUPPLIER_LIFECYCLE_TRANSITION_INVALID` | 非法阶段迁移 |
| `SUPPLIER_LIFECYCLE_WRITE_FORBIDDEN` | 绕过动作直改阶段/状态 |
| `SUPPLIER_TEMPORARY_VALIDITY_INVALID` | 临时授权有效期缺失或非法 |
| `SUPPLIER_TEMPORARY_EXPIRED` | 临时授权已过期（任务未收敛时由闸门兜底） |
| `SUPPLIER_TEMPORARY_CONTRACT_FORBIDDEN` | 临时阶段不允许新建合同/授标转合同 |
| `SUPPLIER_HAS_OPEN_COMMITMENTS` | 存在未关闭承诺类单据 |
| `SUPPLIER_QUALIFICATION_EXPIRED` | 强制资质过期 |
| `VENDOR_ACCOUNT_RELATION_INVALID` | 档案挂载关系非法 |
| `SUPPLIER_BLACKLIST_SCOPE_INVALID` | 黑名单范围参数非法 |

---

## 7. 下游硬闸矩阵

| 对象 | 校验时点 | registered | prospective | temporary | qualified | suspended | blacklisted | exited |
|---|---|---|---|---|---|---|---|---|
| `purchase_order` | submitted / confirmed（草稿仅告警） | 拒 | 拒 | 放（有效期内） | 放 | 拒 | 拒 | 拒 |
| `purchase_contract` | submit / activate | 拒 | 拒 | 拒（Q16） | 放 | 拒 | 拒 | 拒 |
| `supplier_negotiation_supplier` / 授标 | 邀请 / 授标转合同 | 拒 | 放（寻源） | 邀请放 / 授标转合同拒 | 放 | 放（可配置） | 拒 | 拒 |
| `receipt` / `purchase_receipt_delivery` | 创建 / 过账 | 拒 | 拒 | 放 | 放 | 放 | 在途放 | 在途放 |
| `vendor_invoice` | submitted / posted | 拒 | 拒 | 放 | 放 | 放 | 在途放（付款另控） | 在途放 |
| `consignment_settlement` / `consignment_consumption` | 创建 / 结算 | 拒 | 拒 | 放 | 放 | 放 | 在途放 | 在途放 |
| 付款 | 付款申请 | 拒 | 拒 | 放 | 放 | 放 | 人工审批（Q5） | 放 |

**硬闸规则**：

1. 只对「新承诺」拦截，不对「既有链路结算」拦截。
2. `warn` 模式下，所有拦截降级为告警并记录 `supplier_lifecycle_warn` 事件。
3. 拦截必须在服务层（守卫）实现，不得只靠前端。
4. 法人匹配：以单据 `org_id`/`purchase_org_id` 解析出的 `le_org_id` 匹配关系行，不允许「任一法人合格即放行」。
5. 临时阶段必须二次校验日期：`today <= temporary_valid_to`，否则按 `prospective` 拒绝；日任务只负责收敛数据，不作为闸门前置条件。

---

## 8. 停用 / 退出 / 黑名单前置校验

| 操作 | 前置校验 | 违反处理 |
|---|---|---|
| `deactivate`（customer，既有） | 无（保持现状） | — |
| `grant_temporary` / `renew_temporary` | ① 来源阶段正确 ② 有效期合法（`valid_to ≥ valid_from`、`valid_to ≥ 当日`；续期须大于原值）③ 原因必填 | `SUPPLIER_TEMPORARY_VALIDITY_INVALID` |
| `revoke_temporary` | 阶段为 `temporary`；原因必填 | `SUPPLIER_LIFECYCLE_TRANSITION_INVALID` |
| `expire_temporary_relations`（日任务，复用 `revoke_temporary` 边） | 阶段为 `temporary` 且 `today > temporary_valid_to` | 幂等跳过 |
| `suspend`（vendor） | ① 存在未关闭 PO/采购合同 → 默认拒绝（可 `force` + 原因）② 存在未提交但需继续的寻源，仅告警 | `SUPPLIER_HAS_OPEN_COMMITMENTS` |
| `exit`（vendor） | ① 存在未关闭承诺类单据 → 拒绝 ② 存在未结算发票/收货 → 拒绝或强制原因 ③ 黑名单未解除时需先处理 | 同上 |
| `blacklist`（party） | ① 目标 party 存在 → 是 ② 存在在途业务 → 允许拉黑但提示「先处理在途」③ scope=legal_entity 时 `le_org_id` 必填 | `SUPPLIER_BLACKLIST_SCOPE_INVALID` |
| `reapply`（exited） | 必须存在新准入单；party 无 active 黑名单 | `SUPPLIER_BLACKLISTED` |

**批量与并发**：

- 同一 party 多法人行可分别 `suspend/exit`；黑名单为 party 级，一次命中全部法人行。
- 阶段迁移需加行级锁/乐观版本，避免并发迁移覆盖；以 `lifecycle_changed_at` 做乐观校验。

---

## 9. 迁移兼容

### 9.1 数据回填

| 存量 | 回填 `lifecycle_stage` | 回填后 `status` |
|---|---|---|
| `role='vendor'` 且 `status='active'` | `qualified` | `active` |
| `role='vendor'` 且 `status='inactive'` | `suspended` | `inactive` |
| `role='customer'` | `NULL` | 保持原值 |

- 新增列可空，回填脚本幂等；回填前先备份 `party_relations`。
- 回填后校验：vendor 行 `lifecycle_stage` 非空比例 100%；customer 行全空。

### 9.2 灰度开关

| 阶段 | `supplier.lifecycle.enforcement` | 行为 |
|---|---|---|
| 迁移期 | `warn` | 下游仅告警 + 写事件，不阻断 |
| 稳定期 | `enforce` | 按 §7 硬闸阻断 |

- 开关读取走 `parameter_reader`，禁止硬编码。
- 每个下游对象可单独覆盖（如先对 PO 开 `enforce`，合同保持 `warn`）。

### 9.3 兼容边界

- 存量 customer 关系不受影响，`activate/deactivate` 行为不变。
- 既有单据历史不受影响；阶段变更不追溯修改已过账单据。
- 前端旧列表若只读 `status`，vendor 仍能正确显示可用/不可用；新增阶段列作为增强。

---

## 10. 验收标准

| 场景 | 预期 |
|---|---|
| 合格供应商建 PO | 成功 |
| 潜在供应商建 PO | 拒绝，`SUPPLIER_NOT_QUALIFIED` |
| 暂停供应商建 PO | 拒绝，`SUPPLIER_SUSPENDED` |
| 暂停供应商收货/开票 | 成功（结算类豁免） |
| 黑名单 party 任一法人建合同 | 拒绝，`SUPPLIER_BLACKLISTED` |
| 黑名单到期 | 黑名单 `released`，阶段 `exited`，不自动 `qualified` |
| 有未关闭 PO 时 `suspend` | 拒绝，`SUPPLIER_HAS_OPEN_COMMITMENTS`（除非 `force`+原因） |
| 通用 CRUD 直改 `lifecycle_stage` | 拒绝，`SUPPLIER_LIFECYCLE_WRITE_FORBIDDEN` |
| 强制资质过期时 `qualify` | 拒绝，`SUPPLIER_QUALIFICATION_EXPIRED` |
| `exited` 无准入单直接 `reapply` | 拒绝 |
| `warn` 模式下前端 | 展示告警但允许提交 |
| 潜在供应商 `grant_temporary` 且有效期合法 | 阶段 `temporary`、`status=active`，可建 PO / 收货 / 发票 / 付款 |
| 临时供应商建采购合同 / 授标转合同 | 拒绝，`SUPPLIER_TEMPORARY_CONTRACT_FORBIDDEN` |
| 临时有效期末日建 PO | 成功（`valid_to` 含当日） |
| 临时有效期次日、日任务未跑时建 PO | 拒绝，`SUPPLIER_TEMPORARY_EXPIRED` |
| 临时到期日任务处理后 | 阶段 `prospective`、临时期清空；在途收货 / 付款继续 |
| `grant_temporary` 缺 `valid_to` 或日期倒置 | 拒绝，`SUPPLIER_TEMPORARY_VALIDITY_INVALID` |
| 临时关系 `suspend` 后恢复 | 未到期回 `temporary`；已到期回 `prospective` |
| 临时关系 `renew_temporary` | 阶段不变，新截止日生效并留痕 |
| 通用 CRUD 直改 `temporary_valid_from/to` | 拒绝，`SUPPLIER_LIFECYCLE_WRITE_FORBIDDEN` |
| 临时到期 | 只回 `prospective`，不自动转 `qualified` |
| customer 关系 | 无法写入 `lifecycle_stage`，`activate/deactivate` 正常 |

---

## 11. 红线

1. **禁止**把 `lifecycle_stage` 放到 `party` 上；party 只做身份。
2. **禁止**为 `vendor_account` 新增独立 `status` 真源；vendor 可用性只由关系层派生。
3. **禁止**在 `suspended/exited` 下阻断收货、发票、寄售结算等既有结算链路。
4. **禁止**只在前端做拦截；守卫必须在服务层。
5. **禁止**把黑名单只落在 `vendor_account` 或单个法人关系；必须 party 级。
6. **禁止**通用 CRUD 修改 vendor 的 `lifecycle_stage` / `status`。
7. **禁止**黑名单到期自动恢复 `qualified`。
8. **禁止**下游自行复制阶段列形成第二真源；统一调用 `SupplierGateService` 或读派生 `status`。
9. **禁止**放宽 `layering_baseline.json` 或绕过 `cross_layer_exceptions` 实现本 spec。
10. **禁止**临时供应商无到期日，或到期自动转 `qualified`；到期只能回 `prospective`。
11. **禁止**临时阶段默认新建采购合同 / 授标转合同（需按 Q16 显式放行）。

---

## 12. 未决问题

| # | 问题 | 待定选项 | 建议 |
|---|---|---|---|
| Q1 | `registered` 与 `prospective` 是否合并 | 合并为一个「待准入」 | 保留两态，P1 准入单落地后再评估 |
| Q2 | 黑名单范围：集团级 vs 法人级 | 仅集团 / 仅法人 / 两者 | 两者（`scope` 字段），默认集团 |
| Q3 | 资质挂载点：关系层 vs 档案层 | `party_relation_id` / `vendor_account_id` | 关系层（与法人口径一致） |
| Q4 | 是否做临时供应商（有有效期） | 做 / 不做 | **已定：P2 做，采用第七态 `temporary`（§4.7）** |
| Q5 | 黑名单下发票/付款豁免边界 | 全禁 / 发票放行付款审批 / 全放 | 发票放行、付款人工审批 |
| Q6 | 供应商门户是否复用本 spec 的准入单 | 复用 / 独立 | 复用 `supplier_onboarding`，门户只做前端 |
| Q7 | 分级模型：复用 `party_group` vs 新建 `supplier_segment` | — | P2 评审时定 |
| Q8 | 法人解析：`org_id` 上溯规则是否覆盖采购组织例外 | 统一 `resolve_legal_entity` | 统一，例外走配置 |
| Q9 | 存量 `inactive` 一律映射 `suspended` 是否合理 | 是 / 需人工确认 | 默认映射，提供人工复核清单 |
| Q10 | 多法人下黑名单传播：是否影响已合格的其他法人 | 立即 / 宽限期 | 立即（安全优先），提供申诉流程 |
| Q11 | vendor 的 `status` 是保留物化投影还是改为视图实时计算 | 保留投影 / 视图计算 | 先保留投影（兼容下游），P2 评估切换视图 |
| Q12 | site 生效期粒度：date vs datetime | date（含首尾日）/ datetime | date（与 `valid_from/valid_to` 既有先例一致） |
| Q13 | `effective_status` 派生方式 | 视图 + 服务 / 等待平台 formula | 视图 `v_vendor_site_effective`；平台能力缺口登记，不声明 `computed: true` |
| Q14 | 同一 `(relation, location)` 是否允许多区段（多版本） | 单区间 / 多版本 | 一期单区间；多版本 P3 再评估 |
| Q15 | 下游接入顺序 | PO / 合同 / 收货 | 同批接入，共用 `SupplierGateService`，避免「能下单不能收货」 |
| Q16 | 临时供应商能否签采购合同 / 授标转合同 | 默认禁 / 允许 / 配置化 | 默认禁（限时授权不产生跨期长期承诺）；如需放行，用配置或审批，不改阶段语义 |
| Q17 | 临时授权是否需要审批流 | 直接授权 / 审批后授权 | P2 先直接授权 + 权限码；审批流复用供应商门户（P3） |
| Q18 | 临时续期是否需要独立历史表 | 审计留痕 / 独立表 | 先审计留痕；续期频繁或需追溯区间时再建表 |

---

## 13. 来源

- 头部产品证据与官方链接：见[研究稿 §11](../../specs/research-supplier-lifecycle-landscape-2026-12-05.md)（S1–S24）。
- 现状代码事实：见本文 §1.2 各文件/行号引用。
- 客户侧证据：本文 §14 基于平台三层模型 + 通用 CRM/信用管理认知推导，**未单独做客户侧产品取证**（研究稿仅覆盖供应商侧），落地前需补。

---

## 14. 客户侧适用性评估（研究结论）

> 问题：本 spec 的对象与能力，能否直接用于 customer 关系？
> 结论：**机制层通用、语义层分向**。同一套「关系层阶段 + 承诺/结算双闸 + party 级名单 + 审计」可服务买卖两侧，但阶段含义（vendor 七态、customer 裁剪）、资质内容、下游对象、权限码必须按角色画像区分，不能复制粘贴。

### 14.1 三层结论

| 层 | 是否通用 | 说明 |
|---|---|---|
| 机制 | ✅ 通用 | `party_relation.lifecycle_stage` + 动作迁移 + 审计字段 + 派生 `status` + 承诺/结算双闸，与买卖方向无关 |
| 数据模型 | ✅ 大体通用 | 阶段列、黑名单、守卫/闸门服务天然跨角色；资质/准入单字段差异大，建议延迟统一 |
| 语义 | ❌ 分向 | 状态含义、资质内容、下游单据、错误码/权限按 `role` 分画像 |

### 14.2 对象/能力适用性矩阵

| 对象 / 能力 | 客户侧 | 处置建议 |
|---|---|---|
| `party_relation.lifecycle_stage` | 适用 | 列设计为角色通用；P0 仅 vendor 启用，customer 预留空值 |
| 阶段枚举（七态，P2 起） | 基本适用 | customer 侧暂不启用 `temporary`，其余可映射（见 14.3） |
| 阶段审计字段 | 适用 | 直接复用 |
| `supplier_blacklist` | 适用且更应 party 级 | 改名 `party_blocklist`，增加 `applies_to`（purchase/sales/both） |
| `supplier_certificate*`（表 `supplier_qualifications`） | 部分适用 | 供应商=证书有效期；客户=KYC/授信/合同资质，字段差异大，P2 再抽象 |
| `supplier_onboarding` | 适用 | 客户开户/授信审批同构，P2 抽象为 `party_onboarding` |
| 绩效评估 / 分级 | 模式适用、指标不同 | 供应商=交付/质量；客户=RFM/贡献/回款，各自建模 |
| `SupplierLifecycleGuardInterceptor` | 适用 | 建议实现即用中性名 `PartyLifecycleGuardInterceptor`，按 role 取规则 |
| `SupplierGateService` | 适用 | 建议中性名 `PartyGateService`，按 role 路由闸门矩阵 |
| 信用额度 / 信用冻结 | ❌ 不并入 | 独立第三轴（信用管理），不得塞进 lifecycle |

### 14.3 阶段在客户侧的映射

| 阶段 | 供应商语义 | 客户语义 |
|---|---|---|
| `registered` | 已注册待审 | 已开户/待审核 |
| `prospective` | 潜在供应商 | 潜在客户/线索转客户 |
| `qualified` | 准入合格 | 已授信/可正常交易 |
| `suspended` | 暂停供货 | 商业性暂停（合规/关系），**不等于信用冻结** |
| `blacklisted` | 黑名单 | 禁售/欺诈/制裁名单 |
| `exited` | 退出 | 流失/停止合作，可再激活 |

> 阶段可完全复用；差异只在每个阶段的准入条件、审批角色与下游影响对象。customer 侧 P2 不启用 `temporary`；如需「账期试合作」，另建信用轴，不并入生命周期。

### 14.4 下游闸门对照

| 方向 | 承诺类（按阶段硬卡） | 结算类（暂停/退出豁免） |
|---|---|---|
| 采购（vendor） | `purchase_order`、`purchase_contract`、寻源授标 | 收货、供应商发票、付款、寄售结算 |
| 销售（customer） | `sales_order`、`sales_contract`、报价/投标 | 发货、`customer_invoice`、应收/收款 |

- 客户侧 `suspended` 只阻「新销售承诺」，不阻断已发货/已开票的应收链路。
- 客户侧 `blacklisted` 的应收/退款豁免边界与 Q5 同构，需单列（D3）。

### 14.5 共用 vs 角色专属（分层建议）

| 能力 | 共用（现在中立化） | 角色专属（按 role 分画像） |
|---|---|---|
| 生命周期阶段 + 审计 | ✅ | 迁移规则、审批角色 |
| 名单（黑/白） | ✅ `party_blocklist` | 命中范围 `applies_to` |
| 守卫拦截器 | ✅ | 角色校验分支 |
| 闸门服务 | ✅ 统一判定入口 | 闸门矩阵（对象列表） |
| 资质 | — | 供应商证书 / 客户 KYC·授信 |
| 准入单 | — | 供应商准入 / 客户开户·授信 |
| 评估分级 | — | 交付质量 / RFM·贡献 |
| 信用控制 | — | 独立信用域（第三轴） |

**为什么资质/准入单暂不共用**：供应商是「证书 + 有效期」，客户是「KYC 材料 + 信用评级 + 授信额度」，字段重合度低；过早合并会得到一张大量可空列的表，属过度设计。等 P2 两侧都成型后再抽公共表头（`party_*` + `role` + `payload_json`）。

### 14.6 不能合并的能力：信用管理

- `suspended`（生命周期暂停）与 `credit hold`（授信超限冻结）是两件不同的事：
  - 生命周期暂停是**商业/合规**判定，人工动作，影响所有新承诺；
  - 信用冻结是**额度/账期**判定，由信用域按敞口自动触发，可能只影响超限订单。
- 若把信用冻结塞进 `lifecycle_stage`，会同时污染状态机与信用规则，且无法表达「仅信用冻结、业务关系正常」。
- 结论：**信用管理独立成域**，通过闸门服务做「与」组合（lifecycle 放行 ∧ credit 放行），不合并状态。

### 14.7 演进路径与命名建议

| 阶段 | 动作 |
|---|---|
| P0（本 spec） | 阶段列/审计按角色通用设计；黑名单用 `party_blocklist`；守卫/闸门实现即用 `Party*` 中性名；**只启用 vendor** |
| P1 | 补 vendor 资质与准入单（仍 `supplier_*`，不阻塞） |
| P2 | 启用 customer 画像：开户/授信审批、销售侧闸门、流失/再激活；视需要抽 `party_qualification` / `party_onboarding` |
| 不建议 | 现在就建客户侧全套对象（无需求、字段未定，属过度设计） |

**命名对照（若采纳通用化）**：

| 现名 | 建议名 |
|---|---|
| `supplier_blacklist` | `party_blocklist`（`applies_to`） |
| `SupplierLifecycleGuardInterceptor` | `PartyLifecycleGuardInterceptor` |
| `SupplierGateService` | `PartyGateService` |
| `supplier_certificate*` | P2 再抽 `party_qualification*` |
| `supplier_onboarding` | P2 再抽 `party_onboarding` |

> 命名现在中立化的成本最低（尚无代码），P2 再改需迁移表名与索引，代价更高。

### 14.8 待决策

| # | 问题 | 建议 |
|---|---|---|
| D1 | 是否现在就采用 `Party*` 中性命名 | 是（零迁移成本），仅启用 vendor |
| D2 | `party_blocklist` 是否按方向区分 | 是，`applies_to ∈ purchase/sales/both`，默认 both |
| D3 | 客户「合格」是否等同「已授信」，信用冻结是否独立 | 合格=可交易；信用额度/冻结独立域，闸门做与组合 |
| D4 | 客户侧是否需要六态全量，还是先 `prospective/qualified/suspended/exited` 四态 | P2 启用时按客户画像裁剪，枚举保持超集 |