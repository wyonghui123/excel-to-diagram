# Spec：平台元数据行为能力（Metadata-Behavior Capabilities）

> 日期：2026-11-18　状态：草案（待确认）
> 触发来源：`spec-sales-quotation-object-model-2026-11-17.md` v1.4 实施复盘
> 关联 Spec：
> - `spec-bo-metadata-single-source-2026-11-11.md`（E1–E9：权限/DDL/动作加载/状态机/取号/门禁）
> - `spec-platform-metadata-completeness-2026-11-17.md`（枚举单源、BO 种子自检、schema 派生、迁移回滚）
>
> 定位：本文不重复 E1–E9，只补齐**从「结构元数据驱动」到「行为元数据驱动」的缺口**，
> 并把既有设计（E2/E4/E8/E9）作为前置依赖引用。

---

## 1. 背景与目标

### 1.1 背景

销售报价单（sales_quotation）从 P0 到 P2 的落地证明了平台的能力边界：

- **已经通用**：字段/索引/枚举、CRUD、审计、组织隔离、删除策略、字段校验、UI 元数据下发、控制参数解析、成本事实源（`calc_results`）、附件链接。
- **仍然手写**：DDL、类型/编号/权限/菜单/定价种子、7 个状态动作信封、审批任务规格、转化/修订/延期/复制与回链、守卫前置条件、批量过期、毛利预览、契约测试。

本次实施中实际发生的事故，全部指向同一类根因——**同一事实存在多份副本，且没有机器校验**：

| 事故 | 事实副本 | 后果 |
|---|---|---|
| 详情页 7 个动作 404 | YAML `ui_view_config.detail.actions` vs `bo_action_registrations.py` | 声明了但不可执行 |
| 审批链路断裂 | 审批任务规格 vs 决策动作映射 vs 动作注册 | 报价接受永久阻塞 |
| 审批状态可绕过 | 客户端提交 payload vs 持久化行 | 同包伪造 `approved` |
| 成本串单 | 订单/报价共用 `calc_results` 无隔离 | 毛利失真 |
| 种子漏登记 | 迁移 INSERT vs `bo_completeness` 手写清单 | 只在业务跑到时暴露 |
| 菜单/文档漂移 | 迁移种子 vs Spec 文档 | `/sales-quotation` vs `/sales-quotations` |

结论：**平台当前是「结构元数据驱动」，不是「行为元数据驱动」。** 本文目标是把行为层也纳入声明 + 校验 + 生成闭环。

### 1.2 业务目标

1. 新增一个单据 BO 时，手写面从「6 类文件」收敛为「YAML + 1 个业务策略插件」。
2. 五类单一事实源（结构、动作、种子、审批、成本）全部有机器门禁，漂移在 CI 阻断，而不是上线后暴露。
3. 既有 4 个已上线 BO（purchase_order / purchase_contract / sales_contract / sales_quotation）行为零变化。

### 1.3 涉众目标

- **研发**：新增对象只写声明与算法，不写 DDL/种子/信封/接线样板。
- **产品**：状态、动作、审批、转化规则在 YAML 可见可评审，不埋在 Python。
- **测试**：任意 BO 自动纳入契约测试，不需要为每个对象复制一套集成测试。
- **运维/实施**：种子可 `--check` 比对，迁移可生成草稿，过期扫描可按对象配置。

### 1.4 需求挖掘（7 维摘要）

| 维度 | 结论 |
|---|---|
| 意图 | 降低新增对象边际成本；消灭“声明了但没生效”的假元数据 |
| 涉众 | 研发（主）、测试、产品、实施；边缘场景为存量对象与豁免 |
| 引入 | YAML 行为声明块、检查器、生成器、动作工厂、前置条件 SPI、生命周期配置 |
| 逆向 | 未声明/声明错误/生成器重复执行/旧对象未迁移 → 必须 fail-fast 或显式豁免 |
| 集成 | 与 E2（DDL）、E4（状态机）、E8（YAML 动作加载）、E9（CI 门禁）强耦合，必须复用而非另起 |
| 完备性 | CRUD 之外补齐状态推进、审批决策、转化/修订/延期、过期、派生只读视图 |
| 质量 | 幂等、dry-run、结构化输出、可回滚、检查耗时可控 |

### 1.5 与既有 Spec 的关系（避免重复建设）

| 既有能力 | 来源 | 本文处理方式 |
|---|---|---|
| 权限码单源 + 自动入库 | E1/E7 | 直接复用；本文只做「动作权限存在性」校验 |
| DDL 单源（`sync_schema --diff --check`） | E2 | 前置依赖；本文只在其上增加「生成迁移草稿」（FR-009，Could） |
| 状态机单一派生 | E4 | 前置依赖；本文在其上增加「动作工厂 + 前置条件」（FR-005/006） |
| YAML 顶层 `actions:` 启动加载 | E8 | 前置依赖；本文增加「UI 动作 ↔ 行为动作」绑定校验（FR-001） |
| CI 元数据门禁 | E9 | 前置依赖；本文的检查器作为新 job 接入 |
| BO 种子完备性自检 | completeness P0-2 | 扩展为自动发现 + 生成器（FR-002/003） |
| 枚举单源、测试 schema 派生 | completeness P0-1 / P1-4 | 直接复用 |

---

## 2. 需求类型总览

| 类型 | 适用 | 证据来源 |
|---|---|---|
| 业务需求 | 是 | 报价单实施复盘、五类漂移事故 |
| 涉众需求 | 是 | 研发/测试/产品/实施角色目标 |
| 方案需求 | 是 | 检查器、生成器、动作工厂、生命周期框架 |
| 功能需求 | 是 | 第 3 节 FR-001–FR-012 |
| 非功能需求 | 是 | 第 4 节 NFR-001–NFR-007 |
| 外部接口需求 | 是 | 第 5 节 CLI / YAML schema / 注册元数据 / SPI |
| 过渡需求 | 是 | 第 6 节 存量对象迁移、兼容 shim、灰度开关 |

---

## 3. 功能需求

### FR-001 声明-实现一致性检查器（P0）

- **描述**：系统 MUST 提供一条可执行检查，遍历所有 YAML 与动作注册表，校验以下绑定：
  - C1：`ui_view_config.detail.actions[].id` / `list.row_actions[].id` 必须存在于 action registry，或显式标记为 `client_only: true`。
  - C2：`states.rules` 中每个用户可触发的状态边，必须有对应动作，或声明 `system_managed: true`。
  - C3：动作的 `permission_required` 必须存在于 `permissions` 种子/声明。
  - C4：动作 `object_type` 必须与 YAML 对象 id 一致（含子对象 `*_line`）。
  - C5：动作 input schema 必须包含 `org_scope.param_field` 声明的字段（沿用现有契约）。
  - C6（候选，见附录 A FR-P03，未确认前不实施）：`ui_view_config` 与派生事实输出字段必须有字段级权限声明或 `sensitive: true`。
- **验收标准**：
  - 删除 `accept_quotation_handler` 注册 → 检查 exit 1，定位到 `sales_quotation.yaml` 的动作 id。
  - 删除 `sales_quotation:update` 权限种子 → 检查 exit 1。
  - 当前主干全量 YAML → 0 error。
- **优先级**：Must
- **类型映射**：方案/功能
- **来源**：本次 7 个动作 404

### FR-002 种子完备性自动发现（P0）

- **描述**：`bo_completeness` MUST 从「手写清单 + WARN」升级为「自动发现 + ERROR」：
  - 库中存在某 BO 的 `type_definitions` 行，但 `BO_SEED_REQUIREMENTS` 无该 BO → ERROR（当前为 WARN）。
  - 声明来源优先从 YAML `seeds.types` 派生；迁移脚本必须登记 `SEED_MANIFEST`，否则检查失败。
- **验收标准**：新增一个只建类型、不登记 requirement 的 BO → 检查 exit 1。
- **优先级**：Must
- **来源**：报价类型种子手写两份

### FR-003 YAML 种子声明与幂等生成器（P1）

- **描述**：YAML 增加 `seeds:` 声明块，覆盖 `types / numbering / permissions / menus / pricing / control_parameters`；生成器支持三种模式：
  - `--check`：只读比对，输出缺失/漂移，CI 使用。
  - `--emit-migration`：产出幂等迁移草稿（默认模式，人工审阅后提交）。
  - `--apply`：仅限本地/测试库直接落库。
- **语义**：
  - 只新增缺失行，不覆盖业务已修改列；`--update` 显式开启才允许更新平台列（`name/status/sort`）。
  - 不删除任何行。
  - 同一输入重复执行，第二次输出 0 变更。
- **验收标准**：
  - 在 YAML 增加一个行类型 → `--check` 先红；`--emit-migration` 产出迁移；执行后 `--check` 绿；重复执行无变更。
  - 报价 v298/v299 的种子可用声明重建，且与现状逐行一致。
- **优先级**：Should
- **来源**：v298/v299 手写种子 + 手写 verify 循环

### FR-004 审批接线派生（P1）

- **描述**：动作注册 MUST 支持声明审批元数据，任务中心据此派生，不再维护按 object_type 的 dict：
  ```python
  approval={
      'title_field': 'quote_no',
      'app_id': 'sales',
      'title_prefix': '销售报价审批',
      'id_key': 'sales_quotation_id',
      'approve_action': 'sales_quotation.approve',
      'reject_action': 'sales_quotation.approval_reject',
  }
  ```
  - `approval_task_service` 优先读取注册元数据，`APPROVAL_TASK_SPECS` 保留为兼容 fallback 并输出弃用告警。
  - YAML 声明了审批动作但注册缺失 → FR-001 检查失败。
- **验收标准**：
  - 新增测试 BO，只声明元数据 → 提交自动建任务，approve/reject 可决策，不改 `approval_task_service`。
  - 报价单回归：审批中→通过→接受、审批中→驳回→拒绝 全通。
- **优先级**：Should
- **来源**：本次审批链路断裂

### FR-005 状态动作工厂（P1）

- **描述**：提供 `StateActionFactory`，根据声明生成动作 handler，统一实现：
  - 加载持久化行（不是客户端合并 payload）
  - 同态幂等
  - 允许来源态校验
  - 推进后复核（读库确认）
  - 关闭在途任务
  - 统一返回信封 `{success, data.new_status, message, code}`
- **声明字段**：`object_type / from_states / to_state / permission / close_tasks / required_params / side_effects / preconditions`。
- **验收标准**：
  - 报价 5 个状态动作（submit/accept/withdraw/cancel/reject）改为工厂生成，行为与现有测试逐项一致。
  - 非法态、幂等、任务作废三类用例通过。
  - 删除报价动作文件中的重复信封代码（允许保留业务专属副作用 hook）。
- **优先级**：Should
- **来源**：7 个动作手写信封

### FR-006 状态前置条件 SPI（P1）

- **描述**：提供 `TransitionPrecondition` 接口：
  ```python
  class TransitionPrecondition(Protocol):
      code: str                  # 失败码，如 SQ_ERR_PRICE_MISSING
      order: int                 # 执行顺序
      def check(self, ctx: TransitionContext) -> PreconditionResult: ...
  ```
  - `TransitionContext` MUST 提供：持久化抬头行、行项目、控制参数解析器、附件查询、`calc_results` 成本查询、当前操作人。
  - 内置实现：`StatusIn`、`ControlParamBool`、`ControlParamNumber`、`AllLinesPriced`、`MinMargin`、`AttachmentCategoryPresent`。
  - 失败必须返回稳定错误码，文案可配置。
- **验收标准**：
  - 报价的「过期/未定价/毛利/接单凭证/审批已通过」收敛为 5 个已注册前置条件，错误码与现状一致。
  - 客户端 payload 自带 `approval_status=approved` 时，前置条件读取持久化值并拒绝（防绕过用例）。
- **优先级**：Should
- **来源**：本次守卫绕过修复

### FR-007 单据生命周期框架（P2）

- **描述**：提供 `DocLifecycleService`，声明式支持 `convert / revise / renew / copy`：
  - 源 BO、目标 BO、抬头字段映射、行字段映射、回链字段
  - 转化记录（source/target/类型/时间/操作人）
  - 数量容差、重复转化策略、幂等键
  - 行复制时父链重映射（`parent_line_id` 旧→新）
  - 默认行过滤（按类型属性，见 FR-011）
- **验收标准**：
  - 报价转订单、修订、延期、复制全部走框架，语义与现有一致。
  - 二次转化默认拒绝（除非参数允许）；数量容差生效；备选行默认不转、显式选中可转。
- **优先级**：Could（先报价/订单/合同三对象验证，再推广）
- **来源**：本次 conversion_service 全文手写

### FR-008 派生事实注册表（P2）

- **描述**：YAML 声明只读派生视图，自动生成查询动作，不新增持久化列：
  ```yaml
  derived_facts:
    - name: margin_preview
      permission: sales_quotation:read
      sources:
        - table: calc_results
          document_type: sales_quotation
          semantic: cost
      formula: (revenue - cost) / revenue * 100
  ```
  - 强制携带文档域判别（`document_type`），禁止跨单据读取。
  - 输出字段可声明隐藏（成本仅授权角色可见）。
- **验收标准**：
  - 报价毛利预览由声明生成；无成本数据时返回 `null` 而非 0。
  - 订单/报价成本互不串读（隔离用例）。
  - `sales_quotations` 无任何成本列。
- **优先级**：Could
- **来源**：OQ-6 与 margin_preview 手写

### FR-009 迁移 DDL 差异生成（P2，扩展 E2）

- **描述**：在 `sync_schema --diff` 之上提供草稿生成：
  - 输入当前库 + YAML，输出 `CREATE TABLE / ADD COLUMN / CREATE INDEX` 迁移草稿。
  - 默认不生成 `DROP`；`--allow-drop` 显式开启。
  - 生成物必须通过「YAML 基线 + 全量迁移 → 0 漂移」测试。
- **验收标准**：YAML 新增一列 → 草稿只含 `ADD COLUMN`；重放后 drift 为 0。
- **优先级**：Could
- **来源**：v296 手写 DDL

### FR-010 有效期扫描通用化（P2）

- **描述**：YAML 声明：
  ```yaml
  lifecycle:
    expiry:
      date_field: valid_to
      from_statuses: [submitted]
      to_status: expired
      batch_size: 500
  ```
  平台自动提供 `{object}.expire_stale` 动作（支持 `dry_run`、`limit`），按声明执行。
- **验收标准**：报价删除专属 handler 后功能不变；新增测试 BO 只配置即可用。
- **优先级**：Could
- **来源**：本次 expire_stale 手写

### FR-011 类型属性替代编码硬编码（P1）

- **描述**：`type_definitions` 增加行为属性（迁移 v303）：
  - `line_role`：`standard | service | text | alternative`
  - `conversion_default`：默认是否参与全量转单（0/1）
  - 现有 `delivery_relevant` 保留。
  - 转化框架按属性判断，禁止在代码中硬编码 `SQL_ALT`。
- **验收标准**：`grep -R "SQL_ALT" meta/services` = 0；备选行默认排除、显式选中可转的用例通过；新对象配置 `line_role=alternative` 即生效。
- **优先级**：Should
- **来源**：本次 conversion_service 硬编码备选行编码

### FR-012 参数化契约测试套件（P0）

- **描述**：提供一套按 BO 自动参数化的契约测试，新对象无需新增测试文件即被覆盖：
  - schema drift（复用 completeness P1-4）
  - 种子完备性（FR-002）
  - 动作声明-实现一致（FR-001）
  - 权限存在性
  - 生命周期/派生事实配置自洽
- **验收标准**：
  - 新增一个仅有 YAML 的测试 BO，套件自动多出对应 case。
  - 删除任一 handler/种子/权限 → 对应 case 红。
- **优先级**：Must
- **来源**：本次为报价单独写 3 个测试文件

---

## 4. 非功能需求

### NFR-001 新增对象手写面

- **描述**：新增单据 BO 的必需手写文件 ≤ 1 个（业务策略插件）；其余由 YAML + 生成器产出。
- **度量**：以报价为基线（现状 6 类手写：DDL、种子、动作、审批、转化、测试），目标 1 类。
- **优先级**：Must
- **来源**：1.2 业务目标

### NFR-002 检查性能

- **描述**：全量 YAML（当前 220+ 对象）契约检查在 CI 上 ≤ 30s；单 BO 检查 ≤ 2s。
- **度量**：CI 日志耗时；本地 `Measure-Command`。
- **优先级**：Should

### NFR-003 幂等性

- **描述**：种子生成、动作执行、过期扫描、迁移草稿重复执行不产生额外副作用。
- **度量**：同一输入连续执行两次，第二次变更数 = 0。
- **优先级**：Must

### NFR-004 向后兼容

- **描述**：purchase_order / purchase_contract / sales_contract / sales_quotation 的行为、错误码、接口契约不变。
- **度量**：现有测试全绿；错误码快照比对。
- **优先级**：Must

### NFR-005 可观测性

- **描述**：检查/生成输出包含对象 id、动作 id、YAML 文件路径、字段名；支持 `--json` 供 CI 消费。
- **度量**：JSON schema 固定；失败可定位到文件。
- **优先级**：Should

### NFR-006 安全性

- **描述**：所有写操作默认 dry-run；生成器不删除数据；动作 handler 仅允许 `meta.services.actions.*` 命名空间（沿用 E8）。
- **度量**：越界 handler 启动 fail-fast；无 `--apply` 不写库。
- **优先级**：Must

### NFR-007 可回滚性

- **描述**：每项能力可独立开关（环境变量或配置），关闭后回落到现状路径。
- **度量**：关闭开关后回归全绿。
- **优先级**：Should

---

## 5. 外部接口需求

### IF-001 契约检查 CLI

- **类型**：CLI
- **入口**：`python -m meta.core.metadata_contract --check [--bo <id>] [--json]`
- **输出**：`{errors: [], warnings: [], checked_objects: N}`；exit 1 表示阻断。
- **错误处理**：YAML 解析失败 → 单条 error 指向文件，不中断其余对象。
- **来源**：FR-001/FR-002

### IF-002 YAML 行为声明扩展

- **类型**：元数据 schema
- **新增顶层键**：
  - `seeds:`（FR-003）
  - `derived_facts:`（FR-008）
  - `lifecycle.expiry:`（FR-010）
  - `approval:`（FR-004，允许放在 `actions[]` 内）
  - `actions[].behavior:`（handler / preconditions / effects）
- **约束**：不改变现有键语义；旧 YAML 无需迁移即可加载。
- **来源**：FR-003/004/008/010

### IF-003 动作注册元数据

- **类型**：Python API
- **入口**：`registry.register(..., approval=..., preconditions=[...], effects=...)`
- **兼容**：缺省参数时行为与当前一致。
- **来源**：FR-004/005/006

### IF-004 前置条件 SPI

- **类型**：Python Protocol
- **入口**：`meta.services.transition_preconditions.TransitionPrecondition`
- **契约**：`code / order / check(ctx) -> PreconditionResult`；异常视为失败并记录日志。
- **来源**：FR-006

### IF-005 生命周期/派生事实配置

- **类型**：YAML 声明
- **入口**：`lifecycle.conversion` / `derived_facts`
- **字段**：源/目标 BO、字段映射、回链、容差、幂等键、来源表与语义。
- **来源**：FR-007/008

### IF-006 迁移草稿生成 CLI

- **类型**：CLI
- **入口**：`python -m meta.tools.gen_migration --db <path> --emit <file> [--allow-drop]`
- **错误处理**：检测到破坏性变更但未加 `--allow-drop` → exit 2 并列出变更。
- **来源**：FR-009

---

## 6. 过渡需求

### TR-001 存量对象迁移顺序

- **描述**：按 sales_quotation → sales_contract/purchase_contract → purchase_order 顺序迁移到新机制。
- **策略**：每对象一个 PR；迁移前后错误码与行为快照比对；任一对象未迁移时旧路径继续可用。
- **回滚**：关闭对象级开关，恢复旧 handler / 旧 dict。
- **来源**：NFR-004

### TR-002 种子双轨过渡

- **描述**：已有迁移产生的种子保持历史；新声明只用于 `--check` 与后续对象。
- **策略**：首轮只启用 `--check`（不生成），存量差异进 `SEED_EXEMPTIONS`（含 owner + 过期日）；第二轮生成器接管新增对象。
- **回滚**：禁用生成器不影响已落库数据。
- **来源**：FR-002/003

### TR-003 审批兼容 shim

- **描述**：`APPROVAL_TASK_SPECS` / `DECISION_ACTIONS` 保留一个版本周期。
- **策略**：注册元数据优先；dict 命中时记录弃用告警；下一版本删除 dict。
- **回滚**：删除注册元数据即回落 dict。
- **来源**：FR-004

### TR-004 灰度开关

- **描述**：`METADATA_CONTRACT=enforce|warn`、`SEED_GENERATOR=off|check|emit`、`STATE_ACTION_FACTORY=off|on`、`DOC_LIFECYCLE=off|on`。
- **策略**：新对象默认 on，存量对象按对象白名单逐步 on。
- **回滚**：全部置 off 回到当前实现。
- **来源**：NFR-007

### TR-005 迁移与数据安全

- **描述**：新增列一律可空 + 幂等；不重建表；不删除列。
- **策略**：沿用 v302 模式（PRAGMA 先查后加）。
- **回滚**：列保留 stub，数据不丢。
- **来源**：FR-011

---

## 7. 约束与假设

### 7.1 技术约束

- YAML 是结构、种子、UI、行为的**唯一声明源**；Python 只承载不可配置的业务算法。
- SQLite：不支持 `DROP COLUMN` 的存量版本，迁移必须可空、幂等、可重放。
- 不引入新依赖；检查器与生成器只用标准库 + 现有 DataSource。
- 测试唯一入口 `python d:\filework\test.py --failed|--all|--single|--file`（禁止直接 pytest）。
- 契约检查必须能在「临时库 + 全量迁移」环境运行，不依赖线上库。

### 7.2 业务约束

- 报价的毛利口径、取价优先级、凭证类别、行类型集合属于对象专属，不纳入平台抽象。
- 既有 4 个 BO 的错误码是对外契约，不得因抽象而改变。
- 豁免必须有 owner 与过期日，禁止无限期豁免。

### 7.3 假设

- E4（`state_machine.py` / `transition_map()`）与 E8（YAML 动作加载 `bo_action_loader.py`）**当前均未落地**（2026-11-18 代码核实）→ 本 Spec 将其列为 M0 前置，或在 M1 内提供最小只读封装（见 TBD-4）。
- `calc_results` 已支持 `document_type + result_semantic` 判别 — 来源：本次已实现（Verified）。
- `bo_completeness` 的检查框架可复用扩展 — 来源：代码已存在（Verified）。
- YAML 解析器可承载新增顶层键且不影响旧对象 — 来源：待原型验证（TBD-1）。

---

## 8. 优先级与里程碑

| ID | 需求 | 优先级 | 理由 |
|---|---|---|---|
| FR-001 | 声明-实现契约检查 | Must | 成本最低、直接防 404/绕过 |
| FR-002 | 种子自动发现 | Must | 把 WARN 变 ERROR，堵漏登记 |
| FR-012 | 参数化契约测试 | Must | 让新对象自动纳入门禁 |
| FR-011 | 类型行为属性 | Should | 消灭编码硬编码，转化框架前提 |
| FR-003 | 种子生成器 | Should | 消灭手写 INSERT，存量重复最多 |
| FR-004 | 审批派生 | Should | 消灭三份审批事实 |
| FR-005 | 状态动作工厂 | Should | 消灭 7 个动作样板 |
| FR-006 | 前置条件 SPI | Should | 让守卫可声明、可组合 |
| FR-007 | 生命周期框架 | Could | 收益大但抽象风险高，先三对象验证 |
| FR-008 | 派生事实注册表 | Could | 毛利预览单点验证后再推广 |
| FR-009 | 迁移草稿生成 | Could | E2 已能检查，生成是增效 |
| FR-010 | 有效期扫描通用化 | Could | 单模式，低风险 |

**里程碑建议**

- **M1（P0，契约先行）**：FR-001、FR-002、FR-012。只加检查与测试，不改运行时行为。
- **M2（P1，行为声明）**：FR-011 → FR-003 → FR-004 → FR-005 → FR-006。报价作为首个迁移样板。
- **M3（P2，框架化）**：FR-007、FR-008、FR-009、FR-010。每项独立开关，按对象灰度。

**对标补充项（附录 A，未纳入上表主范围）**

| 批次 | 追加项 | 说明 |
|---|---|---|
| M1 | FR-P02（validate 模式）、FR-P03（C6 字段级安全规则） | 只扩展同一检查器与动作信封，不新增模块 |
| M2 | FR-P01、FR-P04（先两级）、FR-P05（warn）、FR-P06、FR-P11 | 与行为声明同批落地，报价为首个验证对象 |
| M3 | FR-P07、FR-P08、FR-P09、FR-P10、FR-P12 | 平台级基础设施，需单独立项评估 |

> 采纳范围与顺序见 TBD-12；未确认前不进入实现排期。

---

## 9. 变更 / 设计方案（RFC）

### 9.1 现状分析（As-Is）

**已通用**

- `meta/core/schema_generator.py`：YAML → 表结构。
- `meta/core/bo_framework.py`：CRUD + 审计 + 守卫拦截。
- `meta/services/bo_action_registry.py` / `bo_action_registrations.py`：动作注册与契约报告。
- `meta/core/control_parameter_resolver.py`：控制参数按维度首命中。
- `attachment_links` + `attachments.category`：凭证事实源。
- `calc_results(document_type, result_semantic)`：成本/金额事实源。

**手写与漂移点**

- `meta/migrations/v296__sales_quotation.py`：手写 DDL（应由 YAML 派生）。
- `meta/migrations/v298/v299`：手写类型/编号/权限/菜单/定价/参数种子。
- `meta/services/sales_quotation_actions.py`：5 个状态动作信封 + 行拒绝 + 过期 + 毛利预览。
- `meta/services/approval_task_service.py`：`APPROVAL_TASK_SPECS` + `DECISION_ACTIONS` 两份 dict。
- `meta/services/sales_quotation_conversion_service.py`：转化/修订/延期/复制 + 回链 + 备选行硬编码。
- `meta/services/sales_quotation_guard_service.py`：状态/定价/毛利/凭证前置条件手写。
- `meta/tests/test_sales_quotation_*.py`、`integration/test_sales_quotation_flow.py`：对象专属测试复制。
- `meta/core/bo_completeness.py`：`BO_SEED_REQUIREMENTS` 手写清单。
- YAML `ui_view_config.detail.actions` 与 registry 无绑定校验。

### 9.2 目标态（Target State）

```
YAML（唯一声明源）
 ├─ fields / states / rules / policies / ui / org_scope      → 已有：结构/UI/守卫
 ├─ seeds（types/numbering/permissions/menus/pricing/params）→ 生成器 → 迁移或直接落库
 ├─ actions[].behavior（handler/permissions/preconditions）  → 加载器 → registry
 ├─ approval（title/id/decision actions）                     → 任务中心派生
 ├─ lifecycle（conversion/expiry）                            → 生命周期/扫描服务
 └─ derived_facts（来源表/语义/公式）                          → 只读动作

代码（仅业务算法）
 └─ meta/services/<bo>_policy.py：定价来源、毛利口径、凭证类别、行类型语义

门禁（CI）
 ├─ metadata_contract（FR-001/002）
 ├─ 参数化 contract suite（FR-012）
 └─ schema drift / seed check / action contract（复用 E9）
```

### 9.3 详细设计

#### 9.3.1 模块划分

| 模块 | 职责 | 新增/改造 |
|---|---|---|
| `meta/core/metadata_contract.py` | 声明-实现五类校验、豁免管理、JSON 输出 | 新增 |
| `meta/core/seed_manifest.py` | YAML `seeds` 解析、`SEED_MANIFEST` 登记 | 新增 |
| `meta/tools/seed_generator.py` | `--check/--emit-migration/--apply` | 新增 |
| `meta/core/approval_registry.py` | 从 action 注册元数据派生任务规格 | 新增 |
| `meta/services/state_action_factory.py` | 生成状态动作 handler | 新增 |
| `meta/services/transition_preconditions.py` | SPI + 6 个内置条件 | 新增 |
| `meta/services/doc_lifecycle_service.py` | convert/revise/renew/copy + 回链 | 新增（从报价抽取） |
| `meta/core/derived_facts.py` | 派生事实解析与只读动作生成 | 新增 |
| `meta/tools/gen_migration.py` | DDL diff → 草稿 | 新增 |
| `meta/core/expiry_scanner.py` | 通用有效期扫描 | 新增 |
| `meta/services/bo_action_loader.py` | YAML 动作加载（E8 前置） | 复用/扩展 |
| `meta/core/state_machine.py` | 状态查询 API（E4 前置） | 复用 |

#### 9.3.2 数据模型变更

- 迁移 `v303__type_behavior_attributes.py`：
  - `type_definitions.line_role VARCHAR(20) DEFAULT 'standard'`
  - `type_definitions.conversion_default INTEGER DEFAULT 1`
  - 幂等 `PRAGMA` 检查；verify 断言列存在；回滚保留列。
- 不新增审批表：审批任务沿用现有 `tasks`。
- 不新增成本列：派生事实只读。

#### 9.3.3 动作元数据契约

```python
registry.register(
    'sales_quotation.accept',
    handler,
    object_type='sales_quotation',
    permission_required='sales_quotation:update',
    governance='audit_scope',
    org_scope={'param_field': 'org_id'},
    behavior={
        'from_states': ['submitted'],
        'to_state': 'accepted',
        'close_tasks': ['approval'],
        'preconditions': [
            'approval_approved', 'all_lines_priced',
            'acceptance_proof', 'min_margin',
        ],
    },
    approval=None,
)
```

- 工厂只负责通用骨架；`preconditions` 与 `effects` 通过注册表解析。
- 未注册的前置条件 id → 启动 fail-fast。

#### 9.3.4 主流程

**新增对象**：写 YAML → `seed --check` → `emit-migration` → 跑迁移 → `metadata_contract` → 参数化契约测试自动覆盖 → 只写策略插件。

**状态推进**：动作请求 → 加载持久化行 → 前置条件按 `order` 执行 → 工厂推进 → 复核 → 关闭任务 → 统一信封。

**审批**：提交动作创建任务（由 `approval` 元数据派生）→ 决策动作写 `approval_status` → 接受动作前置条件校验持久化审批状态。

**转化**：源单 → 生命周期配置选行（属性过滤）→ 复制抬头/行 → 回链 → 记录转化 → 父链重映射。

**过期**：扫描配置的状态与日期字段 → 逐单执行状态动作 → 返回清单；`dry_run` 只读。

### 9.4 备选方案

| 方案 | 优点 | 缺点 | 决策 |
|---|---|---|---|
| A. 全自动：YAML 直接生成所有代码与迁移并自动落库 | 手写最少 | 生成物难审、风险高、回滚难 | 拒绝（仅种子/迁移生成，动作仍注册） |
| B. 声明 + 检查器 + 生成器草稿（本文） | 可控、可审、可回滚 | 需人工审阅生成物 | **采用** |
| C. 维持手写 + 只加测试 | 改动最小 | 边际成本不降，漂移继续 | 拒绝 |
| D. 引入通用 DSL/流程引擎 | 表达力强 | 过度设计、学习成本、与现有框架冲突 | 拒绝 |

### 9.5 实施与迁移计划

**实施顺序**

0. M0（前置）：E4 状态机只读 API、E8 YAML 动作加载器。二者当前未落地；若排期不允许，M1 内先实现最小只读封装（状态边查询 + YAML 动作加载），后续再替换为 E4/E8 正式实现。
1. M1：检查器 + 自动发现 + 参数化测试（不改运行时）。
2. M2-a：`line_role/conversion_default` 迁移 + 转化框架改读属性。
3. M2-b：种子生成器（先 `--check`，再报价全量比对，再接管新增对象）。
4. M2-c：审批元数据派生 + 状态动作工厂 + 前置条件 SPI，报价首个迁移。
5. M3：生命周期、派生事实、迁移草稿、过期扫描，逐项灰度。

**风险与缓解**

| 风险 | 缓解 |
|---|---|
| 契约检查误报存量 YAML | 首轮 `warn` 模式 + 豁免（owner/过期日），只对新增对象 `enforce` |
| 生成器覆盖人工种子 | 默认只增不改；`--update` 显式；生成物走 PR 审阅 |
| 审批双轨导致双任务 | 注册元数据优先，dict fallback 仅覆盖未迁移对象；开关灰度 |
| 生命周期抽象过度 | 只抽 convert/revise/renew/copy 四操作；先三对象验证再推广 |
| 状态动作工厂行为偏差 | 迁移前对每个动作做「行为快照」（入参/出参/错误码），迁移后逐项比对 |
| SQLite 迁移不可回滚 | 全部 `ADD COLUMN` 可空 + PRAGMA 幂等；不重建表 |

**测试策略**

- 单元：检查器规则、种子解析、动作工厂、前置条件、生命周期映射、派生事实公式。
- 集成：临时库 YAML 基线 + 全量迁移 → `metadata_contract` 0 error；报价端到端（建单→提交→审批→接受→转单→回链）。
- 负向：删 handler / 删权限 / 删种子 / 伪造审批状态 / 备选行默认转单，均必须红。
- 回归：现有 4 个 BO 全量测试 + `test.py --failed`。

**回滚计划**

- 每项能力独立开关；关闭即回到当前实现。
- 生成器只产出草稿，未合并即无影响。
- v303 只加列，保留 stub。

---

## 10. TBD 清单

| ID | 事项 | 缺失信息 | 下一步 |
|---|---|---|---|
| TBD-1 | 行为声明位置 | 扩展 YAML 顶层 `actions[].behavior`，还是新建 `behavior:` 块？需确认与 E8 的加载器兼容 | 与 E8 实现对齐后定稿 |
| TBD-2 | 种子生成器默认模式 | `--emit-migration`（安全）还是 `--apply`（快）作为默认 | 倾向 emit，需确认 |
| TBD-3 | 审批元数据归属 | 放在 action 注册（运行时可读）还是 YAML `approval:`（可评审） | 倾向注册 + YAML 校验双写，需确认 |
| TBD-4 | E4/E8 前置如何补齐 | `meta/core/state_machine.py` 与 `meta/services/bo_action_loader.py` 均不存在（已核实）；是排 M0 独立落地，还是由本 Spec 自带最小封装 | 需确认排期与归属 |
| TBD-5 | 豁免预算 | 首轮允许多少存量豁免、由谁审批 | 需 PM 确认 |
| TBD-6 | 生命周期首批对象 | 是否只限报价/订单/合同，还是包含发票 | 需产品确认 |
| TBD-7 | 多状态轴口径（FR-P01） | 审批轴、履约轴是独立字段还是独立状态机实例；轴间约束写在哪里 | 需与状态机设计对齐 |
| TBD-8 | 版本链语义（FR-P06） | `revise` 生成新版本还是覆盖原单；`superseded` 是否为独立状态；唯一有效版本由谁校验 | 需产品确认 |
| TBD-9 | 元数据包边界（FR-P08） | 包的最小粒度（对象/模块/应用）；是否与现有 `apps/*/schemas` 对齐 | 需架构确认 |
| TBD-10 | 事件机制（FR-P09） | 本期是否引入 outbox 表；消费者是进程内还是独立 worker | 倾向 M3 前只留表结构 |
| TBD-11 | 并发控制（FR-P11） | 用 `version` 列还是 `updated_at` 条件更新；是否影响既有 4 个 BO | 需评估迁移成本 |
| TBD-12 | 对标补充的采纳范围 | A.3 的 12 项是否全采纳，还是只取 M1/M2 批次 | 需 PM 决策 |

---

## 11. FR-002 / FR-003 实施细化（第二次研究，2026-11-18）

> 定位：把两条「扫描全库」的高风险需求拆到可评审、可分阶段落地的程度。
> 本文只做设计与风险结论，未改代码。

### 11.1 现状事实（已核实）

| 事实 | 位置 |
|---|---|
| 完备性要求是 Python 字面量 `BO_SEED_REQUIREMENTS`，当前仅登记 4 个 BO | `meta/core/bo_completeness.py:47-116` |
| 检查项：types / numbering / default_type / permissions / doc_flow / control_parameters / approval_policy / org_scope | `bo_completeness.py:490-506` |
| 「已有类型种子但未登记」当前为 **WARN**，注册集合 = `BO_SEED_REQUIREMENTS ∪ EXEMPTIONS` | `bo_completeness.py:461-473` |
| 空清单 `EXEMPTIONS = {}`，结构为 `{bo: (reason, owner, expire_date)}`，无 owner 直接 ERROR、过期即恢复 ERROR | `bo_completeness.py:118-120` |
| 已有 CLI：`python -m meta.core.bo_completeness --check [--bo ...]`，不在服务启动时跑 | `bo_completeness.py:520-548` |
| 迁移由 `migration_runner` 管理：`schema_migrations` 表 + 名称/校验和/状态/耗时；迁移文件按 `vNNN__name.py` 线性执行 | `meta/core/migration_runner.py:53-67, 162-267` |
| **YAML 侧完全没有 `seeds:` 声明**（`grep '^seeds:' meta/schemas` = 0） | 本次核实 |

结论：FR-002 是「一行分级改动 + 一次全库清点」，FR-003 是「新增声明层 + 比对器 + 生成器」，二者风险不对称，必须分开落地。

**本次实测（2026-11-18，worktree 默认库 `meta/architecture.db`）**

| 阶段 | 结果 |
|---|---|
| 迁移前 | 43 ERROR / 2 WARN，全部为「缺表/缺种子」，无 `registration` 项（库仅部分迁移，结论不可用） |
| 执行全量迁移 | 265 条 SUCCESS；15 条 FAILED（`error=migration execution returned False`，均为路径式 `migrate(db_path)` 迁移，含 v177 采购订单对象） |
| 迁移后 | **11 ERROR / 11 WARN**；ERROR 全部来自 `purchase_order`（v177 未落种子），WARN 为 10 个未登记 BO + 1 条其他 |
| 附带修复 | `BO_SEED_REQUIREMENTS['sales_quotation']['numbering']` 由 `SQ` 修正为 `SQ_STD`（该校验字段要求头类型 code，原值导致 1 条假 ERROR） |

结论：TBD-13 的可执行清单已拿到 —— **未登记 BO = customer_invoice / fulfillment_order / project / receipt / requisition / service_request / shipment / transfer_order / transfer_shipment / vendor_invoice / work_order（10 个，实际列出 11 条 WARN 含 1 条非 registration）**；
`purchase_order` 的 11 条 ERROR 属环境缺陷（v177 失败），不是种子声明缺失。

### 11.2 FR-002 细化：WARN → ERROR

**分级矩阵**

| 场景 | 当前 | 目标 | 备注 |
|---|---|---|---|
| 库内有 `type_definitions.scope_bo`，清单无、无豁免 | WARN | **ERROR** | 主目标 |
| 同上，但有有效豁免（owner + 未过期） | WARN→豁免 | 保持豁免 | 不产生 issue |
| 豁免缺 owner / 已过期 | 已有 ERROR 逻辑 | 保持 | 不新增 |
| `type_definitions` 表不存在 | 返回空 | 保持空 | 避免空库/初始化阶段误报 |
| YAML 有 `seeds:` 声明但清单未登记 | 不可能 | **ERROR**（同一事实双源） | 与 FR-003 联动 |

**判定算法（替换 `_unregistered_with_seeds`）**

```text
registered = set(BO_SEED_REQUIREMENTS) | set(EXEMPTIONS)
declared   = set(load_yaml_seeds().keys())          # FR-003 提供；未实现时为空集
scopes     = SELECT DISTINCT scope_bo FROM type_definitions WHERE scope_bo IS NOT NULL
for bo in scopes - registered - declared:
    emit(level_of('unregistered'), bo, 'registration', ...)
```

`level_of()` 读配置（见下），默认 `error`。

**灰度开关（NFR-007 落地）**

- 配置键：`meta_completeness.unregistered_level`，取值 `error | warning`，默认 `error`。
- 上线首周允许各环境显式设为 `warning` 以便补登记；CI 必须用默认值，防止长期漂移。
- 环境变量覆盖：`META_COMPLETENESS_UNREGISTERED_LEVEL`（仅本地/过渡用）。

**落地前置（必须先做，否则 CI 直接红）**

0. 校验目标库完整性：`schema_migrations` 覆盖 `meta/migrations/*.py`（尤其 `doc_flow_rule` 等基础表）；未完成先跑迁移，否则清点全是假缺失。
1. 跑一次只读清点：`python -m meta.core.bo_completeness --check`（当前只有文本输出，随 FR-002 一并补 `--json`，便于统计与 CI 消费）。
2. 按三类处置：**补登记**（真实业务 BO）／**豁免**（历史/废弃对象，必须带 owner + 到期日）／**从 type_definitions 清理**（僵尸种子，另行评估，不在本需求内）。
3. 处置完成后再把默认级别切到 `error`。

**验收**

- 临时库只插一条 `type_definitions(scope_bo='demo_bo')` → `check_all()` 返回 `ERROR`。
- 同库给 `EXEMPTIONS['demo_bo'] = ('历史对象','owner','2099-01-01')` → 无 issue。
- 豁免到期日早于今天 → 恢复 `ERROR`。
- 主干全量库 → 0 ERROR（清点处置后）。

**风险**

| 风险 | 影响 | 缓解 |
|---|---|---|
| 清点出大量未登记 BO | CI 立即红 | 灰度开关 + 先补登记/豁免再切默认 |
| 测试库只建了部分表 | 误报 | 保留 `_table_exists` 守卫；测试用临时库显式构造 |
| 豁免成为永久垃圾桶 | 漂移复发 | owner + 到期日 + 过期 ERROR（已有机制） |
| 与 FR-003 双源 | 两处清单再次漂移 | FR-003 完成后 `BO_SEED_REQUIREMENTS` 只作 fallback 并输出弃用告警 |

### 11.3 FR-003 细化：YAML 种子声明与幂等生成器

**11.3.1 声明结构（新增顶层键 `seeds:`）**

```yaml
seeds:
  types:
    - {level: header, code: SQ_STD, name: 标准报价}
    - {level: line,   code: SQL_ALT, name: 备选行,
       line_role: alternative, conversion_default: false}
  numbering: SQ                       # 头类型必须挂接的序列 code
  permissions: [sales_quotation:create, sales_quotation:read,
                sales_quotation:update, sales_quotation:delete]
  menus:
    - {app: sales, path: /sales-quotations, permission: sales_quotation:read}
  pricing:
    - {code: SQ_DEFAULT, seed_class: structure}   # 业务数据用 business_data
  control_parameters:
    - {code: quote_default_validity_days, default: 30}
  doc_flow:
    rules: []
    source_bo: []
  approval_policy: null               # 允许显式空
```

约束：
- `seeds` 与 `BO_SEED_REQUIREMENTS` 字段一一对应，避免第二套词汇。
- 每条种子必须带 `seed_class`：`structure | reference | business_data`，默认 `structure`。
- `business_data`（价目表费率、默认价目行等）**不自动生成**，只做 `--check` 提示，防覆盖业务配置。

**11.3.2 自然键（幂等判定依据）**

| 类别 | 自然键 | 核实状态 |
|---|---|---|
| types | `(scope_bo, level, code)` | 已核实 |
| permissions | `code` | 已核实 |
| doc_flow_rules | `rule_id` | 已核实（检查函数读取） |
| control_parameters | `code` | 已核实 |
| numbering | 序列 `code` | 表名/列名实施时核实 |
| menus | `(app_id, path)` | 实施时核实 |
| pricing | 过程/价目表/价目行各自 `code` 或复合键 | 实施时核实，需先做 key audit |

> 自然键选错 = 重复插入。`pricing` 必须先做一次 key audit 才能进生成器。

**11.3.3 三模式语义**

| 模式 | 读 | 写 | 用途 |
|---|---|---|---|
| `--check` | YAML + DB | 不写 | CI 门禁；输出 drift 清单，`--json` 供流水线消费 |
| `--emit-migration`（默认） | YAML + DB | 只写一个新迁移文件 | 人工审阅后提交 |
| `--apply` | YAML + DB | 直接落库 | 仅本地/测试库；生产禁用 |

**11.3.4 drift 分类与输出**

```json
{
  "bo": "sales_quotation",
  "missing": [{"category": "types", "key": ["line", "SQL_ALT"]}],
  "extra":   [{"category": "types", "key": ["line", "SQL_OLD"]}],
  "modified":[{"category": "menus", "key": ["sales", "/sales-quotations"],
               "columns": ["name"], "from": "报价单", "to": "销售报价"}]
}
```

处置规则：
- `missing` → 生成 `INSERT`。
- `modified` → **默认只报告不生成**；`--update` 才生成对「平台列白名单」（`name / status / sort / label`）的 `UPDATE`。
- `extra` → **永不删除**，只报告（NFR-003）。
- `business_data` → 一律只报告。

**11.3.5 迁移草稿模板**

```python
# vNNN__<bo>_seed_sync.py  （由 seed_generator 生成，人工审阅后提交）
VERSION = NNN
NAME = '<bo>_seed_sync'

def migrate(ds):
    # 仅 INSERT OR IGNORE；不改既有行；不删除
    ...

def verify(ds):
    # 逐类按自然键计数，缺失即抛错
    ...

def rollback(ds):
    # 种子只增不删：rollback 为 no-op，仅记录说明
    ...
```

硬约束：
- 只生成**新**文件；已执行迁移的校验和不可变（`migration_runner` 会记录 checksum）。
- 生成物禁止 `DELETE` / `DROP` / `ALTER`。
- 生成后必须通过「YAML 基线 + 全量迁移 → `--check` 0 drift」测试。

**11.3.6 单一事实源收敛路径**

1. 阶段 A：YAML 只读声明 + `--check`，与 `BO_SEED_REQUIREMENTS` 并行比对，差异只告警。
2. 阶段 B：报价单试点 `--emit-migration`，产出与 v298/v299 等价的重建迁移（在临时库验证逐行一致）。
3. 阶段 C：`BO_SEED_REQUIREMENTS` 改为「从 YAML 派生 + 存量 fallback」，并输出弃用告警。
4. 阶段 D：删除 Python 字面量（另立任务，需全量回归）。

**11.3.7 验收**

- YAML 增加一个行类型 → `--check` 报 missing；`--emit-migration` 产出 `vNNN`；执行后 `--check` 无 drift；再执行一次变更数 = 0。
- 删除库中一行菜单 → `--check` 报 missing，且绝不生成 `DELETE`。
- 修改租户手工改过的菜单名 → `--check` 报 modified，默认不生成 `UPDATE`。
- 报价种子可用声明重建，与现有 v298/v299 结果逐行一致（在临时库比对）。

**11.3.8 风险**

| 风险 | 影响 | 缓解 |
|---|---|---|
| 自然键选错 | 重复行 / 幂等失效 | 先 key audit；生成器按自然键 `INSERT OR IGNORE` |
| 把业务数据当结构种子 | 覆盖价目表 | `seed_class` 分级；`business_data` 只报告 |
| `--update` 覆盖租户改动 | 生产事故 | 默认关闭；平台列白名单；更新前 dump 旧值到迁移注释 |
| 生成器产出与手写迁移不一致 | 双份事实 | 阶段 B 用报价做等价性验证 |
| 迁移 checksum 冲突 | 启动失败 | 只生成新文件，禁止改动已执行迁移 |
| 扫描 220 个 YAML 性能 | CI 变慢 | 只解析 `seeds:` 段；目标 ≤5s（NFR-002） |

### 11.4 建议实施顺序

1. **FR-002 前置清点**（只读，0 风险）：跑 `--check` 并导出 `registration` 清单（补 `--json` 后可脚本化）。
2. **FR-002 分级切换 + 灰度开关 + 单测**（小改动）。
3. **FR-003 阶段 A**：`seeds:` 解析 + `--check`（只读，无生成能力）。
4. **FR-003 阶段 B**：报价单 `--emit-migration` + 等价性测试。
5. **FR-003 阶段 C**：`BO_SEED_REQUIREMENTS` 派生/弃用告警。

### 11.5 新增 TBD

| 编号 | 问题 | 影响 |
|---|---|---|
| TBD-13 | 未登记 BO 的清点结果如何处置（补登记/豁免/清种子） | **已定，见 §13.2**：分批登记 + 1 个限时豁免 |
| TBD-14 | `pricing` 的自然键与 `seed_class` 归属 | **已定，见 §12 / §17**：配置面 13 对象（8 有基线 / 5 显式空），`rate_records` 不生成 |
| TBD-15 | `--update` 是否允许用于菜单/权限（租户可能改过） | **已定，见 §13.3**：默认 create-only，`--update` 字段白名单 |

---

## 12. TBD-14 结论：pricing 是否进本期生成器（2026-11-18）

> 依据：`meta/migrations/v123__pricing_chain_seed.py` 逐表审计（幂等守卫与插入语句）。
> 结论：**分层纳入，不整体纳入**——v123 播种链中的 structure 8 表进 `--check`，`rate_records` 排除在生成之外。
> 定价域配置面实为 13 对象（另 5 个无基线内容），全貌与修正见 §17。

### 12.1 自然键审计结果

| # | 表 | 自然键 | 键类型 | 证据 |
|---|---|---|---|---|
| 1 | `factor_catalogs` | `(object_type, field_id)` | 复合 | `_factor_exists(conn, object_type, field_id)` |
| 2 | `key_schemas` | `code` | 单列 | `_by_code(...)` |
| 3 | `lookup_sequences` | `code` | 单列 | `_by_code(...)` |
| 4 | `rate_types` | `code` | 单列 | `_by_code(...)` |
| 5 | `calc_procedures` | `code` | 单列 | `_by_code(...)` |
| 6 | `calc_procedure_steps` | `(calc_procedure_id, seq)` | 父键 | `_step_exists(conn, procedure_id, seq)` |
| 7 | `rate_tables` | `code` | 单列 | `_by_code(...)` |
| 8 | `rate_records` | `code`（派生 `PT_ITEM_<item_id>`）；语义键 `(rate_table_id, key_schema_id, keys, rate_type_id, valid_from)` | 派生 + 语义 | 生成 code 后 `_by_code` 守卫 |
| 9 | `pricing_determinations` | `code` | 单列 | `_by_code(...)` |

审计结论：**键本身不是障碍**（7 张单列 code，2 张父键/复合键，v123 已验证幂等写法）。

### 12.2 依赖拓扑（生成器必须按序解析 FK）

```text
factor_catalogs
key_schemas → lookup_sequences → rate_types → calc_procedures → calc_procedure_steps
                                                              ↘ rate_tables
rate_tables ─┬─ rate_records（还依赖 items 主数据）
             └─ pricing_determinations（还需 calc_procedures / lookup_sequences）
```

- 所有外键必须**按 code 反查 id**，禁止写死数字 id。
- 任一 code 解析失败 → 该条 drift 记 error，不猜测、不跳过。
- 拓扑排序失败（循环）→ 生成器 fail-fast。

### 12.3 分层结论

| 层 | 表 | 本期处理 | 理由 |
|---|---|---|---|
| structure | factor_catalogs / key_schemas / lookup_sequences / rate_types / calc_procedures / calc_procedure_steps / rate_tables / pricing_determinations | `--check` + `--emit-migration` | 纯平台结构，可按 code 幂等重建 |
| business_data | `rate_records` | **只读检查，不生成、不更新** | 价格是业务数据；依赖物料主数据；租户会改价 |
| 依赖数据 | `items` | 不纳入（主数据模块负责） | 价目行存在性以 item 存在为前提 |

> **口径修正（2026-11-18，见 §17）**：上表「structure 8」是 **v123 播种链中的配置对象**，
> 不是定价域配置面全集。定价域共 19 个对象，其中配置 13（另有 5 个无基线内容：
> `exclusion_group` / `allocation_rule` / `usage_group` / `pricing_period` / `external_rate_source`）。
> 本节的自然键逐表结论仍有效，仅表清单以 §17.2 为准。

### 12.4 若后续纳入 `rate_records` 的最小契约

1. 只允许 `seed_class: reference` 且物料存在的行生成 `INSERT`（与 v123 行为一致）。
2. 已存在的 code 一律跳过，**永不 `UPDATE` 价格**。
3. `valid_from` 必须显式声明，不允许「今天」隐式默认（否则每天生成不同迁移）。
4. 生成前对 `items` 做存在性预检，缺物料 → error 而非 skip（v123 现在是 print + skip）。

### 12.5 风险与工作量对比

| 维度 | 报价单种子 | pricing 种子 |
|---|---|---|
| 表数量 | 3（类型/编号/权限等 6 类断言） | 9 |
| 跨表 FK | 无 | 5 条链（含 2 条间接） |
| 复合键 | 无 | 2（factors、steps） |
| 主数据依赖 | 无 | items |
| 数据性质 | 结构为主 | 结构 + 业务价格 |
| 相对工作量 | 1x | **≥3x** |

### 12.6 建议

1. **FR-003 阶段 B 只做报价单**，把「解析 FK + 拓扑排序 + 等价性验证」在最小对象上跑通。
2. pricing 的 8 张 structure 表在阶段 B 之后单独立项；`rate_records` 永久保持 check-only，除非有明确的价目表发布流程（与 FR-P08 元数据包同期设计）。
3. 若时间紧，pricing 本期只落 `--check`（存在性 + code 引用完整性），不产出迁移草稿——这已能消除「价目链悄悄断裂」的主要风险。

---

## 13. TBD-13 / TBD-15 决策（2026-11-18）

> 证据：全量迁移后对 11 个未登记 BO 的只读库审计（类型行 / 编号序列 / 权限码 / 表行数 / doc_flow）+ `meta/schemas/*.yaml` 声明比对。

### 13.1 事实基线：WARN 不等于「僵尸对象」

| BO | 头类型 | 行类型 | 编号序列挂接 | YAML `numbering` | 业务键 | doc_flow 规则 | 处置 |
|---|---|---|---|---|---|---|---|
| customer_invoice | 4 | 5 | 4 | 有 | 有 | 1 | **B1** |
| vendor_invoice | 4 | 5 | 4 | 有 | 有 | 0 | **B1** |
| receipt | 1 | 0 | 1（RTV） | 有 | 有 | 3 | **B1** |
| transfer_shipment | 1 | 1 | 1（TRS） | 有 | 有 | 0 | **B1** |
| transfer_order | **0** | 3 | 0 | **有** | required | 3 | **B1**（先补头类型） |
| project | 4 | 0 | 0 | 无 | required | 0 | **B2** |
| requisition | 1 | 0 | 0 | 无 | nullable | 1 | **B2** |
| service_request | 1 | 0 | 0 | 无 | nullable | 0 | **B2** |
| shipment | 2 | 0 | 0 | 无 | delivery_no required | 4 | **B2** |
| work_order | 1 | 0 | 0 | 无 | required | 0 | **B2** |
| fulfillment_order | 1 | 0 | 0 | 无 | required | 0 | **B3** |

三条关键事实：

1. **11/11 都有 YAML schema、权限码与至少 1 个类型行**——它们是活跃声明对象，不是残留种子。所以「清种子」不是选项。
2. **`transfer_order` 是真缺口**：YAML 声明了 `numbering:`（`no_field: transfer_order_no`）+ 业务键 required，但库里只有 3 个行类型、**没有头类型**，于是没有 `number_sequence_id` 挂接点；一旦走单据创建会取号失败。这类缺口正是完备性检查要抓的，不能靠豁免掩盖。
3. **6 个 BO 未声明 `numbering`**，其中 4 个业务键 `required: true`（fulfillment / project / shipment / work_order）——意味着编号靠人工录入，重复风险由 UI 唯一约束兜底而非平台取号。这是**设计取舍**，不是漏配，检查器必须能区分二者。

### 13.2 TBD-13 决策：分批登记 + 1 个限时豁免

| 批次 | 对象 | 登记范围 | 前置 |
|---|---|---|---|
| **B1**（有 `numbering` 声明） | customer_invoice、vendor_invoice、receipt、transfer_shipment、transfer_order | types + numbering + permissions + doc_flow | transfer_order 先补头类型 + 序列种子 |
| **B2**（声明无编号） | project、requisition、service_request、shipment、work_order | types + permissions + doc_flow，`numbering: None` | 无 |
| **B3**（骨架） | fulfillment_order | 暂不登记，写 `EXEMPTIONS` | reason/owner/expire 三元组必填，到期自动恢复 |

配套规则（写入 `BO_SEED_REQUIREMENTS` 语义）：

- `numbering: '<code>'` = 必检；
- `numbering: None` = **显式不适用**，跳过；
- **键缺失** = 尚未声明 → 新增 WARN `numbering.undeclared`（当前与 `None` 同为静默跳过，无法区分「忘了」和「不适用」）。

B2 的 5 个对象若将来要平台取号，只需把 `None` 改成 code 并补序列种子，检查器自动升级为 ERROR。

### 13.3 TBD-15 决策：`--update` 字段白名单

现状事实（v177 / v187 / v109 等迁移一致）：

- `menus`：存在即 `[SKIP]`，从不更新；
- `menu_permissions` / `permissions`：`INSERT OR IGNORE`；
- 菜单退役走 `is_active = 0` + 迁移兜底，不物理删除。

即当前语义是 **create-only**。决策：

| 表 | `--update` 可写字段 | 永不覆盖 |
|---|---|---|
| `menus` | `menu_path`、`page_type`、`object_types`、`primary_object_type`、`bo_bindings`、`required_permissions`、`parent_menu`、`is_active`（仅置 1） | `menu_name`、`icon`、`color`、`sort_order`、`show_in_sidebar` |
| `menu_permissions` | `menu_path`、`required_permissions`、`required_any_permission`、`parent_menu`、`is_active` | `menu_name`、`sort_order` |
| `permissions` | **不更新**（语义变更 = 新增权限码） | 全部 |
| `type_definitions` | 仅 `status`：inactive → active | `name`、`default_type_id`、`number_sequence_id` |
| `number_sequences` | **不更新** | 全部 |

四条硬约束：

1. `--update` 默认 `--dry-run`，必须显式 `--apply` 才落库；
2. 禁止 `--update` 产生 `DELETE`；退役仍走 migration + `is_active = 0`；
3. 生成器（FR-003）**只产出 create-only 迁移**；drift 只报告，不自动写 UPDATE 迁移（多租户下会覆盖租户定制）；
4. 冲突时以「租户可改字段」为准，宁可少更新，不猜。

---

## 14. FR-002 分级设计（可执行稿）

### 14.1 级别模型

| 场景 | 默认级别 | `--strict` |
|---|---|---|
| 已登记 BO 的声明项缺失 | ERROR | ERROR |
| 未登记但已有类型种子 | **WARN** | **ERROR** |
| `numbering` 未声明（键缺失） | WARN | WARN |
| `approval_policy` 缺失 | WARN | WARN |
| 豁免已过期 | ERROR | ERROR |

### 14.2 灰度开关

- 环境变量 `META_COMPLETENESS_UNREGISTERED=warn|error`，默认 `warn`；
- CLI `--strict` 强制 `error`，且**不受 env 影响**（CI 专用，防本地开关污染）；
- 不引入 DB 配置：检查器必须能在空库 / CI 环境独立运行（沿用 `RULE_LOAD_ALLOW_UNKNOWN` 的既有模式）。

### 14.3 输出契约

`--json` 输出：

```json
{
  "summary": {"error": 0, "warn": 11},
  "issues": [{"level": "WARN", "bo": "...", "item": "registration",
              "message": "...", "fix_hint": "..."}],
  "registration": {"registered": [""], "unregistered": [""], "exempted": [""]}
}
```

退出码：`summary.error > 0` → 1；`--strict` 下 WARN 升级后同样影响退出码。

### 14.4 切换门禁（必须全绿才改默认值）

1. B1 + B2 共 10 个对象登记完成；
2. `transfer_order` 头类型 + 序列种子补齐；
3. `fulfillment_order` 豁免带 owner / expire；
4. `--json` + 单测（三态 numbering、过期豁免、strict 升级）；
5. CI 先跑 `--strict` 观察一个迭代，再考虑把默认值切到 error（可不切，`--strict` 已足够）。

### 14.5 验收

- 主干 `--check`：0 ERROR；
- `--strict` 在门禁完成后：0 ERROR；
- 夹具「未登记新 BO」：默认 exit 0 / `--strict` exit 1；
- 单测覆盖 `numbering` 三态与 `EXEMPTIONS` 过期。

---

## 15. FR-003 阶段 A / B 设计

### 15.1 声明结构（YAML `seeds:`）

```yaml
seeds:
  types:
    - {level: header, code: SQ_STD, name: 标准报价单, status: active}
  numbering:
    code: SQ_STD
    name: 标准报价单编号
    pattern: 'SQ-{DATE:yyyymm}-{SEQ:5}'
    date_field: quote_date
  permissions: [sales_quotation:create, sales_quotation:read]
  control_parameters: [quote_default_validity_days]
  doc_flow:
    - {rule_id: quote_line_release, source_bo: sales_quotation_line, pool: ...}
```

`seeds` 段可选；缺失 = 未声明，FR-002 按 13.2 的三态规则处理。pricing 等非 BO 表的种子放在 `meta/seeds/<domain>.yaml`（见 §16）。

### 15.2 阶段 A（只读，零生成）

- 新增 `meta/core/seed_declaration.py`：`load_seeds(schema_dir) -> {bo: SeedSpec}`；
- `--check` 增加来源：**只对声明了 `seeds` 的对象**做双向比对：
  - 声明有、库里没有 → ERROR；
  - 声明字段与库行不一致 → WARN（逐字段列差异）；
  - 库里有类型种子但 YAML 未声明 → 仍沿用 FR-002 的 registration WARN，**不新增噪音**。
- 验收：报价单的 `seeds` 与 v298/v297 实际种子逐项一致；`load_yaml_file` 对未知顶层键为忽略语义（已有行为，首个用例实测确认）。

### 15.3 阶段 B（只对 sales_quotation 生成）

- `--emit-migration --bo sales_quotation --out meta/migrations/vNNN__*.py`；
- 生成物固定模板：按依赖序 `SELECT ... WHERE 业务键` 守卫 + `[SKIP]`，**只 INSERT**；
- 版本号取 `schema_migrations` 最大值 + 1，且必须人工确认落盘路径（禁止改已有迁移）；
- **等价性测试**（三段）：
  1. 空库跑手写迁移 → dump 受影响的 5 张种子表；
  2. 空库跑生成迁移 → dump 同表；
  3. 归一化（去自增 id / `created_at` / `updated_at`）后逐行相等；
- 幂等：连跑两次，第二次全部 `[SKIP]`，DB 终态一致。

### 15.4 边界

阶段 B 只覆盖报价单这一最小对象，验证「解析 FK + 拓扑排序 + 等价性」；pricing 不在此阶段。

---

## 16. pricing 生成器立项（配置面 13 对象，其中 8 个有基线种子）

| 项 | 内容 |
|---|---|
| 范围 | **配置面 13 对象**（全貌见 §17.2）：<br>**有基线种子 8**：factor_catalogs、key_schemas、lookup_sequences、rate_types、calc_procedures、calc_procedure_steps、rate_tables、pricing_determinations<br>**无基线内容 5**：exclusion_groups、allocation_rules、usage_groups、pricing_periods、external_rate_sources（先决策「显式空」或「本期不声明」） |
| 明确排除 | `rate_records`（永久 check-only）、`items`（主数据模块负责）、`calc_results` / `calc_details` / `adjustments` / `allocation_results` / `cumulative_usages`（结果/交易，永不生成） |
| 承载文件 | `meta/seeds/pricing.yaml`——pricing 是 19 个 BO 组成的域，无单一 schema YAML；按对象分节声明（含 `records:` 形状，见 §17.3 F5） |

| 阶段 | 产出 | 验收 |
|---|---|---|
| P0 只读清点 | 19 对象分层现状（有声明 / 有种子 / 有菜单 / 有运行时引用）+ 依赖缺失报告 | 空库/全量库各跑一次，输出可复现 |
| P1 声明化 | `meta/seeds/pricing.yaml` 覆盖 13 个配置对象，按 seed_class A/B 分节（见 §17.7） | 8 个有基线对象与 v123 逐项一致；5 个无基线对象报「声明为空」而非「缺失」；C/D 类对象不出现在声明中 |
| P2 生成 + 等价 | `--emit-migration --domain pricing` | 空库生成后 `--check` 0 ERROR；再跑 v123 全 `[SKIP]`；生成物中无 `rate_records` 与任何结果表；`rate_tables.status='approved'`；dev / test / prod 生成物 hash 一致 |

风险与对策：

1. **code 反查失败** → fail-fast，不猜测、不跳过；
2. **`items` 依赖** → 生成前预检，缺物料记 ERROR（v123 现在是 print + skip）；
3. **`valid_from` 隐式今天** → 必须显式声明，否则每天生成不同迁移（v123 自身即用 `date.today()`，不可作为生成模板）；
4. **`rate_table` 发布态** → 生成的表必须 `approved`，`draft` 会让取价返回 `NO_RATE_TABLE`；
5. **排期**：必须排在 FR-003 阶段 B 之后，复用其解析器与迁移模板。

---

## 17. pricing 域对象全貌与 §12/§16 口径修正（2026-11-18）

> 结论：平台没有单一的 `pricing` BO，但 pricing 作为**业务域**完整存在——19 个 BO，
> 分为配置 / 业务数据 / 结果三层；condition、pricing procedure、金额费用计算三块能力均已实现，
> 缺的是**声明层与种子层**。§12.3 与 §16 原写的「8/9 表」是 v123 的播种链，不是域全貌。

### 17.1 三层能力与对象映射

| 能力层 | 对象链 | 运行时 |
|---|---|---|
| 条件技术（condition） | `factor_catalog` → `key_schema`（条件表）→ `lookup_sequence`（存取序列）→ `rate_type`（条件类型）→ `exclusion_group`（排斥组）→ `rate_table` → `rate_record`（条件记录）→ `pricing_determination` | `meta/core/lookup_resolver.py` |
| 定价过程（pricing procedure） | `calc_procedure` → `calc_procedure_step` | `meta/core/calc_procedure_executor.py` |
| 金额费用计算 | `calc_result` / `calc_detail` / `adjustment` / `allocation_rule` / `allocation_result` / `usage_group` / `cumulative_usage` | `meta/services/pricing_service.py`（`WRITEBACK_MAP`）、各单据金额服务、`meta/core/rounding.py` |

`pricing_service.WRITEBACK_MAP` 支持 price / cost / emission / tax / hours / quantity 六种结果语义，
说明该引擎是「通用确定与计算」，定价只是其中一个 `calc_procedure.result_semantic` 实例。
**不引入单一 pricing 单据对象**是正确设计（与 FR-011 泛化宿主一致），不是缺口。

### 17.2 域对象全貌（19）

| 层 | 对象 | 数量 | 生成策略 |
|---|---|---|---|
| 配置 | factor_catalog、key_schema、lookup_sequence、rate_type、exclusion_group、rate_table、calc_procedure、calc_procedure_step、pricing_determination、allocation_rule、usage_group、pricing_period*、external_rate_source* | 13 | 可声明 + 可生成 |
| 业务数据 | rate_record | 1 | 仅 reference 生成，永不 UPDATE 价格 |
| 结果 / 交易 | calc_result、calc_detail、adjustment、allocation_result、cumulative_usage | 5 | 永不生成（check-only） |

\* `pricing_period` / `external_rate_source` 的 M8 未开工；`init_menu_permissions.py` 明确不挂菜单，
避免「能配但配了不生效」。菜单口径：3 个聚合页（价目与取价 / 计算过程 / 结果与追溯）、
16 个 `object_list`；`calc_procedure_step` 为子对象，无独立菜单。

### 17.3 §12 与 §16 的五处偏差

| # | 偏差 | 证据 | 修正 |
|---|---|---|---|
| F1 | 「9 表」是 v123 播种链，不是域全貌 | `v123__pricing_chain_seed.py` 仅 9 张表 | 以 §17.2 的 19 对象为准 |
| F2 | 自然键审计漏 `exclusion_group` | `rate_type.exclusion_group_id` 引用、`lookup_resolver` 已实现；v123 写 `NULL` 且无种子 | 纳入配置面；基线段可显式空 |
| F3 | §16「structure 8」少算 5 个配置对象 | 缺 exclusion_group / allocation_rule / usage_group / pricing_period / external_rate_source | 范围改为「配置 13」，区分「有基线 8 / 无基线 5」 |
| F4 | v123 用 `date.today()` 作为 `rate_record.valid_from` | `v123` 第 246 行；与 §12.4「必须显式日期」矛盾 | 声明文件必须 pin 固定日期；生成物禁 `today` |
| F5 | FR-003 的 `SeedDeclaration` 形状不匹配 pricing | 现有字段仅 types / numbering / permissions / control_parameters / doc_flow；pricing 是 code 键业务行 | 新增 `records:` 声明形状（code + 字段值 + 依赖 code） |

### 17.4 立项修正

1. **范围**：配置面 13 对象；其中 8 个有基线种子（v123 的 9 表去掉 `rate_records`），
   5 个需先决策「显式空」或「本期不声明」。
2. **声明形状**：`meta/seeds/pricing.yaml` 按对象分节，新增 `records:`；不复用 types / numbering。
3. **拓扑**：factor_catalog → key_schema → lookup_sequence → rate_type → exclusion_group →
   rate_table → calc_procedure → calc_procedure_step → pricing_determination；
   rate_record 最后且仅 reference。
4. **发布态约束**：生成的 `rate_table.status` 必须为 `approved`；`draft` 会让取价直接返回 `NO_RATE_TABLE`。
5. **永不生成**：rate_record 的价格字段、calc_result、calc_detail、adjustment、allocation_result、cumulative_usage。
6. **check 范围**：13 配置对象 + rate_record 的引用完整性（`items` 存在性）；
   无基线内容的 5 对象报「声明为空」而非「缺失」。

### 17.5 与 §12 / §16 的关系

- §12.1 的自然键逐表结论仍有效，仅「表清单」以 §17.2 为准；
- §12.3 的「structure 8」解释为 **v123 播种链中的配置对象**，不是配置面全集；
- §16 的 P0/P1/P2 阶段划分不变，范围按 §17.4 执行；
- `rate_records` 永久 check-only 的结论不变。

### 17.6 对标：Oracle Fusion Pricing 与 SAP 条件技术

| 维度 | SAP（条件技术） | Oracle Fusion Pricing | 本平台 | 结论 |
|---|---|---|---|---|
| 取价键 | condition table + access sequence，最具体优先、首个命中 | 段 / 矩阵特征 + 规则顺序 | `key_schema` + `lookup_sequence` | 对等，保留 |
| 条件类型 | PR00 基价 / K007 客户特价 / RA01 折扣 / MWST 税 / VPRS 成本（统计） | 价目表 / 折扣表 / 成本表 / 运费表 + 定价规则 | `rate_type`（`rate_class` / `calc_type` / `sign` / `statistical` / `mandatory` / `manual_allowed`） | 对等 |
| 价目容器 | 条件记录含有效期与阶梯 | 价目表 in progress → approved；按币种/客户复制 | `rate_table`（type / currency / owner_org / status）+ `rate_record`（有效期 / 阶梯 / hit_policy） | 对等；发布态语义一致 |
| 定价过程 | 过程步骤（from/to、requirement、formula、subtotal、statistical） | 定价策略 = 有序规则 | `calc_procedure` + `calc_procedure_step` | 对等 |
| 过程确定 | 5 键：销售组织 / 分销渠道 / 产品组 / 单据定价过程 / 客户定价过程 | 业务单元 + 段 + 策略分配 | `pricing_determination`（sales_org / order_type / currency / seq / 有效期） | **较粗**：缺渠道 / 产品组 / 客户定价过程；本期不加，见 17.7 未采纳项 |
| 排斥取优 | exclusion group（best price / first） | 规则优先级 | `exclusion_group`（members / resolution） | 对等 |
| 成本价 | VPRS（统计性条件类型） | cost list | `rate_type.rate_class` **无 `cost`**，仅能落 `statistical` | **缺口 F6**：`WRITEBACK_MAP` 已支持 cost，语义在配置层丢失 |
| 配置搬运 | customizing 走传输；条件记录是主数据、**不进传输** | Functional Setup Manager 配置包导出/导入；价目表数据另走数据迁移 | `--emit-migration` | 对等；由此界定 `seed_class` 边界 |
| 发布/审批 | 条件记录靠有效期，无审批 | 价目表「填充完成 + 审批」后才可用 | `rate_table` draft → approved → inactive | 对等；基线生成必须 approved |

**F6（新增缺口）**：`rate_class` 枚举为 `price / discount_surcharge / tax / freight / statistical`，缺 `cost`。
采购价、内部结算价、转移定价目前只能伪装成 `statistical`，而 `pricing_service.WRITEBACK_MAP` 已支持
`cost` 回写。本期决策：**不改枚举**（避免动既有种子与 UI），在 `pricing.yaml` 中禁止用 `statistical`
承载成本价，成本价走 `rate_source=external_quote` + 单据侧成本字段；`cost` 枚举作为 P2 扩展点登记。

### 17.7 细化后的生成器契约

**① seed_class 四类**（生成器唯一分类轴）：

| class | 对象 | 日期 / 状态 | 生成策略 |
|---|---|---|---|
| A 结构 | factor_catalog、key_schema、lookup_sequence、rate_type、exclusion_group、calc_procedure、calc_procedure_step | 无有效期 | 可生成，create-only |
| B 有效期设置 | rate_table、pricing_determination | `valid_from` **必填且 pin 固定日期**；`rate_table.status=approved`、`pricing_determination.status=active` | 可生成，create-only |
| C 业务数据 | rate_record | 有效期必填；`status=active` | **永不生成价格**，仅 `reference` 且物料存在时插入 |
| D 运行时 | calc_result、calc_detail、adjustment、allocation_result、cumulative_usage | — | 永不声明、永不生成 |

**② 声明形状**（`meta/seeds/pricing.yaml` 示意，字段以各 schema 为准）：

```yaml
domain: pricing
declared_at: 2026-11-18        # 生成物日期唯一来源；禁 date.today()

records:
  factor_catalog:
    - object_type: sales_order
      field_id: customer_account_id
  key_schema:
    - code: KS_CUST_ITEM       # 键值用语义因子，生成时解析为 factor id
  rate_type:
    - code: PRICE_BASE
      rate_class: price
      calc_type: fixed
      lookup_sequence: {bo: lookup_sequence, code: LS_STD}   # 引用一律用自然键
  rate_table:
    - code: RT_STD_CNY
      type: standard
      currency: CNY
      status: approved         # 基线强制 approved
      valid_from: 2026-01-01   # 必填，禁 today
  calc_procedure:
    - code: CP_STD
      steps:
        - seq: 10
          rate_type: {bo: rate_type, code: PRICE_BASE}
  pricing_determination:
    - code: PD_STD
      rate_table: {bo: rate_table, code: RT_STD_CNY}
      calc_procedure: {bo: calc_procedure, code: CP_STD}
      lookup_sequence: {bo: lookup_sequence, code: LS_STD}
      seq: 100
      status: active
```

**③ 禁则**：禁数字主键；禁 `today` / 相对日期；禁 `rate_record` 价格字段进入生成；禁任何 D 类对象；
禁 `UPDATE`（`--update` 仅限 §13.3 白名单，且 pricing 域不使用）。

**④ 验收矩阵**：空库生成 → `--check` 0 ERROR；再跑 v123 全 `[SKIP]`；dev / test / prod 三库生成物
hash 一致（日期已 pin）；生成物无 `UPDATE` / `DELETE` / `rate_records` / 结果表；
生成的 `rate_table.status='approved'`、`pricing_determination.status='active'`。

**⑤ 未采纳项（记录原因）**：
- SAP 五键确定的渠道 / 产品组 / 客户定价过程 —— 当前订单无渠道/事业部字段，加了是空字段，等业务引入再加；
- SAP requirement routines / alternative calculation / condition supplements —— `calc_type=formula` + `element_type` 已可表达，暂不脚本化；
- Fusion guidelines（price/net/margin 容忍度）—— 属订单执行控制，不是取价配置；
- Fusion price book（捆绑）—— 由 `calc_procedure` 多步骤表达，不引入新对象。

> 参考：Oracle Fusion Cloud SCM *Administering Pricing*（价目表 / 折扣表 / 定价策略）、
> Oracle *Using Functional Setup Manager*（配置包迁移）；SAP SD 条件技术
> （condition table / access sequence / condition type / pricing procedure / procedure determination / exclusion group）。

---

## 附录 A：头部产品对标与遗漏补充（2026-11-18）

> 目的：用成熟平台（Salesforce / Dynamics 365 / SAP / ServiceNow / NetSuite / Odoo / Palantir Foundry）
> 的既有形态反查本文 FR-001–FR-012 的覆盖盲区。**对标结论不自动成为本期范围**，
> 逐项标注「已有对等能力 / 方向一致但能力不足 / 本文完全遗漏」，遗漏项以 FR-P 编号进入候选池。

### A.1 对标样本与取样口径

| 产品 | 取样机制 | 对本 Spec 的价值 |
|---|---|---|
| Salesforce | ApprovalProcess 元数据、FieldPermissions、Metadata API/Sandbox、CPQ Amendment/Renewal | 审批/字段安全/元数据发布/版本链 |
| Dynamics 365 | managed/unmanaged solution、字段安全配置文件、Status + Status Reason | 元数据包依赖、多状态轴 |
| ServiceNow | Flow Designer、Ask for Approval（固定 1 Requested / 2 Approved / 3 Rejected）、State Models、并行审批 | 审批状态与单据状态分轴、状态模型可视化 |
| NetSuite | SuiteFlow（状态 + 按钮 + 转移，Pending Approval 锁记录） | 验证 FR-001/FR-005；记录锁 |
| Odoo | `@api.depends` + `store=True` 声明式依赖重算 | 验证 FR-008 方向；暴露「派生 vs 存储计算字段」缺口 |
| Palantir Foundry | Ontology Action 的 `validate / execute / both`、`response.validation`、AIP Evals 仿真 | 动作预检/仿真（FR-006 的超集） |
| SAP | 系统状态 + 用户状态、单据流 | 多状态轴对照（公开资料颗粒度有限，仅作旁证） |
| 通用架构 | Transactional Outbox（业务写与事件同事务落 outbox 表） | 领域事件一致性 |

### A.2 能力矩阵

图例：✅ 产品化能力　◐ 部分/需二次开发　— 无对应或不成体系。最后一列为本文现状判定。

| 能力 | SF | D365 | SN | NS | Odoo | PL | SAP | 本平台现状 |
|---|---|---|---|---|---|---|---|---|
| 元数据包 + 依赖清单 + 导入校验 | ✅ | ✅ | ◐ | ◐ | ✅ | ◐ | ◐ | **—**（线性迁移脚本，无依赖声明） |
| 多级 / 并行审批 | ✅ | ◐ | ✅ | ◐ | — | — | ◐ | **—**（单级任务规格） |
| 审批委托 / 超时升级 | ✅ | ◐ | ✅ | — | — | — | ◐ | **—** |
| 动作预检 / 仿真（不落库） | ◐ | ✅ | ◐ | — | — | ✅ | ◐ | **◐**（个别动作有 dry_run，非统一契约） |
| 声明式计算字段 / 汇总 | ✅ | ✅ | ◐ | ◐ | ✅ | ◐ | ✅ | **◐**（仅 FR-008 只读派生视图，未覆盖存储计算列） |
| 字段级安全 | ✅ | ✅ | ◐ | ◐ | ◐ | ◐ | ✅ | **◐**（`field_permissions` 表存在，未纳入契约门禁） |
| 多状态轴（状态 + 状态原因 + 子状态） | ◐ | ✅ | ✅ | ✅ | ◐ | — | ✅ | **◐**（审批状态是普通字段，不进状态机） |
| 单据版本链 / 改约（amendment/renewal） | ✅ | ◐ | — | ◐ | — | — | ✅ | **◐**（转化记录 + 回链，无版本语义） |
| 状态模型可视化 / 校验 | ◐ | ◐ | ✅ | ✅ | ◐ | — | ◐ | **—** |
| 时间触发自动化（到期/提醒/升级） | ✅ | ◐ | ✅ | ✅ | ◐ | ◐ | ✅ | **◐**（仅 FR-010 过期扫描） |
| 领域事件 / Outbox | ✅ | ◐ | ✅ | — | ◐ | ✅ | ✅ | **—** |
| 并发控制 / 记录锁 | ✅ | ✅ | ◐ | ✅ | ◐ | ◐ | ✅ | **—**（无 version/条件更新约定） |
| 种子/配置分层（基线 vs 覆盖） | ◐ | ✅ | ◐ | ◐ | ✅ | ◐ | ✅ | **◐**（FR-003 只增不改，无覆盖层语义） |
| 审计 / 组织隔离 / 附件 / 成本事实源 | ✅ | ✅ | ✅ | ✅ | ✅ | ◐ | ✅ | **✅（已有对等能力，不新增）** |

### A.3 候选补充需求（FR-P01 – FR-P12）

> 编号独立于 FR-001–FR-012，避免与已确认范围交叉改写；若采纳，再并入正文对应章节。

**FR-P01 多状态轴（P1 / M2）**
- 描述：状态机声明区分为「主状态轴」与「辅助轴」（审批轴、履约轴），辅助轴取值受主状态约束（例：`approval_status=approved` 仅允许出现在 `submitted`）。
- 现状差异：当前审批状态是普通字段，只能靠 FR-006 前置条件读取，无法声明「某轴在某主状态下是否可写」。
- 验收：YAML 声明 2 个轴 → 非法组合被守卫拒绝并返回稳定错误码；FR-001 检查覆盖轴取值引用。
- 对标：Dynamics Status/Status Reason、ServiceNow 审批状态与记录状态分离。

**FR-P02 动作预检 / 仿真统一契约（P1 / M1 追加）**
- 描述：所有有副作用的动作统一支持 `mode=validate|execute`（默认 `execute`）；`validate` 只做前置条件与入参校验，返回 `{ok, errors[], warnings[], would_change[]}`，不写库、不建任务、不发事件。
- 现状差异：`expire_stale` 有 `dry_run`，`convert/accept` 没有，前端无法「先预检再确认」。
- 验收：报价 accept/convert 提供 validate；validate 调用后行数、任务数、状态零变化（快照比对）。
- 对标：Palantir ActionConfig `validate/execute/both` + `response.validation`；AIP Evals 仿真不污染真实数据。

**FR-P03 字段级安全纳入契约门禁（P1 / M1 追加）**
- 描述：FR-001 增加 C6 规则——`ui_view_config` 与派生事实输出中出现的字段，必须存在 `field_permissions` 声明或显式 `sensitive: true`（敏感字段默认不下发、不参与列表默认列）。
- 现状差异：`field_permissions` 已有表与运行时能力，但契约检查完全没覆盖；FR-008 的成本字段可见性目前无机器保障。
- 验收：把某成本字段从 YAML 标为 `sensitive` → 非授权角色列表/详情不返回该字段；检查器对未声明敏感字段报 error。
- 对标：Salesforce FieldPermissions、Dynamics 字段安全配置文件。

**FR-P04 审批策略扩展（P2 / M2）**
- 描述：FR-004 的 `approval` 元数据扩展为策略：多级（按金额/组织/类型路由）、会签/或签、委托、超时自动升级或自动通过。
- 现状差异：现在只有单级「建任务 → 通过/驳回」，与报价实际业务（大额多级）不匹配。
- 验收：声明两级审批 → 一级通过后生成二级任务；超时按策略升级；委托关系生效且审计留痕。
- 对标：Salesforce ApprovalProcess 多步 + Advanced Approval Delegation、ServiceNow 并行审批。

**FR-P05 元数据变更影响分析（P2 / M2）**
- 描述：基于「字段 → 动作 → 审批 → 派生事实 → 测试」引用图，输入一个 YAML 字段/动作改动，输出受影响清单；CI 以 warn 模式运行。
- 现状差异：改一个字段只能靠人肉 grep，报错发生在运行期。
- 验收：删除报价 `valid_to` → 输出引用它的守卫、动作、测试文件与行号。
- 对标：Dynamics solution 依赖检查、Salesforce 元数据依赖 API。

**FR-P06 单据版本链 / 改约语义（P2 / M2）**
- 描述：在 FR-007 生命周期框架上补「版本」维度：`revise` 生成新版本（version_no + previous_id），原单转 `superseded`；`renew` 生成新单并保持业务连续；支持「以最新版本为准」的唯一有效版本约束。
- 现状差异：现只有转化记录与回链，`revise` 是覆盖还是新版本未定义（见 TBD-8）。
- 验收：二次 revise 产生 v2 且 v1 只读；按源单可回溯完整版本链；唯一有效版本约束可被守卫校验。
- 对标：Salesforce CPQ Amendment/Renewal、SAP 变更单据。

**FR-P07 声明式计算字段与汇总（P3 / M3）**
- 描述：区分三类派生——`derived_fact`（实时只读，FR-008）、`computed_stored`（写库、依赖变更重算）、`rollup`（子表汇总到抬头）。声明依赖字段与重算触发点。
- 现状差异：目前只有第一类；订单/报价的金额与毛利靠手写计算，依赖关系不可见。
- 验收：声明 `rollup` 行金额 → 抬头总额；改行金额后抬头自动重算；重算触发点可在 YAML 查看。
- 对标：Odoo `@api.depends` + `store=True`、Salesforce 公式字段、Dynamics 汇总字段。

**FR-P08 元数据包与发布通道（P3 / M3）**
- 描述：把「平台基线」与「业务包」分层：每个包声明依赖包/版本/所需对象与权限；导入前做依赖与冲突校验；支持按包回滚。
- 现状差异：迁移是全局线性序列，无法回答「这个对象属于哪个包、依赖谁、能否单独发布」。
- 验收：新增包声明依赖 `sales_quotation` → 缺依赖时导入失败并给出缺失清单；包级回滚不影响其他包。
- 对标：Dynamics managed/unmanaged solution、Odoo module 依赖。

**FR-P09 领域事件与 Outbox（P3 / M3）**
- 描述：状态推进/审批决策/转化在**同一事务**内写入 outbox 表，异步消费者按事件类型订阅；事件含 `aggregate_type/aggregate_id/event_type/payload/occurred_at`。
- 现状差异：无事件机制，跨模块联动只能同步调用，失败即丢。
- 验收：接受报价与 outbox 记录同事务提交（人为制造下游失败不影响主事务）；重复投递幂等。
- 对标：Transactional Outbox 模式、Salesforce Platform Events。

**FR-P10 时间触发自动化（P3 / M3）**
- 描述：在 FR-010 之上抽象「定时规则」：`on_date_field + offset + condition + action`（到期前提醒、逾期升级、自动关闭），统一由扫描器驱动，支持 dry_run 与批次上限。
- 现状差异：FR-010 只覆盖「过期置态」一种形态。
- 验收：声明「到期前 3 天提醒」→ 生成提醒事件；同一单据同一规则只触发一次。
- 对标：ServiceNow Flow Designer / SLA、Salesforce 时间相关工作流。

**FR-P11 并发控制与记录锁（P2 / M2）**
- 描述：单据抬头增加 `version` 乐观锁；状态推进、审批决策、转化使用「读版本 → 条件更新 → 版本+1」；审批中的单据禁止并发修改关键字段。
- 现状差异：现有实现无版本列，两个并发决策可能都成功。
- 验收：并发两次 accept 只有一次成功，另一次返回 `SQ_ERR_VERSION_CONFLICT`；审批中修改金额被拒。
- 对标：NetSuite Pending Approval 锁记录、Dynamics 乐观并发。

**FR-P12 种子分层与覆盖语义（P2 / M3）**
- 描述：FR-003 增加三层：`platform baseline`（随平台升级，可被覆盖）、`package seed`（包内声明）、`tenant override`（业务手工修改，永不被生成器覆盖）；生成器输出需标注本次跳过/覆盖了哪些层。
- 现状差异：FR-003「只增不改」在多租户/多环境升级时会漏掉平台侧修正。
- 验收：平台修正一条菜单名 → 未被租户覆盖的环境更新、被覆盖的环境跳过并报告。
- 对标：Dynamics 托管层/非托管层、Odoo 模块数据 `noupdate`。

### A.4 对标验证结论（对既有 FR 的确认与修正）

| 既有 FR | 对标结论 | 处理 |
|---|---|---|
| FR-001 声明-实现一致 | NetSuite SuiteFlow 的「状态 + 按钮 + 转移」三件套必须同源，验证方向正确；但缺字段级与轴级检查 | 追加 C6（FR-P03）、轴取值引用（FR-P01） |
| FR-004 审批派生 | Salesforce ApprovalProcess 证明「审批是元数据而非代码」；但其能力远不止单级 | 保持 FR-004 为最小闭环，策略扩展拆 FR-P04 |
| FR-005 状态动作工厂 | 与 ServiceNow/NetSuite 的「转移即动作」一致，方向正确 | 不改 |
| FR-006 前置条件 SPI | Palantir 把「校验」与「执行」做成同一动作的两种模式，比纯前置条件更完整 | 拆出 FR-P02，FR-006 保持只读校验职责 |
| FR-008 派生事实注册表 | Odoo 证明「声明依赖 + 触发重算」是成熟做法；本文只覆盖不落库视图 | 保留 FR-008，存储计算/汇总另立 FR-P07 |
| FR-010 有效期扫描 | ServiceNow/NetSuite 均为通用定时规则的特例 | 保留 FR-010 为最小实现，通用化拆 FR-P10 |
| FR-003 种子生成器 | Dynamics 分层证明「只增不改」在升级场景不足 | 保留 FR-003，分层拆 FR-P12 |
| 全局：元数据发布 | 头部产品均以「包 + 依赖 + 版本」发布元数据，本文完全缺失 | 新增 FR-P08（M3） |

### A.5 结论与建议

1. **已有对等能力、不应重复建设**：审计日志、组织/数据隔离（RLS）、附件链接、成本事实源（`calc_results`）、取号、软删除、枚举单源。对标仅用于确认口径，不新增需求。
2. **本文方向被验证**：FR-001/004/005/006/008/010 均能在头部产品找到同构机制，说明「行为元数据化」路线正确，不需要推翻。
3. **确认的 12 项遗漏**：按成本与风险分批——
   - **M1 追加（低成本、纯检查/只读）**：FR-P02（仅 validate 契约与报价两动作试点）、FR-P03（仅契约检查规则）。
   - **M2 追加（与行为声明同批）**：FR-P01、FR-P04（先两级）、FR-P05（warn 模式）、FR-P06、FR-P11。
   - **M3 追加（平台级基础设施）**：FR-P07、FR-P08、FR-P09、FR-P10、FR-P12。
4. **明确不做（本期）**：不做可视化状态图编辑器、不做事件总线中间件、不做 CPQ 级定价引擎；三者均超出「消灭手写样板与事实漂移」的原始目标。
5. **不改变 M1 主线范围**：M1 仍以 FR-001/002/012 为主体，FR-P02/P03 只作为「同一检查器内的附加规则 + 一个 validate 模式」，不引入新模块。

### A.6 实施状态（2026-11-18）

本轮已落地（主干 0 error、相关回归全绿）：

| 项 | 实现位置 | 状态 |
|---|---|---|
| FR-001 C1/C2/C3/C4 | `meta/core/metadata_contract.py`（`python -m meta.core.metadata_contract --check`） | 已实现；C1/C3/C4 为 error，C2 首轮 warning（191 条存量灰名单） |
| FR-P03 C6 | 同上：中心敏感字段清单中的字段不得出现在列表默认列 | 已实现（error） |
| FR-P02 预检 | `sales_quotation_actions._transition(mode=validate)` 覆盖 submit/accept/withdraw/reject/cancel；`convert(dry_run=True)` | 已实现；预检不写库、不取号、不建任务 |
| FR-012 参数化契约测试 | `meta/tests/test_metadata_contract.py`（含主干 0 error 断言） | 已实现（本批只覆盖契约规则；生命周期/派生事实待相应 FR 落地后追加） |
| FR-002 / FR-003 | 未改动 | 待办 |

### A.7 Sources（2026-11-18 检索）

- Salesforce：ApprovalProcess Metadata API、FieldPermissions、Metadata API/Sandbox、CPQ Amendment/Renewal 官方文档。
- Microsoft Dynamics 365：Solution（managed/unmanaged）概念、字段安全配置文件、Status 与 Status Reason 官方文档。
- ServiceNow：Flow Designer、Ask for Approval（审批状态 1/2/3）、State Models 官方文档。
- NetSuite：SuiteFlow 状态机与 Pending Approval 行为文档。
- Odoo：`@api.depends`、`store=True` 计算字段官方文档。
- Palantir Foundry：Ontology Actions（validate/execute/both、`response.validation`）、AIP Evals 文档。
- 架构模式：Transactional Outbox（微服务事务性消息一致性模式）。

> 说明：本轮为检索式对标，未逐条固定 URL；采纳任一 FR-P 前需回到官方文档核对具体 API/字段名，再写入实现契约。

---

## 附：验收总口径

- M1 结束：主干 `metadata_contract --check` 0 error；参数化契约套件覆盖全部有 YAML 的 BO；负向用例全部可红。
- M2 结束：新增一个测试 BO 只需 YAML + 1 个策略插件即可跑通「建单→提交→审批→接受→转化」。
- M3 结束：报价的 DDL/种子/动作/审批/转化/过期/毛利预览均无对象专属样板代码，仅剩策略配置。
