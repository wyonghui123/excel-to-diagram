# Spec：打印模板 field_set 落库（2026-11-20）

## 1. 目标

把已实现的 `derive_variables(bo_code, field_set=None)` 从"预留参数"接通到生产链路：
打印模板在创建/编辑/发布时可按 BO 声明的字段集收窄变量白名单，并随模板版本冻结。

## 2. 竞品结论（依据 analysis-print-fieldset-competitive-2026-11-20）

- 字段集定义在**数据源层**（SAP Form Interface / Oracle Data Model / 金蝶数据源 / 用友数据集），
  模板只引用 → 我们保持 `MetaObject.field_sets` 定义、模板存 id，不重复声明字段。
- 字段集变更按**元数据升级**处理（用友需升级打印元数据、SAP 需重新激活表单）→ 失效显式失败。
- 行项目字段可收窄，但粒度是子数据源；v1 只收窄根字段，集合收窄留 v2。
- 无头部产品把"必须含单号"作为发布硬校验 → 我们只做 warning。

## 3. 决策

| 编号 | 决策 |
|---|---|
| D1 | `print_header` 缺单号（`numbering.number_field`）只产生 lint warning，不阻断发布 |
| D2 | v1 仅收窄 `root.fields`；`collections` 不动，v2 再扩 `MetaFieldSet.collections` |
| D3 | 字段集失效：创建/编辑/发布返回 `field_set_unknown`（400/409）；`mark_stale` 对未知字段集直接标记 stale，**禁止静默回退全量** |

## 4. 数据模型

`print_templates` 新增列：

```
field_set VARCHAR(200) NOT NULL DEFAULT ''
```

- 空串 = 全量白名单（历史模板行为不变）。
- 与 `variables_json` 同生命周期；`create_version` 必须复制。

## 5. 接线点（全部用 `derive_variables(bo_code, field_set or None)`）

| 位置 | 函数 | 要求 |
|---|---|---|
| print_template_service.py | `create_draft` | 接收 `field_set`，派生并入库 |
| 同上 | `update_draft` | 可改 `field_set`，按新值重派生 |
| 同上 | `publish_template` | 必须用 `row['field_set']` 重派生（否则发布会放宽白名单） |
| 同上 | `create_version` | 复制 `field_set` |
| 同上 | `mark_stale` | 逐模板用各自 `field_set` 比对；未知字段集 → stale |
| 同上 | `default_template_source` / `fork_default` | 可选 `field_set`，默认空串（示例版式不收窄） |
| print_api.py | `_template_view` | 返回 `field_set` |
| 同上 | create/update payload | 接收 `field_set` 并透传 |
| 同上 | `POST /templates/validate` | 用模板已存 `field_set` 派生 |

## 6. 错误契约

- 未知字段集：`PrintTemplateError('field_set_unknown')` → API 400（创建/编辑）、409（发布）。
- `mark_stale` 不抛错，返回的 stale 列表记录 `reason='field_set_unknown'`。

## 7. 兼容与回滚

- 历史模板 `field_set=''`，派生结果与今天完全一致。
- 迁移 v321 只加列，可 `ALTER TABLE ... DROP COLUMN`（SQLite ≥3.35）或留列回滚。
- 回滚时 `variables_json` 仍是发布快照，渲染不受影响。

## 8. 验收

1. `field_set='print_header'` 创建 → `variables_json.fields` ⊆ `print_header.fields`。
2. 发布后快照不被放宽（仍 ⊆）。
3. `create_version` 后 `field_set` 一致。
4. 元数据未变时 `mark_stale` 不把收窄模板判 stale。
5. 未知字段集：创建 400、发布 409，错误码 `field_set_unknown`。
6. `field_set=''` 的历史用例全部保持通过。
