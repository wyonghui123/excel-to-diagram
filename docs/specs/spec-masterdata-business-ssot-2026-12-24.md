# 主数据业务单一事实与运营治理实施规格（MDM-Biz P0 / P1）

> 状态：提案（待评审，v1，2026-12-24）
> 范围：主数据业务目录口径统一、字段主控/质量/变更事件覆盖、生命周期与删除策略、item 合并闭环、参考数据标准分层、覆盖报告与门禁
> 上游：2026-12-24 主数据单一事实业务审视（基于 main `b518fae6` 实测，120 个纳管对象）
> 相关规范：
> - `spec-masterdata-ssot-b1-correctness-2026-12-23.md`（B1 正确性与声明/守卫）
> - `spec-masterdata-enterprise-followup-2026-12-18.md`（S1–S22 单一事实裁定）
> - `spec-tenant-model-2026-11-17/spec-master-data-governance-2026-11-22.md`（MDM-P0：uid / mastered_by / DQ）
> - `spec-masterdata-domain-ssot-2026-12-22.md`（域对象模型 SSOT）
> - `spec-tenant-defense-hardening-2026-12-23.md`（租户隔离加固，不得回退）

---

## 0. 实现契约摘要（≤50 行）

```text
1. 本规格只补「业务运营治理层」：0 新表、0 数据迁移、0 租户隔离改动；
   B1 已收口的正确性/守卫/唯一键/合并安全机制为前置，不回退、不重写。
2. 唯一业务目录 = master_data_profile（当前 120 对象）；semantics.category 是 BO 能力分类，
   不参与主数据统计；不修改既有语义类别，只统一报表/门禁读取口径为 registry manifest。
3. 新增策略配置唯一真源 meta/config/masterdata_coverage_policy.yaml（version 1）：
   - tiers：按 kind 映射 tier_a/tier_b/tier_c 与必需覆盖能力（禁止代码硬编码对象清单）；
   - reference_standards：16 个 reference 对象的 authority/standard/publish_mode 裁定（BM-4）。
4. 分级（全部由 policy 推导，不新增 schema key）：
   - tier_a = kind ∈ {core, business}（当前 29 + 40 = 69）：强治理；
   - tier_b = kind ∈ {reference}（16）：标准参考；
   - tier_c = kind ∈ {configuration}（35）：轻量配置。
5. tier_a 覆盖契约：
   - 字段主控：至少 1 个 semantics.cde: true 字段；每个 CDE 字段必须有 mastered_by 规则；
   - 质量规则：meta/quality/rules/<object>.yaml 存在且至少 1 条 rule；
   - 变更事件：masterdata_change_fields 非空（显式 change_fields 或 CDE 回退）；
   - 生命周期：derived lifecycle_mode ∈ {state_machine, status_managed, effective_dated}；
   - 删除策略：deletion_policy 显式声明。
6. 全量对象底线：owner 非空（已有）、deletion_policy 显式声明、既有 MDL-05/06/07 通过。
   tier_b/tier_c 不强制 CDE/DQ；tier_b 强制 reference_standards 声明（BM-4）。
7. registry manifest 版本 1 增量字段（不破坏旧消费方；不手改生成物）：
   每个 object 增加 business_tier / lifecycle_mode / coverage{capability:bool,gaps[]}；
   顶层增加 summary{by_tier,by_domain,coverage_rates,lifecycle_modes}；
   build_manifest 读取 coverage_policy；--check 覆盖漂移 + policy 非法 + 覆盖声明漂移。
8. 新增声明式 lint（meta/masterdata/lint_rules/declarations.py，复用既有 registry/baseline）：
   - MDL-08 tier_a_mastery：主控 + DQ + 变更事件，缺口聚合为每对象 1 条 issue；
     baseline_key 固定 MDL-08|<file>|<object>|tier_a_coverage（与缺口明细解耦）；
   - MDL-09 lifecycle_deletion：生命周期模式 + deletion_policy；
     baseline_key 固定 MDL-09|<file>|<object>|lifecycle；
   - MDL-10 reference_standard：kind=reference 必须在 policy.reference_standards 有裁定；
     枚举 authority ∈ {external_standard, platform_standard, tenant_local}，
     publish_mode ∈ {shared_table, platform_template_to_tenant, tenant_local}。
9. 存量缺口只允许登记 meta/config/masterdata_baselines.yaml 的 lint 段：
   每条必须 owner/reason/expires_on/approved_by/decision_ref；
   过期/stale/无命中由既有 baseline_meta_issues + stale_baseline_issues 拦截；
   baseline 只减不增（growth 检查）；新对象新缺口不得预登记基线，必须补齐声明。
10. 实施波次：
    BM-0 policy + registry + lint 骨架（P0，先落，允许旧缺口进审批基线）；
    BM-1 第一批关闭 core 29 的主控/DQ/事件缺口（P0）；
    BM-2 生命周期/删除收口 + business 40 补齐（P1）；
    BM-3 item 合并声明与引用迁移试点（P1，依赖 B4 item 引用盘点）；
    BM-4 reference_standards 全量裁定 + currency/uom 平台标准模板试点（P1，不改 tenancy）；
    BM-5 覆盖报告 CLI + 门禁/CI 接线 + 文档（P1）。
11. masterdata_onboard 改为覆盖门禁 fail-closed：新对象纳管时 dry-run 即列出
    tier_a 缺失项，真实执行必须先补齐（CDE/mastered_by/DQ/change_fields/lifecycle/deletion），
    不提供静默带债纳管开关。
12. 合并业务规则：merge 能力只由 master_data_profile.merge 声明；party 已启用；
    item 在引用表清单完整（MDL-04/07 通过 + 引用迁移测试）后才可 enabled: true；
    merge/unmerge 语义沿用 B1（已迁移引用不回滚），并在变更事件中记录。
13. 参考数据试点不把 currency/uom 从 tenant 改成 shared；通过既有 seed 框架
    （master_data_seed_contract + 审批/回执）下发平台标准模板，租户按 code 幂等实例化，
    conflict_strategy 只补缺不覆盖本地已改字段；物理共享/覆盖模型另行 ADR。
14. 版本/修订列不是本批强制项：本批不新增物理 version 列；
    历史版本与 revision 物理结构债归 B4，本批只在报告输出 no_version 计数。
15. 不改既有租户 raw SQL/声明守卫/tenant_tests；新增测试全部走 python d:\filework\test.py。
```

---

## 1. 问题基线（main `b518fae6` 实测，2026-12-24）

### 1.1 业务目录与分级缺失

| 事实 | 数值 | 说明 |
|---|---:|---|
| 纳管主数据对象（`master_data_profile`） | 120 | 唯一治理目录；15 个 domain，owner 全部非空 |
| kind 分布 | core 29 / business 40 / reference 16 / configuration 35 | 尚无 tier/覆盖要求矩阵 |
| `semantics.category` 分布 | master_data 25；core_entity 56；business_object 19；business_config 8；business_document_line 6；configuration 4；business_document 2 | 能力分类与治理目录正交；业务侧不能用它当主数据清单 |
| sharing | tenant 117 / shared 3（reason_code、region、stock_segment_stocking_policy） | reference 对象共享/标准分层未裁定 |
| registry manifest 能力字段 | 仅 cde_fields/mastered_by/dq_rules/change_fields 列表 | 无 tier、生命周期模式、覆盖缺口、汇总率 |

### 1.2 字段主控 / 质量 / 变更事件覆盖

| 能力 | 已覆盖对象数 / 120 | 分 kind 情况 |
|---|---:|---|
| CDE + `mastered_by` | 13 | core 12/29（缺 17）；business 0/40；reference 1/16（reason_code）；configuration 0/35 |
| DQ 规则（`meta/quality/rules/<id>.yaml`） | 14 | 其中 13 与 CDE 重合 + item_uom_conversion |
| 有效变更字段（`masterdata_change_fields` 非空） | 19 | 含 currency/customer_account/tax_code/uom/vendor_account/project 等仅声明 change_fields 但无 CDE/mastered_by |
| 显式 `change_fields` | 19 | 其余 101 对象保存时不发 `masterdata.changed.v1` 关键字段事件 |

核心问题：76% 的对象（101/120）没有任何字段主控声明；57% 的 tier_a 对象（core 17 + business 40）没有 CDE 与 DQ；多系统同步/导入/合并时无法按字段裁定权威来源。

### 1.3 生命周期 / 删除策略 / 合并

| 能力 | 覆盖 / 120 | 缺口 |
|---|---:|---|
| 有 `status` 字段 | 85 | 35 个无状态（如 currency_rate、customer_account、equipment、inventory_policy、promotion_rule、rate_type 等） |
| 有 `transitions` 状态机 | 40 | 仅部分 status 对象有显式迁移声明 |
| 有生效窗口（effective_from/valid_from/effective_to） | 31 | 89 个无时间语义 |
| 有 version/revision 字段 | 6 | 114 个无版本字段（本批只报告，不改物理列） |
| 有 `deletion_policy` | 109 | 缺 11：party、document_type、item_barcode、job_family、job_grade、pack_spec、promotion_rule、inventory_allocation_rule、task_kind_profile、stock_segment_stocking_policy、workflow |
| `merge.enabled: true` | 1 | 仅 party；item 等高重复风险对象无合并声明 |

### 1.4 参考数据标准分层

- 16 个 `reference` 对象中 15 个是 `tenant`：currency、uom、uom_group、tax_code、tax_classification、payment_term、rate_type、document_type、address、storage_condition、asset_financial_link、qualification_category、skill_alias、skill_external_mapping 等。
- `shared` 仅 reason_code、region、stock_segment_stocking_policy。
- 业务问题：ISO 币种/计量单位/税码等标准字典没有“平台标准内容单一源”，各租户各自维护，集团口径与跨租户报表难统一；同时本批不宜直接改 physical sharing（会牵动租户守卫与隔离测试）。

### 1.5 运营报告与门禁现状

- `masterdata_health` 仅覆盖 14 个域的运行态数据质量 collector（`meta/config/masterdata_health_collectors.yaml`），不含目录覆盖/主控/生命周期/基线债务视图。
- `masterdata_lint` 声明类规则仅有 MDL-03..07（另有 MDL-01 域写守卫），没有 tier 覆盖/生命周期/参考标准裁定。
- 现有基线机制（`meta/config/masterdata_baselines.yaml` + `meta.governance.baseline`）已支持 owner/reason/expires/approved_by/decision_ref 与 stale/growth 校验，可直接复用。

---

## 2. 目标模型：业务单一事实五问

| 业务问题 | 单一事实落点 | 本规格工作包 |
|---|---|---|
| 这是不是主数据？归谁管？ | `master_data_profile` 唯一目录 + tier/domain/owner + registry summary | BM-0 |
| 同一对象多个来源，哪个字段谁说了算？ | CDE + `mastered_by` + DQ 规则 + 变更事件 | BM-1 |
| 什么时候生效/停用/作废/能否删除？ | status/transitions 或生效窗口 + `deletion_policy` | BM-2 |
| 出现重复记录怎么合并？ | `merge` 声明 + 引用迁移验证 + 查重/审批流程 | BM-3 |
| 标准字典如何全租户口径一致？ | `reference_standards` 裁定 + 平台标准模板下发 | BM-4 |

### 2.1 分级规则（禁止硬编码）

- tier 由 `meta/config/masterdata_coverage_policy.yaml` 的 `tiers.*.kinds` 唯一映射；
- 不在 Python/测试里写死 `core/business` 属于 tier_a；
- 任一对象 kind 未命中 tier 映射 → policy 校验失败（fail-closed）。

### 2.2 覆盖契约矩阵

| 能力 | tier_a（core/business） | tier_b（reference） | tier_c（configuration） |
|---|---|---|---|
| owner 非空 | 必填（已有） | 必填（已有） | 必填（已有） |
| CDE + mastered_by | 强制（BM-1） | 不强制 | 不强制 |
| DQ 规则文件 | 强制（BM-1） | 不强制 | 不强制 |
| 变更字段/事件 | 强制（BM-1） | 不强制 | 不强制 |
| 生命周期模式 | 强制（BM-2） | 报告 | 报告 |
| deletion_policy | 强制（BM-2） | 强制（BM-2） | 强制（BM-2） |
| reference_standards 裁定 | — | 强制（BM-4） | — |
| merge 决策 | 启用者声明完整（BM-3） | — | — |

---

## 3. 工作包详细规格

### BM-0 元数据契约与业务目录统一（P0，先行）

#### BM-0.1 新增策略文件：`meta/config/masterdata_coverage_policy.yaml`

> 唯一覆盖策略真源；`masterdata_coverage_policy.yaml` 与 `masterdata_scope.yaml` 分工：
> scope 管词表（kind/domain/sharing），coverage_policy 管分档与必需能力。

```yaml
version: 1

tiers:
  tier_a:
    kinds: [core, business]
    require: [mastery, dq, change_events, lifecycle, deletion_policy]
  tier_b:
    kinds: [reference]
    require: [deletion_policy, reference_standard]
  tier_c:
    kinds: [configuration]
    require: [deletion_policy]

# BM-4 落地时填入 16 个 reference 对象裁定；BM-0 允许先为空映射
reference_standards: {}
```

校验（fail-closed，加载 `/` registry 校验两处同源）：
- 每个 `require` token ∈ 闭集 `{mastery, dq, change_events, lifecycle, deletion_policy, reference_standard}`；
- 所有 `kinds` 必须是 scope config 已登记 kind；同一 kind 不得同时出现在两个 tier；
- 所有 scope 已登记 kind 必须被某个 tier 覆盖；
- `reference_standards` 的 key 必须是当前为 `kind: reference` 的对象（或允许暂空，校验在 MDL-10 执行）。

#### BM-0.2 registry manifest 增强（`meta/core/masterdata_registry.py` + `meta/tools/masterdata_registry.py`）

`collect_registry` 每个 entry 增量输出（不改既有键，旧消费方兼容）：

```json
{
  "business_tier": "tier_a",
  "lifecycle_mode": "state_machine",
  "coverage": {
    "mastery": true,
    "dq": false,
    "change_events": true,
    "lifecycle": true,
    "deletion_policy": false,
    "reference_standard": true,
    "gaps": ["dq", "deletion_policy"]
  }
}
```

派生口径（全部来自 schema 声明，不写对象特例）：
- `business_tier`：按 coverage_policy.tiers 反查 kind；
- `mastery`：`cde_fields` 非空且每个 CDE 字段都有 `mastered_by` 条目；
- `dq`：`meta/quality/rules/<id>.yaml` 存在且 `rules` 至少 1 条；
- `change_events`：`masterdata_change_fields` 非空（显式 change_fields 或 CDE 回退）；
- `lifecycle_mode`：
  1) `status` 字段存在且顶层 `transitions` 非空 → `state_machine`；
  2) 否则有 `status` 字段 → `status_managed`；
  3) 否则字段含 effective_from/valid_from/effective_to → `effective_dated`；
  4) 否则 `undeclared`；
- `lifecycle`：`lifecycle_mode != undeclared`；
- `deletion_policy`：顶层 `deletion_policy` 非空；
- `reference_standard`：存在 policy.reference_standards[object] 且形态合法（非 reference 对象输出 null 或 true 不参与 gaps）。

`build_manifest` 顶层增加 `summary`（确定性排序，无时间戳）：
```json
{
  "version": 1,
  "scope_version": 1,
  "coverage_policy_version": 1,
  "object_count": 120,
  "summary": {
    "by_tier": {"tier_a": 69, "tier_b": 16, "tier_c": 35},
    "by_domain": {"party": 9},
    "by_kind": {"core": 29},
    "lifecycle_modes": {"state_machine": 40, "status_managed": 45, "effective_dated": 31, "undeclared": 4},
    "coverage_rates": {
      "mastery": {"required": 69, "covered": 12},
      "dq": {"required": 69, "covered": 14},
      "change_events": {"required": 69, "covered": 19},
      "lifecycle": {"required": 69, "covered": 65},
      "deletion_policy": {"required": 120, "covered": 109},
      "reference_standard": {"required": 0, "covered": 0}
    }
  },
  "objects": []
}
```
（数值仅示例结构，实际以生成时声明为准。）

#### BM-0.3 验收

- `python -m meta.tools.masterdata_registry --generate` 生成 manifest，`--check` 通过；
- 测试：`meta/tests/test_masterdata_enterprise_registry.py` 扩展断言 summary 与 objects 自洽、tier 映射来自 policy；新增 policy 非法（未知 kind / 重复 tier / 未知 require token）失败用例；
- 不修改任何 schema YAML 的对象画像（本步纯派生）。

---

### BM-1 字段主控与变更事件覆盖（P0：core 29；P1：business 40）

#### BM-1.1 规则定义

在 `meta/masterdata/lint_rules/declarations.py` 新增 **MDL-08**（复用 `_RULE_MAP`、registry 与 baseline）：

| 项 | 契约 |
|---|---|
| 适用对象 | `business_tier == tier_a`（policy 推导，禁止硬编码） |
| 检查 1 主控 | `cde_fields` 非空；每个 `semantics.cde: true` 字段必须有 `mastered_by` 条目（字段、source、compose、on_conflict 合法；既有 L5/L6/L7 继续生效） |
| 检查 2 质量规则 | `meta/quality/rules/<id>.yaml` 存在且 `rules` 列表非空 |
| 检查 3 变更事件 | `masterdata_change_fields(obj)` 非空（显式 change_fields 或 CDE 回退） |
| 输出 | 每对象聚合 1 条 ERROR issue；message 列出缺失能力 tags（排序稳定），如 `tier_a coverage gaps: mastery, dq`；fix_hint 指向具体补齐项 |
| baseline_key | `MDL-08|<schema相对路径>|<object_id>|tier_a_coverage`（与 tags 解耦，部分改善仍命中旧基线，全绿后成 stale 必须删除） |
| 豁免 | 只能登记 `meta/config/masterdata_baselines.yaml` 的 `lint` 段，字段齐全（owner/reason/expires_on/approved_by/decision_ref）；禁止 wildcard/空 reason/占位批准 |

#### BM-1.2 业务补齐口径（禁止机械填充）

1. **CDE 选择**：对象的业务身份与关键分类字段，至少包含 `code`（或业务编号）与 `name`；按业务域补充关键属性（如 `party_type/status`、`item_type/base_uom`、`org_type`、`currency_code`、`tax_type`）。
2. **mastered_by 规则**：单源本地维护对象默认 `source: "*"`, `compose: [tiebreaker_keep_local]`, `on_conflict: reject`（code 类）/`manual`（name 类）；多源集成对象必须显式来源，禁止用 `source: "*"` + `compose: [source]`。
3. **DQ 规则**：每个 tier_a 对象至少 1 条真实规则（编码非空/唯一、必填分类非空、引用存在性或状态合法），与现有 `meta/quality/rules/*.yaml` 同构；禁止空 rules / 永远通过的占位 SQL。
4. **change_fields**：优先用 CDE 回退；若业务需要额外关键字段（跨系统同步字段），显式声明 `master_data_profile.change_fields`，且不得包含审计/主键/计算字段。

#### BM-1.3 实施波次与基线

- **Wave 1（P0）— core 29**：
  - 现状 12/29 已完整（employee/equipment/item/location/org/org_functions/org_hierarchy_def/org_role_assignment/org_unit/party/resource/work_definition）；
  - 其余 17 个（carrier、customer_account、external_worker、item_barcode、item_group、item_listing、item_uom_conversion、job_family、job_grade、measuring_point、party_group、party_relation、person_profile、position、resource_group、supplier_qualification、vendor_account）逐一补齐声明与 DQ 规则；
  - 验收：core 29 的 MDL-08 缺口为 0（`masterdata_coverage --tier tier_a --gaps-only` 中 core 行只剩已批准基线且必须有到期日）。
- **Wave 2（P1）— business 40**：
  - 同口径补齐；未完成前全部走审批基线，基线条数只减不增；过期未续期即门禁失败。
- **既有部分覆盖对象**（currency/customer_account/tax_code/uom/vendor_account/project 仅声明 change_fields）：按其 tier 补齐 CDE/mastered_by/DQ；`currency/uom` 的 CDE/mastered_by 与 BM-4 标准模板兼容（标准字段作为 CDE）。

#### BM-1.4 纳管工具收口

`meta/tools/masterdata_onboard.py`：
- 纳管前对目标对象评估 coverage policy；存在 tier 要求缺口时返回错误（列出具体缺失 tags + 必须补齐的字段/文件），不写入半成品 profile；
- `--dry-run` 可输出缺口清单（不修改文件）；
- 不新增静默带债开关；确需历史基线由人工审批在 baseline 登记，不由 onboard 自动写入。

---

### BM-2 生命周期与删除策略统一（P1）

#### BM-2.1 规则定义

在 declarations 新增 **MDL-09**：

| 项 | 契约 |
|---|---|
| 全量对象 | `deletion_policy` 非空（109/120 已有，11 个存量缺口进基线；不得新增无 deletion_policy 的对象） |
| tier_a | `lifecycle_mode ∈ {state_machine, status_managed, effective_dated}`；`undeclared` 即缺口 |
| transitions 一致性 | 若对象声明 `transitions`，必须存在 `status` 字段且 transition 起点/终点在 status 枚举内（若 schema 加载期已校验则不重复报错，只补 lint 边界测试） |
| 不强制项 | 不要求新增物理 version/revision 列、不强制所有 status 必须有 state machine（`status_managed` 允许） |
| 输出 | 每对象聚合 1 条 ERROR issue，message 列 gaps（如 `lifecycle=undeclared; deletion_policy=missing`） |
| baseline_key | `MDL-09|<schema相对路径>|<object_id>|lifecycle` |
| 例外 | 仅经审批 baseline；不新增 schema key，不把派生逻辑写成对象名单 |

#### BM-2.2 业务补齐重点

- core 29 中 `lifecycle_mode == undeclared` 的对象优先补 `status`（含 active/inactive 枚举）或对费率/换算类对象补生效窗口（如有时效的配置）；
- 11 个缺 `deletion_policy` 的对象按业务逐一裁定（核心对象 party 优先：建议 restrict/soft 策略，禁止硬删）；
- `org_hierarchy` 退役、`item` revision 等物理结构债仍由 B4 承接，本规格只引用不重复实施。

---

### BM-3 合并与去重业务闭环（P1，item 试点）

1. **声明准入**：合并能力只认 `master_data_profile.merge.enabled`；`party` 保持已启用。
2. **item 合并启用（依赖 B4 item 引用盘点）**：
   - 先用 schema 关系/目标引用契约枚举所有引用 `items` 的租户表与列（禁止手工写常量），写入 `items.yaml` 的 `merge.references`；
   - MDL-04/MDL-07 校验通过（引用目标分类与源一致、表/列存在）；
   - 新增合并测试：创建 itemA/itemB + 已声明引用子表中挂 A 的记录 → execute_merge(B→A) 后所有引用迁移到 A、B 保持 inactive、无租户泄漏（复用 `tenant_pair` + 新 fixture）；未列出的引用表若存在则测试失败（保证清单完整）；
   - 合并/拆分触发既有 `masterdata.changed.v1` 事件（source/target 各一条，changed_fields 含状态/引用影响字段）。
3. **查重业务口径**：
   - 建档/导入先做 B1 的硬唯一校验（租户内 business key 唯一，已实现）；
   - 通过后调用 `master_data.check_duplicates` 返回候选（同租户，异常 fail-closed 不回 clear）；
   - 命中重复只提示候选与合并入口，不自动合并；
   - `customer_account` / `vendor_account` 合并统一在 `party` 层完成，不在账户层另开合并（文档与测试固化）。
4. **unmerge 语义**：沿用 B1（已迁移引用不回滚），在用户提示与审计中明确；不新增物理 merged_into 列。

---

### BM-4 参考数据标准分层（P1：全量裁定 + currency/uom 试点）

#### BM-4.1 reference_standards 全量裁定（MDL-10）

`meta/config/masterdata_coverage_policy.yaml` 的 `reference_standards` 必须覆盖 16 个 `kind: reference` 对象：

```yaml
reference_standards:
  currency:
    authority: external_standard      # external_standard | platform_standard | tenant_local
    standard: "ISO 4217"
    publish_mode: platform_template_to_tenant  # shared_table | platform_template_to_tenant | tenant_local
  uom:
    authority: external_standard
    standard: "ISO 80000"
    publish_mode: platform_template_to_tenant
  region:
    authority: platform_standard
    standard: "CN administrative division"
    publish_mode: shared_table
  payment_term:
    authority: tenant_local
    publish_mode: tenant_local
  # ...其余 reference 对象逐一登记
```

MDL-10 校验：
- 每个 reference 对象必须有条目；必须含 `authority`、`publish_mode`；含 `standard` 时非空；
- 枚举非法/缺失/多余 key（指向非 reference 对象）报 ERROR，baseline_key `MDL-10|<file>|<object>|reference_standard`；
- `sharing == shared` 与 `publish_mode == shared_table` 必须一致（既有 MDL-05 继续管 sharing×tenancy）；
- 不改变任何对象的 tenancy/sharing，不修改租户守卫。

裁定原则（业务口径）：
- ISO/国家标准且全租户同构：`external_standard` + `platform_template_to_tenant`；
- 平台统一定义且天然可共享（行政区划、原因码）：`platform_standard` + `shared_table`（已有 shared 表保持）；
- 强租户本地政策：`tenant_local` + `tenant_local`（如付款条件、费率类型、地址格式等按实际评审）。

#### BM-4.2 currency / uom 平台标准模板试点

- 复用既有 seed 框架（`meta/core/master_data_seed_contract.py`、`meta/services/master_data_seed_service.py` 的 manifest 校验/审批/回执）；不新建写路径、不改 seed 账本表；
- 在 `meta/seeds/` 下新增平台标准模板清单（如 `currency_standard.yaml`、`uom_standard.yaml`），manifest 必填字段沿用 `seed_code/version/business_object/scope/conflict_strategy/business_key_fields/rows`：
  - `business_object`: `currency` / `uom`
  - `business_key_fields`: `["code"]`
  - `conflict_strategy`: `preserve`（已存在租户行不覆盖本地修改；只补标准缺失行）
  - rows：currency 至少覆盖常用 ISO 4217 币种（code/name/symbol/decimal_places）；uom 至少覆盖基础计量单位（code/name/symbol/kind/base_uom_id 关系按 schema 字段）
- 测试（SQLite）：
  - 租户 1/2 分别 apply 同一模板 → 两租户得到同一标准 code 集合；
  - 租户 1 修改某币种 name 后重复 apply（幂等）不被模板覆盖；
  - 审批缺失时 apply fail-closed（沿用既有 seed-apply 审批契约）；
  - tenant guard/raw SQL 测试不回归。
- 非目标：不把 currency/uom 改为 shared 表；不实现“平台标准行 + 租户覆盖行”物理模型（另立 ADR）。

---

### BM-5 覆盖报告 CLI、门禁与文档收口（P1）

#### BM-5.1 新增只读报告命令 `meta/tools/masterdata_coverage.py`

```
python -m meta.tools.masterdata_coverage [--tier tier_a|tier_b|tier_c]
    [--domain <domain>] [--gaps-only] [--json]
```

- 输入：registry manifest + coverage policy + baseline（不读业务 DB，不写文件）；
- 输出 JSON：policy_version、summary、objects（id/tier/domain/owner/coverage/lifecycle_mode/gaps/baseline_hit）、baseline 到期风险（30 天内过期）；
- `--gaps-only` 仅列仍有缺口对象；退出码 0（无论有无缺口，门禁由 lint 承担）；参数错误 2；
- 不自带第二套口径：所有派生复用 `masterdata_registry`/policy 加载器，禁止在报告工具重算覆盖。

#### BM-5.2 门禁接线

- `masterdata_lint` 规则列表扩展后，将 `MDL-05,MDL-06,MDL-07` 的 hook/步骤升级为 `MDL-05,MDL-06,MDL-07,MDL-08,MDL-09,MDL-10`：
  - `meta/tools/metadata_gate.py` 的 `masterdata_declaration_lint` 步骤参数；
  - `.pre-commit-config.yaml` 的 `masterdata-declaration-lint` entry；
  - CI 显式步骤（现有 tenant static guards step 或新增 masterdata coverage step）。
- 基线保护：`meta/config/masterdata_baselines.yaml` lint 段新增条目必须带完整审批字段；增长检查纳入测试；严禁改基线洗绿。

#### BM-5.3 文档

- 在 `docs/agents`/`meta` 相关索引补充“业务目录唯一真源 = registry manifest”“tier/覆盖规则 = coverage_policy”“缺口报告命令”；
- `masterdata_onboard` 帮助/docstring 更新覆盖门禁说明。

---

## 4. 测试与验证命令

```powershell
# 元数据与 registry
python -m meta.tools.masterdata_registry --generate
python -m meta.tools.masterdata_registry --check

# 新增/扩展定向测试（唯一入口 test.py）
$env:TEST_PROJECT_ROOT='D:/filework/mdm-ssot-spec-worktree'
python d:/filework/test.py --file meta/tests/test_masterdata_enterprise_registry.py
python d:/filework/test.py --file meta/tests/tools/test_masterdata_lint.py
python d:/filework/test.py --file meta/tests/tools/test_masterdata_onboard.py
python d:/filework/test.py --file meta/tests/service/master/test_master_data_merge.py
# 新增测试文件：
#   meta/tests/tools/test_masterdata_coverage_policy.py
#   meta/tests/tools/test_masterdata_coverage.py
#   meta/tests/service/master/test_item_merge_ssot.py（或并入 merge 测试）
#   meta/tests/service/master/test_masterdata_standard_seed.py

# 声明门禁
python -m meta.tools.masterdata_lint --rule MDL-05,MDL-06,MDL-07,MDL-08,MDL-09,MDL-10
python -m meta.tools.metadata_gate --steps schema_lint,masterdata_declaration_lint

# 覆盖报告
python -m meta.tools.masterdata_coverage --tier tier_a --json
```

验收断言：
1. policy 非法（未知 kind / 重复 tier / 未知 require / reference 枚举非法）全部 fail-closed；
2. registry manifest 生成漂移检查通过，summary 与 objects/policy 数学一致；
3. MDL-08/09/10 反例：构造 tmp schema 缺 CDE/mastered_by/DQ/change_fields/lifecycle/deletion_policy/reference_standards 均报 ERROR；未登记基线新对象直接失败；过期/无批准字段/stale 基线失败；合法补齐后通过；
4. `masterdata_onboard` 缺覆盖项时拒绝写入，dry-run 返回缺口清单；
5. item merge：引用迁移全覆盖 + 跨租户隔离 + 事件发布；未声明引用时 enabled: true 被 MDL-04/07 拒绝；
6. reference seed：双租户幂等、preserve 不覆盖本地字段、审批 fail-closed；
7. 租户静态守卫与 B1 测试不回归：`test_tenant_paths_all.py`、`test_tenant_guard_strict.py`、`test_masterdata_guards_b1.py`、`test_masterdata_declarations_b1.py` 全绿。

---

## 5. 实施顺序、回滚与非目标

### 5.1 顺序

1. **BM-0**：policy 文件 + registry manifest v1 增量字段 + summary + policy 校验测试；
2. **BM-1 规则与基线机制**：MDL-08/09/10 + 既有缺口生成审批基线 + 反例测试；然后 Wave 1 关闭 core 29 主控缺口；
3. **BM-5 报告与门禁接线**：coverage CLI + metadata_gate/pre-commit/CI；
4. **BM-2**：core 生命周期/删除策略优先，business 40 主控 + 生命周期补齐；
5. **BM-3**：item merge 引用盘点与启用 + 查重流程测试；
6. **BM-4**：16 个 reference 裁定 + currency/uom 标准模板 seed 试点。

### 5.2 回滚

- 全部为声明/配置/lint 变更，无 DB 迁移；回滚按 commit revert 即可恢复旧 manifest/旧 lint 规则；
- seed 模板试点若需撤回：按既有 seed 账本执行 revert（审批流程不变），不影响既有租户行（preserve 策略）；
- 禁止通过扩大 baseline 或删除 lint 规则“回滚”门禁。

### 5.3 明确非目标

- 不新增物理列/表/迁移（version/revision、merged_into、共享覆盖行等物理结构债留 B4/独立 ADR）；
- 不改变 `semantics.category` 语义和 BO 能力分类体系；
- 不改变租户隔离/sharing/tenancy 分类，不把 tenant 表改成 shared；
- 不做自动合并/自动修复数据；不替代 `masterdata_health` 的运行态 DQ 指标；
- 不重做 B1 已收口的税率/汇率解析、合并安全、查重/唯一键租户化。

---

## 6. 风险与缓解

| 风险 | 缓解 |
|---|---|
| tier_a 补齐 69 个对象工作量集中，易出现占位 CDE/DQ | 分 Wave（先 core 29 后 business 40）；反例测试禁止空 rule/空 mastered_by；逐域评审字段语义 |
| 基线膨胀掩盖债务 | baseline_key 按对象聚合 + 必填 expires_on/approved_by；stale/growth 检查；coverage CLI 输出到期风险 |
| 参考数据模板下发覆盖租户本地配置 | seed `conflict_strategy: preserve` + 双租户幂等测试；不改 tenancy；本地覆盖写路径不受影响 |
| item 合并引用清单漏表导致子表悬挂 | 引用清单从 schema 关系/目标契约枚举；测试断言清单完整；MDL-04/07 前置校验 |
| 口径工具各自重算导致漂移 | 所有派生只在 `masterdata_registry`/policy 加载器实现，CLI/lint 复用；`--check` 校验漂移 |
| 误改业务语义（如 status 状态机） | MDL-09 允许 `status_managed`/`effective_dated`，不强制新物理列；仅对 undeclared 缺口做基线治理 |

---

## 7. 执行记录

- [ ] BM-0 元数据契约与业务目录（policy + registry manifest/summary）
- [ ] BM-1 字段主控与变更事件覆盖（MDL-08 + core 29 补齐 + business 40 基线治理）
- [ ] BM-2 生命周期与删除策略统一（MDL-09）
- [ ] BM-3 合并与去重业务闭环（item 试点）
- [ ] BM-4 参考数据标准分层（MDL-10 + currency/uom 标准模板）
- [ ] BM-5 覆盖报告 CLI + 门禁/CI 接线 + 文档
