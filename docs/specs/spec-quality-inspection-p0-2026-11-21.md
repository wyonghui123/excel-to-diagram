# 质量检验模块设计说明（P0 实现版 v3.3）

> 版本：v3.3 · 2026-11-22（取代 v1.0/v2.0；实现方案见 §17，已采纳 §15.4 收敛与 §16 复用结论；§17.15 为字段级细化）
> 范围：**收货在线检验 + 库存临时检验** 的完整闭环；P1/P2 仅保留扩展点，不实现。
> 依据：
> - Fusion 对标：[`research-fusion-quality-2026-11-21.md`](research-fusion-quality-2026-11-21.md)
> - SAP QM 对标：[`research-sap-qm-2026-11-21.md`](research-sap-qm-2026-11-21.md)
> - 头部产品横向：[`research-qms-products-benchmark-2026-11-21.md`](research-qms-products-benchmark-2026-11-21.md)
> 定位：本平台是 ERP，走**制造执行型 QM** 路线（SAP/Fusion/Opcenter），不照搬合规 QMS（MasterControl/Reliance/Veeva）的文档、培训、审计体系。

---

## 0. 实现契约摘要（实现期只读本段）

1. **5 个新对象**：`inspection_characteristic`、`inspection_plan`、`inspection_plan_line`、`inspection`、`inspection_line`；P0 只做全检，抽样/样本字段预留不建表。
2. **状态机**：计划 `draft → approved ⇄ on_hold → obsolete`；检验 `pending → in_progress → accepted / rejected`，`pending|in_progress → cancelled`。
3. **物料状态唯一真源**：`batches.quality_status` / `serial_number.quality_status`（unrestricted / inspection / blocked）；质量模块只允许 `inspection → unrestricted|blocked`。
4. **触发点唯一**：收货写入 `ReceiptService`（`receipt` 是只读视图，写锚点 `purchase_receipt_delivery`）；物料 `inspection_required`（**P0 新增物理列**）为真时按策略建检验。生产完工入库复用同一入口（`deliveries.source_doc_type='work_order'`）。
5. **无计划策略**：`quality.inspection.no_plan_policy` = `block`（默认）/ `warn` / `skip`；`warn` 建"无计划检验单"，补计划后才能开始。
6. **判定由服务端计算**：客户端只提交 `disposition`；必填项全 pass → accepted，任一 fail → rejected。
7. **处置矩阵**：pass → `accept` → unrestricted；fail → `use_as_is`（unrestricted）/ `rework` / `scrap` / `return`（后三者 blocked）。
8. **P0 只做状态联动**：不自动过账退货/报废/返工，不建返工工单，不写库存事务。
9. **快照**：创建检验时复制计划行的检验项、目标、上下限、单位、是否必填；计划后续变更不影响在检单。
10. **幂等与并发**：`from-receipt` 按来源行+序列幂等；批次/序列行锁 + 部分唯一索引保证同一批只有一个未完结检验。
11. **拒收下游**：任一 fail 自动建 `case`（`case_type=quality`），one-per-inspection，携带来源与处置。
12. **P0 只做全检**：抽样/AQL/跳批不实现，但计划与检验单预留 `sampling_method`、`sample_size`、`sample_no` 等字段，P1 直接启用不迁移。
13. **质量闸门分层**：P0 阻断领料/消耗、发货、关批；上架与库内转移允许但状态不变；`inspection/blocked → unrestricted` 必须有 accepted 检验或 `quality.override_release` 授权（原因+议题）。
14. **不做**：WIP/资源/资产检验、动作规则引擎、UD 代码目录、SPC、CAPA/8D、电子签名、文档/培训/审计、自动报废/退货过账。
15. **平台薄改仅 4 处**：`items.inspection_required` 新增列、收货同事务建检、库存守卫按移动类型加 `require_releasable`、`status_transfer` 接质量授权（§17.11.3）。
16. **P0 不做工序检**：现有 `work_order_operation` 无报工/数量/产出对象，工序检放 P1（前置条件见 §17.12 第 5 条）。

---

## 1. 术语、取舍与边界

### 1.1 术语

| 术语 | 含义 | 本平台对象 |
|---|---|---|
| 检验项（Characteristic） | "测什么"：数据类型、目标值、规格上下限、单位 | `inspection_characteristic` |
| 检验计划（Plan） | "按什么规则检"：适用物料/供应商、优先级、检验项清单 | `inspection_plan` + `inspection_plan_line` |
| 检验单（Inspection） | 一次检验事件：来源、批次/序列、数量、结果、判定、处置 | `inspection` + `inspection_line` |
| 处置（Disposition） | 判定后的物料去向：接收/让步/返工/报废/退货 | `inspection.disposition` |
| 质量议题（Quality Issue） | 不符合的载体，P0 复用 `case` | `case`（`case_type=quality`） |
| 检验级别（Inspection Level） | 抽样策略，P0 不实现（默认全检） | P1 `inspection_level` |

### 1.2 三份研究的取舍

| 来源 | 采纳 | 不采纳（原因） |
|---|---|---|
| SAP QM | 检验批=一次检验事件；计划快照；UD 之后必须有业务后果；QIR 思想放 P1 | UD 代码目录、动态修改 DMR、任务清单多工序（P0 过重） |
| Fusion QM | 事件驱动建检验；判定与处置分离；失败自动建议题；计划 criteria | 动作规则引擎（隐式逻辑难排查）、AQL 抽样（P1） |
| Opcenter / MasterControl / Reliance / Veeva | NCR/CAPA/有效性验证的 P1 骨架；风险分级驱动审批 | 文档控制、培训、审计管理、40+ 应用套件（非 ERP 职责） |

### 1.3 P0 边界判定

- 闭环 = **计划命中 + 结果录入 + 判定 + 物料状态变化 + 失败可追溯**；缺一不算完成。
- 无计划时是否放行只由控制参数决定，前端不得自行判断。
- 检验单必须能追溯来源（收货行或手工来源），否则不允许创建。
- 非批次/序列物料：P0 允许建检验单，但**无法拦截库存**（见 D10），需在 UI 明示。

---

## 2. 现状、差距与设计原则

### 2.1 平台现状（证据）

| # | 现状 | 证据 | P0 处理 |
|---|---|---|---|
| G1 | 批次已有三值质量状态 | [batches.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/batches.yaml#L328-L346) | 复用，不新增状态值 |
| G2 | `blocked` 不允许关闭批次 | [batch_service.py](file:///d:/filework/excel-to-diagram/meta/services/batch_service.py#L139-L147) | 复用 |
| G3 | 出库守卫按质量状态拦截 | [inventory_guard_service.py](file:///d:/filework/excel-to-diagram/meta/services/inventory_guard_service.py#L198-L223) | 复用；T0 确认移库/上架 |
| G4 | 序列质量状态可自由三值流转 | [serial_number_service.py](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L835-L862) | 增加"检验单来源"守卫 |
| G5 | 收货只读视图，写入走 `purchase_receipt_delivery` | [receipt.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/receipt.yaml#L47-L53) | 触发只放 `ReceiptService` |
| G6 | 物料已有 `inspection_required` 参数位 | [item_attribute_values.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/item_attribute_values.yaml#L235) | 作为触发开关 |
| G7 | `case` 已含严重度/根因/遏制/关闭码 | [case.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/case.yaml#L233) | 复用，补 `case_type=quality` 种子 |
| G8 | 无检验相关对象 | `meta/schemas/` 无对应文件 | 本 spec 新建 |
| G9 | 库存事务类型是否含退货/报废/返工未知 | — | P0 不自动过账；列入开放问题 |

### 2.2 设计原则

1. **单一事实源**：物料可用性只看 `batches/serial_number.quality_status`，检验单不改写库存数量。
2. **快照优先**：检验单是历史事实，计划是未来规则；两者解耦。
3. **服务层唯一写入口**：状态、批次状态、议题只能由 `QualityInspectionService` 写；禁止前端或通用 CRUD 直接改。
4. **显式处置**：P0 不引入动作规则引擎；处置枚举 + 固定后果，逻辑可审计。
5. **事务内触发**：收货建检验与收货写入同事务，失败即回滚，避免"收了货没建检验"。
6. **可扩展但不预留空壳**：P1 字段（抽样、缺陷、工序）在本文只写扩展点，不提前建表。

---

## 3. 对象模型

### 3.1 对象清单

| 对象 | 表 | 类型 | 职责 | 关键唯一键 |
|---|---|---|---|---|
| `inspection_characteristic` | `inspection_characteristics` | 主数据 | 检验项定义 | `code`（组织内唯一） |
| `inspection_plan` | `inspection_plans` | 单据头 | 计划规则与适用范围 | `plan_no` |
| `inspection_plan_line` | `inspection_plan_lines` | 单据行 | 计划包含的检验项与覆盖值 | `plan_id + seq`、`plan_id + characteristic_id` |
| `inspection` | `inspections` | 单据头 | 一次检验事件与判定 | `inspection_no` |
| `inspection_line` | `inspection_lines` | 单据行 | 检验项结果与单项判定 | `inspection_id + seq`、`inspection_id + characteristic_id` |

### 3.2 关系图（ER）

```
inspection_characteristic 1 ─────< inspection_plan_line >───── 1 inspection_plan
                                                                     │ 1
                                                                     │
                                                                     ▼ N
purchase_receipt_delivery_line ──0..1──> inspection ──1──< inspection_line
batches / serial_number 1 ───────────────┘        │
                                                   └──0..1──> case（拒收议题）
```

关系规则：

| 关系 | 基数 | 删除/变更规则 |
|---|---|---|
| characteristic → plan_line | 1:N | 被引用则禁止删除，只能 `inactive` |
| plan → plan_line | 1:N | 仅 `draft` 可级联删除行；`approved/on_hold` 只读 |
| plan → inspection | 1:N | 有未完结检验时禁止 `obsolete` |
| inspection → inspection_line | 1:N | `pending` 可删行；`in_progress` 后只可改结果；判定后全只读 |
| inspection → batch/serial | N:1 | 创建后不可改绑；取消时恢复 `quality_status_before` |
| inspection → case | 1:0..1 | 拒收时创建；一条检验最多一个议题 |
| inspection → receipt line | N:1（逻辑外键） | 收货来源不可手工解绑 |

### 3.3 `inspection_characteristic`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | string(30) | 是 | 业务键；组织内唯一（全局记录 org_id 为空） |
| `name` | string(120) | 是 | 检验项名称 |
| `org_id` | integer | 否 | 空 = 全局共享 |
| `data_type` | enum | 是 | `numeric` / `text` / `boolean` / `date` |
| `uom_id` | integer | 否 | `numeric` 必填 |
| `target_value` | string(80) | 否 | 数值/文本/布尔/日期统一存字符串 |
| `lower_limit` / `upper_limit` | decimal(18,6) | 否 | 仅 `numeric` |
| `precision` | integer | 否 | 数值小数位，默认 3 |
| `is_required` | boolean | 是 | 默认 true；计划行可覆盖 |
| `status` | enum | 是 | `active` / `inactive` |
| `description` | text | 否 | 检验方法说明 |

### 3.4 `inspection_plan` / `inspection_plan_line`

头字段：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `plan_no` | string(30) | 是 | `QPL-{yyyymm}-{seq:6}`，系统生成 |
| `name` | string(160) | 是 | 计划名称 |
| `plan_type` | enum | 是 | P0：`receiving` / `inventory` |
| `org_id` | integer | 是 | 库存组织 |
| `item_id` | integer | 是 | P0 物料级；类别级 P1 |
| `supplier_id` | integer | 否 | 空 = 所有供应商 |
| `supplier_site_id` | integer | 否 | 空 = 该供应商全部地点；有值时 supplier_id 必填 |
| `priority` | integer | 是 | 默认 100，越小越优先 |
| `version` | integer | 是 | 默认 1；每次 `on_hold → approved` 递增 |
| `status` | enum | 是 | `draft` / `approved` / `on_hold` / `obsolete` |
| `effective_from` / `effective_to` | date | 否 | P0 仅展示，不参与匹配 |
| `description` | text | 否 | 备注 |

行字段：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `plan_id` | integer | 是 | 头引用 |
| `seq` | integer | 是 | 行号，从 10 开始步长 10 |
| `characteristic_id` | integer | 是 | 检验项引用 |
| `is_required` | boolean | 否 | 空 = 继承检验项 |
| `target_override` | string(80) | 否 | 空 = 用检验项 |
| `lower_override` / `upper_override` | decimal(18,6) | 否 | 空 = 用检验项 |
| `uom_id` | integer | 否 | 空 = 用检验项 |
| `remark` | text | 否 | 行说明 |

### 3.5 `inspection` / `inspection_line`

头字段：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `inspection_no` | string(30) | 是 | `QIN-{yyyymm}-{seq:6}` |
| `plan_id` | integer | 否 | `warn` 策略下可为空（待补计划） |
| `plan_type` | enum | 是 | 创建时快照 |
| `org_id` / `item_id` | integer | 是 | 组织 / 物料 |
| `batch_id` / `serial_id` | integer | 否 | 批次/序列受控时必填其一 |
| `uom_id` | integer | 否 | 数量单位 |
| `quality_status_before` | enum | 是 | 创建前物料状态（取消时恢复） |
| `source_doc_type` | enum | 是 | `receipt` / `manual` |
| `source_doc_id` / `source_line_id` | integer | 否 | `manual` 为空 |
| `source_doc_no` | string(60) | 否 | 来源单号快照，便于列表展示 |
| `supplier_id` / `supplier_site_id` | integer | 否 | 收货来源快照 |
| `received_qty` | decimal(18,6) | 是 | 来源数量（序列件为 1） |
| ~~`inspected_qty`~~ | decimal(18,6) | — | v3.2 删除：改用 `sample_size` + virtual `sampling_quantity`（见 §17.1.2） |
| `accepted_qty` / `rejected_qty` | decimal(18,6) | 否 | 判定后由服务端计算 |
| `status` | enum | 是 | `pending` / `in_progress` / `accepted` / `rejected` / `cancelled` |
| `disposition` | enum | 否 | `accept` / `use_as_is` / `rework` / `scrap` / `return` |
| `disposition_note` | text | 否 | `use_as_is` 必填 |
| `started_by` / `started_at` | integer / datetime | 否 | 开始检验 |
| `inspected_by` / `inspected_at` | integer / datetime | 否 | 判定人/时间 |
| `case_id` | integer | 否 | 拒收生成的议题 |
| `remark` | text | 否 | 备注 |

行字段：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `inspection_id` | integer | 是 | 头引用 |
| `seq` | integer | 是 | 与计划行一致 |
| `characteristic_id` | integer | 是 | 来源检验项 |
| `characteristic_code` / `characteristic_name` | string | 是 | **快照** |
| `data_type` | enum | 是 | **快照** |
| `is_required` | boolean | 是 | **快照**（计划覆盖后） |
| `target_value` / `lower_limit` / `upper_limit` | 同检验项 | 否 | **快照**（含计划覆盖值） |
| `uom_id` | integer | 否 | **快照** |
| `result_value` | string(200) | 否 | 录入值 |
| `result_state` | enum | 否 | `pass` / `fail` / `na` |
| `result_note` | text | 否 | 单项备注 |
| `recorded_by` / `recorded_at` | integer / datetime | 否 | 结果录入人/时间 |

### 3.6 索引与唯一约束

| 表 | 约束 | 说明 |
|---|---|---|
| `inspection_characteristics` | unique `(COALESCE(org_id,0), code)`；index `(status)` | 全局与组织内编码不冲突 |
| `inspection_plans` | unique `(plan_no)`；partial unique `(org_id, item_id, plan_type, COALESCE(supplier_id,0), COALESCE(supplier_site_id,0)) WHERE status='approved'`；index `(org_id, item_id, plan_type, status)` | 同范围仅一个生效计划 |
| `inspection_plan_lines` | unique `(plan_id, seq)`；unique `(plan_id, characteristic_id)` | 计划内检验项不重复 |
| `inspections` | unique `(inspection_no)`；partial unique `(batch_id) WHERE status IN ('pending','in_progress') AND batch_id IS NOT NULL`；partial unique `(serial_id) WHERE status IN ('pending','in_progress') AND serial_id IS NOT NULL`；unique `(source_doc_type, source_line_id, COALESCE(serial_id,0)) WHERE source_line_id IS NOT NULL` | 同批唯一未完结、来源幂等 |
| `inspection_lines` | unique `(inspection_id, seq)`；unique `(inspection_id, characteristic_id)` | 一行一检验项 |

### 3.7 编号规则

- 通过 `document_type` 种子注册：`scope_bo = inspection_plan / inspection`，前缀 `QPL / QIN`，重置周期 `yearly`，流水 6 位。
- 取号只在创建事务内执行；失败回滚不占号（按平台现有取号机制）。
- 计划单号与检验单号全局唯一，取消不释放。

---

## 4. 状态机与生命周期

### 4.1 检验计划

| 当前 | 动作 | 目标 | 守卫与副作用 |
|---|---|---|---|
| — | create | draft | 头必填；可暂无行 |
| draft | approve | approved | ≥1 行；检验项均 `active`；R2 通过；`version` 不变 |
| approved | hold | on_hold | 允许编辑（approved 只读） |
| on_hold | approve | approved | R2 通过；`version + 1` |
| approved / on_hold | obsolete | obsolete | 无 pending/in_progress 检验引用 |
| obsolete | approve | approved | P0 允许恢复，`version + 1`；P1 收紧为需新建 |

### 4.2 检验单

| 当前 | 动作 | 目标 | 守卫与副作用 |
|---|---|---|---|
| — | create | pending | 来源合法；批次/序列锁定；物料 → `inspection`（记录 before） |
| pending（无计划） | attach_plan | pending | 仅 `warn` 生成；补计划并快照行；已有行则拒绝 |
| pending | start | in_progress | 必须有计划且 ≥1 行；`quality_inspection:record` |
| in_progress | complete_pass | accepted | 必填项全 pass；`disposition=accept`；物料 → `unrestricted` |
| in_progress | complete_fail | rejected | 任一必填 fail；`disposition ∈ {use_as_is,rework,scrap,return}`；`use_as_is` 必填理由；建议题；按处置联动 |
| pending / in_progress | cancel | cancelled | 仅 `manual`；无结果；恢复 `quality_status_before` |
| pending（无结果） | void_for_source | cancelled | 仅收货冲销调用；恢复物料状态；内部动作，无 UI |

### 4.3 物料质量状态

| 当前 | 触发 | 目标 | 约束 |
|---|---|---|---|
| unrestricted | 创建检验 | inspection | 必须存在 pending 检验 |
| inspection | pass / use_as_is | unrestricted | 检验 accepted 或 rejected(use_as_is) |
| inspection | rework / scrap / return | blocked | 检验 rejected；处置已记录 |
| blocked | 新检验通过 | unrestricted | P0 无人工放行按钮 |

批次 `blocked` 禁止关闭、禁止出库的现有规则不变。

---

## 5. 上下游流程

### 5.1 全景

```
上游（P0）
  采购收货 ─┐
  库存手工发起 ─┼─→ 质量检验（计划 → 检验单 → 结果 → 判定/处置）
上游（P1/P2）   │
  生产报工/收货 ─┤
  销售退货 ──────┤
  库存转移/复检 ─┘
                          │
下游（P0）                ├─→ 批次/序列质量状态 → 库存守卫（出库/上架/关批）
                          ├─→ 质量议题 case（拒收）
                          └─→ 审计日志/附件
下游（P1/P2）             ├─→ CAPA / 8D / 有效性验证
                          ├─→ 供应商质量得分 / SCAR
                          └─→ 质量证书 / SPC 趋势
```

### 5.2 收货在线检验（主流程）

| 步 | 动作 | 事务/失败处理 |
|---|---|---|
| 1 | `ReceiptService` 完成收货行写入前调用 `handle_receipt_lines` | 同一 DB 事务 |
| 2 | 读取物料 `inspection_required`；false → 跳过 | 记录审计（可选） |
| 3 | `resolve_plan(org,item,receiving,supplier,site)` | 无计划 → 按策略 |
| 4 | 锁定批次（再序列），校验无未完结检验 | 冲突 → 409，整单回滚 |
| 5 | 物料 `quality_status → inspection`（记录 before） | 失败 → 回滚 |
| 6 | 创建 `inspection`（pending）+ 快照行 | 取号失败 → 回滚 |
| 7 | 返回检验单列表给收货事务 | 收货可继续 |
| 8 | 检验员 start → 录结果 → complete(disposition) | 见 6.5 |
| 9 | pass → unrestricted；fail → 按处置 | 同事务更新批次/序列 |
| 10 | fail 建 `case`，回写 `inspection.case_id` | 建案失败则判定回滚 |

### 5.3 库存临时检验

1. 质量工程师选择组织、物料、批次/序列、`inventory` 计划。
2. 服务校验：物料状态、无未完结检验、计划 approved 且类型匹配。
3. 创建 `inspection`（`source_doc_type=manual`、`quality_status_before` = 当前状态），物料 → inspection。
4. 后续同 5.2 第 8–10 步；取消时恢复原状态。

### 5.4 拒收下游（P0 / P1 分界）

```
fail
 ├─ disposition = use_as_is → 物料 unrestricted + 议题（记录偏差理由）
 ├─ disposition = rework    → 物料 blocked + 议题（P1 建返工工单）
 ├─ disposition = scrap     → 物料 blocked + 议题（P1 报废过账）
 └─ disposition = return    → 物料 blocked + 议题（P1 退货/RTV）
```

- P0 只写状态与议题；库存数量不动。
- 议题严重度：`scrap/return` → high；`rework/use_as_is` → medium。
- P1 在议题上挂 CAPA 行动项与有效性验证，关闭后回写供应商质量历史。

### 5.5 收货冲销

- 若该收货行存在 `pending` 且无结果的检验：系统调用 `void_for_source` 取消检验并恢复物料状态，再执行冲销。
- 若检验已 `in_progress` 或有结果：**禁止冲销**，返回 409 `INSPECTION_IN_PROGRESS`，由质量负责人先处理。
- 冲销后同一来源行可重新触发检验（幂等索引按未取消记录生效，取消记录保留历史）。

### 5.6 P1/P2 上游（仅预留）

| 场景 | 触发对象 | 扩展点 |
|---|---|---|
| 生产报工/收货 | `work_order_operation` | `inspection.source_doc_type` 增加 `wip`；计划增加 `operation_seq` |
| 销售退货 | 退货单行 | 新增 `return` 来源与 `return` 计划类型 |
| 库存转移 | 转移单行 | 复用 `inventory` 计划，来源类型扩展 |
| 到期复检 | 批次有效期 | 新增 `recurring` 计划类型与定时任务 |

---

## 6. 功能逻辑

### 6.1 计划匹配（`resolve_plan`）

```
候选 = plans where status='approved'
                and org_id = :org and item_id = :item and plan_type = :type
                and (supplier_id is null or supplier_id = :supplier)
                and (supplier_site_id is null or supplier_site_id = :site)
排序 = priority asc, 特异性 desc (site>supplier>通用), plan_no asc
返回 候选[0] 或 None
```

- 不做日期过滤（P0）；`effective_from/to` 仅展示。
- 多个同优先级同特异性：取 `plan_no` 最小，并写 warning 日志。
- 计划解析结果只用于创建；已在检单不回查计划。

### 6.2 触发判定

```
if not item.inspection_required: return []
plan = resolve_plan(...)
if plan is None:
    policy = control_param('quality.inspection.no_plan_policy', default='block')
    block → raise NO_INSPECTION_PLAN（收货回滚）
    skip  → audit('quality.inspection.skipped')；return []
    warn  → 创建 plan_id=null、无行的 pending 检验；物料 → inspection
```

- `warn` 模式下 `start` 被拒（`PLAN_REQUIRED`），必须先 `attach_plan`。
- 策略按组织可覆盖：键 `quality.inspection.no_plan_policy.{org_id}`，缺省回退全局。

### 6.3 快照生成

```
required = plan_line.is_required ?? characteristic.is_required
target   = plan_line.target_override ?? characteristic.target_value
lower    = plan_line.lower_override  ?? characteristic.lower_limit
upper    = plan_line.upper_override  ?? characteristic.upper_limit
uom      = plan_line.uom_id ?? characteristic.uom_id
```

- 行按 `plan_line.seq` 升序复制；`inspection_line.seq` 与之一致。
- 快照后不允许"同步计划"操作；重检必须新建检验单。

### 6.4 结果判定（逐行）

| 数据类型 | 自动判定 | 校验 |
|---|---|---|
| `numeric` | 解析 decimal；`lower≤v≤upper` → pass；越界 → fail | 解析失败 → 400 `INVALID_RESULT`；越界却标 pass → 400 `RESULT_OUT_OF_SPEC` |
| `text` | `target` 非空且等于（trim、忽略大小写）→ pass；否则 fail | 前端可选 pass/fail，最终以服务端计算为准 |
| `boolean` | 等于 `target`（默认 true）→ pass | 非法值 → 400 |
| `date` | 等于 `target`（ISO 日期）→ pass；P0 不支持日期区间 | 非法格式 → 400 |
| `na` | 仅 `is_required=false` 可用 | 必填项标 na → 400 `REQUIRED_RESULT_MISSING` |

### 6.5 判定与处置（`complete`）

```
required_lines = lines where is_required
missing = required_lines without result_state
if missing: raise RESULTS_INCOMPLETE
passed = all(result_state == 'pass' for required_lines)

if passed:
    disposition 必须为 accept
    accepted_qty = lot_qty; rejected_qty = 0
    物料 → unrestricted
else:
    disposition ∈ {use_as_is, rework, scrap, return}
    use_as_is 必须有 disposition_note
    物料 → unrestricted（use_as_is）或 blocked（其余）
    accepted_qty = lot_qty if use_as_is else 0
    rejected_qty = 0 if use_as_is else lot_qty
    校验 accepted_qty + rejected_qty == lot_qty
    创建 case（幂等）
```

- `passed` 由服务端计算，客户端不得传；避免"前端说通过"。
- 判定为终态：结果、处置、数量全部只读。
- 重复调用 `complete`：若已终态且参数一致返回当前结果；不一致 → 409 `INSPECTION_CLOSED`。

### 6.6 批次/序列联动

| 场景 | 规则 |
|---|---|
| 批次受控 | 直接更新该批次状态 |
| 序列受控 | 每个序列一张检验单；更新序列后调用 `recompute_batch_quality(batch_id)` |
| 批次+序列 | 以序列为准；批次聚合：任一 blocked → blocked；有未完结 → inspection；全部 unrestricted → unrestricted |
| 非批次/序列 | 允许建单与判定，但不改任何库存状态（D10 限制） |

锁顺序固定：**先批次、后序列**，避免死锁；`recompute` 在同一事务内完成。

### 6.7 幂等与并发

| 场景 | 机制 |
|---|---|
| 重复收货触发 | 唯一键 `(source_doc_type, source_line_id, serial_id)`；命中则返回已有检验 |
| 并发建检验 | `SELECT ... FOR UPDATE` 锁批次/序列 + 部分唯一索引；冲突转 409 |
| 重复判定 | 终态校验 + 比较 disposition；一致则幂等返回 |
| 重复建议题 | `case.source_object_type='inspection'` + `source_object_id` 唯一校验 |
| 取号并发 | 使用平台取号器（行锁/序列），不自行 `MAX+1` |

### 6.8 取消与恢复

- 手工检验取消：仅 `pending/in_progress` 且无结果；恢复 `quality_status_before`；有结果需先作废结果（P1）。
- 收货来源不允许人工取消，只能走收货冲销的内部 `void_for_source`（见 5.5）。
- 取消记录保留，不删除；`inspection_no` 不复用。

### 6.9 审计与附件

- 状态迁移、处置、批量状态变化由平台 `audit_log` 记录，不另建日志表。
- 附件复用平台附件关系（检验报告、照片），挂 `inspection` 头。
- 关键字段（结果、处置、判定人）变更需保留前后值与操作人。

---

## 7. 接口契约

### 7.1 元数据 CRUD

- 5 个对象通过 `bo_api` 通用 CRUD 暴露；新增/编辑受状态与权限守卫。
- 状态迁移在 schema 的 `rules: state_transition` 声明，服务函数放 `meta/services/quality_inspection_service.py`，动作注册处绑定。
- 计划 `approved` 后只读；修改必须 `hold → 编辑 → approve`（version+1）。

### 7.2 定制端点（`meta/api/quality_inspection_api.py`）

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/quality/inspection-plans/resolve` | `quality_plan:manage` | 预览命中计划 |
| POST | `/api/v1/quality/inspections/from-receipt` | `quality_inspection:create` | 收货行批量建检验（幂等） |
| POST | `/api/v1/quality/inspections/<id>/attach-plan` | `quality_inspection:create` | warn 模式补计划 |
| POST | `/api/v1/quality/inspections/<id>/start` | `quality_inspection:record` | 开始检验 |
| POST | `/api/v1/quality/inspections/<id>/results` | `quality_inspection:record` | 批量保存结果 |
| POST | `/api/v1/quality/inspections/<id>/complete` | `quality_inspection:complete` | 判定（仅 disposition） |
| POST | `/api/v1/quality/inspections/<id>/cancel` | `quality_inspection:cancel` | 取消手工检验 |

请求/响应示例：

```json
// POST /inspections/from-receipt
{"delivery_line_ids": [101, 102]}

// 200
{"success": true, "data": [
  {"inspection_id": 9001, "inspection_no": "QIN-202611-000001",
   "status": "pending", "quality_status_to": "inspection"}
]}

// POST /inspections/9001/results
{"lines": [
  {"line_id": 1, "result_value": "12.4", "result_note": ""},
  {"line_id": 2, "result_value": "OK"}
]}

// POST /inspections/9001/complete
{"disposition": "accept", "note": ""}

// 200
{"success": true, "data": {
  "inspection_id": 9001, "status": "accepted", "disposition": "accept",
  "quality_status_from": "inspection", "quality_status_to": "unrestricted",
  "accepted_qty": 100, "rejected_qty": 0, "case_id": null
}}
```

### 7.3 服务方法

```python
class QualityInspectionService:
    def resolve_plan(self, org_id, item_id, plan_type,
                     supplier_id=None, supplier_site_id=None) -> dict | None: ...
    def handle_receipt_lines(self, delivery_line_ids: list[int],
                             operator_id: int) -> list[dict]: ...
    def create_manual(self, org_id, item_id, plan_id, batch_id=None,
                      serial_id=None, operator_id=None) -> dict: ...
    def attach_plan(self, inspection_id: int, plan_id: int,
                    operator_id: int) -> dict: ...
    def start(self, inspection_id: int, operator_id: int) -> dict: ...
    def save_results(self, inspection_id: int, lines: list[dict],
                     operator_id: int) -> dict: ...
    def complete(self, inspection_id: int, disposition: str,
                 operator_id: int, note: str | None = None) -> dict: ...
    def cancel(self, inspection_id: int, reason: str,
               operator_id: int) -> dict: ...
    def void_for_source(self, source_doc_type: str, source_line_id: int,
                        operator_id: int) -> None: ...
```

### 7.4 与收货的钩子契约

- 调用时机：`ReceiptService` 写入收货行后、事务提交前。
- 入参：收货行 ID 列表 + 操作人；服务自行读取物料/批次/序列/供应商。
- 返回：创建的检验列表；无检验返回空列表。
- 异常：抛 `QualityInspectionError(code, message)`，收货事务回滚。
- 禁止：前端二次调用建单、视图触发器、定时补偿（P0 不做最终一致性）。

### 7.5 错误码

| 错误码 | HTTP | 场景 |
|---|---|---|
| `NO_INSPECTION_PLAN` | 400 | block 策略且无计划 |
| `PLAN_NOT_APPROVED` | 400 | 计划未生效 |
| `PLAN_REQUIRED` | 400 | warn 单未补计划就 start |
| `PLAN_DUPLICATE_APPROVED` | 409 | R2 |
| `INSPECTION_ALREADY_OPEN` | 409 | 同批/序列已有未完结检验 |
| `QUALITY_STATUS_CONFLICT` | 409 | 判定前物料不在 inspection |
| `RESULTS_INCOMPLETE` | 400 | 必填项缺结果 |
| `RESULT_OUT_OF_SPEC` | 400 | 数值越界却标 pass |
| `INVALID_RESULT` | 400 | 结果无法解析 |
| `DISPOSITION_MISMATCH` | 400 | 判定与处置不一致 |
| `INSPECTION_CLOSED` | 409 | 已终态仍修改 |
| `INSPECTION_IN_PROGRESS` | 409 | 有结果时冲销收货 |
| `SOURCE_QTY_EXCEEDED` | 400 | 实检数量大于来源数量 |

---

## 8. 守卫与不变量（R1–R12）

| # | 守卫 | 落点 | 失败行为 |
|---|---|---|---|
| R1 | 仅 approved 计划可用 | 解析/创建 | 400 `PLAN_NOT_APPROVED` |
| R2 | 同 org+item+type+supplier+site 仅一个 approved | 计划审批 | 409 `PLAN_DUPLICATE_APPROVED` |
| R3 | 同批次/序列仅一个未完结检验 | 创建 | 409 `INSPECTION_ALREADY_OPEN` |
| R4 | 判定前物料必须为 inspection | complete | 409 `QUALITY_STATUS_CONFLICT` |
| R5 | pass→accept；fail→非 accept；use_as_is 必填理由 | complete | 400 `DISPOSITION_MISMATCH` |
| R6 | 已判定检验不可改结果/处置/数量 | CRUD/服务 | 409 `INSPECTION_CLOSED` |
| R7 | blocked/inspection 禁止出库、禁止关闭批次 | 现有 guard | 现有错误码 |
| R8 | 计划变更不影响已创建检验 | 快照 | 测试覆盖 |
| R9 | 有结果/进行中的收货不可冲销 | `ReceiptService` | 409 `INSPECTION_IN_PROGRESS` |
| R10 | 取消手工检验必须恢复原状态 | cancel | 内部不变量 |
| R11 | 必填项必须有结果；na 仅限非必填 | complete | 400 `RESULTS_INCOMPLETE` |
| R12 | 检验数量不得超过来源数量 | 创建/结果 | 400 `SOURCE_QTY_EXCEEDED` |

---

## 9. 权限、菜单与 UI 逻辑

### 9.1 权限

| 权限码 | 用途 |
|---|---|
| `quality_characteristic:manage` | 检验项维护 |
| `quality_plan:manage` | 计划创建/编辑/作废 |
| `quality_plan:approve` | 审批/停用/恢复 |
| `quality_inspection:read` | 查看 |
| `quality_inspection:create` | 建单/补计划（含收货触发） |
| `quality_inspection:record` | 开始/录结果 |
| `quality_inspection:complete` | 判定 |
| `quality_inspection:cancel` | 取消手工检验 |

菜单：`/quality/characteristics`、`/quality/inspection-plans`、`/quality/inspections`。

### 9.2 UI 行为规则

| 页面 | 规则 |
|---|---|
| 检验项 | 被引用时删除按钮禁用，只能停用 |
| 计划列表 | 状态 chip；`draft/on_hold` 可编辑；`approved` 只读，操作只有 hold/obsolete |
| 计划编辑 | 行内选择检验项后自动带出目标/上下限作为占位；覆盖值可清空 |
| 检验列表 | 默认过滤 `pending/in_progress`；显示来源单号、批次/序列、物料状态 |
| 检验详情 | `pending` 只显示开始/取消；`in_progress` 可编辑结果；终态全只读 |
| 判定弹窗 | 显示逐项 pass/fail 汇总；pass 时 disposition 固定 accept；fail 时四选一，use_as_is 必填理由 |
| warn 单 | 顶部提示"未绑定计划"，开始按钮禁用，提供补计划入口 |
| 非批次/序列物料 | 显示提示"该物料未启用批次/序列，检验不拦截库存" |

---

## 10. 测试计划

| 层级 | 用例 | 断言 |
|---|---|---|
| 单元 | 计划解析：条件/优先级/特异性/无 approved/同优先级 | 唯一结果 + 排序正确 |
| 单元 | 快照：覆盖值优先于检验项；创建后改计划不影响 | 快照字段不变 |
| 单元 | 数值判定：边界值、越界、非法值；文本/布尔/日期 | pass/fail/错误码正确 |
| 单元 | 判定：全 pass、任一 fail、缺结果、必填 na | 状态与错误码正确 |
| 单元 | 处置：pass+rework、fail+accept、use_as_is 无理由 | `DISPOSITION_MISMATCH` |
| 单元 | 守卫 R2/R3/R4/R6/R12 | 对应错误码 |
| 集成 | 收货触发：required=true + 计划 → 批次 inspection + 待检单 | 状态/单据一致 |
| 集成 | no_plan_policy 三态：block 回滚、warn 建无计划单、skip 放行 | 收货结果与审计 |
| 集成 | warn 单 start 被拒 → attach_plan → 可开始 | `PLAN_REQUIRED` |
| 集成 | 判定 pass → unrestricted 可出库；fail → blocked 出库被拦 | 库存守卫生效 |
| 集成 | 序列件：逐序列判定 → 批次聚合 | 聚合状态正确 |
| 集成 | 收货冲销：无结果可冲销并恢复；有结果被拒 | R9 |
| 集成 | 幂等：重复 from-receipt / 重复 complete | 不重复建单/不报错 |
| 并发 | 两请求同时建同批检验 | 一个成功、一个 409 |
| E2E | 收货 → 检验 → 放行；收货 → 拒收 → 议题 | 页面与批次状态一致 |
| 回归 | `inventory_guard_service` / `batch_service` / `serial_number_service` | 无回归 |

测试入口：`python d:\filework\test.py --single <path>` / `--file tests/e2e/...`（禁 pytest 直跑）。

---

## 11. 任务拆分（v2.0，已被 §17.6 取代）

| 任务 | 内容 | 依赖 | 验收 |
|---|---|---|---|
| T0 | 现状钉桩：收货写入口/冲销、`inspection_required` 读取、`case_type=quality` 种子、动作注册、移库守卫、批次行锁方式、取号配置 | — | 8 条结论 + 代码位置 |
| T1 | `inspection_characteristic` schema、权限/菜单种子、迁移 | T0 | CRUD 可用；停用不影响历史 |
| T2 | `inspection_plan` + `inspection_plan_line` schema、状态机、R2、approved 只读 | T1 | 可审批；重复审批被拒；编辑受控 |
| T3 | `inspection` + `inspection_line` schema、状态机、快照、索引 | T2 | 手工检验可建、可取消 |
| T4 | `resolve_plan` + 单测 | T2 | 条件/优先级/特异性全绿 |
| T5 | start/结果判定/complete/处置/批次序列联动/R4/R5/R11/R12 | T3 | 判定与处置矩阵正确 |
| T6 | 收货钩子 + 三态策略 + 幂等 + 冲销联动 + R9 | T4/T5 | 三态与冲销验证 |
| T7 | 拒收建 `case` + 严重度 + 幂等 + `case_id` 回写 | T5 | 一检验一议题，可追溯 |
| T8 | E2E（放行/拒收/序列/冲销）+ 回归 | T6/T7 | 全绿 |

---

## 12. 关键决策与风险

| # | 决策/风险 | 结论 |
|---|---|---|
| D1 | 是否允许无计划检验 | 仅 `warn` 策略允许，且必须补计划后才能开始 |
| D2 | 判定粒度 | P0 整批；行级只记 pass/fail，不记逐样本 |
| D3 | 质量议题复用 `case` | 复用；P1 若做 8D/CAPA 再评估独立 `quality_event` |
| D4 | 收货触发落点 | 只在 `ReceiptService` 事务内；禁止前端/触发器 |
| D5 | 计划版本 | 单生效版本；hold→编辑→approve 时 version+1 |
| D6 | 上架/移库守卫 | T0 确认；未覆盖则补，否则"待检可上架"是漏洞 |
| D7 | 序列+批次并存 | 序列粒度优先，批次聚合 |
| D8 | 拒收是否自动过账 | 否；P0 记录处置 + blocked，P1 自动过账 |
| D9 | UD 代码目录 | 不引入；SAP 特有，Oracle 亦无 |
| D10 | 非批次/序列物料 | P0 可检验但不拦截库存；P1 需库存质量维度 |
| D11 | pass 由谁计算 | 服务端计算，客户端只传 disposition |
| D12 | approved 计划可否编辑 | 不可；必须 hold 后编辑并升版，避免静默变更 |

风险：
- 收货钩子若不在事务内，会出现"收货成功、检验丢失"；T0 必须先确认事务边界。
- 序列聚合若并发判定，可能出现批次状态回退；必须锁批次后重算。
- `case` 若已有质量类流程，`case_type=quality` 可能需要额外必填字段，T0 确认。

---

## 13. P1/P2 扩展预留

| 阶段 | 能力 | 扩展方式 |
|---|---|---|
| P1 | 质量事件（NCR） | 新对象 `quality_event`，1:N 关联 inspection；复用 `case` 或迁移 |
| P1 | CAPA + 有效性验证 | `capa_action` 子对象 + `effectiveness_check` 状态；关闭前置 |
| P1 | 缺陷记录 | `inspection_line.defect_code/defect_qty` + 缺陷代码目录 |
| P1 | 静态抽样 | 计划行加 `sample_size/percentage`；`sampling_quantity` 按抽样计算 |
| P1 | QIR | 新对象 `quality_info_record`（物料×供应商），覆盖计划/免检/加严 |
| P1 | WIP 检验 | `source_doc_type=wip`；计划加 `operation_seq` |
| P1 | UD 代码（可选） | `usage_decision_code` 表 + 处置映射；仅客户要求时 |
| P2 | 动态抽样 | 检验阶段 + 历史驱动升降级（SAP DMR 思路） |
| P2 | 供应商质量得分 | 由检验合格率、议题、成本聚合 |
| P2 | SPC 趋势 | 只读控制图，依赖数据采集 |
| P2 | 质量证书 | 对接发货与客户要求 |

---

## 14. 开放问题（实现前必须关闭）

- [ ] `ReceiptService` 的收货确认/冲销方法名、事务边界、行状态字段。
- [ ] `item_attribute_values.inspection_required` 的读取方式（属性表 or 物料主数据字段）。
- [ ] `case_type` 是否已有 `quality` 种子；无则在 T1 种入，并确认必填字段。
- [ ] `guard_registry` 注册自定义守卫的接口与执行顺序。
- [ ] 移库/上架是否经过 `inventory_guard_service`。
- [ ] 批次/序列行锁的现有封装（是否支持 `FOR UPDATE`）。
- [ ] `document_type` 取号种子的配置样例与重置规则。
- [ ] 库存事务是否具备退货/报废/返工类型（P1 自动过账前置）。

---

## 15. 元数据与单一事实源审视（v2.1；§17 已采纳）

### 15.1 平台能力基线（已核实）

| 能力 | 平台机制 | 证据 |
|---|---|---|
| 单据头行 | `document:` 声明 `line_object` / `line_parent_field` / `line_sequence_field` | [customer_consignment_consumption.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/customer_consignment_consumption.yaml#L412-L422) |
| 编号 | `document.numbering` + `numbering` 块（`type_definitions` + 回退序列） | 同上 L420-L422、L456-L468 |
| 状态机 | `rules: state_transition` + `validation_expression` + `side_effects(set_field now/current_user)` | 同上 L470-L505 |
| 守卫 | `guards:` 引用 `guard_registry`（参数化） | 同上 L441-L454 |
| 动作 | `ui_actions` 绑定 `action_ref` + `visible_when`；标准动作支持 `effects(transition/set/create/link/notify)` | 同上 L604+；[_standard_actions.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/_standard_actions.yaml#L18-L27) |
| 派生字段 | schema 支持 `computed` 字段与 virtual 字段 | `meta/schemas` 多处 `computed: true` |
| 控制参数 | `seeds.control_parameters` + `control_parameter_service` | 已核实服务存在 |
| 权限/菜单 | schema `seeds` 声明 | 同上 |
| 索引 | schema `indexes` 段 | 同上（是否支持 partial/表达式待 T0 验证） |

> 结论：v2.0 的 5 个对象、状态机、头行、权限、菜单均可由元数据声明；真正需要服务层的只有**跨对象联动、条件分支、并发/幂等**。

### 15.2 单一事实源：问题与修订

| # | 位置 | 问题 | 严重度 | 修订建议 |
|---|---|---|---|---|
| S1 | `inspection.case_id` + `case.source_object_*` | 同一关联存两份，可能漂移 | 高 | **删 `case_id`**；以 `case.source_object_type='inspection'` 为唯一事实，UI 用关联视图展示 |
| S2 | `inspection.accepted_qty/rejected_qty` | 可由 `inspected_qty + disposition` 推导却入库 | 中 | 标 `computed`；若审计要求快照，则写一次并 `immutable`，禁止手工编辑 |
| S3 | `inspection_line.result_state` | 数值型可由 `result_value + 上下限` 推导 | 高 | 数值型 `computed`；文本/布尔/日期保留人工值；判定后 immutable |
| S4 | `batch.quality_status`（序列受控时） | 是序列状态的聚合缓存，会被误当独立事实 | 中 | 明确"序列为真、批次为 rollup"；唯一写入口 `recompute_batch_quality`，并加对账查询 |
| S5 | `inspection.plan_type` | 与 `plan.plan_type` 重复 | 低 | 改名 `inspection_type`，语义是"触发类型"（收货/库存），不是计划副本 |
| S6 | `received_qty`、`source_doc_no`、供应商快照 | 与来源单据重复 | 低 | 保留，但声明为不可变历史快照；来源单据仍是数量真源 |
| S7 | `effective_from/to` | 存储但不参与匹配，形成"看似权威的无效配置" | 中 | P0 删除，或真正纳入解析过滤；二选一 |
| S8 | `quality_status_before` | 看似重复，实为取消恢复所需事件事实 | — | 保留，创建时写一次，`immutable` |

### 15.3 元数据驱动：问题与修订

| # | 位置 | 问题 | 修订建议 |
|---|---|---|---|
| M1 | §3.7 编号 | 写成"document_type 种子"，与平台机制不符 | 改为 `document.numbering.scope_bo` + `numbering.pattern: QPL-{DATE:yyyymm}-{SEQ:6}` |
| M2 | §3 头行 | 只描述"头-行"，未用平台声明 | 补 `document.line_object/line_parent_field/line_sequence_field`；`seq` 统一为 `line_no` 或显式声明 |
| M3 | §4 状态机 | 只写表格，未映射到 `rules` | 每条迁移写成 `state_transition` + `action_ref` + `validation_expression`；时间戳用 `side_effects.set_field` |
| M4 | §4.2 `attach_plan` | 状态不变，不是状态迁移 | 改为 business action（`ui_actions` + 端点），不要塞进 `state_transition` |
| M5 | §8 守卫 | R1–R12 全部笼统写"服务" | 分三层：元数据 `guards`（状态/行数/必填）、服务守卫（跨对象/并发）、DB 唯一索引（幂等） |
| M6 | §6.2 控制参数 | 伪代码自造 `control_param()` | 改为 `seeds.control_parameters` + `control_parameter_service`，并写明组织级键格式 |
| M7 | §9 UI | 只写页面行为，未说明声明边界 | 列表/详情/按钮用 `ui_views` + `ui_actions(visible_when)`；仅结果网格/判定弹窗做自定义组件 |
| M8 | §9.1 权限/菜单 | 未标落点 | 明确写入 schema `seeds`，不另写脚本 |
| M9 | §3.6 索引 | 使用 partial unique + `COALESCE`，平台支持未知 | T0 验证；不支持则加 `scope_key` 计算列，或降级为服务守卫 + 普通唯一索引 |
| M10 | §3.5 派生字段 | 未使用 `computed` | `accepted/rejected_qty`、数值 `result_state` 标 computed 或"服务写入 + readonly" |
| M11 | §4.2 单据语义 | 未说明是否 `posting_state` | **不设 `posting_state`**：检验单不做过账，避免触发库存过账语义 |
| M12 | §4 状态分类 | 未标 `category` | `accepted/rejected/cancelled/obsolete` 标 `terminal`，阻止终态编辑 |

### 15.4 目标结构增量（若采纳）

1. `inspection`：删 `case_id`；`plan_type → inspection_type`；`accepted_qty/rejected_qty` 改 computed 或 immutable；删 `effective_*`（若 P0 不用）。
2. `inspection_line`：增 `source_plan_line_id`（快照可追溯）；`result_state` 数值型 computed。
3. `inspection_plan`：删无效的 `effective_*`；审批唯一性优先用 `scope_key` 而非表达式索引。
4. `case`：不改结构；统一由 `case.source_object_type/id` 指回检验单。
5. 守卫表增加"落点层级"列：`metadata / service / db`，避免实现期把所有规则塞进服务。

### 15.5 审视结论

- **方向正确**：对象、状态、头行、动作、权限、菜单都能被元数据描述，未出现"为做质量模块另起一套框架"的倾向。
- **主要风险不是功能缺失，而是三处漂移源**：派生字段入库（S2/S3）、双向关联（S1）、聚合缓存被当独立事实（S4）。
- **建议先收敛再开工**：按 15.4 调整对象定义，并在 T0 增加三项验证——partial/表达式索引支持、`computed` 字段能力边界、收货事务内调用服务的方式。
- 收敛后，服务层只剩四类逻辑：计划解析、快照生成、条件判定/处置、跨对象联动；其余全部交还元数据。

---

## 16. 复用矩阵与平台化建议

### 16.1 结论

- 平台已覆盖 P0 约 **70%** 的支撑能力：单据引擎、状态机、守卫、动作、编号、权限、菜单、附件、审计、案例、通知、导入、规则参数、挂起。
- **不需要新建**：案例/措施/审批/整改任务、通知、导入、编号、权限、审计、附件。
- **真正新增**：5 张质量表 + 3 个领域服务（计划解析、检验编排、质量联动）。
- **值得平台化**的有 5 项，但 P0 只做具体实现，P1 出现第二个消费者再抽，避免过度设计。

### 16.2 可直接复用

| 能力 | 现有对象/模块 | P0 用法 | 缺口 |
|---|---|---|---|
| 批次/序列三态与可用性 | `batches` / `serial_number` + [inventory_guard_service.py](file:///d:/filework/excel-to-diagram/meta/services/inventory_guard_service.py#L193-L223) | 判定后写 `quality_status`；出库守卫沿用 | 序列→批次聚合需新增 |
| 库存事务状态维度 | `inventory_transaction.stock_status`（含 inspection） | 不新增字段 | 无 |
| 单据头行/编号/状态/守卫/动作 | [customer_consignment_consumption.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/customer_consignment_consumption.yaml#L412-L505) 范式 | 5 个 schema 声明 | 无 |
| 案例/措施/审批/整改任务/链接 | `case` + `case_line` + `case_action` + `case_link` | 拒收建 `case`；P1 CAPA 直接用 `case_action` | 需 `case_type=quality` 种子 |
| 审批引擎 | `workflow` / `workflow_run` / `task`；PO 的 `approval_status` 缓存先例 | P0 计划审批用状态+权限；P1 多级接 task | P0 不接 |
| 通知 | `notification_delivery` / `message_occurrence` + `notify` 效果 | P1 拒收通知 | P0 不做 |
| 导入导出 | `import_export_service` / `async_import_service` | 检验项/计划 Excel 导入 | 无 |
| 附件/审计 | `attachment` + `attachment_link` + `audit_log` | 检验报告/照片/留痕 | 无 |
| 规则参数 | `control_parameter` + `rule_center_view` | `no_plan_policy` | 需 seed |
| 通用挂起 | `holds` + [rule_hold_service.py](file:///d:/filework/excel-to-diagram/meta/services/rule_hold_service.py#L6-L20) | P1 议题挂起库存 | 库存守卫尚未读 holds |
| 物料检验参数 | `item_attribute_values.inspection_required` | 触发开关 | T0 确认读取方式 |
| 权限/菜单/数据范围 | `permission_resource` + schema `seeds` | 直接声明 | 无 |
| 生产工单工序 | `work_order_operation` | P1 WIP 来源 | 无 |
| 单据流 | `doc_flow_edges` / 派生 / 冲销 | **P0 不用**（检验不消耗数量） | 硬套会产生假边 |

### 16.3 需要薄适配（不能纯复用）

| 适配点 | 现状 | 改动 | 风险 |
|---|---|---|---|
| 收货触发 | `ReceiptService` 写收货行，无质量钩子 | 同事务调用 `handle_receipt_lines`，异常回滚 | T0 确认事务边界 |
| 序列→批次聚合 | 序列状态独立 | 新增 `recompute_batch_quality`（批次 rollup） | 并发判定回退 |
| 序列状态直改 | `serial_number_service` 允许三值自由流转 | 加"仅检验单可改"守卫 | 影响现有调用方 |
| 计划审批 | 平台有 task 审批 | P0 用状态+权限；P1 接 task | 避免两套审批事实 |
| 案例类型 | 无 `quality` 种子 | seed + `source_object_types: [inspection]` | 类型必填字段 |
| 无计划策略 | 无质量参数 | `seeds.control_parameters` | 组织覆盖键格式 |
| 索引 | `indexes` 段；partial/表达式支持未知 | 不支持则加 `scope_key` | T0 验证 |

### 16.4 平台化候选（按优先级）

| # | 候选 | 复用来源 | 建议阶段 | 边界 |
|---|---|---|---|---|
| P-1 | **结果评估原语**：`evaluate_result(data_type,value,spec)` + 快照/覆盖解析 | 检验判定逻辑 | P0 先放领域服务；P1 抽 `meta/core/checklist_engine.py` | 只抽纯函数，不建通用表 |
| P-2 | **来源链接统一**：`source_object_type/id` + `source_doc_no` | `case`、寄售消耗已有此模式 | P1 | 统一 helper，不新建万能关联表 |
| P-3 | **处置执行器注册**：`inventory.scrap/return/rework/release` | `case_action.executor_key` 已支持领域执行器 | P1 | 检验只发处置，执行器负责过账 |
| P-4 | **业务事件→建单注册**：收货/报工事件 → 检验单 | `workflow.trigger_kind=event` 可借鉴 | P1 | 轻量注册表，不做新流程引擎 |
| P-5 | **质量挂起**：议题/检验挂起库存，关闭后释放 | `holds` 通用挂起 | P1 | 需库存守卫接入 `active_holds` |
| P-6 | **抽样策略**：固定/百分比/AQL | 无 | P1/P2 | 作为共享主数据，服务端计算 |
| P-7 | **决策表**：处置→严重度/通知/后续动作 | `control_parameter` / 规则中心 | P1 规则变多时 | P0 固定映射即可 |
| P-8 | **父子状态聚合**：序列→批次、行→头 | 无 | P1 有第二消费者时 | 用 schema 声明 rollup，避免散落代码 |

### 16.5 不建议平台化（防止过度抽象）

1. **不建通用"质量单据"超类**：保持 `inspection` 的领域语义，避免所有模块背质量字段。
2. **不把检验套进 doc_flow**：检验不消耗数量，硬套会生成无意义边与冲销复杂度。
3. **不把所有规则交给规则引擎**：状态、守卫、必填用 schema；只有"策略参数"进配置。
4. **P0 不建通用 checklist / sampling 表**：先做具体 5 张表；等审计、保养等第二个消费者出现再抽。
5. **不自建通知/附件/审计/编号/权限**：这些平台已成熟，重复实现只会产生第二事实源。

### 16.6 对落地的影响

- T1–T3：只写 schema、seeds、迁移，**不改框架**。
- T4–T7：新增 3 个领域服务；平台侧改动仅 3 处——收货薄钩子、序列状态守卫、批次聚合。
- P-1～P-8 单独立项，**不阻塞 P0**；其中 P-3/P-5 是 P1 CAPA 的前置。
- T0 追加 4 项验证：partial/表达式索引、`holds` 能否挂批次/序列、`case_type` 种子与来源约束、计划审批是否直接接 task。

---

## 17. 实现方案 v3.0（单一事实 + 元数据驱动）

> 本段是实施唯一入口，取代 §11 的任务拆分；§15/§16 的结论已并入本段。
> 目标：**5 张新表 + 3 个领域服务 + 4 处平台薄改**（落地清单见 §17.11.3），其余交给元数据。

### 17.1 最终对象模型（P0）

#### 17.1.1 对象清单

| 对象 | 表 | 职责 | P0 不做的 |
|---|---|---|---|
| `inspection_characteristic` | `quality_inspection_characteristic` | 可复用的检验项主数据 | 测量方法/设备/SPC |
| `inspection_plan` | `quality_inspection_plan` | 检验计划头（范围/状态/版本） | 审批工作流、动作规则 |
| `inspection_plan_line` | `quality_inspection_plan_line` | 计划行（检验项+规格） | 抽样行级配置 |
| `inspection` | `quality_inspection` | 检验单头（来源/范围/判定/处置） | 过账、MRB、CAPA |
| `inspection_line` | `quality_inspection_line` | 检验结果行 | 逐样本多结果、SPC |

#### 17.1.2 关键字段（收敛后）

**`inspection_characteristic`**

`code`（唯一，全局）、`name`、`data_type`（numeric/text/boolean/date）、`uom`、`target_value`、`lower_limit`、`upper_limit`、`precision`（默认 3）、`is_required`、`severity`（critical/major/minor，P0 只做零容忍判断）、`status`（active/inactive）。P0 不设 `org_id`：检验项是全局主数据（与 `items` 同为 global），组织差异由 `inspection_plan.org_id` 承载（D1）。

**`inspection_plan`**

`plan_no`、`name`、`inspection_type`（receiving/inventory；表示触发类型，不复制来源类型）、`org_id`、`item_id`、`item_category_id`、`supplier_id`、`supplier_site_id`、`status`（draft/approved/on_hold/obsolete）、`version`、`approved_scope_key`（可空，唯一）、`approved_at/by`、`note`。

- **删除** `effective_from/to`：P0 不参与匹配，存了就是第二事实源。
- **规格继承**：`inspection_plan_line.target/lower/upper` 可空；空 = 继承 `inspection_characteristic` 默认规格，判定前快照到 `inspection_line`。
- `approved_scope_key` 在 approve 时写入、hold/obsolete 时清空；用唯一索引保证"同范围仅一个 approved"，不依赖 partial index。组成固定为 `org_id|inspection_type|item_id|item_category_id|supplier_id|supplier_site_id`，空值统一归一为 `*`。

**`inspection_plan_line`**

`plan_id`、`line_no`、`characteristic_id`、`target_value`、`lower_limit`、`upper_limit`、`uom`、`is_required`、`note`。

**`inspection`**

| 字段 | 说明 | 单一事实 |
|---|---|---|
| `inspection_no` | 单号 | `document.numbering` 生成 |
| `inspection_type` | receiving / inventory | 来源分类：由 `source_doc_type` 派生（manual 必填），写一次 |
| `source_doc_type/no/line_id` | 来源锚点 | 只读快照 |
| `source_key` | 幂等键（如 `receipt_line:{id}`） | 唯一索引 |
| `org_id/item_id/batch_id` | 范围 | 批次可空 |
| `scope_type` | batch / serial_set / receipt_line | 决定序列处理 |
| `active_scope_key` | 未完结时的唯一键 | create 写入、终态清空；唯一索引 |
| `lot_qty` | 覆盖数量（净收量） | 来源快照；可用/拒收数量的判定基数 |
| `sampling_method` | full / fixed / percentage / aql | P0 固定 full |
| `sample_size` | 样本件数 | P0 = lot_qty（全检） |
| `sampling_quantity` | 样本总数量 | virtual：`sample_size * sample_qty_per_unit` |
| `sample_qty_per_unit` | 每样本量 | P0 = 1 |
| `sample_uom` | 样本单位 | 快照 |
| `serial_disposition_mode` | lot / unit | P0 默认 lot |
| `plan_id/plan_version` | 计划快照 | 创建时写入 |
| `status` | pending/in_progress/accepted/rejected/cancelled | 状态机 |
| `result` | pass/fail | 判定时由行 `result_state` 汇总，写一次后冻结（不独立编辑） |
| `disposition` | accept/use_as_is/rework/scrap/return/pending_mrb | 处置 |
| `disposition_note` | 理由 | 非 accept 必填 |
| `quality_status_before` | 创建前状态（cancel 恢复用；void 走反向 transition） | 创建时写一次 |
| `inspection_date/started_at/ended_at` | 时间 | 元数据副作用写入 |
| `note` | 备注 | — |

- **删除** `case_id`：检验→议题只保留 `case.source_object_type/id` 单向事实。
- **删除** `posting_state`：检验不过账，避免误触发库存过账语义。
- **删除** `scope_key`（v3.2）：由 `scope_type + batch/line` 现算；`active_scope_key` 仍物理存储，仅供唯一索引。
- **删除** `inspected_qty`（v3.2）：与 virtual `sampling_quantity` 同义；报告与公式统一取后者。
- **不删除** `inspection_type`：它是"来源分类"，由 `source_doc_type` 派生（receipt/delivery→receiving，inventory→inventory，manual 必填），写一次后只读。
- `accepted_qty/rejected_qty` 不存物理列，用 virtual 字段计算（见 17.2.2）；若公式引擎不支持，T0 标记 fallback：服务写入一次并只读。
- **计划命中快照**（A3）：`plan_priority / plan_specificity_rank / matched_reason / policy_value`，建单时一次写入，之后只读；无计划时记 `policy_value = no_plan_policy` 取值，`matched_reason = 'no_plan'`。

**`inspection_line`**

`inspection_id`、`line_no`、`sample_no`（默认 1，P1 用 1..n）、`characteristic_id`、`characteristic_code/name`（快照）、`data_type`（快照）、`target_value/lower_limit/upper_limit/uom`（快照）、`is_required`、`result_value`、`result_note`、`result_state`（pass/fail，P1 逐样本时同义）、`severity`（快照）。

- 唯一键：`(inspection_id, sample_no, characteristic_id)`。
- `result_state`：数值型优先 virtual 计算；文本/布尔由服务写入；判定后通过状态守卫只读。
- **不建** `inspection_sample`：P0 全检不需要；P1 抽样时新增，`sample_no` 已预留。

#### 17.1.3 单一事实最终表

| 事实 | 唯一来源 | 禁止存第二份 |
|---|---|---|
| 物料可用性 | `batches.quality_status` / `serial_number.quality_status` | 检验单不再存"可用标记" |
| 检验↔议题 | `case.source_object_type/id` | 删除 `inspection.case_id` |
| 合格/不合格 | `inspection_line.result_state`（数值由 value+规格计算） | 不存 `is_pass` 副本 |
| 接受/拒收数量 | virtual：`lot_qty + disposition` | 不存物理列 |
| 序列化批次状态 | lot 模式：批次为主、序列复制；unit 模式：序列汇总到批次 | 两个方向互斥，不双向自动更新 |
| 计划适用性 | 计划范围字段 + `approved_scope_key` | `inspection_type` 只表示来源分类，不复制来源类型 |
| 样本数量 | `sample_size × sample_qty_per_unit` | 不重复存 `sampling_quantity` |
| 抽样序列 | `document_serial_links` | 不建重复关联表 |
| 缺陷数 | P1 逐样本结果统计 | P0 全检不存 `defect_count` |
| 单据状态 | `inspection.status` | 不存 `posting_state` |

### 17.2 元数据声明落点

#### 17.2.1 文件与块

| 文件 | 必须声明 | 说明 |
|---|---|---|
| `meta/schemas/inspection_characteristic.yaml` | fields、list/form/detail、seeds（权限/菜单） | 主数据 |
| `meta/schemas/inspection_plan.yaml` | document、states、rules、guards、numbering、indexes、seeds、list/form/detail、ui_actions | 计划头 |
| `meta/schemas/inspection_plan_line.yaml` | fields、indexes | 计划行 |
| `meta/schemas/inspection.yaml` | document、states、rules、guards、numbering、indexes、seeds、list/form/detail、ui_actions | 检验单头 |
| `meta/schemas/inspection_line.yaml` | fields、indexes | 结果行 |

seed 额外三处：

- `case` 的 `case_types` 增 `quality`（名称/严重度/关闭码沿用既有）。
- `control_parameters` 增 `quality.inspection.mode`（inherit/force_on/force_off，默认 inherit）与 `quality.inspection.no_plan_policy`（block/warn/skip，默认 block）。
- `permission_resource` 增：read/create/update/delete/submit/start/complete/cancel/override_release。

#### 17.2.2 代表性 YAML（inspection 头）

```yaml
name: inspection
label: 质量检验单
table: quality_inspection

fields:
  inspection_no:
    type: string
    max_length: 30
    required: true
    description: 检验单号
  inspection_type:
    type: string
    max_length: 20
    required: true
    enum_values:
      - {value: receiving, label: 收货检验}
      - {value: inventory, label: 库存检验}
      - {value: production, label: 完工检验}
  scope_type:
    type: string
    max_length: 20
    required: true
    enum_values:
      - {value: batch, label: 批次}
      - {value: serial_set, label: 序列集合}
      - {value: receipt_line, label: 收货行}
  status:
    type: string
    max_length: 20
    required: true
    default: pending
    enum_values:
      - {value: pending, label: 待检, is_initial: true}
      - {value: in_progress, label: 检验中}
      - {value: accepted, label: 已接收}
      - {value: rejected, label: 已拒收}
      - {value: cancelled, label: 已取消}
  disposition:
    type: string
    max_length: 20
    enum_values:
      - {value: accept, label: 接收}
      - {value: use_as_is, label: 让步接收}
      - {value: rework, label: 返工}
      - {value: scrap, label: 报废}
      - {value: return, label: 退货}
      - {value: pending_mrb, label: 待 MRB}
  sample_size:
    type: number
    required: true
  sample_qty_per_unit:
    type: number
    default: 1
  sampling_quantity:
    type: number
    db_column: null
    computed: true
    semantics: {virtual: true}
    computation:
      type: formula
      formula: "sample_size * sample_qty_per_unit"
  accepted_qty:
    type: number
    db_column: null
    computed: true
    semantics: {virtual: true}
    computation:
      type: formula
      formula: "lot_qty if disposition == 'accept' or disposition == 'use_as_is' else 0"
  rejected_qty:
    type: number
    db_column: null
    computed: true
    semantics: {virtual: true}
    computation:
      type: formula
      formula: "lot_qty if disposition in ('rework', 'scrap', 'return', 'pending_mrb') else 0"

document:
  number_field: inspection_no
  business_date_field: inspection_date
  state_field: status
  line_object: inspection_line
  line_parent_field: inspection_id
  line_sequence_field: line_no

# 取号：与 receipt / transfer_order 同口径（单据类型 → number_sequence）
numbering:
  no_field: inspection_no
  date_field: inspection_date
  type_table: type_definitions

states:
  - {code: pending, label: 待检, category: initial, seq: 10}
  - {code: in_progress, label: 检验中, category: normal, seq: 20}
  - {code: accepted, label: 已接收, category: terminal, seq: 30}
  - {code: rejected, label: 已拒收, category: terminal, seq: 40}
  - {code: cancelled, label: 已取消, category: terminal, seq: 90}

rules:
  state_transition:
    - name: start_inspection
      action_ref: start
      state_field: status
      from_states: [pending]
      to_state: in_progress
      validation_expression: "plan_id IS NOT NULL"
      side_effects:
        - {type: set_field, field: started_at, value: now}
        - {type: set_field, field: started_by, value: current_user}
    - name: complete_accepted
      action_ref: complete
      state_field: status
      from_states: [in_progress]
      to_state: accepted
      validation_expression: "result = 'pass'"
      side_effects:
        - {type: set_field, field: ended_at, value: now}
        - {type: set_field, field: ended_by, value: current_user}
    - name: complete_rejected
      action_ref: complete
      state_field: status
      from_states: [in_progress]
      to_state: rejected
      validation_expression: "result = 'fail'"
      side_effects:
        - {type: set_field, field: ended_at, value: now}
        - {type: set_field, field: ended_by, value: current_user}
    - name: cancel_inspection
      action_ref: cancel
      state_field: status
      from_states: [pending, in_progress]
      to_state: cancelled
      validation_expression: "1 = 1"
      side_effects:
        - {type: set_field, field: ended_at, value: now}

indexes:
  - name: uq_inspection_source
    fields: [source_key]
    unique: true
  - name: uq_inspection_active_scope
    fields: [active_scope_key]
    unique: true

ui_actions:
  start: {label: 开始, visible_when: "status == 'pending'"}
  complete: {label: 判定, visible_when: "status == 'in_progress'"}
  cancel: {label: 取消, visible_when: "status == 'pending' or status == 'in_progress'"}
```

#### 17.2.3 守卫分层

| 层 | 规则 | 例子 |
|---|---|---|
| 元数据 `guards` | 简单、单表、字段级 | 非 accept 处置必填 `disposition_note`；计划审批必填 `approved_scope_key` |
| 服务守卫 | 跨表、跨对象、条件判定 | 至少一行；计划已批准；判定与处置矩阵；序列范围闭合；同批唯一未完结 |
| DB 唯一索引 | 并发兜底 | `source_key`、`active_scope_key`、`approved_scope_key`、`(inspection_id, sample_no, characteristic_id)` |

**不要把 12 条 R 规则全塞进服务**：元数据能表达的（必填、状态转移、按钮可见性）不要写 Python。

### 17.3 服务层实现

#### 17.3.1 新服务

```python
# meta/services/quality_inspection_service.py
class QualityInspectionService:
    def resolve_plan(self, *, org_id, item_id, batch_id, supplier_id, supplier_site_id, inspection_type): ...
    def create_from_receipt(self, *, receipt_id, user_id): ...
    def create_manual(self, *, item_id, org_id, batch_id, scope_type, lot_qty, plan_id, user_id): ...
    def start(self, inspection_id, user_id): ...
    def save_results(self, inspection_id, lines, user_id): ...
    def complete(self, inspection_id, disposition, note, user_id): ...
    def cancel(self, inspection_id, reason, user_id): ...
    def attach_plan(self, inspection_id, plan_id, user_id): ...
    def void_for_source(self, source_doc_type, source_doc_id, user_id): ...

# meta/services/quality_decision.py（纯函数，可单测）
def evaluate_result(data_type, value, target, lower, upper) -> str: ...
def evaluate_inspection(lines, disposition) -> tuple[str, dict]: ...

# meta/services/quality_gate_service.py
def assert_quality_releasable(*, batch_id=None, serial_id=None, action: str): ...
def assert_status_transfer_allowed(*, from_status, to_status, reason, user_id): ...
```

#### 17.3.2 事务与锁

- `create_from_receipt`：与收货确认**同一事务**；失败回滚收货。
- 锁顺序：`inspection → batch → serials`；`serial` 按 `serial_no` 升序批量锁，避免死锁。
- `active_scope_key` 与 `source_key` 由服务写入；终态清空 `active_scope_key`。
- 幂等：先查 `source_key`；命中且未取消 → 返回原单。
- 冲销：`void_for_source` 仅允许无结果/未判定；有结果 → `QUALITY_INSPECTION_HAS_RESULT`。

#### 17.3.3 接口

| 方法 | 路径 | 权限 |
|---|---|---|
| POST | `/api/v1/quality/inspections/from-receipt` | `quality.inspection.create` |
| POST | `/api/v1/quality/inspections` | `quality.inspection.create` |
| POST | `/api/v1/quality/inspections/{id}/start` | `quality.inspection.start` |
| PUT | `/api/v1/quality/inspections/{id}/results` | `quality.inspection.update` |
| POST | `/api/v1/quality/inspections/{id}/complete` | `quality.inspection.complete` |
| POST | `/api/v1/quality/inspections/{id}/cancel` | `quality.inspection.cancel` |
| POST | `/api/v1/quality/inspections/{id}/attach-plan` | `quality.inspection.update` |
| POST | `/api/v1/quality/inspections/void-for-source` | `quality.inspection.override_release` |

### 17.4 关键流程

#### 17.4.1 收货建检

```python
def create_from_receipt(receipt_id):
    with transaction():
        for line in receipt_lines(receipt_id):
            if not inspection_required(line.item_id):
                continue
            net_qty = line.qty_received - line.qty_rejected
            if net_qty <= 0:
                continue
            plan = resolve_plan(...)
            if plan is None:
                policy = control_param("quality.inspection.no_plan_policy")
                if policy == "skip":
                    audit_skip(line, "no_plan"); skipped.append(line.id); continue
                if policy == "block":
                    raise QualityError("NO_INSPECTION_PLAN")
                # warn: 建无计划单，start 前必须 attach_plan
            assert no_active_inspection(scope)
            lock_batch_and_serials(scope)
            freeze_scope(scope)  # batch/serial -> inspection
            inspection = insert_inspection(..., lot_qty=net_qty, sample_size=net_qty,
                                           sampling_method="full")
            snapshot_plan_lines(inspection, plan)
            link_serials(inspection, scope_serials)
```

#### 17.4.2 判定与处置

```python
def complete(inspection_id, disposition, note):
    with transaction():
        insp = lock(inspection_id)
        assert insp.status == "in_progress"
        result = evaluate_lines(insp.lines)          # pass / fail
        assert_valid_disposition(result, disposition) # pass→accept；fail→use_as_is/rework/scrap/return/pending_mrb
        if disposition != "accept":
            assert note
        lock_batch_and_serials(insp)
        if insp.serial_disposition_mode == "lot":
            set_all_serials(insp.scope_serials, "unrestricted" if result == "pass" else "blocked")
            recompute_batch_quality(insp.batch_id)
        else:
            set_only_sampled_serials(...)  # P1
        if result == "fail":
            create_case_once(insp, disposition, note)
        end_inspection(insp, result, disposition)
```

#### 17.4.3 质量闸门

```python
def assert_quality_releasable(batch_id=None, serial_id=None, action):
    status = current_quality_status(batch_id, serial_id)
    if status != "unrestricted":
        raise QualityError("QUALITY_HOLD", status=status, action=action)

def assert_status_transfer_allowed(from_status, to_status, reason, user_id):
    if from_status in ("inspection", "blocked") and to_status == "unrestricted":
        if has_accepted_inspection(...):
            return
        if not has_permission(user_id, "quality.inspection.override_release"):
            raise QualityError("QUALITY_OVERRIDE_FORBIDDEN")
        if not reason:
            raise QualityError("QUALITY_OVERRIDE_REASON_REQUIRED")
        create_case_once(..., type="override_release")
```

闸门落点：

| 交易 | P0 行为 | 落点 |
|---|---|---|
| 领料/消耗 | `inspection/blocked` 阻断 | 现有库存守卫 |
| 发货 | 阻断 | 发货守卫 |
| 关批 | 阻断 | `batch close` 服务 |
| 上架 | 允许，状态不变 | 不拦 |
| 库内转移 | 允许，状态不变 | 不拦 |
| 状态转可用 | 需 accepted 或授权 | `inventory_adjustment.status_transfer` |
| 盘点 | 允许 | 不拦 |

### 17.5 抽样预留（P0 只做全检）

| 层 | P0 字段 | P1 扩展 |
|---|---|---|
| 计划 | `sampling_method=full`、`sample_qty_per_unit=1` | fixed/percentage/aql、`aql`、`inspection_level`、`Ac/Re` |
| 检验单 | `sample_size`、`sampling_quantity`（virtual） | `sampling_method` 快照、`skip_lot_*` |
| 检验行 | `sample_no` 默认 1 | 1..n + `defect_flag` |
| 序列 | `document_serial_links` 全量范围 | 样本序列 `sample_no`、逐序列结果 |
| 样本对象 | 不建 | `inspection_sample` |

**P0 规则**：`sampling_method != full` 直接拒绝（`QUALITY_SAMPLING_NOT_SUPPORTED`），防止半成品状态。

### 17.6 任务重构（取代 §11）

| 任务 | 交付 | 关键文件 | 验收 |
|---|---|---|---|
| **T0** | 现状钉桩（16 项） | 无代码 | 16 条结论 + 行号；关闭 §17.9 的 6 个与 §17.12 的 4 个问题 |
| **T1** | 检验项主数据 | `inspection_characteristic.yaml` + seeds | CRUD/停用/权限/菜单 |
| **T2** | 检验计划 | plan/plan_line schema、状态机、`approved_scope_key` | 同范围仅一 approved；hold→approve 版本+1 |
| **T3** | 检验单与结果 | inspection/line schema、编号、快照、`active_scope_key` | 建单/保存/只读/幂等 |
| **T4** | 计划解析 | `quality_inspection_service.resolve_plan` | 优先级/特异性/无计划三策略 |
| **T5** | 判定与处置 | `quality_decision.py` + complete | pass/fail 矩阵、必填理由、错误码 |
| **T6** | 批次/序列联动 | `recompute_batch_quality`、序列冻结/释放 | 全序列冻结、rollup、并发唯一 |
| **T7** | 收货接入 | receipt 薄钩子、冲销 | 同事务、净收量、回滚、幂等 |
| **T8** | 议题联动 | `create_case_once` + `case_type=quality` seed | one-per-inspection、来源可查 |
| **T9** | 质量闸门 | `quality_gate_service` + 3 处钩子 | 领料/发货/关批阻断；转可用授权 |
| **T10** | E2E 与回归 | `tests/e2e/test_quality_inspection_e2e.py` | 主链 + 负例 + 并发 + 冲销 |

### 17.7 测试矩阵

| # | 场景 | 期望 |
|---|---|---|
| 1 | 计划 CRUD/审批/版本 | 状态正确、唯一约束生效 |
| 2 | 同范围重复审批 | 409 |
| 3 | 无计划 block/warn/skip | 回滚/无计划单/跳过记录 |
| 4 | pass + accept | 批次/序列 unrestricted，无 case |
| 5 | fail + rework/scrap/return | blocked + case + 理由必填 |
| 6 | pass + rework | 409（矩阵不符） |
| 7 | 序列化批次建单 | 全部序列 inspection；未抽序列不可发 |
| 8 | 判定后改结果 | 409 |
| 9 | 重复 from-receipt | 返回原单，不重复冻结 |
| 10 | 并发建单 | 唯一索引兜底，一方 409 |
| 11 | 收货冲销（无结果） | 恢复原状态；有结果则拒绝 |
| 12 | 手工转可用无授权 | 403；有授权无理由 400 |
| 13 | 领料/发货/关批 | inspection/blocked 全部阻断 |
| 14 | 上架/库内转移 | 允许，状态不变 |
| 15 | 抽样方法非 full | 400 `QUALITY_SAMPLING_NOT_SUPPORTED` |

### 17.8 单一事实/元数据检查清单（合并前逐条）

- [ ] 没有 `inspection.case_id`，只有 `case.source_object_*`。
- [ ] `accepted_qty/rejected_qty/sampling_quantity` 是 virtual，或有 fallback 说明。
- [ ] `result_state` 数值型优先计算；文本/布尔只写一次。
- [ ] 序列化批次状态由 rollup 写入，无第二写入口。
- [ ] `inspection_type` 不复制来源类型；来源用 `source_doc_type`。
- [ ] 计划无 `effective_from/to` 闲置字段。
- [ ] 检验无 `posting_state`。
- [ ] 编号走 `document.numbering`，无自建取号。
- [ ] 状态/必填/按钮可见性优先用 schema，不写重复服务逻辑。
- [ ] 唯一约束用 `source_key/active_scope_key/approved_scope_key`，不依赖 partial index。
- [ ] 权限/菜单在 seeds，不在前端硬编码。
- [ ] 质量闸门只在库存守卫/调整服务，不散落到业务模块。

### 17.9 实现前必须关闭（6 个）

1. 收货行 `qty_rejected` 与检验拒收是否按"毛收/净收"拆分？默认按净收量，需业务确认。
2. `inventory_adjustment.status_transfer` 的授权字段：用现有 `reason_code` 还是新增 `quality_override_reason`？
3. 公式引擎是否支持 `IF`、比较、乘法、`IS NULL`？不支持则 `accepted_qty` 走服务写入。
4. `document_serial_links` 的 `line_id` 能否挂检验单头？不能则 P0 用检验行挂载。
5. `case_types=quality` 的必填字段/关闭码是否齐全？缺则 T0 补 seed。
6. 序列化物料默认 `lot` 还是 `unit` 判定？建议 `lot`，需业务确认。

### 17.10 T0 钉桩清单（16 项）

1. 收货写入口/事务边界/冲销路径。
2. `inspection_required` **不存在**：确认新增物理列的 DDL/迁移路径与默认值（A1）。
3. `case_type=quality` 种子与来源字段。
4. 序列 `quality_status` 写入点与现有守卫。
5. 批次/序列行锁 API 与锁顺序。
6. 单据取号配置与 `document.numbering`。
7. 公式引擎能力（IF/比较/乘法/NULL）。
8. 可空唯一键行为（`source_key/active_scope_key/approved_scope_key`）。
9. `document_serial_links` 挂头还是挂行。
10. `inventory_adjustment` 的 `reason_code`/权限/冲销。
11. `holds` 是否可挂批次/序列，守卫是否读取。
12. `control_parameters` 读取方式与缓存。
13. `deliveries`/`receipts` 视图的物理 id 同一性（收货视图 id = `deliveries.id`）。
14. `inventory_balance.stock_status` 桶与 `batches.quality_status` 的写入/同步路径。
15. `inventory_guard_service.resolve_batch` 只拦 `blocked`、不拦 `inspection` 的现状（`inventory_guard_service.py:213-224`）。
16. 跨组织调拨时批次按 `batch_no` 重建是否复制 `quality_status`（`handling_unit_service.py:1574-1624`）。

> T0 全部只读，不改代码；结论回填本段后再进 T1。
> 实现期新增的 T0-17..25 结论见 §17.15.13 与 §17.15.16：全部闭环，其中 T0-19（取号 fallback）
> 与 T0-21（无 `updated_at` 物理列）带明确 fallback 已落代码。

### 17.11 流程入口与平台薄改（A1–A9 回填）

> 依据：`research-process-entry-rules-2026-11-22.md`、`research-quality-flow-delivery-relations-2026-11-22.md`。

#### 17.11.1 入口选择（不新增第七套规则引擎）

| 环节 | 采用 | 明确不用 |
|---|---|---|
| 收货建检 | `ReceiptService` **同事务**直钩 + item 标志 + 计划范围 + 控制参数 | workflow event（异步扫描，破坏回滚） |
| 计划匹配 | 领域表 `inspection_plan`（scope + priority + 具体度） | 通用规则引擎 / 控制参数 |
| 无计划策略 | `control_parameter.quality.inspection.no_plan_policy` | 硬编码 |
| 计划审批 | P0 状态 + 权限；P1 复用 `approval_policy` | 自建审批表 |
| 拒收后动作 | P1 workflow event / notification / integration_route | 检验服务内硬编码 |
| 冻结 | P0 只写 `batches/serial_number.quality_status`；P1 再引入 `holds` | 双写 `hold_state` |
| 计划可解释性 | P1 规则中心 source adapter | P0 发布流（只支持 control_parameter/line_type） |

#### 17.11.2 A1–A9 决策

| # | 决策 | 落地 |
|---|---|---|
| A1 | `items` 新增物理列 `inspection_required`（boolean，默认 0），只作**物料默认值** | `items.yaml` + 迁移；组织/物料组覆盖走 A9；单物料例外 P1 才走 EAV |
| A2 | 计划匹配写死 `priority ASC, specificity_rank ASC, version DESC, id ASC` | `resolve_plan`；不引用其他规则族的排序常量 |
| A3 | 检验单快照 `plan_priority / plan_specificity_rank / matched_reason / policy_value` | 建单时一次写入，之后只读 |
| A4 | 收货建检与收货过账同一事务；**不**用 workflow event | `ReceiptService.post` 内调用 |
| A5 | `no_plan_policy` 用 `control_parameter`（org + item_group） | seed：block/warn/skip，无命中默认 `block` |
| A6 | P0 不接规则中心；P1 再注册 trace/simulate adapter | 不新增 source |
| A7 | 冻结只写 `quality_status`；`holds` 留 P1 | 避免双事实 |
| A8 | 计划不引入未参与匹配的 `effective_from/to` | 保持删除 |
| A9 | 控制属性分三层：物料默认（`items` 列）→ 组织/物料组策略（`control_parameter.quality.inspection.mode` = inherit/force_on/force_off）→ 单物料例外（EAV，P1） | 解析顺序见 §17.11.5；最终值与来源快照到检验单 |

`items.inspection_required` 语义分层（禁止混用）：

- `inspection_required`：是否必须检验（物料内在要求）。
- `inspection_plan`：怎么检（检验项/规格/范围）。
- `no_plan_policy`：没有计划时怎么办（block/warn/skip）。
- `require_on_receipt` **不是**质量标志，只是序列录入要求。

#### 17.11.3 平台薄改落点（仅 4 处）

| 文件 | 改动 | 约束 |
|---|---|---|
| `meta/schemas/items.yaml` | 增 `inspection_required` 列 | 默认 0，可索引 |
| `meta/services/receipt_service.py` | 过账事务内建检；冲销调用 `void_for_source` | 幂等键 `receipt_line:{id}`；失败回滚收货 |
| `meta/services/inventory_guard_service.py` | 出库闸门由"仅 `blocked`"扩为 `inspection + blocked` | 报废/盘亏/状态转移仍放行（`allow_blocked` 语义保持） |
| `meta/services/inventory_adjustment_service.py` | `status_transfer` 接 `assert_status_transfer_allowed` | 需授权 + 理由 + case |

#### 17.11.4 与交付/库存对象的关系（摘要）

- `deliveries` 是入库/出库/调拨的**唯一物理表**；`receipt` 是视图（`receipt.yaml:50-90`），物理 id 与 `deliveries.id` 相同。
- 检验单来源统一记 `source_doc_type`（`receipt` / `delivery` / `inventory` / `manual`）+ 物理 id；生产完工仍记 `receipt`，业务来源由 `deliveries.source_doc_type='work_order'` 追溯，不另造枚举。
- 数量唯一真相是 `inventory_transactions`；可用性桶是 `inventory_balance.stock_status`；批次质量是 `batches.quality_status`。
- 三者关系与闸门矩阵见 `research-quality-flow-delivery-relations-2026-11-22.md`。

#### 17.11.5 控制属性分层与解析顺序（A9）

| 层 | 放哪 | 粒度 | 依据 |
|---|---|---|---|
| 物料固有 | `items.inspection_required` | 全局单物料 | `items` 是 `org_scope: global`（`items.yaml:96-97`），物理列只能全局 |
| 组织/业务策略 | `control_parameter` 的 `quality.inspection.mode` | `org_id × document_type_id × line_type_id × item_group_id` | 控制参数只有四维、**无 `item_id`**（`rule_keys.py:38-39`）；`specificity_rank ASC` 首命中，无命中回落 `def.default_value` |
| 单物料 × 组织例外 | `item_attribute_values`（P1） | `item_id + org_id`（L2→L0 回退） | 唯一支持 item+org 的载体；`AttributeProvider` 已批量解析+缓存（`attribute_provider.py:135-200`、`:383-405`） |

解析顺序（三值，不得用布尔）：

```python
def resolve_inspection_required(item, org_id, doc_type_id, line_type_id):
    mode = cp.resolve('quality.inspection.mode',
                      org_id=org_id, document_type_id=doc_type_id,
                      line_type_id=line_type_id,
                      item_group_id=item.item_group_id)
    if mode == 'force_on':  return True,  'cp.force_on'
    if mode == 'force_off': return False, 'cp.force_off'
    override = eav.get(item.id, 'inspection_required', org_id)  # P1；P0 恒 None
    if override is not None: return override, 'eav.override'
    return bool(item.inspection_required), 'item.default'
```

硬规则：

1. `quality.inspection.mode` 必须是枚举 `inherit / force_on / force_off`，`default_value=inherit`；用布尔会把"未配置"误判成"不需要检"。
2. **同一语义只落一处**：P0 只有 `items` 列 + 控制参数，不启用 EAV；P1 若启用 EAV，也只作为"例外覆盖"，不再复制物料默认值。
3. 解析结果与来源（`policy_value` / `matched_reason`）在建单时快照，运行期不回查参数（与 §17.2 快照原则一致）。
4. 批量解析：收货行查询直接带出 `items.inspection_required` 与 `item_group_id`；控制参数走内存匹配；EAV（P1）用 `resolve()` 批量取，禁止逐行 SQL。
5. 若业务只要求"物料组级 + 组织"控制，**不需要 EAV**；只有"单物料在某组织例外"才启用。

### 17.12 本次推演新增待关闭（5 个）

1. **双事实风险**：`batches.quality_status` 与 `inventory_balance.stock_status` 是否必须同步？P0 建议"批次状态为主、桶由状态转移单移动"，需 T0 确认现有写入点。
2. **收货时批次可能不存在**：`_resolve_batch_id` 找不到 `lot_no` 返回 `None` 且不阻断过账（`receipt_service.py:2266-2276`）。检验范围退回 `receipt_line` 还是强制先建批次，需业务确认。
3. **跨组织调拨**：批次按 `batch_no` 在新组织重建，`quality_status` 是否继承？不继承会把 `inspection/blocked` 洗成 `unrestricted`。
4. **生产完工入库**：`receipt.source_doc_type='work_order'` 走 `_post_work_order`（`receipt_service.py:1466`），P0 是否复用 `receiving` 触发类型（`inspection_type` 不新增枚举）需确认。
5. **工序级检验前置条件**：`work_order_operation` 无报工/数量/产出对象，P1 前必须先补 `work_order_operation_report`，否则工序检没有待检量（详见 `research-quality-flow-delivery-relations-2026-11-22.md` §11）。

### 17.13 实现细化 v3.1（落地级）

#### 17.13.1 文件级改动总表

| 类型 | 路径 | 动作 | 关键内容 |
|---|---|---|---|
| 新增 | `meta/schemas/inspection_characteristic.yaml` | 建 | 检验项主数据 + 值域 |
| 新增 | `meta/schemas/inspection_plan.yaml` | 建 | 计划头 + 状态机 + `approved_scope_key` |
| 新增 | `meta/schemas/inspection_plan_line.yaml` | 建 | 计划行（嵌套 `plan`） |
| 新增 | `meta/schemas/inspection.yaml` | 建 | 检验单头 + `states` + `ui_actions` |
| 新增 | `meta/schemas/inspection_line.yaml` | 建 | 检验行（嵌套 `inspection`） |
| 新增 | `meta/migrations/v344__quality_inspection_seed.py` | 建 | 头类型/编号、枚举类型、控制参数、`case_type=quality`、菜单/权限（参照 `v337__transfer_order_seed.py`；`meta/seeds/` 只放平台级特殊种子，本模块不建 `seeds/quality.yaml`） |
| 新增 | `meta/migrations/v344a__items_inspection_required.py` | 建 | `items` 加列 + 索引（幂等 ALTER） |
| 新增 | `meta/services/quality_decision.py` | 建 | 纯函数：结果判定、处置矩阵 |
| 新增 | `meta/services/quality_inspection_service.py` | 建 | 建单/保存/判定/取消/冲销 |
| 新增 | `meta/services/quality_gate_service.py` | 建 | 放行断言、状态转移授权 |
| 新增 | `meta/api/quality_inspection_api.py` | 建 | §17.3.3 的 8 个端点 |
| 新增 | `meta/tests/test_quality_decision.py` | 建 | 判定/处置矩阵单测 |
| 新增 | `meta/tests/test_quality_inspection_service.py` | 建 | 建单/幂等/并发/冲销 |
| 新增 | `meta/tests/test_quality_gate.py` | 建 | 闸门与授权 |
| 新增 | `tests/e2e/test_quality_inspection_e2e.py` | 建 | 主链 + 负例 |
| 修改 | `meta/schemas/items.yaml` | 增列 | `inspection_required`（A1） |
| 修改 | `meta/services/receipt_service.py` | 挂钩 | 过账事务内建检（A4） |
| 修改 | `meta/services/inventory_guard_service.py` | 加参数 | `require_releasable`（按移动类型） |
| 修改 | `meta/services/inventory_adjustment_service.py` | 加断言 | `status_transfer` 接质量授权 |

#### 17.13.2 实施顺序（依赖波次）

| 波次 | 任务 | 可并行 | 出口条件 |
|---|---|---|---|
| W0 | T0 十六项钉桩 | — | 结论回填 §17.9/§17.12 |
| W1 | T1 检验项 + T2 检验计划 | 是 | schema/seed 生效，唯一约束验证 |
| W2 | T3 检验单 + T4 计划解析 | 否（T3 依赖 T2） | 建单/快照/`resolve_plan` 单测通过 |
| W3 | T5 判定处置 + T6 批次序列 | 否 | 矩阵、rollup、冻结并发通过 |
| W4 | T7 收货接入 | 否 | 同事务、回滚、幂等、冲销通过 |
| W5 | T9 质量闸门 | 可与 W4 并行 | 领料/发货/关批阻断；调拨放行 |
| W6 | T8 议题联动 | 是 | one-per-inspection、来源可查 |
| W7 | T10 E2E 与回归 | 否 | 15 条矩阵 + 全量回归 |

规则：每个波次结束时先跑本波次单测，再跑 `--failed`；不允许跨波次“攒”问题。

#### 17.13.3 迁移与 DDL 顺序

1. `items` 加列（先于代码，避免服务读不到）：
   ```sql
   ALTER TABLE items ADD COLUMN inspection_required INTEGER NOT NULL DEFAULT 0;
   CREATE INDEX idx_items_inspection_required ON items(inspection_required);
   ```
2. 按外键依赖建表：`inspection_characteristics → inspection_plans → inspection_plan_lines → inspections → inspection_lines`。
3. 三个可空唯一键（名称与 §17.2.2 一致）：`source_key`（幂等）、`active_scope_key`（未完结唯一）、`approved_scope_key`（已批准计划唯一）。
4. 种子：枚举（计划/检验/结果/处置/无计划策略）、`case_type=quality`、菜单与权限。
5. 回滚顺序相反：删表 → 删 index → 删列；删列前必须确认收货钩子已摘除。

**不做开关**：P0 用"迁移完成 + 权限未授予"控制可见性，不引入 feature flag。

#### 17.13.4 服务契约（返回与异常）

```python
resolve_plan(...) -> Optional[dict]
# {plan_id, plan_version, priority, specificity_rank, matched_reason}
# 无命中返回 None，由调用方按 no_plan_policy 决策

create_from_receipt(receipt_id, user_id) -> dict
# {created: [inspection_id], skipped: [line_id], duplicates: [inspection_id]}

create_manual(...) -> dict            # {inspection_id, source_key}
save_results(inspection_id, lines, user_id) -> dict   # {line_count, result}
complete(inspection_id, disposition, note, user_id) -> dict
# {status, result, disposition, case_id}
cancel(inspection_id, reason, user_id) -> dict
void_for_source(source_doc_type, source_doc_id, user_id) -> dict  # {voided: n}
```

事务边界：**服务不自开事务**；`conn` 由 API 或 `ReceiptService` 传入，保证与收货同生共死。异常统一抛 `QualityError(code, field, details)`，HTTP 映射见 §7.5；本方案新增：

| 错误码 | HTTP | 场景 |
|---|---|---|
| `QUALITY_HOLD` | 409 | 闸门拦截，携带 `quality_status` 与 `action` |
| `QUALITY_OVERRIDE_FORBIDDEN` | 403 | 无 `override_release` 权限 |
| `QUALITY_OVERRIDE_REASON_REQUIRED` | 400 | 授权转可用但未填理由 |
| `QUALITY_SAMPLING_NOT_SUPPORTED` | 400 | `sampling_method != full` |
| `QUALITY_SOURCE_NOT_POSTED` | 409 | 来源单据未过账就建检 |

#### 17.13.5 入口接线（4 处，逐处钉死）

**a) 收货（含生产完工）** —— `ReceiptService.post` 事务内，库存分录之前：

```python
for line in receipt_lines:
    if not line.inspection_required:            continue
    if line.net_qty <= 0:                       continue
    plan = qis.resolve_plan(...)                # 先判策略，避免白过账
    if plan is None and no_plan_policy(...) == 'block':
        raise QualityError('NO_INSPECTION_PLAN')
    qis.assert_no_active(scope)
    qis.freeze_batch(scope)                     # quality_status='inspection'
    insp = qis.insert_inspection(
        source_doc_type='receipt',              # 生产完工也是 receipt
        source_doc_id=receipt.id,               # = deliveries.id
        source_line_id=line.id,                 # = delivery_lines.id
        lot_qty=line.net_qty, sample_size=line.net_qty,
        sampling_method='full', snapshot=plan)
    qis.link_serials(insp, scope)
# 之后库存分录按 stock_status='inspection' 入账
```

**b) 出库/投料闸门** —— `InventoryGuardService` 增加移动类型参数：

```python
RELEASABLE_ONLY = {'issue', 'consume', 'ship'}      # 必须 unrestricted
FREE_PASS     = {'transfer_out', 'transfer_in', 'count', 'scrap'}

def resolve_batch(..., movement_type):
    if movement_type in RELEASABLE_ONLY:
        assert_quality_releasable(batch_id, serial_id, action=movement_type)
```

**c) 状态转移** —— `InventoryAdjustmentService.post` 写分录前：

```python
if adj.adjustment_type == 'status_transfer':
    assert_status_transfer_allowed(adj.from_stock_status, adj.to_stock_status,
                                   adj.reason, user_id)
```

**d) 跨组织调拨** —— 批次重建路径复制 `quality_status`；不复制视为阻断缺陷（T0-16）。

#### 17.13.6 事务、锁与幂等（实施规则）

- 锁顺序固定 `inspection → batch → serial`；序列按 `serial_no` 升序批量锁。
- 幂等：先按 `source_key` 查；命中且非 cancelled → 返回原单。`IntegrityError` 兜底：重新查询 `source_key`，命中返回，否则抛 `INSPECTION_ALREADY_OPEN`。
- `active_scope_key` 在 `insert` 时写入，终态（accepted/rejected/cancelled）清空。
- `skip` 不建表：只写平台审计日志并返回 `skipped` 行 id；P1 若需可追溯再加 `inspection_skip`。
- 冲销：仅 `pending` 可冲销；`in_progress` 抛 `INSPECTION_IN_PROGRESS`。

#### 17.13.7 UI 与权限最小集

- 菜单：质量检验 → 检验项 / 检验计划 / 检验单。
- 检验单列表：状态、物料、批次、检验类型筛选；行内动作 `start / complete / cancel`。
- 表单：检验行嵌套只读快照；`pending` 可补计划；终态全只读。
- 权限沿用 §9.1 定义；唯一新增点是 `override_release` 的独立授权校验。

#### 17.13.8 验收命令（每波次）

```
python d:\filework\test.py --file meta/tests/test_quality_decision.py
python d:\filework\test.py --file meta/tests/test_quality_inspection_service.py
python d:\filework\test.py --file meta/tests/test_quality_gate.py
python d:\filework\test.py --file tests/e2e/test_quality_inspection_e2e.py
python d:\filework\test.py --failed
```

验收硬条件：15 条矩阵全绿；收货回滚后无残留检验单/序列冻结；冲销后状态与库存双向一致。

#### 17.13.9 回滚与数据修复

- 代码回滚：先摘收货钩子，再回滚服务与 API；已建检验单保持只读，不做物理删除。
- 数据修复：冻结错→`status_transfer` 授权纠正并建 case；重复单→保留最早一张，其余 `cancelled` 并注记。
- 迁移回滚：删 5 表与索引；`items.inspection_required` 可保留（默认 0 无副作用）。

#### 17.13.10 与工序检的边界

P0 不实现工序检。P1 启动条件：`work_order_operation_report` 落地 + 工序数量/产出可用；届时 `source_doc_type='work_order_operation'`，并复用同一判定/闸门服务，不新建质量引擎。

### 17.14 复审 v3.2：单一事实 / 元数据驱动 / 通用复用

#### 17.14.1 复审结论

1. 主链事实已收敛到"行结果 → 批次状态"；剩余分歧集中在数量基数、序列方向、派生键与汇总字段。
2. 元数据能表达的部分已声明；本次补了 3 处（`quality.inspection.mode` 种子、计划行规格继承、virtual 公式依据）。
3. 复用边界清楚：不新增通用规则引擎；P1 的抽样/序列/工序扩展都能落在现有对象上。

#### 17.14.2 单一事实问题与处置

| 编号 | 问题 | 风险 | 处置 |
|---|---|---|---|
| SF-1 | 接受/拒收数量以 `inspected_qty` 计算 | 抽检 10/100 通过会把 90 判成 0 | 改为 `lot_qty` 基数（已改） |
| SF-2 | 序列状态可能出现双向更新 | lot 模式批次冻结、unit 模式序列汇总，互相覆盖 | 按 `serial_disposition_mode` 单向（已改） |
| SF-3 | header `result` 与行 `result_state` | 两处可独立写 | header 仅做 complete 写一次的冻结汇总（已加约束） |
| SF-4 | `inspection_type` 与 `source_doc_type` 冗余 | 两处漂移 | 派生写一次；manual 必填（已定义） |
| SF-5 | `scope_key / scope_type / active_scope_key` 三个派生键 | 冗余且可能不一致 | 删 `scope_key`；`active` 仅供唯一索引（已改） |
| SF-6 | 检验项规格与计划行规格双份 | 不知道以谁为准 | 计划行可空覆盖，空=继承；快照到检验行（已声明） |
| SF-7 | `approved_scope_key` 组成未定义 | 空值语义不明导致重复批准 | 固定 6 段 + `*` 归一（已定义） |
| SF-8 | `status` 与 `result/disposition` 重叠 | accepted/rejected 可能矛盾 | 不变量：accepted ⇔ result=pass 且 disposition=accept；其余非取消一律 rejected（进测试） |
| SF-9 | `quality_status_before` 的用途 | 可能被当作回滚依据 | 仅判定时写一次；冲销走反向 transition（已约束） |
| SF-10 | 控制属性三载体 | 同一语义三处写 | A9 分层；P0 不启 EAV（已定） |

#### 17.14.3 元数据落点核对

| 能力 | 载体 | 状态 |
|---|---|---|
| 状态 / 动作 / 按钮可见性 | `states` + `rules.state_transition` + `ui_actions` | 已声明 |
| 字段级守卫 | `guards` | 已声明 |
| 跨表判定（至少一行、计划已批准、矩阵） | 服务守卫 | 正确放服务 |
| 单号 | `document.numbering` | 已声明 |
| 派生数量 | `virtual` | 2 条公式；引用 `lot_qty` 不引用其他 virtual |
| 列表 / 表单 / 嵌套行 | `list/form/detail` + `line_object` | 已声明 |
| 权限 / 菜单 / 枚举 / 议题类型 | `seeds` | 已补 `quality.inspection.mode` |
| 无计划策略 | `control_parameter` | 已声明 |
| 计划匹配顺序 | 服务代码 | 正确硬编码（单消费者，不进元数据） |
| 处置矩阵 / 严重度判定 | 纯函数 | 正确硬编码（领域不变量） |
| 移动类型豁免 | 常量 | 正确硬编码（安全不变量） |

#### 17.14.4 复用矩阵

| 能力 | 复用 | 薄改 | 新增 | 不做 |
|---|---|---|---|---|
| 单据 / 状态 / 动作 | 全部元数据块 | — | — | — |
| 计划匹配 | — | — | 领域表 + 纯函数 | 通用规则引擎 |
| 控制参数 | 解析器 + specificity | 新增 2 个参数定义 | — | — |
| 批次 / 序列 | `batch_service`、`serial_number` | 跨组织继承质量状态 | — | 独立序列关联表 |
| 序列关联 | `document_serial_links` | — | — | 新 link 表 |
| 库存闸门 | `inventory_guard` | `require_releasable` | — | 通用策略引擎 |
| 状态转移 | `status_transfer` | 授权断言 | — | 自写库存改写 |
| 议题 | `case_service` | `case_type=quality` | — | 新 case 表 |
| 通知 / 审批 / 挂起 | notification / approval / holds | — | — | P0 不启用 |
| 抽样 | 字段预留 | — | P1 sample 表 | P0 不建 |

#### 17.14.5 通用性检查（P1 兼容）

- 抽样：`sampling_method / sample_size / sample_qty_per_unit / sample_no` 够用；唯一障碍是 SF-1，已改为 lot 基数。
- 序列单件判定：`serial_disposition_mode=unit` 时序列为主、批次 rollup；与 lot 模式互斥（SF-2）。
- 工序检：只需扩 `source_doc_type` 枚举并补报工对象；`inspection_type` 已按来源派生，加 `production` 不改表结构。
- 多组织：`items` 全局、`inspection_plan.org_id`、控制参数 org 三层解耦，不引入物料组织副本。
- 非库存对象（服务/资产/WIP）：P0 不支持，也不预留 `scope_type` 新值，避免假通用。

#### 17.14.6 明确不做（防过度抽象）

1. 不建通用规则引擎或通用 scope matcher（当前仅一个消费者）。
2. 不建 `inspection_sample`（P0 全检）、`inspection_skip` 表（审计日志即可）。
3. 不建独立序列关联表（复用 `document_serial_links`）。
4. 不引入 `holds`、审批流、通知流（P1）。
5. 不把处置矩阵、移动类型豁免搬进元数据：它们是不变量，不是配置。

#### 17.14.7 已落地修订（v3.2）

- 删除 `inspected_qty` 与 `scope_key`；`accepted_qty/rejected_qty` 改以 `lot_qty` 为基数。
- `inspection_type` 收敛为 `source_doc_type` 的派生分类（manual 必填）。
- `result` 明确为行结果的冻结汇总，禁止独立编辑。
- 序列状态方向按 `serial_disposition_mode` 单向。
- 计划行规格改为可空覆盖 + 继承；`approved_scope_key` 组成固定。
- 补 `quality.inspection.mode` 种子。

### 17.15 对象字段细化 v3.3（字段级契约）

> 本节依据平台**已核实**的字段语法写成（`yaml_loader.FIELD_TYPE_MAP`、`schema_generator`、`inventory_adjustment` / `receipt` / `purchase_contract_line` / `sales_order_schedule` 既有样例）。
> 与 §17.1.2 冲突时以本节为准；与 §17.14 的 SF 决定保持一致，不重新引入 `inspected_qty` / `scope_key` / 双向序列状态。

#### 17.15.1 平台硬约束（落 YAML 前必须遵守）

| # | 事实（证据） | 对本次落地的要求 |
|---|---|---|
| C1 | `type` 合法值仅 `string/integer/int/float/number/decimal/timestamp/date/boolean/bool/datetime/text/json`，未知值**加载期抛 `UnknownFieldTypeError`**（`yaml_loader.py:2366-2381`） | 禁写 `type: enum`、`type: reference`、`type: decimal(18,6)`；枚举一律 `string + enum_values` |
| C2 | `number` / `decimal` / `float` 全部映射 `FieldType.FLOAT` → SQLite `REAL`（`yaml_loader.py:307-335`） | 数量统一 `type: number`；`decimal` 与 `number` 等价，混用无收益 |
| C3 | `precision` / `scale` **不被** `schema_generator` 读取（全文无该键），仅文档作用 | YAML 不写 precision/scale，避免假精度；6 位小数由服务层 `Decimal.quantize(1e-6)` 保证 |
| C4 | `string` 无 `max_length` → `VARCHAR(200)`；`required: true` → `NOT NULL`；`default` → `DEFAULT`；非 id 的 `unique` → 列级 `UNIQUE`（`schema_generator.py:590-627`） | 编码/单号必须显式 `max_length`；复合唯一优先放 `indexes`（可命名、可多列） |
| C5 | `enum_values` 非空且 ≤50 时自动生成 `CHECK (col IN (...))`（仅 sqlite，`schema_generator.py:425-437`） | 枚举**一次写全**（含 P1 已知值）；后续加值需 migration 重建表 |
| C6 | 仅 `relations` 中 `type: reference` + `source_field` + cardinality `N:1/1:1` 才生成 FK（`schema_generator.py:491-501`） | 真引用（org/item/plan/characteristic/document_type）显式声明；batch/serial/收货行不声明（逻辑引用） |
| C7 | virtual 样例 = `db_column: null` + `computed: true` + `semantics.virtual: true` + `computation: {type: formula, formula}`（`sales_order_schedule.yaml:354-372`） | 3 个派生数量按此写；formula 只引用本表**物理列**，禁止 virtual→virtual |
| C8 | 审计列不手写，`aspects: [audit_aspect]` 注入；组织用 `org_scope.mode = global / direct(field+function+write_check)`（`inventory_adjustment.yaml:37,114-118`） | 检验项 `global`；计划/检验单 `direct(org_id)` |

#### 17.15.2 公共列与命名

| 项 | 约定 |
|---|---|
| 主键 | `id`：`type: integer, required: true, unique: true, semantics.primary_key: true` |
| 审计 | `aspects: [audit_aspect]`；不手写 `created_at/updated_at/created_by/updated_by` |
| 业务编码 | `code`/`*_no`：`string(30)`，`unique`，`semantics.immutable: true` |
| 名称 | `name`：`string(120)`（检验项）/ `string(160)`（计划） |
| 数量 | `type: number`，服务层统一 6 位小数 |
| 业务日期 | `type: date`；动作时刻 `type: datetime` |
| 操作人 | `*_by` 用 `integer`（user.id），不建 FK |
| 备注 | `note` / `remark`：`type: text, nullable: true` |

#### 17.15.3 `inspection_characteristic`

| 字段 | YAML 声明 | 空/默认 | 枚举/长度 | 校验 |
|---|---|---|---|---|
| `code` | string(30) required unique | — | — | 全局唯一；被计划行引用后不可改 |
| `name` | string(120) required | — | — | — |
| `data_type` | string(10) required | — | numeric/text/boolean/date | 被检验行引用后不可改（D10） |
| `uom_id` | integer nullable | — | — | `data_type=numeric` 时必填 |
| `target_value` | string(80) nullable | — | — | 4 类统一字符串；boolean 归一 `true/false` |
| `lower_limit` / `upper_limit` | number nullable | — | — | 仅 numeric；`lower ≤ target ≤ upper` |
| `precision` | integer | 默认 3 | — | 0..6 |
| `is_required` | boolean | 默认 `true` | — | — |
| `severity` | string(10) required | 默认 `major` | critical/major/minor | — |
| `status` | string(10) required | 默认 `active` | active/inactive | 有未完结检验引用时禁 inactive |
| `description` | text nullable | — | — | — |

`org_scope: {mode: global}`（D1）。

#### 17.15.4 `inspection_plan`

| 字段 | YAML 声明 | 空/默认 | 枚举/长度 | 校验 |
|---|---|---|---|---|
| `document_type_id` | integer required | — | — | FK → `type_definitions`；默认头类型 `QPL_STD`（D4） |
| `plan_no` | string(30) required unique | 系统生成 | — | 编号引擎写入，只读 |
| `name` | string(160) required | — | — | — |
| `inspection_type` | string(20) required | — | receiving/inventory/**production** | P0 不产生 production（D6） |
| `org_id` | integer required | — | — | `org_scope` direct + write_check |
| `item_id` | integer nullable | — | — | 与 `item_category_id` 至少一个 |
| `item_category_id` | integer nullable | — | — | P1 类别级计划 |
| `supplier_id` | integer nullable | — | — | 空 = 全供应商 |
| `supplier_site_id` | integer nullable | — | — | 有值时 `supplier_id` 必填 |
| `priority` | integer required | 默认 100 | — | 0..9999，越小越优先（ASC） |
| `version` | integer required | 默认 1 | — | `on_hold → approved` 时 +1 |
| `status` | string(20) required | 默认 `draft` | draft/approved/on_hold/obsolete | 状态机校验 |
| `approved_scope_key` | string(200) nullable unique | 空 | — | approve 写入、hold/obsolete 置 NULL（D5） |
| `approved_at` / `approved_by` | datetime / integer nullable | — | — | 与状态同事务写 |
| `note` | text nullable | — | — | — |

`org_scope: {mode: direct, field: org_id, function: inventory, write_check: true}`；`approved_scope_key` 固定 6 段 + `*` 归一。

#### 17.15.5 `inspection_plan_line`

| 字段 | YAML 声明 | 空/默认 | 校验 |
|---|---|---|---|
| `plan_id` | integer required | — | `parent_child` 关系（真 FK，级联删除仅 draft） |
| `line_no` | integer required | 10 起、步长 10 | 唯一键之一 |
| `characteristic_id` | integer required | — | `reference` FK；`draft` 才可改 |
| `target_value` | string(80) nullable | 空=继承检验项 | 快照时解析 |
| `lower_limit` / `upper_limit` | number nullable | 空=继承 | 继承后必须 `lower ≤ upper` |
| `uom_id` | integer nullable | 空=继承 | — |
| `is_required` | boolean nullable | 空=继承 | — |
| `note` | text nullable | — | — |

#### 17.15.6 `inspection`

| 字段 | YAML 声明 | 空/默认 | 枚举/长度 | 写入方 |
|---|---|---|---|---|
| `document_type_id` | integer required | — | — | 建单服务（默认 `QIN_STD`） |
| `inspection_no` | string(30) required unique | 系统生成 | — | 编号引擎 |
| `inspection_type` | string(20) required | — | receiving/inventory/**production** | `source_doc_type` 派生，写一次（D6） |
| `source_doc_type` | string(30) required | — | receipt/delivery/inventory/manual/**production** | 建单服务（D6） |
| `source_doc_id` / `source_line_id` | integer nullable | manual 为空 | — | 建单服务 |
| `source_doc_no` | string(60) nullable | — | — | 建单服务（展示快照） |
| `source_key` | string(80) required unique | — | — | 幂等键（见下） |
| `org_id` / `item_id` | integer required | — | — | 建单服务 |
| `batch_id` / `serial_id` | integer nullable | 受控时必填其一 | — | 逻辑引用，不建 FK（D8） |
| `uom_id` | integer nullable | — | — | 建单服务 |
| `lot_qty` | number required | — | — | 来源净收量；`>0` |
| `quality_status_before` | string(20) required | — | unrestricted/inspection/blocked | 建单服务写一次 |
| `scope_type` | string(20) required | — | batch/serial_set/receipt_line | 建单服务 |
| `active_scope_key` | string(120) nullable unique | 终态 NULL | — | 建单服务/终态清空 |
| `sampling_method` | string(20) required | 默认 `full` | full/fixed/percentage/aql | P0 固定 full |
| `sample_size` | number required | P0=lot_qty | — | 建单服务 |
| `sample_qty_per_unit` | number required | 默认 1 | — | 建单服务 |
| `sampling_quantity` | **virtual** | — | — | formula `sample_size * sample_qty_per_unit` |
| `sample_uom` | integer nullable | — | — | 建单服务 |
| `serial_disposition_mode` | string(10) required | 默认 `lot` | lot/unit | 建单服务 |
| `plan_id` | integer nullable | warn 无计划时为空 | — | 计划匹配 |
| `plan_version` | integer nullable | — | — | 计划快照 |
| `plan_priority` / `plan_specificity_rank` | integer nullable | — | — | 计划快照 |
| `matched_reason` | string(40) nullable | — | item_supplier_site/item_supplier/item/item_category/no_plan | 计划快照 |
| `policy_value` | string(20) nullable | — | block/warn/skip | 无计划时的策略取值 |
| `status` | string(20) required | 默认 `pending` | pending/in_progress/accepted/rejected/cancelled | 状态机 |
| `result` | string(10) nullable | — | pass/fail | complete 时写一次后冻结 |
| `disposition` | string(20) nullable | — | accept/use_as_is/rework/scrap/return/pending_mrb | 判定服务 |
| `disposition_note` | text nullable | — | — | 非 accept 必填 |
| `inspection_date` | date nullable | — | — | 建单服务 |
| `started_at` / `ended_at` | datetime nullable | — | — | 状态副作用 |
| `accepted_qty` / `rejected_qty` | **virtual** | — | — | formula，以 `lot_qty` 为基数 |
| `note` | text nullable | — | — | — |

`source_key` 组成（唯一、NOT NULL）：
- 收货行：`receipt_line:{source_line_id}`；按序列拆单时追加 `:{serial_id}`
- 序列单件：`serial:{serial_id}`
- 批次库存：`batch:{batch_id}`
- 手工：`manual:{uuid}`

`active_scope_key` 组成：`{org_id}|{item_id}|batch:{batch_id}` 或 `{org_id}|{item_id}|serial:{serial_id}`；终态置 NULL。

#### 17.15.7 `inspection_line`

| 字段 | YAML 声明 | 空/默认 | 说明 |
|---|---|---|---|
| `inspection_id` | integer required | — | `parent_child` 真 FK |
| `line_no` | integer required | 与计划行一致 | — |
| `sample_no` | integer required | 默认 1 | P1 用 1..n |
| `characteristic_id` | integer required | — | `reference` FK |
| `characteristic_code` | string(30) required | — | 快照 |
| `characteristic_name` | string(120) required | — | 快照 |
| `data_type` | string(10) required | — | 快照 |
| `severity` | string(10) required | — | 快照 |
| `is_required` | boolean required | — | 快照（含计划覆盖） |
| `target_value` | string(80) nullable | — | 快照 |
| `lower_limit` / `upper_limit` | number nullable | — | 快照 |
| `uom_id` | integer nullable | — | 快照 |
| `result_value` | string(200) nullable | — | 检验员，`complete` 后只读 |
| `result_note` | text nullable | — | — |
| `result_state` | string(10) nullable | — | pass/fail；数值型由服务计算 |

#### 17.15.8 唯一键 / 索引 / 约束总表

| 表 | 唯一键 | 普通索引 | 约束说明 |
|---|---|---|---|
| `quality_inspection_characteristic` | `uq: code` | `status`、`data_type` | 全局唯一 |
| `quality_inspection_plan` | `uq: plan_no`；`uq: approved_scope_key`（可空） | `(org_id,item_id,status)`、`(org_id,item_category_id,status)` | 可空唯一靠"终态置 NULL"，SQLite 允许多个 NULL |
| `quality_inspection_plan_line` | `uq: (plan_id,line_no)`；`uq: (plan_id,characteristic_id)` | `characteristic_id` | 同计划不重复检验项 |
| `quality_inspection` | `uq: inspection_no`；`uq: source_key`；`uq: active_scope_key`（可空） | `(org_id,status)`、`batch_id`、`serial_id`、`item_id`、`plan_id` | 同批同序列仅一个未完结 |
| `quality_inspection_line` | `uq: (inspection_id,sample_no,characteristic_id)` | `characteristic_id` | P1 抽样直接复用 |

#### 17.15.9 物理结构生成（不手写 DDL）

1. 5 张新表由 `SchemaGenerator` 启动期 `CREATE TABLE IF NOT EXISTS` 生成，YAML 是唯一事实源；**禁止**手写建表迁移。
2. 生成口径：`string(n)→VARCHAR(n)`、`number→REAL`、`boolean→INTEGER`、`date/datetime→DATETIME`、`text→TEXT`；`required→NOT NULL`、`default→DEFAULT`、枚举 ≤50 → `CHECK (col IN (...))`；FK 来自 `relations.source_field`。
3. 既有表加列例外：`items.inspection_required` 必须 migration `ALTER TABLE items ADD COLUMN inspection_required INTEGER NOT NULL DEFAULT 0`，同时 `items.yaml` 声明 `type: boolean, default: false`，避免 schema_sync 重复加列。
4. 控制参数走 migration（`v191` 口径）：`INSERT INTO control_parameter_defs(code,name,value_type,default_value,description,domain,target_bo)`；`value_type=enum` 时必须同时种 `enum_type` + `enum_value`（`quality_inspection_mode` / `quality_no_plan_policy`）。
5. 头类型与编号走 `seeds`：`types` 增 `QPL_STD` / `QIN_STD`，`numbering` 用 `QPL-{DATE:yyyymm}-{SEQ:6}` / `QIN-{DATE:yyyymm}-{SEQ:6}`（D4）。

#### 17.15.10 写入方与只读规则

| 字段组 | 唯一写入方 | 只读起点 |
|---|---|---|
| 单号 / `document_type_id` | 编号引擎 / 种子 | 创建即只读 |
| `source_doc_*` / `source_key` | `ReceiptService` / 建单服务 | 创建即只读 |
| `lot_qty` / `sample_*` / `scope_type` / `serial_disposition_mode` | 建单服务 | 创建即只读 |
| `plan_*` / `matched_reason` / `policy_value` | 计划匹配 | 创建即只读 |
| `quality_status_before` | 建单服务 | 创建即只读 |
| 行快照（`characteristic_*` / 规格 / `uom` / `severity`） | 建单服务 | 创建即只读 |
| `result_value` / `result_note` | 检验员 | `complete` 后只读 |
| `result` / `status` / `disposition` / `disposition_note` | 判定服务 | 终态只读 |
| `started_at` / `ended_at` | 状态副作用 | 只读 |
| `sampling_quantity` / `accepted_qty` / `rejected_qty` | virtual 公式 | 全只读 |

#### 17.15.11 服务端字段校验（逐条，落测试）

1. `lot_qty > 0`；`sample_size` 在 `1..lot_qty`；P0 全检要求 `sample_size = lot_qty`。
2. `data_type=numeric` 时 `result_value` 可转 Decimal，小数位 ≤ `precision`。
3. `lower_limit ≤ target_value 数值 ≤ upper_limit`（缺失端不校验）。
4. `boolean` 只接受 `true/false/1/0`，落库归一 `true/false`；`date` 用 `yyyy-mm-dd`。
5. `is_required=true` 的行未填 `result_value` → 禁止 `complete`。
6. `disposition != 'accept'` → `disposition_note` 必填且 ≥5 字。
7. 不变量：`status=accepted ⇔ result=pass 且 disposition=accept`；其余终态一律 `rejected`。
8. 计划 approve：`item_id` 或 `item_category_id` 至少一个；`supplier_site_id` 有值则 `supplier_id` 必填；同 `approved_scope_key` 仅一版。
9. 计划行：`draft` 才可增删改；`approved/on_hold` 只读。
10. 检验行快照：`characteristic_id` 必须属于该 `inspection.plan_id` 的计划行（无计划时按物料默认计划外检项，T0 确认）。

#### 17.15.12 与 §17.2.2 样例的差异（已修正）

| 原写法 | 问题 | 已改为 |
|---|---|---|
| `type: enum` + `values: [...]` | C1：加载期 `UnknownFieldTypeError` | `type: string` + `max_length` + `enum_values: [{value,label}]` |
| `sample_size` / `sample_qty_per_unit` 用 `type: decimal` | C2：等价但混用 | 统一 `type: number` |
| `storage: virtual` + `computation.formula` | C7：不是平台写法，`storage` 非 virtual 字段声明键 | `db_column: null` + `computed: true` + `semantics.virtual: true` + `computation.type: formula` |
| `states: [{name: ...}]` | 既有目录用 `code` + `category` | `states: [{code,label,category,seq}]` |
| `document.numbering: {scope_bo, fallback_sequence_code}` | 平台用顶层 `numbering`（`receipt.yaml:158-161`） | 顶层 `numbering: {no_field,date_field,type_table}` + `seeds.numbering` |
| `inspection_no` 无长度 | C4：默认 200 | `max_length: 30` |

#### 17.15.13 本次新增 T0（接 §17.10，编号 17–24）

> 结论列于 2026-11-22 实现期回填；证据：`meta/tests/test_quality_schema_contract.py`、
> `test_quality_inspection_service.py`、`test_receipt_quality_hook.py`、
> `test_migration_v344.py`、`meta/tests/e2e/test_quality_inspection_e2e.py`。

| # | 待验证 | 失败时处置 | 结论（2026-11-22） |
|---|---|---|---|
| T0-17 | 5 个 YAML 在启动期加载通过（无 `UnknownFieldTypeError`） | 按 C1 修正字段类型，禁止运行期兜底 | ✅ 通过：`create_app` 启动期全部加载，E2E 正常起应用 |
| T0-18 | `indexes` 是否由 schema_sync 自动建（对已存在的库） | 补 migration 建索引 | ✅ 通过：`generated_schema.sql` 含 `uq_inspection_no` / `uq_inspection_source_key` / `uq_inspection_active_scope` / `ux_inspections_uid`；schema 契约测试断言可随建表下发，无需补 migration |
| T0-19 | `numbering.type_table` + 头类型种子能否自动取号，无需手插 `number_sequence` | 补种子或改用 fallback 序列 | ⚠ fallback 生效：平台取号引擎拒绝事务内取号，`QualityInspectionService._next_no`（LIKE+MAX）生成 `QPL-`/`QIN-`；E2E 实测生成 `QIN-202611-*`。字段口径不变 |
| T0-20 | 枚举 `CHECK` 在 sqlite 生效（插非法值应报错） | 服务层补枚举校验 | ✅ 通过：`test_enum_check_rejects_invalid_status` 断言 `status='foo'` / `disposition='bar'` 被 DB 拒绝 |
| T0-21 | `aspects: [audit_aspect]` 是否注入四审计列 | 显式声明审计字段 | ⚠ 差异已处理：实际物理列仅 `created_at` / `created_by` / `updated_by`，**无 `updated_at`**；API 列表字段已移除 `updated_at`，不写该列（`test_audit_columns_have_no_updated_at`） |
| T0-22 | `computation.type=formula` 是否支持**头对象**（既有样例均为行对象） | 头对象降级为服务写物理列（§17.1.2 fallback 生效） | ✅ 无需 fallback：`accepted_qty` / `rejected_qty` / `sampling_quantity` 为 `db_column: null` 的 virtual；判定只落 `result` / `disposition`，不写派生列（`test_derived_quantities_are_not_physical`） |
| T0-23 | `org_scope.mode=direct + write_check` 的校验范围（create / update） | 取消与判定路径显式跳过组织改写校验 | ✅ 不适用（无冲突）：检验单走领域服务直写，不经 BO 组织改写拦截；`org_id` 创建后不变更，取消/判定只更新状态列 |
| T0-24 | YAML `default: false` 是否识别为 bool（→ `DEFAULT 0`，而非 `'False'`） | 写 `default: 0` 或服务层归一 | ✅ 通过：`v344a` 落为 `INTEGER NOT NULL DEFAULT 0`，`test_migration_v344` 断言既有行为 0 |

#### 17.15.14 测试增项（并入 §17.7）

| 用例 | 断言 |
|---|---|
| 元数据加载 | 5 个 YAML 全部加载成功；`document` 六字段、`numbering`、`states.code` 完整 |
| 枚举 CHECK | 插入 `status='foo'` / `disposition='bar'` 被 DB 拒绝 |
| 可空唯一 | 两条 `approved_scope_key=NULL` 允许；`active_scope_key` 终态置 NULL 后同批可再建 |
| FK restrict | 被 `plan_line` 引用的 `characteristic` 删除失败 |
| virtual 公式 | `disposition` 为空 → `accepted_qty=0`、`rejected_qty=0`；`sampling_quantity=sample_size` |
| 只读守卫 | `complete` 后 PUT `result_value` 返回业务异常（非 500） |
| 快照隔离 | 改 `characteristic` 规格不影响已建 `inspection_line` |

#### 17.15.15 决策记录（D1–D10）

| # | 决策 | 理由 |
|---|---|---|
| D1 | `inspection_characteristic` 不设 `org_id`（global） | 与 `items` 同为全局主数据；组织差异由计划承载，避免 nullable org 与 write_check 冲突 |
| D2 | 数量统一 `type: number`，6 位小数服务层量化 | DDL 为 REAL；precision/scale 不生效，不制造假精度 |
| D3 | 枚举一次写全（含 P1 已知值） | 枚举 CHECK 自动生成，事后加值需重建表 |
| D4 | 计划/检验单带 `document_type_id` + 头类型种子 | 与 receipt / transfer_order 的取号口径一致 |
| D5 | `source_key` NOT NULL 唯一；`active_scope_key` 可空唯一 | 幂等与并发兜底；终态置 NULL 释放占用 |
| D6 | `source_doc_type` / `inspection_type` 预置 `production` | P1 工序检不改表结构（避免重建 CHECK） |
| D7 | 派生数量用 `computation.formula`，只引物理列 | 避免 virtual 依赖链；头对象不支持时降级（T0-22） |
| D8 | `batch_id` / `serial_id` 为逻辑引用，不建 FK | 批次可跨组织重建，硬 FK 会阻断合法清理 |
| D9 | `result` / `status` / `disposition` 不变量由服务守卫 | 跨行汇总，元数据单表守卫表达不了 |
| D10 | 检验项 `data_type` 支持 4 值（含 `date`） | 到货日期类检验常见；修正 §17.1.2 的 3 值表述 |
| D11 | 服务物料（`item_type='service'`）P0 **不建检验单** | 无库存落点、无批次/序列可冻结，建出来是无后果的空单据；服务验收属于 P1 的 `acceptance`（后果=允许开票/关单，不是库存状态） |
| D12 | 文档型检验（CoA/MTC/证书）P0 **已支持**，用检验项表达 | `inspection_line.data_type=text/boolean/date` 即可记录证书号/是否提供/有效期，不需要新对象 |

#### 17.15.16 检验对象范围：实物 vs 非实物

QM 不天然等于"实物检验"，但**三层要分开**，否则会把三种完全不同的东西塞进一张检验单：

| 层 | 例子 | 本平台现状 | P0 | P1 / 不做 |
|---|---|---|---|---|
| 检验**对象**非实物 | 服务、工序/过程参数、软件/配置基线、项目交付物 | `items.item_type = goods/service`（`freeze_on_issue`）；`process_instruction` 已有结构化参数 target/min/max | 只支持 `goods` | 工序检 P1（缺报工对象）；服务验收 P1；软件/项目不做 |
| 检验**项**非实物（文档型证据） | CoA 分析证书、MTC 材质证明、COC 合格声明、MSDS、照片 | `inspection_line.data_type` 已含 text/boolean/date | **已支持**（D12） | 附件/证书解析 P1 |
| 检验**后果**非库存 | 服务验收 → 允不允许开票/关闭采购单；供应商资质 → 允不允许下单 | 无 | 不做 | P1 `acceptance` 类型，后果接审批/发票，不接库存 |

**P0 触发守卫（必须加）**

```
创建 inspection 前置：
  1) items.item_type = 'goods'                     —— service 直接拒绝
  2) org_id + item_id 必填，且至少一个库存落点（batch_id / serial_id / source_line_id）
  3) 非批次/序列的实物物料：允许建单，但 UI 明示"无法拦截库存"（§1.3 保持不变）
```

- 错误码建议：`quality.inspection.service_item_not_supported`、`quality.inspection.no_inventory_anchor`。
- 与 §1.3 的区别：§1.3 的"无批次/序列"针对的是**实物**（无法拦库存）；服务物料是**非实物**（无库存可言），P0 直接不建单。
- 不为服务/工序预留 `scope_type` 新值：P1 落地时按 `acceptance` 单据类型扩，避免现在造出无法执行的分支（与 §17.14.6 一致）。

**新增 T0**

| # | 待验证 | 失败时处置 | 结论（2026-11-22） |
|---|---|---|---|
| T0-25 | `ReceiptService` 对 `service_item_ids` 的跳过发生在建检**之前**（否则先建单再跳过，留下孤儿检验） | 把建检放在服务行过滤之后，并加一条“无库存落点不建单”的断言 | ✅ 通过：建检位于服务物料/无库存落点过滤之后（`test_receipt_quality_hook` 覆盖建检、block 回滚、未开关跳过） |

---

## 18. 待确认项研究与建议（2026-11-22）

> 本节只做分析，**不改行为**；结论需确认后再进 tasks。P0 主体已按 T1–T14 交付。
> **落地（2026-11-22）**：18.1 按 A1、18.2 按 B1、18.3 按 C1 已实现（tasks §6 T15–T17）。

### 18.1 序列质量状态直改守卫（§2.1 G4 与 §17.11.3 的矛盾）

**现状证据**

- [serial_number_service.py](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L835-L862) 的 `change_quality_status` 三值自由流转；生产侧唯一调用方是 `SerialNumberGuardInterceptor`（BO `crud_update`）。
- 库存移动对序列状态的同步走服务内直写（同文件 L1179+），**不经过** `change_quality_status`，因此加闸不会影响收货/调拨/盘点等既有链路。
- 批次侧已有 `quality_gate_service.assert_status_transfer_allowed` + `inventory_adjustment_service` 授权闸门；序列侧没有对应闸门。

**影响**：具备 `serial_number` 编辑权限的用户可把 `inspection/blocked` 直接改为 `unrestricted`，绕过「accepted 检验或 `quality_inspection:override_release` + 理由」，与 §13 闸门口径不一致；审计仅有状态变更事件，无授权证据。

**方案**

- **A1（推荐）**：在 `change_quality_status` 内加闸——`current ∈ {inspection, blocked}` 且 `to = unrestricted` 时调用 `assert_status_transfer_allowed(..., batch_id=serial.batch_id, serial_id=id, has_override=override)`；`override` 由拦截器用 `context.user_info` 调 `evaluate_code(..., 'quality_inspection:override_release')` 后经 `doc` 传入；理由 <5 字返回 `QUALITY_OVERRIDE_REASON_REQUIRED`。
- **A2（否决）**：只在拦截器加闸。服务/脚本仍可绕过，违背「服务层唯一写入口」。

**兼容性**：现有测试仅覆盖 `unrestricted → inspection` 与已报废拒绝，不受影响。**建议纳入 P0 补丁**（约 30 行 + 2 条测试）。

### 18.2 序列联动（§17.6 T6）缺位

**证据**：§17.6 T6 标注为 P0 且 §1473 的 W3 出口含「rollup、冻结并发」；§436 要求「每个序列一张检验单，更新序列后调用 `recompute_batch_quality(batch_id)`」；§738（S4 风险）、§934（lot/unit 模式互斥）、§1291（测试 7）、§1306（检查项）均依赖该能力。**tasks 清单未包含 T6**。

**现状**

- 收货行带 `serial_no` 时会逐序列建单（`scope_type=serial_set`），该分支成立。
- 但缺失：① 无 `recompute_batch_quality`，序列判定后批次状态不汇总；② `serial_disposition_mode=lot` 时批次冻结不复制到同批全序列，序列仍可出库；③ 序列化批次仅按 lot 收货时，未抽序列不受检即放行（与测试 7「未抽序列不可发」不符）。

**影响**：序列物料存在「批次已拦、单件可发」的绕过路径，闭环不完整。

**方案**

- **B1（推荐）**：新增 `quality_rollup.py` 的 `recompute_batch_quality(conn, batch_id)`（任一 blocked→blocked；否则任一 inspection→inspection；全 unrestricted→unrestricted），在 complete/cancel 写序列后调用；batch-scope 冻结时按 `batch_id` 批量置序列 `inspection`（lot 模式），释放按处置批量回写。约 1 个服务 + 4 条测试。
- **B2**：只做 batch→serial 复制，rollup 留 P1；代价是状态持续漂移。
- **B3**：声明序列物料不在 P0 闭环，同时删改 §17.6/§17.7 相关条目（与现 spec 冲突，不推荐）。

**建议**：B1，需要确认是否把 T6 补回 P0。

### 18.3 E2E 的 fail→case 实际落库

**现状**：单测用 fake `case_service` 断言调用契约（类型 QUALITY、来源 inspection、`case_id` 回传）；E2E 未覆盖落库，依赖 `case_types('QUALITY')` 种子与 `case_no` 取号（事务内取号引擎限制，与 QPL/QIN 同源）。

**方案**：C1（推荐）在 `seed_e2e_quality` 增加 `INSERT OR IGNORE case_types`，E2E 断言 fail 判定 200 + `rejected`，`case_id` 允许为空（验证「下游失败不阻断判定」）；C2 另建 cases 表 subset 测试覆盖 one-per-inspection 幂等（中等成本，可选）。

### 18.4 `generated_schema.sql` 前向引用

已核实 `python -m meta.tools.sync_schema --check --against snapshot` 只检查 `missing_tables/missing_columns/missing checks`，**不检查快照多余表**；快照为超集即可通过。首个提交包含 `collab_inbound_hold` 的 DDL 不影响漂移门禁，待并发任务提交其 YAML 后自然一致。**结论：无需动作**；如追求纯净，可在对方提交后重新生成快照。
