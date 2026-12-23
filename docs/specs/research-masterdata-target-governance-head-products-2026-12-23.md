# 研究：主数据引用目标治理与反向交易依赖 —— 头部产品对标（2026-12-23）

> 状态：研究完成（输入到 [spec-masterdata-target-dependency-2026-12-23.md](spec-masterdata-target-dependency-2026-12-23.md) v1.1 复核与后续实施）
> 范围：被引用目标分类（主数据 / 参考 / 系统派生 / 豁免）、系统对象与派生只读、主数据→交易反向边与来源凭证、元数据键消费者登记、豁免/白名单/双写窗口治理、多态引用目标（location/site）、迁移双写与 parity
> 对标产品：SAP S/4HANA + MDG、Oracle Fusion Cloud / Oracle EDM、Microsoft Dynamics 365 F&O、Informatica MDM / IDMC、Stibo Systems STEP、Reltio、ServiceNow CMDB、Salesforce Platform / dbt（元数据依赖治理）
> 对应规格：`docs/specs/spec-masterdata-domain-ssot-2026-12-22.md` §2.4/§2.5（MD-TARGET / MD-DEP）、`docs/specs/spec-masterdata-target-dependency-2026-12-23.md` §3 D-MTD-13..19

---

## 0. 研究结论摘要

1. **头部产品都不靠“口头分类”，而是靠对象类型 + 结构标志把被引用对象分成三类**：可写主数据/参考数据、只读派生对象（视图/计算字段）、受管豁免（owner + 到期 + 审批）。本项目 v1.1 的 `master_data_profile` / `system_object` / `exemptions` 三分类与之一致，且“豁免必须带 owner/reason/expires_on”是行业成熟做法（ServiceNow CMDB policy、Collibra/EDM 的 policy exception）。
2. **只读性在头部产品里几乎都不是“手填的布尔”，而是由对象类型/表达式派生**：D365 数据实体 `IsReadOnly`、Salesforce formula/rollup 字段、SAP CDS 视图、Oracle 只读 VO 均由结构决定，写入口由框架拒绝。D-MTD-15（`system_object` 不落 `readonly`，由 resolver 派生并与 `write_owners` 校验一致）得到直接印证。
3. **“主数据引用交易单据”在所有头部产品中都是反模式**：SAP 的单据流（Document Flow）由交易侧指向交易侧/主数据侧，主数据不持有单据引用；D365/Salesforce 的派生字段只读且由查询/计算得出；Reltio 把交易/事件做成独立的 **Interaction** 实体挂在主体上，而不是塞进主体字段。结论：MD-DEP-01/02 默认反转正确；evidence snapshot 应是“独立、只读、可空、不驱动生命周期”的凭证引用，且优先反转、其次快照（④ 处置顺序应在 P1 实施时先评估反转可行性）。
4. **多态目标（location/site）的头部做法是“角色/profile 化 + 域内封闭枚举”，不是在每条关系上重复内联值域**：SAP IS-Retail 把门店建成 Plant（存储地点/站点）再挂 Customer 角色；Oracle 用 Inventory Organization；D365 用 Site/Warehouse。D-MTD-18（site 只写 `reference_profile: supplier_site`，值域留在 `location_domain.yaml`）与之同构，且比“关系内联 target_constraint”更少漂移面。
5. **元数据键必须有消费者且可被验证**：dbt 用 `exposures` 声明每个模型的下游，Salesforce Tooling API 提供字段级依赖查询，SAP DDIC 对字段使用处做 where-used。仅“登记消费者”还不够，头部产品的经验是**双向完备**：每个已知键都必须有消费者、每个消费者引用的键都必须已登记，缺一即失败（本项目应在 P0-1 加这条测试）。
6. **目标/依赖关系应以“生成物”形式产出，而不是维护第二份边清单**：dbt lineage、Collibra 血缘图、CMDB 关系图均由元数据自动派生并做漂移门禁。建议把 target 依赖图做成生成物 `meta/generated/masterdata_target_graph.json`，供门禁与影响分析共用（避免 F7 类硬编码边清单复活）。
7. **迁移双写窗口在头部产品里都要求“可度量 + 可回滚 + 到期关闭”**：SAP S/4 迁移 cockpit + Key Mapping/Value Mapping、Oracle EDM 的 mapping/subscription + validation、Informatica 的 cleanse→match→consolidate→publish 阶段化发布。本项目 `migration_windows`（`legacy_ref`/`new_ref`/`mode`/`rollback_switch`/`owner`/`expires_on`）+ `legacy_registry` 派生 parity 的方向正确，但需补“每个窗口必须登记 parity 指标与归档报告、closed 时同步删除旧列/旧关系”。
8. **治理门禁应分级（ERROR 阻断新增 + WARN 提示存量到期/未消费）并产出单页健康报告**：CMDB health dashboard、EDM validation report 都是这样做的；只在过期后 ERROR 会让存量豁免“到期才爆”，建议在到期前 30/60 天 WARN。

---

## 1. 逐产品拆解

### 1.1 SAP S/4HANA + SAP MDG

**模型要点**

- MDG 区分主数据域（Customer / Supplier / Material / Financial / Custom）与配置/定制数据（Customizing），并要求每个域有 data model、validation、workflow、key/value mapping。
- 组织与地点类对象（Plant、Storage Location、Store）是结构化主数据，引用它们的是角色关系（销售组织/采购组织/存储地点），值域由组织主数据本身承载，不在引用方重复枚举。
- 派生/只读内容（CDS 视图、分析视图）在 ABAP DDIC 层是只读对象，不可写。
- 主数据不保存交易实例引用；反向追溯由交易侧的单据流/查询完成。
- 迁移期用 Key Mapping（旧 key → 新 key）与 Value Mapping（旧值 → 新值）做并存映射，并用迁移 cockpit 出对账结果；并存期通过 CVI 一致性校验拦截不一致。

**对本项目的启示**

- 值域单一真源在“域配置/主数据对象”，引用方只声明 profile（D-MTD-18 正确）。
- 系统对象（视图）必须是 `object_type: view`/`auto_crud: false` 且不注册写入入口（已写入 MD-TARGET-03 校验）。
- 双写窗口应显式覆盖“key 映射”（旧字段 → 新关系），并强制 parity 报告归档；`rollback_switch` 作为控制参数读取（项目已有 `meta/core/parameter_reader.py` 先例，建议直接沿用，关闭附录 D 第 3 项）。
- CVI 的教训：并存期必须有强一致性 gate，不允许“后写覆盖”。

### 1.2 Oracle Fusion Cloud / Oracle EDM

**模型要点**

- EDM 以“维度/层次 + 节点类型 + 派生节点”建模参考数据；派生节点/计算节点由规则生成、不可直接维护；每个层次有校验规则与版本。
- 主数据/参考数据的发布走 subscription（向下游推送），而不是让下游反向把交易数据写回主数据。
- 只读视图（Read-only VO）与可写实体在元数据层区分，写操作被框架拒绝。
- 治理侧对例外（policy exception）要求 owner 与复核周期。

**对本项目的启示**

- “派生对象只读”应是结构属性而非注释（支持 D-MTD-15）。
- 参考数据/配置数据要有独立 profile 与 owner（§4.2 处置矩阵与之一致）。
- 例外必须带到期复核（与 `masterdata_baselines.yaml` 的 `expires_on`/`approved_by`/`decision_ref` 对齐）。

### 1.3 Microsoft Dynamics 365 F&O

**模型要点**

- Legal entity（法人）是组织模型的一等对象，Operating unit 是角色维度；只读视图通过数据实体 `IsReadOnly` 暴露，写路径被 AOS 拒绝。
- 虚拟公司（virtual company）用于跨法人查询，不复制数据。
- 数据实体区分可写与只读，派生/计算字段不可写。

**对本项目的启示**

- `org_legal_entity` 作为 `derived_view`（`derived_from: org` + `constraint: org_kind=legal_entity`）且禁止被关系作为目标，与 D365 的 legal entity/只读实体分层一致（MD-ORG-02 正确）。
- 只读派生 + 写入口校验（MD-TARGET-03 的 auto_crud/actions 检查）应保留为硬门禁。

### 1.4 Informatica MDM / IDMC

**模型要点**

- 主线：抽取 → 清洗 → 匹配 → 合并（trust/survivorship）→ 发布；发布是“推给下游”，下游不反向污染主数据。
- 血缘/来源（lineage、source system）是一等元数据，用于审计“这个值来自哪张单据/哪个系统”。
- 参考数据 360 把参考数据作为独立域治理，不混入业务主数据。

**对本项目的启示**

- evidence snapshot 的定位就是“来源凭证”：只保留来源单据引用与展示所需快照字段，不参与业务校验、不驱动生命周期（与 §4.1.2 语义边界一致）。
- 来源/血缘类元数据应可被审计查询，但不应成为写回通道（字段 `readonly` + `on_delete: set_null` 的结构约束正确）。

### 1.5 Stibo Systems STEP

**模型要点**

- 实体类型（entity type）+ 引用类型（reference type）分离；交叉引用（cross-reference）方向明确、类型受限。
- 派生属性（derived/calculated attribute）由表达式定义、只读。
- 参考数据集合有版本与变更历史。

**对本项目的启示**

- 关系元数据应有封闭枚举（`reference_kind` 只允许 `evidence_snapshot`），并在 `relation_contract` 单点校验（D-MTD-17 正确）。
- 域策略配置带 `version: 1` 与封闭键校验是合理的最小版本化（已写入 §4.1.3）。

### 1.6 Reltio

**模型要点**

- 除实体（Entity）外，提供 **Interaction** 实体承载交易/事件（如订单、工单、拜访），Interaction 挂在实体上但有自己的生命周期与保留策略，不写入实体主记录。
- 实体属性区分可写与派生，派生值由规则计算。

**对本项目的启示**

- 这是“主数据不持有交易引用”的最清晰替代方案：需要保留来源单据时，应做成独立交互/凭证引用（只读、可空、set null），而不是让主数据字段参与业务约束；若 `supplier_lifecycle_process` 本身是交易对象，优先把引用反转（流程 → 资格），仅合规留痕时才用 evidence snapshot。

### 1.7 ServiceNow CMDB

**模型要点**

- CI 类（class）有继承与依赖关系类型（relationship type），关系方向是元数据；依赖值（dependent value）由类定义约束。
- CMDB Data Manager 用策略（policy）定义纳入/排除范围，排除项需理由与复核；健康度看板（CMDB health）对“缺 owner/过期/未分类”做分级告警。

**对本项目的启示**

- 目标三分类的“未分类即 ERROR”对应 CMDB 的 class 强制；豁免/排除必须带理由与复核（`exemptions` 已要求）。
- 建议补“到期前预警 + 单页健康报告”（见 §3 R-1/R-10），把治理从“过期爆红”前移为“到期前提示”。

### 1.8 Salesforce Platform / dbt（元数据依赖治理）

**模型要点**

- Salesforce：formula/rollup 字段天然只读；Tooling API 可查字段级依赖，元数据变更前可做影响分析；关系字段有删除行为（clear/restrict/cascade）声明。
- dbt：`exposures` 显式声明下游消费者，CI 可校验引用有效性；`ref()` 形成 DAG，lineage 由图生成。

**对本项目的启示**

- `declaration_consumers.CONSUMERS` 是“exposures”的等价物；应加双向完备测试（已知键 ⊆ 有消费者，消费者键 ⊆ 已知键）。
- 依赖图应作为生成物（DAG）产出并做漂移门禁，而不是手写边清单（见 §3 R-4）。

---

## 2. 横向对比（能力 × 产品）

| 能力 | SAP MDG/S4 | Oracle EDM | D365 F&O | Informatica | STEP | Reltio | CMDB | 本项目 v1.1 |
|---|---|---|---|---|---|---|---|---|
| 被引用对象分类 | 主数据域 / 配置 | 维度/层次/派生节点 | 实体/只读实体 | 主数据/参考数据 | entity/reference | Entity/Interaction | CI class | 三分类 + 豁免（已覆盖） |
| 只读派生而非手填 | 是（DDIC/CDS） | 是（派生节点/RO VO） | 是（IsReadOnly） | 是 | 是（derived attr） | 是 | 是（类定义） | 是（D-MTD-15） |
| 主数据不持交易引用 | 是 | 是 | 是 | 是（发布单向） | 是 | 是（Interaction 独立） | 是 | 是（MD-DEP-01/02） |
| 来源凭证只读可空 | 单据流（交易侧） | 审计/版本 | 只读实体 | lineage | 变更历史 | Interaction | 审计 | evidence_snapshot（结构单点） |
| 值域单点（不内联） | 组织/配置主数据 | 层次/节点类型 | 组织/站点实体 | 参考数据 | reference set | 实体字典 | dependent value | `reference_profile`（D-MTD-18） |
| 元数据键→消费者可验证 | DDIC where-used | 元数据仓库 | 数据实体元数据 | 血缘 | 元数据 | 元数据 | 关系类型 | `declaration_consumers`（D-MTD-14，需补双向测试） |
| 依赖图作为生成物 | 是 | 是 | 是 | 是 | 是 | 是 | 是 | 尚未产出（建议 R-4） |
| 例外带 owner/到期/审批 | 是 | 是 | 是 | 是 | 是 | 是 | 是 | 是（复用 `masterdata_baselines.yaml`） |
| 到期前预警 + 健康报告 | 是 | 是 | 部分 | 是 | 是 | 是 | 是 | 仅过期 ERROR（建议 R-1/R-10） |
| 双写窗口可度量/可回滚/到期关 | 是（cockpit + key/value mapping） | 是（mapping+validation） | 是 | 是（阶段化发布） | 是 | 是 | 是 | 配置已定，缺 parity 指标/关闭动作约束（建议 R-8/R-9） |

---

## 3. 建议（按优先级）

| # | 建议 | 对应头部实践 | 落点 | 优先级 |
|---|---|---|---|---|
| R-1 | 豁免/白名单/双写窗口在到期前 30/60 天出 WARN，过期后 ERROR；季度输出一次治理健康报告（分类计数、未分类、即将到期、未消费键） | CMDB health、EDM validation report | `masterdata_target_contract` + `masterdata_meta_gate` 聚合输出 | P0 可做（成本低） |
| R-2 | 维持 D-MTD-15：`readonly` 只派生不落键；校验派生值不与 `write_owners.readonly` 冲突，且派生只读对象不得有写入入口（auto_crud/actions） | D365 IsReadOnly、Salesforce formula、SAP CDS | 已有（MD-TARGET-03） | 已覆盖 |
| R-3 | ④ `supplier_qualification -> supplier_lifecycle_process`：实施时先评估反转（流程 → 资格）可行性；仅当合规要求保留来源单据时才降级 evidence_snapshot，且字段不得参与业务校验/写路径 | Reltio Interaction、SAP 单据流 | spec §4.3 ④ + P1-1 | P1 |
| R-4 | 新增生成物 `meta/generated/masterdata_target_graph.json`（节点：object→分类/owner；边：source→target、cardinality、enforcement、reference_kind、是否 evidence_snapshot），注册进生成物注册表并加漂移门禁；MD-TARGET-01/MD-DEP-01 与影响分析都消费它 | dbt lineage、Collibra 血缘、CMDB 关系图 | spec §4.6/§6.3，新增 D-MTD-20 | P0 |
| R-5 | P0-1 的 declaration gate 增加“双向完备”：`KNOWN_KEYS`（含嵌套键）与 `CONSUMERS` 双向覆盖，缺一失败；禁止只登记新增键而不扫存量 | dbt exposures、Tooling API 依赖 | `meta/core/declaration_consumers.py` + 测试 | P0 |
| R-6 | `location_domain.yaml` 的 `reference_profiles` 做封闭集合校验，且每个 profile 必须至少被一条关系/字段引用（防“写了没人读”的僵尸 profile） | STEP reference set、EDM 节点类型 | `location_domain` 校验 + pack | P1 |
| R-7 | 域策略配置条目统一补 `decision_ref`（与基线审批字段对齐），避免 reason 自证；`version` 与封闭键校验保留 | EDM 版本、MDG 审批 | spec §4.1.3 | P0（随配置落地） |
| R-8 | 每个 `migration_windows` 条目强制登记 parity 指标（行数一致/空值/孤儿数）与归档路径，`closed` 时必须同时：旧列已删、`legacy_registry` 条目已标 `legacy_readonly`/移除、窗口标 closed | S/4 迁移 cockpit、EDM validation | spec §6.2 + pack 校验 | P1 |
| R-9 | 迁移顺序固定为 expand→contract：先建新对象/新引用并双写，再切读，最后删旧列；窗口期内旧字段 `legacy_readonly` 且无写入入口 | expand-contract、CVI 并存 gate | spec §6.2 文字已接近，补“旧字段无写入入口”硬校验 | P1 |
| R-10 | `rollback_switch` 统一走 `meta/core/parameter_reader.py`（项目既有控制参数单点），关闭附录 D 第 3 项 | SAP 控制参数/开关 | spec §9 附录 D | P1-1 前定案 |

**不建议做的（头部产品也无先例）**

- 不新增“平行边清单/平行基线”（v1.1 已禁止）。
- 不在关系上内联值域枚举（v1.1 已禁止）。
- 不为主数据字段做“交易单据引用 + 业务约束”（如 ④ 若降级快照，必须无 `role_constraint`、无写路径）。
- 不手改生成物（图、注册表、索引）——一律生成器 + 漂移门禁。

---

## 4. 与 v1.1 决策的对照

| 决策 | 头部产品印证 | 结论 |
|---|---|---|
| D-MTD-13 单一域策略配置 | STEP reference data set / EDM 版本 | 保持；补 `decision_ref`（R-7） |
| D-MTD-14 消费者登记 | dbt exposures / DDIC where-used | 保持；补双向完备测试（R-5） |
| D-MTD-15 readonly 派生 | D365 IsReadOnly / formula 字段 | 完全一致 |
| D-MTD-16 复用统一基线 + parity 派生 | CMDB policy / cockpit 对账 | 保持；补 parity 指标与关闭动作（R-8） |
| D-MTD-17 职责分层、无硬编码边 | 头部产品均以元数据 + 生成物驱动 | 保持；补依赖图生成物（R-4） |
| D-MTD-18 site 只写 reference_profile | SAP Store=Plant+Customer、Oracle Inv Org | 保持；补 profile 被引用校验（R-6） |
| D-MTD-19 新 profile 对象生成物完整 | MG-04 类权限种子门禁 | 保持 |

---

## 5. 参考（概念层面，无外链）

- SAP S/4HANA + SAP MDG：Business Partner / 组织主数据 / MDG data model 与 Key-Value Mapping / CDS 只读视图
- Oracle Fusion Cloud + Oracle EDM：维度层次与派生节点、subscription 发布、只读 VO
- Microsoft Dynamics 365 F&O：Legal entity / data entity `IsReadOnly` / 虚拟公司
- Informatica MDM / IDMC：清洗-匹配-合并-发布流水线、血缘与参考数据 360
- Stibo Systems STEP：entity type / reference type / derived attribute / reference data set
- Reltio：Entity 与 Interaction 分离
- ServiceNow CMDB：CI class、relationship type、CMDB Data Manager、CMDB health
- Salesforce Platform / dbt：formula 只读字段、Tooling API 依赖、dbt exposures 与 lineage
