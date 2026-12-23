# Spec：多分层配置交付与 AI Coding 迭代细化方案（2026-12-19）

> 状态：方案细化（基于 2026-12-19 多轮行业研究；实施按 Phase 门禁推进）
> 依据：ADR-0002、ADR-0003、`spec-rule-model-evolution-2026-12-18.md §15.15`、`research-m9c-rule-package-alm-value-2026-12-19.md §7`、`research-ai-coding-layered-delivery-2026-12-19.md`
> 目标：把“通用功能 / 扩展包 / 客户化 / 开发扩展模块 / 配置 / 主数据 / 交易数据”分层、轻量 Customizing Package、Document Conversion 归一、AI coding 迭代与迁移部署固化为可执行方案与任务表。
>
> **文档职责（SSOT 声明）**：
> - 本文是**分层方案、术语命名（EP/CP/DEM）、component 集合/契约、扩展包模型、升级预览、AI-L/CD 任务计划**的文档 SSOT（实现落码后以代码 owner 为准，见 §12）；
> - 环境事实/部署编排/审批门禁/回滚/告警/备份的唯一决策真源是 `docs/specs/spec-ops-topology-deploy-infra-2026-12-17/spec.md` + `tools/config/deploy_topology.yaml`，本文 §11 只做映射，不重新定义环境事实与运维阈值；
> - 规则模型域内术语/边界仍以 ADR-0002、ADR-0003 和 `spec-rule-model-evolution-2026-12-18.md §15.15` 为决策记录，本文是整合落地计划；研究文档只保存对标证据，不是决策真源；冲突时以实现代码 owner / ADR / 本文 §12 为准。

---

## 1. 目标与非目标

### 1.1 目标

1. 固化 L0-L5 分层与 Owner/变更方式/交付物边界；
2. 固化 **Customizing / Config Package** 轻量 export/import 模型（非 SAP CTS 重型 transport），并明确扩展包复合交付与租户覆盖优先级；
3. 将 `doc_flow_rule` / Copy Control 归一为 `doc_conversion` 配置规则，`type_definitions` 租户级配置字典，主数据与交易数据分离；
4. 固化 AI coding 分层迭代、验证器优先、PR 人工审批、分层迁移部署与回滚方案；
5. 给出可排期任务（CD-1..CD-6、AI-L0..AI-L11）、依赖、验收与门禁。

### 1.2 非目标（硬约束）

- 不建 SAP CTS 式 transport request / 审批 / 传输层 / TMS landscape / 传输锁 / 路由；
  > 边界注释（2026-12-20）：本硬非目标继续有效。`spec-saas-transport-agent-governance-2026-12-20.md` §0.3 的“薄控制面”仅为编排与索引投影层（不建独立传输实例/不复制 payload/不替代执行面，去掉控制面表仍可从既有账本+审计还原），不属于 CTS；其 Phase 1 表/API 以该 Spec §15 评审确认结论与 §17 蓝图为准。
- 不建 `doc_type_copy_control` 平行表/引擎；不将 `doc_conversion` 注册进 `DECISION_TYPES` / `DECISION_TABLE_DECISION_TYPES` / `RULE_ACTION_MATRIX`；
- 不把 `type_definitions`、主数据、`.bip` 平台应用元数据、`doc_flow_edges`、代码 hooks 塞进 `rule_package` 或 Customizing Package；
- 不引入租户可上传脚本/任意公式执行器；公式/过滤必须走统一声明式表达式 owner；
- 未触发门禁前不提前建 Customizing Package/扩展包运行时表/API/UI（可先做纯函数/契约/审计守卫）；
- AI 不得绕过测试/audit/迁移门禁、直接改租户或生产 DB、弱化断言或删除审计记录。

---

## 2. 分层架构（L0-L5）

| 层 | 名称 | 内容/示例 | Owner/谁改 | 变更方式 | 交付/包 | 升级/回滚 |
|---|---|---|---|---|---|---|
| L0 | 平台/通用产品核心 | BO/schema/owner、规则引擎、通用服务/UI、系统迁移脚本 | 产品研发（代码） | 代码 PR + 测试/contract/schema/audit/migration 门禁 | 应用版本 + `.bip` + 代码迁移 | 标准升级/迁移回滚/备份；租户不可改核心 |
| L1 | 扩展包（Extension Package，EP） | 按 `package_type` 分行业/伙伴/方案：行业代码/元数据/受控扩展 + 扩展包配置基线（type_dictionary/attribute_dictionary/numbering/control_parameter/doc_conversion/rule_model 等模板默认值）+ 可选主数据种子模板 | 产品/行业/伙伴团队（发布者托管） | 复合扩展包版本化 + 依赖/发布校验；component 分类型 apply；支持 managed 属性/push-pull/Update-Upgrade-Stage | 逻辑扩展包（复合 manifest）+ 物理 `.bip`/代码扩展产物/配置包/种子模板；可拆成多个 component/子包 | 托管升级/补丁；**扩展包基线升级不覆盖租户覆盖、不删除租户新增配置**；客户覆盖不回写 |
| L2 | 客户化配置（Customizing） | `type_definitions`、编号、`control_parameter_value`、`line_type_assignment`、`doc_flow_rule`/Document Conversion、决策表/命名决策/变体、**属性字典/特征定义/范围/物料组模板**（`attribute_definitions` 租户定义、`attribute_scopes`、`item_group_attributes`） | 租户管理员/顾问 | 声明式配置 + 发布/包导入；位于平台默认/扩展包基线之上 | Customizing Package（轻量 export/import，含 `attribute_dictionary` component）或 UI 配置 | 平台默认 < 扩展包基线 < 租户覆盖；保留租户修改；显式冲突策略；默认不自动删除；规则类 draft→activate/rollback；特征值/提升不入包 |
| L3 | 开发扩展模块（Developer Extension Module，DEM） | 受控扩展 manifest/hook、on-stack/side-by-side 扩展、VOFM 式例程 | 开发/伙伴（代码） | 代码 PR/CI/评审/版本发布 | 代码扩展构建产物/模块（**不称“扩展包”**；可被 L1 扩展包作为 `code_extension` artifact 携带交付） | 版本锁定/兼容矩阵/灰度；不得被配置包夹带或覆盖 |
| L4 | 主数据种子 vs 主数据 | 种子模板/示例 vs 客户真实主数据（客户/物料/仓库/科目表等） | 顾问/业务 | 模板/导入任务 + 业务维护 | 独立 Seed/导入轨（非 Customizing Package） | 幂等 upsert/业务键/冲突策略/行级错误；不随配置升级覆盖真实主数据 |
| L5 | 交易/运行数据 | 单据、`doc_flow_edges`、库存、财务记录 | 业务运行 | 业务流程/API | 不参与配置/扩展包 | 备份/DR/迁移项目/事务补偿；不参与配置回滚 |

**优先级链**：`平台默认 < 扩展包基线 < 租户客户化覆盖`（目标模型；属性/特征基线按 §9 决策 6 落为租户物化基线 + provenance，其他 component 按各 owner 解析）。

---

## 3. 包与组件模型

### 3.1 术语与命名规则

- **扩展包（Extension Package，EP，L1）**：正式总称，取代“行业包/方案包”作为 L1 层名；复合交付物，不是单一 Customizing Package。可整合代码/元数据扩展 + 多个配置 component + 可选主数据种子模板，按 component 分类型/分账本/分策略应用。
  - **子类 `package_type`**：`industry`（行业扩展包）、`partner`（伙伴扩展包）、`solution`（方案扩展包）；“行业包”仅作为 `industry` 子类别名保留，不再作为 L1 总称；
  - **命名**：`publisher` + `namespace` + `package_code` + `version`，小写稳定编码；发布后不可改名/改语义；显示名可本地化；
- **Customizing / Config Package（客户化配置包，CP，L2）**：轻量 Export/Import 配置包（zip/确定性 manifest、scope、依赖、dry-run/compare/plan/apply/result/audit）；参考 Oracle Fusion FSM Configuration Package，**不实现 SAP CTS 式 Transport**；不叫“扩展包”。
- **开发扩展模块（Developer Extension Module，DEM，L3）**：代码/hook/插件单元，**不叫“扩展包”**；若随扩展包交付，作为扩展包内 `code_extension` artifact/manifest，受扩展包版本/签名/兼容策略约束，不与配置混用 apply 语义。
- **物理分包原则（§9 决策 1）**：逻辑扩展包复合 manifest + **发布/构建工具显式拆物理 component/子包，运行时禁止自动拆包**；物理边界至少区分配置基线、`code_extension` artifact、主数据种子模板引用；构建产物记录 `artifacts[]`/sha256。

### 3.2 Customizing Package 首批 component 封闭集合

| component kind | 内容 | 校验/应用策略 | 冲突/保留 |
|---|---|---|---|
| `type_dictionary` | `type_definitions`（租户级配置字典） | 种子模式：dry-run/compare、幂等 create/update、依赖存在校验 | 默认保留租户修改、不自动删除；显式 Replace/Merge/Preserve 语义（按权限/策略） |
| `numbering` | 编号序列等租户配置 | 种子模式 | 同上 |
| `control_parameter` | `control_parameter_value`（M9d owner） | 种子模式 | 同上 |
| `line_type_assignment` | `line_type_assignment`（既有 RULE_TARGETS 目标） | 种子模式/依赖校验 | 同上 |
| `doc_conversion` | `doc_flow_rule` / Document Conversion / Copy Control 规则 | 声明式配置校验（源/目标 BO、类型约束、过滤/公式/映射、拆合策略）；写租户覆盖/草稿 | 平台默认+租户覆盖；不覆盖其他租户；不自动删除 |
| `attribute_dictionary` | `attribute_definitions`、`attribute_scopes`、`item_group_attributes`（物料组属性模板） | 声明式配置校验：编码/类型/值域/范围/模板/父类目继承；按 §9 决策 6 落租户物化基线 + `origin`/`source_package` provenance（平台行仍 `tenant_id=0`）；dry-run/compare、幂等 create/update；值表 `*_attribute_values` 与 `attribute_promotion` 不入包 | 默认保留租户定义/覆盖、不自动删除；显式冲突策略；解析优先级 `platform < extension baseline < tenant override`，复用 `attribute_scope_service.py`，不建第二引擎 |
| `rule_model` | 决策表、命名决策、决策变体、自定义字段（现 Rule Package 范围） | 复用 Rule Package validation + draft→activate/rollback | 按包版本/所有权；不得改成种子 upsert |

### 3.3 Manifest 与应用流水线

1. **通用 manifest 最小字段（owner 定稿）**：`package_format_version`、`package_code`、`publisher`、`version`、`scope`、`components[]`；component 含 `kind`、`name`、`schema_version`、`payload`、`checksum`、`depends_on`；**格式 = zip + 规范化 UTF-8 canonical JSON**（无时间戳/随机数进 hash；复用 `release_manifest` 的 `MANIFEST.sha256`/`package_sha256` 约定）；JSON Schema 由 owner component registry 生成（§9 决策 5/9）；
2. **流水线**：`plan(dry-run/compare)` → owner 校验 → 依赖拓扑/环检测 → 按 scope/依赖顺序 apply → 逐 component 结果/错误明细/审计；单次调用不得跨 component 放大事务；
3. **导入默认语义**（参考 Fusion + §9 决策 2）：目标不存在 create；包不存在而目标存在**不自动删除**；租户覆盖默认 `preserve/skip`、租户新增保留；仅未覆盖基线 update；双方都改 `manual_merge`；`revert/replace/delete` 显式审批；相同跳过；
4. **依赖顺序**：`type_dictionary` → `attribute_dictionary` → `numbering`/`control_parameter` → `line_type_assignment`/`doc_conversion` → `rule_model`；缺失前置依赖/环 fail-closed；
5. **扩展包复合 manifest**（AI-L6 实施，按 §9 决策 1/3/5/7/9）：可声明 code/extension artifact、customizing component（复用上表 kind）、主数据种子模板**引用**（`seed_code/version/hash/scope`，走独立 L4 seed 流程，不内嵌 row）；构建/发布工具显式拆物理子包；租户覆盖保留规则纳入升级验收。

### 3.4 扩展包（L1）模型细化

1. **Manifest 最小字段（AI-L6 实施；JSON Schema 由 component registry 生成）**：
   - 包级：`package_format_version`、`package_code`、`publisher`、`namespace`、`package_type`（`industry|partner|solution`）、`version`（单调递增/不可变）、`platform_compat`（兼容核心版本范围）、`depends_on[]`、`upgrade_policy`、`override_policy`；
   - 内容：`components[]`（复用 Customizing Package 的 component kind，作为基线）、`code_extension[]`（开发扩展模块 manifest/签名/兼容）、`master_data_seed_refs[]`（仅引用独立 L4 seed 模板，不内嵌数据行/不混入配置 apply）、`artifacts[]`（构建工具显式拆出的物理子包/文件清单 + sha256，按 §9 决策 1；artifact kind 封闭集合：`customizing_baseline` / `code_extension` / `seed_template_ref`）；
   - `managed_properties`：按 component 声明租户可编辑/只读/可覆盖/可升级范围；默认“基线可覆盖/租户可编辑”，仅结构/安全/代码组件可锁定（§9 决策 7）。
2. **版本与所有权**：
   - 发布版本不可变、版本号单调；租户不能修改已发布基线，只能写 L2 覆盖；发布者/来源签名与命名空间受信任；
   - 生命周期：`draft → published → deprecated → retired`；弃用需公告/迁移向导/兼容窗口。
3. **升级模式（按 §9 决策 7）**：
   - `update`（兼容增量，不删除，默认用于纯配置基线）、`upgrade`（新层覆盖，删除不再包含组件需显式迁移计划+审批）、`stage`（先暂存/迁移/校验再切换，**含代码/schema/迁移依赖默认 stage**）；
   - 默认 **pull**（租户可见变更/大版本由租户确认）；**push 仅安全/低风险补丁子集**，需 `push_allowed=true`、组件 managed 策略允许、发布者审批与分批灰度；
   - 升级前输出 `predicted_disposition`（insert/update/skip/preserve/manual_merge/revert，按 §9 决策 2 默认 preserve/skip）；`revert`/删除必须显式审批。
4. **与 L2 关系**：扩展包基线写入 L2 默认/基线层，L2 租户覆盖独立存储；升级只更新基线，按策略保留租户覆盖与租户新增；客户覆盖不回写扩展包；属性字典按 §9 决策 6 采用租户物化基线 + provenance，不改平台全局行。
5. **与 L3 关系**：`code_extension` 只引用受控扩展模块 manifest/产物，缺失/不兼容 fail-closed；不能把任意脚本作为配置 payload；版本/签名/兼容矩阵纳入扩展包发布校验；物理子包由发布工具显式拆分并列入 `artifacts[]`。

### 3.5 明确不入包

- 平台/应用元数据：`.bip`、BO/视图/菜单/系统枚举；
- 主数据种子与真实主数据（独立 L4 轨）；
- 业务单据与 `doc_flow_edges`（L5）；
- 代码 hooks/脚本/插件（L3）；
- 属性/特征**值表**（`party_attribute_values`、`item_attribute_values`、`batch_attribute_values` 等 L4/业务值）与 `attribute_promotion` 提升记录（L0 平台 schema 迁移/开发通道，仅平台层定义可提升）；它们不是配置，不入 Customizing Package。

---

## 4. Document Conversion / `type_definitions` 细化（引用 §15.15）

- `doc_flow_rule` 是业务规则/配置规则的一种 **Document Conversion Rule（Copy Control 配置侧）**，但不是 `rule_model` typed decision；
- 统一 `doc_flow_rule` owner：下推/拉单、过滤、字段映射/公式、分拆/合并、租户级平台默认+租户覆盖；`doc_flow_edges` 保持运行数据；
- `type_definitions` 租户级配置字典：加 `tenant_id`、租户视图、唯一键含租户、平台模板/租户初始化复制、套餐/种子幂等；
- 详细契约、现状约束、CAP-10 两期、验收场景见 `spec-rule-model-evolution-2026-12-18.md §15.15.3/§15.15.4`。

---

## 5. AI Coding 迭代方案

### 5.1 原则

1. **Spec/契约先行**：先更新 spec/ADR/owner 契约与验收命令，再实现；禁止让 AI 猜跨层语义；
2. **验证器优先（verifier-first）**：给 AI 明确测试/类型检查/lint/迁移/audit/包 roundtrip 命令与期望；AI 必须运行真实命令并贴证据；
3. **隔离工作区**：worktree/agent 分支 + 独立端口/DB；AI 产物为草稿 PR/补丁；不直接推 main、不直接改共享/生产/租户数据；
4. **人类审批 + 安全门禁**：draft PR → CI/测试/安全扫描 → 人工评审/合并；AI 可按 PR 评论/CI 失败循环修复直到 green，但无自批/合并权；
5. **分层变更与 PR 拆分**：跨层变更拆分为独立 PR/迁移步骤，禁止一个 PR 混改核心/扩展包/客户化/主数据掩盖边界破坏；
6. **禁止弱化门禁**：不得删除/跳过/弱化测试、audit 基线、schema/迁移校验；不得绕过 owner 自创第二套词表/动作矩阵/策略引擎。

### 5.2 分层 AI 迭代矩阵

| 层 | AI 可改 | 禁止 | 必跑验收 |
|---|---|---|---|
| L0 核心 | owner/schema/迁移/服务/编译/测试/文档契约 | 手改 generated_schema、绕过 owner、跨层硬编码、直接改生产 DB | 单测/契约、schema lint、migration roundtrip、`rule_model_audit --strict`、前后端检查 |
| L1 扩展包 | 扩展包 manifest/component adapter/配置模板/种子模板/契约测试 | 把租户覆盖写回扩展包、把代码塞进配置包、绕过依赖/版本校验 | 包依赖/环/版本/hash/namespace/签名、导入 roundtrip、基线/覆盖优先级、升级模式/预测处置、租户隔离 |
| L2 客户化 | 配置模板/包 payload/dry-run/compare/apply/规则/契约测试 | 直接写租户 DB、自动删除、任意脚本/公式、绕过发布审计 | 配置校验、dry-run 零写入、导入/create-update-no-delete、冲突/保留、租户隔离 |
| L3 开发扩展模块 | 受控扩展 manifest/hook/插件代码/兼容测试 | 租户上传脚本、覆盖核心表/私有 API 滥用、绕过扩展注册表、冒充扩展包 | 扩展契约/租户/禁用回退/异常超时/审计、版本兼容 |
| L4 主数据 | 种子模板/导入脚本/业务键/冲突/行级错误测试 | 混入 Customizing Package、无业务键 upsert、覆盖真实主数据 | 种子 dry-run、幂等/冲突、行级错误、依赖顺序 |
| L5 交易数据 | 只读/测试夹具/迁移验证脚本（不直接改生产） | 进入配置包/扩展包、作为配置迁移 | 备份/恢复演练、回归/对账（按需） |

### 5.3 AI 迭代流程（对齐当前仓库）

1. **探索/计划**：读 spec/ADR/owner 契约与验收摘要（避免整库重读）；输出变更层、影响文件、测试计划；
2. **隔离实现**：worktree/agent 分支；小步实现，遵守 Write/Edit/Read/Grep 与项目规则；
3. **自证**：运行对应层验收命令（测试入口遵循项目 L1 铁律：`python d:\filework\test.py --file ...` / `--failed` 等；audit strict；schema lint；迁移测试；前端 vitest/eslint）；
4. **提 PR**：draft PR，注明层、变更摘要、验收证据、风险/回滚；必要时拆分跨层 PR；
5. **评审/修复循环**：人工评审/安全扫描（secret/依赖/代码扫描）；AI 按评论/CI 失败修复并复跑；
6. **部署/迁移**：按 §6 分层流水线，先 dry-run/compare 后 apply；观察健康/审计，保留回滚。

### 5.4 AI 迭代评估基线（Layer-aware Eval）

- 元数据/契约：schema/owner/audit strict 不漂移；前后端无硬编码第二份清单；
- 迁移：SQLite/PG roundtrip、幂等/回滚；
- 包：export→validate→import roundtrip、依赖环/版本/哈希、scope 过滤、跨租户隔离、不自动删除、覆盖保留；
- 运行期：决策表/转单/字段策略 golden 用例；扩展禁用回退/异常/超时；
- 文档一致性：spec/ADR/TODO 状态行同步（可脚本/audit 校验）。

---

## 6. 分层迁移与部署方案

```text
Phase 0 发布前校验：contract/tests、schema lint、migration roundtrip、audit strict、
                    package contract、tenant isolation、安全扫描
Phase 1 L0 代码/schema 部署：迁移（SQLite/PG 对齐、幂等/回滚预案）+ 应用发布 + feature flag + health
Phase 2 L1 扩展包：依赖/版本/冲突校验 + compare/dry-run；component 分类型 apply（代码/配置；种子模板另行）
Phase 3 L2 客户化配置包：scope 过滤 → plan/compare → 依赖顺序 apply
        顺序：type_dictionary → attribute_dictionary → numbering/control_parameter → line_type_assignment/doc_conversion → rule_model
Phase 4 L4 主数据种子：独立导入轨（业务键/幂等/冲突策略/行级错误）；不影响租户真实主数据
Phase 5 业务切换与验证：Comparison/Setup Data Reports、健康检查、审计/对账、回滚预案
```

**回滚策略**：

- L0：迁移回滚/应用版本回退/备份；
- L1：回退扩展包版本/卸载（若允许）/恢复配置快照；
- L2：配置包/规则包版本回退、审计/快照、draft→activate/rollback；**不依赖自动删除**；
- L4：业务备份/反向导入/审计；
- L5：备份/DR/事务补偿，不走配置回滚。

### 6.1 持续迭代与升级预览能力（2026-12-19 补充研究）

参考 Salesforce 包版本/Push Upgrade/manageability、Dynamics Update/Upgrade/Stage、ServiceNow Upgrade Preview（predicted disposition/skip/冲突分级）、Oracle 季度更新 cadence + FSM compare、NetSuite Preview Bundle Update 与 managed bundle 发布者控制，补入：

1. **统一升级预览（Upgrade Preview / Compare）**：
   - 对核心迁移、扩展包、Customizing Package、规则包输出逐项 `predicted_disposition`：
     `insert`（新增）、`update`（更新基线）、`skip`（因租户覆盖/定制而跳过，默认保留）、`preserve`（保留租户新增）、`manual_merge`（需人工合并）、`revert`（放弃租户修改回基线，**必须显式审批**）；
   - 冲突分级/优先级、审阅状态（未审阅/已审阅/保留/回退）、影响详情与可导出报告；
   - **dry-run 零写入**，apply 后产出逐项结果/错误/审计；
2. **安全升级模式**（按包/层显式声明，默认保守）：
   - `Update`：兼容增量，不删除目标现有组件/配置；
   - `Upgrade`：新版本层覆盖，需显式处理新版本不再包含的组件（有迁移计划/确认，不静默删除租户新增）；
   - `Stage`：先导入暂存并完成数据迁移/校验，再手动切换生效（参考 Dynamics Stage for Upgrade）；
   - 回滚：上一版本快照/回到旧版本定义，旧版本不会删除新版本新增组件，需审计与清理计划；
3. **发布列车与渐进交付**：
   - 核心/平台固定 cadence；扩展包对齐或滞后兼容核心；客户化配置独立更新；
   - 测试环境→试点租户/金丝雀→生产；feature flag/opt-in（参考 Oracle feature opt-in 不自动导入）；
   - N/N-1 兼容窗口、弃用公告/影响分析/迁移向导；升级后健康检查、审计/对账、漂移检测；
4. **发布者控制 vs 租户可编辑**：
   - 行业/伙伴包引入组件级 managed 属性/可编辑范围（参考 Salesforce manageability、Dynamics managed properties、NetSuite managed bundle）；
   - 支持发布者推送小版本（安全/小修复）vs 客户拉取大版本（破坏性/需迁移）；push 范围需契约约束；
5. **AI 迭代增补**：
   - AI 生成/更新迁移、N-1→N 兼容测试、升级预览 fixture/冲突摘要；不得自动执行 `revert/delete/apply` 到真实租户/生产；
   - 升级/回滚/冲突解决命令必须人工审批并留审计证据。

---

## 7. 任务计划（Roadmap）

### Phase 0：方案与守卫（可先启动）

| ID | 任务 | 验收 | 门禁/依赖 |
|---|---|---|---|
| AI-L0 | 分层与变更模式 ADR：固化 L0-L5、扩展包复合交付、`平台默认<扩展包基线<租户覆盖`、各层交付/升级语义 | ADR Accepted；链接本 spec/ADR-0003 | 无 |
| AI-L2 | 固化 layer-aware 验收命令集/检查清单（文档/脚本入口）：单测/契约、schema lint、迁移 roundtrip、audit strict、前端、包/租户隔离（后续可用） | 一条命令/文档入口可执行；接入 AI 迭代流程 | 无（随能力增量扩展） |
| AI-L1 | `rule_model_audit` 分层守卫：检查配置包/服务不得引用 L0 内部表/代码、不得把 `doc_flow_edges`/主数据纳入配置包、无第二份层清单 | 正/负向测试 + audit strict | AI-L0 |
| AI-L5（已完成 2026-12-19） | 扩展治理：受控扩展 manifest/hook 版本兼容矩阵（`platform_compat`/`hook_version`）、启动 bootstrap 健康检查（含 `platform_version`）、租户不可上传脚本断言（`SCRIPT_PAYLOAD_KEYS` 拒绝）与 `extension_governance` 审计守卫 | 契约/审计/测试（`test_rule_extension_governance.py`） | M10a 基础 + AI-L5 落码 |

> Phase 0 已落码（2026-12-19）：AI-L0 = `ADR-0004-layered-config-delivery-change-mode.md`；AI-L2 = `meta/tools/layer_acceptance.py`（`python -m meta.tools.layer_acceptance --list`）；AI-L1/AI-L10/AI-L11 = `rule_model_audit` 的 `layered_delivery` / `doc_ssot` / `metadata_driven` 检查及正负向测试（`meta/tests/service/rule/test_rule_layered_phase0_guards.py`）；AI-L5 = `rule_extensions` 的 `platform_compat`/`hook_version` 兼容矩阵、`SCRIPT_PAYLOAD_KEYS` 脚本载荷拒绝、`rule_model_audit --checks extension_governance` 守卫（`meta/tests/service/rule/test_rule_extension_governance.py`）；2026-12-19 追加：`doc_ssot` 覆盖扩展包词表 owner（`extension_package_contract.py`）与 spec 声明比对，`layer_acceptance` 接入 CD-3/AI-L4/AI-L6/AI-L7/Customizing/虚拟分发契约用例。

### Phase 1：独立低风险能力

| ID | 任务 | 验收 | 门禁/依赖 |
|---|---|---|---|
| CD-1（已完成） | CAP-10 共用转单助手：`meta/core/doc_flow_conversion.py`（取号+写边委托+余量扣减）；`/derive` 与 `create_from_*` 复用 | 现有转单测试全绿；无重复取号/负余量；边/追溯一致 | 不依赖租户改造/扩展包触发 |

### Phase 2：租户级配置与归一（按产品排期）

| ID | 任务 | 验收 | 门禁/依赖 |
|---|---|---|---|
| CD-2（已完成 2026-12-19） | `type_definitions` 租户级迁移：`tenant_id`、租户视图、唯一键、模板/租户初始化、守卫/缓存/测试；`v620__type_definitions_tenant.py` + `type_dictionary_tenant.py` | 跨租户隔离；回填/模板复制幂等；引用/编号绑定正确 | 20.1 已决策；平台模板口径确认 |
| CD-3（已完成 2026-12-19） | Document Conversion 租户级与 Copy Control 归一：`doc_flow_rule` 平台默认+租户覆盖；方向/过滤/公式/映射/拆合声明式；发布/审计；`doc_conversion_contract.py` + `v621__doc_flow_rule_tenant_overrides.py` | 下推/拉单/分拆/合并/过滤/公式场景；租户覆盖生效；无效配置阶段拒绝；`doc_flow_edges` 一致 | CD-1、CD-2（类型约束）、表达式 owner |
| AI-L4（契约映射已完成 2026-12-19） | 主数据种子与配置包入口/账本隔离：`meta/core/master_data_seed_contract.py` 提供独立 seed manifest/seed_ref 校验、配置包种子隔离断言、零写入 dry-run 规划（insert/update/skip/preserve/manual_merge + 行级错误）；运行时导入服务/独立账本按 CD-4 门禁落码 | 主数据不能进 Customizing Package；seed dry-run/幂等/冲突通过（`test_master_data_seed_contract.py`） | P2，可与 CD-2 并行 |
| AI-L7（契约映射已完成 2026-12-19） | 升级预览与兼容性评估：`meta/core/upgrade_preview_contract.py` 唯一持有 `predicted_disposition`（insert/update/skip/preserve/manual_merge/revert）+ 冲突优先级/审阅状态 + 零写入报告/hash；N-1 升级/回滚/迁移 roundtrip/租户覆盖保留测试集；运行时 apply 随 CD-4 门禁接线 | 预览 dry-run 零写入；预测处置/冲突报告可导出；N-1 升级/回滚/覆盖保留测试通过（`test_upgrade_preview_contract.py`、`test_customizing_package_contract.py`） | AI-L0；包契约随 CD-4 落地 |

### Phase 3：扩展包与通用 Package 运行时（真实触发门禁后）

| ID | 任务 | 验收 | 门禁/依赖 |
|---|---|---|---|
| CD-4（已完成 2026-12-20） | 通用 Customizing Package（Export/Import）信封：owner `meta/core/customizing_package.py` + 生成 JSON Schema；zip + canonical JSON + `MANIFEST.sha256`；scope/依赖拓扑/零写入 plan/compare 与纯内存 apply 模拟；种子隔离接入 `master_data_seed_contract`；按 §9 决策 2 默认 create/update、preserve、不删除；**不建 CTS Transport**。运行时已落 `package_deployments` 账本/v624 迁移、`rule_package_delivery_service` plan/apply/export、`rule_center_api` 端点与 UI 最小页签；封闭集合 7 类 component 均有写库适配器；主数据种子写入与扩展包完整升级运行时已分别由 AI-L4r/AI-L6r 落码（2026-12-20） | dry-run/compare 零写入；依赖顺序/环检测；幂等重放；不自动删除/覆盖保留；跨租户隔离；结果/错误明细；JSON Schema/hash 稳定（`test_customizing_package_contract.py`、`test_rule_package_delivery_service.py`、`test_rule_package_delivery_api.py`） | CD-2、ADR-0003、§9 决策 1/2/5/9；不阻塞 CD-1/CD-3 局部交付 |
| CD-5（已完成 2026-12-20，适配器复用既有发布 owner） | `rule_model` component 适配：Rule Package 接入通用 Package，守 M9c-1/2 门禁；`decision_table` 聚合子行、`decision_definition`/`decision_variant` 经 `RuleConfigPublishService`、`rule_custom_field` 经 `RuleCustomFieldService`，不混用种子策略 | Rule Package 原子发布/回滚不退化；不混用种子策略（`test_rule_model_adapter_aggregates_entries_and_round_trips`、`test_rule_model_variant_adapter_publishes_after_targets`）；M9c-1/2 包草稿/激活表仍为 TODO 21.1/21.2 受控待办 | M9c-1/2 触发、CD-4 |
| AI-L6（契约前置 2026-12-19；运行时 plan 已接 2026-12-20；完整安装/升级/回滚运行时 AI-L6r 已完成 2026-12-20） | 扩展包复合模型（按 §9 决策 1/2/3/5/7/9）：正式命名 EP、`package_type`/publisher/namespace/version；复合 manifest（code_extension + customizing baseline + seed 模板引用 + artifacts 物理子包）、managed_properties、upgrade_policy（默认 pull/stage/update 规则）、override_policy、覆盖解析、升级保留策略；契约前置 `meta/core/extension_package_contract.py`（纯函数 + `test_extension_package_contract.py`）；运行时已落 `extension_package_installations.yaml`/v630、安装态/升级/回滚/push 白名单/生命周期守卫与 API | 命名/子类/命名空间/版本校验；显式拆物理子包；升级不覆盖租户覆盖/不删租户新增；默认 pull/审批/push 白名单；预测处置/升级模式；包 roundtrip/租户隔离（`test_extension_package_install_runtime.py`、`test_extension_package_install_api.py`、v630 迁移探针） | AI-L0、CD-4、§9 决策；扩展包立项时实施 |
| CD-6（已完成 2026-12-20） | `attribute_dictionary` component 适配：按 §9 决策 6 落租户物化基线 + `origin`/`source_package_code/version` provenance（平台行仍 tenant_id=0）；扩展 `attribute_definition.yaml`/`attribute_scope.yaml`/`item_group_attributes.yaml` 与 `attribute_scope_service.py`（同层 item_group>object）；值表/`attribute_promotion` 排除 | 特征定义/范围/物料组模板可导出/比较/导入；三层层级/覆盖保留/跨租户隔离；值表/提升不入包；无第二解析引擎（`test_attribute_layered_origin.py`、包交付 CD-6 用例、`v626` 迁移） | CD-4、AI-L6、§9 决策 6；属性 schema 改造 |
| AI-L8（已完成 2026-12-20） | 发布列车与升级策略：核心版本化/expand-contract/feature flag；扩展包发布者控制、push/pull 升级、弃用窗口；Update/Upgrade/Stage 模式与回滚手册；已落 `meta/core/release_train_contract.py`、feature flag 运行时（`feature_flag_overrides`/v631）、`docs/runbooks/package-release-train.md` | 升级模式/回滚/N-1 兼容/feature flag/审计验收（`test_release_train_contract.py`、`test_release_flag_runtime.py`、v631 迁移探针、doc_ssot 守卫） | AI-L0、CD-4；多租户/扩展包触发后实施 |
| AI-L9（契约映射 2026-12-19；账本 DDL 已随 v624/v629/v630 落；health/alert/backup 联动 AI-L9r 已完成 2026-12-20） | 开发/部署/运维基础设施接线：topology 已扩展 `packages_root`/`extensions_root` 并同步校验（绝对路径/互斥/跨环境隔离）；`release_manifest` 提供 canonical JSON sha256；`release_gate.APPROVAL_ENV_VARS` 已登记 `package-install/package-upgrade/config-apply/config-revert/seed-apply` 审批动作；`tools/lib/package_delivery_contract.py` 固定 `package_deployments` 字段/校验与 `plan_hash` 约定；运行时账本/安装态 DDL 已随 v624/v629/v630 落地；`tools/lib/package_delivery_ops.py` 提供只读健康摘要/告警事件映射/备份覆盖清单，`recover_db --drill` 增 `checks.ledger_tables` | topology 校验通过（`test_package_delivery_contract.py`）；扩展包产物 MANIFEST.sha256 可验；package_deployments 字段契约/审批/审计/hash 约定完整（`test_package_delivery_ops.py`、`test_package_delivery_ops_a9`） | AI-L0、AI-L8、CD-4、§9 决策 8/9 |
| AI-L10（Phase 0 已完成 2026-12-19；CD-4/AI-L6 已扩 owner 守卫） | 单一事实守卫：文档/代码 SSOT 引用检查，禁止第二份 component 清单/优先级/predicted_disposition/审批动作/错误码；扩展 `rule_model_audit` 或 docs lint，漂移 fail-closed；已覆盖 component registry/升级预览/扩展包词表 owner 与 spec 声明比对 | 重复清单/漂移检测测试通过；文档之间只引用不复制；审计输出可定位 | AI-L0；P1，可随 AI-L1 先行 |
| AI-L11（Phase 0 已完成 2026-12-19；CD-4/AI-L6 已扩派发字段/owner 守卫） | 元数据模型驱动守卫：component registry/export 字段从 `meta/schemas`+`schema_metadata`+`rule_targets` 派生（不硬编码列清单）；`doc_flow_rule` 元数据债务、属性/类型字典租户元数据、包管理 UI 元数据化纳入验收；扩展 `rule_model_audit`/`schema_lint` | 无第二份字段/目标/组件/枚举清单；导出字段由 schema 元数据派生；doc_flow/属性/类型字典元数据声明与测试通过；UI 元数据化 | AI-L0、AI-L9；P1/P2，随 AI-L10 先行 |

**顺序建议**：Phase 0（AI-L0/AI-L2/AI-L1/AI-L10/AI-L11）→ Phase 1（CD-1）→ Phase 2（CD-2/CD-3、AI-L4、AI-L9 契约映射）→ Phase 3（CD-4、CD-5、CD-6、AI-L6、AI-L7、AI-L8，门禁触发后）。M9c-1/2、M10b-1+ 原门禁不变。

> 2026-12-19 进展：CD-2/CD-3 已完成；CD-4/AI-L7/AI-L6 已按 §15.15.6 #5 先落 owner 纯函数、契约与审计守卫（当时未建运行时表/API/UI，运行时接线随后由用户授权门禁触发，见下方 CD-4 记录）。
> 2026-12-19 虚拟测试分发：`meta/tests/service/package/test_virtual_extension_distribution.py` 以纯内存仿真覆盖安装（零写入 + 子包拆分）、租户覆盖/新增后升级保留与 manual_merge、revert 显式审批、种子独立 L4 轨、scope 跨租户隔离、push 与 `package_deployments` 账本契约校验（纯内存，不建运行时表/API/UI）。
> 2026-12-19 CD-4 运行时最小垂直切片（用户授权门禁触发）：新增 `meta/schemas/package_deployments.yaml`（tenancy exempt、runtime-managed）+ `v624__package_deployments.py` 迁移（表 + 唯一键/检索索引，SQLite/PG 双向）；新增 `meta/services/rule_package_delivery_service.py`（账本幂等记录 + plan_hash 防重放 + 审批环境变量闸门 + 零写入 plan + 组件级事务 apply；写库适配器已接 `type_dictionary`/`numbering`/`control_parameter`/`line_type_assignment`/`doc_conversion` 既有 owner（`control_parameter`/`line_type_assignment` 走 `RuleConfigPublishService` draft→publish），`attribute_dictionary`/`rule_model`（CD-6/CD-5 门禁）及含 `code_extension` 的包 fail-closed，种子保持独立 L4 轨不写主数据；CP 契约同步修正：可空业务键维度（控制参数/行类型分配）允许缺省，非空键字段缺失仍拒绝）；`rule_center_api` 增 `/api/v2/rules/packages/plan|apply|export|deployments|deployments/<id>` 端点（`rule_center:read|write` 权限）；Export 运行时已落（租户配置行 → 确定性 CP manifest zip，可回灌 plan/apply 跨租户再分发）；UI 页面待续。
> 2026-12-20 CD-5/CD-6 运行时适配器（用户授权门禁触发）：`rule_package_delivery_service` 已接 `attribute_dictionary`（`attribute_definition` 受控 upsert 复用 `AttributeLintService` 校验且 `data_type` 不可变；`attribute_scope` 复用 lint 校验；`item_group_attributes` 复用 `ItemGroupAttributeService.upsert`）与 `rule_model`（`decision_table` 聚合 `decision_table_entry` 子行后经 `RuleConfigPublishService` 发布、`decision_definition` 保留既有依赖、`decision_variant` 同走发布，`rule_custom_field` 复用 `RuleCustomFieldService`；`decision_table_entry`/`rule_custom_field` 补业务键声明 `business_key`）；Export 运行时对多实体组件只导出有行实体（不要求每实体均有行），两组件可导出并跨租户回灌。CD-4 UI 最小页面已落：规则中心新增 `package_delivery` 页签（`PackageDeliveryPanel.vue`：导出/下载 zip、manifest plan/apply、部署账本查询与详情；视图元数据 `rule_center_view.yaml` 与 `TAB_KINDS` 同步）。2026-12-20 CD-6 完整改造已落：新增 `meta/core/attribute_origin.py`（`origin` 三层枚举/层级分/provenance 字段唯一真源，schema 只存编码不复制枚举）；`attribute_definition`/`attribute_scope`/`item_group_attributes` schema 与 `generated_schema*.sql` 补 `origin`/`source_package_code`/`source_package_version`，业务键与唯一索引含 origin/package 维度（同租户同 code 允许 baseline 与 override 并存），`v626__attribute_dictionary_provenance.py`（SQLite/PG）补列、回填平台行 `origin='platform'` 并重建索引；`provenance` 字段经 `EXPORT_SYSTEM_EXCLUDED_FIELDS` 显式排除出包载荷；`AttributeScopeService` 改三层优先（platform < extension < tenant）且同层 `item_group > object`，按 code 归并并映射生效定义 id；`AttributeProvider`/`AttributeValueService` 定义解析与变量清单按同层级优先，`ItemGroupAttributeService` 支持基线+租户覆盖并存、生效行去重与定义按层取优，`AttributeLintService` 允许扩展基线物化/已物化基线的租户覆盖复用平台编码；包交付 `attribute_dictionary` 适配器改为租户物化基线（写 `origin=extension` + `source_package_code/version`、只更新基线行、保留租户覆盖行、scope 引用按 code 跨租户重映射），plan 基线只比较扩展基线行、Export 只导出本租户生效层；新增 `test_attribute_layered_origin.py` 并扩展交付测试覆盖三层层级/覆盖保留/跨租户隔离/解析与导出排除。

---

## 8. 验收矩阵（摘要）

| 维度 | 必验项 |
|---|---|
| 分层边界 | 配置包不触碰 L0 核心表/代码/L3 扩展；`doc_flow_edges`/主数据/`.bip` 不入包；无第二份 owner 词表 |
| 租户隔离 | 所有组件按 `tenant_id`/scope 隔离；导出/导入/查询/覆盖均不跨租户 |
| 配置包 | manifest 确定性 hash；dry-run/compare 零写入；依赖顺序/环检测；create/update/no-delete；冲突/保留；幂等重放；结果/错误明细 |
| 扩展包 | 正式名 Extension Package；`package_type`（industry/partner/solution）/publisher/namespace/version 校验；复合 manifest component 分类型 apply；managed_properties/upgrade_policy/更新模式；基线升级保留租户覆盖/新增；客户覆盖不回写；旧称“行业包”仅作 industry 子类别名 |
| Document Conversion | 下推/拉单/分拆/合并/过滤/公式/租户覆盖/平台默认回退；edges 数量/追溯一致；无效配置阶段拒绝 |
| 属性/特征字典 | `attribute_dictionary` component 覆盖定义/范围/物料组模板；值表 `*_attribute_values` 与 `attribute_promotion` 不入包；平台/扩展包基线/租户覆盖解析正确；跨租户隔离 |
| 主数据 | 独立 seed 轨；业务键幂等/冲突；不进入 Customizing Package；不覆盖真实主数据 |
| 持续迭代/升级 | 版本不可变/单调/依赖约束；升级预览 predicted_disposition（insert/update/skip/preserve/manual_merge/revert）dry-run 零写入；N-1 兼容/回滚/覆盖保留测试；发布列车/feature flag/opt-in；AI 不得自动执行 revert/delete/apply |
| AI 迭代 | 契约/测试/audit/migration 证据；PR 分层声明；无直接租户/生产 DB 写入；无测试/audit 弱化 |
| 基础设施接线 | topology 校验；扩展包/配置包 manifest 确定性 hash 与 `release_manifest` 规范一致；环境级部署 vs 租户级配置 apply 分离；审批门禁/账本/health/alert/backup/rollback 证据齐全 |
| 单一事实 | component 清单/优先级/predicted_disposition/审批动作/错误码与 owner/enum/schema 无第二份复制；文档只引用 SSOT；漂移有审计守卫（AI-L10） |
| 元数据驱动 | 表/字段/规则目标/导出字段由 `meta/schemas/*.yaml` + `schema_metadata`/`rule_targets`/owner 派生；`doc_flow_rule`/属性/类型字典元数据声明补齐；包管理 UI 由视图元数据派生；无第二份字段/词表/组件清单（AI-L11） |

---

## 9. 决策快照（原开放决策 1-9，2026-12-19 建议定稿）

> 依据前序头部产品研究（Oracle FSM、Salesforce Packages/Push Upgrade/Manageability、Dynamics Managed Solutions Update/Upgrade/Stage、ServiceNow Upgrade Preview、NetSuite Bundle Update/Conflict；SAP Clean Core）。以下为推荐决策，作为 Phase 0 / CD-2..CD-6 / AI-L9 的设计输入；实施落码时如发现反例需走 ADR/变更记录，不得静默偏离。

| # | 决策 | 理由 | 实施影响/验收 |
|---|---|---|---|
| 1 | **逻辑复合 manifest + 发布工具显式拆物理 component/子包，运行时禁止自动拆包**；物理边界至少区分配置基线、`code_extension` artifact、主数据种子模板引用 | 发布时拆分可确定性哈希、依赖/签名/审计/权限清晰；对齐 NetSuite 强制物理分包、Oracle 配置与代码分轨；避免运行时隐式拆包导致账本/回滚不一致 | AI-L6 manifest 支持多 component + 子包清单；构建/发布工具产出确定性物理包；运行时只按清单安装/apply；验收：拆包/漏包/依赖失败 fail-closed |
| 2 | **冲突默认 `preserve/skip`**：租户已覆盖的基线跳过更新，租户新增保留；仅未覆盖基线行更新；双方都改标记 `manual_merge`；`revert`/`replace`/删除必须显式审批+审计，默认不自动删除 | 对齐 ServiceNow skip 定制/预测处置、Dynamics Update 不删、NetSuite Preserve；保护客户化资产 | 升级预览输出 predicted_disposition；默认策略写 manifest/元数据；`revert/delete` 走审批门禁；验收：覆盖保留/租户新增保留/冲突可审阅 |
| 3 | **允许扩展包 manifest 仅引用主数据种子模板**（`seed_code/version/hash/scope`），**种子行不嵌入配置包**；实际应用走独立 L4 seed 作业/审批/账本 | 配置与主数据治理/冲突策略不同；参考 Oracle FSM 限制 setup data、NetSuite 配置 bundle 与主数据分离 | EP manifest 增加 `master_data_seed_refs[]`；配置 apply 不触达主数据；seed 独立 dry-run/幂等/行级错误；验收：reference 可校验、不可内嵌 row、独立账本 |
| 4 | **强制轻量 PR 模板 + 机器可读评估报告**（L0-L3/包改动）：变更层/风险、验收命令、回滚与租户影响、数据影响；AI 生成代码必须附评估报告；纯文档/极低风险可标 `docs-only` 豁免但仍需评审 | 对齐 GitHub Copilot coding agent 的 draft PR/CI/security scan 与 Claude Code verifier-first/PR 评审循环；防止 AI 跨层/越门禁 | PR 模板 + CI/审计脚本检查必填字段；评估报告记录测试/审计/兼容性证据；验收：缺字段/假报告 fail-closed |
| 5 | **包格式 = zip 容器 + 规范化 UTF-8 canonical JSON**（manifest + 每 component payload），**不使用 XML/CSV 作为包格式**（CSV 仅保留 M10c 规则行导入导出）；`package_format_version` + component `schema_version`；同 major 内只做向后兼容的 additive/minor，破坏性变更升 major 并需 N-1 迁移；未知 major 拒绝、未知字段按 JSON Schema 严格校验 | 对齐 Oracle FSM zip 但避免 XML/CSV 双语义；canonical JSON 便于确定性 hash/diff/审计；与仓库 JSON/JSON Schema 生态一致 | 复用 `release_manifest` SHA-256 规范；JSON Schema 由 component registry 派生；验收：roundtrip hash 稳定、major 拒绝、N-1 兼容/迁移测试 |
| 6 | **属性/特征基线采用租户物化基线 + 显式来源标记**：平台行仍 `tenant_id=0`（平台默认）；扩展包基线物化到目标租户行并带 `origin='extension'` + `source_package_code/version` 等 provenance；租户覆盖为 `origin='tenant'`（或既有租户定义）；解析优先级 `platform < extension baseline < tenant override`，同层仍 `item_group > object`；同租户同 code 允许 baseline 与 override 并存、按 origin 解析 | 保持平台全局干净与租户隔离/RLS；支持不同租户安装不同扩展包及升级保留；避免三套全局平台层无法按租户激活 | CD-6 先改 `attribute_definition.yaml`/`attribute_scope.yaml`/`item_group_attributes.yaml` 与 `attribute_scope_service.py`（及值解析复用 `attribute_provider`/`attribute_value_service`）；唯一键含 origin/package 维度；验收：三层层级/覆盖保留/跨租户隔离/解析单测 |
| 7 | **默认拉取（pull）升级**：租户可见配置/大版本默认由租户确认；**push 仅限安全/低风险补丁子集**，需 manifest `push_allowed=true`、组件 managed 策略允许、发布者审批与分批灰度；**默认应用模式 `stage`**（先暂存/校验/迁移再切换）对含代码/schema/迁移依赖的升级，纯配置基线可用 `update` 不删除；`upgrade`（删除新版本不再包含组件）需显式迁移计划+审批；`revert/delete` 需审批；managed 属性默认“基线可覆盖/租户可编辑”，仅结构/安全/代码组件可由发布者锁定 | 对齐 Salesforce push 受限+manageability、Dynamics Update/Upgrade/Stage、ServiceNow 升级预览；ERP 租户配置以安全/可审阅优先 | 扩展包 manifest `upgrade_policy`/`managed_properties`；`release_gate` 扩展审批动作；验收：push 白名单/拉取默认/Stage 暂存切换/恢复/审批审计 |
| 8 | **新增独立 `package_deployments` 账本（含 `package_deployment_components` 子表或结果明细）**，与 `app_deployments`（应用运行时部署）、`release_history.jsonl`（环境级发布）分轨但关联：`package_deployments` 记 `env`/`tenant_id`（nullable，环境级安装可空）/`package_code`/`package_type`/`version`/`package_sha256`/`plan_hash`/`mode`/`status`/`previous_version`/`rollback_ref`/`approval`/`operator`/`code_release_id`/`result`；代码产物环境发布仍写 `release_history`/`app_deployments` 并通过 `code_release_id` 关联 | 包安装（租户配置/扩展包）与 app 运行时部署语义、粒度、保留策略不同；头部产品（ServiceNow update set/process result、Dynamics solution history、Oracle FSM process result）均分开记录；避免把 `app_deployments` 变成多态杂表 | AI-L9/CD-4 建 schema/迁移/幂等键/审计；复用 `release_gate` 审批与 `release_manifest` 校验；验收：环境级 vs 租户级记录可关联、plan_hash 防重放、回滚引用完整 |
| 9 | **component registry 采用代码 owner 模块声明为真源**（如 `meta/core/customizing_package.py`，类比 `rule_targets.py`/`rule_extensions.py`），声明 component kinds/contracts/validators/apply policy/依赖/hooks；**字段与导出清单从 `meta/schemas`+`schema_metadata`+`RULE_TARGETS` 派生**；由 registry **生成 JSON Schema** 校验 manifest；文档/ADR/UI 只引用；`meta/schemas` YAML 只承载需要落库的表/BO schema，不复制第二份 component 定义 | 与仓库 owner 模式一致（`RULE_TARGETS`/owner 常量/审计守卫）；registry 含 callable/安全策略必须由代码 owner 管理，纯 YAML 无法承载；避免文档/YAML/代码三处漂移 | CD-4 建 owner registry + 生成 JSON Schema + `rule_model_audit`/AI-L10/AI-L11 守卫；验收：新增/篡改 component 枚举/字段派生漂移可检出，无第二份清单 |
| 10 | **软件包模块/依赖关系不复用 Item/BOM 主数据模型**：技术包关系唯一真源 = 包注册表与契约 owner（规则包 `rule_package*`、扩展包 manifest + `extension_package_contract`、配置包 component registry + 账本）；`items` / `item_structures(_lines)` 只服务商业 SKU/许可组合（可在软件商品 item 上单向引用 `package_code`，销售 BOM 仅表达计价/许可套件），不参与安装/升级/回滚/依赖解析；统一展示或影响分析只做只读 projection，不写回 BOM | BOM 语义是 `goods` 父项 + 数量/UOM/损耗/替代料/有效期（`item_structure.yaml` R11/R12、`item_structure_line.yaml` R1–R16），与包的 semver 约束/命名空间/发布者托管/哈希/平台兼容/审批回滚/租户安装态语义不兼容；复用会污染物料主数据/订单展开/成本/种子与权限，并形成第二真源（违反 MD-7 复用不平行新建 / 单一事实） | 维持现有包 owner/账本与 `metadata_driven`/`doc_ssot` 守卫；商业 SKU 单向引用仅在销售域落地（遵循 `spec-item-bom-variant-master-data-2026-12-20.md` SS-02/SS-15~SS-17 边界）；验收：包依赖/安装态不写 Item/BOM 表，BOM 不复制发布版本/哈希/审批状态 |

---

## 10. 关联文档

- [ADR-0002 Rule Package / ALM 边界](../adr/ADR-0002-rule-package-alm-boundary.md)
- [ADR-0003 Customizing Package 与 Document Conversion 边界](../adr/ADR-0003-customizing-transport-and-doc-conversion-boundary.md)
- [ADR-0004 分层配置交付与 AI Coding 变更模式（L0-L5）](../adr/ADR-0004-layered-config-delivery-change-mode.md)
- [规则模型演进 Spec §15.15](./spec-rule-model-evolution-2026-12-18.md)
- [M9c 研究 §7（含 Fusion 复核）](./research-m9c-rule-package-alm-value-2026-12-19.md)
- [AI Coding 与多分层交付研究](./research-ai-coding-layered-delivery-2026-12-19.md)
- [长期 TODO L20/L21](../TODO_LONGTERM.md)

---

## 11. 与现有开发/部署/运维基础设施的关联（2026-12-19）

> **SSOT 引用声明**：环境事实/部署编排/审批门禁/回滚/告警/备份的**决策真源**是 [spec-ops-topology-deploy-infra-2026-12-17/spec.md](./spec-ops-topology-deploy-infra-2026-12-17/spec.md) 与 `tools/config/deploy_topology.yaml`；本文只做**分层模型 → 现有基础设施的映射与改造提案**，不重新定义环境事实、阈值、审批变量或回滚流程；本节提出的 topology 新键/门禁动作须同步回 spec-ops/deploy_topology/validate 校验，不另建第二拓扑或第二发布器。
>
> 原则：分层模型不新建一套交付平台；**代码/运行产物走现有环境级发布链路，租户配置/客户化走数据库级 apply 链路，业务数据走独立备份/恢复链路**。每个新能力复用既有 SSOT、门禁、账本与运维入口。

### 11.1 现有基础设施锚点

| 基础设施 | 现状锚点 | 在本模型中的职责 |
|---|---|---|
| 开发/隔离 | git worktree + `scripts/agent_bootstrap.ps1`、`scripts/ports.json`、`scripts/service_manager.py` | AI/开发者隔离开发、测试端口槽、PR 交付 |
| 测试/质量门禁 | `d:\filework\test.py`、`.github/workflows/schema-check.yml`、`rule_model_audit --strict`、`schema_lint` | 分层契约/迁移/owner/审计/兼容性测试；PR 自动检查 |
| 拓扑 SSOT | `tools/config/deploy_topology.yaml` + `tools/lib/deploy_topology.py` + `tools/validate_deploy_topology.py` | 环境/实例/服务/apps_root/路径/健康/DB 后端唯一真源；不硬编码端口/路径 |
| 构建与完整性 | `tools/lib/package_core.py`、`tools/lib/release_manifest.py`（`MANIFEST.sha256`/`release_manifest.json`/PG marker） | 核心与扩展包产物构建/摘要/校验；扩展包应复用同一 SHA-256/清单规范 |
| 发布编排/门禁 | `tools/staging_round.py`（preflight/staging/prod/rollback）、`tools/prod_deploy_orchestrator.py`、`tools/lib/release_gate.py`（`APPROVED_DEPLOY`/`APPROVED_ROLLBACK`/`APPROVED_MIGRATION` + `release_history.jsonl`） | L0/代码产物环境级发布、审批、健康确认、回滚记录 |
| 迁移/DB | `meta/migrations/v*.py`（SQLite/PG）、`meta/core/db_backends.py`、`meta/core/tenancy.py`、RLS 阶段 | L0 schema/数据迁移；租户隔离；配置表落库；DB forward-only 原则 |
| 应用部署账本 | `meta/migrations/v292__app_deployments.py`（`app_id/version/status/package_sha256/plan_hash/previous_version/rollback_ref/env/tenant_id` 等） | 继续承载应用运行时部署；扩展包/租户配置包安装升级按 §9 决策 8 使用独立 `package_deployments` 账本并通过 `code_release_id`/`plan_hash` 关联 |
| 运维 | `scripts/health-check.sh`、`tools/alert_monitor_v0760.py`、`config/monitoring/prometheus.yml`、`tools/lib/backup_ops.py`、`scripts/backup.sh`、`scripts/recover_db.py`、`docs/OPS_MANUAL.md` | 健康/告警/备份/恢复/审计；包升级/配置 apply 后纳入健康与对账 |

### 11.2 分层与基础设施的对应

| 层 | 开发入口 | 构建/产物 | 部署/应用 | 运维/回滚 |
|---|---|---|---|---|
| L0 平台/核心 | worktree + PR + test.py/audit/schema-check | `package_core` + `release_manifest` 生成核心发布包 | `staging_round` preflight → staging → prod（`APPROVED_DEPLOY=1`）；迁移走 `meta/migrations` + `APPROVED_MIGRATION=1`；topology 解析部署路径 | `health-check`/`alert_monitor`/`prometheus`；`release_history.jsonl`；`prod-rollback --to last-good`；DB 走 `backup_ops`/`recover_db`（forward-only） |
| L1 扩展包 EP | 发布者仓库/版本清单；AI 辅助生成 manifest/component | 复用 `release_manifest` 规范生成确定性 zip + `MANIFEST.sha256`；代码扩展产物 + 配置基线 + seed 模板分类型 | 代码扩展产物按 topology `apps_root`（或新增 `extensions_root`）做环境级安装；配置基线通过 L2 Customizing Package 按租户 apply；安装/升级记录写入通用部署账本 | 复用 `release_gate` 增加 package-install/upgrade 审批动作；升级预览/预测处置走服务层；回滚用上一版本快照 + 账本 `rollback_ref`；健康/告警联动 |
| L2 Customizing Package CP | 配置 UI/导出 CLI/服务 API（不构造核心发布包） | 确定性 manifest+payload zip，导出/比较报告可存档 | 服务 API/CLI 按租户 dry-run/compare → 审批 → `RuleConfigPublishService`/配置服务 apply 写租户 DB；不调用 `staging_round` 做配置部署 | apply 结果/审计事件入账本；租户覆盖保留；`revert/delete` 需审批；备份/恢复依赖 DB 备份 |
| L3 开发扩展模块 DEM | 受控扩展注册表 + CI 契约/安全测试 | on-stack 扩展随 L0 构建；side-by-side 扩展产物单独版本化/签名 | on-stack 随核心发布；side-by-side 作为部署单元/服务按 topology 部署；启动用 `bootstrap_extensions` 加载 manifest | 扩展健康进 `/api/v2/rules/health` 与 `health-check`/告警；版本兼容检查 fail-closed；不受租户配置包覆盖 |
| L4 主数据 seed | 独立 seed 模板/导入服务（不走配置包 apply） | seed manifest/模板文件 | 独立 CLI/服务 run/作业，按租户业务键幂等 upsert/冲突报告 | 结果/审计/对账；错误行级报告；不参与 `staging_round` 代码回滚 |
| L5 交易/运行数据 | 无（运行时写入） | 无 | 不部署/不下发 | `backup_ops`/`backup.sh`/`recover_db`/DR；发布回滚不倒退交易数据 |

### 11.3 关键接线规则与改造点

1. **环境级 vs 租户级两平面**：`deploy_topology` 是环境级（staging/prod/实例/服务/apps_root）；L0/L3/L1 的代码产物在环境级部署；L1 配置基线、L2、L4 seed 在租户级 DB/服务 apply。两者通过同一 `plan_hash`/审计关联，但不能把“租户配置 apply”伪装成环境发布。
2. **拓扑扩展**：在 `deploy_topology.yaml`（SSOT）中新增 `packages_root`/`extensions_root`（或明确复用 `apps_root` 下子路径）、包能力开关/存储路径；同步 `validate_deploy_topology.py` 与 `schema-check.yml` 校验，禁止硬编码路径。
3. **清单规范复用**：扩展包/配置包复用 `release_manifest` 的 `MANIFEST.sha256`（LF、排除自身/临时文件）和确定性 hash 约定；`release_manifest.json` 记录 `artifact.manifest_sha256`/version/publisher/package_type；不引入第二套完整性规范。
4. **钱包/账本**（按 §9 决策 8）：
   - 环境级发布继续写 `release_history.jsonl`（`release_gate.RECORD_FIELDS`）；
   - 扩展包/租户配置 apply 使用独立 `package_deployments`（含 component 结果明细），记录 `package_code/package_type/version/package_sha256/plan_hash/tenant_id/env/status/previous_version/rollback_ref/approval/operator/code_release_id`；代码产物发布通过 `code_release_id` 关联 `release_history`/`app_deployments`；
   - 关键字段 `plan_hash`/`package_sha256` 用于防重放/防篡改；`revert/delete` 单独审计。
5. **门禁扩展**：`release_gate` 现有动作 `prod-deploy`/`prod-rollback`/`migrate` 外新增 `package-install`、`package-upgrade`、`config-apply`、`config-revert`、`seed-apply` 的审批环境变量（fail-closed），prod 必须显式审批；`--confirm` 不能替代审批变量；动作及变量名最终以 `release_gate.py` 代码为准。
6. **回滚分层**：
   - 代码/L0：`staging_round prod-rollback --to last-good` + `release_history`；DB forward-only，不承诺自动 DB 回滚；
   - 扩展包/配置：基于版本快照/上一基线 + 审计 + `rollback_ref` 恢复；租户新增/覆盖默认保留，`revert` 需显式审批；
   - 数据：`backup_ops`/`recover_db`/DR，与配置回滚分离。
7. **健康/告警/观测**：`health-check.sh`、`alert_monitor`、`prometheus.yml` 纳入扩展健康（`/api/v2/rules/health.extensions`）、配置包 apply 失败/冲突数/待审阅数、升级预测冲突；升级/回滚后强制健康检查与对账。
8. **CI/门禁**：`schema-check.yml` 扩展示例：package manifest schema/hash 校验、N-1 升级/回滚/覆盖保留测试、`rule_model_audit --strict`；所有测试仍走 `python d:\filework\test.py` 唯一入口，禁直接 pytest。

### 11.4 端到端链路示意

```text
AI/开发者 worktree/PR
  → test.py + schema lint + rule_model_audit --strict + CI schema-check
  → L0/L3/L1 代码产物：package_core/build → release_manifest(MANIFEST.sha256)
  → staging_round preflight → staging deploy → topology health/alert
  → release_gate 审批 → prod deploy → release_history.jsonl

L2 Customizing / L1 配置基线 / L4 seed（独立轨）
  → 导出/模板 manifest（复用 release_manifest 约定）
  → dry-run/compare（零写入，predicted_disposition）
  → release_gate 审批（config-apply / seed-apply）
  → 租户 DB apply（服务层 owner 校验/审计）
  → 账本/plan_hash/结果/健康/告警；回滚按快照+审计
```

---

## 12. 单一事实审视（SSOT Audit，2026-12-19）

### 12.1 审视结论

本方案在多轮研究中出现了**清单复制与目标/现状混写**风险，本次收敛为：

1. **文档 SSOT**：术语命名（EP/CP/DEM）、component 封闭集合/契约/依赖顺序、优先级链目标、`predicted_disposition` 枚举、扩展包模型、**设计决策快照（§9）**、SSOT 矩阵（§12）与元数据驱动要求（§13）及 AI-L/CD 任务，以**本文 §3 / §6.1 / §7 / §9 / §11 / §12 / §13** 为唯一文档真源；ADR-0003 只保留决策边界，`spec-rule-model-evolution §15.15` 只保留规则模型域摘要，TODO 只保留链接与状态，研究文档只存证据；
2. **代码 owner 优先**：一旦 CD-4/CD-6/AI-L10 落码，component kinds/错误码/枚举/动作必须以代码 owner 模块为唯一真源，文档改为引用；
3. **目标 ≠ 现状**：三维优先级（平台默认 < 扩展包基线 < 租户覆盖）是**目标模型**；截至 2026-12-20，属性域已按 CD-6 落三层实现（`meta/core/attribute_origin.py` 唯一持有 origin 枚举/层级分/provenance 字段集合，`attribute_scope_service.py` 按层优先且同层 `item_group > object`，三张属性 schema + `v626` 落 `origin`/`source_package_code`/`source_package_version`）；`doc_flow_rule` 已按 CD-3 迁入 `meta/schemas/doc_flow_rule.yaml` 并支持平台默认（`tenant_id=0`）+ 租户覆盖（`v621`）；其余 owner（如 `rule_customizations`）按各自 CD 收口。新增能力仍须显式区分目标/现状，不得仅靠文档宣称；
4. **基础设施不重叠**：环境/发布/门禁/回滚/告警/备份的决策真源是 spec-ops 与 `deploy_topology.yaml`；本文 §11 只做映射与改造提案，新增 topology 键/门禁动作必须先改 spec-ops + 加载器/校验器/`release_gate.py`，不新建第二套部署实现。

### 12.2 SSOT 矩阵

| 事实域 | 唯一真源（当前） | 文档消费者 | 约束 |
|---|---|---|---|
| 分层/术语 EP/CP/DEM、`package_type` | 本文 §3.1、§3.4 + 代码 owner `meta/core/customizing_package.py` / `meta/core/extension_package_contract.py`（契约前置已落 2026-12-19） | ADR-0003、§15.15、TODO、研究文档 | 消费文档只引用不复制第二份枚举/定义；运行时常量以代码 owner 为准 |
| component 封闭集合/契约/依赖顺序 | 本文 §3.2、§3.3 | ADR-0003、§15.15、TODO | 新增/修改先改本文并同步 owner/审计（AI-L10）；其他文档不得维护独立完整清单 |
| 优先级链（平台默认 < 扩展包基线 < 租户覆盖） | 本文 §2/§3（目标模型）＋ §9 决策 6（属性基线实现方式） | ADR-0003 D1、§15.15.2 6.1、研究 §7 | 标注“目标”；CD-6 已将属性范围/定义解析改为三层（`attribute_origin.py` + `attribute_scope_service.py`），其余 owner（如 `rule_customizations`）按各自 CD 改造收口 |
| `predicted_disposition` 枚举/升级预览语义 | 本文 §6.1 + 代码 owner `meta/core/upgrade_preview_contract.py`（AI-L7 契约前置已落 2026-12-19） | 研究 §7.2、AI-L7 | 唯一取值集合；代码 owner 已由审计校验，文档只引用 |
| 规则模型枚举/动作/错误码 | `rule_decisions.py`、`rule_action_matrix.py`、`rule_package.py`、`rule_extensions.py`、`rule_custom_fields.py`、`rule_field_policy_contract.py` | 本文、§15.15、审计 | 文档不得复制第二套词表/动作矩阵/错误码；遵循 `rule_model_audit --strict` |
| Schema/表/字段/租户归属 | `meta/schemas/*.yaml` + `sync_schema` + generated SQL/PG snapshot + `tenancy.py` | 本文方案提案、迁移 | 任何新表/加列/`tenant_id` 变更必须走 schema YAML + 迁移 + 生成 SQL + 审计；本文清单不是 schema 真源 |
| 属性/特征字典 schema/解析 | `attribute_definition.yaml`、`attribute_scope.yaml`、`item_group_attributes.yaml`、`batch_attribute_values.yaml`、`item_attribute_values.yaml`、`party_attribute_values.yaml` + `attribute_scope_service.py` / `attribute_value_service.py` / `attribute_promotion_service.py`；**来源/层级/provenance 枚举唯一 owner：`meta/core/attribute_origin.py`**（schema 只存编码，v626 落列/索引） | 本文 `attribute_dictionary` component（CD-6） | 复用既有解析/校验/提升 owner，不建第二套属性解析/优先级引擎；值表与提升不入包；schema 字段定义以 YAML 为准、来源枚举以 `attribute_origin.py` 为准 |
| `doc_flow_rule` schema/owner | `meta/schemas/doc_flow_rule.yaml`（CD-3 已迁入：平台默认 `tenant_id=0` + 租户覆盖）、`meta/core/doc_flow_rule_store.py`、`meta/core/doc_conversion_contract.py`、`doc_flow_derive_engine.py` / `doc_flow_service.py` / `doc_flow_lookup_store.py` | 本文 `doc_conversion`（CD-3）、ADR-0003 D4 | CD-3 已于 2026-12-19 落码（`v621` + 契约测试）；`doc_conversion` 包适配按 CD-4 门禁接线，不复制 DDL 列清单 |
| 环境/拓扑/实例 | `tools/config/deploy_topology.yaml` + `tools/lib/deploy_topology.py`（唯一加载器） | 本文 §11、ops 脚本、CI | 唯一真源；本文 §11 只映射与提案，禁止第二拓扑/硬编码路径 |
| 部署/回滚/告警/备份决策与阈值 | `docs/specs/spec-ops-topology-deploy-infra-2026-12-17/spec.md` | 本文 §11、OPS_MANUAL/DEPLOYMENT_STANDARDS | 本文不重定义环境/阈值/审批语义；变更先改 spec-ops |
| 审批动作/环境变量/发布记录字段 | `tools/lib/release_gate.py`（`APPROVAL_ENV_VARS`/`RECORD_FIELDS`） | 本文 §11、staging_round | 新动作/字段先改代码与测试，文档只引用；`--confirm` 不替代审批变量 |
| 产物完整性 | `tools/lib/release_manifest.py`（`MANIFEST.sha256`/`release_manifest.json`） | 本文 §11、package_core | 扩展包/配置包复用同一规范，不引入第二套 hash/清单 |
| 部署账本 | `meta/migrations/v292__app_deployments.py`（应用运行时）＋ `release_history.jsonl`（环境级）＋ `package_deployments`（`v624` DDL、YAML `package_deployments.yaml`、字段/状态校验 owner `tools/lib/package_delivery_contract.py`）、`seed_deployments`（`v629` DDL、YAML `seed_deployments.yaml`、owner `meta/core/master_data_seed_contract.py`）、`extension_package_installations`（`v630` DDL、YAML `extension_package_installations.yaml`、词表/字段 owner `meta/core/extension_package_contract.py`）、`feature_flag_overrides`（`v631` DDL、YAML `feature_flag_overrides.yaml`、词表/字段 owner `meta/core/release_train_contract.py`）；运行期表全部登记 `schema_generator.RUNTIME_MANAGED_TABLES` | 本文 §11、AI-L9 | 包安装/租户配置/种子/安装态按各自账本/表分工，`package_deployments` 通过 `code_release_id`/`plan_hash` 关联环境发布，安装态通过 `source_deployment_id` 关联账本；不得双账本无关联；契约↔schema 漂移由 `metadata_driven` 守卫 |
| 扩展包安装态/生命周期词表 | `meta/core/extension_package_contract.py`（`INSTALLATION_TABLE`/`STATUSES`/`FIELDS`/`KEY_FIELDS`、生命周期/托管/push 词表）＋ `meta/schemas/extension_package_installations.yaml`（`v630`） | 本文 §14.5、runbook §3、API/服务/测试 | 字段清单与业务键以 schema YAML 为准，状态/类型词表以代码 owner 为准，schema 不写 `enum_values`；`metadata_driven` 守卫校验字段/默认值/业务键/`RUNTIME_MANAGED_TABLES` 登记 |
| 发布列车/feature flag/弃用窗口 | `meta/core/release_train_contract.py`（核心版本兼容/N-1 矩阵/`MIGRATION_PHASES`/`RELEASE_FEATURE_FLAGS`/弃用窗口字段）＋ `meta/core/feature_flags.py`（解析入口）＋ `meta/services/release_flag_service.py`（覆盖表读写）＋ `meta/schemas/feature_flag_overrides.yaml`（`v631`）；平台版本唯一真源仍为 `meta.core.app_dependency.get_platform_version` | 本文 §14.6、runbook §4/§5 | 词表只在 `release_train_contract.py` 声明，schema 不写 `enum_values`，feature flag 默认关闭/fail-closed，不存/不求值脚本或公式；`metadata_driven` 守卫校验 schema/默认值/运行表登记与默认关闭 |
| 包交付/种子运维探针与恢复校验 | `tools/lib/package_delivery_ops.py`（只读健康摘要/告警事件映射/备份覆盖清单/恢复账本校验）＋ `scripts/recover_db.py`（演练报告 `checks.ledger_tables`）＋ `meta/api/rule_center_api.py`（健康接口 `package_delivery` 段） | 本文 §14.7、runbook §6 | 表名/必填字段从各账本 owner 契约导入，不复制第二份清单；告警形状复用 backup_ops 既有结构、不新造阈值；不返回 payload 字段；恢复后账本幂等/`plan_hash` 冲突行为有测试 |
| 软件包模块关系与 Item/BOM 边界 | 技术依赖唯一真源：`meta/core/rule_package.py`（规则包/依赖）、`meta/core/extension_package_contract.py`（扩展包复合关系与安装态）；商业 SKU/许可组合：`items`（软件商品/服务）+ 可选销售 `item_structures` 单向引用 `package_code`；Item/BOM 本体边界见 `spec-item-bom-variant-master-data-2026-12-20.md` SS-02/SS-15~SS-17 | 本文 §9 决策 10、§3、§14.12 | 包依赖/组件/安装/回滚不写 Item/BOM；BOM 不复制包版本/哈希/审批/安装态；跨域只允许只读 projection 或商业层单向引用（MD-7） |
| 测试/CI 门禁 | `d:\filework\test.py`、`.github/workflows/schema-check.yml`、`rule_model_audit`、`meta/tools/layer_acceptance.py`、`tools/tests/test_package_delivery_contract.py`（已入 CI 守卫） | 本文验收矩阵 | 新测试注册到统一入口；禁直接 pytest；不弱化断言/审计；`layer_acceptance` 为统一分层验收入口 |

### 12.3 本次发现的漂移/冲突与处理

| # | 发现问题 | 处理 |
|---|---|---|
| 1 | component 清单/优先级/`predicted_disposition` 在本文、ADR-0003、§15.15、TODO、研究文档多处复制，易漂移 | 本文为文档 SSOT；ADR/§15.15/TODO 加引用声明并裁剪重复清单；AI-L10 守卫已落码（`rule_model_audit --checks doc_ssot`，`SSOT_*` 码） |
| 2 | 3 级优先级被通用化描述，但现有属性四档解析与 `doc_flow_rule` 平台表仅 2 级/无租户 | 明确为目标模型；§9 决策 6/7 已定稿实现方式；CD-2/CD-3/CD-6 必须落 schema/owner 改造与测试；不建第二解析引擎 |
| 3 | `doc_flow_rule` 不在 `meta/schemas/*.yaml`，由 `doc_flow_rule_store.py` 平台 DDL 管理，且 `app.yaml` 管理能力/`status` 运行态分离 | SSOT 矩阵标出真实 owner；CD-3 先定 schema 迁移/租户方案，保留 status 生命周期分离原则 |
| 4 | §11 与 spec-ops/部署手册存在职责重叠（拓扑、审批、回滚、备份） | §11 顶部加 SSOT 引用声明；新增 topology 键/门禁动作必须同步 spec-ops + 加载器/校验器/`release_gate.py`；审批动作补充 `seed-apply` 与链路图对齐 |
| 5 | `attribute_dictionary` 若自建解析/优先级会与现有 `attribute_scope_service.py` 冲突 | 按 §9 决策 6 落租户物化基线 + `origin`/`source_package` provenance；CD-6 复用现有 scope/value/promotion owner；component 仅覆盖 definitions/scopes/item_group templates；值表/提升排除 |
| 6 | “Customizing Package”与 M9c “Rule Package”概念可能双信封/双表 | 明确 CP 是通用信封，Rule Package 是 `rule_model` component 的领域发布语义；`rule_package.py` 保持 owner；CD-4/CD-5 复用通用信封，不建平行包体系 |
| 7 | “扩展包/`.bip`/开发扩展模块”命名与物理产物可能混淆 | §3.1 明确 EP 复合交付、`.bip`/apps 仍为 L0 应用元数据交付、L3 为 DEM 模块不叫包；扩展包只引用 `code_extension` artifact；复用 `package_core`/账本 |
| 8 | 测试/验证脚本若另起入口会破坏铁律与门禁 | 本文验收矩阵统一指向 `d:\filework\test.py`、schema-check、`rule_model_audit`；AI-L10 可扩展既有审计/文档 lint，不新建 runner |

### 12.4 固化规则（后续修改必须遵守）

1. **不复制枚举/清单**：component 集合、`package_type`、`predicted_disposition`、审批动作、错误码、owner 词表只在一个真源定义，其他文档只链接；
2. **目标/现状显式标注**：涉及尚未落码的表/租户维度/优先级，必须写“目标/待 CD-x”，不得写成已存在能力；
3. **改 schema 走 owner 链**：`meta/schemas/*.yaml` → 生成 SQL/PG snapshot → 迁移 → audit；`doc_flow_rule` 等 owner DDL 表需同步 owner 模块与测试；
4. **改基础设施走既有 SSOT**：拓扑改 `deploy_topology.yaml` + validator；门禁改 `release_gate.py` + 测试；产物完整性改 `release_manifest.py`；不新建第二加载器/打包器/回滚器；
5. **研究/ADR/spec 职责分离**：research 只给证据；ADR 只记决策边界；本文为整合方案与任务；`§15.15`/TODO 只做摘要/引用；冲突优先级：**代码 owner > ADR > 本文 > 派生摘要 > 研究**；
6. **漂移守卫**：AI-L10 落码前，评审必须检查上述矩阵；落码后由审计/测试 fail-closed。

### 12.5 后续任务（Phase 0 部分已落码）

- **AI-L10（Phase 0 已落码）**：`rule_model_audit --checks doc_ssot` 检查消费文档不得复制 component 清单/`predicted_disposition`/审批环境变量，生产代码不得另建第二份 component 清单，并校验 spec/release_gate owner 引用（`SSOT_*` 错误码）；
- **CD-4/CD-6（已完成 2026-12-20）**：component kinds/契约/属性字典适配已从文档迁移到代码 owner；**CD-6a/CD-6b 已完成 2026-12-20**（属性值层回退见 §14.1；scope/物料组稳定业务引用 + `v628` 迁移见 §14.2）；**CD-6c 守卫补强已完成 2026-12-20**（`attribute_origin` ↔ 三表 provenance/业务键/无重复枚举、`package_delivery_contract` ↔ `package_deployments.yaml`、component kind ↔ 运行时适配器、adapter 字段派生检查，见 §14.10）；
- **CD-3（已完成 2026-12-19）**：`doc_flow_rule` 租户级方案已形成 schema/owner 决策与迁移测试（`v621`），保留 `status` 运行态与能力声明分离；
- **AI-L9（契约/账本 DDL 已完成；运维联动 AI-L9r 已完成 2026-12-20）**：拓扑扩展、账本选择、门禁动作按 spec-ops/`release_gate.py`/`deploy_topology.yaml` 既有 SSOT 实施并补测试；`package_delivery_ops.py` 与 `recover_db --drill` 已接只读健康/告警映射/备份覆盖/恢复账本校验（`tools/tests/test_package_delivery_ops.py` 并已登记 CI）；AI-L6r/AI-L8/AI-L9r 均已完成并登记 SSOT 矩阵。
- **AI-L6r/AI-L8/AI-L9r（均已完成 2026-12-20）**：扩展包安装态/升级/回滚/push 白名单（v630）、发布列车/feature flag/回滚 runbook（v631）、包交付健康/告警/备份恢复联动分别落码；新增运行时表/owner 已纳入 `metadata_driven` 漂移守卫（字段/业务键/默认值/无重复枚举/`RUNTIME_MANAGED_TABLES` 登记/feature flag 默认关闭）。

---

## 13. 元数据模型驱动审视（2026-12-19）

### 13.1 审视口径

依据仓库既有元数据模型原则（同类先例：`rule_targets.py`、`schema_metadata.business_value_fields`、`decision_meta`、`rule_model_audit`、`schema_lint`、`layering_baseline.json`）：

1. **表/字段/类型/租户归属**的唯一真源是 `meta/schemas/*.yaml` + `schema_generator.py`/`sync_schema` + `schema_metadata.py`；DDL/字段能力/导出字段由 schema 元数据派生，禁止在服务/前端/包适配器/文档里复制第二份字段清单；
2. **可编辑规则目标**的唯一真源是 `meta/core/rule_targets.py` 的 `RULE_TARGETS`（`source/table/key_fields/value_fields/required/aggregate`）；聚合目标的 `value_fields` 已由 `schema_metadata.business_value_fields` 派生；前端不得维护 `source → 目标表` 第二映射；
3. **语义词表/枚举/错误码/动作矩阵**由现有 owner 模块唯一持有（`rule_decisions` / `rule_action_matrix` / `rule_predicate` / `rule_fact_catalog` / `rule_custom_fields` / `rule_extensions` / `rule_field_policy_contract`），由 `rule_model_audit` 做 owner 契约守卫；schema 不得为 owner 动态枚举写第二份 `enum_values`；
4. **UI/租户配置视图**由元数据驱动（`rule_center_view.yaml` 页签/字段、`decision_meta.customization` 轴/列/标签、`rule_catalog_service`），不硬编码；
5. **环境/层归属**分别由 `deploy_topology.yaml` 与 `meta/tests/layering_baseline.json` 声明，不另建常量表。

### 13.2 现有元数据锚点

| 元数据域 | 唯一真源 | 本方案应如何消费 |
|---|---|---|
| 表/字段/类型/租户 | `meta/schemas/*.yaml`、`schema_metadata.py`、`schema_generator.py`、`sync_schema`、`tenancy.py`、`schema_lint` | 包/配置 component 的字段、必填、类型、租户范围从 schema 元数据派生；新表/租户列先改 YAML+迁移+生成 SQL+audit |
| 规则可编辑目标 | `meta/core/rule_targets.py` `RULE_TARGETS`（含聚合子表契约、schema 派生 `value_fields`） | `rule_model` / `control_parameter_value` / `line_type_assignment` 等 component 直接消费 `RULE_TARGETS` 与 owner 服务；不维护第二目标/字段映射 |
| 规则语义 owner | `rule_decisions.py`、`rule_action_matrix.py`、`rule_predicate.py`、`rule_fact_catalog.py`、`rule_custom_fields.py`、`rule_extensions.py`、`rule_field_policy_contract.py`、`rule_model_audit` | 包校验/词表/动作/扩展契约调用 owner；文档只引用；不写第二清单 |
| 属性/特征字典 | `attribute_definition.yaml`、`attribute_scope.yaml`、`item_group_attributes.yaml`、值表 schemas；`attribute_scope_service.py`、`attribute_value_service.py`、`attribute_promotion_service.py`、`attribute_provider.py`、**`attribute_origin.py`（origin 三层枚举/层级分/provenance 字段唯一 owner）** | `attribute_dictionary` component 复用现有定义/解析/校验 owner；schema 只存编码；值表与 `attribute_promotion` 排除；CD-6 已改元数据与解析 owner（v626） |
| `doc_flow_rule` | `meta/schemas/doc_flow_rule.yaml`（CD-3 已迁入，平台默认 `tenant_id=0` + 租户覆盖）、`meta/core/doc_flow_rule_store.py`、`meta/core/doc_conversion_contract.py`、`doc_flow_derive_engine.py`、`doc_flow_service.py`、`app.yaml` 能力声明 | CD-3 已完成（2026-12-19）：schema/校验/租户覆盖/发布契约已落；包 `doc_conversion` 适配按 CD-4 门禁接线；保留“`app.yaml` 能力 vs `status` 运行态”分离 |
| 视图/UI | `rule_center_view.yaml`、`decision_meta`、`rule_catalog_service` | 未来包管理/自定义字段/影响分析 UI 由元数据派生页签/列/动作/权限，不硬编码 |
| 环境/拓扑 | `deploy_topology.yaml` + `deploy_topology.py` | §11 的 `packages_root`/`extensions_root` 等先落该文件与校验器 |
| 层/域归属 | `meta/tests/layering_baseline.json`、`AGENTS.md` 分层守卫 | 新包/校验/部署 API 服务归层归域按 baseline 声明并跑 layering 契约测试 |

### 13.3 本次审视发现（按风险）

| # | 发现 | 判定 | 必须动作 |
|---|---|---|---|
| 1 | component 集合/manifest 字段/优先级/`predicted_disposition` 目前仅存在于文档，尚无 owner 元数据中心 | **契约前置已于 2026-12-19 清零**：`customizing_package.component_registry()` + 派生 JSON Schema + `extension_package_contract.extension_manifest_json_schema()` 已落；`upgrade_preview_contract.py` 唯一持有预测处置/优先级 | CD-4/AI-L7 运行时继续消费该 owner；文档改为引用；AI-L10/AI-L11 已加组件清单/SSOT 守卫，运行时接线不再新建第二份清单 |
| 2 | `RULE_TARGETS` 中部分目标（`control_parameter_value`、`line_type_assignment`、`contract_clause_rule`）仍是手写 `key_fields/value_fields` 元组，未全部走 schema 派生；只有决策表/命名决策/变体走了 `business_value_fields` | **已于 2026-12-19 切到 schema 派生**：schema top-level `semantics.rule_target.key_fields` + 字段 `primary_key/audit_field` 元数据派生 key/value/required（`schema_metadata.derive_rule_target_fields`） | 包适配器统一消费 `RULE_TARGETS` + owner 读取接口；禁止第三套字段清单；`rule_model_audit` 守卫 `METADATA_RULE_TARGET_NOT_DERIVED` |
| 3 | `doc_flow_rule` 由 `doc_flow_rule_store.py` DDL 建表并 upsert `app.yaml` 能力，不在 `meta/schemas/*.yaml`；当前平台库无 `tenant_id` | **CD-3 已于 2026-12-19 清零**：`meta/schemas/doc_flow_rule.yaml` 声明 + `v621` 租户覆盖 + `doc_conversion_contract.py` 校验/发布；hook 解析到 `rule_extensions` 注册项 | 后续包 `doc_conversion` component 只消费 schema/store/contract owner；不得把 DDL 列复制到包适配器 |
| 4 | 属性/特征字典已有完整 schema/解析 owner，但此前仅平台/租户两层、`attribute_scopes` 为四档；扩展包基线层尚无元数据字段 | **已于 2026-12-20 清零（CD-6）**：`attribute_origin.py` 声明三层枚举/层级分/provenance 字段唯一 owner；三张 schema + `generated_schema*.sql` + `v626`（SQLite/PG）补 `origin`/`source_package_code`/`source_package_version` 与含 origin/package 的业务键/唯一索引；`attribute_scope_service.py` 三层优先且同层 item_group>object；值表/`attribute_promotion` 不入包 | `attribute_dictionary` component 仅派生 definitions/scopes/item_group 模板；不建第二解析引擎；CD-6a/CD-6b（值层兼容/跨实例引用）见 §14.1/§14.2；守卫补强见 CD-6c §14.10 |
| 5 | `type_definitions` 租户级改造若只加 SQL 列，不同步 schema YAML/视图/`tenancy` 派生/缓存，会产生第二真源 | **迁移风险** | CD-2 同步 YAML schema、tenancy 声明、唯一键/索引、视图、resolver 缓存失效、种子/权限与 audit；`tenancy.py` 相关集合优先由 YAML 派生，禁止手写第二表清单 |
| 6 | 包导出字段/列清单若在 adapter/前端/文档硬编码，会与 schema 漂移 | **高风险重复**；CD-4/CD-6 适配器已按 `export_fields` 派生（`_export_row`/`_apply_*_row` 从 `cp.component_spec` 取字段），`metadata_driven` 已守 registry↔schema；**CD-6c 已于 2026-12-20 补 adapter 字段派生/硬编码字段清单/组件↔适配器方法齐全性守卫**（并据此清理 `doc_conversion` JSON 字段清单与 `attribute_scope` 键字段硬编码） | 保持 `export_fields/value_fields` 从 schema/`RULE_TARGETS` 派生；排除字段显式元数据声明并测试；adapter 不复制字段清单 |
| 7 | 未来包管理/导入导出 UI 若手写页签/列/动作，会与 `rule_center_view.yaml`/权限/owner 动作漂移 | **中风险** | 新 UI 页面/页签/列/动作/权限从 `rule_center_view.yaml`、component registry、`rule_action_matrix`/权限常量派生；不新增硬编码列表；现有 `RuleCenterPage`/`RuleOpsPanel` 模式复用；CD-4 最小页签已登记 TAB_KINDS/`rule_center_view.yaml`，其内部列/筛选为定制面板，升级预览 UI 按 §14.3 继续只消费 plan 响应 |
| 8 | 包/升级/冲突枚举若在 schema 写第二份 `enum_values` 或散落文档，会重演 owner 动态枚举漂移 | **高风险词表重复**；CD-6 `origin`/`source_package_code/version` 由 `attribute_origin.py` 唯一声明、三张 schema 未写 `enum_values`；`package_deployments.status`/`package_type` 描述只引用 `package_delivery_contract.py` owner；**CD-6c 已于 2026-12-20 扩 owner 枚举/字段漂移守卫**（覆盖 `attribute_origin`、`package_delivery_contract` ↔ schema） | component kind/apply policy/upgrade mode/`predicted_disposition`/package_type 等由 owner 元数据定义；schema 只存编码/引用，不写第二份 enum_values；守卫由 `rule_model_audit --checks metadata_driven` 持续校验 |

### 13.4 落到任务的验收要求

- **CD-4**：按 §9 决策 9 先落 owner component registry 元数据（含 `component_kind`、目标 schema/`RULE_TARGETS` 引用、key/export fields 派生、apply policy、依赖、exclude fields、validator/owner 引用）+ 生成 JSON Schema；按 §9 决策 5 输出 zip + canonical JSON + `MANIFEST.sha256`；manifest/导出物由 registry 生成；种子 component 适配器 `plan_seed_component_import` 委托 L4 seed 契约做零写入 dry-run（默认 preserve/skip、不删除）；补 `export_fields` 不硬编码测试与 owner 审计；
- **CD-3**：`doc_flow_rule` 元数据 schema/声明（租户级、字段/索引/唯一、能力/状态分离、hook 引用扩展注册表）先于 `doc_conversion` component；补迁移/校验/包导出字段派生测试；
- **CD-2/CD-6**：`type_definitions` 与 `attribute_dictionary` 走 YAML schema/tenancy/owner 解析改造；CD-6 按 §9 决策 6 加 origin/source_package provenance 与解析规则；`origin`/layer 等枚举由 owner 元数据定义、schema 只存编码；属性值/提升仍排除；不新建第二优先级引擎；
- **AI-L10/AI-L11（Phase 0 已落码；CD-6c 已于 2026-12-20 补齐）**：`rule_model_audit` 新增 `doc_ssot`（重复清单/审批 owner 漂移）与 `metadata_driven`（`RULE_TARGETS` 字段必须命中 schema 元数据字段或 `db_column`、必需字典 schema 存在、`doc_flow_rule` 已知债务登记、component registry export_fields ↔ schema 派生、`attribute_origin` ↔ 三表 provenance/业务键/唯一索引/无 enum_values、`package_delivery_contract` ↔ `package_deployments.yaml`、component kind ↔ 运行时适配器方法、adapter 字段派生/硬编码字段清单守卫）检查；
- **UI**：包管理/自定义字段/影响分析等新增界面使用视图元数据与权限元数据，不硬编码 tab/列/动作。

### 13.5 结论

- 本方案方向与仓库“元数据模型驱动”一致（schema YAML + owner 模块 + 派生视图 + 审计守卫）；Phase 0–2 已落码，Phase 3 中 CD-4/CD-5/CD-6 运行时与 UI 最小页签、AI-L4r 种子运行时、AI-L6r 扩展包完整安装升级回滚、AI-L8 发布列车/feature flag/回滚手册与 AI-L9r health/alert/backup 联动均已完成（2026-12-20）；剩余项为受控未排期的 M9c-1/2（TODO 21.1/21.2）及 §13.5 属性值层遗留风险；
- 2026-12-19 已清零三项主要债务：**`doc_flow_rule` schema/租户覆盖（CD-3）**、**component registry/manifest owner（CD-4 契约前置）**、**`RULE_TARGETS` 遗留目标 schema 派生（`semantics.rule_target`）**；2026-12-20 CD-4/CD-5/CD-6 运行时切片已收口（7 类 component 适配器 + 属性三层 provenance 解析），AI-L4r/AI-L6r/AI-L8/AI-L9r 已落码并纳入 `metadata_driven` 漂移守卫；
- Phase 0 已落码 AI-L0（ADR-0004）/ AI-L2（`meta/tools/layer_acceptance.py`）/ AI-L1、AI-L10、AI-L11（`rule_model_audit` 的 `layered_delivery`、`doc_ssot`、`metadata_driven` 检查及正负向测试）；CD-3/CD-4/CD-6 均已按上述要求扩展并跑统一测试/审计；
- 属性字典遗留风险（CD-6）：**已于 2026-12-20 清零**：CD-6a 值层回退由 `meta/core/attribute_provider.py` 实现——生效定义 id 优先、同 code 降层回退、写路径不重键历史值、停用/提升语义不变（`test_attribute_layered_origin.py::test_provider_value_falls_back_across_definition_layers`）；CD-6b 以稳定业务编码 `attribute_code`/`item_group_code`（`v628`）完成跨实例重映射、旧包兼容与未知编码 fail-closed（`test_rule_package_delivery_service.py` 跨实例双库 roundtrip、未知编码零写入、旧包 `legacy_reference` 用例）；无剩余遗留风险。

---

## 14. 补齐方案与细化任务（2026-12-20 审查后追加）

> 本节把 2026-12-20 整体审查发现的遗漏/边界固化为可执行方案与任务；原则不变：
> 不建第二解析引擎、不把主数据/值表/提升记录/运行数据塞进配置包、不绕过统一测试与 `rule_model_audit --strict`。
> 优先级：P0 = CD-6a/CD-6b（数据正确性与跨实例可移植性）；P1 = CD-4u 升级预览 UI、AI-L4r 主数据种子运行时；
> P2 = AI-L6r 扩展包完整运行时、AI-L8 发布列车、AI-L9r 运维联动（P0/P1/P2 均已于 2026-12-20 完成）。M9c-1/2（TODO 21.1/21.2）仍受控未排期，不因本节自动解锁。

### 14.1 CD-6a：属性值层兼容（层切换后旧层值可读）

**问题**：`meta/core/attribute_provider.py::_load` 目前只接受 `row.attribute_id == 生效定义 id` 的值行；
当同 code 新增扩展包基线或租户覆盖定义行后，生效定义 id 变化，旧层（平台/基线/租户）已写入的值会"消失"。
`attribute_value_service` 始终按生效定义 id 写入，因此需要读路径兼容，而不是新建值表/第二解析引擎。

**方案（复用 `attribute_provider` 单一读 owner）**：
1. `_load_definitions` 继续按 `platform < extension < tenant` 选出生效定义；**新增** `_code_definition_ids(tenant, codes)`
   返回每个 code 在当前租户可见（`tenant_id IN (0, tenant)`、`status='active'`）下的定义行集合，按
   `(origin 层级, id)` 降序：`[生效 def id, 次高层 def id, ..., 平台 def id]`。
2. `_load` 校验值行 `attribute_id` 时，允许命中上述同 code 定义 id 集合；同一对象同一 code 选取第一条值行的优先级为：
   `生效定义 id > 次高层定义 id > ... > 平台定义 id`（即先按定义层序，再沿用现有 `seq/id` 顺序；多值按所选定义层保持原有
   seq 顺序，不跨层混合拼接）。`definition_id`/`definition_version` 返回值仍为**生效定义**的值，不改变既有 API 形状。
3. 写路径不变：`attribute_value_service`/`attribute_promotion_service` 仍只解析并写入生效定义 id；不自动重键历史值、
   不改写值表行归属（避免破坏审计与历史追溯）。
4. 停用语义不变：若生效定义行 `status != active`，维持现有"上层显式停用遮蔽下层"的行为（不因回退而绕过停用）。
5. 提升（promotion）仍以物理字段为唯一 owner；已提升属性的值读取继续走 `_load_promoted`，不得因本回退绕过提升优先级。

**涉及文件**：`meta/core/attribute_provider.py`、`meta/core/attribute_value_service.py`（仅回归验证）、
`meta/tests/service/attribute/test_attribute_provider.py`、`meta/tests/service/attribute/test_attribute_layered_origin.py`。

**状态**：已完成（2026-12-20）：`AttributeProvider._layer_definition_ids` + `_load` 层优先回退已落，
`test_attribute_layered_origin.py` 新增 `test_provider_value_falls_back_across_definition_layers`
（8 passed），`test_attribute_provider.py`（17 passed）回归通过。

**验收用例（必须自动化）**：
- 平台定义 id=1 写入值 → 安装扩展基线（新定义 id=2）→ 读取返回原值且 `definition_id=2`、`definition_version=新 revision`；
- 再建租户覆盖定义 id=3 → 若覆盖层已有值取覆盖值；无覆盖值时可读回落基线/平台旧值；写入始终落 id=3；
- 多值 seq 在同层保序、不把多层值混拼；停用上层定义后按现有语义返回无值/停用结果；
- 跨租户隔离：租户 A 的值行不得被租户 B 读取；promotion 测试不回归；
- 回归命令：`python d:\filework\test.py --file meta\tests\service\attribute\test_attribute_provider.py` 与 `test_attribute_layered_origin.py`。

### 14.2 CD-6b：scope / 物料组模板跨实例稳定引用

**问题**：`attribute_dictionary` 包载荷中 `attribute_scope.attribute_id`、`item_group_attributes.item_group_id`
是源租户/源库的数值主键；同库跨租户因源行仍存在可工作，但跨安装/跨环境 CP 分发时目标库 id 不存在，适配器
报引用不存在（或回灌到错误对象）。需要稳定业务编码 + 旧包兼容。

**方案**：
1. **schema/迁移**（新迁移 `v628__attribute_dictionary_stable_refs.py`，SQLite/PG 双通道；**注**：原计划
   `v627` 已被并发会话 `v627__asset_master_data.py` 占用，本任务顺延至 `v628`，AI-L4r 种子迁移顺延 `v629`）：
   - `attribute_scope` 补 `attribute_code VARCHAR(60) NOT NULL DEFAULT ''`（导出字段），
     回填：按 `attribute_id` 关联 `attribute_definitions.code`（跨租户按原行 tenant 关联；平台行 `tenant_id=0`）；
     保留 `attribute_id` 作为租户内 FK，不删列；唯一约束仍由现有 `(tenant_id, attribute_id, scope_type, scope_ref, origin, source_package_code)` 承担。
   - `item_group_attributes` 补 `item_group_code VARCHAR(64) NOT NULL DEFAULT ''`（导出字段），
     回填：按 `item_group_id` 关联 `item_groups.code`；`item_group_id` 仍为租户内 FK，唯一约束不变。
   - 两字段列入 `item_group_attributes` / `attribute_scope` 的导出字段（schema 元数据派生），但 `business_key` 仍保持现有行唯一键；
     `semantics.package_key` 声明 plan/apply 逻辑键，字段 `semantics.package_legacy_field` 声明旧包回退字段（单一事实由 schema 派生）。
   - `v628` verify/rollback 与 `rule_model_audit --strict` 同步（provenance stable refs 由 schema 声明派生，不另建清单）。
2. **导出**：`rule_package_delivery_service` 导出 `attribute_scope` 时由 `attribute_definitions.code` 填充 `attribute_code`，
   导出 `item_group_attributes` 时由 `item_groups.code` 填充 `item_group_code`；载荷不包含 `attribute_id`/`item_group_id`
   也可解析（若为兼容旧包保留 id，则**仅作 fallback**，新属性字段优先）。
3. **plan/apply 解析**：
   - `attribute_scope` 优先按 `attribute_code` 在目标租户定位生效/基线定义
     （查找顺序：本包物化基线 `origin=extension` 匹配 code → 目标租户同 code 生效定义 → 平台定义；均不存在则
     `PACKAGE_COMPONENT_VALIDATION_FAILED` fail-closed，零写入）；旧包缺 `attribute_code` 时才回退既有 `attribute_id` 换算。
   - `item_group_attributes` 优先按 `item_group_code` 在目标租户解析 `item_groups.id`（缺失即 fail-closed，提示先创建类目）；
     旧包缺 `item_group_code` 时回退 `item_group_id`。
   - `plan` 逻辑键从 `attribute_id`/`item_group_id` 切换为 `(attribute_code, scope_type, scope_ref)` /
     `(item_group_code, attribute_code)`；旧载荷（无 code 字段）走兼容 key，并在预览结果给出 `legacy_reference` 提示，
     不允许静默误配。
4. **测试**：新增"两个独立 SQLite 库"跨实例 roundtrip——库 A 导出 CP zip，库 B 仅预置目标租户/类目（无源定义数据）
   导入成功且 rows 全部指向库 B 的新 id；未知 code 导入失败且整组件零写入；旧格式载荷（无 code）保持兼容或明确拒绝；
   跨租户隔离与既有同库测试不回归。
5. **验收命令**：`test_rule_package_delivery_service.py`、`test_attribute_layered_origin.py`、迁移契约（v628）、
   `rule_model_audit --strict`、`lint_tests --changed`。

**状态**：已完成（2026-12-20）：
- schema：`attribute_scope.yaml` 新增 `attribute_code` + `semantics.package_key` + 字段 `semantics.package_legacy_field`；
  `item_group_attributes.yaml` 新增 `item_group_code` + `semantics.package_key` + 字段 `semantics.package_legacy_field`；
  `generated_schema.sql` / `generated_schema_pg.sql` 两张表片段同步（未改其他表/未覆盖其他会话脏改动）。
- 迁移：`v628__attribute_dictionary_stable_refs.py`（migrate/verify/rollback/migrate_pg，列探测 + 幂等回填/漂移修复）；
  `test_v628_attribute_dictionary_stable_refs.py` 5 用例（列补齐/回填/幂等/漂移修复/缺表/缺库/回滚）通过；
  `test_migration_policy.py` 8 passed。
- 包契约：`customizing_package` 新增 `derive_plan_key_fields` / `derive_plan_key_aliases` /
  `plan_row_key` / `legacy_row_key`；plan/apply 逻辑键切至稳定编码并支持旧键双索引匹配；预览项对旧载荷标注
  `note=legacy_reference`；payload 必填校验对旧包回退字段容错；比较字段排除数值引用列（跨实例 id 不误判差异）。
- 导出/导入：`_load_attribute_scopes` 回填 `attribute_code`（定义快照优先，按有效定义 id 覆盖），
  `_load_item_group_attributes` 回填 `item_group_code`；`_apply_attribute_scope_row` 优先按 code 解析目标租户定义
  （本包 `origin=extension` 基线 → 目标租户生效定义 → 平台定义，缺失 fail-closed），旧包按 id 回查编码；
  `_apply_item_group_attribute_row` 优先按 code 解析目标租户类目（缺失 fail-closed），旧包回退 id；
  `ItemGroupAttributeService.upsert` 与 `AttributeGuardInterceptor` 同步写入稳定编码快照。
- 测试：`test_rule_package_delivery_service.py` 16 passed（含新增跨实例双库 roundtrip、未知 code/item_group_code
  fail-closed 零写入、旧包兼容 + `legacy_reference` 提示/重复导入 skip）；`test_attribute_layered_origin.py` 8 passed、
  `test_attribute_dictionary.py` 56 passed、`test_item_group_attribute_service.py` 14 passed、
  `test_attribute_provider.py` 17 passed、`test_customizing_package_contract.py` 12 passed、
  `test_rule_layered_phase0_guards.py` 22 passed；`rule_model_audit --strict` 0 error / 0 warning。

### 14.3 CD-4u：升级预览与部署审阅 UI（最小补齐）

**现状**：`PackageDeliveryPanel.vue` 已覆盖导出/plan/apply/账本查询，但 plan 结果只停留在原始 JSON，未展示
`predicted_disposition` 审阅视图；冲突/覆盖/人工合流项缺少可操作界面。

**方案（只消费 owner 契约，不在前端复制枚举/冲突规则）**：
1. 后端复用现有 `POST /api/v2/rules/packages/plan` 响应（已含 `disposition_counts`、`preview.items`、`plan_hash`、
   `conflicts`/审阅字段，owner 为 `meta/core/upgrade_preview_contract.py`）；不新增第二份处置枚举。
2. 前端 `PackageDeliveryPanel.vue` 增加"升级预览"区：按 `entity`/`predicted_disposition` 分组统计与筛选表格，
   展示 `key`、差异字段（`changed_fields`）、冲突优先级/审阅状态；提供导出预览报告 JSON（直接下载 plan 响应中的报告字段，
   不重新计算 hash）；`previous_version` 与审批环境变量提示按现有接口透传（不缓存/不展示密钥值）。
3. 初始化/成功/失败状态与现有 apply 流程一致；部署详情展示 component 结果明细与失败错误码（只读）。
4. 测试：Vitest 新增 plan 响应渲染、筛选、报告导出、错误态用例；沿用既有 `packageDelivery.spec.js`；
   可选层加一次 Playwright smoke（前端 e2e 基建已存在时）。验收：前端 ESLint 0 error + Vitest 通过；
   后端 API 测试不回归。

**状态**：已完成（2026-12-20）：`packageDelivery.js` 新增 `summarizePlanResult` 扩展（包/版本/前序版本/report_hash）、
`previewFilterOptions` / `groupPreviewItems` / `filterPreviewItems` / `buildPreviewReport` / `previewReportFileName` /
`summarizeDeploymentDetail` / `extractResponseError`（筛选项与分组全部从 plan 响应动态派生，不在前端复制枚举）；
`PackageDeliveryPanel.vue` 新增"升级预览"区（分组统计、entity/处置/审阅状态/关键字筛选表格、差异字段/冲突优先级/审阅状态、
导出预览报告 JSON 原样透传 plan 响应且不重算 hash、错误态清空预览）、部署详情改为结构化只读组件结果表（含错误码/错误信息）；
`packageDelivery.spec.js` 12 passed；改动文件 ESLint 0 error；后端 API 契约未改。

### 14.4 AI-L4r：主数据种子运行时（独立账本/审批/行级错误）

**范围**：只做 L4 种子导入轨，继续保持与 Customizing Package / `package_deployments` 隔离；不写业务交易数据
（`doc_flow_edges` 等 L5），不接代码扩展。
**方案**：
1. **schema/迁移**：新增 `meta/schemas/seed_deployments.yaml`（`tenancy: exempt`、runtime-managed，DDL 由新迁移
   `v629__seed_deployments.py` 拥有、不进 `generated_schema*.sql`；`v628` 已用于 CD-6b）：字段至少含
   `tenant_id`、`env`、`seed_code`、`version`、`seed_sha256`、`plan_hash`、`status`（applied/failed/partial/reverted）、
   `applied_by`、`applied_at`、`result_json`（行级结果/错误）、`code_release_id`（可空）；唯一键 `(tenant_id, env, seed_code, version, seed_sha256)`；
   与 `package_deployments` 不共用账本行。
2. **服务**：新增 `meta/services/master_data_seed_service.py`，复用 `master_data_seed_contract.py` 的 seed manifest / seed_ref /
   行级冲突分类，不复制词表：
   - `plan`：零写入 dry-run，输出 insert/update/skip/preserve/manual_merge/revert 与行级错误；
   - `apply`：必须通过 `release_gate` 的 `seed-apply` 审批环境变量；按业务键幂等 upsert（create/update/preserve/skip，
     默认不删除、不覆盖租户新增；`revert/replace/delete` 显式审批）；单批事务失败按行明细记录，账本记 failed/partial；
     `plan_hash` 防重放；写审计；
   - 拒绝任何把种子行嵌入 Customizing Package 的 payload（契约层已守卫，服务层再 fail-closed）；
   - 不直接调用规则发布服务/不触碰配置表；L4 主数据表清单由既有 metadata owner 派生，不在本 spec 复制表清单。
3. **API/CLI**：`/api/v2/rules/seeds/plan`、`/seeds/apply`、`/seeds/deployments`、`/seeds/deployments/<id>`
   （或等价既有 namespace，权限沿用 `master_data:read|write`；如无该权限先登记权限 owner 并补鉴权测试）；
   首期不做 UI，后续复用 CD-4 账本视图模式。
4. **测试**：plan 零写入；缺审批 fail-closed；同包重放幂等/plan_hash 冲突；preserve/skip/显式 revert 审批；
   行级错误与 partial 状态；租户隔离；种子账本与 `package_deployments` 隔离；拒绝种子入配置包；
   迁移契约 v629；`rule_model_audit --strict`。
5. **依赖**：`master_data_seed_contract.py`（已存在）、`release_gate`、schema YAML + sync 生成物；不阻塞 CD-4 其余能力。

**状态**：已完成（2026-12-20）：`meta/schemas/seed_deployments.yaml`（runtime-managed，`RUNTIME_MANAGED_TABLES` 登记）+
`v629__seed_deployments.py`（SQLite/PG 建表/索引/回滚 + 播种 `master_data:read|write` 权限码）+ 迁移探针 3 passed；
`master_data_seed_contract.py` 补 `SEED_LEDGER_TABLE/STATUSES/REQUIRED_FIELDS/validate_seed_deployment_record`；
`master_data_seed_service.py` 实现零写入 plan（schema 派生主数据表/列/必填、处置含 revert、行级错误、`plan_hash`）、
apply（`seed-apply` 审批 fail-closed、显式 revert 双审批、业务键幂等 upsert、逐行事务/行级 failed/partial、账本幂等重放与
`plan_hash` 冲突、审计）、独立账本查询；`rule_center_api.py` 新增 `/api/v2/rules/seeds/{plan,apply,deployments}` 路由
（`master_data:read|write` 鉴权 + 错误码映射）；`rule_package_delivery_service.py` 补 payload 递归兜底拒绝内嵌种子字段；
测试：service 8 passed、API 5 passed、v628/v629 迁移探针 3 passed、seed contract 8 passed；`rule_model_audit --strict` 0 error/0 warning。

### 14.5 AI-L6r：扩展包完整运行时（安装/升级/回滚/托管边界）

**现状**：契约（`extension_package_contract.py`）、物理子包拆分、虚拟分发仿真、运行时 plan/seed_refs 识别与
`code_extension` fail-closed 已落；缺持久化安装态与完整升级/回滚执行。
**方案**：
1. **安装态 schema/迁移**：新增 `extension_package_installations`（runtime-managed）记录
   `(tenant_id, publisher, namespace, package_code, installed_version, package_type, status, managed_json, source_deployment_id,
   installed_at, updated_at)`，唯一键按租户+包标识；DDL 归迁移拥有，YAML 只供字段契约/审计派生。
   `package_deployments` 继续作为每次 plan/apply 的账本（通过 `source_deployment_id` 关联），不改造成第二个安装态表。
2. **服务**：在 `rule_package_delivery_service` / 扩展包 owner 上接：
   - 安装前校验：manifest 合法性、`platform_compat`、`hook_version`、`managed_properties`、`upgrade_policy`/`override_policy`、
     `artifacts[]` sha256、`code_extension` 受控引用；任一失败零写入；
   - `code_extension` 默认 stage：只允许登记/切换 `code_release_id`（走环境发布），不允许配置 apply 直接写代码；
   - `master_data_seed_refs` 只产出独立 L4 seed 轨结果（调用 AI-L4r 服务时仍走 seed 账本/seed 审批），不进 component apply；
   - 安装/升级：customizing baseline 复用 CD-4 plan/apply 的预测处置与 preserve/manual_merge 语义，升级只更新未覆盖基线，
     保留租户覆盖/新增；`upgrade` 删除/移除组件必须显式迁移计划+审批；`stage` 先暂存校验再切换；
   - push 仅允许 `push_allowed=true` 且 `upgrade_policy` 白名单的补丁子集，需发布者审批+记录审计；
   - 回滚：只接受显式审批的 revert 处置并关联 `code_release_id` 回滚步骤；安装态与账本状态保持一致；
   - 生命周期 `draft/published/deprecated/retired` 校验与弃用提示。
3. **测试**：安装/升级/回滚账本与安装态一致；覆盖保留/租户新增保留/双改 manual_merge；code_extension 未绑定
   release fail-closed；artifacts 篡改 fail-closed；push 白名单正负向；uninstall/retired 行为；跨租户隔离；
   虚拟分发契约回归。
4. **验收命令**：扩展包契约/虚拟分发/交付服务测试、迁移契约、`rule_model_audit --strict`、`lint_tests --changed`。

**状态**：已完成（2026-12-20）：
- schema/迁移：新增 `meta/schemas/extension_package_installations.yaml`（runtime-managed，`RUNTIME_MANAGED_TABLES` 登记）+
  `v630__extension_package_installations.py`（SQLite/PG 建表/索引/回滚；唯一键 `tenant_id+publisher+namespace+package_code`），
  迁移探针 3 passed；
- 契约：`extension_package_contract.py` 补安装态词表 `INSTALLATION_TABLE/STATUSES/FIELDS`、`manifest_identity`、
  `validate_install_lifecycle`（draft/retired fail-closed、deprecated 弃用提示）、`push_whitelist_components`；
- 运行时：`rule_package_delivery_service.py` 接安装态读写（`get_installation/list_installations/_sync_installation`，
  与 `package_deployments` 通过 `source_deployment_id` 一致关联）、安装前校验（manifest/platform_compat/hook_version/
  managed/upgrade_policy/artifacts sha256/code_extension 受控引用，失败零写入）、`code_extension` 必须绑定
  `code_release_id`（否则 `PACKAGE_CODE_EXTENSION_STAGE_PENDING` fail-closed，本服务不写代码）、`master_data_seed_refs`
  只产出独立 L4 `seed_track_result`（不写种子/主数据）、升级保留租户覆盖/新增与 `manual_merge` 语义、
  组件/基线行移除需 `upgrade` 模式 migration_plan + `APPROVED_MIGRATION` 审批、push 白名单补丁子集（需
  `previous_version` + 发布审批并写 `PUSH` 审计）、回滚只接受显式审批 revert 处置并关联 `code_release_id`
  回滚步骤（`APPROVED_ROLLBACK`）、卸载与生命周期校验；`rule_center_api.py` 新增
  `/api/v2/rules/packages/installations`（列表/详情/回滚/卸载）并透传 `code_release_id/lifecycle_state/platform_version`；
- 测试：`test_extension_package_install_runtime.py` 10 passed（安装/升级/覆盖保留/双改 manual_merge/版本单调/
  code_extension 未绑定 fail-closed/artifacts 篡改零写入/push 正负向与审计/生命周期/uninstall/回滚双审批/组件移除迁移审批/
  基线行移除/跨租户隔离）、`test_extension_package_install_api.py` 4 passed；回归：交付服务 13 passed、扩展包契约 13 passed、
  虚拟分发 5 passed、v630 迁移 3 passed、migration_policy 8 passed、phase0 guards 22 passed、
  `rule_model_audit --strict` 0 error / 0 warning。

### 14.6 AI-L8：发布列车与升级策略（核心版本化/回滚手册）

**方案**：
1. 代码 owner `meta/core/release_train_contract.py`（纯契约）：核心版本号、兼容范围、N-1 兼容矩阵、
   `expand/contract` 迁移阶段声明（expand→migrate→contract 三阶段，禁止单 Migration 破坏 N-1）、feature flag 词表、
   弃用窗口字段与校验函数；schema/拓扑不复制词表；审计接入 `rule_model_audit` 的 `doc_ssot`/`layered_delivery`。
2. feature flag 运行时接入既有配置 owner（如 `control_parameter`/配置表；若需独立表走 schema YAML+迁移），
   默认关闭、fail-closed，不引入租户上传脚本或任意公式执行。
3. 发布列车手册/runbook：新增 `docs/runbooks/package-release-train.md` 与回滚 runbook（pre-flight 检查、expand/contract
   顺序、包版本/账本回滚关联、租户覆盖保留核验、N-1 兼容验收命令、人工审批点）；CI 门禁引用 runbook 命令清单。
4. 测试：N-1 兼容矩阵/expand-contract 顺序校验/flag 开关/弃用窗口/契约正负向；文档审计 `doc_ssot` 通过。
5. 依赖：AI-L0、CD-4、AI-L6r；未获真实发布需求触发前保持契约+runbook 演进，不提前建重型发布系统。

**状态**：已完成（2026-12-20）：
- 契约：新增 `meta/core/release_train_contract.py`（纯函数）：核心版本复用
  `meta/core/app_dependency.py`（`get_platform_version`）不复制版本字面量；`MIGRATION_PHASES = expand → migrate → contract`
  阶段顺序/单步禁止 expand+contract/expand 禁止 breaking/contract 必须 `depends_on` 前置 expand 且发布版本严格晚于 expand；
  N-1 兼容矩阵 `compatibility_matrix()` 与 `validate_n_minus_1_compatibility`（目标核心版本 ∈ {N-1, N}、包格式 major
  受支持）；弃用窗口 `validate_deprecation_window`（必填字段/日期区间/窗口天数/过期标记）；
  feature flag 词表 `RELEASE_FEATURE_FLAGS`（默认全部关闭）：`ENABLE_EXTENSION_PACKAGE_INSTALL_RUNTIME`、
  `ENABLE_SEED_RUNTIME_TRACK`、`ENABLE_RELEASE_TRAIN_GATES`、`ENABLE_CHANGE_CONTROL_PLANE`、`ENABLE_FLEET_ROLLOUT`、
  `ENABLE_PACKAGE_REGISTRY`、`ENABLE_AGENT_GOVERNANCE`、`ENABLE_LEGACY_EXECUTION_PAYLOAD`
  （后四项控制面开关语义见 `spec-saas-transport-agent-governance-2026-12-20.md` §5.6；
  `ENABLE_LEGACY_EXECUTION_PAYLOAD` 为 L23 B 旧 execution_payload 兼容过渡开关，默认关闭，词表 owner 仍为本契约）；`validate_release_train` 总校验；
- feature flag 运行时：`meta/schemas/feature_flag_overrides.yaml`（runtime-managed，`RUNTIME_MANAGED_TABLES` 登记）+
  `v631__feature_flag_overrides.py`（`feature_flag_overrides` 表，唯一键 `flag_name`，SQLite/PG/回滚）；
  `feature_flags.py` 增加 `resolve_release_flag/resolve_release_flags/load_feature_flag_overrides`（默认关闭、
  未知 flag/非法 token/覆盖表不可读一律 fail-closed，不存/不求值脚本或公式）；`meta/services/release_flag_service.py`
  提供 `list_flags/get_override/set_override/clear_override/effective`；
- 审计：`rule_model_audit.py` 的 `doc_ssot` 校验 spec 引用 `release_train_contract.py` 与迁移阶段/feature flag 词表/
  `feature_flag_overrides` 存在，`layered_delivery` 校验 owner 存在且词表不得第二份声明；
- Runbook：`docs/runbooks/package-release-train.md`（pre-flight、expand→migrate→contract 顺序、安装/升级/push/回滚人工审批点、
  租户覆盖保留核验、N-1 兼容验收命令、feature flag 灰度/回滚、备份恢复演练联动、CI 门禁命令清单）；
- 测试：contract 单测、`test_release_flag_runtime.py`（默认关闭/覆盖开关/fail-closed/非法值零写入）、v631 迁移探针 3 passed；
  `rule_model_audit --strict` 0 error / 0 warning。

### 14.7 AI-L9r：健康检查/告警/备份联动

**方案**：
1. 健康摘要：在既有 health/bootstrap 汇总 owner 增加包交付只读探针——`package_deployments` 最近失败/partial 数量、
   最近成功时间、重放冲突计数、`seed_deployments`（AI-L4r 落地后）失败计数；查询走租户/环境过滤，不泄露 payload。
2. 告警：复用 ops-topology 既有告警/运维 owner（决策真源为 `spec-ops-topology-deploy-infra-2026-12-17/spec.md` +
   `tools/config/deploy_topology.yaml`，本 spec 不重定义阈值/route），只登记包交付失败/partial 事件映射与演练用例。
3. 备份/恢复：将 `package_deployments`（及 `seed_deployments`）纳入既有备份覆盖清单与恢复演练脚本校验；
   恢复后账本 `plan_hash`/幂等重放行为有测试。
4. 测试：健康探针空/失败/partial 用例、告警事件映射、备份清单包含性、拓扑校验回归；不新增第二套运维阈值。

**状态**：已完成（2026-12-20）：
- 探针：新增 `tools/lib/package_delivery_ops.py`：
  `collect_package_delivery_health(ds, tenant_id=?, env=?)` 只读汇总 `package_deployments` 的
  applied/partial/failed/reverted 计数、最近成功时间、最近失败明细（仅 id/tenant/env/package_code/version/status/updated_at）、
  重放冲突计数（`audit_logs` action=`REPLAY_CONFLICT`），`seed_deployments` failed/partial 计数与最近成功时间，
  `extension_package_installations` 状态计数；支持租户/环境过滤；不返回任何 payload 字段；
  `rule_center_api.get_rule_health` 响应新增 `package_delivery` 摘要与告警（异常降级不阻断健康接口）；
- 告警：`EVENT_ALERT_MAP` + `map_package_delivery_event` + `evaluate_package_delivery_alerts` 复用 backup_ops 既有告警形状
  （id/severity/summary/detail），映射 `package_deploy_failed`/`package_deploy_partial`/`seed_deploy_failed`/
  `seed_deploy_partial`/`package_replay_conflict`，不新增阈值；`rule_package_delivery_service.record_deployment`/
  `apply_import` 重放冲突写 `REPLAY_CONFLICT` 审计；
- 备份/恢复：`BACKUP_COVERED_LEDGER_TABLES`（`package_deployments`/`seed_deployments`/`extension_package_installations`）
  与最小列清单（含 `plan_hash`）由 `backup_coverage_report` 校验；`scripts/recover_db.py` SQLite 恢复演练报告新增
  `checks.ledger_tables`（平台库校验账本表与 `plan_hash` 列缺失即演练失败；非平台最小库标记 `not_applicable` 保持兼容）；
- 测试：`tools/tests/test_package_delivery_ops.py` 7 passed（空健康/失败+partial+重放冲突告警/租户环境过滤/无 payload
  泄露/事件映射正负向/备份覆盖清单/恢复演练账本校验/恢复后账本幂等重放与 `plan_hash` 冲突 fail-closed）；
  拓扑校验回归（`tools/tests/test_topology_schema_validation.py` 等）通过。

### 14.8 任务清单与优先级（本轮审查补充）

| 任务 | 优先级 | 内容 | 依赖 | 验收 |
|---|---|---|---|---|
| CD-6a（已完成 2026-12-20） | P0 | 属性值层读取回退（生效定义 id 优先、同 code 降层回退、写路径/停用/提升语义不变） | CD-6 | provider/layered 单测全绿；provider + layered 回归 |
| CD-6b（已完成 2026-12-20） | P0 | scope/物料组模板稳定业务引用（schema 字段 + v628 回填 + 导出/plan/apply 解析 + 旧包兼容） | CD-6a 可并行 | v628 迁移探针/策略通过，跨实例双库 roundtrip、package 测试 16 passed，`rule_model_audit --strict` 0 error/warning |
| CD-6c（已完成 2026-12-20） | P0 | SSOT/元数据守卫补强（`attribute_origin` ↔ 三表 provenance/业务键/无 enum_values；`package_delivery_contract` ↔ `package_deployments.yaml`；component kind ↔ 运行时适配器齐全；adapter 字段派生/硬编码字段清单检查；正负向守卫测试） | CD-6、AI-L11 | `rule_model_audit --strict` 与 phase0 守卫正负向测试全绿（细则 §14.10） |
| CD-4u（已完成 2026-12-20） | P1 | 升级预览/冲突审阅 UI 最小补齐（只渲染 plan 响应、导出报告、部署详情） | CD-4 UI | ESLint 0 error + Vitest 12 passed/契约通过 |
| AI-L4r（已完成 2026-12-20） | P1 | 主数据种子运行时（`seed_deployments` + plan/apply/审批/行级错误/API） | AI-L4 契约、release_gate | v629 迁移 3 passed、seed 服务 8/API 5 passed、seed 不入包守卫、audit 0 error/0 warning |
| AI-L6r（已完成 2026-12-20） | P2 | 扩展包安装态 + 完整安装/升级/回滚/托管属性/push 白名单运行时 | AI-L6 契约、CD-4、AI-L4r | v630 迁移 3 passed、安装运行时 10/API 4 passed、篡改/未绑定/白名单/跨租户 fail-closed、audit 0 error/0 warning |
| AI-L8（已完成 2026-12-20） | P2 | 发布列车契约/expand-contract/feature flag/N-1 兼容/runbook | AI-L0、CD-4、AI-L6r | 契约正负向/flag 运行时/v631 迁移/runbook/doc_ssot 通过 |
| AI-L9r（已完成 2026-12-20） | P2 | 包交付/种子健康探针、告警映射、备份覆盖与恢复演练校验 | AI-L9、AI-L4r | ops 7 passed（健康/告警/备份覆盖/恢复演练/重放）+ 拓扑回归 |
| M9c-1/2 | 受控未排期 | TODO 21.1/21.2 Rule Package 包草稿/激活/回滚表（不因本节解锁） | 真实多租户/模板分发触发 | 原 TODO 21.1/21.2 验收 |

> 统一验收入口：`python d:\filework\test.py --file <path>`（禁止直接 pytest）；全量相关回归后再跑
> `rule_model_audit --strict`、`lint_tests --changed --baseline meta\tests\lint_baseline.json --fail-on medium`、
> 迁移契约与前端 ESLint/Vitest；所有新 schema 变更必须同步 YAML + 生成 SQL 快照（runtime-managed 表仅迁移拥有者除外）+ 审计。

### 14.9 开发 / 部署 / 运维基础设施适配核对（2026-12-20）

| 维度 | 已适配 | 尚未适配 / 待办 |
|---|---|---|
| 开发（本地/CI 验收工具） | `test.py` 唯一测试入口；`lint_tests` ratchet（CI Lint 阻断）；`rule_model_audit --strict`（CI schema-check 阻断，含 `layered_delivery`/`doc_ssot`/`metadata_driven`/`extension_governance`）；`metadata_gate migration_policy` + SQLite/PG snapshot 漂移检查（CI schema-check）；`layer_acceptance` 已补新运行时/API/CD-6 测试入口；CI 守卫已纳入 `tools/tests/test_package_delivery_contract.py` 与 `tools/tests/test_package_delivery_ops.py`；pre-commit schema/tenant/uid/layering 守卫 | `layer_acceptance` 尚未作为 CI 强制 job（当前为本地/命令入口，已接受）；`tools/tests` 其余守卫需继续按需登记 CI；迁移契约测试中的在途命名问题由对应 owner 清理 |
| 部署（发布/路径/审批） | `tools/config/deploy_topology.yaml` staging/prod 已声明 `packages_root`/`extensions_root` 且通过重叠校验；`release_manifest` canonical sha256；`release_gate.APPROVAL_ENV_VARS` 已登记 `package-install/package-upgrade/config-apply/config-revert/seed-apply`；`tools/lib/package_delivery_contract.py` 契约与测试已接 CI；AI-L6r 扩展包安装态/升级/回滚运行时（v630）已落；AI-L8 发布列车契约/feature flag 运行时（v631）/回滚 runbook 已落 | 已接受偏差：package apply 走运行时 API/账本，暂不接入 `staging_round`/`prod_deploy_orchestrator` 编排（待真实发布编排需求触发） |
| 运维（健康/告警/备份） | `backup_ops`/`health_gate`/`alert_monitor`/监控目标生成等既有基础工具可用；`package_deployments`/`seed_deployments`/`extension_package_installations` 随迁移落库并可由数据库级备份覆盖；AI-L9r 已落 `package_delivery_ops`（健康摘要/告警事件映射/备份覆盖清单/恢复演练账本校验）、`/api/v2/rules/health` 新增 `package_delivery` 摘要与告警、`recover_db --drill` 报告新增 `checks.ledger_tables`、重放冲突写审计 | 已接受偏差：规则/包交付健康检查经既有 HTTP `/health` + 规则健康接口提供，未额外写入 topology `health_check.checks`（该接口需鉴权，不新增匿名探测面） |
| 持续迭代（文档/待办） | spec/TODO/SSOT 矩阵状态同步；§14 补齐任务分级与验收；`doc_ssot` 审计阻止重复清单；AI-L0/L1/L2/L5/L10/L11、CD-6a/CD-6b/CD-6c、CD-4u、AI-L4r、AI-L6r、AI-L8、AI-L9r 均已完成（2026-12-20）；属性值层遗留风险已由 CD-6a/CD-6b 清零（§14.11） | M9c-1/2 仍受控未排期（ADR-0002 D6 触发门禁，目标细化已充分）；`layer_acceptance` 尚未作为 CI 强制 job（已接受）；其余受控项见 TODO L21 |

### 14.10 CD-6c：SSOT / 元数据守卫补强（2026-12-20 审查）

**问题**：CD-4/CD-5/CD-6 增量已满足"schema YAML 为表/字段真源、owner 为枚举真源、registry 派生 export_fields"的主干，但
`rule_model_audit --checks metadata_driven` 目前只守到：`RULE_TARGETS` 字段派生、必需属性 schema 存在、component registry
`export_fields` 与 schema 派生一致。以下漂移点尚无 fail-closed 守卫：

1. **属性来源 owner ↔ 三张属性 schema 漂移**：`meta/core/attribute_origin.py` 的 `PROVENANCE_FIELDS`（origin/source_package_code/
   source_package_version）与 `attribute_definition`/`attribute_scope`/`item_group_attributes` schema 字段可能脱节；业务键/唯一索引
   必须含 `origin`/`source_package_code`；schema 不得为 owner 动态枚举写 `enum_values`（`origin` 由 owner 定义）；
2. **账本契约 ↔ schema 漂移**：`tools/lib/package_delivery_contract.py` 的 `PACKAGE_LEDGER_REQUIRED_FIELDS`/`PACKAGE_LEDGER_STATUSES`
   与 `meta/schemas/package_deployments.yaml` 字段/状态描述可能脱节；`v624` DDL、YAML、契约三处需一致；
3. **component kind ↔ 运行时适配器失配**：`cp.COMPONENT_KINDS`/registry 与 `RulePackageDeliveryService._apply_<kind>_row` 可能漏接或残留
   未登记适配器；新 adapter 若硬编码字段列表而非从 `entity_meta['export_fields']` 派生，会与 schema 漂移。

**方案（扩展现有 `rule_model_audit.py` 的 `metadata_driven` 检查，不新建 runner）**：
1. 引入 `attribute_origin` / `cp` / `package_delivery_contract`：对 `_REQUIRED_METADATA_SCHEMAS` 中三张属性 schema 校验：
   - `PROVENANCE_FIELDS` 每个字段存在且为字符串编码类型；`business_key` 同时含 `origin`、`source_package_code`；
     唯一索引字段集合覆盖这两维；`origin` 字段不得有 `enum_values`（错误码如 `METADATA_PROVENANCE_FIELD_MISSING` /
     `METADATA_PROVENANCE_KEY_MISSING` / `METADATA_OWNER_ENUM_DUPLICATED`）；
2. 对 `package_deployments` 校验：schema 存在且含 `PACKAGE_LEDGER_REQUIRED_FIELDS` 全部字段；`status`/`package_type` 字段不得写
   `enum_values`；契约状态集合与 schema 默认/描述引用一致（错误码 `METADATA_PACKAGE_LEDGER_DRIFT` /
   `METADATA_OWNER_ENUM_DUPLICATED`）；同时断言 `schema_generator.RUNTIME_MANAGED_TABLES` 含 `package_deployments`；
3. 校验每个 `cp.COMPONENT_KINDS` 在 `RulePackageDeliveryService` 上存在 `_apply_<kind>_row` 适配器方法，且适配器源码不得出现
   对属性/规则实体字段名的手写字面量列表（属性适配器必须经 `_attribute_export_fields`/`entity_meta['export_fields']` 取字段；
   错误码 `METADATA_COMPONENT_ADAPTER_MISSING` / `METADATA_ADAPTER_FIELDS_HARDCODED`）；
4. 正负向测试：在 `meta/tests/service/rule/test_rule_layered_phase0_guards.py` 新增守卫正负用例（删字段/写 enum_values/移除适配器方法
   的临时桩应报对应错误码），保证错误码与 owner 引用可审计；
5. 文档同步：`docs/testing` 或本 spec §12/§13 引用 owner 而不复制清单；guard 落地后 `rule_model_audit --strict` 纳入 CI。

**验收命令**：`python d:\filework\test.py --file meta\tests\service\rule\test_rule_layered_phase0_guards.py`、
`python -m meta.tools.rule_model_audit --strict`、`lint_tests --changed --baseline meta\tests\lint_baseline.json --fail-on medium`。
**状态**：已完成（2026-12-20）：`_audit_cd6c_metadata_guards` 已接入 `audit_metadata_driven`（错误码
`METADATA_PROVENANCE_FIELD_MISSING` / `METADATA_PROVENANCE_KEY_MISSING` / `METADATA_OWNER_ENUM_DUPLICATED` /
`METADATA_PACKAGE_LEDGER_DRIFT` / `METADATA_RUNTIME_TABLE_UNREGISTERED` / `METADATA_COMPONENT_ADAPTER_MISSING` /
`METADATA_ADAPTER_FIELDS_HARDCODED`），并清理 `doc_conversion` JSON 字段清单与 `attribute_scope` 键字段硬编码；
`test_rule_layered_phase0_guards.py` 新增 5 个正负向守卫用例（共 22 passed）。

### 14.11 细化充分性评估与 SSOT 复审（2026-12-20，第二轮）

**结论：本 spec 的细化已充分，无需为既有任务继续补设计细节。** 依据：
- Phase 0–3 任务表（§7、§14.8）中 CD-1..CD-6（含 CD-4u/CD-6a/b/c）、AI-L0..AI-L11（含 AI-L4r/AI-L6r/AI-L8/AI-L9r）均已完成并带验收命令与通过记录；§14.1–§14.10 已把每个增量的问题、方案、涉及文件、测试与状态写全；
- 唯一未落码项 M9c-1/2 的目标规格已在 `spec-rule-model-evolution-2026-12-18.md §15.3`（三表字段/所有权/依赖/状态机/严格模式/CLI/测试）与 `ADR-0002` Q1–Q8、D6 触发门禁细化到可直接排期切片，触发前无需重复细化；
- 已接受偏差（非待办，显式记录避免反复审视）：
  1. package apply 走运行时 API + `package_deployments` 账本，未接入 `staging_round`/`prod_deploy_orchestrator`（避免在真实发布编排需求前扩写环境编排）；
  2. 规则/包交付健康摘要经 `/api/v2/rules/health` 暴露，未写入 topology `health_check.checks`（该路由需鉴权，避免为探针新增公网/匿名面）；
  3. `layer_acceptance` 作为本地/命令验收入口（已含 L0/L1 新测试与 `tools/tests/test_package_delivery_ops.py`），暂不作为 CI 强制 job；CI 已登记 `tools/tests` 显式清单中的包交付/运维守卫；
  4. feature flag 覆盖通过 `release_flag_service`/环境变量服务级操作，暂无管理 API/UI（默认关闭 + fail-closed，开启属发布动作）。

**SSOT 复审记录（本轮修正的文档漂移）**：
- §13.5 属性值层“遗留风险”与 §14.1/§14.2“已完成”矛盾 → 改为按 CD-6a/CD-6b 已完成事实与测试证据收敛；
- 消费文档 `spec-rule-model-evolution-2026-12-18.md §15.15.5`（CD-4/CD-5/CD-6 状态与“执行顺序建议”）、`§15` 状态行仍写“运行时待门禁/未排期” → 同步为已完成（2026-12-20）并引用本文 §14；
- 代码 owner／schema 漂移守卫已覆盖新增运行时表与 owner：`attribute_origin`、`package_delivery_contract`、`extension_package_contract`（`INSTALLATION_*`/`INSTALLATION_KEY_FIELDS`）、`release_train_contract`（`FEATURE_FLAG_TABLE`/`FEATURE_FLAG_FIELDS`/`RELEASE_FEATURE_FLAGS` 默认关闭），运维探针表名/必填列从各 owner 导入；
- 文档消费约束：runbook 审批点只写动作名并引用 `release_gate.py`；`gen_capability_matrix` 生成物已按干净 HEAD 重新生成（含 `seed_deployments`/`extension_package_installations`/`feature_flag_overrides`）。

**后续触发时再做（非当前细化缺口）**：
1. M9c-1/2：需满足 `ADR-0002 D6` 任一真实触发条件后按 `spec-rule-model-evolution §15.3` 的“触发后实施基线（2026-12-20 瘦身复审）”实施：默认复用 CP `rule_model` component + 账本 + 既有发布服务事务编排，不建独立三表/全局 `publish_in_tx` 重构/独立开关；仅外部发布者/多租户模板分发身份成立时才升级薄三表；
2. M10b-1+（字段策略运行期）、M10c 剩余 where-used 索引（含 M9c-1 包表落地后的 `packages` 分组）、M10a 扩展启动装配：见 `docs/TODO_LONGTERM.md` L21，皆受控未排期。

### 14.12 元数据模型驱动（MD-1~MD-8）审视（2026-12-20，第三轮）

> 判据沿用 `spec-bo-metadata-single-source-2026-11-11.md` / `spec-bo-relation-metamodel-single-fact-2026-11-12.md` 与 `spec-item-bom-variant-master-data-2026-12-20.md §8.2`：**MD-1 单写入口 / MD-2 枚举单源 / MD-3 派生只读 / MD-4 JSON 契约 / MD-5 fail-closed / MD-6 YAML 为 DDL 唯一真源（运行期表受控例外）/ MD-7 复用不平行新建 / MD-8 UI·菜单·权限单源**。证据取自 `meta/schemas/*.yaml`、`meta/core/schema_generator.py`、服务/探针/迁移测试与 API 路由。

| 判据 | 现状证据 | 判定 | 缺口 / 处置 |
|---|---|---|---|
| **MD-1 单写入口** | 四张运行期表均只有单一服务写入口：`package_deployments`/`extension_package_installations` → `RulePackageDeliveryService`；`seed_deployments` → `MasterDataSeedService`；`feature_flag_overrides` → `ReleaseFlagService`（`set_override`/`clear_override`）；`package_delivery_ops`/`recover_db` 只读；运行期表在 `schema_generator` 生成 DDL 时跳过（`schema_generator.py:144/508/866`），无通用 BO 写入/菜单/权限面；安装态 API 仅 `rule_center:read/write` 复用既有权限 | **达标** | 无（运行期表以“服务单写 + 不生成通用 BO 写入”隔离，不逐字段声明 `readonly_always`；如未来暴露通用 BO 写则必须先补只读声明） |
| **MD-2 枚举单源** | 状态/类型词表全部在代码 owner：`extension_package_contract`（生命周期/`INSTALLATION_STATUSES`/`package_type`）、`release_train_contract`（`FEATURE_FLAG_STATES`/`RELEASE_FEATURE_FLAGS`）、`package_delivery_contract`（`PACKAGE_LEDGER_STATUSES`）、`master_data_seed_contract`；四张运行期 YAML 均不写 `enum_values`；`metadata_driven` 守卫禁止 owner 枚举字段写 `enum_values`、校验默认值属于 owner 词表、业务键维度与 `RUNTIME_MANAGED_TABLES` 登记；feature flag 默认关闭守卫 | **达标** | 无 |
| **MD-3 派生/只读** | 运行期表的派生列（`source_deployment_id`/`rollback_ref`/`approval`/`components_json`/`managed_json`/`flag state`）只由服务按业务事务写入；通用 BO 读写面不暴露运行期表（同 MD-1 隔离）；健康/列表/详情/回滚 API 全部复用 `rule_center:read|write` | **达标（受控例外）** | 无；例外口径同上：运行期表不做逐字段只读声明，以隔离代替 |
| **MD-4 JSON 契约** | `package_deployments.components_json`、`seed_deployments.result_json`、`extension_package_installations.managed_json` 为 JSON 列；原 YAML 只有自然语言 description、无 `semantics.json_contract`；`feature_flag_overrides` 无 JSON 列；服务层对内容有 owner/契约校验 | **已补齐（T-MD4 完成）** | 本轮为 3 个 JSON 字段补 `semantics.json_contract`（`type: array|object` + 键/owner 校验说明：`package_delivery_contract.py`/`master_data_seed_contract.py`/`extension_package_contract.py`，运行期表仅服务层写入）；不改 DDL/运行期行为；验收：`schema_lint`/`rule_model_audit --strict` 通过、迁移契约探针与 ops 测试通过 |
| **MD-5 fail-closed** | 安装前 `install_runtime_ready` 缺倚赖即拒绝；升级移除需 `migration_plan` + `migrate` 审批；回滚/卸载/回退需显式审批；`code_extension` 无 `code_release_id` 拒绝；push 非白名单拒绝；未知 flag/非法 state、未知 ops 事件均 fail-closed；**发现缺口**：账本/安装态表不可用时 `_status_counts` 返回 `available: false`，但 `evaluate_package_delivery_alerts` 原逻辑不产告警 → `healthy: true`（fail-open） | **部分覆盖 → 已修复** | 本轮修复：`EVENT_ALERT_MAP` 增 `package_delivery_store_unavailable`，不可用表产告警并使 `healthy=false`；新增 `test_health_summary_missing_seed_ledger_is_unhealthy`；`package_delivery_ops` 测试 8 passed |
| **MD-6 YAML = DDL 唯一真源（受控例外）** | 四张运行期表为显式受控例外：DDL owner = 迁移（`v624`/`v629`/`v630`/`v631`），YAML 是字段/语义/审计派生元数据（不进 generated_schema 基线）；`metadata_driven` 守卫 owner 字段↔YAML；迁移探针原有 `set(REQUIRED_COLUMNS) <= declared` 只查单向 | **部分覆盖 → 已收紧** | 本轮将 `v629/v630/v631` 元数据同步断言收紧为 `set(REQUIRED_COLUMNS) == declared`（迁移列 ≠ YAML 字段双向 fail-closed）；后续改表必须同步迁移/YAML/owner 并通过三类测试（迁移探针、metadata_driven、迁移契约） |
| **MD-7 复用不平行新建** | 复用既有 owner：包格式版本复用 `customizing_package.PACKAGE_FORMAT_VERSION`、平台版本复用 `app_dependency.get_platform_version`、摘要复用 `release_manifest`、审批复用 `release_gate.APPROVAL_ENV_VARS`、告警形状复用 `backup_ops`、运维探针表名/必填列从账本 owner 导入；**Item/BOM 复用结论：技术包关系不复用**（§9 决策 10），仅商业 SKU 可单向引用 `package_code`；未新建第二套包/配置/权限/审计表 | **达标** | 无；后续 M9c 触发时继续复用 `rule_package` owner 与既有 `RuleConfigPublishService` 事务 hook，不建第二套包模型或平行账本 |
| **MD-8 UI·菜单·权限单源** | 新增安装态列表/详情/回滚/卸载 API 全部复用 `rule_center:read`/`rule_center:write`，未新增权限码/菜单；UI 在既有包交付页签（`PackageDeliveryPanel.vue`）内扩展，无独立菜单；健康摘要经既有 `/api/v2/rules/health` 暴露；`package_delivery_ops` 只读摘要字段与 API 返回同源 | **达标** | 无；若将来新增独立菜单/权限码需走 `permissions` 种子 + `ui_view_config` 单源登记，不在本轮 |

**本轮 MD 审视结论**：数据模型驱动的 8 条判据全部达标（MD-1/MD-3/MD-6 为运行期表受控例外/就地收紧；MD-5 发现并修复 1 处 fail-open；MD-4 已补齐 3 个运行期 JSON 列的 `semantics.json_contract` 元数据）。
