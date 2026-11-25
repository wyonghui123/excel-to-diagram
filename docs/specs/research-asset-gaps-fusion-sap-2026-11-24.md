# 资产作业缺口：Fusion 与 SAP 深化对照

> 目标：把 [资产相关作业研究](file:///d:/filework/excel-to-diagram/docs/specs/research-asset-operations-2026-11-24.md) 的 G-A1～G-A8 缺口，逐条对照 Oracle Fusion 与 SAP 的实际机制，给出可落地的对象/动作设计。
> 证据：Oracle 官方文档〔官〕；SAP 官方/实施资料〔中〕，未核实到字段级的标"待原文核"。

---

## 0. 结论

| 判断 | 说明 |
|---|---|
| Fusion 强在"财务闭环" | 实物盘点、转移（员工/成本中心/地点/账簿/跨公司）、退役（收入/拆除费/净值/损益）都是标准能力 |
| SAP 强在"维护闭环" | 功能位置、设备、维护计划、计量点/计数器、校准订单、QM 检验批、FI-AA 退役 |
| 我们缺的不是概念 | 缺的是 **3 个动作**（transfer / dispose / verify）、**2 组字段**（保管人、处置财务）、**1 个对象**（资产盘点或处置单） |
| 不建议照搬 | 不引入 Fusion 的"账簿/折旧"全套，也不引入 SAP 的"功能位置独立主数据树"；用现有 `location` + `equipment` 承载 |

---

## 1. 缺口 → 厂商能力映射

| 缺口 | Oracle Fusion | SAP | 我们的落点 |
|---|---|---|---|
| G-A1 保管人 | 资产可分配员工、地点、成本中心；实物盘点核对员工 | 设备/功能位置有负责人、成本中心、工作中心 | `equipment.custodian_id` + 使用期历史 |
| G-A2 转移 | Transfer：员工/费用科目/地点；跨账簿；跨公司（应收/应付） | 变更功能位置、成本中心、工厂/公司代码；FI-AA 转移 | `equipment.transfer` 动作（关旧开新） |
| G-A3 资产盘点 | 实物盘点：存在性/地点/员工/数量；Comparison 进程；差异纠正 | FI-AA 资产盘点/清查；资产有 inventory number | `asset_verification`（P2） |
| G-A4 校准/检验 | 维护工单 + 资产计量/状况 | 维护计划 + 计量点/计数器 + 校准订单 + QM 检验批 | 检验计划增 `object_type=equipment` |
| G-A5 处置 | 退役：收入、拆除费、净值、损益；状态 Incomplete/Exceptions/Ready to Post | FI-AA 退役：有收入（出售）/无收入（报废），计损益 | `asset_disposal`（P2） |
| G-A6 跨组织 | 转移资产到另一组织/账簿；维护成本历史按组织 | 公司代码/工厂转移；FI-AA 跨公司 | `transfer_type=org`，财务链接同步 |
| G-A7 HU 链接 | LPN 与资产是两套对象，靠业务关联 | HU 与设备/包装物料是两套对象 | `equipment.hu_id` 或 link 表（P2） |
| G-A8 预防性维护 | Maintenance Programs：按日历/计量生成预测与工单；资产路线 | Maintenance Plans：时间/计数器/条件；到期生成订单 | `maintenance_plan`（P2） |

---

## 2. Oracle Fusion 深挖

### 2.1 资产与责任

- 资产记录可关联 **员工、地点、成本中心**；实物盘点就是核对这三项 + 数量。
- 维护侧有"资产成本按资产/工单/工作类型"分析，用于 repair vs replace。

**启示**：保管人不是自由文本，必须是可核对的主体（员工/岗位/供应商），否则盘点无法比对。

### 2.2 转移

Fusion 的转移维度：

| 维度 | 说明 |
|---|---|
| 员工 | 换使用人 |
| 费用科目/成本中心 | 换承担部门 |
| 地点 | 换物理位置 |
| 账簿 | 转移资产到另一资产账簿（估值/折旧规则随目标账簿） |
| 公司/组织 | 跨公司产生内部应收/应付；可带拆除费、运费、税费 |

维护侧还有"资产转移到另一组织"的注意事项：成本历史按组织隔离，预防性维护程序通常不随资产迁移。

**启示**：我们的 `transfer` 不能只是"换个 location_id"，至少要区分 **位置 / 保管人 / 组织 / 财务主体** 四类，且跨组织要决定"改 org 还是新建卡"。

### 2.3 退役与处置

Fusion 退役损益公式〔官〕：

```
Gain/Loss = Proceeds of Sale - Cost of Removal - Net Book Value Retired + Revaluation Reserve Retired
```

退役事务有状态：`Incomplete / Exceptions / Ready to Post`，可批量过账。

**启示**：我们的 `equipment.retire(scrapped)` 只够"报废"，不够"出售/带收入处置"。处置单至少要有：收入、拆除费、净值快照、损益、审批、财务凭证引用。

### 2.4 实物盘点

Fusion 实物盘点记录：**存在性、地点、员工分配、数量**；随后跑 `Asset Physical Inventory Comparison` 与账面比对；差异状态触发纠正动作（地点差异 → 转移；数量/员工差异 → 调整/退役）。

**启示**：资产盘点不是"数量盘点"，核心是"账实 + 位置 + 责任人"三项比对；差异要能一键转成转移/退役，而不是直接改余额。

### 2.5 维护

- 工单分 **Preventive** 与 **Corrective**；
- **Maintenance Programs** 生成每日预防性维护预测，支持资产路线；
- 备件消耗进入工单成本，按资产/工单分析。

**启示**：预防性维护需要一个"计划 → 预测 → 工单"的生成器，不能只靠人手工建单。

---

## 3. SAP 深挖

### 3.1 功能位置、设备与装配

- **Functional Location**：位置层级（厂区/车间/产线/工位），独立于库存库位；
- **Equipment**：单台设备，安装在功能位置；
- **Equipment BOM**：设备备件结构，BOM 行可带默认存储位，减少领料错配；
- 维护工单引用功能位置与设备。

**启示**：SAP 的"功能位置树"与我们的 `location` 树高度相似，但语义是"运行位置"而非"存储位置"。我们目前复用 `location` 是可行的，但要在 `location_class` 上区分 `is_operational`（可安装设备）与 `is_storage`（可存库存）。

### 3.2 维护计划、计量点与校准

- 维护计划支持 **时间 / 计数器 / 条件** 三种触发；
- **Measuring Points / Counters** 记录运行小时、产量、温度等；
- 校准走 **Calibration Order**，可关联检验批/使用决策，产出校准证书〔中〕。

**启示**：校准/点检不能只建一个"检验任务"，需要：
- 设备上的计量点/计数器；
- 到期规则（周期/读数）；
- 结果与使用决策（合格/限制使用/停用）。

### 3.3 转移

SAP 侧转移至少三层：

| 层 | 变化 |
|---|---|
| 功能位置 | 设备换安装点 |
| 成本中心/工作中心 | 换责任部门 |
| 工厂/公司代码 | 跨组织，涉及 FI-AA 与物料主数据 |

**启示**：与 Fusion 一致——转移是多维的，不能只建模"位置"。

### 3.4 退役

FI-AA 退役分"有收入"（出售）与"无收入"（报废）：

- 有收入：冲销累计折旧与资产原值，确认出售收入、清理费用与处置损益；
- 无收入：直接转销净值；
- 资产主数据有 **inventory number**（盘点编号），用于实物清查。

**启示**：处置必须落"财务结果"，否则资产账与财务账会对不上。

### 3.5 实物盘点

SAP FI-AA 有固定资产盘点/清查机制，资产带盘点编号，盘点结果与账面比对后做调整。

**启示**：与 Fusion 同构；盘点对象应独立于库存盘点。

---

## 4. 设计裁决（针对 G-A1～G-A8）

### 4.1 保管人（G-A1）

| 项 | 设计 |
|---|---|
| 字段 | `equipment.custodian_type`（party/employee/none）、`equipment.custodian_id` |
| 历史 | `equipment_installation.custodian_id`（使用期即责任期） |
| 规则 | 借出/在用必须有保管人；在库可为空；盘点核对保管人 |
| 不建 | 独立"保管关系"表（用使用期承载） |

### 4.2 转移（G-A2 / G-A6）

新增 `equipment.transfer` 动作：

```
输入：equipment_id, transfer_type(location/custodian/org), to_*, reason, effective_at
动作：关闭当前 equipment_installation（dismantled_at）
      开新使用期（source_type=TRANSFER）
      更新 equipment.location_id / custodian_id（投影）
      跨组织：写 asset_financial_link 待同步，不直接改库存
```

**禁止**：转移写 `inventory_transactions`。

### 4.3 资产盘点（G-A3）

新增 `asset_verification`（P2）：

| 字段 | 说明 |
|---|---|
| `verification_no` | 编号 |
| `scope_type` | location / custodian / asset_class / book |
| `expected_location_id` / `expected_custodian_id` | 账面 |
| `actual_location_id` / `actual_custodian_id` | 实盘 |
| `actual_status` | 在用/闲置/损坏/找不到 |
| `result` | matched / location_diff / custodian_diff / missing / surplus |
| `corrective_action` | transfer / dispose / adjust / none |
| `task_id` | 关联核查任务 |

**不做**：复用 `inventory_count`；直接改库存余额。

### 4.4 校准/检验（G-A4）

两条路，选其一：

| 方案 | 做法 | 评价 |
|---|---|---|
| A | `inspection_plan` 增 `object_type`（item/equipment）+ `equipment_id` | 改动小，推荐 |
| B | 新建 `equipment_inspection_plan` | 清晰但重复 |

配套：设备计量点/计数器（P2）、到期生成 `asset_calibrate` 任务、结果写 `measurement_record`。

### 4.5 处置（G-A5）

新增 `asset_disposal`（P2）：

| 字段 | 说明 |
|---|---|
| `disposal_no` | 编号 |
| `equipment_id` | 资产 |
| `method` | sale / scrap / donate / trade_in / transfer_out |
| `proceeds` / `currency` | 处置收入 |
| `removal_cost` | 拆除/清理费 |
| `nbv_snapshot` | 退役时净值快照 |
| `gain_loss` | 处置损益（按 Fusion 公式） |
| `approval_status` | draft / submitted / approved / posted |
| `financial_ref` | 财务凭证/外部资产系统单号 |
| `posted_at` | 过账时间 |

动作：`submit / approve / post`；`post` 时把 `equipment.lifecycle_status` 置 `RETIRED/SCRAPPED` 并写财务链接。

### 4.6 HU 与资产（G-A7）

可周转包装/工装同时是 HU 与资产：

- 首选 `equipment.hu_id`（可空、唯一）；
- 或 `asset_hu_link`（P2，支持一资产多 HU 的租赁场景）。

### 4.7 预防性维护（G-A8）

新增 `maintenance_plan`（P2）：

| 字段 | 说明 |
|---|---|
| `equipment_id` / `equipment_class_id` | 适用对象 |
| `trigger_type` | calendar / meter / condition |
| `interval` / `meter_id` / `threshold` | 触发规则 |
| `work_definition_id` | 生成工单用的作业定义 |
| `next_due_at` / `last_generated_at` | 预测 |
| `status` | active / hold / obsolete |

生成器：到期/到读数 → 生成 `work_order(order_type=maintenance)`，不直接生成任务。

---

## 5. 分期

| 期 | 内容 |
|---|---|
| P1 | 保管人字段；`equipment.transfer`；资产盘点先用 task + 结果 |
| P2 | `asset_verification`、`asset_disposal`、`maintenance_plan`、检验计划挂设备、HU-资产链接 |
| 不做 | Fusion 式多账簿/折旧；SAP 式独立功能位置主数据树；资产进库存余额 |

---

## 6. 验收

| 编号 | 断言 |
|---|---|
| A-01 | 资产转移不产生库存事务，旧使用期关闭、新使用期打开 |
| A-02 | 跨组织转移在财务链接未同步前不可标记完成 |
| A-03 | 资产盘点差异不改库存余额，纠正动作可转转移/处置 |
| A-04 | 处置过账必须带收入/拆除费/净值快照与损益 |
| A-05 | 校准到期能生成任务，结果写测量记录 |
| A-06 | 保管人变更留痕，可追溯历史责任人 |

---

## 7. 开放问题

1. 保管人是否允许"班组/岗位"而非个人。
2. 跨组织转移是改 `equipment.org_id` 还是新建资产卡；与 `asset_financial_link` 的关系。
3. 资产盘点范围是否按 `location_class.is_operational` 过滤。
4. 处置审批是否复用平台审批流；过账是否只写财务链接。
5. 维护计划是否复用 `work_definition` 的排程能力，还是独立调度器。
