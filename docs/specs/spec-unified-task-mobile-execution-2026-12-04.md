# 统一作业层移动端执行规范（单一事实 + 元数据模型驱动）

- 状态：草案 v0.1（待评审）
- 日期：2026-12-04
- 关联：
  - `docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md`（执行内核）
  - `docs/specs/spec-platform-layering-domain-axis-refinement-2026-12-04.md`（领域轴）
  - `docs/superpowers/plans/2026-12-03-rf-work-ui-execution-plan.md`（T16 盘点闭环）
  - `docs/TODOS.md` F-14 ~ F-17

## 0. 实现契约摘要（≤50 行，实现期只读这里）

1. 执行内核不按业务域分叉：统一 `tasks` + 统一确认契约 + 统一 `task_events`。
2. 差异只允许落在三处，且全部配置化：
   - 结果落点：`task_kind_profiles.result_profile`（已有）
   - 事务模式：`task_kind_profiles.transaction_profile`（已有）
   - 终端与步骤：`task_kind_profiles.mobile_enabled / mobile_profile / offline_allowed`（本期新增）
3. 单一事实：终端准入只读 `mobile_enabled`；步骤模板只读 `mobile_profile`；前端不得再有 kind 白名单常量。
4. `GET /tasks/<id>/work` 响应新增 `execution = { mobile_enabled, mobile_profile, offline_allowed }`，缺失时按 `false / 'none' / false`。
5. `GET /tasks/board` 新增 `mobile=1` 过滤，后端按 profile 过滤；过渡期与旧 `task_kind` 参数可同时存在。
6. 前端新增 `stepProviders` 注册表，按 `mobile_profile` 选步骤；未知 profile **fail-closed**（禁止确认）。
7. 资产作业 P1 才纳入统一入口：`task_kind=asset_operation`，`result_profile=asset_result`；资产确认仍不得写 `inventory_transactions` / `warehouse_tasks`。
8. 新迁移基线 v455，实施时取当时最大版本 +1；只加列与 seed，不改历史行语义。
9. 开关 `ENABLE_PROFILE_DRIVEN_MOBILE` 默认 off；关闭时前端回退旧常量，后端按旧参数行为。
10. 验收以「删常量后回归」为准：前端 grep 不到 `MOBILE_TASK_KINDS`，RF 五类列表/执行不回归。

---

## 1. 目标与非目标

### 1.1 目标

- 同一任务模型承载 WMS、生产工序、资产、验收、上门服务等作业，不为域新建任务表。
- 任务能否在手持终端执行、用哪套扫码步骤，由**元数据**决定，而不是前端常量或后端 if-kind。
- 每个事实只有一个真源与一个写入口；新增作业类型 = 加 seed + 注册 provider，不改执行内核。

### 1.2 非目标

- 不为运输管理（TM/TMS）建模：司机端是单据驱动，最多保留「月台装/卸确认」为 WMS 事务。
- 不统一 UI 视觉与交互密度；不同 profile 可以有不同页面布局。
- 不改变库存写入链路：WMS 仍只经 `InventoryPostingService`，资产仍只写设备投影。
- 本期不做租户级 `mobile_profile` 覆盖。

## 2. 术语

| 术语 | 定义 |
|---|---|
| task_kind | 作业动作类型，`tasks.task_kind` 受控枚举，空值 = 非执行类任务 |
| profile | `task_kind_profiles` 中的一行，声明该 kind 的执行语义 |
| result_profile | 确认阶段的结果落点适配器名（`count_variance` / `asset_result` / `none` …） |
| transaction_profile | 确认阶段的库存事务模式（`move_pair` / `status_pair` / `none` …） |
| mobile_enabled | 该 kind 是否允许在手持终端执行（终端准入唯一事实） |
| mobile_profile | 移动端步骤模板键，前端 step provider 注册表按此选择 |
| step provider | 前端函数：输入 work 载荷，输出扫码步骤列表 |
| evidence validator | 后端按扫码对象类型校验证据的函数（location/item/batch/serial/hu/expiry/asset/wo） |

## 3. 现状事实基线

| 能力 | 现状 | 证据 |
|---|---|---|
| 任务模型 | 已统一：`tasks` 单表 + 13 值 `task_kind` 枚举 | `meta/schemas/task.yaml` L229-L268 |
| 类型配置 | 已元数据化：`task_kind_profiles` 含 `category / is_warehouse_task_required / transaction_profile / stock_mode / result_profile / phase / is_enabled` | `meta/schemas/task_kind_profile.yaml` |
| 确认入口 | 已按 profile 分流：报工 or 通用确认，不按 kind 硬编码 | `meta/api/wms_task_confirm_api.py` L115-L144 |
| 资产任务 | 已复用 `tasks` + 1:1 `asset_tasks`，写同一 `task_events`；允许 `task_kind` 为空 | `meta/services/asset_task_service.py` L47-L99 |
| 终端准入 | **未统一**：前端常量 `MOBILE_TASK_KINDS` | `src/constants/taskKind.js` L29 |
| 移动步骤 | **未统一**：`defaultScanSteps` 固定按 WMS 编排 | `src/adapters/work/defaultScanSteps.js` |
| 统一入口缺口 | 资产确认未走 `/tasks/<id>/confirm`；空 kind 直接 `TASK_NOT_WORK_TASK` | `wms_task_confirm_api.py` L131-L134 |

结论：执行内核已经统一，缺口集中在「终端准入 + 步骤模板 + 资产确认入口」三处。

## 4. 单一事实矩阵（本规范核心）

| 事实 | 唯一真源 | 唯一写入口 | 明确禁止 |
|---|---|---|---|
| 作业类型执行语义 | `task_kind_profiles` | profile seed 迁移 | 代码里 if-kind 分支、前端常量 |
| 任务身份与状态 | `tasks` | `TaskService` / 确认服务 | 各域自建状态字段 |
| WMS 物理事实 | `warehouse_tasks` | 派工/任务创建服务 | 资产任务挂 WT |
| 资产物理事实 | `asset_tasks` | 资产任务创建服务 | 资产确认写库存事务 |
| 执行流水 | `task_events` | 各确认服务统一调用 `record_task_event` | 业务表里另记执行日志 |
| 库存数量 | `inventory_transactions` | `InventoryPostingService` | 任何服务直写余额/事务 |
| 终端准入 | `task_kind_profiles.mobile_enabled` | 本期迁移 + 配置维护 | `MOBILE_TASK_KINDS` 等第二来源 |
| 移动步骤模板 | `task_kind_profiles.mobile_profile` | 本期迁移 | 前端按 kind 写死步骤 |
| 离线许可 | `task_kind_profiles.offline_allowed` | 本期迁移 | 前端全局放开离线 |

### 4.1 不变式

- **I1**：前端不得维护任何 task_kind 白名单；列表准入由后端按 `mobile_enabled` 过滤。
- **I2**：资产任务不得出现 `warehouse_tasks` 行，不得写 `inventory_transactions`。
- **I3**：确认路由只读 profile；新增 kind 不修改路由代码。
- **I4**：未知或缺失 `mobile_profile` 一律 fail-closed（前端不可确认，后端拒绝 `mobile_profile_invalid`）。
- **I5**：`mobile_enabled` 是准入唯一事实；功能开关只作为总闸，不作为第二白名单。
- **I6**：新增一个可移动执行的 kind，只需「迁移 seed + 注册 provider（若模板是新键）」，不改内核与列表页。

## 5. 元数据模型变更

### 5.1 `task_kind_profiles` 新增列

| 字段 | 类型 | 默认 | 可空 | 说明 |
|---|---|---|---|---|
| `is_mobile_enabled` | boolean | `false` | 否 | 是否允许在手持终端执行；列表 `mobile=1` 只返回 true |
| `mobile_profile` | varchar(40) | `'none'` | 否 | 步骤模板键：`none / wms_default / count_default / asset_default / service_default` |
| `is_offline_allowed` | boolean | `false` | 否 | 允许离线确认（仍复用 `client_token` 幂等） |

> 命名：数据库列遵循布尔 `is_` 前缀约定（schema LINT-6）；接口与前端载荷键仍为 `mobile_enabled` / `offline_allowed`（见 C1）。

约束：
- `is_mobile_enabled=true` 时 `mobile_profile` 不得为 `none`（迁移校验）。
- `mobile_profile` 取值域由代码注册表决定，数据库只存键，不存 UI 描述。

### 5.2 seed 变更

| kind | is_mobile_enabled | mobile_profile | is_offline_allowed | 生效阶段 |
|---|---|---|---|---|
| `wms_pick` / `wms_putaway` / `wms_replenish` / `wms_move` / `wms_stage` | 1 | `wms_default` | 1 | P0 |
| `wms_count` | 0 → 1 | `count_default` | 1 | P1（随 T16） |
| `wms_pack` / `wms_inspection` | 0 | `none` | 0 | 桌面端 |
| `asset_operation`（新增枚举值） | 0 → 1 | `asset_default` | 0 | P1 |
| 其余 kind | 0 | `none` | 0 | 不变 |

> `wms_count` 在 T16 完成前保持 `mobile_enabled=0`，避免提前放开空实现。

### 5.3 `task_kind` 枚举扩展（P1）

- 新增第 14 值：`asset_operation`（资产作业）。
- 资产子类型继续放在 `asset_tasks.asset_action`（`move / install / uninstall / custodian_change / retire`），**不**为每个 action 建 task_kind。
- 迁移时把现有资产任务回填 `task_kind='asset_operation'`（仅当为空且存在 `asset_tasks` 行）。

## 6. 接口契约

### C1 `GET /api/v1/tasks/<id>/work`

响应新增（向后兼容，旧客户端忽略即可）：

```json
{
  "execution": {
    "mobile_enabled": true,
    "mobile_profile": "wms_default",
    "offline_allowed": true
  }
}
```

- profile 缺失或 kind 为空：`{ "mobile_enabled": false, "mobile_profile": "none", "offline_allowed": false }`。
- 不改变既有字段与错误码。

### C2 `GET /api/v1/tasks/board`

- 新增查询参数 `mobile=1`：仅返回 `task_kind_profiles.mobile_enabled=1` 的任务。
- 过渡期兼容旧参数 `task_kind`：
  - 同时传 `mobile=1` 与 `task_kind`：先按 profile 准入，再按 kind 过滤（AND）。
  - 只传 `task_kind`：保持旧行为（一个版本后废弃）。
- 前端：`mobileTaskStore` 改为传 `mobile: 1`，删除 `MOBILE_TASK_KINDS` 及其过滤逻辑。

### C3 `POST /api/v1/tasks/<id>/confirm`

- 请求与错误码不变；路由顺序固定：

```text
1) task_kind 为空 且无 asset_tasks 行        → TASK_NOT_WORK_TASK
2) result_profile == 'asset_result'          → AssetTaskService
3) category == 'process'（生产/工序类）      → ProductionReportingService
4) 其余                                       → WorkExecutionService
```

- 资产作业迁移到统一入口后，原 BO action 保留为薄转发，逐步下线。
- `asset_result` 分支的返回值沿用 `WorkExecutionService._summary` 形状，避免前端分叉。

### C4 前端步骤 provider 注册表

新增 `src/adapters/work/stepProviders.js`：

```js
export const STEP_PROVIDERS = {
  wms_default: defaultScanSteps,
  count_default: countScanSteps,   // P1 / T16
  asset_default: assetScanSteps,   // P1
  service_default: serviceScanSteps // 按需
}

export function resolveProvider(profile) {
  const fn = STEP_PROVIDERS[profile]
  return typeof fn === 'function' ? fn : null
}
```

- `MobileTaskExecute.vue` 只认 `work.execution.mobile_profile`。
- provider 为 `null`：显示「该作业类型暂不支持手持执行」，禁用扫码与确认（I4）。

### C5 后端证据校验器注册表（P1）

`assert_scan_evidence` 拆成按扫码对象类型注册的校验器：

```python
SCAN_VALIDATORS = {
  'location': _validate_location,
  'item': _validate_item,
  'batch': _validate_batch,
  'serial': _validate_serial,
  'hu': _validate_hu,
  'expiry': _validate_expiry,
  'asset': _validate_asset,   # P1
}
```

- 主流程只按 `scan_targets` 顺序遍历并调用校验器，不再按 task_kind 分支。
- 校验顺序与错误码保持不变（库位 → 物料 → 批次 → 序列号 → 容器 → 效期 → 冻结）。

## 7. 迁移与发布

### 7.1 迁移

- 文件名：`v<next>__task_kind_profile_mobile_fields.py`（基线 v455）。
- 内容：
  1. `ALTER TABLE task_kind_profiles ADD COLUMN` × 3（幂等检查 `column_exists`）。
  2. `UPDATE` 五个 WMS 移动 kind 的 seed。
  3. 校验：`mobile_enabled=1` 的行 `mobile_profile != 'none'`。
- P1 另起迁移：`v<next+>__asset_operation_kind.py`（枚举值 + seed + 回填）。

### 7.2 发布顺序（零行为变化）

1. 后端发：加列、seed、C1/C2 接口（旧前端不受影响）。
2. 前端发：provider 注册表 + `mobile=1` + 读 `execution`；删除常量（I1 达成）。
3. 打开 `ENABLE_PROFILE_DRIVEN_MOBILE`：后端启用 `mobile=1` 过滤；关闭时按旧参数行为。
4. 观察一个版本后删除旧 `task_kind` 兼容分支。

### 7.3 回滚

- 关开关即回退列表准入；数据库列保留（可空、有默认），不影响旧代码。
- 前端回退版本需保留常量一个版本作为兜底（该兜底不得进入后续版本）。

## 8. 验收

### 8.1 后端

- `mobile=1` 只返回 `mobile_enabled=1` 的 kind；`mobile=1 + task_kind` 为 AND。
- `/tasks/<id>/work` 的 `execution` 在 profile 缺失时返回安全默认。
- 未知 `mobile_profile`：确认返回 `mobile_profile_invalid`（409）。
- P1：资产任务经统一入口确认，`task_events` 写一条、`inventory_transactions` 零新增、`warehouse_tasks` 零新增。
- 迁移幂等：重复执行不报错、不重复改数据。

### 8.2 前端

- provider 选择：`wms_default` 渲染现有步骤；未知 profile 禁用确认。
- 常量清除门禁：`grep -r "MOBILE_TASK_KINDS" src/` 无结果。
- 回归：RF 列表五类 kind、断点恢复、离线队列、序列号重复步骤均通过既有 spec。

### 8.3 E2E

- 拣货单：列表 → 领取 → 扫码 → 确认，全链路不回归。
- 盘点（T16 完成后）：`wms_count` 出现在 `mobile=1` 列表并可执行。
- 资产（P1）：`asset_operation` 出现在列表，确认后设备位置投影更新、库存事务不变。

## 9. 分阶段交付

| 阶段 | 内容 | 完成标志 |
|---|---|---|
| P0-1 | 三个元数据列 + seed + C1/C2 契约 | 后端测试通过，旧前端无回归 |
| P0-2 | 前端 provider 注册表（仅 `wms_default`）+ 删常量 | grep 门禁通过，RF 回归通过 |
| P1-1 | `asset_operation` + `asset_result` + 统一确认路由 | 资产 E2E 通过 |
| P1-2 | `count_default`（T16 盘点最小闭环） | 盘点 E2E 通过 |
| P1-3 | 证据校验器注册表 | 序列号/批次/库位用例全绿 |
| P2 | `service_visit` / `acceptance` 按需接入 | 单独立项 |

## 10. 风险与对策

| 风险 | 对策 |
|---|---|
| profile 配置漂移（seed 与代码不一致） | 迁移内断言 + 单测读取真实 profile 校验取值域 |
| 旧前端仍传 `taskKinds` | 一个版本内兼容；开关关闭时行为不变 |
| 未知 profile 导致任务不可执行 | fail-closed + 列表侧过滤；运维告警「profile 未注册」 |
| 资产走统一入口后权限被绕过 | 复用 `tasks` 的权限/数据范围校验，确认前统一鉴权 |
| 数据迁移与其它会话 v45x 冲突 | 实施时取最大版本 +1，禁止改历史迁移 |

## 11. 待决事项

- `mobile_profile` 是否允许租户级覆盖（本期否）。
- `offline_allowed` 是否按 kind 细分（本期按 seed 固定）。
- `asset_operation` 是否作为第 14 值还是复用空 kind（本规范选第 14 值，保持 `task_kind` 为唯一判别器）。

## 12. 完成定义（DoD）

1. 前端无 kind 白名单常量，列表准入 100% 由 `mobile_enabled` 决定。
2. 新增可移动执行的作业类型，不需要改执行内核、列表页与确认路由。
3. 资产任务经统一入口确认，且库存事实零写入。
4. 全部不变式 I1–I6 有对应自动化测试或 grep 门禁。