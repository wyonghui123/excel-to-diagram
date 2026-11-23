# P0-8a 资产设备生命周期服务 · 任务清单 v2

> 2026-11-23（v2：按「YAML 单一事实 + 元数据模型驱动」复核后重写，替代 v1）
> 依据：[§13.9 实现契约 v2](file:///d:/filework/excel-to-diagram/docs/specs/plan-asset-management-p0-implementation-2026-11-22.md)、
> [01-principles.md](../architecture/01-principles.md)、[采购→资产全链 spec](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-procurement-lifecycle-2026-11-22.md)
> 状态：**T1–T13 已完成并验证**（T8 动作声明 / T9 契约测试 / T12 前端随 commit `e639f9b8`；T10/T11 已落地；T13 内容落 v361 且主库 `--verify` PASS；执行结果见文末）。
> 注：T1 实际采用 `semantics.readonly_always: true` + `ui.editable: false`（只读投影），非 `computed`。

## 范围

- 新增：`meta/services/asset_lifecycle_service.py`、`meta/tests/test_asset_lifecycle_service.py`、`meta/migrations/v359__asset_lifecycle_contract.py`。
- 改动：`meta/schemas/equipment.yaml`、`meta/schemas/case.yaml`、`meta/core/event_names.py`、`meta/schemas/generated_schema.sql`（生成产物）。
- **不改** `receipt_service.py` / `inventory_posting_service.py`。

## T1 YAML 单一事实修正（声明层）

`meta/schemas/equipment.yaml`：

1. 投影/派生字段置只读（`semantics.computed: true` + `ui.editable: false`）：
   `location_id`、`lifecycle_status`、`operational_status`、`commission_date`、`acquisition_cost`、
   `low_value_flag`、`capitalization_status`、`capitalized_cost`、`capitalization_date`、`card_seq`、
   `retired_at`、`retirement_date`、`retirement_ref`。
   （`location_id` 的 value_help 保留，仅用于筛选/展示，编辑入口关闭。）
2. `source_receipt_line_id` 后新增字段 `source_inventory_txn_id`（integer，nullable，语义见 §13.9）。
3. `indexes` 增加：
   - `uk_equipment_receipt_card (source_receipt_line_id, card_seq)` unique
   - `uk_equipment_issue_card (source_inventory_txn_id, card_seq)` unique
4. `seeds.numbering` 保持不变（EQUIPMENT_NO 已存在）。

`meta/schemas/case.yaml`：`status` 枚举的 `closed`、`cancelled` 增加 `category: inactive`（与 `work_order.status` 对齐，供终态派生）。

验收：`python -m meta.tools.sync_schema --check --against snapshot` 只报上述差异（T3 生成后归零）；`test_case_*` 无回归。

## T2 迁移 v359（DDL 由 SchemaGenerator 生成）

新建 `meta/migrations/v359__asset_lifecycle_contract.py`，`migrate / verify / rollback` 三函数，风格对齐 v358：

1. `ALTER TABLE equipment ADD COLUMN source_inventory_txn_id INTEGER NULL`（列定义由 YAML 现场生成，不手抄）。
2. 创建两条唯一索引（同上）。
3. seed 控制参数 `asset.registration.default_asset_class`：domain=`procurement`，type=`string`，默认 `PRODUCTION`（specificity_rank=100）。

verify：列存在 + 两索引存在 + 唯一性生效 + 参数值可解析。
执行仪式（**需批准**）：`python scripts/backup_db.py --keep 7` → 副本 `.runtime/trial_v359.db` migrate/verify/幂等/rollback →
主库 migrate → verify → 幂等复跑 → 删除副本。

## T3 快照重生成

```
python -m meta.tools.sync_schema --generate
python -m meta.tools.sync_schema --check --against snapshot
```
只允许出现 equipment 新列/新索引与 case.yaml 注解相关差异；`--check` 必须 0 退出。

## T4 事件常量

`meta/core/event_names.py` 新增并登记 `ALL_EVENTS`（平台事件约定：不写 app.yaml）：

```
ASSET_REGISTERED = 'asset.registered'
ASSET_INSTALLED = 'asset.installed'
ASSET_DISMANTLED = 'asset.dismantled'
ASSET_IN_SERVICE = 'asset.in_service'
ASSET_CAPITALIZED = 'asset.capitalized'
ASSET_CAPITALIZATION_REVERSED = 'asset.capitalization_reversed'
ASSET_RETIRED = 'asset.retired'
```

## T5 服务实现

新建 `meta/services/asset_lifecycle_service.py`，严格按 §13.9.3：

- **写库只用** `ds.insert(table, dict)` / `ds.update(table, id, dict)` / `ds.find(table, filters)`；
  `ds.query` 仅用于跨域只读（`receipt_lines`、`purchase_order_lines`、`purchase_orders`、`currencies`）。
- **枚举**：`_enum_values(obj_id, field_id)`、`_inactive_values(obj_id, field_id)` 从 `get_meta_object(...).get_field(...).enum_values` 派生；
  模块内不出现 `'IN_STOCK'/'INSTALLED'/'CAPITALIZED'/...` 之外的业务字面量，转移用常量+枚举校验。
- **事务**：每方法 `with ds.transaction():`；outbox 事件同事务。
- **取号**：先 `NumberSequenceEngine('EQUIPMENT_NO')` 在事务外取齐。
- 9 个公开方法、9 个错误码、幂等语义同 §13.9.3。

## T6 单测

新建 `meta/tests/test_asset_lifecycle_service.py`（内存 SQLite + `schema_subset.create_tables`）：

- 覆盖（≥14）：
  1. 收货建卡（ASSET 行建卡/非 ASSET 忽略/`creation_timing!=receipt` 跳过）；
  2. 建卡幂等（`created=0` 不新增行）；
  3. 唯一索引兜底（直接重复插入 `(line_id, card_seq)` 必须失败）；
  4. 序列件每序列一卡；非序列逐件拆卡 + `max_cards` 上限；
  5. 币种不符 → `PENDING_REVIEW`；
  6. 低值判定（区间内 low_value_flag=1、NOT_CAPITALIZED）；
  7. 领用建卡（ISSUE_TO_ASSET）+ 幂等；非该类型拒绝；
  8. 安装投影（`location_id`/`lifecycle_status`）+ 旧 active 关闭 + 同位置幂等；
  9. 安装拒绝（位置类型 / `serials_allowed=0`）；
  10. 投运（`commissioned_at` 为事实，`commission_date` 投影一致）；FAIL 拒绝；
  11. 资本化（含容差→PENDING_REVIEW、approved_by 放行、财务关联 `valid_from`）；
  12. 冲销（REVERSED + 关联 `valid_to`）；
  13. 退役阻断（未关闭工单，终态由 `category: inactive` 派生）；
  14. RTV 拦截（已资本化 / active 安装）。

```
python d:\filework\test.py --file meta/tests/test_asset_lifecycle_service.py
```

## T7 回归与文档回填

```
python d:\filework\test.py --file meta/tests/test_maintenance_case_executors.py
python d:\filework\test.py --file <Glob meta/tests/test_case_service*.py 实际文件>
python d:\filework\test.py --file <Glob meta/tests/test_receipt*.py 实际文件>
```

回填 `plan-asset-management-p0-implementation-2026-11-22.md` §13.6：迁移 hash、sync_schema 结论、测试通过数。

## 需批准项

1. 本清单 T1–T7。
2. T2 对主库执行 v359（备份 → 副本 → 主库）。
3. 对 `case.yaml` 增加 `category: inactive`（元数据注解，影响终态派生）。

## 执行结果（2026-11-23）

| 项 | 结果 |
|---|---|
| T1 声明层 | equipment 13 个投影字段置只读 + `source_inventory_txn_id` + 2 条唯一索引；case.yaml closed/cancelled 补 `category: inactive` |
| T2 v359 | 副本 migrate/verify/幂等 通过 → 主库 migrate + verify PASS + 幂等复跑 PASS（备份 `backup_db.py --keep 7` 已执行） |
| T3 快照 | `--generate` 后 `--check --against snapshot` 0 漂移；`--check --against db` 仅报 20 条**存量**漂移（collab_*/inspection*/work_plan*/vendor_invoices 等其它会话对象），equipment 无漂移 |
| T4 事件 | 7 个 `asset.*` 常量已入 `ALL_EVENTS` |
| T5 服务 | 9 方法实现；修正 3 处物理列误写（equipment / equipment_installations 无 `tenant_id`、`updated_at`）；枚举派生用对象 id `equipment_installation`（非表名）；`inventory_transaction_types` 为历史字典表，跨域只读改 `ds.query` |
| T6 单测 | 26 passed（收货拆卡/幂等/跳行、领用拆卡/拒绝、安装/拆卸/投运、资本化/冲销、退役/RTV） |
| T7 回归 | case_kernel 27 ✅、case_service_grc 15 ✅、case_overdue 6 ✅、maintenance_case_executors 8 ✅、receipt_service 35 ✅ |
| T8–T11 | 动作声明 / 契约测试 / 收货事件接线 / 领用链路已落地（T8 声明与 T9 契约随 `e639f9b8` 入库） |
| T12 前端 | 设备台账菜单（`init_menu_permissions.py` 声明 `equipment-list`）+ `equipment.yaml` 6 个生命周期按钮 + `asset_financial_link` 财务关联页签；浏览器验证：菜单可见、6 按钮均打开入参弹窗、`POST /api/v2/action/equipment.install` 正常派发（域校验返回 `ASSET_LOCATION_INVALID`，属位置 `serials_allowed=false` 业务规则）、财务关联页签子表正常加载；`test_asset_spec_contract.py` 8 passed |
| T13 迁移 | 内容落 [v361](../meta/migrations/v361__asset_lifecycle_derivation.py)（`uk_install_active` 部分唯一索引 + `lifecycle_status` 按 `_derive_lifecycle` 口径回填）；主库 `python -m meta.migrations.v361__asset_lifecycle_derivation --verify` → PASS（索引定义 / 多 active 安装 / 派生漂移三项均无异常） |
| 前端单测 | `detail_page_l1_l3.spec.js` 全绿；`k10_platform_ui.spec.js` 13/14，唯一失败为 `ObjectRelationsSection` 用例的 pinia 环境缺失（与动作透传改动路径无关）；跑测试前需补齐 `node_modules/vitest/node_modules/@esbuild/win32-x64/esbuild.exe`（原缺失导致 esbuild 0.21.5/0.25.12 版本错配） |

> 修复的阻塞缺陷：`ObjectPageShell.processedActions` 原先把动作对象裁剪为展示字段（丢弃
> `action` / `params` / `inputFields` / `dialog`），导致 DetailPage 的业务动作分支
> `if (action.action)` 恒为假、点击静默无响应；已改为透传原始字段（2026-11-23）。

命令：`python d:\filework\test.py --file meta/tests/test_asset_lifecycle_service.py`

## T8–T13 收口任务（待批准；方案见 plan §13.10 / §13.11）

| # | 任务 | 关键改动 | 验收 |
|---|---|---|---|
| A 组 | 单一事实收口（先行） | `_derive_lifecycle()` 唯一状态派生；A1 回写 `delivery_lines.asset_card_status`；A2 `_param` 支持 org_id/item_group_id；A5 `creation_timing` 三路径门禁；A6 资本化前置校验投运 | `test_asset_lifecycle_service` 全绿 + 新增派生用例 |
| B 组 | 只读创建口 | 二选一：B1 平台 `action_executor` create 分支过滤 `readonly_always`（推荐）/ B2 资产 handler 剥离 | B1 需全量回归；B2 仅资产域 |
| T8 | 动作声明 | `equipment.yaml` 增 `action_runtime:`，handler 落 `meta/services/asset_lifecycle_actions.py` | 声明门禁 0 错误；动作可解析 |
| T9 | 契约测试 | `meta/tests/test_asset_spec_contract.py`：13 只读字段 + 2 索引 + 动作 + 枚举 category | 新增测试通过 |
| T10 | 事件接线 | `receipt.posted` 全量 dispatch；`asset_card_handlers.py` 订阅；无 `work_order_id` no-op | 收货过账自动建卡、工单收货不重复 |
| T11 | 领用链路 | 按 D3 决策：R-A 调整单 / R-B 新增 `asset_issue` / R-C 仅保留接口；出库与建卡同事务 | 出库/序列/建卡同事务回滚验证 |
| T12 | 前端 | 设备台账菜单 + 生命周期按钮组 + 财务关联页签 | 浏览器验证通过 |
| T13 | v360 迁移 | `uk_install_active(equipment_id) WHERE dismantled_at IS NULL`；历史 `lifecycle_status` 回填 | 副本 → 主库；verify 含回填行数 |

## 待拍板（编码前锁定）

1. **D1** 拆卸在用设备 → 转 `IN_STOCK`（建议）或要求先退役。
2. **D2** 只读创建口 → B1 平台统一（建议）或 B2 域内守卫。
3. **D3** 领用单据 → R-B 新建通用 `inventory_issue`（`issue_type` 区分生产/资产/费用/项目领用，建议）或 R-A 复用调整单、R-C 仅接口。

> 三项锁定后按 T8 → T9 → T10/T11 → T12 → T13 → T14 顺序执行；
> 每步用 `python d:\filework\test.py --file <对应测试>` 验证，v360 走「备份 → 副本 → 主库」仪式。

## P0-8b `inventory_issue`（设计稿，详见 plan §13.12）

| # | 任务 | 验收 |
|---|---|---|
| B1 | 声明 `inventory_issue` / `inventory_issue_line` + `demand_allocation.target_bo` 增枚举值 | `lint_metamodel` 0 错误 |
| B2 | 迁移 v361：type_definitions + number_sequences + 3 个移动类型 + 事件名 | 副本 → 主库，`--verify` 幂等 |
| B3 | `inventory_issue_service.py`：状态机/守卫/过账/建卡编排 | 单测：6 态、超分配、序列、回滚 |
| B4 | `inventory_issue_actions.py` + `action_runtime:` 7 动作 | BO 解析通过 |
| B5 | `inventory_issue_from_allocation.py`（镜像 `transfer_order_from_allocation.py`） | 分配改指 + 边 + 幂等 |
| B6 | asset 分支：`issue` 事务内调 `create_from_inventory_issue` | 出库/序列/卡同事务回滚 |
| B7 | 逆向：`reversal_profile` + `doc_effect.faces` + `reverse` | 红字单/序列回退/卡状态矩阵 |
| B8 | 前端：出库单列表/详情 + 出库按钮 | 浏览器验证 |

> 执行前置：D3 拍板；`inventory_issue` 需同步加入 `transfer_order_from_allocation.py:46` 的 `_PEGGED_TARGET_BOS`，避免同一分配被调拨单和出库单重复消费。
