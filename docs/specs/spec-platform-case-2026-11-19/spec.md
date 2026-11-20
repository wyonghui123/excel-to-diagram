# Spec: 平台级 Case 内核（问题 / 风险 / 事件 → 责任方 → 处置 → 闭环）

> 版本: v1.0（草案，2026-11-19）
> 路线: **B — 平台通用内核**，不做交付专用 `delivery_dispositions`
> 首个实例: 统一交付 T14 签收差异（`case_type = delivery_discrepancy`）
> 关联: `docs/specs/spec-unified-delivery-2026-11-18.md` §21 / §22 / §34.4
> 状态: 已实现（K1–K10 P0，2026-11-20；K10e/K10f 为 P1/P2 待评审）

---

## 1. 定位与结论

### 1.1 一句话

把「问题 / 风险 / 事件」抽象为平台级 **Case**：任何业务对象都能作为来源，按 **Case 类型**
决定允许的处置动作、责任方要求、审批矩阵、时限与闭环证据；处置动作有独立的
「提出 → 审批 → 执行 → 完成」生命周期，执行通过 **Executor Registry** 落到具体领域服务。

### 1.2 为什么是 B 路线

交付签收差异只是第一个场景。同类需求在系统里反复出现：

| 场景 | 来源对象 | 处置 | 闭环 |
|---|---|---|---|
| 签收差异 | 交付行 | 接受 / 折让 / 退货 / 补发 / 维修 / 报废 | 方向单 / 库存调整 / 财务引用 |
| 来料不合格 | 收货行 / 检验单 | 让步 / 退货 / 挑选 / 报废 | 供应商责任 + CAPA |
| 客户投诉 | 客户 / 销售订单 | 补发 / 退款 / 维修 / 召回 | 8D / 效果验证 |
| 库存盘差 | 盘点行 | 调整 / 调查 | 责任归属 |
| 审计发现 | 任意单据 | 整改 / 豁免 | 整改证据 |
| 风险事项 | 任意对象 | 规避 / 降低 / 接受 / 转移 | 复核 |

若为交付单独建 `delivery_dispositions`，上述每个场景都会再复制一套
「类型 + 行 + 动作 + 审批 + 执行 + 事件」。因此收敛为 **一个 Case 内核 + N 个 Case 类型配置
+ 若干领域 Executor**。

### 1.3 非目标

- 不做通用 BPM / 任意状态机设计器（不引入 CMMN 引擎）；
- 不合并库存过账、会计凭证、信用贷项等原语，内核只编排与留痕；
- 不替代现有 `tasks`（待办）与 `approval_policies`（审批策略）；
- 不在本期实现全部 Case 类型，只交付内核 + `delivery_discrepancy` 首个实例。

---

## 2. 头部产品研究

### 2.1 对标总览

| 产品 | 头对象 / 类型 | 受影响物 | 原因 vs 处置 | 任务 / CAPA | 审批 | 闭环 |
|---|---|---|---|---|---|---|
| **SAP QM** | 质量通知 `QMEL`，类型 `QMTYP`（Q1 客户投诉 / Q2 内部 / Q3 供应商 / Q4 审核…） | 通知项 `QMFE`（物料 / 批次 / 缺陷代码 / 缺陷位置） | 原因 `QMUR` 与处置分离；处置在检验批使用决策中落 | 任务 `QMSM`（8D / CAPA）、措施 `QMMA` | 通知状态 + 任务状态；审批按类型配置 | 任务完成、措施验证后关闭 |
| **Oracle Quality** | 不合格记录 Nonconformance；CAR（内部 / 供应商 / 客户发起） | 不合格数量、批次、来源 | 处置（使用 / 返工 / 报废 / 退供应商 / 挑选）与 CAR 分离 | Action Plan + Task | 审批模板（Template CAR / Review） | CAR 效果验证后关闭 |
| **Dynamics 365 SCM** | 不合格单 Nonconformance order | 不合格数量、来源、问题类型 | **处置代码 + 处置动作**（Credit only / Replace / Scrap / Return / Quarantine） | 质量订单 / 隔离订单 / 关联活动 | 工作流审批 | 处置完成、成本归集后关闭 |
| **ServiceNow CSM** | Case + **Case Type**（数据 / 流程 / UI 各不同） | 关联资产、产品、订单 | 类型驱动状态流与页面 | Task、SLA、Major Case、子 Case | 状态流 + 审批 | 解决 / 关闭分离 |
| **Salesforce** | Case | 关联记录（订单 / 资产 / 合同） | `Case Type` 选择列表 + 状态 / 优先级 / 升级 | Task、Entitlement / SLA | 升级规则 | 解决 → 关闭 |
| **Epicor Kinetic** | NCR / DMR | 不合格物料、数量 | NCR 捕获 → DMR 决定处置（返工 / 报废 / 让步 / 退货） | 纠正措施（根因 / 责任人） | 处置审批 | 纠正措施验证 |
| **ISO 9001 / 13485 CAPA** | 不合格 / 纠正措施记录 | 受影响产品 / 批次 | **纠正（containment）与纠正措施（根因）分离** | CAPA + 有效性验证 | 评审 / 批准 | 有效性验证后关闭 |
| **CMMN 1.0** | Case + CaseFile | CaseFileItem | 任务 / 阶段 / 里程碑 / 哨兵；执行顺序由案例驱动 | Human / Process / Decision / Case Task | 外部 | Milestone 达成 |

### 2.2 七条共同范式（进入内核）

1. **类型驱动**：Case Type / Notification Type 决定允许动作、必填字段、审批、时限与页面；
2. **原因与处置分离**：原因回答「为什么」，处置回答「怎么办」，二者不是同一字段；
3. **一行多处置**：同一受影响行可拆成多个处置（如 10 = 报废 6 + 退回 4）；
4. **处置有独立生命周期**：提出 → 审批 → 执行 → 完成，不是来源单据的附属字段；
5. **责任方是属性不是状态**：供应商 / 客户 / 承运商 / 内部 / 保险，决定费用归属与后续动作；
6. **状态与阶段分离**：status 是生命周期（open / in_progress / resolved / closed），stage 是推进阶段
   （triage / containment / investigation / disposition / execution / verification）；
7. **闭环需要证据与有效性验证**：解决 ≠ 关闭；关闭必须有处置执行结果与（可配置的）验证。

### 2.3 必须留给领域插件的部分

| 能力 | 归属 | 原因 |
|---|---|---|
| 检验计划 / 特性 / 使用决策（SAP 检验批、D365 质量订单、Oracle Collection Plan） | 质量领域 | 是 QC 执行模型，不是案例模型 |
| 库存过账 / 报废 / 退货入库 / 调拨 | 库存领域 | 内核只调用原语，不复制过账逻辑 |
| 贷项 / 借项 / 索赔 / 供应商扣款 | 财务 / 索赔领域 | 内核记录引用，不生成凭证 |
| 8D / CAPA 详细阶段与模板 | 配置 + 既有 `workflows` | `case_types.workflow_key` 指向既有工作流模板，不建流程引擎、不存任务模板 JSON |
| 审批人解析 / 会签 / 金额分段 | 既有 `approval_policies` + `tasks` | 不新建审批引擎 |
| 打印 / 附件 / 通知 | 既有平台能力 | 通过链接与事件接入 |

---

## 3. 概念模型

```
CaseType（配置）
   │ 1
   │ N
Case（来源多态 + 责任方 + 状态/阶段 + 时限）
   ├── CaseLine（受影响物：物料/批次/数量/金额/缺陷代码）
   ├── CaseAction（处置/措施：动作码、数量、审批、执行、外部引用）
   └── CaseLink（对方单据、方向单、财务凭证、索赔、服务受理单、其他）
```

关键规则：

- `Case.source_object_type + source_object_id` 多态指向任意业务对象；一个来源可开多个 Case，
  但同一 `(case_type, source, reason)` 在配置允许时去重；
- `CaseLine` 是处置数量的守恒边界；`CaseAction` 是执行与审批的单位；
- `CaseAction` 通过 `executor_key` 找领域执行器；内核不知道「报废怎么过账」；
- 责任方落在 Case 头，可被单行动作覆盖（`case_actions.liability_party_*`）。

---

## 4. 数据模型（迁移 v316）

> 唯一真源：`meta/schemas/case_type.yaml`、`case.yaml`、`case_line.yaml`、
> `case_action.yaml`、`case_link.yaml`。手写迁移 DDL 必须与 `sync_schema --generate`
> 结果一致（`--check` 零差异）。五张表全部登记到 `meta/core/tenancy.py`
> 的 `TENANT_SCOPED_TABLES`。

### 4.1 `case_types`（配置）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer PK | 是 | |
| `tenant_id` | integer | 是 | 默认 1 |
| `code` | string(32) | 是 | `^[A-Z][A-Z0-9_]*$`，如 `DELIVERY_DISCREPANCY` |
| `name` | string(100) | 是 | |
| `domain` | string(30) | 是 | `quality/delivery/service/audit/compliance/generic` |
| `source_object_types` | json | 是 | 允许的来源 BO id 数组，如 `["delivery","delivery_line"]` |
| `default_severity` | string(20) | 是 | `minor/major/critical`，默认 `minor` |
| `stages` | json | 是 | 有序阶段数组；首元素=初始阶段，末元素=验证阶段，默认 `["triage","containment","investigation","disposition","execution","verification"]` |
| `reason_enum_type_id` | string(64) FK | 否 | 复用 `enum_types.id`（该表主键为 string）；原因码取值 = `enum_values.code`，空=不限制 |
| `defect_enum_type_id` | string(64) FK | 否 | 复用 `enum_types.id`；缺陷码取值 = `enum_values.code`，空=不限制 |
| `allowed_action_codes` | json | 是 | 允许的处置动作码数组；元素必须在执行器注册表中存在，空=禁止任何处置。内核保留的 `effectiveness_verify` 不列入、不受此限制 |
| `default_action_by_reason` | json | 否 | `{reason_code: action_code}` |
| `liability_mode` | string(20) | 是 | `none/optional/required`，默认 `optional`；`required` 时 `action_group='disposition'` 的动作必须有头级或动作级责任方 |
| `liability_party_types` | json | 否 | 允许的责任方类型数组 |
| `approval_action_codes` | json | 否 | 恒需审批的动作码（决定“是否审批”） |
| `approval_rules` | json | 否 | 条件审批门限：`[{"action_code":"credit_only","min_amount":500}]`（仍只决定“是否审批”） |
| `due_days` | integer | 否 | 开案到关闭的时限；空=不监控 |
| `action_due_days` | integer | 否 | 动作提出到执行的时限 |
| `verification_days` | integer | 否 | resolved 到 closed 的验证时限 |
| `close_requires_verification` | boolean | 是 | 默认 0；1 时 resolved 后必须存在已执行的验证动作 |
| `close_evidence_required` | boolean | 是 | 默认 0；1 时关闭必须给证据引用 |
| `workflow_key` | string(80) | 否 | 复用既有 `workflows.workflow_key`（8D/CAPA 模板）；空=不自动建任务 |
| `workflow_version` | integer | 否 | 工作流版本；空=最新版本 |
| `number_sequence_id` | integer FK | 否 | 复用 `number_sequences.id`；空则用默认 `CASE_NO` |
| `config` | json | 否 | 仅放 Case 内核自身不解释的扩展键；**不得**重复交付/财务领域已有配置 |
| `status` | string(20) | 是 | `active/inactive`，默认 `active`（对齐 `type_definitions`） |
| `sort_order` | integer | 是 | 默认 100 |
| `description` / `created_at` / `updated_at` | | | |

唯一索引：`(tenant_id, code)`。

**加载期 lint（fail-closed，抛 `CASE_TYPE_INVALID`）**

| # | 规则 |
|---|---|
| L1 | `domain` 在白名单内 |
| L2 | `source_object_types` 非空且元素为合法 BO id 形式 |
| L3 | `stages` 非空、无重复；首元素为初始阶段、末元素为验证阶段（不强制字面名） |
| L4 | `allowed_action_codes` 元素为 `^[a-z][a-z0-9_]*$`；重复即拒绝 |
| L5 | `default_action_by_reason` 的 reason 在 `reason_enum_type_id` 的 `enum_values.code` 内（未配置枚举则不限制）、action 在 `allowed_action_codes` 内 |
| L6 | `liability_mode=required` 时 `liability_party_types` 非空 |
| L7 | `approval_action_codes` / `approval_rules.action_code` 必须在 `allowed_action_codes` 内 |
| L8 | `approval_rules` 的 `min_amount` / `min_qty` ≥ 0 |
| L9 | `due_days` / `action_due_days` / `verification_days` ≥ 0 |
| L10 | `number_sequence_id` 非空时必须在 `number_sequences` 存在且 `status='active'` |
| L11 | `reason_enum_type_id` / `defect_enum_type_id` 非空时必须在 `enum_types` 存在（`enum_types.id` 为 string） |
| L12 | `allowed_action_codes` / `default_action_by_reason` 的动作必须在执行器注册表（含领域启动注册）中存在 |

**运行期校验**（不是 lint）：`cases.reason_code` / `case_actions.reason_code` 必须在
`reason_enum_type_id` 的启用值内（`CASE_REASON_INVALID`），`case_lines.defect_code` 在
`defect_enum_type_id` 的启用值内（`CASE_DEFECT_INVALID`）；未配置枚举则不限制。

### 4.2 `cases`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer PK | 是 | |
| `tenant_id` | integer | 是 | |
| `case_no` | string(40) | 是 | 业务编号，默认序列 `CASE_NO` |
| `case_type_id` | integer FK | 是 | |
| `case_type_code` | string(40) | 是 | 开案时快照，供索引/筛选；类型 `code` 视为不可变 |
| `source_object_type` | string(60) | 是 | 来源 BO id |
| `source_object_id` | string(64) | 是 | 来源主键（字符串化） |
| `source_doc_no` | string(40) | 否 | 来源单号快照 |
| `title` | string(200) | 是 | |
| `description` | text | 否 | |
| `reason_code` | string(40) | 否 | 头级原因 |
| `reason_text` | text | 否 | |
| `severity` | string(20) | 是 | `minor/major/critical` |
| `status` | string(20) | 是 | 见 §5.1 |
| `stage` | string(40) | 是 | 见 §5.2 |
| `liability_party_type` | string(20) | 否 | `supplier/customer/carrier/internal/insurer/none` |
| `liability_party_id` | integer | 否 | 指向 `party.id` |
| `owner_user_id` | string(64) | 否 | 责任人 |
| `org_id` | integer | 否 | 数据权限维度 |
| `currency` | string(10) | 否 | |
| `total_qty` | decimal | 否 | 行汇总投影，服务同事务重算，只读 |
| `total_amount` | decimal | 否 | 行汇总投影，服务同事务重算，只读 |
| `detected_at` | datetime | 是 | 发现/触发时间 |
| `opened_at` / `opened_by` | datetime / string | 是 | |
| `due_at` | datetime | 否 | 关闭时限 |
| `resolved_at` / `resolved_by` | datetime / string | 否 | |
| `closed_at` / `closed_by` | datetime / string | 否 | |
| `close_code` | string(40) | 否 | `resolved_no_action/accepted/repaired/scrapped/returned/other` |
| `resolution_note` | text | 否 | |
| `root_cause` | text | 否 | 根因（CAPA 场景） |
| `containment_summary` | text | 否 | 遏制措施摘要（正文，不是动作状态） |
| `reopen_count` | integer | 是 | 默认 0 |
| `parent_case_id` | integer | 否 | 主案例 / 复发案例 |
| `external_ref` | string(100) | 否 | 外部系统引用 |
| `doc_version` | integer | 是 | 乐观锁，默认 1 |
| `remark` / `created_at` / `updated_at` | | | |

> 手工建案：`source_object_type='manual'`、`source_object_id='-'`，且该 Case 类型的
> `source_object_types` 必须显式包含 `manual`；`DELIVERY_DISCREPANCY` 不支持手工建案。
>
> **单一事实**：`source_object_type/id` 是“来源”的唯一事实，不再写 `case_links(relation='source')`；
> `parent_case_id` 是“父子/复发”的唯一事实，不再写 `case_links(relation='related_case')`。
>
> **取号**：`case_no` 用 `NumberSequenceEngine.allocate` 在业务事务**之前**取号（引擎要求独立
> 事务，嵌入调用方事务会直接抛错）；事务回滚只留下空号，不回滚序列值。默认序列
> `CASE_NO` 的 `date_field='detected_date'`，取号时传
> `date_values={'detected_date': detected_at}`。

索引：

- `uq_cases_no`：`(tenant_id, case_no)` 唯一；
- `idx_cases_status`：`(tenant_id, status, case_type_code)`；
- `idx_cases_source`：`(source_object_type, source_object_id)`；
- `idx_cases_due`：`(tenant_id, due_at, status)`；
- `idx_cases_parent`：`(parent_case_id)`。

### 4.3 `case_lines`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer PK | 是 | |
| `tenant_id` | integer | 是 | |
| `case_id` | integer FK | 是 | |
| `line_no` | integer | 是 | |
| `source_line_type` | string(60) | 否 | 如 `delivery_line` |
| `source_line_id` | string(64) | 否 | |
| `item_id` | integer | 否 | |
| `uom_id` | integer | 否 | |
| `qty_affected` | decimal | 是 | 受影响数量，默认 0 |
| `qty_dispositioned` | decimal | 是 | 已执行处置数量的投影，服务同事务重算，只读 |
| `amount` | decimal | 否 | |
| `currency` | string(10) | 否 | |
| `lot_no` / `serial_no` / `hu_no` | string | 否 | 批次/序列/包装 |
| `location_id` | integer | 否 | |
| `defect_code` | string(40) | 否 | |
| `defect_text` | text | 否 | |
| `batch_key` | string(100) | 是 | 幂等批次键，默认空串 |
| `remark` / `created_at` / `updated_at` | | | |

索引：`uq_case_lines_no` `(tenant_id, case_id, line_no)` 唯一；
`idx_case_lines_source` `(source_line_type, source_line_id)`。

> 行来源必须隶属头来源（如 `case.source_object_type='delivery'` ⇒ 行来源只能是 `delivery_line`），
> 由 `open_case` / `add_line` 校验；不另存“头-行来源关系”。订单/合同等上游引用由执行器
> 从来源行读取，不在 Case 行复制一份。

### 4.4 `case_actions`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer PK | 是 | |
| `tenant_id` | integer | 是 | |
| `case_id` | integer FK | 是 | |
| `case_line_id` | integer FK | 否 | 空=头级动作 |
| `dedupe_key` | string(160) | 是 | 服务生成，见下 |
| `action_code` | string(40) | 是 | `accept/credit_only/return_credit/...` |
| `action_group` | string(30) | 是 | 提出时从执行器注册表快照：`disposition/containment/corrective/preventive/verification/other` |
| `seq_no` | integer | 是 | 默认 1 |
| `status` | string(20) | 是 | 见 §5.3 |
| `qty` | decimal | 否 | 本动作数量 |
| `amount` | decimal | 否 | |
| `currency` | string(10) | 否 | |
| `liability_party_type` | string(20) | 否 | 覆盖头级责任方 |
| `liability_party_id` | integer | 否 | |
| `reason_code` | string(40) | 否 | |
| `batch_key` | string(100) | 是 | 默认空串 |
| `approval_required` | boolean | 是 | 默认 0 |
| `approval_task_id` | string(64) | 否 | `tasks.id`；审批状态的唯一事实在 `tasks` |
| `decided_by` / `decided_at` | string / datetime | 否 | 决策回调写入的业务留痕；审批**流程状态**以 `tasks` 为准 |
| `executed_by` / `executed_at` | string / datetime | 否 | |
| `executor_key` | string(60) | 否 | 提出时从注册表快照，供审计 |
| `external_ref` | string(100) | 否 | 主执行凭据号的展示投影；完整关系以 `case_links` 为准 |
| `result` | json | 否 | 执行结果快照 |
| `due_at` | datetime | 否 | 动作时限 |
| `remark` / `created_by` / `created_at` / `updated_at` | | | |

索引：

- `idx_case_actions_dedupe`：`(tenant_id, dedupe_key)` 普通索引（查重用，非唯一）；
- `idx_case_actions_case`：`(case_id, status)`；
- `idx_case_actions_task`：`(approval_task_id)`。

`dedupe_key` 生成规则（服务层，禁止前端传入）：

```
行级：  {case_id}:L{case_line_id}:{reason_code}:{action_code}:{batch_key}
头级：  {case_id}:H:{reason_code}:{action_code}:{seq_no}
```

（`reason_code` 为空时用空串，保持与 T14 原唯一键 `(line, reason, action, batch)` 一致。）

同一行、同一原因、同一动作、同一批次只允许一个**非取消/非驳回**动作；
`executed` 后重复执行返回既有结果（幂等），不新增行。

> **查重实现**：`(tenant_id, dedupe_key)` + `status NOT IN ('cancelled','rejected')` 由服务
> 在同一事务内查重，命中抛 `CASE_ACTION_DUPLICATE`。**不建 DB 唯一索引**——SQLite 与
> YAML 索引生成器都不支持部分唯一索引，硬加 `(tenant_id, dedupe_key)` 唯一会让
> “驳回/取消后重新提出”永久失败。并发由按 Case 加锁（同一 Case 顺序写）保证。

### 4.5 `case_links`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer PK | 是 | |
| `tenant_id` | integer | 是 | |
| `case_id` | integer FK | 是 | |
| `relation` | string(30) | 是 | `counterparty_document/finance_document/claim/inventory_txn/service_request/other` |
| `object_type` | string(60) | 是 | |
| `object_id` | string(64) | 是 | |
| `direction` | string(10) | 否 | `in/out`（方向单用） |
| `remark` / `created_by` / `created_at` | | | |

索引：`uq_case_links` `(tenant_id, case_id, relation, object_type, object_id)` 唯一；
`idx_case_links_target` `(object_type, object_id)`。

> **不要重复承载已有事实**：
> - 附件 → 直接用 `attachment_links`（`target_type='case'`, `target_id=case_id`），不写 `case_links`；
> - hold → 直接用 `holds`（`object_type='case'`, `record_id=case_id`），不写 `case_links`；
> - 来源 / 父子 → 用 `cases.source_*` / `parent_case_id`，不写 `case_links`；
> - 执行产生的单据 → `case_links` 是完整关系事实，`case_actions.external_ref` 只是主凭据展示投影。

---

## 5. 生命周期

### 5.1 Case 状态（固定，不可配置）

```
draft ──→ open ──→ in_progress ──→ resolved ──→ closed
  │        │            │              │
  └────────┴────────────┴──────────────┴──→ cancelled
closed ──reopen──→ open
```

| 状态 | 含义 | 允许的主要操作 |
|---|---|---|
| `draft` | 手工建案未提交 | 编辑、加行、删除、提交 |
| `open` | 已登记，待分派/遏制 | 分派、改阶段、提处置、取消 |
| `in_progress` | 调查/处置中 | 提处置、审批、执行、改阶段、取消 |
| `resolved` | 全部必需动作已执行 | 效果验证、关闭、退回 in_progress |
| `closed` | 已验证关闭（终态） | 重开（需原因） |
| `cancelled` | 无效/重复（终态） | 无 |

- 非法迁移抛 `CASE_TRANSITION_INVALID`；终态不可再迁移（`closed` 仅允许 `reopen`）；
- 所有状态更新走 `UPDATE ... WHERE id=? AND doc_version=?`，`rowcount=0` → `CASE_CONFLICT`。

### 5.2 Stage（类型配置驱动）

- 初始阶段 = `case_types.stages[0]`，验证阶段 = `case_types.stages[-1]`（不写死字面名）；
- 只允许**向前**推进，可跳阶；回退抛 `CASE_STAGE_REGRESS`；
- `stage` 与 `status` 正交：`status=in_progress` 可处于任意中间阶段；
- 到达最后阶段且无未完成动作时，服务提示可 `resolve`（不自动改状态）。

### 5.3 CaseAction 状态（固定）

```
proposed ──→ approval_pending ──→ approved ──→ executing ──→ executed
    │               │                │             │
    │               └──→ rejected    └──→ failed ──┘（重试回 approved）
    └───────────────────────────────→ cancelled
```

| 状态 | 含义 |
|---|---|
| `proposed` | 已提出，待判定是否需要审批 |
| `approval_pending` | 已建审批任务，等待决策 |
| `approved` | 已批准，待执行（免审时由系统自动批准） |
| `rejected` | 审批驳回（终态） |
| `executing` | 执行器已受理、异步执行中 |
| `executed` | 执行完成（终态，只能靠新动作冲正） |
| `failed` | 执行失败（可重试） |
| `cancelled` | 取消（终态） |

规则：

- **只有 `executed` 允许产生副作用**；执行器只能在 `approved → executing` 的 CAS 成功后调用；
- `approval_required=1` 且状态不是 `approved` 时执行 → `CASE_APPROVAL_REQUIRED`；
- `executed` 后不可取消，只能新建反向动作；
- `rejected` / `cancelled` 释放数量占用；`failed` 保留占用（重试不新建行）。

### 5.4 数量守恒

对 `action_group='disposition'` 且 `case_line_id` 非空：

```
SUM(case_actions.qty WHERE status NOT IN ('cancelled','rejected')) ≤ case_lines.qty_affected
```

越界抛 `CASE_QTY_EXCEEDED`；负数 / 空数量抛 `CASE_QTY_INVALID`。
`case_lines.qty_dispositioned` = 已 `executed` 动作的 `qty` 之和，由服务重算，只读。

### 5.5 审批判定

**职责分工（避免两套审批事实）**：

- `case_types.approval_action_codes` / `approval_rules` 只决定**是否**需要审批；
- `approval_policies` + `tasks` 只决定**谁审、几级审、如何决策**；
- `case_types` 不再保存 `approval_policy_code`，也不保存审批人/步骤。

动作满足任一条件即需审批：

1. `action_code ∈ case_types.approval_action_codes`；
2. 命中 `case_types.approval_rules` 中 `min_amount` / `min_qty` 条件。

需要审批时：

1. 调 `DocumentApprovalResolver.resolve('case_action', action_id, trigger_action='case_action')`
   解析审批人/步骤（策略条件引用动作行字段：`action_code`、`qty`、`amount`、`case_id`、
   `liability_party_type`；“是否审”已由类型规则判定，策略只负责选人）；
2. 无命中策略 → `CASE_APPROVAL_POLICY_MISSING`（fail-closed，不允许静默免审）；
3. 调 `ApprovalTaskService.create_task('case_action', action_id, policy_snapshot=...)` 建
   `tasks(type='approval', doc_ref_type='case_action', doc_ref_id=action_id)`，
   把 `tasks.id` 写入 `case_actions.approval_task_id`；
4. 动作置 `approval_pending`；审批通过 → `approved`，驳回 → `rejected`；
5. 审批快照只存 `tasks`；`case_actions` 只存 `approval_task_id` 与决策回调写入的
   `decided_by` / `decided_at`（业务留痕，不是待办表投影）。

> **审批声明唯一位置** = `case_action.yaml` 的 `approval:`（`table: case_actions`、
> `amount_fields: [amount]`、`decision_actions → case.approve_action / case.reject_action`）。
> `case.yaml` **不再重复声明**审批元数据；否则同一审批对象会出现两份 table/决策动作配置。
> 决策回调入参是 `case_action_id`（任务的 `doc_ref`），`case.approve_action` /
> `case.reject_action` 按该 id 定位动作。

免审时动作由系统自动置 `approved`，`decided_by='system:auto'`。

### 5.6 关闭与重开

- `resolve` 要求：所有 `disposition` 动作均为 `executed` 或 `cancelled`/`rejected`，
  且 `case_lines.qty_dispositioned` 已落定；否则 `CASE_CLOSE_BLOCKED`；
- 有效性验证**不建头字段**，统一是 `case_actions(action_group='verification',
  action_code='effectiveness_verify')`；`close_requires_verification=1` 时该动作必须 `executed`；
  `effectiveness_verify` 是内核保留动作，不受 `allowed_action_codes` 限制；
- `close_evidence_required=1` 时，关闭必须提供 `evidence_ref`：
  附件走 `attachment_links`，其他凭据走 `case_links(relation='other')`；
- `reopen`：`closed → open`，`reopen_count+1`，必须写原因；重开后保留原动作历史。
- `critical` 案件在关闭/取消时同事务释放 `holds`（`rule_key='case_critical_hold'`）。

---

## 6. 执行器注册表（Executor Registry）

### 6.1 接口

```python
@dataclass(frozen=True)
class CaseActionContext:
    data_source: Any          # 与业务写同一事务，执行器不得 commit
    case: Mapping[str, Any]
    action: Mapping[str, Any]
    line: Optional[Mapping[str, Any]]
    case_type: "CaseTypeConfig"
    actor: str

@dataclass(frozen=True)
class CaseExecutionResult:
    status: str = "executed"  # executed / pending
    external_ref: str = ""
    result: Dict[str, Any] = field(default_factory=dict)
    side_effects: Tuple[str, ...] = ()

@dataclass(frozen=True)
class CaseActionDef:
    code: str
    name: str
    action_group: str        # disposition/containment/corrective/preventive/verification/other
    qty_mode: str            # none/optional/required
    executor_key: str

class CaseActionExecutor(Protocol):
    action_code: str
    def validate(self, ctx: CaseActionContext) -> None: ...
    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult: ...
```

> **单一事实**：动作元数据（名称、分组、数量要求、执行器键）只存在于注册表
> `CaseActionDef`，不落库、不在 `case_types` 重复配置。`case_types.allowed_action_codes`
> 只引用 `code`；`case_actions.action_group` / `executor_key` 是提出时的审计快照。

注册：

```python
register_case_executor(executor, definition: CaseActionDef, case_type_code="*")
get_case_action_def(case_type_code, action_code) -> CaseActionDef | None
get_case_executor(case_type_code, action_code) -> CaseActionExecutor | None
```

约束：

- 同一 `(case_type_code, action_code)` 重复注册抛 `CASE_EXECUTOR_DUPLICATE`；
- `definition.code` 必须与 `executor.action_code` 一致，否则注册失败；
- 未知执行器 / 未注册动作 → `CASE_ACTION_NOT_SUPPORTED`；
- 执行器抛 `CaseExecutionError(code, message)` 时动作置 `failed`，保留错误码；
- 返回 `pending` 时动作置 `executing`，由外部回调 `complete_action(action_id, external_ref, result)`；
- 执行器**不得**改 `cases` / `case_lines` / `case_actions` 状态，状态由服务独占；
- 执行器必须按 `action.id` 幂等；外部重复返回既有单据而不是新建。

### 6.2 内核内置执行器

| 执行器键 | 动作 | `action_group` / `qty_mode` | 行为 |
|---|---|---|---|
| `*:accept` | 接受 | disposition / optional | 无副作用，回写 `result={"accepted": true}` |
| `*:credit_only` | 仅贷项 | disposition / optional | 只写 `case_links(relation='finance_document')` 与事件，不动库存 |
| `*:noop` | 通用空动作 | other / none | 仅留痕（确认类动作） |
| `*:effectiveness_verify` | 效果验证 | verification / none | 仅留痕；供 `close_requires_verification=1` 的闭环证据 |

其余动作由领域插件注册；未注册即 fail-closed。

---

## 7. 事件

事件名遵循 `meta/core/event_names.py` 的两段式规则（只允许一个点），全部登记进
`ALL_EVENTS`。通过 `event_outbox.enqueue_event` 与业务写**同事务**落库。

| 事件 | 触发 | 关键 payload |
|---|---|---|
| `case.opened` | Case 创建成功 | `case_id, case_no, case_type_code, source_object_type, source_object_id, severity, status, stage` |
| `case.stage_changed` | 阶段推进 | `case_id, case_no, from_stage, to_stage` |
| `case.action_proposed` | 动作提出 | `case_id, action_id, action_code, qty, amount, approval_required` |
| `case.action_approved` | 审批通过/免审 | `case_id, action_id, action_code, decided_by` |
| `case.action_executed` | 执行完成 | `case_id, action_id, action_code, qty, external_ref, side_effects` |
| `case.resolved` | 进入 resolved | `case_id, case_no, close_code` |
| `case.closed` | 进入 closed | `case_id, case_no, close_code, closed_at` |
| `case.cancelled` | 进入 cancelled | `case_id, case_no, reason` |
| `case.reopened` | 重开 | `case_id, case_no, reason, reopen_count` |
| `case.overdue` | 超期扫描 | `case_id, case_no, due_at, overdue_days, action_id?` |

幂等键：

```
case.opened:          case.opened:{case_id}
case.action_executed: case.action:{action_id}:executed
case.overdue:         case.overdue:{case_id}:{due_at}[:action:{action_id}:{action_due_at}]
```

> 统一交付原设计的 `delivery.discrepancy.detected.v1` 等三段式事件**不实现**（不符合
> `EVENT_NAME_PATTERN`）。签收差异统一发 `case.opened` / `case.action_executed`，
> 下游按 `case_type_code='DELIVERY_DISCREPANCY'` 与 `source_object_*` 订阅。

---

## 8. 错误码

| 错误码 | 场景 |
|---|---|
| `CASE_TYPE_INVALID` | 类型配置 lint 失败 |
| `CASE_TYPE_NOT_FOUND` / `CASE_TYPE_DISABLED` | 类型不存在 / 停用 |
| `CASE_NOT_FOUND` | Case 不存在 |
| `CASE_TRANSITION_INVALID` | 非法状态迁移 |
| `CASE_STAGE_INVALID` | 阶段不在配置内 |
| `CASE_STAGE_REGRESS` | 阶段回退 |
| `CASE_SOURCE_INVALID` | 来源类型不在 `source_object_types` |
| `CASE_REASON_INVALID` / `CASE_DEFECT_INVALID` | 原因/缺陷码不在类型配置的枚举值内 |
| `CASE_LINE_REQUIRED` / `CASE_LINE_INVALID` | 缺少/非法行 |
| `CASE_QTY_INVALID` / `CASE_QTY_EXCEEDED` | 数量非法 / 超守恒 |
| `CASE_ACTION_NOT_ALLOWED` | 动作不在类型允许集 |
| `CASE_ACTION_DUPLICATE` | `(case, line, reason, action, batch)` 已存在未终结动作 |
| `CASE_ACTION_NOT_SUPPORTED` | 无执行器 |
| `CASE_ACTION_STATE_INVALID` | 动作状态不允许该操作 |
| `CASE_ACTION_ALREADY_EXECUTED` | 非幂等场景的重复执行（同参数重放返回既有结果，不报错） |
| `CASE_APPROVAL_REQUIRED` / `CASE_APPROVAL_POLICY_MISSING` | 需审批但未批准 / 无策略 |
| `CASE_LIABILITY_REQUIRED` | 责任方必填但缺失 |
| `CASE_EVIDENCE_REQUIRED` | 关闭缺证据 |
| `CASE_VERIFICATION_REQUIRED` | 关闭前未验证 |
| `CASE_CLOSE_BLOCKED` | 有未完成动作 |
| `CASE_LINK_INVALID` | 链接对象非法/重复 |
| `CASE_CONFLICT` | `doc_version` 乐观锁冲突 |
| `CASE_EXECUTOR_DUPLICATE` / `CASE_EXECUTOR_FAILED` | 执行器注册重复 / 执行失败 |
| `CASE_OVERDUE_CONFIG_INVALID` | 时限配置非法 |

---

## 9. 权限与菜单

### 9.1 权限码

| 权限码 | 用途 |
|---|---|
| `case:read` | 查看 Case |
| `case:create` | 开案（含手工建案） |
| `case:update` | 修改草稿/头字段 |
| `case:delete` | 删除草稿 |
| `case:propose_action` | 提出处置/措施 |
| `case:approve_action` | 审批动作 |
| `case:execute_action` | 执行动作 |
| `case:cancel_action` | 取消动作 |
| `case:resolve` | 标记解决 |
| `case:close` | 关闭 |
| `case:reopen` | 重开 |
| `case:cancel` | 取消 Case |
| `case_type:read` / `case_type:manage` | 类型配置查看 / 管理 |

数据范围：`org_id` 走既有数据权限；无 `org_id` 的 Case 仅按租户隔离。

### 9.2 菜单

- 顶级菜单「案例中心」→ `cases` 对象列表；
- 子菜单「案例类型」→ `case_types` 配置列表；
- 迁移内按 v181/v187 的 menu reconcile 方式幂等播种：按 `name + parent_id` 查找，
  存在则复用，不存在则创建；重复执行不产生重复菜单。

---

## 10. 与既有模块的接线

| 模块 | 接线方式 | 边界 |
|---|---|---|
| `deliveries` | 签收确认检出拒收/超容差时，在同一事务内调 `case_service.open_case(...)`；头来源 `delivery`、行来源 `delivery_line` | 交付模块不写处置逻辑；Case 创建失败按配置 fail-soft 或 fail-closed（默认 fail-closed，事务回滚） |
| `reverse_policy_service` | `return_credit` / `return_to_party` 执行器调 `resolve_reverse_contract` 取方向单类型与字段映射，再经既有 BO 创建服务落单 | 内核只记录 `case_links`，`external_ref` 仅作展示投影；不复制逆向策略 |
| `inventory_adjustment` | `scrap` 执行器调库存调整原语 | 内核不写过账 |
| `holds`（`rule_hold`） | `case_service` 在 `critical` 开案、关闭/取消时**同事务**调 `case_hold_bridge` → `RuleHoldService.apply/release` | `holds` 是挂起事实的唯一来源；不写 `case_links`、不直接写表、不另造 hook 框架 |
| `claims` | 预留 `case_links(relation='claim')`；T20 实现时回填 | 本期不建索赔对象 |
| `tasks` | 审批任务挂 `doc_ref_type='case_action'`；8D/CAPA 通过 `case_types.workflow_key` 调 `workflow_engine.start_run` | 不新建任务表、不保存任务模板 JSON |
| `approval_policies` | `case_type` 决定“是否审”；`approval_policies(scope_bo='case_action', trigger_action='case_action')` 决定“谁审” | 不新建审批引擎、不在 case_types 存审批人/步骤；审批声明唯一在 `case_action.yaml` |
| `attachment` | 直接用 `attachment_links`（`target_type='case'`, `target_id=case_id`） | 不写 `case_links(relation='attachment')` |
| `enum_types` / `enum_values` | `case_types.reason_enum_type_id` / `defect_enum_type_id` 引用；`cases.reason_code` / `case_lines.defect_code` 存 `enum_values.code` | 不在 case_types 里保存原因码数组 |
| `number_sequences` | `case_types.number_sequence_id` 引用；开案取号 | 不硬编码编号规则 |
| `event_outbox` | 全部事件同事务入 outbox | 不直接发消息 |
| `service_request` | 保持服务受理单据定位；需要关联时用 `case_links(relation='service_request')` | 不替代、不合并 `service_request` |
| `sla_milestones` | **本期不复用**：现有里程碑绑定 `work_order_id`；Case 先用 `due_days/due_at` | 若后续把 SLA 泛化到任意对象，再迁移，不复制一套 SLA 引擎 |

---

## 11. T14 首个实例：`DELIVERY_DISCREPANCY`

### 11.1 类型配置（迁移种子）

| 配置项 | 值 |
|---|---|
| `code` | `DELIVERY_DISCREPANCY` |
| `domain` | `delivery` |
| `source_object_types` | `["delivery","delivery_line"]` |
| `stages` | `["triage","disposition","execution","verification"]` |
| `reason_enum_type_id` | 种子枚举 `CASE_DELIVERY_REASON`，值 `SHORT/OVER/DAMAGE/QUALITY/WRONG_ITEM/LATE/DOC_MISMATCH/OTHER` |
| `defect_enum_type_id` | 空（交付差异不细分缺陷） |
| `allowed_action_codes` | `["accept","credit_only","return_credit","replace","repair","scrap","return_to_party","backorder_create","backorder_close"]` |
| `liability_mode` | `required` |
| `liability_party_types` | `["supplier","customer","carrier","internal","insurer"]` |
| `approval_action_codes` | `["scrap"]` |
| `approval_rules` | `[{"action_code":"credit_only","min_amount":500}]` |
| `due_days` / `action_due_days` | `30` / `7` |
| `close_requires_verification` | `0`（签收差异以执行完成即闭环；可配开） |
| `number_sequence_id` | 种子序列 `CASE_NO` 的 id |
| `workflow_key` / `workflow_version` | 空 / 空（签收差异不自动建 8D 任务） |
| `status` | `active` |
| `config` | `{}`；`backorder_policy` / `tolerance_*` **只**存 `type_definitions`（v317），不在 Case 类型重复 |

> 审批**策略不播种**：审批人/步骤属组织与角色配置（`approval_policies` 的 `scope_bo='case_action'`、
> `trigger_action='case_action'`）。未配置策略时，需要审批的动作 fail-closed 抛
> `CASE_APPROVAL_POLICY_MISSING`；§11.5 第 3/4 条的审批路径由测试夹具建策略后验证。
> 迁移只播种 `case_types.approval_action_codes` / `approval_rules`（“是否审”）。

### 11.2 原 T14 设计到内核的映射

| T14 原设计 | 内核映射 |
|---|---|
| `delivery_dispositions` 表 | **不建**；`cases` + `case_lines` + `case_actions` |
| `delivery_id` / `delivery_line_id` | `cases.source_object_type='delivery'` + `case_lines.source_line_type='delivery_line'` |
| `qty` | `case_actions.qty` |
| `reason_code`（行级差异原因） | `delivery_lines.variance_reason`（唯一来源）→ `cases.reason_code` / `case_actions.reason_code` |
| `action` | `case_actions.action_code` |
| `status pending/approved/executed/cancelled` | `proposed/approved/executed/cancelled`（多 `approval_pending/rejected/failed`） |
| `return_delivery_id` | `case_actions.external_ref` + `case_links(relation='counterparty_document')` |
| `finance_ref` | `case_links(relation='finance_document')` |
| `batch_key` | `case_lines.batch_key` / `case_actions.batch_key` |
| `Σ qty ≤ rejected_qty` | `qty_affected = rejected_qty`，服务按 §5.4 校验 |
| `(line, reason, action, batch)` 唯一 | `case_actions.dedupe_key`（服务级查重，非 DB 唯一索引） |
| `scrap` 必审 | `approval_action_codes=["scrap"]` |
| `credit_only` 超阈值必审 | `approval_rules=[{"action_code":"credit_only","min_amount":500}]` |
| `backorder_policy=create/close/ask` | `type_definitions.backorder_policy`（交付类型）+ `backorder_create/backorder_close` 动作 |
| `delivery_lines.rejection_disposition` | 仅作最近一次 `executed` 动作的只读冗余，由 Case 服务回写 |
| `delivery.discrepancy.*` 三段事件 | `case.opened` / `case.action_executed`（payload 带类型与来源） |

### 11.3 领域执行器（`delivery_discrepancy`）

| 动作 | 执行器 | 复用服务 |
|---|---|---|
| `accept` | 内置 `*:accept` | 无副作用 |
| `credit_only` | 内置 `*:credit_only` | 只写财务链接 + 事件，不另注册 |
| `return_credit` | `DELIVERY_DISCREPANCY:return_credit` | `resolve_reverse_contract` + 既有 BO 创建服务（`purchase_return` / `sales_return`） |
| `replace` | `DELIVERY_DISCREPANCY:replace` | 新建正向交付单，`source_doc_id` 指向原交付 |
| `repair` | `DELIVERY_DISCREPANCY:repair` | 方向单 + 维修库位（库存原语由执行器调用） |
| `scrap` | `DELIVERY_DISCREPANCY:scrap` | `inventory_adjustment` |
| `return_to_party` | `DELIVERY_DISCREPANCY:return_to_party` | 反向交付单，不产生贷项 |
| `backorder_create` | `DELIVERY_DISCREPANCY:backorder_create` | 按 `open_qty` 新建后续交付单 |
| `backorder_close` | `DELIVERY_DISCREPANCY:backorder_close` | 余量归零，回写行 |

`backorder_create` / `backorder_close` 的 `action_group='other'`，**不参与** §5.4 的处置数量守恒；
其数量取 `open_qty = qty_affected - qty_dispositioned`，同一行同一动作由 `dedupe_key` 防重。

### 11.4 交付侧配置（独立迁移 v317）

`type_definitions` 增加 4 列（T14 原方案保留）：

- `tolerance_qty`（绝对容差）、`tolerance_pct`（百分比）、
- `backorder_policy`（`create/close/ask`）、`claim_window_days`（默认 30）。

`delivery_lines` 增加 `variance_reason`（行级差异原因，值域 = `CASE_DELIVERY_REASON`）；
这是开案 `cases.reason_code` 与动作 `reason_code` 的唯一来源，不在 Case 侧再存一份“差异类型”。

`DeliveryTypeConfig` 同步增加 4 个字段；`confirm_received` 判定：
`rejected_qty > 0` 或超出容差 → 调 `case_service.open_case(case_type='DELIVERY_DISCREPANCY', ...)`。
容差只决定「是否阻断/提示」，与处置动作解耦。

### 11.5 T14 验收（原 §34.4 八条映射）

| # | 验收 |
|---|---|
| 1 | 一行拆 6 报废 + 4 退回，两条 `case_actions`，`Σ qty=10`，守恒 |
| 2 | 重复 `execute` 只生成一张方向单，第二次返回既有 `external_ref` |
| 3 | `scrap` 未审批被拒（`CASE_APPROVAL_REQUIRED`） |
| 4 | `credit_only` 金额 600 → 进审批；100 → 自动批准 |
| 5 | `credit_only` 不产生库存事务（`side_effects` 为空） |
| 6 | 处置越界 → `CASE_QTY_EXCEEDED` |
| 7 | `backorder_create` 按 `open_qty` 生成后续单；`backorder_close` 后 `open_qty=0`；`ask` 返回 `pending_decision` |
| 8 | 事务回滚后无 Case、无动作、无 outbox 事件 |

---

## 12. 迁移 v316（内核）

### 12.1 范围

1. 建 5 张表 + 索引（DDL 与 `sync_schema --generate` 一致）；
2. 向 `number_sequences` 播种 `CASE_NO`：`CASE-{DATE:yyyymmdd}-{SEQ:4}`，`date_field='detected_date'`；
3. 向 `enum_types` / `enum_values` 播种 `CASE_DELIVERY_REASON`（8 个原因值）；
4. 向 `case_types` 播种 `DELIVERY_DISCREPANCY`（引用上面的序列 id 与枚举 id）；
5. 向 `permissions` 播种 §9.1 权限码（`INSERT OR IGNORE`）；
6. 播种菜单（幂等，父级不存在则建顶级）。

### 12.2 幂等 / 校验 / 回滚

- 全部 `CREATE TABLE/INDEX IF NOT EXISTS`；种子按唯一键查后插；
- `verify`：5 表存在、关键索引存在、`CASE_DELIVERY_REASON` 枚举及 8 个值存在、
  `DELIVERY_DISCREPANCY` 存在且引用有效的序列/枚举、权限码齐全；
- `rollback`：仅在 `cases` 为空时删表；有数据返回 `False` 并打印原因；
- 连跑两次 `migrate` 必须 `verify` 通过且无重复种子。

### 12.3 号段说明

当前最大迁移为 `v315`。v310–v314 为 T14–T21 预留，但内核先于 T14 落地，
本 spec 使用 **v316**；T14 交付容差配置使用 **v317**。不得复用已存在号段。

---

## 13. 服务与 API

新模块：

```
meta/core/case_kernel/__init__.py
meta/core/case_kernel/config.py       # CaseTypeConfig + lint
meta/core/case_kernel/lifecycle.py    # 状态/阶段/动作迁移（纯逻辑）
meta/core/case_kernel/executors.py    # Executor Registry + Context/Result
meta/core/case_kernel/events.py       # payload 构造（事件名统一登记在 meta/core/event_names.py）
meta/services/case_service.py         # 开案/加行/链接/提动作/审批/执行/解决/关闭/重开
meta/services/case_overdue_scanner.py # 超期扫描
meta/services/case_hold_bridge.py     # critical 案件挂起/释放（调 RuleHoldService）
meta/services/case_executors/delivery_discrepancy.py
meta/tests/test_case_kernel.py
meta/tests/test_case_actions.py
meta/tests/test_case_delivery_discrepancy.py
```

### 13.1 服务函数

| 函数 | 职责 | 关键校验 |
|---|---|---|
| `open_case(payload, actor)` | 建 Case + 行 + 编号 + 事件（不写来源链接） | 类型启用、来源合法、责任方要求、编号序列。编号必须事务外取；调用方已开事务时须先取号并传 `case_no` |
| `add_line(case_id, payload, actor)` | 加受影响行 | 草稿/未关闭、数量≥0 |
| `add_link(case_id, payload, actor)` | 加链接 | relation 白名单、唯一 |
| `change_stage(case_id, stage, actor)` | 推进阶段 | 只能向前、阶段在配置内 |
| `propose_action(case_id, payload, actor)` | 提处置/措施 | 动作允许、数量守恒、责任方、审批判定 |
| `decide_action(action_id, decision, actor, comment)` | 审批决策 | 任务归属、状态 `approval_pending` |
| `execute_action(action_id, actor)` | 执行 | `approved`、执行器存在、CAS 幂等 |
| `complete_action(action_id, external_ref, result)` | 异步完成 | `executing` |
| `cancel_action(action_id, reason, actor)` | 取消 | 非 `executed` |
| `resolve_case(case_id, close_code, note, actor)` | 标记解决 | 动作已完成 |
| `verify_effectiveness(case_id, evidence_ref, effective, actor)` | 建并执行 `effectiveness_verify` 动作（`action_group='verification'`） | `resolved`、证据要求 |
| `close_case(case_id, evidence_ref, actor)` | 关闭 | 验证/证据要求 |
| `reopen_case(case_id, reason, actor)` | 重开 | `closed` |
| `cancel_case(case_id, reason, actor)` | 取消 | 非终态 |
| `scan_overdue(now)` | 超期扫描 | 每记录每期限只发一次 |

### 13.2 BO Action（`bo_action_registry`）

`case.open` / `case.change_stage` / `case.propose_action` / `case.approve_action` /
`case.reject_action` / `case.execute_action` / `case.cancel_action` / `case.resolve` /
`case.verify_effectiveness` / `case.close` / `case.reopen` / `case.cancel`。

- 全部声明 `permission_required`、`idempotent`（执行类为 true）、`preconditions`；
- 审批决策动作必须在 `case_action.yaml` 的 `approval.decision_actions` 成对声明；
- API 路径沿用 `/bo/case/<id>/actions/<action>`。

---

## 14. 验收标准

1. `sync_schema --generate` 后 `--check` 零差异；
2. 迁移在临时库连跑两次幂等，`verify` 通过；
3. `test_case_kernel`：类型 lint L1–L12、状态/阶段/动作迁移、错误码；
4. `test_case_actions`：数量守恒、审批判定、幂等执行、回滚无事件；
5. `test_case_delivery_discrepancy`：§11.5 八条全过；
6. 既有交付回归（`test_delivery_transit` / `test_shipment_service` / `test_receipt_service`）
   无退化；
7. 权限码/菜单播种幂等，重复迁移无重复行；
8. **单一事实校验**：`total_qty` / `total_amount` / `qty_dispositioned` / `external_ref` /
   `delivery_lines.rejection_disposition` 不可由 API 直写（只由服务重算/投影）；
   `decided_*` 只由审批决策回调写入；`case_links` 不出现 `source/attachment/hold/related_case`。

---

## 15. 风险与不采纳

| 风险 | 处置 |
|---|---|
| 内核变成流程引擎 | 只保留固定 status + 配置 stage + 动作生命周期，不做任意图 |
| 领域逻辑渗入内核 | 所有副作用走 Executor；内核只做校验、留痕、事件 |
| 审批与现有模型双轨 | 强制复用 `approval_policies` + `tasks`，不新建审批表 |
| 事件名不合规 | 只用两段式 `case.*`，不实现三段式旧事件名 |
| 配置错误导致运行期失控 | 类型加载 fail-closed + L1–L12 lint |
| 同一事实多处存储 / 漂移 | 明确“投影字段”清单，服务同事务重算；来源/父子/附件/hold/审批决定均只保留一个事实源 |
| 交付模块强依赖 Case | 同事务同步调用，失败回滚；不影响其他 Case 类型 |

不采纳：

- CMMN 引擎 / 可视化流程设计器；
- 每行独立审批流（默认单头动作审批，必要时按动作配置）；
- 在 Case 内直接生成会计凭证；
- 为交付单独建 `delivery_dispositions`；
- 用 Case 状态表达差异类型（状态爆炸）。

---

## 16. 实施顺序

```
K1 schema + v316 迁移 + tenancy 注册 + sync_schema
K2 配置/生命周期纯逻辑 + 单测
K3 Executor Registry + 内置执行器 + 单测
K4 case_service 开案/动作/关闭 + 事件 + 单测
K5 审批/tasks 接线 + 单测
K6 超期扫描 + hold bridge + 单测
K7 T14 交付接线（v317 + 差异检测 + 7 个执行器 + 八条验收）
K8 权限/菜单/只读 UI + 全量回归 + 文档
K9 服务案例与 GRC 案例（v322 种子 + 8 执行器 + 开案钩子 + L13 lint）
K10 平台 UI 能力（available_actions / related-tasks / relations / 通用分区）
```

---

## 17. 参考来源

- SAP QM 质量通知结构（QMEL/QMFE/QMUR/QMSM/QMMA）与 Q1/Q2/Q3 类型：
  [SAP Quality Notification](https://sapbysali.app/academy/lesson/qm-notification/) ·
  [SAP QM Notification](https://www.guru99.com/es/quality-notification-sap-qm.html)
- Oracle Quality Nonconformance / CAR（内部、供应商、客户发起）：
  [Oracle Quality Implementation Guide](http://docs.oracle.com/cd/E26401_01/doc.122/e48959/T459914T466954.htm)
- Dynamics 365 SCM 不合格与处置：
  [Quality and nonconformance management overview](https://learn.microsoft.com/en-my/dynamics365/supply-chain/inventory/quality-management-processes)
- ServiceNow CSM Case Type（数据/流程/UI、stage 与 state）：
  [Case management in Customer Service Management](https://www.servicenow.com/in/standard/resource-center/data-sheet/ds-case-management-in-servicenow-customer-service-management.html)
- Epicor Kinetic NCR / DMR / 纠正措施：
  [Epicor QMS](https://www.epicor.com/en-gb/products/enterprise-resource-planning-erp/epicor-kinetic/production-management/epicor-qms/)
- ISO 9001 / CAPA 与 8D：
  [ASQ CAPA Guide](https://careers.asq.org/career-resources/on-the-job-3/capa-corrective-and-preventive-action-for-quality-engineer-2026-112) ·
  [ASQ 8D](https://asq.org/quality-resources/eight-disciplines-8d)
- CMMN 1.0（CaseFile / Stage / Task / Milestone / Sentry）：
  [OMG CMMN 1.0](https://www.omg.org/spec/CMMN/1.0/PDF)
