# Oracle Fusion 资产管理模块研究

> 版本 v1.0 · 2026-11-22 · 性质：对标研究（只读，不含代码改动）
> 证据来源：Oracle Fusion Cloud Financials《Using Assets》26B（G51890-01）、《Implementing Assets》26B、Fusion 表参考（FA_BOOKS / FA_DEPRN_SUMMARY / FA_RETIREMENTS / FA_ADDITIONS_B / FA_MASS_ADDITIONS / FA_DISTRIBUTION_HISTORY）、Fusion Cloud SCM《Using Maintenance》26C
> 关联：`research-fusion-quality-2026-11-21.md`、`research-oracle-fusion-inventory-costing-2026-11-06.md`、`spec-project-g15-finance-boundary-2026-11-04.md`、`research-fusion-asset-handoff-2026-11-22.md`（方案 A 细化：资产交接面 ↔ Mass Additions）、`research-fusion-asset-management-deep-dive-2026-11-22.md`（**财务侧** FA 深度：流程/对象/关系/业务逻辑）、`research-fusion-operational-asset-management-2026-11-22.md`（**业务侧** EAM/Installed Base 深度：台账/层级/仪表/保养/工单/故障/保修）、`research-sap-operational-asset-management-2026-11-22.md`（**SAP 对标**：功能位置/设备、维护计划/订单/通知）、`spec-asset-management-domain-model-2026-11-22.md`（统一对象/关系/流程/业务逻辑草案）、`research-eam-vendors-benchmark-2026-11-22.md`（头部 EAM 横向研究：Maximo / HxGN / IFS）
> 结论先行：Fusion 的「资产管理」不是一个模块，而是**两层资产、两套账**——财务侧 **Fixed Assets（FA）** 管钱（账簿、折旧、退役、税会差异），运营侧 **Maintenance / EAM** 管物（设备、层级、仪表、保养工单）。两层通过 **Installed Base 资产** 以「多对多 + 有效期」关联（仅位置/退役同步场景要求 1:1），而不是共用一张资产主表。

---

## 0. 结论摘要

1. **两套资产主数据**：财务资产（FA_ADDITIONS_B，按资产号识别）与运营资产（Installed Base / Maintenance，按资产号 + 物料 + 序列号识别）**各自独立**，中间靠关联表桥接；Fusion 明确不把设备台账塞进固定资产主表。
2. **账簿是 FA 的第一等公民**：资产必须先进且只能进**一个 Corporate Book**，再复制到任意多个 Tax Book；每个账簿有独立的折旧规则、科目、日历、期间与权限。权限按**账簿**隔离。
3. **账簿行是「有效日期 + 事务驱动」的**：`FA_BOOKS` 每次成本/折旧规则/退役变化都**插入新行并作废旧行**，任一时刻每资产每账簿只有一条 active 行；历史报表按事务行回溯。
4. **折旧不是"一个月一笔"**：由 `折旧方法 × 年限 × 折旧日历 × 比例日历（prorate calendar） × 比例惯例 × 退役惯例 × bonus 规则 × 折旧上限` 共同决定；年度折旧再按"平均分摊"或"按天分摊"落到期间。
5. **方法体系分四类**：Calculated（直线）、Table-based（查表）、Flat-rate（固定费率）、Formula-based（公式）；预置含 Straight-Line、150/200 DB with SL Switch、MACRS、ACRS、Sum of Years Digits、AMT 等。
6. **入账路径三分**：手工新增（单笔/表格）、**Mass Additions**（应付发票行 / 项目 CIP 行 / 收货 / 外部系统统一进接口表）、**收货即资本化**（Expense 目的地收货可直接转资产，序列号随收货带入）。
7. **Mass Additions 是队列机**：New → On Hold → Split/Merged → Cost Adjustment → Post → Posted → Delete；外部数据必须经"暂存—校验—过账"三段，不允许直插资产。
8. **CIP 是资产类型而不是另一张表**：CIP 不折旧，按 Asset Key 归集；资本化时改类型、改启用日、成本取源行合计、重取类别折旧规则，并生成 Addition 事务；只能在资本化当期且未发生事务时反向资本化。
9. **退役是三种方法 × 三种类型**：全退/部分退 × 按数量/按成本/按源行；损益公式为 `Proceeds − Cost of Removal − NBV Retired + Revaluation Reserve Retired`，并按"售价、拆除费、账面净值"三段分别出分录。
10. **期间关闭不可逆**：折旧运行可选择"只算不关"或"算完即关"；一旦关闭，本期不能再补事务——这是比"折旧算法"更容易踩的坑。
11. **实物盘点是独立子流程**：只有勾选 `In physical inventory` 的资产参与比对；匹配键为资产号/标签号/序列号，比对字段为位置、数量（必填）与员工（可选）；结果状态含 Difference / Asset not in book / Noninventory asset / Multiple matches，再按状态做纠正动作。
12. **对本平台的直接结论**：财务边界 spec 已写明「固定资产：不建」，且当前无资产/折旧/总账对象。**不建议自建完整 FA**；若业务需要，只做"资产采购行 → 收货/序列 → 资产交接清单 → 外部 FA"的**交接面**；EAM 若做，也应作为独立"设备运维"域，不与财务资产混表。

---

## 1. 范围与边界

「Fusion 资产管理」在 Oracle 产品线里至少覆盖四个不同对象，必须先切开：

| 层 | 产品 | 管什么 | 本文定位 |
|---|---|---|---|
| 财务资产 | Financials → **Assets（FA）** | 资产账簿、资本化、折旧、转移、调整、退役、减值、重估、实物盘点、税务报表 | **主对象** |
| 运营资产 | SCM → **Maintenance（EAM）** | 设备/设施主数据、物理与逻辑层级、部件清单、仪表、保养计划、保养工单、路线 | **边界与对比** |
| 在建工程 | Projects → **Project Costing** | CIP 成本归集、资产行、资本化接口 | 只讲与 FA 的接口 |
| 租赁 | Financials → **Lease Accounting / Assets 租赁资产** | 使用权资产、租赁负债、利息、终止 | 只做范围提示 |

本文聚焦 **FA 的模型与流程**，并用第 7 节说明 EAM 的差异与桥接关系。**不覆盖**：总账（GL）本身的记账规则、税务申报表填写、租赁准则细节。

---

## 2. 全景架构

```
┌────────────── 来源系统（feeder） ──────────────┐
│ Payables 发票行( Track as Asset )              │
│ Projects CIP 资产行                            │
│ Receiving 收货（Expense / Inventory 目的地）    │
│ 外部旧系统 / FBDI / REST                       │
└───────────────────┬───────────────────────────┘
                    ▼
        ┌───────────────────────────┐
        │ Mass Additions 接口表      │  ← 队列：New/On Hold/Split/
        │ (FA_MASS_ADDITIONS)       │     Merged/Cost Adjustment/Post/Posted
        └───────────┬───────────────┘
                    ▼ Post Mass Additions
   ┌─────────────────────────────────────────────┐
   │ 资产主数据 FA_ADDITIONS_B（描述层）           │
   │ 资产账簿 FA_BOOKS（财务层，按 book 一行）      │
   │ 分配 FA_DISTRIBUTION_HISTORY（人/地/费用科目） │
   └───────┬──────────────────────┬──────────────┘
           ▼                      ▼
   ┌───────────────┐      ┌────────────────────┐
   │ 事务头         │      │ 折旧结果            │
   │ FA_TRANSACTION │      │ FA_DEPRN_SUMMARY   │
   │ _HEADERS       │      │ FA_DEPRN_DETAIL    │
   └───────┬───────┘      └─────────┬──────────┘
           │                        │
           └──────────┬─────────────┘
                      ▼
        ┌──────────────────────────────┐
        │ Subledger Accounting (SLA)   │ → 日记账 → GL
        │ Create Accounting for Assets │
        └──────────────────────────────┘

运营侧（独立主数据）：
Installed Base Asset ──(有效期关联, 可 1:1)── Fixed Asset
        │
        ├─ Maintenance 资产（层级/部件/仪表）
        ├─ 保养计划（work requirement → forecast）
        └─ 保养工单（preventive / corrective）
```

---

## 3. 数据模型

### 3.1 配置层（先有配置，才有资产）

| 对象 | 作用 | 关键点 |
|---|---|---|
| Asset Book（`FA_BOOK_CONTROLS`） | 账簿定义 | 只有 **Corporate / Tax** 两类；可无限多本；每本独立日历、科目、期间、权限；账簿级开关含 `ALLOW_COST_CEILING`、是否允许组资产、是否允许 CIP 成员/CIP 折旧 |
| Asset Category（`FA_CATEGORIES_B`） | 资产类别 | 默认折旧规则**按"启用日期区间"分段**；绑定 8 类科目：资产成本、资产清算、折旧费用、累计折旧、Bonus 费用/准备、CIP 成本/清算、计划外折旧 |
| Depreciation Method（`FA_METHODS`） | 折旧方法 | Calculated / Table-based / Flat-rate / Formula-based；`FA_BOOKS.METHOD_ID` 引用 |
| Depreciation Calendar | 折旧日历 | 决定"年度折旧如何切到期间"（平均分或按天） |
| Prorate Calendar / Convention | 比例日历/惯例 | 决定首年（及末年年）折旧比例；可按月（12 期）或按天（365 期） |
| Retirement Convention | 退役惯例 | 部分国家要求退役用不同比例口径 |
| Fiscal Year | 会计年度 | 账簿期间的基础 |
| Reference Data Set | 参考数据集 | Bonus 规则、折旧上限、方法、比例惯例等按 RDS 隔离，账簿只看到同 RDS 的配置 |

> 设计含义：**"折旧方法"不是孤立字段**，而是 `方法 + 年限 + 日历 + 比例惯例 + 退役惯例 + 上限/Bonus + 折旧基础` 的组合。把它压缩成"直线/双倍余额"两个枚举，会在补提、回溯、税会差异上全面失真。

### 3.2 主数据与账簿

| 表 | 角色 | 关键字段/语义 |
|---|---|---|
| `FA_ADDITIONS_B` | 资产描述主数据 | 资产号、类别、资产类型（CIP/Capitalized/Expensed/Group）、父资产、资产键、序列号、标签号、当前数量；单位退役时直接扣减 `CURRENT_UNITS`；每次变更写 `FA_ASSET_HISTORY` |
| `FA_BOOKS` | 资产在某账簿的财务行 | `ASSET_ID + BOOK_TYPE_CODE` 维度；`DATE_PLACED_IN_SERVICE`、`COST/ORIGINAL_COST/UNREVALUED_COST`、`SALVAGE_VALUE`、`RECOVERABLE_COST`（成本−残值，或折旧上限孰低）、`ADJUSTED_COST`（可折旧基础）、`PRORATE_DATE`、`CAPITALIZE_FLAG`、`DEPRECIATE_FLAG`、`METHOD_ID`、`PERIOD_COUNTER_CAPITALIZED/FULLY_RESERVED/FULLY_RETIRED` |
| `FA_BOOKS`（行版本） | **有效日期模型** | 每资产每账簿任一时刻只有 1 条 active 行；`TRANSACTION_HEADER_ID_IN` 建行、`TRANSACTION_HEADER_ID_OUT` 终止、`DATE_EFFECTIVE/DATE_INEFFECTIVE`；退役插新行减 `COST`，恢复插新行加回 `COST_RETIRED` |
| `FA_DISTRIBUTION_HISTORY` | 分配历史 | 员工、位置、费用科目、数量占比；折旧按分配比例分摊；转移也写这里形成审计链 |
| `FA_TRANSACTION_HEADERS` | 事务头 | 每笔事务一行；`TRANSACTION_TYPE_CODE` 区分 ADDITION / CIP ADDITION / CIP CAPITALIZE / ADJUSTMENT / TRANSFER / RETIREMENT / REINSTATEMENT / RECLASS 等（官方文档以 ADDITION 示例，完整枚举以表内 lookup 为准） |
| `FA_CATEGORIES_B` / `FA_BOOK_CONTROLS` | 类别与账簿 | 见 3.1 |

### 3.3 折旧与退役结果

| 表 | 粒度 | 关键字段 |
|---|---|---|
| `FA_DEPRN_SUMMARY` | 资产 × 账簿 × 期间（PK） | `DEPRN_AMOUNT`（本期折旧）、`YTD_DEPRN`、`DEPRN_RESERVE`（累计折旧，含 bonus）、`BONUS_*`、`IMPAIRMENT_*`、`REVAL_*`、`PRODUCTION/LTD_PRODUCTION`（产量法）、`EVENT_ID`（SLA 事件）、`DEPRN_OVERRIDE_FLAG` |
| `FA_DEPRN_DETAIL` | 资产 × 账簿 × 期间 × 分配行 | 按费用科目/成本中心拆分折旧，是"折旧分摊到部门"的落点 |
| `FA_RETIREMENTS` | 退役事务 | `COST_RETIRED`、`UNITS`、`NBV_RETIRED`、`PROCEEDS_OF_SALE`、`COST_OF_REMOVAL`、`GAIN_LOSS_AMOUNT`、`GAIN_LOSS_TYPE_CODE`、`RETIREMENT_TYPE_CODE`、`REVAL_RESERVE_RETIRED`、`TERMINATE_IB_ASSET_FLAG`；同样带 `TRANSACTION_HEADER_ID_IN/OUT + DATE_EFFECTIVE/INEFFECTIVE`，恢复时打 OUT |
| `FA_MASS_ADDITIONS` | 接口行 | 外部来源行；`POSTING_STATUS`、`QUEUE_NAME`；过账时同时写 `FA_ADDITIONS/FA_ASSET_HISTORY/FA_ASSET_INVOICES/FA_BOOKS/FA_DISTRIBUTION_HISTORY/FA_TRANSACTION_HEADERS/FA_INVOICE_TRANSACTIONS/FA_DEPRN_SUMMARY/FA_DEPRN_DETAIL/FA_TRANSFER_DETAILS` |
| `FA_BOOKS_SUMMARY` | 组资产 × 期间 | 组资产及其成员资产的期间汇总信息；回溯调整会更新多条历史期间行 |

> 最值得抄的不是表名，而是**三个"单一写入口"**：
> ① 资产变更一律先落 `FA_TRANSACTION_HEADERS`，再由事务生成/更新 `FA_BOOKS` 行；
> ② 折旧只由折旧程序写 `FA_DEPRN_SUMMARY/DETAIL`，其他模块不得改；
> ③ 外部取得只能进 `FA_MASS_ADDITIONS`，过账后才成为资产。

---

## 4. 资产账簿与折旧引擎

### 4.1 账簿规则

- **Corporate Book**：资产必须且只能属于一本；多本 Corporate 可对应同一或不同 Ledger，但每本都要单独跑折旧、单独出分录。
- **Tax Book**：必须挂在某本 Corporate 下；资产与事务从 Corporate 复制；可使用不同日历/不同会计年度；可挂同一 Ledger，也可挂其 secondary ledger（需满足 SLA 与 valuation method 条件）。
- **账簿级隔离**：用户只能看到有权限的账簿，数据安全在账簿层而不是资产层。
- **账簿开关**：允许组资产、允许 CIP 成员、允许 CIP 折旧、允许成本上限等，都是 **book 级一次性开关**；部分开关一旦启用不可关闭。

### 4.2 折旧计算链

```
年折旧 = f(方法, 年限, 折旧基础, 比例期间, 资产年龄)
  ├─ Calculated：年率 = 1 / 年限
  ├─ Table-based：方法+年限 → 查哪张费率表；比例期间+第几年 → 取表中哪个费率
  ├─ Flat-rate：固定费率 ×（可折旧成本或账面净值）× 持有年比例
  └─ Formula-based：预置变量/函数自定义

期间折旧 = 年折旧按折旧日历切分
  ├─ 平均分摊：年折旧 / 期间数
  └─ 按天分摊：年折旧 / 当年折旧天数 × 期间天数

按 FA_DISTRIBUTION_HISTORY 的数量占比 → 分摊到各费用科目/成本中心
```

关键输入：
- **比例日期（Prorate Date）**：由比例惯例 + 启用日期决定；首年折旧按比例日期所在比例期间取费率。
- **折旧基础**：`Asset Cost` 或 `Asset Net Book Value`（后者用于余额递减类方法）。
- **Bonus 规则**：按年设置 bonus 率，可在当前及未来年度修改；不能移除，只能改为 0；支持负 rate 冲回 bonus reserve；公司账与税务账都可用。
- **折旧上限（Ceiling）**：税务账可按类别/年度设费用上限；`ALLOW_COST_CEILING` 在账簿层控制是否允许。
- **资本化阈值**：`Asset Cost` 与 `Unit Cost` 两种比较口径；低于资本化阈值自动费用化，介于资本化与低值阈值之间按低值资产"当期/首年全额折旧"。
- **计划外折旧 / 暂停折旧 / 产量法 / What-if**：都是独立事务或分析工具，不改变历史折旧行，只追加新行。

### 4.3 折旧运行与期间关闭

- `Calculate Depreciation` 对**整本账簿**运行；失败资产写日志，不影响其他资产。
- 运行时可选择 **只计算** 或 **计算并关闭期间**；关闭后本期不可再补事务、不可重开。
- 因此正确顺序是：先把 Additions / Adjustments / Transfers / Retirements 全部过账 → 再跑折旧 → 再关期 → 再 `Create Accounting`。

---

## 5. 资产生命周期流程

### 5.1 取得（Acquisition）

| 路径 | 说明 | 关键约束 |
|---|---|---|
| 手工新增 | 单笔 Add Assets 或表格批量 | 录入即校验类别默认规则、资本化阈值 |
| Mass Additions | 应付发票行、项目 CIP 行、收货行、外部系统 | 必须先到接口表，按队列校验后 `Post Mass Additions` |
| 收货即资本化 | 收货目的地为 Expense 的资产可在收货时即资本化并开始折旧；可选同时创建 Maintenance 资产 | 通过 `Transfer Receipts to Mass Additions` 转资产：用收货日作启用日、按物料采购页签取类别、按 ship-to 映射位置、序列号随收货带入 |
| CIP | 资产类型 = CIP，不折旧，按 Asset Key 归集成本 | 支持公司账 CIP 自动复制到税务账；税务账上不得直接对 CIP 做事务 |
| 租赁资产 | 使用权资产 + 租赁负债 + 利息 + 终止 | 与普通资产共用折旧规则（方法/年限/惯例从类别默认） |

**Mass Additions 队列**（`QUEUE_NAME`）：

```
New ──► On Hold ──► Post ──► Posted
 │         │
 ├─► Split │
 ├─► Merged│
 └─► Cost Adjustment ──► Posted
                          
Delete（人工）
```

### 5.2 调整（Adjustments）

- 可调：成本、残值、折旧方法/年限、bonus、ITC 上限、类别、源行、组资产归属、折旧暂停/恢复。
- 已跑折旧后再改财务信息，必须二选一：
  - **Expensed**：按新信息重算，差额一次性进当期；
  - **Amortized**：设回溯起始日，把漏掉的差额在当期补提，之后按剩余寿命摊。
- 方法调整的差异处理随方法类型不同：表法/计算法按"成本−累计折旧"在剩余寿命摊；余额递减法按调整期可折旧净值重算；固定费率法直接用新参数。
- **删除资产**只允许删除"当期新增"的资产。

### 5.3 转移（Transfers）

- 三个维度：**员工、折旧费用科目、位置**。
- 转移日期可回溯到本财年的以前期间，但**每资产只能回溯一次**；不得转移到未来期间；不得跨 Corporate Book 转移。
- 新增当期转移时，转移日期自动取启用日期且不可改。
- 批量转移走 Mass Transfers 接口 + `Post Mass Transfers`。

### 5.4 折旧相关事务

- 暂停/恢复折旧（Suspend / Resume）；
- 计划外折旧（正/负，当期；可设从下期开始摊销）；
- 产量法（Units of Production）：按期间产量/累计产量摊，退役部分需手工调产能；
- What-if 分析：对现有资产或假设资产试算，不落账。

### 5.5 减值与重估

- **减值（Impairment）**：账面价值 > 可收回金额时确认减值损失；可收回金额 = max(净售价, 使用价值)；单项无法估计时按现金产出单元（CGU）计算并按比例分摊；支持减值转回（有上限）。
- **重估（Revaluation）**：按公允价值调整账面值，两种方法：
  - **Cost 法**：按比例重估原值与累计折旧，累计减值不变；
  - **NBV 法**：先冲销累计折旧与累计减值，再按净值重估。
  - 增值：先冲回以前减值损失，余额进重估准备；减值：先冲重估准备，不足部分进损益。

### 5.6 退役与恢复（Retirements / Reinstatement）

| 维度 | 取值 | 规则 |
|---|---|---|
| 范围 | 全退 / 部分退 | 全退=全部数量+全部成本；部分退=指定数量或指定成本 |
| 类型 | Unit / Cost / Source Line | Unit 按数量自动算成本，税务账与 CIP 不允许；Cost 按金额摊到各分配行；Source Line 按源行退 |
| CIP | 只允许"全成本退役"，不允许数量退役/部分退役 | — |
| 恢复 | Reinstatement | 在 `FA_RETIREMENTS` 上打 `TRANSACTION_HEADER_ID_OUT/DATE_INEFFECTIVE`，并新增 `FA_BOOKS` 行恢复成本；折旧按恢复规则重算 |

**损益公式（官方原文）**：

```
Gain/Loss = Proceeds of Sale − Cost of Removal − Net Book Value Retired + Revaluation Reserve Retired
```

- 结果 > 0 为收益，否则为损失。
- 分录按三段分别出：售价、拆除费、账面净值；可配置"收益/损失各用不同科目"。
- 若只想看净额，可把 gain/loss 默认科目设为同一个，或在 SLA 日记账行定义里开启 `Merge Matching Lines`。

### 5.7 实物盘点（Physical Inventory）

1. 资产勾选 `In physical inventory` 才纳入；
2. 盘点数据用 `Manage Physical Inventory` 表格导入接口表，每行状态 `New`，必须含唯一标识（资产号/标签号/序列号）；
3. 必比字段：位置、数量；可选：员工号/姓名；
4. 运行 `Asset Physical Inventory Comparison`，输出状态：
   - `Difference`：位置/数量/员工不一致；
   - `Asset not in book`：账上找不到唯一资产；
   - `Noninventory asset`：资产未勾选纳入盘点；
   - `Multiple matches`：匹配到多条资产；
5. 按状态纠正：位置差异→转移；账多→退役；账少→新增分配/恢复/新增资产；数据错→改唯一键后置 `New` 重跑比对；
6. 收尾：缺资产报告（EBS 同名能力，Fusion 以比对状态 + 报表覆盖）、清理盘点数据。

### 5.8 关账与对账

- `Create Accounting for Assets` 支持 **Draft / Final** 两种模式；Draft 只估算不传 GL，Final 生成日记账并可传/过账。
- 对账报表成对出现：`Cost Detail/Summary`、`Reserve Detail/Summary`、`CIP Detail/Summary`、`Revaluation Reserve Detail/Summary`、`Cost Clearing Reconciliation`、`Journal Entry Reserve Ledger`、`Asset Balances Register`、`Asset Register`。
- 税务报表按国家预置：美国 Form 4562 / 4626 / 4797，印度/加拿大组资产报表等。

---

## 6. 会计影响（关键分录）

| 事务 | 分录（简化） |
|---|---|
| 采购入账（AP） | Dr Asset Clearing / Cr AP Liability |
| 资产新增（FA） | Dr Asset Cost / Cr Asset Clearing；同期限 Dr Depreciation Expense / Cr Accumulated Depreciation |
| 补记以前期间新增 | 追加 Dr Depreciation Expense (Adjustment)，累计折旧一次补足 |
| 折旧 | Dr Depreciation Expense（按分配行拆成本中心）/ Cr Accumulated Depreciation |
| 退役（有售价、有拆除费） | Dr Accumulated Depreciation、Dr Proceeds of Sale Clearing、Dr Cost of Removal Gain；Cr Asset Cost、Cr Proceeds of Sale Gain、Cr Cost of Removal Clearing；差额落净损益 |
| 减值 | Dr Impairment Loss / Cr Accumulated Impairment |
| 重估增值 | Dr Asset Cost / Cr Revaluation Reserve（先冲以前减值） |

要点：**资产清算科目（Asset Clearing）是 AP 与 FA 的对账锚点**；CIP 有独立的 CIP 成本/清算科目；Bonus 有独立的费用/准备科目；计划外折旧有独立费用科目。

---

## 7. 运营资产：Maintenance / EAM

### 7.1 资产定义

- 资产 = "对个人、客户或组织有潜在/实际价值的物品、事物或实体"；资产定义是其数据表达。
- 两类：
  - **Enterprise Asset**：企业内部拥有并维护，必须有运营组织（通常是 maintenance-enabled 组织）；
  - **Customer Asset**：客户拥有，必须有客户、发运日、客户购买日、注册日、安装日、启用日；用于服务/保修/订阅。
- 资产必须有**物料**；资产号 ≤ 80 字符，可由用户定义或系统生成，是 UI/报表/保养计划/工单的主标识。
- 可管理：资产属性、部件清单（Parts List）、物理层级（父子/组件）、逻辑层级（用于分组、路线）、资产路线（Asset Route）。

### 7.2 保养计划（Maintenance Program）

```
Work Definition（怎么做：工序/资源/物料）
        ↓
Work Requirement（多久做一次：资产/物料/资产清单/路线）
        ↓  forecast method
Forecast（到期日）→ Work Order（预保养工单）
```

- 预测方法：**日历模式、日间隔、利用率仪表**；可组合（"谁先到算谁"）；只配条件事件的需求不参与预测。
- 需求状态：`Draft` → `Ready to Forecast`（opt-in）或 `Active`；首张工单生成后不可删除，只能改/设结束日。
- 资产初始化很关键：日/仪表间隔必须给"上次完成日 + 上次读数 + 预测起始日"作为锚点，否则会算出过去到期的预测行。
- 跨组织程序：一旦生成首张工单，就不能再切换跨组织开关。

### 7.3 保养工单

- 两种：**Preventive**（计划保养）与 **Corrective**（按需维修/条件触发）。
- 结构：工单头（资产、优先级、起止、保修维修标识、维修主因）→ 工序（至少一个 count point，末工序必须是 count point）→ 工序物料 → 工序资源 → 例外 → 文档引用 → 历史。
- 支持：多资产同单、保修合同与索赔、故障事件（是否停机、原因、解决、子资产致因）、工单分组（OEM 更换、停机检修、车队活动）。
- 执行：Dispatch List / My Maintenance Work；count point 必须按序报工，例外可配置乱序。

### 7.4 与财务资产的桥接（Installed Base）

- 运营资产的主数据是 **Installed Base Asset**，Maintenance 资产是其扩展；财务资产是另一套。
- 关联关系：**一个 Installed Base 资产 ↔ 一个或多个 Fixed Asset，带有效期**；结束关联后可在不重叠的日期重新关联。
- 维护成本可能增加资产价值，需要把成本从 Maintenance 转到 FA 账簿，因此必须先有"固定资产上下文"。
- 位置同步：仅当 Installed Base 资产是序列控制且固定资产数量 = 1 时，支持 Internal Address / Inventory / 调拨单 / 子库存转移的位置同步；需勾选 `Eligible to Sync`。
- 退役同步：FA 退役时可勾选 `Terminate installed base asset`，双向同步运营与财务状态；要求 1:1、全退、`Eligible to Sync`。

---

## 8. 与本平台现状的映射

### 8.1 现状取证

| 事实 | 证据 |
|---|---|
| 无固定资产/折旧/资产账簿对象 | `meta/schemas/` 下无 `*asset*`；grep `fixed_asset|depreciation` 无命中 |
| 无总账/凭证/日记账对象 | 仅 `delivery_ledger`（履约台账，与 GL 无关）；无 journal/voucher/ledger 会计对象 |
| 财务边界已明确"固定资产不建" | [spec-project-g15-finance-boundary-2026-11-04.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-project-g15-finance-boundary-2026-11-04.md#L110) |
| 采购行已有 `asset` 业务类型 | `spec-purchase-order-object-model-2026-11-01.md` §5.1：`PO_ASSET`，需资产类别 + 资本化标记 |
| 有作业工单 | `work_order.yaml`：`order_type` 含 service / production；有工序、组件 |
| 有物料/序列/库存/收货 | `items`、`inventory_transaction`、`receipt`、`purchase_receipt_delivery` |
| 有员工/项目/任务 | `employee`、`project`、`project_task` |

### 8.2 Fusion 概念 → 本平台处置

| Fusion 概念 | 本平台 | 复用/改造/不做 |
|---|---|---|
| 资产主数据（FA_ADDITIONS_B） | 无 | **不做**（边界外）；若做，仅"资产交接清单"临时对象 |
| 资产账簿 FA_BOOKS（有效日期行） | 无 | **不做**；若未来做，照抄"事务驱动 + 行版本" |
| 折旧引擎 | 无 | **不做**；自建成本极高且与外部财务冲突 |
| Mass Additions 队列 | 无 | **改造复用**"接口表 + 队列 + 过账"模式（质量检验/收货已有类似三段式） |
| 收货即资本化 | `purchase_receipt_delivery` + 序列号 | **可扩展**：PO asset 行收货后生成"待交接资产清单"，导出给 FA |
| CIP | `project` / `project_task` 可归集 | **不做** FA 侧 CIP；项目成本可保留"资本化候选"标记 |
| SEQUENCE/序列号 | `serial_number`、`serial_transaction` | **复用**：作为财务资产与运营资产的天然桥 |
| 员工领用/位置 | `employee` + 组织/库位 | **复用**：资产交接单上的保管人/位置 |
| 保养工单 | `work_order`（service/production） | **可选扩展**：新增 `order_type=maintenance` 或独立 maintenance 域 |
| 保养计划/仪表 | 无 | **不做**（除非要做 EAM 产品） |
| Installed Base ↔ FA 关联 | 无 | **可借鉴**：若同时有"设备台账"和"财务资产"，用独立 link 表 + 有效期，不合并主表 |
| 资产盘点 | 无 | **不做**；若做轻台账，可复用现有 count 模式（`inventory_count`） |

### 8.3 三种定位，先选一种

| 方案 | 内容 | 代价 | 适用 |
|---|---|---|---|
| **A. 不做（推荐，符合现边界）** | 只保留 PO `asset` 行 + 资产类别/资本化标记；收货/序列信息形成交接清单，导出 CSV/API 给外部 FA | 最低 | 财务由外部系统记账 |
| **B. 轻资产台账** | 只做"资产登记 + 保管人/位置 + 序列 + 盘点"，**不做折旧与分录** | 中 | 客户只要"设备在哪、谁在用"，不要财务账 |
| **C. 完整 FA** | 账簿 + 折旧 + 退役 + 总账/SLA | 很高（等于重做一个财务子系统） | 平台要替代财务系统 |

> 关键判断：**B 与 C 的分水岭是"要不要出分录"**。只要不出分录，就不需要账簿、折旧日历、期间关闭、税会差异；一旦要出分录，就必须先有 GL/期间/科目体系，否则资产模块无处落账。

### 8.4 若走 A/B，建议的最小切分

**P0（交接面，不做资产账）**
- PO `asset` 行强制：资产类别、资本化标记、收货组织、保管人/位置（可空）；
- 收货后按序列号生成"资产交接清单"（资产号 = 序列号或独立编号），状态：待交接 → 已交接 → 已作废；
- 导出/接口字段对齐外部 FA 的 Mass Additions 模板（资产号、描述、类别、成本、启用日、序列号、位置、保管人）。

**P1（若客户明确要轻台账）**
- `asset_register`（登记）+ `asset_assignment`（保管人/位置，带有效期）+ `asset_inventory_count`（盘点）；
- 不做折旧、不做账簿、不做分录；成本只读（来自收货/发票）；
- 报废只做状态与审批，不做损益计算。

**明确不做**
- 折旧方法/比例日历/税会差异/组资产/减值重估/CIP 资本化/SLA 分录。

---

## 9. 关键设计决策与风险

| # | 决策/风险 | 说明 | 建议 |
|---|---|---|---|
| D1 | 自建 FA 还是外部 | 平台现无 GL，FA 自建等于补一套财务 | 默认外部；仅做交接面 |
| D2 | 财务资产 vs 运营设备 | Fusion 用两套主数据 + Installed Base 桥接 | 不要合并成一张 `asset` 表；用 link 表 + 有效期 |
| D3 | 资产行模型 | Fusion `FA_BOOKS` 是有效日期行，不是就地更新 | 若做台账，变更留历史行；不要 `UPDATE` 覆盖 |
| D4 | 折旧口径 | 方法×日历×比例惯例×上限×bonus 的组合 | 不要用"按月直线"近似税务/审计口径 |
| D5 | 事务先行 | 所有变更走 transaction header 再派生资产行 | 禁止多入口直接改资产余额 |
| D6 | Mass Additions 三段式 | 外部数据必须暂存/校验/过账 | 交接清单也应"待交接/已交接/失败"三态 |
| D7 | 资本化阈值口径 | Asset Cost vs Unit Cost 结果可能相反 | 先定口径，再定阈值；写进 PO 行校验 |
| D8 | CIP 边界 | Fusion CIP 在 FA 内；本平台 CIP 在项目成本 | 不要在两边同时资本化；只保留"候选"标记 |
| D9 | 退役口径 | 数量/成本/源行三种，损益公式固定 | 轻台账只做状态；完整 FA 必须实现三段分录 |
| D10 | 盘点匹配键 | 资产号/标签号/序列号必须唯一 | 序列号作为主匹配键；重复序列要在收货时拦截 |
| D11 | 权限 | 账簿级隔离 + 录入/过账分离 | 台账按组织隔离；交接与审批分离 |
| D12 | 期间关闭不可逆 | Fusion 关期后不能补事务 | 若做任何"月度资产结算"，先设计可重开/冲销机制 |

---

## 10. 待验证清单

- [ ] `FA_BOOKS` 中折旧方法/年限字段的实际归属（本页字段表见 `METHOD_ID`，未见 `LIFE_IN_MONTHS`，可能在视图或其它表）。
- [ ] Fusion 是否仍保留 EBS 的 `Missing Assets Report` 与盘点数据 Purge 的等价能力。
- [ ] 退役恢复（Reinstatement）的折旧重算细节（官方有独立页 `How Depreciation for Reinstatements Is Calculated`，本次未取全文）。
- [ ] 组资产（Group Asset）成员折旧合并、reserve 转移与退役分摊的完整规则。
- [ ] 「收货即资本化」在 Inventory 目的地下的成本暂估与发票差异（IPV/ERP）处理。
- [ ] Maintenance 仪表模板的校验类型（rollover、上下限、必填、读数频率）——官方页为 JS 渲染，本次仅取到标题。
- [ ] 租赁资产（IFRS 16 / ASC 842）是否纳入本平台研究范围。
- [ ] 外部 FA 的 Mass Additions 导入模板字段清单（若要落地交接接口，需拿目标系统模板对齐）。

---

## 11. 来源

**Oracle Fusion Financials — Using Assets 26B**
- [Overview of Asset Lifecycle Management](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/overview-of-asset-lifecycle-management.html)
- [Using Assets 26B（PDF，含目录与章节）](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/using-assets.pdf)
- [Adjustments](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/adjustments.html)
- [Transfer Assets](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/transfer-assets.html)
- [Construction-in-Process Assets](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/construction-in-process-assets.html)
- [How Depreciation Is Calculated](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/how-depreciation-is-calculated.html)
- [Considerations for Retiring Assets](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/considerations-for-retiring-assets.html)
- [Review Journal Entries for Retirement Transactions](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/review-journal-entries-for-retirement-transactions.html)
- [Asset Impairments](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/asset-impairments.html)
- [Overview of Revaluing Assets](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/overview-of-revaluing-assets.html)
- [Overview of Physical Inventory](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/overview-of-physical-inventory.html)
- [Physical Inventory Corrective Actions](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/physical-inventory-corrective-actions.html)
- [Overview of Assets Added Upon Receipt](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/overview-of-assets-added-upon-receipt.html)
- [How Mass Additions Queues Are Set](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/how-mass-additions-queues-are-set.html)
- [Run the Create Accounting for Assets Process](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/run-the-create-accounting-for-assets-process.html)
- [Oracle Assets Predefined Reports](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/oracle-assets-predefined-reports.html)

**Oracle Fusion Financials — Implementing Assets 26B**
- [Guidelines for Creating or Modifying Asset Books](https://docs.oracle.com/en/cloud/saas/financials/26b/faias/guidelines-for-creating-or-modifying-asset-books.html)
- [Depreciation Methods](https://docs.oracle.com/en/cloud/saas/financials/26b/faias/depreciation-methods.html)
- [Overview of Asset Categories](https://docs.oracle.com/en/cloud/saas/financials/26b/faias/overview-of-asset-categories.html)
- [Prorate and Retirement Conventions](https://docs.oracle.com/en/cloud/saas/financials/26b/faias/prorate-and-retirement-conventions.html)
- [Overview of Capitalization Threshold Amounts](https://docs.oracle.com/en/cloud/saas/financials/26b/faias/overview-of-capitalization-threshold-amounts.html)

**Oracle Fusion 表参考**
- [FA_BOOKS（25D）](https://docs.oracle.com/en/cloud/saas/financials/25d/oedmf/fabooks-14225.html)
- [FA_DEPRN_SUMMARY（24A）](https://docs.oracle.com/en/cloud/saas/financials/24a/oedmf/fadeprnsummary-19542.html)
- [FA_RETIREMENTS（25B）](http://docs.oracle.com/en/cloud/saas/financials/25b/oedmf/faretirements-21925.html)
- [FA_ADDITIONS_B（23A）](http://docs.oracle.com/en/cloud/saas/financials/23a/oedmf/faadditionsb-24004.html)
- [FA_MASS_ADDITIONS（23D）](https://docs.oracle.com/en/cloud/saas/financials/23d/oedmf/famassadditions-24022.html)
- [FA_DISTRIBUTION_HISTORY（24A）](https://docs.oracle.com/en/cloud/saas/financials/24a/oedmf/fadistributionhistory-9856.html)
- [FA_TRANSACTION_HEADERS（24D）](https://docs.oracle.com/en/cloud/saas/financials/24d/oedmf/fatransactionheaders-6265.html)
- [FA_BOOK_CONTROLS（26A）](http://docs.oracle.com/en/cloud/saas/financials/26a/oedmf/fabookcontrols-17334.html)

**Oracle Fusion SCM — Using Maintenance 26C**
- [Overview of Assets](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-assets.html)
- [Maintenance Work Orders](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-maintenance-work-orders.html)
- [Overview of Maintenance Programs](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-maintenance-programs.html)
- [How You Create Meters for an Asset](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-create-meters-for-an-asset.html)
- [How You Connect Your Installed Base Assets to Fixed Assets](https://docs.oracle.com/pls/topic/lookup?ctx=fa26b&id=u30011265)

**Oracle Fusion Financials — 退役同步与 EBS 传承**
- [How Asset Retirements Are Synchronized Between Installed Base and Oracle Assets](https://docs.oracle.com/en/cloud/saas/financials/26b/faalm/how-asset-retirements-are-synchronized-between-installed-base-and-oracle-assets.html)
- [About Physical Inventory（EBS Assets Help）](https://docs.oracle.com/cd/A60725_05/html/comnls/us/fa/physin01.htm)
- [Construction-In-Process (CIP) Assets（EBS Assets Help）](https://docs.oracle.com/cd/A60725_05/html/comnls/us/fa/asinfo04.htm)
