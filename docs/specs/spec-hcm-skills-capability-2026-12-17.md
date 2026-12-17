# HCM 技能与能力（Skills & Capability）实现规格

> 版本：v1.1 · 2026-12-17｜性质：**实现规格（对象 / 状态机 / 规则 / 接口 / 验收）**
> 状态：待评审（草案，未落码）
> 变更：v1.1 采用方案 A「人员技能单真源」：补术语与域边界（§3.3）、资源匹配适配层（§6.8）、回填迁移 v600（§10.3）、资源能力写入守卫（§10.4）及 AC13–AC16；v1.0 初稿。
> 上游：[HCM 后续模块路线图](roadmap-hcm-2026-12-10.md) C2（动态技能图谱）、[人员资质与技能](spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md)（技能域 P1-1 现状）
> 对标：Workday Skills Cloud、SAP SuccessFactors TIH + TechWolf、Oracle Dynamic Skills、Fuel50、Gloat、Phenom、Eightfold AI、Cornerstone / Beamery、Lightcast / ESCO / O*NET、北森 Mavens、Moka BP Eva（2026-12 调研，见 §1.3）
> 定位：把现有 `skills` / `person_skills` / `skill_requirements` 三张表从「可匹配」升级为「**可治理、可验证、可消费**」的技能与能力域：补本体关系与别名、等级描述、证据链与生效等级、核验流程、自助/主管界面、差距与供需分析。

---

## §0 决策摘要（实现契约）

| # | 决策 | 结论 |
|---|---|---|
| D01 | 复用三表 | 不新建技能目录、不建第二份匹配表；`skills` 仍为目录唯一真源，`person_skills` 为持有唯一真源，`skill_requirements` 为要求唯一真源（延续 SS9） |
| D02 | 本体扩展 | `skills` 增 `skill_type / steward_party_id / review_cycle_months / merged_into_skill_id / deprecated_at`；新增 `skill_aliases`（别名/同义词）、`skill_relations`（先修/相关/相邻/替代）、`skill_proficiency_levels`（技能级等级描述，缺省用内置 5 档通用描述） |
| D03 | 等级口径 | 1–5 级不变；`person_skills.level` 仍是**生效等级唯一事实**；新增 `declared_level`（自评申报原值）与 `level_source ∈ {self_declared, evidence_computed, hr_adjusted, migrated}`（`migrated` 仅 v600 回填写入，作为无证据基线），生效等级只由服务写 |
| D04 | 证据链 | 新增 `person_skill_evidences`（证书/测评/课程/项目/工作经历/主管背书/同伴背书/其他），带 `evidence_level`（1–5）与来源权重；仅 `accepted` 且权重 ≥ 0.5 的证据参与生效等级计算 |
| D05 | 证据权重 | 一期内置常量 `EVIDENCE_TYPE_WEIGHTS`（§6.1），不开放租户自定义；二期接领域规则配置。权重同时用于 `confidence`（0–1）展示 |
| D06 | 合并与废弃 | 合并由 `skill_governance_service.merge_skill` 单事务迁移引用并保留审计；`skills.status` 不新增枚举值，废弃 = `status='inactive'` + `deprecated_at` 非空，合并另写 `merged_into_skill_id`；禁止物理删除被引用技能 |
| D07 | 匹配与差距 | 复用 `evaluate_skill_match`；新增 `compute_skill_gaps` 实时计算并聚合多作用域（取最严），不落 gap 表；不写第二份匹配结果 |
| D08 | 要求作用域 | 沿用 `job / position / assignment / org / project / external_engagement` 六类；`job` 仍为软引用（无岗位主数据）；新增 `is_critical` 标记；`task` 作用域留二期 |
| D09 | 外部映射 | 新增 `skill_external_mappings`（lightcast / esco / onet / custom），只做映射不做全量导入；外部税则（3 万+ 条）不作为种子直接灌库 |
| D10 | 权限 | 自定义权限：`skill:manage`（目录/关系/等级描述/合并/废弃）、`skill:verify`（核验证据与人员技能）、`skill:read`（查看团队/分析）；员工自助仅本人 |
| D11 | 自助边界 | 员工可申报技能、上传证据、提交核验、撤回未验证记录；**不能**直接修改已验证等级；修改已申报内容需重走核验 |
| D12 | 核验与调级 | HR/主管在待核验队列接受或驳回证据；接受后同事务重算生效等级；人工调级走 `adjust_level`（必填原因、写审计、`level_source='hr_adjusted'`） |
| D13 | 有效期与复核 | 未填 `expiry_date` 且技能有 `default_validity_months` 时由服务计算；新增幂等批处理 `refresh_person_skill_status(conn, as_of)` 处理 `valid → expiring（30 天内）→ expired`；读取路径（`evaluate_skill_match` / `list_person_skills`）已有过期兜底 |
| D14 | 不变量 | 只有 `is_mandatory` 参与 `allowed` 判定（现有口径）；同作用域同技能多条生效要求按「最严」聚合（§6.5） |
| D15 | 事件 | 通过 outbox 发 `skill.person_skill.verified / skill.evidence.accepted / skill.merged / skill.retired`（与平台既有 outbox 机制一致，无新 MQ） |
| D16 | 元数据驱动 | 5 张新表全部走 `meta/schemas/*.yaml` + 枚举注册 + 迁移 `v599__hcm_skills_metadata.py` + `sync_schema --generate` 快照；扩展字段用 `ALTER TABLE ... ADD COLUMN` 幂等迁移 |
| D17 | 编号 | 不新增业务号段（技能用 `code`，证据用自增 id） |
| D18 | 菜单 | 新增：技能要求（`/object/skill_requirement`）、技能核验（`/hr-core/skills/verification`）、我的技能（`/self-service/skills`）；`skills` 对象菜单沿用现有，缺则补 |
| D19 | 二期 | AI 建议技能与审计（`skill_suggestions`）、任务层（`task` 作用域 + 任务-技能映射）、供需分析报表、学习/继任/招聘消费闭环 |
| D20 | 明确不做 | 全量导入 Lightcast/ESCO 3 万+ 技能；AI 自动改等级；自评/未核验等级直接决定晋升、继任或薪酬；技能匹配结果落表 |
| D21 | 目录通用性 | `skills` 是**平台通用技能目录**（HCM / 资源 / 运营工序 / 绩效 / 招聘 / 内部机会共用），任何域只存 `skills.id` 引用，不复制目录、不建第二份技能表；`skill_type` 承担跨域分类，`category` 保持 HCM 业务分类 |
| D22 | 人员技能单真源（方案 A） | 人员类资源（`resource_kind ∈ {person, external}` 且可解析到 party_type='person'）的技能持有唯一真源 = `person_skills`；`resource_capabilities` 只服务非人员资源（machine/vehicle/tool/facility/site）；`resource_matching_service.match_resources / validate_assignment` 经适配层按资源 kind 分流读取；历史人员行由 `v600` 回填并保留源行，人员类写入返回 409 `resource_capability_person_moved` |
| D23 | 无独立能力/胜任力模型 | 平台不建独立 competency / capability 字典；「通用能力」= `skills.skill_type='capability'`；胜任力模型（岗位能力模型 / 领导力模型）属后续框架层，仅引用 `skills`，本规格不做 |

---

## §1 背景、现状与对标

### 1.1 现状（2026-12-17 已落码）

| 能力 | 位置 | 状态 |
|---|---|---|
| 技能目录（code 唯一、单父树 ≤3 级、分类、有效期月数、状态） | `meta/schemas/skill.yaml`、`meta/services/skill_service.py` | 已落码 |
| 人员技能持有（party 维度、等级 1–5、有效期、验证状态、来源、证据引用字段） | `meta/schemas/person_skill.yaml`、`skill_service.add_person_skill / revoke_person_skill / list_person_skills` | 已落码 |
| 技能要求（六类作用域、min_level、mandatory、require_valid、生效区间） | `meta/schemas/skill_requirement.yaml`、`add/remove/list_skill_requirement` | 已落码 |
| 匹配评估（按作用域/时点，实时读 `person_skills`） | `skill_service.evaluate_skill_match` | 已落码 |
| 内部机会技能匹配（只读 `person_skills`） | `meta/services/internal_opportunity_service.py` | 已落码 |
| 绩效能力项自动带入（读 `skill_requirements`） | `meta/services/performance_admin_service.py::_pull_competency_items` | 已落码 |
| 资质 ↔ 技能单向关联（`qualification_def.skill_id`） | `meta/schemas/qualification_def.yaml` | 已落码 |
| 资源技能持有与资源匹配（`match_resources` / `validate_assignment` 读 `resource_capabilities`） | `meta/schemas/resource_capability.yaml`、`meta/services/resource_matching_service.py` | 已落码（人员类资源与 `person_skills` 存在双真源，本规格方案 A 统一） |

### 1.2 差距

1. **本体薄**：无别名/同义词、无技能间关系（先修/相关/相邻/替代）、无等级行为描述、无技能负责人与复核周期。
2. **证据弱**：只有 `evidence_ref` 单字符串，无结构化证据、无来源权重、无生效等级计算；`level` 由录入方直接给定。
3. **流程缺**：`verification_status` 只有字段没有流程与队列；无自助申报/撤回/提交核验页面；无 HR/主管核验界面。
4. **消费断**：无差距视图（required vs actual vs gap）、无团队/岗位供需分析；技能域没有独立 API 层与前端视图。
5. **治理缺**：无合并/废弃/迁移；无外部税则映射。
6. **人员资源双真源**：`resource_capabilities` 与 `person_skills` 均可记录人员技能持有，资源匹配读前者、绩效/内部机会/匹配评估读后者；本规格以方案 A 统一（§3.3）。

### 1.3 头部产品对标结论（摘要）

| 厂商 | 关键机制 | 本规格吸收 |
|---|---|---|
| Workday Skills Cloud | canonical 技能库 + 租户自维护技能；1–5 级（Beginner→Expert）；Skill Sources（认证/课程/项目/经历/反馈/背书/评分）按来源权重算等级；Skill Profile；岗位标必需/期望/Critical Skills | 证据类型 + 权重 + `evidence_level` 算生效等级；`is_critical`；等级描述表 |
| SAP SuccessFactors TIH + TechWolf | Attributes Library（属性可配熟练度量表、Core/Critical/Trending 标签、attribute steward）；Skills Ontology（技能关系驱动 AI 推荐）；Growth Portfolio | `steward_party_id`、`skill_relations`、等级描述、`skill_type` |
| Oracle Dynamic Skills | Skills Center 基于岗位/兴趣/同事/已有技能建议；同事背书与发展活动；Required Skills = Role skills + Core skills 自动进档案 | 差距视图 + 证据含同事背书；要求来源标注（角色/主管分配）留二期 |
| Fuel50 | Skills Ontology（数千条，含定义/等级描述/发展建议）；技能分层（specialist skill / capability / technology）；Personalized Skill Library Co-Pilot | `skill_type` 四类；等级描述；别名（AI 生成定义留二期） |
| Gloat / Phenom / Eightfold | 从岗位/简历/项目/任务上下文推断技能；任务本体连接角色-任务-技能-熟练度 | 二期 AI 建议与任务层；一期先建结构化证据与关系底座 |
| Lightcast / ESCO / O*NET | 外部技能税则（约 3.2 万 / 1.4 万技能；3 层结构；4 周刷新） | 只做 `skill_external_mappings` 映射，不做全量导入 |

---

## §2 范围与边界

### 2.1 本期交付（P0 + P1）

**P0（技能底座）**
1. 技能本体扩展：`skill_type`、负责人、复核周期、别名表、关系表、等级描述表、合并/废弃。
2. 证据链与等级：`person_skill_evidences`、生效等级计算、置信度、`level_source`。
3. 核验流程：员工申报 → 待核验 → 接受/驳回 → 重算等级；人工调级。
4. API：自助 `/api/v1/self/skills*`、管理 `/api/v1/skills/*`（核验队列、合并、废弃、匹配、差距）。
5. 前端：我的技能（自助）、技能核验队列（HR/主管）、技能要求管理、技能目录管理入口。
6. 元数据与迁移：5 张新表 YAML + 枚举 + 迁移 v599 + 契约测试。

**P1（消费闭环）**
7. 差距视图聚合多作用域（岗位/组织/任职/项目），团队技能盘点（主管视角）。
8. 外部税则映射维护（管理端 CRUD，不做导入）。
9. 消费接入：B4 培训（课程-技能映射后回写 `training` 来源持有）、B3 绩效能力项读取等级与差距提示（只读，不回写）、B2 招聘/内部机会读取技能匹配（沿用现有只读）。
10. 批量刷新任务：`refresh_person_skill_status` 定时/手动触发。
11. 人员类资源技能统一（方案 A）：适配层让 `match_resources / validate_assignment` 对人员类资源读 `person_skills`、非人员资源维持 `resource_capabilities`；`v600` 回填历史人员行；人员类写入守卫。

### 2.2 非范围（本期不做）

- AI 建议技能 / 技能推断 / 自动合并（`skill_suggestions` 表留二期）。
- 任务层（`task` 作用域、任务-技能映射）。
- 供需分析大屏、学习目录冷点分析、继任/职业发展路径。
- 外部税则全量导入与自动映射。
- 技能等级直接驱动晋升/薪酬/继任（仅提供事实，不写决策规则）。
- 技能认证/发证流程（资质域负责，技能通过 `qualification_def.skill_id` 单向引用）。
- 非人员资源的能力模型（设备能力参数、产能建模、排班/劳动力供需优化）不在本期；`resource_capabilities` 非人员部分保持现状，仅做读取适配。
- 独立胜任力模型 / 领导力模型框架（后续引用 `skills` 的 `competency_model*`，见 D23）。

---

## §3 对象模型

### 3.1 关系图（文字）

```text
skills (目录)
 ├─ parent_id ──────────▶ skills（单父树 ≤3 级）
 ├─ skill_aliases（别名/同义词）
 ├─ skill_relations（from_skill_id → to_skill_id，类型：prerequisite/related/adjacent/alternative）
 ├─ skill_proficiency_levels（技能级 1–5 等级描述）
 ├─ skill_external_mappings（外部税则映射）
 ├─ skill_requirements（作用域要求：job/position/assignment/org/project/external_engagement）
 └─ person_skills（持有人 party 的技能持有）
      ├─ level（生效等级）/ declared_level / level_source
      └─ person_skill_evidences（证据：类型/等级/权重/状态）
```

### 3.2 表清单

| 表 | 类型 | 说明 |
|---|---|---|
| `skills` | 扩展 | 增 5 列（§4.1） |
| `person_skills` | 扩展 | 增 2 列（§4.2） |
| `skill_requirements` | 扩展 | 增 1 列（§4.3） |
| `skill_aliases` | 新增 | 别名/同义词，用于搜索与合并 |
| `skill_relations` | 新增 | 技能关系 |
| `skill_proficiency_levels` | 新增 | 技能级等级描述 |
| `person_skill_evidences` | 新增 | 结构化证据 |
| `skill_external_mappings` | 新增（P1） | 外部税则映射 |

### 3.3 术语、真源与域边界（方案 A）

#### 术语表

| 术语 | 含义 | 平台载体 |
|---|---|---|
| 技能（skill） | 可被定义、评定等级、被要求/持有的能力单元；**平台通用目录**，不限于 HCM | `skills`（唯一目录） |
| 技能分类（category） | HCM 业务分类：`trade / certification / language / soft`（保持不变） | `skills.category` |
| 技能类型（skill_type） | 跨域分类：`specialist / capability / technology / knowledge`；`capability` 即通用能力（沟通、协作等），不是另一张模型表 | `skills.skill_type` |
| 能力 / 胜任力（capability / competency） | 本规格统一用技能目录表达，不建独立 competency 字典；胜任力模型（岗位能力模型/领导力模型）属后续框架层，只引用 `skills` | 无独立表 |
| 人员技能持有 | 某自然人（`party_type='person'`）对某技能的有效等级与验证事实 | `person_skills`（唯一真源） |
| 资源技能持有（resource_capability） | 非人员资源（设备/车辆/工具/场地/站点）具备的技能/资质；人员类资源不再以它为准 | `resource_capabilities`（仅非人员资源） |
| 技能要求 | 岗位/职位/任职/组织/项目/外部合作的技能门槛 | `skill_requirements`（HCM 侧） |
| 工序技能要求 | 运营作业工序需要资源具备的技能与等级 | `operation_resource_requirements`（运营侧，独立表，引用 `skills`） |

#### 真源矩阵

| 事实 | 唯一真源 | 读取方 |
|---|---|---|
| 技能目录 | `skills` | HCM / 资源 / 运营工序 / 绩效 / 招聘 / 内部机会 |
| 人员技能持有（等级/有效期/验证） | `person_skills` | 自助 / 核验 / 绩效 / 内部机会 / 差距 / **资源匹配（人员类）** |
| 非人员资源技能持有 | `resource_capabilities` | 资源匹配（非人员类） |
| 人员资源 → 持有人 | `resources.person_ref → person_profiles.id → person_profiles.party_id`（空则回退 `resources.party_id`） | 资源匹配适配层 |
| 外部人员资源 → 持有人 | `resources.party_id`（`resource_kind='external'`，要求 `party_type='person'`） | 资源匹配适配层 |
| HCM 技能要求 | `skill_requirements` | 绩效能力项 / 差距 / 匹配评估 |
| 工序技能要求 | `operation_resource_requirements` | 作业计划 / 指派校验 |

#### 方案 A 规则

- **R1 单一目录**：任何域引用技能一律存 `skills.id`，不复制目录、不建第二份技能表；非 HCM 域用 `skill_type` 区分用途。
- **R2 人员持有单真源**：`resource_kind ∈ {person, external}` 且可解析到 person party 的资源，其技能持有只读 `person_skills`；`resource_capabilities` 中的人员行降级为历史遗留，不再作为匹配依据（适配层忽略）。
- **R3 非人员资源不变**：`resource_kind ∈ {machine, vehicle, tool, facility, site}` 继续读 `resource_capabilities`（`valid_from/valid_to` 窗口、`level`、`certification_ref`、`verified_*` 口径全部不变）。
- **R4 适配层唯一读取口**：`resource_matching_service` 经 `skill_holding_adapter`（§6.8）读取持有，不在业务服务里各写一套 SQL；人员分支口径与 `evaluate_skill_match` 一致：`status NOT IN ('revoked','suspended')` 且 `(expiry_date IS NULL OR expiry_date >= as_of)`，`level` 取 `person_skills.level`；未核验持有沿用既有口径参与匹配（§6.1 末条）。
- **R5 人员类写入拦截**：`resource_capabilities` 新增/修改前校验资源 kind；人员/外部且可解析资源返回 409 `resource_capability_person_moved`，提示改用人员技能（自助申报/核验）；非人员资源 CRUD 照旧；删除遗留人员行允许。
- **R6 历史回填**：`v600__hcm_skills_resource_capability_backfill.py` 把可解析的人员类 `resource_capabilities` 回填为 `person_skills`（§10.3），幂等、可对账、不删源行。
- **R7 运营工序**：`operation_resource_requirements` 仍以 `required_skill_id → skills` 表达要求；`validate_assignment` 按资源 kind 走适配层，人员资源不再因只维护 `person_skills` 而误报 `SKILL_NOT_VERIFIED`（warning 码不变）。
- **R8 劳动力规划（路线图 C2 / Workforce Modeling，未实现）**：未来供给 = `person_skills`（内部员工 + 外部人员 party），需求 = `skill_requirements`（org/position；task 二期）；不新建技能/能力模型；非人资源产能不进入劳动力供需。

---

## §4 对象字段契约

> 通用约定：主键 `integer` 自增；带 `aspects: [audit_aspect]`；`created_at / updated_at` 由服务写；YAML 文件放 `meta/schemas/`，表名与 `generated_schema.sql` 逐字一致。

### 4.1 `skills` 扩展字段（`meta/schemas/skill.yaml`）

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `skill_type` | string(16) | 是 | `specialist` | 枚举 `skill_type`：`specialist`（专业技能）/ `capability`（通用能力）/ `technology`（技术/工具）/ `knowledge`（知识）；与既有 `category` 并存，`category` 保持业务分类不变 |
| `steward_party_id` | integer | 否 | NULL | 技能负责人（party.id，通常为 HR 或领域专家） |
| `review_cycle_months` | integer | 否 | NULL | 复核周期（月，≥1）；用于计算 `person_skills.next_review_date` |
| `merged_into_skill_id` | integer | 否 | NULL | 合并目标技能（`skills.id`）；非空时本技能 `status='inactive'` |
| `deprecated_at` | datetime | 否 | NULL | 废弃时刻；非空表示已废弃 |

**只读约束**：`status`、`merged_into_skill_id`、`deprecated_at` 为 `readonly_always`，只由 `skill_governance_service` 写。

### 4.2 `person_skills` 扩展字段（`meta/schemas/person_skill.yaml`）

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `declared_level` | integer | 否 | NULL | 申报等级（1–5，自评或录入时原值） |
| `level_source` | string(20) | 是 | `self_declared` | 枚举 `person_skill_level_source`：`self_declared` / `evidence_computed` / `hr_adjusted` / `migrated`（仅 v600 回填写入） |

**只读约束**：`level`、`declared_level`、`level_source`、`status`、`verification_status`、`verification_source`、`verified_at`、`verified_by`、`next_review_date` 一律 `readonly_always`（服务写）。`evidence_ref` 保留兼容，新证据走 `person_skill_evidences`。

### 4.3 `skill_requirements` 扩展字段（`meta/schemas/skill_requirement.yaml`）

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `is_critical` | boolean | 是 | false | 关键技能标记（对标 Workday Critical Skills；用于差距排序与高亮，不影响 `allowed`） |

### 4.4 新表 `skill_aliases`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 主键 |
| `skill_id` | integer | 是 | 所属技能（`skills.id`，服务校验存在） |
| `alias` | string(128) | 是 | 别名/同义词原文 |
| `normalized_alias` | string(128) | 是 | 规范化文本（去首尾空格、转小写、全角转半角），服务计算 |
| `locale` | string(16) | 否 | 语言区域（如 `zh-CN` / `en`） |
| `source` | string(16) | 是 | 枚举 `skill_alias_source`：`manual` / `import` / `ai`，默认 `manual` |
| `created_at` / `updated_at` | datetime | — | 审计时间 |

唯一约束：`(skill_id, normalized_alias)`；索引：`normalized_alias`。
规则：同一租户内 `normalized_alias` 不得同时指向两个不同技能（服务层校验，报 `skill_alias_conflict`）。

### 4.5 新表 `skill_relations`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 主键 |
| `from_skill_id` | integer | 是 | 源技能 |
| `to_skill_id` | integer | 是 | 目标技能 |
| `relation_type` | string(16) | 是 | 枚举 `skill_relation_type`：`prerequisite`（先修）/ `related`（相关）/ `adjacent`（相邻）/ `alternative`（替代） |
| `strength` | real | 否 | 关系强度 0–1，默认 1.0（`adjacent` 推荐排序用） |
| `description` | string(255) | 否 | 说明 |

唯一约束：`(from_skill_id, to_skill_id, relation_type)`；索引：`from_skill_id`、`to_skill_id`。
规则：`from ≠ to`；`prerequisite` 必须无环（DAG）；`related/adjacent/alternative` 存储有向，查询时双向取（`(from=A,to=B) OR (from=B,to=A)`）。

### 4.6 新表 `skill_proficiency_levels`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 主键 |
| `skill_id` | integer | 是 | 技能（`skills.id`） |
| `level` | integer | 是 | 1–5 |
| `label` | string(40) | 是 | 等级标签（如「了解」「熟练」「精通」） |
| `description` | text | 否 | 等级定义 |
| `behavior_indicators` | text | 否 | 行为指标（分条文本） |

唯一约束：`(skill_id, level)`。
缺省：技能无专属描述时，读取接口回落到服务内置 `DEFAULT_PROFICIENCY_LEVELS`（1 入门 / 2 基础 / 3 熟练 / 4 精通 / 5 专家），不落库。

### 4.7 新表 `person_skill_evidences`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 主键 |
| `person_skill_id` | integer | 是 | 所属持有记录（`person_skills.id`） |
| `holder_party_id` | integer | 是 | 持有人 party（冗余，查询用，服务从持有记录带出） |
| `evidence_type` | string(24) | 是 | 枚举 `skill_evidence_type`：`certificate` / `assessment` / `course` / `project` / `work_history` / `endorsement_manager` / `endorsement_peer` / `other` |
| `title` | string(200) | 是 | 证据标题 |
| `issuer` | string(200) | 否 | 颁发/来源机构 |
| `evidence_date` | date | 是 | 证据发生/取得日期 |
| `evidence_level` | integer | 是 | 该证据可支撑的等级（1–5） |
| `weight` | real | 是 | 权重（默认取 `EVIDENCE_TYPE_WEIGHTS[evidence_type]`，服务写） |
| `status` | string(16) | 是 | 枚举 `skill_evidence_status`：`pending` / `accepted` / `rejected` / `expired`，默认 `pending` |
| `source_system` | string(32) | 否 | 来源系统（如 `training` / `recruiting` / `manual`） |
| `source_ref` | string(128) | 否 | 来源业务引用（课程结业 id、证书编号等） |
| `file_ref` | string(512) | 否 | 附件引用（复用平台附件机制） |
| `verified_by` | integer | 否 | 核验人 party.id |
| `verified_at` | datetime | 否 | 核验时刻 |
| `reject_reason` | string(255) | 否 | 驳回原因 |
| `created_at` / `updated_at` | datetime | — | 审计时间 |

索引：`(person_skill_id, status)`、`(holder_party_id)`。
服务层去重：同一 `(person_skill_id, evidence_type, source_ref, evidence_date)` 且 `source_ref` 非空时拒绝重复录入（报 `skill_evidence_duplicate`）。

### 4.8 新表 `skill_external_mappings`（P1）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 主键 |
| `skill_id` | integer | 是 | 内部技能（`skills.id`） |
| `taxonomy` | string(16) | 是 | 枚举 `skill_external_taxonomy`：`lightcast` / `esco` / `onet` / `custom` |
| `external_code` | string(64) | 是 | 外部编码 |
| `external_name` | string(200) | 否 | 外部名称快照 |
| `confidence` | real | 否 | 映射置信度 0–1 |
| `mapped_at` | datetime | 否 | 映射时间 |

唯一约束：`(skill_id, taxonomy, external_code)`。

### 4.9 新增枚举组

| 枚举组 | 值 |
|---|---|
| `skill_type` | `specialist` / `capability` / `technology` / `knowledge` |
| `skill_relation_type` | `prerequisite` / `related` / `adjacent` / `alternative` |
| `skill_alias_source` | `manual` / `import` / `ai` |
| `person_skill_level_source` | `self_declared` / `evidence_computed` / `hr_adjusted` / `migrated` |
| `skill_evidence_type` | `certificate` / `assessment` / `course` / `project` / `work_history` / `endorsement_manager` / `endorsement_peer` / `other` |
| `skill_evidence_status` | `pending` / `accepted` / `rejected` / `expired` |
| `skill_external_taxonomy` | `lightcast` / `esco` / `onet` / `custom` |

既有 `person_skill_status` / `person_skill_verification_status` / `person_skill_verification_source` / `person_skill_source` / `skill_requirement_scope_type` 不变。

---

## §5 状态机与流程

### 5.1 技能生命周期（`skills.status`）

```text
active ──停用──▶ inactive ──启用──▶ active
   │                │
   └──合并/废弃─────┴──▶ inactive + deprecated_at + merged_into_skill_id（终态，不可再启用）
```

- 停用（普通）：`status='inactive'`，不写 `deprecated_at`，可重新启用。
- 合并（`merge_skill`）：终态，`status='inactive'` + `deprecated_at` + `merged_into_skill_id`。
- 废弃（`retire_skill`）：终态，`status='inactive'` + `deprecated_at`，无 `merged_into_skill_id`。
- 终态技能不可新增要求（已有校验 `skill_inactive`），不可作为合并目标；既有 `person_skills` 保留，但不再参与新要求匹配（除非合并迁移到目标技能）。
- 终态保护：`deprecated_at` 非空时，`update_skill` / 通用 CRUD 拒绝将 `status` 改回 `active` 或修改 `parent_id`（报 `skill_deprecated`）；`deactivate_skill` 对终态幂等返回。

### 5.2 人员技能持有与核验流程

```text
[员工申报] ──▶ person_skills(status=unverified, verification_status=not_verified, level_source=self_declared)
   │
   ├─ 员工提交核验（需 ≥1 条证据或已有 evidence_ref）──▶ verification_status=pending
   │        │
   │        ├─ 核验通过（verify_person_skill）──▶ verification_status=verified, verification_source∈{hr,issuer,third_party}
   │        │        └─ 同事务 recalculate_level：有合格证据 → level_source=evidence_computed，status=valid（或 expiring）
   │        │        无合格证据 → 保持 declared_level，level_source=self_declared，status=valid
   │        │
   │        └─ 核验驳回（reject_person_skill）──▶ verification_status=failed，保留记录，可补充证据后重新提交
   │
   └─ 员工撤回（仅 unverified 且 not_verified/failed）──▶ 物理删除该持有记录（无证据时）或报错需先删证据
```

- 持有 `status` 派生规则（`refresh_person_skill_status` 与读取兜底一致）：
  - `revoked` / `suspended` 由管理动作写入，不被刷新覆盖；
  - `expiry_date < as_of` → `expired`；
  - `as_of ≤ expiry_date ≤ as_of + 30 天` → `expiring`；
  - 其余已核验 → `valid`；未核验保持 `unverified`。
- 员工修改 `unverified` 记录（等级/取得日/到期日）允许，写审计；`verified` 记录任何修改须走 `adjust_level` 或先撤销再重报。

### 5.3 证据生命周期（`person_skill_evidences.status`）

```text
pending ──接受──▶ accepted（写 verified_by/verified_at；同事务重算持有等级）
   │
   ├──驳回──▶ rejected（写 reject_reason；不参与计算）
   │
   └──到期（evidence_date + 技能有效期或复核周期 < as_of）──▶ expired（批处理写，不参与计算）
```

- 证据由员工/HR/主管/接口创建，默认 `pending`；`endorsement_manager` / `endorsement_peer` 由背书人创建时可直接 `accepted`（需对应权限/身份校验，见 §9）。
- 接受/驳回后不可改回；被 `accepted` 的证据若需作废，走 `revoke_person_skill`（整条持有撤销）或新增一条 `rejected` 说明并由 HR 调级。

---

## §6 业务规则与算法

### 6.1 证据权重与生效等级计算

| evidence_type | 默认权重 | 可直接支撑等级 |
|---|---|---|
| `certificate` | 1.0 | 是 |
| `assessment` | 1.0 | 是 |
| `course` | 0.8 | 是 |
| `project` | 0.8 | 是 |
| `work_history` | 0.6 | 是 |
| `endorsement_manager` | 0.5 | 是 |
| `endorsement_peer` | 0.3 | 否（仅置信度） |
| `other` | 0.2 | 否（仅置信度） |

`recalculate_level(conn, person_skill_id, actor=None)`（唯一写 `person_skills.level/level_source` 的函数）：

```text
qualifying = evidences where person_skill_id = ? and status = 'accepted' and weight >= 0.5
if qualifying 非空:
    level = max(evidence_level)          # 1–5
    level_source = 'evidence_computed'
elif 存在人工调级/迁移基线（level_source in ('hr_adjusted', 'migrated') 且未被新证据覆盖）:
    level = 保持原值（人工调级值 / 迁移基线）
    level_source = 保持原值
else:
    level = declared_level or level（既有值）
    level_source = 'self_declared'
confidence = min(1.0, Σ weight of accepted evidences)   # 仅计算展示，不落库（读取时现算）
```

- 人工调级 `adjust_level(conn, person_skill_id, level, reason, actor)`：写 `level`、`level_source='hr_adjusted'`、`declared_level` 不变，写审计与原因；后续若有新证据 `accepted`，重算以证据为准（`hr_adjusted` 被覆盖并在审计中记录前后值）。
- 读取接口返回 `confidence` 与 `evidence_count`（现算，不落列）。
- 未核验（`verification_status != 'verified'`）的持有不参与 `evaluate_skill_match` 的 `matched` 判定？——**保持现有口径不变**：`evaluate_skill_match` 只看 `status/expiry/level`，不强制要求 verified；差距视图对未核验项返回 `unverified=true` 提示。该口径写入 §6.4 说明，避免影响既有测试。

### 6.2 有效期与复核日期

- 新增持有：若 `expiry_date` 为空且技能 `default_validity_months` 非空 → `expiry_date = acquired_date + N 月`（月末对齐：`dateutil` 不可用时按日累加并 clamp 到月末）。
- `next_review_date`：优先 `expiry_date`；否则若技能 `review_cycle_months` 非空 → `acquired_date + M 月`；否则 NULL。
- 员工申报可填更早的 `expiry_date`，不得晚于服务计算的上限（报 `person_skill_expiry_exceeds_default`）。
- `refresh_person_skill_status(conn, as_of=None)`：幂等扫描所有未撤销/暂停持有，按 §5.2 派生 `status`；返回 `{scanned, updated, expired, expiring}`；由管理端手动触发或定时任务调用，不提交事务。

### 6.3 合并规则 `merge_skill(conn, from_skill_id, to_skill_id, actor)`

同事务完成，任一步失败整体回滚：

1. 校验：两者存在且不同；`from` 非终态（未合并/未废弃）；`to` 为 `active`；`to` 不是 `from` 的后代或父级（避免树结构破坏）。
2. `person_skills` 迁移：
   - 若持有人（`holder_party_id`）在 `to` 已有持有 → 保留等级高者（同等级取 `acquired_date` 早者），被合并记录置 `status='revoked'` 并保留（不物理删），写审计；
   - 否则改 `skill_id = to_skill_id`；若改后触发 `(holder_party_id, skill_id, acquired_date)` 唯一冲突，按上一条冲突处理。
3. `skill_requirements` 迁移：同 `(scope_type, scope_id, effective_start_date)` 在 `to` 已存在 → 合并为更严（`min_level = max`，`is_mandatory/is_require_valid/is_critical` 取 OR），删除 `from` 行；否则改 `skill_id = to_skill_id`。
4. `skill_relations`：`from` 的出边/入边改指向 `to`，去掉自环与重复；`prerequisite` 改后若成环则拒绝合并（报 `skill_relation_cycle`）。
5. `skill_aliases`：`from` 的 `name` 与别名并入 `to` 的别名（规范化后冲突则跳过）。
6. `skill_proficiency_levels`：`to` 无该等级描述且 `from` 有时迁移，冲突保留 `to`。
7. `from`：`status='inactive'`、`deprecated_at=now`、`merged_into_skill_id=to`。
8. 写审计 + outbox `skill.merged`（payload：`from_skill_id, to_skill_id, moved_person_skills, revoked_duplicates, moved_requirements, actor`）。

`retire_skill(conn, skill_id, reason, actor)`：仅当无生效中要求（`effective_end_date` 为空或 ≥ 今天）且无 `active` 子技能时允许；否则报 `skill_retire_has_active_references`。执行：`status='inactive'`、`deprecated_at=now`；既有持有保留。写审计 + outbox `skill.retired`。

### 6.4 匹配与差距

- `evaluate_skill_match` 保持不变（返回 `allowed / matched_skill_ids / missing_skill_ids / reasons`）。
- 新增 `compute_skill_gaps(conn, holder_party_id, scopes, as_of=None)`：
  - `scopes: [{scope_type, scope_id}]`，默认由调用方传入（自助页传当前员工 `position_id` / `org_id` / 进行中 `assignment`）；去重。
  - 对每个 scope 取生效要求，按 `skill_id` 聚合（同技能多作用域取最严：`required_level = max(min_level)`，`is_mandatory = OR`，`is_critical = OR`，`is_require_valid = OR`，`scope_refs` 全部保留）。
  - 读取 `person_skills` 最新有效持有（复用 `_latest_skill_holding` + 过期兜底），产出每项：

```json
{
  "skill_id": 5,
  "skill_code": "WELD",
  "skill_name": "焊接",
  "required_level": 3,
  "actual_level": 2,
  "gap": 1,
  "is_mandatory": true,
  "is_critical": false,
  "status": "level_insufficient",
  "blocking": true,
  "scope_refs": [{"scope_type": "position", "scope_id": 3}],
  "verified": true
}
```

  - `status ∈ {met, missing, level_insufficient, expired, invalid, optional_missing}`；`gap = max(0, required_level - actual_level)`（无要求等级时 `required_level=null, gap=null`）。
  - 返回 `{holder_party_id, as_of, items, summary: {total, met, missing, insufficient, blocking}}`；按 `blocking desc, is_critical desc, gap desc, skill_id asc` 排序。
  - 纯读、不落表；`allowed = 无 blocking 项`（与 `evaluate_skill_match` 同口径：仅 mandatory 计入 blocking；`expired/invalid` 在 `is_require_valid` 为真时 blocking）。
- 团队盘点 `team_skill_overview(conn, org_id, as_of=None)`：按组织成员投影聚合每项技能的持有人数、平均等级、缺口人数（P1；返回 `[{skill_id, skill_name, required_by_roles, holders, avg_level, gap_holders}]`，只读）。

### 6.5 要求优先级与冲突

- 同一 `(skill_id, scope_type, scope_id, effective_start_date)` 唯一（既有约束）。
- 同一作用域同一技能存在多条生效要求（不同起始日）→ 取 `effective_start_date` 最大者；差距聚合时跨作用域取最严（§6.4）。
- `min_level = NULL` 表示只要求「具备该技能（有效）」，不设等级门槛。
- `is_critical` 不影响 `allowed`，只影响排序与提示。

### 6.6 树与关系约束

- 技能树：单父、≤3 级、防环（既有 `_validate_parent` 保持）。
- 关系：`from ≠ to`；`prerequisite` 有向无环（新增/修改时 DFS 检测）；`related/adjacent/alternative` 允许双向重复存储由服务规范化（同一对技能同类型只存一条，按 `from_skill_id < to_skill_id` 归一）。

### 6.7 搜索与别名

- 技能搜索（管理端/自助申报选择器）匹配：`code`、`name`、`normalized_alias`；返回按 `name 精确 > alias 精确 > 前缀 > 包含` 排序；仅返回 `status='active'`（管理端可看 inactive）。
- 申报时输入名称若命中唯一别名 → 提示对应技能；不自动创建技能。

### 6.8 资源技能读取适配（方案 A 实现细节）

新增 `meta/services/skill_holding_adapter.py`，对外只暴露两个读函数：

```text
list_resource_skill_holdings(conn, resource_id, as_of=None) -> List[HoldingView]
get_resource_skill_level(conn, resource_id, skill_id, as_of=None) -> Optional[int]
```

`HoldingView = {skill_id, level, valid_from, valid_to, source: 'person_skill'|'resource_capability', verification_status, certification_ref, resolution}`。

**持有人解析顺序**（读 `resources` 行，租户隔离用 `apply_tenant_scope`）：

| resource_kind | 解析 | 分支 |
|---|---|---|
| `person` | `person_ref → person_profiles.party_id`；`person_ref` 空则回退 `resources.party_id` | 人员分支（`person_skills`） |
| `external` | `resources.party_id`（须为 person party） | 人员分支（`person_skills`） |
| `machine / vehicle / tool / facility / site` | — | 非人员分支（`resource_capabilities`，逻辑不变） |
| `person/external` 但解析不到 party | — | **legacy 回退**：读 `resource_capabilities`（兼容回填前数据），`resolution='legacy_fallback'` |

**人员分支 SQL**：

```sql
SELECT skill_id, level, acquired_date, expiry_date, status, verification_status, evidence_ref
FROM person_skills
WHERE holder_party_id = ?
  AND status NOT IN ('revoked', 'suspended')
  AND (expiry_date IS NULL OR substr(expiry_date, 1, 10) >= ?)   -- as_of
```

同一技能多条持有：取 `level` 最高，其次 `expiry_date` 最晚（NULL 视为最晚）。

**`match_resources` 改造**：

- 候选资源筛选不变（`is_active`、资源有效期、`group_id`、`resource_kind`、租户条件）；无 `skill_id` 时保持按 `r.code ASC`。
- 有 `skill_id` 时：先取候选集，再 `_batch_holding_levels(conn, candidates, skill_id, as_of)` 按 kind 分组批量查询（非人员一条 `resource_capabilities ... resource_id IN (...)`；人员一条 `person_skills ... holder_party_id IN (...)`），得到 `{resource_id: level}`；`min_level` 非空则过滤 `level >= min_level`；排序 `level DESC, r.code ASC`；返回项键名与既有完全一致。
- 行为差异仅在于：人员类资源以 `person_skills` 为准（`resource_capabilities` 人员行不再影响结果）；非人员资源结果与既有一致。

**`validate_assignment` 改造**：

- 校验工序 `required_skill_id` 时改调 `get_resource_skill_level(conn, resource_id, required_skill_id, as_of=assignment_date)`，返回空则仍报 warning `SKILL_NOT_VERIFIED`（码不变）；人员资源读 `person_skills`，非人员资源读 `resource_capabilities`。

**兼容与测试**：

- 既有 `meta/tests/service/resource/test_resource_matching_service.py` 必须全绿；夹具中「person 资源 + `resource_capabilities` 行」的用例改为在 `person_skills` 造数，legacy 回退与回填另建用例（§12）。

---

## §7 服务与模块

### 7.1 单一事实唯一写入口

| 事实 | 唯一写入口 | 禁止 |
|---|---|---|
| `skills.status / merged_into_skill_id / deprecated_at` | `skill_governance_service.merge_skill / retire_skill`（普通启停沿用 `update_skill` / `deactivate_skill`，终态不可改） | 通用 CRUD 直改终态字段；物理删除被引用技能 |
| `skills` 扩展字段（`skill_type/steward/review_cycle`） | 既有 `create_skill / update_skill` 扩展参数 + 通用 CRUD（非只读字段） | 绕过服务写 `merged_into_skill_id` |
| `person_skills.level / level_source / declared_level` | `skill_evidence_service.recalculate_level`（接受证据/核验/调级后同事务调用） | CRUD 直写 `level`；前端传 `level` 直接生效 |
| `person_skills.verification_status / verified_at / verified_by / verification_source` | `skill_evidence_service.verify_person_skill / reject_person_skill` | 通用 CRUD 直改 |
| `person_skills.status` | 既有 `skill_service.add_person_skill / revoke_person_skill` + `refresh_person_skill_status` | CRUD 直写 |
| `person_skill_evidences.status / weight / verified_*` | `skill_evidence_service.create_evidence / accept_evidence / reject_evidence / expire_evidences` | CRUD 直写状态或权重 |
| `skill_requirements` | 既有 `skill_service.add_skill_requirement / remove_skill_requirement` + merge 迁移 | 直接 INSERT；`is_critical` 随创建/更新服务写 |
| 匹配/差距结果 | 实时计算（`evaluate_skill_match / compute_skill_gaps`） | 建 gap/匹配表或缓存列 |
| 人员技能持有（含资源匹配视角） | `person_skills`（人员类资源经 `skill_holding_adapter` 读取） | 在 `resource_capabilities` 为 person/external 资源写技能行；直接改 `person_skills.level` |
| 非人员资源技能持有 | `resource_capabilities`（既有服务/CRUD） | 为人员类资源写入（守卫 409 `resource_capability_person_moved`） |

### 7.2 模块骨架

```text
meta/services/skill_service.py（扩展）
  ├─ 既有：create/update_skill、add/revoke/list_person_skills、add/remove/list_skill_requirements、evaluate_skill_match
  ├─ 新增：refresh_person_skill_status、compute_skill_gaps、team_skill_overview、search_skills(含别名)
  └─ 依赖：skill_governance_service（别名校验）、skill_evidence_service（等级读取）

meta/services/skill_evidence_service.py（新增）
  ├─ create_evidence / accept_evidence / reject_evidence / expire_evidences
  ├─ verify_person_skill / reject_person_skill / adjust_level / submit_for_verification
  ├─ recalculate_level（唯一写 level/level_source）
  ├─ serialize_person_skill_for（含 confidence/evidence_count/等级描述）
  └─ 依赖：outbox、audit、skill_service（持有读取）

meta/services/skill_governance_service.py（新增）
  ├─ add/update/delete alias；add/remove relation（含环检测）
  ├─ set_proficiency_levels（批量 upsert 技能级 1–5 描述）
  ├─ merge_skill / retire_skill
  ├─ add/remove external mapping（P1）
  └─ 依赖：audit、outbox、skill_service

meta/services/skill_holding_adapter.py（新增，方案 A）
  ├─ list_resource_skill_holdings / get_resource_skill_level
  ├─ _resolve_holder_party（resources.person_ref → person_profiles.party_id；external → resources.party_id）
  └─ 依赖：employee_service.resolve_resource_employee（取 holder_ref_id 用）、tenant scope

meta/services/resource_matching_service.py（修改，方案 A）
  ├─ match_resources：按资源 kind 经适配层批量取等级、过滤 min_level、排序
  └─ validate_assignment：required_skill_id 校验改走 get_resource_skill_level

meta/services/resource_capability_guard.py（新增，方案 A 写入守卫）
  └─ 人员/外部可解析资源写 resource_capabilities → 409 resource_capability_person_moved（参考 sales_config_guard_interceptor 模式注册）

meta/api/skill_api.py（新增，蓝图 skill_bp）
  ├─ /api/v1/skills/*：核验队列、证据接受/驳回、verify/reject/adjust、合并、废弃、关系/别名/等级描述/映射、匹配、差距、团队盘点
  └─ 依赖：skill_service / skill_evidence_service / skill_governance_service

meta/api/self_service_api.py（扩展）
  └─ /api/v1/self/skills*：我的技能、申报、修改、撤回、上传证据、提交核验、我的差距

src/views/self-service/SkillsView.vue（新增）
src/views/hcm/skills/VerificationView.vue（新增，技能核验队列）
src/views/hcm/skills/SkillRequirementView.vue（新增或复用元数据列表）
```

约束：服务层不提交事务（与现有 `skill_service` 同口径，调用方 commit/rollback）；控制器只做参数解析 + 调服务 + 包响应；`skill_evidence_service` 不反向依赖 API。

### 7.3 事件（outbox）

| 事件 | 触发 | 载荷（最小） |
|---|---|---|
| `skill.person_skill.verified` | `verify_person_skill` | `person_skill_id, holder_party_id, skill_id, level, level_source, verification_source` |
| `skill.person_skill.rejected` | `reject_person_skill` | `person_skill_id, reason` |
| `skill.evidence.accepted` | `accept_evidence` | `evidence_id, person_skill_id, evidence_type, evidence_level` |
| `skill.merged` | `merge_skill` | `from_skill_id, to_skill_id, moved_person_skills, revoked_duplicates, moved_requirements` |
| `skill.retired` | `retire_skill` | `skill_id, reason` |

---

## §8 API 契约

### 8.1 通用约定

- 成功信封：`ok({...})` → `{success: true, data: {...}}`；错误信封：`error_response(message, code, status)` → `{success: false, error: {code, message}}`（与 `performance_api.py` 一致）。
- 所有接口 `@login_required`；权限见 §9。时间参数 `as_of` 默认今天（`YYYY-MM-DD`）。
- 通用 CRUD（`skill_aliases` / `skill_relations` / `skill_proficiency_levels` / `skill_external_mappings` / `skill_requirement` 的列表与增删）可走元数据 BO 自动接口，但只读字段与状态字段由 YAML `readonly_always` 拦截。

### 8.2 自助接口（员工本人，`ctx.employee_id → party_id`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/self/skills` | 我的技能列表：`ok({items: [{person_skill_id, skill_id, skill_code, skill_name, skill_type, level, declared_level, level_source, status, verification_status, verification_source, acquired_date, expiry_date, next_review_date, confidence, evidence_count, level_description, evidences: [...]}]})` |
| POST | `/api/v1/self/skills` | 申报技能：body `{skill_id, level(1–5), acquired_date?, expiry_date?, evidence_ref?}`；返回 `ok({person_skill_id, status:'unverified', verification_status:'not_verified'})`；错误：`skill_not_found / skill_inactive / person_skill_duplicate / person_skill_level_invalid / person_skill_expiry_before_acquired / person_skill_expiry_exceeds_default` |
| PATCH | `/api/v1/self/skills/<int:id>` | 修改未核验记录：body `{level?, acquired_date?, expiry_date?}`；已核验/待核验 → 409 `person_skill_locked` |
| DELETE | `/api/v1/self/skills/<int:id>` | 撤回未核验且无证据记录；有证据或已核验 → 409 `person_skill_locked` |
| POST | `/api/v1/self/skills/<int:id>/evidences` | 上传证据：body `{evidence_type, title, issuer?, evidence_date, evidence_level, file_ref?, source_ref?}`；返回 `ok({evidence_id, status:'pending'})` |
| POST | `/api/v1/self/skills/<int:id>/submit` | 提交核验：要求 ≥1 条 `pending` 证据或 `evidence_ref` 非空；置 `verification_status='pending'`；返回 `ok({person_skill_id, verification_status:'pending'})` |
| GET | `/api/v1/self/skills/gaps` | 我的差距：`ok({holder_party_id, as_of, items, summary})`（结构同 §6.4） |
| GET | `/api/v1/self/skills/options` | 可选技能（active，含别名命中）：query `keyword`；`ok({items: [{id, code, name, skill_type, category}]})` |

### 8.3 管理与核验接口（`skill_bp`）

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/skills/verifications` | `skill:verify` | 待核验队列：query `status=pending|verified|failed`、`skill_id`、`keyword`、分页；返回 `ok({items, total, page, page_size})`，项含 `person_skill_id, employee_id, employee_name, skill_id, skill_name, declared_level, level, verification_status, evidences` |
| POST | `/api/v1/skills/evidences/<int:id>/accept` | `skill:verify` | 接受证据；body `{note?}`；同事务重算等级；返回 `ok({evidence_id, status:'accepted', person_skill_id, level, level_source})` |
| POST | `/api/v1/skills/evidences/<int:id>/reject` | `skill:verify` | 驳回证据；body `{reason}` 必填；返回 `ok({evidence_id, status:'rejected'})` |
| POST | `/api/v1/skills/person-skills/<int:id>/verify` | `skill:verify` | 核验通过：body `{verification_source: hr|issuer|third_party, note?}`；写 `verified_at/verified_by/status=valid`，重算等级，发事件；返回 `ok({person_skill_id, verification_status:'verified', level, level_source, status})` |
| POST | `/api/v1/skills/person-skills/<int:id>/reject` | `skill:verify` | 核验驳回：body `{reason}` 必填；`verification_status='failed'`；返回 `ok({person_skill_id, verification_status:'failed'})` |
| POST | `/api/v1/skills/person-skills/<int:id>/adjust-level` | `skill:verify` | 人工调级：body `{level(1–5), reason}`；`level_source='hr_adjusted'`；写审计；返回 `ok({person_skill_id, level, level_source})` |
| POST | `/api/v1/skills/refresh-status` | `skill:manage` | 批量刷新持有状态；body `{as_of?}`；返回 `ok({scanned, updated, expired, expiring})` |
| POST | `/api/v1/skills/<int:id>/merge` | `skill:manage` | 合并技能：body `{target_skill_id}`；返回 `ok({from_skill_id, to_skill_id, moved_person_skills, revoked_duplicates, moved_requirements})` |
| POST | `/api/v1/skills/<int:id>/retire` | `skill:manage` | 废弃技能：body `{reason}`；返回 `ok({skill_id, status:'inactive', deprecated_at})` |
| POST | `/api/v1/skills/<int:id>/relations` | `skill:manage` | 新增关系：body `{to_skill_id, relation_type, strength?, description?}`；环检测失败 422 `skill_relation_cycle` |
| DELETE | `/api/v1/skills/relations/<int:id>` | `skill:manage` | 删除关系 |
| POST | `/api/v1/skills/<int:id>/aliases` | `skill:manage` | 新增别名：body `{alias, locale?}`；冲突 409 `skill_alias_conflict` |
| PUT | `/api/v1/skills/<int:id>/proficiency-levels` | `skill:manage` | 批量设置 1–5 描述：body `{levels: [{level, label, description?, behavior_indicators?}]}`；校验覆盖 1–5 且不重不漏 |
| GET | `/api/v1/skills/match` | `skill:read` | 匹配评估：query `holder_party_id, scope_type, scope_id, as_of?`；返回 `evaluate_skill_match` 结果 |
| GET | `/api/v1/skills/gaps` | `skill:read` | 指定人员差距：query `holder_party_id`、`scopes`（`scope_type:scope_id` 逗号分隔，可空则自动取 position/org） |
| GET | `/api/v1/skills/team-overview` | `skill:read` | 团队技能盘点（P1）：query `org_id, as_of?`；返回 `ok({org_id, items})` |
| GET/POST/DELETE | `/api/v1/skills/<int:id>/external-mappings` | `skill:manage` | 外部税则映射维护（P1） |

### 8.4 错误码

| code | HTTP | 触发 |
|---|---|---|
| `skill_not_found` / `skill_inactive` | 404 / 422 | 技能不存在 / 已停用（既有） |
| `person_skill_not_found` | 404 | 持有记录不存在 |
| `person_skill_duplicate` | 409 | 同人同技能同取得日已存在 |
| `person_skill_locked` | 409 | 已核验/待核验记录被修改或撤回 |
| `person_skill_expiry_exceeds_default` | 422 | 申报到期日晚于技能默认有效期上限 |
| `person_skill_evidence_required` | 422 | 提交核验时无任何证据 |
| `skill_evidence_duplicate` | 409 | 同证据重复录入 |
| `skill_evidence_not_pending` | 409 | 对已 accepted/rejected 证据再次处理 |
| `skill_alias_conflict` | 409 | 规范化别名已指向其他技能 |
| `skill_relation_cycle` | 422 | 关系成环（prerequisite） |
| `skill_relation_self` | 422 | 自引用关系 |
| `skill_relation_duplicate` | 409 | 同类型关系已存在 |
| `skill_retire_has_active_references` | 409 | 存在生效中要求或 active 子技能 |
| `skill_deprecated` | 409 | 对已合并/已废弃（终态）技能执行启用、改父级或再次合并 |
| `skill_merge_target_invalid` | 422 | 合并目标非法（同 ID / 非 active / 层级冲突） |
| `skill_level_description_invalid` | 422 | 等级描述未覆盖 1–5 或重复 |
| `resource_capability_person_moved` | 409 | 为人员/外部可解析资源新增或修改 `resource_capabilities`（应改用 `person_skills`） |

---

## §9 权限与数据范围

### 9.1 权限码

| 权限码 | 授予 | 能力 |
|---|---|---|
| `skill:manage` | HR / 技能管理员 | 技能扩展字段、别名、关系、等级描述、合并、废弃、批量刷新、外部映射 |
| `skill:verify` | HR / 直属主管（按数据范围） | 待核验队列、接受/驳回证据、核验通过/驳回、人工调级 |
| `skill:read` | HR / 主管 | 查看团队/指定人员技能与差距、团队盘点、匹配评估 |

- 自助接口（`/api/v1/self/skills*`）不要求上述权限，只要求登录且已绑定员工；只能操作 `holder_party_id = 本人` 的记录。
- 主管的 `skill:verify` 范围：仅其数据范围内员工（复用 `employee_data_scope` 与组织成员投影；HR 可按权限范围全量）。
- 员工查询他人技能/差距 → 403 `skill_forbidden`（管理端 `skill:read` 除外）。

### 9.2 可见性

- 技能目录（active）全员可读（用于申报选择）；inactive/终态仅管理端可见。
- 人员技能：本人全量可见；主管/HR 可见其范围内人员（含 `confidence` 与证据列表）；其他员工不可见。
- 证据附件：沿用平台附件权限；`file_ref` 仅本人与有 `skill:verify`/`skill:read` 的人员可下载。

---

## §10 迁移与种子

### 10.1 `v599__hcm_skills_metadata.py`（结构 + 元数据）

幂等：`CREATE TABLE IF NOT EXISTS`、`ALTER TABLE` 前查 `PRAGMA table_info`、枚举按 `(tenant_id, enum_type_id)` 判重、权限按 code 判重、菜单按 code 判重。

1. 扩展列：
   - `skills`：`skill_type VARCHAR(16) NOT NULL DEFAULT 'specialist'`、`steward_party_id INTEGER`、`review_cycle_months INTEGER`、`merged_into_skill_id INTEGER`、`deprecated_at DATETIME`；
   - `person_skills`：`declared_level INTEGER`、`level_source VARCHAR(20) NOT NULL DEFAULT 'self_declared'`；
   - `skill_requirements`：`is_critical BOOLEAN NOT NULL DEFAULT 0`。
2. 新建 5 表 DDL（与 `generated_schema.sql` 逐字一致）+ 索引 + 唯一约束：`skill_aliases`、`skill_relations`、`skill_proficiency_levels`、`person_skill_evidences`、`skill_external_mappings`。
3. 7 组枚举（§4.9）。
4. 权限：`skill:manage`、`skill:verify`、`skill:read`（镜像 YAML `seeds.permissions`）。
5. 菜单：`skill-requirements`（技能要求，`/object/skill_requirement`）、`skill-verification`（技能核验，`/hr-core/skills/verification`）、`skill-my-skills`（我的技能，`/self-service/skills`）+ `menu_permissions` 绑定；不写 `tenant_menu`。
6. 新表 YAML 的 `ui_view_config`（list/form/detail）与 `skip_auto_menu: true`（配置类对象）。
7. `verify(conn)` 断言：5 表存在、3 表扩展列存在、7 枚举组值集合齐全、3 权限存在、3 菜单无孤儿 `menu_permissions`。
8. 回滚：仅当 5 张新表全为空且扩展列无新增数据时删表/删列（SQLite 重建表）并删枚举/权限/菜单；否则拒绝。

### 10.2 基线登记

- `meta/tests/layering_baseline.json`：`prefix_registry` 增 `skill_alias` / `skill_relation` / `skill_proficiency` / `person_skill_evidence` / `skill_external`（按既有域前缀规则）；`D10.module_patterns` 增 `^(skill_|person_skill_)`。
- `meta/schemas/generated_schema.sql`：`python scripts/sync_schema.py --generate` 重新生成后提交。

### 10.3 `v600__hcm_skills_resource_capability_backfill.py`（方案 A 回填，P1）

依赖 `v599`（`person_skills.level_source` / `source` 等已就绪）；逐租户执行，幂等。

1. **扫描**：

```sql
SELECT cap.*, r.resource_kind, r.person_ref, r.party_id
FROM resource_capabilities cap
JOIN resources r ON r.id = cap.resource_id
WHERE r.resource_kind IN ('person', 'external')
```

2. **逐行映射**：
   - 解析 `holder_party_id`（规则同 §6.8：`person_ref → person_profiles.party_id`，空则 `resources.party_id`；`external` 取 `resources.party_id` 且须 person party）；解析失败 → 计入 `unresolved`，保留原行不动。
   - `holder_ref_id`：可解析到在职员工（`employee_service.resolve_resource_employee`）则取其 `id`，否则 NULL。
   - `acquired_date = substr(valid_from, 1, 10)`；`expiry_date = substr(valid_to, 1, 10)` 或 NULL；`level = declared_level = cap.level`（须 1–5，否则计入 `unresolved` 并跳过）；`status = 'expired' if expiry_date < 今天 else 'valid'`。
   - 验证字段：`cap.verified_at` 非空 → `verification_status='verified'`、`verification_source='hr'`，拷贝 `verified_at / verified_by`；否则 `verification_status='not_verified'`。
   - `source='migration'`、`evidence_ref=cap.certification_ref`。
   - `level_source`：`cap.certification_ref` 非空 → 同事务插入一条 `accepted` 的 `certificate` 证据（`title=certification_ref`、`evidence_date=valid_from`、`evidence_level=cap.level`、`weight=1.0`、`source_system='migration'`、`source_ref='resource_capability:{cap.id}'`，拷贝 `verified_at/by`）→ `level_source='evidence_computed'`；否则 `level_source='migrated'`。
3. **冲突**：同 `(holder_party_id, skill_id, acquired_date)` 已存在 → 若迁移行等级更高且现有 `level_source ∈ ('self_declared','migrated')` → 更新等级/来源并计 `merged_higher`；否则计 `skipped_duplicate`。
4. **幂等键**：`person_skills` 用既有唯一 `(holder_party_id, skill_id, acquired_date)`；证据用 `(person_skill_id, source_ref)` 查重后插入。
5. **不删源行**：`resource_capabilities` 人员行保留（只读遗留），此后由 §6.8 适配层忽略。
6. **对账与 `verify(conn)`**：返回并记录 `{scanned, inserted, merged_higher, skipped_duplicate, unresolved, evidence_created}`（写 `audit_log`，`action='skill.backfill'`）；`verify` 重跑扫描，断言可解析行均已映射（`unresolved` 可为非 0，但须在报告列出）。
7. **回滚**：删除本次写入的 `source='migration'` 持有及 `source_system='migration'` 证据；源 `resource_capabilities` 行全程不动。

### 10.4 `resource_capability` 元数据与写入守卫

- `meta/schemas/resource_capability.yaml`：`description` 明确「非人员资源技能持有；人员技能见 `person_skills`」；`semantics.aliases` 保留检索词但去歧义。
- 新增 `meta/services/resource_capability_guard.py`（注册方式参考 `sales_config_guard_interceptor.py`）：`resource_capabilities` 新增/更新前读取 `resources.resource_kind / person_ref / party_id`；属 person/external 且可解析 party → 拒绝 409 `resource_capability_person_moved`；非人员资源与删除操作放行。
- 切换顺序：**先 v600 回填，再启用适配层与守卫**（同一次发布内完成）；上线前跑对账查询比较切换前后人员资源匹配结果。

---

## §11 验收标准（AC）

- **AC1 目录扩展**：可创建带 `skill_type / steward_party_id / review_cycle_months` 的技能；`code` 唯一、树 ≤3 级、防环既有测试仍通过。
- **AC2 别名**：同一技能可增删别名；规范化重复别名指向不同技能时 409；搜索按 code/name/别名命中并按约定排序。
- **AC3 关系**：可增删四类关系；自引用 422；`prerequisite` 成环 422；`related/adjacent/alternative` 双向查询命中。
- **AC4 等级描述**：可为技能设置 1–5 描述；缺省时读取回落内置 5 档；批量设置不重不漏校验生效。
- **AC5 申报**：员工申报技能 → `unverified/not_verified`，`level = declared_level`，`level_source=self_declared`；未填到期日且技能有默认有效期时自动计算 `expiry_date` 与 `next_review_date`。
- **AC6 证据与等级**：提交 `certificate(level 4)` 并接受 → 持有 `level=4, level_source=evidence_computed`；仅 `endorsement_peer` 证据 → 等级不变，`confidence` 增加；`hr_adjusted` 后新证据接受 → 以证据为准并留审计。
- **AC7 核验流程**：提交核验 → `pending`；HR 核验通过 → `verified + valid`；驳回 → `failed` 且可补证据重提；待核验/已核验记录员工不可改/撤回（409）。
- **AC8 状态刷新**：`refresh_person_skill_status` 幂等；过期 → `expired`；30 天内 → `expiring`；`revoked/suspended` 不被覆盖；`evaluate_skill_match` 对过期/无效/等级不足的既有判定不变。
- **AC9 合并/废弃**：合并后 `from` 为终态且 `merged_into_skill_id` 指向 `to`；持有与要求按 §6.3 迁移/去重；重复持有保留高等级；废弃有生效要求时 409。
- **AC10 差距**：`compute_skill_gaps` 多作用域取最严，返回 `met/missing/level_insufficient/expired/invalid/optional_missing` 与 `summary`；仅 mandatory 计入 `blocking`；不落任何 gap 表。
- **AC11 权限**：无 `skill:verify` 调核验接口 403；员工访问他人技能/差距 403；无 `skill:manage` 调合并/废弃 403。
- **AC12 元数据与迁移**：5 张新表 YAML ↔ 生成 SQL ↔ 迁移 DDL 逐表一致；7 枚举组与 YAML 引用一致；迁移 `verify` 通过、可重复执行；`test_layering_contract` / `test_schema_migration_drift` 全绿。
- **AC13 人员资源匹配走 `person_skills`（方案 A）**：person 资源仅有 `person_skills`（如 level 4）而无 `resource_capabilities` 行 → `match_resources(skill_id)` 命中且 level=4；仅有 `resource_capabilities` 人员行而 `person_skills` 无有效持有 → 不命中；非人员资源仍按 `resource_capabilities` 命中且结果与既有一致；`min_level` 过滤与 `level DESC, code ASC` 排序不变。
- **AC14 指派校验分流**：`validate_assignment` 对人员资源依据 `person_skills` 判 `SKILL_NOT_VERIFIED`（有有效持有不报，无持有/已过期报 warning）；非人员资源行为不变；warning 码与返回结构不变。
- **AC15 回填幂等与对账**：`v600` 重复执行 `inserted=0`；有 `certification_ref` 行生成 `accepted` 证书证据且 `level_source='evidence_computed'`，无则 `level_source='migrated'`；同键冲突按高等级合并并计数；`unresolved` 行保留源数据；源 `resource_capabilities` 行未被删除；`verify` 通过。
- **AC16 写入守卫与回归**：人员/外部可解析资源新增或修改 `resource_capabilities` 返回 409 `resource_capability_person_moved`；非人员资源 CRUD 正常；`meta/tests/service/resource/` 既有测试全绿。

---

## §12 测试矩阵

| 层 | 路径（建议） | 覆盖 |
|---|---|---|
| 服务单测 | `meta/tests/service/skill/test_skill_service.py`（扩展） | 目录扩展、别名、关系环、等级描述、有效期计算、状态刷新、差距聚合、匹配回归 |
| 服务单测 | `meta/tests/service/skill/test_skill_evidence_service.py`（新增） | 申报/修改/撤回、证据接受驳回、等级计算与 `hr_adjusted` 覆盖、核验流程、幂等与错误码 |
| 服务单测 | `meta/tests/service/skill/test_skill_governance_service.py`（新增） | 合并迁移（持有冲突/要求取严/关系改向/别名并入）、废弃限制、审计/事件 |
| API 测试 | `meta/tests/api/test_skill_api.py`（新增） | §8 自助与管理接口状态码、权限 403/409/422、响应信封 |
| 契约测试 | `meta/tests/api/test_skill_metadata_contract.py`（新增） | YAML ↔ 迁移 ↔ 生成 SQL、枚举、权限、UI 三态、只读字段 |
| 前端单测 | `src/views/self-service/__tests__/skillsView.spec.js`（新增） | 我的技能列表、申报弹窗、证据提交、差距展示；核验队列视图 |
| 服务单测（方案 A） | `meta/tests/service/resource/test_resource_matching_service.py`（扩展） | person 资源读 `person_skills`、非人员读 `resource_capabilities`、`validate_assignment` 分流、legacy 回退、返回结构与排序兼容 |
| 迁移测试（方案 A） | `meta/tests/service/skill/test_skill_resource_backfill.py`（新增） | v600 幂等、冲突合并、证书证据、unresolved、源行保留、回滚 |
| 契约测试（方案 A） | `meta/tests/api/test_skill_metadata_contract.py`（扩展） | `resource_capability` 写入守卫 409、YAML 语义更新、适配层不直写 |

执行入口：`python d:\filework\test.py --file <path>`（禁直接 pytest）。

---

## §13 实施分期

### P0（底座）

| 任务 | 内容 | 出口 |
|---|---|---|
| T1 | 5 张新表 + 3 表扩展 YAML、枚举注册、`sync_schema --generate` | 生成 SQL 更新 |
| T2 | 迁移 `v599__hcm_skills_metadata.py`（DDL/枚举/权限/菜单/verify） | 迁移 verify 通过、可重复执行 |
| T3 | `skill_evidence_service.py`：证据、等级计算、核验、调级 | 单测通过 |
| T4 | `skill_governance_service.py`：别名、关系、等级描述、合并、废弃 | 单测通过 |
| T5 | `skill_service.py` 扩展：`refresh_person_skill_status`、`compute_skill_gaps`、`search_skills` | 单测通过 |
| T6 | `skill_api.py` + 自助接口扩展 | API 测试通过 |
| T7 | 前端：`SkillsView.vue`（我的技能/申报/证据/差距）、`VerificationView.vue`（核验队列）、路由与菜单 | 前端单测 + 手工验证 |
| T8 | 契约测试与基线登记 | AC1–AC12 全绿 |

### P1（消费闭环）

| 任务 | 内容 |
|---|---|
| T9 | 团队技能盘点 `team_skill_overview` + 主管视图 |
| T10 | 外部税则映射 CRUD（`skill_external_mappings`） |
| T11 | B4 培训接入：课程-技能映射后写入 `training` 来源证据/持有；B3 绩效能力项读取等级与差距提示（只读） |
| T12 | 批量刷新任务接入（定时/管理端手动触发） |
| T13 | 方案 A 适配层：`skill_holding_adapter.py` + `resource_matching_service.match_resources / validate_assignment` 按资源 kind 分流读取 | 
| T14 | 方案 A 数据与守卫：`v600` 回填迁移 + `resource_capability_guard` + YAML 语义更新；先回填后切适配层 |

### P2（二期，不在本规格实现）

AI 建议技能与审计（`skill_suggestions`）、任务层（`task` 作用域、任务-技能映射）、供需分析、职业路径/继任/学习推荐消费。

---

## §14 风险与未决

1. **自评膨胀**：允许未核验等级参与匹配（既有口径），存在虚高风险。缓解：差距视图标 `verified`；管理端/绩效只读展示时区分 `level_source`；不将未核验等级用于晋升/继任（D20）。是否收紧匹配为「必须 verified」需产品决策，本规格不动既有口径。
2. **证据权重主观**：内置权重为一期默认，需 HR 在试点后校准；二期接领域规则配置。
3. **合并冲突**：持有重复时保留高等级可能掩盖低等级证据链，已在审计记录前后值；如需更保守策略（保留双方）可在二期调整。
4. **外部税则映射维护成本**：一期只提供映射表与手工维护，不做自动匹配；避免一次性导入 3 万+ 技能带来的治理负担。
5. **字段扩展兼容**：`skills` / `person_skills` / `skill_requirements` 新增列均带默认值或可空，既有单测与调用方不受影响；`level` 改为只读后，需确认既有测试与 CRUD 路径不直写 `level`（落码 T1 前先跑 `meta/tests/service/skill/` 确认）。
6. **方案 A 切换期行为差异**：人员类资源若只维护过 `resource_capabilities` 且未回填，切换后匹配不再命中。缓解：同一发布内先 v600 回填再启适配层；解析不到的持有人走 legacy 回退；上线前对账比较切换前后人员资源匹配结果（AC13/AC15）。
7. **双写残留**：旧页面或通用 CRUD 仍可能向 `resource_capabilities` 写人员行。缓解：写入守卫 409；适配层忽略人员行；上线后按周对账「人员类资源新增 `resource_capabilities` 行数」应为 0。
8. **`external` 资源归属口径**：外部人员资源按 `resources.party_id` 归入人员分支，要求其为 person party；若历史数据中 `party_id` 指向非 person party，适配层视为 unresolved 走 legacy 回退并在回填报告中列出，待数据清洗。
