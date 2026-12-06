# 细化稿：G4 工程 BOM 消费方（工程变更单 + 差异应用）

- 文档版本：v1.11
- 日期：2026-11-03（v1.5 细化：2026-12-06；v1.6 三产品综合对标：2026-12-06；v1.7 PLM 主线 P1 细化 + Item Revision 二次对标：2026-12-06；v1.8 P2 细化：2026-12-06；v1.9 SSOT / 元数据驱动审视：2026-12-06；v1.10 P2-1 实施回填：2026-12-06；v1.11 P2-2 实施回填：2026-12-06）
- 状态：v1.7 的 P1-1~P1-4 已实现并验证；v1.10 的 P2-1（到期自动应用）已实现并验证；v1.11 的 P2-2（影响预览扩展）已实现并验证
- 归属：**独立专题（ECM 工程变更管理）**，不占 project 轨里程碑 M4；project 轨对其无硬依赖，属非阻塞项
- 关联主 Spec：[`spec-project-type-object-model-research-2026-10-31.md`](./spec-project-type-object-model-research-2026-10-31.md) §3 G4 / §7 Q2 / §8.4 D5
- 关联对象：`items` / `item_structure` / `item_structure_line` / `work_order_components` / `work_definition`
- 关联研究：[`research-fusion-plm-object-model-2026-12-05.md`](./research-fusion-plm-object-model-2026-12-05.md)（v1.5 细化依据）、[`research-sap-plm-object-model-2026-12-06.md`](./research-sap-plm-object-model-2026-12-06.md)（SAP PLM 对标）、[`research-teamcenter-plm-object-model-2026-12-06.md`](./research-teamcenter-plm-object-model-2026-12-06.md)（Siemens Teamcenter 对象模型对标）；v1.7 二次对标 Windchill / Agile / Teamcenter / ENOVIA / Aras / Arena / Fusion Manage / SAP / D365 / Odoo / NetSuite（外部官方资料，结论见 §14.2.1）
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
| BOM 基线冻结 / 多版本对比报表 | 不做；v1.7 只在头表存 `baseline_hash / baseline_at` 用于漂移检测，不存结构快照、不做版本对比报表（§9.1） |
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
| `baseline_hash` | string(64) | v1.7：提交时目标结构行签名（SHA-256 hex）；`approve / apply` 重算比对，漂移报 `EC_BASELINE_DRIFT`；存量单 NULL 视为跳过 |
| `baseline_at` | datetime | v1.7：基线签名时间（可空） |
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
8. `change_type` 与 `line_type` 组合：`new` 仅 `add`、`obsolete` 仅 `remove`、`revise` 三类均可（v1.7 起改由 YAML `allowed_line_types` 提供，见 §6.5；此处为默认值口径）；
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
6. `add / modify` 明细的 `new_*` 值完整（`qty_per` 与 `fixed_qty` 恰填一个），否则拒绝（防历史草稿缺值）；
7. 生效日排期唯一性（e7，§6.6）命中报 `EC_EFFECTIVE_DATE_CONFLICT`；基线漂移（P1-4，§9.1）命中报 `EC_BASELINE_DRIFT`。

执行后：

- 更新变更单 `status=applied / applied_at / applied_by`；
- **不回冲 `work_order_components`**（AC-07 隔离）；
- 幂等：重复 `apply` 已 `applied` 的变更单直接返回成功，不重复写行。

### 6.5 变更类型与能力位（Change Type）

Fusion 的 Change Type 是能力矩阵（是否版本控制 / 审计 / 红 line），不是普通枚举。**v1.7 起能力位下沉为 YAML 元数据声明**：在 `engineering_change.yaml` 的 `change_type.enum_values` 每个值上声明 `capabilities`（`revision_control / redline_enabled / audit_required`）与 `allowed_line_types`，服务通过元数据注册表读取，不在代码硬编码、不建配置表（单一事实见 §9.1）。新增类型只需改 YAML，不改代码。

| `change_type` | 场景 | 允许 `line_type` | 能力位（默认） | 结构语义 |
|---|---|---|---|---|
| `new` | 首次把工程 BOM 落到生产 BOM | `add` | `revision_control=false`；`redline=false`；`audit=true` | 建立生产结构首版行（生产结构头须已存在且**当前 0 条有效行**；否则走 `revise`；本服务不建头） |
| `revise` | 改版（增 / 改 / 删混合） | `add / modify / remove` | `revision_control=true`；`redline=true`；`audit=true` | 同版本内切行有效期（§6.6） |
| `obsolete` | 停用工程 BOM 对应的生产行 | `remove` | `revision_control=false`；`redline=false`；`audit=true` | 关闭该结构当前全部有效行；明细必须覆盖完整（§6.2 #11） |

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
| e7 | 同键已排期行的起始日唯一（v1.7） | `apply` 前置：同 `target_structure_id + component_item_id + substitute_group_code + operation_seq` 的 applied 行若 `valid_from == effective_date`，报 `EC_EFFECTIVE_DATE_CONFLICT`；与 e3 的区间重叠（`EC_LINE_OVERLAP`）分列两个错误码，避免同一原因两种提示 |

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

- `item_structure.revision` 语义 = **BOM 结构版本（Structure Revision）**，不是物料设计修订（Item Revision）；物料修订能力见 §14.2.1，UI / 文档不得简写为「物料修订」；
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
3. **Where Used（影响预览）**：反向查父项结构 + 在途工单，只读（AC-G4-9）；不触发任何下游状态变化。口径（v1.7）：`depth` 默认 1、允许 1–5，BFS 逐层反查并做环路检测（`visited`）；`limit` 默认 500 行，超出即截断；在途工单 = 未完工状态集合（复用工单域枚举，不另建）；返回 `{parent_structures[], work_orders[], truncated}`，每行附 `depth`，不写任何表。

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
| GET | `/engineering-changes/<id>/where-used` | 影响预览（只读）；`depth` 默认 1（1–5），`limit` 默认 500；返回 `truncated` 与每行 `depth` |

- 通用 BO 读写对该对象关闭（`skip_generic_api`）；读也可走专用 GET，避免与状态机语义混淆；
- 权限键：`engineering_change:view / create / approve / apply / backdated`；新增 `backdated` 用于放行 `effective_date < today` 的回溯生效（admin `*` 视为通过），写入权限 YAML（不在代码硬编码）；
- 错误码映射：`EC_LINE_NOT_FOUND`→404；`EC_LINE_OVERLAP / EC_CONFLICT_APPROVED / EC_REVISION_DRIFT / EC_EFFECTIVE_DATE_CONFLICT / EC_BASELINE_DRIFT`→409；`EC_SOD_APPROVER / EC_SOD_APPLIER`→403。

## 8. 前端（P1 最小集）

| 页面 | 内容 |
|---|---|
| 变更单列表 | 状态 / 物料 / 项目 / 生效日列；状态筛选；新建入口 |
| 变更单详情 | 头信息 + 明细表（`line_type` 色标、固定用量 / 可选件）+ 明细增删改（仅 draft / in_review）+ 状态动作按钮（按权限） |
| 差异预览 | 选择工程结构 / 生产结构 / 基准日 → 只读差异表；勾选行 + 填写原因 → 创建变更单 |

- 复用现有 BO 列表壳与抽屉表单；**项目 360 不新增段**；
- 写操作全部走 §7 专用端点，不经过通用 `PUT /bo/...`；
- P2-1 前端（已实现）：详情页「到期自动应用」开关（`draft / in_review / approved` 可切换，走 `PUT /<id>/auto-apply`）；列表增「自动应用」列并标记 `approved && effective_date<=today` 的「待应用 / 逾期」；不提供批量应用按钮（统一走调度审计）。

## 9. 迁移与 YAML 落点

| 项 | 内容 |
|---|---|
| 迁移 | `v200__engineering_change.py`：建 `engineering_changes` / `engineering_change_lines` + 索引；`verify / migrate / rollback`（rollback 先删明细表再删头表） |
| YAML | `meta/schemas/engineering_change.yaml`、`engineering_change_line.yaml`（`skip_generic_api` / `requires_state_machine` / `rules` 状态迁移） |
| 菜单 | 工程变更单菜单节点（挂在物料 / BOM 域下） |
| 权限 | `engineering_change:*` 四个权限键 |
| 增量列（v1.6） | `v461__engineering_change_v16_fields.py`：ALTER 9 列（头表 `submitted_at / approved_at / approved_by`；明细 `operation_seq / substitute_group_code / old/new_fixed_qty / old/new_optional_flag`），存量只填 NULL 回填；`v200` **仅建表**，不得合并；两个 YAML 与 DDL 同步 |
| 增量列（v1.7） | `v462__engineering_change_baseline.py`：头表 ALTER `baseline_hash / baseline_at`（存量 NULL 兼容）；`engineering_change.yaml` 同步（明细 YAML 不变） |
| 增量列（v1.8） | `v463__engineering_change_auto_apply.py`：头表 ALTER `is_auto_apply`（`INTEGER DEFAULT 0`，存量 NULL 视为关闭；字段名受 LINT-6 约束，布尔列必须以 `is_` 开头）；`engineering_change.yaml` 同步；`verify` 只校验列存在，`rollback` 沿用 v462 口径（SQLite 保留列、**不改存量值**，不重建表删列）；DDL 以 `sync_schema --generate` 快照为准 |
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
| `change_type` 能力位 / 允许行类型（v1.7） | YAML `enum_values`（声明式） | 每个枚举值声明 `capabilities` / `allowed_line_types`；service 通过元数据注册表读取，不硬编码（§6.5） |
| where-used 多层 / 环路 / 截断（v1.7） | **service-only** | BFS + `visited` + `limit`，只读，不落表 |
| 生效日排期唯一性 e7（v1.7） | **service-only** | 与区间重叠分列 `EC_EFFECTIVE_DATE_CONFLICT` / `EC_LINE_OVERLAP` |
| 基线快照 / 漂移校验（v1.7） | **service-only** + 头表 2 列 | submit 写签名，approve / apply 重算比对 |
| `is_auto_apply` 标志与批量候选（v1.8） | YAML 字段 + **service-only** | 字段声明在 YAML；到期筛选 / 排序 / 幂等 / 失败隔离在 `apply_due()` |
| 影响预览扩展对象（v1.8） | **service-only** | 采购行 / 备件需求 / 库存三段只读反查，不落表、不改单据 |

### 9.2 v1.6 实施状态（2026-12-06）

| 条目 | 状态 | 说明 |
|---|---|---|
| 头表 3 字段 / 明细 6 字段、`v461` 迁移、submit / approve 时间戳、apply 固化 `new_*`、submit 确认文案 | 已实现 | 见 §9 增量列与 §9.1；单测覆盖「来源行改动后 apply 仍写创建时固化值」 |
| AC-G4-19 明细增删改 + in_review 修改回 draft | 已实现 | §7 新增 3 条明细 CRUD 端点（仅 draft / in_review）；in_review 修改直接 UPDATE 回 draft 并清 `submitted_at`；详情页提供「新增明细 / 编辑 / 删除」入口 |
| AC-G4-21 职责分离（创建人不得审批；apply 人 ≠ 审批人） | 已实现 | 默认开启，`ENGINEERING_CHANGE_ENFORCE_SOD=0` 可放宽；approve 创审同人报 `EC_SOD_APPROVER`，apply 与审批同人报 `EC_SOD_APPLIER` |
| §6.4-6 add / modify 的 `new_*` 完整性（`qty_per` / `fixed_qty` 二选一） | 已实现 | 创建、明细 CRUD、apply 前置统一 `EC_QTY_EXCLUSIVE` 校验 |
| AC-G4-15 同键有效期重叠拒绝 | 已实现 | apply 前按 `target_structure_id + component_item_id + substitute_group_code + operation_seq` 查存量有效行，区间重叠报 `EC_LINE_OVERLAP`（端点相等不算重叠，跳过 modify 自身待关旧行） |
| AC-G4-18 回溯生效（backdated 权限旁路） | 已实现 | `effective_date < today` 时 create / apply 需 `engineering_change:backdated`，否则 `EC_EFFECTIVE_DATE_INVALID`；审计 note 标记 `backdated` |
| P2-1 到期自动应用（v1.10） | 已实现 | `is_auto_apply` YAML 字段 + `v463`（`INTEGER DEFAULT 0`，rollback 保留列不改值）+ `set_auto_apply()` / `apply(today=)` / `apply_due()` / `create_service()` + `PUT /<id>/auto-apply` + 详情开关 / 列表逾期标记 + `scripts/engineering_change_apply_due.py`；后端 47 例、前端 11 例通过 |
| P2-2 影响预览扩展（v1.11） | 已实现 | `where_used` 新增 `impacts`（5 段注册表 + 每段独立 limit / truncated），反查未结采购行、active 作业定义备件需求、库存余额汇总；旧顶层键保留；前端按 `order` 渲染扩展段；契约测试校验状态过滤值存在于目标 YAML 枚举；后端 51 例、前端 15 例通过 |

### 9.3 v1.7 PLM 主线 P1 实施清单（P1-1 / P1-2 / P1-3 / P1-4 已实现；P1-5 延后）

| # | 条目 | 落点 | 验收 |
|---|---|---|---|
| P1-1 | 变更类型能力位元数据化 ✅ | YAML `enum_values` + service 元数据读取；create / add_line / update_line 统一按 `allowed_line_types` 校验，`change_type_capabilities()` 暴露能力位；registry 不可用时回落 `DEFAULT_CHANGE_TYPE_META` | AC-G4-22 |
| P1-2 | 生效日排期唯一性 ✅ | service-only（e7）：同匹配键已有行 `valid_from == effective_date` 时 apply 报 `EC_EFFECTIVE_DATE_CONFLICT`，先于区间重叠判定；API 映射 409 | AC-G4-23 |
| P1-3 | where-used 多层 + 截断 ✅ | service BFS：`depth` clamp 1–5（默认 1）、`limit` 默认 500；每行带 `depth`，visited 防环；超 `limit` 截断并返回 `truncated=true`（不报错）；API 读 `depth/limit` 查询参数，只读不写 | AC-G4-24 |
| P1-4 | 变更基线快照 ✅ | `v462__engineering_change_baseline.py`（头表 `baseline_hash / baseline_at`）+ YAML 两字段 + service：submit 固化、approve / apply 重算，漂移报 `EC_BASELINE_DRIFT`（409）；存量 NULL 跳过 | AC-G4-25 |
| P1-5 | 受影响对象抽象 | 延后 P2（当前无消费方，避免空字段与双语义） | — |

实施顺序：P1-1 → P1-2 → P1-4 → P1-3；P1-5 仅在出现 Item / 附件变更需求时再评估。

### 9.4 P2 细化方案（v1.8 初稿，v1.9 规范审视）

> 把 §10 的 P2 从一句话落成可实施、可验收的方案。原则不变：不新建调度框架、不引入重依赖、影响分析仍只读。

#### 9.4.1 头部产品对标（生效触发 + 影响面）

| 产品 | 生效日如何触发 | 影响分析覆盖 | 对本项目的结论 | 来源 |
|---|---|---|---|---|
| PTC Windchill | 变更通告上填 **planned effectivity**；通告批准后复制为对象上的 **actual effectivity**；通告有 Pending Implementation 状态，由变更管理员推进，**无定时器** | 生效对象含零件、文档、工艺计划（process plan / sequence / operation）与制造资源；影响面不限于 BOM | 「落有效期 + 读取按日期过滤」已足够；提前 apply 未来生效是安全的，定时任务只是消除手工步骤 | [About Effectivity](http://support.ptc.com/help/windchill/r13.0.0.0/en/Windchill_Help_Center/changemanagement/ChgMgmtEffectivityAbout.html)、[About Change Management](http://support.ptc.com/help/windchill/cloud/r12.0.2.0/en/Windchill_Help_Center/ChgMgmtAbout.html) |
| Oracle EBS | **AutoImplement Manager**（可选）：按配置频率运行，只处理「released to the autoimplement manager」的 ECO，把 `effective date <= 当前日期` 的 Scheduled 修订项自动实施 | ECO 受影响对象（affected objects）+ where-used | 定时批量有成熟先例，但必须 **opt-in**、按生效日顺序、幂等；单条失败不能阻塞其他单 | [Oracle Engineering User's Guide — Starting the AutoImplement Manager](https://docs.oracle.com/cd/E18727-01/doc.121/e13687/T269960T269963.htm) |
| SAP PLM / ERP | Change Master（变更号）+ `valid-from / valid-to`；变更号 **release** 后按有效期被消费方读取，**无定时器** | where-used / change monitor 覆盖 BOM、工艺、物料、文档；按用途释放 | 日期是数据属性，不是后台任务；调度器不应进入核心域 | [SAP BOM Validity Period](https://help.freedsap.com/ENHELPhtml/PPBDBOM/ValidityPeriod1.html)、[SAP PLM ECM 概述](https://www.learntosap.com/SAP-PLM-Product-Lifecycle-Management-Real-Scenario.html) |
| Siemens Teamcenter | 变更流程内做 **scheduling / execution / tracking**，实施动作由流程任务分派给人；生效日随修订 / 结构解析 | ECR/ECO 收集受影响 items（EBOM、图纸、需求、文档），where-used 跨对象 | 人工 / 流程驱动是主流；P1 状态机已等价覆盖，P2 只需补「到期未 apply」的批量入口 | [Teamcenter Change Management fact sheet](https://media.plm.automation.siemens.com/teamcenter/Teamcenter2008_Web_English/PublishFolder/collateral/EPM_ChangeMgt_FS.pdf)、[Change management 101](https://www.connectedmanufacturing.com/knowledge-topics/change-management-101) |

归纳：

1. **没有一家把「在生效日修改 BOM」当作必须的定时任务**：Windchill / SAP / Teamcenter 都是「有效期数据 + 读时过滤」，只有 Oracle 把批处理做成可选能力。
2. 定时批处理的正确语义是 **幂等 catch-up**（把 `effective_date <= today` 的到期单补齐），不是「每天只处理当天」。
3. 影响分析的价值在覆盖更多**真实反查键**的对象；四家都以「受影响对象清单 + 只读」呈现，不在预览阶段改单据。

#### 9.4.2 决策：P2 拆两件，先 P2-1 后 P2-2

| 编号 | 内容 | 优先级 | 理由 |
|---|---|---|---|
| P2-1 | 生效日批量应用：`is_auto_apply` 标志 + `apply_due()` + CLI + 外部计划任务 | 先做（已实现） | 直接消除「到期忘 apply」；改动小、可回滚；复用既有 apply 的事务 / 幂等 / 审计 |
| P2-2 | 影响预览扩展：未结采购行 / 作业定义备件需求 / 库存余额 | 次做 | 三类都有真实 `item_id` 反查键与现有索引；只读、风险低 |
| P1-5 | 受影响对象抽象（Item / 附件） | 继续延后 | 仍无消费方；避免空字段与双语义 |

不采纳：

- **进程内调度**（APScheduler / 自建 cron）：平台已有外部计划任务；进程内调度在多实例与重启下不可靠，且引入依赖。
- **「到生效日才写 BOM」**：apply 已写未来 `valid_from`，explode 按日期过滤；提前落库不会提前生效，反而避免生效日当天集中写入失败。
- **全部 `approved` 自动应用**：Oracle 也要求显式 released；高风险变更需人工确认，故用 `is_auto_apply` 逐单 opt-in。

#### 9.4.3 P2-1 设计：生效日批量应用（已实现）

**数据模型（v463）**

| 变更 | 内容 |
|---|---|
| 迁移 | `v463__engineering_change_auto_apply.py`：`engineering_changes` ALTER `is_auto_apply INTEGER DEFAULT 0`（LINT-6：布尔列必须 `is_` 前缀）；`verify` 只校验列存在；`rollback` 沿用 v462 口径（SQLite 保留列、不改存量值），不做重建表删列；DDL 以 `sync_schema --generate` 的快照为准 |
| YAML | `engineering_change.yaml` 增 `is_auto_apply`（boolean，默认 false，label「到期自动应用」）；`field_policies` 在 `applied / rejected / cancelled` 只读（draft / in_review / approved 可改，允许批准后 opt-in/out） |
| 权限 | 设置 / 取消该标志复用 YAML `transitions.apply.permission`（`engineering_change:apply`），**不新增权限码**；批量执行由 CLI 的系统身份完成，不走 HTTP 权限 |

**服务**

```
apply_due(*, as_of=None, actor='system:auto-apply', limit=200,
          allow_backdated=False, dry_run=False) -> dict
```

- 候选：`status='approved' AND is_auto_apply=1 AND effective_date <= as_of`，按 `effective_date ASC, id ASC` 排序，最多 `limit` 条；
- 逐单复用 `apply()`（独立事务、CAS、审计、基线 / 重叠 / SOD 校验）；**单条失败不影响后续**：
  - `EngineeringChangeError` → 记入 `failed[]`（`id / change_no / rule / message`），继续；
  - 其他异常 → `failed[]` + 日志堆栈，继续；
- `dry_run=True` 只返回 `would_apply[]`，不写库、不写审计；
- 汇总：`{as_of, scanned, applied[], skipped[], failed[], dry_run}`；`skipped` 含并发下已被其他执行者应用的条目（`already_applied`）；
- `set_auto_apply(change_id, enabled, actor)`：仅 `draft / in_review / approved` 可切换，写审计 `auto_apply_toggle`；终态只读由 YAML `field_policies` 兜底；
- `apply()` 增可选 `today: Optional[date]=None`（默认 `date.today()`）；`apply_due` 将 `as_of` 透传，保证“候选筛选”和“回溯判定”使用同一时间基准；
- 单点常量：`SYSTEM_ACTOR='system:auto-apply'`、`DEFAULT_DUE_LIMIT=200`、`EVENT_APPLY / EVENT_AUTO_APPLY_FAILED / EVENT_AUTO_APPLY_TOGGLE`；API / CLI 只引用，不重写字面量；
- `create_service()`：service 模块内用 `get_data_source('sqlite', database=get_meta_db_path())` 构造，API `init_service` 与 CLI 共用，CLI 不自行拼路径；
- **幂等**：重复执行只处理仍为 `approved` 的候选；`apply()` 对 `applied` 本身幂等返回；
- **并发**：两个调度实例同跑时，由 apply 的 `TransitionService` 条件更新保证每张单只成功一次，另一方按 `already_applied` 计入 `skipped`；
- **顺序**：同一目标结构多张到期单按 `effective_date` 顺序应用；前一张失败时后一张会因 `EC_CONFLICT_APPROVED` 一并失败（防止越序应用）；同日同键冲突按 e7 报 `EC_EFFECTIVE_DATE_CONFLICT`，转人工；
- **回溯**：`effective_date < 今天` 默认失败（`EC_EFFECTIVE_DATE_INVALID`），CLI 显式 `--allow-backdated` 才允许补跑，审计标 `backdated`；
- **审计**：成功写 `change_events`（`action=EVENT_APPLY`，`actor=SYSTEM_ACTOR`，note 含 `auto` / `backdated`）；失败写 `EVENT_AUTO_APPLY_FAILED`（note=错误码，fail-open 不阻断批次）。

**CLI 与调度**

- `scripts/engineering_change_apply_due.py`；
- 参数：`--as-of YYYY-MM-DD`（默认今天）、`--limit`（默认 200）、`--dry-run`、`--allow-backdated`、`--json`；
- 退出码：`0` 无事 / 全部成功；`1` 有失败（供计划任务告警）；`2` 参数错误；
- 调度：**外部计划任务**（Windows 任务计划程序，建议每日 00:10；或既有运维调度），**不在进程内建调度器**；单实例超时 / 重跑均安全。

**前端（最小）**

- 变更单表单增「到期自动应用」勾选（`draft / in_review / approved` 可改）；
- 列表增列 + 逾期标记：`status=approved && effective_date<=today` 显示「待应用 / 逾期」；
- 详情页只读展示标志；不新增「批量应用」按钮（避免绕过调度审计）。

#### 9.4.4 P2-2 设计：影响预览扩展（只读，已实现）

**新增三类反查（均以组件 `item_id` 为键）**

| 段落 | 查询口径 | 返回 |
|---|---|---|
| `purchase_order_lines` | `purchase_order_lines.item_id IN (组件)` + 行 `status='open'` + 头 `status NOT IN ('closed','cancelled')` | `order_id / order_no / line_id / line_no / item_id / qty / requested_date / status` |
| `work_definition_requirements` | `work_definition_item_requirements.item_id IN (组件)` + 头 `work_definitions.status='active'` | `definition_id / code / item_id / operation_seq / qty_per` |
| `inventory_balances` | `inventory_balances.item_id IN (组件)`，按 `item_id` 汇总 `SUM(qty_on_hand) / SUM(qty_reserved)`，仅返回在手或预留 > 0 的物料 | `item_id / qty_on_hand / qty_reserved` |

- 全部 tenant-scoped、只读；**不写采购、库存、作业定义任何表**；
- 每段独立 `limit`（默认沿用 500；`depth` 只作用于父项结构）；超限 `truncated=true` 不报错；
- 响应向后兼容：保留 P1 顶层 `parent_structures[] / work_orders[] / truncated`；新增 `impacts` 映射：

```
"impacts": {
  "parent_structures": {"key": "parent_structures", "label": "父项结构", "order": 1, "items": [...], "count": n, "truncated": false},
  "work_orders": {"key": "work_orders", "label": "在途工单", "order": 2, ...},
  "purchase_order_lines": {"key": "purchase_order_lines", "label": "未结采购行", "order": 3, ...},
  "work_definition_requirements": {"key": "work_definition_requirements", "label": "备件需求", "order": 4, ...},
  "inventory_balances": {"key": "inventory_balances", "label": "库存余额", "order": 5, ...}
}
```

- 段名 / 顺序 / 中文标签来自 service 的 `IMPACT_SOURCES` 单点注册表，前端按响应渲染，**不硬编码段名**；
- 索引：`purchase_order_lines(item_id)`、`work_definition_item_requirements(item_id)` 已存在；`inventory_balances` 现有 `(org_id, item_id, stock_status)`，若实测慢再补 `(item_id)`（迁移编号实施时分配，非必须）；
- 前端：影响预览改成分段折叠（父项结构 / 在途工单 / 未结采购 / 备件需求 / 库存），每段只读 + 截断提示；
- 不做：工单回冲、自动改采购、库存预留 / 冻结、跨段影响评分（属 P3）；
- **实施落点（v1.11）**：`engineering_change_service.py` 的 `IMPACT_SOURCES` / `IMPACT_OPEN_LINE_STATUS` / `IMPACT_EXCLUDED_ORDER_STATUSES` / `IMPACT_ACTIVE_DEFINITION_STATUS` + `_impact_payload()`；`where_used` 保留旧顶层键并新增 `impacts`；前端 `extraImpactSections` 按 `order` 渲染、段名 / 标签全部取响应；契约测试并入 `meta/tests/unit/test_engineering_change.py::TestMetadataContract`（状态过滤值必须存在于目标 YAML 枚举）。

#### 9.4.5 规范审视：单一事实源与元数据驱动

**审视结论**：P2 草案有 8 处会形成「第二份定义」，已按下表收敛；除此之外不做平台级声明面扩展。

| 事实 | 唯一真源 | 消费方 | P2 约束 |
|---|---|---|---|
| `is_auto_apply` 类型 / 默认 / 标签 / 只读状态 | `engineering_change.yaml` | `sync_schema` → DB；`SELECT *` 详情 / 列表；前端表单 | 禁止在 service / migration / spec 另写字段口径；migration 只桥接存量库 |
| 状态枚举与迁移 | YAML `states` / `transitions` | `TransitionService`、API 权限、service 常量 | 契约测试：`STATUSES` == YAML 枚举；`apply` 迁移的 `from` == `[STATUS_APPROVED]` |
| 标志权限 | YAML `transitions.apply.permission` | API 装饰器 | 复用 `engineering_change:apply`，不新增权限码 |
| 影响段 key / 顺序 / 中文名 | service `IMPACT_SOURCES` 单点注册表 | `where_used` 响应 `impacts`；前端按响应渲染 | 每段返回 `key / label / order`；前端不硬编码段名 |
| 影响段状态过滤值 | 目标对象 YAML 枚举 | 契约测试 | `IMPACT_SOURCES` 中的值必须存在于 `purchase_order_line.status`、`work_definition.status`、`work_order.status`，否则测试失败 |
| 数据源与库路径 | `get_data_source` + `get_meta_db_path` 封装的 `create_service()` | API、CLI | CLI 不得自行拼路径或另建连接 |
| 「今天」 | `apply_due(as_of)` 单一入参 → `apply(today=)` | 候选筛选、回溯校验 | 禁止两处各自调用 `date.today()` |
| 默认 limit / 系统 actor / 审计 action | service 常量 | API、CLI、审计 | 不允许字面量散落 |

**元数据驱动的边界（明确不做）**：

- **不新增 `impact_sources:` 顶层键**：`declaration_schema._BO_KEYS` 是白名单，未知顶层键会告警 / 阻断；为 P2 扩大平台声明面不划算。影响源采用「代码注册表 + 目标 YAML 枚举契约测试」，SQL 仍留在代码中（可测、可审）。
- **不从 YAML 动态拼 SQL**：标识符（表 / 列）只来自代码注册表，YAML 仅用于状态值语义校验，避免注入面与不可测生成逻辑。
- **不把 `is_auto_apply` 做成服务私有配置**：它必须出现在 BO schema，否则详情、列表、前端、迁移会各写一份。
- **不新增权限码**：切换标志复用 apply 权限；CLI 以系统身份运行，不走 HTTP 鉴权。

**据此修正的实现细节**：

1. `v463` rollback 采用 v462 口径（SQLite 保留列、值归零），不重建表删列；`verify` 只校验列存在。
2. `apply()` 增 `today` 参数，`apply_due` 透传 `as_of`，消除两个时间基准。
3. 抽出 `create_service()`，API 与 CLI 共用，禁止 CLI 硬编码 DB 路径。
4. 契约测试放 `meta/tests/service/test_engineering_change_contract.py`，行为测试留在 `test_engineering_change.py`。
5. 验收命令：`python -m meta.tools.sync_schema --diff` 仅出现 `is_auto_apply` 一列；`python -m meta.tools.sync_schema --check --against snapshot` 必须 0 差异。

#### 9.4.6 实施顺序与测试点

1. **元数据先行**：改 `engineering_change.yaml` → `sync_schema --diff` 确认仅新增 `is_auto_apply` → `sync_schema --generate` 更新 `generated_schema.sql` → 写 `v463` 迁移；
2. P2-1：service 常量 / `create_service()` / `set_auto_apply()` / `apply(today=)` / `apply_due()` → 专用 API → 前端勾选与逾期标记 → CLI；
3. P2-2：`IMPACT_SOURCES` 注册表 → `where_used` 三段查询与 `impacts` 契约 → 前端按响应分段；
4. 测试（唯一入口 `python d:\filework\test.py --file ...`）：
   - **契约**：`is_auto_apply` 在 YAML 且快照 0 漂移；`STATUSES` / `apply.from` 与 YAML 一致；影响段注册表 key 与 target object / status 枚举一致；
   - `apply_due`：候选筛选 / 排序 / dry-run / 单条失败隔离 / 重复执行幂等 / 并发 CAS / 回溯拒绝与放行 / 审计 actor；
   - where-used：三类对象命中与不命中 / 状态过滤 / tenant 隔离 / 截断 / 旧顶层键不变 / `label+order` 完整；
5. 回归：`test_engineering_change.py`、`test_state_field_metamodel.py`、generated_schema 结构比对。

## 10. 分期

| 阶段 | 内容 | 出口 |
|---|---|---|
| **P1（本期）** | 差异预览 + 变更单（draft/in_review/approved/applied）+ apply + 专用 API + 最小前端 | G4 从「无消费方」变为「有可审计的工程变更链路」 |
| P2 | P2-1 生效日批量应用（`is_auto_apply` opt-in + `apply_due()` + CLI，不建进程内调度，**已实现**）；P2-2 影响预览扩展（未结采购行 / 作业定义备件需求 / 库存余额，仍只读，**已实现**） | 到期变更无需人工逐单 apply；影响面覆盖 BOM 之外的三类真实消费方 |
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
| AC-G4-22 | 能力位元数据化：`change_type` 的 `allowed_line_types / capabilities` 从 YAML 读取；默认值与 §6.5 一致；修改 YAML 即可调整行为而不改代码 |
| AC-G4-23 | 同键已排期行同日生效：`apply` 报 `EC_EFFECTIVE_DATE_CONFLICT`；相邻日期通过；与区间重叠错误码分列 |
| AC-G4-24 | where-used 支持 `depth=2` 多层反查、循环结构不无限递归、超 `limit` 返回 `truncated=true` 且不报错 |
| AC-G4-25 | 审批期目标结构行被改动后 `apply` 报 `EC_BASELINE_DRIFT`；未改动通过；`baseline_hash=NULL` 的存量单可正常 apply |
| AC-G4-26 | `apply_due` 只选 `approved + is_auto_apply=1 + effective_date<=as_of`，按 `effective_date, id` 升序；`dry_run=true` 不产生结构 / 审计写入 |
| AC-G4-27 | `apply_due` 可重复执行：已应用单不二次写行；两个实例并发执行同一批，每张单最多成功一次，另一实例记 `skipped(already_applied)` |
| AC-G4-28 | 单条失败不中止批次；汇总含 `failed[]` 与错误码；有失败时 CLI 退出码 1，全部成功 / 无事时 0 |
| AC-G4-29 | 自动应用审计 `actor=system:auto-apply` 且 note 含 `auto`；`effective_date < 今天` 未带 `--allow-backdated` 时失败而非静默应用，带了则审计含 `backdated` |
| AC-G4-30 | where-used 扩展三段均只读、tenant 隔离、各自 `truncated`；P1 顶层键保持兼容；任何预览调用不改变采购 / 库存 / 作业定义数据 |
| AC-G4-31 | 元数据契约：`is_auto_apply` 仅由 YAML 声明且 `sync_schema --check --against snapshot` 0 差异；`STATUSES` 与 YAML 枚举一致、`apply` 迁移 `from` 为 `approved`；`IMPACT_SOURCES` 的 key / 状态值均能通过目标对象 YAML 校验 |

## 12. 风险与回滚

| 风险 | 处理 |
|---|---|
| 变更直接改主数据，误操作影响新工单 | `approve` 与 `apply` 双权限分离；审计留痕；`effective_date` 不早于今天 |
| 两张变更单并发改同一生产结构 | apply 前置校验「同一目标结构仅一张 approved 未应用」+ 事务 |
| `valid_to` 边界误判 | 沿用 explode `_covers` 的「含端点」语义；关旧日 = 生效日前一天 |
| 结构 `revision` 漂移 | 创建时记录、apply 时比对，不一致拒绝 |
| 审批后来源行被改 | 明细固化 `new_*` 值，`apply` 不读源行；来源行删除则 `apply` 拒绝（§6.4 前置 3） |
| 回溯生效改写历史 | `effective_date` 在 create / apply 双重校验；补录需 backdated 权限并在审计打标 |
| 批量自动应用扩大误操作面 | `is_auto_apply` 逐单 opt-in；支持 `--dry-run`；单条失败隔离；系统身份审计；回溯需显式 `--allow-backdated` |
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
| 14.2.1 | 无 Item Revision 独立表 | 不做（维持；v1.7 二次对标复核） | 二次对标 11 款产品：Windchill / Agile / Teamcenter / ENOVIA / Aras / Arena / Fusion 采用修订对象，前提是多修订并存 / 多组织 / 修订级文档；SAP / D365 / Odoo / NetSuite 用字段或 BOM 版本 + 有效期。本项目单组织、日期驱动、无修订级文档，建表成本主要在**多级 BOM 的修订引用解析**，当前收益为零。语义校正见 §6.7（`item_structure.revision` = 结构版本）。触发再评估：① 同物料多修订并存；② 多组织修订集不同；③ 修订级文档 / 审批快照；④ CMII 合规。升级路径：新增 `item_revision` + `item_structure.revision_id` 可空外键，保留行有效期，不迁移历史 |
| 14.2.2 | 无生命周期四阶段 | P2 | 需 `lifecycle_phase` + 阶段推进规则 + 父子约束；本期以 `change_type=obsolete` 近似停用 |
| 14.2.3 | 受影响对象仅 BOM 行 | 本期不做抽象 | `engineering_change_line` 即受影响对象；Item 属性 / AML / 附件变更不在本期 |
| 14.2.4 | Change Type 只是枚举 | 本期枚举 + 元数据能力位（v1.7） | 能力位 / 允许行类型下沉 YAML `enum_values`，服务读元数据注册表；不建配置表，新增类型只改 YAML |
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
| 2026-12-06 | v1.7 | PLM 主线 P1 细化：① §6.5 能力位改为 YAML 元数据声明（`capabilities / allowed_line_types`），不再硬编码；② §6.6 增 e7 生效日排期唯一性（`EC_EFFECTIVE_DATE_CONFLICT`），§6.4 前置补第 7 条；③ §6.7 明确 `item_structure.revision` = 结构版本；④ §6.8 / §7 补 where-used `depth(1–5) / limit / truncated`；⑤ §9 增 `v462` baseline 两列、§9.1 补规则承载、§9.3 新增 P1 实施清单；⑥ §11 增 AC-G4-22~25；⑦ §14.2.1 依据 11 款产品二次对标复核「不建独立 Item Revision」，补触发条件与升级路径；⑧ §14.2.4 同步元数据化 |
| 2026-12-06 | v1.8 | P2 细化 + 头部产品对标（Windchill / Oracle EBS / SAP / Teamcenter）：① 新增 §9.4，裁决 P2 拆 P2-1（`auto_apply` opt-in + `apply_due()` + CLI + 外部计划任务，不建进程内调度）与 P2-2（影响预览扩展未结采购行 / 作业定义备件需求 / 库存余额）；② 明确幂等 catch-up、按生效日顺序、失败隔离、回溯双开关、系统审计；③ §9 增 `v463` 迁移、§9.1 补承载、§10 更新 P2 行；④ §11 增 AC-G4-26~30、§12 增批量风险；⑤ 影响预览新契约 `impacts` 保持 P1 顶层键兼容 |
| 2026-12-06 | v1.9 | SSOT / 元数据模型驱动审视：① §9.4.5 新增「事实 → 唯一真源 → 消费方」映射，收敛 8 处重复定义（字段口径 / 状态枚举 / 权限码 / 影响段注册表与状态值 / 数据源 / 时间基准 / 常量）；② 明确不新增 `impact_sources` 顶层键、不从 YAML 拼 SQL、不加权限码；③ 修正 v463 rollback 与 v462 口径一致（保留列）；④ `apply()` 增 `today`、新增 `create_service()`、`set_auto_apply()`；⑤ §11 增 AC-G4-31 元数据契约；⑥ §9.4.6 实施顺序改为「元数据先行 → 服务 → API / CLI → 影响面」 |
| 2026-12-06 | v1.10 | P2-1 实施回填：① 字段定名 `is_auto_apply`（LINT-6 布尔列 `is_` 前缀），`v463` DDL 为 `INTEGER DEFAULT 0`，`rollback` 保留列不改存量值；② 落地 `engineering_change.yaml` 字段 + `field_policies`、`set_auto_apply()` / `apply(today=)` / `apply_due()` / `create_service()`、`PUT /engineering-changes/<id>/auto-apply`、`scripts/engineering_change_apply_due.py`、详情开关与列表逾期标记；③ §8 / §9.1 / §9.2 / §9.4.3 / §9.4.5 / §10 / AC-G4-26/31 同步实现口径；④ 验证：后端 47 例、前端 11 例通过，`sync_schema --check --against snapshot` 0 差异 |
| 2026-12-06 | v1.11 | P2-2 实施回填：① `where_used` 新增 `impacts` 映射（`IMPACT_SOURCES` 5 段注册表，含 `key / label / order / items / count / truncated`），新增未结采购行、active 作业定义备件需求、库存余额三类只读反查，每段独立 `limit`；② 旧顶层 `parent_structures[] / work_orders[] / truncated` 保持兼容；③ 前端按 `order` 渲染扩展段，段名 / 标签取响应；④ 契约测试并入 `TestMetadataContract`，校验状态过滤值存在于 `purchase_order_line / purchase_order / work_definition / engineering_change` YAML；⑤ 验证：后端 51 例、前端 15 例通过 |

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

