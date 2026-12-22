# ADR-0003：Customizing Transport 与 Document Conversion / Copy Control 边界

- 状态：Accepted（2026-12-19）
- 决策人：产品 / 架构（对话确认：`type_definitions` 需要租户级；Customizing 需要通用 transport；Copy Control 归一到 Document Flow 转单规则）
- 关联：[ADR-0002](./ADR-0002-rule-package-alm-boundary.md)、[M9c 研究 §7](./../specs/research-m9c-rule-package-alm-value-2026-12-19.md#7-补充研究customizing-transport-与-document-flow--copy-control-头部产品对照2026-12-19)

## 背景

1. 已确认 `type_definitions` 应改为租户级配置字典，而不是平台共享字典；但不应塞进 M9c `rule_package`。
2. 头部产品（SAP CTS/TMS、Oracle FSM Configuration Packages、Salesforce Metadata/Unlocked Packages、Dynamics Solutions、ServiceNow Update Sets、NetSuite SuiteBundler）均有通用配置/元数据包机制，但不同内容域的部署策略不同。
3. 进一步确认：`doc_type copy control` 是 Document Flow 转单链路的配置侧语义，不应另建平行转单规则引擎；`doc_flow_rule` 当时平台全局无 `tenant_id`，`doc_flow_edges` 已有租户。**现状注（CD-3 后）**：`doc_flow_rule` 已迁入 `meta/schemas/doc_flow_rule.yaml` 并经 `v621__doc_flow_rule_tenant_overrides.py` 支持平台默认(0)+租户覆盖(>0)，以代码/schema 为准；后续能力规划见 `docs/specs/spec-doc-flow-metadata-platform-2026-12-22.md`。
4. **术语校准（2026-12-19 深入研究 Fusion 后）**：ADR 文件名沿用 `customizing-transport`，但实际决策是**轻量 Customizing / Config Package（Export/Import）**；**不建 SAP CTS 式 Transport Request/传输层/TMS landscape/传输锁/路由**。Oracle FSM 也是 Configuration Package `.zip` 导出/导入 + scope 过滤 + 对比报告 + 结果日志，而非 CTS 式 transport。

### 术语约定

- **Customizing / Config Package**：本文后续首选术语，指可导出/导入的配置包（zip/确定性 manifest + dry-run/plan/compare/apply/audit）；
- **Transport**：仅作为历史/广义同义词出现，不代表实现 SAP CTS 的 transport request/landscape 机制。

## 决策

### D1 通用 Customizing / Config Package（轻量 Export/Import，不做重型 CTS Transport）

后续建设通用的 **Customizing / Config Package** 轻量外壳（zip/确定性 manifest、版本、hash、scope/依赖、dry-run、plan/compare、apply、result/audit），由领域 component 提供内容契约与校验器；**Rule Package 只作为 `rule_model` component**，不承担全对象包职责。

**扩展包（Extension Package，L1；原行业/伙伴方案包；子类 `package_type = industry|partner|solution`）是复合交付，不等同于单一 Customizing Package**：可同时包含行业/伙伴/方案代码/元数据/受控扩展 + 扩展包配置基线（component 清单见 Spec §3.2）+ 可选主数据种子模板。实现上采用“逻辑复合 manifest + 物理 component 分类型”（代码、配置、种子各按自身策略/账本；可拆成多个包组件），**平台默认 < 扩展包基线 < 租户客户化覆盖**；扩展包升级不得静默覆盖租户覆盖或删除租户新增配置；租户覆盖不回写扩展包；L3 开发扩展模块不叫“扩展包”，随包交付时作为 `code_extension` artifact。

明确**不做**：transport request 编号/审批流、传输层、系统 landscape/TMS、传输路由、系统级传输锁。参考 Fusion FSM：Configuration Package 导出 `.zip` → 目标上传 → 导入流程，支持 scope 过滤与 Comparison Reports。

导入语义参考 Fusion 并保留安全默认：目标不存在则 create；包不存在而目标存在则**不自动删除**；两边都有且不同则按 component 策略 update/冲突处理；相同则跳过。

首批 component 封闭集合、依赖顺序与各 component 契约见 [Spec §3.2/§3.3](./../specs/spec-layered-config-delivery-ai-coding-2026-12-19.md)，本文不复制完整清单。本 ADR 只固定边界映射：`rule_model` 仅覆盖决策表/命名决策/变体/自定义字段（现 Rule Package 范围）；`doc_conversion` 覆盖 `doc_flow_rule`/Copy Control/转单规则；`type_dictionary` 覆盖租户级 `type_definitions`；`attribute_dictionary` 仅覆盖属性/特征定义、范围与物料组模板（值表 `*_attribute_values` 与 `attribute_promotion` 不入包）；其余 component 以 Spec §3.2 为准。

> **单一事实声明**：以上为边界索引；component 封闭集合/契约/依赖顺序/优先级目标/`predicted_disposition`/任务清单/**设计决策快照**的文档 SSOT 是 [spec-layered-config-delivery-ai-coding-2026-12-19.md](./spec-layered-config-delivery-ai-coding-2026-12-19.md) §3/§6.1/§7/§9/§12/§13；本文不单独维护第二份完整清单；落码后以代码 owner 为准。

不进入 Customizing Transport：
- 平台/应用元数据（`.bip`、BO、视图、菜单、系统枚举）→ 应用版本交付；
- 业务主数据种子 → 独立主数据种子/导入轨；
- 属性/特征值表（`party_attribute_values` / `item_attribute_values` / `batch_attribute_values`）与 `attribute_promotion` → 业务值/平台 schema 迁移通道，不入配置包；
- 业务单据与 `doc_flow_edges` → 运行期租户数据；
- 代码 hooks / 脚本 / 插件 → 代码扩展层。

### D2 组件 apply 策略分账本/分策略

- 配置字典/种子类 component：幂等 create/update、默认不自动删除目标端多余记录、保留租户修改、显式冲突策略（Replace/Merge/Preserve 语义对齐）、dry-run/compare；
- 规则类 component（`rule_model`）：复用 Rule Package 的 draft→activate/rollback/审计；
- 不以单一事务强行统一不同 component 的失败/回滚语义；通用信封负责编排与审计，component owner 负责校验与应用。

### D3 `type_definitions` 租户级

`type_definitions` 按租户级配置字典改造（加 `tenant_id`、租户感知视图、唯一键含 tenant、平台模板/租户开通复制），走代码迁移 + 配置种子，不进 M9c `rule_package`。

### D4 Copy Control 归一到 Document Flow 转单规则

- `doc_type copy control` 视为 `doc_flow_rule` 的配置侧语义（Document Conversion / Copy Control 规则），**不新建平行 copy control 表/引擎**；
- 配置侧（`doc_flow_rule`）：租户级或“平台默认 + 租户覆盖”，承载下推/拉单、分拆/合并、过滤、公式/字段映射（声明式表达式 owner）；
- 运行侧（`doc_flow_edges`）：保持运行数据与追溯账本，不进配置传输；
- hooks / VOFM 式例程：代码扩展层，不进包，不允许租户上传脚本；
- CAP-10 先抽“取号 + 写边 + 余量扣减”共用助手，再做字段映射声明式化与租户覆盖。

### D5 实施顺序与门禁

1. 先抽 CAP-10 共用助手（不依赖租户级改造）；
2. 再推进 `doc_flow_rule` 租户级/覆盖与 `type_definitions` 租户级迁移（20.2/20.4）；
3. 通用 Customizing Transport 外壳在真实多租户/模板分发需求出现后设计与落地；M9c-1/2 仍按 ADR-0002 门禁，但实施时作为 `rule_model` component 对接通用信封。

## 影响

**正面**
- 避免为类型字典、转单规则、规则包各造一套包/传输与 UI；
- 避免 Copy Control 与 `doc_flow_rule` 双引擎、双真源；
- 明确配置/主数据/应用元数据/运行数据的边界。

**代价/风险**
- 通用信封的 component 契约、依赖顺序、冲突策略需要单独设计；
- `type_definitions` 与 `doc_flow_rule` 租户化涉及数据迁移、视图/守卫/缓存与存量规则回归；
- 声明式过滤/公式需要复用并扩展现有表达式 owner，不能引入任意脚本。

## 关联文档

- [ADR-0002 Rule Package / ALM 边界](./ADR-0002-rule-package-alm-boundary.md)
- [M9c 研究 §7 补充研究](./../specs/research-m9c-rule-package-alm-value-2026-12-19.md)
- [AI Coding 与多分层交付研究](./../specs/research-ai-coding-layered-delivery-2026-12-19.md)
- [多分层配置交付与 AI Coding 细化 Spec](./../specs/spec-layered-config-delivery-ai-coding-2026-12-19.md)
- [规则模型演进 Spec §15](./../specs/spec-rule-model-evolution-2026-12-18.md)
- [长期 TODO L20](./../TODO_LONGTERM.md)
