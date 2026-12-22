# 关系声明可校验契约（Relation Declaration Contract）独立细化规格

> **状态**：已完成（P0/P1/P2 已实施 2026-12-23；`ssot_lint --json` 10 checks（含 `artifact_drift`）/ 2 packs 全绿）
> **日期**：2026-12-22
> **父规格**：[spec-masterdata-domain-ssot-2026-12-22.md](./spec-masterdata-domain-ssot-2026-12-22.md) §2.6（MD-REL-01~09）
> **相关规格**：[spec-masterdata-identity-role-ssot-2026-12-22.md](./spec-masterdata-identity-role-ssot-2026-12-22.md)、[spec-org-domain-unification-2026-12-18.md](./spec-org-domain-unification-2026-12-18.md)
> **定位**：把“关系声明必须成为可校验契约”从原则细化为可实施、可验收的独立规格；不替代父规格的领域治理规则，只定义关系声明自身的契约。

---

## 0. 实现契约摘要

```text
目标：schema YAML relations[] 不再只是说明性元数据，而是可静态校验、可门禁、可运行时兑现的契约。
真源：meta/schemas/*.yaml 的 relations[] + fields[].relation_exempt_reason（治理 companion keys：`relation_exempt_owner` / `relation_exempt_expiry`）；单一校验实现放 meta/core/relation_contract.py。
分层：
  1) 声明面（local）：条目键白名单、必填、枚举、YAML 原始类型（防 1:1 -> 61）、约束结构；
  2) 引用面（graph）：target 存在、source/target 字段存在、方向/基数一致、重复 source_field 判定、模板排除；
  3) 覆盖面（coverage）：*_id 排除主键/视图/虚拟/派生字段后，必须有引用关系或非空豁免理由；
  4) 执行面（enforcement）：database 必须生成 FK；application 必须有运行时守卫；role/target_constraint 必须被守卫执行；merge_policy 必须可被合并注册表消费。
规则编号：REL-C-01 ~ REL-C-14（见 §4），统一错误码与 issue JSON（见 §6）。
架构：
  - declaration_schema 调 local 校验；ssot_lint 增跨域检查 relation_contract（--fast 与全量都跑）；
  - metadata_model_lint L-M8 与 masterdata_relation_lint 结构规则委托共享校验器，保留旧 CLI/规则 ID 兼容层；删除硬编码豁免表；
  - schema_generator 只对显式 source_field + enforcement: database + 可落库目标生成 FK，移除 {target}_id 静默回退；
  - guard_registry / 写入链路按声明自动绑定 application 关系守卫，role_constraint 与 target_constraint 共用同一约束执行器；
  - party_merge_registry 继续从 relations 派生，--check / pre-commit / agent_done 拦截漂移。
分期：
  - P0 契约内核 + 基线报告 + 单测/故障注入（不改运行时、不触 DDL）；
  - P1 声明面修复清零（畸形 cardinality、失效 target、缺失字段、导航关系 virtual 分类、豁免迁移），保持 snapshot 零漂移；
  - P2 fail-closed 门禁 + 运行时守卫 + 生成器一致性，旧入口全部委托，声明零错误才放行。
当前基线（2026-12-22 扫描）：632 schema、1143 条 relation（2 条在 _ 模板中）；3 条未引号 1:1 被解析为 int 61；
  6 条有效 relation 指向不存在 target；9 条有效 relation 的 source/target 字段不存在；16 条有效导航关系缺 source_field；
  target_constraint / relation_exempt_reason 生产使用为 0；28 条 application 关系仅 14 处显式 relation_target_exists 绑定。
验收：注入任一违反项均以对应 REL-C 错误码失败且退出码非 0；全量 schema 0 error；
  现有测试入口、ssot_lint/declaration_gate/metadata_model_lint/masterdata_relation_lint/party_merge_registry --check/sync_schema 全绿。
非目标：不新增业务表、不顺手补未评审的 DB FK、不重命名/物理删除字段、不重写业务 CRUD、不改变权限解析语义。
```

---

## 1. 背景与问题

父规格 MD-REL-01~09 已指出关系声明需要校验，但目前实现仍是“局部、分域、可绕过”的：

1. **语法未 fail-closed**：`meta/core/declaration_schema.py` 只做键白名单/结构形状检查，不校验 `cardinality` 的 YAML 类型与枚举；`yaml_loader` 缺 `cardinality` 时默认 `1:N`，非法值原样透传。
2. **YAML 类型陷阱**：PyYAML 按 YAML 1.1 解析，未加引号的 `1:1` 会变成整数 `61`。`schema_generator._generate_foreign_key` 只识别字符串 `N:1`/`1:1`，于是这类声明既不报错、也不生成 FK，契约静默失效。
3. **覆盖范围割裂**：`metadata_model_lint` L-M8 只检查组织域且使用硬编码豁免；`masterdata_relation_lint` 的 `IDR-REL-01..08` 主要覆盖身份域；全库 1141 条有效关系没有统一契约检查。
4. **声明与执行脱节**：
   - `schema_generator` 在缺 `source_field` 时静默回退 `{target_object}_id`，可能生成与声明不符的 FK；
   - `guard_registry.relation_target_exists` 只执行 `role_constraint`，未执行 `target_constraint`；
   - 28 条 `enforcement: application` 关系仅 14 处显式守卫绑定，无法证明每条声明都被运行时兑现；
   - `target_constraint` 在 schema 模型中被允许，但生产声明数为 0、运行时也未兑现。
5. **豁免不可审计**：字段缺少关系时没有统一的“显式理由”来源；L-M8 的例外是代码内常量，无法随 schema review 审计。

结论：关系声明要成为契约，必须同时满足“写得出（声明结构可校验）、指得准（图引用可校验）、覆盖全（字段不漏）、跑得通（生成器/守卫兑现）”。

---

## 2. 范围与非目标

### 2.1 范围内

- `meta/schemas/*.yaml`（排除 `_` 前缀模板）中所有 `relations[]` 条目及其相关键。
- 字段级 `relation_exempt_reason` 的解析、消费与门禁。
- 关系契约的共享校验内核、规则目录、统一 issue/JSON 输出。
- 与 `ssot_lint`、`declaration_schema`、`declaration_gate`、`metadata_model_lint`、`masterdata_relation_lint`、`schema_generator`、`guard_registry`、`party_merge_registry`、pre-commit、`agent_done` 的接线。
- 对应故障注入/回归测试与基线迁移。

### 2.2 非目标

- 不新增业务表、不调整业务字段语义、不重命名/物理删除列。
- 不在本规格内顺手补未经评审的 DB 外键 DDL；如修复后发现确需新增 FK，另行走 DDL 评审与迁移。
- 不重写业务 CRUD 服务；不新增前端展示能力；不改变权限解析、org_scope、merge 业务规则。
- 不重定义身份域专用规则（`IDR-REL-06/07/08` 等继续保留在身份域 pack）。
- 不把 `_attribute_value_template` 等模板文件纳入运行对象图。

---

## 3. 术语与唯一真源

| 术语 | 定义 |
|---|---|
| 关系声明 | schema YAML `relations[]` 中一条以 `id` 标识的条目 |
| 契约条目 | 通过本规格全部适用规则的关系声明 |
| 源对象 / 目标对象 | 声明所在 schema 对象 / `target` 指向的对象 |
| 源字段 / 目标字段 | `source_field`（外键所在列或反向导航键）/ `target_field`（默认 `id`） |
| 引用字段 | 非视图对象上需要关系解释的持久化字段（见 REL-C-10） |
| 执行方式 | `enforcement`：`database`（DB FK）、`application`（运行时守卫）、`virtual`（纯导航，无持久化执行） |
| 豁免理由 | 字段级 `relation_exempt_reason`，用于说明该引用字段为何不建 relation |
| 有效关系 | 排除 `_*.yaml` 模板与 `enforcement: virtual` 后的关系声明 |

真源顺序与优先级：

1. **声明真源**：`meta/schemas/*.yaml` 的 `relations[]` 与字段 `relation_exempt_reason`。
2. **规范真源**：本规格 §4 的 `REL-C-*` 规则目录（规范文本，冲突时以此为准）；`meta/core/relation_contract.py` 只承载与其一致的可执行常量表（键/枚举/错误码/规则目录）与纯函数校验器，是唯一实现，不得自行演化规则；父规格 §2.6/§3.1 只保留需求索引，不再复述规则细则。
3. **派生消费者**：`schema_generator`（DDL FK）、`guard_registry`（运行时校验）、`party_merge_registry`（合并引用注册表）、各 lint CLI；派生生成物可重建、不作判定源。
4. 禁止任何 Python 常量白名单、生成物手工补丁、或在单测夹具之外的解释性豁免。

### 3.1 边界与术语消歧（单一事实约束）

- **与关联聚合的边界**：[spec-bo-relation-metamodel-single-fact-2026-11-12.md](./spec-bo-relation-metamodel-single-fact-2026-11-12.md) 定义 BO 级“关联聚合”（`relationship.yaml` / `relationships` 表 / `$associations` / `semantics.kind`）；本规格只约束对象模型 `meta/schemas/*.yaml` 的持久化引用声明 `relations[]`，不新增表、不新增端点、不修改关联聚合运行时行为。
- **三层各管一段（R28 同能力只挂一层）**：`type` 表达声明性语义（`reference` / `parent_child` / `composition`）；`enforcement` 表达执行方式（`database` / `application` / `virtual`）；关联聚合 `relationship.semantics.kind` 表达 BO 导航语义。三者不得互相替代或重复推导同一判定。
- **豁免载体边界**：`relation_exempt_reason`（+ owner/expiry）仅用于字段级引用覆盖豁免；`meta/schemas/org_scope_exemptions.yaml` 是统一豁免 registry，承载 `exemptions[]`（ORG_SCOPE 声明规则豁免）与 `metadata_exemptions[]`（L-M4/L-M5 等对象级元数据规则豁免，带 rule/object/field/reason/owner/expiry）；`merge_exempt_reason` 仅用于 party 合并策略。三者互不替代、禁止同一事实双写；引用豁免不再另建集中清单。
- **稳定标识**：对象内关系 `id` 唯一；跨对象引用（守卫、报告、测试）统一使用全限定键 `<object_id>.<relation_id>`。
- **枚举单点**：`cardinality` / `enforcement` / `merge_policy` / 约束键的合法值只在 `meta/core/relation_contract.py` 定义；`MetaRelation`、`declaration_schema`、`yaml_loader`、`schema_generator` 必须引用同一常量/归一函数，禁止各写一份字面量。

---

## 4. 契约规则目录（REL-C-01 ~ REL-C-14）

### 4.1 规则总表

| 编号 | 规则 | 级别 | 校验时机 | 失败错误码 |
|---|---|---|---|---|
| REL-C-01 | 条目结构、必填键、未知键拒绝 | ERROR | load / local | `REL_C_SHAPE` |
| REL-C-02 | 枚举合法且 YAML 原始类型正确（cardinality/type/enforcement/merge_policy） | ERROR | load / local | `REL_C_ENUM` |
| REL-C-03 | target 对象与 source/target 字段存在；模板与失效目标禁止 | ERROR | graph | `REL_C_REF` |
| REL-C-04 | `role_constraint` / `target_constraint` 结构合法且与目标字段兼容 | ERROR | local + graph | `REL_C_CONSTRAINT` |
| REL-C-05 | 执行方式与目标可执行性匹配（database/application/virtual） | ERROR | graph | `REL_C_ENFORCEMENT` |
| REL-C-06 | id 唯一；重复 source_field 仅允许反向导航或互斥多态约束 | ERROR | graph | `REL_C_DUPLICATE` |
| REL-C-07 | 方向、基数、类型语义一致；双向声明互为镜像 | ERROR | graph | `REL_C_DIRECTION` |
| REL-C-08 | 约束有运行绑定；application 关系有有效守卫；无装饰性声明 | ERROR | graph + runtime | `REL_C_GUARD` |
| REL-C-09 | party 目标关系具备合法 merge_policy 或 merge_exempt_reason；注册表同步 | ERROR | graph + artifact | `REL_C_MERGE` |
| REL-C-10 | 引用字段必须被关系覆盖或有显式豁免理由 | ERROR | graph | `REL_C_COVERAGE` |
| REL-C-11 | 豁免三键齐全（reason/owner/expiry 且 expiry 未过期）、类型正确、与关系不冲突；禁止算法/通配豁免 | ERROR | local + graph | `REL_C_EXEMPT` |
| REL-C-12 | database 关系必须被生成器落为 FK；与 snapshot/schema 无漂移 | ERROR | artifact | `REL_C_DDL_PARITY` |
| REL-C-13 | 运行时实际执行声明约束（存在性 + role/target_constraint） | ERROR | graph + runtime | `REL_C_RUNTIME` |
| REL-C-14 | 门禁/报告统一：单一实现、统一输出、旧入口委托且兼容 | ERROR | CLI / gates | `REL_C_REPORT` |

> 严重级别统一为 `ERROR` 才能满足“契约”；迁移期如需 WARN，仅允许 P0 报告模式，P2 起必须全部 ERROR 放行。

### 4.2 各条细则

#### REL-C-01 条目结构与未知键

- `relations` 必须是 list；每个条目必须是 mapping。
- 必填：`id`（非空，匹配 `^[a-z][a-z0-9_]*$`，对象内唯一）、`type`、`target`（非空字符串）、`cardinality`。
- 未知键拒绝：允许键集合固定为下表（新增键必须先改本规格 + `declaration_schema.KNOWN_KEYS` + 消费者测试）。

| 键 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | string | 是 | 对象内唯一；跨对象引用统一写作 `<object_id>.<relation_id>` |
| `name` | string | 否 | 展示名 |
| `type` | string enum | 是 | 关系语义类型（见 REL-C-02） |
| `target` | string | 是 | 目标对象 ID；新声明必须使用 `target` |
| `target_object` | string | 否 | 旧别名，仅兼容旧声明；与 `target` 同时出现且不一致直接报错 |
| `source_field` | string | 条件 | 持久化关系必填；`virtual` 禁止填写（见 REL-C-05） |
| `target_field` | string | 否 | 默认 `id`；必须是目标对象字段 |
| `cardinality` | string enum | 是 | 必须带引号的字符串枚举（见 REL-C-02） |
| `description` / `semantics` / `note` | string / mapping | 否 | 语义说明；`virtual` 必填 `description` |
| `cascade_delete` / `ownership` | bool | 否 | 删除/归属语义；类型不合法报错 |
| `on_delete` / `on_delete_message` | string | 否 | 删除行为说明 |
| `enforcement` | string enum | 否 | 缺省兼容规则见 REL-C-05 |
| `role_constraint` | mapping | 否 | 目标角色/类型约束（见 REL-C-04） |
| `target_constraint` | mapping | 否 | 目标范围字段约束（见 REL-C-04） |
| `merge_policy` | string enum | 条件 | party 类目标必须声明（见 REL-C-09） |
| `merge_exempt_reason` | string | 条件 | 与 `merge_policy` 二选一（见 REL-C-09） |
| `display_format` / `ui_hints` | string / mapping | 否 | 展示辅助，不参与执行 |

- `target` 与 `target_object` 归一化到 `MetaRelation.target_object`；新 schema 禁止新增 `target_object` 用法（lint 提示 deprecated 不算错误，但不能双写不一致）。

#### REL-C-02 枚举与 YAML 原始类型

- `cardinality` 必须是 `str` 且属于 canonical 枚举 `{"1:1","1:N","N:1","N:M"}`（与 `MetaRelation` 一致）；`N:N` 仅为历史别名，装载层归一为 `N:M` 并在报告中标记 deprecated，禁止新声明使用。出现 `int`（尤其 `61`）、`float`、`bool`、`None` 或枚举外字符串一律 `REL-C_ENUM`，错误消息必须提示“请给 cardinality 加引号”。
- `type` 必须是 `models_enums.RelationType` 合法值；当前生产仅用 `reference` / `parent_child` / `composition`，`many_to_many` 如无中间对象承载键不得使用。
- `enforcement` 仅允许 `database` / `application` / `virtual`，缺省归一化规则见 REL-C-05。
- `merge_policy` 仅允许 `party_merge_registry.KNOWN_POLICIES` 中的值（`redirect` / `account_relation` / `relation_dedupe` / `person_extension` / `role_via_subject` / `preserve_history` / `exempt`）。
- `on_delete` 若声明，规范值为 `set_null` / `restrict` / `cascade`（大小写不敏感；`CASCADE`/`RESTRICT` 等旧写法在装载层归一为小写并在报告中标记 deprecated）；`cascade_delete` 仅作旧声明兼容，新声明统一使用 `on_delete`；两者同时声明且语义冲突（如 `cascade_delete: true` 与 `on_delete: restrict`）报 `REL_C_ENUM`。
- 本地校验同时覆盖原始 YAML 文本/原始装载类型，不能只校验“归一化后的默认值”，否则 `1:1 -> 61` 会被静默修复掩盖。

#### REL-C-03 目标与字段存在性

- 目标对象必须存在于有效 schema 集合中；`_` 前缀模板不是合法目标，模板内关系不参与图校验。
- `target_field` 默认 `id`，必须存在于目标对象字段集合（字段原名为字段 `id`，不是数据库列名）。
- `source_field` 非空时必须存在于源对象字段集合；禁止只存在于生成 SQL 而不存在于 schema 的“幽灵列”。
- `target_object` 与 `target` 同时存在且不一致 → `REL_C_REF`。
- 失效 target 不允许以“暂时写错、以后补对象”为由豁免；必须修正目标、删除失效声明或改为显式 `enforcement: virtual`（仅当确为纯导航且无字段）。

#### REL-C-04 约束结构

`role_constraint` 与 `target_constraint` 使用同一形状：

```yaml
role_constraint:
  field: party_type          # 必须是目标对象字段
  values: [organization, person]   # 与 value 二选一；非空列表
target_constraint:
  field: scope_status
  value: active              # 与 values 二选一
```

- 必须是 mapping，且只允许 `field` / `value` / `values` 三键。
- `field` 必填且为目标对象字段。
- `value` 与 `values` 必须且只能出现一个；`values` 必须是非空列表；禁止 null/空字符串/空列表。
- 约束值类型必须与目标字段类型兼容（如目标字段为数值型则不接受字符串枚举值；枚举字段若可解析则校验值属于枚举）。
- 多个约束同时存在时按 AND 组合执行；`role_constraint` 与 `target_constraint` 可共存但不得互相矛盾（必然无交集的值域组合需报错）。
- 约束只能显式声明，禁止“由代码推断”。

#### REL-C-05 执行方式与可执行性

| enforcement | 来源/缺省 | `source_field` | 运行时/DDL 要求 |
|---|---|---|---|
| `database` | 显式；兼容期缺省且 `source_field` 存在时归一为 database | 必填 | 目标必须是实表（非视图）、`target_field` 为 `id`、`cardinality` 为 `N:1`/`1:1`；必须生成 FK（REL-C-12） |
| `application` | 显式；或缺省但声明了 role/target_constraint | 必填 | 不生成 DDL FK；必须存在有效运行时守卫（REL-C-08/13） |
| `virtual` | 显式（新增）；模板或纯导航关系 | 禁止填写 | 不生成 DDL FK、不注册运行时守卫；必须写明 `description` |

- 视图目标（`object_type=VIEW`/`VIRTUAL`）禁止 `enforcement: database`。
- 非主键目标（`target_field` 非 `id`）禁止 `enforcement: database`，只允许 `application`，且目标字段必须具备唯一性声明/唯一索引，否则报 `REL-C_ENFORCEMENT`（对标 Salesforce `referenceTargetField` 要求 `externalId + unique`）。
- 缺失 `source_field` 且非 `virtual` 一律报错；迁移期不得再依赖 `schema_generator` 的 `{target_object}_id` 猜测。
- 缺省归一化只服务于 P0/P1 兼容，P2 生效前必须把每条关系的执行方式显式化或由规则确定性归一（可审计），禁止隐式默认改变行为。

#### REL-C-06 id 唯一与 source_field 冲突

- 同对象内 `id` 不得重复。
- 同一 `(object, source_field)` 允许多条关系仅限两类：
  1. **反向导航**：所有条目 `cardinality: 1:N` 且 `source_field` 为源对象主键/唯一键（当前生产重复仅出现在 `id`），`target_field` 是目标对象上的字段；不得被计入字段覆盖的“外键覆盖”。
  2. **多态外键**：条目 `cardinality` 为 `N:1`/`1:1`，各条目的 `target_object` 不同，且每条都声明 `role_constraint` 或 `target_constraint`，约束值域两两不相交。
- 其余重复（尤其同一 source_field 多条无约束 N:1）报 `REL_C_DUPLICATE`。

#### REL-C-07 方向、基数与双向一致

- `N:1` / `1:1`：源对象持有外键列 `source_field` → 目标对象 `target_field`；只有此类关系参与 FK 生成与字段覆盖。
- `1:N`：导航方向为“源 1 → 目标 N”，目标对象持有 `target_field` 指向源键 `source_field`；若 `source_field` 非主键/唯一键，报 `REL_C_DIRECTION`。
- `composition` 的 `1:N` 表示父子归属，`cascade_delete` / `ownership` 仅作语义声明，不覆盖 DB 级联要求。
- 同一对关系若目标对象也声明了反向关系（以 `(source_object, source_field, target_object, target_field)` 定位），双向必须镜像：
  - 基数互为 `N:1` ↔ `1:N`、`1:1` ↔ `1:1`；
  - 反向条目的 `source_field` 等于正向 `target_field` 对应的目标对象键、`target_field` 等于正向 `source_field`；
  - 不一致报 `REL_C_DIRECTION`。
- 单向关系允许省略反向导航，不强制补反向声明。

#### REL-C-08 约束运行绑定

- 每条 `enforcement: application` 关系必须在写入链路有可证明的守卫绑定：
  - 优先由契约框架按 schema `relations[]` 自动生成/注册隐式守卫（唯一入口，避免每张 schema 手写重复）；
  - 显式 `guards: [{name: relation_target_exists, params: {relation_id: ...}}]` 仍兼容，但与自动绑定去重，不重复执行。
- 任何携带 `role_constraint` / `target_constraint` 的关系（即使 `enforcement: database`）都必须有运行时约束检查；DB FK 只能证明存在性，不能证明目标角色/范围。
- 静态检查必须能确认“声明的约束已绑定到可执行守卫”；找不到绑定即 `REL_C_GUARD`，不允许“先声明约束、运行时忽略”。
- 重复/失效的 `relation_id` 引用（守卫指向不存在的关系或 `virtual` 关系）报 `REL_C_GUARD`。

#### REL-C-09 party 合并策略

- 目标属于 `PARTY_TARGETS`（`party` / `party_relation` / `person_profile`）且 `source_field` 非空的有效关系：
  - 必须声明 `merge_policy`（合法枚举）或 `merge_exempt_reason`（非空字符串），二选一；
  - `merge_policy: exempt` 必须同时提供 `merge_exempt_reason`；
  - 两者都声明且 `policy != exempt` 报 `REL_C_MERGE`（避免语义歧义）。
- 唯一数据源仍是 schema YAML；`meta/generated/party_merge_registry.json` 必须由 `python -m meta.tools.party_merge_registry --generate` 生成，`--check` / pre-commit / `agent_done` 拦截漂移；禁止手改生成物。

#### REL-C-10 引用字段覆盖

对每个有效主数据对象（非 `_` 模板、`object_type` 非 VIEW/VIRTUAL、声明 `master_data_profile`，与父规格 MD-REL-05 范围一致；字段集合按 `aspects` 合并后的真实字段计算）的每个字段：

- 候选引用字段定义：
  - 持久化字段（有物理列/`source` 非派生）且字段名匹配 `(^|_)id$`；
  - 排除主键 `id`、系统字段 `tenant_id`、全局审计/租户字段（以 `SYSTEM_REFERENCE_FIELDS` 显式列出并测试锁定）；
  - 排除视图/虚拟对象与派生字段（`projection_source` / `computed` / `source: virtual` 等；具体属性以 `MetaField` 真源为准）。
- 覆盖判定（任一满足）：
  1. 存在 `N:1` 或 `1:1` 关系且 `source_field == field.id`（反向 `1:N` 的 `source_field: id` 不算覆盖该字段）；
  2. 字段声明合法豁免三键 `relation_exempt_reason` + `relation_exempt_owner` + `relation_exempt_expiry`（reason 可读且 expiry 未过期），且未同时被关系覆盖（同时存在时报 `REL_C_EXEMPT` 要求二选一）。
- 覆盖检查必须输出完整清单：`covered_fields`、`exempted_fields`（含理由）、`uncovered_fields`；`uncovered_fields` 非空即 `REL_C_COVERAGE`。
- 禁止用命名通配（`*_id` 全排除）、算法推断或硬编码对象名单替代豁免；基线中的历史 L-M8 硬编码豁免必须迁移为字段级 `relation_exempt_reason` 或补齐关系。

#### REL-C-11 豁免约束

- `relation_exempt_reason` 仅允许出现在字段级；必须是非空字符串（去首尾空白后 ≥ 8 个字符，或至少为可读理由而非 `-`/`n/a`）。
- 字段级豁免必须同时声明 `relation_exempt_owner`（非空责任域）与 `relation_exempt_expiry`（YYYY-MM-DD 且未过期）；缺任一项或已过期报 `REL-C-11`（`REL_C_EXEMPT`），且覆盖分析不视为已豁免。
- 同一字段同时存在关系与豁免理由 → `REL_C_EXEMPT`。
- 豁免只免除“必须有关系”的覆盖要求，不免除字段存在性、目标存在性等其它规则；豁免字段若存在关系声明，该关系仍须通过全部规则。
- 豁免记录必须随报告导出（含 owner/expiry），供 review 审计；`ssot_lint` 对台账缺 owner/expiry fail-closed；新增豁免应在 PR/spec 说明理由。

#### REL-C-12 生成器与 DDL 一致性

- `schema_generator._generate_foreign_key` 唯一判定输入：显式 `source_field`、`enforcement == database`、`cardinality in {N:1, 1:1}`、`target_field in {None, "", "id"}`、目标为实表；不得再回退猜测 `{target_object}_id`。
- 对每条本应生成 FK 的关系，生成的 CREATE TABLE SQL 必须包含对应 `FOREIGN KEY (source_field) REFERENCES target_table(id)`；缺失或多余即 `REL_C_DDL_PARITY`。
- 非 database 关系（application/virtual）不得生成 DDL FK；视图/虚拟目标不得生成 FK。
- 任何因修复声明而产生的 DDL 变化必须先经 `sync_schema --check --against snapshot --source sqlite` 暴露并评审；本规格不授权静默新增 FK，需要新 FK 的另行建迁移/评审。
- 运行 `python -m meta.tools.sync_schema --check --against snapshot --source sqlite` 及 schema 生成器单测，保证声明与生成物一致。

#### REL-C-13 运行时兑现

- `enforcement: database`：由 DB FK 保证存在性；若同时声明 `role_constraint`/`target_constraint`，守卫仍须按同一约束执行器检查目标行满足约束。
- `enforcement: application`：写入/修改引用字段前执行存在性 + 全部约束检查；目标不存在或不满足约束必须拒绝写入（返回既有 `GET_RELATION_MISSING` / `GET_RELATION_TARGET_MISSING` 等错误码兼容层）。
- `role_constraint` 与 `target_constraint` 共用同一求值器（`field`/`value`/`values`，AND 组合，参数化 SQL），不再分别实现两套逻辑。
- 守卫在目标表缺失时的 fail-open 仅允许用于旧库/精简夹具，必须受环境/审计保护并记录，不得静默吞掉生产错误；相关行为需有测试固定。
- 运行时校验必须可定位到 `relation_id`/`source_field`，错误消息不暴露忽略约束的路径。

#### REL-C-14 门禁与报告统一

- 单一实现：`meta/core/relation_contract.py` 提供规则目录、local 校验、全局图校验、覆盖统计与 issue 结构；其它模块只调用，不复制规则。
- 接入点与兼容：
  - `declaration_schema.validate_declaration`：调用 local 校验（含 `relation_exempt_reason` 字段键注册与消费者）；解析失败 fail-closed。
  - `ssot_lint --json`：新增跨域检查 `relation_contract`，`--fast` 与全量都执行；结果含 `errors/warnings/relations/covered_fields/exempted_fields` 等摘要；既有 `packs=2` 保持，测试同步更新。
  - `declaration_gate --json`、pre-commit `ssot-lint`（已覆盖全部 schema，含本次变更文件）、`agent_done`：发现任一 `REL_C_*` ERROR 即非 0 退出/阻止完成。
  - `metadata_model_lint` L-M8：语义切换为调用共享覆盖检查并移除硬编码豁免常量，保留原 JSON 字段兼容层。
  - `masterdata_relation_lint`：结构/图规则委托共享校验器；保留 `IDR-REL-06/07/08` 等身份域专用规则及现有 CLI JSON 字段，不重复实现结构校验。
  - `schema_generator` / `guard_registry` / `party_merge_registry`：按 §4.2 REL-C-08/12/13 消费共享契约索引。
- 输出格式（`--json` 与 issue 模型）：

```json
{
  "code": "REL-C-10",
  "error_code": "REL_C_COVERAGE",
  "severity": "error",
  "object": "example_object",
  "relation": null,
  "field": "customer_id",
  "target": null,
  "message": "引用字段 customer_id 既无关系声明也无 relation_exempt_reason",
  "hint": "声明关系或填写字段 relation_exempt_reason"
}
```

- 退出码：0 表示零 ERROR；任何 ERROR 非 0；WARN 仅 P0 报告期允许且必须汇总显示。
- 报告必须可复现：同一 schema 集合输出稳定排序（object → relation.id → field）。

---

## 5. 目标架构与接线

```text
meta/schemas/*.yaml
  │  (yaml_loader 归一化，保留原始类型供 REL-C-02 检查)
  ▼
meta/core/relation_contract.py  ──────────────┐
  ├─ validate_relation_local(schema)           │
  ├─ validate_relation_graph(all_schemas)       │
  ├─ build_relation_index(all_schemas)          │
  └─ analyze_reference_coverage(all_schemas)    │
  │                                             │
  ├──▶ declaration_schema.validate_declaration  │ (local, fail-closed)
  ├──▶ ssot_lint（跨域检查 relation_contract）   │ (graph + 摘要, fast/full)
  ├──▶ declaration_gate / pre-commit / agent_done│ (ERROR 阻断)
  ├──▶ metadata_model_lint L-M8（委托覆盖检查）  │
  ├──▶ masterdata_relation_lint（委托结构+图）    │
  ├──▶ schema_generator（FK 判定 + parity）      │
  ├──▶ guard_registry / 写入链路（自动绑定+约束）  │
  └──▶ party_merge_registry（派生 + --check）    │
```

关键设计约束：

- `ssot_lint` 不新增领域 pack（`packs=2` 保持组织/身份分域），关系契约作为**跨域检查项**执行，避免把跨域规则塞进某个 domain pack。
- 本地校验与图校验必须共享键/枚举常量和 issue 构造函数，避免两处各写一份。
- `declaration_schema` 需登记字段键 `relation_exempt_reason` / `relation_exempt_owner` / `relation_exempt_expiry`（含 `MetaField` 与 `declaration_consumers` / 字段校验），防止被当未知元数据丢弃。
- `MetaRelation` / `declaration_schema` / `yaml_loader` 同步登记 `enforcement: virtual`、canonical cardinality（`N:N→N:M` 别名归一）与 `on_delete` 规范值，统一引用 `relation_contract.py` 常量，禁止各处字面量分叉。
- 派生生成物（`party_merge_registry.json` 等）按父规格 §8 `MD-META-03/04` 登记 `meta/config/artifact_registry.yaml` 并经统一 `artifact_drift` 校验；关系契约检查接入后 `ssot_lint` 预期 `checks=10, packs=2`（含 `artifact_drift`）。
- 旧入口兼容优先级：保留既有 CLI 名称、现有 JSON 字段与错误码，再通过委托切换实现；不保留两份规则逻辑。

---

## 6. 当前基线（2026-12-22，实施 P0 前）

扫描范围：`meta/schemas/*.yaml`（632 个文件），`yaml.safe_load` 解析结果：

| 项目 | 结果 | 备注 |
|---|---|---|
| relation 声明总数 | 1143 | 其中 2 条位于 `_attribute_value_template.yaml`，按模板排除后 1141 |
| 非法/缺失 cardinality | 5 | 3 条 `1:1` 未加引号被解析为 int 61（`dangerous_goods`、`fulfillment_pickup`、`rebate_settlement`）；2 条模板关系缺失 |
| schema `type` 缺失 | 仅 2 条模板 | 有效关系均声明了类型 |
| 失效 target | 6 条有效关系（+1 模板） | `dangerous_goods -> items`、`inventory_transaction -> inventory_transaction_type`、`rebate_settlement_line -> items`、`supplier_form_template -> category`、`supplier_qualification -> category`、`supplier_qualification -> site` |
| source/target 字段不存在 | 9 条有效关系（+2 模板） | `fulfillment_order`/`purchase_order`/`receipt`/`requisition`/`service_request`/`shipment`/`transfer_order`/`work_order` 的 `document_type_id`，以及 `org_hierarchy_def.created_by` |
| 缺 `source_field` | 16 条有效关系（+2 模板） | 均为 meta 模型导航类关系（`business_object`、`domain`、`enum_type`、`enum_value`、`product`、`relationship`、`service_module`、`sub_domain`），需分类为 `virtual` 或补显式字段 |
| 重复 `source_field` | 3 组，均为 `source_field: id` 的反向 `1:N` | `handling_unit`（2 条）、`rebate_contract`（3 条）、`serial_number`（2 条），按 REL-C-06 合法反向导航处理 |
| `target_constraint` 声明 | 0 | 能力未使用/未兑现，P2 起守卫必须执行 |
| `relation_exempt_reason` 声明 | 0 | 字段级豁免机制尚未落地 |
| `enforcement: application` | 28 条，显式 `relation_target_exists` 守卫绑定 14 处 | 需统一为声明驱动自动绑定或补齐显式绑定 |

> 基线表是修复起点，不是永久白名单；P1 必须将其清零并复跑本规格全部规则，P2 后不得回退。

---

## 7. 分阶段实施

### P0：契约内核与基线（不改运行时、不触 DDL）—— 2026-12-23 已实施

- [x] 新增 `meta/core/relation_contract.py`：键/枚举常量、`validate_relation_local`、`validate_relation_graph`、`build_relation_index`、`analyze_reference_coverage`、规则目录与 issue 构造；单测 `meta/tests/declaration/test_relation_contract.py` 13 passed。
- [x] 同步枚举载体：`MetaRelation` / `declaration_schema` / `yaml_loader` 登记 `enforcement: virtual`、`on_delete` 规范值与 `N:N→N:M` 别名归一；仅扩展可接受值/归一，不改变默认运行时行为。
- [x] 完成 `relation_exempt_reason` 的 schema 元数据键登记（`MetaField` / `declaration_consumers` / `metadata_model_lint.FIELD_MODEL_KEYS`）。
- [x] 建立规则单测与故障注入夹具（`test_relation_contract.py` 13 passed + `test_relation_contract_enforcement.py` 6 passed），输出稳定排序报告。

### P1：声明面修复与兼容归一 —— 2026-12-23 已实施

- [x] 修复 3 条 `1:1` 未引号 → `"1:1"`（dangerous_goods / fulfillment_pickup / rebate_settlement）；`yaml_loader` 不再把非字符串 cardinality 静默改默认。
- [x] `version_to_domains` 的 `on_delete: RESTRICT` → `restrict`；确认无 `cascade_delete` 与 `on_delete` 冲突声明。
- [x] 修复 6 条失效 target/字段：`dangerous_goods`/`rebate_settlement_line` 改指真实 `item`；`inventory_transaction`/`supplier_form_template`/`supplier_qualification` 删除未建模目标关系并同时给字段补 `relation_exempt_reason`；`document_type_id` 等 8 条为 `aspects` 注入字段（内核按 loader 语义合并 aspects 字段，非缺失）；`org_hierarchy_def.created_by` 同理由 `audit_aspect` 提供。
- [x] 18 条缺 `source_field` 导航关系统一标记 `enforcement: virtual`（均带 `description`）；模板 `_*.yaml` 排除。
- [x] `metadata_model_lint` L-M8 的 18 条硬编码豁免迁移为字段级 `relation_exempt_reason`（schema 落盘）；`FOREIGN_KEY_EXEMPT` 常量删除；主数据存量引用字段显式补 75 条字段豁免（合计 97 条 relation_exempt_reason，均带可读理由）。
- [x] [MD-META P1 2026-12-23] 97 条字段豁免补齐治理 companion keys `relation_exempt_owner` / `relation_exempt_expiry`；`relation_contract` 校验三键齐全且 expiry 未过期（缺/过期报 `REL-C-11`，覆盖分析不视为已豁免）；`ssot_lint` 豁免台账导出 owner/expiry 且缺项 fail-closed（147 条全部合规）。
- [x] 14 条视图目标 database 关系与 1 条 code 目标关系改为 `enforcement: application`；application 关系由声明式拦截器自动绑定 `relation_target_exists`（显式守卫去重）。
- [x] `target_constraint` 生产仍 0 声明（保持结构/执行器/测试夹具可验证）；`sync_schema --check --against snapshot --tracked-only` 零漂移。

### P2：fail-closed 门禁与运行兑现 —— 2026-12-23 已实施

- [x] `declaration_schema` 接入 `relation_contract.validate_relation_local`，规范化错误映射 `DeclarationIssue` 并阻断非法声明。
- [x] `ssot_lint` 接入跨域 `relation_contract` 检查（`--fast` 与全量均执行，输出统一 issue JSON/规则元数据）；全量 `checks=10, packs=2, violations=0`（MD-META P1 新增 `artifact_drift`），`test_ssot_lint` 同步期望。
- [x] `metadata_model_lint` L-M8 委托 `relation_contract`（结构 + 覆盖 + 字段理由豁免）；`masterdata_relation_lint` IDR-REL-01..05 委托共享校验器并保留旧规则 ID 映射，IDR-REL-06..08 保留。
- [x] `schema_generator._generate_foreign_key` 与 FK 索引补全路径移除 `{target_object}_id` 静默回退，仅认显式 `source_field` + `database` + 可落库目标（virtual/application 一律不产 FK）。
- [x] `guard_registry.relation_target_exists` 共用执行器支持 `role_constraint + target_constraint`（AND 语义）；声明式拦截器为 application/约束关系自动绑定并去重，保留 `GET_RELATION_MISSING` / `GET_RELATION_TARGET_MISSING`。
- [x] 门禁全链路验证：`ssot_lint` / `declaration_gate` / `metadata_model_lint` / `masterdata_relation_lint` / `party_merge_registry --check` / snapshot 全绿；新增故障注入断言（声明面、生成器、守卫、ssot 报告、L-M8 豁免迁移）。

---

## 8. 验收标准与测试矩阵

### 8.1 必须运行的统一入口

```powershell
python d:\filework\test.py --root d:\filework\mgi-impl-worktree --file meta/tests/declaration/test_relation_contract.py,meta/tests/declaration/test_relation_contract_enforcement.py,meta/tests/declaration/test_ssot_lint.py,meta/tests/declaration/test_metadata_model_lint.py,meta/tests/tools/test_masterdata_relation_lint.py,meta/tests/declaration/test_ssot_g2_identity_replay.py
python -m meta.tools.ssot_lint --json
python -m meta.tools.declaration_gate --json
python -m meta.tools.metadata_model_lint --json
python -m meta.tools.masterdata_relation_lint --json
python -m meta.tools.party_merge_registry --check
python -m meta.tools.sync_schema --check --against snapshot --source sqlite
```

（cwd：`d:\filework\mgi-impl-worktree`；测试唯一入口遵守铁律 L1，禁止直接 pytest。）

### 8.2 故障注入清单（必须全部有测试断言）

| 注入 | 期望结果 |
|---|---|
| `cardinality: 1:1` 不加引号（解析为 61） | `REL_C_ENUM`，不生成 FK 也不静默通过 |
| 未知 relation 键 | `REL_C_SHAPE` |
| `target` 指向不存在对象/模板 | `REL_C_REF` |
| `source_field` / `target_field` 不存在 | `REL_C_REF` |
| `target_constraint` 缺 `field` / value 与 values 同时存在 / 目标字段不存在 | `REL_C_CONSTRAINT` |
| `enforcement: database` 指向 view 或 `target_field != id` | `REL_C_ENFORCEMENT` |
| `enforcement: application` 无守卫绑定 | `REL_C_GUARD` |
| 同一 `N:1` source_field 多条无约束关系 | `REL_C_DUPLICATE` |
| 双向声明基数/字段不镜像 | `REL_C_DIRECTION` |
| 删除某 `*_id` 字段的关系且无豁免原因 | `REL_C_COVERAGE` |
| `relation_exempt_reason: ""` 或与关系同时存在 | `REL_C_EXEMPT` |
| party 目标关系缺 merge_policy/merge_exempt_reason 或 policy 非法 | `REL_C_MERGE` |
| 手改 generated registry / 生成物与声明不一致 | `REL_C_MERGE` / `--check` 非 0 |
| 修改声明后不更新生成 schema 致外键缺失 | `REL_C_DDL_PARITY` / snapshot 检查失败 |
| runtime `target_constraint` 目标行不满足 | 写入被拒绝（`GET_RELATION_TARGET_MISSING` 兼容错误） |
| `role_constraint` + `target_constraint` 同时存在且只满足其一 | 写入被拒绝（AND 语义） |

### 8.3 完成定义（DoD）

- [x] 共享校验器上线，`ssot_lint --json` 输出 `relation_contract` 且全库 0 ERROR（`errors=0, warnings=0`，`checks=9, packs=2`）。
- [x] `metadata_model_lint` 无硬编码关系豁免常量；`masterdata_relation_lint` 无重复结构规则实现（委托共享内核，保留旧 ID 映射）。
- [x] 所有有效主数据 `*_id` 字段被关系覆盖或有可审计的 `relation_exempt_reason`（L-M8 18 条 + 存量 75 条 + 未建模目标 4 条）。
- [x] 所有 `enforcement: database` 关系均被生成 FK 或有显式不可落库化为 application/virtual；`sync_schema` snapshot 零漂移。
- [x] 所有 `enforcement: application` 关系与所有 `role_constraint`/`target_constraint` 均能证明运行时执行（拦截器自动绑定 + 共用约束执行器）。
- [x] 故障注入用例全部通过；pre-commit / declaration_gate / agent_done 对注入违规返回非 0。
- [x] 相关回归套件（declaration、ssot_lint、identity replay、metadata lint、relation lint）全绿，spec 实施记录更新。

---

## 9. 风险与兼容性

| 风险 | 处置 |
|---|---|
| 严格 local 校验会拒绝现有畸形声明 | 分期：P0 只报告、P1 清零、P2 才阻断；P1 修复保持 snapshot 不变 |
| 移除 `{target_object}_id` 回退可能改变生成 DDL | P1 先把导航关系显式 virtual/application；P2 切换生成器并跑 snapshot/schema 生成器测试；任何需新增 FK 另立迁移评审 |
| 自动守卫绑定可能造成重复校验/行为变化 | 与显式守卫去重；只对声明的引用字段/约束生效；保持现有错误码；补齐写入路径回归测试 |
| 豁免机制变为字段级可能产生大量理由 | 先迁移现有 L-M8 豁免清单并审计；理由必填、输出清单、禁止通配；避免新增无理由豁免 |
| 旧 CLI/CI 依赖现有 JSON 字段与规则 ID | 保留 `masterdata_relation_lint` 旧 ID 与字段兼容层；`ssot_lint` 仅新增检查项并在测试同步摘要；`declaration_gate` 保持原退出码语义 |
| 模板文件 `<owner>` 等占位符污染全局校验 | 明确 `_*.yaml` 模板不进入关系图/覆盖检查；模板自身不得作为合法 target |
| `many_to_many` 暂无生产承载 | 在契约中限定使用条件；现库无该类关系，不引入行为变化 |

---

## 10. 与父规格规则映射

| 父规格（MD-REL，§2.6 实际定义） | 本规格细化落地 |
|---|---|
| MD-REL-01 `cardinality` 合法字符串枚举、禁止数字/空 | REL-C-01（条目结构/必填）+ REL-C-02（YAML 原始类型/canonical 枚举/别名归一）+ REL-C-07（方向与基数语义） |
| MD-REL-02 `target` 必须存在于 schema 对象 | REL-C-03（target/字段存在、模板排除）+ REL-C-05（可落库目标限制） |
| MD-REL-03 `source_field`/`target_field` 必须存在 | REL-C-03（字段存在）+ REL-C-01（键白名单/类型） |
| MD-REL-04 多态目标必须提供 `target_constraint` 并由服务/DB 校验 | REL-C-04（约束结构）+ REL-C-08（守卫绑定）+ REL-C-13（运行时兑现） |
| MD-REL-05 每个 `*_id` 外键有 relation 或 `relation_exempt_reason` | REL-C-10（覆盖判定）+ REL-C-11（豁免约束与可审计） |
| MD-REL-06 关系名/语义与目标一致；同一 source_field 不得冲突目标 | REL-C-06（source_field 冲突判定）+ REL-C-07（方向/基数/双向一致）+ REL-C-03（目标存在）；命名语义类领域检查保留在领域规格/身份域 pack |
| MD-REL-07 角色对象主体关系唯一、显式、可解析 | 身份域领域规则（`IDR-REL-06/07/08` 等保留在身份域 pack）；本规格提供结构/图校验底座 |
| MD-REL-08 关系 id 唯一、禁止重复声明 | REL-C-06（对象内 id 唯一；跨对象使用 `<object_id>.<relation_id>` 全限定键） |
| MD-REL-09 目标对象可治理分类（master/reference/config/system/document/transaction） | 由父规格依赖检查（MD-DEP）与目标分类清单承载；本规格只要求 target 存在且非模板（REL-C-03），不重复维护分类表 |

> 本规格细化“关系声明自身可校验”的跨域部分（REL-C-01..14）；领域治理判定（MD-REL-06 命名语义、MD-REL-07 身份主体关系、MD-REL-09 目标治理分类）由父规格/身份域 pack/分类清单承载，不在此重复定义。

---

## 11. 头部产品对标（2026-12-22，外部文档证据）

| 产品 | 关系/引用声明方式 | 校验与执行要点 | 对本契约的启示 |
|---|---|---|---|
| Salesforce | 字段即关系声明：Lookup / Master-Detail；Metadata API `CustomField.referenceTo`，间接引用用 `referenceTargetField`（目标字段须 `externalId + unique`） | `deleteConstraint` 受控枚举 `SetNull`（默认）/ `Restrict` / `Cascade`；Master-Detail 级联删除并控制 Owner；元数据 API 装载期校验字段类型与关系 | 关系声明在源侧、反向关系由平台派生；删除策略应为受控枚举而非自由文本 |
| Microsoft Dataverse | 关系元数据（`OneToManyRelationshipMetadata` 等）+ Lookup 列；多态查找 = 同一列定义多条 1:N 关系 | `CascadeConfiguration`（Cascade Active/All/None、Remove Link、Restrict、Cascade User Owned）；Lookup 必填级别由元数据驱动 | 多态外键落地为“多条 N:1 + 约束值域互斥”，与 REL-C-06 例外 2 一致 |
| SAP CDS / CSN Interop | `cds.Association` / `cds.Composition` 定义在源实体；`target` 必填；cardinality 为 `{min,max}` 对象（缺省 0..1）；`on` 条件必填（等值 + AND） | 双向关系可两端都声明，也可由消费方从单向派生逆关系；CSN 可导出 ER 元数据扩展 | 允许单向声明、不强制补反向；但任意表达式 `on` 条件过重，不引入我方契约 |
| Odoo ORM | `Many2one(comodel_name, ondelete, domain, required)`：目标模型必填，ORM 生成 DB FK | `ondelete` 受控枚举 `set null` / `restrict` / `cascade`；`domain` 偏前端候选过滤；`_inherits` 提供隐式字段委派 | 删除语义统一枚举；不抄 `_inherits` 的隐式委派（破坏显式声明真源） |
| ServiceNow | `sys_dictionary` 字典表统一定义所有表/字段：类型、reference 目标表、mandatory、read-only、choice 等 | 平台所有消费方读取同一字典；引用字段存目标 `sys_id`；改字典即生效（运行期可变） | 元数据单点消费思路一致；但不抄“运行期改字典即生效”，我方坚持版本化 YAML + 迁移评审 |

**采纳到本契约的结论**

1. 反向关系可选、由单向声明派生（Salesforce / SAP）→ 维持 REL-C-07 “允许省略反向导航”。
2. 删除行为用受控枚举（Salesforce `deleteConstraint` / Dataverse Cascade / Odoo `ondelete`）→ REL-C-02 增加 `on_delete` 规范值与旧写法归一，`cascade_delete` 仅作兼容。
3. 多态引用 = 多条 N:1 关系共享同一列且值域互斥（Dataverse 多态 Lookup）→ 维持 REL-C-06 例外 2。
4. 非主键引用要求目标字段唯一（Salesforce `referenceTargetField`）→ `database` 仅允许 `target_field=id`，非主键引用只能 `application` 且要求目标字段唯一性声明。
5. 声明必须由统一元数据校验与运行时消费（Salesforce 元数据 API / ServiceNow 字典）→ REL-C-12/13/14 维持单一校验内核 + 生成器/守卫兑现。

**明确不采纳**

- 任意表达式 `on` 条件（SAP CSN `on`）：`target_constraint` 坚持 `field + value/values`，避免演进为第二规则引擎。
- 隐式字段委派（Odoo `_inherits`）：与“显式声明即真源”冲突。
- 仅靠 UI filter/domain 当约束执行：契约要求服务端/DB 可验证（REL-C-08/13）。
- 运行期直接改数据字典当元数据真源（ServiceNow）：我方以 schema YAML 为唯一声明真源，生成物只读派生。
