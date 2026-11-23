# P3 动作内核与薄领域层 Specification

| 项 | 内容 |
|---|---|
| 版本 | v1.1（Draft，待评审） |
| 日期 | 2026-11-23 |
| 范围 | d:\filework\excel-to-diagram / meta |
| 前序 | `spec-action-declaration-p2-2026-11-22.md`（动作注册声明化，101 个动作已迁） |
| 状态 | §13 吸收第二轮对标（Oracle/NetSuite/Dataverse/Agentforce/MCP 等），新增两项 P0；仍未开工 |

---

## 0. 一页纸摘要

**问题**：P2 解决了「动作注册在哪里」，没有解决「handler 内部大量同构代码」。实测：服务层 144 个 `*_handler`；29 个文件各自定义 `_set_user_context`；11 个文件各自定义 `_ok/_fail`；23 个 `*_guard_service.py` 手写状态校验；`transitions` 仅 1 个 YAML 使用；`validations` / `computed` 各 1 个。

**方案**：建四层结构，把「机械装配」下沉到内核，把「领域不变量」留在薄领域层。

```
声明层  meta/schemas/*.yaml   字段 / transitions / guards / effects / action_runtime
内核层  ActionKernel · TransitionEngine · GuardInterpreter · EffectPipeline
领域层  领域算法（匹配容差 / FIFO / 数量守恒 / 价格快照）+ 跨对象策略 + 外部集成
平台层  user · audit · tenant · doc_flow · import_export
```

**验收锚点**：单域 `*_actions.py` 平均行数下降 ≥50%；重复样板（用户上下文 / 回执包装 / ID 解析）归零；`transitions` 覆盖率与 `effects` 覆盖率进入 platform_check 看板。

**明确不做**：不建通用 BPMN 引擎；不引入脚本沙箱；不迁移 26 个平台级动作；不改前端 `actions[]` 协议。

---

## 1. 背景与问题

### 1.1 实测基线（2026-11-23）

| 指标 | 实测 |
|---|---|
| `meta/services/*.py` | 317 |
| `*_handler` 函数 | 144 |
| 重复定义 `_set_user_context` | 29 文件 |
| 重复定义 `_ok/_fail` | 11 文件 |
| `*_guard_service.py` | 23 |
| 引用 `state_rule_meta`（声明式状态机入口） | 4 文件 |
| YAML 采用率：`org_scope` / `document` / `action_runtime` | 65 / 23 / 20 |
| YAML 采用率：`transitions` / `validations` / `computed` / `guards` | 1 / 1 / 1 / 5 |
| 引用 `doc_flow` 的服务文件 | 28 |

### 1.2 四个断点

- **D1 样板重复**：ID 入参解析（`id` / `source_doc_id` / `xxx_id` 三选一）、用户上下文注入、统一回执、异常转译，在几乎每个动作文件重复。
- **D2 状态机未声明**：迁移边是数据，却写在 23 个 guard 服务里；`state_rule_meta` 机制存在但几乎无人使用。
- **D3 守卫规则与算法混杂**：只读 / 必填 / 日期序 / 金额恒等这类通用规则与三单匹配容差、FIFO 分配混在同一批 guard 服务中，无法声明、无法复用。
- **D4 副作用顺序隐式**：取号、快照、doc_flow 边、事件、审计、库存回写、金额重算在 handler 内手工排序，顺序不可评审、失败语义不一致。

---

## 2. 目标与非目标

### 2.1 目标

| 编号 | 目标 | 可验证结果 |
|---|---|---|
| G1 | 动作执行六阶段固定化 | 所有 `kind != custom` 的动作走同一管线，测试断言阶段顺序 |
| G2 | 状态迁移声明化 | 新增对象只写 YAML `transitions`，零 Python 即可支持状态推进 |
| G3 | 通用守卫声明化 | `guards:` 覆盖通用规则的 ≥40%（按 guard 函数计数） |
| G4 | 副作用可编排 | `effects` 声明驱动执行顺序，同事务回滚，事件走 outbox |
| G5 | 领域层变薄 | 单域动作文件平均行数下降 ≥50%，重复样板归零 |

### 2.2 非目标

- N1 不做通用流程引擎（BPMN / 任意分支编排），只支持单据状态迁移。
- N2 不引入用户脚本（禁止在 YAML 内写表达式语言之外的逻辑）。
- N3 不迁移 `bo_action_registrations.py` 中剩余 26 个平台级动作（无 BO 载体）。
- N4 不改动前端 `actions[]` 的按钮协议；`action_runtime` 继续只服务后端注册表。
- N5 不重写 `import_export_service` / `query_service`（C6 另立项目）。

---

## 3. 术语

| 术语 | 定义 |
|---|---|
| Action Spec | 注册表中的一条动作元数据（action_ref / handler / kind / permission / id_params / idempotent…） |
| ActionContext | 一次动作执行的环境：user、tenant、org、request_id、trace_id、permission set |
| Kernel | 动作执行内核，负责六阶段管线，不包含业务逻辑 |
| Effect | 动作成功后必须发生的副作用单元（取号 / 快照 / 单据流 / 事件 / 审计 / 库存 / 重算 / 通知） |
| Transition | 状态迁移边：`from → to`，由某个 action 触发 |
| Guard | 守卫规则：`when` + `assert` + `message`，只允许白名单操作符 |
| 差分测试 | 同一输入分别走旧 handler 与新管线，断言回执与 DB 变更完全一致 |

---

## 4. 总体架构

### 4.1 四层职责

| 层 | 允许写什么 | 禁止写什么 |
|---|---|---|
| 声明层 | 字段、状态迁移、守卫规则、副作用顺序、动作元数据 | 任意代码、外部调用 |
| 内核层 | 管线、事务、错误模型、幂等、缓存 | 领域判断（如"允不允许超发"） |
| 领域层 | 领域算法、跨对象策略、外部系统适配 | 重复的用户上下文 / 回执 / ID 解析 |
| 平台层 | 身份、租户、审计、单据流、导入导出 | 领域规则 |

### 4.2 一次动作的执行时序（六阶段固定）

阶段名与顺序由 Kernel 源码写死，**任何声明都不能新增或重排阶段**；声明只能在各阶段内挂载与定序。

```
HTTP → ActionRegistry.resolve(action_ref)
     → Kernel.execute(spec, request)
        ① resolve   解析 spec（未注册 → 422，不落 500）
        ② prepare   ID 解析（id_params 优先级）、载入单据、构造 ActionContext、注入用户上下文
        ③ guard     权限 + org_scope + 行级条件 + transitions 合法性 + 声明 guards
                    （fail-fast，回执带 failed_guard，解释「为什么被拒」而非仅 403）
        ④ execute   kind=custom → 领域函数；kind=transition → CAS 状态写入；kind=crud → 骨架
        ⑤ effect    EffectPipeline（声明顺序，同事务；外部副作用 async + outbox）
        ⑥ receipt   统一 envelope，禁止 handler 自由文本充当契约
```

---

## 5. 详细设计

### 5.1 Action Kernel（P3-1）

**接口职责**（不写实现细节，只定契约）：

| 能力 | 契约 |
|---|---|
| ID 解析 | 唯一入口在 `prepare`：按 `id_params` 声明顺序取值，默认 `[<object>_id, id, source_doc_id]`；另支持业务键（`alternative_keys.lookup`，如 `quote_no`）。支持 `id / business_key / ref` 三种入参；解析失败返回 4xx（`E_MISSING_ID` / `E_NOT_FOUND`）。handler 禁止自行拼主键查询 |
| 用户上下文 | 由 Kernel 注入一次（user / tenant / roles / trace / org）；领域层禁止再调 `_set_user_context`、禁止读全局 session |
| 权限 | `permission_required` 缺省取 `action_runtime.permission`；`org_scope` 声明自动生效；校验前移到 guard 阶段并留审计 |
| 事务 | `tx: required | none` 声明；单动作单事务；同步 effects 同事务；外部副作用必须 async + outbox，提交后投递 |
| 错误模型 | 领域抛 `DomainError(code, message, details)`；**错误码必须是声明面登记的枚举**（进 `declaration_schema`），禁止自由文本充当契约；未捕获异常记录 trace 后返回 `E_INTERNAL` |
| 幂等 | 声明 `idempotency: {key, scope}`；key 来源为参数或派生（`action_ref + instance_id + version`）；写入 `action_idempotency`，命中直接返回首次结果 |
| 回执 | 统一 envelope：保持既有 `{success, data, message}` 向后兼容，新增可选 `code / warnings / effects[] / state / trace_id`；handler 只返回 `data` |

**兼容策略**：存量 handler 不改签名即可被包装（`kind: custom`）；新动作必须用 `kind: transition | crud`。

**开关**：`action_kernel.enabled_objects` 白名单，按对象灰度；关闭时走原路径。

### 5.2 TransitionEngine（P3-2）

**YAML 形态**（兼容 `delivery.yaml` 现有 `from/to/action`）：

```yaml
transitions:
  - from: draft
    to: submitted
    action: submit                  # 短名，自动拼为 <object>.submit
    permission: sales_order:submit
    guards: [header_amount_consistent, valid_to_after_quote_date]
    effects: [numbering, snapshot, event]
  - from: submitted
    to: posted
    action: post
    permission: sales_order:post
    effects: [snapshot, doc_flow, event]
```

**校验**（platform_check 新增 `--transitions`）：
- `from` / `to` 必须是 `status` 枚举内的值；
- `action` 必须能解析到已注册动作；
- 同一 `(from, action)` 不得指向多个 `to`；
- `effects` 元素必须在白名单内。

**执行**：行锁 → 校验边存在 → 前置 guards → `UPDATE status`（CAS：`WHERE status = from`）→ effects。CAS 失败返回 `E_STATE_CONFLICT`。

**与 `actions[]` 的关系**：`actions[]` 决定按钮可见性；`transitions` 只做后端约束。两者不一致由 platform_check 报 `WARN`。

### 5.3 Guard DSL（P3-3）

**形态**：

```yaml
guards:
  - id: valid_to_after_quote_date
    when: {state: [draft, submitted]}
    assert: {op: date_order, left: valid_to, right: quote_date, order: gte}
    message: 有效期至不得早于报价日期
    severity: error            # error | warn
  - id: header_amount_consistent
    when: {state: [submitted, posted]}
    assert: {op: sum_eq, left: gross_amount, right: "lines[].net_amount + lines[].tax_amount", tolerance: 0.01}
    message: 表头金额必须等于行汇总
```

**操作符白名单（仅 12 个，超出必须写 Python）**：
`eq / ne / gt / gte / lt / lte / in / not_in / required / date_order / sum_eq / immutable_when`。

**边界**：
- 只允许单对象、单次加载内的判定；
- 需要跨对象查询或外部系统的规则 → `guard_hooks:` 指向 Python 函数（显式声明，便于统计）；
- 不提供 `and/or/not` 嵌套表达式树；需要组合时拆成多条 guard。

**复用**：YAML anchor 允许（`&common_guards` / `*common_guards`），禁止跨文件 include。

### 5.4 Effect Pipeline（P3-4）

**声明形态**：`effects` 每项只允许引用已注册单元，禁止内联代码或表达式。

```yaml
effects:
  - {name: numbering, order: 10}
  - {name: amount_recalc, order: 20}
  - {name: snapshot, order: 30}
  - {name: doc_flow, order: 40}
  - {name: audit, order: 50}
  - {name: event, on: success, async: true, order: 90}
```

**内置原子类型与顺序约束**：

| Effect | 职责 | 顺序约束 |
|---|---|---|
| `numbering` | 取号 | 必须最先 |
| `snapshot` | 快照字段捕获 | 在 execute 之后 |
| `doc_flow` | 写单据流边 | 在 execute 之后 |
| `inventory` | 库存回写 | 在 execute 之后 |
| `amount_recalc` | 金额重算 | 在 snapshot 之前 |
| `audit` | 审计记录 | 任意 |
| `notification` | 站内/消息通知 | 最后且必须 async |
| `event` | 领域事件 | 最后；outbox 提交后投递 |

**失败语义**：同步 effect（`async: false`）任一抛错 → 整体回滚，返回首个错误码，事件不投递；异步 effect 失败进入重试队列并告警，不阻断主事务。

**禁止**：effect 内部不得再声明 effect（防递归）；effect 不得开新事务；禁止在事务内直调外部 HTTP（研究结论：无幂等、无补偿，失败即半成品）。

### 5.5 CRUD / Submit / Post 骨架（P3-5，随 P3-1 交付）

`kind: crud` 的动作由内核自动完成：取号 → 默认值 → 行级级联 → 快照 → 回执。仅覆盖单表 + 声明行对象的场景。

**不覆盖**：跨对象建单（`create_from_shipment` / `create_from_requisition` 等）仍写领域函数，但复用 Kernel 的 ctx、事务与 effects。

---

## 6. 声明面变更

| 变更 | 类型 | 消费者 | 闸门 |
|---|---|---|---|
| `transitions` 扩展 `permission/guards/effects` | 扩键 | TransitionEngine | platform_check `--transitions` |
| `guards[].id/when/assert/message/severity` | 规范化 | GuardInterpreter | 操作符白名单校验 |
| `effects`（对象级默认） | 新增顶层键 | EffectPipeline | 元素白名单 |
| `action_runtime[].kind` | 新增 | Kernel | 枚举 `crud/transition/custom` |
| `action_runtime[].id_params` | 新增 | Kernel | 必须非空数组 |
| `action_runtime[].idempotency` | 新增 | Kernel | `{key, scope}`，key 来源枚举 `param/derived` |
| `action_runtime[].tx` | 新增 | Kernel | 枚举 `required/none` |
| `effects[].name/order/async/on` | 新增 | EffectPipeline | name 必须在注册单元内；禁止内联表达式 |
| 错误码枚举 | 新增 | Kernel | 未登记的错误码加载期报错 |
| `action_runtime[].description/input_schema/output_schema` | 新增（v1.1） | Kernel / OpenAPI / Agent 工具清单 | schema 必须是合法 JSON Schema |
| `action_runtime[].side_effect/confirmation/rate_limit/timeout_ms/exposure` | 新增（v1.1） | Kernel | 枚举 + 数值范围；`confirmation` 由 guard 阶段强制 |
| `declaration_set` 发布快照 | 新增（v1.1，DB 表非 YAML 键） | 发布脚本 / platform_check `--strict` | 未审批快照不可置 active |

同步动作：
1. `meta/core/declaration_schema.py` 白名单登记；
2. `meta/core/declaration_consumers.py` 登记消费者（否则 declaration_gate 报「无消费者」）；
3. `meta/tools/platform_check.py` 新增检查项；
4. 棘轮基线按下调（禁止回增）。

---

## 7. 迁移路线与验收

| 阶段 | 范围 | 验收标准 |
|---|---|---|
| P3-1 Kernel | vendor_invoice / transfer_shipment / customer_invoice 三域试点 → 批量 | 三域样板行数 −60%；差分测试 100%；6 个既有测试文件全绿 |
| P3-2 TransitionEngine | 先 5 个状态简单的对象 | `transitions` 覆盖 ≥5 对象；`state_rule_meta` 引用率 ≥30% |
| P3-3 Guard DSL | 23 个 guard 服务逐条判定「规则 vs 算法」 | 通用规则 YAML 覆盖 ≥40%；每迁一条删除对应 Python |
| P3-4 EffectPipeline | doc_flow / event / audit 三类 | 三域 effects 声明化；顺序由配置决定 |

每阶段独立 commit，禁止跨阶段混提交；每阶段结束跑 `platform_check --schema --actions --transitions`。

---

## 8. 测试策略

1. **管线契约测试**：断言六阶段顺序、事务回滚、错误码映射。
2. **差分测试**（关键）：同一输入走旧 handler 与新管线，比对回执 JSON 与目标表前后快照；差异为零才可切换开关。
3. **棘轮测试**：`_set_user_context` 定义数、`_ok/_fail` 定义数、动作文件总行数只减不增。
4. **声明校验测试**：非法 transitions / guards 操作符 / effects 必须被拒绝。
5. **金丝雀**：先选只读 + 单表对象（如 `list_due_schedules`）验证管线，再放开写动作。

---

## 9. 风险与回滚

| 风险 | 影响 | 缓解 |
|---|---|---|
| 隐式行为变化 | 存量单据状态错乱 | 差分测试 + 按对象灰度开关 |
| 事务膨胀 | 锁等待、超时 | effects 白名单 + 单动作单事务 + 长任务移出 |
| DSL 膨胀（SAS 式） | 难调试、难以静态校验 | 12 个操作符硬上限；超出写 Python hook |
| 元数据与代码漂移 | 声明不生效 | platform_check 双向比对 + 消费登记 |
| 性能回归 | 每次动作多读 YAML | 声明编译缓存（启动加载，按文件 mtime 失效） |
| 假约束 | 声明式规则未在服务端执行，API 写入绕过（Dynamics 教训） | guards 全部在 guard 阶段执行；`platform_check` 禁止「仅有前端校验」的声明 |
| 元数据漂移 | 声明引用了不存在的 action/field/state | 加载期 fail-closed；发布记录元数据 hash；运行期未注册动作返回 422 |

**回滚**：`action_kernel.enabled_objects` 移除对象即回退原路径，无需回滚代码。

---

## 10. 度量看板

| 指标 | 采集方式 | 目标 |
|---|---|---|
| 重复样板数 | grep 计数（棘轮） | → 0 |
| 动作文件平均行数 | 按域统计 | −50% |
| `transitions` 覆盖率 | 有状态机对象中已声明的比例 | ≥60% |
| `effects` 覆盖率 | 有副作用的动作中已声明的比例 | ≥50% |
| guards YAML 覆盖率 | 通用规则数 / guard 函数总数 | ≥40% |
| 差分测试通过率 | CI | 100% |

---

## 11. 业界对标

研究报告：[head-vendor-action-kernel-2026-11-23.md](file:///d:/filework/excel-to-diagram/docs/research/head-vendor-action-kernel-2026-11-23.md)
（SAP RAP Behavior Definition、Salesforce Metadata/Flow、ServiceNow Flow Designer、Dataverse plug-in pipeline、Odoo/Frappe、Temporal/Camunda）

**六家收敛出的三条硬结论**：

1. **管线阶段由内核写死，声明只能在阶段内挂载与定序。**
   RAP 的 managed 保存序列、D365 的四阶段、Salesforce 的 20 步都是固定骨架；Salesforce 官方明确同事件多触发器 / 多类 Flow **顺序不保证**——这是把阶段交给配置的代价。→ 本 spec §4.2 定死六阶段，声明不得重排。
2. **声明回答 what / when / who，"how" 始终是可寻址代码。**
   Odoo Server Action 把 Python 源码存进数据库，直接失去 diff、评审、单测与回滚能力。→ `effects` 只能引用注册单元；Guard DSL 只保留 12 个操作符。
3. **事务边界、幂等键、提交后副作用由 Kernel 统一持有。**
   D365 用 PreValidation/PreOperation/PostOperation 表达边界；ServiceNow 官方警告异步规则可能乱序覆盖。→ 外部副作用一律 async + outbox，幂等键 = `action_ref + instance_id + version`。

**另外两条直接改变本设计的教训**：

- **声明式校验必须有服务端执行点**：Dynamics 业务规则在客户端运行，API 写入可绕过。→ 本 spec 的 guards 一律在 guard 阶段服务端执行，且列入 `platform_check` 校验。
- **加载期 fail-closed**：引用不存在的 action / field / state 直接拒绝加载；发布记录元数据 hash，运行期未注册动作返回 422。→ 并入 §6 与 §9。

**明确不引入的**：Temporal / Camunda 式流程引擎。它们服务跨系统长事务（补偿 / 重放），单库同步动作用 DB 事务 + outbox 即可；引入会带来部署、版本迁移、调试三重成本。

---

## 12. 开放问题

1. 审批矩阵求值是否纳入 Guard DSL（当前倾向：不纳入，仅声明条件，求值留 Python）。
2. `action_idempotency` 记录的保留期与归档策略。
3. 多租户上下文是否进 ActionContext 的必需字段（影响 Kernel 接口稳定性）。
4. `effects` 是否允许对象级默认 + 动作级覆盖（当前草案：允许，动作级优先）。
5. OpenAPI 是否全量由 `input_schema/output_schema` 派生（当前倾向：派生，禁止手写第二份契约）。
6. `effects[].compensation` 只允许 async 是否会漏掉「同库但不可回滚」的场景（当前倾向：坚持正向恢复优先）。
7. `rate_limit` 的执行点放 Kernel 还是网关（当前倾向：Kernel 内按 `scope: user|tenant|global` 计数，网关兜底）。

---

## 13. 第二轮对标修订（v1.1）

> 来源：`docs/research/head-vendor-action-kernel-2026-11-23.md` §12（Oracle / NetSuite / Workday / Power Platform / Camunda / Shopify·Stripe·Zuora / Agentforce·Joule·ServiceNow AI Agents / MCP·OpenAI·Anthropic）。
> 本节只列**对 spec 的增量决策**；与 §4–§9 冲突处，以本节为准。

### 13.1 P0-1：`action_runtime` 声明闭集扩展

对标结论：**一家都没有把脚本源码内联进动作声明**（Oracle Groovy、NetSuite SuiteScript、Dataverse Plug-in 都是「命名、可寻址、随元数据版本化」的注册单元）。我们的 `handler` 已是脚本位，缺的是单元契约。

新增 9 个字段（全部是声明，**不含任何逻辑**）：

| 字段 | 取值 | 消费者 | 说明 |
|---|---|---|---|
| `description` | string | OpenAPI / UI / Agent 清单 | 人机共用的动作说明（模型据此选工具） |
| `input_schema` | JSON Schema | Kernel / OpenAPI / UI / Agent | 与 `input_schema_ref` 二选一 |
| `output_schema` | JSON Schema | OpenAPI / Agent | 同上 |
| `side_effect` | `read_only \| write \| destructive` | Kernel / Agent | 仅作提示；**实际行为由 handler 兜底**，不得仅凭声明放行 |
| `confirmation` | `none \| required` | Kernel（guard 阶段） | `required` 时无 `confirm_token` 直接返回 `E_CONFIRMATION_REQUIRED`，**不得只靠前端弹窗** |
| `rate_limit` | `{per_minute, scope}` | Kernel | `scope ∈ user/tenant/global` |
| `timeout_ms` | int | Kernel | 超时统一转失败回执并记录 trace |
| `exposure` | `[ui, agent, webhook]` | 路由层 | 未声明的面不得调用该动作 |
| `idempotency` | `{key, scope}` | Kernel | 沿用 §6 既有定义，key 来源仍限 `param/derived` |

**约束**
- 一份 schema 只能有一个真源：OpenAPI、UI 表单、Agent 工具清单全部从 `input_schema/output_schema` 派生；
- `confirmation` 的令牌校验必须在 Kernel 的 guard 阶段（Dynamics 教训：客户端校验 = 假约束）；
- 新增字段全部进 `declaration_schema._BO_KEYS` 与 `ALLOWED_ITEM_KEYS`，未登记字段加载期报错。

**落地状态（v1.1 现状，必须如实标注）**
- 9 个字段**都只完成了声明登记与加载期形状校验**，执行期尚未消费（P3-1b）；
- `platform_check --policy` 对「已声明但未落地」的字段逐条报 WARN，落地一个就把字段加入 `ENFORCED_POLICIES`；
- **在 P3-1b 完成前，任何一方都不得把 `confirmation/rate_limit/timeout_ms/exposure` 当作安全控制**，否则即复制 Dynamics「假约束」问题。

**两项字段的现实约束（2026-11-23 审视结论）**

| 字段 | 结论 | 依据与做法 |
|---|---|---|
| `timeout_ms` | 语义限定为「到点返回失败」，**不承诺中断执行** | Python 同步 handler 无法被可靠中断，超时后线程仍会跑完、可能已部分写入。真正的执行期上限由 DB `statement_timeout` 承担；Kernel 侧只做"超时即回执失败"并在 message 中标注 `timeout`，不得宣称已取消 |
| `rate_limit` | 进程内计数**仅对单实例有效** | 多实例部署下需由 API 网关或共享存储（Redis/DB）承担；本字段在单实例环境生效，多实例时视为提示而非硬限制，spec 与运维文档须同时写明 |

**`exposure` 的执行前提**：必须在请求侧存在可信的"调用面"标识（如网关注入的 `X-Client-Surface`）。当前统一端点 `bo_action_api.execute_action` 无法区分 UI/Agent/Webhook，因此 `exposure` **暂不具备执行条件**，列入 P3-1b 待办，不做"默认按 UI 放行"的伪实现。

### 13.2 P0-2：声明集快照与 check-only 闸门

对标结论：Camunda「部署生成新版本、实例不自动迁移」、Dataverse「不可变托管包」、Salesforce「validate 与 deploy 分离」——共同最小要素是**不可变制品 + 校验闸门 + 显式切换**，不是 SAP 式跨系统传输层。

最小方案（P3-0，独立小批次）：

| 要素 | 设计 |
|---|---|
| `declaration_set` | `{version, files[{path, sha256}], schema_version, created_at, approved_by, published_at}`，写入后不可变 |
| `active` 指针 | 单行表或配置项；发布 = 切指针；回滚 = 切回旧指针 |
| 校验闸门 | `platform_check --strict` 作为唯一 check-only 入口，未通过不得发布 |
| 闸门范围（已实现） | **静态**：`schema + actions + policy + declaration_set`；`seeds/db/subscriptions` 依赖运行库，属环境校验，**不在 strict 内** |
| 审计 | 审计对象是**快照**而非逐个 YAML；审批留在 PR 层，系统只守「未审批快照不可 active」 |
| 运行期追溯 | receipt / `action_events` 记 `declaration_version`，回答「当时按哪版执行」 |

**不做**：SAP 式 transport request 容器、Dataverse 式多层覆盖（单库单仓，层叠只增加解释成本）、L3 影子仿真。

**当前实现的边界（v1.1，不得夸大）**
- 快照落在 `.runtime/declaration_sets/`（本机文件），`active.json` 无签名、`approved_by` 为自由文本；
- 因此它是**追溯辅助**，不是强制闸门；成为真闸门的前提三条：①指针入库 ②CI 强制调用 `--strict` ③快照签名；
- 三条落地前，任何文档与汇报不得宣称「未审批不可发布」。

### 13.3 dry-run 分级（P1，随 Kernel 交付）

| 级别 | 做法 | 是否做 |
|---|---|---|
| L0 静态校验 | 声明与引用完整性 | 已有（platform_check） |
| L1 check-only | 目标环境全量校验、不落数据 | **P0 纳入发布闸门**（与 13.2 合并） |
| L2 事务内试跑后回滚 | 真执行 + 强制 rollback，回执 `dry_run: true`，async effects 跳过 | P1，仅 `side_effect=destructive` 动作 |
| L3 影子/仿真 | 双跑对比、流程仿真 | 不做 |

硬约束：L2 必须复用同一 Kernel 代码路径，禁止另写校验逻辑（否则必然与真实执行漂移）。

### 13.4 对路线图的影响

- **新增 P3-0**（声明集快照 + `--strict`）：无业务行为变化，可先于 P3-2b 交付；
- **P3-1 增量**：Kernel 增加 `description/schema` 透传、`confirmation` 校验、`timeout_ms`、`exposure` 过滤；
- **P3-2b / P3-3 / P3-4 不变**；
- 明确**不采纳**：在线 Groovy/JS 编辑、DMN 全语义决策表（维持 §5.3 的 first-match 单输出）、BPMN 任意编排、多层解决方案覆盖。

---

## 14. ADR：状态机制单一真源（2026-11-23）

**背景**：平台同时存在两套状态规则——`rules[].type=state_transition`（字段级"允许写入的 to 集合"，写库兜底）与顶层 `transitions:`（动作级 from+action→to）。`delivery` 两者并存，冲突时无任何告警。

**决策**

1. **单一真源 = 动作级 `transitions`**；
2. `rules[].state_transition` 降级为**派生产物**（由 transitions 生成），不再手写；
3. 并存期（P3-2b 完成前）：`platform_check` 必须校验"rules 中每条 (from, to) 都能在 transitions 找到来源"，否则 WARN；找不到来源的 rules 视为遗留，逐条登记豁免；
4. 状态写入一律经 TransitionService（guard → CAS → effects → 事件），**禁止 handler 直接 UPDATE status**。

**理由**：状态机是数据。两套等价表达必然漂移，而漂移在运行时表现为"某个动作偶发 409"。

**否决方案**
- 以 `rules` 为真源：无法表达"由哪个动作触发"，丢失 action 语义；
- 运行时取交集：冲突时行为不可预测，且无法定位责任方。

**后果与代价**
- P3-2b 需要一次性对齐 23 个 guard 的"来源状态"校验，工作量集中在一次变更；
- 不一致处必须显式登记（豁免清单入 git），不允许静默兼容；
- 在 P3-2b 落地前，`transitions` 只是"读得出来但没生效"的声明，等同于 §13.1 的落地状态约束。

**实施进展（P3-2b，2026-11-23）**

| 项 | 状态 |
|---|---|
| 一致性校验 | `platform_check --transitions`（并入 `--strict`；派生不一致 / 状态不在枚举内 / 未迁移均只 WARN） |
| 已声明 transitions 的对象 | 68 个（12 个手工 + 50 个 `rules` 批量派生 + 6 个无 `action_ref` 对象按规则 id 派生） |
| 剩余台账 | 0（`platform_check --transitions` 无 backlog WARN） |
| 执行侧 | `meta/core/transition_service.py`：guard → CAS → effect（支持 `extra_sets`），CAS 冲突抛 `E_STATE_CONFLICT` |
| 试点域 | `inventory_adjustment.release / post / cancel` 状态写入全部改走 TransitionService，冲突映射既有错误码 |
| 第二域 | `engineering_change.submit / approve / reject / cancel / apply` 接入；`apply` 保留「已应用幂等返回」语义 |
| 第三域 | `inspection.start / accept / reject / cancel` 接入（判定按 result 选 accept/reject；表无 updated_at，关闭时间戳写入），CAS 冲突映射 `QUALITY_STATE_INVALID` |
| 第四域 | `consignment_settlement.issue / close / reverse` 接入；`reverse` 保留「先释放消耗行再迁移」顺序，CAS 冲突映射 `CONSIGN_STATE_INVALID` |
| 第五域 | `supplier_negotiation.publish / close / start_evaluation / cancel` 接入（`award` 仅声明）；时间戳沿用调用方 `stamp`（关闭自动 updated_at），CAS 冲突映射 `INVALID_STATUS`(409) |
| 第六域 | `transfer_order.release / close / cancel` 接入；`reverse` 由 doc_effect 红冲链路执行（仅声明）；`updated_at` 沿用调用方 `now`，CAS 冲突映射 `TO_STATE_INVALID`；收货自动关闭/回退仍为派生写入 |
| 批量声明 | 50 个对象一次性从 `rules` 派生 transitions（184 条边），声明层对未接入对象不改变运行行为 |
| 第七批（handler） | `customer_invoice.submit / cancel`（红字 draft→posted 仍为创建期直写）、`vendor_invoice.submit / post / cancel`、`consignment_consumption.reverse`（备注保留 COALESCE 语义）接入；CAS 冲突分别映射 `INVOICE_STATE_INVALID` / `VI_STATE_INVALID` / `CONSIGN_STATE_INVALID` |
| 第八批（口径统一 + 接入） | `work_order.start→accept / pause→hold / resume / resolve_event→resolve` 接入 CAS；resolve 规则补 `New`（实现与测试长期允许从 New 直接解决）。`supplier_negotiation.award` 允许 `closed / evaluating`（与 supplier_award 实现一致），supplier_award 改走 CAS 并保留 `CONCURRENT_AWARD`(409) |
| 第九批（声明收口） | configuration / purchase_contract / sales_contract / sales_quotation / sales_quotation_line / task 共 6 对象 / 51 边补齐 transitions（动作名取规则 id，心跳改名 `task_pending_to_ready` 等）；`platform_check` 对齐口径新增第三种：规则无 `action_ref` 时按规则 id / 去对象后缀匹配 transition.action（不引入权限语义） |
| 第十批（inventory_count） | 新增 `auto_approve`（counting→approved，系统自动、无权限码），解决 submit 容差内直跳 approved 与规则声明分叉；`start / submit / auto_approve / approve / post / cancel` 六处写入改走 CAS，`snapshot_at / approved_by / approved_at / posted_at / generated_adjustment_id` 经 `extra_sets` 同事务落库，冲突映射 `INV_COUNT_STATE_INVALID` |
| 保留直写（系统派生，不属动作状态机） | `case_intake` 回写 service_request（fail-open、`WHERE status NOT IN ('closed','cancelled')` 幂等）、`shipment` / `receipt`（`advance_milestone` 统一路径）、`transfer_order` 收货自动关闭/红冲回退、`customer_invoice` 红字创建即 posted |
| 第十一批（事件投递统一） | `TransitionService.apply` 成功后统一经 `bo_status_event.emit_transition_event` 入 outbox：覆盖该对象全部 `after_update` 发布契约——`bo.status_changed` 走既有绑定器，自定义业务事件（如 `outbound_completed`）按 `condition` 求值 + `payload` 字段绑定；领域动作绕过 Kernel 的投递缺口由此补齐。无契约时零查询跳过（legacy 行为不变）；写后行不可读只降级/跳过，不阻断迁移。新增 `test_transition_service.py` 6 例 |
| 第十二批（A 组补漏） | `delivery.confirm_received`（补 `arrived→arrived` 幂等边）、`purchase_contract_schedule.invoice`（新建最小 transitions：planned→invoiced）、`customer_invoice.post`（extra_sets 承载 posting_date / 三项金额）、`customer_consignment_consumption.reverse`（同事务携带冲销字段）。`test_purchase_contract_invoice` 的 4 个 `INVOICE_INSERT_FAILED` 为既有失败（baseline 复现，非本批引入） |
| 第十三批（补漏续） | `case_remediation_task.complete`（补 `task_ready_to_done` / `task_claimed_to_done` 两条边后按当前状态映射动作名走 CAS）、`attribute_promotion.transition / activate`（本对象无 YAML schema，无声明即 fail-open，仅做 CAS + 冲突映射，状态机仍以服务 `TRANSITIONS` 为准） |
| 保留直写（补充） | `internal_iso_pairing._update_so_status`：系统侧状态传播，刻意绕开「用户单方取消」守卫；`transfer_shipment.cancel` 在无 `cancelled_at` 列时的 legacy 分支（统一路径已走 `advance_milestone`） |
| 第十四批（建模 + 接入） | `supplier_response`：补 `withdraw: submitted/shortlisted → withdrawn` 声明并接入 CAS（其余 award/lost 由授标批处理派生，待其迁移再声明）。`handling_unit`：按 Oracle LPN（In Packing→Packed→Shipped→Delivered）与 SAP HU（Packed 后 GI 只读）口径建模 9 条边（seal / unseal / reuse / void / merge / ship / ship_direct / unship / receive），8 处表头写入全部改走 CAS；`ship`/`unship`/`receive` 逐行 CAS，前置校验文案保持不变 |
| 待迁候选 | 无（68 个对象的声明与执行侧均已对齐；剩余 `attribute_promotion` 无 YAML schema，仍以服务内 `TRANSITIONS` 为真源） |

---

## 15. 确认令牌方案（单一事实源审视后定稿：A′ 服务端记录制）

### 15.1 为什么否掉签名令牌（原方案 A）

| 缺陷 | 说明 |
|---|---|
| 双实现 | 签发端与校验端各写一遍 HMAC 与字段拼接，等于两份事实规范；任一处改动即静默漂移 |
| 无审计 | 确认事实只存在于客户端持有的字符串里，服务端没有"谁在何时确认了什么"的记录 |
| 可重放 | 无状态令牌在 TTL 内可重复使用；要防重放就得加 jti 黑名单——而黑名单本身就是服务端状态，等于承认"真相必须在服务端" |
| 绑定弱 | `action_ref|target_id|user_id|exp` 不绑定关键参数，确认 100 元却执行 999 元仍可通过（confused deputy） |

### 15.2 定稿：令牌是引用，事实在表

**表 `action_confirmations`**

| 列 | 语义 |
|---|---|
| `id` | uuid，即令牌串本身（不透明，无内嵌声明） |
| `action_ref` / `target_type` / `target_id` | 确认对象 |
| `params_digest` | canonical JSON + sha256，绑定目标与关键参数 |
| `issued_by` / `issued_at` | 谁在何时发起确认 |
| `expires_at` | 默认 300s |
| `consumed_at` / `consumed_by` | 一次性消费痕迹（CAS 置位） |

**消费语义**：单条 CAS —— `UPDATE ... SET consumed_at=now() WHERE id=? AND consumed_at IS NULL AND expires_at>now()`。多实例天然安全，无需分布式锁。

### 15.3 单一事实清单（SSOT）

| 事实 | 唯一真源 | 消费方 | 明确禁止 |
|---|---|---|---|
| 该动作是否需要确认 | YAML `action_runtime.confirmation` | registry、端点、前端、Agent 清单 | 前端/handler 自行判断"是否危险操作" |
| 确认是否已发生且未使用 | `action_confirmations` 行 | Kernel guard（唯一校验点） | 会话缓存、前端本地状态 |
| 绑定的目标与参数 | 行内 `params_digest` | Kernel 重算比对 | 令牌内嵌参数 |
| 失败语义 | 错误码枚举（`confirmation_required/invalid/expired/consumed/mismatch`） | 端点、Kernel、前端 | 各处自造字符串 |

### 15.4 协议

1. **签发**：`POST /api/v2/action/_confirm_token/<action_ref>`，body `{target_id, params?}`
   - 已完成认证 → 动作存在 → 权限校验 → **该动作确实声明了 `confirmation: required`**（未声明的拒绝签发，防误用）→ 计算 digest → 插行 → 返回 `{token, expires_at}`；
   - 同一用户同一动作未用令牌上限 3 个（防刷）。
2. **执行**：原端点参数 `confirm_token`；Kernel `guard` 阶段：resolve target → CAS 消费 → 校验 `action_ref / target_id / user / digest / expiry`。
3. **事务边界（实现修订 2026-11-23）**：Kernel 不持有业务连接，无法与业务写入同事务，故采用「**消费先行 + 失败补偿释放**」：
   - 进入业务前用 CAS 消费令牌；业务抛异常或返回 `success:false` 时调用 `release` 还原；
   - CAS 仍保证一次性与多实例互斥；差异仅在"业务失败后令牌可再度使用"这一体验语义，与同事务方案一致；
   - 残余风险：`release` 本身失败时令牌会保持已消费直到过期（最长 TTL），日志告警，可由清理任务回收；
   - 若将来 Kernel 拿到业务连接，再收敛为真正同事务（列入 P3-2 之后的机会项）。
4. **失败码**：`confirmation_required`（未带）/ `confirmation_invalid`（不存在或不属于该用户）/ `confirmation_expired` / `confirmation_consumed` / `confirmation_mismatch`（digest 不符）。

### 15.5 分段落地

> 实施进展（2026-11-23）：1–4 步已完成。试点动作为 `customer_invoice.reverse`；
> handler 在业务前调用 `consume_confirmation(skip_without_context=True)`，
> 失败路径调用 `release_confirmation`；`ENFORCED_POLICIES` 已含 `confirmation`。
> `side_effect` 属提示字段，不进入 `ENFORCED_POLICIES`，声明时仍会 WARN。
>
> 清理与保留策略：`meta/tools/confirmation_purge.py`（`python -m meta.tools.confirmation_purge
> --keep-days N`）由 cron/运维调度；默认过期后保留 **7 天**用于短期排障追溯，
> 不注册为 dispatcher executor（后者承担用户异步作业，不是周期维护）。

| 步 | 内容 | 验收 |
|---|---|---|
| 1 | 建表迁移 + `confirmation_token_service` + 签发端点 | 签发/过期/重复签发上限的单测 |
| 2 | Kernel guard 校验 + 错误码 | 无令牌被拒、错目标被拒、成功消费后二次使用被拒 |
| 3 | 试点 `customer_invoice.reverse` 声明 `confirmation: required` | 端到端：签发→执行成功；不回滚时令牌失效；失败回滚后令牌仍可用 |
| 4 | `ENFORCED_POLICIES += confirmation`，`--policy` 对该字段不再 WARN | `platform_check --strict` 通过 |

### 15.6 代价与取舍

- 每次破坏性动作多一次 INSERT + 一次 UPDATE（低频操作，可接受）；
- 表需按 `expires_at` 建索引并定期清理过期行；
- 换取：真实审计、可吊销、一次性、多实例一致、无密钥轮换负担。

### 15.7 对标依据

沿用 2026-11-23 前次研究（未新增联网核验）：Stripe idempotency key（服务端存储 24h）、GitHub sudo mode（服务端时效态势）、AWS MFA Delete（服务端开关）、OWASP synchronizer token（服务端状态）vs double-submit（无状态、绑定弱）。共性结论：**低频、高价值、破坏性操作一律服务端留痕；签名式无状态令牌只适用于高频且可容忍重放的场景**。

### 15.8 实施前必须核实的 3 个事实

1. 迁移号：当前工作区最大为 `v359`（属他人未提交 WIP），实施时取当时最大已提交号 +1；
2. 错误码：`meta/core` 下未找到集中错误码枚举，需确认是新建 `error_codes.py` 还是沿用各域常量；
3. 过期清理：`job_dispatcher` 已存在，需确认注册周期任务的方式后再接清理。
