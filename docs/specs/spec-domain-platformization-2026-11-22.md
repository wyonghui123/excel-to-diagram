# 领域 BO 业务逻辑平台化 Spec

> 版本：v0.1（2026-11-22）
> 目标：新业务对象（BO）的业务逻辑更薄，尽量由模型声明驱动，Python 只保留真正的领域算法。
> 关联：`spec-sourcing-platformization-2026-11-21.md`（寻源域已验证同一思路）、`declaration_schema.py`（声明白名单唯一写点）。

---

## 0. 范围

**覆盖**：平台通用层（`meta/core`、`meta/api`）与领域服务（`meta/services`）之间的职责边界。

**不覆盖**：行业算法本体（发票三方匹配、序列号追溯、导入导出列映射、行业计价），这些保留 Python。

---

## 1. 背景与目标

当前新增一个单据型 BO，除 YAML 外仍需：

1. 在通用 API 入口写默认值/地址/业务日期推导（`meta/api/bo_api.py`）；
2. 写一个 `*_guard_service.py`；
3. 写一个 `*_actions.py` 并在 `bo_action_registrations.py` 注册；
4. 在服务里手写合计、行号重排、状态判断。

**量化目标（本 spec 验收口径）**：

| 指标 | 现状 | 目标 |
|---|---|---|
| 通用 API 入口中的领域分支 | 5 个函数、约 290 行 | 0 |
| 新增单据 BO 需手写的动作文件 | 1 个（约 150–400 行） | 声明式，Python ≤ 30 行 |
| 声明闸门 ERROR | supplier_negotiation 13 条 | 0 |
| 状态判断散落 | 31 个文件 56 处 | 不强制收敛，但新增对象不再增长 |

---

## 2. 二次分析：现状与修正

### 2.1 平台已有能力（不应重复建设）

| 能力 | 入口 | 说明 |
|---|---|---|
| BO 执行框架 / 拦截器 | `meta/core/bo_framework.py` L237-320 | 统一前值加载、状态迁移校验、约束校验、事务 |
| 声明消费登记 | `meta/core/declaration_consumers.py` L30-125 | 声明键 → 真实消费方，可审计 |
| 声明闸门 | `meta/core/declaration_schema.py` L37-149、`meta/tools/lint_metamodel.py` | 未知键报 ERROR（默认 warn 模式） |
| 取号 | `meta/services/document_number_service.py` L81-158 | 元数据优先，独立事务 |
| 单据流 | `meta/services/doc_flow_service.py` L140-260 | 上游可用量、派生下游 |
| 审批 | `meta/services/approval_task_service.py` L40-166 | 策略/步骤/候选池/SLA |
| 承诺与关单 | `meta/services/commitment_service.py` L23-42 | 同步/释放/关单校验 |
| 过账与冲销 | `meta/core/posting_primitives.py`、`reversal_orchestrator.py` | 原语化 |
| 声明式守卫 | `meta/core/interceptors/declarative_guard_interceptor.py` | `guards:` 已可用（C5） |
| UI 派生 | `meta/core/ui_view_derivation.py` L203-265 | 详情/状态/动作自动派生 |

### 2.2 修正项（相对初版判断）

**修正 1：声明键不是空白。** `_BO_KEYS` 已包含 `actions`、`ui_actions`、`guards`、`states`、`field_policies`、`rules`、`semantics`。真正缺的是 **defaults / computed / validations** 三类语义，以及这些键的消费实现。

**修正 2：领域分支量级上调。** `bo_api.py` 共 5 处领域分支，合计约 290 行（不是 200）：

| 函数 | 行号 | 条件 | 语义 |
|---|---|---|---|
| `_apply_sales_order_defaults` | L269-322 | `object_type == sales_order` | 客户/组织/控制参数/地址/汇率日期 |
| `_apply_vendor_invoice_defaults` | L325-349 | `vendor_invoice` | 供应商 → 付款条件 |
| `_recompute_sales_order_defaults` | L352-416 | 更新且客户/组织变更 | 商务默认值重算 |
| `_recompute_sales_order_address` | L419-486 | 更新且地址触发字段变更 | 收货/收票地址 |
| `_recompute_sales_order_salesperson` | L511-559 | 更新且客户/组织/基准日变更 | 销售员 |

**修正 3：声明闸门已在报错（必须前置修复）。**
对真实 YAML 执行 `validate_declaration`，`supplier_negotiation.yaml` 产出 **13 条 ERROR**：

- `seeds.approval`（TP-27 新增）
- `seeds.types[*].document_role` / `direction`（TP-28）
- `seeds.types[*].numbering`（TP-32）
- `seeds.types[*].description` / `delivery_relevant`（TP-24）

原因：`declaration_schema.KNOWN_KEYS['seeds']` 与 `seeds.type_item` 未同步登记。默认 warn 模式下只告警，enforce 模式下会阻断启动。这是平台化推进中最容易复发的静默漂移，DP-01 必须先修。

**修正 4：动作已有注册机制，不应另造。** `meta/services/bo_action_registrations.py` 已集中注册各 `*_actions.py` 的 handler（例：L227-240 调拨单）。平台化方向是「声明 → 校验/生成注册」，而非新建一套动作引擎。

### 2.3 领域绕过的证据

| 现象 | 证据 |
|---|---|
| 三套结构相似的守卫服务 | `sales_order_guard_service.py`（110KB）、`purchase_contract_guard_service.py`（68KB）、`purchase_order_guard_service.py` |
| 9 个手写动作编排文件 | `customer_invoice_actions.py`、`receipt_actions.py`、`transfer_order_actions.py`、`transfer_shipment_actions.py`、`vendor_invoice_actions.py`、`consignment_*_actions.py`、`fulfillment_action_registrations.py` |
| 状态判断散落 | 31 个服务文件、56 处（`def (reverse|close|release|transition|post)_` 与 `status == '...'`） |
| 超大服务 | `import_export_service.py` 448KB、`customer_invoice_service.py` 187KB、`receipt_service.py` 180KB、`vendor_invoice_match_service.py` 146KB |

---

## 3. 能力契约

约定：所有新声明键默认**零影响**——未声明时行为与现在完全一致；新增键必须同时登记 `declaration_schema` 与 `declaration_consumers`，否则闸门报 ERROR。

### D0 机制层：让声明键自然合规

目标是把"事后 audit"换成"错误写不进去"。按拦截时机分四层：

| 时机 | 机制 | 落点 | 失败表现 |
|---|---|---|---|
| 写 | BO 脚手架只生成合法键（后续 DP-08） | `meta/tools/new_bo.py` | 模板里没有非法键 |
| 存 | 全量闸门 + consumer 覆盖检查 | `meta/tools/declaration_gate.py` | pre-commit 拒绝提交 |
| 跑 | 测试默认 enforce | `meta/tests/conftest.py` | 单测直接红 |
| 跑 | 应用启动自检 | `meta/server.py` `create_app` | 拒绝启动 |
| 查 | `--audit` 兜底 | 现有 CLI | 仅作最后防线 |

**单一真源规则**：白名单中出现的每个键，必须在 `declaration_consumers` 有消费方，
或在 `PLANNED` 显式登记（附原因与 TP 号）。两者都没有 → 门禁失败。

### D1 声明键一致性（前置）

- `KNOWN_KEYS['seeds']` 增补 `approval`。
- `KNOWN_KEYS['seeds.type_item']` 增补 `document_role`、`direction`、`numbering`、`description`、`delivery_relevant`。
- 新增测试：对 `meta/schemas/*.yaml` 全量跑 `validate_declaration`，要求 0 ERROR。
- 消费登记：`seeds.approval` → `seed_declaration` + `seed_generator`；`seeds.type_item.numbering` → `seed_generator._insert_type`。

### D2 defaults（默认值推导）

```yaml
defaults:
  - field: payment_term_id
    from: customer.payment_term_id     # 关联对象路径
    when: [customer_id]                # 触发字段
    only_if_empty: true
  - field: salesperson_id
    from: resolver:salesperson         # 命名解析器（保留 Python 算法）
    when: [customer_id, sales_org_id, business_date]
  - field: ship_to_address_id
    from: strategy:address_default
    when: [customer_id, ship_to_changed]
```

- 新增 `meta/core/defaults_resolver.py`：路径解析、`when` 触发、`only_if_empty`、批量防 N+1。
- `bo_api.py` 的 5 个函数改为调用解析器；无 `defaults` 声明的对象零影响。
- 解析器白名单：`resolver:*` 只能引用已注册项，禁止 YAML 写表达式。

### D3 computed（计算字段与合计）

```yaml
computed:
  - field: total_amount
    expr: sum(lines.amount)
    scope: header
    on: [lines.amount, lines.qty]
```

- 扩展 `meta/services/computation_service.py`，在 BO 写前统一计算。
- 首批只支持 `sum / min / max / count` 与四则运算，不支持任意 Python。
- 未声明 `computed` 的对象行为不变。

### D4 validations（字段级校验）

优先复用已有 `field_policies` 与 `state_field_policies`；只有缺口才新增 `validations:`：

```yaml
validations:
  - field: expected_date
    required_if: {status: [confirmed]}
  - field: qty
    range: {min: 0}
  - field: email
    pattern: '^[^@]+@[^@]+$'
```

- 消费入口：声明式校验拦截器（与 `declarative_guard_interceptor` 同层）。
- 与守卫的边界：`validations` 只做单字段/跨字段校验，不写副作用。

### D5 actions（领域动作声明）

```yaml
actions:
  - name: confirm
    from_states: [draft]
    to_state: confirmed
    guards: [qty_available]
    effects:
      - primitive: commitment.sync
      - primitive: event.emit
        args: {key: transfer_order.confirmed}
```

- 第一阶段（低风险）：声明只做**一致性校验**——YAML 声明的 action 必须能在 `bo_action_registrations` 找到同名 handler，缺失报 ERROR，多出报 WARN。
- 第二阶段：由声明生成 handler 注册，手写实现作为 `resolver:*` 兜底。
- 原语集合复用 `posting_primitives`、`commitment_service`、`approval_task_service`、`doc_flow_service`。

### D6 guards 扩展

- `guards:` 已可用；补充条件类型：`field_non_empty`、`qty_available`、`no_open_downstream`、`period_open`。
- 目标：把 `purchase_order_guard_service` 中的通用 guard 迁移为声明，服务只保留领域特有条件。

---

## 4. 任务拆分

> 每 TP 一个 commit；先跑新增测试，再跑受影响回归；测试入口统一 `python d:\filework\test.py --single <path>`。

### DP-01 机制层：声明键自然合规（必须先做，拆 5 步）

每步独立可验证；A 必须最先完成，否则 enforce 会让存量测试全红。

**DP-01A 补齐白名单（13 ERROR → 0）**
- 文件：`meta/core/declaration_schema.py`
- 改动：`seeds` 增补 `approval`；`seeds.type_item` 增补 `document_role` / `direction` /
  `numbering` / `description` / `delivery_relevant`。
- 验收：对 `supplier_negotiation.yaml` 跑 `validate_declaration`，ERROR 数 0；
  对全部 `meta/schemas/*.yaml` 跑一遍，记录基线。
- 提交：`fix(platform-modeling): DP-01A 补齐 seeds 声明键 [pm-authorized]`

**DP-01B 全量闸门 CLI + 测试**
- 文件：`meta/tools/declaration_gate.py`（新）、`meta/tests/test_declaration_gate_full.py`（新）
- 步骤：
  1. CLI 遍历 `get_yaml_schema_dir()` 下全部 YAML，跑 `validate_declaration`，
     汇总 ERROR 并以退出码 1 失败；非对象配置（如 `hierarchy_a`）自动跳过。
  2. 测试参数化全部 YAML，断言 0 ERROR；新增 YAML 自动纳入，无需补用例。
- 验收：`python -m meta.tools.declaration_gate` 退出码 0；
  `--single meta/tests/test_declaration_gate_full.py` 全绿。
- 提交：`test(platform-modeling): DP-01B 全量声明闸门 [pm-authorized]`

**DP-01C consumer 覆盖检查**
- 文件：`meta/tools/declaration_gate.py`、`meta/tests/test_declaration_gate_full.py`
- 说明：`declaration_consumers` 已有 `unconsumed_keys()` / `PLANNED` / `DOCUMENTATION_ONLY`，
  本步只把它接入门禁，不新建第二套挂账结构。
- 步骤：
  1. `collect_consumer_errors()` 过滤 `PLANNED` 后返回未登记消费者的键路径。
  2. `declaration_gate.main()` 汇总该检查，非空即退出码 1。
  3. 测试覆盖：正常为空；monkeypatch 删 `seeds` 映射后必须点名 `seeds.approval`。
- 验收：`python -m meta.tools.declaration_gate` 退出码 0；单测全绿。
- 提交：`feat(platform-modeling): DP-01C consumer 覆盖门禁 [pm-authorized]`

**DP-01D 默认 enforce + 启动自检**
- 文件：`meta/tests/conftest.py`、`meta/server.py`、`meta/tests/test_declaration_gate.py`
- 步骤：
  1. `conftest.py` 在 `apply_early_flags()` 后 `os.environ.setdefault('METADATA_CONTRACT', 'enforce')`。
  2. `create_app()` 末尾调用声明闸门（复用 DP-01B 的汇总函数），
     开关 `DECLARATION_GATE_ON_START=1` 默认开，`0` 可临时关闭。
- 验收：故意在临时 YAML 写未知键 → 测试红、启动抛错；删除后恢复。
- 风险：必须在 DP-01A/B 之后做，否则存量脏键会阻断。
- 提交：`feat(platform-modeling): DP-01D 声明闸门默认 enforce [pm-authorized]`

**DP-01E pre-commit 门禁**
- 文件：`.pre-commit-config.yaml`
- 改动：新增 hook，`files` 匹配 `meta/schemas/**.yaml` 与
  `meta/core/declaration_(schema|consumers)\.py`，`entry: python -m meta.tools.declaration_gate`，
  `pass_filenames: false`。
- 验收：改一个 YAML 加未知键 → `pre-commit run declaration-gate` 退出码 1。
- 提交：`chore(platform-modeling): DP-01E 声明闸门接入 pre-commit [pm-authorized]`

### DP-08 BO 脚手架（机制层的"写"入口）

- 文件：`meta/tools/new_bo.py`（新）
- 作用：按 `--id/--name/--kind` 生成 YAML 骨架（合法键）、空迁移、测试骨架。
- 约束：骨架只包含已登记的键；生成后 `declaration_gate` 必须 0 失败。
- 验收：生成一个新 BO → gate 通过 → 删掉生成物。

### DP-02 defaults 声明与解析器

- 文件：`meta/core/defaults_resolver.py`（新）、`meta/core/declaration_schema.py`、`meta/core/declaration_consumers.py`、`meta/tests/test_defaults_resolver.py`
- 步骤：实现路径/resolver/strategy 三类来源；`when` 触发；`only_if_empty`；批量读取防 N+1。
- 验收：新增测试覆盖 3 类来源 + 未声明零影响。

### DP-03 bo_api 去领域化

- 文件：`meta/api/bo_api.py`、`meta/schemas/sales_order.yaml`、`meta/schemas/vendor_invoice.yaml`、回归测试
- 步骤：5 个函数改为声明 + 解析器调用；删除领域分支。
- 验收：test_sales_order*、test_vendor_invoice* 全绿；`bo_api.py` 中 `object_type == 'sales_order'` 计数为 0。
- 回滚：保留原函数为 `legacy` 开关，单环境先验证再删。

### DP-04 computed 声明

- 文件：`meta/services/computation_service.py`、`meta/core/bo_framework.py`、`meta/tests/test_computed_fields.py`
- 试点：`sales_order.total_amount` 表头合计。
- 验收：合计与手写结果一致；未声明对象零影响。

### DP-05 validations 声明

- 文件：新增声明式校验拦截器、`meta/core/declaration_schema.py`、`meta/tests/test_declarative_validation.py`
- 试点：`purchase_order.expected_date` 的 `required_if`。
- 验收：命中与不命中各 1 例；越权绕过路径为 0（API + BO 双入口）。

### DP-06 guards 迁移试点

- 文件：`meta/schemas/purchase_order.yaml`、`meta/services/purchase_order_guard_service.py`
- 步骤：迁移 1 个通用 guard，服务保留特有条件。
- 验收：原有用例全绿；guard 服务行数下降。

### DP-07 actions 声明一致性校验

- 文件：`meta/core/declaration_schema.py`、`meta/services/bo_action_registrations.py`、`meta/tests/test_action_declaration.py`
- 步骤：声明 ↔ 注册表双向校验（缺失 ERROR / 多出 WARN）。
- 验收：transfer_order 声明 1 个动作通过；故意删 handler 报 ERROR。

---

## 5. 不做什么

1. 不把发票匹配、序列号追溯、导入导出列映射迁入声明。
2. 不允许 YAML 出现任意表达式/Python 代码；`resolver:*` 必须白名单。
3. 不重写 `bo_framework` 执行链，只在其前后挂接解析器/计算/校验。
4. 不删除存量 `*_actions.py`，先做声明一致性，再逐对象迁移。

---

## 6. 风险与二次检查清单

| 风险 | 缓解 |
|---|---|
| 声明键漂移复发（DP-01 的根因） | 全量 schema 闸门测试进 CI；新增键必须同时登记 schema + consumers |
| defaults 关联读取导致 N+1 | 解析器批量接口 + 单测断言查询次数 |
| computed 覆盖用户手改值 | `only_if_empty` 语义 + 变更前值比较 |
| actions 声明与手写实现不一致 | 第一阶段只做校验，不生成 |
| 平台入口迁移引入回归 | 保留 legacy 开关一个版本 |

二次检查清单（每 TP 收尾）：

1. 新声明键是否同时进了 `KNOWN_KEYS` 与 `declaration_consumers`？
2. 未声明该键的存量对象是否行为不变？
3. 是否有测试覆盖"声明缺失 → 零影响"？
4. 领域分支计数是否真的下降（grep 计数）？
5. 是否有 `python d:\filework\test.py --single` 之外的验证命令？

---

## 7. 完成定义

- DP-01~DP-05 完成：`bo_api.py` 领域分支 0、defaults/computed/validations 三类声明可用、全量 schema 0 ERROR。
- DP-06~DP-07 完成：至少 1 个 guard 与 1 个 action 由声明驱动并通过回归。
- 新建单据 BO 的 Python 增量 ≤ 30 行（不含领域算法）。
