# 资产 P0 收口 Spec：B1 只读创建口拦截 + P0-8b 通用领料出库单

> 2026-11-23 · 状态：**待批准（Approval Gate）**
> 上游设计：[plan §13.10（B 组）](file:///d:/filework/excel-to-diagram/docs/specs/plan-asset-management-p0-implementation-2026-11-22.md)、
> [plan §13.11.9 / §13.12](file:///d:/filework/excel-to-diagram/docs/specs/plan-asset-management-p0-implementation-2026-11-22.md)
> 已完成基线：P0-8a（A 组 + v359/v361）已实现、验证并提交 `08be5fb0`。

---

## 0. 本 Spec 的两个交付段

| 段 | 目标 | 决策 | 交付形态 |
|---|---|---|---|
| S1 | 只读字段创建口拦截（R5） | **D2 = B1（平台统一）+ 结构字段豁免** | 1 处代码改动 + 1 组单测 |
| S2 | 领用出库单据（§13.12） | **D3 = R-B 通用 `inventory_issue`** | 2 张表 + 迁移 v362 + 服务/动作/逆向 |

两段独立可验收：S1 先做完并回归；S2 按 B1–B7 后端、B8 前端可选。

---

## 1. S1：B1 只读字段创建口拦截

### 1.1 现状证据

- [`action_executor.py`](file:///d:/filework/excel-to-diagram/meta/core/action_executor.py#L3413-L3457) `_prepare_data()`：
  - `for_update` 分支已剥离 `semantics.readonly_always`（L3421）；
  - `for_create` 分支未拦截 ⇒ 可在 POST body 直接写 `equipment.lifecycle_status=IN_SERVICE`。
- 创建入口只有两处调用 `_prepare_data(..., for_create=True)`：
  - `_do_create`（L1598）；
  - `_do_batch_insert`（L2993）。
  两者共用同一修复点，无需分别改。
- 导入链路已有先例：`_filter_import_record` 对 `readonly_always` **始终忽略**（`import_export_service.py:5769`），
  上下文字段由导入界面的 context 带入（L6574-6577）。说明「创建口忽略只读字段」与平台既有语义一致。

### 1.2 关键约束（必须偏离字面 B1 的地方）

`version_id` 等层级父键同时声明 `readonly_always: true` + `parent_key: true` + `context_field: true`
（`domain.yaml:361-375`、`business_object.yaml:534-549`）。`ActionExecutor.set_request_context()` 在全仓**无调用方**
（仅定义于 `action_executor.py:586`），即 context 注入是死路径；父键实际只能靠创建 body 提供。
若创建口无条件剥离，`domain / business_object / service_module / sub_domain / relationship` 等会因 `version_id`
必填而创建失败。

**决策 S1-D1**：创建口剥离 `readonly_always` 时，**豁免 `parent_key` 或 `context_field` 字段**；
其余只读字段丢弃调用方传值，仅保留 YAML `default`（无默认值则 NULL）。

### 1.3 精确改动（唯一代码点）

[`action_executor.py` `_prepare_data`](file:///d:/filework/excel-to-diagram/meta/core/action_executor.py#L3413-L3457)：

```python
for field in fields:
    if field.id == "id" and for_create:
        continue

    readonly_always = hasattr(field, 'semantics') and field.semantics.readonly_always

    if for_update and readonly_always:
        continue

    # [P0-8a B1 2026-11-23] 创建口与更新口同规则：只读字段不接受调用方传值。
    # 例外：parent_key / context_field 是创建期由上下文提供的结构字段，
    # 创建后同样不可改；若一并剥离，层级对象会缺必填父键。
    if for_create and readonly_always and not (
            getattr(field.semantics, 'parent_key', False)
            or getattr(field.semantics, 'context_field', False)):
        if field.default is not None:
            data[field.db_column] = field.default
        continue
```

保持后续 `auto_fill` / `created_at` / `context_field` 注入逻辑不变（系统填充不受影响）。

### 1.4 影响面与验收

- 预期行为变化：仅「创建时试图写只读投影字段」被静默剔除。
- 受影响对象清单（`readonly_always` 且非 parent/context）：`equipment` 13 个投影字段、
  `work_order_operation.required_skill/status`、`shipment.document_category`（virtual，本就不入库）等。
- 单测（加到 [`test_action_executor.py`](file:///d:/filework/excel-to-diagram/meta/tests/test_action_executor.py) 新类）：
  1. `equipment` 创建传 `lifecycle_status='IN_SERVICE'` → 落库为默认 `DRAFT`；
  2. 传 `card_seq=99` / `low_value_flag=true` → 落默认 `1` / `false`；
  3. 传 `location_id=123`（无默认）→ 落 NULL；
  4. `domain` 创建传 `version_id=1` → **保留**（结构字段豁免）；
  5. 更新口行为不变（现有用例回归）。
- 回归命令：
  - `python d:\filework\test.py --file meta/tests/test_action_executor.py`
  - `python d:\filework\test.py --file meta/tests/test_action_executor_validation_integration.py`
  - `python d:\filework\test.py --file meta/tests/test_action_executor_error_translation.py`
  - `python d:\filework\test.py --file meta/tests/test_field_policy.py`
  - `python d:\filework\test.py --file meta/tests/test_field_controls.py`
  - `python d:\filework\test.py --file meta/tests/test_import_export_api.py`
  - 层级冒烟：`python d:\filework\test.py --file meta/tests/bo/test_hierarchy_bo.py`

---

## 2. S2：P0-8b 通用领料出库单 `inventory_issue`

### 2.1 对象与表

| 对象 | 表 | 定位 |
|---|---|---|
| `inventory_issue` | `inventory_issues` | 出库单头（业务执行载体） |
| `inventory_issue_line` | `inventory_issue_lines` | 出库行（成本归属 + 分配挂载） |

- 头字段：`issue_no`（业务键、创建后只读）/ `issue_date` / `document_type_id` / `org_id` /
  `location_id` / `issue_type` / `source_doc_type`+`source_doc_id` / `requested_by` / `approved_by` /
  `status` / `closed_at` / `reversal_of_issue_id` / `version`。
- 行字段：`issue_id` / `line_no` / `item_id` / `uom_id` / `qty` / `from_location_id` / `batch_id` /
  `unit_cost` / `charge_basis` / `asset_category_code` / `project_id` / `project_task_id` /
  `cost_center_id` / `line_status` / `issued_qty`。
- 状态：`draft`(is_initial) → `submitted` → `approved` → `issued` → `closed`；
  `cancelled` / `reversed` 标 `category: inactive`（终态只按 category 派生，禁止值名硬编码）。
- `issue_type` 枚举：`production_issue` / `asset_issue` / `expense_issue` / `project_issue` / `other_issue`。
- `charge_basis` 复用 `demand_allocation` 四值：`inventory` / `project` / `expense` / `asset`。

唯一约束/索引：`uk_inventory_issue_no(issue_no)`、`uk_inventory_issue_source(source_doc_type, source_doc_id)`、
`uk_inventory_issue_line(issue_id, line_no)`、`idx_inventory_issue_status(status)`、
`idx_inventory_issue_line_issue(issue_id)`。

### 2.2 关系规则（单一写入口）

| 关系 | 规则 |
|---|---|
| 头 → 行 | composition；`issued` 后禁止增删行，`draft` 才可级联删 |
| 行 → item/uom/location/batch | 引用；`item_type='service'` 拒绝；库位必须属本单据 org |
| `demand_allocation` → 行 | pegging；`target_bo='inventory_issue'`、`target_id`、`target_line_id`；active 合计 ≤ 需求 qty |
| 行 → `inventory_transactions` | 派生，只由 `InventoryPostingService.post` 写；`source_doc_type='inventory_issue'`、`source_line_id`、`source_event_key='inventory_issue:{id}'` |
| 行 → `document_serial_links` | `doc_type='inventory_issue'`；序列件 `qty == 链接数` |
| 行 → `equipment`（仅 asset） | `equipment.source_inventory_txn_id` 指事务；唯一索引 `(source_inventory_txn_id, card_seq)` |
| 单据 → `doc_flow_edges` | `allocation_to_issue_line` / `issue_line_to_inventory_txn` / `issue_line_to_asset_card` |

守卫（`inventory_issue_guard_service`）：
1. 分配已被其他载体占用 ⇒ 拒绝；`transfer_order_from_allocation._PEGGED_TARGET_BOS` 增 `inventory_issue`。
2. `issued_qty ≤ qty`，单据累计 ≤ 分配量。
3. 序列件逐件指定且 `usage_status='IN_STORES'`。
4. `charge_basis` 必填归属：asset→`asset_category_code`，project→`project_id`，expense→`cost_center_id`。
5. 组织/库位/批次同组织；发料库位具备 `inventory` 职能。

### 2.3 流程

```
demand_allocation(active) → create_from_allocation → draft → submit → submitted
→ approve → approved → issue（单事务）→ issued → close
issue = InventoryPostingService.post(ISSUE_TO_*) + 序列 IN_STORES→ISSUED
        + 行 issued_qty/头 issued + 分配消耗回写 + doc_flow_edges
        + （asset 分支）create_from_inventory_issue 建卡 + asset.registered
```

- `issue` 原子性：取号/建红字号在事务外；过账、序列、建卡、分配回写全部在 `with ds.transaction():` 内。
- 事件：`inventory.issued`；资产分支复用 `asset.registered`。
- 动作：`create_from_allocation` / `submit` / `approve` / `issue` / `close` / `cancel` / `reverse`。

### 2.4 逆向与异常（四层）

| 层 | 场景 | 处理 |
|---|---|---|
| L1 单据 | 提交/审批期发现错 | `cancel`，分配解绑可重挂 |
| L2 过账 | 库存不足/序列不符/库位越权 | 抛业务错误整单回滚，单据留 `approved` |
| L3 反悔 | 已 `issued` | `reverse` 红字单：原事务保留 + REVERSAL + 序列回库 + 原单 `reversed` |
| L4 修复 | 有单无事务/有事务无卡/重复卡 | 幂等重放 `issue` 或对账断言 |

错误码：`ISSUE_QTY_EXCEEDS_ALLOCATION` / `ISSUE_SERIAL_NOT_IN_STORES` / `ISSUE_SERIAL_QTY_MISMATCH` /
`ISSUE_LOCATION_ORG_MISMATCH` / `ISSUE_CHARGE_BASIS_INCOMPLETE` / `ISSUE_INSUFFICIENT_ONHAND` /
`ISSUE_NOT_REVERSIBLE` / `ISSUE_ALREADY_ISSUED`（幂等返回原结果）。

逆向前置矩阵：卡 `IN_STOCK`/`RETIRED` 可反向；`INSTALLED`/`IN_SERVICE` 须先 `dismantle`；
已资本化须 `reverse_capitalization → dismantle → reverse`。

冲销登记（缺一 lint 失败）：
- `meta/core/reversal_profiles.py` 增 `inventory_issue` 档位（`MODE_RED_REVERSE`、`close_guard`、`reason_required`）；
- `meta/schemas/inventory_issue.yaml` 增 `doc_effect.posting/faces`（inventory / serial / doc_flow 三面）；
- `meta/seeds/reverse_policy.yaml` 增一行（`bo: inventory_issue`、`txn_type: REVERSAL`、`reason.required: true`）。

### 2.5 迁移与配置

- **迁移号 v362**（v361 已被 `uk_install_active` 占用，§13.12 原文 v361 作废）。
- DDL 一律 `SchemaGenerator` 从 YAML 生成，不手抄 `CREATE TABLE`。
- 种子：`type_definitions` ISSUE_STD、`number_sequences` ISSUE_NO、
  移动类型 `ISSUE_TO_WO` / `ISSUE_TO_COST_CENTER` / `ISSUE_TO_PROJECT`
  （`ISSUE_TO_ASSET` 已由 v357 种下）；事件名 `inventory.issued` / `inventory.issue_reversed`。
- `demand_allocation.target_bo` 枚举增 `inventory_issue`。
- 执行仪式：`python scripts/backup_db.py --keep 7` → 副本试跑（migrate/verify/幂等/rollback）→ 主库 → verify → 幂等复跑。

### 2.6 验收口径

- schema 声明门禁 0 错误；`sync_schema --check` 无新增漂移。
- 端到端：`allocation → issue → 卡 IN_STOCK → asset.registered`。
- 逆向：`issue → reverse` 产生 REVERSAL、序列回库、原单 `reversed`；已资本化被 `ISSUE_NOT_REVERSIBLE` 拒绝。
- 幂等：重复 `issue` 返回同一结果、不产生第二笔事务。
- 只读：`issued` 后头/行关键字段不可改（`readonly_always` + 状态守卫双保险）。

---

## 3. 需要批准的事项

| # | 决策 | 建议 |
|---|---|---|
| AG-1 | D2 = B1，且增加 `parent_key/context_field` 豁免 | 批准（否则层级对象创建会坏） |
| AG-2 | D3 = R-B 通用 `inventory_issue`（不造 `asset_issue` 专用对象） | 批准 |
| AG-3 | 迁移号使用 **v362** | 批准 |
| AG-4 | 执行顺序：S1 先独立完成回归；S2 后端 B1–B7，前端 B8 作为可选尾项 | 批准 |
| AG-5 | 不主动 commit，验证通过后再等显式指令 | 批准 |

> 未批准前不写业务代码；批准后按 tasks 清单逐项执行并逐段汇报。

---

## 跨文档对齐：物料批次/序列号（MES 主数据 XD-4，2026-11-25）

- 开关唯一在 `items.batch_tracked` / `items.serial_tracked`（含 `require_on_receipt` / `require_on_issue`），库存事务只读取、不回写；不新增 `lot_control` / `serial_control`（`spec-mes-masterdata-2026-11-24.md` §25 D-4）。
- 出库/发料：`batch_tracked=1` 强制携带批次；`serial_tracked=1` 且 `require_on_issue=1` 时强制序列号；取值为 0 不阻断。
