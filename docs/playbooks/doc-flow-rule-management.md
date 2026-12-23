---
owner: platform
last_verified: 2026-12-22
source_of_truth:
  - docs/specs/spec-doc-flow-metadata-platform-2026-12-22.md
  - meta/config/trigger_gates.yaml
  - docs/agent/TOOLS.md
---

# DocFlow 规则管理与策略变更 Playbook

> 适用：单据流规则发布/回滚/覆盖、类型映射、选单过滤/排序、合并聚合、表单服务、基线 diff/XML、试点域、S8 触发门禁、S9-1 只读指标/预检与 S9-5 通用推拉生单/调整入口。
> 真源：规则 schema `meta/schemas/doc_flow_rule.yaml`；平台基线声明 `meta/config/doc_flow_rules/*.yaml`；生命周期管理 `meta/services/doc_flow_rule_admin_service.py`；工作台 `src/components/business/DocFlow/DocFlowRuleWorkbench.vue`。

## 1. 操作顺序

1. 环境体检：`python scripts/service_manager.py doctor`（端口以 `scripts/ports.json` 为准）。
2. 只读校验与试算：
   - 发布前校验：工作台点击「校验」或 `POST /api/v2/doc-flow/rules/validate`；关注 `fix_hint` 与 `issues`。
   - 试算：`POST /api/v2/doc-flow/rules/simulate`（支持 `mode=push|select|append`、`sort_by`、`form_services`、`aggregation_previews`；零写入）。
   - 选单查询：`POST /api/v2/doc-flow/sources/query`（push/select/append + 类型筛选 + 排序；追加模式不重复耗池）。
3. 草稿/发布/回滚：
   - 草稿与版本：`POST/PUT /api/v2/doc-flow/rules`；发布 `POST .../publish`（`expected_version` 冲突返回 409）；停用 `POST .../deprecate`；回滚 `POST .../rollback`。
   - 复制草稿：`POST /api/v2/doc-flow/rules/<id>/copy`（可指定 `source_version_no` / `new_rule_id`）。
   - 版本对比：`GET /api/v2/doc-flow/rules/<id>/diff?from=&to=`；XML 只读视图：`GET /api/v2/doc-flow/rules/<id>/xml?version=`。
   - 租户覆盖发布时记录平台基线 `base_version/base_hash`；平台基线更新后列表/详情标记 `stale` 与原因，不自动覆盖租户覆盖。
4. 规则种子（平台基线声明目录）：
   - `python -m meta.tools.doc_flow_rule_seed --check --json`
   - `python -m meta.tools.doc_flow_rule_seed --apply --json`（默认不覆盖已有规则；`--sync` 需显式审批审计）。
5. 码表：`GET/PUT/DELETE /api/v2/doc-flow/lookups/<code>`（租户按 source_value 覆盖/屏蔽，回落平台基线）。
6. 试点域：`delivery → freight_order` 规则 `delivery_to_freight_order_line` 由 flag `DOC_FLOW_PILOT_FREIGHT_FROM_DELIVERY` 控制，默认关闭；回退只需关闭 flag。
7. S9-1 只读指标与预检（零写入，不建单/不写边）：
   - 累计指标：`POST /api/v2/doc-flow/metrics/query`（`metric=consumed|red|reversed|counter|returned|reversible|returnable`；单 `subject` 或批量 `subjects`；返回 `base_qty/used/remaining/breakdowns/excluded/warnings`；指标声明真源 `meta/config/doc_flow_metrics.yaml`）。
   - 逆向预检：`POST /api/v2/doc-flow/reversal/preview`（`tier=A|B|C`、`quantity`、`original_edge_id` 或唯一 `subject`；返回可冲量、拟写边、池前后、下游阻断；默认阻断不隐式级联）。
   - 退货可退量预检：`POST /api/v2/doc-flow/returnable/preview`；缺 `biz_ref_type/biz_ref_id` 结构化原单引用时 fail-closed 返回 `basis_unresolved`（不静默按 0 处理）。
   - 租户由上下文注入/显式 `tenant_id` 必须一致，跨租户 `DOC_FLOW_FORBIDDEN`；S9-2 写入路径在单一事实结构化身份迁移评审前保持阻断（见规格 §10）。
8. S9-5 通用推拉生单 / 编辑调整工作台（开关 `docFlowWorkbench`，默认开启；`?ff_docFlowWorkbench=0` 可回退旧首规则面板）：
   - 列表页：按入口（push/pull）调 `GET /api/v2/doc-flow/rules/effective` 取规则 DTO（`rule_permissions/blocked_reason/target_fields/target_modes`），禁止前端按规则字段自判权限或取首条规则。
   - 详情页：已保存单据可“追加/拉上游”（append 仅新增目标行字段，目标头只读；未保存/编辑态禁用并说明原因）；历史只读视图禁用写入口；候选由服务端按 append 条件/类型/未结量/已挂本单/目标头上下文（`split_key`）过滤，写路径事务内同源复验（不满足 `DOC_FLOW_SELECTION_INVALID` 或 `DOC_FLOW_HEAD_CONTEXT_MISMATCH` 整单零写入）。
   - 工作台五步：规则 → 源行（服务端 `POST /sources/query` 分页/过滤）→ 目标/数量（`DocFlowTargetEditor` 按 DTO 渲染；`DocFlowQtyPlan` 双列本次/未结、组卡片/组头批量填充/`group_overrides`/排除组/零数量/部分派生显式确认，分组、合计与合并目标字段（`target_fields`）只读来自 `POST /rules/simulate`）→ 预览/提交（预览与提交同构 payload；issues 阻断；失败按 `group_key+row+field` 定位并保留状态重试；并发冲突重新预览）→ 结果（按组展示单号/行/edge/追溯）。
   - 调整/逆向/退货面板（S9/T4 后）：详情页“调整/逆向退货”入口展开 `DocFlowAdjustPanel`，先只读 `GET /edges?expand=true`（头→行关联边）、`GET /trace`（trace v2）、`POST /metrics/query`、`POST /reversal/preview`、`POST /returnable/preview`；写能力由上层 `docFlowWriteEnabled` 能力位/权限透传（默认只读，历史只读视图强制只读），开启后仅 `edge_kind=red_ink|counter` 调整规则可提交 `POST /adjust/apply`（档位 `cancel` 走追加/冲销入口）；legacy 边只读并说明原因；成功后刷新边/追溯/指标。写入口能力由 `GET /api/v2/doc-flow/capabilities?bo&id` 统一判定（当前用户 + effective rules + 源单读/目标头行创建权限），`DetailPage` 已接线透传；历史只读视图强制禁用。TracePanel `facts_truncated` 支持“查看全部（最多 200 条）”。
   - **禁止直改边**：任何入口不得 `UPDATE/DELETE doc_flow_edges`、不得原地改 `status='reversed'`、不得用 `+=/-=` 增量维护目标行/分配量，也不得让前端或规则脚本直写逆向边；数量/来源修正只能经既有 normal 派生或后续 S9-2 append helper 追加补偿边（`reverses_edge_id`/`biz_ref_*`）。`group_key` 仅为当次 simulate 投影定位键，不落库。

## 2. 策略字段速查（发布校验 + 运行期消费）

| 字段 | 说明 | 关键约束 |
|---|---|---|
| `source_doc_type/target_doc_type/source_line_type/target_line_type` | 文档/行类型映射 | 值必须为字符串；BO 有物理类型字段时过滤/设目标默认，不匹配 `DOC_FLOW_RULE_INVALID`；无物理字段兼容旧 `type_definitions` 语义 |
| `selection_conditions` | `{select, append}` 安全表达式 | 非法表达式 `DOC_FLOW_EXPRESSION_INVALID`；未知字段 `DOC_FLOW_EXPRESSION_FIELD_UNKNOWN` |
| `sort_by` | `[{field, direction}]` | 字段须在源 BO；方向仅 `asc/desc`；批量分组前稳定排序 |
| `aggregation` | `{目标字段: {op, source_field, separator}}` | 必须声明 `split_key`；op 支持 sum/avg/count/min/max/join；join 必填 separator；数量守恒失败 `DOC_FLOW_QTY_CONSERVATION_VIOLATION` 整单回滚 |
| `form_services` | 有序内置服务列表 | 仅平台内置 `set_value/set_expr/round_decimal`；未知服务/坏参数拒绝；租户禁止脚本 |
| `check_hook/map_hook/create_hook` | 注册代码 hook ID | 未注册/禁用/错 kind fail-closed `DOC_FLOW_HOOK_UNAVAILABLE` |
| `merge_key/merge_strategy` | 已弃用 | 非默认值发布拒绝并给 `fix_hint` 指向 `split_key + aggregation` |
| `base_version/base_hash` | 租户覆盖基线 | 发布时自动记录平台基线；仅展示 stale，不自动覆盖 |

## 3. S8 评估门禁（仅登记，不自动实现）

- `python -m meta.tools.trigger_gates --json` 查看 `TG-L25-S8-01..04`（尾差/UoM translator/组织作用域/全链路可视化）。
- 评估备忘：`docs/specs/research-doc-flow-s8-evaluation-2026-12-22.md`。
- 条件满足也不自动落码，必须由人类立项确认后另立 spec。

## 4. 验证与证据

- 单元/契约：`python d:\filework\test.py --file meta/tests/service/doc_flow/test_doc_flow_strategies.py`（同理 `test_doc_flow_rule_admin_service.py`、`test_doc_flow_api.py`、`test_doc_flow_form_services.py`、`test_doc_flow_runtime_hooks.py`、`test_doc_flow_rule_metadata_guard.py`、`test_doc_conversion_contract.py`、`test_doc_flow_metrics.py`、`meta/tests/api/test_doc_flow_metrics_api.py`）。
- 字段守卫：`test_doc_flow_rule_metadata_guard.py` 保证 YAML/store/DDL/消费者闭环。
- 元数据/迁移门禁：`python -m meta.tools.metadata_gate --steps schema_lint,sync_schema_sqlite,sync_schema_pg,migration_policy,migration_lint,rule_model_audit`。
- 前端工作台（依赖 `node_modules`）：`npx vitest run src/components/business/DocFlow/__tests__/DocFlowRuleWorkbench.spec.js`。
- S9-5 工作台/调整只读前端（依赖 `node_modules`）：`npx vitest run src/components/business/DocFlow/derive/__tests__/docFlowDeriveWorkbench.spec.js src/components/business/DocFlow/derive/__tests__/docFlowEntryIntegration.spec.js src/components/business/DocFlow/derive/__tests__/docFlowDeriveU3.spec.js src/components/business/DocFlow/__tests__/DocFlowAdjustPanel.spec.js`。
- 知识入口门禁：`python scripts/check_agent_knowledge.py --strict`。

## 5. S9-2/S9-3 逆向/红字与退货正向操作（2026-12-23 收口）

### 5.1 规则声明（additive，D7）

- `edge_kind`：`normal`（正向派生，含退货正向）/ `red_ink`（红字调整）/ `counter`（部分冲销调整，需登记例外）；既有 `direction` 仍为 `push/pull`，`flow_direction` 仅由 `edge_kind` 派生只读展示，不落库。
- `reversal_anchor`：`explicit`（payload 提供 `original_edge_id`）/ `auto`（同源行+池唯一匹配 active 原边，多原边必须显式，禁止静默分摊）。
- `idem_key_fields`：规则声明的结构化幂等键字段列表。
- `origin_ref_fields` + `return_base_field`：仅 `edge_kind=normal` 退货正向规则可声明；`origin_ref_fields={doc_type, doc_id, line_id}` 映射源单上的原单引用字段，`return_base_field` 指向原单行可退基准数量字段。
- 发布校验 V-RR-01..09（`doc_flow_rule_validation.py`）：非法 `edge_kind`/`reversal_anchor`、`normal` 带逆向锚、目标 BO 未声明 `doc_effect.reversal`、红字目标缺红字/贷项语义、退货字段不在 BO 元数据/非数量类型、未知幂等字段、同 source/target/pool 冲突规则、边表缺结构化身份列或字段元数据闭环不完整均拒绝并返回 `fix_hint`。

### 5.2 写入路径

- **调增 / 退货正向**：`POST /api/v2/doc-flow/derive`（不改既有 normal 行为）。退货规则带 `origin_ref_fields` 时：缺原单引用 → `DOC_FLOW_RETURN_ORIGIN_REQUIRED`；基准不可解析/原单行不存在 → `DOC_FLOW_RETURN_SOURCE_INVALID`；严格消费 metrics `returnable`（原单基准 − 已退），超退 → `DOC_FLOW_RETURN_QTY_EXCEEDED` 且整单回滚；退货边写 `edge_kind=normal`、`biz_ref_type=doc_line`、`biz_ref_id=<原单BO>:<原单ID>[:<行>]`，不写原正向池/逆边。
- **红字 / 部分冲销**：`POST /api/v2/doc-flow/adjust/apply`（`rule_id` + `original_edge_id` 或 `sources` + `quantity` + `target.mode=create|append`；可选 `tier/edge_kind` 必须与规则一致）。目标单与结构化事实同事务；未知动作/规则不匹配/档位与 edge_kind 不一致 `DOC_FLOW_ADJUST_ACTION_INVALID`；`force=true` 必填 `reason`（否则 `DOC_FLOW_ADJUST_REASON_REQUIRED`）；下游 active 边默认阻断 `DOC_FLOW_REVERSAL_DOWNSTREAM_BLOCKED`；超可冲量 `DOC_FLOW_REVERSAL_OVER_QTY`；重放幂等 `writes=0`；`original_edge_id` 仅当前租户可见（跨租户按锚不存在 fail-closed）。
- **批量入口拒绝逆向规则**：`/derive` / `derive_batch` 对 `edge_kind=red_ink|counter` fail-closed 返回 `DOC_FLOW_REVERSAL_BATCH_UNSUPPORTED`，必须按原边逐条走 `/adjust/apply`（防绕过结构化追加原语写 normal 边）。
- **统一追加原语**（`doc_flow_reversal.py`）：`append_reversal/append_counter/append_red_ink`；原边保持 `active`、不级联改红字子边、`derive_key` 为空、结构化 `rule_id=<base>#<biz_ref_type>:<biz_ref_id>`；legacy `reverse_edge/red_ink_edge/counter_edge` 仅作兼容只读/迁移期适配。
- **审计**：`audit_logs`（`object_type=doc_flow_edge`，`action=doc_flow.adjust_apply|doc_flow.derive`）details 记录 `rule_id/action/edge_kind/original_edge_id/new_edge_id/target_id/biz_ref_type/biz_ref_id/quantity/pool/downstream_blockers/forced/reason/idempotent/trace_id/actor`；审计失败只记 warning 不反向回滚已提交业务。
- **禁止**：任何入口不得 `UPDATE/DELETE doc_flow_edges`、不得原地改 `status='reversed'`、不得新增 `derive_key` 前缀身份。

### 5.3 指标声明与性能

- `GET /api/v2/doc-flow/metrics/snapshot` 返回指标声明只读规范化快照 + `base_hash`（仅平台基线、不开放租户覆盖，符合 Q-RR-07）。
- `list_sources`/`query_sources` 的消耗视图 join 已补 `c.tenant_id` 谓词（与 metrics 同租户范围），防跨租户串数。
- EXPLAIN 索引命中证据见 `meta/tests/service/doc_flow/test_doc_flow_s9_b1_b3.py`（`idx_doc_flow_edge_metrics` / `idx_doc_flow_edges_biz_ref` / `idx_doc_flow_edges_reverses`）；10 万边合成基准脚本：`python scripts/doc_flow_scale_bench.py --edges 100000 --runs 3`（临时 SQLite，不新增表；输出 p50/p95/warnings，非阻断）。首轮基线 p95：metrics 2469.6ms / trace 1080.5ms / edges_expand 592.4ms / list_sources 1400.5ms，均超软预算，作为性能评审输入与优化线索（见 S9 规格 §12.10）。

### 5.4 销售退货试点

- flag：`DOC_FLOW_PILOT_SALES_RETURN`（默认 `false`；关闭即回退旧路径）。
- 启用前置：冻结试点规则 id/池名；为试点 BO 补齐 `origin_ref_fields`/`return_base_field` 域元数据并完成新旧输出/边/金额/数量 parity 与 flag 回退验证（当前仅登记 flag，未落业务规则）。

## 6. AC-RR 证据汇总

| 验收项 | 证据 | 状态 |
|---|---|---|
| AC-RR-01/02/03/04/05/07/08/12/17 | `test_doc_flow_identity_append.py` 7 passed（原边不改/无级联/无前缀身份/守恒/重放/对红字撤销+legacy 54 passed）；`test_doc_flow_s9_write_paths.py` 11 passed（红字/反向/下游阻断/force/审计/租户隔离） | 覆盖 |
| AC-RR-09/10/11/18 | `test_doc_flow_s9_write_paths.py` 退货守卫用例（缺引用/基准不可解析/超退回滚/metrics `returnable`）；`test_doc_flow_rule_s9_fields.py` 9 passed（V-RR 校验/元数据闭环）；`test_doc_flow_rule_metadata_guard.py` 4 passed | 覆盖 |
| AC-RR-06 | `test_doc_flow_metrics.py`、`test_doc_flow_metrics_api.py`（S9-1 只读指标/预检零写入） | 覆盖 |
| AC-RR-14 | `test_doc_flow_identity_append.py`（v677 幂等升级/回滚）；`test_doc_flow_rule_s9_fields.py`（v678）；legacy `test_doc_flow_reversal_all.py` 54 passed | 覆盖 |
| AC-RR-15 | S9-1 metrics 批量/单指标 22 passed + 本切片 `list_sources` 租户隔离用例 | 覆盖 |
| AC-RR-16 | `test_doc_flow_s9_b1_b3.py` 2 passed（3 索引 EXPLAIN 命中）；`doc_flow_scale_bench.py` 10 万边基线已记录（p95 超软预算，warnings 非阻断，待性能评审确定 SLA/优化） | 部分（基线已建，待阈值确认/优化） |
| AC-RR-13 | 试点 flag `DOC_FLOW_PILOT_SALES_RETURN` 已登记；试点域 parity/回退待业务元数据冻结 | 待业务立项 |
