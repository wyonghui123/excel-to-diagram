# meta/ 模块地图

> 给 AI Agent 与人共用的入口索引。**先读本文件，再读代码**，不要一上来全仓库 grep。
> 本包是元模型驱动的后端核心：业务对象（BO）、字段、权限、流程都由 `schemas/*.yaml` 声明，`core/` 负责解释，`services/` 负责业务动作，`api/` 负责 HTTP 暴露。

## 目录职责

| 目录 | 规模 | 职责 | 什么时候来这里 |
|---|---|---|---|
| `core/` | 315 模块 / 14 万行 | 框架内核：元模型加载、查询构建、动作执行、权限判定 | 改「引擎行为」而非某个业务 |
| `services/` | 332 模块 / 15.7 万行 | 业务服务：单据、财务、库存、客商、导入导出 | 改某个具体业务规则 |
| `api/` | 102 模块 / 4.4 万行 | Flask 路由层，薄封装，调用 services | 改/加 HTTP 接口 |
| `migrations/` | 392 文件 / 9.7 万行 | 数据库迁移，按 `vNNN__*.py` 顺序执行 | 改表结构（需登记新迁移） |
| `schemas/` | YAML 元模型真源 | BO/字段/枚举声明 | 加字段、加业务对象 |
| `tests/` | 1311 文件 / 37.8 万行 | 全部测试 | 只读，不要在这里找业务逻辑 |
| `scripts/` | 53 文件 | 初始化、种子数据、一次性运维脚本 | 执行初始化/修数据 |
| `tools/` | 22 文件 | schema 同步、元模型 lint 等开发工具 | 元模型校验、DDL 同步 |
| `handlers/` | 7 文件 | 事件/消息处理器 | 异步事件消费 |
| `enums/` | 3 文件 | 枚举定义 | 加枚举值 |
| `server.py` / `ops_server.py` | 1732 / 543 行 | 主服务与运维服务入口 | 启动入口问题 |

## 最常改的 10 个文件

| 文件 | 行数 | 用途 |
|---|---|---|
| `services/import_export_service.py` | 8768 | 导入导出主流程（**超大，按需局部读**） |
| `core/yaml_loader.py` | 4704 | YAML 元模型加载与注册 |
| `api/bo_api.py` | 4601 | BO 通用 CRUD 路由 |
| `core/action_executor.py` | 3652 | 动作执行内核 |
| `core/schema_generator.py` | — | YAML → DDL 生成 |
| `services/query_service.py` | 2351 | 统一查询服务 |
| `core/models.py` | 2113 | 元模型数据结构 |
| `core/rule_executor.py` | 2273 | 规则执行 |
| `tools/sync_schema.py` | — | Schema 漂移检查与同步 |
| `services/security/*` | — | 权限相关服务集群 |

## 阅读路径（Agent 按此顺序，通常 ≤3 次读取）

1. **找业务规则** → `services/INDEX.md` 按域定位 → 读该 service
2. **找 HTTP 接口** → `api/INDEX.md` 按域定位 → 读 `<domain>_api.py`（路由很薄，真正逻辑在 service）
3. **找字段/表结构** → `schemas/INDEX.md` → `schemas/<object>.yaml`，不要从 `migrations/` 反推
4. **找引擎机制** → `core/INDEX.md` → 读对应模块（`models.py` / `yaml_loader.py` 是扇入最高的两个，改公共签名前先查调用方）

## 搜索约定

- 搜业务逻辑时**排除 `tests/`**：测试目录 1318 文件 / 38 万行，核心概念命中里测试占 9%–23%，会淹没结果。
- 核心概念（权限 / 审计 / 枚举）全仓命中 800–1650 个文件，**先看对应目录的 `INDEX.md` 再看代码**，不要直接 grep 全文。
- 搜「某字段从哪来」优先搜 `schemas/`，而不是全局 grep 字段名。
- `migrations/` 只表示历史，最新表结构以 `schemas/*.yaml` + `core/schema_generator.py` 为准。

## 已知技术债（改前先看）

- `import_export_service.py` 8768 行、`ComponentComparison.vue` 9147 行等超大文件：只做局部修改，不要整体重写。
- `meta/` 根目录已清理，一次性脚本统一在 `scripts/`；**不要再把调试脚本放进包根目录**。
