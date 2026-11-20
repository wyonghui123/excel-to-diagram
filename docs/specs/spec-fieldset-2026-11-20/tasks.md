# FieldSet v1 — 任务清单

- [x] T1 模型：`MetaFieldSet` + `MetaObject.field_sets`
- [x] T2 解析：`parse_field_sets` + 顶层键白名单放行 `field_sets`
- [x] T3 lint：`lint_field_sets`（引用存在 / 非 virtual / id 唯一）+ `--field-sets` 开关
- [x] T4 API：`GET /api/v1/meta/objects/<object_type>/field-sets`
- [x] T5 导出：`options.field_set` 缩窄 + `field_set_unknown` 400
- [x] T6 打印：`derive_variables(bo_code, field_set=None)`
- [x] T7 YAML：8 个单据声明 `export_min` / `print_header`
- [x] T8 测试：模型/解析/lint/API/导出/打印 + 回归
- [x] T9 全量 lint（`--field-sets` 与 `--keys`）验证 0 违规

> 约束：不 commit；不重生成 `generated_schema.sql`；不跑数据库迁移。

## 验证结果（2026-11-20）

| 项 | 结果 |
|---|---|
| `test_field_set.py` | 20 passed |
| `test_yaml_loader.py` | 53 passed |
| `test_schema_generator.py` | 11 passed |
| `test_business_key_resolver.py` | 24 passed |
| `test_alternative_key_lookup_api.py` | 15 passed |
| `lint_metamodel.py --field-sets` | 250 schema, 0 violation |
| `lint_metamodel.py --keys` | 250 schema, 0 violation |

全量 lint 仍报 6 条 doc-flow 与 1 条 field-policies 违规，均为工作树内他人未提交改动（delivery/case/sales_order 等）导致，与本批无关。

## 实施备注

- `yaml_loader._DIR_CACHE_VERSION` 2 → 3：MetaObject 新增 `field_sets`，旧 pickle 反序列化实例缺该属性会 AttributeError。
- `sales_order` / `fulfillment_order` 本批不声明（前者并发改动，后者不在 §13.6「8 个单据类」口径）。

## 二次整体检查补充（2026-11-20，已实施）

- [x] P1-1 展示键同源：`business_key_service` 对声明 `alternative_keys` 的对象改用
  `resolve_primary_key` 的主键分组与声明顺序；未声明对象沿用 `semantics.business_key`
  + `import_order`（domain 等展示零回归）。`id_to_business_key` / 批量接口共用
  `_display_key_fields`。
- [x] P1-2 导入模板透传：`GET /import/template/<bo>?field_set=export_min` 现在把
  field_set 带入导出服务；未声明集合返回 400 `field_set_unknown`。
- [x] P2-5 租户反查用例：`TENANT_SQL_REWRITE=enforce` + 真实 SQLite 数据源，
  两租户同 code 各自反查命中自己的 id（17 passed）。

仍未做（有意边界）：打印服务内部 `derive_variables` 调用不传 field_set，
需要模板记录模型扩展后才能落库（下一轮单独评估）。

## 回归风险审查（2026-11-20 二次检查）

结论：未发现阻塞性代码回归；以下为部署前需知项（按影响排序）。

| 级别 | 风险 | 现状 / 处置 |
|---|---|---|
| P1 | `conflict_key` 从「导入冲突键」升级为运行期唯一性约束 | 36 个 schema 声明 conflict_key，此前运行期只校验 `semantics.business_key`。存量重复数据会在写入时被拒；v318 扫描到重复会**整体中止**，部署前先跑其重复检查 |
| P1 | `items.barcode` 收紧为唯一（新增 alternative_keys） | 存量重复非空条码 → v318 中止，需先清理；NULL 不受影响（SQLite 唯一索引允许多 NULL） |
| P2 | 支配消解弱化窄约束（规格行为 F5） | `{name}` 被 `{product_id,name}` 丢弃，单列不再单独裁决，属 spec 明文决策 |
| P2 | 索引命名/组合漂移 | 单列键命名 `uidx_<table>_<col>` 与 index_rule_engine 一致，无漂移；仅 items 旧非唯一 `idx_item_barcode` 在存量库残留（与唯一索引并存，无害），重生成 SQL 后新库不再有 |
| P2 | 缓存 `_DIR_CACHE_VERSION` 2→3 | 部署需重启后端触发 pickle 目录重建，旧缓存自动失效 |
| P3 | 复合键缺分量时不再做「部分列」唯一校验 | 旧实现用已有分量拼 WHERE（可能误判），新实现整组跳过；属修正 |

已消除风险：
- `test_alternative_key_lookup_api.py` 模块级 `os.environ.setdefault('ALLOW_RAW_SQL','1')`
  改为文件注释声明豁免（raw-SQL 守卫仍识别 `ALLOW_RAW_SQL` 字样），不再向
  `--all` 同进程泄漏 env；重跑 17 passed。
- 迁移发现机制已确认：`meta/core/migration_runner.py` 按 `os.listdir` 排序扫描
  `*.py`/`*.sql`（跳过 `_` 前缀与 superseded.txt），`v318__business_key_unique_indexes`
  无需显式注册；部署 PHASE 2.6 与 server 启动兜底均会执行。

