# 研究：跨领域 PII 权限盘点与收敛建议（只读评估清单）

> 日期：2026-12-15｜性质：**只读评估**（本清单不含代码/角色/迁移改动）
> 关联：`spec-bo-generalization-p8-2026-12-12.md` §18（D14-11）、`spec-hcm-pii-encryption-access-audit-2026-12-07.md`、`spec-pii-metadata-driven-targets-2026-12-08.md`
> **已采纳并实施（2026-12-15）**：决策与落地方案见 `spec-pii-permission-adaptation-2026-12-15.md`（批 1–4）。四项拍板结论：① 演示用 `admin`/手工权限集，暂不建角色模板；② 履约提货人永久脱敏不建码、销售/采购联系人共享 `order_contact:sensitive_read`、电子签参与者 `esign_contact:sensitive_read`；③ HCM 遗留 `restricted` 统一补齐 `semantics.pii`（短期保留 `restricted` 兼容，永久脱敏不可揭示）；④ 既有 5 码不改名，新码统一 `:sensitive_read` 并由架构守卫约束。

## 0. 结论摘要

1. **现有对象级揭示权限不算细**：全库只有 5 个对象码，字段共用对象码，没有按字段建码；真正的问题是命名不统一（`:decrypt` / `:sensitive_read`）且缺少**角色打包**，管理员直接面对对象码会碎片化。
2. **不建议继续加细权限码**：内部保留 `semantics.pii.reveal_permission` 对象级判定；对外用领域角色模板打包；不需要揭示的场景只做永久脱敏/后四位，不建码。
3. **非 HCM 领域确有同类场景**：销售/采购订单联系人快照、零售代提授权人、电子签外部参与方均含自然人联系方式但未声明 PII；HCM 内部另有 `sensitivity: restricted` 与 `semantics.pii` 两套口径。
4. **`candidate:sensitive_read` 默认不授权主要是开箱/演示与测试覆盖缺口，不是生产安全漏洞**：生产管理员可通过权限集中心手工建角色授权；测试因多使用 `admin`（`*`）未覆盖默认角色矩阵。

## 1. 现状盘点（读代码证据）

| 项 | 现状 | 证据 |
|---|---|---|
| 揭示接口 | 校验权限码、用途码、原因、限流；成功/拒绝均写 `access_audit_logs`；L4 走双人授权 | `meta/api/pii_reveal_api.py`、`meta/core/pii_access_audit.py` |
| 权限码来源 | 由 YAML `semantics.pii.reveal_permission` 派生并同步 | `meta/services/permission_sync_service.py` |
| 预置角色 | 仅 `admin`（`*`）/ `editor` / `viewer`，无 HR/招聘/合规角色 | `meta/scripts/init_auth.py` `SEED_ROLES` |
| 角色管理 UI/API | 已有权限集 CRUD、权限分配、用户绑定、数据权限 | `meta/api/permission_set_api.py`、`src/views/SystemManagement/PermissionSetCenter.vue` |
| 揭示权限码 | 5 个对象 / 8 处声明：`candidate:sensitive_read`(3)、`dependent:decrypt`(1)、`person_bank_account:decrypt`(2)、`person_document:sensitive_read`(1)、`person_identification:decrypt`(1) | `meta/schemas/candidate.yaml` 等 5 个 schema |
| 默认授权 | v564 只建码不授予任何角色（`admin` 靠 `*` 命中） | `meta/migrations/v564__hcm_recruiting_pii_reveal_permission.py` |

## 2. 权限粒度评估与收敛建议

### 2.1 判断

- 对象级（而非字段级）粒度是合适的：同一对象的多个敏感字段共用同一揭示码，数量可控。
- 不宜继续给每个对象/字段新增零散码，否则权限集配置成本高于收益。
- 对外产品视图应以**领域角色模板**为主，对象码只作为底层实现细节。

### 2.2 收敛建议

1. **内部保留对象级 metadata 判定**，不按字段建码。
2. **对外提供角色模板（权限集模板）**，由模板打包对象码：
   - `hcm_recruitment`：招聘业务权限 + `candidate:sensitive_read`
   - `hcm_employee_admin`：人事业务权限 + `dependent:decrypt` / `person_document:sensitive_read` / `person_identification:decrypt` / `person_bank_account:decrypt`
   - `hcm_health_compliance`：健康检查相关（若确需揭示再挂码，否则只保留脱敏）
   - `sales_ops` / `fulfillment_operator` / `esign_admin`：按后续跨领域盘点结果决定是否需要揭示码
3. **统一后续命名**：新对象统一 `对象:sensitive_read`；既有 5 个码暂不改名，避免迁移噪音。
4. **不建无必要的揭示码**：能长期只展示脱敏值/后四位的字段（如仅核销校验用后四位）不建揭示码。
5. **禁止**把揭示码授予通用 `editor` / `viewer`；也不要把揭示、导出、清理合并给同一角色（职责分离）。

## 3. 跨领域 PII 场景清单

| 领域 | 对象 / 字段 | 现状 | 风险 | 建议 |
|---|---|---|---|---|
| 销售 | `sales_order.contact_name_text` / `contact_phone_text` | 注释已认定 PII、排除出审计；无 `semantics.pii`，无读面脱敏/揭示 | 列表、详情、导出可能明文展示外部联系人电话 | 评估 L3 + 后四位/脱敏；若订单跟进需看全，用一个领域角色（如 `sales_contact:sensitive_read`）打包，不按单建码 |
| 采购 | `purchase_order.contact_name_text` / `contact_phone_text` | 同销售 | 同销售 | 同销售；与销售共用领域码或统一 `external_contact:sensitive_read` |
| 零售履约 | `fulfillment_pickup.authorized_pickup_name` / `authorized_pickup_phone` | 后四位参与核销，但完整明文落库且无脱敏声明 | 代提人个人信息明文可见 | 最适合仅保留后四位/固定脱敏；门店核销不需要完整揭示；若客服确有需要再用履约域角色控制 |
| 电子签 | `signature_participant.email` / `mobile` | 外部签署人联系方式，无 `semantics.pii` | 签署链接邮箱/手机明文展示 | 建议 L3 脱敏；是否允许发送方管理员揭示由业务定，权限挂电子签域 |
| HCM 一致性 | `person_profile.mobile` / `email`、`person_contact.content` | 仅 `sensitivity: restricted`（导出排除），无 `pii` 级别/掩码/揭示码 | 与 candidate/dependent 口径不一致，Console PII 面板漏列 | 后续统一到 `semantics.pii`（注意迁移期只读遗留列与 Contact 对象迁出计划） |
| HCM 一致性 | `occupational_health_exam` 的 L3 限制说明字段 | 有 `pii.level/mask`，无 `reveal_permission` | 若业务要求揭示会无码可用；若只要求脱敏则正常 | 先确认业务是否需要揭示；需要则统一命名补码，不需要则保持永久脱敏 |
| 内部/企业标识 | `user.email`、`org.email`、`vendor_invoice.supplier_tax_no` | 内部目录/企业联系方式/商业税号 | 不属于个人 PII 揭示模型 | 不纳入 `semantics.pii.reveal_permission`；按内部目录可见或商业敏感导出控制处理 |

## 4. 角色与测试适配建议

### 4.1 开箱 / 演示

- **只做演示/验收**：使用 `admin`（`*`）或管理页手工建权限集并授给演示 HR 账号即可，无需改角色体系。
- **产品化交付**：再新增领域角色模板迁移（如 `hr_recruiter`），并绑定演示 HR 账号；`editor` / `viewer` 保持不授揭示码。

### 4.2 测试缺口

- 补“候选人揭示”主链测试：有 `candidate:sensitive_read` → 200 + 成功审计；无权限 → 403 + 拒绝审计；`editor` / `viewer` 始终无权。
- 补角色矩阵守卫测试：防止后续误把 `candidate:sensitive_read` 加入 `editor` / `viewer` 的 CRUD 自动授权集合。
- 现有测试多走 `admin` 或显式授权，无法覆盖开箱默认矩阵，这是本轮 D14-11 讨论被放大的直接原因。

## 5. 只读落地清单（建议顺序，尚未执行）

| 优先级 | 项 | 范围 | 验收点 |
|---|---|---|---|
| P0 | 最小测试补齐 | 仅测试：候选人揭示有/无权限 + 审计 + 默认角色守卫 | 不新建角色、不改生产授权；测试全绿 |
| P0 | 演示决策落档 | 明确演示使用 `admin` 或手工权限集，不把默认拒绝改为默认授予 | spec §18 决策记录更新 |
| P1 | 领域角色模板 | 权限集模板（可先 HCM 招聘/人事两包） | 管理员可一键套用；不暴露对象码给日常操作 |
| P1 | 非 HCM 外部联系人脱敏 | 先做销售/采购联系人与履约代提电话的读面掩码评估与方案确认（是否揭示由业务定） | 无权限时不出现明文；核销后四位不受影响 |
| P2 | HCM `semantics.pii` 口径统一 | `person_profile` / `person_contact` / 体检说明字段的级别与揭示码复核 | Console PII 面板与导出规则一致 |
| P2 | 电子签外部参与方 | `signature_participant.email/mobile` 脱敏与权限方案 | 外部签署人联系方式不明文外泄 |
| P2 | 权限码命名规范 | 新增对象统一 `:sensitive_read`；既有 5 码是否迁移另评估 | lint/评审口径固化 |

## 6. 待拍板问题

1. 演示/交付目标：仅用 `admin` 演示，还是建设领域角色模板？
2. 销售/采购/履约/电子签的外部联系人：只需要脱敏展示，还是需要“有权限可揭示完整值”？
3. HCM 遗留 `sensitivity: restricted`（`person_profile` / `person_contact` / 体检说明）是否纳入统一 `semantics.pii` 改造？
4. 既有 5 个揭示码是否在后续一次性统一命名（涉及 v564/v318 权限种子与角色授权迁移）？
