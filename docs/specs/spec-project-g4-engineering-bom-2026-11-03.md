# 细化稿：G4 工程 BOM 消费方（工程变更单 + 差异应用）

- 文档版本：v1.6
- 日期：2026-11-03（v1.5 细化：2026-12-06；v1.6 三产品综合对标：2026-12-06）
- 状态：已评审（2026-11-03 采纳 Oracle/NetSuite 对标结论；2026-12-06 完成 Fusion / SAP / Teamcenter 三产品对标细化），P1 实施中
- 归属：**独立专题（ECM 工程变更管理）**，不占 project 轨里程碑 M4；project 轨对其无硬依赖，属非阻塞项
- 关联主 Spec：[`spec-project-type-object-model-research-2026-10-31.md`](./spec-project-type-object-model-research-2026-10-31.md) §3 G4 / §7 Q2 / §8.4 D5
- 关联对象：`items` / `item_structure` / `item_structure_line` / `work_order_components` / `work_definition`
- 关联研究：[`research-fusion-plm-object-model-2026-12-05.md`](./research-fusion-plm-object-model-2026-12-05.md)（v1.5 细化依据）、[`research-sap-plm-object-model-2026-12-06.md`](./research-sap-plm-object-model-2026-12-06.md)（SAP PLM 对标）、[`research-teamcenter-plm-object-model-2026-12-06.md`](./research-teamcenter-plm-object-model-2026-12-06.md)（Siemens Teamcenter 对象模型对标）
- 迁移编号：`v200` 仅负责建表（`v196`＝`batch_foundation`、`v198`＝`location_org`、`v199` 已被 P5 批次策略方案预占）；v1.6 增量列另起迁移编号（实施时按最新编号分配，见 §9）

---

## 1. 背景

主 Spec 缺口表 G4：

> `usage=engineering` 无消费方（项目 BOM 快照已裁决不建，D5 撤销）｜P0｜工程变更与项目实例化 BOM 不可表达

现状事实（已核实）：

| 事实 | 位置 |
|---|---|
| `item_structure.usage` 有 `production / engineering / sales / costing` 四值 | [item_structure.yaml](../../meta/schemas/item_structure.yaml) L119-138 |
| 只有 `production` 参与展开；其余用途 `explode_item` 直接返回空集合并提示 | [item_structure_explode_service.py](../../meta/services/item_structure_explode_service.py) L125-141 |
| 结构头有 `revision / status / valid_from / valid_to`；结构行的**生命周期字段**只有 `valid_from / valid_to`，无行级 status（用量、位序、替代组等业务字段见 §5.5） | 同上 YAML L169-330 / L292-307 |
| 展开按 `status='active'` + 日期覆盖过滤结构行 | explode L146-168 |
| 工单展开快照落在 `work_order_components`，展开后不回读 BOM（AC-07） | 主 Spec §2.3 / §8.4 |
| 项目级 BOM 快照表 `project_structure_snapshot` 已裁决**不建**（D5 撤销） | 主 Spec §8.4 / 变更记录 v1.4 |

因此 G4 的剩余问题不是「项目 BOM 快照」，而是：**工程态 BOM 没有任何读写消费方，工程变更无法表达，也无法安全地把工程差异落到生产 BOM**。

**定位判定（v1.1，SAP / Oracle 对标后修正）**：本设计属于 **ECM（Engineering Change Management，工程变更管理）**，不是 **ETO（Engineer-to-Order，按单设计）**。

- ECM 是「变更控制机制」：谁在什么时间、因何原因、把哪一版设计 BOM 改成哪一版制造 BOM，如何生效与追溯；
- ETO 是「业务模式」：销售订单/项目驱动，每个订单重新设计，BOM 随设计逐步成型，需要项目专用 BOM、项目库存、WBS 成本归集；
- 两者可组合（ETO 场景变更更频繁），但本设计没有「订单驱动的项目专用 BOM」这一 ETO 核心，故只覆盖 ECM。详见文末附录 A。

**v1.5 细化依据（2026-12-06）**：以 [`research-fusion-plm-object-model-2026-12-05.md`](./research-fusion-plm-object-model-2026-12-05.md) 的 Fusion 对象模型为准，对本文档做对象 / 关系、业务逻辑、上下游流程三维细化；结论仍收敛为 ECM 最小闭环，不扩展为完整 PLM，取舍清单见 §14。

**v1.6 细化依据（2026-12-06）**：在 Fusion / SAP / Teamcenter 三份对象模型研究基础上做综合对标，只补「变更集固化、语义边界、可判定规则」三处短板，不改变 v1.5 裁决（变更记录见 §15，对比结论见 §14.6）。

**定位补注（v1.6）**：本单是 **EBOM → MBOM 的变更落地 / 发布单**，不是设计侧的变更授权（ECR / ECN）。工程结构 `usage=engineering` 在本期**只读**、由外部设计工具维护；变更单固化的是「工程差异 → 生产结构」的落地方案，审计覆盖生产侧，不覆盖工程结构的编辑历史。Teamcenter（Change Notice 授权工程修订）、SAP（Change Master 覆盖设计 BOM）、Fusion（Change Order 作用于修订）都是「变更作用于工程侧、再派生制造」，本设计方向相反，评审时不得按 ECR / ECN 的预期验收。

## 2. 范围

### 2.1 本期做

1. **工程 BOM 差异对比**：同一物料下 `usage=engineering` 与 `usage=production` 的结构行差异（新增 / 修改 / 移除）。
2. **工程变更单**：把差异固化为可评审、可审计的变更单（头 + 明细），带状态流转。
3. **变更应用**：审批通过后，把变更明细落到 `item_structure_line`（生产结构），并保留历史行。
4. **项目归集（可空）**：变更单可挂 `project_id`，用于项目筛选；**不改变项目 360 的五段结构**。
5. **变更影响预览（v1.1 增补）**：`where-used` 只读分析，列出受影响的父项结构、以及已展开的在途工单（只列不改，对齐 SAP change monitor / Oracle affected objects 的最小能力）。

### 2.2 本期不做

| 不做项 | 理由 |
|---|---|
| `project_structure_snapshot` / 项目 BOM 快照 | D5 保留撤销；快照粒度继续落在工单 `work_order_components` |
| 新增 `usage=project` 枚举 | 与 D5 冲突，且项目不持有 BOM 快照（见 §3） |
| ECO 多级审批 / 会签 / 审批流引擎 | 本期用状态机 + 权限；复杂审批出现后再接 workflow |
| 在途工单回冲 / 自动改工单 | 工单展开快照已隔离（AC-07）；P1 只做**只读**影响预览（§2.1 #5 / AC-G4-9），不自动改 |
| 给 `item_structure_line` 加 `status` 列 | 不加列；失效复用 `valid_to`（explode 已按日期窗口过滤） |
| BOM 基线冻结 / 多版本对比报表 | 无真实诉求；出现后再评估轻量基线表 |
| Item Revision 独立表（组织内修订 / 修订级属性） | 结构不按修订存储（Fusion 同语义）；现有 `structure.revision` + 行有效期足够；P2 视需要再建（§14.2.1） |
| AML / 替代件表 / 位号 | 本期只做 BOM 组件增删改；三者属独立对象域（§14.1 / §14.3） |
| Item 生命周期四阶段（Design / Preproduction / Production / Obsolete） | 本期无 `lifecycle_phase`；`change_type=obsolete` 只停用工程 BOM，不等于物料停产（§14.2.2） |
| Change Request / Deviation（无红 line、无版本控制的请求类） | 本期只有可执行变更单；建议类请求不建模（§14.4） |
| 字段级红 line（逐属性旧值 / 新值） | 本期一条明细 = 一条操作；只记录用量与失效窗口（§14.2.6） |

## 3. 裁决：Q2 选 `usage=engineering`，不新增 `usage=project`

主 Spec Q2 的两个候选：

- **A（采纳）**：为 `usage=engineering` 补消费方（本细化稿的工程变更单 + 差异应用）。
- B（否决）：新增 `usage=project`，把项目实例化 BOM 落到结构表。

采纳 A 的理由：

1. `engineering` 的语义就是「工程设计态 BOM」，与 `production` 并行存在、用 `revision` 表达版本，天然是工程变更的输入；
2. `usage=project` 会让「项目」变成 BOM 的持有者，与 D5「项目不建 BOM 快照」直接冲突，且需要新增枚举值 + 数据迁移，收益仅为换个标签；
3. 项目实例化的诉求已由「工单展开快照 + 配置实例 `structure_id/config_hash`」满足（AC-07），不需要第四种用途。

**结论**：枚举保持四值，`engineering` 由本细化稿的变更单消费；`project` 不新增。

## 4. 业务场景

| # | 场景 | 输入 | 输出 |
|---|---|---|---|
| S1 | 工程与生产 BOM 差异预览 | 工程结构 id、生产结构 id、基准日 | 差异行集合（add / modify / remove），只读，不落库 |
| S2 | 发起工程变更 | 差异集合 + 变更原因 + 生效日 + 可选项目 | `engineering_change(status=draft)` + 明细 |
| S3 | 评审与批准 | 变更单 | `in_review → approved` / `rejected` |
| S4 | 应用变更 | 已批准变更单 + 生效日 | 生产结构行新增 / 关旧开新 / 失效；变更单 `applied` |
| S5 | 追溯 | 变更单 id | 头 + 明细 + 应用时间 / 人；项目维度可按 `project_id` 过滤 |
| S6 | 变更影响预览 | 目标物料 / 组件物料 | 受影响父项结构 + 在途工单清单，只读（§6.8） |
| S7 | 版本冲突处理 | 目标结构 + 生效日 | 第二张 `approved` 单被拒；调整生效日或取消后重提（§6.6） |

## 5. 数据模型

### 5.1 复用（不改语义）

| 对象 | 用法 |
|---|---|
| `items` | 变更单的根物料；`item_type=goods`（服务不参与 BOM 变更） |
| `item_structure` | 工程结构：`usage=engineering`、`status=active`、`revision` 标识工程版本；生产结构：`usage=production` |
| `item_structure_line` | 差异与应用的目标行；失效用 `valid_to`，不物理删 |
| `work_order_components` | 只作为 AC-07 的隔离证据，**不修改** |
| `work_definition` | 不在本期联动（工艺路线与 BOM 变更独立评审） |

- **P1 单结构假设（v1.6）**：同一 `item_id` + `usage` 默认只有一套 `status=active` 结构；若出现多套，`diff / apply` 必须显式指定 `structure_id`，服务层不按「最新一套」猜测。

### 5.2 新增 `engineering_change`（工程变更单）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键 |
| `change_no` | string(40) | 变更单号，唯一；建议 `EC-{年月}-{序号}` |
| `title` | string(120) | 变更标题 |
| `change_type` | string | `new`（首次工程 BOM）/ `revise`（改版）/ `obsolete`（停用） |
| `project_id` | integer | 可选；平台扩展标签（Oracle/SAP 的 ECO 无项目关联），仅用于筛选，不改变 360 段 |
| `reason` | text | 变更原因 |
| `effective_date` | date | 生效日（应用时写入结构行 `valid_from`） |
| `status` | string | `draft / in_review / approved / applied / rejected / cancelled` |
| `submitted_at` | datetime | 提交评审时间（v1.6，可空） |
| `approved_at` | datetime | 批准时间（v1.6，可空） |
| `approved_by` | string(40) | 批准人（v1.6，可空） |
| `applied_at` | datetime | 应用时间（可空） |
| `applied_by` | string(40) | 应用人（可空） |
| `created_at / updated_at` | datetime | 审计字段 |

约束与索引：

- `change_no` 唯一；
- 审批留痕（v1.6）：`submitted_at / approved_at / approved_by` 用于查询与列表展示；权威审计仍以通用 audit_log 为准（AC-G4-8）；
- 索引：`(status)`、`(project_id)`；
- **派生规则（v1.6）**：头表不存 `item_id`；列表 / 筛选按明细 `target_structure_id` 所属 `item_id` 推导（P1 一单一结构，故唯一），查询需 join 明细并去重；
- 关系：`project_id → project`（可空）；`item_id / source_structure_id / target_structure_id` **下沉到明细行**（见 §5.3），以便一张变更单覆盖多个装配物料（对齐 NetSuite ECO：一个 ECO 可含多个 item）；
- P1 兼容约束（服务层）：一张变更单的所有明细 `target_structure_id` 必须相同（等价「一单一个根结构」），后续放开时无需迁移；
- `deletion_policy`：`restrict`（终态用 `cancelled`，不提供物理删除）；
- `skip_generic_api: true` + `requires_state_machine: true`（沿用 G7 机制，通用 CRUD / agent 工具不得改状态）；
- 归档：不单独建表，`rejected / cancelled` 保留可查。

### 5.3 新增 `engineering_change_line`（变更明细）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 主键 |
| `change_id` | integer | 父变更单（真外键，cascade） |
| `line_no` | integer | 行号，`(change_id, line_no)` 唯一 |
| `line_type` | string | `add / modify / remove` |
| `target_structure_id` | integer | 目标生产结构（`usage=production`，软引用，必填） |
| `source_structure_id` | integer | 来源工程结构（`usage=engineering`，软引用，`add/modify` 必填） |
| `source_structure_line_id` | integer | 来源工程行 id（软引用；仅作溯源与存在性校验，**新值以本表明细固化字段为准**） |
| `target_revision` | string | 创建时目标结构 `revision` 快照（`apply` 仅比对**结构头** revision；行级并发由明细固化值 + §6.6 e3 兜底） |
| `source_revision` | string | 创建时来源工程结构 `revision` 快照（`apply` 仅比对**结构头** revision；行级差异已固化在 `new_*` 列） |
| `structure_line_id` | integer | 生产侧被修改 / 移除的行 id；`add` 时为空 |
| `component_item_id` | integer | 组件物料（真外键，restrict） |
| `operation_seq` | integer | 匹配键组成列（v1.6 显式化）；`apply` 写入新行 |
| `substitute_group_code` | string(40) | 匹配键组成列（v1.6 显式化）；`apply` 写入新行 |
| `match_key` | string(120) | 展示用拼接键（匹配键 K 的字符串形式，权威定义见 §5.5），**不参与 apply 逻辑** |
| `old_qty_per / new_qty_per` | number | `modify` 时新旧用量；`add` 只有 new；`remove` 只有 old |
| `old_fixed_qty / new_fixed_qty` | number | v1.6：固定用量；与 `qty_per` 二者恰填一个（见 §6.2 #10） |
| `old_optional_flag / new_optional_flag` | boolean | v1.6：可选件标记；参与 `modify` 判定 |
| `old_valid_to / new_valid_to` | date | 可空；用于说明失效窗口变化 |
| `note` | text | 差异说明 |

约束：

- `change_id + line_no` 唯一；索引 `(change_id)`、`(component_item_id)`、`(target_structure_id)`；
- 明细只允许在 `draft / in_review` 阶段追加或删除；`in_review` 阶段修改明细后状态回到 `draft`（需重新提交，见 §6.3）；`approved` 之后不可改（服务层校验）；草稿明细允许物理删，`apply` 后只失效不删除；
- **v1.6 固化原则**：`add / modify` 的新行值全部来自明细 `new_*` 列，`apply` **不读取来源行当前值**；来源行只用于溯源与存在性校验，避免「审批值 ≠ 落库值」；
- `qty_per` 与 `fixed_qty` 恰填一个（与 `item_structure_line` 的 R3 一致）；`add / modify` 必须携带对应的 `new_*` 值；
- `add` 必须带 `source_structure_line_id`、不得带 `structure_line_id`；`modify/remove` 必须带 `structure_line_id` 且属于目标结构；`modify` 还要带 `source_structure_line_id`；
- 设计上允许多物料（每行自带结构），P1 服务层限制同一 `target_structure_id`。

### 5.4 差异不落表

差异是**实时计算结果**，不建 `engineering_bom_diff` 表：

- 避免「差异表」与两套 BOM 形成第三份数据源；
- 只有用户确认后，才把差异行写入 `engineering_change_line`；
- 复核时按变更单明细与当前 BOM 重新对比，若生产结构已被并发修改，`apply` 前置校验会拒绝（见 §6.3）；
- **差异是时点快照，不是变更集**（v1.6）：`diff` 比较的是调用时刻的两侧结构；工程结构在两次 diff 之间的中间改动不会留存。已 `approved` 的变更单是唯一固化的变更集；需要保留某次差异时必须先创建变更单。

### 5.5 差异匹配规则

以**结构内匹配键 K** = `(target_structure_id, component_item_id, substitute_group_code, operation_seq)` 为唯一权威匹配键，按 `line_no` 稳定排序逐条配对。§5.3 `match_key`、§6.2 #9、§6.6 e1 / e3 均引用本节。

- 键列 `substitute_group_code / operation_seq` 允许为空；**NULL 视为同一值**（比较使用 `COALESCE` 或哨兵值），否则唯一性与区间重叠判定在 SQL 层会失效。

| 情况 | 判定 |
|---|---|
| 工程有、生产无 | `add` |
| 生产有、工程无 | `remove` |
| 两侧都有且 `qty_per / fixed_qty / valid_to / optional_flag` 有差异（仅这四类，均可在明细固化） | `modify` |
| 同一匹配键两侧多行、无法一一对应 | 标记 `ambiguous`，**不自动生成明细**，要求人工在预览页逐行指定 |

- 匹配使用明细显式列 `operation_seq / substitute_group_code`；`match_key` 只用于预览展示与人工复核，不参与 `apply`。
- `modify` 只覆盖上述四类字段；`scrap_rate / default_qty / min_qty / max_qty / phantom_flag / bom_price / note` 等字段不随变更单迁移（由生产结构维护流程负责），`apply` 也不读取来源行的这些字段。

### 5.6 对象与关系模型（对齐 Fusion PLM）

Fusion 的对象分为六层（主数据 / 结构 / 变更 / 协同 / 质量 / 创新），G4 只落在「主数据（部分）+ 结构 + 变更 + 生效」四块，其余为明确不做的旁支（§14）。

#### 5.6.1 本期对象清单

| 层 | Fusion 对象 | 本项目落点 | 本期处理 |
|---|---|---|---|
| 主数据 | Item | `items` | 复用；仅 `item_type=goods` 参与 |
| 主数据 | Item Revision | `item_structure.revision`（字段） | 复用字段，不建独立表（§14.2.1） |
| 结构 | Structure（头） | `item_structure`（`usage=engineering / production`） | 复用；工程侧=输入，生产侧=目标 |
| 结构 | Structure Component | `item_structure_line` | 复用；差异与 apply 的作用对象 |
| 结构 | Substitute / Reference Designator | 无 | 不做（§14.1） |
| 变更 | Change Type | `engineering_change.change_type` + 固定能力位 | 枚举 + 固定能力（§6.5） |
| 变更 | Change Order | `engineering_change` | 新增 |
| 变更 | Affected Object | `engineering_change_line` | 新增；粒度 = BOM 行（§14.2.3） |
| 变更 | Change Operation / Redline | 无独立表，由明细行承载 | 一条明细 = 一条操作（§14.2.6） |
| 变更 | Workflow / Task | `in_review` + `approve` 权限 | 状态机代替，P1 不接 workflow |
| 生效 | Effectivity（日期区间） | `valid_from / valid_to` + `effective_date` | 复用行有效期 |
| 协同 | Manufacturer / Manufacturer Part / AML | 无 | 不做（§14.3） |
| 质量 | Quality Issue / Action | `case`（质量域既有） | 不联动，P2 评估（§14.4） |
| 创新 | Idea / Requirement / Concept / Proposal | 无 | 不做（§14.4） |
| 流程 | NIR（新 Item 申请） | 无 | 不做（§14.2.8） |

#### 5.6.2 关系表（基数 / 方向 / 约束）

| # | 关系 | 基数 | 约束 / 语义 |
|---|---|---|---|
| r1 | `items` → `item_structure` | 1:N | 一个物料可有工程 / 生产两套结构；两者必须同一 `item_id` |
| r2 | `item_structure` → `item_structure_line` | 1:N | 行只属于一个结构；行无 status，靠 `valid_from/valid_to` 表达有效 |
| r3 | `engineering_change` → `engineering_change_line` | 1:N | 头删则明细级联删；明细只在 draft / in_review 可增删 |
| r4 | 明细行 → 目标生产结构 | N:1 | 每行自带 `target_structure_id`；P1 服务层要求全单一致 |
| r5 | 明细行 → 来源工程结构 / 行 | N:1 | `add / modify` 必填；`remove` 可空来源；新值固化在明细 `new_*` 列，来源行仅溯源 |
| r6 | 明细行 → 组件物料 | N:1 | `component_item_id`，真外键 restrict |
| r7 | `engineering_change` → `project` | N:1（可空） | 仅筛选标签，不改变项目 360 |
| r8 | 明细行 → 生产结构行 | N:1 | `structure_line_id` 指向被改 / 被移除行；`add` 为空 |

关系结构（文本图）：

```
items ──1:N──► item_structure (usage=engineering) ──1:N──► line ──N:1──► items(组件)
                     │                                          ▲
                     │(同一 item_id 配对)                        │复制
                     ▼                                          │
                item_structure (usage=production) ──1:N──► line
                     ▲                                          ▲
                     └──────── engineering_change_line ─────────┘
                                 ▲ 1:N
                          engineering_change ──N:1(可空)──► project
```

#### 5.6.3 三个易误判点（与 Fusion 对齐）

| 误判 | Fusion 事实 | 我们的处理 |
|---|---|---|
| 「结构按修订存储」 | 结构不按修订存储，靠组件起止日期与修订日期对齐才「表现为」修订生效结构 | 不建 `revision_id` 外键，继续用 `valid_from/valid_to`（§6.6） |
| 「AML 挂 BOM 行」 | AML 挂 Item，结构行只引用 Item | 本期不建 AML；若建，挂 `items` 不挂行（§14.3） |
| 「变更请求也能改 BOM」 | Change Request / Deviation 无红 line、无版本控制 | 本期只有可执行变更单；建议类请求不做（§14.4） |

## 6. 服务与动作

新增 `meta/services/engineering_change_service.py`（事务边界由调用方控制，与 labor / work_order 服务一致）。

### 6.1 只读差异

```python
EngineeringChangeService(ds).diff(
    source_structure_id, target_structure_id,
    as_of=None,            # 默认今天；按 status=active + valid 窗口过滤
) -> {
    'rows': [{'line_type': 'add|modify|remove', 'match_key': ..., 'old': {...}, 'new': {...}}],
    'ambiguous': [...],
    'source_revision': ..., 'target_revision': ...,
}
```

- 两侧结构必须存在且 `usage` 正确（source=engineering、target=production）、`status=active`；
- 结构行按 `valid_from/valid_to` 过滤，边界规则复用 explode 的 `_covers`（含端点）。

### 6.2 创建变更单

```python
create_change(ds, *, change_type, title, reason, effective_date,
              project_id=None, lines, created_by) -> change_id
# lines: [{'line_type', 'target_structure_id', 'source_structure_id',
#          'source_structure_line_id', 'structure_line_id',
#          'component_item_id', 'operation_seq', 'substitute_group_code',
#          'old_qty_per', 'new_qty_per', 'old_fixed_qty', 'new_fixed_qty',
#          'old_optional_flag', 'new_optional_flag',
#          'old_valid_to', 'new_valid_to', 'note'}]
```

校验：

1. 每条明细的 `target_structure_id` 存在且 `usage=production`（**允许 0 行**；`new` 场景的空白生产结构头须由主数据流程预建），`source_structure_id` 存在且 `usage=engineering`，两者归属同一 `item_id`；生产结构头不存在则明确拒绝，本服务不建头；
2. **P1 限制：所有明细的 `target_structure_id` 必须一致**（一单一个根结构）；表结构已按多物料设计，后续放开无需迁移；
3. `effective_date` 不早于今天（补录需 backdated 权限并打标，默认拒绝）；`apply` 时再次校验（§6.4 前置 4）；
4. `add` 必须带 `source_structure_line_id` 且不带 `structure_line_id`；`modify/remove` 必须带 `structure_line_id` 且属于目标结构，`modify` 还要带 `source_structure_line_id`；
5. 明细行数 1..N，`line_no` 连续；
6. `project_id` 为空或存在；
7. `component_item_id` 不得等于 `target_structure_id` 所属 `item_id`（禁止自引用；多层环路检测 P2）；
8. `change_type` 与 `line_type` 组合：`new` 仅 `add`、`obsolete` 仅 `remove`、`revise` 三类均可；
9. `add` 行不得与目标结构现存行产生同匹配键重复（匹配键见 §5.5）；
10. `qty_per` 与 `fixed_qty` 恰填一个：`add / modify` 行的 `new_qty_per / new_fixed_qty` 二选一，`remove` 忽略；
11. `obsolete` 的明细必须覆盖目标结构当前全部有效行（按匹配键校验，缺行则拒绝）；
12. `add / modify` 行的 `new_*` 值在创建时固化，后续来源行变化不影响已创建明细（`apply` 不读源行）；
13. `new` 要求目标结构当前 0 条有效行；存在有效行时拒绝并提示改用 `revise`（§6.5）。

### 6.3 状态流转

| 动作 | 迁移 | 前置条件 | 权限 |
|---|---|---|---|
| `submit` | `draft → in_review` | 至少 1 条明细 | `engineering_change:create` |
| `approve` | `in_review → approved` | 明细完整、结构未被并发改动 | `engineering_change:approve` |
| `reject` | `in_review → rejected` | 必填驳回原因 | `engineering_change:approve` |
| `cancel` | `draft/in_review/approved → cancelled` | 未 applied | `engineering_change:create` |
| `apply` | `approved → applied` | 见 §6.4 | `engineering_change:apply` |

- 通用更新 / agent 工具对 `status` 的写入被 `requires_state_machine` 拦截；
- 所有动作写审计（操作人、时间、前后状态）；
- **`in_review` 修改明细回 `draft`**（v1.6）：允许增删改，但状态自动回到 `draft`，需重新 `submit`；避免「审批对象 ≠ 提交对象」；
- **职责分离（v1.6）**：创建人不得审批自己创建的变更单；`apply` 人与 `approve` 人应不同（默认开启，可按配置放宽）；
- **Q2 已决**：P1 不接通用 workflow（审批规则尚未定义）；保留 `in_review` 与独立 `approve` 作为接入点，后续只加 `workflow_run_id` 列并让 `submit` 触发，不改状态机；
- **终态（v1.6）**：`applied / rejected / cancelled` 为终态，不可再迁移；`applied` 只能由 `approved` 进入，`cancelled` 可由 `draft / in_review / approved` 进入；终态仅允许查询与导出。

### 6.4 应用变更（`apply`）

单事务内按 `line_no` 顺序执行：

| 明细类型 | 操作 |
|---|---|
| `add` | 用明细 `new_*` 值 INSERT `item_structure_line`（`valid_from=effective_date`，字段白名单见下） |
| `modify` | 旧行 `valid_to = effective_date - 1 天`（关旧）+ 用明细 `new_*` 值 INSERT 新行（`valid_from=effective_date`） |
| `remove` | 旧行 `valid_to = effective_date - 1 天` |

**Q3 补充决定**：`apply` **不新建结构版本、不改 `item_structure.revision`**，只在同一版本内切换行有效期；结构版本级历史留 P2（需要时再加 `new_revision`）。避免「结构版本 + 行有效期」双重记账。

**apply 字段白名单（v1.6）**：新行只写入 `component_item_id / operation_seq / substitute_group_code / qty_per / fixed_qty / optional_flag / valid_from(=effective_date) / valid_to(=new_valid_to) / structure_id / line_no`；其余列取 schema 默认值，**不从来源行复制**。`qty_per` 与 `fixed_qty` 恰填一个。

前置校验（任一失败整体回滚）：

1. 变更单 `status=approved`；
2. 目标结构与创建时 `revision` 一致，来源工程结构 `revision` 亦一致（防止并发改版）；
3. 每条 `structure_line_id` 仍存在且属于目标结构，`source_structure_line_id` 仍存在且属于来源结构；
4. `effective_date` ≥ 今天（补录需 backdated 权限并在审计中标 `backdated`，默认拒绝）；
5. 同一目标结构不允许存在另一张 `approved` 未应用的变更单（串行化，避免两次 apply 互相覆盖）；
6. `add / modify` 明细的 `new_*` 值完整（`qty_per` 与 `fixed_qty` 恰填一个），否则拒绝（防历史草稿缺值）。

执行后：

- 更新变更单 `status=applied / applied_at / applied_by`；
- **不回冲 `work_order_components`**（AC-07 隔离）；
- 幂等：重复 `apply` 已 `applied` 的变更单直接返回成功，不重复写行。

### 6.5 变更类型与能力位（Change Type）

Fusion 的 Change Type 是能力矩阵（是否版本控制 / 审计 / 红 line），不是普通枚举。本期用「枚举 + 固定能力」实现：能力位写死在服务层常量，不建配置表（后续若要按类型扩展红 line，再抽表，见 §14.2.4）。

| `change_type` | 场景 | 允许 `line_type` | 审计 | 结构语义 |
|---|---|---|---|---|
| `new` | 首次把工程 BOM 落到生产 BOM | `add` | ✅ | 建立生产结构首版行（生产结构头须已存在且**当前 0 条有效行**；否则走 `revise`；本服务不建头） |
| `revise` | 改版（增 / 改 / 删混合） | `add / modify / remove` | ✅ | 同版本内切行有效期（§6.6） |
| `obsolete` | 停用工程 BOM 对应的生产行 | `remove` | ✅ | 关闭该结构当前全部有效行；明细必须覆盖完整（§6.2 #11） |

- 「建议类变更」（只提建议、不改结构）不在本期，对应 Fusion 的 Change Request / Deviation（无红 line、无版本控制）；
- 选择逻辑对齐 Fusion：先问「是否需要改结构」→ 是则三选一；否则不做变更单。

### 6.6 版本与生效日规则

Fusion 的核心约束是「任一时刻仅一个修订生效；新修订生效日 = 旧修订结束日；同对象多张 CO 的修订必须用不同生效日」。本期不建修订表，v1.6 把上述语义改写成**不依赖修订表、可直接判定**的区间规则：

| # | 规则 | 本期实现 |
|---|---|---|
| e1 | 同一目标结构同一匹配键，同一时刻只能有一行有效 | `apply` 写新行前先关闭旧行（`valid_to=effective_date-1`），事务内完成 |
| e2 | 生效日不得早于今天 | `create_change` 与 `apply` **双重校验**；补录需 backdated 权限并打标 |
| e3 | 同一目标结构同时最多一张 `approved` 未应用单；新旧行区间不得重叠 | `apply` 前置：同结构无第二张 `approved`；已 applied 的同匹配键行 `[valid_from, valid_to]` 与新行 `[effective_date, new_valid_to)` 不得重叠 |
| e4 | 区间边界定义 | 行有效区间 `[valid_from, valid_to]`（explode `_covers` 含端点）；重叠判定用半开区间 `[effective_date, new_valid_to)`，`new_valid_to` 为空视为 +∞；关旧日 = `effective_date - 1 天`；端点相等不算重叠 |
| e5 | 任一时刻仅一个有效「版本」 | 由 e1 + explode 的 `_covers`（含端点）保证 |
| e6 | `apply` 不新建结构版本 | 只切行有效期，不改 `item_structure.revision`（Q3） |

**版本冲突（Fusion `Resolve Revision Conflicts` 的最小化）**：同一生产结构存在两张 `approved` 未应用变更单时，第二张 `apply` 被拒（§6.4 前置 5），由业务先 `cancel` 或调整生效日后重提。本期不做自动「降级到 Open」流程（对应 Fusion 的 Draft/Open 自动解决），P2 再评估（§14.2.5）。

### 6.7 结构约束（apply 必须守住）

对齐 Fusion `Rules About Item Structures` 的硬约束，本期可落地的最小集：

| # | 约束 | 本期 | 说明 |
|---|---|---|---|
| c1 | 禁止父子倒置 / 自引用 | ✅ | `component_item_id ≠ target 所属 item_id`；多层环路 P2 |
| c2 | 父项 Active 时子件不得 Obsolete | ⚠️ 不做 | 无 `lifecycle_phase`（§14.2.2） |
| c3 | 已批准装配（Preproduction/Production）不得加 Draft 组件 | ❌ 不适用 | 无组件级 Draft 状态 |
| c4 | 已发布 / 挂待定变更的组件不得删 | ✅ 部分 | `apply` 前置：`structure_line_id` 仍存在且属于目标结构 |
| c5 | 只有 single-level 是可编辑视图 | ✅ 语义等价 | 本期只处理单层结构行 |
| c6 | 结构只在创建组织存在 | ❌ 不适用 | 本期单组织 |

- 本期**不做**生命周期四阶段推进（Design → Preproduction → Production → Obsolete）；`change_type=obsolete` 只关闭生产结构行，不等于物料主数据停产；
- 结构版本级历史（多 revision 对比）留 P2。

### 6.8 上下游流程与交接点

Fusion 全链路是「创意 → 需求 → 概念 → 设计（Item/Structure）→ 变更（CR/CO）→ 发布（Product Hub）→ 执行（ERP/制造/计划/采购）→ 质量回流 → 供应商」。G4 只承担「设计 → 变更 → 生效」一段，两侧以交接点连接。下表 13 个交接点来自研究报告 §6.2，标注本项目落点。

| # | 上游 → 下游 | 交接对象 | 本项目落点 | 状态 |
|---|---|---|---|---|
| H1 | 创意 → 需求 | Idea → Requirement | 无创新域 | 不做 |
| H2 | 需求 → 概念 | Requirement → Concept | 无 | 不做 |
| H3 | 概念 → 设计 | Concept → Item/Structure | 物料 + 工程结构（外部创建） | 上游输入 |
| H4 | 设计 → 变更 | Item/Structure → CO | `engineering_change`（draft） | **本期** |
| H5 | 变更 → 生效 | CO → Revision/Structure | `apply` 切行有效期 | **本期** |
| H6 | 变更 → 发布 | CO/Item → Product Hub | 无 Product Hub | 不做 |
| H7 | 发布 → ERP | Item → ERP Item | 无 ERP 集成 | 不做 |
| H8 | 发布 → 制造 | Item/Structure → Work Definition | `work_definition` 不联动（§5.1） | P2 |
| H9 | 发布 → 计划 | Item/Revision → Supply Planning | 无计划域 | 不做 |
| H10 | 发布 → 采购 | Item/AML → 寻源 | 无 AML | 不做 |
| H11 | 执行 → 质量 | 收货/WIP → Quality Issue | `case`（质量域既有） | 不联动 |
| H12 | 质量 → 变更 | Quality Action → CO | 未来可加 `case_id → engineering_change` | P2 |
| H13 | 供应商 → 设计 | Supplier Portal → CR | 无 | 不做 |

**下游消费（本期必须讲清的三条）**

1. **工单**：展开快照在 `work_order_components`，变更不回冲（AC-07 / AC-G4-4）；新工单按生效日后的结构行展开。
2. **成本 / 计划**：本期无成本卷算与计划域，`apply` 只影响后续 BOM 读取方。
3. **Where Used（影响预览）**：反向查父项结构 + 在途工单，只读（AC-G4-9）；不触发任何下游状态变化。口径（v1.6）：默认单层父项，可选 `depth=2` 多层；在途工单 = 未完工状态集合（复用工单域枚举，不另建）；返回 `{parent_structures[], work_orders[], truncated}`，不写任何表。

**上游输入（本期依赖的前置）**

- 工程结构（`usage=engineering`）与生产结构（`usage=production`）必须已存在且 `status=active`（生产结构允许 0 行，见 §6.5 `new`）；
- 工程结构由外部（设计工具 / 手工）维护，本期只读；变更单不创建工程结构。

## 7. API

统一前缀 `/api/v1`，响应走 `_response_contract`，不直接使用 `jsonify`。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/engineering-changes` | 列表（`status / item_id / project_id` 过滤，分页） |
| GET | `/engineering-changes/<id>` | 头 + 明细 |
| POST | `/engineering-changes/diff` | 只读差异预览（不落库） |
| POST | `/engineering-changes` | 从差异创建变更单 |
| POST | `/engineering-changes/<id>/lines` | 新增明细（仅 draft / in_review） |
| PUT | `/engineering-changes/<id>/lines/<lid>` | 修改明细（仅 draft / in_review；in_review 改后回 draft） |
| DELETE | `/engineering-changes/<id>/lines/<lid>` | 删除明细（仅 draft / in_review；in_review 改后回 draft） |
| POST | `/engineering-changes/<id>/submit` | 提交评审 |
| POST | `/engineering-changes/<id>/approve` | 批准（body 可带意见；创建人不得审批） |
| POST | `/engineering-changes/<id>/reject` | 驳回（必填原因） |
| POST | `/engineering-changes/<id>/cancel` | 取消 |
| POST | `/engineering-changes/<id>/apply` | 应用到生产 BOM（审批人不得 apply；回溯需 backdated 权限） |

- 通用 BO 读写对该对象关闭（`skip_generic_api`）；读也可走专用 GET，避免与状态机语义混淆；
- 权限键：`engineering_change:view / create / approve / apply / backdated`；新增 `backdated` 用于放行 `effective_date < today` 的回溯生效（admin `*` 视为通过），写入权限 YAML（不在代码硬编码）；
- 错误码映射：`EC_LINE_NOT_FOUND`→404；`EC_LINE_OVERLAP / EC_CONFLICT_APPROVED / EC_REVISION_DRIFT`→409；`EC_SOD_APPROVER / EC_SOD_APPLIER`→403。

## 8. 前端（P1 最小集）

| 页面 | 内容 |
|---|---|
| 变更单列表 | 状态 / 物料 / 项目 / 生效日列；状态筛选；新建入口 |
| 变更单详情 | 头信息 + 明细表（`line_type` 色标）+ 状态动作按钮（按权限） |
| 差异预览 | 选择工程结构 / 生产结构 / 基准日 → 只读差异表；勾选行 + 填写原因 → 创建变更单 |

- 复用现有 BO 列表壳与抽屉表单；**项目 360 不新增段**；
- 写操作全部走 §7 专用端点，不经过通用 `PUT /bo/...`。

## 9. 迁移与 YAML 落点

| 项 | 内容 |
|---|---|
| 迁移 | `v200__engineering_change.py`：建 `engineering_changes` / `engineering_change_lines` + 索引；`verify / migrate / rollback`（rollback 先删明细表再删头表） |
| YAML | `meta/schemas/engineering_change.yaml`、`engineering_change_line.yaml`（`skip_generic_api` / `requires_state_machine` / `rules` 状态迁移） |
| 菜单 | 工程变更单菜单节点（挂在物料 / BOM 域下） |
| 权限 | `engineering_change:*` 四个权限键 |
| 增量列（v1.6） | `v461__engineering_change_v16_fields.py`：ALTER 9 列（头表 `submitted_at / approved_at / approved_by`；明细 `operation_seq / substitute_group_code / old/new_fixed_qty / old/new_optional_flag`），存量只填 NULL 回填；`v200` **仅建表**，不得合并；两个 YAML 与 DDL 同步 |
| 回归 | `check_architecture.py` 计数不得上升；通用 CRUD 拦截测试 |

### 9.1 规则承载映射（声明式 vs service-only）

| 规则 / 字段 | 承载方式 | 说明 |
|---|---|---|
| 字段定义 / 类型 / 必填 / 枚举 | YAML（声明式） | `meta/schemas/engineering_change*.yaml`；DDL 由迁移同步 |
| 状态迁移图（draft → in_review → approved → applied） | YAML `transitions`（声明式） | 供 TransitionService 做 guard → CAS |
| 状态 × 字段只读（R-MM-03） | YAML `field_policies`（声明式） | in_review / approved / applied 等按状态锁定 |
| 状态迁移权限键 | YAML `transitions.permission` + API 装饰器 | 服务层不重复判权 |
| `change_no` 生成（`EC-yyyyMM-seq`） | **service-only** | `_next_change_no` + `uq_ec_change_no` 唯一索引兜底；YAML 不声明 numbering |
| P1 单 `target_structure_id` 限制 | **service-only** | 表结构允许多结构，P1 服务层拒绝跨结构 |
| diff 匹配键 K / ambiguous 判定 | **service-only** | `diff_structures` 实时计算，不落表 |
| 创建时 revision 快照 + 并发改版校验 | **service-only** | `target_revision` / `source_revision`；approve / apply 比较 |
| `new_*` 固化值 → apply 落库 | **service-only** | apply 按白名单写入，不复制来源行当前值（AC-G4-16） |
| qty_per / fixed_qty 二选一、可选件语义 | **service-only**（已实现） | add / modify 在创建、明细 CRUD、apply 前置三处校验恰填一个，违反报 `EC_QTY_EXCLUSIVE` |

### 9.2 v1.6 实施状态（2026-12-06）

| 条目 | 状态 | 说明 |
|---|---|---|
| 头表 3 字段 / 明细 6 字段、`v461` 迁移、submit / approve 时间戳、apply 固化 `new_*`、submit 确认文案 | 已实现 | 见 §9 增量列与 §9.1；单测覆盖「来源行改动后 apply 仍写创建时固化值」 |
| AC-G4-19 明细增删改 + in_review 修改回 draft | 已实现 | §7 新增 3 条明细 CRUD 端点（仅 draft / in_review）；in_review 修改直接 UPDATE 回 draft 并清 `submitted_at`；详情页提供「新增明细 / 编辑 / 删除」入口 |
| AC-G4-21 职责分离（创建人不得审批；apply 人 ≠ 审批人） | 已实现 | 默认开启，`ENGINEERING_CHANGE_ENFORCE_SOD=0` 可放宽；approve 创审同人报 `EC_SOD_APPROVER`，apply 与审批同人报 `EC_SOD_APPLIER` |
| §6.4-6 add / modify 的 `new_*` 完整性（`qty_per` / `fixed_qty` 二选一） | 已实现 | 创建、明细 CRUD、apply 前置统一 `EC_QTY_EXCLUSIVE` 校验 |
| AC-G4-15 同键有效期重叠拒绝 | 已实现 | apply 前按 `target_structure_id + component_item_id + substitute_group_code + operation_seq` 查存量有效行，区间重叠报 `EC_LINE_OVERLAP`（端点相等不算重叠，跳过 modify 自身待关旧行） |
| AC-G4-18 回溯生效（backdated 权限旁路） | 已实现 | `effective_date < today` 时 create / apply 需 `engineering_change:backdated`，否则 `EC_EFFECTIVE_DATE_INVALID`；审计 note 标记 `backdated` |

## 10. 分期

| 阶段 | 内容 | 出口 |
|---|---|---|
| **P1（本期）** | 差异预览 + 变更单（draft/in_review/approved/applied）+ apply + 专用 API + 最小前端 | G4 从「无消费方」变为「有可审计的工程变更链路」 |
| P2 | 生效日定时应用；影响预览扩展到更多单据类型（仍只读） | 减少手工 apply |
| P3 | ECO 与工单追溯、项目 BOM 基线对比（仅在真实诉求出现时） | 对应主 Spec §8.4「何时再做」 |

## 11. 验收标准

| # | 标准 |
|---|---|
| AC-G4-1 | `explode_item(usage='engineering')` 仍返回空集合并提示；工程 BOM 不参与生产展开 |
| AC-G4-2 | 差异算法对 add / modify / remove 三类均能精确识别；同键多行标记 `ambiguous`，不自动生成明细 |
| AC-G4-3 | `apply` 后：新增行生效、修改行「旧行关闭 + 新行生效」、移除行失效；历史行可查 |
| AC-G4-4 | `apply` 前后 `work_order_components` 行数 / 值不变（AC-07 不回冲） |
| AC-G4-5 | 通用 BO 更新 `status` 被拒；状态只能经 §6.3 专用动作 |
| AC-G4-6 | 并发场景：目标结构 `revision` 变化或已有未应用变更单时，`apply` 拒绝并回滚 |
| AC-G4-7 | 重复 `apply` 幂等；变更单 `project_id` 可空；项目 360 仍五段 |
| AC-G4-8 | 所有动作写审计（人 / 时间 / 前后状态） |
| AC-G4-9 | 变更单详情可查看影响预览：受影响父项结构 + 在途工单清单；预览为只读，不得修改工单或结构 |
| AC-G4-10 | 多物料预留：表结构允许明细各自挂结构；P1 服务层对跨 `target_structure_id` 的变更单报错（后续放开不改表） |
| AC-G4-11 | `apply` 不改变 `item_structure.revision`，只切换行 `valid_to/valid_from`；explode 按日期正确区分新旧 |
| AC-G4-12 | 变更类型与行类型组合受限：`new` 只允许 `add`、`obsolete` 只允许 `remove`、`revise` 三类均可；违规创建被拒 |
| AC-G4-13 | `component_item_id` 等于目标结构所属 `item_id` 的自引用行被拒（父子倒置最小防护） |
| AC-G4-14 | 同一目标结构已存在另一张 `approved` 未应用变更单时，第二张 `apply` 被拒并整体回滚 |
| AC-G4-15 | 生效日与同键既有有效行区间重叠时，`apply` 被拒（即 e3 / e4 生效） |
| AC-G4-16 | 审批值 = 落库值：`approve` 后修改来源行字段，`apply` 落库仍为明细固化值；来源行被删除时 `apply` 拒绝 |
| AC-G4-17 | `new` 场景：生产结构头已存在但 0 行时可创建并 apply；结构头不存在时创建被拒，服务不自动建头 |
| AC-G4-18 | 回溯生效：`effective_date < 今天` 的 `create / apply` 默认被拒；具备 backdated 权限时允许且审计标记 `backdated` |
| AC-G4-19 | `in_review` 阶段修改明细后状态回到 `draft`，未重新提交不能 `approve` |
| AC-G4-20 | `obsolete` 明细未覆盖目标结构全部有效行时，创建被拒（§6.2 #11） |
| AC-G4-21 | 职责分离：创建人 `approve` 自己被拒；`apply` 人与 `approve` 人相同被拒（默认开启） |

## 12. 风险与回滚

| 风险 | 处理 |
|---|---|
| 变更直接改主数据，误操作影响新工单 | `approve` 与 `apply` 双权限分离；审计留痕；`effective_date` 不早于今天 |
| 两张变更单并发改同一生产结构 | apply 前置校验「同一目标结构仅一张 approved 未应用」+ 事务 |
| `valid_to` 边界误判 | 沿用 explode `_covers` 的「含端点」语义；关旧日 = 生效日前一天 |
| 结构 `revision` 漂移 | 创建时记录、apply 时比对，不一致拒绝 |
| 审批后来源行被改 | 明细固化 `new_*` 值，`apply` 不读源行；来源行删除则 `apply` 拒绝（§6.4 前置 3） |
| 回溯生效改写历史 | `effective_date` 在 create / apply 双重校验；补录需 backdated 权限并在审计打标 |
| 回滚 | 迁移 `rollback` 只删两张新表；已应用的 BOM 变更通过反向变更单处理，不做自动回滚 |

## 13. 待评审确认（2026-11-03 已采纳 Oracle/NetSuite 对标结论）

| # | 问题 | 决定 | 依据 |
|---|---|---|---|
| Q1 | 变更单是否需要 `project_id` | 保留可空；仅筛选标签，不加 360 段；标注「平台扩展，Oracle/SAP 的 ECO 无项目关联」 | NetSuite/EBS ECO 无项目字段 |
| Q2 | 审批是否接通用 workflow | P1 不接；保留 `in_review` + 独立 `approve` 作为 seam，后续只加 `workflow_run_id` | NetSuite SuiteApprovals 把审批作为一等能力，但平台审批规则未定义 |
| Q3 | `modify` 关旧开新 vs 原地更新 | 关旧开新；**`apply` 不新建结构版本**，只切行有效期 | Oracle 用生效/失效日期表达增删改 |
| Q4 | `remove` 物理删 vs `valid_to` 失效 | `valid_to` 失效；**草稿明细允许物理删**，apply 后只失效 | 保留历史可追溯 |
| Q5 | 变更单是否允许跨物料 | 表结构支持多物料（`item_id / struct` 下沉明细）；**P1 服务层限制同一目标结构**，后续放开零迁移 | NetSuite ECO 支持一单多 item |
| Q6 | `new` 变更单的前置（v1.6） | 生产结构头须由主数据流程**预建（可为空）**；本服务只落首版行，不建结构头；结构头不存在则拒绝 | Teamcenter/Fusion 的结构头均先于变更存在；避免变更服务承担主数据职责 |
| Q7 | 回溯生效（v1.6） | 默认拒绝；具备 backdated 权限时允许，并在审计中标 `backdated`；不做自动重算历史区间 | 避免 `valid_to` 切断已发生区间，导致历史读数被改写 |
| Q8 | 审批留痕（v1.6） | 头表补 `submitted_at / approved_at / approved_by` 供查询；权威审计仍以 audit_log 为准 | 三家均有审批时间/人；避免只靠通用日志难以列表展示 |
| Q9 | 职责分离（v1.6） | 创建人不得自审；`apply` 人 ≠ `approve` 人；默认开启、可配置 | SAP/Teamcenter 的审批权限矩阵最小化落地 |

## 14. 取舍清单（Fusion 对标，v1.5 新增）

> 依据 [`research-fusion-plm-object-model-2026-12-05.md`](./research-fusion-plm-object-model-2026-12-05.md) §8.2 差距表，逐条给出「本期做 / P2 / 不做」结论。原则：只补「变更四件套」中缺失且低成本的部分，不把 G4 扩成完整 PLM。

### 14.1 结构域旁支（不做）

| 差距 | 结论 | 理由 |
|---|---|---|
| Substitute（替代件） | 不做 | BOM 差异只比较主件；替代件属独立建模 |
| Reference Designator（位号） | 不做 | 无电子装配诉求；需要时在 `item_structure_line` 加 JSON 字段 |
| Delete Group | 不做 | 用 `valid_to` 失效，不物理删结构 |
| Structure 类型（model / option class / planning） | 不做 | 本期只有 standard 单层结构 |
| common 结构（跨组织共享） | 不做 | 单组织；跨组织时再评估 |

### 14.2 变更域差距（分级处理）

| # | 差距 | 结论 | 理由 / 落点 |
|---|---|---|---|
| 14.2.1 | 无 Item Revision 独立表 | P2 | 结构不按修订存储；`structure.revision` + 行有效期已表达时间轴；建表需迁移与组织维度，收益低 |
| 14.2.2 | 无生命周期四阶段 | P2 | 需 `lifecycle_phase` + 阶段推进规则 + 父子约束；本期以 `change_type=obsolete` 近似停用 |
| 14.2.3 | 受影响对象仅 BOM 行 | 本期不做抽象 | `engineering_change_line` 即受影响对象；Item 属性 / AML / 附件变更不在本期 |
| 14.2.4 | Change Type 只是枚举 | 本期枚举 + 固定能力 | 能力位写服务层常量；若需按类型放开红 line，再抽 `change_type` 配置表 |
| 14.2.5 | 无版本冲突自动解决 | 本期拒绝 + 人工处理 | 双 approved 拒绝 apply；自动降级 / 批处理留 P2 |
| 14.2.6 | 无字段级红 line | 本期行级操作记录 | 一条明细 = 一条操作；只记用量与失效窗口，不记逐属性旧值 / 新值 |
| 14.2.7 | 无审批多流 / BPM | 本期状态机 | 保留 `in_review` + `approve` seam；加 `workflow_run_id` 即可接入 |
| 14.2.8 | 无 NIR（新 Item 申请） | 不做 | 物料创建走既有主数据流程，不属 G4 |

### 14.3 协同域（不做）

| 差距 | 结论 | 理由 |
|---|---|---|
| Manufacturer / Manufacturer Part | 不做 | 采购寻源域已有供应商主数据，不在 BOM 变更范围 |
| AML（挂 Item） | 不做 | 若未来做，必须挂 `items` 而非结构行（Fusion 语义） |
| Supplier Portal | 不做 | 无供应商门户 |

### 14.4 质量 / 创新域（不做，仅留扩展点）

| 差距 | 结论 | 理由 |
|---|---|---|
| Change Request / Deviation | 不做 | 建议类请求无红 line、无版本控制；本期只做可执行变更单 |
| Quality Issue / Action 联动 | P2 | 未来 `case_id` 外键挂 `engineering_change`，形成「议题 → 变更」闭环 |
| Problem Report / Corrective Action | 不做 | 属质量域 change type，不进 BOM 变更 |
| Idea / Requirement / Concept / Proposal | 不做 | 无创新域 |

### 14.5 结论

G4 补齐后覆盖 Fusion「变更四件套」中的三件（受影响对象 = 明细、生效日 = `effective_date`、审批 = 状态机 + 权限），第四件「红 line 逐属性记录」以行级操作降级实现。结构域旁支、协同域、质量 / 创新域明确不做，避免把 ECM 专题扩成 PLM 全量。

### 14.6 三产品对标后仍不做（v1.6）

> 依据 Fusion / SAP / Teamcenter 三份对象模型研究。列为「不做」的能力，评审时不再重复讨论；需要时另立专题。

| 能力（来源） | 结论 | 理由 / 本期替代 |
|---|---|---|
| PR → CR → CN 三级变更链（Teamcenter CMII） | 不做 | 本期只有 CN 等价物（可执行变更单）；建议类请求见 §14.4 |
| 四类受影响文件夹 problem / impacted / solution / reference（Teamcenter） | 不做 | 用单表明细 + where-used 只读预览替代 |
| 变更分级 Major / Standard / Minor（Teamcenter 实践） | 不做 | `change_type` 固定三值 + 能力位固定（§6.5） |
| Revision Rule / 按发布状态解析结构（Teamcenter） | 不做 | 本期**只按日期**解析，不支持「发布状态视图」 |
| 使用级独立修订 / 发布（Teamcenter 2512 Usage BOM） | P3 | 行有效期近似，无行级状态与审批；出现真实诉求再评估 |
| 变型 / 序列号 / 单元 effectivity（Teamcenter / SAP） | P3 | 仅日期生效（A.4 已有结论） |
| Dataset / 附件 / 图文档红 line | 不做 | 变更单只承载 BOM 行操作，不含图文档 |

## 15. 变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-11-03 | v1.0 | 初稿：裁决 Q2（engineering 补消费方）、变更单两表、差异实时计算、apply 规则、P1/P2/P3 分期与 8 条验收 |
| 2026-11-03 | v1.1 | SAP / Oracle 对标后校正：明确本设计为 ECM（非 ETO）；P1 增补 where-used 影响预览；新增 AC-G4-9；补充附录 A |
| 2026-11-03 | v1.2 | 定位收口：G4 拆为**独立专题（ECM）**，不占 project 轨 M4；取证确认 project 轨无硬依赖（`engineering_change` 仅存于本稿，`usage=engineering` 无任何代码消费方） |
| 2026-11-03 | v1.3 | 采纳 Oracle/NetSuite 结论：结构 / 物料下沉明细行（多物料预留，P1 限制单目标结构）、`apply` 不新建结构版本、草稿明细可物理删、`project_id` 定为平台扩展标签；Q1–Q5 转已决；新增 AC-G4-10/11；影响预览归入 P1、P2 只做定时应用与扩展 |
| 2026-11-03 | v1.4 | 实施回填：明细行增 `target_revision` / `source_revision` 快照列（`apply` 并发校验用）；迁移号定稿 `v200`（v196/v198/v199 均已被占用或预占）；`apply` 的 `modify` 新行另取 `line_no`（`(structure_id, line_no)` 唯一）；状态迁移与 apply 改为条件更新防并发 |
| 2026-12-06 | v1.5 | 依据 Fusion PLM 对象模型研究细化：新增 §5.6 对象与关系模型（15 类对象映射、8 条关系、3 个易误判点）、§6.5 变更类型能力位、§6.6 版本与生效日规则、§6.7 结构约束、§6.8 上下游 13 个交接点；新增 §14 取舍清单（结构旁支 / 变更域分级 / 协同 / 质量创新）；补充创建校验 7–9 与 AC-G4-12~15；Q 与既有裁决不变 |
| 2026-12-06 | v1.6 | 三产品（Fusion / SAP / Teamcenter）综合对标：① 明细补 `operation_seq / substitute_group_code` 与 `old/new_fixed_qty`、`old/new_optional_flag`，明确 **apply 只读明细固化值**（修复审批值 ≠ 落库值）；② `new` 前置明确为「生产结构头预建、可为空」；③ `effective_date` 在 create/apply 双重校验，回溯需权限并打标；④ `in_review` 改明细回 `draft`、SoD、`obsolete` 全覆盖校验；⑤ e3/e4 改写为半开区间可判定规则；⑥ 头表补审批留痕三列；⑦ 补 where-used 口径、单结构假设、定位补注与差异快照语义；⑧ 新增 §14.6 三产品「不做」清单、附录 B 术语表、AC-G4-16~21；⑨ SSOT 收敛：匹配键 K 补结构作用域与 NULL 语义、迁移号口径（v200 仅建表）、revision 校验边界、`new` 零行前置、`item_id` 派生规则、终态声明、重复定义改为引用；裁决不变 |

---

## 附录 A：业界对标（SAP / Oracle）与设计校正

### A.1 对标对象

- **SAP**：ETO 业务流程（SD 销售订单 → PS 项目/WBS → 设计/BOM/工艺 → MRP/生产订单 → 交付结算）；ECM 工程变更管理（Change Master Record）；BOM 用途键（1 生产 / 2 设计 / 3 通用 / 5 销售 / 6 成本）。
- **Oracle**：EBS 离散制造中 `Engineering BOM` 与 `Manufacturing BOM` 分离，ECO 可由 mass change 生成并支持未来生效日；Project Manufacturing 用「项目引用 / 项目库存」支持按项目生产；Fusion PLM / NetSuite 的 `Change Order` 以受影响对象 + 审批工作流 + BOM revision 为核心。

### A.2 九维对比

| 维度 | SAP | Oracle | 本设计（G4） |
|---|---|---|---|
| 业务模式定位 | **ETO**：销售订单 + 项目/WBS + Super BOM + 项目库存；**ECM** 是独立变更机制，可与 ETO 组合 | **Project Manufacturing**（项目引用/项目库存）与 **Change Order** 分离，可组合 | **只做 ECM**；无订单驱动的项目专用 BOM |
| BOM 种类 | 用途 1 生产 / 2 设计 / 3 通用 / 5 销售 / 6 成本 | Engineering BOM 与 Manufacturing BOM 分开 | `production / engineering` 等四值，语义对齐 SAP 用途 1/2 |
| 变更单据 | Change Master Record（变更号）覆盖 BOM、工艺路线、物料、文档 | ECO / Change Order，关联受影响 BOM、组件、工艺 | `engineering_change` + 明细，仅 BOM |
| 生效控制 | 日期生效，或参数生效（序列号 / 批次 / 客户等） | 日期 / 序列号 effectivity；工程 BOM 支持未来生效日 | **仅日期**（`effective_date`） |
| 版本与历史 | 变更前后双版本保存，变更号长期可追溯 | BOM revision + ECO 历史 | 结构 `revision` + 关旧开新（`valid_to`） |
| 影响分析 | where-used / change monitor / 按用途释放 | affected objects / where-used | **v1.1 补只读影响预览**（父项结构 + 在途工单） |
| 审批 | 变更号审批与释放 | Approval workflow | 状态机 + approve/apply 双权限 |
| 项目 / 订单 | ETO：WBS、项目库存、按项目成本归集 | Project Manufacturing：项目引用、项目库存 | `project_id` 可空，仅归集，不建项目 BOM |
| 工艺路线联动 | ECM 同一变更号可覆盖 routing | 变更单可含工艺/流程变更 | 本期不联动（工艺走 `work_definition`，G3） |

### A.3 结论

1. **选型正确**：`usage=engineering` 对应 SAP 的「设计 BOM（用途 2）」，`production` 对应「生产 BOM（用途 1）」；两套 BOM 并行、变更单驱动 EBOM→MBOM，与 SAP ECM / Oracle ECO 属同一族。
2. **不是 ETO**：ETO 的核心是「销售订单 → 项目专用 BOM/工艺 → 项目库存/成本」，本设计没有这一层；D5 明确不建项目 BOM 快照，故 ETO 链路不在 G4 范围。把 G4 称为 ETO 会误导评审。
3. **最小必要补齐是影响分析**：SAP / Oracle 的变更单都以 where-used 影响面为前提；本设计原先只有「差异」，缺少「改了会影响谁」，v1.1 已补 AC-G4-9 与 P1 影响预览。

### A.4 差距分级

| 级别 | 差距 | 处理 |
|---|---|---|
| P1（本期） | where-used 影响预览（父项结构 + 在途工单，只读） | 已补入 §2.1 / AC-G4-9 |
| P2 | ECR（变更申请）与 ECO（变更执行）分离；影响面扩展到在途采购/工单；工艺路线联动 | 真实审批诉求出现再做 |
| P3 / 不做 | 参数化 effectivity（序列号 / 批次 / 客户）、redline 图文档、按用途释放（仅成本不生产）、项目专用 BOM（D5） | 平台无对应诉求，明确不做 |

### A.5 若产品目标确实是 ETO

则不能扩展 G4，应另立 **G15（按单设计链路）**，最小范围：

1. 销售订单/项目 → 项目专用 BOM 与工艺（允许从标准 BOM 复制后本地修改）；
2. 项目库存/项目引用（采购与生产按项目归集）；
3. 项目成本归集（设计工时 + 制造工时 + 采购）。

在此之前，G4 的 ECM 链路可独立交付，不会与 ETO 方案冲突。

---

## 附录 B：术语与三产品口径（v1.6）

> 用于统一评审语言。关键差异：三家的「变更」都作用在**工程侧**（授权工程修订，再派生制造）；本设计的「变更」作用在**生产侧**（工程结构只读，变更单负责落地）。其余术语按本表对齐，取舍见 §14.6。

### B.1 术语对照

| 术语 | 本设计（G4） | Teamcenter | SAP | Fusion |
|---|---|---|---|---|
| 变更单 | `engineering_change`（头 + 明细） | Change Notice（ECN / ECO） | Change Master Record | Change Order |
| 变更类型 | `change_type ∈ {new, revise, obsolete}` | Change Class（Major / Standard / Minor，实践而非对象） | Change Type / 变更号类型 | Change Type（能力矩阵） |
| 变更前置 | 无（只有可执行单） | Problem Report → Change Request → Change Notice | 变更申请 / 变更号 | Change Request / Deviation |
| 受影响对象 | `engineering_change_line`（BOM 行级） | 四类文件夹中的 impacted / solution items | 受影响 BOM / 组件 / 工艺 | Affected Object |
| 生效 | `effective_date` + 行 `valid_from / valid_to` | Effectivity（date / serial / unit / variant）+ Revision Rule | 日期 / 参数生效 | Effectivity（日期区间） |
| 修订 | `item_structure.revision`（字段，不建表） | Item Revision（独立对象，结构挂修订） | 变更前后双版本 | 结构不按修订存，靠日期对齐 |
| 发布状态 | 结构 `status=active`（二值） | Release Status（Prototype / Preproduction / Production / Obsolete） | 变更号释放状态 | Product Hub 发布 |
| 审批 | 状态机 + `approve` 权限 | Workflow / Task | 变更号审批 / 释放 | Workflow |

### B.2 一句话对比

| 产品 | 结构承载 | 变更落点 | 对 G4 的结论 |
|---|---|---|---|
| Fusion | 结构不按修订存，行有效期 | Change Order 作用于结构 | G4 的行有效期路线与其同源 |
| SAP | BOM 用途键 + 变更号 | 变更号覆盖 BOM / 工艺 / 物料 | G4 只取「日期生效 + 变更单」，不取多对象覆盖 |
| Teamcenter | BOM View Revision（revision-centric） | Change Notice 授权工程修订 | G4 方向相反（工程只读 → 生产落库），不做修订对象 |

