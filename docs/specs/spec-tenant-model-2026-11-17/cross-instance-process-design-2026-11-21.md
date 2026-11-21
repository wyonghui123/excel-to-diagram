# 跨实例 / 跨租户流程设计（Quotation → 寻源 → PO → Payment）

> 2026-11-21。回答：全流程能否在开发期不假设上下游同实例，而把「是否拆分」推到部署期。
> 相关：[architecture-rebaseline-2026-11-21.md](./architecture-rebaseline-2026-11-21.md)、
> [db-native-multitenancy-2026-11-21.md](./db-native-multitenancy-2026-11-21.md)

## 0. 结论

**可以，但要把「契约」和「绑定」分开：契约在开发期，绑定在部署期。**

- 开发期必须确定：每一步产出什么文档、什么状态机、消息长什么样、失败怎么补偿；
- 部署期才确定：这一步是本地调用还是跨系统消息、对端地址是什么、用哪个适配器。

只要守住这一条，同一份流程定义可以在「全同实例」和「跨 3 个实例」两种拓扑下运行，而不需要为拆分写第二套流程。反之，如果开发期把「上下游能直接 JOIN」写进代码，部署期的任何拆分都会退化成定制集成。

## 1. 问题的本质：两个正交的轴

| 轴 | 决定什么 | 例子 |
|---|---|---|
| **数据位置** | 某条数据存在哪个库 | 客户 A 的 PO 在实例 1 |
| **流程位置** | 某个处理动作由谁执行 | 寻源由集团实例执行，PO 由事业部实例执行 |

我们此前的 Pool/Silo 讨论只处理了第一个轴；本问题引入第二个轴。两者可以任意组合：

1. **同实例同租户**：本地事务，零消息；
2. **跨实例同租户**（组织拆分，本问题的典型场景）；
3. **跨租户**（经销商 ↔ 供应商，B2B）。

**关键判断：这三种拓扑必须是同一个流程定义的三种绑定，而不是三个产品。**

## 2. 五条设计原则

### P1 文档即边界
跨边界只交换「文档 + 状态」，不共享行、不共享表。采购域天然符合：RFQ、报价、PO、收货、发票本来就是可邮寄的单据。**能在纸上寄给对方的东西，才能跨实例。**

### P2 引用而不连接
跨边界的引用一律用**全局身份**：`(system_id, doc_type, doc_no, version)`。

- 本地 FK 允许为空（本实例不持有对端行）；
- **禁止跨边界 JOIN**：需要对方字段时，在本端存**快照列**（见 P5）；
- 现有 schema 已有 `source_doc_type` / `source_doc_id` / `source_doc_no` 的惯例（`delivery`、`inventory_transaction`、`demand_trace_link` 等 10+ 张表），这是很好的起点，缺的是 `system_id` 与 `version`。

### P3 每个跳点都是一个 Port
每个「上游产出 → 下游消费」处定义协作端口，两种实现：

| 实现 | 何时用 | 语义 |
|---|---|---|
| `LocalPort` | 同实例 | 同一事务内直接调用，秒级完成 |
| `RemotePort` | 跨实例 / 跨租户 | 写 outbox → 投递 → 对端 inbox → 回执 |

**流程代码只依赖端口接口。** 选择哪个实现在启动时按拓扑清单装配，这是「部署期决定」的落点。

### P4 状态机显式化：内部态与外部态
下游单据必须有可被外部驱动的状态：`draft → sent → accepted / rejected → closed`，并允许 `timeout / disputed`。

- 本地模式：`sent → accepted` 由 `LocalPort` 在一个事务链里瞬间推进；
- 拆分模式：同样的状态由回执驱动。

如果状态机里没有 `sent`，本地实现会「看起来正常」，一旦拆分就没有落点——这是最常见的返工原因。

### P5 快照 + 幂等 + 可对账
- **快照**：PO 上冻结供应商名称、税率、单价；不跨实例实时读主数据（否则对端改名会污染历史单据）。
- **幂等**：每条跨界消息带 `idempotency_key = (system_id, doc_no, version, action)`，重复投递不产生重复单据。
- **对账**：双方各存一份「已发送 / 已接收」台账，差异可查询。没有对账的集成，出问题只能靠人肉猜。

## 3. 参考模型（一个跳点）

```
上游单据(本地事务) ──完成──> Outbox(correlation_id, idempotency_key)
                                   │
                        ┌──────────┴──────────┐
                  LocalPort                RemotePort
                 (同库直调)              (HTTP/消息 + 重试)
                        │                     │
                        └──────────┬──────────┘
                                   ▼
                    下游单据 draft→sent→accepted
                                   │
                              回执 / 补偿
```

**本地模式不是「没有集成」，而是「集成的本地实现」**——它必须满足同一份契约测试，否则两条路径必然分叉。

## 4. 拓扑解析：清单 + 注册表

- **拓扑清单**（部署期）：`tenant_id → step → instance_id`。例如：租户 A 的 `sourcing` 在实例 2，`po` 在实例 1。
- **能力注册表**（运行期）：按 `(tenant_id, step)` 查对端；查不到则回落到本地。
- 这相当于把 GitLab Cells 的 HTTP Router、ServiceNow 的实例路由搬到流程维度：**调用方不写地址，只写「我要这一步」。**

清单不进入业务代码，只进入部署配置；代码里出现实例地址即违规。

## 5. 一致性与补偿

- **不引入分布式事务**：跨边界一律 Saga（正向推进 + 反向补偿），补偿动作本身也要幂等；
- **超时不是失败**：`sent` 超时进入 `disputed`，由人工或对账任务裁决，不能自动回滚已发出的单据；
- **跨租户（B2B）** 多一层：对方可能否认收到。因此 `RemotePort` 必须有「送达凭证」（签名回执），而不是仅靠 200 OK。

## 6. 对现有代码的最小改动清单

| # | 改动 | 说明 |
|---|---|---|
| 1 | 单据增加 `system_id`（默认本实例） | 与现有 `source_doc_no` 组合成全局身份 |
| 2 | 单据增加 `doc_version` | 支持对端按版本幂等与冲突检测 |
| 3 | 引入 `CollaborationPort` 接口 + `LocalPort` 实现 | 先只做本地实现，流程零行为变化 |
| 4 | 关键单据补外部态（`sent/accepted/rejected/disputed`） | 本地模式下由 LocalPort 自动推进 |
| 5 | `outbox` 表（第一阶段只写不投） | 为将来 RemotePort 留出审计与重放能力 |
| 6 | 快照列（供应商名/税/价） | 避免跨实例实时读主数据 |
| 7 | **双模式契约测试** | 同一 E2E 用例跑「同库」与「双库」两遍，断言一致 |

第 1–5 项都是加法，不改变现有行为；第 7 项才是保证「开发期不假设」兑现的机制。

## 7. 为什么不能只在部署期做集成

如果开发期按「同实例」写死，部署期拆分需要补的是：身份映射、状态机缺口、主数据读取、事务边界、失败补偿、对账。这六件事没有一件能在部署配置里补出来——**它们必须在代码结构里预留位置**。

所以准确的说法是：

> 「是否拆分」是部署期决定；「拆分后还能不能跑」是开发期决定的。

## 8. 验收标准

1. 同一份流程定义，零代码改动，在「单实例」与「三实例」两种拓扑下跑通同一组 E2E 断言；
2. 人为切断跨实例链路 30 分钟，恢复后自动补齐且不产生重复单据；
3. 任一跳点的本地实现与远端实现共用同一份契约测试（`LocalPort` 与 `RemotePort` 参数化跑）。

## 9. 反模式

| 反模式 | 后果 |
|---|---|
| 流程代码直接 `SELECT ... JOIN` 下游表 | 拆分时整段重写 |
| 用自增 ID 作为跨边界身份 | 实例间 ID 必然冲突 |
| 没有 `sent` 态，只在本地瞬间成功 | 拆分后无落点，状态机要重做 |
| 集成在部署期拼装（点对点脚本） | N 个租户 × M 个跳点的组合爆炸 |
| 把对端地址写进业务配置表 | 拓扑变更要改数据 |

## 10. 待决问题

1. **主数据归属**：供应商/物料谁是权威？建议一租户一权威，其余为快照。
2. **单据编号唯一性**：`doc_no` 是否需要跨实例全局唯一（含实例前缀）。
3. **金额与税**：跨系统时以哪一方的计算为准（建议：发出方为准，接收方只校验）。
4. **跨租户的信任模型**：是平台代管（平台做中间人）还是双方直连（各自暴露 API）。

## 11. 哪些对象需要 `system_id`（判定规则与候选清单）

`system_id` **不是加给所有业务对象的**，只加给「边界对象」。给内部对象加列只是噪声；漏给边界对象加，则拆分时无法定位上游。

### 11.1 三类对象

| 类 | 判据 | 是否带 `system_id` |
|---|---|---|
| **边界对象（单据头）** | 有独立单号 + 有生命周期状态 + 可打印/可发送 + 有行子表 | **是**（本单据的发布系统） |
| **内部对象** | 仅为父单据的分解/派生（行、排程、分摊、流水、追溯边） | 否（继承父单据） |
| **引用型主数据** | 被边界对象引用，且可能由他系统拥有（供应商、物料、价格、单位换算） | 引用处存 `source_system_id` + 快照 |

**注意这里刻意不按「哪些 BO 会跨租户」来分类。** 那是部署期才知道的事；按它分类等于把部署知识写回代码，正是要避免的。

### 11.2 候选清单（从 `meta/schemas` 现有结构推导）

**边界对象（建议带 `system_id`，需业务确认）**
`sales_quotation`、`purchase_order`、`purchase_contract`、`sales_order`、`purchase_receipt_delivery`、`receipt`、`vendor_invoice`、`customer_invoice`、`service_request`、`transfer_order`、`fulfillment_order`

**内部对象（明确不加）**
`*_line`、`*_schedule`、`allocation_result`、`inventory_transaction`、`demand_trace_link`、`doc_flow_edges`

**引用型（在引用处带来源系统）**
`party` / `supplier`、`item`、`price` / `rate_table`、`uom_conversion`

### 11.3 现有字段已经覆盖了一半

实测现有 schema 已有可复用的契约字段：

| 已有字段 | 出现位置 | 作用 |
|---|---|---|
| `revision_no` | `purchase_order`、`sales_quotation` | 版本维度已具备 |
| `customer_reference_no` / `supplier_reference_no` | 同上 | 「对方的单号」惯例已存在 |
| `source_doc_type` / `source_doc_id` / `source_doc_no` | 10+ 张表 | 松散引用已成型 |

**唯一缺的是「来源系统」这一维**：`source_system_id`。补上它，现有引用就从「本地引用」升级为「可跨实例引用」，改动量很小。

### 11.4 需要拍板的三件事

1. 上面 11 个边界对象是否完整（是否有遗漏的单据头，例如寻源 RFQ、付款申请）；
2. `system_id` 取值用实例编码还是租户编码（建议实例编码，租户可变、实例相对稳定）；
3. 行表是否允许带 `system_id`（建议禁止，统一从单据头继承，避免两处不一致）。

> **§12 修订**：核实头部产品后，更优形态是「全局唯一 `uid` + 仅引用侧记 `source_system_id`」，单据头可以完全不新增 `system_id`。§11 保留为备选（需要追究「谁发布的」时使用）。

## 12. 头部产品怎么做身份标识（一手核实）

### 12.1 三种形态

| 形态 | 做法 | 代表 | 官方依据 |
|---|---|---|---|
| **A 列在对象上** | 单据/引用上带系统维度列 | SAP `LOGSYS`（**只出现在文档引用类对象**，不是每张单据）；GitLab Cells 的 `organization_id` 分片列 | SAP DDIC；GitLab sharding 文档 |
| **B 独立映射表** | 业务表不动，另建映射表 | Odoo `ir_model_data`（`module.name` ↔ `model + res_id`，用于外部 ID/升级/导入导出）；Informatica MDM `XREF`（`ROWID_SYSTEM + PKEY_SRC_OBJECT`） | Odoo Glossary；Informatica Data Steward Guide |
| **C 不记录，靠全局唯一 ID + 上下文** | ID 本身全局唯一，租户/实例由令牌、域名或连接决定 | Shopify（商品 id 跨店铺也不重复，GID 不含 shop）；Stripe（opaque id，账户由 API key / `Stripe-Account` 决定）；Salesforce（记录 ID 仅承诺是对象主键，跨 org 靠 External ID，而 External ID 是**同步用途**） | Shopify dev docs；Stripe API/Connect；Salesforce field types |

另有一类「身份自带系统维度」的字符串方案：AWS ARN（`arn:...:region:account-id:resource`）把账户直接嵌进标识本身。

### 12.2 结论

1. **主流不是「每张单据加 system_id」**。SAP 只把 `LOGSYS` 放在需要判断归属的**引用**上；GitLab 的 gid 是运行时拼出来的、不落库。
2. **独立映射表只用于「多源异构汇聚/外部对账」**（Odoo 的外部 ID、Informatica 的源系统键），不用于表达「这条数据归谁」。
3. **最隐式的是 C**：全局唯一 ID + 凭据定租户。前提是发号受控（ID 不自增、不撞号），且调用方始终带上下文。
4. Salesforce 的教训值得记：**External ID 不是身份归属**，官方定位是「存外部系统的记录 ID，供导入/集成/upsert 匹配」。把它当身份用，会在对端换号时失效。

### 12.3 对「独立映射表」这个想法的评估

你的设想（单据表不动，另一张表存 `对象主键 + 实例标识`）有真实先例，但要注意它解决的是**别的问题**：

| 维度 | 列在对象上 | 独立映射表 |
|---|---|---|
| 业务表改动 | 11 张表各一列 | 零 |
| 查询成本 | 直接读列 | 每次跨边界要 join |
| 失效形态 | 漏加列（编译/DDL 期可见） | **漏插映射行**（运行期静默，fail-open） |
| 与数据搬迁的原子性 | 同表，天然一致 | 需两表同步，多一个失败点 |
| 适用场景 | 数据归属 | 多源对账、外部 ID、导入导出 |

**映射表最大的问题不是性能，是 fail-open**：没有映射行时，系统只能当成「本地对象」处理——这与我们刚解决的「租户表漏登记」是同一类错误形态。

如果采用它，必须配套两条硬约束，否则会重演：
1. **自动写入**：由框架在插入边界对象时自动写映射行（不是靠开发者记得）；
2. **强校验**：CI/测试断言「每个边界单据必有映射行」，缺失即失败。

### 12.4 建议（结合我们的现状）

**推荐形态 C+：全局唯一 `uid` + 引用侧 `source_system_id`。**

- 11 个边界单据头增加 `uid`（ULID 或 `实例码-序号`），**不加 `system_id`**；
- 现有 10+ 张带 `source_doc_type/no` 的引用表，只补一列 `source_system_id`；
- 内部 ID（整型自增）保持不变，本地 FK 继续用，跨边界引用一律用 `uid`。

理由：
1. 与 Shopify/Stripe/Salesforce 的取向一致，是行业主流；
2. 只有「引用侧」需要知道来源系统——这与 SAP 只在引用上放 `LOGSYS` 的做法一致；
3. 不需要在 11 张表各加一个「永远等于本实例」的列（那是冗余）；
4. 避免映射表的 fail-open 与两表原子性风险。

代价：`uid` 需要在既有 11 张表上回填（行数可控），并保证发号器不撞号（ULID 天然满足；`实例码-序号` 需实例码唯一）。

### 12.5 三个容易混淆的点（澄清）

**Q1：现在的 `id` 不就是 UID 吗？**

不是。现在的 `id` 是**单库自增整数**，只在本地唯一。实例 A 的 PO `id=100` 与实例 B 的 PO `id=100` 会同时存在，拆开后无法区分。所以缺的不是「唯一性」，而是「**跨实例唯一性**」。

**Q2：要不要把主键全部换成 UUID？**

不建议。代价是全部外键、索引、API 契约、测试一起改；而跨实例身份只在**边界**需要。行业做法是两套并存：本地 `id`（整型，做 join）+ 全局 `uid`（跨界引用）。Odoo 的 `res_id` 与 external id、GitLab 的内部 id 与 `gid` 都是这个模式。

**Q3：引用表到底补 `source_system_id` 还是 `source_doc_uid`？**

**补 `source_doc_uid` 更正确**，`source_system_id` 只是它的替代品。取决于 `uid` 的形态：

| `uid` 形态 | 例子 | 引用处要补什么 |
|---|---|---|
| **可解析**（推荐） | `SZ01-PO-000123`（实例码 + 类型 + 序号） | **零新增列**：把现有 `source_doc_no` 的语义升级为 `source_doc_uid` |
| 不可解析（纯 ULID） | `01J8Z...` | 必须补 `source_system_id`，否则不知道该去哪个实例查 |

结论：**选可解析 uid，就不需要 `source_system_id`**——实例归属直接从 uid 前缀解析，路由和追责都够了。人看的单号（`PO-2026-0001`）继续保留，两者可以不同。

### 12.6 更多独立核实（跨机构标准与传统系统）

| 系统/标准 | 本地 ID | 全局标识 | 引用侧存什么 | 官方依据 |
|---|---|---|---|---|
| **HL7 FHIR** | `Resource.id` 原文限定「同一服务器内同类型资源唯一」 | 跨服务器引用必须用**绝对 URL**；或 `Reference.identifier`（业务标识） | 绝对 URL / Business Identifier | [FHIR R5 Resource](https://www.hl7.org/fhir/R5/resource.html)、[References](https://www.hl7.org/fhir/R5/references.html) |
| **HL7 v2** | 标识符值本身 | **assigning authority**（命名空间）给出唯一性，官方原文即「This scheme gives the identifier uniqueness」 | 值 + assigning authority | [IHE TF 附录 E](https://profiles.ihe.net/ITI/TF/Volume2/ch-E.html) |
| **Peppol / UBL** | `cbc:ID` 只在**卖方记录范围**内唯一 | 叠加发送方 participant ID（endpoint）才全局唯一；UBL 另有可选 `cbc:UUID`（PINT-SG 强制） | ID + 发送方身份 | [Peppol BIS 3.0](https://docs.peppol.eu/poacc/billing/3.0/syntax/ubl-invoice/) |
| **Oracle NetSuite** | `internalid`（系统内） | `externalid`（外部应用设置） | 两个身份维度并存；upsert 只按 externalId 匹配，且禁止传 internalid | [NetSuite IDs](https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N3432681.html) |
| **SAP** | 数值主键 + `LOGSYS`（引用侧） | GUID 字段（`GUID_16`/`RAW16`） | 两套并存 | 公开字典页需登录，**未找到一手来源** |
| **DICOM** | 无独立本地键 | `SOP Instance UID` = 组织根 + 唯一后缀，跨站点/厂商/设备唯一 | UID 即身份 | [DICOM PS3.5 §9](https://dicom.nema.org/medical/dicom/current/output/chtml/part05/chapter_9.html) |

**反例（值得知道代价）**：Microsoft Dataverse 直接用**全局 GUID 当主键**，官方推荐用 alternate key（业务列唯一组合）来接外部系统，理由写得很直白——**「external system doesn't store the GUID IDs」**（[alternate keys](https://learn.microsoft.com/en-us/power-apps/maker/data-platform/define-alternate-keys-reference-records)）。GUID 主键的问题是不可读、索引膨胀，最终仍要补一层业务键。

### 12.7 判断

1. **「本地 id + 全局标识 + 引用存全局标识」是跨机构系统的主流做法**，不是我们自创：FHIR、HL7 v2、Peppol、NetSuite、SAP 全部如此。
2. 我们的「可解析 uid（实例码-类型-序号）」对应的是 **HL7 v2 的 assigning authority** 与 **Peppol 的 ID + 发送方**：靠命名空间获得全局唯一。纯 ULID 对应 DICOM 的路线：全局唯一但不可解析、不可路由。
3. 反面教材是 Dataverse：一步到位用 GUID 主键，最后还得补业务键接外部系统——**先做全局主键，往往等于做两次**。
4. 因此 12.4 的方案（本地 id 不动 + 11 张单据头加 uid + 引用处存 uid）与行业一致，可以定稿。
