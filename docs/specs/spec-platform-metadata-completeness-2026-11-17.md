# 平台元数据完备性与单一真源 Spec（Metadata Completeness & Single Source of Truth）

> 版本：v1.0 ｜ 日期：2026-11-17 ｜ 状态：待评审（未写任何代码）
> 目标：把「新增业务对象时靠人记忆补齐」的隐性流程，收敛为**可校验、可失败、可解释**的平台机制。
> 上游依据：`spec-purchase-contract-object-model-2026-11-16.md`（Wave A）、`spec-purchase-contract-wave-b-2026-11-17.md`（Wave B）实施复盘；8 个头部产品扩展模型对标（SAP S/4HANA RAP、Oracle Fusion、D365 F&O、Salesforce、NetSuite、ServiceNow、Odoo、Workday）。
> 平台基线：`meta/tools/sync_schema.py`（YAML→期望结构、CHECK 比对与重建）、`meta/core/migration_runner.py`（checksum + prerequisites + verify）、`meta/core/doc_flow_schema.py`（池常量）、`meta/core/rule_scenarios.py`（启动期闭合校验范式）
> 证据等级：`C` = 代码已核实；`R` = 本次复盘结论；`B` = 对标结论（含官方文档）

---

## 实现契约摘要（≤50 行，实现期只读本节）

- **不新增业务表、不改业务行为**：本 Spec 全部是校验、注册表与测试基础设施。
- **P0-1 枚举单一真源**：复用 `sync_schema` 的 `build_expected_schema()` / `compare()`，新增 2 个测试：
  - 测试 A（L0，快）：YAML 期望 CHECK ↔ `generated_schema.sql` 解析结果，0 漂移。
  - 测试 B（L2，integration）：临时库跑全量迁移 → `sync_schema --check`，0 漂移（专治 v294 那类「YAML 加了枚举、DB CHECK 没跟上」）。
- **P0-2 新 BO 完备性自检**：新增 `meta/core/bo_completeness.py`：
  - 输入：YAML 元数据装载入口（与 `sync_schema` 同源）+ 显式声明表 `BO_SEED_REQUIREMENTS`。
  - 输出：`ERROR`（缺类型行/编号序列/权限码/doc_flow 规则/池注册/参数定义）与 `WARN`（审批策略）。
  - 入口：`python -m meta.core.bo_completeness --check`；同时作为 L0 测试调用。
  - 豁免：`EXEMPTIONS = {bo: (reason, owner, expire)}`，过期即 ERROR。
- **P1-3 池注册表**：`doc_flow_schema.POOL_BY_SOURCE_BO` 为唯一映射；`computation_service` 删除 `if object_type ==` 分支，改查表；未登记对象保持原有返回语义（不抛错）。
  - 启动期 `validate_pool_registry()`：`doc_flow_rules` 中出现的每个 pool 必须有常量 + 至少一个 source_bo 映射。
- **P1-4 测试 schema 派生**：新增 `meta/tests/shared/schema_subset.py`，从 `generated_schema.sql` 解析 `CREATE TABLE` 子集，替代手搓 MemDS DDL（先试点 2 个文件，不做全量改造）。
  - 边界：结构演进类测试仍保留自身 DDL（沿用 `meta/tests/shared/db_schema.py` 已确立的约束）。
- **P2-5 迁移可回滚性标注**：迁移模块可声明 `IRREVERSIBLE = True` 与 `ROLLBACK_NOTE`；runner 仅记录与展示，不实现自动 downgrade，恢复走备份。
- **明确不做**：窄 DSL 跨对象约束（P3）、Key User 二阶扩展层（战略），触发条件见 §8。
- 迁移：**本 Spec 不新增迁移**（无表结构变更）。
- 测试入口：`python d:\filework\test.py --root d:\filework\w12w14-worktree --file <path>`（禁 pytest）。

---

## 1. 问题定义

### 1.1 事实（来自 Wave A/B 实施）

新增 `purchase_contract` 实际投入 = 1 份 YAML + 9 个迁移 + 1 个 1400 行守卫 + 5 处平台硬编码分派点。其中平台真正「声明即得」的只有结构/CRUD/UI/权限校验/审计。

### 1.2 五个缺口与本次定性

| # | 缺口 | 本次实施代价 | 定性（R/B） |
|---|---|---|---|
| G1 | 种子数据（类型/序列/权限/审批策略/参数/doc_flow 规则）全靠手写迁移 | v288~v290 | **行业普遍**：SAP 用 CTS、Oracle 用 FSM 配置包、Salesforce 用 Metadata API，仍需人声明；头部多做的是「与代码同包、可回滚」 |
| G2 | 跨对象语义约束只能写 Python | 1400 行守卫 | **行业边界**：8 家中 7 家用代码；仅 Salesforce Validation Rule 支持同记录 + ≤10 层父级 lookup 公式，不能 SOQL/DML |
| G3 | 注册点/分派点漏挂不报错 | 池分支、拦截器注册、动作注册 | **行业普遍**，但头部让它「部署期红灯」：CoC 签名编译报错、ATC、Update Set 预览、`selection_add` 强制 ondelete |
| G4 | YAML 枚举 ↔ DB `CHECK` 两份真相 | v294 12 步重建表 | **我们独有**：Salesforce/ServiceNow/Workday 无 DDL；Oracle 值集是数据行；D365 部署自动 sync |
| G5 | 测试 schema 手搓 | `get_table_columns` 补桩 | **结构可生成**（scratch org / SDK / test double），数据手写是常态 |

### 1.3 设计原则

1. **单一真源**：同一事实只允许一处声明；其余全部生成或校验。
2. **失败前置**：能从「运行期静默」提前到「提交前红灯」的，一律提前。
3. **零行为变更**：所有校验默认只读；新增机制不得改变既有单据行为。
4. **可解释**：每条失败必须指出「缺什么、在哪张表、怎么补」。

---

## 2. 总体设计：三层防线

| 层 | 时机 | 机制 | 覆盖缺口 |
|---|---|---|---|
| L1 写时 | 开发提交前 | `.trae/rules` + 新对象清单（文档） | G1 G2 |
| L2 构建时 | `test.py` / CI | 枚举漂移测试、BO 完备性测试、池注册表校验 | G3 G4 |
| L3 运行期 | 服务启动 | `validate_pool_registry()`（沿用 `rule_scenarios.validate_registry` 范式） | G3 |

---

## 3. P0-1 枚举单一真源

### 3.1 现状（C）

- `meta/tools/sync_schema.py` 已具备：`build_expected_schema(meta_objects)`、`compare(actual, expected)`（报告键含 `check_missing`）、`apply_schema_fixes()`（ADD COLUMN / 类型对齐 / CHECK 重建）。
- 缺口不在能力，在**没有被强制运行**：v294 才发现 `vendor_invoices.document_category` 的 CHECK 不含 `prepayment`。

### 3.2 设计

**测试 A（L0，快速）**：`meta/tests/test_schema_enum_consistency.py`

- 用与 `sync_schema` 完全同源的装载入口取期望结构，解析 `generated_schema.sql` 得到实际结构，断言 `compare()` 的 `check_missing` 为空。
- 禁止另写 YAML 解析器：直接复用 `sync_schema.get_all_meta_objects()`（已存在，无需新抽函数）。

**测试 B（L2，integration）**：`meta/tests/integration/test_schema_migration_drift.py`

- 建临时 SQLite → `sync_schema_from_meta()` 按当前 YAML 建基线（= 新库启动路径）→ 依序执行 `meta/migrations/` 全部迁移 → `load_db_schema()` + `compare_schema()` → 断言 0 漂移。
- 实施结论（2026-11-17）：存量迁移链**无法从零重建**（如 v177 在 `menus.page_type` CHECK 上与当前快照不兼容而中止），属既有问题，另立任务。故本测试只断言 `check_missing` / `missing_columns` / `type_mismatches`，`missing_tables` 仅豁免已登记的历史退役表 `group_data_permissions`（v072 RENAME / v089 DROP）。这意味着它能守住「枚举与列漂移」，不能作为「新库可启动」的证明。
- 慢（约 27s），登记为 L2（参考 `docs/testing/README.md` 分层）。

### 3.3 可选收敛（阶段 2 再做）

把 v294 的 12 步重建逻辑抽为 `meta/core/sqlite_check_rebuild.py::rebuild_check(conn, table, expected_check_sql)`，供迁移与 `sync_schema` 共用。**本 Spec 不强制**，避免一次动两处。

### 3.4 验收

- [ ] YAML 新增一个枚举值、不更新迁移时，测试 B 失败并指出表名与缺失值。
- [ ] 测试 A/B 在正确状态下均为绿；测试 A 单文件耗时 < 2s。

---

## 4. P0-2 新 BO 完备性自检

### 4.1 为什么需要显式声明表

「一个 BO 需要哪些种子」并非全部可从 YAML 推导：控制参数定义写在 spec/迁移里，审批策略与权限码也不是 YAML 的字段。因此采用**显式声明 + 自动核对 DB**，而不是猜测。

### 4.2 文件与接口

新增 `meta/core/bo_completeness.py`：

```
BO_SEED_REQUIREMENTS = {
    'purchase_contract': {
        'types': [('header', 'PC', True), ('line', 'PCL_STD', True), ('line', 'PCL_SVC', True)],
        'numbering': 'PC',
        'permissions': ['purchase_contract:create', '...:read', '...:update', '...:delete'],
        'doc_flow_rules': ['purchase_contract_line_release'],
        'doc_flow_source_bo': ['purchase_contract_line'],
        'control_parameters': ['pc_approval_threshold', 'pc_over_release_mode'],
        'approval_policy': 'PC_APPROVAL_DEFAULT',   # WARN
    },
    ...
}

EXEMPTIONS = {
    # bo: (reason, owner, expire_date)
}

def check(bo: str, ds=None) -> List[Issue]
def check_all(ds=None) -> List[Issue]
def format_issues(issues) -> str
```

- `Issue`：`{level: ERROR|WARN, bo, item, message, fix_hint}`。
- 数据源：传 `ds` 时查库；不传时用 `meta.core.db_path.get_meta_db_path()`（与迁移一致）。
- CLI：`python -m meta.core.bo_completeness --check [--bo purchase_contract]`，有 ERROR 时退出码 1。

### 4.3 检查项定义

| 检查 | 表 | 判定 | 级别 |
|---|---|---|---|
| 头/行类型存在 | `type_definitions(scope_bo, level, code)` | active 且 code 命中 | ERROR |
| 编号序列挂接 | `type_definitions.number_sequence_id` → `number_sequences` | 头类型序列存在且 active | ERROR |
| 默认行类型 | `type_definitions.default_type_id` | 行类型可解析 | ERROR |
| 权限码 | `permissions(code)` | 全部存在 | ERROR |
| doc_flow 规则 | `doc_flow_rules(source_bo, pool)` | 规则行存在且 pool 在 `POOL_BY_SOURCE_BO` | ERROR |
| 池注册 | `POOL_BY_SOURCE_BO` | source_bo 可解析 | ERROR |
| 参数定义 | `control_parameter_defs(code)` | 存在且 active | ERROR |
| 审批策略 | `approval_policies` | 存在 | WARN |
| 组织范围列 | YAML `org_scope.field` | 字段在 BO 中存在 | ERROR（纯 YAML 自检） |

### 4.4 豁免

`EXEMPTIONS[bo] = (reason, owner, expire)`：未过期降为 WARN 并打印；过期直接 ERROR。禁止无 owner 的豁免。

### 4.5 运行时机

- L0 测试 `meta/tests/test_bo_completeness.py`：内存库验证判定逻辑（缺失/豁免/未登记/格式化），不依赖真实平台库。
- 迁移库断言：`meta/tests/integration/test_schema_migration_drift.py` 在「YAML 基线 + 全量迁移」的临时库上断言 `purchase_contract` / `sales_contract` ERROR=0。`purchase_order` 暂不纳入——v177 在上述重放路径会中止（同 §3.2 的既有问题），其声明自洽性由 L0 的 `test_purchase_order_declaration_is_self_consistent` 覆盖。
- CI/本地：`python -m meta.core.bo_completeness --check`。
- 不在服务启动时执行（避免启动依赖种子表存在；与 `rule_scenarios` 的纯代码校验区分）。

### 4.6 验收

- [ ] 删除 `PC` 类型行后运行 check，输出 `ERROR purchase_contract.types` 并给出补数 SQL 提示。
- [ ] 新增一个未登记种子的 BO 但不写 `BO_SEED_REQUIREMENTS` 时，check 输出 `WARN 未登记完备性要求`（防止漏登记）。
- [ ] 现有 3 个合同/订单对象全部 ERROR=0。

---

## 5. P1-3 doc_flow 池注册表

### 5.1 现状（C）

- `meta/core/doc_flow_schema.py` 已集中声明 `POOL_BILLING / POOL_AP_MATCH / POOL_SALES_CONTRACT / POOL_PURCHASE_CONTRACT`，注释明确「唯一事实源，禁止字面量」。
- 但 `meta/services/computation_service.py` 仍用 `if object_type == 'purchase_contract_line': pool = POOL_PURCHASE_CONTRACT` 式分支；新增第三个合同类型必须再改代码，且漏改不报错。

### 5.2 设计

- `doc_flow_schema.py` 新增（实施后定稿）：

```
ALL_POOLS = frozenset({...})            # 14 个池常量（补充 purchasing/inventory_*/transfer*）

POOLS_BY_SOURCE_BO = {                  # source_bo → 全部消耗池（元组）
    'sales_contract_line': (POOL_SALES_CONTRACT,),
    'purchase_contract_line': (POOL_PURCHASE_CONTRACT,),
    'receipt_line': (POOL_INVENTORY_RECEIPT, POOL_AP_MATCH, POOL_INVENTORY_RETURN_OUT),
    ...
}

def pool_for(source_bo) -> Optional[str]          # 仅单池对象返回，多池/未登记 → None
def validate_pool_registry(rule_rows) -> None     # 池无常量 / 未登记到 source_bo → ValueError
```

- 与初版差异：`POOL_BY_SOURCE_BO` 改为 `POOLS_BY_SOURCE_BO`（值为元组）。实测 `receipt_line` / `shipment_line` / `sales_order_schedule` 等对象同时进多个池，单值映射会失真；`pool_for()` 只服务「按对象取一个池」的派生列（合同行），多池对象返回 None。
- `computation_service` 删除 if/elif，改调 `pool_for()`；**未登记对象维持现有返回语义**（回落 `sales_contract_line` + `POOL_SALES_CONTRACT`），保证零行为变更。
- `validate_pool_registry()` 挂在 L0 测试 + integration（对迁移库真实规则行跑一遍）。启动期自检未接：会在服务启动时引入种子表依赖，暂缓。

### 5.3 验收

- [ ] 既有 doc_flow 相关测试全绿（行为不变）。
- [ ] 在 `doc_flow_rules` 插入一个 `pool='foo'` 的规则行后，`validate_pool_registry()` 报错。

---

## 6. P1-4 测试 schema 派生

### 6.1 现状（C）

各测试文件手搓 `MemDS` + `CREATE TABLE`，与 `generated_schema.sql` 双维护；Wave B 期间还补了 `get_table_columns` 桩。

### 6.2 设计

新增 `meta/tests/shared/schema_subset.py`：

```
def create_tables(conn, tables, *, with_indexes=False):
    """从 generated_schema.sql 解析指定表的 CREATE TABLE 语句并执行。

    只取被请求的表本身；不自动跟随外键（SQLite 测试默认不校验 FK）。
    """

def table_ddl(table_name) -> str   # 供需要断言 DDL 的测试使用
```

- 解析规则：按 `CREATE TABLE {name}` 起始、以 `;` 结束截取；忽略 `IF NOT EXISTS` 差异；不解析 trigger/view。
- 落地顺序：先试点 `meta/tests/test_purchase_contract_invoice.py` 与一个采购订单测试，验证等价后再推广。
- **不改** `meta/tests/shared/db_schema.py`（audit_logs 已有唯一真源，且约束不同）。

### 6.3 验收

- [x] 试点文件的测试数量与断言结果不变（passed 数一致）。
- [x] 试点文件删除手写 DDL 后，`schema_subset` 生成列集合与 `generated_schema.sql` 完全一致。
- [x] 结构演进类测试明确保留自身 DDL（在文件头注释标注）。

### 6.4 实施结果（2026-11-17）

- 新增 `meta/tests/shared/schema_subset.py`（`available_tables()` / `table_ddl()` / `create_tables()`），
  及自身行为测试 `meta/tests/test_schema_subset_helper.py`（5 例）。
- 试点：`test_purchase_contract_invoice.py`（16 例）、`test_purchase_order_fulfillment_service.py`（9 例）
  改为从快照派生表结构，仅保留外部引用表（type_definitions / currencies / tax_* 等）的最小 DDL。
- **试点产出（真实缺陷）**：改用快照后暴露 `purchase_order_lines.fulfillment_status` 的 CHECK
  缺 `closed`，而 `PurchaseOrderFulfillmentService` 对已取消/非交货行写 `closed`（重算会 IntegrityError）。
  已补 YAML 枚举 + `v295__purchase_order_line_fulfillment_closed.py`（12 步重建）并重新生成快照。
  这也说明手写宽表 DDL 会**掩盖**真实约束缺陷 —— 是 P1-4 的主要收益。

---

## 7. P2-5 迁移可回滚性标注

### 7.1 现状（C）

`migration_runner` 已记录 SHA256 checksum 与 `schema_migrations`，支持 `prerequisites()` / `verify()`，但**没有反向路径**。

### 7.2 设计

- 迁移模块可选声明：

```
IRREVERSIBLE = True
ROLLBACK_NOTE = 'DROP TABLE purchase_contract_schedules；数据不可恢复，需从备份还原'
```

- runner 在 `logs/migrations.log` 与 `schema_migrations` 旁路输出（不新增列）标注该迁移不可逆。
- 不实现自动 downgrade（SQLite + 业务数据风险过高）；恢复策略 = 部署前备份。

### 7.3 验收

- [x] 全量迁移执行后，日志能列出所有 `IRREVERSIBLE` 迁移清单。
- [x] 未声明 `IRREVERSIBLE` 的迁移视为可逆（默认值 False，零改动兼容）。

### 7.4 实施结果（2026-11-17）

- `MigrationRunner.get_rollback_declaration(name)`：**文本扫描**模块级 `IRREVERSIBLE` / `ROLLBACK_NOTE`
  （不 import 模块，避免启动时加载 290+ 迁移）。
- `MigrationRunner.list_irreversible_migrations()`：输出 `[(name, note)]`。
- 单条迁移成功时，`logs/migrations.log` 行追加 `| note=IRREVERSIBLE: <ROLLBACK_NOTE>`；
  `run_pending_migrations()` 结束追加一段 `[P2-5] IRREVERSIBLE migration list` 清单。
- 测试 `meta/tests/test_migration_rollback_declaration.py`（4 例）。
- **不标注存量迁移**：已执行迁移的 checksum 已入库，改动文件会触发 runner 的
  `checksum mismatch` 告警；该能力从新迁移起适用。
- 未加 `--status` 标记、未加 `schema_migrations` 列（按设计不新增列，避免迁移链再动）。
- 不实现自动 downgrade；恢复策略仍是部署前备份 / 现有 `rollback()` 函数。

---

## 8. 明确不做（P3 / 战略）

| 项 | 结论 | 理由 | 触发条件 |
|---|---|---|---|
| 窄 DSL 跨对象约束（同记录 + 父级链公式） | 不做 | 8 家中仅 Salesforce 做到，且不能 SOQL/DML；我们的核心约束（余量、池、跨单据状态）超出其表达力 | 出现 ≥5 条「同记录 + 父级 lookup」形态且需要业务顾问自配置的规则 |
| Key User 二阶扩展层（不写代码建对象） | 不做 | SAP Custom BO / Oracle Application Composer / Salesforce Custom Object 均需产品级投入；Workday 明确不做该能力 | 有非研发角色需要独立上线新对象，且年度新增对象 ≥10 个 |
| 自动生成迁移 DDL | 不做 | `sync_schema --fix` 已能补列/补 CHECK；业务迁移需人判断数据语义 | 不适用 |

---

## 9. 实施顺序

| 阶段 | 内容 | 产出 | 依赖 | 状态 |
|---|---|---|---|---|
| 1 | P0-1 测试 A + B | 2 个测试文件；必要时抽 `load_meta_objects()` | 无 | ✅ ed01cd46 |
| 2 | P0-2 `bo_completeness.py` + 声明表 + L0 测试 | 1 个模块 + 1 个测试 | 阶段 1（复用装载入口） | ✅ 235f71bb |
| 3 | P1-3 池注册表 + P1-4 两个试点文件 | `doc_flow_schema` 扩展 + `schema_subset.py` | 阶段 2 | ✅ 5098ebfe / 09dc3763 / 11ece775 |
| 4 | P2-5 标注 + 全量迁移清单 | 迁移模块常量 + 文档 | 无（可并行） | ✅ 33e1d65f |

每个阶段独立提交；阶段 1、2 不改业务行为，可先合并。

---

## 10. 总验收清单

- [ ] 故意给 YAML 枚举加值但不改迁移 → 测试 B 失败，报出表名与值。
- [ ] 故意删一条类型种子 → `bo_completeness --check` 退出码 1，定位到 BO 与表。
- [ ] 新增一个 `object_type` 分支的替代路径：池映射漏登记时启动/测试报错。
- [ ] 试点测试文件改用派生 DDL 后结果不变。
- [ ] 全量回归：`python d:\filework\test.py --root d:\filework\w12w14-worktree --all`，再 `--failed` 确认。
- [ ] `sync_schema --check --against snapshot` 漂移 0。

---

## 11. 风险与回滚

| 风险 | 影响 | 缓解 |
|---|---|---|
| 测试 B 全量迁移过慢 | CI 时长增加 | 标记 L2；本地默认跳过，CI 必跑 |
| 完备性声明表与真实种子漂移 | 误报/漏报 | 每条检查输出对应 SQL；豁免需 owner + 到期 |
| 池注册表改写触及既有分支 | 余量计算回归 | 先补「行为快照测试」再改；未登记对象保持原语义 |
| 派生 DDL 与真实库不一致 | 测试假绿 | 试点仅用 2 文件；与 `generated_schema.sql` 同源，漂移会被 P0-1 测试先捕获 |

回滚：全部改动为新增文件 + 少量纯搬移；按阶段 revert 即可，无数据迁移。

---

## 12. 附录：对标依据（摘要）

| 结论 | 依据 |
|---|---|
| 种子手写是常态，差异在「同包发布 + 可回滚」 | SAP CTS/gCTS；Oracle FSM 配置包；D365 数据包；Salesforce Metadata API |
| 跨对象约束仍是代码，声明式只覆盖窄范围 | SAP BDEF validation；Oracle Groovy 触发器；D365 CoC；Salesforce Validation Rule（同记录 + ≤10 层 lookup，无 SOQL/DML） |
| 注册缺失靠部署期发现，而非运行期 | SAP ATC；D365 CoC 编译期 + Best Practice；ServiceNow Update Set 预览 |
| 枚举单一真源是头部共识 | Salesforce/ServiceNow/Workday 无 DDL；Oracle 值集为数据行；D365 部署自动 DB sync；Odoo `selection_add` 强制 ondelete |
| 结构可生成、数据需手写 | Salesforce scratch org；ServiceNow SDK；SAP CDS test double；D365 数据实体暂存表；Odoo demo XML 是数据侧唯一例外 |
