# Spec：统一迁移能力（Schema / Config / Data 三轨）

> 状态：Draft v3（已吸收 Oracle Fusion / SAP / Salesforce 研究结论，待评审）
> 日期：2026-11-18
> 关联：`spec-integration-module-2026-11-15.md` §3 单一事实模型、`spec-tenant-model-2026-11-17/`、本目录 `tasks.md`
> 设计三原则：**单一事实源（SSOT）· 元数据模型驱动 · 能力复用**
>
> **版本记录**
> - v1：初稿（三轨 + 适配器协议）。
> - v2：回写 Fusion/SAP 结论，确立 scope+release、不隐式删除、30 天工件保留。
> - v3：补 Salesforce 对标；新增 FR-015（重命名不自动推断）、FR-016（部分成功显式化）；TBD-1/3/7/8 全部决议；统一 staging TTL 与工件保留期口径；新增 §9.3.12 四家对标矩阵。

---

## 1. 背景与目标

### 1.1 背景

平台当前存在三类"迁移"，各自独立：

| 轨道 | 现有实现 | 事实落点 |
|---|---|---|
| 结构（DDL） | `meta/core/migration_runner.py` + `meta/tools/sync_schema.py` | `schema_migrations` |
| 配置（元数据/应用包） | `meta/core/app_package.py`（`.bip`） + `app_loader.py` + `app_installer.py` | 无（仅文件系统 + 安装返回值） |
| 数据（业务行） | `meta/services/import_export_service.py` + `import_staging_service.py` | `import_staging_rows` + `task_runs` |

痛点：

1. **入口分散**：结构走 CLI、配置走安装器、数据走导入接口，没有统一的 plan/preview、审计和权限门禁。
2. **事实重复或缺失**：数据轨已有单一事实（`task_runs` + `import_staging_rows`），结构轨有 `schema_migrations`，配置轨**没有"已部署状态"事实**（只能扫目录推断）。
3. **能力重复建设风险**：每轨都倾向自带调度、重试、状态、日志；而平台已有 `job_definitions / task_runs / job_run_store / job_executor_registry`。
4. **租户上下文易漏**：迁移作业多在后台线程执行，未显式 `tenant_scope` 时会落默认租户（与 T7.1 同类问题）。
5. **缺少配置迁移的安全语义**：无 preflight、无目标 diff、无原子应用与回滚。
6. **对象接入靠硬编码**：新增业务对象是否可迁移、如何映射、依赖顺序、幂等键，缺少统一的元数据来源。

### 1.2 设计三原则（本 Spec 的判定标准）

| 原则 | 含义 | 判定方式 |
|---|---|---|
| **单一事实源** | 每类事实只有一个落点，其余都是派生物；汇总计数不落列、大工件不进表 | 任意状态问"以哪张表为准"，答案唯一 |
| **元数据模型驱动** | 迁移对象、目标结构、映射候选、校验规则、依赖、幂等键全部从 `MetaObject/MetaField` 派生；迁移模块不维护对象清单 | 新增一个业务对象，迁移能力零代码可用 |
| **能力复用** | 不新建调度器、批次表、ETL 引擎；适配器只编排既有模块 | 任一适配器删除后，底层能力仍可独立工作 |

### 1.3 业务目标

- **一个入口**：三类迁移统一由迁移作业（`migration.run`）编排。
- **每类事实只有一个落点**：作业事实统一到 `task_runs`；各域明细事实保留在既有账本。
- **元数据驱动**：迁移对象定义是数据，不是代码；新对象自动获得迁移能力。
- **四阶段可控**：`plan → apply → verify → rollback`，数据轨额外提供 `simulate`。

### 1.4 涉众目标

| 涉众 | 目标 |
|---|---|
| 实施/交付工程师 | 一条命令完成结构/配置/数据的预览与执行，失败可重跑 |
| 租户管理员 | 只看本租户作业；可查看进度与错误报告 |
| 平台运维 | 跨租户作业视图（依赖 0 号租户能力，见 T4.1） |
| 审计/安全 | 每次 apply/rollback 有操作者、plan_hash、结果与工件 |

---

## 2. 需求类型总览

| 类型 | 适用 | 证据来源 |
|---|---|---|
| 业务需求 | 是 | 用户提出"单一事实 + 元数据驱动 + 尽量复用" |
| 涉众需求 | 是 | §1.4 |
| 解决方案需求 | 是 | §9 RFC |
| 功能需求 | 是 | §3 FR-001 ~ FR-016 |
| 非功能需求 | 是 | §4 NFR-001 ~ NFR-008 |
| 外部接口需求 | 是 | §5 IF-001 ~ IF-003 |
| 过渡需求 | 是 | §6 TR-001 ~ TR-006 |

---

## 3. 功能需求

### FR-001：统一迁移作业入口

- **描述**：系统 MUST 提供单一作业定义 `migration.run`，通过 `kind`（`schema` / `config` / `data`）选择能力适配器，并支持 `mode`（`plan` / `apply` / `verify` / `rollback`；数据轨另有 `simulate`）。
- **验收标准**：
  - 三类迁移均可通过同一作业定义发起，参数经 `job_definitions.params_schema` 校验。
  - 非法 `kind` / `mode` 在创建 run 前被拒绝（不产生 `task_runs` 记录）。
  - 同一 `run_key` 重复提交返回既有 run，不产生第二条记录。
- **优先级**：Must
- **来源**：用户讨论；§9.3.2

### FR-002：作业事实以 `task_runs` 为唯一落点

- **描述**：迁移作业的状态、参数、进度、结果 MUST 只写入 `task_runs`（由 `job_run_store` 唯一写入）；系统 MUST NOT 新建迁移批次表或迁移作业表。
- **验收标准**：
  - 代码库中不存在 `migration_runs` / `migration_batches` / `migration_jobs` 表。
  - 批次身份（数据轨）继续复用 `task_runs.id`（`import_staging_rows.batch_run_id` 弱引用）。
  - 作业状态变更只经 `job_run_store`，无第二写入者。
- **优先级**：Must
- **来源**：`spec-integration-module-2026-11-15.md` §3

### FR-003：Schema 轨的四阶段映射

- **描述**：Schema 轨 MUST 复用既有能力：plan = `sync_schema --diff`；apply = `MigrationRunner.run_pending_migrations()`；verify = `sync_schema --check --against snapshot`；rollback = `MigrationRunner.rollback_migration()`。
- **验收标准**：
  - plan 为只读，不产生任何 DDL 或 `schema_migrations` 写入。
  - apply 后 `schema_migrations` 新增记录且 checksum 正确。
  - verify 漂移为 0 时 run 成功；非 0 时 run 失败并附差异摘要。
  - rollback 仅允许回退最近一个已应用版本，且记录审计。
- **优先级**：Must（M1）
- **来源**：`migration_runner.py`；`sync_schema.py`

### FR-004：Config 轨的 scope + release 语义

- **描述**：Config 轨 MUST 以"发布范围（scope）+ 发布批次（release）"建模：preflight（manifest/平台版本/依赖）→ compare（目标 diff，默认开启且不可跳过）→ apply（按依赖顺序安装并登记）→ verify → rollback。已部署状态写入唯一事实表 `app_deployments`，一次 release 由同一 `release_id` 的多行聚合表达。
- **验收标准**：
  - 同 `app_id + version + package_sha256 + env` 重复 apply 为 no-op。
  - apply 前必须存在 compare 结果；无 compare 的 apply 被拒绝（错误码 `COMPARE_REQUIRED`）。
  - **发布不隐式删除**：目标端多余对象只在显式删除清单（人工确认）下删除；默认不删。
  - apply 失败时不留下"半安装"目录（依赖 `install_app` 既有备份机制）。
  - rollback 能按 `previous_version + sha256` 取回上一版 `.bip` 并重装。
- **优先级**：Should（M3）
- **来源**：Oracle FSM Configuration Package/Compare；SAP Transport/CBC Release；`app_installer.py`

### FR-005：Data 轨的 simulate / apply / verify / rollback

- **描述**：Data 轨 MUST 复用 `import_staging_rows` 与 `ImportExportService`，并把导入模式显式化：`create | upsert | update_only | delete`（默认 `upsert`）。流程：`plan` 解析并写 `pending` 行 → `simulate` 校验并置 `valid/invalid`（不写业务表）→ `apply` 仅处理 `valid` 行并回填 `imported/skipped + target_record_id` → `verify` 聚合对账 → `rollback` 按 `batch_run_id + target_record_id` 反删本 run 创建的 insert 行。
- **验收标准**：
  - `simulate` 不写业务表，可重复执行，输出错误率与错误分布。
  - `create` 模式遇到已存在业务键报错；`update_only` 遇不到报错；`upsert` 才创建或更新。
  - `delete` 模式必须携带显式清单并单独授权，不得作为普通导入的副作用。
  - 坏行修正后可按同一批次重跑，不产生重复业务行。
  - 回滚只影响本 run 的 insert 行；update 行输出补偿清单（见 TBD-4 决议）。
- **优先级**：Must（M2）
- **来源**：`import_staging_service.py`；`import_export_service.py`；Fusion Import Mode；SAP Simulation

### FR-006：幂等与重跑

- **描述**：调度器创建的 run 其 `run_key` 由调度器生成（事件/API 触发不可预知 `plan_hash`）；CLI 自建 run 使用 `run_key = migration:{kind}:{target}:{plan_hash}`。迁移级幂等以 **`options.plan_hash` 现算比对** 为准：计划内容变化 → `plan_hash` 变化，旧 `plan_hash` 的 apply 被 `PLAN_STALE` 拒绝。各轨使用域内幂等键：Schema=`checksum`，Config=`app_id+version+sha256`，Data=`batch_no+object_type+row_no` + 业务键。
- **验收标准**：
  - plan 内容变化导致 `plan_hash` 变化，旧 run 不可复用。
  - 使用过期 `plan_hash` 执行 apply 被拒绝，错误码 `PLAN_STALE`。
  - 三类轨道的重复执行均不产生重复数据/重复登记。
- **优先级**：Must
- **来源**：单一事实源要求；`task_runs.run_key UNIQUE`

### FR-007：租户上下文强制

- **描述**：所有迁移 run MUST 在创建时确定 `tenant_id`，执行体 MUST 包在 `tenant_scope(run.tenant_id)` 内；所有写入 MUST 带 `tenant_id`（复用 `SQLDataSource.insert/batch_insert` 收口）。是否追加租户谓词 MUST 复用 `tenancy.is_tenant_scoped()` + `has_tenant_column()`，不得在迁移模块另建表分类。
- **验收标准**：
  - 后台线程执行迁移时，写入行的 `tenant_id` 等于 run 的租户，而非默认 1。
  - 跨租户访问迁移 run 被拒绝（权限 + 查询过滤）。
  - 平台租户（0）执行跨租户作业需 `platform.*` 权限并留审计（P4，依赖 T4.1）。
- **优先级**：Must
- **来源**：`spec-tenant-model-2026-11-17`；T7.1 修复经验

### FR-008：权限与审计

- **描述**：`plan`、`apply`、`rollback` MUST 分别授权；每次状态跃迁 MUST 产生审计事件（复用 `change_events`/audit 机制），包含操作者、run_id、kind、target、release_id、plan_hash、结果。
- **权限码**（写入 `permissions.code`，资源 `migration`）：
  - `migration:plan` ← `plan` / `compare` / `simulate` / `verify`
  - `migration:apply` ← `apply`
  - `migration:rollback` ← `rollback`
  - `migration:delete` ← `kind=data` 且 `options.import_mode=delete`
- **默认授予**：管理员 `'*'` 通配放行；`migration:plan` / `migration:apply` 对持有既有 `job_admin` 码的调用方保持兼容；`rollback` / `delete` 默认不授予租户管理员，仅平台运维显式授予。
- **CLI**：`python -m meta.tools.migration` 属本地运维通道，等价于操作系统权限，不额外鉴权，但 MUST 写入同一套审计。
- **验收标准**：
  - 仅有 `migration:plan` 的用户触发 `apply/rollback` 返回 403，响应含 `required_permission`。
  - `rollback` 与 `delete` 导入模式需要独立权限码（默认不授予租户管理员）。
  - 审计可按 run_id 检索完整时间线（`started` 事件 + 终态事件）。
- **优先级**：Must
- **来源**：安全基线；`permission` 现有能力

### FR-009：工件与保留期

- **描述**：大体量工件（DDL diff、对比报告、错误 CSV、配置 diff）MUST 落盘到 `.runtime/migration/<tenant_id>/<run_key>/`，`task_runs.result` 只存 `{path, sha256, summary}` 指针；禁止把大文本写入 `task_runs`。
- **验收标准**：
  - 单条 `task_runs.result` 序列化后 < 8KB。
  - 工件路径含 `tenant_id` 与 `run_key`，可重复生成且哈希稳定。
  - 默认保留 **30 天**；含 `invalid/error` 行的批次**不随 TTL 清理**，直到人工确认或显式 purge。
- **优先级**：Should（M2）
- **来源**：Oracle Purge Interface Tables（30 天/按 load request）；SAP Migration Monitor

### FR-010：取消、超时与重试

- **描述**：迁移执行体 MUST 响应 `JobContext.cancel_event`（至少每秒检查一次）；超时与重试沿用 `job_definitions.timeout_seconds / max_attempts / backoff_seconds`，不得自建重试循环。
- **验收标准**：
  - 取消后 run 进入既有取消状态，staging 行保留原状态。
  - 重试不产生重复导入（幂等键生效）。
  - 超时不强杀线程，执行体自行退出。
- **优先级**：Must
- **来源**：`job_executor_registry.py`；`JobContext`

### FR-011：对账（verify）统一输出

- **描述**：三轨 verify MUST 输出统一的 `VerificationReport`：`ok`、`checked`、`by_object[]`、`mismatches[]`（含对象/键/期望/实际）。
- **验收标准**：
  - Schema：期望 DDL 与真实库/快照漂移列表。
  - Config：release scope 内各对象的版本/存在性与目标实际差异。
  - Data：每个对象 `valid/invalid/imported/skipped` 计数、目标表行数、孤儿外键。
  - 任一 mismatch 使 run 置为失败（可配置 warning 级别）。
- **优先级**：Should（M4）
- **来源**：SAP Migration Monitor 对象级统计；Fusion Compare

### FR-012：迁移错误码词表

- **描述**：迁移级错误 MUST 使用稳定词表；行级沿用 staging 6 个错误码，迁移级新增：`PLAN_STALE`、`PLAN_HASH_MISMATCH`、`TARGET_DRIFT`、`DEPENDENCY_MISSING`、`COMPARE_REQUIRED`、`APPLY_FAILED`、`ROLLBACK_UNAVAILABLE`、`MODE_NOT_ALLOWED`、`UNMAPPED_TARGET`。
- **验收标准**：
  - 错误码集中定义，前端/CLI 不解析自由文本。
  - 每个错误码有对应处置建议（可重试 / 需人工 / 需回滚）。
- **优先级**：Must
- **来源**：`import_staging_service.py` 现有词表

### FR-013：迁移对象由元数据自描述

- **描述**：迁移对象定义 MUST 是数据（`migration_profiles`），并从元模型派生：目标结构来自 `MetaObject`，映射候选来自 `MetaField`（名称/类型/必填/唯一/枚举/外键），校验规则来自元模型约束，依赖来自外键/层级关系，幂等键来自 `unique` 字段或显式声明。迁移模块 MUST NOT 维护业务对象白名单。
- **验收标准**：
  - 新增一个 `MetaObject` 后，无需改迁移代码即可生成 plan（含候选映射与校验）。
  - 目标结构与校验规则无手工重复定义；与元模型不一致时 plan 直接失败。
  - 例外仅限平台控制面对象，且必须写明理由。
- **优先级**：Should（M2）
- **来源**：SAP Migration Object 自描述；Fusion Import Map；用户"元数据模型驱动"要求

### FR-014：依赖与执行单元显式化

- **描述**：plan 的 `steps[]` MUST 显式包含对象顺序、并行组与依赖原因；顺序 MUST 复用 `_get_cascade_object_types / _sort_by_hierarchy`（外键/层级元数据），不得在执行时隐式重排。`plan_hash` MUST 覆盖 `steps`。
- **验收标准**：
  - plan 工件可读出"先 A 后 B，因为 B 外键依赖 A"。
  - 依赖缺失时 apply 前失败（`DEPENDENCY_MISSING`），不产生部分写入。
  - 新增外键关系后，plan 顺序自动变化，无需改代码。
- **优先级**：Should（M2）
- **来源**：SAP Migration Object 依赖；现有级联排序能力

### FR-015：重命名不自动推断

- **描述**：字段/对象重命名 MUST 通过 `migration_profiles.bindings[]` 的显式 `rename_from` 表达；plan MUST NOT 把"目标字段无同名来源"推断为新增字段，并把旧字段视为待删除。
- **验收标准**：
  - 未声明 `rename_from` 时，plan 输出 `UNMAPPED_TARGET` 告警并将该字段排除在 apply 之外，**不产生任何删除步骤**。
  - 声明 `rename_from` 后，plan 生成 `update` 步骤，而非 `create + delete`。
  - 计划中 `destructive: true` 的步骤只能来自显式 `delete_manifest`，不得由名称差异推导。
- **优先级**：Should（M2）
- **来源**：Salesforce（rename 不支持，按 delete+create 处理且不自动推断）；`destructiveChanges.xml` 显式清单

### FR-016：部分成功显式化

- **描述**：run 的 `result` MUST 显式表达部分成功：`result.partial`（bool）+ `result.by_object[]`（每对象 `total/ok/failed/skipped`）。系统 MUST NOT 为此新增 `task_runs.status` 枚举值（共享状态机不改）。
- **分轨约束**：
  - **Data 轨**允许 `partial=true`（逐行部分成功是既有语义，见 TR-002）。
  - **Config 轨**禁止 `partial=true`：任一 app 失败即整体失败，不写入 `app_deployments` 的 `applied` 行（原子发布，见 §7.2）。
  - **Schema 轨**以 `schema_migrations` 已应用版本为准，`partial` 只描述本次批次完成度。
- **验收标准**：
  - 同一 run 中 `ok>0 且 failed>0` 时 `partial=true`；`failed=0` 时 `partial=false`。
  - `task_runs.status` 取值集合与 v246 定义完全一致（无新增值）。
  - `result` 序列化后 < 8KB（明细进工件，见 FR-009）。
- **优先级**：Must（M1 定契约，M2 生效）
- **来源**：Salesforce Deployment `Succeeded Partial`；Bulk API `numberRecordsFailed` 不阻断已成功批次

---

## 4. 非功能需求

### NFR-001：性能

- **描述**：plan 阶段不得引入全表扫描级别的额外开销。
- **度量**：schema plan P95 < 2s（200 表）；data simulate 10k 行 < 30s（本机 SQLite）；配置 compare < 1s。
- **优先级**：Should

### NFR-002：可靠性

- **描述**：进程重启后，未完成 run 的状态可从 `task_runs` 恢复（lease 过期后可被重新认领）；staging 原始行不得丢失。
- **度量**：kill -9 后重启，run 状态一致、无重复导入。
- **优先级**：Must

### NFR-003：可观测性

- **描述**：进度经 `JobContext.report_progress` 写入，节流 ≥1s；日志包含 run_key/kind/target/release_id/tenant_id。
- **度量**：任一 run 可在 `task_runs.progress` 看到阶段与计数。
- **优先级**：Must

### NFR-004：安全

- **描述**：迁移工件按租户隔离存放；`apply/rollback/delete` 需权限；审计不可被普通用户删除。
- **度量**：跨租户读取工件返回 403/404；权限矩阵测试通过。
- **优先级**：Must

### NFR-005：兼容性

- **描述**：开发库未迁移 v286 时，租户相关行为保持现有 fail-open（与 T5.5 一致），迁移能力本身不得因此不可用。
- **度量**：未迁移库上 schema/data 轨可运行；日志明确提示租户列缺失。
- **优先级**：Must

### NFR-006：可测试性

- **描述**：三类适配器必须可在 `tmp_path` 临时库上单测，不依赖长驻服务。
- **度量**：单测覆盖 plan/apply/verify/rollback 的正常与失败路径。
- **优先级**：Must

### NFR-007：元数据驱动可扩展性

- **描述**：新增业务对象接入迁移能力 MUST 为零代码（仅注册元模型/配置 profile）。
- **度量**：单测中注册一个临时 `MetaObject`，plan 自动生成候选映射与校验；接入步骤 < 3 步、无迁移模块改动。
- **优先级**：Should

### NFR-008：通用性

- **描述**：适配器协议 MUST 可在不改内核的前提下新增 `kind`（如 `external`）。
- **度量**：内核不出现按 `kind` 的业务分支；新增适配器仅注册即可。
- **优先级**：Should

---

## 5. 外部接口需求

### IF-001：迁移作业定义（内部接口）

- **类型**：作业定义 / 内部 API
- **入口**：`job_definitions.code = 'migration.run'`，`handler = 'migration.run'`
- **参数（params_schema 草案）**：

```json
{
  "kind": "schema | config | data",
  "mode": "plan | simulate | apply | verify | rollback",
  "target": "schema | release:<release_id> | object:<object_type>",
  "options": {
    "plan_hash": "simulate/apply/verify/rollback 必填",
    "env": "default",
    "release_id": "config 轨必填",
    "scope": {"apps": [], "objects": []},
    "profile_name": "data 轨可选，缺省用默认 profile",
    "import_mode": "create | upsert | update_only | delete",
    "file_path": "data 轨 plan 阶段必填",
    "delete_manifest": "delete 模式必填"
  }
}
```

- **错误处理**：参数校验失败在创建 run 前返回 400；执行失败写 `task_runs.error` 并存工件。
- **来源**：`job_definitions` 字段（v246）

### IF-002：迁移 HTTP API（可选，P4）

- **类型**：API
- **入口**：`POST /api/v1/migrations/plan`、`POST /api/v1/migrations/runs`、`GET /api/v1/migrations/runs/<run_key>`
- **请求/响应**：plan 返回 `plan_hash + steps + diff 摘要`；runs 返回 `task_runs` 投影。
- **错误处理**：403（无权限）、409（plan 过期）、422（参数非法）。
- **来源**：当前前端未使用迁移入口，暂列可选。

### IF-003：迁移 CLI（内部/运维）

- **类型**：CLI
- **入口**：`python -m meta.tools.migration <kind> <mode> --target ...`
- **交互**：输出与 IF-001 相同的 plan/结果摘要，退出码 0/1/2（成功/对账失败/参数错误）。
- **来源**：`sync_schema.py` CLI 既有风格

---

## 6. 过渡需求

### TR-001：开发库先完成 v286

- **描述**：迁移作业的租户事实依赖 `tenants` / `tenant_id`，开发库尚未迁移 v286。
- **策略**：M1 之前完成 T5.5（迁移开发库并生成快照基线）。
- **回滚**：保留迁移前备份（`MigrationRunner._backup_db`）。
- **来源**：`tasks.md` T5.5；NFR-005

### TR-002：数据导入行为兼容

- **描述**：现有 `import_cascade` 语义为"staging 失败只告警，不阻断导入"。
- **策略**：迁移 Data 轨作为上层编排复用该语义；`simulate` 为新增模式，不改变默认行为；`import_mode` 缺省 `upsert` 以兼容现状。
- **回滚**：关闭 `migration.run` 作业定义即可回退到原入口。
- **来源**：`import_staging_service.py`

### TR-003：配置安装兼容

- **描述**：`install_app` 已支持覆盖升级与备份（`apps/_backup/`）。
- **策略**：Config 轨在其外层增加 preflight/compare/登记，不改变 `install_app` 契约。
- **回滚**：按 `app_deployments.previous_version` 重装。
- **来源**：`app_installer.py`

### TR-004：schema 快照作为发布基线

- **描述**：`generated_schema.sql` 是发布基线，不得手改。
- **策略**：结构调整必须"元模型 → 生成快照 → 迁移脚本"顺序；verify 以快照为基准。
- **回滚**：回退快照与迁移脚本需同批提交。
- **来源**：`meta/tools/sync_schema.py --generate`

### TR-005：导入入口收敛

- **描述**：`import_from_excel / import_cascade` 长期保留会造成双执行路径。
- **策略**：先加特征测试锁定行为，再把行写入内核抽为 `import_rows`；`import_from_excel` 变为"解析文件 + import_rows"的薄壳，保留一个版本周期后标记 deprecated。
- **回滚**：保留旧入口开关；内核与薄壳并行一个版本。
- **来源**：能力复用原则

### TR-006：迁移能力灰度

- **描述**：新作业定义默认 `inactive`，按环境启用。
- **策略**：先在测试环境启用 schema/data 轨，再启用 config 轨。
- **回滚**：`job_definitions.status=inactive` 即停用入口，不影响底层能力。
- **来源**：NFR-005/NFR-008

---

## 7. 约束与假设

### 7.1 技术约束

- SQLite 无 RLS/VPD，租户隔离必须在应用层强制。
- `task_runs` 是唯一作业账本，`job_run_store` 是唯一写入者。
- 不加第二套调度器；不使用 `pytest` 直接跑测试（统一 `python d:\filework\test.py`）。
- 迁移执行体运行在后台线程，不能依赖 `flask.g`。
- 迁移模块不得引入业务对象硬编码清单（FR-013）。

### 7.2 业务约束

- 配置迁移必须"原子发布"，不能部分成功；数据迁移允许"部分成功 + 重跑"，两者不共用状态表（FR-016）。
- 发布/导入不隐式删除目标数据（SAP + Fusion + Salesforce 共同语义）。
- 重命名不得由名称差异推断，必须显式声明（FR-015）。
- 迁移工件默认保留 30 天；**staging 行**沿用 `import_staging_service` 的 7 天 TTL，但清理 MUST 排除含 `invalid/error` 行的批次（TBD-5）。

### 7.3 假设

- `job_definitions` 可通过迁移 seed 新增作业定义（参考 v247/v271/v275 模式）——已验证。
- `install_app` 返回安装登记 dict，可用于回填部署事实——已验证。
- `import_staging_rows.target_record_id` 已存在，可用于回滚定位——已验证。
- `MetaField` 提供 required/unique/enum/relation 等约束，足以派生映射候选与校验——已验证。
- 0 号租户跨租户视角尚未实现（T4.1），P4 前不做平台作业——已确认。

---

## 8. 优先级与里程碑

| ID | 需求 | 优先级 | 里程碑 | 理由 |
|---|---|---|---|---|
| FR-001 | 统一入口 | Must | M1 | 后续所有能力挂载点 |
| FR-002 | task_runs 唯一事实 | Must | M1 | SSOT 底线 |
| FR-003 | Schema 四阶段 | Must | M1 | 改动最小、收益最快 |
| FR-006 | 幂等 | Must | M1 | 防重复执行 |
| FR-007 | 租户上下文 | Must | M1 | 防 T7.1 重演 |
| FR-008 | 权限审计 | Must | M1 | 安全基线 |
| FR-010 | 取消/超时/重试 | Must | M1 | 复用既有基础设施 |
| FR-012 | 错误码 | Must | M1 | 契约稳定 |
| FR-005 | Data 四阶段 + 模式 | Must | M2 | 影响面最大 |
| FR-013 | 元数据自描述 | Should | M2 | 零代码接入新对象 |
| FR-014 | 依赖显式化 | Should | M2 | 复用级联排序 |
| FR-015 | 重命名显式映射 | Should | M2 | 防"改名=重建"误删 |
| FR-016 | 部分成功显式化 | Must | M1（契约）/M2（生效） | 跨轨统一结果契约 |
| FR-009 | 工件与保留期 | Should | M2 | 大文件与错误批次治理 |
| FR-004 | Config scope+release | Should | M3 | 需新增部署事实表 |
| FR-011 | 对账 | Should | M4 | 依赖前三轨稳定 |
| IF-002 | HTTP API | Could | M4 | 前端暂未使用 |

- **M1**：内核 + Schema 轨 + 租户/权限/审计。
- **M2**：Data 轨（simulate、模式、重跑、自描述对象、依赖 steps、工件）。
- **M3**：Config 轨（`app_deployments`、scope/release、compare、回滚）。
- **M4**：对账完整化、HTTP API、平台跨租户视图。

---

## 9. 变更/设计提案（RFC）

### 9.1 现状分析（As-Is）

**现有架构**

- 作业基础设施：`job_definitions`（v246）、`task_runs`（含 `run_key/params/progress/result/lease/tenant_id`）、`job_run_store`（唯一写入）、`job_executor_registry`（`JobContext`）、`job_handlers.build_default_job_registry`（已注册 `bo_action/import_cascade/export_cascade/print_document/ops`）。
- 结构轨：`MigrationRunner`（锁、心跳、checksum、备份、审计、`run_pending_migrations`、`rollback_migration`、`verify_migration`）。
- 配置轨：`build_package` 产出 `.bip`（`format_version/app_id/version/platform.min/max/sha256`）、`load_manifest`、`install_app`（含备份）。
- 数据轨：`ImportExportService.import_from_excel/import_cascade`、级联顺序 `_get_cascade_object_types/_sort_by_hierarchy`；`ImportStagingService` 写 `import_staging_rows`（5 状态 / 6 错误码 / TTL 7 天）。
- 元模型：`MetaObject/MetaField` + `registry`；租户分类 `tenancy.PLATFORM_TABLES/TENANT_SCOPED_TABLES`。

**现有问题**

1. 三轨无统一 plan/preview 与统一审计。
2. 配置轨无"已部署状态"事实，无法可靠 diff/回滚。
3. 数据轨无 `simulate`、无显式导入模式、无按 run 回滚入口。
4. 迁移执行无统一租户上下文注入点。
5. 对象接入依赖硬编码/约定，未从元模型派生。
6. 入口分散导致权限模型不一致。

**相关代码路径**

- `meta/core/migration_runner.py`
- `meta/tools/sync_schema.py`
- `meta/core/app_package.py` / `app_installer.py` / `app_loader.py`
- `meta/core/job_run_store.py` / `job_executor_registry.py`
- `meta/handlers/job_handlers.py`
- `meta/services/import_staging_service.py`
- `meta/services/import_export_service.py`
- `meta/core/tenancy.py`

**外部参考（本次研究）**

- Oracle Fusion：FSM Configuration Package + Compare Setup Data；FBDI/Import Management（Import Map / Import Activity / Interface Table / Purge）；Sandbox 元数据发布。
- SAP：Migration Cockpit（Migration Object 自描述 + Simulation + 三种取数方式）；Transport / CBC Release；Clean Core。
- Salesforce：Metadata API（单事务 + `rollbackOnError` + `Succeeded Partial`）；Change Set（不能删除/重命名、无版本、无回滚）；Unlocked Package 2GP（版本不可变）；Data Loader / Bulk API 2.0（单 job 单对象、逐行结果、不可回滚）；`destructiveChanges.xml` 显式删除；字段删除 15 天软删窗口。
- 注：SAP 官方原文本次检索受限，机制部分按公开文档共识处理；Salesforce 以官方文档与 Developers Blog 为准。

### 9.2 目标状态（To-Be）

```
job_definitions(code='migration.run')
        │
        ▼
   task_runs（唯一作业事实：params/progress/result/lease/tenant_id）
        │
   MigrationKernel（薄编排：选适配器 / 校验 plan_hash / tenant_scope / 审计）
   ├─ plan()    → MigrationPlan{steps, plan_hash, artifacts}
   ├─ simulate()→ VerificationReport（仅 data）
   ├─ apply()   → StepResult[]
   ├─ verify()  → VerificationReport
   └─ rollback()
        │
        ├─ SchemaAdapter ──► sync_schema --diff / MigrationRunner
        ├─ ConfigAdapter ──► app_package / app_loader / app_installer / app_deployments
        └─ DataAdapter   ──► ImportExportService / ImportStagingService / migration_profiles
```

**关键变化**

1. 新增 `migration.run` 执行器与适配器协议（不改调度层）。
2. 新增 `app_deployments`（配置轨唯一事实，含 `release_id/scope`）。
3. 新增 `migration_profiles`（迁移对象定义，元数据派生）。
4. 数据轨新增 `simulate` 与显式导入模式；按 run 回滚；不新增批次表。
5. 统一 `tenant_scope`、权限、审计、工件治理。

### 9.3 详细设计

#### 9.3.1 三原则的落地规则

| 原则 | 落地规则 | 反例（禁止） |
|---|---|---|
| 单一事实 | 状态只在 `task_runs`；结构只在 `schema_migrations`；配置只在 `app_deployments`；行只在 `import_staging_rows`；汇总实时聚合 | 在 `task_runs` 存 `success_count`；在 `app_deployments` 存 `current_version` |
| 元数据驱动 | 迁移对象=profile 数据；结构/映射/校验/依赖/幂等键从元模型派生 | `if object_type == "orders"` 这类分支 |
| 能力复用 | 适配器只编排；底层模块可独立使用 | 自建调度、自建 staging、自建 DDL 执行器 |

#### 9.3.2 适配器协议

```python
class MigrationAdapter(Protocol):
    kind: str  # schema | config | data

    def plan(self, ctx: JobContext, params: dict) -> MigrationPlan: ...
    def simulate(self, ctx: JobContext, plan: MigrationPlan) -> VerificationReport: ...  # 可选
    def apply(self, ctx: JobContext, plan: MigrationPlan) -> list[StepResult]: ...
    def verify(self, ctx: JobContext, plan: MigrationPlan) -> VerificationReport: ...
    def rollback(self, ctx: JobContext, plan: MigrationPlan) -> list[StepResult]: ...
```

`MigrationPlan`：`kind`、`target`、`steps[]`（含 `object/action/depends_on/reason`）、`plan_hash`（对规范化 steps 做 sha256）、`artifacts[]`、`created_at`。

内核职责（唯一）：选适配器、校验 `plan_hash`、`tenant_scope`、写 `task_runs.result`、发审计/通知。**不包含任何业务规则，不出现按 kind 的业务分支**（适配器注册表分派）。

#### 9.3.3 单一事实源矩阵

| 事实 | 落点 | 写入者 | 读取者 |
|---|---|---|---|
| 作业状态/参数/进度/结果 | `task_runs` | `job_run_store` | 内核、API/CLI |
| 结构已应用版本 | `schema_migrations` | `MigrationRunner` | SchemaAdapter |
| 配置已部署版本 | `app_deployments`（新增） | ConfigAdapter | ConfigAdapter/UI |
| 迁移对象定义 | `migration_profiles`（新增） | 配置/管理入口 | 三轨 plan |
| 数据原始行/行状态 | `import_staging_rows` | `ImportStagingService` | DataAdapter/报告 |
| 业务结果 | 业务表 + `tenant_id` | 现有写入服务 | 全平台 |

硬约束：**汇总计数不落列**；**工件不进表**；**删除清单不落库为隐含状态**（必须显式输入并留工件）。

#### 9.3.4 元数据模型驱动的迁移对象

**对象定义（`migration_profiles`）**

```json
{
  "object_type": "sales_orders",
  "profile_name": "default",
  "version": 1,
  "source_structure": [{"column": "订单号", "type": "string"}],
  "target_structure": "derived",
  "bindings": [
    {"source": "订单号", "target": "code", "transform": null, "default": null}
  ],
  "validation_rules": "derived",
  "dependencies": "derived",
  "idempotency_key": ["code"],
  "import_mode_default": "upsert"
}
```

**派生规则（单一来源：元模型）**

| 迁移要素 | 派生来源 | 复用模块 |
|---|---|---|
| 目标结构 | `MetaObject.get_persistent_fields()` | `meta/core/models.py` |
| 映射候选 | 字段 id/name 同名匹配 + 类型兼容 | `ImportExportService._auto_map_fields` |
| 必填校验 | `MetaField.required` | 元模型 + `_prepare_data` |
| 唯一/幂等 | `MetaField.unique` + 显式 `idempotency_key` | 元模型 + 唯一索引 |
| 枚举校验 | 字段 `enum` / 关联字典 | `filter_service` / 平台表 |
| 外键存在性 | `ui.relation` / FK 字段 | `QueryBuilder` / `MetaObject` |
| 依赖顺序 | 外键 + 层级元数据 | `_get_cascade_object_types/_sort_by_hierarchy` |
| 租户谓词 | `tenancy` 三分类 + `has_tenant_column` | `meta/core/tenancy.py` |
| 权限 | action/permission 元数据 | `permission` 服务 |

**硬约束**：`target_structure/validation_rules/dependencies` 允许写 `"derived"`，但执行时必须现算并与元模型一致；若元模型变化导致不一致，plan 失败并输出差异（避免"配置漂移"）。

**重命名规则（FR-015）**：`bindings[]` 支持 `rename_from` 字段。未声明时，目标字段视为"未映射"（`UNMAPPED_TARGET` 告警 + 排除），**禁止**由"来源字段名消失"推导删除步骤。`destructive: true` 只能来自显式 `delete_manifest`。

#### 9.3.5 数据模型

**新增表 `app_deployments`（配置轨唯一事实）**

```sql
CREATE TABLE IF NOT EXISTS app_deployments (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    release_id       VARCHAR(200) NOT NULL DEFAULT '',
    scope            TEXT,                   -- JSON: {apps:[], objects:[]}
    app_id           VARCHAR(200) NOT NULL,
    version          VARCHAR(200) NOT NULL,
    package_sha256   VARCHAR(200) NOT NULL,
    env              VARCHAR(200) NOT NULL DEFAULT 'default',
    status           VARCHAR(200) NOT NULL,  -- applied / partial / rolled_back
    previous_version VARCHAR(200),
    rollback_ref     VARCHAR(200),
    plan_hash        VARCHAR(200),
    applied_at       DATETIME,
    created_at       DATETIME NOT NULL,
    tenant_id        INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_app_deployments_version
    ON app_deployments (tenant_id, app_id, version, package_sha256, env);
```

> 唯一索引首列必须是 `tenant_id`（v286 租户约定：所有表唯一索引首列 `tenant_id`）。
> `app_deployments` 与 `migration_profiles` 为运行期迁移表，**不写入 `meta/schemas/generated_schema.sql`**，由迁移脚本自建。

"当前已部署版本" = `status='applied'` 中 `applied_at` 最大的一行；**release 状态 = 同一 `release_id` 下各行聚合**，不设可变汇总列。

**新增表 `migration_profiles`（迁移对象定义）**

```sql
CREATE TABLE IF NOT EXISTS migration_profiles (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    object_type      VARCHAR(200) NOT NULL,
    profile_name     VARCHAR(200) NOT NULL DEFAULT 'default',
    version          INTEGER NOT NULL DEFAULT 1,
    source_structure TEXT,
    target_structure TEXT,                   -- "derived" 或 JSON
    bindings         TEXT NOT NULL,
    validation_rules TEXT,                   -- "derived" 或 JSON
    dependencies     TEXT,                   -- "derived" 或 JSON
    idempotency_key  TEXT,                   -- JSON 数组
    import_mode_default VARCHAR(50) DEFAULT 'upsert',
    created_at       DATETIME NOT NULL,
    tenant_id        INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_migration_profiles
    ON migration_profiles (tenant_id, object_type, profile_name, version);
```

**复用表（不新增）**

- `import_staging_rows`：现有列已满足（`batch_run_id/batch_no/object_type/row_no/raw_payload/status/error_*/target_record_id/tenant_id`）。
- `task_runs`：现有列已满足（`run_key/params/progress/result/lease_until/tenant_id/attempt`）。

#### 9.3.6 作业定义与执行器注册

- 迁移脚本 seed 一条 `job_definitions`：`code='migration.run'`、`handler='migration.run'`、`params_schema` 见 IF-001、`concurrency_group='migration'`（同组串行）、默认 `status='inactive'`（灰度，TR-006）。
- `job_handlers.build_default_job_registry` 增加注册：`registry.register('migration.run', make_migration_executor(data_source))`。
- 执行器内部按 `params['kind']` 从**适配器注册表**取实例，禁止在 handler 内写业务逻辑。

#### 9.3.7 三轨流程

**Schema**

| 阶段 | 实现 | 产物 |
|---|---|---|
| plan | `sync_schema --diff`（只读） | DDL diff 工件 + `plan_hash` |
| apply | `MigrationRunner.run_pending_migrations()` | `schema_migrations` 新记录 |
| verify | `sync_schema --check --against snapshot` | 漂移列表 |
| rollback | `MigrationRunner.rollback_migration()` | 回退记录 + 审计 |

**Config（scope + release）**

| 阶段 | 实现 | 产物 |
|---|---|---|
| plan | `load_manifest` + 平台版本/BO 依赖校验 + 读 `app_deployments` 计算目标 diff | 新增/覆盖/删除清单 + compare 报告 |
| apply | 按 steps 顺序 `install_app(...)`，同一 `release_id` 写入 `app_deployments` | 发布事实 |
| verify | scope 内各 app 版本/对象存在性 | 差异列表 |
| rollback | 按各 app 的 `previous_version + rollback_ref` 逆序重装 | 回退事实 |

**Data（simulate 先行）**

| 阶段 | 实现 | 产物 |
|---|---|---|
| plan | 解析文件 → 写 staging（`pending`） | 行数 + 错误码分布 |
| simulate | 校验并置 `valid/invalid`，**不写业务表** | 错误报告（可重复跑） |
| apply | 仅 `valid` 行按 `import_mode` 写入 → 回填 `imported/skipped + target_record_id` | 行级结果 |
| verify | 对象级聚合 + 目标行数 + 孤儿 FK | 对账报告 |
| rollback | 按 `batch_run_id + target_record_id` 反删本 run 的 insert 行 | 删除计数 + 补偿清单 |

实现细节：把 `import_from_excel` 中"行 → 业务表"的核心抽取为内部 `import_rows(rows, object_type, import_mode, ...)`；`import_from_excel` 变为"解析文件 + 调用 `import_rows`"；`import_cascade` 同样复用，保证单一执行路径。

#### 9.3.8 状态机与幂等

- run 状态：沿用 `task_runs.status` 既有词表。
- staging 状态：`pending → valid|invalid → imported|skipped`（现有）。
- `plan_hash`：对 `steps` 规范化 JSON（键排序、去时间戳）做 sha256；simulate/apply/verify/rollback 必须携带。
- `run_key`：`migration:{kind}:{target}:{plan_hash}`；相同 key 不新建 run。
- 导入模式：`create`（已存在即错）/`upsert`（默认）/`update_only`（不存在即错）/`delete`（显式清单 + 独立授权）。
- 部分成功：`result.partial + result.by_object[]`（FR-016）；**Config 轨禁止 partial**，`task_runs.status` 不新增枚举值。
- staging 清理：沿用 `import_staging_service` 的 7 天 TTL，但清理 SQL MUST 排除含 `invalid/error` 行的批次（TBD-5）；工件保留 30 天（FR-009）。

#### 9.3.9 租户与权限

- 创建 run 时确定 `tenant_id`（当前上下文，平台作业显式传 0）。
- 执行入口：`with tenant_scope(run.tenant_id):` 包住 adapter 调用。
- 权限点：`migration:plan` / `migration:apply` / `migration:rollback` / `migration:delete`（`resource_type='migration'`）；`rollback` 与 `delete` 默认仅平台运维。`plan|compare|simulate|verify` 统一归 `migration:plan`，不按 kind 再拆码。
- 工件目录：`.runtime/migration/<tenant_id>/<run_key>/`，跨租户不可读。

#### 9.3.10 工件与结果

- `task_runs.result`：`{summary, artifacts:[{name,path,sha256}], verification:{ok,by_object,mismatches}}`，< 8KB。
- 工件：DDL diff、compare 报告、错误 CSV、配置 diff JSON；默认 30 天，错误批次不随 TTL 清理。

#### 9.3.11 复用边界（明确不做什么）

| 不新建 | 复用 |
|---|---|
| 调度器/重试 | `job_dispatcher / job_run_store / JobContext` |
| 迁移批次表 | `task_runs` |
| staging 表 | `import_staging_rows` |
| ETL/映射引擎 | `ImportExportService.import_rows` + 元模型 |
| DDL 执行器 | `MigrationRunner` |
| 配置安装器 | `app_installer.install_app` |
| 对象白名单 | `registry` + `migration_profiles` |
| 租户表分类 | `tenancy.py` |

#### 9.3.12 外部对标与条款映射（四家共识）

| 维度 | Oracle Fusion | SAP S/4HANA | Salesforce | 本 Spec |
|---|---|---|---|---|
| Schema 单元 | 元数据对象 + FSM 配置包 | 表/对象 + Transport | CustomObject/CustomField（metadata component） | 迁移脚本 + `schema_migrations`（FR-003） |
| Schema 与 Config 是否分轨 | 分 | 分 | **合**（同一 Metadata API） | **分**：SQLite DDL 不可回滚，且事实源不同（FR-003/FR-004） |
| 发布制品 | 配置包 zip | Transport Request / CBC Release | 包版本（不可变）/ Change Set | `.bip` + `package_sha256`（FR-004） |
| 删除语义 | 不隐式删 | 不隐式删 | `destructiveChanges.xml` 显式清单 | 显式清单，默认不删（FR-004 + TBD-2） |
| 事务性 | 分段、部分成功 | 按请求、部分成功 | metadata 单事务；data 逐行部分成功 | Config 原子；Data 部分成功（FR-016） |
| 回滚 | 重导旧包 | 反向 Transport | metadata 无内置（重部署旧版）；data 无 | 重装旧版 / 反删 insert / 补偿清单（TBD-4） |
| 数据回滚 | 无 | 无 | 无；事前 export 即回滚计划 | simulate 输出回滚快照范围（FR-005） |
| 并发控制 | 按请求 | 传输队列 | 单 org 同时只处理一个部署 | `concurrency_group='migration'`（FR-006） |
| 错误结果 | 错误批次保留 | 迁移监视器 | 逐行 error CSV | `import_staging_rows` + 工件（FR-009/FR-011） |
| 对象接入 | Import Map 复用 | Migration Object 自描述 | metadata component 天然自描述 | `migration_profiles` + 元模型派生（FR-013） |

**四家共识（共识即需求依据）**

1. 发布/导入**不隐式删除** → FR-004、TBD-2。
2. 数据迁移**无自动回滚** → FR-005、TBD-4；plan/simulate 必须输出回滚快照范围。
3. 错误行**逐行持久化**，不随批次结束清理 → FR-009、TBD-5。
4. 制品**不可变 + 版本可追溯**；升级 = 装新版本，回滚 = 装旧版本 → FR-004、`app_deployments.previous_version`。
5. 执行单元 = **单对象 + 依赖顺序** → FR-014（Salesforce「单 job 单对象」、SAP Migration Object）。

**Salesforce 独有、本 Spec 采纳**

- 部分成功是一等结果 → FR-016（但不新增 `task_runs.status` 枚举值）。
- 删除清单是独立制品且依赖被引用时保守阻断 → FR-004 / FR-014。
- 重命名不自动推断 → FR-015。
- 数据侧「预导出即回滚计划」→ FR-005 simulate 输出、FR-009 工件。

**明确不吸收**

- **单事务元数据管道**：SQLite DDL 不可回滚，且结构与配置事实源不同（`schema_migrations` vs `app_deployments`），合并会破坏单一事实源。
- **Change Set 的无版本/无回滚**：不采纳；Config 轨要求 `release_id + previous_version`。

### 9.4 备选方案

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| A. 新建 `migration_jobs` + 自建调度 | 语义直观 | 与 `task_runs` 双账本；重复实现租约/重试/审计 | 否决 |
| B. 复用 `task_runs` + 适配器（本方案） | 单一事实、能力复用、改动小 | 需在 `job_handlers` 增加执行器 | **采纳** |
| C. 三轨独立入口，只加统一 CLI | 改动最小 | 无统一权限/审计/租户；配置仍无事实 | 否决 |
| D. 配置与数据共用 staging | 表更少 | 原子发布 vs 部分成功语义冲突 | 否决 |
| E. 迁移对象硬编码清单 | 实现快 | 新对象需改代码，违背元数据驱动 | 否决 |
| F. 单独建 `app_releases` 表 | release 状态直观 | 与 `app_deployments` 双写；release 可由行聚合 | 否决（用 `release_id` 聚合） |

### 9.5 实施与迁移计划

**实施顺序**（任务级拆解见本目录 `tasks.md`）

1. **M0 前置**：开发库迁 v286 + 快照基线（TR-001）；`job_definitions`/`job_handlers` 接线方式复核。
2. **M1 内核 + Schema 轨**：
   - 新增 `meta/core/migration/`（`protocol.py`、`kernel.py`、`registry.py`、`schema_adapter.py`）。
   - 新增迁移脚本（编号实施期取最大号 +1，拆两个文件）：`app_deployments`、`migration_profiles` + seed `job_definitions.migration.run`（inactive）。
   - `job_handlers` 注册 `migration.run`；`result` 契约含 `partial/by_object`（FR-016 契约先行）。
   - 单测：plan/apply/verify/rollback + plan_hash + 租户 + 适配器注册 + 幂等。
3. **M2 Data 轨**：抽取 `import_rows`；`simulate`、`import_mode`、按 run 回滚、错误批次 TTL 豁免、`migration_profiles` 派生、依赖 steps、rename 显式映射（FR-015）。
4. **M3 Config 轨**：`install_app` 编排、scope/release/compare、`app_deployments` 写入与回滚。
5. **M4 收敛**：对账完整化、HTTP API 契约落地（若启用）、平台租户只读跨租户视图。

**风险与缓解**

| 风险 | 缓解 |
|---|---|
| 开发库未迁 v286，租户事实不成立 | 先完成 T5.5；未迁移时明确告警并 fail-open |
| `import_from_excel` 抽取引发回归 | 先加特征测试锁定行为，再抽取（TR-005） |
| 配置"半安装" | 依赖 `install_app` 既有 `apps/_backup/` + 失败不登记 |
| 相同业务键并发重跑 | `concurrency_group='migration'` 串行 + 行级唯一索引 |
| 元模型变更导致 profile 漂移 | plan 校验 derived 结构，不一致即失败并输出差异 |
| 工件泄漏跨租户 | 路径含 tenant_id + 权限校验 |

**测试策略**

- 单元：三适配器的 plan/simulate/apply/verify/rollback（`tmp_path` 临时库）；plan_hash 稳定性；幂等；派生规则（映射/校验/依赖）。
- 单元（元数据驱动）：注册临时 `MetaObject`，验证零代码生成 plan（NFR-007）。
- 集成：seed job_definition → 创建 run → 执行 → 校验 `task_runs` 与域账本一致。
- E2E（可选）：CLI 三轨各一次；HTTP API 接入后补。
- 统一入口：`python d:\filework\test.py --file <path>`（禁直接 pytest）。

**回滚计划**

- 代码回滚：`job_definitions.status=inactive`，恢复原入口。
- 数据回滚：Schema 用 `rollback_migration`；Config 用 `rollback_ref`；Data 用 `target_record_id` 反删。
- 新表 `app_deployments` / `migration_profiles` 为纯增量，保留不删。

---

## 10. TBD 列表

| ID | 事项 | 状态 | 决议 / 下一步 |
|---|---|---|---|
| TBD-1 | `app_deployments` / `migration_profiles` 迁移编号 | **Resolved** | 不硬编码 v287：实施时扫描 `meta/migrations/` 取最大号 +1；**拆两个迁移文件**降低并行冲突；合入前复核并行会话编号 |
| TBD-2 | 配置发布是否隐式删除目标端多余对象 | **Resolved** | 否。发布只增改；删除必须显式清单 + 人工确认（SAP Transport + Oracle FSM + Salesforce destructiveChanges 三源） |
| TBD-3 | 是否提供 HTTP API | **Resolved** | P4 暂不实现；先定契约：API 只做"创建 run + `task_runs` 只读投影"，迁移逻辑不得进入 API 层 |
| TBD-4 | Data 轨回滚是否恢复 update 行旧值 | **Resolved** | 否。只反删本 run 的 insert 行；update 行输出补偿清单；plan/simulate 输出回滚快照范围（SAP/Fusion/Salesforce 均无业务数据自动回滚） |
| TBD-5 | 工件/staging 保留期 | **Resolved** | 工件 30 天；staging 沿用 7 天 TTL，但清理 MUST 排除含 `invalid/error` 行批次，直到人工确认或显式 purge |
| TBD-6 | `migration_profiles` 是否纳入 M2 | **Resolved** | 纳入 M2；它同时承载映射与对象自描述（Fusion Import Map / SAP Migration Object） |
| TBD-7 | 平台租户（0）作业授权模型 | **Resolved** | 不阻塞 M1；平台租户**只读跨租户**（plan/verify 可看全部），apply MUST 带目标 `tenant_id` + 审计；T4.1 完成后再开跨租户写 |
| TBD-8 | `delete` 导入模式的审批链路 | **Resolved** | 不做多级审批流：平台运维专属 + 显式清单 + `plan_hash` 二次回填确认 + 审计；租户管理员申请留作后续扩展（三家均无页面级审批） |
