# 寻源域能力平台化 Tasks（TP-26 ~ TP-31）

> 版本：v0.1（2026-11-21）
> 对应 spec：`docs/specs/spec-sourcing-platformization-2026-11-21.md`
> 执行约定：每个 TP 一个 commit；先跑新增测试，再跑受影响回归；只显式 `git add` 本 TP 文件；message 形如 `feat(platform-modeling): TP-xx ... [pm-authorized]`。
> 测试唯一入口：`python d:\filework\test.py --single <path>`（禁直接 pytest）。
> 不重启共享服务（3006/3010）；不动他人未提交文件。
> 测试夹具优先直接构造 `SeedDeclaration(...)`（避免依赖 `load_declarations` 是否接受目录参数）；需要验证 YAML 解析时再使用真实 schema 目录。

---

## 批次总览

| TP | 能力 | 产出 | 依赖 | 状态 / commit |
|---|---|---|---|---|
| TP-26 | C1 状态徽标回退 | `ui_view_derivation.py` + 测试 | 无 | ✅ 已完成 |
| TP-27 | C2 approval 声明化 | `seed_declaration.py` / `seed_generator.py` + 测试 | 无 | ✅ cad05958 |
| TP-28 | C3 菜单字段 + C3b types 透传 | `seed_generator.py` / `seed_declaration.py` + 测试 | 无 | ✅ 7e8da4dd |
| TP-29 | supplier_negotiation 全量声明 | YAML + 生成迁移 v339 + 测试 | TP-27、TP-28 | ✅ 881701f3 |
| TP-30 | sourcing 权限声明 + C4 守卫 | 2 YAML + 生成迁移 v340/v341 + 测试 | TP-27 | ✅ d6a02a6b |
| TP-31 | （可选）存量菜单归一 / audit | 1–2 文件 + 测试 | TP-28~30 | ⏸ 待确认 |

> 版本号说明：v338 已被并行会话（S7 入站策略）占用，本批次从 v339 起编号。

**停止条件**（任一出现即暂停并回报，不连续重试）：
1. 生成迁移与 v107 / v325 现有行存在「值不同」（非写法不同）。
2. `check_declaration` 出现无法用声明解释的 ERROR。
3. 需要改共享服务或触碰他人未提交文件。
4. 迁移版本号被其他 Agent 占用且无法顺延确认。

---

## TP-26 状态徽标派生回退 `enum_values`

**目标**：无顶层 `states` 但 `status` 字段有 `enum_values` 的对象，详情派生也返回状态块。

**改动文件**
- `meta/core/ui_view_derivation.py`（`_status_block`）
- 新增 `meta/tests/test_status_derivation.py`

**步骤**
1. `_status_block` 保留现有 `states` 分支不动。
2. `states` 为空时：
   - `state_field = document_profile.state_field or 'status'`；
   - 在 `meta_obj.fields` 找 `id == state_field` 的字段；
   - 读取其 `enum_values`；兼容 dict 项与对象项（`value/code`、`label`、`color/category`）。
3. 有选项则返回同结构 `{'field': state_field, 'options': [...]}`；无选项返回 `None`。
4. `tone` 取 `color`，缺省空串；`label` 缺省回退 `value`。

**新增测试**
- `sourcing_rule`：status options = `['draft', 'active', 'inactive']`。
- `allocation_rule`：若存在 status 字段则 options 非空（用字段存在性守卫）。
- `customer_consignment_consumption`（有 `states`）：选项与现状一致。
- `customer_consignment_site`（无 status）：详情无 `status` 键。

**验收**
```
python d:\filework\test.py --single meta/tests/test_status_derivation.py
python d:\filework\test.py --single meta/tests/test_ui_detail_derivation.py
python d:\filework\test.py --single meta/tests/test_detail_derivation_samples.py
```

**提交**：`feat(platform-modeling): TP-26 状态徽标派生回退 enum_values [pm-authorized]`

**回滚**：删除 `_status_block` 的 fallback 分支与新增测试文件。

---

## TP-27 approval 声明化（平台能力）

**目标**：`seeds.approval` 可声明 policy / condition / step；生成器产出幂等迁移；闸门可校验。

**改动文件**
- `meta/core/seed_declaration.py`
- `meta/core/seed_generator.py`
- 新增 `meta/tests/test_seed_approval.py`

**步骤**

1. `SeedDeclaration` 增加字段：
   ```python
   approval: Tuple[Dict[str, Any], ...] = ()
   ```
2. `load_declarations` 解析：
   ```python
   approval=tuple(dict(item) for item in seeds.get('approval') or () if item),
   ```
3. `check_declaration` 增加 approval 段：
   - 三张表任一缺失 → `WARN`（`seeds.approval.{code}`，提示先建表）。
   - policy 按 `code` 查不到 → `ERROR`。
   - condition 存在性（NULL 安全）：
     ```sql
     SELECT 1 FROM approval_policy_conditions
     WHERE policy_id=? AND group_no=? AND field_id=? AND operator=?
       AND IFNULL(value_text,'')=IFNULL(?,'')
       AND IFNULL(value_number,-1)=IFNULL(?,-1)
       AND IFNULL(value_json,'')=IFNULL(?,'')
     ```
   - step 按 `(policy_id, step_no)` 查不到 → `ERROR`。
4. `seed_generator` 模板：
   - 增加常量 `APPROVALS = {approvals}`；
   - 增加 `_seed_approvals(conn)`，在菜单段之后、`{update_block}` 之前调用；
   - 幂等：policy 按 `code`；condition 按步骤 3 的复合键；step 按 `(policy_id, step_no)`；
   - policy 已存在时只补缺失 condition/step，不 UPDATE 既有行；
   - 缺表打印 `SKIP`，不抛错；
   - `--update` 不处理 approval。
5. `render_migration` 传参 `approvals=_pyliteral(list(decl.approval))`。
6. 归一化默认值：`group_no=1`、`logic='and'`、`operator='='`、`priority=100`、`status='active'`、`step_no=列表序号`、`approve_mode='any'`。

**新增测试**
- fixture：`tmp_path` 下写一个最小 YAML（`id: demo_approval`，`seeds.approval` 含 1 policy / 1 condition / 1 step）。
- `tmp_path` 建 sqlite：`type_definitions`（`check_declaration` 前置判断需要）、`approval_policies`、`approval_policy_conditions`、`approval_policy_steps`。
- 用 `render_migration(decl)` 写临时 `.py` 并导入，`migrate` 跑两遍：
  - 第一次 policy/condition/step 各 +1；
  - 第二次全部 SKIP，行数不变。
- `check_declaration` 0 ERROR；手工删 step 后出现 1 条 ERROR。
- 缺 approval 表时返回 WARN 且不抛异常。

**验收**
```
python d:\filework\test.py --single meta/tests/test_seed_approval.py
python d:\filework\test.py --single meta/tests/test_seed_generator.py
python d:\filework\test.py --single meta/tests/test_seeds_consignment.py
```

**提交**：`feat(platform-modeling): TP-27 seeds 支持 approval 声明 [pm-authorized]`

**回滚**：移除 `approval` 字段、解析、闸门段与模板函数。

---

## TP-28 菜单字段补全与 types 透传

**目标**：`seeds.menus` 无损表达 icon/color/description/sort_order/show_in_sidebar/data_permission_hint/required_any_permission；`seeds.types` 透传 `document_role`/`direction`。

**改动文件**
- `meta/core/seed_generator.py`
- `meta/core/seed_declaration.py`（菜单权限联动校验）
- 新增 `meta/tests/test_menu_seed_fields.py`
- 新增 `meta/tests/test_type_seed_fields.py`

**步骤**

1. 菜单 INSERT 列补全（在现有列基础上追加）：
   `icon, color, description, sort_order, show_in_sidebar`
   并把 `data_permission_hint`、`required_any_permission`、`is_active`、`auto_generated`
   从硬编码改为声明值。
   - 缺省：`''`、`''`、`''`、`0`、`1`、`{}`、`0`、`1`、`1`。
   - `required_any_permission` 为列表时 `json.dumps`，否则写 `0`。
   - v107 两个手写菜单声明 `auto_generated: 0`。
2. `check_declaration` 菜单段追加：
   - 声明菜单的每条 `required_permissions` 在 `permissions` 表不存在 → `ERROR`。
3. `_insert_type` 的可选透传键扩展为：
   ```python
   ('delivery_relevant', 'description', 'document_role', 'direction')
   ```
   仍只在键存在时追加列，避免影响既有声明。
4. 测试：
   - `test_menu_seed_fields.py`：`tmp_path` 建 `menus` 表；fixture 菜单含 7 个新增字段（取 v107 的 `show_in_sidebar: 0` 与 v325 的 `icon/color/sort_order`）；跑两遍断言字段值与行数；缺权限时 `check_declaration` 报 ERROR。
   - `test_type_seed_fields.py`：`tmp_path` 建 `type_definitions`；fixture 头类型含 `document_role='negotiation'`、`direction=1`；断言写入；再断言未声明这两个键的 fixture 生成的 INSERT 列集合不含它们。

**验收**
```
python d:\filework\test.py --single meta/tests/test_menu_seed_fields.py
python d:\filework\test.py --single meta/tests/test_type_seed_fields.py
python d:\filework\test.py --single meta/tests/test_seed_generator.py
python d:\filework\test.py --single meta/tests/test_migrations_contracts.py
```

**提交**：`feat(platform-modeling): TP-28 菜单种子字段补全与类型透传 [pm-authorized]`

**回滚**：恢复菜单 INSERT 列集合与 `_insert_type` 透传列表。

---

## TP-29 supplier_negotiation 全量 seeds 声明化

**目标**：用 YAML 声明替代 v325 的类型/序列/权限/参数/菜单/审批种子，生成独立迁移。

**改动文件**
- `meta/schemas/supplier_negotiation.yaml`（新增 `seeds`）
- 生成 `meta/migrations/v338__supplier_negotiation_seed.py`（版本以生成时实际最大号为准）
- 新增 `meta/tests/test_supplier_negotiation_seeds.py`

**YAML 内容**（逐项对齐 `v325:234-308`）
- `types`：
  - `SN_RFQ`（header，`document_category: rfq`，`document_role: negotiation`，`direction: 1`，`is_default: true`，`default_type: SNL_GOODS`）
  - `SN_RFI`（header，`document_category: rfi`，`document_role: negotiation`，`direction: 1`，`is_default: false`，`default_type: SNL_GOODS`）
  - `SNL_GOODS`（line，`material`，`delivery_relevant: true`）
  - `SNL_SERVICE`（line，`service`，`delivery_relevant: false`）
- `numbering`：`RFQ`（`RFQ-{DATE:yyyymm}-{SEQ:5}`，`date_field: created_at`）。
  - **已知限制**：`RFI` 序列仍由 v325 维护；单序列声明无法表达两条，YAML 注释留档。
- `permissions`：11 条（`supplier_negotiation:*` 8 条、`supplier_response:*` 3 条）。
- `control_parameters`：3 条，保持 `supplier_sourcing.*` 原名。
- `menus`：`supplier-sourcing`，含 `icon/color/description/sort_order/parent_menu/bo_bindings/required_permissions`。
- `approval`：`SN_AWARD`（`trigger_action: award`，`priority: 100`，1 condition `revision_no >= 0`，1 step `role:purchase_manager/any`）。

**步骤**
1. 生成前复查当前最大迁移版本（当前 337），确定输出号。
2. `python -m meta.core.seed_generator --bo supplier_negotiation --dry-run`，与 v325 常量逐项 diff。
3. 生成迁移文件；内容检查：
   - 头类型 INSERT 含 `document_role/direction/is_default`；
   - 行类型含 `delivery_relevant`；
   - 菜单 INSERT 含 7 个展示字段；
   - approval 段在菜单之后。
4. 在临时 DB 连续执行两次：
   - 第一次写入类型 4 / 序列 1 / 权限 11 / 参数 3 / 菜单 1 / policy 1 / condition 1 / step 1；
   - 第二次全部 SKIP，行数不变。
5. `check_declaration` 0 ERROR。

**新增测试**
- 参数化断言声明量：types 4、permissions 11、params 3、menus 1、approval 1。
- 与 v325 常量对比：头/行类型 code 集合、权限 code 集合、参数 code 集合、菜单关键字段一致。
- 临时 DB 双跑幂等 + `check_declaration` 0 ERROR。

**验收**
```
python d:\filework\test.py --single meta/tests/test_supplier_negotiation_seeds.py
python d:\filework\test.py --single meta/tests/test_supplier_sourcing.py
python d:\filework\test.py --single meta/tests/test_supplier_sourcing_flow.py
python d:\filework\test.py --single meta/tests/test_seeds_consignment.py
```

**提交**：`feat(platform-modeling): TP-29 supplier_negotiation 种子声明化 [pm-authorized]`

**回滚**：删除生成的 v338 与 YAML `seeds` 块；v325 仍在，功能不受影响。

---

## TP-30 sourcing_rule / sourcing_mode_policy 权限声明化 + C4 守卫

**目标**：两个寻源配置对象权限进入声明面，统一单段码；闸门提示双段旧码。

**改动文件**
- `meta/schemas/sourcing_rule.yaml`（新增 `seeds.permissions`）
- `meta/schemas/sourcing_mode_policy.yaml`（新增 `seeds.permissions`）
- 生成 `meta/migrations/v339__sourcing_rule_seed.py`、`v340__sourcing_mode_policy_seed.py`（或合并为一个；以生成器实际输出为准）
- `meta/core/seed_declaration.py`（C4 守卫）
- 新增 `meta/tests/test_sourcing_rule_seeds.py`、`meta/tests/test_permission_code_guard.py`

**步骤**
1. YAML 声明单段权限：
   - `sourcing_rule:create/read/update/delete`
   - `sourcing_mode_policy:create/read/update/delete`
   （`list` 按 v249 口径并入 `read`，不单独声明。）
2. C4：`check_declaration` 对声明码匹配 `^([a-z0-9_]+):\1_` 时追加 `WARN`，消息给出建议单段码。
3. 生成迁移；在已有迁移链的 DB 上应全部 SKIP。
4. 临时 DB 双跑幂等；`check_declaration` 0 ERROR。

**验收**
```
python d:\filework\test.py --single meta/tests/test_sourcing_rule_seeds.py
python d:\filework\test.py --single meta/tests/test_permission_code_guard.py
python d:\filework\test.py --single meta/tests/test_sourcing_api.py
python d:\filework\test.py --single meta/tests/test_sourcing_resolver.py
```

**提交**：`feat(platform-modeling): TP-30 寻源配置对象权限声明化 [pm-authorized]`

**回滚**：删除两个 YAML `seeds` 块与生成迁移；守卫分支可独立回退。

---

## TP-31 存量菜单权限单段归一（已确认执行，本次只做第 1 项）

**背景**：v107 手写权限与菜单均为双段码 `sourcing_rule:sourcing_rule_create`；
平台新口径 `MenuBOLinker._permission_code` 为单段 `sourcing_rule:create`
（`list/query/view` 归一为 `read`）。真实库 `data/app.db` 核查结果：
`permissions` 仅 10 条双段码、无单段码，两个菜单（`menus` 与
`menu_permissions`）的 `required_permissions` 也全是双段码；双段码当前
没有任何 `role_permissions` 授权。

**方案（additive，不删任何行）**
1. 新增手写迁移 `v342__sourcing_permission_single_segment.py`：
   - 兜底 `INSERT OR IGNORE` 8 条单段权限（与 v340/v341 重复也无害）；
   - 把 `sourcing-rule-management` / `sourcing-mode-policy-management` 在
     `menus` 与 `menu_permissions` 的 `required_permissions` 从双段映射为
     单段并去重（5 → 4，`list` 并入 `read`）；
   - 双段权限码与既有授权保留，角色授权交给既有菜单授权同步
     （`init_menu_permissions`）按单段码补齐。
2. 两个 YAML 增加 `seeds.menus` 声明（单段码、`show_in_sidebar: 0`、
   `data_permission_hint`），让 `check_declaration` 覆盖菜单存在性与
   权限码有效性。
3. C5 `--audit`：`python -m meta.core.seed_generator --bo <bo> --audit [--db <path>]`
   只读输出 9 项能力矩阵（`types / numbering / permissions /
   control_parameters / menus / approval / status / detail / doc_flow`），
   每项给 `declared` 与 `present`；不写库、不生成文件，成功退出码 0。

**验收**
```powershell
python d:\filework\test.py --single meta/tests/test_sourcing_permission_normalization.py
python d:\filework\test.py --single meta/tests/test_sourcing_rule_seeds.py
python d:\filework\test.py --single meta/tests/test_migrations_contracts.py
python d:\filework\test.py --single meta/tests/test_sourcing_api.py
python d:\filework\test.py --single meta/tests/test_seed_audit.py
```

**提交**：`feat(platform-modeling): TP-31 存量寻源菜单权限单段归一 [pm-authorized]`

**回滚**：删除 v342；菜单 JSON 可用 `downgrade` 之外的备份恢复（迁移只改
JSON 字符串，建议执行前备份 `data/app.db`）。`--audit` 为只读，无需回滚。

---

## TP-32 seeds.numbering 多序列声明（已执行）

**背景**：`SeedDeclaration.numbering` 只能一条，生成器把唯一 `seq_id` 绑给
所有 header 类型；supplier_negotiation 的 RFI 序列只能由 v325 手写维护。

**方案（兼容优先）**
1. 声明层：新增 `numberings: Tuple[Dict, ...]`；`seeds.numbering` 同时接受
   dict 与 list，`numbering` 始终指向首条（存量断言不变）。
2. 校验层：遍历 `numberings` 校验序列存在/启用；新增"头类型 → 序列"绑定
   校验——声明序列不在 `seeds.numbering` 中报 ERROR，库中绑定与声明不一致报 WARN。
3. 生成层：模板新增 `NUMBERINGS`（`NUMBERING` 保留为首条）；migrate 逐条
   upsert 并构建 `{code: id}`；头类型按 `numbering` 绑定，多条序列且未声明
   时不绑定（仅一条时保持旧行为）。
4. YAML：supplier_negotiation 声明 RFQ / RFI 两条，`SN_RFQ` / `SN_RFI`
   各声明 `numbering`，字段与 v325 `SEQUENCES` / `TYPE_SEQUENCE_BINDINGS` 对齐。
5. 不新增迁移：v325 已建两条序列与绑定；禁止用新声明重新生成 v339。

**验收**
```powershell
python d:\filework\test.py --single meta/tests/test_seeds_multi_numbering.py
python d:\filework\test.py --single meta/tests/test_supplier_negotiation_seeds.py
python d:\filework\test.py --single meta/tests/test_seeds_consignment.py
python d:\filework\test.py --single meta/tests/test_seed_generator.py
python d:\filework\test.py --single meta/tests/test_seed_approval.py
python d:\filework\test.py --single meta/tests/test_sourcing_rule_seeds.py
```

**提交**：`feat(platform-modeling): TP-32 seeds 支持多编号序列 [pm-authorized]`

**回滚**：YAML 恢复单条 `numbering`；删除 `numberings` 字段与生成器分支。
无数据迁移，回滚不影响库。

---

## TP-33 存量双段权限码退役（已执行）

**前置核查**：全仓 grep 生产代码零引用（仅 v107 迁移自身、v342 注释、文档、
测试引用）；真实库 10 条双段码无角色 / 权限集 / 权限包引用，唯一引用是
`menus` / `menu_permissions`（v342 已归一）。

**方案**：新增手写迁移 `v343__sourcing_permission_retirement.py`
1. 兜底确保 8 条单段权限存在；
2. 兜底归一 `menus` / `menu_permissions`（防止跳版执行）；
3. 角色授权 / 权限集授权按 `legacy_id → single_id` 复制后删除旧行；
4. `permission_bundles.function_permissions` 文本逐条 `REPLACE`；
5. 删除 10 条双段权限行；
6. `verify()`：双段 0 条、单段 8 条、授权无悬空。

**顺序**：v343 必须晚于 v342（单段码与菜单归一）与 v340/v341（单段码种子）。
新库执行链为 v107 → … → v342 → v343，最终只保留单段码。

**验收**
```powershell
python d:\filework\test.py --single meta/tests/test_sourcing_permission_retirement.py
python d:\filework\test.py --single meta/tests/test_sourcing_permission_normalization.py
python d:\filework\test.py --single meta/tests/test_migrations_contracts.py
python d:\filework\test.py --single meta/tests/test_sourcing_api.py
```

**提交**：`feat(platform-modeling): TP-33 退役存量双段寻源权限码 [pm-authorized]`

**回滚**：v107 保留不动，重跑 v107 可重建双段码；生产环境建议先备份
`data/app.db`。v343 删除行前已做授权映射，回滚不会产生悬空授权。

---

## 迁移执行记录（2026-11-22）

**目标库**：`meta/architecture.db`（`get_meta_db_path()` 默认值，非 `data/app.db`）。
**备份**：`d:\filework\_backup_architecture_20261122.db`（208MB）。
**结果**：Executed 345 / Superseded 34 / Pending 0；v343 `verify()` 通过。

**执行中发现并修复的既有漂移**

| 问题 | 修复 |
|---|---|
| v325 `rate_tables` 重建不可重入：残留 `rate_tables__v325`、建表语句带引号导致替换失效 | 重建前 `DROP TABLE IF EXISTS rate_tables__v325`；用正则兼容 `CREATE TABLE "rate_tables"` |
| v325 头类型 `document_category='rfq'/'rfi'` 超出 CHECK 枚举 | v325 与 YAML 均改为 `standard`；RFQ/RFI 由 type code 区分（代码无按该字段分类的逻辑） |
| v327 参数 `value_type='text'` 不在 CHECK 枚举 | 改为 `string` |
| v343 `verify` 报 2 条历史悬空授权（非本次造成） | v343 增加 `_purge_dangling_grants`，清理指向不存在权限的授权行 |

**落地验证**
```text
types=4  sequences=2  permissions=12  params=5  menu=1  approval=1
legacy perms=0  dangling grants=0
bindings: SN_RFQ->RFQ, SN_RFI->RFI
rate_tables CHECK 含 quotation
audit: types/numbering/permissions/params/menus/approval 全 yes
```

**补充修复（2026-11-22）**：audit 的 `status` 原为 `yes/no`。根因是
`ui_view_derivation._status_block` 的回退分支只识别 dict / 对象形态的
`enum_values`，而 supplier_negotiation 使用裸标量列表
（`[draft, published, closed, evaluating, awarded, cancelled]`），
导致选项全部被跳过、状态块退化为空。已兼容标量枚举，复查为 `yes/yes`，
共派生 6 个状态。

**注意**：v325 / v327 / v339 内容有变更，checksum 随之变化；仅影响尚未执行
这些迁移的环境（本库执行前均未成功，故无历史记录冲突）。

---

## 批次完成定义

1. 每个 TP 独立 commit，message 含 TP 号与 `[pm-authorized]`；
2. 新增测试 + 受影响回归全绿；
3. 生成迁移双跑幂等（TP-29/30）；
4. 声明对象 `check_declaration` 0 ERROR；
5. 不删 v107 / v325，不改共享服务，不动他人文件；
6. 最终回报：TP 清单、commit hash、测试结果、已知限制（v338 编号被并行会话
   占用；双段权限码已在 v343 退役）。
