# Spec: 业务规则收敛 —— 把近一周新增的守卫/状态机/上限判定搬进规则模型

> 版本: v0.2（草案，2026-11-20，扩到一周窗口）
> 状态: 待评审（未实现）
> 上游: [spec-rule-model-2026-11-10.md](./spec-rule-model-2026-11-10.md)（五层模型）、
>       [spec-rule-model-platform-expansion-2026-11-18.md](./spec-rule-model-platform-expansion-2026-11-18.md)（横向域扩展）、
>       [spec-state-machine-2026-11-17.md](./spec-state-machine-2026-11-17.md)（通用写入口迁移边强制）
> 定位: 纵向收敛。把 2026-11-13 ~ 11-20 一周开发中新增的**同构判定**从服务层代码搬进规则模型，
>       只做「判定」的声明化，不接管事务编排与领域计算。
> 范围说明: 通知/集成/运维告警域已由 platform-expansion 覆盖，本 spec 不重复。

---

## 1. 背景与目标

### 1.1 问题

近三天（2026-11-18 起）共 155 个提交，新增业务错误码 36 个（`rule='...'`），其中：

| 现象 | 证据 |
|---|---|
| 同一状态机语义两套实现 | 声明式：`meta/core/state_machine_guard.py:26` 消费 YAML `rules: state_transition`；硬编码：[purchase_order_guard_service.py:59](../meta/services/purchase_order_guard_service.py#L59)、[change_request_service.py:25](../meta/services/change_request_service.py#L25)、[configuration_guard_service.py:39](../meta/services/configuration_guard_service.py#L39)、[shipment_service.py:258](../meta/services/shipment_service.py#L258) |
| 四类寄售守卫全是「对象+条件+BLOCK」 | [consignment_guard_interceptor.py](../meta/core/interceptors/consignment_guard_interceptor.py)：头供应商 / 行白名单 / Owner 一致 / 发票锚点 |
| 数量上限判定散落在服务里 | `RV_RECEIVE_EXCEEDED`、`RV_RETURN_OVER_LIMIT`、`RV_QTY_INVALID`（receipt_service 内 45 处 `rule='...'` 判定）、[purchase_order_guard_service.py:615](../meta/services/purchase_order_guard_service.py#L615) 计划承诺量下限 |
| 锚点互斥三处同构 | 寄售 `CONSIGN_ANCHOR_INVALID`、退货 `RV_MIXED_SOURCE`、ISO `PAIR_ANCHOR_MISMATCH` |
| 权限码要手工补 | [v324__consignment_permissions_fill.py](../meta/migrations/v324__consignment_permissions_fill.py)：v323 漏种 3 条 `{bo}:{action}` |

额外 4 天（2026-11-13 ~ 11-17，133 提交）暴露出更大体量的同类问题：

| 现象 | 证据 |
|---|---|
| 合同守卫把 14+11 条规则写进一个服务 | [sales_contract_guard_service.py:177-832](../meta/services/sales_contract_guard_service.py#L177-L832)：`G-1`~`G-14`、`C-R2`~`C-R11`，共 43 处 `rule='...'` |
| 采购合同同构，且阈值写成常量 | [purchase_contract_guard_service.py:171-670](../meta/services/purchase_contract_guard_service.py#L171-L670)：`G-PC-1`~`G-PC-16`、`C-PC-1`~`C-PC-18`，60+ 处判定；`pc_over_release_mode`/`pc_approval_threshold`/`_QTY_EPSILON` 为模块常量 |
| 报价守卫的阈值已进参数表，判定仍在代码 | [sales_quotation_guard_service.py:76,316-443](../meta/services/sales_quotation_guard_service.py#L316-L443)；v299 已种 5 条 `quote_*` 参数 |
| 字段状态锁已存在声明机制却未使用 | 报价 `STATUS_*`/`LINE_LOCKED_STATUSES`/`IMMUTABLE_AFTER_DRAFT`（guard_service:29-51）、采购合同同构；而 `state_field_policies` 已在 [purchase_order.yaml](../meta/schemas/purchase_order.yaml) 使用 |
| 任务状态机三张硬编码表 | `task_state_machine.py:32 TERMINAL_STATES`、`:89 TRANSITIONS`、`:215 GUARDS` |
| 成功范式（可复制） | `5098ebfe` 删除「对象类型→池」硬编码分派，改为 `POOLS_BY_SOURCE_BO` 注册表 |

结果：规则语义有第二真源，重构时静默丢失（`185c3df1` 恢复的 R-VI-54 即此类事故），且无法在规则目录/explain 中被发现。

### 1.2 目标

1. 用既有四判据（条件分支 / 处置动作 / explain 与治理 / 业务频改）逐项裁决，输出「进/不进规则模型」清单；
2. 给出可直接落库的 YAML 声明草案与加载器/执行器增量契约；
3. 分四期实施，每期有行为等价验收，允许单独回滚；
4. 收敛后，规则错误码仍保持 `rule` 字符串稳定（不破坏前端与测试）。

### 1.3 非目标

- 不新建第二套求值器或条件编辑器；
- 不把事务编排、金额计算、库存段成对写入规则化；
- 不支持窗口函数/跨事件聚合（`EXISTS`/`SUM(edge)` 两个白名单原子除外，见 §4.2）；
- 不改租户谓词注入、raw SQL 守卫等框架不变量；
- 不改权限模型，只做「动作注册 → 权限码」自动派生（§4.4）。

---

## 2. 判据与落位决策

### 2.1 四判据（沿用上游 §2.1）

一条规则四项全中才进规则模型；缺任一项降级为静态元数据、框架契约或机制。

### 2.2 三落位，禁止混用

| 落位 | 承载内容 | 真源 | 消费点 |
|---|---|---|---|
| YAML `rules:` | 对象内在判定：状态迁移、字段/锚点互斥、单对象数量上下限 | 元数据 | `rule_executor` / `state_machine_guard` |
| `control_parameters` | 阈值、开关、容差（按 org / doc_type / line_type 维度） | DB 表 | 规则中只引用参数 key，不写死数值 |
| `doc_flow_rule` | 跨单据占用与量池（源→目标） | DB 表 | `doc_flow_schema` / 守卫读边 |

禁止：把阈值写进 `rules.rule` 表达式；把跨单据聚合写进 YAML 表达式而不登记边；把权限/枚举当成规则实例。

---

## 3. 现状盘点与裁决

| # | 候选 | 裁决 | 落位 | 理由 |
|---|---|---|---|---|
| 1 | 状态迁移（PO/CR/config/shipment 4 处硬编码） | **进** | YAML `state_transition` | 纯判定、已有声明式实现、同构重复 |
| 2 | 寄售 4 类守卫 | **进** | YAML `validation` | 对象+条件+BLOCK，字段级可表达 |
| 3 | 发票/退货/ISO 锚点互斥 | **进**（需新类型） | YAML `anchor_policy` | 三处同构，需跨字段/跨头上下文 |
| 4 | 收货/退货/计划量上限 | **进**（需新类型） | YAML `quantity_limit` + 参数 | 判定 + 容差参数，服务层重复 |
| 5 | `*_DISABLED` / `identity_mode` 开关 | **进** | `validation` + `control_parameters` | 已有参数模型，只缺声明 |
| 6 | 前置事实（未过账不可发货等） | **二期进** | `validation` + `EXISTS` 原子 | 需补谓词原子 |
| 7 | 反向边占用（R-VI-54） | **二期进** | `validation` + `edge_consumed` 原子 | 需补聚合原子 + 读边统一 |
| 8 | 销售合同 `G-1`~`G-14` / `C-R2`~`C-R11`（43 处） | **分层进** | `validation` / `quantity_limit` / `state_field_policies` | 日期、行归属、数量释放、字段锁可声明；审批人校验归审批轴 |
| 9 | 采购合同 `G-PC-1`~`G-PC-16` / `C-PC-1`~`C-PC-18`（60+ 处） | **分层进** | 同上 | 与销售合同同构；常量阈值迁 `control_parameters` |
| 10 | 报价守卫 `SQ_ERR_*` + v299 五参数 | **进** | `validation` + `quantity_limit` + 参数 | 阈值已在参数表，判定仍在代码 |
| 11 | 字段状态锁（`STATUS_*` / `LINE_LOCKED_STATUSES` / `IMMUTABLE_AFTER_DRAFT`） | **复用现有** | YAML `state_field_policies` | 机制已存在（`purchase_order.yaml` 已用），不新增规则类型 |
| 12 | 任务状态机 `TERMINAL_STATES` / `TRANSITIONS` / `GUARDS` | **部分进** | `state_transition` + `trigger` | 迁移边与纯前置判定可声明；分派/通知副作用不进 |
| 13 | 汇率/税率/税码必填类（`exchange_rate_frozen`、`VI_TAX_RATE_REQUIRED`） | **进** | YAML `validation` | 单字段条件判定 |
| 14 | 金额重算 `AMOUNT_RECALC_*`、价格阶梯计算 | **不进** | 服务层 | 多步计算 + 回溯，无处置分支 |
| 15 | 审批门限与审批链 | 复用现有 | `approval_policies` | 已有规则表，不新增机制 |
| 16 | 结算生成/红冲、价格快照、段转移 | **不进** | 服务层 | 多步事务 + 领域计算 |
| 17 | 权限码、错误码枚举 | **不进**（改为派生） | 动作注册表 | 手工补码是缺陷来源 |
| 18 | 租户谓词 / raw SQL 守卫 | **不进** | 框架 | 安全不变量 |

---

## 4. 规则模型增量契约

### 4.1 复用（零改动）

- `type: state_transition`：字段 `action_ref / state_field / from_states / to_state / triggers`，消费于 `state_machine_guard`，错误码 `STATE_MACHINE_VIOLATION`；
- `type: validation`：字段 `scope / rule / message / severity / priority`，表达式支持 `eq / ne / in / between / like / null` 与 `and / or / not`（`rule_predicate.py`）；
- `constraint`：`keys[].parameter + metric + severity`，已能引用控制参数（参考 [inventory_count_line.yaml:343](../meta/schemas/inventory_count_line.yaml#L343)）。

### 4.2 新增谓词原子（二期）

在规则表达式白名单中增加两个**原子**。实施时确认 `rule_predicate.py` 只是纯字段比较引擎、没有函数扩展点，原子实际挂在 `rule_executor` 的 `SafeExpressionEvaluator` / `FormulaFunctionRegistry` 上（`meta/core/rule_atoms.py`）：

```
exists('<object_id>', {field: value, ...})                    -- 返回 boolean
edge_consumed('<source_bo>', <key_field>, <key_value>, '<pool>')  -- 返回 number
```

约束：
1. `object_id` 必须在 `registry` 注册（支持表名反查）且非系统表；`field` 必须属于该对象；`pool` 必须在 `POOLS_BY_SOURCE_BO` 中登记——**复用现有注册表，不新建 allowlist 文件**；
2. 值走参数绑定，租户谓词统一走 `apply_tenant_scope`（含 `LIMIT` 前的插入位置处理）；
3. 求值期缺少 `data_source` 直接报错（fail-closed），不返回 null 静默通过；
4. `explain` 输出 `{atom, args, result, object_id}`，禁止回显 SQL；
5. `key_field != 'id'` 时先按对象字段反查行 id 再聚合；`edge_consumed` 复用 `vendor_invoice_match_service._consumed_qty`（读 `v_doc_flow_consumed_qty`），**不重写聚合 SQL**；
6. 已知限制：`doc_flow_edges` 与视图无 `tenant_id`，隔离依赖源业务行 id；原子参数的加载期校验尚未接入，错误在求值期暴露。

### 4.3 新增规则类型

**`anchor_policy`**（承载 #3）

```yaml
- id: consignment_invoice_line_anchor
  name: 寄售发票行必须锚定结算行
  type: anchor_policy
  scope: object
  header_context: vendor_invoice          # 读取头字段作为条件上下文
  required_field: consignment_settlement_line_id
  required_when: "header.match_mode == 'consignment_based'"
  forbidden_fields: [receipt_line_id, receipt_schedule_id, shipment_line_id]
  resolution: single                      # single | any_of
  message: 寄售发票行只能锚定寄售结算行
  severity: error
  priority: 100
```

加载期校验：`required_field` 与 `forbidden_fields` 必须是本对象真实字段；`resolution=single` 时互相排斥字段不得同时非空。执行期产出统一错误码 `ANCHOR_POLICY_VIOLATED`，并在 `params.rule_id` 回填原业务码（迁移期保留 `CONSIGN_ANCHOR_INVALID` 等旧码）。

**`quantity_limit`**（承载 #4）

```yaml
- id: receipt_over_receive
  name: 收货数量不得超过计划剩余可收
  type: quantity_limit
  scope: line
  edge: {source_bo: purchase_order_schedule, pool: receipt}
  measure: {increment: received_qty, cap: schedule_qty, used: edge_consumed}
  tolerance_parameter: vi_qty_tolerance_receipt
  message: 收货数量超过计划剩余可收量
  severity: error
  priority: 100
```

加载期校验：`edge.source_bo` 必须已登记于 `POOLS_BY_SOURCE_BO`、`pool` 合法（`validate_pool_registry`）；`tolerance_parameter` 必须存在于 `control_parameter_defs`。执行期：`used + increment > cap * (1 + tol)` 即命中，错误码 `QUANTITY_LIMIT_EXCEEDED`，`params` 带 `used/cap/tolerance`。

对标补充（见 §9）：
- `tolerance_scope: [org, doc_type, line_type, party, item]`，按最具体维度取值（SAP 容差键 / Oracle 供应商站点容差 / NetSuite 物料-供应商容差）；
- `disposition: block | warn`，`warn` 走既有 `WARN_ACK` 动作，不新增处置类型；
- `increase` 允许为负（退货/红冲），负数时校验下限而不是上限。

### 4.4 权限码派生（不做规则引擎）

动作注册时由 `{bo}:{action}` 自动生成 `permissions` 行（迁移期一次性回填 + 启动期校验），新增契约测试：`registry 动作集合 == permissions 中该 BO 的 action 集合`。v324 类的手工补码迁移不再出现。

### 4.5 规则生命周期（R5，对标补充）

现状核对：DB 侧规则配置已有 **draft / publish / rollback / history / validate**（[rule_config_publish_service.py](../meta/services/rule_config_publish_service.py)），YAML 侧规则只有 git 版本。相对头部规则平台（DMN 引擎、IBM ODM、SAP BRFplus），仍缺四项：

1. `effective_from / effective_to`：按业务日期取生效版本（DB 配置与 YAML 规则都要有）；
2. `dry_run`：用历史单据试算，输出命中/未命中与差异，不写库（现有 `validate` 只校验声明合法性）；
3. `hit_policy`：同对象多规则命中时的裁决方式（`first` 默认 / `collect` 汇总告警 / `unique` 冲突即报错），避免仅靠 `priority` 隐式排序；
4. 变更审计统一：DB 规则已有 history，YAML 规则发布后也需落同一张变更表，否则「谁改的规则」分两处查。

落位：`version/effective_*` 进 `rules:` 声明与规则目录表；`hit_policy` 进规则集（同一 `scope+object`）级配置；`dry_run` 只做只读接口，不新增路由时挂在规则目录服务下。

### 4.6 字段策略：现状核对与合并语法（R2 决策）

现状核对（修正上一版判断）：
- 三态**已存在**：`yaml_loader.py:3282` 校验 `hidden/required/readonly` 三个键，`field_policy_engine.py:181` 按状态读取，`is_field_visible/required` 均已消费；
- 真正的缺口是**两套顶层声明 + 优先级倒置**：`state_field_policies`（状态×字段）与 `field_policies`（角色×字段）都挂在 `MetaObject`（`models.py:1348`），引擎在 `field_policy_engine.py:233-236/275-278/297-300` **先判角色策略并短路**，之后才看状态矩阵；
- 后果：角色策略里写 `value: true` 可以**放松**状态锁（如 `confirmed` 只读的字段被角色放回可编辑）。现有 YAML 都用 `value: false`，所以尚未出事，但这是不变量漏洞。

三个方案：

| 方案 | 做法 | 优点 | 代价 |
|---|---|---|---|
| A 立即合并语法 | 废弃 `state_field_policies`，全部改 `field_policies` + `when` | 长期最干净 | 需改全部存量 YAML，回归面大 |
| B 只加互斥校验 | 保留两键，加载期禁止同字段同动作双写 | 成本最低 | 双心智模型仍在，优先级漏洞不修 |
| **C 归一 + 限制性合并（推荐）** | 两键在加载期归一为同一运行时模型；`state_field_policies` 视为语法糖；角色只能收紧不能放松 | 不改存量 YAML 即得单一运行时真源；修掉漏洞；可渐进迁移 | 需要改引擎判定与归一器 |

推荐 C 的具体形态：

```yaml
field_policies:
  - id: exchange_rate_locked_when_confirmed
    fields: [exchange_rate, exchange_rate_type]
    when: {state: [confirmed, closed]}
    effect: readonly            # readonly | hidden | required

  - id: gross_amount_hidden_for_viewer
    fields: [gross_amount]
    when: {role: [viewer]}
    effect: hidden
```

归一规则（加载期，`state_field_policies` 自动展开为等价条目，行为不变）：
1. `confirmed.readonly: [...]` → `when.state=[confirmed], effect=readonly`；
2. `closed.hidden: [...]` → `when.state=[closed], effect=hidden`；
3. 同一 `fields + when` 同时命中 `hidden` 与 `required` → 加载期报错（隐藏的不可能必填）；
4. 同一 `fields + when` 同时命中 `hidden` 与 `readonly` → 保留 `hidden`（更严格）。

判定顺序改为「限制性合并」：
- `hidden` > `readonly` > `required` > 定义默认；
- 角色策略只在「比状态矩阵更严格」时生效；更宽松的角色声明被忽略并告警；
- 若业务确实需要放开，必须显式写 `allow_override: true`，并在规则目录可见（避免隐式绕过）。

迁移三步：
1. 加归一器 + 限制性合并 + 冲突校验，YAML 不动（等价测试先行）；
2. 支持新语法，`state_field_policies` 标记 deprecated 并输出告警；
3. 脚本批量改写剩余 YAML，删除旧键与旧分支。

### 4.7 规则中心改版：外部契约只读索引（方案 C 第二半）

**目标与边界**：规则中心只承担「可观测」——让服务层执行、引擎不执行的契约（`reverse_policy` 的 `limit`）在目录中可见、可 explain、可追溯来源；**不承担第二写入口**，不给编辑/发布/回滚动作。

现状（2026-11-21 核对）：

| 层 | 事实 |
|---|---|
| 视图声明 | `meta/schemas/rule_center_view.yaml` 声明 11 个 `sources` + 13 个 `tabs`，页签自带 `columns/filters/actions` |
| 前端 | `RuleCenterPage.vue` 按声明渲染，仅 `kind`（simulate/trace/holds/health/approval_policy）走专用面板，普通页签零硬编码 |
| 新类型 | `anchor_policy` / `quantity_limit` 的 `catalog_group=validation`，已自动落入「校验与默认值」页签 |
| 生命周期 | `validation` 页签已声明 `version/effective_from/effective_to/priority/disposition/hit_policy/order_by` |
| 缺口 | ① `reverse_policy` 契约不可见；② `dry_run` 无列；③ task 迁移守卫不可见；④ `rule_type` 过滤项可能未收录新类型 |

**设计**

1. `reverse_contract` 只读来源
   - 适配器读 `reverse_policy_service.load_reverse_policies()`，映射为统一行形状；
   - `rule_key = "reverse:<contract_id>"`（独立键空间，测试断言全表 `rule_key` 唯一）；
   - 强制 `source=reverse_contract`（来源枚举，供页签/筛选使用）、`configurable=false`、`publishable=false`；契约执行方写在 `detail.executor`（`service:reverse_policy_service`）以示与引擎规则的差别；
   - 仅提供 `detail` 与 `view_source`（指向 `meta/seeds/reverse_policy.yaml`）。
2. 页签与列
   - 新页签 `reverse_contract`：`columns=[rule_key, name, scope_bo, rule_type, factors, status]`（只取 `_descriptor` 保证存在的字段，避免依赖前端从 `detail` 取列），`filters=[scope_bo, status, keyword]`；契约细节（`mode / limit_source / basis / group_by / executor`）放在 `detail`；
   - 「校验与默认值」补 `dry_run` 列（已落地）；`guards` 列暂缓——迁移守卫挂在 `transitions` 而非 `rules`，当前目录不返回 transition 行，加了会恒为空列。
3. 模拟范围
   - `simulate` 只服务「按参数代码 / 行类型」的候选规则，`reverse_contract` 不提供试算入口（避免「模拟通过但实际不可编辑」的错觉）；若将来要模拟，必须与 `reverse_policy` 的编辑通道一起设计。
4. 诊断信息
   - `detail` 返回来源文件与 `limit.source` 词表解释，便于排障时区分「服务层执行」与「引擎执行」。

**行业对标确认（2026-11-21）**

| 产品 | 做法 | 对本设计的含义 |
|---|---|---|
| SAP BRFplus | Rules Repository 是版本化的中央规则库，规则以对象形式集中存储与维护 | 目录应从仓库同源派生，而不是另建台账 |
| FICO Blaze Advisor | 集中式规则仓库 + 决策服务独立部署，规则更新无需重启应用 | 「目录」与「执行」解耦，目录可见不等于目录可写 |
| DMN / Red Hat Decision Manager | 决策服务封装逻辑供调用方复用，调用方引用而非复制模型 | 外部契约应以引用形式出现在目录，禁止复制成第二份 |

结论：**目录联邦化 + 单一写入口**是头部产品的共同做法，与「只读索引」一致；差异只在它们通常还有配套的版本与生效期视图，我们在 §4.5 已覆盖。

**实施与验收**

| 步 | 改动 | 验收 |
|---|---|---|
| S1 | `rule_center_view.yaml` 加 source + tab + 列；`rule_center_service` 加只读适配器 | API 返回新页签；契约行 `configurable=false`；契约数 ≥ 现有 YAML 条目数 |
| S2 | 补 `dry_run` / `guards` 列 | 两条规则可取值，空值不报错 |
| S3 | `test_rule_center_api`：页签断言改为「包含某页签」而非精确数量；新增「只读」「无编辑动作」「rule_key 唯一」断言 | 全绿 |
| S4 | 本文档与本节的边界记录 | 评审通过 |

**风险**

| 风险 | 对策 |
|---|---|
| 页签数量断言再次过期（已发生 11→13） | 断言集合包含关系，期望值集中一处常量 |
| `sources` 未注册导致视图加载失败 | 适配器与 YAML 同提交，先注册 source 再加 tab |
| 用户误以为可编辑 | `source/configurable/status` 三重标记 + `view_source` |
| 规则键冲突 | `reverse:` 前缀 + 唯一性测试 |

**开放项**：17. `reverse_contract` 是否需要「按组织覆盖 limit」的编辑通道（若需要，应扩展 `reverse_policy` 的 DB 化与版本，而不是把它搬进 schema 规则，见 §4.7 第 3 条）。

---

## 5. 逐项细化

### 5.1 R1 状态迁移收敛（最高优先）

对象与替换点：

| 对象 | 现实现 | 目标 |
|---|---|---|
| purchase_order | `_STATUS_TRANSITIONS` | YAML `state_transition`（5 态 4 边） |
| change_request | 服务内字典 | YAML |
| configuration_object | 服务内字典 | YAML |
| delivery / shipment | `allowed_from` | YAML（与 `delivery/lifecycle.py` 里程碑并存，状态边只表达 header 状态） |

步骤：
1. 在四个 YAML 补 `rules:` 边，字段与寄售样例一致；
2. 服务层删除字典，改为调用 `state_machine_guard.check_declared_state_transition(meta_object, old_record, changes)`；
3. 过渡期开关 `control_parameters.state_machine_source = yaml|code`（默认 `yaml`），保留一个版本；
4. 等价验收：对每个对象生成「from × to」全矩阵，比较旧字典与 YAML 边集合完全一致后，才删除旧字典。

非目标：不迁移行内状态（如收货行质检状态），只迁 header 状态。

实施记录（2026-11-20）：
- PO / change_request / configuration / shipment 的字典已删除，统一走 `check_declared_state_transition`，错误码保持原样（`PO_STATUS_TRANSITION_INVALID` / `INVALID_TRANSITION` / `configuration_status_transition_invalid` / `DN_STATE_INVALID`）。
- 一处**有意收紧**：PO 旧字典允许 `submitted → cancelled`，但 YAML 与 `test_purchase_order_schema.py:84` 都只声明 `[draft, confirmed]`。已按 YAML 为准（挂起中的订单只能经驳回/撤回回 draft 再取消），无服务调用方使用旧边。
- change_request 的 YAML 比旧字典多 3 条边（其他动作已声明），属既有声明补全，非本次新增语义。
- shipment 的 `allowed_from` 保留：里程碑重复触发的物理语义无法用「同值放行」表达。

### 5.2 R2 寄售守卫声明化

四条规则直接落到 `vendor_invoice` / `consignment_consumption` / `purchase_order` / `purchase_order_line` 的 `rules:`：

| 现守卫 | 目标规则 | 错误码 |
|---|---|---|
| 寄售头必须有有效供应商 | `validation`：`document_type.category == 'consignment' → supplier 非空` | 保留 `CONSIGN_INVALID` |
| 行物料须开白名单 | `validation` + `exists('items', consignment_enabled = 1)` | 保留 `CONSIGN_ITEM_NOT_ENABLED` |
| 消耗头供应商 = 来源 PO | `validation`：`supplier_party_id == edge_source('purchase_order').supplier_party_id`（R4 原子）或过渡期保留服务校验 | `CONSIGN_OWNER_MISMATCH` |
| 发票只锚结算行 | `anchor_policy`（§4.3） | `CONSIGN_ANCHOR_INVALID` |

`consignment_guard_interceptor.py` 保留为**薄适配器**：只做 `context.meta_object.id` 到规则集的映射，判定全部交给规则执行器。验收：现有 6 条守卫测试无需修改即通过。

### 5.3 R3 数量上限

| 场景 | 规则 | 参数 |
|---|---|---|
| 收货超量 | `quantity_limit`（edge=receipt，cap=schedule_qty） | `vi_qty_tolerance_receipt` |
| 退货超限 | `quantity_limit`（edge=return_receipt，cap=原单已收） | `vi_qty_tolerance_return`（新增默认 0） |
| 计划承诺量下限 | `quantity_limit`（increase 方向） | 无容差 |
| 寄售匹配容差 | 保持 `vendor_invoice_match_service` 现状（匹配不是写前判定） | — |

验收：receipt/return 相关 36 个业务码中，数量类命中路径必须产生**同一 `rule` 字符串**；新增一条「容差参数变更后行为随之变化」的参数化用例。

### 5.4 R3 开关与禁用

`RV_MODE_DISABLED` / `RV_CONTRACT_DISABLED` / `inventory.consignment_identity_mode` 改为：`validation` 规则 + `control_parameters` 引用；加载期校验参数 key 存在，运行期解释结果带参数原值。

### 5.5 合同守卫分层收敛（R2 扩展）

销售合同 43 处、采购合同 60+ 处 `rule='...'`，按判定性质拆四层，**不整体搬进表达式**：

| 层 | 规则码示例 | 落位 | 说明 |
|---|---|---|---|
| 字段只读/不可变 | `C-PC-1`（编号）、`C-PC-3`、报价 `IMMUTABLE_AFTER_DRAFT` | `state_field_policies.readonly` | 已有机制，按状态声明字段清单 |
| 日期/区间 | `C-R2`、`C-R7`、`C-PC-2`、`C-PC-7` | `validation` | `from <= to` 类字段比较 |
| 行归属/期次一致性 | `G-10`、`G-PC-10` | `validation` | 单表内字段组合 |
| 数量释放超限 | `G-1`、`G-7`、`C-PC-16`（金额上限） | `quantity_limit` | 边 = 合同释放池；金额上限用同一类型（measure 换成金额） |
| 审批状态/审批人 | `C-R5`、`C-PC-5` | 审批轴 | 先例：`9f2327dc` 删重复、`f92f5e33` 撤回状态守卫改审批轴 |
| 价格/税率表引用 | `G-12`、`G-14`、`C-PC-18` | `validation` + `exists`（R4） | 二期随谓词原子上线 |

草案（数量释放超限）：

```yaml
- id: sales_contract_over_release
  name: 合同行释放量不得超过合同量
  type: quantity_limit
  scope: line
  edge: {source_bo: sales_contract_line, pool: order_release}
  measure: {increment: release_qty, cap: contract_qty, used: edge_consumed}
  tolerance_parameter: null
  message: 合同行释放量超过合同数量
  severity: error
  priority: 100
```

模块常量 `pc_over_release_mode` / `pc_approval_threshold` / `_QTY_EPSILON` 迁 `control_parameters`，规则只引用 key（`_QTY_EPSILON` 收敛为全局 `quantity_epsilon`）。

### 5.6 报价守卫与参数（R2/R3）

v299 已把 5 个阈值种进参数表，但判定仍在 [sales_quotation_guard_service.py:316-443](../meta/services/sales_quotation_guard_service.py#L316-L443)。

| 参数 | 目标规则 | 类型 |
|---|---|---|
| `quote_min_margin_percent` | 毛利率下限 | `validation`（比较参数） |
| `quote_conversion_qty_tolerance` | 转化数量容差 | `quantity_limit` |
| `quote_default_validity_days` | 默认有效期（缺省填充） | `default`（已有类型） |
| `quote_accept_requires_proof` | 接受需附件 | `validation` + `exists('attachments')`（R4） |
| `quote_allow_multiple_conversion` | 禁止多次转化 | `validation`（状态/边判定） |

状态锁（`STATUS_*` / `LINE_LOCKED_STATUSES`）一律迁 `state_field_policies`，**不新增规则类型**。

### 5.7 任务状态机（R1 扩展）

`task_state_machine.py:32/:89/:215` 三表拆分：

1. `TRANSITIONS` / `TERMINAL_STATES` → YAML `state_transition`（task 对象若不在元对象注册表，先在 `meta/schemas/task.yaml` 补齐 `states`）；
2. `GUARDS` 中的纯判定（前置状态、角色、非空）→ `validation`；
3. 分派/通知等副作用 → 保留服务调用，或改为 `trigger`（`source_tags=notification` 已支持，见 `notification_rule_evaluator.py`）。

验收：任务迁移全矩阵等价；副作用调用次数与顺序不变。

### 5.8 一周窗口的额外结论

- `5098ebfe`（池分派 → `POOLS_BY_SOURCE_BO`）与 `9808aa8f`（表名 SSOT）证明「注册表 + 加载期校验」路线可行，本 spec 的 `anchor_policy` / `quantity_limit` 应复用同一校验器，不新起一套；
- 本周守卫语义变动 3 次：R-VI-54 被重构静默丢失（事故），`G-1` 与 `C-R5` 被去重后职责移交审批轴（有意，但测试未同步）。因此**等价测试必须先于删除旧代码**，且每个规则迁移提交必须包含「旧码 → 新规则/新归属」对照断言；
- 通知/集成/运维域本周已由 platform-expansion 承接，本 spec 只处理业务对象判定，避免两份 spec 争同一落位。

---

## 6. 二期：前置事实与反向占用（R4）

1. 谓词原子 `exists` / `edge_consumed`（§4.2）；
2. 把 `DN_ISSUE_NOT_POSTED`、`RV_ALREADY_POSTED`、`DLV_TRANSIT_CONFIG_INVALID` 声明为 `validation`；
3. 把 R-VI-54（PO 关闭/删行/计划下限）改成读边规则：`edge_consumed('purchase_order_schedule','billing') == 0`，守卫仅保留「call 规则」；
4. 统一「写前读边」入口：`doc_flow_guard.read_consumed(source_bo, pool, ids)`，禁止各服务自写 SQL（与 `9808aa8f` 表名收口规则一致）。

---

## 7. 分期、验收与度量

| 期 | 内容 | 验收 | 回滚 |
|---|---|---|---|
| R1 | 状态迁移：PO/CR/config/shipment 4 处 + 任务 `TRANSITIONS` | 全矩阵等价 + 现有 state machine/PO/CR/config/shipment/task 测试全绿 | 切换 `state_machine_source=code` |
| R2 | 寄售 4 守卫 + anchor_policy；合同/报价的字段锁、日期、行归属类 | 6 条守卫测试不改即过；合同/报价旧码 → 规则对照断言 | 规则 `enabled: false` 回退适配器 |
| R3 | 数量/金额上限（收货、退货、合同释放、报价容差）+ 开关；阈值迁参数 | 数量类错误码字符串不变；参数变更驱动行为的用例 | 规则关闭即走旧分支（保留一个版本） |
| R4 | 谓词原子 + 前置事实 + R-VI-54 + 价格表引用/附件存在性 | explain 输出原子结果；EXISTS 注入/租户用例 | 原子禁用 → 规则返回 null，按 `error_on_null=false` 放行 |
| R5 | 规则生命周期：生效期、dry-run、hit_policy、YAML 变更并入 history | 同 `rule_id` 双版本按日期取用；试算不写库；`unique` 冲突可复现 | 只读功能，关闭入口即回退 |
| R6 | 规则类型元数据化 + 规则纳入元数据指纹 + 单一解析器 | 新增规则类型只加元数据不改分派；规则变更触发 drift check；explain 输出命中层级 | 保留旧分派一个版本 |

度量（一周窗口 288 提交为基线）：`rule='...'` 字面量在 services 中的出现次数（目标 R1–R3 后下降 ≥ 50%，合同/报价两个服务优先）；守卫服务 LOC；规则目录可检索覆盖率；因重构丢失/迁移守卫导致的事故数（目标 0，本周 1 起）。

---

## 8. 风险与对策

| 风险 | 对策 |
|---|---|
| 表达式注入 | 原子白名单 + 参数化 SQL + 加载期拒绝子查询 |
| 行级校验 N+1 | 原子结果请求级缓存；`quantity_limit` 批量取 `ids` 一次聚合 |
| 行为漂移（旧码/文案） | 错误码字符串冻结；`params.rule_id` 双写；等价测试作为门禁 |
| 优先级/顺序变化 | 规则显式 `priority`，同一对象同类规则禁止同优先级 |
| 租户隔离被绕过 | 原子内统一 `apply_tenant_scope`，禁止 YAML 写原始表名之外的 SQL |
| 配置漂移 | 加载期校验（参数/池/字段存在性）+ CI 检查 `permissions` 与动作注册一致 |

---

## 9. 行业对标确认（二次研究）

范围：SAP S/4HANA（MM/FI-AP）、Oracle Fusion（Payables / SCM）、Dynamics 365 F&O、NetSuite、金蝶云星空 BOTP、用友 YonBIP 业务流；规则侧参考 DMN 引擎、IBM ODM、SAP BRFplus。

| 优化点 | 头部产品做法 | 对本 spec 的结论 |
|---|---|---|
| 状态机 + 字段锁 | SAP 用「状态参数文件」控制业务事务，用「字段状态组」按对象把字段设为 Suppress / Required / Optional（OBD4/OB41）；D365 用工作流步骤条件控制审批与字段 | **确认**方向；**补充**字段策略必须是三态（§4.6），当前只有 readonly |
| 数量/金额容差 | SAP 容差键分价格/数量/金额，可 warn 或 block；Oracle 按供应商站点配数量/金额容差并触发 hold；NetSuite 在物料/供应商档案配数量与金额容差 | **确认**参数化；**补充**容差维度到 party/item，处置分 warn/block（§4.3） |
| 合同/协议释放 | SAP 计划协议 release order；Oracle blanket order release，收货自动回减 open qty；金蝶 BOTP 关联配置 + 反写；用友业务流转换规则含回写 | **确认**边模型（`edge_consumed`）；**补充**「反写/取消反写」显式动作，而非只算 consumed |
| 寄售结算 | SAP 特殊库存 K + MRKO 按期间结算，生成 invoice-equivalent 应付凭证 | **确认**期间结算兼消耗建议；**明示差异**：本平台结算单不生成凭证，凭证由发票产生（阶段 1） |
| 锚点/三单匹配 | Oracle 不匹配时放 hold（可释放）而非直接失败；SAP 发票校验容差 warn/block | **确认** `anchor_policy`；**补充** `disposition: block|hold|warn`，hold 走既有挂起机制 |
| 规则治理 | DMN 引擎部署即生成版本（校验和/时间戳）；IBM ODM 有规则集生命周期；BRFplus 决策表需激活后生效 | **补充** R5：版本、生效期、dry-run、hit_policy、变更审计（§4.5） |
| 单据转换/来源追踪 | 金蝶 BOTP、用友业务流：源→目标字段映射、分单规则、反写、关联追踪表 | **确认** `doc_flow_rule` 方向；分单语义与关联追踪表列为开放项 |

研究结论：
1. 本 spec 的核心判断（判定声明化、阈值参数化、边/转换模型、期间结算、字段三态）均有头部产品对应实现，方向确认；
2. 相对头部，本平台缺 **6 项**：字段策略三态、容差维度与 warn 处置、反写/取消反写、hold 处置、规则版本/生效期/试算/hit_policy、转换分单与关联追踪；
3. 明确不追平：结算不产生会计凭证、无 MRP/计划协议排程、规则引擎不做前向推理（只做决策表式判定），避免范围失控。

来源：
- [SAP Tolerance Limit Configuration – MM & FI](https://www.learntosap.com/mmtutorialtolalimitconfig.html)
- [SAP Field Status Group Configuration (Guru99)](https://www.guru99.com/how-to-define-field-status-variant-and-field-status-group.html)
- [SAP Field Selection Inconsistent: OB41 vs OBD4](https://www.voisap.com/sap-field-selection-inconsistent-error)
- [Oracle Fusion Payables – Invoice Tolerances](http://docs.oracle.com/en/cloud/saas/financials/26c/fappp/invoice-tolerances.html)
- [Oracle Fusion Payables – Types of Holds](https://docs.oracle.com/en/cloud/saas/financials/24a/fappp/types-of-holds.html)
- [Oracle Supplier Scheduling – blanket order release](https://docs.oracle.com/cd/E26228_01/doc.93/e21770/ch_over_supplier_sched.htm)
- [NetSuite – Setting Tolerance Limits in Item and Vendor Records](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_1114040034.html)
- [SAP Consignment Process (MRKO)](https://www.icacourse.in/blog/consignment-process-in-sap-mm)
- [SAP BRFplus – Step-by-Step Guide](https://sapinsider.org/a-step-by-step-guide-to-business-rules-framework-plus)
- [ZenBPM DMN Engine – Versioning](https://zenbpm.pbinitiative.org/reference/dmn/dmn-engine/)
- [金蝶 BOTP 单据转换规则](https://club.kdcloud.com/knowledge/239044760198463488)
- [用友 YonBIP 单据转换规则档案](https://c2.yonyoucloud.com/iuap-hc-client/ucf-wh/client/index.html#/detail/XTLCZX0031)
- [Dynamics 365 – 配置工作流审核步骤](https://learn.microsoft.com/zh-cn/dynamics365/fin-ops-core/fin-ops/organization-administration/configure-approval-step-workflow)

---

## 10. 单一事实源与元数据驱动审视

审视结论：当前的主要问题不是「规则没有模型」，而是**同一条规则事实存在多个可写入口**，且规则类型本身仍是代码而非元数据。若不先修这两点，R1–R4 只是把重复从服务搬到 YAML，仍会漂移。

### 10.1 事实归属矩阵

| 事实 | 当前真源 | 并行入口（风险） | 应收敛为 |
|---|---|---|---|
| 状态迁移 | YAML `rules: state_transition`（guard 消费） | 4 个服务的硬编码字典；过渡期开关 | YAML 唯一，服务只调用 guard |
| 字段策略 | `state_field_policies`（状态×字段）+ `field_policies`（角色×字段），共用 `FieldPolicyEngine`，声明分支分开 | 两套写法可同时约束同一字段，谁生效取决于引擎顺序 | 单一 `field_policy` 声明，维度字段化（`state` / `role` / `doc_type`），三态作为动作 |
| 容差/开关 | `control_parameter_defs/values` | 服务模块常量 `pc_over_release_mode`、`pc_approval_threshold`、`_QTY_EPSILON`；v299 种子 | 参数表唯一；常量删除或改为读取参数 |
| 边与池 | `POOLS_BY_SOURCE_BO`（代码）+ `doc_flow_rule`（DB）+ 迁移种子 | 三处要同时改，漏一处即静默 | 单一注册表生成 DB 种子，启动期双向校验 |
| 权限 | 动作注册表 | `permissions` 表、迁移手写（v324 已出现漏种） | 注册派生，迁移只回填 |
| 规则身份 | YAML `rule.id` / `bo_yaml_key` / DB `rule_key` / 错误码字符串 `rule='XXX'` | 四种标识并存，改名不联动 | `rule_id` 唯一，版本另表；错误码引用 `rule_id` |
| 规则目录 | registry 读取（`rule_catalog_service.py:186`）与执行同源 | 无（正确） | 保持，并让 explain 走同一 resolver |

### 10.2 元数据驱动的四个缺口

1. **规则类型不是元数据**：`RULE_TYPE_MAP`（[yaml_loader.py:373](../meta/core/yaml_loader.py#L373)）、`RuleType` 枚举、`parse_*` 分派、执行器 dispatch、`rule_declaration_validator`、目录分组共 6 处硬编码。新增 `anchor_policy` / `quantity_limit` 必须改 6 处代码，说明「规则模型」仍是代码模型。应收敛为 `rule_type` 元数据（字段清单、可用谓词原子、执行器 key、目录分组），加载期校验，新增类型只加元数据。
2. **规则未进元数据版本指纹**：`compute_meta_hash` 只覆盖列、`document`、`revision_policy`（[sync_schema.py](../meta/tools/sync_schema.py)），规则变更不触发 drift。应把 `rules` 指纹并入，并让 `sync_schema --check` 覆盖规则，否则「规则改了但没人知道」。
3. **缺分层解析与优先级**：YAML 全局默认与 DB 按租户/组织覆盖没有统一 resolver。应收敛为 `tenant → org → doc_type → YAML` 的固定顺序，explain 必须输出「命中哪一层、被哪一层覆盖」。
4. **YAML 规则没有生命周期**：DB 规则有 draft/publish/rollback/history，YAML 只有 git。需二选一并在 spec 固化：① YAML 只读、发布走快照；② 允许 UI 编辑并回写 YAML。当前两者都没有明确边界。

### 10.3 三条不变式（新增约束）

1. **一个事实只有一个可写入口**；其余入口只能是派生/缓存，且必须有生成器与 drift check。
2. **声明 → 校验 → 执行 → 目录 → explain 共享同一个 resolver 与 `rule_id`**，禁止目录另建一套读取逻辑。
3. **新增规则类型只能改元数据，不能改分派代码**；否则规则模型退化为「换了个地方的硬编码」。

### 10.4 对分期的影响

- R2 前先做「字段策略合并」决策，否则三态会同时加到两套声明；
- R3 前先删除服务常量，参数表才能成为唯一真源；
- R6 必须在 R4 之前或并行，否则每加一种规则类型都在加固代码分派；
- R1 的过渡开关必须有唯一存放位置（`control_parameters`），不得再新增环境变量。

---

## 11. 开放项

1. `state_machine_guard` 与服务层守卫的职责边界：规则判定在 guard 还是在 interceptor 统一执行（当前两处都有入口）；
2. `anchor_policy` 是否需要 `any_of` 之外的「按行类型分组互斥」；
3. 规则目录 UI 是否展示「由代码迁移而来」的来源标记（与 rule-center-ui-downshift 对齐）；
4. 二期 `edge_consumed` 是否支持按币种/单位维度聚合（寄售已出现单位换算需求）；
5. 合同/报价的审批人校验（`C-R5`、`C-PC-5`）是否彻底移交审批轴——若移交，需确认审批轴已覆盖「审批人 ≠ 创建人」这类约束，否则保留 `validation`；
6. 任务域不在元对象注册表内，`state_transition` 落地前需确认 task 是否补建 `meta/schemas/task.yaml`，或给规则加载器加「非 BO 状态机」入口；
7. `quantity_limit` 是否改名为 `limit_policy`，因为合同金额上限、报价毛利率都想复用它（measure 为数量或金额），避免出现第二个「金额版」类型；
8. `hit_policy` 默认取 `first` 还是 `unique`（`first` 兼容现状，`unique` 更安全但会暴露既有规则冲突）；
9. 字段策略三态是否需要按 `document_type` / `line_type` 维度（SAP 字段状态组按账户/事务维度，我们当前只有对象级）；
10. 金蝶 BOTP 的「分单规则」与「关联追踪表」是否进 `doc_flow_rule`，或保留为转换动作参数；
11. 结算单生成会计凭证（SAP MRKO 行为）放到阶段 2 的财务集成，本期只在 spec 明示差异；
12. 字段策略合并方案~~二选一~~ → **已定方案 C（§4.6）**：加载期归一 + 限制性合并，存量 YAML 不动；待确认的只剩「步骤 2 何时开启 deprecated 告警」与是否允许 `allow_override`；
13. YAML 规则生命周期二选一：YAML 只读 + 发布快照，或允许 UI 编辑并回写文件（涉及规则目录的写入边界）；
14. 规则并入 `compute_meta_hash` 后，`sync_schema --check` 会把存量规则差异全部报出，需确认是否一次性建基线，或给规则单独一条 drift 通道。~~已定：一次性重建基线（R6b，`--write-version`）~~；
15. **R3d 前置发现（2026-11-21）**：收货/退货的数量上限不是「同行字段 + doc_flow 池」形态，而是「父行额度占用」——上限取来源行字段（`purchase_shipments_line.qty`、`arrived_qty - rejected_qty`），已用量按来源行聚合（`_reverse_received_qty` / `_reverse_consumed_qty`，可带 `group_by: item_id` 与 `exclude_line_id`），且判定发生在收货事务内部。现有 `quantity_limit` 契约无法表达，需先扩展两个通用能力再迁移：① `cap_from: {object, key_field, field, subtract_field?}`（父行取上限）；② `consumed_from: {object, key_field, qty_field, group_by?}`（按父行聚合已用量，替代仅支持池的 `edge`）。同时需决策：服务事务内调用规则引擎是否可接受（额外查询 + 注册表访问），否则保留服务判定、仅把阈值声明化。~~已定（2026-11-21）：按方案 C 处理——不扩展 `quantity_limit`，改为「契约解释器收敛」（`reverse_policy_service.evaluate_line_limit` 统一收货/退货额度判定，已提交 `050eba42`）+ 规则中心只读索引（与规则中心改版同期）~~；
16. **R6b 第二半结论（2026-11-21）**：核查发现「分层解析 + explain」在可配置层已由 `control_parameter_service` 提供（按 `specificity_rank` 升序命中、`resolve_many`、`explain` 返回命中层）。YAML 规则承载的是结构性判定（状态边、锚点），不承担按组织调参的职责，因此**不再新建规则 resolver**，避免为假设需求造抽象。若将来出现「某组织禁用/覆盖某条结构性规则」的真实诉求，再以控制参数承载开关，而不是给 YAML 规则加覆盖层。
