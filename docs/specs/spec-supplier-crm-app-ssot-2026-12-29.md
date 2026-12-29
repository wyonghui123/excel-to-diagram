# 供应商 / CRM / 绩效评估领域应用层业务对象单一事实收口规格（SASS v1）

> **日期**：2026-12-29 ｜ **状态**：待评审（只读审视，未改代码、未改动任何 schema/服务/迁移）
> **审视基线**：`main` @ `cd8356a3`（本次移植提交 `fecf4ce4` 之后由其他会话继续合并）
> **性质**：从「领域应用层业务对象 — 单一事实（SSOT）」视角，对 2026-12-25~12-29 从 `crm-main` 移植的内容（CRM P0、绩效评估引擎、供应商生命周期 P2/P1、品类授权、vendor_site）及周边存量对象做真源核对，给出**待定决策项**与分批收口方案。
> **范围约束**：只处理「同一个业务事实在对象/服务/读方之间的归属不一致」；不改业务语义；除 §4 中逐项列出并经确认的项外，不改 DDL、不删表、不改既有迁移文件。
> **决策状态**：§3 的 D-SS-1 ~ D-SS-5 **全部为待定**（本规格不预设结论；头部产品对标依据见下方调研文档，最终取向由评审拍板）。
>
> **对标调研**（决策依据，结论待定）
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

**待定决策（D-SS-1 ~ D-SS-5，全部待定；详见 §3 与调研 T1~T4）**

- D-SS-1（待定）：证书事实 = `supplier_qualifications`；`supplier_qualification` 投影的归属与处置未定——候选取向：A 补唯一生产服务（证书事实 + 结论对象两层）/ B 读方改读证书（放弃 decision/scope）/ C 冻结投影并加硬门；不允许未经拍板进入半接线状态。
- D-SS-2（待定）：自然人联系方式与客商联系卡的边界未定——候选取向：A `person_contacts` 唯一真源 + `contacts` 快照 + `person_profiles.mobile/email` 退役 / B `contacts` 唯一 / C 三表并存各自声明 / D 三层分工（主体渠道对象 + 关系角色展示 + 旧列退役）。
- D-SS-3（待定）：默认地点是否补「必须指向有效绑定」守卫、分包/闸门读路径是否统一走服务层有效口径、默认指针由谁维护、无效时阻断还是告警——均待拍板。
- D-SS-4（待定）：`evaluation_*` 本期接线范围未定——候选取向：A 补齐 `action_runtime` + 菜单/权限种子 + segmentation 消费 / B 标 `本期待接线` 并关闭菜单声明 / C 只读渐进接线。
- D-SS-5（待定）：旧聚合根 `supplier_lifecycle_process` 等标废弃 + 关 UI + 清死引用 / 删表（平台惯例不做）——待拍板。

**实施批次**：B0 文档口径 → B1 资格收口 → B2 联系方式收口 → B3 默认地点守卫 → B4 评估接线 → B5 旧聚合根废弃标注 → B6 迁移重号处理。**各批依赖的 D-SS-x 未拍板前不执行**；每批独立提交、独立验收。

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

**待定决策 D-SS-2（候选取向见调研 T2，不预设结论）**：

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

**待定决策 D-SS-3（候选取向见调研 T3，不预设结论）**：
- **取向 A**：① 在 `vendor_account` 写 `default_outsourcing_location_id` 时加守卫（`location_type='supplier_site'`、`locations.party_id = party2_id`、存在 `vendor_sites` 有效绑定）；② `subcontract_service` 的默认地点解析改走 `VendorSiteService.resolve_default_site` 并校验 `effective_status == 'active'`；③ 明确单向维护约定（通用 BO 维护 + 守卫，或 `VendorSiteService` mark-default 动作回写）。
- **取向 B**：只补守卫、不动读路径。
- **取向 C**：默认地点下沉到 `vendor_sites` 绑定层维护，`vendor_account` 指针改投影/缓存（需先改现规格口径）。
- 附加待定：默认地点无效时 `subcontract_service` 阻断还是告警。

---

### SS-04（P1）旧供应商生命周期聚合根悬空

**对象**：`supplier_lifecycle_process`、`supplier_process_participant`、`supplier_form_template / supplier_form_template_version / supplier_form_response / supplier_form_answer`（v448/v449 建）、`supplier_qualification_type`（这部分仍在用，见 #4/证书的 `qualification_type_id`）。

**证据**：
- `meta/services`、`meta/api`、`meta/jobs` 中 **无任何引用**（`grep supplier_lifecycle_process|supplier_process_participant|supplier_form_` 零命中，仅出现在 `meta/core/tenant_tables_generated.py`、`meta/generated/state_codes.py`、迁移、测试、`meta/schemas`）。
- `supplier_lifecycle_process.yaml` 头部注释（L9-11）仍引用 `supplier_preferred(party, org*party)` / `supplier_hold(...)` 投影表，全仓 **无这两个对象/表**。
- 新生命周期模型（2026-12-05）完全不使用 process 聚合根，阶段落在 `party_relations.lifecycle_stage`。
- 唯一残留依赖：v450 `supplier_qualification` 投影的 `source_process_id NOT NULL` 指向 `supplier_lifecycle_process`（SS-01 的同一链条）。
- 旧对象还留在自动菜单/权限/状态编目里（未 `skip_auto_menu`、无 `generic_api_mode: read_only`），用户可以从 UI 新建空的「流程」，无人消费。

**待定处置 D-SS-5（与 D-SS-1 联动）**：候选取向——A 标 `deprecated`（schema 头部注释 + 规格书）、关闭 UI/菜单（`skip_auto_menu: true` 或等价开关）、清理头部对 `supplier_preferred/supplier_hold` 的死引用；B 删 schema/表（平台惯例不做）。表本身本期不 DROP。

---

### SS-05（P1）绩效评估真源已立，但应用层未接线；分级读模型仍写死 None

**对象矩阵（`meta/schemas/evaluation_*.yaml` 8 个）**：`evaluation_template`、`evaluation_plan`、`evaluation_plan_subject`、`evaluation_score`、`evaluation_result`、`evaluation_action`、`evaluation_adjustment`、`evaluation_indicator`；另有 `evaluation_provider_registry`（代码注册表）与 `classification_scheme`。服务层 8 个 `meta/services/evaluation_*.py` 齐备（模板、计划、指标、计分、结果、动作、动作适配器、分类）。

**缺口 1 — 动作空转**：`party_relation.yaml:1262` 用 `action_runtime.service: "meta.services.supplier_lifecycle_service:SupplierLifecycleService"` 绑定到服务；`vendor_site.yaml` 同理。但 `evaluation_plan.yaml` 的 `transitions`（`run/score/submit/approve/close/cancel`）**没有** `action_runtime`（`grep 'service:' meta/schemas/evaluation_*.yaml` 零命中；`grep 'action_runtime:' meta/schemas/evaluation_*.yaml` 零命中）。`meta/core/generic_action.py` 的约定是「`action_runtime` 未声明 handler 的动作走通用路径」——即只改状态不执行计分/结果生成逻辑，会产生「状态已流转、分数/结果为空」的空转计划。同样，`meta/api` 与 `meta/api/wiring.py` 无任何 `evaluation` 引用，没有专用 API 入口。

**缺口 2 — 菜单/权限不同步**：`evaluation_template / evaluation_plan / evaluation_result` 的 YAML 声明了 `skip_auto_menu: true` + `menu:`（如 `evaluation_plan.yaml:332-336`：`evaluation-plans` / `/evaluation-plans`，同族还有 `evaluation-templates`、`evaluation-results`）。`meta/scripts/init_menu_permissions.py` 的静态菜单表**无对应条目**，L216-218 在 yaml 覆盖阶段抛 `ValueError("xxx.yaml 声明了菜单 ... 未在初始化脚本中登记")`；`meta/core/app_builder.py:841-846` 捕获后仅 `logger.error` 不阻塞启动 → 菜单/权限同步整体中断（已记录于 `docs/specs/spec-tenant-pg-rls-2026-12-16/plan-full-suite-pg-adaptation-2026-12-18.md` 的既有漂移）。

**缺口 3 — 下游未消费**：`supplier_segmentation_service.py:10`「绩效等级：只消费绩效对象结果；当前绩效对象未落地（P2）→ None」、L129 `'performance': None, # 绩效对象未落地（SEG-R04）`——与 evaluation 已落地的现状矛盾；同时 `SupplierSegmentationService` 无任何 API/action 引用（仅测试调用）。

**影响**：评估对象作为真源已建，但(a)无可用入口（菜单/权限不落库，专 API 无），(b)即便从通用 BO 改了状态也不产出分数/结果，(c)供应商分级读模型的绩效维度永远是 None。属「真源立了、消费方未接、写路径空转」，不属双真源。

**待定决策 D-SS-4（候选取向见调研 T4，不预设结论）**：
- **取向 A（接线）**：给 `evaluation_plan.yaml`（及必要对象）补 `action_runtime` 绑定到 `evaluation_plan_service` 等；`init_menu_permissions.py` 补 3 条菜单与权限；`supplier_segmentation_service` 消费 `evaluation_result`；加「yaml 声明菜单必须全部登记」的回归测试（防复发）。
- **取向 B（暂缓）**：移出 UI 菜单声明/置 `action_runtime` 为显式不可用并注明「本期待接线」，避免空转计划被误用；`supplier_segmentation_service` 注释改「本期待评估接线」。
- **取向 C（只读渐进）**：先做计划/模板只读入口与 `evaluation_result` 消费，动作侧显式禁用直到二期。

---

### SS-06（P2）vendor_site 有效状态派生双实现

派生规则目前一致（`status='inactive'→inactive`；`valid_from > today → scheduled`；`valid_to < today → expired`；否则 `active`），但有两份独立实现：
- 迁移视图 `meta/migrations/v711__vendor_site_effective_view.py`（`v_vendor_site_effective`，SQL CASE）；
- 服务 `meta/services/vendor_site_service.py:118-147`（`VendorSiteService.effective_status`，Python）；
- 头部注释（L15）与 L118 注释仍写「v467」，实际视图由 v711 创建（v467 是 `pii_export_gate`）→ 见 SS-07。

**候选择向（待定）**：任选其一为唯一实现（如视图作为 SQL 单点、服务读视图/抽公共谓词，或服务作为单点、视图退役），或至少新增一条「视图与服务对边界日期（valid_from=今天、valid_to=今天、空值、inactive）逐档一致」的测试，并把注释改 v711。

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

## 3. 待定决策（D-SS-1 ~ D-SS-5，**全部待定**；头部产品对标见 `research-supplier-crm-ssot-head-products-2026-12-29.md` T1~T4）

> 本表不设「推荐」结论；每项仅列候选取向与判断要点，最终取向待评审拍板后回填「已定」与理由。

| 编号 | 决策内容 | 候选取向（均待定） | 判断要点 | 状态 |
|---|---|---|---|---|
| D-SS-1 | 「供应商资格结论」真源归属 | A. 证书 `supplier_qualifications` 为事实，补「结论生成服务」写 `supplier_qualification`（解除 `source_process_id` 对旧 process 的强依赖或补来源）；B. 读方改读证书、放弃 decision/scope 维度（能力降级）；C. 维持现状仅标注未投产（开关保持 false） | 头部共性：证书事实与资格结论分层、结论带范围+有效期+来源（调研 T1）；A 保留 decision 与 scope 但需定触发点，C 零成本但须硬门防误启用 | 待定 |
| D-SS-2 | 自然人/客商联系方式真源 | A. `person_contacts` 唯一，`person_profiles.mobile/email` 退役，`contacts.mobile/email` 快照；B. `contacts` 唯一（CRM D5），HCM 改读 contacts；C. 三表并存各自声明；D. 三层分工（`person_contacts` 唯一可写 + `contacts` 关系角色展示 + 旧列退役） | 头部共性：渠道对象独立多值可带生效期/验证，关系层可角色化引用/快照（调研 T2）；纯员工身份只能靠 `party_id` 锚定，`contacts` 挂 `party_relation` 覆盖不到 | 待定 |
| D-SS-3 | 默认地点守卫与读路径 | A. 补 `vendor_account` 守卫 + `subcontract_service` 走服务有效口径（+维护约定二选一）；B. 只补守卫不动读路径；C. 默认地点改由 vendor_site 绑定层维护并回写 | 头部共性：交易可用性 = 关系状态 + 站点/组织绑定 + 有效期的联合判定（调研 T3）；读路径绕过有效期存在分包在过期地点执行的风险；无效时阻断/告警待定 | 待定 |
| D-SS-4 | evaluation 应用层接线 | A. 补齐 `action_runtime` + 菜单/权限种子 + segmentation 消费；B. 本期待接线，关闭菜单声明并加门禁；C. 只读渐进（计划/模板只读 + result 消费，动作禁用） | 头部共性：对象化引擎 + 入口 + 结果消费闭环（调研 T4）；YAML 菜单声明已导致 `init_menu_permissions` 抛错，半接线状态须消除，但消除方式待定 | 待定 |
| D-SS-5 | 旧聚合根处置 | A. 标废弃 + 关 UI + 清死引用；B. 删除 schema/表（按平台惯例不做） | 与 D-SS-1 联动，避免读者误以为存在流程实例 | 待定 |

---

## 4. 分批实施（每批独立提交、独立验收；**所依赖的 D-SS-x 未拍板不执行**）

### B0 — 文档口径（无代码风险；其中涉及 D-SS-2/D-SS-5 措辞的项待拍板后执行）
- 改 `docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md`：G11（L74）与 §4.4.2 对象名 `supplier_qualification` → `supplier_certificate`（表 `supplier_qualifications`），并注明 v450 旧 `supplier_qualification` 是废弃投影。
- 改 `meta/schemas/contact.yaml` L7-8（v465→v704；「以本表为准」改为与 D-SS-2 一致的表述）。
- 改 `meta/services/vendor_site_service.py` L15/L118 注释（v467→v711）。
- 改 `supplier_lifecycle_process.yaml` 头部对 `supplier_preferred/supplier_hold` 的死引用（标注已不存在）。
- **验收**：文档 diff 仅注释/规格；`python -m meta.tools.declaration_gate` 无新增违规；`python scripts/sync_all_generated.py` 无新增漂移（只改注释不涉及生成物）。

### B1 — 供应商资格收口（按 D-SS-1）
- 若选 A：新增结论生成服务（消费 `supplier_qualifications` + 评估/评审结论），**唯一写方**写 `supplier_qualification`（或新建轻量结论表，须评审）；解除对 `supplier_lifecycle_process` 的强依赖（`source_process_id` 可空或改来源）；补迁移回填现有证书。
- 若选 B：改 `quality_qualification_service`、`employee_compliance_service` 读 `supplier_qualifications`，同步改判定语义与 `scope_map` 契约（能力降级需评审确认）。
- 若选 C（短期）：不动代码，改 `docs/runbooks/quality-gate-enablement.md:8,34` 与规格注明「投影未投产，开关不得开启」，并在 `gate_readiness` 增加「读表为空即未就绪」硬门。
- **验收**：`python -m meta.tools.gate_readiness --gate quality_supplier_qualification --json` 结果与实际读表一致；`quality_qualification_service` / `employee_compliance_service` 相关测试；`python d:/filework/test.py --file meta/tests/service/test_quality_qualification_service.py,...`（按实际文件）。

### B2 — 联系方式收口（按 D-SS-2）
- 改 `employee_self_service_service.py:278` 不再以 `person_profiles.mobile/email` 为主来源（改 `person_contacts` 主值），L287 保留多值列表；
- 改 `external_worker_account_service.py:125-140` 统一以 `person_contacts` 为第一来源（或明确保留 fallback 并注记）；
- `contact_service` 写入已绑定 `party_id` 时同步 `person_contacts` 主值（单向，若采纳 A+同步方案）；
- 新增迁移（新号，不得与现有冲突）从 `person_contacts` 回填 `person_profiles` 遗留列一次；旧列置 deprecated 注释（不 DROP）。
- **验收**：三个读路径对同一 `person_id` 返回一致；新增一致性测试；`init_menu_permissions` 不受影响。

### B3 — 默认地点守卫与读路径
- `vendor_account.yaml` 增守卫（默认地点必须为该供应商有效 `vendor_sites` 绑定的 `locations`）；`guard_registry` 登记；
- `subcontract_service.py:990-1015` 默认地点解析改走 `VendorSiteService.resolve_default_site` + `effective_status == 'active'`（不满足时按约定阻断/告警）；
- 新增测试：过期/未绑定默认地点被拒或告警；v712 回填后默认指针与绑定一致。
- **验收**：`python d:/filework/test.py --file meta/tests/service/test_vendor_site.py`、相关 subcontract 测试；`declaration_gate`。

### B4 — 评估接线（按 D-SS-4）
- 若选 A：`evaluation_plan.yaml` 等补 `action_runtime`（绑定 `evaluation_plan_service` 等），`init_menu_permissions.py` 补 `evaluation-templates/plans/results` 菜单与权限；`supplier_segmentation_service` 消费 `evaluation_result` 替换 `'performance': None`；新增「YAML 声明菜单必须全部在初始化脚本登记」的回归测试；
- 若选 B：移除 3 处 `menu:` 声明或改为不可见登记，并在规格/注释标注「本期待接线」；`supplier_segmentation_service` 注释更新。
- **验收**：`init_menu_permissions` 不再抛 ValueError；evaluation 相关测试；`python d:/filework/test.py --file ...evaluation...`。

### B5 — 旧聚合根废弃标注（按 D-SS-5）
- `supplier_lifecycle_process.yaml`、`supplier_process_participant.yaml`、`supplier_form_*.yaml` 头部加 `DEPRECATED` 说明并关闭 UI 暴露（`skip_auto_menu: true` 并处置对应菜单/权限种子）；
- 不删表、不删迁移；在 `spec-supplier-lifecycle-spec.md` 增加「历史对象」一节。
- **验收**：`declaration_gate`、`rule_catalog --check`、`python scripts/sync_all_generated.py`（或对应生成步骤）通过。

### B6 — 迁移重号（与 PLM 会话确认后执行）
- 方案 1：CRM 系列 v698–v704 整体顺延到 v713–v719（保持内部顺序，含迁移文件的 `requires_tables`/依赖检查与测试引用、`db_backends.py` 中登记路径）；
- 方案 2：由 PLM 侧重编号其 v698；
- **验收**：`meta/migrations` 无重复版本号（新增 lint/测试：`len(set(versions)) == len(versions)`）；`python -m meta.tools.metadata_gate --steps migration_policy,migration_lint`；CRM 迁移测试全通过。
- 既有 `v608` 重复仅登记，另开单处理。

---

## 5. 门禁与测试（建议新增）

| 建议门禁/测试 | 拦截的问题 | 落点 |
|---|---|---|
| `schema-declared-menu-in-init-script` | YAML `menu:` 未登记到 `init_menu_permissions.py`（SS-05 已踩） | `meta/tests/declaration/` 或 `meta/scripts/init_menu_permissions.py --check` |
| `migration-version-unique` | 迁移重号（SS-07 v698） | `meta/tests/migrations/` 或 `meta/tools/metadata_gate` |
| `operator-readonly-projection-guard` | 读方把 `generic_api_mode: read_only` 的对象当真源（SS-01 模式） | 声明测试：凡 `read_only` 对象在被服务读取前必须登记「写入服务」 |
| `vendor-site-effective-parity` | 视图与 Python 派生不一致（SS-06） | `meta/tests/migrations/test_vendor_site_migrations.py` 或 service 测试补边界 |
| `person-contact-single-source` | 三表读路径不一致（SS-02） | `meta/tests/service/` 新增跨表一致性用例 |
| `evaluation-action-runtime-bound` | 评估动作无 handler 空转（SS-05） | 声明测试：带 `transitions` 的评估对象必须有 `action_runtime` 或显式标记 |

**验证入口（遵循铁律）**：
- 测试唯一入口：`python d:/filework/test.py --file <path>`（禁 pytest）
- 迁移/声明门禁：`python -m meta.tools.metadata_gate --steps migration_policy,migration_lint`、`python -m meta.tools.declaration_gate`
- 规则编目：`python -m meta.tools.rule_catalog --check`
- 质量门禁就绪：`python -m meta.tools.gate_readiness --gate quality_supplier_qualification --json`

---

## 6. 未决问题（评审需拍板）

1. **D-SS-1 选 A/B/C**：若选 A，结论生成服务的触发点（证书审批 / 评估结果 / 手工评审）与 `decision` 字段来源需确认；若选 B，是否接受质量域失去 `decision` 与 `scope` 维度。
2. **D-SS-2**：`contacts.mobile/email` 是保留为「联系卡独立事实」还是改读 `person_contacts`；`person_profiles.mobile/email` DROP 的时间点与回填方向。
3. **D-SS-3**：`subcontract_service` 对默认地点无效时是阻断还是告警（影响既有分包单据）。
4. **D-SS-4**：评估引擎本期的接线范围（仅计划/模板，还是含评分/结果/动作全部）；菜单权限种子与前端路由是否同步。
5. **B6**：迁移重号由哪一侧改（影响 9749c87f 与 e89348e9 两批提交的归属会话）。

---

## 7. 本轮核查方式（只读，无代码改动）

- 代码/规格逐项比对：`meta/schemas/supplier_certificate.yaml`、`supplier_qualification.yaml`、`supplier_lifecycle_process.yaml`、`contact.yaml`、`person_contact.yaml`、`person_profile.yaml`、`vendor_account.yaml`、`vendor_site.yaml`、`evaluation_plan.yaml`、`party_relation.yaml`；
- 服务/迁移/脚本：`supplier_qualification_service.py`、`supplier_lifecycle_service.py`、`supplier_segmentation_service.py`、`quality_qualification_service.py`、`employee_compliance_service.py`、`employee_self_service_service.py`、`external_worker_account_service.py`、`self_service_handlers.py`、`contact_service.py`、`vendor_site_service.py`、`subcontract_service.py`、`guard_registry.py`、`v450__supplier_qualification_projection.py`、`v704__contact_info_backfill.py`、`v711__vendor_site_effective_view.py`、`v682__qualification_category_seed.py`、`init_menu_permissions.py`、`app_builder.py`、`generic_action.py`；
- 全仓检索确认「无写方 / 无 API / 无 action_runtime」的结论均以 `meta/services`、`meta/api`、`meta/jobs`、`meta/core` 范围内的 grep 零命中为准；
- 规格/runbook 交叉核对：`2026-12-05-supplier-lifecycle-spec.md`、`spec-crm-platform-2026-12-04.md`、`spec-hcm-...-2026-12-05.md`、`spec-quality-master-data-2026-12-20.md`、`quality-gate-enablement.md`；
- 版本/提交：`git log` 核对 `fecf4ce4` 之后 HEAD 已推进至 `cd8356a3`，工作树干净（`git status --short` 空）；`v698` 重号由 `e89348e9`（2026-12-29）与 `9749c87f`（2026-12-27）产生。
