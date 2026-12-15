# Spec：PII 权限模型跨领域适配（外部联系人脱敏 · revealable 开关 · HCM 统一）

> 日期：2026-12-15｜前序研究：`research-pii-permission-inventory-2026-12-15.md`
> 状态：已完成（批 1–4 全部落地）

## 0. 实现契约摘要（执行期只读本节）

**已采纳决策**：① 演示/当前用 `admin` 或手工权限集，暂不建通用角色模板；② 非 HCM 外部联系人默认脱敏：`fulfillment_pickup` 永久脱敏不建码，`sales_order`/`purchase_order` 共享域码，`signature_participant` 脱敏 + 域码揭示并审计；③ HCM 遗留 `sensitivity: restricted` 统一声明到 `semantics.pii`，短期保留 `restricted` 兼容；④ 既有 5 个揭示码不改名，新对象统一 `<object>:sensitive_read`，禁止新增 `:decrypt`。

| 批次 | 做什么 | 关键改动 | 出口条件 |
|---|---|---|---|
| **B1** | 永久不可揭示开关 + 命名守卫 | `pii_targets` 识别 `semantics.pii.revealable: false`（不派生目标、不建码、揭示接口返回 `PII_FIELD_INVALID`）；`occupational_health_exam.restriction_note` 标 `revealable: false`；新增架构守卫：新揭示码必须 `:sensitive_read`，既有 5 码白名单 | 新增失败测试转绿；`test_pii_metadata_guard` 全绿并移除 quarantine 条目 |
| **B2** | 非 HCM 外部联系人声明 | `fulfillment_pickup`：`authorized_pickup_name` mask `name` / `authorized_pickup_phone` mask `last4`，均 `revealable: false`；`sales_order` + `purchase_order`：`contact_name_text` mask `name` / `contact_phone_text` mask `last4`，共享 `reveal_permission: order_contact:sensitive_read`；`signature_participant`：`email` mask `redacted` / `mobile` mask `last4`，`reveal_permission: esign_contact:sensitive_read` | 读面掩码、目标派生、权限码派生（不自动授权）、导出排除四类测试通过；权限码无需迁移（`permission_sync_service` 自动建码） |
| **B3** | HCM `restricted` → `semantics.pii` 统一 | `_mask_pii_value` 新增 `phone`（复用 `_mask_phone`）、`email`（复用 `_mask_email`）、`auto`（按值形态复用 restricted 口径）；`person_profile.mobile/email`、`person_contact.value` 补 `pii`（L3 + 对应 mask + `revealable: false`），保留 `sensitivity: restricted`；自助读面直读 DB 不受影响 | 既有掩码输出逐位不变；导出仍排除；自助接口测试通过；quarantine 清空相关条目 |
| **B4** | candidate 揭示主链测试 + 决策固化 | 补齐 `candidate:sensitive_read` 有/无权限、成功/拒绝审计测试；验证 editor/viewer 默认无该权限；研究文档/本 spec 记录角色模板暂缓决策 | `test_pii_reveal_all`、招聘契约测试与守卫测试通过 |

**明确不做**：新建通用角色体系 / `hr_recruiter`、`hcm_employee_admin` 角色模板（产品化前再建）；既有 5 码（`person_identification:decrypt`、`person_bank_account:decrypt`、`person_document:sensitive_read`、`dependent:decrypt`、`candidate:sensitive_read`）改名；揭示接口行级 Owner scope（本批采用域权限码 + 审计，行级范围后续评估）；`occupational_health_exam` 新增揭示能力。

**测试命令**（禁 pytest，L1）：`python d:\filework\test.py --file <测试文件>`；前端如涉及：`npx vitest run <测试文件>`。
**提交口径**：每批单独提交，只 `git add` / `git commit -- <显式 pathspec>`，不夹带他人改动；回滚按批 `git revert <hash>`。

## 1. 背景与决策依据

研究结论（`research-pii-permission-inventory-2026-12-15.md`）：PII 掩码由 `meta/core/field_masking_service.py` 按 YAML `semantics.pii` / `sensitivity: restricted` 自动生效；揭示目标与权限码由 `meta/core/pii_targets.py` 从 `semantics.pii` 派生，优先级 字段 > 对象 > `<object>:decrypt`；揭示接口 `POST /api/v2/person/pii/reveal` 校验权限码、用途码、原因、限流，写 `access_audit_logs`（L4 另需双人 `grant_token`）；`permission_sync_service.derive_object_permissions` 自动收集显式 `reveal_permission` 建码且默认不授权。

本轮不引入角色模板，不改既有 5 码命名，把非 HCM 外部联系人也纳入同一套「默认掩码 + 域权限码揭示 + 审计」模型，同时把 HCM 遗留 `restricted` 的元数据补齐到 `semantics.pii`。

## 2. B1 契约：`revealable: false` 与命名守卫

### 2.1 `pii_targets` 语义

- 字段 `semantics.pii.revealable` 缺省为可揭示（兼容既有全部声明）。
- 显式 `revealable: false`（布尔 false / `'false'` / `0` / `'no'` / `'n'` / `'f'` / 空串）时：
  - 该字段不进入 `get_targets()`，`resolve_target()` 返回 `None`；
  - `is_l4_object()` 不受其影响（只看剩余可揭示目标）；
  - `derive_object_permissions()` 不产生对应权限码；
  - 揭示接口走既有 `target is None` 分支，返回 400 `PII_FIELD_INVALID`，不写成功审计。
- `field_masking_service._build_pii_plan` 仅看 `mask` / `last4_column`，与 `revealable` 解耦：声明了 `revealable: false` + `mask` 的字段仍正常读面掩码。
- 前端不依赖 `revealable`：无 `reveal_permission` 即无揭示入口（`piiField.resolveRevealPermission` 返回空），`extract_pii_rule` 白名单无需新增键。

### 2.2 命名守卫（架构测试）

- 既有白名单 5 码：`person_identification:decrypt`、`person_bank_account:decrypt`、`person_document:sensitive_read`、`dependent:decrypt`、`candidate:sensitive_read`。
- 规则：注册表中所有显式声明的 `semantics.pii.reveal_permission`（对象级 + 字段级）与 `pii_targets.get_targets()` 派生出的所有权限码，必须命中白名单或以 `:sensitive_read` 结尾；否则测试失败并列出违规码。
- 默认 fallback `<object>:decrypt` 保留在代码里作为兼容兜底，但真实 YAML 若新增未声明 `reveal_permission` 的 PII 字段会被本守卫拦截（应显式声明 `<object>:sensitive_read` 或 `revealable: false`）。

### 2.3 本批一并处理的历史债

`occupational_health_exam.restriction_note`（L3 / `mask: redacted`）此前无 `reveal_permission`，fallback 派生出 `occupational_health_exam:decrypt` 且未进派生入口，导致 `test_derived_permissions_are_seeded` 在 quarantine。按「无须揭示则永久脱敏」口径补 `revealable: false`，并移除 `meta/tests/quarantine.json` 对应条目。

## 3. B2 契约：非 HCM 外部联系人

| 对象 | 字段 | level | mask | 揭示策略 |
|---|---|---|---|---|
| `fulfillment_pickup` | `authorized_pickup_name` | L3 | `name` | `revealable: false`（永久脱敏，不建码） |
| `fulfillment_pickup` | `authorized_pickup_phone` | L3 | `last4` | `revealable: false`（仅保留后四位用于核销展示） |
| `sales_order` | `contact_name_text` | L3 | `name` | `reveal_permission: order_contact:sensitive_read` |
| `sales_order` | `contact_phone_text` | L3 | `last4` | `reveal_permission: order_contact:sensitive_read` |
| `purchase_order` | `contact_name_text` | L3 | `name` | `reveal_permission: order_contact:sensitive_read` |
| `purchase_order` | `contact_phone_text` | L3 | `last4` | `reveal_permission: order_contact:sensitive_read` |
| `signature_participant` | `email` | L3 | `redacted` | `reveal_permission: esign_contact:sensitive_read` |
| `signature_participant` | `mobile` | L3 | `last4` | `reveal_permission: esign_contact:sensitive_read` |

- 掩码策略沿用既有 `_mask_pii_value`：`name` 保留首字符其余 `*`；`last4` 仅保留末 4 位字符；`redacted` 固定 `[REDACTED]`；空值保持原样。
- 共享域码 `order_contact:sensitive_read` 同时服务销售订单与采购订单联系人；新码由 `permission_sync_service` 自动建码，默认不授予任何角色（`admin` 通配或手工权限集授予）。
- `esign_contact:sensitive_read` 作为电子签联系人揭示的域权限码：授予「发件人/管理员类」权限集后，揭示成功与拒绝均写 `access_audit_logs`；本批不做记录所有者行级校验（记入待评估项）。
- 导出：`export_headers_mixin._should_export_field` 对 `pii.level in ('L3','L4')` 或声明 `pii.mask` 的字段直接排除，以上字段自动不进通用导出；列表/详情读面经 `crud.mask_records` 自动掩码。
- 核销/业务服务仍直读 DB 原值，不影响后四位核销逻辑。

## 4. B3 契约：HCM `restricted` 与 `semantics.pii` 统一

| 对象 | 字段 | 新增 `pii` | 保留的兼容声明 |
|---|---|---|---|
| `person_profile` | `mobile` | `level: L3, mask: phone, revealable: false` | `sensitivity: restricted` |
| `person_profile` | `email` | `level: L3, mask: email, revealable: false` | `sensitivity: restricted` |
| `person_contact` | `value` | `level: L3, mask: auto, revealable: false` | `sensitivity: restricted` |
| `occupational_health_exam` | `restriction_note` | `revealable: false`（已有 L3 / redacted） | `sensitivity: restricted` |

- `_mask_pii_value` 新增策略：`phone` → `_mask_phone`（`138****8000`）；`email` → `_mask_email`（`a***@domain`）；`auto` → 复用 restricted 值形态判定（邮箱 / 手机号 / 其他整体 `[REDACTED]`）。
- 当前读面会先跑 restricted 计划再跑 pii 计划，两者输出逐位一致（`138****8000`、`a***@example.com`、地址 `[REDACTED]`），既有 `test_field_masking` 断言不变。
- 保留 `sensitivity: restricted`：导出继续排除；`_build_plan` 继续兼容未迁移字段。
- 自助接口 `meta/api/self_service_api.py` 通过服务层直读 DB 组装快照，不经过 `mask_record`；但 `employee_self_service_service._project_rows` 会按元数据 `semantics.pii.level` 裁剪 L3/L4 列。为保持 §7「本人联系方式 L1 自见明文」，新增 `_SELF_VISIBLE_PII_FIELDS`（`person_profile.mobile/email`、`person_contact.value`）白名单放行；其余 L3/L4 字段照旧整列裁剪。
- 本批不改变「能否揭示」：上述字段沿用原 restricted 的不可揭示语义（`revealable: false`）；若后续业务需要揭示，改声明 `<object>:sensitive_read` 并走权限集授予。

## 5. B4 契约：candidate 揭示主链测试与决策固化

- 接口主链：`POST /api/v2/person/pii/reveal` 对 `candidate` 的 `phone`（`last4` 掩码）与 `email`（`redacted` 掩码）：
  - 持 `candidate:sensitive_read` + 合法用途码/原因 → 200 返回明文、`Cache-Control: no-store`、审计 `result=success`；
  - 缺权限 → 403 `PII_FORBIDDEN`、审计 `result=denied`；
  - 默认角色 `editor` / `viewer` 未被授予 `candidate:sensitive_read`（`seed_role_permissions` 校验）。
- 决策固化：当前演示与交付使用 `admin` 或手工权限集；`hr_recruiter` / `hcm_employee_admin` 角色模板在通用角色体系产品化前不建；既有 5 码保持不变，后续随角色模板/权限迁移批量映射到 `:sensitive_read`。

## 6. 验证与回滚

| 批次 | 主要验证文件 |
|---|---|
| B1 | `meta/tests/service/pii/test_pii_targets.py`、`meta/tests/architecture/test_pii_metadata_guard.py` |
| B2 | 新增 `meta/tests/service/pii/test_pii_schema_declarations.py`、`meta/tests/service/field/test_field_masking.py`、`meta/tests/architecture/test_pii_metadata_guard.py` |
| B3 | `meta/tests/service/field/test_field_masking.py`、`meta/tests/service/pii/test_pii_schema_declarations.py`、自助接口相关测试 |
| B4 | `meta/tests/api/test_pii_reveal_all.py`、`meta/tests/service/recruiting/test_recruiting_ui_contracts.py` |

每批独立提交；回滚使用 `git revert <批提交 hash>`（仅涉及本 spec 声明文件，无 DB 迁移）。

## 7. 实施记录

| 批次 | 提交 | 验证结果 |
|---|---|---|
| B1 | `86adaa07` | `test_pii_targets` 10 passed；`test_pii_metadata_guard` 6 passed（移除 quarantine 条目后原 skipped 用例转绿） |
| B2 | `3fd7f52d` | 新增 `test_pii_schema_declarations` 4 passed；回归：`test_field_masking` 23、`test_signature_ui_meta` 9、`test_signature_api_list` 8、`test_sales_order_header_snapshot` 58 passed |
| B3 | `e19f2cc3` | `test_pii_schema_declarations` 10 passed；运行期发现自助快照因 `pii.level=L3` 裁剪本人联系方式，补 `_SELF_VISIBLE_PII_FIELDS` 后 `test_employee_self_service_service` 52、`test_self_service_api` 38 passed；`test_field_masking` 23、`test_pii_metadata_guard` 6 passed |
| B4 | 本批 | `test_pii_reveal_all` 44 passed（含 candidate phone/email 揭示成功/拒绝审计）；`test_pii_metadata_guard` 7 passed（新增 editor/viewer 默认不获揭示码守卫） |

**落地说明**：
- 新揭示码 `order_contact:sensitive_read`、`esign_contact:sensitive_read` 由 `permission_sync_service` 自动建码；当前由 `admin` 通配或手工权限集授予，未新增角色/迁移。
- 行级 Owner scope（发件人仅能看自己发起的签署参与方）未实现，登记为后续评估项；当前控制为域权限码 + 访问审计。
- 导出排除依赖 `export_headers_mixin._should_export_field` 的 PII 规则（L3/L4 或声明 mask 一律不走通用导出），B2/B3 字段已自动覆盖且测试断言。
- 既有 5 个揭示码保持原样；新增命名守卫禁止再引入非 `:sensitive_read` 的新码或默认 `:decrypt` 兜底落到真实 YAML。
