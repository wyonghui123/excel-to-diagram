# 四个待决项：头部产品证据与决策建议

> 2026-11-22。对象：[MDM 契约 §12](./spec-master-data-governance-2026-11-22.md) 的四项待决。
> 方法沿用前两篇：**先找一手官方文档，再看是否多家一致，最后用仓内事实校验可落地性**。
> 本文只给证据与建议，**不改契约**；四项结论需产品确认后再回写 AC。

## 0. 结论速览

| # | 待决项 | 建议决策 | 置信度 |
|---|---|---|---|
| D1 | 强键命中：硬阻断还是可覆盖 | **分级**：法定标识硬阻断；伙伴外部码「阻断 + 特权覆盖」；名称类弱键只提示 | 高 |
| D2 | 水位：视图 / 物化 / 增列 | **先只读函数；瓶颈时加窄 checkpoint 表**；不建物化视图、不给 `change_events` 增列 | 高 |
| D3 | `compose` 是否有默认值 | **运行时强制显式**；用脚手架把默认值写进 YAML，而不是运行时兜底 | 高 |
| D4 | `item_xref` 是否一物多码 | **P0 保持 1:1 + 弱键提示；P1 视 EDI 需求迁移**，且先有 `primary/priority` 再自动解析 | 中高 |

---

## 1. 判据

| 判据 | 含义 |
|---|---|
| V1 官方证据 | 有一手官方文档/规范 |
| V2 多家一致 | ≥2 家头部做法相同 |
| V3 有反例边界 | 能说清不适用场景 |
| V4 可落地 | 仓内能找到承载对象/字段/函数 |

---

## 2. D1：强键命中，硬阻断还是可覆盖？

### 2.1 行业证据

| 产品 | 事实 | 档位 |
|---|---|---|
| Salesforce | Duplicate Rule 的动作只有 **Block** 或 **Allow**，两者都会弹告警；Allow 还支持对重复记录做报表。API 命中返回 `DUPLICATES_DETECTED`，并带 `allowSave` 语义 | 两档可配 |
| Oracle Fusion CDM | 录入相似/匹配数据时，按配置分为：**阻止录入**、**确认后可录入**、**复核并选择匹配项** | 三档可配 |
| NetSuite | 客户/供应商默认是**告警**；导入可开「Prevent Duplicate Records」直接**阻断**；单据号可设 **Warn and Block** | 两档可配 |
| SAP MDG | 查重步骤可配置为错误/警告/信息（BRFplus 规则），授权用户可跳过 | 三档可配（[B]，无一手页） |
| 法规类标识 | 税号、统一社会信用代码、LEI 等属于法定唯一标识，行业普遍不接受「同一标识两条主数据」 | 硬约束 |

**结论（V1 ✅ / V2 ✅ / V3 ✅ / V4 ✅）**：头部没有「全硬阻断」或「全可覆盖」，而是**按标识类型分档**。
「可覆盖」也不是无条件的：Salesforce 的 Allow 仍会告警并留痕；Oracle 的「确认后录入」需要人工确认；
NetSuite 的授权/偏好是管理员级配置，不是普通用户随手绕过。

### 2.2 建议

把「强键」再分两层，而不是一个 `block`：

| 层 | 例子 | 命中动作 | 覆盖 |
|---|---|---|---|
| L1 法定标识 | 税号、统一社会信用代码、LEI、银行账号 | **409 硬阻断** | **不允许**任何角色覆盖 |
| L2 伙伴外部码 | 客户料号、供应商料号、外部单据号 | 409 阻断 | 需 `duplicate_override` 权限 + 原因码 + 审计事件 |
| L3 名称类弱键 | 客商名称、简称 | 200 + `warn` | 仅提示，不阻断 |

落地映射（不新增概念）：

- L1 = schema 里声明为 `unique: true` 且带 `semantics.cde: true` 的键；
- L2 = `unique: true` 的其余键；
- L3 = `lookup: true, unique: false` 的键（已有 `resolve_lookup_keys`）。

**为什么不用「一律可覆盖」**：税号重复会直接破坏三单匹配与对账，且下游无法自动判定谁是主记录。
**为什么不用「一律硬阻断」**：客户/供应商料号存在合法的「一码多物」和历史换号，必须有受控通道。

### 2.3 对现有 spec 的影响

- 现有默认「强键阻断、覆盖需 reason + 审计」**方向正确**，只需补「L1 不可覆盖」和「覆盖需权限」两点；
- `duplicate-check` 响应增加 `overridable: true/false` 与 `override_permission: "duplicate_override"`；
- 审计事件增加 `attempted_override_on_legal_identity`（即使被拒绝也要留痕）。

---

## 3. D2：水位用视图、物化视图，还是增列？

### 3.1 行业证据

| 产品 | 事实 | 含义 |
|---|---|---|
| Microsoft Fabric Copy job | 「自动跟踪并管理**上一次成功运行的状态**」；按 watermark 列只取大于上次最大值的行；支持 ROWVERSION/日期/字符串 | 状态是**持久化的 checkpoint**，不是每次现算 |
| Airbyte / Fivetran 类 | 每个 stream 保存 cursor state；写入成功后才提交 state；常带重叠窗口 | 同上 |
| CDC 工程实践 | 写入成功后才推进水位；下游按主键去重 + MERGE；定期对账 | 「成功后推进」是硬要求 |
| SAP SLT / GoldenGate | 复制位点/checkpoint 表 | checkpoint 是常态 |

**没有一家用「物化视图」做水位。** 物化视图解决的是查询加速，不解决「哪一版已成功投递」这个状态语义；
物化刷新失败/延迟还会让水位倒退或跳变。

### 3.2 四条路径对比

| 路径 | 做法 | 优点 | 缺点 |
|---|---|---|---|
| A 只读函数（当前 spec） | 业务表 `version` 联 `notification_deliveries(status='delivered')` 现算 | 零迁移、零新表 | 大对象慢；无法表达「阻塞中」的历史 |
| B 窄 checkpoint 表 | `(object_type, connection_id) → synced_version, updated_at`，投递成功后 upsert | 快、可表达阻塞、可审计 | 一张新表 + 迁移 |
| C 物化视图 | 把 A 物化成视图 | 查询快 | 刷新语义与「成功后推进」冲突；不推荐 |
| D `change_events` 增 `doc_version` | 投递直接带版本 | 最直接 | 改动最大；需回填；事件表膨胀 |

### 3.3 建议

1. **P1 先走 A**：只读函数 + 按对象类型的查询；满足「水位 = 已成功投递的最新版本」。
2. **P1.1 若瓶颈**：加 **B（窄 checkpoint 表）**，迁移从 `v351` 起；投递成功事务内 upsert。
3. **不做 C**；**D 仅在引入 CDC/事件溯源时再评估**。

判断阈值的建议：单对象 > 100 万行，或水位查询 P95 > 500ms，即触发 B。
A 阶段可用 `EXPLAIN QUERY PLAN` 验证 `(object_type, object_id)` 与 `(status, received_at)` 索引命中。

**反例边界**：A 无法还原「中间版本是否投递过」；对账口径必须写「最新成功版本」，不能写「所有版本都成功」。

---

## 4. D3：`compose` 要不要默认值？

### 4.1 行业证据

| 产品 | 事实 | 是否隐式默认 |
|---|---|---|
| IBM Match 360 | 四类规则（来源偏好、来源优先级、最近更新、最高频）**显式选择**；规则都不满足时有 ultimate tiebreaker；支持实体级/属性级 | 否 |
| Informatica | Trust Framework 按属性计算信任分；survivorship 在实体、字段组、字段多级**显式配置**；数据管家可覆盖信任 | 否 |
| Oracle CDM | 有预置 survivorship（最近更新胜、最早更新胜、来源置信度最高胜），但需**选用/应用**到属性 | 有预置，但可见、可选 |
| Semarchy | consolidation 规则 + override 两阶段，均需配置 | 否 |

**结论（V1 ✅ / V2 ✅ / V3 ✅ / V4 ✅）**：头部允许「预置规则」，但预置值必须是**可见的配置**，
不是运行时悄悄兜底。运行时默认 = 隐式字段级合并，恰好是行业最反对的做法。

### 4.2 建议

- **运行时强制显式**：`mastered_by` 缺 `compose` → lint 失败、加载失败（与当前 spec 一致）。
- **降低配置成本用脚手架**：提供 `python -m meta.tools.scaffold_mastered_by --object party --field legal_name`
  ，把 `compose: [source, most_recent]` **写进 YAML**，让默认值出现在 diff 里、可 review、可改。
- **非 CDE 字段不强制**：只有 `semantics.cde: true` 的字段才要求 `mastered_by`；避免全表配置负担。

这样既保留「显式」的可审计性，又不让每个字段都手写一遍。

---

## 5. D4：`item_xref` 要不要支持一物多码？

### 5.1 行业证据

| 来源 | 事实 | 结论 |
|---|---|---|
| SAP `EINA` 采购信息记录 | 主键是 `INFNR`，同时带 `MATNR` + `LIFNR`；同一物料 + 同一供应商可因采购组织/工厂不同存在多条信息记录，每条可有不同的 `IDNLF`（供应商物料号） | **一物 × 一供应商 × 多料号是合法的** |
| GS1 | 每个不同变体/包装层级必须有独立 GTIN；同一 GTIN 可由不同供应商/渠道供货 | 标识与供货物料不是严格 1:1 |
| 零售/EDI 实践 | 同一物料对不同客户可有不同料号；同一客户料号也可能对应多个包装规格 | N:M 常见 |
| 当前仓内 `item_xref` | 唯一 `(item_id, partner_type, partner_id)`，即一物一伙伴只能一条 | **只支持 1:1** |

### 5.2 建议

| 阶段 | 做法 |
|---|---|
| P0（现在） | **不改唯一索引**；用 `partner_part_no_key`（`lookup: true`）做「同伙伴料号已存在」提示；反查多条时返回候选、要求显式选择，不静默取第一条 |
| P1（有 EDI/零售实证后） | 迁移 `v351`：唯一索引改为 `(item_id, partner_type, partner_id, part_no_normalized)`；保留 `part_no` 原文展示 |
| P1 同时 | 增加 `primary`（或 `priority`）字段：自动解析时只取 `primary` 那条；没有 `primary` 则强制人工选择 |
| 若业务确认「一码一物」 | 再加 `(partner_type, partner_id, part_no_normalized)` 唯一索引，把弱键升级为强键 |

**关键判断**：允许多码不是问题，「自动解析到哪一条」才是问题。行业做法是**用优先级/主标识消歧**，
而不是让系统猜。没有 `primary/priority` 就允许 N:M，等于把歧义推给下游。

**当前建议**：P0 不动索引（避免无实证的迁移）；先把「反查多条必须显式选择」做成硬约束（AC 建议见 §6）。

---

## 6. 建议增补的 AC（待产品确认后写入 spec）

| 编号 | 断言 |
|---|---|
| AC-MDM-22 | 法定标识（`unique + cde`）命中返回 409 `duplicate_legal_identity`；任何角色不可覆盖，拒绝也写审计 |
| AC-MDM-23 | 伙伴外部码覆盖需 `duplicate_override` 权限 + 原因码；无权限 403，有权限写审计事件 |
| AC-MDM-24 | 水位查询在 10 万行对象上 P95 < 500ms；超过阈值切换 checkpoint 表（迁移 v351+） |
| AC-MDM-25 | 缺 `compose` 的 `mastered_by` 在加载/CI 失败；脚手架生成值必须写入 YAML 并可 diff |
| AC-MDM-26 | `item_xref` 反查命中多条时返回候选列表；不得静默取第一条；自动解析仅使用 `primary` 项 |

---

## 7. 决策记录建议

| 决策 | 推荐值 | 备选 | 代价 | 再评估触发 |
|---|---|---|---|---|
| D1 强键动作 | 三级（法定硬阻断 / 外部码可覆盖 / 名称提示） | 全硬阻断；全可覆盖 | 需权限点 + 原因码 + 审计 | 出现法定标识合法复用 |
| D2 水位载体 | A → B（窄 checkpoint 表） | C 物化视图；D 增列 | B 需一张表 + 迁移 | 大对象查询超阈值 |
| D3 compose | 强制显式 + 脚手架写默认 | 运行时默认 | 需一个脚手架命令 | CDE 字段 > 50 个 |
| D4 item_xref | P0 1:1 + 弱键提示 | 立即迁移 N:M | 迁移 + `primary` 字段 | EDI/零售实证出现 |

---

## 8. 来源

- Salesforce：Data Quality（Duplicate Rules 的 Block / Allow 与告警）[A] <https://resources.docs.salesforce.com/latest/latest/en-us/sfdc/pdf/data_quality.pdf>
- Salesforce：DuplicateRule Metadata API [A] <https://developer.salesforce.com/docs/atlas.en-us.226.0.api_meta.meta/api_meta/meta_duplicaterule.htm>
- Oracle Fusion：Financials Implementation Guide — 重复数据三种处理方式（阻止 / 确认后录入 / 复核选择）[A] <https://docs.oracle.com/cd/E15586_01/fusionapps.1111/e20375/F569973AN68301.htm>
- Oracle Fusion：CDM 重复数据处理配置 [A] <http://docs.oracle.com/cd/E36909_01/fusionapps.1111/e20433/F960133AN35595.htm>
- NetSuite：Prevent Duplicate Records（导入阻断）[A] <http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_3751045493.html>
- NetSuite：Duplicate Number Warnings（Warn and Block）[A] <http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N547300.html>
- Microsoft Fabric：Incremental copy in Copy job（跟踪上次成功运行状态 + watermark 列）[A] <https://learn.microsoft.com/en-gb/Fabric/data-factory/incremental-copy-job>
- IBM Match 360：Attribute composition rules（来源偏好/优先级/最近/最高频 + ultimate tiebreaker）[A] <https://www.ibm.com/docs/en/cloud-paks/cp-data/5.2.x?topic=data-defining-attribute-composition-rules>
- IBM：属性级 survivorship 配置 [A] <https://community.ibm.com/community/user/dataops/blogs/jeff-wai/2023/03/28/more-flexible-data-survivorship>
- Informatica：MDM SaaS survivorship（Trust Framework，按属性/字段组配置，管家可覆盖）[A] <https://www.informatica.com/content/dam/informatica-cxp/techtuesdays-slides-pdf/Comprehensive%20Overview%20of%20Data%20Survivorship%20in%20MDM%20SaaS.pdf>
- Informatica：Trust Framework 属性级信任 [A] <https://sst-www.informatica.com.edgekey.net/products/master-data-management/multidomain-mdm>
- SAP：`EINA` 采购信息记录（INFNR / MATNR / LIFNR）[B] <https://sapstack.com/tables/tabledetails.php?table=EINA>
- SAP：`IDNLF` 供应商物料号 [B] <https://sapstack.com/tables/dataelements.php?field=IDNLF>
- GS1：GTIN 与贸易项目变体 [A] <https://www.gs1us.org/upcs-barcodes-prefixes/what-is-a-gtin>
