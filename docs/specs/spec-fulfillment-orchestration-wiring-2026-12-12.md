# 履约编排 P0 实现规格：单一事实源 + 元数据驱动

> 日期：2026-12-12 ｜ 版本：**v0.4（评审决议落地：merge_policy / key 归一 / jeopardy / DoD）**
> 依据：[research-oracle-fusion-scm-orchestration-2026-12-12.md](research-oracle-fusion-scm-orchestration-2026-12-12.md) §12.2 P0
> 状态：**已评审通过（§12 五项决议已定）**，待实施
> **v0.2 与 v0.1 的实质差异**：① run 粒度由「每行一个」改为「每单一个」（见 §3 D1，v0.1 的 D1 与 `fulfillment_orders.workflow_run_id` 列冲突）；② 新增 §4 单一事实源审视（8 项冲突及收敛规则）；③ 新增 §5 三层元数据模型与读写路径；④ 新增 M0 阶段（先等价迁移、后接线），避免「接线时模板还是 py 常量」的双真源窗口。
> **v0.3 与 v0.2 的实质差异**：① 新增 E19（行表**无** `item_type/procurement_type`，`procurement_type` 全库只存在于规则表）；② 新增 E20（`FulfillmentRoutingService` **零生产调用方**）；③ 由此改写 F7、§6.4 `_aggregate_inputs` 与 §12-4：`channel_defaults` 由「降级兜底」改判为**常态路径**；④ §12 新增第 5 项（路由接线的完成判据，防「零调用也算完成」）。
> **v0.4 与 v0.3 的实质差异**：① §12 五项全部转为**决议表**（含 Fusion 官方依据）；② `wf-fulfilled-mixed` **立即归一**为 `wf-fulfill-mixed`，新增 `v541` 数据迁移（不改历史 `v164`）；③ `merge_policy` 定为「整单=implicit shipment set + severity 最大 + `promoted_lines`」；④ `jeopardy` 阈值写入 YAML；⑤ DoD 增第 7 条硬证据（生产调用点）。

---

## 0. 实现契约摘要（实现期只读本节 + §6/§7 清单）

| 项 | 契约 |
|---|---|
| **run 粒度** | **一履约单一个 run**。锚点 = `fulfillment_orders.workflow_run_id`（`v164` DDL L42，`INTEGER NULL`，唯一权威列） |
| **workflow_key 决策** | 由该单**全部行**的属性聚合，聚合策略在 YAML 声明（`merge_policy: most_restrictive` + `severity` 表），**不在代码里 if-else** |
| **启动入口** | 唯一入口 `FulfillmentOrchestrationService.start_for_order(order_id)`；调用点固定在「行创建完成」处（见 §8 V5 定位），`idempotency_key='fulfillment_order:<id>'` |
| **单一写入口** | 全仓只有 `FulfillmentOrchestrationService` 写 `fulfillment_orders.workflow_run_id`（用 lint 测试断言，见 §10.3） |
| **反向索引** | `workflow_runs.meta.doc_ref='fulfillment_order:<id>'` 由 `start_run` 参数**派生**写入，不手工维护；可由列重建 |
| **失败语义** | 同事务回滚整单 + 回执 `FULFILLMENT_ORCHESTRATION_START_FAILED`；不允许「单已建、run 没起」 |
| **模板真源** | `meta/schemas/fulfillment_orchestration.yaml`（M0 起）；`fulfillment_templates.py` 只做 loader，不持有步骤常量 |
| **步骤元数据落库** | 写 `task_templates.meta`（JSON 列，`_node_content` L144 已验证透传 `node['meta']`）→ **零迁移** |
| **路由输入来源** | `site_id`←单头；`item_type`←`items.item_type` 只读联查；`delivery_mode`←`fulfillment_type` 映射；**`procurement_type` 无业务来源（E19）⇒ `channel_defaults` 是常态路径**，不是兜底 |
| **业务状态** | 编排**只读**业务对象状态，**只写** `workflow_runs` / `tasks`；绝不反向写 `shipment` / `work_order` / `receipt` 的状态 |
| **迁移** | 仅 `v541`：`wf-fulfilled-mixed → wf-fulfill-mixed` 数据改名（§12-2，不改表结构）；其余阶段**零迁移**（步骤元数据走 `task_templates.meta`；若 §8 V1 发现头列类型不匹配，另加列类型迁移） |

---

## 1. 背景与目标

### 1.1 问题

研究结论 §11.3：四套模板与 `workflow_engine` 都在，但 `start_fulfillment_run` **无生产调用点**（仅 tests 与 `meta/tools/fulfillment_reconcile.py` 引用），编排从未运行；且模板步骤元数据（前置时长/期望状态/完成判定/变更处理）不存在，无法回答「卡在第几步、预计何时完成」。

### 1.2 目标

1. **M0（新增）**：模板声明从 Python 迁到 YAML，行为等价（golden 逐字段比对），建立 `registry` 作为唯一查询入口。
2. **M1**：履约单创建后自动启动编排 run，run 与本单一一对应，可查询/重试。
3. **M2**：步骤元数据由 YAML 驱动生效（`lead_time` / `expected_status` / `completion_step` / `change` / `merge_policy`），进度与风险档由派生计算得出。

### 1.3 非目标

- 不做步骤级 hold 运行时拦截（只预留结构，P1）；
- 不改任何业务对象状态机词表；不引入第二套执行引擎；
- 不做承诺层（ATP/CTP）、RMA 主对象、服务备件闭环（§12.2 P1/P2）；
- **不做行级多 run**（见 D1 的偏离说明与 P1 触发条件）；
- 不加「是否启动编排」运行时开关（回滚靠 revert，副作用见 §12）。

---

## 2. 现状证据（实现前必须成立）

| # | 事实 | 证据 |
|---|---|---|
| E1 | 建单内部**不 commit**，`ds.execute` 直接落 | `fulfillment_order_service.py:118-119`；提交点 `meta/core/datasource.py:372-409` |
| E2 | 建单**只插头，不插行** | `fulfillment_order_service.py:103-119`（row 全部是头字段）；`result` L133-143 无 lines |
| E3 | `workflow_run_id` 在**头表**，`INTEGER NULL`，建单预置 `None` | `v164__fulfillment_orders_foundation.py:42`（DDL）；`fulfillment_order_service.py:110`（预置） |
| E4 | 建单唯一生产调用方 | `sales_order_fulfillment_service.py:485` `_resolve_fulfillment_order_id` |
| E5 | 建单已发一条 `state_changed` 事件（fail-open） | `fulfillment_order_service.py:131-132` → `change_event_emitter.py:26` |
| E6 | `start_fulfillment_run` 签名（含 `line_refs`/`doc_ref`/`trigger_kind`） | `fulfillment_routing_service.py:52-55` |
| E7 | 规则**只**从 `fulfillment_routing_rules` 读，无代码兜底常量；无规则即抛 `DEFAULT_ROUTING_MISS` | `fulfillment_routing_service.py:85-102,114-123` |
| E8 | `MATCH_KEYS` 只取 payload/kwargs；`is_field_service` 自动补 `delivery_mode='onsite'` | L30、L107-112 |
| E9 | workflow_key 常量在代码里另存一份（4 个），且**与规则表数据无交叉校验** | L25-28；`_hit` 直接用 `rule['workflow_key']` |
| E10 | `start_run` 自带 `idempotency_key` + 唯一索引 | `workflow_engine.py:218-236` |
| E11 | run 无 biz_id；关联靠 `doc_ref` / `meta.doc_ref` / `line_refs` | `workflow_engine.py:259-263` |
| E12 | `publish_workflow` 在 `workflow_store.py:271`，落 `workflows` + `task_templates` | 同文件 L271-365 |
| E13 | **节点 `meta` 原样透传**（`node['meta']` 或 `meta_kv` → `_json_text`） | `workflow_store.py:144`、`:363`；`_NODE_COLUMNS` L54 含 `meta` |
| E14 | `publish_workflow` 会校验节点引用的 action 已注册 | `workflow_store.py:265-268`、`:309` |
| E15 | 模板节点工厂与边工厂 | `fulfillment_templates.py:34-73`；异常分支 `when='failed'` L124/L132 |
| E16 | 动作注册双轨：代码 9 个 id + YAML 2 条声明 | `fulfillment_action_registrations.py:40-44`；`fulfillment_order.yaml:686`/`:720`；`action_runtime_loader.py:526` |
| E17 | 履约单无独立 router，建单走通用 BO 接口 | `meta/api/` 无 `FulfillmentOrderService` 引用 |
| E18 | 迁移号已到 v540 | 新增须 `v541+` |
| E19 | `fulfillment_order_lines` **无** `item_type`/`procurement_type`；`items` 只有 `item_type`；`procurement_type` **全库仅存在于 `fulfillment_routing_rules` 自身** | `generated_schema.sql:3762-3799`（行表列清单）、`:3862-3863`（规则表）、`:4689`（`items.item_type`）；`fulfillment_order_line.yaml` 无匹配 |
| E20 | `FulfillmentRoutingService` **零生产调用方**（仅测试引用），路由层「已实现未接线」 | `grep start_fulfillment_run\|resolve_workflow_key` 命中全部在 `meta/tests/`；`meta/api/`、`meta/services/` 无调用 |

---

## 3. 决策（评审通过后不得擅自改）

### D1：run 粒度 = 履约单（**有意偏离 Fusion 的行级编排**）

- **决策**：一单一个 run，锚点 `fulfillment_orders.workflow_run_id`。
- **理由**：① 该列是 v164 既有设计（E3），改行级意味着新增列 + 两个锚点；② `workflow_run_id` 与 `workflow_runs.meta.doc_ref` 若分别落在头和行，必然出现「头有 run、行无 run」的漂移，违反单一事实源；③ 一单一行是当前绝对主场景（`sales_order_fulfillment_service` 一来源一单）。
- **与 Fusion 的偏离**：Fusion 是「一条 fulfillment line 一个编排进程」。我们的偏离代价是**同单异质行只能共用一条模板**；补偿手段是 YAML 的 `merge_policy`（多行取最严格 severity），并把「行级差异化」记为 P1 触发条件：**当同单出现 ≥2 种不同模板需求且业务要求分别追踪时**，才引入 `fulfillment_order_lines.workflow_run_id`，且必须同时声明「该列为派生缓存 + 提供 rebuild」。
- **否决方案**：行级 run + 行表加列（引入第二锚点）；行级 run + 只靠 `run.meta.line_refs`（业务侧无锚点，查询需扫 run 表）。
- **Fusion 侧证据（v0.4 补）**：① 默认确实是**每条 fulfillment line 一个编排进程**（[How OM Transforms Source Orders](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fauom/how-order-management-transforms-source-orders-into-sales-orders.html)）；② 但 **shipment set 内不允许行间分派不同进程**，OM 取「组内第一条命中」应用到整组（[Guidelines](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26d/faiom/guidelines-for-assigning-orchestration-processes.html)）；③ 且**修订销售订单时不能重新分派**已有行的进程，要取消重建。⇒ 第 ②③ 条正好支持「一单一 run（整单=implicit set）+ 列有值即 replay、不随行追加重算」；Fusion 的行级能力留给 P1。

### D2：同事务启动，失败回滚整单

- **决策**：`start_for_order` 在行创建完成处调用，异常上抛回滚整单。
- **理由**：`start_run` 复用 `data_source.transaction()`，天然加入外层事务；「单存在但无 run」永远无人补，比重建贵。
- **否决**：fail-open + 补偿扫描（P0 自造复杂度）。

### D3：步骤与规则**分属两层**，不合并

- **决策**：**模板/步骤元数据** → YAML（版本受控，随代码发布）；**路由规则** → `fulfillment_routing_rules` 表（运行时可改，运维可调）。
- **理由**：两者变更频率与责任方不同（模板=研发，规则=业务配置），合并会导致「调一条规则要发版」或「改模板要动生产数据」。
- **约束**：规则表只能**引用** registry 中的 `workflow_key`，不能定义新 key（校验见 §6.3）。

### D4：元数据只写 `task_templates.meta`，不新增列

- **决策**：`planning` / `change` / `hold` 挂 `step_meta`，经 `publish_workflow` 透传进 `meta` JSON（E13 已验证）。
- **理由**：零迁移；`hold` 形状未定稿（P1），先 JSON 后列化不可避免的返工最小。

### D5：状态词表只在对端 schema 定义，编排侧只引用

- **决策**：`expected_status` 在 YAML 写字符串值，loader **校验时读** `meta/schemas/<target_object>.yaml` 的枚举，不在编排侧复制词表。
- **理由**：状态枚举已存在于各对象 schema（`shipment.yaml` / `work_order.yaml`），复制即双事实。

### D6：编排单向只读，不回写业务状态

- **决策**：编排只读业务状态、只写 `workflow_runs` / `tasks` / `change_events`。
- **理由**：研究文档 §8 已列的「不建议照搬」——状态回写会造成「谁是真状态」的二次事实。业务状态仍由各对象状态机推进。

---

## 4. 单一事实源审视：8 项冲突与收敛规则

| # | 冲突（现状） | 违反点 | 收敛规则（本 spec 落实） |
|---|---|---|---|
| F1 | 模板步骤真源在 `fulfillment_templates.py` 常量；DB 里存的是发布快照 | 同一事实两个可写载体 | YAML 为唯一可编辑真源；DB 只存**只读快照**（`published` 幂等）；快照不可手改，改动必须回到 YAML |
| F2 | `workflow_key` 清单存在三处：`routing_service` 常量（E9）、`TEMPLATES` 的 key、规则表 `workflow_key` 列 | 键清单三写 | 常量删除；键清单只在 YAML（`workflows:` 的 key）；规则表引用校验（§6.3）；`registry` 是运行时唯一查询口 |
| F3 | `workflow_run_id` 列 vs `run.meta.doc_ref` 同时表达「单↔run」 | 双向索引重复维护 | 列 = **权威**（业务侧唯一锚点）；`doc_ref` = **派生**（`start_run` 入参自动写，禁止人工 set），并附 rebuild 口径（§6.5） |
| F4 | 动作注册双轨：代码 `BUSINESS_ACTION_IDS` 9 条 + YAML `action_runtime` 2 条 | 同一注册事实两处 | **新增动作只加 YAML**（M1 的启动动作不加入 `BUSINESS_ACTION_IDS`）；存量 9 条迁 YAML 列为 P1（不在本 spec，写入 §13 待办） |
| F5 | `jeopardy` / `progress` 口径若写在 API 层 | 口径散落 | 口径只在 `FulfillmentOrchestrationService` 单一函数；API 只透传，不重算 |
| F6 | `expected_status` 若在 YAML 复制目标对象状态枚举 | 词表复制 | D5：只引用 + 加载期校验 |
| F7 | `MATCH_KEYS` 的 `item_type/procurement_type` 若在编排侧再推导一份 | 属性推导重复（且行表**根本没有**这两列，E19） | `item_type` 只**联查只读** `items.item_type`（一次 JOIN，不落列）；`procurement_type` 全库无业务来源 ⇒ P0 只取 `channel_defaults[fulfillment_type]`（YAML），**禁止**在编排侧另造物料/BOM 推导；真需要时 P1 给 `items` 加列，不在编排层造事实 |
| F8 | 模板节点上的 `action_id` 与 `action_runtime` 声明是两份（节点引用 vs 动作定义） | 可接受的**引用**，非重复 | 保持引用；由 `publish_workflow` 的 `_assert_actions_registered`（E14）保证引用有效，不新增校验 |

**总原则（写入 spec 供后续复用）**：

> 一个事实只允许「一个可写真源 + N 个只读派生」。派生必须满足两条：① 只能由真源单向生成；② 必须有 rebuild 脚本或重建口径。

---

## 5. 元数据模型（三层 + 两条路径）

### 5.1 三层

| 层 | 载体 | 可变性 | 责任方 |
|---|---|---|---|
| **L1 声明层** | `meta/schemas/fulfillment_orchestration.yaml` | 随代码版本演进（git） | 研发 |
| **L2 快照层** | `workflows` + `task_templates`（`meta` JSON 承载步骤元数据） | 只读快照，`published=False` 即不变 | loader |
| **L3 运行层** | `workflow_runs` + `tasks` + `workflow_run_id` 列 | 唯一可变状态 | 引擎 |

### 5.2 两条路径（实现期只允许走这两条）

```
读路径：YAML → load_orchestration() → registry{workflow_key: spec}
        registry → ensure_templates() → L2 快照 → start_run() → L3

写路径：FulfillmentOrchestrationService.start_for_order(order_id)
        → resolve（规则表 + registry） → start_run → UPDATE fulfillment_orders.workflow_run_id
        → change_event('orchestration_started')
```

- 禁止：业务服务直接调 `start_run`（绕过 resolve/回填）；禁止 loader 之外写 `workflows`/`task_templates`；禁止编排侧写业务对象状态（D6）。

---

## 6. 实现细化

### 6.1 YAML 结构（L1 真源）

```yaml
version: 1
severity:                       # 多行聚合用（D1 merge_policy）
  wf-fulfill-stock: 10
  wf-fulfill-mto: 20
  wf-fulfill-service: 30
  wf-fulfill-mixed: 40
# merge_policy 语义（§12-1 已定）：整单视为一个 implicit shipment set
#   · 行候选 key 全部一致 → 取之
#   · 不一致 → 取 severity 最大者，并把被提升的行记入 `promoted_lines` 回执
merge_policy: most_restrictive

jeopardy:                        # §12-3 已定：已耗时 / Σ前置时长（阈值可配，不写死代码）
  high_ratio: 1.0                # >100% → high
  medium_ratio: 0.8              # >80%  → medium

channel_defaults:                # F7：属性缺失时的声明式降级（替代代码 if-else）
  delivery: {item_type: stock, delivery_mode: ship}
  pickup:   {item_type: stock, delivery_mode: pickup}
  onsite:   {item_type: service, delivery_mode: onsite}
  remote:   {item_type: service, delivery_mode: remote}

workflows:
  wf-fulfill-stock:
    name: 现货履约
    steps:
      - key: pick
        title: 拣货
        executor: system
        action_id: shipment.pick
        target_object: shipment
        planning: {lead_time_minutes: 120, expected_status: picked, completion_step: pick}
        change: {on_update_action: shipment.pick, on_cancel_action: shipment.reverse}
      - {key: ship,    title: 发运,     executor: system, action_id: shipment.ship,
         target_object: shipment,
         planning: {lead_time_minutes: 240, expected_status: shipped, completion_step: ship}}
      - {key: deliver, title: 交付确认, executor: system, action_id: shipment.deliver,
         target_object: shipment,
         planning: {lead_time_minutes: 1440, expected_status: delivered, completion_step: deliver}}
    branches:
      - {from: pick, to: exception, when: failed}
  # wf-fulfill-mto:      produce → pick → ship → deliver
  # wf-fulfill-service:  dispatch → onsite → confirm → close（human 节点保留 decision_actions）
  # wf-fulfill-mixed:    ship → deliver → install → accept
```

### 6.2 Loader（`fulfillment_templates.py` 降级为薄壳）

保留对外签名 `ensure_templates(data_source, *, created_by='system')` 不变（C1 依赖），内部改为：

```
load_orchestration(schema_dir=None) -> {'version', 'severity', 'merge_policy', 'channel_defaults', 'workflows'}
  → 校验 §6.3
  → build_nodes_edges(workflow_spec)  # 复用 _system/_human/_chain，step_meta 放节点 meta
registry() -> Dict[str, WorkflowSpec]   # 进程内缓存，按 YAML mtime 失效
ensure_templates() → 逐 key publish_workflow(..., meta_kv={'source': 'fulfillment_orchestration.yaml', 'version': 1})
```

### 6.3 加载期校验（失败即 `ORCHESTRATION_TEMPLATE_INVALID`）

1. `steps[].key` 同 workflow 内唯一；
2. `planning.completion_step` ∈ 同 workflow 的 step key；
3. `planning.expected_status` ∈ 目标对象 schema 的状态枚举（D5，读不到则 warn 不阻断）；
4. `branches[].when ∈ ('done','failed','skipped','done_or_skipped')`；
5. `severity` 覆盖 `workflows` 的全部 key（不许多、不许缺）；
6. **`fulfillment_routing_rules.workflow_key ⊆ registry.keys()`**（F2 收敛点，启动时校验一次，命中未知 key → 报错并列出规则 id）。

> 第 6 条替换 v0.1 的「校验 `change.on_*_action` 已注册」—— 该项由 `publish_workflow` 的 `_assert_actions_registered`（E14）原生保证，不重复实现（F8）。

### 6.4 M1 启动流程（`FulfillmentOrchestrationService`）

```python
def start_for_order(self, order_id, *, trigger_kind='fulfillment_create', created_by='system'):
    order = self._load_order(order_id)              # 若已有 workflow_run_id → replayed=True 直接返回
    lines = self._load_lines(order_id)
    key   = self._resolve_key(order)                # 规则表命中 or default；行属性按 merge_policy 聚合
    ensure_templates(self.ds)                       # 幂等
    run   = start_run(self.ds,
                      workflow_key=key.workflow_key,
                      inputs={**self._aggregate_inputs(lines), 'fulfillment_type': order['fulfillment_type']},
                      doc_ref=f'fulfillment_order:{order_id}',
                      trigger_kind=trigger_kind,
                      idempotency_key=f'fulfillment_order:{order_id}',
                      created_by=created_by)
    self._set_run_id(order_id, run['run_id'])       # 唯一写入口（F3）
    self._emit(order_id, 'orchestration_started', {'workflow_key': key.workflow_key,
                                                   'run_id': run['run_id'], 'matched': key.matched})
    return {'order_id': order_id, ...}
```

- `_resolve_key`：`resolve_workflow_key(payload)` 失败（无规则/无 default）→ 用 `channel_defaults` 兜底到 stock/service，`matched='fallback'`；仍失败才抛 `ORCHESTRATION_TEMPLATE_INVALID`。
- `_aggregate_inputs(lines)`：`site_id` 取头；`item_type` 取 `items.item_type`（JOIN `item_id`，只读）；`delivery_mode` 由 `fulfillment_type` 映射（`is_field_service=onsite`）；**`procurement_type` 无业务来源（E19）⇒ 一律 `channel_defaults[fulfillment_type]`**，并在返回值里带 `derived_from: 'channel_defaults'` 供 §7 API 展示，避免被误读为真实采购属性。
- `_load_lines` 返回空（单无行）：允许启动，`inputs` 仅含头字段，`matched='header_only'`（记录可追溯）。

### 6.5 幂等与 rebuild 口径

| 场景 | 行为 |
|---|---|
| 重复建单（唯一索引拦截） | 建单层已拦，不到编排层 |
| 同单再次 `start_for_order`（行追加、人工重试） | 列已有值 → `replayed=True`，不新建 run |
| 列有值但 run 不存在（脏数据） | `start_for_order(force=True)` 重建，日志 warn |
| 列丢失但 run 在（rebuild） | `rebuild_link(order_id)`：按 `idempotency_key='fulfillment_order:<id>'` 反查 run 回填（F3 的 rebuild 口径） |

### 6.6 M2：元数据生效点（都要有实际读取方，否则不写）

| 元数据 | 读取方 | 生效表现 |
|---|---|---|
| `planning.lead_time_minutes` | `orchestration_progress()` | `jeopardy` 与 `expected_finish_at` |
| `planning.expected_status` | `orchestration_progress()` | 任务状态与期望状态比对（只读） |
| `planning.completion_step` | `orchestration_progress()` | `is_complete` 判定 |
| `change.on_update_action` | P1（hold/变更三分支） | 本阶段只落库、不消费（在 §13 明示） |
| `merge_policy` / `severity` | `start_for_order` | 多行聚合选 key |
| `channel_defaults` | `_aggregate_inputs` | 属性缺失降级 |

> §11 DoD 第 5 条据此改写：只对「有读取方」的三项做端到端验证；`change.*` 明确标注「已落库、P1 生效」，不许在验收时假装生效。

---

## 7. API（只做查询与补建，不重算口径）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/fulfillment-orders/<int:order_id>/orchestration` | 返回 `{order_id, workflow_run_id, workflow_key, matched, run_status, current_step, expected_finish_at, jeopardy, steps:[{key, status, started_at, completed_at, lead_time_minutes}]}`；全部字段由 `orchestration_progress()` 单函数产出 |
| POST | `/api/v1/fulfillment-orders/<int:order_id>/orchestration/retry` | 仅在 `workflow_run_id IS NULL` 或 run 缺失时允许；否则 409 `ORCHESTRATION_ALREADY_STARTED` |

- 蓝图 `fulfillment_order_bp`，`url_prefix='/api/v1/fulfillment-orders'`（对齐 `meta/api/work_order_api.py:29-30`）；挂载在 `meta/server.py` 邻近 `work_order_bp` 处（L1213-1216）。
- 历史单（M1 前创建）：`workflow_run_id=null` 时返回 `orchestration_started=false`，**不回填**（§12 R1）。

---

## 8. 实现前必须完成的 6 项验证

| # | 验证 | 方法 | 失败处置 |
|---|---|---|---|
| V1 | ~~行级列~~ → 确认头列 `workflow_run_id` 为 `INTEGER` 而 `workflow_runs.id` 为 hex 字符串 | 读 `v164:42` 与 `workflow_runs` DDL | 类型不匹配则新增 `v542` 改为 `VARCHAR(64)`（`v541` 已被 §12-2 改名占用） |
| V2 | 行创建入口（谁插 `fulfillment_order_lines`、是否批量、是否同事务） | 读 `fulfillment_order_line_service.py` 公开方法 | 决定挂载点：批量末尾 / 逐行后首次 |
| V3 | `start_run` 是否接受 `trigger_kind='fulfillment_create'` | 读 `workflow_engine.start_run` 的 `trigger_kind` 校验 | 改用 `'api'` + `meta.trigger` 标记 |
| V4 | 规则表 `workflow_key` 是否可能指向不存在模板 | 直接 `SELECT DISTINCT workflow_key FROM fulfillment_routing_rules` 对照 registry | 有孤儿则先修数据再上校验 |
| V5 | 头列是否被其他地方写过（越权写风险） | `grep -n "workflow_run_id" meta/` 全仓 | 有他处写 → 先收敛再上单写入口 |
| V6 | M0 等价性 | 迁移前后各跑一次 `ensure_templates`，比对 `workflows`/`task_templates` 全列（除时间戳） | 不等价则不进入 M1 |

---

## 9. 测试矩阵

唯一入口：`python d:\filework\test.py --file meta/tests/service/<file>.py`。

### 9.1 M0（`test_fulfillment_orchestration_metadata.py`）

| # | 用例 | 断言 |
|---|---|---|
| 1 | YAML → 快照等价 | 与迁移前 golden 结构逐字段相等（V6 固化为基础用例） |
| 2 | 幂等 | 二次 `ensure_templates` → `published=False` |
| 3 | 校验拒绝 | `completion_step` 不存在 / `when` 非法 / `severity` 缺 key → `ORCHESTRATION_TEMPLATE_INVALID` |
| 4 | 规则引用完整性 | 规则表含未知 `workflow_key` → 报错并列出规则 id（§6.3-6） |
| 5 | `step_meta` 落库 | `task_templates.meta` 含 `planning.lead_time_minutes` / `change.on_cancel_action` |

### 9.2 M1（`test_fulfillment_orchestration_wiring.py`）

| # | 用例 | 断言 |
|---|---|---|
| 6 | 建单+行 → 启动 | 头列 `workflow_run_id` 非空；run 的 `meta.doc_ref` = `fulfillment_order:<id>`；`trigger_kind` 正确 |
| 7 | 同单重复启动 | run 总数不变；第二次 `replayed=True` |
| 8 | 多行异质（stock+make） | 按 `merge_policy` 选中 `wf-fulfill-mto`（severity 更大），且只产生 1 个 run |
| 9 | 行属性缺失 | `channel_defaults` 降级，`matched='fallback'`，建单不失败 |
| 10 | 无规则且无 default | `ORCHESTRATION_TEMPLATE_INVALID`，事务回滚（头/行均无残留） |
| 11 | 事件 | 每单一条 `orchestration_started` |
| 12 | rebuild | 清空头列后 `rebuild_link` 回填到原 run |

### 9.3 门禁

- **新增**：单写入口断言 —— 全仓 `grep "workflow_run_id"` 的写语句（`UPDATE ... SET workflow_run_id`）只出现在 `fulfillment_orchestration_service.py`（以 lint 测试固化，2 行 AST/文本断言）。
- 既有：`test_service_style_guard.py`（新服务裸 `ds.execute` 基线 0）、`test_layering_contract.py`（服务层不 import flask）、`scripts/lint_tests.py`（测试禁 inline INSERT/UPDATE、禁 `time.sleep`）。
- 回归：`test_fulfillment_routing_start_run.py`、`test_fulfillment_templates.py`（存量 `ACTION_NOT_REGISTERED: shipment.deliver` 单文件问题与本案无关，见 §12 R4）、`test_fulfillment_actions.py`。

---

## 10. 验收标准（DoD）

1. M0 等价性通过（V6），且 YAML 为唯一可编辑真源（`git grep` 确认 `fulfillment_templates.py` 内无步骤字面量）。
2. 建单 → `GET .../orchestration` 返回 `current_step` = 第一步，`workflow_run_id` 可被单表直查命中。
3. 全仓 `workflow_run_id` 写点唯一（§9.3 门禁）。
4. 规则表所有 `workflow_key` 均在 registry 内（启动期校验通过）。
5. `lead_time_minutes` 改 YAML → 重新发布 → `jeopardy` / `expected_finish_at` 随之变化（证明元数据被真实消费，而非只落库）。
6. `change.*` 明确未消费（P1），验收记录中标注，不计入「已完成」。
7. **生产调用点存在**（E20 反证）：`git grep start_for_order` 在 `meta/services/` 或 `meta/api/` **非测试**目录命中 ≥1 处；仅测试引用判为未完成。
8. 研究文档 §12.2 的 P0 两行可勾选，§11.2 判定从「声明有·运行缺」变为「对等」。

---

## 11. 风险与回滚

| # | 风险 | 处置 |
|---|---|---|
| R1 | 存量单无 run | 不回填；`retry` 人工补建；查询接口显式 `orchestration_started=false` |
| R2 | 建单变慢 | `registry` 按 mtime 缓存；`ensure_templates` 幂等短路；每单一次 run 插入 |
| R3 | 规则配错导致建单失败 | 启动期校验 + §9.1-4 用例；配置错误应暴露而非静默 |
| R4 | `test_fulfillment_templates.py` 存量失败误判 | 提交说明与本 spec 双记 |
| R5 | M0 迁移不等价（快照漂移） | V6 前置于 M1；不等价严禁接线 |
| 回滚 | revert 代码 | 副作用仅新增 run/task 行与头列回填值；run 不反向写业务状态（D6），可安全保留 |

---

## 12. 评审决议（2026-12-12 已定；原 4 项待确认 + 1 项新增）

| # | 项 | 决议 | 依据 / 落点 |
|---|---|---|---|
| 1 | `merge_policy` 语义 | 整单视为**implicit shipment set**：行候选 key 全一致则取之；不一致取 `severity` 最大者，并把被提升的行记入 `promoted_lines` | Fusion 官方（[Guidelines for Assigning Orchestration Processes](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26d/faiom/guidelines-for-assigning-orchestration-processes.html)）：shipment set 内**不能**给不同行配不同编排进程，OM 取**组内第一条命中**并忽略后续行规则；同页亦承认同优先级规则结果不确定。故我们用「severity 最大」替代「第一条命中」——语义等价于「整组共用一条」，但消除行序依赖、可审计。落点 §6.1 |
| 2 | `wf-fulfilled-mixed` 拼写 | **立即统一为 `wf-fulfill-mixed`** | 新增 `v541__rename_wf_fulfill_mixed.py`：`UPDATE fulfillment_routing_rules SET workflow_key='wf-fulfill-mixed' WHERE workflow_key='wf-fulfilled-mixed'`（幂等 + `verify` 断言 0 残留）；同步改 4 处代码（`fulfillment_routing_service.py:28`、`fulfillment_templates.py:27`、v164 注释不改，见下）+ 2 处测试；**不删**旧 `workflows` 行（存量 run 的 `definition_snapshot` 自包含，旧 key 只成孤儿定义） |
| 3 | `jeopardy` 口径 | 已耗时 / Σ前置时长；`>100%` high、`>80%` medium；阈值写 YAML `jeopardy:` 段 | §6.1（阈值可配，不写死代码） |
| 4 | 行表 `item_type`/`procurement_type` | **已取证：两列都不存在**（E19）⇒ `channel_defaults` 是常态路径而非兜底 | §2 E19、§4 F7、§6.4 |
| 5 | M1「接线完成」判据 | **采纳硬证据**：`meta/services`/`meta/api` 非测试目录 ≥1 处 `start_for_order` 调用 + 「建单即建 run」端到端用例 | §10 第 7 条（针对 E20「零调用却可宣称完成」） |

**关于 v164 迁移文件**：`v164` 已发布且存量环境已执行，**不得回改**（改历史迁移会造成新老环境不一致）；其中 `wf-fulfilled-mixed` 的种子数据由 `v541` 统一改写。同理 `meta/migrations/` 里旧的字符串只作历史证据保留。

---

## 13. 里程碑与文件清单

| 里程碑 | 内容 | 文件 | 前置 |
|---|---|---|---|
| **M0**（新增） | 声明迁移 + key 归一 + registry + 校验 + golden | 新增 `meta/schemas/fulfillment_orchestration.yaml`；新增 `meta/migrations/v541__rename_wf_fulfill_mixed.py`（§12-2）；改 `fulfillment_templates.py`（薄壳）、`fulfillment_routing_service.py:28`（常量改名）；新增 `test_fulfillment_orchestration_metadata.py`；改 2 处测试字面量 | V6 基线采集 |
| **M1** | 接线 + 单写入口 + API | 新增 `meta/services/fulfillment_orchestration_service.py`、`meta/api/fulfillment_order_api.py`；改 `fulfillment_order_service.py`（或行服务，V2 定）、`fulfillment_routing_service.py`（删常量、加校验）；新增 `test_fulfillment_orchestration_wiring.py` | M0 完成、V1-V5 |
| **M2** | 元数据生效 | `orchestration_progress()` / `jeopardy()` / `merge_policy` 消费；YAML 增 `change` | M1 |
| P1（独立 spec） | 步骤级 hold、欠产容差、shipment advice 等待步、存量 9 个 action id 迁 YAML（F4） | 见 [spec-fulfillment-orchestration-p1-2026-12-12.md](spec-fulfillment-orchestration-p1-2026-12-12.md) | M2 |

**合计**：新增 6 文件（1 YAML、1 服务、1 API、2 测试、1 迁移 `v541`），修改 2-3 文件；`v541` 仅改规则表字符串（不改表结构），不新增列。