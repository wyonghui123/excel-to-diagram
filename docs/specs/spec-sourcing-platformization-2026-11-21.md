# 寻源域能力平台化 Specification（声明唯一写点，新增对象/流程不再重复手写）

> 版本：v0.1（2026-11-21，待评审）
> 状态：Specification（未实施）
> 范围：寻源域（sourcing_rule / sourcing_mode_policy / supplier_negotiation 及其行、供应商、报价，allocation_rule / allocation_result / demand_allocation）的**平台能力补位**，不新增业务功能。
> 上游：
> - `docs/specs/spec-platform-modeling-capability-2026-11-21.md`（P3，能力平台化总纲）
> - `docs/specs/tasks-platform-modeling-capability-2026-11-21.md`（P3，TP-18~TP-25 已落地）
> - 本轮现状盘点（§1，文件与行号可复核）

---

## 0. 结论

### 0.1 一句话结论

寻源域已经有完整的**业务对象与流程实现**，但对象落地仍依赖 v107 / v325 两类手写迁移：类型、编号、权限、参数、审批、菜单逐条 `INSERT`，其中审批、菜单字段、类型角色字段是当前 `seeds` 声明面**完全覆盖不到**的部分。把这 5 个缺口补到平台层后，新增一个寻源对象只需写 YAML，迁移由生成器产出。

### 0.2 目标形态

```
新增寻源对象
  → YAML：字段 / 状态 enum / ui_view_config.list / seeds（types、numbering、permissions、
          control_parameters、menus、approval）
  → 平台：加载校验 → check_declaration 闸门 → seed_generator 生成迁移 → 双跑幂等
  → 领域层：只写取数口径与流程编排，不写种子 upsert
```

### 0.3 本批不做什么

- 不改寻源业务规则（比价、授标、分配算法）。
- 不删除 v107 / v325 手写迁移（保留一个版本周期，按 P3 约定）。
- 不改前端；detail 派生只补后端口径。
- 不引入新的配置表；审批/菜单复用现有表结构。

---

## 1. 现状与证据

### 1.1 对象矩阵

| 对象 | 声明面 | 现状 | 缺口 |
|---|---|---|---|
| `sourcing_rule` / `sourcing_rule_line` / `sourcing_rule_assignment` / `sourcing_mode_policy` | 仅 `ui_view_config.list` | 菜单与权限手写在 `meta/migrations/v107__sourcing_rule_menu.py`；`status` 只有字段级 `enum_values`，无顶层 `states` | 无 `seeds`；权限为双段旧码；状态徽标不派生 |
| `supplier_negotiation` + `_line` / `_supplier` / `supplier_response` / `supplier_response_line` | 仅 list，5 个对象 `skip_auto_menu: true` | `meta/migrations/v325__supplier_sourcing.py` 手写 2 类型、2 序列、11 权限、3 参数、1 条审批策略、1 个菜单 | 无 `seeds`；审批无法声明；菜单字段无法声明 |
| `allocation_rule` / `allocation_result` / `demand_allocation` | 仅 list | 无种子、无 detail | 纯配置/结果对象，未纳入声明闸门 |

### 1.2 关键证据

| 事实 | 位置 |
|---|---|
| 权限双段旧码 `sourcing_rule:sourcing_rule_create` 等 10 条 | `v107__sourcing_rule_menu.py:42-58` |
| 两个手写菜单（含 `show_in_sidebar: 0`、`data_permission_hint`） | `v107__sourcing_rule_menu.py:61-92` |
| 类型/序列/权限/参数/审批/菜单常量 | `v325__supplier_sourcing.py:234-308` |
| 审批 policy / condition / step 的幂等插入 | `v325__supplier_sourcing.py:489-532` |
| `SeedDeclaration` 当前字段（无 approval） | `meta/core/seed_declaration.py:39-49` |
| `load_declarations` 只解析 7 个 seeds 子键 | `meta/core/seed_declaration.py:63-86` |
| `check_declaration` 校验类型/编号/权限/参数/doc_flow/菜单 | `meta/core/seed_declaration.py:104-191` |
| 菜单种子仅写入部分列（缺 icon/color/description/sort_order/show_in_sidebar） | `meta/core/seed_generator.py:202-229` |
| `_status_block` 只认顶层 `states` | `meta/core/ui_view_derivation.py:111-125` |
| 审批三表列定义 | `v178__approval_rule_model.py`（conditions: group_no/logic/field_id/operator/value_text/value_number/value_json；steps: step_no/approver_type/approver_ref/approve_mode） |

### 1.3 成本判断

新增一个「带审批 + 菜单 + 类型/编号」的寻源对象，当前必须复制：
- 约 80–120 行手写迁移（常量 + 6 类 upsert + 菜单 INSERT）；
- 一次前端菜单字段手工对齐（icon/color/sort_order/show_in_sidebar）；
- 一次双段/单段权限口径确认。

平台化后同一对象的增量成本：YAML `seeds` 约 40–60 行 + 一条生成命令 + 一条测试。

---

## 2. 能力契约

### C1 状态徽标派生回退 `enum_values`

**问题**：`_status_block` 仅在对象声明顶层 `states` 时返回状态块；寻源配置对象用字段级 `enum_values` 表达状态，导致详情页无状态徽标。

**契约**
- 输入：`meta_obj`。
- 优先级：顶层 `states`（现状）> `status` 字段的 `enum_values` > 不返回。
- `document_profile.state_field` 仍作为字段名覆盖（默认 `status`）。
- 输出结构不变：`{'field': str, 'options': [{'value','label','tone'}]}`。
- `tone` 取自 enum 项的 `color`（缺省 `''`）；`label` 缺省回退 `value`。
- 不改变任何 YAML 声明要求，不新增配置项。

**验收**
- `sourcing_rule`、`sourcing_mode_policy`、`allocation_rule` 的 `derive_detail()` 出现 `status` 块，选项数与 `enum_values` 一致。
- 既有 `customer_consignment_site`（无状态字段）仍无 `status` 键。
- `customer_consignment_consumption`（有顶层 `states`）行为不变。

**改动**：`meta/core/ui_view_derivation.py`（`_status_block`）+ 新测试。

---

### C2 `seeds.approval` 声明化

**问题**：审批策略无法声明，每个新对象都要手写三张表的 upsert。

**YAML 契约**（写在对象 YAML 的 `seeds.approval`，列表，支持一个 BO 多条策略）

```yaml
seeds:
  approval:
    - code: SN_AWARD
      name: 询价授标审批（默认）
      trigger_action: award
      priority: 100
      status: active
      description: 询价授标默认审批
      conditions:
        - group_no: 1
          logic: and
          field: revision_no
          operator: ">="
          value_number: 0.0
      steps:
        - step_no: 1
          approver_type: role
          approver_ref: purchase_manager
          approve_mode: any
```

**归一化规则**
- `subject_bo` 隐式为声明所在对象（`decl.bo`），不单独书写。
- 条件值三选一：`value_text` / `value_number` / `value_json`；同时出现按 text → number → json 取第一个非空。
- `group_no` 缺省 `1`；`logic` 缺省 `and`；`operator` 缺省 `=`。
- `priority` 缺省 `100`；`status` 缺省 `active`。
- `step_no` 缺省按列表顺序 1..n；`approve_mode` 缺省 `any`。

**生成器行为**（`seed_generator`）
- 生成 `APPROVALS = [...]` 常量与 `_seed_approvals(conn)`。
- 执行顺序：types → numbering → permissions → params → doc_flow → menus → **approvals**。
- 幂等键：policy 按 `code`；condition 按 `(policy_id, group_no, field_id, operator, value_text, value_number, value_json)`；step 按 `(policy_id, step_no)`。
- 已存在 policy 时只补缺失的 condition/step，不覆盖既有行（与 v325 的 SKIP 语义一致）。
- 缺 `approval_policies` / `approval_policy_conditions` / `approval_policy_steps` 任一表 → 打印 SKIP，不报错。
- `--update` 模式不处理 approval（只做 create）。

**闸门行为**（`check_declaration`）
- 审批表不存在 → `WARN` 跳过。
- policy 不存在 → `ERROR`（附补种 SQL 建议）。
- 声明的 condition/step 在库中不存在 → `ERROR`。
- 库中多出的 condition/step 不报错（允许运行期扩展）。

**验收**
- 用 `supplier_negotiation` 的 `SN_AWARD` 做首个声明，生成迁移对 v325 结果逐字段对齐（policy 1 条、condition 1 条、step 1 条）。
- 生成迁移连续执行两次：第二次全部 SKIP，行数不变。
- `check_declaration` 0 ERROR。

**改动**：`meta/core/seed_declaration.py`、`meta/core/seed_generator.py` + 新测试。

---

### C3 菜单种子字段补全与权限联动校验

**问题**：`seeds.menus` 已支持（TP-20），但生成器只写 14 列，`icon` / `color` / `description` / `sort_order` / `show_in_sidebar` 被丢弃，`data_permission_hint` 恒为 `{}`、`required_any_permission` 恒为 `0`；寻源两处菜单无法无损迁移。

**契约**
- 菜单 INSERT 补齐字段：`icon`、`color`、`description`、`sort_order`、`show_in_sidebar`、`data_permission_hint`、`required_any_permission`。
- `is_active`、`auto_generated` 改为可声明，缺省均为 `1`。
- 缺省值：`icon=''`、`color=''`、`description=''`、`sort_order=0`、`show_in_sidebar=1`、`data_permission_hint={}`、`required_any_permission=0`。
- `object_types` / `bo_bindings` / `required_permissions` / `page_config` 仍按 JSON 写入。
- v107 两个手写菜单需显式声明 `auto_generated: 0`（现状），生成器不再硬编码 `1`。
- `check_declaration` 新增：菜单声明的 `required_permissions` 每条都必须在 `permissions` 表存在，缺失 → `ERROR`。
- 菜单「权限码双段」检查：声明码匹配 `^([^:]+):\1_` → `WARN`，建议改为单段 `{bo}:{action}`。

**验收**
- v107 的两个菜单可用 `seeds.menus` 无损表达：`show_in_sidebar=0`、`required_permissions` 5 条、`data_permission_hint.resource_types` 一致。
- v325 的 `supplier-sourcing` 菜单 `icon=Files`、`color=#10b981`、`sort_order=40` 无损。
- 生成迁移双跑幂等；`check_declaration` 0 ERROR。

**改动**：`meta/core/seed_generator.py`、`meta/core/seed_declaration.py` + 测试。

---

### C3b `seeds.types` 透传 `document_role` / `direction`

**问题**：v325 的 `SN_RFQ` / `SN_RFI` 头类型写入 `document_role='negotiation'`、`direction=1`，而 `seeds.types` 与生成器不写这两列；若直接声明，生成迁移会丢值（落库为 NULL 或默认值），违反「同值不同写法」。

**契约**
- `seeds.types` 允许可选键 `document_role`、`direction`。
- 生成器 `_insert_type` 仅在声明显式给出时追加这两列（与 TP-24 的 `delivery_relevant` / `description` 同一做法）。
- 未声明时不写，行为与现状一致。

**验收**
- `supplier_negotiation` 生成迁移的 header INSERT 包含 `document_role='negotiation'`、`direction=1`。
- 既有 `sales_quotation` 等声明重新生成后 SQL 列集合不变。

**改动**：`meta/core/seed_generator.py` + 测试。

---

### C4 权限码口径守卫

**问题**：v249 已把权限码归一为单段 `{bo}:{action}`，但 v107 仍写双段；新声明照抄会制造第二套口径。

**契约**
- `check_declaration` 对声明的每条权限码做正则检查：`^([a-z0-9_]+):\1_` → `WARN`，消息含建议单段码。
- 不做自动改写；不阻断生成。
- 寻源声明统一使用单段：`sourcing_rule:create/read/update/delete`（`list` 已并入 `read`）、`sourcing_mode_policy:*`、`supplier_negotiation:*`、`supplier_response:*`。

**验收**
- 使用双段码的测试用例产生 1 条 WARN；单段码无 WARN。

**改动**：`meta/core/seed_declaration.py` + 测试。

---

### C5（可选）对象落地体检 `--audit`

**问题**：新增对象时缺少一个「还差哪些能力」的单一视图。

**契约**（仅在 TP-26~TP-29 完成后评估是否实施）
- `python -m meta.core.seed_generator --bo <bo> --audit` 只读输出能力矩阵：
  `types / numbering / permissions / control_parameters / menus / approval / status / detail / doc_flow`。
- 每项输出 `declared`（声明有无）与 `present`（库中有无）。
- 不写库、不生成文件；退出码恒 0。

**决策点**：若 P4 前四项已完成且用户无明确诉求，本项不实施。

---

## 3. 批次与顺序

| 顺序 | TP | 内容 | 依赖 | 预估 |
|---|---|---|---|---|
| 1 | TP-26 | C1 状态徽标回退 | 无 | 1 文件 + 1 测试 |
| 2 | TP-27 | C2 approval 声明化（平台能力，不产出业务迁移） | 无 | 3 文件 + 1 测试 |
| 3 | TP-28 | C3 菜单字段补全 + C3b types 透传字段 | 无 | 2 文件 + 1 测试 |
| 4 | TP-29 | supplier_negotiation 全量 seeds 声明化（含 approval）并生成 v338 | TP-27、TP-28 | 1 YAML + 1 生成迁移 + 1 测试 |
| 5 | TP-30 | sourcing_rule / sourcing_mode_policy 权限声明化 + C4 守卫，生成 v339 | TP-27 | 2 YAML + 1 生成迁移 + 1 测试 |
| 6 | TP-31 | （可选）存量 sourcing 菜单迁移 / C5 audit | TP-28~30 | 1–2 文件 + 测试 |

顺序理由：先补派生逻辑（零声明成本、风险最低），再补平台短板（approval / menus / types 透传），最后用声明替换手写种子并加守卫。存量 sourcing 菜单迁移涉及 `required_permissions` 双段→单段的数据归一，单列为 TP-31 可选，避免与权限声明化耦合。

---

## 4. 验收矩阵

| 能力 | 命令 | 通过标准 |
|---|---|---|
| C1 | `python d:\filework\test.py --single meta/tests/test_status_derivation.py` | 全绿；既有 detail 测试不回归 |
| C2 | `python d:\filework\test.py --single meta/tests/test_seed_approval.py` | 生成器幂等、闸门 0 ERROR |
| C3 | `python d:\filework\test.py --single meta/tests/test_menu_seed_fields.py` | 7 个字段无损、权限联动校验生效 |
| C3b | `python d:\filework\test.py --single meta/tests/test_type_seed_fields.py` | `document_role`/`direction` 透传；其他对象列集合不变 |
| C4 | `python d:\filework\test.py --single meta/tests/test_permission_code_guard.py` | 双段 WARN、单段无告警 |
| TP-29 | `python d:\filework\test.py --single meta/tests/test_supplier_negotiation_seeds.py` | 与 v325 常量逐项一致；双跑幂等 |
| TP-30 | `python d:\filework\test.py --single meta/tests/test_sourcing_rule_seeds.py` | 权限与 v107 归一后口径一致；双跑幂等 |
| 综合 | `python -m meta.core.seed_declaration --check`（若已有入口）或测试内 `declared_issues` | 声明对象 0 ERROR |

所有测试必须走 `python d:\filework\test.py --single <path>`，禁止直接 pytest。

---

## 5. 数据契约（落库口径）

### 5.1 approval

| 表 | 键 | 写入列 |
|---|---|---|
| `approval_policies` | `code` | `code, name, scope_bo, trigger_action, priority, status, description, created_at` |
| `approval_policy_conditions` | `(policy_id, group_no, field_id, operator, value_*)` | `policy_id, group_no, logic, field_id, operator, value_text, value_number, value_json, created_at` |
| `approval_policy_steps` | `(policy_id, step_no)` | `policy_id, step_no, approver_type, approver_ref, approve_mode, created_at` |

### 5.2 menus

| 列 | 来源 | 缺省 |
|---|---|---|
| `menu_code` / `menu_name` / `menu_path` / `page_type` | 声明 | `menu_code` / `object_list` |
| `object_types` / `bo_bindings` / `required_permissions` / `page_config` / `data_permission_hint` | 声明（JSON） | `[SCOPE_BO]` / `[]` / `[]` / `{}` / `{}` |
| `primary_object_type` / `parent_menu` | 声明 | `SCOPE_BO` / `''` |
| `icon` / `color` / `description` / `sort_order` | 声明 | `''` / `''` / `''` / `0` |
| `show_in_sidebar` / `is_active` / `auto_generated` | 声明 | `1` / `1` / `1`（手写菜单显式声明 `0`） |
| `required_any_permission` | 声明（JSON 或 0） | `0` |

### 5.3 状态徽标

| 来源 | 字段名 | options 取值 |
|---|---|---|
| 顶层 `states` | `document_profile.state_field` 或 `status` | `states[*].code/label/category` |
| `status` 字段 `enum_values` | `status` | `enum_values[*].value/label/color` |

---

## 6. 风险与回滚

| 风险 | 缓解 |
|---|---|
| 生成迁移与手写迁移值不一致 | 先 `--dry-run` 逐项 diff；只允许同值不同写法；不一致则先修正声明 |
| 菜单字段补全后重复插入 | 按 `menu_code` 查重，已存在 SKIP；不改既有行 |
| approval 生成误改既有策略 | 只在 policy 不存在时创建；存在时仅补缺失 condition/step |
| 状态徽标影响既有详情 | 顶层 `states` 优先，行为不变；只对无 states 且无 status 块的对象生效 |
| 其他 Agent 并发占用迁移版本号 | 生成前复查当前最大版本，冲突则顺延 |

回滚：
- TP-26：回退 `ui_view_derivation._status_block` 的 fallback 分支即可。
- TP-27/28/29：生成迁移自带 `rollback()`，按 code 删除对应 policy/condition/step 与菜单；YAML 声明可独立回退。
- 所有手写迁移保留，不依赖生成迁移即可恢复原状。

---

## 7. 二次检查（已核对项）

- [x] `SeedDeclaration` 无 approval 字段（`seed_declaration.py:39-49`）。
- [x] 生成器菜单 INSERT 缺 5 个展示字段（`seed_generator.py:202-229`）。
- [x] v107 权限为双段旧码（`v107:42-58`），v249 已归一为单段。
- [x] v107 菜单 `show_in_sidebar: 0`（`v107:86`），生成器当前不写该列。
- [x] v325 审批三表的真实列名与幂等键（`v325:489-532`、`v178` 三表 DDL）。
- [x] `_status_block` 只读 `states`（`ui_view_derivation.py:111-115`）。
- [x] 寻源 7 个对象均无 `seeds` 声明；supplier_negotiation 5 个对象均 `skip_auto_menu: true`。
- [x] 当前迁移最大版本 337（TP-24 刚生成 v335–v337），下一号从 v338 起。

**待确认（实施前需拍板）**
1. `sourcing_rule` 的 `list` 权限是否按 v249 口径并入 `read`（建议：是）。
2. `supplier_negotiation` 的 3 个参数名带 `supplier_sourcing.` 前缀，是否保持原名（建议：保持，避免迁移改名）。
3. TP-30 的 `--audit` 是否本批实施（建议：前四项完成后再定）。

---

## 8. 附：批次完成定义（DoD）

每个 TP 完成需同时满足：
1. 代码 / YAML 改动完成，中文注释；
2. 新增测试与受影响回归全绿（`test.py --single`）；
3. 生成迁移双跑幂等（如涉及）；
4. 显式 `git add` 本 TP 文件，单个 commit，message 含 `[pm-authorized]`；
5. 不改共享服务、不动他人未提交文件。
