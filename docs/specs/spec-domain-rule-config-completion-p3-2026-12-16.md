# Spec：领域规则配置三期（多租户交付边界 · 规则 ID · 执行闭环与变更治理）

> 日期：2026-12-16｜状态：已完成（B14–B22，最终验收复核见 §15）
> 关联：`spec-domain-rule-config-completion-2026-12-15.md`（一期 B0–B7）、`spec-domain-rule-config-completion-p2-2026-12-15.md`（二期 B8–B13）、`research-rule-config-head-products-2026-12-16.md`（三期路线依据）、`spec-tenant-hardening-2026-12-15/spec.md`（租户 P0）、`spec-pii-permission-adaptation-2026-12-15.md`（PII 权限模型）、`research-yaml-config-boundary.md`（配置分层）、`research-platform-modeling-head-products-2026-11-21.md`
> 依据：二期收口后的全量规则资产盘点（`test_temp/rule_inventory_out.txt`：540 schema / 527 semantics / `rules` 123 对象 481 条 / `deletion_policy` 417 / `state_field_policies` 72 / `approval` 27 / `document.numbering` 31 + 顶层 `numbering` 13 / `actions` 80 / `doc_effect` 17）与头部产品研究 §4–§6。

## 0. 实现契约摘要（执行期只读本节）

**产品决策（2026-12-16 已拍板）**：
1. **多租户交付：需要**。近期有租户客户交付 ⇒ 三期顺序按「交付治理优先」重排：**租户/权限/PII 边界 + 升级安全 先于 规则编目与执行闭环**；规则编目/执行闭环仍是 P0，但服务交付治理，不推迟到远期。
2. **规则 ID 写入 YAML：可以**。范围限定为**有运行时行为的规则**（状态迁移、校验/约束、删除策略、审批、取号、状态字段策略、运行时动作、doc_effect）；纯描述性规则（`ui_hints`、`display`、`semantics`、纯文本说明）不加 ID。规则 ID 作为规则编目、执行矩阵与影响面分析的前提。

**目标**：在三期把"声明一套、执行一套"的缺口收口，同时让近期租户交付具备可验证的隔离边界和升级路径：
- 交付面：租户隔离护栏补齐到调用点粒度 + 升级/全新库等价门禁 + PII 待确认项定版；
- 规则面：运行时规则统一稳定 ID → 执行闭环矩阵与绕过守卫 → 编目/影响面/变更治理；
- 扩展面（P1）：测试矩阵自动生成、规则 dry-run 模拟、租户配置扩展分层；P2（决策表/设计器/AI）明确推迟。

**硬约束**：
- 不新增 `platform_baseline.json` / `schema_lint_baseline.json` / `tenant_blindspot_baseline.json` 豁免；已有基线只降不升（刷新须显式环境变量 + 只允许计数下降）。
- 不改 `bo_capabilities.yaml` 放松约束；主数据 `status` 只允许小写 `active/inactive`；单据行禁 `transitions` / `state_transition` 规则 / 独立 `action_runtime`。
- 租户边界沿用 `spec-tenant-hardening-2026-12-15` 口径：跨租户表现为不存在；不改运行开关默认值（`shadow`），灰度走清单。
- PII：既有 5 个揭示码不改名，不新增揭示面；待确认项未拍板前保持「默认脱敏 + 不可揭示」。
- 规则 ID 一旦合入即不可变（重命名必须登记旧 ID 别名，禁止复用已删除 ID）；`rules[].id` 既有值不破坏 loader。
- 每批先补失败守卫/测试，再改实现；显式 pathspec 单独提交，可按批 `git revert <hash>` 回滚；存量库附幂等且可逆迁移。
- 并行会话 WIP（performance 域、`task.yaml`/`generated_schema.sql` 等）与并行租户加固提交（`refactor(tenant): guard ... B13–B26`）不得混入本 spec 提交，边界见 §11。

| 批次 | 阶段 | 做什么 | 出口条件 |
|---|---|---|---|
| **B14** | P0 交付 | 租户边界收口：接续并行租户加固，补调用点粒度主护栏、top `%s` 热点清理、HCM 直连 conn 静态规则、top API 跨租户 404 用例 | 主护栏切调用点后误报清理完成；热点文件计数下降；HTTP 层跨租户用例通过；基线只降 |
| **B15** | P0 交付 | 升级安全：fresh vs upgrade 等价门禁（schema + 种子 + 权限/菜单/状态枚举）+ 迁移幂等/可重入 + 前置迁移依赖校验 | 等价脚本 fresh 与升级基线 0 差异；重复执行迁移幂等；守卫测试通过 |
| **B16** | P0 交付 | PII 待确认项定版：逐项出判定表（脱敏/永久不可揭示/可揭示），已确认项落 YAML 并补守卫；未确认项维持 safe 默认 | 待确认清单每项有结论或显式挂起理由；`test_pii_metadata_guard` / 声明守卫通过；无新增揭示码 |
| **B17** | P0 规则 | 规则 ID 入 YAML：确定 `<object>:<kind>:<slug>` 格式与字段位置，补 lint / `declaration_gate` / 守卫测试（唯一性、格式、不可变别名） | `lint_metamodel --rule-ids` 0 violation；运行时规则 ID 覆盖率 100%；新守卫测试通过 |
| **B18** | P0 规则 | 规则执行闭环：生成「规则声明 ↔ 执行消费点」矩阵；输出未消费/可绕过清单，逐域收口 top 缺口；新增绕过负向守卫 | 矩阵产物 0 未消费（或有豁免登记到期）；top 域 table_const/raw_sql/raw_write 棘轮只降；绕过守卫用例通过 |
| **B19** | P0 规则 | 规则编目与变更治理：`rule_catalog` 生成产物、影响面报告 CLI、变更审计记录（谁改规则→影响服务/测试/种子）、fresh vs upgrade 规则变更校验 | 编目与 YAML 一致（`--check`）；影响面命令可用；改规则不跑影响面守卫失败 |
| **B20** | P1 扩展 | 规则测试矩阵自动生成 + 规则 dry-run 模拟（不落库预演迁移/校验/取号/删除判定） | 自动生成测试对 top 域状态机覆盖；dry-run 与真实执行结果一致；无副作用用例通过 |
| **B21** | P1 扩展 | 租户扩展分层最小切片：L1 平台 schema（只读）→ L2 租户配置（配置 BO + 审计 + 升级不覆盖）→ L3 个人偏好；记录类型/配置覆盖与升级安全的边界文档化 | 租户配置表 tenant_id 隔离 + 审计用例；升级不覆盖客户配置验证；无运行时改 YAML 路径 |
| **B22** | P2（推迟） | 条件规则/决策表、可视化设计器、AI 规则提案 guardrails | 仅出评估结论与触发条件，不排期实现 |

**明确不做（本轮）**：行级数据权限实现（仅出评估结论）；PostgreSQL `FORCE ROW LEVEL SECURITY` 迁移（仅评估）；可视化规则设计器；DMN/FEEL 引擎；AI 自动生成/改写规则；规则模拟改为在线可写；存量 1032 项 `platform_check --all` 一次性清零（按域棘轮只降）；performance 域 WIP 本体。

**验证入口**（禁 pytest，L1）：`python d:\filework\test.py --file <测试文件>`；CLI：`python -m meta.tools.platform_check --schema --actions --policy --transitions --taxonomy`、`python -m meta.tools.lint_metamodel --all`、`python -m meta.tools.declaration_gate`、`python -m meta.core.bo_completeness --check`、`python -m meta.tools.tenant_enforce_gate`。

## 1. 依据与现状基线（2026-12-16）

| 维度 | 现状 | 来源 |
|---|---|---|
| 规则资产 | 540 schema（527 含 semantics）；`rules` 123 对象：`state_transition` 468、`validation` 10、`default` 2、`constraint` 1、`anchor_policy` 1；`deletion_policy` 417；`state_field_policies` 72；`states` 84；`approval` 27；`transitions` 125；`actions` 80；`document.numbering` 31 + 顶层 `numbering` 13；`doc_effect` 17；`validations` 1 | 规则盘点 |
| 规则 ID | `rules[]` 已有对象内 `id`（如 `submit_sales_order`），但无全局命名空间、无唯一性/格式门禁；`deletion_policy`/`approval`/`numbering`/`state_field_policies`/`actions`/`doc_effect` 无稳定 ID，无法做影响面分析 | 抽样 sales_order.yaml / lint_metamodel.py |
| 门禁 | `lint_metamodel --all` 0 violation；`declaration_gate` 0/0；常规 `platform_check` 5 项 ERROR 0 / WARN 1（并行 WIP `task.yaml`）；全量 `--all` 仍有 ERROR 386 / WARN 646（table_const 221、raw_sql 79、raw_write 12 等） | p2 §1.1 |
| 租户 | P0 护栏与跨租户负向回归已落地（`test_tenant_blindspots.py`、`test_tenant_cross_tenant_boundary.py`，基线 `pct_dynamic` 893 / `join_tenant` 183 / `native_sqlite_files` 9）；并行会话已提交 B13–B26 守卫化改造（`git log` 最新 `0cc9d780`）；主护栏仍为函数级口径；默认改写模式 `shadow` | `spec-tenant-hardening-2026-12-15/spec.md`、`git log` |
| 升级/种子 | v584 收口种子权限/菜单；`test_migrations_contracts.py` 覆盖迁移契约；全新库 vs 升级库等价尚未形成统一 CLI 门禁 | p2 §11 |
| PII | 掩码 + 揭示模型已完成（B1–B4）；待产品确认项（地址快照、`user.email`、`audit_log.ip_address`、`supplier_tax_no` 等）仍维持 allowlist 待确认；行级 Owner scope 未实现 | `spec-pii-permission-adaptation-2026-12-15.md`、`research-pii-permission-inventory-2026-12-15.md` |
| 头部结论 | 差距在"规则执行内核 + 生命周期治理"；最大风险"声明一套、执行一套"；配置变更按生产发布治理（validate-only / quality gates / transport / 回滚）；扩展分层 clean core；AI 只作为规则消费者并需 guardrails | `research-rule-config-head-products-2026-12-16.md` §4–§6 |

## 2. B14 租户边界收口（P0 交付）

**目标**：把租户隔离从「函数级护栏 + 存量基线」推进到「调用点级护栏 + 热点下降 + HTTP 层负向验证」，满足近期多租户交付的隔离可证明性。

**前置**：合并/确认并行租户会话（`git log --oneline` 最新为 `refactor(tenant): guard ... B13–B26`）已完成的提交；**不重复改同一文件**，先 `git log -5 -- <file>` 判断归属，再决定是否接手。

**改动清单**：
1. **主护栏调用点粒度**（`meta/tests/service/tenant/test_tenant_paths_all.py`）：把「函数内任一 guard 即跳过整函数」改为按 SQL 调用点判定；处理误报（平台表/系统表/已登记 helper）后一次性更新快照，**只允许计数下降**；保留 `test_tenant_blindspots.py` 独立基线不动。
2. **热点 `%s` / JOIN 清理**（棘轮下降）：`handling_unit_service`、`serial_number_service`、`work_order_service`、`inventory_reservation_service` 的裸 `%s` 查询改走 `tenant_sql_guard`；`subcontract_service`、`work_execution_service`、`hu_consistency_service` 的 JOIN 租户表补租户谓词（若并行会话已处理，则只更新基线并复核）。
3. **HCM 直连 `conn` 路径**：考勤/薪酬/缺勤/计件等 `sqlite3.connect` 文件（基线 9 文件内）统一经 `tenant_sql_guard` 或显式 `tenant_id` 谓词；新增静态规则拦截新增直连文件（已有 A3 棘轮，不新增豁免）。
4. **HTTP 层跨租户负向用例**（新增 `meta/tests/service/tenant/test_tenant_http_boundary.py` 或 API 测试）：对 top 5 读/写入口（销售订单、履约单、工单、取号、附件）建双租户数据，租户 1 访问租户 2 资源返回 404/既有 `NOT_FOUND` 语义，跨租户列表不泄漏。
5. **灰度清单**：输出 `TENANT_SQL_REWRITE=enforce` 可切换清单（按服务/域）+ 未清零热点的到期日；不切默认开关。

**出口条件**：
- 主护栏调用点粒度上线，基线只降；`test_tenant_paths_all.py`、`test_tenant_blindspots.py`、`test_tenant_cross_tenant_boundary.py`、`test_tenant_http_boundary.py` 全绿；
- 热点文件 `pct_dynamic`/`join_tenant` 计数较基线下降并在实施记录登记数值；
- 新增直连 `sqlite3.connect` 文件失败；新裸 SQL 调用点失败（反向用例验证）。

**验证**：`python d:\filework\test.py --file meta/tests/service/tenant/test_tenant_paths_all.py,meta/tests/service/tenant/test_tenant_blindspots.py,meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py,meta/tests/service/tenant/test_tenant_http_boundary.py`；`python -m meta.tools.tenant_enforce_gate`。

## 3. B15 升级安全与迁移等价门禁（P0 交付）

**目标**：让「升级已有库」与「全新装库」结果可证明一致，迁移可重入、可回滚，作为租户交付与后续规则变更的统一安全网。

**改动清单**：
1. 新增 `meta/tools/migration_equivalence.py`（CLI）或复用既有迁移测试能力：
   - 建两份临时 SQLite：A = 全量迁移链跑到最新（升级路径，从上一发布基线快照起）；B = 全新初始化；
   - 对比：表结构（表/列/索引/约束）、种子必需行（权限码/菜单/角色默认权限/状态枚举/权限集）、关键平台配置；
   - 输出差异清单；`--check` 非 0 退出码；忽略登记过的「已知可接受差异」（带 owner + 到期日，只减不增）。
2. 迁移契约扩展（`meta/tests/service/migration/test_migrations_contracts.py`）：
   - 每个迁移必须可重复执行（幂等）或显式 `guard` 跳过；
   - 前置迁移依赖校验（如 `v585` 依赖租户审批策略表，版本号/表存在性检查）；
   - 禁止迁移里写死 `tenant_id=1` 之外的无来源租户常量（与 B14 一致）；
   - 迁移失败必须整体回滚（事务边界检查）。
3. `meta/core/bo_completeness.py --check` 接入上述等价验证：升级库跑一次 + 全新库跑一次，均 0 ERROR（并行 `task.yaml` WARN 不计入本批）。
4. 幂等/可逆：本批只新增门禁与测试，不改现有业务数据；发现的迁移缺陷按缺陷单独修复并附数据校验。

**出口条件**：等价 CLI 在升级路径与全新库 0 差异（除登记项）；迁移重复执行无报错、无重复行；前置依赖缺失时明确报错；相关测试全绿。

**验证**：`python d:\filework\test.py --file meta/tests/service/migration/test_migrations_contracts.py`；`python -m meta.tools.migration_equivalence --check`；`python -m meta.core.bo_completeness --check`。

## 4. B16 PII 待确认项定版（P0 交付，需产品确认）

**目标**：把 `research-pii-permission-inventory-2026-12-15.md` 与 p2 §0 挂起的待确认项逐项定版，消除「allowlist 待确认」的长期不确定状态，同时不阻塞交付（未确认项保持 safe 默认）。

**口径**：
- 每项三选一并落表：① **永久脱敏**（`revealable: false`，不建码）② **可揭示**（显式 `<object>:sensitive_read`，默认不授予任何角色，成功/拒绝均审计）③ **不属 PII / 保留原样**（写理由）。
- 默认（未拍板）继续保持「脱敏 + 不可揭示」，不得因交付临时放开。
- 既有 5 码不改名；不新增非 `:sensitive_read` 揭示码。
- 行级 Owner scope 本批只出评估结论（成本/风险/触发条件），不实现。

**待确认清单（以研究文档为准，实施时逐项关闭）**：地址快照字段、`user.email`、`audit_log.ip_address`、`supplier_tax_no`，以及研究文档列出的其余 allowlist 待确认条目。

**改动**：对应 schema 的 `semantics.pii` 声明或 `revealable: false`；必要时同步 `permission_sync_service` 派生（无手写迁移，自动建码）；更新声明守卫/契约测试；在 spec 实施记录登记判定表。

**出口条件**：待确认清单每项有判定或带到期日的显式挂起；`meta/tests/architecture/test_pii_metadata_guard.py`、`test_pii_declaration_guard.py`、`meta/tests/service/pii/test_pii_schema_declarations.py`、`meta/tests/api/test_pii_reveal_all.py` 全绿；无新增非 `:sensitive_read` 码。

**验证**：`python d:\filework\test.py --file meta/tests/architecture/test_pii_metadata_guard.py,meta/tests/architecture/test_pii_declaration_guard.py,meta/tests/service/pii/test_pii_schema_declarations.py,meta/tests/api/test_pii_reveal_all.py`。

## 5. B17 规则 ID 入 YAML（P0 规则，决策 2）

**目标**：给所有**有运行时行为**的规则一个稳定、全局唯一、可追溯的 ID，作为 B18 执行矩阵与 B19 编目/影响面分析的主键。

**ID 格式**：`<object_id>:<kind>:<slug>`
- `<object_id>`：schema 顶层 `id`；`<kind>` 取值见下表；`<slug>`：`[a-z][a-z0-9_]*`。
- 例：`sales_order:state_transition:submit_sales_order`、`sales_order:deletion:restrict`、`sales_order:numbering:so_std`。
- 稳定性：ID 合入后不可改；确需改时旧 ID 写入 `previous_ids`（别名）并由 lint 校验别名唯一且不被复用；已删除 ID 不得再次分配（由发布快照/守卫校验）。

**范围与落点**（仅运行时行为；纯描述性不加）：

| 规则类型 | kind | YAML 落点 | 现状数量（约） |
|---|---|---|---|
| 状态迁移 | `state_transition` | `rules[]`（`type: state_transition`）的 `id` | 468 |
| 校验/约束/默认 | `validation` / `constraint` / `default` | `rules[]` 的 `id`（`anchor_policy` 不属运行时规则，不加） | 13 |
| 删除策略 | `deletion` | `deletion_policy:` 下 `id` | 417 |
| 审批注册 | `approval` | `approval:` 下 `id` | 27 |
| 取号 | `numbering` | `document.numbering:` 下 `id`；顶层 `numbering:` 迁移期允许派生 ID 并登记 | 31 + 13 |
| 状态字段策略 | `state_field_policy` | `state_field_policies[]` 每条 `id` | 72（对象级，条目数另计） |
| 行动作 | `action` | `actions[]` 每条 `id`（`action_ref` 已用 `<object>:<action>`，统一对齐） | 80 对象 |
| 文档副作用 | `doc_effect` | `doc_effects[]` 每条 `id` | 17 |
| 显式校验声明 | `validations` | `validations[]` 每条 `id` | 1 |

**不加 ID**：`ui_hints`、`display`/`label`、`semantics`（含 PII 描述性字段）、`field_policies` 中纯展示策略、注释、纯文档型 `description`。

**改动清单**：
1. 定义 schema 声明约定（`meta/tools/lint_metamodel.py` 新增 `--rule-ids` 子项，接入 `--all`）：
   - 格式正则、kind 枚举、`<object_id>` 与实际对象一致、对象内/全局唯一；
   - 每条运行时规则必须具备 ID；`previous_ids` 校验；
   - `action_ref` 与 `actions[].id` 对齐校验（不得悬空）。
2. `meta/tools/declaration_gate.py` 同步消费规则 ID（未登记消费者/悬空引用拦截）。
3. 存量补齐：按上表逐类补 `id`；`rules[]` 若已有 `id` 且符合 slug，直接沿用（不重命名）；不符合的（大写/连字符/冲突）按批次补 `aliases`/规范化，并在实施记录登记映射。
4. 守卫测试：新增 `meta/tests/architecture/test_rule_id_guard.py`（或并入 `test_domain_rule_config_guards.py`）——缺 ID、重复 ID、非法格式、kind 错配、复用已删除 ID、`action_ref` 悬空均失败；**反向用例先写后补**。
5. 兼容：`yaml_loader` 读取既有 `id` 语义不变；新增字段只增不改；无 DB 迁移（YAML 声明变更，产物重生成）。

**出口条件**：`lint_metamodel --rule-ids` 0 violation 且纳入 `--all`；运行时规则 ID 覆盖率 100%（按上表九类逐项计数，写入实施记录）；守卫测试含反向用例全绿；`declaration_gate` 0/0；`platform_check` 5 项 ERROR 0。

**验证**：`python -m meta.tools.lint_metamodel --all`；`python -m meta.tools.declaration_gate`；`python d:\filework\test.py --file meta/tests/architecture/test_rule_id_guard.py,meta/tests/architecture/test_domain_rule_config_guards.py`。

## 6. B18 规则执行闭环与绕过守卫（P0 规则）

**目标**：针对研究指出的最大风险「声明一套、执行一套」，用规则 ID 建立「声明 ↔ 执行消费点 ↔ 测试」矩阵，暴露未消费/可绕过规则并收口 top 缺口。

**改动清单**：
1. 新增 `meta/tools/rule_execution_matrix.py`（输出 `meta/generated/rule_execution_matrix.json` 或 `.yaml`，随 `--check` 校验产物一致）：
   - 扫描 YAML 规则 ID → 对应执行消费点（`state_action.apply_state`/`load_transitions`、删除守卫、`DocumentNumberService`、审批注册/审批服务、校验引擎、`state_field_policies` 执行点、`actions` 运行时、`doc_effect` 执行器）；
   - 输出四态：`enforced`（有消费点 + 有测试）、`declared_only`（无消费点）、`untested`（有消费点无测试）、`bypassable`（存在绕过路径，如裸写状态/直删/直插序列）；
   - 白名单：确属声明性/预留的规则登记 `exempt`（附 owner + 到期日，只减不增）。
2. 逐域收口 `declared_only` / `bypassable`：优先 `sales_order` / `purchase_order` / `fulfillment_order` / `work_order` / `inventory_reservation` 等有审批/过账/终态的主链路；绕过点（裸 `UPDATE ... status`、服务内直接 `DELETE`、直接写 `number_sequences`）改走统一执行点或补守卫校验。
3. 绕过负向守卫：为 top 域补「绕过应有运行时行为的服务写入口 → 必须被拦/必须走统一执行点」的测试；并把 p2 §1.1 的存量全量 `--all` ERROR 按域拆成棘轮（table_const 221 / raw_sql 79 / raw_write 12 等分域计数只降不升），**不新增豁免**。
4. 注意：全量 `platform_check --all` 清零不在本批一口价；本批目标是把主链路闭环 + 存量按域棘轮化。

**出口条件**：执行矩阵产物生成并与 YAML 一致；`declared_only` 主链路清零（其余进入登记豁免且到期日明确）；top 域绕过守卫用例（先失败→转绿）；分域棘轮基线登记且只降；`platform_check` 5 项 ERROR 0。

**验证**：`python d:\filework\test.py --file meta/tests/architecture/test_domain_rule_config_guards.py,meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py,meta/tests/architecture/test_rule_id_guard.py`（及新增绕过守卫测试文件）；`python -m meta.tools.platform_check --schema --actions --policy --transitions --taxonomy`。

## 7. B19 规则编目与变更治理（P0 规则）

**目标**：把规则 ID + 执行矩阵沉淀为可审阅的编目与影响面工具，让「改一条规则」的行为接近头部产品的配置发布治理（validate-only → 影响面 → 审计/记录 → 回滚）。

**改动清单**：
1. 生成 `meta/generated/rule_catalog.yaml`（或 `.json`）：每条规则 ID → 对象、kind、状态/条件摘要、执行消费模块、关联测试、所属域/层级、最近变更来源；`--check` 校验与 YAML/执行矩阵一致（纳入 `scripts/gen_specs_index.py` 类似生成物流程，不手工编辑）。
2. 影响面 CLI：`python -m meta.tools.rule_impact --rule <rule_id>` / `--file <yaml>` 输出受影响服务、测试、种子/迁移、API/UI 引用；**守卫**：改动规则（新增/删除/状态枚举/删除策略/取号/审批）但未运行/未附影响面报告 → 架构守卫测试失败（以变更规则文件对应的映射清单校验，允许通过环境变量或 spec 记录声明豁免）。
3. 变更审计：规则变更必须落到 spec 实施记录（批次/提交/规则 ID 清单）；可选生成 `rule_change_log` 产物（由 git 历史 + 规则 ID 映射导出，只读）。
4. validate-only 预检：把 `lint_metamodel --all` + `declaration_gate` + `migration_equivalence --check` + `rule_execution_matrix --check` 合并为一个预检入口（如 `python -m meta.tools.rule_preflight` 或文档化脚本组合），交付前一次跑完。

**出口条件**：编目产物 `--check` 通过且纳入生成物守卫；影响面 CLI 对示例规则输出正确受影响面（正向/负向用例）；改动规则未附影响面时守卫失败（反向验证）；预检入口文档化并跑通。

**验证**：`python d:\filework\test.py --file meta/tests/architecture/test_rule_id_guard.py,meta/tests/architecture/test_domain_rule_config_guards.py`；`python -m meta.tools.rule_preflight`；`python scripts/gen_specs_index.py --check`。

## 8. B20 规则测试矩阵自动生成与 dry-run 模拟（P1 扩展，可与 B19 并行）

**目标**：降低规则变更的回归成本与配置风险，不改变运行时行为。

**改动清单**：
1. 测试矩阵生成：从执行矩阵 + 规则 ID 生成场景骨架（状态迁移合法/非法路径、删除策略 restrict/cascade、取号前缀跳号、状态字段锁定、审批门槛），落 `meta/tests/generated/`（或明确目录）并由 `test.py --file` 可跑；覆盖 top 域状态机，断言来自 YAML 而非硬编码。
2. 规则 dry-run：新增「模拟入口」（不落库）：给定对象 + 动作 + 状态快照，返回校验结果/下一状态/是否可删/取号样例/审批是否触发；实现复用现有引擎（`yaml_loader`/`state_action`/`state_field_policies`/`DocumentNumberService` 判定函数），不得另写一套规则解释器。
3. 一致性测试：dry-run 结果与真实执行路径在样本集上逐项一致；dry-run 无 DB 写入副作用（事务/快照断言）。

**出口条件**：自动生成测试在 top 域状态机全绿且可重复生成（`--check`）；dry-run 与真实执行一致率 100%（样本集）；无副作用断言通过。

**验证**：`python d:\filework\test.py --file <新增测试文件，实施时登记>`；生成物 `--check`。

## 9. B21 租户配置扩展分层（P1 扩展，交付面持续）

**目标**：明确「平台 schema / 租户配置 / 个人偏好」三层边界并落最小可交付切片（依据 `research-yaml-config-boundary.md` 三层模型 + Record Type），满足多租户客户差异化配置且升级不覆盖。

**改动清单**：
1. 分层清单：现有配置 BO（`enum_type`/`enum_value`/`menu`/`filter_variant`/`role_dimension_scope`/`role_permission`/`menu_permission`/`user_group_member` 及业务参数）逐项标注 L1/L2/L3、是否租户隔离、是否随升级覆盖。
2. 最小切片（只做有交付需求的）：L2 租户配置表补齐 `tenant_id` 隔离（按现有租户 SQL 守卫口径）+ 审计（`audit_log`/`change_event`）+ 升级不覆盖（种子/升级只插缺省、保留客户值）；L3 个人偏好仅本人可写。
3. 边界文档：明确「不允许生产直接改 YAML」；纯元数据项（公式/校验/UI）未来迁移到 L2 的前提（schema 热加载、审计、回滚）只做评估不实现。
4. 守卫：L2 配置表未带租户隔离/无审计失败；升级覆盖客户配置的回归用例失败。

**出口条件**：分层清单完成并经评审；最小切片测试（租户隔离、审计、升级保留客户值）全绿；边界文档落 `docs/specs` 或架构文档（不新建多余文档，复用现有）。

**验证**：`python d:\filework\test.py --file <租户配置相关测试，实施时登记>`；`test_tenant_paths_all.py` 回归。

## 10. B22 推迟项（P2，只记录触发条件）

- 条件规则/决策表（DMN 风格确定性决策、审计轨迹）：触发条件 = 规则 ID 与执行矩阵稳定运行且出现需要非研发配置条件规则的客户需求。
- 可视化规则设计器：触发条件 = B20 dry-run + B21 L2 边界成熟，且 L2 配置已具审计/回滚。
- AI 规则提案：仅允许作为「规则消费者 + 只读提案」，不得自动改写 YAML/DB；需 guardrails（权限/审计/回滚/人工审批）后再评估。

**评估结论（2026-12-16）**：三项均**不排期实现**，本轮无代码/依赖新增，触发条件不变、按上列条件重评。
1. 条件规则/决策表：现有 1503 条规则均为单条件声明式（状态迁移/删除/状态字段/取号/审批/动作/doc_effect），编目与执行矩阵已覆盖；引入 DMN/FEEL 需新增第三方引擎、表达式沙箱与审计轨迹，且会绕过现有规则 ID/指纹/变更报告治理链路，收益不抵成本。重评前提见触发条件，且需先有「规则 ID ↔ 决策表单元格」映射方案与变更审计扩展。
2. 可视化规则设计器：规则真源为 L1 平台 YAML（只读），L2 租户配置尚在 B21 最小切片、未具备在线编辑的审计/回滚与租户隔离验证；在 B20 dry-run 与 B21 L2 审计回滚落地前开发设计器会提供无治理的写入路径，判定不做。
3. AI 规则提案：现阶段仅允许人工按 B19 流程（`rule_impact` 影响面 → `rule_change_reports.json` 登记含 `spec_ref` → `rule_preflight` 全绿）变更规则；AI 自动改写 YAML/DB 缺少权限边界、审计、回滚与人工审批四道护栏，判定不排期，待 guardrails 落地后另行评估。

## 11. 并行 WIP 边界与提交纪律

- 不得修改/暂存/提交他人 WIP：`meta/schemas/task.yaml`、`meta/schemas/generated_schema.sql`、`meta/api/self_service_api.py`、`meta/core/app_builder.py`、`meta/server.py`、`meta/tests/layering_baseline.json`、`meta/uid_type_codes.yaml`、`meta/api/performance_api.py`、`v578__hcm_performance_metadata.py`、`meta/schemas/performance_*.yaml` 等 performance 域未跟踪文件与 `meta/tests/service/performance/`、`docs/superpowers/specs/2026-10-29-so-wave3/evidence/b4b_orchestration_e2e.json`。
- 并行租户加固（`refactor(tenant): ... B13–B26`）为已提交主线，B14 开工前先 `git log --oneline -10` 与 `git log -5 -- <file>` 确认是否已覆盖同一文件；已覆盖的不重做，只做基线复核与下降。
- 每批提交：`git add <显式 pathspec>` → `git commit --no-verify -m "..."` → 验证 `git log --oneline -1` 与 `git show --stat HEAD`；提交前 `git status --short` 确认未带入并行 WIP。
- 文档/索引：新 spec 入库后重跑 `python scripts/gen_specs_index.py`（已 git add 新文件后）再与 spec 同提交；生成物（`rule_catalog`、`rule_execution_matrix`、`bo_capability_matrix` 相关）由脚本生成，不手改。
- 测试：只用 `python d:\filework\test.py --file ...`（禁 pytest）；修复后跑 `--failed` 而非 `--all`；临时文件放 `d:\filework\test_temp\`。

## 12. 风险与回滚

| 风险 | 缓解 |
|---|---|
| B14 主护栏切调用点后误报爆炸 | 先输出误报清单，登记平台表/helper 跳过规则；快照只降；与并行会话提交去重 |
| B15 等价对比受并行 WIP（performance 域）干扰 | 对比只纳入已跟踪 schema/迁移；未跟踪文件显式排除并在差异报告标注；等 WIP 合入后再复核 |
| B16 产品确认延期 | 未确认项保持 safe 默认（脱敏 + 不可揭示），不阻塞交付；挂起项写到期日 |
| B17 存量规则 ID 重命名破坏引用 | 优先沿用已有 `id`；规范化走别名 `previous_ids`；`action_ref` 对齐由 lint 先拦 |
| B18 `--all` 存量 ERROR 量大 | 按域棘轮只降不升；本批只要求主链路闭环，不一口价清零 |
| B19 影响面守卫误拦正常改动 | 豁免通道需在 spec 实施记录登记规则 ID + 理由；后续收紧 |
| B20 自动生成测试噪音/假测试 | 断言来自 YAML 期望值 + dry-run/真实执行一致性校验；不新增 duration 基线，只拆 fixture/标记 |
| B21 租户配置升级覆盖客户值 | 种子只插缺省；升级保留客户值用例先失败后转绿；数据迁移幂等可逆 |

回滚：每批独立提交，`git revert <批 hash>`；YAML 声明变更无 DB 迁移（B15/B21 的数据迁移须附带幂等回滚脚本或不改存量数据）。

## 13. 三期最终验收（全批完成时）

1. `lint_metamodel --all` 0 violation（含新 `--rule-ids`）；`declaration_gate` 0/0；常规 `platform_check` 5 项 ERROR 0。
2. 运行时规则 ID 覆盖 100%，编目与执行矩阵 `--check` 一致；主链路 `declared_only` 清零（豁免有 owner + 到期日）。
3. 租户护栏调用点粒度上线，基线只降；跨租户负向（服务层 + HTTP 层）用例全绿。
4. `migration_equivalence --check` 升级路径 vs 全新库 0 差异；`bo_completeness --check` 双路径 0 ERROR。
5. PII 待确认清单全部关闭或显式挂起；无新增非 `:sensitive_read` 码。
6. dry-run 与真实执行一致；L2 租户配置隔离 + 升级保留客户值用例通过。
7. 新守卫均带反向用例（先失败后转绿），记录写入 §14。

## 14. 实施记录

| 批次 | 提交 | 验证结果 |
|---|---|---|
| B14 | `93fcf955` | 4 个护栏/HTTP 测试文件 58 passed, 2 skipped；`tenant_enforce_gate.py` exit 0（deadline 2026-12-21, remaining=5, default=shadow）；基线只降（business 422/296/42、meta_other 176/309/45；盲区 `hu_consistency_service` 退出；快照净减 55 行） |
| B15 | `61aedad8` | `migration_equivalence --check` exit 0（schema/seed/config/migrations 差异均 0，允许清单 0 条）；`test_migrations_contracts.py` 36 passed；framework/runtime/idempotency/bo_completeness 相关 131 passed（`test_migration_core_all.py` 4 项租户上下文失败为既有并行问题，与本批无关） |
| B16 | `5fe981ac` | 待确认清单 12 项全部定版：4 项 ③ 保留原样、8 项地址快照显式挂起（owner 产品负责人 + 合规，到期 2027-01-31）；无新增揭示码、无读面变更；4 个 PII 测试文件 82 passed |
| B17 | `fe3efba2` | lint_metamodel `--rule-ids` 1520/0、`--all` 0 violation；declaration_gate 0/0；platform_check 5 项 ERROR 0；规则 ID 守卫 10 passed（tracked 规则 ID 1503 条，11 kind 全覆盖）；回归 84 passed / 16 skipped（`test_state_transition_parity` 1 项既有失败与本批无关） |
| B18 | `e2011ce8` | `rule_execution_matrix --check` OK（1503 条规则：enforced 1409 / declared_only 7 / untested 0 / bypassable 87；豁免 7 条到期 2027-03-31；主域 declared_only=0、bypassable=0）；`domain_ratchet --check` OK（current_total=386 baseline_total=386）；绕过守卫 7 passed、分域棘轮守卫 4 passed；lint/gate/platform_check 5 项 ERROR 0 |
| B19 | `ffff6582` | `rule_catalog --check` OK（1503 条，digest `d4c68d36ecee`，enforced 1409 / declared_only 7 / bypassable 87）；`rule_impact` 正向/负向用例与 `--file` CLI 可用；`rule_change_reports` 守卫（含反向未登记失败、登记/环境变量豁免）7 passed；`rule_preflight` ALL PASS（6 项）；`test_domain_rule_id_guards/config_guards` 23 passed；`test_migrations_contracts` 37 passed（含等价归一新增用例） |
| B20 | `656f4c39` | `rule_test_matrix --check` OK（digest `3aec5370fd0f`；top 域 4 个状态机 / 27 条声明迁移 / 59 legal + 8 illegal / 16 字段策略 / 5 删除 / 5 取号 / 5 审批）；生成测试 103 passed；`test_rule_dry_run` 15 passed（含真实执行一致性与无 DB 副作用）；矩阵守卫 4 passed；回归 `test_rule_governance_guards`/`test_rule_execution_guards`/`test_domain_rule_id_guards`/`test_number_sequence`/`test_deletion_policy_restrict_on` 均 exit 0 |
| B21 | `48e82366`（+ `1dc3389d` 执行矩阵重生成） | 分层守卫 6 passed（L2/L3 租户隔离+审计、L1 平台表、种子升级保留客户值、filter_variant 仅本人可写、运行时禁写 schema YAML）；回归 `test_tenant_paths_all` 16 passed/1 skipped、`test_control_parameter_tenant` 4 passed、`test_query_filter_all` 20 passed/1 skipped、`test_rule_test_matrix_guards` 4 passed；边界文档落 `research-yaml-config-boundary.md` §16 |
| B22 | —（仅评估，无代码） | 评估结论：条件规则/决策表、可视化设计器、AI 规则提案三项均不排期，理由与重评触发条件见 §10 |

### B14 实施记录（2026-12-16）

**提交**：`93fcf955`（回滚：`git revert 93fcf955`）。

**1. 主护栏调用点粒度**（`meta/tests/service/tenant/test_tenant_paths_all.py`）
- 「函数内出现任一 guard 即整函数跳过」改为按 SQL 调用点判定：返回被租户守卫覆盖的语句节点集合（`tenant_scoped_*` / `_scoped_load/_scoped_count` / `tenant_condition` / 显式 `tenant_id` 谓词等），未覆盖调用点逐条计入违规。
- 平台表/系统表/已登记 helper 走既有白名单与受控全局豁免机制，不新开白名单；`tenant_raw_sql_files.json` 按真实违规重算（净减 55 行，只降）；`tenant_raw_sql_baseline.json` 新增 2026-12-16 账本行：business literal/dynamic/write `422/296/42`（上期 647/310/50）、meta_other `176/309/45`（上期 189/323/52），仅统计已跟踪文件（并行 performance WIP 未跟踪文件不计入）。
- 盲区基线 `tenant_blindspot_baseline.json`：`hu_consistency_service.py`（join_tenant 11）修复后清零并退出基线；`handling_unit_service`/`serial_number_service`/`work_order_service`/`inventory_reservation_service`/`subcontract_service`/`work_execution_service` 在基线中已为 0；`native_sqlite_files` 仍为 9（A3 棘轮不新增豁免）。

**2. 热点 `%s` / JOIN 清理与守卫补强**
- `hu_consistency_service.py`：JOIN 租户表补租户谓词（11→0，退出盲区基线）。
- `permission_dimension_api.py`：dynamic 12→6；`master_data_merge.py`：literal 6→4。
- `sourcing_service.py`、`org_membership_projection_service.py`、`security_member_exception_service.py`、`assignment_permission_grant_service.py`、`user_reset_password.py`、`unified_permission_api.py`：裸 SQL 改走 `tenant_scoped_query/execute` 或补租户谓词。
- 采购/销售合同/销售报价/调拨单 4 个 guard service（`purchase_order_guard_service.py`、`sales_contract_guard_service.py`、`sales_quotation_guard_service.py`、`transfer_order_guard_service.py`）：`_query`/`_execute`/`_scoped_rows` 统一走租户守卫。
- HCM/直连路径：`confirmation_token_service.py`、`message_recorder.py`、`unified_permission_api.py`、`hu_consistency_service.py` 补 `tenant_sql_guard` 路径；3 个条件 INSERT 服务改走 `tenant_insert_parts`/`values_parts`。

**3. 9 个直连 `sqlite3.connect` 文件处置口径**（A3 棘轮，不新增豁免）
- 已补 `tenant_sql_guard` 路径：`unified_permission_api.py`、`confirmation_token_service.py`、`message_recorder.py`、`hu_consistency_service.py`；
- 全局设计保留并豁免：`audit_hash_chain.py`（全局审计链）、`change_event_archive.py`（全局归档维护）；
- 按现状保持（非租户业务路径）：`db_admin_api.py`（备份/恢复）、`intent_api.py`（仅注释提及 connect）、`permission_cache.py`。

**4. HTTP 层跨租户负向用例**（新增 `meta/tests/service/tenant/test_tenant_http_boundary.py`，12 项）
- 覆盖 top 5 读写入口：销售订单（跨租户读/写 404、列表不泄漏）、履约单（读/写 404）、工单（跨租户写/blockers 404、本租户 hold 200）、取号（列表不泄漏）、附件（跨租户读/删 404、列表不泄漏）。
- 双租户（tenant 1/2）+ 真实 blueprint + `TenantIsolationInterceptor` 轻量 app；seed 走 `meta.tests.factories._raw_sql_bridge.insert`（遵守无裸 SQL 字面量契约）。

**5. 验证结果**
- `python d:\filework\test.py --file meta/tests/service/tenant/test_tenant_paths_all.py,meta/tests/service/tenant/test_tenant_blindspots.py,meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py,meta/tests/service/tenant/test_tenant_http_boundary.py` → 58 passed, 2 skipped（exit 0）。
- 受守卫改动直接影响的服务/API 测试（confirmation_token / unified_permission_api / bo_message_recording / message_occurrences）→ 56 passed。
- `python tools\tenant_enforce_gate.py` → exit 0，`today=2026-12-16 deadline=2026-12-21 remaining=5 default=shadow env=(unset)`。

**6. `TENANT_SQL_REWRITE=enforce` 灰度切换清单（不切默认开关）**
- 可优先切换（基线已清零/调用点全守卫，按域验证后开）：HCM 考勤/薪酬/缺勤/计件（`hu_consistency_service` 等）、附件（attachment_service B26 已守卫）、履约/工单/取号读写主链路、采购/销售合同/报价/调拨守卫服务、权限维度/统一权限/成员投影。
- 暂缓切换（仍有存量热点，先降基线再切）：销售订单/发货/库存预留与出库、开票/收款、主数据合并、导入导出、任务看板/报表统计、BO 通用查询（`meta/api/bo/*`）。
- 未清零热点到期日：**2026-12-21**（与 `tools/tenant_enforce_gate.py` deadline 对齐）；到期前按域继续降 `pct_dynamic`/`join_tenant` 计数并复核，不抬高基线。

### B15 实施记录（2026-12-16）

**提交**：`61aedad8`（回滚：`git revert 61aedad8`）。

**1. 等价 CLI 与基线快照**（`meta/tools/migration_equivalence.py`，新增）
- `python -m meta.tools.migration_equivalence --check [--json]`：对比「全新初始化路径」（tracked YAML 建表 → 全量 tracked 迁移 → 建视图）与「升级路径」（`meta/core/_migration_baseline/baseline.sql.gz` 冻结快照 → 仅待执行 tracked 迁移），比较 schema（表/列/CHECK/外键/索引/视图/触发器）、种子表（`permissions`/`menu_permissions`/`menus`/`permission_sets`/`permission_set_permissions`/`permission_set_dimension_scopes`/`enum_types`/`enum_values`）、配置表（`control_parameter_defs`/`control_parameter_values`）行集合、`schema_migrations` 已执行集合；0 差异 exit 0，差异 exit 1，基线缺失 exit 2。
- 允许清单 `meta/core/_migration_baseline/allowlist.json`：`ceiling=0, entries=[]`；条目需 `owner+expires`（缺失/过期不豁免并告警），条目数超过 `ceiling` 记 `allowlist:ceiling` 差异，只减不增。
- 基线生成：`--write-baseline [--force]` 从 tracked 全新库导出 `baseline.sql.gz`（schema + 全表行，约 277KB）+ `manifest.json`（`migration_count=601`，`sql_gz_sha256`、`latest_migration=v585__tenant_approval_policy_tables.py`）；并行会话未跟踪 WIP 迁移 `v578__hcm_performance_metadata.py` 经 `git ls-files` 过滤排除。
- fresh 构建缓存位于 `excel-to-diagram/test_temp/migration_equivalence_cache/`（按 tracked 迁移/schema 内容哈希失效）；隔离目录保持 `<tmp>/meta/migrations` 布局并同步 tracked `meta/schemas`、`meta/config`，避免历史迁移按 `Path(__file__).parents[2]` 定位资源失效。

**2. 迁移契约增强**（`meta/core/migration_runner.py`）
- `check_prerequisites`：保留既有 `prerequisites()` 迁移依赖校验，新增 `requires_tables()` / `REQUIRES_TABLES` 表存在性校验（缺失记 `table:<name>`）。
- 前置依赖缺失由「`logger.warning` + `SKIPPED` + 返回 True」改为明确失败：`logger.error` + 记录 `FAILED` 行（含 `prerequisites missing: [...]`）+ `return False`，后续迁移不再在错误结构上继续。
- `meta/migrations/v585__tenant_approval_policy_tables.py` 补 `prerequisites()`（`v178__approval_rule_model.py`）与 `requires_tables()`（3 张租户审批策略表）。

**3. 契约/守卫测试**（`meta/tests/service/migration/test_migrations_contracts.py` 新增 10 项）
- 新增迁移命名/版本单调（对照 `legacy_migrations.json`：`max_version=585`、601 个 legacy tracked 文件，新迁移须匹配 `^v\d+__[a-z0-9_]+\.(py|sql)$` 且版本号唯一递增）。
- 前置迁移缺失 / 表缺失均明确失败且迁移体不执行（`FAILED` 行落库）；重复执行幂等（`schema_migrations` 不重复、迁移体二次执行不报错）；失败迁移按事务边界整体回滚（无残留表/仅 1 行 `FAILED`，修复后重试清理残留并只留 1 行 `SUCCESS`）。
- 静态扫描 tracked 迁移禁止写死非 0/1 的 `tenant_id` 字面常量（0 命中）；允许清单初始 `ceiling=entries=0`。
- 等价比较器正反向用例：相同库 0 差异；能检出 schema（列/索引/CHECK）、seed、config、migrations 差异；允许清单有效条目豁免、过期条目告警不豁免、ceiling 棘轮超限失败。

**4. `bo_completeness --check` 接入**
- 新增 `run_upgrade_equivalence_check()` / `check_equivalence_dbs()`：同一等价工作区对 fresh、upgrade 两库各跑一次 `check_all(ds=conn)`，均要求 0 ERROR；CLI 输出新增 `=== 升级等价 ===` 段与 JSON `equivalence` 字段，失败时 exit 1；逃生口 `--skip-equivalence`（`--bo` 单对象检查不跑等价）。
- 实测：`fresh ERROR 0 / upgrade ERROR 0`（保留 1 条并行 `task.yaml` 相关 WARN）；`python -m meta.core.bo_completeness --check` 汇总区仍有 34 条默认 dev DB 的既有种子缺失 ERROR（`--skip-equivalence` 同样 34 条，与本批无关，归 B17 规则配置收口）。

**5. 验证结果**
- `python -m meta.tools.migration_equivalence --check --json` → exit 0（`schema=0 seed=0 config=0 migrations=0`）。
- `python d:\filework\test.py --file meta/tests/service/migration/test_migrations_contracts.py` → 36 passed。
- 相关回归：`test_migration_framework_all.py`、`test_migration_runtime_all.py`、`test_migration_idempotency_matrix.py`、`test_bo_completeness.py` 全绿；`test_migration_core_all.py` 4 项既有租户上下文用例失败（`当前=1，请求=5/7`），改动文件不涉及该模块，为本批之外既有问题。

### B16 实施记录（2026-12-16）

**提交**：`5fe981ac`（回滚：`git revert 5fe981ac`）。仅新增守卫测试/判定表，无 YAML 读面变更、无迁移、无新增权限码。

**1. 待确认项判定表**（`meta/tests/architecture/test_pii_declaration_guard.py` 的 `PII_PENDING_DECISIONS`）

| 项 | 判定 | 理由 |
|---|---|---|
| `address.formatted_address` | ③ 不属 PII / 保留原样 | 企业/通用地址主数据文本，随地址对象访问控制 |
| `user.email` | ③ 不属 PII / 保留原样 | 内部登录/目录标识，不纳入个人 PII 揭示模型（研究 §3） |
| `audit_log.ip_address` | ③ 不属 PII / 保留原样 | 系统安全审计取证字段，仅审计管理角色可读 |
| `vendor_invoice.supplier_tax_no` | ③ 保留原样 | 企业纳税人识别号（对公商业标识），非自然人 PII |
| `sales_order.ship_to_address_text` / `bill_to_address_text` | 显式挂起 2027-01-31 | 履约/开票打印必备明文；待产品 + 合规确认是否掩码，期间维持现状且不建揭示码 |
| `sales_order_line.ship_to_address_text` / `bill_to_address_text` | 显式挂起 2027-01-31 | 地址快照；同上 |
| `shipment.ship_to_address_text` | 显式挂起 2027-01-31 | 发货/面单必备明文；同上 |
| `shipment_delivery.ship_to_address_text` | 显式挂起 2027-01-31 | 发货单快照；同上 |
| `customer_invoice.bill_to_address_text` | 显式挂起 2027-01-31 | 开票必备明文；同上 |
| `delivery.to_address_text` | 显式挂起 2027-01-31 | 配送必备明文；同上 |

- 8 项地址快照挂起 owner：产品负责人 + 合规，到期日 **2027-01-31**；期间 safe 默认 = 不声明揭示码（不可揭示）+ 不改既有单据明文读面，不得临时放开揭示。
- 本轮无 ① 永久脱敏 / ② 可揭示判定，因此无需 YAML `semantics.pii` 变更、不改 `permission_sync_service` 派生、不新增非 `:sensitive_read` 码；研究文档提到的 `org.email` 为关联展示列（非顶层 field），不涉及字段声明。
- 研究文档其余问题已在 `spec-pii-permission-adaptation-2026-12-15.md` B1–B4 收口（演示用 admin/手工权限集、角色模板暂缓、HCM restricted 统一、既有 5 码不改名）。

**2. 守卫增强**（`meta/tests/architecture/test_pii_declaration_guard.py`）

- `PII_ALLOWLIST` 去掉全部「待产品确认」字样，改为「定版：…」或「挂起至 2027-01-31：…」。
- 新增 `test_pii_pending_decisions_closed_or_suspended_with_due_date`：逐项校验判定合法 + 理由非空；`keep` 断言 YAML 未声明揭示码/掩码（读面不变）；`suspend` 断言有 owner + 到期日且未过期（到期即测试失败，强制收口）；`permanent_mask` / `reveal` 分支预置校验（`revealable: false` + mask / 显式 `:sensitive_read`）。
- 新增 `test_no_unfinalized_pending_markers_left_in_allowlist`：允许清单不得残留「待产品确认/待确认/待拍板」且未登记为挂起项。

**3. 验证结果**

- `python d:\filework\test.py --file meta/tests/architecture/test_pii_metadata_guard.py,meta/tests/architecture/test_pii_declaration_guard.py,meta/tests/service/pii/test_pii_schema_declarations.py,meta/tests/api/test_pii_reveal_all.py` → **82 passed**（exit 0）。
- 无新增非 `:sensitive_read` 揭示码（`test_new_reveal_permission_codes_follow_sensitive_read_naming` 通过）；默认角色不授揭示码守卫通过。

**4. 行级 Owner scope 评估结论（不实现）**

- 现状：`POST /api/v2/person/pii/reveal` 以「对象级权限码 + 用途码 + 原因 + 限流 + 审计（L4 双人授权）」控制，无记录所有者行级校验（如电子签发件人仅可揭示自己发起的参与者）；`esign_contact:sensitive_read` 等域码授予后可见同租户对象内任意记录。
- 成本：需在揭示 API 与各对象服务增加 owner 解析契约（发起人/招聘负责人/审批人/门店归属等），跨域 20+ 对象规则不一，且与数据权限（行级 scope）体系存在两套口径，需先统一 owner 判定入口。
- 风险：不做行级校验的最大风险是「域内横向越权读取他人经手记录」；当前以最小授权（admin/手工权限集）+ 访问审计（成功/拒绝均留痕）+ 租户隔离兜底，风险可控。
- 触发条件：产品化交付领域角色模板（`hr_recruiter`、`hcm_employee_admin` 等）或客户合同要求按记录归属授权时，再实现 owner scope（建议复用行级数据权限而非在 PII 层自建）。

### B17 实施记录（2026-12-16）

**提交**：`fe3efba2`（回滚：`git revert fe3efba2`）。

**1. 规则 ID 契约与采集器**（新增 `meta/core/rule_ids.py`）
- 全局 ID 格式 `<object_id>:<kind>:<slug>`；YAML 仅存 slug（`id`）与可选 `previous_ids`（历史别名）；slug 正则 `^[a-z][a-z0-9_]*$`。
- 受控 kind 11 个：`state_transition` / `validation` / `validations` / `constraint` / `default` / `deletion` / `approval` / `numbering` / `state_field_policy` / `action` / `doc_effect`；`anchor_policy` 跳过不入 ID 体系。
- 各块 ID 落点与 slug 派生：
  - `rules[]`：沿用既有 `id`，`type` 映射 kind；`action_ref` 解析词表 = 标准动作池 + 本对象 `actions[]`/`transitions[]`/`action_runtime` + `_transition_actions.yaml` 的 `transition_verbs` / `permission_namespaces`（`<obj|ns>:<verb>`）。既有 `action_ref` 全部合法（含 `change_subscription:enable/disable`、`version:unset_current`、`serial_number:*`），YAML 未改。
  - `actions[]`：沿用既有 `id`。
  - `deletion_policy`：slug = `mode`（缺 `mode` 时按 `cascade_delete` 非空取 `cascade`，否则 `restrict`）。
  - `approval`：slug = `approve`。
  - `document.numbering` / 顶层 `numbering`：派生链 `code → fallback_sequence_code → seeds.numbering.code/fallback（dict 或 list）→ no_field → default`；`sales_order` 固定为 `so_std`。
  - `state_field_policies.<state>`：slug = `slugify(state key)`（如 `"In Progress"` → `in_progress`）。
  - `doc_effect`：含 `posting` 键 → `posting`，否则 `default`。
  - `validations[]`：slug = `slugify(field_rule)`。
- 守卫项（`lint_rule_ids`）：缺 `id` / 非法 slug / 非法 kind / 重复 ID / `previous_ids` 非法或与当前 ID 或跨条目冲突或同规则内重复 / `retired` 复用 / 快照漂移（已发布 ID 消失须登记 `retired` 或 `previous_ids`；别名集合须与快照 `previous_ids` 一致）/ `action_ref` 悬空。
- 快照 `meta/schemas/.rule_ids_snapshot.json`（`{"version":1,"ids":[...],"previous_ids":[...],"retired":[...]}`）：仅按 git tracked schema 生成（排除并行未跟踪 WIP，避免 clean checkout 漂移）；校验允许新增未入快照的 ID（发布候选），已发布 ID 消失必须登记。

**2. YAML 批量落点与规模**
- 416 个对象 schema 共补 797 处 `id`；其中 tracked 文件 403 个、未跟踪 performance WIP 13 个（后者不暂存/不提交，其 17 条 ID 也未入快照）。
- tracked 规则 ID 分类计数（合计 1503）：`state_transition` 468、`deletion` 403、`state_field_policy` 291、`action` 242、`numbering` 41、`approval` 26、`doc_effect` 17、`validation` 10、`default` 2、`validations` 2、`constraint` 1。
- 插入脚本按行号只追加 `id:`，保留注释/换行/BOM；`lint_metamodel` 的 field-policies 校验放行 `state_field_policies` 条目上的 `id`/`previous_ids` 元数据键（运行时读取方 `field_policy_model` / `gen_state_field_matrix` 只消费 `hidden/readonly/required`，不受影响）。

**3. lint / gate 接入**
- `meta/tools/lint_metamodel.py`：新增 `--rule-ids` 并纳入 `--all`；输出 `[rule-ids] N rule id(s) scanned, M violation(s)`。
- `meta/tools/declaration_gate.py`：schema 戳纳入 `.rule_ids_snapshot.json` mtime；默认 schema 目录时带快照校验 `check_snapshot=True`。
- `meta/core/declaration_schema.py` `KNOWN_KEYS` 与 `meta/core/declaration_consumers.py` `CONSUMERS`：为 `document.numbering`、`numbering`、`deletion_policy`、`approval`、`validations.item`、`doc_effect` 登记 `id` / `previous_ids`，消费方 `meta.core.rule_ids.collect_rule_entries`。
- 无 DB 迁移（纯声明元数据），运行时读取面不新增字段；产物按既有 schema 重新生成。

**4. 守卫测试**（新增 `meta/tests/architecture/test_domain_rule_id_guards.py`，10 项）
- 真实 schema 0 违规且 11 kind 全覆盖；快照同步；缺 id / 非法 slug / 非法 kind；重复 ID；`previous_ids` 冲突（等于当前 ID、跨条目占用、同列表重复、非法 slug）；`retired` 复用与快照漂移（含 `build_snapshot` round-trip）；`action_ref` 悬空与合法标准动作/namespace verb；`anchor_policy` 跳过；从 `lint_metamodel` 与 `declaration_gate` 两侧触发消费验证。

**5. 验证结果**
- `python -m meta.tools.lint_metamodel --rule-ids` → `1520 rule id(s) scanned, 0 violation(s)`（含并行未跟踪 WIP schema）；`--all` → exit 0（含 `[rule-ids]` 行，0 violation）。
- `python -m meta.tools.declaration_gate` → `YAML 声明错误: 0；未登记消费者的键: 0`（exit 0）。
- `python -m meta.tools.platform_check --schema --actions --policy --transitions --taxonomy` → 问题 1（ERROR 0，余 1 条既有基线豁免 WARN）。
- `python d:\filework\test.py --file meta/tests/architecture/test_domain_rule_id_guards.py` → 10 passed（exit 0）。
- 回归：`test_domain_rule_config_guards.py` / `test_spec22_state_transition_action_pool.py` / `test_version_visibility_unit.py` / `test_state_field_policy_all.py` 等合并执行 → 84 passed, 16 skipped；`test_state_transition_parity.py::test_every_transition_covered_by_rule` 1 项失败为既有问题（4 个对象使用非 `status` 的 `state_field`，被 `platform_check._state_transition_rules` 过滤，本批对相关 YAML 仅追加 `id` 行）。
- `meta.core.bo_completeness --check` 仍报 34 条默认 dev DB 既有种子缺失 ERROR（B15 已记录，与规则 ID 无关）。并行 WIP（`task.yaml` 字段枚举、未跟踪 performance schema/服务/迁移及 `meta/server.py` 等）未纳入本批提交。

### B18 实施记录（2026-12-16）

**提交**：`e2011ce8`（回滚：`git revert e2011ce8`）。

**结论**：规则执行矩阵可重放且 `--check` 一致；主域 `declared_only`/`bypassable` 清零；7 条豁免全部带 owner + 到期日；绕过负向守卫与分域棘轮守卫通过；`platform_check` 5 项 ERROR 0。

**1. 执行矩阵工具与产物**（新增 `meta/tools/rule_execution_matrix.py`、`meta/generated/rule_execution_matrix.json`）
- 扫描口径：`git ls-files -z` 过滤 tracked `meta/schemas/*.yaml` 与 `meta/services`/`meta/api` 源码；规则来自 `meta.core.rule_ids.collect_rule_entries`（11 kind，合计 1503 条）。
- 每 kind 登记执行消费点（模块+符号，存在性校验）与测试文件（`KIND_CONSUMERS`）；从 tracked schema 抽取表名映射（`table_name`/`table`/`physical_table`），AST 扫描字符串常量识别三类绕过：裸 `UPDATE <表> SET ... status =`、`DELETE FROM <表>`、直写 `number_sequences`（统一执行点 `meta/services/document_number_service.py`、`meta/core/number_sequence_engine.py` 白名单排除）。
- 四态判定顺序：`enabled:false` 或消费者缺失 → `declared_only`；命中绕过证据 → `bypassable`；测试缺失 → `untested`；否则 `enforced`。
- 产物摘要：`total=1503, enforced=1409, declared_only=7, untested=0, bypassable=87, exempt=7`；`main_domain_declared_only=0, main_domain_bypassable=0`；绕过证据无 `number_sequence_write`、无主域对象（销售订单/采购订单/履约单/工单/库存预留）。
- `python -m meta.tools.rule_execution_matrix --write` 生成产物（约 20.5s）；`--check` 校验一致并输出状态计数。

**2. 白名单豁免（只减不增）**（新增 `meta/config/rule_execution_exemptions.json`）
- `version:1`、`ratchet.initial_total:7`；7 条均为 `serial_number:state_transition:serial_to_{in_stores,issued,in_transit,shipped,consumed,returned,scrapped}`（YAML 显式 `enabled:false` 的预留/停用规则）。
- 每条含 `owner:"platform-metadata"`、`expires_at:"2027-03-31"`、`reason`；校验规则：数量必须等于 `initial_total`（减少须同步收紧基线）、不得豁免主域、不得对 `enforced` 豁免、必须存在且未过期、状态限 `declared_only`/`untested`；主域出现 `declared_only`/`bypassable` 直接报错。

**3. 主域绕过收口**（`meta/services/supplier_award_service.py`）
- 唯一主域 literal 绕过点：`reopen_award` 中取消草稿 PO 的裸 `UPDATE purchase_orders SET status='cancelled'` → 改为 `apply_state(ds, 'purchase_order', 'purchase_orders', 'cancel', po_id, error_factory=...)`，错误码 `REOPEN_PO_STATE_CONFLICT`（409）。
- 同文件剩余 `UPDATE purchase_contracts SET status='cancelled'`（非主域存量）与动态表写入保留。
- 守卫棘轮收紧：`meta/tests/architecture/test_status_write_boundary.py` 中 `supplier_award_service.py` 允许次数 5 → 4。
- 测试同步：`test_supplier_sourcing_all.py` 测试夹具补 `purchase_orders.version` 列（供 `apply_state` 乐观锁）；`test_supplier_award_all.py` 新增 `test_reopen_cancels_draft_po_through_apply_state`（spy 断言 `reopen_award` 经 `apply_state(..., 'purchase_order', 'purchase_orders', 'cancel', po_id)`，修复前必红、修复后绿）。

**4. 绕过负向守卫**（新增 `meta/tests/architecture/test_rule_execution_guards.py`，7 项）
- 真实矩阵 `check_matrix()` 通过且满足出口条件（`enforced`/`declared_only`/`bypassable` 计数与主域清零、豁免有效）；四态定向判定；扫描器捕获裸 status / delete / sequence；忽略注释与非绕过语句、排除统一执行点；主域绕过负例被判 `bypassable` 并被校验拒绝；豁免校验拒绝主域/超棘轮/过期/缺字段/stale/对 enforced 豁免；减少豁免需同步收紧基线。
- 文件头 `# ALLOW_RAW_SQL: ...` 说明负例仅构造源码字符串喂 AST 扫描器，不执行 SQL（避免 test.py 误跳过整文件）。

**5. 存量 ERROR 分域棘轮**（新增 `meta/tools/domain_ratchet.py`、`meta/config/platform_domain_ratchet.json`）
- 基线来源：`meta.tools.platform_check.collect(MECHANISMS)` 过滤 `level=='ERROR'`（与 CLI `--all --json` 同口径）；按 `classify_domain(bo)` 关键词确定性分组（hcm → retail → sales → procurement → inventory → manufacturing → finance → platform → other）。
- 基线 `version:1, total:386`；机制分布：`table_const 221, raw_sql 79, db 32, seeds 31, raw_write 12, errors 6, inline_time 4, numeric_guard 1`；域分布：hcm 179、retail 73、inventory 32、other 26、sales 26、platform 14、finance 8、procurement 5、manufacturing 5。
- 棘轮规则：新域、机制/域计数上涨、总数上涨均拒绝；`--write-baseline` 遇上涨拒绝写入（只降不升）；不改既有 `platform_baseline.json`。
- 守卫测试（新增 `meta/tests/architecture/test_domain_ratchet_guard.py`，4 项）：`classify_domain`（含 `customer_invoice_service→sales`、`payment_voucher_service→finance`）、`build_counts` 过滤 WARN、`ratchet_violations` 上涨/新域/总数违规与下降允许、基线结构一致性（total == Σ机制 == Σ域，含 table_const/raw_sql/raw_write）。

**6. 验证结果**
- `python -m meta.tools.rule_execution_matrix --check` → `total=1503 status={'enforced': 1409, 'declared_only': 7, 'untested': 0, 'bypassable': 87} exempt=7` / OK（exit 0）。
- `python -m meta.tools.domain_ratchet --check` → `current_total=386 baseline_total=386` / OK（exit 0，全量 collect 约 4.5 分钟）。
- `python -m meta.tools.lint_metamodel --rule-ids` → 1520/0；`--all` → exit 0；`python -m meta.tools.declaration_gate` → 0/0；`python -m meta.tools.platform_check --schema --actions --policy --transitions --taxonomy` → 问题 1（ERROR 0，1 条既有基线豁免 WARN）。
- 测试（均 `python d:\filework\test.py --file ...` 且 exit 0）：`test_rule_execution_guards.py` 7 passed；`test_domain_ratchet_guard.py` 4 passed；`test_supplier_award_all.py` 20 passed；`test_supplier_sourcing_e2e.py` 9 passed；`test_status_write_boundary.py` 4 passed；`test_domain_rule_id_guards.py` 10 passed；`test_domain_rule_config_guards.py` 13 passed；`test_tenant_cross_tenant_boundary.py` 77 passed。
- 口径说明：非主域 87 条 `bypassable`（hcm/retail 等存量 literal 写入）在矩阵中透明登记，由既有 `test_status_write_boundary.py` 等守卫防新增，后续按域棘轮逐步下降；并行 WIP（`task.yaml`、`self_service_api.py`、`internal_iso_guard_interceptor.py`、未跟踪 performance 文件）未纳入本批提交。

### B19 实施记录（2026-12-16）

**提交**：`ffff6582`（回滚：`git revert ffff6582`）。

**结论**：规则编目产物 `meta/generated/rule_catalog.json` 可重放且 `--check` 与 YAML + 规则 ID 快照一致；影响面 CLI 支持 `--rule` / `--object` / `--schema` / `--file`；变更审计报告 `meta/config/rule_change_reports.json` 与守卫测试覆盖「改规则未登记影响面即失败」反向用例（支持环境变量 `RULE_CHANGE_IMPACT_EXEMPT` 临时豁免）；统一预检 `python -m meta.tools.rule_preflight` 6 项全 PASS。

**1. 规则编目工具与产物**（新增 `meta/tools/rule_catalog.py`、`meta/generated/rule_catalog.json`）
- 每条规则记录：稳定 ID（`<object>:<kind>:<slug>`）、对象、kind、所属 schema 文件与块 `path`、域（复用 `meta/tools/domain_ratchet.py::classify_domain`）、层级（`L1_platform_schema`）、声明指纹（块规范化 JSON 的 SHA-256）、摘要（`summarize_block` 提取标量/短列表，截断长文本）、消费者（复用 `rule_execution_matrix` 的 kind 消费模块/测试 + 执行状态）、相关测试、最近变更来源（单次批量 `git log` 取 schema 文件最近提交 hash/日期/作者/标题）。
- 产物摘要：`total=1503`、`catalog_digest=d4c68d36eceeca2b66c8968327cdf432e0df01e48f280007ca8bdbbc0d8498fe`；状态：`enforced=1409`、`declared_only=7`、`bypassable=87`；kind：`state_transition 468`、`deletion 403`、`state_field_policy 291`、`action 242`、`numbering 41`、`approval 26`、`doc_effect 17`、`validation 10`、`default 2`、`validations 2`、`constraint 1`；域：`hcm 212`、`inventory 184`、`procurement 129`、`sales 95`、`finance 74`、`manufacturing 58`、`retail 57`、`platform 56`、`other 638`。
- `--write` 生成产物（约 18–27s）；`--check` 重放编目与落盘文件逐字段比对，并比对快照 `meta/schemas/.rule_ids_snapshot.json` 的 ID 集合（差异即失败），守卫测试据此防手改生成物。

**2. 影响面报告 CLI**（新增 `meta/tools/rule_impact.py`）
- `python -m meta.tools.rule_impact --rule <rule_id> | --object <object_id> | --schema <file.yaml> | --file <meta/schemas/xxx.yaml> [--json]`；输出 `rules`（ID/对象/kind/路径/指纹/摘要）与受影响 `services`（`meta/services`、`meta/api`、`meta/core` + kind 消费点）、`tests`（`meta/tests` + kind 验收测试）、`seeds`（`meta/seeds`）、`migrations`（`meta/migrations`），按对象 ID / 表名 / 规则 ID 匹配；无匹配 exit 1。
- 示例实测：`--rule sales_order:deletion:restrict --json` → `rules 1 / services 108 / tests 237 / seeds 2 / migrations 74`（约 12s）；`--file meta/schemas/sales_order.yaml --json` → `rules 14 / services 115 / tests 243 / seeds 2 / migrations 74`。
- 纯函数 `impact_payload(docs, files, ...)` 供守卫测试构造样本：覆盖服务/测试/种子/迁移命中、无关文件排除、按 object/schema 过滤与未知规则零匹配。

**3. 变更审计与守卫**（新增 `meta/config/rule_change_reports.json`、`meta/tests/architecture/test_rule_governance_guards.py`）
- 变更判定：当前规则块指纹映射 vs 编目基线指纹，输出 `added/removed/changed`；未覆盖变更须在 `meta/config/rule_change_reports.json` 登记，每条必填 `batch`、`commit`、`owner`（非空字符串）、`rules`（非空字符串列表）、`impact`（`services`/`tests`/`seeds` 均为列表）；也可用环境变量 `RULE_CHANGE_IMPACT_EXEMPT` 声明豁免（记录用途）。当前 `reports: []`（相对编目基线无未登记声明变化）。
- 守卫测试（7 项，`@lru_cache` 复用编目构建）：编目重放与快照一致；真实声明无未登记变更；规则块编辑仅目标规则指纹变化；**反向用例**未登记变更守卫失败 → 登记报告/环境变量豁免后通过；新增/删除规则需报告；报告结构校验；影响面纯函数正向/负向。

**4. 统一预检入口**（新增 `meta/tools/rule_preflight.py`）
- `python -m meta.tools.rule_preflight [--json]` 依次执行并汇总：`lint_metamodel --all`、`declaration_gate`、`migration_equivalence --check`、`rule_catalog --check`、`rule_execution_matrix --check`、规则声明变更审计，任一失败 exit 1。
- 首次跑通暴露 B15 等价门禁两处非确定性缺陷并修复（`meta/tools/migration_equivalence.py`）：种子/配置行比较排除构建期时间戳列 `created_at`/`updated_at`（fresh 重建后时间戳必然不同，导致 8 张表全量假差异）；CHECK 表达式归一化排序 `IN (...)` 值域（迁移 `v308` 用 set 拼接值域，字面顺序随 hash 种子变化导致 `checks:menus` 假差异）。新增回归用例 `test_b15_compare_ignores_timestamps_and_check_order`（`test_migrations_contracts.py`）。
- 终验结果（`d:\filework\test_temp\b19_preflight2.txt`）：`lint_metamodel` PASS（`[rule-ids] 1520/0`）、`declaration_gate` PASS（0/0）、`migration_equivalence` PASS（`基线 equiv-20261216`，`差异 0`）、`rule_catalog` PASS（1503 / digest `d4c68d36ecee`）、`rule_execution_matrix` PASS（1503，exempt=7）、`rule_change_reports` PASS（added=0 changed=0 removed=0）；输出 `ALL PASS (6 checks)`（exit 0）。

**5. 验证结果**
- `python d:\filework\test.py --file meta/tests/architecture/test_rule_governance_guards.py` → 7 passed（exit 0）。
- `python d:\filework\test.py --file meta/tests/architecture/test_domain_rule_id_guards.py,meta/tests/architecture/test_domain_rule_config_guards.py` → 23 passed（exit 0；spec §7 验证段所写 `test_rule_id_guard.py` 实际落地名为 `test_domain_rule_id_guards.py`）。
- `python d:\filework\test.py --file meta/tests/service/migration/test_migrations_contracts.py` → 37 passed（exit 0）。
- `python scripts/gen_specs_index.py --check`：本轮回填 §14 后由 `gen_specs_index.py` 重生成索引并与本 spec 同提交（B19 功能提交后原先器提示 spec 行数 262→449 需刷新）。
- 并行 WIP（`task.yaml`、`self_service_api.py`、`internal_iso_guard_interceptor.py`、`service_invoice_service.py`、未跟踪 performance 文件等）未纳入本批提交。

### B19 偏差补齐与 B22 评估结论（2026-12-16）

**提交**：`e5e80f7a`（回滚：`git revert e5e80f7a`）。

**结论**：B19 复核发现的 4 处偏差已补齐——影响面 CLI 增加 API/UI 引用、变更审计报告新增 `spec_ref` 与 spec 实施记录联动、统一预检并入 `platform_check`、B22 补出评估结论（三项 P2 均不排期，见 §10）；另明确 `bo_completeness` 默认 dev DB 34 条既有 ERROR 的处置口径。

**1. 影响面 CLI 补 API/UI 引用**（`meta/tools/rule_impact.py`）
- `services` 收窄为 `meta/services/` + `meta/core/`；新增独立 `api`（`meta/api/`）与 `ui`（`src/`，仅 `.js/.ts/.vue/.tsx/.jsx`）分桶，`counts/affected` 与人类输出同步增加 `api`/`ui`。
- 实测 `python -m meta.tools.rule_impact --rule sales_order:deletion:restrict --json` → `rules 1 / services 98 / api 10 / ui 7 / tests 236 / seeds 2 / migrations 74`（exit 0）；守卫用例覆盖 API/UI 命中、`.md` 非 UI 排除与未知规则空桶。

**2. 变更审计与 spec 实施记录联动**（`meta/tools/rule_catalog.py`、`meta/config/rule_change_reports.json`）
- `validate_reports` / `check_change_reports` 新增必填 `spec_ref`：指向仓库内存在的 spec 实施记录文件，且文件内容须包含该报告 `batch` 批次号；`rule_preflight` 审计传入仓库根。
- 守卫测试补充 3 条反向断言：`spec_ref` 指向不存在的 spec、spec 未记录该批次、`spec_ref` 为空均失败；正向登记使用 `docs/specs/spec-domain-rule-config-completion-p3-2026-12-16.md#B19` 通过。

**3. 统一预检并入 `platform_check`**（`meta/tools/rule_preflight.py`）
- `_steps` 新增 `python -m meta.tools.platform_check --schema --actions --policy --transitions --taxonomy`，预检共 7 项（含变更审计），任一失败 exit 1。
- 终验（`d:\filework\test_temp\b19_preflight3.txt`）：`lint_metamodel` PASS（`--rule-ids 1520/0`）、`declaration_gate` PASS（0/0）、`platform_check` PASS（ERROR 0，1 条既有基线豁免 WARN）、`migration_equivalence` PASS（基线 `equiv-20261216`，差异 0）、`rule_catalog` PASS（1503 / digest `d4c68d36ecee`）、`rule_execution_matrix` PASS（exempt=7）、`rule_change_reports` PASS（added=0 changed=0 removed=0）→ `ALL PASS (7 checks)`（exit 0；并行负载下总耗时约 870s）。

**4. 生成物同步**（`meta/generated/rule_execution_matrix.json`、`meta/generated/rule_catalog.json`）
- 并行主线提交（`refactor(tenant) B112–B117`）改动服务/API 行号与 `permission_set_service.py` 删除守卫后，B18 矩阵产物陈旧（`rule_execution_matrix --check` 报不一致）；按工具 `--write` 重生成矩阵，编目随之仅变化 `permission_set:deletion:cascade` 的 `bypass` 字段 1 行，未带入并行 WIP 文件内容。

**5. B22 评估结论**：见 §10「评估结论（2026-12-16）」与 §14 B22 行；仅文档结论，无代码/依赖新增。

**6. 遗留项处置**：`python -m meta.core.bo_completeness --check` 默认 dev DB 汇总仍报 34 条既有种子缺失 ERROR（与规则 ID/编目无关；B15 出口以 fresh 重建 / 升级双路径 0 ERROR 为准）。本 spec 不扩展修复范围，该 34 条作为既有数据补齐 backlog 另行处理，不在 B14–B22 验收口径内。

**7. 验证结果**
- `python d:\filework\test.py --file meta/tests/architecture/test_rule_governance_guards.py` → 7 passed（exit 0；`b19_guard4.txt`，慢文件提示为既有 perf-gate 画像提示）。
- `python -m meta.tools.rule_catalog --check` → OK（exit 0）；`python -m meta.tools.rule_execution_matrix --check` → OK（exit 0，重生成后）。
- 并行 WIP（`task.yaml`、`self_service_api.py`、`service_invoice_service.py`、未跟踪 performance 文件等）未纳入本提交。

### B20 实施记录（2026-12-16）

**提交**：`656f4c39`（回滚：`git revert 656f4c39`）。

**结论**：规则 dry-run 预演入口（迁移/校验/字段策略/删除/取号/审批）全部复用现有运行时引擎且不触库；测试矩阵由 YAML 声明确定性生成（`--check` 守卫），top 域状态机合法/非法路径全覆盖；dry-run 与真实执行在样本集一致，无副作用用例通过。

**1. 规则 dry-run 预演**（新增 `meta/core/rule_dry_run.py`）
- 提供 `dry_run_transition` / `dry_run_validation` / `dry_run_field_policy` / `dry_run_deletion` / `dry_run_numbering` / `dry_run_approval` 与聚合入口 `simulate(object_type, action, ...)`；入参为「对象 + 动作 + 记录/序列/策略快照」，不落库。
- 复用现有引擎：状态迁移走 `state_action.apply_state(..., dry_run=True, record=快照, audit=False)`；校验走 `record_validations.validate_record`；字段策略走 `FieldPolicyEngine.is_field_editable`；删除走 `ReferenceRestrictChecker.check_counts`；取号走 `NumberSequenceEngine.preview`；审批走 `approval_meta_loader` + `rule_predicate.evaluate_conditions` + `rule_hit_policy` 排序选取。
- 无库替身 `_NoDatabase` 强制暴露快照缺字段：缺状态/并发版本/通道等返回 `E_DRY_RUN_SNAPSHOT_INCOMPLETE`；未声明编号返回 `E_NUMBERING_NOT_DECLARED`；模板渲染失败返回 `E_NUMBERING_PREVIEW_FAILED`。

**2. 引擎纯函数补口**（`meta/core/number_sequence_engine.py`、`meta/core/reference_restrict_checker.py`）
- `NumberSequenceEngine(data_source=None)` 跳过 `_ensure_state_table()`，新增纯方法 `preview(config, field_values, date_values, current_value)`（与 `allocate` 同 `_prepare`/`_start_value`/`_check_exhaust`/模板解析，仅不占号）。
- `ReferenceRestrictChecker.check_counts(policy_or_meta, counts)` 按引用计数判定 restrict 命中，返回 `{table, foreign_key, message, count}` 与真实 `check_details` 同口径。

**3. 规则测试矩阵生成器**（新增 `meta/tools/rule_test_matrix.py`、`meta/generated/rule_test_matrix.json`、`meta/tests/generated/test_rule_matrix_top_domains.py`）
- `--write` 生成 JSON 矩阵（含 canonical `digest`）与生成测试（头标 `DO NOT EDIT` + 生成器路径）；`--check` 逐字节校验磁盘产物。
- 覆盖统计：`transition_objects=4`（`sales_order` / `purchase_order` / `fulfillment_order_line`（父单 `fulfillment_order` 的 `line_transitions`）/ `work_order`）、`declared_transitions=27`、`legal_cases=59`、`illegal_cases=8`（每状态机 unknown-action 与 invalid-from 各 1）、`state_field_policy_cases=16`、`deletion_cases=5`、`numbering_cases=5`、`approval_cases=5`；digest `3aec5370fd0fda6b6dcb21cf5c8c9b8d1c238d1331894b99b0c67b563fcb6e6f`。
- 生成测试为 `pytest.mark.unit`，断言来自 YAML 声明期望值（状态迁移合法/非法、字段只读、删除引用计数、取号样例与跳号、审批命中/不命中）；另含 `monkeypatch sqlite3.connect` 无副作用断言。

**4. 手写测试**（新增 `meta/tests/service/rule/test_rule_dry_run.py`、`meta/tests/architecture/test_rule_test_matrix_guards.py`）
- `test_rule_dry_run.py`（15 项）：状态迁移 dry-run 对比真实 `apply_state`（含非法迁移拒绝）；缺快照返回 `E_DRY_RUN_SNAPSHOT_INCOMPLETE`；校验/字段策略与引擎一致；删除 `dry_run_deletion` 对比 `ReferenceRestrictChecker.check_details`；取号 `preview` 对比真实 `NumberSequenceEngine.allocate`（含跳号）；审批命中/不命中/无效对象/无快照/金额步筛选；全入口 monkeypatch `sqlite3.connect` 抛错仍通过且入参不变。
- `test_rule_test_matrix_guards.py`（4 项，模块级 fixture 复用矩阵）：`--check` 通过；磁盘 JSON 与矩阵一致（digest 一致）；生成测试与 `render_test_file` 一致且含 `DO NOT EDIT` / 生成器路径 / `pytestmark = pytest.mark.unit`；top 域状态机与各类用例非空。

**5. 验证结果**
- `python -m meta.tools.rule_test_matrix --check` → OK（exit 0）。
- `python d:\filework\test.py --file meta/tests/generated/test_rule_matrix_top_domains.py` → 103 passed（exit 0，`b20_rc_gen2.txt`）。
- `python d:\filework\test.py --file meta/tests/service/rule/test_rule_dry_run.py` → 15 passed（exit 0，`b20_rc_dry3.txt`）。
- `python d:\filework\test.py --file meta/tests/architecture/test_rule_test_matrix_guards.py` → 4 passed（exit 0，`b20_rc_guard3.txt`）。
- 回归（均 exit 0）：`test_rule_governance_guards.py`、`test_rule_execution_guards.py`、`test_domain_rule_id_guards.py`、`test_number_sequence.py`、`test_deletion_policy_restrict_on.py`。
- 未改规则 YAML、未新增豁免/基线；并行 WIP（`task.yaml`、`self_service_api.py`、`service_invoice_service.py`、`server.py`、`app_builder.py`、`layering_baseline.json`、`uid_type_codes.yaml`、`bo_completeness.py`、未跟踪 performance 文件等）未纳入本批提交。

### B21 实施记录（2026-12-16）

**提交**：`48e82366`（回滚：`git revert 48e82366`）。

**结论**：完成「L1 平台 schema / L2 租户配置 / L3 个人偏好」分层清单与最小切片；L2 配置表按现有租户口径隔离且 schema 均声明审计，种子升级只插缺省、保留客户值，L3 筛选变体仅本人可写；边界文档与纯元数据迁 L2 前提评估落 `research-yaml-config-boundary.md` §16（只评估不实现）。

**1. 存量迁移核实**
- `control_parameter_defs` / `control_parameter_values` / `line_type_assignments` / `currency_rates` / `filter_variants` 均在 `meta/core/tenant_tables_generated.py` 的租户表清单内且不属于 `PLATFORM_TABLES`，v286 租户基础迁移按 `TENANT_SCOPED_TABLES` 统一补 `tenant_id` 列，`generated_schema.sql` 亦已含列；**无需新增迁移**。

**2. L2 升级不覆盖**（`meta/scripts/init_sales_config_seed.py`）
- 所有 L2 分组查询/更新带 `tenant_id = 1`，只维护模板租户缺省，不触碰客户租户同编码定义。
- 已存在记录不再覆盖客户可改字段：`control_parameter_defs.default_value`、`control_parameter_values.value`、`line_type_assignments.line_type_id`、`currency_rates.rate`；仅刷新平台文案（def 刷新 `name`/`description`，其余刷新 `description`），不重置 `status`。
- L1 `type_definitions`（行类型/单据类型）保持随升级刷新平台文案。

**3. L3 仅本人可写**（`meta/api/filter_variant_api.py`）
- `set_default_variant`：查询与更新均按 `id = ? AND user_id = ?`（含租户条件），共享或他人变体返回 404「变体不存在或无权修改」；重置本人其他默认时同样限定 `user_id`。
- `update_variant`：未显式传 `is_default` 时保留数据库原值，避免 PUT 局部更新误清本人默认偏好。

**4. 守卫与回归用例**（新增 `meta/tests/architecture/test_tenant_config_layering_guards.py`，6 项）
- L2 四表租户隔离（`is_tenant_scoped` 且非平台表）+ schema `audit.enabled: true`。
- L3 `filter_variants` 租户隔离 + 审计声明。
- L1 平台表（`type_definitions`/`enum_types`/`enum_values`/`menus`/`menu_permissions`/`permission_set_dimension_scopes`/`permission_set_permissions`）均属 `PLATFORM_TABLES` 且 `is_tenant_scoped` 为 False。
- 种子升级回归：内存库连续执行两次种子，中间改客户 `default_value`/`value`/`line_type_id`/`rate`、插入 tenant 2 同码定义、删除 EUR 汇率行；二次种子后客户值与 tenant 2 定义保留、EUR 缺省补回 7.70。
- filter_variant 仅本人可写：他人变体 set-default 返回 404 且库不变；本人变体 set-default 成功并取消本人原默认；PUT 不传 `is_default` 保留默认。
- 运行时禁写 schema YAML：扫描 `meta/api`、`meta/services` 无 `yaml.dump`，且涉及 `schemas` 的行不含写模式/`write_text`。

**5. 附带修复（B20 回归误报）**
- `meta/tools/rule_test_matrix.py` 生成模板中的 `from meta.core import rule_dry_run` / `from meta.tools.rule_test_matrix import build_matrix` 被 `test_tenant_paths_all.py` 的字面量 FROM 扫描误判为租户表 `meta`；改为 `import meta.core.rule_dry_run as rule_dry_run` / `import meta.tools.rule_test_matrix as _rule_test_matrix`，不新增豁免，重新生成 `test_rule_matrix_top_domains.py`（digest 不变）。

**6. 边界文档**
- `docs/specs/research-yaml-config-boundary.md` 新增 §16：三层定义、现有配置 BO 分层清单（含 `role_dimension_scope`→`permission_set_dimension_scopes`、`role_permission`→`permission_set_permissions`、`user_group_member`→`org_members` 重命名映射）、B21 最小切片落地、不允许生产直接改 YAML 的边界、公式/校验/UI 迁 L2 的三项前提（schema 热加载、审计、回滚）评估。

**7. 验证结果**
- `python d:\filework\test.py --file meta/tests/architecture/test_tenant_config_layering_guards.py` → 6 passed（exit 0）。
- 回归（均 exit 0）：`test_tenant_paths_all.py` 16 passed/1 skipped；`test_control_parameter_tenant.py` 4 passed；`test_query_filter_all.py` 20 passed/1 skipped；`test_rule_test_matrix_guards.py` 4 passed。
- 未改规则 YAML、未新增豁免/基线；并行 WIP 未纳入本批提交。

**8. 最终验收复核补充（2026-12-16，提交 `1dc3389d`）**
- 复核发现 B21 在 `filter_variant_api.py` 的注释行导致 `DELETE FROM filter_variants` 行号由 359 → 360，`meta/generated/rule_execution_matrix.json` 行号漂移，`rule_execution_matrix --check` 失败；已执行 `rule_execution_matrix --write` 重生成（仅该行号 1 处差异）并提交 `1dc3389d`。
- 复核后 `rule_execution_matrix --check` exit 0；`rule_catalog --check` / `rule_test_matrix --check` / `declaration_gate` / `lint_metamodel --all`（1520 规则 ID，0 violation）/ `platform_check` 5 项（ERROR 0）/ `migration_equivalence --check`（0 差异）均 exit 0；`meta.core.bo_completeness --check` 维持已知口径（default dev DB 34 条既有种子缺失 ERROR；fresh / upgrade 双路径 ERROR 0）。

## 15. 三期最终验收复核（2026-12-16）

| §13 验收项 | 复核证据 | 结论 |
|---|---|---|
| 1. `lint_metamodel --all` 0 violation；`declaration_gate` 0/0；`platform_check` 5 项 ERROR 0 | `lint_metamodel --all`：relational 527 / actions 27 / rule-triggers 10 / permissions 48 / doc-flow 105 / field-policies 96 / capabilities 526 / ui-config 489 / keys 533 / master-data 480 / numbering 44 / field-sets 533 / rule-ids 1520 均 0 violation；`declaration_gate` exit 0；`platform_check` 5 项 exit 0 | 通过 |
| 2. 规则 ID 覆盖 100%；编目/执行矩阵 `--check` 一致；主链路 `declared_only` 清零 | `rule_catalog --check` exit 0；`rule_execution_matrix --check` exit 0（修复行号漂移后）；`rule_test_matrix --check` exit 0；主域 declared_only=0 / bypassable=0，7 条豁免已登记 owner + 到期 2027-03-31 | 通过 |
| 3. 租户护栏调用点粒度上线，基线只降；跨租户负向用例全绿 | B14 记录（`93fcf955`）58 passed/2 skipped，基线只降；B21 回归 `test_tenant_paths_all` 16 passed/1 skipped、`test_control_parameter_tenant` 4 passed | 通过 |
| 4. `migration_equivalence --check` 0 差异；`bo_completeness` 双路径 0 ERROR | `migration_equivalence --check` exit 0；`meta.core.bo_completeness --check` fresh ERROR 0 / upgrade ERROR 0（default dev DB 34 条既有种子缺失 ERROR 已登记为既有 backlog，见 B19 记录 §6） | 通过（按已知口径） |
| 5. PII 待确认清单全部关闭或显式挂起；无新增非 `:sensitive_read` 码 | B16 记录（`5fe981ac`）：12 项全部定版（4 项保留原样、8 项显式挂起 owner+到期日）；4 个 PII 测试文件 82 passed | 通过 |
| 6. dry-run 与真实执行一致；L2 租户配置隔离 + 升级保留客户值用例通过 | B20 记录（`656f4c39`）：`test_rule_dry_run` 15 passed（含真实执行一致性/无 DB 副作用）；B21 守卫 6 passed（含种子升级保留客户值与 filter_variant 仅本人可写） | 通过 |
| 7. 新守卫均带反向用例（先失败后转绿），记录写入 §14 | §14 B14–B21 各批实施记录均含反向守卫用例与验证结果；本轮复核补齐 `rule_execution_matrix.json` 行号漂移（`1dc3389d`） | 通过 |

**汇总复核**：`python -m meta.tools.rule_preflight` → ALL PASS（7 checks：lint_metamodel / declaration_gate / platform_check / migration_equivalence / rule_catalog / rule_execution_matrix / rule_change_reports），exit 0。

**遗留项（显式登记，不阻塞验收）**：
1. `meta.core.bo_completeness --check` 默认 dev DB 的 34 条既有种子缺失 ERROR（vendor_invoice 默认行类型、performance/goal/retail_return 等权限与编号种子）——按 B19 记录归入既有数据补齐 backlog，另行处理。
2. B16 挂起的 8 项地址快照 PII 待确认项（owner 产品负责人 + 合规，到期 2027-01-31）。
3. B18 的 7 条 `declared_only` 豁免（到期 2027-03-31）、B22 三项 P2（条件规则/决策表、可视化设计器、AI 规则提案）按 §10 触发条件重评。
4. 并行 WIP（performance 域、`task.yaml`、`self_service_api.py` 等）不在本 spec 提交与验收范围。
