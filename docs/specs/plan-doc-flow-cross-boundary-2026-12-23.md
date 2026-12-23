# 跨系统 / 跨租户 DocFlow 实现方案细化（单一事实 + 元数据模型驱动审视）

> 版本：v1.1（2026-12-23）｜状态：Phase 0 已落码（T0-1~T0-8）｜承接：`research-doc-flow-cross-boundary-2026-12-23.md`
> 落码记录：错误码 `DOC_FLOW_EXTERNAL_EDGE_NOT_ADJUSTABLE`（409，已登记 `error_codes.py` / `error_fix_hints.py`）；迁移 `v680__doc_flow_consumed_view_exclude_external.py`；`POOL_COLLAB` 仅作系统池常量（`SYSTEM_POOLS`），不进入规则池 `ALL_POOLS`；S9 spec §13 回写待评审（Q-CB-06）。
> 审视基准：`spec-doc-flow-single-fact-model-2026-11-05.md` D1–D8 / R-SF-03/04/06/07/08/12；`spec-doc-flow-metadata-platform-2026-12-22.md` 四原则；`spec-doc-flow-reversal-return-2026-12-22.md` §12.7 已冻结的 owner 分工。
> 本文只细化「跨边界」增量：**Phase 0 只读隔离与展示**可直接排期；Phase 1/2 只给接口与边界，单独立项后再落码。

---

## 0. 结论摘要

1. **跨边界边仍是同一条事实流水**：复用 `doc_flow_edges`，`edge_kind='collab'`、`pool='collab'`、`source_instance_id/target_instance_id` 标识边界；不新增第二张边表、不新增第二套身份。
2. **但 collab 不是数量事实**：它不进 `consumed/red/counter/reversed/reversible/returnable` 任何公式，不参与守恒、可退、可冲、候选剩余量；`signed_qty` 返回 `null`，`quantity_fact=false`。
3. **元数据必须显式声明「非数量边」**：`doc_flow_metrics.yaml` 新增 `non_quantity_edge_kinds: [collab]`，与 `sign_by_edge_kind` / `flow_direction_by_edge_kind` 键互斥；未知 `edge_kind` 从「默认正向 + 正数计入」改为 fail-closed（`quantity_fact=false` / `flow_direction=unknown` / `unknown_kind=true`）。
4. **现状有 5 处 fail-open 必须 Phase 0 先修**：`project_edge` 未知 kind 默认 `forward` 且按 `follow_sign` 取号；`signed_quantity_sql` 未知 kind 落 `ELSE ABS(quantity)`；`pool_consumed_sql` 无 `edge_kind` 谓词；`doc_flow_consumed_view` / `doc_flow_reconcile` 用 `signed_active_sum_sql()` 未区分非数量边；metrics `consumed` 只按 `status='active'` 过滤。
5. **状态真源分离（D8）**：`doc_flow_edges.status` 只保留边事实状态（`active` 等），**禁止**写入 `pending_send/sent/confirmed/failed/disputed/cancelled_by_peer` 等传输状态；传输状态由 Phase 1 的投递/事件记录单点声明并投影为 additive 字段 `sync_status`，边本身不可变（D1/D3）。
6. **身份结构化（D5）**：跨边界身份 = `(source_bo, source_id, source_item, target_bo, target_id, pool, edge_kind, biz_ref_type, biz_ref_id)` + `source_instance_id/target_instance_id`；`rule_id='collab.link.*'` 仅作展示标签，**禁止** `split('.')/split('#')` 解析前缀做分组或幂等。
7. **交互与展示按「本地可写 / 边界只读」**：外部节点虚线 + 实例徽标 + 状态徽标，外部关系单独分组，不并入本地净额；列表/详情/工作台/AdjustPanel/TracePanel 均只消费后端 additive 字段与 `legend`，前端不维护第二份枚举/符号/状态映射。
8. **Phase 0 是纯隔离 + 只读展示**：不改边表结构、不新增写通道、不改 `doc_flow_rules` 枚举；Phase 1（发送/接收/对账中心）与 Phase 2（同实例跨公司）各自单独立项。

---

## 1. 审视范围与边界

| 层 | 本文范围 | 不涉及 |
|---|---|---|
| L0 单实例同租户 | 保持 S9 已落码语义；只改「未知/非数量边」的隔离口径 | 不改逆向/合拆/append/守恒逻辑 |
| L1 同实例跨公司 | 只列能力边界与未来前置项 | 不落码、不新增 company 维度 |
| L2 跨实例/跨租户 | Phase 0 只读隔离与展示；Phase 1/2 方案提纲 | 不做跨实例生单/追加/合拆/逆向/守恒 |

---

## 2. 单一事实审视（D1–D8）

| 判据 | 跨边界映射 | 现状/原稿风险 | 校准（本文要求） |
|---|---|---|---|
| **D1** 边为不可变派生事实流水 | collab 边同表追加，确认/异常/撤销都追加新记录或事件，不原地改边 | 研究稿列了 `pending_send → confirmed → failed → disputed` 状态徽标，易被实现成 `UPDATE doc_flow_edges.status` | 边只追加、不可变；传输状态放投递/事件记录，经 `sync_status` 投影（§4.4） |
| **D2** 边表使用按四问判定 | 跨边界「有关系、无数量权威」→ 用边表达关系事实 | 若为 collab 另建表/另建关系表 → 第二事实源 | 复用 `doc_flow_edges`；`edge_kind='collab'`；不新增表 |
| **D3** 冲销追加补偿、原边不改 | 跨边界不做冲销；对端取消只追加状态事件，不改本侧边 | 把对端取消映射为 `status='reversed'` 原地翻转 | 禁止；对端取消 = 传输状态事件 + 本侧关系标记（只读展示），数量口径本就不受影响 |
| **D4** 每数量单一权威（边存分配量） | collab 不存分配量权威；数量仍只来自本地 L0 边 | 若把对端数量写入 collab 边 `quantity` 并汇总 → 第二数量权威 | collab 边 `quantity` 仅作参考快照（`quantity_role='reference'`，不参与任何汇总）；响应 `signed_qty=null` |
| **D5** 身份结构化，不靠字符串前缀 | 用 `edge_kind/pool/biz_ref_type/biz_ref_id/source_instance_id/target_instance_id` + 7 元组幂等 | `rule_id='collab.link.*'` 被 `split` 出类型；或把 peer uid 拼进 `derive_key` 前缀 | 新增 `biz_ref_type='peer_doc_uid'`（声明常量）；禁止解析 `rule_id` 前缀；`display_rule_id` 由 `edge_kind` 走元数据标签，不拆字符串 |
| **D6** 软引用 + 对账，不新增强制 FK | 跨实例无法 FK，天然软引用 | 以本地 JOIN 校验对端存在性 → 跨库失败/隐式强约束 | 只存 uid 快照 + 对账任务（Phase 1 `/collab/reconcile`）；不新增 FK/不跨库 JOIN |
| **D7** 规则语义元数据化 | collab 不是业务规则，不进 `doc_flow_rules`；但 `edge_kind/pool/流向/是否数量` 必须来自元数据 owner | 在 service/trace/UI 硬编码 `if edge_kind == 'collab'`；把 collab 加进 `sign_by_edge_kind` 导致被计入 consumed | `doc_flow_metrics.yaml` 声明 `non_quantity_edge_kinds`；`doc_flow_schema` 注册系统池 `collab`；代码只做通用分类执行（§4.1/§4.3） |
| **D8** 状态枚举单点 YAML 真源 | 边事实状态与传输状态是两套枚举，各自单点声明 | 两套状态混写同一列 `status`，或前端 Vue 自建状态文案表 | 边状态仍由既有 owner 管；传输状态 Phase 1 单独 YAML/契约 owner；前端只消费接口下发的 `status_label/sync_status` 与 `legend` |
| **租户边界**（§12.7 追加） | collab 边按**本侧 `tenant_id`** 存取；对端实例/租户仅作为属性字段，不作为查询键 | 为查对端数据放宽 `tenant_id` 谓词或跨租户读 | 所有只读查询保持 `tenant_id` 谓词；跨租户不可见；隔离测试必测 |
| **无第二事实源/无物化缓存** | 外部关系只读投影自边事实 + Phase 1 事件记录 | 为 trace 建跨实例物化表/缓存 | 不新增表（Phase 1 投递/事件表属其立项范围）；trace 仍实时只读 |

---

## 3. 元数据模型驱动审视（四原则）

| 原则 | 现状/方案问题 | 结论与修订 |
|---|---|---|
| **声明可执行**：枚举/公式/语义来自元数据，代码只做通用执行 | 事实 `edge_kind` 枚举 owner 已在 `doc_flow_metrics.yaml`（4 值），但没有「是否数量事实」维度；`collab` 无声明位置；`flow_direction` 只有 forward/reverse | 在 metrics owner 增加 `non_quantity_edge_kinds: [collab]` 与派生分类（`quantity_fact=true/false`）；`flow_direction` 对非数量边投影为 `external`；`quantity_edge_kinds` = `sign_by_edge_kind` 键集合（唯一派生，不另写清单）；校验：`non_quantity_edge_kinds` 与 `sign_by_edge_kind`/`flow_direction_by_edge_kind` 键互斥、非空字符串、无重复 |
| **字段有消费者**：新增字段必须声明 + 有下游 | Phase 0 新增响应字段（`quantity_fact`/`external`/`source_instance_id`/`target_instance_id`/`pool`）与能力字段；研究稿只列了 UI 概念 | 在 §4.6 固定 DTO 字段与消费者（TracePanel/DetailPage/AdjustPanel/测试）；`/edges` 与 trace 的 `facts` 共用 `project_edge`，补契约快照；无消费者的字段不进响应 |
| **读写 fail-closed** | 现状 `project_edge` 未知 kind → `flow_direction='forward'`、`signed_edge_qty` 默认 `follow_sign` 正数；`signed_quantity_sql` 未知 kind 落 `ELSE ABS(quantity)`；`pool_consumed_sql` 无 kind 谓词；`consumed` 指标无 kind 过滤 | 未知/非数量边在**读路径**返回 `quantity_fact=false`、`signed_qty=null`、`flow_direction=unknown|external`；在**聚合路径**统一 `COALESCE(edge_kind,'normal') IN (quantity_edge_kinds)` 谓词；**写路径**（调整/逆向/追加）对非数量边显式拒绝（`DOC_FLOW_EXTERNAL_EDGE_NOT_ADJUSTABLE`），不静默跳过 |
| **代码扩展只做代码**：新增 BO/字段/规则不改投影/视图 SQL | 若 collab 在 service/trace/前端用 `if kind == 'collab'` 分支，后续新增外部类型要改多处 | 分类、方向、标签、是否数量全部读 owner；`doc_flow_projection` 保持 BO 无关、无域分支；新增外部类型只需改 YAML + 守卫测试 |

---

## 4. 必须统一的元数据 owner 与声明

### 4.1 `meta/config/doc_flow_metrics.yaml`（唯一 owner）

```yaml
flow_direction_by_edge_kind:
  normal: forward
  red_ink: reverse
  counter: reverse
  reversal: reverse
sign_by_edge_kind:
  normal: follow_sign
  red_ink: negative
  counter: negative
  reversal: follow_sign
# 新增：非数量事实边（有边无数量权威；不参与任何聚合/守恒/候选剩余量）
non_quantity_edge_kinds: [collab]
```

- `quantity_edge_kinds` 由 `sign_by_edge_kind` 键派生；`non_quantity_edge_kinds` 与两者键集合互斥。
- `doc_flow_projection.config_context()` 增加 `non_quantity_edge_kinds` / `quantity_edge_kinds` / `external_flow_direction='external'` / `unknown_flow_direction='unknown'`。
- `trace_legend()` 增加 `non_quantity_edge_kinds`、`quantity_edge_kinds`、`external_flow_direction`；前端只读 `legend`，不硬编码。
- `doc_flow_rule.yaml` 的规则 `edge_kind` 枚举保持 3 值（`normal/red_ink/counter`），不加入 `collab`；守卫断言「规则枚举 ⊆ quantity_edge_kinds」。

### 4.2 数量聚合唯一谓词（R-SF-07 单一实现）

- `doc_flow_metrics.py` 新增唯一生成器：`quantity_edge_kind_predicate_sql(config=None)` → `COALESCE(edge_kind,'normal') IN ('normal','red_ink','counter','reversal')`。
- `signed_quantity_sql` / `active_signed_sum_sql` 生成表达式时对非数量 kind 归零（`CASE WHEN <quantity predicate> THEN <sign case> ELSE 0 END`）。
- `pool_consumed_sql` 追加 `AND <quantity predicate>`；`_MEASURE_SQL['signed_quantity']`、metrics 执行器统一使用同一谓词/表达式，不允许第二份过滤清单。
- `doc_flow_consumed_view` 定义改用新表达式；新增迁移 `meta/migrations/v680__doc_flow_consumed_view_exclude_external.py`（重建视图 + verify：collab 边不影响 consumed、旧库可升级、不改边数据），**不改 v679 已发布迁移**。
- `doc_flow_reconcile.py` 的边侧聚合同步使用新表达式，保证 view 与 edges 同口径。

### 4.3 池与规则注册

- `meta/core/doc_flow_schema.py`：新增系统池常量 `POOL_COLLAB = "collab"` 并纳入 `all_pools()`；不绑定业务 BO 的 `_BO_POOL_MAP`，由系统写入原语显式使用（校验放行，无需改 BO YAML）。
- 跨边界关系不登记进 `doc_flow_rules`；不提供规则编辑/发布入口；`/capabilities` 明示 `collab.enabled=false`（Phase 0 只读）。

### 4.4 状态真源（Phase 1 预留，Phase 0 只定义契约）

- 边事实状态：`doc_flow_edges.status` 语义不变（`active` 等），不得承载传输状态。
- 传输状态 owner：Phase 1 单点声明（建议 `meta/config/doc_flow_collab.yaml` 的 `transfer_states` + 迁移标签），Phase 0 只在 `capabilities` 输出 `sync_state_legend` 占位与 `external` 展示口径，不写状态。
- 投影层 `sync_status` 为 additive 只读字段：Phase 0 无投递记录时返回 `unknown`（或省略，由契约快照冻结），不得从 `edge.status` 推断。

### 4.5 身份与幂等（D5）

- 结构化引用：`biz_ref_type='peer_doc_uid'`（常量声明，禁止裸字符串散落），`biz_ref_id=<对端单据头 uid>`；行级用「父 uid + 行号」由 `source_item/target_item` 承载，不拼前缀。
- 7 元组幂等键沿用 roadmap：`(tenant_id, source_bo, source_id, source_item, target_bo, target_id, pool, edge_kind, biz_ref_type, biz_ref_id)`（按现有唯一索引能力对齐，Phase 1 落地时再定最终唯一索引）。
- `rule_id='collab.link.*'` 仅存储标签；投影 `display_rule_id` 对 `edge_kind='collab'` 从元数据取统一展示名，不做 `split`。

### 4.6 契约 additive 字段与消费者

| 接口/字段 | 类型/默认 | 消费者 |
|---|---|---|
| `/capabilities`：`quantity_fact_edge_kinds`、`non_quantity_edge_kinds`、`external_flow_direction`、`collab.enabled` | 数组/字符串/布尔 | 工作台、DetailPage、TracePanel、测试守卫 |
| `/edges` 与 trace 每条边：`quantity_fact`(bool)、`external`(bool)、`source_instance_id`/`target_instance_id`(str)、`pool`(str) | 默认 `true/false/""/default` | TracePanel、AdjustPanel、DetailPage、DTO 快照 |
| `project_edge`：`signed_qty`（非数量/未知 → `null`）、`flow_direction`（`external`/`unknown`）、`unknown_kind` | additive | 同上；前端不重算 |
| trace 聚合：外部关系独立分组 `external_relations`（按 `peer_instance_id` + `edge_kind` 归并，`quantity_fact=false`，不并入净额） | 新增分组 | TracePanel 外部区 |
| `legend`：`non_quantity_edge_kinds`、`quantity_edge_kinds`、`external_flow_direction` | 只读 | 前端枚举/样式唯一来源 |

---

## 5. Phase 0 任务拆解（只读隔离 + 展示，可直接排期）

> 目标：让 `collab` 边即使已存在（或未来写入）也不会污染任何数量口径，并能只读展示边界。**不新增写通道、不改边表结构、不改业务规则。**

| 任务 | 改动文件 | 内容 | 验收/测试 |
|---|---|---|---|
| **T0-1 元数据声明与校验** | `meta/config/doc_flow_metrics.yaml`、`meta/core/doc_flow_metrics.py` | 新增 `non_quantity_edge_kinds: [collab]`；`load_metric_config` 校验互斥/非空/无重复；派生 `quantity_edge_kinds`、`quantity_edge_kind_predicate_sql()`；`config_context`/`trace_legend` 输出新字段 | `test_doc_flow_trace.py`：枚举闭合（规则枚举⊆quantity、non_quantity 互斥）、legend 字段；`test_doc_flow_metrics.py`：非法配置 fail-closed |
| **T0-2 投影 fail-closed** | `meta/core/doc_flow_projection.py` | `project_edge`：非数量 kind → `quantity_fact=false`、`signed_qty=null`、`flow_direction=external`、`unknown_kind=false`；未知 kind → `quantity_fact=false`、`signed_qty=null`、`flow_direction=unknown`、`unknown_kind=true`；`aggregate_trace_edges` 外部边单独归组、不进净额；`signed_edge_qty` 对未知/非数量返回 `None` | `test_doc_flow_trace.py` 新增：collab 边投影、未知 kind 不按正数计入、trace 外部组与本地净额隔离、BO 通用性用例 |
| **T0-3 数量口径隔离** | `meta/core/doc_flow_metrics.py`、`meta/core/doc_flow_conversion.py`、`meta/core/doc_flow_reconcile.py`、`meta/core/doc_flow_schema.py`、`meta/migrations/v680__doc_flow_consumed_view_exclude_external.py` | SQL 表达式加数量谓词；`pool_consumed_sql` 加谓词；view/reconcile 同口径；v680 重建视图 + verify；`POOL_COLLAB` 注册 | `test_doc_flow_metrics.py`：同池 collab 边不影响 consumed/red/reversed/reversible/returnable；`test_doc_flow_reconcile.py`：view=edges 且 collab 不计；`test_doc_flow_identity_append.py`：v680 升级/verify/rollback；`migration_lint` 0 FAIL |
| **T0-4 写路径拒绝外部边** | `meta/services/doc_flow_service.py`、`meta/api/doc_flow_api.py` | `_linked_source_ids` 只认数量事实边；`adjust_apply`/`reversal_preview` 对 `edge_kind` 非数量（或 edge_id 命中外部边）返回 `DOC_FLOW_EXTERNAL_EDGE_NOT_ADJUSTABLE`（409 零写入）；`list_edges`/`trace_records` 透传 additive 字段 | `test_doc_flow_s9_write_paths.py` / `test_doc_flow_service.py`：外部边调整/逆向被拒、零写入、租户隔离；`test_doc_flow_api.py`：字段向后兼容 |
| **T0-5 契约与能力** | `meta/core/doc_flow_workbench_contract.py`、`meta/api/doc_flow_api.py`、`meta/services/doc_flow_service.py`（capabilities） | `/capabilities` 增外部/数量枚举与 `collab.enabled=false`；DTO 契约快照补字段/默认值/上限；`/edges` 与 facts 共用 `project_edge` 快照比对 | `test_doc_flow_workbench_contract.py`、`test_doc_flow_workbench_api.py`、`test_doc_flow_api.py`：快照与消费者守卫 |
| **T0-6 前端只读展示** | `src/components/business/DocFlow/DocFlowTracePanel.vue`（及详情页 DocFlow 区块） | 消费 `legend`/`capabilities`；外部关系独立区：虚线节点、实例徽标、`external`/`quantity_fact=false` 不显示净额与写入按钮；无投递状态时显示「外部关联（只读）」；未知 kind 显示告警徽标而非正向数量 | `DocFlowTracePanel.spec.js` 新增：外部组渲染/无写入按钮/未知 kind 告警；既有 spec 回归 |
| **T0-7 守卫与静态检查** | `meta/tests/core/doc_flow/test_doc_flow_metrics_guard.py`（或既有 guard 文件）、前端 spec | 规则枚举⊆quantity、non_quantity 与 sign/direction 互斥、投影/服务/前端禁止硬编码 `'collab'` 分支（除元数据/测试）、禁止 `split('#')/split('.')` 解析 collab 标签、view/reconcile/consumed 同口径 | 守卫测试全绿；`lint_tests.py --changed` |
| **T0-8 文档同步** | 本文件、`research-doc-flow-cross-boundary-2026-12-23.md`、`docs/specs/INDEX.md` | 研究稿 §3.7/§3.9 回指本文；`gen_specs_index.py` 收录；如需回写 S9 spec §13 待评审确认后另提 | `check_agent_knowledge.py --strict`、`gen_specs_index.py --check` |

**Phase 0 完成定义**：`collab` 边存在时，所有数量指标/候选剩余量/视图/对账/trace 净额均不受影响；调整/逆向/追加对外部边显式拒绝且零写入；trace/详情页能只读展示外部关联与边界；跨租户隔离与 fail-closed 测试覆盖。

---

## 6. Phase 1 / Phase 2 提纲（不落码，单独立项）

**Phase 1（L2 跨实例写入通道 + 对账中心）**
- 出站：`POST /api/v2/doc_flow/collab/outbound`（签名、幂等键、重试、状态机 `pending_send→sent→confirmed/failed/disputed/cancelled_by_peer` 单点 YAML）；入站受理与异常 `change_events(collab.inbound_exception)`；`notification_deliveries` 复用。
- 对账：`/api/v2/integrations/collab/reconcile`；`collab_inbound_hold`、`collab_identity_alias`（既有 roadmap 命名）；对账差异只追加事件/修正记录，不改边。
- 展示：对账中心列表 + 详情；快照白名单字段（单据号/状态/数量/时间），外部数量始终标注「对端参考，未纳入本侧守恒」。
- 前置门禁：Phase 0 全部通过 + collab 边唯一索引/幂等键评审 + 传输状态 owner 落 YAML。

**Phase 2（L1 同实例跨公司）**
- 能力类似 SAP AIS：同实例内自动生成对方法人单据、关系边可进数量口径；需引入 company/org 维度、规则作用域、权限与合并报表口径，另立 spec，不复用 collab 边的「非数量」假设。

---

## 7. 验收清单（AC-CB）

| 编号 | 验收 |
|---|---|
| AC-CB-01 | 同池存在 `edge_kind='collab'` 边时，`consumed/red/counter/reversed/reversible/returnable` 与无该边时完全一致 |
| AC-CB-02 | `pool_consumed_sql`、consumed view、reconcile、metrics 执行器对同一数据给出同一数量（唯一谓词） |
| AC-CB-03 | 未知 `edge_kind` 投影：`quantity_fact=false`、`signed_qty=null`、`flow_direction=unknown`、`unknown_kind=true`，不按正数计入 |
| AC-CB-04 | 调整/逆向/追加命中 collab 或非数量边：`DOC_FLOW_EXTERNAL_EDGE_NOT_ADJUSTABLE`，事务零写入 |
| AC-CB-05 | `/edges`、trace、`facts` 均输出 additive 字段且与快照一致；`legend/capabilities` 为前端唯一枚举来源 |
| AC-CB-06 | 跨租户：A 租户查询不到 B 租户 collab 边；`expand/edge_ids/facts` 同路径生效 |
| AC-CB-07 | trace 中外部关系独立分组，不并入本地净额；前端外部节点无写入按钮、数量灰显为参考 |
| AC-CB-08 | 守卫测试：规则枚举⊆quantity；non_quantity 与 sign/direction 互斥；代码无硬编码 collab 分支与字符串拆前缀 |
| AC-CB-09 | v680 迁移在旧库升级后视图生效、verify 通过、边数据未改、可回滚 |
| AC-CB-10 | 新增外部类型仅改 YAML + 守卫测试即可被投影/展示，无需改 service/前端分支（通用性） |
| AC-CB-11 | 既有 `test_doc_flow_*` 全量回归通过；前端 `DocFlow*` specs 全通过 |
| AC-CB-12 | 文档/索引/知识门禁通过，S9 既有契约不破坏（默认字段向后兼容） |

---

## 8. 实施顺序与门禁

1. T0-1 → T0-2（先立 owner 与 fail-closed，再改调用点）。
2. T0-3（数量口径 + v680 + verify）→ T0-4（写路径拒绝）。
3. T0-5（契约/能力）→ T0-6（前端只读展示）→ T0-7（守卫）→ T0-8（文档/索引）。
4. 每个切片后执行：后端 `python d:/filework/test.py --root D:/filework/gov-exec-worktree --file <对应测试>`；前端在 worktree 下 `npx vitest run <specs>`；合并前 `python scripts/check_agent_knowledge.py --strict`、`tools/migration_lint.py`、`scripts/gen_specs_index.py --check`。

---

## 9. 待拍板（默认建议已给，可直接按默认执行 Phase 0）

| # | 问题 | 默认建议 |
|---|---|---|
| Q-CB-01 | 外部关系在 trace 是否默认展开 1 跳快照 | 是，默认 1 跳；>1 跳需显式请求（Phase 1） |
| Q-CB-02 | 对端参考数量是否展示 | 展示但灰显 + 固定文案「对端参考，未纳入本侧守恒」，不参与排序/汇总 |
| Q-CB-03 | 传输状态枚举 owner 位置 | Phase 1 新增 `meta/config/doc_flow_collab.yaml`；Phase 0 不写状态 |
| Q-CB-04 | 错误码命名 | 外部边写操作统一 `DOC_FLOW_EXTERNAL_EDGE_NOT_ADJUSTABLE`；其余 Phase 1 再登记 |
| Q-CB-05 | L1 同实例跨公司是否近期立项 | 暂不立项；仅在能力矩阵标注为未来扩展 |
| Q-CB-06 | 是否回写 S9 spec §13 跨边界边界条款 | Phase 0 评审通过后回写 §13，避免现在冻结未验证细节 |

---

## 10. 关联文档

- 调研稿：`research-doc-flow-cross-boundary-2026-12-23.md`
- 单一事实模型：`spec-doc-flow-single-fact-model-2026-11-05.md`（D1–D8）
- 元数据平台：`spec-doc-flow-metadata-platform-2026-12-22.md`
- S9 逆向/退货：`spec-doc-flow-reversal-return-2026-12-22.md`（§12.7 owner 分工、§12.8 T1–T6）
- 跨实例规划：`spec-cross-instance-collaboration-2026-11-21.md`、`spec-cross-instance-roadmap-2026-11-22.md`、`cross-instance-process-design-2026-11-21.md`
- 跨租户 B2B：`spec-b2b-direct-connect-2026-11-22.md`
