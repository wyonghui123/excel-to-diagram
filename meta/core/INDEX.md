# meta/core/INDEX.md

> 元模型解释层：根目录 315 个模块。它把 `meta/schemas/*.yaml` 的声明解释成模型、DDL、动作执行与租户谓词。
> core 不含业务规则（业务在 [../services/INDEX.md](../services/INDEX.md)），也不含 HTTP（在 [../api/INDEX.md](../api/INDEX.md)）。

## 常见任务直达

| 我要… | 看这里 |
|---|---|
| 改 BO / 字段模型 | `models.py`（2113 行）+ `models_enums.py` / `models_annotations.py` / `models_ui_config.py` / `models_value_help.py` |
| 读 YAML 声明 | `yaml_loader.py`（4704 行，**必须按 offset 局部读**） |
| YAML → DDL | `schema_generator.py`（1180 行） |
| 数据访问 / SQL 适配 | `datasource.py`（824 行）、`sql_adapters.py`（1646 行）、`sql_utils.py` |
| 父状态投影 | `status_projection.py` |
| 动作执行 | `action_executor.py`（3652 行）、`rule_executor.py`（2273 行）、`rule_chain.py`（1182 行） |
| 规则条件求值 | `*_evaluator.py`（6 个）、`enrichment_engine.py` |
| 权限判定机制 | `permission_audit.py` → 业务判定在 `services/permission_resolver.py` |
| 多租户 | `tenant_context.py`、`tenant_sql_guard.py`、`tenant_sql_rewriter.py`、`tenant_tables_generated.py` |
| UID / 编号作用域 | `uid_scope.py` |
| 错误码 / 消息文案 | `error_codes.py`、`message_catalog.py` |
| 声明闸门（schema 键合法性） | `declaration_*.py`（schema / consumers / guard / loader / package / refs / set） |
| 迁移执行 | `migration_runner.py`（1448 行） |
| 数据库健康 / 路径 | `db_path.py`、`db_health_monitor.py`、`db_corruption_monitor.py`、`db_heartbeat.py` |

## 按职责聚类（按文件名后缀）

`*_engine.py` 15 · `*_loader.py` 13 · `*_registry.py` 10 · `*_resolver.py` 9 · `*_guard.py` 8 · `*_executor.py` 6 · `*_policy.py` 6 · `*_evaluator.py` 6 · `*_validator.py` 6 · `*_contract.py` 5 · `schema_*` 5 · `*_store.py` 5

## 热点文件（>800 行，改动前先 Grep 影响面）

`yaml_loader.py` 4704 · `action_executor.py` 3652 · `rule_executor.py` 2273 · `models.py` 2113 · `association_engine.py` 1749 · `sql_adapters.py` 1646 · `guard_registry.py` 1596 · `migration_runner.py` 1448 · `derivation_pipeline.py` 1226 · `rule_chain.py` 1182 · `schema_generator.py` 1180 · `app_registry.py` 1054 · `app_builder.py` 1050 · `pricing_seed.py` 1041 · `bo_framework.py` 1010 · `rule_declaration_validator.py` 993 · `rule_trace_service.py` 950 · `collaboration_port.py` 895 · `event_outbox.py` 850 · `enrichment_engine.py` 830 · `datasource.py` 824

## 扇入警告

| 模块 | 被 import 次数 | 含义 |
|---|---|---|
| `meta.core.models` | **818** | 改公共签名 = 818 个文件潜在受影响 |
| `meta.core.datasource` | 607 | 同上 |
| `meta.core.yaml_loader` | 364 | 同上 |

动这三个文件的公共签名之前，必须先 Grep 调用方再改；纯新增函数不受影响。

## 使用提示

- 找机制用文件名（`*_guard` / `*_resolver` / `*_executor`），找业务规则用 services 索引。
- 本目录模块名高度相似（如 `rule_chain` / `rule_executor` / `rule_trace_service`），先读 docstring 首行确认职责再改。
