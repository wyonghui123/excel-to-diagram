# 主数据业务单一事实与运营治理实施规格（MDM-Biz P0 / P1）

> 状态：提案（待评审，v4，2026-12-24）
> 范围：主数据业务目录口径统一、字段主控/质量/变更事件覆盖、生命周期与删除策略、item 合并闭环、参考数据标准分层、覆盖报告与门禁、单一事实规范（SSOT Norms）与规范审视、元数据模型驱动审视契约
> 上游：2026-12-24 主数据单一事实业务审视（基于 main `b518fae6` 实测，120 个纳管对象）+ 头部 MDM 产品能力基准（SAP MDG / Informatica / Stibo / Reltio / Profisee / IBM / 用友 / 亿信华辰）
> 变更：v2 增加头部产品基准、N1–N8 单一事实规范、L1–L3 成熟度与 BM-6 规范审视机制；v3 增加元数据模型五层驱动契约（BM-7）与证据 token / policy 驱动审视；v4 补 BM-7.5 单一事实防漂移不变量（S1–S5）并修正真源路径引用（CONSUMERS 在 declaration_consumers.py）
> 相关规范：
> - `spec-masterdata-ssot-b1-correctness-2026-12-23.md`（B1 正确性与声明/守卫）
> - `spec-masterdata-enterprise-followup-2026-12-18.md`（S1–S22 单一事实裁定）
> - `spec-tenant-model-2026-11-17/spec-master-data-governance-2026-11-22.md`（MDM-P0：uid / mastered_by / DQ）
> - `spec-masterdata-domain-ssot-2026-12-22.md`（域对象模型 SSOT）
> - `spec-tenant-defense-hardening-2026-12-23.md`（租户隔离加固，不得回退）

---

## 0. 实现契约摘要（≤50 行）

```text
1. 本规格只补业务运营治理层：0 新表、0 数据迁移、0 租户隔离改动；B1 前置不回退。
2. 唯一业务目录 = master_data_profile（120 对象）；semantics.category 是 BO 能力分类，
   不参与主数据统计；不修改既有语义类别，只统一报表/门禁读取口径为 registry manifest。
3. 策略唯一真源 meta/config/masterdata_coverage_policy.yaml（version 1）：
   tiers（kind→tier+必需能力）、reference_standards（BM-4）、ssot_norms（N1–N8 适用性/成熟度/周期）。
4. 分级（policy 推导，不新增 schema key）：
   tier_a = kind ∈ {core,business}（29+40=69）；tier_b = reference（16）；tier_c = configuration（35）。
5. tier_a 契约：≥1 CDE 且每个 CDE 有 mastered_by；DQ 规则文件≥1 rule；
   masterdata_change_fields 非空（显式或 CDE 回退）；lifecycle_mode≠undeclared；deletion_policy 显式。
6. 全量底线：owner 非空、deletion_policy 显式、MDL-05/06/07 通过；
   tier_b/tier_c 不强制 CDE/DQ；tier_b 强制 reference_standards 裁定（BM-4）。
7. registry manifest v1 增量：object 加 business_tier/lifecycle_mode/coverage{...,gaps[]}；
   顶层加 summary{by_tier,by_domain,coverage_rates,lifecycle_modes}；
   build_manifest 读 coverage_policy；--check 校验漂移+policy 非法+覆盖漂移。
8. 声明式 lint（declarations.py，复用既有 registry/baseline）：
   MDL-08 tier_a 主控+DQ+事件（baseline_key MDL-08|file|object|tier_a_coverage）；
   MDL-09 生命周期+deletion_policy（baseline_key MDL-09|file|object|lifecycle）；
   MDL-10 reference_standards 裁定（authority/publish_mode 枚举 fail-closed）。
9. 存量缺口仅入 masterdata_baselines.yaml lint 段：owner/reason/expires_on/approved_by/decision_ref；
   过期/stale/无命中失败，基线只减不增；新对象不得预登记基线，必须先补齐。
10. 实施波次：BM-0 policy+registry+lint 骨架（P0）→ BM-1 core 29 主控（P0）→
    BM-5 报告/门禁 → BM-2 生命周期+business 40（P1）→ BM-3 item 合并（P1）→
    BM-4 reference 裁定+currency/uom 标准模板（P1）→ BM-6 规范审视（P0/P1）。
11. onboard fail-closed：新对象缺 tier 要求时拒绝写入；dry-run 列出缺口；无静默带债开关。
12. 合并只由 master_data_profile.merge 声明；party 已启用；item 在引用清单完整
    （MDL-04/07+迁移测试）后才 enabled；merge/unmerge 沿用 B1，并记入变更事件。
13. 参考数据不把 currency/uom 改为 shared：用既有 seed 框架下发平台标准模板，
    按 code 幂等实例化、conflict_strategy=preserve；物理共享模型另立 ADR。
14. 版本/修订列本批不强制；物理 version 结构债归 B4；报告输出 no_version 计数。
15. 单一事实规范 N1–N8：目录/身份/字段主控/生命周期/语义口径/共享分层/分发同步/治理责任；
    适用性分 master_data / transaction_bo / document / configuration（BO 不硬套主数据规范）。
16. 规范审视（BM-6）：masterdata_coverage --review 输出每对象 N1–N8 状态
    pass/gap/waived/not_applicable/manual + 证据 + 成熟度 L1/L2/L3；
    本批目标 core 达 L2、其余按适用矩阵 L1/L2；审批工作台/配对算法/回写属 L3 后续。
17. BO 适用矩阵本批只定义口径，不改 BO 能力/交易治理/DocFlow；统一 BO 审视另立 spec。
18. 不改既有租户守卫/声明守卫/tenant_tests；新增测试全部走 python d:\filework\test.py。
19. 元数据模型驱动（BM-7）：声明/策略/投影/审视/执行五层分离；新增
    meta/core/masterdata_meta_model.py 描述符（证据 token/元模型路径唯一真源）；
    policy.ssot_norms.norms[].evidence/applies_to 驱动审视，代码不按 N 编号硬编码，
    改 policy 证据配置即可改变审视结果（无代码变更）。
20. 单一事实防漂移（BM-7.5 S1–S5）：版本号只在 YAML；require 与 evidence 单向包含
    校验；BO applicability 本批不入 policy；描述符只登记路径键名不复制事实；
    manifest 新块全部纳入 --check。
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

### 1.6 头部产品基准与必要性复核（2026-12-24 调研）

2026 Gartner MDM 魔力象限主要厂商：Salesforce(Informatica)、Stibo Systems、IBM、Reltio、Profisee、SAP、Ataccama、Boomi、Semarchy 等（Reltio/Stibo/Informatica 已官宣 Leader）；国内用友、金蝶 Apusic、亿信华辰 EsMDM 均提供主数据平台。IDC 预测 MDM 软件市场到 2030 年接近翻倍至 215 亿美元；Gartner 常引用调研：劣质数据平均每年造成约 1290 万美元损失。

| 头部产品 | 与本规格直接相关的标准能力 | 对应规范 |
|---|---|---|
| SAP MDG | 中央治理/合并、变更申请与审批流、BRF+ 校验、重复匹配、合并与 survivorship、DRF 分发/key-value 映射、全量审计、流程 KPI | N1/N3/N4/N7/N8 |
| Salesforce(Informatica) MDM | 多域模型、字段级 survivorship、规则+AI 匹配合并、数据质量、数据管家、标准化 | N2/N3/N4/N8 |
| Stibo STEP | 多域统一数据模型、统一治理框架、角色权限、可追溯修改历史 | N1/N5/N8 |
| Reltio | 实体解析、match/merge、动态 survivorship、层级与参考数据、治理/审计/血缘、持续 DQ | N2/N3/N4/N6/N7/N8 |
| Profisee | 数据管家、可视化审批工作流、匹配/存活、逻辑合并回写源系统、目录集成 | N2/N4/N8 |
| IBM MDM | ML 匹配、实体解析、统一实体视图、跨域治理、质量监控 | N2/N3/N8 |
| 用友 / 金蝶 / 亿信华辰 | 统一编码与数据标准、申请→变更→校验→审批→生效→失效→分发全生命周期、分级管控、质量检查 | N1/N4/N5/N6/N7/N8 |

复核结论：
1. **必要性成立**：N1–N8 不是自创口径，而是头部 MDM 产品的共性能力底座；我们 120 个对象中仅 13 个有 CDE/`mastered_by`、14 个有 DQ、19 个有有效变更字段、11 个缺 `deletion_policy`、仅 1 个可合并、3 个 shared，缺口已影响多系统集成与业务口径一致性。
2. **范围需克制**：头部产品还包含变更申请/审批工作台、数据管家任务台、模糊/AI 匹配、合并回写源系统；这些属于治理成熟度 L3，本规格作为后续路线，不纳入本批交付，避免把“元数据+门禁”最小闭环扩成完整 MDM 套件。
3. **方法论可复用但不硬套 BO**：目录/生命周期/语义口径/分发/治理责任对交易 BO、单据同样适用；字段来源主控、实体合并、参考数据共享标准是主数据强相关，需按对象类型适用矩阵区分（见 §2.3）。

调研来源（公开资料）：Gartner MDM MQ 页面、Reltio 2026 Leader 公告、Stibo/Informatica 官网、SAP 主数据治理与 MDG roadmap、Informatica MDM 数据表、Reltio MDM 产品页、Profisee Features/R3 2026、Microsoft Purview×Profisee 文档、IBM MDM 产品页、亿信华辰 EsMDM 文档、用友云主数据介绍、Gartner Data Quality、IDC MDM 2026–2030 预测。

### 1.7 元数据模型现状与缺口（元数据模型驱动审视）

| 层 | 现有真源 / 机制 | 现状与缺口 |
|---|---|---|
| 声明模型 | `meta/core/declaration_schema.py` 的 `KNOWN_KEYS` + `meta/core/declaration_consumers.py` 的 `CONSUMERS`/`orphan_consumer_keys`；`master_data_profile` 白名单仅 6 键（kind/domain/owner/sharing/change_fields/merge）；`fields[].semantics.cde`、`mastered_by`、顶层 `transitions`/`deletion_policy`、`meta/quality/rules/*.yaml` 独立 loader | 白名单与未知键校验已 fail-closed，但治理事实分散在 6+ 处；现状无“规范 N ↔ 元模型路径 ↔ 证据 token”的描述符；新增规范容易在报告/lint 各写一套解析 |
| 策略模型 | `masterdata_scope.yaml`（词表）、`masterdata_coverage_policy.yaml`（tiers/reference_standards/ssot_norms）、`masterdata_baselines.yaml`（审批例外） | 本规格新增；若 evidence/applies_to 不进入 policy，实现会退化成按 N3/N4 硬编码分支 |
| 投影模型 | `meta/core/masterdata_registry.py` → `meta/generated/masterdata_registry.json`；`masterdata_registry --check` 防漂移 | manifest 当前无 meta_model 版本/证据路径/证据 token 投影；无 `meta_model` 审计块 |
| 审视模型 | 本规格 BM-6 `masterdata_coverage --review` | 需由“元模型描述符 + policy evidence/applies_to”驱动；报告必须能追溯每个状态来自哪条元数据路径 |
| 执行模型 | `masterdata_lint` MDL-03..07 → 本规格扩 MDL-08..10；`metadata_gate` / pre-commit / CI / `masterdata_onboard` | 需把元模型一致性（未知键/孤儿消费者/未知证据 token/未知 tier/kind）纳入同一 fail-closed 链路 |

核心判断：**我们的元数据声明能力已经很扎实，但“治理模型本身”还没有正式元模型。
本规格继续以元数据模型驱动方式细化：一处声明对象事实、一处声明策略与规范证据、一处投影注册表、一处审视、一处执行；禁止在每个工具里分别写对象白名单或按 N 编号 if/else。**

---

## 2. 目标模型：单一事实八项规范（N1–N8）

### 2.0 规范目录

> 规范 ID 是稳定标识，写入 `masterdata_coverage_policy.yaml.ssot_norms`；所有报告/审视/评审引用同一套 ID，不在工具里另起口径。

| 规范 | 名称（业务含义） | 单一事实落点 / 证据 | 工作包 |
|---|---|---|---|
| **N1** | 目录唯一：这是不是主数据、归谁管 | `master_data_profile` + registry manifest 的 tier/domain/owner | BM-0/BM-5 |
| **N2** | 身份唯一：同一实体有几个档案/编码 | business key / uid / 唯一约束 / 查重；合并只经 merge 声明 | BM-3 |
| **N3** | 字段主控唯一：字段谁说了算 | CDE + `mastered_by`（source/compose/on_conflict）+ DQ 规则 | BM-1 |
| **N4** | 生命周期唯一：何时生效/停用/作废/可删 | status/transitions 或生效窗口 + `deletion_policy` + merge/unmerge 语义 | BM-2/BM-3 |
| **N5** | 语义口径唯一：同一业务概念只有一套解释 | S1–S22 单一事实裁定、域对象模型、枚举/单位/映射唯一 | BM-0/BM-6 人工审视 |
| **N6** | 共享分层唯一：标准/租户本地边界清楚 | `sharing` + `tenancy` + `reference_standards` 裁定 + 平台标准模板 | BM-4 |
| **N7** | 分发同步唯一：下游只消费一份可信变更 | `masterdata_change_fields` + `masterdata.changed.v1` + 租户内唯一写入 | BM-1/BM-5 |
| **N8** | 治理责任唯一：有人负责、有审批/审计/指标 | owner、基线审批字段、变更审计、覆盖报告、季度审视签核 | BM-5/BM-6 |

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

### 2.3 规范适用性矩阵（主数据 vs BO）

> 结论：**N1/N4/N5/N7/N8 是通用对象规范，主数据与 BO/单据都适用；N3 字段主控、N2 合并、N6 参考共享分层是主数据强相关**。BO 不能原样套用主数据规则，避免与交易治理/TBG/DocFlow 重复。

| 规范 | 主数据 master_data | 交易 BO transaction_bo | 单据 document | 配置 configuration |
|---|---|---|---|---|
| N1 目录唯一 | 必须（registry/tier） | 必须（BO capability 目录，已有） | 必须（DocFlow/单据目录） | 必须（registry） |
| N2 身份唯一 | 必须（business key/uid/查重/merge 声明） | 必须（单据号/幂等/唯一键；不合并） | 必须（单据号/幂等） | 必须（code 唯一） |
| N3 字段主控唯一 | tier_a 强制（BM-1） | 关键字段口径与校验由 TBG 管辖，不做外部主控 | 行/金额由单据自身产生，不做 survivorship | 参考标准字段由 BM-4 裁定 |
| N4 生命周期唯一 | 必须（status/effective/deletion） | 必须（状态机/审核/过账/作废，不物理删） | 必须（DocFlow 状态/作废） | 必须（deletion_policy） |
| N5 语义口径唯一 | 必须（S1–S22/域模型） | 必须（TBG/域模型） | 必须（DocFlow） | 必须 |
| N6 共享分层唯一 | 必须（reference_standards/BM-4） | 统一租户隔离，不适用参考标准 | 随主单据继承 | 参考对象必须 |
| N7 分发同步唯一 | 必须（change_fields/event） | 必须（领域事件/outbox，已有机制） | 必须（文档事件） | 视对象 |
| N8 治理责任唯一 | 必须（owner/基线/报告） | 必须（已有门禁/责任域） | 必须 | 必须 |

本批落地范围：**仅对 master_data 生成自动规范审视报告**；BO/单据在 policy 中登记适用矩阵并作为后续统一 BO 规范审视的输入，本批不改 BO 能力分类、交易治理、DocFlow 与分层门禁，也不生成 BO 假状态。

### 2.4 成熟度模型（L1–L3）

| 级别 | 定义 | 判定证据 | 本批目标 |
|---|---|---|---|
| **L0** | 未声明/无治理 | 对象不在 registry 或关键声明缺失 | 不允许新对象 |
| **L1** | 声明可查 | profile/owner/目录字段齐全；规范有声明 | tier_c；tier_b 基线 |
| **L2** | 强制可验 | 声明式 lint + 门禁 fail-closed；缺口走审批基线且只减不增；报告可见 | **tier_a core 29 必须达到**；tier_a business 40、tier_b reference 16 随 BM-2/BM-4 达标 |
| **L3** | 运营成熟 | 变更申请/审批工作台、数据管家任务、模糊/AI 匹配与合并回写、指标趋势与 SLA | 后续路线（头部产品成熟态），本批不交付 |

### 2.5 元数据模型驱动契约（五层模型）

```text
[1 声明模型] Schema YAML（fields[].semantics.cde / mastered_by / master_data_profile /
             transitions / deletion_policy / merge）+ meta/quality/rules/<id>.yaml
            白名单：declaration_schema.KNOWN_KEYS + declaration_consumers.CONSUMERS（未知键/孤儿消费者 fail-closed）
        │
        ▼
[2 策略模型] masterdata_scope.yaml（kind/domain/sharing 词表）
            + masterdata_coverage_policy.yaml（tiers / reference_standards / ssot_norms：
              N1–N8、evidence tokens、applies_to、review、target_maturity）
            + masterdata_baselines.yaml（审批例外，owner/reason/expires/approved/decision）
        │
        ▼
[3 投影模型] meta/core/masterdata_meta_model.py（证据 token ↔ 元模型路径 ↔ 评估器）
            → meta/core/masterdata_registry.py 唯一提取器
            → meta/generated/masterdata_registry.json（纯派生：tier/lifecycle/coverage/meta_model/summary）
              --check 校验生成物与源一致，禁止手改
        │
        ├──────────────► [4 审视模型] meta/tools/masterdata_coverage.py
        │                  --json 覆盖视图；--review N1–N8 状态/成熟度/证据；
        │                  只读 manifest + policy + baseline，不重新解析对象特例
        ▼
[5 执行模型] masterdata_lint MDL-05..10 → metadata_gate → pre-commit / CI
            + masterdata_onboard（新对象 fail-closed）+ seed 审批（参考标准模板）
```

元模型驱动不变量（全部 fail-closed，测试强制）：
1. **一处事实**：对象治理属性只在其声明真源出现一次（如 DQ 只在 `meta/quality/rules/*.yaml`，不写进 `master_data_profile`；CDE 只在 `fields[].semantics.cde`；`mastered_by` 只在顶层）；投影只读不改写。
2. **无对象名单**：元模型描述符/policy/报告/测试不得出现具体对象 id 的 if/else（测试夹具除外）；tier、适用性、证据由 policy 驱动。
3. **无 N 编号硬编码**：审视按 `ssot_norms.norms[].evidence` 的 token 集合 + `applies_to` 求值；新增/调整规范证据只改 policy 与元模型描述符，不在报告里写 `if norm_id == 'N3'`。
4. **契约闭环**：新增 schema 声明键必须同 commit 进 `KNOWN_KEYS` + `CONSUMERS`；新增证据 token 必须同 commit 进 `masterdata_meta_model.EVIDENCE_TOKENS` 并关联元模型路径与评估器；`orphan_consumer_keys()` 为空。
5. **可追溯**：registry manifest 顶层输出 `meta_model{schema_version, scope_version, coverage_policy_version, ssot_norms_version, evidence_tokens}`；每个审视状态附带 `evidence`（token + 元模型路径），能回答“为什么是 pass/gap/waived”。
6. **版本化演进**：`meta_model`/policy/ssot_norms 任一结构变更必须 bump 对应 version；不兼容变更（删 token/改枚举）需同步迁移 policy 与测试，旧 version 不允许静默混用。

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

# BM-6 单一事实规范（与 §2.0/§2.3/§2.4 同源；ID 闭集 N1..N8）
ssot_norms:
  version: 1
  review:
    cadence: quarterly
    max_exception_days: 180
    enforce_signoff: false   # BM-6.3 首季签核完成后由治理负责人切 true
    target_maturity:
      tier_a: L2
      tier_b: L2
      tier_c: L1
  # 注（BM-7.5 S3）：本批只有 master_data 是消费口径；BO/单据/配置矩阵仅文档口径，
  # 不进入本批 policy 校验与 --review 求值（统一 BO 审视 spec 落地后再登记消费者）。
  applicability:
    master_data: [N1, N2, N3, N4, N5, N6, N7, N8]
    transaction_bo: [N1, N2, N4, N5, N7, N8]
    document: [N1, N2, N4, N5, N7, N8]
    configuration: [N1, N2, N4, N5, N6, N8]
  # 证据 token 闭集由 meta/core/masterdata_meta_model.py 声明；applies_to 为空=所有对象
  norms:
    - {id: N1, name: catalog, auto: true, evidence: [catalog]}
    - {id: N2, name: identity, auto: true, evidence: [identity, merge]}
    - {id: N3, name: mastery, auto: true, evidence: [mastery, dq], applies_to: {tiers: [tier_a]}}
    - {id: N4, name: lifecycle, auto: true, evidence: [lifecycle, deletion_policy, merge]}
    - {id: N5, name: semantic_ruling, auto: false, evidence: []}   # 需域 owner 季度签核
    - {id: N6, name: sharing_layer, auto: true, evidence: [reference_standard], applies_to: {kinds: [reference]}}
    - {id: N7, name: distribution, auto: true, evidence: [change_events], applies_to: {tiers: [tier_a]}}
    - {id: N8, name: accountability, auto: true, evidence: [owner, baseline]}
```

校验（fail-closed，加载 `/` registry / lint / 报告共用同源）：
- 每个 `require` token ∈ 闭集 `{mastery, dq, change_events, lifecycle, deletion_policy, reference_standard}`；
- 所有 `kinds` 必须是 scope config 已登记 kind；同一 kind 不得同时出现在两个 tier；
- 所有 scope 已登记 kind 必须被某个 tier 覆盖；
- `reference_standards` 的 key 必须是当前为 `kind: reference` 的对象（或允许暂空，校验在 MDL-10 执行）；
- `ssot_norms`：`version=1`；`norms` 恰好覆盖闭集 N1..N8 且无重复；`auto` 仅 N5 为 false（其他 true）；
  `applicability` 四个对象类型的值为 N1..N8 子集且 `master_data` 必须全含；
  `target_maturity` 只能是 L1/L2/L3；`max_exception_days` ∈ [1, 365]；`cadence` ∈ {monthly, quarterly}；
  `enforce_signoff` 为 bool；缺失/未知 token 直接加载失败；
- `ssot_norms.norms[].evidence`：必须是 `masterdata_meta_model.EVIDENCE_TOKENS` 闭集子集（auto=true 时不得为空）；
  `applies_to` 仅允许 `tiers`（值必须在 coverage_policy.tiers）与 `kinds`（值必须在 scope kinds），不得出现未知键；
  `applies_to` 为空表示所有 master_data 对象适用；证据 token 与 `auto=false` 的规范不得混用（N5 必须 `evidence: []`）；
- `masterdata_meta_model.py` 的每个证据 token 必须声明 `metadata_paths`（来自声明真源）+ `evaluator` + `consumer`，
  且由测试断言路径存在于 `KNOWN_KEYS`/顶层已知键/独立 DQ loader，否则加载失败（死 token）。

#### BM-0.2 registry manifest 增强（`meta/core/masterdata_registry.py` + `meta/tools/masterdata_registry.py`）

`collect_registry` 每个 entry 增量输出（不改既有键，旧消费方兼容）：

```json
{
  "business_tier": "tier_a",
  "lifecycle_mode": "state_machine",
  "coverage": {
    "identity": true,
    "merge_ok": true,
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
- `identity`：存在 `uid` / business_key / 唯一约束声明（复用既有 registry/schema 解析；供 N2 审视）；
- `merge_ok`：`merge` 未启用视为 true；`merge.enabled: true` 时引用声明通过 MDL-04/07 校验才为 true（供 N2/N4 审视）；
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

### BM-6 单一事实规范审视（SSOT Norm Review，P0/P1）

> 目标：把 §2.0 的 N1–N8 从“文档约定”变成**可重复、可取证、可签核、可门禁**的规范审视机制；
> 不新增第二套覆盖口径：自动审视全部复用 registry manifest + coverage_policy + baseline + lint 结果。

#### BM-6.1 自动状态与证据规则（policy/元模型驱动，非 N 编号硬编码）

`masterdata_coverage --review` 对每个 master_data 对象计算 N1–N8 状态。**求值引擎只做通用逻辑**：
读取 `policy.ssot_norms.norms[]` 的 `auto` / `evidence` / `applies_to`，调用
`masterdata_meta_model` 对应 token 的评估器，再按 `applies_to`（tier/kind）与基线判定状态；
代码中不得出现“按对象 id/按 N 编号分支”的硬编码。以下为各规范的业务语义/证据来源说明：

| 状态 | 含义 | 判定 |
|---|---|---|
| `pass` | 规范满足 | 证据全部满足（或人工规范已有当期签核） |
| `waived` | 有审批例外 | 缺口命中 `masterdata_baselines.yaml` lint 段且审批/有效期合法 |
| `gap` | 未满足且无审批例外 | 自动检查失败且未命中基线；同时必须对应 lint 报错（见不变量） |
| `manual_pending` | 人工规范待签核 | `auto: false` 的 N5 在当前周期无签核记录 |
| `not_applicable` | 该规范不适用于对象类型 | 由 policy.applicability 决定（BO/配置不硬套） |

证据 token 语义与元模型路径（实现落在 `masterdata_meta_model`，由 policy norms 引用）：
- **`catalog`（N1）**：对象在 registry 且 owner 非空、tier 命中 → pass；否则 gap（对应 registry/policy 校验失败）；
- **`identity` + `merge`（N2）**：`coverage.identity == true` 且 unique/business key 声明有效（MDL-06 通过）→ pass；
  `merge_ok == true`（`merge.enabled: true` 时引用声明与 MDL-04/07 必须通过）→ pass，否则 gap；
- **`mastery` + `dq`（N3，applies_to tier_a）**：`coverage.mastery && dq` → pass；缺口按 MDL-08 基线判 waived/gap；
  非 tier_a 输出 `not_applicable`；
- **`lifecycle` + `deletion_policy` + `merge`（N4）**：全 tier 要求 `deletion_policy`；tier_a 额外要求 `coverage.lifecycle`；
  `merge.enabled: true` 时引用声明必须通过；满足即 pass；缺口按 MDL-09/MDL-04/07 基线判 waived/gap；
- **N5 `semantic_ruling`**：`auto: false, evidence: []`；当前周期签核 pass → pass，否则 manual_pending；
  签核证据必须引用域内对象清单/评审日期（见 BM-6.3）；
- **`reference_standard`（N6，applies_to kind=reference）**：reference 对象要求 `coverage.reference_standard`
  （缺口按 MDL-10 判 waived/gap）；非 reference 输出 `not_applicable`；
- **`change_events`（N7，applies_to tier_a）**：`coverage.change_events` → pass；缺口按 MDL-08 基线判 waived/gap；
  非 tier_a 输出 `not_applicable`；
- **`owner` + `baseline`（N8）**：owner 非空 + 适用基线均未过期 → pass；过期基线/缺 owner 为 gap
  （过期基线对应 MDL-08/09 报错，缺 owner 对应 registry 校验失败）。

**不变量（测试强制）**：
- 任一 `gap` 必须能对应到至少一条 MDL ERROR（MDL-04/06/07/08/09/10 或 registry/policy 校验失败；报告不得比门禁更松）；
- 任一 `waived` 必须能对应到一条合法 baseline 条目（无基线不得 waived）；
- 所有状态/成熟度只由 registry+policy+baseline 派生，CLI 不读取业务 DB、不写业务表。

**成熟度推导**：
- `L0`：N1 失败或不在 registry；
- `L1`：N1 通过，但适用规范中存在未签核/未强制项；
- `L2`：N1/N2/N4 及其他适用自动规范通过或合法 waived，且无 `gap`；
- `L3`：L2 + 本批外的运营证据（审批工作台/SLA/匹配回写/趋势）——本批不自动判定，报告标注 `target: L3 future`。

#### BM-6.2 报告命令扩展

```
python -m meta.tools.masterdata_coverage --review
    [--tier tier_a|tier_b|tier_c] [--domain <domain>]
    [--as-of YYYY-MM-DD] [--format json|md] [--check]
```

JSON 结构（确定性排序，`--as-of` 只影响签核周期判断，默认取当天日期）：
```json
{
  "review_version": 1,
  "as_of": "2026-12-24",
  "period": "2026Q4",
  "meta_model": {
    "schema_version": 1,
    "scope_version": 1,
    "coverage_policy_version": 1,
    "ssot_norms_version": 1,
    "evidence_tokens": ["catalog", "identity", "mastery", "dq", "lifecycle", "deletion_policy", "merge", "reference_standard", "change_events", "owner", "baseline"]
  },
  "summary": {
    "tier_a": {"objects": 69, "target_maturity": "L2", "l2_ready": 12, "gaps": 57, "manual_pending_domains": 15},
    "norm_pass_rates": {"N1": {"applicable": 120, "pass": 120}, "N3": {"applicable": 69, "pass": 12}}
  },
  "objects": [
    {
      "id": "party", "tier": "tier_a", "domain": "party", "owner": "masterdata.party",
      "norms": {
        "N1": {"status": "pass", "evidence": "registry:tier_a"},
        "N2": {"status": "pass", "evidence": "identity+MDL-06"},
        "N3": {"status": "gap", "evidence": "MDL-08: mastery,dq", "metadata_paths": ["fields[].semantics.cde", "mastered_by", "meta/quality/rules/<id>.yaml"]},
        "N5": {"status": "manual_pending", "evidence": "no_signoff:2026Q4"}
      },
      "maturity": "L1",
      "target_maturity": "L2"
    }
  ],
  "manual_review": {
    "period": "2026Q4",
    "domains": [{"domain": "party", "status": "missing", "owner": "masterdata.party"}]
  },
  "baseline_expiring": []
}
```
- `--format md` 生成人类可读季度审视报告（按 domain 汇总、按 tier 列缺口、N5 待签核清单、30 天内到期基线）；
- `--check`：仅做结构/一致性校验（不因业务 gap 退 1）；当 `policy.review.enforce_signoff: true` 且当期签核缺失/过期时退 1；参数非法退 2；
- `--domain/--tier` 过滤对象视图，但 `--check` 必须全量校验签核与基线，不受过滤影响。

#### BM-6.3 季度审视流程与签核

**流程（每季度，域 owner 可委托数据管家执行）**：
1. 平台生成 `masterdata_coverage --review --format md/json --as-of <日期>`；
2. 域 owner 核对本域对象的 N1–N8 结果、缺口明细与到期基线；
3. 缺口二选一：按 BM-1/2/3/4 补齐声明；或提交带 owner/reason/expires_on/approved_by/decision_ref 的基线（≤ `max_exception_days` 天）；
4. 对人工规范 N5 进行域级签核，写入 `meta/config/masterdata_review_signoff.yaml`；
5. CI/门禁：自动规范由 MDL-08/09/10 + baseline 把关；签核由 `--review --check`（`enforce_signoff: true` 后）把关。

**签核台账** `meta/config/masterdata_review_signoff.yaml`：
```yaml
version: 1
entries:
  - domain: party
    period: 2026Q4
    owner: masterdata.party
    reviewed_at: 2026-12-24
    norms: [N5]
    verdict: pass          # pass | fail
    evidence: "masterdata_coverage --review --domain party --as-of 2026-12-24; 对照 S1-S22 裁定无新增冲突"
```
校验（fail-closed）：
- `domain` 必须存在于 scope config；`period` 格式 `YYYYQ[1-4]`；同 domain+period 不得重复；
- `owner` 非空且与 registry 该 domain 对象 owner 集合有交集（允许域主 owner 团队）；
- `reviewed_at` 不得晚于 `--as-of`；`verdict` 仅 pass/fail；`norms` 必须包含 N5；
- 签核仅对当期有效（不过期沿用）；`enforce_signoff: false` 时 `manual_pending` 不阻断 CI，切 true 后缺失/过期即失败；
- 首季实施要求：**不允许占位/空白签核**；`enforce_signoff` 默认 false，期间报告显示 `manual_pending`，由各域 owner 实际评审后补录；切换为 true 必须另提 MR，并保证 15 个 domain 均有当期合法签核。

#### BM-6.4 RACI

| 角色 | 职责 |
|---|---|
| 域数据 owner（`master_data_profile.owner`） | 对目录、N5 语义口径与签核结果负责；审批基线/例外 |
| 数据管家 / 域开发 | 补齐 CDE/mastered_by/DQ/生命周期/合并/标准声明；处理报告缺口 |
| 平台治理负责人 | 维护 coverage_policy、基线审批规则、`enforce_signoff` 开关与季度审视汇总 |
| 平台工程/CI | 保证报告/门禁只读取同一真源；拦截基线增长与口径漂移 |

#### BM-6.5 验收

- `test_masterdata_coverage_policy.py` 扩展：ssot_norms 缺失/未知 norm/重复 norm 非法 applicability/非法 maturity/非法 enforce_signoff 均 fail-closed；BO 适用矩阵字段存在且合法；
- 新增 `meta/tests/tools/test_masterdata_ssot_norm_review.py`：
  * `--review --json` 结构/状态枚举/成熟度推导/确定性排序；
  * 合成对象满足全量声明 → N1-N4/N6-N8 pass、N5 manual_pending，L2（N5 不计 gap）；
  * 缺 DQ → N3 gap 且与 MDL-08 报错对应；命中基线 → waived；无基线不得 waived；
  * 过期/无审批字段/stale 基线在报告与 lint 同时失败；
  * 签核合法 → N5 pass；重复/未来日期/未知 domain/缺 owner → 校验失败；
  * `enforce_signoff: false` 不阻断 `--check`，切 true 后缺当期签核失败；
  * BO 不生成假对象/假状态；本批不修改 BO 能力/交易治理/DocFlow 测试；
- `--format md` 输出含四块：域汇总、tier 缺口、N5 待签核、30 天到期基线。

---

### BM-7 元数据模型驱动审视契约（P0，横切先行）

> 目标：让“元数据模型本身”可校验、可投影、可追溯、可演进；
> 避免 BM-6/BM-5/lint 各自解析 YAML 或按 N 编号写死，保证一处事实、一处证据、一处执行。

#### BM-7.1 治理元模型描述符 `meta/core/masterdata_meta_model.py`（新增）

模块为唯一描述符真源，不含业务对象清单：

```python
META_MODEL_VERSION = 1
SSOT_NORMS_VERSION = 1

# 证据 token 闭集：每个 token 必须声明元数据路径、投影字段、评估器、消费方
EVIDENCE_TOKENS = {
    "catalog": {
        "metadata_paths": [
            "master_data_profile.kind",
            "master_data_profile.domain",
            "master_data_profile.owner",
        ],
        "registry_fields": ["business_tier"],
        "evaluator": "eval_catalog",
        "consumers": ["masterdata_registry", "masterdata_coverage"],
    },
    "identity": {
        "metadata_paths": ["business_key", "fields[].unique", "fields[].business_key"],
        "registry_fields": ["coverage.identity"],
        "evaluator": "eval_identity",
        "consumers": ["masterdata_registry", "masterdata_coverage", "masterdata_lint:MDL-06"],
    },
    "merge": {
        "metadata_paths": ["master_data_profile.merge", "master_data_profile.merge.reference"],
        "registry_fields": ["coverage.merge_ok"],
        "evaluator": "eval_merge",
        "consumers": ["masterdata_registry", "masterdata_coverage", "masterdata_lint:MDL-04/MDL-07"],
    },
    # mastery / dq / lifecycle / deletion_policy / reference_standard /
    # change_events / owner / baseline 同构声明
}
```

描述符校验（import 时/单测 fail-closed）：
- `EVIDENCE_TOKENS` key 集合与闭集一致（与 policy `ssot_norms` 交叉校验，未知 token 失败）；
- 每个 token 必须有非空 `metadata_paths`、`registry_fields`、`evaluator`、`consumers`；
- `metadata_paths` 必须是真实声明位置：`KNOWN_KEYS` 已登记的键、顶层已消费键（如 `business_key`/`deletion_policy`/`transitions`）、
  `fields[].<key>` 字段级已消费键、或明确登记的独立加载源（如 `meta/quality/rules/<id>.yaml`、`masterdata_baselines.yaml`）；不允许自造路径；
- `evaluator` 必须存在对应纯函数（输入：registry entry + policy + baseline → `pass|gap|waived|not_applicable`）；
- 每个 token 必须至少被一个 norm 的 `evidence` 引用（死 token 失败），或标记 `foundational: true` 并仍被评估器使用。

#### BM-7.2 投影与报告契约

1. `masterdata_registry` manifest 顶层新增 `meta_model` 块（纯派生、确定性排序、无时间戳）：
   ```json
   {
     "meta_model": {
       "schema_version": 1,
       "meta_model_version": 1,
       "scope_version": 1,
       "coverage_policy_version": 1,
       "ssot_norms_version": 1,
       "evidence_tokens": ["baseline", "catalog", "change_events", "dq", "..."],
       "token_paths": {"mastery": ["fields[].semantics.cde", "mastered_by"]}
     }
   }
   ```
   版本来源：schema/scope/policy/ssot_norms 各自的 version；`collect_registry` 校验并写入；`--check` 比对源与生成物，漂移失败。
2. `masterdata_coverage --review` **只读** registry manifest + coverage_policy + baseline + review signoff；
   **禁止**直接调用 YAML loader 重新解析对象 schema（测试用 monkeypatch/只读 manifest 证明）。
   审视结果中的每个 norm 状态必须携带 `evidence`（token 列表）与 `metadata_paths`（来自描述符），
   并在 JSON 顶层输出 `meta_model` 块与 `meta_model_audit{status, issues[]}`。
3. 求值流程固定为：
   ```text
   registry manifest (含 coverage/evidence) + policy(tiers/ssot_norms) + baseline + signoff
     → 通用求值器（按 policy.evidence 取 token 评估器；按 applies_to 判 applicable；按 baseline 判 waived）
     → N1–N8 状态/成熟度/证据路径
   ```
   禁止在 `masterdata_coverage.py` 中出现 `if norm_id == "N3"` 或对象 id 特判；
   修改 policy 中某规范的 `evidence` 配置必须能改变该规范审视结果（测试强制）。

#### BM-7.3 元模型审计项（纳入 `--review --check` 与门禁）

| 审计项 | 检查内容 | 失败行为 |
|---|---|---|
| A1 声明白名单 | schema 未知键为 0；`CONSUMERS` 键 ∈ `KNOWN_KEYS`；`orphan_consumer_keys()` 为空；`mastered_by.field` 存在且为 CDE 合法引用 | fail-closed |
| A2 策略一致性 | tiers 覆盖所有 kind 且互斥；norm 覆盖 N1–N8；evidence token 闭集；applies_to 值合法；reference 枚举合法；版本号一致 | fail-closed |
| A3 投影一致性 | manifest 可重建一致（`--check`）；手改 manifest/字段缺失即失败；每个 registry coverage 字段至少被一个 token/norm 使用 | fail-closed |
| A4 证据可追溯 | 每个 norm 状态有 evidence token + metadata_paths；每个 token 有路径/评估器/消费方；无死 token、无未知路径 | fail-closed |
| A5 无硬编码 | 静态测试断言 `masterdata_meta_model.py` / `masterdata_coverage.py` 无对象 id 名单、无按 N 编号分支；`declaration_schema` 无未消费键 | fail-closed |
| A6 版本演进 | schema/scope/policy/ssot_norms/meta_model 版本变更必须同步测试与文档；不兼容变更缺迁移即失败 | fail-closed |

**元模型变更流程**（写入开发规范与测试）：
新增/修改治理事实时按顺序同 commit 完成：① 声明键进 `KNOWN_KEYS` + `CONSUMERS`；② token 进 `EVIDENCE_TOKENS`（路径/评估器/消费方）；③ policy 中 norms/tiers/evidence 引用；④ 反例 + 投影测试；⑤ version bump；⑥ 本 spec 同步更新。缺任一步 CI/单测失败。

#### BM-7.4 验收

- 新增 `meta/tests/tools/test_masterdata_meta_model.py`：
  * `EVIDENCE_TOKENS` 闭集、每个 token 路径合法/评估器存在/消费方非空、无死 token；
  * `KNOWN_KEYS`/`CONSUMERS` 无孤儿、无未消费键；`master_data_profile` 仅 6 个白名单键且全部有消费方；
  * policy 引用未知 evidence token / 非法 applies_to / 非法版本时失败；
  * manifest `meta_model` 块版本/token_paths/summary 与源自洽，`--check` 捕获漂移与手改；
  * `masterdata_coverage --review --json` 包含 `meta_model` 与 `meta_model_audit`，每个 norm 状态带 evidence/metadata_paths；
  * 改 synthetic tmp policy 的 evidence 配置（如把 N3 改为 `[identity, unique]`）→ 报告状态随之变化且无需改代码（证明模型驱动）；
  * `--review` 不调用 YAML loader 重解析对象（monkeypatch `yaml.safe_load`/loader 断言拒绝）；
  * `--review --check` 任一审计项 A1–A6 失败即退非 0；
  * 新增/修改声明键未登记 CONSUMERS 的反例被 A1/A5 拦截。

#### BM-7.5 单一事实防漂移不变量（采纳前置，S1–S5，fail-closed 测试强制）

> 结论：BM-7 不新增事实真源——对象事实仍在 schema YAML / quality rules / baselines，
> 策略仍在 coverage_policy.yaml；描述符只登记“路径键名 + 评估器 + 消费方”，manifest 是纯投影。
> 但不加以下 5 条约束会重新长出第二真源，必须随 BM-7 同批落地。

| # | 残留二次真源风险 | 硬约束 / 测试 |
|---|---|---|
| **S1** | `tiers.*.require` 与 `ssot_norms.norms[].evidence` 重复表达“该 tier 需要哪些能力”（如 CDE/DQ 同时写在 tier_a.require 与 N3 evidence）；改一处 → lint 通过但审视报 gap，或反之 | ① `require` token 闭集 ⊆ `EVIDENCE_TOKENS`，且每条 `require` token 必须被至少一个对该 tier 适用的 norm 的 `evidence` 覆盖（单向包含 `require ⊆ ⋃evidence`，norm 可含额外 token）；② 每个 gap token 必须经 descriptor `token.rule` 映射到唯一规则（MDL-xx）或显式 `report_only: true`；禁止“审视 gap 与 lint 无对应关系” |
| **S2** | `META_MODEL_VERSION` / `SSOT_NORMS_VERSION` 常量与 YAML `version` 双写 | 版本唯一真源 = schema / scope / coverage_policy YAML；描述符只写 `SUPPORTED_VERSIONS` 闭集做校验，不独立 bump；manifest 记录实际读取的版本值；A2/A6 断言两侧一致，不支持版本 fail-closed |
| **S3** | `ssot_norms.applicability` 的 transaction_bo / document / configuration 本批无消费者（BO 审视另立 spec） | 本批 policy 不落入 BO/单据/配置矩阵（或仅进 descriptor `DOCUMENTATION_ONLY` 并在 A1 显式登记豁免）；等统一 BO 审视 spec 落地时再进 policy 并同步登记 consumer；否则违反“无未消费声明”不变量 |
| **S4** | `metadata_paths` 手写字符串与声明键真源漂移 | A1 断言每条路径末段 ∈ `declaration_schema.KNOWN_KEYS` ∪ `declaration_consumers.CONSUMERS`（键存在且有消费者）∪ 显式登记的独立 loader（如 `meta/quality/rules/*.yaml`）；`CONSUMERS` 唯一位置 = `meta/core/declaration_consumers.py`，不得在描述符另抄键清单 |
| **S5** | 描述符或审视代码偷偷重算 / 枚举对象 | A5 静态断言：`masterdata_meta_model.py` 只含常量与纯映射，不 import yaml、无对象 id、无 `if norm_id ==`；`masterdata_coverage.py` 不读 schema YAML；manifest `--check` 覆盖 `meta_model` / `token_paths` / `summary` 全部新块 |

验收补充（并入 BM-7.4，与上表一一对应）：
- synthetic policy 去掉某条 `require` 对应 norm 的 `evidence` → policy 加载失败（S1）；
- 描述符写入不存在的兼容版本或与 YAML 版本不一致 → A2/A6 失败（S2）；
- policy 出现本批无消费者的 BO `applies_to`/applicability 键 → 加载失败或显式豁免可审计（S3）；
- 路径末段为未登记键（如 `master_data_profile.foo`）→ A1 失败（S4）；
- 在 `masterdata_coverage.py` 注入 `if norm_id == 'N3'` 或对象 id 分支 → A5 静态测试失败（S5）。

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
#   meta/tests/tools/test_masterdata_ssot_norm_review.py
#   meta/tests/tools/test_masterdata_meta_model.py
#   meta/tests/service/master/test_item_merge_ssot.py（或并入 merge 测试）
#   meta/tests/service/master/test_masterdata_standard_seed.py

# 声明门禁
python -m meta.tools.masterdata_lint --rule MDL-05,MDL-06,MDL-07,MDL-08,MDL-09,MDL-10
python -m meta.tools.metadata_gate --steps schema_lint,masterdata_declaration_lint

# 覆盖报告与单一事实规范审视
python -m meta.tools.masterdata_coverage --tier tier_a --json
python -m meta.tools.masterdata_coverage --review --format json
python -m meta.tools.masterdata_coverage --review --format md
python -m meta.tools.masterdata_coverage --review --check   # 含 A1–A6 元模型审计
```

验收断言：
1. policy 非法（未知 kind / 重复 tier / 未知 require / reference 枚举非法）全部 fail-closed；
2. registry manifest 生成漂移检查通过，summary 与 objects/policy 数学一致；
3. MDL-08/09/10 反例：构造 tmp schema 缺 CDE/mastered_by/DQ/change_fields/lifecycle/deletion_policy/reference_standards 均报 ERROR；未登记基线新对象直接失败；过期/无批准字段/stale 基线失败；合法补齐后通过；
4. `masterdata_onboard` 缺覆盖项时拒绝写入，dry-run 返回缺口清单；
5. item merge：引用迁移全覆盖 + 跨租户隔离 + 事件发布；未声明引用时 enabled: true 被 MDL-04/07 拒绝；
6. reference seed：双租户幂等、preserve 不覆盖本地字段、审批 fail-closed；
7. 规范审视：ssot_norms policy 非法 fail-closed；`--review --json/md` 状态枚举/成熟度/排序确定；每个 `gap` token 必须经 descriptor `token.rule` 映射到登记规则（MDL 规则或显式 `report_only`）、`waived` 必对应合法基线；N5 签核台账校验（未知 domain/未来日期/重复/缺 owner 失败）；`enforce_signoff` 开关行为正确；BO 适用矩阵合法且本批不生成 BO 假状态；
8. 元数据模型驱动（BM-7）：`EVIDENCE_TOKENS` 闭集/路径合法/无死 token；`KNOWN_KEYS`/`CONSUMERS` 无孤儿、无未消费键；policy 非法 evidence/applies_to 失败；manifest/report 含 `meta_model` 块且版本自洽；改 synthetic policy evidence 可改变审视结果（无代码变更）；`--review` 不重解析对象 schema；A1–A6 元模型审计失败即退非 0；
9. 租户静态守卫与 B1 测试不回归：`test_tenant_paths_all.py`、`test_tenant_guard_strict.py`、`test_masterdata_guards_b1.py`、`test_masterdata_declarations_b1.py` 全绿。

---

## 5. 实施顺序、回滚与非目标

### 5.1 顺序

1. **BM-0**：policy 文件（tiers / reference_standards / ssot_norms）+ registry manifest v1 增量字段 + summary + policy 校验测试；
2. **BM-7 元数据模型驱动契约**：`masterdata_meta_model.py` 描述符 + manifest `meta_model` 投影 + A1–A6 审计测试（在 BM-1/5/6 前落地，保证后续工具只读真源）；
3. **BM-1 规则与基线机制**：MDL-08/09/10 + 既有缺口生成审批基线 + 反例测试；然后 Wave 1 关闭 core 29 主控缺口；
4. **BM-5 报告与门禁接线**：coverage CLI + metadata_gate/pre-commit/CI；
5. **BM-6**：`--review` 规范审视报告（policy/证据驱动）+ 签核台账结构校验 + 季度审视流程（`enforce_signoff` 首季保持 false）；
6. **BM-2**：core 生命周期/删除策略优先，business 40 主控 + 生命周期补齐；
7. **BM-3**：item merge 引用盘点与启用 + 查重流程测试；
8. **BM-4**：16 个 reference 裁定 + currency/uom 标准模板 seed 试点。

### 5.2 回滚

- 全部为声明/配置/lint 变更，无 DB 迁移；回滚按 commit revert 即可恢复旧 manifest/旧 lint 规则；
- seed 模板试点若需撤回：按既有 seed 账本执行 revert（审批流程不变），不影响既有租户行（preserve 策略）；
- 禁止通过扩大 baseline 或删除 lint 规则“回滚”门禁。

### 5.3 明确非目标

- 不新增物理列/表/迁移（version/revision、merged_into、共享覆盖行等物理结构债留 B4/独立 ADR）；
- 不改变 `semantics.category` 语义和 BO 能力分类体系；
- 不改变租户隔离/sharing/tenancy 分类，不把 tenant 表改成 shared；
- 不做自动合并/自动修复数据；不替代 `masterdata_health` 的运行态 DQ 指标；
- 不重做 B1 已收口的税率/汇率解析、合并安全、查重/唯一键租户化；
- 不交付头部产品的完整 MDM 套件（变更申请/审批工作台、数据管家任务台、模糊/AI 匹配、合并回写源系统）——列为 L3 后续路线；
- 本批不生成 BO/单据规范审视报告，不改 BO 能力/交易治理/DocFlow；BO 统一审视另立 spec，避免重复治理；
- 不重写 schema DSL、不改变 `declaration_schema` 既有键语义、不新增第二套元模型/解析器；BM-7 只做描述符/投影/审计，所有对象事实仍从既有声明真源读取。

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
| 规范审视流于形式/签核造假 | 自动规范全部由 lint+registry 派生并测试 gap↔ERROR 不变量；N5 签核必须引用报告证据与评审日期；基线过期自动失败；平台治理季度抽检 |
| 把 BO 硬套主数据规范造成误伤/重复治理 | §2.3 适用性矩阵进入 policy；本批只为 master_data 生成报告；BO 统一审视另立 spec，交易治理/DocFlow 保持现口径 |
| 规范状态与门禁两套口径漂移 | BM-6 不变量测试：gap 必须对应 MDL ERROR、waived 必须对应合法基线；报告/CLI 只读 registry+policy+baseline，禁止第二套派生 |
| 元模型描述符/policy/registry 不同步，出现死 token 或未知路径 | BM-7 导入时/单测校验：token 闭集、路径必须在 KNOWN_KEYS/顶层/独立 loader、每个 token 有评估器与消费方且被 norm 引用；`--review --check` A1–A6 fail-closed |
| 报告/工具按 N 编号或对象 id 写死，改规范要改代码 | policy `ssot_norms.norms[].evidence/applies_to` 驱动通用求值；测试用 synthetic policy 改 evidence 验证报告随配置变化；静态断言无 N 编号分支与对象名单 |
| 报告/审视重解析 YAML 产生第二口径 | `--review` 只读 manifest+policy+baseline+signoff；monkeypatch 禁止 loader；`masterdata_registry --check` 保证 manifest 与声明源一致 |

---

## 7. 执行记录

- [ ] BM-0 元数据契约与业务目录（policy + registry manifest/summary）
- [ ] BM-1 字段主控与变更事件覆盖（MDL-08 + core 29 补齐 + business 40 基线治理）
- [ ] BM-2 生命周期与删除策略统一（MDL-09）
- [ ] BM-3 合并与去重业务闭环（item 试点）
- [ ] BM-4 参考数据标准分层（MDL-10 + currency/uom 标准模板）
- [ ] BM-5 覆盖报告 CLI + 门禁/CI 接线 + 文档
- [ ] BM-6 单一事实规范审视（N1–N8 报告 + 签核台账 + 成熟度 L1–L3 + 适用性矩阵）
- [ ] BM-7 元数据模型驱动审视契约（描述符 + 投影 meta_model + A1–A6 审计 + policy evidence 驱动）
