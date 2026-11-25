# 线边仓 / 生产存储一体 / 增值服务（VAS）——覆盖度与统一模型

> 上接：[WMS 域模型综合设计](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-domain-model-synthesis-2026-11-23.md) · [主数据实现规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-impl-2026-11-23.md)
> 本文回答三个问题：线边仓能否覆盖、生产与仓储能否一体、VAS 是否就是生产。
> 结论基于仓库已有的生产模型（`work_definition` 系列 + `work_order` 系列），不臆造对象。

---

## 0. 结论

| 问题 | 结论 | 覆盖度 |
|---|---|---|
| 线边仓 | **空间与账能覆盖，执行与补货差 3 个连接点** | ~75% |
| 生产存储一体 | **主干已存在**（工艺路线 + 工单 + 领料 + 完工入库），缺"工序绑库位 / 倒冲 / 线边补货" | ~80% |
| VAS 是否类似生产 | **是**。VAS 是生产的退化形态，应复用同一执行引擎，不另造对象 | 复用即可 |

一句话：**仓储、生产、VAS 在执行层是同一件事**——在某个位置，按某个作业定义，消耗输入、产出输出、记录事务。差别只在"有没有 BOM / 是否改变物料身份 / 产出是否入库"。

> **采纳状态（2026-11-23）**：D1/D2/D3 与 G1–G10 全部采纳。
> Fusion 校准后：G1 降级为可选，G2 与 G9 合并为六值 `issue_method`，G8 由 `count_point` 推导，并新增 **G11 完工位**。
> 最终字段清单见 [Fusion 深化分析 §6](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-lineside-manufacturing-2026-11-23.md)。

---

## 1. 平台已有的生产模型（先看清家底）

```
work_definition (routing)          ── 怎么做：工艺路线（code + revision）
  ├─ work_definition_sequence      ── 工序顺序
  ├─ work_definition_operation     ── 工序（资源组、工时）
  │    └─ work_definition_operation_output   ── 产出（主/副/联/废）
  └─ work_definition_item_requirement        ── 用料（item, qty_per, optional）

work_order (order_type=production) ── 做多少：工单
  ├─ work_order_operation          ── 工序执行（qty_confirmed）
  ├─ work_order_component          ── 用料需求（qty_required/issued/returned）
  └─ work_order_cost               ── 成本归集

inventory_issue (production_issue) ── 领料 → ISSUE_TO_WO
receipt_service                    ── 完工入库 → RCV_WO（v204 已建移动类型）
task                                ── 作业执行（可挂 doc_ref = work_order / operation）
```

**这已经是一条完整的"生产 → 库存"链路**：领料出账（ISSUE_TO_WO）、完工入账（RCV_WO）、副产品按 `output_type` 区分。

---

## 2. 线边仓：能覆盖到什么程度

### 2.1 线边仓的五种形态

| 形态 | 特征 | 典型补货方式 |
|---|---|---|
| 线边超市（supermarket） | 多 SKU、小批量、按看板补货 | 定时/看板拉式 |
| 工位缓存（point of use） | 单工位专用、容量极小 | 双箱制 / 呼叫 |
| 工序间 WIP 缓冲 | 半成品暂存、随工序流转 | 节拍推动 |
| 成品暂存/待检 | 完工后未入库 | 检验后转正 |
| 退料/不良品位 | 逆向物流 | 退料单 |

### 2.2 覆盖矩阵

| 能力 | 现有对象 | 覆盖 | 缺口 |
|---|---|---|---|
| 空间建模（线边仓=仓库/区域/位） | `location` + `location_class` | ✅ | 缺 `is_line_side` 标记 |
| 容量约束（工位只能放 N 箱） | `location_class.max_hu_count/max_qty` | ✅ | — |
| 库存账（线边有账） | `inventory_balances` + 事务 | ✅ | 需确认线边位是否允许过账 |
| 领料出账到工单 | `inventory_issue(production_issue)` → `ISSUE_TO_WO` | ✅ | 仅手工/审批，无倒冲 |
| 完工入库 | `RCV_WO` | ✅ | 缺"从哪个工序/线边位产出" |
| 工单用料需求 | `work_order_component` | ✅ | 缺线边位、缺发料方式 |
| 工序执行 | `work_order_operation` | ⚠️ | **缺 `location_id`（工序在哪个位执行）** |
| 拉式补货 | 综合设计中的 `replenishment_policy` | ⚠️ | 缺 `trigger_type`（min_max/kanban/two_bin） |
| 看板卡 | 无 | ❌ | 可用策略参数表达，暂不建对象 |
| 倒冲（backflush） | 无 | ❌ | 缺 `issue_method` |
| 退料 | `inventory_issue` 反向/红字 | ✅ | 需 `return_to_line` 场景 |
| 线边盘点 | `inventory_count` | ✅ | 线边位纳入循环盘点 |

### 2.3 线边仓与普通仓的 5 个差异

| 维度 | 普通仓 | 线边仓 | 对我们的影响 |
|---|---|---|---|
| 补货方向 | 上游→下架 | 仓→线边（拉式） | `replenishment_policy` 需支持"目标=线边位" |
| 消耗触发 | 拣货确认 | 工序报工/倒冲 | 需 `work_order_operation` 绑定库位 + 发料方式 |
| 容量 | 大 | 极小（按小时用量） | `max_hu_count` 必须真实配置 |
| 归属 | 仓库组织 | 可能已计入 WIP（成本口径） | 需决策"线边是否入账"（见 §6 D1） |
| 盘点 | 周期盘 | 交接班盘/动态盘 | `cycle_count_enabled` + 高频模板 |

**结论**：线边仓**不需要新对象**，需要的是把"位置"接进工单执行链（3 个字段级连接点，见 §5 的 G1–G3）。

---

## 3. 生产存储一体：统一模型

### 3.1 四要素

| 要素 | 对象 | 回答 |
|---|---|---|
| 作业定义 | `work_definition` + operations + requirements/outputs | **怎么做** |
| 作业单 | `work_order` + operations + components | **做多少、在哪做** |
| 位置 | `location`（线边/工位/WIP） | **在哪做、物料放哪** |
| 事务 | `inventory_transaction`（ISSUE_TO_WO / RCV_WO） | **账怎么动** |

四者已在平台上齐备，缺的只是"作业单 → 位置"这条边。

### 3.2 三种"一体化"粒度（按投入递增）

| 粒度 | 做法 | 适用 | 改动 |
|---|---|---|---|
| L1 同库位 | 线边位就是普通库位，领料/完工走现有单据 | 大多数离散制造 | 仅加 `is_line_side` 标记 |
| L2 同任务 | `task` 挂 `doc_ref=work_order_operation`，任务完成即报工 | 需要作业指导/防错 | `task_kind` 增 `production_operation` |
| L3 同事务 | 报工时同一事务内"倒冲领料 + 完工入库" | 节拍快、手工单据不经济 | 加 `issue_method=backflush` |

**建议路径**：L1 先落地 → L2 接任务 → L3 再开倒冲。不要一上来做 L3，否则账实差异难定位。

### 3.3 三种账务口径（必须先选）

| 口径 | 线边库存 | 消耗时点 | 优点 | 缺点 |
|---|---|---|---|---|
| A. 线边入账 | 有余额 | 报工时 `ISSUE_TO_WO` | 账实一致、可盘点 | 事务量大 |
| B. 线边不入账（WIP 外） | 无余额 | 发料到线边即出账 | 事务少 | 线边是黑盒 |
| C. WIP 科目 | 有余额但标 WIP | 报工结转 | 成本细 | 模型复杂 |

**推荐 A**：线边位是普通库位，只是 `location_class.is_line_side=true`；倒冲只是"自动生成 ISSUE_TO_WO"，不引入新账。

---

## 4. VAS 与生产：同构性分析

### 4.1 逐项对照

| 生产工序 | 仓库 VAS 步骤 | 是否同构 |
|---|---|---|
| 工艺路线 | VAS 作业模板（贴标/组套/改包/质检） | ✅ |
| 工序 | VAS 步骤 | ✅ |
| 投料（BOM 行） | 耗用标签/包材/说明书 | ✅ |
| 产出（主/副/废） | 贴标后的商品/组套 SKU | ✅ |
| 资源与工时 | 工位/人员/工时 | ✅ |
| 报工数量 | VAS 完成数量 | ✅ |
| 成本归集 | 包材+人工 | ✅（`work_order_cost`） |
| 质检点 | 贴标复核/外观检 | ✅ |

**结论：VAS 不是新域，是 `order_type` 的一个新取值。**

### 4.2 三类 VAS 及其账务影响（关键分野）

| 类型 | 例子 | 物料身份 | 库存事务 | 实现 |
|---|---|---|---|---|
| **A. 不改身份** | 贴标、加固、质检、拍照 | 不变 | **无数量事务** | 只改 HU 属性/序列/状态；作业单 `inventory_effect=none` |
| **B. 改包装** | 拆零、重新装箱、组套打包 | 可能不变/变 SKU | HU 拆分合并；若变 SKU 则 `RCV_WO` | `inventory_effect=repack` |
| **C. 改物料** | 简单组装、套装、换标改品 | 变 | `ISSUE_TO_WO` + `RCV_WO` | `inventory_effect=consume_produce` |

**最容易犯的错**：把 A 类也强行走 `RCV_WO`，导致凭空产生新批次/新序列号，账实双增。因此作业定义必须显式声明 `inventory_effect`。

### 4.3 VAS 落在哪张单上

| 方案 | 评价 |
|---|---|
| 新建 `vas_order` | ❌ 与 `work_order` 90% 重复，双引擎 |
| 复用 `work_order` + `order_type=vas` | ✅ 推荐；直接获得工序、用料、成本、任务、报工 |
| 复用 `inventory_issue`（仅出库） | ❌ 只有消耗没有产出，无法表达组套 |

---

## 5. 缺口清单（G1–G10）

| # | 缺口 | 建议 | 优先级 |
|---|---|---|---|
| G1 | 工序不绑位置 | `work_order_operation.location_id`（工位/线边位，可空） | P1 |
| G2 | 无发料方式 | `work_definition_item_requirement.issue_method`（manual/backflush/pull） | P1 |
| G3 | 工单用料无线边位与方式快照 | `work_order_component.issue_method`、`line_side_location_id` | P1 |
| G4 | 无 VAS 类型 | `work_order.order_type` 增 `vas`；`definition_kind` 增 `vas_template` | P1 |
| G5 | 线边位无标记 | `location_class.is_line_side`；`work_area.area_type` 增 `line_side` | P1 |
| G6 | 无拉式补货触发 | `replenishment_policy.trigger_type`（min_max/kanban/two_bin） | P1 |
| G7 | 作业对库存的影响未声明 | `work_definition.inventory_effect`（none/repack/consume_produce） | P1 |
| G8 | 无倒冲点 | `work_definition_operation.backflush_point`（工序 / 完工） | P2 |
| G9 | 无供应方式 | `work_definition_item_requirement.supply_type`（stock/phantom/outsource） | P2 |
| G10 | 任务类型不足 | `task_kind` 增 `production_operation` / `vas_operation` | P1 |

> 以上全部是"加字段/加枚举"，**不需要新建业务对象**。

---

## 6. 三个必须拍板的决策

| # | 决策 | 建议 | 理由 |
|---|---|---|---|
| D1 | 线边库存是否入账 | **入账**（口径 A） | 账实一致、可盘点；倒冲只是自动记账 |
| D2 | VAS 是否复用 `work_order` | **复用**，加 `order_type=vas` | 工序/用料/成本/报工全部现成 |
| D3 | 线边补货触发 | **min/max 起步**，看板/双箱 P2 | 先把"位置 + 数量"跑通，再做拉动 |

---

## 7. 对现有规格的修改点

| 文档 | 修改 |
|---|---|
| 综合设计 | `warehouse_order_type` 增 `vas` / `line_side_replenish`；`replenishment_policy` 增 `trigger_type` |
| 主数据实现规格 | `location_class` 增 `is_line_side`；`work_area.area_type` 增 `line_side` |
| 本文档 G1–G10 | 作为生产侧改造清单，与 WMS P1 同批排期 |

## 8. 开放问题

| # | 问题 | 说明 |
|---|---|---|
| Q1 | 线边位是否允许散货 | 与 `requires_hu` 联动 |
| Q2 | 报工与领料是否必须同事务 | 同事务强一致，但事务粒度大；建议可配置 |
| Q3 | VAS 是否计入 WIP 成本 | 走 `work_order_cost` 即可，需财务口径确认 |
| Q4 | 线边盘点频率与归属 | 高频循环盘，作业区 `area_type=line_side` |
