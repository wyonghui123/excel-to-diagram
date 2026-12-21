# Specification：主数据治理与集成融合契约（MDM-P0～P2）

> [EM-P1 边界注记 2026-12-18]（spec-masterdata-enterprise-followup-2026-12-18）：MDM-P0/P1 能力由该 spec EM-P0 推动首批 schema 采用；主数据分类/归属真源为 schema 顶层 `master_data_profile`（范围/词表在 `meta/config/masterdata_scope.yaml`）；原 FR-006 `MASTER_DATA_KEY_FIELDS` 迁移为 `master_data_profile.change_fields`（事件类型 `masterdata.changed.v1` / 载荷五键 / 幂等键不变，旧 `tax` 键修正为 `tax_code`）。

> 版本 v1.3（2026-11-22，D1–D4 拍板：回写 AC-MDM-22～26、§12 标记已决）。
> 版本 v1.2（2026-11-22，补 §8.1 任务分解、§8.2 测试矩阵、§8.3 上线顺序、§8.4 兼容性）。
> 版本 v1.1（2026-11-22，补 FR-8「业务对照与身份解析分层」、§4.9 单一事实审视与 `item_xref` 实现细化）。
> 版本 v1.0（2026-11-22，首次固化 R1–R7 与 C1–C4）。
> 前置研究：
> - [MDM 与集成融合（能力分解 M1–M8）](./industry-research-mdm-integration-fusion-2026-11-22.md)
> - [头部产品深挖（EBX/Stibo/IBM/Informatica/Semarchy/Profisee…）](./industry-research-mdm-vendors-deep-dive-2026-11-22.md)
> - [重点建议二次验证（R1–R7 / C1–C4 / L1–L8）](./industry-research-key-recommendations-validation-2026-11-22.md)
>
> 依赖：[跨实例协作路线图](./spec-cross-instance-roadmap-2026-11-22.md)（W2/W3 落地 `collab_identity_alias`、
> `integration_connection.mapping_profile`、分发与回执）。
>
> 本文只写**契约与验收**，不重复行业论证；不修改任何代码、不跑测试。

---

## 0. 实现契约摘要

```
身份层   ：uid（对象身份）/ business_key（业务身份：unique+lookup+primary）/ collab_identity_alias（外部身份）
           三处分工固定，禁止第四套「主数据 ID」
查重     ：强键 = resolve_unique_keys（命中阻断或需显式覆盖 + 审计）
           弱键 = 仅 schema 显式 lookup: true 的键（命中只提示）
           新增「新建前预览」端点；页面、导入、批量三条路径共用同一服务函数
字段主控 ：schema 顶层 mastered_by，强制 compose 顺序 + 逐层回退 + on_conflict
           未写 compose 的声明 = CI/lint 失败（等价隐式字段级合并）
码表     ：mapping_profile.lookups v2 —— "*" 通用 + 伙伴覆盖；具体优先；值域校验
水位     ：业务表 version + notification_deliveries(status=delivered) 联表推导
           不先增列、不先物化；change_events 无 doc_version，不作为水位来源
DQ       ：独立 YAML 声明 + 只读扫描作业；不复用 constraint_engine / record_validations
合并拆分 ：整单合并（P1），别名保留 + status=retired；不做字段级合并、不做信任分
新增表   ：0（别名表由 W3 落地；DQ 只落声明文件，不落表）
新迁移    ：P0/P1 均不需要；若后续物化水位再申请，编号从 v351 起（v346–v350 已被 W2/W3/W5 占用）
业务对照 ：item_xref 为真源；别名表只做只读解析投影；不新建客户/供应商两套对照表
不改      ：uid / exchangeable / MetaKey 语义 / constraint_engine 语义 / 现有导入契约 / 单跳边界
```

**契约落点速查**

| 能力 | 承载 | 波次 |
|---|---|---|
| 外部身份（crosswalk） | `collab_identity_alias`（W3，见 roadmap §3.1） | W3 |
| 查重预览 | `meta/core/master_data.py` + `/api/v1/<object_type>/duplicate-check` | MDM-P0 |
| 字段主控声明 | `meta/schemas/*.yaml` 顶层 `mastered_by`（新解析键） | MDM-P0 |
| 码表复合键 | `integration_connection.mapping_profile.lookups` v2 | W3 |
| 分发水位 | `meta/core/delivery_watermark.py`（只读推导） | MDM-P1 |
| 出站校验 | `meta/services/change_event_dispatcher.py` 前置校验 | MDM-P1 |
| DQ 声明与扫描 | `meta/quality/rules/*.yaml` + `meta/core/data_quality.py` | MDM-P1 |
| 客户/供应商物料对照 | `item_xref`（既有表）+ `alternative_keys` 声明 | MDM-P0 |

---

## 1. 范围与术语

| 术语 | 定义 | 本文落点 |
|---|---|---|
| 主数据 | 被多个业务对象/实例共享、需要统一口径的实体：物料、往来单位、组织、参考数据 | `items` / `party` / `uom` / `currency` |
| 业务身份 | 在**本实例内**唯一识别一条记录的业务键 | `MetaKey`（`alternative_keys`） |
| 外部身份 | 某命名空间（伙伴/原实例）下的别名 → 本地 uid | `collab_identity_alias` |
| crosswalk | 外部身份与本地对象的映射关系 | 同上（不另建表） |
| CDE | 关键数据字段（Critical Data Element），需声明主控方与合成顺序的字段 | `semantics.cde: true` |
| 字段主控 | 「该字段以某来源为准」的声明式规则（不是字段级合并） | `mastered_by` |
| 合成顺序 | 多个来源冲突时逐层回退的取值顺序（compose） | `mastered_by.compose` |
| 水位 | 某订阅方/连接「已成功同步到的最大业务版本」 | `delivery_watermark` |
| DQ 检查 | 批量/定时对既有数据做质量扫描，只报告不阻断写入 | `data_quality` |

**边界口径**：主数据能力只能挂在上述三处身份 + 两类声明（schema / 独立 YAML）上。任何新需求若无法归入，
必须先证明不可复用，再走评审——这是「不把 MDM 做成第二个平台」的硬约束。

---

## 2. 能力现状：复用与缺口

| 能力 | 现有承载 | 结论 |
|---|---|---|
| 对象/字段/关系建模 | `meta/schemas/*.yaml` + `MetaObject` | 复用 |
| 业务键与唯一性 | `MetaKey` + `business_key_resolver` + 唯一索引 | 复用，补预览 |
| 编码规则 | `key_template` + `number_sequence_engine` | 复用 |
| 扩展属性 / 分层回退 | `item_attribute_values`（L0/L2 + hybrid 人工覆盖） | 复用为先例 |
| 参考数据 | `enum` / `uom` / `currency` + `lookups` | 复用，升级 v2 |
| 变更事件 | `change_events` / `event_outbox` / `notification_deliveries` | 复用，补水位 |
| 外部身份 | `collab_identity_alias`（W3） | 复用 |
| 单据关系 | `doc_flow_edges` / `source_doc_no` | 复用（不在本 spec 扩表） |

**缺口（本文要解决的）**：

| # | 缺口 | 现状证据 | 本文对策 |
|---|---|---|---|
| G1 | 无「新建前查重预览」 | 保存时才有 `_validate_business_key_uniqueness`（`action_executor.py` L706–764） | FR-1 |
| G2 | 弱键（名称类）不参与提示 | `resolve_lookup_keys` 只服务按键反查 | FR-1 |
| G3 | 字段主控只有「来源」概念，无顺序 | 无 `mastered_by` 解析 | FR-2 |
| G4 | 码表无一维以上维度 | `mapping_profile` 规划为单层字典 | FR-3 |
| G5 | 水位无推导路径 | `change_events` 无 `doc_version` | FR-4 |
| G6 | DQ 规则无处声明 | `MetaField.data_quality_rules` 已声明但**无 loader / 无 consumer**（死字段） | FR-6 |
| G7 | 出站校验分散 | 校验散落在各业务动作 | FR-5 |

---

## 3. 数据模型

### 3.1 单一身份层（不新增表）

| 层 | 字段 | 唯一性 | 反查 | 说明 |
|---|---|---|---|---|
| 对象身份 | `uid` | 全局唯一 | 是 | 跨实例稳定标识，禁止改义 |
| 业务身份 | `alternative_keys[].fields` | `unique: true` | 仅 `lookup: true` | 强键 / 弱键同源 |
| 外部身份 | `collab_identity_alias.alias_normalized` | `(alias_type, scope, alias_normalized)` | 是 | 列定义见 roadmap §3.1，本文不重复 |

**解析规则（复用既有实现，不新写字段清单）**：

```python
from meta.core.business_key_resolver import (
    resolve_unique_keys,   # 强键：unique 组 + 支配消解（被更宽组包含的丢弃）
    resolve_lookup_keys,   # 弱键：仅 alternative_key 且 lookup: true
    group_db_columns,
)
```

- `business_key`（`semantics.business_key`）与 `conflict_key` 默认**不开放反查**（`lookup=False`）；
- 税号、外部码若要参与查重，必须在 schema 中声明为 `alternative_keys`（可 `unique: true`），
  **禁止在代码里维护「税号字段名列表」**；
- 别名解析只允许一层，禁止链式；解析不到返回 `unresolved`，不静默回落。

### 3.2 `mastered_by` 声明（schema 顶层，新增解析键）

在需要裁决的 schema 顶层新增（与既有 `defaults` / `computed` / `validations` 同构，都是元数据声明）：

```yaml
# meta/schemas/party.yaml（示例，不实际修改）
mastered_by:
  - field: legal_name
    source: SZ01                     # 主控实例码；"*" = 无单一主控，由 compose 决定
    compose: [source, most_recent, tiebreaker_keep_local]
    on_conflict: reject              # reject | accept_with_flag | manual
  - field: tax_id
    source: "*"
    compose: [most_recent]
    on_conflict: manual
```

**字段约定**：

| 键 | 必填 | 取值 | 校验 |
|---|---|---|---|
| `field` | 是 | 字段 id | 必须存在于 `MetaObject.fields`、非 virtual、有 `db_column`；否则 lint 失败 |
| `source` | 是 | 实例码或 `"*"` | `*` 时 `compose` 不得以 `source` 开头 |
| `compose` | **是** | 有序闭集 token（见下） | 非空；未知 token → lint 失败；缺失 = lint 失败 |
| `on_conflict` | 是 | `reject / accept_with_flag / manual` | 闭集 |

`compose` token 闭集（P0/P1）：

| token | 语义 | 阶段 |
|---|---|---|
| `source` | 报文来源实例 == 声明的 `source` 时取报文值，否则跳过 | P0 |
| `most_recent` | 比较业务 `updated_at`，较新者胜；相等则跳过 | P0 |
| `tiebreaker_keep_local` | 保留本地值（只做兜底，不产生新信息） | P0 |
| `most_frequent` | 已知副本中出现次数最多者胜 | P2（需标注数据） |

**CDE 约束**：只有显式标注 `semantics.cde: true` 的字段才允许出现在 `mastered_by`；
未标注的字段声明 → lint 失败（防止「所有字段都能单独裁决」退化成隐式字段级合并）。

**与既有先例的关系**：
- 人工覆盖沿用 `item_attribute_values` 的 hybrid 模式（人工值优先，重算不覆盖）；
- 单据类覆盖沿用 `vendor_invoice.match_status=overridden` + `override_reason / overridden_by / overridden_at`
  （[vendor_invoice.yaml](../../../meta/schemas/vendor_invoice.yaml) L1029 附近）。

### 3.3 `mapping_profile.lookups` v2（升级既有 JSON 列，不新增表）

`integration_connection.mapping_profile` 的 `lookups` 从一维字典升级为「概念 → 作用域 → 码表」：

```json
{
  "lookups": {
    "uom": {
      "*":   {"PCS": "piece", "KG": "kilogram"},
      "P01": {"PCS": "pcs", "_note": "伙伴专有别名，值域仍须在目标枚举内"}
    }
  }
}
```

| 规则 | 行为 |
|---|---|
| `"*"` 必须存在 | 缺失 → 保存连接时 400 `mapping_lookup_base_missing` |
| 伙伴条目覆盖 `"*"` | 同一源值按「伙伴 → `*`」顺序取，命中即停（具体优先） |
| 覆盖值必须落在目标对象的值域内 | 越界 → `mapping_lookup_miss`，拒绝落库 |
| 不得引入伙伴专有类型 | 覆盖值只改「码值」，不改「类型/枚举定义」 |
| 未知概念键 | 400 `mapping_lookup_unknown_concept`（概念必须来自目标对象字段 / 枚举） |

### 3.4 `data_quality` 独立声明（新目录，不落表）

存放于 `meta/quality/rules/*.yaml`：

```yaml
version: 1
rules:
  - id: party_name_required
    object: party
    severity: error           # error | warning | info
    check: required           # 闭集，见下
    field: name
  - id: item_uom_factor_positive
    object: item_uom_conversion
    severity: warning
    check: range
    field: factor
    params: {min: 0, exclusive_min: true}
```

> 注：示例字段以真实 schema 为准（`party.name` / `item_uom_conversion.factor`）；
> 早期草稿中的 `party.tax_id`、`item_uom_conversion.rate` 在 `meta/schemas/` 中不存在。

`check` 闭集（**不允许自由表达式 / 脚本**）：

| check | 参数 | 语义 |
|---|---|---|
| `required` | — | 非空率 = 100% 才算通过 |
| `unique` | `group`（可选） | 按 `group + field` 分组后值唯一 |
| `regex` | `pattern` | 值匹配正则 |
| `range` | `min / max / exclusive_*` | 数值区间 |
| `enum_membership` | `enum_type`（可选校验） | 值属于指定枚举 |
| `referential_exists` | `target_object / target_field` | 引用可解析（只读） |
| `not_null_rate` | `threshold` | 非空率 ≥ 阈值（warning 级） |
| `xref_snapshot_mismatch` | `item_field / partner_type / partner_type_field（可选，默认 partner_type）/ target_object / target_field / exempt（可选：field + values）` | 单据行快照值不在 `item_id + partner_type` 的对照值集合内；`exempt` 命中行豁免（AC-MDM-20，只报告不回写） |

**不复活死字段**：`MetaField.data_quality_rules` 虽在 `models.py` L747 声明，但无 loader / 无 consumer，
本文不使用它，避免出现「第二份 DQ 声明位置」。

### 3.5 `item_xref`：客户/供应商物料对照（既有载体，不新增表）

**定位**：客户料号 / 供应商料号 / 制造商件号的真源 = `item_xref`（表 `item_xrefs`，
唯一 `(item_id, partner_type, partner_id)`）。它既不是第二套 MDM 表，也不是别名表。

| 层次 | 承载 | 是否真源 | 说明 |
|---|---|---|---|
| 主数据对照 | `item_xref` | 是 | 物 × 伙伴类型 × 伙伴 → 伙伴件号 |
| 单据快照 | `sales_order_line.customer_item_code` / `purchase_order_line.supplier_item_code` | 否 | 存值不存引用，历史不回写 |
| 身份解析投影 | `collab_identity_alias`（可选） | 否 | 仅「伙伴码 + 件号 → uid」只读索引，可重建 |
| 业务对账 | `doc_flow_reconcile` 既有域 | — | MDM 不接管对账 |

**最小 schema 增补（单一事实，不改表结构）**：为让通用身份解析器识别既有唯一约束，
在 `item_xref` 声明 `alternative_keys`（物理唯一索引仍由 `indexes` 段声明；
`schema_generator` 已对 `declared_unique` 命中的组跳过，不会重复建索引）：

```yaml
alternative_keys:
  - id: item_partner_key
    fields: [item_id, partner_type, partner_id]
    unique: true
    primary: true
  - id: partner_part_no_key
    fields: [partner_type, partner_id, part_no]
    unique: false
    lookup: true
```

- `item_partner_key` 的字段组必须与 `indexes.idx_item_xref_unique` 完全一致（lint 强制），
  否则生成器会建出第二个名称不同的唯一索引；
- `partner_part_no_key` 是弱键/反查键：允许一码多物，反查返回多条时由 UI 消歧，不猜测；
- `primary: true` 可省略（`resolve_primary_key` 会回落到第一个 unique 组），保留只为显式表达；
- **不新增** `customer_item_xref` / `supplier_item_xref` 两张表；**不把** `part_no` 迁到别名表。

**基数决策**（决定是否需要迁移，不在本阶段改）：

| 业务基数 | 现有唯一索引 | 结论 |
|---|---|---|
| 一物 × 一伙伴 × 一料号（当前） | 可用 | 不改 |
| 一物 × 一伙伴 × 多料号 | **会冲突** | 唯一索引放宽到含 `part_no`（迁移从 v351 起），`alternative_keys` 同步 |
| 一码多物 | 可用（无反查唯一） | 反查返回多条，UI 消歧 |
| 多对多 | 可用 | `item_xref` 天然支持 |

**分发边界**：`item_xref` 当前无 `version`、无 `uid`、未声明 `exchangeable`，
因此**不参与**跨实例分发水位；需要分发时先补版本与交换声明，不在本阶段做。

---

## 4. 行为契约

### 4.1 FR-1 先查后建（R3 / C3）

**统一服务**（页面、导入、批量共用）：

```python
# meta/core/master_data.py
def check_duplicates(object_type, candidate: dict, *, exclude_id=None) -> DuplicateResult:
    """只读查重。强键来自 resolve_unique_keys，弱键来自 resolve_lookup_keys。"""
```

| 步骤 | 强键 | 弱键 |
|---|---|---|
| 键来源 | `resolve_unique_keys(meta_obj)` | `resolve_lookup_keys(meta_obj)` |
| 取数 | 组装 `db_column = ?` 查询，`LIMIT 2` | 同左 |
| 命中结果 | `decision = block` | `decision = warn` |
| 返回证据 | `uid / key_id / key_type=strong / 命中值` | 同左，`key_type=weak` |
| 覆盖 | 需 `override_reason`（写入审计）；否则 create 返回 409 | 不需覆盖，可直接创建 |

**关键约束**：

- 页面与导入**必须调用同一函数**：导入经 `manage_service.create → ActionExecutor._validate_business_key_uniqueness`
  已有强键阻断；新增预览只补充「提前提示 + 弱键 + 命中证据」，**不复制一套判定逻辑**；
- 预览端点只读：不写业务表、不发 `change_events`；
- 空值不参与键匹配（沿用现有「任一键字段为空则跳过该组」的口径）；
- 命中多条时返回 `decision=block` + `hits` 全量（最多 10 条），不猜测「哪条是对的」。

### 4.2 FR-2 字段主控与合成顺序（R2 / C4）

**裁决单元**：整单（能按字段裁决的只有 `mastered_by` 显式声明的 CDE）。

```text
for each field in object.mastered_by:
    for token in compose:                      # 严格按声明顺序
        value = try(token)                     # 命中即停，不再看后续
        if value is resolved: apply(value); break
    if not resolved:
        apply(on_conflict)                     # reject → 整单 disputed；accept_with_flag → 落值+标记；manual → 人工队列
```

| token 实现 | 伪代码 |
|---|---|
| `source` | `if payload.origin_instance_code == decl.source: return payload[field]` |
| `most_recent` | `if payload.updated_at > local.updated_at: return payload[field]` |
| `tiebreaker_keep_local` | `return local[field]`（显式兜底，不写「最后写入者胜」） |
| `most_frequent`（P2） | 统计已知副本次数，最多者胜；平票 → 继续下一 token |

**禁止**：
- 未声明 `compose` 的 `mastered_by` 不允许进主干（lint 失败）；
- 代码内不得出现字段名清单或「默认合成顺序」；
- 重算不得覆盖人工覆盖值（复用 hybrid 语义）。

### 4.3 FR-3 码表复合键（R6）

见 §3.3。解析顺序固定为「伙伴作用域 → `*`」，命中即停；两者都未命中 → `mapping_lookup_miss`，
不静默透传原值。保存连接时做静态校验（`*` 存在、概念存在、覆盖值在值域内），运行时不重复校验类型。

### 4.4 FR-4 分发作业与水位（R5 / C1）

**水位定义**：给定 `(object_type, connection_id)`，
**水位 = 该连接已成功投递（`status='delivered'`）的记录中，业务表 `version` 的最大值**。

**为什么不能从投递表直接聚合**：`notification_deliveries` 无 `doc_version` 列
（`change_events` 也只有 `origin_instance_code`，无版本），必须回联业务表的 `version`。

**推导路径 A（P1 采用，零 DDL）**：

```python
# meta/core/delivery_watermark.py
def resolve_watermark(object_type: str, connection_id: int) -> WatermarkResult:
    """
    1. meta_obj = registry.get(object_type)；取 table_name 与 version 列（默认 version）
    2. SELECT d.source_id, b.version
         FROM notification_deliveries d
         JOIN <table_name> b ON b.id = d.source_id
        WHERE d.status = 'delivered'
          AND d.direction = 'outbound'
          AND d.source_type = ?
          AND d.connection_id = ?
    3. synced_version = max(version)；blocking = 业务表中 version > synced_version 的行
    """
```

返回结构：`{object_type, connection_id, synced_version, last_delivered_at, blocking_count, blocking_ids[]}`。

| 口径 | 规定 |
|---|---|
| 水位前进条件 | 该版本**投递成功**（`delivered`）才计入；`pending/sending/failed/dead/skipped` 一律不计 |
| 更高版本未投递 | 记为 `blocking`，水位停在已成功版本，不「跳过」 |
| 失败重跑 | 复用既有 `notification_deliveries` 重试入口，按行重跑；重跑成功前水位不动 |
| 历史中间版本 | 路径 A 只能证明「当前版本是否成功投递」，不能还原已被覆盖的中间版本；对账口径按「已成功投递的最新版本」 |
| 物化 | 先不物化；查询成为瓶颈时再评审物化视图或 `v351+` 增列 |

**明确不做**：不用 `change_events` 推导水位；不在本阶段给 `change_events` 增 `doc_version`。

### 4.5 FR-5 校验先于分发（R7）

出站统一校验器（一个声明、两个消费者：保存 / 出站）：

| 消费者 | 时机 | 失败后果 |
|---|---|---|
| 保存 | 写库前（既有 `constraint_engine` / `record_validations`） | 阻断事务 |
| 出站 | `change_event_dispatcher` 投递前 | 不生成投递行；对象进入 `disputed`，留证据 |

- 出站校验复用**同一份**声明（schema 约束 + DQ 中 `severity=error` 的规则），不新建规则库；
- 校验不通过 → `disputed` + 异常事件；**无强制绕过入口**（人工处置走既有争议流程）；
- 校验只读，不修改业务数据。

### 4.6 FR-6 DQ 扫描（R4 / C2）

| 项 | 规定 |
|---|---|
| 声明 | `meta/quality/rules/*.yaml`，闭集 `check` |
| 执行 | `python -m meta.tools.dq_scan --object party`（只读） |
| 输出 | `{rule_id, object, scanned, failed, samples[<=5], severity, run_at}` |
| 落库 | **不落表**；报告写文件（`meta/exports/dq/`）并可选告警 |
| 幂等 | 同一数据连跑 3 次结果一致；业务表行数不变 |
| 与保存约束的区别 | `constraint_engine` 只在保存时阻断；DQ 只扫描/报告，不阻断 |

### 4.7 FR-7 合并 / 拆分（P1，整单）

| 步骤 | 规定 |
|---|---|
| 触发 | 人工发起 + 审批（复用既有审批框架，不新建流程引擎） |
| 合并对象 | 整单合并：主记录保留，被合并方 `status=retired` |
| 别名 | 被合并方 uid **保留为 `uid_alias`**，反查指向主记录 |
| 历史单据 | 不改历史行；引用通过别名反查不断链 |
| 拆分（unmerge） | 反向恢复 `retired → active`；已发生引用不回滚 |

### 4.8 FR-8 业务对照与身份解析分层

| 问题 | 结论 |
|---|---|
| 客户/供应商物料对照由谁承载 | `item_xref`（业务表，真源） |
| MDM 提供什么 | 查重/唯一性、字段主控、码表、水位（若可分发）、DQ、可选解析投影 |
| 别名表能否承载对照 | 不能：唯一键是「一码 → 一 uid」，表达不了一物多码 / 一码多物 / 多对多，且无 `partner_type`/备注等业务字段 |
| 单据行料号是否回写对照表 | 不回写；单据行是快照（既有口径） |

**数据流（三条入口，同一实现）**：

```text
页面录入 / Excel 导入 / 伙伴报文
        │
        ▼
check_duplicates(object_type='item_xref', candidate)   # 只读，通用
        │  strong: item_partner_key / weak: partner_part_no_key
        ▼
manage_service.create/update → ActionExecutor            # 物理唯一索引兜底
        │
        ▼
（可选）write_alias_projection(...)                      # 仅当需要跨实例解析
```

- 三条入口都调用同一个 `check_duplicates`，不写 `item_xref` 专用分支；
- 别名投影**按需懒写**，不双写业务字段；真源变更时以 `item_xref` 为准刷新或标记失效；
- 未声明 `lookup: true` 的键不允许反查（沿用 `resolve_lookup_keys` 口径）。

**「客户物料对账」口径**（只报告，不修改业务表）：

| 检查 | 规则类型 | 说明 |
|---|---|---|
| 销售行 `customer_item_code` 能否在 `item_xref` 找到对应 | DQ `referential_exists` | 未过账行告警；已过账行按历史快照豁免 |
| 销售行快照值 ≠ 当前 `item_xref.part_no` | DQ `xref_snapshot_mismatch` | 仅报告，不回写；区分「历史快照」与「录错」 |
| 采购行 `supplier_item_code` 同上 | 同一规则，`partner_type=vendor` | 与销售行共用实现 |

业务差异（数量/金额/账期）仍走既有对账域，不因 MDM 而复制一套对账引擎。

### 4.9 单一事实与元数据驱动审视

**必须消除的「第二份事实」**：

| # | 冲突点 | 现状 | 收敛方式 |
|---|---|---|---|
| 1 | `item_xref` 唯一性有两处表达 | 只有 `indexes`，`resolve_unique_keys` 读不到 → 查重对 `item_xref` 失效 | 补 `alternative_keys`；lint 校验「声明组 = 唯一索引组」 |
| 2 | 查重逻辑两份 | 保存有 `_validate_business_key_uniqueness`，导入复用；预览若另写会分叉 | 抽 `check_duplicates`，三入口共用 |
| 3 | 对照真源 vs 别名投影 | 若双写会分叉 | 真源 `item_xref`；投影只读、懒写、可重建 |
| 4 | 单据快照 vs 对照 | 快照天然与当前对照不同 | 明确快照不是第二事实源；只读核对、不回写 |
| 5 | 水位来源 | `change_events` 无 `doc_version` | 只用业务 `version` + `delivered` |
| 6 | DQ vs 保存约束 | 语义不同 | 分轨，不合并 |
| 7 | DQ 声明位置 | `MetaField.data_quality_rules` 是死字段 | 不复活；只认 `meta/quality/rules/*.yaml` |
| 8 | 映射码表 vs 枚举 | `enum` 已是真源 | `lookups` 只做伙伴覆盖，不复制枚举定义 |

**元数据驱动的硬性落点**（不做这些，声明就是死声明）：

| 项 | 必须读取的位置 | 校验 |
|---|---|---|
| `mastered_by` | `yaml_loader.parse_meta_object` → `MetaObject.mastered_by` | `declaration_schema._BO_KEYS` 加键；lint 校验字段存在 / CDE / compose |
| `data_quality` | 独立 loader（不进 `parse_meta_object`） | 闭集 `check`；`meta/quality/rules/*.yaml` |
| `alternative_keys` | 已有 `parse_alternative_keys` | 已有 lint；新增「与唯一索引组一致」校验 |
| `lookups` v2 | `collab_mapping` 读取 `mapping_profile` | 概念 / 基础项 / 值域校验 |

**通用复用规范（代码评审硬约束）**：

```python
# 能力一律以 object_type 参数化，禁止对象/字段白名单
check_duplicates(object_type: str, candidate: dict, *, exclude_id=None) -> DuplicateResult
resolve_field_conflicts(object_type: str, local: dict, incoming: dict, origin_instance: str) -> ConflictResult
resolve_watermark(object_type: str, connection_id: int) -> WatermarkResult
scan_data_quality(object_type: str | None = None) -> DqReport
```

- 所有能力只通过 `registry.get(object_type)` 取元数据；
- 代码中不允许出现 `== 'item_xref'` 或字段名列表；
- 每个声明键必须有 consumer，否则 lint 失败（对齐 `declaration_schema` 的「有外部消费者」原则）。

**实现细化（关键函数）**：

```python
# meta/core/master_data.py
@dataclass
class DuplicateHit:
    object_id: int
    uid: str | None           # 无 uid 的对象为空，并标 uid_available=false
    key_id: str
    key_type: str             # strong | weak
    values: dict

@dataclass
class DuplicateResult:
    decision: str             # block | warn | clear
    hits: list[DuplicateHit]

def check_duplicates(object_type, candidate, *, exclude_id=None):
    meta = registry.get(object_type)
    for group in resolve_unique_keys(meta):        # 强键
        hit = _query_by_group(meta, group, candidate, exclude_id)
        if hit:
            return DuplicateResult("block", hit)
    for group in resolve_lookup_keys(meta):        # 弱键
        hit = _query_by_group(meta, group, candidate, exclude_id)
        if hit:
            return DuplicateResult("warn", hit)
    return DuplicateResult("clear", [])
```

- `_query_by_group` 用 `group_db_columns` 取列、拼 `AND`、`LIMIT 10`；任一键字段为空则跳过整组；
- 强键命中返回 `block`；`override_reason` 只在 create 时由调用方传入，预览端点不放行；
- 命中证据必须带 `object_id` 与 `uid`（若对象有 uid），便于页面直接跳转。

**水位通用化的降级**：

```python
def resolve_watermark(object_type, connection_id):
    meta = registry.get(object_type)
    version_field = _version_field(meta)      # document.version_field 或默认 "version"
    if not version_field or version_field not in {f.id for f in meta.fields}:
        return WatermarkResult(status="version_unsupported")
    ...
```

`item_xref` 无 `version` → 返回 `version_unsupported`，不报错、不伪造水位。

---

## 5. 接口

| 方法 | 路径 | 语义 | 权限 |
|---|---|---|---|
| POST | `/api/v2/bo/<object_type>/duplicate-check` | 只读查重预览，返回 `decision` + `hits` | `crud_read` |
| GET | `/api/v2/master-data/watermark` | `?object_type=&connection_id=` 查询水位 | `crud_read` |
| GET | `/api/v2/master-data/watermark/export` | 导出 CSV（水位 + blocking） | `crud_read` |
| GET | `/api/v2/master-data/dq/report` | 最近一次 DQ 报告（文件投影） | `crud_read` |
| POST | `/api/v2/master-data/dq/scan` | 触发只读扫描（`object` / `rule_id` 可选） | 管理员 |

> 客户/供应商料号反查**不新增端点**：`item_xref` 声明 `alternative_keys` 后，
> 直接复用既有 `GET /api/v2/bo/<object_type>/lookup`；复合键按逗号传值，
> 如 `?key=partner_part_no_key&value=customer,P01,ABC-001`。

**`duplicate-check` 请求 / 响应**：

```json
// 请求
{"legal_name": "深圳市示例科技有限公司", "tax_id": "91440300XXXXXXXXXX"}

// 强键命中
{"decision": "block",
 "hits": [{"uid": "01J...", "key_type": "strong", "key_id": "tax_id_key",
           "values": {"tax_id": "91440300XXXXXXXXXX"}}]}

// 弱键命中
{"decision": "warn",
 "hits": [{"uid": "01J...", "key_type": "weak", "key_id": "name_lookup",
           "values": {"legal_name": "深圳市示例科技有限公司"}}]}

// 无命中
{"decision": "clear", "hits": []}
```

错误码（沿用既有 `_response_contract`）：

| 场景 | HTTP | error_code |
|---|---|---|
| 对象不存在 | 404 | `object_not_found` |
| 键字段不在 `MetaObject` | 400 | `duplicate_field_unknown` |
| 强键命中且未提供 `override_reason` 仍尝试创建 | 409 | `duplicate_strong_key` |
| 码表概念/基础项缺失 | 400 | `mapping_lookup_base_missing` / `mapping_lookup_unknown_concept` |
| 码表值越界 | 422 | `mapping_lookup_miss` |

---

## 6. 配置与默认值

| 配置 | 默认值 | 可覆盖 | 说明 |
|---|---|---|---|
| 强键命中动作 | `block` | 否 | 覆盖需 `override_reason` + 审计 |
| 弱键命中动作 | `warn` | 否 | 可继续创建 |
| `mastered_by.compose` | **无默认，强制显式** | 否 | 未声明 = lint 失败（默认建议，待确认） |
| `on_conflict` | `reject` | schema 内声明 | 保守优先 |
| 水位路径 | A（联表推导） | 否（P1） | 物化需评审 |
| DQ 扫描频率 | 每日一次 | 定时任务 | 只读 |
| DQ `samples` 上限 | 5 | 规则内覆盖 | 避免报告膨胀 |
| 别名解析深度 | 1 层 | 否 | 禁止链式 |

---

## 7. 验收标准

| ID | 可观测断言 |
|---|---|
| AC-MDM-01 | 强键（`resolve_unique_keys`）预览命中 → 返回 `decision=block`、`hits[].uid` 非空、业务表零新增 |
| AC-MDM-02 | 弱键（`lookup: true`）命中 → `decision=warn`，仍可创建成功 |
| AC-MDM-03 | 同一批数据分别走页面与导入，强键判定结果完全一致（命中键组、uid、decision 均相同） |
| AC-MDM-04 | 强键覆盖无 `override_reason` → 409 `duplicate_strong_key`；带 reason → 创建成功且审计可查 |
| AC-MDM-05 | `mastered_by` 缺 `compose` → lint/CI 失败；写未知 token → 失败；声明非 CDE 字段 → 失败 |
| AC-MDM-06 | compose 逐层回退：`source` 不匹配 → `most_recent` 较新胜 → 仍相等 → `tiebreaker_keep_local`；全失败按 `on_conflict` |
| AC-MDM-07 | 人工覆盖后再触发重算 → 值不变；清除覆盖标记后 → 按 compose 重新裁决 |
| AC-MDM-08 | 水位 = 该连接 `delivered` 记录的最大业务 `version`；存在更高未投递版本时 `blocking_count>0` 且水位不前进 |
| AC-MDM-09 | `failed/dead` 投递行可单独重跑；重跑成功前水位不变；成功后水位前进到对应版本 |
| AC-MDM-10 | `lookups` v2：伙伴条目覆盖 `"*"`；`"*"` 缺失 → 400；伙伴覆盖引入未知值 → `mapping_lookup_miss` |
| AC-MDM-11 | DQ 扫描连跑 3 次结果一致；业务表行数前后相同；只产出报告文件 |
| AC-MDM-12 | DQ 使用自由表达式 / 脚本 → 加载失败；仅接受闭集 `check` |
| AC-MDM-13 | 合并后：被合并方 `retired`、`uid_alias` 保留、原 uid 可反查主记录、历史单据引用不断链 |
| AC-MDM-14 | 代码中不存在对象白名单 / 字段白名单（`grep` 无硬编码清单）；所有键来自元数据解析 |
| AC-MDM-15 | 出站校验不通过 → 不生成投递行、对象 `disputed`、异常事件可查；无绕过入口 |
| AC-MDM-16 | `change_events` 未被用于水位推导；`notification_deliveries` 未新增版本列（P1 范围内） |
| AC-MDM-17 | `item_xref` 声明 `alternative_keys` 后，`resolve_unique_keys` 能解析出 `(item_id, partner_type, partner_id)`；与 `idx_item_xref_unique` 字段组一致，生成器不新建第二个唯一索引 |
| AC-MDM-18 | 客户/供应商料号**未**写入 `collab_identity_alias`；别名表无 `part_no`/`partner_type` 等业务字段，仅存在 `external_ref`/`uid_alias` 解析行为 |
| AC-MDM-19 | 页面、导入、报文三条入口调用同一 `check_duplicates`，同数据判定一致；代码中无 `item_xref` 专用分支或专用 API |
| AC-MDM-20 | 单据行快照与当前 `item_xref` 不一致时，只产生 DQ 报告，业务表零修改；已过账行按历史快照豁免 |
| AC-MDM-21 | 无 `version` 的对象请求水位 → 返回 `version_unsupported`，不报错、不伪造水位 |
| AC-MDM-22 | 强键命中且键组内任一字段 `semantics.cde: true` → `level=legal`、`overridable=false`；非 CDE 强键 → `level=external`、`overridable=true`；弱键 → `level=weak`、`overridable=true` |
| AC-MDM-23 | 伙伴外部码（`external`）命中时，P0 只允许「关联已有记录」（复用命中 `uid`），不允许新建重复；`legal` 命中无任何覆盖入口；`weak` 命中仅提示，不阻断创建 |
| AC-MDM-24 | 查重响应固定含 `decision / level / overridable / override_permission / hits[].level`；`overridable=false` 时 `override_permission=null`，不得让前端推测 |
| AC-MDM-25 | 水位为只读函数推导，不新增列、不物化；仅当对象行数 > 100 万或 P95 > 500ms 才评审窄 checkpoint 表（P1 决策记录留档） |
| AC-MDM-26 | `mastered_by.compose` 必须显式声明：运行时无默认顺序；脚手架把默认值写入 YAML 供 review，缺失即 lint 失败 |

---

## 8. 实施落点

| # | 文件 | 动作 |
|---|---|---|
| 1 | `meta/core/master_data.py` | 新建：`check_duplicates`（复用 `resolve_unique_keys` / `resolve_lookup_keys`） |
| 2 | `meta/api/bo_api.py` | 新增 `POST /<object_type>/duplicate-check`（只读） |
| 3 | `meta/core/models.py` + `meta/core/yaml_loader.py` | 新增 `MetaObject.mastered_by` 解析（与 `defaults` / `computed` 同构） |
| 4 | `meta/tools/lint_metamodel.py` | 校验 `mastered_by`：字段存在、CDE、compose 非空、token 闭集、`source="*"` 约束 |
| 5 | `meta/core/collab_mapping.py` | `lookups` v2：基础项必存、伙伴覆盖、值域校验（W3 落地时同步） |
| 6 | `meta/core/delivery_watermark.py` | 新建：水位推导（只读，零 DDL） |
| 7 | `meta/api/master_data_api.py` | 新建：watermark / export / dq report / dq scan |
| 8 | `meta/services/change_event_dispatcher.py` | 投递前置校验：不达标 → `disputed`，不生成投递行 |
| 9 | `meta/core/data_quality.py` | 新建：YAML 加载 + 闭集检查器 + 报告输出 |
| 10 | `meta/quality/rules/*.yaml` | 新建目录：DQ 声明（首批 `party` / `item_uom_conversion`） |
| 11 | `meta/core/collab_receiver.py` | 按 `mastered_by` 裁决（整单 + 字段主控），复用 hybrid 覆盖先例 |
| 12 | 测试 | `test_master_data_duplicate.py`、`test_mastered_by.py`、`test_delivery_watermark.py`、`test_data_quality.py`、`test_mapping_lookups_v2.py` |
| 13 | `meta/schemas/item_xref.yaml` | 补 `alternative_keys`（`item_partner_key` unique/primary、`partner_part_no_key` lookup），与既有唯一索引组一致；不新增表、不改物理结构 |
| 14 | `meta/core/declaration_schema.py` | `_BO_KEYS` 增 `mastered_by` / `data_quality`；`KNOWN_KEYS` 增对应块级键定义（否则 lint 视为未知声明） |
| 15 | `meta/tools/lint_metamodel.py` | 新增：`mastered_by` 校验（字段存在 / CDE / compose 闭集 / `source="*"` 约束）+「alternative_keys 组 = 唯一索引组」+「声明键必须有 consumer」 |
| 16 | `meta/core/schema_generator.py` | 复用既有 `declared_unique` 抑制逻辑，不改行为；回归验证 `item_xref` 不产生重复唯一索引 |

> 测试唯一入口：`python d:\filework\test.py --single <path>`（禁 pytest）。
> 迁移号：本 spec P0/P1 **不新增迁移**；若后续物化水位，申请号从 `v351` 起
> （`v346/v347` = W2，`v348/v349` = W3，`v350` = W5，均已被 roadmap 占用）。

### 8.1 任务分解（MDM-P0）

| ID | 任务 | 依赖 | 落点 | DoD（对应 AC） |
|---|---|---|---|---|
| T01 | 声明白名单登记 | — | `declaration_schema._BO_KEYS` / `KNOWN_KEYS` | `mastered_by` / `data_quality` 不再是「未知声明」；lint 通过 |
| T02 | `mastered_by` 解析 | T01 | `yaml_loader.parse_meta_object` + `MetaObject.mastered_by` | 加载 schema 后声明可见；无声明对象字段为空（AC-MDM-05） |
| T03 | lint 校验 | T02 | `meta/tools/lint_metamodel.py` | 缺 compose / 未知 token / 非 CDE / `source="*"` 违规均失败（AC-MDM-05/06） |
| T04 | 通用查重服务 | — | `meta/core/master_data.py` | 强键 block、弱键 warn、空值跳过、`LIMIT 10`（AC-MDM-01/02） |
| T05 | 预览端点 | T04 | `meta/api/bo_api.py` | `POST /<object_type>/duplicate-check` 只读、无写入（AC-MDM-01/03） |
| T06 | `item_xref` 身份声明 | T01 | `meta/schemas/item_xref.yaml` | `resolve_unique_keys` 可解析 `(item_id, partner_type, partner_id)`；生成器不重复建索引（AC-MDM-17） |
| T07 | 码表 v2 校验 | W3 | `meta/core/collab_mapping.py` | `"*"` 必备、伙伴覆盖、值域校验（AC-MDM-10） |
| T08 | 测试 | T02–T07 | `tests/...`（见 §8.2） | 相关测试全绿；`--failed` 复跑通过 |
| T09 | 文档回写 | T08 | roadmap / spec-w1 | 声明键、端点、兼容策略同步到实施文档 |

**依赖图**：

```text
T01 ──> T02 ──> T03
 │
 └────> T06 ──> T03（一致性校验）
T04 ──> T05
T07（W3 并行，不阻塞 P0 主干）
T02..T07 ──> T08 ──> T09
```

**关键顺序**：T01/T06 必须先于 T03（否则 lint 无键可校验）；T04 可独立先行；T05 在 T04 之后；
T07 与 W3 同步，不纳入 P0 完成条件。

### 8.2 测试矩阵

| AC | 测试文件 | 关键断言 |
|---|---|---|
| AC-MDM-01/02/03 | `meta/tests/test_duplicate_check_api.py` | 强键 block、弱键 warn、无命中 clear、零写入 |
| AC-MDM-04 | 同上 | 无 `override_reason` → 409；有 reason → 成功 + 审计 |
| AC-MDM-05/06 | `meta/tests/test_master_data.py` | 声明解析、compose 回退、lint 失败用例 |
| AC-MDM-07 | 同上 | 人工覆盖后重算不改值（hybrid 先例） |
| AC-MDM-10 | `tests/core/test_mapping_lookups_v2.py` | `"*"` 缺失 400、伙伴覆盖生效、越界 `mapping_lookup_miss` |
| AC-MDM-11/12 | `tests/core/test_data_quality.py`（P1） | 三次一致、零写入、自由表达式拒绝 |
| AC-MDM-13 | `tests/meta/test_merge_alias.py`（P1） | retired + 别名反查 + 历史不断链 |
| AC-MDM-14 | `tests/meta/test_declaration_guard.py` | grep/白名单断言：无对象/字段硬编码 |
| AC-MDM-15 | `tests/core/test_dispatcher_validation.py`（P1） | 不达标不生成投递行 |
| AC-MDM-17 | `tests/meta/test_item_xref_keys.py` | 声明组 = 唯一索引组；无重复索引 |
| AC-MDM-18/19 | `tests/core/test_identity_layering.py` | 别名表无业务字段；三入口同函数 |
| AC-MDM-20 | `tests/api/test_xref_snapshot_dq.py`（P1） | 只报告、零回写、已过账豁免 |
| AC-MDM-21 | `tests/core/test_delivery_watermark.py`（P1） | 无 version → `version_unsupported` |
| AC-MDM-22/24 | `meta/tests/test_master_data.py` + `test_duplicate_check_api.py` | legal/external/weak 分级、`overridable`、`override_permission` |
| AC-MDM-23 | `meta/tests/test_duplicate_check_api.py` | `legal` 不可覆盖、`external` 关联已有、`weak` 仅提示 |
| AC-MDM-25/26 | 设计约束（P1 决策记录 / lint） | 不物化、compose 强制显式 |

> 测试唯一入口：`python d:\filework\test.py --single <path>`；`--all` 后必须再跑 `--failed` 确认。

### 8.3 上线顺序与回滚

| 步 | 动作 | 行为变化 | 回滚 |
|---|---|---|---|
| 1 | T01 声明白名单 | 无 | 删除白名单键 |
| 2 | T06 `item_xref` 身份声明 | 查重开始识别 `item_xref` 强键 | 删除 `alternative_keys`，回到「仅保存时索引兜底」 |
| 3 | T02/T03 解析 + lint | CI 拦截非法声明 | 回退 lint 规则 |
| 4 | T04/T05 查重服务 + 端点 | 新增只读能力；写入路径不变 | 下线端点，服务无副作用 |
| 5 | T07 码表 v2（W3） | 连接保存校验变严 | 保留 v1 读取路径 |

**关键原则**：每一步都可单独回滚；P0 不改物理表结构，不新增迁移。

### 8.4 兼容性与灰度

| 场景 | 行为 |
|---|---|
| 对象无 `mastered_by` | 行为完全不变（不做任何裁决） |
| 前端尚未接入 `duplicate-check` | 保存时强键阻断照旧，无功能缺失 |
| `item_xref` 未声明 `alternative_keys` 前 | 查重返回 `clear`（与现状一致，不误伤） |
| 存量 `mapping_profile.lookups` 为一维字典 | **读取时视为 `"*"`**（兼容 v1）；写回时升级为 v2；切 v2 后缺 `"*"` 才 400 |
| 无 `version` 的对象请求水位 | `version_unsupported`，不报错 |
| 别名表未建（W3 前） | 解析投影不可用，业务主流程不受影响 |

---

## 9. 分阶段

| 期 | 内容 | 新增表 | 前置 |
|---|---|---|---|
| **MDM-P0**（并入 W3） | 查重预览端点 + 弱键提示 + `mastered_by` 声明与 lint + 别名复用 | 0（别名表由 W3） | W2 |
| **MDM-P1**（W6 后） | 水位推导 + 失败行重跑 + 出站统一校验 + DQ 独立声明与扫描 + 整单合并 | 0 | MDM-P0、W6 |
| **MDM-P2**（评审后） | `most_frequent` 合成、模糊/概率匹配（旁路）、stewardship 队列 | 视评审 | P1 + 标注数据 |

依赖关系：

```
W2 别名/映射基础 ──> MDM-P0（查重 + mastered_by + lookups v2）
                              │
W6 分发稳定 ──────────────> MDM-P1（水位 + 出站校验 + DQ + 合并）
                              │
标注数据 ≥ 1 万条 ────────> MDM-P2（模糊匹配 / 队列）
```

---

## 10. 明确不做

- 不做集中式 MDM hub（主数据不经中心实例存储转发）。
- 不做字段级自动合并 / 信任分模型 / survivorship 评分。
- 不做通用层级视图引擎（Oracle EDM 式替代层级）。
- 不做独立 RDM 模块（码表走 `enum` + `lookups`）。
- 不做血缘图 / 数据目录。
- 不做模糊匹配进核心链路（只能旁路，P2 起评）。
- 不新建「主数据 ID」体系（禁止第四套 ID）。
- 不给 `change_events` 增 `doc_version`（P1 不采用路径 B）。
- 不用 `MetaField.data_quality_rules`（死字段不复活）。
- 不做 DQ 自由表达式 / 脚本。
- 不新建 `customer_item_xref` / `supplier_item_xref` 两套对照表（`item_xref` 已统一）。
- 不把客户/供应商料号迁入 `collab_identity_alias`（仅允许只读解析投影）。
- 不把单据行料号快照回写对照表。
- 不由 MDM 接管客户/供应商业务对账（仍走既有对账域）。

---

## 11. 风险与对策

| 风险 | 对策 |
|---|---|
| 把 MDM 做成第二个平台 | 能力只能挂在 uid / business_key / alias + 两类声明；新增表需证明不可复用 |
| 「先查后建」变成阻塞 | 只有强键阻断；弱键仅提示；覆盖留痕可审计 |
| 隐式字段级合并 | `compose` 强制显式 + lint 失败；无默认顺序 |
| 合并破坏历史单据 | 只改别名与状态，不改历史行；历史读快照 |
| 字段主控声明漂移 | 声明进 schema + CI 校验；代码不维护第二份清单 |
| DQ 规则散落 | 只允许 `meta/quality/rules/*.yaml`；闭集 check；禁止写死在服务里 |
| 水位被误解为「已尝试版本」 | 口径固定为「已成功投递的最新版本」；blocking 单独暴露 |
| 码表覆盖引入脏值 | 保存时值域校验 + 运行时 `mapping_lookup_miss` |
| 匹配引擎过早引入 | P2 起评，前置 ≥ 1 万条真实主数据 + 标注样本 |
| `item_xref` 唯一索引与 `alternative_keys` 不一致 | 查重失效或重复建索引 → lint 强制两组一致 |
| 一物多码需求未确认 | 先用 `partner_part_no_key` 弱键提示；确认需求后再迁移唯一索引 |
| 别名投影与 `item_xref` 双写分叉 | 投影只读、懒写、可重建；投影表不存业务字段 |

---

## 12. 待决问题（已拍板 2026-11-22）

> 行业证据与决策建议见 [industry-research-pending-decisions-2026-11-22.md](./industry-research-pending-decisions-2026-11-22.md)。
> 四项决策已确认并回写到 AC-MDM-22～26，代码落点见 §8.1。

| 编号 | 决策（已拍板） | 对应 AC |
|---|---|---|
| D1 | 查重按标识分级：法定标识（`unique + cde`，如税号）硬阻断且不可覆盖；伙伴外部码阻断但可「关联已有记录」（不新建重复）；名称类弱键只提示 | AC-22 / AC-23 / AC-24 |
| D2 | 水位先做只读函数推导，不新增列、不物化；仅 >100 万行或 P95 >500ms 才评审窄 checkpoint 表（迁移 v351+） | AC-25 |
| D3 | `compose` 运行时强制显式，缺 `compose` 即 lint 失败；脚手架把默认值写进 YAML 供 review，不在运行时兜底 | AC-26 / AC-05 |
| D4 | `item_xref` P0 保持 1:1 + 弱键提示；P1 迁移 v351+ 放宽为含 `part_no_normalized`，且先加 `primary/priority` | AC-17 / AC-23 |

其余已确认口径：

| 问题 | 结论 |
|---|---|
| DQ 规则放 schema 还是独立 YAML | 独立 YAML（`meta/quality/rules/`），稳定后再评估迁入 |
| 合并是否审批 | 需要，复用既有审批框架 |
| P2 是否引入 LLM 匹配 | 不默认引入，需单独评审 |
| 主控方声明粒度 | 对象级 + 字段级两层；字段级仅 `cde: true` |
| `item_xref` 是否支持「一物 × 一伙伴 × 多料号」 | 当前唯一索引不支持。P0 先不改，用弱键提示；P1 迁移 v351+ 放宽为 `(item_id, partner_type, partner_id, part_no_normalized)`，并**先加 `primary/priority` 供自动解析**（见研究 §5） |

---

## 14. MDM-P1 整单合并实施方案（FR-7，已实施）

> **状态：已批准并实施（2026-11-22，方案 A）。** 实施记录见 `tasks-mdm-p1-merge-2026-11-22.md`。
> 实现说明：物理 `status` 列受既有 CHECK 闭集约束（`parties: active/inactive`；
> `items: draft/active/frozen/inactive`），**不含 `retired`**。合并时落 `inactive`，
> 由 `collab_identity_alias` 的 `uid_alias` 行表达 `retired` 语义（`effective_status`），
> 审批回执返回 `new_status='retired'`；不重建业务表、不改 CHECK。

### 14.1 阻塞点（已核实）

FR-7 要求「被合并方 `status=retired` + 原 uid 作为 `uid_alias` 反查主记录」。当前仓库：

| 检查 | 事实 |
|---|---|
| `meta/schemas/collab_identity_alias.yaml` | 不存在（W3 未落地；仅 `collab_inbound_hold.yaml` 已落） |
| `meta/core/collab_identity.py` | 不存在 |
| `parties` / `items` 的 `uid_alias` / `merged_into` 列 | 不存在 |
| `uid` 物理列 | 已存在（`generated_schema.sql` 含 `uid TEXT(40)`） |
| 既有审批框架 | `tasks(type='approval')` + `decision_effect` + BO Action 注册，可复用；无需新流程引擎 |

因此完整实现 FR-7 必须新增持久化载体，需要用户在以下方案中拍板：

| 方案 | 载体 | 迁移 | 结论 |
|---|---|---|---|
| **A（推荐）** | 提前落地 W3 表 `collab_identity_alias`，本阶段只用 `alias_type='uid_alias'` | v351 新建表 + 3 索引 | 与路线图 §3.1 / 协作 §12.2 同一张别名表；不产生第二套别名语义；但违反「P1 新增表 0」需批准 |
| B | 给 `parties` / `items` 各加 `uid_alias` 列 | v351 加 2 列 | 改动最小，但形成第三套身份承载，违反 §3.1 单一身份层 |
| C | 仅做审批 + `status='retired'`，别名解析留 W3 | 无 | 不满足 AC-MDM-13「原 uid 可反查主记录」，不算完成 |

### 14.2 按方案 A 的落地清单

| # | 文件 | 动作与关键实现 |
|---|---|---|
| 1 | `meta/schemas/collab_identity_alias.yaml` | 新建：`tenancy: tenant`、`generic_api_mode: disabled`、`semantics.category: auxiliary`（不生成 uid）；列按路线图 §3.1：`alias_type / scope / alias_value / alias_normalized / uid / object_type / status / created_at`；唯一索引 `(alias_type, scope, alias_normalized)`、索引 `(uid)`、`(uid, alias_type, status)` |
| 2 | `meta/migrations/v351__collab_identity_alias.py` | 新建：与 YAML 同构的 `CREATE TABLE/INDEX IF NOT EXISTS`，`migrate/verify/upgrade` 形态对齐 `v345__inbound_hold.py` |
| 3 | `meta/core/collab_identity.py` | 新建：`ALIAS_TYPES = ('external_ref', 'uid_alias')` 闭集；`normalize(value)`（小写+去空白）；`write_uid_alias(ds, *, alias_uid, canonical_uid, object_type, scope, reason)`（同 `(alias_type, scope, alias_normalized)` 冲突 → 抛 `IdentityAliasConflict`，不覆盖）；`resolve_uid_alias(ds, uid) -> Optional[str]`（**只解析一层**，禁止链式）；`retire_uid_alias(ds, ...)` |
| 4 | `meta/core/master_data_merge.py` | 新建：`MergeError`；`validate_merge(ds, object_type, source_id, target_id)`（同对象/同租户/非自身/双方 `status` 可合并/被合并方 `uid` 非空/无环）；`preview_merge(...)`（只读：返回计划 + 受影响引用计数，零写入）；`execute_merge(plan, actor)`（事务内：源行 `status='retired'`；写 `uid_alias` 行 `alias_value=源 uid, uid=主 uid`；审计留痕；**不回写历史单据**；返回 `{'new_status': 'retired'}` 作为决策回执）；`execute_unmerge(plan, actor)`（源行恢复原状态、别名行 `status='retired'`，不回滚已发生引用） |
| 5 | `meta/services/master_data_merge_actions.py` | 新建：`master_data_merge_approve_handler` / `master_data_merge_reject_handler`，从 `task.inputs` 读计划，调用 `execute_merge` / 记录拒绝；返回含 `data.new_status` 的生效回执 |
| 6 | `meta/services/bo_action_registrations.py` | 注册 `master_data.merge.approve` / `master_data.merge.reject`（与既有 `change_request.*` 同节） |
| 7 | `meta/api/master_data_api.py` | 新增：`POST /api/v2/master-data/merge/preview`（`crud_read`，只读）；`POST /api/v2/master-data/merge/request`（`crud_update`，校验后向 `tasks` 插入 `type='approval'`、`doc_ref_type='master_data_merge'`、`inputs=计划`、`executor_config.decision_actions` 指向上面两个 Action 的审批任务；不新建流程引擎）；`POST /api/v2/master-data/merge/unmerge`（管理员，审计） |
| 8 | `meta/tests/test_master_data_merge.py` | 新建：AC-MDM-13 全链路 |

### 14.3 行为约束（不可偏离）

- 合并**只改**源记录 `status` 与别名行，**不改**任何历史单据行、不改主记录业务字段；
- 别名解析**只允许一层**，`A→B→C` 视为无效；
- 审计：合并/拆分/拒绝均写 `audit_log`（actor、reason、前后状态、uid 对）；
- 幂等：同一 `(alias_type, scope, alias_normalized)` 重复合并不覆盖，返回冲突；
- 审批决策复用 `meta/core/decision_effect.py` 的 `{task_id}:{attempt}` 幂等键。

### 14.4 验证

```
python d:\filework\test.py --file meta\tests\test_master_data_merge.py
python d:\filework\test.py --file meta\tests\test_master_data.py
python d:\filework\test.py --file meta\tests\test_duplicate_check_api.py
```

迁移验证：`verify()` 幂等；`sync_schema --check` 无漂移。

### 14.5 验收映射

| AC | 断言 |
|---|---|
| AC-MDM-13 | 合并后源行 `retired`；`collab_identity_alias` 有 `uid_alias` 行；`resolve_uid_alias(源 uid)` 返回主 uid；历史单据行零修改 |
| §4.7 拆分 | unmerge 后源行恢复 `active`，别名行 `retired`；已发生引用不回滚 |
| §4.7 审批 | 无审批任务不产生 `retired`；拒绝路径零业务写入 |

---

## 13. 来源

行业论证与出处见前置研究，本文不重复：

- [industry-research-mdm-integration-fusion-2026-11-22.md](./industry-research-mdm-integration-fusion-2026-11-22.md) §3–§7
- [industry-research-mdm-vendors-deep-dive-2026-11-22.md](./industry-research-mdm-vendors-deep-dive-2026-11-22.md)（设计模式 P1–P10、决断 D1–D5）
- [industry-research-key-recommendations-validation-2026-11-22.md](./industry-research-key-recommendations-validation-2026-11-22.md)（R1–R7、C1–C4、L1–L8）
- [spec-cross-instance-roadmap-2026-11-22.md](./spec-cross-instance-roadmap-2026-11-22.md) §3.1 / §3.2（别名表、映射列）

仓内代码依据：

- `meta/core/business_key_resolver.py`：`resolve_unique_keys` L162、`resolve_lookup_keys` L200
- `meta/core/action_executor.py`：`_validate_business_key_uniqueness` L706–764（保存时强键阻断）
- `meta/api/bo_api.py`：`lookup_bo_by_alternative_key` L1156（按键反查先例）
- `meta/core/models.py`：`MetaKey` L1100–1107、`data_quality_rules` L747（未接线）
- `meta/core/yaml_loader.py`：`parse_meta_object` L3814（声明块解析入口）
- `meta/schemas/item_attribute_values.yaml` L5–L10（hybrid 覆盖 + 逐层回退先例）
- `meta/schemas/vendor_invoice.yaml` L1029（`match_status=overridden` + `override_*` 先例）
- `meta/schemas/notification_delivery.yaml`：`status` L156–182、`delivered_at` L202
