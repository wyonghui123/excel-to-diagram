# DocFlow 元数据驱动与平台能力补齐实施计划与任务拆解（2026-12-22）

> 状态：已完成（S0–S7 已落码：S7-01~08 完成；S7-07 Vitest 5 passed；S8 评估备忘与 4 项 trigger_gates 已登记，不落运行逻辑；S9 逆向/红字与退货为独立规格，S9-0 决策冻结 + S9-1 只读基础已落码，S9-2 写入因结构化身份前置阻断）
> 对应规格：[spec-doc-flow-metadata-platform-2026-12-22.md](./spec-doc-flow-metadata-platform-2026-12-22.md)
> 执行分支建议：独立 worktree（如 `docflow-plan-worktree`，分支 `agent/docflow-plan`），不写脏主工作树。
> 单一事实：代码/配置/迁移/schema > ADR > 既有 owner spec > 规格/本计划 > TODO/派生摘要。任务只引用 owner 与证据，不复制实现口径。

---

## 0. 执行约束与完成定义（DoD）

### 0.1 约束

- 测试唯一入口：`python d:\filework\test.py --root D:\filework\<worktree> --file <单个测试路径>`（L1，禁 `pytest`）。
- 迁移遵循 `migration_policy` 6 契约函数、SQLite/PG 双路径与 `migration_lint`；迁移编号落码时按最新顺延并检查撞号。
- 每个新增/修改字段必须登记消费者；禁止再出现“schema 声明、运行期忽略”的伪元数据。
- API/工具输出遵循现有 JSON/错误结构与 `fix_hint`；不新增第二套错误/审计/发布语义。
- 不改变既有边界：DocFlow 同应用/同库/同事务、不升级为异步集成平台/独立平台模块；不建平行 copy control 引擎；租户不执行上传脚本；edges 不进包；Customizing 包只携带 hook 引用 ID。
- 每完成 1 个任务：补测试 → 跑对应测试/门禁 → 更新规格/任务证据 → 小步提交；禁止跨任务大提交。

### 0.2 任务 DoD

- [ ] 代码/配置/迁移/schema 落码；
- [ ] 对应正向/负向/权限/兼容测试通过（按 §2 验证命令）；
- [ ] 无新增死字段或静默降级（`FIELD_CONSUMERS`/守卫通过）；
- [ ] 相关 owner 文档、规格验收项、TODO L25 状态同步；
- [ ] 如涉及 schema/迁移，通过 schema/migration 门禁；
- [ ] 如涉及 API/权限/包，更新/新增对应 API/包/租户隔离测试。

---

## 1. 任务总览与依赖

### 1.1 切片与依赖

| 切片 | 交付目标 | 前置 | 退出关口 |
|---|---|---|---|
| S0 守卫与清债 | 字段消费者清单、schema/store/迁移一致性守卫、现有规则/死字段基线盘点 | 无 | 守卫测试通过；无行为变化；G9/G10 死字段与现有规则实际使用有报告 |
| S1 规则真源/覆盖 | 声明目录、seed/check（复用既有种子契约）、移除启动覆盖、租户覆盖解析与缓存失效 | S0 | seed 幂等/`--check` 有效；重启不覆盖；租户覆盖生效 |
| S2 校验与 simulate | 校验补强、类型矩阵、冲突检测、纯映射抽取、validate/simulate API | S0、S1（可复用 S1 基线做回归） | 非法规则全被拒；simulate 零写入；错误码/`fix_hint` 完整 |
| S3 lookup 元数据化 | `doc_flow_lookup.yaml`、tenant_id/PK 迁移、租户覆盖/屏蔽、打包组件与顺序 | S0；与 S2 的 lookup 校验接口协同 | 租户覆盖/屏蔽生效；包往返/回滚通过；旧数据保留 |
| S4 生命周期/API/权限/UI | revision/版本/回滚/审计、权限、管理 API、Copy Control 最小工作台 | S1、S2、S3 | 版本/并发/回滚/权限/审计通过；旧 API 回归通过；UI 可用 |
| S5 hook 运行 | 三类 code hook 注册/协议/引擎接线/事务回滚/fail-closed | S2（校验）、S4（管理面可选并行） | check/map/create 真执行；旧规则不回归 |
| S6 CAP-10 收敛 | 18 个 `create_from_*` 盘点分类 + 1 试点域等价迁移 | S1–S5 稳定 + 人类评审选域 | 盘点获批；试点域新旧输出等价；旧 API 兼容 |
| S7 对标策略补齐 | 文档/行类型映射、选单/追加过滤+排序、合并聚合、有序表单服务、扩展/base_version/diff/XML | S1、S2、S3 | AC-15–AC-20 通过；无静默忽略字段 |
| S8 评估项 | 尾差、单位换算/translator、集团/组织作用域、全链路可视化评估与触发门禁 | 无（不阻塞前序） | 产出评估与 `trigger_gates` 登记，不落运行逻辑 |
| S9 逆向/红字与退货（独立规格） | S9-0 决策冻结 + S9-1 声明式指标/通用执行器/只读预检；S9-2..S9-4 写入与场景 | 独立规格 [spec-doc-flow-reversal-return-2026-12-22.md](./spec-doc-flow-reversal-return-2026-12-22.md) §10 | S9-1 只读通过（22 passed + 回归）；S9-2 写入阻断待 single-fact 结构化身份迁移评审 |

### 1.2 建议执行轨道

```
轨道 A（真源/校验/码表）：S0 → S1 → S2 → S3
轨道 B（运行/策略）：            S2 → S5 →（S7 与 S4 可并行）
轨道 C（治理/UI）：              S1/S2/S3 → S4 → S6
轨道 D（评估/发现）：S0 基线盘点；S8 随时产出决策记录
```

- 关键路径：S0 → S1 → S2 → S3 → S4 → S6；S5 在 S2 后尽快完成以解锁真实 hook 运行时；S7 依赖 S1/S2/S3，可与 S4 后端并行，UI 部分待 S4 工作台骨架。
- 每切片结束打一个里程碑标签/提交，运行 §2 聚合验证。

---

## 2. 验证命令与测试落点

### 2.1 命令模板（单文件通过 `test.py --file`）

```powershell
# 后端单测/服务/API（示例，按任务替换路径）
python d:\filework\test.py --root D:\filework\<worktree> --file meta/tests/service/doc_flow/test_doc_conversion_contract.py
python d:\filework\test.py --root D:\filework\<worktree> --file meta/tests/api/test_doc_flow_api.py

# 包/迁移相关
python d:\filework\test.py --root D:\filework\<worktree> --file meta/tests/service/package/test_customizing_package_contract.py
python d:\filework\test.py --root D:\filework\<worktree> --file meta/tests/service/package/test_rule_package_delivery_service.py

# 文档/索引守卫
python scripts/gen_specs_index.py --check
python scripts/check_agent_knowledge.py --strict
```

- schema/迁移变更额外运行仓库既有 `metadata_gate` 相关步骤（schema-lint/sync/migration-policy/migration-equivalence 等；以现有脚本入口为准，不手写临时校验脚本）。
- 前端改动按仓库既有 Vitest/MSW 约定补测试并在对应 worktree 运行；E2E/浏览器验证按既有规则走 Playwright CLI/test.py 入口。

### 2.2 测试文件规划

| 切片 | 新增/扩展测试 |
|---|---|
| S0 | 新 `meta/tests/service/doc_flow/test_doc_flow_rule_metadata_guard.py`（字段消费者/DDL 一致性/死字段清单） |
| S1 | 新 `meta/tests/service/doc_flow/test_doc_flow_rule_seed.py`、`test_doc_flow_rule_runtime.py`；扩展 `test_doc_conversion_contract.py`、app 加载测试 |
| S2 | 扩展 `meta/tests/service/doc_flow/test_doc_conversion_contract.py`；新 `test_doc_flow_rule_validation.py`、`test_doc_flow_simulate.py`；扩展 `meta/tests/api/test_doc_flow_api.py` |
| S3 | 新 `meta/tests/service/doc_flow/test_doc_flow_lookup_metadata.py`；迁移契约/等价性测试；扩展 `test_rule_package_delivery_service.py`、`test_customizing_package_contract.py` |
| S4 | 新 `meta/tests/service/doc_flow/test_doc_flow_rule_admin_service.py`；扩展 `meta/tests/api/test_doc_flow_api.py`；前端组件 Vitest 测试 |
| S5 | 新 `meta/tests/service/doc_flow/test_doc_flow_runtime_hooks.py`（fixture hooks） |
| S6 | 试点域 parity 测试（目标域现有测试目录内） |
| S7 | 新 `meta/tests/service/doc_flow/test_doc_flow_strategies.py`（类型映射/选单/排序/聚合/表单服务/扩展 diff） |
| S8 | 无代码测试；评估文档与 `trigger_gates` 校验 |

---

## 3. 任务拆解

> 每个任务包含：实现要点、主要文件、验证/退出条件。任务编号用于提交前缀（如 `impl(docflow): S2-01 ...`）。

### S0 守卫与清债（无行为变化）

| ID | 实现要点 | 主要文件 | 验证 / 退出条件 |
|---|---|---|---|
| **S0-01** | 建立 `doc_flow_rule.yaml` 字段消费者登记：每个字段映射到消费者（contract 校验/引擎/API/UI/兼容读取）或 `reserved`/`known_dead` + 目标切片；先登记现状，G9/G10 与 hook 列纳入 known_dead 目标 S5/S7 | 新 `meta/core/doc_flow_rule_fields.py`（或契约内常量，落码评审确认）、对应测试 | 单测：YAML 有字段未登记或登记消费者不存在则失败；当前基线报告生成 |
| **S0-02** | 盘点现有规则数据事实：从全新迁移库/现有库读取 active 平台与租户规则，统计 `source_doc_type/...`、`merge_key/merge_strategy`、`check/map/create_hook`、`split_key`、lookup 引用等实际取值 | 只读脚本或测试（不写业务库）；产出基线清单/结论 | 报告产出；识别是否存在非默认死字段/非空 hook 需 S5/S7 迁移兼容；作为后续任务输入 |
| **S0-03** | schema↔store↔迁移一致性守卫：比较 YAML 字段/索引、`doc_flow_rule_store` 手写 DDL/加列/upsert 列、`v621`/schema 初始化字段；已知差异登记待 S3/S7 清理，新增漂移立即失败 | 新守卫测试；读 `doc_flow_rule_store.py`、`meta/schemas/doc_flow_rule.yaml`、相关迁移 | 守卫测试通过；报告差异清单；不修改业务行为 |
| **S0-04** | 运行现有 DocFlow 核心回归基线：契约/派生/API/包/拆合/冲销/追溯测试逐文件记录结果，作为后续重构比较基准 | 现有 `meta/tests/service/doc_flow/*`、`meta/tests/api/test_doc_flow_api.py` | 所有既有相关测试 baseline 结果记录；后续重构不得回归 |

### S1 规则真源/覆盖

| ID | 实现要点 | 主要文件 | 验证 / 退出条件 |
|---|---|---|---|
| **S1-01** | 定义声明目录与 loader：`meta/config/doc_flow_rules/*.yaml`（`version:1` + `rules`，字段对齐 `doc_flow_rule.yaml`）；复用 `validate_rule_definition`；确定性排序/规范化/hash | 新目录文件、`doc_conversion_contract.py`（loader/normalize） | 目录可加载；与 schema 字段不一致/重复 `rule_id` 拒绝；测试 |
| **S1-02** | 从现有迁移/SQLite 基线导出平台默认规则到声明目录（不回退/丢失）；规范化规则内容；如 S0 发现非默认死字段/旧值，记录到 S7 迁移清单，不在本任务静默丢弃 | `meta/config/doc_flow_rules/*.yaml`、导出/校验测试 | 全新迁移库导入目录后与基线 active 规则集合、关键字段等价；重复/缺失有报告 |
| **S1-03** | 实现 seed/check CLI：`meta/tools/doc_flow_rule_seed.py --check|--apply [--sync] [--json]`；复用 `spec-layered-config-delivery` 既有种子契约（dry-run/幂等/默认 preserve-skip/replace 显式审批审计）；输出机器可读差异；退出码遵循 MGI（0/1/2） | 新 `meta/tools/doc_flow_rule_seed.py`、新 `test_doc_flow_rule_seed.py` | `--check` 能检缺失/漂移；`--apply` 幂等；无 `--sync` 不改已有规则；`--sync` 需显式开关并审计（规则级 revision 记录在 S4 接线，不在本任务重复造账本） |
| **S1-04** | 移除启动覆盖：`app_registry._prepare_doc_flow` 只保留能力/pool 校验；存在内联 `doc_flow.rules` 时只告警/校验，不再写库覆盖；迁移期兼容读取不写入；同步更新 docstring/测试 fixture | `meta/core/app_registry.py`、`meta/core/app_loader.py`（如相关）、测试 | 测试：应用声明规则加载两次后，经 seed/API 修改的 DB 规则字段不被覆盖；无声明应用行为不变 |
| **S1-05** | 租户覆盖运行期解析：确认/补齐 `doc_flow_rule_store` / `rule_provider` `resolve_rule`/`list_effective_rules` 的租户优先、active 过滤、失败回落/缺失报错；若有缓存，提供发布/停用/回滚/包应用失效接口（缓存实现按现状决定） | `meta/core/doc_flow_rule_store.py`、`rule_provider.py`、`doc_conversion_contract.py`、`doc_flow_service.py` | 单测：平台基线→租户 active 覆盖→停用回落；不串租户；派生使用新版本 |
| **S1-06** | 兼容收口与文档同步：确认仓库无内联规则/测试夹具迁移；更新 `spec-integration-module` 运行时/配置边界说明或至少在本任务记录回写清单；更新 `TODO L25` 状态 | 相关测试/文档、`docs/TODO_LONGTERM.md` | 所有 S1 测试通过 + 现有 DocFlow 回归通过；无启动写库行为 |

### S2 校验补强与 simulate

| ID | 实现要点 | 主要文件 | 验证 / 退出条件 |
|---|---|---|---|
| **S2-01** | 建高级校验模块：pool 登记（`doc_flow_registry.all_pools()` + source BO 声明池）；`target_line_bo/head_fk_field/display_fields` 元数据存在性；`lookup_ref` 码表存在性（调用 S3 解析接口的兼容实现，先兼容现有表）；规则 `rule_id` 唯一与 `(source,target,pool,direction)` 完全重复/条件重叠检测（error/warning） | 新 `meta/core/doc_flow_rule_validation.py`；`doc_conversion_contract.py` 调用 | 每个错误有稳定 `path/code/message/severity`；非法案例全部拒绝；返回 `fix_hint` |
| **S2-02** | 字段类型兼容矩阵：定义平台字段类型到允许目标类型映射（文本→文本；数值→数值/文本；日期→日期；参照→参照/文本/按显式声明；未知类型拒绝）；自定义字段/特征组按 BO 元数据解析；不静默强转，单位/translator 未声明显式拒绝或按决策 warning | `meta/core/doc_flow_rule_validation.py`（类型矩阵）、`doc_conversion_contract.py` | 兼容矩阵单测覆盖；不兼容字段拒绝；自定义字段映射通过；与 AC-20 对齐 |
| **S2-03** | 旧死字段/类型字段校验语义：现有 `type_definitions` 校验保留并补齐运行期前置；`merge_key/merge_strategy` 非默认值按 S0 清单处理（若现有基线存在则登记 S7 迁移并让 validate 给明确 error/fix_hint；默认空值兼容）；所有废弃字段给迁移提示 | `doc_conversion_contract.py`、`doc_flow_rule_validation.py` | 单测：非法/非默认旧值被拒且 `fix_hint` 指向 S7 字段；默认值不误伤旧规则 |
| **S2-04** | 抽取纯映射函数：从 `doc_flow_derive_engine` 提取无持久化映射（直拷/field_map/transform/lookup_ref/target_data/数量派生），derive 与 simulate 共享同一实现；禁止复制第二套映射逻辑 | `meta/core/doc_flow_derive_engine.py`（提取）、`doc_flow_service.py` | 既有派生回归全部通过；纯函数单测不写任何 DB |
| **S2-05** | simulate/explain 实现：dry-run 返回逐行映射结果、条件结果、warnings、依赖/冲突；不写目标/边/取号/审计；simulate 执行声明式映射与 `form_services`（若尚未 S7 则无）、`check_hook`/`map_hook` 若已配置则按 S5 可用性 fail-closed 或标记 blocked；`create_hook` 依赖持久化行，simulate 显式 `skipped` + warning（不伪造创建） | `meta/services/doc_flow_service.py`、`doc_flow_derive_engine.py`、`doc_flow_api.py` | 测试：simulate 前后所有业务表行数/取号/edges 不变；返回字段/错误契约稳定 |
| **S2-06** | API 接线：`POST /api/v2/doc-flow/rules/validate`、`POST /api/v2/doc-flow/rules/simulate`；实现权限 helper（simulate 校验源 BO 读 + 目标 BO 创建；validate 使用管理权限，权限 helper 可与 S4 协同落地）；统一错误 `DOC_FLOW_RULE_INVALID`/`DOC_FLOW_SIMULATION_FAILED`；保持旧 API 形状 | `meta/api/doc_flow_api.py`、权限 helper | API 测试：非法 400/403；simulate 零写入；无权限拒绝；旧端点回归 |
| **S2-07** | 测试矩阵：覆盖 AC-04/05/20 及 S0 死字段场景；补 `test_doc_flow_rule_validation.py`、`test_doc_flow_simulate.py`、扩展 contract/API 测试 | 测试文件（§2.2） | 所有相关测试通过；无 `pytest` 执行 |

### S3 码表 `doc_flow_lookup` 元数据化

| ID | 实现要点 | 主要文件 | 验证 / 退出条件 |
|---|---|---|---|
| **S3-01** | 新增 schema `meta/schemas/doc_flow_lookup.yaml`：字段（tenant_id/lookup_code/source_value/target_value/description/is_active/created_at/updated_at）、复合 PK/索引、租户语义；将表纳入 schema owner/运行时表管理 | 新 schema YAML、相关 schema registry/测试 | schema lint/sync 通过；字段与目标契约一致 |
| **S3-02** | 新迁移（落码时取最新编号）：旧表回填 `tenant_id=0`、重建 PK `(tenant_id, lookup_code, source_value)`、索引；6 契约函数 SQLite/PG、回滚/验证保留数据；避免 v621+ 撞号 | 新迁移文件、迁移契约/等价性测试 | `metadata_gate` 相关步骤通过；旧数据完整保留；回滚可恢复旧结构 |
| **S3-03** | 重构 `doc_flow_lookup_store`：删除长期手写 `CREATE TABLE`（兼容期仅调用 schema owner 或统一 init），实现租户感知接口：`list_lookup_codes`、`get_lookup_map(code, tenant)`（平台底表 + 租户按 source_value 覆盖，`is_active=0` 屏蔽）、`replace_lookup_code`、`upsert_lookup_values`；缓存按租户失效 | `meta/core/doc_flow_lookup_store.py`、`doc_flow_mapping_hooks.py`（调用方） | 服务单测：租户覆盖/屏蔽/回落；无租户串读；缓存/重启一致 |
| **S3-04** | 运行时 lookup_ref 与契约共用解析：按租户覆盖解析，缺失/禁用/无映射给 `DOC_FLOW_LOOKUP_MISSING`（含 code/source_value）；quote/类型转换遵循现有安全表达式/lookup 语义 | `doc_flow_mapping_hooks.py`、`doc_flow_derive_engine.py`、`doc_flow_rule_validation.py` | 派生测试覆盖租户覆盖/缺键报错/平台回落；契约与运行期行为一致 |
| **S3-05** | Customizing `doc_conversion` 纳管：`customizing_package.py` 增加 `doc_flow_lookup` schema/entity/导出；component 内 plan/apply 顺序 lookup→rule、回滚逆序；规则引用 lookup 的合并后校验；旧包（无 lookup）兼容；依赖拓扑沿用既有顺序 | `customizing_package.py`、`rule_package_delivery_service.py`、包测试 | 包导出/导入/回滚往返一致；旧包应用兼容；非法/缺失 lookup 引用在 plan/validate 拒绝 |
| **S3-06** | `rule_package_delivery_service` lookup 适配器：写库/租户隔离/账本/失败回滚；不复制 DDL 列清单；导出租户/平台行 scope 遵循既有包规则 | 同 S3-05、包测试 | 包账本记录/回滚通过；不会跨租户传播 |
| **S3-07** | 专项测试：`test_doc_flow_lookup_metadata.py`、S2 lookup 校验与 S3 解析联调、迁移测试、包测试 | 测试文件（§2.2） | 全部通过；现有 lookup/文档流测试回归 |

### S4 生命周期、管理 API、权限与 UI

| ID | 实现要点 | 主要文件 | 验证 / 退出条件 |
|---|---|---|---|
| **S4-01** | 新增 `meta/schemas/doc_flow_rule_revision.yaml` + 新迁移：字段/唯一约束 `(tenant_id, rule_id, version_no)`/索引；`tenant_id=0/租户`；不改变 `doc_flow_rule` effective 表既有列（除非必要 additive 后续 S7） | schema YAML、新迁移、迁移测试 | migration/schema 门禁通过；唯一约束/索引有效 |
| **S4-02** | 新增 `meta/services/doc_flow_rule_admin_service.py`：draft 创建/更新（租户覆盖完整快照）、发布（完整校验→同事务写 revision + effective）、停用、回滚（复制旧 snapshot 生成新版本）、列表/详情/版本/差异/快照；版本号并发控制 `expected_version` 冲突 409；平台/租户权限与租户隔离；发布走统一校验 | 新服务、`doc_conversion_contract.py`（快照规范化/哈希）、`doc_flow_rule_store.py` | 服务测试：draft 不影响运行；publish/deprecate/rollback 状态与版本正确；并发 409；租户隔离 |
| **S4-03** | 审计接入：publish/deprecate/rollback/lookup 变更写既有审计（若已有 audit helper 则复用，禁止新造第二套日志）：actor/tenant/resource/action/before_hash/after_hash/revision/package_ref；包级账本继续由包 owner 记录，不重复 | admin service、lookup store、既有 audit owner | 每次变更可查审计；字段完整；包 apply 审计可关联 package_ref |
| **S4-04** | 历史基线回填：部署/迁移时为既有 effective 规则生成 `version_no=1 published` revision 快照（或由显式初始化步骤执行并记账），确保编辑/回滚有基准；重复执行幂等 | 新迁移或初始化脚本/测试 | 现有规则列表都有基线版本；幂等；不改变 effective 行为 |
| **S4-05** | 权限落地：管理权限码/资源权限（建议 `doc_flow_rule:manage`、`doc_flow_lookup:manage`，Q1 冻结后落权限种子）；`/rules/*`、`/lookups/*` 读/写按权限；`/derive` 与 `/simulate` 强制源 BO 读 + 目标 BO 创建权限（API + 服务层次级断言）；返回 `DOC_FLOW_FORBIDDEN` | 权限 helper、权限种子、`doc_flow_api.py`、`doc_flow_service.py`、测试 | 无权限全部拒绝；旧 `/edges`/`/trace` 权限行为不回归；服务层绕过 API 也被拒 |
| **S4-06** | 管理 API 实现（按规格 §4.5 表）：`GET /rules/<id>`、revisions 列表/详情、`POST /rules`（草稿/保存租户覆盖）、`PUT /rules/<id>`、`publish/deprecate/rollback`、lookup `GET/PUT/DELETE`；沿用既有 JSON/错误结构 + `fix_hint`/稳定码；参数/并发/错误场景映射 | `meta/api/doc_flow_api.py`、新 API 测试 | API 全量正负向/权限/并发/租户隔离测试通过；旧 API 兼容 |
| **S4-07** | seed/包接线：`doc_flow_rule_seed --sync`、`rule_package_delivery_service` 的 doc_conversion apply/rollback 改走 admin service/revision 写入并带 `package_ref`；保持包事务与账本语义，不重复审计 | seed CLI、包适配器、admin service | seed 同步产生版本/审计；包往返兼容；既有包测试更新通过 |
| **S4-08** | 前端基础：`src/services/domain/X1/docFlowService.js` 增管理 API 调用；新增规则工作台组件（建议 `DocFlowRuleWorkbench.vue`）接入现有业务页/路由：规则列表（源/目标/pool/覆盖层/状态/VERSION）、编辑抽屉、校验/试算结果、发布/停用/回滚/版本历史、lookup 编辑；无权限隐藏操作；复用现有 UI 规范 | 前端 service、新组件、路由/菜单接入、Vitest/MSW 测试 | 最小工作台可完成配置→校验→试算→发布→回滚；权限隐藏；前端测试通过 |
| **S4-09** | 测试与文档：服务/API/权限/审计/前端测试；更新成功响应示例/错误码、TODO L25、规格验收 AC-09/10/12 | 测试与文档 | 所有相关测试通过；API 契约与规格一致 |

### S5 Hook 真执行

| ID | 实现要点 | 主要文件 | 验证 / 退出条件 |
|---|---|---|---|
| **S5-01** | Hook 注册与协议：新增 `meta/core/doc_flow_runtime_hooks.py`（或等价模块）：三种 kind `doc_flow_check_hook/doc_flow_map_hook/doc_flow_create_hook`；Context/Result 数据契约；复用 `rule_extensions` 注册；兼容旧 `doc_flow_hook` kind；未注册/加载异常可检测；明确禁止租户上传代码/跨租户/外部 IO（文档+代码边界） | 新模块、`doc_conversion_contract.py`（校验）、注册表辅助 | 单测：注册/解析/未知 kind 拒绝；旧 kind 兼容；context/result schema 校验 |
| **S5-02** | 引擎管线重构：按规格 §4.3 唯一顺序执行 `check_hook → 声明式映射 → form_services（预留）→ map_hook → 目标创建/取号/写边 → create_hook → commit`；所有 hook 在事务边界内；异常/校验失败整单回滚；hook 结果字段白名单/目标元数据/类型复验；fail-closed 错误码 | `doc_flow_derive_engine.py`、`doc_flow_conversion.py`（事务/回滚复用）、`doc_flow_runtime_hooks.py` | 测试：check 拒绝零写入；map 合法覆盖/非法字段拒绝；create patch 生效/异常回滚目标+边+取号；未注册 hook 报错 |
| **S5-03** | contract/seed/包校验接线：发布校验三类 hook 必须存在于正确 kind；validate/simulate 返回可用性；Customizing 包仅引用 ID，缺注册项 apply/validate fail-closed；UI/JSON 可填写注册 hook ID | `doc_conversion_contract.py`、`doc_flow_rule_validation.py`、包适配器/校验 | 测试：未知/错 kind hook 发布拒绝；包应用缺 hook 拒绝；不影响 M4 三钩子 |
| **S5-04** | simulate 集成：simulate 在 dry-run 下执行 check_hook/map_hook（及后续 form_services），`create_hook` 标记 skipped+warning（不伪造持久化目标）；返回 hook 结果/issues/警告；实际 derive 才执行 create_hook | `doc_flow_service.py`、`doc_flow_derive_engine.py` | simulate 结果可解释且零写入；与正式派生一致（除 create_hook 标记） |
| **S5-05** | 测试 fixture hooks + 回归：`test_doc_flow_runtime_hooks.py` 覆盖正向/负向/事务；既有 DocFlow 全部回归；基线规则存在旧 hook 列的按 S0 清单处理（保证无意外激活） | 测试文件；S1/S7 相关校验 | 所有 hook 测试通过；旧规则行为不回归 |

### S6 CAP-10 盘点与试点收敛

| ID | 实现要点 | 主要文件 | 验证 / 退出条件 |
|---|---|---|---|
| **S6-01** | 全量盘点 `create_from_*`（当前 18 服务）：逐个记录 owner、入口、字段映射/条件/拆分合并/金额数量/边写入/自定义逻辑；分类 A（可声明化）/B（声明式主体+代码 hook）/C（永久专属，登记原因）；产出评审报告/表 | `docs/specs/research-doc-flow-create-from-inventory-2026-12-22.md`（或附录） | 盘点覆盖全部 18 服务，人工评审确认分类；无遗漏 |
| **S6-02** | 选试点域：按高频/低风险/可声明化评分选 1 个 A 或 B 域；搭建新旧 parity harness（相同夹具逐字段/数量/金额/边/取号断言）；冻结试点验收样本 | 新 parity 测试/夹具、试点域 service 测试 | 评审冻结试点域与样本；parity 测试在旧实现上基线通过 |
| **S6-03** | 试点迁移：编写规则目录条目/租户配置，将专属 service 窄化为薄包装调用统一派生/规则运行（保留旧 API 参数/响应/权限/幂等）；如确需钩子走 S5 注册代码 hook；不新建平行引擎 | 试点域 service、`meta/config/doc_flow_rules/`、测试 | 新旧输出逐项等价；旧 API 测试兼容；权限/幂等/租户隔离保持 |
| **S6-04** | 灰度/回滚与文档：如需按租户切换使用统一 feature flag 契约（不硬编码 env）；记录回滚为回退 wrapper/配置；更新盘点表/TODO/规格验收 AC-14 | 试点域/flag（如用）/文档 | AC-14 通过；回滚路径测试或演练记录；无回归 |

### S7 对标策略补齐（P1）

| ID | 实现要点 | 主要文件 | 验证 / 退出条件 |
|---|---|---|---|
| **S7-01** | schema additive 字段：`selection_conditions`、`sort_by`、`aggregation`、`form_services`、`base_version`、`base_hash`（YAML 类型/默认/索引按需）；新迁移 + store upsert/select 同步 + S0 字段消费者登记更新；版本快照包含新字段 | `meta/schemas/doc_flow_rule.yaml`、新迁移、`doc_flow_rule_store.py`、`doc_conversion_contract.py` | schema/store/迁移守卫通过；字段可发布/读取/快照；无该死字段 |
| **S7-02** | 文档/行类型运行期消费：复用 type_definition/line type resolver（不硬编码字段名）在派生/选单过滤来源类型并设目标默认类型；`/sources` 支持类型筛选、`/sources/query` 支持选单查询；类型不匹配明确错误；空值不限制保持兼容 | `doc_flow_registry.py`/type resolver owner、`doc_flow_service.py`、`doc_flow_api.py`、派生引擎 | 单测：类型过滤/默认映射/不匹配拒绝/空值兼容；API 权限/结果正确 |
| **S7-03** | 选单/追加过滤与排序：校验并求值 `selection_conditions.select/append`（安全表达式+字段静态校验）；`sort_by` 校验并在批量分组/映射前稳定排序；`/sources/query` 支持 push/select/append 模式；追加不重复消耗池数量（复用现有池/已耗） | `doc_flow_rule_validation.py`、`doc_flow_service.py`、`doc_flow_batch_engine.py`、`doc_flow_api.py` | 表达式/字段非法发布拒绝；选单/追加/排序测试通过；simulate 展示排序与过滤结果 |
| **S7-04** | 合并聚合：`split_key` 分组后按 `aggregation` 执行 sum/avg/count/min/max/join（join 必填 separator、count 可省 source_field）；源/目标字段与类型校验；非聚合非键字段确定取首行并 warning；数量/金额守恒检查（允许尾差仅按 S8 决策，不在本任务隐式调差）；simulate 输出聚合法 | `doc_flow_batch_engine.py`、`doc_flow_rule_validation.py`、simulate | 聚合各 op/分组/排序/数量守恒测试；模拟与实际一致；`merge_key/merge_strategy` 旧非默认被拒并有 fix_hint |
| **S7-05** | 有序表单服务：新增 `meta/core/doc_flow_form_services.py` 注册表（code/params_schema/allowed_fields/order constraints）；冻结首批内置服务（Q8；建议最小集 `set_value`/`set_expr`/`round_decimal`，不把尾差/单位换算偷渡进来）；引擎按 §4.3 顺序执行，字段白名单/类型/参数校验，失败回滚；simulate 展示每步前后变化 | 新模块、`doc_flow_derive_engine.py`、`doc_conversion_contract.py`、`doc_flow_service.py` | 未知服务/坏参数/越权字段拒绝；顺序执行/回滚/仿真测试；无租户脚本 |
| **S7-06** | 扩展/基线版本/差异与快照：租户覆盖 publish 记录 `base_version/base_hash`；平台基线变更后列表/详情标记过期并支持 diff；API 返回规范化 JSON/XML 视图（不新建包类型）；复制规则为新 draft 复用 `POST /rules`；回滚/版本展示与 S4 一致 | admin service、revision schema/store、`doc_flow_api.py`、前端工作台 | 单测：base_version/过期 diff/复制/XML(JSON 快照) 往返一致；不自动覆盖租户配置 |
| **S7-07** | UI 增补：编辑高级字段（类型/选单/排序/聚合/表单服务/hook 选择）；基线 vs 覆盖 diff、过期提示、JSON/XML 只读视图、复制为草稿；废弃字段只读提示 `fix_hint` | `DocFlowRuleWorkbench.vue`、docFlowService.js、Vitest | 最小 UI 冒烟通过；权限/字段校验提示正确 |
| **S7-08** | 测试/验收收口：AC-15–AC-20 全覆盖；S2 `validate/simulate` 扩展新字段校验/试算；旧规则兼容回归；更新 `FIELD_CONSUMERS`（消除 G9/G10 known_dead）、规格/TODO/文档 | 测试文件、文档 | 所有相关测试通过；字段消费者守卫无 known_dead（除非显式保留）；AC-15–20 记录证据 |

### S8 评估项（P2，只评估/登记）

| ID | 评估内容 | 产出 | 约束 |
|---|---|---|---|
| **S8-01** | 尾差策略：业务场景、分配/舍入口径、与数量守恒/补偿关系 | 评估备忘 + 决策项/trigger gate | 不实现调差逻辑 |
| **S8-02** | 单位换算/translator：复用现有 UoM/参数/字典能力评估、值与类型转换边界 | 评估备忘 + Q9 结论 | 不新增运行转换器，除非另立项 |
| **S8-03** | 集团/组织作用域：多组织模型是否支持规则层级、对租户隔离/权限/包 scope 的影响 | 评估备忘 + Q7 决策项 | 不在 S0–S7 增加 `org_id` |
| **S8-04** | 全链路可视化：基于 `edges/trace/node_groups` 的只读 lineage API/UI 评估 | 评估备忘 + 后续 spec 建议 | 不阻塞 S0–S7 |

---

## 4. 跨切片公共任务

| ID | 实现要点 | 验收 |
|---|---|---|
| **X-01 文档/知识路由** | S4 后新增/更新 DocFlow 管理 playbook（路由到管理/校验/回滚/包操作）并在 `docs/playbooks/INDEX.md`、`AGENTS.md`/`AGENT_INDEX.md` 或工具目录登记；同步 `docs/agent/TOOLS.md` 新工具/命令 | `check_agent_knowledge.py --strict` 通过；新 Agent 可按入口找到 |
| **X-02 迁移/门禁** | 所有 schema/迁移变更按既有 `metadata_gate` 流程验证，遵循 migration 编排/编号与 SQLite/PG 等价；不手写临时校验脚本 | 迁移/门禁结果附各任务提交证据 |
| **X-03 兼容与审计** | 每个切片保留旧 API/包/数据兼容；审计复用既有 owner；不复制包账本/DDL 列清单/edge 事实 | 回归测试 + 审计/包测试通过 |
| **X-04 状态追踪** | 每完成一个任务勾选 `docs/TODO_LONGTERM.md` L25 对应项并附提交/测试/证据；规格状态随进展更新 | TODO/规格与代码一致，无一事两状态 |

---

## 5. 里程碑与验收映射

| 里程碑 | 包含 | 验收文档/测试 |
|---|---|---|
| **M1 真源底座** | S0 + S1 | 字段消费者/DDL 守卫、seed `--check/--apply`、重启不覆盖、租户覆盖单测；现有 DocFlow 回归 |
| **M2 校验与码表** | S2 + S3 | AC-04/05/07/08/20；validate/simulate 零写入；lookup 租户/包/迁移 |
| **M3 治理与运行 hooks** | S4 + S5 | AC-09/10/11/12；管理 API/权限/UI 最小闭环；hook 事务/回滚 |
| **M4 收敛试点** | S6（依赖 M1–M3 稳定） | AC-14；18 服务盘点获批；试点域 parity 等价 |
| **M5 策略补齐** | S7 | AC-15–AC-20；旧不规则兼容；死字段清零/显式保留 |
| **Backlog** | S8 | 评估备忘 + 决策/trigger gate 登记，不改变运行代码 |

---

## 6. 风险、兼容与回滚

| 风险 | 应对 | 回滚/停止条件 |
|---|---|---|
| 现有规则实际使用非默认死字段/旧 hook 列，启用新运行时可能意外生效/报错 | S0-02 先盘点；S1/S7 列迁移清单；不静默忽略；S5/S7 上线前回归旧规则 | 若发现存量非默认使用无法自动迁移，暂停对应切片，保留旧行为并立项数据迁移 |
| 启动覆盖移除影响应用声明规则 | S1-04 先验证仓库无内联声明；测试 fixture 覆盖；对存在内联规则的部署只告警并给出迁移步骤 | 保留 capability/pool 校验；如遇外部部署仍依赖内联规则，暂不回滚 seed 目录但可回退启动写入（独立开关/提交回滚） |
| 抽取纯映射函数/引擎管线导致既有派生行为回归 | S2-04 前置纯函数 + 现有 `service/doc_flow/*` 全量回归；S5 逐阶段测试 + 事务回滚测试 | 保持旧 derive 入口；任何回归停止后续切片并回滚该提交 |
| 迁移撞号/双库不一致/回填丢数据 | 落码时取最新编号 + migration lint/等价性/verify；SQLite/PG 契约测试；S4 基线 revision 幂等 | 迁移回滚函数验证；保留旧表备份/重建前数据校验 |
| 包适配器/租户隔离回归 | S3/S4 复用既有 `package_deployments` 账本/事务，补租户/旧包兼容测试 | 以包级 flag/回滚包恢复；不手工改生产库 |
| 权限误伤旧接口 | S4-05 API + 服务层双层测试；先锁权限 seed 再切端点；`/derive` 明确源读+目标创建映射 | 权限拒绝可开关/配置回退到既有登录仅校验（仅限紧急且需记录，不长期保留） |
| 表单服务/聚合/选单引入隐式行为改变 | S7 先用 simulate 与 parity/回归覆盖；字段消费者守卫；Q8 冻结首批服务清单 | 单规则回滚版本/停用覆盖；不删除旧字段数据 |
| 测试/验证环境受限 | 遵循 worktree/端口隔离、service_manager/launch_detached，不污染主库；live E2E 缺环境按既有约定 skip | 环境未就绪不阻塞单测/契约测试；不伪造通过 |

---

## 7. 需要评审冻结的输入（对应规格 Q1–Q10）

- Q1 权限码/角色映射（S4 前）；
- Q2 平台基线发布/`--sync` 审批流程（S1/S4 前）；
- Q3 hook 事务边界（S5 前，默认按规格：无外部 IO/commit）；
- Q4 lookup 租户按 source_value 覆盖/屏蔽（S3 前，默认按规格）；
- Q5 S6 试点域（S6-02 前按盘点评分）；
- Q6 `app.yaml` 内联规则兼容策略（S1 前，默认只告警不改库）；
- Q7 集团/组织作用域是否立项（S8 评估，S0–S7 不做）；
- Q8 首批表单服务清单（S7-05 前）；
- Q9 尾差/单位换算/translator 是否近期评审（S8）；
- Q10 租户覆盖整条快照 vs patch（S7 前，默认整条快照+diff）。

---

## 8. 参考

- 规格：[spec-doc-flow-metadata-platform-2026-12-22.md](./spec-doc-flow-metadata-platform-2026-12-22.md)
- 现有 DocFlow 能力与阻塞：
  - `docs/specs/spec-integration-module-2026-11-15.md`
  - `docs/specs/plan-integration-p1p2-2026-11-16.md`
  - `docs/specs/spec-rule-model-evolution-2026-12-18.md` §15.15
  - `docs/specs/spec-layered-config-delivery-ai-coding-2026-12-19.md`
  - `docs/adr/ADR-0003-customizing-transport-and-doc-conversion-boundary.md`
- 代码 owner：
  - `meta/schemas/doc_flow_rule.yaml`
  - `meta/core/doc_conversion_contract.py`
  - `meta/core/doc_flow_derive_engine.py` / `doc_flow_batch_engine.py` / `doc_flow_mapping_hooks.py`
  - `meta/core/doc_flow_rule_store.py` / `doc_flow_lookup_store.py`
  - `meta/services/doc_flow_service.py` / `meta/api/doc_flow_api.py`
  - `meta/core/customizing_package.py` / `meta/services/rule_package_delivery_service.py`
- 测试基线：`meta/tests/service/doc_flow/*`、`meta/tests/core/test_doc_flow_mapping_hooks.py`、`meta/tests/api/test_doc_flow_api.py`、`meta/tests/service/package/*`
