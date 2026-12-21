# 交易业务数据通用治理与智能体原生门禁实施规格（TBG-P0 / TBG-P1，2026-12-21）

> 状态：**已细化，待评审实施（v1.1，2026-12-21）**。
> 版本记录：v1.1 基于 2026-12-21 对已实现 MGI-1 的通用性/智能体主体性复审，回写“通用内核前置加固（T-00）”“fail-closed/skipped 与基线反洗绿技术强制”“命名策略与通用化命名矩阵（§12）”，并同步任务卡、测试矩阵与验收标准。
> 性质：把交易业务数据研究（[research-transaction-data-governance-2026-12-21.md](research-transaction-data-governance-2026-12-21.md)）细化为可实施的通用治理框架规格，覆盖开发/部署/运维及智能体作为主体场景。
> 关联：
> - [spec-masterdata-governance-infra-2026-12-21.md](../../../excel-to-diagram/docs/specs/spec-masterdata-governance-infra-2026-12-21.md)（MGI 方法论：统一 runner、基线只减不增、健康采集、N-1~N-6；本文只复用方法论，不复用 `master_data_profile`）
> - `meta/tools/metadata_gate.py`、`.github/workflows/schema-check.yml`、`meta/core/transition_service.py`、`meta/tools/validate_ui_view_config.py`、`meta/config/masterdata_service_bindings.yaml`
> - `docs/TODO_LONGTERM.md` L23（23.1/23.2 迁移清债、23.3 CI 硬门禁）
> 边界：**不新建/修改业务表与字段、不新增业务迁移、不改交易状态机/判定/审批/过账/库存语义、不改开关默认值、不修改主数据 `master_data_profile`/`masterdata_scope.yaml`、不自动修复生产数据**；只做治理配置、静态门禁、健康采集、运维编排与测试。

---

## 0. 实现契约摘要（执行期只读本节）

```text
0. 通用内核前置（T-00，MGI 复审回写）：
   - 先抽取共享内核 meta/governance/（runtime/issue/CLI 契约、schema_index、baseline、
     health collector registry）；masterdata_common.py 退化为无逻辑兼容 facade，
     新代码（含交易工具）禁止 import masterdata_common，不得复制第二套 runner/索引。
   - 在共享内核统一修复已实现 MGI 的复审缺口：
     a) fail-closed：关键检查 skipped 不得 PASS，--strict 下 skipped/stale 升级 ERROR；
        postcheck/health 未实际运行必须 blocked；health DB 不可用 exit 2。
     b) 基线反洗绿技术强制：--base 校验禁止基线条目新增/扩大；所有声明与基线须带
        owner/reason/expires_on/approved_by/decision_ref；移除 HD-02 注释绕过。
     c) domain 插件化：未知/未注册 domain 显式 unsupported_domain ERROR，不得回退跑
        TM/WM 适配器；质量专用硬编码规则降为领域插件。
     d) --changed-only 真实裁剪并输出 evaluation_scope；规则/配置/基线变更自动全量。
     e) health：DB 路径显式配置/必填、tenant 过滤下沉、collector 插件注册、只读连接。
     f) 报告与总门禁：报告按 ok 返回 1；handoff 纳入 skipped/health/migration_pending/
        到期确认；metadata_gate 统一 JSON/退出码/strict/到期确认阻断。
   - 命名：通用内核用中性名 meta/governance/*；主数据公开名/schema key/配置/规则前缀
     （master_data_profile、masterdata_*.yaml、MG/MDL/MDC-*、masterdata_* CLI）不改；
     交易使用 transaction_* 与 TBG-*/T* 前缀；不做全仓批量改名（详见 §12）。
1. 唯一/入口：
   - 静态元数据门禁：新 CLI meta.tools.transaction_meta_gate，作为新步骤挂入
     meta.tools.metadata_gate.GATE_STEPS（不建第二套总门禁）。
   - 运行态健康：meta.tools.transaction_health（独立 CLI，不挂 metadata_gate 静态步骤；
     只读查询目标 DB，默认 mode=ro，不写库）。
   - 运维 preflight/postcheck：meta.tools.transaction_ops_check，复用前两者；
     CI 复用唯一工作流 .github/workflows/schema-check.yml（不新建 workflow）。
2. 范围唯一真源：meta/schemas/*.yaml 中 semantics.category ∈
   {business_document, business_document_line, transactional, relationship, fact}；
   不在 Python 中硬编码对象 id 清单；对象级例外只在配置/基线中声明。
3. 规则编号（TBG-01..07）与所有权：
   - TBG-01 状态动作声明：business_document 且有 status/state 字段，必须声明非空
     transitions，或在 transaction_governance.yaml.status_only_exemptions / 历史基线中
     显式登记；states 为可选目录；from/to/states 合法性由 yaml_loader/declaration_gate
     独占校验，本 gate 不重复实现。
   - TBG-02 审计声明：所有范围内对象 audit.enabled=true，或显式 audit_exemptions
     （含 class=immutable_ledger|technical|derived、owner/reason/expires_on/approved_by/decision_ref）。
   - TBG-03 删除语义：deletion_policy 必须有声明；immutable_ledger 不得 cascade；
     缺失无豁免（历史缺口进基线，只减不增）。
   - TBG-04 只读/快照：只对范围内对象聚合/委派 validate_readonly_forms（MG-06 同源）
     与既有 masterdata_service_bindings（MG-05）结果，不写第二套只读/快照判定。
   - TBG-05 UI/内部对象：范围内对象必须有 ui_view_config，或显式 internal_only 声明
     （owner/reason/expires_on/approved_by/decision_ref）。
   - TBG-06 运行态对齐（health）：schema 表/列在目标 DB 缺失时显式输出
     migration_pending（不得 PASS）；有迁移且未执行=WARN/skipped，无迁移=ERROR；
     列级漂移=ERROR。
   - TBG-07 豁免/基线治理：所有声明/基线条目必须
     owner/reason/expires_on/approved_by/decision_ref；过期=ERROR，stale(命中 0) 在
     --strict 下=ERROR（否则 WARN），未知对象/重复键/占位审批人=ERROR；--base <ref>
     技术校验基线只减不增（新增/扩大即 ERROR）；--emit-baseline 只输出无审批草稿到
     stdout，人工补齐审批后评审合入，禁止自动写入。
4. 配置唯一真源：
   - meta/config/transaction_governance.yaml：scope、声明（status_only/audit/internal_only/
     immutable_ledger，均带 owner/reason/expires_on/approved_by/decision_ref）、
     core_flows、可选 domain_lint 开关。
   - meta/config/transaction_baselines.yaml：仅历史违规（按 rule_id + object 键，
     owner/reason/expires_on/approved_by/decision_ref/class），只减不增；不得与声明重复同一键。
5. 机器契约（采纳 MGI N-1~N-4 并修复复审缺口）：
   - 所有工具支持 --json（JSON 输出到 stdout，日志走 stderr）、--strict、--changed-only
     （真实按变更范围裁剪并在 JSON 输出 evaluation_scope；规则/配置/基线变更自动全量）；
     退出码固定：0 通过 / 1 存在 ERROR / 2 配置或运行异常；报告脚本按 ok 返回 0/1；
     health DB 不可用返回 2，不得把 skipped 当 PASS。
   - 统一 issue 字段：rule_id/severity/status/object/field/file/line/message/
     fix_hint/owner/expires_on/baseline_hit/spec_ref；每条失败必须含非空 fix_hint
     与真源路径（统一为既有 file+line；下文 source_path 均指该二者，不新增双字段）。
   - fail-closed：关键检查 skipped 不得 PASS；--strict 下 skipped/stale 升级 ERROR；
     postcheck 未实际运行 health 必须 blocked。
   - 复审/交接：scripts/transaction_review_report.py --handoff 输出机器可读交接
     （FAIL/NOT_RUN 项、migration_pending、待确认豁免、下一步命令）。
6. 智能体原生（采纳 MGI N-5/N-6）：
   - 部署/运维 preflight/postcheck 复用同一 gate/health；智能体默认只读健康检查，
     不得直接改共享库；生产/共享库数据修复、强制状态跳转、主库迁移/种子、
     新增/延长豁免、修改基线必须人工审批（approver + decision_ref）。
   - 反作弊：基线只减不增（--base 技术校验新增/扩大=ERROR）；所有豁免/基线条目必须
     approved_by+decision_ref；门禁自带 mutant 自测（删除/禁用核心规则必须 FAIL）；
     禁止注释式绕过（如旧 HD-02 fixture fallback）、禁止修改/放宽基线或测试期望洗绿。
7. 存量策略：不要求本次一次性修复 203 个对象历史缺口；初始历史缺口冻结到
   transaction_baselines.yaml（owner=platform-governance，expires_on=2027-03-31，
   只减不增），逐项由域 owner 确认修复或转显式声明（需人工 approver）。
8. 测试唯一入口：python d:\filework\test.py --file <path>（禁 pytest）；
   真实仓库验收：python -m meta.tools.transaction_meta_gate --strict、
   python -m meta.tools.transaction_health --db <只读主库> --json、
   python -m meta.tools.transaction_ops_check --phase preflight --db <只读主库> --json。
9. 验收：真实仓库静态 gate exit 0（无新违规）；health 显式报告当前 10 张缺表/
   migration_pending 与空置核心链路且不写库；新增测试与 mutant 测试通过；
   不修改业务 schema/迁移/开关/主数据画像文件。
```

---

## 1. 背景、现状与问题

### 1.1 触发背景

2026-12-21 对项目内交易业务数据做盘点（详见研究文档），确认：
- 范围内共 **203 个交易对象**（business_document 85、business_document_line 73、transactional 32、relationship 11、fact 2），不进入 MGI 主数据画像门禁；
- 元数据基础较丰富（`states` 75、`transitions` 57、`approval` 28、`document` 81、`audit.enabled` 179、`readonly_always` 57 schema/302 字段），但存在显式缺口与运行态空置；
- 交易治理目前依赖通用元数据闸门 + 各模块 service/测试，缺少统一的范围声明、例外台账、运行态健康与智能体交接协议。

### 1.2 已核验事实（2026-12-21，mgi-impl-worktree HEAD `3798eb3d`）

| 事实 | 数值 |
|---|---|
| 交易范围对象 | 203（占 618 schema 的 33%） |
| 主库运行态 | 193 张表存在、10 张缺表；非空 28、空 165（非空率约 14%）；业务单据/行仅 139 行（非空 19/158） |
| 交易行分布 | 约 11,753 行，其中 relationships 11,307 + calc_details/results 281 ≈ 98.6% |
| 主库迁移版本差 | 主库 `schema_migrations` 到 v648，仓库迁移到 v670（22 个版本差，缺表属待执行迁移而非丢表） |
| 状态动作声明 | business_document 有 status/state 字段但无 transitions：21 个（4 个无 states/transitions + 17 个仅 states）；仅 transitions 无 states 的 11 个 business_document 属合法声明形式（loader 允许，states 可选） |
| 审计缺口 | audit 未开启/缺失 24 个（business_document 10、business_document_line 8、relationship 6） |
| 删除策略缺口 | `deletion_policy` 缺失 6 个（fact 1、relationship 5） |
| UI 缺口 | 无 `ui_view_config` 12 个（business_document 2、business_document_line 5、transactional 5） |
| 只读契约 | `validate_readonly_forms` 扫描 625 文档 0 违规；MG-05 绑定中交易/记录型 BO 仅 3 个（inspection、inspection_line、equipment_calibration） |
| 元数据守卫 | 显式 `guards` 29/203、`field_policies` 27/203；`state_field_policies` 52 |
| 审计/状态引擎事实 | `transition_service` 在对象未声明 transitions 时 fail-open；`yaml_loader` 只在声明 states 时校验 transitions from/to 与 state_field_policies keys |

### 1.3 单一事实问题（本 spec 要防的漂移面）

| 编号 | 漂移面 | 典型表现 | 防法 |
|---|---|---|---|
| SS-TBG-1 | 状态机缺失靠测试兜底 | 单据头有 status 字段但未声明 transitions，`transition_service` fail-open；靠模块测试发现 | TBG-01 显式声明/豁免台账 |
| SS-TBG-2 | 审计/删除例外口头豁免 | 智能体或开发者以“账本/技术表”为由不声明 audit/deletion_policy，无记录 | TBG-02/03 + 声明带 owner/reason/expires_on/approver |
| SS-TBG-3 | 测试与门禁双重判定 | 新写一套 transition/readonly/enum 校验，与 loader/declaration_gate/schema_lint/validate_readonly_forms 结果打架 | §4.5 单一所有权矩阵；只委托不重写 |
| SS-TBG-4 | 空库/旧迁移误判通过 | 主库停留在 v648，缺表被当成“无数据通过”；健康报告不区分 empty 与 missing | TBG-06 显式 migration_pending/skipped；health JSON 状态机 |
| SS-TBG-5 | 对象清单硬编码 | 工具里内联 55/24/12 清单，新模块无法自动纳入或清单随后过期 | 范围按 schema category 推导；对象级例外仅配置/基线，禁止代码常量 |
| SS-TBG-6 | 智能体洗绿 | 为让门禁通过而扩基线、删规则、关闭 audit、跳过检查 | 基线只减不增、mutant 自测、人工审批边界、handoff 证据 |

### 1.4 通用性边界（平台内核 vs 领域插件）

- **平台通用内核（本 spec P0）**：范围推导、声明/基线卫生、状态动作声明、审计、删除、UI/内部对象、只读表单委派、迁移/运行态对齐、统一 CLI/JSON/退出码/交接。全部数据驱动，新增模块/对象只要写 schema 即自动纳入，不改 Python。
- **领域插件（P1 试点）**：库存一致性、质量快照、财务过账等业务不变量放 `meta/transaction/lint_rules/`（或 health collector 插件），经统一接口注册，默认 advisory/单测/运行时守卫优先，不默认把领域特例升级成平台核心 ERROR（沿用 MGI §5.5 分层思路）。
- **与主数据分离**：不读取/不写入 `master_data_profile`、`masterdata_scope.yaml`、`masterdata_baselines.yaml`；只读复用 `masterdata_service_bindings.yaml` 与 `validate_readonly_forms` 作为跨边界单一实现；不改 MG-01~08 判定。
- **不按模块写死**：不出现 `if module == 'inventory'` 规则；核心规则只查 schema 属性与配置声明。

### 1.5 非目标

- 不修复 203 个对象存量业务语义、不改表结构、不补业务字段、不调整审批/状态机/过账/库存/财务逻辑。
- 不强制所有交易对象都有状态机（单据行、台账、事件、计算结果、简单状态枚举允许显式豁免/不适用）。
- 不新建 MDM/BPM/血缘/审批平台，不自动生成/推送业务数据。
- 不替代模块业务测试；本框架保证“声明与运行态契约”，不证明业务规则正确性。

### 1.6 已实现 MGI 的复审结论与对 TBG 的强制约束（v1.1 回写）

对已合并的 MGI-1 实现按“通用性 + 智能体主体性”复审后，确认其方向正确，但存在必须先加固的缺口；TBG 不得复制这些缺陷，T-00 需在共享内核中统一修复。

| 复审发现（现有实现证据） | 对 TBG 的强制约束 / 修复要求 |
|---|---|
| `skipped` 在 `build_report` 中不算失败、`strict` 未生效；`masterdata_ops_check` postcheck 把 health `skipped` 构造为 `ok: True`，且默认 DB `data/app.db` 在干净 worktree 不存在 | 共享内核 fail-closed：关键 `skipped` 在 `--strict` 下=ERROR；postcheck 未实际运行 health=blocked；health DB 不可用 exit 2；`skipped` 不得计入 ok |
| 基线只减不增靠约定（stale 仅 WARN、无相对 base 的增长校验）、缺 `approved_by/decision_ref`；HD-02 允许注释 `fixture fallback` 绕过 | 内核提供 `--base` 基线增长校验（新增/扩大=ERROR）；声明/基线强制审批字段；移除注释式绕过，改基线登记；stale 在 strict 下=ERROR |
| `masterdata_lint` 对未知/未支持的 domain（如 quality）静默回退执行 TM/WM 适配器；domain 列表/适配器写死；MG-07 质量专用硬编码规则放在全局扫描 | domain/adapter/collector 插件注册；未知 domain/collector=ERROR 并列出支持清单；领域规则放领域插件，不进入平台核心 |
| `--changed-only` 在 meta_gate 只影响统计与 MG-07；lint 只过滤结果不裁剪规则执行 | TBG 的 `--changed-only` 必须真实裁剪并在 JSON 给出 `evaluation_scope`；配置/规则/基线变更自动全量；否则不得宣称增量 |
| `masterdata_common.py` 绑定 masterdata 配置/owner/spec/基线文件名/四段结构；schema 索引在 4+ 工具重复实现 | 共享内核 `meta/governance/*` 中性命名、路径/分段/owner/spec 由领域注入；统一 `schema_index`；交易工具禁止 import `masterdata_common` |
| health 采集器固定 6 域/硬编码 SQL，tenant 未下沉到 WM/quality/asset/production/scm，默认 DB 与主库路径不一致，仅 SQLite | collector 插件注册 + manifest；数据源统一只读接口并支持 SQLite/PG；tenant 过滤下沉；DB 路径显式配置或传参；不支持的域显式报错 |
| `masterdata_review_report.py` 即使 `ok=False` 仍返回 0；handoff 不含 health/skipped/migration_pending；总门禁 confirmations 未带 `--strict-overdue`，`metadata_gate --json` 仅文件、无 strict/统一 issue | 报告按 ok 返回 0/1；handoff 纳入 health/skipped/migration_pending/到期确认；`metadata_gate` 契约统一并让到期确认可阻断；所有工具遵守 0/1/2 退出码 |
| 基线/代委派工具存在重复基线校验或把执行异常归为漂移（MG-01 fix_hint 建议直接重新生成快照）等误导 | 单一所有权不重复判定；`fix_hint` 必须先辨明真源与错误类型（执行异常 vs 真漂移），不得诱导 agent 覆盖真源洗绿 |

> 结论：T-00/T-00B 是 TBG P0 的硬前置；MGI 现有公开 CLI、schema key、配置文件名与规则前缀保持兼容，不因抽取内核而改名（见 §12）。

---

## 2. 目标

1. 在 `metadata_gate` 内建立统一入口的交易静态治理门禁，输出确定性机器契约；
2. 用声明式配置/基线把 203 个交易对象的缺口显式化、可审计、只减不增；
3. 提供只读运行态健康检查，显式区分 migration_pending / missing_table / empty / orphan / drift；
4. 为智能体提供可执行修复提示、反作弊基线与 handoff，部署/运维 preflight/postcheck 复用同一工具，并明确人工审批边界；
5. 保持模块可扩展：新增交易 BO 自动受治理，领域不变量以插件扩展，不复制代码/不硬编码清单。

---

## 3. 决策与默认裁定

| ID | 决策 | 裁定 | 理由 |
|---|---|---|---|
| D-TBG-01 | 总入口 | 静态门禁挂 `metadata_gate.GATE_STEPS`；health/ops 独立 CLI；不新建总门禁/新 CI workflow | 沿用 MGI D-MGI-01/14 |
| D-TBG-02 | 范围口径 | 5 类交易 category（§0 第 2 条），由 schema 推导；不硬编码 id | 覆盖全部交易对象，新模块自动纳入 |
| D-TBG-03 | TBG-01 适用面 | 仅 `business_document` 且有 status/state 字段；行/台账/事件/关系不强制 transitions | 避免对 55 个对象误报；单据头才需要动作流 |
| D-TBG-04 | states/transitions 合法性 | 由 `yaml_loader`/`declaration_gate` 独占；TBG-01 只检查 transitions 是否存在或显式豁免 | 防止第二套状态机校验 |
| D-TBG-05 | 存量处理 | 历史缺口进 `transaction_baselines.yaml`（按 rule+object，owner/reason/expires_on=2027-03-31，只减不增）；新违规零容忍 | 与 MGI 存量策略一致，避免首日 CI 红 |
| D-TBG-06 | 豁免与基线分离 | 长期声明放 `transaction_governance.yaml`；历史违规冻结放 `transaction_baselines.yaml`；同一 rule+object 不得双写 | 防止双真源/重复判定 |
| D-TBG-07 | 新增/延长豁免 | 必须经人工 approver + decision_ref（写入声明/基线条目）；智能体只可起草 PR/跑只读检查 | N-6 人工审批边界 |
| D-TBG-08 | 只读/快照契约 | TBG-04 只委托 `validate_readonly_forms` 与 MG-05 结果，不写第二套；P1 仅扩绑定登记 | 单一所有权（SS-MGI-7 延伸） |
| D-TBG-09 | 运行态 DB | health 默认 `mode=ro`；缺表且迁移未执行输出 `migration_pending`，禁止 PASS/自动迁移 | 主库 v648 vs 仓库 v670 真实风险 |
| D-TBG-10 | 修复方式 | 门禁不自动改 schema/配置/数据；仅输出 fix_hint/source_path 与候选基线到 stdout | 防智能体自动洗绿 |
| D-TBG-11 | 通用与领域分层 | 平台核心 ERROR 只含通用声明规则；领域不变量 P1 插件试点，按准入标准升级 | 避免过度定制 |
| D-TBG-12 | 智能体原生要求 | 采纳 N-1~N-6：统一 JSON/退出码、fix_hint、mutant+只减不增、handoff、preflight/postcheck、人工审批边界 | 智能体是主开发者/运维者，必要性上升 |
| D-TBG-13 | 共享内核 | 先执行 T-00：抽取 `meta/governance/*`（runtime/schema_index/baseline/health registry），`masterdata_common.py` 仅无逻辑 facade；TBG 不得复制 runner/索引/基线引擎 | 复审确认现实现硬编码 masterdata 且重复；避免把缺口复制给 TBG |
| D-TBG-14 | fail-closed 语义 | 关键检查 `skipped` 不得 PASS；`--strict` 下 `skipped/stale` 升级 ERROR；health DB 不可用 exit 2；postcheck 未实际运行 health=blocked | 复审发现 skipped/strict 假通过路径 |
| D-TBG-15 | 反洗绿技术强制 | `--base` 校验基线只减不增；所有声明/基线条目必须 `approved_by`+`decision_ref`；占位审批人=ERROR；禁止注释式豁免 | 复审发现基线可增长、无审批字段、HD-02 注释绕过 |
| D-TBG-16 | 命名策略 | 只把共享内核命名中性化（`meta/governance/*`）；主数据公开名/schema key/config/规则前缀不变；交易使用 `transaction_*` 与 `TBG/T*`；禁止全仓批量改名 | 121 个命名文件/271 处引用/76 个 schema key 的现状决定最小改动、兼容优先（§12） |

---

## 4. 静态元数据契约门禁 `transaction_meta_gate.py`

### 4.1 命令与输出契约

```text
python -m meta.tools.transaction_meta_gate [--root .] [--changed-only] [--base HEAD]
       [--check TBG-01,TBG-02,...] [--strict] [--json] [--emit-baseline]

退出码：0 通过（无 ERROR 且无过期/未知项）；1 存在 ERROR 或未知检查；2 配置/运行异常。
--json：向 stdout 输出 JSON（日志到 stderr）；--strict：skipped/stale/占位审批人升级 ERROR。
--changed-only：真实按变更 schema/对象范围裁剪 TBG-01/02/03/05 检查，并在 JSON 输出
  evaluation_scope（evaluated_files/skipped_unchanged_objects）；配置/规则/基线变更自动全量。
--base：指定基线对比引用（默认 HEAD），用于校验基线条目/键不得新增或扩大（只减不增技术强制）。
--emit-baseline：仅把当前未豁免候选输出为“无审批草稿”YAML 到 stdout，不写文件；草稿须人工
  补齐 approved_by/decision_ref 并经评审合入。
```

输出 JSON 骨架（与现有 `masterdata_meta_gate` 契约对齐，字段必须稳定）：

```json
{
  "version": 1,
  "tool": "transaction_meta_gate",
  "ok": true,
  "root": ".",
  "changed_only": false,
  "strict": false,
  "summary": {"error": 0, "warn": 0, "baseline": 63, "skipped": 0},
  "checks": [
    {"id": "TBG-01", "ok": true, "baseline": 21, "issues": [
      {"rule_id": "TBG-01", "severity": "ERROR", "status": "fail",
       "object": "sales_order", "field": "status", "file": "meta/schemas/sales_order.yaml",
       "line": 1, "message": "...", "fix_hint": "...",
       "owner": "domain-owner", "expires_on": "2027-03-31",
       "baseline_hit": false, "spec_ref": "§4.2"}
    ]}
  ]
}
```

- 每条 ERROR/WARN 必须带非空 `fix_hint` + 真源路径（统一使用既有 `file` + `line` 字段；下文 `source_path` 均指该二者，不得新增重复字段），禁止“请检查配置”式空提示。
- 未知 `--check` 值、非法 YAML、重复键、未知对象 id：ERROR（或 exit 2 配置异常，按场景区分并在测试锁定）。

### 4.2 检查矩阵

| ID | 适用对象 | 输入真源 | 失败条件（ERROR） | 存量策略 | 实现落点 |
|---|---|---|---|---|---|
| TBG-01 | `business_document` 且有 status/state 字段（字段匹配规则配置：id=status/state 或后缀 `_status`） | schema `fields`/`transitions`/`states`；`transaction_governance.yaml.status_only_exemptions`；`transaction_baselines.yaml` | 未声明非空 `transitions` 且不在 status_only_exemptions/基线中；豁免条目缺 owner/reason/expires_on/approver 或对象不存在 | 21 个既有缺口进基线（4 无状态机 + 17 仅 states）；新增零容忍 | `transaction_meta_gate.py` 本规则实现；from/to/states 合法性委托 `yaml_loader`/`declaration_gate` |
| TBG-02 | 全部范围内对象 | schema `audit.enabled`；`audit_exemptions`；基线 | `audit.enabled != true` 且未在 audit_exemptions/基线中；豁免 class 非 `immutable_ledger/technical/derived` 或缺字段；对象不存在 | 24 个既有缺口进基线（待逐项确认类/修复） | `transaction_meta_gate.py` |
| TBG-03 | 全部范围内对象 | schema `deletion_policy`；`immutable_ledger` 声明；基线 | 缺失 `deletion_policy`（无豁免通道，历史进基线需逐项修复/声明）；声明 immutable_ledger 且 deletion_policy=cascade；声明重复/对象不存在 | 6 个既有缺口进基线（inventory_balance/item_xref/org_hierarchy/probation/relationship/task_dependency） | `transaction_meta_gate.py` |
| TBG-04 | 范围内对象（只做范围聚合与委派） | `validate_ui_view_config.validate_readonly_forms`；`masterdata_service_bindings.yaml`（只读） | 只读字段出现在可编辑表单（委派结果）；范围内绑定的模块/常量/快照字段失效（委派 MG-05 结果，不另实现） | 当前只读表单违规 0；绑定未覆盖的 57 个 schema 仅 WARN 清单，不阻断 | 委托 `validate_ui_view_config` / 聚合 `masterdata_meta_gate` MG-05；不写第二份判定 |
| TBG-05 | 全部范围内对象 | schema `ui_view_config`；`internal_only` 声明；基线 | 无 `ui_view_config` 且未在 internal_only/基线；声明缺 owner/reason/expires_on/approver 或对象不存在/与 ui_view_config 冲突 | 12 个既有缺口进基线（2 单据 + 5 行 + 5 流水） | `transaction_meta_gate.py` |
| TBG-06 | 运行态（health，非静态步骤） | schema `table_name`/字段；目标 SQLite/PG 元数据、`schema_migrations`、仓库迁移目录 | 表/列缺失且无对应迁移（无迁移=ERROR）；迁移存在但未执行 → `migration_pending`（WARN/skipped，不是 PASS）；列与生成快照不一致 → ERROR | 当前 10 张缺表记 `migration_pending`，迁移落地后自然消失 | `transaction_health.py` TRT-01/04 |
| TBG-07 | 所有声明/基线条目 | `transaction_governance.yaml` / `transaction_baselines.yaml`；schema 对象集合；git base 版本基线 | 缺 owner/reason/expires_on/approved_by/decision_ref 或占位审批人/格式非法；过期未续；未知对象/字段；同一 rule+object 同时出现在声明与基线；豁免引用不存在的 rule；相对 `--base` 新增或扩大基线条目/键 | 初始基线条目 owner=platform-governance，expires_on=2027-03-31，须人工补齐 approved_by+decision_ref 后合入；stale(命中 0) 默认 WARN，`--strict` 下 ERROR；只减不增技术强制 | `transaction_meta_gate.py` + 共享 baseline 引擎 |

### 4.3 `meta/config/transaction_governance.yaml` 格式

```yaml
version: 1
scope:
  categories:
    - business_document
    - business_document_line
    - transactional
    - relationship
    - fact
  state_machine_categories: [business_document]
  status_field_patterns: ["status", "state", "*_status"]  # 最小匹配口径，配置化
declarations:
  status_only_exemptions:
    - object: some_doc
      owner: module-owner
      reason: "只读台账/无动作流"
      expires_on: "2027-03-31"
      approved_by: "human-approver"
      decision_ref: "DECISION-ID"
  audit_exemptions:
    - object: inventory_transaction
      class: immutable_ledger      # immutable_ledger | technical | derived
      owner: inventory-owner
      reason: "append-only 台账，由流水本身留痕"
      expires_on: "2027-03-31"
      approved_by: "human-approver"
      decision_ref: "DECISION-ID"
  immutable_ledgers:
    - object: inventory_transaction
      owner: finance-owner
      reason: "不可变库存流水账本"
      expires_on: "2027-03-31"
      approved_by: "human-approver"
      decision_ref: "DECISION-ID"
    - object: serial_transaction
      owner: inventory-owner
      reason: "不可变序列号流水账本"
      expires_on: "2027-03-31"
      approved_by: "human-approver"
      decision_ref: "DECISION-ID"
  internal_only:
    - object: self_service_request_payload
      owner: platform-owner
      reason: "内部承载表，无独立 UI"
      expires_on: "2027-03-31"
      approved_by: "human-approver"
      decision_ref: "DECISION-ID"
core_flows:
  - id: procurement_to_pay
    objects: [purchase_order, receipt, inspection, inventory_transaction, vendor_invoice]
  - id: order_to_cash
    objects: [sales_order, shipment, inventory_issue, customer_invoice]
domain_lint:
  # 支持领域名或规则 ID；未知值显式 ERROR，不得静默跳过
  enabled: [inventory, quality, finance]   # 等价于 [TINV-01, TQL-01, TFIN-01]
```

- 配置加载器必须校验：键集合、类型、日期格式、对象存在性、category 范围、重复项；`internal_only` 与 `ui_view_config` 互斥；`immutable_ledgers` 必须是范围内对象。
- `declarations` 与 `baselines` 的同一 `rule+object` 不得重复；以 `rule_id + object` 为主键。

### 4.4 `meta/config/transaction_baselines.yaml` 格式与只减不增

```yaml
version: 1
baselines:
  TBG-01:
    - key: "TBG-01|meta/schemas/fulfillment_order.yaml|fulfillment_order|status"
      owner: platform-governance
      reason: "历史单据头未声明 transitions，待域 owner 核对"
      expires_on: "2027-03-31"
      approved_by: "platform-review-board"
      decision_ref: "DEC-TBG-001"
  TBG-02:
    - key: "TBG-02|meta/schemas/inventory_transaction.yaml|inventory_transaction|audit"
      owner: platform-governance
      reason: "历史未开启 audit，待确认是否 immutable_ledger 豁免"
      expires_on: "2027-03-31"
      approved_by: "platform-review-board"
      decision_ref: "DEC-TBG-002"
  TBG-03:
    - key: "TBG-03|meta/schemas/inventory_balance.yaml|inventory_balance|deletion_policy"
      owner: platform-governance
      reason: "历史缺 deletion_policy，待补 restrict/账本策略"
      expires_on: "2027-03-31"
      approved_by: "platform-review-board"
      decision_ref: "DEC-TBG-003"
  TBG-05:
    - key: "TBG-05|meta/schemas/change_request.yaml|change_request|ui_view_config"
      owner: platform-governance
      reason: "历史无 ui_view_config，待确认内部/补 UI"
      expires_on: "2027-03-31"
      approved_by: "platform-review-board"
      decision_ref: "DEC-TBG-004"
```

- 实际键格式固定为 `key: "<RULE>|<schema相对路径>|<object>|<field>"`；加载器按 `baselines.<RULE>` 下的条目列表解析（不再使用旧 `entries:` 包装）。

- 门禁判定：命中基线不计新违规，但 `summary.baseline` 计入；条目须同时具备 `owner/reason/expires_on/approved_by/decision_ref`，空值/占位审批人（TBD/TODO/pending-human-review 等）视为 ERROR；过期=ERROR；命中 0（stale）默认 WARN，`--strict` 下 ERROR；同一键不得在声明与基线同时出现。
- **只减不增的技术强制**：共享 baseline 引擎支持 `--base <ref>`，对比该 ref 中的 `transaction_baselines.yaml`，任一规则下新增 object 键或条目数增加 → ERROR（删除键合法）；无法读取 base 时升级为 ERROR 并提示显式传 base 或确认浅克隆策略，不能静默跳过。
- `--emit-baseline` 只输出草稿候选（`approved_by/decision_ref` 留空），工具不得写文件，也不得自动补造审批；草稿须人工审批填充后经评审提交；CI/测试检查 diff 中新增/扩大的基线被 `--base` 校验拒绝。

### 4.5 单一所有权与委托矩阵（防重复判定）

| 语义 | 唯一实现 | transaction_meta_gate 角色 |
|---|---|---|
| YAML 声明/键/states/transitions 结构合法性 | `declaration_gate` + `yaml_loader` | 不检查结构；仅依赖其通过，**委托调用结果**展示 |
| 字段级只读写入通道/枚举绑定/布尔命名 | `schema_lint`（LINT-1/2/6/11） | 不重复；范围过滤后仅聚合展示 |
| 只读字段不得出现在可编辑表单 | `validate_ui_view_config.validate_readonly_forms`（MG-06） | TBG-04 调用并只保留交易范围内对象 |
| 服务列/快照契约绑定 | `meta/config/masterdata_service_bindings.yaml`（MG-05） | TBG-04 只读引用结果，不修改、不建立第二注册表 |
| 状态机缺失/审计/删除/UI/internal_only/豁免卫生 | `transaction_meta_gate.py`（TBG-01/02/03/05/07） | 唯一实现 |
| 迁移/运行态表列对齐/健康 | `transaction_health.py`（TRT-01..） | 不在静态 gate 中执行（避免依赖 DB） |
| 领域业务不变量 | `meta/transaction/lint_rules/`（P1 插件） | 不在 P0 核心中实现 |
| 共享 runner/issue/CLI/基线引擎/schema 索引/health collector 注册 | `meta/governance/*`（T-00 抽取） | 交易工具只调用共享内核；禁止 `import masterdata_common` 或复制第二套实现；命名边界见 §12 |
| 主数据领域语义与公开契约 | 保持现名（`master_data_profile`、`masterdata_*.yaml`、`MG/MDL/MDC-*`、`masterdata_*` CLI） | 不改名、不占用交易前缀；`masterdata_common.py` 仅兼容 facade，无业务逻辑 |

### 4.6 接入 `metadata_gate.py` 与 CI

- 在 `meta/tools/metadata_gate.py` 的 `GATE_STEPS` 追加一步：
  `GateStep(name='transaction_meta_gate', argv=(sys.executable, '-m', 'meta.tools.transaction_meta_gate', '--strict'), internal=None)`（位置在主数据步骤后；总步骤数增加 1）。
- `.github/workflows/schema-check.yml`（唯一元数据工作流）：
  - PR job：当变更触达 `meta/schemas/**`、`meta/config/transaction_*.yaml`、`meta/tools/transaction_*`、`meta/transaction/**` 时运行 `transaction_meta_gate --changed-only --json`；配置/规则自身变更跑全量；ERROR 阻断。
  - main push / nightly：运行全量 `transaction_meta_gate --strict`；`transaction-health-smoke` 使用隔离临时库核心链路演练产出 health 证据（明确 `isolated/shared_db_touched=false`，不伪造目标库 PASS）；真实目标库 health 由部署环境/本地显式 `--db` 执行，CI 无主库时不得默认连接或声称已检。
  - paths 补充 `meta/config/transaction_*.yaml`、`meta/transaction/**`、`scripts/transaction_review_report.py`。
  - 不新建第二个 workflow；沿用 MGI 的 job 组织与 nightly schedule。

---

## 5. 运行态健康与运维编排

### 5.1 `meta/tools/transaction_health.py`

```text
python -m meta.tools.transaction_health --db <path> [--root .] [--tenant 1] [--json]
       [--phase report|preflight|postcheck] [--with-orphans] [--strict]
退出码：0 无 ERROR；1 存在 ERROR/关键 skipped；2 配置/连接异常。
--db 必须显式传入或由配置文件指定；不存在/不可读 → exit 2（db_unavailable），不得
以 skipped PASS 掩盖；SQLite 以 URI mode=ro 打开，PG 通过只读只连数据源，禁止写入。
--tenant 必须透传并强制用于所有带租户列的 collector，禁止只对 TM 生效。
```

- 判定输出必须包含 `evaluation_scope`/`db`（路径、引擎、版本、是否只读）；`unsupported_domain`、`db_unavailable`、`exec_error` 均为显式 ERROR，不得归类为 skipped。`skipped` 仅用于“表存在但迁移未执行”等可解释的 `migration_pending`，且 `--strict` 下关键 collector `skipped` 返回 1。

| 采集器 | 内容 | 状态语义 | 优先级 |
|---|---|---|---|
| TRT-01 迁移/表存在性 | 对范围内 schema 表检查目标 DB 是否存在；对照 `schema_migrations` 与仓库迁移文件；输出缺失表、pending 迁移版本、DB 版本落后数 | 表缺失且存在未执行迁移 → `migration_pending`（WARN/skipped，按配置可为 WARN，不可 PASS）；表缺失且无迁移 → ERROR | P0 |
| TRT-02 实时列对齐 | 对存在表用 `PRAGMA table_info`/information_schema 对照 schema 期望列（含 tenant_id/uid 生成列规则），输出缺列/类型不符 | 缺列 → ERROR；多列 → WARN（需人工核对生成列/历史遗留） | P0 |
| TRT-03 核心链路空置度 | 对 `core_flows` 中每个对象统计行数；标注 empty/nonempty；整条链路全空 → `empty_flow` WARN/INFO（明确不是业务错误，但运行态证据为 0） | WARN/INFO | P0 |
| TRT-04 孤儿关系（P1） | 基于 schema relations/parent_object/FK 声明，对非空子表检查父行缺失（例：line 无头） | 孤儿 > 0 → ERROR（需基线/修复任务） | P1 |
| TRT-05 状态值域漂移（P1） | 对存在表的 status/state 列统计不在 schema enum_values/UD 值域的 distinct 值 | 漂移 → WARN/ERROR（按是否主数据/枚举绑定） | P1 |
| 领域 collector | 库存余额/质量快照/财务过账等，按插件注册表注册（manifest 声明 domain/表/列/tenant/SQL）；缺表且待迁移→migration_pending；DB 不可用→exit 2；未知 domain→unsupported_domain ERROR | 按插件声明；tenant 过滤必须下沉 | P1 |

输出 JSON 至少包含：`summary`（error/warn/info/skipped）、`db`（路径/版本/是否只读）、`collectors[]`（id/status/reason/metrics/fix_hint/source_path）、`migration_pending[]`、`empty_flows[]`。每条非 pass 项带 `fix_hint` 与 `source_path`。

### 5.2 `migration_pending` 语义（与真实主库现状）

- 目标 DB 版本落后于仓库迁移时，health 输出 `migration_pending` 清单（当前主库 v648 → 仓库 v670，10 个交易表缺失即属此类），不得把缺失表报告为“通过/无数据”。
- `migration_pending` 默认 WARN；在 preflight 中若有 `core_flows` 必需表缺失，返回 blocked（exit 1）供部署/运维人工/流水线决策，但**不自动执行迁移**。
- 无对应迁移文件的缺表是 ERROR；表存在但缺列是 ERROR；health 永不写库、永不修数据。

### 5.3 `meta/tools/transaction_ops_check.py`（N-5）

```text
python -m meta.tools.transaction_ops_check --phase preflight|postcheck --db <path> [--tenant 1] [--json] [--strict]
```

- **preflight**：`transaction_meta_gate --strict` + `transaction_health --phase preflight --db <path>` + 配置声明/基线到期检查；任一 ERROR、health DB 不可用、关键 collector skipped 或 core_flow 必需表 `migration_pending` → 非 0 退出，输出 blocked 原因与 `fix_hint`/真源路径。
- **postcheck**：必须显式传同一 `--db`/`--tenant` 重跑 health（表/列/核心链路/（P1）孤儿/状态）并输出 before/after 摘要；health 未实际运行（DB 缺失/异常/全 skipped）→ blocked，禁止构造 `ok: True` 的 skipped 检查；任何新 ERROR 阻断发布/回滚判定。
- 复用同一配置/真源与工具，不在脚本内重写判定；不调用 `masterdata_ops_check` 私有函数；与 MGI `masterdata_ops_check` 并行但相互独立、共用 `meta/governance` 内核。

### 5.4 领域 lint 插件接口（P1）

- 目录：`meta/transaction/lint_rules/`（`__init__.py`、`registry.py`、`common.py`、`domains.py`），统一 runner 可由 `transaction_meta_gate --check <plugin-id>` 或独立 `transaction_lint` 调用（P1 决定；若新增入口不得替代 metadata_gate）。
- 每条规则必须声明：`rule_id`（前缀：库存 `TINV-*`、质量 `TQL-*`、财务 `TFIN-*`）、领域、严重度（默认 advisory/单测优先）、规格出处、owner、正/反例测试；进入 ERROR 前须经评审与准入清单。
- P1 首期试点各 1 条（示例候选，实施前核验实现成本）：库存余额/流水一致性、质量检验单快照只读一致性、财务过账/冲销对称性；不得复制已有测试断言之外的第二套判定逻辑。

---

## 6. 智能体作为主体的设计（agent-first）

### 6.1 智能体风险与对策

| 风险 | 具体表现 | 本 spec 对策 |
|---|---|---|
| 隐式规则猜测 | 不知单据头需要 transitions、行/台账不需要；误改 states/transitions | TBG-01 规则 + `fix_hint` 指向 schema/声明/基线；scope 明确 |
| 洗绿 | 扩大 baseline、删改门禁测试、关闭 audit/deletion_policy | 基线只减不增 + mutant 自测 + 人工审批 + diff 审计 |
| 未同步迁移 | 只改 schema 不写迁移/不跑 PG 路径 | TBG-06/health 报 migration_pending/列漂移；preflight 阻断 |
| 共享库修数 | 直接 UPDATE 状态/补行造成孤儿、非法状态、快照漂移 | health 默认只读；生产/共享库变更走受控迁移/服务与人工审批（N-6） |
| 假验证 | 空库/旧版本 v648 上测试全绿即宣称链路可用 | TRT-03 输出 empty_flow WARN；migration_pending 不 PASS；验收要求显式证据 |
| 会话交接丢失 | 不同智能体对例外理解不同 | `--handoff` 机器可读输出；配置/基线是唯一真源，不依赖聊天记忆 |
| skipped/strict 假通过 | health 未运行或迁移未执行被当成 ok；agent 以退出 0 误判 | 关键 skipped 不得 PASS；`--strict` 升级 ERROR；health 显式 DB/exit 2；postcheck 未实跑即 blocked |
| 基线/豁免洗绿 | 新增基线条目、填占位审批人、加注释绕过、修改规则测试 | `--base` 增长校验、`approved_by/decision_ref` 非占位校验、禁止注释绕过、mutant 自测、评审留痕 |
| 命名漂移/双源 | 交易代码 import `masterdata_common` 或复制索引/runner | T-00 共享内核 `meta/governance/*`；`masterdata_common.py` 仅 facade；命名边界测试拦截违规导入（§12） |

### 6.2 N-1~N-6 落地映射

| 编号 | 落实 |
|---|---|
| N-1 | `transaction_meta_gate` / `transaction_health` / `transaction_ops_check` / review report 全部 `--json` + 固定退出码 0/1/2（报告按 ok 返回 0/1）+ 稳定 issue 字段；未知 domain/DB 不可用显式错误 |
| N-2 | 每个 issue 强制非空 `fix_hint` + 真源路径（统一 `file`+`line`）；配置 schema 错误也给出具体键与文件路径；不得把执行异常误报为真漂移或诱导覆盖真源 |
| N-3 | `transaction_baselines.yaml` 只减不增（`--base` 技术校验新增/扩大=ERROR）；新增/延长豁免或基线需 owner/reason/expires_on/approved_by/decision_ref（禁占位）；stale 在 strict 下=ERROR；禁止注释式绕过；门禁自测含 mutant（禁用 TBG-01/02/03/05/07 任一检测必须 FAIL）；`--emit-baseline` 仅 stdout 草稿 |
| N-4 | `scripts/transaction_review_report.py --handoff` 输出 `{fail_items, not_run, skipped, changed_objects, health_summary, db, migration_pending, pending_exemptions, next_commands}`；新会话先跑 gate+health 并读 handoff；报告按 ok 返回 1 |
| N-5 | `transaction_ops_check --phase preflight/postcheck --db ...` 复用同一 gate/health；部署/运维脚本不得以“测试过了”跳过；health 未实跑（skipped/db 异常）必须 blocked |
| N-6 | 人工审批边界：新增/延长 `status_only/audit/internal_only` 豁免、修改 `transaction_baselines.yaml`、强制状态跳转/数据修复、主库迁移/种子执行、修改门禁规则/注释式豁免，必须人工审批并留痕（approved_by+decision_ref） |

### 6.3 智能体标准工作流

1. 读 `--handoff`/现有 config 与 baseline（不读聊天记忆作真源）；
2. 修改 schema/service 前先跑 `transaction_meta_gate --changed-only --json` 与 `transaction_health --json` 了解当前缺口；
3. 需要例外时只在 `transaction_governance.yaml` 起草声明（带 owner/reason/expires_on/approver/decision_ref），由人工评审合并；禁止机器人自行放宽基线；
4. 修改后跑 `python d:\filework\test.py --file <相关测试>` 与 `metadata_gate --steps transaction_meta_gate`；关注 migration_pending/empty_flow；
5. 运维/发布前跑 preflight；完成后跑 postcheck；失败输出 blocked 原因，不自动修数。

---

## 7. 任务卡与实施顺序

| 任务 | 内容 | 优先级 | 依赖 | 验收 |
|---|---|---|---|---|
| T-00 | 通用内核前置加固（MGI 复审回写）：抽取 `meta/governance/`（`runtime.py`/`schema_index.py`/`baseline.py`/`health_registry.py`）；`masterdata_common.py` 降为无逻辑兼容 facade；在共享内核修复 skipped/strict fail-closed、postcheck health 未实跑误通过、基线 `--base` 增长校验与审批字段、HD-02 注释绕过、domain 未知回退、`--changed-only` 语义、health 显式 DB/tenant/插件、报告退出码与 handoff、metadata_gate 契约与到期确认阻断；MGI 现有单测保持通过 | P0 | 无 | MGI 41+ 测试全过并新增内核回归/mutant；关键 `skipped` 在 strict 下失败、postcheck health 未实跑 blocked、基线新增/扩大被 `--base` 拒绝、未知 domain 报错均有测试锁定 |
| T-00B | 命名策略落地（§12）：领域公开名/schema key/config/规则前缀不变；新增中性内核命名 `meta/governance/*`；新增命名边界测试（交易代码/工具不得 import `masterdata_common`、规则前缀白名单、CI paths 覆盖 `meta/governance/**`）；文档术语统一为“治理内核 + 领域治理（MGI/TBG）” | P0 | T-00 | 无全仓批量改名 diff；命名边界测试通过；`masterdata_common.py` 仅 re-export 无业务逻辑 |
| T-0 | 前置核验：确认 L23 23.1/23.2 迁移清债状态；确认主库 v648→v670 迁移待执行清单；固化 health 的 `migration_pending` 口径（不自动执行迁移） | P0 | T-00 | 文档/health 测试固定 10 表缺表语义；不触碰生产/主库数据 |
| T-1 | 配置与加载器：`meta/config/transaction_governance.yaml` + `transaction_baselines.yaml` + 配置 schema/加载校验（使用共享 baseline 引擎，领域注入路径/键）；生成初始历史基线草稿（TBG-01:21、TBG-02:24、TBG-03:6、TBG-05:12），owner=platform-governance、expires=2027-03-31、**须人工补齐 approved_by/decision_ref 后合入** | P0 | T-0,T-00 | 加载器正/反例测试通过；声明/基线不重复；对象存在；缺审批/占位审批被拒 |
| T-2 | `meta/tools/transaction_meta_gate.py`：基于 `meta/governance` 内核实现 TBG-01/02/03/05/07 + TBG-04 委派聚合；CLI/JSON/退出码/`--changed-only`（真实裁剪+`evaluation_scope`）/`--base`/`--emit-baseline`；`fix_hint`+真源路径；禁止 import `masterdata_common` | P0 | T-1,T-00B | 单测覆盖正反例；真实仓库 `--strict` exit 0（基线初始 63 条，0 新违规）；unknown domain 显式报错 |
| T-3 | 接入 `metadata_gate.GATE_STEPS` 与 `schema-check.yml`（PR changed-only、main/nightly 全量 + health job、paths 补充 `meta/governance/**`、`meta/transaction/**`）；不新建 workflow | P0 | T-2 | `metadata_gate --steps transaction_meta_gate` 通过；CI 配置校验 |
| T-4 | `meta/tools/transaction_health.py`：基于共享 health collector 注册实现 TRT-01 迁移/表存在性 + TRT-02 列对齐 + TRT-03 核心链路空置度；`--db` 显式/配置且只读、DB 不可用 exit 2、tenant 透传、`migration_pending`/`empty_flow` 显式状态；`transaction_ops_check.py --db` preflight/postcheck 薄编排，health 未实跑 blocked | P0 | T-0,T-1,T-00 | 临时 SQLite 构造缺表/缺列/空链路/有迁移/DB 不存在用例；只读断言；真实仓库 health 输出 10 缺表与 2 条 core_flow empty；preflight 合理 blocked；postcheck 不因 skipped 通过 |
| T-5 | 反作弊与自测：mutant 测试（任一规则禁用/忽略必须 FAIL）、基线新增/扩大（`--base`）/过期/未知对象/重复键/占位审批反例、HD-02 类注释绕过反例；JSON 字段稳定性；`--emit-baseline` 不落盘；报告按 ok 返回 1 | P0 | T-2,T-00 | 测试矩阵全绿；突变测试与基线增长测试证明门禁有效 |
| T-6 | `scripts/transaction_review_report.py --handoff`：聚合 gate+health+diff 对象+待确认豁免+skipped/migration_pending/health_summary；NOT_RUN/异常不伪造 PASS；按 ok 返回 0/1 | P1 | T-2,T-4 | handoff JSON 契约测试；失败项含 fix_hint；ok=False 时退出码 1 |
| T-7 | 存量缺口逐项确认（域 owner）：21 个无 transitions 单据头、24 个 audit 缺口、6 个 deletion 缺口、12 个无 UI；修复或转显式声明（需 approver），同步减少基线；P1 | P1 | T-1/T-2 评审完成 | 基线只减不增；每个处置有 owner/decision；不修改业务语义以外仅在确认后改 schema |
| T-8 | 领域 lint 插件试点 + 扩展 MG-05 交易快照绑定（高风险 readonly_always 对象，如 expense_claim/fulfillment_order_line/retail_transaction/inventory_issue）；P1 | P1 | T-2 | 插件注册/正反例；不重复 MG-05 判定；绑定变更只增契约不改业务 |
| T-9 | 运行态核心链路演练：采购→收货→检验→入库→销售→开票→收付款（隔离/临时库，生产禁止直接写）；补 TRT-04 孤儿/TRT-05 状态值域（P1） | P1/P2 | T-4 | 演练报告 + health 证据；无共享库写入 |

---

## 8. 测试矩阵与门禁自测

统一入口：`python d:\filework\test.py --file <path>`（禁 pytest）；测试位于 `meta/tests/tools/`，涉及 raw SQL/临时 SQLite 字段时按项目约定在文件头加 `# ALLOW_RAW_SQL` 与 `os.environ.setdefault('ALLOW_RAW_SQL','1')`。

| 文件 | 覆盖用例 |
|---|---|
| `meta/tests/tools/test_governance_core.py`（T-00） | 共享 runtime issue/exit 0/1/2/fix_hint 必填；strict 下 skipped/stale 失败；baseline `--base` 拒绝新增/扩大、拒绝占位 approved_by/decision_ref、拒绝重复键/未知对象；schema_index 单一缓存/路径注入（domain 配置、owner、spec 可注入） |
| `meta/tests/tools/test_governance_naming_boundaries.py`（T-00B） | 静态/AST 断言：交易工具不得 import `meta.tools.masterdata_common`；`masterdata_common.py` 仅 re-export 且无业务逻辑；规则前缀白名单（TBG-*/T*、MG/MDL/MDC-* 不混用）；领域配置/CLI 命名符合 §12；无全仓批量改名残留引用 |
| `meta/tests/tools/test_transaction_config.py` | 配置加载：缺键/未知键/非法日期/未知对象/重复键/声明与基线冲突/internal_only 与 UI 冲突/immutable_ledger 非范围对象/缺 approved_by 或占位审批人 |
| `meta/tests/tools/test_transaction_meta_gate.py` | TBG-01：business_document 无 transitions 报错、有 transitions 通过、行/台账不强制、豁免/基线/过期/未知对象；TBG-02 audit 关闭/豁免/class 非法；TBG-03 缺失/cascade 违规；TBG-05 无 UI/internal_only/冲突；TBG-07 stale/过期/重复/占位审批/`--base` 增扩拒绝；TBG-04 只聚合委托结果；`--json`/`evaluation_scope` 字段与退出码 0/1/2；`--changed-only` 真实裁剪且配置变更回退全量；`--emit-baseline` stdout 草稿不写文件；mutant 测试（禁用任一规则必须 FAIL）；常用错误与修复提示不误导（执行异常≠漂移） |
| `meta/tests/tools/test_transaction_health.py` | 临时 SQLite：缺表+migration 存在→migration_pending 非 PASS；缺表无迁移→ERROR；缺列→ERROR；DB 不存在→exit 2 非 skipped PASS；空 core_flow→empty_flow WARN；全非空→ok；`--strict` 下关键 skipped 失败；tenant 过滤下沉断言；只读模式断言；未知 domain/collector→ERROR |
| `meta/tests/tools/test_transaction_ops_check.py` | preflight：gate OK + 无 core_flow 缺表→pass；core_flow 表 migration_pending→blocked；health 未实跑/DB 缺失→blocked；postcheck 重跑摘要且 skipped 不通过；exit code 与 fix_hint；必传 `--db` |
| `meta/tests/tools/test_transaction_review_report.py` | handoff 聚合失败/未运行/skipped/health/migration_pending/待确认/下一步命令；ok=False 退出 1；异常场景不伪造 PASS |

- 仓内真实验收命令（worktree）：`TEST_PROJECT_ROOT=d:/filework/mgi-impl-worktree python d:/filework/test.py --file meta/tests/tools/test_transaction_meta_gate.py` 等。
- 真实仓库直跑：`python -m meta.tools.transaction_meta_gate --strict --json`、`python -m meta.tools.transaction_health --json --db <只读主库>`、`python -m meta.tools.transaction_ops_check --phase preflight --json --db <只读主库>`。

---

## 9. 验收标准与指标

| 编号 | 验收项 | 通过条件 |
|---|---|---|
| AC-1 | 静态门禁安装 | `metadata_gate.GATE_STEPS` 含 `transaction_meta_gate`；真实仓库 `transaction_meta_gate --strict` exit 0，summary.error=0；无未知对象/重复键 |
| AC-2 | 存量基线可控 | 初始基线 TBG-01=21、TBG-02=24、TBG-03=6、TBG-05=12（合计 63 条候选）经人工评审后写入，owner/expires_on/approved_by/decision_ref 齐全；`--emit-baseline` 只输出无审批草稿且不落盘；`--base` 拒绝新增/扩大条目；过期/stale 行为有测试 |
| AC-3 | 运行态真实 | `transaction_health --json --db <有效只读库>` 明确输出 `migration_pending`（当前 10 表、DB v648/仓库 v670 版本差）与 core_flow empty WARN，不把缺表标 PASS；DB 缺失/不可读 exit 2 且非 skipped PASS；health 全程只读；preflight 对缺失核心表/health 未实跑返回 blocked |
| AC-4 | 智能体契约 | 所有工具（含 review report）`--json` 字段稳定、退出码 0/1/2（报告按 ok 0/1）；每个非 pass 项有 `fix_hint` + 真源路径（file+line）；`--handoff` 含 skipped/health/migration_pending；mutant 与基线增长测试全部能抓出禁用/弱化/扩基线 |
| AC-5 | 边界不扩散 | P0 不修改业务 schema、迁移、功能开关、主数据画像/范围、MG-01~08 判定；不触碰主工作树并发 WIP；不自动执行主库迁移/修数 |
| AC-6 | 通用性可验证 | 在临时 `--root` 中新增/修改任意 category 对象即可自动受规则覆盖，无需改 Python；领域插件不影响核心规则；未知 domain 显式报错而非回退；对象清单只在配置/基线出现 |
| AC-7 | 共享内核与命名落地 | T-00 抽取 `meta/governance/*` 后 MGI 公开 CLI/schema key/配置/规则前缀不变且原测试通过；`masterdata_common.py` 仅无逻辑 facade；交易工具零 import `masterdata_common`；命名边界测试通过；未发生高风险全仓批量改名 |

---

## 10. 风险与规避

| 风险 | 影响 | 规避 |
|---|---|---|
| 初始基线 63 条被误解为“全部合法” | 长期不修 | 基线 expires_on 2027-03-31，过期=ERROR；按 T-7 逐项转声明/修复；review report 列出待办 |
| 误报（如 kb_article 归入 business_document、行/台账 status） | 门禁噪音/绕路 | TBG-01 仅限 business_document 头；不强制行/台账；配置可排除/声明但需审批；研究文档清单复核后再落基线 |
| 状态机/审批语义被 gate 二次判定 | 与运行时冲突 | §4.5 单一所有权：结构合法性交给 loader/declaration_gate，gate 只查是否有 transitions/豁免 |
| health 只读 DB 路径/版本错误 | 误报缺表 | 显式输出 db 路径与 schema_migrations 版本；区分 migration_pending 与 missing_no_migration；测试固定 |
| 智能体绕过或洗绿 | 门禁失真 | mutant 测试、基线只减不增、配置/基线变更人工审批+decision_ref、handoff 证据、CI paths 覆盖配置 |
| 领域插件膨胀 | 过度设计/慢 | 按 MGI §5.5 准入；P1 只试点 3 条 advisory/ERROR 候选，不默认阻断 |
| 主工作树并发 WIP/陈旧索引 | 误提交/删文件 | 所有实现与文档在干净 worktree 完成；主工作树不触碰 |
| 抽取共享内核时破坏 MGI 现有契约 | 41+ 测试/CI/外部文档失效 | `masterdata_common.py` 只做无逻辑 re-export；保持 MGI CLI/配置/schema key/规则前缀；分阶段先用 facade 兼容，再统一修复行为并跑全套回归 |
| 全仓批量改名 masterdata | 121 个命名文件/271 处引用/76 个 schema key 大量破坏，agent 读到双真源 | 仅新增中性内核名 `meta/governance/*`，领域公开名保留；命名边界测试禁止新交易代码使用 masterdata 命名；不做大爆炸迁移 |
| 基线与审批只靠流程 | agent 填写占位审批人/扩大基线/注释绕过 | `--base` 技术校验 + `approved_by/decision_ref` 非占位 + 禁止注释绕过 + mutant 测试；评审记录纳入 PR 证据 |

---

## 11. 实施前待确认（默认值可直接采用）

| ID | 问题 | 默认裁定（可直接采用） |
|---|---|---|
| Q-TBG-1 | 初始历史基线 owner/期限 | owner=platform-governance，expires_on=2027-03-31（与 MGI 一致）；到期前逐项处理 |
| Q-TBG-2 | status_field_patterns 口径 | `status`、`state`、`*_status`；仅用于 business_document；行/台账/事务不适用 TBG-01 |
| Q-TBG-3 | kb_article 等语义边缘对象 | 保持在范围内；T-7 由 owner 裁定 `internal_only`/声明/修复；不特殊硬编码 |
| Q-TBG-4 | 豁免/基线审批要求 | 所有声明与基线（含初始历史基线）必须 `approved_by` + `decision_ref`，空值/占位审批人=ERROR；`--emit-baseline` 仅输出无审批草稿，人工补齐评审后合入；不采用“先上线后补审批” |
| Q-TBG-5 | audit_exemptions 分类枚举 | `immutable_ledger`、`technical`、`derived`；未知 class 报错 |
| Q-TBG-6 | health DB 与 core_flows | `--db` 必传或由配置显式指定；不存在/不可读=exit 2 `db_unavailable`，不伪造 skipped PASS；SQLite/PG 均走只读数据源；`--tenant` 强制下沉所有 collector；core_flows 初始取 §4.3 两条链路，可在配置调整 |
| Q-TBG-7 | TBG-04 是否阻断绑定覆盖不足 | 不阻断；仅 WARN 列出未登记快照契约的高风险对象；P1 扩 MG-05 绑定 |
| Q-TBG-8 | 领域 lint 是否默认 ERROR | P1 先 advisory/独立测试；只有通过评审的规则才进入 ERROR 并绑定 owner |
| Q-TBG-9 | 是否全仓重命名 masterdata 命名 | 否；采用 §12 最小改名策略：仅共享内核新名 `meta/governance/*`，主数据公开契约/schema key/config/规则前缀不动；TBG 使用 `transaction_*` 与 `TBG/T*` |
| Q-TBG-10 | `--changed-only` 命名与语义 | 保留参数名但必须真实裁剪并输出 `evaluation_scope`；不采用名不副实的“仅统计变更文件”；规则/配置/基线变更自动全量 |

---

## 12. 命名策略与通用化命名矩阵（T-00B）

### 12.1 结论

**不要把现有的 masterdata 命名全仓改名为通用名；只把“真正被多领域复用的内核”改为中性命名，领域语义、公开契约和历史真源保持原样。**

现状盘点（`mgi-impl-worktree` git 跟踪文件）：
- 名称含 `masterdata/master_data/master-data` 的文件 **121 个**、引用处约 **271 个**；
- `master_data_profile` 出现在 **76 个** schema 中，`masterdata_scope.yaml` / `masterdata_baselines.yaml` / `masterdata_service_bindings.yaml` 被 18+ 处引用；
- MGI 工具/测试/CI 已把 `masterdata_*` 作为公开调用契约（`schema-check.yml`、`metadata_gate.GATE_STEPS`、41+ 单测、脚本与文档）。

因此采用“**语义保留、内核中性、最小改名、边界强制、兼容 facade**”策略：`masterdata` 表示主数据领域，不代表通用治理内核；只有新抽取的共享内核用 `governance`/中性名。

### 12.2 命名矩阵

| 对象类别 | 现名 / 示例 | 处理 | 目标名 / 说明 |
|---|---|---|---|
| 领域 schema 语义 key | `master_data_profile`（76 个 schema） | **不改名** | 主数据画像语义明确，改名破坏 76 个 YAML、测试、迁移与外部文档；交易不使用该 key |
| 领域配置文件 | `meta/config/masterdata_scope.yaml`、`masterdata_baselines.yaml`、`masterdata_service_bindings.yaml` | **不改名** | 仍是主数据领域配置；内核通过参数接收 baseline 路径/分段，不硬编码文件名 |
| 文档/台账 | `docs/masterdata/open-confirmations.yaml/.md`、`meta/generated/masterdata_registry.json` | **不改名** | 领域路径；交易如需台账用 `docs/transaction/`（按需新增），不混用 |
| 主数据公开 CLI/工具 | `masterdata_meta_gate.py`、`masterdata_lint.py`、`masterdata_health.py`、`masterdata_ops_check.py`、`masterdata_seed_gate.py`、`masterdata_permission_menu_gate.py`、`masterdata_hardcode_scan.py`、`masterdata_confirmations.py` | **不改名** | 公开调用契约/CI/测试/文档稳定；内部改为调用 `meta.governance.*`；命名保持领域前缀 |
| 主数据公共 shim | `meta/tools/masterdata_common.py` | **保留文件名，降级为无逻辑兼容 facade** | 仅 re-export `meta.governance.runtime/baseline` 等；禁止新增业务逻辑；新代码（含交易）禁止 import；文档标注“兼容层，勿新增依赖” |
| 主数据规则/适配器 | `meta/masterdata/lint_rules/` | **不改名** | 领域规则包；共享 `Rule/issue/register` 接口移到 `meta/governance/rules.py`，本包可保留 re-export |
| 主数据规则/台账 ID | `MG-01..08`、`MG-*`、`MDL-*`、`MDC-*`、`TM-*`、`WM-*`、`HD-*` | **不改名** | 历史编号与基线键稳定，不改前缀；新规则按领域分配 |
| 主数据复审脚本 | `scripts/masterdata_review_report.py` | **保留** | 仍为 MGI 领域 handoff；跨领域总报告未来另建 `scripts/governance_review_report.py`（非本次必须），不把主数据脚本改成双语义 |
| 顶层总门禁 | `meta/tools/metadata_gate.py` | **不改名** | 名称已是中性；继续作为跨领域总入口，追加 `transaction_meta_gate` 步骤 |
| 共享内核（新） | 现散落于 `masterdata_common.py` + 多处 `_schema_index` + baseline 逻辑 | **新命名中性化** | 新建 `meta/governance/` 包（见 §12.3）；只提供库接口，不新增第二套总 CLI |
| 交易领域 CLI/规则/配置 | 无 | **使用 transaction 命名** | `meta/tools/transaction_meta_gate.py`、`transaction_health.py`、`transaction_ops_check.py`、`scripts/transaction_review_report.py`、`meta/config/transaction_governance.yaml`、`transaction_baselines.yaml`；规则前缀 `TBG-*`/`TRT-*`/`TINV-*`/`TQL-*`/`TFIN-*`（如后续有台账用 `TDC-*`） |
| 交易领域插件 | 无 | **使用 transaction 包** | `meta/transaction/lint_rules/`（领域规则），共享接口来自 `meta/governance/rules.py`；不得叫 `meta/masterdata/*` |
| CI | `.github/workflows/schema-check.yml` 的 `masterdata-*` jobs | **不改名；新增 `transaction-*` jobs** | 单 workflow 不变；paths 增加 `meta/governance/**`、`meta/transaction/**`、`meta/config/transaction_*.yaml`、`scripts/transaction_review_report.py` |

### 12.3 共享内核目录（T-00 产物，命名中性）

```text
meta/governance/
  __init__.py          # 导出契约版本与公共 API
  runtime.py           # CONTRACT_VERSION、make_issue、check/report、strict/skipped、退出码、
                       # emit/print、run_command、py_argv、changed_files、filter_changed
  schema_index.py      # 单次加载 meta/schemas/*.yaml 的只读索引（id/table/fields/db_columns/
                       # field_map/category/profile），按 root 缓存；取代各工具私有 _schema_index
  baseline.py          # BaselineSpec（path/segments/owner/spec_ref/domain）、加载与结构校验、
                       # 过期/重复/占位审批、apply/stale、--base 只减不增增长校验
  rules.py             # Rule 数据类、register/rules_for/通用领域规则注册表（领域包注入）
  health.py            # 只读数据源协议（SQLite/PG）、collector 注册表与 manifest 校验
```

- 共享内核**不得**包含 `master_data_profile`、`meta/masterdata`、`masterdata_baselines.yaml`、`MG-*` 等领域常量；这些一律通过 domain spec/注册参数注入。
- 共享内核不提供 CLI；`metadata_gate` 与领域 CLI 是入口。避免出现 `governance_gate` 与 `metadata_gate` 双入口歧义。
- 领域适配：
  - `meta/tools/masterdata_common.py`：只做兼容性 re-export（无逻辑、无 `def` 业务实现），保留现有函数名供 121 个文件引用与 41+ 测试平滑迁移；
  - `meta/masterdata/lint_rules/registry.py`：可改为从 `meta.governance.rules` re-export，规则实现保留在领域包；
  - 新交易代码只允许 import `meta.governance.*`（以及标准库/交易领域模块）。

### 12.4 强制边界与验证

- 命名边界测试 `meta/tests/tools/test_governance_naming_boundaries.py`（T-00B）：
  - AST 扫描 `meta/tools/transaction_*.py`、`meta/transaction/**`、`scripts/transaction_review_report.py`：禁止 import `meta.tools.masterdata_common`、`meta.masterdata`；
  - 断言 `masterdata_common.py` 无业务函数定义（仅 import/re-export/`__all__`），防止兼容层变回第二真源；
  - 规则 ID 前缀白名单：交易文件只出现 `TBG-/TRT-/TINV-/TQL-/TFIN-/TDC-` 前缀；主数据规则/基线键保持 `MG-/MDL-/MDC-` 等；
  - 配置路径与工具名符合本表；`meta/governance/*` 内不出现 `masterdata`/`master_data` 字符串（通过 domain spec 注入）；
  - `git diff` 命名守卫：禁止对上述“不改名”清单做批量重命名（出现即测试/审查失败）。
- CI：`schema-check.yml` paths 覆盖 `meta/governance/**` 与 `meta/transaction/**`；PR job 运行命名边界测试与 T-00 核心回归。

### 12.5 分阶段迁移与风险控制

1. **T-00 抽取（零破坏）**：把公共代码搬到 `meta/governance/*`，`masterdata_common.py` 变 shim；现有 MGI CLI/schema/config/测试不要求改调用方；在此过程中集中修复复审 P0 行为（新增测试锁定）。
2. **T-00B 边界**：新增命名边界测试与 CI paths；交易实现只依赖共享内核；文档统一术语“治理内核（Governance Core）+ 领域治理（MGI 主数据 / TBG 交易）”。
3. **不做大爆炸重命名**：`masterdata_*` 公开名/schema key/config/规则前缀永久保留；未来若确需通用 CLI/报告，新增中性名并保留旧名作为 wrapper，不做一次性破坏式更名。

| 风险 | 规避 |
|---|---|
| 兼容 facade 被继续加逻辑形成双真源 | 测试断言 shim 无业务函数；新代码禁止 import；PR 审查 + 命名边界测试 |
| 改名导致 121 文件/271 引用/76 schema key 破坏 | 不改领域公开名与 schema key；只新增 `meta/governance/*`；CI 命名守卫 |
| 共享内核抽象泄漏主数据语义 | `meta/governance/*` 禁止出现 masterdata 常量/路径；领域参数注入；测试扫描 |

---

## 13. 研究依据与后续

- 研究数据、完整对象清单（55 无状态机 / 24 audit / 6 deletion / 12 无 UI / 10 缺表 / 57 只读 schema）见 [research-transaction-data-governance-2026-12-21.md](research-transaction-data-governance-2026-12-21.md)。
- 实施完成后：更新 `docs/TODO_LONGTERM.md`（如有新增长期项）、补充实施记录章节（实际交付、差异裁定、测试结果、残留边界）；不在本 spec 预写实现结果。
- 后续（超出本 spec）：T-9 真实业务链路演练与 P1 孤儿/状态值域采集；P2 交易数据修复 runbook；共享治理内核（T-00 已抽取）继续演进为统一领域治理能力；若需跨领域总报告，再按 §12 新增中性名 wrapper，不做破坏式改名。

---

## 14. 实施记录（T-6~T-9，2026-12-21）

> 本节记录实际交付与残留边界；未 commit/push 前均属于工作树变更。

| 任务 | 实际交付 | 测试/证据 | 残留/说明 |
|---|---|---|---|
| T-3 | `.github/workflows/schema-check.yml` 增补 `meta/governance/**`、`meta/transaction/**`、`meta/tools/transaction_*.py`、`scripts/transaction_review_report.py` paths，并新增 `transaction-contracts` job（PR changed-only，main/nightly 全量） | YAML 配置经人工检视 | 无 hosted DB，未接运行态 health job；health 由本地/部署 preflight/postcheck 执行 |
| T-6 | `scripts/transaction_review_report.py` 聚合 gate+health，输出 `handoff{fail_items,skipped_checks,migration_pending,empty_flows,next_commands}`，ok 按 0/1 退出 | `test_transaction_review_report.py` 2 passed | 无 DB 时 health 为 `not_run` 且报告 ok=False，不伪造 PASS |
| T-7 | `scripts/transaction_baseline_review.py` + 台账 `docs/masterdata/transaction-baseline-review-2026-12-21.{md,json}`，覆盖 63 条初始基线逐项证据/候选处置/owner-decision 待定字段 | `test_transaction_baseline_review.py` 1 passed | **未伪造审批**：schema/声明/基线均未修改，63 条仍待域 owner 人工裁定后才可删基线或改 schema |
| T-8 | 领域插件 `meta/transaction/lint_rules/`（TINV-01 库存冲正唯一性、TQL-01 检验状态目录一致、TFIN-01 发票冲销对称性）+ `meta/tools/transaction_lint.py`（advisory/WARN、未知 domain 显式 ERROR、`domain_lint.enabled` 过滤）；MG-05 绑定新增 `tx.expense_claim`/`tx.fulfillment_order_line`/`tx.retail_transaction`/`tx.inventory_issue` 四项快照契约 | `test_transaction_lint.py` 4 passed；`test_transaction_service_bindings.py` 2 passed；真实仓库 `transaction_lint` 3 规则 PASS；MG-05 真实仓库 PASS | 领域插件全部 WARN/advisory，不重复 MG-05/06/TBG 判定；进入 ERROR 仍需评审与准入 |
| T-9 | `meta/tools/transaction_health.py` 增补 TRT-04（parent_object/hierarchy/relations 孤儿 ERROR）、TRT-05（status/state 枚举值域漂移 WARN），输出 `orphans`/`status_drift` 与 collectors；`scripts/transaction_core_flow_drill.py` 隔离临时 SQLite 演练并产出 `docs/masterdata/transaction-core-flow-drill-2026-12-21.json` | `test_transaction_health.py` 5 passed；`test_transaction_core_flow_drill.py` 2 passed；演练 ok、10 步骤、health error=0/empty=0/orphan=0/drift=0 | 演练仅用系统临时目录与临时 schema root，退出自动清理，不连接/写入主库或共享库 |
| 真实主库观测 | `transaction_health --db d:/filework/excel-to-diagram/meta/architecture.db` 只读检查：10 张待迁移表、2 条 core_flow 证据不完整、14 条 TRT-02 缺列 ERROR；主库 v677 高于当前分支仓库 v670 | 只读探测；未写主库 | 仍为既有存量使运行态 preflight 合理 blocked；需后续核对迁移/列漂移与域 owner 处置，禁止自动修数 |

### 14.1 修复与补完（第二轮，2026-12-21）

| 修复项 | 变更 | 验证 |
|---|---|---|
| 运行态只读数据源复用 | `meta/governance/health.py` 缓存单只读连接 + 表/列元数据，`health` 显式关闭；真实主库 health 从分钟级降至约 5–6 秒，且保持 `mode=ro` 只读 | `test_governance_core.py` 6 passed；真实主库只读探测 |
| health WARN 不冒充 PASS | `TRT-01/03/05/TRT-06` 的 check 状态为 `warn`（`ok=True` 但非 `pass`），`migration_pending`/`empty_flow` 不再显示为 PASS | `test_transaction_health.py` 5 passed、`test_transaction_health_collectors.py` 4 passed |
| N-4 handoff 契约补齐 | `transaction_review_report.py` handoff 增补 `not_run`、`skipped`、`changed_objects`、`health_summary`、`db`、`pending_exemptions`，兼容保留原字段；无 DB 时 `not_run` 显式列出 | `test_transaction_review_report.py` 2 passed |
| postcheck before/after | `transaction_ops_check.py` preflight 保存同 `db+tenant` 快照（默认 `<root>/.runtime/transaction_ops_state.json`，可 `--state-file`），postcheck 重跑 health 输出 `before_after{before,after,delta,before_available,note}` | `test_transaction_ops_check.py` 4 passed |
| 配置加载器反例 | `transaction/config.py` 拒绝未知顶层/scope/declaration 键、非法 `core_flows`、非 list `domain_lint.enabled` | `test_transaction_config.py` 5 passed |
| 领域 collector 插件 | 新增 `meta/transaction/collectors.py` + `meta/config/transaction_health_collectors.yaml`（TINV-H01 库存负结存 / TQL-H01 检验数量快照 / TFIN-H01 发票过账日期）；SQL 强制 `{tenant_predicate}` 下沉 tenant；缺表有迁移→`migration_pending`、缺列→`column_pending` 交 TRT-02、未知 domain→`unsupported_domain` ERROR；独立 check `TRT-06` | `test_transaction_health_collectors.py` 4 passed；真实主库 3 个 collector 分别 ok/column_pending/ok |
| CI health job | `schema-check.yml` 新增 `transaction-health-smoke`（main/nightly 跑隔离临时库演练 + health 证据，不连共享库），paths 增补演练/台账脚本 | `metadata_gate --steps transaction_meta_gate` 通过；工作流配置已检视 |
| 真实主库复测 | 优化后只读探测约 5.4s：14 条 TRT-02、10 条 migration_pending、2 条 empty_flow、孤儿 0、状态漂移 0；collector `TQL-H01` 因存量缺列 `rejected_qty` 进入 `column_pending`（WARN，不重复 ERROR） | 只读探测；未写主库；未改业务 schema/迁移 |

### 14.2 对比审计后的补齐（第三轮，2026-12-21）

| 缺口 | 修复/补充 | 验证 |
|---|---|---|
| TBG-04 未聚合 MG-05 | `transaction_meta_gate` 读取 `masterdata_service_bindings.yaml` 中 `tx.*` binding，委派 `masterdata_meta_gate --check MG-05 --json -` 并只聚合交易对象问题；changed-only 触达绑定注册表时强制全量；不再复制第二套快照校验逻辑 | 新增负例 `test_tbg04_readonly_form_delegation`（交易绑定缺 write_point → TBG-04 FAIL） |
| TBG-01 未显式委托 | 对 states/transitions 文档调用 `meta.core.declaration_schema.validate_declaration`（filter states/transitions）与 `yaml_loader.parse_meta_object`；顶层 transitions from/to 按 states 目录复核（兼容 list/str 写法） | 新增负例 `test_tbg01_delegates_state_transition_structure` |
| `domain_lint.enabled` 语义漂移/静默跳过 | `transaction_lint` 同时接受领域名（inventory/quality/finance）与规则 ID；未知 enabled/未知 `--rule` 显式 ERROR（`TRANSACTION-LINT-ENABLED/RULE`）；spec 示例与实现对齐 | `test_transaction_lint.py` 4 passed（覆盖领域名与未知 enabled） |
| health 输出契约缺口 | `transaction_health` 增加 `evaluation_scope`；`collectors[]` 补 `reason/fix_hint/source_path/issues`；WARN 状态不变 | `test_transaction_health.py` 5 passed |
| MGI `--base`/strict stale 未接入 | `masterdata_meta_gate` 接入 `common.growth_issues(root, base, baselines)`，`stale_baseline_issues(... strict=strict)`，输出 `evaluation_scope`/`baseline_check`；CLI 透传 `--base` | `test_masterdata_meta_gate.py` 21 passed；真实 MGI strict gate exit 0 |
| MGI health 缺库仍 skipped | `masterdata_health` 缺库/非文件抛 `DataSourceUnavailable`，CLI `--db` 改为 required 且缺库 exit 2；`masterdata_ops_check` 捕获并输出 `OPS-HEALTH-DB` fail | `test_masterdata_lint.py` 10 passed、`test_masterdata_ops_check.py` 2 passed |
| spec 示例漂移 | 同步 §0 验收命令、§4.3 `core_flows`/`immutable_ledgers`/`domain_lint.enabled` 示例、§4.4 实际 `key` 基线格式、§4.6 CI health 边界（隔离 smoke 与目标库显式 health 区分） | 人工核对文档 |
| 本批未做（P1/P2 残留） | MGI health 全面迁移共享 kernel/manifest、MGI changed-only 真实裁剪、MG-07 AQL 领域插件迁出、MG-01 执行异常区分、MG-04 结构化权限来源、health PG 数据源、TRT-04 通用 FK/relations；均保留为后续项 | 不在本轮宣称完成 |

### 14.3 继续收尾（第四轮，2026-12-21）

| 项 | 变更 | 验证 |
|---|---|---|
| MGI health 共享只读数据源 + tenant 下发 | `masterdata_health._SqliteDataSource` 改为共享 `SqliteReadOnlyDataSource`（单连接/表列缓存，close 释放）；WM/TM lanes/quality/asset/production/scm 全部在表含 `tenant_id` 时注入 tenant 过滤（否则显式 `1=1`）；报告增加 `evaluation_scope` | `test_masterdata_lint.py` 10 passed；`test_masterdata_ops_check.py` 2 passed |
| MG-01 执行异常 vs 漂移 | rc=1 才归为 YAML↔DDL 快照漂移并给 `--generate` fix_hint；rc≠1 归为执行失败，fix_hint 禁止用 `--generate` 掩盖 | `test_masterdata_meta_gate.py` 21 passed（新增固定断言） |
| TRT-04 通用关系覆盖 | `_parent_links` 除 `parent_object/hierarchy` 外，纳入 schema `relations` 中交易范围内 `reference/parent_child/foreign_key` 关系并逐条检测孤儿（`orphans[].relation` 记录来源）；主数据父引用仍由主数据健康负责 | 新增 `test_trt04_reference_relations_in_scope`；真实主库只读复测 8.6s、孤儿 0 |
| 仍未收尾（后续项） | MGI health 硬编码 6 collectors → manifest/registry 迁移、MGI changed-only 真实裁剪、MG-07 AQL 领域插件迁出、MG-04 结构化权限、health PG 只读数据源 | 明示残留，不冒充完成 |

### 14.4 继续收尾（第五轮，2026-12-21）

| 项 | 变更 | 验证 |
|---|---|---|
| MGI health collector manifest 化 | 新增共享中性内核 `meta/governance/collector_manifest.py` 与 `meta/config/masterdata_health_collectors.yaml`：tm/wm/quality/asset/production/scm 指标由 manifest SQL 声明，强制 `{tenant_predicate}` 下沉 tenant；未知 domain 显式 `unsupported_domain` ERROR 且 CLI exit 1；TM 既有 health 指标合并保留 | `test_masterdata_lint.py` 12 passed（新增未知 domain 用例） |
| MGI changed-only 真实裁剪 | `_check_mdl01` 支持 `changed_files`：无关变更不扫描服务模块；仅运行变更 service 或注册表/schema 变更时按需扫描；`masterdata_lint` 对无关变更跳过适配器执行，输出 `evaluation_scope`（mode/changed_files/rules_executed/adapters_skipped） | 新增 `test_changed_only_true_clipping`（README 变更不误报、service 变更命中 MDL-01） |
| 残留（仍待后续） | MG-07 AQL/HD-01 仍保留全局硬编码扫描（需与质量领域插件准入/基线测试一并迁移）、MG-04 结构化权限来源、health PostgreSQL 只读数据源 | 明示未完成；未破坏现有 MGI 准入门禁 |
