# 检验事后处理与"未检"场景研究

> 版本 v1.0 · 2026-11-21 · 性质：专题研究（只读）
> 上游研究：[Fusion QM](research-fusion-quality-2026-11-21.md) · [SAP QM](research-sap-qm-2026-11-21.md) · [头部产品横向](research-qms-products-benchmark-2026-11-21.md)
> 关联设计：[质量检验 P0 设计说明](spec-quality-inspection-p0-2026-11-21.md)
> 结论先行：**事后处理不是"判定完就结束"，而是"处置被执行、成本被归集、影响被追溯"**；**"未检"不是一种状态，而是六类不同的失控路径**。平台已具备大部分下游执行单据（报废调整、采购退货、案例动作），P0 不应另造执行体系，但必须先堵住"状态手工转可用"这条后门。

---

## 0. 摘要

1. **判定 ≠ 处置 ≠ 执行**：判定回答合格/不合格；处置回答去哪；执行才产生库存/财务/供应商后果。三者必须分开建模。
2. **平台已有事后处理底座**：收货行已有拒收量与四种处置；`case_action` 已有处置/遏制/纠正/预防/验证动作与执行器；`inventory_adjustment` 支持报废与状态转换；`purchase_return` 是现成出库单据。P0 不需要新造执行对象。
3. **最大后门是"状态手工转可用"**：`inventory_adjustment.status_transfer` 目前允许任意状态对，且没有质量守卫，可以把 `inspection/blocked` 直接转成 `unrestricted`。
4. **"未检"至少六类**：应检未建单、免检、跳检、逾期未检、先放行后补检、绕过检验（转库/退料/状态转换）。每类的控制点不同，不能用一张报表解决。
5. **事后处理必须可追溯**：批次只有单父链（深度 ≤ 10），没有多父 genealogy；正向追溯（批次→发货/客户）需靠单据行引用拼查询，P2 才能做召回级追溯。
6. **建议分三层落地**：P0 只做"判定 + 状态 + 议题 + 例外报表"；P0.5 接报废/退货执行；P1 做 MRB/让步/CAPA/挂起/追溯；P2 做召回与供应商评分。

---

## 1. 范围与术语

| 术语 | 定义 | 与本文关系 |
|---|---|---|
| 事后处理（Post-inspection Handling） | 判定后到物料最终去向的全链路：放行、让步、返工、挑选、报废、退货、待决 | 本文主线 |
| 处置（Disposition） | 对不合格品的去向决定 | 与"执行"分离 |
| MRB（Material Review Board） | 跨部门评审不合格品并决定最终处置的机制 | 让步/返工/报废的审批载体 |
| 让步接收（Concession / Use-as-is） | 不合格但批准使用，通常带偏差、期限、追溯要求 | 需要审批与标记 |
| 返工 vs 返修 | 返工使产品符合原要求；返修使其满足预期用途但不一定符合原规范 | 影响是否可再销售 |
| RTV | Return to Vendor，退回供应商 | 关联采购退货、借项通知、SCAR |
| 未检（Missed Inspection） | 应检未检、免检、跳检、逾期、先放行后补检、绕过检验的总称 | 本文第二条主线 |
| 跳检（Skip-lot） | 按 ISO 2859-3，对质量稳定的供应商按概率免检部分批次 | 需要资格与随机机制 |
| 遏制（Containment） | 发现不合格后先隔离/拦截可疑品，防止流出 | 与追溯、挂起、发货冻结相关 |

---

## 2. 平台现状：事后处理的地基已经存在

### 2.1 收货行已有"拒收 + 处置"

| 现状 | 证据 | 含义 |
|---|---|---|
| `qty_rejected`、`rejection_reason_code`、`rejection_disposition` | [receipt_line.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/receipt_line.yaml#L354-L416) | 收货环节已能记录拒收量与处置 |
| 处置枚举：`return_to_supplier / concession / scrap / rework` | 同上 | 与质量处置高度重叠 |
| 服务校验：拒收量 > 0 必须填原因与处置 | [receipt_service.py](file:///d:/filework/excel-to-diagram/meta/services/receipt_service.py#L650-L675) | 已有守卫 |
| 退货/报废不计入可开票 | [vendor_invoice_match_service.py](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L231) | 财务后果已接通 |

**关键边界问题**：收货行的拒收是"收货差异"（数量短少、外观破损、单据不符），质量检验的拒收是"规格/性能不合格"。两者可能同时存在，也可能只有其一。P0 必须先定义口径，否则会重复扣减或互相覆盖：

- 建议：`qty_received` = 毛收货量；`qty_rejected`（收货行）= 收货即时拒收；检验针对**净收量**（`qty_received - qty_rejected`）。
- 检验拒收**不回写已过账收货行**（破坏过账完整性），而是生成下游单据/议题；用对账视图统一展示。
- 若客户要求单一"拒收量"，再在 P1 增加"质量拒收"独立字段并做守恒校验。

### 2.2 案例动作已是处置/CAPA 引擎

| 能力 | 证据 | 可复用点 |
|---|---|---|
| 动作分组：处置/遏制/纠正/预防/验证 | [case_action.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/case_action.yaml#L153-L180) | 天然支持 CAPA/8D 结构 |
| 动作码：accept / credit_only / return_credit / replace / repair / scrap / return_to_party / backorder | 同上 L137-L151 | 覆盖让步、退货、换货、返修、报废、补货 |
| 执行器注册 + 确定性方向单 `DSP-{action_id}-1` | [delivery_discrepancy.py](file:///d:/filework/excel-to-diagram/meta/services/case_executors/delivery_discrepancy.py#L133-L207) | 退货/换货自动建采购退货或销售退货 |
| 回写来源行 `rejection_disposition` | 同上 L196-L197 | 来源单据可见处置结果 |
| 查重键 `dedupe_key` | case_action L123-L135 | 防重复执行 |

结论：**P1 的 MRB/CAPA 不需要新对象**，在 `case` + `case_action` 上补 `case_type=quality`、动作码与执行器即可；P0 只用到"建 case + 记录处置"。

### 2.3 报废与状态转换已有单据

| 能力 | 证据 | 说明 |
|---|---|---|
| 调整类型：数量增减/报废/状态转换/盘差/期初 | [inventory_adjustment.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_adjustment.yaml#L1-L33) | 过账单据，支持冲销 |
| 报废/减少必须填成本中心与费用科目 | [inventory_adjustment_service.py](file:///d:/filework/excel-to-diagram/meta/services/inventory_adjustment_service.py#L498-L516) | 财务归集已具备 |
| `status_transfer` 生成成对 OUT/IN，总量不变 | 同上 L13、L517-L531 | 可用于授权放行，也可被滥用 |
| 状态对只校验合法性，不校验质量依据 | 同上 L517-L531 | **未检放行后门** |

### 2.4 追溯能力边界

| 能力 | 现状 | 影响 |
|---|---|---|
| 批次单父链 | `batches.parent_batch_id`，深度 ≤ 10，禁成环 | 可做"来源→成品"有限上溯 |
| 多父 genealogy / 批次余额 / 批次成本 | 明确不建 | 无法做完整正反向追溯 |
| 单据行引用批次/序列 | 收货、发货、工单等行有引用 | 正向追溯需跨表拼查询，P2 才能产品化 |
| 通用挂起 `holds` | 存在，但库存守卫未读取 | P1 才能做"议题挂起库存" |

---

## 3. 事后处理主链

### 3.1 全景

```
判定
 ├─ 合格 ──→ 放行（unrestricted）──→ 上架/预留/领用/发货
 │             ├─ 证书/CoA
 │             ├─ 有效期/FEFO
 │             └─ 到期复检（P1）
 └─ 不合格 ─→ 冻结（blocked）
               ├─ 待决（MRB）──→ 让步接收 / 返工 / 返修 / 挑选 / 报废 / 退货
               ├─ 让步接收 ──→ 批准 + 偏差 + 追溯标记 ──→ 放行
               ├─ 返工/返修 ─→ 返工执行 ─→ 重新检验 ─→ 放行/报废
               ├─ 挑选 ─────→ 全检/分选 ─→ 合格品放行 + 不合格品再处置
               ├─ 报废 ─────→ 报废过账（成本中心/科目）
               └─ 退货 ─────→ 采购退货（RTV）→ 借项/换货/SCAR
```

### 3.2 处置影响矩阵

| 处置 | 库存状态 | 执行单据 | 采购/供应商 | 生产 | 销售 | 财务 | 质量文档 |
|---|---|---|---|---|---|---|---|
| 接收 | unrestricted | 无（状态变更） | 计入供应商交付 | 可领用 | 可发货 | 正常计价 | 检验记录/CoA |
| 让步接收 | unrestricted + 标记 | 案例审批（P1） | 记供应商偏差 | 可领用（限用途） | 需客户批准时挂标记 | 可能折价 | 偏差/让步单 |
| 返工 | blocked | 返工单（P1） | 内部责任或供应商责任 | 工单/工时/成本 | 完工后重检 | 返工成本 | 返工记录/重检 |
| 返修 | blocked | 返修单（P1） | 同上 | 同上 | 需标明"返修" | 返修成本 | 返修记录/偏离 |
| 挑选/全检 | blocked | 重检任务（P1） | 可向供应商计费 | 工时 | — | 挑选成本 | 全检记录 |
| 报废 | blocked → 减少 | `inventory_adjustment(scrap)` | 可索赔 | 报废原因分析 | — | 成本中心/科目 | 报废单/议题 |
| 退货 RTV | blocked → 出库 | `purchase_return`（已有执行器） | 借项通知/换货/SCAR | — | — | 冲减应付/运费 | 退货单/SCAR |
| 待决 MRB | blocked | 审批任务（P1） | 待定 | 待定 | 发货冻结 | 库存 ageing | MRB 记录 |

### 3.3 处置后的再检验

- 返工/返修/挑选完成后必须**新建检验单**，不允许重开原单（历史不可变）。
- 再检验可引用原检验单（P1 加 `parent_inspection_id`），形成"原判 → 处置 → 重检"链。
- 再检验仍不合格：进入第二次 MRB；超过次数阈值（可配置）强制报废或退货。

---

## 4. "未检"分类与治理

| # | 类型 | 典型触发 | 风险 | 平台现状 | 控制手段 |
|---|---|---|---|---|---|
| U1 | 应检未建单 | 触发钩子缺失、计划未配、物料参数未开 | 不合格品直接可用 | P0 由收货钩子保证；历史数据可能已漏 | 覆盖率报表 + 补检 |
| U2 | 免检（Exempt） | 供应商/物料批准免检 | 长期失控 | 无 | 免检记录（理由/批准人/有效期）+ 定期复核 |
| U3 | 跳检（Skip-lot） | ISO 2859-3 按概率免检 | 抽样风险 | 无 | 资格 + 随机 + 批次记录；P2 |
| U4 | 逾期未检 | 检验单长期 pending | 库存呆滞、发运延误 | P0 可查 pending 时长 | 超期预警 + 升级 |
| U5 | 先放行后补检 | 紧急生产/客户催货 | 不合格品流出 | 无 | 临时放行审批 + 到期强制补检 + 发货冻结 |
| U6 | 未检入库 | `skip` 策略、无批次/序列、转库/退料绕过 | 状态显示可用但未检 | skip 策略可放行；转库路径未守 | 例外报表 + 守卫 |
| U7 | 状态手工转可用 | `inventory_adjustment.status_transfer` | **可直接绕过检验** | 已存在且无质量守卫 | 质量审批 + 权限 + 原因码 |
| U8 | 盘点差异转可用 | 盘盈按 unrestricted 入账 | 来源不明物料 | 期初/盘盈可入 | 来源校验 + 质量标记 |
| U9 | 销售退货未检 | 退货直接入库 | 二次销售风险 | P1 才接退货来源 | 退货检验计划 + 强制 |
| U10 | 期初库存未检 | 上线导入 | 历史质量未知 | 期初可导入非可用状态 | 导入时标记 + 补检计划 |

治理三段式：

1. **预防**：触发钩子、计划覆盖检查、物料参数校验、状态转换守卫。
2. **发现**：每日例外报表（收货无检验、pending 超期、blocked 超期、手工转可用、免检到期）。
3. **纠正**：补检、挂起、让步审批、CAPA、供应商扣分。

建议指标：检验覆盖率、待检平均时长、冻结平均时长、跳检/免检比例、RTV 率、报废率、一次合格率、质量成本（COPQ）。

---

## 5. 对其他流程的关系

### 5.1 关系矩阵

| 流程 | 质量事件 | 需要的数据 | 平台落点 | 阶段 |
|---|---|---|---|---|
| 采购 | 收货检验、退货、索赔、SCAR | 收货行、供应商、批次、处置 | `receipt_line` + `purchase_return` + `case_action` | P0/P1 |
| 库存 | 状态、预留、上架、调拨、盘点、有效期 | 批次/序列、状态、库位 | `batches` / `inventory_guard_service` / `inventory_adjustment` | P0 |
| 生产 | 领料限制、WIP 检验、返工、报废、良率 | 工单/工序、批次、工时 | `work_order_operation`（P1） | P1 |
| 销售 | ATP、发货冻结、投诉、退货、召回 | 批次去向、客户、发货行 | 发货行 + `case` | P1/P2 |
| 财务 | 存货计价、报废/返工成本、借项/贷项 | 成本中心、科目、数量 | `inventory_adjustment` + 发票匹配 | P0.5/P1 |
| 质量体系 | NCR、CAPA、8D、审计、证书 | 议题、措施、验证 | `case` + `case_action` | P1 |
| 主数据 | 物料检验参数、供应商资格、客户批准 | 物料/供应商/客户 | `item_attribute_values` + 供应商主数据 | P0/P1 |

### 5.2 采购

- 收货检验不合格 → 退货/换货/索赔 → 影响供应商交付评分与 SCAR。
- 平台已有 `purchase_return` 方向单与 `rejection_disposition` 回写；P1 只需把质量判定接到 `case_action`。
- 注意：退货不等于退款；退款走借项通知/发票匹配，已有 `NON_INVOICEABLE_DISPOSITIONS` 排除逻辑。

### 5.3 库存

- 质量状态是可用性的唯一开关：`unrestricted` 才能出库/上架/关批。
- 报废走库存调整；状态转换是双刃剑：授权放行要用，违规放行也要防。
- 有效期/FEFO 与"待检时长"叠加会产生呆滞；P1 需要"待检库存账龄"。

### 5.4 生产

- 领料前校验批次状态；不合格原料不得投产。
- WIP 检验失败 → 冻结在制品 → 返工/报废 → 影响工单产出与成本。
- 平台已有 `work_order_operation`，P1 接 `source_doc_type=wip`。

### 5.5 销售

- 发货前校验批次/序列状态；让步接收品是否可发给特定客户需客户批准。
- 客户投诉 → 建 case → 追溯批次 → 可能触发召回/遏制。
- 平台目前无"发货冻结"独立对象，可用批次状态 + 订单/发货守卫实现。

### 5.6 财务

- 报废：成本中心 + 费用科目（已强制）。
- 返工：工时/物料成本（P1）。
- 退货：冲减应付/应收，借项/贷项通知（已有发票体系）。
- 质量成本（COPQ）：预防/鉴定/内部失败/外部失败，P2 汇总。

### 5.7 质量体系

- 检验失败只是"发现"；`case` 是"记录"；`case_action` 是"措施"；验证关闭才是"闭环"。
- P1 用 `case_action.action_group` 覆盖遏制/纠正/预防/验证，避免再建 CAPA 表。

---

## 6. 控制点与不变量

| # | 不变量 | 落点 | 失败行为 |
|---|---|---|---|
| Q1 | `inspection/blocked` 只能经检验判定或授权豁免转 `unrestricted` | 库存调整守卫 | 拒绝并提示补检/审批 |
| Q2 | `blocked` 禁止出库、领用、关批 | 现有库存守卫 | 现有错误 |
| Q3 | 每个 `blocked` 批次必须有未关闭议题或明确处置 | 议题/检验服务 | 阻断或预警 |
| Q4 | 收货拒收量 + 检验拒收量 ≤ 收货量 | 对账服务 | 400 |
| Q5 | 返工/挑选后必须新检验，不得重开原单 | 检验服务 | 409 |
| Q6 | 免检/跳检必须有记录（理由、批准人、有效期） | P1 对象 | 视为未检 |
| Q7 | 处置必须被执行或处于"待决"；不得永久悬空 | 议题/执行器 | 超期预警 |
| Q8 | 检验判定后结果/处置不可改 | 元数据终态 | 409 |

---

## 7. 对本平台的设计启示

### 7.1 P0（现在）

1. **不碰已过账收货行**：检验拒收不回写 `qty_rejected`；用对账视图展示"收货拒收 vs 检验拒收"。
2. **只做判定 + 状态 + 议题**：报废/退货执行留到 P0.5，通过 `case_action` 执行器接。
3. **补例外报表**：收货无检验、pending 超期、blocked 超期、手工转可用。
4. **补状态转换守卫**：`inspection/blocked → unrestricted` 必须有 accepted 检验或授权权限 + 原因。
5. **区分"待决"**：P0 可在 `disposition` 增加 `pending_mrb`，或允许 rejected 后 24h 内补处置；避免"判了但没去向"。

### 7.2 P0.5（低成本高收益）

1. 报废执行器：`case_action(scrap)` → `inventory_adjustment(scrap)`（成本中心/科目必填）。
2. 退货执行器：`case_action(return_to_party)` → `purchase_return`（已有）。
3. 让步接收：`concession` 审批 + 偏差理由 + 批次标记。
4. 再检验链：`parent_inspection_id`，返工后新建检验。
5. 待检/冻结账龄报表。

### 7.3 P1（体系化）

1. MRB 工作流（用 `workflow/task` 或 `case_action` 审批）。
2. CAPA/8D：`case_action` 的遏制/纠正/预防/验证分组 + 有效性验证。
3. 供应商 SCAR 与质量得分（新对象）。
4. 通用挂起 `holds` 接入库存守卫（议题挂起、关闭释放）。
5. 追溯与遏制：基于批次单父链 + 单据行引用，先做"批次去向"查询。
6. 免检/跳检资格与到期复核。

### 7.4 P2（高阶）

1. 召回管理（正向/反向追溯、客户通知）。
2. 客户批准/特殊发货。
3. 动态跳检（按供应商历史升级/降级）。
4. COPQ 与质量成本分析。
5. SPC 趋势与供应商评分联动。

---

## 8. 待确认问题

- [ ] 收货行拒收（即时差异）与检验拒收的口径是否按"毛收/净收"拆分？业务是否接受两套拒收量？
- [ ] `inventory_adjustment.status_transfer` 是否允许业务手工放行？若允许，需要哪个权限与审批？
- [ ] `case_action` 的执行器注册表能否直接注册质量处置（scrap/RTV/rework）？还是需要新执行器？
- [ ] `purchase_return` 是否支持"质量原因 + 关联检验单 + 换货"？现有 `reason_code` 是否够用？
- [ ] 批次是否支持拆分（lot split）？若不支持，部分处置只能按数量而非新批次追踪。
- [ ] 发货/工单行是否引用批次/序列，能否支撑"批次→客户"正向追溯？
- [ ] 免检/跳检是否在近期客户需求内？若否，P2 再建。

---

## 9. 来源

平台证据：
- [receipt_line.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/receipt_line.yaml#L354-L416)
- [receipt_service.py](file:///d:/filework/excel-to-diagram/meta/services/receipt_service.py#L650-L675)
- [vendor_invoice_match_service.py](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match_service.py#L231)
- [case_action.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/case_action.yaml#L137-L180)
- [delivery_discrepancy.py](file:///d:/filework/excel-to-diagram/meta/services/case_executors/delivery_discrepancy.py#L133-L207)
- [inventory_adjustment.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_adjustment.yaml#L1-L33)
- [inventory_adjustment_service.py](file:///d:/filework/excel-to-diagram/meta/services/inventory_adjustment_service.py#L498-L531)
- [batches.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/batches.yaml#L1-L13)
- [rule_hold.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/rule_hold.yaml#L1-L13)
- [inventory_guard_service.py](file:///d:/filework/excel-to-diagram/meta/services/inventory_guard_service.py#L193-L223)

外部资料：
- [Material Review Board（MRB）定义与职责](https://quality.eleapsoftware.com/glossary/material-review-board-mrb-in-quality-management-systems-meaning-process-and-role-in-controlled-nonconformance-decisions/)
- [Nonconforming Material Control & MRB（返工与返修区别）](https://open-exam-prep.com/study-guides/asq-cqi/ch9/nonconforming-material-mrb)
- [ISO 2859-3 跳检抽样](https://www.iso.org/obp/ui/es/#!iso:std:34684:en)
- [Boeing Q219：不合格品控制与 MRB 完成前禁止发运](https://www.boeingsuppliers.com/content/dam/boeing/boeingsuppliers/boeing-suppliers/becoming/terms/clause-index/quality-clauses/q200-q299/Q219P_20141013.pdf)
- SAP/Fusion 细节见本地研究报告（同目录）。

---

## 10. 专题：未检是否必须阻断后续流程（头部产品对标）

### 10.1 结论

**有必要保留"闸门"，但不应"一刀切禁止所有后续流程"。**

正确做法是**按交易类型分层 + 按风险配置 + 例外可追溯**：

- 默认阻断：领料/消耗、发货、关批、盘点差异转可用；
- 允许但不可用：上架到待检区/隔离区、库内转移（仍保持 inspection 状态）；
- 受控例外：临时放行、让步接收、免检/跳检，必须有权限、理由、期限、审批与议题；
- 绝不允许：无记录的状态手工转可用。

绝对禁止会把业务逼向"线下放行 + 事后补单"，反而失去质量数据；完全放开则等于没有质量闸门。头部产品无一采用"所有流程一律禁止"，而是把**状态属性、路由、覆盖开关**组合起来。

### 10.2 为什么"一刀切"不可取

1. **物理流与信息流不同步**：物料必须先移动到待检区/实验室，禁止上架会堵住收货口。
2. **紧急生产/JIT**：全停会造成停线，业务会寻找绕过路径，绕过比受控放行更危险。
3. **低风险物料**：免检/跳检/供应商认证物料不应与关键件同一闸门。
4. **返工/重检循环**：返工需要把冻结品移到返工区， blanket block 会阻断内部物流。
5. **状态粒度不足**：只有"可用/检验中/冻结"三值时，"未检""不合格""待 MRB"无法区分，硬阻断会产生大量误伤。

### 10.3 头部产品做法

| 产品 | 未检/待检库存的处理 | 闸门粒度 | 例外与绕过 |
|---|---|---|---|
| **SAP QM** | 收货可进 `quality inspection` 或 `blocked` 库存；两者不能用于正常发货；使用决策（UD）再转 unrestricted/blocked/scrap | 库存类型 + 检验批 | 无计划/无 QM 视图可直收可用；授权的手工库存转移 |
| **Oracle Fusion** | 收货路由三选一：直接配送 / 标准收货 / **必须检验**；可在收货时按供应商/物料/订单覆盖；物料状态控制能否拣货、发货、领料、预留、ATP、MRP 净算 | 收货路由 + 物料状态属性（子库存/ locator/批次/序列） | `Allow Routing Override` 权限；状态可配置"隔离待检" |
| **Oracle WMS** | 收货 → 检验 → 上架；**检验与上架完成前不增加 on-hand** | 流程步骤 | 检验可用 Oracle Quality 或标准采购检验 |
| **Siemens Opcenter** | 不合格/遏制（Containment）把物料从生产中隔离；非 conform 生命周期审批；genealogy 定位关联品 | 工单/物料跟踪单元/工序 | 返工、报废、重新纳入生产 |
| **Plex** | 批次属性未知或超差时**禁止使用或销售**；可按客户覆盖；CAPA 与库存/批次追踪集成 | 批次属性 + 客户 | 客户特定偏差/让步 |
| **Veeva Batch Release** | 批次放行（Batch Release）是使用与发货的前置；聚合 QMS/LIMS/ERP/法规数据 | 批次放行决策 | GMP 场景基本无绕过；偏差/变更走 QMS |
| **NetSuite（中端参考）** | 库存状态可设 `Inspection`，并配置是否可分配/可用 | 库存状态 | 状态切换 |

关键差异：

- **SAP**：以"库存类型"硬隔离，UD 是唯一正规出口；简单、严格，但灵活性靠授权转移。
- **Oracle**：以"路由 + 状态能力矩阵"配置，粒度最细；允许按供应商/物料覆盖，最接近"风险分层"。
- **Siemens/Plex**：以"遏制 + 批次属性"控制，重点是隔离可疑品与追溯，不是所有交易都拦。
- **Veeva**：以"批次放行"作为法规闸门，适用于必须放行后才能销售的场景。

### 10.4 决策框架

按"物料风险 × 交易类型"决定闸门，而不是全局开关：

| 交易类型 | 默认（关键件） | 低风险/免检 | 说明 |
|---|---|---|---|
| 收货 | 允许，进待检状态 | 允许，直接可用 | 收货不能因未检而拒收 |
| 上架 | 允许到待检/隔离库位 | 允许 | 物理流必须继续 |
| 领料/消耗 | **阻断** | 允许 | 未检物料不得投产 |
| 发货 | **阻断** | 允许（需免检记录） | 客户/法规风险最高 |
| 库内转移 | 允许，状态不变 | 允许 | 不能借转移洗状态 |
| 盘点 | 允许 | 允许 | 盘点不改变质量状态 |
| 关批 | **阻断** | 允许 | 防止未检批次退出 |
| 状态转可用 | **仅检验判定或授权豁免** | 允许 | 必须留痕 |

风险因子：物料关键度、供应商历史、客户/法规要求、是否新供应商/新物料、是否紧急订单。

### 10.5 对本平台的建议

**P0（必要且克制）**

1. 保留三值状态，但明确语义：`inspection` = 未判/待检，`blocked` = 不合格/冻结，`unrestricted` = 已放行。
2. 闸门只加在**高后果交易**：领料/消耗、发货、关批；上架与库内转移允许但状态不变。
3. `inventory_adjustment.status_transfer` 增加质量守卫：`inspection/blocked → unrestricted` 必须有 accepted 检验，或 `quality_override` 权限 + 原因 + 议题 + 到期时间。
4. 临时放行不新增状态：用 `quality_status=unrestricted` + `release_reason/expires_at`（P0 可先放检验单/议题字段），到期自动回冻结需 P1 定时任务。
5. 例外报表：收货无检验、待检超期、冻结超期、手工转可用、临时放行到期。

**P1（向 Oracle 靠拢）**

1. 把"状态"升级为"状态能力矩阵"：每个状态声明可否拣货、发货、领料、预留、ATP、MRP 净算、关批。
2. 闸门策略按 `org + item + supplier + transaction_type` 配置（控制参数或规则中心），支持 hard_block / approval_required / warn / allow。
3. 免检/跳检/临时放行成为独立记录，带批准人、有效期、复核周期。
4. 批次放行（Batch Release）作为受监管物料的额外闸门，复用 `case` 审批与 `holds`。

**不建议**

- 不要用"禁止一切"代替质量设计；也不要给业务一个无痕迹的"强制放行"按钮。
- 不要把闸门写死在每个业务模块；统一走库存守卫 + 状态能力矩阵。

### 10.6 来源

- [Oracle Using Receiving 23C（三种收货路由与覆盖）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/23c/famli/using-receiving.pdf)
- [Oracle Material Status Control（拣货/发货/领料/预留/ATP/MRP）](https://docs.oracle.com/cd/E25178_01/fusionapps.1111/e20385/F451682AN30585.htm)
- [Oracle Inventory Material Status（四层级分配）](https://docs.oracle.com/cd/E18727_01/doc.121/e13450/T291651T439508.htm)
- [Oracle WMS 入库检验：检验与上架前不增加 on-hand](https://docs.oracle.com/cd/E18727_01/doc.121/e13433/T211976T317912.htm)
- [Veeva Batch Release 概述](https://quality.veevavault.help/en/lr/700756/)
- [Plex 库存与批次属性控制](https://www.plex.com/products/manufacturing-execution-system/inventory-management)
- [Plex QMS（CAPA/偏差/供应商协同）](https://plex.rockwellautomation.com/en-us/products/quality-management-system.html)
- [Siemens Opcenter Containment](https://blogs.sw.siemens.com/opcenter/whats-new-in-opcenter-execution-discrete-2601/)
- [SAP 库存处于质检/冻结导致发货缺料（行为印证）](https://www.voisap.com/sap-deficit-of-stock-error)
- SAP/Fusion 细节见本地 `research-sap-qm-2026-11-21.md`、`research-fusion-quality-2026-11-21.md`。
