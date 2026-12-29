# 头部产品供应商生命周期管理能力横向研究（2026-12-05）

> 目的：在既有「party → party_relation → vendor_account」现状审计之外，补齐 SAP Ariba SLP、SAP S/4HANA BP、Oracle Fusion SLP、Coupa、金蝶云·星瀚、甄云 SRM、用友 BIP、企企通 的供应商生命周期事实，用于校验并细化[供应商生命周期管理 Spec](../superpowers/specs/2026-12-05-supplier-lifecycle-spec.md)。
> 范围：注册/准入 → 合格 → 合作 → 暂停/冻结 → 黑名单 → 退出 → 再准入；含资质、分级、绩效、下游单据控制。不含供应商门户 UI 细节、招投标算法、外部征信数据采购。
> 来源口径：优先厂商官方文档/帮助中心；厂商营销页只作为「能力存在」证据，不采信具体实现细节。标注 **【确定】/【基本确定】/【推断】** 区分证据强度。
> 取证日期：2026-12-05（北京时间）。

---

## 0. 结论先行

1. **成熟产品几乎都把「生命周期阶段」和「可用性开关」分开**：Oracle 用 `prospective / spend authorized` 业务关系 + `ACTIVE/INACTIVE` 状态 + `Purchase Order Hold`；SAP 用 BP 状态 + 中央/公司代码/采购组织三级冻结；金蝶用 6 个生命周期状态 + 单据/操作管控模型。**没有一家只靠一个 active/inactive 布尔值管理全生命周期**【确定/基本确定】。
2. **「资格」与「交易资格」分离**：Oracle 的 prospective 供应商只能参与寻源与资质评估，不能发生财务交易；金蝶的「潜在」可投标报价但不能做采购/入库/应付。**准入未通过 ≠ 停用**，两者不能混成一个状态【确定】。
3. **冻结/暂停是独立于黑名单的中间态**：Oracle `Purchase Order Hold` 允许供应商登录、受邀寻源、被授标，但下 PO 时给采购员警告；SAP 冻结只阻止新交易、不追溯既有单据；用友有「冻结/解冻」独立动作【确定/基本确定】。**黑名单不应是唯一的重手段**。
4. **黑名单必须落到 party/集团级，而不是单个关系行**：甄云强调「集团级黑名单，防止换个马甲再次进入」；金蝶「失效」由黑名单产生、到期自动解除但仍保持失效；用友有黑/白名单动态管理。**只在 vendor_account 或单个法人关系上拉黑，挡不住同主体换法人重进**【基本确定】。
5. **资质有效期是准入门槛，不是附件**：SAP Ariba 的资格问卷可配置 qualification/re-qualification 到期日；企企通给通过审核的供应商设「有效注册时间」并到期提醒；用友在准入环节检查营业执照/认证/专利的有效期。**证书过期应触发复评或自动降级，而不是只发通知**【确定/基本确定】。
6. **下游控制的正确边界是「新承诺」而非「全部单据」**：SAP 冻结阻止新采购订单，既有发票仍可结算；Oracle 的 hold 主要卡 PO；金蝶用「单据查询/操作管控模型」按状态精细化控制，而不是一刀切。**停用/黑名单后一律禁发票会导致赖账和财务断链**，必须区分承诺类单据与结算类单据【确定/基本确定】。
7. **退出后可再准入是标配**：金蝶退出/失效均可通过资质审查单或门户重新注册再准入；Oracle 供应商可重新提交注册；SAP 删除标记可撤销、冻结可解冻。**生命周期必须是环，不是单向终态**【确定】。
8. **粒度上，SAP 公司代码、Oracle 采购 BU + site、金蝶组织级部分退出、用友跨组织复用，都证明「同一供应商在不同组织下可有不同状态」**。本平台 `party_relation` 唯一键已含 `le_org_id`（法人），天然支持这一口径，应保留并显式化【确定】。

---

## 1. SAP Ariba Supplier Lifecycle and Performance（SLP）

### 1.1 状态与删除
- SLP **不能删除供应商，只能停用（deactivate）**；停用后 UI 标记 inactive、不可编辑、不出现在搜索结果中【确定】[S1][S2]。
- 停用不是直接改组织状态，而是通过 `Manage > SM Administration > Data Import and Export` 导出 Suppliers 文件、改状态后再导入【确定】[S1][S2]。
- 这体现「停用 = 逻辑标记 + 可检索性/可编辑性收口」，不是物理删除。

### 1.2 准入与资质
- 供应商资格（qualification）通过模板/问卷（Supplier Qualification Template / Survey）收集；模板可加 **qualification expiration dates、re-qualification dates** 等字段【基本确定】[S3]。
- 问卷有 Open / Pending Resubmission / Pending Approval / Closed 等状态，供应商只能在开放或待重提时提交【基本确定】[S4]。
- 这对应本平台「资质证书 + 有效期 + 复评」的对象化设计，而不是把资质塞进 vendor_account 的文本字段。

### 1.3 分级/绩效
- SLP 产品范围覆盖供应商细分（segmentation）、绩效与风险；具体分级枚举未在公开帮助中逐项取证【推断】。
- 可借鉴点：**资格问卷与供应商主数据分离**，问卷可复用、可配置、可设有效期。

### 1.4 对本平台启示
- 采纳：停用不删除、停用后不可检索/不可编辑；资质有效期与复评。
- 不照搬：SLP 的停用依赖批量导入，不适合本平台的动作化状态机。

---

## 2. SAP S/4HANA Business Partner（BP）— 供应商角色

### 2.1 模型
- S/4HANA 中供应商是 Business Partner 的一个角色（FI 供应商 FLVN00、采购供应商 FLVN01）；客户/供应商可在同一 BP 上多角色共存【基本确定】[S5]。
- 这与本平台 `party`（身份）+ `party_relation.role`（客户/供应商关系）的分层同构。

### 2.2 冻结与删除（关键）
- **中央冻结（XK05）**：同时冻结会计与采购视角【基本确定】[S5]。
- **公司代码冻结（FK05）**：按公司代码冻结会计记账，供应商号 + 公司代码才能执行【基本确定】[S5]。
- **采购删除标记（MK06）**：在采购段打删除标记【基本确定】[S5]。
- 删除标记不等于物理删除；记录进入归档流程，既有业务单据不被追溯作废【基本确定】[S5]。
- **冻结只阻止新交易，不改变历史单据**——这是本平台「停用不破坏历史、历史读单据快照」的直接依据。

### 2.3 生命周期阶段
- BP 本身**不承载**「登记/潜在/合格」这类准入阶段；准入与资格通常在 Ariba SLP / MDG 中完成【推断】。
- 启示：**不要把生命周期阶段塞进 party（身份锚）**；party 只做身份，阶段应落在关系层。

### 2.4 对本平台启示
- 采纳：中央/法人两级冻结语义；冻结不影响历史；删除标记 = 逻辑删除。
- 映射：本平台 `party_relation.status` 已有法人粒度（`le_org_id`），相当于 SAP 公司代码层；`party.status` 相当于中央层。

---

## 3. Oracle Fusion Cloud Procurement — Supplier Lifecycle Management

### 3.1 两种业务关系（准入的核心）
- Oracle 供应商注册区分两种 business relationship【确定】[S6]：
  - **Prospective（潜在）**：只能参与寻源（negotiation）与资格（qualification）活动，**不能发生财务交易**。
  - **Spend Authorized（可支出）**：可用于全部交易，含财务。
- 注册请求经过协同审核后，采购方决定是否将其作为新供应源【确定】[S6]。
- 资格管理（Qualification Management）用于在批准注册请求前评估新供应商资质；需要 SLP 许可【确定】[S7]。

### 3.2 状态与 Hold
- 供应商状态 `ACTIVE / INACTIVE`；供应商 site 状态同样 `ACTIVE / INACTIVE`，并有 `INACTIVE_DATE`【确定】[S8][S9]。
- **Purchase Order Hold**：供应商可被置为「采购订单 Hold」；仍可登录、可受邀参加寻源、可被授标，但采购员下 PO 时会收到警告【确定】[S10]。
  - 这是一个极有价值的中间态：**不是硬停用，而是「可寻源、可授标、卡 PO」**。
- 供应商 site 的粒度 = 采购业务单元（PRC_BU）+ 供应商；site purposes 含 Purchasing / Pay / Procurement Card / Primary Pay / Sourcing Only【确定】[S11]（本仓库 `vendor_account.yaml` 头注已引用）。
- 供应商 site 有 `EFFECTIVE_START_DATE / EFFECTIVE_END_DATE / EFFECTIVE_SEQUENCE`【基本确定】[S11]。

### 3.3 变更与审批
- 供应商可发起档案变更请求（registration/profile change），采购方审批后生效【基本确定】[S6]。
- 审批与状态分离：审批是流程，状态是结果。

### 3.4 对本平台启示
- 采纳：`prospective`（只可寻源/资质）与 `qualified`（可交易）分离；`suspended` 借鉴 PO Hold 的「限制新 PO、不阻断协同」语义。
- 采纳：site 级能力先登记为 P2，不在一期建。
- 不照搬：Oracle 的 site + BU 双层粒度；本平台一期只到法人关系层。

---

## 4. Coupa Supplier Management

### 4.1 档案提交状态
- 供应商在 Coupa Supplier Portal 提交 Business Profile 后，状态可为 **Submitted / Under Review / Approved / Rejected**【确定】[S12]。
- 这证明「供应商自助提交 → 采购方审核 → 生效」是标准链路，且**提交状态与供应商主状态分离**。

### 4.2 风险与 Hold
- Coupa Risk Assess / Supplier Risk & Performance 可持续监控第三方风险（InfoSec、反贿赂、财务等），并在评级变化时建议将高风险供应商 **put on hold** 或评估替代供应商【基本确定】[S13]。
- Hold 是风险驱动的中间态，不是永久黑名单。

### 4.3 停用与不活跃
- Coupa 产品本身支持供应商停用；具体「长期无交易自动停用」是客户策略。某客户公开规则：**36 个月无 PO/发票/付款活动 → 阻止其用于 PO 与付款**【确定，客户实践而非产品默认】[S14]。
- 启示：**不活跃自动降级/停用**应做成可配置策略（P2），不是硬编码。

### 4.4 对本平台启示
- 采纳：档案提交状态（Submitted/Under Review/Approved/Rejected）用于准入单审批。
- 采纳：风险驱动的 hold（本平台 `suspended` + 原因码）。
- 延期：自动不活跃停用、外部风险数据源。

---

## 5. 金蝶云·星瀚 / 金蝶 AI 供应商协同云

来源为金蝶官方产品经理文章，状态定义与业务控制描述最完整【确定】[S15]。

### 5.1 六状态
| 状态 | 含义 | 可做业务 |
|---|---|---|
| 登记 | 门户自主注册 / 采购方发 RFI / 采购方代建，待审批 | 信息收集，无交易 |
| 潜在 | 注册资料审批通过 | 可投标报价；**不可做其他具体业务**；主数据中不可见 |
| 临时 | 潜在供应商申请临时生效，**有有效期** | 可采购、入库、退货、应付；到期自动回到潜在 |
| 合格 | 准入认证通过（供应商生效） | 可签合同、下订单、执行后续业务；主数据可见 |
| 退出 | 全部组织退出（整体退出）；部分组织退出时状态仍为合格但品类库退出 | 退出后可再准入 |
| 失效 | 加入黑名单并审批通过 | 黑名单到期自动解除，但状态仍为失效；可再准入 |

### 5.2 关键规则
- **临时状态是非必选**，用于样品采购等；有有效期，到期回退【确定】。
- **部分退出 vs 整体退出**：按组织维度退出；部分退出不改变整体「合格」状态【确定】。
- **黑名单前需处理在途业务**；黑名单到期系统自动解除，但状态不自动恢复为合格【确定】。
- 退出/失效供应商可再次准入：新增资质审查单，或门户/采购方代理注册重新走准入【确定】。
- 不同状态可做哪些业务，由「单据查询管控模型 / 单据操作管控模型」配置，实现差异化控制【确定】。
- 全生命周期管理需显式开启参数【确定】。

### 5.3 对本平台启示
- 六状态可直接作为本平台状态机基线；但本平台建议把「临时」放 P2，把「失效」拆成 `blacklisted`（黑名单）与 `exited`（退出）。
- 采纳「部分退出按组织维度」的思路，映射为 `party_relation` 的法人行分别退出。
- 采纳「黑名单到期不自动恢复合格，只解除黑名单」的安全默认。

---

## 6. 甄云 SRM

来源为厂商产品/案例页，能力存在性可信，细节按营销口径【基本确定】[S16][S17][S18]。

- **准入评级**：注册 → 潜在 → 预备 → 合格；支持合作邀请/调查表、现场评审、资质评审、面谈、物料认证、评级调整【基本确定】[S16]。
- **分级分类**：按采购金额、供应风险、合作年限等做 ABC / Kraljic 分类（战略型、瓶颈型、杠杆型、一般型），匹配不同管理策略【基本确定】[S17]。
- **绩效**：质量、交付、成本、服务、配合度等 30+ 指标，动态绩效看板【基本确定】[S17]。
- **退出与黑名单**：多次考核不合格或严重风险可一键冻结、终止合作，并纳入**集团级黑名单**，防止换「马甲」再次进入【基本确定】[S18]。
- **风险雷达**：集成工商、司法、舆情等 500+ 数据源，异常自动调整风险等级并通知采购方【基本确定】[S18]。

### 对本平台启示
- 采纳：集团/party 级黑名单；冻结与终止分离；绩效结果可驱动分级/淘汰。
- 延期：外部风险雷达、30+ 指标模型。

---

## 7. 用友 BIP 采购云

来源为用友官方专题/案例页【基本确定】[S19][S20][S21]。

- **全生命周期**：注册 → 准入认证 → 合作 → 评估 → 淘汰；供应商门户自助注册，采购方在线审核；准入可线上审批结合线下评审；认证结果**集团跨组织复用**【基本确定】[S20]。
- **分级分类**：战略供应商、优选供应商、合格供应商、待淘汰供应商；按原材料/设备/服务等品类标签分类；集团统一资源池，总部统一准入标准，子公司共享【基本确定】[S21]。
- **黑/白名单**：动态管理；准入环节严审资质、信用、关联关系，防「空壳/关联供应商违规入围」；存量供应商全生命周期穿透【基本确定】[S19]。
- **冻结/黑名单/解冻**：明确的三类状态操作，实现风险动态管控【基本确定】[S20]。
- **资质审核**：AI 辅助识别营业执照、开户证明、专业认证、专利等，检查完整性、有效期与异常事项【基本确定】[S21]。

### 对本平台启示
- 采纳：分级四档、冻结/黑名单/解冻三分、资质有效期检查、跨组织复用（P2）。
- 延期：AI 审资质、外部征信。

---

## 8. 企企通 SRM

来源为厂商官网/案例页【基本确定】[S22][S23][S24]。

- **全生命周期**：供应商开发、准入、合作、风险、绩效、淘汰【基本确定】[S22]。
- **准入**：注册/邀约、资质审核、准入评估；支持按生产经营方式、物料类别、品类属性多维分类审核；样品确认、小批量试用、批量生产、退出全流程【基本确定】[S23][S24]。
- **资质有效期**：通过审核的供应商可设「有效注册时间」，到期自动提醒重新做资质评估，避免资质过期继续合作【基本确定】[S24]。
- **绩效**：指标、权重、周期可配置；考核结果动态调整供应商状态【基本确定】[S22]。
- **风险/分级**：供应商分级、风险监控、注册体验【基本确定】[S22]。

### 对本平台启示
- 采纳：资质有效期 + 到期提醒/复评；绩效结果驱动状态。
- 延期：多维准入审核、样品/小批量试用流程（属采购履约域，不是主数据生命周期）。

---

## 9. 能力矩阵

| 能力 | SAP Ariba SLP | SAP S/4HANA BP | Oracle Fusion SLP | Coupa | 金蝶星瀚 | 甄云 SRM | 用友 BIP | 企企通 | 本方案 |
|---|---|---|---|---|---|---|---|---|---|
| 生命周期状态机 | 停用/资格问卷 | 无阶段，仅冻结/删除标记 | prospective / spend authorized + hold | 档案审批状态 + hold | **6 态** | 注册→潜在→预备→合格 | 注册→准入→合作→评估→淘汰 | 开发→准入→合作→绩效→淘汰 | **6 态**（registered/prospective/qualified/suspended/blacklisted/exited） |
| 准入审批 | 有 | 否（在 SLP/MDG） | 有 | 有 | 有 | 有 | 有 | 有 | P1 |
| 资质/有效期 | 有（expiration/re-qual） | 否 | 有（qualification） | 风险问卷 | 有 | 有 | 有（AI 查有效期） | 有（到期提醒） | P1 |
| 分级 | 有（segmentation） | 否 | 部分 | 风险分级 | 有 | 有（Kraljic） | 有四档 | 有 | P2 |
| 绩效评估 | 有（SLP） | 否 | 有 | 有 | 有 | 有 | 有 | 有 | P2 |
| 冻结/暂停 | 停用 | 中央/公司代码/采购组织冻结 | PO Hold | Hold | 有 | 冻结 | 冻结/解冻 | 有 | suspended |
| 黑名单 | 停用 | 删除标记 | 停用 | 停用 | 失效 | 集团级 | 黑/白名单 | 有 | P1，party 级 |
| 组织/法人粒度 | 组织 | 公司代码/采购组织 | BU + site | 公司 | 组织级部分退出 | 组织 | 跨组织复用 | 组织 | `party_relation.le_org_id` |
| 生效期 | 问卷/资格期 | 有限 | site EFFECTIVE_* | 无 | 临时有效期 | 有 | 有 | 注册有效期 | P2 |
| 再准入 | 可重新启用 | 撤销删除标记/解冻 | 重新注册 | 重新启用 | **支持** | 支持 | 支持 | 支持 | 支持 |
| 下游新交易闸门 | 停用后不可检索 | 冻结阻止新交易 | PO Hold 卡 PO | Hold | 单据/操作管控 | 冻结拦截 | 冻结拦截 | 准入控制 | P0，承诺类拦截 |
| 结算类单据豁免 | 既有发票可结算 | 既有单据不受影响 | 既有交易可继续 | — | 在途业务先处理 | — | — | — | P0，显式豁免 |

> 说明：矩阵只表达「能力是否存在/形态」，不比较 UI 与实施成本；「—」表示公开资料不足，不代表产品无此能力。

---

## 10. 对本平台的取舍结论

### 10.1 采纳（进入 Spec）
1. **六态状态机**：registered → prospective → qualified ⇄ suspended；任意 → blacklisted → exited；exited → registered（再准入）。
2. **双轴**：`lifecycle_stage`（业务阶段，关系层）+ `status`（可用性投影，下游既有闸门继续消费）。
3. **party 级黑名单**：独立对象，阻止同主体换法人/换档案重进。
4. **资质证书对象化 + 有效期**：强制资质未有效则不得 `qualify`；到期预警/复评。
5. **承诺类 vs 结算类单据分流**：停用/退出/黑名单拦截新 PO、合同、寻源邀请；既有收货、发票、付款继续。
6. **退出后可再准入**：`exited → registered`，走准入审批。
7. **法人粒度**：沿用 `party_relation.le_org_id`，同一供应商在不同法人可不同状态。

### 10.2 延期/不做
- site 级档案与采购 BU 粒度（Oracle）→ P2。
- 临时供应商/有效期交易（金蝶）→ P2。
- 绩效评估模型与分级自动调整（甄云/用友）→ P2。
- 外部风险雷达、AI 审资质、跨组织认证复用 → P2/P3。
- 供应商门户自助注册/变更 → 已有供应商门户 spec 承接，本 spec 只定义审批结果如何驱动状态。

---

## 11. 来源清单

| 编号 | 来源 | 用途 | 证据强度 |
|---|---|---|---|
| S1 | [SAP Ariba: How do I deactivate a supplier in SLP?](https://support.ariba.com/item/view/187268) | 停用方式 | 确定 |
| S2 | [SAP Ariba: How can I delete a supplier in SLP?](https://support.ariba.com/item/view/192579) | 不可删除、停用标记、不可检索 | 确定 |
| S3 | [SAP Ariba: How to create a new/custom supplier qualification form?](https://support.ariba.com/Item/view/173020) | 资格问卷、到期/复评字段 | 基本确定 |
| S4 | [SAP Ariba: How to submit/update my supplier registration questionnaire?](https://support.ariba.com/item/view/185052_nl) | 问卷状态 | 基本确定 |
| S5 | [Guru99: How to Block or Delete a Vendor in SAP (FK05)](https://www.guru99.com/how-to-block-or-delete-a-vendor.html) | 中央/公司代码/采购组织冻结、删除标记 | 基本确定 |
| S6 | [Oracle: Supplier Registration Process (26A)](https://docs.oracle.com/en/cloud/saas/procurement/26a/oaprc/supplier-registration-process.html) | prospective vs spend authorized、注册审核 | 确定 |
| S7 | [Oracle Supplier Management User's Guide: Managing New Supplier Qualification](https://docs.oracle.com/cd/E26401_01/doc.122/e48851/T553530T553535.htm) | 资格管理先于批准 | 确定 |
| S8 | [Oracle Business Objects: Supplier supplierStatus](http://docs.oracle.com/en/cloud/saas/procurement/26c/fabop/bo_oraProcurementCoreSuppliers_Supplier.html) | 供应商 ACTIVE/INACTIVE | 确定 |
| S9 | [Oracle Business Objects: Supplier Site status](http://docs.oracle.com/en/cloud/saas/procurement/26c/fabop/bo_oraProcurementCoreSuppliers_SupplierSite.html) | site ACTIVE/INACTIVE | 确定 |
| S10 | [Oracle Sourcing Guide: Suppliers on Purchase Order Hold Status](http://docs.oracle.com/cd/E26401_01/doc.122/e48967/T354132T354137.htm) | PO Hold 语义 | 确定 |
| S11 | [Oracle POZ_SUPPLIER_SITES_ALL_M](https://docs.oracle.com/en/cloud/saas/procurement/25d/oedmp/pozsuppliersitesallm-16443.html) | site INACTIVE_DATE / 生效期 | 确定/基本确定 |
| S12 | [Coupa: Sharing Your Business Profile Information](https://docs.coupa.com/en/supplier-documentation/coupa-for-suppliers/the-coupa-supplier-portal-or-csp/manage-your-csp-account-and-profile/create-and-manage-your-business-profile-in-the-csp/sharing-your-business-profile-information) | 档案提交状态 | 确定 |
| S13 | [Coupa: Supplier Risk & Performance Management](https://www.coupa.com/products/source-to-contract/supplier-risk-performance/) | 风险评分、hold 建议 | 基本确定 |
| S14 | [Novelis: RFx Process / Supplier deactivation policy](https://www.novelis.com/suppliers/rfx-process/) | 36 个月无交易停用（客户实践） | 确定（客户实践） |
| S15 | [金蝶云社区：一文掌握供应商状态的七十二变](https://club.kdcloud.com/knowledge/590540157460029440?isKnowledge=2&lang=zh-CN&productLineId=2) | 六状态与业务控制 | 确定 |
| S16 | [云巴巴：甄云供应商关系管理系统](https://www.yun88.com/product/10275.html) | 注册→潜在→预备→合格、准入评审 | 基本确定 |
| S17 | [甄云：从准入、分类、发展到淘汰的全生命周期管理闭环](https://www.going-link.com/mes/2872.html) | 分级、绩效指标 | 基本确定 |
| S18 | [甄云：供应商分级与分类管理](https://www.going-link.com/mes/2881.html) | 集团级黑名单、风险雷达 | 基本确定 |
| S19 | [用友：全链条智能穿透监管](https://www.yonyou.com/subject/Localization/news/5303) | 黑/白名单、准入严审 | 基本确定 |
| S20 | [用友：供应商全生命周期与冻结/黑名单/解冻案例](https://www.shangyexinzhi.com/article/34645851.html) | 注册—准入—评估—淘汰、冻结/解冻 | 基本确定 |
| S21 | [用友：供应商准入管理（资质审核到入库）](https://www.yonyou.com/subject/gd-cg-zhcg/news/7346) | 四档分级、AI 资质审核 | 基本确定 |
| S22 | [企企通：SRM 供应商全生命周期管理](https://srm.51qqt.com/supplier.html) | 全周期、分级、绩效 | 基本确定 |
| S23 | [企企通：供应商准入解决方案](https://51qqt.com/solutions/supplier-access.html) | 有效注册时间、到期提醒 | 基本确定 |
| S24 | [企企通 × 南斗六星案例](https://51qqt.com/case/1823279381255036930.html?id=1823279381255036930) | 多维准入、样品/小批量/量产/退出 | 基本确定 |