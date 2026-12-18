# OD-P4-5 评估报告：`org` / `org_unit` 是否物理收敛

> 状态：评估完成（仅评估，不实施；依据 `spec-org-domain-unification-2026-12-18.md` OD-P4-5）
> 日期：2026-12-19
> 结论：**当前不建议物理合表**；保留 `org`（安全/运营组织）与 `org_unit`（HCM 人事组织）分表 + 分型，通过 `org_kind/org_subtype`、`org_hierarchy_*`、`org_entity_versions` 统一语义与投影；待明确触发条件出现后另立 spec 实施。

## 1. 背景

OD-P0~P4 已落地：

- `orgs.org_kind/org_subtype` 为组织分类唯一真源，`org_type` 降为只读兼容投影；
- 多用途层级 `org_hierarchy_def/version/node/closure`（目的 `security/management/reporting/...`），按 purpose 分阶段切换唯一写手 `OrgHierarchyService`；
- 生效版本 `org_entity_versions` + 调整单 `org_adjustments/org_adjustment_items` 统一驱动 `org` 与 `org_unit` 的版本化变更；
- 岗位汇报线 `position_hierarchy_edges` 与组织角色分派 `org_role_assignments` 分离；
- `org_unit.security_org_id` 仅做权限映射（共享 helper `meta/core/org_security_mapping.py`），`org_unit` 不直接授权；
- `org_legal_entity` / `party_internal` 视图由 YAML 声明生成，`org_functions.legal_entity` 为过渡投影。

## 2. 现状对比

| 维度 | `org`（安全/运营组织） | `org_unit`（HCM 人事组织） |
|---|---|---|
| 主键与业务键 | `orgs.id` / `code` | `org_unit.id` / `code` |
| 分类 | `org_kind` + `org_subtype` | 固定实体类 `hcm_org` + `org_type`（子类型） |
| 层级 | `orgs.parent_id` → 切换后 `org_hierarchy_node(purpose=security/...)` | `org_unit.parent_id` → 切换后 `org_hierarchy_node(purpose=hcm_management)` |
| 权限 | `org_data_permissions` / `org_permission_sets` 授权对象；security 层级可授权 | 不授权；`security_org_id` 映射到 `orgs` |
| 法人身份 | `org_kind='legal_entity'` | `legal_entity_id` 为组织默认法人属性 |
| 人员归属 | 无直接 HR 成员事实 | `employment → assignment.org_unit_id` 为 HR 成员真源 |
| 历史版本 | `org_entity_versions(org_entity='org')` | `org_entity_versions(org_entity='org_unit')` |
| 外部引用 | 权限、`org_functions`、`party internal` 镜像、审批/数据范围 | 任职、成员投影、招聘/薪酬等 HCM 模块、岗位所属 |

## 3. 收益评估（若物理合并）

- 单一 `organization` 基表 + 类型扩展表可减少一套 CRUD / 主数据档案 / 重复字段（`code`、`name`、`parent_id`、`status`）。
- 统一 `org_entity` 维度，避免部分查询按 `orgs`、部分按 `org_unit`。
- 版本与调整单可统一外键到单表主键。

## 4. 成本与风险

1. **权限回归不可接受风险**：AC-OD-18/19 要求权限语义零变更；`org` 主键被 `org_data_permissions`、`org_permission_sets`、`dimension`、`auth_api` join、`party` 等大量消费者引用。换主键或合并表 ID 空间会穿透权限解析与缓存失效。
2. **HCM 外键面广**：`assignment`、`position`、`employee`、`recruitment`、`payroll` 等模块按 `org_unit.id` 关联；迁移需同步改外键、索引、DTO、前端路由与导入导出。
3. **语义混杂**：`org_unit.security_org_id` 的过渡映射本次只做 helper 收口；合表后需先解决“一个组织是否同时是安全组织与人事组织”的多对多历史数据，存在数据冲突与人工评审成本。
4. **双写与回滚窗口**：合表必须经历“影子表/双写/回放校验/切读/回滚”长周期，收益不足以覆盖当前阶段风险。
5. **元数据与生成物**：所有视图、生成器、schema lint、capability matrix、UI 配置均以对象分表为前提；合表将触发大面积生成物重算与测试基线调整。

## 5. 若未来立项的分阶段迁移方案（仅方案，不执行）

| 阶段 | 内容 | 出口校验 |
|---|---|---|
| S0 评估立项 | 新增独立 spec；补充消费者清单与 ID 空间方案（推荐保留原 ID + 类型前缀映射） | 评审通过；权限快照基线冻结 |
| S1 只读视图层 | 新增 `organization_base` / `organization_type_ext` 投影视图或物化表，不改变写入 | 全量读写消费者改为只读该层后 0 差异 |
| S2 双写影子 | 现有服务写 `org`/`org_unit` 同事务写影子表；回放历史数据 | 影子表 parity 100%；无新增慢查询 |
| S3 切读 | 按模块灰度切读影子表；保留旧表回滚开关 | 权限快照 0 差异；核心回归全绿 |
| S4 收口 | 旧表降为兼容视图或归档；清理双写 | 至少一个稳定版本后评审删除 |

触发条件（满足任一才考虑重新评估）：

- `org` 与 `org_unit` 需共享超过 3 个新增核心字段或超过 2 个新业务模块同时写入；
- 现有分型/映射维护成本连续两个版本超过合表迁移成本估算；
- 企业级主数据（MDM）项目明确要求统一组织主键。

## 6. 非目标与引用

- 本报告不修改任何表结构、服务、权限或生成物；
- 依据：`docs/specs/spec-org-domain-unification-2026-12-18.md` §2.7、§3 OD-P4-5、§6.2；
- 相关实现：`meta/core/org_domain.py`、`meta/services/org_hierarchy_service.py`、`meta/services/org_adjustment_service.py`、`meta/core/org_security_mapping.py`。
