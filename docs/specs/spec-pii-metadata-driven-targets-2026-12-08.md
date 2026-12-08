# PII 可揭示目标元数据化（去硬编码）：实施规格

> v0.1 · 2026-12-08 · 性质：**实现规格（子规格）**
> 状态：草案（待评审）
> 上游：[HCM L3/L4 字段加密与 PII 访问审计](./spec-hcm-pii-encryption-access-audit-2026-12-07.md) §5.2 / §7 / §13
> 现状基线：2026-12-08 仓库快照（P1-a ~ P1-e 已完成，提交 `030314d2` / `091365ca`）
> 定位：把「哪些对象/字段可揭示、什么级别、需要什么权限、在什么条件下揭示」从 Python 常量迁回 BO YAML 单一事实源，消除第二份手写清单与已发生的口径漂移。
> 原则：**单一事实源（YAML）**、默认拒绝、API 向后兼容、守卫测试防再漂移。

---

## 0. 实现契约摘要（实现期只读本节）

| # | 决策 | 落地方式 |
|---|---|---|
| D-PT-01 | 可揭示目标的唯一真源 = 各 BO YAML 的 `semantics.pii` | 不在 Python 里维护对象/字段清单 |
| D-PT-02 | 新增 `meta/core/pii_targets.py` 负责派生；`pii_access_audit.py` 只保留审计写入/查询 | 单向依赖：`pii_targets → models.MetaRegistry` |
| D-PT-03 | 派生规则见 §3.2；排除虚拟明文字段、`hash_of` 列、`last4` 派生列 | 规则以字段语义为判据，不认对象名 |
| D-PT-04 | 揭示键：加密字段取 `pii.plain_field`，非加密掩码字段取 `field.id`；列取 `db_column` | 同时接受物理列名作为别名（兼容 `iban`） |
| D-PT-05 | 权限码优先级：字段 `pii.reveal_permission` > 对象 `semantics.pii.reveal_permission` > `<object_type>:decrypt` | 不重命名、不回收任何已播种权限码 |
| D-PT-06 | 条件揭示由 `pii.conditional_on` 通用驱动 | 删除 `person_document` 对象名特例 |
| D-PT-07 | L4 对象集合 = 派生结果中 `level == 'L4'` 的对象 | 删除 `L4_OBJECT_TYPES` 常量 |
| D-PT-08 | 派生结果惰性构建 + 进程内缓存 + `reset_cache()` | 不引入启动顺序依赖，避免 import 环 |
| D-PT-09 | 新增两类守卫测试：禁止对象字面量、YAML 权限码必须已播种 | 防第二真源回潮 |
| D-PT-10 | 用途码、限流阈值、导出上限**不在本规格** | 归 P2；本规格不改导出闸门行为 |

---

## 1. 背景与问题

### 1.1 已经元数据驱动的部分

| 能力 | 实现 | 驱动来源 |
|---|---|---|
| 写入加密/哈希/末四位 | `PiiFieldGuard` | `semantics.pii.encrypted / hash_of / last4_column` |
| 读面掩码 | `field_masking_service` | `semantics.pii.mask / conditional_on` |
| 存量回填 | `pii_backfill_service.collect_targets()` | 遍历 `registry.all()` 的 `semantics.pii` |
| 导出字段分级 | `pii_export_service.classify_export_fields()` | `semantics.pii.level` |
| 访问审计 | `access_audit_logs` + `write_audit` | 调用方传参，无对象清单 |

### 1.2 仍存在的第二真源

| # | 概念 | 应有真源 | 当前实现 | 风险 |
|---|---|---|---|---|
| G1 | 可揭示对象/字段/密文列 | 各 BO YAML | `TARGETS` 手写字典（[pii_access_audit.py](../../meta/core/pii_access_audit.py#L42-L76)） | 新增 PII 字段不会自动可揭示 |
| G2 | 对象敏感级别 | YAML `pii.level` | `TARGETS[*].level` 再写一份 | YAML 调级后揭示行为不跟随 |
| G3 | L4 对象清单 | YAML `pii.level: L4` | `L4_OBJECT_TYPES = {'person_document'}` | 新增 L4 对象需改代码 |
| G4 | 解密/敏感读权限码 | YAML 声明 | `TARGETS[*].permission` + Python 常量 + 迁移播种 | 三处真源，易漂移 |
| G5 | 条件揭示 | YAML `pii.conditional_on` | 揭示接口硬编码 `object_type == 'person_document'` | 新对象无法声明条件揭示 |
| G6 | 用途码 | 数据字典 `pii_purpose_code` | `PURPOSE_CODES` 硬编码（P2 处理） | 本规格不改 |

### 1.3 已发生的漂移（实证）

`person_bank_account` 的 IBAN：

- YAML：密文字段 `id=iban`、`plain_field=iban_plain`（[person_bank_account.yaml](../../meta/schemas/person_bank_account.yaml)）；
- `TARGETS`：揭示键写成物理列名 `'iban'`；
- 而身份证与银行账号两个对象用的是明文虚拟字段名（`id_number` / `account_no`）。

同一个 API 参数 `field`，三个对象两种口径——这是手写第二真源必然产生的分裂。本规格通过「派生 + 别名兼容」一次性收敛。

---

## 2. 外部对标（头部产品）

| 产品/平台 | 核心机制 | 关键设计点 | 对本规格的启示 |
|---|---|---|---|
| Snowflake（tag-based masking） | 给列打 tag，把 masking policy 绑在 tag 上；带同 tag 的新列自动受保护；支持库/schema/表级 tag；Horizon 分类画像可自动打标 | **分类（tag）与策略分离**；策略绑定标签而非列清单 | YAML `semantics.pii` 就是 tag；揭示策略写成通用代码，不写对象清单 |
| Apache Ranger（tag-based column masking） | 基于 Atlas 分类的标签策略，按 tag 匹配列并套用掩码；支持 first-match 与 unmasked 例外 | 策略**按标签求值**，资源路径策略与标签策略并存 | `conditional_on` 相当于策略条件；例外（揭示）独立于宽保护 |
| BigQuery（policy tags） | Data Catalog taxonomy 给列打策略标签；查询时校验；`Fine-Grained Reader` 角色看明文 | **权限按标签声明**，不按代码常量 | `pii.reveal_permission` 必须回到 YAML，而非 Python 字典 |
| Immuta | 元数据驱动策略；`Protect`（宽保护）+ `Reveal`（窄例外）；Purpose/Intent 绑定业务目的；例外精确到字段/用户/用途；「敏感数据移动必须留原因」 | **宽保护 + 窄揭示**；例外带目的与审批；审计回答「为什么」 | 与现有 L3 掩码 + 单次揭示、L4 双人授权 + 一次性 grant 的设计一致 |
| Microsoft Purview + Customer Lockbox | 全局敏感度标签随数据流转；Lockbox 由**指定审批人**批准 JIT 提权，授权**有时限**，批准/拒绝/操作全量审计 | 双人控制、时间盒、全链路审计 | L4 双人授权 + 24h 一次性 token 的方向正确，可补「审批人角色显式化」 |
| Workday / HCM 套件 | 域安全策略 + 字段级 View/Modify 由安全组控制；用户活动日志用于审计（第三方如 Pathlock/Defender 采集） | HCM 侧以**域/字段 + 安全组**为主，审计靠活动日志 | 我们的对象/字段元数据 + 权限码模型可覆盖；审计已先行 |

### 2.1 对标结论

1. **分类与策略必须分离**：头部产品都不把「哪些列敏感」写进策略引擎，而是写进标签/分类，再由策略按标签求值。→ 本规格核心。
2. **宽保护 + 窄揭示**：默认掩码，例外显式、可审批、有时限、有目的。→ 现有设计已对齐，只需把例外声明元数据化。
3. **权限按标签/列声明**：BigQuery/Snowflake 的明文访问权绑定在标签/列上。→ `reveal_permission` 进 YAML。
4. **审计必须回答 who/what/when/why/approved-by**：现有 `access_audit_logs` 已有 purpose/reason/approval_instance_id/request_id，保持。
5. **防策略蔓延**：例外不能靠新增角色/复制数据集。→ 派生目标 + 权限回退规则，新增对象只改 YAML。

---

## 3. 设计

### 3.1 YAML 元数据契约

在现有 `semantics.pii`（已被 `parse_semantics` 原样透传）上新增**一个**键：

```yaml
# 字段级（推荐，可精确到字段）
semantics:
  pii:
    level: L3
    encrypted: true
    plain_field: id_number
    reveal_permission: person_identification:decrypt   # 新增：揭示所需权限码

# 对象级（可选，作为该对象所有揭示字段的默认值）
semantics:
  pii:
    reveal_permission: person_document:sensitive_read
```

现有键语义不变：`level / encrypted / plain_field / mask / conditional_on / hash_of / hash_normalizer / last4_column`。

**不新增** `revealable: true` 这类冗余标记——是否可揭示完全由「有 `level` 且（`encrypted` 或 `mask`）」推导，避免第三个真源。

### 3.2 派生算法

```text
输入：registry.all()

for obj in registry.all():
    obj_pii = getattr(obj.semantics, 'pii', {}) or {}
    obj_perm = obj_pii.get('reveal_permission') or ''
    table = obj.table_name
    if not table: continue

    for field in obj.fields:
        pii = getattr(field.semantics, 'pii', None) or {}
        level = pii.get('level')
        if level not in ('L3', 'L4'): continue

        # 1) 排除虚拟明文输入字段（pii.plain_field 为布尔 true，或 semantics.virtual）
        if pii.get('plain_field') is True or getattr(field.semantics, 'virtual', False):
            continue
        # 2) 排除哈希列
        if pii.get('hash_of'): continue
        # 3) 只保留读面需要保护的字段
        encrypted = bool(pii.get('encrypted'))
        if not encrypted and not pii.get('mask'):
            continue

        # 4) 揭示键与列
        plain = pii.get('plain_field')
        key = plain if (encrypted and isinstance(plain, str) and plain) else field.id
        column = field.db_column or field.id

        # 5) 权限：字段 > 对象 > 约定
        perm = pii.get('reveal_permission') or obj_perm or f'{obj.id}:decrypt'

        target = PiiTarget(
            object_type=obj.id, field=key, table=table, column=column,
            level=level, encrypted=encrypted, permission=perm,
            conditional_on=str(pii.get('conditional_on') or ''),
            aliases=tuple(sorted({field.id, column} - {key})),
        )
```

- **L4 对象集合** = 所有 `target.level == 'L4'` 的 `object_type` 去重。
- **排除项自检**：`id_number`（`plain_field: true`）、`id_number_hash`（`hash_of`）、`id_number_last4`（无 `pii.level`）都不会进入目标集。

### 3.3 模块 API（`meta/core/pii_targets.py`）

```python
@dataclass(frozen=True)
class PiiTarget:
    object_type: str
    field: str            # 揭示键（plain_field 或字段 id）
    table: str
    column: str
    level: str            # L3 / L4
    encrypted: bool
    permission: str
    conditional_on: str
    aliases: tuple[str, ...]

def resolve_target(object_type, field) -> Optional[dict]
    # 兼容旧返回：{'table','permission','level','column','encrypted','conditional_on'}
    # field 支持别名（物理列名）命中

def is_l4_object(object_type) -> bool
def get_targets() -> Dict[str, Dict[str, PiiTarget]]   # object -> field -> target
def reset_cache() -> None                              # 测试/热重载
```

约束：

- 仅依赖 `MetaRegistry`，禁止反向 import `pii_access_audit` / API 层。
- `MetaRegistry` 是进程单例；缓存键取 `id(registry)`，开发期 `__force_reload__` 生成新实例时自然失效，另提供 `reset_cache()` 供测试显式清理。

### 3.4 调用点改造

| 文件 | 改动 |
|---|---|
| `meta/core/pii_access_audit.py` | 删除 `TARGETS` / `L4_OBJECT_TYPES` / `resolve_target` / `is_l4_object`；`pii_reveal_api` 改为从 `pii_targets` 导入。审计写入/查询、`PURPOSE_CODES` 不动 |
| `meta/api/pii_reveal_api.py` | 改用 `pii_targets`；条件揭示改为通用判断：`if target['conditional_on'] and not _truthy(row.get(...)): deny('PII_NOT_SENSITIVE')`；删除 `object_type == 'person_document'` 特例 |
| `meta/services/pii_export_service.py` / `pii_export_api.py` | 无改动（本已按 YAML level 分类；L4 硬阻断不变） |
| 回填 / 掩码 / 导出 | 无改动 |

### 3.5 权限播种与一致性

- 现有 3 个权限码保持不变并写入 YAML：
  - `person_identification:decrypt`（v464）
  - `person_bank_account:decrypt`（v464）
  - `person_document:sensitive_read`（v464，对象级声明）
- 新增第 4 个：`dependent:decrypt`（v469）。`dependent` 的 `full_name` / `birth_date`
  早已声明 L3 读面掩码，元数据化后自动成为可揭示目标；按 D-PT-05 必须播种权限码，
  否则守卫测试会报「派生得出、库里无码」。该码默认不授予任何角色。
- `person_document` / `dependent` 的字段共用对象级 `reveal_permission`，避免字段级重复。
- 新增对象仍走「YAML 声明 + 迁移播种」；**自动播种留 P2**，本规格只加一致性守卫。
- 守卫测试：派生出的每个 `permission` 必须存在于权限表（跑完 v464 + v469 后的 app fixture），否则测试失败并提示「先加迁移播种」。

### 3.6 兼容性

| 场景 | 兼容策略 |
|---|---|
| 调用方传 `field='iban'` | 派生键为 `iban_plain`，`aliases` 含 `iban`，`resolve_target` 双向命中；审计仍记录调用方原值 |
| 返回结构 | 保持 `resolve_target` 旧字段集 + 新增 `conditional_on`，旧调用方无感 |
| 权限码 | 只读不写；不重命名、不回收 |
| L4 判定 | 由派生集合计算，`person_document` 结果不变（YAML 已声明 L4） |

### 3.7 目标快照（当前仓库）

| object_type | 揭示键 | 列 | level | encrypted | permission | conditional_on |
|---|---|---|---|---|---|---|
| person_identification | `id_number` | `id_number_encrypted` | L3 | 是 | `person_identification:decrypt` | - |
| person_bank_account | `account_no` | `account_no_encrypted` | L3 | 是 | `person_bank_account:decrypt` | - |
| person_bank_account | `iban_plain`（别名 `iban`） | `iban` | L3 | 是 | `person_bank_account:decrypt` | - |
| person_document | `document_ref` | `document_ref` | L4 | 否 | `person_document:sensitive_read` | `is_sensitive` |
| person_document | `document_no` | `document_no` | L4 | 否 | `person_document:sensitive_read` | `is_sensitive` |
| dependent | `full_name` | `full_name` | L3 | 否 | `dependent:decrypt`（对象级，v469） | - |
| dependent | `birth_date` | `birth_date` | L3 | 否 | `dependent:decrypt`（对象级，v469） | - |

该表将固化为快照测试：YAML 变更导致派生结果变化时，必须显式更新快照，防止无感漂移。

---

## 4. 实施任务（P1.5）

| # | 任务 | 文件 | 完成定义 |
|---|---|---|---|
| T1 | YAML 补 `reveal_permission` | `person_identification.yaml`、`person_bank_account.yaml`（字段级）；`person_document.yaml`（对象级） | 三个对象派生权限与现状完全一致 |
| T2 | 新增派生模块 + 单元测试 | `meta/core/pii_targets.py`、`meta/tests/service/test_pii_targets.py` | 覆盖 §3.2 全部规则、别名、L4 推导、快照 |
| T3 | 替换调用点 | `pii_access_audit.py`、`pii_reveal_api.py` | 删除 `TARGETS`/`L4_OBJECT_TYPES`/对象名特例；API 行为不变 |
| T4 | 守卫测试 | `meta/tests/architecture/test_pii_metadata_guard.py` | ① `pii_access_audit.py`、`pii_reveal_api.py` 无对象/字段字面量；② 派生权限码均已播种 |
| T5 | 回归 | 现有 5 套测试 | 揭示 / 揭示申请 / 导出 / 回填 / 租户守卫全绿 |
| T6 | 提交 | 主工作树 `[pm-authorized]` | 中文提交信息，不夹带其他会话改动 |

---

## 5. 测试计划

| 用例 | 断言 |
|---|---|
| 派生完整性 | 结果恰为 §3.7 七条；无虚拟字段、无 hash、无 last4 |
| 别名解析 | `resolve_target('person_bank_account','iban')` 与 `'iban_plain'` 等价 |
| 排除规则 | `id_number`（虚拟）、`id_number_hash`、`id_number_last4` 均返回 None |
| L4 推导 | `is_l4_object('person_document')` 为真；其余为假；新增临时 L4 字段后自动为真 |
| 条件揭示 | `is_sensitive` 为 0/false/缺失 → `PII_NOT_SENSITIVE`；为 1 → 正常流程 |
| 权限一致性 | 派生权限码集合 ⊆ 权限表种子 |
| 无字面量守卫 | 目标文件不含 `person_identification` / `person_bank_account` / `person_document` / 具体字段名 |
| 快照 | 派生结构与 §3.7 一致 |
| 回归 | `test_pii_reveal_api` / `test_pii_reveal_request_api` / `test_pii_export_api` / `test_pii_backfill` / 租户守卫 |

新增测试文件：

- `meta/tests/service/test_pii_targets.py`（派生规则 + 快照 + 别名 + 条件字段）
- `meta/tests/architecture/test_pii_metadata_guard.py`（无字面量 + 权限一致性）

---

## 6. 风险与回滚

| 风险 | 概率 | 处置 |
|---|---|---|
| IBAN 揭示键从 `iban` 变为 `iban_plain` 影响调用方 | 中 | 别名双向命中；一期保留别名，不删旧键 |
| 缓存未随 YAML 热更新失效 | 低 | 开发期依赖 `__force_reload__` + `reset_cache()`；生产为进程重启 |
| 派生误纳入非读面字段 | 中 | §3.2 排除规则 + 快照测试锁定 |
| 新对象忘记播种权限 | 中 | 守卫测试直接失败，提示迁移 |
| 与 `PiiFieldGuard` / 掩码规则口径不一致 | 低 | 三者共用同一 `semantics.pii`；快照测试可扩展比对 |

回滚：T1~T4 为一次性提交，`git revert` 即恢复 `TARGETS`；期间 API 返回结构未变，无数据迁移。

---

## 7. 验收标准

- AC1：删除 `TARGETS` / `L4_OBJECT_TYPES` 后，既有 5 条揭示目标行为与权限判定零变化。
- AC2：新增一个带 `semantics.pii` 的临时对象（测试夹具），无需改 Python 即可被 `resolve_target` 识别。
- AC3：`person_document` 的敏感条件判断不再出现对象名字符串。
- AC4：守卫测试能拦住「YAML 新增权限码但未播种」和「把对象清单写回代码」两类回归。
- AC5：揭示 / 揭示申请 / 导出 / 回填 / 租户守卫全部通过。

---

## 8. 非目标（归 P2）

- `PURPOSE_CODES` 迁数据字典 `pii_purpose_code`。
- 权限码从 YAML 自动播种（涉及权限体系写路径）。
- `RATE_LIMIT_PER_HOUR`、`MAX_EXPORT_ROWS` 等阈值参数化。
- 自动数据分级/打标（对标 Snowflake Horizon / Purview 自动分类）。
- 审批人角色显式化（对标 Customer Lockbox 指定审批人）。