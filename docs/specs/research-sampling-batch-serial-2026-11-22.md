# 抽检与批次/序列对象关联逻辑研究

> 版本 v1.0 · 2026-11-22 · 性质：专题研究（只读）
> 上游：[P0 设计说明](spec-quality-inspection-p0-2026-11-21.md) · [事后处理与未检研究](research-quality-post-inspection-2026-11-21.md)
> 结论先行：**抽检的难点不是"抽几个"，而是"样本属于谁、判定结果作用到谁"**。批次是数量容器，序列是单件身份；两者组合时必须先定"按批判定还是按件判定"，否则会出现"抽了 5 件、放了 500 件"或"抽了 5 件、只放 5 件"两种相反错误。

---

## 0. 摘要

1. **抽检有三层**：抽样方案（n / Ac / Re / 检验水平 / AQL）→ 样本（批次取样或序列取样）→ 判定（按特性/按件/按批）。
2. **平台已有对象足够承载**：批次、序列、库存余额、序列事务、单据-序列链接都已存在；缺的是"样本"这一层与抽样判定引擎。
3. **批次与序列是两套账**：库存余额按 `batch_id + stock_status + location` 记数量，不记 `serial_id`；序列数量恒为 1，靠 `serial_transactions` 记轨迹。抽检必须分别处理。
4. **序列受控物料默认应按"批判定"**：建单时把批次内**全部序列**置为 `inspection`，只抽其中 n 个做测试；判定通过全部放行，失败全部冻结。否则未抽到的序列仍是可用，等于漏检。
5. **固定数/百分比与 AQL 的判定规则不同**：前者"任一样本不合格即整批拒收"；后者"不合格样本数 ≥ Re 才拒收"（Oracle 官方口径）。
6. **平台当前不支持批次拆分**（仅单父链、无多父 genealogy），部分拒收只能按数量处置，不能自动生成新批次；序列可以按件处置。

---

## 1. 抽检基本模型

### 1.1 参数

| 参数 | 含义 | 示例 |
|---|---|---|
| 批量 N | 本次检验覆盖的数量（批次数量/收货净量/序列件数） | 5,000 件 |
| 样本量 n | 抽取的样本数 | 200 件 |
| 每样本量 q | 每个样本包含的数量（散装/液体常用） | 50 g |
| 样本单位 | 件、kg、m、ml | 件 |
| 检验水平 | I / II / III（Z1.4） | II |
| AQL | 可接受质量限 | 2.5 |
| Ac / Re | 合格/不合格判定数 | Ac=10, Re=11 |
| 严格度 | 正常 / 加严 / 放宽 | 正常 |
| 抽样方式 | 一次 / 二次 / 多次 | 一次 |

### 1.2 四种抽样模式

| 模式 | 样本量 | 判定规则 | 适用 |
|---|---|---|---|
| 全检 | n = N | 任一件不合格 → 拒收 | 关键件、小批量、法规 |
| 固定数 | n = 常数 | 任一样本不合格 → 整批拒收（Oracle 口径） | 常规收货 |
| 百分比 | n = ceil(p × N) | 同上 | 批量波动大 |
| AQL | 由批量+检验水平查表得 n，由 AQL 得 Ac/Re | 不合格样本数 ≥ Re → 拒收；≤ Ac → 接收 | 连续批、供应商稳定 |
| 跳检 | 按比例跳过整批 | 跳过即视为接收，但必须有跳检记录 | 优质供应商（ISO 2859-3） |

### 1.3 判定粒度

- **按特性**：每个检验特性单独判定（长度、硬度、外观）；关键特性通常 Ac=0。
- **按件**：一件产品有任一特性不合格即为不合格品。
- **按批**：统计不合格品数或缺陷数，与 Ac/Re 比较。
- **关键/主要/次要分级**：不同等级用不同 AQL；关键缺陷零容忍，任一件即拒收。

---

## 2. 平台对象现状

### 2.1 批次

| 事实 | 现状 | 对抽检的影响 |
|---|---|---|
| 身份 | `item_id + org_id + batch_no` 唯一 | 批次是抽检范围的自然边界 |
| 数量 | 批次本身不记数量；`inventory_balance` 按 `batch_id + stock_status + location` 记 `qty_on_hand` | 抽样数量必须从余额取，不能从批次主数据取 |
| 质量状态 | `quality_status`：unrestricted / inspection / blocked | 判定后写批次状态 |
| 父子 | `parent_batch_id` 单父链，深度 ≤ 10，无拆分 | 部分拒收不能自动拆批 |
| 无批次物料 | `inventory_balance.batch_id` 用 0 哨兵 | 抽检只能按收货行/库存数量 |

### 2.2 序列

| 事实 | 现状 | 对抽检的影响 |
|---|---|---|
| 身份 | `item_id + org_id + serial_no` 唯一 | 序列是单件，数量恒为 1 |
| 批次 | `batch_id` 可空，"先批后序" | 有批次时可"批内抽序"；无批次时只能按序列集合 |
| 状态 | `usage_status`（在库/在途/已发运/已耗用/已报废…）与 `quality_status` 独立 | 抽检只动 quality_status，不动 usage_status |
| 位置 | `current_location_id` | 抽样需限定在库、指定库位 |
| 父子 | `parent_serial_id` | 组件/成品追溯用，与抽样无直接关系 |
| 真源 | `serial_transactions` 为真，`serial_numbers` 为投影 | 写状态要同时落事务与投影 |
| 单据链接 | `document_serial_links (doc_type, line_id, serial_id)` 唯一 | 可复用为"检验单-样本序列"链接 |

### 2.3 库存余额

- 唯一维度：`item + org + location + batch + stock_status + stock_segment`。
- **没有 `serial_id`**：序列化物料的数量仍在批次/物料层，序列是对象清单。
- 抽样取样：
  - 批次/散装：从 `inventory_balance` 取数量。
  - 序列：从 `serial_numbers` 取在库序列，不直接从余额取。

### 2.4 现有缺口

| 缺口 | 影响 |
|---|---|
| 无抽样方案字段 | 计划/检验单无法表达 n、Ac、Re、AQL |
| 无样本对象 | 无法记录抽了哪些序列、样本量、样本去向 |
| 无逐样本结果 | 一个检验行只有一个结果，无法统计不合格样本数 |
| 序列状态可自由流转 | 可绕过检验单直接改 quality_status |
| 无批次拆分 | 部分拒收只能整批冻结或按数量调整 |
| 库存守卫未读 holds | 议题挂起不能自动阻断 |

---

## 3. 四种物料形态的关联逻辑

### 3.1 形态 A：批次受控、非序列

```
检验范围 = 批次 B（数量 N，来自 inventory_balance）
抽样：从 B 的在库余额中抽 n 件 / n×q
判定：按批
结果：B.quality_status = unrestricted | blocked
样本：可不动库存（P0），或转移到 QA 库位/消耗（P1）
```

关键规则：

- 抽样数量 ≤ 该批次 `inspection` 状态余额；不足则阻断，不自动缩小样本。
- 样本若消耗，余额减少；若退回，余额不变。
- 部分拒收：平台不支持拆批，只能整批冻结 + 按数量报废/退货（P1）。

### 3.2 形态 B：批次 + 序列（最常见）

```
检验范围 = 批次 B 下的全部序列 S（S = serial_numbers where batch_id=B and usage_status=in_store）
建单：B 与 S 全部置 inspection
抽样：从 S 随机抽 n 个序列，记录 sample_no + serial_id
判定：按批（默认）或按件（可配置）
通过：B 与 S 全部 → unrestricted
失败：B 与 S 全部 → blocked
```

**必须遵守**：

1. 建单时冻结**全部**序列，不能只冻结被抽中的 n 个；否则其余序列仍可发货。
2. 抽样后样本集合封闭，不能再加序列；重复抽同一序列要拒绝。
3. 判定必须原子写：批次 + 全部序列 + 序列事务，锁顺序 `batch → serials`。
4. 样本若破坏性测试：该序列 `usage_status=scrapped`，但质量判定仍按批结果。
5. 若按件判定：只对样本序列出结果，未抽序列保持 `inspection`，需要后续全检或另一轮抽样；P1 才支持。

### 3.3 形态 C：序列受控、无批次

```
检验范围 = 收货行/来源单据下的序列集合（按 serial_transactions 或 document_serial_links 圈定）
抽样：随机 n 个序列
判定：按件（推荐）或按"虚拟批"（收货行）
```

- 无批次时没有天然"批"，必须显式定义 `scope_type=receipt_line` 或 `scope_type=serial_set`。
- 若按虚拟批判定，需要把收货行当作 lot，结果作用于该行全部序列；风险是同一物料多次收货混在一起。
- 建议 P1 才支持无批次序列抽检；P0 要求序列物料必须带批次，或全检。

### 3.4 形态 D：非批次、非序列

```
检验范围 = 收货行净收量 / 库存数量
抽样：按数量抽 n×q
判定：按批（该收货行/该库存段）
结果：只能写库存状态（inspection/blocked/unrestricted），无件级身份
```

- 无法做件级追溯；样本消耗只能走库存调整。
- P0 建议只做全检或固定抽样记录，不自动执行处置。

### 3.5 范围与数量守恒

| 字段 | 定义 | 守恒 |
|---|---|---|
| `lot_qty` | 本次检验覆盖的数量 | ≤ 来源可检数量 |
| `sample_size` | 样本件数 | ≤ `lot_qty`（序列化时 ≤ 序列数） |
| `sample_qty` | 样本总数量 = n × q | ≤ `lot_qty` |
| `inspected_qty` | 实际检验数量 | ≤ `sample_qty` |
| `defect_count` | 不合格样本/缺陷数 | ≤ `sample_size`（按件）或 ≤ 缺陷总数（按缺陷） |
| `accepted/rejected_qty` | 判定后处置数量 | `accepted + rejected = lot_qty` |

---

## 4. 样本生命周期

```
抽取 → 标识 → 测试 → 处置
                    ├─ 退回库存（非破坏）
                    ├─ 消耗/报废（破坏性）
                    ├─ 留样（retain）
                    └─ 退供应商/客户
```

| 阶段 | P0 | P1 |
|---|---|---|
| 抽取 | 只记录 sample_no + serial_id（序列） | 记录抽样人、时间、库位、随机种子 |
| 标识 | 无 | 样本标签/条码 |
| 测试 | 汇总结果写在检验行 | 逐样本逐特性结果 |
| 处置 | 不移动库存 | 转移/报废/留样，生成库存事务 |
| 留样 | 无 | 留样期限、到期提醒 |
| 链路 | 检验单 → 样本序列 | 样本交接/监管链 |

**库存影响三选一**（必须在计划上配置）：

1. `no_stock_impact`：样本仅在账外，不移动库存（P0 默认）。
2. `transfer_to_qa`：把样本数量转移到 QA 库位，状态仍 inspection（P1）。
3. `consume_on_draw`：抽样即消耗/报废，余额减少（P1，破坏性测试）。

---

## 5. 判定引擎

### 5.1 输入

- 每个样本 × 每个特性的结果（P1）；P0 为单结果。
- 特性分级：critical / major / minor。
- 方案：模式、n、q、Ac、Re、AQL、检验水平。
- 结果类型：数值（上下限）、文本（枚举）、布尔。

### 5.2 判定顺序

```
1. 关键特性：任一样本不合格 → 整批拒收（Ac=0）
2. 主要/次要特性：
   - 全检/固定数/百分比：任一样本不合格 → 整批拒收
   - AQL：统计不合格样本数 d；d ≥ Re → 拒收；d ≤ Ac → 接收；否则加抽/待定
3. 多特性：任一特性判拒 → 整批判拒
4. 序列按件模式：逐序列判定，不汇总为批
```

### 5.3 伪代码

```python
def resolve_sample(lot_qty, serials, plan):
    if plan.method == "full":
        return Sample(size=int(lot_qty), qty=lot_qty)
    if plan.method == "fixed":
        n = plan.sample_size
    elif plan.method == "percentage":
        n = math.ceil(plan.sample_percent * lot_qty)
    elif plan.method == "aql":
        code = lookup_code_letter(lot_qty, plan.inspection_level)
        n = lookup_sample_size(code)
        ac, re = lookup_ac_re(code, plan.aql)
    n = min(n, available_units(lot_qty, serials))
    if n <= 0:
        raise InsufficientSample()
    return draw_random(n, serials)

def decide(sample_results, plan):
    critical_fail = any(r.failed for r in sample_results if r.severity == "critical")
    if critical_fail:
        return "rejected"
    if plan.method in ("full", "fixed", "percentage"):
        return "rejected" if any(r.failed for r in sample_results) else "accepted"
    defects = count_nonconforming_units(sample_results)
    if plan.method == "aql":
        if defects >= plan.reject_number:
            return "rejected"
        if defects <= plan.accept_number:
            return "accepted"
        return "pending"  # 加抽或 MRB
```

---

## 6. 数据模型建议

### 6.1 计划头/行新增

| 字段 | 类型 | 说明 |
|---|---|---|
| `sampling_method` | enum | full / fixed / percentage / aql / skip_lot |
| `sample_size` | int | 固定样本件数 |
| `sample_percent` | decimal | 百分比（0-100） |
| `sample_qty_per_unit` | decimal | 每样本数量 q |
| `sample_uom` | string | 样本单位 |
| `inspection_level` | string | I/II/III（AQL 用） |
| `aql` | decimal | AQL 值 |
| `accept_number` | int | Ac |
| `reject_number` | int | Re |
| `skip_lot_ratio` | string | 如 1/5 |
| `serial_disposition_mode` | enum | lot / unit |
| `sample_stock_impact` | enum | none / transfer / consume |

### 6.2 检验单新增

| 字段 | 说明 |
|---|---|
| `scope_type` | batch / serial_set / receipt_line |
| `lot_qty` | 覆盖数量 |
| `sample_size` | 实际样本件数 |
| `sample_qty` | 实际样本总数量 |
| `sample_uom` | 样本单位 |
| `accept_number/reject_number` | 判定数快照 |
| `defect_count` | 不合格样本数 |
| `decision_basis` | full / fixed / percentage / aql |
| `sample_drawn_at/by` | 抽样时间/人 |

### 6.3 检验行新增

- `sample_no`（可空）：P0 全检为 1；P1 抽检为 1..n。
- `defect_flag`：该样本在该特性上是否不合格。
- 唯一键：`(inspection_id, sample_no, characteristic_id)`。

### 6.4 样本对象（P1）

```
inspection_sample
  id, inspection_id, sample_no, serial_id?, qty, uom,
  location_id?, drawn_at, drawn_by, disposition, note
```

- 序列样本：`serial_id` 必填，`qty=1`。
- 散装样本：`serial_id` 为空，`qty=q`。
- 也可复用 `document_serial_links(doc_type='inspection', line_id=inspection_id, serial_id)`，但缺 sample_no/处置字段；建议专用表。

---

## 7. 头部产品对标

| 产品 | 抽样能力 | 与批次/序列 |
|---|---|---|
| **Oracle Fusion** | 检验水平：百分比 / 固定数 / ANSI/ASQC Z1.4 AQL；支持跳检（如 1/5 收货行）；可覆盖跳检 | 以收货行/批次为检验对象；AQL 按不合格样本数 ≥ Re 拒收；固定/百分比任一样本失败即整批拒收 |
| **SAP QM** | 抽样程序：固定样本、百分比、100%、AQL；一次/二次/多次抽样；检验批 + 使用决策 | 检验批可含序列号；按批判定后 UD 统一转库存；样本管理独立 |
| **Plex** | 检查表 + 批次属性；按批次/容器追踪 | 批次属性未知或超差时禁止使用/销售；序列化追溯强 |
| **ISO 2859-1 / Z1.4** | 批量 + 检验水平 → 样本量代码 → n；AQL → Ac/Re；正常/加严/放宽 | 按批抽检，不定义对象模型 |
| **ISO 2859-3** | 跳检：连续 10 批达标后按比例免检 | 按批/收货行跳过 |

Oracle 的两个细节值得直接采用：

1. **Quantity per Sample + Total Sample Quantity** 分开建模，适配散装/液体。
2. 固定数/百分比与 AQL 的拒收规则不同，不能混用一个"不合格数"逻辑。

---

## 8. 平台落地建议

### 8.1 P0（全检为主，预留抽检）

1. 计划/检验单预留抽样字段，但 P0 只启用 `full`。
2. 检验行加 `sample_no`（默认 1），避免 P1 迁移。
3. 序列化物料建单时冻结**全部**序列；判定原子写批次+序列。
4. 序列 `quality_status` 加守卫：只允许检验单/授权豁免修改。
5. 不做样本库存移动；样本数量只记录。

### 8.2 P0.5（固定/百分比抽检）

1. 支持 `fixed` / `percentage`，任一样本失败即整批拒收。
2. 批次取样从 `inventory_balance` 扣减/记录；序列取样从 `serial_numbers` 随机选。
3. 新增 `inspection_sample` 记录样本与序列。
4. 批次/序列状态联动与并发锁。

### 8.3 P1（AQL 与样本处置）

1. AQL 表（Z1.4）作为种子数据；支持检验水平、Ac/Re、关键特性零容忍。
2. 逐样本逐特性结果；`defect_count` 统计。
3. 样本转移/消耗/留样，接库存转移与报废。
4. 跳检资格与比例；跳检记录避免"未检"歧义。
5. 按件判定模式（序列逐件放行）。

### 8.4 P2

- 二次/多次抽样、动态抽样（按供应商历史放宽/加严）。
- 分层抽样（跨库位/跨子批）。
- 样本成本与质量成本归集。
- SPC 与抽样结果联动。

---

## 9. 关键决策与开放问题

- [ ] 序列化物料默认按批判定还是按件判定？建议默认按批，按件作为例外。
- [ ] 样本是否移动库存？P0 建议否；P1 在计划上配置。
- [ ] 无批次序列物料如何圈定检验范围？建议以收货行为虚拟批，P0 不支持。
- [ ] 部分拒收是否需要拆批？平台无拆批能力，建议整批冻结 + 数量处置。
- [ ] AQL 表放种子数据还是配置表？建议种子 + 组织级覆盖。
- [ ] 破坏性样本的序列如何报废？建议 `serial_transaction` + `usage_status=scrapped`。
- [ ] 样本量超过可检数量时阻断还是降为全检？建议阻断，避免静默缩小样本。
- [ ] 跳检是否需要审批与到期复核？建议需要，否则等同免检。

---

## 10. 来源

平台证据：
- [batches.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/batches.yaml)
- [serial_number.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/serial_number.yaml)
- [inventory_balance.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_balance.yaml)
- [serial_transaction.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/serial_transaction.yaml)
- [document_serial_link.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/document_serial_link.yaml)
- [batch_selection_policy.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/batch_selection_policy.yaml)

外部资料：
- [Oracle Inspection Levels（百分比/固定数/AQL 判定规则）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/fauqm/inspection-levels.html)
- [Oracle Examples of Inspection Levels（跳检 1/5）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24b/fauqm/examples-of-inspection-levels.html)
- [Oracle REST Inspection Levels（Quantity per Sample / Total Sample Quantity）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fasrp/op-inspectionlevels-post.html)
- [Oracle Using Quality Management 25B（Skip Lot）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25b/fauqm/using-quality-management.pdf)
- [ISO 2859-1 AQL 抽样](https://www.iso.org/obp/ui/es/#!iso:std:1141:en)
- [ISO 2859-3 跳检抽样](https://www.iso.org/obp/ui/es/#!iso:std:34684:en)
- [ANSI/ASQ Z1.4 抽样表](https://webstore.ansi.org/preview-pages/ASQ/preview_ANSI+ASQ+Z1.4-2003+(R2013).pdf)
- SAP QM 抽样细节见本地 [research-sap-qm-2026-11-21.md](research-sap-qm-2026-11-21.md)。

---

## 11. 头部产品深度对标：抽检与批次/序列

### 11.1 能力矩阵

| 产品 | 抽样模式 | 样本对象 | 批次/序列关联 | 判定作用域 | 最值得借鉴 |
|---|---|---|---|---|---|
| **SAP QM** | 固定数、百分比、100%、AQL；一次/二次/多次 | **独立物理样本**（QPR2-5），可追溯到检验批/采购订单/生产订单/销售交付 | 检验批可按批次/序列组织；UD 按检验批统一决策 | 检验批（可下钻到样本/序列） | 物理样本生命周期与来源追溯 |
| **Oracle Fusion QM** | 百分比、固定数、AQL（Z1.4）；跳检（1/N 收货行） | 检验事件 + 样本号/序列号；`QA_SAMPLES` | 收货行/批次/序列；序列化物料可选择按样本号或序列号录结果 | 收货行/批次/检验事件 | 样本量字段模型、按样本 vs 按序列录结果 |
| **Microsoft D365 SCM** | 抽样代码字母 + AQL 表；关键/主要/次要缺陷 | 质量订单 + 抽样方法 | 质量关联按收货/生产/库存事件触发 | 质量订单（整单失败） | 抽样表种子化、缺陷分级、事件触发 |
| **Siemens Opcenter** | 数量随机抽检、首件/PPAP、检查表 | 检验订单/检查表 | 工单/物料跟踪单元/序列；遏制隔离 | 工单/批次/序列 | 遏制（Containment）与追溯 |
| **Plex** | 检查表、首件/终检、SPC | 检查记录/容器/批次/序列 | 批次、容器、序列、供应商 | 批次/容器/件 | 批次属性驱动"禁止使用/销售" |
| **Veeva** | 样品计划（LIMS） | 实验室样品（采集→存储→领用） | 批次放行；样品与批次/检验关联 | 批次放行/样品 | 样品链、留样、批次放行闸门 |

### 11.2 SAP QM

**抽样**

- 抽样程序支持固定样本、百分比、100%、AQL；支持一次/二次/多次抽样。
- 检验批（inspection lot）是抽样与判定的组织单位；使用决策（UD）在检验批层统一转库存。

**物理样本管理（关键差异）**

- SAP 有独立的物理样本对象与事务：`QPR2` 修改样本、`QPR3` 显示、`QPR4` 确认抽样、`QPR5` 为物理样本手工建检验批。
- 样本可从检验批、采购订单（供应商样本）、生产订单、销售/交付中抽取；样本与来源绑定。
- 样本类型可配置（如主样本/留样），支持样本存储与处置。

**对平台的启示**

- 抽检不只是"记一个数量"，而是"有身份、有来源、有去向"的样本对象。
- 但 SAP 的样本管理较重；P0 只需 `sample_no + serial_id + qty`，P1 再补样本类型/存储/留样。

### 11.3 Oracle Fusion QM

**抽样**

- 检验水平：百分比、固定数、ANSI/ASQC Z1.4 AQL；支持跳检（如 1/5 收货行），可在检验时覆盖跳检。
- 固定数/百分比：**任一样本不合格，整个检验数量拒收**。
- AQL：不合格样本数 ≥ Re 才拒收；≤ Ac 接收。
- REST 检验水平字段：`PercentSampling`、`SampleQuantity`（每样本量）、`SampleUOMCode`。

**检验事件数据模型（可直接借鉴）**

| 字段 | 含义 |
|---|---|
| `QuantityRequested` | 本次请求检验数量（批量） |
| `SamplingQuantity` | 总样本数量 |
| `QuantityInspected` | 实际检验数量 |
| `QuantityAccepted/Rejected` | 判定后数量 |
| `InspectionLevelName` / `SamplingRate` | 检验水平/抽样率 |
| `isSamplingEnabled` / `isSkiplotEnabled` | 是否抽样/跳检 |
| `NumofLotsInspect` / `NumofLots` | 跳检计数（已检批/总批） |
| `SerialResultsEntryFlag` | 结果按序列录入还是按样本录入 |

**序列化物料的关键细节**

- 序列生成方式决定检验对象：
  - 序列在销售订单/转移订单/工单发料/库存拣货时生成 → 可**按样本号**检验，而非逐个序列号。
  - 其他生成方式 → 按序列号检验。
- Oracle 官方也说明：序列化物料可选"结果按样本或按序列录入"。
- Oracle 社区有案例：WIP 10% 抽检、序列受控时，失败 1 件未自动对全部 10 件建质量问题——说明"按件结果 → 按批处置"是行业共性难点，不能假设产品会自动处理。

**对平台的启示**

- 直接采用 `批量 / 每样本量 / 总样本量 / 实际检验量 / 接受量 / 拒收量` 六段式字段。
- `serial_results_entry` 作为配置：按样本录结果 vs 按序列录结果。
- 跳检必须记录计数，否则无法证明"该跳"。

### 11.4 Microsoft Dynamics 365 SCM

**抽样表**

- 抽样代码字母表：批量 + 检验水平 → 代码字母。
- AQL 表：代码字母 + AQL 指数 → 样本量 + 接受数；支持从模板加载 ANSI/ASQ Z1.4 / ISO 2859-1。
- 缺陷分三级：Critical / Major / Minor；关键缺陷一件即可拒整批。

**触发与判定**

- 质量关联（quality association）按收货、生产产出、库存移动等事件自动触发质量订单。
- 质量订单按抽样方法确定检验量；**任一测试超出质量水平，整个质量订单失败**。

**对平台的启示**

- 抽样表应做成**可加载、可校验、锁定**的种子数据，而不是散落在代码里。
- "质量关联"就是我们的检验计划匹配 + 触发规则；可借鉴其"事件→质量订单"的表达。

### 11.5 Siemens Opcenter

- 以检验订单/检查表组织检验，覆盖首件（FSI）、PPAP、来料、生产/装配、终检，支持数量随机抽检。
- 强项是**遏制（Containment）**：发现不合格时把物料跟踪单元从生产中隔离，支持返工/报废/重新纳入。
- 追溯靠物料跟踪单元与 genealogy，而非库存状态本身。

启示：抽检结果要能触发"隔离/遏制"，而不只是改一个状态；这与我们的 `holds` + 批次/序列冻结方向一致。

### 11.6 Plex

- 检查表 + 批次属性 + 容器/序列追踪；SPC、首件/终检、码头审核。
- 批次属性未知或超差时**禁止使用或销售**，可按客户覆盖。
- CAPA 与库存、批次、供应商、退货集成。

启示：把"批次属性是否完整/在公差内"作为可用性条件，比单纯 `quality_status` 更细；P1 可引入关键属性校验。

### 11.7 Veeva

- Vault LIMS 管理样品从采集、接收、存储到领用，支持样品计划、标签、位置。
- Batch Release 聚合 QMS/LIMS/ERP/法规数据，作为批次使用与发货的放行闸门。
- 强项是**样品链与批次放行审计**，不是库存交易控制。

启示：受监管场景可把"样品链 + 批次放行"作为 P2；P0/P1 不引入完整 LIMS。

---

## 12. 对平台模型的修正建议

| # | 修正 | 来源 | 阶段 |
|---|---|---|---|
| M1 | 检验单补 `requested_qty / sampling_quantity / inspected_qty / accepted_qty / rejected_qty` 五段式 | Oracle | P0 预留，P0.5 启用 |
| M2 | 抽样字段拆成 `sample_size`（件数）、`sample_qty_per_unit`（每样本量）、`sampling_quantity`（总量） | Oracle | P0.5 |
| M3 | 加 `serial_results_entry`（按样本/按序列录结果） | Oracle | P1 |
| M4 | 加 `skip_lot_inspected_count / skip_lot_total_count`，跳检必须留痕 | Oracle | P1 |
| M5 | 样本独立对象：`inspection_sample`（sample_no、serial_id、qty、uom、来源、存储、处置） | SAP | P1 |
| M6 | 抽样表（代码字母 + AQL + Ac/Re）作为可校验种子，支持模板加载 | D365 / Z1.4 | P1 |
| M7 | 缺陷分级 Critical/Major/Minor，关键缺陷零容忍 | D365 / Z1.4 | P1 |
| M8 | 序列化默认按批判定；`serial_disposition_mode` 可切换按件 | Oracle 社区痛点 | P0 决策 |
| M9 | 抽检结果触发遏制/挂起，而不只改状态 | Siemens/Plex | P1 |
| M10 | 批次关键属性完整性/公差作为可用性条件 | Plex | P2 |

**不建议照搬**

- 不在 P0 引入 SAP 全套物理样本管理（QPR 事务、样本类型、留样库）。
- 不在 P0 引入 Veeva 式 LIMS 样品链。
- 不假设"序列化 + 抽检"会自动按批处置；必须显式实现"全部序列冻结 → 抽样 → 按批放行/冻结"。
- 不把 AQL 表硬编码进服务；用种子数据 + 校验 + 版本。

---

## 13. 修正后的落地顺序

1. **P0**：全检；五段式数量字段预留；序列建单冻结全部；`serial_results_entry` 预留。
2. **P0.5**：固定数/百分比；样本对象；批次/序列抽样；按批判定。
3. **P1**：AQL 表 + 缺陷分级 + Ac/Re；跳检计数；样本处置/留样；按件判定。
4. **P2**：物理样本库/样本类型、批次属性驱动可用性、SPC、召回。

---

## 14. 补充来源

- [Microsoft Dynamics 365 Acceptance sampling（代码字母/AQL/缺陷分级）](https://learn.microsoft.com/en-us/dynamics365/supply-chain/inventory/quality-acceptance-sampling)
- [Oracle REST：序列化物料按样本号或序列号检验](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fasrp/perform_inventory_inspection.html)
- [Oracle `QA_SAMPLES` 表（样本号/检验事件）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24b/oedsc/qasamples-11655.html)
- [Oracle Quality User's Guide：序列化质量特性与追溯](https://docs.oracle.com/cd/E18727_01/doc.121/e13612/T240092T240095.htm)
- [SAP QM Sampling Procedure](https://sap.gugulii.com/docs/s4-qm/qm-a03-01/)
- [SAP QM 物理样本事务 QPR2-QPR5](https://www.sapdatasheet.org/abap/devc/qpr.html)
- [Veeva Vault LIMS Features Brief（样品管理）](https://pantheon.veeva.com/wp-content/uploads/2023/12/Veeva-Vault-LIMS-Features-Brief.pdf)
- [Siemens Opcenter Quality Control（首件/PPAP/数量随机抽检）](https://plm.sw.siemens.com/zh-CN/opcenter/quality/quality-control/)
- [Plex QMS 追溯（容器/零件/批次/供应商）](https://plex.rockwellautomation.com/en-us/products/quality-management-system.html)
