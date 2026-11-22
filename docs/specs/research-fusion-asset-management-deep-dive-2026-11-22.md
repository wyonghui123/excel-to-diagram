# Oracle Fusion 财务资产管理（Fixed Assets）：流程、对象关系与业务逻辑（深度研究）

> 版本 v1.0 · 2026-11-22 · 性质：只读研究（不含代码改动、不提交）
> 别名：**财务侧 FA 深度**；业务侧（Installed Base / Maintenance / EAM）见 [research-fusion-operational-asset-management-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-operational-asset-management-2026-11-22.md)
> 关联：[research-fusion-asset-management-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-asset-management-2026-11-22.md)（模块总览）、[research-fusion-asset-handoff-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-asset-handoff-2026-11-22.md)（方案 A 交接面）、[spec-project-g15-finance-boundary-2026-11-04.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-project-g15-finance-boundary-2026-11-04.md#L110)（财务边界）
> 证据口径：Oracle Fusion Cloud Financials 26C《Using Assets》章节 + 26C 表参考（`oedmf`）；表名与粒度以表参考为准，规则以使用手册为准
> 定位：回答「资产管理的对象是什么、对象之间怎么连、业务规则硬在哪里」，供后续财务 FA 规划与资产域建模使用

---

## 0. 结论摘要

| # | 结论 | 为什么重要 |
|---|---|---|
| 1 | 资产域是**四层对象**：配置层 → 主数据层 → 事务层 → 结果层；写入方向单向，不能反向改 | 决定了任何自研/对接的最小骨架，也决定了「哪些表只能读」 |
| 2 | `FA_BOOKS` 不是「一行一资产」，而是**版本行表**：每次事务插一行，用生效/失效日期划分区间 | 按「资产 + 账簿」直接取数会重复计数，必须过滤 active 行 |
| 3 | **折旧的存储粒度是分配行**，不是资产：`FA_DEPRN_SUMMARY` 每资产每期一行，`FA_DEPRN_DETAIL` 每分配行每期一行 | 「按成本中心出折旧费用」只能走 DETAIL |
| 4 | 所有资产变更必须先在 `FA_TRANSACTION_HEADERS` 建事务头，`TRANSACTION_TYPE_CODE` 是唯一枚举载体 | 没有事务头的资产变更在模型上不存在；审计链也挂在这里 |
| 5 | `FA_ADJUSTMENTS` 不是「资产调整单」，而是**事务的会计成分行**（成本/储备/损益），是 FA 与 GL 对账的桥 | 把它当业务单据会误解整个对账链路 |
| 6 | 折旧只由折旧程序写 `FA_DEPRN_SUMMARY/DETAIL`；其他模块（含接口）不得直接改 | 这是「折旧结果可信」的前提，也是审计要求 |
| 7 | 期间是**单向锁**：事务 → 折旧 → 关期 → Create Accounting → 传 GL；关期后不可重开 | 顺序错了只能下期调整，不能回退 |
| 8 | 调整只有**一次「费用化」机会**：一旦对某资产在某账簿选择 Amortized，之后不能再做 Expensed 调整 | 这是最容易在前端漏掉的硬约束 |
| 9 | **同财年做过减值后禁止任何回溯事务**（只能当期） | 直接决定日期选择器的可选区间与后端校验 |
| 10 | 组资产的折旧在**组级**计算与存储（`FA_BOOKS_SUMMARY`），成员不单独折旧；但成员可单独退役 | 「组」不是标签，是折旧计算单元 |
| 11 | 跨账簿转移 ≠ 复制（Mass Copy）：转移有 Opt In、账簿开关、资产状态、方法限制 | 方案 A/B 若涉及税务账，必须先判断走哪条路 |
| 12 | 资产与序列号不是同一张表：财务资产按资产号，运营资产按资产号 + 物料 + 序列；两者用独立关联（带有效期）桥接 | 自研时合并主表会在退役/换件/重装时失真 |

---

## 1. 管理模型总览

### 1.1 四层对象

```
┌─────────────────────────────────────────────────────────────┐
│ L0 配置层  账簿 / 类别 / 类别×账簿默认 / 方法 / 日历 / 惯例  │  先配置，后建资产
├─────────────────────────────────────────────────────────────┤
│ L1 主数据  FA_ADDITIONS_B/TL（资产）                        │  资产是什么
│            FA_BOOKS（资产×账簿，版本行）                     │  在哪个账簿、值多少
│            FA_DISTRIBUTION_HISTORY（分配）                   │  记到谁头上
│            FA_ASSET_HISTORY（变更历史）                      │  怎么变的
├─────────────────────────────────────────────────────────────┤
│ L2 事务    FA_TRANSACTION_HEADERS（事务头，类型枚举）         │  发生了什么
│            FA_ADJUSTMENTS（事务会计成分行）                   │  钱怎么分
│            FA_RETIREMENTS（退役）/ 接口表（批量）             │
├─────────────────────────────────────────────────────────────┤
│ L3 结果    FA_DEPRN_SUMMARY / FA_DEPRN_DETAIL（折旧）        │  折旧结果（只读）
│            FA_DEPRN_PERIODS（期间状态）                       │  期间锁
│            FA_BOOKS_SUMMARY（组资产期间快照）                 │
└─────────────────────────────────────────────────────────────┘
```

**写入方向**：L0 只被配置流程写；L1 由 L2 派生（新增/调整/转移/退役事务更新 `FA_BOOKS`）；L3 只由折旧与关期流程写。任何「直接改 L3」的做法都破坏了审计链。

### 1.2 两条主线

| 主线 | 内容 | 主要对象 |
|---|---|---|
| **纵向（资产 × 账簿）** | 一个资产在多本账簿中的财务生命：成本、折旧、账面净值 | `FA_ADDITIONS_B` → `FA_BOOKS` → `FA_DEPRN_SUMMARY/DETAIL` |
| **横向（事务时间线）** | 取得 → 调整 → 转移 → 减值/重估 → 退役/恢复 | `FA_TRANSACTION_HEADERS` + 各事务子表/接口表 |

两条主线交叉点就是 `FA_BOOKS`：横向事务改写纵向的版本行。

### 1.3 三个「单一写入口」

| 写入口 | 唯一允许的写入方 | 其他模块的正确做法 |
|---|---|---|
| 资产变更 → `FA_BOOKS` | 事务过账（`FA_TRANSACTION_HEADERS` 驱动） | 新建事务，不直接 UPDATE |
| 折旧 → `FA_DEPRN_SUMMARY/DETAIL` | 折旧程序（Calculate Depreciation） | 用计划外折旧/调整事务表达 |
| 外部取得 → `FA_MASS_ADDITIONS` | 接口导入 + Post Mass Additions | 不得直插 `FA_ADDITIONS_B` |

> 这三条是「资产模块能审计」的根，也是平台若自建资产域最该抄的部分（见 §8.3）。

---

## 2. 对象模型与关系

### 2.1 核心 ER（简化）

```
FA_BOOK_CONTROLS (book) ──1──< FA_CATEGORY_BOOKS >──1── FA_CATEGORIES_B (category)
        │                                                     │
        │ 1                                                   │ 默认方法/寿命/账户
        ▼                                                     ▼
FA_BOOKS (asset × book 版本行) ────1──── FA_ADDITIONS_B (asset master)
   │      │                                  │
   │      ├──< FA_DISTRIBUTION_HISTORY (分配历史)
   │      ├──< FA_DEPRN_SUMMARY (asset×book×period)
   │      │        └──< FA_DEPRN_DETAIL (distribution×period)
   │      └──< FA_TRANSACTION_HEADERS (事务头)
   │                 ├──< FA_ADJUSTMENTS (事务会计成分行)
   │                 ├──< FA_RETIREMENTS (退役)
   │                 └──< 来源：FA_MASS_ADDITIONS / 发票 / 租赁
   │
   ├──< FA_ASSET_HISTORY (类别/单位/描述变更历史)
   └──< FA_ASSET_KEYWORDS (资产键，CIP 归集)

FA_DEPRN_PERIODS (book × period)  — 期间开关，独立于资产
FA_BOOKS_SUMMARY (group asset × period) — 组资产折旧结果
```

### 2.2 配置层对象

| 对象 | 粒度 | 关键语义 | 证据 |
|---|---|---|---|
| `FA_BOOK_CONTROLS` | `BOOK_TYPE_CODE` | 账簿类别（Corporate / Tax）、折旧日历、期间指针、`GL_POSTING_ALLOWED_FLAG`；账簿级开关（组资产、CIP 成员、CIP 折旧、成本上限） | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fabookcontrols-17842.html) |
| `FA_CATEGORIES_B` | `CATEGORY_ID` | 资产类别；默认折旧规则按启用日期区间分段 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/facategoriesb-27793.html) |
| `FA_CATEGORY_BOOKS` | `CATEGORY_BOOK_ID` | **类别 × 账簿**默认账户：成本、清算、CIP 成本、CIP 清算、折旧费用、累计折旧 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/facategorybooks-27455.html) |
| `FA_METHODS` | `METHOD_ID` | 折旧方法；表法引用 `FA_RATES` | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/famethods-25932.html) |
| 折旧日历 / 比例日历 / 惯例 | 配置项 | 决定「年度折旧怎么切期间」「首末年怎么取比例」 | [How Depreciation Is Calculated](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-depreciation-is-calculated.html) |

**配置层的一条硬逻辑**：类别 + 账簿共同决定默认账户与默认折旧参数。同一个类别在不同账簿可以有不同默认值，所以「类别」不是全局唯一语义，必须带账簿上下文读。

### 2.3 主数据层对象

| 对象 | 粒度 | 关键语义 | 证据 |
|---|---|---|---|
| `FA_ADDITIONS_B` | `ASSET_ID` | 资产主档：`ASSET_TYPE`（Capitalized / CIP / Expensed / Group）、`CURRENT_UNITS`、`PARENT_ASSET_ID`、资产键 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/faadditionsb-6811.html) |
| `FA_ADDITIONS_TL` | 随主档 | 名称/描述多语言 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/faadditionstl-29294.html) |
| `FA_BOOKS` | **版本行** | 每资产每账簿每次事务一行；`DATE_EFFECTIVE/DATE_INEFFECTIVE` 划区间；成本、残值、方法、寿命、惯例、折旧起始日、`DEPRECIATE_FLAG` | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fabooks-14396.html) |
| `FA_DISTRIBUTION_HISTORY` | `DISTRIBUTION_ID + BOOK_TYPE_CODE` | 员工/地点/费用账户/单位；用 `DATE_INEFFECTIVE + TRANSACTION_HEADER_ID_OUT` 形成审计链；退役行以负 `TRANSACTION_UNITS` 记录 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fadistributionhistory-10775.html) |
| `FA_ASSET_HISTORY` | 资产 × 事务 × 账簿 | 类别/单位等变更历史；`DATE_INEFFECTIVE IS NULL` = 当前行 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/faassethistory-6254.html) |
| `FA_ASSET_KEYWORDS` | 资产键 KFF 组合 | CIP 成本归集与追踪的键 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/faassetkeywords-17710.html) |
| `FA_LOCATIONS` | `LOCATION_ID` | 地点主数据 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/falocations-12676.html) |

**`FA_BOOKS` 版本行怎么读**（最易错）：

```
资产 A 在账簿 CORP：
  row1: TRANSACTION_HEADER_ID_IN = 新增事务, DATE_EFFECTIVE = 2026-01-01, DATE_INEFFECTIVE = 2026-06-01
  row2: TRANSACTION_HEADER_ID_IN = 成本调整事务, DATE_EFFECTIVE = 2026-06-01, DATE_INEFFECTIVE = NULL
  → 当前成本只看 row2；历史成本看 row1。直接 SUM(COST) 会把两行相加。
```

### 2.4 事务层对象

| 对象 | 角色 | 关键语义 | 证据 |
|---|---|---|---|
| `FA_TRANSACTION_HEADERS` | 事务头 | 每笔事务一行；`TRANSACTION_TYPE_CODE` 是唯一枚举载体 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fatransactionheaders-6517.html) |
| `FA_ADJUSTMENTS` | 事务的会计成分行 | 按成本/储备/损益拆分，`SOURCE_TYPE_CODE` 标识来源；**不是**业务调整单 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/faadjustments-19190.html) |
| `FA_RETIREMENTS` | 退役事务 | `DATE_RETIRED`、`COST_RETIRED`、`UNITS`、`STATUS`、退役惯例 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/faretirements-22735.html) |
| `FA_MASS_ADDITIONS` | 批量新增接口 | `POSTING_STATUS`/`QUEUE_NAME` 驱动 Prepare/Post | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/famassadditions-27286.html) |
| `FA_MASSADD_DISTRIBUTIONS` | 批量新增分配行 | 单位/地点/员工/费用 CCID | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/famassadddistributions-7599.html) |
| `FA_MC_MASS_RATES` | 报告币汇率 | 多报表币种折算 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/famcmassrates-15294.html) |
| `FA_TRANSFERS_T` / `FA_TRANSFER_DISTS_T` | 批量转移**接口表** | 先入接口，再 Post；**不是**资产转移结果表 | [表参考 FA_TRANSFERS_T](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fatransferst-13002.html)、[FA_TRANSFER_DISTS_T](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fatransferdistst-31323.html) |

**事务类型（官方枚举，节选）**：

```
ADDITION / ADDITION VOID
ADJUSTMENT
CIP ADDITION / CIP ADDITION VOID / CIP ADJUSTMENT / CIP REVERSE
FULL RETIREMENT / PARTIAL RETIREMENT
RECLASS
REINSTATEMENT
TRANSFER / TRANSFER IN / TRANSFER IN VOID / TRANSFER OUT
UNIT ADJUSTMENT
TAX
```

> 这组枚举回答了「资产能被怎么改」：新增、调整、重分类、转移、单位调整、退役、恢复、税务、CIP。**没有**「直接改成本」这种类型，成本变化一定是 ADJUSTMENT 或 TAX 或 CIP 相关事务。

### 2.5 结果层对象

| 对象 | 粒度 | 关键语义 | 证据 |
|---|---|---|---|
| `FA_DEPRN_SUMMARY` | 资产 × 账簿 × 期间 | 本期折旧、YTD、累计折旧、bonus、减值、重估、产量法累计 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fadeprnsummary-21884.html) |
| `FA_DEPRN_DETAIL` | **分配行** × 账簿 × 期间 | 折旧费用按分配行拆到费用科目/成本中心 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fadeprndetail-26275.html) |
| `FA_DEPRN_PERIODS` | 账簿 × 期间 | 期间开/闭、折旧是否已跑 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fadeprnperiods-25938.html) |
| `FA_BOOKS_SUMMARY` | 组资产 × 账簿 × 期间 | 组资产期间汇总；回溯调整会改写历史多期 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fabookssummary-16005.html) |
| `FA_ASSET_INVOICES` | 资产 ↔ AP 发票行 | Post Mass Additions 时写入 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/faassetinvoices-4059.html) |
| `FA_INVOICE_TRANSACTIONS` | 发票行级事务 | 来源追溯 | [表参考](https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fainvoicetransactions-9777.html) |

### 2.6 关系不变量（建议直接当校验清单）

| # | 不变量 | 校验时机 |
|---|---|---|
| I1 | 资产必须属于且仅属于一本 Corporate Book（税务账为附加） | 新增 / 转移 / 复制 |
| I2 | 同一资产同一账簿同一时点只有一条 active `FA_BOOKS` 行 | 任何事务过账 |
| I3 | 资产成本 = 分配行单位成本合计；数量 = 分配行单位合计 | 新增 / 调整 / 转移 |
| I4 | 每资产每账簿每期最多一条 `FA_DEPRN_SUMMARY` | 折旧运行 |
| I5 | 每分配行每期最多一条 `FA_DEPRN_DETAIL`，且合计 = 当期 `SUMMARY` 折旧额 | 折旧运行 |
| I6 | 任何 `FA_BOOKS` 变更必须有 `FA_TRANSACTION_HEADERS` 父行 | 事务过账 |
| I7 | `CURRENT_UNITS` = 原始单位 − 累计退役单位 + 恢复单位 | 退役 / 恢复 / 单位调整 |
| I8 | 退役成本 ≤ 资产成本；退役单位 ≤ 当前单位 | 退役 |
| I9 | 已 `POSTED` 的 Mass Addition 不可回改，只能新事务调整 | 接口 / 过账 |
| I10 | 税务账资产必须来自 Corporate（Mass Copy 或受限直接事务） | 税务账写入 |
| I11 | 组资产折旧只在组级；成员不作为独立折旧单元 | 组资产配置 / 折旧 |
| I12 | 关期后该期不可再写事务/折旧 | 期间关闭 / 事务过账 |

---

## 3. 业务逻辑主线

### 3.1 取得：六条路径与取舍

| 路径 | 触发 | 事务类型 | 关键约束 | 证据 |
|---|---|---|---|---|
| 手工新增 | Add Assets | `ADDITION` | 录入即校验类别默认与资本化阈值；可存草稿 | [Considerations for Adding Assets](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/considerations-for-adding-assets.html) |
| 批量新增 | Mass Additions | `ADDITION`（Post 后） | 必须 Prepare → Post；来源可为 Payables / Receiving / Project Costing / 外部 | [Mass Additions](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/mass-additions.html) |
| 应付发票 | 发票行过账后抽取 | `ADDITION` | 行记资产科目，或费用科目 + Track as Asset；资产科目必须是类别的清算科目 | [How Payables Source Lines Are Imported](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-payables-source-lines-are-imported.html) |
| 收货即资本化 | 收货后转 Mass Additions | `ADDITION` | 物料 At Receipt、序列跟踪、Accrue at Receipt、组织关联资产账簿 | [Overview of Assets Added Upon Receipt](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/overview-of-assets-added-upon-receipt.html) |
| 项目 CIP | Project Costing 行 | `CIP ADDITION` → `CIP ADDITION`（资本化后 `ADDITION`） | CIP 不折旧，按资产键归集 | [How Project Costing Source Lines Are Imported](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-project-costing-source-lines-are-imported.html) |
| 租赁资产 | Create a Leased Asset | `ADDITION`（ROU） | 使用权资产 + 租赁负债 + 利息；分类判定见 §3.11 | [Overview of Asset Leases](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/overview-of-asset-leases.html) |

**共同规则**：

1. 新增当期可以修改全部财务信息；离开新增当期后，可改范围收窄（见 §3.2）。
2. 低于资本化阈值自动费用化（`ASSET_TYPE = EXPENSED`）；介于资本化与低值阈值之间按低值资产处理。
3. 资产号可自动生成；`TAG_NUMBER` 与资产号是两个概念（实物标签 vs 财务标识）。

### 3.2 成本与财务信息调整

可调要素：成本、残值、比例惯例、方法、寿命、费率、bonus、折旧上限；类别/分配/暂停走独立事务。

**Expensed vs Amortized（核心二选一）**：

| 方式 | 行为 | 适用 | 后果 |
|---|---|---|---|
| Expensed | 按新信息重算，差额一次性进当期 | 金额小、影响不重大 | 简单，但当期损益波动 |
| Amortized | 指定摊销起始日（可早于当期），差额当期补提后按剩余寿命摊 | 金额大、需平滑 | **该资产在该账簿此后再也不能做 Expensed 调整** |

证据：[Adjustments](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/adjustments.html)、[Guidelines for Changing Financial and Depreciation Information](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/guidelines-for-changing-financial-and-depreciation-information.html)。

**回溯限制**：

- 新增当期：可改全部财务信息。
- 之后：仅限上述要素；同财年做过减值的资产**禁止任何回溯**，只能当期。
- 全额退役资产的字段锁定。
- 删除资产：仅「新增当期 + 尚未生成会计分录」；组资产不可删，只能停用。

### 3.3 分配与转移

- 三个维度：**员工、折旧费用科目、地点**。
- 日期：不可未来；可回溯但须在当前财年，且**每资产仅一次**；新增当期转移日期固定为投入使用日。
- 不得跨 Corporate Book 转移；跨账簿要用「Transfer to Another Book」，不是转移分配。
- 折旧费用按分配行单位比例分摊，落到 `FA_DEPRN_DETAIL`。

**跨账簿转移（与 Mass Copy 的区别）**：

| 维度 | Mass Copy（Corporate → Tax） | Transfer to Another Book |
|---|---|---|
| 方向 | 通常是公司账 → 税务账 | 任意两本符合条件的账簿 |
| 前置 | 税务账挂 Corporate | Opt In + 账簿开关 `Allow transfer to another book`；跨 ledger 另需配置 |
| 资产范围 | 全部/按类别 | 仅全额、仅已资本化；排除 bonus / 重估 / 减值 / 租赁 / 组资产 |
| 方法 | 沿用/按税务规则 | **只能用 NBV 法** |
| 结果 | 税务账独立折旧 | 源账簿退役 + 目标账簿新增，两本账都有痕迹 |

证据：[Transfer Assets](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/transfer-assets.html)、[Guidelines for Transferring Assets from One Book to Another](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/guidelines-for-transferring-assets-from-one-book-to-another.html)。

### 3.4 CIP（在建工程）

- `ASSET_TYPE = CIP`，**不折旧**；成本按资产键（`FA_ASSET_KEYWORDS`）或 Project Costing 归集。
- 资本化（Capitalize）：CIP → Capitalized，设置投入使用日，成本 = 全部源行合计，按类别默认规则生成 `ADDITION`。
- **反向资本化**：仅限资本化当期且未做任何后续事务；跨期不可逆。
- 资本化后源行仍留在资产上；跨资产调整靠 Source Line Transfer。
- 税务账：CIP 可自动带入，但税务账 CIP **不可直接做事务**。

证据：[Construction-in-Process Assets](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/construction-in-process-assets.html)、[Source Line Transfers](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/source-line-transfers.html)。

### 3.5 折旧

**计算链**：

```
首年比例期间 = prorate calendar 中 prorate date 所在期间
             （半年惯例 = 财年中点）
年折旧 = f(方法, 寿命, 折旧基础, 比例期间, 资产年龄)
期间折旧 = 年折旧按折旧日历切分（平均分或按天）
费用分摊 = 期间折旧 × 分配行单位占比
```

**硬规则**：

| 规则 | 说明 |
|---|---|
| 起折 | 由 prorate date / convention 决定，不是简单「启用日次月」 |
| 顺序 | 必须先录完事务再跑折旧；可只算不关期；关期后不可重开 |
| 补做事务 | 折旧已跑但未关期时，补事务会导致该资产折旧回滚重算；关期后只能下期调整 |
| 退役当期 | 由退役惯例 + 方法决定，可能追加折旧，也可能冲回 YTD；不是「一律折到退役日」 |
| 恢复 | 在恢复当期补提退役期间漏提折旧；同期退役+恢复不补提 |
| 计划外折旧 | 立即更新 YTD/LTD 与 NBV，可正可负，累计不得超 NBV；**不可分配到具体分配行** |
| 暂停折旧 | 不单独建历史表；表法/计算法在寿命末追补 |
| 产量法 | 按期间产量/累计产量摊，退役部分需手工调产能 |

证据：[How Depreciation Is Calculated](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-depreciation-is-calculated.html)、[How Depreciation for Retirements Is Calculated](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-depreciation-for-retirements-is-calculated.html)、[How Depreciation for Reinstatements Is Calculated](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-depreciation-for-reinstatements-is-calculated.html)、[Unplanned Depreciation](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/unplanned-depreciation.html)。

### 3.6 减值与重估

**减值**：

- 触发：账面价值 > 可收回金额（净售价与使用价值孰高）。
- 资产不可单独估计时，按现金产出单元（CGU）计算，再按比例分摊。
- 转回上限 = min(可收回金额, 假设从未减值的历史 NBV)。
- 减值后同财年禁止回溯事务；减值事务本身可回滚/删除（未过账前）。

证据：[Asset Impairments](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/asset-impairments.html)、[Impairment Loss Reversals](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/impairment-loss-reversals.html)。

**重估**：

| 方法 | 处理 |
|---|---|
| Cost 法 | 按比例重估原值与累计折旧；累计减值不动 |
| NBV 法 | 先冲销累计折旧与累计减值，再按净值重估 |

- 增值：先冲以前减值损失进损益，余额进重估准备。
- 贬值：先冲重估准备余额，不足部分进损益。
- 已全额折旧资产可重估（产量法除外）；Cost 法需 life extension factor。

证据：[Overview of Revaluing Assets](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/overview-of-revaluing-assets.html)、[Guidelines for Revaluing Fully Reserved Assets](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/guidelines-for-revaluing-fully-reserved-assets.html)。

### 3.7 退役与恢复

| 维度 | 取值 | 规则 |
|---|---|---|
| 范围 | 全退 / 部分 | 全退 = 全部单位 + 全部成本 |
| 类型 | Unit / Cost / Source Line | Unit 按数量算成本，**税务账与 CIP 不允许**；Cost 按金额摊到分配行；Source Line 按源行退 |
| CIP | 只允许全成本退役 | 不允许数量退役/部分退役 |
| 组资产 | 成员可单独退役 | 也可在组上直接录清理费/售价（Adjust Retirement） |

**损益公式（官方）**：

```
Gain/Loss = Proceeds of Sale − Cost of Removal − NBV Retired + Revaluation Reserve Retired
```

- 分录按三段出：售价、拆除费、NBV/累计折旧与成本；可配置分设或合并损益科目。
- 恢复（Reinstatement）：在 `FA_RETIREMENTS` 上打失效标记，并新增 `FA_BOOKS` 行恢复成本；折旧按恢复规则重算。
- 单位退役直接减 `CURRENT_UNITS`；成本退役单位不变，退役成本在分配行间均摊。

证据：[Considerations for Retiring Assets](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/considerations-for-retiring-assets.html)、[Review Journal Entries for Retirement Transactions](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/review-journal-entries-for-retirement-transactions.html)、[Reinstate Assets](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/reinstate-assets.html)。

### 3.8 组资产

- 组成本 = 成员成本合计；**折旧在组级计算与存储**（`FA_BOOKS_SUMMARY`），成员不单独折旧。
- 成员类型可为 Capitalized / CIP；组类型只能是 Group。
- 成员可单独退役；组级可录清理费与售价，冲组累计折旧。
- 复制到税务账：税务账允许组则组 + 成员一并复制；不允许则成员作为独立资产复制；组调整（储备转移/退役调整/计划外折旧）不复制。

证据：[Group Assets](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/group-assets.html)、[Group Asset Depreciation](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/group-asset-depreciation.html)、[Adjust Retirements for Group Assets](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/adjust-retirements-for-group-assets.html)。

### 3.9 审批与期间

**审批**：

- 覆盖新增、调整、转移、退役（含批量）。
- 规则按「事务类型 × 属性类别」挂载：资产明细、分配、成本中心、提交人/创建人/编制人、来源。
- 未通过审批的事务不进入过账；错误可在 Transaction Console 纠正。

证据：[Overview of Oracle Assets Approvals](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/overview-of-oracle-assets-approvals.html)、[Define Approval Rules](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/define-approval-rules.html)。

**正确顺序（不可打乱）**：

```
录入/审批全部事务 → Calculate Depreciation → 关闭期间
→ Create Accounting（Draft 或 Final）→ Transfer to GL → Post to GL
```

- Draft：只估算，不传 GL、不过账。
- Final：生成日记账，可传可过账。
- 关期后只能后续期间调整；回溯受「减值同财年禁回溯」「转移须当财年」约束。

证据：[Run the Create Accounting for Assets Process](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/run-the-create-accounting-for-assets-process.html)、[How can I execute additional transactions after processing depreciation?](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-can-i-execute-additional-transactions-after-processing.html)。

### 3.10 物理盘点

- 纳入条件：资产勾选 `In physical inventory`。
- 匹配顺序：资产号 → 标签号 → 序列号 → 描述/类别/资产键/型号/制造商。
- 比对状态：`Fully Matched` / `Difference` / `Asset not in book` / `Noninventory asset` / `Multiple matches`。
- 纠正动作：位置差异→转移；账多→退役；账少→恢复单位或新增；数据错→改唯一键后置 `New` 重跑。

证据：[Overview of Physical Inventory](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/overview-of-physical-inventory.html)、[How Physical Inventory Comparison Data Is Processed](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-physical-inventory-comparison-data-is-processed.html)、[Physical Inventory Corrective Actions](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/physical-inventory-corrective-actions.html)。

### 3.11 租赁资产

1. 分类判定：所有权转移、廉价购买选择权、租期 ≥ 75%、现值 ≥ 90%、专用资产；全不满足为经营租赁（具体准则配置以环境为准）。
2. 付款计划：账簿级或资产级，可拆分为资产级。
3. 付款类型：periodic / variable / other，加初始直接费用、预付、购买价、残值、终止罚金。
4. 融资租赁：计提折旧 + 负债利息（按利息到期日所在期）；经营租赁：计租赁费用。
5. `Exclude from Liability` / `Exclude from Cost` 控制是否计入负债与资产成本。
6. 终止按终止日处理，终止后负债重算（公式待核对）。

证据：[Overview of Asset Leases](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/overview-of-asset-leases.html)、[Guidelines for Classifying Leases](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/guidelines-for-classifying-leases.html)、[Lease Termination](https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/lease-termination.html)。

---

## 4. 关键状态机

### 4.1 事务生命周期

```
草稿(仅新增/退役可存) → 提交/审批 → 过账(生成 FA_BOOKS 行)
      → Create Accounting(Draft/Final) → 传 GL → 过账 GL
```

- 审批未过：不生成资产财务行。
- 已过账未关期：可回滚重算（该资产折旧）。
- 已关期：不可回退，只能下期事务。

### 4.2 Mass Additions

```
NEW ──Prepare──▶ POST ──Post──▶ POSTED
 │                 ▲
 ├──▶ ON HOLD ─────┘
 ├──▶ SPLIT（中间态）
 ├──▶ MERGED（中间态）
 ├──▶ COST ADJUSTMENT ──▶ POSTED（对已过账资产追加成本）
 └──▶ DELETE
```

### 4.3 期间

```
Open ──跑折旧──▶ Depreciation Run ──关期──▶ Closed
                                            │
                                     不可重开；只能下期调整
```

### 4.4 资产 × 账簿

```
Active ──部分退役──▶ Partially Retired ──全退──▶ Fully Retired
   ▲                                              │
   └────────────── Reinstatement ◀────────────────┘
```

### 4.5 退役

```
Draft → Approved → Posted ──Reinstate──▶ Reinstated
```

---

## 5. 会计与对账锚点

| 锚点 | 作用 |
|---|---|
| Asset Clearing（成本清算） | AP 与 FA 的对账锚；发票入清算、资产新增冲清算 |
| CIP Clearing | CIP 成本归集与资本化对账 |
| `FA_ADJUSTMENTS` | 事务的会计成分行，FA 侧对账明细 |
| SLA 事件（`EVENT_ID`） | 折旧/事务 → 子分类账分录的桥 |
| 标准对账报表 | Cost Detail/Summary、Reserve Detail/Summary、CIP Detail/Summary、Cost Clearing Reconciliation、Journal Entry Reserve Ledger、Asset Balances Register、Asset Register |

**关键分录（简化）**：

| 事务 | 分录 |
|---|---|
| AP 采购 | Dr Asset Clearing / Cr AP Liability |
| 资产新增 | Dr Asset Cost / Cr Asset Clearing |
| 折旧 | Dr Depreciation Expense（按分配行）/ Cr Accumulated Depreciation |
| 退役 | Dr 累计折旧、Dr 售价清算、Dr 拆除费；Cr 资产成本、Cr 售价收益、Cr 拆除费清算；差额进损益 |
| 减值 | Dr Impairment Loss / Cr Accumulated Impairment |
| 重估增值 | Dr Asset Cost / Cr Revaluation Reserve（先冲以前减值） |

> 结论：FA 的「账」不是一张资产表，而是「事务成分行 + 折旧明细 + SLA 事件」三者对齐。少任何一环，对账就断。

---

## 6. 业务规则速查（硬约束）

| # | 约束 | 规则 | 违反后果 |
|---|---|---|---|
| R1 | 日期 | 转移不得未来；回溯须当财年且每资产一次 | 事务被拒 |
| R2 | 日期 | 同财年做过减值 → 禁止回溯 | 只能当期 |
| R3 | 调整 | 某资产某账簿选过 Amortized → 不能再 Expensed | 只能继续摊 |
| R4 | 删除 | 仅新增当期 + 未生成分录；组资产不可删 | 只能退役/停用 |
| R5 | 退役 | CIP 只允许全成本退役；税务账不允许数量退役 | 事务被拒 |
| R6 | 跨簿 | 跨 Corporate Book 禁止；跨账簿需 Opt In + 账簿开关 + 资产状态 | 不可转移 |
| R7 | 折旧 | 关期后不可再补事务；补事务须未关期 | 只能下期调整 |
| R8 | 折旧 | 计划外折旧不可分配到具体分配行 | 只能资产级 |
| R9 | 组资产 | 成员不单独折旧；折旧只在组级 | 数据口径错 |
| R10 | 成本 | 成本变化必须走事务；不得直接改 `FA_BOOKS` | 审计断链 |
| R11 | 数量 | 退役单位 ≤ 当前单位；`CURRENT_UNITS` 必须闭合 | 数量为负/对不上 |
| R12 | 期间 | 已关闭期间拒绝任何写入 | 只能后续期间 |

---

## 7. 十个常见误用

1. **把 `FA_BOOKS` 当一行一资产**：忘记版本行，成本/数量翻倍。
2. **用 `FA_DEPRN_SUMMARY` 拆成本中心**：SUMMARY 只有资产级，必须走 DETAIL。
3. **把 `FA_ADJUSTMENTS` 当调整单**：它其实是会计成分行，业务调整看事务头 + 类型。
4. **以为退役当期一律折到退役日**：实际由惯例决定，可能冲回 YTD。
5. **在关期后补录事务**：系统不允许，只能下期调整。
6. **先跑折旧再补事务**：会导致该资产折旧回滚重算，且可能影响已出报表。
7. **把税务账当第二本「随便改」的账**：税务账有独立事务限制（CIP、数量退役、跨账簿）。
8. **用 Mass Copy 代替跨账簿转移**：两者前置条件、资产范围、方法限制完全不同。
9. **把组资产当标签**：组是折旧计算单元，成员不单独折旧。
10. **在平台侧合并「资产」与「序列号」**：财务资产与运营资产是两套主数据，用带有效期的关联桥接。

---

## 8. 对本平台的映射建议（研究结论，不实施）

### 8.1 若建资产域，四层对象骨架

| 层 | 建议对象 | 说明 |
|---|---|---|
| 配置 | `asset_book`、`asset_category`、`asset_category_book`、`depreciation_method`、`depreciation_calendar`、`prorate_convention` | 类别默认值必须带账簿上下文 |
| 主数据 | `asset`、`asset_book`（**版本行**）、`asset_assignment`（分配历史）、`asset_history` | `asset_book` 不要做成一行一资产 |
| 事务 | `asset_transaction`（类型枚举）、`asset_transaction_line`（会计成分）、`asset_retirement`、`asset_impairment`、`asset_revaluation`、`asset_transfer`、`asset_mass_addition` | 所有变更先建事务头 |
| 结果 | `asset_depreciation_summary`、`asset_depreciation_detail`（**分配行粒度**）、`asset_period`、`asset_group_summary` | 只读投影，折旧程序唯一写入口 |
| 交接 | `asset_handoff` / `asset_handoff_line`（方案 A） | 见专门文档，不属资产主数据 |

### 8.2 与现有对象的连接点

| 现有对象 | 与资产域的关系 |
|---|---|
| `purchase_order_line`（`asset` 行） | 资产来源；`asset_category_code` / `capitalization_flag` / `capitalization_date` 已在 schema |
| `receipt` / `purchase_receipt_delivery_line` | 收货即资本化的触发与数量来源 |
| `serial_number` | 运营身份；与 `asset` 一对一（或一带有效期）关联，**不合并** |
| `vendor_invoice_line` | 成本定稿与 IPV 来源（方案 A 的 T2 时点） |
| `project` / `project_task` | CIP 归集维度 |
| `employee` | 保管人/使用人（分配维度） |
| `work_order` | 保养/维修，不产生资产财务事务 |

### 8.3 三条不可破的模型原则

1. **版本行**：资产 × 账簿的财务状态不能原地覆盖；每次事务插新行 + 失效旧行。否则历史成本、历史折旧、审计全部无法复现。
2. **分配行粒度**：折旧结果必须能按「费用科目/成本中心/地点/员工」拆开；只在资产级存一个数，后续无法出管理口径。
3. **单一写入口**：资产变更只走事务；折旧只走折旧程序；外部取得只走接口表 + 过账。任何「管理后台直接改」都是第二套账的起点。

### 8.4 与方案 A/B/C 的关系

- **A（交接）**：只用到「来源 + 成本 + 类别 + 日期 + 序列」；本稿的对象模型主要用于**校验对方字段与规则**，不要求在平台落地。
- **B（轻台账）**：落地 §8.1 的「主数据层 + 结果层（不含折旧计算）」；仍不出分录。
- **C（完整 FA）**：四层全落，且必须先有 GL/期间/科目；否则资产模块无处落账（参见 `spec-project-g15-finance-boundary-2026-11-04.md` 的 `ledger_scope`）。

---

## 9. 待验证清单

以下项在 26C 文档/表参考中未能完全确认，落地前需以目标环境核对：

- [ ] `FA_ADJUSTMENTS`、`FA_MASS_ADDITIONS`、`FA_ASSET_INVOICES`、`FA_INVOICE_TRANSACTIONS`、`FA_LOCATIONS`、`FA_CATEGORIES_B`、`FA_METHODS`、`FA_ADDITIONS_TL` 的精确主键与粒度。
- [ ] `FA_BOOKS` 唯一键的官方组成（本文按「版本行 + 生效区间」描述，未断言 PK 列组合）。
- [ ] 退役/调整可回溯的**最早期间**边界（仅确认「摊销起始日可早于当期」）。
- [ ] 组资产成员退役对组折旧的具体算法。
- [ ] 租赁终止时负债重算公式。
- [ ] Create Accounting（Draft）是否写入 `FA_ADJUSTMENTS`。
- [ ] 产量法是否另建历史行（仅确认 `PRODUCTION` 列在 SUMMARY/DETAIL）。
- [ ] `FA_TRANSFER_DETAILS` 是否存在于 Fusion（表参考中仅确认接口表 `FA_TRANSFERS_T` / `FA_TRANSFER_DISTS_T`）。
- [ ] 资本化阈值与低值资产阈值的**取值口径**（Asset Cost vs Unit Cost 的比较规则在具体版本中的实现）。

---

## 10. 来源

- Using Assets 26C 目录：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/toc.htm>
- Asset Lifecycle Management 概览：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/overview-of-asset-lifecycle-management.html>
- Mass Additions：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/mass-additions.html>
- How Mass Additions Queues Are Set：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-mass-additions-queues-are-set.html>
- Split Mass Additions：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/split-mass-additions.html>
- Merge Mass Additions：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/merge-mass-additions.html>
- How Posted Mass Additions Are Processed：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-posted-mass-additions-are-processed.html>
- Add Assets 注意事项：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/considerations-for-adding-assets.html>
- Adjustments：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/adjustments.html>
- 财务与折旧信息变更指南：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/guidelines-for-changing-financial-and-depreciation-information.html>
- Transfer Assets：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/transfer-assets.html>
- 跨账簿转移前置条件：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/prerequisites-for-transferring-assets-to-another-book.html>
- CIP Assets：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/construction-in-process-assets.html>
- Source Line Transfers：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/source-line-transfers.html>
- How Depreciation Is Calculated：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-depreciation-is-calculated.html>
- 退役折旧：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-depreciation-for-retirements-is-calculated.html>
- 恢复折旧：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-depreciation-for-reinstatements-is-calculated.html>
- Unplanned Depreciation：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/unplanned-depreciation.html>
- 暂停/恢复折旧指南：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/guidelines-for-suspending-and-resuming-depreciation.html>
- Asset Impairments：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/asset-impairments.html>
- Impairment Loss Reversals：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/impairment-loss-reversals.html>
- Overview of Revaluing Assets：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/overview-of-revaluing-assets.html>
- 全额折旧资产重估：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/guidelines-for-revaluing-fully-reserved-assets.html>
- 退役注意事项：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/considerations-for-retiring-assets.html>
- 退役分录：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/review-journal-entries-for-retirement-transactions.html>
- Reinstate Assets：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/reinstate-assets.html>
- Group Assets：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/group-assets.html>
- Group Asset Depreciation：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/group-asset-depreciation.html>
- 组资产退役调整：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/adjust-retirements-for-group-assets.html>
- Assets 审批概览：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/overview-of-oracle-assets-approvals.html>
- 审批规则：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/define-approval-rules.html>
- Create Accounting for Assets：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/run-the-create-accounting-for-assets-process.html>
- 物理盘点概览：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/overview-of-physical-inventory.html>
- 盘点比对处理：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-physical-inventory-comparison-data-is-processed.html>
- 盘点纠正动作：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/physical-inventory-corrective-actions.html>
- 资产租赁概览：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/overview-of-asset-leases.html>
- 租赁分类指南：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/guidelines-for-classifying-leases.html>
- 租赁终止：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/lease-termination.html>
- 表参考（26C oedmf）：
  - `FA_BOOK_CONTROLS` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fabookcontrols-17842.html>
  - `FA_CATEGORIES_B` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/facategoriesb-27793.html>
  - `FA_CATEGORY_BOOKS` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/facategorybooks-27455.html>
  - `FA_METHODS` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/famethods-25932.html>
  - `FA_ADDITIONS_B` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/faadditionsb-6811.html>
  - `FA_ADDITIONS_TL` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/faadditionstl-29294.html>
  - `FA_BOOKS` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fabooks-14396.html>
  - `FA_DISTRIBUTION_HISTORY` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fadistributionhistory-10775.html>
  - `FA_ASSET_HISTORY` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/faassethistory-6254.html>
  - `FA_ASSET_KEYWORDS` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/faassetkeywords-17710.html>
  - `FA_LOCATIONS` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/falocations-12676.html>
  - `FA_TRANSACTION_HEADERS` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fatransactionheaders-6517.html>
  - `FA_ADJUSTMENTS` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/faadjustments-19190.html>
  - `FA_RETIREMENTS` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/faretirements-22735.html>
  - `FA_MASS_ADDITIONS` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/famassadditions-27286.html>
  - `FA_MASSADD_DISTRIBUTIONS` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/famassadddistributions-7599.html>
  - `FA_MC_MASS_RATES` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/famcmassrates-15294.html>
  - `FA_TRANSFERS_T` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fatransferst-13002.html>
  - `FA_TRANSFER_DISTS_T` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fatransferdistst-31323.html>
  - `FA_DEPRN_SUMMARY` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fadeprnsummary-21884.html>
  - `FA_DEPRN_DETAIL` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fadeprndetail-26275.html>
  - `FA_DEPRN_PERIODS` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fadeprnperiods-25938.html>
  - `FA_BOOKS_SUMMARY` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fabookssummary-16005.html>
  - `FA_ASSET_INVOICES` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/faassetinvoices-4059.html>
  - `FA_INVOICE_TRANSACTIONS` <https://docs.oracle.com/en/cloud/saas/financials/26c/oedmf/fainvoicetransactions-9777.html>
