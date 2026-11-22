# 平台编排/集成声明化 实现 Spec（含单一事实源审视）

> 版本：v1.0（2026-11-22）
> 状态：待评审
> 关联：
> - `docs/architecture/17-platform-orchestration-integration-declaration.md`（分析，v1.2 已按本文修正）
> - `docs/specs/spec-platform-metadata-completeness-2026-11-17.md`（种子完备性，已有实现）
> - `docs/specs/spec-platform-metadata-behavior-capabilities-2026-11-18.md` §15（`seeds:` 声明）
> - `docs/specs/spec-platform-layering-2026-11-22.md`（依赖守卫，与本 Spec 独立）

---

## 0. 单一事实源（SSOT）审视结论

先说最重要的发现：**平台已经有三套声明/校验机制，我们上一轮方案又差点增加第四套。**

| 机制 | 位置 | 输入源 | 作用 | 状态 |
|---|---|---|---|---|
| A. schema 校验 | `meta/tools/declaration_gate.py` + `meta/core/declaration_schema.py` | 对象 YAML（fields/actions/states/guards/defaults/validations/doc_flow） | 结构合法性 | 已有 |
| B. 种子声明比对 | `meta/core/seed_declaration.py` | 对象 YAML `seeds:`（types/numbering/permissions/control_parameters/doc_flow/menus/approval） | 声明 vs 库，只读 | 已有（TP-27/TP-32） |
| C. 种子生成 | `meta/core/seed_generator.py` | 同上 | YAML → 库种子 | 已有 |
| D. 完备性检查 | `meta/core/bo_completeness.py` | **Python 字典 `BO_SEED_REQUIREMENTS`** + 真实库 | 缺种子即 ERROR/WARN | 已有 |
| ~~E. 「平台要素清单」~~ | 上一轮方案提议新建 | — | — | **取消：与 D 重复** |

**结论：不新建机制，做三件事——统一入口、消除双源、补齐运行语义。**

---

## 1. 事实清单：唯一源与派生关系

| 事实 | 现有源 | 冲突/风险 | 选定唯一源 | 派生与校验 |
|---|---|---|---|---|
| 字段、默认值、校验、动作、状态、守卫 | 对象 YAML | 无 | **对象 YAML** | 运行时模型；A 校验 |
| 种子：类型/编号/权限码/控制参数/单据流规则/菜单 | YAML `seeds:` **与** `BO_SEED_REQUIREMENTS` | **双源**：同一事实两处维护，新增 BO 两处都要写 | **YAML `seeds:`** | C 生成；B/D 只核对；Python 字典降级为「例外覆盖」 |
| 审批结构（表、金额字段、标题、决策动作） | 对象 YAML `approval` | 与 `seeds.approval` 边界模糊 | **对象 YAML `approval`** | `approval_meta_loader` 读取；`seeds.approval` 只生成 policy 行 |
| 审批阈值/审批人 | 免审阈值：`control_parameters`（`pc_/sc_approval_threshold`）；路由分段：`approval_policy.steps.min/max_amount` | **不是重复**：前者决定「要不要审」，后者决定「几级审、谁审」 | 各自单一源 | 新增一致性校验：免审阈值 ≤ 最低审批段下限 |
| 工作流定义 | DB `workflows`（版本行） | 不可 diff/review；未来 YAML 会形成双源 | **YAML 声明** | 发布物化为 DB + `definition_hash`；hash 不一致即漂移告警 |
| 事件类型 | `change_event_types.py` 全局词表（created/updated/deleted/state_changed + 别名归一 + 扩展事件） | 订阅侧未校验；扩展事件散落字符串 | **`change_event_types.py`**（唯一词表） | 订阅校验；payload 默认对象全字段，按需 `event_payload` 裁剪 |
| 订阅 | `change_subscription` 对象 | 无 | 同左 | 只允许引用词表中的事件类型 |
| 集成连接/凭据 | `integration_connection` + 凭据服务 | 无 | 同左 | 只存 `credential_ref` |
| 集成字段映射 | 代码 | **缺声明** | **新增 mapping 对象** | 映射字段必须存在 |
| 通知模板/规则 | DB 对象 | 无 | 同左 | 模板变量引用字段 id |
| Case 生命周期 | `case_kernel/lifecycle.py`（status 固定）+ `case_types.stages`（DB）+ `approval_policy`（DB） | 三者是不同事实，但 stages 无声明/校验 | status 留在代码（平台不变量）；stages 走 `case_types` 并纳入 seeds 校验；审批走 policy | kernel 只解释，不含业务常量 |

> 判定规则：**同一事实只允许一个可写源**；其余角色只能是「派生」「缓存」「校验」，且必须能自动重建。

---

## 2. P0 任务（gate 侧，零运行时风险）

### P0-1 统一检查入口

**目标**：新 BO 只需跑一条命令，不会漏跑某个检查器。

**改动**
- 新增 `meta/tools/platform_check.py`：
  ```
  python -m meta.tools.platform_check --schema   # A：declaration_gate
  python -m meta.tools.platform_check --seeds    # B：seed_declaration
  python -m meta.tools.platform_check --db       # D：bo_completeness
  python -m meta.tools.platform_check --all      # CI 用
  ```
- 统一输出 JSON：`[{mechanism, level, bo, code, message, source}]`；退出码：有 ERROR=1。
- 只组合调用，不改 A/B/D 内部逻辑。

**验收**
- `--all` 对 `sales_quotation`、`purchase_contract` 输出 0 ERROR；
- 删除某 BO `seeds.numbering` 后 `--all` 退出码 1，错误指向 `seeds.numbering`；
- `--schema` 不连接业务库（纯静态）。

**回滚**：删除入口文件。

### P0-2 消除种子双源（棘轮）

**改动**
- `BO_SEED_REQUIREMENTS` 增加 `_LEGACY_ALLOWED` 集合，记录当前所有键；
- 新增测试：`set(BO_SEED_REQUIREMENTS) - _LEGACY_ALLOWED` 非空即失败（禁止新增 Python 需求）；
- 新 BO 一律写 YAML `seeds:`；
- 存量按域迁移，迁完从字典删除（只减不增）。

**验收**
- 在 `BO_SEED_REQUIREMENTS` 临时加一个 BO → 测试红；
- 迁移 1 个存量 BO 后条目减少，测试仍绿。

### P0-3 豁免留痕 + CI check 模式

**改动**
- 统一豁免文件 `meta/platform_exemptions.json`：
  ```json
  {"mechanism": "schema|seeds|db|layering",
   "key": "purchase_contract",
   "code": "MISSING_NUMBERING",
   "reason": "...",
   "justification": "...",
   "approved_by": "...",
   "expires": "2027-01-31"}
  ```
- 缺 `justification` 或 `approved_by` → 该豁免不生效（按 ERROR 报）；
- 过期 → ERROR；
- `platform_check --all --ci` 输出稳定排序，便于 diff。

**验收**：删除 `justification` 字段 → 对应问题重新变 ERROR；过期条目 → 失败。

---

## 3. P1 任务（运行语义，需改引擎/表）

### P1-1 工作流定义与在途实例

**核实结论（2026-11-22）：版本化与校验已具备；仅「YAML 作为定义源」可选。**

| 原计划 | 实际现状（证据） | 结论 |
|---|---|---|
| 发布期结构校验 | `workflow_definition.py` 在 `workflow_store.publish_workflow()` 写库前校验 nodes/edges（含非通用 DAG 断言） | 已具备 |
| 版本化 | `workflows` 多版本行；`workflow_run.workflow_version` 启动时固定 | 已具备 |
| 旧实例继续用旧版本（continue） | 运行行固定 `workflow_version`，不随新版本漂移；`workflow_store` 按 `(workflow_id, version)` 取节点 | 已具备 |
| migrate / terminate | 无（当前默认语义即 continue） | 暂不需要 |
| YAML 作为定义源 | 定义为 DB 运行数据（同 case_types 定位），无 YAML | 可选，不列为必做 |

**结论**：原 P1-1 的大部分目标已由现有 C1/C2 实现；`migrate` 等显式迁移语义在出现真实诉求前不实现。若未来确需 YAML 评审流，再单独立项「DB→YAML 导出 + hash 漂移告警」。

### P1-2 投递语义（outbox / inbox / DLQ）

**核实结论（2026-11-22）：本项已具备，不新建 outbox / inbox 表。**

| 原计划 | 实际现状（证据） | 结论 |
|---|---|---|
| 幂等 | `change_events.idempotency_key` + 部分唯一索引（`migrations/add_change_event_retry_columns.sql`）+ 接收前查重（`change_notification_service.py` L124–134） | 已具备 |
| 重试/退避 | `notification_delivery.retry_count / next_retry_at / last_error`，重试逻辑在 `alert_service` | 已具备 |
| DLQ | `migrations/v291__notification_delivery_dead_status.py`：`status='dead'` 终态 + 手动重试动作 | 已具备 |
| 事务性写入 | `datasource.transaction()` 已用于 `action_executor` 写路径 | 已具备 |
| 投递水位 | `meta/core/delivery_watermark.py`（零 DDL 只读推导，含 blocking 明细） | 已具备 |
| 仅剩差异 | 投递行级去重（同一 event 多订阅是正常业务，不应加唯一约束） | 不做 |

**结论**：只有在引入外部消息中间件（跨库/异步投递）时才需要 outbox；当前单库同步投递下，新建 outbox 属重复建设。原验收「同一 event 投两次只有 1 条」已由事件级幂等拦截覆盖。

### P1-3 事件契约（复用现有词表，不新建目录）

**现状（已核实）**：`meta/core/change_event_types.py` 已是唯一词表——canonical `created / updated / deleted / state_changed`、别名归一（兼容 create/update/state_change 等历史写法）、展示名、保留天数；`change_subscription.event_types` 已存类型列表。

**改动（增量，不新增 YAML 段）**
- `change_subscription.event_type(s)` 校验：必须 ∈ `CANONICAL_EVENT_TYPES` 或已在词表登记的扩展事件（如 `collab.inbound_exception`），否则 ERROR；
- 扩展事件只能改 `change_event_types.py`（带 owner / 日期注释），禁止散落字符串；
- payload 默认 = 对象字段全集；仅当需要裁剪时，在对象 YAML 加可选 `event_payload: [field...]`，由 A 校验字段存在。

**验收**
- 订阅未知事件类型 → 失败；
- `event_payload` 引用不存在的字段 → 失败；
- 历史订阅（别名写法）经 `normalize` 后仍可用。

### P1-4 集成安全

**数据模型**
- `integration_connection` 增：`signature_tolerance_seconds`（默认 300）、`credential_rotation_days`（默认 90）——已落地；
- **不新建 mapping 对象**：映射复用 `doc_flow_rules` 的 `field_map / transform / lookup_ref`
  （依据 `research-fusion-integration-2026-11-15.md` §8「不要新建第二套 mapping 引擎」、
  `spec-tenant-model-2026-11-17/spec.md` §3.8「不建 integration_mappings」）；
- 连接上增 `mapping_ref` / `mapping_version`（发布哈希），用于引用与版本对齐——已落地（可选字段，留空不校验）。

**映射复用范围（核实结论：三钩子已具备，无需新增引擎）**

| 钩子 | 现状（`DocFlowRule` + `rule_declaration_validator`） | 结论 |
|---|---|---|
| 条件 | `condition` 表达式 + `validate_expression` 静态校验（校验器 L320–325） | 已具备 |
| 表达式 | `transform` `{目标字段: 表达式}`，目标字段存在性 + 表达式合法性双重校验（L314–319） | 已具备 |
| 引用解析 | `lookup_ref` `{目标字段: 码表编码}`，仅校验目标字段存在（L301–313） | 缺「码表编码存在性」校验，待确认码表来源 |

因此本批工作量只有：`integration_connection.mapping_ref / mapping_version`（已落地）。
集成网关的运行时（读取规则、序列化、验签）单独排期，不在声明层。

非目标：不新建映射对象、不做可视化映射编辑器、不为集成复制一份映射规则表。

**校验**
- A 增加：YAML 中出现疑似明文密钥（`key/token/secret/password` 赋值且长度 > 16、非 `*_ref`/`${...}`）→ ERROR；
- 字段映射必须存在于对象声明。

**验收**：故意写明文 `api_key: abcd...` → gate 失败；映射未知字段 → 失败。

---

## 4. 顺序、兼容与回滚

| 批次 | 内容 | 依赖 | 回滚 |
|---|---|---|---|
| 1 | P0-1、P0-2、P0-3 | 无 | 删文件 |
| 2 | P1-3 事件目录 | P0-1 | 目录为增量，订阅回退裸字符串 |
| 3 | P1-2 投递语义 | P1-3 | 新表可停用，回退旧投递 |
| 4 | P1-1 工作流 | P0-1 | 保留 DB 定义，YAML 仅导出 |
| 5 | P1-4 集成安全 | P1-3 | 新增字段可选，默认关闭 |

**通用原则**：所有新增 YAML 段可缺省；缺省时行为与现在一致（零影响）。存量对象不强制迁移，迁移按域进行。

---

## 5. 测试矩阵

| 层 | 用例 |
|---|---|
| 静态 | 目录引用不存在 → ERROR；明文密钥 → ERROR；workflow 引用未知 action → ERROR |
| 种子 | 删除 `seeds.numbering` → 1 个 ERROR；声明与库不一致 → WARN；库多声明少 → 不报 |
| 运行时 | outbox 重投幂等；DLQ 不再重试；inbox 去重；workflow continue/migrate/terminate |
| 回归 | 现有 `test_bo_completeness.py`、`test_schema_migration_drift.py`、`test_declarative_write_paths.py` 全绿 |

入口：`python d:\filework\test.py --file <path>`（禁 pytest）。

---

## 6. 风险

| 风险 | 对策 |
|---|---|
| 四套检查器合并引发误报 | P0-1 只组合不改逻辑；先 `--json` 观察一周再进 CI 阻断 |
| YAML 双轨期 drift | 用 `definition_hash` 比对，先告警后阻断 |
| outbox 需要事务边界，现有引擎可能不支持 | 先确认写路径事务；不支持则该项拆为独立项目，不硬塞 |
| 事件目录成为新的手工维护清单 | 目录默认从对象 + 动作派生（`<object>.<verb>`），只在需要自定义 payload 时显式写 |
| 豁免文件变成垃圾桶 | 必填 justification + approved_by + expires；季度清理 |

---

## 7. 已研究结论（原待确认项）

| # | 原问题 | 结论与依据 | 决策 |
|---|---|---|---|
| 1 | 事件目录放对象 YAML 还是独立文件 | `change_event_types.py` 已是全局唯一词表（canonical + 别名归一 + 标签 + 保留天数），`change_subscription` 已存类型列表 | **都不新建**。订阅校验词表；自定义事件只加词表；payload 默认全字段，按需 `event_payload` |
| 2 | 审批阈值是否双源 | `control_parameters` 的 `*_approval_threshold` 是**免审阈值**（`sales_contract_guard_service` 使用）；`approval_policy.steps.min/max_amount`（v178）是**路由分段** | **不是重复**。各自单一源；新增「免审阈值 ≤ 最低段下限」一致性检查 |
| 3 | 写路径能否支持 outbox 同事务 | `datasource.transaction()` 已具备；`action_executor` 有 5 处写事务，`bo_api` 亦使用 | **P1-2 可落地**；outbox 与 `change_event` 同处写入，外部投递异步 |
| 4 | Case 生命周期以哪个为准 | status 状态机固定在 `case_kernel/lifecycle.py`（平台不变量）；stages 来自 `case_types.stages`（DB 配置）；审批来自 `approval_policies` + tasks。三者是不同事实，`case.yaml` 只声明字段 | status 留代码；**stages 纳入 seeds 声明 + platform_check**；审批留 policy；`case.yaml` 不承担生命周期 |
| 5 | workflow 的 YAML 源是否双轨 | 行业做法（Camunda/Temporal）都是「定义版本化 + 显式迁移」，不是长期双源 | **一次性从 DB 导出 YAML → 人工评审 → YAML 为唯一源**；双轨期只读比对 + hash 告警，不长期保留 |

> 原「三源风险」修正为「三类事实各自单源」，唯一缺口是 `case_types.stages` 无声明与校验。
