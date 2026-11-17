# 前端 UI 逻辑下沉 — 实现细化（批次一 / 二）

> 状态：已实现（批次一 / 批次二，2026-11-17）
> 日期：2026-11-17
> 范围：全量前端审计（src/views 12、composables 54、services 49）后的落地批次
> 关联：`docs/specs/rule-center-ui-downshift/spec.md`（已完成的同构先例）

## 1. 二次核查结论（相对首轮审计报告的修正）

| # | 首轮说法 | 二次核查结果 | 对实现的影响 |
|---|---|---|---|
| 1 | 维度适用范围「后端未下发」 | `GET /permission-dimensions/meta` 已返回 `dimension_object_mappings`（`meta/api/permission_dimension_api.py:1640`）与 `normalizedForDimensionSelector`（同文件 `:1832`）；`PermissionConfigPanel.vue:264` 已在消费后者 | 不需要新接口，只需在同响应中加「资源 → 维度」反向索引字段 |
| 2 | 行级动作规则「只活在前端」 | 后端已强制 `is_system` 不可改删（`meta/api/enum_api.py:857-859`、`:904`）；前端 `actionPolicyService.js` 只是 UI 门控副本 | 优先级不变，但理由从「安全漏洞」改为「前后端判定不一致会产生 403 惊愕」，可放批次三 |
| 3 | 打印记录硬截断 100 条 | `/runs` 已支持 `limit`（1..200）/`offset`（`meta/api/print_api.py:616-618`），但 `total=offset+len(items)`（`:620`）是伪总数 | 不能用页码分页；改用「加载更多」；要页码必须后端补 COUNT |
| 4 | 作业/打印枚举「加一行即可」 | `ENUM_SOURCES` 是 yaml 白名单（`meta/api/meta_enum_api.py:76-82`），作业与打印枚举无对应 yaml | 需要静态枚举段，不是简单登记 |

## 2. 非目标

- 不改规则求值、权限判定语义；不新增数据表。
- 不动 `useMetaList` 主流程；不重构设计演示页 `ComponentComparison.vue`。
- 不下沉 `HandlingUnitSeal`（队列本地增删）与 `TaskInboxPanel`（小数据本地分组）。

## 3. 实现契约摘要（实现期只读本节）

```
批次一  维度适用范围 + 打印记录
后端 meta/api/permission_dimension_api.py  get_meta()（:1593）响应新增：
  normalizedForResource: { "<resource_type>": ["<dimension_code>", ...] }
  生成：遍历 dimension_object_mappings[].applies_to[].bo → bo 到 dimension_code 去重；
        再按 resource_types.yaml 的键补空数组 []；未声明资源不出现。
前端 ResourceActionMatrix.vue
  新增 prop dimensionsByResource（默认 {}）；applicableDimensions(rt)
  → props.dimensionsByResource[rt] || []；删除 APPLIES_TO_FALLBACK（:1315-1333）。
前端 PermissionConfigPanel.vue
  新增 computed dimensionsByResource = meta.normalizedForResource || {}，透传。
前端 components/print/PrintRunsDrawer.vue
  limit 100 → pageSize 50 + offset 累加 + hasMore + 「加载更多」；不改后端 total。

批次二  枚举/文案单真源
后端 meta/api/meta_enum_api.py
  ENUM_SOURCES 增加 engineering_change_type → (engineering_change.yaml, change_type)
  resolve_enum() 增加静态组：job_status / job_run_status / trigger_type /
    run_source / print_run_status / print_watermark / diff_line_type
  色调复用现有 color 字段（_sanitize_enum_items 白名单已含
    info/primary/warning/success/danger），不新增 tone 字段
后端 meta/api/meta_enum_api.py UI_LABELS（permission-matrix-schema 响应新增 ui_labels）
前端 新增 src/composables/useEnumOptions.js
  批量一次请求 /meta/enums/batch，模块级缓存；失败返回 []，渲染回退原值。
前端 删除本地表：
  src/utils/jobRunStatus.js（3 张）
  src/views/SystemManagement/JobSchedules.vue（JOB_STATUS_OPTIONS、TRIGGER_TYPE_OPTIONS）
  src/components/print/PrintRunsDrawer.vue（TRIGGER/WATERMARK/STATUS_LABELS）
  src/views/EngineeringChangeDetailPage.vue（CHANGE_TYPE_LABELS、LINE_TYPE_LABELS、
    LINE_TYPE_TAG_TYPES）
  src/components/meta/DiffView.vue（FIELD_LABELS 保留本地，LINE_TYPE_LABELS 删除）
  src/views/SystemManagement/constants/permissionConstants.ts（SOURCE_LABELS/
    SECTION_TITLES/BADGE_LABELS → ui_labels）

批次三（仅提纲，另行 spec → `docs/specs/row-level-available-actions/spec.md`）
  BO 列表响应逐行 available_actions: {edit, delete, reasons}；
  actionPolicyService.canPerformAction 改为读字段，本地规则保留一个版本周期兜底。
```

## 4. 批次一详细设计

### 4.1 后端反向索引

插入点：`get_meta()`（`permission_dimension_api.py:1593`）中，`dimension_object_mappings` 取回（`:1640`）之后。
`resource_types_data` 在 `:1663` 已加载，直接复用其键。

```python
def _build_resource_dimension_index(mappings, resource_types):
    """把 dimension → applies_to[].bo 反转为 resource_type → [dimension_code]。"""
    index = {}
    for mapping in mappings or []:
        code = mapping.get('dimension_code')
        if not code:
            continue
        for target in mapping.get('applies_to') or []:
            bo = target.get('bo')
            if not bo:
                continue
            bucket = index.setdefault(bo, [])
            if code not in bucket:
                bucket.append(code)
    # 资源类型全集补齐空数组，前端不再需要「未声明 = 全展示」的兜底
    for rt in resource_types or []:
        index.setdefault(rt, [])
    return index
```

响应位置：与 `normalizedForDimensionSelector`（`:1832`）同级，键名 `normalizedForResource`。

不复用 `normalizedForDimensionSelector`：它是给维度选择器的扁平列表，不含资源维度，反推会丢信息。

### 4.2 前端 ResourceActionMatrix

- props 增补（props 定义区 `:702` 附近）：

```ts
dimensionsByResource?: Record<string, string[]>
```

- 替换（`:1315-1333` 整段删除）：

```ts
function applicableDimensions(resourceType: string) {
  return props.dimensionsByResource[resourceType] || []
}
```

- 模板 `:248` 调用点不变。
- 行为变化：`menu` / `enum_type` 等未声明资源由「展示全部维度」变为「不展示范围列」，与文件原注释一致，需在验收里确认这三列符合预期。

### 4.3 打印记录「加载更多」

现状：`PrintRunsDrawer.vue:131` 一次 `limit: 100`，超出不可见。

改法：

```js
const PAGE_SIZE = 50
const offset = ref(0)
const hasMore = ref(false)

async function load(reset = false) {
  if (reset) { offset.value = 0; runs.value = [] }
  const response = await fetchRuns({
    bo_code: props.boCode, doc_id: props.docId,
    limit: PAGE_SIZE, offset: offset.value,
  })
  const items = response.success ? (response.data || []) : []
  runs.value = reset ? items : runs.value.concat(items)
  offset.value += items.length
  hasMore.value = items.length === PAGE_SIZE
}
```

抽屉打开时 `load(true)`；底部 `v-if="hasMore"` 的「加载更多」按钮。

不改后端 `total`（`:620` 的 `total=offset+len(items)` 不是真实总数）；若产品要求页码，另提后端补 `print_repository.count_runs(bo_code, doc_id)`。

## 5. 批次二详细设计

### 5.1 枚举 key 与来源

| key | 来源 | 消费方 |
|---|---|---|
| `engineering_change_type` | `engineering_change.yaml` 的 `change_type` | `EngineeringChangeDetailPage.vue:273` |
| `diff_line_type` | 静态，含 color | `DiffView.vue:127`、`EngineeringChangeDetailPage.vue:279-280` |
| `job_status` | 静态（active/paused） | `JobSchedules.vue:317` |
| `job_run_status` | 静态 9 状态 + color | `jobRunStatus.js:11-34` |
| `trigger_type` | 静态（cron/interval/once） | `jobRunStatus.js:37`、`JobSchedules.vue:322` |
| `run_source` | 静态 7 值 | `jobRunStatus.js:44` |
| `print_run_status` | 静态（running/succeeded/failed） | `PrintRunsDrawer.vue:111` |
| `print_watermark` | 静态（NONE/PREVIEW/DRAFT/REPRINT） | `PrintRunsDrawer.vue:105` |

静态组放进 `resolve_enum()` 的分支，与现有 `permission_level` / `hierarchy_level`（`meta_enum_api.py:167-170`）同构。

色调不新增字段：`_sanitize_enum_items()`（`:180-189`）已把 `color` 白名单限定为
`success/warning/danger/info/primary`，而 `jobRunStatus.js` 现有 tone 恰好全部落在此集合内，
数据里直接用 `color` 承载即可，前端 `toneOf()` 读 `color`。

`FIELD_LABELS` 属字段级展示名，不在本次范围。

### 5.2 通用 composable

新建 `src/composables/useEnumOptions.js`：

- `useEnumOptions(['job_status', 'trigger_type'])` 返回 `{ options, labelOf, toneOf }`；
- 模块级 `Map` 缓存 + 单飞（pending promise 去重），避免每页重复请求；
- 请求失败或返回空 → `options` 为空数组，`labelOf(v)` 回退 `v`，与现有 `LABELS[k] || k` 行为一致；
- 注意后端 batch 对未知 name 是「跳过不返回该 key」（`meta_enum_api.py:210-211`），不是返回空数组，
  composable 必须按「key 缺失 = 空列表」处理，不能假设每个请求的 key 都存在；
- 不做 localStorage 持久化（枚举随版本变化，缓存只在内存）。

### 5.3 权限 UI 文案

`GET /meta/permission-matrix-schema`（`meta_enum_api.py:229`）响应加 `ui_labels`：

```python
UI_LABELS = {
    "source": {"auto": "跟随菜单", "include": "单独授予", "exclude": "排除", "none": ""},
    "section_titles": {"actionGroups": "功能权限", "detailedPermissions": "详细权限",
                       "dataScope": "数据约束", "dataScopeHint": "建议为此菜单配置"},
    "badge": {"capability": "权限", "hasDataScope": "有数据范围", "denied": "禁止"},
}
```

`permissionConstants.ts` 保留类型与 `getSourceLabel()` 签名，内部改读 store 缓存（`usePermissionMeta` 已加载该响应），删除三张常量表。

## 6. 接口契约

```
GET /api/v2/permission-dimensions/meta
  + normalizedForResource: { [resource_type]: string[] }

GET /api/v2/meta/enums/batch?names=job_status,job_run_status,trigger_type,...
  data: { [key]: [{ value, label, color? }] }

GET /api/v2/meta/permission-matrix-schema
  + ui_labels: { source, section_titles, badge }
```

均为响应新增键，无破坏性变更。

## 7. 测试与验证

后端：

- `python d:\filework\test.py --file meta/tests/test_permission_dimension_api.py`（补 `normalizedForResource` 用例：已知 BO 有值、未声明资源为 `[]`）
- `python d:\filework\test.py --file meta/tests/test_print_api.py`
- `python d:\filework\test.py --file meta/tests/api/test_meta_enum_api.py`（覆盖 `/enums/batch` 与 `permission-matrix-schema`，新增 `ui_labels` 不得破坏既有断言）
- `python d:\filework\test.py --file meta/tests/api/test_meta_enum_batch.py`（新增枚举 key 的批量返回）

前端：

- `npx vitest run src/views/SystemManagement/components/__tests__/ResourceActionMatrix.spec.js`
- `npx vitest run src/views/SystemManagement/components/__tests__/ResourceActionMatrix.tree.spec.js`
- `npm run build`

验收（构建后手工）：

1. 权限集详情 → 功能权限矩阵：`menu`/`enum_type` 行不再出现范围列；product/version/domain/sub_domain/service_module/business_object 列与改前一致。
2. 打印记录超过 50 条时可「加载更多」，末尾无重复/漏行。
3. 作业调度页状态/触发方式下拉文案无变化；打印记录触发/水印/状态文案无变化。
4. 变更单详情与 Diff 视图的行类型标签/颜色无变化。

## 8. 风险与回滚

- **发布顺序**：后端必须先于前端上线，否则 `dimensionsByResource` 为 `{}`，所有资源范围列消失。建议同一次发布，后端字段先行。
- 枚举端点失败：前端显示原值，不阻断页面；已按此设计。
- 打印分页改为「加载更多」属交互变更，需产品确认；如需页码，追加后端 COUNT。
- 回滚：全部为响应字段与前端常量增删，无 DDL，按文件 `git revert`。

## 9. 待确认

1. 打印记录是否接受「加载更多」而非页码分页？
2. `menu` / `enum_type` 等资源隐藏范围列是否符合当前业务预期（原 fallback 是「展示全部」）？
3. 批次三（行级 `available_actions`）是否本轮一起做，还是单独评审？

## 10. 业界对照与设计确认

调研 Salesforce User Interface API、Oracle Fusion Cloud Applications REST、SAP Fiori Elements / OData V4 后的结论：

| 本方案 | 业界对应 | 结论 |
|---|---|---|
| 行级 `available_actions`（批次三） | Salesforce `UserRecordAccess.HasEditAccess / HasDeleteAccess / HasReadAccess`，按「用户 × 记录」由服务端计算 | 确认是主流做法；`UserEntityAccess.IsEditable/IsDeletable` 为对象级，正好对应我们的 `ActionPolicy`（对象级）+ 行级两层 |
| 前端按插槽渲染、不做本地推断 | Salesforce UI API 明确「checks field-level security settings, sharing settings, and perms」后才返回 UI 数据 | 确认「后端算能力、前端只渲染」是平台级标准 |
| 枚举/标签由 `GET /meta/enums/batch` 下发 | Oracle Fusion Common Lookups（`LookupType` + `Meaning`）；Salesforce UI API Picklist `label` / `validFor`；OData `Common.Label` | 确认标签与依赖关系都属服务端元数据，前端不应各自维护 |
| `normalizedForResource` 由后端派生 | OData V4 `Capabilities.InsertRestrictions / UpdateRestrictions / DeleteRestrictions` 由服务端 `$metadata` 声明 | 确认「资源能力矩阵」应服务端声明 |
| 未声明资源不展示范围列 | OData 未声明 restriction 即无该能力；SAP 官方明确「annotation 应维护在后端，前端覆盖会产生漂移和重命名后报错」 | 确认隐藏而非「默认全展示」；同时确认前端保留副本的长期风险 |

由此回答 §9 的三问：

1. **打印记录**：Salesforce/OData 列表分页主流是服务端游标（`nextPageUrl`），不要求总数。保持「加载更多」即可，页码分页非必需。
2. **`menu` / `enum_type` 隐藏范围列**：符合业界语义（无声明 = 不适用）。上线时需在后端字段说明中写清「缺失 ≠ 拒绝」。
3. **批次三**：由「可选」调整为**应做**——行级能力标志是 Salesforce 的基线能力，长期靠前端推断会与后端 403 脱节。

## 11. 审批

确认 §3 契约与 §4/§5 设计后执行；顺序：批次一（s1 后端 → s2 前端 → s3 打印）→ 批次二（s4 枚举后端 → s5 前端收编 → s6 权限文案）→ 回归。
