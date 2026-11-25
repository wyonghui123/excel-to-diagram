# 作业异常与 Case：关系、升级与边界

> 上位文档：[作业层统一对象模型](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-unified-model-2026-11-23.md) · [作业层实现规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-impl-2026-11-23.md)
> 平台 Case 内核：[case.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/case.yaml) · [case_action.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/case_action.yaml) · [case_type.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/case_type.yaml)
> 本文回答一个具体问题：**作业执行中出的问题（异常）与平台 Case、CaseAction 之间到底是什么关系，什么时候该升级，升级后谁写账。**

---

## 0. 一句话结论

**`task_exception` 是"这一单这一趟出了什么事"的执行事实；`case` 是"这件事要不要跨任务、跨单据、带责任方和闭环地追下去"的管理载体；`case_action` 是"追下去之后做什么、谁批、谁执行"。**

三层单向引用，不合并、不互相回写状态：

```
task ──1:N──> task_exception ──0..1──> case ──1:N──> case_action ──0..1──> task(审批/整改)
                    │                      │
                    └─ 现场可闭环            └─ case 头不写库存；过账由 case_action 的领域执行器完成
```

**不是所有异常都要建 case。** 绝大多数短拣、破损、空位在任务内闭环（再分配/调账/释放预留），只在 `task_exception` 留痕；只有满足升级条件时才开 case。

---

## 1. 现有对象事实（核查结论）

### 1.1 作业侧

| 对象 | 现状 | 评价 |
|---|---|---|
| `task` | 11 态（pending/ready/claimed/in_progress/blocked/waiting_approval/done/failed/cancelled/skipped/dead）；有 `retry_policy`、`fail_reason` | 已能表达"卡住/失败/重试" |
| `task_exception` | **尚未建表**，仅实现规格 §2.3 的设计 | 设计有两处需要修正（见 §1.3） |

### 1.2 平台 Case 内核（已实现）

| 对象 | 关键事实 |
|---|---|
| `cases` | 多态来源 `source_object_type + source_object_id(string 64)`；`severity(minor/major/critical)`；`status(draft/open/in_progress/resolved/closed/cancelled)`；`stage` 与 status **正交**、按 `case_types.stages` 只前进；责任方 `liability_party_type/id`；`owner_user_id`；`due_at`；`root_cause / containment_summary / close_code / resolution_note`；`reopen_count`；`parent_case_id`；`total_qty/total_amount` 为服务重算投影；`generic_api_mode: read_only`，写面只走 `CaseService` / BO Action |
| `case_lines` | 物理事实行：`item_id / qty_affected / qty_dispositioned / lot_no / serial_no / hu_no / location_id / defect_code / batch_key` |
| `case_actions` | 五组动作 `disposition / containment / corrective / preventive / verification / other`；状态 `proposed → approval_pending → approved → executing → executed`（+rejected/failed/cancelled）；`approval_task_id` 挂审批任务；`executor_key` 指向领域执行器；审批通过后可生成 `remediation` 整改任务（`case_action.yaml` 的 `remediation_task`） |
| `case_links` | 关系枚举仅 `counterparty_document / finance_document / claim / inventory_txn / service_request / work_order / other` |
| `case_types` | `domain(quality/delivery/service/audit/compliance/maintenance/generic)`、`source_object_types`（JSON 白名单）、`stages`、`allowed_action_codes`、`default_action_by_reason`、`liability_mode(none/optional/required)`、`approval_action_codes`、`approval_rules`（如 `{"action_code":"credit_only","min_amount":500}`）、`due_days / action_due_days / verification_days`、`close_requires_verification / close_evidence_required / allow_close_with_open_order`、`workflow_key`（可绑 8D/CAPA 工作流） |
| 执行器 | 内置 `accept / credit_only / noop / effectiveness_verify`；领域按 `(case_type_code, action_code)` 注册 |

**状态机是硬编码固定表**（`meta/core/case_kernel/lifecycle.py`）：

```
case:        draft → open → in_progress → resolved → closed
              open/in_progress/resolved → cancelled；closed → open 仅 reopen
case_action: proposed → approval_pending → approved → executing → executed
              approved → failed → approved（重试）
```

**结论：内核够用，缺的是"连接件"。** 平台已有案例、处置、审批、执行器、时限、责任方、8D/CAPA 工作流；缺的是①异常表到 case 的指针；②升级规则；③"case 不写账、动作才写账"的边界声明。

### 1.3 对现有 `task_exception` 设计的两处修正

| 问题 | 现状设计 | 修正 |
|---|---|---|
| 无代理主键 | 唯一键 `(task_id, seq)` | **加 `id` 自增 PK**。`case.source_object_id` 是 string(64) 多态引用，复合键要么拼字符串（`"12:1"`）要么无法反查；有 `id` 后 `source_object_type='task_exception'`、`source_object_id=str(id)` 直接成立 |
| `resolution` 必填且无 `status` | 创建即要求填写处置方式 | `resolution` 改**可空**（发生时就登记，处置后才填），新增 `status(open/escalated/resolved/cancelled)`。否则"刚发现、还没处理"无法表达 |

---

## 2. 三层分工（不许越界）

| 层 | 回答的问题 | 粒度 | 生命周期 | 写账 |
|---|---|---|---|---|
| `task_exception` | 这一趟、这个任务出了什么偏差？ | 任务内 | 随任务关闭 | 不直接写账（触发任务自身的短拣/调整流程） |
| `case` | 这是不是一个需要跨任务/跨单据追责与闭环的问题？ | 跨任务、跨单据 | 可长达数周（due_days） | **永不写账** |
| `case_action` | 要做什么处置/遏制/纠正/预防？谁批？谁执行？ | 案件内 | 提案→审批→执行 | 由 `executor_key` 对应的领域执行器过账，事务回链 `case_action` |

三条硬边界：

1. **异常不能代替 case**：异常只有任务上下文，没有责任方、没有根因、没有 CAPA、没有跨单据聚合能力。
2. **case 不能代替异常**：case 不记录"第几次拣货、期望 10 实拣 6"这种执行细节；这些留在 `task_exception`（并可由 `case_lines` 引用关键行）。
3. **case 头不能直接写库存**：所有数量后果必须落成 `case_action`，再由执行器产生 `inventory_transaction`，事务 `source_doc_type='case_action'`、`source_doc_id=case_action.id`。这样"谁批准了什么、导致了哪几笔账"可完整追溯。

---

## 3. 关系模型

### 3.1 ER

```
task 1 ──── N task_exception
                  │ 0..1（case_id）
                  ▼
                case 1 ──── N case_line（受影响物料/批次/HU/库位）
                  │ 1 ──── N case_action ──0..1──> task（审批任务 approval_task_id / 整改任务）
                  │ 1 ──── N case_link（work_order / service_request / claim / inventory_txn / 财务单）
                  └ 0..1 self（parent_case_id：复发/母子案）
```

### 3.2 基数与落点

| 关系 | 基数 | 落点 | 说明 |
|---|---|---|---|
| `task → task_exception` | 1:N | `task_exception.task_id` | 已有设计 |
| `task_exception → case` | N:0..1 | `task_exception.case_id` | **新增字段**；一个异常最多升级到一个案 |
| `case → task_exception` | 1:N（逻辑） | 反向经 `task_exception.case_id` | **不在 case 侧存异常列表**，避免双写 |
| `case → case_line` | 1:N | `case_line.case_id` | 升级时按异常的关键物料/批次/HU 建行 |
| `case → case_action` | 1:N | `case_action.case_id` | 处置/遏制/纠正/预防/验证 |
| `case_action → task` | 0..1 | `case_action.approval_task_id` | 审批走 `task`（`task_kind` 为空） |
| `case → case_link` | 1:N | `case_link.case_id` | 关联工单/服务请求/索赔/事务 |
| `case → case` | 0..1 | `parent_case_id` | 复发挂到原案 |

### 3.3 多异常聚合成一案

- **同一案可以关联多条异常**：每条异常各自写 `case_id`，指向同一个案。不需要中间表。
- `case.source_object_type / source_object_id` 只记**触发开案的那一条**异常（first trigger），它不是"全部异常的清单"，语义是"因为这条而开的案"。
- 不用 `case_link` 表达"异常→案"：`case_links.relation` **没有** `task_exception` 枚举值。若强行用 `other`，会丢失可校验性。用异常侧指针更单一。
  - 反例（禁止）：既写 `task_exception.case_id` 又写一条 `case_link(relation='other', object_type='task_exception')` —— 同一关系两处承载。

### 3.4 与 `case.source_object_types` 的关系

`case_types.source_object_types` 是可配置 JSON 白名单。要支持作业异常开案，需在对应类型（建议新建 `WMS_TASK_EXCEPTION`，`domain='quality'` 或 `generic`）里加入 `"task_exception"`。开案服务必须校验该白名单，**不能硬编码放行**。

---

## 4. 状态机与联动

### 4.1 异常侧（修正后）

```
open ──> resolved      （任务内闭环，填 resolution）
  │
  └────> escalated     （已开案，case_id 必填）
             │
             └──> resolved（案关闭后回填结论；只记结论，不改案状态）
open / escalated / resolved ──> cancelled（误报/重复登记）
```

- `escalated` 是终态中的"已移交"，异常本身不再继续处置；后续处置在 case 侧。
- 案关闭**不自动**改异常状态；需由关案钩子或人工把异常置 `resolved`（单向、可审计）。

### 4.2 案侧（平台固定，不改）

```
draft → open → in_progress → resolved → closed
closed --reopen--> open
（任意非终态 → cancelled）
```

- `stage` 与 `status` 正交：status 表达"生死"，stage 表达"走到哪一步（triage→containment→corrective→verify…）"，由 `case_types.stages` 配置。
- `resolved → closed` 可要求有效性验证（`close_requires_verification`）与证据（`close_evidence_required`）。

### 4.3 时序（升级路径）

```
1. 执行人确认任务 → 发现偏差
2. 写 task_exception(status=open) + 实际量事务（短拣三件套）
3. 命中升级规则 → 同事务/紧随开案：
     a. 建 case（source=task_exception.id, severity, case_type_code）
     b. 按异常事实建 case_line（item/qty/hu/location/defect）
     c. task_exception.status=escalated, case_id=新案
     d. 可选：自动提 containment 动作（如冻结批次/挂起 HU）
4. 案内提出 disposition 动作 → 审批（approval_task_id）→ 执行器过账
5. 案 resolved →（验证）→ closed
6. 回填 task_exception 结论（status=resolved，note）
```

**关键**：第 3 步开案与第 2 步的异常必须在**同一业务事务**内完成，避免"异常已升级但案没建"或反向的悬挂状态。

---

## 5. 升级规则（元数据驱动）

### 5.1 该升级的六类信号

| # | 信号 | 判据（可配置） | 典型场景 |
|---|---|---|---|
| G1 | **数量/金额超阈值** | 差异数量 ≥ N，或折算金额 ≥ X，或差异率 ≥ R% | 整托短拣、贵重品破损 |
| G2 | **涉及外部责任方** | `liability_party_type ∈ {supplier, customer, carrier}` 且需追偿/赔付 | 供应商短装、承运商破损 |
| G3 | **重复发生** | 同一 `(item, location, exception_type, reason_code)` 在窗口 W 天内 ≥ K 次 | 同一库位反复空位/账实不符 |
| G4 | **质量/安全/合规** | 涉及质量状态变更、批次污染、安全事件、合规留痕 | 混批、温控失效、危险品泄漏 |
| G5 | **需要跨单据修正** | 影响已发运/已开票/已完工单据，需红字或补单 | 发货后才发现错发，需冲销+重发 |
| G6 | **需要根因/CAPA/审批** | 处置需审批、需要 8D/CAPA、需要整改任务与验证 | 系统性错发、流程缺陷 |

未命中任何一条 → **留在 `task_exception` 闭环**，不建案。

### 5.2 明确"不建案"的情形（防空转）

| 情形 | 正确处理 |
|---|---|
| 短拣后现场再分配成功 | `task_exception(resolution=reallocate)`，不建案 |
| 破损后当场报废/隔离且金额低于阈值 | `resolution=adjust/return_to_stock`，不建案 |
| 空库位、标签贴错但可立即纠正 | `resolution=manual_review` + 备注，不建案 |
| 任务引擎失败（超时/异常）并重试成功 | 属 `task.failed/retry`，**不是业务异常**，不建案（见 §8） |
| 同一问题重复登记 | 命中未关闭案时**追加**到原案，不新建（见 EXP-06） |

### 5.3 `exception_policy`（P2 配置对象，草案）

不把阈值写死在服务里；按 `(task_kind, exception_type)` 配策略，`task_kind_profile` 增 `exception_policy_ref`。

| 字段 | 类型 | 说明 |
|---|---|---|
| `code` | string(40) | 唯一 |
| `task_kind` | string(40) | 适用作业类型，空=全部 |
| `exception_type` | string(30) | 适用异常类型 |
| `allowed_resolutions` | json | 允许的现场处置（reallocate/adjust/reserve_release/return_to_stock/manual_review/escalate_case） |
| `auto_resolution` | string(30) | 默认建议处置；空=人工选 |
| `require_case` | boolean | 恒需开案（如安全事件） |
| `case_type_code` | string(40) | 开案类型（`case_types.code`） |
| `case_severity` | string(20) | 开案默认严重度 |
| `escalate_qty_threshold` | number | G1 数量阈值 |
| `escalate_amount_threshold` | number | G1 金额阈值 |
| `escalate_ratio_threshold` | number | G1 差异率阈值（0–1） |
| `repeat_window_days` / `repeat_threshold` | integer | G3 重复窗口与次数 |
| `require_liability_party` | boolean | 开案必须指定责任方（对应 `liability_mode=required`） |
| `required_action_groups` | json | 开案自动要求的动作组（如 `["containment"]`） |
| `auto_containment_code` | string(40) | 自动提出的遏制动作码（如冻结批次） |
| `enabled` | boolean | 开关 |

**默认种子建议**：短拣/空位 → 不开案、只允许 reallocate/manual_review；破损 → 超金额才开案；错发 → 恒开案；HU 不符 → 先人工复核，复核不通过再开案。

---

## 6. 处置路径

### 6.1 两条路径，二选一

| 路径 | 落点 | 产出 |
|---|---|---|
| **现场闭环** | `task_exception.resolution` | 任务继续/关闭；账由任务自身事务处理 |
| **升级开案** | `task_exception.resolution='escalate_case'` + `case_id` | 案 + 行 + 动作；账由 case_action 执行器处理 |

### 6.2 短拣的正确组合（已有设计，补 case 分支）

| 分支 | 事务 | 异常 | 案 |
|---|---|---|---|
| 再分配 | 原任务实际量事务 + 新任务 | `resolution=reallocate` | 不开 |
| 调账 | `ADJ_OUT`（差异量） | `resolution=adjust` | 超阈值才开 |
| 释放预留 |  Reserve 核销/改量 | `resolution=reserve_release` | 不开 |
| 追责/系统性 | 暂不过账 | `resolution=escalate_case` | 开案，等处置动作 |

**铁律**：短拣必须"异常 + 实际量事务 + 预留核销/再分配"三件套齐全；升级开案**不能**成为"不做账"的借口——实际量事务仍要在任务确认时落。

### 6.3 case_action 过账边界

- `case_action` 只声明"要做什么"（`action_code`、`action_group`、`qty`、`amount`、责任方），不直接改余额。
- 执行时由 `executor_key` 对应执行器落 `inventory_transaction`，`source_doc_type='case_action'`、`source_doc_id=case_action.id`；金额类落财务单并经 `case_link(relation='finance_document')` 关联。
- `case.total_qty / total_amount` 是行汇总投影，**不得**作为过账依据。
- 处置动作的数量守恒：`disposition` 组的动作数量合计必须与 `case_line.qty_affected` 对得上（平台已有该口径），差额必须显式解释（`verification` 或备注）。

---

## 7. 单一事实矩阵（异常 × 案）

| # | 事实 | 唯一权威 | 投影/派生 | 禁止 |
|---|---|---|---|---|
| EC-S1 | 执行偏差 | `task_exception` | 任务视图的"异常数" | 用 `task.remark` 代替 |
| EC-S2 | 是否已升级 | `task_exception.case_id`（非空即已升级） | 案详情"来源异常" | case 侧再存异常清单 |
| EC-S3 | 升级触发依据 | `task_exception` 的不变量快照 + `exception_policy` | — | 前端传 `should_escalate` |
| EC-S4 | 问题定级与责任 | `cases.severity / liability_party_*` | 队列/超期标记 | 从异常类型反推责任方 |
| EC-S5 | 受影响物理事实 | `case_line`（升级时快照） | 汇总 `total_qty` | 每次读异常表实时算（异常可能被清理） |
| EC-S6 | 处置决策 | `case_action` | 案进度 | 在 `cases.resolution_note` 里记流水 |
| EC-S7 | 数量后果 | `inventory_transaction`（source=case_action） | 余额 | case/case_action 直接改余额 |
| EC-S8 | 审批 | `tasks`（`approval_task_id`） | `case_action.status` | case_action 存审批快照 |
| EC-S9 | 案生命周期 | `cases.status`（固定机） | 队列 | 由动作状态反推案状态 |
| EC-S10 | 案阶段 | `cases.stage`（类型配置） | 阶段指示器 | 用 status 兼任阶段 |

---

## 8. 与其他对象的边界（最容易混的七个）

| 对象/字段 | 是什么 | 与异常/case 的边界 |
|---|---|---|
| `task.fail_reason` + `task.status=failed` | **引擎级**失败（超时、异常、重试耗尽、dead letter） | 不是业务异常，不建 case；仅当失败**导致**业务偏差（如货没拣出来影响发货）时，由人/规则另记 `task_exception` |
| `task.retry_policy` | 自动重试策略 | 重试是恢复手段，不是处置；重试成功不产生异常；重试耗尽后是否开案由 `exception_policy` 决定（P2） |
| `task.status=blocked` | 等待中（缺料/等审批/等设备） | 是"暂停"不是"异常"；长期 blocked 可触发提醒，但不应自动开质量案 |
| `inspection` / `measurement_record` | 检验结果 | 不合格可直接开**质量案**（`source_object_type='inspection'`），不必先造异常；若不合格是在作业任务中发现的，则先记异常再升级，**同一个问题只开一个案** |
| `service_request` | 服务请求（客户报修/投诉） | 是"请求"不是"案"；通过 `case_link(relation='service_request')` 关联 |
| `claim` | 索赔（财务后果） | 是案的下游；通过 `case_link(relation='claim')` 关联，不替代案 |
| `work_order` | 工单（维修/生产） | 既可能是案的**处置载体**（`case_link(relation='work_order')`），也可能是案的**来源**；不要用 WO 代替案 |

补充：`case_types.workflow_key` 可绑 8D/CAPA 工作流；开案后自动生成阶段任务——这些任务走 `task` 引擎（`task_kind` 为空），**不是** `warehouse_task`。

---

## 9. 校验规则（EX-C）

| 编号 | 规则 | 落点 |
|---|---|---|
| EX-C1 | `resolution='escalate_case'` ⇒ `case_id` 必填且案存在 | 服务 |
| EX-C2 | `case_id` 非空 ⇒ `task_exception.status='escalated'`（双向一致） | 服务 |
| EX-C3 | 案的 `source_object_type='task_exception'` 时，`source_object_id` 必须等于某条异常的 `id`（字符串化） | 开案服务 |
| EX-C4 | 开案类型必须在其 `source_object_types` 白名单内含 `task_exception` | 开案服务 |
| EX-C5 | 同一 `(source_object_type, source_object_id, case_type_code)` 存在未关闭案时**禁止重复开案**，只能追加 | 开案服务 |
| EX-C6 | `case_action` 执行产生的事务必须 `source_doc_type='case_action'` 且 `source_doc_id=case_action.id` | 执行器 + 事务写入 |
| EX-C7 | 任何对象不得直接改 `inventory_balance`；案侧只能经事务 | 全局守卫 |
| EX-C8 | 短拣/破损类异常关闭前必须有 `resolution`；开案类必须先有 `case_id` | 服务 |
| EX-C9 | 案关闭不改写异常状态；异常结论回填必须显式动作并留痕 | 关案钩子 |
| EX-C10 | `task_exception` 的 `expected_qty/actual_qty` 为不可变快照，升级后不得因案处置而改写 | 写守卫 |

---

## 10. 验收标准

| 编号 | 断言 |
|---|---|
| AC-C1 | 短拣后现场再分配成功：只有 1 条异常（resolved），**没有** case |
| AC-C2 | 破损金额超阈值：异常 escalated + 同事务建案 + `case_line` 与异常物料/数量一致 + 异常 `case_id` 回填 |
| AC-C3 | 同一异常重复提交升级：不产生第二个未关闭案（EX-C5） |
| AC-C4 | 案内 disposition 动作执行后：只产生 1 笔（或 1 对）事务，`source_doc_type='case_action'`，余额只变一次 |
| AC-C5 | 案 `resolved` 但未做有效性验证且类型要求验证：`close` 被拒 |
| AC-C6 | 任务 `failed`（引擎重试耗尽）但无业务偏差：不自动产生异常、不自动开案 |
| AC-C7 | `case.source_object_type='task_exception'` 的案，反查能得到唯一异常；异常反查能得到唯一案 |

---

## 11. 分期与开放问题

### 11.1 分期

| 期 | 内容 |
|---|---|
| P1 | `task_exception` 建表（加 `id` PK、`status`、可空 `resolution`、`case_id`）；`resolution='escalate_case'`；开案走 `CaseService`；EX-C1～C5 校验 |
| P1 | 建 `WMS_TASK_EXCEPTION` 案例类型（`source_object_types=["task_exception"]`、`allowed_action_codes`、`stages`、`liability_mode`） |
| P2 | `exception_policy` 配置对象 + 自动开案/自动遏制；重复发生检测（G3）；重试耗尽转异常 |
| P2 | 案关闭自动回填异常结论；看板（按库位/物料/承运商的异常与案趋势） |

### 11.2 开放问题

| # | 问题 | 当前倾向 |
|---|---|---|
| Q1 | 一个异常是否允许升级到多个案（如同时走质量案与索赔案）？ | **不允许**；一个异常一个案，索赔/财务作为该案的 `case_link` |
| Q2 | 案能否不经异常直接由任务开出（如整单错发）？ | 可以；`source_object_type='task'`，但同一事实不得既开异常又开案 |
| Q3 | 异常被清理（任务归档）后案是否还能反查物理事实？ | 靠 `case_line` 的快照，不依赖异常表 |
| Q4 | `case_link.relation` 是否新增 `task_exception`？ | **不新增**；用异常侧 `case_id` 单一承载 |
| Q5 | 破损报废由谁过账：任务侧还是案侧？ | **案侧**（case_action 执行器）；任务侧只记实际量 |
| Q6 | 阈值按金额还是按数量？ | 两者都支持，取"或"；默认只开数量阈值，金额阈值由类型配置 |
