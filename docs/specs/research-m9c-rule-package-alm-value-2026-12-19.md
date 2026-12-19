# 研究：M9c Rule Package / ALM 的价值与必要性（2026-12-19）

> 状态：研究结论（对应 [ADR-0002](../adr/ADR-0002-rule-package-alm-boundary.md)）
> 范围：评估 Rule Package / ALM 在当前产品阶段是否值得建设、什么条件下值得建设、最小替代方案是什么；并评估相邻对象（枚举、主数据、单据类型/行类型）是否也需要类似包
> 方法：spec 条款核对 + 代码库事实盘点 + 平台路线图/行业对标交叉验证
> 结论摘要：**长期有价值，当前必要性低；建议保持 Deferred（仅保留 M9c-0 边界与 fail-closed 契约），不排期 M9c-1/M9c-2，待明确触发条件出现后再启动。**

---

## 1. 研究问题

1. Rule Package / ALM 解决什么问题？这些问题当前是否真实存在？
2. 现有 bundle v1/v2、逐对象发布/回滚、Config 轨（`.bip`）能否覆盖当前需求？
3. 建设成本与风险多大？与其它待办（M9b 自定义字段存储、租户加固、平台应用包）相比优先级如何？
4. 什么条件下应启动 M9c？启动时先做哪些切片？

---

## 2. 现状事实盘点（代码与文档证据）

### 2.1 已有的规则分发/变更能力

| 能力 | 当前状态 | 证据 |
|---|---|---|
| 规则模型 bundle 导出/校验/导入 | 已有 v1；v2 契约与字段白名单已实现，`variants`/`required_custom_fields`/`package` 段结构可校验；但 `import_bundle` 对非空 `package`/`required_custom_fields` **fail-closed 拒绝** | [rule_model_bundle.py](file:///d:/filework/excel-to-diagram/meta/core/rule_model_bundle.py) |
| 规则配置发布/回滚 | 逐对象 draft→publish→rollback（含审计、缓存失效、subsede 旧 active 行） | [rule_config_publish_service.py](file:///d:/filework/excel-to-diagram/meta/services/rule_config_publish_service.py) |
| 控制参数/决策表/命名决策/决策变体 | 已具备发布目标契约 `RULE_TARGETS`（5+ 目标）与作用域/变体机制 | [rule_targets.py](file:///d:/filework/excel-to-diagram/meta/core/rule_targets.py)、M9a/M9d |
| Rule Package owner 骨架 | 分层、状态、组件目标、manifest 字段、版本约束解析、错误码已声明；**无 schema/迁移/service/API/UI** | [rule_package.py](file:///d:/filework/excel-to-diagram/meta/core/rule_package.py) |
| bundle CLI | 仅 `export`（默认 v1）/`validate`/`import`，无包命令、无包参数 | [rule_model_bundle.py（CLI）](file:///d:/filework/excel-to-diagram/meta/tools/rule_model_bundle.py) |
| 包/租户分发入口 | **无**（未发现包 API/UI；Rule Center 无“定制包”入口） | `meta/api/rule_center_api.py` 仅视图配置 |

### 2.2 平台侧应用包（Config 轨）现状

| 能力 | 现状 | 证据 |
|---|---|---|
| `.bip` 应用包安装/卸载 | 已有最小实现：`app_installer.install_app` 解包/备份/`installed_apps` 登记 | [app_installer.py](file:///d:/filework/excel-to-diagram/meta/core/app_installer.py) |
| 部署台账 `app_deployments` | 已有（v292），面向应用文件部署；含 `release_id/scope/app_id/version/package_sha256/env/status/previous_version/rollback_ref/plan_hash` | v292 迁移、[config_adapter.py](file:///d:/filework/excel-to-diagram/meta/core/migration/config_adapter.py) |
| 工件存储/审计 | `ArtifactStore` + `audit_logs` 已存在 | [artifacts.py](file:///d:/filework/excel-to-diagram/meta/core/migration/artifacts.py) |
| 样例应用 | `apps/` 下只有 `hello_world` 一个演示应用，无第三方/伙伴应用生态 | `apps/hello_world` |
| 平台路线图 | 应用包打包/安装/升级/卸载仍列 P1-1 计划；`tenant` 层在应用库路线图中明确“不实现”；包签名（G10）列 P3；依赖版本区间校验（G6）列 P1 未补 | [MULTI_PRODUCT_PLATFORM_ROADMAP.md](../platform/MULTI_PRODUCT_PLATFORM_ROADMAP.md)、[INDUSTRY_BENCHMARK_APP_PLATFORM.md](../platform/INDUSTRY_BENCHMARK_APP_PLATFORM.md) |

### 2.3 多租户/租户隔离现状

- 数据面已有 `tenant_id` 列与 `tenant_scoped_*` 守卫，租户加固 spec 已完成一批服务隔离修复并维护基线（[spec-tenant-hardening-2026-12-15](../specs/spec-tenant-hardening-2026-12-15/spec.md)）；
- 但**没有**包级分发/订阅/版本化/伙伴命名空间体系；规则跨租户交付目前只能通过 bundle 手工导出导入（CLI）或数据库迁移/种子；
- 平台路线图对 SaaS 多租户仍处于规划/预留下游阶段，当前交付以应用实例/单租户部署形态为主。

### 2.4 业务/故障证据（是否存在真实痛点）

- 未发现“规则包安装/回滚/所有权冲突”相关线上需求单、事故记录或服务实现；
- 现有跨环境规则迁移主要依赖 bundle 导出/导入与迁移脚本，尚未形成多包并存、多版本并存的场景；
- M9c 的主要缺口（组件所有权、依赖版本、原子激活、包级回滚、严格模式）只在“多包/多伙伴/多租户模板分发”时才会真正暴露。

---

## 3. 价值分析

### 3.1 Rule Package 真正提供的增量价值

| 价值点 | 说明 | 替代方案能否覆盖 |
|---|---|---|
| **包级原子发布/回滚** | 一组规则对象（决策表/命名决策/变体）一次激活或回滚，失败无部分 active | 现有逐对象 publish/rollback 可覆盖单对象，但跨对象一致性需人工编排，无原子包 |
| **组件所有权与冲突防护** | 包拥有 target/key，阻止不同包/直接发布互相覆盖 | 现有逐对象唯一性只查同目标 active，不区分“谁拥有”，多包会互相覆盖 |
| **依赖与版本治理** | `requires` 版本区间、未知/停用/环检测 | 现有 bundle 无包依赖图 |
| **命名空间隔离（伙伴）** | partner key 强制 `<publisher>_<package_id>_` 前缀 | 现有 key 规则无包级前缀约束 |
| **严格模式（只读保护）** | 包拥有的 key 禁止直接 save/publish/rollback | 现有无“来源包”概念，无法区分直接编辑与包更新 |
| **生命周期与审计** | staged/installed/disabled/rolled_back、装卸审计、health 模式 | 现有审计是对象级 publish 审计，无包级事件 |

### 3.2 它不解决什么（避免价值外推）

- 不解决规则求值、条件 AST、命中策略、决策表执行（M1–M6 已覆盖）；
- 不解决租户运行期隔离/RLS（租户加固与 PG RLS 另立 spec）；
- 不解决自定义字段存储（M9b，目前非空 `required_custom_fields` 仍 fail-closed）；
- 不解决包签名/供应商身份/市场审核（平台路线图 G10，P3）；
- 不解决规则语义冲突/重叠检测（已有 `rule_overlap_check` + 发布门禁）。

### 3.3 成本与风险

| 成本/风险 | 程度 | 说明 |
|---|---|---|
| 3 张新表 + schema/PG 生成 + v619 迁移 + 门禁 | 中 | 需走完整 YAML→generated_schema→migration→PG 等价链路 |
| 发布服务事务重构 | **高** | 需从 `rule_config_publish_service` 抽共享 `publish_in_tx`；发布是核心写路径，回归面大 |
| 回滚元数据/升级旧版本状态设计 | 中高 | spec 尚未定稿（见 ADR Q1/Q2/Q3），返工风险高 |
| 严格模式兼容性 | 中 | 需默认为 0，开启后影响所有直接编辑路径与测试夹具 |
| 包 UI/API + 运维支持 | 中 | 最小可用至少 CLI + 服务；UI 增加面更大 |
| 维护两套包体系的心智负担 | 中 | 平台已有 `.bip`/Config 轨，必须通过 ADR 与契约测试防止混淆 |

### 3.4 行业对照（为什么“概念正确但阶段未到”）

- 头部规则平台确实普遍有包/传输层：BRF+ Package、ODM/SAP 传输、Salesforce Managed Package（namespace/ancestor/push upgrade）、ServiceNow scoped app + Store（[研究](../specs/research-rule-model-head-products-2026-12-18.md)、[应用平台对标](../platform/INDUSTRY_BENCHMARK_APP_PLATFORM.md)）；
- 但这些产品的包层价值来自 **多租户分发、伙伴生态、版本升级承诺**；对“单一组织内部配置/迁移”，行业通常用 export/import + 变更单/审计即可，不会先建完整包 ALM；
- 我方应用平台路线图本身仍把应用包升级/依赖/签名列为未完成项，说明生态分发前提尚未成熟；规则包若先行，缺乏订阅方/伙伴场景承接。

---

## 4. 必要性判断

### 4.1 场景价值矩阵

| 场景 | 价值 | 当前紧迫度 | 现有替代 | 判断 |
|---|---|---|---|---|
| 单组织内部规则备份/环境迁移 | 低 | 低 | bundle 导出/导入 + 迁移脚本 | 不需要 Rule Package |
| 单组织多环境发布/回滚 | 中 | 中 | 逐对象 publish/rollback + 审计 | 可接受；仅缺少跨对象原子性 |
| 总部向多个内部分支/子公司复制规则模板 | 中 | 低-中 | 手工导入/租户模板迁移/变体 | 可先用 bundle + 脚本，包化收益有限 |
| 多租户 SaaS 行业模板分发 | 高 | 未到来 | 无 | 价值高，但取决于 SaaS 租户运营成熟度 |
| 伙伴/ISV 规则包生态 | 高 | 低 | 无 | 需配套应用包、签名、市场，当前不成立 |
| 合规要求整包可追溯/一键回滚 | 中高 | 低-中 | 对象级审计 + 备份 | 若出现强合规要求再评估 |

### 4.2 结论

1. **当前必要性：低**。没有外部租户/伙伴分发、没有多包并存场景，bundle + 逐对象发布/回滚已能覆盖内部使用；提前实现 M9c-1/M9c-2 属于“为未验证场景预建重型生命周期”，且会动到核心 publish 事务路径。
2. **长期价值：中高（有条件）**。一旦进入多租户模板分发/伙伴生态/合规包级回滚，所有权、依赖、原子激活与严格模式都是绕不开的能力。
3. **最合适状态**：保持 **M9c-0 文档与契约骨架 + fail-closed**，M9c-1/M9c-2 不排期；M9b（自定义字段存储）完成后重新评估，因为它是包内容完整性的前置。

### 4.3 触发条件（满足任一即重评）

- 出现 ≥2 个外部租户/伙伴需要分发同一套规则资产；
- 启动行业模板/伙伴包对外交付或收费；
- 出现至少 1 次真实的所有权冲突/覆盖事故或人工复制事故；
- 合规要求整包原子发布/回滚 + 包级审计报表；
- bundle 导出/导入从 CLI 升级为对外 API/交付物，需要依赖/命名空间治理。

触发后的最小路径：先补 M9c-0 owner 缺口 → M9c-1（三表/迁移/CLI stage）→ 确有订阅方后再上 M9c-2（activate/rollback/严格模式）。

---

## 5. 建议决策（给产品/技术负责人）

| 选项 | 内容 | 建议 |
|---|---|---|
| A. 维持 Deferred | 仅保留 ADR-0002 + owner 骨架 + fail-closed；不新增表/服务 | **推荐（当前阶段）** |
| B. Deferred + 补 ADR 定稿 | 在 A 基础上补齐 ADR Q1–Q7 决策与 owner 缺失纯函数/契约测试，不改运行时行为 | 可选（低成本降低未来启动摩擦） |
| C. 排期 M9c-1/M9c-2 | 立即建表与包服务 | 不推荐；需先满足触发条件并完成 M9b |

**最终建议**：采用 **A（默认）/ B（如希望先锁定语义）**；不将 M9c 排入近期迭代，待触发条件与 M9b 落地后再启动。现有投入应优先投向：M9b 自定义字段存储、租户隔离/RLS 加固、以及真实规则配置使用反馈。

---

## 6. 相邻对象包化评估（枚举 / 主数据 / 单据类型与行类型）

结论：**不把 `rule_package` 泛化为全对象包**。按对象性质分层，只有规则/配置对象进入 Rule Package 域。

### 6.1 枚举（enum）

| 对象 | 事实依据 | 是否需要类似包 | 建议载体 |
|---|---|---|---|
| 系统枚举（`category=system` / `mutability=locked` / `is_system`） | [enum_type.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/enum_type.yaml)：`enum_type.import_export.import_enabled=false`，由系统预定义/初始化脚本创建；UI 动作受 `category/mutability/is_system` 保护 | **不需要**，且禁止包覆盖 | 平台版本/迁移；若随应用交付则归应用 `.bip`/schema 层 |
| 业务自定义枚举类型/值 | [enum_value.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/enum_value.yaml)：支持导入导出、`conflict_strategy=upsert`、`conflict_key=enum_type_id,code` | **有条件需要“参考数据种子”**，不是 ALM 包 | 轻量枚举种子（仅自定义类型、按 `(enum_type_id, code)` upsert、dry-run/冲突策略/审计）；属于统一“行业模板”中的 reference data 层 |

要点：

- 包只能**校验**其引用的系统枚举是否存在/版本兼容，不能写入、改名、停用或回滚系统枚举；
- 删除/改类型枚举值会破坏字段、控制参数、规则引用，需要引用完整性校验；不能套用规则的整包回滚。

### 6.2 单据类型 / 行类型（type_definition 载体）

**载体是同一张表 `type_definitions`**，不是两套对象：

| 项 | 现状 | 证据 |
|---|---|---|
| 统一载体 | `type_definitions`，用 `level=header/line` 区分单据类型/行类型，`scope_bo` 区分消费域；业务键 `(scope_bo, level, code)`；写面只有 `type_definition` 管理对象 | [type_definition.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/type_definition.yaml) |
| 视图 | `document_type` / `line_type` 是 `type_definitions` 的只读切片视图 | [document_type.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/document_type.yaml)、[line_type.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/line_type.yaml) |
| 租户属性 | `type_definitions` **无 `tenant_id`，全租户共享**（视图显式 `tenancy: shared`） | 同上：`tenancy_reason: 平台级类型字典（全局配置），无租户维度` |
| 行为参数 | `pricing_relevant` 等行为参数不进该表，走 `control_parameter_def/value`；表内只保留类型身份及少量交付开关 | [type_definition.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/type_definition.yaml) 设计边界 |
| 关联配置 | `line_type_assignments`（单据类型 × 物料组 → 行类型）有 `tenant_id`，且已在 `RULE_TARGETS`（`line_type_assignment`）中 | [rule_targets.py](file:///d:/filework/excel-to-diagram/meta/core/rule_targets.py)、generated schema |

**是否需要包？分两层：**

1. **`type_definitions` 本身（单据类型/行类型字典）**：**不应仅靠 Rule Package 解决**。当前实现无 `tenant_id`、全租户共享（存量历史分类，硬编码在 `PLATFORM_TABLES`）；但按 [§6.8](#68-type_definitions-租户级合理性复核2026-12-19-后续确认) 的复核，**业务上更合理的目标形态是租户级配置**：
   - 现状无 `tenant_id`，任何共享修改/回滚会全局影响所有租户；被业务单据、`line_type_assignments`、`control_parameter_values`、`default_type_id`、编号序列等多处引用；
   - 若做租户级：属于**数据模型/租户隔离改造 + 租户初始化/配置种子包**，不是 Rule Package；交付路径见 §6.8；
   - 若暂保持共享字典：则必须明确它只作为平台标准模板，不允许租户把它当私有配置，且不能声称租户可自定义单据/行类型。
2. **依赖它的配置对象 `line_type_assignment`**：是规则/配置域，**需要包含**在未来 Rule/Config Package 中（当前已在 `RULE_TARGETS` 与 bundle 目标范围内）；但必须声明依赖：
   - 依赖平台字典 `type_definitions`（document_type/line_type 存在且同 `scope_bo`/`level`）；
   - 依赖主数据 `item_groups`（物料组存在或为空通配）；
   - 激活顺序：平台字典/主数据种子 → 编号序列等前置配置 → `line_type_assignment`/`control_parameter_value` → 决策表/变体。
   - `type_definition` 的 `number_sequence_id` 指向 `number_sequences`（有 `tenant_id` 的编号配置，当前不在 `RULE_TARGETS`）；若包内需要默认编号序列，应将其作为未来配置包目标或显式前置依赖，不能静默假设已存在。

### 6.3 主数据业务对象（商品、往来方、仓库、单位、币种、付款条件等）

| 维度 | 判断 |
|---|---|
| 是否需要 ALM 包 | **不需要**；主数据是持续变化、多源维护的业务事实数据，包级安装/停用/回滚会覆盖客户已有数据并破坏历史单据引用 |
| 已有/规划能力 | 通用导入导出（业务键查重/冲突策略）；[主数据治理 spec](file:///d:/filework/excel-to-diagram/docs/specs/spec-tenant-model-2026-11-17/spec-master-data-governance-2026-11-22.md) 已定义查重预览、`item_xref`、`change_events` + `delivery_watermark` 增量分发方向 |
| 需要的“包”形态 | 仅**初始化种子/行业模板**：新租户开户或行业模板一次性导入，按业务键幂等 upsert、dry-run 预览、冲突决策（跳过/更新/合并）、审计；不回滚业务数据 |
| 持续分发 | 走 MDM 增量同步/水位/对账，不走整包安装 |

### 6.4 分层矩阵（统一“行业模板/解决方案模板”时的组合方式）

```
Solution / Industry Template（顶层清单，可组合）
  ├─ 1. 应用/元数据层：.bip（BO/菜单/视图/系统枚举/type_definitions 等平台字典） → app_installer / Config 轨 / 平台迁移
  ├─ 2. 参考数据种子层：自定义 enum_types/values、单位、币种、付款条件等        → seed 导入模板（upsert + dry-run）
  ├─ 3. 主数据种子层（可选）：商品、往来方、仓库等（按业务键/依赖顺序）          → 主数据导入模板 + MDM 同步
  └─ 4. 规则/配置层：control_parameter、line_type_assignment、决策表、命名决策、变体 → Rule Bundle / Rule Package
```

各层失败策略独立：元数据/应用层可回滚安装；种子层幂等重跑；规则/配置层才使用 package 的原子激活/回滚。规则包引用枚举/主数据/类型字典时只做**依赖校验**，不拥有、不覆盖、不回滚它们。

### 6.5 相邻对象价值/必要性结论

| 对象 | 价值 | 当前必要性 | 结论 |
|---|---|---|---|
| 系统枚举 | 低（本就不该由包改） | 低 | 不进包；平台/应用版本交付 |
| 业务枚举种子 | 中（多租户模板时有价值） | 低 | 需要时做轻量种子，不建 `enum_package*` 表 |
| `type_definitions`（单据/行类型字典） | 中（行业模板可能新增类型） | 低 | 不进租户包；平台/应用字典层或独立部署模板交付 |
| `line_type_assignment` | 高（规则配置核心目标之一） | 跟随 Rule Package | **包含**在规则/配置包目标中，声明对类型字典/物料组的依赖 |
| 主数据业务对象 | 中（模板开户） | 低-中 | 不做 ALM 包；走主数据种子 + MDM 分发/导入 |

### 6.6 头部产品对照：包/配置传输到底包含什么

> 访问日期 2026-12-19；仅采用官方文档或可核实产品资料，未核实项单列标注。

| 产品 / 机制 | 枚举 / 选择列表 | 单据类型 / 行类型等业务类型 | 主数据 / 业务数据 | 启示 |
|---|---|---|---|---|
| Salesforce（Metadata API / Managed Package / Change Set） | 自定义字段的 picklist、global value set、record type 属 Metadata，可随包/变更集部署；Custom Metadata Type 记录作为**元数据记录**可随包 | RecordType 等业务类型属元数据，随包 | Account/Product 等业务对象**记录数据不随包**，用 Data Loader/ETL；Custom Settings 记录属数据、默认不随包 | 枚举/类型走“元数据/应用包”；仅技术参考数据可用 Custom Metadata Type 随包 |
| Microsoft Dataverse / Power Platform（Solution + CMT） | 表、列、**选择（choice / global option set）**、关系、表单、视图属 solution components | 表/类型定义属 solution 组件（schema/元数据） | 数据记录不在 solution；配置/参考数据用 Configuration Migration Tool（`pac data`），主数据/大数据用 ETL | 枚举/类型随 solution；数据分离，参考数据另有迁移工具 |
| ServiceNow（Update Set / Scoped App） | 字段、表单、UI policy、business rule、ACL、catalog item 定义与**variable choices** 等配置记录会被捕获 | 表 schema/字段/选择配置属应用元数据 | incident、user、group、task、CI 等数据不随 update set/scoped app | 配置与业务数据严格分离 |
| SAP S/4HANA（Customizing Transport / BRF+ / 编号范围） | 域/固定值/检查表等属 Customizing | **单据类型、项目类别、定价过程、编号范围**属 Customizing，可纳入 transport request；编号范围按 client 维护但可加入传输 | 业务主数据（物料/客户/供应商等）走迁移工具/手工维护，不随 customizing transport | 类型字典/编号/配置属“配置传输层”，不是主数据，也不是租户规则包 |
| Odoo（Module `data` / `noupdate`） | 字段 `selection` 枚举在模型代码中 | 业务类型通常为模型/字段配置（代码或模块 data） | 模块 `data` 可带 master data/种子；`noupdate=1` 仅安装时加载一次以保护客户后续修改；客户/订单等业务数据不随模块 | “种子一次 + 保留客户修改”的轻量参考数据模式 |
| NetSuite（SuiteBundler） | Custom Lists 属可打包对象；列表数据可配置是否替换目标账户已有数据 | Custom Record Types/Custom Fields 等自定义对象随 bundle | 标准业务主数据不随 bundle；Custom Records 可选 `Include Data` 把已建记录一并打包 | 头部产品也允许**有限的配置/自定义数据随包**，但有显式数据替换/包含选项 |
| Pega（Product Rule / RAP） | 应用规则/数据结构（data types）属应用组件 | 规则、data type、配置对象可列入 Product Rule | 标准 rulesets/data 通常不打包（平台内置）；业务主数据不在应用包内 | 包承载应用规则/结构，不承载业务主数据 |

**跨产品共性（4 条）**

1. **元数据/配置随包**：枚举、record type/选择列表、业务类型、表单、规则、权限通常进入应用包/解决方案/配置传输（Salesforce Metadata、Dataverse Solution、ServiceNow Update Set、SAP Customizing/BRF+、Odoo module、NetSuite Bundle）。
2. **主数据/交易数据分离**：所有头部产品均不把业务主数据（客户、物料、单据记录等）放进 ALM/配置包；分别用 Data Loader/ETL、CMT/`pac data`、迁移工具、EIB、MDM。
3. **参考数据存在“受控随包”先例，但不是通用规则包**：Salesforce Custom Metadata Types（技术参考数据）；Odoo `noupdate` 种子；NetSuite Custom Lists/Custom Records 可选带数据并显式选择替换策略。它们都强调“一次性/不覆盖客户修改/显式替换”。
4. **类型字典的层级因部署模型而异**：SAP 把单据类型/项目类别作为 client 级 Customizing 传输；我们 `type_definitions` 无 `tenant_id`、全租户共享，对应“平台/应用字典层”，更不能作为租户规则包目标。

**对我方结论的校准**

- 原结论（§6.1–6.5）与头部一致：**不把 `rule_package` 泛化为全对象包**。
- 补充校准：头部并非完全拒绝“配置类数据随包”，而是严格区分 **元数据/配置**、**技术参考数据（受控种子）**、**业务主数据** 三层。我们的分层（应用/元数据层 → 参考数据种子层 → 主数据种子层 → 规则/配置包层）与该共性一致；`type_definitions` 和 `line_type_assignment` 的归属划分也与 SAP（类型字典属 Customizing；determination/配置属规则配置层）一致。

### 6.7 Document type copy control 的层级确认

**问题**：单据类型复制控制（doc type copy control）是不是租户级配置？应归哪一层？

**结论**：在头部产品（尤其 SAP）里，copy control 与单据类型、行类型/项目类别同属 **client-dependent Customizing（客户端级配置）**，是**租户/客户端级配置**，可随 Customizing transport 交付；它不是业务主数据，也不是平台共享字典。但我们当前仓库尚未落地独立的 copy control 对象，需要把“类型字典层级”和“copy control 层级”分开确认。

| 产品 | 对应机制 | 层级与交付方式 | 是否含租户/环境差异 |
|---|---|---|---|
| SAP S/4HANA | Copy control（VTAA / VTLA / VTFL / VTFA / VTFF 等，SPRO/IMG 配置；表 TVCPF 等键含 `MANDT`；字段/复制前提/例程经 VOFM 传输） | **client-dependent Customizing**；通过 Customizing transport request 跨环境传输；单据类型/项目类别也在 Customizing 中；主数据不随 transport | 是，按 client 区分；每个 client 可维护/传输不同配置 |
| ServiceNow | Transform map / field map（`sys_transform_map` 等）用于源表→目标表转换 | 属应用元数据/配置记录，随 scoped app/update set 迁移；业务记录数据不随包 | 实例/应用范围级 |
| Salesforce / CPQ | CPQ 的 price rules、product rules、product options、discount schedules 等 | CPQ 配置对象以**数据记录**保存在自定义对象中；Change Set 只搬元数据，这些配置需按依赖顺序用数据加载/迁移工具搬 | 是，org/租户级配置数据，非 Metadata 包 |
| Microsoft Dataverse | 业务规则/工作流/表与选择集属 solution；配置/参考数据用 CMT | solution 组件为元数据；配置记录/主数据通过 CMT/ETL 迁移 | 是，环境/租户级配置数据 |
| NetSuite | SuiteBundler 打包 custom objects（脚本、custom record、custom list 等）；custom list/record 数据可选 Include Data | 自定义对象属 bundle 元数据；数据是否随包由显式选项决定 | 是，目标账户级合并/替换 |
| Odoo / Pega | 转换/映射逻辑在模块代码或 ruleset/rule；参数配置随租户数据保存 | 代码/规则元数据随模块或应用包；业务/租户配置数据另行导入或维护 | 是，租户数据层 |

**对我方现状的精确映射**：

| 我方对象 | 是否有 `tenant_id` | 当前归属 | 说明 |
|---|---|---|---|
| `type_definitions`（document_type/line_type 统一字典） | **无**（全租户共享） | 平台/应用基础字典层 | 与 SAP client-dependent customizing 不同；我们当前是全局共享。不能因为 copy control 是租户级就反推类型字典是租户级 |
| `line_type_assignments` | 有 | 租户级规则/配置，已在 `RULE_TARGETS.line_type_assignment` | 订单类型 × 物料组 → 行类型 |
| `control_parameter_values`（如 `billing_pricing_mode`，可按 tenant/org/document_type 匹配） | 有 | 租户级规则/配置，已在 `RULE_TARGETS.control_parameter_value` | 当前系统中的“复制策略”是控制参数（对标 SAP 复制控制 A/B/C/D/G），非独立 copy control 表 |
| `doc type copy control` 独立对象 | **当前仓库未发现独立 schema/表**（`meta/schemas` 无 copy_control；`sales_quotation_conversions` 是转化业务记录） | 未来若建设：**租户级规则/配置** | 应设计为租户级（`tenant_id`）并纳入 Rule/Config Package 目标；依赖平台类型字典、主数据（物料组等）、编号/定价参数 |
| VOFM 式字段传递/复制前提例程（若引入脚本扩展） | — | 代码/插件扩展层 | 不走 Rule Package，按模块/插件版本发布与审计 |

**校准后的分界**：

1. **`doc type copy control` 本身：租户级配置**（若落地），应归规则/配置域，纳入未来 `rule_package` 的组件目标（与 `line_type_assignment`、`control_parameter_value` 同级），并声明依赖 `type_definitions`、主数据、编号/定价参数；不能归平台字典或主数据。
2. **`type_definitions` 字典：我们当前是平台共享、无租户维度**，不属于租户级对象。若业务要求“每个租户自己定义单据类型/行类型”，需做的是**给类型字典补租户维度/覆盖层**（数据模型改造），而不是把它塞进 Rule Package；在共享模型下，租户级差异通过 copy control、control_parameter 等配置实现。
3. 头部做法验证：SAP 把类型字典和 copy control 都放在 client-dependent Customizing（并通过 transport 交付），因此“二者都属配置传输层”是对的；但“client-dependent”是 SAP 的客户端隔离模型，我方 `type_definitions` 目前是跨租户共享模型，二者不能混同。

### 6.8 type_definitions 租户级合理性复核（2026-12-19 后续确认）

**结论**：从业务语义和头部实践看，`type_definitions` 应当按**租户级配置**设计，当前“无 `tenant_id`、全租户共享”是存量分类的结果，不是合理终态。需要按数据模型改造处理，而不是塞进 `rule_package`。

**合理性依据**：

1. **有租户管理写面**：`type_definition` 管理页/API 可新增、调整、停用单据类型/行类型（含 `document_category`、`default_type_id`、`number_sequence_id`、交付开关、`milestone_flow` 等），不是 `regions`/`incoterms` 这类外部标准只读字典。
2. **与租户级编号序列存在结构性矛盾**：`type_definitions.number_sequence_id` 指向 `number_sequences`，而 `number_sequences` 有 `tenant_id`；共享类型行引用某租户的编号序列无法做到跨租户正确。
3. **下游配置/单据都已按租户**：`line_type_assignments`、`control_parameter_values`、单据表均有 `tenant_id`；共享类型使 A 租户改类型/删类型影响 B，无法支持租户自定义类型、租户级 copy control 与定价/交付差异。
4. **头部一致**：SAP 单据类型、项目类别、copy control 都是 client-dependent Customizing（`MANDT` + customizing transport）；Salesforce RecordType 是 Org 级元数据；ServiceNow choice/transform 是实例级元数据；Odoo 配置按租户/公司隔离。我们的租户模型原则也是“新表默认租户，`tenancy: shared` 必须显式理由”，`type_definitions` 目前只是硬编码在 `PLATFORM_TABLES`，理由不足。
5. **现状约束（改造必须同步）**：`type_definitions` 在 `meta/core/tenancy.py` 的 `PLATFORM_TABLES`；`document_type`/`line_type` 是 `tenancy: shared` 只读视图；唯一键 `(scope_bo, level, code)` 不含 tenant；`type_definition_guard_service`、行类型 resolver/缓存、种子/迁移/测试均按全局假设编写；删除策略 `restrict` 被订单/行类型/控制参数引用。

**后续交付路径（不是走 `rule_package`）**：

1. **Schema 迁移（代码版本内）**：新增 `meta/migrations/vNNN__type_definition_tenant_scope.py`：加 `tenant_id`（现有行回填 1，或按既定平台模板策略回填 0 并复制到 1）；唯一键改为 `(tenant_id, scope_bo, level, code)`；`document_type`/`line_type` 视图去掉 `tenancy: shared` 并改为租户感知（视图需带 tenant 过滤，不能保留共享视图导致跨租户泄漏）；同步修正 `tenancy.py` 分类、守卫、resolver 缓存、接口权限与测试。
2. **基线种子/租户开通**：平台维护一份标准类型模板（`tenant_id=0` 平台模板，或独立模板 YAML/JSON）；新租户开通时复制生成租户自有行（按 `(scope_bo, level, code)` 幂等 upsert，`default_type_id` 同租户重映射，`number_sequence_id` 绑定租户编号序列）；现有租户迁移回填。
3. **行业/方案模板交付**：走**配置/元数据种子包**（版本化 manifest、dry-run、幂等 upsert、保留租户修改、显式冲突策略；依赖顺序：类型字典 → 编号/主数据 → `line_type_assignment`/`control_parameter_value`/`doc_flow_rule` → 决策表/变体）。**不进入 `rule_package` 账本**；若未来建统一“配置包”，应作为配置/元数据组件单列，与 Rule Package 分账本、分失败策略。
4. 若暂不做租户级：则保留“平台标准类型”定位，必须限制租户新增/修改语义，且租户级差异只能通过 `line_type_assignment`、`control_parameter_values`（如 `billing_pricing_mode`）、`doc_flow_rule` 等配置表达；这是一个明确取舍，不能兼得。

### 6.9 DOC_FLOW 转单规则与“下游拉上游生成”现状

**结论**：存在一条通用“转单规则”链路，但当前并非所有下游拉上游都由 `doc_flow_rule` 驱动；是**通用规则引擎 + 业务专属服务并存**。

| 项 | 现状 | 证据 |
|---|---|---|
| 规则表 | `doc_flow_rule`（平台库）：`rule_id`、`source_bo`、`target_bo`、数量字段、`pool`、`status(active/deprecated)`、`check_hook/map_hook/create_hook`、`field_map/copied_fields/split_key`、`target_line_bo/head_fk_field/display_fields` | [doc_flow_rule_store.py](file:///d:/filework/excel-to-diagram/meta/core/doc_flow_rule_store.py) |
| 事实边表 | `doc_flow_edges`（应用库，含 `tenant_id`、`quantity`、`quantity_sign`、`rule_id`、`status`、`pool`、`edge_kind`） | [doc_flow_schema.py](file:///d:/filework/excel-to-diagram/meta/core/doc_flow_schema.py) |
| 通用服务/UI | `/api/v2/doc-flow/rules` → `/sources`（上游未结量）→ `/derive`（生成/追加下游，`derive_batch`）→ `/edges`、`/trace`（头→行追溯）；前端 `DocFlowDerivePanel`/`DocFlowSourcePicker` | [doc_flow_service.py](file:///d:/filework/excel-to-diagram/meta/services/doc_flow_service.py)、[docFlowService.js](file:///d:/filework/excel-to-diagram/src/services/domain/X1/docFlowService.js) |
| 规则来源 | 迁移注册：v214 发运行→出库、v215 六条（请购行→PO 行、PO 计划→收货行、收货行→库存事务、SO 计划→发运行、需求分配→调拨行、调拨行→库存事务）、v222 退货、v231 调拨、v236/240/241/242/248 开票/贷项、v279/289 合同、v327 寻源、v363 领料等 | `meta/migrations/v*.py` |
| 并存的专属服务 | 采购申请→PO（`requisition_po_conversion`）、报价→订单（`sales_quotation_conversion_service`，字段白名单在代码里）、收货/发票/发货等大量 `create_from_*` action；这些多直接 `attach_edge` 或自行派生，字段映射不都由规则表描述 | 服务代码与 `meta/schemas/*_line.yaml` |
| 收敛方向 | CAP-10：长期可收为 `doc_flow_conversion`；第一阶段只抽“取号 + 写边 + 余量扣减”共用助手，字段映射声明式化列为第二期评估 | [plan-domain-capability-consolidation-2026-11-29.md](file:///d:/filework/excel-to-diagram/docs/specs/plan-domain-capability-consolidation-2026-11-29.md) §17 |

**关键缺口**：`doc_flow_rule` 当前在平台库、**无 `tenant_id`**（规则全局）；`doc_flow_edges` 有租户。若 copy control/转单规则需要租户级（SAP client-dependent 语义），`doc_flow_rule` 也需补租户维度或租户覆盖机制；否则租户不能自定义复制控制。其与 `type_definitions` 的租户级改造是同一批“租户级配置”议题，但都不应在没有明确产品需求前顺手扩大范围。

---

## 7. 关联文档

- [ADR-0002 Rule Package / ALM 边界](file:///d:/filework/excel-to-diagram/docs/adr/ADR-0002-rule-package-alm-boundary.md)
- [规则模型演进 Spec §15](file:///d:/filework/excel-to-diagram/docs/specs/spec-rule-model-evolution-2026-12-18.md)
- [规则模型头部产品研究](file:///d:/filework/excel-to-diagram/docs/specs/research-rule-model-head-products-2026-12-18.md)
- [平台应用包行业对标](file:///d:/filework/excel-to-diagram/docs/platform/INDUSTRY_BENCHMARK_APP_PLATFORM.md)
- [多产品平台路线图](file:///d:/filework/excel-to-diagram/docs/platform/MULTI_PRODUCT_PLATFORM_ROADMAP.md)
