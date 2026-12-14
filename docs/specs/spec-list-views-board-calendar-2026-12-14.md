# 列表视图模式（看板 / 日历）通用组件 spec

- 版本：v0.1（2026-12-14）
- 范围：`ui_view_config.list.views` 文法 + 前端 `Display As` 视图切换 + 两个通用视图组件
- 落地需求：HCM 招聘 B2 §5.3 的 ② 申请 stage 看板、③ 面试日历（`spec-hcm-recruiting-b2-2026-12-13.md` §5.3）
- 前置结论：平台当前只有 `object_list` / `multi_object_hub` / `report` / `worklist` 四种页面形态，无看板/日历组件，也无对应 `page_type`；本 spec **不新增 page_type**，把视图模式做成列表页的呈现层。

## §1 背景与目标

### 1.1 现状

| 层 | 现状 |
|---|---|
| 页面形态 | `src/router/pageRegistry.js` 的 `PAGE_TYPE` 仅 4 种；自动菜单 `menu_auto_generator` 只产出 `object_list` / `multi_object_hub` |
| 列表渲染 | `MetaListPage` → `MetaListTableView`（表格）/ `MetaListCardView`（窄屏卡片），无第三种呈现 |
| 元数据 | `UIListViewConfig`（`meta/core/models_ui_config.py`）已有 columns / actions / markers / variants / criticality / renderer，无 `views` |
| 取数 | 前端 `useMetaList` 统一走 `/api/v2/bo/<type>`；后端已做行级动作可用性（`_attach_inline_actions`）、行标记（`_attach_list_markers`）、PII 掩码（`mask_records`）、UI 计算列 |

### 1.2 头部产品结论（调研摘要）

- Salesforce Lightning：看板是 list view 的 `Display As` 视图（Table / Split / Kanban），**不是新页面**；分组字段必须是 picklist，列 = 枚举值，卡片字段可配，拖拽即改字段。
- SAP Fiori：List Report 的 table/chart 是同一 floorplan 内可切换的视图；Planning Calendar 提供 日/周/月 粒度 + Today + locale 首日。
- ServiceNow：日历可视化只声明「表 + 条件 + 日期范围 + 过滤」，取数完全声明式。
- Workday：招聘用「阶段漏斗 + List/Grid」而非拖拽看板。

结论：**视图 = 呈现层，取数/筛选/权限/动作/掩码只有一份**。这是本 spec 的核心约束。

### 1.3 目标

1. `ui_view_config.list` 可声明 `views`（table / board / calendar）与 `default_view`。
2. 列表页右上角出现 `Display As` 切换；未声明 `views` 的对象**零变化**（DOM、请求、行为完全不变）。
3. 看板与日历复用同一份列表数据、筛选条、行级动作可用性与 PII 掩码。
4. 招聘 ②③ 只需在 `job_application.yaml` / `interview.yaml` 增加声明，不改任何页面代码。

### 1.4 不做（本期）

- 不做新 `page_type`、不改菜单生成器、不做独立看板/日历路由。
- 不做看板无限滚动 / 后端 `group_by` 聚合接口（一次拉取 + 前端分组）。
- 不做日历拖拽改期（改期仍走 `interview.reschedule` 动作，入口在详情/动作菜单）。
- 不做视图级服务端持久化（命名视图复用既有 `useListViewPresets` 本地存储）。
- 不做甘特图 / 时间线 / 分屏（Split）视图。

## §2 视图模型与元数据文法

### 2.1 YAML 声明

```yaml
ui_view_config:
  list:
    views:
      default: table            # 可选，缺省 table；必须出现在 enabled 中
      enabled: [table, board, calendar]   # 可选，缺省 [table]
      board:
        group_field: stage      # 必填；必须是枚举字段（列顺序 = enum_value.sort_order）
        column_order: []        # 可选；仅覆盖枚举 sort_order，不是第二份顺序定义
        card_fields: [candidate_id, applied_at, stage_entered_at]  # 必须是 list.columns 的 key
        move_action: move_stage     # 可选；必须是 list.actions 的 id（不新声明动作）
        move_field: to_stage        # 可选；缺省从 action input_schema 的唯一枚举参数推导
        collapsed_columns: [REJECTED, WITHDRAWN]   # 可选；仅布局（不参与业务判定）
      calendar:
        date_field: scheduled_start   # 必填；datetime
        end_field: scheduled_end      # 可选；datetime，用于区间长度
        title_field: application_id   # 可选；缺省 display_name_field
        default_view: month           # month | week，缺省 month
        filter_fields: [interviewer_id]   # 可选；必须是 list.filters 的既有 key
        page_size: null               # 可选；缺省 list.pageSize，上限复用 BO 查询既有上限
```

### 2.2 校验规则（ui-config lint，硬失败）

| 规则 | 断言 |
|---|---|
| V1 | `views.enabled` 只允许 `table / board / calendar`，且 `default` ∈ `enabled` |
| V2 | `board.group_field` 必须是该对象字段且 `enum_type` 非空；列顺序 SSOT = `enum_value.sort_order`，`column_order` 仅覆盖 |
| V3 | `board.card_fields` 每项必须是 `list.columns` 的既有 key（复用列 title/renderer/format），否则整条 `board` 声明忽略并告警 |
| V4 | `board.move_action` 必须命中 `list.actions` 的既有 `id`；其 `action_ref` 需在 `action_runtime` 注册，`input_schema` 含枚举参数（缺省据此推导 `move_field`） |
| V5 | `calendar.date_field` / `end_field` 必须是 `datetime` 字段 |
| V6 | `calendar.filter_fields` 每项必须是 `list.filters` 的既有 key（筛选 SSOT 在 `filterable` 列） |
| V7 | `collapsed_columns` 每个值必须 ∈ `group_field` 的枚举值（仅布局语义，不得被动作可用性逻辑引用） |

校验失败只降级该视图（回退 table），**不得导致对象整体加载失败**（与 `visible_when` / `criticality` 的加载期降级口径一致）。

### 2.3 视图状态（URL）

| 参数 | 示例 | 说明 |
|---|---|---|
| `view` | `board` | 当前视图；缺省取 `views.default` |
| `anchor` | `2026-12` | 日历锚点（月/周起始），非法值回落当前时间 |
| 既有参数 | `page/page_size/filters/sort` | table 视图语义不变；board/calendar 复用 `filters`，忽略分页 |

视图状态由 `useListViewMode` 统一读写，复用 N3c 的 URL 深链与失效自愈机制。

## §3 后端改动

| # | 文件 | 改动 |
|---|---|---|
| 1 | `meta/core/models_ui_config.py` | 新增 typed dataclass `UIListViewsConfig` / `UIBoardViewConfig` / `UICalendarViewConfig`，由 `UIListViewConfig.views` 引用（与 `UIListViewColumn` 同风格，不用裸 dict 透传） |
| 2 | `meta/core/yaml_loader.py` | `parse_list_view` 解析为上述结构；缺键/类型不符 → 该视图置空 + 告警（降级不失败） |
| 3 | ui-config lint | 新增 §2.2 的 V1–V7 校验，挂到既有 ui-config lint 入口（`meta/tests/api/test_lint_ui_config.py` 覆盖） |
| 4 | `meta/api/meta_api.py` | list 序列化追加 `views`（无声明时不输出该键）；看板动作从 `list.actions` + `action_runtime.input_schema` 派生 `move = {action, action_ref, field, id_field}`，不再新增 DSL |

**不改**：数据 API（`/api/v2/bo/<type>`）、动作 API、权限、掩码、菜单、迁移。视图不产生新表、新列、新接口。

## §4 前端组件契约

### 4.1 组件拆分

| 组件 | 职责 | 复用 |
|---|---|---|
| `MetaListViewSwitcher.vue` | 渲染 `Display As` 下拉 / 分段控件（仅 `views.enabled.length > 1` 时出现） | `useListViewMode` |
| `MetaBoardView.vue` | 按 `group_field` 分列渲染卡片；列计数；可选拖拽 | 列表 `data`、`handleBusinessKeyClick`、`boService.executeAction` |
| `MetaCalendarView.vue` | 月/周网格；按 `date_field` 落格；点格进详情 | 列表 `data`、筛选写回 `filters` |
| `useListViewMode.js` | 视图状态（view / anchor）+ URL 同步 + 能力判定（无声明 → 恒 table） | `router`、`route` |
| `listViewService.js` | 纯函数：解析 views、列顺序/卡片字段派生、日历网格与落格 | 无（不请求/不脱敏） |

`MetaListPage` 只在 `hasViews` 为真时挂载切换器与两个视图组件；否则走原分支（零回归红线）。

### 4.2 Props / Events

```js
// MetaBoardView
props: {
  objectType: String,
  columns: Array,        // 列定义 [{value, label, order}]（来自枚举 + column_order）
  rows: Array,           // 已掩码的列表行
  cardFields: Array,     // [{prop, label, enum_values}]（引用 list.columns）
  groupField: String,
  move: Object|null,     // {action, field, idField?} 由后端从 list.actions + action_runtime 派生
  collapsed: Array,
  rowKey: String,
  loading: Boolean,
  total: Number
}
emits: ['card-click', 'move', 'column-collapse']

// MetaCalendarView
props: {
  rows: Array,
  dateField: String,
  endField: String,
  titleField: String,
  defaultView: String,   // month | week
  anchor: String,        // 'YYYY-MM'（也接受 'YYYY-MM-DD'）
  filterFields: Array,   // 引用既有可筛选列/筛选定义
  filters: Object,
  rowKey: String,
  loading: Boolean
}
emits: ['event-click', 'anchor-change', 'view-change', 'filter-change']
```

### 4.3 行为约束

| 约束 | 说明 |
|---|---|
| B1 单份数据 | board/calendar 消费 `useMetaList.data` 的同一份行；切换视图**不重新请求**（除非筛选变化） |
| B2 掩码 | 卡片/事件标题直接使用后端已掩码的值；前端不得再脱敏，也不得自行拼接未下发字段 |
| B3 拖拽 = 动作 | 目标列值写入 `move_field`（缺省由 action `input_schema` 推导）→ `boService.executeAction(<list.actions 中的动作 id>, row.id, {...})`；成功 `message.success` + 局部更新该行 `group_field`；失败卡片回滚原位 + `message.error` |
| B4 无障碍等价入口 | 卡片提供「移动到…」菜单（同一动作 id），键盘可完成同样操作；拖拽仅作为增强 |
| B5 计数 | 列头计数 = 当前已加载行按 `group_field` 分组计数；加载被截断时显示「已加载 N 条 / 请收窄筛选」 |
| B6 上限 | 非 table 视图 `page_size` 缺省 = `list.pageSize`，上限复用 BO 查询既有上限（不新增魔数）；`total > rows.length` 时视图顶部提示收窄筛选，不静默丢数据 |
| B7 空态 | 无数据 → 复用现有空态组件文案；错误 → 复用 `loadList` 的错误提示，不新增错误通道 |
| B8 日历筛选 | `filter_fields` 渲染为顶栏选择器，写回 `filters` 并触发 `loadList`（与表格筛选同源）；日期区间不写 `filters`，由 `date_field` 按锚点区间前端过滤 |
| B9 详情 | `card-click` / `event-click` → `handleBusinessKeyClick` 同一跳转（`resolveDetailPath` / 抽屉），不新开路由 |
| B10 命名视图 | `views` 与 `useListViewPresets` 正交：命名视图只保存 columns/filters/sort，不保存 view（避免看板被表格预设覆盖） |
| B11 呈现不判业务 | 折叠 / 置灰 / 可拖拽只消费后端 `_available_actions` 与枚举值，前端不维护状态白名单（禁止双源） |
| B12 只引用不重定义 | 视图配置中的动作、列、筛选、枚举顺序一律引用既有元数据；出现「重新定义」视为缺陷 |

## §5 招聘 ②③ 落地

### 5.1 申请看板（`job_application.yaml`）

```yaml
ui_view_config:
  list:
    views:
      default: board
      enabled: [table, board]
      board:
        group_field: stage
        card_fields: [candidate_id, requisition_id, applied_at, stage_entered_at]
        move_action: move_stage        # 引用 list.actions 的既有动作 id
        collapsed_columns: [REJECTED, WITHDRAWN]   # 仅布局折叠，不参与业务判定
```

- 列 = `job_application_stage` 枚举值（启用，非软删）：`APPLIED / SCREENING / INTERVIEW / OFFER / ACCEPTED / HIRED / REJECTED / WITHDRAWN`；顺序取 `enum_value.sort_order`，终态列仅**布局折叠**。
- 卡片手机号：`candidate_id` 列若使用 FK 展示值，其展示字段由列 `display_field` 决定；**号码级掩码以 `mask_records` 下发的值为准**（L3 `last4`），揭示仍只走既有 PII 揭示组件与 `pii_reveal_*` 策略。
- 拖拽写路径：`job_application.move_stage`（`application_ids` + `to_stage`，version CAS）。
  - 合法目标阶段由后端 `RECRUITING_STAGE_TRANSITION_INVALID` 判定；前端不做阶段白名单（避免双源）。
  - 失败（409 `RECRUITING_STAGE_VERSION_CONFLICT` / 终态回退）→ 卡片回滚 + 错误提示，不重试。
- 只读约束：`job_application` 为 `read_only` BO，看板仅通过 action 写；不新增 CRUD。

### 5.2 面试日历（`interview.yaml`）

```yaml
ui_view_config:
  list:
    views:
      default: calendar
      enabled: [table, calendar]
      calendar:
        date_field: scheduled_start
        end_field: scheduled_end
        title_field: application_id
        default_view: month
        filter_fields: [interviewer_id]
```

- 格内事件 = 一场面试（一行 = 一轮，`UNIQUE(application_id, round_no)`）；标题展示 `application_id` 的展示值 + `round_no`。
- 按面试官过滤：`interviewer_id` 是既有可筛选列（`_column('interview','interviewer_id').filterable == true` 已有契约测试），日历顶栏复用该筛选。
- 点击事件 → 详情（面试详情含 `submit_feedback` / `close` / `reschedule` 动作入口）；本期不做拖拽改期。
- 置灰口径：按行内联的 `_available_actions` 判定（`interview` 已声明 `list.actions`：`schedule/reschedule/submit_feedback/close`，不可用即置灰），前端不自行判 `status` 终态；不新增接口。

## §6 验收

| ID | 场景 | 断言 | 测试 |
|---|---|---|---|
| A-1 | 未声明 `views` | ui-config 无 `views` 键；列表请求/DOM 与改造前一致 | `test_ui_meta_list_views.py`、`listViews.spec.js` |
| A-2 | 声明非法 `views` | V1–V6 逐条报错；非法视图降级为 table 且对象可加载 | `test_lint_ui_config.py` 新增用例 |
| A-3 | 看板列与计数 | 列顺序 = 枚举定义（终态折叠）；计数与行数一致 | `boardView.spec.js` |
| A-4 | 拖拽成功/失败 | 成功更新本地 `stage`；409 时卡片回滚 + 错误提示 | `boardView.spec.js` |
| A-5 | 无障碍等价 | 「移动到…」菜单可完成与拖拽相同的动作调用 | `boardView.spec.js` |
| A-6 | 日历落格与筛选 | 事件按 `scheduled_start` 落格；`interviewer_id` 筛选写回 `filters` | `calendarView.spec.js` |
| A-7 | URL 深链 | `?view=board&group=stage` / `?view=calendar&anchor=2026-12` 恢复视图；非法值回落默认 | `listViews.spec.js` |
| A-8 | 截断提示 | `total > rows.length` 时显示收窄提示，不静默丢弃 | `boardView.spec.js` |
| A-9 | 招聘契约 | `job_application` 看板 / `interview` 日历声明正确；`move_action` 引用 `list.actions` 既有 id | `test_recruiting_ui_contracts.py` |
| A-10 | PII | 看板卡片值 = 列表掩码后的值，无前端二次脱敏 | `boardView.spec.js`（断言不调用 mask 工具） |
| A-11 | 只引用不重定义 | `views` 中出现的 action id / column key / filter key / 枚举顺序全部命中既有元数据，任何自定义项直接失败 | `test_ui_meta_list_views.py` |

## §7 里程碑

| # | 范围 | 文件 | 验收 |
|---|---|---|---|
| T1 | 元数据文法 + lint | `models_ui_config.py`、`yaml_loader.py`、ui-config lint | A-1 / A-2 |
| T2 | ui-meta 下发 | `meta_api.py` 列表序列化 | A-1 |
| T3 | 视图切换 + 状态 | `MetaListViewSwitcher.vue`、`useListViewMode.js`、`MetaListPage` 挂载、`metaTransformService` 透传 | A-7 |
| T4 | 看板 | `MetaBoardView.vue` | A-3 / A-4 / A-5 / A-8 / A-10 |
| T5 | 日历 | `MetaCalendarView.vue` | A-6 |
| T6 | 招聘声明 + 契约 | `job_application.yaml`、`interview.yaml`、`test_recruiting_ui_contracts.py` | A-9 |

顺序：T1 → T2 → T3 →（T4 / T5 可并行）→ T6。

## §8 守卫与风险

| 项 | 说明 |
|---|---|
| 零回归 | 未声明 `views` 的对象不得出现切换器、不得多请求；`list.views` 缺省为空 ⇒ 现有 165+ 对象的响应与 DOM 不变 |
| PII | 看板/日历只消费已掩码行；新增断言防止前端二次脱敏或拼接未下发字段 |
| 样式守卫 | 新组件样式走既有 token（`src/styles/yon-ep.scss`），不引入新色值 |
| 性能 | 看板/日历一次拉取 ≤ 200 行；`count_children`/计算列沿用批量口径；不新增 N+1 |
| 双源风险 | 阶段合法目标只由后端动作判定；前端不维护阶段白名单 |
| 单一事实源 | 列顺序取 `enum_value.sort_order`；动作取 `list.actions`；筛选取 `list.filters`；列取 `list.columns`；目标字段取 action `input_schema` |
| 呈现层边界 | 折叠/置灰/拖拽可用性一律消费后端 `_available_actions`，前端不维护状态白名单 |
| 回退 | 删除 YAML 的 `views` 声明即回到纯表格，无数据迁移、无表结构变更 |

## §9 关联

- 招聘 B2 主 spec：`docs/specs/spec-hcm-recruiting-b2-2026-12-13.md` §5.3（②③）
- UI pattern 调研：头部产品（SAP Fiori List Report / Planning Calendar、Salesforce Display As / Kanban、ServiceNow 日历可视化、Workday Recruiter Hub）
- 既有能力复用：`_attach_inline_actions`（行动作可用性）、`mask_records`（PII 掩码）、`useListViewPresets`（命名视图）、`resolveDetailPath`（详情跳转）、`cellRenderers`（`countdown` / `pii`）
