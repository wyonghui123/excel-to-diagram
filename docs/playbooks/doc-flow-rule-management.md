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
8. S9-5 通用推拉生单 / 编辑调整工作台（灰度开关 `docFlowWorkbench`，默认关闭，关闭回退旧首规则面板）：
   - 列表页：按入口（push/pull）调 `GET /api/v2/doc-flow/rules/effective` 取规则 DTO（`rule_permissions/blocked_reason/target_fields/target_modes`），禁止前端按规则字段自判权限或取首条规则。
   - 详情页：已保存单据可“追加/拉上游”（append 仅新增目标行字段，目标头只读；未保存/编辑态禁用并说明原因）；历史只读视图禁用写入口。
   - 工作台五步：规则 → 源行（服务端 `POST /sources/query` 分页/过滤）→ 目标/数量（`DocFlowTargetEditor` 按 DTO 渲染；`DocFlowQtyPlan` 双列本次/未结、组卡片/组头批量填充/`group_overrides`/排除组/零数量/部分派生显式确认，分组与合计只读来自 `POST /rules/simulate`）→ 预览/提交（预览与提交同构 payload；issues 阻断；失败按 `group_key+row+field` 定位并保留状态重试；并发冲突重新预览）→ 结果（按组展示单号/行/edge/追溯）。
   - 调整/逆向/退货只读预检：详情页“调整/逆向退货”入口展开 `DocFlowAdjustPanel`，仅调用 `GET /edges`、`GET /trace`、`POST /metrics/query`、`POST /reversal/preview`、`POST /returnable/preview`（全部零写入）；legacy 边（`status='reversed'` 等）只读并说明原因；写路径未开放（S9-2c/S9-3 开关前）不渲染写按钮。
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
