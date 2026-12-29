# AGENTS.md — excel-to-diagram 项目行为指引

> 本文件是跨 IDE 兼容的轻量级行为指引（Trae / Cursor / Claude Code 均可读取）。
> 详细规则见 `.trae/rules/` 目录；**先按下面路由跳转，不要整库通读**。

## 知识入口与任务路由（先看这里）

| 我要做什么 / 找什么 | 入口 |
|---|---|
| 环境 / 端口 / worktree / service_manager 槽位 | [docs/agent/ENV_AND_PORTS.md](docs/agent/ENV_AND_PORTS.md) |
| Tier-1 工具命令、测试证据、退出码 | [docs/agent/TOOLS.md](docs/agent/TOOLS.md) |
| 任务 playbook（开发/迁移/flag/发布/变更/门禁/运维/交接） | [docs/playbooks/INDEX.md](docs/playbooks/INDEX.md) |
| 知识准入与维护规则 | [docs/agent/KNOWLEDGE_POLICY.md](docs/agent/KNOWLEDGE_POLICY.md) |
| 空白 Agent 入口演练记录 | [docs/agent/BLANK_AGENT_DRILL_2026-12-21.md](docs/agent/BLANK_AGENT_DRILL_2026-12-21.md) |
| 按任务查规则 | [.trae/rules/AGENT_INDEX.md](.trae/rules/AGENT_INDEX.md) |
| 文档总导航 | [docs/INDEX.md](docs/INDEX.md) |
| 测试分层 / 夹具 / lint | [docs/testing/README.md](docs/testing/README.md) |
| 治理/质量门禁启用与运维 | [docs/runbooks/quality-gate-enablement.md](docs/runbooks/quality-gate-enablement.md)、`docs/TODO_LONGTERM.md` |
| 知识/规范健康检查 | `python scripts/check_agent_knowledge.py --strict` |

> 真源优先级：代码/配置/测试/统一台账 > spec/runbook > 历史 handoff/incident。`docs/` 下 `HANDOFF_*`、`V007.*`、`DEPLOY_HANDOVER_*` 等仅作历史档案。

## 核心铁律

### 1. 测试入口
- **禁止** `pytest` 或 `python -m pytest`
- **唯一合法入口**: `python d:\filework\test.py --failed` / `--all` / `--single` / `--file`
- `--all` 并行有假失败，必须再跑 `--failed` 串行确认

### 2. PowerShell 安全
- **禁止** `curl`（是 Invoke-WebRequest 别名，会卡死）→ 用 `curl.exe` 或 `Invoke-RestMethod`
- **禁止** `head` / `tail` / `grep` / `cat`（不存在）→ 用 `Select-Object` / `Select-String` / `Get-Content`
- Git `stash@{0}` 必须用变量包裹：`$stashRef = 'stash@{0}'`
- 路径统一用正斜杠 `/`

### 3. 服务管理
- **禁止** `npm run dev` / `python dev.py` 启停服务
- **唯一入口**: `powershell -File scripts/service_manager.ps1 start/stop/restart/status`
- **禁止** `Get-Process python` 判断状态（sandbox 隔离不可靠）
- **禁止** `taskkill /F /IM python.exe` 野蛮杀进程

### 4. 认证方式
- 项目用 **httpOnly cookie** 认证，不是 Bearer token
- 跨进程测试用 `requests.Session()` + dev-login

### 5. 数据库保护
- **严禁** 直接读写 `meta/architecture.db`
- DB 操作走 `batch_save` action
- 测试时 test.py 自动快照 + 校验

### 6. 多 Agent 协作
- 必须用 `scripts/agent_bootstrap.ps1` 创建独立 worktree
- **禁止** 在主工作树 commit（会导致其他 Agent 工作被 stash 回滚）
- 端口隔离：`AGENT_PORT` 环境变量（agent_bootstrap 3011–3019，主实例 3010；与 service_manager 私有槽位是两套体系，见 `docs/agent/ENV_AND_PORTS.md`）

### 7. 服务层数据访问 / 状态投影约定（防漂移，硬约束）
新建 BO / 领域 service（`meta/services/`）必须遵守，违反会被
`meta/tests/service/service/test_service_style_guard.py` 拦下：
- **简单单表增改走抽象**：`ds.insert(table, dict)` / `ds.update(table, id, dict)`；
  仅当需要原生语义（`COALESCE` 首次写入、`WHERE` 非主键、跨表/聚集、DDL）时才用
  `ds.execute` / `ds.query`，并在守卫基线中登记（新文件基线为 0）。
- **父状态只经投影框架写**：`work_order_operations.status` / `batches.quality_status`
  不得手写 `UPDATE ... status`；改用 `apply_projection(...)`，
  归约算法注册到 `meta/services/status_reducers.py`（`reduce_statuses`）。
- 参考实现：`meta/core/status_projection.py`、`meta/services/status_reducers.py`、
  `meta/services/work_execution_service.py`。
- **租户谓词（硬约束）**：`meta/services/`、`meta/api/` 新增或修改的 raw SQL 查询必须
  带 `tenant_id`，或走 `meta.core.tenant_sql_guard` 的 `apply_tenant_scope` /
  `tenant_condition`（运行期 enforce 默认开启）。新增文件出现绕过会被
  `meta/tests/service/tenant/test_tenant_paths_all.py`（`-k raw_sql` 用例）直接拦下（按文件快照零容忍），
  存量文件只降不升；**不得**为通过而抬高基线（rebaseline 需写 reason 并人工审）。

### 8. 平台分层（L0–L5，改 `meta/services/` 前必查）

- **层归属唯一真源**：`meta/tests/layering_baseline.json` 的 `layers` 段（`order` / `definitions` / `layer_exceptions`），管**依赖方向**。新增 `meta/services/*.py`（含子包）必须命中 `module_patterns`，**未命中即失败（G1）**，守卫 `test_layering_contract.py::test_every_service_module_has_layer`；确需豁免只能登记 `layers.layer_exceptions` 并带 owner/到期。
- **域归属唯一真源**：同文件 `domains` 段（`definitions` D01–D10 / X1–X3 / P01–P06 + `order` + `ports`），管**业务归属**，`unclassified_policy: fail` 要求每个服务模块恰好命中一个域或平台桶。两套坐标并行、互不替代；只查 `layers` 会漏掉域归属约束。守卫：`test_layering_contract.py::test_every_service_module_has_domain` / `test_domain_dependency_ratchet`。
- **依赖方向**：L1 仅依赖 L0；L2 依赖 L0–L1；L3 依赖 L0–L3 + L5（写 L4 只允许经 `inventory_posting_service`）；L4 依赖 L0–L2 + L4 + L5；L5 横切只依赖 L0–L2，**不得依赖 L3/L4**。下层不得反向 import 上层。
- **守卫**：`meta/tests/test_layering_contract.py`（层方向 / 裸组织域谓词 / core→services 棘轮）、`meta/tests/architecture/test_layer_write_boundaries.py`（跨域写表 / 余额只读）、`meta/tests/architecture/test_task_derivation_guard.py`（禁止新增任务类表）。
- **完整口径**：`docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md`（FR-001~FR-014）；域划分背景见 `docs/architecture/16-platform-layering-and-domain-partition.md`。
- 守卫失败**不得**放宽 `layering_baseline.json`（只降不升）；确需越层走 `cross_layer_exceptions` 并在 Spec 登记。

### 9. 远程 Linux 机（tcloud-dev）执行约束（硬约束，优先级高于本地习惯）

> 背景：VM-0-9 规格 4 vCPU / 3.66 GB 内存 / 40 GB 云盘。实测 `vite build` 峰值 RSS 2.0 GB、
> 105–121 s 后 V8 堆溢出 `exit 134`（成功率 0/2）；单会话 agent 常驻约 646 MB RSS + 425 MB swap。

- **禁止**在本机跑 `npm run build` / `vite build` / `npm run build:raw` 做验证。构建只在本地
  Windows 机或 CI 上做；远程只接收产物。
- 前端验证**只用** `node node_modules/vite/bin/vite.js preview --port <port>` 或已运行的服务端口，
  改动后看 `curl -s -o /dev/null -w '%{http_code} %{time_total}' http://127.0.0.1:<port>/`。
- **禁止**跑全量 pytest；**禁止** `-n`/xdist 并行（每 worker 一份 platform seed 库约 110 s、
  约 90 MB RSS）。只允许单文件：`TEST_ENTRY=1 .venv/bin/python -m pytest <单个文件> -q`。
- `pytest` 直接调用会被 `meta/tests/conftest.py::_block_unguarded_entry` 直接 `os._exit(1)`，
  其提示里的 `d:\filework\test.py` 是 Windows 路径，Linux 上不存在；临时绕法只用
  `TEST_ENTRY=1` + 单个文件，事后在该 worktree 内恢复 DB 快照。
- **每轮先产出最小可运行改动**，再写分析/spec。禁止连续多轮只读代码不落代码
  （2026-12-28 曾出现 7 小时零提交）。
- **agent 并发上限 = 1**。内存余量约 2.2 GB，第二个会话栈 + 任何构建/浏览器都会触发 OOM 与 swap 抖动。
- 大范围搜索必须带路径限定且避开 `.venv/`、`node_modules/`、`test_temp/`、`__pycache__/`。

## 技术栈

- **前端**: Vue 3 + TypeScript + Vite + Element Plus + Pinia
- **后端**: Python 3.11 + Flask + Waitress + SQLite
- **测试**: Vitest + MSW（前端）/ test.py + pytest（后端）/ Playwright（E2E）
- **脚本**: PowerShell 5.1（Windows）

## 目录结构

```
src/          前端源码（Vue 组件、API 层、状态管理）
meta/         后端源码（API 路由、核心逻辑、数据模型）
scripts/      运维脚本（service_manager、agent_bootstrap）
tests/        E2E 测试
meta/tests/   后端单元/集成测试
```

## 搜索与理解约定

> 目标：三次工具调用内定位到正确文件。仓库 6800+ 文件 / 220 万行，全局 grep 会淹没在测试代码里。

- **先读地图，再搜索**：定位后端模块先看 `meta/README.md`（目录职责 + 最常改的 10 个文件）与 `meta/services/INDEX.md`（常见任务直达表 + import_export 拆分索引；域归属以 baseline `domains` 段为唯一真源），不要一上来全局 grep。
- **搜业务逻辑排除测试（硬约束）**：仓库 3778 个 `.py` 文件中 `test_*.py` 占 1528 个（40%），且与生产代码大量同名（`conftest.py` ×7、`test_api.py` ×3）。Grep **必须**传 `path` 限定到 `meta/services/` / `meta/core/` / `meta/api/` / `src/`，不要从仓库根目录搜。
- **表结构以 YAML 为准**：字段与 BO 定义看 `meta/schemas/*.yaml`，DDL 由 `meta/core/schema_generator.py` 推导；**不要**从 `meta/migrations/` 反推当前表结构（那是 392 个历史变更记录）。
- **超大文件只做局部修改**：`src/views/ComponentComparison.vue`（8392 行）、`meta/core/yaml_loader.py`（4175 行）、`meta/api/bo_api.py`（3987 行）等不要整文件读，先用 Grep 拿行号，再按 `offset/limit` 读局部。`meta/services/import_export_service.py` 已拆为 87 行门面 + `meta/services/import_export/` 下 22 个 Mixin，改导出/导入能力请直接读对应 Mixin（方法映射见 `meta/services/INDEX.md`）。`meta/services/customer_invoice_service.py` 同样已拆为 250 行门面 + `meta/services/customer_invoice/` 下 12 个 Mixin，改开票逻辑请直接读对应 Mixin（映射见 INDEX.md 文末）。`meta/services/receipt_service.py` 已拆为 190 行门面 + `meta/services/receipt/` 下 14 个 Mixin，改收货逻辑请直接读对应 Mixin（映射见 INDEX.md 文末）。
- **通用能力用 core 单点**：时间串 / 空值 / 数值用 `meta/core/coercion.py`，行读写骨架与表/列探测用 `meta/core/repository_support.py`，租户作用域查询与事务包裹用 `meta/core/data_access.py`（`scoped_query` / `atomic`），分页用 `meta/core/sql_paging.py`（`page_query`），IN 列表用 `meta/core/sql_predicates.py`（`in_clause`），分页参数用 `meta/core/query_spec.py`（`parse_query_spec`），建单取 id 与用户上下文用 `meta/core/action_kernel.py`（`created_id` / `inject_user_context`），校验报错用 `meta/core/exceptions.py`（`raise_validation`），控制参数读取用 `meta/core/parameter_reader.py`，表名解析用 `MetadataResolver.table_name`，任务事件写入用 `meta/core/task_event_schema.record_task_event`；新增 service 不得再复制这些 helper（清单见 `meta/services/INDEX.md`「通用能力 SSOT」，棘轮见 `meta/tests/test_ssot_adoption_ratchet.py` / `test_ssot_convention_ratchet.py`）。
- **一次性脚本放 `scripts/`**：不要再把 `check_*.py` / `verify_*.py` / `_tmp_*.py` 丢进 `meta/` 包根目录（不会被 pytest 收集，也不会被任何代码引用）。
