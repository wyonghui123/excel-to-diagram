# ADR-0004：分层配置交付与 AI Coding 变更模式（L0-L5）

- 状态：Accepted（2026-12-19）
- 决策人：产品 / 架构（基于多轮头部产品研究与 `spec-layered-config-delivery-ai-coding-2026-12-19.md` §9 决策快照）
- 关联：[ADR-0002](./ADR-0002-rule-package-alm-boundary.md)、[ADR-0003](./ADR-0003-customizing-transport-and-doc-conversion-boundary.md)、[多分层配置交付 Spec §3/§9/§12/§13](./../specs/spec-layered-config-delivery-ai-coding-2026-12-19.md)、[规则模型演进 Spec §15.15](./../specs/spec-rule-model-evolution-2026-12-18.md)、[长期 TODO L20](./../TODO_LONGTERM.md)

## 背景

1. 通用功能、扩展包、客户化配置、开发扩展、主数据与交易数据此前散落在不同文档，缺少统一的层边界、变更方式与交付/升级语义；
2. 行业包只是 L1 的子类，不是独立层；Customizing 需要通用轻量 Package，但**不做 SAP CTS 式重型 Transport**；
3. AI Coding 迭代需要明确每层可改范围、必跑验收与环境/租户两级交付边界，避免 AI 跨层或绕过门禁。

## 决策

### D1 分层模型（L0-L5）

采用 L0-L5 六层交付模型，层内容/owner/变更方式/验收以 [Spec §2 与 §8](./../specs/spec-layered-config-delivery-ai-coding-2026-12-19.md) 为文档真源：

- **L0 平台/通用产品核心**：代码 PR + 测试/schema/migration/audit 门禁，环境级发布；
- **L1 扩展包（Extension Package，EP）**：发布者托管的复合交付物，子类 `package_type = industry | partner | solution`（“行业包”仅作 `industry` 子类别名）；
- **L2 客户化配置（Customizing）**：租户管理员/顾问的声明式配置，走轻量 Customizing / Config Package 或 UI；
- **L3 开发扩展模块（DEM，Developer Extension Module）**：代码/hook 扩展，**不叫扩展包**；可被 L1 作为 `code_extension` artifact 携带；
- **L4 主数据种子 / 主数据**：独立 Seed/导入轨，不进入配置包 apply；
- **L5 交易/运行数据**：不参与配置/扩展包与配置回滚。

### D2 复合交付与物理边界

- 扩展包是**逻辑复合 manifest + 发布/构建工具显式拆物理 component/子包**，运行时禁止自动拆包；物理边界至少区分配置基线、`code_extension` artifact、主数据种子模板引用；
- 配置与代码分轨：代码/hook 走代码发布与扩展注册表；配置基线按 L2 component 语义应用到租户；主数据种子只以引用（`seed_code/version/hash/scope`）出现在扩展包 manifest 中，实际应用走独立 L4 seed 作业；
- `.bip`/BO/视图/菜单/系统枚举仍属 L0 应用元数据交付，不进配置包。

### D3 优先级、覆盖与冲突默认

- 目标优先级链：**平台默认 < 扩展包基线 < 租户客户化覆盖**（实现细节以 Spec §2/§9 为准；属性/特征基线按 Spec §9 决策 6 采用租户物化基线 + `origin`/`source_package_code/version` provenance）；
- 导入/升级默认 **preserve/skip**：保留租户覆盖与租户新增，不自动删除；仅更新未覆盖基线；双方都改标记人工合并；`revert`/`replace`/删除必须显式审批与审计。

### D4 升级与交付模式

- 默认 **pull**；push 仅限安全/低风险补丁子集，需 `push_allowed`、managed 策略允许、发布者审批与灰度；
- 含代码/schema/迁移依赖的升级默认 **stage**（暂存/迁移/校验后切换）；纯配置基线可用 `update`（不删除）；`upgrade` 删除不再包含组件需显式迁移计划与审批；
- 环境级代码发布继续走现有 `staging_round`/`release_gate`/`release_history`；租户配置/扩展包 apply 按 Spec §9 决策 8 使用独立 `package_deployments` 账本并通过 `code_release_id`/`plan_hash` 关联；
- 包格式统一 zip + 规范化 UTF-8 canonical JSON + `MANIFEST.sha256`，复用 `tools/lib/release_manifest.py` 规范，不引入第二套完整性/传输机制。

### D5 文档与代码真源

- 文档真源：分层/术语/component 集合/升级预览/AI-L 与 CD 任务以 [Spec §3/§6.1/§7/§9/§12/§13](./../specs/spec-layered-config-delivery-ai-coding-2026-12-19.md) 为准；ADR-0003 与 §15.15 只保留边界摘要；研究文档只存证据；
- 代码 owner 优先：落码后以代码 owner 模块为唯一真源；Phase 0 守卫由 `meta/tools/rule_model_audit.py` 的 `layered_delivery` / `doc_ssot` / `metadata_driven` 检查与 `meta/tools/layer_acceptance.py` 验收入口执行；
- 冲突优先级：**代码 owner > ADR > 本文/spec 整合方案 > 派生摘要 > 研究**。

## 影响

**正面**
- L0-L5 边界、交付/升级语义与 AI 变更门禁有唯一 ADR 记录，减少文档漂移与跨层误改；
- 扩展包/客户化/主数据/代码扩展分轨，降低升级覆盖客户化或误删数据的风险。

**代价/风险**
- 租户级类型字典、`doc_flow_rule` 元数据与属性基线需要按 CD-2/CD-3/CD-6 迁移，存在改造窗口；
- 包管理/升级预览/账本需按 CD-4/AI-L6/L7/L9 分阶段落码，Phase 0 只落 ADR 与守卫。

## 关联文档

- [ADR-0003 Customizing Transport 与 Document Conversion 边界](./ADR-0003-customizing-transport-and-doc-conversion-boundary.md)
- [多分层配置交付与 AI Coding 细化 Spec](./../specs/spec-layered-config-delivery-ai-coding-2026-12-19.md)
- [规则模型演进 Spec §15.15](./../specs/spec-rule-model-evolution-2026-12-18.md)
- [AI Coding 与多分层交付研究](./../specs/research-ai-coding-layered-delivery-2026-12-19.md)
