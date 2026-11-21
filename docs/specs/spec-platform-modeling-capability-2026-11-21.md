# 平台建模能力归位 Specification（新对象 / 新流程 / 新规则应主要靠声明 + 平台 + 薄领域层）

> 版本：v1.0（2026-11-21，二次确认后定稿，待评审）
> 状态：Specification（未实施）
> 范围：**平台层能力归位**——把客户寄售 / 供应商寄售两轮开发中「本应由平台提供、却被写进领域层」的能力识别出来，定义契约、批次与验收标准。
> 输入：
> - `docs/specs/spec-customer-consignment-2026-11-21.md`（v0.3，客户寄售 P0 已落地）
> - `docs/specs/spec-supplier-consignment-2026-11-20.md`（供应商寄售）
> - `docs/specs/spec-rule-model-business-consolidation-2026-11-20.md`（规则模型，C5 的上游）
> - `docs/specs/spec-platform-metadata-behavior-capabilities-2026-11-18.md`（seeds §15，C8 的上游）
> - 本轮实测证据（见 §2、§13，命令可复现）

---

## 0. 结论

### 0.1 一句话结论

两轮寄售开发新增约 **6.8k 行**，但其中真正属于「客户寄售 / 供应商寄售的独有领域知识」约 **600–700 行（≈10%）**；其余是**平台已有能力未被发现、未被声明、或只差最后 1 步没接通**，领域层被迫重复做装配。**根因不是领域代码写多了，而是声明面缺一致性闸门、平台能力不可发现、领域层承担了本应由平台承担的装配职责。**

### 0.2 目标形态

```
业务知识  →  BO YAML 声明（唯一写点）
平台能力  →  加载 / 校验 / 守卫 / 过账 / 状态机 / 边 / 单据档案 / UI / 报表
领域薄层  →  只写「本对象特有」的取值、口径、领域校验（目标 ≤500 生产行/新单据）
```

新对象接入的期望成本：

| 新需求 | 期望改动 |
|---|---|
| 新业务对象 + 上下游 | YAML 声明（字段/状态/规则/doc_flow/UI）+ 0–1 个领域 service |
| 新状态迁移 | YAML `states` + `state_transition`，0 行 Python |
| 新守卫规则 | YAML `guards` / 规则表达式（复用 `exists` / `edge_consumed` 原子），0 行 Python |
| 新 doc_flow 池 | YAML `doc_flow.pools`，**0 行 Python**（当前必须改 `POOLS_BY_SOURCE_BO`） |
| 新 seed（类型/编号/权限/参数/菜单） | YAML `seeds`，迁移由生成器产出，**0 行手写 upsert** |
| 新列表 / 详情 / 表单 | YAML `ui_view_config`，detail 可派生，**0 行前端** |

---

## 1. 复盘对象与计量口径

### 1.1 计量范围

口径：`git show --numstat`。四笔提交：`4bb6f4b3`（供应商寄售 advice 导出）、`33f8cd51`（客户寄售 P0 主链路）、`7d38a032`（生成发票动作 + UI 三态 + 行冻结）、`bb08f403`（document/states 声明修复）。

合计 **+6,849 / −78 / 净 +6,771**。

### 1.2 按目录分布（实测）

| 目录 | 文件数 | 新增 | 删除 | 备注 |
|---|---:|---:|---:|---|
| `meta/tests/` | 15 | 2,045 | 4 | 占全部新增 **30%**，无夹具包，每个单据重复造数据 |
| `meta/schemas/` | 10 | 1,523 | 29 | 声明面；其中 1,418 行 YAML |
| `meta/services/` | 8 | 1,281 | 15 | 两个寄售 service 结构重合约 60% |
| `meta/migrations/` | 2 | 804 | 0 | 手写 upsert 迁移 |
| `docs/` | 4 | 713 | 15 | spec / research |
| `meta/core/` | 7 | 304 | 8 | 守卫拦截器、编排接入 |
| `meta/api/` | 2 | 160 | 0 | 路由 |
| 其他 | 2 | 19 | 7 | 注册/装配 |

### 1.3 「真正独有」的估算

- 真正独有：客户寄售消耗口径、寄售余额派生、站点映射、生成发票的领域参数（≈600–700 行）。
- 结构重复：同一生命周期写了两遍——`consignment_consumption_service.py`（645 行）与 `customer_consignment_service.py`（740 行），`load → validate → post → transition → edges → audit` 的骨架与字段处理高度相似。
- 结论：**≈90% 的新增量是在补平台缺口或重复装配，而不是业务本身。**

---

## 2. 二次确认后的证据事实（实测，可复现）

### 2.1 声明面覆盖（`meta/schemas/*.yaml`，共 269 个）

| 声明块 | 使用对象数 | 说明 |
|---|---:|---|
| `ui_view_config:` | 236 | UI 声明化已普及 |
| `rules:` | 72 | 规则声明 |
| `document:` | 21 | 单据档案 |
| `states:` | 14 | 显式状态目录 |
| `state_transition` 规则 | 241 | 迁移声明（数量为规则条数） |
| `posting_state:`（document 内） | 5 | 过账状态 |
| `line_object:` | 19 | 行子对象 |
| `snapshot_fields:` | 2 | 过账快照 |
| `numbering:`（document 内） | 7 | 单据取号 |
| `seeds:` | **1**（`sales_quotation.yaml`） | 种子生成器几乎未启用 |
| `posting:` | **4**（`receipt` / `shipment` / `vendor_invoice` / `customer_invoice`） | 过账/冲销面 |
| `guards:`（`state_transition` 内） | **11（仅 `task.yaml`）** | 见 §2.2 纠正 |
| `reversal_profile:` | **0** | 声明字段无人使用 |

### 2.2 三处纠正（二次确认推翻了初判）

| 初判 | 实测 | 影响 |
|---|---|---|
| 「`guards:` 在 schemas 中 0 次，缺声明式守卫加载器」 | **错**。`task.yaml` 有 11 处 `guards: [deps_satisfied]` 等；`yaml_loader.parse_state_transition_guards`（`yaml_loader.py:2621-2646`）做 S1 校验；`task_state_machine.py:201 GUARDS` + `:222-247` 构建期 **fail-closed**（声明了未实现的守卫名直接报错） | C5 不是从零建，而是把「迁移守卫」模式**泛化**到行 CRUD / 单据前置，并复用 `rule_atoms` 谓词 |
| 「`posting:` 是主要硬编码点」 | 4 个对象已用 `posting:`，消费方仅 `doc_effect_validator.py` / `reversal_orchestrator.py`；**缺的是正向过账 entry 原语** | C4 只补正向原语，不重构冲销 |
| 「`document:` 声明基本无人用」 | 21 个对象已用；`document_profile` 有 8 个消费文件（`action_executor` / `rule_executor` / `document_invariants` / `document_number_service` / `document_profile_service` / `field_policy_engine` / `print_service` / `print_template_service`） | C7 的缺口是**字段级消费不全**（`reversal_profile` 0 使用、`snapshot_fields` 2 使用），不是整体缺失 |

### 2.3 本轮踩到的「静默失效」真实案例（C0/C1 的直接依据）

| 事故 | 现象 | 根因 |
|---|---|---|
| `document.posting_states`（复数） | 加载不报错，但全仓无消费者 ⇒ 过账锁 / 禁删 / 快照只读**全部不生效** | 未知键静默忽略 |
| `states:` 写成 `id/name/sequence` | 解析器只取 `code`，三个状态全被丢弃，状态机空转 | 形态错误无告警 |
| `allow_reserve` / `allow_direct` / `document.numbering.fallback` | 写了但无人读 | 未知键静默忽略 |
| `states.category: posted` | 首次被 S1 拦住（`yaml_loader.py:3455` 只允许 `initial/normal/terminal/system`） | 说明**有校验的键才安全** |

结论：**声明面的问题不是「写不出来」，而是「写错了没人告诉你」。** 这是 C0/C1 必须做 P0 的原因。

---

## 3. 三条根因

| # | 根因 | 表现 | 对应能力 |
|---|---|---|---|
| R1 | **一份知识两个写点，且无一致性闸门** | 同一语义在 YAML 声明 + Python 实现各写一次；YAML 写错静默通过 | C0、C1、C6、C8 |
| R2 | **平台能力不可发现** | `seed_declaration` / `seed_generator` / `document_profile` / `task_state_machine.GUARDS` / `rule_atoms` / `InventoryAgingService` 都已存在，新开发时无人知道 | C5、C7、C8、C10 |
| R3 | **领域层承担装配职责** | 每个新单据手写 `load → validate → post → transition → edges → audit`，并手写 `InventoryPostingService.post` 的 entry 组装 | C3、C4、C9 |

---

## 4. 目标分层（依赖只允许向下）

```
┌──────────────────────────────────────────────────────────┐
│ L3 领域薄层（meta/services/<bo>_service.py）              │
│    只允许：领域取值、领域口径校验、领域专属报表口径         │
│    禁止：装配管线、拼 entry、写 edges、手写状态迁移         │
├──────────────────────────────────────────────────────────┤
│ L2 平台能力层（meta/core/*）                               │
│    单据管线 / 声明加载与闸门 / 守卫执行 / 过账原语 /        │
│    状态机 / doc_flow / 单据档案 / UI 派生 / 报表基座        │
├──────────────────────────────────────────────────────────┤
│ L1 声明层（meta/schemas/*.yaml）                           │
│    BO 字段 / states / rules / guards / document / posting /│
│    doc_flow / seeds / ui_view_config                      │
├──────────────────────────────────────────────────────────┤
│ L0 数据层（sqlite / 迁移）                                 │
└──────────────────────────────────────────────────────────┘
```

**硬约束**：L3 不得 import L2 之外的装配细节；L1 的每个键必须有 L2 消费者，无消费者的键 = 错误（C0）。

---

## 5. 统一单据管线（C3 的规格）

### 5.1 固定 9 步

| 步 | 平台职责 | 领域可插拔点 |
|---|---|---|
| 1 load | 按 `document.line_object` 加载头 + 行 | — |
| 2 validate | 必填/类型/长度/引用存在（规则引擎 + `exists` 原子） | 领域口径校验 |
| 3 guard | 执行该迁移 / 该行操作的 `guards` 声明 | 领域守卫实现（注册表） |
| 4 compute | 行合计、税额、金额回写（声明式） | 领域公式 |
| 5 post | 由 `posting:` 面 + 正向原语生成 entry 并过账 | 领域科目映射参数 |
| 6 transition | 按 `states` + `state_transition` 迁移；`posting_state` 自动上锁 | — |
| 7 edges | 按 `doc_flow.pools` 解析并写边 | 领域数量口径 |
| 8 snapshot | 按 `snapshot_fields` 冻结 | — |
| 9 audit | 统一审计 + trace | — |

### 5.2 现有实现与目标差距

- 现状：上述 9 步由 8 个领域 service 各自实现一遍（`receipt_service` / `shipment_service` / `transfer_order_service` / `inventory_adjustment_service` / `inventory_count_service` / `consignment_consumption_service` / `customer_consignment_service` 等）。
- 目标：新增 `DocumentLifecycleService`（L2），领域层只提供 4 个钩子（validate / compute / posting_params / qty_basis）。
- 迁移策略：**新单据直接走管线；存量单据按批次迁移，不强制一次性重构**（先保证新代码不再膨胀）。

---

## 6. 能力归位清单（10 项）

> 每项格式：现状证据 → 缺口 → 目标 → 验收。

### 6.1 C1 声明面完整性闸门（P0）

**现状证据**
- `yaml_loader` 对未知键静默忽略；`posting_states`（复数）就此 0 消费者（§2.3）。
- `seed_declaration.load_declarations` 只读 5 个键；其余键静默丢弃。
- `states` 形态错误（`id/name/sequence`）无告警。

**缺口**
- 无「已知键白名单 + 未知键 ERROR」。
- 无「声明键 → 消费者」反向登记表。

**目标**
1. 每个声明块维护**已知键白名单**（代码内常量，与解析器同文件），未知键 → 加载期 `ERROR`（带文件、行号、建议键）。
2. 新增 `declaration_consumers.py`：键 → 消费方符号登记；CI 校验「白名单键都有消费者」，防止新增无人读的键。
3. `states` 项校验：必须有 `code/label/category/seq`，残留 `id/name/sequence` → `ERROR` 并提示正确形态。
4. **引用完整性**（外部研究 S1）：YAML 引用的 `object_id` / `field_id` / `pool` / 守卫名 / 原语名必须存在，悬空即 `ERROR`。依据：Odoo 视图引用未知字段 `ParseError`、Power Platform 依赖缺失导入失败、用友迁移前引用校验（见 `research-platform-modeling-head-products-2026-11-21.md` §2.4/§4）。

**验收**
- 将本轮 4 类静默失效样例写成回归测试，全部在加载期报 `ERROR` 且错误信息含建议。
- 不存在「声明了但无消费者」的键（`declaration_consumers` 校验通过）。
- 悬空引用（对象/字段/池/守卫/原语）各有 1 条 fail 用例。

---

### 6.2 C2 doc_flow 池注册表平台化（P1）

**现状证据**
- `doc_flow_schema.py:80-98` `POOLS_BY_SOURCE_BO` 为 Python 字面量字典；`ALL_POOLS` 在 `:64-70` 维护第二份。
- 该文件已埋 TODO（`:77-79`）指向本 spec §6.2。
- doc_flow 引擎本身完整（derive / batch / rule_store / reversal / reconcile 均在），**唯独注册表要靠改代码**。
- `rule_atoms.edge_consumed` 直接依赖该字典做白名单校验。

**缺口**
- 新增 1 个池 = 改 2 处 Python + 可能漏改 `ALL_POOLS`。

**目标**
1. YAML 声明：
   ```yaml
   doc_flow:
     pools:
       - pool: billing
         source_field: id            # 可选，默认 id
         qty_field: qty              # 可选
         note: 消耗量只被销售发票行消耗
   ```
2. 启动期由 `doc_flow_registry.build()` 汇总所有 BO 的 `doc_flow.pools`，**生成同结构映射**供 `POOLS_BY_SOURCE_BO` / `ALL_POOLS` 替换。
3. 保留一个过渡期：声明为空时回落到内置默认表；两者不一致 → 启动 `WARN`（带差异明细）。
4. 迁移完成后删除内置字典与 `doc_flow_schema.py` 的 TODO。

**验收**
- 新增 1 个池：**0 行 Python**（只改 YAML），`validate_pool_registry` 通过。
- 现有 12 个 `source_bo` 的池映射与迁移前**逐项相等**（快照比对测试）。
- `edge_consumed` 白名单行为不变。

---

### 6.3 C3 统一单据管线（P1）

见 §5。验收：

- 新单据接入：领域 service ≤500 生产行（不含测试）。
- 管线单测覆盖 9 步各 1 个用例 + 任一钩子缺省行为。
- 存量单据迁移 ≥2 个（建议 `consignment_consumption` / `customer_consignment`，验证「同一生命周期不写两遍」），迁移后行为等价（原测试全绿）。

---

### 6.4 C4 posting 正向过账原语（P1）

**现状证据**
- `posting:` 已支持 `faces` + `reversal_primitives`（4 个对象使用）；消费方 `doc_effect_validator.py`、`reversal_orchestrator.py`。
- 12 个文件引用 `InventoryPostingService`；其中 8 个领域单据/库存服务各自组装 entry 后调 `post`。

**缺口**
- **无正向原语**：`inventory_in / inventory_out / ap_accrual / ar_revenue / cost_cogs` 等由领域手写。

**目标**
1. 新增 `posting_primitives.py`：声明式原语（名称 + 参数 + 生成 entry 的纯函数）。
2. YAML：
   ```yaml
   posting:
     faces: [inventory_in, ap_accrual]
     primitives:
       - {name: inventory_in, qty: qty, item: item_id, location: location_id}
       - {name: ap_accrual, amount: amount, partner: supplier_id}
     reversal_primitives: [...]   # 既有不改
   ```
3. 原语注册表 fail-closed：未注册原语名 → 加载期 `ERROR`（复用 C5 模式）。

**验收**
- 新增 1 个过账面：0 行 entry 组装代码。
- 存量 8 处手写组装中至少 1 处替换为声明，账务结果与替换前逐笔相等。

---

### 6.5 C5 守卫通用化 + 谓词原子（P0 声明校验 / P1 泛化）

**现状证据**
- `rule_atoms.py`（279 行）已提供 `exists(object_id, where)` 与 `edge_consumed(source_bo, key_field, key_value, pool)`，含租户谓词、白名单校验、explain。
- `state_transition` 的 `guards` 已 fail-closed（`task_state_machine.py:222-247`）。
- 本轮客户寄售守卫 R2/R6/R8 仍写成 `customer_consignment_guard_interceptor.py`（Python，P48 拦截器）。

**缺口**
- `guards` 只作用于 `task` 的状态迁移，未覆盖：行 CRUD 前置、单据前置（如「父单非 draft 禁止改行」）、跨对象前置。
- 守卫实现与声明分处两模块，新 BO 需要写新拦截器。

**目标**
1. 守卫声明扩展到 `states` 迁移 + 行操作：
   ```yaml
   states:
     - code: confirmed
       ...
       guards:
         - name: parent_is_draft          # 注册表实现
         - name: qty_not_exceeded         # 使用 edge_consumed 原子
           when: "action in ('add_line','update_line')"
   ```
2. 守卫注册表 `GUARDS` 泛化为「单据守卫注册表」，fail-closed：声明未实现 → 启动 `ERROR`。
3. 优先用**规则表达式 + 原子**表达可以表达的守卫（R2/R8 可纯声明），仅无法表达的才写注册表函数。
4. **规则纯净性**（外部研究 S2）：`validation` / `constraint` 表达式禁止 I/O 与写操作；`exists` / `edge_consumed` 定位为受控只读原子（白名单 + 租户隔离 + explain 可回放）；写操作只能走 action 或单据管线。依据：DMN/FEEL 零 I/O、Palantir Foundry action types 收敛写入口（见研究 §2.3/§4）。

**验收**
- R2/R8（存在性 / 消耗量上限）改为 YAML 声明，删除对应 Python 分支；原 23 条守卫测试全绿。
- 声明未实现的守卫名 → 启动失败（回归测试 1 条）。

---

### 6.6 C6 states 契约强化（P0）

**现状证据**
- `yaml_loader.py:3438-3485` 已做：空 `code` / 重复 / 迁移 `from/to` 必须在目录内 / 矩阵 key 必须出现。
- `:3455` 校验 `category` 取值。
- 形态错误（`id/name/sequence`）被静默丢弃（§2.3）。

**目标**
1. 形态校验并入 C0（未知键 → `ERROR`）。
2. 补 `seq` 必填、`code` 唯一、`label` 非空。
3. `document.state_field` 必须与 `states` 对应的字段一致（跨块一致性）。

**验收**
- 3 类形态/一致性错误各有 1 条回归测试。
- 现有 14 个声明 `states` 的对象全部通过。

---

### 6.7 C7 document profile 字段级消费补全（P2）

**现状证据**
- `models.py:702-720` 定义 12 个字段；8 个消费文件。
- 实测：`reversal_profile` **0 使用**、`snapshot_fields` 2 使用、`posting_state` 5 使用。

**目标**
- `reversal_profile`：迁移到 `reversal_orchestrator` 按 profile 选择冲销策略（现在冲销策略靠服务内分支）。
- `snapshot_fields`：`document_invariants` 统一冻结 + 过账后只读。
- 每字段登记消费方（并入 C1 的 `declaration_consumers`）。

**验收**
- 12 个字段全部有消费方且各有 1 条行为测试。
- 新增 1 个单据的快照只读：0 行代码。

---

### 6.8 C8 seeds 采纳扩大到新单据（P0 落地 / P1 普及）

**现状证据**
- `seed_declaration.py` 支持 `types / numbering / permissions / control_parameters / doc_flow`，双向只读比对（声明有库无 → `ERROR`；字段漂移 → `WARN`；库有声明无 → 不报）。
- `seed_generator.py` 可生成 create-only 迁移（`emit()` / `migrate()`）。
- **仅 1/269 个 BO 声明 `seeds:`**；本轮两个寄售单据的种子（类型、编号、权限、参数、菜单）全靠手写迁移（`meta/migrations/` 804 行）。

**目标**
1. 新单据**必须**声明 `seeds:`（类型 / 编号 / 权限 / 参数）。
2. 迁移由 `seed_generator.emit()` 生成，禁止手写 `INSERT ... ON CONFLICT`。
3. 菜单种子纳入 `seeds`（当前 `skip_auto_menu: true` 的三个对象需显式声明菜单项）。
4. 补齐客户寄售三个 BO 的 `seeds`，并把已有手写迁移标记为「生成物」。
5. **单一发布单元**（外部研究 S3，P2）：元数据 + 种子 + 脚本同包发布，依赖闭包校验；明确**不做** Dataverse 式多层 layering。依据：Salesforce 解锁包、苍穹安装包须带基础应用、用友制品盘（见研究 §2.4/§5）。

**验收**
- 新单据手写 upsert 迁移 = **0 行**。
- `seed_declaration.check_declaration` 对两个寄售 BO 返回 0 `ERROR`。
- 由 `seeds` 生成的迁移与现有手写迁移结果逐项相等。

---

### 6.9 C9 UI detail 声明 / 派生（P1）

**现状证据**
- `ui_view_config` 236 个对象已声明；本轮仍需手写 `customer_consignment_site` / `..._line` 的 `detail`。
- 无 detail 时前端出现裸 ID 列或空白编辑态（既有规范 `meta-ui-view-config.md` 已记录该兜底问题）。

**目标**
1. `detail` 缺省时由平台派生：字段类型 → 控件、引用 → 值帮助、`states` → 状态徽标、动作 → 按钮（含 `visible_when`）。
2. 派生结果可被显式 `detail` 覆盖（显式优先）。
3. 线/行对象默认 `facets` 由 `line_parent_field` 推导。

**验收**
- 删除手动 `detail` 后，两个寄售对象的详情页仍正确渲染（E2E 断言 4 项：字段、动作可见性、状态徽标、行分区）。
- 新增 1 个对象的详情页：0 行前端代码。

---

### 6.10 C10 通用报表 / 账龄服务复用（P2）

**现状证据**
- `inventory_aging_service.py` 已有通用 `report()`（`:164`，支持 `org_id/as_of/group_by`）与 `detail()`（`:248`，支持 `location_id`）。
- 本轮客户寄售 `balance()` 仍另写 SQL。

**目标**
- 寄售余额 / 账龄改为调用 `InventoryAgingService` + 维度扩展（`customer_id` / `site_id`），不新增聚合 SQL。
- 新增 `report_spec` 声明：`{source, dimensions, measures, filters}`，由平台生成查询。

**验收**
- 客户寄售余额与账龄：**0 行聚合 SQL**。
- 与现有 `balance()` 结果逐行相等（快照比对）。

---

## 7. 声明契约明细

### 7.1 全局规则

| 规则 | 内容 |
|---|---|
| 未知键 | 加载期 `ERROR`，信息格式：`[C0] <file>:<line> 未知键 'x'，候选：'y'` |
| 默认值 | 未声明 = 平台默认（存量行为不变），禁止隐式猜测 |
| 单一写点 | 同一语义只允许一处声明；发现双写 → `WARN` 并登记 |
| 消费登记 | 每个键必须有消费方（`declaration_consumers`） |
| fail-closed | 声明了未实现的名字（守卫/原语/池）→ 启动失败，不降级 |

### 7.2 `document:`

| 键 | 必填 | 消费方 | 状态 |
|---|---|---|---|
| `number_field` | 单据必填 | 取号 / 打印 | 已实现 |
| `business_date_field` | 单据必填 | 账龄 / 报表 | 已实现 |
| `state_field` | 单据必填 | 状态机 / UI | 已实现 |
| `posting_state` | 有过账则必填 | 过账锁 / 禁删 / 快照 | 已实现（**必须单数**） |
| `document_type_field` | 可选 | 类型派生 | 已实现 |
| `line_object` / `line_parent_field` / `line_sequence_field` | 有行必填 | 行加载 / 行号 | 已实现 |
| `reversal_profile` | 可冲销则必填 | 冲销编排 | **待接通（C7）** |
| `snapshot_fields` | 可选 | 过账冻结 | 部分（C7） |
| `numbering` | 可选 | 取号 | 已实现，仅 `scope_bo` + `fallback_sequence_code` |

### 7.3 `states:`

```yaml
states:
  - code: draft          # 必填，唯一
    label: 草稿           # 必填
    category: initial     # 必填，initial|normal|terminal|system
    seq: 1                # 必填
```

禁止 `id / name / sequence`（C0 报错并给出正确形态）。

### 7.4 `seeds:`

沿用 `spec-platform-metadata-behavior-capabilities-2026-11-18 §15.1`，键为 `types / numbering / permissions / control_parameters / doc_flow`；新增 `menus`（P1）。

### 7.5 `guards:`

- 位置：`state_transition` 项内（既有）+ `states` 项内（新增）+ 行操作作用域。
- 值：有序字符串数组（守卫名）；`when` 可选（表达式）。
- fail-closed + 原子优先。

### 7.6 `posting:`

```yaml
posting:
  faces: [inventory_in, ap_accrual]
  primitives:
    - {name: inventory_in, qty: qty, item: item_id, location: location_id}
  reversal_primitives: [...]   # 既有语义不变
```

### 7.7 `doc_flow:`

```yaml
doc_flow:
  pools:
    - {pool: billing, source_field: id, qty_field: qty}
```

### 7.8 `ui_view_config:`

- `list` / `form` / `detail` 三态；`detail` 可缺省（派生，C9）。
- 动作按钮由 `document` + `states` + `rules` 派生，`visible_when` 保留。

---

## 8. 实施批次

| 批次 | 内容 | 产出 | 验收 |
|---|---|---|---|
| **P0** | C0/C1 声明闸门、C6 states 契约、C8 seeds 落地（两个寄售 BO）、静默失效回归 | 校验器 + 消费者登记 + seeds 声明 | 4 类静默失效全报错；`seeds` 检查 0 ERROR |
| **P1** | C2 doc_flow 池、C3 单据管线、C4 正向原语、C5 守卫泛化、C9 UI 派生 | 3 个平台模块 + 2 个寄售单据迁移 | 新增池 0 行代码；新单据 ≤500 行；R2/R8 声明化 |
| **P2** | C7 profile 全字段、C10 报表复用、菜单种子、存量单据继续迁移 | 补齐 + 报表声明 | 12 字段全消费；余额 0 聚合 SQL |

依赖：C1/C6 先行（其余能力的声明都依赖闸门）；C2 与 C5 可并行；C3 依赖 C4。

---

## 9. 验收标准（量化）

| # | 标准 | 目标 |
|---|---|---|
| A1 | 新增同类单据的生产代码 | ≤500 行（不含测试/YAML） |
| A2 | 声明静默失效 | 0（任意未知键/未消费键 → 加载期 `ERROR`） |
| A3 | 手写 upsert 迁移 | 0（`seeds` 生成器覆盖） |
| A4 | 新增 doc_flow 池的 Python 改动 | 0 行 |
| A5 | 新增 UI 详情页的前端改动 | 0 行 |
| A6 | 同一生命周期重复实现 | 0（管线单点） |
| A7 | 新增守卫的 Python 改动 | 0 行（可由原子表达时） |
| A8 | 回归 | 现有相关测试全绿（§10 清单） |

---

## 10. 测试计划

### 10.1 必须覆盖（按层）

| 层 | 用例 |
|---|---|
| 声明闸门 | 未知键 / 形态错误 / 未消费键 / 未实现守卫名 / 未注册池 —— 各 1 条 fail 用例 |
| states | 目录/迁移/矩阵三类一致性 + `category` 非法 |
| seeds | 声明与库一致 / 声明有库无 / 字段漂移 / 生成器产物幂等 |
| doc_flow | 池映射快照比对（迁移前后逐项相等） |
| 管线 | 9 步各 1 条 + 钩子缺省 |
| 过账 | 正向原语生成 entry 与手写结果逐笔相等 |
| UI 派生 | 寄售详情页 E2E（字段/动作可见性/状态徽标/行分区） |
| 报表 | `balance()` 与 `InventoryAgingService` 结果逐行相等 |

### 10.2 回归范围（本轮已通过的清单）

`schema`(5) · `consumption`(12) · `guard`(23) · `metadata_contract`(7) · `lifecycle_schema_contracts`(16) · `case_ui_contracts`(8) · `invoice_flow`(11) · `balance`(5) · `rule_center`(2) · `actions_registered`(7) · `document_profile`(19)。

入口固定：`python d:\filework\test.py --single <path>`（禁 pytest）。

### 10.3 夹具包（新增）

`meta/tests/fixtures/declaration.py`：统一构造 `shared_props / aspects_defs / 临时 DB`，避免 15 个测试文件重复造数据（本轮 2,045 行测试的主要成本来源）。

---

## 11. 兼容与风险

| 风险 | 影响 | 对策 |
|---|---|---|
| C0 未知键报错 → 存量 YAML 大量报错 | 中 | 先跑全量扫描生成报告，按对象分批清零；过渡期用 `WARN` 白名单（仅存量），新对象一律 `ERROR` |
| C3 管线改动引发单据回归 | 高 | 新单据走管线，存量按批次迁移；每批用「原测试全绿 + 账务逐笔相等」双闸 |
| C2 启动期汇总性能 | 低 | 269 个 YAML 内存解析，一次性构建；缓存 |
| 声明膨胀成「第二套代码」 | 中 | 保留 A1/A4/A5 量化红线；守卫优先原子而非新语法 |
| 迁移生成物与手写迁移不一致 | 中 | 对比模式：先生成 diff，人工确认后替换 |

---

## 12. 与既有 spec 的关系

| Spec | 关系 |
|---|---|
| `spec-customer-consignment-2026-11-21` | 本 spec 是它的「复盘产物」；其 P1/P2 依赖 C2/C3/C9/C10 |
| `spec-supplier-consignment-2026-11-20` | 同一骨架的方向镜像，验证「管线可复用」 |
| `spec-rule-model-business-consolidation-2026-11-20` | C5 的上游（规则原子 / 守卫语义）；本 spec 只做「声明落点 + fail-closed」 |
| `spec-platform-metadata-behavior-capabilities-2026-11-18` | C8 的上游（`seeds` §15）；本 spec 增加「新单据必须声明」的强制性 |
| `meta-ui-view-config.md`（规则） | C9 的平台化落地；规则文档保留为使用说明 |
| `research-platform-modeling-head-products-2026-11-21.md` | C1/C5/C8 的外部依据（22 平台 × 6 维）；S1–S3 三条增强建议的来源 |

---

## 13. 附录：证据索引

### 13.1 代码位置

| 证据 | 位置 |
|---|---|
| `MetaDocumentProfile` 12 字段 | `meta/core/models.py:703-724` |
| document profile 查询/判别 | `meta/services/document_profile_service.py:17-50` |
| `POOLS_BY_SOURCE_BO` / `ALL_POOLS` | `meta/core/doc_flow_schema.py:64-98`（TODO 在 `:77-79`） |
| 谓词原子 | `meta/core/rule_atoms.py`（279 行，`exists` / `edge_consumed` / `expression_context`） |
| 迁移守卫 fail-closed | `meta/core/task_state_machine.py:201`（`GUARDS`）、`:222-247` |
| `guards` 解析与 S1 校验 | `meta/core/yaml_loader.py:2621-2646` |
| states 目录/迁移/矩阵校验 | `meta/core/yaml_loader.py:3438-3485`（`category` 报错在 `:3455`） |
| seeds 声明模型 | `meta/core/seed_declaration.py`（`SeedDeclaration` 5 键） |
| 种子迁移生成 | `meta/core/seed_generator.py:67 render_migration`、`:113 migrate`、`:226 emit` |
| 通用账龄 | `meta/services/inventory_aging_service.py:164 report`、`:248 detail` |
| 过账面消费方 | `meta/core/doc_effect_validator.py`、`meta/core/reversal_orchestrator.py` |
| 动作注册总表 | `meta/services/bo_action_registrations.py`（3,460 行） |

### 13.2 度量命令（可复现）

```powershell
# 提交增删
git show --numstat --format='' 4bb6f4b3 33f8cd51 7d38a032 bb08f403   # 汇总 +6,849 / -78

# 声明面覆盖
Select-String -Path meta\schemas\*.yaml -Pattern '^\s*seeds:'            # 1
Select-String -Path meta\schemas\*.yaml -Pattern '^\s*posting:'          # 4
Select-String -Path meta\schemas\*.yaml -Pattern '^document:' -List      # 21
Select-String -Path meta\schemas\*.yaml -Pattern '^states:' -List        # 14
Select-String -Path meta\schemas\*.yaml -Pattern '^ui_view_config:' -List # 236
Select-String -Path meta\schemas\*.yaml -Pattern '^rules:' -List         # 72
Select-String -Path meta\schemas\*.yaml -Pattern '^\s+guards:'           # 11（task.yaml）

# 过账服务引用面
Select-String -Path meta\services\*.py -Pattern 'InventoryPostingService' -List
```

### 13.3 关键量化

| 指标 | 数值 |
|---|---|
| 本轮新增 / 删除 / 净增 | +6,849 / −78 / +6,771 |
| 测试占新增比例 | 30%（2,045 行 / 15 文件） |
| 真正独有领域知识（估算） | 600–700 行（≈10%） |
| 两个寄售 service 行数 | 645 / 740（结构重合 ≈60%） |
| `seeds:` 采纳率 | 1 / 269 |
| `reversal_profile` 使用 | 0 |

---

## 14. C11 存量对象适配与二次核查（v1.1 增补）

> 触发：TP-01..TP-17 完成后，复核「这批能力是否只对寄售 BO 有效、其他 BO 是否要适配」。
> 结论：**平台代码是通用的；257 个 BO 中大多数处于「能力可用、声明未接」状态**。
> 需要适配，但以 YAML 声明为主，平台代码只补 6 个小口子。

### 14.1 实测基线（2026-11-21，只读审计）

审计脚本：`.runtime/audit_profile_adoption.py`（不提交），输出 `.runtime/profile_adoption_audit.json`。

| 指标 | 实测 | 解读 |
|---|---:|---|
| BO 对象总数 | 257 | 按 YAML 顶层 `id` 计 |
| `document:` | 21 | 能吃到 C7 全套能力的对象 |
| `reversal_profile` | 3 | 仅 receipt / shipment / transfer_shipment |
| `posting_state` | 5 | 且 5/5 的 state code 都在 `states` 中（一致性通过） |
| `snapshot_fields` | 2 | 仅 purchase_order / sales_quotation |
| `numbering` | 7 | 其余 14 个单据靠旧编号表回落 |
| `line_object` | 19 | 行对象声明较完整 |
| `seeds` | 4 | sales_quotation + 3 个寄售 BO |
| `seeds.menus` | 3 | 仅本批新增的 3 个寄售 BO |
| `doc_effect` | 8 | 逆向/过账声明面 |
| `doc_effect` 无可用档位 | 3 | inventory_adjustment / inventory_count / transfer_order |
| `doc_flow.pools` | 12 个 BO | 与 TP-08 的 12 个 source_bo 一致（通过） |
| `guards`（含声明式） | 4 个 BO | task + 3 个寄售相关对象 |
| `skip_auto_menu: true` | 165 | 9 个行对象 + **156 个非行对象**；其中 128 个有 list 配置、80 个已有 detail |
| `ui_view_config.detail` | 151 有 / 59 仅 list / 47 都没有 | 59 个是 C9 派生候选 |
| 迁移文件 | 340 | 112 个写 permissions、73 个写 menus、53 个写 type_definitions、37 个写 control_parameters、27 个写 number_sequences |

### 14.2 能力适用性矩阵

| 能力 | 平台代码 | 当前声明覆盖 | 其他 BO 是否适用 | 适配类型 |
|---|---|---|---|---|
| C0/C1 声明闸门 / 引用完整性 | 通用 | 全量 YAML | 是 | 无需适配 |
| C2 doc_flow 池 | 通用 | 12/12 | 是 | 新池只改 YAML |
| C4 posting 原语 | 通用 | 8 个 doc_effect，仅 receipt 验证接线 | 是 | 领域逐单接线 |
| C5 守卫泛化 | 通用 | 4 个 BO | 是 | 新守卫只改 YAML |
| C7 document profile | 通用 | 21 个 BO，字段覆盖不均 | 是 | YAML 补声明 + 加载期校验 |
| C8 seeds / menus | 通用 | 4 个 BO | 是 | YAML 声明 + 生成器补 menus |
| C9 detail 派生 | 通用（TP-12） | 151 有 detail，59 仅 list | 是 | YAML/后端派生，0 前端 |
| C10 余额/账龄 | 仅 customer_consignment 有 `balance()` | 1 个服务 | 暂不适用 | 有余额语义时按同模式接 |
| S3 声明包 manifest | 通用入口 | 仅 2 个寄售 BO 演练 | 是 | 扩展依赖锚点 |

### 14.3 平台适配（必须改代码，6 项）

#### A1 `reversal_profile` 加载期校验

- 现状：[yaml_loader.py](../meta/core/yaml_loader.py) 只在同一 YAML 顶层声明 `reversal_profiles` 时校验；全仓 0 个文件这么写，因此任意档位名都能通过，直到运行期 `KeyError`。
- 目标：`parse_document_profile` 用「平台 `REVERSAL_PROFILES` ∪ 本文件 `reversal_profiles`」校验；未知档位 → 加载期 `ValueError`，错误信息给出 `difflib` 近似候选。
- 同时把 `reversal_profiles` 加入 `declaration_schema._BO_KEYS`，避免自定义档位被未知键闸门误杀。
- 验收：拼错档位加载即失败且含建议；现有 3 个声明与 5 个平台档位回归全绿。

#### A2 `resolve_profile` 错误语义

- 现状：未声明 `reversal_profile` 且对象名不在平台档位表时抛裸 `KeyError`，无法定位是「没声明」还是「档位名错」。
- 目标：区分两种错误并带对象名、可选档位列表；保留「声明优先、对象名回落」的兼容顺序。
- 验收：transfer_order / inventory_count / inventory_adjustment 调用时得到可读错误；receipt / customer_invoice 行为不变。

#### A3 `declaration_package` 依赖锚点

- 现状：闭包只跟 `document.line_object`，对靠字段引用 / `doc_flow` / 规则字面量关联的 BO，manifest 不是真闭包。
- 目标锚点：
  1. `document.line_object`
  2. `fields[*].object_id` / `fields[*].value_help.object_id`（目标 YAML 存在时入闭包，不存在则记 `WARN` 并进基线）
  3. `doc_flow.pools[*].source_bo`（若有）
  4. 规则表达式 `exists('<bo>'` / `edge_consumed('<bo>'`
- 验收：对 transfer_order、inventory_count、purchase_order 生成 manifest，引用对象全部入闭包；缺失依赖仍 `ERROR`。

#### A4 `seed_generator` 支持 `menus`

- 现状（补精）：`render_migration` 只产出 `TYPES / NUMBERING / PERMISSIONS / CONTROL_PARAMETERS / DOC_FLOW`，没有 `MENUS` 常量，`migrate()` 也不写 `menus`；而 `UPDATE_WHITELIST` 已经放了 `menus` / `menu_permissions`（`--update` 路径认识这两张表）。因此 `seeds.menus` 实际只有 `MenuAutoGenerator` 一个写点。
- 目标：create 路径补 `MENUS` 常量与 `INSERT OR IGNORE INTO menus`（先 `_table_exists('menus')`，缺表跳过）；与 `MenuAutoGenerator` 使用同一 `menu_code`。
- 验收：dry-run diff 可见 menus 段；连续执行两次 0 变更。

#### A5 消费者精确登记

- 现状：`document.number_field / business_date_field / state_field / document_type_field` 只靠 `document` 兜底（解析即算消费），"无人读"判定偏松。
- 目标：显式登记到 `document_number_service` / `document_invariants` / 状态机 / `print_service`；`document` 兜底仅保留给确实泛化的键。
- 验收：`test_declaration_consumers.py` 断言上述键的消费者不是 `parse_meta_object`。

#### A6 菜单资格策略

- 现状：165 个 `skip_auto_menu` 里 9 个行对象、156 个非行对象；不能一刀切删除，且 73 个迁移已手写 menus，存在重复风险。
- 二次核查纠正：`menu_auto_generator.generate_all`（`:354-377`）已经在「无 `ui_view_config.list.columns`」时不生成菜单，所以「无 list 必须 skip」不是缺口；真正缺的只有「行对象（`document.line_object`）不得自动生成菜单」这一条，且它目前靠 165 个手工 `skip_auto_menu` 兜着。
- 规则：`document.line_object` 存在 → 必须 skip（新增硬规则）；显式 `skip_auto_menu` 继续优先；其余为候选（128 个）。
- 首批只放开 10 个高频表头 BO，逐个确认无手写菜单冲突后再扩。
- 验收：候选清单入库/入文档；首批 10 个菜单可见且与手写菜单不重复。

### 14.4 声明适配（逐 BO，YAML）

| 批次 | 范围 | 改动 | 验收 |
|---|---|---|---|
| P3-A 档位 | 3 个 `doc_effect` 无档位对象 | 补 `document.reversal_profile` 或平台档位 | 冲销入口不再 `KeyError` |
| P3-B 过账面 | 16 个无 `posting_state`、19 个无 `snapshot_fields` 的 document BO | 按业务补声明；`posting_state` 必须出现在 `states` | 过账锁/冻结生效，加载 0 ERROR |
| P3-C seeds | 4/257 → 首批 3 个高变更 BO | 声明 types/numbering/permissions/control_parameters/menus，迁移由生成器产出 | 生成迁移两次幂等 |
| P3-D detail | 59 个仅 list 的 BO | 首批 10 个由后端派生 detail | 前端 0 改动，页面可用 |

### 14.5 二次核查新增发现（易遗漏）

1. **aspect 字段导致假阳性**：purchase_order 的 `snapshot_fields` 含 `document_type_id`，它由 `document_type_aspect` 提供，不在本地 `fields` 列表。正式校验由 yaml_loader S7 负责（已通过），但审计脚本与后续「引用校验」必须展开 aspects，否则会误报。补一条「aspect 字段可作为 snapshot」回归。
2. **raw-SQL 守卫生效导致整文件静默 skip**：`test_seeds_consignment.py` 因测试内联 `INSERT INTO` 被整文件跳过，TP-06 的 3 条测试此前实际未运行。TP-17 已改走真实落库路径。后续验收必须看 `P=` 通过数，不能只看 exit 0。
3. **TP 完成但 `PLANNED` 未清**：`seeds.menus` 在 TP-17 后仍挂在 `PLANNED`，已由 `b79c0ab1` 修正。后续每个 TP 收尾必须检查 `PLANNED` 为空。
4. **菜单重复风险**：73 个迁移手写 menus，与放开自动菜单可能重复；按 A6 先做冲突清单。
5. **`guards` 只覆盖 4 个 BO**：这是声明采用率问题，不是能力缺口；新 BO 可直接用声明式守卫。
6. **字段计数口径（二检纠正）**：`MetaDocumentProfile`（`models.py:703-724`）实为 **12 个字段**（含 `version_field` / `numbering`）。此前「11 个字段」的纠正结论有误，v1.0 的「12 字段」口径正确，TP-14 按 12 个字段验收。
7. **`posting_state` 一致性通过**：5 个声明全部能在 `states` 找到，说明 TP-04 的跨块校验有效；后续补声明沿用同一校验即可。
8. **文件数 ≠ 对象数**：`meta/schemas` 有 269 个 YAML 文件，但顶层 `id` 只有 257 个（其余是配置/片段文件）。审计、基线与「257 个 BO」口径都按对象计；写「269 个 YAML」时不要与 BO 数混用。
9. **A6 的「无 list 必须 skip」已存在**：`generate_all` 只在 `ui_view_config.list.columns` 非空时生成菜单，因此 TP-22 只需新增「行对象不得生成」一条，避免重复实现或误删既有分支。
10. **迁移版本已推进**：本文件 TP-06 曾写「v329 为当前最大版本号」，实测当前最大为 `v333`；P3 生成迁移前必须以 `meta/migrations` 实际最大值为准（下一号从 `v334` 起）。
11. **`seed_generator` 并非完全不懂 menus**：`UPDATE_WHITELIST` 已含 `menus` / `menu_permissions`，缺的是 create 路径的 `MENUS` 常量与写入段（见 A4）；TP-20 工作量应按「补 create 路径」估算，而不是从零接一张新表。
12. **`doc_effect` 8 个 vs `posting:` 4 个**：`doc_effect` 覆盖 receipt / shipment / transfer_shipment / customer_invoice / vendor_invoice / transfer_order / inventory_count / inventory_adjustment；其中只有 receipt / shipment / customer_invoice / vendor_invoice 写了 `posting:`，transfer_shipment 只有逆向声明。TP-23 的「8 个可解析档位」与「首批 5 个过账面」是两个独立指标，不要合并验收。

### 14.6 批次验收（G3）

| 门禁 | 条件 |
|---|---|
| G3-A 平台加固 | A1/A2/A5 完成；拼错档位加载期报错；consumers 无「解析即消费」 |
| G3-B 发布闭环 | A3/A4 完成；3 个 doc_effect BO 的 manifest 闭包完整；menus 迁移幂等 |
| G3-C 存量铺开 | P3-A 3 个档位 + P3-B 首批 5 个过账面 + P3-C 首批 3 个 seeds + A6 首批 10 个菜单 |

### 14.7 非目标与回滚

- 非目标：一次性给 257 个 BO 补全声明；一次性迁移 340 个迁移文件；重构 `MenuAutoGenerator`。
- 回滚：A1 可用 `METADATA_CONTRACT=warn` 降级；A4 生成迁移独立文件可整体回滚；P3 的 YAML 按对象单文件回滚；A6 菜单按 `menu_code` 删除后恢复 `skip_auto_menu`。

---

## 15. CHANGELOG

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.0 | 2026-11-21 | 初稿：二次确认证据、三条根因、10 项能力、P0/P1/P2、量化验收 |
| v1.1 | 2026-11-21 | 增补 C11 存量对象适配与二次核查：257 个 BO 实测基线、6 项平台适配、4 类声明铺开、7 条遗漏发现、G3 门禁 |
