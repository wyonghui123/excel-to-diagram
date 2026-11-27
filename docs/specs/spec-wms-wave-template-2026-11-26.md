# WMS 波次模板（wave_template）细化规格

> 依据：`spec-wms-work-execution-impl-2026-11-23.md` §2.5 / §9 分期、任务册 `tasks-wms-work-execution-2026-11-25.md` A6/A11、`spec-wms-work-execution-d1-d6-2026-11-26.md` P3-5。
> 状态：**已落地（2026-11-27）**。`wave_templates` 表、`wave` 快照列与 `WaveTemplateService` 已实现；本册作为口径依据保留。
> 铁律沿用：不手改 `generated_schema.sql` / `.schema_version.json`；DDL 只走 `sync_schema --generate`；测试唯一入口 `python d:\filework\test.py`。

---

## 0. 结论摘要（TL;DR）

1. `wave_template` 是**独立对象**，**不复用 `task_template`**（两者语义、生命周期、字段完全不同，见 §7）。
2. 模板分**两段用途**：选单段（生成 `wave_line`，用一次）与执行段（`allocate` 用）。执行段参数在 `wave` 创建时**快照**到 `wave` 自身字段，发布后只读；`wave_template_id` 仅作来源溯源（弱引用）。
3. **保质期窗口**（`min_remaining_shelf_life_days`）落在 `wave_template`，是 P3-5 关联项；P2 落地字段，P3 启用（依赖 p7 效期主数据）。
4. P1 的 A6「`wave` 零 `wave_template_id` 残留」**不变**：P2 建对象时才回填该弱引用，且不再是悬空引用。
5. 本阶段无 DDL 约束，`wave_template` 表、`wave` 快照列均**留待 P2**，不现在建。

---

## 1. 背景与边界

### 1.1 现状（P1 已交付）

- `wave`（`meta/schemas/wave.yaml`）现有：`wave_no / status / strategy_sequence_id / planned_start_at / released_at / closed_at / org_id / remark`，**无 `wave_template_id`**（A6 零残留，已核查 `meta/` 0 处、`docs/` 仅 P2 说明）。
- `wave_line`（`meta/schemas/wave_line.yaml`）现有：`wave_id / line_no / demand_object_type / demand_object_id / demand_line_id / item_id / qty_requested`。
- `WaveAllocationService.allocate_wave`（`meta/services/wave_allocation_service.py`）现从 payload 取 `policy ∈ {fefo, fifo, lifo}`（默认 `fefo`），**不读 `wave.strategy_sequence_id`**；`to_location_id` 缺省派生暂存位。

### 1.2 边界

| 项 | 口径 |
|---|---|
| 归期 | P2（任务册 A6「波次模板归 P2；届时独立 `wave_template` 对象」） |
| 对象独立性 | 新建 `wave_template`，**不复用 `task_template`** |
| 归属维度 | `org_id`（与 `wave.org_id` 一致）；**不放 `warehouse_id`**——作业层按 org 维度启用（M6 控制参数维度 = `org_id`），仓由库位父链派生 |
| 策略表 | **不建**策略表 / 规则引擎；分配算法内建 `fefo/fifo/lifo` + `prefer_full_hu/clear_location`（研究 §2.3 结论） |
| 与 `strategy_sequence_id` 分工 | `wave.strategy_sequence_id`（弱引用主数据册，P1 未建）= **去哪找**（存储类型/库位搜索序列）；`wave_template.allocation_mode` = **先取哪个批次**（排序）。二者互补，不合并 |

---

## 2. 对象定义 `wave_template`（P2）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 技术主键 |
| `code` | string(40) | 是 | 模板编码，唯一 |
| `name` | string(120) | 是 | 模板名称 |
| `org_id` | integer | 是 | 组织域（模板归属，同 `wave.org_id` 口径） |
| `status` | string(20) | 是 | 模板生命周期 `draft / active / inactive`（非波次状态） |
| `selection_rule_json` | json | 否 | 选单条件：`planning_horizon_hours` / `max_lines` + 过滤维度（`demand_object_type` / `route` / `carrier` / `priority` / `item_id`）。**仅选单段用**，物化 `wave_line` 后不再读 |
| `allocation_mode` | string(20) | 是 | 分配**排序**（= Fusion Allocation Method / B1 `policy`）`fefo / fifo / lifo`，默认 `fefo`；LEFO/数量/库位排序留 P3 |
| `prefer_full_hu` | bool | 是 | 整托优先，默认 `false` |
| `clear_location` | bool | 是 | 清空库位优先，默认 `false` |
| `min_remaining_shelf_life_days` | integer | 否 | 波次级最小剩余保质期（天）；`0/空` = 不限制。**P3 启用**（§4） |
| `task_split_rule_json` | json | 否 | 切任务规则：`pick_mode ∈ {discrete, batch, cluster, zone}` + `max_lines / max_qty / max_weight / max_volume`（Break By）+ 可选 `destination_zone / create_held`。决定 `wave_line → task` 分组粒度 |
| `remark` | string(255) | 否 | 备注 |
| `created_at / updated_at` | datetime | 是/否 | 审计 |

**索引**：`uq_wave_templates_code (code)` 唯一；`idx_wave_templates_org_status (org_id, status)`。

**权限**（沿用 A9/M5 口径，单段式 `{bo}:{action}`）：`wave_template:read / create / update / delete / activate`；`import_export.auto_crud: false`（配置对象，禁业务用户直改，同 `task_kind_profile`）。

**枚举**：`wave_template_status` = `draft / active / inactive`。

---

## 3. `wave` ↔ `wave_template` 关系（模板 → 实例快照）

### 3.1 关系基数

`wave_template 1 ── n wave`（一个模板生成多个波次实例），弱引用（`wave.wave_template_id`，非外键级联）。

### 3.2 快照原则（发布后只读的核心）

模板参数分两段落地到 `wave`，**均在波次创建时物化**，此后模板编辑不影响已创建波次：

| 模板字段 | 落地到 `wave` 的方式 |
|---|---|
| `selection_rule_json` | **一次性**：生成 `wave_line` 时消费，不落 `wave` 字段（`wave_line` 已物化来源行） |
| `allocation_mode` | **快照**：`wave.allocation_mode`（新增，P2） |
| `prefer_full_hu` / `clear_location` | **快照**：`wave.prefer_full_hu` / `wave.clear_location`（新增，P2） |
| `min_remaining_shelf_life_days` | **快照**：`wave.min_remaining_shelf_life_days`（新增，P2，P3 启用） |
| `task_split_rule_json` | **快照**：`wave.task_split_rule_json`（新增，P2） |
| —（来源溯源） | `wave.wave_template_id`（新增，P2，弱引用） |

### 3.3 P2 对 `wave` 的增量（A6/A11 的后续）

- P2 建 `wave_template` 对象时，`wave` **新增** `wave_template_id` + 上述 5 个快照列（`allocation_mode / prefer_full_hu / clear_location / min_remaining_shelf_life_days / task_split_rule_json`）。
- 这些快照列**发布后只读**（同 `wave_line.qty_requested` 拆分决策、`warehouse_task` 快照口径 W-06）。
- **P1 不受影响**：A6「P1 `wave` 零 `wave_template_id` 残留」持续成立，直到 P2 建对象时才回填弱引用（届时不再是悬空 value_help）。

### 3.4 与 `strategy_sequence_id` 的关系（澄清）

- `wave.strategy_sequence_id` 已存在，语义 = 分配策略序列（弱引用主数据册对象，P1 未建，未建时按 FIFO/FEFO 兜底）。
- `wave_template` **不承载** `strategy_sequence_id`（那是搜索序列，属主数据册）；模板只承载排序算法 `allocation_mode`。
- 二者在 `allocate` 时的协作：`strategy_sequence_id` 决定候选库位范围 → `allocation_mode` 决定范围内批次排序 → `prefer_full_hu/clear_location/min_remaining_shelf_life_days` 决定过滤与优先。

---

## 4. 保质期窗口（P3-5 关联）

### 4.1 定位

D1-D6 spec P3-5 已登记「波次保质期窗口（随 `wave_template`）」。本规格确认其落点与口径：

- **字段**：`wave_template.min_remaining_shelf_life_days`（波次级最小剩余保质期，天），`>= 0`，`0/空` = 不限制。
- **语义**：分配时排除 `batch.expiry_date < date(now) + N days` 的批次（`expiry_date` 为 NULL 视为不满足），满足「客户最低剩余期」的 FEFO 诉求（研究 §2.3「剩余保质期」排序键）。
- **与物料级效期的分工**：`items.min_remaining_shelf_life_days`（p7-shelf-life-expiry-model）是**物料级出库校验**；本字段是**波次级分配过滤窗口**，可覆盖/独立于物料级。冲突时取更严（`max(波次窗口, 物料窗口)`）。

### 4.2 启用位次

| 期 | 动作 |
|---|---|
| P2 | `wave_template` 落 `min_remaining_shelf_life_days` 字段 + 快照到 `wave`（结构就绪） |
| P3 | 分配服务在 `_candidate_balances` 增加该窗口过滤（依赖 p7 效期主数据：`items.shelf_life_days` / `batch.expiry_date` 推导） |

**P3 前**该字段恒为空/0，分配行为与现状一致（无窗口过滤）。

---

## 5. 分配排序与任务拆分（对齐 Fusion 四段）

Oracle Fusion 官方「四段」= Wave Search Template → Allocation Mode（UOM 序列）→ Task Creation Template → Allocation Method（排序），详见 [research-wave-template-vendors-2026-11-26.md](file:///d:/filework/excel-to-diagram/docs/specs/research-wave-template-vendors-2026-11-26.md)。我们按 B1 现状映射（选单段物化为 `wave_line`，`wave` 不存 UOM 序列）：

| Fusion 段 | 本规格落点 | 取值 |
|---|---|---|
| Allocation Method（排序） | `allocation_mode`（= B1 `policy`） | `fefo / fifo / lifo`（LEFO/数量/库位留 P3） |
| Allocation Mode（UOM 序列 + 区域） | B1 固定 `items.base_uom`（单值序列）；区域过滤由 `strategy_sequence_id` 承担 | P2 单值，P3 多级可选 |
| Task Creation Template（切任务 + 拆分阈值） | `task_split_rule_json` | `pick_mode + max_lines/max_qty/max_weight/max_volume + destination_zone/create_held`（可选） |
| Wave Search Template（选单） | `selection_rule_json` | §2 字段（`planning_horizon_hours/max_lines` + 过滤维度），物化后不再读 |

**校验（模板级，P2 实现时）**：`allocation_mode` 命中 `POLICIES = ('fefo','fifo','lifo')`（与 `wave_allocation_service.POLICIES` 一致）；`task_split_rule_json.pick_mode` 命中白名单；分配 UOM 与任务类型 UOM 匹配（`uom_id = items.base_uom` 已由 B1 固定，P2 只需断言 `wave_line.item_id` 的 `base_uom` 与模板声明一致，无换算）。

---

## 6. 发布后只读口径

| 对象 | 只读范围 | 依据 |
|---|---|---|
| `wave_template` | `status=active` 后字段只读；变更走「复制新模板 + 停用旧模板」 | 配置对象治理（同 `task_kind_profile`） |
| `wave` 快照列 | 创建时写入，`release` 后只读；模板后续编辑不回溯 | W-06 / `qty_requested` 同口径 |
| `wave_line` | `qty_requested` 发布后只读（已 P1 落地） | §2.5 |

**约束**：`wave` 创建后可换模板前必须先取消（`draft`），`released` 后禁改 `wave_template_id` 与快照列。

---

## 7. 与 `task_template` 的边界（不复用）

| 维度 | `task_template`（已有） | `wave_template`（P2 新建） |
|---|---|---|
| 语义 | 工作流**节点模板**（审批/自动化任务的步骤定义） | 波次**选单/分配/切任务**配置 |
| 字段 | `workflow_id / node_id / step_number / executor_* / timeout_seconds` | `selection_rule_json / allocation_mode / task_split_rule_json / 保质期窗口` |
| 生命周期 | 随工作流版本 | `draft/active/inactive` 配置态 |
| 复用 | — | **不复用**（字段零交集，强扭会导致 `wave` 语义污染与悬空 executor 字段） |

---

## 8. 迁移位次与验收（P2）

### 8.1 位次

1. P2 启动前：按本 spec 细化 `wave_template` + `wave` 增量字段的 DDL 草案，走 `sync_schema --generate`（非手改）。
2. 新建 `meta/schemas/wave_template.yaml`；`wave.yaml` 增量 6 列（`wave_template_id` + 5 快照）。
3. 分配服务改读 `wave.allocation_mode` 等快照（缺省回退 `fefo`，兼容无模板波次）。

### 8.2 验收（P2 落地时，本阶段不跑）

- `wave_template` 表结构 + 唯一键 + 枚举 `wave_template_status` 齐全。
- `wave` 增量快照列 `release` 后只读；换模板需 `draft`。
- 模板编辑不回溯源已发布波次（快照隔离单测）。
- `allocation_mode ∈ POLICIES` 校验；`prefer_full_hu/clear_location` 参与候选排序。
- P3：`min_remaining_shelf_life_days` 过滤生效；`expiry_date NULL` 视为不满足。
- `Grep wave_template`（`meta/`）仅本对象声明引用，无悬空 value_help；schema_lint 0 违规。

---

## 9. 实现方案（P2 落地蓝图）

> 本节三步已按蓝图落地。`wave_templates` 属新建表，随 `sync_schema --generate` 快照建表（无独立迁移）；`wave` 快照列与 `WaveTemplateService` 同步实现。

### 9.1 迁移位次（当前 max `v381`，`wave_template` 自 `v382` 起）

| 迁移 | 内容 | 依赖 |
|---|---|---|
| `v382__wave_template.py` | 建 `wave_templates` 表 + 枚举 `wave_template_status`（`draft/active/inactive`）+ 唯一索引 `uq_wave_templates_code` + `idx_wave_templates_org_status` | 无 |
| `v383__wave_template_snapshot.py` | `waves` 增 6 列：`wave_template_id`（弱引用）+ `allocation_mode` + `prefer_full_hu` + `clear_location` + `min_remaining_shelf_life_days` + `task_split_rule_json` | v382 |

**顺序**：先建模板表（v382）再回填 `wave` 快照列（v383）；`wave_template_id` 建外键前不设 `value_help` 目标（避免悬空），仅 `type: integer` 弱引用 + 注释。

### 9.2 DDL 草案

**`meta/schemas/wave_template.yaml` 字段骨架**（新建，P2）：

```yaml
id: wave_template
table_name: wave_templates
display_name_field: code
aspects: [audit_aspect]
# 配置对象：import_export.auto_crud: false（同 task_kind_profile，禁业务用户直改）
fields:
  - { id: code, type: string, max_length: 40, required: true, unique: true }          # 模板编码
  - { id: name, type: string, max_length: 120, required: true }                       # 名称
  - { id: org_id, type: integer, required: true }                                     # 组织域
  - { id: status, type: string, default: draft, value_help: wave_template_status }    # draft/active/inactive
  - { id: selection_rule_json, type: json, nullable: true }                           # 选单（见 §2）
  - { id: allocation_mode, type: string, default: fefo }                              # 排序 fefo/fifo/lifo
  - { id: prefer_full_hu, type: boolean, default: false }
  - { id: clear_location, type: boolean, default: false }
  - { id: min_remaining_shelf_life_days, type: integer, nullable: true }              # 保质期窗口（P3 启用）
  - { id: task_split_rule_json, type: json, nullable: true }                          # 切任务（见 §2）
  - { id: remark, type: string, max_length: 255, nullable: true }
```

**`wave.yaml` 增量列**（P2，v383）：

| 列 | 类型 | 说明 |
|---|---|---|
| `wave_template_id` | integer nullable | 来源溯源弱引用；`draft` 可换，`released` 后只读 |
| `allocation_mode` | string(20) default `fefo` | 排序快照（缺省回退 fefo 兼容无模板波次） |
| `prefer_full_hu` | boolean default false | 快照 |
| `clear_location` | boolean default false | 快照 |
| `min_remaining_shelf_life_days` | integer nullable | 快照（P3 启用） |
| `task_split_rule_json` | json nullable | 快照 |

### 9.3 服务改动

**新增 `WaveTemplateService`**（`meta/services/wave_template_service.py`，P2）：

```python
class WaveTemplateService:
    def create_wave_from_template(self, template_id, org_id, actor=None) -> Dict:
        # 1) 读模板，校验 status == 'active'
        # 2) 按 selection_rule_json 选需求行（demand_object_type 白名单
        #    + route/carrier/priority/item 过滤 → 未分配量 > 0 的需求行）
        # 3) 建 wave：快照 allocation_mode/prefer_full_hu/clear_location/
        #    min_remaining_shelf_life_days/task_split_rule_json + wave_template_id
        # 4) 建 wave_line：demand_object_type/id/line + item_id + qty_requested（≤ 未分配量）
        # 5) 同一事务提交；返回 wave_id + 生成行数
```

**改 `WaveAllocationService.allocate_wave`**（P2，仅 1 处读值改动）：

```python
# 现：policy = str(data.get('policy') or DEFAULT_POLICY)   # payload 驱动
# 改：快照是唯一权威，移除 payload.policy 覆盖（见 §11 单一事实审视）
wave = self._load_wave(wave_id)
policy = str(wave.get('allocation_mode') or DEFAULT_POLICY)  # 缺省回退 fefo（兼容无模板）
# P2 附加：prefer_full_hu / clear_location 传入 _candidate_balances / _order_clause
# P3 附加：min_remaining_shelf_life_days 在 _candidate_balances 过滤
#   WHERE bt.expiry_date >= date(now, '+' || N || ' days')（expiry NULL 视为不满足）
```

### 9.4 验收用例（P2 落地时，本阶段不跑）

| 用例 | 断言 |
|---|---|
| 模板→波次快照隔离 | `active` 模板被编辑后，已 `released` 波次的快照列不变 |
| 分配读快照 | 无 `payload.policy` 时按 `wave.allocation_mode` 排序；显式 `policy` 覆盖快照 |
| 换模板门控 | `draft` 可换 `wave_template_id`；`released` 后换/改快照被拒 |
| 枚举校验 | `allocation_mode` 非 `fefo/fifo/lifo` 拒；`pick_mode` 非白名单拒 |
| 快照只读 | 新建波次默认 `fefo`（无模板时），不因模板缺省值而空 |
| P3 保质期窗口 | `min_remaining_shelf_life_days=N` 时排除 `expiry_date < now+N` 的批次，`expiry NULL` 视为不满足 |

### 9.5 不建/不写（P2 范围收敛）

LEFO/数量/库位排序枚举、UOM 多级序列、自动/规则释放条件、`warehouse_id` 维度——均 **P3 候选**，P2 不落地（见研究文档 §5）。

---

## 10. 本阶段产出清单

- [x] 本 spec（仅文档）：对象字段 / 模板→实例快照 / 保质期窗口 / 四段式分配与切任务 / 只读口径 / 与 `task_template` 边界 / 迁移位次 / 实现方案。
- [x] 头部产品研究：[research-wave-template-vendors-2026-11-26.md](file:///d:/filework/excel-to-diagram/docs/specs/research-wave-template-vendors-2026-11-26.md)。
- [x] 任务册 §14.10 / A6 登记本 spec 已产出。
- **不建表、不写码、不 commit 代码**（本阶段，实现方案仅作 P2 蓝本）。

---

## 11. 单一事实审视

> 按 impl spec §6「快照与派生必须显式声明」+ §12.2「事实所有者矩阵」口径，审 `wave_template` 引入后的双权威风险。结论先行：**快照模式合规，但 `payload.policy` 覆盖是第二权威，须废弃**。

### 11.1 核心裁定：快照模式合规

`wave` 增量 6 列是「创建时选择快照」，复用两个既有先例：W-06（`warehouse_task.qty/batch_id/stock_status`）与 §14 复核 #4（`wave_line.item_id` 拆分快照）。合规三条件：

1. 显式声明为快照（本 spec §3.2 / §6 已声明）；
2. `release` 后只读，不反查模板、不参与对账；
3. 唯一权威 = `wave_template`（`status=active`）；`wave` 快照列是**副本**，模板编辑不回溯。

**结论**：不构成第二事实。

### 11.2 逐字段权威裁定表

| 信息 | 唯一权威 | 副本/派生 | 双轨风险 | 裁定 |
|---|---|---|---|---|
| 排序算法 | `wave.allocation_mode`（快照，NOT NULL default fefo） | `wave_template.allocation_mode` 为配置源 | ⚠️ `payload.policy` 覆盖 = 第二权威 | **废弃 payload.policy**，快照唯一权威 |
| 分配策略 | 分工：`strategy_sequence_id`=去哪找（搜索序列）；`allocation_mode`=先取哪个（排序） | 无 | ⚠️ 两字段易被当双轨 | 互补不合并，§3.4 已声明 |
| 保质期窗口 | `wave_template.min_remaining_shelf_life_days`（配置）→ `wave` 快照 | `items.min_remaining_shelf_life_days`（物料级，作用域不同） | ⚠️ 三源同语义 | 波次级=分配过滤，物料级=出库校验；冲突取更严，不互为权威 |
| 选单 | `wave_line`（物化结果） | `selection_rule_json` 消费一次不落 wave | 无 | 合规 |
| 切任务规则 | `wave.task_split_rule_json`（快照） | 实际 task 是规则产物 | 无 | 规则≠结果，合规 |
| 整托/清位 | `wave.prefer_full_hu / clear_location`（快照） | 无 | 无 | 合规 |
| 模板/波次状态 | 各自对象 `status`（不同枚举、不同生命周期） | 无 | 无 | 语义不同，不冲突 |

### 11.3 需回写主规格的 SOT 声明（3 条，P2 落地时补）

| # | 声明 |
|---|---|
| SOT-新增 | 波次模板执行参数唯一权威 = `wave_template`（active）；`wave` 快照列 = 创建时选择快照，发布后只读、不反查、不对账 |
| SOT-新增 | 波次分配策略分工：`strategy_sequence_id`（去哪找）与 `allocation_mode`（先取哪个）互补，不合并、不互为权威 |
| SOT-新增 | 保质期窗口双作用域：波次级（分配过滤）vs 物料级（出库校验），冲突取更严，不互为权威 |

### 11.4 落地修正

- §9.3 `allocate_wave`：**移除 `payload.policy` 覆盖**，`policy = wave.allocation_mode`（NOT NULL，缺省 fefo）；保留 `POLICIES` 校验兜底。
- 静态守卫（P2，对齐 §12.5 守卫）：`waves` 快照列出现非模板来源写入口 → 拒绝；`release` 后 UPDATE 快照列 → 拒绝。

---

## 12. 通用化审视（wave 对象 vs 分配引擎）

> 二次审视：wave 的「通用化」应拆成**对象层**与**能力层**分别判断。

### 12.1 对象层：不泛化

`wave` 语义 = 「归集需求行 → 统一释放 → 驱动拣货」，带状态机（draft→released→in_progress→closed）。只有出库/调拨有此语义；生产=工序驱动、采购=过账驱动、盘点=直接建任务。**`wave` 对象不泛化成「任意需求分批」**。

### 12.2 能力层：分配引擎应解耦复用（已大部分完成）

`wave` 拆成四个正交能力，其中「分配引擎」通用，已通过底层服务在三处接线复用：

| 能力 | 复用落点 | 状态 |
|---|---|---|
| 候选库存查询 | 候选批次列表（`batch_selection._candidate_rows` / `wave._candidate_balances`）+ 聚合量（`stock_availability.available_qty`） | ⚠️ **三入口并存（双轨）** | 见 §12.7 收敛 |
| 批次排序策略 | `batch_selection_policy.rule_json` | ⚠️ wave `_order_clause` 硬编码并存 | §12.5 统一 |
| 预留生成 | `inventory_reservation_service` | ✅ |
| 需求行泛化引用 | `demand_object_type/id/line_id` | ✅ `wave_line` 已泛化 |

**推论**：未来任何「选库存 → 预留 → 建任务」场景，不动 `wave` 对象，直接调底层服务；`wave` 只是其中一个调用方。

### 12.3 排序优先级（波次级 vs 物料级，非双轨）

`wave.allocation_mode`（波次级默认排序）与 `batch_selection_policy.rule_json`（物料级覆盖）是**有意分层**（对应 SAP EWM「存储类型级策略 + 产品级覆盖」），非双轨。P2 落地时须写清覆盖优先级：

| 优先级 | 排序来源 | 作用域 |
|---|---|---|
| 1（最高） | `batch_selection_policy.rule_json` | 物料级（覆盖） |
| 2（默认） | `wave.allocation_mode`（`fefo/fifo/lifo`） | 波次级（默认） |

**当前缺口**：B1 只接线 wave policy，物料级 `batch_selection_policy` 覆盖未接线（倒冲选批用了 rule_json，但波次分配未走该覆盖）。P2 统一到「物料级覆盖 > 波次级默认」。

### 12.4 两个 P3 登记项（边界复用，不现在做）

| 场景 | 复用方式 | 触发 |
|---|---|---|
| 生产齐套发料（kitting） | 工单多物料需求归集 → 统一分配 → 领料任务；`demand_object_type` 扩展 `work_order_requirement_line` | P3（当前 D2 工序驱动单物料） |
| 合并补货（consolidated replenishment） | 多补货需求归集统一分配（Oracle `CONSOL_REPLEN`） | P3（当前补货单点触发） |

**复用方式**：扩展 `wave_line.demand_object_type` 白名单一行 + 复用分配引擎，**不改 `wave` 对象结构**。

### 12.5 排序优先级缺口落地方案（P2）

**现状**（已核实代码）：
- `wave_allocation_service._candidate_balances + _order_clause(policy)`：波次分配自有一套硬编码 `fefo/fifo/lifo` 排序（L325/L332）。
- `batch_selection_service.select_batches(item_id, org_id, ...)`：物料级批次选择（`rule_json.filters + sort`，`BatchSelectionResult` 返回 `batch_ids`），已被倒冲选批（D2）接线。
- **两套排序机制并存**：波次分配**未接入**物料级 `batch_selection_policy`。

**落地目标**：波次分配排序 = 「物料级 `rule_json.sort`（覆盖）> 波次级 `wave.allocation_mode`（默认）」。

**三步落地**：

1. **排序解析器统一**：把 `fefo/fifo/lifo` 预定义成等价 DSL（映射到 `rule_json.sort`），与物料级 `rule_json.sort` 走**同一个** `_order_clause(sort DSL) -> SQL` 解析器（现 `batch_selection_service._order_clause` L363 已具备，抽出复用）。消除两套 ORDER BY 逻辑。

2. **allocate_wave 排序两段化**（`wave_allocation_service`）：
   ```python
   # 每个 wave_line.item_id 解析排序键：
   order = _resolve_sort(item_id, org_id, wave.allocation_mode)
   #   _resolve_sort 内部：
   #     命中 active batch_selection_policy（item/item_group/org scope，priority 升序）
   #       → 用 rule_json.sort 转 SQL（物料级覆盖）
   #     未命中（无策略 / NoBatchMatchError）
   #       → 用 wave.allocation_mode 的预定义 DSL（波次级默认）
   ```
   注：`select_batches` 现返回 `BatchSelectionResult` 无 `sort` 字段；落地时要么扩展返回 `rule_sort`，要么 `_resolve_sort` 直接查 `batch_selection_policy` 的 `rule_json.sort`（走 `BatchSelectionPolicyService.validate_rule_json`，不重复解析）。

3. **过滤与排序分离**：`rule_json.filters`（物料级过滤：效期/质量）在**候选集查询前**过滤（下推 WHERE）；`rule_json.sort` 只做排序（ORDER BY）。波次级 `allocation_mode` 只有排序、无过滤；波次级 `min_remaining_shelf_life_days`（P3）是波次级过滤。

**单一事实裁定（回写 §12.3 缺口）**：
- 排序唯一权威 = `batch_selection_policy.rule_json.sort`（物料级覆盖）→ 缺省 `wave.allocation_mode`（波次级默认）。
- 候选集过滤唯一权威 = 默认可用性谓词（`quality_status=unrestricted` 且 `status!=closed`，batch_selection_policy.yaml 口径⑤）→ `rule_json.filters`（物料级命中时）→ `min_remaining_shelf_life_days`（波次级，P3）。
- 不新建排序表；`fefo/fifo/lifo` 是预定义 DSL，非独立引擎。

### 12.6 供应 × 需求匹配（心智模型，非新引擎）

所有「匹配」共享同一结构：**需求行 → 供应源 → 匹配规则（候选过滤 + 排序 + 分配）→ 结果**。这是一个**命名约定**，不建统一引擎。

| 场景 | 需求侧 | 供应侧 | 结果 |
|---|---|---|---|
| 波次分配 | `wave_line` | 库存批次/库位 | 预留 + 拣货任务 |
| 倒冲选批 | 工单物料需求 | 库存批次 | 扣减 |
| 补货 | 拣货缺口 | 补货源 | 补货任务 |
| 寻源 | 采购需求 | 供应商 | 采购订单 |
| ATP | 订单承诺 | 库存 + 在途 | 承诺量 |

**抽象边界**（三层不合并，任务册 #11）：抽象的是**匹配规则三能力**（候选/排序/分配），不是**匹配引擎**，更不是**供应源类型**（库存/资源/供应商/在途数据结构和语义差异 >> 共性）。

### 12.7 实现方案（候选集收敛 + 排序统一，P2）

**真实缺口**（已核实代码）：不止排序双轨，**候选集查询也双轨**——

| 入口 | 职责 | 口径 |
|---|---|---|
| `StockAvailabilityService.available_qty` | 聚合可用量（on_hand/reserved/available 三数字） | 段/状态/库位/批次范围求和 |
| `WaveAllocationService._candidate_balances` | 候选批次 + 余额列表（硬编码 SQL） | 自实现 segment/status/pickable 过滤 + `_order_clause` 排序 |
| `BatchSelectionService._candidate_rows` | 候选批次列表（`rule_json` 驱动） | rule_json.filters + sort |

**收敛目标（修正：粒度差异不可消除，只收敛过滤口径）**：`wave._candidate_balances` 是**库位×批次**粒度（建拣货任务需 `from_location_id`，排序含 `first_received_date` + `location_id` tie-breaker）；`batch_selection._candidate_rows` 是**批次**粒度（GROUP BY bt.id，扣减不绑库位，DSL 只认 `batches` 列）。**候选粒度与排序键是场景差异，不合并**。真正可收敛的是「可用库存谓词」一处。

**三步**：

1. **过滤口径统一**（抽可用性谓词）：抽公共函数返回「可用库存谓词」WHERE 片段 + 参数（`stock_status∈pickable` + `quality_status!=closed` + `segment=owned` + `qty_on_hand-qty_reserved>0` + 可选 `pickable`）。`wave._candidate_balances` 与 `batch_selection._candidate_rows` 复用同一谓词；二者保留各自粒度与排序。

2. **排序核心模板共享**（保留键差异）：`fefo`（`expiry_date`，batches 列）可映射 DSL；`fifo/lifo` 依赖 `first_received_date`（balances 列，batch_selection DSL 不支持）。P2 要么扩 DSL 支持 balances 列，要么保留 `wave._order_clause` 的 fifo/lifo 分支——**不强行统一**（§12.5 修正）。

3. **场景编排薄化**：`wave_allocation_service.allocate_wave` 收敛为「候选 → 排序 → 预留 → 任务」四步编排，其中「候选过滤谓词」调公共能力，其余保留波次专属。

**P3 触发条件**（不提前抽引擎）：第 3 个场景（如齐套发料）复用三能力薄编排；第 4 个场景且三处编排重复 >80%，才抽 `SupplyDemandMatchService`（输入需求行 + 供应源类型 + 规则 → 输出匹配结果）。

**单一事实裁定**：候选批次列表唯一权威 = `batch_selection_service._candidate_rows`；聚合可用量唯一权威 = `stock_availability.available_qty`（语义不同，不互相替代）。

---

## 13. 排序统一与候选集收敛（细化落地契约，2026-11-27）

> 把 §12.5（排序优先级）与 §12.7（候选集收敛）从蓝图细化到「文件与函数契约 + SQL + 测试矩阵」。
> 结论先行：**候选集过滤口径可收敛（P2 落地）**；**排序不强行统一**（粒度/排序键差异不可消除，§12.7 已裁定），仅落地「物料级 `fefo` 可覆盖波次级 `fefo`」这一有限子集。
> 头部产品研究已印证：见 [research-wave-sort-candidate-vendors-2026-11-27.md](file:///d:/filework/excel-to-diagram/docs/specs/research-wave-sort-candidate-vendors-2026-11-27.md)（SAP EWM 两层控制 + GR date/SLED 排序键分层；Fusion Material Status 状态开关）。

### 13.1 现状与缺口（已核实代码 2026-11-27）

| 入口 | 粒度 | 过滤口径 | 排序 |
|---|---|---|---|
| `StockAvailabilityService.eligible_batches` | 批次（GROUP BY bt.id） | `stock_status_policy` + `bt.status != closed` + 段 + `HAVING available>0` | 无（只返回候选） |
| `BatchSelectionService._candidate_rows` | 批次（GROUP BY bt.id） | `stock_status_policy` + `bt.status != closed` + `rule_json.filters` + 段 + `HAVING available>0` | `_order_clause(rule_json.sort)`（DSL，`bt.` 前缀） |
| `WaveAllocationService._candidate_balances` | 库位×批次（不聚合） | ⚠️ 硬编码 `b.stock_status='unrestricted'` 字面量；⚠️ 缺 `bt.status != closed`；⚠️ 缺 `bt.item_id/org_id` 校验 | `_order_clause(policy, has_received, prefer_full_hu, clear_location)`（硬编码 fefo/fifo/lifo） |

**三个真实缺口**：
1. `wave` 用 `'unrestricted'` 字面量，其余两处已走 `stock_status_policy`（过滤口径双轨）。
2. `wave` 缺批次生命周期过滤（`bt.status != closed`），会选中关批批次。
3. `wave` 排序未接入物料级 `batch_selection_policy.rule_json.sort`（§12.3 缺口）。

### 13.2 候选集过滤口径统一（P2 落地）

**目标**：`wave._candidate_balances` 收敛到与 `stock_availability` / `batch_selection` 同一过滤口径，消除 `'unrestricted'` 字面量与关批漏选。

**做法**：在 `stock_availability_service.py` 新增一个**纯谓词构造函数**（不查库，只拼 WHERE 片段 + 参数），三处候选集复用同一谓词；`wave` 保留库位×批次粒度与库位分类过滤（`lc.is_pickable`），只替换「质量状态 + 批次生命周期 + 段」三块。

```python
# meta/services/stock_availability_service.py 新增（模块级函数，非方法）
def pickable_balance_predicate(segment: Dict[str, Any], prefix: str = 'b.',
                               allow_blocked: bool = False,
                               batch_alias: str = 'bt') -> Tuple[str, List[Any]]:
    """可用库存谓词 WHERE 片段（不含 org_id/item_id，由调用方追加）。

    返回 (sql, params)，拼接顺序固定：
      (a) 质量状态  {prefix}stock_status IN (<pickable>)   # stock_status_policy
      (b) 段过滤    {prefix}stock_segment_type = ? AND 4 伙伴列 = ?
      (c) 批次生命周期  {batch_alias}.status != 'closed'
      (d) 批次归属  {batch_alias}.item_id = ? AND {batch_alias}.org_id = ?
      (e) 可用量    ({prefix}qty_on_hand - {prefix}qty_reserved) > 0
    """
```

`wave._candidate_balances` 改为：

```python
pred, pred_params = pickable_balance_predicate(
    DEFAULT_SEGMENT, prefix='b.', allow_blocked=False, batch_alias='bt')
where = ["b.org_id = ?", 'b.item_id = ?'] + [pred]
params = [org_id, item_id] + pred_params
# 保留 wave 专属：库位分类可拣过滤（lc.is_pickable）
```

**边界**：`wave` 的段过滤固定 `owned + 4 伙伴列 0`（`DEFAULT_SEGMENT`），与 `batch_selection._candidate_rows` 默认段一致；`wave` 仍不接 `rule_json.filters`（那是物料级策略过滤，P3 评估）。

### 13.3 排序优先级（有限落地）

**裁定**：排序**不强行统一**（§12.7）。`fifo/lifo` 依赖 `first_received_date`（`inventory_balances` 列），`batch_selection_policy.FIELD_KINDS` 白名单只认 `batches` 物理列，DSL 不支持；强行扩展 DSL 会让批次策略支持库存余额列，污染「策略只描述批次属性」的语义。因此：

- **物料级覆盖仅限 `fefo`**（`expiry_date` 是 `batches` 列，DSL 可表达）。
- `fifo/lifo` 保留 `wave._order_clause` 现有硬编码分支（`b.first_received_date`）。
- 排序优先级：物料级 `fefo` 覆盖 > 波次级 `allocation_mode` 默认；`fifo/lifo` 无物料级覆盖。

**落地**：`wave_allocation_service` 新增排序解析器，把主排序键从「波次级硬编码」抽象为「可替换的 sort spec」。

```python
# meta/services/wave_allocation_service.py 新增
def _resolve_sort(self, item_id: int, org_id: int,
                  allocation_mode: str) -> Optional[List[Dict[str, Any]]]:
    """物料级 batch_selection_policy.rule_json.sort 覆盖波次级 fefo。

    仅当：命中 active 策略（scope item → item_group → org，priority 升序）
      AND rule_json.sort 全为 batches 列（FIELD_KINDS 白名单）
      AND sort 等价于 fefo（expiry_date asc）
      时返回 DSL sort（覆盖）；其余返回 None（回退波次级 _order_clause）。
    """
```

`wave._order_clause` 改造（保留 fifo/lifo 分支，仅 fefo 主键可被 sort spec 替换）：

```python
@staticmethod
def _order_clause(policy: str, has_received: bool,
                  prefer_full_hu: bool = False, clear_location: bool = False,
                  sort_spec: Optional[List[Dict[str, Any]]] = None) -> str:
    # 主排序键：sort_spec（物料级 fefo DSL，bt.expiry_date）或波次级预定义
    # tie-breaker / 修饰符不变：location_id, batch_id + prefer_full_hu/clear_location
```

**不落地**：`fifo/lifo` 的物料级覆盖、DSL 扩展 balances 列、`rule_json.filters` 接入波次分配——登记 P3（§12.4/§12.5 原缺口保留）。

### 13.4 文件与函数契约汇总

| 文件 | 改动 | 契约 |
|---|---|---|
| `meta/services/stock_availability_service.py` | 新增模块函数 `pickable_balance_predicate` | 见 §13.2；`stock_status_policy` 唯一入口，不写 `'unrestricted'` 字面量 |
| `meta/services/wave_allocation_service.py` | `_candidate_balances` 改谓词；`_order_clause` 加 `sort_spec`；新增 `_resolve_sort` | 见 §13.2 / §13.3；`_resolve_sort` 返回 None 时行为与现状一致 |

### 13.5 测试矩阵（P2 验收）

| ID | 用例 | 断言 |
|---|---|---|
| WV-1 | 关批过滤 | 波次候选余额中存在 `batches.status='closed'` 的批 → `_candidate_balances` 不含该批（收敛前会漏入） |
| WV-2 | 批次归属校验 | 余额 `batch_id` 指向 `item_id/org_id` 不符的批 → 排除 |
| WV-3 | 质量状态策略 | `blocked` 余额不计入候选（`allow_blocked=False`）；`stock_status_policy` 数值与现状 `unrestricted` 等价（回归） |
| WV-4 | 物料级 fefo 覆盖 | item 命中 active 策略（sort=expiry_date asc）→ 波次排序与现状 fefo 一致；断言 `_resolve_sort` 返回 DSL sort |
| WV-5 | 无覆盖回退 | 无策略 / sort 非 fefo → `_resolve_sort` 返回 None，`fifo/lifo` 行为不变（回归 `test_wave_allocation_service.py`） |
| WV-6 | 修饰符不回归 | `prefer_full_hu`（数量降序）/ `clear_location`（数量升序）仍在主排序后 tie-breaker 生效 |

**回归基线**：`test_wave_allocation_service.py`（12 用例）、`test_stock_availability.py`（5）、`test_batch_selection_policy.py`（23）全绿；`schema_lint` 与 `sync_schema --check` 0 漂移（本细化**无 DDL**，纯服务层收敛）。

### 13.6 验证命令（唯一入口）

```
python -m meta.tools.sync_schema --check --against snapshot   # 0 漂移
python -m meta.tools.schema_lint
python d:\filework\test.py --file meta/tests/service/test_wave_allocation_service.py
python d:\filework\test.py --file meta/tests/service/test_stock_availability.py
python d:\filework\test.py --file meta/tests/service/test_batch_selection_policy.py
```
