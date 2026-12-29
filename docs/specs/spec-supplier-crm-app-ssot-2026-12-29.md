# 供应商 / CRM / 绩效评估领域应用层业务对象单一事实收口规格（SASS v1）

> **日期**：2026-12-29 ｜ **状态**：决策已拍板（D-SS-1~5 均取 A 取向）；实施按 §4 细化批次 B0 → B6 → B1 → B2 → B3 → B4 → B5（元数据模型驱动审视见 §3.1）
> **审视基线**：`main` @ `cd8356a3`（本次移植提交 `fecf4ce4` 之后由其他会话继续合并）
> **性质**：从「领域应用层业务对象 — 单一事实（SSOT）」视角，对 2026-12-25~12-29 从 `crm-main` 移植的内容（CRM P0、绩效评估引擎、供应商生命周期 P2/P1、品类授权、vendor_site）及周边存量对象做真源核对，给出**已定决策、元数据模型驱动细化方案**与分批收口批次。
> **范围约束**：只处理「同一个业务事实在对象/服务/读方之间的归属不一致」；不改业务语义；除 §4 中逐项列出并经确认的项外，不改 DDL、不删表、不改既有迁移文件。
> **决策状态**：D-SS-1 ~ D-SS-5 已于 2026-12-29 拍板（全部采纳 A 取向，D-SS-2 为 A+单向同步）；实现约束见 §3.1「元数据模型驱动审视」与 §4 细化批次。
>
> **对标调研**（决策依据，已支撑 2026-12-29 拍板）
> - `docs/specs/research-supplier-crm-ssot-head-products-2026-12-29.md`（Oracle Fusion / SAP S/4 & Ariba / Workday / Coupa / Ivalua / JAGGAER / GEP / Zycus / Salesforce / Dynamics 365 / HCM 绩效 对标，按 T1~T4 主题列出候选取向）
>
> **上游依据**
> - `docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md`（§3.5 SSOT 规范、§4.4 资质、§4.6 vendor_site）
> - `docs/specs/spec-crm-platform-2026-12-04.md`（§2 SSOT 矩阵、D5 联系方式）
> - `docs/specs/spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md`（§14 SS1、SS18）
> - `docs/specs/spec-quality-master-data-2026-12-20.md`（SS-Q08、§23.8 供应商资质门禁）
> - `docs/runbooks/quality-gate-enablement.md`（供应商资质门禁启用前置）
> - `docs/specs/spec-masterdata-domain-ssot-2026-12-22.md` / `spec-masterdata-identity-role-ssot-2026-12-22.md`

---

## 0. 实现契约摘要（评审只读本节，≤50 行）

**已对齐、不得回退的单一事实（共 7 条）**

1. 供应商阶段只声明在 `party_relations.lifecycle_stage`；`party_relation.status` 是面向下游闸门的派生投影，写入只走 `SupplierLifecycleService`（`action_runtime`，`party_relation.yaml:1262`）。
2. 供应商资质证书事实唯一真源 = `supplier_certificate`（物理表 `supplier_qualifications`），由 `SupplierQualificationService` 与通用 BO 维护。
3. 供应商地点绑定唯一真源 = `vendor_sites`；有效状态读时派生、不落库、不回写生命周期。
4. 默认供应商地点唯一真源 = `vendor_accounts.default_outsourcing_location_id`（禁止 `vendor_site.is_default`）。
5. 客商联系人唯一锚点 = `party_relation`（客户/供应商共用 `contacts`，不各自建联系人表）。
6. 绩效评估对象类型只有 `supplier / customer / item`（`evaluation_plan_service.py:34`），与 `performance_*`（员工绩效 8 BO + `performance_api.py`）不重叠；`internal_opportunity` 与 `crm_opportunity` 不冲突。
7. 枚举以平台字典为动态真源、YAML `enum_values` 仅静态回退；状态迁移以顶层 `transitions` 为运行时真源。

**必须收口的断链（共 7 项，编号 SS-01~SS-07，优先级见 §2）**

- **SS-01（P0）** 供应商「资格结论」投影表 `supplier_qualification`（v450，单数）无任何生产写方，但质量域 `quality_qualification_service`、员工合规 `employee_compliance_service` 把它当「唯一真源」读；供应商域真实写的是证书表 `supplier_qualifications`（复数）。两表名仅差一个 `s`，且新规格书按 `supplier_qualification` 命名证书对象 → 名称与实现错位。
- **SS-02（P0）** 自然人/客商手机邮箱同事实三处：`contacts.mobile/email`、`person_contacts`、`person_profiles.mobile/email`；且 CRM 规格 D5 与 HCM 规格 SS1 的裁决互相矛盾；实现读路径各自偏好不同来源。
- **SS-03（P1）** 默认供应商地点只有一个指针，但没有守卫约束它必须落在该供应商 `vendor_sites` 的**有效**绑定点上；`subcontract_service` 直接联 `locations` 不校验绑定与有效期。
- **SS-04（P1）** 旧聚合根 `supplier_lifecycle_process` / `supplier_process_participant` / `supplier_form_*` 已无人写、无服务引用，但未标废弃；v450 投影还 `source_process_id NOT NULL` 依赖它；注释还引用了不存在的 `supplier_preferred` / `supplier_hold` 投影表。
- **SS-05（P1）** 绩效评估 `evaluation_*` 8 对象 + 服务齐备，但 YAML 无 `action_runtime` 绑定（动作为空转）、3 个菜单声明未进 `init_menu_permissions.py`（脚本抛 `ValueError` 被 `AppBuilder` 吞掉，菜单/权限不同步）；`supplier_segmentation_service` 的 `performance` 仍硬编码 `None`。
- **SS-06（P2）** `vendor_site` 有效状态派生有两份实现（v711 视图 SQL + `VendorSiteService.effective_status` Python），目前口径一致但无一致性测试。
- **SS-07（P2）** 文档/注释里的迁移号漂移（`v465` 实为 v704、`v467` 实为 v711）；边界发现迁移重号 `v698`（PLM 会话 `e89348e9` 与 CRM 移植 `9749c87f` 撞号）。

**已定决策（D-SS-1 ~ D-SS-5，2026-12-29 拍板；详见 §3 / §3.1 与调研 T1~T4）**

- D-SS-1 = **取向 A**：证书事实（`supplier_qualifications`）与结论对象（`supplier_qualification`）两层；`SupplierQualificationService` 成为唯一写方（`party_relation.qualify` 自动产出 relation 级结论），先保留 C 的安全网（门禁未就绪不得开启）。
- D-SS-2 = **取向 A + 单向同步**：`person_contacts` 为自然人联系方式唯一真源；`contacts.mobile/email` 降为客商联系卡展示快照，`contact_service` 写已绑定自然人时单向同步 `person_contacts` 主值（`is_verified` 重置为 0）；`person_profiles.mobile/email` 停读、回填后标 deprecated（不 DROP）。
- D-SS-3 = **取向 A**：`vendor_account` 写默认地点补 `vendor_default_site_valid` 守卫；`subcontract_service` 默认地点解析改走 `VendorSiteService` 并校验 `effective_status == 'active'`；新写入/提交阻断，存量读告警；维护约定为通用 BO + 守卫（不回写双写）。
- D-SS-4 = **取向 A（本期接线）**：6 个带 transitions 的 `evaluation_*` 对象补 `action_runtime`；`init_menu_permissions.py` 登记 3 条评估菜单；`supplier_segmentation_service` 消费 `evaluation_result`；补回归测试并清理白名单。
- D-SS-5 = **取向 A**：`supplier_lifecycle_process` / `supplier_process_participant` / `supplier_form_*`（4 个）标 deprecated、关闭 UI 暴露、清理死引用；不删表不删迁移。

**实施批次**：B0 文档口径 + 元数据安全网 → **B6 迁移重号（先行锁定编号）** → B1 资格收口 → B2 联系方式收口 → B3 默认地点守卫 → B4 评估接线 → B5 旧聚合根废弃标注。每批独立提交、独立验收；各批细化元数据改动见 §4。

---

## 1. 审视对象清单与真源矩阵（现状）

| # | 业务事实 | 声明真源 | 实际写方（生产） | 实际读方 | 结论 |
|---|---|---|---|---|---|
| 1 | 供应商生命周期阶段 | `party_relations.lifecycle_stage`（`party_relation.yaml:131` 唯一真源） | `SupplierLifecycleService`（`action_runtime`，L1262 起 10 个动作）+ `supplier_lifecycle_jobs` | 各闸门读 `status` 投影；`supplier_segmentation_service` 读 `lifecycle_stage` | ✅ 对齐 |
| 2 | 供应商可用性开关 | `party_relation.status`（vendor 派生投影 / customer 人工） | 同上，服务内同步 | 下游既有闸门 | ✅ 对齐（派生投影，非第二真源） |
| 3 | 临时供应商有效期 | `party_relations` 临时区间字段 + jobs | `SupplierLifecycleService` / jobs | 闸门 / 分级风险 | ✅ 对齐 |
| 4 | 供应商资质证书事实 | `supplier_certificate`（表 `supplier_qualifications`，`supplier_certificate.yaml:13-15`） | `SupplierQualificationService`（写 `supplier_qualifications`）+ 通用 BO | `SupplierLifecycleService`（准入校验）、`supplier_segmentation_service`（风险信号） | ✅ 对齐 |
| 5 | 供应商资格结论（decision + scope + 有效期） | `supplier_qualification`（表 `supplier_qualification`，`supplier_qualification.yaml:10-15`，`generic_api_mode: read_only`，v450 投影） | **无**（v450 声明由 projection service 在 approve 事务内写；仓库内无此服务） | `quality_qualification_service`（L14/L443）、`employee_compliance_service`（L28/L830） | ❌ 断链（SS-01） |
| 6 | 供应商地点绑定 | `vendor_sites` | `VendorSiteService`（`vendor_site.yaml` `action_runtime`）+ 通用 BO | `VendorSiteService`、视图 `v_vendor_site_effective` | ✅ 对齐 |
| 7 | 供应商地点有效状态 | 读时派生（不落库） | 无（派生） | 视图 `v_vendor_site_effective`（v711）与 `VendorSiteService.effective_status`（L121）**双实现** | ⚠ 口径一致但双实现（SS-06） |
| 8 | 默认供应商地点 | `vendor_accounts.default_outsourcing_location_id`（`vendor_account.yaml:403`，spec §3.5 L243） | 通用 BO 写字段（无守卫）；`vendor_site_service` 只读不回写（L12） | `VendorSiteService.resolve_default_site`（L163）、`subcontract_service`（L1001 直联 `locations`） | ⚠ 引用完整性无守卫（SS-03） |
| 9 | 供应商分级（ABC / Kraljic / 风险 / 绩效等级） | 读模型不落库 | `SupplierSegmentationService`（无 API / 无 `action_runtime` 绑定） | 仅测试调用 | ⚠ 未接线 + `performance=None`（SS-05） |
| 10 | 客商联系人（B2B 联系卡） | `contacts`（`contact.yaml:7-13`，声明手机/邮箱「以本表为准」） | `contact_service` + 通用 BO | CRM 线索/商机/活动 | ⚠ 与 #11/#12 冲突（SS-02） |
| 11 | 自然人联系方式（多值 + 生效期） | `person_contacts`（`person_contact.yaml:4`，声明「SS1 唯一真源 = 本表」） | `self_service_handlers.py`（L60-64 变更目标表）+ 通用 BO | `employee_self_service_service`（L287）、`external_worker_account_service`（L134 兜底） | ⚠ 与 #12 冲突（SS-02） |
| 12 | 人员档案手机/邮箱（旧列） | `person_profiles.mobile / email`（`person_profile.yaml:132 / 150`，仍为正式字段） | v704 一次性回填（从本表 → `contacts`）；自助申请不写本表 | `employee_self_service_service`（L278）、`external_worker_account_service`（L127 优先本表） | ⚠ 旧列未弃用仍在读（SS-02） |
| 13 | 绩效评估（supplier/customer/item） | `evaluation_template / plan / plan_subject / score / result / action / adjustment / indicator` 8 YAML + `evaluation_provider_registry` | 8 个 `evaluation_*_service.py`（仅测试调用） | 无 API / 无 `action_runtime` | ⚠ 应用层不可达（SS-05） |
| 14 | 员工绩效 | `performance_*` 8 BO | 服务 + `performance_api.py` | 有 API | ✅ 与 #13 不冲突 |
| 15 | 商机 / 线索 / 活动 | `crm_opportunity / crm_lead / activity` | 服务 + `action_runtime` | CRM | ✅ 对齐 |
| 16 | 内部机会发布 | `internal_opportunity` | 服务 | 内部人才/Gig | ✅ 与销售商机不冲突 |
| 17 | 旧供应商生命周期聚合根 | `supplier_lifecycle_process / supplier_process_participant / supplier_form_*`（v448/v449） | **无** | 仅 v450 外键/测试/生成物 | ⚠ 悬空未废弃（SS-04） |

---

## 2. 漂移发现（逐条证据）

### SS-01（P0）供应商「资格结论」投影无生产者，读方仍以「唯一真源」消费

**现象**：同一名「供应商资格」下存在两张表、两套语义、两条互不相通的链路：

| 项 | 证书事实（在读） | 资格结论投影（空置） |
|---|---|---|
| 对象 / 表 | `supplier_certificate` / `supplier_qualifications`（复数） | `supplier_qualification` / `supplier_qualification`（单数） |
| schema | `meta/schemas/supplier_certificate.yaml:13-15` | `meta/schemas/supplier_qualification.yaml:10-15`（`generic_api_mode: read_only`，v450 建） |
| 字段语义 | 证书号、资质类型、`valid_from/valid_to`、`status`(valid/expiring/expired)，挂 `party_relation_id` | 结论 `decision`(qualified/conditionally_qualified/not_qualified) + scope(relation/category/org/site) + 有效期 + `status`，`source_process_id NOT NULL` |
| 写方 | `SupplierQualificationService` 写 `supplier_qualifications`（文件头 L8 自述「资质有效性真源 = `supplier_qualifications.status` + `valid_to`」） | **无**：`meta/services`、`meta/api`、`meta/jobs` 无任何 `supplier_qualification`（单数）INSERT/UPDATE；v450 头部声明「投影只由 projection service 在 approve 事务内写」，该服务从未落地 |
| 读方 | `supplier_lifecycle_service`（准入校验走证书）、`supplier_segmentation_service`（`QUALIFICATION_TABLE='supplier_qualifications'`，L26/L265/L282） | `quality_qualification_service.py:14`（「资质真源 = 供应商域投影 supplier_qualification」）+ L443 `SELECT ... FROM supplier_qualification`；`employee_compliance_service.py:28`（「supplier_qualification 为唯一真源」）+ L830 `SELECT qualification_no, decision, valid_to FROM supplier_qualification`；迁移 `v682__qualification_category_seed.py` 读 `supplier_qualification.category_id` |

**根因（命名占位冲突）**：
- 旧模型（2026-12-03 v0.7）已用对象 id `supplier_qualification` + 表 `supplier_qualification` 建了 v450 投影。
- 新生命周期规格（2026-12-05）§4.4.2 / §3.5 L239 要求「资质有效性唯一真源 = `supplier_qualification.status` + `valid_to`」，其 G11（L74）却写「已确认 schema 目录不存在 `supplier_qualification*`」——该前提**不成立**。
- 实现期落为 `supplier_certificate` / 表 `supplier_qualifications`（复数）以避让旧 id；结果是：**规格书按单数名字写的 SSOT 规则，字面指向了空置的旧投影表**，质量域与员工合规照字面接线，读到的就是空表。

**影响**：
- 质量门禁 `quality_qualification_service.validate_supplier_qualification` 已登记在 `guard_registry`（质量计划/收货/审批），开关 `quality.inspection.require_supplier_qualification` 默认 `false`（`spec-quality-master-data-2026-12-20.md:685`）。当前不触发；**一旦按 runbook 启用，全部供应商资质判定读到空表**（runbook `quality-gate-enablement.md:8,34` 却要求「由供应商域投影 `supplier_qualification` 有效记录」，而供应商域没有任何服务会产出它）。
- `employee_compliance_service.supplier_eligible`（L848）在 `_supplier_qualification_decision` 返回 `None`（空表）时给出 `SUPPLIER_NOT_QUALIFIED` 阻断（L830-845）；目前仅测试引用，接入派工/结算即整体误判。
- 员工合规读的 `decision` 具合格分级语义（L842 priority：`qualified` > `conditionally_qualified` > `not_qualified`），**证书表没有 `decision` 列**，因此「直接把质量域改读证书表」不是等价替换，需先拍 D-SS-1。

**建议验收点**：`python -m meta.tools.gate_readiness --gate quality_supplier_qualification --json` 的前置项与代码读表一致；`SELECT count(*) FROM supplier_qualification` 为空时，启用开关必须返回「未就绪」而不是「不合格」。

---

### SS-02（P0）自然人/客商手机邮箱三处同事实，且两份规格互斥

**声明冲突（文档层）**：

| 出处 | 声明 |
|---|---|
| `meta/schemas/contact.yaml:7-8` | 「手机 / 邮箱以本表（`contacts`）为准（`person_profile.mobile/email` 由 v465 回填）」 |
| `meta/schemas/person_contact.yaml:4` | 「SS1 唯一真源 = 本表（`person_contacts`）；`person_profiles.mobile / email` 迁移期只读，禁止新写入（旧列待 Contact 立项后 DROP）」 |
| `docs/specs/spec-crm-platform-2026-12-04.md` D5（L590） | 手机/邮箱迁入 `contact`；`person_profile` 停止新增写入 |
| `docs/specs/spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md` §14 SS1（L888） | 唯一真源 = `person_contact`（多值 + 生效期）；`person_profiles` 两列迁移期只读、废弃 |

两份规格各指定了**不同**的唯一真源，且 `person_contact.yaml` 写的是「待 Contact 立项后 DROP」——Contact 已立项落地，条件已过期。

**实现现状（三方并存、读写各自为政）**：

- 写：`contact_service.py` 只写 `contacts`（无同步到 `person_contacts` / `person_profiles`）；`self_service_handlers.py` 的人事自助申请只写 `person_contacts`（L60-64 `_TARGET_TABLES`，L166-240 按 `person_contact` 分支处理，不碰 `person_profiles`）；`person_profiles.mobile/email` 仅由 v704 一次性回填到 `contacts`，此后无人维护。
- 读：
  - `employee_self_service_service.py:278` 取 `person_profiles.mobile, email`；L287 又取 `person_contacts` 作为联系方式列表 → **同一响应里两份联系方式**；
  - `external_worker_account_service.py:125-140`：先读 `person_profiles.email`，为空才回退 `person_contacts`（优先级与 HCM「唯一真源 = person_contacts」相反）；
  - CRM 侧读 `contacts.mobile/email`。
- 唯一值守卫各自为政：`contacts` 主联系人由 `contact_service` 守卫；`person_contacts` 每类型主值由服务层守卫；两者互不感知。

**影响**：同一个人既是某供应商联系人又是员工时，任意一处改手机/邮箱，另外两处不更新；自助申请改 `person_contacts` 后，自助首页与外部账号仍优先展示 `person_profiles` 旧值。

**已定 D-SS-2：取向 A + 单向同步**（完整取向与对标见 §3 / 调研 T2）：

- **取向 A**：自然人联系方式（多值 + 生效期）唯一真源 = `person_contacts`（HCM SS1）；`person_profiles.mobile/email` 退役；`contacts.mobile/email` 降为客商联系卡展示快照（可选：`contact_service` 写 `contacts` 时对已绑定 `party_id` 单向同步 `person_contacts` 主值）。
- **取向 B**：`contacts` 唯一真源（CRM D5），HCM 改读 `contacts`。
- **取向 C**：三表并存，各自声明为「不同事实」。
- **取向 D**：三层分工——`person_contacts`（自然人渠道唯一可写）/ `contacts`（关系层角色化展示，写时同步或只读派生）/ `person_profiles.mobile/email` 退役遗留列。

无论选哪项，`contact.yaml:7-8` 的「以本表为准」都不能与 `person_contact.yaml` 的 SS1 同时自称唯一真源，必须随拍板结果同步改写措辞。

---

### SS-03（P1）默认供应商地点：单一指针缺少守卫，读路径绕过有效状态

**声明对齐**：`docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md:243`（默认 site = `vendor_account.default_outsourcing_location_id`，禁 `vendor_site.is_default`）；`vendor_site.yaml` 不设 `is_default` 列；**这一层是对齐的**。

**缺口**：

1. 写侧无守卫：`vendor_account.yaml` 的守卫只有 `relation_target_exists`、`party_reference_active`（L692-718），**没有**「默认地点必须属于本站供应商 `vendor_sites` 的有效绑定」；`vendor_sites` 侧的守卫 `vendor_site_binding_valid`（`guard_registry.py:3230-3284`）只约束 `vendor_sites` 自身写入（`location_type='supplier_site'` 且 `locations.party_id = vendor party_id`），不约束 `vendor_account` 的默认指针。
2. 写侧无回写：`vendor_site_service` 头部自述「默认 site 唯一真源 = `vendor_accounts.default_outsourcing_location_id`；本服务只做解析，不回写」（L12），方法清单内无任何写默认指针的逻辑 → 新建默认 site 不会自动落到 `vendor_account` 字段；v712 只是迁移期一次性回填。
3. 读侧两口径：
   - `VendorSiteService.resolve_default_site`（L163-185）按 `vendor_accounts.default_outsourcing_location_id` 取回 `vendor_sites` 行并附 `effective_status`，**不过滤** `effective_status != 'active'`；
   - `subcontract_service.py:1001-1010` 直接 `JOIN locations l ON l.id = va.default_outsourcing_location_id`，只校验 `pr.status='active'` 与 `l.location_type='supplier_site'`（L1009），**不校验** `vendor_sites` 绑定是否存在、是否 `active`、是否在 `valid_from/valid_to` 有效期内。

**影响**：默认地点可指向已过期/已失效/从未建立 `vendor_sites` 绑定的 `locations` 行，分包校验与 `effector` 视图将给出两套可用性结论；`vendor_site` 侧更新（失效/到期）不会影响默认指针。

**已定 D-SS-3：取向 A（新写入/提交阻断，存量读告警）**（完整取向与对标见 §3 / 调研 T3）：
- **取向 A**：① 在 `vendor_account` 写 `default_outsourcing_location_id` 时加守卫（`location_type='supplier_site'`、`locations.party_id = party2_id`、存在 `vendor_sites` 有效绑定）；② `subcontract_service` 的默认地点解析改走 `VendorSiteService.resolve_default_site` 并校验 `effective_status == 'active'`；③ 明确单向维护约定（通用 BO 维护 + 守卫，或 `VendorSiteService` mark-default 动作回写）。
- **取向 B**：只补守卫、不动读路径。
- **取向 C**：默认地点下沉到 `vendor_sites` 绑定层维护，`vendor_account` 指针改投影/缓存（需先改现规格口径）。
- 无效处理（已定）：新写入/变更/提交阻断（领域错误）；既有单据查询返回只读告警派生字段，不阻断历史数据。

---

### SS-04（P1）旧供应商生命周期聚合根悬空

**对象**：`supplier_lifecycle_process`、`supplier_process_participant`、`supplier_form_template / supplier_form_template_version / supplier_form_response / supplier_form_answer`（v448/v449 建）、`supplier_qualification_type`（这部分仍在用，见 #4/证书的 `qualification_type_id`）。

**证据**：
- `meta/services`、`meta/api`、`meta/jobs` 中 **无任何引用**（`grep supplier_lifecycle_process|supplier_process_participant|supplier_form_` 零命中，仅出现在 `meta/core/tenant_tables_generated.py`、`meta/generated/state_codes.py`、迁移、测试、`meta/schemas`）。
- `supplier_lifecycle_process.yaml` 头部注释（L9-11）仍引用 `supplier_preferred(party, org*party)` / `supplier_hold(...)` 投影表，全仓 **无这两个对象/表**。
- 新生命周期模型（2026-12-05）完全不使用 process 聚合根，阶段落在 `party_relations.lifecycle_stage`。
- 唯一残留依赖：v450 `supplier_qualification` 投影的 `source_process_id NOT NULL` 指向 `supplier_lifecycle_process`（SS-01 的同一链条）。
- 旧对象还留在自动菜单/权限/状态编目里（未 `skip_auto_menu`、无 `generic_api_mode: read_only`），用户可以从 UI 新建空的「流程」，无人消费。

**已定 D-SS-5：取向 A（标废弃 + 关 UI + 清死引用，不删表）**：标 `deprecated`（schema 头部注释 + 规格书）、关闭 UI/菜单（`skip_auto_menu: true` 或等价开关）、清理头部对 `supplier_preferred/supplier_hold` 的死引用；表本身本期不 DROP。

---

### SS-05（P1）绩效评估真源已立，但应用层未接线；分级读模型仍写死 None

**对象矩阵（`meta/schemas/evaluation_*.yaml` 8 个）**：`evaluation_template`、`evaluation_plan`、`evaluation_plan_subject`、`evaluation_score`、`evaluation_result`、`evaluation_action`、`evaluation_adjustment`、`evaluation_indicator`；另有 `evaluation_provider_registry`（代码注册表）与 `classification_scheme`。服务层 8 个 `meta/services/evaluation_*.py` 齐备（模板、计划、指标、计分、结果、动作、动作适配器、分类）。

**缺口 1 — 动作空转**：`party_relation.yaml:1262` 用 `action_runtime.service: "meta.services.supplier_lifecycle_service:SupplierLifecycleService"` 绑定到服务；`vendor_site.yaml` 同理。但 `evaluation_plan.yaml` 的 `transitions`（`run/score/submit/approve/close/cancel`）**没有** `action_runtime`（`grep 'service:' meta/schemas/evaluation_*.yaml` 零命中；`grep 'action_runtime:' meta/schemas/evaluation_*.yaml` 零命中）。`meta/core/generic_action.py` 的约定是「`action_runtime` 未声明 handler 的动作走通用路径」——即只改状态不执行计分/结果生成逻辑，会产生「状态已流转、分数/结果为空」的空转计划。同样，`meta/api` 与 `meta/api/wiring.py` 无任何 `evaluation` 引用，没有专用 API 入口。

**缺口 2 — 菜单/权限不同步**：`evaluation_template / evaluation_plan / evaluation_result` 的 YAML 声明了 `skip_auto_menu: true` + `menu:`（如 `evaluation_plan.yaml:332-336`：`evaluation-plans` / `/evaluation-plans`，同族还有 `evaluation-templates`、`evaluation-results`）。`meta/scripts/init_menu_permissions.py` 的静态菜单表**无对应条目**，L216-218 在 yaml 覆盖阶段抛 `ValueError("xxx.yaml 声明了菜单 ... 未在初始化脚本中登记")`；`meta/core/app_builder.py:841-846` 捕获后仅 `logger.error` 不阻塞启动 → 菜单/权限同步整体中断（已记录于 `docs/specs/spec-tenant-pg-rls-2026-12-16/plan-full-suite-pg-adaptation-2026-12-18.md` 的既有漂移）。

**缺口 3 — 下游未消费**：`supplier_segmentation_service.py:10`「绩效等级：只消费绩效对象结果；当前绩效对象未落地（P2）→ None」、L129 `'performance': None, # 绩效对象未落地（SEG-R04）`——与 evaluation 已落地的现状矛盾；同时 `SupplierSegmentationService` 无任何 API/action 引用（仅测试调用）。

**影响**：评估对象作为真源已建，但(a)无可用入口（菜单/权限不落库，专 API 无），(b)即便从通用 BO 改了状态也不产出分数/结果，(c)供应商分级读模型的绩效维度永远是 None。属「真源立了、消费方未接、写路径空转」，不属双真源。

**已定 D-SS-4：取向 A（本期接线）**（完整取向与对标见 §3 / 调研 T4）：
- **取向 A（接线）**：给 `evaluation_plan.yaml`（及必要对象）补 `action_runtime` 绑定到 `evaluation_plan_service` 等；`init_menu_permissions.py` 补 3 条菜单与权限；`supplier_segmentation_service` 消费 `evaluation_result`；加「yaml 声明菜单必须全部登记」的回归测试（防复发）。
- **取向 B（暂缓）**：移出 UI 菜单声明/置 `action_runtime` 为显式不可用并注明「本期待接线」，避免空转计划被误用；`supplier_segmentation_service` 注释改「本期待评估接线」。
- **取向 C（只读渐进）**：先做计划/模板只读入口与 `evaluation_result` 消费，动作侧显式禁用直到二期。

---

### SS-06（P2）vendor_site 有效状态派生双实现

派生规则目前一致（`status='inactive'→inactive`；`valid_from > today → scheduled`；`valid_to < today → expired`；否则 `active`），但有两份独立实现：
- 迁移视图 `meta/migrations/v711__vendor_site_effective_view.py`（`v_vendor_site_effective`，SQL CASE）；
- 服务 `meta/services/vendor_site_service.py:118-147`（`VendorSiteService.effective_status`，Python）；
- 头部注释（L15）与 L118 注释仍写「v467」，实际视图由 v711 创建（v467 是 `pii_export_gate`）→ 见 SS-07。

**已定处置（随 B3）**：有效期校验统一以 `VendorSiteService` 派生为读口径（不引入第二套实现），视图 `v711` 保持只读兼容；新增「视图与服务对边界日期（valid_from=今天、valid_to=今天、空值、inactive）逐档一致」的测试，并把注释改 v711。

---

### SS-07（P2）文档/注释漂移与迁移重号（边界发现）

| 位置 | 现状 | 应为 |
|---|---|---|
| `meta/schemas/contact.yaml:8` | 「person_profile.mobile/email 由 **v465** 回填」 | 回填迁移是 **v704__contact_info_backfill**（v465 是 `pii_reveal_request`） |
| `meta/services/vendor_site_service.py:15,118` | 「migration **v467**」「与 v467 视图同口径」 | **v711**（`v_vendor_site_effective`） |
| `docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md:74`（G11） | 「已确认 schema 目录不存在 `supplier_qualification*`」 | 实际存在（v450 旧对象），应改为「已存在旧对象 id `supplier_qualification`，新证书对象改用 `supplier_certificate`」 |
| 同上 L219/L239/L302/L390 | 把新证书对象命名为 `supplier_qualification` | 实现名为 `supplier_certificate`（表 `supplier_qualifications`），规格名需同步，否则 SS-01 会持续误导 |
| `meta/migrations/v698__crm_enums.py`（移植提交 `9749c87f`，2026-12-27） | 与另一会话 `e89348e9`（2026-12-29）新增的 `v698__add_item_structure_line_effectivity.py`（PLM）**重号** | 二者之一重编号；建议本次移植的 CRM 系列（v698–v704）整体顺延到下一个空闲段（v713–v719，保持内部顺序），或由 PLM 侧改号；需与对应会话确认 |
| 既有 `v608`（`approval_condition_mode` / `finance_expense_seed_sync`） | 两个 v608 并存 | 历史遗留，仅登记；`schema_migrations` 按文件名记录不会跳迁移，但版本号排序语义不唯一，建议后续统一改号 |

> 说明：迁移 runner 以 `migration_name` 记录，重号不会导致迁移被跳过；但 `migration_policy` / lint 的版本排序与「按版本号引用」的文档会出现歧义，且其他会话若继续分配同号会持续碰撞。

---

### SS-08（澄清）容易被误判为冲突、实际不冲突的几处

- `performance_*`（员工绩效 8 BO，`performance_api.py`）vs `evaluation_*`：`evaluation_plan_service.py:34` `OBJECT_TYPES = ('supplier','customer','item')`，不含 employee；不是两套同事实。
- `internal_opportunity`（内部机会发布：内部岗位/Gig/项目）vs `crm_opportunity`（销售商机）：语义不同。
- `activity`（客户/供应商活动共用）vs CRM 归属：单一实体多域共用，正确。
- `contact` 以 `party_relation` 为锚点（客户/供应商共用）：优于各自挂 `customer_account/vendor_account`，保留。
- `supplier_certificate` 的 `generic_api_mode` 未设 read_only（由通用 BO + 服务维护）与 `supplier_qualification` 显式 `read_only`：各自正确；冲突在**读方把 read_only 投影当真源**（SS-01），不在证书表可写。

---

## 3. 已定决策（D-SS-1 ~ D-SS-5，2026-12-29 拍板；对标见 `research-supplier-crm-ssot-head-products-2026-12-29.md` T1~T4）

> 采纳 2026-12-29 专业建议：**全部取 A 取向**（D-SS-2 为 A + `contacts` 单向同步）。实施细节以 §3.1 元数据模型驱动审视与 §4 细化批次为准。

| 编号 | 决策内容 | 已定取向 | 落地口径（摘要） | 状态 |
|---|---|---|---|---|
| D-SS-1 | 「供应商资格结论」真源归属 | **A：证书事实 + 结论对象两层**（保留 C 的短期安全网） | `SupplierQualificationService` 为 `supplier_qualification` 唯一写方；`party_relation.qualify` 通过后自动产出 relation 级 `qualified` 结论（valid_to=必需证书最早到期日）；`decision` 不由证书自动推导为其他值；门禁未就绪不得开启 | 已定 2026-12-29 |
| D-SS-2 | 自然人/客商联系方式真源 | **A + 单向同步** | `person_contacts` 为自然人联系方式唯一真源（多值+生效期）；`contacts.mobile/email` 降为客商联系卡展示快照，`contact_service` 写已绑定自然人时单向同步 `person_contacts` 主值（变更后 `is_verified=0`）；`person_profiles.mobile/email` 停读、回填后标 deprecated（不 DROP） | 已定 2026-12-29 |
| D-SS-3 | 默认地点守卫与读路径 | **A：补守卫 + 读路径走服务有效口径** | 新增守卫 `vendor_default_site_valid` 校验默认指针（supplier_site 类型、本供应商、存在 `vendor_sites` 绑定）；`subcontract_service` 改走 `VendorSiteService` 并校验 `effective_status == 'active'`；**新写入/提交阻断，存量读告警**；维护约定为通用 BO 维护 + 守卫（不回写双写） | 已定 2026-12-29 |
| D-SS-4 | evaluation 应用层接线 | **A：本期接线** | 6 个带 transitions 的评估对象补 `action_runtime`；`init_menu_permissions.py` 登记 3 条菜单与权限；`supplier_segmentation_service` 消费 `evaluation_result`；新增回归测试并清空 B0 白名单 | 已定 2026-12-29 |
| D-SS-5 | 旧聚合根处置 | **A：标废弃 + 关 UI + 清死引用**（不删表） | `supplier_lifecycle_process` / `supplier_process_participant` / `supplier_form_*`（4 个）头部标 DEPRECATED、`skip_auto_menu: true`、清理死引用；不删表、不删迁移 | 已定 2026-12-29 |

### 3.1 元数据模型驱动审视（实现约束）

> 视角：本平台的应用层以 **YAML schema（对象/字段/关系/模式）+ 行为绑定（transitions/action_runtime）+ 校验（guards/guard_registry）+ 迁移 + 种子脚本 + 生成物/测试门禁** 驱动。以下矩阵回答「每项决策改哪些元数据载体、由哪道门禁保证不回退」。

| 维度 | D-SS-1 资格结论 | D-SS-2 联系方式 | D-SS-3 默认地点 | D-SS-4 评估接线 | D-SS-5 旧聚合根 |
|---|---|---|---|---|---|
| **对象层（YAML schema）** | `supplier_qualification.yaml`：`source_process_id`/`revoked_by_process_id`/`category_id`/`org_id` 改可空；头部声明唯一写方；保持 `generic_api_mode: read_only`、无 transitions | `contact.yaml` 字段 description + 头注释改口径；`person_profile.yaml` mobile/email 标 `deprecated: true`；`person_contact.yaml` 头部声明写入口 | `vendor_account.yaml` `guards:` 增 `vendor_default_site_valid`；字段 description 补约束；`vendor_site.yaml` 不变 | 6 个 `evaluation_*.yaml` 补 `action_runtime`（或显式 `action_runtime_disabled: true`）；3 个 `ui_view_config.menu` 保持 YAML 单源 | `supplier_lifecycle_process/participant/form_*` 头部 DEPRECATED + `skip_auto_menu: true` |
| **行为层（action_runtime）** | `party_relation.yaml` 的 `qualify` 扩展可选 `qualification_*` 入参与 arg_map；`SupplierLifecycleService.qualify` 调结论写方（服务内部触发，不新增 BO action） | `contact_service` 保存钩子单向同步 `person_contacts`（无新 action） | 无新 action（守卫在通用写入路径生效） | 6 对象全部 transition 动作绑到既有 `evaluation_*_service`；subject 动作经 `evaluation_action_adapters.get_adapter(object_type)` 分派 | 移除/不声明菜单与动作 |
| **校验层（guards）** | 读方不变（仍读 `supplier_qualification`）；门禁 `gate_readiness` 增「写方就绪 + ≥1 条 active 结论」 | 读路径集中于 `person_contacts`（服务层收敛，非 guard） | `guard_registry.@register('vendor_default_site_valid')`；有效期校验复用 `vendor_site_service` 派生（不引入第二套实现） | `permission` 与 transitions 权限一致；菜单/权限经 `required_permissions` 种子落库 | — |
| **数据层（migration）** | 新迁移重建 `supplier_qualification`（可空 + `COALESCE` 唯一索引）；`source_process_id` 不再强制指向旧 process | 新迁移从 `person_profiles` 回填 `person_contacts`（幂等 `NOT EXISTS`）；不 DROP 旧列 | 不需要迁移（存量违规经只读巡检 `find_invalid_default_sites()` 输出） | 本次无需新迁移（`v705`/`v706` 已建评估表与参数） | 不删表/不删迁移 |
| **种子层（菜单/权限）** | `supplier_qualification` 无菜单声明（保持） | 无菜单变更 | 无菜单变更 | `init_menu_permissions.py` `system_menus` 增 `evaluation-templates/plans/results` 3 条；`app_builder` 菜单异常改 fail-fast | 若旧对象有菜单声明则移除并同步删种子 |
| **生成物/测试门禁** | `readonly-projection-writer` 登记断言；`schema-ddl-nullability-parity` | `person-contact-single-source` 跨表一致测试 | `vendor-default-site-guard` 单测 + `subcontract` 回归 | `schema-declared-menu-in-init-script`、`evaluation-action-runtime-bound` 白名单清零 | deprecated 清单断言（无菜单/无 system_menus 条目） |
| **统一元数据硬规则（本规格新增）** | M1 只读投影必须有「声明写方」登记并在测试中断言（否则门禁不得就绪） | M2 带 `transitions` 的对象必须有 `action_runtime` 覆盖全部动作或显式禁用标记 | M3 YAML `ui_view_config.menu.code` 必须在 `init_menu_permissions.system_menus` 登记（且脚本启动异常不得被静默吞掉） | M4 Schema YAML 与迁移 DDL 的 nullable/必填必须一致（`supplier_qualification.source_process_id` 漂移即反例） | M5 主数据字段退役采用「停读 + 回填 + YAML deprecated + 不 DROP」 |

---

## 4. 分批实施（细化方案；每批独立提交、独立验收）

> 执行顺序：**B0 → B6 → B1 → B2 → B3 → B4 → B5**（B6 先锁定迁移编号空间；B0 先把元数据安全网落下）。

### B0 — 文档口径 + 元数据安全网（无行为变更，先行）
- 文档：
  - `docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md`：G11（L74）与 §4.4.2 对象名 `supplier_qualification` → `supplier_certificate`（表 `supplier_qualifications`）；注明 v450 `supplier_qualification` 是结论投影，写方= `SupplierQualificationService`（B1）。
  - `docs/runbooks/quality-gate-enablement.md:8,34` 与 `spec-quality-master-data-2026-12-20.md:685`：门禁开启前提补「须存在有效资格结论且写方已就绪（B1 完成），在此之前开关不得置 true」。
  - `meta/schemas/contact.yaml` L7-8：版本注释 v465→v704（`v704__contact_info_backfill.py`），改写为「`person_contacts` 为自然人联系方式唯一真源；`contacts.mobile/email` 为客商联系卡展示快照」。
  - `meta/services/vendor_site_service.py` L15/L118：v467→v711；`supplier_lifecycle_process.yaml` 头部死引用 `supplier_preferred/supplier_hold` 改为「已不存在（历史对象）」。
- 元数据安全网（新增 `meta/tests/declaration/test_metadata_governance.py`，B0 落规则 + 过渡白名单，B4/B6 清空）：
  - `schema-declared-menu-in-init-script`：扫描 `meta/schemas/*.yaml` 的 `ui_view_config.menu.code`，必须在 `init_menu_permissions.py` 的 `system_menus` 中同 code；B0 白名单允许 `evaluation-templates/plans/results`（B4 接线后清空）。
  - `evaluation-action-runtime-bound`：带 `transitions` 的对象必须被 `action_runtime` 覆盖全部 action，或对象 YAML 显式 `action_runtime_disabled: true`；B0 白名单允许 `evaluation_*`（B4 清空）。
  - `operator-readonly-projection-guard`：`generic_api_mode: read_only` 对象必须在测试登记表 `READONLY_DECLARED_WRITERS` 中声明写方模块（可导入 + 模块内存在对目标表的写 SQL）；`supplier_qualification` 在 B1 前登记为 `PENDING`，B1 完成后改为 `meta.services.supplier_qualification_service`。
  - `migration-version-unique`：扫描 `meta/migrations/v(\d+)__*.py`，同号即失败；历史豁免仅 `v608` 与 B6 前的 `v698`。
- `meta/core/app_builder.py:841-846`：暂不改；在 B4 菜单登记完成后把菜单声明 `ValueError` 从 `logger.error` 改为启动期 fail-fast（先补菜单再加严，避免部署即崩）。
- **验收**：`python d:/filework/test.py --file meta/tests/declaration/test_metadata_governance.py`；`python -m meta.tools.declaration_gate`；`python scripts/sync_all_generated.py` 无新增漂移。

### B6 — 迁移重号（先行执行，锁定编号空间）
- 首选方案 2（PLM 侧单文件）：`v698__add_item_structure_line_effectivity.py` 顺延至下一空闲号（当前为 v713，改前确认未被占用），同步改其测试/引用；需与该提交会话协调。
- 兜底方案 1（CRM 侧 7 文件）：`v698__crm_enums.py`、`v699__contacts.py`、`v700__crm_leads.py`、`v701__crm_opportunities.py`、`v702__crm_opportunity_lines.py`、`v703__activities.py`、`v704__contact_info_backfill.py` 整体顺延 v713–v719，并更新 `db_backends.py`/测试引用。
- 后续新迁移编号基线：B6 完成后从空闲号续编（B1 记 `vNEXT1`、B2 记 `vNEXT2`），不复用旧号。
- **验收**：`migration-version-unique` 测试通过（仅 `v608` 历史豁免）；`python -m meta.tools.metadata_gate --steps migration_policy,migration_lint`；CRM 迁移测试全通过。

### B1 — 供应商资格收口（D-SS-1 = A）
**对象层（`meta/schemas/supplier_qualification.yaml`）**
- 保持 `generic_api_mode: read_only` + 无 transitions；头部写「唯一生产写方：`SupplierQualificationService`（无 CRUD 写路径）」；
- 字段：`source_process_id`、`revoked_by_process_id`、`category_id`、`org_id` 改 `required: false`（nullable）——一期 scope 以 relation 为核心，category/org/site 可选收窄；
- 关系：`..._to_source_process` / `..._to_revoke_process` / `..._to_category` / `..._to_org` 相应标注可空；字段 description 同步。
**数据层（新迁移 `vNEXT1`）**
- 重建 `supplier_qualification`：上述 4 列改可空；保留 `decision`/`status` CHECK 与全部索引；唯一索引改 `(tenant_id, relation_id, COALESCE(category_id,0), COALESCE(org_id,0), COALESCE(site_id,0), valid_from) WHERE status IN ('active','expired')`（避免 NULL 在唯一索引中不相等导致重复）；保留 `uid` 唯一约束；不删表、回滚说明随迁移头。
- 同步消除 M4 漂移：v450 DDL `source_process_id NOT NULL` 与 YAML `nullable: true` 不一致，以本迁移对齐。
**行为层**
- `meta/services/supplier_qualification_service.py` 新增：
  - `record_conclusion(relation_id, decision, actor, valid_from=None, valid_to=None, category_id=None, org_id=None, site_id=None, conditions=None, evidence_ref=None, next_review_at=None)`：校验 relation 为 vendor 且 stage ∈ {qualified, temporary}；decision 枚举校验；valid_to ≥ valid_from；同 scope 有效区间重叠抛稳定错误码 `SUPPLIER_QUALIFICATION_OVERLAP`；`qualification_no` 走既有编号服务（禁止直连 `number_sequences`，规避编号边界测试）；旧同 scope active 结论被覆盖时置 `superseded` + `superseded_by_id`；写入 `status='active'`，审计已由 aspect 覆盖。
  - `refresh_conclusion_status(today=None)`（active 且 `valid_to < today` → `expired`）与 `revoke_conclusion(...)`（→ `revoked`，`revoked_by_process_id` 可空）。
- `meta/schemas/party_relation.yaml` 的 `action_runtime` `party_relation.qualify`：`input_schema.properties` 增可选 `qualification_decision`（enum，默认 qualified）、`qualification_valid_to`、`qualification_category_id`、`qualification_org_id`、`qualification_site_id`、`qualification_conditions`；`arg_map` 以 `{params.x}` 传入；`description` 补「准入通过时产出供应商资格结论」。
- `meta/services/supplier_lifecycle_service.py`：
  - `qualify` 在 `_guard_qualify` 通过后调用 `record_conclusion`：缺省 `decision='qualified'`、`valid_from=today`、`valid_to=min(必需证书 valid_to)`；显式 `not_qualified` 与 qualify 同时出现按稳定错误码拒绝；
  - **修复 L432-440**：`_guard_qualify` 的 `except Exception` 会把非领域异常降级为 `logger.debug('资质校验跳过')`，改为只捕获带 `code` 的 `SupplierQualificationError`，其余异常上抛（避免结论写入失败被静默吞掉）。
- 不自动因 `suspend/revoke` 变更结论（结论与资格状态解耦，到期由 `refresh_conclusion_status` 处理）。
**读方/门禁层**
- `quality_qualification_service.py`（L14/L443）与 `employee_compliance_service.py`（L28/L830/L848）读口径保持不变（仍读 `supplier_qualification`）；补回归：`qualify` 后两读方通过；证书过期 + `refresh_conclusion_status` 后不通过。
- `gate_readiness`（`quality_supplier_qualification`）：就绪条件增「写方登记已生效（B1 完成）+ 库中存在 ≥1 条 active 结论」。
- **验收**：`python d:/filework/test.py --file meta/tests/service/test_supplier_qualification_service.py,meta/tests/service/test_supplier_lifecycle_service.py,meta/tests/service/test_quality_qualification_service.py,meta/tests/service/test_employee_compliance_service.py`（文件名以实查为准）；`python -m meta.tools.gate_readiness --gate quality_supplier_qualification --json`；`python -m meta.tools.metadata_gate --steps migration_policy,migration_lint`。

### B2 — 联系方式收口（D-SS-2 = A + 单向同步）
**对象层**
- `contact.yaml`：`mobile`/`email` 的 `description` 补「客商联系卡展示快照（非自然人联系方式真源）」；不删字段。
- `person_contact.yaml`：头部补「自然人联系方式唯一真源；写入口 = 自助服务 + `contact_service` 单向同步」；字段（多值 + `effective_start_date/effective_end_date` + `is_verified`）不变。
- `person_profile.yaml`：`mobile`/`email` 标 `deprecated: true` + description 前缀 `[DEPRECATED 2026-12-29]`；不 DROP、不删列。
**数据层（新迁移 `vNEXT2`）**
- 回填 `person_contacts`：`person_profiles.mobile/email` 非空且该 person 在 `person_contacts` 无对应 `contact_type`（mobile/email）记录时插入 `is_primary=1`、`is_verified=0`、`effective_start_date=COALESCE(updated_at, date('now'))`；幂等（`INSERT ... WHERE NOT EXISTS`）。
**服务层**
- `employee_self_service_service.py:278`：改读 `person_contacts`（有效窗口 + `ORDER BY is_primary DESC, effective_start_date DESC, id DESC LIMIT 1`）；L287 多值列表保留。
- `external_worker_account_service.py:125-140`：去掉 `person_profiles.email` 优先逻辑，统一读 `person_contacts`（无记录返回 None）。
- `contact_service.py`：保存 `contacts` 时若 `party_id` 为自然人（`parties.party_type='person'`）且 mobile/email 非空 → 单向 upsert `person_contacts` 主值（已有主记录：更新 value、`effective_start_date=today`、`is_verified=0`；无则插入 `is_primary=1`、`is_verified=0`）；组织联系人（非 person 或无 party）不同步；不做反向覆盖。
- **验收**：新增 `meta/tests/service/test_person_contact_single_source.py`（三读路径一致、单向同步与 is_verified 重置、组织联系人不同步、回填幂等）；`python d:/filework/test.py --file meta/tests/service/test_person_contact_single_source.py,meta/tests/service/test_employee_self_service_service.py,meta/tests/service/test_external_worker_account_service.py`（以实查为准）。

### B3 — 默认地点守卫与读路径（D-SS-3 = A）
**校验层**
- `meta/core/guard_registry.py` 新增 `@register('vendor_default_site_valid')`（与 `vendor_site_binding_valid` 同形）：
  - 字段 `default_outsourcing_location_id` 为空 → 通过；
  - 非空 → `locations.id` 存在、`location_type='supplier_site'`、`locations.party_id = party2_id`、存在 `vendor_sites` 绑定（`vendor_account_id = 当前账户` 且 `location_id = 指针`），否则 `GuardResult` 失败并给出具体原因（非站点 / 他供应商 / 未绑定）；
  - 有效期不在此守卫内另写一套派生，读路径复用 `vendor_site_service` 派生/`v711` 口径（同时落实 SS-06 一致性测试）。
- `meta/schemas/vendor_account.yaml` `guards:`（L692-718 附近）追加 `vendor_default_site_valid`，`fields: [default_outsourcing_location_id]`；字段 description 补「必须指向本供应商有效 `vendor_sites` 绑定的 supplier_site 地点」。
**服务层**
- `subcontract_service.py:1001-1010`：默认地点解析改走 `VendorSiteService.resolve_default_site`（或同源只读解析）+ `effective_status == 'active'` 校验：
  - 新建/变更/提交：无效 → 领域错误（阻断）；
  - 既有单据查询/列表：不阻断，返回只读告警派生字段（如 `default_location_warning`）；
  - 删除直联 `locations` 取默认的旧路径。
- `vendor_site_service.py`：新增只读巡检 `find_invalid_default_sites()`（输出 account/relation/pointer/原因）供 API/运维，不新建根目录脚本；注释修正 v467→v711。
- SS-06：补「视图 vs 服务边界日期（valid_from=今天/valid_to=今天/空/inactive）逐档一致」测试（响应本规格 §2 SS-06 已定处置）。
- **验收**：新增 `meta/tests/service/test_vendor_default_site_guard.py`（守卫 4 类拒绝 + 空值放行 + subcontract 新建阻断/存量读告警 + v712 数据全通过）；`python d:/filework/test.py --file meta/tests/service/test_vendor_default_site_guard.py,meta/tests/service/test_vendor_site_service.py,meta/tests/service/test_subcontract_service.py`（以实查为准）；`python -m meta.tools.declaration_gate`。

### B4 — 评估接线（D-SS-4 = A，本期接线）
**对象/行为层（action_runtime）**
- 为 6 个带 transitions 的评估对象补 `action_runtime`（与 `party_relation.yaml` L1262 起同形：`action_ref / service / method / arg_map / success_message / description / permission / governance: audit / idempotent / input_schema`）：
  - `evaluation_template.yaml`（publish/retire）、`evaluation_plan.yaml`（run/score/submit/approve/close/cancel）、`evaluation_plan_subject.yaml`（score/submit/complete/skip）、`evaluation_result.yaml`（confirm/supersede）、`evaluation_adjustment.yaml`（approve/reject/expire）、`evaluation_action.yaml`（approve/execute/fail/reject）；
  - service 指向既有 `evaluation_*_service` 的 transition 方法（`evaluation_plan_service.transition(plan_id, action, ...)` 已有；其余按实际方法名绑定，实施时逐一核对）；`evaluation_plan_subject` 动作经 `evaluation_action_adapters.get_adapter(object_type, ds)` 按 `object_type ∈ {supplier, customer, item}` 分派，非法 object_type 返回明确领域错误而非 500；
  - `permission` 与 transitions 中 `evaluation_*:<action>` 一致；`arg_map` 用 `{id}/{actor}/{params.*}`；
  - 暂不启用的动作必须在对象 YAML 写 `action_runtime_disabled: true` 并注明原因（禁止只留 transitions 无 handler）。
**种子层（菜单/权限）**
- `meta/scripts/init_menu_permissions.py` `system_menus`（L367 起）追加 3 条（`page_type: object_list`、`parent: master-data`，展示字段与 YAML 声明一致，运行期由 YAML 覆盖）：
  - `evaluation-templates`（path `/evaluation-templates`，sort 80，primary `evaluation_template`）、`evaluation-plans`（`/evaluation-plans`，sort 81，primary `evaluation_plan`）、`evaluation-results`（`/evaluation-results`，sort 82，primary `evaluation_result`）；
  - `bo_bindings` 的 `include_actions` 覆盖 CRUD + 各自 transition 动作名；`required_permissions` 列 `evaluation_template:publish|retire|read`、`evaluation_plan:run|score|submit|approve|close|cancel|read`、`evaluation_result:confirm|supersede|read` 等；
  - 不进 `MIGRATION_OWNED_MENUS`（脚本自有）。
- `meta/core/app_builder.py:841-846`：菜单声明 `ValueError` 改为启动期 fail-fast（错误含 schema 文件名与菜单 code）。
**服务层**
- `supplier_segmentation_service.py:129`：`'performance': None` 改为 `self._load_performance(relation)`：取该 vendor relation 的 `evaluation_result.status='confirmed'` 最新一条（经 `evaluation_plan_subject.supplier_relation_id` join，按 `period_end/confirmed_at` 倒序 LIMIT 1），返回 `{grade, normalized_score, result_id, period_end}`（字段以 `evaluation_result.yaml` 实列为准）；无结果返回 `None`；SQL 走租户守卫（`apply_tenant_scope` 范式）；注释删除「绩效对象未落地（SEG-R04）」。
**测试**
- 新增 `meta/tests/service/test_evaluation_wiring.py`：① 3 菜单登记且 `init_menu_permissions._apply_yaml_menu_declarations` 不抛错；② 6 对象 transitions 与 action_runtime 全覆盖 + service 方法可导入；③ 通用动作路径跑通 plan `draft→running→scoring→reviewing→approved→closed` + template publish→plan create；④ confirmed result 后 segmentation `performance` 非空且字段正确；⑤ 无 result 时为 `None`。
- 清理 B0 白名单（`schema-declared-menu-in-init-script`、`evaluation-action-runtime-bound`）。
- **验收**：`python d:/filework/test.py --file meta/tests/service/test_evaluation_wiring.py,meta/tests/service/test_evaluation_services.py`；本地执行 `python meta/scripts/init_menu_permissions.py` 无 ValueError。

### B5 — 旧聚合根废弃标注（D-SS-5 = A）
- 对象层：`supplier_lifecycle_process.yaml`、`supplier_process_participant.yaml`、`supplier_form_template.yaml`、`supplier_form_template_version.yaml`、`supplier_form_response.yaml`、`supplier_form_answer.yaml` 头部加 `# [DEPRECATED 2026-12-29] 历史准入聚合根，无生产写方；见 docs/specs/spec-supplier-crm-app-ssot-2026-12-29.md`；`ui_view_config.skip_auto_menu: true`（已有则保持）；若存在 `menu:` 声明则移除并同步删 `system_menus` 条目。
- 清理 `supplier_lifecycle_process.yaml` 头部对 `supplier_preferred/supplier_hold` 死引用；`2026-12-05-supplier-lifecycle-spec.md` 增「历史对象（已废弃）」小节，写明替代：证书 `supplier_certificate` + 结论 `supplier_qualification`（B1）。
- 代码引用：全仓 grep `supplier_lifecycle_process|supplier_process_participant|supplier_form_`，仅保留 v450 迁移 FK 与历史测试引用；删除/停用仍在读这些表的业务路径；不删表、不删迁移。
- **验收**：`declaration_gate`、`rule_catalog --check`、`python scripts/sync_all_generated.py`；元数据测试断言废弃清单对象无 menu 声明且无 `system_menus` 条目。

---

## 5. 门禁与测试（新增；随 B0/B1/B3/B4/B6 落地）

| 建议门禁/测试 | 拦截的问题 | 落点 |
|---|---|---|
| `schema-declared-menu-in-init-script` | YAML `menu:` 未登记到 `init_menu_permissions.py`（SS-05 已踩） | `meta/tests/declaration/` 或 `meta/scripts/init_menu_permissions.py --check` |
| `migration-version-unique` | 迁移重号（SS-07 v698） | `meta/tests/migrations/` 或 `meta/tools/metadata_gate` |
| `operator-readonly-projection-guard` | 读方把 `generic_api_mode: read_only` 的对象当真源（SS-01 模式） | 声明测试：凡 `read_only` 对象在被服务读取前必须登记「写入服务」 |
| `vendor-site-effective-parity` | 视图与 Python 派生不一致（SS-06） | `meta/tests/migrations/test_vendor_site_migrations.py` 或 service 测试补边界 |
| `person-contact-single-source` | 三表读路径不一致（SS-02） | `meta/tests/service/` 新增跨表一致性用例 |
| `evaluation-action-runtime-bound` | 评估动作无 handler 空转（SS-05） | 声明测试：带 `transitions` 的评估对象必须有 `action_runtime` 或显式标记 |
| `schema-ddl-nullability-parity` | Schema YAML 与迁移 DDL 必填/可空漂移（B1 发现 `source_process_id`） | `meta/tests/migrations/`（本次触及表 `supplier_qualification`） |
| `deprecated-object-no-menu` | 废弃对象仍有菜单入口（SS-04） | 复用 `meta/tests/declaration/test_metadata_governance.py` |

**验证入口（遵循铁律）**：
- 测试唯一入口：`python d:/filework/test.py --file <path>`（禁 pytest）
- 迁移/声明门禁：`python -m meta.tools.metadata_gate --steps migration_policy,migration_lint`、`python -m meta.tools.declaration_gate`
- 规则编目：`python -m meta.tools.rule_catalog --check`
- 质量门禁就绪：`python -m meta.tools.gate_readiness --gate quality_supplier_qualification --json`

---

## 6. 拍板结论与实施期默认口径（非待决项）

D-SS-1 ~ D-SS-5 已于 2026-12-29 全部拍板（见 §3），无评审待决问题。以下为实施期默认口径（实现时按此执行，不再回评审）：

1. **B6**：首选 PLM 单文件改号；若该会话不可协调，回落 CRM 7 文件顺延 v713–v719；以 git 冲突最小为准。
2. **B1 编号与边界**：`qualification_no` 走既有编号服务（不直连 `number_sequences`）；`decision` 缺省 `qualified`，显式 `not_qualified` 不得与 `qualify` 同用；同 scope 有效区间重叠以稳定错误码拒绝，旧结论置 `superseded`。
3. **B2 同步方向与验证**：`person_contacts` 为主；`contact_service` 仅单向同步（改值后 `is_verified=0` 待重验）；组织联系人不同步；`person_profiles.mobile/email` 不 DROP。
4. **B3 无效处理**：新写入/变更/提交阻断、既有查询告警；守卫只校静态绑定（类型/归属/绑定存在），有效期由读路径按单一派生口径校验。
5. **B4 动作范围**：6 个带 transitions 对象的全部动作绑 `action_runtime`；如某动作对应服务方法暂不齐，必须在对象 YAML 写 `action_runtime_disabled: true` 并登记验收清单，不得留 transitions 无 handler。
6. **B5 旧表**：保留表结构与 v450 的 FK（不 DROP、不删迁移）。

---

## 7. 本轮核查方式（只读，无代码改动）

- 代码/规格逐项比对：`meta/schemas/supplier_certificate.yaml`、`supplier_qualification.yaml`、`supplier_lifecycle_process.yaml`、`contact.yaml`、`person_contact.yaml`、`person_profile.yaml`、`vendor_account.yaml`、`vendor_site.yaml`、`evaluation_plan.yaml`、`party_relation.yaml`；
- 服务/迁移/脚本：`supplier_qualification_service.py`、`supplier_lifecycle_service.py`、`supplier_segmentation_service.py`、`quality_qualification_service.py`、`employee_compliance_service.py`、`employee_self_service_service.py`、`external_worker_account_service.py`、`self_service_handlers.py`、`contact_service.py`、`vendor_site_service.py`、`subcontract_service.py`、`guard_registry.py`、`v450__supplier_qualification_projection.py`、`v704__contact_info_backfill.py`、`v711__vendor_site_effective_view.py`、`v682__qualification_category_seed.py`、`init_menu_permissions.py`、`app_builder.py`、`generic_action.py`；
- 全仓检索确认「无写方 / 无 API / 无 action_runtime」的结论均以 `meta/services`、`meta/api`、`meta/jobs`、`meta/core` 范围内的 grep 零命中为准；
- 规格/runbook 交叉核对：`2026-12-05-supplier-lifecycle-spec.md`、`spec-crm-platform-2026-12-04.md`、`spec-hcm-...-2026-12-05.md`、`spec-quality-master-data-2026-12-20.md`、`quality-gate-enablement.md`；
- 版本/提交：`git log` 核对 `fecf4ce4` 之后 HEAD 已推进至 `cd8356a3`，工作树干净（`git status --short` 空）；`v698` 重号由 `e89348e9`（2026-12-29）与 `9749c87f`（2026-12-27）产生。
