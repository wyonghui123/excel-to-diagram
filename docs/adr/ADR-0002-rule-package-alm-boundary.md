# ADR-0002：Rule Package / ALM 边界与复用（M9c-0）

| 项 | 内容 |
|---|---|
| 状态 | Accepted（2026-12-19 放行 M9c-0 补完；**2026-12-20 确认触发 D6**：按 D6 瘦身基线由 `spec-saas-transport-agent-governance-2026-12-20.md` §15 D-01 推进，不建 `rule_package*` 三表/不做全局 `publish_in_tx` 重构；M9c-1/M9c-2 原完整切片仍不自动排期） |
| 日期 | 2026-12-19 |
| 决策范围 | Rule Package 的领域账本归属、与 Config 轨（`.bip` / `app_deployments` / `ConfigAdapter`）的边界、可复用基础设施、生命周期开放问题 |
| 不在范围 | 规则求值/AST、租户运行期隔离、自定义字段存储（M9b）、包签名/市场审核（平台路线图 G10/P3）、UI 页面实现；**枚举/主数据/平台类型字典的打包**（见 D5，另行分层） |
| 前序文档 | [规则模型演进 spec §15.3 / §15.8 / §15.12.5](../specs/spec-rule-model-evolution-2026-12-18.md)、[M9c 价值与必要性研究](../specs/research-m9c-rule-package-alm-value-2026-12-19.md) |

---

## 1. 背景与既有事实

### 1.1 已经落地的骨架（不得重复建设）

| 事实 | 位置 |
|---|---|
| Rule Package owner 常量/解析：`PACKAGE_LAYERS` / `PACKAGE_STATUSES` / `PACKAGE_COMPONENT_TARGETS` / `PACKAGE_MANIFEST_FIELDS` / `PACKAGE_ERROR_CODES` / 版本约束解析 | [rule_package.py](file:///d:/filework/excel-to-diagram/meta/core/rule_package.py) |
| bundle v2 已声明 `package` 段并做结构校验（字段白名单、`layer`、版本号、`requires.version_constraint`） | [rule_model_bundle.py](file:///d:/filework/excel-to-diagram/meta/core/rule_model_bundle.py) `BUNDLE_SPECS[2]` / `_validate_bundle_v2_sections` |
| `import_bundle` 对非空 `package` / `required_custom_fields` 仍 fail-closed（不支持安装，不允许静默丢字段） | [rule_model_bundle.py](file:///d:/filework/excel-to-diagram/meta/core/rule_model_bundle.py) `import_bundle` |
| 审计已校验 owner/ bundle v2 契约（`M9c` 字段、动态枚举、`RULE_TARGETS` 关系） | [rule_model_audit.py](file:///d:/filework/excel-to-diagram/meta/tools/rule_model_audit.py) `_audit_m9_owner_contracts` |
| 尚无 `rule_package*` schema、迁移、`rule_package_service`、包 API/UI；CLI 仅 v1 `export/validate/import` | [rule_model_bundle.py（CLI）](file:///d:/filework/excel-to-diagram/meta/tools/rule_model_bundle.py) |

### 1.2 既有 Config 轨（不可无视，也不可硬套）

| 资产 | 位置 | 实际能力 | 与 Rule Package 的差异 |
|---|---|---|---|
| `app_installer` | [app_installer.py](file:///d:/filework/excel-to-diagram/meta/core/app_installer.py) | 解包 `.bip` → `apps/<app_id>/`、备份、`installed_apps` 登记 | 安装对象是**应用代码/菜单/BO 资源**，不是规则数据行 |
| `app_deployments` | v292 迁移 | `release_id/scope/app_id/version/package_sha256/env/status/previous_version/rollback_ref/plan_hash` | 唯一事实表面向 `.bip` 文件部署；无 layer/publisher/组件所有权/依赖表 |
| `ConfigAdapter` | [config_adapter.py](file:///d:/filework/excel-to-diagram/meta/core/migration/config_adapter.py) | compare/apply/verify/rollback、plan_hash、文件备份回滚 | 回滚是**目录/文件替换**，不恢复规则表 active 行，也不知道组件 target_row_id |
| `ArtifactStore` | [artifacts.py](file:///d:/filework/excel-to-diagram/meta/core/migration/artifacts.py) | 租户隔离工件落盘、sha256、清理策略 | 可作为规则 bundle 原始 JSON 的不可变工件存储 |
| 统一审计 | `AuditLogger` / `audit_logs` | 写操作审计 | 包生命周期事件应复用，不另建日志文件 |

---

## 2. 决策

### D1：Rule Package 使用独立领域账本，禁止塞进 `app_deployments` / `.bip`

**决定**：若实施 M9c-1，新增 `rule_packages` / `rule_package_components` / `rule_package_dependencies` 三张表作为规则域的包生命周期与所有权唯一事实源。

**理由**：

1. 生命周期语义不同：规则包需要 `staged → installed → disabled/rolled_back`，组件行需要 `target_row_id`、`component_hash`、所有权与依赖版本区间；
2. 回滚机制不同：`app_deployments`/`ConfigAdapter` 回滚文件系统，规则包回滚需恢复/停用规则表 active 行且检测外部并发修改；
3. 唯一键不同：`app_deployments` 的 `(tenant_id, app_id, version, package_sha256, env)` 无法表达 `(publisher, package_id, version)` 与“同 target/key 仅一个 installed 包占有”；
4. 不把 `.bip` 应用安装与规则数据发布混成同一条状态机，避免为两套语义同时加兼容分支。

### D2：只复用基础设施，不复制机制

**决定**：Rule Package 复用如下既有能力，不新建平行实现：

| 能力 | 复用对象 | 约定 |
|---|---|---|
| 不可变 bundle 工件 | `ArtifactStore` | 以 `tenant_id + bundle_hash` 保存/读取 JSON 工件，供审计与回滚取证 |
| 哈希/序列化 | `rule_model_bundle` 既有 canonical 序列化/hash | 包 `bundle_hash` 必须与 bundle 文件哈希一致，不另写排序/序列化 |
| 审计 | `AuditLogger` / `audit_logs` | 事件 `PACKAGE_STAGE/INSTALL/ACTIVATE/ROLLBACK/DISABLE`，带 package_id/publisher/version/layer/bundle_hash/组件列表 |
| 发布执行 | 从 [rule_config_publish_service.py](file:///d:/filework/excel-to-diagram/meta/services/rule_config_publish_service.py) 抽共享 `publish_in_tx` hook | 包激活与单对象发布共用同一套 supersede/activate/校验逻辑；禁止在包服务复制 publish 逻辑 |
| Schema/PG/迁移门禁 | §15.11.4 既有门禁 | YAML → declaration_gate/schema_lint → `generated_schema*.sql` → 新迁移 → PG `migrate_pg` → `migration_equivalence --check` |
| 元数据契约 | `rule_package.py` + `rule_model_bundle.BUNDLE_SPECS` | 字段/枚举/错误码只能在 owner 声明；schema 中不写动态枚举 `enum_values`、不出现 `manifest_json` |

### D3：两轨严格不交叉，并用契约测试守卫

**决定**：

- `rule_package_service` 不 import / 不调用 `app_installer`、`ConfigAdapter`、不写 `app_deployments`；
- `app_installer` / `ConfigAdapter` 不读写 `rule_package*` / `rule_model_bundle`；
- 契约测试断言：
  1. 两轨均通过同一 `ArtifactStore` + `AuditLogger` 产出工件/审计（共享基础设施，不共享状态机）；
  2. `rule_package.py` 的 `PACKAGE_MANIFEST_FIELDS` / `PACKAGE_LAYERS` / `PACKAGE_STATUSES` / `PACKAGE_COMPONENT_TARGETS` 与 schema、bundle v2、`RULE_TARGETS` 闭合；
  3. M9c 字段/错误码无第二真源；`rule_model_audit --strict` 纳入该检查。

### D4：生命周期未决点定稿（2026-12-19，M9c-0 补完随放行确认）

以下点已在 M9c-0 定稿；M9c-1/M9c-2 编码不得临时偏离，变更须修订本节：

| # | 未决点 | 定稿决策 |
|---|---|---|
| Q1 | 同 `(publisher, package_id)` 新版本激活后，旧版本 `rule_packages.status` 如何流转？现状只有 `staged/installed/disabled/rolled_back` | 同包仅允许一个 `installed`；新版本激活将旧版本转 `disabled`（不新增状态枚举），旧组件释放所有权但保留历史，审计记录 `superseded_by` |
| Q2 | rollback 所需的“安装前 active 行”存在哪里？组件表只有当前 `target_row_id` | 激活时把每个组件被 supersede 的旧行 id 结构化写入 `PACKAGE_ACTIVATE` 审计（`before.rows`），rollback 从该审计恢复；审计保留期不足时再评估历史列/子表 |
| Q3 | `disable` 后是否允许重新启用？ | 首期不提供 `enable_package`；停用后通过新版本 install/activate 恢复；如产品要求再补状态转换与契约 |
| Q4 | 所有权判定范围 | 仅 `rule_packages.status='installed'` 的组件占有 target/key；`staged/disabled/rolled_back` 不占所有权，避免 key 永久锁死 |
| Q5 | `base` 包 publisher 白名单 | owner 常量 `BASE_PACKAGE_PUBLISHERS=('platform',)`；base 非白名单报 `RULE_PACKAGE_BASE_LOCKED`；partner 规则 key 强制 `<publisher>_<package_id>_` 前缀（`RULE_PACKAGE_NAMESPACE_INVALID`） |
| Q6 | 严格模式默认值 | 默认 `RULE_PACKAGE_STRICT=0` 兼容存量；开启时包归属 key 只读、非包来源发布报 `RULE_PACKAGE_REQUIRED`；健康检查暴露模式 |
| Q7 | API/UI 范围 | 首期只交付 CLI + 服务 + 最小 API；Rule Center“定制包”页签作为后续增量，避免 UI 先于语义定稿 |
| Q8 | `required_custom_fields` 非空包 | M9b 已落码字段定义/事实接入；M9c-1 阶段包内字段必须在租户 active 自定义字段定义中可解析，否则 fail-closed 拒绝 stage/activate，不得半激活；自定义字段值数据不进包 |

> **M9c-0 补完（2026-12-19）**：[rule_package.py](file:///d:/filework/excel-to-diagram/meta/core/rule_package.py) 已补齐 owner 纯函数：`build_package_code`/`validate_package_code`、`BASE_PACKAGE_PUBLISHERS`/`validate_base_publisher`、`package_namespace_prefix`/`validate_package_namespace`、`find_dependency_cycle`/`validate_dependency_graph`、`package_strict_mode_enabled`；契约测试 `test_rule_m9c0_package_owner.py`。M9c-1/M9c-2 仍按 D6 门禁，不在本次一起实施。

### D5：相邻对象不进 `rule_package`，按对象性质分层

**决定**：`rule_package` 只承载规则/配置对象（`RULE_TARGETS` 含 `control_parameter_value`、`line_type_assignment`、`contract_clause_rule`、`decision_table`、`decision_definition`、`decision_variant`），不扩展为全对象包：

| 对象 | 归属 | 处理方式 |
|---|---|---|
| 系统枚举 | 平台元数据/应用层 | 平台迁移/应用 `.bip` 交付；包不可覆盖 `category=system`/`mutability=locked`/`is_system` |
| 业务自定义枚举 | 参考数据种子层 | 需要时做轻量 seed（按 `(enum_type_id, code)` upsert，dry-run/审计），不建 `enum_package*` 或套用规则包 ALM |
| `type_definitions`（单据类型/行类型统一载体，`document_types`/`line_types` 为只读切片） | **现状**：平台共享字典；**建议目标**：租户级配置 | 现状无 `tenant_id`、硬编码在 `PLATFORM_TABLES`，但业务语义应租户级（有管理写面、引用租户编号序列、下游配置均租户级）；改造属数据模型/租户隔离变更，走代码迁移 + 租户初始化/配置种子包，**不进 `rule_package`**（详见研究 §6.8） |
| `line_type_assignment`（单据类型 × 物料组 → 行类型） | 规则/配置层 | **纳入** Rule/Config Package 目标；激活前声明并校验对 `type_definitions`、`item_groups`、编号序列等前置依赖 |
| `doc type copy control`（单据类型复制控制；当前无独立 schema，已有相近配置为 `billing_pricing_mode` 控制参数） | 租户级规则/配置层（未来对象） | 若建设应带 `tenant_id` 并**纳入** Rule/Config Package 目标；依赖 `type_definitions`/主数据/编号/定价参数；VOFM 式脚本例程归代码扩展层，不进包。SAP 中 copy control 与 document type 同属 client-dependent Customizing，但我方 `type_definitions` 现为无 `tenant_id` 共享字典，两者需区分（详见研究 §6.7/§6.8） |
| 下游拉上游生成（`doc_flow_rule` / `doc_flow_edges`） | 平台规则 + 租户事实/配置 | 通用规则表在平台库（当前无 `tenant_id`），边表有 `tenant_id`；通用 `/doc-flow/derive` 走规则，但许多业务 `create_from_*` 仍由专属服务硬编码映射；若转单规则要租户级，需同步补租户维度（详见研究 §6.9） |
| 主数据业务对象（商品/往来方/仓库/单位/币种/付款条件等） | 业务数据 + MDM | **不做 ALM 包**；走通用导入/查重与 MDM `change_events`/`delivery_watermark` 增量分发；仅开户/行业模板使用 seed 导入 |

统一“行业模板/解决方案模板”未来按层组合：**应用/元数据层（`.bip`/平台字典）→ 参考数据种子层（枚举等）→ 主数据种子层 → 规则/配置包层**；规则包只做依赖校验，不拥有/覆盖/回滚相邻层。头部产品（Salesforce/Dataverse/ServiceNow/SAP/Odoo/NetSuite/Pega）对照见研究 §6.6：主数据普遍不进包，枚举/类型属元数据或配置层，参考数据仅以受控种子/显式带数据方式交付。

### D6：需求触发门禁（未触发不排期 M9c-1/M9c-2）

**决定**：在满足以下任一触发条件前，M9c-1/M9c-2 保持不排期；仅维护 M9c-0 契约骨架与 fail-closed 行为：

1. 出现 **≥2 个外部租户/伙伴** 需要分发同一套规则资产（行业模板/伙伴包），手工复制已不可控；
2. 需要平台级行业模板授权、版本化交付、可回滚安装；
3. 出现真实的所有权冲突/覆盖事故，或审计要求“整包原子发布/回滚”；
4. bundle 导出/导入从 CLI 升级为对外 API/交付物，且需要依赖版本与命名空间治理。

**若仅内部备份/迁移需求**：优先增强 bundle v2 的导入校验/审计与文档，不引入 `rule_package*` 表。

**触发后默认实施基线（2026-12-20 头部产品对标瘦身复审）**：触发后不直接照搬 §3 的完整三表 + 全局重构切片，默认走轻量基线（详见 `spec-rule-model-evolution-2026-12-18.md §15.3` 头部“触发后实施基线”）：

1. 包容器复用通用 Customizing Package（`customizing_package` + `rule_model` component + `package_deployments`/`extension_package_installations` 账本），规则包不另建第二套 pack/账本；
2. 多规则集原子 activate/rollback 优先在 `RuleConfigPublishService` 新增事务编排入口，复用现有校验/发布步骤（strangler），不先做全局 `publish_in_tx` 重构；
3. `RULE_PACKAGE_STRICT` 等以现有 feature flag/control_parameter 表达，不新建独立运行开关/健康子系统；API/UI 复用规则中心包交付页签；
4. 仅当需要独立外部发布者/多租户模板分发身份（命名空间/所有权/独立生命周期/可回滚安装）时，才升级为薄三表（`rule_package*` header/component/dependency，不复制 CP manifest 字段），且仍避免全局发布重构与独立 UI；
5. where-used `packages` 分组优先从 CP 账本/组件结果派生，不等三张包表。

**D6 触发记录（2026-12-20）**：用户场景“多租户 SaaS 扩展包跨租户 transport + 外部伙伴/行业模板分发 + 对外 API/交付物 + AI Agent 参与发布运维”同时满足触发条件 1（≥2 外部租户/伙伴分发）、2（平台级行业模板授权/版本化交付/可回滚安装）、4（bundle 导出导入升级为对外 API/交付物且需依赖版本与命名空间治理）。经评审确认（决议编号 D-01）：

- 正式触发 D6，按本节“触发后默认实施基线（瘦身）”执行：复用 CP `rule_model` component + 既有账本；仅当外部发布者/多租户模板分发需要独立包身份时，才在现有 `extension_package_contract` 上扩展；
- 不新建 `rule_package*` 三表、不做全局 `publish_in_tx` 重构；
- 后续控制面数据表/服务/API 与分阶段任务（TG-1.1..1.6）唯一计划见 [spec-saas-transport-agent-governance-2026-12-20.md](../specs/spec-saas-transport-agent-governance-2026-12-20.md) §12/§17；边界定调见该 Spec §0.3 与 §15 D-01/D-02/D-03。

---

## 3. 触发后的实施切片（供排期引用）

> 2026-12-20 复审：默认按 D6 的“触发后默认实施基线（瘦身）”执行；下表为**历史完整切片**，仅在第 4 条触发条件（外部发布者/多租户模板分发需要独立包身份）成立时升级采用。

| 切片 | 范围 | 关键验收 |
|---|---|---|
| M9c-0 补完 | 补齐 owner 缺失函数（包 code 生成/校验、namespace 校验、base publisher 白名单、依赖环检测纯函数）+ ADR 定稿 | owner 无第二实现；契约测试通过；`rule_model_audit --strict` |
| M9c-1 | 三表 YAML + `generated_schema*.sql` + v619 迁移（含 `migrate_pg`）；bundle v2 包导出/导入 stage；CLI `export/validate/install --mode draft` | schema/迁移 roundtrip/PG 等价；同 hash 幂等；namespace/依赖/版本校验；stage 不写 active；v1 回归 |
| M9c-2 | `rule_package_service` activate/rollback/disable；publish 共享事务 hook；严格模式 token；审计/局部 API | 注入失败无部分 active；v1→v2 rollback 恢复；外部改 active 后 rollback 冲突；base disable 拒绝；严格模式阻断直接写 |

---

## 4. 影响

**正面**

- 明确规则包与 `.bip` 应用包边界，避免两套状态机和回滚语义互相污染；
- 复用既有基础设施与门禁，后续触发时实现面可控；
- 当前不新增表和运行时复杂度，不引入未验证的包 UI/API。

**负面/代价**

- 触发后需要重构 `rule_config_publish_service` 事务入口（发布是关键路径，回归面大）；
- 回滚元数据、旧版本状态、严格模式需要先决策再编码，存在评审前置成本；
- 自建严格模式与 bundle 校验会增加审计/测试维护面。

---

## 5. 关联文档

- [规则模型演进 Spec §15](../specs/spec-rule-model-evolution-2026-12-18.md)
- [ADR-0003 Customizing Transport 与 Document Conversion 边界](./ADR-0003-customizing-transport-and-doc-conversion-boundary.md)
- [M9c 价值与必要性研究](../specs/research-m9c-rule-package-alm-value-2026-12-19.md)
- [多产品平台路线图](../platform/MULTI_PRODUCT_PLATFORM_ROADMAP.md)
- [应用平台行业对标](../platform/INDUSTRY_BENCHMARK_APP_PLATFORM.md)
