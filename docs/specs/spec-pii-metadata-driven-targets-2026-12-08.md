# PII 可揭示目标元数据化（去硬编码）：实施规格

> v0.2 · 2026-12-08 · 性质：**实现规格（子规格）**
> 状态：P1.5 已实现（`82bbddd0`）；P2-② 已实现（`770cb2b2`）；P2-③ 已实现（`fe5c3b38`）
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
| D-PT-10 | P1.5 不改变用途码、限流、导出闸门行为 | P2 设计见 §8，本规格不改导出闸门行为 |
| D-PT-11 | P2 审批范围/时限的唯一真源 = `approval_policies` | 复用候选池与 `sla_hours`；PII 不自建角色清单（§8.1） |
| D-PT-12 | P2 可调阈值的唯一真源 = `control_parameter_defs.default_value` | 仅限流与 grant TTL；代码不留同名默认值（§8.2） |
| D-PT-13 | P2 权限码派生的唯一入口 = `derive_object_permissions` | 纳入 `semantics.pii.reveal_permission`；迁移仅存量补种（§8.3） |
| D-PT-14 | 用途码字典化归 P3；自动分级打标不做 | 前者用 `enum_type`，后者改一致性报表（§8.4 / §8.5） |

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
- 新增对象仍走「YAML 声明 + 迁移播种」；**自动播种见 §8.3（P2 可选）**，本规格只加一致性守卫。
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

- AC1：删除 `TARGETS` / `L4_OBJECT_TYPES` 后，既有 7 条揭示目标（§3.7 快照）行为与权限判定零变化。
- AC2：新增一个带 `semantics.pii` 的临时对象（测试夹具），无需改 Python 即可被 `resolve_target` 识别。
- AC3：`person_document` 的敏感条件判断不再出现对象名字符串。
- AC4：守卫测试能拦住「YAML 新增权限码但未播种」和「把对象清单写回代码」两类回归。
- AC5：揭示 / 揭示申请 / 导出 / 回填 / 租户守卫全部通过。

---

## 8. P2 范围复核与细化（v0.2）

> 复核日期 2026-12-08。结论：5 项候选中仅 **1 项是真实治理缺口**（审批范围与时限），2 项为低成本可选项，1 项缓到 P3，1 项不做。
> 原则：新增能力一律复用既有元数据载体，禁止引入第二份清单、第二套默认值。

### 8.0 结论与归属

| # | 候选 | 必要性 | 决策 | 唯一真源（元数据载体） |
|---|---|---|---|---|
| P2-① | 审批人角色/范围显式化 + 审批时限 | **高** | 实施（P2 首项） | `approval_policies`（对象 + 动作 + 步骤） |
| P2-② | 阈值参数化 | 中低 | 实施（仅 2 个参数） | `control_parameter_def` |
| P2-③ | 权限码自动播种 | 低（成本也低） | 可选（视排期） | YAML `semantics.pii.reveal_permission` → `derive_object_permissions` |
| P3-① | `PURPOSE_CODES` 字典化 | 低 | 暂缓 | `enum_type` / `enum_value` |
| — | 自动分级打标 | — | **不做** | YAML 人工确认（唯一真源不变） |

判定依据：

- **P2-①**：审批仅校验全局码 `person_pii:reveal_approve` + 四眼，建单固定 `assign_policy='claim'`、`executor_candidates=[]`（[pii_reveal_request_service.py](../../meta/services/pii_reveal_request_service.py#L160-L185)）→ 任一持码人可审批全部 L4 记录，无范围、无时限。平台已有候选池/SLA 能力（[approval_task_service.py](../../meta/services/approval_task_service.py#L82-L146)），缺口只是“未接策略”。
- **P2-②**：仅 `RATE_LIMIT_PER_HOUR=60`（[pii_access_audit.py](../../meta/core/pii_access_audit.py#L28-L40)）与 `GRANT_TTL_SECONDS=300`（[pii_reveal_grant.py](../../meta/core/pii_reveal_grant.py#L19)）有真实调参场景；`MAX_EXPORT_ROWS` 与导出令牌 TTL 无诉求；“审批时限”属于 P2-① 的功能，不是参数化。
- **P2-③**：`PermissionSyncService` 已从 YAML 自动派生权限（[permission_sync_service.py](../../meta/services/permission_sync_service.py#L40-L66)），只差 `semantics.pii.reveal_permission` 未纳入来源。
- **P3-①**：6 个用途码、前端零引用；字典化的真正成本在审计历史值必须继续可解析。
- **自动打标**：`sensitivity: restricted` 与 `pii.level` 是两套口径（[person_profile.yaml](../../meta/schemas/person_profile.yaml#L141-L153)、[person_contact.yaml](../../meta/schemas/person_contact.yaml#L136)），自动派生会把手机/邮箱等直接变成可揭示目标并触发新权限码——扩大揭示面，属于危险变更。

### 8.1 P2-① 审批范围与时限（高）

契约：

1. **唯一真源**：审批人、审批步数、会签模式、时限全部由 `approval_policies` 承载；PII 模块**禁止**新增 `pii_approver_role` 之类的表/字段/YAML 键。
2. **匹配键**：目标对象 `object_type` + 审批动作 `pii_reveal`（复用策略现有 `action_type` 口径）。策略动作取值若需扩充，只在策略域改一次，PII 不复制清单。
3. **取人与时限**：建单复用审批候选池解析与 `sla_hours`→SLA 单（沿用 [approval_task_service.py](../../meta/services/approval_task_service.py#L82-L146)）；`pii_reveal_request_service` 删除手工 `assign_policy='claim'` / 空候选人写法。
4. **双重校验取交集**：策略候选池决定“范围内”，`person_pii:reveal_approve` 决定“有资格”；二者同时满足才可决策。四眼（申请人≠审批人）不放松。
5. **fail-closed**：有策略但候选池为空 → 不可审批（提示补配策略）；仅“完全未配置策略”时回退现状 claim + 权限码，并输出 `warn` 日志。
6. **可追溯**：审批 `outputs` 固化 `policy_snapshot` 命中步骤与版本；`access_audit_logs.approval_instance_id` 继续记录任务 ID，保证事后可回答“凭什么、谁批的、何时到期”。
7. **P2-① 能力边界**：本期只支持**单阶段 + 任一通过**（`stage_no=1`、`approve_mode='any'`、`action_type='approve'`）。命中多阶段 / 会签（任一步 `all`）/ 非 `approve` 动作时 **fail-closed**，创建申请即返回 `PII_POLICY_UNSUPPORTED`（HTTP 409），不做静默降级；后续如需多阶段再单独扩展。

验收：

- 策略仅配角色 A/B：持码的角色 C 审批 → `PII_FORBIDDEN`；A 审批且申请人≠A → 通过并签发一次性 grant。
- `sla_hours=24` → `tasks.due_at` 非空且 SLA 单存在。
- 策略候选池为空 → 审批被拒（非静默放行）。
- 无策略 → 回退行为与 v0.1 一致，日志含 `warn`。
- 申请人自审仍返回 `PII_FOUR_EYES_REQUIRED`。

### 8.2 P2-② 阈值参数化（中低）

只参数化 2 个（参数码受 `^[a-z][a-z0-9_]*$` 约束，**不允许点号**，故用下划线）：

| 参数码 | 类型 | 默认值 | 取值范围 | 使用点 |
|---|---|---|---|---|
| `pii_reveal_rate_limit_per_hour` | int | 60 | 1–600 | 揭示限流（导出当前未接限流） |
| `pii_reveal_grant_ttl_seconds` | int | 300 | 60–3600 | L4 一次性授权 |

契约：

1. **唯一默认值**：默认值只存在于 `control_parameter_defs.default_value`（DB 行），由迁移 `meta/migrations/v470__pii_policy_parameters.py` 播种；`meta/schemas/control_parameter_def.yaml` 只是该表的 BO 模型定义，不含参数行。解析器已支持“全不命中回落 `default_value`”（见 [control_parameter_service.py](../../meta/core/control_parameter_service.py#L136-L170)）。
2. **删除同名常量**：移除 `pii_access_audit.RATE_LIMIT_PER_HOUR`、`pii_reveal_grant.GRANT_TTL_SECONDS`；统一经 `read_bounded_int_param(ds, code, low, high)` 读取，代码不留第二份默认值。
3. **fail-closed**：解析结果为 `None`（参数定义缺失 / 库未迁移）→ 返回 503 `PII_POLICY_UNAVAILABLE`，不做“无上限放行”。
4. **不做维度分叉**：统一走全局零维；不按租户/组织覆写（参数系统本身支持，但本规格不启用，避免语义扩散）。
5. **架构测试**：断言两条参数定义存在且默认值/范围合法；断言 PII 代码不再出现 60/300 字面量默认值。

验收：参数改 1 → 第二次揭示 429；参数缺失 → 503；非法值（0 / 负数 / 超上限）回退默认并告警。

### 8.3 P2-③ 权限码自动播种（已实施 `fe5c3b38`）

契约：

1. `PermissionSyncService.derive_object_permissions`（权限码派生唯一入口）新增来源：对象级与字段级 `semantics.pii.reveal_permission`，去重。
2. 新对象**零迁移**：YAML 声明即自动建码；迁移只保留存量库补种（v469 等历史迁移不回收）。
3. **默认拒绝不变**：自动建码不授予任何角色；`seed_role_permissions` 的 CRUD 白名单不扩到 `decrypt` / `sensitive_read`。
4. 守卫测试口径改为：派生 → `sync_all()` → 表内必须存在；仍保留“代码无对象字面量”断言。
5. 不触碰孤儿权限回收（现状仅告警），避免误删。

验收：新增临时 PII 字段 → 同步后权限表出现 `probe:decrypt`，且无角色绑定；已有 v464 / v469 权限不变。

### 8.4 P3：`PURPOSE_CODES` 字典化（暂缓）

启动条件（满足任一）：出现前端用途选择器；出现租户自定义用途。若启动：

- 唯一真源 = 现有枚举元数据 `enum_type`（code `pii_purpose_code`）+ `enum_value`，**不新建表**；
- 揭示、导出、审计查询共用同一校验函数；Python 不保留集合常量；
- **append-only**：码可禁用不删除，审计与申请 inputs 中的历史值仍可解析标签；
- 新增码由迁移播种，复用现有枚举维护入口。

### 8.5 自动分级打标（不做）

- 不做的原因：与 `pii.level` 形成第二真源；`sensitivity` 覆盖面更宽，自动派生会扩大可揭示目标与权限码集合。
- 替代动作（单列 P3 小项）：增加只读一致性报表/架构测试，列出「`sensitivity: restricted` 但无 `pii.level`」的字段，由人工在 YAML 补齐。分级结论永远只落 YAML。

### 8.6 P2 任务清单（按序）

| 序 | 任务 | 落点 | 完成定义 |
|---|---|---|---|
| P2-①-a | 策略匹配 + 候选池 + SLA 接入 | `pii_reveal_request_service`、复用 `approval_task_service` | 候选池来自策略；`due_at` 由 `sla_hours` 决定 |
| P2-①-b | fail-closed + 审计固化 | 同上 | 空池不可审批；outputs 固化策略快照；四眼保持 |
| P2-② | 参数定义 + 迁移 + 常量移除 | `v470__pii_policy_parameters.py`、`pii_access_audit`、`pii_reveal_grant` | 两个常量删除；缺参 503；架构测试拦截定义缺失 |
| P2-③ | 派生来源收敛 | `permission_sync_service.derive_object_permissions` | 新对象零迁移；默认不授权 |
| P3-① | 用途码字典化 | `enum_type` + 校验服务 | 满足启动条件再开工 |
| P3-② | 分级口径差异报表（替代自动打标） | 架构测试或只读报表 | 列出差异字段，人工补 YAML |