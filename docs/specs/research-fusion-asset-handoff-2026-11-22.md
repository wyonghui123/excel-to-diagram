# 方案 A 细化：资产交接面 ↔ Oracle Fusion Fixed Assets（Mass Additions）

> 关联：[research-fusion-asset-management-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-asset-management-2026-11-22.md)（总览与 A/B/C 定位）、[spec-project-g15-finance-boundary-2026-11-04.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-project-g15-finance-boundary-2026-11-04.md#L110)（固定资产不建）、[spec-purchase-order-object-model-2026-11-01.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-purchase-order-object-model-2026-11-01.md)（PO asset 行）
> 状态：研究稿，**不实施、不提交**；结论只用于后续财务 FA 规划输入
> 范围：方案 A（不自建 FA，只做「资产交接清单」并对接外部 FA）在 Fusion 侧的机制细化
> 日期：2026-11-22

---

## 0. 结论摘要

| # | 问题 | 结论 |
|---|---|---|
| 1 | 方案 A 的对接点到底是什么 | 不是「资产表」，是 **Fusion 的 Mass Additions 接口表 + Prepare/Post 两段作业**。平台产出的是「待过账候选行」，不是资产 |
| 2 | 平台该走哪条入口 | **首选 Receiving 入口**（收货即产生候选），**发票只做成本定稿**；Payables 入口只在「先票后货 / 服务类资产」时启用；FBDI 入口用于批量补录与历史迁移 |
| 3 | 交接触发时点 | **收货过账即生成 PENDING 候选**（数量、序列、位置、类别）；**发票匹配后转 READY**（成本定稿）；FA 过账后可回写 HANDED_OFF。三态对应 Fusion 的 `NEW → POST → POSTED` |
| 4 | 成本口径 | 收货口径是**暂估**（收货价 + 可资本化杂费），发票口径是**最终**（含 IPV、不可抵扣税、运费分摊；付款折扣不可资本化）。方案 A 必须显式记录「本次交接用的是哪一版成本」 |
| 5 | 幂等键 | `(source_type, source_doc_type, source_doc_id, source_line_id, serial_no)`；同一收货行不重复导入是 Fusion 侧已有行为，平台侧必须提前保证 |
| 6 | 一收货行多资产 | 必须**按序列号或数量拆行**（Fusion 一条 Mass Addition 行 = 一个资产）。qty>1 且无序列时不做自动拆分，落异常队列 |
| 7 | 拆分/合并 | Fusion 支持 `SPLIT`（一拆多）与 `MERGED`（多合一）；但已 `POSTED` 的只能走 `Add to Asset` / 转移 / 调整，**不能回退成 Mass Addition 重来** |
| 8 | 低值资产 | Fusion 有「Prepare Asset Transaction Data」阈值判定与 `EXPENSED` 资产类型；平台侧只需保留 `capitalization_flag` + 阈值判定结果，不自行决定记账 |
| 9 | 回执与对账 | Fusion 不回传「资产号 → 源单」的标准回执时，用 `getAssetInformation` / 报表导出做**单向核对**；平台侧必须有 `external_asset_number` 回填位与「未回执超期」告警 |
| 10 | 演进到 B/C 的分水岭 | 仍是「要不要出分录」。A→B 只加台账字段不改交接契约；B→C 必须先有 GL/期间/科目，否则资产模块无处落账 |

---

## 1. 方案 A 的边界再定义

### 1.1 交接面是什么

```
平台（L1 业务事实）                         外部 FA（法定账簿）
┌──────────────────────────────┐          ┌───────────────────────────┐
│ PO asset 行                  │          │ FA_MASS_ADDITIONS         │
│  └ 收货行（数量/序列/库位）  │  交接    │  ├ FA_MASSADD_DISTRIBUTIONS│
│  └ 发票行（成本/税/杂费）    │ ──────▶  │  └ FA_MC_MASS_RATES        │
│  └ 资产交接清单（本稿新增）  │ ◀──────  │ Prepare → Post → 资产      │
└──────────────────────────────┘  回执    └───────────────────────────┘
```

交接面只承载三件事：**是什么（标识/类别/描述）**、**值多少（成本构成）**、**什么时候算启用（日期/地点/保管人）**。

### 1.2 交接面不是什么

| 不做 | 原因 |
|---|---|
| 资产主数据（资产号、账簿、折旧方法） | 归外部 FA；平台只存 `external_asset_number` 回填位 |
| 折旧、期间关闭、税会差异 | 方案 A 的核心取舍（见总览 §8.3） |
| 分录 / GL / 科目余额 | 平台无 GL；`expense_account_code` 仅作业务参考与匹配用 |
| 资产转移、退役、重估 | 外部 FA 的职责；平台最多提供「处置申请」业务单据，不在此稿范围 |
| 资产盘点 | 若未来做轻台账（方案 B）再复用 `inventory_count` 模式 |

### 1.3 与财务边界的对齐

`spec-project-g15-finance-boundary-2026-11-04.md` 已明确「固定资产 = 不建」。方案 A **不违反**该边界：它不产生会计事实（L2），只把 L1 业务事实整理成外部系统可消费的候选行。真正的法定账簿仍只有一个（外部 FA）。

> 红线：交接清单**不得**成为第二套资产台账。判据——它必须能被「收货行 + 发票行」完全重算出来；一旦允许人工直接新增/修改成本，就已经越界。

---

## 2. 交接面在 Fusion 中的位置：三条入口对比

Fusion 的 Mass Additions 有三个来源，方案 A 必须选一条主路径并明确其余两条的例外场景。

| 维度 | Payables 入口 | Receiving 入口（推荐为主） | FBDI / 外部入口 |
|---|---|---|---|
| 触发 | 应付发票行过账后自动抽取 | 收货后跑 `Transfer Receipts to Mass Additions` | 上传 CSV → `erpintegrations` 导入 |
| 前置条件 | 发票行记入资产科目，或费用科目 + `Track as Asset`；资产科目必须是某资产类别的 Asset Clearing / CIP Clearing；发票已批准、已过账到 GL、GL 日期 ≤ 进程日期；Payables 与目标 Corporate Book 同 Ledger | 物料 `Create Fixed Asset = At Receipt`；`Enable Asset Tracking = Full Lifecycle` 或 `Not Tracked`；`Accrue at Receipt`；库存组织关联 Assets Corporate Book；PO 在 opt-in 截止日之后创建；目的地为 Expense 或 Inventory；仅非项目采购 | 无业务前置，只有字段与校验前置；适合历史迁移、批量补录、非采购来源 |
| 成本口径 | 发票净额 + 可资本化税/杂费 | 收货暂估（后续发票差异可回补） | 由提交方给定，最容易被误用 |
| 启用日 | 发票相关日期 / 手工指定 | **收货日** | 提交方指定 |
| 数量/序列 | 无序列，按发票行数量 | 序列号随收货带入 | 需自行展开 |
| 幂等 | 同一发票行不会重复导入 | 依赖收货作业幂等 | 无天然幂等，靠文件去重 |
| 适用 | 服务类资产、先票后货、无 PO 的资本化采购 | 标准「采购 → 收货 → 转固」 | 迁移/补录/异常修正 |

**选择结论**

1. **主路径 = Receiving 入口**：平台的强项正是「PO 行 → 收货行 → 序列号」，天然对齐 Receiving 的三项前置条件（资产标记、序列跟踪、权责发生制）。
2. **Payables 入口作为补充**：服务类资产（无实物流）、无 PO 的零星采购、先票后货场景。平台侧表现为「发票行标记 `capitalization_flag` 且无收货行」。
3. **FBDI 入口只用于两类事**：历史数据迁移；Fusion 主路径失败后的人工补录。**不能**作为常规通道，否则幂等与对账都会失控。

> 待验证：`Transfer Receipts to Mass Additions` 的具体作业名与调度位置（Oracle Maintenance 内），以及是否支持按库存组织/日期范围选择。落地前必须以目标环境实际菜单为准。

---

## 3. Mass Additions 字段契约

### 3.1 三张表的分工

| 表 | 作用 | 方案 A 是否必须写 |
|---|---|---|
| `FA_MASS_ADDITIONS` | 候选行主表：标识、类别、成本、日期、来源、队列状态、DFF | **必须** |
| `FA_MASSADD_DISTRIBUTIONS` | 成本分配行：金额、账户、数量（一个候选行可多分配） | 多成本要素/多账户时**必须** |
| `FA_MC_MASS_RATES` | 报告币种金额与汇率 | 有报告币/多币种时**必须** |

### 3.2 主表关键字段（交接清单最小集）

| Fusion 字段 | 长度/类型 | 必填 | 方案 A 来源 | 说明 |
|---|---|---|---|---|
| `ASSET_NUMBER` | 30 | 否 | 平台 `asset_handoff_line.asset_number` | 空则 FA 自动生成；建议平台**不预生成**，避免与 FA 编码规则冲突 |
| `TAG_NUMBER` | 15 | 否 | 可空 | 实物标签号，全局唯一；与资产号不是一个概念 |
| `DESCRIPTION` | 80 | **是** | PO 行描述 + 序列号 | 超长需截断策略，不能静默丢 |
| `ASSET_CATEGORY_ID` | number | **是** | PO 行 `asset_category_code` → 映射表 | FA 侧主键；平台存 code，交接时转换 |
| `BOOK_TYPE_CODE` | string | 是（实际） | 法人/账簿映射 | 目标 Corporate Book |
| `DATE_PLACED_IN_SERVICE` | date | 否 | 收货日 / `capitalization_date` | 空则取当前开放期首/末日（**不可依赖**，必须显式给） |
| `FIXED_ASSETS_COST` | number | **是** | 成本快照（见 §5） | 与分配行合计必须一致 |
| `PAYABLES_UNITS` / `FIXED_ASSETS_UNITS` | number | 否 | 收货数量 | 数量口径不一致时要说明取哪个 |
| `PAYABLES_CODE_COMBINATION_ID` | number | 否 | 科目映射 | 影响 FA 侧默认账户与类别推导 |
| `FEEDER_SYSTEM_NAME` | string | 否 | 固定 `PLATFORM` | 追溯用，建议必填 |
| `INVOICE_NUMBER` / `VENDOR_NUMBER` / `PO_NUMBER` | string | 否 | 发票/供应商/PO | 对账三件套，建议全填 |
| `POSTING_STATUS` / `QUEUE_NAME` | string | 是 | 平台状态映射 | 见 §4 |
| `ASSET_TYPE` | enum | 否 | `CAPITALIZED` / `CIP` / `GROUP` / `EXPENSED` | 低值资产用 `EXPENSED` |
| `DEPRECIATE_FLAG` | flag | 否 | 默认 `YES` | 土地等例外才 `NO` |
| `SALVAGE_VALUE` | number | 否 | 默认 0 | — |
| `PARENT_ASSET_ID` / `ADD_TO_ASSET_ID` | number | 否 | 合并 / 成本调整用 | 见 §6 |
| `AMORTIZE_FLAG` | flag | 否 | 默认 `NO` | 调整行是否期间分摊 |
| `DEPRN_RESERVE` / `YTD_DEPRN` | number | 否 | 仅迁移用 | 新增资产必须为 0/空 |
| `ACCOUNTING_DATE` | date | 否 | FA 侧期间 | 平台不生成，交给 FA |
| `ATTRIBUTE1..30`（DFF） | string | 否 | 平台单据号/序列号/保管人 | **建议至少落 3 个**：平台单号、序列号、来源系统 |

### 3.3 平台 → Fusion 的映射纪律

1. **code 与 id 分离**：平台存 `asset_category_code`（已在 `purchase_order_line.yaml` 存在），交接时按目标环境映射成 `ASSET_CATEGORY_ID`；映射表独立维护、可版本化。
2. **超长字段显式截断**：`DESCRIPTION` 80、`ASSET_NUMBER` 30、`TAG_NUMBER` 15；截断规则与原文保留在平台侧，不靠对方报错发现。
3. **必填三件套**：`DESCRIPTION` + `ASSET_CATEGORY_ID` + `FIXED_ASSETS_COST`。缺任一，交接清单不允许进入 READY。
4. **日期必填**：`DATE_PLACED_IN_SERVICE` 必须显式给（收货日或 `capitalization_date`），不依赖 FA 默认开放期。
5. **金额一致性**：`FIXED_ASSETS_COST` = 分配行合计；报告币金额 = 本位币 × 快照汇率（写入 `FA_MC_MASS_RATES`，不实时取汇率）。

> 证据：字段长度与含义来自 Oracle 表参考 `FAMASSADDITIONS`（24d）；必填与默认行为来自 Mass Additions 章节与「How Fixed Asset Mass Additions Import Data Is Processed」。

---

## 4. 状态机与异常闭环

### 4.1 Fusion 侧状态

| 状态 | 含义 | 谁能进入 |
|---|---|---|
| `NEW` | 新导入，待准备 | 任一来源导入 |
| `ON HOLD` | 挂起，不参与过账 | 人工或校验规则 |
| `POST` | 已准备，待过账 | Prepare 通过 |
| `POSTED` | 已生成资产 | `Post Mass Additions` |
| `SPLIT` | 一拆多（中间态） | 人工拆分 |
| `MERGED` | 多合一（中间态） | 人工合并 |
| `COST ADJUSTMENT` | 成本调整（对应 `POST ADD TO ASSET`） | 对已过账资产追加成本 |
| `DELETE` | 删除/作废 | 人工 |

要点：

- `POSTING_STATUS` 与 `QUEUE_NAME` **基本一致但不等价**：拆分/合并/自定义队列时会分叉，所以**不能只用一个字段当状态**。
- `POSTED` 不可回退。要改只能走「调整 / 转移 / 退役」。
- `Prepare Asset Transaction Data` 会做阈值判定（资本化阈值），判定结果可能改变 `ASSET_TYPE` 或直接不入资产。

### 4.2 平台侧交接状态机（建议）

```
DRAFT ──submit──▶ PENDING ──发票匹配──▶ READY ──导出/接口──▶ SENT
                    │                     │                    │
                    │                     │                    ├─回执成功─▶ HANDED_OFF
                    └────异常────▶ EXCEPTION ◀────失败/拒绝────┘
                                     │
                                 修正后回到 PENDING / READY
```

| 平台状态 | 触发 | 与 Fusion 的对应 |
|---|---|---|
| `DRAFT` | 收货过账后生成候选（字段未齐） | 无（尚未出平台） |
| `PENDING` | 必填齐全，等成本定稿 | 对应 `NEW` 的语义 |
| `READY` | 发票匹配完成，成本锁定 | 对应 `POST` 的语义 |
| `SENT` | 已导出/已调用接口，等回执 | 在 FA 侧为 `NEW`/`ON HOLD` |
| `HANDED_OFF` | 拿到资产号回执 | `POSTED` |
| `EXCEPTION` | 校验失败/被 FA 拒绝/超期无回执 | `ON HOLD` / `DELETE` |
| `CANCELLED` | 业务取消（退货、作废） | 需在 FA 侧同步 `DELETE`（若已 `POSTED` 则走退役） |

### 4.3 异常闭环（必须闭环，不能只落日志）

| 异常 | 检测点 | 处置 |
|---|---|---|
| 缺必填（描述/类别/成本） | 平台 → READY 前 | 阻断，落 `EXCEPTION` + 责任字段 |
| 类别 code 在目标环境不存在 | 导出前映射校验 | 阻断，提示维护映射表 |
| 金额与分配行不符 | 导出前 | 阻断（硬校验，不可覆盖） |
| Fusion 侧 `ON HOLD` | 回执/人工核对 | 平台转 `EXCEPTION`，记录原因码 |
| 超期无回执 | 定时任务 | 告警 + 转 `EXCEPTION`，不自动重发（防重复资产） |
| 重复候选（同收货行） | 幂等键唯一约束 | 合并或拒绝，**不静默通过** |
| 已 `POSTED` 后业务退货 | 平台退货单 | 生成「冲销/退役申请」，不删除历史交接行 |

> 原则：平台侧状态是**投影**，Fusion 才是资产的真相。任何冲突以 FA 为准，平台只负责记录差异并告警。

---

## 5. 成本与时点

### 5.1 两个时点，两套金额

| 时点 | 触发 | 成本构成 | 风险 |
|---|---|---|---|
| T1 收货 | 收货过账 | 收货价 + 可资本化杂费（暂估） | 后续发票差异（IPV）、运费、税差未反映 |
| T2 发票匹配 | 三单匹配完成 | 发票净额 + 可资本化税 + 分摊运费/杂费；含 IPV | 可能高于/低于 T1 |

方案 A 的选择：

- **默认按 T2 定稿**（`READY` 需要发票匹配完成），T1 只用于「长期无票但必须转固」的例外，且必须标记成本版本 `cost_basis = RECEIPT_ESTIMATE`。
- 若 FA 已按 T1 过账，T2 差异走 **`Add to Asset`（成本调整）**，不重新导入。

### 5.2 可资本化 / 不可资本化（Fusion 口径）

| 项 | 是否资本化 | 说明 |
|---|---|---|
| 货款净额 | 是 | 基础成本 |
| 不可抵扣税 | 是 | `tax_recoverable = false` 时单列 `non_recoverable_tax_amount`（平台已有字段） |
| 可抵扣税 | 否 | 进项税，不进资产成本 |
| 运费/杂费（分摊到行） | 是 | 按行分摊，不整单均摊 |
| 付款折扣 | 否 | 不可转入资产成本 |
| IPV（发票价格差异） | 是 | 已过账资产用 `Add to Asset` 追加/冲减 |
| 汇兑差额 | 否 | 不进资产成本 |

### 5.3 启用日与位置

- **启用日**：Receiving 入口默认取**收货日**；平台 `capitalization_date` 有值则优先（需在交接清单中显式标注来源）。
- **位置**：可由 ship-to 映射；平台 `deliver_to_location_id` / 收货库位可作为来源，但需与 FA 的位置主数据对齐（映射表）。
- **保管人**：Fusion 无标准字段，落 DFF（`ATTRIBUTE*`）或资产分配（员工）。平台侧 `employee` 可直接供。

---

## 6. 拆分、合并与成本调整

| 操作 | Fusion 机制 | 平台侧是否需要 | 规则要点 |
|---|---|---|---|
| 一拆多 | `SPLIT` | **需要**：一行收货 qty>1 且要按序列/数量分资产 | 拆分后各子行成本合计必须等于原行；拆分只能对未 `POSTED` 行做 |
| 多合一 | `MERGED` | 可选：同批次同类别小额资产合并管理 | 合并会保留 `PARENT_ASSET_ID` 语义；合并后原行不可再单独过账 |
| 成本调整 | `COST ADJUSTMENT` / `POST ADD TO ASSET` | **需要**：发票后补运费、IPV | 只对已 `POSTED` 资产；`AMORTIZE_FLAG` 决定是否期间分摊 |
| 删除 | `DELETE` | 需要：业务取消 | 已 `POSTED` 只能退役，不能 `DELETE` |

平台侧落地建议：

1. **拆分发生在平台侧**（按序列号天然一行一资产），不要把「一行多数量」丢给 FA 人工拆。
2. 无序列的 qty>1：默认**不自动拆**，进 `EXCEPTION`，由业务确认「是否合并成一个资产」或「按数量拆」。
3. 合并：方案 A **默认不做**，除非客户明确要求合并管理；合并会削弱「序列号 ↔ 资产」的一对一可追溯性。

---

## 7. 平台侧「资产交接清单」设计

### 7.1 对象

| 对象 | 定位 | 关键约束 |
|---|---|---|
| `asset_handoff`（头） | 一次交接批次（按期间/组织/账簿） | 状态机、目标账簿、导出批次号 |
| `asset_handoff_line`（行） | 一个待转固单元（通常 = 一个序列号） | 幂等键唯一；金额与分配合计一致 |

> 命名与归属：两者都属「交接面」，`semantics.category` 建议 `business_document`（头）+ `business_document_line`（行），**不叫 `asset`**，避免被误解为资产主数据。

### 7.2 行字段（最小集）

| 平台字段 | 来源 | 说明 |
|---|---|---|
| `source_type` | 固定 `PURCHASE_RECEIPT` / `PAYABLES_INVOICE` / `MANUAL` | 与 Fusion `FEEDER_SYSTEM_NAME` 呼应 |
| `source_doc_type` / `source_doc_id` | 收货单 / 发票 | 幂等键组成 |
| `source_line_id` | 收货行 / 发票行 | 幂等键组成 |
| `serial_no` | `serial_number` | 幂等键组成（可空，但空时有特殊规则） |
| `asset_number` / `tag_number` | 可空 | 建议留空由 FA 生成 |
| `description` | PO 行描述 + 序列 | ≤80 |
| `asset_category_code` | PO 行 | 交接时转 id |
| `cost_amount` / `currency_id` | 成本快照 | 与分配合计一致 |
| `cost_basis` | `INVOICE_FINAL` / `RECEIPT_ESTIMATE` | 必填，决定可追溯性 |
| `date_placed_in_service` | 收货日 / `capitalization_date` | 必填 |
| `location_code` / `custodian_employee_id` | 收货库位 / 保管人 | 可空 |
| `book_type_code` | 法人 → 账簿映射 | 必填 |
| `status` | 见 §4.2 | 状态机唯一真源 |
| `external_asset_number` | 回执 | 单向回填 |
| `idempotency_key` | 见下 | 唯一索引 |

### 7.3 幂等键

```
idempotency_key = hash(source_type | source_doc_type | source_doc_id | source_line_id | serial_no)
```

- 唯一索引建在 `idempotency_key` 上，**数据库层保证**，不靠应用判断。
- `serial_no` 为空的场景：`source_line_id + split_seq`（拆分序号），并在备注中标记「无序列拆分」。
- 重发策略：**只重发 `SENT` 超期且确认 FA 侧不存在的行**；`HANDED_OFF` 永不重发。

### 7.4 对账与回执

| 环节 | 做法 |
|---|---|
| 导出前 | 平台内部校验：必填、映射、金额一致、幂等 |
| 导出 | 生成 FBDI 格式 CSV + 批次清单（`batch_no` + 行数 + 合计金额） |
| 回执 | 优先 REST `getAssetInformation`；无则用 FA 报表导出比对 |
| 对账 | 按 `batch_no` 比对：行数、成本合计、资产号回填率 |
| 差异 | 落 `asset_handoff_recon`（可选表），不直接改行金额 |

> 注意：Fusion 的 `updateMassAddition` / `getAssetInformation` 是**对 Mass Addition 实体**的操作，不是「交接单」概念；平台侧不要假设存在「批次回执」接口，批次是平台自己的概念。

---

## 8. 演进路径 A → B → C

| 阶段 | 做什么 | 数据模型增量 | 不可逆点 |
|---|---|---|---|
| **A（当前）** | 交接清单 + 导出/接口 + 回执回填 | `asset_handoff` / `asset_handoff_line` | 无（可随时停用，不影响业务） |
| **A+（建议）** | 交接清单可查询、可对账、异常队列、批次报表 | 增加 `asset_handoff_batch`、对账视图 | 无 |
| **B（轻台账）** | 资产登记 + 位置/保管人/序列 + 盘点，**不出分录** | `asset`（轻）+ `asset_assignment` + 复用 `inventory_count` | 一旦有人工维护的资产表且与 FA 双写，就开始产生第二套台账风险 |
| **C（完整 FA）** | 账簿 + 折旧 + 退役 + GL | `ledger` / `gl_account` / `depreciation_run` / `journal_*` | 必须先有 GL 与期间；同一法人不得双账 |

关键约束：

1. **A→B 不改交接契约**：B 只是把交接行「升级」为本地资产记录，`idempotency_key` 与 `source_*` 保留，外部 FA 仍可继续接管。
2. **B→C 必须先解决 GL**：参考 `spec-project-g15-finance-boundary-2026-11-04.md` 的 `ledger_scope` 设计（一个法人只能一个 primary ledger）。资产模块不能先于 GL 存在。
3. **反向不可行**：C 退回 A 需要「冻结内部账 + 导出历史 + 外部接管」，成本极高，规划时应按「一旦 C 就长期 C」评估。

---

## 9. P0/P1 建议与开放问题

### 9.1 P0（若确认做方案 A）

1. `purchase_order_line`：`asset` 行强制 `asset_category_code` + `capitalization_flag`（字段已存在，加校验）。
2. `asset_handoff` / `asset_handoff_line` 建表 + 状态机 + 幂等键唯一索引。
3. 收货过账后自动生成候选行（按序列号一行一资产）。
4. 发票匹配完成后成本定稿并置 `READY`。
5. 导出 FBDI 格式 + 批次清单；提供「导出前校验报告」。
6. 回执回填 `external_asset_number` + 超期告警。

### 9.2 P1

1. 异常队列 UI（原因码 + 责任人 + 重试）。
2. 对账报表（批次维度：行数/金额/回填率）。
3. 成本调整（`Add to Asset`）申请的生成与回写。
4. 类别 / 账簿 / 位置映射表维护界面。

### 9.3 开放问题（落地前必须回答）

| # | 问题 | 影响 |
|---|---|---|
| Q1 | 目标环境是否启用 Receiving 入口的 opt-in（`Create Fixed Asset = At Receipt`）？ | 决定主路径是否成立 |
| Q2 | 是否所有资产物料都启用 `Full Lifecycle` 序列跟踪？ | 决定能否「一行一资产」 |
| Q3 | 资本化阈值由谁维护（FA 还是平台）？ | 决定低值资产在平台侧是否直接 `EXPENSED` 标记 |
| Q4 | 是否要求「无票转固」？ | 决定是否需要 `RECEIPT_ESTIMATE` 成本版本与后续调整流程 |
| Q5 | 回执是否可用 REST，还是只能报表比对？ | 决定对账自动化程度 |
| Q6 | 多法人/多账簿时，交接批次如何切分？ | 决定 `asset_handoff` 头的组织维度 |

---

## 10. 来源

- Mass Additions 总览：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/mass-additions.html>
- Payables 来源行如何导入：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-payables-source-lines-are-imported.html>
- Receiving 来源行如何导入：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-oracle-receiving-source-lines-are-imported.html>
- Mass Additions 导入数据处理：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-fixed-asset-mass-additions-import-data-is-processed.html>
- 已过账 Mass Additions 处理：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/how-posted-mass-additions-are-processed.html>
- 合并 Mass Additions：<https://docs.oracle.com/en/cloud/saas/financials/26c/faalm/merge-mass-additions.html>
- FBDI 模板（Fixed Asset Mass Additions Import）：<https://docs.oracle.com/en/cloud/saas/financials/24b/oefbf/fixedassetmassadditionsimport-3081.html>
- 表参考 `FA_MASS_ADDITIONS`：<https://docs.oracle.com/en/cloud/saas/financials/24d/oedmf/famassadditions-7244.html>
- REST 操作（Manage Fixed Assets）：<https://docs.oracle.com/en/cloud/saas/financials/26c/farfa/Manage_Fixed_Assets_REST_Operations.html>
- 收货即资本化（Expense 目的地）：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faumm/how-you-capitalize-fixed-assets-upon-purchase-receipt-to-expense-destination.html>
- 收货即资本化（Inventory 目的地）：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-to-capitalize-fixed-assets-upon-purchase-receipt-to-inventory-destination.html>
- 资本化阈值校验：<https://docs.oracle.com/en/cloud/saas/financials/26c/faias/validate-capitalization-threshold-results.html>
- 物料属性（Create Fixed Asset / Enable Asset Tracking）：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/fapim/item-service-attributes.html>
