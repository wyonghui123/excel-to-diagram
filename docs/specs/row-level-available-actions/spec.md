# 行级 available_actions 下沉（批次三）— 实现细化

> 状态：已实现（2026-11-17，见 `tasks.md`）
> 日期：2026-11-17
> 关联：`docs/specs/frontend-ui-downshift/spec.md` §3 批次三、§10 业界对照
> 结论先行：批次三不是「从零下沉」，行级判定已于 B1-2 通过 `POST /actions/evaluate` 落地；
> 本次要做的是**消除列表页额外 RTT、补齐后端唯一欠缺的「系统内置行」规则、前端规则收口**。

## 1. 现状核查（相对批次一 spec 的修正）

| # | 批次一 spec 的说法 | 实际代码 | 对实现的影响 |
|---|---|---|---|
| 1 | 行级动作规则「只活在前端」 | 后端已有 `ActionPolicy.evaluate_batch`（`meta/services/action_policy.py:395`）与 `POST /bo/<object_type>/actions/evaluate`（`meta/api/bo_api.py:1054`），前端 `useBatchActions.js`、`useMetaList.refreshActionAvailability()`（`src/composables/useMetaList.js:1124`）已在消费 | 不需要新判定引擎；只需要把结果**内联进列表响应** |
| 2 | 前端 `canPerformAction` 是唯一判定点 | 列表每次加载后固定触发一次 evaluate（`useMetaList.js:581`），是列表页的额外 RTT；`actionPolicyService.canPerformAction` 仍保留行级本地规则（`src/services/actionPolicyService.js`） | 本次目标 = 1 次请求拿到列表 + 行能力；本地规则降级为兜底一个版本 |
| 3 | 后端已覆盖全部行级规则 | 后端 `ActionPolicy` 只覆盖对象级 `mutability`（`action_policy.py:213-268`），**不含** `is_system` / `system_value` / `enum_type.category=system` 行规则；这些只在前端 | 必须补 `system_record` reason，否则前端删掉本地规则会放开系统行 |
| 4 | 需要新增 reason 体系 | 后端 reason 已有四个常量：`unsupported / readonly_object / no_permission / precondition_false`（`action_policy.py:19-22`） | 新增第 5 个 `system_record`，与现有结构同构 |

## 2. 非目标

- 不改 `ActionPolicy` 的对象级语义与 fail-closed 策略。
- 不删除 `POST /actions/evaluate`：跨页/未加载行/批量选择仍需要它。
- 不改按钮布局、tooltip 交互与 `useBatchActions` 的选择集逻辑。
- 不做动作级 i18n 或动作图标下发。

## 3. 实现契约摘要（实现期只读本节）

```
后端 GET /api/v2/bo/<object_type>（bo_api.query_bo，:1216）
  items[*].available_actions = {
    "<action_id>": { "enabled": bool, "reason": "<code>", "required_permission": "<code|''>" }
  }
  生成时机：mask_records 之后、ok() 之前（两条分支：:1289 list / :1311 dict.items）
  动作集合：ui_view_config.list.actions 中「行级动作」
            position ∈ {row, inline} 或 id ∈ {edit, delete, view, detail}
  行级覆盖：is_system / system_value / enum_type.category=system
            → 仅把 edit、delete 由 enabled=true 覆盖为 false + reason="system_record"
  失败策略：整段 try/except → 不写该字段（列表照常 200），逐行不抛错

前端 useMetaList.loadList（:551-581）
  行内 ≥1 条带 available_actions → actionAvailability = 行内归并，跳过 refreshActionAvailability()
  行内全缺失（旧后端）→ 维持现状调用 evaluate（兼容一个版本）

前端 actionPolicyService.canPerformAction(action, row, ctx)
  row.available_actions[key] 命中 → { allowed: !!enabled, reason: reason || '' }
  未命中 → 现有本地规则（保留，下一版本删除）

不变：useBatchActions / filterByRowPolicy / MetaListPage.canDelete 签名
```

## 4. 后端详细设计

### 4.1 新模块 `meta/services/row_action_availability.py`

```python
ROW_ACTION_POSITIONS = {"row", "inline"}
ROW_ACTION_IDS = {"edit", "delete", "view", "detail"}
SYSTEM_ROW_REASON = "system_record"
MAX_ROW_ACTIONS = 8


def collect_row_actions(meta_obj) -> list[dict]:
    """取 list.actions 中的行级动作，id/key 归一化小写并去重。"""
    # 与 ActionPolicy 读取 ui_view_config / list_config 两条路径保持一致


def is_system_record(object_type: str, record: dict) -> bool:
    """系统内置行：is_system / system_value / enum_type.category == 'system'。"""


def attach_available_actions(meta_obj, items, *, permission_checker,
                             condition_evaluator, data_source) -> None:
    """就地写入 items[*]['available_actions']；任何异常只记日志，不抛。

    步骤：
    1) ids = [item['id'] for item in items if item.get('id') is not None]
    2) actions = collect_row_actions(meta_obj)[:MAX_ROW_ACTIONS]
    3) 无 ids 或无 actions → 直接 return（不写字段，前端回退）
    4) records = load records by id（一次 IN 查询；复用 bo_api._load_eval_records 同款）
    5) verdicts = create_action_policy(meta_obj).evaluate_batch(ids, actions, ...)
    6) 逐行：verdicts[id] 深拷贝；若 is_system_record(...) → edit/delete 单调关闭为
       {"enabled": False, "reason": "system_record", "required_permission": 原值}
    7) item['available_actions'] = 该行 verdict 字典
    """
```

约束：

- **单调性**：`system_record` 只允许 true→false，不允许把 `no_permission` / `readonly_object` 改写为 `system_record`（保留更具体原因）。
- **不逐行查询**：一次 `id__in`；列表最大 200 行、动作 ≤8，最坏 200×8 次纯内存计算。
- **复用**：`evaluate_batch`、`create_action_policy`、permission/condition 注入方式与 `bo_api.py:1002-1051` 完全相同，禁止另写权限判定。

### 4.2 `bo_api.query_bo` 接入

`bo_api.py:1289`（list 分支）与 `:1311`（dict.items 分支）各插入一次，位置在 `mask_records` 之后：

```python
_attach_inline_actions(object_type, raw_data)   # 内部 try/except + logger.warning
```

`_attach_inline_actions`：

```python
meta_obj = registry.get(object_type)
if meta_obj is None:
    return
attach_available_actions(
    meta_obj, items,
    permission_checker=_eval_permission_checker(current_user_id),
    condition_evaluator=_eval_condition_evaluator(),
    data_source=...,
)
```

- `current_user_id` 取 `g.current_user` 的 id（无登录/测试环境 → 直接 return，不写字段）。
- `audit_log` 等非持久资源若无 `id` 或 `list.actions` 只有 toolbar → 自然跳过。
- 批量 evaluate 接口（`:1054`）**保持不变**，作为跨页/批量/旧前端兼容通道。

## 5. 前端详细设计

### 5.1 `useMetaList.loadList`

在 `:551-581` 成功分支内：

```js
const inline = _extractInlineAvailability(data.value) // { [id]: available_actions } | null
if (inline) {
  actionAvailability.value = inline
} else {
  void refreshActionAvailability()   // 旧后端兼容
}
```

- `_extractInlineAvailability`：只要有一行含对象型 `available_actions` 即视为可用；id 统一 `String(row.id)`。
- `refreshActionAvailability`（`:1124`）与 `actionAvailability` 的消费方（`getRowActions`）签名不变。
- 新建行（`_isNew`）不在响应里，仍由本地规则处理，行为不变。

**实施期核对结论（2026-11-17 读码）**：

1. 后端只评估 `ui_view_config.list.actions` 中声明的行级动作；`create/import/export/batch_*` 由 `view_config_service._merge_default_actions` 注入且都是 toolbar/batch，天然被过滤掉。没有声明行级动作的对象不写字段 → 前端回退，行为不变。
2. 前端 `rowActions` 会排除 `view/detail/edit/update`（`useMetaList.js:1299`），父组件还可通过 `extraRowActions` 注入后端不认识的行动作。因此**不能**把「本行没有该动作的 verdict」当成拒绝：`getRowActions` 内改为「verdict 命中 → 用后端结论；未命中 → 沿用 `_checkPermission` 本地兜底」，与 R4「缺失 ≠ 拒绝」一致。
3. `MetaListPage.canDelete` 走 `actionPolicyService.canPerformAction({key:'delete'}, row, ctx)`，字段存在时自动获得后端 `system_record/readonly_object` 结论；字段缺失时仍走本地规则。

### 5.2 `actionPolicyService.canPerformAction`

```js
export function canPerformAction(action, row, ctx = {}) {
  const key = String(action?.id || action || '').toLowerCase()
  const verdict = row?.available_actions?.[key]
  if (verdict) {
    return { allowed: !!verdict.enabled, reason: verdict.reason || '' }
  }
  // [兼容期] 旧本地规则，保留一个版本周期
  return _legacyCanPerformAction(action, row, ctx)
}
```

- `_legacyCanPerformAction` = 现有函数体原样改名；`filterByRowPolicy` 不改。
- `enabled` → `allowed` 的字段名差异只在 service 内适配，调用方零改动。
- `reason` 透传：`system_record` 由调用方 tooltip 直接展示（文案映射见 §5.3）。

### 5.3 文案

`system_record` 的前端文案加在现有 reason 映射处（`MetaListPage` 的禁用 tooltip 映射，具体位置实现时 Grep `readonly_object`）：

| reason | 文案 |
|---|---|
| `system_record` | 系统内置数据，不可修改或删除 |

其余四个 reason 文案不变。

## 6. 接口契约

```
GET /api/v2/bo/<object_type>?page=1&page_size=50
200 {
  "success": true,
  "data": {
    "items": [
      {
        "id": 12,
        "...": "...",
        "available_actions": {
          "edit":   {"enabled": true,  "reason": "",                 "required_permission": "product:edit"},
          "delete": {"enabled": false, "reason": "system_record",     "required_permission": "product:delete"}
        }
      }
    ],
    "total": 120, "page": 1, "page_size": 50, "filters": []
  }
}
```

- 纯新增键；缺省（无权限上下文 / 评估异常 / 无行级动作）时**不出现**该键，前端自动回退 `actions/evaluate`。
- 与 `POST /actions/evaluate` 的 item 结构完全一致，可共用适配代码。

## 7. 测试与验证

后端（新增 `meta/tests/api/test_bo_list_available_actions.py`，fixture 对齐 `test_action_evaluate_batch.py`）：

1. 普通行有 `edit` 权限 → `enabled=true`、`reason=''`。
2. 无 `delete` 权限 → `enabled=false`、`reason='no_permission'`。
3. `mutability=locked` 的对象 → `readonly_object`。
4. 系统内置行（`is_system=true`）→ `edit/delete` 均 `system_record`。
5. 条件不满足 → `precondition_false`。
6. 评估异常（monkeypatch evaluate_batch 抛错）→ 响应 200、无 `available_actions` 键。

前端：

- `npx vitest run src/services/__tests__/actionPolicyService.spec.js`：新增「行内 verdict 命中优先」「字段缺失回退本地规则」两例。
- 新增 `src/composables/__tests__/useMetaList.inlineActions.spec.js`：mock `boService.query` 返回带字段的行 → 断言 `boService.evaluateActions` 未被调用；返回不带字段 → 仍被调用一次。
- `npm run build`。

运行入口：`python d:\filework\test.py --file meta/tests/api/test_bo_list_available_actions.py`（禁 pytest）。

手工验收：

1. 任一列表页打开「编辑/删除」与改前一致；系统内置行（枚举类型页内置枚举）按钮置灰且 tooltip 显示「系统内置数据，不可修改或删除」。
2. 网络面板：列表加载后**不再**出现 `/actions/evaluate` 请求（新后端）；旧后端仍会回退发出。
3. 跨页勾选后批量删除，按钮可用性与后端 403 一致（evaluate 通道未回归）。
4. 列表 200 行时首屏无可感知变慢（后端只多一次 IN 查询）。

## 8. 风险与回滚

- **响应体积**：默认 50 行 × ≤8 动作 ≈ 40KB；到 200 行 ≈ 160KB。可接受；如成为问题再加 `?_with_actions=0` 开关，本期不做。
- **版本错配**：前端以「本页是否拿到字段」动态决定是否回退 evaluate，不需要配置开关；后端先上线不会破坏旧前端（旧前端忽略未知键）。
- **权限上下文缺失**：无 `g.current_user` 时后端不写字段（不伪造 truthy），前端回退本地规则。
- **回滚**：后端摘掉 `_attach_inline_actions` 两处调用即恢复原状；前端保留 `_legacyCanPerformAction` 一个版本周期。

## 9. 结论（已按 §10 业界对照定稿）

1. **列表默认全量内联，不加 `include_actions` 开关**。SF 的 record access 与 Oracle 的 instance links 都是随数据返回，能力属于数据本身；开关只会制造两套路径。仅当后续出现「列表接口被非 UI 消费方大量调用」时再加 `?_with_actions=0`。
2. **reason code 定稿为 `system_record`**（与 `readonly_object` 同构：`范围_原因`），文案统一「系统内置数据，不可修改或删除」。reason 只作 UI 提示，不参与前端鉴权判断。
3. **系统行判定本期固定三条**：`is_system`、`system_value`、`enum_type.category == 'system'`，集中在一个 `is_system_record()` 内并配单测。**不引入** `code='system'` 之类的值约定；若未来出现第 4 类资源，再把它提升为 yaml `semantics.system_row_fields` 配置，而不是继续加 `if`。

## 10. 业界对照（2026-11 调研）

| 平台 | 行级/对象级能力怎么给 | 对我们的结论 |
|---|---|---|
| **Salesforce** | 两层：对象级 `UserEntityAccess.IsEditable/IsDeletable`（对应我们的 `ActionPolicy` + 对象 `mutability`）；记录级 `UserRecordAccess.HasReadAccess/HasEditAccess/HasDeleteAccess`，按「用户 × 记录」由服务端一次算出 | 与我们「对象级 ActionPolicy + 行级 available_actions」两层完全同构，方向正确；记录级布尔值随查询返回，不需要前端再判 |
| **SAP Fiori / OData** | `Capabilities.InsertRestrictions/UpdateRestrictions/DeleteRestrictions` 描述实体集允许什么；按钮可用性用 `OperationAvailable`（可绑定到实例属性，实现行级） | 能力注解应服务端声明、客户端只渲染；行级可用性用「实例上的属性」表达，正是我们逐行下发字段的做法 |
| **Oracle Fusion** | 资源实例的 `links` 数组携带可用动作链接（HATEOAS，如 `.../action/Submit`），集合成员的 links 决定该行可执行动作；另有 `links=` 参数控制返回哪些 rel | 另一种可行范式是「给 action links」而非布尔图。我们保留布尔图（体积小、前端好判定），但认可「能力随实例返回」这一点 |

由此得到 6 条落地建议（R1-R6）：

- **R1 能力只作提示，写操作仍服务端强制**：Salesforce/SAP 的 annotation 都不是安全边界，后端必须在写事务里再判一次（我们现有写接口已如此，本批次不改）。
- **R2 形状布尔优先、reason 可选**：SF 记录级只有三个布尔；reason 是我们的增强。前端只允许 `enabled` 参与判定，`reason` 仅用于 tooltip，禁止 `if (reason === ...)`。
- **R3 一次算一页，禁止 N+1**：SF 对一批记录只查一次 `UserRecordAccess`；我们必须复用一次 `id__in`（spec §4.1 已约束）。
- **R4 缺失 ≠ 拒绝**：OData 未声明 annotation 时按实体集默认行为处理；我们「字段缺失 → 回退 evaluate」，语义一致，并在后端字段说明里写清「缺失是未知，不是无权限」。
- **R5 用户相关响应不可共享缓存**：能力随用户变化，列表响应需 `Cache-Control: private, no-store`（网关/CDN 不得缓存），SF/Oracle 的 per-user 资源同理。
- **R6 键名跨端点统一**：SF 用固定字段名、Oracle 用 rel 常量；我们列表与 `actions/evaluate` 都叫 `available_actions`，详情端点后续补同一键，不另起 `permissions`/`allowedActions` 别名。

## 11. 参考

- Salesforce：[UserRecordAccess](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_userrecordaccess.htm)（HasRead/Edit/DeleteAccess）、[Enforcing Object and Field Permissions](https://developer.salesforce.com/docs/atlas.en-us.246.0.apexcode.meta/apexcode/apex_classes_perms_enforcing.htm)（`isDeletable()` 对象级）
- SAP Fiori：[Actions on the List Report Page](https://sapui5.hana.ondemand.com/sdk/docs/topics/993e99eae4414b73bc7afef9518c79bf.html)（`OperationAvailable`）、[Adding Actions to Tables](https://sapui5.hana.ondemand.com/sdk/docs/topics/b623e0bbbb2b4147b2d0516c463921a0.html)（Insert capability）、[OData capability annotations](https://sap.github.io/odata-vocabularies/docs/v2-annotations.html)
- Oracle Fusion：[REST API links 参数](http://docs.oracle.com/en/cloud/saas/applications-common/26c/farca/op-fscmrestapi-resources-11.13.18.05-features-get.html)、[Custom Actions](http://docs.oracle.com/en/cloud/saas/financials/26c/farfa/custom-actions.html)

