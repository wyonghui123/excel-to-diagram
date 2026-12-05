# 采购组织/法人建模与会签审批 — 决策研究（Q1/Q5）

> 日期：2026-12-04　状态：完成（供 spec §14 决策）
> 范围：SAP S/4HANA、Oracle Fusion Procurement、SAP Ariba、Coupa、Ivalua、Workday（审批另含 S/4 Flexible Workflow）
> 方法：仅采信厂商官方文档/KB；查不到标 `[资料缺口]`，不用常识补齐。

---

## 0. 结论先行

| 问题 | 建议 | 置信度 |
|---|---|---|
| **Q1** 采购组织与法人是否 1:1 | **不强制 1:1**。保留 N:M，新增 `org → legal entity` 映射；仅在「单法人、单国家、无跨 LE 采购」时可先按 1:1 运行，但映射表仍建 | 高 |
| **Q5** 审批是否要求平台支持 `min_approvals=2` | **不作为硬依赖**。抽象层支持 `mode=all/any/quorum`；落地基线用「并行 all + 固定 2 人角色集」，池 >2 时才要求 quorum | 高 |

---

## 1. Q1：法人 × 采购组织的建模

### 1.1 横向矩阵

| 产品 | 法人 : 采购组织 | 供应商主档层级 | 资格/准入层级 | 门禁层级 | 来源 |
|---|---|---|---|---|---|
| SAP S/4HANA | **1:N**（1 公司代码可有多个采购组织；采购组织默认挂 1 公司代码，cross-company-code 时可不分配公司代码） | Client 级 `LFA1` → 公司代码级 `LFB1` → 采购组织级 `LFM1` | 采购组织级（`LFM1` 条件/冻结），叠加公司代码/客户端状态 | 采购组织 × 公司代码（PO 抬头） | S1、S2 |
| Oracle Fusion Procurement | **N:M**（BU 可代多个 legal entity；1 个 LE 可有多个 BU） | Party 级 Supplier（全局）；Procurement BU 级 Supplier Site | **Procurement BU × Qualification Area**（`POQ_QUALIFICATIONS.PRC_BU_ID`） | Site Assignment + PO 上 `SOLD_TO_LE_ID` 与 `PRC_BU_ID` 分离 | S3、S4、S5、S11 |
| SAP Ariba | 无固定基数；组织维度可配为 Company Code / Purchasing Unit / Plant | ANID 级 Supplier（Site ID 为附加复合键） | Supplier × Category × Region（可选第三组织维度） | 买方 realm × 资格维度；组织门禁细节 `[资料缺口]` | S6、S7 |
| Coupa | 无采购组织对象 `[资料缺口]`；Business Entity（含 LegalBusinessEntity）: 供应商 = 1:N | Supplier（携带单一 `business-entity-id`）；Supplier/SIM Site 挂 Supplier | `[资料缺口]`（未见按 BE 的资格对象） | Business Entity + supplier/site；content groups 控可见性 | S8 |
| Ivalua | Global Supplier Record（集团级）: Relationship（BU）= **1:N**，BU 间 N:M | Global Supplier Record / Golden Record | Relationship（BU）层；资格对象细节 `[资料缺口]` | Relationship（BU） | S9 |
| Workday | 无采购组织对象；Supplier 可限制到 Company / Company Hierarchy（**N:M**） | Supplier（租户级主档）+ supplier connection（remit-to/order-from） | Supplier 级审批与状态；可用性按 company/hierarchy 限制 | Company / Company Hierarchy + supplier connection | S10 |

### 1.2 跨产品结论

1. **没有产品把供应商主档绑死在采购组织**：SAP 客户端 `LFA1`、Oracle party 级、Workday 租户级、Ivalua Global Record；组织差异下移到公司代码/站点/Relationship。
2. **「法人 = 采购组织」只在 SAP 默认配置近似成立**，且可被 cross-company-code 打破；Oracle 明确 BU 可服务多 LE；Ariba 把组织做成可选资格维度；Workday 用 company hierarchy 限制 → **N:M 是主流**。
3. **资格/准入普遍是「供应商 × 品类 × 组织」三元组**：Oracle 资格记录强制带 `PRC_BU_ID`，Ariba 为 Category+Region(+第三维)，SAP 为 `LFM1`，与本项目 `relation_id + category_id + org_id` 同构。
4. **门禁落在「站点/供应商 + 付款法人」两层**：Oracle 由 site assignment 定 client/bill-to BU，PO 同时带 `PRC_BU_ID` 与 `SOLD_TO_LE_ID`；采购组织不等于记账法人。

### 1.3 对本项目的建议

**P0 不强制 `org_id = le_org_id`**，保留 N:M 并新增映射：

```text
org_legal_entity_map(org_id, legal_entity_id, is_primary, valid_from, valid_to)
  - 同一 org 同一时点至多一个 is_primary
  - 门禁：交易 org → LE 集合 → 与 party_relation.le_org_id 求交，非空才允许
```

条件化取舍：

| 条件 | 方案 | 代价 |
|---|---|---|
| 单法人、单国家、无共享服务中心跨 LE 采购、准入结论在 LE 落地 | 可先按 1:1 运行（服务层断言 + 映射表仍建） | 未来拆分需回填映射、改唯一索引、重算历史资格 scope |
| 任一不满足 | N:M + 映射表；门禁按 org 解析 LE 集合 | 映射维护与双写一致性 |

**不建议**把 `org_id` 直接等同于 `le_org_id`：一旦出现「一个采购组织代多个法人下单」，资格唯一约束（relation+category+org）会把不同法人的结论混在一起。

---

## 2. Q5：并行会签与最少通过人数

### 2.1 横向矩阵

| 产品 | 并行 | all / any | N-of-M | 任务模型 | 来源 |
|---|---|---|---|---|---|
| SAP Ariba | 是；approval node 可加多个 approver（最多 8 个），可并行/串行，也可插 parallel approver 节点 | all：各 approver 各自审批；any：group/queue 同时仅 1 人可操作 | `[资料缺口]`（官方 KB 未提供 quorum 配置项） | 每人一条 task；queue 为组共享任务 | S12、S13、S14 |
| Oracle Fusion Procurement | 是；Participant Type = Parallel | all：Voting Regime=Consensus；any：First Responder Wins（**PO 审批仅支持此一种**）；供应商变更可用 Parallel Approval（全员） | 采购模块不支持；HCM 的 Vote Outcome 支持百分比（75% = 3/4） | 每人一条 BPM task，participant 层汇总 | S15、S16、S17、S11 |
| Coupa | 是；Approval Chain 有 `Parallel` 字段 | 语义 `[资料缺口]` | 无对应字段，视为不支持 | 链上逐个列 Approver；Approval Group 组内 any | S18 |
| Ivalua | `[资料缺口]` | `[资料缺口]` | `[资料缺口]` | Approval Chain + Step，公开资料仅描述串行 | S19 |
| Workday | `[资料缺口]`（未见 step 级并行开关） | all：勾选 `All`；any：默认，1 人批准后其他人任务消失 | 无 | 组内每人收到同一 approval task，`All` 决定组级完成条件 | S20 |
| SAP S/4HANA | 是；同一步骤支持多个 recipient | 二手资料：One of / All of the recipients（官方页不可抓取）`[资料缺口]` | `[资料缺口]` | 每个 recipient 一条 work item，step 层汇总 | S21 |
| GEP SMART / Zycus | `[资料缺口]` | `[资料缺口]` | `[资料缺口]` | `[资料缺口]` | — |

### 2.2 跨产品结论

1. **并行与「全员通过」是标配，N-of-M 是例外**：主流采购审批只提供 all/any 二值，未发现采购模块提供 `min_approvals`。
2. **同厂商不同模块能力不一致**：Oracle HCM 有百分比投票，但 Procurement 明确仅 First Responder Wins——不能按厂商名推断。
3. **任务模型分两类**：共享任务/队列（any，一人操作即关闭）与每人一条 task（all，逐人签名）。会签留痕必须用后者，不能靠 queue 模拟。
4. **「2 人会签」≠ N-of-M**：合格审批人恰为 2 人时，all-must-approve 已等价 `min_approvals=2`；只有候选人池 >2 才真正需要 quorum。
5. Ivalua、GEP、Zycus 的并行与法定人数缺官方资料，选型需 POC。

### 2.3 对本项目的建议

保留 `approval_policies` 抽象：`mode = all / any / quorum`、`min_approvals`、`eligible_approvers`、`reject_policy`。

落地策略：

| 场景 | 实现 | 理由 |
|---|---|---|
| 淘汰、银行变更（默认） | 固定 2 人角色集 + 并行 all | all 等价于 2 人会签；无需平台 quorum |
| 审批池 >2 人 | `routing_json={"quorum":{"required":2}}` | 平台原生 N-of-M，达标后其余 pending 作废 |
| 跨角色「各 1 票」 | `stage_no=1/2` 串行两阶段 | 平台 quorum 只计人数，不保证角色覆盖 |

数据层必须**按人记录** `approval_decisions(approver_id, decision, decided_at, task_id, comment)`，实例层汇总 `approved_count / required_count`；禁止只存最终状态，银行变更取证需要逐人签名。

### 2.1 本项目平台核实（2026-12-04 代码核对）

| 能力 | 结论 | 证据 |
|---|---|---|
| 同阶段并行 | 支持：`stage_no` 相同的步骤合并为一个任务，候选池每人一条 `task_participations` | `meta/services/approval_task_service.py`、`meta/services/task_participation.py` |
| `all` / `any` | 支持：`approve_mode='any'/'all'`；`serial` 为预留枚举但按 `any` 处理 | `meta/services/approval_policy_admin_service.py` |
| N-of-M（quorum） | 支持：`routing_json={"quorum":{"required":N}}`，达标即将其余 pending 置 `skipped` | `TC-PART-014`（`meta/tests/service/test_task_participation.py`） |
| 串行阶段 | 支持：`stage_no` 递进，阶段通过后重派生候选池并重开 SLA | `meta/services/task_stage.py` |
| 按人留痕 | 支持：`task_participations.outcome / decided_by / on_behalf_of`；effect 任务禁止提交人代投 | `meta/services/task_participation.py` |
| 角色级 AND-of-OR | **不支持**：quorum 只计人数，不保证每角色至少一票 | 同上 |
| `reject_policy` | **不支持**：任一拒绝即终止，无可配阈值 | 同上 |
| 管理 UI | **缺失**：审批策略面板无 quorum 字段，需写 `routing_json` | `src/components/.../ApprovalPolicyPanel.vue` |

结论：Q5 原「平台不支持并行则降级两级串行」的兜底不成立；基线「并行 all + 池=2」无需改造。跨角色「各一人」用 `stage_no` 串行（平台已支持）。

---

## 3. 对 spec 的修订

| 位置 | 修订 |
|---|---|
| §14 Q1 | 建议改为「不强制 1:1；N:M + org→LE 映射；门禁求交」 |
| §14 Q5 | 已确认原生支持并行 + `all/any` + `routing_json.quorum` + `stage_no` 串行；基线 all + 固定 2 人，无需降级 |
| §10.3 审批策略 | 改为平台实际字段：`approve_mode` / `routing_json.quorum.required` / `stage_no` |
| §8.2 审批点矩阵 | 淘汰、银行变更标注「2 人：并行 all（池=2）」 |

---

## 4. 资料缺口

- Coupa 的 all/any 语义与 SIM 资格层级未在公开文档中定义。
- Ivalua 的并行审批与法定人数无官方可核验资料。
- GEP SMART、Zycus 的审批会签能力未取得官方资料。
- SAP S/4HANA Flexible Workflow 的 N-of-M 仅见二手资料，需官方确认。

---

## 5. Sources（访问日期 2026-12-04）

| 编号 | 标题 | URL |
|---|---|---|
| S1 | SAP Learning — Organizational Levels for Purchase-to-Pay | https://learning.sap.com/learning-journey/explore-integrated-business-processes-in-sap-s-4hana-/identifying-organizational-levels-that-support-the-purchase-to-pay-business-process_bee0b854-95d7-4fdf-a2d8-127cc2b63ada |
| S2 | SAP Cloud SDK — BusinessPartnerService（SupplierCompany / SupplierPurchasingOrg） | https://javadoc.io/doc/com.sap.cloud.sdk.s4hana/s4hana-api-odata/3.24.0/com/sap/cloud/sdk/s4hana/datamodel/odata/services/BusinessPartnerService.html |
| S3 | Oracle — Supplier Sites and Supplier Site Assignments (25C) | http://docs.oracle.com/en/cloud/saas/procurement/25c/oaprc/supplier-sites-and-supplier-site-assignments.html |
| S4 | Oracle — Business Units: Explained | http://docs.oracle.com/cd/E29597_01/fusionapps.1111/e20375/F375985AN310CE.htm |
| S5 | Oracle — POQ_QUALIFICATIONS (25D) | https://docs.oracle.com/en/cloud/saas/procurement/25d/oedmp/poqqualifications-17635.html |
| S6 | SAP Ariba — Third supplier qualification dimension (GB-9516) | https://support.ariba.com/item/view/203950_uk |
| S7 | SAP Ariba KB0402970 — Qualification Status Unknown | https://support.ariba.com/item/view/KB0402970 |
| S8 | Coupa — Suppliers / Business Entities / Supplier Information Sites API | https://docs.coupa.com/en/developer-documentation/the-coupa-core-api/resources/reference-data-resources/suppliers-api-suppliers |
| S9 | Ivalua — Supplier Master Data Management（含 BAE 实施指南） | https://www.ivalua.com/blog/supplier-master-data-management/ |
| S10 | Workday — Suppliers（Procure to Pay for Administrators） | https://doc.workday.com/workday-education/en-us/course-manuals/procure-to-pay-for-administrators/suppliers.html |
| S11 | Oracle — About Supplier Profile Change Approvals Setup (24C) | https://docs.oracle.com/en/cloud/saas/procurement/24c/oapro/about-supplier-profile-change-approvals-setup.html |
| S12 | SAP Ariba KB1464504 — Approver lookup in approval flow | https://support.ariba.com/item/view/KB1464504 |
| S13 | SAP Ariba KB0393723 — How do approval queues work | https://support.ariba.com/item/view/KB0393723 |
| S14 | SAP Ariba KB0395139 — Approval node with multiple approvers | https://support.ariba.com/item/view/KB0395139 |
| S15 | Oracle — Various Aspects of Approval Rules (25D) | https://docs.oracle.com/en/cloud/saas/procurement/25d/oapro/various-aspects-of-approval-rules.html |
| S16 | Oracle — How Purchase Order Approval Is Processed (25B) | https://docs.oracle.com/en/cloud/saas/procurement/25b/oaprc/how-purchase-order-approval-is-processed.html |
| S17 | Oracle HCM — How do I setup parallel approvals | https://docs.oracle.com/en/cloud/saas/human-resources/faqah/how-do-i-setup-parallel-approvals.html |
| S18 | Coupa — Approval Chain Import | https://docs.coupa.com/en/developer-documentation/coupa-core-flat-files-csv/flat-file-csv-import/approval-chain-import |
| S19 | Ivalua — What is Approval Chain | https://www.ivalua.com/glossary/approval-chain/ |
| S20 | Workday — Concept: Approval Step | https://doc.workday.com/admin-guide/en-us/manage-workday/business-processes/business-process-step-types/dan1370797855296.html |
| S21 | Saptix — Configuring Approval Workflow (S/4HANA Cloud Public, 二手) | https://saptix.com/2026/08/26/configuring-the-approval-workflow-for-project-billing-requests-in-sap-s-4hana-cloud-public-edition/ |