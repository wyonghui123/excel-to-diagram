# meta/schemas/INDEX.md

> **元模型唯一真源**：324 个 YAML，定义 BO、字段、动作、枚举、类型规格。
> DDL 由 [../core/schema_generator.py](../core/schema_generator.py) 从这里推导，生成到 `generated_schema.sql`。
> **不要**从 `meta/migrations/`（395 个文件）反推当前表结构，那是历史变更记录。

## 改 YAML 的标准流程

1. 改 `meta/schemas/<name>.yaml`
2. `python -m meta.tools.sync_schema --generate` 重新生成快照
3. `git add meta/schemas/generated_schema.sql` 一起提交

CI [schema-check.yml](../../.github/workflows/schema-check.yml) 会校验 YAML 与快照是否漂移，未同步直接失败；`declaration_gate` 还会校验新增键是否已登记消费者。

## 先看这几个（模板与公共定义）

| 文件 | 作用 |
|---|---|
| `business_object.yaml` | BO 主定义 |
| `_template.yaml` | 新建 YAML 的模板 |
| `_type_specs.yaml` | 字段类型规格 |
| `_standard_actions.yaml` / `_transition_actions.yaml` / `_action_groups.yaml` | 通用动作与状态迁移 |
| `_audit_materialization.yaml` | 审计字段物化规则 |
| `_attribute_value_template.yaml` | 扩展属性值模板 |

## 按业务域前缀（文件数）

`work_*` 17 · `inventory_*` 10 · `permission_*` 10 · `resource_*` 10 · `customer_*` 9 · `sales_*` 9 · `task_*` 9 · `party_*` 8 · `purchase_*` 8 · `item_*` 7 · 无前缀（通用 BO）7 · `org_*` 6

其余前缀按业务词直接命名（如 `batches.yaml`、`asset_task.yaml`、`calc_procedure.yaml`），按文件名查找即可，不需要 grep 内容。

## 使用提示

- 「库存」在本目录命中 58 个文件，**比 services 的 51 个还多**：搜库存时先确认你要的是字段定义（这里）还是业务逻辑（services）。
- 本目录文件普遍是声明式 YAML，单个文件可整读；改动影响的表结构范围用 `schema_generator.py` 的产出来确认，不要读 migrations。
