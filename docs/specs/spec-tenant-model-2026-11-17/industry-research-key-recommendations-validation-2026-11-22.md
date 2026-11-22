# 重点建议的二次验证（MDM 研究与落地判据）

> 2026-11-22。上一篇 [MDM 与集成融合](./industry-research-mdm-integration-fusion-2026-11-22.md) 与
> [头部产品深挖](./industry-research-mdm-vendors-deep-dive-2026-11-22.md) 给出了若干建议。
> 本文做二次研究：**逐条找官方证据、找反例边界、用仓内代码事实校验**，
> 结论是「7 条保留、4 处修正、0 条推翻」。
>
> **不改任何契约。** §4 的修正项若被采纳，需在 spec 里补 AC 后再实施。

## 0. 确认的重点建议（R1–R7）

| # | 建议 | 一句话 | 二次验证结论 |
|---|---|---|---|
| R1 | 单一身份层 | `uid`（对象身份）/ `business_key`（业务身份）/ `collab_identity_alias`（外部身份）三处分工，禁止第四套 ID | ✅ 保留（证据最强） |
| R2 | 不做字段级合并 | 冲突按整单裁决；需要细化时只声明「字段主控方」 | ⚠️ 保留，但必须补「合成顺序」（见 C4） |
| R3 | 先查后建 | 新建与导入共用一套查重规则，输出命中证据与强弱分级 | ⚠️ 保留，入口必须复用既有键解析（见 C3） |
| R4 | 规则即元数据 | 查重键、DQ 规则、映射码表、字段主控全部声明化，不建质量引擎 | ✅ 保留 |
| R5 | 分发作业 + 水位 | 按对象批量分发，记「已同步到的版本」，只重跑失败行 | ⚠️ 保留，水位推导路径要改（见 C1） |
| R6 | 码表复合键 | `(概念, 伙伴)` 复合键、具体压过通用、覆盖值不改类型 | ✅ 保留（MuleSoft 官方语义） |
| R7 | 校验先于分发 | 不合格不出门；分期 P0/P1/P2，明确六项不做 | ✅ 保留 |

## 1. 什么算「验证通过」

| 判据 | 含义 | 不满足时 |
|---|---|---|
| V1 官方证据 | 有一手官方文档/规范支撑 | 降级为 [B]，不进验收 |
| V2 多家一致 | ≥2 家头部做法相同（排除单厂偏好） | 标「单厂做法」，不作通用结论 |
| V3 有反例边界 | 能说清「什么场景不适用」 | 视为过度泛化，需收窄 |
| V4 可落地 | 仓内能找到承载对象/字段/函数 | 只作方向，不作排期依据 |

下文每条都按 V1–V4 打分。**未通过 V4 的不进落地清单。**

## 2. 逐条深挖

### R1 单一身份层

**行业证据**（V1 ✅ / V2 ✅ / V3 ✅ / V4 ✅）

| 产品 | 事实 | 出处 |
|---|---|---|
| SAP MDG | Key Mapping 维护「一个全局标识 + 每个系统的局部标识」，用于跨系统对同一实体 | [B] 论文转述 |
| Salesforce | `upsert` 按外部 ID 匹配；仅当外部 ID 带 Unique 且勾选大小写不敏感时，`ABC` 才匹配 `abc` | [A] |
| Informatica / Reltio | 交叉引用（cross-reference）按来源系统分命名空间；主记录与源记录分离 | [A] |

**仓内事实**：`MetaKey` 已把「业务键」拆成 `unique` / `lookup` / `primary` 三个正交属性
（[models.py](file:///d:/filework/excel-to-diagram/meta/core/models.py#L1103-L1107)），
`resolve_business_keys` / `resolve_unique_keys` / `resolve_lookup_keys` / `resolve_primary_key`
各司其职（[business_key_resolver.py](file:///d:/filework/excel-to-diagram/meta/core/business_key_resolver.py#L90-L206)）。
这已经是「身份分层」的实现基础，缺的只是外部身份那一层。
另外 `item_xref`（物料 × 伙伴 × 角色）与 `party_tax_registration`（税号）是**业务语义强标识**，
不应被别名表复制。

**反例边界**：Salesforce 的大小写规则说明「唯一性依赖归一化选项」；若不归一化，
`ABC`/`abc` 会同时存在。→ 我方 `alias_normalized` 必须只用于唯一性，展示保留原文（roadmap §3.1 已如此）。

**结论**：保留。补一条边界——**别名表只做解析，不承载业务字段**；强标识仍留在业务表。

### R2 不做字段级合并 → 字段主控 + 合成顺序

**行业证据**（V1 ✅ / V2 ✅ / V3 ✅ / V4 ⚠️）

| 产品 | 事实 |
|---|---|
| IBM Match 360 | 属性合成规则四选一：来源偏好（source preference）、来源优先级（source priority）、最近更新（most recent）、最高频（most frequent）；规则都不满足时有**最终裁决（ultimate tiebreaker）** [A] |
| Informatica | 属性级信任分；策略含 decay / max / min；**合并、源记录更新、拆分（unmerge）时都会重新应用** [A] |
| Oracle CDM | 预置 survivorship：最近更新胜、最早更新胜（history wins）、来源置信度最高胜 [A] |
| Semarchy | 两阶段：consolidation（规则合并）+ override（人工覆盖，可审计可回退）[A] |
| 行业综述 | 「survivorship 按属性、按实体域定义，本质是把治理决定编码成配置」[B] |

**关键判断**：头部把 survivorship 做成「**按属性的取值规则**」，且强调「不是系统猜、是治理决定」。
我方「字段主控方」在语义上等价，但**只有主控方没有顺序**时，会退化成「谁最后写谁赢」——
那其实就是隐式的字段级合并，恰好是最不透明的一种。

**仓内事实**：
- `item_attribute_values` 已实现「hybrid 参数可人工覆盖 + 缺失时 L2→L0 逐层回退」
  （[item_attribute_values.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/item_attribute_values.yaml#L5-L10)）；
- `vendor_invoice` 已实现「`match_status=overridden` + `override_reason` + `overridden_by` + `overridden_at`」
  （[vendor_invoice.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/vendor_invoice.yaml#L1029)，`generated_schema.sql` L5918–5922）。
这两处才是「规则值 + 人工覆盖」的正确先例。

**修正 C4（重要）**：字段主控声明必须至少包含三项，缺一不可：

```
mastered_by:
  field: legal_name
  source: SZ01            # 主控实例码
  compose: [source, most_recent, tiebreaker_keep_local]   # 顺序，逐层回退
  on_conflict: reject     # 或 accept_with_flag / manual
```

只写 `source` 不写 `compose` → 不允许进 spec（等价于隐式字段级合并）。

**结论**：保留「不做字段级合并」，但升级为「**声明式合成顺序 + 逐层回退**」，并复用 hybrid 覆盖模式。

### R3 先查后建

**行业证据**（V1 ✅ / V2 ✅ / V3 ✅ / V4 ✅）

| 产品 | 事实 |
|---|---|
| Salesforce | Matching Rule 定义「怎样算同一条」；Duplicate Rule 决定动作：**Block / Allow（可带告警）/ Report**；API 命中时返回 `DUPLICATES_DETECTED` [A] |
| Oracle Fusion | 导入批次可「批次内查重」+ 注册表去重；What-If 分析可先看会命中什么，再决定是否导入 [A] |
| Oracle FBDI | 失败后**只重跑被拒记录** [A] |
| 模糊匹配实践 | 置信度分档 → 动作不同（可能是同一实体 → 人工复核；低置信 → 保持分开）[B] |

**仓内事实**：
- 唯一性由数据库唯一索引兜底，键来自 `resolve_unique_keys`；
- 反查只开放 `lookup: true` 的键（`resolve_lookup_keys`），`business_key` / `conflict_key` 默认不开放反查；
- 没有通用查重端点，也没有「新建前提示」（`grep duplicate_check` 只命中通知订阅与个案动作，非平台级）。

**修正 C3**：查重入口**不得新增字段清单**，必须：
1. 强键 = `resolve_unique_keys`（命中即阻断或要求显式覆盖，写审计）；
2. 弱键 = 仅在 schema 显式声明 `lookup: true` 的键（命中只提示）；
3. 导入与页面共用同一个服务函数，避免「页面拦得住、Excel 导得进」。

**结论**：保留，且给出实现约束；「强弱分级」不是新概念，直接映射 `unique` 与 `lookup`。

### R4 规则即元数据

**行业证据**（V1 ✅ / V2 ✅ / V3 ✅ / V4 ⚠️）

| 来源 | 事实 |
|---|---|
| Great Expectations | 「Expectations 是数据的单元测试」，可在 CI 中跑，产出质量报告 [A] |
| Soda | 数据契约用 YAML 声明，含 schema 漂移检测；可作「断路器」在坏数据下游前阻断 [A] |
| MDM 综述 | survivorship 规则是「编码成配置的治理决定」，不是系统猜测 [B] |

**仓内事实**：
- `constraint_engine` 是**字段级**约束（`unique_scope` / `immutable` / `no_delete` / `conditional_required`），
  语义是「保存时阻断」，不是「批量扫描评分」；
- `computed_fields.apply_computed()` 是**明细行聚合到表头**（DP-04），未声明返回空
  （[computed_fields.py](file:///d:/filework/excel-to-diagram/meta/core/computed_fields.py#L40-L42)）；
- 不存在 DQ 规则表或评分表。

**修正 C2（重要）**：DQ 不能硬塞进 `constraint_engine`，两者语义不同：

| 类型 | 时机 | 失败后果 | 承载 |
|---|---|---|---|
| 保存约束 | 写入时 | 阻断事务 | `constraint_engine`（已有） |
| DQ 检查 | 批量/定时 | 只报告 + 告警 | 独立声明 + 扫描作业（新增，不建引擎） |

**结论**：保留「规则即元数据」，但分两条轨道，不合并。

### R5 分发作业 + 水位

**行业证据**（V1 ✅ / V2 ✅ / V3 ✅ / V4 ❌→需修正）

| 来源 | 事实 |
|---|---|
| Microsoft Fabric Copy job | 基于水位列（watermark）增量：每次只取大于上次最大值的行；CDC 模式则取变更 [A] |
| CDC 工程实践 | **写入成功后才推进水位**；带重叠/回看窗口；下游按主键去重 + MERGE；定期对账 [B] |
| SAP MDG | 分发作业按对象/目标系统；失败可重跑 [B] |
| Oracle FBDI | 只重跑被拒记录 [A] |

**仓内事实**：
- `change_events` 有 `origin_instance_code`，但**没有 `doc_version` 列**；
- 版本在业务表的 `version` 字段；
- 投递事实在 `notification_deliveries`（含状态、重试、回执字段）。

**修正 C1（重要）**：原建议「水位由投递表聚合推导」不成立——投递表没有版本信息。
两条可行路径：

| 路径 | 做法 | 代价 |
|---|---|---|
| A（先做） | `业务表.version` + `notification_deliveries` 成功记录，按 `(object_type, object_id, partner)` 关联，取可证明已投递的最大版本；未投递的更高版本视为「阻塞中」，水位不前进 | 零迁移；需要一次联表查询（可按对象类型建视图） |
| B（后评估） | `change_events` 增 `doc_version` 列，投递直接带版本 | 一次迁移 + 回填；需证明 A 的查询成本不可接受 |

**反例边界**：若业务表当前 version 已被后续变更覆盖，A 路径只能证明「最新版本是否投递成功」，
不能还原历史中间版本。→ 对账口径必须写「水位 = 已成功投递的最新版本」，不是「已尝试的最新版本」。

**结论**：保留「作业 + 水位」，但改为 A 路径起步，B 仅在有量测证据后考虑。

### R6 码表复合键 + 具体优先

**行业证据**（V1 ✅ / V2 ✅ / V3 ✅ / V4 ✅）

| 来源 | 事实 |
|---|---|
| MuleSoft Partner Manager | 标识 → 属性 → 复合键；同概念不同编码才用 cross-reference（仅一对一）；**伙伴覆盖全局规则用 `(概念 + 伙伴)` 复合键，具体压过通用；覆盖值必须保持 ERP 类型，不得伙伴专有** [A] |
| SAP | 值映射（value mapping）分系统维护，主数据分发时按目标系统转换 [B] |

**仓内事实**：`mapping_profile` 规划为
`{"lookups": {"uom": {"PCS": "piece"}}}`（roadmap §3.2），是**一维静态码表**，无伙伴维度、无覆盖优先级。

**结论**：保留，且升级 schema 语义（不新增表）：

```json
"lookups": {
  "uom": {
    "*":   {"PCS": "piece"},
    "P01": {"PCS": "pcs", "_note": "伙伴专有别名，值域仍须在目标枚举内"}
  }
}
```

校验规则：`*` 必须存在；伙伴条目只允许覆盖键的取值，不允许引入目标对象不存在的值（`mapping_lookup_miss`）。

### R7 校验先于分发 + 分期

**行业证据**（V1 ✅ / V2 ✅ / V3 ✅ / V4 ✅）

| 来源 | 事实 |
|---|---|
| Soda | 数据契约可作断路器：不达标则流水线在失败点停下，坏数据不外溢 [A] |
| Syndigo | 产品记录「发货前校验」（validated before it ships）[A] |
| Oracle FBDI / SAP 分发 | 导入/分发均有校验报告，失败行单独处理 [A] |

**仓内事实**：入站已有「验签 → 原始报文与哈希入证据 → 映射 → 落库」的固定顺序（S10 §3.2 规划）；
出站仅有投递与重试，**校验分散**在各业务动作里。

**结论**：保留。统一出口校验器是「同一份声明、两个消费者（保存 / 出站）」，
不是新建规则库；P0/P1/P2 分期不变。

## 3. 修正汇总

| # | 原结论 | 修正后 | 影响 |
|---|---|---|---|
| C1 | 水位由投递表聚合推导 | 投递表无版本 → 走「业务版本 + 投递成功」关联；增列仅作后手 | 改 R5 实现方案 |
| C2 | DQ 复用 `constraint_engine` | 保存约束与批量 DQ 分轨；DQ 用独立声明 + 扫描作业 | 改 R4 落点 |
| C3 | 新增平台查重入口 | 必须复用 `resolve_unique_keys` / `resolve_lookup_keys`，禁止新字段清单 | 收紧 R3 |
| C4 | 字段主控只声明来源 | 必须含 `compose` 顺序 + 逐层回退 + 冲突动作 | 补全 R2 |

另外修正两处文档表述（不影响结论）：
- `audit_derived_fields.py` 的作用是**从审计日志派生 `updated_at`**，不是派生业务字段，
  不能作为「覆盖值」的先例（正确先例是 hybrid 属性与 `match_status=overridden`）；
- `computed_fields.py` 只做**明细聚合到表头**，与主数据裁决无关。

## 4. 修订后的落地清单

| ID | 内容 | 落点 | 波次 | 验收 |
|---|---|---|---|---|
| L1 | 别名表承担 crosswalk；强标识留在业务表 | `collab_identity_alias` | W3 | 别名解析一层；冲突 409；`uid` 反查可用 |
| L2 | 复合键码表 + 具体优先 + 值域校验 | `mapping_profile.lookups` v2 | W3 | 伙伴条目覆盖通用；未命中拒绝；不引入新值 |
| L3 | 查重服务：强键阻断/可覆盖、弱键提示 | 平台 CRUD + 导入共用 | MDM-P0 | 页面与导入结果一致；提示带命中键与 uid |
| L4 | 字段主控声明（含 `compose`） | schema 声明（不建表） | MDM-P0/P1 | 未写 `compose` 的声明 CI 失败 |
| L5 | 规则值与人工覆盖分离 | hybrid 属性覆盖 + `match_status/override_*` 模式 | MDM-P1 | 覆盖可审计、可回退；重算不改人工值 |
| L6 | 分发作业 + 水位（路径 A） | `notification_deliveries` + 业务 `version` | MDM-P1 | 给定伙伴与对象可算出已同步最大版本；失败行可单独重跑 |
| L7 | 出站统一校验器 | dispatcher 共用校验 | MDM-P1 | 不达标进 `disputed` 并留证据；无绕过入口 |
| L8 | 批量 DQ 声明 + 扫描 | 独立 YAML + 作业 | MDM-P1 | 跑 3 次结果一致；只报告不写业务表 |

## 5. 仍未定的 3 个问题（需产品决策）

| 问题 | 选项 | 建议 |
|---|---|---|
| 强键命中时「阻断」还是「可显式覆盖」 | 硬阻断 / 覆盖需原因 + 审计 | 客商名称类弱键只提示；税号、外部码等强键默认阻断，覆盖需原因 |
| 水位路径 A 是否需要物化视图 | 视图 / 物化 / 增列 | 先视图；若查询成为瓶颈再物化（不先增列） |
| `compose` 的默认值 | 强制显式 / 默认 `[source, most_recent]` | 强制显式，避免「默认即隐式合并」 |

## 6. 来源

- IBM：属性合成规则（来源偏好/优先级/最近/最高频 + 最终裁决）[A] <https://www.ibm.com/docs/en/cloud-paks/cp-data/4.8.x?topic=data-defining-attribute-composition-rules>
- Informatica：MDM SaaS survivorship（信任分、decay/max/min、合并/更新/拆分时重算）[A] <https://www.informatica.com/content/dam/informatica-cxp/techtuesdays-slides-pdf/Comprehensive%20Overview%20of%20Data%20Survivorship%20in%20MDM%20SaaS.pdf>
- Informatica：属性级信任框架 [A] <https://www.informatica.com/resources/data-sheets/intelligent-mdm-saas.html>
- Oracle：Customer Data Management survivorship 预置规则 [A] <http://docs.oracle.com/en/cloud/saas/customer-data-management/fadir/survivorship-rules.html>
- Semarchy：survivorship 两阶段（consolidation + override）[A] <https://semarchy.com/doc/xdm/2025.1.9/xdm/2023.1/Install/upgrade/post-upgrade-actions.html>
- 行业综述：按属性 survivorship 与「治理决定编码为配置」[B] <https://thedatagovernor.com/mdm-matching-and-survivorship/>
- Salesforce：Matching Rule 对象参考 [A] <https://developer.salesforce.com/docs/atlas.en-us.206.0.object_reference.meta/object_reference/sforce_api_objects_matchingrule.htm>
- Salesforce：Duplicate Management 动作（Block/Allow/Report）[B] <https://salesforcedictionary.com/errors/duplicates-detected-api>
- Salesforce：upsert 与外部 ID 唯一性/大小写 [A] <https://developer.salesforce.com/docs/atlas.en-us.214.0.object_reference.meta/object_reference/sforce_api_calls_upsert.htm>
- Oracle：导入批次去重与 What-If [A] <https://docs.oracle.com/cd/E25054_01/fusionapps.1111/e20385/F459079AN2CA72.htm>
- Oracle：FBDI 只重跑被拒记录 [A] <https://docs.oracle.com/en/cloud/saas/procurement/25b/fainp/prc-file-based-data-import-fbdi.html>
- Great Expectations：Expectations 即数据单元测试 [A] <https://docs.greatexpectations.io/docs/0.18/core/introduction/introduction/>
- Soda：数据契约与断路器 [A] <https://soda.io/blog/practical-guide-data-testing-methods-tools-best-practices>
- Microsoft：Fabric Copy job 水位与 CDC 增量 [A] <https://learn.microsoft.com/en-ca/fabric/data-factory/copy-job-connectors>
- Microsoft：增量复制工作原理 [A] <https://learn.microsoft.com/sr-latn-rs/fabric/data-factory/incremental-copy-job>
- CDC 工程实践（推进水位、重叠窗口、去重 MERGE、对账）[B] <https://sarangambekar1997.github.io/data-engineering-handbook/pdf/ingestion-cdc.pdf>
- MuleSoft：Partner Manager Lookup Tables（复合键、具体优先、cross-reference 仅一对一）[A] <https://blogs.mulesoft.com/news/anypoint-partner-manager-lookup-tables/>
- SAP MDG Key Mapping（全局标识 + 各系统局部标识）[B] <https://pdfs.semanticscholar.org/dda5/f6a9d7a3b9cc36a915414c313abb852af6ba.pdf>
- 模糊匹配置信分档与动作 [B] <https://dataladder.com/fuzzy-matching-101/>
- Syndigo：校验先于分发 [A] <https://staging.syndigo.com/>
